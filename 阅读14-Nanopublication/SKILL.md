---
name: paper-nanopubs
description: Turn a research paper into atomic scientific claims, each bound to the smallest passage that supports it, and export one nanopublication per claim plus an evidence-anchored answer to every task question. Use when a task asks to read a paper or PDF and produce claims/assertions/knowledge units with citations (拆解断言、抽取三元组、证据绑定、原文回链、出处溯源、nanopublication、claim extraction、evidence binding、结构化导出、回答问题并给出依据), or when a reading task must be re-checkable by a second reader rather than trusted as prose.
---

# paper-nanopubs

A reading result is only worth the check it survives. This skill reads a paper,
cuts its prose into **atomic claims** (one subject, one relation, one object, all
three present as character spans in the paper), binds each to the **smallest
passage that supports it**, and writes one **nanopublication** per claim plus a
machine-readable `result.json`.

Three properties are the whole point, and each one is checked mechanically before
it is written down:

| Property | What it means here | How it is checked |
|-|-|-|
| **拆得细 · atomic** | one predicate per claim, no clause left joined by `and`/`;`/`，` | `checks.atomicity` — six named tests per claim |
| **对得上 · bound** | the quote is verbatim from the document, at a known page/block/character span | `evidence.verify` — a second independent parse of the source |
| **追得回 · traceable** | claim → evidence → paper → author/year/version → content hash | every claim carries `source`; every nanopub carries provenance |

If a claim cannot be bound, it is **not** deleted and **not** invented: it is
reported in `claims[]` with `status: unbound`, listed in `rejected[]`, and kept
out of the nanopublication set. That is the honest outcome and a reviewer can see
it.

---

## 1. When to use it

Use it when the input is a document (PDF, docx, pptx, xlsx, markdown, txt) and
the output is a **set of assertions with evidence**:

| Task shape | What this skill produces |
|-|-|
| "Extract the claims / findings from this paper" | `claims[]`, one atomic assertion each, with `subject/relation/object` |
| "Give me the evidence for each claim" | `evidence[]` with page, block id, character span, quote, and a minimality verdict |
| "Decompose this paragraph into checkable statements" | clause-level splits + `atomicity.tests` per claim |
| "Answer these questions and cite the paper" | `answers[]`, each `answered` / `partially_answered` / `not_reported` with quotes |
| "Build a nanopublication / knowledge graph from the paper" | `nanopubs.trig`, `nanopubs.json`, `claims.jsonl`, `claims.csv` |
| "Find what the paper does NOT report" | `gaps[]` and `not_reported` answers with `where_to_look` |
| "Check a previous extraction" | `verify --result …` re-reads the source and reports broken pointers |

**Do not** use it for: image-only input with no OCR engine (it will say so), web
pages (fetch the text and save it as `.md` first), or as a summariser — a summary
is prose, and this skill deliberately produces assertions instead.

## 2. Quick start

```bash
SKILL=/skills/weekly-skill          # where the evaluator installs the skill
CASE=/input/case.json                # the harness input
OUT=/app/output

# 0. what does this machine have? (python, Pillow, OCR, vocabulary)
python3 "$SKILL/scripts/nanopub.py" probe

# 1. which fields and questions does this case declare?
python3 "$SKILL/scripts/nanopub.py" contract --input "$CASE"

# 2. produce the deliverable in one command (rule layer, no model calls)
python3 "$SKILL/scripts/nanopub.py" run --input "$CASE" --out "$OUT"

# 3. optional: fold in model-written claims/answers, then re-verify
python3 "$SKILL/scripts/nanopub.py" seed --input "$CASE" --out /app/work/seed
#    ... write /app/work/seed/agent_claims.json using the worksheet ...
python3 "$SKILL/scripts/nanopub.py" run --input "$CASE" --out "$OUT" \
    --agent /app/work/seed/agent_claims.json

# 4. a reviewer's audit, with only the result and the paper
python3 "$SKILL/scripts/nanopub.py" verify --result "$OUT/result.json" \
    --input "$CASE" --out "$OUT"

# 5. does it still hold? (fixture paper + 78 invariants)
python3 "$SKILL/scripts/nanopub.py" selftest --out /app/work/selftest
```

Nothing needs installing: the reader, the extractor, the RDF writer and the TriG
reader are pure Python 3.8+ standard library. Pillow only draws the optional map;
OCR is used only when the host has an engine, and its absence is reported.

Exit codes: `0` ok · `3` partial (see `status_reasons`) · `2` nothing readable ·
`4` verification failed (`--strict`) · `1` bug (traceback in `run.log`).

## 3. What comes out

All under `--out` (the harness expects `/app/output`):

| File | Contents |
|-|-|
| `result.json` | **the contract**: `case_id`, `status`, `source`, `output_contract.satisfied/missing`, `claims[]`, `nanopublications[]`, `answers[]`, `evidence[]`, `quality`, `verification`, `conflicts`, `rejected`, `gaps`, `uncertainty`, `change_log`, `artifacts` |
| `nanopubs.trig` | one TriG document, four named graphs per claim (head / assertion / provenance / pubinfo) |
| `nanopubs.json` | the same set as JSON records (graph IRIs, assertion, canonical hash) |
| `claims.jsonl` | one claim per line (`jq`-able): roles, qualifiers, evidence, grade, checks |
| `evidence.jsonl` | one evidence span per line: page, block id, character span, quote, grade |
| `claims.csv` | the flat table a reviewer reads first, one row per claim |
| `verification.json` | every span re-checked against a fresh parse, with repairs and failures |
| `source.json` | document metadata: sha256, page count, title, authors, year, DOI/arXiv, parser version |
| `report.md` | the human deliverable: source, contract, claim table, claim cards, answers, quality, verification |
| `claims_map.png` | claims per page by evidence grade (needs Pillow) |
| `run.log` | timestamped decisions: what was mined, skipped, merged, rejected |

A field is filled only when a value exists. Anything else goes to
`output_contract.missing` **and** to `gaps[]` with where a human should look.

## 4. What a claim looks like

```json
{
  "claim_id": "urn:nanopub:local:afb0b0c2fcea4b7ede491df8bc54a1f4b891277b",
  "text": "SparseFormer achieves 27.1 BLEU on the WMT 2014 English-to-German translation task",
  "text_mode": "verbatim",
  "subject": {"label": "SparseFormer", "type": "method", "mention": {"span": [0, 12]},
              "resolution": "explicit"},
  "relation": {"id": "achieves", "iri": "urn:npc:vocab:achieves", "cue": "achieves",
               "polarity": 1, "mapped": true},
  "object": {"label": "27.1 BLEU", "type": "quantity", "value": "27.1", "unit": "BLEU"},
  "qualifiers": {"metric": [{"value": "BLEU", "in_evidence": true}],
                 "dataset": [{"value": "WMT 2014", "in_evidence": true}]},
  "evidence": [{"block_id": "p1_b3", "page": 1, "span": [130, 212],
                "quote": "SparseFormer achieves 27.1 BLEU on the WMT 2014 English-to-German translation task",
                "role": "primary", "covers": ["subject", "relation", "object"]}],
  "evidence_grade": "A",
  "minimality": {"window_chars": 82, "minimal": true, "single_sentence": true},
  "atomicity": {"tests": {"single_predicate": true, "single_subject": true,
                          "single_object": true, "no_coordination": true,
                          "independent": true, "scoped": true}, "atomic": true},
  "confidence": 0.9,
  "source": {"sha256": "…", "page": 1, "block_id": "p1_b3", "section": "Abstract"}
}
```

The full field list, with the meaning and the allowed values of each, is in
`reference/FIELD_DICTIONARY.md`; `reference/OUTPUT_SCHEMA.md` has the artifact
contract; `reference/EVIDENCE_MINIMALITY.md` defines the grades.

## 5. How a sentence becomes claims

1. **Mask** citations `[12]` and parentheticals to spaces, keeping every offset, so
   a span taken from the masked text still indexes the real text.
2. **Split** on `;`, coordinating `and/but/while/whereas`, relative `which/who/that`,
   participial result clauses (`improving …`, `resulting in …`), and — in Chinese —
   `；` and `，+conjunction`. A split is kept only when **both sides carry a
   predicate**, which is what stops "recurrent and convolutional models" from
   being cut in two.
3. **Predicate**: the controlled vocabulary's leftmost cue is the main verb; a
   copula immediately before a stronger cue is absorbed ("is better than" →
   `outperforms`). A reporting verb ("we show that …", "experiments show X to be
   Y") is a scope marker, and the **complement** is decomposed instead.
4. **Subject**: the clause head before the verb, after leading adverbials, purpose
   clauses and frame phrases (`In this paper,`, `To evaluate …`) are peeled into
   conditions. First person → `this work` (`our big model` → `this work's big
   model`, so base and big are different subjects). A pronoun/demonstrative is
   resolved to the previous mention and the antecedent span is kept on the claim.
5. **Object**: the remainder, with trailing prepositional phrases peeled into
   qualifiers (`on WMT 2014` → dataset, `by 1.4 BLEU` → quantity, `than X` →
   baseline, `with learning rate …` → setting). The peel refuses to strand a
   preposition or to leave an auxiliary as the object.
6. **Render**: text is the verbatim window when the window carries all roles,
   otherwise a rendered sentence marked `text_mode: "rendered"`.

The rules, the connector list and the known failure shapes are in
`reference/DECOMPOSITION_RULES.md`; the relation vocabulary and cue table are in
`reference/RELATION_VOCAB.md` and `config/relations.json`.

## 6. Evidence: minimal *and* sufficient

For each claim the binder computes the required mentions — subject, predicate,
object, plus the dataset/metric/quantity that scopes the claim — and then:

* **sufficient**: the quote contains every required mention verbatim and every
  number in the claim;
* **minimal**: the window starts at the first mention and ends at the last one and
  stays inside one sentence. A qualifier that only appears in the *next* clause
  (`", improving over …"`) is not allowed to stretch this claim's window.

Grades: **A** minimal + single sentence + all roles; **B** all roles but wider, or
the subject needed an antecedent; **C** composite / cross-sentence / from a table;
**D** a role is missing from the evidence or a number is unbacked. Only A–C are
published as nanopublications.

`verify` re-reads the source from disk (a second, independent parse), rebuilds the
canonical text, and asks of every span: does the block exist, is it on that page,
is the quote the text at that span, are the numbers there. A span that exists
elsewhere is **relocated** and reported; a span that holds nothing is a
`quote_mismatch` and fails verification. See `reference/EVIDENCE_MINIMALITY.md`.

## 7. Quality rules

Every claim is run through the gates the task names, and each issue carries the
rule id, a severity and a reproducible trigger:

| Rule | Flags |
|-|-|
| `Q1_compound_claim` | more than one predicate, or two verbs still coordinated |
| `Q2_missing_role` | no subject, or no object where the relation needs one |
| `Q3_insufficient_evidence` | grade D, or an empty quote |
| `Q4_number_unbacked` | a number in the claim that is absent from its evidence |
| `Q5_relation_unmapped` | predicate outside the controlled vocabulary |
| `Q6_direction` | object mention before subject mention (possible inversion) |
| `Q7_subject_confusion` | bare pronoun, unresolved demonstrative, artifact subject (Table 2), or a subject that swallowed the predicate |
| `Q8_missing_source` | no sha256 / page / block id, or no recovered title |
| `Q9_too_broad` | "state of the art", "best", "all", "proves"… without a stated scope |
| `Q10_duplicate` | the same assertion in several sentences (merged, locations kept) |
| `Q11_conflict` | same subject+relation+dataset+metric with different values |
| `Q12_evidence_too_long` | a window over 320 characters, or over 60% of the paragraph |
| `Q14_scope_unclear` | the claim's epistemic scope (this work / prior work) is unstated |
| `Q15_rendered_text` | the claim text is a rendering of an elided-subject clause |

Counts per rule are in `quality.summary.issues_by_rule`; the per-claim list is in
`claims[].issues`. An issue with severity `error` keeps the claim out of the
nanopublication set (it stays in `claims[]` and `rejected[]` with the reason).

## 8. Nanopublication format

Four named graphs per claim, as the guidelines require: a **head** graph typing
the nanopublication and linking the other three, an **assertion** graph holding
only the claim (`npx:asSentence`, `npc:hasSubject/hasRelation/hasObject`, the
direct `subject predicate object` triple, and skolemised qualifiers), a
**provenance** graph holding the paper, the quote, the W3C Web Annotation
selectors (`oa:TextQuoteSelector`, `oa:TextPositionSelector`) and the extractor,
and a **pubinfo** graph with creator, timestamp, licence and versions.

Identifiers are **local content hashes**: `urn:nanopub:local:<40 hex>`, not a
trusty URI. A trusty URI is a claim about a canonicalisation and a signature this
skill cannot honestly make offline; `reference/NANOPUB_FORMAT.md` explains the
gap and gives the `np mktrusty` command that closes it. Blank nodes are never
emitted, ordering is deterministic, and the bundled TriG reader re-reads every
document in the self-test.

## 9. Budget plan for a 64-request / 900 s run

| Step | Cost | Why |
|-|-|-|
| `probe` + `contract` | 2 requests | machine capabilities, declared fields, questions |
| `run` (rule layer) | 1 | a complete deliverable, no model needed |
| `seed` | 1 | worksheet with block ids, cue rows and candidate passages |
| read worksheet + write `agent_claims.json` | 3–6 | the only long reads; split by section for a long paper |
| `run --agent` | 1 | merge, anchor, verify, export |
| fix from `verify` / `search` | 0–2 | only when an anchor fails to resolve |
| `selftest` (optional) | 1 | proves the install is intact |

A 15-page paper takes ~3 s of CPU in the rule layer, so the 900 s budget is
mostly model time. **If the budget is at risk, `run` alone is already a complete,
honest deliverable** — it says `provenance: extractive-rule` on every claim and
never pretends a model wrote it.

## 10. The model layer (optional)

`seed` writes `worksheet.md` (block ids + cue rows + candidate passages) and
`agent_template.json`. Write one JSON file and pass it with `--agent`:

```json
{
  "claims": [
    {"text": "SparseFormer reaches 27.1 BLEU on WMT 2014 English-to-German.",
     "subject": "SparseFormer", "relation": "achieves", "object": "27.1 BLEU",
     "quotes": ["p1_b3"]}
  ],
  "answers": [
    {"question_id": "q1", "answer": "27.1 BLEU", "claims": []}
  ]
}
```

Rules that matter:

1. **Quote block ids, not page numbers.** `"p1_b3"` is checked exactly.
2. **Do not retype numbers.** A model claim whose numbers are absent from its
   quotes is marked `provenance: model-unanchored`, `status: unbound`, and kept
   out of the nanopublication set — the self-test asserts this (G3/G4).
3. **One claim, one predicate.** A compound sentence will fail `Q1` and be
   rejected rather than published.
4. **Say `not_reported` rather than guessing.** A `not_reported` answer with
   `where_to_look` scores better than a plausible sentence the paper never has.

## 11. Failure modes

| Situation | Detection | What the skill does |
|-|-|-|
| Scanned PDF, no text layer | page has zero glyphs | OCR if an engine exists; otherwise `uncertainty` names the missing binaries and `status=partial` |
| Encrypted PDF | `/Encrypt` present | empty password tried; a real password → pages unreadable, reported, never half-decoded |
| Two-column / gutter | ink profile per page | column-major reading order; a full-width figure interrupts correctly |
| No headings at all | heading list empty | cue-line sections, then page groups; `document.stats.alignment` says which |
| Very long paper | per-section caps | claims still produced; `--max-claims` caps the published set and the rest go to `rejected[]` with the reason |
| Table-only numbers | table cells are not blocks | the number is **not** quoted as a claim; `uncertainty` says a table cell is not evidence and cross-table binding would need the table extracted as text |
| Chinese paper | CJK detected | `；`/`，` splitting, Chinese verb cues, Chinese answer templates; a CJK cue inside a noun compound (编码器) is rejected |
| Two papers in the inputs | extra documents | the first is primary; the others are parsed and summarised into `inputs[]`, never merged into one claim set |
| Nothing readable | no input discovered | `status=failed`, explicit reason, `result.json` still written with the gap |
| A wrong pointer | `verify` | reported as `relocated` / `span_mismatch`, verification fails; the number is never silently accepted |

`reference/DESIGN_AND_TROUBLESHOOTING.md` §7 maps each symptom to a command and a fix.

## 12. Self-check and command reference

```bash
S=/skills/weekly-skill/scripts/nanopub.py
python3 $S probe                                   # capabilities
python3 $S contract --input /input/case.json       # declared fields + questions
python3 $S run --input /input/case.json --out /app/output
python3 $S run --input /input/case.json --out /app/output --agent a.json --strict
python3 $S seed --input /input/case.json --out /app/work/seed
python3 $S verify --result /app/output/result.json --input /input/case.json
python3 $S export --result /app/output/result.json --format trig
python3 $S search --result /app/output/result.json --query "BLEU"
python3 $S selftest --out /app/work/selftest       # 78 invariants
```

`examples/benchmark/run_benchmark.py` scores the extractor against 20 labelled
claims and 5 labelled questions on a synthetic fixture paper (and a Chinese
version), reporting recall, quote coverage, minimality and question hit rate.

## 13. Limits

Stated plainly, because a reader needs to know where to look harder:

* **Rule-based extraction.** A claim exists because a cue, a role and a span were
  found. Unusual phrasing produces a skipped sentence (listed in
  `skipped_sentences`), never a guessed claim.
* **No coreference model.** Pronouns resolve to the nearest previous mention in
  the same clause, sentence or block. A demonstrative whose antecedent is three
  paragraphs away stays unresolved and is flagged `Q7`.
* **No table-cell claims.** A number that exists only inside a table is not
  quoted as evidence; the table is in `document` and named in `uncertainty`.
* **No cross-paper synthesis.** One case, one document set; claims are never
  merged across papers.
* **No semantic entailment check.** `verify` proves the quote is on the page and
  holds the numbers; it does not prove the claim *follows* from the quote. That is
  what the evidence grade and the `atomicity` tests are for, and why the claim
  text stays verbatim whenever the window allows it.
* **Local identifiers.** `urn:nanopub:local:…` is a content hash, not a trusty
  URI, and the nanopublications are unsigned. The format document says exactly
  what is missing and how to complete it.
* **No network access at runtime**, ever.

## 14. Files

```
SKILL.md                      this file
scripts/nanopub.py            CLI: probe / contract / run / seed / verify / export / search / selftest
scripts/npub/doc.py           parse -> ordered units, canonical text, sections, offsets
scripts/npub/relations.py     controlled vocabulary, cue matching, entity IRIs, typing
scripts/npub/decompose.py     sentence -> clause -> subject/relation/object drafts
scripts/npub/evidence.py      minimal sufficient window, grades, dedup/conflicts, verification
scripts/npub/checks.py        atomicity tests + the 14 quality rules
scripts/npub/rdf.py           TriG writer, four-graph nanopublication builder, TriG reader
scripts/npub/answers.py       question extraction, retrieval, answers with citations
scripts/npub/emit.py          result.json, report.md, jsonl/csv, claim map
scripts/npub/pipeline.py      the run: ingest -> claims -> nanopubs -> answers -> verify
scripts/selftest_nanopub.py   fixture papers + 78 invariants (incl. negative controls)
scripts/parse_documents.py    the reading engine's CLI (vendored, see below)
scripts/pdfkit/               the reading engine: xref, fonts, content, layout, tables, formulas
config/relations.json         the relation vocabulary and its cues (data, not code)
reference/OUTPUT_SCHEMA.md    artifact and result.json contract
reference/FIELD_DICTIONARY.md every semantic field, its values and how it is decided
reference/RELATION_VOCAB.md   the relation table and how to extend it
reference/DECOMPOSITION_RULES.md  split/predicate/role rules and known failures
reference/EVIDENCE_MINIMALITY.md  minimality, grades, verification taxonomy
reference/NANOPUB_FORMAT.md   TriG layout, identifier policy, worked example
reference/DESIGN_AND_TROUBLESHOOTING.md  why these algorithms, alternatives, limits, symptom -> fix
examples/minimal/             one invocation: case.json + run.sh (task.md is read when present)
examples/benchmark/           20 labelled claims, 5 labelled questions, a runner
```

`scripts/pdfkit/` and `scripts/parse_documents.py` are the reading engine from
`paper-structure-parser` 1.0.0, vendored unchanged except for three fixes found by
running it on real papers (a paragraph-splitting bug when a page's body size
differed from the document estimate, a hyphenation join that broke compounds, and
typeset ligatures). Provenance and diffs are in `reference/DESIGN_AND_TROUBLESHOOTING.md`.

Version 1.0.0 · schema 1.0 · vocabulary 1.0 · Python 3.8+ · standard library only.
Maintenance: add a relation or cue in `config/relations.json`, re-run
`nanopub.py selftest`, then `examples/benchmark/run_benchmark.py`; both must stay
green before the change ships.

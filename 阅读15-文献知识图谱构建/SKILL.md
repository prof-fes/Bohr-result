---
name: paper-kg
description: Build an evidence-bound literature knowledge graph from a paper bundle — typed nodes (researcher, material, method, task, metric, conclusion), directed relations with applicability conditions, cross-paper alias alignment with explicit merge/do-not-merge records, and answers to real queries where every node and edge carries a paper id, a paragraph id, a verbatim quote and a graded evidence strength. Use when a task asks to turn papers into a knowledge graph / entity-relation extraction / 文献知识图谱 / 实体关系抽取 / 别名归一 / 证据绑定 / 图谱查询 / 增量更新, or when reading results must be queryable and re-checkable rather than prose.
---

# paper-kg

A knowledge graph is worth what a second reader can re-check. This skill turns a
bundle of papers into **typed nodes and directed edges**, and it makes four
claims that are each checked mechanically before anything is written down.

| Claim | What it means here | How it is enforced |
|-|-|-|
| **抽得准 · extracted, not invented** | every node label is a character span of a paragraph | a node is created only from a mention whose `surface` equals `text[char_start:char_end]`; the re-check fails otherwise |
| **连得对 · connected, not co-occurring** | an edge exists only when a cue and *both* endpoints are found in the same sentence | `no cue` / `no object` / `no subject` produce a `skipped[]` record, never an edge |
| **对得齐 · aligned, not fused** | concept merges need a definition or an identical key; instances never merge | `merges[]` carries the basis; `conflicts[]` carries every deliberate refusal |
| **回得去 · traceable** | every node and edge returns to a paper, a paragraph id, a span and a quote | `verify` re-reads the input from disk and re-checks every span |

When something cannot be established it is **not** dropped silently and **not**
filled in: it goes to `skipped[]`, `rejected[]`, `uncertainty[]` or
`unresolved[]`, and the run's `status` says so.

---

## 1. When to use it

Use it when the input is **text material** (JSON, JSONL, JATS/XML, markdown, txt,
csv, or a PDF text layer) and the output must be a **graph with evidence**:

| Task shape | What this skill produces |
|-|-|
| "Build a knowledge graph from these papers" | `graph.json`, `graph.jsonl`, `nodes.csv`, `edges.csv`, `graph.dot`, `graph.ttl`, `graph.mmd` |
| "Extract entities and relations with citations" | typed `nodes[]`, directed `edges[]`, each with `source_id` + `paragraph_id` + `quote` + grade |
| "Align entities across papers / merge aliases" | `alignment_groups[]`, `merges[]` (with basis), `conflicts[]` (`do_not_merge` + reason) |
| "Answer these questions from the graph" | `queries[]`: subgraph + evidence + `unresolved`, and `not_answered` when the graph has nothing |
| "Add a new paper without renumbering" | `incremental`: node ids are content hashes, display ids are carried over, `change_log[]` says what moved |
| "Where does this claim come from?" | `evidence.char_start/char_end/quote` into a named paragraph, plus `verification.json` |

**Do not** use it for: image-only PDFs with no OCR engine (it will say
`pdf_unparsed`), web pages (save the text first), or as a summariser — a summary is
prose and this skill deliberately emits spans instead.

## 2. Quick start

```bash
SKILL=/skills/weekly-skill          # where the evaluator installs the skill
CASE=/input/case.json               # the harness input (dir or file)
OUT=/app/output

# 0. what does this machine have?
python3 "$SKILL/scripts/paperkg.py" probe

# 1. what does the case declare? (files, contract fields, questions) — no graph yet
python3 "$SKILL/scripts/paperkg.py" contract --input "$CASE"

# 2. produce the deliverable in one command (rule layer, no model calls)
python3 "$SKILL/scripts/paperkg.py" run --input "$CASE" --out "$OUT"

# 3. a reviewer's audit: re-read the sources, re-check every span
python3 "$SKILL/scripts/paperkg.py" verify --result "$OUT/result.json" --input "$CASE"

# 4. ask something the case did not declare
python3 "$SKILL/scripts/paperkg.py" query --result "$OUT/result.json" \
    --query "What BLEU values are reported for SparseFormer on WMT 2014 English-to-German?"

# 5. does the install still hold? (104 invariants over five generated fixtures)
python3 "$SKILL/scripts/paperkg.py" selftest --out /app/work/selftest
```

Nothing needs installing: the reader, the extractor, the alignment engine, the
exporters and the re-checker are pure Python 3.8+ standard library. A PDF text
engine is optional and detected, never assumed.

Exit codes: `0` ok · `3` partial (read `status_reasons`) · `2` nothing readable ·
`4` strict verification failed · `1` bug (traceback).

## 3. What comes out

All under `--out` (the harness expects `/app/output`):

| File | Contents |
|-|-|
| `result.json` | **the contract**: `case_id`, `status`, `status_reasons`, `input`, `sources`, `graph_stats`, `coverage`, `nodes`, `edges`, `alignment_groups`, `merges`, `conflicts`, `queries`, `mentions`, `untyped_mentions`, `skipped`, `rejected`, `uncertainty`, `gaps`, `change_log`, `verification`, `quality`, `output_contract`, `artifacts` |
| `graph.json` | nodes + edges + merges + conflicts, one document |
| `graph.jsonl` | one record per line (`jq`-able) |
| `nodes.csv` / `edges.csv` | the flat tables a reviewer reads first |
| `graph.dot` | Graphviz (`dot -Tpng graph.dot -o graph.png`) |
| `graph.mmd` | Mermaid, renders inside markdown |
| `graph.ttl` | Turtle: papers, nodes, relations, quotes with `prov:` attribution |
| `queries.json` | every executed query with its subgraph, evidence and unresolved list |
| `sources.json` | per-paper metadata (DOI, title, authors, licence, hash, files, paragraph count) |
| `verification.json` | the independent re-check: what passed, what was relocated, what failed |
| `report.md` | the human deliverable: sources, coverage, alignment, node/edge tables, queries, limits |
| `run.log` | timestamped decisions: what was read, typed, merged, refused |

A field is filled only when a value exists; anything else is reported in
`gaps[]`/`uncertainty[]` with where a human should look.

## 4. What a node and an edge look like

```json
{
  "node_id": "N:N:3f6a1c9d20", "display_id": "N0006",
  "type": "method", "label": "SparseFormer", "scope": "concept",
  "alignment_key": "sparseformer",
  "aliases": [{"surface": "SF", "kind": "acronym", "sources": ["src-7864491636"]}],
  "papers": ["src-32ceb65b65", "src-7864491636"], "cross_paper": true,
  "mentions": [
    {"surface": "SparseFormer", "source_id": "src-32ceb65b65",
     "paragraph_id": "abs-1-p-1", "char_start": 12, "char_end": 24,
     "section": "Abstract", "origin": "regex", "type_confidence": "medium"}
  ],
  "evidence_kind": "paragraph", "evidence_grade_best": "A"
}
```

```json
{
  "edge_id": "E:8b1d0f2c77", "display_id": "E0005", "relation": "reports",
  "relation_label_zh": "报告数值",
  "subject": {"node_id": "N:N:3f6a1c9d20", "label": "SparseFormer", "type": "method"},
  "object": {"node_id": "N:M:77aa01be3c", "label": "BLEU", "type": "metric"},
  "papers": ["src-32ceb65b65", "src-7864491636"], "cross_paper": true,
  "qualifiers": {"dataset": ["WMT 2014 English-to-German"]},
  "values": [
    {"source_id": "src-32ceb65b65", "paragraph_id": "abs-1-p-1", "value": "27.4", "unit": "BLEU"},
    {"source_id": "src-7864491636", "paragraph_id": "b-res-1",   "value": "26.9", "unit": "BLEU"}
  ],
  "value_agreement": "differ",
  "value_note": "values from different papers are kept separately; they are not averaged or merged",
  "attribution_kind": "mixed",
  "evidence": [{
    "source_id": "src-32ceb65b65", "paragraph_id": "abs-1-p-1",
    "quote": "On the WMT 2014 English-to-German translation task, SparseFormer achieves 27.4 BLEU, outperforming the Transformer baseline by 1.1 BLEU.",
    "char_start": 148, "char_end": 297, "offset_basis": "paragraph text of this paragraph_id",
    "cue": "achieves", "grade": "A", "grade_reasons": [],
    "roles_in_quote": {"subject": true, "cue": true, "object": true}
  }],
  "evidence_grade": "A"
}
```

The full field dictionary — every key, its allowed values and how each is decided —
is in `reference/SCHEMA.md`. The method and its limits are in
`reference/METHOD.md`. Symptom → fix is in `reference/TROUBLESHOOTING.md`.

## 5. How a sentence becomes an edge

1. **Split** into sentences without breaking at `et al.`, `e.g.`, `Fig.`, or a
   single capital initial; Chinese is cut on `。；！？`.
2. **Find cues** for nine relations, longest cue first, one cue per text span.
   Reverse cues are normalised (`X is outperformed by Y` is stored `Y → X` and the
   original cue text stays on the evidence).
3. **Read word order.** `compare SparseFormer with dense baselines` puts the
   subject *after* the verb; a connector (`with/to/against/on/over/for`) after the
   first noun lifts it into the subject and resumes the object search behind the
   connector. Without this rule the edge would be reversed.
4. **Resolve endpoints**, preferring an existing typed mention, and falling back to
   a noun-phrase chunk that is then typed. The chunk keeps its determiner, because
   `our model` and `the sample` are instances and must not become shared concepts.
5. **Peel conditions**: the clause tail *and* the sentence preamble supply
   `dataset`, `task`, `delta`, `condition`, so `On the WMT 2014 … task,
   SparseFormer achieves 27.4 BLEU` keeps its dataset.
6. **Attribute**: `self` (this paper's own work), `other` (a statement reached
   through another study) or `unclear`, from cue-context markers. A quotation of
   someone else's finding is never read as this paper's result.
7. **Grade** the evidence A–D (see §6) and drop anything graded D.

The relation vocabulary, its direction and its type constraints live in
`config/relation_types.json`; the entity vocabulary in `config/entity_types.json`.
Both are data: adding a relation or a cue is a config edit plus a selftest run.

## 6. Evidence: minimal *and* sufficient, and graded

The binder takes the sentence as the quote (or a word-aligned window when the
sentence exceeds 420 characters) and checks that the subject surface, the cue and
the object surface are all inside it. A record whose quote is missing a role is
graded **D** and is **not published** — it goes to `rejected[]` with the reason.

| Grade | Meaning |
|-|-|
| **A** | one sentence, all roles present verbatim, attribution unambiguous |
| **B** | all roles present, but the window was trimmed, an endpoint came from a noun-phrase fallback, the attribution is unclear, or the paragraph is an abstract |
| **C** | the paragraph is a caption/figure/table, or the value had no named metric |
| **D** | a role is missing from the quote → rejected, never published |
| **M** | author-list metadata, not paragraph text (researcher nodes only; disclosed, never citable as a quote) |

`verify` re-reads every input file (a second, independent ingest) and asks of every
span: does the paragraph exist, is the quote exactly the text at that span, does the
stored label still occur there. A drifted span is **relocated** and reported; a span
holding something else is a `quote_mismatch` and fails verification.

## 7. Cross-paper alignment: what is merged and what is refused

The default is **not to merge**. A merge happens only on a stated basis:

| Basis | Example | Result |
|-|-|-|
| `acronym_definition` | `SparseFormer (SF)`, `graphene oxide (GO)` | abbreviation folded into the long form, definition paragraph recorded |
| `same_alignment_key` | `Transformer` / `transformer` / `Transformer ` | one concept node, one entry per paper |
| `generic_head_variant` | `Transformer model` when `Transformer` exists | head dropped, shorter established label kept, alias recorded |
| `same_alignment_key` (cross-paper) | `Transformer` in paper A and paper B | **one concept node, two papers**; each paper's conditions stay on its own edges |

Refusals are recorded, not hidden:

| `conflicts[].kind` | Trigger | Decision |
|-|-|-|
| `instance_conflict` | `our model`, `the sample`, `this work` in several papers | `do_not_merge` — two papers' own objects are different objects |
| `alias_conflict` | the same surface was typed differently | `do_not_merge` |
| `definition_type_conflict` | a definition links surfaces typed differently | `do_not_merge` |
| `value_conflict` | same metric, same reported dataset, different values | `keep_separate` — both values survive with their paragraph; **no value is preferred, averaged or maximised** |
| `scoped_difference` | same metric, different reported datasets | `keep_separate` — conditions differ, the numbers are not comparable |

A `contradicts` **edge** is emitted only when a paper states the contrast
(`contradict`, `inconsistent with`, `contrary to`, `与…不一致`). A value difference
without such a statement is a `conflicts[]` record, not an accusation.

## 8. Queries

Every case gets at least **three executed queries** even when it declares none:
five canonical queries are always run and marked `origin: "canonical"` — a
cross-paper concept query, a method-profile query, a metric-value query, a conflict
query and an evidence-audit query. Questions the case *does* declare (in
`case.json` under `questions`/`queries`, else parsed from `task.md`) are answered
first and marked `origin: "case.json:questions"` or `"task.md"`.

Answer rules that matter:

1. **Anchors come from the graph**, matched by longest label/alias containment.
   A question with no anchor and no conflict keyword returns `not_answered` with a
   `where_to_look` — it does not improvise.
2. **A relation hint may not manufacture emptiness.** Hints are tried most
   specific first; if the filtered traversal finds nothing, the unfiltered one is
   used and `relation_used` records which hint actually worked.
3. **The answer text is assembled from labels, relations, values and conditions**
   that were found, each with `[source_id/paragraph_id]`. It is not prose *about*
   the graph.
4. **Uncertainty is part of the answer**: `unresolved[]` names the weak edges, the
   missing relations and the conflict records behind it.

## 9. Incremental update

```bash
python3 "$SKILL/scripts/paperkg.py" run --input /input/batch-1/case.json --out /app/work/v1
python3 "$SKILL/scripts/paperkg.py" incremental --input /input/batch-2/case.json \
    --out /app/work/v2 --baseline /app/work/v1/graph.json
```

* `node_id` is `sha1(type|scope|alignment_key)`, so **adding a paper never
  renumbers an existing node** — preserved ids are stable by construction, not by
  bookkeeping.
* `display_id` (`N0007`) is assigned once and carried over from the baseline, so
  human references in a report stay valid.
* `change_log[]` reports `nodes_preserved`, `nodes_added`, `edges_added`,
  `edges_removed`, `retyped`, and the identity policy that produced them.
* A node that newly appears in a second paper becomes `cross_paper` and gains a
  `merge_concept` record with the new paper's mention — no duplicate node.

## 10. Budget plan for a 64-request / 900 s run

| Step | Cost | Why |
|-|-|-|
| `contract` | 1 request | which files, which contract fields, which questions |
| `run` | 1 | a complete, honest deliverable — no model needed |
| `query` | 0–3 | only for questions the case did not declare |
| `verify` | 0–1 | the reviewer's audit; `run` already verifies internally |
| `selftest` (optional) | 1 | proves the install is intact |

The rule layer runs in well under a second for a few hundred paragraphs (it is
linear in paragraphs × cues), so the 900 s budget is almost entirely model time.
**If the budget is at risk, `run` alone is already a complete deliverable**: every
node is `provenance: extractive-rule`, and the skill never pretends a model wrote
what a rule found.

## 11. Failure modes

| Situation | Detection | What the skill does |
|-|-|-|
| Material files missing | nothing discoverable | `status: failed`, explicit reason, `result.json` still written |
| JSON shape unknown | no paragraph records recognised | generic record walker (id+text pairs, id→text maps, article/section nesting); if still nothing, `problem: no_paragraphs_found` |
| JATS / generic XML | XML parse error | one recovery attempt after the first `<`; then `xml_parse_failed` |
| PDF without a text layer | no engine or no glyphs | `pdf_unparsed`; never OCR-guessed, never invented |
| PDF with a text layer | PyMuPDF importable | real page numbers, synthetic paragraph ids labelled `synthesized` |
| Two files of the same paper | same DOI/title scope | one source, paragraphs deduplicated by id, `seen_in` records both files |
| An index file over both papers | paragraph scope hints | paragraphs attach to their article, so the index is not a third paper |
| Same name, different type | alignment typing | two nodes, `alias_conflict`, `do_not_merge` |
| `our model` in both papers | instance scope | two nodes, `instance_conflict`, `do_not_merge` |
| Conflicting values | per-condition comparison | `conflicts[]` `value_conflict`, values kept apart |
| Paragraph without a publisher id | `paragraph_id_origin` | positional id, `synthesized`, named in `uncertainty` |
| Unreadable encoding | decoding chain utf-8 → gb18030 → cp1252 → latin-1 | `unreadable` if all fail |
| Query with no anchor | matcher | `not_answered` + `where_to_look`, never a guess |

## 12. Self-check and command reference

```bash
S=/skills/weekly-skill/scripts/paperkg.py
python3 $S probe
python3 $S contract --input /input/case.json
python3 $S run      --input /input/case.json --out /app/output
python3 $S run      --input /input/case.json --out /app/output --strict
python3 $S incremental --input /input/case.json --out /app/work/v2 --baseline /app/work/v1/graph.json
python3 $S query    --result /app/output/result.json --query "…"
python3 $S verify   --result /app/output/result.json --input /input/case.json
python3 $S export   --result /app/output/result.json --format dot|mmd|ttl|jsonl
python3 $S selftest --out /app/work/selftest          # 104 invariants
```

`selftest` generates its own fixtures (nested JSON, id→text map, JATS XML,
markdown with `[[pid]]` anchors, Chinese, and an empty directory), runs the whole
pipeline on each, asserts the 15 structural invariants per fixture, and includes
**three negative controls** — a tampered quote, a fabricated node label and a wrong
paragraph id must each make the re-check fail. A pass means the guards are real.

## 13. Limits

Stated plainly, because a reader needs to know where to look harder:

* **Rule-based extraction.** An edge exists because a cue and two typed endpoints
  were found. Unusual phrasing produces a `skipped[]` entry, never a guessed edge.
* **Sentence-local.** Subject and object must be in the same sentence as the cue;
  cross-sentence coreference is not resolved. An indirect construction
  (`the report of X, which implies Y`) yields a skip rather than a wrong edge.
* **No semantic entailment check.** `verify` proves the quote is at the span, holds
  the roles and the numbers; it does not prove the edge *follows* from the quote.
  That is what the grade and the cue are for.
* **Metadata-anchored authors.** A paper's own author list is document metadata,
  not a paragraph span: those nodes are grade **M**, flagged in `uncertainty`, and
  must not be cited as a quoted finding.
* **No table-cell values.** A number that exists only inside a table is not read
  from pixels; there is no table extractor here and the skill says so.
* **Position is the organiser's paragraph id, never a PDF page.** A job that needs
  page numbers must supply a PDF; the skill then records real pages and labels its
  own ids `synthesized`.
* **Local identifiers.** `N:`/`E:` prefixes over content hashes are local names, not
  resolvable IRIs. The Turtle export keeps them under one `pkg:` prefix and states
  the base; it makes no external-URI claim.
* **No network access at runtime**, ever.

## 14. Files

```
SKILL.md                        this file
scripts/paperkg.py              CLI: probe / contract / run / incremental / query / verify / export / selftest
scripts/pkg/ingest.py           input discovery, format-tolerant paragraph extraction, source scoping
scripts/pkg/lexicon.py          vocabulary loading, gazetteers, cue tables, span utilities, instance test
scripts/pkg/entities.py         verbatim mention extraction, typing, acronym definitions
scripts/pkg/relations.py        cue matching, word-order reading, endpoint resolution, qualifiers, attribution
scripts/pkg/evidence.py         quote window, grades, deduplicated locations, independent re-check
scripts/pkg/graph.py            node identity, display ids, acronym/head merges, alignment, edges, value conflicts
scripts/pkg/query.py            question extraction, anchor matching, subgraph traversal, canonical queries
scripts/pkg/emit.py             result.json, json/jsonl/csv/dot/ttl/mmd, report.md, contract satisfaction
scripts/pkg/pipeline.py         the run: ingest -> mentions -> nodes -> alignment -> edges -> queries -> verify
scripts/selftest_paperkg.py     generated fixtures + 104 invariants incl. three negative controls
config/entity_types.json        entity types, markers, gazetteers, stopwords
config/relation_types.json      relation types, cues, type constraints, qualifier patterns, attribution, polarity
reference/SCHEMA.md             every result.json field, its values and how it is decided
reference/METHOD.md             the algorithms, the alignment policy, why not the alternatives, limits
reference/TROUBLESHOOTING.md    symptom -> command -> fix, plus the maintenance ritual
examples/minimal/               one invocation: adjusted case + two materials + run.sh + EXAMPLE_OUTPUT.md
```

Version 1.0.0 · schema 1.0 · vocabulary 1.0 · Python 3.8+ · standard library only.
Maintenance: edit `config/*.json`, run `selftest`, then `run` on
`examples/minimal/input/case.json`; both must stay green before the change ships.

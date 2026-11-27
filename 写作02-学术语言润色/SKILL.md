---
name: paper-polish
description: Guarded academic language polishing that revises the prose without revising the claims. Reads a manuscript (markdown, text, LaTeX, DOCX, PDF, JSON case) plus the task and any glossary, then delivers the polished full text together with a sentence-by-sentence change log (original, revision, change type, reason, character offsets), a document-wide terminology table with the typographic sweep already applied, an abbreviation first-use audit, and a machine-checked invariance report proving that numbers, units, citations, figure/table pointers, negation, quantifiers, causal framing, modality and claim strength were not altered. Use when a task asks to polish / proofread / rewrite / 润色 / 校对 / 统一术语 / 降重改写 an academic manuscript, abstract, thesis chapter, grant application, reviewer response or bilingual layout, or when an LLM rewrite must be verified not to have strengthened, weakened or renumbered anything. Do NOT use it for pure content questions, summarising, or answering questions about a paper: those must be answered without rewriting the source.
---

# paper-polish

A polish is only respectable if a second reader can check it. Most rewrites of
scientific prose fail in the same three ways, and none of them show up as a
grammar error:

| Failure | What it looks like | What this skill does |
|-|-|-|
| **the claim moves** | "may suggest" becomes "demonstrates"; "associated with" becomes "caused by"; "3 of 5" becomes "all 5" | every edit is re-measured against the original sentence; a moved claim is **reverted**, not shipped |
| **the numbers move** | 2.3 BLEU becomes 2.5, `Fig. 3` becomes `Fig. 4`, `[12]` is renumbered, `5 mm` becomes `5 cm` | protected tokens are compared as multisets, document-wide and per sentence |
| **the work is invisible** | "here is the improved version" with no record of what changed or why | the deliverable is a pair: the polished text **and** a change log with offsets, type, reason and guard evidence |

Everything below exists to serve one sentence: **the skill may change how the
paper reads, never what it says.**

---

## 1. When to use it, and when not to

Use it when the task is an *edit* of existing text:

| Task shape | What you get |
|-|-|
| "Polish this abstract for a journal" | `polished.md` + per-sentence change log + terminology table |
| "Fix the grammar but keep the meaning" | mechanical/spelling/grammar edits only, each with a reason |
| "Unify the terminology across sections" | term table with variants, the sweep applied, drift reported |
| "Check that our rewrite did not change the science" | `--mode audit`: the invariance report, no text touched |
| "Fix the English of this Chinese draft" | CJK/Latin spacing, full/half-width, translationese suggestions |
| "Is this the same claim as the original?" | `verify` re-reads both and lists every dimension that moved |
| "Make it read like a journal article" | register findings + suggestions, applied only where it cannot change the claim |

**Do not use it** -- and say so -- when:

* the user asks a **question** about a paper ("what BLEU did they report?").
  Answer it from the text; do not rewrite the text.
* the task is **summarising, extracting, translating or generating** new prose.
  Those are not edits and this skill's whole value is the before/after pair.
* there is **no source text**, only an instruction to write something.
* the input is a **scanned PDF** with no text layer. `ingest` will say
  `pdf_unparsed`; ask for a text version instead of inventing one.

If the intent is ambiguous ("take a look at my abstract"), run `contract` first:
it reports what the case asks for and changes nothing.

## 2. Quick start

```bash
SKILL=/skills/weekly-skill            # where the evaluator installs the skill
CASE=/input/case.json                 # the harness input (file or directory)
OUT=/app/output                       # where the deliverable goes

# 0. what can this machine read, and is the rule pack intact?
python3 "$SKILL/scripts/paperpolish.py" probe

# 1. what does the case ask for? (materials, contract fields, genre) -- changes nothing
python3 "$SKILL/scripts/paperpolish.py" contract --input "$CASE"

# 2. term table and warnings only -- still changes nothing
python3 "$SKILL/scripts/paperpolish.py" analyze --input "$CASE" --out /app/work/analyze

# 3. produce the deliverable
python3 "$SKILL/scripts/paperpolish.py" run --input "$CASE" --out "$OUT"

# 4. re-check what run wrote, from disk, without trusting it
python3 "$SKILL/scripts/paperpolish.py" verify --result "$OUT/result.json" --input "$CASE"

# 5. show one change with its guard evidence
python3 "$SKILL/scripts/paperpolish.py" explain --result "$OUT/result.json" --id C0007

# 6. does the install still hold? (92 invariants over eight generated fixtures)
python3 "$SKILL/scripts/paperpolish.py" selftest --out /app/work/selftest
```

Nothing to install: the reader, segmenter, guard, term engine, rule book and
report writer are pure Python 3.8+ standard library. A PDF text layer is read by
a bundled extractor and upgraded to `pdftotext`/`mutool` when present.

Exit codes: `0` ok · `3` partial (read `status_reasons`) · `2` nothing readable ·
`4` verification failed · `5` bad usage · `1` internal error (traceback).

## 3. What comes out

| File | Contents |
|-|-|
| `result.json` | **the contract**: `case_id`, `status`, `status_reasons`, `input`, `deliverable`, `polished_text`, `original_text`, `changes`, `change_summary`, `sentences`, `glossary`, `bilingual`, `invariants`, `findings`, `proposals`, `blocked`, `uncertainty`, `gaps`, `sources`, `output_contract`, `artifacts`, plus one top-level key per field the case asked for |
| `polished.md` / `.txt` / `.tex` | the whole manuscript, same headings and block order, only the guarded sentences changed |
| `changes.jsonl` | one record per applied edit: `change_id`, `sentence_id`, `before`, `after`, `change_type`, `rule_id`, `reason`, `risk`, offsets |
| `changes.csv` | the same table for a reviewer who lives in a spreadsheet |
| `glossary.csv` / `glossary.json` | canonical spelling, Chinese, abbreviation, every variant seen, first occurrence, sections, origin, whether the sweep may fix it |
| `invariants.json` | the invariance report: sentences changed, residual soft violations, and the 13 dimensions that were compared |
| `proposals.json` | suggestions that were **not** applied, each with the reason it needs the author |
| `blocked.json` | edits that were attempted and **rejected** by the guard, with the violated dimension |
| `uncertainty.json` | material gaps, conflicts, and everything that needs a human decision |
| `bilingual.json` | paragraph pairing when the source already carries both languages |
| `diff.patch` | unified diff, original against polished |
| `report.md` | the human-facing review memo: summary, term table, per-sentence edits, rejected edits, invariance summary, open questions |
| `verification.json` | written by `verify`, not by `run` |

A partial run is still a real run: `status: partial` plus a populated
`status_reasons` and `gaps`, never a silent success.

## 4. The method, in four questions

The task framing this skill was built for asks four things of a polish. Each one
maps to a concrete mechanism, and each mechanism is testable without a model.

### 改得对 — are the hard errors actually gone?

* Mechanics: duplicated spaces, space before punctuation, missing space after a
  comma, `et al`, `e.g.`, `Fig 3`, repeated words, full-width digits.
* Spelling and usage: a conservative list, word-bounded, never fuzzy-matched.
* Grammar: only constructions with one grammatical reading (`these data is`,
  `comprised of`, `a number of X is`, `due to the fact that`).
* Chinese: half-width punctuation inside Chinese runs, `的的`, `……`,
  full-width parentheses/quotes, CJK↔Latin spacing.

Every one of these is a **strict truth-conditional equivalent**, which is why
they may be applied without asking. Anything that is not gets proposed instead.

### 说得像 — does it still read like a paper in this venue?

* `genre` is detected from the task text and the case hints (journal article,
  thesis, grant proposal, reviewer response, abstract, report), because the same
  sentence is correct in one and wrong in another.
* Register findings are split from edits: colloquialisms, hype, absolutist
  wording and first-person usage are **reported**, since every one of them is an
  authorial decision. Only unambiguous padding ("it is worth noting that") is
  removed automatically.
* The terminology table is built from the case's glossary first, then from
  definitions found in the text, then from repeated technical phrases and
  repeated Chinese n-grams. Variants of one term are grouped by a key that folds
  case, hyphens, spaces and slashes -- and deliberately **not** plurality.

### 没改坏 — did the polish strengthen, weaken or renumber anything?

This is the guard, and it runs on every edit, from every source (rule, term
sweep, abbreviation fix, or a model draft):

| Dimension | Compared as | A change means |
|-|-|-|
| numbers, percentages, ranges, statistics | multiset of tokens, per sentence and document-wide | reject |
| units attached to numbers | `(number, unit)` pairs | reject |
| citations | `[12]`, `\cite{}`, `\ref{}`, `\label{}`, `(Smith et al., 2021)` | reject |
| figure / table / equation / section pointers | normalised to `fig3`, `table2` (punctuation folded, digits not) | reject |
| inline and display math, code spans, URLs, DOIs | verbatim | reject |
| abbreviations and markup markers | case-insensitive multiset | reject |
| claim strength | hedge grade 0-5, plus intensifier and attenuator surfaces | reject |
| negation | English cues and every Chinese negation character | reject |
| quantifiers | lattice level (none/few/some/many/nearly-all/all/exclusive) | reject |
| causal framing | causal / correlational / contribution / conditional classes | reject |
| modality | obligation / ability / future classes | reject |
| content survival | share of original content terms still present | reject below 55 % |
| content novelty | share of revised content terms absent from the whole source document | reject above 40 % |
| length and sentence count | words and splitter sentence count | reject outside 0.55-1.75 / any split |

A **hard** violation reverts the offending edit and the sentence keeps the
author's original wording; it is logged in `blocked.json` with the violated
dimension, so the reviewer can see the boundary rather than infer it. A **soft**
finding is kept and surfaced.

One deliberate shortcut: if two strings differ only in their separators (spaces,
hyphens, slashes), the whole battery is vacuous -- the same characters in the
same order cannot change a number or a hedge -- so the edit passes on that
grounds alone. That is what lets `state of the art` → `state-of-the-art` through
without loosening the real checks.

### 讲得清 — can a third party decide whether each change should have been made?

Every change carries `before`, `after`, `change_type`, `rule_id`, a one-line
`reason`, a `risk`, and the character span in the **source** document. `verify`
re-reads the source from disk and asserts that the span still cuts the quoted
text, so the log cannot drift away from the manuscript it describes. `explain`
prints one change next to its guard evidence.

## 5. Input handling

`--input` accepts a directory, a `case.json`, or a bare manuscript file.

Recognised material formats: `.md`, `.txt`, `.tex`, `.rst`, `.csv`, `.json`
(flattened to prose with field labels kept as HTML comments), `.docx` (read
through `zipfile` + XML -- python-docx is not required), `.pdf` (bundled
extractor; `pdftotext`/`mutool` used instead when present).

`case.json` shapes that are resolved, in this order: `inputs`/`input`/`files`/
`materials`/`sources`/`text` (string, list, or list of objects), a sibling
`task.md`, a sibling glossary (`glossary.csv`, `glossary.json`, `术语表.csv`), and
failing all that every readable file next to the case ranked by prose length.
Relative paths with `..` and Windows separators are resolved; a missing declared
file is reported, never silently replaced.

`output_contract.fields` is honoured literally: each requested name is routed to
what the run actually produced, written as a top-level key of `result.json`, and
listed in `output_contract.satisfied` / `missing` / `empty`. A name with no route
becomes `null` and appears in `missing` -- it is never filled with prose that
looks like an answer.

## 6. Options that matter

```bash
--mode polish|audit|terms|auto   # audit = findings only, nothing is written back
--sections "Abstract,Methods"    # restrict the run to sections whose title matches
--draft draft.json               # model-layer revisions, guarded like any other edit
--allow-split                    # permit one sentence to become two
--max-edits-per-sentence N       # default 12; the rest become proposals
--lexicon path/to/pack.json      # replace the extended rule pack
```

`--draft` is the model layer, and it is optional: the rule layer alone produces
a complete deliverable. A draft is `{"sentence_id": "revised sentence", ...}`; it
replaces the whole sentence, and then faces exactly the same guard as a rule
edit. A draft that strengthens a hedge, moves a number or widens a quantifier is
rejected and the original sentence is kept. This is the "rewrite and audit as two
channels" design: the model may propose anything, the guard decides.

## 7. Honest limits

* **No translation.** `bilingual` pairs paragraphs only when the source already
  contains both languages; otherwise it reports `not_produced` with the reason.
  Producing the other language needs a model draft and a human check.
* **No semantic entailment.** The guard proves that the *marks* of a claim did
  not move (hedge grade, negation, quantifier, causal class). It does not prove
  that a new phrasing entails the old one. That is why high-risk rewrites are
  proposals, not edits.
* **Term extraction is heuristic.** Canonical spellings come from the case
  glossary first; without one, the most frequent surface wins. Case is rewritten
  automatically only for a declared term, an acronym, or an overwhelmingly
  dominant single token -- never for a multi-word phrase, because section titles
  and model names are legitimately capitalised while prose is not.
* **Rule pack coverage is finite.** The shipped pack is 686 rules plus 92 in
  code. Every `auto` rule that carries an example is audited against the guard by
  `selftest`; the rest rely on the runtime guard, which reverts anything that
  breaks an invariant.
* **PDF order.** Multi-column reading order is approximated from the content
  stream. Text is extracted faithfully; block order in a two-column scan may need
  a human eye.
* **Encoding.** UTF-8, GB18030, Big5, UTF-16 and Latin-1 are attempted in order,
  and a fallback that mangles non-ASCII text is reported in `input.notes`.

## 8. Maintenance

```bash
python3 scripts/paperpolish.py selftest            # 92 invariants, ~3 s
python3 scripts/audit_lexicon.py                   # every auto rule vs the guard
python3 scripts/paperpolish.py run --input examples/minimal/case.json --out /tmp/ex
```

`reference/DESIGN.md` explains why each guard dimension exists;
`reference/STYLE_GUIDE.md` is the rule policy, including what is deliberately not
touched; `reference/OUTPUT_SCHEMA.md` documents every field; and
`reference/TROUBLESHOOTING.md` lists the failure modes and the exact repair.
Adding a rule means adding a row to a table, and the rule pack is data, so a
domain expert can extend it without touching Python.

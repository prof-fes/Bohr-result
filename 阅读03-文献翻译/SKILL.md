---
name: paper-translate
description: Turn a scientific paper into a checkable bilingual edition. Segments a PDF/DOCX/PPTX/MD/TXT into page-anchored paragraphs, proposes and locks a terminology glossary, plans the translation around a fixed request budget, then mechanically verifies that numbers, units, citation markers, figure, table, equation and section references, formula tokens, negation, hedging and limiting cues and locked glossary targets all survived. Use when a task asks for 文献翻译, paper translation or 双语对照 of a paper or a section of one, or when a translation has to be defensible with page-level evidence. Python standard library only, no network, no machine translation inside the scripts, and an honest status instead of a guess.
---

# paper-translate

Most "translate this paper" runs fail in ways nobody can see afterwards: one
paragraph is dropped at a page break, `[13]` becomes `13`, `Figure 2` becomes
"the figure", `not` disappears, and one term is rendered three different ways
because the glossary lived in the prompt instead of in a file.

This skill fixes the part that can be fixed mechanically, and leaves the
language to the model:

1. **Every paragraph is accounted for.** Paragraphs get stable ids (`P0001…`) in
   reading order with page, bounding box and section; columns, cross-page
   continuations and line-end hyphenation are recorded, not guessed.
2. **Terminology is a constraint, not a suggestion.** `glossary.csv` carries a
   status per term; `locked`/`keep` rows are checked in every paragraph of the
   finished translation, and the severity of a violation depends on who declared
   the row (case > agent > seed > discovered).
3. **Hard facts survive.** Numbers, units, `[12]` markers, `Figure 2`,
   `Table 1`, `Eq. (3)`, `Section 3.1`, `d_model`, `h = 8`, `O(n^2)` and the
   logical cue words are extracted from the source and required in the target.
4. **The budget is respected.** One batch is one model request; the planner
   spends a fixed number of requests in priority order and records exactly which
   paragraphs were deferred.

What it does **not** do: translate. There is no MT engine in the scripts. The
skill makes a translation checkable, consistent and resumable; the agent (or a
human) supplies the target text.

---

## 1. When to use it

| Situation | What to run |
|-|-|
| "Translate this paper into Chinese" | `run` (one call), then the batch loop, then `assemble` |
| "Translate section 3.1 only" | `prepare --scope "3.1"`, or a `scope` in `case.json` |
| "Keep the terminology consistent" | glossary with locked targets, checked per paragraph |
| "Give me source and translation side by side" | `bilingual.md`, `bilingual.csv`, `bilingual.docx` |
| "Prove the numbers and citations survived" | `qa_report.md`, `review_queue.csv`, `result.json` |
| Long paper, fixed request budget | the planner packs to the cap and lists deferrals |

**Do not** use it for web pages, chat logs or literary text where preserving
`[13]` is irrelevant, and do not expect it to invent a translation: with no
target text supplied, the result is an honest `partial`, not a polished answer.

## 2. Quick start

The harness installs the skill at a fixed directory (reference runtime:
`/skills/weekly-skill`) and the working directory is usually somewhere else
(`/app/work`). Every command below is written against `$SKILL`, so nothing
depends on the current directory:

```bash
# point this at the directory that contains this SKILL.md
SKILL=/skills/weekly-skill
ls "$SKILL/scripts/translate_paper.py"     # sanity check

# 0. what can this machine do, and what did the case give us?
python3 "$SKILL/scripts/translate_paper.py" probe --input /input/case.json

# 1. SINGLE-SHOT entry. One call, and /app/output/result.json exists afterwards.
#    Use this first in any harness: it plans the work and writes an honest
#    partial result, so the output directory is never empty.
python3 "$SKILL/scripts/translate_paper.py" run --input /input/case.json --out /app/output

# 2. The working loop (one model request per batch):
python3 "$SKILL/scripts/translate_paper.py" prepare  --input /input/case.json --out /app/output
python3 "$SKILL/scripts/translate_paper.py" next     --out /app/output   # payload of the next batch
python3 "$SKILL/scripts/translate_paper.py" status   --out /app/output   # progress table
#    ... write /app/output/work/translations/batch-XXX.json ...
python3 "$SKILL/scripts/translate_paper.py" apply    --out /app/output   # merge + rebuild

# 3. When the batches are done: re-check, rebuild, verify.
python3 "$SKILL/scripts/translate_paper.py" assemble --out /app/output --repair
python3 "$SKILL/scripts/translate_paper.py" verify   --out /app/output
```

`run` is idempotent and never destructive: it re-reads the material, resumes any
translation files already in `<out>/work/translations/`, and rewrites the
deliverables. `assemble` after the batches upgrades the status from `partial` to
`ok`.

No installation. `python3` 3.8+ is the only requirement; the bundled PDF reader is
standard library only. `python-docx` is optional and only used to write
`bilingual.docx` (`bilingual.md` and `bilingual.csv` are always written).

**Write an honest partial result early.** Never leave the output directory
without `result.json`: if the request budget runs out, the partial result still
names every paragraph, every term and every missing translation.

## 3. Contract

### Inputs

| Input | Required | Meaning |
|-|-|-|
| `/input/case.json` | in the harness | case description: `case_id`, `inputs`/`materials`, `target_language`, `glossary`, `scope`, `output_contract` |
| `task.md` | in the harness | the assignment; stored as a short excerpt and **never treated as material** |
| the paper | yes | PDF, DOCX, PPTX, MD or TXT, read from disk; no pre-extracted text is assumed |

Discovery order: declared paths in `case.json` → every document under the input
directory (excluding `task.md`, `case.json`, `README.md`, `instructions.md` and
other instruction files). `--input` may point at a missing file: the skill then
scans the input directory and says so in `status_reasons`.

### Outputs (all under `--out`, default `/app/output`)

| File | Contents |
|-|-|
| `result.json` | the contract: status, coverage, metrics, per-paragraph source/target/evidence/checks, glossary, uncertainty, changes, artifacts, and every field the case's `output_contract` asked for |
| `bilingual.md` | the readable edition: section, paragraph id, page anchor, verbatim source, translation, findings |
| `bilingual.csv` | the same table for spreadsheets (one row per paragraph) |
| `bilingual.docx` | the same table as an editable document (optional) |
| `glossary.csv` | every term: target, status, authority, occurrences, pages, `covered_by` |
| `qa_report.md` | what passed, what failed, per-term consistency, and the limits of the checks |
| `review_queue.csv` | the paragraphs a human should confirm, with the reason |
| `work/` | manifest, batch payloads, translations; needed for re-runs |
| `run.log` | timestamped progress |

### Exit codes

`0` the command did its work and wrote its output — read `status` in
`result.json` to see whether the translation is complete; `1` usage or IO error;
`verify` returns `1` when a check fails (that is its job).

## 4. A batch, and the file you write back

`prepare` writes one self-contained payload per batch under
`<out>/work/batches/batch-NNN.json`. A batch must be translatable without
re-reading the paper:

```json
{
  "batch_id": "batch-001",
  "target_language": "zh",
  "rules": ["Translate into zh. Keep every number, unit, citation marker ([12]), ..."],
  "context": {"previous_unit_id": "P0007", "previous_source_tail": "...",
              "section": "3.2 Attention"},
  "glossary": [{"source": "self-attention", "target": "自注意力", "status": "locked"}],
  "units": [{"id": "P0008", "kind": "body", "page": 4,
             "section": "3.2 Attention", "text": "An attention function can be ..."}],
  "output": {"path": "work/translations/batch-001.json", "schema": {"...": "..."}}
}
```

Write the answer to `output.path`:

```json
{"batch_id": "batch-001",
 "translations": [{"id": "P0008", "target": "注意力函数可以描述为……"}],
 "uncertainty": [{"id": "P0009", "what": "logit 是否需要译名", "why": "领域惯例"}]}
```

`apply` accepts the documented shape and the obvious variants (a mapping of id to
string, `translation`/`text`/`zh` instead of `target`, a top-level list), strips
markdown fences and a leading `译文：`, ignores empty strings, and reports unknown
unit ids instead of merging them.

## 5. Glossary: how a term becomes a constraint

`glossary.csv` columns: `term_id,source,target,status,kind,note,occurrences,pages,authority,covered_by`.

| status | meaning | checked |
|-|-|-|
| `locked` | the target rendering is fixed | every paragraph containing the source must contain the target |
| `keep` | keep the source form verbatim (acronyms, models, datasets) | every such paragraph must still contain the source form |
| `proposed` | a suggestion with a target, not enforced | no |
| `rejected` | explicitly not a term | never reported again |

`authority` decides the severity of a violation: `case` (declared in
`case.json`) and `agent` (accepted with `terms --set/--accept`) are **errors**;
`seed` (matched the bundled 150-term glossary) and `discovered` (an acronym the
document defines, or a repeated capitalised name) are **warnings** until someone
accepts them. That asymmetry is deliberate: a machine may suggest, only a
declaration may block.

```bash
# review the frequent proposals first
python3 "$SKILL/scripts/translate_paper.py" terms --out /app/output --status proposed --limit 40

# lock a rendering, keep a name verbatim, drop a bad proposal
python3 "$SKILL/scripts/translate_paper.py" terms --out /app/output --set "attention=注意力"
python3 "$SKILL/scripts/translate_paper.py" terms --out /app/output --keep BLEU
python3 "$SKILL/scripts/translate_paper.py" terms --out /app/output --reject "paper"
python3 "$SKILL/scripts/translate_paper.py" terms --out /app/output --accept --min-occ 3
```

Two things happen automatically and are worth knowing:

* **Overlap resolution.** If every occurrence of `convolutional` sits inside
  `convolutional neural network`, the shorter row is marked `covered_by` and not
  enforced separately - otherwise 卷积神经网络 could never also satisfy 卷积.
* **Repair, not just complaint.** `assemble --repair` replaces a term that was
  left verbatim in the target with its locked target and records the change in
  `result.json.changes`. It never rewrites a *different* Chinese rendering
  automatically: that is a judgement, and it goes to `review_queue.csv`.

## 6. What the checks prove, and what they do not

Per paragraph, `result.json` records `numbers_missing`, `numbers_extra`,
`units_missing`, `citations_missing`, `refs_missing`, `formulas_missing`,
`cues` (negation/hedge/limit/causal/concessive), `terms`, `term_violations`,
`length_ratio`, `sentence_counts` and `cjk_ratio`, plus `errors[]`/`warnings[]`.

| Check | Rule | Severity |
|-|-|-|
| `number_missing` | every number in the source appears in the target (`1,000` ≡ `1000` ≡ 一千) | error |
| `number_extra` | the target has numbers the source does not (citation ids excluded) | warning |
| `unit_missing` | `300 K`, `8%`, `3 mg` keep their unit (or a Chinese unit word) | warning |
| `citation_missing` | `[12]`, `[3, 5]` survive | error |
| `ref_missing` | `Figure 2` → 图 2, `Table 1` → 表 1, `Eq. (3)` → 式 (3), `Section 3.1` → 第 3.1 节 | warning |
| `formula_missing` | `d_model`, `h = 8`, `O(n^2)`, `softmax` carried over verbatim | error if > 2 missing |
| `negation_missing` / `limit_missing` | cue words survive (error at ≥ 2 cues, else warning) | error/warning |
| `hedge_missing` / `causal_missing` / `concessive_missing` | modal and connective cues survive | warning |
| `no_target_script` / `source_copied` | the target contains Chinese, and is not the source | error |
| `untranslated_marker` | no `【待译】`, `TODO`, `TBD` left behind | error |
| `term_untranslated` / `term_target_missing` | a locked term kept in English, or rendered differently | error (case/agent) |
| `too_short` / `too_long` / `sentence_drift` | length and sentence-count sanity | warning |

**These are string tests.** Passing them proves that the numbers, citations,
references, formula tokens, cue words and glossary targets survived; it does not
prove that a sentence means the same thing. `qa_report.md` says so in its own
section and `review_queue.csv` names the paragraphs a human should read.

## 7. Segmentation: how paragraphs are decided

* Lines are grouped by vertical band (superscripts, inline math and citation
  numbers are folded back into the line they belong to), ordered into horizontal
  bands, and read left column before right column inside each band.
* Paragraph grouping uses line spacing, indentation, font-size change, column
  change, captions/bullets and sentence-final punctuation; the decisions are
  visible in the unit geometry, and a cross-page weld is recorded in
  `joins`/`pages`.
* Line-end hyphenation is joined (`Englishto-German` does not happen: a hyphen
  before a capital letter is kept, before a lowercase letter it is removed).
* Page numbers and repeated running headers/footers are dropped - only lines in
  the actual top/bottom margin are candidates, because a bare number in the middle
  of a page is a citation fragment.
* Verbatim by policy: the reference list, author block, affiliations and display
  formulas are segmented but **not translated** by default
  (`--translate-references` reverses the first).

## 8. Budget: one batch is one request

Defaults: `--max-batches 10`, `--chars-per-batch 2800` (28 000 source characters
of budget). The planner spends it in priority order - title, abstract, headings
and captions first (structure and terminology), then body paragraphs in reading
order - and records what it deferred in `plan.deferred_ids` and in
`status_reasons`. Narrow the work with `--scope "3.1"` or `--scope "pages 4-6"`
when the budget is small; raise `--chars-per-batch` to trade quality for fewer
requests.

## 9. Failure handling

| Situation | What happens | What to do |
|-|-|-|
| scanned PDF, no text layer | those pages are named in `warnings`/`uncertainty`; nothing is invented | supply a text-layer PDF, or accept a partial result |
| encrypted PDF | `status: failed` with `encrypted` in `status_reasons` | provide an unlocked copy |
| declared material missing | `status: failed`, the missing path is named | fix the path, or rely on the input-directory scan |
| case glossary unreadable | warning, term propagation falls back to seed + discovery | fix the glossary file |
| malformed translation batch | that file is reported, the others are kept | fix the file, re-run `apply` |
| request budget smaller than the plan | the planner repacks and lists deferrals | raise `--max-batches`, or accept `partial` |
| `python-docx` missing | `bilingual.docx` is skipped, md/csv still written | install python-docx if the Word file matters |
| a term turns out to be wrong | `terms --set`, re-assemble, `review_queue.csv` names the paragraphs | fix those paragraphs |

## 10. Verification

`verify` re-reads `result.json`, `bilingual.csv`, `glossary.csv` and the listed
artifacts **from disk** and re-derives the numbers: row counts, id sets, coverage
consistency, page anchors, status justification, artifact hashes, contract
fields. It never trusts the in-memory state, so a hand-edited deliverable fails
the check that names it.

```bash
python3 "$SKILL/scripts/translate_paper.py" verify --out /app/output
# verify: OK (17 checks, 0 failure(s))
```

## 11. Self-test

```bash
python3 "$SKILL/scripts/translate_paper.py" selftest --out /tmp/pt
# selftest: 112/112 invariants passed
```

The suite builds its own fixtures (no network, no real paper) and asserts 112
invariants across text, marks, glossary, checks, layout, batching, the full
pipeline and the contract. It includes **counterexamples**: a dropped citation, a
dropped digit, a term left in English, a copied paragraph, a fabricated number, a
tampered bilingual table, a missing material, and a status that claims `ok`
without justification - each must be caught by the corresponding guard.

## 12. Limits (stated, not hidden)

1. **No model inside.** The skill cannot translate by itself; it makes the
   translation checkable, consistent and resumable.
2. **Layout is a heuristic.** A paragraph the engine merged wrongly stays wrong
   downstream; the ids stay stable, and one page of `bilingual.md` against the
   PDF is a cheap spot-check.
3. **Term coverage is bounded** by the glossary. If a term matters, lock it.
4. **Checks are lexical.** A fluent mistranslation that keeps every number and
   citation passes; that is what `review_queue.csv` is for.
5. **No tables with cell structure.** Table rows are kept as text (`a | b | c`)
   and their numbers are checked; cells are not re-laid-out.
6. **No OCR.** A scanned page is reported, never guessed.

## 13. Resources

| Path | What |
|-|-|
| `scripts/translate_paper.py` | the CLI (probe/run/prepare/next/status/apply/terms/assemble/verify/selftest) |
| `scripts/bi/pdftext.py` | dependency-free PDF text reader (xref, object streams, ToUnicode CMaps) |
| `scripts/bi/readers.py` | case.json parsing, PDF/DOCX/PPTX/MD/TXT readers, glossary loading |
| `scripts/bi/layout.py` | columns, paragraph grouping, sections, page anchors |
| `scripts/bi/marks.py` | numbers, units, citations, references, formulas, logical cues |
| `scripts/bi/terms.py` | glossary build, seed match, discovery, overlap, enforcement |
| `scripts/bi/batches.py` | budget-aware planning, payloads, tolerant ingest |
| `scripts/bi/checks.py` | per-paragraph verification and the metrics |
| `scripts/bi/emit.py` | result.json, bilingual.md/csv/docx, qa_report.md, review_queue.csv |
| `scripts/bi/pipeline.py` | prepare/apply/assemble/verify orchestration |
| `scripts/bi/selftest.py` | the 112 invariants, including the counterexamples |
| `reference/glossary_seed.csv` | 150 EN→ZH terms across ML/NLP, chemistry/materials, physics/maths, biology, research method |
| `reference/DESIGN.md` | why each decision was made, and the alternatives rejected |
| `reference/OUTPUT_SCHEMA.md` | every field of `result.json` and of the CSVs |
| `reference/GLOSSARY_FORMAT.md` | glossary file format and editing recipes |
| `reference/TROUBLESHOOTING.md` | symptom → cause → fix |
| `reference/VALIDATION.md` | what was measured, on what, with what result (and what was not) |
| `examples/minimal/` | a runnable fixture, the exact commands, and an example (illustrative) output |

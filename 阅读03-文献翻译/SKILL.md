---
name: paper-bilingual-translator
description: Translate a scientific document into a reviewed bilingual, glossary-locked edition. Splits a PDF/DOCX/PPTX/TXT into stable page-anchored paragraphs, extracts and locks a terminology glossary, hands the agent self-contained translation batches, then verifies numbers, units, citation markers, figure/table/section references, negation, limitations and term consistency paragraph by paragraph. Use when a task asks for 文献翻译 / paper translation / bilingual 对照 of a paper or a section of it, or when a translation has to be defensible with page-level evidence. Runs with the Python standard library only, keeps references and formulas verbatim by policy, and reports what it could not read instead of guessing.
---

# paper-bilingual-translator

A paper translation that cannot be checked is not a deliverable. This skill turns
"translate this paper" into a pipeline with three guarantees:

1. **Every paragraph is accounted for.** Paragraphs get stable ids (`U0001…`) in
   reading order, with page, bounding box and section. Nothing is silently
   dropped, merged twice or renumbered.
2. **Terminology is enforced, not suggested.** A glossary is a file with
   statuses; `locked` terms are checked in every paragraph of the finished
   translation and violations fail the run.
3. **Hard facts survive.** Numbers, units, `[13]` citation markers, `Figure 2`,
   `Table 1`, `Eq. (3)`, inline math and negation/limitation cues are extracted
   from the source and required in the target.

The skill does the deterministic work (segmentation, glossary, batching, checks).
**You do the translation.** That division is deliberate: the model is good at
producing the target language and bad at not losing a `[13]`.

---

## 1. When to use it

| Situation | This skill |
|-|-|
| "Translate this paper into Chinese" | full pipeline, page-anchored bilingual output |
| "Translate section 3.1 only" | `case.json` scope, or `--max-units` plus a scope key |
| "Keep the terminology consistent" | glossary with locked targets, checked per paragraph |
| "Give me the original and the translation side by side" | `bilingual.md` / `bilingual.csv` / `bilingual.docx` |
| "Prove the numbers and citations are intact" | `qa_report.md`, `review_queue.csv`, per-unit `checks` in `result.json` |
| Long paper, fixed request budget | batch planner packs to a request cap automatically |

**Do not** use it for: web pages, chat logs, or text without a document wrapper;
literary translation where "keep the numbers" is not a requirement; or as a
machine-translation engine — it has no model and never invents a translation.

## 2. Quick start

```bash
# 0. what can this machine do?
python3 scripts/translate.py probe

# 1. parse the input, extract terms, plan the work
python3 scripts/translate.py prepare --input /input/case.json --out /app/output

# 2. work through the batches (one model request per batch)
python3 scripts/translate.py next  --out /app/output          # prints the next payload
python3 scripts/translate.py status --out /app/output         # progress table

# 3. after writing work/translations/batch-XXX.json
python3 scripts/translate.py ingest   --out /app/output       # validate coverage
python3 scripts/translate.py verify   --out /app/output       # run the checks
python3 scripts/translate.py assemble --out /app/output       # build every deliverable
```

No installation. `python3` 3.8+ is the only requirement; the bundled PDF engine is
standard library only. Optional extras are picked up if present (none are needed).

**The loop you actually run:** `prepare` once → for each batch, read
`work/batches/batch-NNN.json`, write `work/translations/batch-NNN.json`, and
`ingest` to confirm → `assemble` at the end → if `verify` reports errors, fix the
named paragraphs and `assemble` again (translation files are keyed by unit id, so
re-assembling never loses work).

## 3. Invocation contract

### Inputs

| Input | Required | Meaning |
|-|-|-|
| `/input/case.json` | in the harness | case description; read for `case_id`, `inputs`/`pdf`, `target_language`, `glossary`, `scope`, `output_contract` |
| `task.md` | in the harness | task text; stored as a short excerpt, never executed |
| the document | yes | PDF, DOCX, PPTX, TXT or MD; read from disk, **no** pre-extracted text is assumed |

Discovery order: `--doc` paths → case `inputs` → every document under the input
directory. `--input` may point at a missing file; the skill then scans the input
directory rather than failing.

### Outputs (all under `--out`, default `/app/output`)

| File | Contents |
|-|-|
| `result.json` | the contract-bearing result: per-paragraph source/target/evidence, glossary, checks, coverage, uncertainty |
| `bilingual.md` | human-readable 对照: id + anchor + verbatim source + translation, per paragraph |
| `bilingual.csv` | the same table for spreadsheets; one row per paragraph |
| `bilingual.docx` | the same table as an editable Word file (when `python-docx` is present) |
| `glossary.csv` | every term, its target, its status, occurrence count, pages, and whether a longer term covers it |
| `qa_report.md` | what passed, what failed, per-term consistency rates, and the limits of the checks |
| `review_queue.csv` | the paragraphs a human should confirm, with the reason |
| `work/` | segments, batch payloads, translations, manifest; needed for re-runs |
| `run.log` | timestamped progress and every diagnostic |

### Exit codes

`0` success · `3` partial (units missing, or checks failed) · `2` nothing to
translate · `1` unexpected error (traceback in `run.log`; partial outputs are
still written).

## 4. What a batch looks like

`prepare` writes one JSON payload per batch. It is self-contained on purpose — a
batch must be translatable without re-reading the paper:

```json
{
  "batch_id": "batch-001",
  "target_language": "zh",
  "glossary": [{"source": "encoder", "target": "编码器", "status": "locked"}],
  "context": {"previous_unit_id": "U0007", "previous_source_tail": "...",
              "previous_target_tail": "..."},
  "units": [{"id": "U0008", "kind": "heading", "page": 2,
             "section": "3.1 Encoder and Decoder Stacks",
             "text": "3.1 Encoder and Decoder Stacks"}],
  "rules": ["Translate into …", "Use the glossary targets verbatim …"],
  "output": {"path": "work/translations/batch-001.json", "schema": {…}}
}
```

Write the answer to the path in `output.path`:

```json
{"batch_id": "batch-001",
 "translations": [{"id": "U0008", "target": "3.1 编码器与解码器堆叠"}],
 "uncertainty": [{"id": "U0009", "what": "…", "why": "…"}]}
```

`ingest` accepts the documented shape and the obvious variants (a mapping of id to
string, `translation`/`text`/`zh` instead of `target`), so a good batch is never
discarded over its envelope. Unknown unit ids are reported, not merged.

## 5. Glossary: how a term becomes a constraint

`glossary.csv` columns: `term_id,source,target,status,kind,occurrences,pages,note,covered_by`.

| status | meaning | enforced |
|-|-|-|
| `locked` | the target rendering is fixed | yes — every paragraph containing the term must use it |
| `keep` | keep the source form verbatim (acronyms, model names) | yes — the source form must appear |
| `proposed` | a suggestion with a target, not yet enforced | no |
| `rejected` | explicitly not a term | never reported again |

Terms are proposed from three evidence sources: terms the case supplied
(authoritative, locked immediately), matches against the bundled seed glossary
(`reference/glossary_seed_ml.csv`, ~220 CS/ML terms), and terms discovered in the
document itself (acronyms, `Full Name (ABC)` definitions, repeated capitalised
phrases). Every row carries `occurrences` and `pages` so a reviewer can see why it
is there.

```bash
# review the high-frequency proposals first
python3 scripts/translate.py terms --out /app/output --status proposed --limit 40

# lock a term, keep a name, drop a bad suggestion
python3 scripts/translate.py terms --out /app/output --set "attention=注意力"
python3 scripts/translate.py terms --out /app/output --keep BLEU
python3 scripts/translate.py terms --out /app/output --reject "paper"
python3 scripts/translate.py terms --out /app/output --accept --accept-min 3
```

Two things happen automatically and are worth knowing:

* **Overlap resolution.** If every occurrence of `convolutional` sits inside
  `convolutional neural network`, the shorter term is marked `covered_by` and not
  enforced separately — otherwise 卷积神经网络 could never also contain 卷积的.
  Partial coverage keeps both: a term only applies to a paragraph if it has an
  occurrence outside the longer term.
* **No silent locking of debatable renderings.** Seed rows whose note starts with
  `confirm` (e.g. whether to keep *Transformer* in Latin script) are skipped by
  `--accept`; they stay `proposed` and appear in the payload as suggestions.

## 6. What the checks prove, and what they do not

Per paragraph, `checks` records: `numbers_ok`, `citations_ok`, `refs_ok`,
`negation_ok`, `glossary_ok`, `length_ratio`, plus `errors[]`/`warnings[]`.

| Check | Rule | Severity |
|-|-|-|
| `number_missing` | every number in the source appears in the target (`1,000` ≡ `1000`) | error |
| `number_extra` | the target has numbers the source does not | warn |
| `citation_missing` | `[13]`, `[5, 2, 35]` survive | error |
| `ref_missing` | `Figure 2` → 图 2, `Table 1` → 表 1, `Eq. (3)` → 式 (3), `Section 3.1` → 第 3.1 节 | warn |
| `formula_token_missing` | `N = 6`, `d_model`, `h = 8`, `x^2` carried over verbatim | warn/error |
| `negation_missing` | source has a negation cue, target has none | error (≥2 cues) / warn |
| `limitation_missing` | only/except/unless/however/… dropped | warn |
| `not_translated` / `no_target_script` | target equals source, or contains no Chinese | error |
| `length_ratio` | target length vs source length outside a sane band | warn |
| `term_inconsistent` | a locked term does not use its locked target | error |
| `table_row_count` / `table_col_count` / `table_numbers` | a table keeps its shape and its numeric cells | error |
| `source_hyphen_join` | the extractor welded words where a line-end hyphen was (`Englishto-German`) | warn |

**These are string tests.** Passing them proves the numbers, citations,
references, terms and negation markers survived; it does not prove the sentence
means the same thing. `qa_report.md` says so in its own section, and
`review_queue.csv` lists what a human should confirm.

## 7. Segmentation: how paragraphs are decided

The bundled layout engine reconstructs reading order (columns, gutters) and groups
lines into paragraphs. Some PDFs defeat it and come back almost entirely as
single-line blocks; the skill then rejoins lines by geometry:

* same page, same font size, left edge not moving right (an indent starts a new paragraph);
* vertical gap consistent with line spacing rather than a paragraph gap;
* the previous line does not end a sentence on a short (ragged-right) line;
* bullet-led lines keep their body lines.

Two duplications are removed because they are routine: an abstract detected both
as front matter and as a body paragraph, and a title arriving as both front matter
and as the first heading. Words that belong to a figure (short labels inside a
small image region) are kept out of the translation and counted in `run.log`.

Verbatim by policy (a decision, not an omission): author list, reference list,
display formulas. Turn reference translation on with `--translate-references` if
the task asks for it.

## 8. Failure handling

| Situation | What happens | What to do |
|-|-|-|
| scanned PDF, no text layer | pages reported in `uncertainty`; OCR is probed and named if absent | supply a text-layer PDF, or accept a partial result; the page is never guessed |
| encrypted PDF | opened when the standard handler allows; the note is in `run.log` | provide an unlocked copy |
| two-column layout | columns separated by real gutters before paragraph grouping | check one page in `bilingual.md` |
| request budget smaller than the plan | planner repacks to `--max-batches` (default 40) and logs it | raise `--max-chars` or narrow the scope |
| a batch is malformed JSON | `ingest` reports the file and keeps the other batches | fix that file, re-run `ingest` |
| a term turns out to be a bad rendering | change it with `terms --set`, re-assemble; `review_queue.csv` names the affected paragraphs | fix those paragraphs |
| `status: partial` | `status_reasons` says why; nothing is hidden | read `qa_report.md`, fix, re-assemble |

## 9. Limits (stated, not hidden)

1. **No model inside.** The skill cannot translate by itself; it makes the
   translation checkable and consistent.
2. **Layout is a heuristic.** A paragraph the engine merged wrongly will be
   wrong consistently downstream — spot-check one page.
3. **Term coverage is bounded.** Terms not in the case, the seed or the discovery
   rules are not enforced. `glossary.csv` is the whole list; if a term matters,
   add it.
4. **Checks are lexical.** A fluent mistranslation that keeps every number and
   citation passes. That is why `review_queue.csv` exists.
5. **Budget.** One batch is one model request; with the default packing a 15-page
   paper is about 33 batches and a 16-page dense two-column paper about 39.

## 10. Resources

| Path | What |
|-|-|
| `scripts/translate.py` | the CLI (prepare/next/status/ingest/terms/verify/assemble/probe/selftest) |
| `scripts/translator/` | ingest, units, glossary, batches, checks, assemble, selftest |
| `scripts/pdfkit/` | dependency-free PDF engine (text, columns, tables, formulas, references) |
| `reference/glossary_seed_ml.csv` | ~220 CS/ML EN→ZH terms, each marked `proposed` or `keep` |
| `reference/DESIGN.md` | why each decision was made, and the alternatives rejected |
| `reference/OUTPUT_SCHEMA.md` | every field of `result.json` |
| `reference/GLOSSARY_FORMAT.md` | glossary file format and editing recipes |
| `reference/TROUBLESHOOTING.md` | symptom → cause → fix |
| `examples/minimal/` | a runnable fixture, the exact commands, and an example (illustrative) output |

`python3 scripts/translate.py selftest` builds its own synthetic fixture and
asserts 46 invariants, including that every check fires on a deliberately broken
pair — a rule that never fires is worthless. It uses no network and no real paper.

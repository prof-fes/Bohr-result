# Output schema

Everything `paper-translate` writes, field by field. All files are UTF-8 without
BOM; the CSVs use RFC-4180 quoting and `\n` line endings.

## 1. `result.json`

| Field | Type | Meaning |
|-|-|-|
| `schema` | string | `paper-translate/result/2` |
| `skill` | object | `{name, version}` |
| `case_id` | string/null | the case id from `case.json` |
| `status` | string | `ok` (all translatable paragraphs translated, 0 errors) · `partial` (still missing paragraphs or check errors) · `failed` (no usable material) |
| `status_reasons` | string[] | why the status is not `ok`; empty for `ok` |
| `gaps` | string[] | structural gaps (missing declared material, deferred batches) |
| `target_language` | string | `zh` unless the case says otherwise |
| `document` | object | `{path, kind, page_count, source_sha256, characters}` |
| `task` | string | the assignment excerpt stored for the reviewer (never translated) |
| `summary` | object | counts and rates a reviewer reads first |
| `coverage` | object | `units_total`, `units_translatable`, `units_translated`, `coverage_rate`, `char_coverage_rate`, `by_kind` |
| `metrics` | object | the full metric set (see below) |
| `checks` | object | fidelity rates and error/warning counts |
| `sections` | object[] | `{name, key, page}` in reading order |
| `paragraphs` | object[] | one entry per translatable paragraph (see below) |
| `glossary` | object[] | the glossary rows (same columns as `glossary.csv`, plus `unit_ids`) |
| `uncertainty` | object[] | `{unit_id?, what, why}` |
| `changes` | object[] | edits the skill made itself (term repairs) |
| `sources` | object[] | the material(s) read, with sha256 |
| `evidence` | object | how to reproduce a location (page, bbox, source_sha256) |
| `limits` | string[] | the stated limits of the checks |
| `contract` | object | every field name from the case's `output_contract`, with the value that fills it |
| `missing_contract_fields` | string[] | contract fields the skill could not fill (value is `null`) |
| `plan` | object | `{batches, budget, deferred_ids, scope}` |
| `artifacts` | object[] | `{role, path, bytes, sha256}` for every other deliverable |
| `generated_at` | string | ISO-8601 local time |

### `paragraphs[]`

| Field | Meaning |
|-|-|
| `id` | `P0001`… in reading order |
| `kind` | `title`, `heading`, `abstract`, `body`, `list`, `caption`, `table`, `formula` |
| `page`, `pages` | first page / all pages the paragraph spans |
| `section` | section path, e.g. `3 Model Architecture > 3.2 Attention` |
| `source` | verbatim source text after line-join normalisation |
| `target` | the supplied translation, or `""` when untranslated |
| `status` | `translated` / `untranslated` |
| `evidence` | `{page, pages, section, section_key, bbox, source_sha256, sentence_ids}` |
| `checks` | the measured facts (see `metrics`) |
| `errors[]`, `warnings[]` | `{code, detail}` |

### `metrics` / `checks`

| Key | Meaning |
|-|-|
| `units_total`, `units_translatable`, `units_translated` | counts |
| `coverage_rate`, `char_coverage_rate` | paragraph / character coverage |
| `numbers_checked`, `numbers_missing`, `number_fidelity_rate` | numbers survive |
| `citations_checked`, `citations_missing`, `citation_fidelity_rate` | `[12]` markers survive |
| `refs_checked`, `refs_missing`, `ref_fidelity_rate` | `Figure 2` etc. survive |
| `enforced_terms`, `term_occurrences_checked`, `term_violations`, `term_consistency_rate` | glossary enforcement |
| `errors`, `warnings` | finding counts |
| `by_kind` | `{kind: {translated, total}}` |

Rates are `null` when nothing was checked (better than a fake `1.0`).

## 2. `bilingual.csv`

Header: `unit_id,page,pages,section,kind,source_chars,target_chars,source,target,status,errors,warnings,terms`.

One row per translatable paragraph, in reading order. `errors`/`warnings` are
`|`-joined codes; `terms` lists the glossary sources that occur in the paragraph.

## 3. `bilingual.md`

Per section: a `##` heading, then per paragraph a `###` line with the id, page
anchor (or nothing for text inputs) and kind, then `**EN**` and `**ZH**` lines,
then a `_checks:_` line when something fired. Untranslated paragraphs carry
`**待译**` on purpose.

## 4. `glossary.csv`

`term_id,source,target,status,kind,note,occurrences,pages,authority,covered_by`

* `status`: `locked` / `keep` / `proposed` / `rejected`
* `authority`: `case` / `agent` / `seed` / `discovered`
* `occurrences`: matches in the segmented source
* `pages`: pages the term occurs on
* `covered_by`: a longer term that contains every occurrence, or empty

## 5. `review_queue.csv`

`unit_id,page,section,kind,severity,reason,source_excerpt,target_excerpt`

`severity` is `high` (error or untranslated), `medium` (warning) or `info`.
Reasons are prefixed `E:` (error), `W:` (warning) or `cue:` (a logical cue that
did not survive).

## 6. `qa_report.md`

Status table, coverage by kind, findings grouped by code, glossary violations,
the enforced glossary, the result of `verify` (when requested), the limits of the
checks, and the commands to fix a finding.

## 7. `work/manifest.json`

The state that makes re-runs cheap: `case`, `config`, `document`, `documents`,
`units` (with text, bbox, section, sentences, mark counts), `glossary`, `plan`,
`translations`, `changes`, `uncertainty`. `assemble` reads it and never re-parses
the PDF, which is why it takes well under a second.

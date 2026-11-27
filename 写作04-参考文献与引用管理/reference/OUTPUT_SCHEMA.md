# `result.json` schema

Every run writes `result.json` into the output directory. Fields marked **R** are
required and always present (possibly `null` for a failed run); the rest are present
when they apply.

## Top level

| Field | Type | Meaning |
|-|-|-|
| `case_id` | R string | from `case.json`; falls back to the case directory name |
| `skill` | R object | `{name, version, description}` |
| `status` | R string | `ok` · `partial` · `failed` |
| `status_reasons` | R list | one line per reason the run is not `ok`; empty when `ok` |
| `summary` | R object | counts: records, cited, markers, rewritten, unresolved, entries, style, duplicates, findings, verification |
| `input` | R object | `path`, `case_file`, `manuscript`, `manuscript_format`, `manuscript_stats`, `libraries`, `library_formats`, `records_read`, `list_entries_parsed`, `list_detected_style`, `other_files`, `notes`, `warnings`, `task_chars` |
| `deliverable` | R object | file names actually written: `manuscript`, `reference_list`, `reference_list_markdown`, `cleaned_library`, `editable`, `format` |
| `manuscript_fixed` | R string | the full corrected manuscript (what was written to disk) |
| `reference_list` | R list | rendered entries, in final order |
| `reference_list_text` | string | the same, newline-joined |
| `target_style` | R object | `id`, `label`, `kind`, `sort`, `max_authors`, `pages_dash`, `intext_example`, `style_source`, `style_candidates`, `supported` |
| `citation_map` | R list | one row per marker, see below |
| `numbering` | R object | `order`, `records`, `marker_changes`, `record_changes`, `unresolved`, `dropped`, `problems` |
| `number_map` | object | `rid → {number, title, key}` |
| `dedupe` | object | `summary`, `clusters`, `near_misses`, `rules` |
| `placement` | object | `findings`, `summary` |
| `verification` | R object | see below; `passed` is the single boolean to check |
| `changes` | R object | `in_text`, `reference_entries`, `counts` |
| `diff` | string | unified diff of the manuscript |
| `bibtex` | string | the cleaned library as BibTeX |
| `library_cleaned` | list | rids of every record after merging |
| `sources` | list | `{role, file, format, records}` per input file |
| `runtime` | object | `seconds`, `python`, `skill_version`, `mode` (`offline`/`online`) |
| `artifacts` | R list | `{name, bytes, sha256}` for every written file |
| `uncertainty` | R list | `{kind, needs_human, detail, evidence?}` |
| `gaps` | R list | what the case did not provide, or what the input format cannot carry |
| `blocked` | R list | edits attempted and refused (e.g. overlapping splice) |
| `report_markdown` | string | the content of `report.md` |
| `output_contract` | R object | `fields`, `satisfied`, `missing`, `empty` |
| *(contract fields)* | | one top-level key per `output_contract.fields` entry |

## `citation_map[]`

```json
{
  "marker_id": "M0003",
  "raw": "[2]",
  "rewritten": "[1]",
  "kind": "numeric",
  "block_id": "b003",
  "sentence_id": 0,
  "section": "Title > 1 Introduction",
  "source_start": 79,
  "source_end": 82,
  "numbers_before": [2],
  "numbers_after": [1],
  "records": [{"rid": "R003", "title": "Attention is All you Need", "year": "2017", "doi": null}],
  "evidence_sentence": "Sparse attention reduces the quadratic cost …",
  "status": "resolved"
}
```

`source_start`/`source_end` are offsets into the **original** manuscript file, so
`source[start:end] == raw` holds for every row and `verify` checks it.

`kind` is one of `numeric`, `narrative_numeric`, `author_year`,
`narrative_author_year`, `superscript`, `tex_super`, `unicode_super`, `cite_command`,
`pandoc`.

## `verification`

| Field | Meaning |
|-|-|
| `passed` | R boolean — all checks green |
| `checks` | map of check name → boolean |
| `failures` | human-readable list; empty when passed |
| `spans` | `{checked, mismatched[], ok}` — the change log still cuts the source |
| `conservation` | `{identical, diff_chars, first_difference?}` — prose unchanged |
| `continuity` | `{ok, problems[], records, markers, entries_rendered}` |
| `residual_duplicates` | `{duplicates[], pairs_checked}` |
| `roundtrip` | `{checked, lost_fields[], preserved_rate}` |
| `doi` | `{structural_valid, structural_invalid[], without_doi, online_checked, note}` |
| `completeness` | `{entries, complete_entries, missing_by_field, incomplete[]}` |
| `intext_style` | `{ok, offenders[], markers_in_output, left_unresolved}` |
| `idempotence` | `{ok, markers_that_would_change, entries_that_would_renumber, examples[]}` |
| `support` | `{pairs, weak, weakest[], method}` |
| `files` | which artifact each check read |

## `dedupe.clusters[]`

```json
{
  "cluster_id": "C1",
  "canonical": "R003",
  "canonical_title": "Deep Residual Learning for Image Recognition",
  "size": 2,
  "confidence": 0.876,
  "merge_basis": ["title effectively identical (1.00)", "author overlap 1.00", "same year"],
  "members": [{"rid": "...", "title": "...", "year": "2016", "doi": "...", "source_file": "library.bib"}],
  "conflicts": [{"field": "pages", "kept": "770-778", "other": "770–778", "resolution": "kept canonical"}]
}
```

`dedupe.near_misses[]` carries `{a, b, score, components, decision, reason}` for pairs
that were considered and deliberately kept apart.

## `placement.findings[]`

| Field | Meaning |
|-|-|
| `kind` | `claim_without_support` · `paragraph_tail_citation` · `multi_citation` · `caption_only_citation` · `citation_in_heading` · `dangling_citation` |
| `severity` | `high` · `medium` · `low` |
| `block_id`, `sentence_id`, `section` | where |
| `evidence` | the sentence or paragraph, truncated |
| `marker` | the marker text, where applicable |
| `claim_type`, `matched` | `quantitative`/`novelty` and the text that triggered it |
| `suggested_anchor`, `suggested_sentence_id` | for a stranded citation |
| `needs_human` | always `true`: none of these findings is applied automatically |
| `applied` | always `false` |

## `changes.counts`

`in_text_changed`, `in_text_unchanged`, `entries_renumbered`, `entries_added`,
`entries_removed`, `entries_kept` — the one-line answer to "how much moved?".

## A failed run

A run that cannot read a manuscript still writes `result.json`:

```json
{
  "case_id": "…",
  "status": "failed",
  "status_reasons": ["no manuscript found"],
  "gaps": ["no manuscript found (looked for .md/.tex/.docx/.txt/.pdf)"],
  "output_contract": {"fields": [], "satisfied": [], "missing": [], "empty": []}
}
```

Exit code 2. Nothing is claimed that did not happen.

# `result.json` field reference

One file, one case. Everything a reviewer needs is here or in a file named from
`artifacts`. Fields marked **required by the harness** are always present.

```
result.json
├── case_id                  string   the case this answers (or "case" if unnamed)
├── skill                    {name, version, schema_version}
├── generated_at             ISO 8601 with offset
├── status                   "ok" | "partial" | "failed"
├── status_reasons           [string]        why it is not "ok" (empty when ok)
├── target_language          "zh" | "zh-Hant" | "en" | other
├── source                   {path, name, sha256, bytes, kind, pages}
├── sources                  [source]        one entry per input document
├── inputs                   [path]          the documents that were read
├── scope                    {how, unit_ids, count, raw}
│                                            which part of the document was asked for
├── translation
│   ├── title                {source, target} | null
│   ├── abstract             {source, target, page} | null
│   ├── keywords             {source, target} | null
│   ├── segments             [segment]       one per source paragraph  ← the main result
│   └── markdown             string          the bilingual table as Markdown
├── glossary
│   ├── terms                [term]          every term, with status and counts
│   ├── summary              {total, locked, keep, proposed, rejected, enforced,
│   │                         enforced_occurrences}
│   ├── enforcement          {enforced, checked_units, violations}
│   └── lock_sha256          short hash of the enforced set (reproducibility)
├── qa
│   ├── errors, warnings     int
│   ├── checks               {check_kind: {error, warn, info}}
│   ├── issues               [issue]         first 400, full list in qa_report.md
│   └── issue_total          int
├── coverage                 {units_total, translated, verbatim, missing, missing_ids,
│                             empty_targets, duplicate_ids, out_of_order, pages,
│                             by_kind, errors, warnings, out_of_scope_units}
├── tables                   [segment]       only kind == "table"
├── references               [segment]       only kind == "reference"
├── sections                 [{id, title, target, page, level}]
├── uncertainty              [uncertainty]   what could not be read or decided
├── review_queue             [queue_row]     what a human should confirm
├── artifacts                {bilingual_md, bilingual_csv, glossary_csv,
│                             review_queue_csv, bilingual_docx?, qa_report_md?}
├── change_log               [{at, what}]
├── runtime                  {seconds_total, seconds_prepare, seconds_this_assembly,
│                             python, backend, units, batches, engine}
├── output_contract          {declared, satisfied, missing, note}
└── mission                  what this file does and does not contain
```

## segment

| field | meaning |
|-|-|
| `id` | `U0001…`, assigned once in reading order, never renumbered |
| `kind` | `title`, `abstract`, `keywords`, `heading`, `paragraph`, `caption`, `table`, `formula`, `reference`, `authors` |
| `page` | 1-based page number (`null` for text formats without pages) |
| `section` | section path at that point, e.g. `3.1 Encoder and Decoder Stacks` |
| `level` | heading level, `0` for body text |
| `policy` | `translate`, `translate_keep_numbers`, `verbatim` |
| `anchor` | human-readable location: `p.2 · §1 Introduction · bbox[108,640]` |
| `bbox` | `[x0, y0, x1, y1]` in PDF points, `null` when unavailable |
| `source` | verbatim source text — the evidence |
| `target` | the translation (`verbatim` policy copies the source) |
| `status` | `ok`, `check_failed`, or `verbatim` |
| `glossary` | enforced terms that apply to this paragraph, with their targets |
| `checks` | `{policy, translated, numbers_ok, citations_ok, refs_ok, negation_ok, glossary_ok, length_ratio}` |
| `errors`, `warnings` | issue objects for this paragraph |
| `continued_from`, `continues_to` | the neighbouring unit when a paragraph crosses a page or column break |

## term

| field | meaning |
|-|-|
| `term_id` | `T0001…` |
| `source`, `target` | the term and its target rendering (`keep` terms have no target) |
| `status` | `locked` (enforced), `keep` (source form enforced), `proposed`, `rejected` |
| `kind` | `acronym`, `phrase`, `word` |
| `occurrences`, `pages` | evidence that the term matters, and where |
| `note` | provenance (`supplied by the case`, `seed glossary`, `defined in text`, …) |
| `covered_by` | set when every occurrence sits inside a longer enforced term |

## issue

```json
{"kind": "number_missing", "severity": "error", "unit_id": "U0031",
 "detail": "number(s) in the source are missing from the translation",
 "expected": ["6"]}
```

`severity` is `error` (paragraph not acceptable), `warn` (a human should look), or
`info`.

## uncertainty

```json
{"id": "U0011", "scope": "batch-001", "page": 3,
 "what": "example location translated by convention",
 "why": "place names have several accepted renderings",
 "action": "see review_queue.csv"}
```

Sources of uncertainty: unreadable pages, OCR unavailable, extractor hyphen welds,
translator-declared doubts, glossary violations, and a glossary that was never
locked.

## `output_contract`

`declare`d fields from `case.json` are resolved by name against this result
(`translation`, `glossary`, `status`, `page_count`, `uncertainty`, `tables`,
`sections`, `references`, `markdown`, …). Anything unresolved is listed in
`missing` — those need *judgement*, not parsing, so the agent answers them by
editing `result.json` and re-running `assemble`. A declared field that is present
but empty is reported as `path (empty)` rather than missing: "no uncertainty" is a
valid answer.

## Invariants a reviewer can rely on

1. `segments` is ordered by `id` and `id` values are dense and unique within a run.
2. `coverage.missing` counts translatable units with no target; `verbatim` units
   are excluded because they are copied on purpose.
3. `glossary.enforcement.violations == 0` and `status == "ok"` means every enforced
   term appeared in every paragraph where it applies.
4. Every segment has a non-empty `anchor`; every non-verbatim segment has a
   non-empty `source`.

# Output schema

Field by field, what `run` writes. Coordinates are PDF user space: origin
bottom-left, `y` grows upward; to compare with a rendered image use
`top = page_height - y1`. Every `bbox` is `[x0, y0, x1, y1]`.

## `result.json` (the harness contract)

| Field | Type | Meaning |
|-|-|-|
| `case_id` | str \| null | from `case.json` (`case_id`, `id`, `case`, `caseId`), else the input's directory name |
| `status` | `ok` \| `partial` \| `failed` | see the status table |
| `status_reasons` | [str] | one line per reason; empty when `ok` |
| `skill` | obj | `{name, version, schema_version}` |
| `generated_at` | str | UTC ISO-8601 |
| `coordinate_system` | str | stated once, above |
| `inputs` | [obj] | `{path, sha256, bytes, page_count, title, authors}` for the paper actually read |
| `output_contract` | obj | `{declared, raw, satisfied, missing, note}` |
| `paper_card` | obj | §`paper_card` |
| `sections` | [obj] | §`sections[]` — the note pack, in the paper's order |
| `section_map` | [obj] | flat `{section_id, title, role, pages, blocks, chars}` |
| `alignment` | obj | `{mode, sections, dropped_headings, note}` |
| `knowledge_points` | [obj] | §`knowledge_points[]` |
| `gaps` | [obj] | `{kind, field, reason, where_to_look, machine_can_judge}` |
| `overview` | obj | `{text, provenance, evidence}` — the one-paragraph orientation |
| `quality` | obj | self-check numbers, below |
| `verification` | obj | §`verification` |
| `evidence_count` | int | anchors in `evidence.jsonl` |
| `notes_markdown` | str | the rendered `notes.md`, inline so the artefact travels with the JSON |
| `result` | obj | a parse summary (`page_count`, `typography`, `front_matter`, `headings`, `quality`) |
| `documents` | [obj] | the full parse of every input: pages, blocks, tables, formulas, figures |
| `uncertainty` | [str] | what could not be read, and why |
| `errors` | [obj] | `{path, error, trace}` for an input that raised |
| `change_log` | [obj] | `{at, what}` |
| `runtime` | obj | `{seconds, total_seconds, verify_seconds, python, reader}` |
| `task_excerpt` | str \| null | first 2000 chars of `task.md`; never executed |
| `title` `authors` `abstract` `keywords` `page_count` `headings` `outline` `tables` `figures` `formulas` `references` | — | mirrors of `result.*`, so a grader can read the obvious fields without digging |

### Status

| Value | Set when |
|-|-|
| `ok` | the document was read, verification passed, and every declared field has a value |
| `partial` | a page had no text layer, verification warned (`warn`/`fail`), a declared field is missing, a claim could not be anchored, or the section skeleton is page-based |
| `failed` | no input document could be read — `status_reasons` says so and `gaps[]` says where to look |

`partial` is not a failure state: it is the note telling the reader which part of
it needs a human. The reason is always in `status_reasons`.

## `paper_card`

```jsonc
{
  "fields": {
    "research_question": {
      "id": "research_question",
      "label": "研究问题 / 目标",
      "claims": [{"text": "…", "evidence": [anchor], "confidence": "supported",
                  "source": "machine|model", "kind": "claim|role-default|gap|…"}],
      "entities": null,                  // {datasets, metrics, hyperparameters} on data/method/findings
      "status": "supported|weak|not_reported",
      "gap": null                        // or {reason, where_to_look, searched_roles}
    }
  },
  "meta": {"venue": null, "year": "2017", "arxiv": "1706.03762", "anchors": [anchor]},
  "compare_row": {"research_question": "…", "data": "…"},   // one line per field, for tables
  "not_reported": ["reproducibility"],
  "weak": ["gap", "baselines"],
  "paper_type": {"value": "empirical", "source": "structure", "confidence": "supported"}
}
```

`not_reported` is a finding, not an omission: it means the searched sections
contain no sentence carrying that move, and `gap.where_to_look` says where a
human should look. `weak` means the evidence exists but is thin (a role-default
pick, or a hedge).

## `sections[]`

```jsonc
{
  "section_id": "s4",
  "index": 4,
  "level": 1,
  "number": "3",
  "title": "Model Architecture",
  "heading_block_id": "p2_b11",
  "anchor": {"page": 2, "block_id": "p2_b11", "bbox": […], "quote": "3 Model Architecture"},
  "role": "method",
  "role_source": "heading|content|parent|structural|default",
  "role_confidence": 0.9,
  "pages": [2, 3, 4], "page_range": "2-4",
  "parent": "s2", "children": ["s5", "s6"],
  "block_ids": ["p2_b12", …],          // this section's own prose
  "subtree_block_ids": […],            // own prose + every subsection
  "chars": 743, "subtree_chars": 12040,
  "alignment": "heading|pseudo|page|front-matter",
  "is_appendix": false,
  "include_in_notes": true,
  "continues_from": "s3", "continues_to": "s5",
  "tables":   [{"id": "table_9_1", "page": 9, "bbox": […], "n_rows": 4, "n_cols": 5, "header": […] }],
  "figures":  [{"id": "fig_3", "page": 3, "bbox": […], "kind": "vector", "caption": "…"}],
  "formulas": [{"id": "eq_4_2", "page": 4, "bbox": […], "notation": "…", "equation_number": "1"}],
  "notes": {
    "purpose":    {"text": "…", "evidence": [anchor], "provenance": "extractive|model|model-unanchored",
                   "confidence": "supported|weak", "kind": "claim|role-default|number|…",
                   "candidate_ids": ["p2_b5#120"], "draft": "…"},
    "method":     {…}, "result": {…}, "conclusion": {…},
    "conditions": {…}, "data": {…}, "limitation": {…}, "future_work": {…}
  },
  "evidence": [{"anchor_id": "p2_b6#0", "anchor": anchor, "text": "…", "slot": "purpose",
                "score": 2.1, "kind": "claim", "confidence": "supported", "numbers": ["28.4"]}],
  "key_points": [{"text": "…", "evidence": [anchor], "kind": "number", "score": 3.1}]
}
```

`provenance` is the honesty field: `extractive` (the paper's own sentence),
`model` (written and anchored), `model-unanchored` (written, no evidence found —
listed in `unanchored_claims`). `draft` keeps the extractive text a model
replaced, so a reviewer can see what changed.

## `knowledge_points[]`

```jsonc
{
  "kp_id": "kp003", "key": "maskedlanguagemodel", "type": "concept|abbreviation|dataset|metric|method|variable",
  "term": "masked language model", "aliases": ["MLM"], "abbreviation": "MLM",
  "definition": "…", "anchors": [anchor], "section_id": "s7", "first_page": 3,
  "status": "supported|weak|conflict",
  "conflicts": [{"definition": "…", "anchor": anchor, "note": "second, different definition …"}],
  "search_terms": ["maskedlanguagemodel", "mlm"]
}
```

A term defined twice, differently, keeps both definitions under `conflicts` and
is reported in `gaps[]`. Silently picking one would make the note confidently
wrong.

## `verification`

| Field | Meaning |
|-|-|
| `status` | `pass` / `warn` / `fail` |
| `anchor_total`, `anchor_ok`, `anchor_precision` | how many anchors, how many resolved, the ratio |
| `relocated` | quote exists, at another page/block — the pointer was wrong |
| `span_mismatch` | quote is in the block but not at the cited character range |
| `page_mismatch`, `block_missing`, `quote_mismatch` | broken pointers |
| `bbox_issues` | boxes outside the page |
| `claims`, `claims_with_evidence`, `claims_numbers_ok`, `number_issues` | claim-level checks |
| `partition` | `{blocks_non_heading, assigned, unassigned, overlap, ok}` |
| `headings` | `{checked, ok, failures}` — section title vs its block |
| `reproduced` | `{equal, sections_first, sections_second}` — a second parse's boundaries |
| `anchors` | per-anchor records: `{owner, status, found, note}` |

## `quality`

| Field | Meaning |
|-|-|
| `sections`, `content_sections`, `sections_with_notes` | the skeleton |
| `slot_coverage` | share of content sections that carry at least one slot |
| `anchor_precision`, `anchors`, `verification` | copied from `verification` |
| `knowledge_points`, `gaps` | counts |
| `alignment` | `heading` / `pseudo` / `page` |
| `block_coverage`, `chars_extracted` | from the reading engine: below ~0.9 means text fell outside the structure |
| `provenance` | `{extractive: 42, model: 8, model-unanchored: 1}` |

## Files beside `result.json`

| File | Contents |
|-|-|
| `notes.md` | overview, card, section notes, knowledge points, gaps, verification record |
| `notes.json` | the note pack (same as `result.json` minus the contract and the parse) |
| `paper_card.json` / `.md` | the card, plus `compare_row` |
| `knowledge_points.json` | the knowledge points |
| `evidence.jsonl` | one anchor per line |
| `index.json` | `{entries, terms}` inverted index for `search` |
| `worksheet.md` | ordered evidence for the writing model |
| `verification.json` | the full report |
| `notes_map.png` | section/page map (Pillow) |
| `parsed.md`, `structure.json` | the reading engine's output |
| `run.log` | decisions, including dropped headings and their reasons |

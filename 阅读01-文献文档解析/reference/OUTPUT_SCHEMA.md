# Output schema

Every field that `parse_documents.py run` writes. Coordinates are PDF user
space: origin bottom-left, `y` increases upward; to compare with a rendered
image use `top = page_height - y1`.

## Top level

| Field | Type | Meaning |
|-|-|-|
| `case_id` | str \| null | from `case.json` (`case_id`, `id`, `case`, `caseId`) or `--case-id` |
| `status` | `ok` \| `partial` \| `failed` | see the status table below |
| `status_reasons` | [str] | one line per reason; empty when `ok` |
| `skill` | obj | `{name, version, schema_version}` |
| `generated_at` | str | UTC ISO-8601 |
| `coordinate_system` | str | the convention above, stated once |
| `inputs` | [obj] | `{path, sha256, bytes}` per file actually read |
| `output_contract` | obj | `{declared, raw, satisfied, missing, note}` |
| `result` | obj | the primary parse (below) |
| `documents` | [obj] | every file parsed, same shape as `result` |
| `text` | str | plain text of the primary document, reading order |
| `uncertainty` | [str] | what could not be read, with the cause |
| `errors` | [obj] | `{path, error, trace}` for inputs that raised |
| `change_log` | [obj] | `{at, what}` |
| `runtime` | obj | `{seconds, python, backend}` |
| `task_excerpt` | str \| null | first 2000 chars of `task.md`, never executed |
| `title` `authors` `abstract` `sections` `tables` `figures` `formulas` `references` `page_count` | — | mirrors of `result.*` so a grader can read them without digging |

### Status

| Value | Set when |
|-|-|
| `ok` | every input parsed, no page lost its text layer, and every declared contract field was filled mechanically |
| `partial` | at least one page has no text layer, or an input failed, or a declared field needs an analytical answer (`output_contract.missing` non-empty) |
| `failed` | no input document could be read at all |

## `result`

| Field | Meaning |
|-|-|
| `page_count` | pages the engine walked |
| `typography` | `{body_size, leading}` measured document-wide, weighted by character count |
| `front_matter` | `{title, authors[], abstract, abstract_block_id, keywords[], title_block_id}` |
| `outline` | nested `{id, level, title, page, bbox, children[]}` |
| `headings` | flat `{id, level, text, page, bbox}` |
| `pages` | one entry per page, below |
| `tables` `formulas` `figures` `references` | flattened across pages |
| `markdown` | the document in reading order, headings as `#` levels, tables as pipes |
| `quality` | self-check numbers, below |
| `ocr` | `{capabilities, pages[]}` |
| `previews` | paths of layout overlay PNGs actually written |
| `metadata` | PDF Info dictionary and XMP presence |
| `source` | `{path, sha256, bytes}` |

### `pages[]`

| Field | Meaning |
|-|-|
| `page`, `label` | physical index and the printed label from `/PageLabels` |
| `size`, `rotation`, `media_box`, `crop_box` | geometry |
| `stats` | `{glyphs, lines, blocks, chars, body_size, leading, operators, regions}` |
| `text_layer` | false when the page carries no extractable glyphs |
| `blocks[]` | see below |
| `tables[]`, `formulas[]`, `figures[]` | page-scoped records |
| `margin_text[]` | `{angle, bbox, text, chars}` for rotated text kept out of the flow |
| `fonts[]` | `{name, base_font, subtype, composite, embedded, unicode_source, program_note, bold, italic}` |
| `unmapped_glyph_codes` | codes with no Unicode identity; counted, never guessed |
| `warnings[]` | operator/render warnings from this page |
| `ocr_text` | present only when OCR recovered this page |

### `pages[].blocks[]`

| Field | Meaning |
|-|-|
| `id` | stable anchor, `p<page>_b<n>` |
| `page`, `order`, `column` | position in the reading order and the XY-cut column index |
| `kind` | `title`, `heading`, `paragraph`, `caption`, `table`, `meta` |
| `level` | heading level 1-6, `0` for non-headings |
| `bbox` | `[x0, y0, x1, y1]` |
| `text` | the block text; line-break hyphenation already re-joined |
| `size`, `bold`, `italic`, `lines` | typography |
| `meta` | `{heading_evidence, caption, table_ids, dehyphenated_lines}` when applicable |

`heading_evidence` records *why* a block became a heading:
`{size, size_ratio, size_rank, numbered, known_section, bold, score}`.

### `tables[]`

| Field | Meaning |
|-|-|
| `id` | `table_<page>_<n>` |
| `method` | `ruled` (a drawn grid) or `alignment` (whitespace only, e.g. booktabs) |
| `n_rows`, `n_cols` | grid size |
| `header` | first row, as a convenience |
| `rows` | `[[cell, ...], ...]` |
| `cells` | `[{r, c, text, bbox}]` — bbox is `null` for whitespace-derived cells |
| `x_edges`, `y_edges` | the reconstructed grid lines |
| `note` | why the reconstruction looks the way it does |
| `bbox`, `page` | where it lives |

A candidate is rejected — and dropped, not emitted — when it has fewer than two
rows or two columns, when fewer than 35% of its cells carry text, or when a
whitespace table has fewer than three rows. The reason is recorded on the table
object before it is dropped.

### `formulas[]`

| Field | Meaning |
|-|-|
| `text` | the characters exactly as read |
| `notation` | the same with `^{...}` / `_{...}` restored from size ratio and baseline offset |
| `equation_number` | `(12)` style label when one sits on the line |
| `display_estimate` | heuristic: single line, contains a relation, short |
| `script_groups` | `{super, sub}` counts |
| `math_ratio`, `has_relation`, `fonts`, `bbox`, `page` | evidence |

`notation` is **not LaTeX**. It preserves symbols and sub/superscript structure;
a fraction or a matrix comes out linear.

### `figures[]`

`{kind: "image"|"vector", page, bbox, name, pixels, bits_per_component,
color_space, marks, caption:{kind, number, text, bbox}, note}`

`vector` means a cluster of drawing primitives above the threshold; the note says
a rendered preview is needed to judge what it depicts.

### `quality`

| Field | Meaning |
|-|-|
| `chars_extracted` | total characters recovered |
| `chars_per_page` | a scanned page drags this down; check it against `page_count` |
| `pages_without_text` | page numbers with no text layer |
| `unmapped_glyph_codes` | codes with no Unicode identity |
| `block_coverage` | share of characters that landed inside an ordered block or a table cell; below ~0.9 means text fell outside the structure |
| `warnings[]`, `warning_count` | `{page, warning}` |
| `repaired_xref` | the cross-reference table was rebuilt by scanning |
| `encrypted` | an encryption dictionary was present |

## How to verify a claim

1. `result.pages[].blocks[]` — take `bbox` and `page`, look at the page.
2. `lookup --query "…"` — returns the same boxes plus the quote that matched.
3. Every block id is stable for a given file, so it can be cited directly.
4. Two numbers to sanity-check any run: `quality.block_coverage` (should be
   ≥ 0.9 on a digital PDF) and `quality.chars_per_page` (should be in the
   hundreds or thousands, not tens, on a text page).

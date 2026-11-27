# paper-structure-parser

A document-to-structure parser you can audit. Give it a scientific PDF and it
returns reading order, section hierarchy, tables, formulas, figures and
references — every unit carrying a page number, a bounding box and a verbatim
quote, so any claim can be checked against the page it came from.

No third-party Python packages. No network. No guesswork.

```bash
python3 scripts/parse_documents.py probe                    # what is available here?
python3 scripts/parse_documents.py run --pdf paper.pdf --out ./out
python3 scripts/parse_documents.py selftest                 # 22 invariants
python3 scripts/parse_documents.py lookup --pdf paper.pdf --query "learning rate"
```

## Why it exists

Most PDF extractors produce text that *looks* complete and is wrong in ways you
only discover downstream: two columns interleaved into one paragraph, a table
flattened into a single line, `d²` rendered as `d2`, a section heading that is
really a bold sentence. Each of those silently corrupts a translation, a search
or an answer.

This one tries to be wrong loudly instead:

* **reading order** comes from a recursive XY-cut over pages whose column
  gutters are detected from ink profiles — not from sorting lines by position;
* **tables** are rebuilt twice, once from drawn rules and once from shared
  whitespace, because LaTeX `booktabs` has no vertical lines to find;
* **formulas** keep every symbol and their sub/superscript structure
  (`score = 1 - ^{k}`), reading the embedded font program when the PDF declares
  no Unicode map;
* **anything unreadable is reported** — `unmapped_glyph_codes`,
  `pages_without_text`, `uncertainty[]` — rather than replaced with a plausible
  character.

The design decisions and the measurements behind them are in
[`reference/DESIGN.md`](reference/DESIGN.md).

## What you get

```
out/
├── result.json      full result: pages, blocks, tables, formulas, figures,
│                    references, quality, output_contract satisfaction
├── parsed.md        the document as Markdown, in reading order
├── structure.json   title, authors, abstract, outline, typography
├── quality.json     self-check numbers, OCR record, uncertainty
├── run.log          timestamped progress
└── figures/         one layout overlay PNG per page (needs Pillow)
```

The layout overlay is the point of the whole thing: numbered boxes show exactly
what the parser decided, so a wrong column break is visible in one glance
instead of buried in a text dump.

## Capabilities

| Input | Handling |
|-|-|
| Digital PDF | native engine: xref repair, object streams, RC4/AES, 14 standard fonts plus embedded Type 1 / CFF / TrueType |
| Two-column, multi-column | gutter detection + XY-cut reading order |
| Ruled and booktabs tables | two independent reconstruction paths, cells keep their boxes |
| Formulas | math-font and symbol-density detection, sub/superscript restoration |
| Scanned PDF | OCR escalation (PyMuPDF/poppler → tesseract), with the probe result reported when nothing is installed |
| Owner-locked PDF | empty-user-password decryption for revisions 2–6 |
| Damaged xref | full-file repair scan, flagged in the output |
| docx / pptx / xlsx | native readers when `python-docx` / `python-pptx` / `openpyxl` exist |
| `.md` / `.txt` | passthrough, marked as having no page geometry |

## Requirements

* Python 3.8 or newer. That is the whole requirement.
* Optional: PyMuPDF or poppler (rasterising for OCR), tesseract (OCR), Pillow
  (layout previews), python-docx / python-pptx / openpyxl (Office inputs).

`probe` reports which of these are present, so a limitation is never a surprise.

## Repository layout

```
SKILL.md                     the skill contract: when, how, what, exceptions
scripts/parse_documents.py   CLI entry point
scripts/selftest.py          fixture generator + 22 invariants
scripts/pdfkit/              the engine (see SKILL.md §11 for the file map)
reference/OUTPUT_SCHEMA.md   every field, with verification instructions
reference/DESIGN.md          algorithms, alternatives, measurements
reference/TROUBLESHOOTING.md symptom → cause → fix
examples/minimal/            one worked invocation
```

## Testing

`selftest` builds its own PDF in memory — two columns, two heading levels, a
booktabs table, a superscript formula, a hyphenated word across a line break,
references — and asserts 22 properties of the result. It needs no fixture file,
no network and no third-party packages, so it runs anywhere the parser runs:

```
22/22 checks passed
```

Measured on public arXiv preprints during development (single-column and
two-column):

| Metric | Value |
|-|-|
| Character-multiset error vs a reference extractor | 0.00 % (excluding the rotated arXiv stamp, reported separately) |
| Per-line text similarity, two-column pages | 0.98 – 0.99 |
| Block coverage | 0.99 |
| Whole-document parse time | ~2 s for 15 pages |

## Limits

Stated plainly in `SKILL.md` §10. The important ones: no LaTeX synthesis
(`notation` is linear and must not be fed to a CAS), no clip-path evaluation, no
cross-page table stitching, rotated text kept out of the main flow on purpose,
and figures get a box and a caption rather than an interpretation.

## License

MIT. Reuse it, fork it, embed it.

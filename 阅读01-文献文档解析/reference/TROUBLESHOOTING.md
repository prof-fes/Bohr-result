# Troubleshooting

Work down this list. Each entry names what you will see and what to do.

## `status` is `partial` and `output_contract.missing` lists fields

Not a bug. The parser filled everything it can read mechanically and is telling
you which fields need judgement ("what is the reported BLEU score"). Read
`result.pages[].blocks[]` and `result.tables[]`, answer them, add the answers to
`result.json`, then set `status` to `ok`. Do not set `ok` first — an unresolved
`missing` field with `status: ok` is a false claim.

## `status` is `failed`

`inputs: []` in `run.log` means no document was discovered. Four places are
searched: `--pdf`, the case file's `inputs`/`pdf`/`document*` keys, then every
`.pdf/.docx/.pptx/.xlsx/.md/.txt` under the input directory. Give the path
explicitly:

```bash
python3 scripts/parse_documents.py run --pdf /input/paper.pdf --out /app/output
```

If the file exists but nothing parses, `errors[]` has the traceback.

## A page has no text at all

Check `result.result.ocr` and `quality.pages_without_text`.

* `ocr.status = "unavailable"` → no rasteriser or no OCR engine. Run `probe`;
  install one of `pymupdf`, `poppler-utils`, `tesseract-ocr`, or accept that the
  page cannot be read and say so.
* `ocr.status = "render_failed"` → a rasteriser exists but could not open the
  page (damaged file, unsupported image codec).
* `ocr.status = "no_writable_scratch"` → the output directory is not writable;
  point `--out` somewhere it is.

## Text is present but the reading order looks wrong

Open the layout preview (`figures/page_XXX_layout.png`) and look at the numbered
boxes. Two common causes:

1. **Columns merged into one line.** The gutter was not detected. Look at
   `pages[].stats.regions`: one region for a two-column page means no gutter.
   Gutter detection needs a column at least six lines tall and at least one em of
   white space; a very narrow gutter (under ~10 pt) is skipped on purpose,
   because accepting it would shred tables.
2. **A block jumped ahead of the other column.** The XY-cut chose a horizontal
   cut the layout did not intend. Usually caused by a full-width element with an
   unusually large vertical gap; the block ids and bboxes in the output let you
   correct the reading order downstream without re-parsing.

## A table came back with the wrong number of columns

`method: "alignment"` means the columns were inferred from whitespace, which
needs a gap wide enough (0.85 em) in *every* row of the run. Two fixes:

* widen the recognised gaps by checking `x_edges` in the output — if a real
  column boundary is missing, its rows are not aligned tightly enough for the
  detector;
* if the table has drawn rules but came back as `alignment`, the rules were too
  light (grey > 0.82 is treated as background) or too short (under 8 pt).

A table that cannot be reconstructed is dropped rather than guessed. If a table
appears in `text` but not in `tables`, that is what happened.

## Formulas lose a symbol

Check `pages[].fonts[]` for the font that carries it:

* `unicode_source: "ToUnicode"` → the PDF's own map is wrong or incomplete; the
  code is in `unmapped_glyph_codes`.
* `unicode_source: "font-program"` → the embedded program was read; a symbol can
  still be lost if its glyph name is not in the AGL subset. Add it to
  `_AGL_PAIRS` in `pdfkit/fonts.py` and re-run `selftest`.
* `program_note` starting with `cff:` or `truetype:` → that program format could
  not be decoded; the font fell back to its declared encoding.

`notation` being linear (`a / b` instead of a stacked fraction) is by design —
see `DESIGN.md` §10.

## Encrypted PDF

`quality.encrypted = true` and `uncertainty` says whether it opened. Only the
empty user password is attempted (the common owner-locked case). A file that
needs a real password reports `status: partial` with the pages empty — it is
never half-decoded.

## "the cross-reference table was damaged"

`quality.repaired_xref = true`: the `startxref` chain did not resolve, so the
reader scanned the file for `N G obj` headers. Output is usually complete; object
numbers may be missing for unreferenced objects. Worth a second look if anything
downstream looks short.

## A run takes far too long

Per-page work is bounded: 20 s wall clock (`PDFKIT_PAGE_SECONDS`), 4 M operators,
400 k glyphs. If a document hits a bound you will see a page warning and a
partial page, not a hang. To investigate a slow page:

```bash
PDFKIT_DEBUG=1 python3 scripts/parse_documents.py run --pdf x.pdf --out ./o
```

That prints an operator-rate heartbeat per page to stderr. A page that is slow
with few operators is a decoding problem, not a layout one.

## `block_coverage` below 0.9

Some characters never landed in a block. Causes, in order of likelihood:
rotated text (excluded from the flow on purpose, counted in `margin_text`), a
table whose rows were suppressed, or a page that hit the time budget. Compare
`chars_extracted` with `chars_per_page × page_count` to see whether text was lost
or merely unassigned.

## Layout previews are missing

`preview_note` says why. Previews need Pillow; they are a convenience and their
absence does not affect any parse field.

## Self test fails

```bash
python3 scripts/parse_documents.py selftest --out ./out
```

It prints one line per check and a `FAILED:` summary. The fixture is generated
in-process, so a failure means a real regression in that stage — the check names
map to stages: title/abstract/authors → structure, "two-column order" → gutters
and XY-cut, "table 4×4" → table reconstruction, "superscript preserved" →
formulas, "every block anchored" → anchoring.

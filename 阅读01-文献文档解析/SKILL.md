---
name: paper-structure-parser
description: Parse scientific PDFs (and docx/pptx/xlsx) into verified, page-anchored structure — reading order across columns, section hierarchy, tables, formulas with sub/superscripts, figures, references — and emit result.json with an evidence box for every claim. Use when a task requires reading a paper, answering questions from it with citations, extracting tables or experimental parameters, translating sections, or turning a PDF into structured data. Works with no third-party packages, degrades honestly on scanned or encrypted files, and reports exactly what it could not read.
---

# paper-structure-parser

Turn a document into structure you can check. Every block, table, formula and
figure comes back with a page number, a bounding box and a verbatim quote, so a
reader never has to trust a summary — they can go to the page and look.

The parser is **self-contained**: it reads PDFs with its own engine built on the
Python standard library (no PyMuPDF, no pdfminer, no Python packages at all). If
better tools happen to be present it uses them for OCR; if they are absent it
says so instead of guessing.

---

## 1. When to use this skill

Use it when the task is **"read this document and tell me something about it"**:

| Situation | This skill gives you |
|-|-|
| Answer a question from a paper, with citations | `lookup` returns the page, block id, bbox and quote for every match |
| Extract a results table | `result.tables[]` with `rows`, `header`, `n_rows`, `n_cols`, `method` |
| Pull experimental parameters | `result.pages[].blocks[]` plus `result.tables[]`; each cell keeps its box |
| Translate or summarise a section | `result.pages[].blocks[]` is in reading order with `kind` and `level` |
| Build a knowledge structure | `result.outline` is a nested heading tree with page anchors |
| Check whether a paper actually claims something | `lookup` + block `quote`, and `uncertainty[]` for what was not readable |
| Two-column or scanned PDF | columns are separated by real gutters; scanned pages escalate to OCR |
| docx / pptx / xlsx | read natively through `python-docx` / `python-pptx` / `openpyxl` when installed |

**Do not** reach for this skill when the input is a web page, an email, or an
image without a document wrapper — it parses documents, not arbitrary text.

## 2. Quick start

```bash
# 0. what does this machine have?
python3 scripts/parse_documents.py probe

# 1. the standard harness call
python3 scripts/parse_documents.py run --input /input/case.json --out /app/output

# 2. or point it at a file directly
python3 scripts/parse_documents.py run --pdf paper.pdf --out ./out

# 3. what does the case want back?
python3 scripts/parse_documents.py contract --input /input/case.json

# 4. find evidence for a question
python3 scripts/parse_documents.py lookup --pdf paper.pdf --query "learning rate warmup"

# 5. does it still work? (builds its own fixture and checks 22 invariants)
python3 scripts/parse_documents.py selftest --out ./out
```

Nothing needs installing. `python3` (3.8+) is the only requirement.
Optional extras are picked up automatically if present: PyMuPDF/poppler for
rasterising, tesseract for OCR, Pillow for layout previews.

## 3. Invocation contract

### Inputs

| Input | Required | Meaning |
|-|-|-|
| `/input/case.json` | in the harness | case description; may carry `case_id`, `inputs`, `pdf`, `output_contract` |
| `task.md` | in the harness | the task text; stored as `task_excerpt`, never executed |
| the actual PDF | yes | read from disk; **no** pre-extracted answer layer is assumed |

`run` discovers documents four ways, in order: explicit `--pdf` paths, the
case file's `inputs`/`pdf`/`document*` keys, then every `.pdf`/`.docx`/`.pptx`/
`.xlsx`/`.md`/`.txt` under the input directory.

### Outputs (all under `--out`, default `/app/output`)

| File | Contents |
|-|-|
| `result.json` | the full contract-bearing result (see §5) |
| `parsed.md` | the document rendered as Markdown in reading order |
| `structure.json` | title, authors, abstract, outline, typography |
| `quality.json` | self-check numbers, OCR record, uncertainty list |
| `run.log` | timestamped progress: pages, notes, warnings |
| `figures/page_XXX_layout.png` | layout overlay preview (when Pillow is available) |
| `ocr/` | OCR scratch space, kept so a failed attempt can be inspected |

### Exit codes

`0` success · `3` partial (some pages unreadable, or contract fields still need
an analytical answer) · `2` nothing parseable · `1` unexpected error (the
traceback is in `run.log`; a partial `result.json` is still written).

## 4. The `output_contract` is the real interface

The harness supplies `case.json`, which may declare what fields the answer must
contain. The parser accepts all common shapes — a list of names, a mapping, or a
dict with `fields`/`required` — and does three things:

1. `result.output_contract.declared` — what the case asked for;
2. `result.output_contract.satisfied` — the fields it filled mechanically
   (`title`, `authors`, `abstract`, `sections`, `page_count`, `tables`,
   `figures`, `formulas`, `references`, `text`, `markdown`, …);
3. `result.output_contract.missing` — fields that need *judgement*, not parsing
   (e.g. "what is the reported BLEU score"). **The agent must answer those**, and
   `status` stays `partial` until it does.

So the workflow is: run the parser, read `missing`, answer those from
`result.pages[].blocks[]` / `result.tables[]` using `lookup` for anchors, write
the answers into `result.json`, then set `status` to `ok`.
This separation is deliberate: the parser supplies evidence, the agent supplies
judgement, and neither pretends to do the other's job.

## 5. `result.json` shape

```jsonc
{
  "case_id": "…",
  "status": "ok | partial | failed",
  "status_reasons": ["…"],                  // empty when ok
  "skill": {"name": "paper-structure-parser", "version": "1.0.0"},
  "coordinate_system": "PDF user space: origin bottom-left, y increases upward",
  "inputs": [{"path": "…", "sha256": "…", "bytes": 123}],
  "output_contract": {"declared": [], "satisfied": {}, "missing": []},
  "result": {                                // the parse
    "page_count": 15,
    "typography": {"body_size": 9.88, "leading": 10.91},
    "front_matter": {"title": "…", "authors": ["…"], "abstract": "…",
                     "abstract_block_id": "p1_b4", "keywords": []},
    "outline": [{"id": "p2_b5", "level": 1, "title": "1 Introduction",
                 "page": 2, "bbox": [x0,y0,x1,y1], "children": []}],
    "headings": [{"id","level","text","page","bbox"}],
    "pages": [{
      "page": 1, "label": "1", "size": [612.0, 792.0], "rotation": 0,
      "text_layer": true,
      "stats": {"glyphs": 2464, "lines": 55, "blocks": 12, "chars": 2466, …},
      "blocks": [{"id": "p1_b3", "page": 1, "order": 3, "kind": "paragraph",
                  "level": 0, "column": 0, "bbox": [x0,y0,x1,y1],
                  "text": "…", "size": 9.88, "bold": false, "lines": 4,
                  "meta": {"heading_evidence": {…}}}],
      "tables": [...], "formulas": [...], "figures": [...],
      "margin_text": [{"angle": 90, "text": "arXiv:1706.03762v7 …", "bbox": […] }],
      "fonts": [{"name":"F48","base_font":"…","unicode_source":"ToUnicode", …}],
      "unmapped_glyph_codes": 0,
      "warnings": []
    }],
    "tables":   [{"id":"table_6_1","page":6,"bbox":[…],"method":"alignment",
                  "n_rows":4,"n_cols":5,"header":[…],"rows":[[…]],
                  "cells":[{"r","c","text","bbox"}], "note":"…"}],
    "formulas": [{"id":"eq_4_2","page":4,"bbox":[…],"text":"…",
                  "notation":"score = 1 - ^{k}", "equation_number":"1",
                  "display_estimate":true, "script_groups":{"super":1,"sub":0}}],
    "figures":  [{"kind":"image|vector","page":3,"bbox":[…],"pixels":[w,h],
                  "caption":{"kind":"figure","number":"1","text":"…","bbox":[…]}}],
    "references": [{"number":"1","year":"2017","text":"…","page":14}],
    "markdown": "# Title\n\n…",
    "quality": {"chars_extracted":33497,"block_coverage":0.974,
                "pages_without_text":[],"unmapped_glyph_codes":0,
                "warnings":[], "repaired_xref":false,"encrypted":false}
  },
  "documents": [ … per-file parses, same shape … ],
  "text": "…",                               // plain concatenation, reading order
  "title": "…", "authors": [], "abstract": "…", "sections": [], "tables": [],
  "page_count": 15,                          // convenience mirrors of result.*
  "uncertainty": ["…"],                      // what could not be read, and why
  "errors": [],
  "change_log": [{"at": "…", "what": "…"}],
  "runtime": {"seconds": 1.2, "python": "3.12.14", "backend": "pdfkit-native"}
}
```

`bbox` is `[x0, y0, x1, y1]` in PDF user space (origin bottom-left). To compare
with a rendered image, flip y: `top = page_height - y1`.

## 6. How it works (and why that order matters)

Six stages. Each one is where the previous approaches usually lose text, so each
one records the decision it made.

1. **Objects** — tolerant tokenizer and *lazy* recursive-descent parser. A real
   PDF is often damaged: the cross-reference table may be wrong, objects may live
   inside object streams, offsets may drift. The reader follows `/Prev` chains,
   handles xref streams and hybrid files, and falls back to a full-file `N G obj`
   scan. `repaired_xref` reports when it had to.
   *The parser must stay lazy: materialising a token list per object is
   quadratic on a 2 MB file and turns a page into a 4-minute stall.*

2. **Decoding** — Flate (with PNG/TIFF predictors), LZW, ASCII85, ASCIIHex,
   RunLength. Inline `BI…ID…EI` images are stripped **before** tokenising,
   because their binary payload contains `(`, `<` and `%` and would otherwise
   corrupt every following operator.

3. **Encryption** — the standard security handler for RC4, AES-128 and AES-256
   (revisions 2–6), using the empty user password that owner-locked publisher
   PDFs accept. If a real password is needed the file is reported as locked; it
   is never silently half-decoded.

4. **Fonts** — the step that decides whether formulas survive. Preference order:
   `/ToUnicode` → `/Differences` → declared base encoding → **the embedded font
   program itself** (Type 1 `/Encoding` arrays, CFF TopDICT encodings, TrueType
   `post` names inverted through `cmap`). When nothing declares a mapping, an
   unmapped code is recorded and left out — never replaced with a plausible
   Latin-1 letter. That is the difference between honest and fluent-wrong.

5. **Layout** —
   * glyphs → rows by *box overlap*, so a raised superscript stays on its line
     while the next text line (which shares no vertical extent) does not;
   * words → spaces at gaps over 0.16 em of the *advance* box (not the ink box,
     which makes narrow letters look far apart);
   * page gutters → an ink profile normalised by its own peak, smoothed, and
     accepted only when both sides carry real ink over the same vertical range.
     This is what distinguishes a gutter from the ragged right margin, and what
     keeps table rows intact instead of shredding them into one line per cell;
   * reading order → recursive XY-cut, vertical cuts first, so a two-column page
     reads column by column and a full-width title or figure correctly interrupts.

6. **Structure** — headings from type size *and* numbering depth together, with a
   gate that demotes anything ending on a function word (a wrapped sentence is
   not a section title). Tables twice: from drawn rules when a grid exists, from
   shared whitespace when it does not (LaTeX `booktabs`). Formulas by math-font
   and symbol density, with `^{}`/`_{}` restored from size ratio and baseline
   offset.

## 7. Failure modes and what the skill does

| Situation | Detection | Behaviour |
|-|-|-|
| Encrypted, needs a real password | handler fails to authenticate | pages empty, `uncertainty` says "password required", status `partial` |
| No text layer (scanned) | page has zero glyphs | OCR escalation (§8); if no engine, `ocr.status="unavailable"` with the probed binary names |
| Damaged xref | `/Prev` chain fails to resolve | repair scan; `quality.repaired_xref = true` |
| No `/ToUnicode` on a math font | font-program probe | reads the embedded encoding; unmapped codes counted, not guessed |
| `Identity-H` with no `/ToUnicode` | composite font, empty map | invert the font's own `cmap` into glyph→Unicode |
| Recursive or huge Form XObjects | active-form set + global op budget | skips the cycle, `warnings` explains it |
| One pathological page | 20 s per-page budget (`PDFKIT_PAGE_SECONDS`) | page abandoned, marked partial, remaining pages still parsed |
| Too many images / operators | `MAX_OPS`, `MAX_GLYPHS_PER_PAGE` | truncates that page and says so |
| Non-PDF input | extension dispatch | docx/pptx/xlsx native readers; `.md`/`.txt` passthrough |
| No document at all | input discovery empty | `status="failed"`, explicit reason, no invented content |

Nothing is ever filled in by guessing. If a table cannot be reconstructed it is
dropped and the reason goes into the note; if a page cannot be read it appears in
`quality.pages_without_text` and in `uncertainty`.

## 8. Scanned PDFs and OCR

Pages with no text layer are collected automatically and handed to the OCR
escalation. Rasteriser preference: PyMuPDF → `pdftoppm`/`pdftocairo` →
`pdf-render-tool`. Engine preference: `tesseract` → `ocr-tool`. Each attempt is
recorded in `result.ocr.pages[]` with `status` ∈ `ok`, `unavailable`,
`render_failed`, `ocr_failed`, `empty_result`, `no_writable_scratch`.

`probe` tells you up-front what is installed. If nothing is, the honest answer
is "this page has no text layer and no OCR is available", which is far more
useful than a confidently empty page.

## 9. Self-check

```bash
python3 scripts/parse_documents.py selftest --out ./out     # 22 invariants
python3 scripts/parse_documents.py probe                    # capabilities
python3 scripts/parse_documents.py run --pdf x.pdf --no-ocr # fastest path
```

`selftest` builds a fixture PDF on the fly (two columns, two heading levels, a
booktabs table, a superscript formula, a hyphenated word across a line break,
references) and asserts 22 properties: title and abstract found, heading levels
ordered, left column before right column, table 4×4 with the right cell text,
`^{k}` preserved, references split, every block anchored, every bbox inside the
page. It needs no network and no fixture file, so it runs anywhere.

Per-run self-checks land in `result.result.quality`:
`block_coverage` (share of characters that landed inside an ordered block or a
table cell), `chars_per_page` (a scanned page spikes low), `unmapped_glyph_codes`,
`warning_count`, `pages_without_text`.

## 10. Known limitations

Stated plainly, because a reader needs to know where to look harder:

* **No LaTeX synthesis.** Formulas keep every symbol and their sub/superscript
  structure (`score = 1 - ^{k}`), but a two-dimensional fraction or a matrix is
  emitted linearly. Do not feed `notation` to a CAS and expect it to parse.
* **No clipping.** `/W n` clip paths are not applied, so text hidden by a clip is
  still extracted. This is rare in papers and errs towards completeness.
* **Table headers spanning several rows** are put in the row where the glyph
  centres fall; the merge is reported through the shared `bbox` rather than
  collapsed into a `rowspan`.
* **Reading order across pages** follows page order. Cross-page tables are not
  joined into one object; the two halves keep their own ids and pages.
* **Rotated text** (arXiv stamps, sideways table headers) is kept out of the main
  flow and reported under `margin_text` with its angle. It is not merged into
  the reading order.
* **Figures** get a box and a caption, not an interpretation. A `vector` figure
  is a cluster of drawing primitives; only a rendered preview can tell you what
  it depicts.
* **OCR quality** is whatever the host engine gives. No de-skewing or
  binarisation is applied beyond the rasteriser's own output.
* **No network access** is used at runtime, ever.

## 11. Files

```
SKILL.md                     this file
scripts/parse_documents.py   CLI: run / contract / probe / lookup / selftest
scripts/selftest.py          fixture generator + 22 invariants
scripts/pdfkit/              the engine
  objects.py                 tokenizer + lazy object parser
  filters.py                 stream decoders (+ predictors)
  document.py                xref, object streams, page tree, page labels
  crypto.py                  RC4 / AES-128 / AES-256 security handler
  fonts.py                   encodings, ToUnicode, glyph names, widths
  fontprog.py                Type1 / CFF / TrueType built-in encodings
  content.py                 content-stream interpreter → glyphs + geometry
  ocr.py                     OCR escalation with capability probing
  viz.py                     layout overlay PNG (optional, Pillow)
  layout/segments.py         glyphs → rows → lines, gutters, words
  layout/ordering.py         XY-cut reading order, paragraph assembly
  layout/structure.py        headings, outline, front matter, captions, refs
  layout/tables.py           ruled + whitespace table reconstruction
  layout/formulas.py         math spans, symbol fidelity, ^{}/_{} notation
  layout/__init__.py         page and document orchestration
reference/OUTPUT_SCHEMA.md   field-by-field contract
reference/DESIGN.md          the algorithms, and the alternatives they beat
reference/TROUBLESHOOTING.md what to do when a case misbehaves
examples/                    one minimal invocation with a worked output
```

Version 1.0.0. Python 3.8+. Standard library only.

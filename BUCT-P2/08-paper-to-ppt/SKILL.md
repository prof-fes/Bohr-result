---
name: paper-to-academic-deck
description: Turn an actual research paper and the provided PowerPoint template into an editable, evidence-mapped academic deck with page-level claims, verbatim source locators, speaker notes, real figures and honest render/audit records. Never invents paper facts, numbers, units, figures, previews or scores.
---

# Paper → academic deck with a page-level evidence map

Use this skill when a case asks you to turn a real paper/research material plus a
real presentation template (or starting deck) into an academic talk: extract the
mainline, write one claim per slide, locate the evidence (figure/table/section/
page + verbatim quote), build an editable `.pptx` in the supplied template, write
speaker notes, render real previews when a renderer exists, and return a
structured result that can be checked page by page.

The tool separates **reading and authoring** (done by you, from the actual files)
from **verification and construction** (done deterministically by
`scripts/deck_tool.py`). You author `plan.json` from what the paper actually says;
the tool checks every quote/caption against the extracted source text, every
number/unit against the cited evidence, builds native editable PowerPoint objects
in the actual template, reads the `.pptx` back, renders it if a real renderer is
available, and writes `result.json`.

## Runtime and hard rules

- Installed skill: `/skills/weekly-skill` (scripts: `/skills/weekly-skill/scripts/deck_tool.py`,
  `/skills/weekly-skill/scripts/verify_contract.py`).
- Inputs: `/input/case.json` and `/input/task.md` plus the actual paper/figures/template
  files under `/input` (read `environment/resources.yaml` too when present).
- Work under `/app/work`; final deliverables and `/app/output/result.json` belong under
  `/app/output`. Runtime artifacts (`.pptx`, PDF, PNG) are allowed in `/app/output`
  and are retained separately from JSON validity.
- Budget: **64 model requests, 900 seconds, 16384 tokens per response**. Save honest
  partial deliverables early (run `plan` and `finalize` as soon as a first valid plan
  exists; improve incrementally). Never spend the budget retrying a broken dependency.
- The actual input files and original paper are the only source of truth. Do not
  invent paper content, author names, numbers, units, figure captions, images,
  citations, benchmark scores or software state. Do not trust the case's domain
  labels or metadata summary over the actual files.
- Read `output_contract` and `case_id` from the actual `/input/case.json`; do not
  assume field names. `finalize` maps what it can automatically and lets you supply
  the real mapping through `contract_map.json`; `verify_contract.py` is the final
  structural check.
- Do not use generative images, fake data, or a hand-written `.pptx`/preview. If an
  optional dependency is missing, keep what is real and report `blocked`/`partial`
  honestly; never fabricate the missing artifact.
- Do not write outside `/app/work` and `/app/output`; do not put answers/scores in
  the submission (this file is the reusable skill, not a precomputed case answer).

## Procedure

### 0. Read the actual task, case and materials

1. Read `/input/case.json` (especially `case_id`, `output_contract`, any constraint
   fields) and `/input/task.md`. Note the audience, time, exact/max slide count,
   language, template/deck requirements, full-source/uncertainty rules and the
   required output fields.
2. Look at `/input` and `environment/resources.yaml` if present. Do not assume the
   paper is a PDF or that a template exists; `inspect` discovers what is really there.

### 1. Inspect sources and template (never skip)

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py inspect --input /input --work /app/work
```

This writes:

- `work/inspect_report.json` — files + sha256, selected paper/template, constraint
  candidates scraped from `task.md`/case fields (verify them against the actual task),
  detected modules and renderers.
- `work/source_text.txt` / `work/source_text.json` — per-PDF-page extracted text
  (`===== [paper.pdf | PDF page 3] =====`), or text of txt/docx materials. PDFs are
  read with `pypdf` when available, else `pdftotext -layout`. Scanned/encrypted PDFs
  may yield no text layer: that is reported, never silently papered over.
- `work/template_report.json` — slide size, masters/layout names and placeholders
  (idx, name, kind, geometry in inches), existing slides and their placeholder/text
  preview. Only available when `python-pptx` is importable.

Read these files. Decide from the **actual task** (not the scrape alone) the audience,
duration and slide count; record them in `brief`. Look at `template_report.json`:
which layout names exist, whether the base already contains slides that must be
adapted (`starting_deck`) or is a layout-only template (`template`), and whether the
required placeholders exist. If `--paper`/`--template` auto-selection looks wrong,
rerun with `--paper FILE` or `--template FILE` (paths relative to `/input`).

`figures --list`/`--extract-embedded` needs `pypdf`; page rasterization needs
`pdftoppm`/`mutool`/`gs`/PyMuPDF; cropping needs Pillow. If none is available, use the
harness's own PDF/office render tools to obtain a **real** page image/crop and record
its provenance; if that is impossible, design the slide around text/table evidence
without an image. Never draw or generate a substitute figure.

### 2. Obtain real figures (only if the paper has relevant figures)

Inspect the paper's pages and figure captions first. Then try the helper:

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py figures --paper /input/paper.pdf --out /app/work/figures --list
python -B /skills/weekly-skill/scripts/deck_tool.py figures --paper /input/paper.pdf --out /app/work/figures --extract-embedded
python -B /skills/weekly-skill/scripts/deck_tool.py figures --paper /input/paper.pdf --out /app/work/figures --page 5 --crop 0.06,0.08,0.94,0.62 --name fig2 --dpi 160
```

- `--extract-embedded` saves real embedded images (manifest:
  `/app/work/figures/figures_manifest.json`). Embedded extraction can return logos,
  masks or sub-panels: **open and look at every image** (image viewer / vision) and
  confirm it is the intended figure before citing it. Check the page number against
  the caption you read in `source_text.txt`.
- `--page N [--crop x0,y0,x1,y1]` renders a real PDF page (or crop, fractions of the
  page with top-left origin) when a rasterizer + Pillow exist. The returned path and
  provenance are recorded in the manifest.
- If the helper cannot run in this runtime, use the harness PDF-render tool (or
  office renderer) to render the cited page, crop the real figure region with Pillow,
  save the real PNG under `/app/work/figures/`, and record the truth in the plan:
  `image_provenance: {"file": "paper.pdf", "page": 5, "extraction": "page_render_crop"}`.
- Recognised provenance extractions: `embedded_image`, `page_render_full`,
  `page_render_crop`, `provided_material`, `user_supplied`. Every planned image needs
  a real readable PNG/JPEG/GIF/BMP/TIFF/WEBP file (SHA-256 recorded) and provenance;
  there is no generated-image path in this skill.

If the paper has no usable figure (or the runtime cannot extract one), prefer
text/table evidence and say so in `uncertainty`; do not fake a figure.

### 3. Author `/app/work/plan.json` from the actual source

Read the paper text (the source pages) and, where the task requires, the actual
figures. Build the narrative first, then slides. `plan.json` is the single source of
truth for the deck; edit it and rerun `plan`/`build`/`audit` rather than editing the
`.pptx` by hand.

Minimal shape (all keys shown are supported; see the schema reference below):

```json
{
  "schema_version": "1.0",
  "case_id": "<from actual case.json, if present>",
  "source": {
    "paper": "paper.pdf",
    "title": "<actual title read from the paper>",
    "authors": "<as printed>",
    "venue": "<as printed>",
    "year": "<as printed>"
  },
  "brief": {
    "audience": "<from task>",
    "duration_min": 8,
    "slide_limit": 5,
    "slide_exact": 5,
    "template": "template.pptx",
    "template_mode": "auto",
    "language": "en"
  },
  "mainline": {
    "problem": "<research problem, grounded in the paper>",
    "gap": "<optional gap>",
    "approach": "<core method>",
    "key_result": "<key result including its real numbers/conditions>",
    "limitation": "<limitation stated by the paper>"
  },
  "design": {"source_line": true, "slide_numbers": true, "source_line_label": "Source: "},
  "slides": [
    {
      "id": "S1", "role": "title",
      "title": "<paper title or action title>",
      "claim": "<one-sentence takeaway>",
      "bullets": [],
      "notes": "<talk track: context, transition, anticipated question; not a copy of the bullets>"
    },
    {
      "id": "S2", "role": "result",
      "title": "<action title = the page's claim, ideally>",
      "claim": "<one-sentence claim supported by the evidence below>",
      "bullets": ["<short on-slide point 1>", "<short on-slide point 2>"],
      "notes": "<why it matters, transition, backup evidence>",
      "evidence": [
        {
          "id": "E2-1", "kind": "figure", "source": "paper.pdf",
          "locator": "Fig. 2, p. 5", "page": 5,
          "quote": "<verbatim caption copied from the paper>",
          "caption": "<same verbatim caption, including 'Fig. 2.'>",
          "image": "figures/fig2.png",
          "image_provenance": {"file": "paper.pdf", "page": 5, "extraction": "page_render_crop"}
        },
        {
          "id": "E2-2", "kind": "text", "source": "paper.pdf",
          "locator": "Results §3.2, p. 5", "page": 5,
          "quote": "<verbatim sentence from the paper that contains the numbers/units used on the slide>"
        }
      ]
    }
  ],
  "uncertainty": ["<what is genuinely uncertain in the source or conversion>"],
  "limitations": ["<limits of the deck/material>"]
}
```

Rules that the audit enforces (and why):

- **Mainline first.** `mainline.problem/approach/key_result/limitation` are required.
  Slides must re-tell the paper's contribution, not copy paragraph order. Use roles
  `title`, `problem`, `gap`, `approach`, `method`, `data`, `result`, `evidence`,
  `discussion`, `limitation`, `conclusion`, `references`, `agenda`, `divider`.
  One claim per content slide; title should be an action title, with `claim`
  restating the single assertion the page supports. A cover, at least one result/
  evidence/data slide and a conclusion are expected (missing conclusion is a warning;
  missing title/result is a warning that `--strict` upgrades).
- **Slide count.** `brief.slide_limit` is required (max allowed). Use `slide_exact`
  (or `slide_min` + `slide_limit`) when the task gives an exact/minimum count. The
  audit fails when the plan exceeds the limit or violates the exact/minimum; it also
  warns when `inspect`'s task-text candidate disagrees (read the actual task!).
- **Evidence on every content page.** Every slide whose role is not `title`, `agenda`
  or `divider` needs at least one `evidence` entry. Each entry needs:
  - `locator`: concrete pointer with a figure/table/equation/section/page/abstract/
    references/appendix marker (e.g. `Fig. 2, p. 5`, `Table 1, p. 4`,
    `Results §3.2, p. 6`, `Limitations, p. 8`, `Abstract, p. 1`). Generic "paper" is
    rejected.
  - `quote`: verbatim sentence, caption or table row copied from the paper. It is
    compared with the extracted source text after Unicode/whitespace/punctuation
    normalisation, so line breaks and PDF hyphenation are tolerated; wording changes
    or invented text are not. Use `"..."` inside the quoted text only if it is part of
    the source. Keep quotes as full sentences/captions/rows (too short is rejected).
  - `page`: the **1-based PDF page index** shown by `inspect`/`source_text.txt`
    (not the printed journal page number). If given, the quote/caption must be on
    that PDF page (a quote spanning that page and the next is accepted as
    cross-page). If found elsewhere, the error reports the actual pages: fix `page`.
    If omitted, the quote is verified against the whole source and a fixable warning
    `evidence_page_missing` is raised.
  - `source`: usually the paper file (defaults to `source.paper`); use the actual
    supplementary file name for supplementary evidence.
  - `kind`: one of `figure`, `table`, `text`, `equation`, `data`, `result` (measured/
    reported support) or `schematic`, `method`, `background`, `reference`,
    `qualitative` (not measured data). A schematic/diagram/method/background must be
    declared `schematic`/`method`/`background`; it may illustrate a slide but cannot
    be the only evidence on a `result`/`evidence`/`data` slide, and its numbers cannot
    be presented as measured results. Captions/quotes that say schematic/illustration/
    workflow while declared as data get a review warning.
  - `figure`/`table`/`equation` fields (optional when the locator already contains
    `Fig. 2`/`Table 1`/`Eq. (3)`): used to cross-check every "Fig. N"/"Table N"
    mention on the slide and every image caption.
- **Real figures & captions.** An image is either `evidence[].image` (with
  `image_provenance` and `caption` on the same evidence) or an explicit
  `slide.images` entry with `path`, `caption`, `evidence_id`/provenance. Images are
  placed as real pictures in the `.pptx`; a missing file, unknown format, missing
  provenance, missing caption/label or a caption that differs from the evidence's
  verbatim caption is an error. Captions must keep the original figure/table label
  (e.g. `Fig. 2.`), the original caption text (truncating with an ellipsis at the end
  is allowed; rewording is not) and the units/conditions present in the original.
  The linked evidence must carry the same verbatim `caption` (checked against the
  source text too). Optional geometry: `slide.images[i].{left,top,width,height}` in
  inches as a bounding box; the image is contained without distortion. Without
  geometry, images are laid out automatically in the content region (two columns when
  bullets and an image share a page) and a caption box is placed below each image.
- **Numbers and units.** Every numeric token on the slide's title/claim/bullets
  (locators like `Fig. 2`, `Table 1`, `p. 5`, `Eq. (3)` and citation brackets are
  stripped before extraction) must be supported. Support is looked up in this order:
  1. the verbatim `quote`/`caption` of evidence whose kind is not
     `schematic`/`background`/`reference` (best: extend the quote to include the
     number);
  2. `evidence.numbers` — a list of values **read visually from a figure/table**
     (only for figure/table/data evidence). This is accepted but flagged as
     `number_declared_from_figure` for human visual confirmation; never use it to
     smuggle numbers from memory;
  3. the cited PDF page(s) (`evidence.page`) — accepted with a fixable warning to
     quote it;
  4. the full source — warning only (add a page/quote);
  5. if a page is cited and the number occurs only on other pages, or is nowhere in
     the source: **error** (`number_not_in_cited_evidence` / `number_not_supported`).
  A percent token must be followed by `%`/`percent`/`个百分点` in the evidence; a
  slide that changes `12%` to `12` (or vice versa) gets a warning. `exempt_numbers`
  (list of tokens or `{token, reason}`) exists only for structural numbers (e.g. a
  section count in a title) and warns when no reason is given; do not use it to hide
  data. Units attached to numbers are extracted from a physical-unit list (`%`,
  `°C`, `ms`, `mg/L`, `nm`, `μM`, `×`, `倍`, `个百分点`, …) and must occur in the
  evidence quote/caption/page/source or be declared in `evidence.units` (visual
  reading → warning). Equivalent forms (`℃`/`°C`, `µ`/`μ`, `%`/`percent`) are
  normalised; converting `0.85` to `85%` or changing a unit is not silently accepted.
  Notes are also lightly checked: a number in the talk track that appears nowhere in
  the source produces a non-blocking warning.
- **Speaker notes.** Every slide needs `notes` that help a presenter: context,
  transition, what to emphasise, anticipated question or backup evidence. Notes that
  merely repeat the title/claim and most bullets verbatim are an error; notes shorter
  than 40 compact characters are flagged, shorter than 15 are an error. Placeholder
  text (TODO/TBD/待补/…) anywhere is an error. Notes are written into the real
  PowerPoint notes slide and read back by the audit.
- **Density & layout.** Defaults: at most 5 bullets/page, bullet ≤ 64 visual units
  (CJK≈2, ASCII≈1), title ≤ 60 units, body font ≥ 14 pt, title ≥ 22 pt. Exceeding a
  hard limit is an error; soft overages warn. The builder measures text against each
  placeholder/textbox and shrinks the font stepwise down to the minimum; if it still
  does not fit, audit reports `text_overflow_risk` (shorten text or use explicit
  bounds). Explicit placeholder bounds: `placeholders.<key>.bounds = [left, top,
  width, height]` (inches) or an object. Images are contained without distortion and
  checked for overlap against text boxes. Auto row/column layout handles 1–3+ figures;
  prefer at most one figure per slide for readability.
- **Do not present a schematic as data.** If a page's evidence is only schematic/
  method/background/reference, label the slide accordingly (not `result`), avoid
  numeric result claims, and keep numbers out of the claim; or add the real measured
  evidence. Caption wording like "schematic"/"workflow"/"示意图" on a declared data
  figure produces a review warning.
- **Uncertainty & limitations.** Fill `uncertainty` and `limitations` from the actual
  material (sample limits, conditions, what was only read visually, missing
  supplements). The tool adds its own limitations (text-layer verification only,
  geometric estimates, provenance-not-semantics for images, no peer review/scores).

Optional fields for edge cases:

- `slides[].layout`: layout name or 0-based index from `template_report.json`.
  Without it, the builder chooses the best available layout from the template
  (title layouts for cover/divider, content/picture layouts otherwise) and records
  the choice. In `starting_deck` mode reused slides keep their existing layout.
- `slides[].placeholders`: explicit mapping of placeholder role (`title`, `subtitle`,
  `body`, `body2`, `footer`, `slide_number`, `picture`) or exact placeholder name/idx
  to content (string, list of paragraphs, or `{text|paragraphs, font_size, bounds}`).
  Auto mapping fills title, subtitle (cover metadata: authors · venue · year when
  available), body bullets, footer and a source line; use explicit mapping when the
  template has unusual placeholders or a long title needs a specific box.
- `slides[].images`: explicit image entries, each `{path, caption, evidence_id,
  provenance?, left?, top?, width?, height?}`. `caption` defaults to the linked
  evidence's caption; explicit caption must still match it. Use this for multiple
  figures or exact geometry.
- `slides[].exempt_numbers` / `exempt_units`, `slides[].source_line` (override the
  auto "Source: locator" line; set `false` to omit), `slides[].footer`.
- `design`: `source_line` (default true), `slide_numbers` (true), `source_line_label`
  (default `Source: ` for English, `来源：` for zh), `max_bullets` (5), `max_bullet_units`
  (64), `max_title_units` (60), `min_font_size` (14), `min_title_font_size` (22),
  `source_font_size` (9), `caption_font_size` (10), `slide_number_font_size` (9),
  `body_font`/`title_font`/`source_font`/`caption_font` (font family overrides; empty
  = inherit template / theme), `body_font_size`/`title_font_size` (override template
  size), `accent_color`/`muted_color`/`title_color`/`body_color` (hex).
- `brief.template_mode`:
  - `auto` (default): base has slides → `starting_deck`; otherwise → `template`.
  - `template`: clear base slides (masters/layouts/theme kept), add each plan slide
    from its chosen layout; placeholders cloned from the layout are filled.
  - `starting_deck`: reuse the base's first N slides in order (N = min(base slides,
    plan slides)); all existing placeholder text is cleared before refilling so stale
    content does not survive; existing filled picture placeholders are replaced in
    place (placeholder kept) when the plan supplies an image, and are otherwise kept
    and flagged (`existing_picture_kept`); non-placeholder shapes (logos, decorative
    text) are preserved; trailing unused base slides are removed; extra plan slides
    are appended from layouts. Match plan order to the base slides you inspected, or
    use `template` to rebuild cleanly. Old notes are overwritten.
- `brief.require_preview`: if true, missing previews downgrade status to `partial`.

### 4. Validate the plan and generate outline / evidence map / notes

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py plan --plan /app/work/plan.json --work /app/work --out /app/output
```

Writes `/app/output/outline.md` (human-readable slide-by-slide outline with claims,
bullets, evidence locator/quote/checks/notes), `/app/output/evidence_map.json`
(page → evidence → locator, quote/caption check status, labels, numbers/units checks,
image provenance/SHA-256) and `/app/output/speaker_notes.md`. Fix every `ERROR` in
`work/plan_report.json` by editing `plan.json`; read warnings and resolve the ones
that indicate a real problem. `--strict` upgrades fixable warnings (e.g. missing
page, number on page but not in quote, declared visual number/unit, task-count
candidate mismatch) to errors; use it for a final quality pass when feasible, never
to hide an unfixable limitation.

### 5. Build the editable deck

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py build --plan /app/work/plan.json --work /app/work --out /app/output
```

- With `python-pptx` available: opens the actual template/base (`--template` >
  `plan.brief.template` > the template `inspect` selected), applies the template
  mode, fills real placeholder shapes with native editable text (preserving the
  placeholder's paragraph/run styling as a base), adds native text boxes for the
  source line / slide numbers / captions / fallbacks, inserts **real image files**
  (contained, not stretched; cropped to aspect only via explicit box), writes the
  plan's notes into each slide's notes slide, and saves `deck.pptx` atomically.
  It then reads the `.pptx` back with stdlib OOXML parsing and python-pptx, reports
  layout/placeholders/fonts/overflow/overlaps/design-part preservation in
  `work/build_report.json`.
- If `--template`/`plan.brief.template` names a file that does not exist → build is
  `blocked` (`template_not_found`); it refuses to silently substitute. If the plan
  names no template and `inspect` found none, it uses python-pptx's built-in default
  template and records that as a limitation (`template_source`).
- If `python-pptx` is not importable → build is `blocked`
  (`python_pptx_unavailable`), exit code 3, and **no `.pptx` is written**; the plan,
  outline, evidence map and speaker notes remain valid structured outputs. Do not
  hand-write a fake `.pptx` or preview.

Read the build summary. Address `WARN estimated_text_overflow` / `layout_overlap`
before finalizing (shorten text, simplify, or set explicit bounds; rebuild). Exit
codes: 0 built; 3 blocked (honest); 2 plan/build error.

### 6. Render real previews (only when a real renderer exists)

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py render --pptx /app/output/deck.pptx --out /app/output/previews --work /app/work
```

`render` detects, in order: LibreOffice/`soffice` (also common install paths /
`DECK_SOFFICE`), `unoconv`, or a caller-provided command
(`--renderer-cmd` / `DECK_RENDER_CMD`, placeholders `{pptx} {outdir} {pdf} {work}
{dpi}`). It converts the deck to PDF with the real renderer, rasterizes pages with
`pdftoppm` / `mutool` / `gs` / PyMuPDF when available, copies the results to
`/app/output/previews/deck.pdf` and `/app/output/previews/slide-01.png`…, and records
renderer/version/command/returncode/log/duration/output hashes in
`work/render_report.json` (log: `work/render.log`).

- Exit 0: real PDF and/or PNG previews produced (`rendered`, `pdf_only`,
  `rendered_png_only`).
- Exit 3, `status: unavailable`: no real renderer detected. Nothing is faked. If
  the harness provides an office/PDF renderer, use **it** on `/app/output/deck.pptx`,
  save the real PDF and/or page PNGs under `/app/output/previews/`, and rerun
  `finalize`. `finalize` detects those files and labels them `present_external`
  (never claiming `deck_tool render` produced them).
- Exit 3, `status: failed`: renderer ran/failed — inspect `work/render.log`; do not
  present a fake preview. Report `partial` if previews are required.
- **Look at the real previews** when an image reader is available and check overflow,
  clipping, font substitution, figure cropping and caption readability. If you change
  the plan, rerun `build` (which invalidates stale previews) and `render` again.

### 7. Audit the plan and the real `.pptx`

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py audit --plan /app/work/plan.json --work /app/work --out /app/output
```

`audit` recomputes plan checks and reads the actual `deck.pptx` with stdlib OOXML
parsing (works without python-pptx): slide count, every planned title/bullet/source
line present as editable text, every notes slide matching the plan, image
relationships/media hashes, placeholder preservation, template master/layout/theme
parts preserved, build-report freshness, preview completeness. Combined with plan
findings it reports evidence/quote/caption/number/unit/notes/density/schematic issues.
It also converts build-report overflow estimates and geometric overlaps into errors,
since those are the main "looks like a deck but breaks in the room" failures. Exit 0
only when there are zero errors. `--strict` additionally upgrades fixable warnings.
Do not hand-edit `deck.pptx`; edit the plan and rebuild.

### 8. Finalize `result.json` against the real contract

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py finalize --case /input/case.json --plan /app/work/plan.json --work /app/work --out /app/output
```

`finalize` regenerates plan artifacts, audits the current deck, hashes every real
deliverable, and writes `/app/output/result.json` with: `case_id` (from actual
`case.json`), `status` (`success` / `partial` / `blocked` / `failed`), `status_reason`,
`summary`, `main_result`, `outline` (markdown), `evidence_map`, `slides` summary,
`deliverables`, `artifacts` (path/type/bytes/sha256), `sources`, `source_inventory`,
`rendering`, `preview`, `audit` (errors/warnings/counts), `build`, `uncertainty`,
`limitations`, `changes` (from `work/changes.jsonl`), `runtime`, `contract_mapping`
and `contract_check`.

**Contract mapping.** `finalize` reads `output_contract` from `/input/case.json`.
It auto-maps recognised required field names (`case_id`, `status`, `summary`,
`main_result`, `evidence_map`/`evidence`, `outline`/`slide_outline`, `slides`,
`artifacts`, `deliverables`, `sources`, `uncertainty`, `limitations`, `changes`,
`audit`, `rendering`/`render`, `preview`/`previews`, `deck`/`pptx`/`deck_file`,
`page_evidence`, …). For unknown, renamed or nested contract fields, create
`/app/work/contract_map.json` after reading the actual contract:

```json
{
  "fields": {
    "<contract_field>": {"$ref": "main_result.deck"},
    "<another_field>": {"$value": "<literal value chosen from the real result>"},
    "<nested_field>": {"$ref": "preview.files"}
  },
  "extra": {"<optional_extra_top_level_field>": "<value>"}
}
```

`$ref` resolves dot/JSON-pointer paths into the generated result (`main_result.deck`,
`main_result.slide_count`, `preview.files`, `audit.errors`, `evidence_map.slides`,
`artifacts`, …); `$value` embeds a literal. Rerun with:

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py finalize --case /input/case.json --plan /app/work/plan.json --work /app/work --out /app/output --contract-map /app/work/contract_map.json
```

Then run the required final structural check:

```sh
python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json
```

- Exit 0 = `status: pass` (contract satisfied). Exit 3 = `unverified` (contract could
  not be interpreted, e.g. prose-only; record that coverage is unverified and do not
  claim a pass; `finalize --strict` returns 3 for this case). Exit 2 = concrete
  missing/mismatched fields — fix `plan.json`/`contract_map.json` and rerun
  `finalize`, never invent values or delete artifacts to satisfy a check.
- `finalize` exit codes: 0 success with satisfied/unverified contract; 2 contract
  failure or failed status; 3 honest partial/blocked, or unverified under `--strict`.
  A non-zero exit is a signal to report the real limitation, not to fabricate.

### 9. Report honestly

In your final answer for a case, state: case id, status and reason, the real output
files, slide count, what was verified (quotes/pages/captions/numbers/units, deck
read-back, template preservation, renderer/preview origin), and the actual
limitations/uncertainty (no renderer, no text layer, visual readings, missing
contract fields). Never report a benchmark score or a hidden-case outcome.

## Outputs and status semantics

Under `/app/output`: `outline.md`, `evidence_map.json`, `speaker_notes.md`,
`deck.pptx` (only when built), `previews/deck.pdf` + `previews/slide-01.png`… (only
real renders), `result.json`. Under `/app/work`: `inspect_report.json`,
`source_text.{json,txt}`, `template_report.json`, `plan.json` (yours),
`plan_normalized.json`, `plan_report.json`, `evidence_map.json`, `build_report.json`,
`audit_report.json`, `render_report.json`, `render.log`, `changes.jsonl`,
`finalize_report.json`, `figures/` (real extracted images + manifest), optional
`contract_map.json`.

`status` in `result.json`:

- `success` — editable `deck.pptx` built from the real template, plan+deck audit has
  0 errors, build report fresh. Previews may be `unavailable`/`not_run` when no real
  renderer exists unless `brief.require_preview` is true (recorded as a limitation);
  `present_external` previews are listed with their honest origin.
- `partial` — some real artifact exists but something required is missing or failed:
  audit errors, missing/stale build report, renderer failed, required preview
  missing, or no deck built yet but plan artifacts exist.
- `blocked` — a required dependency is unavailable (`python_pptx_unavailable`,
  `template_not_found`); plan/outline/evidence/notes are kept, no deck is faked.
- `failed` — plan missing/invalid or build failed with no usable result.

`preview.status`: `rendered`, `pdf_only`, `rendered_png_only`, `present_external`,
`unavailable`, `failed`, `not_run`. `degraded`/missing pieces are always listed in
`uncertainty`/`limitations` and `status_reason`.

## Failure handling (what the skill does, honestly)

| Situation | Behaviour |
|---|---|
| `python-pptx` missing | `inspect` still extracts sources; `plan` works (stdlib); `build` returns rc 3 `blocked`, writes no `.pptx`; `finalize` → `blocked` (or `partial` if only plan exists), keeps outline/evidence/notes. |
| No template / template path missing | No template anywhere → documented python-pptx default fallback + limitation. Named template missing → `blocked` (`template_not_found`), no silent substitution. |
| Encrypted/scanned PDF, no text layer | `inspect` records warnings/`text_extractable:false`; quotes/captions/numbers are reported unverified (warnings, not fake passes); use OCR/harness tools, cite pages, verify visually; never invent quotes. |
| Figure extraction fails / image is a logo or mask | `figures` reports what is real; verify visually; use page-render crop or harness PDF render; otherwise text/table-only slides; never generate an image. |
| No renderer | `render` rc 3 `unavailable`, no fake preview; use harness office/PDF renderer and put real files in `/app/output/previews/`; `finalize` labels them `present_external`; if `require_preview`, status `partial`. |
| Renderer runs but fails | `render` rc 3 `failed`, log kept; `finalize` → `partial`; report the failure. |
| Overfull slide / long title | Builder shrinks stepwise to the minimum font; audit flags remaining `text_overflow_risk`/`layout_overlap`; cut text or set explicit bounds; never shrink below ~11 pt or cover the footer. |
| Quote/number/unit not in source | Hard errors with slide/evidence id and the actual pages where found; fix the plan from the paper or remove the claim; never relax checks by inventing evidence. |
| Number only in figure pixels | Put it in `evidence.numbers` (+ `units`), keep a real image + verbatim caption; audit flags `number_declared_from_figure` for human confirmation; notes must not invent other numbers. |
| Slide-count conflict | Plan `brief` is enforced; task-text candidates are warnings (read the task); `--strict` upgrades them. |
| Unknown `output_contract` | `finalize` auto-maps known names, reports unmapped required fields and `verify_contract` errors; write `contract_map.json` with `$ref`/`$value` from the real result. |
| `verify_contract` unverified | Record that coverage is unverified; do not claim a pass; never fabricate a contract or fake score. |

## Self-check and maintenance

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py --self-test
python -B /skills/weekly-skill/scripts/verify_contract.py --self-test
python -B /skills/weekly-skill/scripts/deck_tool.py --help
python -B /skills/weekly-skill/scripts/verify_contract.py --help
```

`--self-test` runs a synthetic fixture (never a real paper/case/score): quote
normalisation, plan validation, evidence map, 11 tamper checks, strict mode and
placeholder/notes/number checks; **only when `python-pptx` is actually importable**
it also builds/reads/audits/finalizes a 4-slide synthetic `.pptx` with a synthetic
PNG and a synthetic contract. Without python-pptx it prints `SKIPPED` for that
optional smoke and still exits 0 for the stdlib checks. `verify_contract.py` is the
shared verifier (copied unchanged); keep both scripts beside each other.

When updating: add new flags to both argparse and the top-level `EPILOG`/`README`
tables; keep `--help` and docs in sync; run both self-tests; keep the submission
text-only (no `.pptx/.pdf/.png` inside `/skills/weekly-skill`); never embed paper
answers, credentials or scores. Version/paths: see `README.md`.

---
name: academic-ppt-template-layout
description: Adapt an academic slide deck or explicit outline onto a real PowerPoint template while preserving master/layout/placeholder/theme inheritance, fitting text within a bounded font ladder and equal-ratio image geometry, auditing saved-package geometry, verifying real previews, and mapping the actual output_contract. Use for 学术 PPT 模板适配、母版/版式/占位符继承、批量版式约束、图表等比适配 and migrating a starting deck to a new template.
---

# Academic PPT template and layout adaptation

Use this skill when a case asks you to move academic content (a **starting deck**,
a paper plus an **explicit outline**, or a source deck to be restyled) onto a
**real target PowerPoint template**, keeping the template's masters, layouts,
placeholders, theme fonts and theme colours, and producing an editable `.pptx`
with page evidence, geometry/inheritance audit, honest gaps and a real rendered
preview when one can be produced.

This skill is built for **template/layout adaptation**. It is not a paper
summariser, a chart generator, or a slide-design-from-scratch tool. It never
invents facts, templates, previews, benchmark scores or hidden-case results.

## Runtime and guardrails

- Installed skill: `/skills/weekly-skill`; inputs: `/input/case.json`, `task.md`
  and the actual material files under `/input`.
- Work in `/app/work`; write final artifacts and `/app/output/result.json` under
  `/app/output`. The script creates these directories when needed.
- Execution budget stated by the runtime contract: **64** model requests,
  **900** seconds, 16384 tokens per response. Work in small deterministic steps:
  produce a plan/partial result early, then build and verify; do not spend the
  budget retrying a failed renderer.
- `scripts/deck_tool.py` is standard-library Python. `python-pptx` is optional
  for the actual build; Pillow/pypdf are optional. If `python-pptx` is absent
  the same command honestly produces a **plan-only partial result** (no `.pptx`
  is fabricated).
- **Template and content come from the actual input files.** No template,
  source deck, figure, answer or formal case output is bundled in this
  submission. The hidden fixed cases are not public; do not pretend to know
  them. `examples/minimal_example.md` is synthetic and illustrative only.
- Never rewrite or paraphrase source claims, numbers, units or figure numbers
  to make a page fit. Never lower text indefinitely or stretch an image. When a
  page cannot be placed honestly, emit a gap record and a repair suggestion (or
  a clearly marked gap page with `--on-overflow gap-page`).

## Inputs and discovery

The tool looks for a target template (`.pptx`/`.potx`/`.ppsx`), content (source
deck or outline) and optional paper material. Selection order is:

1. explicit flags: `--template`, `--source`, `--outline`, `--constraints`;
2. path hints in `case.json` (keys such as `template`, `source_deck`, `outline`,
   `paper`, also inside `inputs`/`constraints`/`requirements`);
3. filenames and deck structure (e.g. `*template*` vs `*source*`/`*deck*`,
   `.potx`, a deck with zero slides, a zero/one-remaining-deck rule). Ambiguous
   choices become a warning gap and can be fixed by passing the flag explicitly.

Content precedence: `--outline` > `--source` > auto-discovered source deck >
auto-discovered outline > paper/material. If both a source deck and an outline
are auto-discovered, the starting deck is the content source and the outline is
listed as a reference; pass `--outline` to override. A source deck or outline
is mapped page by page; nothing is dropped or merged silently.

If only a paper/material (`.pdf`/`.txt`) is present, the tool extracts text with
`pypdf` (when installed) or asks for the runtime PDF tool, saves
`work/source_material_text.md` with page anchors, and stops with status
`blocked` and an `outline_required` gap: choosing claims and page evidence is an
authoring decision, so you must write the explicit outline yourself and rerun.

## Output contract (what is produced)

All outputs are written under `--out` (default `/app/output`):

| File | When | Content |
|---|---|---|
| `result.json` | always | case identity, status, summary, `output_contract`-mapped fields, evidence, sources, gaps, changes, render, verification |
| `adaptation_report.md` | always | human-readable report generated from the same result object |
| `template_audit.json` | template readable | masters, layouts, placeholders, geometry, theme fonts/colours, font audit inputs |
| `adaptation_plan.json` | pages planned | content→layout mapping, fit trials, image geometry, fallbacks, constraints |
| `page_audit.json` | pages planned | per-page planned geometry + saved-package audit (when built) + batch checks |
| `adapted_deck.pptx` | built | editable deck on the target template, real layouts/placeholders, notes, page numbers |
| `render/preview.pdf` (or PNGs) | only when verified/supplied | real preview copied from local renderer or from `--render-dir` |

`result.json` always keeps `case_id`, `status`, `summary`, `sources`, `evidence`,
`uncertainty`, `gaps`, `repairs`, `changes`, `artifacts` and the detailed
`template_audit` / `page_audit` / `adaptation_plan` views. Its `output_contract`
handling is generic: the tool reads the actual contract from `/input/case.json`
(JSON Schema, wrapper schema, required-name list, or field map), keeps native
fields, maps real values for common aliases (for example `page_evidence` →
`evidence`, `deck_path` → `pptx_path`, `pdf_path` → `preview_pdf`), and leaves
anything it cannot map in `contract.unresolved` — it never fills a required
field with invented data. The final `verification` block is the result of
running the copied `scripts/verify_contract.py` against the actual case and
result.

## Procedure

### 1. Read the actual case and task

Read `/input/case.json`, `task.md` and list the input material. Check
`case_id` and `output_contract` in the case file; read `task.md` for audience,
duration, fixed slide count/range and full-source rules.

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py --case /input/case.json --plan-only --work /app/work --out /app/output
```

`--plan-only` (or a missing `python-pptx`) performs template audit, content
extraction, layout mapping, text fit and image geometry **without** writing a
`.pptx`. Use it early to inspect `template_audit.json` / `adaptation_plan.json`
and to review gaps before authoring or adjusting an outline. The run is
`partial`, not a failure.

### 2. Author an explicit outline only if the case has no usable source deck

Use the outline JSON or Markdown dialect documented in `README.md` and
illustrated in `examples/minimal_example.md`. Put every page's source locator
on the page (`[source: paper §3.2, Fig. 2]`) so page evidence is real. Keep
claims, numbers and units verbatim from the source; do not invent missing data.
Outlines can request a layout by name (`layout: Two Content` or JSON `layout`),
set `role`, and choose per-figure `fit: contain|crop`.

### 3. Run the full build

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py --case /input/case.json --work /app/work --out /app/output
```

or with an authored outline:

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py --case /input/case.json --outline /app/work/outline.md --work /app/work --out /app/output
```

The tool removes only the template's **sample slides**, keeping all masters,
layouts, theme and layout parts untouched. Each new slide is added from the
chosen real layout; title/body/picture/table placeholders are filled in place,
and the saved package is re-opened to prove the inheritance and geometry.
Template sample-slide removal and every per-page placement are recorded in
`changes`.

### 4. Produce a real rendered preview and verify it

The script probes local `soffice`/`libreoffice`. If one exists it renders a
real PDF into `/app/output/render/preview.pdf` and verifies page count. If no
local renderer exists it records `render.status = "unverified"`, generates
**no** preview, and keeps the run `partial`; do not claim a render.

When the runtime provides a host office renderer (for example the `office`
skill's document conversion/rendering tool, as in the authoring environment),
render the **actual built** `adapted_deck.pptx` to a real PDF and/or one PNG
per slide, put those files in `/app/output/render/`, then rerun with:

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py --case /input/case.json --render-dir /app/output/render --work /app/work --out /app/output
```

The tool copies the real previews into `/app/output/render/`, compares the PDF
page count (or PNG count) with the slide count, and only then sets
`render.status = "verified"`. Previews are never drawn, mocked or copied from
the source/template.

### 5. Review gaps, constraints and uncertainty

Read `adaptation_report.md`, `page_audit.json` and `result.json`:

- `gaps` are the honest deviations: overflow at the last ladder step, missing
  image, missing font, unsupported source shape (chart/SmartArt/video), no
  suitable placeholder/fallback text box, caption moved to notes, missing
  renderer, slide-count constraint violation, contract fields that could not be
  mapped. `repairs` repeats the actionable suggestion for each gap.
- `status = "success"` requires: deck built, saved-package audit pass, render
  verified, no error gaps, and `verify_contract` pass. Otherwise the run is
  `partial` (degraded reasons in `degraded`), `blocked` (no readable template
  or no structured content source), or exits non-zero on fatal errors.
- If the slide count does not meet a fixed task constraint, the tool does
  **not** silently drop/merge slides. Edit the outline/source mapping or pass
  explicit constraints, then rerun.

### 6. Finish with the structural contract check

```sh
python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json
```

Exit 0 is a machine pass; exit 2 lists missing/empty/mismatched required fields
or missing referenced files; exit 3 means the contract was prose-only and its
coverage is **unverified** (not a pass). `deck_tool.py` already runs this check
and records `verification`; run it explicitly as the final gate after any
manual structural edits. Do not claim a pass when the status is unverified or
when required fields are unresolved.

## Adaptation rules (what “real template use” means)

- **Inheritance:** slide → layout (slide rels) → master (layout rels) → theme
  (master rels). New slides use the target layout objects; title/body text is
  written into the cloned placeholders (`p:ph` idx), pictures use picture
  placeholders (`insert_picture`) or placeholder-linked `p:pic` for content
  placeholders, tables are native `p:graphicFrame` tables linked by `p:ph`.
  Master/layout/theme part bytes are never modified; the saved package is
  re-read and compared.
- **Layout mapping:** scored against every target layout's real placeholder
  types, role/type affinity, layout-name hints, capacity, source-layout hint,
  and a fit check of text in candidate placeholders. The chosen layout and top
  candidate scores/reasons are recorded per page.
- **Safe type area:** union of the layout's title/subtitle/content placeholders
  inset by 0.08 in (or slide bounds inset 5%/6% when there are no placeholders),
  used for fallback boxes and captions. Native text fits inside each
  placeholder's own rectangle minus its text insets.
- **Typography:** base sizes come from the target layout placeholder's own
  `a:lstStyle` merged over the master `p:txStyles`; title/body floors are
  readable minimums (title 24 pt, body 14 pt, caption/table 10 pt, footer 8 pt).
  Shrinking uses at most five ladder steps `[1.0, 0.92, 0.85, 0.78, 0.72]` and
  never goes below the floors; if it still overflows, the page is flagged, not
  squeezed further. Subtitles use a layout-stated size, else an explicitly
  recorded derivation (50 % of title, clamped 16–24 pt). Runs in placeholders
  leave font names/colours inherited from the template theme; fallback text
  boxes use theme-font tokens (`+mj-lt/+mj-ea` or `+mn-lt/+mn-ea`, `tx1`).
- **Images:** equal-ratio only. `contain` is the default (letterboxed, centred,
  no distortion); `crop` is equal-ratio cover with centred crop and is only used
  when an explicit outline block or `--image-fit crop` asks for it (producing an
  `image_cropped` warning). `scale_x == scale_y`, distortion 0, bounds and
  aspect ratio are audited on the saved package.
- **Tables:** native editable tables with template theme table style; column
  widths and row heights are estimated from wrapped cell text; the table font
  uses the same bounded ladder and is flagged (`table_overflow`) if it still
  does not fit. Cell text is never truncated.
- **Batch consistency:** page numbers are added by cloning the target layout's
  own slide-number placeholder and inserting a live `a:fld type="slidenum"`
  field; footer text uses the layout's footer placeholder when present; title
  geometry is inherited from the layout so pages sharing a layout share the
  same title rectangle. `page_audit.json` records title/text sizes, placeholder
  links, bounds, image ratio/crop and notes for every page.
- **Page evidence and notes:** every page carries its evidence locators from
  the source deck (slide/shape anchors) or outline (`[source: ...]`). Speaker
  notes from the source are kept, and `[evidence/...]` lines are appended so
  each saved slide's notes carry its provenance. Missing evidence is reported,
  not invented.
- **Fonts:** theme/master/layout declarations are preserved; declared fonts are
  checked against installed families (Windows registry, `fc-list`, font-dir
  scan). Missing fonts are warning gaps with a suggested installed fallback;
  unknown availability is never reported as missing.
- **Unsupported source content:** charts, SmartArt, video and non-table graphic
  frames are not migrated losslessly; they become error gaps with repair
  advice. SVG/WebP/EMF/WMF are not embedded reliably by python-pptx (they are
  reported as `unsupported_image_format` with a "convert to PNG/JPEG" repair,
  never silently converted); a corrupt raster image that fails embedding is
  replaced by a visible notice for that image only (`image_embed_failed`), so
  the rest of the deck is still built and audited.

## Failure handling summary

| Situation | Behaviour |
|---|---|
| no readable target template | `status=blocked`, `template_missing`/`template_unreadable` gap, exit 2, no template claims |
| no source deck/outline, only paper | extract text with page anchors (if possible), `outline_required` gap, `blocked`, exit 2 |
| missing `python-pptx` / `--plan-only` | template audit + plan + reports, `partial`, no `.pptx`; never faked |
| template is `.potx` | rewrapped as `.pptx` under `work/compat` (content type only), recorded in `changes` |
| no local renderer | `partial`, `render_unverified` warning; use host renderer + `--render-dir` |
| supplied preview page count ≠ slides | `render_mismatch` error, `partial`, exit 2 if contract requires preview |
| text overflows at the last ladder step | error gap `text_overflow` + repair; content kept at that size; with `--on-overflow gap-page` a visible gap page is emitted and the original text is moved verbatim to notes |
| title overflows | error gap `title_overflow` with shorten/choose-larger-title advice; never truncated |
| no suitable placeholder | alternative layout chosen; if still needed, theme-styled fallback text box inside the safe area with a warning gap; if no free space, error gap and text preserved in notes |
| fixed slide count violated | error gap `constraint_violation`; no silent dropping/merging; edit outline and rerun |
| missing image / unreadable image | error gap, visible `[figure missing]` notice, no fake figure |
| unsupported source chart/SmartArt | error gap with re-render/rebuild advice |
| contract prose-only / non-interpretable | `verification.status = "unverified"`, exit 3 from verify_contract, status stays `partial` |
| contract required field not mappable | kept in `contract.unresolved`, verification fails, no fabricated value |

## Self-check

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py --self-test
python -B /skills/weekly-skill/scripts/verify_contract.py --self-test
```

`deck_tool.py --self-test` is pure standard library and covers geometry, text
wrap/fit ladder and floors, contain/crop ratio math, table planning, outline
parsing (Markdown + JSON), theme parsing, layout scoring, overflow/gap-page
fallbacks, missing images, constraints, font audit and contract alias mapping.
It writes no files and is not a formal case result. Real end-to-end smoke tests
(local synthetic fixtures, `python-pptx` build, real rendered PDF, plan-only
degradation) were run by the author outside the submission package and are
reported honestly in `SUBMISSION.md`; no hidden-case or benchmark scores are
claimed.

## Limits

- Chart/diagram/equation editing and animation are out of scope.
- Text-fit is a conservative character-width/line-height estimate, not glyph
  measurement; the real preview is the visual ground truth.
- Only the template's own layouts are used; the tool never creates new layouts
  or modifies the master.
- The template's sample slides are removed; do not pass a deck whose actual
  content must be kept as the template — use it as `--source` instead.
- No network calls, no bundled fonts, no bundled templates or case data.
- Version: see `--version` (1.0.0).

# academic-ppt-template-layout — `deck_tool.py`

A single-file, template-first academic slide **adaptation** tool for the
"学术 PPT 模板与格式适配" task. It reads a real target template and a starting
deck or explicit outline, maps content to the template's actual layouts and
placeholders, enforces an explainable typography/spacing/image geometry
contract, builds an editable `.pptx` when `python-pptx` is available, audits
the saved package, and maps the real case `output_contract`.

Version: `deck_tool.py` 1.0.0. Authoring environment: Python 3.12 + python-pptx
1.0.2 + Pillow 12.3 + pypdf 6.21 for the real smoke tests; the script itself
imports only the standard library at module level. `python-pptx`, Pillow and
pypdf are optional and probed at runtime.

## Files

| File | Role |
|---|---|
| `SKILL.md` | executable instructions for an Agent using the skill |
| `scripts/deck_tool.py` | the only domain script: audit, map, fit, build, audit, render-check, contract-map, report |
| `scripts/verify_contract.py` | copy of the shared structural verifier (case identity, `output_contract`, referenced files); also run by `deck_tool.py` |
| `examples/minimal_example.md` | synthetic, illustrative outline and invocation — not a formal case result |
| `README.md` | this developer/ops reference |
| `SUBMISSION.md` | 好任务 / 好作品 / 好效果 |
| `GITHUB_URL.txt` | public repository directory and this `SKILL.md` |

Only these text files are submitted. No template, deck, figure, PDF, PNG or
pre-generated answer is shipped. The hidden fixed cases are not public; all
template/content inputs are read from the actual run directory.

## Installation / requirements

Copy the submission directory to `/skills/weekly-skill` (the evaluator does
this automatically). Nothing is installed by the skill and it needs no network.

- Required: Python 3.9+ standard library only (`zipfile`, `xml.etree`, `argparse`,
  `hashlib`, `subprocess`, ...). `python -B` is recommended.
- Optional for building `.pptx`: `python-pptx` (tested 1.0.2). If it is
  missing, the run is plan-only (`partial`) and no `.pptx` is written.
- Optional for image probes in the build environment: Pillow; the standard
  library already reads PNG/JPEG/GIF/BMP/WebP/SVG headers for planning.
- Optional for PDF material text: `pypdf`.
- Optional for local rendering: `soffice`/`libreoffice` on `PATH` or in a
  standard install location. When absent, use the host office renderer and pass
  `--render-dir`; the tool never invents a preview.

## Quick start

```sh
# pure standard-library self-test (no files written)
python -B /skills/weekly-skill/scripts/deck_tool.py --self-test

# template audit + mapping/plan only; no pptx; useful before authoring an outline
python -B /skills/weekly-skill/scripts/deck_tool.py --case /input/case.json --plan-only --work /app/work --out /app/output

# full run (auto-discovers template/source deck or outline in the input dir)
python -B /skills/weekly-skill/scripts/deck_tool.py --case /input/case.json --work /app/work --out /app/output

# with an authored outline (takes precedence over --source)
python -B /skills/weekly-skill/scripts/deck_tool.py --case /input/case.json --outline /app/work/outline.md --work /app/work --out /app/output

# after rendering the built pptx with the host office renderer into /app/output/render
python -B /skills/weekly-skill/scripts/deck_tool.py --case /input/case.json --render-dir /app/output/render --work /app/work --out /app/output

# final structural check
python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json
```

Run `python -B scripts/deck_tool.py --help` for the full option list.

## CLI reference

| Flag | Meaning |
|---|---|
| `--case PATH` | original `case.json` (default `/input/case.json` if present); supplies `case_id`, `output_contract`, constraint hints |
| `--task PATH` | `task.md` (default `<input-dir>/task.md`); parsed for audience, duration, fixed slide count/range, full-source rule |
| `--input-dir DIR` | directory to scan for template/source/outline/figures (default: dirname of `--case`, else `/input`) |
| `--template PATH` | target `.pptx`/`.potx`/`.ppsx`; overrides discovery |
| `--source PATH` | starting deck `.pptx`, outline `.json`/`.md`, or paper `.pdf`/`.txt` |
| `--outline PATH` | explicit content outline (`.json` or documented `.md`); precedence over `--source` |
| `--constraints JSON_OR_PATH` | explicit constraint object (string or JSON file), e.g. `'{"slide_count": 8, "audience": "lab meeting"}'` |
| `--image-fit {auto,contain,crop}` | `auto` = per-block fit (default contain); contain/crop force the strategy; never stretches |
| `--on-overflow {report,gap-page}` | at the last ladder step: keep content at that size and report (default), or emit a marked gap page and move the original text verbatim to notes |
| `--render {auto,none}` | probe local LibreOffice and render a real PDF, or skip local rendering |
| `--render-dir DIR` | real previews (PDF/PNG) rendered from the built deck by the host renderer; copied into `<out>/render`, page count verified |
| `--renderer-label TEXT` | label recorded for externally supplied previews |
| `--work DIR` | working directory for extracted assets/material text (default `/app/work`) |
| `--out DIR` | output directory (default `/app/output`) |
| `--plan-only` | skip the `.pptx` build; still writes audit/plan/report/result |
| `--version` | print tool version |
| `--self-test` | pure standard-library checks (currently 101 checks) |

Exit codes: `0` when a result was written and contract verification is not
`fail` (status may be `success` or `partial`); `2` when the run is `blocked` or
`verify_contract` reports `fail`; `1` for an unexpected fatal error. The
machine-readable status is always in `result.json` (`status`, `degraded`,
`status_reason`, `verification.status`).

## Input discovery

1. `--template` / `--source` / `--outline` / `--constraints` if given.
2. Path hints inside `case.json` (top level or nested under dicts; keys such as
   `template`, `template_path`, `target_template`, `source_deck`, `source`,
   `starting_deck`, `outline`, `outline_path`, `paper`, `material`, ...).
3. Filename/structure heuristics in the input dir (recursive to depth 4,
   skipping `work/out/output/render`): `.potx`/`*template*`/`*target*` for the
   template; `*source*`/`*deck*`/`*start*` for the source deck; `*outline*`/
   `*plan*`/`*slides*` for an outline; PDF or non-task text for material.
   For two deck files: template score = template tokens + `.potx` + zero-slide
   bonus; source score = source tokens; ties are reported as
   `template_selection_assumed` / `source_selection_assumed` warnings and can
   be fixed with explicit flags.
4. Content choice: explicit `--outline`; explicit `--source`; auto source deck;
   auto outline; paper/material. A source deck with no slides falls back to an
   outline when one exists.

## Outline formats

### JSON outline

```json
{
  "title": "Deck title",
  "meta": {"audience": "lab meeting", "duration_minutes": 15, "slide_count": 8, "footer": "optional footer"},
  "slides": [
    {"role": "title", "title": "Deck title", "subtitle": "Author / venue"},
    {"role": "bullets", "title": "Motivation", "bullets": ["point", {"text": "nested", "level": 1}], "evidence": ["paper §1"], "notes": "speaker script"},
    {"role": "figure_text", "title": "Result", "bullets": ["claim"], "images": [{"path": "figures/fig1.png", "caption": "Fig. 1 ...", "fit": "contain", "source": "paper Fig. 1"}], "evidence": ["paper §3, Fig. 1"]},
    {"role": "two_col", "title": "Design", "columns": [{"heading": "Left", "bullets": ["a", "b"]}, {"heading": "Right", "bullets": ["c", "d"]}]},
    {"role": "table", "title": "Comparison", "table": {"headers": ["Model", "MAE"], "rows": [["MLP", "0.14"], ["GNN", "0.10"]]}, "evidence": ["paper Table 1"]},
    {"role": "closing", "title": "Thank you - Q&A", "subtitle": "Questions", "evidence": ["closing"]}
  ]
}
```

Accepted slide keys: `title` (or `heading`/`claim`), `subtitle`, `role`,
`layout` (explicit target layout name), `bullets`/`points`/`items`, `columns`,
`images`/`figures` (string or object with `path`/`src`/`file`, `caption`,
`source`, `fit`, `column`), `table` (`headers`+`rows`, `rows` with header first,
or list of dicts), `notes`/`speaker_notes`/`script`, `evidence`/`sources`/
`source`, `blocks` (explicit list of `bullets`/`image`/`table` blocks).
Image paths resolve relative to the outline file directory, then the input
directory, then the working directory. Missing images are never fetched over
the network; they become `missing_image` gaps.

Roles: `title`, `section`, `agenda`, `bullets`, `figure`, `figure_text`,
`two_col`, `table`, `conclusion`, `references`, `closing`, `statement`,
`content`. If omitted, a role is inferred from block types and title keywords
(conclusion/references/closing).

### Markdown outline

Documented dialect (see `examples/minimal_example.md` for a runnable synthetic
sample):

```text
---
title: Deck title
audience: lab meeting
duration_minutes: 15
slide_count: 8
footer: optional footer
---

# Deck title (optional; a '#'-only file is also treated as slides)
## Cover title
subtitle: A subtitle block
> speaker notes line 1
> speaker notes line 2
[source: paper §1]

## Two-column page
### Left column heading
- point
  - nested point
### Right column heading
- point
[source: paper §2]

## Figure page
![Fig. 1. Caption text](figures/fig1.png) {fit=contain, source=paper Fig. 1}
- bullet beside the figure
[source: paper §3]

## Table page
| Model | MAE |
|---|---|
| MLP | 0.14 |
| GNN | 0.10 |
[source: paper Table 1]

## Thank you - Q&A
subtitle: Questions
[source: closing]
```

- `## ` starts a slide; `### ` starts a column block; two or more column blocks
  become a `two_col` page with left→right reading order.
- `- ` / `* ` / `1. ` bullets; two-space indentation per level (max level 4).
- `![caption](path) {fit=contain|crop, source=...}` image block; the fence is
  optional.
- `> ` speaker notes; `[source: ...]` / `source: ...` evidence lines;
  `role:`, `layout:`, `subtitle:` metadata lines; pipes tables.
- Plain lines become level-0 bullet text. `[source: ...]` is required for strong
  evidence mapping; slides without it get an `evidence_missing` warning (the
  evidence list is not invented).

## What the run does

1. **Template audit** — OOXML read with `zipfile` + `xml.etree`: slide size,
   masters, `p:txStyles` (title/body/other levels), layouts (name, raw type,
   placeholder `type`/`idx`, explicit rectangles, `bodyPr` insets, `lstStyle`),
   theme colour scheme, major/minor latin/ea/cs fonts and script fallbacks,
   sample-slide count, SHA-256 of every relevant part. Layout placeholder
   rectangles without an explicit `a:xfrm` inherit from the matching master
   placeholder (`title` → master title; `body/object/picture/table/chart` →
   master body; footer/date/slide-number → same kind). `rect_source` records
   `layout` / `master` / `none`.
2. **Content extraction** — source deck: raw OOXML (works without python-pptx);
   title/subtitle/body placeholder text, picture blobs saved with SHA-256 under
   `work/assets/`, native tables, notes, layout name/type per slide. Effective
   placeholder geometry is resolved through the source layout/master so column
   detection and caption detection work for inherited placeholders. Captions in
   a body placeholder under a figure are attached to that figure; side-by-side
   content becomes column blocks; charts/SmartArt/video become error gaps.
   Text is copied verbatim (whitespace only normalised).
3. **Layout scoring** — per page, every target layout is scored by role/type
   affinity, layout-name hints, real placeholder capabilities (title, subtitle,
   text, picture, table slots), content capacity, source-layout-name/type hints
   and fit-aware text checks (fits at base +8, needs shrink −4, overflows at the
   last step −30). Explicit `layout:` requests win (with a warning if not
   found). Top candidate scores/reasons are stored.
4. **Placement** — title → title placeholder; subtitle → subtitle slot, else
   body slot or a theme-styled fallback box; bodies → body/object slots
   (column-aware for two-column layouts); tables → table/object/body slot;
   images → picture placeholder, then remaining content slots (placeholder-
   linked `p:pic` when a single image fills a content placeholder), or a grid
   in one slot; captions → picture-caption body slot, an unused slot below the
   image, or a caption strip directly under the fitted figure. Unused cloned
   placeholders are removed. If no placeholder is free the tool uses the safe
   area below the title only when it does not overlap placed content; otherwise
   it records `no_free_space_for_*` and preserves the text/table in notes.
5. **Text fitting** — deterministic estimator: per-character width table for
   CJK/fullwidth (1.0 em), Latin upper/digits (0.64), lower (0.53), narrow
   (0.30), wide (0.86), spaces (0.30), with 4% width and 4% height safety;
   greedy wrapping at word boundaries with character fallback for over-long
   tokens; per-paragraph height = lines × size × line factor × 1.04 + template
   spacing; indents from master `marL`. Ladder: at most 5 steps
   `[1.0, 0.92, 0.85, 0.78, 0.72]`; floors: title 24 pt, body 14/12/11/10/10 pt
   per level, caption/table 10 pt, footer 8 pt (a floor never exceeds the
   template's own base). If the last step still overflows, the page keeps its
   content at that size and gets `text_overflow`; with `--on-overflow gap-page`
   the body becomes a visible GAP PAGE notice and the original text is moved
   verbatim into speaker notes. Titles never shrink below 24 pt or truncate.
6. **Image geometry** — `contain` = `min(cw/iw, ch/ih)` centred, letterboxed;
   `crop` = equal-ratio cover with centred crop fractions; `scale_x ==
   scale_y`, distortion 0; rendered rectangles rounded to EMU and verified
   against the saved XML; crop is never the default for charts (a warning gap
   is emitted whenever crop is used).
7. **Tables** — editable `a:tbl`; columns weighted by content length with a
   minimum share, widths sum to the slot; row heights from wrapped cell text
   with 0.08 in horizontal / 0.05 in vertical cell margins; font ladder
   16→10 pt; theme table style (Medium Style 2 - Accent 1); `first_row` on;
   overflow reported with exact needed/available inches.
8. **Build** — starts from the target template, drops only its sample slides
   (and their rels), adds a slide per page from the chosen layout, fills cloned
   placeholders, sets notes, clones the layout's slide-number placeholder with
   a live `a:fld type="slidenum"` and optional footer placeholder. Text runs in
   placeholders leave fonts/colours inherited; explicit sizes only when the
   ladder chose a smaller size, for derived subtitle sizes, captions, tables
   and fallback boxes. `.potx`/`.ppsx` are re-wrapped as `.pptx` under
   `work/compat` (content type only) because python-pptx expects presentation
   content type; recorded in `changes`.
9. **Saved-package audit** — re-opens the output with the standard library:
   slide→layout relationship target equals the planned layout; layout/master/
   theme part SHA-256 equal the template's; every planned linked `p:ph` idx is
   present and no unexpected placeholder remains; every expected text/table
   cell/caption appears verbatim; notes equal the planned notes; page-number
   field exists and equals the page index; image count/rect/crop/aspect match
   the plan (aspect error ≤ 2%, crop delta ≤ 0.01, pixel dimensions unchanged);
   every shape/table bottom is inside the slide; no template sample text
   leaked; title rect per layout is consistent; per-page title/text sizes and
   ladder steps are recorded.
10. **Render verification** — local `soffice`/`libreoffice` probe + PDF render;
    or `--render-dir` real previews. PDF page count (pypdf, regex fallback) or
    PNG count must equal the slide count. No renderer → `unverified` +
    warning; nothing fabricated. A preview is only listed in `artifacts` when
    it is a real file.
11. **Contract mapping & verification** — see below.

## Result and `output_contract` mapping

`result.json` is assembled before verification so the case contract can be
mapped. The contract reader accepts: JSON Schema (`required` list, optional
`properties`), a wrapper `{schema|result_schema|json_schema|output_schema: ...}`,
a name list, `{required|required_fields|required_outputs|mandatory_fields: [...]}`,
a field map `{name: {type/description/...}}`, or a JSON string. Prose contracts
are reported `unverified` (never treated as a pass).

Canonical result fields: `case_id`, `status`, `status_reason`, `summary`,
`slide_count`, `degraded`, `inputs`, `sources`, `template_audit`, `font_audit`,
`typography`, `constraints`, `constraint_checks`, `mapping`, `pages`, `slides`,
`evidence`, `page_audit`, `adaptation_plan`, `gaps`, `repairs`, `changes`,
`render`, `artifacts`, `outputs`, `report_path`, `page_audit_path`,
`template_audit_path`, `plan_path`, `pptx_path`, `preview_pdf`,
`preview_paths`, `uncertainty`, `limitations`, `contract`, `verification`,
`runtime`, `reproduce_command`, plus `inputs`/`sources` metadata.

Mapping: a required field that already exists is native (even if empty — the
verifier decides whether an empty value is acceptable). Missing names are
looked up in an explicit alias table (`page_evidence`→`evidence`, `deck`/
`presentation`/`pptx`→`pptx_path`, `pdf`→`preview_pdf`, `report`→`report_path`,
`page_audit`/`audit`→`page_audit`, `template`/`master_audit`→`template_audit`,
`fonts`→`font_audit`, `render`/`preview`→`render`, `artifacts.pptx`→ path, ...)
and then conservative substring hints. Anything unmapped is recorded in
`contract.unresolved` and left missing; nothing is fabricated. `gaps` carries
an explicit `none_recorded` info entry when there are no gaps so a required
list field is never empty by accident. Internal OOXML package paths
(`ppt/slideLayouts/...`) are renamed from `path` to `part` in `result.json`
before validation so a verifier that treats every `path` key as a local file
does not mistake package parts for missing files; `page_audit.json` keeps the
package paths under `path`.

`deck_tool.py` runs the copied `verify_contract.verify(case, result,
result_path)` after writing `result.json`, records it in
`result["verification"]` and `result["contract"]["verify_contract"]`, and
re-runs it after the final report/hash rewrite. Exit codes and unverified
semantics follow `verify_contract.py`.

## Status semantics

- `success` — deck built, saved-package audit `pass`, render `verified`, no
  error gaps, and `verify_contract` `pass`.
- `partial` — a real partial deliverable exists: plan-only (no python-pptx),
  render unverified (no renderer / previews not supplied), overflow/missing
  image/font/constraint gaps, audit issues, or contract unresolved/failed.
  `degraded` lists the reasons; `gaps` explains each.
- `blocked` — no readable target template or no structured content source
  (for example only a paper is present and no outline was authored). Template
  audit and/or material text extraction are still written when possible.
- Fatal unexpected errors exit 1 and print a traceback; no result is faked.

`render.status` is one of `verified`, `unverified`, `mismatch`, `failed`;
`mode` is `local_renderer`, `external_previews` or `none`. `verified` is true
only when the preview page count equals the slide count and files are real.

## Self-test coverage (`--self-test`, pure standard library)

101 checks: EMU/inch/rect union/inset/intersect/overlap; CJK vs narrow-Latin
wrap; fit at base; bounded ladder; floor binding; overflow at the last step
without going under floors; contain/crop bounds, aspect, equal x/y scale, crop
fractions, visible aspect; table column/row sums, fits and overflow; Markdown
outline front matter, title/subtitle, notes, evidence, columns/nesting,
missing image, table, closing role; JSON outline + missing evidence; theme XML
colour/font parsing; layout selection for title/bullets/two-column/figure/
figure-text/table+bullets/explicit request; page plan title/subtitle/bullets
placement; overflow report; gap-page notice + original in notes; no-content-
layout fallback textbox warning; missing image gap + notice (no fake figure);
unknown requested layout warning; evidence in notes; Chinese/English/range
constraints and precedence/violation; font audit missing/installed/unknown/
fallback; contract parsing (names/list/schema/prose), alias mapping incl.
`artifacts.pptx`, unresolved not fabricated, schema required mapping; path-key
sanitisation; real-file preservation.

The local end-to-end smoke tests (not shipped) used synthetic fixtures built
with python-pptx/Pillow: a 16:9 custom-theme template with sample slides and a
matching `.potx`; a 4:3 starting deck with title, bullets, two-column, figure
with caption, figure+text, a table, conclusion and Q&A; a Markdown/JSON
outline set; an overflow/missing-figure outline; and a missing-font template.
Real rendered PDFs came from the host office converter (`document_convert`),
not from this script's local renderer probe (no LibreOffice is installed in the
authoring sandbox). See `SUBMISSION.md` for the observed outcomes and limits.

## Limits / non-goals

- Not a paper reader/summariser: paper→slide claim selection is authored by the
  Agent as an explicit outline; the tool only extracts page-anchored text when
  needed.
- Image embedding is limited to what python-pptx 1.0.2/Pillow can embed
  reliably (PNG/JPEG/GIF/BMP/TIFF). SVG/WebP/EMF/WMF figures are reported as
  `unsupported_image_format` (convert to PNG/JPEG) and are never silently
  converted; a raster image that fails embedding is replaced by a visible
  notice for that image only (`image_embed_failed`) while the rest of the deck
  is still built and audited. Tables with merged cells keep every cell's text
  but not the merge geometry (`table_merges_flattened` warning).
- No chart/SmartArt/animation/equation migration; no PowerPoint COM rendering;
  no network; no font installation; no template creation/modification.
- Heuristic text fit is conservative, not a font-metrics engine; the real
  render is the final visual check. Render verification checks real file
  existence and page count, not pixel-level layout; inspect the preview.
- Automatic slide merge/split is deliberately not done; fixed slide counts are
  checked against the outline/source and flagged, never satisfied by dropping
  claims.
- Hidden fixed cases were not available during authoring; nothing here claims
  hidden-case results, benchmark comparisons or scores.

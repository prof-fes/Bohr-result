# paper-to-academic-deck

`deck_tool.py` is a deterministic, standard-library-first tool for turning a **real
paper plus a real presentation template** into an evidence-mapped, editable academic
deck. The calling agent reads the actual paper and authors a page-level
`plan.json`; the tool verifies every quote/caption against the extracted source
text, checks numbers/units/figure references/notes/claims, fills real template
placeholders with native editable PowerPoint objects (real images, notes, captions,
source lines), reads the `.pptx` back, invokes a real renderer when one exists, and
finalizes `result.json` against the case's real `output_contract`.

It is a skill (not a precomputed answer): it ships **no** paper, deck, figure,
preview, PDF, score or hidden-case content. Reusable resources are the scripts and
the plan schema; the actual deliverables are produced at run time from `/input`.

## Files

| File | Purpose |
|---|---|
| `SKILL.md` | Agent instructions: runtime contract, procedure, plan schema, checks, failure handling, final `verify_contract`. |
| `scripts/deck_tool.py` | The domain tool: `inspect`, `figures`, `plan`, `build`, `audit`, `render`, `finalize`, `--self-test`. |
| `scripts/verify_contract.py` | Shared structural contract verifier, copied unchanged from the task harness. |
| `examples/minimal_example.md` | Synthetic end-to-end example (explicitly not a real paper/case/result). |
| `SUBMISSION.md` | 好任务 / 好作品 / 好效果 (only actually verified evidence). |
| `GITHUB_URL.txt` | Public location of this work. |

This submission contains text files only: no `.pptx`, `.pdf`, `.png` or other binary
outputs are shipped. Generated decks/previews belong under `/app/output` at run time.

## Requirements

- Python **3.8+** standard library for `inspect`/`plan`/`audit`/`finalize` core
  planning, source checking and OOXML read-back. No network access is required.
- Optional, only when actually present in the runtime (all are detected and reported):
  - `python-pptx` (tested with **1.0.2**) — required by `build`, and for template
    layout inspection in `inspect`. Without it, `build` exits 3 `blocked` and **no
    `.pptx` is written**; plan/outline/evidence/notes remain valid structured outputs.
  - `pypdf` (tested with **6.21.4**) — PDF page-text extraction and embedded-image
    listing/extraction. Fallback for text: `pdftotext -layout`. Without either, a
    scanned/unextractable PDF is reported honestly (quotes/numbers unverified).
  - `Pillow` (tested with **12.3.0**) — cropping a rendered page region in `figures --crop`.
  - A real renderer for previews: LibreOffice/`soffice` (also common install paths or
    `DECK_SOFFICE`), `unoconv`, or a caller command (`--renderer-cmd` /
    `DECK_RENDER_CMD` with `{pptx} {outdir} {pdf} {work} {dpi}`). PDF→PNG
    rasterization uses `pdftoppm`, `mutool`, `gs` or PyMuPDF when present; otherwise
    a real `previews/deck.pdf` is kept (`pdf_only`). Without any renderer, `render`
    exits 3 `unavailable`; nothing is faked.

There is no install step beyond copying this directory to `/skills/weekly-skill`
(the evaluator does this). Run commands with `python -B` to avoid `__pycache__`.

## Runtime paths

- Skill: `/skills/weekly-skill` → `/skills/weekly-skill/scripts/deck_tool.py`,
  `/skills/weekly-skill/scripts/verify_contract.py`.
- Inputs: `/input/case.json`, `/input/task.md`, `/input/paper.pdf` (actual names are
  discovered; `inspect` supports `--paper`/`--template` overrides), optional
  `environment/resources.yaml`.
- Work: `/app/work`; deliverables: `/app/output` (`result.json`, `outline.md`,
  `evidence_map.json`, `speaker_notes.md`, `deck.pptx` when built, `previews/`).
- Defaults equal these paths, so inside the skill the flags can be omitted; they are
  shown explicitly in `SKILL.md` and are all listed in `--help` (the top-level
  epilog is the single flag reference; argparse subcommand help matches it).

## Quick start (runtime)

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py inspect --input /input --work /app/work
# read work/source_text.txt + work/template_report.json + /input/task.md, get real figures
python -B /skills/weekly-skill/scripts/deck_tool.py figures --paper /input/paper.pdf --out /app/work/figures --extract-embedded
# author /app/work/plan.json from the actual paper (schema in SKILL.md)
python -B /skills/weekly-skill/scripts/deck_tool.py plan --plan /app/work/plan.json --work /app/work --out /app/output
python -B /skills/weekly-skill/scripts/deck_tool.py build --plan /app/work/plan.json --work /app/work --out /app/output
python -B /skills/weekly-skill/scripts/deck_tool.py render --pptx /app/output/deck.pptx --out /app/output/previews --work /app/work
python -B /skills/weekly-skill/scripts/deck_tool.py audit --plan /app/work/plan.json --work /app/work --out /app/output
python -B /skills/weekly-skill/scripts/deck_tool.py finalize --case /input/case.json --plan /app/work/plan.json --work /app/work --out /app/output
python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json
```

If `render` returns `unavailable` and the harness has its own office/PDF renderer,
render `deck.pptx` with it, put the real PDF/PNG under `/app/output/previews/`, and
rerun `finalize`; the result records preview status `present_external` with that
origin.

## CLI reference

All long options are implemented in `scripts/deck_tool.py` and printed by `--help`
(top-level epilog). `--self-test` and `--version` are global.

| Command | Flags (defaults) | What it does |
|---|---|---|
| `inspect` | `--input /input`, `--work /app/work`, `--paper FILE`, `--template FILE`, `--json` | Discovers real inputs, hashes files, extracts source text per PDF page (pypdf → pdftotext), inspects template layouts/placeholders/existing slides, surfaces task-constraint candidates and tool/renderer availability. Writes `work/inspect_report.json`, `work/source_text.{json,txt}`, `work/template_report.json`. |
| `figures` | `--paper FILE` (required), `--out /app/work/figures`, `--list`, `--extract-embedded`, `--page N`, `--crop x0,y0,x1,y1`, `--name NAME`, `--dpi 150`, `--min-bytes 4096` | Exactly one mode: list embedded images; save real embedded images; or render a real PDF page/crop. Writes real PNG/JPEG + `figures_manifest.json` (or `figure_inventory.json`). Reports missing dependencies honestly (rc 3); never generates images. |
| `plan` | `--plan /app/work/plan.json`, `--work /app/work`, `--out /app/output`, `--strict` | Validates/normalises the plan, verifies quotes/captions/numbers/units/notes/images against source text, writes `outline.md`, `evidence_map.json`, `speaker_notes.md`, `work/plan_report.json`, `work/plan_normalized.json`. rc 2 on errors. |
| `build` | `--plan /app/work/plan.json`, `--work /app/work`, `--out /app/output`, `--template FILE` | Builds editable `out/deck.pptx` from the actual template/base with python-pptx (native placeholders/text boxes, real images, notes, captions, source lines), preserves masters/layouts, handles `template`/`starting_deck` modes, checks geometry, reads back. rc 3 `blocked` if python-pptx/template missing; rc 2 errors. Clears stale deck/previews first (new build invalidates old previews). |
| `audit` | `--plan /app/work/plan.json`, `--work /app/work`, `--out /app/output`, `--pptx FILE`, `--strict` | Re-runs plan checks and audits the real `.pptx` with stdlib OOXML read-back: slide count, titles/bullets/notes/source lines present and editable, image/media hashes, placeholder preservation, template design-part preservation, build-report freshness, overflow/overlap, preview completeness. Writes `work/audit_report.json`; rc 0 only with zero errors. |
| `render` | `--pptx /app/output/deck.pptx`, `--out /app/output/previews`, `--work /app/work`, `--dpi 110`, `--timeout 180`, `--renderer auto\|soffice\|libreoffice\|unoconv\|custom`, `--renderer-cmd CMD` | Detects and invokes a real renderer, converts to PDF and rasterizes PNGs when possible; records renderer/version/command/log/duration/hashes in `work/render_report.json` (+ `work/render.log`). rc 0 real previews (`rendered`/`pdf_only`/`rendered_png_only`); rc 3 `unavailable`/`failed` with no fake output. |
| `finalize` | `--case /input/case.json`, `--plan /app/work/plan.json`, `--work /app/work`, `--out /app/output`, `--contract-map FILE`, `--case-id ID` (fallback only), `--strict` | Audits current state, hashes real deliverables, builds `result.json` (status/summary/main result/slides/evidence map/artifacts/sources/rendering/audit/build/uncertainty/limitations/changes/runtime/contract mapping), maps the real `output_contract` (auto + `contract_map.json`), runs `verify_contract` on the written file. rc 0 success; 2 contract fail/failed; 3 honest partial/blocked/unverified. |
| global | `--self-test`, `--help`, `--version` | Synthetic fixture self-test (stdlib; optional real PPTX smoke only when python-pptx exists). |

Exit codes: `0` success/pass; `2` validation/audit/contract failure or failed
build/status; `3` honest partial, blocked, renderer unavailable/failed, or contract
unverified under `--strict`. Never treat a non-zero exit as a reason to invent output.

## Plan in one glance

See `SKILL.md` for the full schema and rules. Top-level keys: `schema_version`,
`case_id`, `source` (paper/title/authors/venue/year/sha256), `brief` (audience,
duration_min, slide_limit, optional slide_min/slide_exact, template, template_mode,
language, require_preview, presenter), `mainline` (problem, gap, approach,
key_result, limitation), `design`, `slides`, `uncertainty`, `limitations`.

Each slide: `id`, `role`, `title`, `claim`, `bullets`, `notes`, optional `subtitle`,
`footer`, `layout`, `placeholders`, `images`, `source_line`, `exempt_numbers`,
`exempt_units`, and `evidence`. Each evidence: `id`, `kind`, `source`, `locator`,
`page` (1-based PDF page index), `quote` (verbatim), optional `caption` (verbatim,
required for images), `figure`/`table`/`equation`, `numbers`/`units` (visually read
values, flagged for confirmation), `image`, `image_provenance` (`file`, `page`,
`extraction` ∈ `embedded_image|page_render_full|page_render_crop|provided_material|user_supplied`).
Images may alternatively be listed in `slide.images` with `path`, `caption`,
`evidence_id`/`provenance` and optional box geometry in inches.

## Audit coverage

- Slide count against `brief` (hard) and task-text candidates (warning / strict).
- Mainline presence, role coverage (cover/result/conclusion/limitation), one claim
  per content slide, density and title/claim lengths.
- Evidence required per content page; locator specificity; verbatim quote and
  caption verification against the extracted text layer with PDF page / adjacent
  page / cross-page checks; actual-pages hints on mismatch.
- Figure/table/equation reference cross-check (`Fig. N`, `Table N`, `Eq. (N)`,
  Chinese `图/表/公式`) against evidence labels and image captions; caption label and
  verbatim consistency; caption shortened only with an ellipsis.
- Real image existence/format/size/provenance/page/label/SHA-256; linked evidence;
  image captions preserved; no generated-image path.
- Every numeric token on title/claim/bullets vs supporting quote/caption, declared
  visual readings, cited page, full source; percent sign mismatches; unsupported or
  other-page numbers are errors. Units checked against quote/caption/page/source or
  declared visual units; equivalent forms (`°C`/`℃`, `µ`/`μ`, `%`/`percent`)
  normalised.
- Schematic/method/background evidence cannot be the only evidence for a result
  page; schematic wording in captions is flagged for review.
- Speaker notes required, non-placeholder, not a copy of title+bullets, usable
  length; note numbers lightly checked.
- `.pptx` read-back: slide count, editable text runs, title/bullet/notes/source-line
  presence, notes match, image relationships and media hashes, master/layout/theme
  preservation against the template, placeholder counts preserved, build-report
  freshness, text-overflow risk and image/text overlap from the build geometry.

## Verification actually performed locally (synthetic fixtures only)

No hidden case, whiteboard or benchmark score was available or is claimed. The
following checks were really run on this build (details in `qa/08.md`; smoke files
live outside the submission under `work/task-08/`):

- System Python 3.13.5 (no python-pptx): `scripts/deck_tool.py --self-test` → rc 0;
  stdlib planning/source/audit + 11 tamper cases pass; optional python-pptx smoke
  explicitly `SKIPPED`.
- Bundled runtime Python 3.12.14 + python-pptx 1.0.2 + pypdf 6.21.4 + Pillow 12.3.0:
  `--self-test` → rc 0; real 4-slide synthetic `.pptx` built/read back, notes and
  media present, audit rc 0, `finalize` contract pass with a custom `contract_map`
  (fields resolved, `verify_contract` pass).
- Synthetic end-to-end fixture (generated 2-page PDF with embedded JPEG + 16:9
  template + 5-slide plan): 5/5 quotes page-verified, 1/1 caption verified, 8 numbers
  and 2 units supported, 1 real embedded image extracted and placed uncropped,
  build 5 slides / 5 notes, audit 0 errors / 1 warning, real LibreOffice-rendered
  5-page PDF + 5 PNG previews produced via the host office renderer, `finalize`
  `success` with `preview: present_external`, `verify_contract` pass. `render` itself
  reported `unavailable` (rc 3) on this Windows host because no LibreOffice/soffice
  or unoconv binary is on PATH; no preview was faked.
- 4-slide starting-deck adaptation to a 5-slide plan: reused slides had stale
  placeholder text cleared and refilled, decoration shape preserved, new slide
  appended, audit pass (with `existing_picture_kept` warning when an existing picture
  placeholder was intentionally kept because the plan supplied none).

These are smoke/self-tests on generated fixtures, not scientific results and not a
comparison against a base agent or a score.

## Limits and maintenance

- Planning is agent-authored: the tool does not summarise papers or invent slide
  prose; it verifies and builds what the agent extracted from the actual source.
- Verification is text-layer based; figure-internal values can only be declared
  visually (`evidence.numbers`) and are flagged for human confirmation. Scanned PDFs
  need OCR/harness tools; with no text layer, quotes/numbers are reported unverified.
- Text overflow/overlap checks are geometry/length estimates, not font metrics;
  inspect real previews when an image reader/renderer is available.
- Image authenticity is provenance + SHA-256 of real files, not semantic image
  understanding; always verify the extracted image and its label visually.
- Supports `.pptx` templates only (`.ppt` legacy needs conversion first); no chart
  data editing or scientific re-analysis; no peer review or benchmark scoring.
- When changing flags: update argparse, the top-level `EPILOG`, `SKILL.md` and this
  README together; run both `--help`s and both `--self-test`s; keep the submission
  text-only and free of `__pycache__`. Version: `deck_tool 1.0.0` / schema `1.0`.

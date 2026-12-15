---
name: academic-deck-editing
description: Make evidence-mapped local edits to an existing academic PPTX through an explicit JSON plan, with precondition checks, preservation proof for untouched masters/layouts/slides, per-shape diffs, before/after snapshots, reversible versions, real preview probing and honest degradation.
---

# Academic deck editing: local, evidence-mapped, reversible

Use this skill when a case asks you to revise an **existing** editable presentation
(usually a master/layout-based template plus a starting deck) on the basis of the
provided paper/data: replace a specific text or table cell, replace a figure with a
real supplied bitmap, update or add speaker notes, compare versions and roll back a
bad revision. The unit of work is an explicit JSON **edit plan**; each edit names a
slide and a shape, states what it expects to find (preconditions), says why, and
cites the source material. Every run produces a new immutable version, a per-shape
diff, before/after snapshots, an evidence map and a version ledger. The starting
deck is never edited in place.

This is deliberately *not* a general slide designer. It does not rewrite the
narrative from scratch, redraw charts, reflow tables, replace masters/layouts or
convert a paper into a deck without a plan. For a from-scratch case, use the
optional outline path (`--mode generate`) only when you can state an explicit
outline; otherwise say that a starting deck is required and report the limit.

## Runtime contract and resources

- Installed skill directory: `/skills/weekly-skill`. Scripts:
  `/skills/weekly-skill/scripts/deck_tool.py` (domain tool, single file, standard
  library at import time) and `/skills/weekly-skill/scripts/verify_contract.py`
  (copied from the shared verifier).
- Inputs: `/input/case.json`, `/input/task.md` and the materials under `/input`
  (starting deck, template, figures, PDFs, data). **Read the actual files**; never
  assume content or figures from labels. `case.json` may name inputs in its own
  fields; `--mode inspect` lists every file with size/SHA-256 and every `.pptx`/`.potx`
  candidate with its slides and shapes.
- Work directory: `/app/work`. Final deliverables and `/app/output/result.json`:
  `/app/output`.
- Budget: **64 model requests, 900 seconds, 16384 tokens per response** including
  reasoning. Save an honest partial result early; do not burn the budget on retries.
- Dependencies: Python 3.10+ and, for actual deck reads/writes, **python-pptx 1.0.2**
  (validated here with Pillow 12, pypdf 6, lxml present as optional helpers).
  `python-pptx`, Pillow and pypdf are imported lazily and only where needed; the
  self-test uses the standard library only. Rendering is done by a **real** external
  renderer if one exists (LibreOffice plus a PDF-to-PNG tool); none is bundled.
- Never invent missing scientific values, missing figures or a missing renderer.
  Read `output_contract` and `case_id` from `/input/case.json`; keep all original
  fields in `/app/output/result.json` and never fabricate a pass.

## Procedure

### 1. Inspect inputs (read-only)

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py --mode inspect --case /input/case.json --task /input/task.md --input /input --work /app/work --out /app/output
```

This writes `/app/work/inspect.json` and prints a summary. Read it and the actual
`task.md`/paper. It reports: files with hashes, deck/template candidates with slide
numbers, shape names/paths/ids, text, table cells, image SHA-256/pixel size/crop,
speaker notes, fonts, the parsed `output_contract` (mode + required fields),
whether `python-pptx` is importable, installed fonts and the renderer probe.
`inspect` is read-only and works without `python-pptx`, but then it only lists slide
text from the ZIP/XML (`reader` says LIMITED) — you cannot author a reliable shape
plan from that fallback.

### 2. Decide the minimal set of local edits

For each requested change, choose the narrowest operation:

| Request | Operation | Target |
|---|---|---|
| Fix/compress/expand a text block or bullet list | `replace_text` | text shape name/index/path |
| Correct one table cell | `replace_text` + `cell` | table shape + 1-based `{row, col}` (header row counts) |
| Swap a placeholder/old figure for a real supplied image | `replace_image` | picture shape name/index/path |
| Add/update speaker notes | `set_notes` | slide only |

Do not edit a slide title just because it is convenient; target the shape whose text
actually carries the claim. Do not "fix" numbers that are not supported by the source.
When a requested change cannot be expressed as a local edit (needs a new chart,
more slides, a different layout), report that instead of forcing the tool to guess.
For a new slide, either the starting deck already contains the slide/slot to fill
(edit it) or the case explicitly asks for outline-based generation (`--mode generate`).

### 3. Write `/app/work/edit_plan.json`

The plan is strict JSON. Unknown keys, duplicate edit ids/targets, missing
preconditions and non-1-based indexes are rejected before any deck is touched.

```json
{
  "plan_version": 1,
  "case_id": "<same case_id as /input/case.json>",
  "evidence_policy": "warn",
  "base": {"path": "starting_deck.pptx", "sha256": "<64-hex sha256 from inspect>"},
  "version": {"label": "v2", "parent": "v1", "reason": "one-line reason for this transaction"},
  "edits": [
    {
      "id": "E1",
      "op": "replace_text",
      "slide": 3,
      "shape": "Results body",
      "expect": {"slide_title_contains": "Results", "text_contains": ["90.0%", "n = 20"]},
      "text": "Accuracy reached 92.4% (n = 30).",
      "reason": "Replace the stale round number with the value reported on p. 5",
      "evidence": {"source": "paper.pdf", "locator": "Results, p. 5", "quote": "accuracy of 92.4% (n = 30)"}
    },
    {
      "id": "E2", "op": "replace_text", "slide": 3,
      "shape": "Table 1", "cell": {"row": 2, "col": 3},
      "expect": {"text_equals": "90.0%"},
      "text": "92.4%", "reason": "Correct the baseline cell in Table 1",
      "evidence": {"source": "paper.pdf", "locator": "Table 1, row 2", "quote": "92.4"}
    },
    {
      "id": "E3", "op": "replace_image", "slide": 4, "shape": "Figure 2",
      "expect": {"slide_title_contains": "Ablation", "image_sha256": "<sha256 of current picture from inspect>"},
      "image": "figures/fig2_panel_b.png", "fit": "cover",
      "reason": "Replace the placeholder with the supplied panel B bitmap (no redraw, no data extraction from a bitmap)",
      "evidence": {"source": "figures/fig2_panel_b.png", "locator": "Fig. 2B"}
    },
    {
      "id": "E4", "op": "set_notes", "slide": 4,
      "expect": {"notes_absent": true},
      "notes": "Walk through panel B: the drop is concentrated in the low-data regime.",
      "reason": "Add speaker notes where the slide had none",
      "evidence": {"source": "paper.pdf", "locator": "Fig. 2 caption", "quote": "low-data regime"}
    }
  ]
}
```

Field rules (all enforced by `validate_plan`):

- **Identity**: `plan_version` must be `1`. `case_id`, if both the plan and
  `/input/case.json` provide it, must match. `base.sha256` is required and must equal
  the bytes of the resolved starting deck (use `decks[].sha256` from `inspect`).
  Resolve `base.path` relative to `--input`, then the case directory, cwd, `--work`,
  or use an absolute path. `--input` must contain exactly one `.pptx` if
  `base.path` is omitted.
- **`version`**: `label` (`[A-Za-z0-9._-]{1,41}`) is optional; `parent` must be the
  current head (usually `v1` on a fresh output; omit it on the first run). History
  is linear; use rollback, not a stale parent, to revisit an older version.
- **`edits`** (1..100, non-empty): each needs a unique `id`, an allowed `op`, a
  1-based `slide`, a non-empty `reason`, and an `expect` object.
  - `replace_text`: `shape` + `text` (string; `\n` = paragraphs, empty string allowed
    to clear). Optional `cell: {row, col}` (1-based; header row counts). Target must
    be a text frame or table cell. The first run of each existing paragraph keeps
    its character formatting; extra paragraphs clone the last paragraph's
    formatting; extra runs/breaks/fields are dropped. New text stays fully editable.
  - `replace_image`: `shape` + `image` (path resolved like `base.path`; the file
    must be a real image: PNG/JPEG/GIF or Pillow-readable) + optional `fit`:
    `cover` (default) keeps the old picture frame exactly and centre-crops the new
    image to the frame aspect (never distorted); `contain` keeps the frame centre,
    shrinks the frame to fit the whole image at its aspect ratio and clears crop;
    `stretch` keeps the frame and clears crop, and emits an `aspect_distortion`
    warning if the aspect differs. Old crop offsets are not preserved; the strategy
    (fill-and-crop vs show-whole vs explicit stretch) is chosen explicitly.
  - `set_notes`: `notes` (string, `\n` paragraphs). Creates a notes slide if absent.
- **`expect`** (non-empty; evaluated against the actual deck before any change):
  - text ops: at least one of `text_contains` (string/list; all must match after
    whitespace normalisation), `text_equals` (exact, LF-normalised), `text_sha256`
    (hash of the current paragraph-joined text); optional `slide_title_contains`.
  - image op: `image_sha256` is **required** (pins the old bitmap); optional
    `image_width_px`, `image_height_px`, `slide_title_contains`.
  - notes op: at least one of `notes_absent` (bool; true when no notes text),
    `notes_contains`, `notes_sha256`; optional `slide_title_contains`.
  - `slide` is checked against `slide_title_contains` using the title placeholder
    (or a shape named like a title). All checks are recorded with expected/actual.
- **`shape` selector**: exact shape name (string), 1-based top-level index (int), or
  `{"name": "...", "index": 2}` / `{"path": "Group 1 / Text 2"}` / `{"id": 5}`.
  Shapes inside groups are addressed by their own name/path; a name matching
  several leaves is rejected as `ambiguous_target` with the candidate list.
- **`evidence`** (optional object, strongly expected): `source` (file under
  `/input`, URL, or short citation), `locator` (page/figure/table/section), optional
  `quote` (verbatim text). Unknown keys are rejected. Each edit's evidence is copied
  into receipts and the cumulative per-slide evidence map. With the default
  `evidence_policy: "warn"` (or `--evidence warn`):
  - missing evidence / missing source or locator → `evidence_missing` /
    `evidence_incomplete` warning;
  - a `source` that is a file in `/input` is resolved and its text extracted
    (plain text/Markdown/JSON/CSV/TeX/HTML/XML/YAML via stdlib, PDF via pypdf,
    DOCX/PPTX/XLSX via stdlib XML); a `quote` is matched verbatim after whitespace
    normalisation (`match` / `mismatch` / `unverified` if no extractor or no file);
  - numeric tokens in the new text/notes are searched in `quote + locator + source
    text`; tokens not found are listed (`number_not_in_evidence`);
  - `strict` turns those warnings into preflight **errors** (nothing is written);
    `off` only records the evidence mapping without checking. Default `warn`.
    A quote mismatch is a warning, not proof of error: extraction from two-column
    PDFs can differ, so inspect the evidence check before overriding.

### 4. Apply the transaction

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py --mode apply --case /input/case.json --task /input/task.md --input /input --work /app/work --out /app/output --plan /app/work/edit_plan.json --render auto
```

`apply` runs in this order and **writes no version until all checks pass**:

1. plan schema → base file + SHA-256 pin → ledger/parent/label checks;
2. evidence checks (also preserved when `python-pptx` is missing);
3. load the real deck, snapshot every slide/shape/note/part, resolve each target and
   evaluate every `expect` (all edits are preflighted, not just the first failing one);
4. apply edits **in memory**; re-serialise; **re-open the bytes** and resolve each
   target again; assert text/image/notes/geometry readback;
5. build an after-snapshot, per-shape diff and diff-scope check (only planned
   targets may differ);
6. **package-preservation check** on every ZIP part: allowed modifications are the
   target slide XML, its `.rels`, target notes XML/rels, a newly created notes slide
   (plus notes master/theme/presentation-rels additions when the deck had no notes
   master at all), new media, old media only if unreferenced, and
   `[Content_Types].xml` when parts were added/removed. Masters, layouts, theme,
   other slides, other notes, shared media and document properties must be
   semantically unchanged (XML compared after C14N; binary by raw SHA-256);
7. write the new version, snapshots, diff, receipts, plan copy, evidence map, ledger
   entry, then probe/render previews, then write `result.json` and `contract_report.json`.

Exit codes: `0` = success / completed_with_warnings / partial (read `status`);
`2` = validation, precondition, evidence-strict, readback, preservation or scope
failure (no new version; previous good `result.json` is preserved and the failure is
written under `/app/output/runs/<run_id>/`); `3` = blocked (e.g. no plan, no
`python-pptx`, unreadable starting deck; nothing fabricated).

### 5. Review what was produced

Read `/app/output/result.json` and the version directory
`/app/output/versions/<label>/`:

- `status`: `success`, `completed_with_warnings`, `partial` (e.g. no renderer →
  no preview), `failed`, `blocked`; `ok` is true only for the first two. `errors`,
  `warnings`, `uncertainty` and `limitations` are explicit.
- `diff.summary` + `shape_diff.json`: per slide and per shape (`unchanged` /
  `modified` / `added` / `removed`) with before/after for each changed field. Notes
  are diffed per slide. `changed_targets` lists exactly what moved.
- `versions/<label>/before_snapshot.json` / `after_snapshot.json`: full shape,
  geometry, fonts, table, image (SHA, pixels, crop), notes, theme and package-part
  fingerprints; `snapshot_sha256` pins each.
- `versions/<label>/edit_receipts.json`: per edit, resolved target, precondition
  checks with actual values, before/planned/readback, changes, heuristic
  `text_fit` estimate (lines, capacity, width/height ratio, risk `low|medium|high|
  unknown` — a character-width heuristic, **not** a pixel measurement), `bounds`
  (inside-slide check in EMU; group children are skipped with a note), image math
  (frame/aspect/crop), evidence check, warnings.
- `versions/<label>/render/report.json` and `render/preview.pdf` / `slide-NN.png`:
  **only real renderer outputs**. `status` is `rendered` (PDF+PNG), `pdf_only`,
  `unavailable` (no renderer found; no preview claimed), `failed` or `skipped`.
  The probe checks `LIBREOFFICE_PATH`/`SOFFICE_PATH`, `soffice`/`libreoffice` on
  PATH and common install paths, then `pdftoppm`, `pdftocairo`, `mutool`,
  PyMuPDF, Ghostscript, ImageMagick for rasterisation. A preview that was not
  produced is never faked; the result becomes `partial` with an explicit uncertainty.
- `version_ledger.json`: immutable history of labels/kinds/parents/SHAs/reasons;
  `head` is the deliverable version. `evidence_map.json` is the cumulative
  per-slide evidence map (each edit: target, old/new excerpt, evidence, check).
  `font_report` lists fonts used/resolved (theme `+mj-lt` etc.) and families absent
  from local font discovery (`windows-font-registry` or `fc-list`), if available.

If the result is wrong, fix the plan and apply again on the new head, or roll back:

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py --mode rollback --case /input/case.json --input /input --work /app/work --out /app/output --rollback-to v1 --label v3 --reason "revert to the verified baseline" --render auto
```

Rollback copies the target version's bytes (byte-identical, SHA-verified) into a
**new** version whose `parent` is the current head; it never rewrites history.
With `python-pptx` it captures before/after snapshots and a diff that shows the
changes being undone; it restores the target's evidence map (or records a rollback
entry when the target is the baseline). `--mode status --out /app/output` prints
the ledger and re-verifies every version's deck hash.

### 6. Map the result to the actual `output_contract`

`apply` (and `generate`/`rollback`) writes a canonical result and maps the
**actual** required fields from `case.output_contract` (list of names, `required`/
`required_outputs`, field-map, JSON Schema or a schema wrapper — interpreted like
`verify_contract.py`). Common names are resolved via aliases (e.g. `output_pptx`,
`deck_path`, `deck` → the edited deck path; `slide_evidence`/`page_evidence`/
`evidence_map` → the per-slide map; `version_history`/`version_log` → the ledger;
`shape_diff`/`diff` → diff summary; `render_report`/`render` → render report;
`change_record`/`changes` → change log; `slide_plan`/`slides` → slide summaries).
`contract.missing` lists required fields that could not be resolved honestly —
unmapped fields are **never** filled with invented values; the run becomes
`partial` until they are mapped.

If `contract.status` is `gaps`/`unverified` after apply, write
`/app/work/contract_map.json` (or `/app/output/contract_map.json`) and re-map the
head version without re-editing the deck:

```json
{
  "custom_required_field": "evidence_map.slides",
  "another_field": {"literal": ["value taken from the real run"]}
}
```

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py --mode finalize --case /input/case.json --out /app/output --contract-map /app/work/contract_map.json
```

A JSON value is a dotted path into the canonical result; `{"literal": ...}` is used
verbatim. Then run the shared structural verifier as the **final** check:

```sh
python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json
```

Exit `0` = machine pass; `2` = concrete missing/mismatched fields or missing
referenced files (fix the mapping/data and re-run finalize/verify); `3` = the
contract is prose-only or uninterpretable — record that coverage is unverified, do
not claim a pass. `verify_contract` only checks structure/identity/referenced
files; it never certifies scientific correctness or slide quality — you must still
read the evidence, diff and (if produced) previews.

### 7. Optional outline-based generation

Only when the task asks for a new deck from an explicit outline (or the case has no
starting deck and the outline is the stated input), write `/app/work/outline.json`:

```json
{
  "plan_version": 1,
  "case_id": "<case_id>",
  "deck_title": "Short title (also used for the file name)",
  "template": "template.pptx",
  "version": {"label": "v1", "reason": "generated from the explicit outline"},
  "slides": [
    {"title": "Title", "subtitle": "Subtitle", "notes": "Opening note", "evidence": {"source": "paper.pdf", "locator": "Title/Abstract", "quote": "..."}},
    {"title": "Results", "bullets": ["point 1 92.4%", {"text": "sub-point", "level": 1}], "notes": "...", "images": [{"path": "figures/fig1.png", "alt_text": "Figure 1"}], "evidence": {"source": "paper.pdf", "locator": "Results", "quote": "..."}}
  ]
}
```

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py --mode generate --case /input/case.json --task /input/task.md --input /input --work /app/work --out /app/output --outline /app/work/outline.json --render auto
```

`--out` must be clean. With a template, existing template slides are treated as
skeleton samples and cleared in the in-memory copy; the template's masters,
layouts and themes must remain semantically unchanged (checked). Each outline slide
picks a layout by name or 1-based index (default: "Title Slide" then "Title and
Content"-like, else index); fills title/subtitle/body placeholders (adds a textbox
with a warning if the layout lacks one); writes notes; places images by explicit
inch geometry or a centred fit; and appends everything to `slide_evidence_map`
from `outline.slides[].evidence`. **Limitations**: this is a slot-filling path,
not slide art direction; empty placeholders are removed; unsupported custom shapes
are not synthesised. Prefer editing an existing deck whenever one is supplied.

## Failure handling and degradation

| Situation | Behaviour |
|---|---|
| `case.json` absent/unreadable | Inspect still reports files; apply can use plan.case_id; contract coverage is `unverified` (explicit warning, never a claimed pass). |
| No `python-pptx` in the interpreter | `inspect` uses a LIMITED zip/XML fallback; `apply`/`generate` write a `blocked` result + plan/evidence audit under `runs/`, exit 3 and **never** create a `.pptx`. Run the tool with the runtime Python that has `python-pptx` 1.0.2. |
| Starting deck/plan missing or hash mismatch | `blocked`/`failed` result; no version; no ledger change. |
| Precondition/target/evidence-strict failure | `failed`; all edit errors listed in `runs/<id>/result.json`; previous good `result.json` and head preserved. |
| `python-pptx` serialisation or readback mismatch | `failed`; nothing written. |
| Preservation/scope violation | `failed`; nothing written; unexpected parts listed. |
| No renderer (LibreOffice etc.) | Deck + diff + ledger are still produced; `render.status = unavailable`, no preview files, result `partial`, explicit uncertainty. |
| Renderer present, conversion fails | `render.status = failed` with command/rc/stderr tail; result `partial`; no fake preview. |
| PDF produced but no rasterizer | `render.status = pdf_only`; PDF kept, no PNG claimed; warning. |
| Missing fonts | `font_report.after.missing` + warning + uncertainty; text is not silently re-fonted. |
| `--render off` | No probe/render; warning + `completed_with_warnings` when everything else is clean. |
| Output already has `versions/`/`result.json` without a ledger | `out_not_clean`; use a clean `--out`. |
| Ledger corrupt/tampered/missing files | `load_ledger`/`status` report it; no edit or rollback is applied on broken integrity. |

## Limits (state these honestly in your own result if relevant)

- It edits existing editable objects; it does not redesign the master/layout, add
  new arbitrary shapes/charts, redraw figures from data, extract numbers from bitmap
  figures, or reflow tables. New figures must be real supplied images (or explicitly
  redrawn outside this skill with provenance); never synthesise a curve/placeholder.
- `text_fit` is a character-width heuristic and cannot replace visual inspection;
  `bounds` is an EMU frame check, not a glyph-overflow guarantee. Without a renderer,
  overflow/clipping/font substitution are **unverified**.
- Evidence quote/number matching is a whitespace-normalised substring heuristic
  against extracted text; a match does not prove scientific correctness, and PDF
  extraction can miss text (hence `warn` default, `unverified` status recorded).
- Font availability uses installed font names; glyph substitution is only visible
  in a real render.
- The generation path fills placeholders/textboxes; it is not a layout designer and
  does not guarantee visual quality beyond the template's layouts.
- Version rollback restores bytes; it does not undo files outside `/app/output`
  (the original `/input` is never modified).

## Self-tests (no files written, no network)

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py --self-test
python -B /skills/weekly-skill/scripts/verify_contract.py --self-test
```

`--self-test` is pure standard library: plan/outline validation, precondition
matching, image-placement math, text-fit heuristic, evidence/number logic, snapshot
diff, package-part preservation (allowed vs protected changes), scope check, and
contract mapping (names/list/field-map/JSON Schema/nullable/unknown-field gaps).
It does **not** import `python-pptx` and does not touch the real deck.
`--smoke` is the optional **real** end-to-end run with `python-pptx` on a synthetic
deck under `--work/smoke` only (never in the submission or `/app/output`):

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py --smoke --work /app/work
```

It requires an interpreter with `python-pptx`; without it, it prints `SKIPPED` and
exits 2 rather than pretending to pass. The synthetic smoke is evidence for the
tool mechanics, **not** a formal case result or a benchmark score.

## Quick checklist before finishing a case

1. Actual `/input/case.json`, `task.md`, deck, sources and figures were read; the
   plan's base SHA-256 matches the actual starting deck.
2. `result.json` has the real `case_id`; `status` is honest; `contract.missing` is
   empty (or the gap/unverified reason is recorded); `verify_contract.py` was run
   and its exit code reported (do not call exit 3 a pass).
3. `shape_diff.json` shows only the planned targets changed; unrelated masters,
   layouts, theme, other slides and shared media are semantically unchanged
   (`preservation.status = pass`).
4. Every changed slide/claim has a real evidence entry (`quote_status` honest);
   `number_not_in_evidence` warnings were resolved or explained.
5. Notes were updated/added where the task needs a talk track; `evidence_map.json`
   covers the edited pages; untouched pages are listed under `unchanged_slides`.
6. Preview status is reported as it is: `rendered`/`pdf_only` with real files, or
   `unavailable`/`failed`/`skipped` with no fabricated preview; overflow, font and
   crop checks that depend on rendering are listed in `uncertainty`/`limitations`.
7. The version ledger identifies the head/deliverable; if a version was reverted,
   the rollback is a new version and the restored bytes match the target's SHA.
8. No credentials/tokens in result files; do not submit binary runtime artifacts
   into the skill package; no claim of benchmark scores or platform comparisons
   that were not actually run.

---
name: scientific-data-visualization
description: Turn real case tables (CSV/TSV/JSON/JSONL/SQLite) into publication-style scientific figures with self-contained captions, explicit encodings, units, error-bar/statistics definitions, element-level data tables, accessibility and layout checks, replay code and a contract-checked result.json. Use when a task asks to choose and draw charts, annotate them, or deliver reproducible figure evidence from research data.
---

# Scientific data visualization: give the result, keep the calculation basis

This skill turns the actual input table into a small, coherent set of figures and a
replayable evidence chain: raw input snapshot -> profile -> chart plan -> data mapping ->
figure + caption + plotted-value CSV -> quality/layout checks -> contract-checked
`result.json`. It is deterministic (no randomness except a fixed jitter seed `20240601`,
no network, no external data, no pre-computed answers).

## Runtime contract (read first)

- The evaluator installs this skill at `/skills/weekly-skill`; the entry script is
  `/skills/weekly-skill/scripts/plot_case.py` and the copied verifier is
  `/skills/weekly-skill/scripts/verify_contract.py`.
- Original input is `/input/case.json` and `/input/task.md` (plus any attached data or
  dictionaries under `/input`). **Read the actual files** — inspect their keys, tables and
  task text before running anything; never infer data from a label or dataset name.
- Work in `/app/work`; final actual results and editable artifacts go under
  `/app/output`, including `/app/output/result.json` with all original `output_contract`
  fields and the exact `case_id` from `/input/case.json`.
- Budget for the whole case: **64 model requests, 900 seconds, 16384 tokens per response**.
  One `plot_case.py` run takes a few seconds; do not loop or re-render repeatedly. Spend
  the budget on reading input, one pipeline run, contract mapping, verification and a
  short honest report. Save an honest partial result early if something is missing.
- Never fabricate observations, units, statistical results, figure files, software
  availability, benchmark scores or hidden-case answers. Missing pieces must be reported
  as missing (see "Degradation and honest failure").
- **Final gate:** before you finish, run
  `python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json`
  and make sure it passes, or report exactly why the contract could not be interpreted /
  which required field could not be produced. Do not claim `pass` without that output.

## Procedure (agent checklist)

1. **Read input.** Read `/input/case.json` (especially `case_id`, `output_contract`,
   table/file paths, data dictionary, any SQL or table names) and `/input/task.md` (the
   requested figure types, variables, grouping, units, error bars, significance, number of
   figures, panel structure, language). Use `ls -R /input` or equivalent; do not guess.
2. **Run the pipeline once** on the real case:

   ```sh
   python -B /skills/weekly-skill/scripts/plot_case.py --case /input/case.json --workdir /app/work --outdir /app/output --formats svg,png,pdf
   ```

   `--formats svg` is enough when only vector output is needed; `png` and `pdf` are added
   when requested and available (default is `svg,png`, SVG is always written). Use
   `--formats svg,png,pdf` or `--formats svg,pdf` if the task asks for PDF/300 dpi.
3. **Read the console summary and outputs.** Check `status`, figure list, format lines,
   data/layout check counts and `contract=` in stdout. Then read
   `/app/output/contract_check.json` and `/app/output/captions.md`; inspect
   `/app/output/figure_manifest.json` and the plotted-value CSVs in `/app/output/data/`.
4. **Check the chart plan against the task.** If the task names a chart type, variable,
   group, error-bar definition or scale and the automatic choice differs, re-run with the
   explicit overrides below (the automatic run already saved an honest partial result, so a
   second run is safe).
5. **Satisfy `output_contract`.** The script auto-adapts common JSON-Schema/name/field-map
   contracts and writes `contract_check.json` + `result_full.json`. If
   `unresolved_required_fields` or `verification.errors` is non-empty and the contract is
   interpretable, edit `/app/output/result.json` using real values from
   `result_full.json`/figures/captions (never placeholders), and re-run the verifier.
6. **Verify:** run `verify_contract.py --case ... --result ... --json`; `status=pass` is the
   target. If the case has no `output_contract` or it is prose that the verifier reports as
   `unverified`, keep the generic result (it already has `case_id`, `figures`, `captions`,
   `summary`, `data_summary`, `sources`, `uncertainty`, `limitations`, `quality_checks`,
   ...), make sure the prose requirements are present, and say in your final answer that
   structural verification is `unverified` (not `pass`).
7. **Report** what was produced, the contract status, any missing format/unit/field, and
   any limitations. Do not paste hidden case data into the submission; this skill ships no
   case answers.

## Command reference

All options below exist in `--help`; use only these flags when editing commands.

- `--case PATH` (default `/input/case.json`), `--input-dir PATH`, `--task PATH`: input
  locations. `--data PATH` (repeatable) selects an explicit table/CSV/TSV/JSON/JSONL/SQLite
  file; `--sqlite DB --query "SELECT ..."` runs a read-only SQL query and plots its result.
- `--figure-type TYPES`: comma-separated list, honouring task-requested types in order.
  Choices: `auto, histogram, box, violin, density, bar, scatter, line, heatmap, pca,
  pairplot, pie`. If omitted, task wording is detected (negated mentions such as "avoid
  pie charts" are excluded) and otherwise the planner chooses from data structure and
  analysis goal.
- `--x COL`, `--y COL`, `--group COL`: explicit column roles (x/category/histogram column,
  y/value/target column, grouping/colour column). Use these whenever the task names
  variables; they override inference. `--request TEXT` appends a free-text instruction
  (useful for extra task wording or a missed unit: `--request "cement unit: kg/m³"`).
- `--agg {mean,median,sum,count}` and `--error {sd,sem,ci95,none}`: aggregate and error-bar
  definition for bar/line charts. Defaults follow task wording (`SD`, `SEM`, `95% CI`,
  `median`, ...); error bars are only drawn when defined.
- `--x-scale`, `--y-scale`: `auto|linear|log` for scatter plots. `auto` stays linear
  unless the task asks for a logarithmic scale; a log request on non-positive data falls
  back to linear and records the reason in `axis_scales` and limitations.
- `--formats svg,png,pdf`: SVG is always written; PNG/PDF are added when a backend is
  available. `--dpi 300` (default 300, allowed 72–1200). `--width-mm`, `--height-mm`
  override canvas size; defaults are ~160 mm single/double-column width (183 mm for
  pairplots/composites) with 7–11 pt text.
- `--max-figures N` (auto plan, default 3), `--single` (keep only the primary figure; if
  several explicit types are given they are combined into one multi-panel figure),
  `--title TEXT` (override the primary title), `--case-id ID` (override only when
  case.json has no usable id; a conflicting override makes contract identity fail),
  `--request TEXT`.
- `--self-test` runs pure-logic synthetic tests (87 assertions, no files written, no case
  data); `--help` prints usage; both exit 0.

Typical override examples (replace column names with the actual ones):

```sh
python -B /skills/weekly-skill/scripts/plot_case.py --case /input/case.json --workdir /app/work --outdir /app/output --figure-type scatter --x cement --y concrete_compressive_strength --formats svg,png,pdf
python -B /skills/weekly-skill/scripts/plot_case.py --case /input/case.json --workdir /app/work --outdir /app/output --figure-type box --y flavanoids --group class --error sd --formats svg,png
python -B /skills/weekly-skill/scripts/plot_case.py --case /input/case.json --sqlite /input/wine.sqlite --query "SELECT class, alcohol, flavanoids FROM wine" --figure-type box --y flavanoids --group class --formats svg,png
python -B /skills/weekly-skill/scripts/plot_case.py --case /input/case.json --workdir /app/work --outdir /app/output --single --formats svg,png
```

**Do not override a chart type the task explicitly requires** just because the planner
would prefer another; use the override only to express the task correctly. If the task
asks for alternatives ("bar or box"), pick the one that best matches the stated purpose
and record the choice.

## SQLite / SQL cases

SQLite databases are discovered automatically; each user table/view is loaded as a
candidate dataset and the best match to the task/columns becomes primary (all tables are
listed in `inputs`/`sources`). For filters, joins or computed columns, either:

- pass `--sqlite /input/<db> --query "SELECT ..."` (the query is executed read-only and
  recorded in `sources[0].sql`, `inputs`, and the figure's `data_mapping`), or
- run the query yourself (e.g. `sqlite3`/Python `sqlite3`), save the real result as CSV
  under `/app/work/query.csv`, and pass `--data /app/work/query.csv`. Record the exact SQL
  in `result.json` (`sources[0].sql` or `input_note`) and never hand-type numbers.

The script does not invent SQL from the task text; supply it explicitly when a query is
required. Never execute destructive SQL (`INSERT/UPDATE/DELETE/DROP`); the input database
must remain unchanged.

## `output_contract` mapping

`case.json`'s `output_contract` is authoritative. The script tries to interpret it in
three modes (reported in `contract_check.json.mode`):

- **JSON Schema** (`type`/`required`/`properties`): required top-level fields are checked;
  missing ones are filled from semantic aliases and coerced to the declared type (for
  example `figures` becomes a list of primary figure file paths when the schema requires
  an array of strings). Validation uses the copied `verify_contract.py`.
- **names list** (`required`/`required_outputs`/...): each name is resolved as a JSON
  pointer after alias mapping; missing/empty names are reported.
- **field map** (`{field: {type, description, ...}}`): treated like a names list with
  per-field types/descriptions; description keywords are used as a fallback.
- A **prose string** contract cannot be interpreted structurally; `verify_contract` will
  say `unverified`. Read the prose and ensure the named fields exist with real content.

Generic result aliases you can rely on (all under `/app/output/result.json`; the
unmodified full result is always in `result_full.json`):

| Typical contract field | Where it comes from |
|---|---|
| `case_id`, `status`, `summary` | top-level, same names |
| `figures` / `figure_paths` / `image_files` | rich list (`figures`, `figure_details`) or primary file paths (`figure_paths`, `figure_files`); `file` per figure is relative to `/app/output` |
| `captions` / `caption` | per-figure list (`captions`) and combined string (`caption`) |
| `code` / `plot_code` / `code_files` | generated replay scripts (`code/reproduce_*.py`), `figure_specs.json`, and the plotting program record (`plot_code`) |
| `data_summary` | primary table shape, quality, column profiles, units, data dictionary |
| `analysis` / `results` / `statistics` | per-figure statistics, data quality, goal |
| `chart_selection` / `chart_type` / `chart_types` | planner basis, goal, rationale, selected types |
| `encoding_plan`, `data_mapping`, `error_bars` | per-figure encodings, row/column provenance, error-bar definitions |
| `sources` / `inputs`, `uncertainty`, `limitations` | provenance with SHA-256 and snapshot, uncertainty and limitations lists |
| `quality_checks`, `methods`, `artifacts` / `outputs` | check results, methods, list of generated files (relative paths) |
| `units`, `language`, `task` | extra metadata |

If `contract_check.json` shows `verification.status = fail`, open `result.json` (not
`result_full.json`) and add the missing required fields with **actual** content taken from
the run. Keep `case_id` identical to the case. Never fill a required field with an empty
string/list, a placeholder, or an invented value: if it genuinely cannot be produced, leave
the error visible, explain it in `limitations`, and report a partial result. When a
required field is an array of file paths, paths must exist relative to `/app/output`
(`figures/...`, `data/...`, `code/...`).

## What is produced under `/app/output`

- `figures/F01_<kind>.svg` (+ `.png` / `.pdf` when requested and available). SVG is a
  deterministic vector file with mm `viewBox`; PNG is 300 dpi (supersampled Pillow raster
  or matplotlib); PDF is vector via matplotlib when installed, otherwise a 300 dpi Pillow
  raster PDF. Each format records its backend and `mode` (`vector`/`raster`).
- `figures/composite_Figure_N.*`: a multi-panel assembly from the already-rendered panel
  files when the task asks for a multi-panel/combined figure (panel letters A, B, C...).
- `data/F01_<kind>_data.csv`: exact plotted values (points, bin counts, group summaries,
  correlation cells, line aggregates, pie slices), with `row_index` where applicable;
  plus `_summary.csv`, `_fit.csv`, `_diagonals.csv` where relevant. Every visual element
  can be checked against these tables and the source.
- `code/reproduce_F01_<kind>.py`: generated replay script; running
  `python -B /app/output/code/reproduce_F01_<kind>.py /skills/weekly-skill` re-renders the
  exact spec from `figure_specs.json` (verified to reproduce the same SVG byte-for-byte in
  local smoke tests). `figure_specs.json` holds the complete declarative chart specs.
- `captions.md`: self-contained captions (what is shown, encodings, n, error-bar/band
  definition, statistics, scale, missing-value handling, unit caveats).
- `data_summary.md`: human-readable column profile/quality/unit table and artifact list.
- `figure_manifest.json`: files, backends, hashes, formats, render errors.
- `result.json` (contract-adapted), `result_full.json` (unmodified full result),
  `contract_check.json` (required/mapped/unresolved fields and verifier output).
- `/app/work/run_log.json` and `/app/work/snapshot/`: command, steps, warnings, and copies
  plus SHA-256 of the case/task/data files actually read.

## Chart selection and encoding rules

- **Explicit task wording wins.** Chart types named in `task.md` are used in the order
  mentioned; negated mentions ("avoid/do not use/instead of/避免/不要/不推荐", including
  "pie charts are not recommended") are excluded. "Scatter plot matrix"/"pair plot"
  suppresses a separate scatter/histogram; "PCA scatter" suppresses a separate scatter.
- **Automatic plan (no explicit type):** grouped/categorical outcome -> box (or violin)
  of the most task-relevant feature + grouped scatter of two most relevant/correlated
  features + correlation heatmap; numeric outcome -> scatter with OLS + 95% mean-response
  band, target histogram and correlation heatmap (or box of group means for comparison).
  Goal keywords (distribution/comparison/correlation/trend/composition/multivariate) are
  scored and recorded in `chart_selection.goal_scores`.
- **Why not pie/dual-axis?** Pie charts are only drawn when explicitly requested (angle
  and area are less accurate than position/length; exact values and percentages are printed
  in the legend; >7 categories are pooled into `Other` with members listed). Dual-axis
  charts are not used because they can imply spurious relationships; scales are recorded
  and short bars are never truncated (bar charts always start at zero).
- **Encodings:** position (x/y) for primary quantities; Okabe-Ito colours + distinct marker
  shapes for scatter/PCA groups; colour + hatch for bars/box fills; line + marker for
  series; diverging blue-white-red with fixed `[-1, 1]` centre 0 for correlations, with
  every cell annotated with `r` and stars; log axes only when requested and valid;
  individual rows are never aggregated without recording the formula; bar/line means show
  n per point/bar.
- **Error bars and tests:** error bars exist only where defined: mean +/- sample SD
  (`n-1`), SEM, or t-based 95% CI of the mean, computed from replicate rows; boxplots use
  Tukey 1.5xIQR whiskers with outliers drawn and retained; line charts join observed
  aggregates only (no smoothing/extrapolation); KDE uses Gaussian kernel + Silverman
  bandwidth with integral ~1; OLS is fitted on raw values with a 95% mean-response band
  (not a prediction interval); PCA standardises features and uses the correlation matrix
  (eigenvalues, explained variance and loadings are reported). Group comparisons include
  one-way ANOVA, Kruskal-Wallis and (when computed) pairwise Welch t-tests with Holm
  correction; significance brackets are drawn only when requested and there are <=6
  groups; heatmap stars are unadjusted and this is stated.
- **Units:** explicit units from the case dictionary/task win. Standard UCI schema lexicons
  (Iris cm; Wine % vol, g/L, mg/L, ...; Concrete kg/m³, days, MPa) are applied only when the
  column signature matches, marked `confidence=medium` and flagged for confirmation;
  otherwise the axis reads `unit not stated`. Never invent a unit. If the task states a unit
  that was not parsed, append `--request "<column> unit: <unit>"` and re-run.
- **Readability:** min 7 pt text (observed 7.0–11 pt), <=0.50 canvas text coverage, canvas
  width 160/183 mm, axis titles with units, tick labels rotated/thinned/wrapped rather than
  overflowing, legend labels include n, light grid, no chartjunk. Text extents are measured
  with Pillow font metrics when available, else a conservative heuristic; overflow
  tolerance is 0.65 mm. Every figure stores `layout_checks` (overflow count, min font,
  coverage, checks) and `accessibility` (Okabe-Ito/diverging, greyscale luminance deltas,
  simulated protan/deutan/tritan OKLab deltas, redundant encoding).

## Degradation and honest failure

- **matplotlib missing:** SVG is still rendered by the built-in deterministic vector
  renderer. PNG/PDF are produced by the Pillow raster fallback at the requested dpi when
  Pillow is importable; their `mode` is `raster` and the backend is recorded in
  `figure_manifest.json`/`result.json`. If neither matplotlib nor Pillow is importable,
  requested PNG/PDF entries are written as `status: "unavailable"` with a reason, **no
  file is created**, `status` becomes `partial`, and limitations say so. Never create a
  placeholder image or claim a format was rendered when the manifest says unavailable.
  The same applies to matplotlib conversion errors (they are caught, logged in
  `render_errors`, and fall back to Pillow when available).
- **Missing values / duplicates / outliers / sentinels:** rows are never dropped, imputed,
  winsorised or de-duplicated from the source. Missing tokens (`NA`, `N/A`, `NaN`, `null`,
  `none`, `?`, `--`, empty, ... plus codes explicitly defined as missing in the task, e.g.
  "-999 视为缺失") are excluded pairwise per figure and counted; non-numeric tokens such
  as `ND` in a numeric column are counted as `invalid_numeric` and excluded pairwise
  (never silently set to 0); duplicates, constant columns, possible sentinels (-999,
  -9999, 9999, ...) and 1.5xIQR outliers are reported, retained and flagged in
  `quality`/`limitations`. If a sentinel is a real missing code, the task must say so or
  the agent should explicitly note the ambiguity.
- **Units/groups not stated:** reported as `unit not stated` / `medium` confidence; group
  columns with more than 8 levels keep the 8 largest and list excluded levels in
  `group_dropped`; pairplots with >400 complete rows use a deterministic evenly spaced
  subset and record its `row_index` values and the full-data correlations.
- **Unsupported inputs/types:** unreadable files, missing declared paths, empty tables,
  missing x/y columns for a requested chart, charts that cannot be computed (e.g. PCA with
  too few complete rows) are skipped with an explicit reason in
  `quality_checks.skipped_planned_figures`, limitations and the console; if no figure can
  be produced, `result.json` is written with `status: "failed"` and no fabricated figure,
  and the process exits 2. Unsupported visual families (3D, maps, networks, survival
  curves, ...) are outside scope: say so and, if useful, use the closest supported
  position/length chart for the stated question instead of faking the requested type.
- **No task text:** the plan is inferred from data structure only; this is recorded as a
  limitation. **No `output_contract`:** structural verification is `unverified`, not pass.
- **No network / no private files / no hidden cases:** the skill reads only the supplied
  `/input` (or explicit `--data`) and ships no prepared answers.

## Scope and limits

In scope: tabular scientific data visualisation, chart selection, encodings, units,
error-bar/band and caption generation, colour-vision/greyscale-aware palettes, text/layout
checks, publication-style SVG/PNG/PDF export, element-level data tables, replay scripts and
contract-oriented result packaging. Out of scope: causal inference, predictive modelling,
formal model diagnostics/assumption tests beyond what is reported, survival/3D/geospatial
or network visualisation, raw-experiment design, and journal-specific LaTeX/Word
submission. The script reports descriptive statistics and simple tests honestly; it does
not claim benchmark scores or hidden-case outcomes.

## Self-checks

```sh
python -B /skills/weekly-skill/scripts/plot_case.py --self-test
python -B /skills/weekly-skill/scripts/verify_contract.py --self-test
python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json
```

`--self-test` is synthetic-only (synthetic table, 87 assertions, no files written): stats
and ticks, CSV parsing/profiling, all 11 chart builders through the renderer, SVG
well-formedness, zero text overflow, data checks, and contract adaptation. It is not a
formal case result. `verify_contract.py` is copied unchanged from the shared verifier; it
only checks structure, identity and referenced files, never scientific wording.

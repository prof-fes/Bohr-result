# Scientific Data Visualization Skill (`plot_case.py`)

A self-contained, deterministic scientific-figure pipeline for the "research data
visualization" case. It reads the real input table, profiles it, selects or honours chart
types, renders publication-style figures, and delivers the calculation basis next to every
visual element: plotted-value CSVs, self-contained captions, unit provenance, error-bar and
test definitions, layout/accessibility checks, replay scripts, a manifest and a generic
`result.json` that is checked against the case's `output_contract`.

The runner uses only the Python standard library. `matplotlib` and `Pillow` are optional
and are probed at run time; their absence changes the export set but never causes a fake
figure to be written.

## Files

| File | Role |
|---|---|
| `SKILL.md` | Agent-facing instructions: runtime contract, procedure, flags, mapping, degradation, limits. |
| `scripts/plot_case.py` | The whole pipeline and renderer (single file, ~400 KB, Python 3.10+). |
| `scripts/verify_contract.py` | Structural verifier copied unchanged from the shared verifier (`sha256 dcc7bd84...`); it only checks structure, identity and referenced files. |
| `examples/minimal_example.md` | A synthetic, clearly-labelled minimal example (not a formal case result). |
| `README.md` | This file: design, dependencies, outputs, actual verification, limits. |
| `SUBMISSION.md` | 好任务 / 好作品 / 好效果 with only real local evidence. |
| `GITHUB_URL.txt` | Directory URL and `SKILL.md` on two lines. |

## Requirements

- Python 3.10+ (tested with CPython 3.13.5 standard library and CPython 3.12.14 with
  Pillow). No network access, no private files, no downloads, no third-party data.
- Optional: `Pillow` (PNG and raster PDF fallback) and/or `matplotlib` (PNG and vector PDF
  via Agg; `svg.fonttype=path`, `pdf.fonttype=42`). Neither is required for SVG.
- Fonts: no font is bundled. Built-in SVG declares a font stack (`Arial`, `Helvetica`,
  `Noto Sans CJK SC`, `Microsoft YaHei`, `WenQuanYi Zen Hei`, `sans-serif`); Pillow looks
  for common Windows/Linux/macOS Latin and CJK fonts and reports the paths it found in
  `environment.fonts`; matplotlib uses its installed sans-serif fallback list. Text layout
  is measured with Pillow metrics when available, otherwise a conservative per-character
  width heuristic (both paths are exercised by the local smoke runs).

## Quick start

```sh
python -B scripts/plot_case.py --case /input/case.json --workdir /app/work --outdir /app/output --formats svg,png,pdf
python -B scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json
```

Run `python -B scripts/plot_case.py --help` for all options. Key overrides:
`--figure-type scatter,box,heatmap`, `--x/--y/--group`, `--agg`, `--error`,
`--x-scale/--y-scale`, `--formats`, `--dpi`, `--width-mm/--height-mm`, `--single`,
`--title`, `--request`, `--data`, `--sqlite/--query`. See `SKILL.md` for details and
examples.

## Inputs

`/input/case.json` (identity, `output_contract`, table/file references, dictionary, SQL),
`/input/task.md`, and real data under `/input`: CSV, TSV, whitespace tables, JSON record
arrays/dict-of-columns, JSONL, or SQLite databases (all tables/views are read read-only via
`mode=ro`). XLSX/Parquet are attempted only if pandas is importable and otherwise reported
as unsupported; they are not required by the fixed cases described in the task.

Nothing is assumed from dataset names or labels. Column mentions in the task are matched
against actual headers; Chinese column names and Chinese task text are supported (task
language is detected for captions; figure titles/axis labels use the actual column names).
For standard UCI Iris / Wine / Concrete signatures, a unit lexicon is applied only when
the schema signature matches; these values are marked `confidence=medium` and flagged for
confirmation against case material.

## What it produces

Under the output directory:

- `figures/F01_<kind>.svg` (+ `.png`/`.pdf` when written), and
  `figures/composite_Figure_N.*` for multi-panel requests.
- `data/F01_<kind>_data.csv` — the exact plotted values (points with `row_index`, bin
  counts, group summaries, correlation cells, line aggregates, pie slices), plus
  `_summary.csv` / `_fit.csv` / `_diagonals.csv` where relevant.
- `code/reproduce_F01_<kind>.py` — generated replay script for the exactly embedded spec
  in `figure_specs.json`; `python -B code/reproduce_F01_<kind>.py /skills/weekly-skill`
  re-renders the same files.
- `captions.md`, `data_summary.md`, `figure_specs.json`, `figure_manifest.json`.
- `result.json` (contract-adapted), `result_full.json` (unmodified full result),
  `contract_check.json` (required/mapped/unresolved fields and verifier output).
- In the work directory: `run_log.json` and `snapshot/` copies of the case/task/data with
  SHA-256.

## Chart types and statistical conventions

Supported kinds: `histogram`, `density`, `box`, `violin`, `bar`, `scatter`, `line`,
`heatmap`, `pca`, `pairplot`, `pie`. Explicit task wording wins (negated mentions excluded,
e.g. "avoid pie charts" / "避免使用饼图"). Otherwise the planner uses the analysis goal and
variable types; the decision basis, goal scores, rationale and rejected defaults are stored
in `chart_selection`.

- Quantiles: type-7 linear interpolation; SD: sample (n-1); error bars: mean ± SD, SEM or
  t-based 95% CI of the mean, only when defined; bar/line error bars require replicate rows
  and are not drawn for median/sum/count aggregates.
- Boxplots: Tukey 1.5×IQR whiskers, outliers retained and drawn; individual points overlay
  when n≤120 per group; for larger groups only points outside the whiskers are overlaid.
- Histograms: Freedman–Diaconis bin width (Sturges fallback), clamped to 6–30 bins;
  counts are exact and sum to included n.
- KDE: Gaussian kernel, Silverman rule-of-thumb bandwidth, per-group density integrates
  to ~1; no confidence bands.
- Bar/line: bar charts always use a zero baseline; line charts join aggregated points at
  observed x only (no smoothing/extrapolation) and state their non-zero baseline.
- Scatter: one point per row; OLS fitted on raw values, 95% confidence band for the mean
  response (t distribution), slope/intercept/R²/p/n recorded; per-group fits when a fit is
  requested with groups; no prediction interval.
- Correlation heatmap: Pearson by default, Spearman when requested; pairwise-complete n;
  fixed diverging scale [-1, 1] centred at 0; each cell prints r and stars
  (* p<.05, ** p<.01, *** p<.001, two-sided, unadjusted); diagonal = 1.
- Group tests: one-way ANOVA, Kruskal–Wallis; pairwise two-sided Welch t-tests with Holm
  correction; brackets only when significance is requested and ≤6 groups.
- PCA: z-standardised features, correlation matrix, Jacobi eigendecomposition, scores,
  explained variance and loadings; sign convention largest |loading| positive.

No imputation, outlier removal, winsorisation, de-duplication or external data. Missing
tokens (plus codes explicitly defined as missing in the task) are counted; non-numeric
tokens in numeric columns are counted as `invalid_numeric` and excluded pairwise; duplicate
rows, constant columns, possible sentinels (-999/−9999/9999/...) and 1.5×IQR outliers are
reported and retained. Group columns with >8 levels keep the 8 largest (excluded levels are
listed in `group_dropped`); pairplots with >400 complete rows use a deterministic
evenly-spaced subset, with full-data correlations reported separately.

## Export, accessibility, layout

- SVG: built-in deterministic renderer with a mm `viewBox` and physical `width`/`height`
  in mm (160 mm single/double-column default, 183 mm for pairplots/composites); text ≥7 pt.
- PNG: 300 dpi (default), Pillow fallback supersamples 2× when the pixel budget allows, or
  matplotlib when available. PDF: matplotlib vector when available, else a 300 dpi Pillow
  raster PDF (`mode` records `vector`/`raster`).
- Categorical palette: Okabe–Ito, with marker shapes and hatch patterns as redundant
  channels; box fills carry hatches; bars carry hatches; heatmap cells print values and
  stars. Each figure reports greyscale luminance and simulated protanopia/deuteranopia/
  tritanopia OKLab separations plus the redundant-encoding note.
- Text: min font, overflow count (0.65 mm tolerance), text coverage ≤0.50, tick
  rotation/thinning/wrapping; stored per figure in `layout_checks` and `all_pass` in
  `quality_checks`.

## `output_contract` handling

The runner interprets JSON Schema, required-name lists and field maps. Missing required
fields are mapped from semantic aliases and coerced to the declared type (e.g. `figures`
to a list of primary file paths when the schema expects strings). `result_full.json` always
keeps the unmodified rich result. If a required field cannot be resolved from real outputs,
it is listed in `contract_check.json.unresolved_required_fields` and `verification.errors`;
the agent must then add actual values to `result.json` and re-run `verify_contract.py`. A
prose-only contract is reported as `unverified` — never silently treated as pass.

## Local verification actually performed

All of the following was run on synthetic data created under `work/task-03/` (never in
the submission) and is not a hidden-case result or a platform score:

- `plot_case.py --help` and `--self-test` exit 0; the self-test reports **87 assertions**
  (stats/ticks, CSV parse/profiling, all 11 chart builders through the renderer, SVG XML
  well-formedness, zero text overflow, data checks, contract adaptation). It uses an
  in-memory synthetic table and writes no files.
- `verify_contract.py --self-test` and `--help` exit 0; the copied file is byte-identical
  to `shared/verify_contract.py`.
- Synthetic Iris-like smoke (90 rows, 3 species, 2 missing cells, Chinese caption request,
  multi-panel A–D): 4 figures + composite, **63/63 data checks, 12/12 layout checks**,
  `status=ok`, `contract=pass` (checked files 78), under the Pillow runtime with SVG + PNG
  + PDF; PNGs were inspected visually (text, palette, units, legends readable).
- Synthetic Wine-like SQLite smoke (90 rows, 14 columns, class groups, Chinese task
  notes): 4 figures (box, violin, scatter, Spearman heatmap), **292/292 data checks,
  12/12 layout checks**, `contract=pass` after automatic adaptation (figures coerced to
  path strings as its schema required). A custom `--sqlite ... --query "SELECT ... WHERE
  class IN (1,2)"` run also passed (60 rows, 1 figure).
- Synthetic Concrete-like smoke (90 rows, auto plan): 3 figures (scatter with OLS + band,
  histogram, 9×9 heatmap), **134/134 data checks, 9/9 layout checks**. In the standard
  library interpreter without Pillow, SVG was written and PNG was marked `unavailable`
  (no file created), `status=partial`, and limitations stated the fallback; nothing was
  fabricated.
- Extra chart/CLI smokes: bar (SEM error bars), line (datetime axis, 3 groups, Chinese
  labels), density, PCA, pairplot, pie, `--single` multi-panel composite, log x-axis,
  `--formats svg,pdf`, field-map contract, TSV/JSON/JSONL inputs, duplicates/sentinel/ND
  handling, log fallback on non-positive data, and no-data failure (`status=failed`,
  rc=2, no figures). The generated replay script for F02 reproduced the SVG byte-for-byte
  (same SHA-256).
- Not verified locally: real hidden cases, the platform whiteboard/comparison, a real
  `matplotlib` import path (matplotlib is not installed in this workspace; the Pillow and
  built-in SVG paths were exercised, and matplotlib failures are caught with Pillow
  fallback and `render_errors` recording). The self-test and smokes are not a benchmark
  score.

## Limits

Tabular scientific visualisation only; no causal inference, predictive modelling, formal
assumption testing, survival/3D/geospatial/network charts or journal-specific LaTeX/Word
submission. Built-in SVG does not embed fonts (declared stack; convert to outlines in your
publisher's tool if required). Pillow/matplotlib output quality depends on fonts installed
on the runtime; `environment.fonts` records what was found. See `SKILL.md` for the full
degradation policy.

Version 1.0.0. Maintainer: the submission author. No external services, credentials or
private paths are used at run time.

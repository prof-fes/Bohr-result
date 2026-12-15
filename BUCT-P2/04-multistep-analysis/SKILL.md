---
name: traceable-multistep-analysis
description: Run a traceable multi-step scientific data analysis on real CSV, TSV, JSON or SQLite inputs (field check, explicit cleaning, descriptive/group statistics, optional figure, report) with per-stage hashes, checkpoints, resume, an independent numeric self-check and output_contract verification. Use when a research task asks to clean a table, compare groups, plot a result and hand back a reviewable report with evidence.
---

# Traceable multi-step scientific analysis

A case usually arrives as raw tables plus one request: *"handle the missing values and duplicate
records, check whether the groups differ, draw the right chart, and give me something I can put in
the group meeting."* One mis-aligned column, silent imputation or stale number propagates through
the whole chain. This skill runs that chain as six auditable stages and refuses to hide failures.

**What it does:** reads the actual input you point it at; checks fields and types; applies only
cleaning rules you declare; computes descriptive statistics and group comparisons (plus optional
correlations); optionally draws a figure; renders a Markdown report whose numbers come only from
the result object; and records every stage's input/output hashes, row counts, rules, status and
failure reason. Failed upstream stages block their dependents; successful stages checkpoint so
`--resume` does not start from zero. The shared `verify_contract.py` is the final structural gate.

**What it does not do:** it is not a regression, survival, repeated-measures, paired-test, SEM or
causal-inference engine, and it never guesses a rule, a unit, a missing value or a column name.
Those boundaries are stated in every report. Do not use it to fabricate results.

## Runtime, paths and budget

- Installed skill directory: `/skills/weekly-skill` (script: `/skills/weekly-skill/scripts/run_pipeline.py`).
- Original case: `/input/case.json` and `task.md`; actual data files and dictionaries are under
  `/input` (read them, list the directory if the case JSON does not name the data file).
- Work in `/app/work` (scratch, plan, checkpoints). Write final artifacts to `/app/output`,
  including `/app/output/result.json` with `case_id` and the case's `output_contract` satisfied.
- Budget: **64** model requests, **900** seconds wall clock, **16384** tokens per response
  including reasoning. Save an honest partial result early and improve incrementally. The script
  itself is pure standard-library Python; matplotlib is optional and only used for PNG figures.
  No network is needed or used.
- Runtime libraries are platform-recorded; do not claim a benchmark score or a library that is
  not actually present. If matplotlib is absent, figures fall back to a deterministic SVG (format
  `auto`) or are honestly marked `unavailable` (format `png`).

## Procedure (follow in order)

### 1. Read the case and the actual data first

Read `/input/case.json`, `task.md`, dictionaries and every material they reference. Do not assume
content from a file's name. Then profile the real input without writing anything:

```sh
python -B /skills/weekly-skill/scripts/run_pipeline.py --inspect --case /input/case.json
```

If the case JSON does not name a unique data file, add `--input /input/<file>` (and `--table` /
`--sql` for SQLite, `--format` if the extension is ambiguous). Inspect prints a JSON profile:
row count, actual column names, missing-token counts and inferred types, plus the case `case_id`,
top-level keys, raw `output_contract` and `required_fields` (when interpretable). Nothing is
written by `--inspect`. Record the real input path and the contract requirements before planning.

What to look for: the column names the task actually uses; which columns are numeric vs
categorical; missing/not-detected tokens; duplicate keys; group labels; which outputs the
`output_contract` requires. If a required material is missing or unreadable, say so in the plan
notes and final answer; never replace it with invented data.

### 2. Write `/app/work/plan.json` — explicit rules, no implicit choices

The plan is the contract between the task and the pipeline. Every cleaning action and every test
must be declared. A complete template (all keys optional unless noted; unknown keys are rejected
with a clear error):

```json
{
  "schema_version": "1.0",
  "notes": "short synthetic/context note (free text)",
  "input": {"path": "/input/data.csv", "format": "auto", "table": null, "sql": null, "delimiter": null, "encoding": "utf-8-sig"},
  "fields": {
    "rename": {"raw header": "canonical name"},
    "required": ["group", "score"],
    "numeric": ["score"],
    "categorical": ["group"]
  },
  "cleaning": {
    "missing_tokens": ["", "NA", "N/A", "NaN", "nan", "null", "NULL", "None"],
    "invalid_numeric": "fail",
    "steps": [
      {"id": "drop_exact_dups", "type": "duplicates", "mode": "exact", "action": "drop", "keep": "first"},
      {"id": "drop_missing_score", "type": "missing", "columns": ["score"], "action": "drop"},
      {"id": "flag_score_outliers", "type": "outliers", "columns": ["score"], "method": "iqr", "k": 1.5, "action": "flag"}
    ]
  },
  "analysis": {
    "alpha": 0.05,
    "descriptive": {"columns": "all_numeric"},
    "group_comparison": [
      {"id": "score_by_group", "measure": "score", "group_by": "group", "method": "auto"}
    ],
    "correlations": [
      {"id": "dose_score", "x": "dose", "y": "score", "method": "pearson"}
    ]
  },
  "figure": {"kind": "bar_mean_sd", "group_by": "group", "measure": "score", "format": "auto"},
  "report": {"title": "…", "context": "one-line study context", "notes": ["limitations to state explicitly"]},
  "output": {"contract_bindings": {"required_field_name": "statistics.group_comparison"}},
  "snapshot": true
}
```

Key rules and defaults:

- **Names:** plan columns are canonical names *after* `fields.rename` (raw header → canonical).
  `fields.numeric` omitted means infer numeric columns from raw values; declaring it makes type
  mismatches explicit. `fields.categorical` is optional for grouping columns; declaring a column
  in both numeric and categorical is rejected.
- **Required columns:** `fields.required` **plus every column referenced by steps, analysis or
  figure**. A missing required column fails `field_check` with close-match suggestions and blocks
  all dependent stages. Fix the header mapping with `fields.rename`; do not drop the requirement
  just to make it pass unless the task truly does not need that column.
- **Cleaning steps run in the order listed.** Defaults are safe: `action` defaults to `flag`
  (keeps the row, marks it), never `drop`. Only an explicit `"action": "drop"` removes rows.
  - `duplicates`: `mode` `exact` (all canonical columns, or `columns` subset) or `keys`
    (`keys` list required); `keep` `first`/`last`; `action` `flag`/`drop`.
  - `missing`: rows where any listed `columns` is null after coercion; `action` `flag`/`drop`.
  - `impute`: numeric `columns`; `method` `median`/`mean`/`constant` (+ `value` for constant).
    Only this explicit step fills missing values; fills are recorded and flagged.
  - `outliers`: numeric `columns`; `method` `iqr`; `k` default 1.5; fences `Q1−k·IQR` and
    `Q3+k·IQR` (linear-interpolation quartiles); requires ≥4 observed values per column;
    `action` `flag`/`drop`. `IQR=0` is recorded in the log.
- **Numeric coercion:** automatic step recorded in the cleaning log. Missing tokens/empty cells
  become null; non-finite or non-numeric values in numeric columns are invalid. `cleaning.invalid_numeric`
  is `"fail"` (default; stops cleaning with examples) or `"nullify"` (turns them into flagged
  missing values). Never rely on the default to delete data silently.
- **Analysis:** at least one of descriptive / group_comparison / correlations must request
  something. `descriptive.columns` may be `"all_numeric"` (default), `"all"`, a list of columns,
  or `[]` to disable. Group methods: `auto`, `welch_t`, `student_t`, `mann_whitney`, `anova`,
  `welch_anova`, `kruskal`. `auto` = Welch t for 2 groups; for ≥3 groups it runs a Brown-Forsythe
  Levene check at `alpha` and picks classic one-way ANOVA when equal variances are not rejected,
  otherwise Welch ANOVA; zero-variance groups are handled honestly (recorded; test may be
  `not_applicable`). Correlations: `pearson` or `spearman`. Normality is **not** tested and every
  p-value is reported with that caveat; multiple group comparisons are uncorrected and labelled
  exploratory. If the task asks for a method outside this list (paired tests, regression, etc.),
  do not force it into a t-test: state the limitation in `report.notes` and the final answer.
- **Figure (optional):** `kind` `box` (group_by+measure; Tukey fences, `k`), `bar_mean_sd`
  (group_by+measure; bar=mean, error bars ±1 sample SD, n shown), `histogram` (column; `bins`
  integer or `"sturges"`), `scatter` (x, y, optional group_by; no jitter/smoothing).
  `format` `auto` (PNG if matplotlib works, else SVG), `svg` (deterministic stdlib backend) or
  `png` (matplotlib only). Optional `path` must stay under `artifacts/` and end in `.png`/`.svg`.
  Omit `figure` or set `{"enabled": false}` when the task needs no chart.
- **Report:** put the study context and any task-specific caveats in `report.context` /
  `report.notes`; these are rendered verbatim in the report.
- **Input:** `input.path` in the plan resolves relative to the plan file's directory. `--input`,
  `--table`, `--sql`, `--delimiter`, `--encoding`, `--format` override the plan. SQLite is opened
  read-only and only `SELECT`/`WITH` queries are accepted. CSV delimiter is sniffed unless set.
- **Contract:** you do not have to invent fields. The pipeline auto-aliases common contract names
  (e.g. `main_result`/`analysis`/`results` → `statistics`, `cleaned_data` → `cleaned_table`,
  `report_md` → `report`, `stage_log` → `stage_ledger`) and copies only existing computed values.
  For any other required name, add `output.contract_bindings`: required name → an existing
  result key or JSON pointer (e.g. `{"panel_judgement": "statistics.group_comparison"}`).
  Never bind a name to a fabricated value; never edit `result.json` numbers by hand.

### 3. Run the pipeline

```sh
python -B /skills/weekly-skill/scripts/run_pipeline.py --case /input/case.json --plan /app/work/plan.json --out /app/output --work /app/work
```

Exit codes: `0` = success **or** honest partial result (check `status`, `status_reason`,
`contract_check`); `1` = pipeline failed, `result.json` still written with the failure evidence;
`2` = plan/usage error, no result written (read the listed problems); `3` = pipeline result produced
but `output_contract` verification failed (see `contract_check.missing_required` / `errors`).

Then read `/app/output/result.json` (status, `status_reason`, `stage_ledger.stages`, `statistics`,
`report.consistency_check`, `contract_check`) and `/app/output/report.md`. Useful checks:

```sh
python -B -c "import json; r=json.load(open('/app/output/result.json', encoding='utf-8')); print(r['status'], '|', r['status_reason']); print({s['stage']: s['status'] for s in r['stage_ledger']['stages']})"
```

Read `report.md` before delivering. If it says `partial`, tell the user exactly which caveat applies
(flagged outlier retained, missing cells remaining, zero-variance group not testable, imputation
used, figure unavailable, …). If it says `failed`, do not present numbers; fix the root cause.

### 4. Handle non-success honestly

| Situation | What you will see | What to do |
|---|---|---|
| Required column missing / header differs | `field_check=failed`; `clean/analysis/figure=blocked`; `missing_required` + `suggestions`; rc 1 | Map the real header in `fields.rename` (or fix the plan reference), then rerun with `--resume`. Do not drop the requirement to hide the mismatch. |
| Non-numeric value in a numeric column | `field_check=degraded`; `type_errors` examples; cleaning fails under `invalid_numeric="fail"` (rc 1) | Fix the data if it is an error; otherwise set `invalid_numeric="nullify"` (values become flagged missing), add an explicit `missing`/`impute` step if the task authorises it, rerun. |
| Missing values | `missing.before/after`; analysis reports `n_used` / exclusions | Declare `missing` steps (`flag` or `drop`) and/or explicit `impute`; otherwise they remain and analyses use available-case selection. Never call an imputed number observed data. |
| Duplicate rows | `duplicates_observed` (always reported); no removal without a rule | Add a `duplicates` step (`exact`/`keys`, `keep`, `flag`/`drop`) only if the task/field dictionary supports it. |
| Outliers | IQR step log with fences and row ids | Flag or drop explicitly; flagged rows stay in analyses unless dropped. Choose `k` from the task; default 1.5. |
| Zero variance / constant / too few values | `not_applicable` / `constant` / `insufficient_data`; no test statistic | Report "not testable" with the reason. Never force a test or insert a p-value. |
| Empty table | `import=failed` ("0 data rows"); rest blocked; rc 1 | Report the empty/missing input honestly; do not synthesise rows. |
| Encoding error | `import=failed` with byte offset | Convert to UTF-8 or pass `--encoding gb18030` (or the stated encoding) and rerun. |
| SQLite table/query problem | `import=failed` listing available tables / read-only rejection | Pass `--table` or a read-only `--sql`; add an explicit `ORDER BY` if row order matters. |
| matplotlib absent, format `png` | `figure=unavailable`; no image file; rc 0, status `partial` | Use `format:"svg"` or `"auto"` (stdlib SVG fallback), or state that no PNG could be produced. Never write a placeholder image. |
| Report self-check fails | `report=failed`, `consistency_check.status="fail"`, rc 1 | Do not publish the numbers. Inspect `artifacts/05_report_consistency.json`; this indicates tampering or a bug, not something to hand-edit. |
| Contract not satisfied | rc 3; `contract_check.status="fail"`; `missing_required` / `errors` / `note` | Add `output.contract_bindings` for missing names (pointing to real existing content), rerun the same command with `--resume`; all stages are reused. For a schema conflict you cannot satisfy honestly, report the failure and limitation instead of inventing fields. |
| Contract uninterpretable | `contract_check.status="unverified"`; verify_contract returns `unverified` | Follow `task.md`; state in the final answer that the contract could not be structurally interpreted; `--allow-unverified` makes the verifier exit 0 for this case. |

Stage statuses: `ok` (executed, no caveat), `degraded` (executed with recorded caveats),
`blocked` (not executed because a dependency failed or was unavailable; no outputs, no fabricated
numbers), `failed` (ran and failed; reason recorded), `unavailable` (optional dependency missing,
e.g. PNG without matplotlib), `skipped` (optional stage not requested). A failed/blocked upstream
stage never lets a dependent stage run silently.

### 5. Final gate: `verify_contract` and the result object

After the pipeline (and again after any fix), run the unmodified shared verifier:

```sh
python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --allow-unverified
```

- `pass` → `result.json` satisfies the case's `output_contract` (names, field-map or JSON-schema
  subset); keep the result and report.
- `fail` → read `errors` and `result.contract_check.missing_required`; add explicit
  `output.contract_bindings` for genuinely missing names (existing computed content only) and
  rerun the pipeline with `--resume` (the change only affects final binding, so stages are reused),
  then rerun `verify_contract`. Do not edit numbers in `result.json` and do not invent fields.
- `unverified` → the case has no interpretable `output_contract`; state that honestly and rely on
  `task.md` plus `result.json`'s canonical fields. `--allow-unverified` returns 0 for this case.
- When `--case` was supplied, the pipeline also records its own check in
  `result.contract_check`; `--case` is what makes `case_id` and contract fields verifiable.

Before you answer, confirm: `/app/output/result.json` exists and has the case `case_id`; every
`output_contract` requirement is satisfied or the failure is stated; `report.consistency_check`
is `pass` (or its failure is disclosed); evidence files listed in `result.artifacts` exist; and your
final answer reports the real `status`, the key results, sources/evidence locations, uncertainty
and what could not be computed. Never describe a `partial` or `failed` run as complete.

## Output layout (under `--out`, default `/app/output`)

| Path | Content |
|---|---|
| `result.json` | Structured result: `case_id`, `status`, `status_reason`, `summary`, `run`, `data`, `field_check`, `cleaning`, `cleaned_table`, `statistics`, `figure`, `rules`, `changes`, `warnings`, `limitations`, `uncertainty`, `report`, `stage_ledger`, `artifacts`, `evidence`, `sources`, `contract_check` (+ bound contract fields). |
| `report.md` | Human report rendered only from the result object by JSON-pointer lookups; every number is self-checked. |
| `stage_ledger.json` | Six stage entries: status, reason, `fingerprint`, `inputs`/`outputs` + hashes, `rows_in/out/removed`, rules, metrics, `reused`, error. |
| `artifacts/00_source_snapshot.*` | Byte-identical raw snapshot (unless `snapshot:false`), plus `00_import_rows.json`, `00_import_profile.json`. |
| `artifacts/01_field_check.json` | Header mapping, required/numeric/categorical columns, type errors and examples. |
| `artifacts/02_cleaning_log.json`, `02_cleaned_rows.json`, `02_cleaned_table.csv`, `02_removed_rows.csv`, `02_flagged_rows.csv` | Explicit cleaning audit: every step's rule, row counts, thresholds, removed/flagged rows, cleaned data. |
| `artifacts/03_statistics.json` | Descriptive statistics, group comparisons with assumption checks and test details, correlations, alpha and multiple-comparison note. |
| `artifacts/04_figure_spec.json` + `04_figure.svg`/`.png` | Figure mapping, caption, aggregates, backend, hash (only when a figure was produced). |
| `artifacts/05_report_consistency.json` | Every rendered numeric claim (pointer, value, rendered text), claim check result, independent recompute counts and mismatches. |
| `artifacts/run_manifest.json` | Versions, plan digest, source hash, fingerprints, backend probe, reused/executed/blocked stages; no timestamps. |

Checkpoints live in `--work` (`/app/work/checkpoints/NN_stage.json`). `--resume` reuses a stage
only when its fingerprint (chained from upstream stage fingerprints, the stage config, input hash
and figure backend) matches **and** the hashes of its recorded inputs/outputs still match on disk.
A tampered output, changed input or changed rule invalidates that stage and every dependent stage
(a report-only change reruns only `report`). Failed/blocked stages are never reused. No wall-clock
timestamps are embedded, so two fresh runs with the same bytes, plan and libraries are
byte-identical. The `report.md` stage trace shows `Reused: yes` for resumed stages.

## Report self-check (why the numbers can be trusted)

1. **Same-source rendering:** `report.md` is generated by `render_report(result)`; every numeric
   value is fetched by JSON pointer from the result object and formatted by one shared formatter
   (no arithmetic in the template). Each value is recorded as a claim `{pointer, value, rendered}`.
2. **Claim re-check:** every claim pointer is re-resolved against the assembled result and its
   rendered string must occur in `report.md`. A stale or hand-edited report/value fails this check
   (`consistency_check.status="fail"`, pipeline downgraded to `failed`).
3. **Independent recompute:** descriptive statistics, every group test, every correlation and the
   figure aggregates are re-derived from `artifacts/02_cleaned_table.csv` (CSV round-trip, not the
   saved statistics JSON) and compared numerically (rel 1e-9). Any mismatch fails the report stage.
4. **Evidence hashes:** the stage ledger records SHA-256 for every input/output; the report lists
   short hashes; `result.json` lists `artifacts`/`evidence` with full hashes.

Do not edit `result.json`, `report.md`, `stage_ledger.json` or the consistency artifact after a
run. To change something, change the data/plan and rerun (use `--resume` to keep valid stages).

## Applicable / not applicable

- **Good fit:** tabular scientific observations in CSV/TSV/JSON/SQLite; missing-token and duplicate
  handling; IQR outlier flags; descriptive summaries; two-group or multi-group location comparisons
  with assumption notes; Pearson/Spearman correlation; bar/box/histogram/scatter figures; a
  reproducible Markdown report and machine-readable result with contract fields.
- **Not a fit (state the limit, do not fake it):** regression/prediction models, paired or repeated
  measures, survival analysis, mixed models, multiple-testing-adjusted inference (p-values are
  uncorrected), causal claims, image/PDF extraction, arbitrary custom statistics. Free-text
  `report.notes` can state what the task asked for but this pipeline did not compute.
- **Sampling/units:** the pipeline describes the rows it is given; it does not infer a sampling
  frame, population, or unit conversion. Put such context in `report.context` and limitations.
- **Sensitive data:** everything runs locally on the supplied files; no network calls, no uploads,
  no credentials in plans or outputs.

## Quick reference

```sh
python -B /skills/weekly-skill/scripts/run_pipeline.py --help
python -B /skills/weekly-skill/scripts/run_pipeline.py --self-test
python -B /skills/weekly-skill/scripts/run_pipeline.py --inspect --case /input/case.json
python -B /skills/weekly-skill/scripts/run_pipeline.py --case /input/case.json --plan /app/work/plan.json --out /app/output --work /app/work
python -B /skills/weekly-skill/scripts/run_pipeline.py --case /input/case.json --plan /app/work/plan.json --out /app/output --work /app/work --resume
python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --allow-unverified
```

`examples/minimal_example.md` is a complete synthetic walk-through (data, plan, command, real
output excerpt, contract check, resume). It is labelled synthetic and is not an official case or a
formal answer. `--self-test` runs the built-in synthetic checks in a private scratch directory and
writes nothing into the skill directory.

**Budget tip:** read the case and `--inspect` once, write the plan carefully in one pass, run the
pipeline, fix only reported root causes with `--resume`, verify the contract, then answer. Avoid
re-running from scratch or writing ad-hoc analysis code beside this ledger: if the stated methods
cannot answer the task, say so instead of improvising an untraceable number.

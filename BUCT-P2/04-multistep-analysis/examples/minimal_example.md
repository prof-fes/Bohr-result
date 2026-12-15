# Minimal example — synthetic, not an official case

> **Synthetic example.** Every number, row, group and value below was invented for this
> walk-through. It is **not** an organiser fixed case, **not** a prepared answer, and **not**
> evidence about any benchmark score. No official case data or formal answer is included in this
> skill. The example only shows the interface and the full chain: input → plan → run → report →
> contract check → resume.

The run shown below was executed locally with the submitted `scripts/run_pipeline.py`
(Python 3.13.5, Windows, no matplotlib installed; the figure therefore uses the built-in SVG
backend). Local absolute paths in the excerpt are from that run; at evaluation time the same
arguments are `/input/case.json`, `/app/work/...` and `/app/output/...` (see `SKILL.md`).

## 1. Synthetic input (`growth_synthetic.csv`, 18 data rows)

Two groups (`control`, `treated`), a `baseline` covariate, and a `response` measurement. The table
deliberately contains one exact duplicate row, one missing response and one strong outlier so the
cleaning audit is visible.

```csv
sample_id,group,baseline,response
S01,control,10.1,10.2
S02,control,9.8,11.1
S03,control,10.4,9.8
S04,control,10.2,10.5
S05,control,9.9,11.4
S06,control,10.3,10.9
S07,control,10.0,10.1
S08,control,10.1,9.5
S09,treated,10.0,12.4
S10,treated,10.3,13.1
S11,treated,9.9,12.8
S12,treated,10.2,11.9
S13,treated,10.1,13.5
S14,treated,10.4,12.2
S15,treated,10.0,17.5
S16,treated,10.2,12.6
S17,treated,10.3,
S04,control,10.2,10.5
```

## 2. Synthetic case stub (`example_case.json`) — exercises `output_contract`

```json
{
  "case_id": "synthetic-growth-demo",
  "title": "Synthetic demo case (not an official case)",
  "output_contract": {
    "required": [
      "case_id", "status", "summary", "main_result", "cleaned_table", "report",
      "stage_ledger", "evidence", "artifacts", "uncertainty", "limitations",
      "changes", "sources", "rules", "cleaning_steps"
    ]
  },
  "notes": "Synthetic interface demo; do not confuse with the organiser fixed cases."
}
```

`main_result` is auto-aliased to `statistics`; `cleaning_steps` is supplied by the explicit plan
binding `"cleaning_steps": "cleaning.steps"`; the other names already exist in `result.json`.
Bindings only copy real computed content — no value is invented.

## 3. Explicit plan (`growth_plan.json`)

`input.path` resolves relative to the plan file's directory. Cleaning steps are ordered and
explicit: drop exact duplicates, drop rows missing the response, then flag (not drop) IQR
outliers; other caveats are carried into the report.

```json
{
  "schema_version": "1.0",
  "notes": "Synthetic demo data (18 rows) created for self-testing/illustration only; not an official case and not a formal answer.",
  "case_id": "synthetic-growth-demo",
  "input": {"path": "growth_synthetic.csv", "format": "csv", "encoding": "utf-8-sig"},
  "fields": {
    "rename": {"response": "response_score"},
    "required": ["group", "baseline", "response_score"],
    "numeric": ["baseline", "response_score"],
    "categorical": ["group"]
  },
  "cleaning": {
    "missing_tokens": ["", "NA", "N/A"],
    "invalid_numeric": "fail",
    "steps": [
      {"id": "drop_exact_duplicates", "type": "duplicates", "mode": "exact", "action": "drop", "keep": "first"},
      {"id": "drop_missing_response", "type": "missing", "columns": ["response_score"], "action": "drop"},
      {"id": "flag_iqr_outliers", "type": "outliers", "columns": ["response_score"], "method": "iqr", "k": 1.5, "action": "flag"}
    ]
  },
  "analysis": {
    "alpha": 0.05,
    "descriptive": {"columns": "all_numeric"},
    "group_comparison": [
      {"id": "response_by_group", "measure": "response_score", "group_by": "group", "method": "auto"},
      {"id": "baseline_by_group", "measure": "baseline", "group_by": "group", "method": "auto"}
    ],
    "correlations": [
      {"id": "baseline_response", "x": "baseline", "y": "response_score", "method": "pearson"}
    ]
  },
  "figure": {
    "kind": "bar_mean_sd", "group_by": "group", "measure": "response_score",
    "title": "Synthetic growth response by group", "ylabel": "response score (a.u.)",
    "format": "auto"
  },
  "report": {
    "title": "Synthetic growth example — traceable analysis report",
    "context": "Synthetic demo data created for self-testing/illustration only; not an official case, not a formal answer, and not a benchmark result.",
    "notes": ["All values in this example are synthetic."]
  },
  "output": {"contract_bindings": {"cleaning_steps": "cleaning.steps"}}
}
```

## 4. Commands

Local verification used the submission-relative script path; at evaluation time use the installed
skill path `/skills/weekly-skill/scripts/...` (see `SKILL.md`). In the runtime layout the two
commands are:

```sh
python -B /skills/weekly-skill/scripts/run_pipeline.py --case /input/case.json --plan /app/work/plan.json --out /app/output --work /app/work
python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --allow-unverified
```

(For this synthetic walk-through, `--input` is not needed because `input.path` is in the plan; the
case JSON is the synthetic stub above, not `/input/case.json`.)

## 5. Actual output (from the local synthetic run)

`result.json` → `status: "partial"`; `case_id: "synthetic-growth-demo"`; `contract_check.status:
"pass"`. Console summary:

```text
pipeline status: partial
case_id: synthetic-growth-demo
stages: import=ok field_check=ok clean=degraded analysis=ok figure=ok report=degraded
status_reason: clean: 1 row(s) retained with flags (outlier/duplicate/missing/invalid)
contract: pass
self_check: PASS (126 numeric claims; independent recompute pass)
```

Why `partial` and not `success`: the IQR rule **flagged** row 15 (`17.5`) as an outlier and the
task's rule was to keep it flagged (not drop it); the report says so and includes it in the
analysis. Cleaning dropped row 17 (missing response) and row 18 (exact duplicate of row 4), two
explicit rules. This is an honest partial result; nothing was silently deleted.

Report excerpt (actual local output; `…` marks elided rows):

```markdown
# Synthetic growth example — traceable analysis report

**Case ID:** `synthetic-growth-demo`
**Pipeline status:** **partial**

## 3. Cleaning and explicit rules

Rows: **18 → 16** (removed 2); flagged rows retained: 1; rows containing imputed values: 0; invalid numerics nullified: 0.

| # | Rule id | Type | Rows in | Rows out | Removed | Affected | Status |
|---|---|---|---|---|---|---|---|
| 0 | `coerce_numeric` | normalize | 18 | 18 | 0 | 0 | applied |
| 1 | `drop_exact_duplicates` | duplicates | 18 | 17 | 1 | 1 | applied |
| 2 | `drop_missing_response` | missing | 17 | 16 | 1 | 1 | applied |
| 3 | `flag_iqr_outliers` | outliers | 16 | 16 | 0 | 1 | applied |

## 4. Analysis

### 4.1 Descriptive statistics

| Column | Status | n | Missing | Mean | SD | Min | Q1 | Median | Q3 | Max |
|---|---|---|---|---|---|---|---|---|---|---|
| `baseline` | ok | 16 | 0 | 10.1188 | 0.1797 | 9.8000 | 10.0000 | 10.1000 | 10.2250 | 10.4000 |
| `response_score` | ok | 16 | 0 | 11.8438 | 1.9511 | 9.5000 | 10.4250 | 11.6500 | 12.6500 | 17.5000 |

#### 4.2.1 `response_by_group` — response_score by group

- Requested method: `auto`; method used: `welch_t`; status: **ok**.
- Method selection: auto: exactly two groups -> Welch t-test (does not assume equal variances).

| Group | n | Mean | SD | Median | Min | Max |
|---|---|---|---|---|---|---|
| `control` | 8 | 10.4375 | 0.6589 | 10.3500 | 9.5000 | 11.4000 |
| `treated` | 8 | 13.2500 | 1.7897 | 12.7000 | 11.9000 | 17.5000 |

**Test result — `welch_t`**

- Statistic: t(8.86) = -4.1713, two-sided p = 0.0025.
- Mean difference (group_a_minus_group_b (control - treated)): -2.8125 (SE 0.6743); CI at level 1−alpha = 0.95: [-4.3414, -1.2836].
- Effect size: Cohen's d (pooled SD) = -2.0856.
- **Reading:** At alpha = 0.05, the two-sided p-value is below the threshold, so the null hypothesis of equal means (Welch t-test) is rejected at this level. This is statistical evidence of a difference in the analysed sample, not proof of causation.

## 5. Figure

**Figure:** `artifacts/04_figure.svg` (svg, backend `stdlib-svg`, 4039 bytes, …).
**Caption:** Bar chart of mean response_score by group; error bars are ±1 sample SD (n−1 denominator); n is shown per group.

| Group | n | Mean (bar height) | SD (error bar ±1 SD) |
|---|---|---|---|
| `control` | 8 | 10.4375 | 0.6589 |
| `treated` | 8 | 13.2500 | 1.7897 |

## 7. Reproducibility and self-check

**Report self-check:** **PASS** — 126 numeric claim(s) (from 126 unique result pointer(s)) were rendered by pointer lookup, re-resolved against the result object and found verbatim in this report; independent recompute from `artifacts/02_cleaned_table.csv` **pass** (133 numeric fields; 2 descriptive, 2 group comparison(s), 1 correlation(s), 1 figure; 0 mismatch(es)).
```

`verify_contract.py` on this synthetic result:

```json
{"status": "pass", "case_id": "synthetic-growth-demo", "contract_status": "pass", "checked_files": 73, "errors": [], "warnings": []}
```

Output directory (all under `/app/output` at runtime; local copy under `work/task-04/examples/example_out`):

```text
result.json                     66.5 KB  machine-readable result + contract_check
report.md                       12.3 KB  report rendered from result.json
stage_ledger.json               19.3 KB  six stages: hashes, rows, rules, status, reasons
artifacts/00_source_snapshot.csv          byte-identical raw snapshot
artifacts/00_import_rows.json / 00_import_profile.json
artifacts/01_field_check.json             rename map, required/numeric/categorical, type errors
artifacts/02_cleaning_log.json / 02_cleaned_rows.json / 02_cleaned_table.csv
artifacts/02_removed_rows.csv / 02_flagged_rows.csv
artifacts/03_statistics.json              descriptive + tests + correlations + assumptions
artifacts/04_figure_spec.json / 04_figure.svg
artifacts/05_report_consistency.json     126 claims + recompute checks + mismatches
artifacts/run_manifest.json               versions, plan digest, fingerprints, backend probe
```

## 6. Resume in one step

Delete `report.md` and `work/checkpoints/05_report.json`, then rerun the same command with
`--resume`. Actual local result (see `work/task-04/evidence/02_cohorts_resume_report.log` and its
summary for the 3-cohort self-test fixture; the same mechanism applies here):

- `import`, `field_check`, `clean`, `analysis`, `figure` are reused (`reused: true`);
  `report` is re-rendered; the numeric values are unchanged and the self-check passes again.
- If instead `artifacts/02_cleaned_table.csv` is edited by hand, the `clean` checkpoint's output
  hash no longer matches, `clean` is recomputed (restoring the original bytes from the raw
  snapshot), and the consistency check passes again. A changed input or cleaning rule changes the
  fingerprint chain and reruns all affected stages; a report-only change reruns only `report`.

## 7. What this example does **not** show

- It is not an official case, not a formal answer, and says nothing about benchmark scores or
  whiteboard gains; the organiser's fixed cases were not available locally.
- The machine had no matplotlib, so the PNG backend was not exercised here; `format: "auto"`
  produced the built-in SVG. The built-in self-test checks both branches: real PNG when
  matplotlib works, honest `unavailable` (no placeholder file) when `format: "png"` is requested
  without matplotlib.
- The example uses a synthetic case stub. The real runtime contract is whatever
  `/input/case.json` declares; bindings/aliases and the `verify_contract.py` gate are the same.

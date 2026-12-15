# Synthetic minimal example (illustrative only, not a formal case)

Everything below is **synthetic** and exists only to show the interface and a complete
flow. It is **not** a hidden-case answer, is not pre-generated for any official case, and
must not be copied into a case result. Real cases must be run on the actual `/input` files.

## Synthetic input

`/app/work/example/example.csv`:

```csv
group,x,y
A,1.0,2.1
A,1.5,2.9
A,2.0,3.8
A,2.5,4.2
A,3.0,5.1
A,3.5,5.8
B,4.0,6.2
B,4.5,7.1
B,5.0,7.6
B,5.5,8.4
B,6.0,9.0
B,6.5,9.8
```

`/app/work/example/task.md`:

```text
Using example.csv, draw a scatter plot of y versus x coloured by group with an OLS
regression line and 95% confidence band, and a box plot of y by group. State the
regression equation, R² and n, and label units as 'unit not stated' because none are given.
```

`/app/work/example/case.json`:

```json
{
  "case_id": "synthetic-example-001",
  "tables": ["example.csv"],
  "output_contract": {
    "type": "object",
    "required": ["case_id", "status", "figures", "figure_paths", "caption", "summary", "data_summary", "sources", "uncertainty"],
    "properties": {
      "case_id": {"type": "string"},
      "status": {"type": "string", "enum": ["ok", "partial", "failed"]},
      "figures": {"type": "array", "items": {"type": "string"}},
      "figure_paths": {"type": "array", "items": {"type": "string"}},
      "caption": {"type": "string"},
      "summary": {"type": "string"},
      "data_summary": {"type": "object"},
      "sources": {"type": "array"},
      "uncertainty": {"type": "array"}
    }
  }
}
```

## Invocation

```sh
python -B /skills/weekly-skill/scripts/plot_case.py --case /app/work/example/case.json --workdir /app/work --outdir /app/output --formats svg,png
python -B /skills/weekly-skill/scripts/verify_contract.py --case /app/work/example/case.json --result /app/output/result.json --json
```

(`/app/work/example/case.json` is only this example's input path; official cases use
`/input/case.json`.)

## Illustrative output (from a real local run on the synthetic files above)

The script prints a summary like this — **example output, not a benchmark score**:

```text
plot_case v1.0.0 | case_id=synthetic-example-001 | rows=12 cols=3 | figures=2 | status=ok
  F01 [A] scatter: svg=figures/F01_scatter.svg, png=figures/F01_scatter.png
  F02 [B] box: svg=figures/F02_box.svg, png=figures/F02_box.png
  checks: data 14/14, layout 6/6, contract=pass, missing_formats=none, skipped=0
```

Result files (relative to `/app/output`): `result.json`, `result_full.json`,
`contract_check.json`, `captions.md`, `data_summary.md`, `figure_specs.json`,
`figure_manifest.json`, `figures/F01_scatter.svg|png`, `figures/F02_box.svg|png`,
`data/F01_scatter_data.csv`, `data/F01_scatter_fit.csv`, `data/F02_box_data.csv`,
`data/F02_box_summary.csv`, `code/reproduce_F01_scatter.py`, `code/reproduce_F02_box.py`.

Verifier output for this example:

```json
{"status": "pass", "case_id": "synthetic-example-001", "contract_status": "pass", "checked_files": 24, "errors": [], "warnings": []}
```

Because the synthetic `task.md` explicitly asks for the chart types, the planner selects
`scatter` and `box` in that order (not an automatic choice). The scatter figure encodes
group by colour **and** marker shape, fits one OLS line + 95% mean-response band per group
(6 rows each), writes the fit grid to `data/F01_scatter_fit.csv`, and prints `x (unit not
stated)` / `y (unit not stated)` because no unit is supplied. The box figure draws
Tukey 1.5×IQR boxes for `y` by group with all 12 points overlaid; its caption includes
group n, ANOVA/Kruskal–Wallis results and the unit caveat. The two figures' captions are
generated from the same statistics that are written to `result.json`; the plotted values
are in `data/*.csv`. Actual values depend on the input table and must be recomputed for
every real case.

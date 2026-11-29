# Output schema

Every run writes `result.json` plus the artifacts it lists.  The JSON is the
machine contract; `compile_report.md` is the same information for a human.

## Top level

| field | type | meaning |
|---|---|---|
| `skill` / `skill_version` | string | `texwright` / `2.0.0` |
| `case_id` | string | copied from `case.json` (or the directory name) |
| `status` | `ok` / `partial` / `failed` | see METHOD §7 |
| `status_reasons` | string[] | why it is not `ok`; empty exactly when `ok` |
| `mode` | `repair` / `compose` | which path ran |
| `input` | object | `path`, `case_dir`, `declared`, `missing_declared`, `materials`, `contract_fields` |
| `deliverable` | object | `main_file`, `sha256`, `editable`, `format`, `pdf` |
| `artifacts` | object[] | `path`, `role`, `bytes`, `sha256` for every shipped file |
| `build` | object | engine, driver, distribution, command, passes, rc, pdf, pdf_pages, pdf_sha256, log_bytes, packages_in_log, tex_version, timed_out |
| `toolchain` | object | engine versions, tools, distribution, python |
| `diagnosis` | object | `findings[]`, `root_causes[]`, `compile_errors[]`, `warnings[]`, `overfull_boxes` |
| `changes` | object[] | one row per edited location |
| `checks` | object[] | `C01–C14` with `status` ∈ `pass` / `fail` / `skip` |
| `sources` | object[] | compose mode: `rel`, `line`, `block` per manuscript block |
| `gaps` | object[] | `what`, `where`, `why`, `needs` |
| `uncertainty` | object | counts that say how much is still unproven |
| `reproduce` | object | command, passes, environment variables, requirements |
| `contract` | object | routing table (`routes`) plus the resolved values |
| `output_contract` | object | `fields`, `satisfied`, `missing`, `empty`, `routes` |
| `inventory` | object | documentclass, packages, labels, citations, graphics, tables, bib files, tex files |
| *(case fields)* | any | one top-level key per name in `output_contract.fields` |

## `changes[]`

```json
{
  "n": 1,
  "round": 1,
  "action": "close_braces",
  "where": "main.tex:5",
  "before": "(unclosed groups on lines [5])",
  "after": "insert '}' at the end of each opening line",
  "reason": "scanner proves the group never closes",
  "risk": "low",
  "confidence": "high",
  "source": "static_preflight",
  "applied": true
}
```

`risk` is `low` for proved structural edits, `medium` for bounded guesses
(math wrapping, template placeholders, figure placeholders), and `high` is
never produced because semantic repairs are not implemented.

## `checks[]`

```json
{"id": "C02", "name": "delivered source is byte-identical to the compiled source",
 "status": "pass", "detail": "sha256 1cbdf73c5e73 vs 1cbdf73c5e73", "evidence": []}
```

`skip` always carries a reason.  `fail` is allowed in a `partial` run and is
what makes the status `partial`.

## `build.passes[]`

```json
{"index": 1, "tool": "latexmk", "rc": 0, "seconds": 0.67, "pages": null,
 "command": "latexmk -pdf -interaction=nonstopmode -file-line-error ... main.tex"}
```

The command string is exactly what was executed.  `rc`, `seconds` and the
tail of the process output are captured, not reconstructed.

## Compact example

```json
{
  "skill": "texwright",
  "skill_version": "2.0.0",
  "case_id": "example-repair",
  "status": "ok",
  "status_reasons": [],
  "mode": "repair",
  "deliverable": {"main_file": "main.tex", "sha256": "…", "editable": true,
                  "format": "LaTeX source", "pdf": "main.pdf"},
  "build": {
    "engine": "pdflatex", "driver": "latexmk", "distribution": "TeX Live 2026",
    "command": "latexmk -pdf -interaction=nonstopmode -file-line-error -synctex=0 -max-print-line=1000 main.tex",
    "passes": [{"index": 1, "tool": "latexmk", "rc": 0, "seconds": 0.67}],
    "rc": 0, "pdf_pages": 1, "pdf_sha256": "…", "packages_in_log": ["booktabs"]
  },
  "checks": [{"id": "C01", "status": "pass", "detail": "main.tex documentclass=True body=True"}],
  "changes": [{"n": 1, "action": "add_package", "where": "main.tex:0", "risk": "low"}],
  "gaps": [],
  "output_contract": {"fields": ["manuscript_tex", "compiled_pdf"],
                      "satisfied": ["manuscript_tex", "compiled_pdf"],
                      "missing": [], "empty": [], "routes": {"manuscript_tex": "deliverable.main_file"}},
  "manuscript_tex": "main.tex",
  "compiled_pdf": "main.pdf"
}
```

## Status and the contract

A contract field that cannot be routed is `null` and appears in
`output_contract.missing`; the run can still be `ok` for the document itself,
but the missing field is visible to any consumer.  `verify` treats an `ok` run
with a non-empty `missing` list as a failure, so the two files cannot disagree.

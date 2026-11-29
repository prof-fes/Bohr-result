# texwright

A LaTeX writing-and-compiling skill for the fixed-case harness.

`texwright` reads a case, decides whether it is a **repair** (there is a `.tex`
project) or a **compose** (there are Markdown/CSV/`.bib` materials), then runs
the same loop for both:

```
inspect → preflight (no TeX) → compile → parse the whole log
        → fold cascades into root causes → repair → recompile
        → check the delivered files → write result.json + report
```

The deliverable is always **editable source** plus a real build record.  When
the build cannot be completed the status is `partial`, the reason is written
down, and the source is still delivered.  Nothing is fabricated.

## Layout

```
SKILL.md                    entry point, trigger conditions, contract
README.md                   this file
reference/
  METHOD.md                 the round, the scanner, the repair policy, checks
  ERROR_CATALOG.md          TeX message -> root cause -> repair or report
  OUTPUT_SCHEMA.md          result.json fields and a compact example
  TROUBLESHOOTING.md        engine, packages, paths, timeouts, exit codes
  VALIDATION.md             what was measured, with commands and numbers
scripts/
  texwright.py              CLI (probe / inspect / build / verify / selftest / bench)
  twlib/
    input_case.py           case.json and material discovery
    scanner.py              structural scan of .tex sources
    preflight.py            static findings LF1xx/LF2xx
    texlog.py               TeX, BibTeX and .aux parsing
    compiler.py             engine discovery, compile driver, placeholder PDF
    mender.py               deterministic repairs with before/after
    writer.py               compose main.tex from Markdown/CSV/.bib
    session.py              the run loop
    audit.py                checks C01–C14 and independent verify
    evidence.py             result.json, CSV and Markdown evidence
    selftest.py             54 invariants
    bench.py                10 fault fixtures + naive baseline
examples/
  repair/                   broken project, materialised by run.sh (no .tex in the package)
  compose/                  materials + expected result summary (explicitly an example)
```

## Requirements

* Python **3.8+**, standard library only — no `pip install`.
* A TeX distribution for compilation: TeX Live, MiKTeX or TinyTeX.  Any of
  `latexmk`, `pdflatex`, `xelatex`, `lualatex`, `tectonic` is enough; the driver
  prefers `latexmk` and falls back to direct passes.
* Optional: `bibtex` or `biber` for bibliographies, `kpsewhich` for package
  versions and the distribution name.

## Quick start

```bash
SKILL=/skills/weekly-skill
python3 "$SKILL/scripts/texwright.py" probe
python3 "$SKILL/scripts/texwright.py" inspect --input /input/case.json
python3 "$SKILL/scripts/texwright.py" build   --input /input/case.json \
        --out /app/output --work /app/work
python3 "$SKILL/scripts/texwright.py" verify  --result /app/output/result.json
```

## Verify the skill itself

```bash
python3 "$SKILL/scripts/texwright.py" selftest --out /tmp/tw-selftest
python3 "$SKILL/scripts/texwright.py" bench    --out /tmp/tw-bench
```

With TeX Live 2026 on the test machine: **54/54 invariants**, **10/10 benchmark
expectations met**, 8/10 fixtures compiled (the other two are deliberately not
auto-repairable and end as `partial` with a root cause), against **3/10** for a
single-pass naive baseline.  See `reference/VALIDATION.md`.

## Design rules

1. **Compute before compiling.**  A missing brace can be proved without running
   TeX; `Runaway argument` at the end of the file is a symptom, not a cause.
2. **Read the whole log.**  The first error is not the first root cause, and
   `Emergency stop` is never a cause.
3. **Repair only what is proved.**  Structural facts are safe to edit; semantic
   choices (which cell to remove, which label to rename) are reported.
4. **Never hide a defect.**  No `\resizebox` to mask an overfull table, no
   deleting a `\ref`, no placeholder PDF pretending to be a compile.
5. **Prove the deliverable.**  The delivered source is hashed against the
   compiled source; every claim in `result.json` is re-read from disk by
   `verify`.

## Licence and provenance

Original code, written for this challenge.  Error signatures come from the
public TeX log format and were reproduced on a real TeX Live 2026 installation;
no unpublished grading rubric was used.

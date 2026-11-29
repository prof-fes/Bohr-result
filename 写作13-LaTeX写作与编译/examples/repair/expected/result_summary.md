# Expected result (example, not an official case result)

Produced by `python3 run.py` on TeX Live 2026 (Windows).  The numbers below are
from that run; a machine without a TeX engine ends as `partial` with
`no TeX engine on PATH` and still ships `main.tex`.

```
status    ok
engine    pdflatex (TeX Live 2026)
command   latexmk -pdf -interaction=nonstopmode -file-line-error -synctex=0 -max-print-line=1000 main.tex
passes    1
pdf       main.pdf (1 page)
changes   4
  close_braces   main.tex:27   the \textbf group opened on line 27 never closes
  wrap_math      main.tex:22   x_1 in running text
  wrap_math      main.tex:22   y^2 in running text
  add_package    main.tex:0    \bottomrule needs booktabs
checks    13 pass, 0 fail, 1 skip (C09 skipped: no citations)
verify    PASS
```

What to look at in the generated `out/`:

| file | why |
|---|---|
| `main.tex` | the group closes on line 27, so `\section{Discussion}` still exists; the diff shows both edits |
| `main.pdf` | one page |
| `result.json` | `deliverable.sha256` equals the compiled source, `build.passes[0].rc == 0`, `changes[]` has before/after |
| `compile_report.md` | root-cause table plus the reproduce command |
| `fixes.csv` | one row per edit with risk and confidence |

This file is an **example output**, not a hidden test result and not a
platform score.

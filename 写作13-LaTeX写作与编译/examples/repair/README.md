# Example: repair a broken project

A one-command reproduction of the repair path.

```bash
SKILL=/skills/weekly-skill bash run.sh
# or: bash run.sh /tmp/my-work
```

`run.sh` writes the broken `main.tex` (it is not shipped as a `.tex`, because
the submission only allows text resource types), runs `build`, then `verify`.

The generated project has three planted faults:

| fault | what TeX reports | what texwright does |
|---|---|---|
| `\toprule` / `\midrule` / `\bottomrule` used without `booktabs` | `Undefined control sequence` at the first command | adds `\usepackage{booktabs}` before `\begin{document}` |
| `x_1` and `y^2` in running text | `Missing $ inserted` | wraps each simple token in `$...$`, keeps the rest of the line |
| `\textbf{this group never closes` | `Runaway argument`, reported at the end of the file | appends `}` to the line that opened the group, so the following section survives |

Expected: `status: ok`, one compiled page, three recorded changes, all checks
`pass` or `skip`, and `verify` prints `PASS`.  If no TeX engine is installed the
same run ends as `partial` with the reason `no TeX engine on PATH`, and still
delivers `main.tex`, the static findings and the gap list.

Files written under the work directory:

```
out/main.tex            repaired, editable source
out/main.pdf            only if the engine really produced it
out/result.json         contract with build, changes, checks, gaps
out/compile_report.md   human report
out/fixes.csv           before/after for each edit
out/checks.csv          C01–C14
out/build.log           the compiler's own log
```

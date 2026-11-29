# Validation

Everything here was run on the machine that produced this submission.  Commands
are copy-pasteable; numbers are copied from the run outputs, not estimated.

## Environment

| | |
|---|---|
| OS | Windows 11 |
| Python | 3.13.5 (3.8+ is the supported floor; no syntax newer than 3.8 is used) |
| TeX | TeX Live 2026 (TinyTeX), `pdfTeX 3.141592653-2.6-1.40.29` |
| Tools | `latexmk 4.88`, `bibtex`, `kpsewhich` |
| Package set | TinyTeX base + `booktabs`, `amsmath`, `geometry`, `hyperref`, `natbib`, `caption`, `siunitx`, `multirow`, `cleveref`, `csquotes`, `microtype`, `enumitem`, `titlesec`, `fancyhdr`, `listings`, `threeparttable`, `makecell`, `adjustbox`, `setspace`, `placeins`, `lineno`, `xurl`, `doi` |

One environment finding is worth recording because it changes how the skill
must be invoked: TeX Live installed under a path with non-ASCII characters
cannot find its own `texmf.cnf` (kpathsea resolves `pdflatex.fmt` through the
install prefix).  The tests therefore ran the engine from an ASCII path while
the sources stayed in the project directory.  On the evaluation image
(`/app`, `/skills`, `/usr/local/texlive`) this does not arise; it is documented
in `TROUBLESHOOTING.md` for anyone reproducing the run on Windows.

## 1. Self-test

```bash
python3 scripts/texwright.py selftest --out /tmp/tw-selftest
```

```
selftest: 45/45 invariants passed (TeX engine: latexmk, lualatex, pdflatex, xelatex)
```

Coverage: scanner (brace balance, environment pairing, math state, verbatim,
table shape, labels/refs/cites, CJK), preflight codes, log parsing (both error
formats, cascade flag, overfull, package banners, `.aux`), repair primitives
(add package, close brace, wrap math, placeholder PDF, option removal),
end-to-end repair, compose, no-engine degradation, contract routing, `verify`
positive and negative, and idempotence.

## 2. Fault benchmark against a naive baseline

```bash
python3 scripts/texwright.py bench --out /tmp/tw-bench
```

The naive baseline runs the engine once on the same input and stops at the
first error — what an agent does without a document model.  `skill_compiled`
means `rc == 0` and a PDF exists; `expect` is the status the case is designed to
produce (two fixtures are deliberately not auto-repairable).

| fixture | expect | skill | compiled | naive | fixes | skill s |
|---|---|---|---|---|---|---|
| 01-unclosed-brace | ok | **ok** | yes | failed | 1 | 1.06 |
| 02-missing-package | ok | **ok** | yes | failed | 1 | 1.13 |
| 03-text-mode-script | ok | **ok** | yes | failed | 2 | 0.88 |
| 04-table-columns | partial | **partial** | no | failed | 0 | 0.89 |
| 05-missing-figure | partial | **partial** | yes | failed | 1 | 1.21 |
| 06-refs-and-labels | partial | **partial** | yes | compiled | 0 | 1.06 |
| 07-clean | ok | **ok** | yes | compiled | 0 | 1.08 |
| 08-cjk-pdftex | partial | **partial** | no | failed | 0 | 0.91 |
| 09-local-class | ok | **ok** | yes | failed | 1 | 1.43 |
| 10-missing-bib-entry | partial | **partial** | yes | compiled | 0 | 1.58 |

```
expectations met : 10/10
skill compiled   : 8/10
naive compiled   : 3/10
wall time        : skill 11.23 s, naive 1.41 s (10 fixtures)
```

The naive baseline is faster because it fails fast; the comparison that matters
is the compile rate.  The two skill cases that do not compile are the two that
must not be silently "fixed": a table row with more cells than columns (the
author must choose which cell is wrong) and CJK text under pdfLaTeX (needs a
Unicode engine).  Both end `partial` with a root cause and a location.

## 3. Examples

### Repair (`examples/repair`)

```bash
SKILL=. python3 examples/repair/run.py /tmp/tw-example-repair
```

```
status    ok
engine    pdflatex (TeX Live 2026)
passes    1
pdf       main.pdf (1 page)
changes   4
  close_braces  main.tex:27  the \textbf group opened on line 27 never closes
  wrap_math     main.tex:22  x_1 in running text
  wrap_math     main.tex:22  y^2 in running text
  add_package   main.tex:0   \bottomrule needs booktabs
checks    13 pass, 0 fail, 1 skip
verify    PASS
```

The important assertion is not "it compiled": it is that `\section{Discussion}`
still exists after the brace repair.  Appending `}` at the end of the file would
also compile, but would swallow that section — the scanner closes the group on
the line that opened it.

### Compose (`examples/compose`)

```bash
SKILL=. python3 examples/compose/run.py /tmp/tw-example-compose
```

```
status    partial
reason    composed manuscript carries TODO placeholder(s): author
passes    1
pdf       main.pdf (2 pages)
checks    14 pass, 0 fail, 0 skip
verify    PASS
```

`partial` is correct: the materials contain no author name, so the title page
has a TODO and `gaps[]` says so.  The manuscript itself is complete and
compiles; two tables were generated (Markdown pipe table and CSV) and the
citation resolves through BibTeX.

## 4. Harness layout

The skill was installed at a `skills/weekly-skill` directory, the case at
`input/`, and the command run from an unrelated working directory:

```bash
cd /tmp/elsewhere
python3 /path/to/skills/weekly-skill/scripts/texwright.py build \
  --input /path/to/input --out /path/to/output --work /path/to/work
```

```
status    ok
engine    pdflatex (TeX Live 2026)
passes    1
pdf       main.pdf (1 page)
changes   3
checks    13 pass, 0 fail, 1 skip
exit      0
output/   result.json compile_report.md main.tex main.pdf fixes.csv checks.csv ...
```

This proves the skill does not depend on the current directory and does not
need `pip install`.

## 5. Engine fallback without latexmk

The same harness case with `--no-latexmk` (direct engine passes):

```
status    ok
passes    1
pdf       main.pdf (1 page)
exit      0
```

And a bibliography project with the direct driver:

```
passes    5        (pdflatex, bibtex, pdflatex, pdflatex, ...)
pdf       main.pdf (2 pages)
checks    14 pass, 0 fail, 0 skip
```

The driver calls BibTeX/Biber between passes and stops when the log stops asking
for a rerun.

## 6. No-engine degradation

```bash
python3 scripts/texwright.py build --input <case> --out <out> --no-engine
```

```
status    partial
reason    no TeX engine on PATH: static verification only, no PDF was produced
main.tex  delivered
```

No PDF is written, `status_reasons` says why, and the static checks still run.

## 7. What was NOT verified

* Linux/macOS execution.  The code uses `os.path` and `shutil.which` only, but
  the observed runs were on Windows.
* A full TeX Live installation.  The test machine has a deliberately small
  TinyTeX tree; the skill degrades by name (`tlmgr install X`) when a package is
  absent.
* CJK typesetting with `ctex`/`fontspec`.  The CJK fixture stops at a correct
  `partial`; it was not compiled on this machine.
* Beamer, thesis classes and other large templates.  The repair primitives are
  class-agnostic, but no such template was available here.
* The platform's own three fixed cases and its score.  This document reports
  local measurements only; no platform score is claimed.

## 8. Reproducing

```bash
pip install nothing            # standard library only
python3 scripts/texwright.py probe
python3 scripts/texwright.py selftest --out /tmp/tw-selftest
python3 scripts/texwright.py bench    --out /tmp/tw-bench
```

If `probe` finds no engine, install TeX Live (or TinyTeX) and put its `bin`
directory on `PATH`; everything else runs without it.

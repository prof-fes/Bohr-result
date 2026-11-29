# Method

This document explains why the pipeline is shaped the way it is.  The short
version: **compute what TeX would fail on, compile for real, group symptoms into
root causes, repair only what is proved, then re-read the delivered files.**

## 1. Two modes, one contract

| mode | trigger | what happens |
|---|---|---|
| `repair` | the case contains a `.tex` file with `\documentclass` | the project is copied to a build tree, preflighted, compiled, repaired, recompiled |
| `compose` | no document root, but materials exist | Markdown / CSV / `.bib` are structured into `main.tex` with `% src: file:line` per block, then compiled like any project |

Both modes write the same `result.json` contract, so the consumer does not need
to know which path produced the deliverable.

## 2. The round

```
scan project ──► static preflight ──► plan (round 1 only)
      │                                    │
      ▼                                    ▼
   compile ──► parse full log ──► errors? ──► group root causes ──► plan
      │                                                     │
      └────────────── converged? ◄──────────────────────────┘
```

Stopping rule: `rc == 0`, no non-cascade error, and the log asks for no rerun.
A repair is applied at most once per signature, so a wrong repair cannot spin
forever; every round re-scans the patched tree, so a fix that silently failed to
apply is visible instead of being counted as a success.

## 3. Static preflight

The engine only reports the first error, then often dies with `Emergency stop`
which says nothing about the cause.  The scanner therefore builds a structural
model first:

| fact | how it is computed | why it matters |
|---|---|---|
| brace balance | character scan with a stack, skipping comments, `\verb`, verbatim environments | a missing `}` surfaces 40 lines later as `Runaway argument` |
| environment pairing | `\begin` / `\end` stack | an unclosed `table` swallows the rest of the document |
| math state | `$`, `$$`, `\(`, `\[`, math environments, escaped `\$` | `x_1` outside math is `Missing $ inserted`; the same text inside `$...$` is fine |
| table shape | column count from the preamble (`*{n}{}`, `p{}`, `X` included) vs `&` count per row, with `\multicolumn` accounted for | `Extra alignment tab` is reported at the row, not at the table |
| labels / refs / cites | regexes over comment-stripped text with line offsets | dangling `\ref` and unknown `\cite` are warnings that become `??` in the PDF |
| graphics / includes | path resolution against the project root and the including file | a missing figure or `\input` is a hard error |
| packages vs commands | a command→provider table (`\toprule`→booktabs, `\cref`→cleveref, …) | "forgot the package" is the single most common undefined control sequence |
| template fields | `\maketitle` with no `\title`/`\author` | the PDF renders an empty title block |
| encoding | non-ASCII characters, CJK ranges | pdfLaTeX cannot set CJK; the fix is a Unicode engine, not a character hack |

Findings carry `code` (`LF1xx` document, `LF2xx` structure), severity, `file`,
`line`, a one-sentence root cause, and a `fix` only when the repair is
mechanically provable.

## 4. Log reading

* Both message shapes are understood: `main.tex:42: LaTeX Error: ...` (from
  `-file-line-error`) and the classic `! ...` followed by `l.N`.
* The file a message belongs to is resolved from the open-file stack that TeX
  prints as `(file.tex` / `)`.
* `-file-line-error` duplicates the classic pair; identical neighbours are
  deduplicated.
* `Emergency stop`, `Fatal error occurred`, `no output PDF file produced` are
  marked `cascade` and never treated as a cause.
* Package versions come from `Package: <name> <date> <version>` lines, not from
  editing the author's source with `\listfiles` (that would make the delivered
  file differ from the compiled one).

## 5. Repair policy

Three confidence classes decide what may be edited:

| class | examples | action |
|---|---|---|
| structural, proved | unclosed brace, missing package for a used command, class file present in a subdirectory, option the installed package does not define | edit, record before/after |
| probabilistic but bounded | wrapping a simple `x_1` token in `$...$`, TODO placeholder for a required template field | edit, mark `risk: medium`, record a gap for the author |
| semantic | duplicate label meaning, a table row with the wrong number of cells, a metric that contradicts the text | **never** edit; report with location |

Repairs that hide the problem (`\resizebox` to mask an overfull table, deleting
a `\ref` to silence a warning, merging cells to fix a column count) are not
implemented on purpose.  They turn a visible defect into an invisible one.

## 6. The checks

`C01–C14` are machine-decidable and run after the deliverables are staged:

| id | question |
|---|---|
| C01 | is the delivered main file a complete LaTeX document? |
| C02 | is the delivered source byte-identical to the compiled source? |
| C03 | did the engine exit 0 and produce a PDF? |
| C04 | does the PDF have at least one page and a valid header? |
| C05 | does the final log have no non-cascade error? |
| C06 | are all `\ref` / `\cite` resolved in the final log? |
| C07 | are labels unique and references resolvable? |
| C08 | does every table row match its column preamble? |
| C09 | does every citation key exist in the bibliography? |
| C10 | are there script characters outside math mode? |
| C11 | are `\title` / `\author` present when `\maketitle` is used? |
| C12 | does every finding name a file and line? |
| C13 | are engine, command and pass count recorded? |
| C14 | does every artifact listed in `result.json` exist? |

A check that cannot be evaluated (no engine, no bibliography) returns `skip`
with a reason; it is never turned into `pass`.

## 7. Status semantics

| status | meaning |
|---|---|
| `ok` | compiled, PDF present, no non-cascade error, no unresolved ref/cite, no error-level finding, checks pass or skip |
| `partial` | an honest deliverable exists but one of the conditions above failed; `status_reasons` lists which |
| `failed` | no deliverable source at all |

`partial` is never a euphemism for "did not try": it always ships the source,
the diagnosis, the checks and the gap list.

## 8. Contract routing

The case declares `output_contract.fields`.  Each name is routed by keyword to a
real artefact:

| keyword in field name | value |
|---|---|
| manuscript, latex, tex, source_tex, main_tex | `deliverable.main_file` |
| pdf, compiled | `main.pdf` |
| report, diagnos, error, explain | `compile_report.md` |
| change, diff, fix, edit | `changes[]` |
| bib, reference, citation | `.bib` files |
| check, verif, quality | checks summary |
| gap, uncertainty, limitation, risk | gaps |
| reproduc, version, command, pass | `reproduce` block |
| figure, table, equation | inventory of floats |
| status, summary, result | status object |
| template, class, style | document class record |

Unroutable names are written as `null` and listed in `output_contract.missing`.
No field is ever filled with plausible prose.

## 9. Why a naive loop is not enough

The baseline in `bench` runs the engine once on the same input.  It compiles
3 of 10 fault fixtures.  The difference is not typesetting quality; it is that a
single pass (a) stops at the first error, (b) has no model of the document to
know where a brace really opened, and (c) cannot tell a cascade from a cause.
The round above is what turns those three failures into one reproducible run.

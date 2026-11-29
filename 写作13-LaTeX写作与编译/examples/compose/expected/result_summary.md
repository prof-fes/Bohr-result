# Expected result (example, not an official case result)

Produced by `python3 run.py` on TeX Live 2026 (Windows).

```
status    partial
reason    composed manuscript carries TODO placeholder(s): author
engine    pdflatex (TeX Live 2026)
command   latexmk -pdf -interaction=nonstopmode -file-line-error -synctex=0 -max-print-line=1000 main.tex
passes    1
pdf       main.pdf (2 pages)
changes   0 (nothing in the materials was edited)
checks    14 pass, 0 fail, 0 skip
verify    PASS
```

`partial` is the honest status: the materials name no author, so the title page
carries `TODO: author information` and `gaps[]` lists "作者信息".  Everything
else is final: the manuscript compiles, the bibliography resolves, every block
keeps a `% src:` comment.

Generated `main.tex` (trimmed):

```latex
\documentclass[11pt]{article}
...
\title{Accuracy of the proposed reader}
\author{TODO: author information}
\begin{document}
\maketitle

% src: notes.md:1
\section{Accuracy of the proposed reader}

% src: notes.md:3
We compare the proposed reader with two baselines \citep{knuth1984}...

% src: notes.md:15
\begin{table}[htbp]
  \centering
  \caption{...}
  \begin{tabular}{lrr}
  \toprule
  model & accuracy & delta \\
...
\bibliography{refs}
\end{document}
```

The pipe table from Markdown and the CSV table both become booktabs tables with
numeric columns right-aligned; the `.bib` is copied next to `main.tex` and
compiled by BibTeX.  This file is an **example output**, not an official case
result.

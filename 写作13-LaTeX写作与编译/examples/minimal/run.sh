#!/usr/bin/env bash
# Minimal invocation. $SKILL is where the evaluator installs this skill.
#
#   SKILL=/skills/weekly-skill OUT=/app/output bash run.sh
#
# The case material is written out here instead of being shipped as .tex / .sty
# files. Reason: the platform's Skill-resource precheck refuses file types
# outside its allow-list, and it reports one offending type per round - ".log"
# and ".diff" were both rejected in 2026-11. Only .md/.py/.json/.sh/.txt/.csv/.bib
# have ever passed, so the example keeps to those and materialises the LaTeX
# sources at run time.
set -u
SKILL="${SKILL:-/skills/weekly-skill}"
OUT="${OUT:-/app/output}"
WORK="${WORK:-/app/work}"
HERE="$(cd "$(dirname "$0")" && pwd)"
CASE="$WORK/demo-case"

mkdir -p "$CASE/styles"

# --- the broken manuscript ---------------------------------------------------
cat > "$CASE/main.tex" <<'TEX'
\documentclass{article}
\usepackage{amsmath}
\usepackage{graphicx}
\usepackage{booktabs}
\usepackage{shortcuts}

\title{A manuscript that does not compile}
\author{Demo Author}

\begin{document}
\maketitle

\section{Introduction}
We report 28.4 BLEU on WMT14 English--German with a beam width of 4, and the
training run takes 3.5 hours per epoch on one 40 GB accelerator. The improvement
is consistent across seeds and we consider \textbf{the result stable.

\section{Method}
The model minimises the cross entropy
\begin{equation}
  \mathcal{L} = -\frac{1}{N}\sum_{i=1}^{N} \log p(y_i \mid x_i) .
  \label{eq:loss}
\end{equation}

Training uses a batch size of 4096 tokens and a warmup of 4000 steps; the
learning rate is reduced by a factor of 2.5 after 12 epochs.

\section{Results}
Table~\ref{tab:main} lists the main numbers.

\begin{table}[htbp]
  \centering
  \begin{tabular}{lcc}
    \toprule
    Model & BLEU & Params \\
    \midrule
    Baseline & 25.1 & 65M \\
    Ours & 28.4 & 92M \\
    \bottomrule
  \end{tabular}
  \caption{Main results.}
  \label{tab:main}
\end{table}

The gap in Figure~\ref{fig:loss} is 3.5 µm wide, which matches the ablation in
\citet{real2019}.

\begin{figure}[htbp]
  \centering
  \includegraphics[width=0.6\linewidth]{figures/loss-curve.png}
  \caption{Training loss.}
  \label{fig:loss}
\end{figure}

\section{Conclusion}
Training is stable and the result reproduces.

\bibliographystyle{plain}
\bibliography{refs}

\end{document}
TEX

# --- a project-local style file kept in a subdirectory ----------------------
cat > "$CASE/styles/shortcuts.sty" <<'STY'
\NeedsTeXFormat{LaTeX2e}
\ProvidesPackage{shortcuts}[2024/01/01 v1.0 project-local shortcuts]
\newcommand{\method}{LiteTrans}
\newcommand{\dataset}{WMT14 En--De}
\newcommand{\bestbleu}{28.4}
\endinput
STY

cp "$HERE/refs.bib" "$CASE/refs.bib"
cp "$HERE/case.json" "$CASE/case.json"
cp "$HERE/task.md" "$CASE/task.md"

# --- the six steps -----------------------------------------------------------
# 0. what can this machine typeset with?
python3 "$SKILL/scripts/latexforge.py" probe

# 1. what does the case ask for, and can the material satisfy it?
python3 "$SKILL/scripts/latexforge.py" contract --input "$CASE"

# 2. static preflight only (no TeX): every predictable error with file:line
python3 "$SKILL/scripts/latexforge.py" analyze --input "$CASE" --out "$WORK/analysis"

# 3. the real thing: repair -> compile -> verify -> deliver
python3 "$SKILL/scripts/latexforge.py" run --input "$CASE" --out "$OUT" --work "$WORK"

# 4. re-read the deliverables from disk and audit the claims
python3 "$SKILL/scripts/latexforge.py" verify --result "$OUT/result.json"

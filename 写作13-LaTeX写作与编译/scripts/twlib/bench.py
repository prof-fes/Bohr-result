"""Fault benchmark and fair baseline comparison.

Each case is a small project with one (or two) planted faults.  The skill runs
the full loop; the naive baseline runs the engine once on the same input and
stops there, which is what an agent does when it reads only the first error.

The numbers printed here are measured in this process: exit codes from the
engine, page counts from the log, wall time from the clock.  They are evidence
for the "usage gain" section of the report, not decoration.
"""

from __future__ import annotations

import json
import os
import shutil
import time

from . import compiler, scanner, session

CASES = [
    {
        "name": "01-unclosed-brace",
        "expect": "ok",
        "why": "one \\textbf{} group is never closed; TeX reports it at the end of the file",
        "files": {"main.tex": r"""\documentclass{article}
\begin{document}
\section{Intro}
We write \textbf{bold text
and the paragraph continues.

The next section must survive the repair.
\section{Still here}
\end{document}
"""},
    },
    {
        "name": "02-missing-package",
        "expect": "ok",
        "why": "booktabs commands are used but the package is not loaded",
        "files": {"main.tex": r"""\documentclass{article}
\begin{document}
\begin{table}[ht]
\caption{Numbers}
\begin{tabular}{lc}
\toprule
name & value \\
\midrule
alpha & 1 \\
\bottomrule
\end{tabular}
\end{table}
\end{document}
"""},
    },
    {
        "name": "03-text-mode-script",
        "expect": "ok",
        "why": "x_1 and y^2 are written outside math mode",
        "files": {"main.tex": r"""\documentclass{article}
\begin{document}
We measured x_1 and y^2 in the same run.
\end{document}
"""},
    },
    {
        "name": "04-table-columns",
        "expect": "partial",
        "why": "a row has three cells in a two-column table; only the author can decide what to drop",
        "files": {"main.tex": r"""\documentclass{article}
\usepackage{booktabs}
\begin{document}
\begin{table}[ht]
\caption{Broken}
\begin{tabular}{lc}
\toprule
a & 1 & 2 \\
\bottomrule
\end{tabular}
\end{table}
\end{document}
"""},
    },
    {
        "name": "05-missing-figure",
        "expect": "partial",
        "why": "the referenced figure is not in the materials",
        "files": {"main.tex": r"""\documentclass{article}
\usepackage{graphicx}
\begin{document}
\begin{figure}[ht]
\centering
\includegraphics[width=0.6\textwidth]{figures/loss-curve}
\caption{Training loss}
\end{figure}
\end{document}
"""},
    },
    {
        "name": "06-refs-and-labels",
        "expect": "partial",
        "why": "one label is defined twice and one \\ref points nowhere",
        "files": {"main.tex": r"""\documentclass{article}
\begin{document}
\section{One}\label{sec:one}
See Section~\ref{sec:two}.
\section{Two}\label{sec:one}
\end{document}
"""},
    },
    {
        "name": "07-clean",
        "expect": "ok",
        "why": "already correct; the skill must not touch it",
        "files": {"main.tex": r"""\documentclass{article}
\usepackage{booktabs}
\begin{document}
\section{Clean}
Text with a reference to Table~\ref{tab:a}.
\begin{table}[ht]
\caption{A}\label{tab:a}
\begin{tabular}{lc}
\toprule
a & 1 \\
\bottomrule
\end{tabular}
\end{table}
\end{document}
"""},
    },
    {
        "name": "08-cjk-pdftex",
        "expect": "partial",
        "why": "Chinese text under pdfLaTeX needs a Unicode engine; the skill reports it instead of mangling the text",
        "files": {"main.tex": "\\documentclass{article}\n\\begin{document}\n"
                              "This paragraph contains 中文 characters.\n"
                              "\\end{document}\n"},
    },
    {
        "name": "09-local-class",
        "expect": "ok",
        "why": "the class file lives in a subdirectory, not next to the main file",
        "files": {"main.tex": r"""\documentclass{localstyle}
\begin{document}
\section{Local class}
Body text.
\end{document}
""", "styles/localstyle.cls": r"""\NeedsTeXFormat{LaTeX2e}
\ProvidesClass{localstyle}[2026/01/01 v1 local]
\LoadClass{article}
"""},
    },
    {
        "name": "10-missing-bib-entry",
        "expect": "partial",
        "why": "the text cites a key the bibliography does not define",
        "files": {"main.tex": r"""\documentclass{article}
\usepackage{natbib}
\begin{document}
Prior work~\citep{knuth1984} and \citep{missing2020}.
\bibliographystyle{plainnat}
\bibliography{refs}
\end{document}
""", "refs.bib": "@article{knuth1984, author={D. Knuth}, title={Literate Programming}, "
                        "journal={The Computer Journal}, year={1984}}\n"},
    },
]


def _write_case(root, case):
    if os.path.isdir(root):
        shutil.rmtree(root)
    for rel, text in case["files"].items():
        full = os.path.join(root, rel)
        os.makedirs(os.path.dirname(full) or root, exist_ok=True)
        scanner.write_text(full, text)
    scanner.write_text(os.path.join(root, "case.json"), json.dumps({
        "case_id": case["name"], "task": case["why"],
        "inputs": sorted(case["files"]),
    }, ensure_ascii=False, indent=1))


def _naive(case_root, out_root, tex):
    """One engine run, no repair: the baseline an agent gets without the skill."""
    build = os.path.join(out_root, "naive-build")
    if os.path.isdir(build):
        shutil.rmtree(build)
    compiler.copy_tree(case_root, build)
    project = scanner.scan_project(build, "main.tex")
    engine, _ = compiler.choose_engine(
        tex, (project.documentclass or {}).get("name"),
        [p["name"] for p in project.packages])
    t0 = time.time()
    if not engine:
        return "no_engine", False, round(time.time() - t0, 2)
    record = compiler.build(build, "main.tex", engine,
                            {"max_passes": 1, "latexmk": False, "timeout": 120})
    ok = record.get("rc") == 0 and bool(record.get("pdf"))
    return ("compiled" if ok else "failed"), ok, round(time.time() - t0, 2)


def run(out_dir, opts=None):
    opts = opts or {}
    tex = compiler.probe(opts.get("tex_dirs"))
    os.makedirs(out_dir, exist_ok=True)
    rows = []
    skill_compiled = naive_compiled = met = 0
    skill_seconds = naive_seconds = 0.0
    for case in CASES:
        base = os.path.join(out_dir, "cases", case["name"])
        _write_case(base, case)
        out = os.path.join(out_dir, "runs", case["name"], "out")
        work = os.path.join(out_dir, "runs", case["name"], "work")
        t0 = time.time()
        ctx = session.run(base, out, work, {"timeout": 120})
        elapsed = round(time.time() - t0, 2)
        status = ctx.get("status")
        compiled = bool((ctx.get("build") or {}).get("rc") == 0 and
                        (ctx.get("build") or {}).get("pdf"))
        naive_status, naive_ok, naive_elapsed = _naive(base, out, tex)
        skill_seconds += elapsed
        naive_seconds += naive_elapsed
        skill_compiled += 1 if compiled else 0
        naive_compiled += 1 if naive_ok else 0
        expectation_met = status == case["expect"]
        met += 1 if expectation_met else 0
        rows.append({
            "case": case["name"], "expected": case["expect"], "why": case["why"],
            "skill_status": status, "skill_compiled": compiled,
            "skill_seconds": elapsed, "fixes": len(ctx.get("changes") or []),
            "passes": len((ctx.get("build") or {}).get("passes") or []),
            "naive_status": naive_status, "naive_compiled": naive_ok,
            "naive_seconds": naive_elapsed,
            "expectation_met": expectation_met,
            "status_reasons": ctx.get("status_reasons") or [],
        })
    summary = {
        "total": len(CASES), "expectations_met": met,
        "skill_compiled": skill_compiled, "naive_compiled": naive_compiled,
        "skill_seconds": round(skill_seconds, 2),
        "naive_seconds": round(naive_seconds, 2),
        "rows": rows,
    }
    with open(os.path.join(out_dir, "bench.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    return summary

"""Benchmark corpus: eight broken LaTeX projects, one per failure class.

The corpus exists so the skill's claims are measurable and re-runnable.  Each
case states what is wrong and what a correct run must show; the runner reports
what actually happened instead of comparing against a stored answer.

Run it with ``latexforge bench --out DIR``.  Without a TeX installation the
cases go through the protocol double; when ``pdflatex`` exists they use it, and
the report says which engine produced the numbers.
"""

from __future__ import annotations

import json
import os
import shutil
import time

from . import pipeline, textutil

CASES = [
    {
        "name": "01-template-local-sty",
        "class": "模板适配：宏包在自己工程的子目录里",
        "files": {
            "main.tex": r"""\documentclass{article}
\usepackage{aclstyle}
\title{Template adaptation}
\author{Author}
\begin{document}
\maketitle
\section{Introduction}
Text.
\end{document}
""",
            "styles/aclstyle.sty": "\\ProvidesPackage{aclstyle}\n\\newcommand{\\aclname}{ACL}\n",
        },
        "expect": {"auto_fixable": True, "must": ["locate_package"]},
    },
    {
        "name": "02-missing-package",
        "class": "缺宏包：装不上的必须如实报缺口",
        "files": {
            "main.tex": r"""\documentclass{article}
\usepackage{notinytex}
\begin{document}
Hello.
\end{document}
""",
        },
        "expect": {"auto_fixable": False, "must": ["needs_install"]},
    },
    {
        "name": "03-runaway-brace",
        "class": "花括号未闭合（Runaway argument?）",
        "files": {
            "main.tex": r"""\documentclass{article}
\begin{document}
\section{Results}
We report \textbf{28.4 BLEU on WMT14.
The rest of the paragraph is swallowed by the unclosed group.
\end{document}
""",
        },
        "expect": {"auto_fixable": True, "must": ["balance_braces"]},
    },
    {
        "name": "04-undefined-macro",
        "class": "命令未定义：宏包没加载",
        "files": {
            "main.tex": r"""\documentclass{article}
\begin{document}
\begin{table}
\begin{tabular}{lc}
\toprule
A & B \\
\bottomrule
\end{tabular}
\end{table}
\end{document}
""",
        },
        "expect": {"auto_fixable": True, "must": ["add_package"]},
    },
    {
        "name": "05-missing-figure",
        "class": "图片缺失：占位并记缺口，不静默",
        "files": {
            "main.tex": r"""\documentclass{article}
\usepackage{graphicx}
\begin{document}
\begin{figure}
\includegraphics[width=0.5\linewidth]{figures/loss-curve.png}
\caption{Training loss.}
\end{figure}
\end{document}
""",
        },
        "expect": {"auto_fixable": True, "must": ["placeholder_graphic"]},
    },
    {
        "name": "06-unicode-pdftex",
        "class": "非 ASCII 字符在 pdfLaTeX 下无字形",
        "files": {
            "main.tex": r"""\documentclass{article}
\begin{document}
The gap is 3.5 @MU@m and the angle is 90@DEG@.
\end{document}
""",
        },
        "expect": {"auto_fixable": True, "must": ["map_unicode"]},
    },
    {
        "name": "07-table-overflow",
        "class": "表格列数不匹配：报告而不是靠缩放掩盖",
        "files": {
            "main.tex": r"""\documentclass{article}
\usepackage{booktabs}
\begin{document}
\begin{table}
\centering
\begin{tabular}{lcc}
\toprule
Method & BLEU & Params & Extra \\
\midrule
Ours & 28.4 & 92M & 1.2 \\
\bottomrule
\end{tabular}
\caption{Results.}
\end{table}
\end{document}
""",
        },
        "expect": {"auto_fixable": False, "must": ["C05"]},
    },
    {
        "name": "08-refs-and-cites",
        "class": "引用与交叉引用：未解析要能被点名",
        "files": {
            "main.tex": r"""\documentclass{article}
\usepackage{natbib}
\begin{document}
See Section~\ref{sec:missing} and \citet{ghost2020}.
\section{Method}
\label{sec:method}
\end{document}
""",
            "refs.bib": "@article{real2019,title={Real},author={A},year={2019},journal={J}}\n",
        },
        "expect": {"auto_fixable": False, "must": ["sec:missing", "ghost2020"]},
    },
]


def run(out_dir, engine_name=None, verbose=True, mock_engine=None):
    out_dir = os.path.abspath(out_dir)
    root = os.path.join(out_dir, "cases")
    if os.path.isdir(root):
        shutil.rmtree(root, ignore_errors=True)
    os.makedirs(root, exist_ok=True)
    rows = []
    for case in CASES:
        cdir = os.path.join(root, case["name"])
        os.makedirs(cdir, exist_ok=True)
        for rel, content in case["files"].items():
            content = content.replace("@MU@", "\u00b5").replace("@DEG@", "\u00b0")
            p = os.path.join(cdir, rel)
            d = os.path.dirname(p)
            if d:
                os.makedirs(d, exist_ok=True)
            textutil.write_text(p, content)
        textutil.write_text(os.path.join(cdir, "task.md"),
                            "Compile this project and fix what is broken.")
        textutil.write_json(os.path.join(cdir, "case.json"), {
            "case_id": case["name"],
            "inputs": list(case["files"].keys()),
            "output_contract": {"fields": ["main_tex", "pdf", "compile_status",
                                           "errors", "fixes", "gaps", "checks"]},
        })
        t0 = time.time()
        opts = {"max_rounds": 3, "max_passes": 3}
        if engine_name:
            opts["engine"] = engine_name
        if mock_engine:
            opts["mock_engine"] = mock_engine
        odir = os.path.join(out_dir, "runs", case["name"])
        ctx = pipeline.run(cdir, odir, os.path.join(out_dir, "work", case["name"]), opts)
        res = textutil.read_json(os.path.join(odir, "result.json"), {}) or {}
        actions = [c.get("action") for c in res.get("changes") or [] if c.get("applied")]
        checks_failed = [c.get("id") for c in res.get("checks") or []
                         if c.get("status") == "fail"]
        blob = json.dumps(res, ensure_ascii=False)
        must = case.get("expect", {}).get("must") or []
        satisfied = [m for m in must if m in blob or m in actions or m in checks_failed]
        row = {
            "case": case["name"],
            "failure_class": case["class"],
            "status": res.get("status"),
            "engine": (res.get("build") or {}).get("engine"),
            "compile_ok": bool((res.get("build") or {}).get("ok")),
            "pages": (res.get("build") or {}).get("pages"),
            "passes": len((res.get("build") or {}).get("passes") or []),
            "auto_fixes": actions,
            "checks_failed": checks_failed,
            "errors_found": len((res.get("diagnosis") or {}).get("errors") or []),
            "root_causes": len((res.get("diagnosis") or {}).get("root_causes") or []),
            "gaps": len(res.get("gaps") or []),
            "must": must,
            "must_satisfied": satisfied,
            "seconds": round(time.time() - t0, 2),
        }
        rows.append(row)
        if verbose:
            print("%-24s %-30s status=%-8s ok=%-5s fixes=%d checked=%d/%d %.1fs" % (
                row["case"], row["failure_class"][:30], row["status"],
                row["compile_ok"], len(row["auto_fixes"]),
                len(satisfied), len(must), row["seconds"]))
    summary = {
        "engine": (rows[0]["engine"] if rows else None),
        "cases": len(rows),
        "compile_ok": sum(1 for r in rows if r["compile_ok"]),
        "auto_fixed_cases": sum(1 for r in rows if r["auto_fixes"]),
        "must_satisfied": sum(len(r["must_satisfied"]) for r in rows),
        "must_total": sum(len(r["must"]) for r in rows),
        "rows": rows,
    }
    textutil.write_json(os.path.join(out_dir, "benchmark.json"), summary)
    write_markdown(os.path.join(out_dir, "benchmark.md"), summary)
    if verbose:
        print("\n%d/%d cases compiled, %d/%d expectations met" % (
            summary["compile_ok"], summary["cases"],
            summary["must_satisfied"], summary["must_total"]))
    return summary


def write_markdown(path, summary):
    lines = ["# latexforge benchmark", "",
             "Engine: `%s`" % summary.get("engine"),
             "", "| case | failure class | status | compiled | auto fixes | checks failed | s |",
             "|---|---|---|---|---|---|---|"]
    for r in summary["rows"]:
        lines.append("| %s | %s | %s | %s | %s | %s | %.1f |" % (
            r["case"], r["failure_class"], r["status"], r["compile_ok"],
            ", ".join(r["auto_fixes"]) or "—",
            ", ".join(r["checks_failed"]) or "—", r["seconds"]))
    lines.append("")
    lines.append("## Expectations")
    lines.append("")
    lines.append("| case | must show | satisfied |")
    lines.append("|---|---|---|")
    for r in summary["rows"]:
        lines.append("| %s | %s | %s |" % (
            r["case"], ", ".join("`%s`" % m for m in r["must"]),
            "yes" if len(r["must_satisfied"]) == len(r["must"]) else
            "missing " + ", ".join(m for m in r["must"] if m not in r["must_satisfied"])))
    textutil.write_text(path, "\n".join(lines) + "\n")

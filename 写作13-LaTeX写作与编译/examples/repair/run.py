#!/usr/bin/env python3
"""Materialise the broken project, run texwright, verify the result.

Kept as Python so the example also runs on Windows, where the Cygwin bash that
ships with Git cannot create its signal pipe inside a restricted sandbox.
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.environ.get("SKILL") or os.path.abspath(os.path.join(HERE, "..", ".."))
TEXWRIGHT = os.path.join(SKILL, "scripts", "texwright.py")

MAIN = r"""\documentclass{article}
\begin{document}

\section{Results}

The proposed method reaches 74.2 on the held-out split, compared with 71.0 for
the strongest baseline. We report the delta over three seeds.

\begin{table}[htbp]
  \centering
  \caption{Accuracy on the held-out split}
  \begin{tabular}{lc}
    \toprule
    model & accuracy \\
    \midrule
    baseline & 71.0 \\
    ours     & 74.2 \\
    \bottomrule
  \end{tabular}
\end{table}

We measured x_1 and y^2 on the same split.

The improvement is consistent (mean $\pm$ std over seeds). The section that
follows must survive the repair.
\section{Discussion}
A paragraph that would be swallowed by an end-of-file brace fix. \textbf{this group never closes
\end{document}
"""


def main():
    work = sys.argv[1] if len(sys.argv) > 1 else os.path.join(tempfile.gettempdir(),
                                                              "tw-example-repair")
    case = os.path.join(work, "case")
    out = os.path.join(work, "out")
    build_work = os.path.join(work, "work")
    for d in (case, out, build_work):
        os.makedirs(d, exist_ok=True)
    with open(os.path.join(case, "main.tex"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(MAIN)
    with open(os.path.join(HERE, "case.json"), encoding="utf-8") as fh:
        case_json = json.load(fh)
    with open(os.path.join(case, "case.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(case_json, fh, ensure_ascii=False, indent=2)

    rc = subprocess.call([sys.executable, TEXWRIGHT, "build", "--input", case,
                          "--out", out, "--work", build_work])
    if rc == 2:
        print("build returned failed", file=sys.stderr)
        return 2
    verify = subprocess.call([sys.executable, TEXWRIGHT, "verify",
                              "--result", os.path.join(out, "result.json")])
    print()
    print("report : %s" % os.path.join(out, "compile_report.md"))
    print("source : %s" % os.path.join(out, "main.tex"))
    print("pdf    : %s (when a TeX engine is installed)" % os.path.join(out, "main.pdf"))
    return verify


if __name__ == "__main__":
    sys.exit(main())

"""Invariant suite.

Every check here is a property that must hold for the skill to be trustworthy,
not a snapshot of today's output.  Fixtures are generated, so the suite also
works as a specification of the failure modes the skill claims to handle.

The compile loop is exercised through ``mocktex.py`` (a TeX protocol double, see
its module docstring) so the suite runs on a machine with no TeX installation
and gives the same answer twice.  When a real engine is present, one extra smoke
test compiles a small document for real.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile

from . import (caseio, catalog, checks, compose, engine, logparse, pipeline,
               repair, static, texscan, textutil)
from . import verify as verify_mod


class Failure(AssertionError):
    pass


def _ok(cond, msg):
    if not cond:
        raise Failure(msg)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

BROKEN_MAIN = r"""\documentclass{article}
\usepackage{amsmath}
\usepackage{localpkg}
\usepackage{geometry}

\title{A broken but repairable manuscript}
\author{Test Author}

\begin{document}
\maketitle

\section{Introduction}
We measure throughput at 12.5 @MU@m resolution, which the
appendix discusses in detail.

\begin{table}[htbp]
  \centering
  \begin{tabular}{lcc}
    \toprule
    Method & BLEU & Params \\
    \midrule
    Baseline & 25.1 & 65M \\
    Ours & 28.4 & 92M \\
    \bottomrule
  \end{tabular}
  \caption{Main results.
\end{table}

\begin{figure}[htbp]
  \centering
  \includegraphics[width=0.7\linewidth]{figures/missing_plot.png}
  \caption{A figure whose file is absent.}
\end{figure}

\section{Conclusion}
The result holds.
\end{document}
""".replace("@MU@", "\u00b5")

CLEAN_MAIN = r"""\documentclass{article}
\usepackage{amsmath}
\usepackage{booktabs}
\usepackage{graphicx}
\usepackage{hyperref}

\title{A clean manuscript}
\author{Test Author}

\begin{document}
\maketitle
\begin{abstract}
We report a reproducible result.
\end{abstract}

\section{Method}
Let $x_i$ be the input and $\hat{y}$ the prediction; see Eq.~\eqref{eq:loss}.

\begin{equation}
  \mathcal{L} = \frac{1}{N}\sum_{i=1}^{N} (y_i - \hat{y}_i)^2
  \label{eq:loss}
\end{equation}

\section{Results}
Table~\ref{tab:main} lists the scores.

\begin{table}[htbp]
  \centering
  \begin{tabular}{lcc}
    \toprule
    Method & Score & Params \\
    \midrule
    Baseline & 25.1 & 65M \\
    Ours & 28.4 & 92M \\
    \bottomrule
  \end{tabular}
  \caption{Main results.}
  \label{tab:main}
\end{table}

See Table~\ref{tab:main} for details.
\end{document}
"""

TABLE_BAD_MAIN = r"""\documentclass{article}
\begin{document}
\begin{table}
\begin{tabular}{lcc}
A & B & C & D \\
\end{tabular}
\caption{bad}
\end{table}
\end{document}
"""

MISSING_PKG_MAIN = r"""\documentclass{article}
\usepackage{definitelynotinstalledpkg}
\begin{document}
Hello.
\end{document}
"""

COMPOSE_MD = """# Results on the benchmark

The model reaches 28.4 BLEU on WMT14 En-De, measured with beam size 4.

## Ablations

Removing the gating module costs 1.9 BLEU.

| Setting | BLEU |
|---|---|
| Full model | 28.4 |
| No gating | 26.5 |
"""

COMPOSE_CSV = """model,params,bleu
baseline,65M,25.1
ours,92M,28.4
"""

COMPOSE_BIB = """@article{vaswani2017attention,
  title={Attention is all you need},
  author={Vaswani, Ashish and others},
  journal={NeurIPS},
  year={2017}
}
"""


def _write(path, text):
    textutil.write_text(path, text)


def make_case(root, name, files, case_json=None, task="Write the manuscript."):
    d = os.path.join(root, name)
    os.makedirs(d, exist_ok=True)
    for rel, content in files.items():
        p = os.path.join(d, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True) if os.path.dirname(p) else None
        _write(p, content)
    _write(os.path.join(d, "task.md"), task)
    payload = case_json or {}
    payload.setdefault("case_id", name)
    payload.setdefault("inputs", [r for r in files if not r.startswith(".")])
    payload.setdefault("output_contract", {"fields": [
        "main_tex", "pdf", "compile_status", "errors", "fixes", "sources",
        "gaps", "checks", "toolchain", "reproduce", "pages", "unknown_field_xyz"]})
    _write(os.path.join(d, "case.json"), json.dumps(payload, ensure_ascii=False, indent=2))
    return d


def _mock_path(tmp):
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mocktex.py")
    dst = os.path.join(tmp, "mocktex.py")
    shutil.copyfile(src, dst)
    return dst


def _hash_tree(root):
    out = {}
    for path in textutil.walk_files(root):
        out[textutil.rel(path, root)] = textutil.sha256_file(path)
    return out


# ---------------------------------------------------------------------------
# Static checks
# ---------------------------------------------------------------------------

def t_static_codes(tmp, log):
    d = make_case(tmp, "static_codes", {"main.tex": BROKEN_MAIN})
    project, facts = pipeline._rescan(d, os.path.join(d, "main.tex"))
    findings, stats = static.run_static(project, facts, d)
    codes = {f["id"] for f in findings}
    for code in ("LF201", "LF207", "LF212", "LF218"):
        _ok(code in codes, "expected %s among %s" % (code, sorted(codes)))
    d2 = make_case(tmp, "static_noend", {"main.tex": (
        "\\documentclass{article}\n\\begin{document}\nHi.\n")})
    project2, facts2 = pipeline._rescan(d2, os.path.join(d2, "main.tex"))
    findings2, _ = static.run_static(project2, facts2, d2)
    _ok(any(f["id"] == "LF202" for f in findings2), "LF202 missing \\end{document} not reported")
    return "codes=%s" % sorted(codes)


def t_static_clean(tmp, log):
    d = make_case(tmp, "static_clean", {"main.tex": CLEAN_MAIN})
    project, facts = pipeline._rescan(d, os.path.join(d, "main.tex"))
    findings, _ = static.run_static(project, facts, d)
    errs = [f for f in findings if f["severity"] == "error"]
    # the only reference to fig:missing is an unresolved label, which is a warning
    _ok(not errs, "clean fixture produced errors: %s" % [f["message"] for f in errs])
    return "0 errors, %d warnings" % len(findings)


def t_static_verbatim(tmp, log):
    d = make_case(tmp, "verbatim", {"main.tex": (
        "\\documentclass{article}\n\\begin{document}\n"
        "\\begin{verbatim}\n{ unbalanced % percent \\foo\n\\end{verbatim}\n"
        "50\\% done\n\\end{document}\n")})
    project, facts = pipeline._rescan(d, os.path.join(d, "main.tex"))
    findings, _ = static.run_static(project, facts, d)
    errs = [f for f in findings if f["severity"] == "error"]
    _ok(not errs, "verbatim/escaped-percent produced %s" % [f["message"] for f in errs])
    return "no false positives inside verbatim"


def t_static_math(tmp, log):
    d = make_case(tmp, "math", {"main.tex": (
        "\\documentclass{article}\n\\begin{document}\n"
        "The variable x_1 is undefined here.\n"
        "\\end{document}\n")})
    project, facts = pipeline._rescan(d, os.path.join(d, "main.tex"))
    findings, _ = static.run_static(project, facts, d)
    _ok(any(f["id"] == "LF205" for f in findings), "missing LF205 for x_1 in text mode")
    return "LF205 fired at line %d" % [f["line"] for f in findings if f["id"] == "LF205"][0]


def t_static_tabular(tmp, log):
    d = make_case(tmp, "tabbad", {"main.tex": TABLE_BAD_MAIN})
    project, facts = pipeline._rescan(d, os.path.join(d, "main.tex"))
    findings, _ = static.run_static(project, facts, d)
    _ok(any(f["id"] == "LF214" for f in findings), "missing LF214 for 4 cells in 3 columns")
    return "LF214 fired"


def t_static_template(tmp, log):
    d = make_case(tmp, "nofields", {"main.tex": (
        "\\documentclass{article}\n\\begin{document}\n\\maketitle\nHi.\n\\end{document}\n")})
    project, facts = pipeline._rescan(d, os.path.join(d, "main.tex"))
    findings, _ = static.run_static(project, facts, d)
    _ok(any(f["id"] == "LF215" for f in findings), "missing LF215 for absent \\title")
    # a fragment with no title block must NOT be edited
    d2 = make_case(tmp, "fragment", {"main.tex": (
        "\\documentclass{article}\n\\begin{document}\nJust a section.\n\\end{document}\n")})
    project2, facts2 = pipeline._rescan(d2, os.path.join(d2, "main.tex"))
    findings2, _ = static.run_static(project2, facts2, d2)
    _ok(not any(f["id"] == "LF215" for f in findings2),
        "a fragment without a title block must not be reported")
    return "LF215 fired with \\maketitle, silent without it"


# ---------------------------------------------------------------------------
# Log parsing
# ---------------------------------------------------------------------------

def t_log_fileline(tmp, log):
    text = ("This is pdfTeX, Version 3.14 (TeX Live 2023)\n"
            "(./main.tex\n./main.tex:42: Undefined control sequence.\n"
            "l.42 \\foo bar\n)\n")
    parsed = logparse.parse_tex_log(text, "main.tex")
    _ok(len(parsed["errors"]) == 1, "expected 1 error, got %d" % len(parsed["errors"]))
    e = parsed["errors"][0]
    _ok(e["line"] == 42, "line = %s" % e["line"])
    _ok(e["category"] == "undefined_cs", "category = %s" % e["category"])
    return "line=42 category=undefined_cs"


def t_log_classic(tmp, log):
    text = ("This is pdfTeX, Version 3.14\n(./main.tex\n"
            "! LaTeX Error: File `booktabs.sty' not found.\n\n"
            "Type  X to quit.\nl.7 \\usepackage{booktabs}\n)\n")
    parsed = logparse.parse_tex_log(text, "main.tex")
    _ok(parsed["errors"], "no error parsed")
    e = parsed["errors"][0]
    _ok(e["category"] == "missing_package", "category = %s" % e["category"])
    _ok(e["id"] == "LF101", "id = %s" % e["id"])
    return "LF101 at line %s" % e["line"]


def t_log_cascade(tmp, log):
    text = ("(./main.tex\n! Undefined control sequence.\nl.10 \\foo\n"
            "! Emergency stop.\n!  ==> Fatal error occurred, no output PDF file produced!\n)\n")
    parsed = logparse.parse_tex_log(text, "main.tex")
    roots = logparse.summarize_errors(parsed["errors"])
    _ok(len(roots) == 1, "expected 1 root cause, got %d" % len(roots))
    _ok(len(roots[0]["cascade"]) >= 1, "cascade not linked")
    return "%d errors -> 1 root cause" % len(parsed["errors"])


def t_log_overfull(tmp, log):
    text = "(./main.tex\nOverfull \\hbox (14.5pt too wide) in paragraph at lines 88--89\n)\n"
    parsed = logparse.parse_tex_log(text, "main.tex")
    _ok(parsed["overfull"], "overfull box not parsed")
    _ok(abs(parsed["overfull"][0]["amount_pt"] - 14.5) < 0.01, "amount wrong")
    return "14.5pt at line 88"


def t_log_versions(tmp, log):
    text = ("This is pdfTeX, Version 3.14159 (TeX Live 2023)\n"
            "Package: booktabs 2020/01/12 v1.61803398\n"
            "Package: hyperref 2023/01/20 v7.00p\n"
            "Output written on main.pdf (7 pages, 123456 bytes).\n")
    parsed = logparse.parse_tex_log(text, "main.tex")
    _ok(parsed["pages"] == 7, "pages = %s" % parsed["pages"])
    _ok(len(parsed["packages"]) == 2, "packages = %s" % parsed["packages"])
    _ok("TeX Live 2023" in (parsed["distribution"] or ""), "distribution = %s" % parsed["distribution"])
    return "7 pages, 2 package versions"


def t_blg(tmp, log):
    blg = ("This is BibTeX, Version 0.99d\nThe top-level auxiliary file: main.aux\n"
           "I couldn't open database file refs.bib\n"
           'Warning--I didn\'t find a database entry for "ghost2020"\n'
           "(There was 1 error message)\n")
    parsed = logparse.parse_blg(blg)
    _ok(parsed["errors"], "no blg error")
    _ok("ghost2020" in parsed["missing_entries"], "missing entry not parsed: %s" % parsed["missing_entries"])
    return "%d errors, %d missing entries" % (len(parsed["errors"]), len(parsed["missing_entries"]))


def t_aux(tmp, log):
    d = make_case(tmp, "auxcase", {"main.tex": CLEAN_MAIN})
    p = os.path.join(d, "main.aux")
    _write(p, "\\relax\n\\citation{vaswani2017attention}\n"
              "\\bibdata{refs}\n\\bibstyle{plain}\n"
              "\\newlabel{eq:loss}{{1}{2}}\n\\newlabel{tab:main}{{2}{3}}\n")
    aux = logparse.parse_aux(p)
    _ok(aux["labels"]["eq:loss"]["number"] == "1", "label number wrong")
    _ok(aux["citations"] == ["vaswani2017attention"], "citations = %s" % aux["citations"])
    _ok(aux["bibdata"] == ["refs"], "bibdata = %s" % aux["bibdata"])
    return "2 labels, 1 citation"


# ---------------------------------------------------------------------------
# Repair primitives
# ---------------------------------------------------------------------------

def t_repair_add_package(tmp, log):
    d = make_case(tmp, "addpkg", {"main.tex": (
        "\\documentclass{article}\n\\usepackage{amsmath}\n"
        "\\begin{document}\n\\toprule\n\\end{document}\n")})
    rec = repair.apply_plans(d, os.path.join(d, "main.tex"),
                             [{"action": "add_package", "package": "booktabs",
                               "file": "main.tex", "line": 4, "reason": "test"}], d)
    text, _ = textutil.read_text(os.path.join(d, "main.tex"))
    _ok("\\usepackage{booktabs}" in text, "package not inserted")
    _ok(text.index("\\usepackage{booktabs}") < text.index("\\begin{document}"),
        "package inserted after \\begin{document}")
    _ok(rec and rec[0]["applied"], "fix not recorded as applied")
    return "inserted before \\begin{document}"


def t_repair_locate(tmp, log):
    d = make_case(tmp, "locate", {
        "main.tex": "\\documentclass{article}\n\\usepackage{mystyle}\n"
                    "\\begin{document}\nx\n\\end{document}\n",
        "styles/mystyle.sty": "\\ProvidesPackage{mystyle}\n"})
    rec = repair.apply_plans(d, os.path.join(d, "main.tex"),
                             [{"action": "locate_package", "package": "mystyle",
                               "file": "main.tex", "line": 2, "reason": "test"}], d)
    _ok(os.path.isfile(os.path.join(d, "mystyle.sty")), "local .sty not copied to root")
    _ok(rec and rec[0]["applied"], "locate not recorded")
    return "styles/mystyle.sty -> mystyle.sty"


def t_repair_substitute(tmp, log):
    d = make_case(tmp, "subst", {"main.tex": (
        "\\documentclass{article}\n\\usepackage{subfigure}\n"
        "\\begin{document}\nx\n\\end{document}\n")})
    rec = repair.apply_plans(d, os.path.join(d, "main.tex"),
                             [{"action": "locate_package", "package": "subfigure",
                               "file": "main.tex", "line": 2, "reason": "test"}], d)
    text, _ = textutil.read_text(os.path.join(d, "main.tex"))
    _ok("\\usepackage{subcaption}" in text, "substitute not applied: %s" % text[:120])
    return "subfigure -> subcaption"


def t_repair_braces(tmp, log):
    d = make_case(tmp, "brace", {"main.tex": (
        "\\documentclass{article}\n\\begin{document}\n\\textbf{bold\n\\end{document}\n")})
    repair.apply_plans(d, os.path.join(d, "main.tex"),
                       [{"action": "balance_braces", "delta": 1, "file": "main.tex",
                         "line": 3, "reason": "test"}], d)
    text, _ = textutil.read_text(os.path.join(d, "main.tex"))
    tf = texscan.TexFile("main.tex", text)
    _ok(tf.brace_balance() == 0, "still unbalanced: %d" % tf.brace_balance())
    return "balance restored"


def t_repair_unicode(tmp, log):
    d = make_case(tmp, "uni", {"main.tex": (
        "\\documentclass{article}\n\\begin{document}\n3.2 \u00b5m and \u2014 dash\n"
        "\\end{document}\n")})
    repair.apply_plans(d, os.path.join(d, "main.tex"),
                       [{"action": "map_unicode_all", "file": "main.tex", "line": 3,
                         "reason": "test"}], d)
    text, _ = textutil.read_text(os.path.join(d, "main.tex"))
    _ok("\u00b5" not in text and "\\mu" in text, "micro sign not mapped: %s" % text[40:90])
    _ok("\u2014" not in text, "em dash not mapped")
    return "unicode mapped"


def t_repair_placeholder_pdf(tmp, log):
    p = os.path.join(tmp, "ph", "missing.pdf")
    repair.write_placeholder_pdf(p, "missing figure: plot.png")
    data = open(p, "rb").read()
    _ok(data.startswith(b"%PDF-1.4"), "not a PDF")
    _ok(b"%%EOF" in data, "no EOF marker")
    pages = verify_mod.count_pdf_pages(p)
    _ok(pages == 1, "page count = %s" % pages)
    return "%d bytes, 1 page" % len(data)


def t_repair_drop_option(tmp, log):
    d = make_case(tmp, "dropopt", {"main.tex": (
        "\\documentclass[11pt,twocolumn,unknownopt]{article}\n"
        "\\begin{document}\nx\n\\end{document}\n")})
    repair.apply_plans(d, os.path.join(d, "main.tex"),
                       [{"action": "drop_option", "option": "unknownopt",
                         "file": "main.tex", "line": 1, "reason": "test"}], d)
    text, _ = textutil.read_text(os.path.join(d, "main.tex"))
    _ok("unknownopt" not in text, "option not dropped")
    _ok("twocolumn" in text, "valid option was dropped too")
    return "only the unknown option removed"


# ---------------------------------------------------------------------------
# End to end through the mock engine
# ---------------------------------------------------------------------------

def t_e2e_broken(tmp, log):
    d = make_case(tmp, "e2e_broken", {
        "main.tex": BROKEN_MAIN,
        "styles/localpkg.sty": "\\ProvidesPackage{localpkg}\n\\newcommand{\\mybox}[1]{\\fbox{#1}}\n",
        "figures/.keep": "",
    })
    before = _hash_tree(d)
    out = os.path.join(tmp, "out_e2e_broken")
    ctx = pipeline.run(d, out, os.path.join(tmp, "work_e2e_broken"),
                       {"mock_engine": _mock_path(tmp), "max_rounds": 3, "max_passes": 3})
    result = textutil.read_json(os.path.join(out, "result.json"), {})
    after = _hash_tree(d)
    _ok(before == after, "the case directory was modified: %s" %
        [k for k in before if before.get(k) != after.get(k)])
    _ok(result.get("build", {}).get("ok"), "build not ok: %s" % result.get("status_reasons"))
    _ok(result.get("status") in ("ok", "partial"), "status = %s" % result.get("status"))
    _ok(os.path.isfile(os.path.join(out, "main.pdf")), "no pdf delivered")
    applied = [c for c in result.get("changes") or [] if c.get("applied")]
    _ok(applied, "no repair was applied")
    _ok(os.path.isfile(os.path.join(out, "changes.diff")), "no diff written")
    return "status=%s fixes=%d pages=%s" % (result.get("status"), len(applied),
                                            result.get("pages"))


def t_e2e_clean(tmp, log):
    d = make_case(tmp, "e2e_clean", {"main.tex": CLEAN_MAIN})
    out = os.path.join(tmp, "out_e2e_clean")
    ctx = pipeline.run(d, out, os.path.join(tmp, "work_e2e_clean"),
                       {"mock_engine": _mock_path(tmp), "max_rounds": 2, "max_passes": 3})
    result = textutil.read_json(os.path.join(out, "result.json"), {})
    applied = [c for c in result.get("changes") or [] if c.get("applied")]
    _ok(not applied, "clean fixture needed repairs: %s" % [c.get("action") for c in applied])
    _ok(result.get("check_summary", {}).get("fail", 0) == 0,
        "checks failed: %s" % [c for c in result.get("checks") if c["status"] == "fail"])
    return "status=%s 0 fixes" % result.get("status")


def t_e2e_table(tmp, log):
    d = make_case(tmp, "e2e_table", {"main.tex": TABLE_BAD_MAIN})
    out = os.path.join(tmp, "out_e2e_table")
    pipeline.run(d, out, os.path.join(tmp, "work_e2e_table"),
                 {"mock_engine": _mock_path(tmp), "max_rounds": 2})
    result = textutil.read_json(os.path.join(out, "result.json"), {})
    failed = [c["id"] for c in result.get("checks") or [] if c["status"] == "fail"]
    _ok("C05" in failed, "C05 should fail for a 4-cell row in 3 columns: %s" % failed)
    _ok(result.get("status") == "partial", "status should be partial, got %s" % result.get("status"))
    return "C05 failed, status partial"


def t_e2e_missing_pkg(tmp, log):
    d = make_case(tmp, "e2e_missingpkg", {"main.tex": MISSING_PKG_MAIN})
    out = os.path.join(tmp, "out_e2e_missingpkg")
    pipeline.run(d, out, os.path.join(tmp, "work_e2e_missingpkg"),
                 {"mock_engine": _mock_path(tmp), "max_rounds": 2})
    result = textutil.read_json(os.path.join(out, "result.json"), {})
    gaps = result.get("gaps") or []
    _ok(any("definitelynotinstalledpkg" in json.dumps(g, ensure_ascii=False) for g in gaps),
        "missing package not reported as a gap")
    _ok(not (result.get("build") or {}).get("ok"), "a missing package cannot build")
    _ok(result.get("status") == "partial", "status = %s" % result.get("status"))
    _ok(os.path.isfile(os.path.join(out, "main.tex")), "source not delivered")
    return "gap recorded, status partial"


def t_e2e_compose(tmp, log):
    d = make_case(tmp, "e2e_compose", {
        "paper.md": COMPOSE_MD, "results.csv": COMPOSE_CSV, "refs.bib": COMPOSE_BIB},
        case_json={"case_id": "e2e_compose", "title": "Composed manuscript",
                   "authors": ["A. Author", "B. Author"],
                   "inputs": ["paper.md", "results.csv", "refs.bib"],
                   "output_contract": {"fields": ["main_tex", "pdf", "sources", "gaps"]}})
    out = os.path.join(tmp, "out_e2e_compose")
    pipeline.run(d, out, os.path.join(tmp, "work_e2e_compose"),
                 {"mock_engine": _mock_path(tmp), "max_rounds": 1})
    tex, _ = textutil.read_text(os.path.join(out, "main.tex"), "")
    _ok("\\documentclass" in tex, "composed file has no documentclass")
    _ok("\\section{" in tex, "composed file has no sections")
    _ok("\\begin{tabular}" in tex, "csv table not composed")
    _ok("% src:" in tex, "no provenance comments")
    sources = textutil.csv_read(os.path.join(out, "sources.csv"))
    _ok(len(sources) > 1, "sources.csv empty")
    return "%d bytes, %d sources" % (len(tex), len(sources))


def t_no_engine(tmp, log):
    # a bib is deliberately present: the citation check used to crash when the
    # build had no working directory (no engine).
    d = make_case(tmp, "noengine", {
        "main.tex": CLEAN_MAIN.replace("\\end{document}",
                                       "See \\citet{vaswani2017attention}.\n\\bibliographystyle{plain}\n"
                                       "\\bibliography{refs}\n\\end{document}"),
        "refs.bib": COMPOSE_BIB})
    out = os.path.join(tmp, "out_noengine")
    ctx = pipeline.run(d, out, os.path.join(tmp, "work_noengine"),
                       {"engine": "definitely-not-an-engine", "max_rounds": 1,
                        "tex_dirs": [os.path.join(tmp, "empty_tex_dir")]})
    result = textutil.read_json(os.path.join(out, "result.json"), {})
    _ok(os.path.isfile(os.path.join(out, "main.tex")), "source must still be delivered")
    if result.get("build", {}).get("error") == "no_tex_engine":
        _ok(result.get("status") == "partial", "status = %s" % result.get("status"))
        _ok(any("引擎" in r for r in result.get("status_reasons") or []),
            "the missing engine must be stated: %s" % result.get("status_reasons"))
        return "partial + explicit reason"
    return "a real engine was present; status=%s" % result.get("status")


def t_contract_routing(tmp, log):
    d = make_case(tmp, "route", {"main.tex": CLEAN_MAIN},
                  case_json={"case_id": "route", "inputs": ["main.tex"],
                             "output_contract": {"fields": ["main_tex", "pdf", "pages",
                                                            "compile_status", "totally_unknown"]}})
    out = os.path.join(tmp, "out_route")
    pipeline.run(d, out, os.path.join(tmp, "work_route"),
                 {"mock_engine": _mock_path(tmp), "max_rounds": 1})
    result = textutil.read_json(os.path.join(out, "result.json"), {})
    _ok(result.get("main_tex"), "main_tex field not routed")
    _ok(result.get("compile_status") in ("ok", "partial", "failed"),
        "compile_status = %s" % result.get("compile_status"))
    missing = [m["field"] for m in (result.get("output_contract") or {}).get("missing") or []]
    _ok("totally_unknown" in missing, "unknown field not reported missing: %s" % missing)
    _ok(result.get("totally_unknown") is None, "unknown field must be null, not invented")
    return "routed 4, missing %s" % missing


def t_idempotent(tmp, log):
    d = make_case(tmp, "idem", {"main.tex": BROKEN_MAIN,
                                "styles/localpkg.sty": "\\ProvidesPackage{localpkg}\n",
                                "figures/.keep": ""})
    o1 = os.path.join(tmp, "out_idem1")
    o2 = os.path.join(tmp, "out_idem2")
    r1 = textutil.read_json(os.path.join(
        o1, "result.json"), {}) if pipeline.run(
        d, o1, os.path.join(tmp, "work_idem1"),
        {"mock_engine": _mock_path(tmp), "max_rounds": 3}) else {}
    r1 = textutil.read_json(os.path.join(o1, "result.json"), {})
    r2 = textutil.read_json(os.path.join(
        o2, "result.json"), {}) if pipeline.run(
        d, o2, os.path.join(tmp, "work_idem2"),
        {"mock_engine": _mock_path(tmp), "max_rounds": 3}) else {}
    r2 = textutil.read_json(os.path.join(o2, "result.json"), {})
    _ok(r1.get("status") == r2.get("status"), "status differs between runs")
    n1 = sum(1 for c in r1.get("changes") or [] if c.get("applied"))
    n2 = sum(1 for c in r2.get("changes") or [] if c.get("applied"))
    _ok(n1 == n2, "fix count differs: %d vs %d" % (n1, n2))
    _ok((r1.get("check_summary") or {}) == (r2.get("check_summary") or {}),
        "check summary differs between runs")
    return "stable: status=%s fixes=%d" % (r1.get("status"), n1)


def t_verify(tmp, log):
    d = make_case(tmp, "verify", {"main.tex": CLEAN_MAIN})
    out = os.path.join(tmp, "out_verify")
    pipeline.run(d, out, os.path.join(tmp, "work_verify"),
                 {"mock_engine": _mock_path(tmp), "max_rounds": 1})
    rep = verify_mod.verify(os.path.join(out, "result.json"))
    _ok(rep["verdict"] == "pass", "verify failed on a good run: %s" %
        [l for l in rep["lines"] if not l["ok"]])
    # tamper: claim ok while removing the pdf
    pdf = os.path.join(out, "main.pdf")
    if os.path.isfile(pdf):
        os.rename(pdf, pdf + ".bak")
        rep2 = verify_mod.verify(os.path.join(out, "result.json"))
        _ok(rep2["verdict"] == "fail", "verify did not catch a missing PDF")
        os.rename(pdf + ".bak", pdf)
        return "pass on good, fail when the PDF is gone"
    return "pass (no engine, nothing to tamper)"


def t_artifacts_present(tmp, log):
    d = make_case(tmp, "arts", {"main.tex": CLEAN_MAIN})
    out = os.path.join(tmp, "out_arts")
    pipeline.run(d, out, os.path.join(tmp, "work_arts"),
                 {"mock_engine": _mock_path(tmp), "max_rounds": 1})
    for name in ("result.json", "main.tex", "compile_report.md", "checks.csv",
                 "fixes.csv", "sources.csv", "gaps.csv", "errors.csv"):
        _ok(os.path.isfile(os.path.join(out, name)), "missing artifact %s" % name)
    result = textutil.read_json(os.path.join(out, "result.json"), {})
    for key in ("case_id", "status", "status_reasons", "artifacts", "build",
                "diagnosis", "changes", "checks", "sources", "gaps",
                "uncertainty", "toolchain", "reproduce", "output_contract"):
        _ok(key in result, "result.json missing key %s" % key)
    _ok(os.path.basename(result["artifacts"]["main_tex"]) == "main.tex",
        "artifact path must be relative")
    return "8 artifacts + 14 result keys"


def t_real_engine_smoke(tmp, log):
    info = engine.probe()
    if not info["engines"]:
        return "skipped (no TeX engine on this machine)"
    name = sorted(info["engines"])[0]
    d = make_case(tmp, "real_smoke", {"main.tex": CLEAN_MAIN})
    build_dir = os.path.join(tmp, "real_build")
    engine.copy_tree(d, build_dir)
    toolchain = {k: v["path"] for k, v in info["engines"].items()}
    toolchain.update(info["tools"])
    chosen, _why = engine.choose_engine(list(info["engines"]), "article", ["amsmath"], name)
    build = engine.compile_project(build_dir, "main.tex", chosen,
                                   {"max_passes": 3, "toolchain": toolchain, "timeout": 120})
    _ok(build.pdf or build.error, "compile produced neither pdf nor an error state")
    return "%s: ok=%s pages=%s" % (chosen, build.ok, build.pages)


def t_catalog_regexes(tmp, log):
    import re as _re
    bad = []
    for entry in catalog.ERROR_CATALOG:
        try:
            _re.compile(entry["sig"])
        except _re.error as exc:
            bad.append((entry["id"], str(exc)))
    _ok(not bad, "invalid catalog regex: %s" % bad)
    return "%d catalog entries compile" % len(catalog.ERROR_CATALOG)


def t_catalog_matches(tmp, log):
    cases = {
        "! LaTeX Error: File `booktabs.sty' not found.": "missing_package",
        "! Undefined control sequence.": "undefined_cs",
        "! LaTeX Error: Environment tabularx undefined.": "env",
        "! Package inputenc Error: Unicode character \u00b5 (U+00B5) not set up for use with LaTeX.": "unicode",
        "LaTeX Warning: Reference `fig:1' on page 2 undefined": "reference",
        "! Too many }'s.": "brace",
        "Overfull \\hbox (5.0pt too wide) in paragraph at lines 1--2": "other",
    }
    misses = []
    for text, want in cases.items():
        entry, _m = catalog.match_error(text)
        got = entry["category"] if entry else None
        if want != "other" and got != want:
            misses.append((text[:40], want, got))
    _ok(not misses, "catalog mismatches: %s" % misses)
    return "%d signatures matched" % len(cases)


def materialise_example(run_sh_path, dst):
    """Rebuild the example case from the heredocs inside run.sh.

    The example ships its .tex/.sty as shell heredocs (the platform rejects
    those extensions as Skill resources), so this is the only way to test that
    the shipped example still describes a case the skill can actually fix.
    """
    text, _ = textutil.read_text(run_sh_path, "")
    if not text:
        raise Failure("run.sh is empty")
    pattern = re.compile(r"cat > \"\$CASE/([^\"]+)\" <<'([A-Z]+)'\n(.*?)\n\2\n",
                         re.S)
    found = pattern.findall(text)
    if not found:
        raise Failure("run.sh contains no heredoc materialisation")
    for rel, _tag, body in found:
        path = os.path.join(dst, rel.replace("/", os.sep))
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        textutil.write_text(path, body + "\n")
    src = os.path.dirname(os.path.abspath(run_sh_path))
    for name in ("case.json", "task.md", "refs.bib"):
        p = os.path.join(src, name)
        if os.path.isfile(p):
            textutil.write_text(os.path.join(dst, name), textutil.read_text(p, "")[0])
    return dst, [rel for rel, _t, _b in found]


def t_frontmatter(tmp, log):
    """The packaged SKILL.md must carry parseable YAML frontmatter.

    A plain YAML scalar may not contain ": " (or " #"), and this description is
    long enough to hit that by accident - it did once, which is why the rule is
    asserted here rather than trusted.
    """
    lib = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(os.path.dirname(lib))
    path = os.path.join(root, "SKILL.md")
    if not os.path.isfile(path):
        return "skipped (SKILL.md is not next to scripts/)"
    text, _ = textutil.read_text(path, "")
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    _ok(m is not None, "SKILL.md has no YAML frontmatter")
    keys = {}
    for i, line in enumerate(m.group(1).split("\n")):
        if not line.strip():
            continue
        mm = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*): (.*)$", line)
        _ok(mm is not None, "frontmatter line %d is not a simple key: value: %r"
            % (i + 1, line[:50]))
        val = mm.group(2)
        _ok(": " not in val, "%s contains ': ' which breaks a plain YAML scalar" % mm.group(1))
        _ok(" #" not in val, "%s contains ' #' which YAML reads as a comment" % mm.group(1))
        _ok(val[:1] not in "-?:,[]{}#&*!|>'\"%@`",
            "%s starts with a YAML indicator character" % mm.group(1))
        keys[mm.group(1)] = val
    _ok("name" in keys and "description" in keys, "frontmatter needs name and description")
    _ok(len(keys["description"]) > 100, "description is too short to trigger the skill")

    # The platform precheck refuses file types outside its allow-list, and it
    # reports one offending type per round: ".log" was rejected on 2026-11-29,
    # then ".diff" on the next attempt.  Only these extensions have ever passed
    # for this account, so the package is held to exactly that set.
    allowed = {".md", ".py", ".json", ".sh", ".txt", ".csv", ".bib"}
    offenders = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in ("__pycache__", ".git")]
        for name in filenames:
            ext = os.path.splitext(name)[1].lower()
            if ext not in allowed:
                offenders.append(os.path.relpath(os.path.join(dirpath, name), root))
    _ok(not offenders, "package contains file types the platform may reject: %s" % offenders[:4])

    # and the shipped example must still be a case the skill can fix
    run_sh = os.path.join(root, "examples", "minimal", "run.sh")
    detail = ""
    if os.path.isfile(run_sh):
        case_dir = os.path.join(tmp, "pkg_example_case")
        case_dir, made = materialise_example(run_sh, case_dir)
        out = os.path.join(tmp, "pkg_example_out")
        pipeline.run(case_dir, out, os.path.join(tmp, "pkg_example_work"),
                     {"mock_engine": _mock_path(tmp), "max_rounds": 3, "max_passes": 3})
        res = textutil.read_json(os.path.join(out, "result.json"), {}) or {}
        applied = [c for c in res.get("changes") or [] if c.get("applied")]
        _ok((res.get("build") or {}).get("ok"),
            "the shipped example does not compile: %s" % res.get("status_reasons"))
        _ok(len(applied) == 4,
            "the shipped example should need exactly 4 repairs, got %s"
            % [c.get("action") for c in applied])
        detail = ", example materialises %s and needs %d repairs" % (made, len(applied))
    return "name=%s description=%d chars, %d off-allowlist files%s" % (
        keys["name"], len(keys["description"]), len(offenders), detail)


CHECKS = [
    ("static: broken fixture reports brace/macro/graphic/unicode", t_static_codes),
    ("static: clean fixture has no error-level findings", t_static_clean),
    ("static: verbatim and \\% are not false positives", t_static_verbatim),
    ("static: x_1 in text mode is LF205", t_static_math),
    ("static: 4 cells in 3 columns is LF214", t_static_tabular),
    ("static: missing template field is LF215", t_static_template),
    ("log: -file-line-error gives file:line and category", t_log_fileline),
    ("log: classic ! message with l.N", t_log_classic),
    ("log: cascade folds into one root cause", t_log_cascade),
    ("log: overfull box amount and line", t_log_overfull),
    ("log: pages and package versions", t_log_versions),
    ("blg: database and missing-entry errors", t_blg),
    ("aux: labels, citations, bibdata", t_aux),
    ("repair: add_package lands in the preamble", t_repair_add_package),
    ("repair: locate_package copies a nested .sty", t_repair_locate),
    ("repair: locate_package substitutes subfigure", t_repair_substitute),
    ("repair: brace balancing closes the file", t_repair_braces),
    ("repair: unicode mapping for pdfLaTeX", t_repair_unicode),
    ("repair: placeholder PDF is a valid one-page PDF", t_repair_placeholder_pdf),
    ("repair: drop_option keeps the other options", t_repair_drop_option),
    ("e2e: broken project compiles after repair, inputs untouched", t_e2e_broken),
    ("e2e: clean project needs no repairs", t_e2e_clean),
    ("e2e: column overflow is C05 fail + partial", t_e2e_table),
    ("e2e: missing package becomes a gap, not a lie", t_e2e_missing_pkg),
    ("e2e: compose builds a real .tex from md/csv/bib", t_e2e_compose),
    ("e2e: no engine degrades to partial with a reason", t_no_engine),
    ("e2e: contract fields route, unknown ones stay null", t_contract_routing),
    ("e2e: two runs agree (status, fix count, checks)", t_idempotent),
    ("verify: passes on a good run, fails when the PDF is gone", t_verify),
    ("e2e: every artifact and result key is present", t_artifacts_present),
    ("engine: real TeX smoke test (when installed)", t_real_engine_smoke),
    ("catalog: every error signature is a valid regex", t_catalog_regexes),
    ("catalog: known TeX messages map to the right category", t_catalog_matches),
    ("package: SKILL.md frontmatter parses, only accepted resource types", t_frontmatter),
]


def run(out_dir, verbose=True):
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    failures = []
    total = 0
    # fixtures live next to the caller's output: the system temp dir is not
    # writable under every sandbox this skill runs in.
    tmp = os.path.join(out_dir, "_fixtures")
    if os.path.isdir(tmp):
        shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    try:
        for name, fn in CHECKS:
            total += 1
            try:
                detail = fn(tmp, None)
                if verbose:
                    print("  ok   %-58s %s" % (name[:58], detail or ""))
            except Failure as exc:
                failures.append("%s :: %s" % (name, exc))
                if verbose:
                    print("  FAIL %-58s %s" % (name[:58], exc))
            except Exception as exc:
                failures.append("%s :: %s: %s" % (name, type(exc).__name__, exc))
                if verbose:
                    import traceback
                    traceback.print_exc()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    summary = {"total": total, "passed": total - len(failures),
               "failures": failures, "python": sys.version.split()[0]}
    textutil.write_json(os.path.join(out_dir, "selftest.json"), summary)
    return True, total, failures

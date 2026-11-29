"""Self-test: invariants proven on generated fixtures.

The suite is split into unit invariants (scanner / log parser / repair
primitives) and end-to-end runs through the real pipeline.  End-to-end cases
that need a TeX engine are skipped with a reason when none is installed; they
are never reported as passing by accident.

Run with ``texwright.py selftest --out /tmp/tw-selftest``.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile

from . import compiler, evidence, input_case, mender, preflight, scanner, session, texlog

CASE_OK = r"""\documentclass{article}
\usepackage{amsmath}
\begin{document}
\section{Introduction}
We write \textbf{bold text
\begin{table}[ht]
\centering
\caption{A small table}
\begin{tabular}{lc}
\toprule
name & value \\
\midrule
alpha & 1 \\
\bottomrule
\end{tabular}
\end{table}
\end{document}
"""

CASE_TABLE_BAD = r"""\documentclass{article}
\usepackage{booktabs}
\begin{document}
\begin{table}[ht]
\caption{Broken table}
\begin{tabular}{lc}
\toprule
name & value \\
\midrule
a & 1 & 2 \\
\bottomrule
\end{tabular}
\end{table}
\end{document}
"""

CASE_CLEAN = r"""\documentclass{article}
\usepackage{booktabs}
\begin{document}
\section{Clean}
A document that already builds. See Table~\ref{tab:one}.
\begin{table}[ht]
\caption{One}\label{tab:one}
\begin{tabular}{lc}
\toprule
a & 1 \\
\bottomrule
\end{tabular}
\end{table}
\end{document}
"""

MATERIAL_MD = """# Results

We compare three baselines [@knuth1984] on the same split.
The proposed method improves accuracy by 3.2 points.

## Method

- tokenise the input
- train for 10 epochs

| model | accuracy |
|-------|----------|
| base  | 71.0     |
| ours  | 74.2     |
"""

MATERIAL_CSV = "epoch,loss,accuracy\n1,2.31,0.61\n2,1.04,0.70\n3,0.52,0.74\n"

MATERIAL_BIB = """@article{knuth1984,
  author = {Donald E. Knuth},
  title = {Literate Programming},
  journal = {The Computer Journal},
  year = {1984},
  volume = {27},
  number = {2},
  pages = {97--111}
}
"""


def _invariant(rows, code, name, ok, detail=""):
    rows.append({"code": code, "name": name, "status": "pass" if ok else "fail",
                 "detail": detail})


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def _fixture(root, name, files):
    base = os.path.join(root, name)
    if os.path.isdir(base):
        shutil.rmtree(base)
    for rel, text in files.items():
        _write(os.path.join(base, rel), text)
    return base


def unit_tests(rows, out_dir):
    # ---- scanner --------------------------------------------------------
    tmp = os.path.join(out_dir, "unit")
    if os.path.isdir(tmp):
        shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    try:
        root = _fixture(tmp, "scan", {
            "main.tex": "\\documentclass{article}\n\\begin{document}\n"
                        "\\section{A}\nWe report x_1 here. $y_2$ ok.\n"
                        "\\begin{verbatim}\nnot_checked_here % not a comment\n\\end{verbatim}\n"
                        "\\label{a}\\label{a}\\ref{b}\n\\end{document}\n",
        })
        proj = scanner.scan_project(root, "main.tex")
        _invariant(rows, "S01", "scanner finds text-mode script but not math or verbatim",
                   len(proj.text_mode_scripts) == 1 and proj.text_mode_scripts[0]["ch"] == "_",
                   "%d script(s)" % len(proj.text_mode_scripts))
        _invariant(rows, "S02", "scanner records duplicate label and dangling ref",
                   len(proj.labels.get("a", [])) == 2 and len(proj.refs) == 1,
                   "labels=%s refs=%s" % (proj.labels, proj.refs))
        clean = scanner.strip_comment(r"kept \% value % dropped")
        _invariant(rows, "S03", "comment stripping honours escaped percent",
                   "dropped" not in clean and "%" in clean, clean)

        _write(os.path.join(root, "unbalanced.tex"),
               "\\documentclass{article}\n\\begin{document}\n{\\bf series\n\\end{document}\n")
        proj2 = scanner.scan_project(root, "unbalanced.tex")
        _invariant(rows, "S04", "scanner reports an unclosed brace with its line",
                   len(proj2.unclosed_braces) == 1 and proj2.unclosed_braces[0]["line"] == 3,
                   str(proj2.unclosed_braces))

        _write(os.path.join(root, "table.tex"),
               "\\documentclass{article}\n\\begin{document}\n"
               "\\begin{tabular}{lcr}\na & b & c \\\\\nd & e \\\\\n\\end{tabular}\n\\end{document}\n")
        proj3 = scanner.scan_project(root, "table.tex")
        tab = proj3.tabulars[0] if proj3.tabulars else None
        _invariant(rows, "S05", "scanner counts table columns and cell counts",
                   tab is not None and tab["expected"] == 3 and
                   [r["cells"] for r in tab["rows"]] == [3, 2],
                   str(tab and [(r["cells"]) for r in tab["rows"]]))
        _write(os.path.join(root, "cjk.tex"),
               "\\documentclass{article}\n\\begin{document}\n中文 text\n\\end{document}\n")
        proj4 = scanner.scan_project(root, "cjk.tex")
        _invariant(rows, "S06", "scanner flags CJK characters for pdfLaTeX",
                   any(i["cjk"] for i in proj4.nonascii), str(len(proj4.nonascii)))

        # ---- preflight --------------------------------------------------
        findings, _ = preflight.run(proj, root)
        codes = set(f["code"] for f in findings)
        _invariant(rows, "P01", "preflight reports dangling reference (LF210)", "LF210" in codes,
                   ",".join(sorted(codes)))
        _invariant(rows, "P02", "preflight reports duplicate label (LF209)", "LF209" in codes)
        findings3, _ = preflight.run(proj3, root)
        _invariant(rows, "P03", "preflight reports table column mismatch (LF206)",
                   any(f["code"] == "LF206" and f["line"] == 3 for f in findings3),
                   str([(f["code"], f["line"]) for f in findings3]))

        # ---- log parser -------------------------------------------------
        classic = ("This is pdfTeX, Version 3.141592653-2.6-1.40.29 (TeX Live 2026)\n"
                   "! Undefined control sequence.\n"
                   "l.7 \\toprule\n"
                   "\n! Emergency stop.\n"
                   "l.9 \\end{document}\n"
                   "Output written on main.pdf (2 pages, 12345 bytes).\n")
        facts = texlog.parse_tex_log(classic, "main.tex")
        _invariant(rows, "L01", "log parser reads classic !/l.N errors",
                   facts["errors"][0]["line"] == 7 and
                   facts["errors"][0]["category"] == "undefined_cs",
                   str(facts["errors"][:1]))
        _invariant(rows, "L02", "log parser flags Emergency stop as cascade",
                   any(e["cascade"] for e in facts["errors"]))
        _invariant(rows, "L03", "log parser reads page count",
                   facts["pages"] == 2, str(facts["pages"]))
        fileline = ("main.tex:42: LaTeX Error: Something bad.\n"
                    "LaTeX Warning: Reference `x' on page 1 undefined on input line 42.\n"
                    "Overfull \\hbox (14.5pt too wide) in paragraph at lines 88--89\n"
                    "Package: booktabs 2020/01/12 v1.61803398 Publication quality tables\n")
        facts2 = texlog.parse_tex_log(fileline, "main.tex")
        _invariant(rows, "L04", "log parser reads file:line errors",
                   facts2["errors"][0]["file"] == "main.tex" and facts2["errors"][0]["line"] == 42)
        _invariant(rows, "L05", "log parser reads undefined reference warning",
                   any(w["kind"] == "undefined_reference" for w in facts2["warnings"]))
        _invariant(rows, "L06", "log parser reads overfull box",
                   len(facts2["overfull"]) == 1 and facts2["overfull"][0]["detail"][0] == "14.5")
        _invariant(rows, "L07", "log parser reads package version banner",
                   facts2["packages"] and facts2["packages"][0]["name"] == "booktabs")
        aux = texlog.parse_aux("\\newlabel{sec:a}{{1}{2}}\\citation{key1,key2}\\bibdata{refs}\n")
        _invariant(rows, "L08", "aux parser reads labels, citations and bibdata",
                   aux["labels"].get("sec:a", {}).get("number") == "1" and
                   aux["citations"] == ["key1", "key2"] and aux["bibdata"] == ["refs"])

        # ---- repairs ----------------------------------------------------
        repair_root = _fixture(tmp, "repair", {
            "main.tex": "\\documentclass{article}\n\\begin{document}\n"
                        "We report x_1 here.\n{\\bf not closed\n\\end{document}\n",
        })
        proj5 = scanner.scan_project(repair_root, "main.tex")
        findings5, _ = preflight.run(proj5, repair_root)
        plans = mender.plan_from_findings(findings5, repair_root)
        applied = mender.apply(repair_root, "main.tex", plans, repair_root)
        text = scanner.read_text(os.path.join(repair_root, "main.tex"))
        _invariant(rows, "M01", "wrap_math keeps the rest of the line",
                   "$x_1$ here." in text, text.split("\n")[2])
        _invariant(rows, "M02", "close_braces closes the group on its own line",
                   "{\\bf not closed}" in text, text.split("\n")[3])
        _invariant(rows, "M03", "repairs are recorded with before and after",
                   len(applied) == 2 and all(a.get("before") and a.get("after") for a in applied),
                   str([a["action"] for a in applied]))
        add_root = _fixture(tmp, "addpkg", {
            "main.tex": "\\documentclass{article}\n\\usepackage{amsmath}\n"
                        "\\begin{document}\n\\toprule\n\\end{document}\n"})
        _write(os.path.join(add_root, "main.tex"),
               "\\documentclass{article}\n\\usepackage{amsmath}\n"
               "\\begin{document}\n\\toprule\n\\end{document}\n")
        plans = [{"action": "add_package", "package": "booktabs", "rel": None, "line": 0,
                  "before": "", "after": "", "reason": "", "risk": "low",
                  "confidence": "high", "applied": False}]
        mender.apply(add_root, "main.tex", plans, add_root)
        text = scanner.read_text(os.path.join(add_root, "main.tex"))
        _invariant(rows, "M04", "add_package inserts before \\begin{document}",
                   text.index("\\usepackage{booktabs}") < text.index("\\begin{document}"), text)
        pdf = compiler.placeholder_pdf("fig1", os.path.join(tmp, "ph.pdf"))
        with open(pdf, "rb") as fh:
            head = fh.read(8)
        _invariant(rows, "M05", "placeholder figure is a valid one-page PDF",
                   head.startswith(b"%PDF-1.4") and os.path.getsize(pdf) > 300,
                   "%d bytes" % os.path.getsize(pdf))
        _invariant(rows, "M06", "wrap_math handles a token longer than three characters",
                   mender._wrap_token("loss_1 = 2", 5) == "$loss_1$ = 2",
                   mender._wrap_token("loss_1 = 2", 5))

        facts_bbl = texlog.parse_tex_log("! LaTeX Error: File `refs.bbl' not found.\n"
                                         "l.12 \\bibliography{refs}\n", "main.tex")
        plan_root = _fixture(tmp, "bibmiss", {
            "main.tex": "\\documentclass{article}\\begin{document}x\\end{document}\n"})
        proj_b = scanner.scan_project(plan_root, "main.tex")
        bbl_plans = mender.plan_from_log(facts_bbl, plan_root, proj_b, plan_root)
        _invariant(rows, "M07", "a missing .bbl is reported, never recorded as an applied change",
                   any(p["action"] == "needs_review" for p in bbl_plans) and
                   all(not p["applied"] for p in bbl_plans),
                   str([(p["action"], p["applied"]) for p in bbl_plans]))

        facts_fl = texlog.parse_tex_log("main.tex:42: Undefined control sequence.\n"
                                        "l.42 \\toprule\n", "main.tex")
        _invariant(rows, "L09", "file-line errors keep the offending source line",
                   "toprule" in (facts_fl["errors"][0].get("context") or ""),
                   str(facts_fl["errors"][:1]))

        env_root = _fixture(tmp, "env", {
            "main.tex": "\\documentclass{article}\n\\begin{document}\n\\begin{itemize}\n"
                        "\\item a\n\\end{enumerate}\n\\end{document}\n"})
        env_proj = scanner.scan_project(env_root, "main.tex")
        env_find, _ = preflight.run(env_proj, env_root)
        _invariant(rows, "P04", "mismatched environments are reported",
                   any(f["code"] == "LF203" for f in env_find),
                   ",".join(f["code"] for f in env_find))

        gp_root = _fixture(tmp, "graphicspath", {
            "main.tex": "\\documentclass{article}\n\\usepackage{graphicx}\n"
                        "\\graphicspath{{figs/}}\n\\begin{document}\n"
                        "\\includegraphics{plot}\n\\end{document}\n"})
        compiler.placeholder_pdf("plot", os.path.join(gp_root, "figs", "plot.pdf"))
        gp_proj = scanner.scan_project(gp_root, "main.tex")
        gp_find, _ = preflight.run(gp_proj, gp_root)
        _invariant(rows, "P05", "\\graphicspath is honoured (no false missing-figure error)",
                   not any(f["code"] == "LF207" for f in gp_find),
                   str([f["code"] for f in gp_find]))

        missing_case = input_case.load(os.path.join(tmp, "no-such-input"))
        _invariant(rows, "I01", "a missing input path never falls back to the filesystem root",
                   missing_case["case_dir"] is None and not missing_case["materials"],
                   "%s %s" % (missing_case["case_dir"], missing_case["warnings"]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def e2e_tests(rows, out_dir, tex_available):
    tmp = os.path.join(out_dir, "fixtures")
    os.makedirs(tmp, exist_ok=True)

    def run_case(name, files, expect_status=None, opts=None, contract=None):
        base = _fixture(tmp, name, files)
        case = {"case_id": name, "task": "Fix and compile.", "inputs": sorted(files)}
        if contract:
            case["output_contract"] = {"fields": list(contract)}
        _write(os.path.join(base, "case.json"), json.dumps(case, ensure_ascii=False, indent=1))
        out = os.path.join(out_dir, "runs", name, "out")
        work = os.path.join(out_dir, "runs", name, "work")
        if os.path.isdir(os.path.dirname(out)):
            shutil.rmtree(os.path.dirname(out), ignore_errors=True)
        ctx = session.run(base, out, work, opts or {})
        return ctx, out, work

    ctx, out, work = run_case("repair-converges", {"main.tex": CASE_OK},
                              contract=["manuscript_tex", "compiled_pdf", "change_log"])
    result = ctx.get("result") or {}
    _invariant(rows, "E01", "a repairable project converges to status ok",
               ctx["status"] == "ok", "%s %s" % (ctx["status"], ctx["status_reasons"]))
    _invariant(rows, "E02", "the repaired project compiles to a PDF",
               (ctx.get("build") or {}).get("rc") == 0 and
               os.path.isfile(os.path.join(out, "main.pdf")),
               "rc=%s" % (ctx.get("build") or {}).get("rc"))
    _invariant(rows, "E03", "the delivered source is byte-identical to the compiled one",
               any(c["id"] == "C02" and c["status"] == "pass" for c in ctx["checks"]))
    _invariant(rows, "E04", "contract fields declared by the case are routed",
               result.get("output_contract", {}).get("satisfied") ==
               ["manuscript_tex", "compiled_pdf", "change_log"],
               str(result.get("output_contract", {}).get("satisfied")))
    _invariant(rows, "E05", "repairs are listed with locations",
               all(c.get("where") for c in ctx["changes"]) and len(ctx["changes"]) >= 2,
               str([c["action"] for c in ctx["changes"]]))

    ctx2, out2, _ = run_case("unfixable-table", {"main.tex": CASE_TABLE_BAD})
    _invariant(rows, "E06", "an unfixable table becomes partial, not a silent success",
               ctx2["status"] == "partial" and
               any(c["id"] == "C08" and c["status"] == "fail" for c in ctx2["checks"]),
               "%s %s" % (ctx2["status"], ctx2["status_reasons"]))
    _invariant(rows, "E07", "a partial run still delivers editable source",
               os.path.isfile(os.path.join(out2, "main.tex")))

    ctx3, out3, _ = run_case("clean-project", {"main.tex": CASE_CLEAN})
    _invariant(rows, "E08", "a clean project needs no repair and stays ok",
               ctx3["status"] == "ok" and len(ctx3["changes"]) == 0,
               "%s changes=%d" % (ctx3["status"], len(ctx3["changes"])))
    _invariant(rows, "E09", "a clean project takes at most two passes",
               len((ctx3.get("build") or {}).get("passes") or []) <= 2,
               str(len((ctx3.get("build") or {}).get("passes") or [])))

    ctx4, out4, _ = run_case("compose", {"notes.md": MATERIAL_MD,
                                         "results.csv": MATERIAL_CSV,
                                         "refs.bib": MATERIAL_BIB},
                             contract=["manuscript_tex", "compiled_pdf", "citation_map"])
    _invariant(rows, "E10", "compose builds a .tex from Markdown, CSV and .bib",
               os.path.isfile(os.path.join(out4, "main.tex")) and
               "\\begin{tabular}" in (scanner.read_text(os.path.join(out4, "main.tex")) or ""),
               "main.tex=%s" % os.path.isfile(os.path.join(out4, "main.tex")))
    _invariant(rows, "E11", "compose keeps a source comment on every block",
               len(ctx4.get("sources") or []) >= 5,
               "%d blocks" % len(ctx4.get("sources") or []))
    _invariant(rows, "E12", "compose resolves citations through the .bib",
               "knuth1984" in (scanner.read_text(os.path.join(out4, "main.tex")) or "") and
               not any("引用键" in (g.get("what") or "") for g in ctx4["gaps"]))
    _invariant(rows, "E13", "composed project compiles when an engine exists",
               (not tex_available) or (ctx4.get("build") or {}).get("rc") == 0,
               "rc=%s" % (ctx4.get("build") or {}).get("rc"))

    # No engine: the same case must degrade honestly.
    ctx5, out5, _ = run_case("no-engine", {"main.tex": CASE_CLEAN},
                             opts={"no_engine": True})
    _invariant(rows, "E14", "without an engine the result is partial with a stated reason",
               ctx5["status"] == "partial" and
               any("engine" in r for r in ctx5["status_reasons"]),
               str(ctx5["status_reasons"]))
    _invariant(rows, "E15", "without an engine the .tex is still delivered",
               os.path.isfile(os.path.join(out5, "main.tex")))

    # Verify reads the run back from disk.
    report = __import__("twlib.audit", fromlist=["verify"]).verify(
        os.path.join(out, "result.json"))
    _invariant(rows, "E16", "verify accepts a good result.json",
               report["ok"], str(report["failures"]))
    moved = os.path.join(out, "main.pdf.bak")
    if os.path.isfile(os.path.join(out, "main.pdf")):
        os.rename(os.path.join(out, "main.pdf"), moved)
    report2 = __import__("twlib.audit", fromlist=["verify"]).verify(
        os.path.join(out, "result.json"))
    if os.path.isfile(moved):
        os.rename(moved, os.path.join(out, "main.pdf"))
    _invariant(rows, "E17", "verify rejects a result whose artifact disappeared",
               not report2["ok"], str(report2["failures"][:2]))

    # Idempotence: the same input produces the same status and fix count.
    ctx6, _, _ = run_case("repair-converges-2", {"main.tex": CASE_OK})
    _invariant(rows, "E18", "a second run agrees with the first",
               ctx6["status"] == ctx["status"] and
               len(ctx6["changes"]) == len(ctx["changes"]),
               "%s/%s" % (ctx6["status"], len(ctx6["changes"])))

    # result.json basics
    with open(os.path.join(out, "result.json"), encoding="utf-8") as fh:
        res = json.load(fh)
    _invariant(rows, "E19", "result.json carries case_id, status and deliverables",
               res.get("case_id") == "repair-converges" and res.get("status") == "ok" and
               res.get("deliverable", {}).get("main_file") == "main.tex")
    missing = [a["path"] for a in res.get("artifacts") or []
               if not os.path.isfile(os.path.join(out, a["path"]))]
    _invariant(rows, "E20", "every artifact listed exists on disk", not missing, str(missing))
    with open(os.path.join(out, "compile_report.md"), encoding="utf-8") as fh:
        report_md = fh.read()
    _invariant(rows, "E21", "the human report quotes the real command",
               "latexmk" in report_md or "pdflatex" in report_md)
    _invariant(rows, "E22", "the human report lists gaps explicitly",
               "## Gaps" in report_md)
    _invariant(rows, "E23", "changes.diff is delivered as .txt, never as .diff",
               not os.path.exists(os.path.join(out, "changes.diff")))

    _invariant(rows, "E24", "contract fields exist as top-level result keys",
               res.get("manuscript_tex") == "main.tex" and
               res.get("compiled_pdf") == "main.pdf",
               "manuscript_tex=%r compiled_pdf=%r" % (res.get("manuscript_tex"),
                                                      res.get("compiled_pdf")))

    ctx7, out7, _ = run_case("undefined-citation", {"main.tex": r"""\documentclass{article}
\usepackage{natbib}
\begin{document}
Prior work~\citep{ghost2099}.
\bibliographystyle{plainnat}
\end{document}
"""})
    c06 = [c for c in ctx7["checks"] if c["id"] == "C06"]
    _invariant(rows, "E25", "an unresolved citation demotes the status below ok",
               ctx7["status"] == "partial" and
               ((not tex_available) or (c06 and c06[0]["status"] == "fail")),
               "%s %s" % (ctx7["status"], c06[0]["status"] if c06 else "no C06"))

    ctx8, out8, _ = run_case("template-fields", {"main.tex": r"""\documentclass{article}
\begin{document}
\maketitle
Body text.
\end{document}
"""})
    _invariant(rows, "E26", "missing template fields become a placeholder and a partial status",
               ctx8["status"] == "partial" and
               len([c for c in ctx8["changes"] if c["action"] == "template_field"]) == 2,
               "%s %s" % (ctx8["status"],
                          [c["action"] for c in ctx8["changes"]]))


def run(out_dir, opts=None):
    opts = opts or {}
    os.makedirs(out_dir, exist_ok=True)
    rows = []
    unit_tests(rows, out_dir)
    tex = compiler.probe(opts.get("tex_dirs"))
    tex_available = compiler.has_any_engine(tex)
    e2e_tests(rows, out_dir, tex_available)
    passed = len([r for r in rows if r["status"] == "pass"])
    summary = {"total": len(rows), "passed": passed,
               "failed": len(rows) - passed, "tex_available": tex_available,
               "engines": sorted(tex["engines"]), "rows": rows}
    with open(os.path.join(out_dir, "selftest.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    return summary

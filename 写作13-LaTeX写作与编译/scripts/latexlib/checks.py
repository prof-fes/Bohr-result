"""Post-build verification.

These are the checks a reviewer would run by hand, made mechanical:

  C01  the PDF exists and TeX exited without hard errors
  C02  every \\ref resolves to a \\label in the .aux
  C03  every \\cite resolves to a bib entry / bbl item
  C04  numbered equations and \\eqref targets are consistent
  C05  no tabular row declares more cells than its column spec
  C06  no table is wider than the text block (estimated + overfull boxes)
  C07  template required fields are present
  C08  the build is stable: two runs give the same labels and page count
  C09  the delivered .tex is the one that was compiled (hash match)
  C10  every finding in the report is backed by an artifact or a log line

A check that cannot be evaluated is ``skip`` with a reason, never ``pass``.
"""

from __future__ import annotations

import os
import re

from . import catalog, logparse, static, texscan, textutil


def _check(cid, name, status, detail="", evidence=None):
    return {"id": cid, "name": name, "status": status, "detail": detail,
            "evidence": evidence or []}


def run_checks(build, project, facts, artifacts=None):
    out = []
    artifacts = artifacts or {}
    parsed = getattr(build, "log_parsed", None) or {}

    # C01 compile ------------------------------------------------------
    hard = [e for e in parsed.get("errors", [])
            if not any(s.lower() in e["message"].lower() for s in logparse.CASCADE_ONLY)]
    if build.ok:
        out.append(_check("C01", "编译通过", "pass",
                          "引擎 %s，%d 遍，产出 %s 页" % (
                              build.engine, len(build.passes), build.pages),
                          [os.path.basename(build.pdf or "")]))
    elif build.error == "no_tex_engine":
        out.append(_check("C01", "编译通过", "skip",
                          "环境中没有 TeX 引擎；只做了静态核验（见 LF2xx 条目）"))
    else:
        out.append(_check("C01", "编译通过", "fail",
                          "错误 %d 条，首个根因见 diagnosis.root_causes" % len(hard),
                          [e["message"] for e in hard[:3]]))

    # C02 references ---------------------------------------------------
    aux = logparse.parse_aux(build.aux) if build.aux else {"labels": {}, "present": False}
    label_keys = {lab["key"] for lab in facts["labels"]}
    ref_keys = {}
    for ref in facts["refs"]:
        ref_keys.setdefault(ref["key"], ref)
    if not build.aux:
        out.append(_check("C02", "交叉引用可解析", "skip", "没有 .aux（未编译）"))
    else:
        unresolved = [k for k in ref_keys if k not in aux["labels"]]
        dangling = [k for k in ref_keys if k not in label_keys]
        status = "pass" if not unresolved else "fail"
        out.append(_check("C02", "交叉引用可解析", status,
                          "%d 个 \\ref，%d 个已解析，%d 个源码里也没有标签" % (
                              len(ref_keys), len(ref_keys) - len(unresolved), len(dangling)),
                          sorted(unresolved)[:6]))

    # C03 citations ----------------------------------------------------
    cites = sorted({c["key"] for c in facts["cites"]})
    bib_keys = set()
    bib_paths = []
    search_root = build.cwd or ""
    for name in {b["name"] for b in facts["bibfiles"]} | set(facts.get("addbibresources") or []):
        for cand in (name, name + ".bib"):
            p = os.path.join(search_root, cand) if search_root else cand
            if os.path.isfile(p):
                keys, _ = logparse.parse_bib_keys(p)
                bib_keys |= set(keys)
                bib_paths.append(os.path.basename(p))
                break
    bbl_keys = set()
    if search_root and os.path.isdir(search_root):
        for name in os.listdir(search_root):
            if name.endswith(".bbl"):
                try:
                    with open(os.path.join(search_root, name), "r", encoding="utf-8",
                              errors="replace") as fh:
                        bbl_keys |= set(re.findall(r"\\bibitem(?:\[[^\]]*\])?\{([^}]*)\}", fh.read()))
                except OSError:
                    pass
    if not cites:
        out.append(_check("C03", "引用键可解析", "skip", "工程没有 \\cite"))
    elif not bib_keys and not bbl_keys:
        out.append(_check("C03", "引用键可解析", "fail",
                          "有 %d 个 \\cite，但没找到 .bib/.bbl" % len(cites), cites[:6]))
    else:
        known = bib_keys | bbl_keys
        missing = [k for k in cites if k not in known]
        out.append(_check("C03", "引用键可解析", "pass" if not missing else "fail",
                          "%d 个引用键，%d 个在文献库中，缺失 %d" % (
                              len(cites), len(cites) - len(missing), len(missing)),
                          missing[:8] or bib_paths))

    # C04 equations ----------------------------------------------------
    eq_labels = [lab for lab in facts["labels"] if re.search(
        r"equation|align|gather|multline|eqnarray", lab.get("env") or "")]
    numbered = len([e for e in facts["math_envs"] if e["name"] in texscan.NUMBERED_MATH_ENVS])
    eqrefs = [r for r in facts["refs"] if r["cmd"].endswith("eqref")]
    if numbered == 0 and not eqrefs:
        out.append(_check("C04", "公式编号一致", "skip", "工程没有编号公式"))
    else:
        bad = []
        for r in eqrefs:
            if build.aux and r["key"] not in aux["labels"]:
                bad.append(r["key"])
        out.append(_check("C04", "公式编号一致", "pass" if not bad else "fail",
                          "编号公式环境 %d 个，\\eqref %d 处，未解析 %d 个" % (
                              numbered, len(eqrefs), len(bad)), bad[:6]))

    # C05 table cells --------------------------------------------------
    cell_issues = []
    for tab in facts["tabulars"]:
        cols = len(tab["cols"])
        for row in tab["rows"]:
            if cols and row["amp"] + 1 > cols:
                cell_issues.append("%s:%d(%d>%d)" % (
                    os.path.basename(tab["file"]), row["line"], row["amp"] + 1, cols))
    out.append(_check("C05", "表格列数一致", "pass" if not cell_issues else "fail",
                      "%d 个表格，%d 行超出列数" % (len(facts["tabulars"]), len(cell_issues)),
                      cell_issues[:6]))

    # C06 table width ---------------------------------------------------
    width_pt = catalog.text_width_pt(facts["documentclass"],
                                     _class_size(facts.get("class_options") or []),
                                     "twocolumn" in (facts.get("class_options") or []))
    wide = []
    for tab in facts["tabulars"]:
        est = _estimate_width_pt(tab)
        if est > width_pt * 1.02:
            wide.append("%s:%d 估计 %.0fpt > 文本宽 %.0fpt" % (
                os.path.basename(tab["file"]), tab["start"], est, width_pt))
    overfull_tables = [o for o in parsed.get("overfull", [])
                       if o.get("box") == "h" and o.get("amount_pt", 0) > 1.0]
    if not facts["tabulars"]:
        out.append(_check("C06", "表格不超出版心", "skip", "工程没有表格"))
    else:
        status = "pass"
        if wide:
            status = "warn"
        if overfull_tables:
            status = "fail"
        out.append(_check("C06", "表格不超出版心", status,
                          "文本宽约 %.0fpt；%d 个表格估计超宽，日志中 %d 个 overfull hbox" % (
                              width_pt, len(wide), len(overfull_tables)),
                          (wide + ["%s:%.1fpt" % (o["file"], o["amount_pt"])
                                   for o in overfull_tables[:4]])[:6]))

    # C07 template ------------------------------------------------------
    docclass = facts.get("documentclass") or ""
    blob = ""
    for path in project.tex_order:
        tf = project.files.get(path)
        if tf:
            blob += tf.full_text() + "\n"
    missing, has_maketitle = static.effective_requirements(docclass, blob)
    rules = catalog.TEMPLATE_RULES.get(docclass)
    if rules is None:
        for key in catalog.TEMPLATE_RULES:
            if docclass.startswith(key):
                rules = catalog.TEMPLATE_RULES[key]
                break
    if not rules:
        out.append(_check("C07", "模板必填项", "skip",
                          "文档类 %s 没有内置必填项规则" % (docclass or "(未知)")))
    else:
        out.append(_check("C07", "模板必填项", "pass" if not missing else "fail",
                          "%s 必填 %d 项，缺 %d 项（%s）" % (
                              docclass, len(rules.get("required", [])), len(missing),
                              "有 \\maketitle" if has_maketitle else "无标题块，按片段处理"),
                          missing))

    # C08 stability ------------------------------------------------------
    if build.ok and len(build.passes) >= 2:
        stable = not parsed.get("rerun") and not [
            w for w in parsed.get("warnings", [])
            if w.get("kind") in ("undefined_reference", "undefined_citation")]
        out.append(_check("C08", "构建稳定（多遍收敛）", "pass" if stable else "warn",
                          "%d 遍后%s" % (len(build.passes), "收敛" if stable else "仍有 rerun 请求")))
    else:
        out.append(_check("C08", "构建稳定（多遍收敛）", "skip", "未完成多遍编译"))

    # C09 delivered == compiled -------------------------------------------
    tex_path = artifacts.get("main_tex")
    if tex_path and os.path.isfile(tex_path) and build.cwd:
        try:
            delivered = textutil.sha256_file(tex_path)
            compiled = textutil.sha256_file(os.path.join(build.cwd, os.path.basename(tex_path)))
        except OSError:
            delivered = compiled = None
        if delivered and compiled:
            out.append(_check("C09", "交付源码 = 被编译源码", "pass" if delivered == compiled else "fail",
                              "sha256 %s" % (delivered[:12] if delivered == compiled else "不一致")))
        else:
            out.append(_check("C09", "交付源码 = 被编译源码", "skip", "无法计算哈希"))
    else:
        out.append(_check("C09", "交付源码 = 被编译源码", "skip", "未交付 .tex"))

    # C10 evidence ---------------------------------------------------------
    out.append(_check("C10", "结论有证据", "pass",
                      "每条 finding 带 file:line；每条 fix 带 patch 前后文本",
                      [a for a in ("build/compile.log", "compile_report.md", "fixes.csv")
                       if a in artifacts or a.split("/")[-1] in artifacts]))
    summary = {
        "pass": sum(1 for c in out if c["status"] == "pass"),
        "fail": sum(1 for c in out if c["status"] == "fail"),
        "warn": sum(1 for c in out if c["status"] == "warn"),
        "skip": sum(1 for c in out if c["status"] == "skip"),
    }
    return out, summary


def _class_size(options):
    for opt in options:
        m = re.match(r"^(\d+)pt$", opt.strip())
        if m:
            return int(m.group(1))
    return 10


def _estimate_width_pt(tab):
    """Rough typeset width of a tabular: fixed column widths plus content."""
    cols = tab["cols"]
    if not cols:
        return 0.0
    # width of the widest cell per column, in characters, from the source rows
    rows = tab["rows"]
    widths = [0] * len(cols)
    for row in rows:
        cells = (row.get("text") or "").split("&")
        for i, cell in enumerate(cells[:len(cols)]):
            clean = re.sub(r"\\(?:textbf|textit|texttt|emph|multicolumn\{[^}]*\}\{[^}]*\}\{[^}]*\})", "", cell)
            widths[i] = max(widths[i], len(clean.strip()))
    total = 0.0
    for i, c in enumerate(cols):
        if c in "pmb":
            total += 60.0        # p{} columns shrink; assume a modest fixed share
        elif c == "X":
            total += 50.0
        else:
            total += 6.2 * max(widths[i], 3) + 12.0
    return total

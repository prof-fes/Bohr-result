"""Orchestration: ingest -> build -> diagnose -> repair -> compile -> verify.

The loop is the product.  One round is:

    static preflight (no TeX)  ->  compile  ->  parse the whole log
        ->  group errors into root causes  ->  plan fixes  ->  apply  ->  repeat

Two safety properties are enforced here rather than trusted:

* a fix is applied at most once per signature, so a wrong repair cannot spin;
* every round re-scans the patched tree, so a fix that silently failed to apply
  is visible instead of being counted as a success.
"""

from __future__ import annotations

import difflib
import os
import shutil
import time

from . import (caseio, checks, compose, engine, logparse, repair, report,
               static, texscan, textutil)

SKILL_VERSION = "1.0.0"


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def run(input_path, out_dir, work_dir=None, opts=None):
    opts = opts or {}
    t0 = time.time()
    work_dir = work_dir or os.path.join(out_dir, "..", "work")
    work_dir = os.path.abspath(work_dir)
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    ctx = {
        "skill_version": SKILL_VERSION,
        "case_id": None, "status": "failed", "status_reasons": [], "mode": None,
        "artifacts": {}, "fixes": [], "gaps": [], "sources": [], "checks": [],
        "diagnosis": {"errors": [], "root_causes": [], "warnings": []},
        "uncertainty": {}, "build": {}, "toolchain": {}, "reproduce": {},
        "contract_fields": [], "input": {},
    }

    case = caseio.load_case(input_path)
    ctx["case_id"] = case["case_id"]
    ctx["contract_fields"] = case["contract_fields"]
    ctx["input"] = {
        "path": os.path.abspath(input_path) if input_path else None,
        "case_dir": case["case_dir"],
        "declared_inputs": [textutil.rel(p, case["case_dir"]) for p in case["declared_inputs"]],
        "materials": [m["rel"] for m in case["materials"]],
        "contract_fields": case["contract_fields"],
        "warnings": case["warnings"],
    }
    for msg in case["warnings"]:
        ctx["gaps"].append({"what": "case 输入", "where": case["case_dir"], "why": msg})
    for miss in case["missing_declared"]:
        ctx["gaps"].append({"what": "声明的材料不存在", "where": miss,
                            "why": "case.json 声明了该文件，但目录里没有"})

    # ---- toolchain ------------------------------------------------------
    tex = engine.probe(opts.get("tex_dirs"))
    toolchain = {name: info["path"] for name, info in tex["engines"].items()}
    toolchain.update(tex["tools"])
    ctx["toolchain"] = {
        "engines": {k: v.get("version") for k, v in tex["engines"].items()},
        "engine_paths": {k: v.get("path") for k, v in tex["engines"].items()},
        "tools": tex["tools"],
        "distribution": tex["distribution"],
        "texmfdist": tex["kpathsea"],
    }
    if opts.get("mock_engine"):
        toolchain = _install_mock(opts["mock_engine"], toolchain)
        tex["engines"].setdefault("pdflatex", {"path": toolchain["pdflatex"],
                                               "version": "mocktex (test double)"})
        ctx["toolchain"]["mock_engine"] = opts["mock_engine"]
        ctx["toolchain"]["engines"] = {k: v.get("version") for k, v in tex["engines"].items()}

    # ---- project --------------------------------------------------------
    main_tex, tex_files, proj_notes = caseio.find_tex_project(case["case_dir"], case["materials"])
    build_dir = os.path.join(work_dir, "build")
    if os.path.isdir(build_dir):
        shutil.rmtree(build_dir, ignore_errors=True)
    os.makedirs(build_dir, exist_ok=True)
    src_root = case["case_dir"] if case["case_dir"] else work_dir
    engine.copy_tree(src_root, build_dir, extra_skip=("build", "out", "output"))

    composed = None
    if main_tex:
        ctx["mode"] = "repair"
        rel_main = textutil.rel(main_tex, case["case_dir"])
        staged = os.path.join(build_dir, rel_main)
        if not os.path.isfile(staged):
            staged = os.path.join(build_dir, os.path.basename(main_tex))
            textutil.write_text(staged, textutil.read_text(main_tex, "")[0])
        main_path = staged
        ctx["deliverable"] = {"main_file": os.path.basename(rel_main)}
        for note in proj_notes:
            ctx["gaps"].append({"what": "主文件判定", "where": rel_main, "why": note})
    else:
        ctx["mode"] = "compose"
        composed = compose.compose(case, build_dir)
        main_path = composed["main_path"]
        ctx["sources"] = composed["sources"]
        ctx["gaps"].extend(composed["gaps"])
        for note in composed["notes"]:
            ctx["gaps"].append({"what": "材料处理方式", "where": "compose", "why": note})
        ctx["deliverable"] = {"main_file": "main.tex"}
        if not case["materials"]:
            ctx["gaps"].append({"what": "材料", "where": case["case_dir"],
                                "why": "case 目录里没有任何材料文件"})

    # keep a pristine copy for the diff
    baseline = {}
    for path in textutil.walk_files(build_dir):
        if path.lower().endswith((".tex", ".bib", ".cls", ".sty")):
            baseline[path] = textutil.read_text(path, "")[0]

    if not main_path or not os.path.isfile(main_path):
        ctx["status"] = "failed"
        ctx["status_reasons"].append("没有可编译的 .tex 主文件，也没有可写的材料")
        _finalize(ctx, case, out_dir, build_dir, None, t0)
        return ctx

    # ---- engine choice --------------------------------------------------
    facts0 = _scan(build_dir, main_path)
    pkg_names = [p["name"] for p in facts0["packages"]]
    chosen, why = engine.choose_engine(list(tex["engines"].keys()), facts0["documentclass"],
                                       pkg_names, opts.get("engine"))
    ctx["reproduce"]["engine_reasons"] = why
    if not tex["engines"] and not opts.get("mock_engine"):
        ctx["gaps"].append({"what": "TeX 引擎", "where": "环境",
                            "why": "未找到 latexmk/pdflatex/xelatex/lualatex/tectonic；"
                                   "只做静态核验，编译路径未执行"})

    # ---- build + repair rounds -----------------------------------------
    rounds = []
    seen_fix_keys = set()
    build = None
    first_findings = []
    first_errors = []
    for rnd in range(1, int(opts.get("max_rounds", 3)) + 1):
        project, facts = _rescan(build_dir, main_path)
        findings, sstats = static.run_static(project, facts, build_dir)
        if rnd == 1:
            first_findings = findings
        planned = []
        if rnd == 1:
            planned = repair.plan_from_static(findings, facts, chosen)
        applied = repair.apply_plans(build_dir, main_path, planned, build_dir)
        for item in applied:
            item["round"] = rnd
            item["n"] = len(ctx["fixes"]) + 1
            item["source"] = "static_preflight"
            ctx["fixes"].append(item)
            if item.get("action") == "add_template_field":
                ctx["gaps"].append({
                    "what": "模板必填项占位：%s" % item.get("after", "")[:60],
                    "where": rel_main_of(main_path, build_dir),
                    "why": "模板要求该字段，但材料里没有内容可填；已插入 TODO 占位",
                    "needs": "作者补写该字段"})
            if item.get("action") == "placeholder_graphic":
                ctx["gaps"].append({
                    "what": "图片缺失：%s" % item.get("after", ""),
                    "where": rel_main_of(main_path, build_dir),
                    "why": "原文引用的图片不在材料里；已生成带标注的占位图",
                    "needs": "作者提供原图"})
            if item.get("needs_install"):
                ctx["gaps"].append({
                    "what": "宏包缺失：%s" % item["needs_install"],
                    "where": rel_main_of(main_path, build_dir),
                    "why": item.get("reason", "环境里没有该宏包"),
                    "needs": "安装宏包，或提供等价的 .sty"})
        for item in planned:
            seen_fix_keys.add(_fix_key(item))

        if not chosen:
            rounds.append({"round": rnd, "skipped": "no_engine",
                           "static_findings": len(findings)})
            build = engine.BuildResult()
            build.error = "no_tex_engine"
            build.engine = None
            build.cwd = os.path.dirname(main_path)
            break

        if os.path.isfile(main_path) and rnd == 1 and opts.get("listfiles"):
            # opt-in only: editing the source to learn package versions would make
            # the delivered file differ from the author's, which is worse than
            # losing the version table.  Versions otherwise come from the log's
            # own "Package: <name> <date> <version>" lines.
            engine.write_listfiles(main_path)
        build = engine.compile_project(
            build_dir, rel_main_of(main_path, build_dir), chosen,
            {"max_passes": opts.get("max_passes", 4),
             "timeout": opts.get("timeout", 180),
             "shell_escape": engine.needs_shell_escape(pkg_names),
             "toolchain": toolchain})
        parsed = getattr(build, "log_parsed", None) or logparse.parse_tex_log("", "")
        if rnd == 1:
            first_errors = list(parsed.get("errors") or [])
        roots = logparse.summarize_errors(parsed.get("errors") or [])
        rounds.append({
            "round": rnd, "engine": chosen, "ok": build.ok,
            "error": build.error, "passes": len(build.passes),
            "errors": len(parsed.get("errors") or []),
            "root_causes": len(roots), "static_findings": len(findings),
            "fixes_attempted": len([a for a in applied if a.get("applied")]),
        })
        if build.ok:
            break
        err_plans = repair.plan_from_errors(parsed, facts, toolchain, chosen)
        fresh = []
        for plan in err_plans:
            key = _fix_key(plan)
            if key in seen_fix_keys:
                continue
            seen_fix_keys.add(key)
            fresh.append(plan)
        if not fresh:
            break
        applied2 = repair.apply_plans(build_dir, main_path, fresh, build_dir)
        got = 0
        for item in applied2:
            item["round"] = rnd
            item["n"] = len(ctx["fixes"]) + 1
            item["source"] = "compile_log"
            ctx["fixes"].append(item)
            got += 1 if item.get("applied") else 0
            if item.get("needs_install"):
                ctx["gaps"].append({
                    "what": "宏包缺失：%s" % item["needs_install"],
                    "where": os.path.basename(main_path),
                    "why": item.get("reason", "环境里没有该宏包"),
                    "needs": "安装宏包，或提供等价的 .sty"})
        if got == 0:
            break

    # ---- final scan, checks, deliverables -------------------------------
    project, facts = _rescan(build_dir, main_path)
    findings, sstats = static.run_static(project, facts, build_dir)
    parsed = getattr(build, "log_parsed", None) or logparse.parse_tex_log("", "")
    roots = logparse.summarize_errors(parsed.get("errors") or [])

    # copy source deliverables first so C09 compares the delivered file
    deliver = _copy_deliverables(build_dir, out_dir, main_path, case["case_dir"], baseline)
    ctx["artifacts"].update(deliver)
    if build.pdf:
        pdf_dst = os.path.join(out_dir, os.path.basename(build.pdf))
        shutil.copy2(build.pdf, pdf_dst)
        ctx["artifacts"]["pdf"] = pdf_dst
    if build.log:
        log_dst = os.path.join(out_dir, "build_compile.log")
        shutil.copy2(build.log, log_dst)
        ctx["artifacts"]["log"] = log_dst
    stdout_path = os.path.join(out_dir, "build_stdout.txt")
    textutil.write_text(stdout_path, (build.stdout or "")[-20000:] +
                        ("\n--- stderr ---\n" + (build.stderr or "")[-8000:] if build.stderr else ""))
    ctx["artifacts"]["build_stdout"] = stdout_path
    if build.aux:
        shutil.copy2(build.aux, os.path.join(out_dir, "main.aux"))
        ctx["artifacts"]["aux"] = os.path.join(out_dir, "main.aux")

    check_list, check_summary = checks.run_checks(build, project, facts, ctx["artifacts"])
    ctx["checks"] = check_list
    ctx["check_summary"] = check_summary
    ctx["diagnosis"] = {
        "errors": parsed.get("errors") or [],
        "root_causes": roots,
        "warnings": parsed.get("warnings") or [],
        "overfull": parsed.get("overfull") or [],
        "static_findings": findings,
        "initial_findings": first_findings,
        "initial_errors": first_errors,
        "static_stats": sstats,
        "rounds": rounds,
    }
    ctx["build"] = {
        "engine": build.engine, "engine_path": build.engine_path,
        "command": build.command, "cwd": "work/build",
        "passes": build.passes, "pages": build.pages,
        "duration_s": round(build.duration_s, 2), "returncode": build.returncode,
        "ok": build.ok, "error": build.error,
        "pdf_sha256": getattr(build, "pdf_sha256", None),
        "tex_version": (parsed.get("version") or None),
        "distribution": parsed.get("distribution") or tex["distribution"],
        "packages_used": parsed.get("packages") or [],
        "files_read": parsed.get("files") or [],
    }
    ctx["pages"] = build.pages
    ctx["uncertainty"] = {
        "no_engine": not chosen,
        "static_findings_open": len([f for f in findings if f["severity"] == "error"]),
        "unresolved_refs": [w["key"] for w in (parsed.get("warnings") or [])
                            if w.get("kind") == "undefined_reference"],
        "unresolved_cites": [w["key"] for w in (parsed.get("warnings") or [])
                             if w.get("kind") == "undefined_citation"],
        "left_for_author": [g["what"] for g in ctx["gaps"]],
    }
    ctx["reproduce"] = {
        "command": " ".join(build.command or []) or "(no engine)",
        "cwd": "work/build",
        "passes": len(build.passes),
        "engine": build.engine,
        "distribution": ctx["build"]["distribution"],
        "env_summary": "%s; %s" % (
            ctx["build"]["distribution"] or "未知发行版",
            ", ".join(sorted((ctx["toolchain"].get("engines") or {}).keys())) or "无引擎"),
        "notes": ["max_print_line=1000, error_line=254 固定，保证日志可解析",
                  "构建在 work/build 的副本上进行，输入目录不被改写"],
    }
    ctx["refs"] = _refs_view(facts, build)
    ctx["citations"] = _cite_view(facts, build_dir)
    ctx["tables"] = _tables_view(facts)
    ctx["equations"] = _equations_view(facts)
    ctx["summary"] = _summary_text(ctx)
    ctx["refs"] = ctx["refs"]
    ctx["warnings"] = parsed.get("warnings") or []
    ctx["artifacts_list"] = sorted(ctx["artifacts"].keys())

    # diff of everything we changed in the source
    diff_path = _write_diff(baseline, build_dir, out_dir)
    if diff_path:
        ctx["artifacts"]["diff"] = diff_path
    ctx["out_dir"] = out_dir

    ctx["status"], ctx["status_reasons"] = _decide_status(ctx, build, findings, check_summary)
    result = report.build_result(ctx)
    report.write_reports(out_dir, ctx, result)
    _log_run(ctx, out_dir, t0)
    return ctx


def rel_main_of(main_path, build_dir):
    try:
        return os.path.relpath(main_path, build_dir).replace("\\", "/")
    except ValueError:
        return os.path.basename(main_path)


def _fix_key(plan):
    return (plan.get("action"), plan.get("package") or plan.get("option") or
            plan.get("name") or plan.get("target") or plan.get("char") or
            plan.get("field") or plan.get("delta") or plan.get("missing") or "")


def _scan(build_dir, main_path):
    project = texscan.TexProject()
    project.root = build_dir
    project.main = main_path
    project.tex_order = [main_path]
    project.add(main_path, textutil.read_text(main_path, "")[0])
    facts = texscan.extract(project)
    return facts


def _rescan(build_dir, main_path):
    """Scan the whole build tree, main file first, following \\input/\\include."""
    project = texscan.TexProject()
    project.root = build_dir
    project.main = main_path
    seen = set()
    order = []

    def visit(path):
        if path in seen or not os.path.isfile(path):
            return
        seen.add(path)
        order.append(path)
        text, _ = textutil.read_text(path, "")
        project.add(path, text)
        for m in texscan.INCLUDE_RE.finditer(text):
            target = m.group(1).strip()
            if "#" in target or "\\" in target:
                continue
            for cand in (target, target + ".tex"):
                p = cand if os.path.isabs(cand) else os.path.join(build_dir, cand)
                if os.path.isfile(p) and p not in seen:
                    visit(os.path.abspath(p))
                    break

    visit(main_path)
    for path in textutil.walk_files(build_dir):
        if path.lower().endswith((".tex", ".ltx")) and path not in seen:
            # only include files that are not obviously standalone documents
            text, _ = textutil.read_text(path, "")
            if "\\documentclass" not in text:
                visit(path)
    project.tex_order = order
    facts = texscan.extract(project)
    return project, facts


def _copy_deliverables(build_dir, out_dir, main_path, case_dir, baseline):
    """Copy editable sources into out_dir, preserving relative structure."""
    arts = {}
    main_norm = os.path.normcase(os.path.abspath(main_path))
    rel_main = os.path.relpath(main_path, build_dir).replace("\\", "/")
    dst_main = os.path.join(out_dir, rel_main)
    textutil.write_text(dst_main, textutil.read_text(main_path, "")[0])
    arts["main_tex"] = dst_main
    for path in textutil.walk_files(build_dir):
        if path.lower().endswith((".tex", ".bib", ".cls", ".sty", ".bst")):
            if os.path.normcase(os.path.abspath(path)) == main_norm:
                continue
            rel = os.path.relpath(path, build_dir).replace("\\", "/")
            dst = os.path.join(out_dir, rel)
            textutil.write_text(dst, textutil.read_text(path, "")[0])
            if path.lower().endswith(".bib"):
                arts.setdefault("bib", dst)
    for sub in ("figures", "images", "figs"):
        src = os.path.join(build_dir, sub)
        if os.path.isdir(src):
            shutil.copytree(src, os.path.join(out_dir, sub), dirs_exist_ok=True)
    return arts


def _write_diff(baseline, build_dir, out_dir):
    chunks = []
    changed = 0
    for path, old in sorted(baseline.items()):
        new_path = path
        if not os.path.isfile(new_path):
            continue
        new = textutil.read_text(new_path, "")[0]
        if new == old:
            continue
        changed += 1
        rel = os.path.relpath(new_path, build_dir).replace("\\", "/")
        diff = difflib.unified_diff(old.split("\n"), new.split("\n"),
                                    fromfile="a/" + rel, tofile="b/" + rel, lineterm="", n=2)
        chunks.extend(diff)
    if not chunks:
        return None
    path = os.path.join(out_dir, "changes.diff")
    textutil.write_text(path, "\n".join(chunks) + "\n")
    return path


def _refs_view(facts, build):
    aux = logparse.parse_aux(build.aux) if build.aux else {"labels": {}}
    out = []
    for ref in facts["refs"]:
        key = ref["key"]
        resolved = aux["labels"].get(key)
        out.append({"key": key, "file": os.path.basename(ref["file"]), "line": ref["line"],
                    "cmd": ref["cmd"],
                    "resolved": bool(resolved),
                    "number": (resolved or {}).get("number")})
    return out


def _cite_view(facts, build_dir):
    known = set()
    for b in facts["bibfiles"]:
        for cand in (b["name"], b["name"] + ".bib"):
            p = os.path.join(build_dir, cand)
            if os.path.isfile(p):
                keys, _ = logparse.parse_bib_keys(p)
                known |= set(keys)
    out = []
    for c in facts["cites"]:
        out.append({"key": c["key"], "file": os.path.basename(c["file"]),
                    "line": c["line"], "in_bib": c["key"] in known})
    return out


def _tables_view(facts):
    out = []
    for tab in facts["tabulars"]:
        cols = len(tab["cols"])
        bad = [r["line"] for r in tab["rows"] if cols and r["amp"] + 1 > cols]
        out.append({"file": os.path.basename(tab["file"]), "line": tab["start"],
                    "env": tab["env"], "spec": tab["spec"], "columns": cols,
                    "rows": len(tab["rows"]), "overflow_rows": bad})
    return out


def _equations_view(facts):
    out = []
    for e in facts["math_envs"]:
        out.append({"env": e["name"], "file": os.path.basename(e["file"]),
                    "line": e["line"],
                    "numbered": e["name"] in texscan.NUMBERED_MATH_ENVS})
    return out


def _summary_text(ctx):
    b = ctx.get("build") or {}
    return ("模式 %s；引擎 %s；%d 遍；%s 页；硬错误 %d；自动修复 %d 处；检查 %s" % (
        ctx.get("mode"), b.get("engine") or "无", len(b.get("passes") or []),
        b.get("pages") if b.get("pages") is not None else "—",
        len((ctx.get("diagnosis") or {}).get("errors") or []),
        sum(1 for f in (ctx.get("fixes") or []) if f.get("applied")),
        ctx.get("check_summary")))


def _decide_status(ctx, build, findings, check_summary):
    reasons = []
    if build.ok:
        status = "ok"
        if check_summary.get("fail"):
            status = "partial"
            reasons.append("编译通过，但有 %d 项机器检查未通过" % check_summary["fail"])
    elif build.error == "no_tex_engine":
        status = "partial"
        reasons.append("环境中没有 TeX 引擎：.tex 已产出并通过静态核验，但没有编译产物")
    elif ctx["artifacts"].get("main_tex"):
        status = "partial"
        reasons.append("编译未通过（%s）：已交付可编辑源码与全部诊断，未伪造 PDF" % (
            build.error or "unknown"))
    else:
        status = "failed"
        reasons.append("没有产出可编辑的 .tex")
    static_errors = [f for f in findings if f["severity"] == "error"]
    if static_errors and status == "ok":
        status = "partial"
        reasons.append("编译通过，但静态核验仍有 %d 条 error 级问题" % len(static_errors))
    hard_gaps = [g for g in ctx["gaps"] if g.get("what") in
                 ("声明的材料不存在", "没有可写材料", "材料为空")]
    if hard_gaps and status == "ok":
        status = "partial"
        reasons.append("材料有缺口：%s" % hard_gaps[0].get("why"))
    if not reasons:
        reasons.append("编译通过，检查无失败项，证据齐全")
    return status, reasons


def _log_run(ctx, out_dir, t0):
    path = os.path.join(out_dir, "run.log")
    lines = ["latexforge run @ %s" % _now(),
             "case: %s  mode: %s  status: %s" % (ctx.get("case_id"), ctx.get("mode"), ctx.get("status")),
             "elapsed: %.2fs" % (time.time() - t0)]
    for r in (ctx.get("diagnosis") or {}).get("rounds") or []:
        lines.append("round %s: %s" % (json_dump(r), ""))
    textutil.write_text(path, "\n".join(lines) + "\n")


def json_dump(obj):
    import json
    return json.dumps(obj, ensure_ascii=False)


def _install_mock(spec, toolchain):
    """Test hook: run ``python <spec>`` as if it were pdflatex."""
    import sys
    toolchain = dict(toolchain)
    wrapper = os.path.join(os.path.dirname(os.path.abspath(spec)), "mocktex.cmd")
    if os.name == "nt":
        textutil.write_text(wrapper, '@echo off\r\n"%s" "%s" %%*\r\n' % (sys.executable, os.path.abspath(spec)))
    else:
        wrapper = os.path.join(os.path.dirname(os.path.abspath(spec)), "mocktex")
        textutil.write_text(wrapper, '#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, os.path.abspath(spec)))
        try:
            os.chmod(wrapper, 0o755)
        except OSError:
            pass
    toolchain["pdflatex"] = wrapper
    toolchain["mocktex"] = wrapper
    return toolchain

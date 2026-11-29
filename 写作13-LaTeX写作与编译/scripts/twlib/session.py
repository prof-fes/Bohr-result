"""The run loop.

    inspect -> stage a build copy -> static preflight -> compile
            -> read the whole log -> group root causes -> repair -> repeat
            -> check the delivered files -> write evidence

Two properties are enforced rather than promised: a repair is applied at most
once per signature (a wrong fix cannot spin), and every claim in the report is
re-checked from disk before it is written.
"""

from __future__ import annotations

import difflib
import os
import shutil
import time

from . import audit, compiler, evidence, input_case, mender, preflight, scanner, texlog, writer

MAX_ROUNDS = 4


def _rel(path, root):
    return os.path.relpath(path, root).replace("\\", "/")


def run(input_path, out_dir, work_dir=None, opts=None):
    opts = opts or {}
    t0 = time.time()
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    work_dir = os.path.abspath(work_dir or _default_work(out_dir))
    os.makedirs(work_dir, exist_ok=True)
    build_dir = os.path.join(work_dir, "build")
    if os.path.isdir(build_dir):
        shutil.rmtree(build_dir, ignore_errors=True)
    os.makedirs(build_dir, exist_ok=True)

    case = input_case.load(input_path, default_root=opts.get("default_input") or "/input")
    ctx = {
        "case_id": case["case_id"], "status": "failed", "status_reasons": [],
        "mode": None, "out_dir": out_dir, "work_dir": work_dir,
        "case": case, "input": {
            "path": os.path.abspath(input_path) if input_path else None,
            "case_dir": case["case_dir"],
            "declared": case["declared"],
            "missing_declared": case["missing_declared"],
            "materials": [m["rel"] for m in case["materials"]],
            "contract_fields": case["contract_fields"],
        },
        "findings": [], "changes": [], "gaps": [], "sources": [],
        "contract_fields": case["contract_fields"],
        "deliverable": {}, "artifacts": [], "inventory": None, "diff": "",
    }
    for miss in case["missing_declared"]:
        ctx["gaps"].append({"what": "声明的材料不存在", "where": miss,
                            "why": "case.json 声明了该文件，但目录里没有",
                            "needs": "补齐材料或确认路径"})
    for note in case["warnings"]:
        ctx["gaps"].append({"what": "输入", "where": case["case_dir"], "why": note})

    if not case["case_dir"] or not os.path.isdir(case["case_dir"]):
        # A missing input is a client error: say so instead of walking the
        # current directory and inventing a manuscript from unrelated files.
        ctx["status"] = "failed"
        ctx["status_reasons"].append(
            "input path does not exist or is not a directory: %s"
            % (case["case_dir"] or input_path or opts.get("default_input")))
        build = _empty_build(build_dir, None)
        build["build_dir"] = build_dir
        ctx["build"] = build
        ctx["checks"] = audit.run_checks(ctx)
        ctx["root_causes"] = []
        _finish(ctx, case, out_dir, build_dir, build, None, t0)
        return ctx

    # ---- stage the build copy -------------------------------------------
    root = case["case_dir"]
    main_rel = input_case.find_main(case) if root else None
    if main_rel:
        ctx["mode"] = "repair"
        compiler.copy_tree(root, build_dir)
        staged = os.path.join(build_dir, main_rel)
        if not os.path.isfile(staged):
            # the main file lived outside the copied tree; copy it explicitly
            os.makedirs(os.path.dirname(staged) or build_dir, exist_ok=True)
            shutil.copy2(os.path.join(root, main_rel), staged)
        ctx["deliverable"] = {"main_file": main_rel}
    else:
        ctx["mode"] = "compose"
        composed = writer.compose(case, build_dir)
        main_rel = composed["main_rel"]
        ctx["sources"] = composed["sources"]
        ctx["gaps"].extend(composed["gaps"])
        ctx["compose_placeholders"] = composed.get("placeholders") or []
        ctx["deliverable"] = {"main_file": main_rel}
        ctx["contract_fields"] = case["contract_fields"]
        if not case["materials"] and not case.get("inline"):
            ctx["status_reasons"].append("no material to compose from")

    if not main_rel or not os.path.isfile(os.path.join(build_dir, main_rel)):
        ctx["status"] = "failed"
        ctx["status_reasons"].append("no .tex project and no writable material")
        _finish(ctx, case, out_dir, build_dir, None, None, t0)
        return ctx

    # ---- toolchain ------------------------------------------------------
    tex = compiler.probe(opts.get("tex_dirs"))
    ctx["tex"] = tex
    use_engine = not opts.get("no_engine")

    # ---- rounds ---------------------------------------------------------
    seen_fixes = set()
    seen_errors = set()
    rounds = []
    build = None
    chosen = None
    project = scanner.scan_project(build_dir, main_rel)
    for rnd in range(1, int(opts.get("max_rounds", MAX_ROUNDS)) + 1):
        project = scanner.scan_project(build_dir, main_rel)
        findings, stats = preflight.run(project, build_dir)
        ctx["findings"] = findings
        static_plans = mender.plan_from_findings(findings, build_dir) if rnd == 1 else []
        applied = mender.apply(build_dir, main_rel, static_plans, build_dir) if static_plans else []
        for item in applied:
            item["round"] = rnd
            item["source"] = "static_preflight"
            item["where"] = item.get("where") or "%s:%s" % (item.get("rel") or main_rel,
                                                            item.get("line") or 0)
            ctx["changes"].append(item)
            if item["action"] == "template_field":
                ctx["gaps"].append({"what": "模板必填项 %s" % item.get("field"),
                                    "where": item["where"],
                                    "why": "模板要求该字段但材料未提供，已插入 ASCII TODO 占位",
                                    "needs": "作者补写"})
            if item["action"] == "placeholder_graphic":
                ctx["gaps"].append({"what": "图片来源 %s" % item.get("name"),
                                    "where": item["where"],
                                    "why": "材料中没有该图，已生成带标注的占位 PDF/PNG",
                                    "needs": "作者提供原图"})
            if item["action"] == "needs_install":
                ctx["gaps"].append({"what": "宏包 %s" % item.get("package"),
                                    "where": item["where"],
                                    "why": "环境未安装且无已知替代",
                                    "needs": "安装宏包或提供 .sty"})

        if rnd == 1:
            packages = [p["name"] for p in project.packages]
            chosen, why = compiler.choose_engine(tex, (project.documentclass or {}).get("name"),
                                                 packages, opts.get("engine"))
            ctx["engine_reason"] = why
            if chosen is None:
                ctx["gaps"].append({"what": "TeX 引擎", "where": "environment",
                                    "why": why + "；只做静态核验，编译未执行",
                                    "needs": "安装 TeX Live 或提供可用的 latexmk/pdflatex"})
        if not chosen or not use_engine:
            rounds.append({"round": rnd, "skipped": "no_engine",
                           "static_findings": len(findings)})
            build = _empty_build(build_dir, main_rel)
            break

        build = compiler.build(build_dir, main_rel, chosen, {
            "timeout": opts.get("timeout", 180),
            "max_passes": opts.get("max_passes", 4),
            "latexmk": opts.get("latexmk", True),
        })
        facts = build.get("log_facts") or {}
        errors = [e for e in facts.get("errors", []) if not e.get("cascade")]
        rounds.append({"round": rnd, "rc": build.get("rc"),
                       "errors": len(errors), "passes": len(build.get("passes") or []),
                       "static_findings": len(findings),
                       "fixes": len(applied)})
        if build.get("timed_out"):
            ctx["status_reasons"].append("compile timed out after %ss" % opts.get("timeout", 180))
            break
        if build.get("rc") == 0 and not errors and not _rerun_needed(facts):
            break
        log_plans = mender.plan_from_log(facts, build_dir, project, build_dir)
        fresh = []
        for plan in log_plans:
            sig = (plan["action"], plan.get("package"), plan.get("option"),
                   plan.get("rel"), plan.get("line"))
            if sig in seen_fixes:
                continue
            seen_fixes.add(sig)
            fresh.append(plan)
        for e in errors:
            seen_errors.add(texlog.error_signature(e))
        if not fresh:
            break
        applied = mender.apply(build_dir, main_rel, fresh, build_dir)
        for plan in fresh:
            if plan["action"] == "needs_install":
                ctx["gaps"].append({"what": "宏包 %s" % plan.get("package"),
                                    "where": "%s:%s" % (main_rel, plan.get("line") or 0),
                                    "why": plan.get("reason") or "环境未安装且无已知替代",
                                    "needs": "安装宏包或提供 .sty"})
            elif plan["action"] == "needs_review":
                ctx["gaps"].append({"what": "缺失的辅助文件",
                                    "where": "%s:%s" % (main_rel, plan.get("line") or 0),
                                    "why": plan.get("reason") or "引擎需要的文件不存在",
                                    "needs": "重新生成或由作者提供"})
        for item in applied:
            item["round"] = rnd + 1
            item["source"] = "compile_log"
            item["where"] = item.get("where") or "%s:%s" % (item.get("rel") or main_rel,
                                                            item.get("line") or 0)
            ctx["changes"].append(item)
        if not applied:
            break

    # ---- final state ----------------------------------------------------
    project = scanner.scan_project(build_dir, main_rel)
    final_findings, _ = preflight.run(project, build_dir)
    ctx["findings"] = final_findings
    ctx["project"] = project
    if build is None:
        build = _empty_build(build_dir, main_rel)
    build["build_dir"] = build_dir
    ctx["build"] = build
    ctx["inventory"] = evidence.inventory(project)
    ctx["diff"] = _diff(root, build_dir, main_rel)
    ctx["artifacts"] = []

    # ---- status ---------------------------------------------------------
    _decide_status(ctx, build, final_findings, compose=(ctx["mode"] == "compose"))
    evidence.stage_deliverables(ctx)
    ctx["artifacts"] = evidence.provisional_artifacts(ctx)
    ctx["checks"] = audit.run_checks(ctx)
    failed_checks = [c for c in ctx["checks"] if c["status"] == "fail"]
    if ctx["status"] == "ok" and failed_checks:
        ctx["status"] = "partial"
        ctx["status_reasons"].append(
            "%d post-build check(s) failed: %s"
            % (len(failed_checks), ", ".join(c["id"] for c in failed_checks)))
    ctx["root_causes"] = _root_causes(final_findings, build)
    ctx["duration_s"] = round(time.time() - t0, 2)
    _finish(ctx, case, out_dir, build_dir, build, chosen, t0)
    return ctx


def _rerun_needed(facts):
    if facts.get("rerun"):
        return True
    return any(w["kind"] in ("undefined_reference", "undefined_citation", "rerun_required")
               for w in facts.get("warnings", []))


def _empty_build(build_dir, main_rel):
    return {"engine": None, "driver": None, "command": None, "passes": [],
            "rc": None, "pdf": None, "pdf_pages": None, "pdf_sha256": None,
            "log": None, "log_facts": {}, "build_dir": build_dir,
            "main": main_rel, "timed_out": False, "error": "no_engine"}


def _decide_status(ctx, build, findings, compose=False):
    reasons = ctx["status_reasons"]
    hard = [f for f in findings if f.get("severity") == "error"]
    if build.get("engine") is None:
        reasons.append("no TeX engine on PATH: static verification only, no PDF was produced")
    else:
        if build.get("timed_out"):
            reasons.append("compile timed out; the last log was kept")
        elif build.get("rc") != 0:
            reasons.append("the engine exited with code %s" % build.get("rc"))
        facts = build.get("log_facts") or {}
        errs = [e for e in facts.get("errors", []) if not e.get("cascade")]
        if errs:
            reasons.append("%d compiler error(s) remain in the final log" % len(errs))
        if not build.get("pdf"):
            reasons.append("no PDF was produced")
    if hard:
        reasons.append("%d error-level preflight finding(s) remain" % len(hard))
    placeholders = [c for c in ctx["changes"] if c["action"] == "placeholder_graphic"]
    if placeholders:
        reasons.append("%d figure placeholder(s) were generated" % len(placeholders))
    template = [c for c in ctx["changes"] if c["action"] == "template_field"]
    if template:
        reasons.append("%d template field placeholder(s) need author input" % len(template))
    if ctx.get("compose_placeholders"):
        reasons.append("composed manuscript carries TODO placeholder(s): %s"
                       % ", ".join(ctx["compose_placeholders"]))
    if compose and not ctx.get("sources"):
        reasons.append("composed manuscript has no source mapping")
    status = "ok"
    if reasons:
        status = "partial"
    if ctx.get("mode") == "repair" and not os.path.isfile(
            os.path.join((ctx.get("build") or {}).get("build_dir") or "",
                         ctx["deliverable"]["main_file"])):
        status = "failed"
        reasons.append("no deliverable source")
    ctx["status"] = status
    ctx["status_reasons"] = reasons


def _root_causes(findings, build):
    groups = preflight.group_by_root(findings)
    rows = []
    for g in groups:
        first = g["first"]
        rows.append({"code": g["code"], "root": g["root"], "severity": g["severity"],
                     "count": g["count"], "where": first["where"],
                     "message": first["message"]})
    facts = build.get("log_facts") or {}
    by_cat = {}
    for e in facts.get("errors", []):
        if e.get("cascade"):
            continue
        by_cat.setdefault(e.get("category") or "other", []).append(e)
    for cat, errs in sorted(by_cat.items()):
        first = errs[0]
        rows.append({"code": "LF1xx", "root": cat, "severity": "error",
                     "count": len(errs),
                     "where": "%s:%s" % (first.get("file"), first.get("line")),
                     "message": first.get("message")})
    return rows


def _diff(root, build_dir, main_rel):
    """Unified diff of the source files that changed."""
    chunks = []
    if not root or not os.path.isdir(root):
        return ""
    for dirpath, dirnames, filenames in os.walk(build_dir):
        dirnames[:] = [d for d in dirnames if d.lower() not in ("__pycache__", ".git")]
        for name in sorted(filenames):
            if not name.lower().endswith((".tex", ".bib", ".cls", ".sty")):
                continue
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, build_dir).replace("\\", "/")
            before_path = os.path.join(root, rel)
            after = scanner.read_text(full) or ""
            before = scanner.read_text(before_path) if os.path.isfile(before_path) else ""
            if before == after:
                continue
            d = difflib.unified_diff(before.split("\n"), after.split("\n"),
                                     fromfile="a/" + rel, tofile="b/" + rel, lineterm="")
            chunks.append("\n".join(d))
    return "\n".join(chunks)


def _finish(ctx, case, out_dir, build_dir, build, chosen, t0):
    if build is not None:
        build["build_dir"] = build_dir
        ctx["build"] = build
    if "checks" not in ctx:
        ctx["checks"] = audit.run_checks(ctx)
    if "root_causes" not in ctx:
        ctx["root_causes"] = _root_causes(ctx.get("findings") or [], ctx.get("build") or {})
    result = evidence.write_outputs(ctx)
    ctx["result"] = result
    return ctx


def _default_work(out_dir):
    for cand in ("/app/work", os.path.join(os.path.dirname(out_dir), "work")):
        try:
            os.makedirs(cand, exist_ok=True)
            return cand
        except OSError:
            continue
    return os.path.join(out_dir, "_work")

#!/usr/bin/env python3
"""latexforge command line.

    probe      what this machine can typeset with
    contract   what the case asks for, and whether the material can satisfy it
    analyze    static preflight only (no TeX): every predictable error, with lines
    run        contract -> write/repair -> compile -> diagnose -> verify -> deliver
    build      compile only (no repair), for a quick "does it build at all"
    check      re-run the machine checks against an existing result.json
    verify     re-read the delivered files from disk and audit the claims made
    explain    expand one finding / fix / error by id
    selftest   invariant suite (synthetic fixtures; no network, no TeX needed)

Exit codes: 0 ok, 3 partial, 2 failed, 4 verification failed, 5 bad arguments.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from latexlib import (catalog, caseio, checks, engine, logparse, pipeline,
                      report, repair, static, texscan, textutil)
from latexlib import selftest as selftest_mod

EXIT = {"ok": 0, "partial": 3, "failed": 2}


def _fix_console():
    """Keep non-ASCII diagnostics from killing the run on a GBK/cp1252 console."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


_fix_console()


def _emit(obj, as_json):
    if as_json:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
    else:
        sys.stdout.write(_human(obj) + "\n")


def _human(obj):
    if isinstance(obj, str):
        return obj
    lines = []
    for key, val in obj.items():
        if isinstance(val, (dict, list)):
            lines.append("%s: %s" % (key, json.dumps(val, ensure_ascii=False)[:400]))
        else:
            lines.append("%s: %s" % (key, val))
    return "\n".join(lines)


# ---------------------------------------------------------------------------


def cmd_probe(args):
    info = engine.probe()
    if args.json:
        _emit(info, True)
        return 0
    print("TeX engines")
    if not info["engines"]:
        print("  (none found) — probe looked on PATH and in the usual TeX Live /"
              " MiKTeX install locations")
    for name, meta in info["engines"].items():
        print("  %-10s %s" % (name, meta.get("path")))
        print("             %s" % (meta.get("version") or ""))
    print("tools")
    for name, path in info["tools"].items():
        print("  %-10s %s" % (name, path))
    print("distribution: %s" % (info["distribution"] or "unknown"))
    print("texmf dist:   %s" % (info["kpathsea"] or "unknown"))
    print("python:       %s" % sys.version.split()[0])
    return 0


def cmd_contract(args):
    case = caseio.load_case(args.input)
    main_tex, tex_files, notes = caseio.find_tex_project(case["case_dir"], case["materials"])
    routable, unroutable = [], []
    for field in case["contract_fields"]:
        hit = None
        for pattern, key, kind in report.ROUTES:
            import re as _re
            if _re.search(pattern, _re.sub(r"[^a-z0-9]+", "_", field.lower()).strip("_")):
                hit = key
                break
        (routable if hit else unroutable).append({"field": field, "artifact": hit})
    out = {
        "case_id": case["case_id"],
        "case_dir": case["case_dir"],
        "mode": "repair" if main_tex else ("compose" if case["materials"] else "failed"),
        "main_tex": textutil.rel(main_tex, case["case_dir"]) if main_tex else None,
        "tex_files": [textutil.rel(p, case["case_dir"]) for p in tex_files],
        "contract_fields": case["contract_fields"],
        "routable_fields": routable,
        "unroutable_fields": unroutable,
        "materials": [{"rel": m["rel"], "kind": m["kind"], "bytes": m["bytes"]} for m in case["materials"]],
        "missing_declared": case["missing_declared"],
        "notes": notes + case["warnings"],
        "task_excerpt": textutil.clip(case["task_text"], 600),
    }
    if args.json:
        _emit(out, True)
        return 0
    print("case:      %s" % out["case_id"])
    print("mode:      %s" % out["mode"])
    print("main tex:  %s" % out["main_tex"])
    print("materials: %d" % len(out["materials"]))
    for m in out["materials"][:12]:
        print("  %-8s %-40s %8d B" % (m["kind"], m["rel"], m["bytes"]))
    print("contract:  %d field(s)" % len(case["contract_fields"]))
    for r in routable:
        print("  ok    %-28s -> %s" % (r["field"], r["artifact"]))
    for r in unroutable:
        print("  ??    %-28s (no artifact route; will be null + missing)" % r["field"])
    if case["missing_declared"]:
        print("declared but missing: %s" % ", ".join(case["missing_declared"]))
    return 0


def cmd_analyze(args):
    case = caseio.load_case(args.input)
    out_dir = os.path.abspath(args.out or os.path.join(os.getcwd(), "analysis"))
    os.makedirs(out_dir, exist_ok=True)
    main_tex, tex_files, notes = caseio.find_tex_project(case["case_dir"], case["materials"])
    if not main_tex:
        payload = {"case_id": case["case_id"], "mode": "compose",
                   "findings": [], "notes": notes,
                   "message": "没有 .tex 工程；run 会走 compose 模式"}
        textutil.write_json(os.path.join(out_dir, "analysis.json"), payload)
        _emit(payload, args.json)
        return 3
    project, facts = pipeline._rescan(case["case_dir"], main_tex)
    findings, stats = static.run_static(project, facts, case["case_dir"])
    by_code = {}
    for f in findings:
        by_code.setdefault(f["id"], []).append(f)
    payload = {
        "case_id": case["case_id"],
        "mode": "repair",
        "main_tex": textutil.rel(main_tex, case["case_dir"]),
        "documentclass": facts["documentclass"],
        "packages": [p["name"] for p in facts["packages"]],
        "stats": stats,
        "counts_by_code": {k: len(v) for k, v in sorted(by_code.items())},
        "findings": findings,
        "notes": notes,
    }
    textutil.write_json(os.path.join(out_dir, "analysis.json"), payload)
    textutil.csv_write(os.path.join(out_dir, "findings.csv"),
                       [[f["id"], f["severity"], f["file"], f["line"], f["message"]]
                        for f in findings],
                       ["id", "severity", "file", "line", "message"])
    if args.json:
        _emit(payload, True)
    else:
        print("case:      %s" % case["case_id"])
        print("main:      %s" % payload["main_tex"])
        print("class:     %s" % (facts["documentclass"] or "?"))
        print("packages:  %d" % len(facts["packages"]))
        print("findings:  %d (error %d, warning %d, note %d)" % (
            len(findings),
            sum(1 for f in findings if f["severity"] == "error"),
            sum(1 for f in findings if f["severity"] == "warning"),
            sum(1 for f in findings if f["severity"] == "note")))
        for code, n in sorted(payload["counts_by_code"].items()):
            print("  %-6s %3d" % (code, n))
        print("")
        for f in findings[:25]:
            print("  %s %s:%s  %s" % (f["id"], f["file"], f["line"], textutil.clip(f["message"], 110)))
        if len(findings) > 25:
            print("  ... %d more (see %s)" % (len(findings) - 25,
                                              os.path.join(out_dir, "findings.csv")))
    return 0


def cmd_run(args):
    out_dir = os.path.abspath(args.out or os.path.join(os.getcwd(), "output"))
    work_dir = os.path.abspath(args.work or os.path.join(out_dir, "..", "work"))
    opts = {"max_rounds": args.max_rounds, "max_passes": args.max_passes,
            "timeout": args.timeout, "engine": args.engine,
            "mock_engine": args.mock_engine}
    ctx = pipeline.run(args.input, out_dir, work_dir, opts)
    result = textutil.read_json(os.path.join(out_dir, "result.json"), {}) or {}
    if args.json:
        _emit(result, True)
    else:
        print("status:  %s" % result.get("status"))
        for r in result.get("status_reasons") or []:
            print("  - %s" % r)
        print("mode:    %s" % result.get("mode"))
        print("build:   engine=%s passes=%s pages=%s ok=%s" % (
            (result.get("build") or {}).get("engine"),
            len((result.get("build") or {}).get("passes") or []),
            (result.get("build") or {}).get("pages"),
            (result.get("build") or {}).get("ok")))
        print("checks:  %s" % json.dumps(result.get("check_summary") or {}, ensure_ascii=False))
        print("fixes:   %d applied of %d recorded" % (
            sum(1 for f in result.get("changes") or [] if f.get("applied")),
            len(result.get("changes") or [])))
        print("missing contract fields: %s" % [m.get("field") for m in
                                               (result.get("output_contract") or {}).get("missing") or []])
        print("output:  %s" % out_dir)
    return EXIT.get(result.get("status"), 2)


def cmd_build(args):
    case = caseio.load_case(args.input)
    main_tex, tex_files, notes = caseio.find_tex_project(case["case_dir"], case["materials"])
    if not main_tex:
        print("no .tex project found; nothing to build", file=sys.stderr)
        return 2
    work = os.path.abspath(args.work or os.path.join(os.getcwd(), "work"))
    build_dir = os.path.join(work, "build")
    engine.copy_tree(case["case_dir"], build_dir)
    rel = textutil.rel(main_tex, case["case_dir"])
    staged = os.path.join(build_dir, rel)
    tex = engine.probe()
    toolchain = {k: v["path"] for k, v in tex["engines"].items()}
    toolchain.update(tex["tools"])
    chosen, why = engine.choose_engine(list(tex["engines"].keys()), None, [], args.engine)
    if not chosen:
        print("no TeX engine available", file=sys.stderr)
        return 2
    build = engine.compile_project(build_dir, pipeline.rel_main_of(staged, build_dir), chosen,
                                   {"max_passes": args.max_passes, "timeout": args.timeout,
                                    "toolchain": toolchain})
    payload = build.to_dict()
    parsed = getattr(build, "log_parsed", None) or {}
    payload["errors"] = parsed.get("errors") or []
    payload["warnings_count"] = len(parsed.get("warnings") or [])
    if args.json:
        _emit(payload, True)
    else:
        print("engine:   %s" % build.engine)
        print("command:  %s" % " ".join(build.command))
        print("passes:   %d" % len(build.passes))
        print("ok:       %s  (%s)" % (build.ok, build.error))
        print("pages:    %s" % build.pages)
        for e in payload["errors"][:10]:
            print("  %s %s:%s  %s" % (e["id"], os.path.basename(e["file"]), e["line"], e["message"]))
    return 0 if build.ok else 3


def cmd_check(args):
    result = textutil.read_json(args.result, None)
    if not result:
        print("result.json unreadable: %s" % args.result, file=sys.stderr)
        return 5
    case = caseio.load_case(args.input or (result.get("input") or {}).get("case_dir"))
    main = os.path.join(os.path.dirname(os.path.abspath(args.result)),
                        os.path.basename((result.get("artifacts") or {}).get("main_tex") or ""))
    if not os.path.isfile(main):
        print("main .tex not found next to result.json", file=sys.stderr)
        return 4
    project, facts = pipeline._rescan(os.path.dirname(main), main)
    build = pipeline.engine.BuildResult()
    build.ok = (result.get("build") or {}).get("ok")
    build.aux = os.path.join(os.path.dirname(main), "main.aux")
    build.passes = (result.get("build") or {}).get("passes") or []
    build.log_parsed = {"errors": (result.get("diagnosis") or {}).get("errors") or [],
                        "warnings": (result.get("diagnosis") or {}).get("warnings") or [],
                        "overfull": (result.get("diagnosis") or {}).get("overfull") or []}
    checks_list, summary = checks.run_checks(build, project, facts,
                                            {"main_tex": main})
    if args.json:
        _emit({"checks": checks_list, "summary": summary}, True)
    else:
        for c in checks_list:
            print("%-4s %-24s %-5s %s" % (c["id"], c["name"], c["status"], c["detail"]))
        print("summary: %s" % json.dumps(summary))
    return 0 if summary.get("fail", 0) == 0 else 4


def cmd_verify(args):
    from latexlib import verify as verify_mod
    report_obj = verify_mod.verify(args.result, args.input)
    if args.json:
        _emit(report_obj, True)
    else:
        print("verdict: %s" % report_obj["verdict"])
        for line in report_obj["lines"]:
            print("  %s %s" % ("ok  " if line["ok"] else "FAIL", line["what"]))
            if line.get("detail"):
                print("       %s" % line["detail"])
    out = os.path.join(os.path.dirname(os.path.abspath(args.result)), "verification.json")
    textutil.write_json(out, report_obj)
    return 0 if report_obj["verdict"] == "pass" else 4


def cmd_explain(args):
    result = textutil.read_json(args.result, None)
    if not result:
        print("result.json unreadable", file=sys.stderr)
        return 5
    needle = args.id
    hits = []
    diag = result.get("diagnosis") or {}
    for i, f in enumerate(diag.get("static_findings") or []):
        if needle.lower() in json.dumps(f, ensure_ascii=False).lower() or needle == f.get("id"):
            hits.append({"type": "static_finding", "index": i + 1, "item": f})
    for i, e in enumerate(diag.get("errors") or []):
        if needle.lower() in json.dumps(e, ensure_ascii=False).lower() or needle == e.get("id"):
            hits.append({"type": "tex_error", "index": i + 1, "item": e})
    for i, r in enumerate(diag.get("root_causes") or []):
        if needle.lower() in json.dumps(r, ensure_ascii=False).lower():
            hits.append({"type": "root_cause", "index": i + 1, "item": r})
    for i, c in enumerate(result.get("changes") or []):
        if needle.lower() in json.dumps(c, ensure_ascii=False).lower() or needle == str(c.get("n")):
            hits.append({"type": "change", "index": i + 1, "item": c})
    for i, c in enumerate(result.get("checks") or []):
        if needle.upper() == c.get("id"):
            hits.append({"type": "check", "index": i + 1, "item": c})
    if not hits:
        print("no entry matched %r" % needle, file=sys.stderr)
        return 2
    if args.json:
        _emit(hits, True)
        return 0
    for h in hits[:8]:
        print("[%s #%d]" % (h["type"], h["index"]))
        item = h["item"]
        for key in ("id", "category", "file", "line", "message", "root_cause", "why",
                    "action", "confidence", "reason", "before", "after", "status",
                    "detail", "evidence"):
            if key in item and item[key] not in (None, "", []):
                print("  %-11s %s" % (key, item[key]))
        print("")
    return 0


def cmd_bench(args):
    from latexlib import bench as bench_mod
    out = os.path.abspath(args.out or os.path.join(os.getcwd(), "benchmark"))
    summary = bench_mod.run(out, engine_name=args.engine, verbose=not args.quiet,
                            mock_engine=args.mock_engine)
    if args.json:
        _emit(summary, True)
    else:
        print("benchmark: %d/%d compiled, %d/%d expectations met; engine=%s" % (
            summary["compile_ok"], summary["cases"],
            summary["must_satisfied"], summary["must_total"], summary.get("engine")))
        print("report: %s" % os.path.join(out, "benchmark.md"))
    return 0 if summary["must_satisfied"] == summary["must_total"] else 4


def cmd_selftest(args):
    out = os.path.abspath(args.out or os.path.join(os.getcwd(), "selftest"))
    ok, total, failures = selftest_mod.run(out, verbose=not args.quiet)
    print("selftest: %d/%d invariants passed" % (total - len(failures), total))
    for f in failures:
        print("  FAIL %s" % f)
    return 0 if not failures else 4


def main(argv=None):
    ap = argparse.ArgumentParser(prog="latexforge", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("probe"); p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("contract")
    p.add_argument("--input", required=True); p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_contract)

    p = sub.add_parser("analyze")
    p.add_argument("--input", required=True); p.add_argument("--out")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("run")
    p.add_argument("--input", required=True); p.add_argument("--out")
    p.add_argument("--work"); p.add_argument("--engine")
    p.add_argument("--max-rounds", type=int, default=3)
    p.add_argument("--max-passes", type=int, default=4)
    p.add_argument("--timeout", type=int, default=180)
    p.add_argument("--mock-engine", help="test hook: use this script as the TeX engine")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("build")
    p.add_argument("--input", required=True); p.add_argument("--work")
    p.add_argument("--engine"); p.add_argument("--max-passes", type=int, default=4)
    p.add_argument("--timeout", type=int, default=180)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("check")
    p.add_argument("--result", required=True); p.add_argument("--input")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("verify")
    p.add_argument("--result", required=True); p.add_argument("--input")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("explain")
    p.add_argument("--result", required=True); p.add_argument("--id", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_explain)

    p = sub.add_parser("selftest")
    p.add_argument("--out"); p.add_argument("--quiet", action="store_true")
    p.set_defaults(func=cmd_selftest)

    p = sub.add_parser("bench")
    p.add_argument("--out"); p.add_argument("--engine")
    p.add_argument("--mock-engine", help="test hook: use this script as the TeX engine")
    p.add_argument("--quiet", action="store_true"); p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_bench)

    args = ap.parse_args(argv)
    if not getattr(args, "func", None):
        ap.print_help()
        return 5
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130
    except SystemExit:
        raise
    except Exception as exc:
        import traceback
        traceback.print_exc()
        sys.stderr.write("latexforge: internal error: %s\n" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())

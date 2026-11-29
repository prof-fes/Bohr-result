#!/usr/bin/env python3
"""texwright command line.

    probe     what TeX is installed here
    inspect   what the case asks for and what is wrong, without writing
    build     repair or compose, compile, verify, and write the deliverables
    verify    re-read result.json and test its claims
    selftest  run the invariant suite
    bench     run the fault fixtures and the naive-vs-skill comparison

Exit codes: 0 ok, 3 partial, 2 failed, 4 verification failed, 5 usage, 1 bug.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from twlib import audit, compiler, evidence, input_case, preflight, scanner, session  # noqa: E402


def _print(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=1))


def cmd_probe(args):
    tex = compiler.probe(args.tex_dir)
    if args.json:
        _print(tex)
        return 0
    print("TeX toolchain")
    if not tex["engines"]:
        print("  no engine found on PATH")
    for name, info in sorted(tex["engines"].items()):
        print("  %-9s %s" % (name, info["path"]))
        if info.get("version"):
            print("            %s" % info["version"])
    print("  tools     %s" % ", ".join(sorted(tex["tools"])) or "none")
    print("  dist      %s" % (tex["distribution"] or "unknown"))
    print("  texmf     %s" % (tex["texmfdist"] or "unknown"))
    print("  python    %s" % tex["python"])
    return 0


def cmd_inspect(args):
    case = input_case.load(args.input, default_root=args.default_input)
    main = input_case.find_main(case)
    report = {
        "case_id": case["case_id"],
        "case_dir": case["case_dir"],
        "mode": "repair" if main else "compose",
        "main_file": main,
        "materials": [m["rel"] for m in case["materials"]],
        "declared": case["declared"],
        "missing_declared": case["missing_declared"],
        "contract_fields": case["contract_fields"],
        "warnings": case["warnings"],
    }
    root = case["case_dir"] or "."
    if main:
        project = scanner.scan_project(root, main)
        findings, stats = preflight.run(project, root)
        report["project"] = {
            "documentclass": project.documentclass,
            "packages": [p["name"] for p in project.packages],
            "tex_files": sorted(project.files),
            "labels": len(project.labels),
            "refs": len(project.refs),
            "citations": len(set(c["name"] for c in project.cites)),
            "tables": len(project.tabulars),
            "bib_files": project.bib_files,
        }
        report["stats"] = stats
        report["findings"] = [
            {"code": f["code"], "severity": f["severity"], "where": f["where"],
             "message": f["message"], "root": f["root"],
             "fixable": bool(f.get("fix"))} for f in findings]
    if args.json:
        _print(report)
        return 0
    print("case      %s" % report["case_id"])
    print("mode      %s" % report["mode"])
    print("main      %s" % (main or "(none: compose from materials)"))
    print("materials %s" % ", ".join(report["materials"])[:300])
    if report["missing_declared"]:
        print("MISSING   %s" % ", ".join(report["missing_declared"]))
    print("contract  %s" % ", ".join(report["contract_fields"]))
    if main:
        print("class     %s" % ((project.documentclass or {}).get("name")))
        print("packages  %s" % ", ".join(report["project"]["packages"])[:300])
        print("")
        print("%-6s %-28s %s" % ("SEVERITY", "WHERE", "MESSAGE"))
        for f in report["findings"]:
            print("%-6s %-28s %s" % (f["severity"], f["where"], f["message"][:110]))
        if not report["findings"]:
            print("no static finding")
    return 0


def cmd_build(args):
    try:
        ctx = session.run(args.input, args.out, args.work, {
            "engine": args.engine,
            "max_rounds": args.max_rounds,
            "max_passes": args.max_passes,
            "timeout": args.timeout,
            "no_engine": args.no_engine,
            "latexmk": not args.no_latexmk,
            "default_input": args.default_input,
            "tex_dirs": args.tex_dir,
        })
    except Exception as exc:  # never leave the harness without a result.json
        import traceback
        trace = traceback.format_exc()
        case_id = None
        try:
            case_id = input_case.load(args.input,
                                      default_root=args.default_input)["case_id"]
        except Exception:
            pass
        os.makedirs(args.out, exist_ok=True)
        result = {
            "skill": "texwright", "skill_version": evidence.SKILL_VERSION,
            "case_id": case_id, "status": "failed",
            "status_reasons": ["internal error: %s: %s" % (type(exc).__name__, exc)],
            "mode": None, "deliverable": {"main_file": None}, "artifacts": [],
            "build": {}, "diagnosis": {"findings": [], "root_causes": []},
            "changes": [], "checks": [], "sources": [], "gaps": [],
            "uncertainty": {"internal_error": trace[-2000:]},
            "reproduce": {}, "output_contract": {"fields": [], "satisfied": [],
                                                 "missing": [], "empty": [], "routes": {}},
        }
        try:
            evidence.write_json(os.path.join(args.out, "result.json"), result)
        except Exception:
            pass
        print("status    failed")
        print("  reason  internal error: %s: %s" % (type(exc).__name__, exc))
        print(trace)
        return 1
    result = ctx.get("result") or {}
    if args.json:
        _print(result)
    else:
        print("status    %s" % result.get("status"))
        for reason in result.get("status_reasons") or []:
            print("  reason  %s" % reason)
        build = result.get("build") or {}
        print("engine    %s (%s)" % (build.get("engine") or "none",
                                     build.get("distribution") or "unknown"))
        print("command   %s" % (build.get("command") or "-"))
        print("passes    %d" % len(build.get("passes") or []))
        print("pdf       %s (%s pages)" % (build.get("pdf") or "-", build.get("pdf_pages")))
        print("changes   %d" % len(result.get("changes") or []))
        for change in result.get("changes") or []:
            print("  - %-22s %-24s %s" % (change.get("action"), change.get("where"),
                                            (change.get("reason") or "")[:70]))
        checks = result.get("checks") or []
        failed = [c for c in checks if c["status"] == "fail"]
        print("checks    %d/%d pass, %d fail, %d skip" % (
            len([c for c in checks if c["status"] == "pass"]), len(checks), len(failed),
            len([c for c in checks if c["status"] == "skip"])))
        for check in failed:
            print("  FAIL    %s %s: %s" % (check["id"], check["name"], check["detail"]))
        print("output    %s" % os.path.abspath(args.out))
        print("result    %s" % os.path.join(os.path.abspath(args.out), "result.json"))
    status = (ctx.get("status") or "failed").lower()
    return 0 if status == "ok" else (3 if status == "partial" else 2)


def cmd_verify(args):
    report = audit.verify(args.result, args.out)
    if args.json:
        _print(report)
    else:
        print("verify    %s" % ("PASS" if report["ok"] else "FAIL"))
        for failure in report["failures"]:
            print("  - %s" % failure)
    return 0 if report["ok"] else 4


def cmd_selftest(args):
    from twlib import selftest
    summary = selftest.run(args.out, {"tex_dirs": args.tex_dir})
    if args.json:
        _print(summary)
    else:
        for row in summary["rows"]:
            print("%-5s %-6s %s" % (row["status"].upper(), row["code"], row["name"]))
            if row["status"] != "pass" and row.get("detail"):
                print("            %s" % row["detail"])
        print("")
        print("selftest: %d/%d invariants passed (TeX engine: %s)" % (
            summary["passed"], summary["total"],
            ", ".join(summary["engines"]) if summary["tex_available"] else "none"))
    return 0 if summary["failed"] == 0 else 4


def cmd_bench(args):
    from twlib import bench
    summary = bench.run(args.out, {"tex_dirs": args.tex_dir})
    if args.json:
        _print(summary)
    else:
        print("%-24s %-8s %-8s %-10s %-8s" % ("fixture", "expect", "skill", "naive", "fixes"))
        for row in summary["rows"]:
            print("%-24s %-8s %-8s %-10s %-8s" % (
                row["case"], row["expected"], row["skill_status"],
                row["naive_status"], row["fixes"]))
        print("")
        print("skill: %d/%d compiled; naive: %d/%d compiled" % (
            summary["skill_compiled"], summary["total"],
            summary["naive_compiled"], summary["total"]))
        print("mean wall time: skill %.1fs, naive %.1fs" % (
            summary["skill_seconds"], summary["naive_seconds"]))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="texwright", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--tex-dir", default=None, help="extra directory holding TeX binaries")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("probe", help="report installed TeX engines and tools")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("inspect", help="read the case and run static preflight (no writes)")
    p.add_argument("--input", default=None, help="case.json, case directory or .tex file")
    p.add_argument("--default-input", default="/input")
    p.set_defaults(func=cmd_inspect)

    p = sub.add_parser("build", help="repair or compose, compile and write the deliverables")
    p.add_argument("--input", default=None)
    p.add_argument("--out", default="/app/output")
    p.add_argument("--work", default=None)
    p.add_argument("--engine", default=None, choices=["latexmk", "pdflatex", "xelatex",
                                                      "lualatex", "tectonic"])
    p.add_argument("--max-rounds", type=int, default=4)
    p.add_argument("--max-passes", type=int, default=4)
    p.add_argument("--timeout", type=int, default=180)
    p.add_argument("--no-engine", action="store_true", help="static verification only")
    p.add_argument("--no-latexmk", action="store_true", help="drive the engine directly")
    p.add_argument("--default-input", default="/input")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("run", help="alias of build")
    p.add_argument("--input", default=None)
    p.add_argument("--out", default="/app/output")
    p.add_argument("--work", default=None)
    p.add_argument("--engine", default=None)
    p.add_argument("--max-rounds", type=int, default=4)
    p.add_argument("--max-passes", type=int, default=4)
    p.add_argument("--timeout", type=int, default=180)
    p.add_argument("--no-engine", action="store_true")
    p.add_argument("--no-latexmk", action="store_true")
    p.add_argument("--default-input", default="/input")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("verify", help="re-read result.json and test its claims")
    p.add_argument("--result", default="/app/output/result.json")
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("selftest", help="run the invariant suite")
    p.add_argument("--out", default="/tmp/texwright-selftest")
    p.set_defaults(func=cmd_selftest)

    p = sub.add_parser("bench", help="run the fault fixtures and the naive baseline")
    p.add_argument("--out", default="/tmp/texwright-bench")
    p.set_defaults(func=cmd_bench)

    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 5
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

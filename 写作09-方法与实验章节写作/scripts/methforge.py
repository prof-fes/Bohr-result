#!/usr/bin/env python3
"""paper-methods command line: probe / contract / analyze / run / check / verify.

Every command is safe to call twice.  ``contract`` and ``analyze`` write nothing
outside ``--out``; ``run`` writes the deliverable, in two steps: an honest
placeholder ``result.json`` first, then the real one.  A crash therefore never
leaves the harness with no result at all.

Exit codes are stable so an agent can branch on them:

    0  ok
    3  partial (read status_reasons)
    2  nothing readable / run failed
    4  verification failed
    5  bad usage
    1  internal error
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from methlib import pipeline                     # noqa: E402
from methlib import textutil as T                # noqa: E402
from methlib import verify as verify_mod         # noqa: E402

EXIT_OK = 0
EXIT_PARTIAL = 3
EXIT_NOTHING = 2
EXIT_VERIFY = 4
EXIT_USAGE = 5


def _print(payload):
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _status_exit(status):
    return {"ok": EXIT_OK, "partial": EXIT_PARTIAL, "failed": EXIT_NOTHING}.get(status, EXIT_OK)


def cmd_probe(args):
    from methlib import pdftext  # noqa: F401 - import check
    import methlib
    payload = {
        "skill": "paper-methods",
        "version": methlib.__version__,
        "python": sys.version.split()[0],
        "cwd": os.getcwd(),
        "skill_dir": str(HERE.parent),
        "dependencies": {"third_party": [], "note": "pure standard library"},
        "capabilities": {
            "case_json": True,
            "inline_prose": True,
            "formats": ["pdf", "md", "txt", "tex", "rst", "docx", "xlsx", "csv",
                        "json", "yaml", "toml", "ini", "env", "log", "py", "sh"],
            "languages": ["zh", "en"],
        },
        "modules": sorted(methlib.__all__),
    }
    _print(payload)
    return EXIT_OK


def cmd_contract(args):
    analysis = pipeline.analyze(args.input, language=args.lang)
    fields = (analysis.case.output_contract or {}).get("fields") or []
    routable, unroutable = [], []
    for field in fields:
        value, kind = pipeline.route_field(field, {})
        key = pipeline._norm_field(field)
        if key in pipeline.ROUTES or value is not None:
            routable.append(field)
        else:
            unroutable.append(field)
    payload = {
        "case_id": analysis.case.case_id,
        "input": analysis.case.to_dict(),
        "output_contract": {"fields": fields, "routable": routable,
                            "unroutable": unroutable},
        "language": analysis.language,
        "brief": analysis.brief,
        "material": [m.to_dict() for m in analysis.case.materials],
        "readable": bool(analysis.case.materials),
        "status": analysis.status,
        "status_reasons": analysis.status_reasons,
        "counts": analysis.to_dict()["counts"],
        "task_excerpt": (analysis.case.task_text or "")[:1200],
    }
    _print(payload)
    return 0 if analysis.case.materials else EXIT_NOTHING


def cmd_analyze(args):
    analysis = pipeline.analyze(args.input, language=args.lang)
    payload = analysis.to_dict()
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        T.write_json(out / "analysis.json", payload)
        payload["written"] = str(out / "analysis.json")
    _print(payload)
    return _status_exit(analysis.status)


def cmd_run(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    try:
        analysis = pipeline.analyze(args.input, language=args.lang)
    except Exception as exc:                     # noqa: BLE001 - reported, not hidden
        traceback.print_exc()
        pipeline._write_partial(out, "case", "case resolution failed: %s: %s" % (
            type(exc).__name__, exc))
        return EXIT_NOTHING
    try:
        result = pipeline.run(analysis, out, verify_after=not args.no_verify)
    except Exception as exc:                     # noqa: BLE001 - reported, not hidden
        traceback.print_exc()
        pipeline._write_partial(out, analysis.case.case_id,
                                "run failed: %s: %s" % (type(exc).__name__, exc))
        return EXIT_NOTHING
    summary = {
        "status": result.get("status"),
        "case_id": result.get("case_id"),
        "out": str(out.resolve()),
        "counts": result.get("counts"),
        "artifacts": sorted(result.get("artifacts", {}).keys()),
        "verification": (result.get("verification") or {}).get("status"),
        "status_reasons": result.get("status_reasons"),
    }
    _print(summary)
    return _status_exit(result.get("status"))


def cmd_check(args):
    target = Path(args.dir)
    if not target.is_dir():
        _print({"error": "not a directory: %s" % target})
        return EXIT_USAGE
    analysis = pipeline.analyze(args.input, language=args.lang)
    report = pipeline.check_dir(target, analysis)
    _print(report.to_dict())
    return EXIT_OK if report.status == "pass" else EXIT_VERIFY


def cmd_verify(args):
    path = Path(args.result) if args.result else None
    out = path.parent if path and path.is_file() else Path(args.dir or ".")
    analysis = None
    if args.input:
        analysis = pipeline.analyze(args.input, language=args.lang)
    report = verify_mod.check_case(out, analysis)
    if args.out:
        T.write_json(Path(args.out), report.to_dict())
    _print(report.to_dict())
    return EXIT_OK if report.status == "pass" else EXIT_VERIFY


def cmd_explain(args):
    """Show one ledger entry: a parameter, dataset, step, result, gap or claim."""
    path = Path(args.result) if args.result else None
    out = path.parent if path else Path(".")
    wanted = (args.id or "").strip()
    if not wanted:
        _print({"error": "--id is required (for example P03, D01, S02, R01, G02, C007)"})
        return EXIT_USAGE
    for name, key in (("parameters.json", "entries"), ("datasets.json", "records"),
                      ("steps.json", "steps"), ("results.json", "rows"),
                      ("gaps.json", "gaps")):
        candidate = out / name
        if not candidate.is_file():
            continue
        payload = T.read_json(candidate) or {}
        for item in payload.get(key) or []:
            item_id = (item.get("param_id") or item.get("dataset_id") or
                       item.get("step_id") or item.get("result_id") or
                       item.get("gap_id"))
            if str(item_id) == wanted:
                _print(item)
                return EXIT_OK
    claims = out / "claims.json"
    if claims.is_file():
        payload = T.read_json(claims) or {}
        for item in payload.get("claims") or []:
            if str(item.get("claim_id")) == wanted:
                _print(item)
                return EXIT_OK
    _print({"error": "no entry %r in this run" % wanted})
    return EXIT_USAGE


def cmd_selftest(args):
    from methlib import selftest
    payload = selftest.run(args.out or tempfile.mkdtemp(prefix="paper-methods-selftest-"),
                           verbose=args.verbose)
    _print(payload)
    return EXIT_OK if payload.get("status") == "pass" else EXIT_VERIFY


def build_parser():
    parser = argparse.ArgumentParser(
        prog="methforge.py",
        description="Write an evidence-bound Methods & Experiments chapter from "
                    "scattered experiment records.")
    sub = parser.add_subparsers(dest="command")

    probe = sub.add_parser("probe", help="check the runtime")
    probe.set_defaults(func=cmd_probe)

    contract = sub.add_parser("contract", help="report what the case asks for (changes nothing)")
    contract.add_argument("--input", required=True, help="case.json, a directory, or a file")
    contract.add_argument("--lang", default=None, help="en | zh (default: detect)")
    contract.set_defaults(func=cmd_contract)

    analyze = sub.add_parser("analyze", help="build the ledgers and report them (no prose)")
    analyze.add_argument("--input", required=True)
    analyze.add_argument("--out", default=None, help="directory for analysis.json")
    analyze.add_argument("--lang", default=None)
    analyze.set_defaults(func=cmd_analyze)

    run_cmd = sub.add_parser("run", help="write the chapter and the artefacts")
    run_cmd.add_argument("--input", required=True)
    run_cmd.add_argument("--out", required=True)
    run_cmd.add_argument("--lang", default=None)
    run_cmd.add_argument("--no-verify", action="store_true",
                         help="skip the post-run verification pass")
    run_cmd.set_defaults(func=cmd_run)

    check = sub.add_parser("check", help="validate an edited chapter directory")
    check.add_argument("--input", required=True)
    check.add_argument("--dir", required=True)
    check.add_argument("--lang", default=None)
    check.set_defaults(func=cmd_check)

    verify = sub.add_parser("verify", help="re-check a finished run from disk")
    verify.add_argument("--result", default=None, help="path to result.json")
    verify.add_argument("--dir", default=None, help="directory holding the artefacts")
    verify.add_argument("--input", default=None, help="re-read the material when given")
    verify.add_argument("--lang", default=None)
    verify.add_argument("--out", default=None, help="write verification.json here")
    verify.set_defaults(func=cmd_verify)

    explain = sub.add_parser("explain", help="print one ledger entry by id")
    explain.add_argument("--result", default=None)
    explain.add_argument("--id", required=True)
    explain.set_defaults(func=cmd_explain)

    selftest_cmd = sub.add_parser("selftest", help="run the invariant fixtures")
    selftest_cmd.add_argument("--out", default=None)
    selftest_cmd.add_argument("--verbose", action="store_true")
    selftest_cmd.set_defaults(func=cmd_selftest)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return EXIT_USAGE
    try:
        return args.func(args)
    except SystemExit as exc:
        return int(exc.code or 0)
    except KeyboardInterrupt:                      # pragma: no cover
        return 130
    except Exception:                              # noqa: BLE001 - reported, not hidden
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())

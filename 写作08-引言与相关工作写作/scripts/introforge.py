#!/usr/bin/env python3
"""paper-intro command line: probe / contract / analyze / run / check / verify.

Every command is safe to call twice.  ``contract`` and ``analyze`` write nothing
outside ``--out``; ``run`` writes the deliverable; ``check`` and ``verify`` only
read.  Exit codes are stable so an agent can branch on them:

    0  ok
    3  partial (read status_reasons)
    2  nothing readable
    4  verification failed
    5  bad usage
    1  internal error
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from introlib import pipeline                     # noqa: E402
from introlib import textutil as T                # noqa: E402
from introlib import verify as verify_mod         # noqa: E402

EXIT_OK = 0
EXIT_PARTIAL = 3
EXIT_NOTHING = 2
EXIT_VERIFY = 4
EXIT_USAGE = 5


def _print(payload, as_json=True):
    if as_json:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    else:
        sys.stdout.write(str(payload) + "\n")


def _status_exit(status):
    return {"ok": EXIT_OK, "partial": EXIT_PARTIAL, "failed": EXIT_NOTHING}.get(status, EXIT_OK)


def cmd_probe(args):
    """What can this machine read, and is the rule pack intact?"""
    from introlib import pdftext
    import introlib
    payload = {
        "skill": "paper-intro",
        "version": introlib.__version__,
        "python": sys.version.split()[0],
        "cwd": os.getcwd(),
        "skill_dir": str(HERE.parent),
        "dependencies": {"third_party": [], "note": "pure standard library"},
        "pdf": {
            "bundled_extractor": True,
            "external": [tool for tool in ("pdftotext", "mutool") if shutil.which(tool)],
        },
        "modules": sorted(name for name in dir(introlib) if not name.startswith("_")),
    }
    try:
        from introlib import pdftext as _pdf
        payload["pdf"]["scanned_text_warning"] = True
    except ImportError as exc:                     # pragma: no cover - install check
        payload["pdf"]["error"] = str(exc)
    try:
        from introlib import style
        payload["citation_styles"] = sorted(getattr(style, "STYLES", {}).keys())
    except Exception as exc:                       # noqa: BLE001
        payload["citation_styles_error"] = str(exc)
    _print(payload)
    return EXIT_OK


def cmd_styles(args):
    from introlib import style
    payload = []
    for style_id in sorted(getattr(style, "STYLES", {}).keys()):
        spec = style.STYLES[style_id]
        payload.append({"id": style_id, "label": getattr(spec, "label", style_id),
                        "mode": getattr(spec, "mode", "numeric")})
    _print({"styles": payload})
    return EXIT_OK


def cmd_contract(args):
    """What does the case ask for, and what can be read?  Changes nothing."""
    analysis = pipeline.analyze(args.input, language=args.lang, style=None)
    contract = analysis.case.output_contract or {}
    fields = contract.get("fields") or []
    routable = []
    unroutable = []
    for field in fields:
        key = str(field).strip()
        if key.lower() in pipeline.FIELD_ROUTES or key in pipeline.FIELD_ROUTES:
            routable.append(key)
        else:
            unroutable.append(key)
    payload = {
        "case_id": analysis.case.case_id,
        "input": analysis.case.to_dict(),
        "output_contract": {"fields": fields, "routable": routable,
                            "unroutable": unroutable},
        "language": {"detected": analysis.language, "hint": analysis.case.language_hint},
        "citation_style": {"id": analysis.style_id, "source": analysis.style_source},
        "material": [{"role": d.role, "name": d.name, "format": d.source_format,
                      "chars": len(d.text), "blocks": len(d.blocks)}
                     for d in analysis.case.docs],
        "readable": analysis.status != "failed",
        "status_reasons": analysis.status_reasons,
        "task_excerpt": (analysis.case.task_text or "")[:1200],
    }
    _print(payload)
    return 0 if analysis.status != "failed" else EXIT_NOTHING


def cmd_analyze(args):
    """The full ledger, with no prose.  Safe to run before ``run``."""
    analysis = pipeline.analyze(args.input, language=args.lang, style=None)
    payload = analysis.to_dict()
    payload["draft_plan"] = {
        "background_sentences": len(analysis.draft.paragraph_of("background"))
        if analysis.draft else 0,
        "related_paragraphs": len(analysis.draft.paragraph_of("related"))
        if analysis.draft else 0,
        "gap_paragraphs": len(analysis.draft.paragraph_of("gap")) if analysis.draft else 0,
        "contributions": len(analysis.contributions),
    }
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        T.write_json(out / "analysis.json", payload)
        payload["written"] = str(out / "analysis.json")
    _print(payload)
    return _status_exit(analysis.status)


def cmd_run(args):
    analysis = pipeline.analyze(args.input, language=args.lang, style=None)
    result = pipeline.run(analysis, args.out, verify_after=not args.no_verify)
    summary = {
        "status": result.get("status"),
        "case_id": result.get("case_id"),
        "out": str(Path(args.out).resolve()),
        "counts": result.get("counts"),
        "artifacts": sorted(result.get("artifacts", {}).keys()),
        "verification": (result.get("verification") or {}).get("status"),
        "status_reasons": result.get("status_reasons"),
    }
    _print(summary)
    return _status_exit(result.get("status"))


def cmd_check(args):
    """Validate an editable draft that was rewritten after ``run``."""
    target = Path(args.dir)
    if not target.is_dir():
        _print({"error": "not a directory: %s" % target})
        return EXIT_USAGE
    # re-run the analysis so the ledger matches the material, then verify the files
    analysis = pipeline.analyze(args.input, language=args.lang, style=None)
    report = verify_mod.check_case(target, analysis)
    _print(report)
    return EXIT_OK if report["status"] == "pass" else EXIT_VERIFY


def cmd_verify(args):
    path = Path(args.result)
    out = path.parent if path.is_file() else Path(args.dir or ".")
    analysis = None
    if args.input:
        analysis = pipeline.analyze(args.input, language=args.lang, style=None)
    report = verify_mod.check_case(out, analysis)
    if args.out:
        T.write_json(Path(args.out), report)
    _print(report)
    return EXIT_OK if report["status"] == "pass" else EXIT_VERIFY


def cmd_explain(args):
    """Show one id from the ledger: a work, a claim, a group or a gap."""
    result = None
    path = Path(args.result) if args.result else None
    if path and path.is_file():
        try:
            result = json.loads(T.read_text(path))
        except ValueError:
            result = None
    out = path.parent if path else Path(".")
    claims = None
    for name in ("claims.json",):
        candidate = out / name
        if candidate.is_file():
            try:
                claims = json.loads(T.read_text(candidate))
            except ValueError:
                claims = None
    if not claims:
        _print({"error": "claims.json not found next to %s" % path})
        return EXIT_USAGE
    wanted = (args.id or "").strip()
    if not wanted:
        _print({"error": "--id is required (for example W03, C007, G1, GAP2, K1)"})
        return EXIT_USAGE
    for collection, key in (("works", "work_id"), ("claims", "claim_id"),
                            ("groups", "group_id"), ("gaps", "gap_id")):
        for item in claims.get(collection) or []:
            if str(item.get(key)) == wanted:
                _print(item)
                return EXIT_OK
    for item in claims.get("contributions") or []:
        if str(item.get("index")) == wanted.lstrip("K"):
            _print(item)
            return EXIT_OK
    _print({"error": "no entry %r in the ledger" % wanted})
    return EXIT_USAGE


def cmd_selftest(args):
    from introlib import selftest
    payload = selftest.run(args.out or tempfile.mkdtemp(prefix="paper-intro-selftest-"),
                           verbose=args.verbose)
    _print(payload)
    return EXIT_OK if payload.get("status") == "pass" else EXIT_VERIFY


def build_parser():
    parser = argparse.ArgumentParser(
        prog="introforge.py",
        description="Write an evidence-bound Introduction and Related Work from a paper case.")
    sub = parser.add_subparsers(dest="command")

    probe = sub.add_parser("probe", help="check the runtime and the rule pack")
    probe.set_defaults(func=cmd_probe)

    styles = sub.add_parser("styles", help="list the citation styles this build can render")
    styles.set_defaults(func=cmd_styles)

    contract = sub.add_parser("contract", help="report what the case asks for (changes nothing)")
    contract.add_argument("--input", required=True, help="case.json, a directory, or a paper")
    contract.add_argument("--lang", default=None, help="en | zh (default: detect)")
    contract.set_defaults(func=cmd_contract)

    analyze = sub.add_parser("analyze", help="build the ledger and report it (no prose)")
    analyze.add_argument("--input", required=True)
    analyze.add_argument("--out", default=None, help="directory for analysis.json")
    analyze.add_argument("--lang", default=None)
    analyze.set_defaults(func=cmd_analyze)

    run_cmd = sub.add_parser("run", help="write the deliverable")
    run_cmd.add_argument("--input", required=True)
    run_cmd.add_argument("--out", required=True)
    run_cmd.add_argument("--lang", default=None)
    run_cmd.add_argument("--no-verify", action="store_true",
                         help="skip the post-run verification pass")
    run_cmd.set_defaults(func=cmd_run)

    check = sub.add_parser("check", help="validate an edited draft directory")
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

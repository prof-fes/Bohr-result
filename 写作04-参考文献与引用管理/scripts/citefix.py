#!/usr/bin/env python3
"""citefix command line.

    python3 scripts/citefix.py probe
    python3 scripts/citefix.py contract --input /input/case.json
    python3 scripts/citefix.py analyze  --input /input/case.json --out /app/work/analyze
    python3 scripts/citefix.py run      --input /input/case.json --out /app/output
    python3 scripts/citefix.py verify   --result /app/output/result.json
    python3 scripts/citefix.py explain  --result /app/output/result.json --id M0003
    python3 scripts/citefix.py styles
    python3 scripts/citefix.py selftest --out /app/work/selftest

Exit codes: 0 ok, 3 partial, 2 nothing readable, 4 verification failed,
5 bad usage, 1 internal error.
"""
import argparse
import datetime
import json
import os
import platform
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from citefix_lib import ingest                      # noqa: E402
from citefix_lib import pipeline                    # noqa: E402
from citefix_lib import report as RP                # noqa: E402
from citefix_lib import selftest as ST              # noqa: E402
from citefix_lib import style as S                  # noqa: E402
from citefix_lib import textutil as T               # noqa: E402
from citefix_lib import verify as V                 # noqa: E402

EXIT_OK, EXIT_PARTIAL, EXIT_NOTHING, EXIT_VERIFY, EXIT_USAGE, EXIT_INTERNAL = 0, 3, 2, 4, 5, 1


def main(argv=None):
    p = argparse.ArgumentParser(prog="citefix", description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd")

    d = sub.add_parser("probe", help="what this install can read, and is it intact")
    d.add_argument("--json", action="store_true")

    c = sub.add_parser("contract", help="read the case and report what it asks for; changes nothing")
    c.add_argument("--input", required=True)
    c.add_argument("--task", default="")
    c.add_argument("--style", default="")
    c.add_argument("--out", default="")

    a = sub.add_parser("analyze", help="dedupe and plan, write nothing to the manuscript")
    a.add_argument("--input", required=True)
    a.add_argument("--out", default="")
    a.add_argument("--task", default="")
    a.add_argument("--style", default="")
    a.add_argument("--manuscript", default="")
    a.add_argument("--library", action="append", default=None)
    a.add_argument("--merge-threshold", type=float, default=None)

    r = sub.add_parser("run", help="produce the deliverable")
    r.add_argument("--input", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--task", default="")
    r.add_argument("--style", default="")
    r.add_argument("--manuscript", default="")
    r.add_argument("--library", action="append", default=None)
    r.add_argument("--merge-threshold", type=float, default=None)
    r.add_argument("--keep-uncited", action="store_true",
                   help="also print library records that nothing cites")
    r.add_argument("--drop-uncited", action="store_true",
                   help="exclude uncited records from the rendered list (default)")
    r.add_argument("--online", action="store_true", help="resolve DOIs over the network")
    r.add_argument("--emphasis", default=None, choices=[None, "markdown"])
    r.add_argument("--no-verify", action="store_true")

    v = sub.add_parser("verify", help="re-check a finished result from disk")
    v.add_argument("--result", required=True)
    v.add_argument("--out", default="")

    e = sub.add_parser("explain", help="show one marker or entry with its evidence")
    e.add_argument("--result", required=True)
    e.add_argument("--id", required=True)

    s = sub.add_parser("styles", help="list supported target styles")
    s.add_argument("--json", action="store_true")

    t = sub.add_parser("selftest", help="run the invariant suite")
    t.add_argument("--out", default="")
    t.add_argument("--quiet", action="store_true")

    args = p.parse_args(argv)
    if not args.cmd:
        p.print_help()
        return EXIT_USAGE
    try:
        return _dispatch(args)
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        return EXIT_INTERNAL


def _dispatch(args):
    if args.cmd == "probe":
        return _probe(args)
    if args.cmd == "contract":
        return _contract(args)
    if args.cmd == "analyze":
        return _analyze(args)
    if args.cmd == "run":
        return _run(args)
    if args.cmd == "verify":
        return _verify(args)
    if args.cmd == "explain":
        return _explain(args)
    if args.cmd == "styles":
        return _styles(args)
    if args.cmd == "selftest":
        return _selftest(args)
    return EXIT_USAGE


# ---------------------------------------------------------------- commands ----

def _probe(args):
    checks = {"python": platform.python_version(),
              "python_ok": sys.version_info >= (3, 8),
              "package_dir": os.path.basename(HERE),
              "styles": sorted(S.STYLES.keys())}
    mods = {}
    for name in ("citefix_lib.textutil", "citefix_lib.record", "citefix_lib.bibtex",
                 "citefix_lib.ris", "citefix_lib.endnote", "citefix_lib.tabular",
                 "citefix_lib.listparse", "citefix_lib.manuscript", "citefix_lib.dedupe",
                 "citefix_lib.numbering", "citefix_lib.style", "citefix_lib.placement",
                 "citefix_lib.verify", "citefix_lib.report", "citefix_lib.pipeline",
                 "citefix_lib.selftest", "citefix_lib.online"):
        try:
            __import__(name)
            mods[name.split(".")[-1]] = True
        except Exception as exc:
            mods[name.split(".")[-1]] = "%s: %s" % (type(exc).__name__, exc)
    checks["modules"] = mods
    try:
        from citefix_lib import pdftext  # noqa: F401
        checks["pdf_extractor"] = True
    except Exception as exc:
        checks["pdf_extractor"] = str(exc)
    checks["selftest_quick"] = ST.quick()
    checks["ok"] = bool(checks["python_ok"] and all(v is True for v in mods.values())
                        and checks["selftest_quick"].get("passed"))
    if args.json:
        print(json.dumps(checks, ensure_ascii=False, indent=2))
    else:
        print("citefix 1.0.0")
        print("  python       %s %s" % (checks["python"], "ok" if checks["python_ok"] else "TOO OLD"))
        print("  modules      %d/%d importable" % (sum(1 for v in mods.values() if v is True), len(mods)))
        print("  styles       %s" % ", ".join(checks["styles"]))
        print("  pdf          %s" % ("bundled extractor available" if checks["pdf_extractor"] is True
                                     else "unavailable: %s" % checks["pdf_extractor"]))
        q = checks["selftest_quick"]
        print("  selftest     %d/%d invariants, %s" % (q.get("passed_count", 0), q.get("total", 0),
                                                       "ok" if q.get("passed") else "FAILED"))
        print("  verdict      %s" % ("ok" if checks["ok"] else "needs attention"))
    return EXIT_OK if checks["ok"] else EXIT_PARTIAL


def _make_options(args):
    return {"keep_uncited": bool(getattr(args, "keep_uncited", False)),
            "drop_uncited": bool(getattr(args, "drop_uncited", False)),
            "online": bool(getattr(args, "online", False)),
            "emphasis": getattr(args, "emphasis", None),
            "merge_threshold": getattr(args, "merge_threshold", None)}


def _discover(args):
    return ingest.discover(args.input, cli_task=getattr(args, "task", "") or "",
                           cli_style=getattr(args, "style", "") or "",
                           cli_manuscript=getattr(args, "manuscript", "") or "",
                           cli_library=getattr(args, "library", None))


def _contract(args):
    case = _discover(args)
    out = {
        "case_id": case.case_id,
        "input": case.to_dict(),
        "asks_for": {
            "target_style": case.style_id,
            "output_contract_fields": case.output_contract.get("fields") or [],
            "has_task_text": bool(case.task_text),
        },
        "would_read": {"manuscript": case.manuscript_path, "libraries": case.library_paths},
        "gaps": case.gaps,
        "notes": case.notes,
        "changed_anything": False,
    }
    if args.out:
        T.write_json(os.path.join(args.out, "contract.json"), out)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return EXIT_OK if case.manuscript_path else EXIT_NOTHING


def _analyze(args):
    case = _discover(args)
    if not case.manuscript_path:
        print(json.dumps({"status": "failed", "gaps": case.gaps}, ensure_ascii=False, indent=2))
        return EXIT_NOTHING
    run = pipeline.Run(case, _make_options(args))
    t0 = time.time()
    if not run.read():
        print(json.dumps({"status": "failed", "reasons": run.status_reasons}, ensure_ascii=False, indent=2))
        return EXIT_NOTHING
    run.deduplicate()
    run.plan_numbering()
    run.render()
    run.audit()
    out = {
        "status": run.status,
        "case_id": case.case_id,
        "style": case.style_id,
        "records": len(run.library),
        "markers": len(run.ms.markers),
        "unresolved": len(run.plan.unresolved),
        "duplicates": run.dedupe_stats,
        "clusters": [{"id": c["id"], "canonical": c.get("canonical_rid"),
                      "size": len(c["members"]), "basis": c["basis"]} for c in run.clusters],
        "marker_changes": len(run.plan.marker_changes),
        "would_rewrite": sum(1 for c in run.plan.marker_changes if c["before"] != c["after"]),
        "record_changes": len(run.plan.record_changes),
        "placement_findings": len(run.findings),
        "placement_by_kind": _count(run.findings),
        "seconds": round(time.time() - t0, 2),
        "note": "analyze writes nothing to the manuscript",
    }
    if args.out:
        T.write_json(os.path.join(args.out, "analyze.json"), out)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return EXIT_OK


def _run(args):
    t0 = time.time()
    case = _discover(args)
    out_dir = os.path.abspath(args.out)
    if not case.manuscript_path:
        os.makedirs(out_dir, exist_ok=True)
        res = {"case_id": case.case_id, "status": "failed",
               "status_reasons": ["no manuscript found"] + case.gaps,
               "gaps": case.gaps, "notes": case.notes,
               "output_contract": {"fields": case.output_contract.get("fields") or [],
                                   "satisfied": [], "missing": [], "empty": []}}
        T.write_json(os.path.join(out_dir, "result.json"), res)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return EXIT_NOTHING
    run = pipeline.Run(case, _make_options(args))
    if not run.read():
        os.makedirs(out_dir, exist_ok=True)
        res = {"case_id": case.case_id, "status": "failed",
               "status_reasons": run.status_reasons, "gaps": case.gaps,
               "notes": run.notes, "output_contract": {"fields": [], "satisfied": [],
                                                       "missing": [], "empty": []}}
        T.write_json(os.path.join(out_dir, "result.json"), res)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return EXIT_NOTHING
    run.deduplicate()
    run.plan_numbering()
    run.render()
    run.audit()
    if args.online:
        _resolve_online(run)
    files = run.write_artifacts(out_dir)
    if args.no_verify:
        verification = {"passed": None, "checks": {}, "skipped": True}
    else:
        verification, failures = V.verify(out_dir, run)
        T.write_json(os.path.join(out_dir, "verification.json"), verification)
        files.append("verification.json")
        if failures:
            run.status = "partial" if run.status == "ok" else run.status
            run.status_reasons.extend(failures)
    artifacts = []
    for f in files:
        p = os.path.join(out_dir, f)
        if os.path.exists(p):
            artifacts.append(RP.file_entry(p))
    result = RP.build_result(run, verification, out_dir, time.time() - t0, artifacts)
    T.write_json(os.path.join(out_dir, "result.json"), result)
    T.write_text(os.path.join(out_dir, "report.md"), result.get("report_markdown") or "")
    T.write_json(os.path.join(out_dir, "uncertainty.json"), result.get("uncertainty") or [])
    T.write_json(os.path.join(out_dir, "blocked.json"), result.get("blocked") or [])
    result["artifacts"] = [RP.file_entry(os.path.join(out_dir, n)) for n in
                           sorted(os.listdir(out_dir))
                           if os.path.isfile(os.path.join(out_dir, n))]
    T.write_json(os.path.join(out_dir, "result.json"), result)
    print(json.dumps({"case_id": result["case_id"], "status": result["status"],
                      "status_reasons": result["status_reasons"],
                      "summary": result["summary"],
                      "verification": result["verification"].get("checks"),
                      "out": out_dir}, ensure_ascii=False, indent=2))
    if result["verification"].get("passed") is False:
        return EXIT_VERIFY
    return EXIT_OK if result["status"] == "ok" else EXIT_PARTIAL


def _verify(args):
    result_path = os.path.abspath(args.result)
    out_dir = os.path.dirname(result_path)
    if not os.path.exists(result_path):
        print("no such result: %s" % result_path, file=sys.stderr)
        return EXIT_USAGE
    with open(result_path, "r", encoding="utf-8") as fh:
        result = json.load(fh)
    # rebuild enough of the run to re-check the artifacts from disk
    case = _CopyCase(result)
    run = pipeline.Run(case, {})
    if not run.read():
        print(json.dumps({"status": "failed", "reasons": run.status_reasons}, ensure_ascii=False))
        return EXIT_NOTHING
    run.deduplicate()
    run.plan_numbering()
    run.render()
    run.audit()
    verification, failures = V.verify(out_dir, run)
    out = {"checks": verification.get("checks"), "failures": failures,
           "detail": {k: v for k, v in verification.items() if k in
                      ("spans", "conservation", "continuity", "roundtrip", "doi",
                       "completeness", "idempotence", "intext_style", "support")}}
    if args.out:
        T.write_json(os.path.join(args.out, "verification.json"), verification)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return EXIT_OK if not failures else EXIT_VERIFY


def _explain(args):
    with open(args.result, "r", encoding="utf-8") as fh:
        result = json.load(fh)
    want = (args.id or "").strip()
    hit = None
    for row in result.get("citation_map") or []:
        if row.get("marker_id") == want or row.get("raw") == want:
            hit = row
            break
    if hit is None:
        for rec in (result.get("numbering") or {}).get("records") or []:
            if rec.get("rid") == want or str(rec.get("number")) == want:
                hit = rec
                break
    if hit is None:
        print("no marker or record with id %r" % want, file=sys.stderr)
        return EXIT_USAGE
    print(json.dumps(hit, ensure_ascii=False, indent=2))
    return EXIT_OK


def _styles(args):
    rows = []
    for sid, (spec, _fn) in sorted(S.STYLES.items()):
        rows.append(dict(spec.to_dict(),
                         intext="[1]" if spec.kind == "numeric" else "(Author, 2019)"))
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        print("%-22s %-12s %-14s %s" % ("id", "kind", "sort", "max authors"))
        for r in rows:
            print("%-22s %-12s %-14s %d" % (r["id"], r["kind"], r["sort"], r["max_authors"]))
    return EXIT_OK


def _selftest(args):
    out_dir = os.path.abspath(args.out) if args.out else None
    res = ST.run(out_dir)
    if not args.quiet:
        for r in res["results"]:
            mark = "ok  " if r["passed"] else "FAIL"
            print("%s %-44s %s" % (mark, r["name"], r["detail"]))
    print("%d/%d invariants passed%s" % (res["passed_count"], res["total"],
                                         "" if res["passed"] else " -- FAILURES ABOVE"))
    if out_dir:
        T.write_json(os.path.join(out_dir, "selftest.json"), res)
    return EXIT_OK if res["passed"] else EXIT_VERIFY


def _count(findings):
    out = {}
    for f in findings:
        out[f["kind"]] = out.get(f["kind"], 0) + 1
    return out


def _resolve_online(run):
    from citefix_lib import online
    for rec in run.plan.records:
        if not rec.doi:
            continue
        res = online.resolve_doi(rec.doi)
        rec.extra["online"] = res
        if res.get("status") == "resolved":
            from citefix_lib import textutil as _T
            sim = _T.title_similarity(rec.title_display(), res.get("title") or "")
            rec.extra["online"]["title_similarity"] = round(sim, 3)
            rec.extra["online"]["metadata_matches"] = sim >= 0.75 and (
                not rec.year or not res.get("year") or int(rec.year) == int(res["year"]))


class _CopyCase(object):
    """A case reconstructed from result.json, enough for a re-verification."""

    def __init__(self, result):
        inp = result.get("input") or {}
        self.case_id = result.get("case_id") or "case"
        self.input_path = inp.get("path") or ""
        self.base = os.path.dirname(self.input_path) if self.input_path else "."
        self.raw = {}
        self.task_text = ""
        self.task_path = ""
        self.manuscript_path = inp.get("manuscript") or ""
        self.manuscript_candidates = []
        self.library_paths = inp.get("libraries") or []
        self.library_candidates = []
        self.other_files = []
        self.style_id = (result.get("target_style") or {}).get("id") or "gbt7714-2015"
        self.style_source = (result.get("target_style") or {}).get("style_source") or ""
        self.style_candidates = []
        self.output_contract = {"fields": []}
        self.options = {}
        self.notes = []
        self.gaps = []
        self.warnings = []

    def to_dict(self):
        return {"case_id": self.case_id, "input_path": self.input_path,
                "manuscript": self.manuscript_path, "libraries": self.library_paths,
                "style": self.style_id}


if __name__ == "__main__":
    sys.exit(main())

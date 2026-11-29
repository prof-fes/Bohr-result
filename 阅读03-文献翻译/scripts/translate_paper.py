"""paper-translate: a checkable bilingual edition of a scientific paper.

The CLI is the only entry point. Every subcommand is safe to re-run: state lives
in `<out>/work/`, and the deliverables are rebuilt from it.

    python3 translate_paper.py probe
    python3 translate_paper.py run      --input /input/case.json --out /app/output
    python3 translate_paper.py prepare  --input /input/case.json --out /app/output
    python3 translate_paper.py next     --out /app/output
    python3 translate_paper.py apply    --out /app/output
    python3 translate_paper.py status   --out /app/output
    python3 translate_paper.py terms    --out /app/output --status locked
    python3 translate_paper.py assemble --out /app/output
    python3 translate_paper.py verify   --out /app/output
    python3 translate_paper.py selftest

Exit codes: 0 when the command did its work and wrote its output (read `status`
in result.json to see whether the translation is complete), 1 on a usage or IO
error, and `verify` returns 1 when a check fails.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from bi import base  # noqa: E402
from bi import batches  # noqa: E402
from bi import pipeline  # noqa: E402
from bi import terms as terms_mod  # noqa: E402


# --------------------------------------------------------------------- probe

def cmd_probe(args, log):
    import platform

    log("paper-translate", version=base.SKILL_VERSION)
    log("python", version=platform.python_version(), executable=sys.executable)
    root = HERE.parent
    log("skill root", path=str(root))
    for relative in ("SKILL.md", "reference/glossary_seed.csv", "scripts/translate_paper.py"):
        log("resource", path=relative, exists=(root / relative).is_file())
    try:
        import docx  # noqa: F401
        log("optional: python-docx", available=True)
    except Exception:
        log("optional: python-docx", available=False,
            note="bilingual.docx export will be skipped; bilingual.md/csv still written")
    for module in ("fitz", "pdfminer", "pypdf", "PyPDF2"):
        try:
            __import__(module)
            log("optional pdf backend", module=module, available=True)
        except Exception:
            pass
    log("pdf reader", engine="bundled (standard library, no external dependency)")
    if args.input:
        case = __import__("bi.readers", fromlist=["readers"]).load_case(args.input, warn=log)
        log("case", case_id=case.get("case_id"), target_language=case.get("target_language"),
            declared=len(case.get("materials") or []))
        found, missing = __import__("bi.readers", fromlist=["readers"]).discover(
            case.get("input_dir"), case.get("materials"), warn=log)
        for path in found:
            size = Path(path).stat().st_size
            log("material", path=path, bytes=size)
        for path in missing:
            log("material missing", path=path)
    return 0


# --------------------------------------------------------------------- prepare

def cmd_prepare(args, log):
    manifest = pipeline.prepare(args.input, args.out, config=_config_from(args), log=log)
    _warn_document_change(args.out, manifest, log)
    pipeline.save_manifest(args.out, manifest)
    if manifest.get("units"):
        summary = {
            "units": len(manifest["units"]),
            "translatable": len([u for u in manifest["units"] if u.get("translatable")]),
            "glossary": len(manifest.get("glossary") or []),
            "enforced_terms": terms_mod.summary(manifest.get("glossary") or []).get("enforced"),
            "batches": len((manifest.get("plan") or {}).get("batches") or []),
            "deferred_units": len((manifest.get("plan") or {}).get("deferred_ids") or []),
        }
        log("prepared", **summary)
        print(json.dumps(summary, ensure_ascii=False))
    return 0


def _warn_document_change(out_dir, manifest, log):
    path = pipeline.manifest_path(out_dir)
    if not path.is_file():
        return
    try:
        previous = base.read_json(path)
    except Exception:
        return
    old = ((previous.get("document") or {}).get("source_sha256"))
    new = ((manifest.get("document") or {}).get("source_sha256"))
    if old and new and old != new:
        log("document changed: previous translations dropped", old=old[:12], new=new[:12])
        manifest["translations"] = {}


# --------------------------------------------------------------------- work loop

def cmd_next(args, log):
    manifest = pipeline.load_manifest(args.out)
    units_by_id = {unit["id"]: unit for unit in manifest["units"]}
    translations = manifest.get("translations") or {}
    plan = (manifest.get("plan") or {}).get("batches") or []
    chosen = None
    if args.batch:
        wanted = args.batch if str(args.batch).startswith("batch-") else "batch-%03d" % int(args.batch)
        chosen = next((row for row in plan if row["batch_id"] == wanted), None)
        if chosen is None:
            log("no such batch", batch=wanted)
            return 1
    else:
        for row in plan:
            if any(uid not in translations for uid in row["unit_ids"]):
                chosen = row
                break
        if chosen is None:
            log("all batches translated", batches=len(plan))
            return 0
    payload = batches.build_payload(chosen, units_by_id, manifest.get("glossary") or [],
                                    manifest["config"])
    print(json.dumps(payload, ensure_ascii=False, indent=1))
    return 0


def cmd_status(args, log):
    manifest = pipeline.load_manifest(args.out)
    translations = manifest.get("translations") or {}
    units_by_id = {unit["id"]: unit for unit in manifest["units"]}
    plan = (manifest.get("plan") or {}).get("batches") or []
    print("%-11s %6s %7s %8s" % ("batch", "units", "chars", "done"))
    for row in plan:
        done = sum(1 for uid in row["unit_ids"] if uid in translations)
        print("%-11s %6d %7d %8s" % (row["batch_id"], len(row["unit_ids"]), row["chars"],
                                     "%d/%d" % (done, len(row["unit_ids"]))))
    translatable = [unit for unit in manifest["units"] if unit.get("translatable")]
    missing = [unit["id"] for unit in translatable if unit["id"] not in translations]
    print("")
    print("translated %d / %d translatable paragraphs"
          % (len(translatable) - len(missing), len(translatable)))
    if missing:
        print("next untranslated: %s" % ", ".join(missing[:12]))
    print("manifest status: %s" % manifest.get("status"))
    return 0


def cmd_apply(args, log):
    manifest = pipeline.apply(args.out, log=log, repair=args.repair,
                              extra_config=_config_from(args, only_set=True))
    if not args.no_assemble:
        pipeline.assemble(args.out, log=log, verify=args.verify, with_docx=not args.no_docx)
    else:
        pipeline.save_manifest(args.out, manifest)
    return 0


# --------------------------------------------------------------------- terms

def cmd_terms(args, log):
    manifest = pipeline.load_manifest(args.out)
    glossary = manifest.get("glossary") or []
    changed = []
    for pair in args.set or []:
        if "=" not in pair:
            log("ignoring --set without '='", value=pair)
            continue
        source, _, target = pair.partition("=")
        row = terms_mod.update(glossary, source.strip(), target=target.strip(), status="locked")
        if row:
            changed.append(row["source"])
        else:
            log("term not found, added as locked",
                source=source.strip())
            glossary.append({
                "term_id": "G%03d" % (len(glossary) + 1), "source": source.strip(),
                "target": target.strip(), "status": "locked", "kind": "concept",
                "note": "added by agent", "occurrences": 0, "pages": [],
                "authority": "agent", "covered_by": "", "unit_ids": [],
            })
            changed.append(source.strip())
    for source in args.keep or []:
        row = terms_mod.update(glossary, source, target=source, status="keep")
        if row:
            changed.append(row["source"])
        else:
            log("term not found for --keep", source=source)
    for source in args.reject or []:
        row = terms_mod.update(glossary, source, status="rejected")
        if row:
            changed.append(row["source"])
    if args.accept:
        accepted = terms_mod.accept(glossary, min_occurrences=args.min_occ)
        log("accepted proposals", count=accepted)
    if changed:
        manifest["glossary"] = glossary
        pipeline.save_manifest(args.out, manifest)
        log("glossary updated", terms=", ".join(changed[:12]))
    if args.list or args.status or args.query or not changed:
        rows = glossary
        if args.status:
            wanted = {s.strip() for s in args.status.split(",")}
            rows = [row for row in rows if row.get("status") in wanted]
        if args.query:
            needle = args.query.lower()
            rows = [row for row in rows
                    if needle in (row.get("source") or "").lower()
                    or needle in (row.get("target") or "")]
        rows = sorted(rows, key=lambda r: (-r.get("occurrences", 0), r.get("source") or ""))
        limit = args.limit or 40
        print("%-6s %-32s %-22s %-9s %-10s %5s %s"
              % ("id", "source", "target", "status", "authority", "occ", "note"))
        for row in rows[:limit]:
            print("%-6s %-32s %-22s %-9s %-10s %5s %s"
                  % (row.get("term_id"), base.truncate(row.get("source") or "", 32),
                     base.truncate(row.get("target") or "", 22), row.get("status"),
                     row.get("authority"), row.get("occurrences", 0),
                     base.truncate(row.get("note") or "", 60)))
        print("")
        print(json.dumps(terms_mod.summary(glossary), ensure_ascii=False))
    return 0


# --------------------------------------------------------------------- assemble / verify

def cmd_assemble(args, log):
    report = pipeline.assemble(args.out, log=log, verify=args.verify,
                               with_docx=not args.no_docx,
                               config=_config_from(args, only_set=True))
    if args.json:
        print(json.dumps({"status": report.get("status"), "metrics": report.get("metrics"),
                          "verify": report.get("verify")}, ensure_ascii=False, indent=1))
    return 0


def cmd_verify(args, log):
    report = pipeline.verify_outputs(args.out)
    for item in report["checks"]:
        log("check", name=item["name"], ok=item["ok"],
            detail=item.get("detail") or "")
    print("")
    print("verify: %s (%d checks, %d failure(s))"
          % ("OK" if report["ok"] else "FAILED", len(report["checks"]),
             len(report["failures"])))
    return 0 if report["ok"] else 1


# --------------------------------------------------------------------- run

def cmd_run(args, log):
    """One-shot entry point: prepare, assemble and verify without a model call."""
    out = Path(args.out)
    try:
        manifest = pipeline.prepare(args.input, out, config=_config_from(args), log=log)
        pipeline.save_manifest(out, manifest)
        if manifest.get("units"):
            report = pipeline.assemble(out, log=log, verify=True,
                                       with_docx=not args.no_docx)
            print(json.dumps({"status": report.get("status"),
                              "translated": "%s/%s" % (
                                  report["metrics"].get("units_translated"),
                                  report["metrics"].get("units_translatable")),
                              "batches": len((manifest.get("plan") or {}).get("batches") or []),
                              "verify": (report.get("verify") or {}).get("ok")},
                             ensure_ascii=False))
        else:
            pipeline.assemble(out, log=log, verify=False, with_docx=False)
    except Exception:
        traceback.print_exc()
        try:
            out.mkdir(parents=True, exist_ok=True)
            base.write_json(out / "result.json", {
                "schema": base.RESULT_SCHEMA,
                "skill": {"name": pipeline.SKILL_NAME, "version": base.SKILL_VERSION},
                "case_id": None,
                "status": "failed",
                "status_reasons": ["unhandled error: see run.log"],
                "coverage": {"units_translatable": 0, "units_translated": 0},
                "paragraphs": [], "glossary": [],
                "uncertainty": [{"what": "run crashed", "why": traceback.format_exc()[-600:]}],
                "generated_at": base.now_iso(),
            })
        except Exception:
            pass
        return 1
    return 0


# --------------------------------------------------------------------- selftest

def cmd_selftest(args, log):
    from bi import selftest
    return selftest.run(log=log, workdir=args.out)


# --------------------------------------------------------------------- config

def _config_from(args, only_set=False):
    config = {}
    for name, key in (("target_lang", "target_language"),
                      ("max_batches", "max_batches"),
                      ("chars_per_batch", "chars_per_batch"),
                      ("min_cjk_ratio", "min_cjk_ratio"),
                      ("min_term_occurrences", "min_term_occurrences")):
        value = getattr(args, name, None)
        if value is not None:
            config[key] = value
    if getattr(args, "translate_references", False):
        config["translate_references"] = True
    if getattr(args, "scope", None):
        config["scope"] = args.scope
    return config


def build_parser():
    parser = argparse.ArgumentParser(
        prog="translate_paper.py",
        description="Build a checkable bilingual edition of a scientific paper.")
    sub = parser.add_subparsers(dest="command")

    def add_common(cmd, with_out=False):
        if with_out:
            cmd.add_argument("--out", default="/app/output", help="output directory")
        cmd.add_argument("--target-lang", default=None,
                         choices=["zh", "en", "ja", "de"])
        cmd.add_argument("--max-batches", type=int, default=None,
                         help="hard cap on translation batches (one model request each)")
        cmd.add_argument("--chars-per-batch", type=int, default=None)
        cmd.add_argument("--min-cjk-ratio", type=float, default=None)

    probe = sub.add_parser("probe", help="report the environment and the input inventory")
    probe.add_argument("--input", default=None)

    prepare = sub.add_parser("prepare", help="read the material and plan the work")
    prepare.add_argument("--input", default="/input/case.json")
    add_common(prepare, with_out=True)
    prepare.add_argument("--translate-references", action="store_true")
    prepare.add_argument("--scope", default=None,
                         help="restrict to a section number, page range or unit ids")
    prepare.add_argument("--min-term-occurrences", type=int, default=None)

    run = sub.add_parser("run", help="prepare + assemble + verify in one call")
    run.add_argument("--input", default="/input/case.json")
    add_common(run, with_out=True)
    run.add_argument("--translate-references", action="store_true")
    run.add_argument("--scope", default=None)
    run.add_argument("--min-term-occurrences", type=int, default=None)
    run.add_argument("--no-docx", action="store_true")

    nxt = sub.add_parser("next", help="print the payload of the next untranslated batch")
    nxt.add_argument("--out", default="/app/output")
    nxt.add_argument("--batch", default=None)

    status = sub.add_parser("status", help="progress table")
    status.add_argument("--out", default="/app/output")

    apply_cmd = sub.add_parser("apply", help="merge translation files and rebuild the deliverables")
    apply_cmd.add_argument("--out", default="/app/output")
    add_common(apply_cmd)
    apply_cmd.add_argument("--repair", action="store_true",
                           help="replace terms left verbatim with their locked target")
    apply_cmd.add_argument("--verify", action="store_true")
    apply_cmd.add_argument("--no-assemble", action="store_true")
    apply_cmd.add_argument("--no-docx", action="store_true")

    terms_cmd = sub.add_parser("terms", help="list or edit the glossary")
    terms_cmd.add_argument("--out", default="/app/output")
    terms_cmd.add_argument("--status", default=None, help="locked,keep,proposed,rejected")
    terms_cmd.add_argument("--query", default=None)
    terms_cmd.add_argument("--limit", type=int, default=40)
    terms_cmd.add_argument("--list", action="store_true")
    terms_cmd.add_argument("--set", action="append", metavar="SOURCE=TARGET",
                           help="lock a term (repeatable)")
    terms_cmd.add_argument("--keep", action="append", metavar="TERM")
    terms_cmd.add_argument("--reject", action="append", metavar="TERM")
    terms_cmd.add_argument("--accept", action="store_true",
                           help="lock proposed terms that occur at least --min-occ times")
    terms_cmd.add_argument("--min-occ", type=int, default=2)

    assemble_cmd = sub.add_parser("assemble", help="rebuild every deliverable")
    assemble_cmd.add_argument("--out", default="/app/output")
    add_common(assemble_cmd)
    assemble_cmd.add_argument("--verify", action="store_true")
    assemble_cmd.add_argument("--no-docx", action="store_true")
    assemble_cmd.add_argument("--json", action="store_true")

    verify_cmd = sub.add_parser("verify", help="re-read the written files and check them")
    verify_cmd.add_argument("--out", default="/app/output")

    selftest_cmd = sub.add_parser("selftest", help="run the invariant suite")
    selftest_cmd.add_argument("--out", default=None)
    return parser


def main(argv=None):
    base.utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    out = getattr(args, "out", None) or "/app/output"
    try:
        Path(out).mkdir(parents=True, exist_ok=True)
        log = base.RunLog(Path(out) / "run.log")
    except OSError:
        log = base.RunLog(None)
    handlers = {
        "probe": cmd_probe,
        "prepare": cmd_prepare,
        "run": cmd_run,
        "next": cmd_next,
        "status": cmd_status,
        "apply": cmd_apply,
        "terms": cmd_terms,
        "assemble": cmd_assemble,
        "verify": cmd_verify,
        "selftest": cmd_selftest,
    }
    handler = handlers.get(args.command)
    if handler is None:
        parser.print_help()
        return 1
    if args.command != "selftest":
        log("command", name=args.command, out=out)
    try:
        return handler(args, log)
    except FileNotFoundError as exc:
        log("error", detail=str(exc))
        return 1
    except Exception:
        log("unhandled error", detail=traceback.format_exc()[-800:])
        return 1


if __name__ == "__main__":
    sys.exit(main())

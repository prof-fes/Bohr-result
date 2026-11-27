#!/usr/bin/env python3
"""paper-polish command line.

    probe      what this machine can read, and with which engines
    contract   what the case asks for -- read only, no rewriting
    analyze    the term table and the warnings, still without touching text
    run        produce the deliverable in <out>
    verify     independently re-check what run wrote
    explain    show one change together with its guard evidence
    selftest   run the invariant suite over generated fixtures

Exit codes: 0 ok, 3 partial, 2 nothing readable, 4 verification failed,
5 bad usage, 1 bug (traceback).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from polish_core import __version__  # noqa: E402
from polish_core import guard as guard_mod  # noqa: E402
from polish_core import ingest, pipeline, report, rules, verify  # noqa: E402
from polish_core.textutil import snippet  # noqa: E402

SKILL_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LEXICON = SKILL_ROOT / "scripts" / "polish_core" / "lexicon_phrases.json"


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _out(payload) -> None:
    if isinstance(payload, str):
        print(payload)
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))


def _resolve_input(raw: str) -> Path:
    path = Path(raw)
    if path.exists():
        return path
    for fallback in ("/input", "input", "."):
        probe = Path(fallback)
        if not probe.exists():
            continue
        candidate = probe / raw
        if candidate.exists():
            return candidate
        for name in ("case.json", "task.md"):
            candidate = probe / name
            if candidate.exists():
                return candidate
    return path


def _load_case(raw: str) -> ingest.Case:
    path = _resolve_input(raw)
    if not path.exists():
        raise SystemExit(_usage_error(f"input not found: {raw}"))
    roots = [Path("/input"), Path.cwd(), Path.cwd() / "input", Path("/app/work")]
    return ingest.Case(path).load(roots)


def _usage_error(message: str) -> int:
    print("paper-polish: " + message, file=sys.stderr)
    print("run `paperpolish.py --help` for usage", file=sys.stderr)
    return 5


def _load_draft(raw: str | None) -> dict:
    if not raw:
        return {}
    path = Path(raw)
    if not path.exists():
        print("warning: draft file not found, ignoring it: %s" % path, file=sys.stderr)
        return {}
    try:
        # utf-8-sig, not utf-8: a draft saved by Windows Notepad or PowerShell
        # starts with a BOM and json.loads would refuse it outright.
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
        print("warning: draft file unreadable (%s), ignoring it" % exc, file=sys.stderr)
        return {}
    draft: dict[str, str] = {}
    if isinstance(data, dict):
        for key, value in data.items():
            if isinstance(value, str):
                draft[str(key)] = value
            elif isinstance(value, dict) and isinstance(value.get("text"), str):
                draft[str(key)] = value["text"]
        for key in ("sentences", "drafts", "revisions", "edits"):
            block = data.get(key)
            if isinstance(block, dict):
                for sub_key, sub_value in block.items():
                    if isinstance(sub_value, str):
                        draft[str(sub_key)] = sub_value
                    elif isinstance(sub_value, dict) and isinstance(sub_value.get("text"), str):
                        draft[str(sub_key)] = sub_value["text"]
    elif isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                key = item.get("sentence_id") or item.get("id")
                text = item.get("text") or item.get("after") or item.get("revision")
                if key and text:
                    draft[str(key)] = str(text)
    return draft


def _exit_code(payload: dict) -> int:
    status = payload.get("status")
    if status == "failed":
        return 2
    if status == "partial":
        return 3
    return 0


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

def cmd_probe(args) -> int:
    engines = {}
    for tool in ("pdftotext", "pdftoppm", "mutool", "tesseract", "git"):
        engines[tool] = shutil.which(tool) or None
    try:
        import ssl  # noqa: F401
        engines["python_ssl"] = "stdlib"
    except ImportError:
        engines["python_ssl"] = None
    rulebook = rules.RuleBook(DEFAULT_LEXICON)
    payload = {
        "skill": {"name": report.SKILL_NAME, "version": __version__,
                  "root": str(SKILL_ROOT)},
        "python": {"version": sys.version.split()[0], "executable": sys.executable,
                   "stdlib_only": True},
        "lexicon": rulebook.stats(),
        "external_tools": engines,
        "readers": {
            "text/markdown/latex/rst/csv/json": "built in",
            "docx": "built in (zipfile + XML, no python-docx needed)",
            "pdf": "built in extractor, upgraded to pdftotext/mutool when present",
        },
        "guard_dimensions": [name for name, _regex in guard_mod.PROTECTED_KINDS] + [
            "hedge grade", "intensifiers", "attenuators", "negation", "quantifier",
            "causal framing", "modality", "content coverage", "content novelty",
            "length", "sentence count",
        ],
        "environment": {
            "cwd": os.getcwd(),
            "has_input_case": Path("/input/case.json").exists(),
        },
    }
    _out(payload)
    return 0


def cmd_contract(args) -> int:
    case = _load_case(args.input)
    contract = {
        "case_id": case.case_id,
        "language": case.language,
        "genre": case.genre,
        "output_contract_fields": case.contract_fields,
        "instructions_excerpt": snippet(case.full_instructions, 900),
        "asks_for_bilingual": bool(__import__("re").search(
            r"双语|对照|bilingual|parallel|中英", case.full_instructions, __import__("re").I)),
        "materials": [
            {"path": m.get("path"), "format": m.get("format"), "chars": m.get("chars"),
             "warnings": m.get("warnings")}
            for m in case.materials
        ],
        "document": case.summary()["document"],
        "notes": case.notes,
    }
    _out(contract)
    return 0 if case.sentences else 2


def cmd_analyze(args) -> int:
    case = _load_case(args.input)
    rulebook = rules.RuleBook(Path(args.lexicon) if args.lexicon else DEFAULT_LEXICON)
    run = pipeline.Run(case, rulebook, {"mode": "audit"})
    run.analyze()
    out_dir = Path(args.out) if args.out else Path("/app/work/analyze")
    out_dir.mkdir(parents=True, exist_ok=True)
    report.write_glossary_csv(out_dir / "glossary.csv", run.glossary.get("entries", []))
    report.write_json(out_dir / "analysis.json", {
        "case_id": case.case_id,
        "input": case.summary(),
        "glossary": report._glossary_payload(run.glossary),
        "abbreviations": run.glossary.get("abbreviations", {}),
        "findings": run.findings,
        "uncertainty": run.uncertainty,
        "gaps": run.gaps,
        "rules": rulebook.stats(),
        "note": "read-only analysis: no text was modified",
    })
    _out({
        "case_id": case.case_id,
        "sentences": len(case.sentences),
        "glossary_entries": len(run.glossary.get("entries", [])),
        "glossary_findings": len(run.glossary.get("findings", [])),
        "structural_findings": len(run.findings),
        "uncertainty": len(run.uncertainty),
        "gaps": len(run.gaps),
        "written": [str(out_dir / "analysis.json"), str(out_dir / "glossary.csv")],
        "note": "read-only analysis: no text was modified",
    })
    return 0 if case.sentences else 2


def cmd_run(args) -> int:
    case = _load_case(args.input)
    if not case.sentences:
        payload = {
            "case_id": case.case_id, "status": "failed",
            "status_reasons": ["no readable prose material"],
            "gaps": [{"kind": "no_text", "detail": "nothing readable in the case material",
                      "action": "supply markdown/text/docx or a PDF with a text layer"}],
            "input": case.summary(),
        }
        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        report.write_json(out_dir / "result.json", payload)
        _out(payload)
        return 2
    rulebook = rules.RuleBook(Path(args.lexicon) if args.lexicon else DEFAULT_LEXICON)
    options = {
        "mode": args.mode,
        "sections": [s for s in (args.sections or "").split(",") if s.strip()],
        "allow_split": bool(args.allow_split),
        "max_edits_per_sentence": args.max_edits_per_sentence,
        "draft": _load_draft(args.draft),
    }
    run = pipeline.Run(case, rulebook, options)
    run.analyze()
    run.execute()
    payload = report.assemble(run, rulebook.stats())
    out_dir = Path(args.out)
    written = report.write_all(out_dir, run, payload)
    payload["_written"] = written
    summary = {
        "case_id": payload["case_id"],
        "status": payload["status"],
        "status_reasons": payload["status_reasons"],
        "sentences": len(case.sentences),
        "changes_applied": len(payload["changes"]),
        "proposals": len(payload["proposals"]),
        "blocked": len(payload["blocked"]),
        "glossary_entries": len(payload["glossary"]),
        "output_contract": payload["output_contract"],
        "out": str(out_dir),
        "files": [item["path"] for item in written["artifacts"]],
    }
    _out(summary)
    return _exit_code(payload)


def cmd_verify(args) -> int:
    result_path = Path(args.result)
    if result_path.is_dir():
        result_path = result_path / "result.json"
    if not result_path.exists():
        raise SystemExit(_usage_error(f"result.json not found: {result_path}"))
    case_input = _resolve_input(args.input)
    outcome = verify.verify_run(result_path, case_input, strict=args.strict)
    out_path = Path(args.out) if args.out else result_path.parent / "verification.json"
    report.write_json(out_path, outcome)
    _out({
        "ok": outcome["ok"],
        "errors": outcome["errors"],
        "warnings": outcome["warnings"],
        "checks": [{c["check"]: ("ok" if c["ok"] else c["detail"])} for c in outcome["checks"]],
        "written": str(out_path),
    })
    return 0 if outcome["ok"] else 4


def cmd_explain(args) -> int:
    result_path = Path(args.result)
    if result_path.is_dir():
        result_path = result_path / "result.json"
    if not result_path.exists():
        raise SystemExit(_usage_error(f"result.json not found: {result_path}"))
    payload = json.loads(result_path.read_text(encoding="utf-8"))
    wanted = args.change_id.upper()
    for change in payload.get("changes", []):
        if change.get("change_id", "").upper() != wanted:
            continue
        sentence = next((s for s in payload.get("sentences", [])
                         if s.get("sentence_id") == change.get("sentence_id")), {})
        verdict = guard_mod.verify_edit(
            sentence.get("before", ""), sentence.get("after", ""),
            (payload.get("input") or {}).get("language") or "en",
        )
        _out({
            "change": change,
            "sentence_before": sentence.get("before"),
            "sentence_after": sentence.get("after"),
            "guard": {"ok": verdict["ok"], "violations": verdict["violations"],
                      "checks": verdict["checks"]},
        })
        return 0
    print("no change with that id; ids look like C0001", file=sys.stderr)
    return 5


def cmd_selftest(args) -> int:
    from polish_core import selftest
    out_dir = Path(args.out) if args.out else Path("/app/work/selftest")
    outcome = selftest.run(out_dir, Path(args.lexicon) if args.lexicon else DEFAULT_LEXICON)
    _out(outcome)
    return 0 if outcome["failed"] == 0 else 1


def cmd_glossary(args) -> int:
    case = _load_case(args.input)
    run = pipeline.Run(case, rules.RuleBook(None), {"mode": "audit"})
    run.analyze()
    out_dir = Path(args.out) if args.out else Path("/app/work")
    out_dir.mkdir(parents=True, exist_ok=True)
    report.write_glossary_csv(out_dir / "glossary.csv", run.glossary.get("entries", []))
    rows = [
        {
            "term_id": e["term_id"], "canonical": e["canonical_surface"],
            "en": e.get("en", ""), "zh": e.get("zh", ""), "abbr": e.get("abbr", ""),
            "variants": [s["surface"] for s in e.get("surfaces", [])
                         if s["surface"] != e["canonical_surface"]],
            "occurrences": e.get("occurrences", 0), "origin": e.get("origin", ""),
        }
        for e in run.glossary.get("entries", [])
    ]
    _out({"case_id": case.case_id,
          "entries": rows,
          "abbreviation_findings": run.glossary.get("abbreviations", {}).get("findings", []),
          "written": str(out_dir / "glossary.csv")})
    return 0


# --------------------------------------------------------------------------
# argument parsing
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="paperpolish.py",
        description="Guarded academic language polishing: revise the text, never the claims.",
    )
    parser.add_argument("--version", action="version", version="paper-polish " + __version__)
    sub = parser.add_subparsers(dest="command", required=True)

    probe = sub.add_parser("probe", help="report engines and rule pack status")
    probe.set_defaults(func=cmd_probe)

    contract = sub.add_parser("contract", help="read what the case asks for; change nothing")
    contract.add_argument("--input", default="/input/case.json")
    contract.set_defaults(func=cmd_contract)

    analyze = sub.add_parser("analyze", help="term table and warnings; change nothing")
    analyze.add_argument("--input", default="/input/case.json")
    analyze.add_argument("--out", default="")
    analyze.add_argument("--lexicon", default="")
    analyze.set_defaults(func=cmd_analyze)

    run = sub.add_parser("run", help="produce the polished deliverable")
    run.add_argument("--input", default="/input/case.json")
    run.add_argument("--out", default="/app/output")
    run.add_argument("--lexicon", default="")
    run.add_argument("--mode", default="polish", choices=["polish", "audit", "terms", "auto"])
    run.add_argument("--sections", default="", help="comma separated section titles to limit to")
    run.add_argument("--draft", default="", help="JSON of sentence_id -> revised sentence")
    run.add_argument("--allow-split", action="store_true",
                     help="permit an edit to split one sentence into two")
    run.add_argument("--max-edits-per-sentence", type=int, default=12)
    run.set_defaults(func=cmd_run)

    check = sub.add_parser("verify", help="re-check a finished run independently")
    check.add_argument("--result", default="/app/output/result.json")
    check.add_argument("--input", default="/input/case.json")
    check.add_argument("--out", default="")
    check.add_argument("--strict", action="store_true", help="treat warnings as failures")
    check.set_defaults(func=cmd_verify)

    explain = sub.add_parser("explain", help="show one change with its guard evidence")
    explain.add_argument("--result", default="/app/output/result.json")
    explain.add_argument("--id", dest="change_id", required=True)
    explain.set_defaults(func=cmd_explain)

    glossary = sub.add_parser("glossary", help="print the term table only")
    glossary.add_argument("--input", default="/input/case.json")
    glossary.add_argument("--out", default="")
    glossary.set_defaults(func=cmd_glossary)

    selftest = sub.add_parser("selftest", help="run the invariant suite")
    selftest.add_argument("--out", default="")
    selftest.add_argument("--lexicon", default="")
    selftest.set_defaults(func=cmd_selftest)
    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except SystemExit:
        raise
    except BrokenPipeError:  # pragma: no cover
        return 0
    except Exception as exc:  # pragma: no cover - last-resort diagnostics
        import traceback
        traceback.print_exc()
        print("paper-polish: internal error: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

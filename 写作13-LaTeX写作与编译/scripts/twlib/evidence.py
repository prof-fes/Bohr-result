"""Turn a run into evidence.

The result contract is written from the run record only: every hash, page
count, version and command here was measured, not described.  Contract fields
declared by the case are routed by name to a real artefact; a field that cannot
be routed is written as ``null`` and listed in ``missing`` instead of being
filled with plausible prose.
"""

from __future__ import annotations

import csv
import io
import json
import os
import time

from . import compiler, scanner

SKILL_VERSION = "2.0.0"

ROLES = ("main_source", "supporting_source", "bibliography", "pdf",
         "compile_report", "build_log", "errors", "fixes", "checks", "gaps",
         "sources", "changes")


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def artifact(out_dir, rel, role, sha=True):
    path = os.path.join(out_dir, rel)
    item = {"path": rel.replace("\\", "/"), "role": role}
    if os.path.isfile(path):
        item["bytes"] = os.path.getsize(path)
        if sha:
            item["sha256"] = compiler.file_sha256(path)
    return item


def write_csv(path, rows, fields):
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for row in rows:
            w.writerow({k: row.get(k, "") for k in fields})


def write_json(path, data):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def route_contract(fields, ctx):
    """Map each declared field name to a real value from the run."""
    out = {}
    satisfied, missing, empty = [], [], []
    routes = {}
    project = ctx.get("project")
    build = ctx.get("build") or {}
    deliverable = ctx.get("deliverable") or {}
    changes = ctx.get("changes") or []
    checks = ctx.get("checks") or []
    gaps = ctx.get("gaps") or []

    def pick(value):
        if value is None:
            return None
        if isinstance(value, (list, dict)) and not value:
            return None
        if isinstance(value, str) and not value.strip():
            return None
        return value

    for field in fields:
        name = str(field).strip()
        key = name.lower()
        value = None
        route = None
        if any(k in key for k in ("manuscript", "latex", "tex_source", "source_tex",
                                  "main_tex", "edited_tex", "document_source")) or \
                key in ("tex", "source", "manuscript_file"):
            value = deliverable.get("main_file") if deliverable else None
            route = "deliverable.main_file"
        elif any(k in key for k in ("pdf", "compiled", "build_output")):
            value = build.get("pdf") and "main.pdf" or None
            route = "build.pdf"
        elif any(k in key for k in ("report", "diagnos", "error", "compile_log", "explain")):
            value = "compile_report.md"
            route = "artifacts.compile_report"
        elif any(k in key for k in ("change", "diff", "modif", "fix", "edit")):
            value = changes
            route = "changes"
        elif any(k in key for k in ("bib", "reference", "citation", "cite")):
            value = project.bib_files if project and project.bib_files else None
            route = "project.bib_files"
        elif any(k in key for k in ("check", "verif", "quality", "qa")):
            value = {"passed": sum(1 for c in checks if c["status"] == "pass"),
                     "failed": sum(1 for c in checks if c["status"] == "fail"),
                     "skipped": sum(1 for c in checks if c["status"] == "skip"),
                     "rows": checks}
            route = "checks"
        elif any(k in key for k in ("gap", "uncertain", "limitation", "risk", "open")):
            value = gaps
            route = "gaps"
        elif any(k in key for k in ("reproduc", "environment", "version", "command",
                                    "toolchain", "pass")):
            value = ctx.get("reproduce")
            route = "reproduce"
        elif any(k in key for k in ("figure", "table", "equation", "float", "formula")):
            value = ctx.get("inventory")
            route = "inventory"
        elif any(k in key for k in ("status", "summary", "result", "outcome")):
            value = {"status": ctx.get("status"), "reasons": ctx.get("status_reasons")}
            route = "status"
        elif any(k in key for k in ("source", "provenance", "trace", "evidence")):
            value = "sources.csv"
            route = "artifacts.sources"
        elif any(k in key for k in ("template", "class", "style", "format")):
            value = project.documentclass if project else None
            route = "project.documentclass"
        value = pick(value)
        if value is None:
            out[name] = None
            missing.append(name)
            routes[name] = None
        else:
            out[name] = value
            satisfied.append(name)
            routes[name] = route
    return {"fields": [str(f) for f in fields], "satisfied": satisfied,
            "missing": missing, "empty": empty, "routes": routes, "values": out}


def inventory(project):
    if project is None:
        return None
    return {
        "documentclass": project.documentclass,
        "packages": [p["name"] for p in project.packages],
        "labels": sorted(project.labels),
        "citations": sorted(set(c["name"] for c in project.cites)),
        "graphics": [g["name"] for g in project.graphics],
        "tables": [{"rel": t["rel"], "line": t["line"], "columns": t["expected"],
                    "rows": len(t["rows"])} for t in project.tabulars],
        "bib_files": project.bib_files,
        "tex_files": project.files and sorted(project.files.keys()) or [],
    }


def build_summary(ctx):
    build = ctx.get("build") or {}
    return {
        "engine": build.get("engine"),
        "driver": build.get("driver"),
        "distribution": (ctx.get("tex") or {}).get("distribution"),
        "command": build.get("command"),
        "passes": [{"index": p.get("index"), "tool": p.get("tool"),
                    "rc": p.get("rc"), "seconds": p.get("seconds"),
                    "pages": p.get("pages")} for p in build.get("passes") or []],
        "rc": build.get("rc"),
        "pdf": os.path.basename(build["pdf"]) if build.get("pdf") else None,
        "pdf_pages": build.get("pdf_pages"),
        "pdf_sha256": build.get("pdf_sha256"),
        "log_bytes": os.path.getsize(build["log"]) if build.get("log") and os.path.isfile(build["log"]) else None,
        "packages_in_log": [p["name"] for p in (build.get("log_facts") or {}).get("packages", [])],
        "tex_version": (build.get("log_facts") or {}).get("version"),
        "timed_out": build.get("timed_out", False),
    }


def reproduce_block(ctx):
    build = ctx.get("build") or {}
    return {
        "command": build.get("command"),
        "working_dir": "the directory of the main .tex file",
        "passes": len(build.get("passes") or []),
        "environment": ["max_print_line=1000", "error_line=254"],
        "requirements": {
            "engine": build.get("engine"),
            "distribution": (ctx.get("tex") or {}).get("distribution"),
            "packages": sorted(set(p["name"] for p in (build.get("log_facts") or {}).get("packages", []))),
        },
        "note": "run the command from the delivered source directory; the first pass writes the "
                "aux file, later passes resolve references",
    }


def assemble(ctx):
    project = ctx.get("project")
    build = ctx.get("build") or {}
    checks = ctx.get("checks") or []
    findings = ctx.get("findings") or []
    out_dir = ctx["out_dir"]
    deliverable = ctx.get("deliverable") or {}
    main_rel = deliverable.get("main_file")

    artifacts = []
    if main_rel:
        artifacts.append(artifact(out_dir, main_rel, "main_source"))
    for rel in deliverable.get("supporting") or []:
        artifacts.append(artifact(out_dir, rel, "supporting_source"))
    for name in ("main.pdf",):
        if os.path.isfile(os.path.join(out_dir, name)):
            artifacts.append(artifact(out_dir, name, "pdf"))
    for name, role in (("compile_report.md", "compile_report"),
                       ("build_stdout.txt", "build_log"),
                       ("errors.csv", "errors"), ("fixes.csv", "fixes"),
                       ("checks.csv", "checks"), ("gaps.csv", "gaps"),
                       ("sources.csv", "sources"), ("changes_diff.txt", "changes")):
        if os.path.isfile(os.path.join(out_dir, name)):
            artifacts.append(artifact(out_dir, name, role))

    contract = route_contract(ctx.get("contract_fields") or [], ctx)
    values = contract.pop("values", {})
    result = {
        "skill": "texwright",
        "skill_version": SKILL_VERSION,
        "case_id": ctx.get("case_id"),
        "status": ctx.get("status"),
        "status_reasons": ctx.get("status_reasons") or [],
        "mode": ctx.get("mode"),
        "input": ctx.get("input"),
        "deliverable": {
            "main_file": main_rel,
            "sha256": compiler.file_sha256(os.path.join(out_dir, main_rel)) if main_rel else None,
            "editable": True,
            "format": "LaTeX source",
            "pdf": "main.pdf" if os.path.isfile(os.path.join(out_dir, "main.pdf")) else None,
        },
        "artifacts": artifacts,
        "build": build_summary(ctx),
        "toolchain": {
            "engines": {k: v.get("version") for k, v in ((ctx.get("tex") or {}).get("engines") or {}).items()},
            "tools": (ctx.get("tex") or {}).get("tools"),
            "distribution": (ctx.get("tex") or {}).get("distribution"),
            "python": (ctx.get("tex") or {}).get("python"),
        },
        "diagnosis": {
            "findings": findings,
            "root_causes": ctx.get("root_causes") or [],
            "compile_errors": [e for e in (build.get("log_facts") or {}).get("errors", [])],
            "warnings": [w for w in (build.get("log_facts") or {}).get("warnings", [])
                         if w["kind"] != "rerun_required"][:40],
            "overfull_boxes": len((build.get("log_facts") or {}).get("overfull", [])),
        },
        "changes": ctx.get("changes") or [],
        "checks": checks,
        "sources": ctx.get("sources") or [],
        "gaps": ctx.get("gaps") or [],
        "uncertainty": {
            "unresolved_error_level_findings": len([f for f in findings
                                                   if f.get("severity") == "error"]),
            "no_engine": not build.get("engine"),
            "compile_errors_remaining": len([e for e in (build.get("log_facts") or {}).get("errors", [])
                                             if not e.get("cascade")]),
            "manual_review": [g.get("what") for g in (ctx.get("gaps") or [])],
        },
        "reproduce": reproduce_block(ctx),
        "contract": contract,
        "output_contract": {
            "fields": contract["fields"], "satisfied": contract["satisfied"],
            "missing": contract["missing"], "empty": contract["empty"],
            "routes": contract["routes"],
        },
        "inventory": inventory(project),
        "generated_at": _now(),
    }
    for name, value in values.items():
        result.setdefault(name, value)
    return result


def stage_deliverables(ctx):
    """Copy the compiled source tree, PDF and logs into the output directory.

    Checks run after this, so C01/C02/C14 inspect the files that will actually
    ship rather than a directory that is still empty.
    """
    out_dir = ctx["out_dir"]
    os.makedirs(out_dir, exist_ok=True)
    build_dir = (ctx.get("build") or {}).get("build_dir")
    main_rel = (ctx.get("deliverable") or {}).get("main_file")
    if not build_dir or not main_rel:
        return
    _deliver_source(build_dir, out_dir, main_rel)
    pdf = (ctx.get("build") or {}).get("pdf")
    if pdf and os.path.isfile(pdf):
        import shutil
        shutil.copy2(pdf, os.path.join(out_dir, "main.pdf"))
    log = (ctx.get("build") or {}).get("log")
    if log and os.path.isfile(log):
        import shutil
        shutil.copy2(log, os.path.join(out_dir, "build.log"))
    stdout_parts = []
    for p in (ctx.get("build") or {}).get("passes", []):
        stdout_parts.append("$ %s\n[rc=%s, %.2fs]\n%s\n" %
                            (p.get("command"), p.get("rc"), p.get("seconds") or 0,
                             p.get("output") or ""))
    scanner.write_text(os.path.join(out_dir, "build_stdout.txt"), "\n".join(stdout_parts))


def provisional_artifacts(ctx):
    """The artifacts that already exist right after staging.

    C14 runs before the report/CSV files are written, so it must be given the
    staged files (source, PDF, logs) rather than an empty list; otherwise it
    would pass without looking at anything.
    """
    out_dir = ctx["out_dir"]
    deliverable = ctx.get("deliverable") or {}
    rows = []
    main_rel = deliverable.get("main_file")
    if main_rel and os.path.isfile(os.path.join(out_dir, main_rel)):
        rows.append(artifact(out_dir, main_rel, "main_source"))
    pdf = "main.pdf"
    if os.path.isfile(os.path.join(out_dir, pdf)):
        rows.append(artifact(out_dir, pdf, "pdf"))
    for name, role in (("build.log", "build_log"), ("build_stdout.txt", "build_log")):
        if os.path.isfile(os.path.join(out_dir, name)):
            rows.append(artifact(out_dir, name, role))
    return rows


def write_outputs(ctx):
    """Write every artefact into out_dir and return the assembled result."""
    out_dir = ctx["out_dir"]
    os.makedirs(out_dir, exist_ok=True)
    stage_deliverables(ctx)
    result = assemble(ctx)
    if os.path.isfile(os.path.join(out_dir, "build.log")):
        result["artifacts"].append(artifact(out_dir, "build.log", "build_log"))

    # CSV / markdown evidence
    write_csv(os.path.join(out_dir, "errors.csv"), _error_rows(ctx),
              ["stage", "file", "line", "category", "message", "cascade"])
    write_csv(os.path.join(out_dir, "fixes.csv"),
              [{"n": i + 1, "round": c.get("round"), "action": c.get("action"),
                "where": c.get("where"), "risk": c.get("risk"),
                "confidence": c.get("confidence"), "reason": c.get("reason"),
                "before": c.get("before"), "after": c.get("after")}
               for i, c in enumerate(ctx.get("changes") or [])],
              ["n", "round", "action", "where", "risk", "confidence", "reason",
               "before", "after"])
    write_csv(os.path.join(out_dir, "checks.csv"), ctx.get("checks") or [],
              ["id", "name", "status", "detail"])
    write_csv(os.path.join(out_dir, "gaps.csv"), ctx.get("gaps") or [],
              ["what", "where", "why", "needs"])
    write_csv(os.path.join(out_dir, "sources.csv"),
              [{"rel": s.get("rel"), "line": s.get("line"), "block": s.get("block"),
                "rows": s.get("rows")} for s in (ctx.get("sources") or [])],
              ["rel", "line", "block", "rows"])
    diff = ctx.get("diff")
    if diff:
        scanner.write_text(os.path.join(out_dir, "changes_diff.txt"), diff)
    scanner.write_text(os.path.join(out_dir, "compile_report.md"), _report_md(ctx, result))
    write_json(os.path.join(out_dir, "result.json"), result)

    # Recompute the artifact list now that every file exists.
    result["artifacts"] = _all_artifacts(out_dir, result)
    write_json(os.path.join(out_dir, "result.json"), result)
    return result


def _deliver_source(build_dir, out_dir, main_rel):
    """Copy the compiler's tree into the deliverable, minus build junk."""
    import shutil
    skip_ext = (".aux", ".log", ".out", ".toc", ".fls", ".fdb_latexmk", ".synctex.gz",
                ".blg", ".bbl", ".run.xml", ".bcf")
    skip_names = ("case.json", "task.md")
    main_dir = os.path.dirname(main_rel).replace("\\", "/")
    main_pdf = os.path.splitext(os.path.basename(main_rel))[0] + ".pdf"
    for dirpath, dirnames, filenames in os.walk(build_dir):
        dirnames[:] = [d for d in dirnames if d.lower() not in ("__pycache__", ".git")]
        rel_dir = os.path.relpath(dirpath, build_dir).replace("\\", "/")
        if rel_dir == ".":
            rel_dir = ""
        for name in filenames:
            if name.lower().endswith(skip_ext) or name in skip_names:
                continue
            # The compiled main PDF is delivered under its own name by
            # stage_deliverables; do not also copy the build-tree copy.
            if name == main_pdf and rel_dir == main_dir:
                continue
            src = os.path.join(dirpath, name)
            rel = os.path.relpath(src, build_dir)
            dst = os.path.join(out_dir, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.abspath(src) != os.path.abspath(dst):
                shutil.copy2(src, dst)


def _all_artifacts(out_dir, result):
    rows = []
    for art in result.get("artifacts") or []:
        rows.append(artifact(out_dir, art["path"], art["role"]))
    for name, role in (("errors.csv", "errors"), ("fixes.csv", "fixes"),
                       ("checks.csv", "checks"), ("gaps.csv", "gaps"),
                       ("sources.csv", "sources"), ("changes_diff.txt", "changes"),
                       ("compile_report.md", "compile_report"),
                       ("build_stdout.txt", "build_log"), ("build.log", "build_log")):
        if os.path.isfile(os.path.join(out_dir, name)) and \
                not any(a["path"] == name for a in rows):
            rows.append(artifact(out_dir, name, role))
    seen = set()
    unique = []
    for row in rows:
        if row["path"] in seen:
            continue
        seen.add(row["path"])
        unique.append(row)
    return unique


def _error_rows(ctx):
    rows = []
    for f in ctx.get("findings") or []:
        rows.append({"stage": "static", "file": f.get("rel"), "line": f.get("line"),
                     "category": f.get("code"), "message": f.get("message"),
                     "cascade": False})
    build = ctx.get("build") or {}
    facts = build.get("log_facts") or {}
    stage = "tex-final" if build.get("rc") == 0 else "tex"
    for e in facts.get("errors", []):
        rows.append({"stage": stage, "file": e.get("file"), "line": e.get("line"),
                     "category": e.get("category"), "message": e.get("message"),
                     "cascade": bool(e.get("cascade"))})
    return rows


def _report_md(ctx, result):
    lines = []
    lines.append("# Compile and repair report")
    lines.append("")
    lines.append("| | |")
    lines.append("|---|---|")
    lines.append("| case | `%s` |" % result.get("case_id"))
    lines.append("| status | **%s** |" % result.get("status"))
    lines.append("| mode | %s |" % result.get("mode"))
    build = result["build"]
    lines.append("| engine | %s (%s) |" % (build.get("engine") or "none",
                                            build.get("distribution") or "unknown"))
    lines.append("| passes | %d |" % len(build.get("passes") or []))
    lines.append("| PDF pages | %s |" % build.get("pdf_pages"))
    lines.append("")
    if result.get("status_reasons"):
        lines.append("## Why not `ok`")
        for reason in result["status_reasons"]:
            lines.append("- %s" % reason)
        lines.append("")
    lines.append("## Build")
    lines.append("")
    lines.append("```")
    lines.append("$ %s" % build.get("command"))
    for p in build.get("passes") or []:
        lines.append("# pass %s %s rc=%s %.2fs" % (p.get("index"), p.get("tool"),
                                                  p.get("rc"), p.get("seconds") or 0))
    lines.append("```")
    lines.append("")
    lines.append("## Root causes")
    lines.append("")
    rc = result["diagnosis"]["root_causes"]
    if rc:
        lines.append("| code | root cause | count | first location | message |")
        lines.append("|---|---|---|---|---|")
        for item in rc:
            lines.append("| %s | %s | %s | `%s` | %s |" % (
                item.get("code"), item.get("root"), item.get("count"),
                item.get("where"), (item.get("message") or "").replace("|", "\\|")[:120]))
    else:
        lines.append("No static or compiler root cause was found.")
    lines.append("")
    lines.append("## Changes")
    lines.append("")
    changes = result.get("changes") or []
    if changes:
        lines.append("| # | action | where | risk | before -> after | reason |")
        lines.append("|---|---|---|---|---|---|")
        for i, c in enumerate(changes, 1):
            lines.append("| %d | %s | `%s` | %s | `%s` -> `%s` | %s |" % (
                i, c.get("action"), c.get("where"), c.get("risk"),
                (c.get("before") or "").replace("|", "\\|")[:60],
                (c.get("after") or "").replace("|", "\\|")[:60],
                (c.get("reason") or "").replace("|", "\\|")[:100]))
    else:
        lines.append("No source edit was needed.")
    lines.append("")
    lines.append("## Checks")
    lines.append("")
    lines.append("| id | check | status | detail |")
    lines.append("|---|---|---|---|")
    for c in result.get("checks") or []:
        lines.append("| %s | %s | %s | %s |" % (c.get("id"), c.get("name"), c.get("status"),
                                                (c.get("detail") or "").replace("|", "\\|")[:120]))
    lines.append("")
    lines.append("## Gaps for the author")
    lines.append("")
    gaps = result.get("gaps") or []
    if gaps:
        for g in gaps:
            lines.append("- **%s** (`%s`): %s%s" % (
                g.get("what"), g.get("where"), g.get("why"),
                (" -- " + g["needs"]) if g.get("needs") else ""))
    else:
        lines.append("None.")
    lines.append("")
    lines.append("## Reproduce")
    lines.append("")
    lines.append("```bash")
    lines.append(build.get("command") or "# no engine was available")
    lines.append("```")
    lines.append("")
    lines.append("Delivered source: `%s` (sha256 `%s`)" % (
        result["deliverable"]["main_file"], (result["deliverable"].get("sha256") or "")[:16]))
    lines.append("")
    lines.append("Generated by texwright %s at %s." % (SKILL_VERSION, result.get("generated_at")))
    return "\n".join(lines) + "\n"

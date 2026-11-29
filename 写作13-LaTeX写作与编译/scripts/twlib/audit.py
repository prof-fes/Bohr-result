"""Post-build checks and independent verification.

``checks`` answers "is this deliverable actually usable", one machine-decidable
question at a time.  ``verify`` re-reads ``result.json`` from disk and tests its
claims against the files, because a report that trusts its own summary is worth
nothing.
"""

from __future__ import annotations

import hashlib
import json
import os
import re

from . import compiler, scanner, texlog


def _check(cid, name, status, detail, evidence=None):
    return {"id": cid, "name": name, "status": status, "detail": detail,
            "evidence": evidence or []}


def _pdf_header(path):
    try:
        with open(path, "rb") as fh:
            return fh.read(5) == b"%PDF-"
    except (OSError, IOError):
        return False


def run_checks(ctx):
    """ctx carries build/model/out paths; returns a list of check rows."""
    checks = []
    build = ctx.get("build") or {}
    project = ctx.get("project")
    out_dir = ctx["out_dir"]
    deliverable = ctx.get("deliverable") or {}
    main_rel = deliverable.get("main_file")
    out_main = os.path.join(out_dir, main_rel) if main_rel else None
    build_main = os.path.join(build.get("build_dir") or "", main_rel) if main_rel else None

    # C01 the delivered source is a document
    if out_main and os.path.isfile(out_main):
        text = scanner.read_text(out_main) or ""
        has = bool(re.search(r"\\documentclass", text))
        has_body = "\\begin{document}" in text
        checks.append(_check("C01", "delivered main file is a complete LaTeX document",
                             "pass" if has and has_body else "fail",
                             "%s documentclass=%s body=%s" % (main_rel, has, has_body),
                             [main_rel]))
    else:
        checks.append(_check("C01", "delivered main file is a complete LaTeX document",
                             "fail", "missing %s" % main_rel))

    # C02 delivered == compiled
    if out_main and build_main and os.path.isfile(out_main) and os.path.isfile(build_main):
        a = compiler.file_sha256(out_main)
        b = compiler.file_sha256(build_main)
        checks.append(_check("C02", "delivered source is byte-identical to the compiled source",
                             "pass" if a and a == b else "fail",
                             "sha256 %s vs %s" % ((a or "")[:12], (b or "")[:12])))
    else:
        checks.append(_check("C02", "delivered source is byte-identical to the compiled source",
                             "skip", "no compiled copy to compare"))

    # C03 compile
    if build.get("engine"):
        ok = build.get("rc") == 0 and build.get("pdf") and _pdf_header(build["pdf"])
        checks.append(_check("C03", "the engine exited 0 and produced a PDF",
                             "pass" if ok else "fail",
                             "rc=%s pdf=%s" % (build.get("rc"),
                                               os.path.basename(build["pdf"]) if build.get("pdf") else None)))
    else:
        checks.append(_check("C03", "the engine exited 0 and produced a PDF",
                             "skip", "no TeX engine on PATH"))

    # C04 page count
    if build.get("pdf"):
        pages = build.get("pdf_pages")
        checks.append(_check("C04", "PDF has at least one page and a valid header",
                             "pass" if pages and _pdf_header(build["pdf"]) else "fail",
                             "%s pages" % pages))
    else:
        checks.append(_check("C04", "PDF has at least one page and a valid header",
                             "skip", "no PDF"))

    # C05 final log errors
    facts = build.get("log_facts") or {}
    errs = [e for e in facts.get("errors", []) if not e.get("cascade")]
    if facts:
        checks.append(_check("C05", "final log has no non-cascade error",
                             "pass" if not errs else "fail",
                             "%d error(s)" % len(errs),
                             ["%s:%s %s" % (e.get("file"), e.get("line"), e.get("message"))
                              for e in errs[:5]]))
    else:
        checks.append(_check("C05", "final log has no non-cascade error",
                             "skip", "no log parsed"))

    # C06 unresolved references/citations
    unresolved = [w for w in facts.get("warnings", [])
                  if w["kind"] in ("undefined_reference", "undefined_citation")]
    if facts:
        checks.append(_check("C06", "no unresolved \\ref or \\cite in the final log",
                             "pass" if not unresolved else "fail",
                             "; ".join(w["message"][:80] for w in unresolved[:5])))
    else:
        checks.append(_check("C06", "no unresolved \\ref or \\cite in the final log",
                             "skip", "no log parsed"))

    # C07 labels and references
    if project is not None:
        dup = [n for n, places in project.labels.items() if len(places) > 1]
        undef = [r for r in project.refs if r["name"] not in project.labels]
        checks.append(_check("C07", "labels are unique and every reference resolves",
                             "pass" if not dup and not undef else "fail",
                             "duplicates=%s undefined=%s" % (dup[:5], [r["name"] for r in undef[:5]])))
    else:
        checks.append(_check("C07", "labels are unique and every reference resolves",
                             "skip", "no project model"))

    # C08 table rows
    if project is not None:
        bad = []
        for tab in project.tabulars:
            if not tab["expected"]:
                continue
            for row in tab["rows"]:
                if row["cells"] != tab["expected"]:
                    bad.append("%s:%s %d!=%d" % (tab["rel"], tab["line"],
                                                row["cells"], tab["expected"]))
                    break
        checks.append(_check("C08", "every table row matches its column preamble",
                             "pass" if not bad else "fail", "; ".join(bad[:5])))
    else:
        checks.append(_check("C08", "every table row matches its column preamble",
                             "skip", "no project model"))

    # C09 citations resolve
    if project is not None and project.cites:
        keys = set()
        root = project.root
        for rel in project.bib_files:
            text = scanner.read_text(os.path.join(root, rel)) or ""
            for m in re.finditer(r"@\w+\s*\{\s*([^,\s]+)\s*,", text):
                keys.add(m.group(1))
        unknown = sorted(set(c["name"] for c in project.cites) - keys)
        status = "pass" if not unknown else ("skip" if not project.bib_files else "fail")
        checks.append(_check("C09", "every citation key exists in the bibliography",
                             status, "unknown=%s bib=%s" % (unknown[:5], project.bib_files)))
    else:
        checks.append(_check("C09", "every citation key exists in the bibliography",
                             "skip", "no citations"))

    # C10 text-mode scripts
    if project is not None:
        checks.append(_check("C10", "no script characters outside math mode",
                             "pass" if not project.text_mode_scripts else "fail",
                             "%d instance(s)" % len(project.text_mode_scripts)))
    else:
        checks.append(_check("C10", "no script characters outside math mode",
                             "skip", "no project model"))

    # C11 template fields
    if project is not None:
        main = project.main
        text = project.files.get(main) or ""
        problems = []
        if "\\maketitle" in text:
            if "\\title" not in text:
                problems.append("no \\title")
            if "\\author" not in text:
                problems.append("no \\author")
        checks.append(_check("C11", "template required fields are present",
                             "pass" if not problems else "fail", "; ".join(problems)))
    else:
        checks.append(_check("C11", "template required fields are present",
                             "skip", "no project model"))

    # C12 findings carry a location
    findings = ctx.get("findings") or []
    bad = [f for f in findings if not f.get("where")]
    checks.append(_check("C12", "every finding names the file and line it came from",
                         "pass" if not bad else "fail", "%d without location" % len(bad)))

    # C13 reproducibility record
    needed = ("engine", "command", "passes")
    missing = [k for k in needed if not build.get(k)]
    if build.get("engine"):
        status = "pass" if not missing else "fail"
    else:
        status = "skip"
    checks.append(_check("C13", "engine, command and pass count are recorded",
                         status, "missing=%s" % missing))

    # C14 artifacts exist
    miss = [a["path"] for a in ctx.get("artifacts") or []
            if not os.path.isfile(os.path.join(out_dir, a["path"]))]
    checks.append(_check("C14", "every artifact listed in result.json exists on disk",
                         "pass" if not miss else "fail", "missing=%s" % miss[:5]))
    return checks


def verify(result_path, out_dir=None):
    """Re-read a result.json and test its claims against the files.

    Returns ``{"ok": bool, "failures": [...], "checks": [...]}``.
    """
    failures = []
    result_path = os.path.abspath(result_path)
    out_dir = out_dir or os.path.dirname(result_path)
    try:
        with open(result_path, "r", encoding="utf-8-sig") as fh:
            result = json.load(fh)
    except Exception as exc:
        return {"ok": False, "failures": ["cannot read result.json: %s" % exc], "checks": []}

    if not result.get("case_id"):
        failures.append("case_id is missing")
    if result.get("status") not in ("ok", "partial", "failed"):
        failures.append("status is not one of ok/partial/failed")
    if result.get("status") == "ok" and result.get("status_reasons"):
        failures.append("status ok but status_reasons is not empty")

    artifacts = result.get("artifacts") or []
    if not artifacts:
        failures.append("no artifacts listed")
    for art in artifacts:
        path = os.path.join(out_dir, art.get("path", ""))
        if not os.path.isfile(path):
            failures.append("artifact missing: %s" % art.get("path"))
            continue
        actual = compiler.file_sha256(path)
        if art.get("sha256") and actual != art["sha256"]:
            failures.append("artifact changed since the run: %s" % art.get("path"))

    deliverable = result.get("deliverable") or {}
    main_file = deliverable.get("main_file")
    if not main_file:
        failures.append("deliverable.main_file is missing")
    else:
        main_path = os.path.join(out_dir, main_file)
        if not os.path.isfile(main_path):
            failures.append("delivered source missing: %s" % main_file)
        else:
            text = scanner.read_text(main_path) or ""
            if "\\documentclass" not in text:
                failures.append("delivered source has no \\documentclass")
            claimed = deliverable.get("sha256")
            actual = compiler.file_sha256(main_path)
            if claimed and actual != claimed:
                failures.append("delivered source hash does not match the run")

    build = result.get("build") or {}
    if build.get("engine") and build.get("rc") == 0:
        pdf = build.get("pdf") or ""
        if not pdf or not os.path.isfile(os.path.join(out_dir, os.path.basename(pdf))):
            # PDF may be delivered next to the source under its own name.
            candidates = [a["path"] for a in artifacts if a.get("role") == "pdf"]
            if not candidates:
                failures.append("build claims success but no PDF artifact is listed")

    for check in result.get("checks") or []:
        if check.get("id") in ("C01", "C02", "C03", "C14") and check.get("status") == "fail":
            failures.append("check %s failed: %s" % (check.get("id"), check.get("detail")))

    contract = result.get("output_contract") or {}
    missing = contract.get("missing") or []
    if result.get("status") == "ok" and missing:
        failures.append("status ok but contract fields are missing: %s" % missing)

    failed_checks = [c for c in result.get("checks") or [] if c.get("status") == "fail"]
    if result.get("status") == "ok" and failed_checks:
        failures.append("status ok but these checks failed: %s"
                        % [c.get("id") for c in failed_checks])
    unresolved = (result.get("uncertainty") or {}).get("compile_errors_remaining")
    if result.get("status") == "ok" and unresolved:
        failures.append("status ok but %s compile error(s) remain" % unresolved)
    if result.get("status") != "ok" and not result.get("status_reasons"):
        failures.append("status is not ok but status_reasons is empty")

    return {"ok": not failures, "failures": failures, "checks": result.get("checks") or []}

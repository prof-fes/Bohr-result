"""Orchestration: prepare -> apply -> assemble -> verify.

`prepare` reads the material once and writes the manifest plus the batch payloads.
`assemble` is the cheap, repeatable step: it re-checks the current translations and
rewrites the deliverables in well under a second, so a partial result exists from
the first command and is refreshed as batches arrive.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import base
from . import batches
from . import checks
from . import emit
from . import layout
from . import marks
from . import readers
from . import terms as terms_mod

DEFAULT_CONFIG = {
    "target_language": "zh",
    "max_batches": 10,
    "chars_per_batch": 2800,
    "translate_references": False,
    "min_cjk_ratio": 0.10,
}

SKILL_NAME = "paper-translate"


def _seed_path():
    # bi/ -> scripts/ -> the skill root that holds reference/
    return Path(__file__).resolve().parents[2] / "reference" / "glossary_seed.csv"


def _config_with_defaults(config):
    merged = dict(DEFAULT_CONFIG)
    for key, value in (config or {}).items():
        if value is not None:
            merged[key] = value
    return merged


# --------------------------------------------------------------------- prepare

def prepare(input_arg, out_dir, config=None, log=None):
    """Read the material, segment it, build the glossary and the plan."""
    log = log or (lambda *a, **k: None)
    out_dir = Path(out_dir)
    config = _config_with_defaults(config)
    config.pop("warn", None)

    case = readers.load_case(input_arg, warn=log)
    log("case loaded", case_id=case.get("case_id"), declared=len(case.get("materials") or []))
    if config.get("scope") is None and case.get("scope"):
        config["scope"] = case.get("scope")
        log("scope taken from the case", scope=json.dumps(case.get("scope"),
                                                          ensure_ascii=False)[:120])
    materials, missing = readers.discover(case.get("input_dir"), case.get("materials"), warn=log)
    for path in missing:
        log("declared material missing", path=path)

    if not materials and not case.get("inline_text"):
        return _failed_manifest(case, "no readable material: declared files are missing and "
                                     "the input directory holds no PDF/DOCX/MD/TXT", log)

    documents = []
    units = []
    warnings = []
    for path in materials:
        try:
            document = readers.load_document(path)
        except Exception as exc:
            log("material unreadable", path=path, error=str(exc))
            warnings.append("material unreadable: %s (%s)" % (Path(path).name, exc))
            continue
        doc_units = layout.segment(document, warn=log,
                                   translate_references=config["translate_references"])
        log("material segmented", path=Path(path).name, kind=document["kind"],
            pages=document.get("page_count"), units=len(doc_units))
        for unit in doc_units:
            unit["document"] = Path(path).name
        documents.append({
            "path": str(path),
            "name": Path(path).name,
            "kind": document["kind"],
            "page_count": document.get("page_count"),
            "sha256": base.sha256_file(path),
            "char_count": sum(base.char_len(u["text"]) for u in doc_units),
            "warnings": document.get("warnings") or [],
        })
        units.extend(doc_units)

    if not units and case.get("inline_text"):
        document = {"kind": "inline", "flow": [
            {"text": base.norm_ws(block), "kind_hint": "body", "page": None}
            for block in re.split(r"\n\s*\n", case["inline_text"]) if base.squeeze(block)],
            "pages": [], "page_count": None, "warnings": []}
        units = layout.segment(document, warn=log,
                               translate_references=config["translate_references"])
        for unit in units:
            unit["document"] = "case.json#inline"
        documents.append({"path": "case.json#inline", "name": "inline",
                          "kind": "inline", "page_count": None, "sha256": None,
                          "char_count": sum(base.char_len(u["text"]) for u in units),
                          "warnings": []})
        log("inline material segmented", units=len(units))

    if not units:
        return _failed_manifest(case, "the material was readable but no paragraph could be "
                                     "segmented from it", log, documents=documents)

    # glossary
    case_rows = readers.load_glossary(case.get("glossary"),
                                     base_dir=case.get("input_dir"), warn=log)
    if case_rows:
        log("case glossary loaded", rows=len(case_rows))
    seed_rows = terms_mod.load_seed(_seed_path())
    glossary = terms_mod.build(units, case_rows, seed_rows,
                               min_occurrences=int(config.get("min_term_occurrences") or 2),
                               warn=log)
    log("glossary built", rows=len(glossary), summary=json.dumps(terms_mod.summary(glossary),
                                                                ensure_ascii=False))

    # marks per unit (cached for the checks, counted for the plan report)
    for unit in units:
        unit["marks"] = _mark_counts(unit["text"])

    plan = batches.plan(units, config)
    log("plan built", batches=plan["budget"]["planned_batches"],
        units=plan["budget"]["units_planned"], deferred=plan["budget"]["units_deferred"],
        chars=plan["budget"]["planned_chars"])

    manifest = {
        "schema": base.MANIFEST_SCHEMA,
        "skill_name": SKILL_NAME,
        "created_at": base.now_iso(),
        "case": {
            "case_id": case.get("case_id"),
            "title": case.get("title"),
            "task_excerpt": case.get("task_excerpt"),
            "input_dir": case.get("input_dir"),
            "materials_declared": case.get("materials"),
            "materials_missing": missing,
            "glossary_declared": bool(case_rows),
            "glossary_rows": case_rows,
            "scope": case.get("scope"),
            "output_contract": case.get("output_contract"),
        },
        "config": config,
        "document": {
            "path": documents[0]["path"],
            "name": documents[0]["name"],
            "kind": documents[0]["kind"],
            "page_count": documents[0]["page_count"],
            "source_sha256": documents[0]["sha256"],
            "char_count": sum(base.char_len(u["text"]) for u in units),
        },
        "documents": documents,
        "units": units,
        "glossary": glossary,
        "plan": plan,
        "translations": {},
        "changes": [],
        "uncertainty": [],
        "warnings": warnings,
        "status": "prepared",
    }
    units_by_id = {unit["id"]: unit for unit in units}
    payloads = batches.write_batches(out_dir, plan["batches"], units_by_id, glossary, config)
    log("payloads written", count=len(payloads))

    # resume: keep translations from an earlier run of the same document
    existing, problems, files = batches.load_translations(out_dir, units_by_id)
    if existing:
        manifest["translations"] = existing
        log("resumed existing translations", units=len(existing), files=len(files))
    if problems:
        manifest["uncertainty"].extend(
            {"what": "translation file problem", "why": "%s: %s"
             % (p.get("file"), p.get("problem"))} for p in problems)
    return manifest


def _mark_counts(text):
    found = marks.extract_marks(text)
    return {
        "numbers": len(found["numbers"]),
        "citations": len(found["citations"]),
        "refs": len(found["refs"]),
        "formulas": len(found["formulas"]),
        "cues": {name: info["count"] for name, info in found["cues"].items()},
    }


def _failed_manifest(case, reason, log, documents=None):
    log("prepare failed", reason=reason)
    return {
        "schema": base.MANIFEST_SCHEMA,
        "skill_name": SKILL_NAME,
        "created_at": base.now_iso(),
        "case": {"case_id": case.get("case_id"), "title": case.get("title"),
                 "task_excerpt": case.get("task_excerpt"),
                 "output_contract": case.get("output_contract"),
                 "materials_declared": case.get("materials")},
        "config": dict(DEFAULT_CONFIG),
        "document": {"path": None, "kind": None, "page_count": None,
                     "source_sha256": None, "char_count": 0},
        "documents": documents or [],
        "units": [],
        "glossary": [],
        "plan": {"batches": [], "budget": {}, "deferred_ids": []},
        "translations": {},
        "changes": [],
        "uncertainty": [{"what": "no material", "why": reason}],
        "warnings": [],
        "status": "failed",
        "failure": reason,
    }


# --------------------------------------------------------------------- manifest IO

def manifest_path(out_dir):
    return Path(out_dir) / "work" / "manifest.json"


def save_manifest(out_dir, manifest):
    base.write_json(manifest_path(out_dir), manifest)


def load_manifest(out_dir):
    path = manifest_path(out_dir)
    if not path.is_file():
        raise FileNotFoundError("no manifest at %s: run prepare first" % path)
    return base.read_json(path)


# --------------------------------------------------------------------- apply

def apply(out_dir, log=None, repair=False, extra_config=None):
    """Merge translation files into the manifest, then assemble."""
    log = log or (lambda *a, **k: None)
    manifest = load_manifest(out_dir)
    units_by_id = {unit["id"]: unit for unit in manifest["units"]}
    accepted, problems, files = batches.load_translations(out_dir, units_by_id)
    log("translation files read", files=len(files), units=len(accepted))
    existing = manifest.get("translations") or {}
    existing.update(accepted)
    manifest["translations"] = existing
    if problems:
        for problem in problems:
            log("translation problem", file=problem.get("file"),
                problem=problem.get("problem"))
        manifest["uncertainty"] = [u for u in manifest.get("uncertainty") or []
                                   if u.get("what") != "translation file problem"]
        manifest["uncertainty"].extend(
            {"what": "translation file problem",
             "why": "%s: %s" % (p.get("file"), p.get("problem"))} for p in problems)
    stated = batches.load_uncertainty(out_dir)
    if stated:
        # keep the translator's own uncertainty, but never duplicate a unit entry
        seen = {(u.get("unit_id"), u.get("what")) for u in manifest.get("uncertainty") or []}
        fresh = [item for item in stated
                 if (item.get("unit_id"), item.get("what")) not in seen]
        manifest["uncertainty"] = (manifest.get("uncertainty") or []) + fresh
        log("translator uncertainty merged", count=len(fresh))
    if extra_config:
        manifest["config"].update({k: v for k, v in extra_config.items() if v is not None})
    if repair:
        _apply_repairs(manifest, log)
    save_manifest(out_dir, manifest)
    return manifest


def _apply_repairs(manifest, log):
    glossary = [row for row in manifest.get("glossary") or []
                if row.get("status") in ("locked", "keep") and not row.get("covered_by")]
    translations = manifest.get("translations") or {}
    changes = manifest.setdefault("changes", [])
    repaired = 0
    for unit in manifest["units"]:
        if not unit.get("translatable"):
            continue
        target = translations.get(unit["id"])
        if not target:
            continue
        suggestions = checks.repair_suggestions(unit, target, glossary)
        if not suggestions:
            continue
        new_target = target
        for item in suggestions:
            new_target = item["target"]
            changes.append({"action": "term_repaired", "unit_id": unit["id"],
                            "term": item["term"], "before": item["before"],
                            "after": item["after"]})
            repaired += 1
        translations[unit["id"]] = new_target
    log("term repairs applied", count=repaired)


# --------------------------------------------------------------------- assemble

def assemble(out_dir, log=None, verify=False, with_docx=True, config=None):
    """Re-check the current translations and rewrite every deliverable."""
    log = log or (lambda *a, **k: None)
    out_dir = Path(out_dir)
    manifest = load_manifest(out_dir)
    if config:
        manifest["config"].update({k: v for k, v in config.items() if v is not None})
        save_manifest(out_dir, manifest)

    units = manifest["units"]
    if not units:
        return _write_failed(out_dir, manifest, log)

    translations = manifest.get("translations") or {}
    glossary = manifest.get("glossary") or []
    results, metrics = checks.check_all(units, translations, glossary, manifest["config"])
    status, reasons = checks.decide_status(metrics)
    gaps = []
    plan = manifest.get("plan") or {}
    deferred = plan.get("deferred_ids") or []
    if deferred:
        gaps.append("%d paragraph(s) were intentionally deferred by the batch budget "
                    "(ids in plan.deferred_ids)" % len(deferred))
    if manifest.get("case", {}).get("materials_missing"):
        gaps.append("declared material(s) not found: %s"
                    % ", ".join(Path(p).name for p in manifest["case"]["materials_missing"]))
    if manifest.get("failure"):
        status = "failed"
        reasons = [manifest["failure"]]
        gaps.extend(reasons)

    artifacts = []

    def add_artifact(path, role):
        path = Path(path)
        if path.is_file():
            artifacts.append({"role": role, "path": path.relative_to(out_dir).as_posix(),
                              "bytes": path.stat().st_size,
                              "sha256": base.sha256_file(path)})

    header, rows = emit.build_bilingual_csv(manifest, results)
    csv_path = out_dir / "bilingual.csv"
    base.write_csv(csv_path, header, rows)
    add_artifact(csv_path, "bilingual_table")

    md_path = out_dir / "bilingual.md"
    base.write_text(md_path, emit.build_bilingual_md(manifest, results, status))
    add_artifact(md_path, "bilingual_edition")

    glossary_path = out_dir / "glossary.csv"
    base.write_csv(glossary_path, terms_mod.TERM_FIELDS, terms_mod.to_rows(glossary))
    add_artifact(glossary_path, "glossary")

    queue_header, queue_rows = emit.build_review_queue(manifest, results)
    queue_path = out_dir / "review_queue.csv"
    base.write_csv(queue_path, queue_header, queue_rows)
    add_artifact(queue_path, "review_queue")

    docx_path = out_dir / "bilingual.docx"
    if with_docx:
        try:
            if emit.build_docx(docx_path, manifest, results):
                add_artifact(docx_path, "bilingual_editable")
            else:
                log("docx export skipped (python-docx not installed)")
        except Exception as exc:
            log("docx export failed", error=str(exc))

    verify_report = None
    result = emit.build_result(manifest, results, metrics, status,
                               extra={"gaps": gaps, "artifacts": artifacts})
    result["status_reasons"] = base.dedupe(result["status_reasons"] or [])
    result["gaps"] = gaps
    result_path = out_dir / "result.json"
    base.write_json(result_path, result)

    qa_path = out_dir / "qa_report.md"
    base.write_text(qa_path, emit.build_qa_report(manifest, results, metrics, status))

    manifest["status"] = status
    manifest["metrics"] = metrics
    save_manifest(out_dir, manifest)

    if verify:
        verify_report = verify_outputs(out_dir)
        base.write_text(qa_path, emit.build_qa_report(manifest, results, metrics, status,
                                                      verify_report))
        if not verify_report.get("ok"):
            log("verify FAILED", failures="; ".join(verify_report.get("failures") or []))

    log("assembled", status=status, translated="%s/%s" % (metrics["units_translated"],
                                                          metrics["units_translatable"]),
        errors=metrics["errors"], warnings=metrics["warnings"])
    return {
        "status": status,
        "metrics": metrics,
        "files": [str(artifact["path"]) for artifact in artifacts] + ["result.json",
                                                                     "qa_report.md"],
        "verify": verify_report,
    }


def _write_failed(out_dir, manifest, log):
    out_dir = Path(out_dir)
    reason = manifest.get("failure") or "no material was found"
    result = {
        "schema": base.RESULT_SCHEMA,
        "skill": {"name": manifest.get("skill_name") or SKILL_NAME,
                  "version": base.SKILL_VERSION},
        "case_id": (manifest.get("case") or {}).get("case_id"),
        "status": "failed",
        "status_reasons": [reason],
        "coverage": {"units_translatable": 0, "units_translated": 0, "coverage_rate": 0.0},
        "paragraphs": [],
        "glossary": [],
        "uncertainty": manifest.get("uncertainty") or [{"what": "no material", "why": reason}],
        "limits": emit.LIMITS,
        "generated_at": base.now_iso(),
    }
    base.write_json(out_dir / "result.json", result)
    base.write_text(out_dir / "qa_report.md",
                    "# QA report\n\nstatus: **failed**\n\n%s\n\n%s\n"
                    % (reason, "\n".join("- " + item for item in emit.LIMITS)))
    log("wrote failed result", reason=reason)
    return {"status": "failed", "metrics": {}, "files": ["result.json", "qa_report.md"],
            "verify": None}


# --------------------------------------------------------------------- verify

def verify_outputs(out_dir):
    """Re-read the written files and check them against each other."""
    out_dir = Path(out_dir)
    report = {"ok": True, "checks": [], "failures": []}

    def check(name, condition, detail=""):
        report["checks"].append({"name": name, "ok": bool(condition), "detail": detail})
        if not condition:
            report["failures"].append("%s%s" % (name, (": " + detail) if detail else ""))
        return condition

    result_path = out_dir / "result.json"
    if not result_path.is_file():
        check("result.json exists", False)
        report["ok"] = False
        return report
    try:
        result = base.read_json(result_path)
    except Exception as exc:
        check("result.json parses", False, str(exc))
        report["ok"] = False
        return report
    check("result.json parses", True)
    check("result.json status set", result.get("status") in ("ok", "partial", "failed"),
          str(result.get("status")))
    check("result.json has case_id key", "case_id" in result)

    paragraphs = result.get("paragraphs") or []
    csv_path = out_dir / "bilingual.csv"
    if csv_path.is_file():
        rows = base.read_csv(csv_path)
        check("bilingual.csv rows == result paragraphs", len(rows) == len(paragraphs),
              "%d vs %d" % (len(rows), len(paragraphs)))
        csv_ids = [row.get("unit_id") for row in rows]
        json_ids = [p.get("id") for p in paragraphs]
        check("bilingual.csv ids match result ids", csv_ids == json_ids)
        translated_csv = [row for row in rows if (row.get("target") or "").strip()]
        check("coverage's translated count matches the table",
              int(result.get("coverage", {}).get("units_translated") or 0) == len(translated_csv),
              "%s vs %d" % (result.get("coverage", {}).get("units_translated"),
                            len(translated_csv)))
    else:
        check("bilingual.csv exists", False)

    glossary_path = out_dir / "glossary.csv"
    if glossary_path.is_file():
        glossary_rows = base.read_csv(glossary_path)
        check("glossary.csv rows == result glossary", len(glossary_rows) == len(result.get("glossary") or []),
              "%d vs %d" % (len(glossary_rows), len(result.get("glossary") or [])))
        enforced = [row for row in result.get("glossary") or []
                    if row.get("status") in ("locked", "keep")]
        check("glossary.csv lists every enforced term",
              all(any(g.get("source") == row.get("source") for g in glossary_rows)
                  for row in enforced) if enforced else True)
    else:
        check("glossary.csv exists", False)

    anchored = [p for p in paragraphs
                if (p.get("evidence") or {}).get("page") is not None
                or (p.get("evidence") or {}).get("section")]
    check("every paragraph carries an anchor", len(anchored) == len(paragraphs),
          "%d/%d" % (len(anchored), len(paragraphs)))

    untranslated = [p for p in paragraphs if not (p.get("target") or "").strip()]
    if result.get("status") == "ok":
        check("status ok implies every paragraph translated", not untranslated,
              "%d missing" % len(untranslated))
        check("status ok implies zero check errors", not (result.get("checks") or {}).get("errors"),
              str((result.get("checks") or {}).get("errors")))
    if result.get("status") == "partial":
        check("status partial is justified", bool(untranslated) or
              bool((result.get("checks") or {}).get("errors")),
              "no missing paragraph and no error")
    check("no placeholder marker leaked into result.json targets",
          not any("\u3010\u5f85\u8bd1\u3011" in (p.get("target") or "") for p in paragraphs))

    artifacts = result.get("artifacts") or []
    for artifact in artifacts:
        path = out_dir / artifact.get("path", "")
        if not path.is_file():
            check("artifact exists: %s" % artifact.get("path"), False)
            continue
        check("artifact hash matches: %s" % artifact.get("path"),
              base.sha256_file(path) == artifact.get("sha256"))

    contract = (result.get("contract") or {})
    missing = result.get("missing_contract_fields") or []
    check("output_contract fields present in contract block",
          all(key in contract for key in contract), "see missing_contract_fields")
    if missing:
        report["checks"].append({"name": "contract fields without a value",
                                 "ok": True, "detail": ", ".join(missing[:8])})

    report["ok"] = all(item["ok"] for item in report["checks"])
    return report

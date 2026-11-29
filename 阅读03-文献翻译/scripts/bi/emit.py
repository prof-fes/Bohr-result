"""Deliverables: result.json, the bilingual table, the glossary and the QA report.

Everything here is derived from the manifest (segmentation + translations) and the
check results. `assemble` is idempotent: the same manifest produces the same
files, and re-assembling after a few more batches never loses earlier work.

The reader-facing artifacts are:
    result.json          machine contract, per paragraph, with evidence
    bilingual.md         the side-by-side edition to read
    bilingual.csv        the same table for spreadsheets
    bilingual.docx       the same table as an editable document (optional)
    glossary.csv         the term table, including what was not enforced
    qa_report.md         what passed, what failed, what the checks cannot prove
    review_queue.csv     the paragraphs a human should confirm
"""

from __future__ import annotations

import re
from pathlib import Path

from . import base

LIMITS = [
    "The checks are lexical: they cannot prove that a sentence means the same "
    "thing. What they do prove is that numbers, units, citations, cross-references, "
    "formula tokens, glossary targets and logical cue words survived.",
    "Paragraph boundaries come from layout heuristics. A merged or split "
    "paragraph is numbered consistently downstream, but the split can be wrong: "
    "spot-check one page of bilingual.md against the PDF.",
    "Only glossary rows with status locked/keep are enforced; term coverage is "
    "bounded by the glossary (see glossary.csv).",
    "Reference lists, author blocks and affiliations are segmented but not "
    "translated by default; pass --translate-references to include them.",
    "No machine translation happens inside the scripts: the target text is "
    "whatever the agent or the human supplied, and the skill's job is to make it "
    "checkable and consistent.",
]

CONTRACT_MAP = [
    (("bilingual", "translation", "translated", "target_text", "\u8bd1\u6587",
      "\u53cc\u8bed", "\u5bf9\u7167"), "paragraphs"),
    (("glossary", "terminolog", "term_table", "\u672f\u8bed"), "glossary"),
    (("qa", "check", "verification", "quality", "\u6838\u9a8c", "\u68c0\u67e5"),
     "checks_summary"),
    (("coverage", "completeness", "\u5b8c\u6574", "\u8986\u76d6"), "coverage"),
    (("evidence", "source", "anchor", "locat", "\u4f9d\u636e", "\u5b9a\u4f4d"),
     "evidence"),
    (("uncertain", "unknown", "gap", "\u4e0d\u786e\u5b9a", "\u672a\u62a5\u544a"),
     "uncertainty"),
    (("metric", "\u6307\u6807"), "metrics"),
    (("section", "outline", "structure", "\u7ed3\u6784", "\u7ae0\u8282"), "sections"),
    (("table", "\u8868\u683c"), "tables"),
    (("change", "revision", "\u4fee\u6539", "\u53d8\u66f4"), "changes"),
    (("status", "\u72b6\u6001", "\u8fd0\u884c"), "status"),
    (("case_id", "caseId", "id"), "case_id"),
    (("document", "paper", "title", "\u9898\u76ee", "\u6587\u6863"), "document"),
]


def _contract_keys(contract):
    keys = []
    if isinstance(contract, dict):
        for key, value in contract.items():
            if key.lower() in ("required", "optional", "schema", "type", "description"):
                if isinstance(value, dict):
                    keys.extend(_contract_keys(value))
                continue
            keys.append(key)
            if isinstance(value, dict):
                nested = _contract_keys(value)
                keys.extend("%s.%s" % (key, n) for n in nested)
    elif isinstance(contract, (list, tuple)):
        for item in contract:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict):
                keys.extend(_contract_keys(item))
    elif isinstance(contract, str):
        for piece in re.split(r"[\n,;]+", contract):
            piece = piece.strip().lstrip("-*0123456789. ")
            if piece and len(piece) < 60:
                keys.append(piece)
    out = []
    for key in keys:
        cleaned = re.sub(r"\s+", " ", str(key)).strip()
        if cleaned and cleaned not in out:
            out.append(cleaned)
    return out


def route_contract(contract, values):
    """Fill the case's output_contract field names with real values."""
    mapping = {}
    missing = []
    for key in _contract_keys(contract):
        low = key.lower()
        target = None
        for needles, value_key in CONTRACT_MAP:
            if any(needle in low for needle in needles):
                target = value_key
                break
        if target is None:
            mapping[key] = None
            missing.append(key)
            continue
        mapping[key] = values.get(target)
        if mapping[key] is None:
            missing.append(key)
    return mapping, missing


def _status_reasons(status, metrics, gaps):
    reasons = []
    if status == "partial":
        missing = metrics.get("units_translatable", 0) - metrics.get("units_translated", 0)
        if missing > 0:
            reasons.append("%d of %d translatable paragraphs are still untranslated"
                           % (missing, metrics.get("units_translatable", 0)))
        if metrics.get("errors"):
            reasons.append("%d check error(s) remain (see qa_report.md)"
                           % metrics["errors"])
    for gap in gaps or []:
        reasons.append(gap)
    return base.dedupe(reasons)


def build_result(manifest, check_results, metrics, status, extra=None):
    """The machine-readable contract."""
    extra = extra or {}
    units = manifest["units"]
    translations = manifest.get("translations") or {}
    glossary = manifest.get("glossary") or []
    results_by_id = {r["unit_id"]: r for r in check_results}

    paragraphs = []
    sections = []
    seen_sections = set()
    for unit in units:
        section = unit.get("section") or "Body"
        if section not in seen_sections:
            seen_sections.add(section)
            sections.append({"name": section, "key": unit.get("section_key"),
                             "page": unit.get("page")})
        if not unit.get("translatable"):
            continue
        target = translations.get(unit["id"], "")
        result = results_by_id.get(unit["id"]) or {"checks": {}, "errors": [],
                                                   "warnings": [], "status": "pending"}
        evidence = {
            "page": unit.get("page"),
            "pages": unit.get("pages"),
            "section": section,
            "section_key": unit.get("section_key"),
            "bbox": unit.get("bbox"),
            "source_sha256": unit.get("source_sha256"),
            "sentence_ids": [s["id"] for s in unit.get("sentences") or []],
        }
        paragraphs.append({
            "id": unit["id"],
            "kind": unit["kind"],
            "page": unit.get("page"),
            "pages": unit.get("pages"),
            "section": section,
            "source": unit["text"],
            "target": target,
            "status": "translated" if target else "untranslated",
            "evidence": evidence,
            "checks": result.get("checks"),
            "errors": result.get("errors") or [],
            "warnings": result.get("warnings") or [],
        })

    coverage = {
        "units_total": metrics.get("units_total"),
        "units_translatable": metrics.get("units_translatable"),
        "units_translated": metrics.get("units_translated"),
        "coverage_rate": metrics.get("coverage_rate"),
        "char_coverage_rate": metrics.get("char_coverage_rate"),
        "by_kind": metrics.get("by_kind"),
    }
    checks_summary = {
        key: metrics.get(key) for key in (
            "errors", "warnings", "numbers_checked", "numbers_missing",
            "number_fidelity_rate", "citations_checked", "citations_missing",
            "citation_fidelity_rate", "refs_checked", "refs_missing",
            "ref_fidelity_rate", "enforced_terms", "term_occurrences_checked",
            "term_violations", "term_consistency_rate",
        )
    }
    evidence = {
        "document": manifest["document"].get("path"),
        "page_count": manifest["document"].get("page_count"),
        "anchors": "each paragraph carries page, bbox and source_sha256 in paragraphs[].evidence",
        "bilingual_table": "bilingual.csv",
    }
    uncertainty = list(manifest.get("uncertainty") or [])
    for unit in units:
        if unit.get("suspect"):
            uncertainty.append({
                "unit_id": unit["id"],
                "what": "source paragraph not translatable: it could not be read reliably",
                "why": unit.get("suspect_reason") or "unreconstructable source line",
            })
    for unit in units:
        if unit.get("translatable") and not translations.get(unit["id"]):
            uncertainty.append({
                "unit_id": unit["id"],
                "what": "paragraph not translated",
                "why": "not reached within the translation budget"
                       if unit["id"] in (manifest.get("plan", {}).get("deferred_ids") or [])
                       else "no translation was supplied for this paragraph",
            })
    values = {
        "paragraphs": paragraphs,
        "glossary": glossary,
        "checks_summary": checks_summary,
        "coverage": coverage,
        "evidence": evidence,
        "uncertainty": uncertainty,
        "metrics": metrics,
        "sections": sections,
        "tables": [p for p in paragraphs if p["kind"] == "table"],
        "changes": manifest.get("changes") or [],
        "status": status,
        "case_id": manifest.get("case", {}).get("case_id"),
        "document": {
            "path": manifest["document"].get("path"),
            "kind": manifest["document"].get("kind"),
            "page_count": manifest["document"].get("page_count"),
            "source_sha256": manifest["document"].get("source_sha256"),
            "characters": manifest["document"].get("char_count"),
        },
    }
    contract = manifest.get("case", {}).get("output_contract")
    contract_values, missing_contract = route_contract(contract, values)

    result = {
        "schema": base.RESULT_SCHEMA,
        "skill": {"name": manifest.get("skill_name") or "paper-translate",
                  "version": base.SKILL_VERSION},
        "case_id": values["case_id"],
        "status": status,
        "status_reasons": _status_reasons(status, metrics, extra.get("gaps")),
        "target_language": manifest.get("config", {}).get("target_language"),
        "document": values["document"],
        "task": manifest.get("case", {}).get("task_excerpt"),
        "summary": {
            "paragraphs": coverage["units_translated"],
            "paragraphs_available": coverage["units_translatable"],
            "coverage_rate": coverage["coverage_rate"],
            "terms_enforced": checks_summary["enforced_terms"],
            "term_consistency_rate": checks_summary["term_consistency_rate"],
            "number_fidelity_rate": checks_summary["number_fidelity_rate"],
            "citation_fidelity_rate": checks_summary["citation_fidelity_rate"],
            "errors": checks_summary["errors"],
            "warnings": checks_summary["warnings"],
        },
        "coverage": coverage,
        "metrics": metrics,
        "checks": checks_summary,
        "sections": sections,
        "paragraphs": paragraphs,
        "glossary": glossary,
        "uncertainty": uncertainty,
        "changes": manifest.get("changes") or [],
        "sources": [{"path": manifest["document"].get("path"),
                     "sha256": manifest["document"].get("source_sha256"),
                     "page_count": manifest["document"].get("page_count"),
                     "kind": manifest["document"].get("kind")}],
        "evidence": evidence,
        "limits": LIMITS,
        "contract": contract_values,
        "missing_contract_fields": missing_contract,
        "plan": manifest.get("plan"),
        "artifacts": extra.get("artifacts") or [],
        "generated_at": base.now_iso(),
    }
    return result


# --------------------------------------------------------------------- markdown


def _anchor(unit):
    """Human-readable location: page span for PDFs, section for text inputs."""
    pages = [p for p in (unit.get("pages") or []) if p]
    if len(pages) > 1:
        return "p.%s-%s" % (pages[0], pages[-1])
    if pages:
        return "p.%s" % pages[0]
    return ""
def _md_escape(text):
    return (text or "").replace("\r", " ").replace("\n", " ").strip()


def build_bilingual_md(manifest, check_results, status):
    units = manifest["units"]
    translations = manifest.get("translations") or {}
    results = {r["unit_id"]: r for r in check_results}
    lines = []
    doc = manifest["document"]
    lines.append("# Bilingual edition \u00b7 \u53cc\u8bed\u5bf9\u7167")
    lines.append("")
    lines.append("- source: `%s` (%s, %s page(s), %s characters)"
                 % (Path(doc.get("path") or "?").name, doc.get("kind"),
                    doc.get("page_count") or "?", doc.get("char_count")))
    lines.append("- target language: `%s`" % manifest.get("config", {}).get("target_language"))
    lines.append("- status: **%s**" % status)
    glossary = manifest.get("glossary") or []
    enforced = [row for row in glossary if row.get("status") in ("locked", "keep")
                and not row.get("covered_by")]
    lines.append("- enforced glossary terms: %d (full table in `glossary.csv`)" % len(enforced))
    lines.append("")
    lines.append("> Every paragraph keeps its id, page and section. `EN` is verbatim from the")
    lines.append("> extracted source; `ZH` is the supplied translation. Untranslated paragraphs")
    lines.append("> are marked **\u5f85\u8bd1** on purpose - nothing is filled in silently.")
    lines.append("")
    current_section = None
    for unit in units:
        if not unit.get("translatable") and not unit.get("suspect"):
            continue
        if unit.get("suspect"):
            if unit.get("page") is None and unit.get("section") is None:
                continue
            lines.append("")
            lines.append("### %s \u00b7 unreadable source line" % unit["id"])
            lines.append("")
            lines.append("**EN** %s" % _md_escape(unit["text"]))
            lines.append("")
            lines.append("**ZH** **\u5f85\u8bd1** - the source line could not be read "
                         "reliably (two text fragments share one baseline in the PDF); "
                         "see `result.json` `uncertainty`.")
            lines.append("")
            continue
        section = unit.get("section") or "Body"
        if section != current_section:
            current_section = section
            lines.append("")
            lines.append("## %s" % section)
            lines.append("")
        target = translations.get(unit["id"], "")
        result = results.get(unit["id"]) or {}
        anchor = _anchor(unit)
        heading = "### %s" % unit["id"]
        if anchor:
            heading += " \u00b7 " + anchor
        lines.append(heading + " \u00b7 " + unit["kind"])
        lines.append("")
        lines.append("**EN** %s" % _md_escape(unit["text"]))
        lines.append("")
        if target:
            lines.append("**ZH** %s" % _md_escape(target))
            problems = (result.get("errors") or []) + (result.get("warnings") or [])
            if problems:
                codes = ", ".join(sorted({p["code"] for p in problems}))
                lines.append("")
                lines.append("_checks: %s_" % codes)
        else:
            lines.append("**ZH** **\u5f85\u8bd1** - not translated in this run "
                         "(see `qa_report.md` and `review_queue.csv`).")
        lines.append("")
    return "\n".join(lines) + "\n"


def build_bilingual_csv(manifest, check_results):
    translations = manifest.get("translations") or {}
    results = {r["unit_id"]: r for r in check_results}
    rows = []
    for unit in manifest["units"]:
        if not unit.get("translatable"):
            continue
        result = results.get(unit["id"]) or {}
        errors = result.get("errors") or []
        warnings = result.get("warnings") or []
        checks = result.get("checks") or {}
        terms_used = checks.get("terms") or []
        rows.append([
            unit["id"], unit.get("page"),
            ",".join(str(p) for p in (unit.get("pages") or [])),
            unit.get("section"), unit["kind"],
            base.char_len(unit["text"]),
            base.char_len(translations.get(unit["id"], "")),
            unit["text"], translations.get(unit["id"], ""),
            "translated" if translations.get(unit["id"]) else "untranslated",
            "|".join(sorted({e["code"] for e in errors})),
            "|".join(sorted({w["code"] for w in warnings})),
            "|".join(terms_used[:12]),
        ])
    return (["unit_id", "page", "pages", "section", "kind", "source_chars",
             "target_chars", "source", "target", "status", "errors", "warnings",
             "terms"], rows)


def build_review_queue(manifest, check_results):
    translations = manifest.get("translations") or {}
    results = {r["unit_id"]: r for r in check_results}
    rows = []
    for unit in manifest["units"]:
        if not unit.get("translatable"):
            continue
        result = results.get(unit["id"]) or {}
        target = translations.get(unit["id"], "")
        reasons = []
        severity = "info"
        if not target:
            reasons.append("untranslated")
            severity = "high"
        for error in result.get("errors") or []:
            reasons.append("E:%s(%s)" % (error["code"], error["detail"]))
            severity = "high"
        for warning in result.get("warnings") or []:
            reasons.append("W:%s(%s)" % (warning["code"], warning["detail"]))
            if severity == "info":
                severity = "medium"
        cues = (result.get("checks") or {}).get("cues") or {}
        unkept = [name for name, info in cues.items()
                  if info.get("source_count") and not info.get("kept")]
        if unkept:
            reasons.append("cue:%s" % ",".join(unkept))
        if not reasons:
            continue
        rows.append([unit["id"], unit.get("page"), unit.get("section"), unit["kind"],
                     severity, "; ".join(reasons)[:400],
                     base.truncate(unit["text"], 180), base.truncate(target, 180)])
    return (["unit_id", "page", "section", "kind", "severity", "reason",
             "source_excerpt", "target_excerpt"], rows)


def build_qa_report(manifest, check_results, metrics, status, verify_report=None):
    translations = manifest.get("translations") or {}
    glossary = manifest.get("glossary") or []
    lines = []
    lines.append("# QA report \u00b7 \u8bd1\u6587\u6838\u9a8c")
    lines.append("")
    lines.append("Generated by `paper-translate` %s." % base.SKILL_VERSION)
    lines.append("")
    lines.append("## Status")
    lines.append("")
    lines.append("| field | value |")
    lines.append("|-|-|")
    lines.append("| status | **%s** |" % status)
    lines.append("| paragraphs translated | %s / %s |"
                 % (metrics.get("units_translated"), metrics.get("units_translatable")))
    lines.append("| character coverage | %.1f%% |"
                 % (100.0 * (metrics.get("char_coverage_rate") or 0.0)))
    lines.append("| check errors | %s |" % metrics.get("errors"))
    lines.append("| check warnings | %s |" % metrics.get("warnings"))
    lines.append("| enforced terms | %s |" % metrics.get("enforced_terms"))
    lines.append("| term consistency | %s |" % _fmt_rate(metrics.get("term_consistency_rate")))
    lines.append("| number fidelity | %s (%s checked) |"
                 % (_fmt_rate(metrics.get("number_fidelity_rate")),
                    metrics.get("numbers_checked")))
    lines.append("| citation fidelity | %s (%s checked) |"
                 % (_fmt_rate(metrics.get("citation_fidelity_rate")),
                    metrics.get("citations_checked")))
    lines.append("| cross-reference fidelity | %s (%s checked) |"
                 % (_fmt_rate(metrics.get("ref_fidelity_rate")),
                    metrics.get("refs_checked")))
    lines.append("")
    by_kind = metrics.get("by_kind") or {}
    if by_kind:
        lines.append("## Coverage by paragraph kind")
        lines.append("")
        lines.append("| kind | translated | total |")
        lines.append("|-|-|-|")
        for kind in sorted(by_kind):
            bucket = by_kind[kind]
            lines.append("| %s | %s | %s |" % (kind, bucket["translated"], bucket["total"]))
        lines.append("")
    problems = {}
    for result in check_results:
        for error in result.get("errors") or []:
            problems.setdefault(("error", error["code"]), []).append(
                (result["unit_id"], error["detail"]))
        for warning in result.get("warnings") or []:
            problems.setdefault(("warning", warning["code"]), []).append(
                (result["unit_id"], warning["detail"]))
    if problems:
        lines.append("## Findings")
        lines.append("")
        lines.append("| severity | code | count | paragraphs |")
        lines.append("|-|-|-|-|")
        for (severity, code), items in sorted(problems.items(),
                                              key=lambda kv: (-len(kv[1]), kv[0])):
            ids = base.dedupe([unit_id for unit_id, _ in items])
            lines.append("| %s | %s | %d | %s |"
                         % (severity, code, len(items),
                            ", ".join(ids[:8]) + (" \u2026" if len(ids) > 8 else "")))
        lines.append("")
        lines.append("The detail of every finding is in `review_queue.csv` and in "
                     "`result.json` (`paragraphs[].errors`).")
        lines.append("")
    violations = []
    for result in check_results:
        for item in (result.get("checks") or {}).get("term_violations") or []:
            violations.append((result["unit_id"], item))
    if violations:
        lines.append("## Glossary violations")
        lines.append("")
        lines.append("| paragraph | term | expected | severity |")
        lines.append("|-|-|-|-|")
        for unit_id, item in violations[:40]:
            lines.append("| %s | %s | %s | %s |"
                         % (unit_id, item.get("term"), item.get("expected"),
                            item.get("severity")))
        lines.append("")
    enforced = [row for row in glossary if row.get("status") in ("locked", "keep")]
    if enforced:
        lines.append("## Enforced glossary")
        lines.append("")
        lines.append("| source | target | status | authority | occurrences |")
        lines.append("|-|-|-|-|-|")
        for row in sorted(enforced, key=lambda r: -r.get("occurrences", 0))[:30]:
            lines.append("| %s | %s | %s | %s | %s |"
                         % (row["source"], row["target"], row["status"],
                            row.get("authority"), row.get("occurrences")))
        lines.append("")
    if verify_report:
        lines.append("## Re-read verification")
        lines.append("")
        lines.append("`verify` re-reads the written files from disk and re-derives the "
                     "numbers below; it never trusts the in-memory state.")
        lines.append("")
        lines.append("| check | result |")
        lines.append("|-|-|")
        for item in verify_report.get("checks") or []:
            lines.append("| %s | %s |" % (item["name"], "pass" if item["ok"] else "FAIL"))
        lines.append("")
        if not verify_report.get("ok"):
            lines.append("**FAILED checks:** %s"
                         % "; ".join(verify_report.get("failures") or []))
            lines.append("")
    lines.append("## What these checks prove, and what they do not")
    lines.append("")
    for limit in LIMITS:
        lines.append("- %s" % limit)
    lines.append("")
    lines.append("## How to fix a finding")
    lines.append("")
    lines.append("```bash")
    lines.append('SKILL=/skills/weekly-skill          # directory containing SKILL.md')
    lines.append('python3 "$SKILL/scripts/translate_paper.py" terms --out OUT --status locked')
    lines.append('python3 "$SKILL/scripts/translate_paper.py" terms --out OUT --set "attention=注意力"')
    lines.append('python3 "$SKILL/scripts/translate_paper.py" apply --out OUT   # merge edited batches')
    lines.append('python3 "$SKILL/scripts/translate_paper.py" assemble --out OUT --repair')
    lines.append('python3 "$SKILL/scripts/translate_paper.py" verify --out OUT')
    lines.append("```")
    lines.append("")
    return "\n".join(lines) + "\n"


def _fmt_rate(rate):
    if rate is None:
        return "n/a"
    return "%.1f%%" % (rate * 100.0)


# --------------------------------------------------------------------- docx

def build_docx(path, manifest, check_results):
    """Optional editable edition; returns True when written."""
    try:
        from docx import Document  # type: ignore
        from docx.shared import Pt  # type: ignore
    except Exception:
        return False
    translations = manifest.get("translations") or {}
    results = {r["unit_id"]: r for r in check_results}
    doc = Document()
    doc.add_heading("Bilingual edition \u00b7 \u53cc\u8bed\u5bf9\u7167", level=0)
    doc.add_paragraph("source: %s" % (manifest["document"].get("path") or ""))
    current_section = None
    for unit in manifest["units"]:
        if not unit.get("translatable"):
            continue
        section = unit.get("section") or "Body"
        if section != current_section:
            current_section = section
            doc.add_heading(section, level=2)
        anchor = "p.%s" % unit.get("page") if unit.get("page") else "p.?"
        header = doc.add_paragraph()
        run = header.add_run("%s \u00b7 %s \u00b7 %s" % (unit["id"], anchor, unit["kind"]))
        run.bold = True
        run.font.size = Pt(9)
        para = doc.add_paragraph()
        run = para.add_run("EN  ")
        run.bold = True
        run.font.size = Pt(8)
        run = para.add_run(unit["text"])
        run.font.size = Pt(9)
        para2 = doc.add_paragraph()
        run = para2.add_run("ZH  ")
        run.bold = True
        run.font.size = Pt(8)
        target = translations.get(unit["id"]) or "\u3010\u5f85\u8bd1\u3011"
        run = para2.add_run(target)
        run.font.size = Pt(9)
        problems = (results.get(unit["id"]) or {}).get("warnings") or []
        errors = (results.get(unit["id"]) or {}).get("errors") or []
        if problems or errors:
            note = doc.add_paragraph()
            run = note.add_run("checks: %s" % ", ".join(
                sorted({p["code"] for p in problems + errors})))
            run.italic = True
            run.font.size = Pt(7)
    doc.save(str(path))
    return True

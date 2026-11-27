"""Assemble the deliverables: bilingual table, QA report, review queue, result.json.

The bilingual output is the product. Everything else exists so a reviewer can
check it without trusting the translator: each row carries its page, its box, the
verbatim source, the locked terms it had to obey, and the checks it passed.
"""

from __future__ import annotations

import csv
import os
import re

from . import checks as checks_mod
from . import glossary as glossary_mod
from . import util


# ---------------------------------------------------------------------------
# per-unit evaluation
# ---------------------------------------------------------------------------


def evaluate(units, translations, terms, target_lang):
    """Run every check and return per-unit records plus a flat issue list."""
    records = []
    issues = []
    tgt_map = {}
    for u in units:
        target = translations.get(u.id)
        if target is None:
            target = u.text if u.policy == "verbatim" else ""
        tgt_map[u.id] = target
        truth = ensure_verbatim(u, target)
        if truth is not None:
            target = truth
            tgt_map[u.id] = target

        unit_issues, stats = checks_mod.check_unit(u, target, terms=terms,
                                                  target_lang=target_lang)
        if u.kind == "table":
            unit_issues.extend(checks_mod.check_table(u, target))
            if any(i.kind.startswith("table_") for i in unit_issues):
                stats["numbers_ok"] = False
        issues.extend(unit_issues)
        hits = glossary_mod.unit_terms(u.text or "", glossary_mod.enforced_terms(terms))
        # real per-unit glossary result, not a placeholder: a locked term that
        # applies to this paragraph either renders as its target or it does not
        glossary_ok = True
        if hits and truth is None:
            for term in hits:
                ok, detail = glossary_mod.check_target(term, u.text or "", target)
                if not ok:
                    glossary_ok = False
                    unit_issues.append(checks_mod.Issue(
                        "term_inconsistent", checks_mod.ERROR, u.id,
                        "term %r should render as %r (%s)"
                        % (term["source"], term.get("target") or term["status"], detail)))
            issues.extend([i for i in unit_issues if i.kind == "term_inconsistent"])
            stats = dict(stats)
            stats["glossary_ok"] = glossary_ok
        errors = [i for i in unit_issues if i.severity == checks_mod.ERROR]
        warns = [i for i in unit_issues if i.severity == checks_mod.WARN]
        records.append({
            "id": u.id,
            "kind": u.kind,
            "page": u.page,
            "section": u.section,
            "level": u.level,
            "policy": u.policy,
            "src_lang": u.src_lang,
            "anchor": u.anchor(),
            "bbox": u.bbox,
            "source": u.text,
            "target": target,
            "status": ("verbatim" if u.policy == "verbatim"
                       else ("ok" if not errors else "check_failed")),
            "glossary": [{"source": t["source"], "target": t.get("target") or "",
                          "status": t["status"]} for t in hits],
            "checks": stats,
            "errors": [i.to_dict() for i in errors],
            "warnings": [i.to_dict() for i in warns],
            "continued_from": u.continued_from,
            "continues_to": u.continues_to,
        })
    return records, issues, tgt_map


def ensure_verbatim(unit, target):
    """Verbatim units are copied from the source, never invented."""
    if unit.policy == "verbatim":
        return unit.text
    return None


# ---------------------------------------------------------------------------
# bilingual.md
# ---------------------------------------------------------------------------


def write_bilingual_md(path, records, meta):
    lines = []
    lines.append("# %s" % (meta.get("doc_title") or "Bilingual translation"))
    lines.append("")
    lines.append("| | |")
    lines.append("|-|-|")
    lines.append("| case | `%s` |" % (meta.get("case_id") or "n/a"))
    lines.append("| source | `%s` (%s) |" % (meta.get("source_name") or "n/a",
                                            ("%s pages" % meta["page_count"])
                                            if meta.get("page_count") else "no page map"))
    lines.append("| target language | %s |" % meta.get("target_language_name"))
    lines.append("| units | %s (%s translated, %s verbatim) |"
                 % (meta.get("units_total"), meta.get("translated"), meta.get("verbatim")))
    lines.append("| status | **%s** |" % meta.get("status"))
    lines.append("| glossary | %s locked / %s proposed |"
                 % (meta.get("glossary_locked"), meta.get("glossary_proposed")))
    lines.append("| checks | %s error(s), %s warning(s) |"
                 % (meta.get("errors"), meta.get("warnings")))
    lines.append("")
    lines.append("Every block below is one source paragraph: the id and anchor point "
                 "back into the PDF, the quoted line is the verbatim source, the line "
                 "under it is the translation. `(verbatim)` marks text the policy keeps "
                 "untranslated (author list, references, formulas) — that is a decision, "
                 "not a missing translation.")
    lines.append("")

    cur_section = None
    for rec in records:
        section = rec.get("section") or ""
        if section != cur_section:
            cur_section = section
            lines.append("")
            lines.append("## %s" % (section or "Body"))
            lines.append("")
        label = rec["id"]
        bits = ["`%s`" % label, rec.get("anchor") or ""]
        if rec.get("status") == "verbatim":
            bits.append("*(verbatim)*")
        if rec.get("continued_from"):
            bits.append("*(continues %s)*" % rec["continued_from"])
        lines.append("**%s**" % " · ".join(b for b in bits if b))
        lines.append("")
        src = rec.get("source") or ""
        if rec.get("kind") == "table":
            lines.append("Source table:")
            lines.append("")
            lines.append("```")
            lines.append(src)
            lines.append("```")
            lines.append("")
            lines.append("Translation:")
            lines.append("")
            lines.append("```")
            lines.append(rec.get("target") or "")
            lines.append("```")
        else:
            lines.append("> %s" % util.one_line(src).replace("> ", "> "))
            lines.append("")
            lines.append(rec.get("target") or "")
        hits = rec.get("glossary") or []
        if hits:
            lines.append("")
            lines.append("`terms:` " + " · ".join(
                "%s → %s" % (h["source"], h["target"] or h["status"]) for h in hits[:8]))
        if rec.get("errors"):
            lines.append("")
            lines.append("`unresolved:` " + "; ".join(
                "%s (%s)" % (e["kind"], util.truncate(e["detail"], 90))
                for e in rec["errors"][:4]))
        lines.append("")

    util.write_text(path, "\n".join(lines) + "\n")
    return path


def write_bilingual_csv(path, records):
    util.ensure_dir(os.path.dirname(os.path.abspath(path)))
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["unit_id", "page", "section", "kind", "policy", "status",
                    "source", "target", "glossary_terms", "errors", "warnings"])
        for rec in records:
            w.writerow([
                rec["id"], rec.get("page") or "", rec.get("section") or "",
                rec["kind"], rec["policy"], rec["status"],
                util.one_line(rec.get("source")), util.one_line(rec.get("target")),
                "; ".join("%s=%s" % (h["source"], h["target"]) for h in rec.get("glossary") or []),
                "; ".join(e["kind"] for e in rec.get("errors") or []),
                "; ".join(e["kind"] for e in rec.get("warnings") or []),
            ])
    return path


def write_review_queue(path, records, glossary_stats):
    """Rows a human must look at before the translation is used."""
    rows = []
    for rec in records:
        for e in (rec.get("errors") or []) + (rec.get("warnings") or []):
            rows.append({
                "unit_id": rec["id"],
                "page": rec.get("page") or "",
                "section": rec.get("section") or "",
                "severity": e.get("severity"),
                "why": e.get("kind"),
                "detail": util.one_line(e.get("detail")),
                "source_quote": util.truncate(util.one_line(rec.get("source")), 160),
                "translation": util.truncate(util.one_line(rec.get("target")), 160),
            })
    for key, entry in (glossary_stats.get("terms") or {}).items():
        if entry["units"] and entry["units_ok"] < entry["units"]:
            rows.append({
                "unit_id": ",".join(v["unit_id"] for v in entry["violations"][:6]),
                "page": "" , "section": "glossary", "severity": checks_mod.ERROR,
                "why": "term_inconsistent",
                "detail": "term %r should render as %r in %d of %d unit(s)"
                          % (entry["source"], entry["target"],
                             entry["units"] - entry["units_ok"], entry["units"]),
                "source_quote": entry["source"], "translation": entry["target"],
            })
    util.ensure_dir(os.path.dirname(os.path.abspath(path)))
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["unit_id", "page", "section", "severity",
                                           "why", "detail", "source_quote", "translation"])
        w.writeheader()
        for row in rows:
            w.writerow(row)
    return path, rows


# ---------------------------------------------------------------------------
# qa_report.md
# ---------------------------------------------------------------------------


def write_qa_report(path, ctx, records, issues, glossary_stats, coverage):
    lines = ["# QA report", ""]
    status = ctx.get("status")
    lines.append("**Status: %s**" % status)
    if ctx.get("status_reasons"):
        for reason in ctx["status_reasons"]:
            lines.append("- %s" % reason)
    lines.append("")

    lines.append("## 1. Coverage")
    lines.append("")
    lines.append("| metric | value |")
    lines.append("|-|-|")
    ordered = ["units_total", "translated", "verbatim", "missing", "empty_targets",
               "duplicate_ids", "out_of_order", "pages", "out_of_scope_units"]
    for key in ordered:
        if key in coverage:
            lines.append("| %s | %s |" % (key, coverage.get(key)))
    for key in sorted(coverage):
        if key in ordered or key in ("by_kind", "missing_ids", "errors", "warnings"):
            continue
        lines.append("| %s | %s |" % (key, coverage.get(key)))
    lines.append("")
    lines.append("Units are numbered `U0001...` in reading order and are never "
                 "renumbered, so `missing` is a real count of source paragraphs with "
                 "no translated counterpart.")
    if coverage.get("out_of_scope_units"):
        lines.append("")
        lines.append("This run was scoped to the units named in `scope`, so "
                     "`out_of_scope_units` paragraphs were deliberately not translated. "
                     "They are still present in `work/segments.jsonl` with their page "
                     "anchors and can be picked up by re-running `prepare` without a scope.")
    lines.append("")

    lines.append("## 2. Checks")
    lines.append("")
    by_kind = {}
    for issue in issues:
        entry = by_kind.setdefault(issue.kind, {"error": 0, "warn": 0, "info": 0,
                                               "units": set()})
        entry[issue.severity] = entry.get(issue.severity, 0) + 1
        entry["units"].add(issue.unit_id)
    lines.append("| check | errors | warnings | units affected |")
    lines.append("|-|-|-|-|")
    if by_kind:
        for kind in sorted(by_kind):
            entry = by_kind[kind]
            lines.append("| %s | %d | %d | %d |" %
                         (kind, entry.get("error", 0), entry.get("warn", 0), len(entry["units"])))
    else:
        lines.append("| (none fired) | 0 | 0 | 0 |")
    lines.append("")

    lines.append("## 3. Glossary enforcement")
    lines.append("")
    terms = glossary_stats.get("terms") or {}
    if terms:
        lines.append("| term | target | status | units with term | units matching | rate |")
        lines.append("|-|-|-|-|-|-|")
        for key in sorted(terms, key=lambda k: -(terms[k]["units"] or 0)):
            entry = terms[key]
            if not entry["units"]:
                continue
            rate = entry["units_ok"] / entry["units"] if entry["units"] else 0.0
            lines.append("| %s | %s | %s | %d | %d | %.0f%% |" %
                         (entry["source"], entry["target"] or "—", entry["status"],
                          entry["units"], entry["units_ok"], rate * 100))
    else:
        lines.append("No glossary term was enforced. That is a valid choice only if the "
                     "task did not ask for terminology control.")
    lines.append("")

    lines.append("## 4. What the checks cannot tell you")
    lines.append("")
    for line in [
        "A passing string check does not prove the sentence means the same thing. "
        "It proves the numbers, citations, references, terms and negation markers survived.",
        "Term consistency is measured against the glossary *you* locked. If a locked "
        "target is a poor rendering, every unit will agree and still be wrong.",
        "Paragraph boundaries come from the layout engine. A paragraph that it merged "
        "or split wrongly is consistent everywhere downstream, so spot-check one page.",
        "Pages with no text layer are listed in `uncertainty`; their content is not "
        "translated and is not guessed.",
    ]:
        lines.append("- " + line)
    lines.append("")

    if ctx.get("uncertainty"):
        lines.append("## 5. Uncertainty")
        lines.append("")
        for item in ctx["uncertainty"]:
            lines.append("- `%s` %s" % (item.get("id") or item.get("scope") or "?",
                                        item.get("what") or item.get("detail") or ""))
        lines.append("")
    util.write_text(path, "\n".join(lines) + "\n")
    return path


# ---------------------------------------------------------------------------
# docx
# ---------------------------------------------------------------------------


def write_docx(path, records, meta):
    try:
        import docx
        from docx.shared import Pt
    except Exception:
        return None
    try:
        doc = docx.Document()
        doc.add_heading(meta.get("doc_title") or "Bilingual translation", level=0)
        note = doc.add_paragraph()
        run = note.add_run(
            "case %s · %s pages · target %s · status %s · %s error(s), %s warning(s)"
            % (meta.get("case_id"), meta.get("page_count"),
               meta.get("target_language_name"), meta.get("status"),
               meta.get("errors"), meta.get("warnings")))
        run.font.size = Pt(8)
        cur = None
        for rec in records:
            if (rec.get("section") or "") != cur:
                cur = rec.get("section") or ""
                doc.add_heading(cur or "Body", level=1)
            head = doc.add_paragraph()
            hr = head.add_run("%s · %s%s" % (rec["id"], rec.get("anchor") or "",
                                             " (verbatim)" if rec.get("status") == "verbatim" else ""))
            hr.bold = True
            hr.font.size = Pt(8)
            src = doc.add_paragraph()
            sr = src.add_run(rec.get("source") or "")
            sr.italic = True
            sr.font.size = Pt(9)
            tgt = doc.add_paragraph()
            tgt.add_run(rec.get("target") or "")
        doc.save(path)
        return path
    except Exception:
        return None


# ---------------------------------------------------------------------------
# result.json
# ---------------------------------------------------------------------------

CONTRACT_ALIASES = {
    "translation": "translation.segments",
    "translations": "translation.segments",
    "bilingual": "translation.segments",
    "bilingual_segments": "translation.segments",
    "segments": "translation.segments",
    "paragraphs": "translation.segments",
    "units": "translation.segments",
    "title": "translation.title",
    "abstract": "translation.abstract",
    "keywords": "translation.keywords",
    "glossary": "glossary.terms",
    "terms": "glossary.terms",
    "terminology": "glossary.terms",
    "qa": "qa",
    "checks": "qa",
    "uncertainty": "uncertainty",
    "page_count": "source.pages",
    "pages": "source.pages",
    "references": "references",
    "tables": "tables",
    "sections": "sections",
    "markdown": "translation.markdown",
    "status": "status",
    "case_id": "case_id",
}


def resolve_contract(result, declared):
    satisfied = {}
    missing = []
    for field in declared or []:
        path = CONTRACT_ALIASES.get(str(field))
        if not path:
            # a declared field we do not know: try the literal key
            if isinstance(result, dict) and field in result:
                satisfied[field] = "present"
            else:
                missing.append(field)
            continue
        value = _dig(result, path)
        if value is None or value == "":
            missing.append(field)
        elif value == [] or value == {}:
            # a legitimately empty answer (e.g. "uncertainty: none") is present:
            # claiming it is missing would be less honest than saying it is empty
            satisfied[field] = path + " (empty)"
        else:
            satisfied[field] = path
    return {
        "declared": list(declared or []),
        "satisfied": satisfied,
        "missing": missing,
        "note": ("Fields in `missing` need judgement, not parsing: fill them in this "
                 "result.json inside /app/output and re-run `assemble`." if missing else
                 "Every declared field is present."),
    }


def _dig(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
        if cur is None:
            return None
    return cur


def build_result(ctx, records, issues, glossary_stats, coverage, translations, terms):
    segments = records
    title_rec = next((r for r in records if r["kind"] == "title"), None)
    abstract_rec = next((r for r in records if r["kind"] == "abstract"), None)
    keywords_rec = next((r for r in records if r["kind"] == "keywords"), None)
    tables = [r for r in records if r["kind"] == "table"]
    references = [r for r in records if r["kind"] == "reference"]
    sections = []
    for r in records:
        if r["kind"] == "heading":
            sections.append({"id": r["id"], "title": r["source"], "target": r["target"],
                             "page": r["page"], "level": r["level"]})

    markdown = _bilingual_markdown(records)

    result = {
        "case_id": ctx.get("case_id"),
        "skill": {"name": util.SKILL_NAME, "version": util.SKILL_VERSION,
                  "schema_version": util.SCHEMA_VERSION},
        "generated_at": util.now_iso(),
        "status": ctx.get("status"),
        "status_reasons": ctx.get("status_reasons") or [],
        "target_language": ctx.get("target_language"),
        "source": ctx.get("source"),
        "inputs": ctx.get("inputs") or [],
        "scope": ctx.get("scope") or {},
        "translation": {
            "title": {"source": title_rec["source"], "target": title_rec["target"]}
            if title_rec else None,
            "abstract": {"source": abstract_rec["source"], "target": abstract_rec["target"],
                         "page": abstract_rec["page"]} if abstract_rec else None,
            "keywords": {"source": keywords_rec["source"], "target": keywords_rec["target"]}
            if keywords_rec else None,
            "segments": segments,
            "markdown": markdown,
        },
        "glossary": {
            "terms": terms,
            "summary": glossary_mod.score(terms),
            "enforcement": {
                "enforced": glossary_stats.get("enforced"),
                "checked_units": glossary_stats.get("checked_units"),
                "violations": glossary_stats.get("violations"),
            },
            "lock_sha256": ctx.get("glossary_sha256"),
        },
        "qa": {
            "errors": sum(1 for i in issues if i.severity == checks_mod.ERROR),
            "warnings": sum(1 for i in issues if i.severity == checks_mod.WARN),
            "checks": _issue_summary(issues),
            "issues": [i.to_dict() for i in issues][:400],
            "issue_total": len(issues),
        },
        "coverage": coverage,
        "tables": tables,
        "references": references,
        "sections": sections,
        "uncertainty": ctx.get("uncertainty") or [],
        "review_queue": ctx.get("review_queue") or [],
        "sources": ctx.get("sources") or [],
        "artifacts": ctx.get("artifacts") or {},
        "change_log": ctx.get("change_log") or [],
        "runtime": ctx.get("runtime") or {},
    }
    return result


def _issue_summary(issues):
    summary = {}
    for issue in issues:
        entry = summary.setdefault(issue.kind, {"error": 0, "warn": 0, "info": 0})
        entry[issue.severity] = entry.get(issue.severity, 0) + 1
    return summary


def _bilingual_markdown(records):
    out = []
    for rec in records:
        anchor = "[%s · %s]" % (rec["id"], rec.get("anchor") or "")
        out.append("%s\n\n> %s\n\n%s\n" % (anchor, util.one_line(rec.get("source")),
                                           rec.get("target") or ""))
    return "\n".join(out)


# ---------------------------------------------------------------------------
# coverage
# ---------------------------------------------------------------------------


def compute_coverage(units, records, translations, issues):
    ids = [u.id for u in units]
    seen = set()
    duplicates = []
    out_of_order = 0
    last = 0
    for uid in ids:
        num = int(uid[1:])
        if num < last:
            out_of_order += 1
        last = max(last, num)
        if uid in seen:
            duplicates.append(uid)
        seen.add(uid)
    missing = []
    empty = []
    for u in units:
        if u.policy == "verbatim":
            continue
        target = translations.get(u.id)
        if target is None:
            missing.append(u.id)
        elif not target.strip():
            empty.append(u.id)
    translated = sum(1 for u in units
                     if u.policy != "verbatim" and (translations.get(u.id) or "").strip())
    verbatim = sum(1 for u in units if u.policy == "verbatim")
    return {
        "units_total": len(units),
        "translated": translated,
        "verbatim": verbatim,
        "missing": len(missing),
        "missing_ids": missing[:40],
        "empty_targets": len(empty),
        "duplicate_ids": len(duplicates),
        "out_of_order": out_of_order,
        "pages": max([u.page or 0 for u in units] + [0]),
        "by_kind": _count_kinds(units),
        "errors": sum(1 for i in issues if i.severity == checks_mod.ERROR),
        "warnings": sum(1 for i in issues if i.severity == checks_mod.WARN),
    }


def _count_kinds(units):
    out = {}
    for u in units:
        out[u.kind] = out.get(u.kind, 0) + 1
    return out


def status_from_coverage(coverage, issues):
    """Decide the honest top-level status."""
    reasons = []
    errors = [i for i in issues if i.severity == checks_mod.ERROR]
    if coverage["units_total"] == 0:
        return "failed", ["no translatable text was extracted from the input"]
    if coverage["translated"] == 0:
        return "failed", ["no unit has a translation"]
    if coverage["missing"]:
        reasons.append("%d source unit(s) have no translation" % coverage["missing"])
    if coverage["empty_targets"]:
        reasons.append("%d unit(s) were returned empty" % coverage["empty_targets"])
    if coverage["duplicate_ids"]:
        reasons.append("%d duplicate unit id(s)" % coverage["duplicate_ids"])
    if errors:
        reasons.append("%d check error(s) remain (see review_queue.csv)" % len(errors))
    if reasons:
        return "partial", reasons
    return "ok", []

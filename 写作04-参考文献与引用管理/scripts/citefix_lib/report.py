"""Assemble ``result.json`` and the human report.

The contract fields are the deliverable; the report is the explanation.  Both are
generated from the same run object so they cannot disagree, and the contract
routing refuses to invent a value: a requested field with no real artifact behind
it becomes ``null`` and is listed in ``output_contract.missing``.
"""
import hashlib
import json
import os
import platform
import sys

from . import placement
from . import style as S
from . import textutil as T

# field name -> how to get it out of the run
ROUTES = {
    "manuscript": lambda r: r.get("manuscript_fixed"),
    "manuscript_fixed": lambda r: r.get("manuscript_fixed"),
    "revised_manuscript": lambda r: r.get("manuscript_fixed"),
    "polished_manuscript": lambda r: r.get("manuscript_fixed"),
    "paper": lambda r: r.get("manuscript_fixed"),
    "draft": lambda r: r.get("manuscript_fixed"),
    "text": lambda r: r.get("manuscript_fixed"),
    "article": lambda r: r.get("manuscript_fixed"),
    "reference_list": lambda r: r.get("reference_list"),
    "references": lambda r: r.get("reference_list"),
    "bibliography": lambda r: r.get("reference_list"),
    "reference_entries": lambda r: r.get("reference_list"),
    "formatted_references": lambda r: r.get("reference_list"),
    "citations": lambda r: r.get("citation_map"),
    "citation_map": lambda r: r.get("citation_map"),
    "intext_citations": lambda r: r.get("citation_map"),
    "citation_audit": lambda r: r.get("citation_map"),
    "numbering": lambda r: r.get("numbering"),
    "number_map": lambda r: r.get("number_map"),
    "renumbering": lambda r: r.get("number_map"),
    "duplicates": lambda r: r.get("dedupe"),
    "dedupe": lambda r: r.get("dedupe"),
    "merged_entries": lambda r: r.get("dedupe", {}).get("clusters"),
    "verification": lambda r: r.get("verification"),
    "audit": lambda r: r.get("verification"),
    "checks": lambda r: r.get("verification", {}).get("checks"),
    "changes": lambda r: r.get("changes"),
    "change_log": lambda r: r.get("changes"),
    "diff": lambda r: r.get("diff"),
    "issues": lambda r: r.get("placement", {}).get("findings"),
    "findings": lambda r: r.get("placement", {}).get("findings"),
    "placement": lambda r: r.get("placement"),
    "uncertainty": lambda r: r.get("uncertainty"),
    "gaps": lambda r: r.get("gaps"),
    "style": lambda r: r.get("target_style"),
    "target_style": lambda r: r.get("target_style"),
    "bibtex": lambda r: r.get("bibtex"),
    "library": lambda r: r.get("library_cleaned"),
    "report": lambda r: r.get("report_markdown"),
    "summary": lambda r: r.get("summary"),
}


def build_result(run, verification, out_dir, elapsed, artifacts):
    case = run.case
    spec = run.plan.style if run.plan else S.get_style(case.style_id)
    stats = run.ms.stats() if run.ms else {}
    cited = [rec for rec in (run.plan.records if run.plan else [])]
    numbers = {rec.rid: run.plan.numbers.get(rec.rid) for rec in cited}
    entries = [t for _, _, t in run.plan.ref_render] if run.plan else []

    placement_findings = run.findings or []
    result = {
        "case_id": case.case_id,
        "skill": {"name": "citefix", "version": "1.0.0",
                  "description": "citation and reference management with an auditable "
                                 "numbering, deduplication and verification trail"},
        "status": run.status,
        "status_reasons": run.status_reasons,
        "summary": _summary(run, verification, entries, placement_findings),
        "input": {
            "path": case.input_path,
            "case_file": dict(case.raw) if isinstance(case.raw, dict) else {},
            "task_chars": len(case.task_text or ""),
            "manuscript": case.manuscript_path,
            "manuscript_format": stats.get("format"),
            "manuscript_stats": stats,
            "libraries": case.library_paths,
            "library_formats": run.formats,
            "records_read": len(run.library),
            "list_entries_parsed": len(run.list_records),
            "list_detected_style": run.list_style,
            "other_files": case.other_files,
            "notes": run.notes + case.notes,
            "warnings": case.warnings,
        },
        "deliverable": {
            "manuscript": _artifact_name(out_dir, "manuscript"),
            "reference_list": "references.txt",
            "reference_list_markdown": "references.md",
            "cleaned_library": "library_cleaned.bib",
            "editable": True,
            "format": stats.get("format"),
        },
        "manuscript_fixed": run.out_text,
        "reference_list": entries,
        "reference_list_text": "\n".join(entries),
        "target_style": dict(spec.to_dict(), **{
            "intext_example": S.intext([], spec) or ("[1]" if spec.kind == "numeric" else "(Author, 2019)"),
            "style_source": case.style_source,
            "style_candidates": case.style_candidates,
            "supported": sorted(S.STYLES.keys()),
        }),
        "citation_map": _citation_map(run),
        "numbering": {
            "order": "first_appearance" if spec.sort == "citation" else "alphabetical",
            "records": [{"rid": rec.rid, "number": run.plan.numbers.get(rec.rid),
                         "title": rec.title_display(), "year": rec.year_str(),
                         "doi": rec.doi_key(),
                         "key": rec.key or rec.uid,
                         "cited": any(rec.rid == rid for mk in run.plan.markers
                                      for rid in mk.resolved)}
                        for rec in cited],
            "marker_changes": run.plan.marker_changes,
            "record_changes": run.plan.record_changes,
            "unresolved": [{"raw": mk.raw, "block_id": mk.block_id,
                            "numbers": mk.numbers, "keys": mk.keys,
                            "names": mk.names, "years": mk.years}
                           for mk in run.plan.unresolved],
            "dropped": [{"rid": r.rid, "title": T.ellipsis(r.title_display(), 90)}
                        for r in run.plan.dropped],
            "problems": run.plan.problems,
        },
        "number_map": {rec.rid: {"number": run.plan.numbers.get(rec.rid),
                                 "title": rec.title_display(),
                                 "key": rec.key or rec.uid}
                       for rec in cited},
        "dedupe": {
            "summary": run.dedupe_stats,
            "clusters": [_cluster(run, c) for c in run.clusters],
            "near_misses": run.rejected_pairs[:120],
            "rules": {"auto_merge": 0.865, "review": 0.660,
                      "note": "component scores are reported per pair; guards reject "
                              "same-title/disjoint-author and same-author/distant-year pairs"},
        },
        "placement": {
            "findings": placement_findings,
            "summary": placement.summary(placement_findings),
        },
        "verification": verification,
        "changes": {
            "in_text": [c for c in run.plan.marker_changes],
            "reference_entries": run.plan.record_changes,
            "counts": {
                "in_text_changed": sum(1 for c in run.plan.marker_changes
                                       if c["before"] != c["after"]),
                "in_text_unchanged": sum(1 for c in run.plan.marker_changes
                                         if c["before"] == c["after"]),
                "entries_renumbered": sum(1 for c in run.plan.record_changes
                                          if c.get("action") == "renumbered"),
                "entries_added": sum(1 for c in run.plan.record_changes
                                     if c.get("action") == "added"),
                "entries_removed": sum(1 for c in run.plan.record_changes
                                       if c.get("action") == "removed"),
                "entries_kept": sum(1 for c in run.plan.record_changes
                                    if c.get("action") == "kept"),
            },
        },
        "diff": _read_if(out_dir, "diff.patch"),
        "bibtex": _read_if(out_dir, "library_cleaned.bib"),
        "library_cleaned": [r.rid for r in run.library],
        "sources": _sources(run),
        "runtime": {
            "seconds": round(elapsed, 2),
            "python": platform.python_version(),
            "skill_version": "1.0.0",
            "mode": "offline" if not run.options.get("online") else "online",
        },
        "artifacts": artifacts,
        "output_contract": {"fields": [], "satisfied": [], "missing": [], "empty": []},
    }
    result["uncertainty"] = _uncertainty(run, verification, placement_findings)
    result["gaps"] = _gaps(run)
    result["blocked"] = run.blocked
    result["report_markdown"] = _report(run, verification, entries, placement_findings, result)
    _route_contract(result, case.output_contract.get("fields") or [])
    return result


def _cluster(run, cl):
    return {
        "cluster_id": cl["id"],
        "canonical": cl.get("canonical_rid"),
        "canonical_title": cl.get("canonical_title"),
        "size": len(cl["members"]),
        "confidence": round(float(cl.get("score") or 0), 3),
        "merge_basis": _flatten_basis(cl["basis"]),
        "members": cl.get("members_detail", []),
        "conflicts": cl.get("conflicts", []),
    }


def _flatten_basis(basis):
    """Collect the reasons once each: a three-member cluster restates them per pair."""
    out = []
    for b in basis or []:
        for part in str(b).split(";"):
            part = part.strip()
            if part and part not in out:
                out.append(part)
    return out


def _citation_map(run):
    rows = []
    for i, mk in enumerate(run.ms.markers if run.ms else [], 1):
        recs = [r for r in (_by_rid(run, rid) for rid in (mk.resolved or [])) if r]
        rows.append({
            "marker_id": "M%04d" % i,
            "raw": mk.raw,
            "rewritten": mk.new_text if mk.new_text is not None else mk.raw,
            "kind": mk.kind,
            "block_id": mk.block_id,
            "sentence_id": mk.sentence_id,
            "section": mk.section,
            "source_start": mk.start,
            "source_end": mk.end,
            "numbers_before": mk.numbers,
            "numbers_after": [run.plan.numbers.get(r.rid) for r in recs],
            "records": [{"rid": r.rid, "title": T.ellipsis(r.title_display(), 120),
                         "year": r.year_str(), "doi": r.doi_key() or None} for r in recs],
            "evidence_sentence": T.ellipsis(run.ms.sentence_text(mk), 300),
            "status": "resolved" if mk.resolved else "unresolved",
        })
    return rows


def _sources(run):
    out = []
    for f in run.formats:
        out.append({"role": "library", "file": f["file"], "format": f["format"],
                    "records": f["records"]})
    if run.case.manuscript_path:
        out.append({"role": "manuscript", "file": os.path.basename(run.case.manuscript_path),
                    "format": (run.ms.fmt if run.ms else ""),
                    "records": len(run.list_records)})
    if run.case.task_path:
        out.append({"role": "task", "file": os.path.basename(run.case.task_path),
                    "format": "text", "records": 0})
    return out


def _summary(run, verification, entries, findings):
    style = run.plan.style if run.plan else None
    cited = set()
    for mk in (run.plan.markers if run.plan else []):
        cited.update(mk.resolved or [])
    return {
        "records": len(run.library),
        "cited_records": len(cited),
        "markers": len(run.ms.markers) if run.ms else 0,
        "markers_rewritten": sum(1 for mc in (run.plan.marker_changes if run.plan else [])
                                 if mc["before"] != mc["after"]),
        "markers_unresolved": len(run.plan.unresolved) if run.plan else 0,
        "entries_in_final_list": len(entries),
        "style": style.id if style else None,
        "duplicates_merged": (run.dedupe_stats.get("clusters") or 0),
        "placement_findings": len(findings),
        "verification_passed": bool(verification.get("passed")),
        "status": run.status,
    }


def _uncertainty(run, verification, findings):
    out = []
    if not run.case.library_paths:
        out.append({"kind": "no_library_file", "needs_human": False,
                    "detail": "the case shipped no bibliography file; records were parsed "
                              "from the manuscript's own reference list, so metadata is only "
                              "as good as that list"})
    if run.plan:
        for p in run.plan.problems[:20]:
            out.append({"kind": p.get("kind", "problem"), "needs_human": True,
                        "detail": json.dumps(p, ensure_ascii=False)[:300]})
        if run.plan.unresolved:
            out.append({"kind": "unresolved_markers", "needs_human": True,
                        "detail": "%d marker(s) point at nothing in the library and were left "
                                  "byte-identical: %s" % (
                                      len(run.plan.unresolved),
                                      ", ".join(mk.raw for mk in run.plan.unresolved[:8]))})
        if run.plan.dropped:
            out.append({"kind": "uncited_records", "needs_human": False,
                        "detail": "%d record(s) are in the library but cited nowhere; they are "
                                  "kept in library_cleaned.bib and excluded from the printed list"
                                  % len(run.plan.dropped)})
    for p in run.library_problems[:12]:
        out.append({"kind": "library_problem", "needs_human": False,
                    "detail": json.dumps(p, ensure_ascii=False)[:300]})
    weak = (verification.get("support") or {}).get("weak") or 0
    if weak:
        out.append({"kind": "weak_claim_support", "needs_human": True,
                    "detail": "%d citation(s) share no content words with the sentence that "
                              "cites them; see verification.support.weakest" % weak,
                    "evidence": (verification.get("support") or {}).get("weakest", [])[:5]})
    inv = (verification.get("doi") or {}).get("structural_invalid") or []
    if inv:
        out.append({"kind": "invalid_doi", "needs_human": True,
                    "detail": "%d DOI string(s) are not structurally valid" % len(inv),
                    "evidence": inv[:5]})
    if verification.get("doi", {}).get("online_checked") == []:
        out.append({"kind": "doi_not_resolved", "needs_human": False,
                    "detail": "DOIs were validated by syntax only; existence was not resolved "
                              "because this run had no network access (offline mode)"})
    style_src = run.case.style_source or ""
    if style_src.startswith("default") or style_src.startswith("task text"):
        out.append({"kind": "style_inferred", "needs_human": style_src.startswith("default"),
                    "detail": "target style was taken from %s" % style_src,
                    "evidence": run.case.style_candidates})
    high = [f for f in findings if f.get("severity") == "high"]
    if high:
        out.append({"kind": "placement_high_severity", "needs_human": True,
                    "detail": "%d sentence(s) make a quantitative or novelty claim with no "
                              "citation attached" % len(high)})
    if not verification.get("passed"):
        out.append({"kind": "verification_failed", "needs_human": True,
                    "detail": "; ".join(verification.get("failures") or [])[:400]})
    return out


def _gaps(run):
    out = list(run.case.gaps)
    if run.ms and run.ms.fmt == "pdf":
        out.append("manuscript arrived as PDF: the fixed manuscript is emitted as flattened "
                   "text, so the original page layout is not reproduced")
    if run.ms and not run.ms.ref_blocks:
        out.append("no reference list was found in the manuscript; only in-text markers were "
                   "rewritten, and references.txt carries the rendered list")
    if not run.case.task_text:
        out.append("no task.md/instruction text was found; the contract fields could not be "
                   "cross-checked against the wording of the task")
    return out


def _route_contract(result, fields):
    satisfied, missing, empty = [], [], []
    for f in fields:
        key = str(f).strip()
        route = _find_route(key)
        if route is None:
            result[key] = None
            missing.append(key)
            continue
        try:
            val = route(result)
        except Exception:
            val = None
        result[key] = val
        if val in (None, "", [], {}):
            empty.append(key)
        else:
            satisfied.append(key)
    result["output_contract"] = {"fields": list(fields), "satisfied": satisfied,
                                 "missing": missing, "empty": empty}


SUFFIXES = ("_report", "_table", "_list", "_json", "_text", "_data", "_result",
            "_entries", "_map", "_summary")


def _find_route(name):
    """Exact name first, then a conservative token match.

    A case may ask for ``duplicate_report`` where this skill calls the artifact
    ``dedupe``; the name is a request for an artifact, not a schema, so the
    routing is allowed to be forgiving -- but it still returns ``None`` when no
    real artifact matches, rather than prose that looks like one.
    """
    n = _canon(name)
    if n in ROUTES:
        return ROUTES[n]
    stripped = n
    for suf in SUFFIXES:
        if stripped.endswith(suf) and len(stripped) > len(suf):
            stripped = stripped[:-len(suf)]
            if stripped in ROUTES:
                return ROUTES[stripped]
    best = None
    for k in ROUTES:
        if len(k) < 5:
            continue
        if k == stripped or (len(stripped) >= 6 and (stripped.startswith(k) or k.startswith(stripped))):
            if best is None or len(k) > len(best):
                best = k
    return ROUTES[best] if best else None


def _canon(name):
    n = name.strip().lower()
    n = n.replace("-", "_").replace(" ", "_")
    return n


def _artifact_name(out_dir, stem):
    for name in sorted(os.listdir(out_dir)):
        if os.path.splitext(name)[0] == stem:
            return name
    return None


def _read_if(out_dir, name):
    p = os.path.join(out_dir, name)
    if os.path.exists(p):
        return T.read_text(p)[0]
    return None


# ------------------------------------------------------------------ report ----

def _report(run, verification, entries, findings, result):
    L = []
    spec = run.plan.style if run.plan else None
    L.append("# Citation and reference report")
    L.append("")
    L.append("Case: `%s` · status: **%s** · target style: **%s** (%s)"
             % (run.case.case_id, run.status, spec.id if spec else "?", spec.kind if spec else "?"))
    if run.status_reasons:
        L.append("")
        for r in run.status_reasons:
            L.append("- %s" % r)
    L.append("")
    L.append("## 1. What was read")
    L.append("")
    L.append("| item | value |")
    L.append("|-|-|")
    L.append("| manuscript | `%s` (%s, %s chars, %s blocks) |" % (
        os.path.basename(run.case.manuscript_path or ""),
        (run.ms.fmt if run.ms else "?"), len(run.ms_text),
        len(run.ms.blocks) if run.ms else 0))
    L.append("| libraries | %s |" % (", ".join(
        "%s (%s, %d records)" % (f["file"], f["format"], f["records"]) for f in run.formats) or "none"))
    L.append("| manuscript reference list | %d entries, detected %s |" % (
        len(run.list_records), run.list_style or "unknown"))
    L.append("| in-text markers | %d |" % (len(run.ms.markers) if run.ms else 0))
    L.append("| final records | %d (cited %d) |" % (
        len(run.library), result["summary"]["cited_records"]))
    L.append("")
    L.append("## 2. Numbering")
    L.append("")
    changes = result["changes"]["counts"]
    L.append("Rewritten markers: **%d** · unchanged: **%d** · entries renumbered: **%d** · "
             "added: **%d** · removed: **%d**"
             % (changes["in_text_changed"], changes["in_text_unchanged"],
                changes["entries_renumbered"], changes["entries_added"],
                changes["entries_removed"]))
    L.append("")
    if run.plan and run.plan.marker_changes:
        L.append("| marker | before | after | records |")
        L.append("|-|-|-|-|")
        for mc in run.plan.marker_changes[:40]:
            L.append("| %s#%s | `%s` | `%s` | %s |" % (
                mc.get("block_id", ""), mc.get("sentence_id", ""),
                _esc(mc["before"]), _esc(mc["after"]),
                ", ".join(mc.get("records") or []) or "-"))
        if len(run.plan.marker_changes) > 40:
            L.append("")
            L.append("_(%d more rows in changes.jsonl)_" % (len(run.plan.marker_changes) - 40))
    L.append("")
    L.append("## 3. Reference list (%s)" % (spec.id if spec else "?"))
    L.append("")
    L.append("```")
    for e in entries:
        L.append(e)
    L.append("```")
    L.append("")
    L.append("## 4. Duplicates")
    L.append("")
    s = run.dedupe_stats or {}
    L.append("%d records → %d candidate pairs → %d merged pairs → %d clusters; "
             "%d near misses left separate."
             % (s.get("records", 0), s.get("candidate_pairs", 0), s.get("merged_pairs", 0),
                s.get("clusters", 0), s.get("rejected_pairs", 0)))
    for cl in run.clusters:
        L.append("")
        L.append("- **%s** kept `%s` (%s) — basis: %s" % (
            cl["id"], cl.get("canonical_rid"), T.ellipsis(cl.get("canonical_title", ""), 80),
            "; ".join(_flatten_basis(cl["basis"]))))
        for m in cl.get("members_detail", []):
            if m["rid"] != cl.get("canonical_rid"):
                L.append("  - merged away: `%s` %s (DOI %s)" % (
                    m["rid"], T.ellipsis(m["title"], 70), m.get("doi") or "none"))
    if run.rejected_pairs:
        L.append("")
        L.append("Closest pairs **not** merged (with reason):")
        L.append("")
        for r in run.rejected_pairs[:8]:
            L.append("- %.3f %s — %s vs %s" % (
                r["score"], r["reason"], T.ellipsis(r["a"]["title"], 50),
                T.ellipsis(r["b"]["title"], 50)))
    L.append("")
    L.append("## 5. Placement findings")
    L.append("")
    if findings:
        L.append("| severity | kind | evidence | suggestion |")
        L.append("|-|-|-|-|")
        for f in findings[:30]:
            L.append("| %s | %s | %s | %s |" % (
                f.get("severity", ""), f["kind"], _esc(f.get("evidence") or f.get("marker") or ""),
                _esc(f.get("suggestion", ""))))
        if len(findings) > 30:
            L.append("")
            L.append("_(%d more in result.json → placement.findings)_" % (len(findings) - 30))
    else:
        L.append("No placement problems found: every checkable claim sentence carries a "
                 "citation and no marker is stranded at the end of a multi-claim paragraph.")
    L.append("")
    L.append("## 6. Verification")
    L.append("")
    checks = verification.get("checks") or {}
    L.append("| check | result |")
    L.append("|-|-|")
    for k, v in checks.items():
        L.append("| %s | %s |" % (k, "pass" if v else "**fail**"))
    L.append("")
    if verification.get("failures"):
        for f in verification["failures"]:
            L.append("- **%s**" % f)
    else:
        L.append("All checks passed on the files as written to disk.")
    L.append("")
    L.append("## 7. What needs a human")
    L.append("")
    human = [u for u in result["uncertainty"] if u.get("needs_human")]
    if human:
        for u in human:
            L.append("- **%s** — %s" % (u["kind"], u.get("detail", "")[:400]))
    else:
        L.append("Nothing: every citation resolved, every entry parses back, numbering is a "
                 "fixed point.")
    other = [u for u in result["uncertainty"] if not u.get("needs_human")]
    if other:
        L.append("")
        L.append("Notes (no action implied):")
        for u in other:
            L.append("- %s — %s" % (u["kind"], u.get("detail", "")[:300]))
    L.append("")
    L.append("## 8. Artifacts")
    L.append("")
    for a in result["artifacts"]:
        L.append("- `%s` (%s bytes)" % (a["name"], a["bytes"]))
    return "\n".join(L) + "\n"


def _esc(s):
    s = "" if s is None else str(s)
    return s.replace("|", "\\|").replace("\n", " ")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def file_entry(path):
    return {"name": os.path.basename(path), "bytes": os.path.getsize(path),
            "sha256": sha256_file(path)}


def _by_rid(run, rid):
    for rec in run.library:
        if rec.rid == rid:
            return rec
    return None

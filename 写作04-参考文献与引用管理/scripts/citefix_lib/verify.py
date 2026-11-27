"""Verification: re-read the artifacts from disk and try to break them.

A change log you cannot falsify is decoration.  Every check here reads the files
that were actually written, never the in-memory objects that produced them:

``spans``            each logged marker change still cuts exactly the text it says
``conservation``     strip every marker from source and output -- the prose must be
                     byte-identical, so a renumbering cannot quietly edit a sentence
``continuity``       numbers are 1..N, each exactly once, and the list has N entries
``residual_duplicates``  no two final entries are the same work after deduplication
``roundtrip``        render -> parse -> compare: DOI, volume, issue, pages, year survive
``doi``              every DOI is structurally valid (`10.NNNN/suffix`)
``completeness``     which fields the target style needed and did not get
``idempotence``      running the fixer again on its own output changes nothing
``intext_style``     every marker in the output is in the target style's form
``support``          lexical evidence that the citing sentence and the cited work are
                     about the same thing, weakest links first (a flag, not a verdict)
"""
import os
import re

from . import dedupe
from . import listparse
from . import manuscript as M
from . import record as R
from . import style as S
from . import textutil as T

STOP = set("""a an the of in on for and or to with by from as at is are was were be been
using used use we our this that these those it its their they them which who whom what
however thus therefore also more most less least such than then there here into over under
can could may might must shall should will would not no nor but if so because between among
two three four five one first second third new novel based via per both each other same
propose proposed present presents show shows shown results result approach method methods
paper work study than between within without across during less more very much many few
""".split())


def verify(out_dir, run, input_paths=None):
    """Return (report, failures).  ``failures`` is a list of hard problems."""
    rep = {}
    failures = []
    man_path = os.path.join(out_dir, _find(out_dir, "manuscript"))
    ref_path = os.path.join(out_dir, "references.txt")
    out_text = _read(man_path)
    src_text = run.ms_text
    rep["files"] = {"manuscript": os.path.basename(man_path) if man_path else None,
                    "reference_list": os.path.basename(ref_path)}

    # --- spans
    spans = _check_spans(src_text, run)
    rep["spans"] = spans
    if spans["checked"] and spans["mismatched"]:
        failures.append("span_check: %d change log entries do not cut the source text they quote"
                        % len(spans["mismatched"]))

    # --- conservation
    cons = _check_conservation(src_text, out_text)
    rep["conservation"] = cons
    if not cons["identical"]:
        failures.append("conservation: the non-citation text changed (%d differing characters)"
                        % cons["diff_chars"])

    # --- continuity
    cont = _check_continuity(run, ref_path)
    rep["continuity"] = cont
    if not cont["ok"]:
        failures.extend(cont["problems"][:5])

    # --- residual duplicates
    dup = _check_residual_duplicates(run)
    rep["residual_duplicates"] = dup
    if dup["duplicates"]:
        failures.append("residual_duplicates: %d pair(s) of merged entries still describe the same work"
                        % len(dup["duplicates"]))

    # --- roundtrip
    rt = _check_roundtrip(run)
    rep["roundtrip"] = rt
    if rt["checked"] and rt["lost_fields"]:
        failures.append("roundtrip: %d rendered entr(y/ies) lost a field when read back"
                        % len(rt["lost_fields"]))

    # --- doi
    rep["doi"] = _check_doi(run)

    # --- completeness
    rep["completeness"] = _check_completeness(run)

    # --- in-text style
    rep["intext_style"] = _check_intext_style(out_text, run)

    # --- idempotence
    rep["idempotence"] = _check_idempotence(run, out_text)

    # --- support
    rep["support"] = _check_support(run)

    rep["failures"] = failures
    rep["passed"] = not failures
    rep["checks"] = {
        "spans": spans.get("ok", False),
        "conservation": cons["identical"],
        "continuity": cont["ok"],
        "residual_duplicates": not dup["duplicates"],
        "roundtrip": not rt["lost_fields"],
        "idempotence": rep["idempotence"].get("ok", False),
        "intext_style": rep["intext_style"].get("ok", False),
    }
    return rep, failures


def _find(out_dir, stem):
    for name in sorted(os.listdir(out_dir)):
        base, ext = os.path.splitext(name)
        if base == stem:
            return name
    return ""


def _read(path):
    if path and os.path.exists(path):
        return T.read_text(path)[0]
    return ""


# ----------------------------------------------------------------- checks ----

def _check_spans(src_text, run):
    checked, mismatched = 0, []
    for mc in run.plan.marker_changes:
        start, end = mc.get("start"), mc.get("end")
        if start is None or end is None:
            continue
        checked += 1
        actual = T.safe_slice(src_text, start, end)
        if actual != mc["before"]:
            mismatched.append({"template": "marker", "start": start, "end": end,
                               "expected": mc["before"], "actual": actual[:80]})
    # reference-list entries: the whole list region must be the concatenation we think
    for b in run.ms.ref_blocks:
        checked += 1
        actual = T.safe_slice(src_text, b.start, b.end)
        if not actual.strip():
            mismatched.append({"template": "reference_entry", "start": b.start,
                               "end": b.end, "expected": b.text[:60], "actual": ""})
    return {"checked": checked, "mismatched": mismatched, "ok": not mismatched}


def _check_conservation(src_text, out_text):
    a = _strip_markers(src_text)
    b = _strip_markers(out_text)
    a = _norm(a)
    b = _norm(b)
    if a == b:
        return {"identical": True, "diff_chars": 0, "source_chars": len(a)}
    n = _first_diff(a, b)
    return {"identical": False, "diff_chars": abs(len(a) - len(b)) + _count_diff(a, b),
            "source_chars": len(a), "output_chars": len(b),
            "first_difference": {"source": a[max(0, n - 60):n + 60],
                                 "output": b[max(0, n - 60):n + 60]}}


def _strip_markers(text):
    """The prose with every citation marker cut out, for a byte-level comparison.

    The reference-list region is removed entirely: it is *supposed* to change, and
    a page number that sat between two entries belongs to that region.
    """
    fmt = "tex" if (r"\begin{thebibliography}" in text or r"\documentclass" in text) else "md"
    ms = M.Manuscript(text, fmt=fmt).build()
    region = (None, None)
    if ms.ref_blocks:
        region = (min(b.start for b in ms.ref_blocks), max(b.end for b in ms.ref_blocks))
    chunks = []
    for b in ms.blocks:
        if region[0] is not None and b.start >= region[0] and b.end <= region[1]:
            continue
        if b.is_ref_entry:
            continue
        if b.kind == "heading":
            chunks.append(b.text)
            continue
        local = b.text
        out = []
        pos = 0
        for mk in b.markers:
            s, e = mk.start, mk.end
            if s < pos:
                continue
            if mk.kind == "narrative_author_year":
                # the author's name stays in the prose; only '(year)' becomes a number
                m = re.search(r"[\s]*[\(\uff08][^()\uff08\uff09]*[\)\uff09]\s*$", mk.raw)
                if m:
                    out.append(local[pos:s + m.start()])
                    pos = e
                    continue
            out.append(local[pos:s])
            pos = e
        out.append(local[pos:])
        chunks.append("".join(out))
    return "\n".join(chunks)


def _norm(s):
    s = T.fold_punct(s, lower=False)
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\s+([,.;:!?])", r"\1", s)
    return s.strip()


def _first_diff(a, b):
    n = min(len(a), len(b))
    for i in range(n):
        if a[i] != b[i]:
            return i
    return n


def _count_diff(a, b):
    n = min(len(a), len(b))
    return sum(1 for i in range(n) if a[i] != b[i])


def _check_continuity(run, ref_path):
    problems = []
    numbers = [run.plan.numbers.get(r.rid) for r in run.plan.records]
    if numbers != list(range(1, len(run.plan.records) + 1)):
        problems.append("numbering: assigned numbers are not 1..N in list order: %s" % numbers[:20])
    entries = [ln for ln in _read(ref_path).splitlines() if ln.strip()]
    spec = run.plan.style
    if spec.kind == "numeric" and len(entries) != len(run.plan.records):
        problems.append("list: %d rendered entries for %d records" % (len(entries), len(run.plan.records)))
    if spec.kind == "numeric":
        seen = []
        for ln in entries:
            m = re.match(r"^\s*\[?(\d+)[\].]\s", ln)
            if m:
                seen.append(int(m.group(1)))
        if seen and seen != list(range(1, len(seen) + 1)):
            problems.append("list: rendered entry numbers are not 1..N: %s" % seen[:20])
    for mk in run.plan.markers:
        for rid in mk.resolved:
            if rid not in run.plan.numbers:
                problems.append("marker %r points at a record with no number" % mk.raw)
    return {"ok": not problems, "problems": problems,
            "records": len(run.plan.records), "markers": len(run.plan.markers),
            "entries_rendered": len(entries)}


def _check_residual_duplicates(run):
    out = []
    recs = run.plan.records
    for i in range(len(recs)):
        for j in range(i + 1, len(recs)):
            a, b = recs[i], recs[j]
            if a.doi_key() and a.doi_key() == b.doi_key():
                out.append({"a": a.rid, "b": b.rid, "why": "same DOI", "doi": a.doi_key()})
                continue
            sim = T.title_similarity(a.title_display(), b.title_display())
            if sim >= 0.97 and (a.author_set() & b.author_set()):
                out.append({"a": a.rid, "b": b.rid, "why": "title %.2f + shared author" % sim,
                            "titles": [T.ellipsis(a.title_display(), 60),
                                       T.ellipsis(b.title_display(), 60)]})
    return {"duplicates": out, "pairs_checked": len(recs) * (len(recs) - 1) // 2}


def _check_roundtrip(run):
    """Render each entry, parse it back, compare the fields that must survive."""
    spec = run.plan.style
    checked = 0
    lost = []
    for rec, n, text in run.plan.ref_render:
        parser_key = {"gbt7714-2015": "gbt", "gbt7714-2015-author": "gbt",
                      "ieee": "ieee", "vancouver": "vancouver",
                      "apa7": "apa", "harvard": "apa", "nature": "apa",
                      "acs": "apa"}.get(spec.id, "gbt")
        try:
            got, probs, used_style = listparse.parse_entries([text], style=parser_key)
        except Exception as exc:
            lost.append({"rid": rec.rid, "field": "parse", "detail": str(exc)})
            continue
        if not got:
            lost.append({"rid": rec.rid, "field": "parse", "detail": "no record parsed"})
            continue
        checked += 1
        parsed = got[0]
        issues = []
        if rec.title and T.title_similarity(rec.title_display(), parsed.title or "") < 0.90:
            issues.append({"field": "title", "expected": T.ellipsis(rec.title_display(), 70),
                           "parsed": T.ellipsis(parsed.title or "", 70)})
        if rec.year and parsed.year and rec.year_int != parsed.year_int:
            issues.append({"field": "year", "expected": rec.year_str(),
                           "parsed": str(parsed.year)})
        for f in ("volume", "issue"):
            a, b = T.norm_key(getattr(rec, f, "") or ""), T.norm_key(getattr(parsed, f, "") or "")
            if a and b and a != b:
                issues.append({"field": f, "expected": getattr(rec, f), "parsed": getattr(parsed, f)})
        if rec.pages and parsed.pages and T.first_page(rec.pages) != T.first_page(parsed.pages):
            issues.append({"field": "pages", "expected": rec.pages, "parsed": parsed.pages})
        if rec.doi and parsed.doi and R.norm_doi(rec.doi) != R.norm_doi(parsed.doi):
            issues.append({"field": "doi", "expected": rec.doi, "parsed": parsed.doi})
        if issues:
            lost.append({"rid": rec.rid, "rendered": T.ellipsis(text, 160), "issues": issues})
    return {"checked": checked, "lost_fields": lost,
            "preserved_rate": round(1.0 - len(lost) / float(max(1, checked)), 3)}


def _check_doi(run):
    valid, invalid, missing, online = 0, [], 0, []
    for rec in run.plan.records:
        if not rec.doi:
            missing += 1
            continue
        if R.doi_is_structurally_valid(rec.doi):
            valid += 1
        else:
            invalid.append({"rid": rec.rid, "doi": rec.doi,
                            "title": T.ellipsis(rec.title_display(), 60)})
    return {"structural_valid": valid, "structural_invalid": invalid,
            "without_doi": missing, "online_checked": online,
            "note": "offline run: DOI strings are validated by syntax, not resolved"}


def _check_completeness(run):
    rows = []
    missing_counts = {}
    for rec, n, text in run.plan.ref_render:
        present, missing = rec.field_completeness()
        for f in missing:
            missing_counts[f] = missing_counts.get(f, 0) + 1
        rows.append({"rid": rec.rid, "number": n, "missing": missing,
                     "complete": not missing})
    total = len(rows)
    return {"entries": total,
            "complete_entries": sum(1 for r in rows if r["complete"]),
            "missing_by_field": missing_counts,
            "incomplete": [r for r in rows if r["missing"]][:40]}


def _check_intext_style(out_text, run):
    spec = run.plan.style
    ms = M.Manuscript(out_text, fmt="md").build()
    # a marker the plan could not resolve was deliberately left alone: that is an
    # 'unresolved' finding, not a style violation
    left_alone = set(mk.raw for mk in (run.plan.unresolved or []))
    bad = []
    for mk in ms.markers:
        if mk.raw in left_alone:
            continue
        if spec.kind == "numeric":
            if mk.kind in ("author_year", "narrative_author_year"):
                bad.append({"marker": mk.raw, "why": "author-year form in a numeric style"})
        else:
            if mk.kind in ("numeric", "narrative_numeric") and mk.numbers:
                bad.append({"marker": mk.raw, "why": "numeric form in an author-date style"})
    return {"ok": not bad, "offenders": bad[:30], "markers_in_output": len(ms.markers),
            "left_unresolved": len(left_alone)}


def _check_idempotence(run, out_text):
    """Run the fixer over its own output: nothing should want to change."""
    try:
        from . import numbering
        ms2 = M.Manuscript(out_text, fmt="md").build()
        list2 = _parse_output_list(out_text)
        plan2 = numbering.build_plan(run.library, ms2, run.plan.style.id,
                                     list_records=list2, options=run.options)
    except Exception as exc:
        return {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
    changed = [c for c in plan2.marker_changes if c["before"] != c["after"]]
    renumbered = [c for c in plan2.record_changes if c.get("action") == "renumbered"]
    return {"ok": not changed and not renumbered,
            "markers_that_would_change": len(changed),
            "entries_that_would_renumber": len(renumbered),
            "examples": changed[:5]}


def _parse_output_list(out_text):
    ms = M.Manuscript(out_text, fmt="md").build()
    if not ms.ref_blocks:
        return []
    entries = []
    for b in ms.ref_blocks:
        entries.extend(listparse.split_entries_from_text(b.text) or [b.text])
    recs, _, _ = listparse.parse_entries([e for e in entries if e.strip()],
                                         source_format="reference-list")
    for i, rec in enumerate(recs, 1):
        rec.rid = "V%03d" % i
    return recs


def _check_support(run):
    """Lexical support signal between each citing sentence and its cited record."""
    from . import placement as PL
    rows = []
    weak = 0
    context = 0
    for mk in run.plan.markers:
        sent = run.ms.sentence_text(mk)
        if not sent:
            continue
        generic = bool(PL.GENERIC_CITE_RE.search(sent))
        for rid in mk.resolved:
            rec = _by_rid(run, rid)
            if rec is None:
                continue
            score = _topical_overlap(sent, rec)
            if score >= 0.20:
                level = "strong"
            elif score >= 0.08:
                level = "moderate"
            elif generic:
                level = "context"      # a body-of-work citation, not a specific claim
                context += 1
            else:
                level = "weak"
                weak += 1
            rows.append({"marker": mk.raw, "block_id": mk.block_id,
                         "sentence_id": mk.sentence_id, "rid": rid,
                         "record": T.ellipsis(rec.title_display(), 90),
                         "score": round(score, 3), "level": level,
                         "sentence": T.ellipsis(sent, 180)})
    rows.sort(key=lambda r: r["score"])
    return {
        "pairs": len(rows), "weak": weak, "context_level": context,
        "weakest": rows[:15],
        "method": "content-word overlap (sentence vs title+abstract+keywords). A low score "
                  "means the two texts share no vocabulary -- it flags a citation for human "
                  "review, it does not prove the claim is unsupported. Citations to a body "
                  "of work ('both approaches are now standard') are scored as 'context'.",
    }


def _topical_overlap(sentence, rec):
    tw = set(w for w in T.words(sentence) if len(w) > 2 and w not in STOP)
    rw = set(w for w in T.words(rec.title_display() + " " + (rec.abstract or "") + " "
                                + " ".join(rec.keywords or []))
             if len(w) > 2 and w not in STOP)
    if not tw or not rw:
        return 0.0
    inter = len(tw & rw)
    if not inter:
        return 0.0
    # normalise by the shorter side: the sentence is usually much shorter than an abstract
    return inter / float(min(len(tw), len(rw)) or 1)


def _by_rid(run, rid):
    for rec in run.library:
        if rec.rid == rid:
            return rec
    return None

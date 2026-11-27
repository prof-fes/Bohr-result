"""Renumbering: keep in-text markers and the reference list in step.

The rule this module enforces: **the reference list is a function of the text**.
Once every marker resolves to a record, the list order is derived (first
appearance, or alphabetical for author-date), the numbers are assigned from that
order, and every marker -- including ``文献[3]`` cross references, captions,
footnotes and appendix citations -- is rewritten from the same mapping.  There is
no second source of truth to drift from.

What it does not do: it never invents a citation.  A marker whose number has no
entry behind it is left byte-identical and reported as ``unresolved``; an entry
nothing cites is reported and kept in the cleaned library.
"""
import re

from . import record as R
from . import style as S
from . import textutil as T


class Plan(object):
    def __init__(self):
        self.records = []            # final records, in final order
        self.index_of = {}           # rid -> 0-based final index
        self.numbers = {}            # rid -> 1-based number
        self.markers = []            # resolved markers (Marker objects, mutated)
        self.unresolved = []         # markers that could not be resolved
        self.marker_changes = []     # before/after per marker occurrence
        self.record_changes = []     # before/after per record
        self.old_number_of = {}      # rid -> old number (from the manuscript list)
        self.dropped = []            # records nothing cited
        self.duplicates_collapsed = []
        self.repl_markers = []       # (start, end, new_text)
        self.repl_refs = []          # (start, end, new_text)
        self.ref_render = []         # [(record, n, text)]
        self.style = None
        self.problems = []
        self.added_entries = []

    def to_dict(self):
        return {
            "style": self.style.to_dict() if self.style else None,
            "records": len(self.records),
            "markers": len(self.markers),
            "unresolved_markers": len(self.unresolved),
            "remembered": {r.rid: self.numbers.get(r.rid) for r in self.records},
            "marker_changes": self.marker_changes,
            "record_changes": self.record_changes,
            "dropped": [{"rid": r.rid, "title": T.ellipsis(r.title_display(), 90),
                         "was_number": self.old_number_of.get(r.rid)} for r in self.dropped],
            "added": self.added_entries,
            "problems": self.problems,
        }


def build_plan(lib, ms, style_id, list_records=None, options=None):
    """Resolve markers, order records, assign numbers, and compute replacements.

    ``lib`` is the bibliography store (list of Record, already deduplicated).
    ``list_records`` are the records parsed out of the manuscript's own typed
    list, in manuscript order -- they define the *old* numbering.
    """
    opts = options or {}
    plan = Plan()
    spec = S.get_style(style_id)
    plan.style = spec
    list_records = list_records or []

    # ---------------------------------------------------------------- index --
    by_key = {}
    for rec in lib:
        for k in _key_candidates(rec):
            by_key.setdefault(k, rec)
    by_ay = {}
    for rec in lib:
        sig = _author_year_sig(rec)
        if sig:
            by_ay.setdefault(sig, []).append(rec)
    old_map = {}
    for i, rec in enumerate(list_records, 1):
        old_map[i] = rec

    # ------------------------------------------------------------- resolve --
    for mk in ms.markers:
        rids = []
        if mk.kind in ("numeric", "narrative_numeric", "superscript", "tex_super", "unicode_super"):
            for num in mk.numbers:
                rec = old_map.get(num)
                if rec is None:
                    plan.problems.append({"kind": "number_out_of_range", "marker": mk.raw,
                                          "number": num, "block_id": mk.block_id,
                                          "detail": "number %d has no entry in the existing list" % num})
                    continue
                rids.append(rec)
        elif mk.kind in ("cite_command", "pandoc"):
            for key in mk.keys:
                rec = by_key.get(T.norm_key(key))
                if rec is None:
                    rec = _fuzzy_key(by_key, key)
                if rec is None:
                    plan.problems.append({"kind": "unknown_key", "marker": mk.raw, "key": key,
                                          "block_id": mk.block_id})
                    continue
                rids.append(rec)
        else:  # author-year
            for name, year in zip(mk.names or [], mk.years or []):
                cands = _match_author_year(by_ay, lib, name, year)
                if not cands:
                    plan.problems.append({"kind": "unknown_author_year", "marker": mk.raw,
                                          "name": name, "year": year, "block_id": mk.block_id})
                    continue
                rids.append(cands[0])
                if len(cands) > 1:
                    mk.meta.setdefault("ambiguous", []).append([c.rid for c in cands])
        # de-duplicate while keeping order
        uniq = []
        for r in rids:
            if r not in uniq:
                uniq.append(r)
        mk.resolved = [r.rid for r in uniq]
        if not uniq:
            plan.unresolved.append(mk)
            continue
        plan.markers.append(mk)

    # ------------------------------------------------------------- ordering --
    ordered = []
    seen = set()
    if spec.sort == "alphabetical":
        cited = []
        for mk in plan.markers:
            for rid in mk.resolved:
                if rid not in seen:
                    seen.add(rid)
                    cited.append(_by_rid(lib, rid))
        ordered = S.sort_records([r for r in cited if r is not None], spec)
    else:
        for mk in plan.markers:
            for rid in mk.resolved:
                if rid not in seen:
                    seen.add(rid)
                    rec = _by_rid(lib, rid)
                    if rec is not None:
                        ordered.append(rec)
                        seen.add(rid)
    rest = [r for r in lib if r.rid not in {x.rid for x in ordered}]
    # What belongs in the printed list:
    #   * everything, when the manuscript gave us no resolvable marker (the
    #     library is the deliverable), or when --keep-uncited was asked for;
    #   * otherwise the cited works plus whatever the author already had in the
    #     manuscript's own list (removing those would delete the author's work);
    #   * records that only exist in an external library and nothing cites are
    #     reported, kept in library_cleaned.bib, and left out of the printed list.
    if opts.get("keep_uncited") or not plan.markers:
        keep = rest
        plan.dropped = []
    else:
        keep = [r for r in rest if r.extra.get("in_manuscript_list")]
        plan.dropped = [r for r in rest if not r.extra.get("in_manuscript_list")]
    if spec.sort == "alphabetical":
        ordered = S.sort_records(ordered + keep, spec)
    else:
        ordered = ordered + keep
    plan.records = ordered
    for i, rec in enumerate(ordered, 1):
        plan.index_of[rec.rid] = i - 1
        plan.numbers[rec.rid] = i
    for i, rec in enumerate(list_records, 1):
        if getattr(rec, "rid", None) in plan.numbers:
            plan.old_number_of[rec.rid] = i

    # ------------------------------------------------- rewrite the markers --
    for mk in plan.markers:
        recs = [r for r in (_by_rid(lib, rid) for rid in mk.resolved) if r is not None]
        new = _render_marker(mk, recs, spec, plan)
        if new is None or new == mk.raw:
            continue
        mk.new_text = new
        plan.repl_markers.append((mk.abs_start, mk.abs_end, new))
        plan.marker_changes.append({
            "block_id": mk.block_id, "sentence_id": mk.sentence_id,
            "section": mk.section, "kind": mk.kind,
            "before": mk.raw, "after": new,
            "old_numbers": mk.numbers or None, "new_numbers": [plan.numbers[r.rid] for r in recs],
            "records": [r.rid for r in recs],
            "start": mk.abs_start, "end": mk.abs_end,
        })
    for mk in plan.unresolved:
        plan.marker_changes.append({
            "block_id": mk.block_id, "sentence_id": mk.sentence_id, "section": mk.section,
            "kind": mk.kind, "before": mk.raw, "after": mk.raw, "status": "unresolved",
            "start": mk.abs_start, "end": mk.abs_end,
        })

    # ------------------------------------------------------ reference list --
    plan.ref_render, plan.repl_refs = _rebuild_reference_list(ms, plan, spec, opts)

    # ------------------------------------------------------- record changes --
    new_number_of = {r.rid: plan.numbers[r.rid] for r in plan.records}
    for i, rec in enumerate(list_records, 1):
        rid = getattr(rec, "rid", None)
        if rid in new_number_of:
            action = "kept" if new_number_of[rid] == i else "renumbered"
            plan.record_changes.append({
                "rid": rid, "entry": T.ellipsis(rec.title_display(), 100),
                "old_number": i, "new_number": new_number_of[rid], "action": action,
            })
        else:
            plan.record_changes.append({
                "rid": rid, "entry": T.ellipsis(rec.title_display(), 100),
                "old_number": i, "new_number": None, "action": "removed",
                "reason": getattr(rec, "drop_reason", "") or "merged into another entry",
            })
    for rec in plan.records:
        if rec.rid not in {rc["rid"] for rc in plan.record_changes}:
            plan.record_changes.append({
                "rid": rec.rid, "entry": T.ellipsis(rec.title_display(), 100),
                "old_number": None, "new_number": plan.numbers[rec.rid], "action": "added",
            })
    return plan


def _render_marker(mk, recs, spec, plan):
    """The rewritten marker, in whatever form the target style asks for.

    The *carrier* is preserved: a full-width bracket stays full-width, a
    superscript stays superscript, ``文献[3]`` keeps its prefix, and a LaTeX
    ``\\cite`` keeps its command and keys.  What changes is the numbering --
    and, when the target style is author-date, the numbers become names.
    """
    if not recs:
        return None
    numbers = [plan.numbers[r.rid] for r in recs]
    if spec.kind == "numeric":
        return _numeric_carrier(mk, S.compress_numbers(numbers))
    body = "; ".join(S._author_year(r) for r in recs)
    if mk.kind == "narrative_author_year" and len(recs) == 1:
        first = recs[0]
        a = first.first_author()
        who = (a.literal or a.family) if a else T.ellipsis(first.title_display(), 20)
        if len(first.authors) > 1:
            who += u"\u7b49" if T.has_cjk(who) else " et al."
        return "%s (%s)" % (who, first.year_str() or "n.d.")
    return "(%s)" % body


def _numeric_carrier(mk, body):
    """Put the new numbers back inside the bracket/carrier the author used."""
    raw = mk.raw
    if mk.kind == "numeric":
        if raw.startswith("\uff3b") or raw.startswith("\u3010"):
            return "\uff3b%s\uff3d" % body
        return "[%s]" % body
    if mk.kind == "narrative_numeric":
        prefix = re.match(r"^(\s*(?:\u6587\u732e|\u89c1\u6587\u732e|\u53c2\u89c1)\s*)", raw)
        pre = prefix.group(1) if prefix else ""
        br = "\uff3b%s\uff3d" if raw.rstrip().endswith("\uff3d") else "[%s]"
        return pre + (br % body)
    if mk.kind == "superscript":
        return "<sup>%s</sup>" % body
    if mk.kind == "tex_super":
        return "^{%s}" % body
    if mk.kind == "unicode_super":
        table = {"0": "\u2070", "1": "\u00b9", "2": "\u00b2", "3": "\u00b3", "4": "\u2074",
                 "5": "\u2075", "6": "\u2076", "7": "\u2077", "8": "\u2078", "9": "\u2079"}
        return "".join(table.get(ch, ch) for ch in body.replace("-", "\u2013"))
    if mk.kind == "cite_command":
        cmd = raw.split("{")[0]
        return "%s{%s}" % (cmd, ",".join(mk.keys))
    if mk.kind == "pandoc":
        return "[%s]" % "; ".join("@" + k for k in mk.keys)
    if mk.kind == "narrative_author_year":
        name = re.sub(r"\s*[\(\uff08]\s*(?:19|20)\d{2}[a-z]?\s*[\)\uff09]\s*$", "", raw).strip()
        return ("%s " % name if name else "") + "[%s]" % body
    return "[%s]" % body


def _rebuild_reference_list(ms, plan, spec, opts):
    """Render the new list and compute the splice that installs it."""
    rendered = []
    for i, rec in enumerate(plan.records, 1):
        text, used, missing = S.render(rec, i if spec.kind == "numeric" else 0, spec.id,
                                       emphasis=opts.get("emphasis"))
        rec.last_render = {"text": text, "fields_used": used, "missing_fields": missing}
        rendered.append((rec, i, text))
    if not ms.ref_blocks:
        return rendered, []
    blocks = ms.ref_blocks
    # keep the original layout: blank-line separated entries stay separated
    sep = "\n"
    if len(blocks) > 1:
        gap = ms.text[blocks[0].end:blocks[1].start]
        sep = "\n\n" if gap.count("\n") >= 2 else "\n"
    if opts.get("keep_uncited") and plan.dropped:
        pass
    body = sep.join(t for _, _, t in rendered)
    return rendered, [(blocks[0].start, blocks[-1].end, body)]


def _key_candidates(rec):
    out = []
    for v in (rec.key, rec.uid, rec.doi_key()):
        k = T.norm_key(v or "")
        if k:
            out.append(k)
    return out


def _fuzzy_key(by_key, key):
    nk = T.norm_key(key)
    if not nk:
        return None
    for k, rec in by_key.items():
        if k == nk or (len(nk) > 6 and (k.startswith(nk) or nk.startswith(k))):
            return rec
    return None


def _author_year_sig(rec):
    a = rec.first_author()
    if not a:
        return None
    fam = T.norm_key(a.surname())
    y = rec.year_str()
    if not fam or not y:
        return None
    return "%s|%s" % (fam, y)


def _match_author_year(by_ay, lib, name, year):
    """Match '(Smith et al., 2019)' to a record by first-author surname + year."""
    y = (year or "").strip()
    nm = re.sub(r"^(?:see|e\.g\.|cf\.|\u89c1)\s*", "", (name or "").strip(), flags=re.I)
    nm = re.sub(r"\s+et\s+al\.?$", "", nm, flags=re.I)
    nm = re.sub(r"[\s,]*(\u7b49|\u4eba)$", "", nm)
    parts = re.split(r"\s*(?:&|\band\b|\u548c)\s*", nm)
    surnames = [T.norm_key(p) for p in parts if p.strip()]
    if not surnames:
        return []
    out = []
    for rec in lib:
        ys = rec.year_str()
        if ys != y:
            continue
        fams = [T.norm_key(a.surname()) for a in rec.authors]
        if not fams:
            continue
        if len(surnames) == 1 and fams[0] == surnames[0]:
            out.append(rec)
        elif len(surnames) >= 2 and len(fams) >= 2 and fams[0] == surnames[0] and fams[1] == surnames[1]:
            out.append(rec)
    if not out:
        # different spelling of the same name (initials, hyphenation, CJK/Latin)
        for rec in lib:
            if rec.year_str() != y:
                continue
            fams = [T.norm_key(a.surname()) for a in rec.authors]
            if fams and surnames and (fams[0].startswith(surnames[0]) or surnames[0].startswith(fams[0])):
                out.append(rec)
    return out


def _by_rid(lib, rid):
    for rec in lib:
        if rec.rid == rid:
            return rec
    return None

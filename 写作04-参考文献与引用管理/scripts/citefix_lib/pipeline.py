"""The run: from case files to an editable manuscript and a synchronised list.

Order of operations, and why it is that order:

1. **read** the case, the manuscript and every library format;
2. **dedupe** before numbering, because a merge changes how many numbers exist;
3. **resolve** every in-text marker against the merged records;
4. **order** records (first appearance, or alphabetical for author-date) and
   assign numbers;
5. **rewrite** markers and the reference list from that single mapping;
6. **audit** placement (which claims have no support, which citations are
   stranded at a paragraph's end);
7. **verify** the artifacts on disk, from disk, including a second run to prove
   the result is a fixed point.

Every step can degrade: a missing library or an unparsed entry lowers the status
to ``partial`` and lands in ``uncertainty``/``blocked`` instead of raising.
"""
import datetime
import os
import re
import shutil

from . import bibtex as BIB
from . import dedupe
from . import endnote as ENW
from . import ingest
from . import listparse
from . import manuscript as M
from . import numbering
from . import placement
from . import record as R
from . import ris as RIS
from . import style as S
from . import tabular
from . import textutil as T

SKILL_NAME = "citefix"
SKILL_VERSION = "1.0.0"


class Run(object):
    def __init__(self, case, options):
        self.case = case
        self.options = options
        self.library = []          # all records, every source
        self.library_problems = []
        self.formats = []
        self.list_records = []     # records parsed from the manuscript's own list
        self.list_entries_raw = []
        self.list_style = ""
        self.ms = None
        self.ms_text = ""
        self.clusters = []
        self.rejected_pairs = []
        self.dedupe_stats = {}
        self.canonical = {}        # old rid -> canonical record
        self.plan = None
        self.findings = []
        self.out_text = ""
        self.artifacts = []
        self.notes = []
        self.gaps = []
        self.blocked = []
        self.status = "ok"
        self.status_reasons = []
        self.started = datetime.datetime.utcnow().isoformat() + "Z"

    # ------------------------------------------------------------------ read --
    def read(self):
        case = self.case
        if not case.manuscript_path:
            self.status = "failed"
            self.status_reasons.append("no manuscript found")
            return False
        text, fmt, notes, pages = M.read_document(case.manuscript_path)
        self.notes.extend(notes)
        if not text or not text.strip():
            self.status = "failed"
            self.status_reasons.append("manuscript is empty or unreadable: %s" % case.manuscript_path)
            return False
        self.ms_text = text
        self.ms = M.Manuscript(text, fmt=fmt, path=case.manuscript_path, pages=pages).build()
        if not self.ms.blocks:
            self.status = "failed"
            self.status_reasons.append("manuscript has no readable text blocks")
            return False
        if fmt == "pdf":
            self._check_pdf_markers()
        self._read_library()
        self._read_manuscript_list()
        return True

    def _check_pdf_markers(self):
        """A PDF whose bracket glyphs never reached the text layer cannot be fixed.

        Better to say so than to rewrite nothing and call it a pass.
        """
        chars = max(1, len(self.ms_text))
        n = len(self.ms.markers)
        if n == 0 and chars > 3000:
            self.status = "partial"
            self.status_reasons.append(
                "no citation markers found in the PDF text layer (%d chars); the brackets "
                "are probably drawn in a font without a ToUnicode map" % chars)
            self.notes.append("pdf: citation markers not recoverable from the text layer")
        elif chars > 3000 and n * 3000 < chars:
            self.notes.append("pdf: only %d marker(s) in %d chars -- some may have been lost "
                              "in extraction" % (n, chars))

    def _read_library(self):
        idx = 0
        for path in self.case.library_paths:
            ext = os.path.splitext(path)[1].lower()
            try:
                text, enc, note = T.read_text(path)
            except Exception as exc:
                self.library_problems.append({"kind": "unreadable_library", "file": path,
                                              "detail": str(exc)})
                continue
            if note:
                self.notes.append("%s: %s" % (os.path.basename(path), note))
            try:
                recs, probs, fmtname = _parse_library_file(text, path, ext)
            except Exception as exc:
                self.library_problems.append({"kind": "parse_failed", "file": path,
                                              "detail": "%s: %s" % (type(exc).__name__, exc)})
                continue
            for p in probs:
                p["file"] = os.path.basename(path)
                self.library_problems.append(p)
            for rec in recs:
                idx += 1
                rec.rid = "R%03d" % idx
            self.library.extend(recs)
            self.formats.append({"file": os.path.basename(path), "format": fmtname,
                                 "records": len(recs)})
            if not recs:
                self.library_problems.append({"kind": "no_records", "file": os.path.basename(path)})

    def _read_manuscript_list(self):
        if not self.ms.ref_blocks:
            return
        entries = []
        keys = []
        multi = len(self.ms.ref_blocks) > 1
        for b in self.ms.ref_blocks:
            if b.kind == "tex_bib":
                for key, body in _split_tex_bibitems(b.text):
                    entries.append(body)
                    keys.append(key)
            elif multi:
                chunk = listparse.split_entries_from_text(b.text, line_fallback=False) or [b.text]
                entries.extend(chunk)
                keys.extend([""] * len(chunk))
            else:
                chunk = listparse.split_entries_from_text(b.text)
                entries.extend(chunk)
                keys.extend([""] * len(chunk))
        entries = [e for e in entries if e and e.strip()]
        self.list_entries_raw = entries
        style_hint = self.ms.ref_line_style
        recs, probs, style = listparse.parse_entries(
            entries, source_file=os.path.basename(self.ms.path or "manuscript"),
            source_format="reference-list")
        self.list_style = style
        for p in probs:
            self.library_problems.append(p)
        for i, rec in enumerate(recs, 1):
            rec.rid = "E%03d" % i
            rec.source_index = i
            rec.extra["ms_number"] = i
            if i - 1 < len(keys) and keys[i - 1]:
                rec.key = keys[i - 1]
                rec.uid = keys[i - 1]
        self.list_records = recs
        self.notes.append("manuscript reference list: %d entries, detected style %s (%s numbering)"
                          % (len(recs), style or "unknown", style_hint or "none"))

    # ---------------------------------------------------------------- dedupe --
    def deduplicate(self):
        pool = list(self.library) + list(self.list_records)
        if not pool:
            self.dedupe_stats = {"records": 0, "clusters": 0}
            return
        clusters, rejected, stats = dedupe.find_clusters(
            pool, auto=float(self.options.get("merge_threshold") or dedupe.AUTO))
        self.clusters = clusters
        self.rejected_pairs = rejected
        self.dedupe_stats = stats
        merged_rids = set()
        for cl in clusters:
            canon = dedupe.merge_cluster(cl["members"], pool, cl["id"])
            cl["canonical_rid"] = canon.rid
            cl["canonical_title"] = T.ellipsis(canon.title_display(), 120)
            cl["members_detail"] = [dedupe._ref(pool[i]) for i in cl["members"]]
            for i in cl["members"]:
                merged_rids.add(pool[i].rid)
                self.canonical[pool[i].rid] = canon
        for rec in pool:
            self.canonical.setdefault(rec.rid, rec)
        self.library = [self.canonical[r.rid] for r in pool if r.rid not in _non_canonical(pool, clusters)]
        # the final record pool: every canonical, in first-seen order
        seen = set()
        final = []
        for rec in pool:
            c = self.canonical[rec.rid]
            if c.rid in seen:
                continue
            seen.add(c.rid)
            final.append(c)
        self.library = final
        for i, rec in enumerate(self.library, 1):
            rec.extra["store_index"] = i
        # map the manuscript's list onto canonical records
        mapped = []
        for pos, rec in enumerate(self.list_records, 1):
            canon = self.canonical[rec.rid]
            canon.extra["in_manuscript_list"] = True
            canon.extra.setdefault("ms_numbers", [])
            if pos not in canon.extra["ms_numbers"]:
                canon.extra["ms_numbers"].append(pos)
            mapped.append(canon)
        if mapped:
            for rec in self.library:
                if not rec.extra.get("ms_numbers"):
                    rec.extra.pop("in_manuscript_list", None)
        self.list_records = mapped
        self.dedupe_stats["merged_records"] = len(merged_rids)
        self.dedupe_stats["final_records"] = len(self.library)

    # ------------------------------------------------------------------ plan --
    def plan_numbering(self):
        if not self.library and not self.list_records:
            self.status = "partial"
            self.status_reasons.append("no bibliography: in-text markers cannot be resolved")
            self.plan = numbering.Plan()
            self.plan.style = S.get_style(self.case.style_id)
            return
        opts = dict(self.options)
        self.plan = numbering.build_plan(self.library, self.ms, self.case.style_id,
                                         list_records=self.list_records,
                                         options=opts)
        if self.plan.unresolved:
            self.status = "partial"
            self.status_reasons.append("%d citation marker(s) could not be resolved"
                                       % len(self.plan.unresolved))

    # ----------------------------------------------------------------- render --
    def render(self):
        replacements = list(self.plan.repl_markers) + list(self.plan.repl_refs)
        replacements.sort(key=lambda r: r[0])
        # overlapping replacements would corrupt the splice: keep the first
        clean = []
        last_end = -1
        for s, e, new in replacements:
            if s < last_end:
                self.blocked.append({"kind": "overlapping_edit", "start": s, "end": e,
                                     "detail": "skipped so the splice cannot corrupt the text"})
                continue
            clean.append((s, e, new))
            last_end = e
        self.out_text = self.ms.apply(clean)
        self.applied = clean
        if len(clean) != len(replacements):
            self.status = "partial"
            self.status_reasons.append("%d overlapping edit(s) were skipped" % (len(replacements) - len(clean)))

    # ------------------------------------------------------------------ audit --
    def audit(self):
        self.findings = placement.audit(self.ms, self.plan, self.library, self.options)

    # ------------------------------------------------------------------ write --
    def write_artifacts(self, out_dir):
        os.makedirs(out_dir, exist_ok=True)
        files = []
        out_ext = _out_ext(self.ms.fmt, self.ms.path)
        man_name = "manuscript" + out_ext
        T.write_text(os.path.join(out_dir, man_name), self.out_text)
        files.append(man_name)

        # reference list, plain and markdown
        entries = [t for _, _, t in self.plan.ref_render]
        list_text = "\n".join(entries) + ("\n" if entries else "")
        T.write_text(os.path.join(out_dir, "references.txt"), list_text)
        files.append("references.txt")
        md_entries = []
        for _, _, _t in self.plan.ref_render:
            pass
        md_entries = [S.render(rec, n, self.case.style_id, emphasis="markdown")[0]
                      for rec, n, _ in self.plan.ref_render]
        T.write_text(os.path.join(out_dir, "references.md"), "\n".join(md_entries) + ("\n" if md_entries else ""))
        files.append("references.md")

        # cleaned library (everything, merged) and the uncited remainder
        T.write_text(os.path.join(out_dir, "library_cleaned.bib"), BIB.write(self.library))
        files.append("library_cleaned.bib")
        cited = {rec.rid for rec in self.plan.records} - {r.rid for r in self.plan.dropped}
        uncited = [r for r in self.library if r.rid not in cited]
        if uncited:
            T.write_text(os.path.join(out_dir, "library_uncited.bib"), BIB.write(uncited))
            files.append("library_uncited.bib")

        # diff
        diff = _unified_diff(self.ms_text, self.out_text, os.path.basename(self.ms.path or "manuscript"),
                             man_name)
        T.write_text(os.path.join(out_dir, "diff.patch"), diff)
        files.append("diff.patch")

        # citations.csv + changes
        rows = self._citation_rows()
        if rows:
            T.write_csv(os.path.join(out_dir, "citations.csv"), rows,
                        header=list(rows[0].keys()))
            files.append("citations.csv")
        ch_rows = self._change_rows()
        T.write_text(os.path.join(out_dir, "changes.jsonl"),
                     "\n".join(_jsonl(r) for r in ch_rows) + ("\n" if ch_rows else ""))
        files.append("changes.jsonl")
        if ch_rows:
            flat = []
            for r in ch_rows:
                flat.append({k: v for k, v in r.items() if not isinstance(v, (list, dict))})
            T.write_csv(os.path.join(out_dir, "changes.csv"), flat, header=list(flat[0].keys()))
            files.append("changes.csv")

        # duplicates
        dup = {"summary": self.dedupe_stats,
               "clusters": [_cluster_brief(c) for c in self.clusters],
               "near_misses_rejected": self.rejected_pairs[:200],
               "rules": {"auto_merge": dedupe.AUTO, "review": dedupe.REVIEW,
                         "weights": dedupe.WEIGHTS}}
        T.write_json(os.path.join(out_dir, "duplicates.json"), dup)
        files.append("duplicates.json")
        T.write_text(os.path.join(out_dir, "duplicates.md"), _duplicates_md(self.clusters,
                                                                          self.rejected_pairs,
                                                                          self.dedupe_stats))
        files.append("duplicates.md")
        self.artifacts = files
        return files

    def _citation_rows(self):
        rows = []
        for i, mk in enumerate(self.ms.markers, 1):
            recs = [r for r in (self._by_rid(rid) for rid in (mk.resolved or [])) if r]
            rows.append({
                "marker_id": "M%04d" % i,
                "block_id": mk.block_id,
                "sentence_id": mk.sentence_id,
                "section": mk.section,
                "kind": mk.kind,
                "before": mk.raw,
                "after": mk.new_text if mk.new_text is not None else mk.raw,
                "status": "resolved" if mk.resolved else "unresolved",
                "records": ";".join(r.rid for r in recs),
                "new_numbers": ";".join(str(self.plan.numbers.get(r.rid, "")) for r in recs),
                "old_numbers": ";".join(str(x) for x in mk.numbers) if mk.numbers else "",
                "titles": " | ".join(T.ellipsis(r.title_display(), 60) for r in recs),
                "evidence_sentence": T.ellipsis(self.ms.sentence_text(mk), 200),
                "source_start": mk.start,
                "source_end": mk.end,
            })
        return rows

    def _change_rows(self):
        rows = []
        for i, mc in enumerate(self.plan.marker_changes, 1):
            rows.append({"change_id": "CH%04d" % i, "kind": "in_text",
                         "block_id": mc["block_id"], "sentence_id": mc["sentence_id"],
                         "section": mc.get("section", ""), "before": mc["before"],
                         "after": mc["after"], "records": mc.get("records", []),
                         "old_numbers": mc.get("old_numbers"), "new_numbers": mc.get("new_numbers"),
                         "status": mc.get("status", "applied")})
        for rc in self.plan.record_changes:
            rows.append({"change_id": "", "kind": "reference_entry", "block_id": "",
                         "sentence_id": None, "section": "References",
                         "before": rc["entry"], "after": rc["entry"],
                         "records": [rc["rid"]], "old_numbers": rc["old_number"],
                         "new_numbers": rc["new_number"], "status": rc["action"]})
        return rows

    def _by_rid(self, rid):
        for rec in self.library:
            if rec.rid == rid:
                return rec
        for rec in self.list_records:
            if rec.rid == rid:
                return rec
        return None


def _non_canonical(pool, clusters):
    out = set()
    for cl in clusters:
        canon = cl.get("canonical_rid")
        for i in cl["members"]:
            if pool[i].rid != canon:
                out.add(pool[i].rid)
    return out


def _parse_library_file(text, path, ext):
    if ext == ".bib":
        recs, probs = BIB.parse(text, os.path.basename(path), "bibtex")
        return recs, probs, "bibtex"
    if ext == ".ris":
        recs, probs = RIS.parse(text, os.path.basename(path), "ris")
        return recs, probs, "ris"
    if ext in (".enw", ".nbib"):
        recs, probs = ENW.parse(text, os.path.basename(path), "endnote")
        return recs, probs, "endnote"
    if ext in (".csv", ".tsv"):
        recs, probs = tabular.parse_csv(text, os.path.basename(path), "csv",
                                        delimiter="\t" if ext == ".tsv" else None)
        return recs, probs, "csv"
    if ext in (".json", ".csl"):
        recs, probs = tabular.parse_json(text, os.path.basename(path), "csl-json")
        return recs, probs, "json"
    s = text.lstrip("\ufeff \t\r\n")
    if re.search(r"(?m)^TY\s{1,3}-\s", s):
        recs, probs = RIS.parse(text, os.path.basename(path), "ris")
        return recs, probs, "ris"
    if re.search(r"(?m)^%0\s", s):
        recs, probs = ENW.parse(text, os.path.basename(path), "endnote")
        return recs, probs, "endnote"
    if s.startswith("@") and re.search(r"@\w+\s*\{", s):
        recs, probs = BIB.parse(text, os.path.basename(path), "bibtex")
        return recs, probs, "bibtex"
    entries = listparse.split_entries_from_text(text)
    recs, probs, style = listparse.parse_entries(entries, os.path.basename(path),
                                                 "reference-list")
    return recs, probs, "reference-list(%s)" % (style or "unknown")


def _split_tex_bibitems(text):
    """Return [(key, entry_text)] from a block that starts at \\bibitem."""
    out = []
    for part in re.split(r"(?=\\bibitem)", text):
        part = part.strip()
        if not part:
            continue
        m = re.match(r"\\bibitem(?:\[[^\]]*\])?\{([^}]*)\}\s*(.*)$", part, re.S)
        if m:
            out.append((m.group(1).strip(), m.group(2).strip()))
        else:
            out.append(("", part))
    return out


def _out_ext(fmt, path):
    ext = os.path.splitext(path or "")[1].lower()
    if fmt == "tex" or ext == ".tex":
        return ".tex"
    if fmt == "md" or ext in (".md", ".markdown"):
        return ".md"
    return ".txt"


def _jsonl(obj):
    import json
    return json.dumps(obj, ensure_ascii=False)


def _cluster_brief(cl):
    return {"cluster_id": cl["id"], "canonical": cl.get("canonical_rid"),
            "canonical_title": cl.get("canonical_title"),
            "size": len(cl["members"]), "confidence": round(float(cl.get("score") or 0), 3),
            "merge_basis": cl["basis"], "members": cl.get("members_detail", []),
            "conflicts": cl.get("conflicts", [])}


def _duplicates_md(clusters, rejected, stats):
    lines = ["# Deduplication report", ""]
    lines.append("Records read: **%d** · candidate pairs: **%d** · merged pairs: **%d** · "
                 "clusters: **%d** · near misses not merged: **%d**"
                 % (stats.get("records", 0), stats.get("candidate_pairs", 0),
                    stats.get("merged_pairs", 0), stats.get("clusters", 0),
                    stats.get("rejected_pairs", 0)))
    lines.append("")
    lines.append("Thresholds: auto-merge at %.3f, review at %.3f. Weights: %s."
                 % (dedupe.AUTO, dedupe.REVIEW,
                    ", ".join("%s %.2f" % (k, v) for k, v in dedupe.WEIGHTS.items())))
    lines.append("")
    if clusters:
        lines.append("## Merged clusters")
        lines.append("")
        for cl in clusters:
            lines.append("### %s · kept `%s` · confidence %.3f" % (
                cl["id"], cl.get("canonical_rid"), float(cl.get("score") or 0)))
            lines.append("")
            lines.append("Basis: %s" % "; ".join(cl["basis"]))
            lines.append("")
            lines.append("| kept as canonical | source | DOI | year |")
            lines.append("|-|-|-|-|")
            for m in cl.get("members_detail", []):
                mark = "**canonical**" if m["rid"] == cl.get("canonical_rid") else "merged away"
                lines.append("| %s | %s | %s | %s |" % (mark, m.get("source_file", ""),
                                                        m.get("doi", ""), m.get("year", "")))
            lines.append("")
            for m in cl.get("members_detail", []):
                lines.append("- %s — %s" % (m.get("rid"), m.get("title", "")))
            if cl.get("conflicts"):
                lines.append("")
                lines.append("Conflicting fields (kept canonical value):")
                for c in cl["conflicts"]:
                    lines.append("- `%s`: kept `%s`, other source said `%s`" % (
                        c["field"], T.ellipsis(c["kept"], 80), T.ellipsis(c["other"], 80)))
            lines.append("")
    if rejected:
        lines.append("## Near misses deliberately not merged")
        lines.append("")
        lines.append("| score | decision | reason | A | B |")
        lines.append("|-|-|-|-|-|")
        for r in rejected[:40]:
            lines.append("| %.3f | %s | %s | %s | %s |" % (
                r["score"], r["decision"], r.get("reason", ""),
                T.ellipsis(r["a"]["title"], 50), T.ellipsis(r["b"]["title"], 50)))
        lines.append("")
    return "\n".join(lines) + "\n"


def _unified_diff(a, b, name_a, name_b):
    import difflib
    al = a.splitlines(keepends=True)
    bl = b.splitlines(keepends=True)
    d = difflib.unified_diff(al, bl, fromfile=name_a, tofile=name_b, n=2)
    return "".join(d)

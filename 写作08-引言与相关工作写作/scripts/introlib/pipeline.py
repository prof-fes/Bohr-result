"""Analyse a case, then write the deliverable.

``analyze`` does no writing: it reads the material, builds the ledger (works,
groups, gaps, claims) and reports what it found.  ``run`` takes that ledger and
writes the artefacts.  Keeping them apart is what lets ``contract`` and
``analyze`` be safe to call -- they cannot damage an output directory, and a
reviewer can see the evidence before reading a single drafted sentence.

Status is decided by what exists, never by optimism:

``ok``       all four parts written, every citation resolved, every contribution
             bound to evidence;
``partial``  a part is missing or thin (no reference list, unverified citation
             mapping, unbound contribution, incomplete metadata), each reason
             named;
``failed``   nothing readable, or the material the case declares is missing.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from . import axes
from . import claims as claims_mod
from . import draft as draft_mod
from . import gaps as gaps_mod
from . import ingest
from . import sections
from . import style as style_mod
from . import textutil as T
from . import works as works_mod

VERSION = "1.0.0"

DEFAULT_STYLE = "gbt7714-2015"

STYLE_HINTS = [
    (r"\bGB/?T\s*7714|顺序编码制|著者-出版年", "gbt7714-2015"),
    (r"\bAPA\b", "apa7"),
    (r"\bIEEE\b", "ieee"),
    (r"\bvancouver\b|ICMJE", "vancouver"),
    (r"\bnature\b|自然", "nature"),
    (r"\bharvard\b|作者-年份|author-date", "harvard"),
    (r"\bACS\b", "acs"),
    (r"\bMLA\b|\bChicago\b", "apa7"),
]
NUMERIC_STYLES = {"gbt7714-2015", "ieee", "vancouver", "nature", "acs"}


def detect_style(text, structure=None):
    """The reference style a case asks for, or the one the material is written in."""
    blob = text or ""
    if structure is not None:
        blob += " " + " ".join((structure.doc.meta or {}).get("notes") or [])
    for pattern, style_id in STYLE_HINTS:
        if re.search(pattern, blob, re.I):
            return style_id, "task text"
    if structure is not None:
        sample = (structure.reference_entries or [])[:12]
        if sample:
            from . import refparse
            guessed = refparse.detect_style(sample)
            mapping = {"gbt": "gbt7714-2015", "ieee": "ieee", "vancouver": "vancouver",
                       "apa": "apa7"}
            if guessed in mapping:
                return mapping[guessed], "reference list"
            if re.search(r"\(\d{4}[a-z]?\)\.", " ".join(sample)):
                return "apa7", "reference list"
    return DEFAULT_STYLE, "default"


def style_spec(style_id):
    spec = style_mod.get_style(style_id)
    return {"id": style_id, "mode": getattr(spec, "mode", "numeric"),
            "label": getattr(spec, "label", style_id),
            "numeric": style_id in NUMERIC_STYLES}


class Analysis(object):
    def __init__(self):
        self.case = None
        self.structure = None
        self.related_structures = []
        self.library = None
        self.groups = []
        self.gaps = []
        self.claims = []
        self.unbound = []
        self.contributions = []
        self.headline = None
        self.draft = None
        self.language = "en"
        self.style_id = DEFAULT_STYLE
        self.style_source = "default"
        self.status = "ok"
        self.status_reasons = []
        self.gaps_material = []

    def to_dict(self):
        return {
            "case": self.case.to_dict() if self.case else None,
            "structure": self.structure.to_dict() if self.structure else None,
            "library": self.library.to_dict() if self.library else None,
            "groups": [g.to_dict() for g in self.groups],
            "gaps": [g.to_dict() for g in self.gaps],
            "claims": [c.to_dict() for c in self.claims],
            "unbound_claims": self.unbound,
            "contributions": self.contributions,
            "headline": self.headline,
            "language": self.language,
            "style": {"id": self.style_id, "source": self.style_source},
            "status": self.status,
            "status_reasons": self.status_reasons,
        }


def analyze(input_path, language=None, style=None):
    """Read the case and build the ledger.  Writes nothing."""
    analysis = Analysis()
    case = ingest.resolve_case(input_path)
    analysis.case = case
    analysis.gaps_material = list(case.gaps)
    primary = case.primary
    if primary is None or not primary.blocks:
        analysis.status = "failed"
        if primary is None:
            analysis.status_reasons.append(
                "no readable material: the case declares no document this skill can read")
        else:
            analysis.status_reasons.append(
                "the material could not be read: %s" % (primary.notes or ["empty"]))
        return analysis
    structure = sections.build(primary)
    analysis.structure = structure
    for doc in case.related:
        if doc.blocks:
            analysis.related_structures.append(sections.build(doc))
    lang = (language or "").lower()
    if lang not in ("en", "zh"):
        lang = _detect_language(case, structure)
    analysis.language = lang
    style_id, style_source = style or (None, None)
    if not style_id:
        style_id, style_source = detect_style(case.task_text, structure)
    analysis.style_id = style_id
    analysis.style_source = style_source

    library = works_mod.harvest(case, structure, analysis.related_structures)
    analysis.library = library
    original_works = list(library.works)
    analysis.groups = axes.build(library, structure, lang)
    works_mod.coverage(library)
    claims = claims_mod.extract_claims(structure, lang)
    claims, unbound, notes = claims_mod.bind_claims(claims, structure, library)
    analysis.claims = claims
    analysis.unbound = unbound
    analysis.contributions = claims_mod.contributions(claims, structure, lang)
    analysis.headline = claims_mod.headline_result(structure, lang)
    analysis.gaps = gaps_mod.derive(structure, library, analysis.groups, claims, lang)
    analysis.draft = draft_mod.build(case, structure, library, analysis.groups,
                                     analysis.gaps, claims, analysis.contributions,
                                     analysis.headline, lang)
    draft_mod.resolve_citations(analysis.draft, library, style_spec(style_id))
    _decide_status(analysis)
    return analysis


def _detect_language(case, structure):
    hint = (case.language_hint or "").lower()
    if hint.startswith("zh") or hint in ("chinese", u"中文"):
        return "zh"
    if hint.startswith("en") or hint in ("english", "英文"):
        return "en"
    task = case.task_text or ""
    if task and re.search(u"[\u4e00-\u9fff]", task):
        cjk = len(re.findall(u"[\u4e00-\u9fff]", task))
        latin = len(re.findall(r"[A-Za-z]", task))
        if cjk > latin * 0.3:
            return "zh"
    body = structure.doc.text if structure else ""
    return "zh" if re.search(u"[\u4e00-\u9fff]", body or "") and \
        len(re.findall(u"[\u4e00-\u9fff]", body)) > len(re.findall(r"[A-Za-z]", body)) * 0.5 \
        else "en"


def _decide_status(analysis):
    reasons = analysis.status_reasons
    if analysis.case.declared:
        analysis.status = "failed"
        reasons.append("the case names material that is not present: %s"
                       % ", ".join(analysis.case.declared[:5]))
        return
    if not analysis.library.works:
        reasons.append("no reference list could be read, so no citation can be verified")
    elif analysis.library.numeric_mapping_verified is False:
        reasons.append("the citation markers could not be matched to reference entries; "
                       "attribution is paragraph-scoped")
    if not analysis.draft.paragraph_of("background"):
        reasons.append("no research background could be written")
    if not analysis.draft.paragraph_of("related"):
        reasons.append("no related work could be written")
    if not analysis.draft.paragraph_of("gap"):
        reasons.append("no research gap could be derived from the cited works")
    if not analysis.contributions:
        reasons.append("no contribution could be bound to evidence in the paper")
    if analysis.unbound:
        reasons.append("%d claim(s) in the paper carry no checkable evidence"
                       % len(analysis.unbound))
    incomplete = [w.work_id for w in analysis.library.works if w.metadata_missing()]
    if incomplete:
        reasons.append("%d reference entries have incomplete metadata: %s"
                       % (len(incomplete), ", ".join(incomplete[:6])))
    if analysis.structure is not None and not analysis.structure.structured:
        reasons.append("the document has no detectable section structure")
    if not reasons:
        analysis.status = "ok"
    elif analysis.status != "failed":
        analysis.status = "partial"


# ------------------------------------------------------------------- run ---

def run(analysis, out_dir, verify_after=True):
    """Write every artefact for an analysis into ``out_dir``."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()
    lang = analysis.language
    log = []

    def note(message):
        log.append("[%.2fs] %s" % (time.time() - started, message))

    if analysis.status == "failed":
        result = _result(analysis, out, lang, artifacts={}, log=log)
        _write_json(out / "result.json", result)
        note("stopped: %s" % "; ".join(analysis.status_reasons))
        _write_log(out, log)
        return result

    draft = analysis.draft
    style_id = analysis.style_id
    spec = style_mod.get_style(style_id)
    artifacts = {}

    introduction = draft_mod.introduction_markdown(draft, lang)
    related = draft_mod.related_work_markdown(draft, lang)
    gap_md = draft_mod.gap_markdown(draft, analysis.gaps, lang)
    contributions_md = draft_mod.contributions_markdown(draft, lang)
    matrix_md = draft_mod.matrix_markdown(draft, lang)
    references = draft_mod.reference_lines(draft, analysis.library, style_mod, style_id)

    artifacts["introduction"] = _write_text(out / "introduction.md", introduction)
    note("introduction: %d chars" % len(introduction))
    artifacts["related_work"] = _write_text(out / "related_work.md", related)
    note("related work: %d chars" % len(related))
    artifacts["research_gap"] = _write_text(out / "gap_analysis.md", gap_md)
    artifacts["contributions"] = _write_text(out / "contributions.md", contributions_md)
    if matrix_md:
        artifacts["related_work_matrix"] = _write_text(out / "related_work_matrix.md", matrix_md)
    artifacts["related_work_matrix_csv"] = _write_matrix_csv(
        out / "related_work_matrix.csv", draft.matrix, lang)
    artifacts["references"] = _write_references(out / "references.md", references, spec,
                                                lang, note)
    artifacts["references_json"] = _write_json(out / "references.json", {
        "style": {"id": style_id, "label": getattr(spec, "label", style_id),
                  "mode": getattr(spec, "mode", "numeric"),
                  "source": analysis.style_source},
        "entries": references,
    })
    artifacts["claims"] = _write_json(out / "claims.json", _claims_payload(analysis))
    artifacts["coverage"] = _write_coverage(out / "citation_coverage.csv",
                                            analysis.library, lang)
    artifacts["groups"] = _write_json(out / "groups.json",
                                      [g.to_dict() for g in analysis.groups])
    artifacts["uncertainty"] = _write_json(out / "uncertainty.json",
                                           _uncertainty(analysis))
    artifacts["report"] = _write_text(out / "report.md", _report(analysis, references))

    result = _result(analysis, out, lang, artifacts=artifacts, log=log,
                     references=references)
    _write_json(out / "result.json", result)
    note("result.json written")
    if verify_after:
        from . import verify as verify_mod
        report = verify_mod.check_case(out, analysis)
        _write_json(out / "verification.json", report)
        artifacts["verification"] = _write_text(out / "verification.md",
                                               verify_mod.markdown(report))
        result["verification"] = report
        result["artifacts"]["verification"] = artifacts["verification"]
        _write_json(out / "result.json", result)
        note("verification: %s (%d checks, %d failed)"
             % (report.get("status"), report.get("checks_total", 0),
                len(report.get("failures") or [])))
    _write_log(out, log)
    return result


def _write_text(path, text):
    T.write_text(path, text if text.endswith("\n") else text + "\n")
    return {"path": str(path), "chars": len(text)}


def _write_json(path, payload):
    T.write_json(path, payload)
    body = json.dumps(payload, ensure_ascii=False)
    return {"path": str(path), "chars": len(body)}


def _write_log(out, log):
    T.write_text(out / "run.log", "\n".join(log) + "\n")


def _write_matrix_csv(path, rows, language):
    header = ["work_id", "label", "group_id", "year", "problem", "method", "data",
              "result", "limits", "result_source", "limits_source"]
    lines = [",".join(header)]
    for row in rows:
        values = [
            row["work_id"], row["label"], row["group_id"], str(row["year"]),
            row["problem"]["value"], row["method"]["value"], row["data"]["value"],
            row["result"]["value"], row["limits"]["value"],
            _evidence_ref(row["result"]), _evidence_ref(row["limits"]),
        ]
        lines.append(",".join(_csv_cell(value) for value in values))
    T.write_text(path, "\n".join(lines) + "\n")
    return {"path": str(path), "rows": len(rows)}


def _evidence_ref(cell):
    evidence = cell.get("evidence") or {}
    if not evidence:
        return ""
    return "%s#%s" % (evidence.get("doc_id", ""), evidence.get("block_id", ""))


def _csv_cell(value):
    text = re.sub(r"\s+", " ", str(value if value is not None else "")).strip()
    if any(ch in text for ch in ',"\n'):
        text = '"' + text.replace('"', "'") + '"'
    return text


def _write_references(path, entries, spec, language, note):
    title = u"# 参考文献" if language == "zh" else "# References"
    parts = [title, ""]
    for entry in entries:
        parts.append("%s %s" % ("[%d]" % entry["n"] if getattr(spec, "mode", "numeric") == "numeric"
                                else "", entry["text"].strip()))
    missing = [e for e in entries if e.get("missing")]
    if missing:
        parts.append("")
        parts.append(("<!-- %d entries are missing a field: %s -->"
                      % (len(missing), "; ".join(
                          "%s:%s" % (e["n"], ",".join(e["missing"])) for e in missing[:12]))))
    T.write_text(path, "\n".join(parts) + "\n")
    note("references: %d entries (%d with a missing field)"
         % (len(entries), len(missing)))
    return {"path": str(path), "entries": len(entries),
            "missing_fields": len(missing)}


def _write_coverage(path, library, language):
    header = ["work_id", "label", "year", "classes", "cited_in_draft", "mentions",
              "metadata_missing"]
    lines = [",".join(header)]
    cited = set()
    for work in library.works:
        values = [
            work.work_id, work.label(), str(work.year or ""), ";".join(work.classes),
            "yes" if work.number else "no", str(work.mention_count()),
            ";".join(work.metadata_missing()),
        ]
        lines.append(",".join(_csv_cell(value) for value in values))
    T.write_text(path, "\n".join(lines) + "\n")
    return {"path": str(path), "works": len(library.works)}


def _claims_payload(analysis):
    draft = analysis.draft
    return {
        "case_id": analysis.case.case_id,
        "language": analysis.language,
        "citation_numbers": draft.citation_numbers,
        "sentences": [s.to_dict() for s in draft.all_sentences()],
        "paragraphs": [p.to_dict() for p in draft.paragraphs],
        "claims": [c.to_dict() for c in analysis.claims],
        "contributions": analysis.contributions,
        "unbound_claims": analysis.unbound,
        "groups": [g.to_dict() for g in analysis.groups],
        "gaps": [g.to_dict() for g in analysis.gaps],
        "works": [w.to_dict() for w in analysis.library.works],
        "stats": draft.stats(),
    }


def _uncertainty(analysis):
    items = []
    for gap in analysis.case.gaps:
        items.append({"kind": "material", "detail": gap})
    if analysis.library.numeric_mapping_verified is False:
        items.append({"kind": "citation-mapping",
                      "detail": "numeric markers could not be verified against the "
                                "reference list; attribution is paragraph-scoped"})
    if not analysis.library.works:
        items.append({"kind": "no-bibliography",
                      "detail": "the material carries no usable reference list"})
    for work in analysis.library.works:
        missing = work.metadata_missing()
        if missing:
            items.append({"kind": "metadata", "work": work.work_id,
                          "label": work.label(), "missing": missing})
    for claim_id in analysis.unbound:
        items.append({"kind": "unbound-claim", "claim": claim_id,
                      "detail": "no figure, table, metric or experiment found for it"})
    for gap in analysis.gaps:
        if gap.fill is None:
            items.append({"kind": "gap-unanswered", "gap": gap.gap_id,
                          "detail": "the paper states no answer to this gap"})
        if gap.kind == "insufficient_basis":
            items.append({"kind": "gap-basis", "gap": gap.gap_id,
                          "detail": "derived from the paper's own problem statement "
                                    "rather than from a repeated limitation in the "
                                    "cited works (author judgement)"})
    if analysis.structure is not None and not analysis.structure.structured:
        items.append({"kind": "structure",
                      "detail": "no section headings detected; the Introduction was "
                                "read from the whole document"})
    for work in analysis.library.works:
        if work.notes:
            items.append({"kind": "work-note", "work": work.work_id,
                          "detail": "; ".join(work.notes)})
    if analysis.draft is not None:
        for note in analysis.draft.notes:
            items.append({"kind": "draft-note", "detail": note})
    counts = {}
    for item in items:
        counts[item["kind"]] = counts.get(item["kind"], 0) + 1
    return {"counts": counts, "items": items}


def _result(analysis, out, language, artifacts, log, references=None):
    """The contract object: every field the platform may ask for, honestly."""
    draft = analysis.draft
    payload = {
        "case_id": analysis.case.case_id,
        "status": analysis.status,
        "status_reasons": analysis.status_reasons,
        "skill": {"name": "paper-intro", "version": VERSION},
        "language": language,
        "input": analysis.case.to_dict(),
        "style": {"id": analysis.style_id, "source": analysis.style_source},
        "outputs": {},
        "artifacts": artifacts,
        "deliverable": {
            "introduction": str(out / "introduction.md"),
            "related_work": str(out / "related_work.md"),
            "research_gap": str(out / "gap_analysis.md"),
            "contributions": str(out / "contributions.md"),
            "references": str(out / "references.md"),
        },
        "counts": {
            "works": len(analysis.library.works) if analysis.library else 0,
            "groups": len(analysis.groups),
            "gaps": len(analysis.gaps),
            "claims": len(analysis.claims),
            "contributions": len(analysis.contributions),
            "cited_works": draft.stats()["cited_works"] if draft else 0,
            "sentences": draft.stats()["sentences"] if draft else 0,
        },
        "uncertainty": _uncertainty(analysis),
        "numbers": _number_ledger(analysis),
        "sources": _sources(analysis),
        "changes": _changes(analysis),
        "run": {"seconds": round(time.time() - (analysis._started if hasattr(analysis, "_started")
                                                else time.time()), 3),
                "log": log},
        "output_contract": {"fields": [], "satisfied": [], "missing": [], "empty": []},
    }
    _route_contract(analysis, out, payload)
    return payload


def _number_ledger(analysis):
    """Every number the run is allowed to print, with where it came from.

    The verification pass compares the numbers in the prose against this list, so a
    number that is not in the ledger is a number nobody can trace -- which is the
    definition of a fabricated result.
    """
    out = []
    structure = analysis.structure
    if structure is None:
        return out
    for metric in structure.metrics:
        out.append({
            "value": metric.get("value"),
            "metric": metric.get("metric"),
            "dataset": metric.get("dataset") or "",
            "unit": metric.get("unit") or "",
            "block_id": metric.get("block_id"),
            "doc_id": metric.get("doc_id"),
            "sentence": (metric.get("sentence") or "")[:300],
        })
    return out


def _sources(analysis):
    out = []
    if analysis.structure is not None:
        out.append({"doc_id": analysis.structure.doc.doc_id,
                    "path": str(analysis.structure.doc.path or ""),
                    "role": "primary",
                    "chars": len(analysis.structure.doc.text),
                    "sections": len(analysis.structure.sections),
                    "references": len(analysis.structure.reference_entries)})
    for structure in analysis.related_structures:
        out.append({"doc_id": structure.doc.doc_id, "path": str(structure.doc.path or ""),
                    "role": "related", "chars": len(structure.doc.text),
                    "sections": len(structure.sections)})
    for path in analysis.case.bibliography_paths:
        out.append({"path": str(path), "role": "bibliography"})
    return out


def _changes(analysis):
    """What this run did to the material -- a change log, not a diff."""
    draft = analysis.draft
    if draft is None:
        return []
    stats = draft.stats()
    return [{
        "action": "composed",
        "detail": "%d sentence(s) were written by the skill (connectives, grouping, "
                  "gap statements)" % stats["composed"],
    }, {
        "action": "reused",
        "detail": "%d sentence(s) are the paper's own wording, carried over with their "
                  "source span recorded in claims.json" % stats["reused"],
    }, {
        "action": "quoted",
        "detail": "%d verbatim quotation(s), used only in the gap derivation"
                  % stats["quote"],
    }, {
        "action": "renumbered",
        "detail": "citations were renumbered by first appearance in this text; the "
                  "source numbering is not reused",
    }]


# ------------------------------------------------------- contract routing ---

FIELD_ROUTES = {
    "introduction": ("introduction", "text"),
    "intro": ("introduction", "text"),
    "引言": ("introduction", "text"),
    "介绍": ("introduction", "text"),
    "research_background": ("introduction", "text"),
    "background": ("introduction", "text"),
    "研究背景": ("introduction", "text"),
    "related_work": ("related_work", "text"),
    "relatedwork": ("related_work", "text"),
    "related": ("related_work", "text"),
    "literature_review": ("related_work", "text"),
    "相关工作": ("related_work", "text"),
    "相关研究": ("related_work", "text"),
    "research_gap": ("research_gap", "text"),
    "gap": ("research_gap", "text"),
    "gaps": ("research_gap", "text"),
    "研究空白": ("research_gap", "text"),
    "contributions": ("contributions", "text"),
    "contribution": ("contributions", "text"),
    "贡献": ("contributions", "text"),
    "references": ("references", "text"),
    "reference_list": ("references", "text"),
    "bibliography": ("references", "text"),
    "参考文献": ("references", "text"),
    "related_work_matrix": ("related_work_matrix", "text"),
    "matrix": ("related_work_matrix", "text"),
    "comparison": ("related_work_matrix", "text"),
    "对比表": ("related_work_matrix", "text"),
    "citation_coverage": ("coverage", "text"),
    "coverage": ("coverage", "text"),
    "引用覆盖": ("coverage", "text"),
    "claims": ("claims", "json"),
    "evidence": ("claims", "json"),
    "论断": ("claims", "json"),
    "verification": ("verification", "json_or_path"),
    "uncertainty": ("uncertainty", "json"),
    "不确定": ("uncertainty", "json"),
    "report": ("report", "text"),
    "报告": ("report", "text"),
    "manuscript": ("introduction+related_work", "text"),
    "section": ("introduction+related_work", "text"),
    "sections": ("introduction+related_work", "text"),
    "draft": ("introduction+related_work", "text"),
    "status": ("__status__", "value"),
    "case_id": ("__case_id__", "value"),
}

ROUTE_ALIASES = {
    "introduction": ("introduction.md",),
    "related_work": ("related_work.md",),
    "research_gap": ("gap_analysis.md",),
    "contributions": ("contributions.md",),
    "references": ("references.md",),
    "related_work_matrix": ("related_work_matrix.md",),
    "coverage": ("citation_coverage.csv",),
    "report": ("report.md",),
}


def _route_contract(analysis, out, payload):
    fields = (analysis.case.output_contract or {}).get("fields") or []
    if not isinstance(fields, list):
        fields = []
    payload["output_contract"] = {"fields": list(fields), "satisfied": [],
                                  "missing": [], "empty": []}
    for field in fields:
        key = str(field).strip()
        route = FIELD_ROUTES.get(key.lower()) or FIELD_ROUTES.get(key)
        if route is None:
            payload["output_contract"]["missing"].append(key)
            payload[key] = None
            continue
        target, kind = route
        value = _route_value(out, target, kind, analysis)
        if value in (None, "", [], {}):
            payload["output_contract"]["missing"].append(key)
            payload[key] = None
            continue
        if isinstance(value, str) and not value.strip():
            payload["output_contract"]["empty"].append(key)
            payload[key] = None
            continue
        payload[key] = value
        payload["output_contract"]["satisfied"].append(key)
    payload["outputs"] = dict(payload["artifacts"])


def _route_value(out, target, kind, analysis):
    if target == "__status__":
        return analysis.status
    if target == "__case_id__":
        return analysis.case.case_id
    if "+" in target:
        parts = target.split("+")
        chunks = []
        for part in parts:
            chunk = _route_value(out, part, "text", analysis)
            if chunk:
                chunks.append(chunk if isinstance(chunk, str) else "")
        return "\n\n".join(c for c in chunks if c)
    if kind == "text":
        names = ROUTE_ALIASES.get(target) or (target + ".md",)
        for name in names:
            path = out / name
            if path.is_file():
                return T.read_utf8(path)
        return ""
    if kind == "json":
        name = {"claims": "claims.json", "verification": "verification.json",
                "uncertainty": "uncertainty.json"}.get(target, target + ".json")
        path = out / name
        if not path.is_file():
            return None
        return T.read_json(path)
    if kind == "json_or_path":
        path = out / (target + ".json")
        if path.is_file():
            payload = T.read_json(path)
            return payload if payload is not None else {"path": str(path)}
        return None
    return None


# ---------------------------------------------------------------- report ---

def _report(analysis, references):
    draft = analysis.draft
    language = analysis.language
    lines = []
    lines.append(u"# 引言与相关工作：生成报告" if language == "zh"
                 else "# Introduction and related work: run report")
    lines.append("")
    lines.append("| | |")
    lines.append("|---|---|")
    lines.append("| case | `%s` |" % analysis.case.case_id)
    lines.append("| status | **%s** |" % analysis.status)
    lines.append("| language | %s |" % language)
    lines.append("| citation style | %s (from %s) |" % (analysis.style_id, analysis.style_source))
    if analysis.structure is not None:
        doc = analysis.structure.doc
        lines.append("| material | `%s` (%s, %d chars) |" % (
            doc.name, doc.source_format or "text", len(doc.text)))
        lines.append("| sections | %d (%s) |" % (
            len(analysis.structure.sections),
            u"结构化" if analysis.structure.structured else u"未识别"))
        lines.append("| reference entries | %d |" % len(analysis.structure.reference_entries))
    stats = draft.stats() if draft else {}
    lines.append("| works / groups / gaps | %d / %d / %d |" % (
        len(analysis.library.works), len(analysis.groups), len(analysis.gaps)))
    lines.append("| drafted sentences | %d (composed %d, reused %d, quoted %d) |" % (
        stats.get("sentences", 0), stats.get("composed", 0), stats.get("reused", 0),
        stats.get("quote", 0)))
    lines.append("| contributions | %d |" % len(analysis.contributions))
    lines.append("")
    if analysis.status_reasons:
        lines.append(u"## 状态说明" if language == "zh" else "## Why the status is not `ok`")
        for reason in analysis.status_reasons:
            lines.append("- %s" % reason)
        lines.append("")

    lines.append(u"## 四个部分如何承接" if language == "zh"
                 else "## How the four parts hang together")
    if language == "zh":
        lines.append("1. **研究背景**：直接取自本文对问题约束的陈述，每条都带来源块号。")
        lines.append("2. **相关工作**：按%s分组，每组用同一组维度比较，组内工作来自本文自己的引用句。"
                     % (u"、".join(g.label for g in analysis.groups) or u"方法路线"))
        lines.append("3. **研究空白**：由已引文献的共同局限/未覆盖场景/冲突结论推出，逐条给出依据。")
        lines.append("4. **本文贡献**：来自本文自己的贡献句，压缩后与图表、指标或实验段落绑定。")
    else:
        lines.append("1. **Research background** -- taken from the paper's own statements of "
                     "the constraint, each with its source block.")
        lines.append("2. **Related work** -- %d group(s) (%s), compared on the same "
                     "dimensions, each work described by the paper's own citing sentence."
                     % (len(analysis.groups), ", ".join(g.label for g in analysis.groups)))
        lines.append("3. **Research gap** -- derived from a repeated limitation, an "
                     "uncovered setting or conflicting results, with the evidence quoted.")
        lines.append("4. **Contributions** -- the paper's own contribution sentences, "
                     "compressed and bound to a figure, table, metric or experiment.")
    lines.append("")

    lines.append(u"## 贡献与证据对照" if language == "zh" else "## Contribution to evidence")
    if language == "zh":
        lines.append("| # | 贡献 | 证据 | 类型 | 来源块 |")
    else:
        lines.append("| # | Contribution | Evidence | Kind | Source block |")
    lines.append("|" + "---|" * 5)
    for item in analysis.contributions:
        evidence = item.get("evidence") or []
        ids = ", ".join(str(e.get("id")) for e in evidence) or u"（无）"
        kinds = ", ".join(sorted(set(str(e.get("kind")) for e in evidence))) or "-"
        blocks = ", ".join(sorted(set(str((e.get("source") or {}).get("block_id"))
                                     for e in evidence))) or "-"
        text = re.sub(r"\s+", " ", item.get("text", ""))[:110]
        lines.append("| %d | %s | %s | %s | %s |" % (item["index"], text, ids, kinds, blocks))
    if not analysis.contributions:
        lines.append(u"| - | 没有可绑定的贡献条目 | - | - | - |"
                     if language == "zh" else "| - | no contribution could be bound | - | - | - |")
    lines.append("")

    lines.append(u"## 引用覆盖" if language == "zh" else "## Citation coverage")
    classes = {}
    for work in analysis.library.works:
        for label in work.classes:
            classes[label] = classes.get(label, 0) + 1
    if classes:
        lines.append(u"| 类别 | 数量 |" if language == "zh" else "| Class | Works |")
        lines.append("|---|---|")
        for label, count in sorted(classes.items()):
            lines.append("| %s | %d |" % (label, count))
        lines.append("")
    uncited = [w for w in analysis.library.works if not w.number]
    if uncited:
        lines.append((u"%d 条文献未被本稿引用（见 `citation_coverage.csv`）：%s"
                      if language == "zh" else
                      "%d work(s) are not cited by this draft (see `citation_coverage.csv`): %s")
                     % (len(uncited), ", ".join(w.label() for w in uncited[:12])))
        lines.append("")

    lines.append(u"## 参考文献（%d 条，%s）" % (len(references), analysis.style_id)
                 if language == "zh" else
                 "## References (%d entries, %s)" % (len(references), analysis.style_id))
    lines.append("")
    for entry in references[:8]:
        lines.append("- %s" % entry["text"])
    if len(references) > 8:
        lines.append(u"- …（共 %d 条，完整列表见 references.md）" % len(references)
                     if language == "zh" else
                     "- ... (%d entries in total, see references.md)" % len(references))
    lines.append("")
    lines.append(u"## 未知与待人工确认" if language == "zh"
                 else "## Open questions for the author")
    uncertainty = _uncertainty(analysis)
    if not uncertainty["items"]:
        lines.append(u"- 无。" if language == "zh" else "- none")
    else:
        for item in uncertainty["items"][:20]:
            detail = item.get("detail")
            if isinstance(detail, dict):
                detail = json.dumps(detail, ensure_ascii=False)
            label = item.get("work") or item.get("claim") or item.get("gap") or ""
            lines.append("- `%s` %s%s" % (item["kind"], (label + ": ") if label else "",
                                          str(detail)[:220]))
    return "\n".join(lines) + "\n"

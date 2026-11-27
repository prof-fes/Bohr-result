"""The two comparable artefacts: the paper card and the knowledge points.

A card field is present even when the paper does not answer it.  "not_reported"
plus a gap record (what was searched, where a human should look) is a finding;
silence would be a hole.  The same holds for knowledge points: a term defined
twice with different meanings is reported as a conflict instead of being merged
into a confident single line.
"""

from __future__ import annotations

import re

from . import extract as X
from . import model as M

CARD_SPEC = [
    # id, label, cue slot, preferred roles (priority order), list?
    ("research_question", "研究问题 / 目标", "purpose",
     ("abstract", "introduction", "front_matter"), False),
    ("gap", "前人不足 / 动机", "purpose",
     ("introduction", "related_work", "abstract"), False),
    ("contributions", "主要贡献", None,
     ("introduction", "abstract", "conclusion"), True),
    ("data", "数据 / 实验对象", "data",
     ("experiments", "method", "results"), True),
    ("method", "方法 / 模型", "method",
     ("method", "abstract", "introduction", "experiments"), False),
    ("conditions", "成立条件 / 前提", "conditions",
     ("method", "experiments", "results", "limitations"), True),
    ("findings", "主要发现", "result",
     ("results", "abstract", "conclusion", "experiments"), True),
    ("conclusion", "结论", "conclusion",
     ("conclusion", "discussion"), False),
    ("limitations", "局限", "limitation",
     ("limitations", "discussion", "conclusion"), True),
    ("future_work", "后续工作", "future_work",
     ("conclusion", "limitations", "discussion"), True),
    ("baselines", "对照 / 基线", None,
     ("experiments", "results"), True),
    ("reproducibility", "可复现性（代码/数据）", None,
     ("experiments", "appendix", "conclusion", "method"), True),
]

# fields whose evidence is usually a hedge, so they are reported `weak` unless
# the cue stack is strong: a "condition" taken from the wrong sentence is worse
# than an admitted gap
WEAK_UNLESS_STRONG = {"conditions", "baselines", "reproducibility", "gap", "limitations"}
# fields that must be stated in the text, never inferred from a section's position
STATED_ONLY = {"research_question", "gap", "limitations", "conditions"}

GAP_HINTS = {
    "research_question": "abstract and the first paragraphs of the introduction",
    "gap": "the last paragraph of the introduction, or related work's closing paragraph",
    "contributions": "the contribution bullet list in the introduction",
    "data": "experimental setup / dataset subsection, or a data table",
    "method": "the method or approach section's opening paragraph",
    "conditions": "setup/hyper-parameter paragraphs and the assumptions stated before a claim",
    "findings": "the results section and the abstract's claim sentence",
    "conclusion": "the conclusion section's first paragraph",
    "limitations": "a limitations section, or the discussion/ethics statement",
    "future_work": "the conclusion's final paragraph",
    "baselines": "the results tables' first column and the comparison paragraph",
    "reproducibility": "an artifact/code-availability statement, footnote or appendix URL",
}

_VENUE = re.compile(
    r"\b(NeurIPS|NIPS|ICML|ICLR|ACL|EMNLP|NAACL|COLING|CVPR|ICCV|ECCV|AAAI|IJCAI|"
    r"SIGIR|KDD|WWW|SIGMOD|VLDB|ICDE|Nature|Science|Cell|JMLR|TACL|TPAMI|ICRA|IROS|"
    r"CHI|UIST|NeurIPS\s+Workshop)\b")
_ARXIV = re.compile(r"arXiv:\s?(\d{4}\.\d{4,5})(v\d+)?")
_YEAR = re.compile(r"\b(19|20)(\d{2})\b")


def _claim(text, anchors, confidence, source="machine", kind=None):
    return {"text": text, "evidence": anchors[:2], "confidence": confidence,
            "source": source, "kind": kind}


def _dedupe_claims(claims):
    """The same sentence cited twice is one claim, not two."""
    out, seen = [], set()
    for c in claims:
        key = (M.squash(c["text"])[:160],
               tuple((a.get("block_id"), tuple(a.get("span") or ()))
                     for a in c.get("evidence") or []))
        if key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out


def _entities(sentences):
    datasets, metrics, hps, numbers = [], [], [], []
    for sent in sentences:
        for m in M.DATASET_RE.finditer(sent["text"]):
            datasets.append(m.group(0))
        for m in M.METRIC_RE.finditer(sent["text"]):
            metrics.append(m.group(0))
        for m in M.HP_RE.finditer(sent["text"]):
            hps.append(m.group(0))
    def uniq(xs):
        seen, out = set(), []
        for x in xs:
            k = M.norm_key(x)
            if k and k not in seen:
                seen.add(k)
                out.append(x)
        return out
    return {"datasets": uniq(datasets)[:12], "metrics": uniq(metrics)[:12],
            "hyperparameters": uniq(hps)[:12]}


def _section_slot_pool(paper_sections, roles, slot):
    """The value a section of that role already holds for this slot.

    Reusing the per-section note keeps the card and the section notes saying the
    same thing, and it inherits the role-default fallback (a conclusion's opening
    claim) that a pure cue search would miss.
    """
    out = []
    for sec in paper_sections or []:
        if sec.get("role") not in roles or not sec.get("include_in_notes"):
            continue
        val = (sec.get("notes") or {}).get(slot)
        if not isinstance(val, dict) or not (val.get("text") or "").strip():
            continue
        ev = [a for a in (val.get("evidence") or []) if isinstance(a, dict)]
        out.append({"text": val["text"], "anchor": ev[0] if ev else None,
                    "kind": val.get("kind"), "confidence": val.get("confidence"),
                    "page": (ev[0] or {}).get("page") if ev else None,
                    "score": 2.0 if val.get("confidence") == "supported" else 0.5})
    out.sort(key=lambda c: -(c.get("score") or 0.0))
    return [c for c in out if c.get("anchor")]


def build_card(papers, block_index, sentences, paper_sections):
    """papers: {title, authors, front_matter}.  sentences: tagged global pool."""
    by_role = {}
    for sent in sentences:
        by_role.setdefault(sent.get("_section_role"), []).append(sent)

    fields = {}
    for fid, label, slot, roles, is_list in CARD_SPEC:
        pool = [s for s in sentences if s.get("_section_role") in roles] or sentences
        claims = []
        if fid == "contributions":
            cands = [c for c in X.key_point_candidates(pool, "introduction", limit=16)
                     if c["kind"] == "contribution"
                     or M.cue_score(c["text"], M.CONTRIB_CUES) >= 0.6]
            claims = [_claim(c["text"], [c["anchor"]], "supported", kind=c["kind"])
                      for c in cands[:3]]
        elif fid == "baselines":
            cands = [c for c in X.key_point_candidates(pool, "experiments", limit=24)
                     if M.cue_score(c["text"], M.BASELINE_CUES) >= 0.9]
            claims = [_claim(c["text"], [c["anchor"]], "weak", kind="baseline")
                      for c in cands[:3]]
        elif fid == "reproducibility":
            cands = [c for c in X.key_point_candidates(pool, "experiments", limit=24)
                     if M.cue_score(c["text"], M.REPRO_CUES) >= 0.9]
            claims = [_claim(c["text"], [c["anchor"]], "supported", kind="artifact")
                      for c in cands[:2]]
        elif fid == "gap":
            cands = [c for c in X.slot_candidates(pool, "purpose", "introduction", keep=8)
                     if re.search(r"\b(?:however|but|yet|limitation|difficult|challeng|"
                                  r"lack|insufficient|expensive|inefficient)", c["text"], re.I)
                     or re.search(r"然而|但是|不足|难以|缺乏|瓶颈", c["text"])]
            claims = [_claim(c["text"], [c["anchor"]], "weak", kind="gap")
                      for c in cands[:2]]
        else:
            cands = []
            if slot:
                # 1. the notes of the sections whose role this field belongs to
                for role in roles:
                    cands.extend(_section_slot_pool(paper_sections, {role}, slot))
                # 2. otherwise the whole tagged pool
                if not cands:
                    role_hint = roles[0] if roles else "unknown"
                    cands = X.slot_candidates(pool, slot, role_hint, keep=4)
                if slot == "limitation" and not cands:
                    cands = [c for c in X.limitation_candidates(pool, keep=4)
                             if c["kind"] == "limitation"]
                if slot == "future_work" and not cands:
                    cands = [c for c in X.limitation_candidates(pool, keep=6)
                             if c["kind"] == "future_work"]
            if fid in STATED_ONLY:
                # a research question or a limitation has to be *said*; a
                # positional guess would turn the paper's opening sentence into
                # a claim it never makes
                cands = [c for c in cands if c.get("kind") != "role-default"]
            if is_list:
                # same ordering as the one-line fields, so the abstract's
                # statement leads and a detail from an appendix trails
                cands = sorted(cands, key=lambda c: (
                    1 if c.get("kind") == "role-default" else 0,
                    0 if c.get("confidence") == "supported" else 1,
                    c.get("page") or 99))
                ordered = cands[:3]
            else:
                # one-line fields read best from the earliest page that states
                # them: the abstract states what the paper is, a subsection
                # states a detail
                cands = sorted(cands, key=lambda c: (
                    1 if c.get("kind") == "role-default" else 0,
                    0 if c.get("confidence") == "supported" else 1,
                    c.get("page") or 99))
                ordered = cands[:1]
            for c in ordered:
                conf = c.get("confidence") or "weak"
                if fid in WEAK_UNLESS_STRONG and c.get("kind") == "role-default":
                    conf = "weak"
                claims.append(_claim(c["text"], [c["anchor"]], conf, kind=c.get("kind")))

        status = "not_reported"
        if claims:
            strong = [c for c in claims if c["confidence"] == "supported"]
            status = "supported" if strong else "weak"
        claims = _dedupe_claims(claims)
        if not claims:
            status = "not_reported"
        fields[fid] = {
            "id": fid,
            "label": label,
            "claims": claims,
            "entities": _entities(pool) if fid in ("data", "method", "findings") else None,
            "status": status,
            "gap": None if claims else {
                "reason": "no sentence in the searched sections carries this move",
                "where_to_look": GAP_HINTS.get(fid, "the section this field usually lives in"),
                "searched_roles": sorted(r for r in roles),
            },
        }

    # meta: venue / year / arXiv, each anchored to the block it was read from
    meta = _front_meta(papers.get("front_matter") or {}, block_index, paper_sections)
    card = {
        "fields": fields,
        "meta": meta,
        "compare_row": {fid: (fields[fid]["claims"][0]["text"] if fields[fid]["claims"] else None)
                        for fid in fields},
        "not_reported": [fid for fid in fields if fields[fid]["status"] == "not_reported"],
        "weak": [fid for fid in fields if fields[fid]["status"] == "weak"],
    }
    card["paper_type"] = _paper_type(fields, papers.get("title") or "")
    return card


def _front_meta(front, block_index, sections):
    """Find venue and year in the front matter, keeping the anchor."""
    out = {"venue": None, "year": None, "arxiv": None, "anchors": []}
    blocks = []
    for sec in sections:
        if sec.get("role") != "front_matter":
            continue
        for bid in sec.get("block_ids") or []:
            b = block_index.get(bid)
            if b:
                blocks.append(b)
    for b in blocks[:8]:
        text = b["text"]
        if not out["arxiv"]:
            m = _ARXIV.search(text)
            if m:
                out["arxiv"] = m.group(1)
                out["anchors"].append({"page": b["page"], "block_id": b["id"],
                                       "bbox": b.get("bbox"), "quote": m.group(0)})
        if not out["venue"]:
            m = _VENUE.search(text)
            if m:
                out["venue"] = m.group(1)
                out["anchors"].append({"page": b["page"], "block_id": b["id"],
                                       "bbox": b.get("bbox"), "quote": m.group(0)})
        if not out["year"]:
            years = [y.group(0) for y in _YEAR.finditer(text)]
            if years:
                out["year"] = years[-1]
                out["anchors"].append({"page": b["page"], "block_id": b["id"],
                                       "bbox": b.get("bbox"), "quote": years[-1]})
    return out


def _paper_type(fields, title):
    t = (title or "").lower()
    if re.search(r"\bsurvey\b|\breview\b|综述", t):
        return {"value": "review", "source": "title", "confidence": "weak"}
    if re.search(r"\bbenchmark\b|数据集", t):
        return {"value": "benchmark", "source": "title", "confidence": "weak"}
    has_exp = fields["findings"]["status"] != "not_reported"
    has_method = fields["method"]["status"] != "not_reported"
    if has_exp and has_method:
        return {"value": "empirical", "source": "structure", "confidence": "supported"}
    if has_method:
        return {"value": "method", "source": "structure", "confidence": "weak"}
    return {"value": "unknown", "source": "structure", "confidence": "weak"}


# ---------------------------------------------------------------------------
# knowledge points
# ---------------------------------------------------------------------------

KP_SOURCES = [
    ("abbreviation", "abbr"),
    ("concept", "definition"),
    ("dataset", "dataset"),
    ("metric", "metric"),
    ("method", "method"),
    ("variable", "variable"),
    ("constraint", "condition"),
]

_METHOD_NAME = re.compile(
    r"\bwe (?:propose|present|introduce|develop|design|call)\s+(?:a |an |the )?"
    r"([A-Z][A-Za-z0-9\-]+(?:\s+[A-Z][A-Za-z0-9\-]+){0,3})\b")
_NAMED = re.compile(r"\b(?:called|named|termed|referred to as)\s+[\"“]?([A-Z][A-Za-z0-9\-]{2,30})")


_KP_STOPWORDS = {
    "we", "it", "this", "that", "these", "those", "they", "he", "she", "there",
    "which", "who", "what", "one", "also", "however", "thus", "and", "but",
    "or", "if", "as", "such", "here", "now", "then", "so", "its", "their",
    "our", "his", "her", "you", "i", "us", "them", "the", "a", "an",
}


def _trim_term(term):
    """'a reading anchor' -> 'reading anchor'; 'the Transformer' -> 'Transformer'."""
    t = M.norm(term)
    t = re.sub(r"^(?:a|an|the)\s+", "", t, flags=re.I)
    t = re.sub(r"^(?:一个|一种|该|这个|那个)\s*", "", t)
    return t.strip(" .,:;\"'")


def _kp_add(store, term, type_, definition, anchor, section_id, aliases=None,
            abbreviation=None, status="supported"):
    term = _trim_term(term)
    key = M.norm_key(term)
    if not key or len(key) < 2:
        return
    if key in _KP_STOPWORDS:
        return
    entry = store.get(key)
    if entry is None:
        store[key] = {
            "kp_id": None,
            "key": key,
            "type": type_,
            "term": M.norm(term),
            "aliases": list(aliases or []),
            "abbreviation": abbreviation,
            "definition": M.norm(definition) if definition else None,
            "anchors": [anchor] if anchor else [],
            "section_id": section_id,
            "first_page": (anchor or {}).get("page"),
            "status": status,
            "conflicts": [],
        }
        return
    e = entry
    for a in aliases or []:
        if a and M.norm_key(a) != key and a not in e["aliases"]:
            e["aliases"].append(a)
    if abbreviation and not e["abbreviation"]:
        e["abbreviation"] = abbreviation
    if anchor and anchor not in e["anchors"]:
        e["anchors"].append(anchor)
    if definition:
        d = M.norm(definition)
        if not e["definition"]:
            e["definition"] = d
        elif M.jaccard(d, e["definition"]) < 0.5 and len(d) > 15:
            e["conflicts"].append({"definition": d, "anchor": anchor,
                                   "note": "second, different definition of the same term"})
    if type_ != "concept" and e["type"] == "concept":
        e["type"] = type_          # a concrete type beats a generic one


def _scan_abbreviations(text, anchor, section_id, store):
    for m in M._ABBR_A.finditer(text):
        full, abbr = M.norm(m.group(1)), m.group(2)
        _kp_add(store, abbr, "abbreviation", full, anchor, section_id,
                aliases=[full], abbreviation=abbr)
    for m in M._ABBR_B.finditer(text):
        abbr, full = m.group(1), M.norm(m.group(2))
        if len(full.split()) < 1 or full.strip().lower() == abbr.lower():
            continue
        _kp_add(store, abbr, "abbreviation", full, anchor, section_id,
                aliases=[full], abbreviation=abbr)
    for m in M._ABBR_CN.finditer(text):
        full, abbr = M.norm(m.group(1)), m.group(2)
        _kp_add(store, abbr, "abbreviation", full, anchor, section_id,
                aliases=[full], abbreviation=abbr)


def _scan_definitions(text, anchor, section_id, store):
    for pat in M._DEF_EN:
        for m in pat.finditer(text):
            groups = [M.norm(g) for g in m.groups() if g]
            if len(groups) < 2:
                continue
            term, definition = groups[0], groups[1]
            if len(term) > 60 or len(definition) < 8:
                continue
            _kp_add(store, term, "concept", definition, anchor, section_id)
    for pat in M._DEF_CN:
        for m in pat.finditer(text):
            term, definition = M.norm(m.group(1)), M.norm(m.group(2))
            if 2 <= len(term) <= 24 and len(definition) >= 4:
                _kp_add(store, term, "concept", definition, anchor, section_id)


def _scan_entities(text, anchor, section_id, store):
    for m in M.DATASET_RE.finditer(text):
        _kp_add(store, m.group(0), "dataset", None, anchor, section_id)
    for m in M.METRIC_RE.finditer(text):
        _kp_add(store, m.group(0), "metric", None, anchor, section_id)
    for m in _METHOD_NAME.finditer(text):
        _kp_add(store, m.group(1), "method", None, anchor, section_id)
    for m in _NAMED.finditer(text):
        _kp_add(store, m.group(1), "method", None, anchor, section_id)
    for m in M._CN_DATASET_RE.finditer(text):
        _kp_add(store, M.norm(m.group(1)), "dataset", None, anchor, section_id)


def _scan_variables(text, anchor, section_id, store):
    for m in M._VAR_WHERE.finditer(text):
        sym, meaning = M.norm(m.group(1)), M.norm(m.group(2))
        if len(sym) > 20 or len(meaning) < 4:
            continue
        _kp_add(store, sym, "variable", meaning, anchor, section_id)


def build_knowledge_points(sections, block_index):
    store = {}
    for sec in sections:
        if not sec.get("include_in_notes"):
            continue
        for bid in sec.get("subtree_block_ids") or []:
            block = block_index.get(bid)
            if not block:
                continue
            text = block.get("text") or ""
            # one anchor per block: the block itself, not every sentence, because
            # a knowledge point is a definition, not a claim about a result
            anchor = {"page": block["page"], "block_id": block["id"],
                      "bbox": block.get("bbox"), "quote": text[:240]}
            _scan_abbreviations(text, anchor, sec["section_id"], store)
            _scan_definitions(text, anchor, sec["section_id"], store)
            _scan_entities(text, anchor, sec["section_id"], store)
            _scan_variables(text, anchor, sec["section_id"], store)

    points = list(store.values())
    # A term that only ever appears once and has no definition is noise, unless
    # it is a dataset or metric (those are worth listing on their own).
    kept = []
    for p in points:
        if p["type"] in ("dataset", "metric", "abbreviation"):
            kept.append(p)
        elif p["definition"]:
            kept.append(p)
        elif p["type"] == "method" and len(p["term"]) >= 3:
            kept.append(p)
    kept.sort(key=lambda p: (p["first_page"] or 0, p["type"], p["term"].lower()))
    for i, p in enumerate(kept, 1):
        p["kp_id"] = f"kp{i:03d}"
        p["search_terms"] = sorted({M.norm_key(t) for t in
                                    [p["term"], p["abbreviation"]] + p["aliases"]
                                    if t and M.norm_key(t)})
        if p["conflicts"]:
            p["status"] = "conflict"
    return kept


def gaps_from(card, knowledge_points, sections, coverage):
    """Every hole, stated once, in one list a reviewer can work through."""
    gaps = []
    for fid, field in card["fields"].items():
        if field["status"] == "not_reported":
            gaps.append({"kind": "card_field", "field": f"paper_card.{fid}",
                         "reason": field["gap"]["reason"],
                         "where_to_look": field["gap"]["where_to_look"],
                         "machine_can_judge": True})
    for sec in sections:
        if not sec.get("include_in_notes"):
            continue
        if sec.get("role") == "unknown":
            gaps.append({"kind": "section_role", "field": f"sections.{sec['section_id']}.role",
                         "reason": "heading text matched no known role and the body cues were weak",
                         "where_to_look": f"read the heading at {sec['heading_block_id']} "
                                          f"(p{sec['anchor']['page'] if sec.get('anchor') else '?'})",
                         "machine_can_judge": False})
    for sid, info in (coverage or {}).items():
        if info.get("slots_missing"):
            gaps.append({"kind": "section_slot", "field": f"sections.{sid}",
                         "reason": "no sentence reached the cue threshold for: "
                                   + ", ".join(info["slots_missing"]),
                         "where_to_look": f"read section {sid} on p{info.get('page_range')}",
                         "machine_can_judge": False})
    if not knowledge_points:
        gaps.append({"kind": "knowledge_points", "field": "knowledge_points",
                     "reason": "no definition, abbreviation, dataset or metric pattern matched",
                     "where_to_look": "the method section's notation paragraph",
                     "machine_can_judge": False})
    conflicts = [p["term"] for p in knowledge_points if p.get("conflicts")]
    if conflicts:
        gaps.append({"kind": "conflict", "field": "knowledge_points",
                     "reason": "the same term is defined twice, differently: "
                               + ", ".join(conflicts[:5]),
                     "where_to_look": "both anchors on the conflicting entries",
                     "machine_can_judge": False})
    return gaps

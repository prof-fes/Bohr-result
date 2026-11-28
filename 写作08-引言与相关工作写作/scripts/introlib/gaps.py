"""Derive the research gap from the cited literature, and bind it to the paper's work.

A gap is only respectable if it is *derived*: two or more works must be on record
naming the same limitation, or the settings the paper targets must be missing from
everything it cites, or two cited works must disagree.  Every derivation here
therefore carries the works it came from and the verbatim sentences that prove
it, and a gap with fewer than two works is not emitted at all -- that case is
reported as ``insufficient_basis`` instead, because "no one has studied X" needs
the same standard of proof as any other claim.

The second half of each gap is the *fill*: which of the paper's own claims
answers it, and which figure, table or metric backs that claim.  A gap whose fill
cannot be found is kept and marked ``unaddressed`` -- the introduction must not
say the paper closes a gap the paper never mentions.
"""

from __future__ import annotations

import re

from . import axes
from . import cues
from . import sections as sections_mod
from . import textutil as T

GAP_LABELS_ZH = {
    "shared_limitation": "共同局限",
    "uncovered_setting": "未覆盖场景",
    "conflicting_results": "结论冲突",
    "efficiency": "效率约束",
    "insufficient_basis": "证据不足",
}
GAP_LABELS_EN = {
    "shared_limitation": "shared limitation",
    "uncovered_setting": "uncovered setting",
    "conflicting_results": "conflicting results",
    "efficiency": "efficiency constraint",
    "insufficient_basis": "insufficient basis",
}

PROBLEM_LABELS_ZH = {
    "efficiency": "计算与存储效率", "long-context": "长距离依赖建模",
    "low-resource": "低资源与小样本条件", "robustness": "鲁棒性与分布偏移",
    "interpretability": "可解释性", "generalisation": "泛化能力",
    "multimodal": "多模态输入", "structure": "结构信息利用",
    "training-stability": "训练稳定性",
}
PROBLEM_LABELS_EN = {
    "efficiency": "compute and memory efficiency", "long-context": "long-range dependency modelling",
    "low-resource": "low-resource and few-shot conditions", "robustness": "robustness under distribution shift",
    "interpretability": "interpretability", "generalisation": "generalisation to unseen settings",
    "multimodal": "multimodal input", "structure": "structural information",
    "training-stability": "training stability",
}


class Gap(object):
    def __init__(self, gap_id, kind, language="en"):
        self.gap_id = gap_id
        self.kind = kind
        self.language = language
        self.works = []
        self.quotes = []          # [{"work_id","doc_id","block_id","sentence"}]
        self.shared = {}          # {"kind": ..., "detail": ...}
        self.fill = None          # {"claim_id","text","evidence":[...]}
        self.strength = 0
        self.notes = []
        self.group_id = ""

    @property
    def label(self):
        table = GAP_LABELS_ZH if self.language == "zh" else GAP_LABELS_EN
        return table.get(self.kind, self.kind)

    def to_dict(self):
        return {
            "gap_id": self.gap_id, "kind": self.kind, "label": self.label,
            "group_id": self.group_id, "works": self.works,
            "quotes": self.quotes, "shared": self.shared,
            "strength": self.strength, "fill": self.fill,
            "addressed": bool(self.fill),
            "notes": self.notes,
        }


#: sentences that are not evidence of anything: acknowledgements, funding lines,
#: and table rows that survived PDF extraction as text.
NOT_EVIDENCE_RE = re.compile(
    r"(?:grateful|thank|acknowledg|funding|grant|supported by|corresponding author|"
    r"equal contribution|致谢|感谢|基金|通讯作者|同等贡献)", re.I)


def _is_evidence_sentence(text):
    text = text or ""
    if len(text) < 30:
        return False
    if NOT_EVIDENCE_RE.search(text):
        return False
    if text.count("[") != text.count("]"):
        return False
    digits = len(re.findall(r"\d", text))
    if digits >= 6 or (len(text) > 0 and digits / float(len(text)) > 0.12):
        return False
    return True


def _add_quote(gap, mention, work_id, note=""):
    if mention is None:
        return
    sentence = re.sub(r"\s+", " ", mention.sentence or "").strip()
    if not _is_evidence_sentence(sentence):
        return
    quote = _quote_of(mention, work_id)
    if note:
        quote["note"] = note
    gap.quotes.append(quote)


def _quote_of(mention, work_id):
    if mention is None:
        return None
    return {
        "work_id": work_id, "doc_id": mention.doc_id, "block_id": mention.block_id,
        "sentence": re.sub(r"\s+", " ", mention.sentence or "").strip()[:400],
        "span": [mention.start, mention.end],
    }


def derive(structure, library, groups, claims, language="en", max_gaps=4):
    """Return the ordered list of gaps, strongest first."""
    gaps = []
    own_claims = [c for c in claims if c.bound]
    stated = _stated_limitations(structure, library)
    emitted = set()
    for group in groups:
        group_kinds = set()
        # -- 0. the author's own sentence about the group's shared limit ----
        best_statement = _best_stated_for_group(stated, group)
        if best_statement is not None:
            gap = Gap("GAP%d" % (len(gaps) + 1), "shared_limitation", language)
            gap.group_id = group.gid
            gap.works = [work.work_id for work in best_statement["works"]]
            for work in best_statement["works"]:
                _add_quote(gap, work.best_sentence(), work.work_id)
            gap.quotes.append({
                "work_id": gap.works[0], "doc_id": best_statement["doc_id"],
                "block_id": best_statement["block_id"],
                "sentence": best_statement["sentence"],
                "note": "the paper's own statement of this limitation",
            })
            gap.shared = {"kind": best_statement.get("kind") or "scope",
                          "count": len(gap.works),
                          "detail": _limitation_detail(best_statement.get("kind") or "scope",
                                                       language),
                          "stated_by_author": True}
            gap.strength = len(gap.works) * 2 + 1
            gap.fill = _find_fill(own_claims, [best_statement.get("kind") or "scope"],
                                  gap.works, language)
            if (gap.kind, gap.shared.get("detail")) not in emitted:
                if not gap.quotes:
                    structure.notes.append(
                        "dropped a shared-limitation gap for %s: the source sentence was "
                        "not usable as verbatim evidence" % group.gid)
                else:
                    emitted.add((gap.kind, gap.shared.get("detail")))
                    group_kinds.add(gap.kind)
                    gaps.append(gap)

        # -- 1. a limitation two or more works admit -----------------------
        if best_statement is None:
            for shared in group.shared_limitations:
                kind = shared["kind"]
                works = [library.by_id[wid] for wid in shared["works"] if wid in library.by_id]
                if len(works) < 2:
                    continue
                gap = Gap("GAP%d" % (len(gaps) + 1), "shared_limitation", language)
                gap.group_id = group.gid
                gap.works = [w.work_id for w in works]
                for work in works:
                    _add_quote(gap, work.limitation_sentence() or work.best_sentence(),
                               work.work_id)
                gap.shared = {"kind": kind, "count": len(works),
                              "detail": _limitation_detail(kind, language)}
                gap.strength = len(works) * 2
                gap.fill = _find_fill(own_claims, [kind], [w.work_id for w in works], language)
                key = (gap.kind, gap.shared.get("detail"))
                if key in emitted:
                    continue
                if not gap.quotes:
                    structure.notes.append(
                        "dropped a shared-limitation gap for %s: no usable verbatim "
                        "evidence survived the filters" % group.gid)
                    continue
                emitted.add(key)
                group_kinds.add(gap.kind)
                gaps.append(gap)

        # -- 2. a setting the cited works do not cover ---------------------
        # only when this group has not already contributed a shared limitation:
        # two gaps about the same group read as repetition, not as evidence
        if not group_kinds:
            gap = _uncovered_setting(structure, library, group, own_claims, language,
                                     len(gaps) + 1)
            if gap is not None:
                key = (gap.kind, gap.shared.get("detail"))
                if key not in emitted:
                    emitted.add(key)
                    gaps.append(gap)

    # -- 3. two works reporting opposite results on the same metric --------
    for gap in _conflicting_results(library, own_claims, language, len(gaps) + 1):
        gaps.append(gap)

    gaps.sort(key=lambda g: (-g.strength, g.gap_id))
    for index, gap in enumerate(gaps, 1):
        gap.gap_id = "GAP%d" % index
        if gap.fill is None:
            gap.notes.append("no bound claim in the paper answers this gap; it is reported "
                             "as an open gap, not as something this paper solves")
    if not gaps:
        research_focus, focus_block = _research_focus(structure, language)
        if research_focus:
            gap = Gap("GAP1", "insufficient_basis", language)
            gap.shared = {"kind": "insufficient_basis", "detail": research_focus,
                          "count": 0}
            gap.notes.append("the cited works do not state a limitation twice, do not "
                             "disagree, and do not leave a setting uncovered; the gap "
                             "below is the paper's own problem statement, marked as "
                             "author judgement rather than derived from the literature")
            gap.fill = _find_fill(own_claims, [], [], language)
            gaps.append(gap)
    return gaps[:max_gaps]


def _stated_limitations(structure, library):
    """Limitation sentences the paper itself writes about two or more works.

    This is the strongest gap source available: the author has already said which
    of the cited works share a limit.  It is found by scanning the Related Work
    blocks for a sentence that carries a limitation cue *and* contains the citation
    of at least two works.
    """
    out = []
    by_block = {}
    for work in library.works:
        for mention in work.mentions:
            by_block.setdefault(mention.block_id, []).append((mention, work))
    for section in structure.sections:
        if section.role != "related":
            continue
        for block in section.blocks:
            if block.kind not in ("para", "list_item"):
                continue
            entries = by_block.get(block.id) or []
            if not entries:
                continue
            for sentence_span in _sentence_spans(block.text):
                start, end, sentence = sentence_span
                flags = cues.cue_map(sentence)
                if not flags["limitation"]:
                    continue
                works = []
                for mention, work in entries:
                    offset = (mention.start or 0) - (mention.sentence_start or 0)
                    marker_pos = (mention.start or 0) - (block.start or 0)
                    if start <= (mention.sentence_start or 0) - (block.start or 0) <= end:
                        if work.work_id not in [w.work_id for w in works]:
                            works.append(work)
                if len(works) < 2:
                    continue
                kinds = axes.limitation_kinds_of(sentence)
                out.append({
                    "doc_id": block.doc_id, "block_id": block.id,
                    "sentence": re.sub(r"\s+", " ", sentence).strip(),
                    "works": works, "kind": kinds[0] if kinds else "scope",
                    "section": section.title,
                })
    return out


def _sentence_spans(text):
    spans = []
    start = 0
    for match in re.finditer(u"(?<=[.!?\u3002\uff01\uff1f])\\s+", text or ""):
        spans.append((start, match.start(), text[start:match.start()]))
        start = match.end()
    if start < len(text or ""):
        spans.append((start, len(text), text[start:]))
    return spans


def _best_stated_for_group(stated, group):
    group_ids = set(group.ids())
    best, best_score = None, 0
    for item in stated:
        overlap = len(group_ids & set(w.work_id for w in item["works"]))
        if overlap < 2:
            continue
        score = overlap
        if score > best_score:
            best, best_score = item, score
    return best


def _limitation_detail(kind, language):
    table_zh = {
        "data-scale": "对标注数据规模与质量的依赖",
        "compute": "计算与存储开销",
        "latency": "推理延迟",
        "generalisation": "跨域泛化",
        "robustness": "对噪声与扰动的鲁棒性",
        "scope": "适用范围的限制",
        "interpretability": "可解释性",
        "long-context": "长序列建模",
    }
    table_en = {
        "data-scale": "dependence on the size and quality of labelled data",
        "compute": "compute and memory cost",
        "latency": "inference latency",
        "generalisation": "cross-domain generalisation",
        "robustness": "robustness to noise and perturbation",
        "scope": "a restricted scope of application",
        "interpretability": "interpretability",
        "long-context": "long-sequence modelling",
    }
    table = table_zh if language == "zh" else table_en
    return table.get(kind, kind)


def _find_fill(own_claims, kinds, avoid_works, language):
    """The bound claim that answers a gap, preferring a claim about the same kind."""
    best, best_score = None, 0.0
    for claim in own_claims:
        if claim.section_role not in ("abstract", "introduction", "conclusion", "method"):
            continue
        score = 0.0
        claim_kinds = axes.limitation_kinds_of(claim.text or "")
        score += 2.0 * len(set(claim_kinds) & set(kinds))
        if claim.kind == "contribution":
            score += 2.0
        elif claim.kind == "approach":
            score += 1.0
        elif claim.kind == "result":
            score += 0.5
        for item in claim.evidence:
            if item.get("kind") in ("figure", "table", "metric"):
                score += 1.0
                break
        if score > best_score:
            best, best_score = claim, score
    if best is None or best_score < 1.0:
        return None
    return {
        "claim_id": best.claim_id,
        "text": best.text,
        "evidence": best.evidence,
        "evidence_ids": [e.get("id") for e in best.evidence],
        "section_role": best.section_role,
    }


def _own_problem_families(structure, language):
    families = []
    for block in structure.blocks_of("abstract", "introduction"):
        if block.kind not in ("para", "list_item"):
            continue
        text = block.text
        if not re.search(r"\b(we|our)\b|本文|我们", text, re.I):
            continue
        for family in cues.families_in(text, cues.PROBLEM_FAMILIES):
            if family not in families:
                families.append(family)
    return families


def _uncovered_setting(structure, library, group, own_claims, language, index):
    own_families = _own_problem_families(structure, language)
    if not own_families:
        return None
    covered = set()
    for work in group.works:
        blob = " ".join([work.title or ""] + [m.sentence or "" for m in work.mentions])
        covered.update(cues.families_in(blob, cues.PROBLEM_FAMILIES))
    missing = [family for family in own_families if family not in covered]
    if not missing:
        return None
    works = [w for w in group.works if w.mentions]
    if len(works) < 2:
        return None
    gap = Gap("GAP%d" % index, "uncovered_setting", language)
    gap.group_id = group.gid
    gap.works = [w.work_id for w in works]
    for work in works[:4]:
        _add_quote(gap, work.best_sentence(), work.work_id)
    missing = missing[:2]
    detail_zh = "、".join(PROBLEM_LABELS_ZH.get(f, f) for f in missing)
    detail_en = ", ".join(PROBLEM_LABELS_EN.get(f, f) for f in missing)
    gap.shared = {"kind": "uncovered_setting",
                  "detail": detail_zh if language == "zh" else detail_en,
                  "families": missing,
                  "group_label": group.label, "count": len(works)}
    gap.strength = len(works) + 1
    gap.fill = _find_fill(own_claims, axes.limitation_kinds_of(gap.shared["detail"]),
                         gap.works, language)
    if group is not None and not group.uncovered:
        group.uncovered = missing
    return gap


NEGATIVE_RESULT = re.compile(
    r"(?:does not|do not|did not|fails? to|no (?:significant )?(?:improvement|gain|effect)|"
    r"degrad|worse|hurt|negative effect|反而|未能|未能提升|没有(?:明显)?提升|降低|恶化|"
    r"无明显|无显著)", re.I)


def _conflicting_results(library, own_claims, language, index):
    """Two cited works reporting opposite directions on the same metric/dataset."""
    buckets = {}
    for work in library.works:
        for mention in work.mentions:
            for metric in sections_mod.find_metrics(mention.sentence or ""):
                if not metric.get("dataset"):
                    continue
                key = (metric["metric_key"], metric["dataset"].lower())
                positive = bool(mention.flags and mention.flags.get("result"))
                negative = bool(NEGATIVE_RESULT.search(mention.sentence or ""))
                if not (positive or negative):
                    continue
                buckets.setdefault(key, []).append({
                    "work_id": work.work_id, "mention": mention,
                    "polarity": "negative" if negative else "positive",
                    "metric": metric,
                })
    out = []
    for key, entries in buckets.items():
        positives = [e for e in entries if e["polarity"] == "positive"]
        negatives = [e for e in entries if e["polarity"] == "negative"]
        if not positives or not negatives:
            continue
        if positives[0]["work_id"] == negatives[0]["work_id"]:
            continue
        gap = Gap("GAP%d" % index, "conflicting_results", language)
        gap.works = [positives[0]["work_id"], negatives[0]["work_id"]]
        gap.quotes = [_quote_of(positives[0]["mention"], positives[0]["work_id"]),
                      _quote_of(negatives[0]["mention"], negatives[0]["work_id"])]
        gap.quotes = [q for q in gap.quotes if q and _is_evidence_sentence(q.get("sentence"))]
        gap.shared = {"kind": "conflicting_results",
                      "detail": "%s on %s" % (key[0], key[1]),
                      "count": 2}
        gap.strength = 3
        gap.fill = _find_fill(own_claims, [], gap.works, language)
        out.append(gap)
    return out[:1]


def _research_focus(structure, language):
    """Fallback detail for a paper whose literature states no reusable limitation."""
    for block in structure.blocks_of("abstract", "introduction"):
        if block.kind not in ("para", "list_item"):
            continue
        sentences = re.split(u"(?<=[.!?\u3002\uff01\uff1f])\\s+", block.text)
        for sentence in sentences:
            flags = cues.cue_map(sentence)
            if flags["problem"] and len(sentence) > 40:
                return re.sub(r"\s+", " ", sentence).strip()[:300], block.id
    return "", ""

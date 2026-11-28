"""Group cited works by comparison axis, and fill the comparison matrix.

"分组而不是罗列" is a claim a reviewer can check mechanically: if the related-work
paragraphs are ordered by year, or if every paragraph holds exactly one work, the
section is a list; if each paragraph holds a group of works that share an axis
and differ on another, it is a comparison.  This module builds the groups that
make that check possible.

The axis comes from the source when the source has one.  A paper's own Related
Work subsections are the author's own grouping, and reusing them keeps the
rewrite faithful to the taxonomy the field already accepts.  When there are no
subsections, the works are clustered by the method family named in the sentence
that cites them.  A cluster of one is not a group -- it is folded into the
nearest group, because one work cannot be "compared".
"""

from __future__ import annotations

import re

from . import cues

GROUP_LABEL_ZH = {
    "recurrent": "循环神经网络方法",
    "convolutional": "卷积方法",
    "attention": "注意力机制方法",
    "graph": "图神经网络方法",
    "retrieval": "检索式方法",
    "generative": "生成式方法",
    "contrastive": "对比学习方法",
    "probabilistic": "概率建模方法",
    "reinforcement": "强化学习方法",
    "optimisation-based": "优化方法",
    "rule-based": "规则与模板方法",
    "classical-statistics": "统计学习方法",
    "transfer": "预训练与迁移方法",
    "other": "其他方法",
}
GROUP_LABEL_EN = {
    "recurrent": "recurrent approaches",
    "convolutional": "convolutional approaches",
    "attention": "attention-based approaches",
    "graph": "graph-based approaches",
    "retrieval": "retrieval-based approaches",
    "generative": "generative approaches",
    "contrastive": "contrastive approaches",
    "probabilistic": "probabilistic approaches",
    "reinforcement": "reinforcement-learning approaches",
    "optimisation-based": "optimisation-based approaches",
    "rule-based": "rule-based and template approaches",
    "classical-statistics": "classical statistical approaches",
    "transfer": "pre-training and transfer approaches",
    "other": "other approaches",
}


class Group(object):
    def __init__(self, gid, axis, label, key=""):
        self.gid = gid
        self.axis = axis            # method | problem | data | source
        self.label = label
        self.key = key
        self.works = []
        self.source_section = ""
        self.notes = []
        self.shared = {}            # {"kind": "shared-method", "value": "attention", "count": 3}
        self.contrast = ""
        self.shared_limitations = []  # [{"kind": ..., "works": [...]}]
        self.uncovered = []

    def ids(self):
        return [w.work_id for w in self.works]

    def to_dict(self):
        return {
            "group_id": self.gid, "axis": self.axis, "label": self.label,
            "source_section": self.source_section,
            "works": self.ids(), "work_labels": [w.label() for w in self.works],
            "consensus": self.shared, "contrast": self.contrast,
            "shared_limitations": self.shared_limitations,
            "uncovered": self.uncovered, "notes": self.notes,
        }


def _section_weights(structure):
    """Blocks that belong to a related-work narrative, by role."""
    weights = {}
    for section in structure.sections:
        for block in section.blocks:
            weights[block.id] = section.role
    return weights


def build(library, structure, language="en"):
    """Return the ordered list of groups.  Mutates ``work.group_id``."""
    role_of_block = _section_weights(structure)
    groups = []

    # -- 1. the source's own Related Work subsections ----------------------
    related_children = [s for s in structure.sections
                        if s.role == "related" and s.level >= 2 and len(s.blocks) >= 1]
    if len(related_children) >= 2:
        for section in related_children:
            block_ids = set(b.id for b in section.blocks)
            members = [w for w in library.works
                       if any(m.block_id in block_ids and m.kind in
                              ("numeric", "author-year", "surname")
                              for m in w.mentions)]
            if len(members) < 2:
                continue
            label = _clean_heading(section.title)
            group = Group("G%d" % (len(groups) + 1), "source", label)
            group.source_section = section.title
            group.works = members
            groups.append(group)
        if len(groups) >= 2:
            _finish(groups, library, language, axis="source")
            return groups

    # -- 2. cluster by method family --------------------------------------
    usable = [w for w in library.works if _usable_mentions(w)]
    if not usable:
        usable = list(library.works)
    by_family = {}
    for work in usable:
        family = _family_of(work)
        by_family.setdefault(family, []).append(work)
    # a family of one is not a comparison; fold it into the largest family that
    # shares its problem language, else into "other"
    big = [fam for fam, members in by_family.items() if len(members) >= 2 and fam != "other"]
    big.sort(key=lambda fam: -len(by_family[fam]))
    for family in big:
        group = Group("G%d" % (len(groups) + 1), "method",
                      _family_label(family, language), family)
        group.works = list(by_family[family])
        groups.append(group)
    leftovers = [w for fam, members in by_family.items() if fam not in big for w in members]
    for work in leftovers:
        target = _nearest_group(groups, work)
        if target is None:
            continue
        target.works.append(work)
        target.notes.append("%s folded in: no second work shares its method family"
                            % work.work_id)
    residual = [w for w in leftovers if not w.group_id]
    if residual and groups:
        # one work cannot be a group, and a residual group of one would make the
        # related-work paragraph a list again: attach it to the largest group and say
        # so, rather than inventing a group for it
        target = max(groups, key=lambda g: len(g.works))
        for work in residual:
            target.works.append(work)
            target.notes.append("%s folded in: no group of its own (residual)"
                                % work.work_id)
        residual = []
    if residual:
        group = Group("G%d" % (len(groups) + 1), "problem",
                      "其他相关工作" if language == "zh" else "further related work", "other")
        group.works = residual
        group.notes.append("residual group: these works could not be shown to share an axis")
        groups.append(group)
    if not groups:
        group = Group("G1", "problem",
                      "相关研究" if language == "zh" else "related work", "other")
        group.works = list(library.works)
        group.notes.append("no grouping evidence in the source; one group only")
        groups.append(group)
    _finish(groups, library, language, axis="method")
    return groups


def _usable_mentions(work):
    return any(m.kind in ("numeric", "author-year", "surname") for m in work.mentions) \
        or not work.mentions


def _clean_heading(title):
    return re.sub(r"^\s*(?:\d+(?:\.\d+)*|[一二三四五六七八九十]+[、.．])\s*[.、．]?\s*", "",
                  title or "").strip()


def _family_of(work):
    texts = [work.title or ""]
    for mention in work.mentions:
        texts.append(mention.sentence or "")
    blob = " ".join(texts)
    families = cues.families_in(blob, cues.METHOD_FAMILIES)
    if not families:
        return "other"
    # prefer the family that is named most often
    counts = {}
    for family in families:
        needles = dict(cues.METHOD_FAMILIES)[family]
        counts[family] = sum(blob.lower().count(needle) for needle in needles)
    return max(counts.items(), key=lambda item: item[1])[0]


def _family_label(family, language):
    table = GROUP_LABEL_ZH if language == "zh" else GROUP_LABEL_EN
    return table.get(family, family)


def _nearest_group(groups, work):
    if not groups:
        return None
    blob = (work.title or "") + " " + " ".join(m.sentence or "" for m in work.mentions)
    best, best_score = None, 0.0
    for group in groups:
        score = 0.0
        for needle in (group.key, _clean_heading(group.label)):
            if needle and needle.lower() in blob.lower():
                score += 1.0
        if group.works:
            group_blob = " ".join((w.title or "") for w in group.works)
            shared = set(cues.families_in(blob, cues.METHOD_FAMILIES)) & \
                set(cues.families_in(group_blob, cues.METHOD_FAMILIES))
            score += 0.5 * len(shared)
        if score > best_score:
            best, best_score = group, score
    if best is None:
        return None
    best.works.append(work)
    return best


def _finish(groups, library, language, axis="method"):
    """Assign group ids, then derive consensus/contrast/limitation per group."""
    for index, group in enumerate(groups, 1):
        group.gid = "G%d" % index
        for work in group.works:
            if work.group_id and work.group_id != group.gid:
                group.notes.append("%s already grouped as %s" % (work.work_id, work.group_id))
                continue
            work.group_id = group.gid
        _derive(group, language)


def _value_counts(values):
    counts = {}
    for value in values:
        if not value:
            continue
        counts[value] = counts.get(value, 0) + 1
    return counts


def _derive(group, language):
    """Consensus (shared), contrast (differs), shared limitation (repeated)."""
    problems, methods, data = [], [], []
    limitation_kinds = {}
    for work in group.works:
        blob = " ".join([work.title or ""] + [m.sentence or "" for m in work.mentions])
        problems.extend(cues.families_in(blob, cues.PROBLEM_FAMILIES)[:1])
        methods.extend(cues.families_in(blob, cues.METHOD_FAMILIES)[:1])
        data.extend([_data_of(work)] if _data_of(work) else [])
        for mention in work.mentions:
            if (mention.flags or {}).get("limitation"):
                for kind in limitation_kinds_of(mention.sentence):
                    limitation_kinds.setdefault(kind, [])
                    if work.work_id not in limitation_kinds[kind]:
                        limitation_kinds[kind].append(work.work_id)
    shared_method = _value_counts(methods)
    shared_problem = _value_counts(problems)
    if shared_method:
        family, count = max(shared_method.items(), key=lambda item: item[1])
        if count >= 2:
            group.shared = {"kind": "shared-method", "value": family, "count": count}
    if shared_problem and not group.shared:
        family, count = max(shared_problem.items(), key=lambda item: item[1])
        if count >= 2:
            group.shared = {"kind": "shared-problem", "value": family, "count": count}
    counts = _value_counts(data)
    if len(group.works) >= 2:
        group.contrast = "data" if len(counts) >= 2 else "result"
    group.shared_limitations = [
        {"kind": kind, "works": works} for kind, works in limitation_kinds.items()
        if len(works) >= 2
    ]


#: limitation families used to decide whether two works share a *kind* of gap.
LIMITATION_KINDS = [
    ("data-scale", [r"annotat", r"label", r"data", r"corpus", r"dataset", r"training set",
                    r"supervis", r"标注", r"数据", r"语料", r"监督"]),
    ("compute", [r"comput", r"paramet", r"memory", r"gpu", r"flop", r"quadratic",
                 r"expensive", r"costly", r"效率", r"计算", r"参数量", r"显存", r"开销"]),
    ("latency", [r"latency", r"slow", r"real-time", r"throughput", r"inference time",
                 r"延迟", r"实时", r"推理速度", r"吞吐"]),
    ("generalisation", [r"generali", r"domain", r"unseen", r"out-of-distribution",
                        r"transfer", r"cross-domain", r"泛化", r"跨域", r"未见"]),
    ("robustness", [r"robust", r"noise", r"sensitive", r"brittle", r"unstable",
                    r"adversarial", r"鲁棒", r"噪声", r"敏感", r"不稳定"]),
    ("scope", [r"only", r"limited to", r"restrict", r"assumes", r"cannot handle",
               r"single", r"fixed", r"仅", r"局限于", r"受限于", r"只能", r"假设"]),
    ("interpretability", [r"interpret", r"explain", r"opaque", r"black box",
                          r"可解释", r"黑箱", r"归因"]),
    ("long-context", [r"long", r"sequence length", r"context window", r"长序列", r"长文本",
                      r"上下文长度"]),
]


def limitation_kinds_of(text):
    """Which kinds of limitation a sentence names (empty when it names none)."""
    low = (text or "").lower()
    if not low:
        return []
    found = []
    for kind, patterns in LIMITATION_KINDS:
        for pattern in patterns:
            if re.search(pattern, low):
                found.append(kind)
                break
    return found


def matrix(groups, language="en") -> list:
    """One row per work: the comparison dimensions a reader would check."""
    rows = []
    for group in groups:
        for work in group.works:
            best = work.best_sentence()
            limit = work.limitation_sentence()
            result = work.result_sentence()
            blob = " ".join([work.title or ""] + [m.sentence or "" for m in work.mentions])
            problems = cues.families_in(blob, cues.PROBLEM_FAMILIES)
            methods = cues.families_in(blob, cues.METHOD_FAMILIES)
            data = _data_of(work)
            rows.append({
                "work_id": work.work_id,
                "group_id": group.gid,
                "label": work.label(),
                "year": work.year or "",
                "problem": _cell(", ".join(problems) or _not_reported(language), work, best),
                "method": _cell(", ".join(methods) or _not_reported(language), work, best),
                "data": _cell(data or _not_reported(language), work, best),
                "result": _cell(_trim(result.sentence) if result else _not_reported(language),
                                work, result),
                "limits": _cell(_trim(limit.sentence) if limit else _not_reported(language),
                                work, limit),
            })
    return rows


def _not_reported(language):
    return "未报告" if language == "zh" else "not reported"


def _trim(text, limit=220):
    text = re.sub(r"\s+", " ", text or "").strip()
    return text[:limit] + ("..." if len(text) > limit else "")


def _cell(value, work, mention):
    evidence = None
    if mention is not None:
        evidence = {"doc_id": mention.doc_id, "block_id": mention.block_id,
                    "span": [mention.start, mention.end],
                    "sentence": _trim(mention.sentence, 300)}
    return {"value": value, "evidence": evidence}


def _data_of(work):
    from . import sections as sections_mod
    blob = " ".join([work.title or ""] + [m.sentence or "" for m in work.mentions])
    match = sections_mod.DATASET_RE.search(blob)
    if match:
        return match.group(1)
    families = cues.families_in(blob, cues.DATA_FAMILIES)
    return ", ".join(families[:2])

"""Extract the paper's own claims, bind each to evidence, and compress contributions.

The introduction is allowed to say three kinds of thing about the paper itself:
what problem it addresses, what it proposes, and what it obtained.  Each of those
must be traceable, so this module keeps every claim next to the sentence it came
from and -- more importantly -- next to the figure, table, metric or experiment
that *backs* it.  A contribution with no evidence is not deleted (that would hide
the problem); it is marked ``unbound``, kept out of the paper-ready contribution
list, and reported, because a contribution nobody can check is exactly what the
reviewer is looking for.

Compression is conservative by construction: a contribution is a *sentence the
author wrote*, trimmed and de-duplicated, never a paraphrase with a wider scope.
The only rewrite allowed is dropping a leading discourse marker; anything that
adds an over-claim surface ("first", "state of the art", "首个") that the source
sentence did not contain is rejected and logged.
"""

from __future__ import annotations

import re

from . import cues
from . import sections as sections_mod
from . import textutil as T

MAX_CONTRIBUTIONS = 5

#: a contribution sentence usually starts with one of these; they are removed
#: because a numbered contribution list does not need them.
LEADING_MARKERS_EN = [
    r"^in this (?:paper|work|study)[, ]+", r"^in summary[, ]+", r"^to this end[, ]+",
    r"^to address (?:this|these)[^,]*,[, ]+", r"^accordingly[, ]+", r"^therefore[, ]+",
    r"^moreover[, ]+", r"^specifically[, ]+", r"^here[, ]+", r"^thus[, ]+",
    r"^overall[, ]+", r"^finally[, ]+", r"^first[, ]+", r"^second[, ]+", r"^third[, ]+",
]
LEADING_MARKERS_ZH = [
    "本文中，", "本文中", "为此，", "因此，", "此外，", "具体而言，", "具体来说，",
    "总的来说，", "总之，", "综上，", "首先，", "其次，", "最后，", "同时，",
]


class Claim(object):
    __slots__ = ("claim_id", "text", "kind", "doc_id", "block_id", "span",
                 "section_role", "evidence", "bound", "source_sentence",
                 "overclaim_added", "notes", "explicit")

    def __init__(self, **kw):
        for slot in self.__slots__:
            setattr(self, slot, kw.get(slot))
        if self.evidence is None:
            self.evidence = []
        if self.notes is None:
            self.notes = []
        if self.overclaim_added is None:
            self.overclaim_added = []
        if self.explicit is None:
            self.explicit = False

    def to_dict(self):
        return {
            "claim_id": self.claim_id, "kind": self.kind, "text": self.text,
            "explicit": bool(self.explicit),
            "source": {"doc_id": self.doc_id, "block_id": self.block_id,
                       "span": self.span, "section_role": self.section_role,
                       "sentence": self.source_sentence},
            "evidence": self.evidence, "bound": bool(self.bound),
            "overclaim_added": self.overclaim_added, "notes": self.notes,
        }


def _trim(text, limit=400):
    text = re.sub(r"\s+", " ", (text or "")).strip()
    return text[:limit] + ("..." if len(text) > limit else "")


def _strip_marker(text, language):
    markers = LEADING_MARKERS_ZH if language == "zh" else LEADING_MARKERS_EN
    for marker in markers:
        if language == "zh":
            if text.startswith(marker):
                return text[len(marker):].strip()
        else:
            new = re.sub(marker, "", text, flags=re.I)
            if new != text:
                return new.strip()
    return text


def _sentences(block, language):
    """(start, end, text) sentence spans inside one block."""
    out = []
    text = block.text
    start = 0
    for match in re.finditer(r"(?<=[.!?\u3002\uff01\uff1f])\s+", text):
        chunk = text[start:match.start()].strip()
        if chunk:
            out.append((start, match.start(), chunk))
        start = match.end()
    tail = text[start:].strip()
    if tail:
        out.append((start, len(text), tail))
    return out


NOT_EVIDENCE_RE = re.compile(
    r"(?:grateful|thank|acknowledg|funding|grant|supported by|corresponding author|"
    r"equal contribution|listing order|designed, implemented|致谢|感谢|基金|通讯作者|"
    r"同等贡献)", re.I)


def problem_statements(structure, language="en"):
    """The paper's own statements of what is hard, ranked for the background."""
    out = []
    for block in structure.blocks_of("abstract", "introduction"):
        if block.kind not in ("para", "list_item"):
            continue
        if NOT_EVIDENCE_RE.search(block.text or ""):
            continue
        for start, end, sentence in _sentences(block, language):
            flags = cues.cue_map(sentence)
            if not flags["problem"]:
                continue
            if len(sentence) < 40 or sentence.count("[") != sentence.count("]"):
                continue
            # a contributions list is not a problem statement
            if CONTRIB_HEAD_RE.search(sentence) or CONTRIB_HEAD_ZH.search(sentence):
                continue
            score = len(flags["problem"]) * 2 + len(flags["limitation"])
            if re.search(r"\b(we|our)\b", sentence, re.I) or u"本文" in sentence:
                score -= 1
            out.append({
                "text": sentence,
                "doc_id": block.doc_id, "block_id": block.id,
                "span": [start, end], "section_role": block.section_role,
                "cues": flags["problem"][:4],
                "score": score,
            })
    out.sort(key=lambda item: -item["score"])
    return out


ACTION_CUES = re.compile(
    r"\b(?:propose|proposes|proposed|present|presents|introduce|introduces|introduced|"
    r"develop|develops|developed|design|designs|designed|build|builds|construct|"
    r"show|shows|shown|demonstrate|demonstrates|achieve|achieves|achieve|found|"
    r"find|finds|obtain|obtains|improve|improves|reduce|reduces|enable|enables)\b|"
    u"提出|设计|构建|证明|发现|实现|建立|表明|提升|降低", re.I)


CONTRIB_HEAD_RE = re.compile(
    r"(?:our|the|this (?:paper|work)'s|main|primary|key)?\s*contributions?\s*"
    r"(?:are|of this (?:work|paper|study)|include|can be summarised|can be summarized)", re.I)
CONTRIB_HEAD_ZH = re.compile(u"(?:本文|本工作|我们)?(?:的)?(?:主要)?贡献(?:如下|包括|在于|有)")
ITEM_RE = re.compile(
    u"(?<![\\w])\\(\\d{1,2}\\)|\\uff08\\d{1,2}\\uff09|(?<!\\d)\\[\\d{1,2}\\]")
BULLET_RE = re.compile(r"^\s*(?:[-*\u2022]|\d{1,2}[.)\u3001])\s+")


def explicit_contribution_items(structure, language="en"):
    """Contribution items the paper itself enumerates.

    Most papers state their contributions twice: as prose and as a list.  The list
    is the better source -- it is already compressed by the author, so no
    compression happens here at all -- and each item is a separate claim that can be
    bound to its own evidence instead of one paragraph standing for three
    contributions.
    """
    items = []
    head_re = CONTRIB_HEAD_ZH if language == "zh" else CONTRIB_HEAD_RE
    for block in structure.own_blocks():
        text = block.text or ""
        if block.kind == "list_item":
            if len(text) >= 30 and re.search(r"\b(we|our|this work|this paper)\b|本文|我们", text, re.I):
                items.append({"text": text.strip(), "doc_id": block.doc_id,
                              "block_id": block.id, "span": [0, len(text)],
                              "how": "bullet item"})
            continue
        if block.kind != "para":
            continue
        match = head_re.search(text)
        if not match:
            continue
        tail = text[match.end():]
        parts = ITEM_RE.split(tail)
        # ITEM_RE has one group, so split() interleaves group numbers with segments
        segments = [part for part in parts if part and not part.strip().isdigit()]
        if len(segments) <= 1:
            segments = [tail]
        for segment in segments:
            segment = segment.strip(" .;:，；")
            if len(segment) < 25:
                continue
            start = text.find(segment)
            items.append({"text": segment, "doc_id": block.doc_id, "block_id": block.id,
                          "span": [max(0, start), max(0, start) + len(segment)],
                          "how": "enumerated in prose"})
        if items:
            break
    return items


def extract_claims(structure, language="en"):
    """All own-paper claims worth keeping, with their source spans."""
    claims = []
    seen = set()
    order = 0
    for item in explicit_contribution_items(structure, language):
        key = T.norm_key(item["text"])[:120]
        if key in seen:
            continue
        seen.add(key)
        order += 1
        claims.append(Claim(
            claim_id="C%03d" % order, text=item["text"], kind="contribution",
            doc_id=item["doc_id"], block_id=item["block_id"], span=item["span"],
            section_role="contributions", source_sentence=item["text"],
            evidence=[], bound=False, notes=["source: %s" % item["how"]],
            explicit=True,
        ))
    for block in structure.own_blocks():
        if block.kind not in ("para", "list_item"):
            continue
        if NOT_EVIDENCE_RE.search(block.text or ""):
            continue
        for start, end, sentence in _sentences(block, language):
            if len(sentence) < 25:
                continue
            flags = cues.cue_map(sentence)
            action = bool(ACTION_CUES.search(sentence))
            kind = ""
            if flags["contribution"] and action:
                kind = "contribution"
            elif action and (re.search(r"\b(we|our)\b", sentence, re.I)
                             or u"本文" in sentence or u"我们" in sentence):
                kind = "approach"
            elif flags["result"] and sections_mod.find_metrics(sentence):
                kind = "result"
            elif flags["problem"]:
                kind = "problem"
            if not kind:
                continue
            key = T.norm_key(sentence)[:120]
            if key in seen:
                continue
            seen.add(key)
            order += 1
            claims.append(Claim(
                claim_id="C%03d" % order, text=sentence, kind=kind,
                doc_id=block.doc_id, block_id=block.id, span=[start, end],
                section_role=block.section_role, source_sentence=sentence,
                evidence=[], bound=False, notes=[],
            ))
    return claims


def _figure_table_refs(sentence):
    refs = []
    for match in re.finditer(r"\b(?:Figure|Fig\.?|Table)\s*(\d{1,3})", sentence):
        refs.append(("figure" if match.group(0).lower().startswith(("fig",)) else "table",
                     match.group(1)))
    for match in re.finditer(u"(图|表)\\s*(\\d{1,3})", sentence):
        refs.append(("figure" if match.group(1) == u"图" else "table", match.group(2)))
    return refs


def bind_claims(claims, structure, library=None):
    """Attach evidence to every claim; returns (claims, unbound, notes).

    Four kinds of evidence are accepted, in this order: an explicit figure or
    table pointer in the claim's own sentence, a numeric result in it, a matching
    paragraph in the method/experiments body, and a matching section title.  A
    claim is *bound* when at least one of them resolves.  The point is not to
    decorate every sentence -- it is to make sure a contribution can be traced to
    something a reader can open.
    """
    figures = {f["number"]: f for f in structure.figures}
    tables = {t["number"]: t for t in structure.tables}
    experiment_blocks = structure.blocks_of("experiments", "results")
    method_blocks = structure.blocks_of("method")
    notes = []
    unbound = []
    for claim in claims:
        evidence = []
        for kind, number in _figure_table_refs(claim.text or ""):
            if kind == "figure" and number in figures:
                fig = figures[number]
                evidence.append({
                    "kind": "figure", "id": fig["label"],
                    "caption": _trim(fig.get("caption"), 200),
                    "source": {"doc_id": fig.get("doc_id"), "block_id": fig.get("block_id")},
                })
            elif kind == "table" and number in tables:
                tab = tables[number]
                evidence.append({
                    "kind": "table", "id": tab["label"],
                    "caption": _trim(tab.get("caption"), 200),
                    "source": {"doc_id": tab.get("doc_id"), "block_id": tab.get("block_id")},
                })
        for metric in sections_mod.find_metrics(claim.text or ""):
            if metric.get("value") and metric.get("metric_key"):
                evidence.append({
                    "kind": "metric", "id": "%s=%s%s" % (metric["metric_key"],
                                                         metric["value"], metric.get("unit") or ""),
                    "quote": _trim(metric.get("sentence"), 300),
                    "source": {"doc_id": metric.get("doc_id"), "block_id": metric.get("block_id")},
                })
        if not evidence and claim.kind in ("contribution", "result", "approach"):
            claim_lang = "zh" if cues.is_chinese(claim.text) else "en"
            signature = T.content_signature(claim.text, claim_lang)
            best, best_score = None, 0.0
            for block in list(experiment_blocks) + list(method_blocks):
                score = T.jaccard(signature, T.content_signature(
                    block.text, "zh" if cues.is_chinese(block.text) else "en"))
                if score > best_score:
                    best, best_score = block, score
            if best is not None and best_score >= 0.08:
                evidence.append({
                    "kind": "section", "id": best.section or "body",
                    "quote": _trim(best.text[:300]),
                    "source": {"doc_id": best.doc_id, "block_id": best.id},
                    "match": round(best_score, 3),
                })
        if not evidence and claim.kind in ("contribution", "result", "approach"):
            evidence = _bind_to_body(claim, structure)
        claim.evidence = evidence
        claim.bound = bool(evidence)
        if not claim.bound and claim.kind in ("contribution", "approach", "result"):
            unbound.append(claim.claim_id)
    if unbound:
        notes.append("%d claim(s) carry no checkable evidence in the paper as read"
                     % len(unbound))
    return claims, unbound, notes


def _bind_to_body(claim, structure):
    """Evidence for a short claim: a metric with its dataset, or the section it lives in.

    An enumerated contribution is a noun phrase ("a sparse routing layer that keeps
    per-token compute constant"), so it shares few words with any one paragraph.  The
    binding therefore uses the paper's own structure: a contribution about evaluation
    is answered by the experiments section and its numbers, a contribution about the
    method by the method section.
    """
    text = claim.text or ""
    lower = text.lower()
    evidence = []
    datasets = [m.group(1) for m in sections_mod.DATASET_RE.finditer(text)]
    for metric in structure.metrics:
        dataset = (metric.get("dataset") or "").lower()
        if dataset and (dataset in lower or any(d.lower() in dataset for d in datasets)):
            evidence.append({
                "kind": "metric",
                "id": "%s=%s%s" % (metric.get("metric_key"), metric.get("value"),
                                   metric.get("unit") or ""),
                "quote": _trim(metric.get("sentence"), 300),
                "source": {"doc_id": metric.get("doc_id"),
                           "block_id": metric.get("block_id")},
            })
        if len(evidence) >= 3:
            break
    if evidence:
        return evidence
    evaluation_words = re.search(
        r"\b(?:evaluat|benchmark|experiment|latency|speed|throughput|accuracy|result)\b|"
        u"评估|实验|基准|指标|结果", text, re.I)
    roles = ("experiments", "results", "method") if evaluation_words else ("method", "experiments")
    for role in roles:
        for section in structure.by_role(role):
            if not section.blocks:
                continue
            return [{
                "kind": "section", "id": section.title,
                "quote": _trim(section.text[:220]),
                "source": {"doc_id": structure.doc.docid if hasattr(structure.doc, "docid")
                           else structure.doc.doc_id,
                           "block_id": section.blocks[0].id,
                           "heading_block": section.heading_block.id
                           if section.heading_block else ""},
                "match": "section role",
            }]
    return evidence


def _section_for(text, structure):
    """The section whose title shares the most content with ``text``."""
    signature = T.content_signature(text, "zh" if cues.is_chinese(text) else "en")
    best, best_score = None, 0.0
    for section in structure.sections:
        if section.role in ("references", "appendix", "backmatter", "abstract"):
            continue
        if not section.blocks:
            continue
        score = T.jaccard(signature, T.content_signature(
            section.title, "zh" if cues.is_chinese(section.title) else "en"))
        if score > best_score:
            best, best_score = section, score
    return best if best_score >= 0.2 else None


def _compress(sentence, language):
    text = _strip_marker(sentence, language).strip()
    if len(text) > 260:
        cut = text[:260]
        text = cut.rsplit(",", 1)[0].rstrip(",;: ") + "."
    if language != "zh":
        text = _capitalise(text)
    return text


def _capitalise(text):
    text = (text or "").strip()
    if text and text[0].islower():
        return text[0].upper() + text[1:]
    return text


def _overclaim_surfaces(text):
    language = "zh" if cues.is_chinese(text) else "en"
    return cues.match_cues(text, cues.OVERCLAIM_ZH if language == "zh" else cues.OVERCLAIM_EN,
                           language)


def contributions(claims, structure, language="en", limit=MAX_CONTRIBUTIONS):
    """The paper-ready contribution list, each item bound to evidence."""
    candidates = []
    priority = {"contribution": 0, "approach": 1, "result": 2}
    for claim in claims:
        # a problem statement is not a contribution: it says what is hard, not
        # what this paper did
        if claim.kind not in priority:
            continue
        if claim.section_role in ("abstract", "introduction", "conclusion", "contributions"):
            candidates.append(claim)
    # the paper's own enumerated list wins: it is already compressed by the author
    if sum(1 for claim in candidates if getattr(claim, "explicit", False) and claim.bound) >= 2:
        candidates = sorted((claim for claim in candidates
                             if getattr(claim, "explicit", False) and claim.bound),
                            key=lambda c: c.claim_id)
    else:
        candidates.sort(key=lambda c: (0 if c.bound else 1,
                                       priority.get(c.kind, 9),
                                       0 if c.section_role == "abstract" else 1,
                                       len(c.text or "")))
    chosen = []
    used_signatures = []
    used_keys = set()
    for claim in candidates:
        if len(chosen) >= limit:
            break
        if not claim.bound:
            continue
        key = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", (claim.text or "").lower())[:90]
        if key in used_keys:
            continue
        signature = T.content_signature(claim.text, "zh" if cues.is_chinese(claim.text) else "en")
        if any(T.jaccard(signature, other) > 0.5 for other in used_signatures):
            continue
        text = _compress(claim.text, language)
        added = [surface for surface in _overclaim_surfaces(text)
                 if surface not in (claim.source_sentence or "")]
        if added:
            for surface in added:
                text = re.sub(re.escape(surface), "", text, flags=re.I).strip()
            claim.overclaim_added = added
            claim.notes.append("compressed wording dropped an over-claim the source did "
                              "not make: %s" % ", ".join(added))
        claim.text = text
        chosen.append(claim)
        used_keys.add(key)
        used_signatures.append(signature)
    items = []
    for index, claim in enumerate(chosen, 1):
        items.append({
            "index": index, "claim_id": claim.claim_id, "kind": claim.kind,
            "text": claim.text,
            "evidence": claim.evidence,
            "evidence_ids": [e.get("id") for e in claim.evidence],
        })
    return items


def headline_result(structure, language="en"):
    """The single most citable number in the paper, with its sentence."""
    candidates = []
    for metric in structure.metrics:
        block_sections = metric.get("block_id") or ""
        score = 0.0
        if metric.get("dataset"):
            score += 1.0
        if metric.get("value_float"):
            score += 0.5
        sentence = metric.get("sentence") or ""
        if re.search(r"\b(we|our|outperform|state[- ]of[- ]the[- ]art|achiev)\b", sentence, re.I):
            score += 1.5
        if cues.is_chinese(sentence) and re.search(u"(本文|我们|取得|优于)", sentence):
            score += 1.5
        candidates.append((score, metric))
    if not candidates:
        return None
    candidates.sort(key=lambda pair: -pair[0])
    score, metric = candidates[0]
    if score < 1.0:
        return None
    return metric

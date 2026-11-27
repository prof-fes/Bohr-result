"""Relation extraction from explicit predicates only.

An edge exists because a *cue* was found and both endpoints were found around it
**inside the same sentence**. Two entities that merely share a paragraph never
produce an edge, which is what stops co-occurrence from being read as evidence.
Reverse cues ("X is outperformed by Y") are normalised to the written direction
(subject -> object) and the original cue text is kept on the evidence record.

Applicability conditions are not thrown away: ``on WMT 2014``, ``by 1.4 BLEU``,
``under 1 sun illumination`` become qualifiers on the edge, so a result is never
detached from the condition that produced it.
"""

from __future__ import annotations

import re

from .entities import classify
from .lexicon import (
    NUM_UNIT_RE, alignment_key, clean, is_cjk, is_instance_surface, np_after, np_before,
    split_sentences, strip_articles,
)

# relations whose object is a proposition rather than a noun phrase
PROPOSITION_RELATIONS = {"supports", "contradicts"}
# relations whose object is a literal measurement
LITERAL_RELATIONS = {"reports"}

SELF_SUBJECTS = {
    "we", "our", "this work", "our model", "our method", "our approach",
    "our system", "our framework", "this paper", "this study", "our results",
    "本文", "我们",
}

PREPOSITION_TAIL_RE = re.compile(
    r"^\s*(?:on|over|for|using|with|under|at|by|in)\s+", re.IGNORECASE)
THAT_TAIL_RE = re.compile(
    r"^\s*(?:that|which|the\s+fact\s+that)\s+", re.IGNORECASE)
# "support the conclusion that ...", "contradict the claim that ..."
CLAIM_TAIL_RE = re.compile(
    r"^\s*(?:with\s+|against\s+)?(?:the\s+)?"
    r"(?:conclusion|claim|view|hypothesis|finding|suggestion|argument|assertion|idea|notion|"
    r"assumption|statement|result)\s+(?:that|of)\s+",
    re.IGNORECASE)
FIRST_PERSON_HEAD_RE = re.compile(
    r"(?i)\b(our\s+(?:results?|findings?|experiments?|analys[ie]s|method|model|approach|"
    r"system|framework|study|work)|these\s+(?:results?|findings?)|this\s+(?:work|study|paper)|"
    r"we)\b")


def _uid(*parts):
    import hashlib
    return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:12]


# --------------------------------------------------------------------------- #
# cues
# --------------------------------------------------------------------------- #

def find_cues(text, start, end, vocab, limit=4):
    """All relation cues inside [start, end), longest first."""
    found = []
    for rid in vocab.relation_order:
        spec = vocab.relations[rid]
        for rx in spec["reverse_cues"]:
            for match in rx.finditer(text, start, end):
                found.append({"relation": rid, "start": match.start(), "end": match.end(),
                              "cue": match.group(0), "reversed": True,
                              "specificity": len(match.group(0))})
        for rx in spec["cues"]:
            for match in rx.finditer(text, start, end):
                found.append({"relation": rid, "start": match.start(), "end": match.end(),
                              "cue": match.group(0), "reversed": False,
                              "specificity": len(match.group(0))})
    # longer cue wins; on a tie the more specific relation (earlier in the order)
    order = {rid: idx for idx, rid in enumerate(vocab.relation_order)}
    found.sort(key=lambda c: (-c["specificity"], order.get(c["relation"], 99), c["start"]))
    chosen, used = [], []
    for cue in found:
        if any(cue["start"] < u[1] and u[0] < cue["end"] for u in used):
            continue
        used.append((cue["start"], cue["end"]))
        chosen.append(cue)
        if len(chosen) >= limit:
            break
    return sorted(chosen, key=lambda c: c["start"])


# --------------------------------------------------------------------------- #
# endpoint resolution
# --------------------------------------------------------------------------- #

def _mentions_between(mentions, start, end):
    return [m for m in mentions if start <= m["char_start"] and m["char_end"] <= end]


def _reuse_mention(mentions, start, end, allowed):
    """The longest existing mention inside a chunk, when there is one."""
    inside = [m for m in mentions if m["char_start"] >= start and m["char_end"] <= end
              and m["type"] in allowed]
    if not inside:
        return None
    best = max(inside, key=lambda m: m["char_end"] - m["char_start"])
    return {"surface": best["surface"], "char_start": best["char_start"],
            "char_end": best["char_end"], "type": best["type"],
            "mention_id": best.get("mention_id"), "origin": "mention",
            "confidence": best.get("type_confidence", "medium")}


def _fallback_endpoint(mentions, chunk, allowed, vocab, *, limit_start=None,
                       limit_end=None):
    """Type a noun-phrase chunk, keeping the verbatim chunk as the surface.

    The leading determiner or first-person possessive is kept on purpose: ``our
    model`` and ``the sample`` are *instances*, and dropping the determiner would
    turn them into a shared concept that two papers could be merged through.
    """
    if not chunk:
        return None
    start, end, _surface = chunk
    if limit_start is not None and start < limit_start:
        return None
    if limit_end is not None and end > limit_end:
        return None
    reused = _reuse_mention(mentions, start, end, allowed)
    if reused is not None:
        return reused
    head = strip_articles(_surface)
    tid, conf, ev = classify(head, vocab)
    if tid is None or tid not in allowed:
        return None
    instance = is_instance_surface(_surface)
    return {"surface": _surface, "char_start": start, "char_end": end, "type": tid,
            "mention_id": None, "origin": "noun_phrase_fallback",
            "confidence": conf, "type_evidence": ev, "instance": instance}


def _pick_subject(mentions, cue_start, sent_start, allowed, vocab, text, *, prefer="last"):
    best = None
    for mention in mentions:
        if mention["char_end"] <= cue_start and mention["char_start"] >= sent_start:
            if mention["type"] in allowed:
                if best is None:
                    best = mention
                elif prefer == "last" and mention["char_start"] > best["char_start"]:
                    best = mention
                elif prefer == "first" and mention["char_start"] < best["char_start"]:
                    best = mention
    if best:
        return {"surface": best["surface"], "char_start": best["char_start"],
                "char_end": best["char_end"], "type": best["type"],
                "mention_id": best.get("mention_id"), "origin": "mention",
                "confidence": best.get("type_confidence", "medium"),
                "instance": is_instance_surface(best["surface"])}
    chunk = np_before(text, cue_start)
    return _fallback_endpoint(mentions, chunk, allowed, vocab, limit_start=sent_start)


def _pick_object(mentions, cue_end, sent_end, allowed, vocab, text, *, relation=None,
                 literals=None):
    if relation in LITERAL_RELATIONS:
        return None
    best = None
    for mention in mentions:
        if mention["char_start"] >= cue_end and mention["char_end"] <= sent_end:
            if mention["type"] in allowed:
                if best is None or mention["char_start"] < best["char_start"]:
                    best = mention
    if best:
        return {"surface": best["surface"], "char_start": best["char_start"],
                "char_end": best["char_end"], "type": best["type"],
                "mention_id": best.get("mention_id"), "origin": "mention",
                "confidence": best.get("type_confidence", "medium"),
                "instance": is_instance_surface(best["surface"])}
    chunk = np_after(text, cue_end)
    return _fallback_endpoint(mentions, chunk, allowed, vocab, limit_end=sent_end)


CLAUSE_VERB_RE = re.compile(
    r"(?i)\b(?:is|are|was|were|be|been|being|has|have|had|does|do|did|can|could|may|"
    r"might|will|would|should|must|remains?|improves?|reduces?|increases?|outperforms?|"
    r"achieves?|fails?|persists?|generalises?|generalizes?|works?|matters?|requires?|"
    r"depends?|correlates?|scales?|holds?|appears?|seems?|allows?|enables?|leads?|"
    r"degrades?|matches?|exceeds?|surpasses?|yields?|gives?|confirms?|suggests?|"
    r"indicates?|shows?|means?)\b|\w+ed\b")


def _looks_like_clause(proposition):
    """A conclusion must be an assertion, not a noun phrase.

    ``the original report of 27.4 BLEU`` is a thing, not a finding; publishing it
    as a conclusion node would invent a claim the paper never makes. Chinese has no
    spaces, so a CJK proposition of clause length is accepted as written.
    """
    if len(proposition) < 12:
        return False
    if is_cjk(proposition):
        return True
    return bool(CLAUSE_VERB_RE.search(proposition))


def _proposition_after(text, cue_end, sent_end, vocab):
    """The clause asserted after a `supports`/`contradicts` cue."""
    tail_start = cue_end
    for _ in range(2):
        chunk = text[tail_start:sent_end]
        match = CLAIM_TAIL_RE.match(chunk) or THAT_TAIL_RE.match(chunk)
        if match:
            tail_start += match.end()
            continue
        break
    surface = clean(text[tail_start:sent_end])
    if not _looks_like_clause(surface):
        return None
    idx = text.find(surface, tail_start, sent_end + 2)
    if idx < 0:
        return None
    return {"surface": surface, "char_start": idx, "char_end": idx + len(surface),
            "type": "conclusion", "mention_id": None, "origin": "proposition",
            "confidence": "high"}


def _first_person_subject(text, sent_start, cue_start):
    """A verbatim first-person phrase that acts as the paper's own study node.

    Only multi-word forms are accepted (``Our results``, ``These findings``): a
    bare pronoun names nothing a reader could look up, so it is not a node.
    """
    prefix = text[sent_start:cue_start]
    match = None
    for match in FIRST_PERSON_HEAD_RE.finditer(prefix):
        pass
    if match is None:
        return None
    start = sent_start + match.start()
    end = sent_start + match.end()
    surface = text[start:end].strip()
    if len(surface.split()) < 2:
        return None
    idx = text.find(surface, start, end + 2)
    if idx < 0:
        return None
    return {"surface": surface, "char_start": idx, "char_end": idx + len(surface),
            "type": "method", "mention_id": None, "origin": "first_person",
            "confidence": "medium", "instance": True,
            "type_evidence": ["first_person_marker"]}


def _citation_object(mentions, cue, slack=25):
    """For ``cites``: the researcher named by the citation marker itself."""
    best = None
    for mention in mentions:
        if mention["type"] != "researcher":
            continue
        if mention["char_end"] >= cue["start"] - slack and \
                mention["char_start"] <= cue["end"] + slack:
            if best is None or mention["char_start"] < best["char_start"]:
                best = mention
    if best is None:
        return None
    return {"surface": best["surface"], "char_start": best["char_start"],
            "char_end": best["char_end"], "type": "researcher",
            "mention_id": best.get("mention_id"), "origin": "mention",
            "confidence": best.get("type_confidence", "medium")}


CONNECTOR_RE = re.compile(
    r"(?i)\s*(?:with|to|against|on|over|for|using|and)\s+")
REORDERABLE = {"compares_with", "outperforms", "evaluated_on", "uses", "extends"}


def _reorder_cue(text, cue, mentions, subject_allowed):
    """Read ``verb <subject> with <object>`` word order.

    ``compare SparseFormer with dense baselines`` has the subject *after* the verb.
    Reading it left-to-right would attach the cue to whatever noun preceded it and
    produce a reversed edge, so the subject is lifted out and the object search
    resumes after the connector.
    """
    first = None
    for mention in mentions:
        if mention["char_start"] >= cue["end"] and mention["type"] in subject_allowed:
            if first is None or mention["char_start"] < first["char_start"]:
                first = mention
    if first is None:
        return None, cue["end"]
    follow = text[first["char_end"]:first["char_end"] + 16]
    match = CONNECTOR_RE.match(follow)
    if not match:
        return None, cue["end"]
    subject = {"surface": first["surface"], "char_start": first["char_start"],
               "char_end": first["char_end"], "type": first["type"],
               "mention_id": first.get("mention_id"), "origin": "mention",
               "confidence": first.get("type_confidence", "medium"),
               "instance": is_instance_surface(first["surface"]), "inverted": True}
    return subject, first["char_end"] + match.end()


def polarity_of(text, vocab):
    pos = sum(1 for rx in vocab.positive if rx.search(text))
    neg = sum(1 for rx in vocab.negative if rx.search(text))
    if pos > neg:
        return "positive", pos, neg
    if neg > pos:
        return "negative", pos, neg
    return "unknown", pos, neg


def attribution_of(text, cue_start, vocab, window=160):
    context = text[max(0, cue_start - window):cue_start + window]
    self_hits = [rx.pattern for rx in vocab.attribution["self"] if rx.search(context)]
    other_hits = [rx.pattern for rx in vocab.attribution["other"] if rx.search(context)]
    if other_hits and not self_hits:
        return {"kind": "other", "markers": other_hits[:3],
                "note": "reported as another study's statement"}
    if self_hits and not other_hits:
        return {"kind": "self", "markers": self_hits[:3],
                "note": "stated as this paper's own work"}
    if self_hits and other_hits:
        return {"kind": "unclear", "markers": (other_hits[:2] + self_hits[:2]),
                "note": "both self and other markers present"}
    return {"kind": "unclear", "markers": [], "note": "no attribution marker"}


def _qualifiers(text, start, end, vocab, *, prefix_span=None):
    """Peel conditions off the clause, and out of the sentence preamble.

    A condition usually arrives *before* the verb — "On the WMT 2014
    English-to-German dataset, SparseFormer achieves 27.4 BLEU" — so ignoring the
    preamble would detach every value from the dataset that produced it.
    """
    out = {}
    tail = text[start:end]
    if not tail:
        return out
    for slot, patterns in vocab.qualifiers.items():
        for rx in patterns:
            match = rx.search(tail)
            if match and match.groupdict().get("v"):
                value = clean(match.group("v"))
                if value:
                    out.setdefault(slot, [])
                    if value not in out[slot]:
                        out[slot].append(value)
                    break
    literal = NUM_UNIT_RE.search(tail)
    if literal:
        out.setdefault("value_literal", []).append(literal.group(0).strip())
    if prefix_span:
        prefix = text[prefix_span[0]:prefix_span[1]]
        for slot, patterns in (getattr(vocab, "prefix_qualifiers", {}) or {}).items():
            for rx in patterns:
                for match in rx.finditer(prefix):
                    if match.groupdict().get("v"):
                        value = _normalise_condition(match.group("v"))
                        if value and value not in out.setdefault(slot, []):
                            out[slot].append(value)
                        break
    for slot in ("dataset", "task"):
        if slot in out:
            out[slot] = list(dict.fromkeys(_normalise_condition(v) for v in out[slot]))
    return out


CONDITION_TAIL_RE = re.compile(
    r"(?i)\s+(?:translation|translations|generation|evaluation)\b\s*$"
    r"|\s+(?:task|tasks|dataset|datasets|benchmark|benchmarks|corpus|corpora|set)\s*$")


def _normalise_condition(value):
    """``WMT 2014 English-to-German translation task`` -> ``WMT 2014 English-to-German``.

    Only a generic reporting noun is removed; the dataset name itself is untouched,
    so two datasets can never become one condition through this function.
    """
    text = clean(value)
    previous = None
    while previous != text:
        previous = text
        text = CONDITION_TAIL_RE.sub("", text).strip()
    return text


def _merge_qualifiers(target, extra):
    for key, values in (extra or {}).items():
        bucket = target.setdefault(key, [])
        for value in values:
            if value not in bucket:
                bucket.append(value)
    return target


# --------------------------------------------------------------------------- #
# per-paragraph extraction
# --------------------------------------------------------------------------- #

def extract_paragraph(paragraph, mention_data, vocab, *, max_edges=24):
    """Draft edges for one paragraph, plus the comments that explain a skip.

    Returns ``(drafts, derived_mentions, issues)``. ``derived_mentions`` are the
    noun-phrase fallbacks that turned out to be typeable; they join the mention
    pool so that the node they point at exists and the edge can be resolved.
    """
    text = paragraph["text"]
    mentions = [m for m in mention_data["mentions"] if m["type"]]
    literals = mention_data.get("literals") or []
    sentences = mention_data.get("sentences") or split_sentences(text)
    drafts, issues, derived = [], [], []

    def harvest(endpoint):
        if endpoint is None or endpoint.get("mention_id"):
            return
        if endpoint.get("origin") not in ("noun_phrase_fallback", "first_person"):
            return
        record = {
            "surface": endpoint["surface"],
            "char_start": endpoint["char_start"],
            "char_end": endpoint["char_end"],
            "type": endpoint["type"],
            "source_id": paragraph["source_id"],
            "paragraph_id": paragraph["paragraph_id"],
            "section": paragraph.get("section"),
            "origin": endpoint["origin"],
            "type_confidence": endpoint.get("confidence", "medium"),
            "type_evidence": endpoint.get("type_evidence") or ["noun_phrase"],
            "mention_id": None,
            "instance": bool(endpoint.get("instance")),
            "alignment_key": alignment_key(endpoint["surface"]),
        }
        derived.append(record)

    for sent_start, sent_end in sentences:
        cues = find_cues(text, sent_start, sent_end, vocab)
        for cue in cues:
            spec = vocab.relations[cue["relation"]]
            subject_allowed = set(spec["subject_types"])
            object_allowed = set(spec["object_types"])

            obj = None
            conclusion = None
            literal = None
            value = None
            reordered_subject = None
            obj_from = cue["end"]
            if cue["relation"] in REORDERABLE:
                reordered_subject, obj_from = _reorder_cue(
                    text, cue, mentions, subject_allowed)
            if cue["relation"] in LITERAL_RELATIONS:
                metric = None
                for mention in mentions:
                    if mention["type"] == "metric" and mention["char_start"] >= cue["end"] \
                            and mention["char_end"] <= sent_end:
                        if metric is None or mention["char_start"] < metric["char_start"]:
                            metric = mention
                if metric is None:
                    for mention in mentions:
                        if mention["type"] == "metric":
                            metric = mention
                            break
                for lit in literals:
                    if lit["start"] >= cue["end"] and lit["end"] <= sent_end:
                        value = lit
                        break
                if metric is None:
                    issues.append({"reason": "value_without_metric",
                                   "paragraph_id": paragraph["paragraph_id"],
                                   "cue": cue["cue"],
                                   "detail": "a number follows the reporting cue but no metric "
                                             "name was found nearby, so the number is not bound"})
                    continue
                if value is None:
                    continue
                obj = {"surface": metric["surface"], "char_start": metric["char_start"],
                       "char_end": metric["char_end"], "type": "metric",
                       "mention_id": metric.get("mention_id"), "origin": "mention",
                       "confidence": metric.get("type_confidence", "medium")}
                literal = {"value": value["value"], "unit": value["unit"],
                           "surface": value["surface"]}
            elif cue["relation"] in PROPOSITION_RELATIONS:
                conclusion = _proposition_after(text, cue["end"], sent_end, vocab)
                if conclusion is None:
                    issues.append({"reason": "proposition_not_asserted",
                                   "paragraph_id": paragraph["paragraph_id"],
                                   "cue": cue["cue"], "relation": cue["relation"],
                                   "detail": "what follows the cue is a noun phrase, not a "
                                             "clause, so no conclusion node was created"})
                    continue
                obj = conclusion
            elif cue["relation"] == "cites":
                obj = _citation_object(mentions, cue)
                if obj is None:
                    continue
            else:
                obj = _pick_object(mentions, obj_from, sent_end, object_allowed, vocab,
                                   text, relation=cue["relation"], literals=literals)
                if obj is None:
                    issues.append({"reason": "no_object_for_cue",
                                   "paragraph_id": paragraph["paragraph_id"],
                                   "cue": cue["cue"], "relation": cue["relation"],
                                   "detail": "cue found but no typed object followed it in the "
                                             "same sentence"})
                    continue

            subject = reordered_subject
            if subject is None and (cue["relation"] in PROPOSITION_RELATIONS
                                    or cue["relation"] == "cites"):
                # "Our results support the conclusion that ..." -> the study is the
                # subject, not whatever noun happens to sit before the cue
                subject = _first_person_subject(text, sent_start, cue["start"])
                if subject is not None and subject["type"] not in subject_allowed:
                    subject = None
            if subject is None and reordered_subject is None:
                subject = _pick_subject(
                    mentions, cue["start"], sent_start, subject_allowed, vocab, text,
                    prefer="first" if cue["relation"] in PROPOSITION_RELATIONS else "last")
            if subject is None:
                # inverted word order: "compare SparseFormer with ...",
                # "evaluate SparseFormer on ...", "we reproduce SparseFormer at 26.9 BLEU"
                limit = value["start"] if value else obj["char_start"]
                cand = [m for m in mentions if m["type"] in subject_allowed
                        and m["char_start"] >= cue["end"] and m["char_end"] <= limit]
                if cand:
                    pick = min(cand, key=lambda m: m["char_start"])
                    subject = {"surface": pick["surface"],
                               "char_start": pick["char_start"],
                               "char_end": pick["char_end"], "type": pick["type"],
                               "mention_id": pick.get("mention_id"), "origin": "mention",
                               "confidence": pick.get("type_confidence", "medium"),
                               "instance": is_instance_surface(pick["surface"]),
                               "inverted": True}
            if subject is None:
                issues.append({"reason": "no_subject_for_cue",
                               "paragraph_id": paragraph["paragraph_id"],
                               "cue": cue["cue"], "relation": cue["relation"],
                               "detail": "no typed subject precedes or follows the cue in this "
                                         "sentence, so the relation is not asserted"})
                continue

            if obj["char_end"] <= subject["char_end"]:
                continue

            harvest(subject)
            harvest(obj)
            qualifiers = _qualifiers(text, obj["char_end"], sent_end, vocab,
                                     prefix_span=(sent_start, cue["start"]))
            scope = text[sent_start:sent_end]
            attribution = attribution_of(scope, cue["start"] - sent_start, vocab)

            draft = {
                "relation": cue["relation"],
                "cue": cue["cue"],
                "cue_span": [cue["start"], cue["end"]],
                "reversed_cue": cue["reversed"],
                "subject": subject,
                "object": obj,
                "literal": literal,
                "qualifiers": qualifiers,
                "attribution": attribution,
                "sentence_span": [sent_start, sent_end],
                "source_id": paragraph["source_id"],
                "paragraph_id": paragraph["paragraph_id"],
                "section": paragraph.get("section"),
                "paragraph_role": paragraph.get("role", "body"),
            }
            if conclusion is not None:
                pol, pos_hits, neg_hits = polarity_of(text[sent_start:sent_end], vocab)
                draft["conclusion"] = {
                    "proposition": conclusion["surface"],
                    "char_start": conclusion["char_start"],
                    "char_end": conclusion["char_end"],
                    "polarity": pol,
                    "polarity_evidence": {"positive_cues": pos_hits, "negative_cues": neg_hits},
                }
            drafts.append(draft)
            if len(drafts) >= max_edges:
                return drafts, derived, issues
    return drafts, derived, issues


def extract_document(paragraphs, mention_index, vocab, log=None):
    log = log or (lambda *a, **k: None)
    drafts, derived, issues = [], [], []
    for para in paragraphs:
        key = (para["source_id"], para["paragraph_id"])
        data = mention_index.get(key)
        if not data:
            continue
        para_drafts, para_derived, para_issues = extract_paragraph(para, data, vocab)
        drafts.extend(para_drafts)
        derived.extend(para_derived)
        issues.extend(para_issues)
    log(f"relation drafts: {len(drafts)} ({len(derived)} derived noun-phrase endpoints, "
        f"{len(issues)} skipped cues)")
    return drafts, derived, issues

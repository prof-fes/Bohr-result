"""One sentence -> a list of atomic claim drafts.

This is the part that decides what a claim *is*.  The rule is deliberately
conservative: a claim is a clause with one predicate, one subject and one object,
all three of which exist as character spans in the paper itself.  Anything the
splitter cannot resolve is not guessed -- it is recorded as a draft with a
`notes` entry and a missing role, and the quality layer reports it.

The steps, in order:

    mask      citations and parentheticals are blanked (offsets preserved, so a
              span taken from the masked text still indexes the real text)
    split     coordination, semicolons, participial result clauses and relative
              clauses become separate clauses; the elided subject of a right-hand
              clause is carried forward by name
    predicate the vocabulary's leftmost cue is the main verb; a reporting verb
              ("we show that ...") is a scope marker, and the complement clause
              is decomposed instead
    roles     subject = clause head before the verb; object = the remainder
              after trailing prepositional phrases are peeled off into
              qualifiers (dataset, metric, baseline, condition, setting)
    scope     first person -> this work; a cited work -> prior work
"""

from __future__ import annotations

import re

from . import model as M
from . import relations as R

# ---------------------------------------------------------------------------
# masking
# ---------------------------------------------------------------------------

_CITATION = re.compile(
    r"\[\s*\d{1,3}(?:\s*[,;\u2013-]\s*\d{1,3})*\s*\]")
_PAREN = re.compile(r"\([^()]{0,240}\)")


def mask_asides(text):
    """Blank citations and parentheticals, keeping every offset in place."""
    chars = list(text or "")
    asides = []
    for rx in (_CITATION, _PAREN):
        for m in rx.finditer(text):
            s, e = m.span()
            if "".join(chars[s:e]).strip() == "":
                continue
            asides.append({"span": [s, e], "text": m.group(0)})
            for i in range(s, e):
                if chars[i] not in "\n":
                    chars[i] = " "
    return "".join(chars), asides


# ---------------------------------------------------------------------------
# clause splitting
# ---------------------------------------------------------------------------

# (regex, kind, keep_connective).  `keep_connective` says whether the matched
# words are part of the right-hand clause: a relative pronoun ("which") is its
# subject, a gerund ("improving") is its predicate, "and"/"but" are neither.
_CONNECTORS = [
    (re.compile(r";\s*"), "semicolon", False),
    (re.compile(r",\s*(?=(?:and|but|while|whereas|yet|although|though|so|thus|therefore|"
                r"hence|consequently)\s)"), "conj", False),
    (re.compile(r",\s*(?=which\s+|who\s+)"), "relative", True),
    (re.compile(r"\s+(?=that\s+(?:is|are|was|were|include|includes|contain|contains|"
                r"has|have|uses|use|requires|require|allows|allow|consists|comprises|"
                r"improves|reduces|increases|achieves|achieve|outperforms|enables|"
                r"causes|leads|provides|defines|reaches|obtains)\b)"),
     "relative_that", True),
    (re.compile(r",\s*(?=(?:resulting in|leading to|yielding|giving|improving|reducing|"
                r"increasing|achieving|gaining|lowering|boosting|surpassing|exceeding|"
                r"cutting|saving|dispensing with|replacing|removing|enabling|allowing|"
                r"making|using|requiring|needing|offering|suggesting|indicating|"
                r"demonstrating|showing|implying)\b)"), "result", True),
    (re.compile(r"\s+(?=we\s+(?:performed|used|trained|evaluated|tested|applied|"
                r"ran|did|observe|observed|find|found|show|showed|compare|compared)\b)"),
     "new-subject", True),
    (re.compile(r"\s+\u2014\s+"), "emdash", False),
    (re.compile(r"\s+\u2013\s+"), "endash", False),
]

_CJK_CONNECTORS = re.compile(
    r"[；;]|[，,]\s*(?:但|但是|而|然而|同时|此外|因此|从而|并且|且|并|却|还|也|其中|"
    r"这表明|这说明|比|而在|却比)")

_CJK_VERBS = ("提出", "表明", "显示", "证明", "优于", "超过", "提升", "提高", "降低",
              "减少", "达到", "采用", "使用", "基于", "导致", "影响", "显著", "分别",
              "组成", "包含", "需要", "能够", "使得", "发现", "报告", "认为", "指出",
              "定义", "称为", "相关", "相比", "泛化", "失败", "花费")


def _has_predicate(text, s, e, vocab):
    if M.has_cjk(text[s:e]) and any(v in text[s:e] for v in _CJK_VERBS):
        return True
    return vocab.match_relation(text, s, e) is not None


def split_clauses(text, s, e, vocab, depth=0):
    """Split [s, e) into clause spans [(cs, ce, meta)]

    A split is kept only when both sides carry a predicate (or the right side is
    a result/relative clause whose verb the vocabulary knows).  That test is what
    keeps "recurrent and convolutional models" in one object instead of cutting
    every "and".
    """
    if depth > 3 or e - s < 12:
        return [(s, e, {"kind": "root"})]
    for rx, kind, keep in _CONNECTORS:
        for m in rx.finditer(text, s, e):
            left_end = m.start()
            right_start = m.end() if keep else m.end()
            if not keep and kind == "relative":
                right_start = m.end()
            if left_end - s < 8 or e - right_start < 6:
                continue
            if not _has_predicate(text, s, left_end, vocab):
                continue
            if kind == "result":
                right_ok = True
            else:
                right_ok = _has_predicate(text, right_start, e, vocab)
            if not right_ok:
                continue
            left = split_clauses(text, s, left_end, vocab, depth + 1)
            right = split_clauses(text, right_start, e, vocab, depth + 1)
            right[0] = (right[0][0], right[0][1],
                        dict(right[0][2], kind=kind, connector=m.group(0).strip()))
            return left + right
    if M.has_cjk(text[s:e]):
        m = _CJK_CONNECTORS.search(text, s, e)
        if m:
            left_end, right_start = m.start(), m.end()
            if left_end - s >= 6 and e - right_start >= 6 and \
                    _has_predicate(text, s, left_end, vocab):
                left = split_clauses(text, s, left_end, vocab, depth + 1)
                right = split_clauses(text, right_start, e, vocab, depth + 1)
                right[0] = (right[0][0], right[0][1],
                            dict(right[0][2], kind="cj-conj",
                                 connector=m.group(0).strip()))
                return left + right
    return [(s, e, {"kind": "root"})]


# ---------------------------------------------------------------------------
# role extraction
# ---------------------------------------------------------------------------

_LEAD_COORD = re.compile(r"^(?:and|but|or|so|yet|while|whereas|although|though)\s+",
                         re.I)

_LEAD_ADVERBS = re.compile(
    r"^(?:however|moreover|furthermore|in addition|additionally|thus|therefore|"
    r"hence|consequently|similarly|likewise|finally|first|second|third|"
    r"in contrast|by contrast|overall|notably|importantly|interestingly|"
    r"in particular|specifically|for example|for instance|in fact|indeed|"
    r"here|now|then|also|instead|nevertheless|nonetheless|meanwhile)\s*,?\s+",
    re.I)

_LEAD_PP = re.compile(
    r"^(in|on|for|with|using|during|under|by|after|before|given|across|"
    r"at|from|within|through|via|as|when|if|to)\b[^,]{0,80},\s*", re.I)

_LEAD_FRAME = re.compile(
    r"^(?:in this (?:paper|work|section|study)|in our (?:work|study)|"
    r"in the (?:next|following) section)\s+(?=(?:we|our|this|the)\b)", re.I)

_LEAD_PURPOSE = re.compile(
    r"^(?:in order )?to\s+[a-z]+\b.{0,110}?\s+(?=(?:we|our|this|that|the|these|its|"
    r"they|their|it)\b)", re.I)

_LEAD_SUBORD = re.compile(
    r"^(?:although|though|while|whereas|because|since|as|when|if|after|before|"
    r"unless|given that|provided that|in order to)\b[^,]{0,120},\s*", re.I)

_PRONOUN_SUBJECT = re.compile(
    r"^(?:it|its|this|these|those|they|their|them|such|which|who|whom|whose|that|"
    r"the former|the latter|the same|there)\b", re.I)

_FIRST_PERSON = re.compile(r"^(?:we|our|us|i)\b|^(?:本文|我们|本研究|本工作|本论文)", re.I)

_TRAIL_PP = re.compile(
    r"\s+(?P<prep>on|in|over|for|with|under|at|from|across|among|within|through|"
    r"via|using|by|than|compared to|compared with|relative to|versus|vs\.?|"
    r"against|when|if|unless|only if|provided that|given|after|before|during|"
    r"as reported|as shown)\s+",
    re.I)

_BASELINE_PREP = {"than", "compared to", "compared with", "relative to",
                  "versus", "vs", "vs.", "against", "over"}
_CONDITION_PREP = {"when", "if", "unless", "only if", "provided that", "given",
                   "after", "before", "during", "under"}
_DATASET_PREP = {"on", "over", "for", "across", "among"}

_OBJ_LEAD_PREP = re.compile(
    r"^(?:over|on|upon|than|against|compared to|compared with|relative to|"
    r"using|via|to|that|to be)\s+", re.I)

_LEAD_PREP_KIND = {
    "over": "baseline", "on": "baseline", "upon": "baseline", "than": "baseline",
    "against": "baseline", "compared to": "baseline", "compared with": "baseline",
    "relative to": "baseline", "using": "method", "via": "method",
}

_PASSIVE_RX = re.compile(r"\b(?:is|are|was|were|been|being|be)\s+(?P<p>[A-Za-z]+(?:ed|en))\b")


def _passive_unknown(text, cs, ce, vocab):
    """An English passive whose participle is outside the cue list.

    'Sentences were encoded using BPE' -> predicate 'were encoded', cue 'encoded'.
    Only used when the participle does not itself start a known cue, so
    'is composed of' and 'are trained on' keep their mapped relation.
    """
    for m in _PASSIVE_RX.finditer(text, cs, ce):
        if vocab.match_relation(text, m.start("p"), ce) is None:
            # m.start()/m.end() are already absolute: `pos` was passed to finditer
            return {"start": m.start(), "end": m.end("p"), "cue": m.group("p")}
    return None

_AUX_BEFORE = re.compile(r"(?:\b(?:is|are|was|were|be|been|being|has|have|had|"
                         r"can|could|will|would|may|might|must|should|does|do|did)\s+)$",
                         re.I)

_QUANT_OBJ = re.compile(
    r"^(?P<val>[0-9][0-9.,]*)\s*(?P<unit>%|percent|percentage points?|points?|pts?|"
    r"BLEU|Bleu|bleu|ROUGE[\w-]*|F1|accuracy|ppl|perplexity|x|\u00d7|M|B|K|"
    r"seconds?|minutes?|hours?|days?)?$")


def _trim(span, text):
    n = len(text)
    s = max(0, min(int(span[0]), n))
    e = max(0, min(int(span[1]), n))
    while s < e and text[s] in " \t\n,;:.\u2014\u2013-(":
        s += 1
    while e > s and text[e - 1] in " \t\n,;:.\u2014\u2013-)":
        e -= 1
    return [s, e]


def _strip_tail_conj(text, s, e):
    tail = text[s:e]
    m = re.search(r"(?:\s+(?:and|but|or|while|whereas|which|that|who))\s*$", tail, re.I)
    if m:
        return [s, s + m.start()]
    return [s, e]


def _extend_aux(text, ps):
    """Include a preceding auxiliary in the predicate ('are based on')."""
    head = text[max(0, ps - 12):ps]
    m = _AUX_BEFORE.search(head)
    if m:
        return ps - (len(head) - m.start())
    return ps


def extract_subject(text, cs, ps, notes):
    n = len(text)
    s, e = max(0, min(cs, n)), max(0, min(ps, n))
    conds = []
    for _ in range(3):
        head = text[s:e]
        if not head.strip():
            break
        m = _LEAD_COORD.match(head)
        if m:
            s += m.end()
            continue
        m = _LEAD_ADVERBS.match(head)
        if m:
            s += m.end()
            continue
        m = _LEAD_FRAME.match(head)
        if m:
            conds.append({"kind": "context", "value": m.group(0).strip(),
                          "span": [s, s + m.end()]})
            s += m.end()
            continue
        m = _LEAD_PURPOSE.match(head)
        if m:
            conds.append({"kind": "condition",
                          "value": m.group(0).rstrip(", ").strip(),
                          "span": [s, s + m.end()]})
            s += m.end()
            continue
        m = _LEAD_SUBORD.match(head)
        if m:
            conds.append({"kind": "condition",
                          "value": m.group(0).rstrip(", ").strip(),
                          "span": [s, s + m.end()]})
            s += m.end()
            continue
        m = _LEAD_PP.match(head)
        if m:
            conds.append({"kind": "condition",
                          "value": m.group(0).rstrip(", ").strip(),
                          "span": [s, s + m.end()]})
            s += m.end()
            continue
        break
    span = _trim([s, e], text)
    label = re.sub(r"\s{2,}", " ", text[span[0]:span[1]]).strip()
    resolution = "explicit"
    if not label:
        return {"label": "", "span": None, "type": "text", "resolution": "missing",
                "conditions": conds, "surface": ""}
    if _FIRST_PERSON.match(label):
        resolution = "first-person"
    elif _PRONOUN_SUBJECT.match(label) and len(label.split()) <= 5:
        resolution = "pronoun"
    return {"label": label, "span": span, "type": R.type_of(label, text[cs:e]),
            "resolution": resolution, "conditions": conds, "surface": label}


def extract_object(text, pe, ce, notes):
    n = len(text)
    s, e = max(0, min(pe, n)), max(0, min(ce, n))
    quals = []
    head = text[s:e]
    m = re.match(r"^\s*(?:that|to|of|whether)\s+", head, re.I)
    if m:
        s += m.end()
    for _ in range(4):
        chunk = text[s:e]
        if len(chunk.strip()) < 3:
            break
        matches = list(_TRAIL_PP.finditer(chunk))
        if not matches:
            break
        m = matches[-1]
        prep = (m.group("prep") or "").lower()
        pp_start = s + m.start()
        pp_end = e
        obj_end = s + m.start()
        obj_text = text[s:obj_end].strip()
        pp_text = text[pp_start:pp_end].strip()
        if len(obj_text) < 2 or len(pp_text) < 3:
            break
        # do not strand a preposition at the end of the object
        last_word = (re.findall(r"[A-Za-z\u4e00-\u9fff-]+", obj_text) or [""])[-1].lower()
        if last_word in {"based", "due", "compared", "according", "together",
                         "instead", "rather", "such", "as", "solely", "only",
                         "mainly", "largely", "similar", "equal", "relative"}:
            break
        if prep in _BASELINE_PREP:
            kind = "baseline"
        elif prep in _CONDITION_PREP:
            kind = "condition"
        elif prep in _DATASET_PREP:
            kind = "dataset_or_metric"
        elif prep in ("by", "with"):
            kind = "quantity" if re.search(r"\d", pp_text) else "setting"
        elif prep == "using":
            kind = "method"
        else:
            kind = "context"
        quals.append({"kind": kind, "prep": prep, "value": pp_text,
                      "span": [pp_start, pp_end]})
        e = obj_end
    span = _trim(_strip_tail_conj(text, s, e), text)
    label = re.sub(r"\s{2,}", " ", text[span[0]:span[1]]).strip()
    # "improves over X" / "achieves on X": the leading preposition belongs to the
    # verb, not to the object
    lm = _OBJ_LEAD_PREP.match(label)
    if lm and len(label) - lm.end() > 2:
        removed = label[:lm.end()]
        kind = _LEAD_PREP_KIND.get(removed.strip().lower())
        span = _trim([span[0] + lm.end(), span[1]], text)
        label = text[span[0]:span[1]]
        if kind:
            quals.append({"kind": kind, "prep": "lead",
                          "value": removed.strip().rstrip(","), "span": [span[0], span[0]]})
    if re.match(r"^(?:is|are|was|were|be|been|being|has|have|had)\b", label, re.I):
        # the "object" is the auxiliary of a passive: there is no object here
        label = ""
        span = None
    obj = {"label": label, "span": span if label else None,
           "type": R.type_of(label, text[pe:ce]), "quals": quals,
           "value": None, "unit": "", "metric": ""}
    lead_num = re.match(r"^(?P<val>[0-9][0-9.,]*)\s*(?P<unit>%|percent|"
                        r"percentage points?|points?|pts?|BLEU|ROUGE[\w-]*|F1|"
                        r"perplexity|accuracy|x|\u00d7)?(?![A-Za-z0-9])", label)
    mq = _QUANT_OBJ.match(label)
    if mq:
        obj["type"] = "quantity"
        obj["value"] = mq.group("val").replace(",", "")
        obj["unit"] = (mq.group("unit") or "").strip()
    elif lead_num and (lead_num.group("unit") or re.search(r"\d", label)):
        obj["type"] = "quantity"
        obj["value"] = lead_num.group("val").replace(",", "")
        obj["unit"] = (lead_num.group("unit") or "").strip()
    elif re.search(r"\d", label):
        # "a BLEU score of 41.8", "an accuracy of 91%" -> a measurement
        num = re.search(r"\d[\d.,]*", label)
        metric = None
        for mt in R.METRICS:
            if re.search(rf"\b{re.escape(mt)}\b", label, re.I):
                metric = mt
                break
        if num and metric:
            obj["type"] = "quantity"
            obj["value"] = num.group(0).replace(",", "")
            obj["unit"] = metric
            obj["metric"] = metric
    return obj


# ---------------------------------------------------------------------------
# qualifier mining over a whole sentence
# ---------------------------------------------------------------------------

_SETTING_RX = re.compile(
    r"(?P<name>learning rate|batch size|batch|epochs?|steps?|heads?|layers?|d_?model|"
    r"dropout|warm-?up steps?|beam size|max(?:imum)? length|precision|"
    r"hidden size|embedding size)\s*(?:of|=|:|is|was|were|are)?\s*"
    r"(?P<val>[0-9][0-9.,eE+\-]*(?:\s*(?:%|k|K|M))?)", re.I)

_QUANTITY_RX = re.compile(
    r"(?P<prep>\bby|of|with|at|to)\s+(?P<val>[0-9][0-9.,]*)\s*"
    r"(?P<unit>%|percent|percentage points?|points?|pts?|BLEU|Bleu|bleu|"
    r"seconds?|minutes?|hours?|days?|x|\u00d7|M|B|K)?")

_BASELINE_RX = re.compile(
    r"(?:than|compared (?:to|with)|relative to|versus|vs\.?|against|over)\s+"
    r"(?P<np>(?:the\s+)?[A-Za-z0-9][\w\-.+'/]*(?:\s+[\w\-.+'/]+){0,5})", re.I)

_CONDITION_RX = re.compile(
    r"\b(?:only if|if|when|unless|provided that|in the (?:low|high)-resource setting|"
    r"under (?:the )?[^,.;]{3,60}|in (?:the )?case of [^,.;]{3,60})\b", re.I)


def mine_qualifiers(text, s, e, vocab, known_datasets, known_metrics):
    out = []
    window = text[s:e]
    for m in _SETTING_RX.finditer(window):
        out.append({"kind": "setting", "name": m.group("name").lower(),
                    "value": m.group(0).strip(), "span": [s + m.start(), s + m.end()]})
    for m in _QUANTITY_RX.finditer(window):
        out.append({"kind": "quantity", "value": m.group(0).strip(),
                    "number": m.group("val"), "unit": (m.group("unit") or "").strip(),
                    "span": [s + m.start(), s + m.end()]})
    for m in _BASELINE_RX.finditer(window):
        np_ = _trim([s + m.start("np"), s + m.end("np")], text)
        label = text[np_[0]:np_[1]]
        if len(label.split()) >= 1 and label.lower() not in ("the", "a", "an"):
            out.append({"kind": "baseline", "value": label, "span": np_})
    for m in _CONDITION_RX.finditer(window):
        out.append({"kind": "condition", "value": m.group(0).strip(),
                    "span": [s + m.start(), s + m.end()]})
    low = window.lower()
    for d in known_datasets:
        for m in re.finditer(re.escape(d), low):
            out.append({"kind": "dataset", "value": window[m.start():m.end()],
                        "span": [s + m.start(), s + m.end()]})
    for mt in known_metrics:
        for m in re.finditer(rf"\b{re.escape(mt)}\b", low):
            out.append({"kind": "metric", "value": window[m.start():m.end()],
                        "span": [s + m.start(), s + m.end()]})
    seen, uniq = set(), []
    for q in out:
        q.setdefault("kind", "context")
        key = (q["kind"], str(q.get("value", "")).lower())
        if key in seen:
            continue
        seen.add(key)
        uniq.append(q)
    return uniq


# ---------------------------------------------------------------------------
# scope
# ---------------------------------------------------------------------------

_ATTRIBUTION_START = re.compile(
    r"^(?P<who>[A-Z][A-Za-z\-']+(?:\s+(?:et al\.?|and\s+[A-Z][A-Za-z\-']+))?"
    r"\s*(?:\(\s*\d{4}\s*\))?)\s+(?:show|shows|showed|found|finds|report|reports|"
    r"demonstrate|demonstrates|propose|proposes|argue|argues)")
_PRIOR_WORK = re.compile(
    r"^(?:previous|prior|earlier|existing|recent)\s+(?:work|studies|research|methods?)",
    re.I)
_COMMON_KNOWLEDGE = re.compile(
    r"^(?:it is (?:well[- ]known|known|generally)|commonly|generally|typically|"
    r"traditionally)\b", re.I)


def _scope_of(text, cs, subject, asides):
    head = text[cs:cs + 160]
    if subject.get("resolution") == "first-person":
        return "this_work", None
    m = _ATTRIBUTION_START.match(head)
    if m and not _FIRST_PERSON.match(m.group("who")):
        return "prior_work", m.group("who")
    m = _PRIOR_WORK.match(head)
    if m:
        return "prior_work", m.group(0)
    if _COMMON_KNOWLEDGE.match(head):
        return "common_knowledge", None
    for a in asides:
        if abs(a["span"][0] - cs) <= 2 and re.match(r"^\[\s*\d", a["text"]):
            return "prior_work", a["text"]
    return "unclear", None


# ---------------------------------------------------------------------------
# draft assembly
# ---------------------------------------------------------------------------

_CAPTION_START = re.compile(r"^\s*(?:figure|fig\.|table|tab\.|algorithm)\s*\d+[a-z]?\s*[:.]",
                            re.I)


def _reporting_embed(masked, pe, ce, vocab):
    """Look for the claim inside a reporting verb's complement.

    Returns (subject_hint, predicate_start, predicate_end, kind) or None.
      "we show that X improves Y"        -> complement is a clause
      "experiments show X to be superior" -> complement is 'X be superior'
    """
    tail = masked[pe:ce]
    m = re.search(r"\b(?:that|which)\b", tail, re.I)
    if m:
        start = pe + m.end()
        if vocab.match_relation(masked, start, ce):
            return {"kind": "clause", "start": start}
    m = re.search(r"\bto be\b", tail, re.I)
    if m:
        np_start = pe
        np_end = pe + m.start()
        np_ = masked[np_start:np_end]
        if len(np_.strip()) >= 2:
            return {"kind": "to_be", "subject_span": [np_start, np_end],
                    "start": pe + m.start(), "be_end": pe + m.end()}
    return None


_DEMONSTRATIVE = re.compile(
    r"^(?:such|these|those|this|the same|both|each of the|the former|the latter|"
    r"it|they|its|their)\s+(?P<core>.+)$", re.I)


def resolve_demonstrative(label, prev_subject=None, prev_object=None):
    """'such attention mechanisms' -> the previous mention it repeats.

    Only a mention whose head noun appears verbatim in the candidate is used, so
    the resolution is inspectable: the antecedent span is recorded on the claim.
    """
    m = _DEMONSTRATIVE.match((label or "").strip())
    if not m:
        return None
    core = m.group("core").strip().rstrip(".,;:")
    core_tokens = [t for t in re.findall(r"[A-Za-z][A-Za-z0-9\-]+", core.lower())
                   if t not in ("the", "a", "an", "of", "and", "in", "on", "for")]
    if not core_tokens:
        return None
    for cand in (prev_subject, prev_object):
        if not cand or not cand.get("label") or not cand.get("span"):
            continue
        cand_low = cand["label"].lower()
        if all(tok in cand_low for tok in core_tokens[-2:]):
            return cand
    return None


def decompose_sentence(unit, sent, vocab, datasets=(), metrics=(), opts=None,
                       ctx=None):
    """One sentence -> claim drafts.  Never invents a role it cannot find.

    `ctx` carries the last subject/object of the *previous block* so that a
    paragraph split by the PDF (a sentence that starts mid-clause in the next
    block) can still resolve its antecedent -- and says that it did.
    """
    opts = opts or {}
    ctx = ctx or {}
    text = unit["text"]
    s, e = sent["start"], sent["end"]
    if _CAPTION_START.match(text[s:e]) and (e - s) < 400:
        return []
    # a footnote number glued to the first word ("4To illustrate ...") and a
    # bullet marker ("• GPT is trained ...") are not part of the claim
    fm = re.match(r"^[\u2022\u00b7\u25e6\u25aa\u2023*\-\u2013\u2014\s]+", text[s:e])
    if fm and fm.end():
        s = s + fm.end()
    fm = re.match(r"^\d{1,2}(?=[A-Z][a-z])", text[s:e])
    if fm:
        s = s + fm.end()
    masked, asides = mask_asides(text)
    drafts = []
    clauses = split_clauses(masked, s, e, vocab)
    if not clauses:
        return drafts
    prev_subject, prev_object = None, None
    for cs, ce, meta in clauses:
        seg = masked[cs:ce]
        if len(seg.strip()) < 12:
            continue
        notes = {}
        hit = vocab.match_relation(masked, cs, ce)
        pas = _passive_unknown(masked, cs, ce, vocab)
        if pas is not None and (hit is None or pas["start"] < hit["span"][0]):
            und = vocab.relation_by_id("undergoes") or vocab.fallback()
            hit = {"relation": und, "cue": pas["cue"],
                   "span": [pas["start"], pas["end"]], "negated": False,
                   "polarity": 1, "mapped": True, "weak": False}
            notes["passive_unknown"] = True
        if hit is None:
            continue
        rel = hit["relation"]
        ps, pe = hit["span"]
        ps = _extend_aux(masked, ps)
        subject_hint = None
        attribution = None
        if rel.get("id") == "reports" and not hit["negated"]:
            embed = _reporting_embed(masked, pe, ce, vocab)
            if embed and embed["kind"] == "clause":
                inner = vocab.match_relation(masked, embed["start"], ce)
                if inner is not None:
                    attribution = {"verb": hit["cue"],
                                   "reported_by": (prev_subject or {}).get("label") or
                                   text[cs:ps].strip(),
                                   "span": [hit["span"][0], hit["span"][1]]}
                    hit = dict(inner)
                    rel = inner["relation"]
                    ps, pe = hit["span"]
                    cs = embed["start"]
                    # include the auxiliary that belongs to the inner predicate
                    ps = _extend_aux(masked, ps)
            elif embed and embed["kind"] == "to_be":
                attribution = {"verb": hit["cue"],
                               "reported_by": text[cs:ps].strip(),
                               "span": [hit["span"][0], hit["span"][1]]}
                subject_hint = _trim(embed["subject_span"], masked)
                # the embedded predicate is the copula: "X to be Y"
                be_rel = vocab.relation_by_id("hasProperty") or vocab.fallback()
                hit = {"relation": be_rel, "cue": "be",
                       "span": [embed["be_end"] - 2, embed["be_end"]],
                       "negated": False, "polarity": 1, "mapped": True, "weak": True}
                rel = be_rel
                ps, pe = hit["span"]
                cs = subject_hint[0]
        if subject_hint is not None:
            subject = {"label": masked[subject_hint[0]:subject_hint[1]],
                       "span": subject_hint, "type": "text", "resolution": "embedded",
                       "conditions": [], "surface": masked[subject_hint[0]:subject_hint[1]]}
        else:
            subject = extract_subject(masked, cs, ps, notes)
        # "such X", "these X", "this X": resolve to the mention it repeats
        demo = resolve_demonstrative(subject.get("label") or "",
                                    prev_subject, prev_object)
        if demo is None:
            demo = resolve_demonstrative(subject.get("label") or "",
                                         ctx.get("prev_subject"),
                                         ctx.get("prev_object"))
        if demo is not None:
            subject = dict(subject)
            subject["resolution"] = "demonstrative"
            subject["antecedent"] = {"label": demo["label"], "span": demo["span"],
                                      "block_id": demo.get("block_id") or unit["block_id"]}
            subject["type"] = demo.get("type") or subject.get("type")
            notes["demonstrative_resolved"] = True
        if subject["resolution"] in ("missing", "pronoun"):
            # a relative clause ("dataset, which contains ...") talks about the
            # noun before it, not about the clause's subject
            if meta.get("kind") in ("relative", "relative_that") and prev_object and \
                    prev_object.get("label"):
                ante = prev_object
            else:
                ante = prev_subject or ctx.get("prev_subject")
            if ante and ante.get("span"):
                subject = dict(subject)
                subject["resolution"] = "elided" if meta.get("kind") in ("result",) \
                    else "pronoun"
                subject["antecedent"] = {"label": ante["label"], "span": ante["span"],
                                          "block_id": ante.get("block_id") or unit["block_id"]}
                subject["label"] = ante["label"]
                subject["type"] = ante.get("type") or subject.get("type")
            elif meta.get("kind") in ("result", "relative", "relative_that") and \
                    prev_object and prev_object.get("label"):
                subject = dict(subject)
                subject["resolution"] = "relative" if meta.get("kind") != "result" \
                    else "elided"
                subject["antecedent"] = {"label": prev_object["label"],
                                         "span": prev_object.get("span"),
                                         "block_id": unit["block_id"]}
                subject["label"] = prev_object["label"]
                subject["type"] = prev_object.get("type") or subject.get("type")
        if subject.get("resolution") in ("missing", "pronoun") and \
                not (subject.get("antecedent") or {}).get("label"):
            # nothing to attach the pronoun to: do not emit a claim about "it"
            continue
        obj = extract_object(masked, pe, ce, notes)
        passive = bool(re.match(r"\s*(?:is|are|was|were|be|been|being)\s+\w+(?:ed|en)\b",
                                masked[ps:ps + 24], re.I))
        if passive and rel.get("id") == "outperforms" and obj.get("label"):
            subject, obj = obj, subject
            notes["passive_inverted"] = True
        elif passive:
            notes["passive"] = True

        if subject.get("resolution") == "first-person":
            subject = dict(subject)
            surface = subject["label"]
            subject["surface"] = surface
            m_our = re.match(r"^our\s+(\S.*)$", surface, re.I)
            if m_our and len(m_our.group(1).split()) <= 6:
                # "our big model" and "our model" are different subjects
                subject["label"] = "this work's " + m_our.group(1).strip()
            else:
                subject["label"] = "this work"
            subject["type"] = "method"

        qualifiers = mine_qualifiers(masked, s, e, vocab, datasets, metrics)
        for q in list(obj.get("quals") or []) + list(subject.get("conditions") or []):
            q.setdefault("kind", "context")
            qualifiers.append(q)
        qualifiers = dedupe_qualifiers(qualifiers)
        scope, who = _scope_of(masked, cs, subject, asides)
        if attribution and scope == "unclear":
            scope = _attribution_scope(attribution.get("reported_by") or "")
        hedge_level, hedge_cues = R.hedge_level(seg)
        numbers = M.numbers_in(masked[cs:ce])
        predicate_surface = masked[ps:pe].strip()
        draft = {
            "unit_id": unit["block_id"],
            "page": unit["page"],
            "section_id": unit.get("section_id"),
            "section_title": unit.get("section_title"),
            "role": unit.get("role"),
            "sentence_span": [s, e],
            "clause_span": [cs, ce],
            "subject": subject,
            "predicate": {
                "cue": hit["cue"], "span": [ps, pe],
                "surface": predicate_surface,
                "relation_id": rel.get("id"), "iri": rel.get("iri"),
                "label": rel.get("label"), "label_zh": rel.get("label_zh"),
                "kind": rel.get("kind"), "negated": hit["negated"],
                "polarity": hit["polarity"], "mapped": hit["mapped"],
                "weak": hit["weak"],
            },
            "object": obj,
            "qualifiers": qualifiers,
            "numbers": numbers,
            "scope": scope,
            "attributed_to": who,
            "attribution": attribution,
            "hedge": {"level": hedge_level, "cues": hedge_cues},
            "render": _render(subject, hit, obj, predicate_surface),
            "notes": notes,
        }
        if obj.get("label"):
            prev_object = dict(obj, block_id=unit["block_id"])
        if subject.get("span") and subject.get("label"):
            prev_subject = dict(subject, block_id=unit["block_id"])
        drafts.append(draft)
    return drafts


def _attribution_scope(reported_by):
    """A reporting verb's subject decides whose claim it is."""
    who = (reported_by or "").strip()
    if not who:
        return "unclear"
    if re.match(r"^(?:we|our|this (?:paper|work|study)|the authors)\b", who, re.I):
        return "this_work"
    if re.match(r"^(?:experiments?|results?|analys[ie]s|table|figure|fig\.|tab\.|"
                r"ablations?|evaluations?|studies|tests)\b", who, re.I):
        return "this_work"
    if re.match(r"^[A-Z][A-Za-z\-']+\s+(?:et al\.?|and\s+[A-Z])", who) or \
            re.search(r"\(\s*\d{4}\s*\)", who) or re.match(r"^\[\s*\d", who):
        return "prior_work"
    return "unclear"


def dedupe_qualifiers(quals):
    """Drop a shorter value that a longer value of the same kind subsumes."""
    by_kind = {}
    for q in quals or []:
        q.setdefault("kind", "context")
        by_kind.setdefault(q["kind"], []).append(q)
    out = []
    for kind, items in by_kind.items():
        kept = []
        for q in sorted(items, key=lambda x: -len(str(x.get("value") or ""))):
            val = str(q.get("value") or "").lower()
            if kind in ("dataset", "metric") and any(
                    val and val in str(k.get("value") or "").lower() for k in kept):
                continue
            if any(str(k.get("value") or "").lower() == val for k in kept):
                continue
            kept.append(q)
        out.extend(kept)
    out.sort(key=lambda q: (q.get("span") or [0])[0])
    return out


def _render(subject, hit, obj, surface=""):
    subj = (subject.get("label") or "").strip() or "it"
    cue = (surface or hit["cue"] or "").strip()
    if re.match(r"^[a-z]+ing\b", cue) and (hit.get("relation") or {}).get("label"):
        cue = hit["relation"]["label"]
    if cue == "be":
        cue = "are" if re.search(r"\bmodels\b|\bthey\b|\bthese\b", subj, re.I) else "is"
    if subj.lower() in ("this work", "this paper") or subj.lower().startswith("this work's"):
        cue = _present_tense(cue)
        if cue in ("are", "were", "was"):
            cue = "is"
    elif re.match(r"^[a-z]+$", cue) and not _is_plural(subj):
        cue = _present_tense(cue)
    if hit.get("negated") and not re.search(r"\b(?:not|n't)\b", cue):
        cue = f"does not {cue}"
    o = (obj.get("label") or "").strip()
    if not o:
        return f"{subj} {cue}"
    return f"{subj} {cue} {o}"


def _is_plural(label):
    low = (label or "").strip().lower()
    if re.search(r"\b(?:models?|networks?|layers?|heads?|we|they|experiments?|results?)\b", low):
        return True
    if " and " in low:
        return True
    return False


def _present_tense(phrase):
    """'trained on' -> 'trains on', 'achieved' -> 'achieves', 'is' stays."""
    if M.has_cjk(phrase):
        return phrase
    words = phrase.split()
    if not words:
        return phrase
    head = words[0]
    low = head.lower()
    if low in ("is", "are", "has", "have", "was", "were", "does", "did"):
        return phrase
    if low.endswith("ing"):
        words[0] = head
        return " ".join(words)
    if low.endswith("ied"):
        words[0] = head[:-3] + "ies"
    elif low.endswith("ed") and len(head) > 3:
        stem = head[:-2] if not head[-3] == head[-4:-3] else head[:-3]
        words[0] = stem + ("es" if stem.endswith(("s", "x", "ch", "sh")) else "s")
    elif low.endswith("s"):
        words[0] = head
    else:
        words[0] = head + ("es" if low.endswith(("s", "x", "ch", "sh", "o")) else "s")
    return " ".join(words)

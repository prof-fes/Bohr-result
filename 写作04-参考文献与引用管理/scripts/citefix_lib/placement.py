"""Where a citation sits, not just whether it exists.

The failure this module looks for is the one a reference manager cannot see: the
sentence says ``we improve BLEU by 2.3 points`` and the citation lives at the end
of the paragraph, three sentences later, attached to nothing in particular.  The
number is supported by nobody, and the reader cannot tell which of the four
papers in ``[12-15]`` supports it.

Two question types come out of that:

``claim_without_support``
    the sentence makes a checkable claim (a number with a unit or a percent, a
    first/novel/state-of-the-art assertion) and no marker sits in it.  A citation
    in the *following* sentence is not support for this one.

``paragraph_tail_citation``
    a marker ends a paragraph that contains more than one claim, so the reader
    cannot attribute it.  The audit names the claim sentence it most plausibly
    belongs to -- and says it is a suggestion, because only the author knows.

Neither finding is applied automatically.  Moving a citation is an authorial
decision; this module produces the evidence for it.
"""
import re

from . import manuscript as M
from . import textutil as T

QUANT_CLAIM_RE = re.compile(
    r"(?:\d+(?:\.\d+)?\s*(?:%|\uff05|percent|fold|\u500d)|"
    r"\d+(?:\.\d+)?\s*(?:BLEU|F1|mAP|AUC|RMSE|MAE|accuracy|precision|recall|pp)\b|"
    r"\bp\s*[<>=]\s*0?\.\d+|"
    r"\u63d0\u9ad8\u4e86?\s*\d|\u964d\u4f4e\u4e86?\s*\d|\u589e\u52a0\u4e86?\s*\d|\u51cf\u5c11\u4e86?\s*\d)",
    re.I)

NOVELTY_CLAIM_RE = re.compile(
    r"\b(?:first|novel|state[- ]of[- ]the[- ]art|for the first time|unprecedented|"
    r"best[- ]known|outperform\w*|surpass\w*|superior to)\b|"
    r"\u9996\u6b21|\u9996\u521b|\u63d0\u51fa\u4e86?|\u65b0\u578b|\u6700\u4f18|\u8d85\u8d8a|\u4f18\u4e8e",
    re.I)

ATTRIBUTION_RE = re.compile(
    r"\b(?:propose[sd]?|present(?:s|ed)?|show(?:s|ed|n)?|demonstrat\w+|found|report(?:s|ed)?|"
    r"observ\w+|argu\w+|suggest\w*|indicat\w+|conclud\w+)"
    r"|\u8868\u660e|\u6307\u51fa|\u8ba4\u4e3a|\u53d1\u73b0|\u8bc1\u660e|\u63d0\u51fa", re.I)

HEDGE_RE = re.compile(r"\b(?:may|might|could|suggest\w*|likely|appears?|seems?|approximately)\b"
                      r"|\u53ef\u80fd|\u5927\u81f4|\u7ea6", re.I)

# A sentence that reports this paper's own result does not need an external
# source, and flagging it would teach the user to ignore the audit.
OWN_WORK_RE = re.compile(
    r"\bwe (?:propose|present|introduce|show|demonstrate|report|find|achieve|obtain|"
    r"develop|design|build|train|release|evaluate|use|apply)\b"
    r"|\bour\b"
    r"|\bthis (?:paper|work|study)\b"
    r"|\u672c\u6587|\u672c\u7814\u7a76|\u6211\u4eec(?:\u63d0\u51fa|\u8bbe\u8ba1|\u5b9e\u73b0|\u53d1\u73b0|\u8bc1\u660e)",
    re.I)

# Sentences that cite a body of work rather than a specific finding ("both
# approaches are now standard").  They share no vocabulary with any single
# reference by construction, so scoring them as weak support is noise.
GENERIC_CITE_RE = re.compile(
    r"\b(?:both|several|many|most|various|numerous|a number of|widely|commonly|"
    r"standard|typical|generally|has been|have been|is known|well[- ]known)\b",
    re.I)


def audit(ms, plan, lib, options=None):
    """Return a list of placement findings, each with a sentence-span evidence."""
    opts = options or {}
    findings = []
    findings.extend(_claims_without_support(ms))
    findings.extend(_paragraph_tail(ms))
    findings.extend(_multi_citation(ms, plan))
    findings.extend(_caption_only(ms, plan))
    findings.extend(_heading_markers(ms))
    findings.extend(_dangling(plan))
    for f in findings:
        f.setdefault("applied", False)
    return _dedupe_findings(findings)


def _claims_without_support(ms):
    out = []
    for b in ms.blocks:
        if b.kind in ("heading", "code") or b.is_ref_entry:
            continue
        if not b.sent_spans:
            continue
        for i, (s, e) in enumerate(b.sent_spans):
            sent = b.text[s:e]
            if _has_marker_span(b.markers, s, e):
                continue
            quant = QUANT_CLAIM_RE.search(sent)
            novel = NOVELTY_CLAIM_RE.search(sent)
            if not (quant or novel):
                continue
            if _is_citation_carrier(sent):
                continue
            if OWN_WORK_RE.search(sent):
                continue          # the paper's own numbers, not an external claim
            kind = "quantitative" if quant else "novelty"
            out.append({
                "kind": "claim_without_support", "severity": "high" if quant else "medium",
                "block_id": b.bid, "sentence_id": i, "section": b.section,
                "evidence": T.ellipsis(sent, 240),
                "claim_type": kind,
                "matched": (quant or novel).group(0),
                "suggestion": "attach a citation to this sentence (or state that the number is this work's own result)",
                "needs_human": True,
            })
    return out


def _paragraph_tail(ms):
    out = []
    for b in ms.blocks:
        if b.kind in ("heading", "code") or b.is_ref_entry or not b.markers or not b.sent_spans:
            continue
        last = b.markers[-1]
        if b.sent_spans:
            s, e = b.sent_spans[-1]
            marker_sentence = T.sentence_of(b.sent_spans, last.start)
            if marker_sentence < len(b.sent_spans) - 1:
                continue
        claims = []
        for i, (s, e) in enumerate(b.sent_spans):
            sent = b.text[s:e]
            if QUANT_CLAIM_RE.search(sent) or NOVELTY_CLAIM_RE.search(sent):
                claims.append(i)
        other_cites = len(b.markers) - 1
        if len(claims) < 2 and not (claims and len(b.sent_spans) >= 3 and other_cites == 0):
            continue
        if len(b.markers) != 1:
            continue
        target = claims[0] if claims else 0
        ts, te = b.sent_spans[target]
        out.append({
            "kind": "paragraph_tail_citation", "severity": "medium",
            "block_id": b.bid, "sentence_id": T.sentence_of(b.sent_spans, last.start),
            "section": b.section,
            "evidence": T.ellipsis(b.text, 300),
            "marker": last.raw, "claim_sentences": claims,
            "suggested_sentence_id": target,
            "suggested_anchor": T.ellipsis(b.text[ts:te], 160),
            "suggestion": "the marker ends a paragraph with %d claim sentence(s); %s it after the claim it actually supports"
                          % (len(claims), "consider moving"),
            "needs_human": True,
        })
    return out


def _multi_citation(ms, plan):
    out = []
    for mk in ms.markers:
        n = len(mk.resolved or mk.numbers or [])
        if n >= 4:
            out.append({
                "kind": "multi_citation", "severity": "low",
                "block_id": mk.block_id, "sentence_id": mk.sentence_id, "section": mk.section,
                "marker": mk.raw, "count": n,
                "evidence": T.ellipsis(ms.sentence_text(mk), 200),
                "suggestion": "one group of %d references rarely supports every clause; split it per claim" % n,
                "needs_human": True,
            })
    return out


def _caption_only(ms, plan):
    cited_in = {}
    for mk in plan.markers:
        b = ms.block(mk.block_id)
        cap = bool(b and M.is_caption(b))
        for rid in mk.resolved:
            cited_in.setdefault(rid, {"caption": 0, "text": 0})
            cited_in[rid]["caption" if cap else "text"] += 1
    out = []
    for rid, d in cited_in.items():
        if d["caption"] and not d["text"]:
            out.append({
                "kind": "caption_only_citation", "severity": "medium",
                "records": [rid],
                "suggestion": "this work is cited only in a figure/table caption; the text never introduces it",
                "needs_human": True, "applied": False,
            })
    return out


def _heading_markers(ms):
    return [{"kind": "citation_in_heading", "severity": "low", "block_id": b.bid,
             "evidence": T.ellipsis(b.text, 120),
             "suggestion": "headings are not usually the place for a citation",
             "needs_human": True}
            for b in ms.blocks if b.kind == "heading" and b.markers]


def _dangling(plan):
    out = []
    for p in plan.problems:
        if p.get("kind") in ("number_out_of_range", "unknown_key", "unknown_author_year"):
            out.append({
                "kind": "dangling_citation", "severity": "high",
                "block_id": p.get("block_id", ""),
                "marker": p.get("marker", ""),
                "detail": p.get("detail") or "%s %s" % (p.get("key") or p.get("name"), p.get("year")),
                "suggestion": "the marker points at nothing in the library; the text was left unchanged",
                "needs_human": True,
            })
    return out


def _has_marker_span(markers, s, e):
    for m in markers:
        if m.start >= s and m.end <= e:
            return True
    return False


def _is_citation_carrier(sent):
    """'as shown in Fig. 3' is a pointer, not a claim that needs a new source."""
    return bool(re.search(r"\b(?:Fig\.?|Figure|Table|Eq\.?|Section|Appendix)\s*\d", sent))


def _dedupe_findings(findings):
    seen = set()
    out = []
    for f in findings:
        key = (f["kind"], f.get("block_id"), f.get("sentence_id"), f.get("marker"),
               tuple(f.get("records") or []))
        if key in seen:
            continue
        seen.add(key)
        out.append(f)
    order = {"high": 0, "medium": 1, "low": 2}
    out.sort(key=lambda f: (order.get(f.get("severity", "low"), 3), f.get("block_id", ""),
                            f.get("sentence_id") or 0))
    return out


def summary(findings):
    counts = {}
    for f in findings:
        counts[f["kind"]] = counts.get(f["kind"], 0) + 1
    return {"total": len(findings), "by_kind": counts,
            "needs_human": sum(1 for f in findings if f.get("needs_human"))}

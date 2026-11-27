"""Task questions -> answers, with the claims and quotes that support them.

The task text is often "answer these questions, and say where the answer comes
from".  This module answers only from claims that already carry evidence: a
question with no supported claim is reported as `not_reported`, with the closest
passages the reader should check.  That is a finding, not a failure -- inventing
an answer from background knowledge is the one thing the skill must never do.

Answer records keep the question's own wording, the claim ids used, the quotes,
the page/block locators, and a status:

    answered              a claim covers the question and its evidence is grade A-C
    partially_answered    the claim is relevant but the evidence is wider than the answer
    not_reported          the paper does not state it (with where_to_look)
    refused               the question is outside the paper / not a reading task
"""

from __future__ import annotations

import math
import re

from . import model as M

_Q_LINE = re.compile(r"^\s*(?:[-*\u2022]|\d{1,2}[.)\u3001]|\(\d{1,2}\))\s+(.{8,400})$")
_QUESTION_MARK = re.compile(r"[?\uff1f]\s*$")

VALUE_CUES = re.compile(
    r"how (?:much|many)|what (?:value|score|number|result|accuracy|bleu)|to what extent|"
    r"多少|几个|几%|数值|分数|成绩|准确率|是多少|多大|"
    r"(?:提升|提高|降低|减少|下降|增加|达到|取得)(?:了)?多少", re.I)
COMPARE_CUES = re.compile(
    r"compar|better|worse|outperform|surpass|versus|\bvs\b|difference|"
    r"相比|比较|优于|差距|对比|哪个更", re.I)
METHOD_CUES = re.compile(
    r"\bhow\b|what (?:method|approach|architecture|model|algorithm)|"
    r"which (?:method|model|technique)|如何|怎么|方法|架构|模型|算法|采用", re.I)
DATA_CUES = re.compile(
    r"\bdata\b|dataset|corpus|benchmark|training set|数据|数据集|语料|基准", re.I)
WHY_CUES = re.compile(r"\bwhy\b|reason|因为|为什么|原因|导致", re.I)
DEFINITION_CUES = re.compile(
    r"what (?:is|are|does .* mean)|define|definition|什么是|定义|含义|\bmean\b", re.I)
YESNO_CUES = re.compile(r"^(?:is|are|does|do|did|can|could|has|have|was|were)\b|是否|能否", re.I)
LIMIT_CUES = re.compile(r"limitation|future work|局限|不足|未来", re.I)

# words that carry no retrieval signal; without this list "and"/"were" match
# every claim in the paper and the ranking becomes noise
STOPWORDS = {
    "the", "and", "for", "with", "what", "which", "who", "whom", "whose", "when",
    "where", "why", "how", "does", "did", "was", "were", "are", "is", "been",
    "being", "have", "has", "had", "that", "this", "these", "those", "from",
    "into", "their", "there", "they", "them", "then", "than", "about", "according",
    "paper", "author", "authors", "study", "report", "reported", "reports", "does",
    "use", "used", "uses", "using", "any", "all", "some", "such", "also", "much",
    "many", "more", "most", "give", "gives", "given", "say", "says", "said",
    "tell", "explain", "describe", "described", "state", "stated", "main",
    "please", "can", "could", "would", "should", "will", "shall", "may", "might",
    "not", "only", "just", "very", "its", "his", "her", "our", "your", "you",
}


def extract_questions(case, task_text=""):
    """Questions declared by the case, then questions asked by the task text."""
    out = []
    seen = set()

    def add(qid, text, source):
        t = re.sub(r"\s+", " ", (text or "").strip())
        if len(t) < 6:
            return
        key = M.norm_key(t)[:160]
        if key in seen:
            return
        seen.add(key)
        out.append({"question_id": qid or f"q{len(out) + 1}", "question": t,
                    "source": source})

    if isinstance(case, dict):
        for key in ("questions", "question", "queries", "asks", "prompts", "tasks"):
            v = case.get(key)
            if isinstance(v, str):
                add(f"q{len(out) + 1}", v, f"case.json:{key}")
            elif isinstance(v, list):
                for item in v:
                    if isinstance(item, str):
                        add(f"q{len(out) + 1}", item, f"case.json:{key}")
                    elif isinstance(item, dict):
                        text = item.get("question") or item.get("text") or item.get("q")
                        add(item.get("id") or item.get("question_id") or
                            f"q{len(out) + 1}", text, f"case.json:{key}")
    text = task_text or ""
    for line in text.splitlines():
        m = _Q_LINE.match(line)
        if not m:
            continue
        body = m.group(1).strip()
        if not _QUESTION_MARK.search(body):
            continue
        add(f"q{len(out) + 1}", body, "task.md")
    if not out:
        # a task without bullet points: take every question-mark line
        for line in text.splitlines():
            if _QUESTION_MARK.search(line.strip()) and 8 < len(line.strip()) < 400:
                add(f"q{len(out) + 1}", line.strip(), "task.md")
    return out


def question_kind(q):
    if VALUE_CUES.search(q):
        return "value"
    if COMPARE_CUES.search(q):
        return "comparison"
    if WHY_CUES.search(q):
        return "reason"
    if DEFINITION_CUES.search(q):
        return "definition"
    if DATA_CUES.search(q):
        return "data"
    if LIMIT_CUES.search(q):
        return "limitation"
    if METHOD_CUES.search(q):
        return "method"
    if YESNO_CUES.search(q):
        return "yes_no"
    return "general"


_KIND_RELATIONS = {
    "value": {"achieves", "hasValueOnMetric", "improves", "reduces", "outperforms"},
    "comparison": {"outperforms", "comparesTo", "improves", "underperforms"},
    "method": {"usesMethod", "consistsOf", "performs", "reports", "requires"},
    "data": {"usesData", "usesMethod", "consistsOf"},
    "reason": {"causes", "associatedWith", "enables"},
    "definition": {"definedAs", "isA", "hasProperty"},
    "limitation": {"failsOn", "causes", "requires"},
    "yes_no": {"supports", "reports", "hasProperty", "outperforms"},
    "general": {"reports", "achieves", "usesMethod", "usesData", "consistsOf",
                "definedAs", "hasProperty", "outperforms", "improves", "reduces"},
}


def content_tokens(text):
    # CJK tokens are bigrams, so the usual "longer than two characters" filter
    # would drop every one of them
    return {t for t in M.tokens(text)
            if t not in STOPWORDS and (len(t) > 2 or M.has_cjk(t))}


def _idf(claims):
    df = {}
    for c in claims:
        for tok in set(M.tokens(c.get("text") or "")):
            df[tok] = df.get(tok, 0) + 1
    n = max(1, len(claims))
    return {t: math.log(1.0 + n / float(v)) for t, v in df.items()}


def _score(claim, q_tokens, idf, kind, question=""):
    qb_all = claim.get("qualifiers") or {}
    qual_text = " ".join(str(v.get("value") or "") for kind_name in qb_all
                         for v in qb_all[kind_name])
    text_tokens = M.tokens(" ".join([
        claim.get("text") or "",
        (claim.get("subject") or {}).get("label") or "",
        (claim.get("object") or {}).get("label") or "",
        claim.get("render") or "",
        qual_text,
    ]))
    score = 0.0
    matched = [tok for tok in q_tokens if tok in text_tokens]
    for tok in matched:
        score += idf.get(tok, 0.5)
    if not q_tokens or not matched:
        return 0.0
    score /= math.sqrt(len(q_tokens)) or 1.0
    rel = (claim.get("relation") or {}).get("id")
    if rel in _KIND_RELATIONS.get(kind, set()):
        score += 0.9 if kind != "general" else 0.4
    grade = claim.get("evidence_grade")
    score += {"A": 0.5, "B": 0.35, "C": 0.15}.get(grade, 0.0)
    qb = claim.get("qualifiers") or {}
    qual_text = " ".join(
        str(v.get("value") or "").lower()
        for kind_name in qb for v in qb[kind_name])
    obj_tokens = M.tokens((claim.get("object") or {}).get("label") or "")
    obj_hits = [t for t in q_tokens if t in obj_tokens]
    score += min(1.6, 0.8 * len(obj_hits))
    q_low = (question or "").lower()
    for metric in _METRIC_TERMS:
        if metric in q_low and metric in (qual_text + " " + (claim.get("text") or "").lower()):
            score += 1.4
            break
    for dataset in _DATASET_TERMS:
        if dataset in q_low and dataset in (qual_text + " " + (claim.get("text") or "").lower()):
            score += 1.4
            break
    if kind == "value":
        if (claim.get("object") or {}).get("value"):
            score += 1.6
        elif (qb.get("quantity") or []):
            score += 0.7
        else:
            score -= 1.8
        if kind == "value" and _metric_number(claim) is not None:
            score += 0.8
    if (claim.get("status") or "") == "unbound":
        score -= 1.0
    return round(score, 4)


def _locator(ev):
    return f"[p{ev.get('page')} \u00b7 {ev.get('block_id')}]"


_METRIC_TERMS = ("bleu", "rouge", "accuracy", "f1", "perplexity", "wer", "meteor",
                 "exact match", "auc", "precision", "recall", "准确率", "得分", "指标")
_DATASET_TERMS = ("wmt", "glue", "squad", "imagenet", "conll", "coco", "wikitext",
                  "mnli", "sst", "ptb", "librispeech", "数据集", "语料", "benchmark")


def answer_question(q, claims, doc, vocab=None, floor=1.0):
    """Answer one question from the claim set."""
    kind = question_kind(q["question"])
    q_tokens = content_tokens(q["question"])
    idf = _idf(claims)
    pool = claims
    if kind == "value":
        numeric = [c for c in claims
                   if (c.get("object") or {}).get("value")
                   or (c.get("qualifiers") or {}).get("quantity")]
        if numeric:
            pool = numeric
    ranked = sorted(((_score(c, q_tokens, idf, kind, q["question"]), c) for c in pool),
                    key=lambda x: -x[0])
    best = [(s, c) for s, c in ranked if s > 0]
    chosen = [c for s, c in best[:3]]
    top = best[0] if best else (0.0, None)
    status = "not_reported"
    answer_text = ""
    cited = []
    if top[1] is not None and top[0] >= floor:
        claim = top[1]
        ev = claim.get("evidence") or []
        primary = ev[0] if ev else {}
        cited = [claim]
        kind_relations = _KIND_RELATIONS.get(kind, set())
        for s, c in best[1:4]:
            if s < top[0] * 0.75 or c["claim_id"] == claim["claim_id"]:
                continue
            if (c.get("relation") or {}).get("id") not in kind_relations:
                continue
            cited.append(c)
            if len(cited) >= 2:
                break
        answer_text = _compose(q, kind, claim)
        grade = claim.get("evidence_grade")
        status = "answered" if grade in ("A", "B") else "partially_answered"
    else:
        # nothing supports the question: say so, and point at the nearest text
        passages = _closest_passages(q, claims, doc)
        return {
            "question_id": q["question_id"],
            "question": q["question"],
            "kind": kind,
            "status": "not_reported",
            "answer": "",
            "answer_language": "zh" if M.has_cjk(q["question"]) else "en",
            "claims": [],
            "evidence": [],
            "where_to_look": passages,
            "confidence": 0.0,
            "basis": ["no extracted claim covers this question",
                      f"best candidate score {top[0]:.2f} is below the floor {floor}"],
        }
    evidence = []
    for c in cited:
        for ev in c.get("evidence") or []:
            evidence.append({
                "claim_id": c["claim_id"], "page": ev.get("page"),
                "block_id": ev.get("block_id"), "span": ev.get("span"),
                "quote": ev.get("quote"), "role": ev.get("role"),
                "section": ev.get("section_title"),
                "locator": _locator(ev),
            })
    numbers = [n.get("raw") for c in cited for n in (c.get("numbers") or [])]
    return {
        "question_id": q["question_id"],
        "question": q["question"],
        "kind": kind,
        "status": status,
        "answer": answer_text,
        "answer_language": "zh" if M.has_cjk(q["question"]) else "en",
        "claims": [c["claim_id"] for c in cited],
        "evidence": evidence,
        "numbers": numbers,
        "citations": [e["locator"] for e in evidence],
        "confidence": (cited[0].get("confidence") if cited else 0.0),
        "basis": [
            f"relation {cited[0]['relation']['id']} matched a {kind} question",
            f"evidence grade {cited[0]['evidence_grade']}",
            f"score {top[0]:.2f}",
        ] if cited else [],
    }


def _wrap(head, quote, loc, zh):
    head = (head or "").strip().rstrip(".,;:")
    if not head:
        return f"\u201c{quote}\u201d {loc}"
    if zh:
        return f"{head}。原文：\u201c{quote}\u201d {loc}"
    return f"{head}. It says: \u201c{quote}\u201d {loc}"


def _compose(q, kind, claim):
    """A short direct answer for value questions, the paper's own words otherwise.

    The direct part restates only fields the claim already carries (value, unit,
    dataset).  For every other question the answer is the quote plus a locator: a
    paraphrase assembled from roles reads worse than the sentence it came from
    and adds a place for an error to hide.
    """
    obj = claim.get("object") or {}
    subj = claim.get("subject") or {}
    rel = claim.get("relation") or {}
    qb = claim.get("qualifiers") or {}

    def vals(kind_name):
        return [str(v.get("value")).strip() for v in qb.get(kind_name) or []
                if v.get("value")]

    metrics, datasets = vals("metric"), vals("dataset")
    value, unit = obj.get("value"), (obj.get("unit") or "")
    quote = (claim.get("evidence") or [{}])[0].get("quote") or claim.get("text") or ""
    loc = _locator((claim.get("evidence") or [{}])[0])
    zh = M.has_cjk(q["question"])
    scope = (" on " + datasets[0]) if datasets else ""
    if kind == "value":
        if rel.get("id") in ("improves", "reduces") and qb.get("quantity"):
            amount = str(qb["quantity"][0].get("value") or "").strip().rstrip(".")
            head = f"{subj.get('label') or ''} {rel.get('label') or ''} {amount}{scope}"
            return _wrap(head, quote, loc, zh)
        num, num_unit = value, (unit or (metrics[0] if metrics else ""))
        if not num:
            near = _metric_number(claim)
            if near:
                num, num_unit = near[0], (num_unit or near[1])
        if num:
            label = (obj.get("label") or "").strip()
            if label and label.startswith(str(num)) and len(label.split()) <= 8:
                head = f"{label}{scope}"
            else:
                head = f"{num} {num_unit}{scope}".replace("  ", " ")
            if zh:
                return _wrap(f"论文给出的数值是 {head}".strip(), quote, loc, zh)
            return _wrap(f"The paper reports {head}".strip(), quote, loc, zh)
        numbers = claim.get("numbers") or []
        if numbers:
            return _wrap(f"The paper reports {numbers[0].get('raw')}{scope}",
                         quote, loc, zh)
    return _wrap("", quote, loc, zh)


def _metric_number(claim):
    """The number in the quote that sits next to a metric token."""
    quote = ((claim.get("evidence") or [{}])[0].get("quote") or "") + " " + \
        (claim.get("render") or "")
    low = quote.lower()
    for metric in _METRIC_TERMS:
        for m in re.finditer(rf"{re.escape(metric)}[^0-9]{{0,26}}([0-9][0-9.,]*)", low):
            return (m.group(1).rstrip(".,"), metric.upper())
        for m in re.finditer(rf"([0-9][0-9.,]*)\s*{re.escape(metric)}", low):
            return (m.group(1).rstrip(".,"), metric.upper())
    return None


def _closest_passages(q, claims, doc, limit=3):
    q_tokens = M.tokens(q["question"])
    if not q_tokens:
        return []
    scored = []
    for c in claims:
        toks = M.tokens(" ".join([c.get("text") or "", c.get("render") or ""]))
        inter = q_tokens & toks
        if not inter:
            continue
        ev = (c.get("evidence") or [{}])[0]
        scored.append((len(inter), {
            "claim_id": c.get("claim_id"),
            "page": ev.get("page"), "block_id": ev.get("block_id"),
            "quote": ev.get("quote"), "locator": _locator(ev),
            "matched_terms": sorted(inter)[:6],
        }))
    scored.sort(key=lambda x: -x[0])
    return [row for _n, row in scored[:limit]]

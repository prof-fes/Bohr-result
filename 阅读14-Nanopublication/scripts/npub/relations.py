"""The controlled relation vocabulary, and the verb phrase -> relation mapping.

The vocabulary lives in `config/relations.json` so that a reader can audit or
extend it without touching code; this module only loads it, indexes the cues and
answers two questions:

    what relation does this verb phrase express?          match_relation()
    what IRI names this entity / this relation?          entity_iri(), relation_by_id()

Two rules keep the mapping honest:

1. A relation is chosen by *position first*: the leftmost verb phrase in the
   clause is the main predicate.  A copula (`is`, `are`) that sits immediately
   before a stronger cue (`is better than`, `is composed of`) is absorbed by it,
   because English puts the copula first and the meaning second.
2. When nothing matches, the relation is `relatedTo` with `mapped = false`.  The
   claim still exists, but the quality layer reports the unmapped predicate
   instead of pretending the vocabulary covered it.
"""

from __future__ import annotations

import hashlib
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(os.path.dirname(HERE))
DEFAULT_CONFIG = os.environ.get("NPC_RELATIONS_CONFIG") or \
    os.path.join(SKILL_ROOT, "config", "relations.json")

# a hyphen is part of the word: "trained" must not fire inside "pre-trained"
_ASCII_WORD = re.compile(r"[A-Za-z0-9-]")


_CJK_NOUN_SUFFIX = "器层集表率数据务型法度额值点"


def _boundary_ok(text, start, end):
    """ASCII cues must not be a substring of a longer word.

    Chinese has no spaces, so a cue like 编码 fires inside 编码器 (encoder).  A cue
    immediately followed by a noun suffix is therefore rejected.
    """
    if 0 <= start < len(text) and end < len(text):
        ch = text[start]
        if "\u4e00" <= ch <= "\u9fff" and text[end] in _CJK_NOUN_SUFFIX:
            return False
    if start > 0 and _ASCII_WORD.match(text[start - 1]) and _ASCII_WORD.match(text[start]):
        return False
    if end < len(text) and _ASCII_WORD.match(text[end]) and _ASCII_WORD.match(text[end - 1]):
        return False
    return True


class Vocabulary:
    def __init__(self, data, path=None):
        self.data = data or {}
        self.path = path
        self.prefixes = dict(self.data.get("prefixes") or {})
        self.relations = [dict(r) for r in self.data.get("relations") or []]
        self.by_id = {r["id"]: r for r in self.relations}
        self.version = self.data.get("vocab_version") or "0"
        self._cue_index = None
        self._fallback = None
        for r in self.relations:
            if r.get("fallback"):
                self._fallback = r

    # -- cue index ---------------------------------------------------------
    def cue_index(self):
        """[(cue_lower, relation, negative)] longest cue first."""
        if self._cue_index is None:
            rows = []
            for r in self.relations:
                for cue in r.get("cues") or []:
                    c = (cue or "").strip().lower()
                    if c:
                        rows.append((c, r, False))
                for cue in r.get("negative_cues") or []:
                    c = (cue or "").strip().lower()
                    if c:
                        rows.append((c, r, True))
            rows.sort(key=lambda x: (-len(x[0]), x[0]))
            self._cue_index = rows
        return self._cue_index

    def fallback(self):
        return self._fallback or {
            "id": "relatedTo", "iri": "urn:npc:vocab:relatedTo",
            "label": "is related to", "label_zh": "与…有关", "kind": "generic",
            "polarity": 1, "object_kind": "entity_or_quantity", "mapped": False,
        }

    def relation_by_id(self, rid):
        return self.by_id.get(rid)


    # -- matching ----------------------------------------------------------
    def match_relation(self, text, start=0, end=None, negated_by=None):
        """Find the main predicate of a clause.

        Returns {relation, cue, span, negated, polarity, mapped} or None when the
        clause has no recognisable predicate.
        """
        end = len(text) if end is None else end
        window = text[start:end]
        if not window.strip():
            return None
        low = window.lower()
        hits = []
        for cue, rel, negative in self.cue_index():
            if rel.get("predicate") is False:
                continue                      # qualifier-only term, not a predicate
            pos = low.find(cue)
            while pos >= 0:
                c_start, c_end = start + pos, start + pos + len(cue)
                if _boundary_ok(text, c_start, c_end):
                    hits.append({
                        "relation": rel, "cue": window[pos:pos + len(cue)],
                        "span": [c_start, c_end], "negative_cue": negative,
                        "weak": bool(rel.get("weak")),
                    })
                pos = low.find(cue, pos + 1)
                if len(hits) > 400:
                    break
        if not hits:
            return None
        hits.sort(key=lambda h: (h["span"][0], -(h["span"][1] - h["span"][0])))
        # a copula right before a stronger cue belongs to that cue
        absorbed = []
        for h in hits:
            if not h["weak"]:
                continue
            for other in hits:
                if other is h or other["weak"]:
                    continue
                if 0 <= other["span"][0] - h["span"][1] <= 3 or \
                        (h["span"][0] <= other["span"][0] <= h["span"][1] + 30):
                    absorbed.append(id(h))
                    break
        hits = [h for h in hits if id(h) not in absorbed]
        chosen = hits[0]
        rel = dict(chosen["relation"])
        rel["id"] = rel.get("id")
        negated = bool(chosen["negative_cue"])
        if not negated:
            prefix = text[max(0, chosen["span"][0] - 48):chosen["span"][0]]
            if negated_by is not None:
                negated = bool(negated_by)
            elif re.search(r"(?i)(?:\bnot\b|\bn't\b|\bnever\b|\bwithout\b|\bfail(?:s|ed)? to\b|"
                           r"\bcannot\b|\bunable to\b|不|未|没有|无法|无|非)\s*$", prefix):
                negated = True
        polarity = -1 if negated else int(rel.get("polarity") or 1)
        if chosen["negative_cue"]:
            polarity = -1
        return {
            "relation": rel,
            "cue": chosen["cue"],
            "span": chosen["span"],
            "negated": bool(negated) or bool(chosen["negative_cue"]),
            "polarity": polarity,
            "mapped": not rel.get("fallback", False),
            "weak": bool(rel.get("weak")),
        }


_CACHE = {}


def load(path=None):
    path = path or DEFAULT_CONFIG
    if path in _CACHE:
        return _CACHE[path]
    data = None
    for enc in ("utf-8-sig", "utf-8"):
        try:
            with open(path, "r", encoding=enc) as fh:
                data = json.load(fh)
            break
        except (OSError, ValueError):
            continue
    if data is None:
        raise SystemExit(f"cannot read relation vocabulary: {path}")
    vocab = Vocabulary(data, path)
    _CACHE[path] = vocab
    return vocab


def get(path=None):
    return load(path)


# ---------------------------------------------------------------------------
# identifiers
# ---------------------------------------------------------------------------

_SLUG_STRIP = re.compile(r"[^a-z0-9\u4e00-\u9fff]+")


def slug(text, maxlen=42):
    s = _SLUG_STRIP.sub("-", (text or "").lower()).strip("-")
    s = re.sub(r"-{2,}", "-", s)[:maxlen].strip("-")
    return s or "thing"


def _short_hash(text, n=8):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:n]


def entity_iri(label, vocab=None):
    """A stable IRI for a named thing.  Same surface form -> same IRI."""
    v = vocab or load()
    base = v.prefixes.get("ent") or "urn:npc:entity:"
    lab = re.sub(r"\s+", " ", (label or "").strip())
    return f"{base}{slug(lab)}-{_short_hash(lab)}" if lab else f"{base}unknown"


def predicate_iri(relation, vocab=None):
    v = vocab or load()
    return (relation or {}).get("iri") or v.fallback()["iri"]


# ---------------------------------------------------------------------------
# entity typing (used for subject/object kinds and for qualifiers)
# ---------------------------------------------------------------------------

METRICS = {
    "bleu", "rouge", "rouge-1", "rouge-2", "rouge-l", "meteor", "cider", "spice",
    "f1", "f-1", "accuracy", "acc", "perplexity", "ppl", "wer", "cer", "ter",
    "exact match", "em", "map", "auc", "roc-auc", "precision", "recall", "mrr",
    "ndcg", "top-1 accuracy", "top-5 accuracy", "error rate", "loss",
    "bleurt", "bertscore", "glue score", "sacrebleu", "chrf", "mae", "rmse",
    "spearman", "pearson", "kendall", "faithfulness", "hit rate", "qps",
    "准确率", "精确率", "召回率", "困惑度", "错误率", "得分", "指标",
}

DATASETS = {
    "wmt", "wmt14", "wmt 2014", "wmt16", "wmt 2016", "iwslt", "glue", "superglue",
    "squad", "squad2.0", "squad 2.0", "imagenet", "cifar", "cifar-10", "cifar-100",
    "mnist", "coco", "ms coco", "conll", "conll-2003", "ptb", "penn treebank",
    "wikitext", "wikitext-103", "bookcorpus", "common crawl", "c4", "openwebtext",
    "sst", "sst-2", "mnli", "qqp", "qnli", "rte", "mrpc", "cola", "sts-b",
    "hotpotqa", "natural questions", "triviaqa", "ms marco", "beir", "mteb",
    "librispeech", "switchboard", "amazon reviews", "yelp", "ag news", "dbpedia",
    "数据集", "语料库", "训练集", "测试集", "验证集",
}

METHOD_WORDS = {
    "model", "network", "net", "transformer", "bert", "gpt", "lstm", "gru", "cnn",
    "rnn", "attention", "encoder", "decoder", "layer", "architecture", "method",
    "approach", "framework", "algorithm", "baseline", "ensemble", "fine-tuning",
    "pretraining", "pre-training", "distillation", "adapter", "prompt",
    "模型", "方法", "框架", "算法", "网络", "注意力", "编码器", "解码器", "基线",
}

_HEDGES = [
    (r"\bmay\b|\bmight\b|\bcould\b|\bpossibly\b|\bperhaps\b", "low"),
    (r"\bsuggest(?:s|ed|ing)?\b|\bindicat(?:es|ed|ing)\b|\bappear(?:s|ed)?\b|"
     r"\bseem(?:s|ed)?\b|\blikely\b|\bprobably\b|\bwe hypothesi[sz]e\b", "medium"),
    (r"\bshow(?:s|ed)?\b|\bdemonstrat(?:es|ed)\b|\bprove(?:s|d)?\b|\bconfirm(?:s|ed)?\b|"
     r"\bsignificantly\b|\bwe find\b|\bresults? (?:show|indicate)\b", "high"),
    (r"可能|也许|或许|似乎|倾向于|推测", "low"),
    (r"表明|显示|说明|证明|证实|显著|我们发现", "high"),
]

_QUANTIFIERS = [
    r"\ball\b", r"\bevery\b", r"\balways\b", r"\bnever\b", r"\bany\b", r"\bnone\b",
    r"\bno\b", r"\bonly\b", r"\bmost\b", r"\bboth\b", r"\beach\b", r"\bentire\b",
    r"所有", r"全部", r"任何", r"每个", r"总是", r"从不", r"仅", r"只有", r"都",
]

_SUPERLATIVES = [
    r"\bstate[- ]of[- ]the[- ]art\b", r"\bbest\b", r"\bfirst\b", r"\bmost\b",
    r"\bsuperior\b", r"\bunprecedented\b", r"\bnovel\b", r"\boutperforms all\b",
    r"最优", r"最佳", r"首次", r"第一个", r"史上",
]


def hedge_level(text):
    """(level, cues) for the strongest hedge found; default 'asserted'."""
    t = text or ""
    for pattern, level in _HEDGES:
        m = re.search(pattern, t, re.I)
        if m:
            return level, [m.group(0)]
    return "asserted", []


def quantifiers_in(text):
    out = []
    for p in _QUANTIFIERS:
        for m in re.finditer(p, text or "", re.I):
            out.append(m.group(0))
    return sorted(set(out))


def superlatives_in(text):
    out = []
    for p in _SUPERLATIVES:
        for m in re.finditer(p, text or "", re.I):
            out.append(m.group(0))
    return sorted(set(out))


def type_of(label, context=""):
    """Heuristic entity type: metric / dataset / method / quantity / text."""
    lab = (label or "").strip().lower()
    ctx = (context or "").lower()
    if not lab:
        return "text"
    if re.fullmatch(r"[\d.,]+\s*(?:%|percent|points?|pts?|x|×|hours?|days?|seconds?|s|gb|tb|m|b|k)?", lab):
        return "quantity"
    for m in METRICS:
        if lab == m or re.match(rf"^{re.escape(m)}\b", lab) or m in ctx.split()[:4]:
            return "metric"
    for d in DATASETS:
        if lab == d or d in lab or lab.startswith(d):
            return "dataset"
    # a capitalised name containing a known dataset token
    for d in DATASETS:
        if d in ctx and d in lab:
            return "dataset"
    for w in METHOD_WORDS:
        if re.search(rf"\b{re.escape(w)}", lab):
            return "method"
    if re.search(r"\d", lab) and re.search(r"[A-Za-z]", lab):
        return "method"
    if label[:1].isupper():
        return "entity"
    return "text"

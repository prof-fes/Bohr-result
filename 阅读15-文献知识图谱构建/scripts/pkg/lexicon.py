"""Vocabulary loading, gazetteers, cue tables and the span utilities they need.

Everything a reviewer might want to change lives in ``config/*.json``: entity
types with their markers, relation types with their cues. This module only turns
that data into compiled matchers and supplies the small deterministic helpers
(sentence splitting, noun-phrase chunks, acronym definitions, alignment keys).
"""

from __future__ import annotations

import json
import os
import re
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(os.path.dirname(HERE))
CONFIG_DIR = os.path.join(SKILL_ROOT, "config")

DEFAULT_ENTITY_TYPES = {
    "types": [
        {"id": "researcher", "id_prefix": "R", "required": True, "markers": {}},
        {"id": "metric", "id_prefix": "M", "required": True, "gazetteer": [], "markers": {}},
        {"id": "task", "id_prefix": "T", "required": True, "gazetteer": [], "markers": {}},
        {"id": "material", "id_prefix": "H", "required": True, "markers": {}},
        {"id": "method", "id_prefix": "N", "required": True, "gazetteer": [], "markers": {}},
        {"id": "conclusion", "id_prefix": "C", "required": True, "markers": {}},
        {"id": "dataset", "id_prefix": "D", "required": False, "gazetteer": [], "markers": {}},
    ],
    "stopwords": [], "generic_heads": [],
}
DEFAULT_RELATION_TYPES = {
    "relations": [
        {"id": "uses", "subject_types": ["method", "material"], "object_types": ["method", "dataset"], "cues": []},
        {"id": "evaluated_on", "subject_types": ["method"], "object_types": ["dataset", "task"], "cues": []},
        {"id": "compares_with", "subject_types": ["method"], "object_types": ["method"], "cues": []},
        {"id": "outperforms", "subject_types": ["method"], "object_types": ["method"], "cues": []},
        {"id": "supports", "subject_types": ["method", "conclusion"], "object_types": ["conclusion"], "cues": []},
        {"id": "contradicts", "subject_types": ["conclusion"], "object_types": ["conclusion"], "cues": []},
        {"id": "reports", "subject_types": ["method"], "object_types": ["metric"], "cues": []},
        {"id": "extends", "subject_types": ["method"], "object_types": ["method"], "cues": []},
        {"id": "cites", "subject_types": ["conclusion"], "object_types": ["researcher"], "cues": []},
    ],
    "qualifier_patterns": {}, "attribution_markers": {"self": [], "other": []},
    "polarity": {"positive_cues": [], "negative_cues": []},
}

# --------------------------------------------------------------------------- #
# text utilities
# --------------------------------------------------------------------------- #

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")


def is_cjk(text):
    return bool(CJK_RE.search(text or ""))


ABBREVIATIONS = {    "al", "e.g", "i.e", "fig", "figs", "eq", "eqs", "vs", "etc", "cf", "no",
    "vol", "pp", "ref", "refs", "sec", "secs", "tab", "resp", "approx", "ca",
    "dr", "prof", "st", "mr", "ms", "jr", "sr", "inc", "ltd", "co", "corp",
}

CJK_SENT_RE = re.compile(r"(?<=[。！？；])")
LATIN_SENT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\[\"\u201c])")


def split_sentences(text, base=0):
    """Split into (start, end) offsets. Abbreviations do not end a sentence."""
    spans, start = [], 0
    for match in LATIN_SENT_RE.finditer(text):
        cut = match.start()
        head = text[start:cut]
        tail = head.rstrip()
        if tail:
            last = re.split(r"[\s(\[]", tail)[-1].strip(".,;:").lower()
            if last in ABBREVIATIONS or re.fullmatch(r"[A-Z]", last or ""):
                continue
        if cut > start:
            spans.append((start + base, cut + base))
            start = match.end()
    if start < len(text):
        spans.append((start + base, len(text) + base))
    if not spans:
        spans = [(base, len(text) + base)]
    # Chinese full stops: re-cut any span that still holds several sentences
    out = []
    for s, e in spans:
        chunk = text[s - base:e - base]
        if len(chunk) > 120 and re.search(r"[。！？]", chunk):
            cur = s
            for piece in CJK_SENT_RE.split(chunk):
                if not piece:
                    continue
                out.append((cur, cur + len(piece)))
                cur += len(piece)
        else:
            out.append((s, e))
    return [(s, e) for s, e in out if e > s]


NP_BOUNDARY_RE = re.compile(
    r"(?:[,;:()\[\]\u2013\u2014\"\u201c\u201d]|\s(?:and|or|but|which|that|who|whom|whose|where|when|while|whereas|because|so|then|than|as|to|of|for|from|with|without|by|in|on|at|into|onto|via|using|used|uses|is|are|was|were|be|been|being|has|have|had|do|does|did|can|could|may|might|will|would|should|must|not)\s)",
)

DET_RE = re.compile(
    r"^(?:the|a|an|this|these|those|its|their|his|her|our|your|another|other|"
    r"such|same|every|no|some|any|"
    r"该|这个|这些|其|本|此)\s+",
    re.IGNORECASE,
)
TRAILING_RE = re.compile(r"[\s,;:.()\[\]\u201c\u201d\"']+$")

NUM_UNIT_RE = re.compile(
    r"(?<![0-9A-Za-z.])(?P<num>[-+]?\d{1,3}(?:,\d{3})*(?:\.\d+)?|[-+]?\.\d+)"
    r"\s*(?P<unit>%|percent|percentage points?|points?|BLEU(?:-?\d)?|chrF\+*|F1|WER|"
    r"accuracy|AUROC|AUC|mAP|RMSE|ms|s\b|sec|seconds?|minutes?|hours?|h\b|"
    r"x\b|\u00d7|fold|eV|mV|V\b|mA|A\b|mM|M\b|mg|g\b|kg|nm|um|\u00b5m|mm|cm|"
    r"K\b|\u00b0C|wt%|at%|mol%|ppm|Hz|kHz|MHz|GHz|GB|MB|TB|k|M\b|B\b|T\b)"
)
ACRONYM_RE = re.compile(r"\b[A-Z][A-Z0-9]{1,}(?:-[A-Z0-9]+)*\b")
ACRONYM_DEF_RE = re.compile(
    r"(?P<long>(?:[A-Z][A-Za-z0-9\-]+)(?:\s+(?:of|and|for|with|in|on|the|to|using|based))*"
    r"(?:\s+[A-Z][A-Za-z0-9\-]+){1,6})\s*\((?P<short>[A-Z][A-Za-z0-9\-]{1,15})s?\)"
)
ACRONYM_DEF_REV_RE = re.compile(
    r"(?P<short>[A-Z][A-Za-z0-9\-]{1,15})\s*\((?P<long>[A-Z][A-Za-z0-9\-]+(?:\s+[A-Za-z0-9\-]+){1,8})\)"
)
CITATION_RE = re.compile(
    r"\(\s*(?P<authors>[A-Z][A-Za-z\-]+(?:\s+(?:et\s+al\.?|and\s+[A-Z][A-Za-z\-]+))?)"
    r"\s*,?\s*(?P<year>(?:19|20)\d{2})[a-z]?\s*\)"
    r"|(?P<authors2>[A-Z][A-Za-z\-]+(?:\s+et\s+al\.?)?)\s*\((?P<year2>(?:19|20)\d{2})\)"
)
NUMBER_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")


def clean(surface):
    surface = (surface or "").strip()
    surface = TRAILING_RE.sub("", surface)
    surface = DET_RE.sub("", surface)
    return surface.strip()


def strip_articles(surface):
    prev = None
    while prev != surface:
        prev = surface
        surface = DET_RE.sub("", surface).strip()
    return surface


def np_before(text, pos, window=110):
    """The noun-phrase chunk that ends at ``pos``.

    The chunk is returned *raw*, with its determiner. Callers strip it for typing
    but keep it for the surface, because ``our model`` and ``the sample`` are
    instances, not concepts.
    """
    lo = max(0, pos - window)
    chunk = text[lo:pos]
    cut = 0
    for match in NP_BOUNDARY_RE.finditer(chunk):
        cut = match.end()
    span = chunk[cut:]
    surface = span.strip()
    if len(surface) < 2:
        return None
    idx = text.rfind(surface, max(0, pos - len(surface) - 160), pos)
    if idx < 0:
        return None
    return (idx, idx + len(surface), surface)


def np_after(text, pos, window=110):
    """The noun-phrase chunk that starts at ``pos``, returned raw."""
    hi = min(len(text), pos + window)
    chunk = text[pos:hi]
    match = NP_BOUNDARY_RE.search(chunk)
    span = chunk[:match.start()] if match else chunk
    surface = span.strip()
    if len(surface) < 2:
        return None
    idx = text.find(surface, pos, hi + 60)
    if idx < 0:
        return None
    return (idx, idx + len(surface), surface)


def alignment_key(surface):
    """A normalisation key for cross-paper candidate alignment.

    Deliberately conservative: it folds case, spacing, hyphenation, plural s and
    unicode width, and nothing else. Two surfaces with the same key are a
    *candidate*, and the merge still has to pass the scope test in graph.py.
    """
    text = unicodedata.normalize("NFKC", surface or "")
    text = text.replace("\u2010", "-").replace("\u2011", "-").replace("\u2013", "-")
    text = re.sub(r"\s+", " ", text).strip().lower()
    text = text.rstrip(".")
    text = re.sub(r"[\s\-_/]+", " ", text)
    words = text.split(" ")
    if len(words) > 1 and all(len(w) > 3 for w in words):
        text = " ".join(words)
    if text.endswith("ies") and len(text) > 5:
        text = text[:-3] + "y"
    elif text.endswith("ses") and len(text) > 5:
        text = text[:-2]
    elif text.endswith("s") and not text.endswith("ss") and len(text) > 4:
        text = text[:-1]
    return text


def initials_key(surface):
    """``graphene oxide`` -> ``go``; used only to test an acronym candidate."""
    words = re.findall(r"[A-Za-z][A-Za-z0-9\-]*", surface or "")
    return "".join(w[0].lower() for w in words)


# --------------------------------------------------------------------------- #
# instance vs concept
# --------------------------------------------------------------------------- #

INSTANCE_EN_RE = re.compile(
    r"^(?:our|this|the|my|its)\s+(?:proposed\s+)?(?:model|method|system|approach|framework|"
    r"technique|architecture|pipeline|algorithm|catalyst|sample|electrode|device|material|"
    r"membrane|electrolyte|dataset|corpus|study|work|paper|results?)$",
    re.IGNORECASE,
)
INSTANCE_ZH = {"我们", "本文", "该方法", "本方法", "该模型", "本模型", "该样品", "本工作"}
FIRST_PERSON = {"we", "our", "this work", "this paper", "this study", "here",
                "our model", "our method", "本文", "我们"}


def is_instance_surface(surface):
    """Is this surface one paper's own instance rather than a shared concept?

    ``our model``, ``the sample`` and ``this work`` must never be merged across
    papers: the same phrase in two papers names two different physical things.
    """
    text = (surface or "").strip()
    if not text:
        return False
    if text.lower() in FIRST_PERSON or text in INSTANCE_ZH:
        return True
    return bool(INSTANCE_EN_RE.match(text))


# --------------------------------------------------------------------------- #
# vocabulary
# --------------------------------------------------------------------------- #

def _load(name, default):
    path = os.path.join(CONFIG_DIR, name)
    if not os.path.exists(path):
        return default, f"config/{name} missing, compiled-in default used"
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data, None
    except (ValueError, OSError) as exc:
        return default, f"config/{name} unreadable ({exc}), compiled-in default used"


def _compile_patterns(patterns):
    """Compile a pattern list.

    Case sensitivity is explicit: a pattern is case-insensitive only when it says
    so with a leading ``(?i)``. That distinction matters — a capitalisation-based
    entity marker compiled case-insensitively starts matching ordinary lowercase
    words, which is how a chemical-formula regex ends up tagging the word "uses"
    as a material.
    """
    out = []
    for pat in patterns or []:
        if not pat:
            continue
        flags = 0
        body = pat
        if body.startswith("(?i)"):
            flags = re.IGNORECASE
            body = body[4:]
        try:
            out.append(re.compile(body, flags))
        except re.error:
            continue
    return out


class Vocabulary:
    def __init__(self, notes=None):
        entity, note_e = _load("entity_types.json", DEFAULT_ENTITY_TYPES)
        relation, note_r = _load("relation_types.json", DEFAULT_RELATION_TYPES)
        self.notes = [n for n in (note_e, note_r) if n]
        self.entity_config = entity
        self.relation_config = relation

        self.types = {}
        for spec in entity.get("types", []):
            tid = spec.get("id")
            if not tid:
                continue
            markers = spec.get("markers") or {}
            self.types[tid] = {
                "id": tid,
                "label_zh": spec.get("label_zh", tid),
                "definition": spec.get("definition", ""),
                "id_prefix": spec.get("id_prefix", tid[:1].upper()),
                "required": bool(spec.get("required")),
                "gazetteer": [g for g in (spec.get("gazetteer") or []) if g],
                "suffixes": [s.lower() for s in (markers.get("suffix") or [])],
                "regex": _compile_patterns(markers.get("regex")),
                "never": _compile_patterns(spec.get("never")),
                "order": len(self.types),
            }
        self.type_order = [t for t, _ in sorted(self.types.items(), key=lambda kv: kv[1]["order"])]
        self.required_types = [t for t in self.type_order if self.types[t]["required"]]

        self.gazetteer = {}
        for tid, spec in self.types.items():
            for term in spec["gazetteer"]:
                key = term.strip().lower()
                if key:
                    self.gazetteer.setdefault(key, []).append(tid)

        self.relations = {}
        for spec in relation.get("relations", []):
            rid = spec.get("id")
            if not rid:
                continue
            cues = sorted([c for c in (spec.get("cues") or []) if c], key=len, reverse=True)
            self.relations[rid] = {
                "id": rid,
                "label_zh": spec.get("label_zh", rid),
                "definition": spec.get("definition", ""),
                "subject_types": spec.get("subject_types") or list(self.types),
                "object_types": spec.get("object_types") or list(self.types),
                "cues": _compile_patterns(cues),
                "reverse_cues": _compile_patterns(spec.get("reverse_cues") or []),
            }
        self.relation_order = [r for r in (
            "outperforms", "compares_with", "evaluated_on", "extends", "uses",
            "contradicts", "supports", "reports", "cites") if r in self.relations]
        for rid in self.relations:
            if rid not in self.relation_order:
                self.relation_order.append(rid)

        self.qualifiers = {}
        for slot, patterns in (relation.get("qualifier_patterns") or {}).items():
            self.qualifiers[slot] = _compile_patterns(patterns)
        self.prefix_qualifiers = {}
        for slot, patterns in (relation.get("prefix_patterns") or {}).items():
            if isinstance(patterns, list):
                self.prefix_qualifiers[slot] = _compile_patterns(patterns)
        self.attribution = {
            slot: _compile_patterns(relation.get("attribution_markers", {}).get(slot) or [])
            for slot in ("self", "other")
        }
        polarity = relation.get("polarity") or {}
        self.positive = _compile_patterns(polarity.get("positive_cues") or [])
        self.negative = _compile_patterns(polarity.get("negative_cues") or [])

        self.stopwords = set(w.lower() for w in (entity.get("stopwords") or []))
        self.generic_heads = set(w.lower() for w in (entity.get("generic_heads") or []))

    # -- matching helpers -------------------------------------------------- #
    def gazetteer_hits(self, text):
        """Longest-first gazetteer matches, case-insensitive, word bounded.

        A Chinese neighbour counts as a boundary: ``WMT 2014英德数据集`` must still
        match the ``WMT 2014`` entry, even though ``英`` is alphanumeric to Python.
        """
        hits = []
        low = text.lower()
        for term, types in sorted(self.gazetteer.items(), key=lambda kv: -len(kv[0])):
            start = 0
            limit = 4
            while limit > 0:
                idx = low.find(term, start)
                if idx < 0:
                    break
                before = low[idx - 1] if idx > 0 else " "
                after = low[idx + len(term)] if idx + len(term) < len(low) else " "
                ok_before = not before.isalnum() or CJK_RE.match(before)
                ok_after = not after.isalnum() or CJK_RE.match(after)
                if ok_before and ok_after:
                    hits.append({"start": idx, "end": idx + len(term),
                                 "surface": text[idx:idx + len(term)], "types": types,
                                 "source": "gazetteer"})
                start = idx + 1
                limit -= 1
        return hits

    def type_allowed(self, type_id):
        return type_id in self.types


_VOCAB = None


def vocab(force=False):
    global _VOCAB
    if _VOCAB is None or force:
        _VOCAB = Vocabulary()
    return _VOCAB

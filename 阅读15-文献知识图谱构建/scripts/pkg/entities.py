"""Entity mention extraction.

The rule that makes "抽得准" checkable rather than claimed: a mention is only ever
created from a *character span of the paragraph text*. Nothing is normalised,
translated or completed at this stage, so every node label is a verbatim substring
of a paragraph that the graph points at. A surface form that no marker can type is
kept as an untyped mention and reported, never promoted to a node.

Entity extraction is also where the paper's own vocabulary is learned: ``Full Name
(ACR)`` and ``ACR (Full Name)`` definitions are recorded per source so that the
alignment step has evidence for a merge instead of a guess.
"""

from __future__ import annotations

import hashlib
import re

from .lexicon import (
    ACRONYM_DEF_RE, ACRONYM_DEF_REV_RE, ACRONYM_RE, CITATION_RE, NUM_UNIT_RE,
    alignment_key, clean, is_cjk, np_after, np_before, split_sentences,
    strip_articles,
)

SENTENCE_LEVEL_TYPES = {"conclusion"}
CJK_LATIN_RUN_RE = re.compile(r"[A-Za-z][A-Za-z0-9\-]{2,}")


def _uid(*parts):
    return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:12]


def _overlaps(a, b):
    return a["start"] < b["end"] and b["start"] < a["end"]


def _is_stopword_only(surface, vocab):
    words = [w for w in surface.lower().replace("-", " ").split() if w]
    if not words:
        return True
    return all(w.strip(".,;:()[]") in vocab.stopwords for w in words)


def _token_count(surface):
    return len([w for w in surface.replace("-", " ").split() if w])


def classify(surface, vocab, *, text="", start=0, end=0, gazetteer_types=None):
    """Return (type_id, confidence, evidence) for a surface form."""
    surface = clean(surface)
    if not surface or len(surface) < 2:
        return None, None, ["too_short"]
    if len(surface) > 90 or "\n" in surface:
        return None, None, ["too_long"]
    if _is_stopword_only(surface, vocab):
        return None, None, ["stopword_only"]
    low = surface.lower()
    evidence = []

    for tid in (gazetteer_types or []):
        spec = vocab.types.get(tid)
        if spec and not any(rx.search(surface) for rx in spec["never"]):
            return tid, "high", [f"gazetteer:{low}", f"type:{tid}"]

    if NUM_UNIT_RE.fullmatch(surface.strip()):
        return None, None, ["numeric_literal"]

    if low in vocab.generic_heads:
        return None, None, ["generic_head"]

    best = None
    for tid in vocab.type_order:
        spec = vocab.types[tid]
        if tid in SENTENCE_LEVEL_TYPES:
            continue
        blocked = any(rx.search(surface) for rx in spec["never"])
        if blocked:
            continue
        hit = None
        for suffix in spec["suffixes"]:
            if low == suffix or low.endswith(" " + suffix) or low.endswith("-" + suffix):
                hit = f"suffix:{suffix}"
                break
        if not hit:
            for rx in spec["regex"]:
                if rx.search(surface):
                    hit = f"regex:{rx.pattern[:48]}"
                    break
        if hit:
            score = {"high": 3, "medium": 2, "low": 1}
            conf = "medium"
            if tid in ("metric", "task"):
                conf = "high" if len(surface) <= 30 else "medium"
            key = (score[conf], -spec["order"])
            if best is None or key > best[0]:
                best = (key, tid, conf, hit)
    if best:
        return best[1], best[2], [best[3], f"type:{best[1]}"]
    return None, None, ["no_marker"]


def _collect_gazetteer(text, vocab):
    return vocab.gazetteer_hits(text)


def _collect_regex(text, vocab, gazetteer_hits):
    hits = list(gazetteer_hits)
    for tid in vocab.type_order:
        spec = vocab.types[tid]
        if tid in SENTENCE_LEVEL_TYPES:
            continue
        for rx in spec["regex"]:
            for match in rx.finditer(text):
                surface = match.group(0)
                if _token_count(surface) > 8:
                    continue
                hits.append({"start": match.start(), "end": match.end(),
                             "surface": surface, "types": [tid], "source": "regex"})
    if is_cjk(text):
        # Python's \b treats a Chinese character as a word character, so a Latin
        # name glued to Chinese prose ("模型SparseFormer") never matches \b...\b.
        # Recover those runs and let the ordinary classifier type them.
        for match in CJK_LATIN_RUN_RE.finditer(text):
            start, end = match.span()
            if any(h["start"] < end and start < h["end"] for h in hits):
                continue
            hits.append({"start": start, "end": end, "surface": match.group(0),
                         "types": [], "source": "cjk_boundary"})
    return hits


def _resolve_overlaps(hits, vocab):
    """Longest first; ties broken by type priority (gazetteer over regex)."""
    order = {tid: idx for idx, tid in enumerate(vocab.type_order)}
    ranked = sorted(
        hits,
        key=lambda h: (-(h["end"] - h["start"]), 0 if h["source"] == "gazetteer" else 1,
                       min((order.get(t, 99) for t in h["types"]), default=99)),
    )
    kept = []
    for hit in ranked:
        if hit["end"] - hit["start"] < 2:
            continue
        if any(_overlaps(hit, other) for other in kept):
            continue
        kept.append(hit)
    return sorted(kept, key=lambda h: h["start"])


def _numeric_literals(text):
    out = []
    for match in NUM_UNIT_RE.finditer(text):
        out.append({"start": match.start(), "end": match.end(),
                    "surface": match.group(0).strip(),
                    "value": match.group("num").replace(",", ""),
                    "unit": (match.group("unit") or "").strip()})
    return out


def _citation_mentions(text):
    out = []
    for match in CITATION_RE.finditer(text):
        authors = match.group("authors") or match.group("authors2")
        year = match.group("year") or match.group("year2")
        if not authors:
            continue
        start, end = match.span()
        surface = match.group(0)
        out.append({"start": start, "end": end, "surface": surface,
                    "person": authors.strip(), "year": year,
                    "source": "citation"})
    return out


SINGLE_NAME_DEF_RE = re.compile(
    r"(?P<long>[A-Z][A-Za-z0-9\-]{2,40})\s*\((?P<short>[A-Z][A-Z0-9]{1,7})\)")


def _camel_initials(name):
    """``SparseFormer`` -> ``sf``; ``Graph Neural Network`` -> ``gnn``."""
    words = re.findall(r"[A-Z][a-z0-9]*", name or "")
    if len(words) < 2:
        words = [w for w in re.findall(r"[A-Za-z][A-Za-z0-9\-]*", name or "") if w]
    return "".join(w[0] for w in words).lower()


def _acronym_definitions(text):
    """(long, short) pairs defined in this paragraph, with spans.

    Three forms are recognised: ``Long Form (ACR)``, ``ACR (Long Form)``, and the
    single-name form ``SparseFormer (SF)`` — the last one only when the initials
    actually match, so ``BERT (large)`` is not mistaken for a definition.
    """
    pairs = []
    for match in ACRONYM_DEF_RE.finditer(text):
        long_form, short = match.group("long").strip(), match.group("short").strip()
        if len(short) < 2 or len(short) > 12:
            continue
        if len(long_form.split()) < 2:
            continue
        pairs.append({"long": long_form, "short": short,
                      "long_span": list(match.span("long")),
                      "short_span": list(match.span("short")),
                      "pattern": "long(short)"})
    for match in ACRONYM_DEF_REV_RE.finditer(text):
        short, long_form = match.group("short").strip(), match.group("long").strip()
        if len(short) < 2 or len(short) > 12 or len(long_form.split()) < 2:
            continue
        pairs.append({"long": long_form, "short": short,
                      "long_span": list(match.span("long")),
                      "short_span": list(match.span("short")),
                      "pattern": "short(long)"})
    for match in SINGLE_NAME_DEF_RE.finditer(text):
        long_form, short = match.group("long").strip(), match.group("short").strip()
        if len(short) < 2 or len(short) > 7:
            continue
        if _camel_initials(long_form) != short.replace("-", "").lower():
            continue
        pairs.append({"long": long_form, "short": short,
                      "long_span": list(match.span("long")),
                      "short_span": list(match.span("short")),
                      "pattern": "name(acronym)"})
    return pairs


def extract_mentions(paragraph, vocab):
    """All typed and untyped mentions of one paragraph, with verbatim spans."""
    text = paragraph["text"]
    pmeta = (paragraph["source_id"], paragraph["paragraph_id"])
    sentences = split_sentences(text)
    sentence_of = []
    for idx, (s, e) in enumerate(sentences):
        sentence_of.append((s, e, idx))

    def sentence_index(pos):
        for s, e, idx in sentence_of:
            if s <= pos < e:
                return idx
        return 0

    gaz = _collect_gazetteer(text, vocab)
    hits = _resolve_overlaps(_collect_regex(text, vocab, gaz), vocab)

    mentions, untyped = [], []
    for hit in hits:
        surface = clean(hit["surface"])
        if not surface:
            continue
        start = hit["start"] + (len(hit["surface"]) - len(hit["surface"].lstrip()))
        idx = text.find(surface, start, hit["end"] + 2)
        if idx < 0:
            continue
        for sub in (surface, strip_articles(surface)):
            probe = text.find(sub, idx, idx + len(surface) + 2)
            if probe >= 0:
                idx, surface = probe, sub
                break
        tid, conf, ev = classify(surface, vocab, text=text, start=idx,
                                 end=idx + len(surface), gazetteer_types=hit["types"])
        record = {
            "surface": surface,
            "char_start": idx,
            "char_end": idx + len(surface),
            "sentence": sentence_index(idx),
            "origin": hit["source"],
            "type": tid,
            "type_confidence": conf,
            "type_evidence": ev,
        }
        if tid is None:
            untyped.append(record)
        else:
            mentions.append(record)

    # author groups that the text reports on
    for cit in _citation_mentions(text):
        surface = cit["person"]
        idx = text.find(surface, cit["start"], cit["end"] + 1)
        if idx < 0:
            continue
        mentions.append({
            "surface": surface, "char_start": idx, "char_end": idx + len(surface),
            "sentence": sentence_index(idx), "origin": "citation",
            "type": "researcher", "type_confidence": "high",
            "type_evidence": ["citation_marker", f"year:{cit.get('year')}"],
            "cited_year": cit.get("year"),
        })

    # acronym definitions give the long form and the short form the same type
    for pair in _acronym_definitions(text):
        long_surface = clean(pair["long"])
        tid, conf, ev = classify(long_surface, vocab, text=text,
                                 gazetteer_types=vocab.gazetteer.get(long_surface.lower(), []))
        if tid is None:
            continue
        for surface, span in ((long_surface, pair["long_span"]), (pair["short"], pair["short_span"])):
            idx = text.find(surface, span[0], span[1] + 2)
            if idx < 0:
                continue
            mentions.append({
                "surface": surface, "char_start": idx, "char_end": idx + len(surface),
                "sentence": sentence_index(idx), "origin": "acronym_def",
                "type": tid, "type_confidence": conf if surface is long_surface else "medium",
                "type_evidence": list(ev) + [f"definition:{pair['pattern']}"],
            })

    # deduplicate: same span + same type
    seen, final = set(), []
    for mention in sorted(mentions + untyped, key=lambda m: (m["char_start"], -(m["char_end"] - m["char_start"]))):
        key = (mention["char_start"], mention["char_end"], mention["type"])
        if key in seen:
            continue
        seen.add(key)
        mention["mention_id"] = "m-" + _uid(*pmeta, mention["char_start"],
                                            mention["char_end"], mention["type"])
        mention["source_id"] = paragraph["source_id"]
        mention["paragraph_id"] = paragraph["paragraph_id"]
        mention["section"] = paragraph.get("section")
        mention["alignment_key"] = alignment_key(mention["surface"])
        if mention["type"]:
            final.append(mention)
        else:
            mention["reject_reason"] = "untyped:" + ",".join(mention["type_evidence"])
            final.append(mention)

    return {
        "mentions": [m for m in final if m["type"]],
        "untyped": [m for m in final if not m["type"]],
        "literals": _numeric_literals(text),
        "acronym_pairs": _acronym_definitions(text),
        "sentences": sentences,
    }


def extract_document(paragraphs, vocab, log=None):
    """Run mention extraction over every paragraph of the ingest."""
    log = log or (lambda *a, **k: None)
    out = {}
    total_mentions, total_untyped = 0, 0
    for para in paragraphs:
        result = extract_mentions(para, vocab)
        out[(para["source_id"], para["paragraph_id"])] = result
        total_mentions += len(result["mentions"])
        total_untyped += len(result["untyped"])
    log(f"mentions: {total_mentions} typed, {total_untyped} untyped")
    return out

"""Turn a parsed document into ordered units with stable character offsets.

Everything downstream (claims, evidence spans, RDF position selectors) points
into *one* string: the canonical document text.  It is built here, once, and it
can be rebuilt from the parse at any time -- which is what `verify` does when it
re-reads the source file and asks whether every span still holds the same
characters.

The canonical text is the reading-order blocks joined by a blank line.  Headings
are included, because a claim's section is part of its meaning; a block's
`start`/`end` are its range in that text, and a claim's evidence span is a range
inside its block, so `canonical[start + span0 : start + span1]` is the quote.

A document is not a bag of paragraphs: sections matter.  `build_doc` therefore
also carries the section tree from `sections.build_sections` (the vendored
reader) and, for every unit, the section that owns it, its role and its title.
"""

from __future__ import annotations

import hashlib
import re

from . import model as M
from . import sections as SEC

# Sections whose sentences are not claims: reference lists, acknowledgements,
# table-of-contents leftovers.  They stay in the canonical text (so offsets do
# not move) but are never mined.
EXCLUDED_ROLES = {"back_matter"}

# Sentence-level boilerplate that survives section filtering.
_BOILERPLATE = [
    re.compile(r"^\s*(?:figure|fig\.|table|tab\.|algorithm)\s*\d+[:.]?\s*$", re.I),
    re.compile(r"^\s*(?:arxiv:\S+|doi:\S+|https?://\S+)\s*$", re.I),
    re.compile(r"^\s*©|^\s*copyright\b", re.I),
    re.compile(r"^\s*(?:page|p\.)\s*\d+\s*$", re.I),
    re.compile(r"^\s*\[\d+\]\s*[A-Z][a-z]+,\s", re.I),          # reference entry
    re.compile(r"^\s*(?:received|accepted|published)\s+\d", re.I),
    re.compile(r"hereby grants? permission", re.I),
    re.compile(r"reproduce the (?:tables|figures|material)", re.I),
    re.compile(r"journalistic or scholarly", re.I),
    re.compile(r"all rights reserved", re.I),
    re.compile(r"permission to make digital or hard copies", re.I),
    re.compile(r"^\s*(?:listing|sorting) order is (?:random|arbitrary)", re.I),
    re.compile(r"^(?:this )?(?:work|paper) (?:was|is) (?:supported|funded) by", re.I),
]

_CAPTION = re.compile(
    r"^\s*(?:figure|fig\.|table|tab\.)\s*\d+[a-z]?\s*[:.]\s*", re.I)

# author-contribution and affiliation lines that live on the title page; they are
# sentences with a verb, but they are not scientific claims
_FRONT_NOISE = [
    re.compile(r"^[A-Z][a-z\-']+(?:\s+(?:and|&|,)\s*[A-Z][a-z\-']+){0,3}\s+"
               r"(?:also\s+)?(?:proposed|designed|implemented|helped|spent|"
               r"contributed|wrote|built|developed|was responsible|were responsible|"
               r"experimented|created)\b"),
    re.compile(r"(?:equal contribution|work performed while|work done while|"
               r"authors contributed equally|corresponding author|now at\b)", re.I),
    re.compile(r"^[^.]{0,80}(?:\u2020|\u2021|\u00a7|\*)"),
]

MIN_CLAIM_SENTENCE = 24          # chars; shorter fragments rarely carry a claim
MAX_CLAIM_SENTENCE = 1200        # chars; longer means a broken paragraph join


def sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def is_boilerplate(text: str) -> bool:
    t = (text or "").strip()
    if len(t) < 3:
        return True
    for rx in _BOILERPLATE:
        if rx.search(t):
            return True
    # a line that is almost all digits/punctuation is a table remnant
    letters = sum(1 for ch in t if ch.isalpha())
    return letters < max(3, len(t) * 0.45)


def is_caption(text: str) -> bool:
    return bool(_CAPTION.match(text or ""))


def build_doc(parse, *, include_back_matter=False):
    """Return the canonical document.

    {
      text, sha256, length,
      units: [ {unit_id, block_id, page, bbox, kind, level, text, start, end,
                section_id, section_title, role, section_index,
                sentences: [{start, end, text}] } ],
      by_block: {block_id: unit},
      sections: [...], alignment, section_of: {block: sec_id},
      page_sizes: {page: [w,h]}, stats: {...}
    }
    """
    built = SEC.build_sections(parse)
    secs = built.get("sections") or []
    blocks = built.get("blocks") or []
    sec_of = {}
    for sec in secs:
        for bid in sec.get("block_ids") or []:
            sec_of[bid] = sec

    units = []
    parts = []
    cursor = 0
    for b in blocks:
        text = b.get("text") or ""
        if not text.strip():
            continue
        sec = sec_of.get(b["id"])
        role = (sec or {}).get("role") or "unknown"
        if sec is None and role == "unknown":
            # a block between sections: treat as front matter, never drop it,
            # because dropping it would move every later offset
            role = "front_matter"
        start = cursor
        end = start + len(text)
        unit = {
            "unit_id": b["id"],
            "block_id": b["id"],
            "page": b.get("page") or 1,
            "bbox": b.get("bbox"),
            "kind": b.get("kind") or "paragraph",
            "level": b.get("level") or 0,
            "text": text,
            "start": start,
            "end": end,
            "section_id": (sec or {}).get("section_id"),
            "section_title": (sec or {}).get("title") or "",
            "role": role,
            "section_index": (sec or {}).get("index"),
            "sentences": M.split_sentences(text),
        }
        units.append(unit)
        parts.append(text)
        cursor = end + 2

    text = "\n\n".join(parts)
    by_block = {u["block_id"]: u for u in units}

    page_sizes = {}
    for page in parse.get("pages") or []:
        size = page.get("size") or []
        if len(size) == 2:
            page_sizes[page.get("page")] = list(size)

    sections = []
    for sec in secs:
        if not include_back_matter and sec.get("role") in EXCLUDED_ROLES:
            keep = False
        else:
            keep = bool(sec.get("include_in_notes"))
        sections.append({
            "section_id": sec.get("section_id"),
            "index": sec.get("index"),
            "level": sec.get("level"),
            "number": sec.get("number"),
            "title": sec.get("title"),
            "role": sec.get("role"),
            "role_source": sec.get("role_source"),
            "page_range": sec.get("page_range"),
            "parent": sec.get("parent"),
            "block_ids": list(sec.get("block_ids") or []),
            "chars": sec.get("chars"),
            "claim_eligible": bool(keep),
        })

    stats = {
        "blocks": len(blocks),
        "units": len(units),
        "sections": len(sections),
        "claim_eligible_sections": sum(1 for s in sections if s["claim_eligible"]),
        "chars": len(text),
        "pages": parse.get("page_count"),
        "headings": len(parse.get("headings") or []),
        "tables": len(parse.get("tables") or []),
        "figures": len(parse.get("figures") or []),
        "formulas": len(parse.get("formulas") or []),
        "alignment": built.get("alignment"),
        "alignment_gaps": built.get("gaps") or [],
    }
    return {
        "text": text,
        "sha256": sha256_text(text),
        "length": len(text),
        "units": units,
        "by_block": by_block,
        "sections": sections,
        "alignment": built.get("alignment"),
        "alignment_gaps": built.get("gaps") or [],
        "dropped_headings": built.get("dropped_headings") or [],
        "page_sizes": page_sizes,
        "stats": stats,
        "parse_page_count": parse.get("page_count"),
        "source": parse.get("source") or {},
        "front_matter": parse.get("front_matter") or {},
        "metadata": parse.get("metadata") or {},
        "tables": parse.get("tables") or [],
        "figures": parse.get("figures") or [],
        "formulas": parse.get("formulas") or [],
        "quality": parse.get("quality") or {},
        "typography": parse.get("typography") or {},
        "ocr": parse.get("ocr") or {},
    }


def rebuild_text(parse) -> str:
    """The canonical text, rebuilt from a fresh parse (determinism check)."""
    return build_doc(parse)["text"]


# ---------------------------------------------------------------------------
# lookups used by the decomposer and the verifier
# ---------------------------------------------------------------------------

def section_for(doc, unit):
    sid = unit.get("section_id")
    for sec in doc["sections"]:
        if sec["section_id"] == sid:
            return sec
    return None


def is_front_matter_noise(text: str) -> bool:
    t = (text or "").strip()
    if len(t) < 80:
        return True
    for rx in _FRONT_NOISE:
        if rx.search(t):
            return True
    return False


def eligible_units(doc):
    """Units a claim may be mined from, in reading order."""
    sec_by_id = {s["section_id"]: s for s in doc["sections"]}
    out = []
    for u in doc["units"]:
        if u["kind"] == "heading":
            continue
        sec = sec_by_id.get(u["section_id"])
        if sec is not None and not sec["claim_eligible"]:
            continue
        text = u["text"].strip()
        if len(text) < MIN_CLAIM_SENTENCE or is_boilerplate(text):
            continue
        # author contributions, licence notices, footnotes: not claims
        if is_front_matter_noise(text):
            continue
        out.append(u)
    return out


def quote_of(doc, unit, span):
    """The verbatim text at a span, or '' when the span is out of range."""
    if not span or len(span) != 2:
        return ""
    s, e = int(span[0]), int(span[1])
    if s < 0 or e > len(unit["text"]) or s >= e:
        return ""
    return unit["text"][s:e]


def global_span(unit, span):
    return [unit["start"] + int(span[0]), unit["start"] + int(span[1])]


def find_quote(doc, quote, near_block=None, limit=4):
    """Where does this quote actually live?  Returns [{unit_id, page, span, how}].

    Exact normalised substring first, then whitespace/hyphen-squashed (a quote
    typed from a PDF line break), then a token-overlap fallback used only for
    *reporting*, never for binding: the verifier must not silently accept a
    paraphrase as a quote.
    """
    q = M.norm(quote or "")
    if not q:
        return []
    out = []
    units = doc["units"]
    if near_block and near_block in doc["by_block"]:
        units = sorted(units, key=lambda u: 0 if u["block_id"] == near_block else 1)
    qs = M.squash(quote)
    for u in units:
        if q and q in M.norm(u["text"]):
            span = _span_for(u["text"], quote)
            out.append({"unit_id": u["block_id"], "page": u["page"], "span": span,
                        "how": "exact"})
            if len(out) >= limit:
                return out
        elif qs and qs in M.squash(u["text"]):
            out.append({"unit_id": u["block_id"], "page": u["page"], "span": None,
                        "how": "squashed"})
            if len(out) >= limit:
                return out
    return out


def _span_for(text, quote):
    """Character span of `quote` inside `text`, tolerating normalisation."""
    idx = text.find(quote)
    if idx >= 0:
        return [idx, idx + len(quote)]
    q = M.norm(quote)
    # fall back to a normalised scan: compare squashed text and remap
    for start in range(len(text)):
        piece = text[start:start + len(quote) + 8]
        if M.norm(piece).startswith(q):
            # trim the normalisation tail
            for end in range(len(quote) - 4, len(quote) + 9):
                if start + end <= len(text) and M.norm(text[start:start + end]) == q:
                    return [start, start + end]
            return [start, start + len(quote)]
    return None


def unit_at(doc, block_id):
    return doc["by_block"].get(block_id)

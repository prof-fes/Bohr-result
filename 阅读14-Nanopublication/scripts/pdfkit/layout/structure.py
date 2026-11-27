"""Document structure: headings, outline, captions, references, front matter.

Everything here is inference, so every inference is recorded next to the
evidence that produced it (font size ratio, numbering pattern, position).
"""

from __future__ import annotations

import re

from .segments import median, mode_float

__all__ = [
    "document_profile", "assign_headings", "find_front_matter",
    "caption_info", "split_references", "detect_figures",
]

_NUMBERED = re.compile(
    r"^(?:"
    r"(?P<num>\d{1,2}(?:\.\d{1,2}){0,4})\.?\s+"
    r"|(?P<roman>[IVX]{1,5})\.\s+"
    r"|(?P<alpha>[A-Z])\.\s+"
    r")(?P<title>\S.*)$"
)

_KNOWN_SECTIONS = {
    "abstract", "introduction", "background", "related work", "related works",
    "method", "methods", "methodology", "approach", "model", "architecture",
    "experiments", "experiment", "experimental setup", "setup", "results",
    "evaluation", "analysis", "discussion", "conclusion", "conclusions",
    "future work", "references", "bibliography", "acknowledgements",
    "acknowledgments", "acknowledgement", "appendix", "appendices",
    "supplementary material", "limitations", "preliminaries", "materials and methods",
    "data availability", "funding", "author contributions", "conflicts of interest",
}

_CAPTION_RE = re.compile(
    r"^\s*(?P<kind>Figure|Fig\.|FIGURE|Table|TABLE|Algorithm|Listing|Scheme)"
    r"\s*(?P<num>[0-9]{1,3}|[A-Z][0-9]{1,2}|[IVX]{1,5})"
    r"\s*(?:[:.|]|--|-)\s*(?P<body>.*)$"
)

_REF_HEADING = re.compile(r"^\s*(references|bibliography|literature cited)\s*$", re.I)


def document_profile(page_stats_list):
    """Weighted body size and leading across the whole document."""
    sizes = []
    leads = []
    for st in page_stats_list:
        chars = max(1, int(st.get("char_count", 0)))
        body = st.get("body_size", 10.0)
        sizes.append((body, chars))
        lead = st.get("leading", body * 1.2)
        if lead and 0.8 * body < lead < 3.0 * body:
            leads.append((lead, chars))
    if not sizes:
        return 10.0, 12.0
    total = sum(c for _, c in sizes) or 1
    body = sum(b * c for b, c in sizes) / total
    if leads:
        lt = sum(c for _, c in leads) or 1
        leading = sum(l * c for l, c in leads) / lt
    else:
        leading = body * 1.2
    return round(body, 3), round(leading, 3)


_STOPWORD_TAIL = {
    "a", "an", "the", "to", "of", "in", "is", "are", "was", "were", "and", "or",
    "for", "with", "by", "on", "at", "as", "that", "which", "from", "than",
    "we", "our", "this", "these", "those", "it", "its", "be", "been", "has",
    "have", "had", "not", "can", "will", "would", "should", "may", "might",
}


def _ends_with_stopword(text):
    words = (text or "").strip().rstrip(".,;:").split()
    if not words:
        return True
    return words[-1].lower() in _STOPWORD_TAIL


def assign_headings(blocks, body_size, page_count=1):
    """Assign ``kind='heading'`` and a numeric ``level`` to qualifying blocks.

    Two independent signals are combined: relative type size (stable across a
    paper) and the numbering depth of the heading itself.  A hard gate keeps
    ordinary body paragraphs out even when they are bold or short.
    """
    cands = []
    for b in blocks:
        text = (b.text or "").strip()
        if not text or len(text) > 160:
            continue
        if b.kind in ("caption", "table", "figure", "formula"):
            continue
        words = len(text.split())
        ratio = b.size / body_size if body_size else 1.0
        numbered = _NUMBERED.match(text)
        low = text.lower().strip(" :.")
        named = low in _KNOWN_SECTIONS
        is_bold = b.bold
        big = ratio >= 1.08
        # Gate: a heading must at least look different from body text.
        if not (big or (numbered and ratio >= 0.92) or (named and (is_bold or ratio >= 0.97))
                or (is_bold and ratio >= 0.98 and words <= 12)):
            continue
        if words > 18:
            continue
        ends_sentence = text.endswith(".") and not numbered and not named
        if ends_sentence and len(text) > 50:
            continue
        if len(text) > 3 and text[0].islower():
            continue
        # A line that stops on a function word is a wrapped sentence, not a
        # section title; this is what keeps banners and body lines out.
        if not numbered and not named and _ends_with_stopword(text):
            continue
        score = 0.0
        score += max(0.0, (ratio - 1.02)) * 6.0
        if numbered:
            score += 0.45
        if named:
            score += 0.5
        if is_bold:
            score += 0.15
        if words <= 12:
            score += 0.1
        if score >= 0.15:
            cands.append((b, score, ratio, numbered, named))

    if not cands:
        return []

    sizes = sorted({round(b.size, 1) for b, *_ in cands}, reverse=True)
    size_rank = {s: i for i, s in enumerate(sizes)}
    ranked_all = sorted({round(b.size, 1) for b in blocks}, reverse=True)
    all_rank = {s: i + 1 for i, s in enumerate(ranked_all)}

    for b, score, ratio, numbered, named in cands:
        b.kind = "heading"
        by_size = size_rank.get(round(b.size, 1), 0) + 1
        by_number = 0
        if numbered:
            num = numbered.group("num") or ""
            if num:
                by_number = num.count(".") + 1
            elif numbered.group("roman") or numbered.group("alpha"):
                by_number = 1
        low = (b.text or "").lower().strip(" :.")
        if low == "abstract":
            by_number = 1
        if low.startswith(("references", "bibliography", "appendix", "acknowledg")):
            by_number = by_number or 1
        level = by_number if by_number else by_size
        b.level = max(1, min(6, int(level)))
        b.meta["heading_evidence"] = {
            "size": round(b.size, 2),
            "size_ratio": round(ratio, 3),
            "size_rank": by_size,
            "numbered": bool(numbered),
            "known_section": bool(named),
            "bold": bool(b.bold),
            "score": round(score, 3),
        }
    # Blocks the assembler guessed as headings but that fail the gate are
    # demoted, so a bold sentence in the body never becomes a section.
    accepted = {id(b) for b, *_ in cands}
    for b in blocks:
        if b.kind == "heading" and id(b) not in accepted:
            b.kind = "paragraph"
            b.level = 0
    return cands


_BANNER_HINTS = (
    "arxiv:", "provided proper attribution", "copyright", "license",
    "preprint", "under review", "proceedings of", "issn", "isbn", "doi:",
    "all rights reserved", "creative commons", "submitted to",
)


def _is_banner(text):
    low = (text or "").lower()
    return any(h in low for h in _BANNER_HINTS)


def find_front_matter(blocks, body_size, page_count):
    """Title, authors, abstract and keywords from the first pages."""
    out = {"title": None, "authors": [], "abstract": None, "keywords": []}
    if not blocks:
        return out
    first = [b for b in blocks if b.page == 1] or blocks
    cands = [
        b for b in first
        if b.size >= body_size * 1.18
        and len((b.text or "").strip()) >= 4
        and not _is_banner(b.text)
        and b.kind not in ("table", "figure")
    ]
    title_block = None
    if cands:
        top_size = max(b.size for b in cands)
        group = [b for b in cands if abs(b.size - top_size) < 0.7]
        group.sort(key=lambda b: -b.y0)
        parts = []
        last = None
        for b in group:
            if last is not None and (last.y0 - b.y1) > 2.6 * top_size:
                break
            if len(parts) >= 4:
                break
            parts.append(b.text.strip())
            last = b
        title_block = group[0]
        out["title"] = " ".join(p for p in parts if p)
        out["title_block_id"] = title_block.id

    # Authors: blocks between the title and the abstract, at a middling size.
    stop_below = None
    for b in first:
        if _is_abstract_label(b.text or ""):
            stop_below = b.y0
            break
    name_size_hi = (title_block.size - 0.6) if title_block else body_size * 1.6
    lower_bound = title_block.y0 if title_block else (max(b.y0 for b in first) if first else 0)
    below = [
        b for b in first
        if b is not title_block
        and b.y0 < lower_bound + 1
        and (stop_below is None or b.y0 > stop_below)
        and b.size <= name_size_hi + 0.01
        and b.size >= body_size * 0.80
    ]
    below.sort(key=lambda b: -b.y1)
    names = []
    for b in below[:10]:
        text = (b.text or "").strip()
        if not text:
            continue
        low = text.lower()
        if low.startswith(("abstract", "keywords", "index terms")):
            break
        # _split_authors already trims everything from the first e-mail or
        # affiliation onward, so a block that starts with names is safe to read
        # even when it also carries addresses and institution lines.
        found = _split_authors(text)
        if found:
            for n in found:
                if n.lower() not in {x.lower() for x in names}:
                    names.append(n)
        if len(names) >= 30:
            break
    out["authors"] = names[:30]

    # Abstract: the label itself, or the block that follows the label.
    for b in blocks:
        text = (b.text or "").strip()
        if not text:
            continue
        if _is_abstract_label(text):
            rest = re.sub(r"^\s*abstract\b[\s:.\u2014-]*", "", text, flags=re.I).strip()
            if len(rest) >= 80:
                out["abstract"] = rest
                out["abstract_block_id"] = b.id
                break
    if out["abstract"] is None:
        abstract, blk = _abstract_from_following(blocks)
        out["abstract"] = abstract
        out["abstract_block_id"] = blk.id if blk is not None else None
    # Keywords
    for b in blocks[:40]:
        text = (b.text or "").strip()
        m = re.match(r"^\s*(?:key\s*words?|index terms)\s*[:\u2014-]\s*(.+)$", text, re.I)
        if m:
            out["keywords"] = [k.strip() for k in re.split(r"[;,]", m.group(1)) if k.strip()]
            break
    return out


def _is_abstract_label(text):
    return bool(re.match(r"^\s*abstract\b", text, re.I)) and len(text) < 400


def _abstract_from_following(blocks):
    for i, b in enumerate(blocks):
        if _is_abstract_label((b.text or "")):
            parts = []
            last = None
            for nb in blocks[i + 1:i + 6]:
                if nb.kind in ("heading", "caption", "table"):
                    break
                parts.append(nb.text.strip())
                last = nb
            joined = " ".join(p for p in parts if p)
            if len(joined) > 80:
                return joined, last
            break
    return None, None


_AFFIL = re.compile(
    r"\b(univers\w*|institut\w*|department|school|college|laborator\w*|"
    r"google|microsoft|facebook|meta ai|openai|deepmind|research|inc\.?|ltd\.?|"
    r"center for|centre for|allen institute|amazon|apple|nvidia|baidu|tencent)\b",
    re.I,
)
_NAME_MARKERS = re.compile(r"[\u2217\u2020\u2021\u00a7\u00b6\u2016\u22c6\u2605*]+")


def _split_authors(text):
    """Extract personal names from a title-page author region."""
    if not text:
        return []
    # An e-mail address terminates the name list: after it come affiliations.
    if "@" in text:
        text = re.split(r"\S+@\S+", text)[0]
    # Cut at the first affiliation: everything after it is not a name.
    m = _AFFIL.search(text)
    if m and m.start() > 0:
        text = text[:m.start()]
    elif m and m.start() == 0:
        return []
    # Footnote markers separate names when the document has no commas.
    text = _NAME_MARKERS.sub(",", text)
    text = re.sub(r"\b(\d{1,2}|[a-z])\s*,\s*$", ",", text)
    text = re.sub(r"\s+and\s+", ", ", text)
    parts = re.split(r"[,;]", text)
    names = []
    for p in parts:
        p = re.sub(r"\s+", " ", p).strip(" .;:,-\u2013\u2014")
        p = re.sub(r"\d", "", p).strip()
        if not p or len(p) > 60:
            continue
        if "@" in p or "{" in p or "http" in p.lower():
            continue
        words = p.split()
        if not 1 <= len(words) <= 5:
            continue
        if any(w.lower().strip(".") in ("and", "the", "of", "for") for w in words):
            continue
        if not p[0].isalpha() or not p[0].isupper():
            continue
        if _AFFIL.search(p):
            continue
        names.append(p)
    # Fold: many title pages list authors with no separating punctuation at
    # all ("Jacob Devlin Ming-Wei Chang Kenton Lee ...").  When every token is
    # capitalised and the count is even, two-token names are the only reading
    # that makes sense.
    if not names and not re.search(r"[,;]", text):
        toks = [t for t in text.split() if t]
        if len(toks) >= 2 and len(toks) % 2 == 0 and len(toks) <= 40 \
                and all(t[:1].isupper() and not any(ch.isdigit() for ch in t) for t in toks):
            pairs = [" ".join(toks[i:i + 2]) for i in range(0, len(toks), 2)]
            names = pairs
    # Keep the order they appeared in and drop near-duplicates.
    seen = set()
    out = []
    for n in names:
        key = n.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(n)
    return out[:30]


def caption_info(text):
    """Return ``(kind, number, body)`` when a block is a figure/table caption."""
    m = _CAPTION_RE.match(text or "")
    if not m:
        return None
    kind = m.group("kind").lower()
    if kind.startswith("fig"):
        kind = "figure"
    elif kind.startswith("tab"):
        kind = "table"
    elif kind.startswith("sch"):
        kind = "scheme"
    return kind, m.group("num"), m.group("body").strip()


def detect_figures(blocks, page_content, page_number, page_area, body_size):
    """Figure records from image XObjects, vector clusters and captions."""
    figures = []
    if page_content is not None:
        for (x0, y0, x1, y1, name, wpx, hpx, bpc, cs) in page_content.images:
            if (x1 - x0) < 24 or (y1 - y0) < 24:
                continue
            figures.append({
                "kind": "image",
                "page": page_number,
                "bbox": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
                "name": name,
                "pixels": [wpx, hpx],
                "bits_per_component": bpc,
                "color_space": cs,
                "caption": None,
            })
    # vector clusters: many graphic primitives in a region with little text
    if page_content is not None and (page_content.segments or page_content.rects):
        cluster = _vector_cluster(page_content, blocks)
        if cluster is not None:
            figures.append(cluster | {"page": page_number})
    for f in figures:
        f["caption"] = _nearest_caption(f["bbox"], blocks)
    return figures


def _vector_cluster(page_content, blocks, min_marks=40):
    marks = []
    for (x0, y0, x1, y1, lw, gray) in page_content.segments:
        marks.append((min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))
    for (x0, y0, x1, y1, gray, filled) in page_content.rects:
        marks.append((x0, y0, x1, y1))
    if len(marks) < min_marks:
        return None
    x0 = min(m[0] for m in marks)
    y0 = min(m[1] for m in marks)
    x1 = max(m[2] for m in marks)
    y1 = max(m[3] for m in marks)
    if (x1 - x0) < 60 or (y1 - y0) < 40:
        return None
    return {
        "kind": "vector",
        "bbox": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
        "marks": len(marks),
        "caption": None,
        "note": "grouped vector primitives; a rendered preview is required to judge content",
    }


def _nearest_caption(bbox, blocks, max_gap=40.0):
    best = None
    for b in blocks:
        info = caption_info(b.text)
        if not info:
            continue
        gap = abs(b.y1 - bbox[1]) if b.y1 >= bbox[1] else abs(bbox[3] - b.y0)
        if gap <= max_gap and (best is None or gap < best[0]):
            best = (gap, b, info)
    if best is None:
        return None
    _, block, (kind, num, body) = best
    return {"kind": kind, "number": num, "text": block.text.strip(),
            "block_id": getattr(block, "id", None),
            "bbox": block.bbox()}


def split_references(blocks):
    """Entries after a References/Bibliography heading."""
    out = []
    start = None
    for i, b in enumerate(blocks):
        if b.kind == "heading" and _REF_HEADING.match((b.text or "")):
            start = i + 1
            break
    if start is None:
        return out
    cur = []
    for b in blocks[start:]:
        if b.kind == "heading":
            break
        text = (b.text or "").strip()
        if not text:
            continue
        for piece in _split_ref_pieces(text):
            if _starts_reference(piece) and cur:
                out.append(_ref_entry(cur, b.page))
                cur = [piece]
            else:
                cur.append(piece)
    if cur:
        out.append(_ref_entry(cur, blocks[-1].page if blocks else 1))
    return out


_REF_START = re.compile(r"^(?:\[\d{1,3}\]|\d{1,3}\.\s|[A-Z][A-Za-z\-']+,\s[A-Z])")


def _split_ref_pieces(text):
    """Break a multi-entry block into single entries."""
    marks = [m.start() for m in re.finditer(r"\[\d{1,3}\]", text)]
    if len(set(marks)) >= 2:
        marks = sorted(set(marks))
        return [text[a:b].strip() for a, b in zip(marks, marks[1:] + [len(text)]) if a < b]
    # "1. Author ... 2. Author ..." style
    marks = [m.start() for m in re.finditer(r"(?<![0-9])(\d{1,3})\.\s+[A-Z]", text)]
    if len(set(marks)) >= 2:
        marks = sorted(set(marks))
        return [text[a:b].strip() for a, b in zip(marks, marks[1:] + [len(text)]) if a < b]
    # Author-year bibliographies carry no leading marker; a new entry usually
    # starts with "Surname, I." right after a full stop.
    marks = [m.start() for m in re.finditer(r"(?<=\.)\s+(?=[A-Z][A-Za-z\-']+,\s+[A-Z])", text)]
    if len(marks) >= 3:
        cuts = [0] + marks
        return [text[a:b].strip() for a, b in zip(cuts, cuts[1:] + [len(text)]) if a < b]
    return [text]


def _starts_reference(text):
    return bool(_REF_START.match(text or ""))


def _ref_entry(parts, page):
    text = " ".join(p.strip() for p in parts if p.strip())
    num = None
    m = re.match(r"^\[(\d{1,3})\]", text)
    if m:
        num = m.group(1)
        text = text[m.end():].strip()
    else:
        m = re.match(r"^(\d{1,3})\.\s", text)
        if m:
            num = m.group(1)
            text = text[m.end():].strip()
    year = None
    my = re.search(r"\((?:19|20)\d{2}[a-z]?\)|\b(?:19|20)\d{2}\b", text)
    if my:
        year = my.group(0).strip("()")
    return {"number": num, "year": year, "text": text, "page": page}

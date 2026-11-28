"""Turn a raw reference entry into a record the citation renderer can trust.

The vendored ``refparse`` module is good at *typed* lists (GB/T 7714 with ``[J]``
tags, IEEE with quoted titles).  Reference lists in real papers are often none of
those shapes: NeurIPS/ICLR produce ``Authors. Year. Title. Venue, pages.`` and
ACL produces the same with the year after the authors.  This module adds the one
thing those lists need -- a **year anchor** that decides where the author list
ends -- and then reuses ``record``/``style`` for rendering.

Everything here is deliberately shape-based rather than statistical: a
bibliography entry has exactly one year in almost every format, and the position
of that year relative to the first period is a better signal than any heuristic
about capitalisation.  When even that fails, the record is marked ``partial`` or
``failed`` and the writer is told, rather than being handed a citation with the
wrong year.
"""

from __future__ import annotations

import re

from . import record as R
from . import textutil as T

YEAR_ANCHOR = re.compile(r"(?<![\d/.\-\u2013\u2014])((?:19|20)\d{2})([a-z]?)(?![\d\-\u2013\u2014])")
PAGE_RANGE_RE = re.compile(r"\b(?:pages?|pp\.?)\s*(\d{1,6})\s*[-\u2013\u2014]\s*(\d{1,6})", re.I)
QUOTED_TITLE_RE = re.compile(u"[\u201c\"](.+?)[\u201d\"]")
ARXIV_RE = re.compile(r"(?:arXiv[:\s]*|abs/|CoRR,?\s*abs/|arxiv\.org/abs/)(\d{4}\.\d{4,5})", re.I)
DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"<>]+", re.I)
NUMBER_PREFIX_RE = re.compile(r"^\s*(?:\[\s*\d{1,3}\s*\]|\d{1,3}\s*[.)])\s+")

#: words that cannot open a person's name, so a segment starting with them is a
#: title or a venue rather than an author list.
NOT_A_NAME_WORD = {
    "in", "proceedings", "proc", "journal", "transactions", "advances",
    "conference", "workshop", "learning", "research", "press", "university",
    "arxiv", "corr", "technical", "report", "available", "abstract", "edited",
    "preprint", "the", "a", "an", "on", "towards", "toward", "deep", "neural",
    "attention", "layer", "learning", "recurrent", "convolutional", "sequence",
    "masked", "language", "model", "models", "network", "networks",
}


def _clean(text):
    text = T.latex_to_text(text or "")
    text = text.replace("\x96", "-").replace("\x97", "-")
    text = re.sub(r"\s+", " ", text).strip()
    return text


SEGMENT_RE = re.compile(
    r"(?<![A-Z])\.\s*(?=[A-Z\u4e00-\u9fff]|arXiv|CoRR|In[A-Z]|In\s|Proc|pages|https?://|"
    r"Journal|Proceedings|Transactions|Advances|Conference|Workshop|Technical)")


def _sentence_split(text):
    """Split into the reference's own segments (naive, but a reference is short).

    PDF text extraction eats the space after a period often enough that a plain
    ``\\.\\s+`` split leaves the venue glued to the title (``Layer
    normalization.arXiv preprint``), so the split point is the period itself.
    """
    parts = SEGMENT_RE.split(text or "")
    return [p.strip() for p in parts if p and p.strip()]


def _looks_like_authors(segment):
    segment = segment.strip().rstrip(",;")
    if not segment or len(segment) > 300:
        return False
    words = re.findall(u"[A-Za-z\\u00c0-\\u024f\\u4e00-\\u9fff][\\w'\u2019\\-\\u4e00-\\u9fff\\.]*",
                       segment)
    if not words or len(words) > 40:
        return False
    if YEAR_ANCHOR.search(segment):
        return False
    first = words[0].lower()
    if first in NOT_A_NAME_WORD:
        return False
    # a title usually carries more function words than an author list
    function = sum(1 for w in words if w.lower() in
                   ("of", "for", "with", "using", "via", "and", "the", "to", "in", "on"))
    if function > max(2, len(words) // 3):
        return False
    return True


_AUTHOR_START_RE = re.compile(
    r"^(?:"
    r"[A-Z][A-Za-z\u00c0-\u024f'\u2019\-]+,\s*(?:[A-Z]\.|[A-Z][a-z]+)"      # Surname, X.
    r"|(?:[A-Z][a-z]+\s+){1,3}[A-Z][a-z]+(?:\s*,\s*|\s+(?:and|&)\s+)"        # First Last, / First Last and
    r"|(?:and|&)\s+[A-Z]"                                                    # continuation of a list
    r"|[A-Z]\.[,\s]"                                                         # a bare initial
    r")")


def _starts_like_author(segment):
    """True when ``segment`` still looks like part of the author list."""
    return bool(_AUTHOR_START_RE.match((segment or "").strip()))


def _split_author_title(text):
    """Return (authors_str, rest) using the year anchor when it is early."""
    for match in YEAR_ANCHOR.finditer(text):
        pos = match.start()
        if pos > 0.65 * len(text):
            break
        after = text[match.end():]
        if not re.match(r"\s*[.)]", after) and not re.match(r"\s*$", after):
            continue
        authors = text[:pos].strip().rstrip("(.[,; ")
        if _looks_like_authors(authors):
            rest = after.lstrip(".) ").strip()
            return authors, rest, match.group(1)
    # An author list ends where a period is followed by something that is not more
    # author list.  A period after an initial ("Levskaya, A.") makes the naive
    # sentence split useless here, so every ". " is tested in order.
    for split in re.finditer(r"\.\s+", text):
        left = text[:split.start()].strip()
        right = text[split.end():].strip()
        if len(right) < 20 or not _looks_like_authors(left):
            continue
        if _starts_like_author(right):
            continue
        return left, right, ""
    parts = _sentence_split(text)
    if len(parts) >= 2 and _looks_like_authors(parts[0]):
        cut = text.find(parts[0])
        cut = 0 if cut < 0 else cut + len(parts[0])
        return parts[0], text[cut:].lstrip(" .;,"), ""
    return "", text, ""


def _parse_authors(raw):
    if not raw:
        return []
    raw = raw.strip().rstrip(",;. ")
    if not raw:
        return []
    # "Lastname, F. M., Lastname2, F., & Lastname3, G." -- APA inverted lists need
    # a different split from "Firstname Lastname, Firstname Lastname"
    inverted = len(re.findall(r"[A-Z][a-z\u00c0-\u024f'\u2019\-]+,\s*(?:[A-Z]\.)", raw))
    chunks = []
    if inverted >= 2:
        raw = raw.replace("&", ",").replace(" and ", ",")
        pieces = [p.strip() for p in raw.split(",") if p.strip()]
        i = 0
        while i < len(pieces):
            chunk = pieces[i]
            if i + 1 < len(pieces) and re.match(r"^(?:[A-Z]\.\s*)+$", pieces[i + 1] + " "):
                chunks.append(chunk + ", " + pieces[i + 1])
                i += 2
            elif i + 1 < len(pieces) and re.match(r"^[A-Z]\.", pieces[i + 1]):
                chunks.append(chunk + ", " + pieces[i + 1])
                i += 2
            else:
                chunks.append(chunk)
                i += 1
    else:
        raw = re.sub(r"\s+&\s+", ", ", raw)
        raw = re.sub(r"\s+and\s+", ", ", raw)
        chunks = [p.strip() for p in raw.split(",") if p.strip()]
    authors = []
    for chunk in chunks:
        chunk = chunk.strip().strip(".")
        if not chunk or len(chunk) > 80:
            continue
        if re.match(r"^(?:et al|and)$", chunk, re.I):
            continue
        author = R.Author.parse(chunk)
        if author.family or author.literal:
            authors.append(author)
    return authors


def _pick_year(text, preferred=""):
    if preferred and preferred.isdigit():
        return int(preferred)
    candidates = []
    for match in YEAR_ANCHOR.finditer(text):
        start = match.start()
        window = text[max(0, start - 12):match.end() + 8]
        if re.search(r"(?:pages?|pp\.)\s*\d{1,6}\s*[-\u2013\u2014]?\s*$", text[:start], re.I):
            continue
        if re.search(r"abs/|\d{4}\.\d{4,5}", window):
            continue
        candidates.append(int(match.group(1)))
    if not candidates:
        return None
    return candidates[-1]


def parse_entry(raw, source_file="", source_format="reference-list", index=0):
    """Parse one reference entry into a :class:`record.Record`."""
    text = _clean(NUMBER_PREFIX_RE.sub("", (raw or "").strip()))
    rec = R.Record(key="", type="other")
    rec.raw = (raw or "").strip()
    rec.source_file = source_file
    rec.source_format = source_format
    rec.source_index = index
    rec.uid = "%s:%d" % (source_format, index)
    if not text:
        rec.parse_quality = "failed"
        return rec

    doi = DOI_RE.search(text)
    if doi:
        rec.doi = T.clean_doi(doi.group(0).rstrip(".,;"))
    arxiv = ARXIV_RE.search(text)
    if arxiv:
        rec.arxiv = arxiv.group(1)

    quoted = QUOTED_TITLE_RE.search(text)
    authors_str, rest, early_year = _split_author_title(text)
    if quoted:
        rec.title = _clean(quoted.group(1)).strip(" .,;:")
        before = text[:quoted.start()].strip().rstrip(",;. ")
        after = text[quoted.end():].strip().lstrip(",;. ")
        rec.authors = _parse_authors(before)
        venue_text = after
    else:
        rec.authors = _parse_authors(authors_str)
        segments = _sentence_split(rest)
        # skip a bare year segment ("2018.") left over from the author-year shape
        while segments and re.match(r"^\(?\d{4}[a-z]?\)?\.?$", segments[0]):
            segments.pop(0)
        if segments:
            title = segments[0]
            if len(title) < 12 and len(segments) > 1:
                title = title + ". " + segments[1]
                segments = segments[1:]
            rec.title = _clean(title).strip(" .,;:")
            venue_text = " ".join(segments[1:]) if len(segments) > 1 else ""
        else:
            venue_text = ""

    pages = PAGE_RANGE_RE.search(text)
    if pages:
        rec.pages = "%s-%s" % (pages.group(1), pages.group(2))
        venue_text = PAGE_RANGE_RE.sub("", venue_text or "").strip(" ,;")
    if venue_text:
        venue = re.split(r"(?<![A-Z])\.\s+", venue_text)[0]
        rec.container = _clean(venue).strip(" .,;:")
    if not rec.container:
        # last resort: a venue phrase anywhere in the entry
        venue_match = re.search(
            r"((?:In|in)\s+[A-Z][^.]{4,120}|[A-Z][A-Za-z ]{3,60}(?:Conference|Journal|"
            r"Transactions|Proceedings|Letters|Review|Workshop|Symposium)[^.]{0,60}|"
            r"arXiv preprint[^,]{0,60}|CoRR[^,]{0,40})", text)
        if venue_match:
            rec.container = _clean(venue_match.group(1)).strip(" .,;:")[:160]
    rec.year = _pick_year(text, early_year)
    if not rec.year and rec.arxiv:
        candidate = re.match(r"(\d{2})(\d{2})\.", rec.arxiv)
        if candidate and int(candidate.group(1)) >= 90:
            rec.year = 1900 + int(candidate.group(1))
        elif candidate:
            rec.year = 2000 + int(candidate.group(1))

    lowered = text.lower()
    if rec.arxiv or re.search(r"arxiv|corr", lowered):
        rec.type = "preprint"
    elif re.search(r"\bin\s+(?:proc|proceedings|conference|workshop|advances|iclr|neurips|acl|emnlp|naacl|aaai|cvpr|icml)", lowered):
        rec.type = "conference"
    elif re.search(r"journal|transactions|letters|review", lowered):
        rec.type = "article"
    elif rec.pages:
        rec.type = "article"

    if rec.title and rec.authors and rec.year:
        rec.parse_quality = "full"
    elif rec.title and (rec.authors or rec.year):
        rec.parse_quality = "partial"
    else:
        rec.parse_quality = "failed"
    return rec


def record_key(rec):
    """A stable identity for a work, used for dedupe and for binding mentions."""
    if rec.doi_key():
        return "doi:" + rec.doi_key()
    if rec.arxiv_key():
        return "arxiv:" + rec.arxiv_key()
    if rec.title_key():
        return "title:" + rec.title_key()
    return "raw:" + T.norm_key(rec.raw or "")[:80]


def surname(rec):
    return T.norm_key(rec.surname() or "")


def label(rec):
    """Short human label: ``Surname et al., 2017``."""
    surname_text = rec.surname()
    if not surname_text:
        return (rec.title_display() or rec.raw or "")[:40]
    many = len(rec.authors or []) > 2
    year = rec.year_str()
    return "%s%s%s" % (surname_text, " et al." if many else "", (", " + year) if year else "")


def dedupe(records):
    """Merge records that are the same work; returns (records, merged_pairs)."""
    out = []
    seen = {}
    merged = []
    for rec in records:
        key = record_key(rec)
        if key in seen:
            keep = seen[key]
            keep.merge_missing(rec)
            keep.merged_from.append(rec.uid or rec.raw[:60])
            merged.append({"kept": keep.uid, "merged": rec.uid or rec.raw[:60]})
            continue
        # a title match under a different identifier is still the same paper
        title_key = rec.title_key()
        if title_key and ("title:" + title_key) in seen:
            keep = seen["title:" + title_key]
            keep.merge_missing(rec)
            keep.merged_from.append(rec.uid or rec.raw[:60])
            merged.append({"kept": keep.uid, "merged": rec.uid or rec.raw[:60]})
            continue
        seen[key] = rec
        if title_key:
            seen["title:" + title_key] = rec
        out.append(rec)
    return out, merged

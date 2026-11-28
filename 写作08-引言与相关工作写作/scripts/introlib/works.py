"""Harvest the works a paper cites, and the sentences that characterise them.

Two identities have to be kept apart:

* the **bibliographic record** -- what the reference list says a work *is*
  (authors, year, title, venue).  This is what a citation renders;
* the **mention** -- the sentence in the paper that says what the work *did*.
  This is what a related-work sentence is allowed to claim.

A mention is bound to a record through the paper's own citation markers.  When
the markers cannot be resolved with confidence (a numeric list whose numbering
was lost in PDF extraction is the common case), the mention is *not* guessed: it
is recorded as ``weak``, the mapping is marked unverified, and the writer is
restricted to paragraph-scoped attribution instead of sentence-scoped claims.
Misattributing a sentence to the wrong paper is the worst failure this skill can
produce, so the mapping has to prove itself before it is used.
"""

from __future__ import annotations

import re

from . import cues
from . import refwork
from . import textutil as T

NUMERIC_MARK_RE = re.compile(r"\[(\d{1,3}(?:\s*[,;\-\u2013]\s*\d{1,3})*)\]")
AUTHOR_YEAR_MARK_RE = re.compile(
    r"\(([A-Z][A-Za-z\u00c0-\u024f'\u2019\-]{1,}(?:\s+(?:et\s+al\.?|and|&)\s+"
    r"[A-Za-z\u00c0-\u024f'\u2019\-]{1,})?)\s*(?:et\s+al\.?)?,?\s*(\d{4})[a-z]?\)")
AUTHOR_YEAR_NARRATIVE_RE = re.compile(
    r"([A-Z][A-Za-z\u00c0-\u024f'\u2019\-]{1,})\s+(?:et\s+al\.?|and\s+[A-Z]"
    r"[A-Za-z\u00c0-\u024f'\u2019\-]{1,})?\s*\((\d{4})[a-z]?\)")
ZH_AUTHOR_YEAR_RE = re.compile(u"([\\u4e00-\\u9fff]{2,4})(?:\\s*等)?\\s*[,，]\\s*(\\d{4})")


class Mention(object):
    __slots__ = ("work_id", "doc_id", "block_id", "start", "end", "sentence",
                 "sentence_start", "sentence_end", "marker", "kind", "flags")

    def __init__(self, **kw):
        for slot in self.__slots__:
            setattr(self, slot, kw.get(slot))

    def to_dict(self):
        return {
            "work_id": self.work_id, "doc_id": self.doc_id, "block_id": self.block_id,
            "span": [self.start, self.end], "marker": self.marker, "kind": self.kind,
            "sentence": self.sentence, "flags": self.flags or {},
        }


class Work(object):
    """A cited work: its record, its mentions, and how the writer must describe it."""

    def __init__(self, work_id, rec):
        self.work_id = work_id
        self.rec = rec
        self.mentions = []
        self.group_id = ""
        self.classes = []
        self.number = 0
        self.notes = []

    # -- record passthrough ------------------------------------------------
    @property
    def year(self):
        return self.rec.year_int or 0

    @property
    def surname(self):
        return self.rec.surname()

    @property
    def title(self):
        return self.rec.title_display()

    def label(self):
        return refwork.label(self.rec)

    def mention_count(self):
        return len(self.mentions)

    def best_sentence(self):
        """The most informative sentence this paper wrote about the work."""
        scored = []
        for mention in self.mentions:
            flags = mention.flags or {}
            score = 0
            if flags.get("limitation"):
                score += 3
            if flags.get("result"):
                score += 2
            if flags.get("approach"):
                score += 2
            score += min(len(mention.sentence or "") / 120.0, 2.0)
            scored.append((score, mention))
        if not scored:
            return None
        scored.sort(key=lambda pair: -pair[0])
        return scored[0][1]

    def limitation_sentence(self):
        for mention in self.mentions:
            if (mention.flags or {}).get("limitation"):
                return mention
        return None

    def result_sentence(self):
        for mention in self.mentions:
            if (mention.flags or {}).get("result"):
                return mention
        return None

    def metadata_missing(self):
        missing = []
        if not self.rec.authors:
            missing.append("authors")
        if not self.year:
            missing.append("year")
        if not (self.rec.container or self.rec.arxiv or self.rec.doi or self.rec.url):
            missing.append("source")
        return missing

    def to_dict(self):
        return {
            "work_id": self.work_id, "label": self.label(), "number": self.number,
            "title": self.title, "year": self.year or None,
            "surnames": [a.surname() for a in (self.rec.authors or [])][:8],
            "container": self.rec.container or "",
            "doi": self.rec.doi or "", "arxiv": self.rec.arxiv or "",
            "type": self.rec.type, "parse_quality": self.rec.parse_quality,
            "group_id": self.group_id, "classes": self.classes,
            "mentions": len(self.mentions),
            "metadata_missing": self.metadata_missing(),
            "raw": (self.rec.raw or "")[:400],
        }


class Library(object):
    """All works in the case, with the citation mapping and its confidence."""

    def __init__(self):
        self.works = []
        self.by_id = {}
        self.notes = []
        self.unmatched_mentions = []
        self.numeric_mapping_verified = None
        self.mapping_confidence = 0.0
        self.source_style = "unknown"
        self.entries_raw = []

    def add(self, work):
        self.works.append(work)
        self.by_id[work.work_id] = work
        return work

    def by_number(self, n):
        for work in self.works:
            if work.number == n:
                return work
        return None

    def find(self, surname, year=None):
        surname_key = T.norm_key(surname or "")
        if not surname_key:
            return None
        hits = [w for w in self.works if T.norm_key(w.surname) == surname_key]
        if year:
            exact = [w for w in hits if str(w.year) == str(year)]
            if exact:
                return exact[0]
        if hits:
            return hits[0]
        # a two-word surname ("van Merrienboer") or an abbreviated one
        for work in self.works:
            if surname_key and surname_key in T.norm_key(work.surname):
                return work
        return None

    def renumber(self):
        """Number works by their first appearance, not by the source's list."""
        order = []
        for work in self.works:
            first = min((m.start for m in work.mentions), default=None)
            order.append((0 if first is not None else 1, first or 0, work.work_id, work))
        order.sort(key=lambda item: (item[0], item[1], item[2]))
        for index, item in enumerate(order, 1):
            item[3].number = index
        self.works = [item[3] for item in order]

    def to_dict(self, limit=None):
        works = self.works if limit is None else self.works[:limit]
        return {
            "style": self.source_style,
            "works": len(self.works),
            "mapping_confidence": round(self.mapping_confidence, 3),
            "numeric_mapping_verified": self.numeric_mapping_verified,
            "unmatched_mentions": len(self.unmatched_mentions),
            "notes": self.notes,
            "library": [w.to_dict() for w in works],
        }


def _sentence_bounds(text, pos):
    start = 0
    for match in re.finditer(r"(?<=[.!?\u3002\uff01\uff1f])\s+", text):
        if match.start() >= pos:
            return start, match.start()
        start = match.end()
    return start, len(text)


def _expand_numeric(spec):
    values = []
    for part in re.split(r"[,;]", spec):
        part = part.strip()
        dash = re.match(r"^(\d{1,3})\s*[-\u2013]\s*(\d{1,3})$", part)
        if dash:
            low, high = int(dash.group(1)), int(dash.group(2))
            if 0 < low <= high <= low + 30:
                values.extend(range(low, high + 1))
            continue
        if part.isdigit():
            values.append(int(part))
    return values


def _overlap_score(text, rec):
    """How much a sentence looks like it is talking about ``rec``."""
    key = T.norm_key(text or "")
    if not key:
        return 0.0
    score = 0.0
    surname = T.norm_key(rec.surname() or "")
    if surname and surname in key:
        score += 1.0
    for author in (rec.authors or [])[:4]:
        part = T.norm_key(author.surname())
        if part and part in key:
            score += 0.3
    title_words = [w for w in T.words(rec.title or "") if len(w) >= 5]
    for word in title_words[:6]:
        if T.norm_key(word) in key:
            score += 0.25
    if rec.year and str(rec.year) in (text or ""):
        score += 0.2
    return score


def harvest(case, structure, related_structures=None):
    """Build the :class:`Library` for a case."""
    library = Library()
    records = []

    entries = list(structure.reference_entries)
    library.entries_raw = entries
    for index, raw in enumerate(entries, 1):
        records.append(refwork.parse_entry(raw, source_file=str(structure.doc.path or ""),
                                          source_format="reference-list", index=index))
    for path in getattr(case, "bibliography_paths", []) or []:
        try:
            text = T.read_str(path)
        except OSError:
            continue
        for index, raw in enumerate(_bib_entries(text, path.suffix.lower()), 1):
            records.append(refwork.parse_entry(raw, source_file=str(path),
                                              source_format=path.suffix.lstrip("."),
                                              index=index))
    if not records:
        library.notes.append("no reference list and no bibliography file: "
                            "cited works can only be described from the paper's own text")
        return library

    deduped, merged = refwork.dedupe(records)
    if merged:
        library.notes.append("merged %d duplicate reference entries" % len(merged))
    for index, rec in enumerate(deduped, 1):
        library.add(Work("W%02d" % index, rec))
    _harvest_mentions(library, structure, related_structures or [])
    library.renumber()
    return library


def _bib_entries(text, suffix):
    if suffix in (".bib",):
        chunks = re.split(r"\n\s*@", "\n" + text)
        out = []
        for chunk in chunks:
            chunk = chunk.strip()
            if not chunk:
                continue
            fields = dict(re.findall(r"(\w+)\s*=\s*[{\"](.+?)[}\"]\s*,?\s*\n", chunk + "\n", re.S))
            if not fields:
                continue
            parts = []
            if fields.get("author"):
                parts.append(fields["author"].replace(" and ", ", ") + ".")
            if fields.get("year"):
                parts.append(fields["year"] + ".")
            if fields.get("title"):
                parts.append(re.sub(r"[{}]", "", fields["title"]) + ".")
            venue = fields.get("journal") or fields.get("booktitle") or fields.get("publisher") or ""
            if venue:
                venue = re.sub(r"[{}]", "", venue)
                pages = fields.get("pages", "")
                parts.append(venue + (", " + pages if pages else "") + ".")
            out.append(" ".join(parts))
        return out
    if suffix in (".ris",):
        entries, current = [], []
        for line in text.splitlines():
            if line.startswith("ER  -"):
                if current:
                    entries.append(" ".join(current))
                current = []
            elif re.match(r"^(AU|TI|PY|JO|T2|BT)  -", line):
                current.append(re.sub(r"^\w\w  - ", "", line).strip())
        if current:
            entries.append(" ".join(current))
        return entries
    return [line for line in text.splitlines() if len(line.strip()) > 25]


def _looks_like_table_row(text):
    """True for a line that is a table row rather than prose.

    A results table in a PDF arrives as text, and every cell can look like a
    citation context -- which is how a "limitation" ends up quoted from
    ``(2014) semi-supervised 92.1 Transformer``.  Rows are excluded at harvest
    time so no later stage can quote one.
    """
    text = text or ""
    digits = len(re.findall(r"\d", text))
    if digits >= 6 or (len(text) > 0 and digits / float(len(text)) > 0.12):
        return True
    tokens = text.split()
    numeric = sum(1 for token in tokens if re.fullmatch(r"[-+.,]?\d[\d.,%]*", token))
    return len(tokens) >= 3 and numeric / float(len(tokens)) > 0.4


CAPTION_RE = re.compile(r"^\s*(?:Figure|Fig\.?|Table|图|表)\s*\d{1,3}\s*[.:：]", re.I)
ACK_RE = re.compile(
    r"(?:grateful|thank|acknowledg|funding|grant|supported by|corresponding author|"
    r"equal contribution|listing order|致谢|感谢|基金|通讯作者|同等贡献)", re.I)


def _harvest_mentions(library, structure, related_structures):
    numeric = []
    author_year = []
    for block in structure.own_blocks():
        text = block.text
        if len(text) < 12 or _looks_like_table_row(text):
            continue
        # a caption is not a characterisation of a work, and an acknowledgement is
        # not evidence about one
        if CAPTION_RE.match(text) or ACK_RE.search(text):
            continue
        for match in NUMERIC_MARK_RE.finditer(text):
            numeric.append((block, match))
        for match in AUTHOR_YEAR_MARK_RE.finditer(text):
            author_year.append((block, match))
        for match in AUTHOR_YEAR_NARRATIVE_RE.finditer(text):
            author_year.append((block, match))
        for match in ZH_AUTHOR_YEAR_RE.finditer(text):
            author_year.append((block, match))

    # -- numeric markers ---------------------------------------------------
    numeric_hits = 0
    numeric_ok = 0
    for block, match in numeric:
        numbers = _expand_numeric(match.group(1))
        start, end = _sentence_bounds(block.text, match.start())
        sentence = block.text[start:end]
        for number in numbers:
            work = None
            by_position = [w for w in library.works if w.rec.source_index == number]
            if by_position:
                work = by_position[0]
            if work is None:
                continue
            score = _overlap_score(sentence + " " + block.text[max(0, match.start() - 200):match.start()], work.rec)
            numeric_hits += 1
            if score >= 0.25:
                numeric_ok += 1
            _add_mention(work, block, match, sentence, start, end, "numeric", score)

    # -- author-year markers ----------------------------------------------
    for block, match in author_year:
        groups = match.groups()
        surname = groups[0] if groups else ""
        year = groups[1] if len(groups) > 1 else ""
        work = library.find(surname, year)
        start, end = _sentence_bounds(block.text, match.start())
        sentence = block.text[start:end]
        if work is None:
            library.unmatched_mentions.append({
                "marker": match.group(0), "surname": surname, "year": year,
                "block_id": block.id, "sentence": sentence[:200],
                "why": "no reference entry matches this author-year marker",
            })
            continue
        _add_mention(work, block, match, sentence, start, end, "author-year",
                     _overlap_score(sentence, work.rec))

    if numeric:
        confidence, how = _numeric_confidence(library, numeric)
        library.mapping_confidence = confidence
        library.numeric_mapping_verified = confidence >= 0.6
        if library.numeric_mapping_verified:
            library.notes.append("numeric markers resolved by %s (confidence %.2f)"
                                 % (how, confidence))
        if not library.numeric_mapping_verified:
            library.notes.append(
                "numeric citation markers could not be matched to reference entries "
                "reliably (%s, %.0f%% agreement); sentence-level attribution is disabled, "
                "works are attributed at paragraph scope instead" % (how, 100 * confidence))
            # downgrade the unreliable kind so the writer knows the difference
            for work in library.works:
                for mention in work.mentions:
                    if mention.kind == "numeric":
                        mention.kind = "numeric-unverified"
    elif author_year:
        library.mapping_confidence = 1.0 if not library.unmatched_mentions else \
            len(author_year) / float(len(author_year) + len(library.unmatched_mentions))
        library.numeric_mapping_verified = True
    else:
        library.notes.append(
            "no in-text citation markers were recoverable from this document; a work is "
            "tied to a sentence only where its author's surname appears in it, which is "
            "weaker evidence and is marked as such")
        _harvest_surname_mentions(library, structure)
        library.mapping_confidence = 0.4
        library.numeric_mapping_verified = False
        for work in library.works:
            for mention in work.mentions:
                if mention.kind == "surname-only":
                    mention.kind = "surname"

    for work in library.works:
        flags = {}
        for mention in work.mentions:
            for key, value in (mention.flags or {}).items():
                if value:
                    flags[key] = flags.get(key, 0) + 1
        work.flag_counts = flags

    _attach_related_evidence(library, related_structures)


def _numeric_confidence(library, numeric):
    """How far the numeric marker -> entry mapping can be trusted, and on what basis.

    Three independent bases, strongest first:

    ``explicit numbering``
        the reference list itself carries ``[n]`` / ``n.`` prefixes, so the mapping
        is stated by the source rather than inferred;
    ``citation order``
        the numbers first appear in ascending order, which is what a numeric style
        that numbers by first appearance produces;
    ``author overlap``
        the citing sentence shares a surname or a title word with the entry, which
        only works for papers that name authors in the running text.

    A paper that uses bare numbers and an alphabetical list with no prefixes has
    none of these, and its mentions stay unverified on purpose.
    """
    entries = library.entries_raw or []
    if entries and sum(1 for e in entries if re.match(r"^\s*(?:\[\s*\d{1,3}\s*\]|\d{1,3}\s*[.)])", e)) >= max(2, len(entries) - 1):
        return 1.0, "explicit numbering in the reference list"

    first_seen = {}
    order = 0
    for block, match in numeric:
        order += 1
        for number in _expand_numeric(match.group(1)):
            if number not in first_seen:
                first_seen[number] = order
    if len(first_seen) >= 2:
        by_appearance = sorted(first_seen, key=lambda n: first_seen[n])
        consistent = sum(1 for expected, actual in enumerate(by_appearance, 1)
                         if expected == actual)
        ratio = consistent / float(len(by_appearance))
        if ratio >= 0.8:
            return ratio, "citation order"

    hits = 0
    ok = 0
    for block, match in numeric:
        for number in _expand_numeric(match.group(1)):
            work = _by_source_index(library, number)
            if work is None:
                continue
            start, end = _sentence_bounds(block.text, match.start())
            hits += 1
            if _overlap_score(block.text[start:end], work.rec) >= 0.25:
                ok += 1
    return (ok / float(max(1, hits))), "author/title overlap"


def _add_mention(work, block, match, sentence, start, end, kind, score):
    flags = cues.cue_map(sentence)
    mention = Mention(
        work_id=work.work_id, doc_id=block.doc_id, block_id=block.id,
        start=match.start(), end=match.end(), sentence=sentence.strip(),
        sentence_start=start, sentence_end=end, marker=match.group(0), kind=kind,
        flags={
            "limitation": flags["limitation"],
            "result": flags["result"],
            "approach": flags["approach"],
            "problem": flags["problem"],
            "compare": flags["compare"],
            "section": block.section_role or "",
            "overlap": round(score, 2),
            "language": flags["language"],
        },
    )
    for existing in work.mentions:
        if existing.block_id == block.id and existing.start == match.start():
            return
    work.mentions.append(mention)


def _harvest_surname_mentions(library, structure):
    """Last resort when no markers survive: a bare surname in a sentence."""
    for work in library.works:
        surname = work.surname
        if not surname or len(surname) < 3:
            continue
        pattern = re.compile(r"\b" + re.escape(surname) + r"\b")
        for block in structure.own_blocks():
            for match in pattern.finditer(block.text):
                start, end = _sentence_bounds(block.text, match.start())
                _add_mention(work, block, match, block.text[start:end], start, end,
                             "surname-only", 0.2)


def _attach_related_evidence(library, related_structures):
    """Use a supplied related paper's own abstract when it matches a record."""
    if not related_structures:
        return
    for structure in related_structures:
        rec_key = T.norm_key(structure.title or "")
        best, best_score = None, 0.0
        for work in library.works:
            score = T.title_similarity(rec_key, T.norm_key(work.title or ""))
            if score > best_score:
                best, best_score = work, score
        if best is None or best_score < 0.62:
            continue
        abstract = structure.first("abstract")
        body = abstract.text if abstract else structure.blocks_of("introduction")[0].text \
            if structure.blocks_of("introduction") else ""
        if not body:
            continue
        best.rec.extra["external_summary"] = re.sub(r"\s+", " ", body)[:1200]
        best.notes.append("matched a supplied related paper (title similarity %.2f)" % best_score)


def coverage(library):
    """Which works the deliverable must cover, and why each one counts."""
    years = [w.year for w in library.works if w.year]
    newest = max(years) if years else 0
    for work in library.works:
        work.classes = []
        if any((m.flags or {}).get("section") in ("abstract", "introduction")
               for m in work.mentions):
            work.classes.append("key")
        if newest and work.year and work.year >= newest - 2:
            work.classes.append("recent")
        if work.mention_count() >= 2:
            work.classes.append("recurring")
        if work.metadata_missing():
            work.classes.append("metadata-incomplete")
    for group in _group_representatives(library):
        pass
    return library


def _group_representatives(library):
    seen = {}
    for work in library.works:
        if not work.group_id:
            continue
        current = seen.get(work.group_id)
        if current is None or work.mention_count() > current.mention_count():
            seen[work.group_id] = work
    out = []
    for work in seen.values():
        if "representative" not in work.classes:
            work.classes.append("representative")
        out.append(work)
    return out

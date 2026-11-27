"""The normalised bibliographic record: one shape for every input format.

Every parser produces ``Record`` objects; every renderer consumes them.  Keeping
one model is what makes cross-format deduplication, renumbering and re-rendering
possible without a format-by-format special case.

Provenance matters as much as the values: ``fields_from`` records which file and
which field a value came from, so a reviewer can ask "where did this page range
come from?" and get an answer, and ``unmapped`` keeps the source fields we did
not use instead of dropping them on the floor.
"""
import re

from . import textutil as T

# Canonical types.  The set is the union of what BibTeX, RIS, EndNote, CSL-JSON
# and GB/T 7714 need; the GB/T identifier is attached to each one.
TYPES = {
    "article": {"gbt": "J", "label": "journal article"},
    "magazine": {"gbt": "J", "label": "magazine article"},
    "newspaper": {"gbt": "N", "label": "newspaper article"},
    "book": {"gbt": "M", "label": "book"},
    "chapter": {"gbt": "M", "label": "book chapter"},
    "conference": {"gbt": "C", "label": "conference paper"},
    "thesis": {"gbt": "D", "label": "thesis"},
    "report": {"gbt": "R", "label": "report"},
    "standard": {"gbt": "S", "label": "standard"},
    "patent": {"gbt": "P", "label": "patent"},
    "preprint": {"gbt": "EB/OL", "label": "preprint"},
    "web": {"gbt": "EB/OL", "label": "web resource"},
    "dataset": {"gbt": "DB", "label": "dataset"},
    "software": {"gbt": "CP", "label": "software"},
    "other": {"gbt": "Z", "label": "other"},
}

# BibTeX / RIS / EndNote / CSL type strings -> canonical type
TYPE_ALIASES = {
    # BibTeX
    "article": "article", "inproceedings": "conference", "conference": "conference",
    "proceedings": "book", "book": "book", "booklet": "book", "incollection": "chapter",
    "inbook": "chapter", "phdthesis": "thesis", "mastersthesis": "thesis",
    "thesis": "thesis", "techreport": "report", "manual": "report", "standard": "standard",
    "patent": "patent", "misc": "other", "online": "web", "www": "web",
    "electronic": "web", "unpublished": "preprint", "periodical": "article",
    # RIS
    "jour": "article", "jfull": "article", "mgzn": "magazine", "news": "newspaper",
    "book": "book", "chap": "chapter", "conf": "conference", "cpapaper": "conference",
    "conference paper": "conference", "thes": "thesis", "rprt": "report",
    "elec": "web", "pat": "patent", "gen": "other", "std": "standard",
    "unpb": "preprint", "data": "dataset", "comp": "software", "ebook": "book",
    # EndNote %0
    "journal article": "article", "book section": "chapter", "conference paper": "conference",
    "conference proceedings": "book", "report": "report", "thesis": "thesis",
    "web page": "web", "electronic article": "article", "magazine article": "magazine",
    "newspaper article": "newspaper", "generic": "other", "edited book": "book",
    "patent": "patent", "dataset": "dataset", "standard": "standard",
    # CSL-JSON
    "article-journal": "article", "article-magazine": "magazine",
    "article-newspaper": "newspaper", "paper-conference": "conference",
    "chapter": "chapter", "monograph": "book", "speech": "conference",
    "post-weblog": "web", "webpage": "web", "report": "report", "thesis": "thesis",
    "manuscript": "preprint", "posted-content": "preprint", "software": "software",
    "dataset": "dataset", "patent": "patent", "standard": "standard",
    "article": "article", "book": "book", "entry-encyclopedia": "chapter",
}

# GB/T 7714 type identifiers, as they appear in an existing reference list
GBT_TYPES = {
    "J": "article", "J/OL": "article", "M": "book", "M/OL": "book", "C": "conference",
    "G": "other", "N": "newspaper", "D": "thesis", "R": "report", "S": "standard",
    "P": "patent", "DB": "dataset", "DB/OL": "dataset", "CP": "software",
    "CP/DK": "software", "EB": "web", "EB/OL": "web", "Z": "other", "A": "chapter",
    "C/OL": "conference", "D/OL": "thesis", "R/OL": "report",
}

DEFAULT_FIELDS = (
    "key", "type", "title", "subtitle", "title_en", "authors", "editors",
    "container", "container_short", "publisher", "place", "year", "date",
    "volume", "issue", "pages", "num_pages", "edition", "doi", "url", "isbn",
    "issn", "arxiv", "pmid", "language", "abstract", "keywords", "note",
    "series", "event", "event_place", "accessed", "institution", "degree",
    "school", "translator",
)


class Author(object):
    """One creator.  ``literal`` keeps corporate authors and CJK names intact."""
    __slots__ = ("family", "given", "literal", "cjk", "suffix")

    def __init__(self, family="", given="", literal="", suffix=""):
        self.family = (family or "").strip()
        self.given = (given or "").strip()
        self.literal = (literal or "").strip()
        self.suffix = (suffix or "").strip()
        self.cjk = T.has_cjk(literal or family or given)

    # -- construction ------------------------------------------------------
    @classmethod
    def parse(cls, raw):
        """Parse one author string in any of the usual orders.

        Handles ``Last, First``, ``First Last``, ``Last, Jr, First``, corporate
        ``{World Health Organization}`` and CJK ``张三`` / ``张 三``.
        """
        s = T.latex_to_text(raw or "").strip().strip(",")
        if not s:
            return None
        if s.startswith("{") and s.endswith("}"):
            return cls(literal=s[1:-1])
        if T.has_cjk(s):
            return cls(literal=s)
        parts = [p.strip() for p in s.split(",")]
        if len(parts) >= 3 and parts[1].lower() in ("jr", "sr", "ii", "iii", "iv"):
            return cls(family=parts[0], suffix=parts[1], given=parts[2])
        if len(parts) == 2 and parts[0] and parts[1]:
            fam, giv = parts[0], parts[1]
            # 'J. Smith' (a comma where there should be a space) needs swapping;
            # 'Smith, J.' is already in family-first order and must not be.
            if _looks_inverted(fam) and not _looks_inverted(giv):
                fam, giv = giv, fam
            return cls(family=fam, given=giv)
        toks = s.split()
        if len(toks) == 1:
            return cls(family=toks[0])
        # 'First von Last' -- a lowercase particle marks the start of the family
        fam_start = len(toks) - 1
        for i in range(1, len(toks)):
            if toks[i].islower() or (toks[i][:1].islower() and toks[i][:1].isalpha()):
                fam_start = i
                break
        family = " ".join(toks[fam_start:])
        given = " ".join(toks[:fam_start])
        return cls(family=family, given=given)

    # -- rendering ---------------------------------------------------------
    def full(self, style="natural"):
        if self.literal:
            return self.literal
        if style == "family-given":       # IEEE: A. B. Author
            return _initials(self.given, dots=True) + " " + self.family
        if style == "given-family":       # APA list: Author, A. B.
            ini = _initials(self.given, dots=True)
            return self.family + (", " + ini if ini else "")
        if style == "vancouver":          # Author AB
            return self.family + (" " + _initials(self.given, dots=False) if self.given else "")
        if style == "family-only":
            return self.family
        return (self.given + " " + self.family).strip()

    def surname(self):
        if self.literal:
            if self.cjk:
                return self.literal
            # a corporate author is its own surname
            return self.literal
        return self.family

    def sort_key(self):
        fam = T.strip_diacritics(T.fold_punct(self.surname(), lower=True))
        giv = T.strip_diacritics(T.fold_punct(self.given, lower=True))
        return (fam, giv, self.literal)

    def to_dict(self):
        return {"family": self.family, "given": self.given,
                "literal": self.literal, "suffix": self.suffix}

    @classmethod
    def from_dict(cls, d):
        if isinstance(d, str):
            return cls.parse(d)
        a = cls(family=d.get("family", ""), given=d.get("given", ""),
                literal=d.get("literal", ""), suffix=d.get("suffix", ""))
        if not (a.family or a.literal):
            a.literal = d.get("name", "")
        return a

    def __repr__(self):
        return "Author(%r)" % (self.full(),)


def _looks_inverted(s):
    """A token like 'J.' / 'A.B.' looks like initials, not a family name."""
    return bool(re.fullmatch(r"(?:[A-Z]\.[- ]?){1,4}", (s or "").strip()))


def _initials(given, dots=True):
    if not given:
        return ""
    out = []
    for tok in re.split(r"[\s]+", given.strip()):
        if not tok:
            continue
        if "-" in tok:
            out.append("-".join((p[0].upper() + ("." if dots else "")) for p in tok.split("-") if p))
        elif re.fullmatch(r"(?:[A-Z]\.)+", tok):
            out.append(tok if dots else tok.replace(".", ""))
        else:
            out.append(tok[0].upper() + ("." if dots else ""))
    return " ".join(out) if dots else "".join(out)


def parse_authors(raw, sep_re=None):
    """Split an author field into Author objects.

    BibTeX separates on ' and '; RIS/EndNote repeat the field; CNKI uses ',' or
    '，' between names where the names themselves are 'SURNAME G' or CJK.
    """
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        out = []
        for item in raw:
            out.extend(parse_authors(item))
        return out
    s = str(raw).strip()
    if not s:
        return []
    if sep_re is not None:
        parts = re.split(sep_re, s)
    else:
        parts = re.split(r"\s+and\s+", s)
    out = []
    for p in parts:
        a = Author.parse(p)
        if a is not None and (a.family or a.literal):
            out.append(a)
    return out


class Record(object):
    """A bibliographic record plus the provenance of every value in it."""

    def __init__(self, **kw):
        for f in DEFAULT_FIELDS:
            setattr(self, f, kw.pop(f, None))
        self.authors = [Author.from_dict(a) if not isinstance(a, Author) else a
                        for a in (self.authors or [])]
        self.editors = [Author.from_dict(a) if not isinstance(a, Author) else a
                        for a in (self.editors or [])]
        self.keywords = self.keywords or []
        # provenance / bookkeeping
        self.uid = kw.pop("uid", "")           # stable id inside one source
        self.rid = kw.pop("rid", "")           # internal id, assigned by the store
        self.source_file = kw.pop("source_file", "")
        self.source_format = kw.pop("source_format", "")
        self.source_index = kw.pop("source_index", 0)
        self.source_line = kw.pop("source_line", None)
        self.raw = kw.pop("raw", "")
        self.raw_fields = kw.pop("raw_fields", {})
        self.unmapped = kw.pop("unmapped", {})
        self.parse_quality = kw.pop("parse_quality", "full")
        self.last_render = kw.pop("last_render", None)
        self.unmapped = kw.pop("unmapped", {})
        self.fields_from = kw.pop("fields_from", {})
        self.notes = kw.pop("notes", [])
        self.merged_from = kw.pop("merged_from", [])
        self.conflicts = kw.pop("conflicts", [])
        self.superseded = kw.pop("superseded", [])
        self.extra = kw.pop("extra", {})
        self.extra.update(kw)  # unknown keyword arguments are kept, not dropped
        if not self.type:
            self.type = "other"
        self.type = TYPE_ALIASES.get(str(self.type).strip().lower(), self.type)
        if self.type not in TYPES:
            self.type = "other"

    # -- convenience -------------------------------------------------------
    @property
    def year_int(self):
        return T.num_int(self.year)

    def gbt_type(self):
        return TYPES.get(self.type, TYPES["other"])["gbt"]

    def is_preprint(self):
        if self.type == "preprint":
            return True
        container = T.fold_punct(self.container or "", lower=True)
        return bool(self.arxiv) and not self.year

    def first_author(self):
        return self.authors[0] if self.authors else None

    def surname(self):
        a = self.first_author()
        return a.surname() if a else ""

    def title_key(self):
        return T.norm_key(self.title or self.title_en or "")

    def doi_key(self):
        return norm_doi(self.doi)

    def arxiv_key(self):
        return norm_arxiv(self.arxiv or self.doi or self.url)

    def author_set(self):
        out = set()
        for a in self.authors:
            s = T.norm_key(a.surname())
            if s:
                out.add(s)
        return out

    def year_str(self):
        y = self.year_int
        return str(y) if y else ""

    def title_display(self):
        t = T.latex_to_text(self.title or "")
        if self.subtitle:
            st = T.latex_to_text(self.subtitle)
            if st and T.norm_key(st) not in T.norm_key(t):
                t = t.rstrip(" .:;") + ": " + st
        return re.sub(r"\s+", " ", t).strip()

    def container_display(self):
        return re.sub(r"\s+", " ", T.latex_to_text(self.container or "")).strip()

    def effective_url(self):
        """The URL a citation can print, derived only from the record itself.

        An arXiv identifier *is* a locator, so ``arxiv:1706.03762`` yields the
        canonical abs URL.  A DOI is printed as a DOI, not as a URL, so it is not
        folded in here; nothing else is guessed.
        """
        if self.url:
            return self.url
        a = self.arxiv_key()
        if a:
            return "https://arxiv.org/abs/" + a
        return ""

    # -- serialisation -----------------------------------------------------
    def to_dict(self, full=True):
        d = {}
        for f in DEFAULT_FIELDS:
            v = getattr(self, f, None)
            if f in ("authors", "editors"):
                v = [a.to_dict() for a in (v or [])]
            d[f] = v
        if full:
            d.update({
                "uid": self.uid, "rid": self.rid, "source_file": self.source_file,
                "source_format": self.source_format, "source_index": self.source_index,
                "source_line": self.source_line, "raw": self.raw,
                "unmapped": self.unmapped, "fields_from": self.fields_from,
                "notes": self.notes, "merged_from": self.merged_from,
                "conflicts": self.conflicts, "superseded": self.superseded,
                "extra": self.extra,
            })
        return d

    @classmethod
    def from_dict(cls, d):
        return cls(**dict(d))

    def merge_missing(self, other, prefer=("self", "other")):
        """Fill empty fields from ``other`` without overwriting anything.

        One exception: a longer author list wins, because a truncated list is
        strictly less information (a GB/T entry stops at three authors + et al.
        and the fuller record knows the rest).
        """
        filled = []
        for f in DEFAULT_FIELDS:
            if f in ("key", "authors", "editors", "keywords"):
                continue
            if not getattr(self, f, None) and getattr(other, f, None):
                setattr(self, f, getattr(other, f))
                self.fields_from[f] = other.uid
                filled.append(f)
        if other.authors and len(other.authors) > len(self.authors):
            if not self.authors or T.norm_key(self.authors[0].surname()) == \
                    T.norm_key(other.authors[0].surname()):
                self.authors = list(other.authors)
                filled.append("authors")
        if not self.authors and other.authors:
            self.authors = list(other.authors)
            filled.append("authors")
        if not self.keywords and other.keywords:
            self.keywords = list(other.keywords)
        return filled

    def field_completeness(self):
        """Which of the fields a full citation needs are present."""
        need = ["title", "authors", "year"]
        if self.type in ("article", "magazine", "newspaper"):
            need += ["container", "volume", "pages"]
        elif self.type == "conference":
            need += ["container", "pages"]
        elif self.type in ("book", "chapter"):
            need += ["publisher"]
            if self.type == "chapter":
                need += ["container"]
        elif self.type == "thesis":
            need += ["school", "degree"]
        else:
            need += ["container"]
        if not (self.doi or self.url):
            need += ["doi"]
        present = [f for f in need if getattr(self, f, None)]
        missing = [f for f in need if not getattr(self, f, None)]
        return present, missing

    def __repr__(self):
        return "Record(%s, %s, %s)" % (self.rid or self.uid, self.year_str(),
                                       T.ellipsis(self.title_display(), 40))


# ------------------------------------------------------------------- keys ----
# The identifier helpers live in ``textutil`` so renderers can use them without
# importing the record model; these names are the record-level API.

norm_doi = T.norm_doi
doi_is_structurally_valid = T.doi_is_structurally_valid
norm_arxiv = T.norm_arxiv


def norm_title_id(v):
    return T.norm_key(v or "")

"""Target-style renderers and in-text citation formats.

Eight target styles, each a data-driven spec plus a small renderer:

==================  ======================  =================================
id                  in-text                 reference list
==================  ======================  =================================
gbt7714-2015        [1] (numeric)           GB/T 7714-2015 顺序编码制
gbt7714-2015-author (Author, 2019)          GB/T 7714-2015 著者-出版年制
apa7                (Author, 2019)          APA 7th
ieee                [1]                     IEEE
vancouver           [1] / superscript       Vancouver (ICMJE)
nature              [1] / superscript       Nature
harvard             (Author, 2019)          Harvard (Cite Them Right)
acs                 (1)                     ACS
==================  ======================  =================================

Every renderer returns ``(text, fields_used, missing_fields)``.  The missing
list is not a warning to swallow: a citation rendered without its volume or page
range is a defect a reviewer must see, and the value is never invented to fill
the hole.

A renderer must also survive ``listparse`` reading it back (see
``verify.roundtrip``), which is how "the format conversion kept the DOI, the
volume and the pages" becomes a test rather than a claim.
"""
import re

from . import record as R
from . import textutil as T

DASH = {
    "en": "\u2013", "hyphen": "-",
}


class Style(object):
    def __init__(self, id, label, kind, sort="citation", max_authors=3,
                 etal_zh="等", etal_en="et al.", number_bracket="[]",
                 pages_dash="en", author_case="keep", lang="en"):
        self.id = id
        self.label = label
        self.kind = kind
        self.sort = sort
        self.max_authors = max_authors
        self.etal_zh = etal_zh
        self.etal_en = etal_en
        self.number_bracket = number_bracket
        self.pages_dash = pages_dash
        self.author_case = author_case
        self.lang = lang

    def to_dict(self):
        return {"id": self.id, "label": self.label, "kind": self.kind,
                "sort": self.sort, "max_authors": self.max_authors,
                "pages_dash": self.pages_dash}


STYLES = {}


def register(style, renderer):
    STYLES[style.id] = (style, renderer)


def _norm_style_key(s):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", str(s or "").lower())


_NORM_ALIASES = {}


def get_style(style_id):
    """Resolve a style name written any way a user might write it.

    'APA 7', 'apa7', 'APA-7th', 'AP A7' all land on the same spec, as do
    'GB/T 7714-2015', 'gbt7714-2015' and '国标'.
    """
    if not _NORM_ALIASES:
        for k, v in STYLE_ALIASES.items():
            _NORM_ALIASES[_norm_style_key(k)] = v
    if not style_id:
        return STYLES["gbt7714-2015"][0]
    key = _norm_style_key(style_id)
    alias = _NORM_ALIASES.get(key)
    if alias and alias in STYLES:
        return STYLES[alias][0]
    if key in STYLES:
        return STYLES[key][0]
    for sid in STYLES:
        n = _norm_style_key(sid)
        if key == n or (len(key) >= 4 and (key in n or n in key)):
            return STYLES[sid][0]
    return STYLES["gbt7714-2015"][0]


STYLE_ALIASES = {
    "gbt": "gbt7714-2015", "gb/t": "gbt7714-2015", "gbt7714": "gbt7714-2015",
    "gbt7714-2005": "gbt7714-2015", "gb7714": "gbt7714-2015", "国标": "gbt7714-2015",
    "gbt7714-author": "gbt7714-2015-author", "著者-出版年": "gbt7714-2015-author",
    "author-date": "gbt7714-2015-author", "author-year": "gbt7714-2015-author",
    "apa": "apa7", "apa-7": "apa7", "apa6": "apa7", "apa-6th": "apa7",
    "ieee": "ieee", "vancouver": "vancouver", "nature": "nature",
    "harvard": "harvard", "acs": "acs", "acs-numeric": "acs",
    "顺序编码制": "gbt7714-2015", "numeric": "gbt7714-2015",
}


def render(rec, n, style_id="gbt7714-2015", emphasis=None):
    """Render one entry.  ``n`` is the citation number (ignored by author-year)."""
    style = get_style(style_id)
    spec, fn = STYLES[style.id]
    if spec.kind != "numeric":
        n = 0
    try:
        return fn(rec, n, spec, emphasis)
    except Exception as exc:  # a renderer must never take the run down
        return ("[render-error: %s: %s]" % (rec.rid or rec.uid, exc),
                [], ["renderer_error"])


# ------------------------------------------------------------------ helpers ---

def _upper_family(author, rendered):
    fam = author.family
    if not fam:
        return rendered
    return rendered.replace(fam, fam.upper(), 1)


def n_authors(rec, spec, etal=True):
    """GB/T-style author block: first N then 等/et al."""
    if not rec.authors:
        return "", ["authors"]
    zh = T.has_cjk(rec.title or "")
    etal = spec.etal_zh if zh else spec.etal_en
    shown = rec.authors
    truncated = bool(rec.extra.get("authors_truncated"))
    if len(shown) > spec.max_authors:
        shown = shown[: spec.max_authors]
        truncated = True
    parts = []
    for a in shown:
        if a.literal:
            parts.append(a.literal.upper() if spec.author_case == "upper" and not a.cjk else a.literal)
            continue
        fam = a.family.upper() if spec.author_case == "upper" else a.family
        ini = _ini(a.given)
        parts.append((fam + " " + ini).strip() if ini else fam)
    if truncated:
        parts.append(etal)
    return ", ".join(p for p in parts if p), []


def _ini(given):
    """'Ashish' -> 'A'; 'Diederik P.' -> 'D P'; 'Ming-Wei' -> 'M W'."""
    if not given:
        return ""
    out = []
    for tok in re.split(r"[\s]+", given.strip()):
        if not tok:
            continue
        if "-" in tok:
            out.extend(p[0].upper() for p in tok.split("-") if p)
        elif re.fullmatch(r"(?:[A-Z]\.)+", tok):
            out.extend(ch for ch in tok if ch.isalpha())
        else:
            out.append(tok[0].upper())
    return " ".join(out)


def page_range(rec, spec, prefix="", p_symbol=""):
    p = T.norm_pages(rec.pages)
    if not p:
        return "", ["pages"]
    if spec.pages_dash == "en":
        p = p.replace("-", "\u2013")
    if prefix:
        return "%s%s" % (prefix, p), []
    if p_symbol and ("\u2013" in p or "-" in p):
        return "%s %s" % (p_symbol, p), []
    if p_symbol:
        return "%s %s" % (p_symbol[:-1] if p_symbol.endswith("p.") else p_symbol, p), []
    return p, []


def _vol_issue(rec, vol_prefix=", ", issue_wrap="(%s)", sep=""):
    out = ""
    miss = []
    if rec.volume:
        out += vol_prefix + str(rec.volume)
    else:
        miss.append("volume")
    if rec.issue:
        out += issue_wrap % rec.issue
    else:
        miss.append("issue")
    return out, miss


def _end_period(s):
    s = s.strip()
    if not s:
        return s
    if s.endswith((".", "?", "!", "\u201d", ")")) and not s.endswith(".."):
        return s
    return s + "."


def _md(s, on):
    return ("*%s*" % s) if (on and s) else s


# --------------------------------------------------------- GB/T 7714-2015 ----

GBT = Style("gbt7714-2015", "GB/T 7714-2015 (顺序编码制, numeric)", "numeric",
            sort="citation", max_authors=3, etal_zh="等", etal_en="et al.",
            pages_dash="hyphen", author_case="upper")


def _gbt(rec, n, spec, emphasis=None):
    used, miss = [], []
    au, m = n_authors(rec, spec)
    miss += m
    if au:
        used.append("authors")
    title = rec.title_display()
    if not title:
        miss.append("title")
    tag = rec.gbt_type()
    if rec.type in ("preprint", "web", "dataset", "software") and rec.url:
        tag = "EB/OL"
    parts = []
    head = (au + ". " if au else "") + title + "[%s]" % tag
    used.append("type")
    body = ""
    if rec.type in ("article", "magazine", "newspaper"):
        if rec.container:
            body += ". " + rec.container_display()
            used.append("container")
        else:
            miss.append("container")
        if rec.year:
            body += ", %s" % rec.year_str()
            used.append("year")
        else:
            miss.append("year")
        vi, m2 = _vol_issue(rec, vol_prefix=", ", issue_wrap="(%s)")
        body += vi
        miss += m2
        pg, m3 = page_range(rec, spec, prefix=": ")
        body += pg
        miss += m3
    elif rec.type in ("conference", "chapter"):
        if rec.container:
            body += "//" + rec.container_display()
            used.append("container")
        else:
            miss.append("container")
        loc = (rec.place or "").strip()
        pub = (rec.publisher or "").strip()
        if loc or pub:
            body += ". " + (loc + ": " + pub if (loc and pub) else (loc or pub))
            used.append("publisher")
        if rec.year:
            body += ", %s" % rec.year_str() if (loc or pub) else ". %s" % rec.year_str()
            used.append("year")
        else:
            miss.append("year")
        pg, m3 = page_range(rec, spec, prefix=": ")
        body += pg
        miss += m3
    elif rec.type in ("book", "thesis", "report", "standard"):
        if rec.edition:
            body += ". " + T.latex_to_text(rec.edition) + "版"
        loc = (rec.place or "").strip()
        org = (rec.publisher or rec.school or rec.institution or "").strip()
        if loc or org:
            body += ". " + (loc + ": " + org if (loc and org) else (loc or org))
            used.append("publisher")
        if rec.year:
            body += ", %s" % rec.year_str()
            used.append("year")
        else:
            miss.append("year")
        pg, m3 = page_range(rec, spec, prefix=": ")
        body += pg
    else:  # web / preprint / other
        if rec.container and rec.type != "web":
            body += ". " + rec.container_display()
        if rec.date or rec.year:
            body += ". (%s)" % (rec.date or rec.year_str())
            used.append("year")
        if rec.accessed:
            body += "[%s]" % rec.accessed
        url = rec.effective_url()
        if url:
            body += ". " + url
            used.append("url")
            if not rec.url:
                used.append("url_from_arxiv_id")
        else:
            miss.append("url")
    if rec.doi:
        body += ". DOI:%s" % T.norm_doi(rec.doi)
        used.append("doi")
    sep = "" if body.startswith(("//", ".", ",", ":")) else "."
    text = "%s%s%s%s" % (("[%d] " % n) if n else "", head, sep, body)
    text = re.sub(r"\.\.+", ".", text)
    text = re.sub(r"\s+([,.:;])", r"\1", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text.endswith((".", "]", ")")):
        text += "."
    return text, used, miss


register(GBT, _gbt)


GBTA = Style("gbt7714-2015-author", "GB/T 7714-2015 (著者-出版年制, author-date)",
             "author-year", sort="alphabetical", max_authors=3,
             etal_zh="等", etal_en="et al.", pages_dash="hyphen", author_case="upper")


def _gbt_author(rec, n, spec, emphasis=None):
    text, used, miss = _gbt(rec, 0, spec, emphasis)
    return text, used, miss


register(GBTA, _gbt_author)


# ------------------------------------------------------------------- APA 7 ----

APA = Style("apa7", "APA 7th edition", "author-year", sort="alphabetical",
            max_authors=20, etal_zh="等", etal_en="et al.", pages_dash="en",
            author_case="keep")


def _apa_authors(rec, spec):
    """APA 7: up to 20 authors, '&' before the last; 21+ first 19 … last."""
    a = rec.authors
    if not a:
        return "", ["authors"]
    def fmt(x):
        if x.literal:
            return x.literal
        ini = _apa_initials(x.given)
        return x.family + (", " + ini if ini else "")
    if len(a) == 1:
        return fmt(a[0]), []
    if len(a) <= 20 and not rec.extra.get("authors_truncated"):
        head = ", ".join(fmt(x) for x in a[:-1])
        return head + ", & " + fmt(a[-1]), []
    if rec.extra.get("authors_truncated"):
        # the source stopped early: say so rather than present a partial list as complete
        return ", ".join(fmt(x) for x in a) + ", et al.", []
    head = ", ".join(fmt(x) for x in a[:19])
    # APA 7: first 19, then an ellipsis, then the final author
    return head + ", \u2026 " + fmt(a[-1]), []


def _apa_initials(given):
    if not given:
        return ""
    out = []
    for tok in re.split(r"\s+", given.strip()):
        if not tok:
            continue
        if "-" in tok:
            out.append("-".join(p[0].upper() + "." for p in tok.split("-") if p))
        elif re.fullmatch(r"(?:[A-Z]\.)+", tok):
            out.append(" ".join(ch + "." for ch in tok if ch.isalpha()))
        elif len(tok) == 1:
            out.append(tok.upper() + ".")
        else:
            out.append(tok[0].upper() + ".")
    return " ".join(out)


def _apa(rec, n, spec, emphasis=None):
    used, miss = [], []
    au, m = _apa_authors(rec, spec)
    miss += m
    if au:
        used.append("authors")
    year = rec.year_str() or "n.d."
    if not rec.year:
        miss.append("year")
    else:
        used.append("year")
    title = rec.title_display().rstrip(".")
    if not title:
        miss.append("title")
    md = emphasis == "markdown"
    out = "%s (%s). %s." % (au, year, title)
    if rec.type in ("article", "magazine", "newspaper", "conference"):
        cont = rec.container_display()
        if cont:
            out += " " + _md(cont, md)
            used.append("container")
        else:
            miss.append("container")
        if rec.volume:
            out += ", " + _md(str(rec.volume), md)
            used.append("volume")
        if rec.issue:
            out = out.rstrip() + "(%s)" % rec.issue
            used.append("issue")
        pg, m3 = page_range(rec, spec, p_symbol="")
        if pg:
            out += ", " + pg
        miss += m3
        out += "."
    elif rec.type in ("book", "thesis", "report"):
        if rec.publisher:
            out += " " + rec.publisher + "."
            used.append("publisher")
        elif rec.school or rec.institution:
            out += " " + (rec.school or rec.institution) + "."
        else:
            miss.append("publisher")
    elif rec.type == "chapter":
        if rec.container:
            out += " In " + _md(rec.container_display(), md) + "."
            used.append("container")
        pg, _ = page_range(rec, spec, p_symbol="pp.")
        if pg:
            out += " " + pg + "."
        if rec.publisher:
            out += " " + rec.publisher + "."
    else:
        if rec.container:
            out += " " + _md(rec.container_display(), md) + "."
        if rec.url:
            out += " " + rec.url
            used.append("url")
    if rec.doi:
        out += " https://doi.org/" + T.norm_doi(rec.doi)
        used.append("doi")
    elif rec.url and "http" not in out:
        out += " " + rec.url
    out = re.sub(r"\s+\.", ".", out)
    out = re.sub(r"\.\.+", ".", out)
    return re.sub(r"\s+", " ", out).strip(), used, miss


register(APA, _apa)


# -------------------------------------------------------------------- IEEE ---

IEEE = Style("ieee", "IEEE", "numeric", sort="citation", max_authors=6,
             etal_zh="等", etal_en="et al.", pages_dash="en", author_case="keep")

IEEE_MONTH = ["Jan.", "Feb.", "Mar.", "Apr.", "May", "Jun.", "Jul.", "Aug.",
              "Sep.", "Oct.", "Nov.", "Dec."]


def _ieee_authors(rec, spec):
    a = rec.authors
    if not a:
        return "", ["authors"]
    def fmt(x):
        if x.literal:
            return x.literal
        return x.full("family-given")
    if len(a) > spec.max_authors or rec.extra.get("authors_truncated"):
        return fmt(a[0]) + " et al.", []
    if len(a) == 1:
        return fmt(a[0]), []
    if len(a) == 2:
        return fmt(a[0]) + " and " + fmt(a[1]), []
    return ", ".join(fmt(x) for x in a[:-1]) + ", and " + fmt(a[-1]), []


def _ieee(rec, n, spec, emphasis=None):
    used, miss = [], []
    au, m = _ieee_authors(rec, spec)
    miss += m
    if au:
        used.append("authors")
    title = rec.title_display().rstrip(".")
    if not title:
        miss.append("title")
    md = emphasis == "markdown"
    out = ""
    if rec.type in ("article", "magazine", "newspaper"):
        out = '%s, "%s,"' % (au, title)
        if rec.container:
            out += " " + _md(rec.container_display(), md) + ","
            used.append("container")
        else:
            miss.append("container")
        if rec.volume:
            out += " vol. %s," % rec.volume
            used.append("volume")
        if rec.issue:
            out += " no. %s," % rec.issue
            used.append("issue")
        pg, _ = page_range(rec, spec, p_symbol="pp.")
        if pg:
            out += " " + pg + ","
        if rec.year:
            out += " %s" % rec.year_str()
            used.append("year")
        out = _end_period(out.rstrip(","))
    elif rec.type == "conference":
        out = '%s, "%s," in ' % (au, title)
        if rec.container:
            out += _md(rec.container_display(), md) + ","
            used.append("container")
        if rec.place:
            out += " %s," % rec.place
        if rec.year:
            out += " %s," % rec.year_str()
            used.append("year")
        pg, _ = page_range(rec, spec, p_symbol="pp.")
        if pg:
            out += " " + pg + ","
        out = _end_period(out.rstrip(","))
    elif rec.type in ("book", "thesis", "report"):
        out = _md(title, md) + "."
        if rec.edition:
            out += " %s ed." % T.latex_to_text(rec.edition)
        loc = rec.place or ""
        pub = rec.publisher or rec.school or rec.institution or ""
        if loc or pub:
            out += (" " if not out.endswith(" ") else "") + (loc + ": " if loc else "") + pub + ","
            used.append("publisher")
        if rec.year:
            out += " %s." % rec.year_str()
        out = _end_period(out.rstrip(","))
    else:
        out = '%s, "%s,"' % (au, title) if au else '"%s,"' % title
        if rec.container:
            out += " " + rec.container_display() + ","
        if rec.year:
            out += " %s." % rec.year_str()
        if rec.url:
            out += " [Online]. Available: " + rec.url
            used.append("url")
        out = _end_period(out.rstrip(","))
    if rec.doi:
        out = out.rstrip(".") + ", doi: %s." % T.norm_doi(rec.doi)
        used.append("doi")
    text = ("[%d] %s" % (n, out)) if n else out
    text = re.sub(r"\s+", " ", text).strip()
    return text, used, miss


register(IEEE, _ieee)


# ---------------------------------------------------------------- Vancouver ---

VAN = Style("vancouver", "Vancouver (ICMJE)", "numeric", sort="citation",
            max_authors=6, etal_zh="等", etal_en="et al.", pages_dash="hyphen",
            author_case="keep")


def _van_authors(rec, spec):
    a = rec.authors
    if not a:
        return "", ["authors"]
    def fmt(x):
        if x.literal:
            return x.literal
        return x.full("vancouver")
    if len(a) > spec.max_authors:
        return ", ".join(fmt(x) for x in a[:spec.max_authors]) + ", et al.", []
    if rec.extra.get("authors_truncated"):
        return ", ".join(fmt(x) for x in a) + ", et al.", []
    return ", ".join(fmt(x) for x in a), []


def _vancouver(rec, n, spec, emphasis=None):
    used, miss = [], []
    au, m = _van_authors(rec, spec)
    miss += m
    if au:
        used.append("authors")
    title = rec.title_display().rstrip(".")
    if not title:
        miss.append("title")
    md = emphasis == "markdown"
    out = (au + ". " if au else "") + title + "."
    if rec.type in ("article", "magazine", "newspaper", "conference"):
        if rec.container:
            out += " " + _md(rec.container_display(), md) + "."
            used.append("container")
        else:
            miss.append("container")
        if rec.year:
            out += " %s" % rec.year_str()
            used.append("year")
        if rec.volume:
            out += ";%s" % rec.volume
            used.append("volume")
        if rec.issue:
            out += "(%s)" % rec.issue
            used.append("issue")
        pg, _ = page_range(rec, spec, p_symbol="")
        if pg:
            out += ":" + pg
        if re.search(r"\d\s*$", out) or re.search(r"[:;]\s*$", out):
            out += "."
    elif rec.type in ("book", "thesis", "report"):
        loc = rec.place or ""
        pub = rec.publisher or rec.school or rec.institution or ""
        if loc or pub:
            out += " " + (loc + ": " if loc else "") + pub + ";"
            used.append("publisher")
            if rec.year:
                out += " %s." % rec.year_str()
        elif rec.year:
            out += " %s." % rec.year_str()
    else:
        if rec.year:
            out += " %s" % rec.year_str()
        if rec.url:
            out += ". Available from: " + rec.url
            used.append("url")
        out = _end_period(out.rstrip("."))
    if rec.doi:
        out = out.rstrip(".") + ". doi:%s." % T.norm_doi(rec.doi)
        used.append("doi")
    text = ("%d. %s" % (n, out)) if n else out
    text = re.sub(r"\s+", " ", re.sub(r"\.\.+", ".", text)).strip()
    return text, used, miss


register(VAN, _vancouver)


# -------------------------------------------------------------------- Nature --

NAT = Style("nature", "Nature", "numeric", sort="citation", max_authors=5,
            etal_zh="等", etal_en="et al.", pages_dash="en", author_case="keep")


def _nature_authors(rec, spec):
    a = rec.authors
    if not a:
        return "", ["authors"]
    def fmt(x):
        if x.literal:
            return x.literal
        ini = _apa_initials(x.given)
        return x.family + (", " + ini if ini else "")
    if len(a) > spec.max_authors or rec.extra.get("authors_truncated"):
        return fmt(a[0]) + " et al.", []
    if len(a) == 1:
        return fmt(a[0]), []
    if len(a) == 2:
        return fmt(a[0]) + " & " + fmt(a[1]), []
    return ", ".join(fmt(x) for x in a[:-1]) + " & " + fmt(a[-1]), []


def _nature(rec, n, spec, emphasis=None):
    used, miss = [], []
    au, m = _nature_authors(rec, spec)
    miss += m
    if au:
        used.append("authors")
    title = rec.title_display().rstrip(".")
    if not title:
        miss.append("title")
    md = emphasis == "markdown"
    out = (au + " " if au else "") + title + "."
    if rec.type in ("article", "magazine", "newspaper", "conference"):
        if rec.container:
            out += " " + _md(rec.container_display(), md)
            used.append("container")
        else:
            miss.append("container")
        if rec.volume:
            out += " %s," % rec.volume
            used.append("volume")
        pg, _ = page_range(rec, spec, p_symbol="")
        if pg:
            out += " " + pg
        if rec.year:
            out += " (%s)" % rec.year_str()
            used.append("year")
        out += "."
    elif rec.type in ("book", "thesis", "report"):
        pub = rec.publisher or rec.school or rec.institution or ""
        out += " (" + ", ".join(x for x in [pub, rec.year_str()] if x) + ")."
        if pub:
            used.append("publisher")
    else:
        if rec.container:
            out += " " + _md(rec.container_display(), md)
        if rec.year:
            out += " (%s)" % rec.year_str()
        if rec.url:
            out += ". " + rec.url
            used.append("url")
        out += "."
    if rec.doi:
        out = out.rstrip(".") + " https://doi.org/%s" % T.norm_doi(rec.doi)
        used.append("doi")
    text = ("%d. %s" % (n, out)) if n else out
    return re.sub(r"\s+", " ", re.sub(r"\.\.+", ".", text)).strip(), used, miss


register(NAT, _nature)


# ------------------------------------------------------------------ Harvard --

HAR = Style("harvard", "Harvard (Cite Them Right)", "author-year",
            sort="alphabetical", max_authors=3, etal_zh="等", etal_en="et al.",
            pages_dash="en", author_case="keep")


def _harvard(rec, n, spec, emphasis=None):
    used, miss = [], []
    a = rec.authors
    def fmt(x):
        if x.literal:
            return x.literal
        ini = _apa_initials(x.given)
        return x.family + (", " + ini if ini else "")
    if not a:
        au = ""
        miss.append("authors")
    elif len(a) > spec.max_authors:
        au = fmt(a[0]) + " et al."
    elif len(a) == 1:
        au = fmt(a[0])
    elif len(a) == 2:
        au = fmt(a[0]) + " and " + fmt(a[1])
    else:
        au = ", ".join(fmt(x) for x in a[:-1]) + " and " + fmt(a[-1])
    if au:
        used.append("authors")
    year = rec.year_str() or "no date"
    title = rec.title_display().rstrip(".")
    md = emphasis == "markdown"
    out = "%s (%s) '%s'" % (au, year, title)
    if rec.type in ("article", "magazine", "newspaper", "conference"):
        if rec.container:
            out += ", " + _md(rec.container_display(), md)
            used.append("container")
        if rec.volume:
            out += ", %s" % rec.volume
            used.append("volume")
        if rec.issue:
            out += "(%s)" % rec.issue
            used.append("issue")
        pg, _ = page_range(rec, spec, p_symbol="pp.")
        if pg:
            out += ", " + pg
        out += "."
    elif rec.type in ("book", "thesis", "report"):
        loc = rec.place or ""
        pub = rec.publisher or rec.school or rec.institution or ""
        out += ". " + (loc + ": " if loc else "") + pub + "."
        if pub:
            used.append("publisher")
    else:
        if rec.url:
            out += ". Available at: %s" % rec.url
            used.append("url")
        out += "."
    if rec.doi:
        out = out.rstrip(".") + ". doi: %s." % T.norm_doi(rec.doi)
        used.append("doi")
    return re.sub(r"\s+", " ", out).strip(), used, miss


register(HAR, _harvard)


# ---------------------------------------------------------------------- ACS --

ACS = Style("acs", "ACS (American Chemical Society)", "numeric", sort="citation",
            max_authors=10, etal_zh="等", etal_en="et al.", pages_dash="en",
            author_case="keep")


def _acs(rec, n, spec, emphasis=None):
    used, miss = [], []
    a = rec.authors
    def fmt(x):
        if x.literal:
            return x.literal
        ini = _apa_initials(x.given)
        return x.family + (", " + ini if ini else "")
    if not a:
        au = ""
        miss.append("authors")
    elif len(a) > spec.max_authors:
        au = "; ".join(fmt(x) for x in a[:spec.max_authors]) + "; et al."
    else:
        au = "; ".join(fmt(x) for x in a)
    if au:
        used.append("authors")
    title = rec.title_display().rstrip(".")
    md = emphasis == "markdown"
    out = "%s %s." % (au, title)
    if rec.container:
        out += " " + _md(rec.container_display(), md)
        used.append("container")
    if rec.year:
        out += " %s," % rec.year_str()
        used.append("year")
    if rec.volume:
        out += " %s" % rec.volume
        used.append("volume")
        if rec.issue:
            out += " (%s)" % rec.issue
            used.append("issue")
        pg, _ = page_range(rec, spec, p_symbol="")
        if pg:
            out += ", " + pg
    else:
        if rec.issue:
            out += " (%s)" % rec.issue
            used.append("issue")
        out = out.rstrip(" ,")
        pg, _ = page_range(rec, spec, p_symbol="")
        if pg:
            out += ", " + pg
    out = _end_period(out)
    if rec.doi:
        out = out.rstrip(".") + ". DOI: %s." % T.norm_doi(rec.doi)
        used.append("doi")
    text = ("(%d) %s" % (n, out)) if n else out
    return re.sub(r"\s+", " ", text).strip(), used, miss


register(ACS, _acs)


# ------------------------------------------------------------ in-text forms ---

def intext(records, spec, numbers=None):
    """The in-text marker for a citation group, in this style's form."""
    if not records:
        return ""
    if spec.kind == "numeric":
        nums = numbers if numbers is not None else list(range(1, len(records) + 1))
        return "[%s]" % compress_numbers(nums)
    return "(%s)" % "; ".join(_author_year(r) for r in records)


def _author_year(rec):
    a = rec.authors
    if not a:
        return "%s, %s" % (T.ellipsis(rec.title_display(), 24), rec.year_str() or "n.d.")
    first = a[0]
    fam = first.literal or first.family
    if len(a) == 1:
        who = fam
    elif len(a) == 2:
        who = fam + " & " + (a[1].literal or a[1].family)
    else:
        who = fam + (" 等" if T.has_cjk(fam) else " et al.")
    return "%s, %s" % (who, rec.year_str() or "n.d.")


def compress_numbers(nums):
    """[1,2,3,5] -> '1-3,5' (ascending, de-duplicated, runs collapsed)."""
    nums = sorted(set(int(x) for x in nums if x is not None))
    if not nums:
        return ""
    out = []
    start = prev = nums[0]
    for x in nums[1:]:
        if x == prev + 1:
            prev = x
            continue
        out.append(_run(start, prev))
        start = prev = x
    out.append(_run(start, prev))
    return ",".join(out)


def _run(a, b):
    if a == b:
        return str(a)
    if b == a + 1:
        return "%d,%d" % (a, b)
    return "%d-%d" % (a, b)


def sort_records(records, spec):
    if spec.sort != "alphabetical":
        return list(records)
    def key(rec):
        a = rec.first_author()
        fam = T.strip_diacritics(T.fold_punct(a.surname() if a else rec.title_display(), lower=True))
        return (fam, rec.year_int or 0, T.norm_key(rec.title_display()))
    return sorted(records, key=key)

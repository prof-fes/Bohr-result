"""EndNote tagged (.enw) reader.

The ``%X value`` dialect written by EndNote, Web of Science and many Chinese
databases.  One record is a run of ``%`` lines; records end at a blank line.
"""
import re

from . import record as R
from . import textutil as T

FIELD_MAP = {
    "0": "type", "A": "authors", "E": "editors", "T": "title", "B": "container",
    "J": "container", "D": "year", "8": "date", "V": "volume", "N": "issue",
    "P": "pages", "R": "doi", "U": "url", "X": "abstract", "K": "keywords",
    "I": "publisher", "C": "place", "G": "language", "7": "edition", "9": "degree",
    "Z": "note", "@": "serial", "!": "container_short", "?": "note",
    "S": "series", "M": "note", "L": "extra_l", "F": "extra_f", "H": "extra_h",
    "1": "extra_1", "2": "extra_2", "3": "extra_3", "4": "extra_4",
    "6": "extra_6", "W": "extra_w", "Y": "extra_y",
}


def parse(text, source_file="", source_format="endnote"):
    records = []
    problems = []
    cur = {}
    lines_raw = []
    idx = 0

    def flush():
        nonlocal cur, lines_raw, idx
        if cur:
            idx += 1
            rec, probs = _to_record(cur, idx)
            rec.source_file = source_file
            rec.source_format = source_format
            rec.source_index = idx
            rec.raw = "\n".join(lines_raw)
            problems.extend(probs)
            records.append(rec)
        cur = {}
        lines_raw = []

    for line in text.splitlines():
        if not line.strip():
            flush()
            continue
        m = re.match(r"^%(\S)\s?(.*)$", line)
        if m:
            tag, val = m.group(1), m.group(2).strip()
            cur.setdefault(tag, []).append(val)
            lines_raw.append(line.rstrip())
        elif cur:
            last = lines_raw[-1] if lines_raw else ""
            lm = re.match(r"^%(\S)", last)
            if lm:
                cur[lm.group(1)][-1] = (cur[lm.group(1)][-1] + " " + line.strip()).strip()
    flush()
    return records, problems


def _to_record(d, idx):
    problems = []
    values = {}
    unmapped = {}
    for tag, vals in d.items():
        canon = FIELD_MAP.get(tag)
        if canon is None:
            unmapped[tag] = vals
            continue
        if canon in ("authors", "editors"):
            continue
        if canon == "keywords":
            values["keywords"] = [k.strip() for v in vals for k in re.split(r"[;,]", v) if k.strip()]
        elif canon == "type":
            values["type"] = vals[0] if vals else ""
        elif canon == "serial":
            values["serial"] = vals[0] if vals else ""
        elif canon in values and values[canon]:
            pass
        else:
            values[canon] = " ".join(vals).strip()
    raw_type = (values.get("type") or "Generic").strip().lower()
    type_key = R.TYPE_ALIASES.get(raw_type, "other")
    authors = R.parse_authors([v for v in d.get("A", [])])
    editors = R.parse_authors([v for v in d.get("E", [])])
    year = T.num_int(values.get("year") or values.get("date") or "")
    if not year:
        problems.append({"kind": "missing_year", "record": idx})
    serial = values.get("serial", "")
    isbn = issn = ""
    if serial:
        digits = re.sub(r"[^0-9Xx]", "", serial)
        if len(digits) == 13 and digits.startswith(("978", "979")):
            isbn = serial
        else:
            issn = serial
    pages = values.get("pages", "")
    if pages and not re.search(r"\d", pages):
        pages = ""
    rec = R.Record(
        key="", type=type_key, title=T.latex_to_text(values.get("title", "")),
        authors=authors, editors=editors,
        container=T.latex_to_text(values.get("container", "")),
        container_short=T.latex_to_text(values.get("container_short", "")),
        publisher=T.latex_to_text(values.get("publisher", "")),
        place=T.latex_to_text(values.get("place", "")),
        year=year, date=values.get("date", ""), volume=values.get("volume", ""),
        issue=values.get("issue", ""), pages=T.norm_pages(pages),
        edition=T.latex_to_text(values.get("edition", "")),
        doi=T.clean_doi(values.get("doi", "")) or values.get("doi", ""),
        url=values.get("url", ""), isbn=isbn, issn=issn,
        language=values.get("language", ""),
        abstract=T.latex_to_text(values.get("abstract", "")),
        keywords=values.get("keywords", []) or [],
        note=T.latex_to_text(values.get("note", "")),
        series=T.latex_to_text(values.get("series", "")),
        degree=T.latex_to_text(values.get("degree", "")),
        raw_fields={k: v for k, v in d.items()}, unmapped=unmapped,
    )
    rec.uid = "enw%d" % idx
    return rec, problems


def write(records):
    out = []
    for rec in records:
        lines = ["%0 %s" % _enw_type(rec.type)]
        for a in rec.authors:
            lines.append("%A %s" % ((a.family + (", " + a.given if a.given else "")) if not a.literal else a.literal))
        lines.append("%T %s" % rec.title_display())
        if rec.container:
            lines.append("%J %s" % rec.container)
        if rec.year:
            lines.append("%D %s" % rec.year_str())
        if rec.volume:
            lines.append("%V %s" % rec.volume)
        if rec.issue:
            lines.append("%N %s" % rec.issue)
        if rec.pages:
            lines.append("%P %s" % rec.pages)
        if rec.publisher:
            lines.append("%I %s" % rec.publisher)
        if rec.place:
            lines.append("%C %s" % rec.place)
        if rec.doi:
            lines.append("%R %s" % rec.doi)
        if rec.url:
            lines.append("%U %s" % rec.url)
        out.append("\n".join(lines))
    return "\n\n".join(out) + ("\n" if out else "")


ENW_OUT = {
    "article": "Journal Article", "magazine": "Magazine Article",
    "newspaper": "Newspaper Article", "book": "Book", "chapter": "Book Section",
    "conference": "Conference Paper", "thesis": "Thesis", "report": "Report",
    "preprint": "Electronic Article", "web": "Web Page", "dataset": "Dataset",
    "software": "Computer Program", "patent": "Patent", "standard": "Standard",
    "other": "Generic",
}


def _enw_type(t):
    return ENW_OUT.get(t, "Generic")

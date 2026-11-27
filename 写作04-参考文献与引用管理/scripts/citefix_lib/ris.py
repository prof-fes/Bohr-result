"""RIS reader/writer.

RIS is a flat ``TAG  - value`` format with one record between ``TY`` and ``ER``.
It is the interchange format of Web of Science, Scopus, PubMed, EndNote and
almost every Chinese database export, which is why the reader tolerates the
dialects: one or two spaces before the dash, missing ``ER``, repeated ``AU``,
continuation lines that belong to the previous tag, and UTF-8/GB18030 text.
"""
import re

from . import record as R
from . import textutil as T

TAG_RE = re.compile(r"^([A-Z][A-Z0-9])\s{1,4}-(?:\s?(.*))?$")

FIELD_MAP = {
    "TI": "title", "T1": "title", "CT": "title",
    "T2": "container", "JO": "container", "JF": "container", "JA": "container_short",
    "BT": "container", "J2": "container_short", "B1": "series",
    "PY": "year", "Y1": "year", "DA": "date", "Y2": "accessed",
    "VL": "volume", "IS": "issue", "SP": "pages_start", "EP": "pages_end",
    "DO": "doi", "UR": "url", "L1": "url",
    "SN": "serial", "PB": "publisher", "CY": "place",
    "AB": "abstract", "N1": "note", "N2": "note", "M1": "note",
    "LA": "language", "ET": "edition", "TT": "title_en",
    "A3": "authors", "A4": "authors", "AU": "authors", "A1": "authors",
    "A2": "editors", "ED": "editors",
    "KW": "keywords", "DB": "extra_db", "AN": "extra_an", "ID": "extra_id",
}


def parse(text, source_file="", source_format="ris"):
    records = []
    problems = []
    cur = {}
    order = []
    idx = 0

    def flush():
        nonlocal cur, order, idx
        if cur:
            idx += 1
            rec, probs = _to_record(cur, idx)
            rec.source_file = source_file
            rec.source_format = source_format
            rec.source_index = idx
            rec.raw = "\n".join(order)
            problems.extend(probs)
            records.append(rec)
        cur = {}
        order = []

    for line in text.splitlines():
        if not line.strip():
            continue
        m = TAG_RE.match(line.rstrip())
        if m:
            tag, val = m.group(1), (m.group(2) or "").strip()
            cur.setdefault(tag, []).append(val)
            order.append(line.rstrip())
            if tag == "ER":
                flush()
        elif cur and order:
            # continuation of the previous tag
            last_tag = TAG_RE.match(order[-1])
            if last_tag:
                tag = last_tag.group(1)
                cur[tag][-1] = (cur[tag][-1] + " " + line.strip()).strip()
            order[-1] = order[-1] + " " + line.strip()
        else:
            problems.append({"kind": "orphan_line", "detail": line[:80]})
    flush()
    return records, problems


def _first(d, key):
    v = d.get(key)
    return v[0] if v else ""


def _join(d, key):
    return "; ".join(x for x in d.get(key, []) if x)


def _to_record(d, idx):
    problems = []
    values = {}
    unmapped = {}
    for tag, vals in d.items():
        if tag in ("TY", "ER"):
            continue
        canon = FIELD_MAP.get(tag)
        if canon in (None, "pages_start", "pages_end", "serial"):
            continue
        if canon in ("authors", "editors"):
            continue
        if canon in values and values[canon]:
            continue
        if canon == "keywords":
            values[canon] = [k.strip() for v in vals for k in re.split(r"[;,]", v) if k.strip()]
        else:
            values[canon] = " ".join(vals).strip()
    for tag, vals in d.items():
        if tag not in FIELD_MAP and tag not in ("TY", "ER"):
            unmapped[tag] = vals
    authors = R.parse_authors(d.get("AU", []) + d.get("A1", []) + d.get("A3", []))
    editors = R.parse_authors(d.get("A2", []) + d.get("ED", []))
    start, end = _first(d, "SP"), _first(d, "EP")
    pages = ""
    if start:
        pages = start if not end else "%s-%s" % (start, end)
    serial = _first(d, "SN")
    isbn = issn = ""
    if serial:
        digits = re.sub(r"[^0-9Xx]", "", serial)
        if len(digits) in (10, 13) and len(digits) == 13 and digits.startswith(("978", "979")):
            isbn = serial
        elif len(digits) == 10 and ("-" in serial or len(digits) == 10):
            issn = serial
        else:
            issn = serial
    ty = (d.get("TY") or ["GEN"])[0].strip().upper()
    type_key = R.TYPE_ALIASES.get(ty.lower(), "other")
    year = T.num_int(_first(d, "PY") or _first(d, "Y1") or _first(d, "DA"))
    if not year:
        problems.append({"kind": "missing_year", "record": idx})
    doi = T.clean_doi(_first(d, "DO")) or _first(d, "DO")
    rec = R.Record(
        key="", type=type_key,
        title=T.latex_to_text(values.get("title", "")),
        title_en=T.latex_to_text(values.get("title_en", "")),
        authors=authors, editors=editors,
        container=T.latex_to_text(values.get("container", "")),
        container_short=T.latex_to_text(values.get("container_short", "")),
        publisher=T.latex_to_text(values.get("publisher", "")),
        place=T.latex_to_text(values.get("place", "")),
        year=year, date=values.get("date", ""), volume=values.get("volume", ""),
        issue=values.get("issue", ""), pages=T.norm_pages(pages),
        edition=T.latex_to_text(values.get("edition", "")),
        doi=doi, url=values.get("url", ""), isbn=isbn, issn=issn,
        language=values.get("language", ""),
        abstract=T.latex_to_text(values.get("abstract", "")),
        keywords=values.get("keywords", []) or [],
        note=T.latex_to_text(values.get("note", "")),
        series=T.latex_to_text(values.get("series", "")),
        accessed=values.get("accessed", ""),
        raw_fields={k: v for k, v in d.items()}, unmapped=unmapped,
    )
    rec.uid = "ris%d" % idx
    return rec, problems


def write(records):
    lines = []
    for rec in records:
        out = ["TY  - %s" % _ris_type(rec.type)]
        for a in rec.authors:
            out.append("AU  - %s" % (a.family + (", " + a.given if a.given else "") if not a.literal else a.literal))
        out.append("TI  - %s" % rec.title_display())
        if rec.container:
            out.append("T2  - %s" % rec.container)
        if rec.year:
            out.append("PY  - %s" % rec.year_str())
        if rec.volume:
            out.append("VL  - %s" % rec.volume)
        if rec.issue:
            out.append("IS  - %s" % rec.issue)
        if rec.pages:
            sp, _, ep = T.norm_pages(rec.pages).partition("-")
            out.append("SP  - %s" % sp)
            if ep:
                out.append("EP  - %s" % ep)
        if rec.doi:
            out.append("DO  - %s" % rec.doi)
        if rec.url:
            out.append("UR  - %s" % rec.url)
        if rec.publisher:
            out.append("PB  - %s" % rec.publisher)
        if rec.issn:
            out.append("SN  - %s" % rec.issn)
        if rec.isbn:
            out.append("SN  - %s" % rec.isbn)
        out.append("ER  - ")
        lines.append("\n".join(out))
    return "\n\n".join(lines) + ("\n" if lines else "")


RIS_OUT = {
    "article": "JOUR", "magazine": "MGZN", "newspaper": "NEWS", "book": "BOOK",
    "chapter": "CHAP", "conference": "CPAPER", "thesis": "THES", "report": "RPRT",
    "preprint": "UNPB", "web": "ELEC", "dataset": "DATA", "software": "COMP",
    "patent": "PAT", "standard": "STD", "other": "GEN",
}


def _ris_type(t):
    return RIS_OUT.get(t, "GEN")

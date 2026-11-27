"""A conservative BibTeX reader.

Real .bib files are not regular: values concatenate with ``#``, braces nest,
macros are defined mid-file, authors are separated by a bare ``and``, and a
single missing brace can swallow the rest of the file.  This reader is written to
(1) survive the whole file, (2) report every entry it could not finish, and
(3) never invent a field: an unknown field lands in ``unmapped``.

It reads only what a citation needs.  It also folds TeX accents, so ``{\\'e}``
and ``é`` compare equal later.
"""
import re

from . import record as R
from . import textutil as T

FIELD_MAP = {
    "journal": "container", "journaltitle": "container", "booktitle": "container",
    "series": "series", "publisher": "publisher", "school": "school",
    "institution": "institution", "organization": "publisher",
    "address": "place", "location": "place", "year": "year", "date": "date",
    "volume": "volume", "number": "issue", "issue": "issue", "pages": "pages",
    "numpages": "num_pages", "num_pages": "num_pages", "doi": "doi", "url": "url",
    "urldate": "accessed", "isbn": "isbn", "issn": "issn", "language": "language",
    "langid": "language", "abstract": "abstract", "note": "note", "edition": "edition",
    "chapter": "chapter", "type": "degree", "howpublished": "container",
    "pmid": "pmid", "shortjournal": "container_short", "journal-abbrev": "container_short",
    "shorttitle": "container_short", "venue": "event", "eventtitle": "event",
    "eventdate": "date", "eventvenue": "event_place", "translator": "translator",
}

MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


def parse(text, source_file="", source_format="bibtex"):
    """Return (records, problems).  Never raises on malformed input."""
    records = []
    problems = []
    strings = {}
    i = 0
    n = len(text)
    idx = 0
    while True:
        at = text.find("@", i)
        if at < 0:
            break
        j = at + 1
        while j < n and (text[j].isalnum() or text[j] in "_-"):
            j += 1
        etype = text[at + 1:j].strip().lower()
        k = j
        while k < n and text[k] in " \t\r\n":
            k += 1
        if k >= n or text[k] not in "{(":
            i = j
            continue
        opener = text[k]
        closer = "}" if opener == "{" else ")"
        body_start = k + 1
        body_end, m, nested = _find_entry_end(text, k, opener, closer)
        if body_end is None:
            problems.append({"kind": "unterminated_entry", "entry_type": etype,
                             "offset": at, "detail": "no matching %r before end of file" % closer})
            break
        if nested:
            problems.append({"kind": "unterminated_entry", "entry_type": etype,
                             "offset": at, "detail": "a new entry starts before this one closed; "
                                                     "treated as a lost brace and recovered"})
        body = text[body_start:body_end]
        i = m
        if etype in ("comment", "preamble"):
            continue
        if etype == "string":
            for name, val in _parse_fields(body, 0, strings, problems, at):
                strings[name.lower()] = val
            continue
        key = ""
        rest = body
        cm = re.match(r"\s*([^,\s]+)\s*,", body)
        if cm:
            key = cm.group(1).strip()
            rest = body[cm.end():]
        else:
            key = "entry%d" % (len(records) + 1)
        pairs = _parse_fields(rest, 0, strings, problems, at)
        idx += 1
        rec = _to_record(etype, key, pairs, strings)
        rec.source_file = source_file
        rec.source_format = source_format
        rec.source_index = idx
        rec.uid = key
        rec.raw = ("@" + etype + opener + body + closer).strip()
        records.append(rec)
    return records, problems


def _find_entry_end(text, k, opener, closer):
    """Return (body_end_index, index_after_close, nested_entry_start_seen).

    A ``@type{`` seen at depth 1 is a lost brace above us, not a value: real
    BibTeX values do not contain an entry header.  Recovering there keeps one
    broken entry from swallowing the rest of the file.
    """
    depth = 0
    n = len(text)
    i = k
    in_quote = False
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == '"' and opener == "{":
            in_quote = not in_quote
            i += 1
            continue
        if ch == "@" and depth == 1 and not in_quote:
            nm = re.match(r"@[A-Za-z]+\s*[\{\(]", text[i:i + 40])
            if nm:
                return i, i, True
        if not in_quote:
            if ch == opener:
                depth += 1
            elif ch == closer:
                depth -= 1
                if depth == 0:
                    return i, i + 1, False
        i += 1
    return None, None, False


def _parse_fields(body, pos, strings, problems, entry_offset):
    """Parse ``name = value`` pairs; values may concatenate with #."""
    pairs = []
    n = len(body)
    i = pos
    while i < n:
        while i < n and body[i] in " \t\r\n,;":
            i += 1
        if i >= n:
            break
        m = re.match(r"([A-Za-z_][\w:+.-]*)\s*=", body[i:])
        if not m:
            # junk between fields: skip to the next comma
            nxt = body.find(",", i)
            if nxt < 0:
                problems.append({"kind": "trailing_junk", "entry_offset": entry_offset,
                                 "detail": body[i:i + 40]})
                break
            i = nxt + 1
            continue
        name = m.group(1).lower()
        i += m.end()
        parts = []
        while True:
            while i < n and body[i] in " \t\r\n":
                i += 1
            if i >= n:
                break
            ch = body[i]
            if ch == "{":
                val, i = _read_braced(body, i)
            elif ch == '"':
                val, i = _read_quoted(body, i)
            else:
                vm = re.match(r"[^\s,#}\)]+", body[i:])
                if not vm:
                    val = ""
                    i += 1
                else:
                    raw = vm.group(0)
                    i += vm.end()
                    val = strings.get(raw.lower(), raw)
                    if raw.lower() in MONTHS:
                        val = str(MONTHS[raw.lower()])
            parts.append(val)
            while i < n and body[i] in " \t\r\n":
                i += 1
            if i < n and body[i] == "#":
                i += 1
                continue
            break
        pairs.append((name, "".join(parts)))
        while i < n and body[i] in " \t\r\n":
            i += 1
        if i < n and body[i] == ",":
            i += 1
    return pairs


def _read_braced(body, i):
    depth = 0
    start = i + 1
    n = len(body)
    while i < n:
        ch = body[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return body[start:i], i + 1
        i += 1
    return body[start:], n


def _read_quoted(body, i):
    start = i + 1
    n = len(body)
    i += 1
    depth = 0
    while i < n:
        ch = body[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif ch == '"' and depth <= 0:
            return body[start:i], i + 1
        i += 1
    return body[start:], n


def _to_record(etype, key, pairs, strings):
    raw_fields = {}
    unmapped = {}
    for name, val in pairs:
        raw_fields[name] = val
    fields = {}
    for name, val in pairs:
        canon = FIELD_MAP.get(name)
        if canon is None:
            unmapped[name] = val
            continue
        if canon in fields and fields[canon]:
            continue  # first wins; duplicates are a source defect, logged below
        fields[canon] = val
    # arXiv eprint
    arxiv = ""
    eprint = raw_fields.get("eprint", "")
    if eprint and R.norm_arxiv(eprint):
        arxiv = eprint
    if raw_fields.get("archiveprefix", "").lower().startswith("arxiv") and eprint:
        arxiv = eprint
    # month -> date hint
    date = fields.get("date") or ""
    if not date and raw_fields.get("month"):
        mo = raw_fields["month"].strip().strip("{}").lower()
        num = MONTHS.get(mo[:3])
        yr = T.num_int(fields.get("year") or "")
        if num and yr:
            date = "%04d-%02d" % (yr, num)
    year = fields.get("year")
    if not year and date:
        year = str(T.num_int(date) or "")
    type_key = R.TYPE_ALIASES.get(etype, "other")
    if arxiv and type_key in ("other", "misc"):
        type_key = "preprint"
    if etype in ("inproceedings", "conference"):
        type_key = "conference"
    container = fields.get("container") or ""
    if etype == "inproceedings" and raw_fields.get("booktitle"):
        container = raw_fields.get("booktitle", "")
    authors = R.parse_authors(raw_fields.get("author", ""))
    editors = R.parse_authors(raw_fields.get("editor", ""))
    keywords = []
    if raw_fields.get("keywords"):
        keywords = [k.strip() for k in re.split(r"[;,]", T.latex_to_text(raw_fields["keywords"])) if k.strip()]
    note = fields.get("note") or ""
    rec = R.Record(
        key=key, type=type_key, title=T.latex_to_text(raw_fields.get("title", "")),
        subtitle=T.latex_to_text(raw_fields.get("subtitle", "")),
        title_en=T.latex_to_text(raw_fields.get("title_en", raw_fields.get("titleaddon", ""))),
        authors=authors, editors=editors, container=T.latex_to_text(container),
        container_short=T.latex_to_text(fields.get("container_short") or ""),
        publisher=T.latex_to_text(fields.get("publisher") or ""),
        place=T.latex_to_text(fields.get("place") or ""),
        year=T.num_int(year), date=date, volume=fields.get("volume"),
        issue=fields.get("issue"), pages=T.norm_pages(fields.get("pages")),
        num_pages=fields.get("num_pages"), edition=T.latex_to_text(fields.get("edition") or ""),
        doi=fields.get("doi") or "", url=fields.get("url") or "",
        isbn=fields.get("isbn") or "", issn=fields.get("issn") or "",
        arxiv=arxiv, pmid=fields.get("pmid") or "", language=fields.get("language") or "",
        abstract=T.latex_to_text(fields.get("abstract") or ""), keywords=keywords,
        note=T.latex_to_text(note), series=T.latex_to_text(fields.get("series") or ""),
        event=T.latex_to_text(fields.get("event") or ""),
        event_place=T.latex_to_text(fields.get("event_place") or ""),
        accessed=fields.get("accessed") or "", institution=T.latex_to_text(fields.get("institution") or ""),
        school=T.latex_to_text(fields.get("school") or ""),
        degree=T.latex_to_text(fields.get("degree") or ""),
        raw_fields=raw_fields, unmapped=unmapped, uid=key,
    )
    if not rec.title and raw_fields.get("howpublished"):
        rec.title = T.latex_to_text(raw_fields["howpublished"])
    if not rec.container and raw_fields.get("publisher") and rec.type == "book":
        rec.container = ""
    if rec.doi:
        rec.doi = T.clean_doi(rec.doi)
    if rec.authors:
        rec.fields_from["authors"] = "bibtex:author"
    return rec


def write(records, style="generic"):
    """Emit a BibTeX library from records -- used for the cleaned bibliography."""
    TYPE_OUT = {
        "article": "article", "magazine": "article", "newspaper": "article",
        "book": "book", "chapter": "incollection", "conference": "inproceedings",
        "thesis": "phdthesis", "report": "techreport", "standard": "standard",
        "preprint": "misc", "web": "misc", "dataset": "misc", "software": "misc",
        "other": "misc", "patent": "patent",
    }
    out = []
    for rec in records:
        et = TYPE_OUT.get(rec.type, "misc")
        lines = ["@%s{%s," % (et, rec.key or rec.uid or rec.rid)]
        def add(name, val):
            if val in (None, "", [], 0):
                return
            lines.append("  %-12s = {%s}," % (name, _escape(str(val))))
        if rec.authors:
            add("author", " and ".join(a.full("natural") for a in rec.authors))
        add("title", rec.title_display())
        if rec.type in ("article", "magazine", "newspaper"):
            add("journal", rec.container)
        elif rec.type in ("conference", "chapter"):
            add("booktitle", rec.container)
        if rec.publisher:
            add("publisher", rec.publisher)
        add("address", rec.place)
        add("year", rec.year_str())
        add("volume", rec.volume)
        add("number", rec.issue)
        add("pages", rec.pages)
        add("edition", rec.edition)
        add("school", rec.school)
        add("institution", rec.institution)
        add("doi", rec.doi)
        add("url", rec.url)
        add("isbn", rec.isbn)
        add("issn", rec.issn)
        if rec.arxiv:
            add("eprint", rec.arxiv)
            add("archivePrefix", "arXiv")
        if rec.keywords:
            add("keywords", ", ".join(rec.keywords))
        if rec.note:
            add("note", rec.note)
        if lines[-1].endswith(",") and len(lines) > 1:
            lines[-1] = lines[-1][:-1]
        lines.append("}")
        out.append("\n".join(lines))
    return "\n\n".join(out) + ("\n" if out else "")


def _escape(s):
    s = s.replace("\\", "\\textbackslash{}") if "\\" in s and "\\textbackslash" not in s else s
    return s

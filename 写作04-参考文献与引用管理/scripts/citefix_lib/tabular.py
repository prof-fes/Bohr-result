"""Tabular and JSON library readers: CSV, TSV, CSL-JSON, EndNote-exported CSV.

Spreadsheet exports are where field names travel: one database writes ``Title``,
another ``title``, another ``TI``, and a Chinese export writes ``题名``.  The
header map below is the contract; an unknown header becomes an ``unmapped`` key
rather than a silent loss.
"""
import csv
import io
import json
import re

from . import record as R
from . import textutil as T

HEADER_MAP = {
    # English
    "title": "title", "article title": "title", "ti": "title", "item title": "title",
    "author": "authors", "authors": "authors", "author full names": "authors",
    "au": "authors", "creator": "authors", "creators": "authors",
    "journal": "container", "publication": "container", "journal title": "container",
    "source title": "container", "source": "container", "container": "container",
    "conference name": "container", "book title": "container", "secondary title": "container",
    "publication title": "container", "so": "container",
    "year": "year", "publication year": "year", "py": "year", "date": "date",
    "volume": "volume", "vol": "volume", "vl": "volume",
    "issue": "issue", "number": "issue", "no": "issue", "is": "issue",
    "pages": "pages", "page": "pages", "page range": "pages", "bp": "pages_start",
    "doi": "doi", "digital object identifier": "doi", "di": "doi",
    "url": "url", "link": "url", "uri": "url",
    "publisher": "publisher", "pu": "publisher",
    "place": "place", "city": "place", "address": "place", "cy": "place",
    "type": "type", "document type": "type", "dt": "type", "reference type": "type",
    "abstract": "abstract", "ab": "abstract",
    "keywords": "keywords", "author keywords": "keywords", "kw": "keywords",
    "language": "language", "la": "language",
    "isbn": "isbn", "issn": "issn", "sn": "issn",
    "edition": "edition", "ed": "edition",
    "note": "note", "notes": "note",
    # Chinese (CNKI / Wanfang / VIP exports)
    "题名": "title", "标题": "title", "篇名": "title", "题目": "title",
    "英文题名": "title_en", "英文标题": "title_en", "英文篇名": "title_en",
    "作者": "authors", "主要责任者": "authors", "责任者": "authors",
    "刊名": "container", "期刊": "container", "期刊名称": "container", "来源": "container",
    "来源出版物": "container", "文集名": "container", "会议名称": "container",
    "年": "year", "年份": "year", "出版年": "year", "年卷期": "date",
    "卷": "volume", "期": "issue", "卷期": "volume_issue",
    "页码": "pages", "页": "pages", "起止页码": "pages",
    "doi": "doi", "DOI": "doi", "数字对象唯一标识符": "doi",
    "链接": "url", "网址": "url",
    "出版者": "publisher", "出版社": "publisher", "出版地": "place",
    "文献类型": "type", "类型": "type",
    "摘要": "abstract", "关键词": "keywords", "语种": "language",
    "基金": "extra_fund", "作者单位": "extra_affil", "机构": "extra_affil",
    "被引频次": "extra_cites", "下载频次": "extra_downloads",
}


def parse_csv(text, source_file="", source_format="csv", delimiter=None):
    text = text.lstrip("\ufeff")
    if delimiter is None:
        first = text.split("\n", 1)[0]
        delimiter = "\t" if first.count("\t") > first.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows = [r for r in reader if any(c.strip() for c in r)]
    if not rows:
        return [], [{"kind": "empty_table"}]
    header = [h.strip() for h in rows[0]]
    mapping = []
    unmapped_headers = []
    for h in header:
        key = HEADER_MAP.get(h.lower().strip(), HEADER_MAP.get(h.strip()))
        if key is None:
            key = HEADER_MAP.get(re.sub(r"\s+", " ", h.lower()))
        mapping.append(key)
        if key is None:
            unmapped_headers.append(h)
    records = []
    problems = []
    for i, row in enumerate(rows[1:], 1):
        d = {}
        for h, key, val in zip(header, mapping, row + [""] * (len(header) - len(row))):
            if key is None:
                d.setdefault("__unmapped__", {})[h] = val
            elif key == "volume_issue":
                m = re.match(r"\s*(\d+)\s*[\(（]\s*([^)）]+)\s*[\)）]", val or "")
                if m:
                    d["volume"], d["issue"] = m.group(1), m.group(2)
                else:
                    d["volume"] = (val or "").strip() or None
            elif key == "pages_start":
                d["pages_start"] = val
            elif key not in d or not d[key]:
                d[key] = val
        rec = _row_to_record(d, i)
        rec.source_file = source_file
        rec.source_format = source_format
        rec.source_index = i
        rec.raw = delimiter.join(row)
        if not rec.title:
            problems.append({"kind": "row_without_title", "index": i})
        records.append(rec)
    if unmapped_headers:
        problems.append({"kind": "unmapped_headers", "headers": unmapped_headers})
    return records, problems


def parse_json(text, source_file="", source_format="json"):
    text = text.lstrip("\ufeff")
    data = json.loads(text)
    items = []
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        for key in ("items", "records", "references", "bibliography", "data",
                    "results", "entries", "refs"):
            if isinstance(data.get(key), list):
                items = data[key]
                break
        if not items and all(isinstance(v, dict) for v in data.values()):
            items = []
            for k, v in data.items():
                v = dict(v)
                v.setdefault("id", k)
                items.append(v)
        elif not items:
            items = [data]
    records = []
    problems = []
    for i, item in enumerate(items, 1):
        if not isinstance(item, dict):
            problems.append({"kind": "non_object_item", "index": i})
            continue
        rec = _dict_to_record(item, i)
        rec.source_file = source_file
        rec.source_format = source_format
        rec.source_index = i
        rec.raw = json.dumps(item, ensure_ascii=False)[:2000]
        records.append(rec)
    return records, problems


def _dict_to_record(d, idx):
    is_csl = "container-title" in d or "DOI" in d or "issued" in d or "type" in d and isinstance(d.get("author"), list) and d.get("author") and isinstance(d["author"][0], dict) and "family" in (d["author"][0] or {})
    lower = {str(k).lower(): v for k, v in d.items()}
    if is_csl:
        authors = [R.Author(family=(a or {}).get("family", ""), given=(a or {}).get("given", ""),
                            literal=(a or {}).get("literal", "") or (a or {}).get("name", ""))
                   for a in (d.get("author") or []) if isinstance(a, dict)]
        issued = d.get("issued") or {}
        parts = (issued.get("date-parts") or [[None]])[0] if isinstance(issued, dict) else []
        year = parts[0] if parts else None
        rec = R.Record(
            key=str(d.get("id", "") or ""), type=R.TYPE_ALIASES.get(str(d.get("type", "other")).lower(), "other"),
            title=d.get("title", ""), authors=authors,
            container=d.get("container-title", "") or d.get("collection-title", ""),
            container_short=d.get("container-title-short", ""),
            publisher=d.get("publisher", ""), place=d.get("publisher-place", ""),
            year=year, volume=d.get("volume"), issue=d.get("issue"),
            pages=T.norm_pages(d.get("page", "")), edition=d.get("edition", ""),
            doi=T.clean_doi(d.get("DOI", "")) or d.get("DOI", ""), url=d.get("URL", ""),
            isbn=d.get("ISBN", ""), issn=d.get("ISSN", ""), language=d.get("language", ""),
            abstract=d.get("abstract", ""),
            keywords=[k if isinstance(k, str) else str(k) for k in (d.get("keyword") or "").split(",") if k],
            note=d.get("note", ""), accessed=(d.get("accessed") or {}).get("date-parts", [[""]])[0][0] if isinstance(d.get("accessed"), dict) else "",
            raw_fields=d, unmapped={},
        )
        rec.uid = rec.key or "csl%d" % idx
        return rec
    # flat dict (also covers CSV row dicts)
    rec = _row_to_record({k: v for k, v in d.items()}, idx)
    return rec


def _row_to_record(d, idx):
    def g(*names):
        for n in names:
            v = d.get(n)
            if isinstance(v, list):
                v = "; ".join(str(x) for x in v if x is not None)
            if v not in (None, ""):
                return str(v).strip()
        return ""

    authors_raw = g("authors", "author", "creators")
    sep = None
    if ";" in authors_raw and "," not in authors_raw.replace(", ", ""):
        sep = r"\s*;\s*"
    elif " and " in authors_raw.lower():
        sep = r"\s+and\s+"
    authors = R.parse_authors(authors_raw, sep_re=sep) if authors_raw else []
    pages = g("pages")
    if not pages and g("pages_start"):
        pages = g("pages_start")
        if g("pages_end"):
            pages = "%s-%s" % (pages, g("pages_end"))
    type_raw = g("type").lower()
    type_key = R.TYPE_ALIASES.get(type_raw, None)
    if type_key is None:
        type_key = "article" if (pages and g("container")) else ("book" if g("publisher") else "other")
    kw = g("keywords")
    rec = R.Record(
        key=g("key", "id", "citekey", "record id"), type=type_key,
        title=T.latex_to_text(g("title")), title_en=T.latex_to_text(g("title_en")),
        authors=authors, container=T.latex_to_text(g("container")),
        publisher=T.latex_to_text(g("publisher")), place=T.latex_to_text(g("place")),
        year=T.num_int(g("year") or g("date")), date=g("date"),
        volume=g("volume"), issue=g("issue"), pages=T.norm_pages(pages),
        edition=g("edition"), doi=T.clean_doi(g("doi")) or g("doi"),
        url=g("url"), isbn=g("isbn"), issn=g("issn"), language=g("language"),
        abstract=T.latex_to_text(g("abstract")),
        keywords=[k.strip() for k in re.split(r"[;,]", kw) if k.strip()],
        note=T.latex_to_text(g("note")),
        raw_fields=d, unmapped=(d.get("__unmapped__") or {}),
    )
    rec.uid = rec.key or rec.doi or ("row%d" % idx)
    return rec

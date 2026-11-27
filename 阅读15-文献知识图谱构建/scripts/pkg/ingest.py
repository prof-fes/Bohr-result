"""Input discovery and format-tolerant paragraph extraction.

The evaluator hands us a directory (usually ``/input``) holding ``case.json``,
``task.md`` and a material bundle. Nothing in the contract fixes the JSON shape
of the material files, and a skill that only understands one shape fails on the
next case. So the reader does not parse "the" schema; it walks the document and
recognises **paragraph records** wherever they are:

* a mapping that carries an id-like key and a text-like key;
* a mapping whose *keys* are ids and whose *values* are text;
* a JATS ``<p id="...">`` element;
* a blank-line-separated block of markdown / plain text.

Paragraph identifiers are the organiser's JATS paragraph ids whenever they exist.
A synthesised id is allowed, but it is labelled ``origin: "synthesized"`` so that
no downstream reader can mistake ``p001`` for a publisher paragraph id.

Sources are derived from *paragraph scope* (an explicit ``doi``/``source_id``
hint, or the nearest enclosing article record), never from file names. That is
what stops ``material.json`` (an index over both papers) from being counted as a
third paper, and what stops the first paper's DOI from leaking onto the second.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
import xml.etree.ElementTree as ET

# --------------------------------------------------------------------------- #
# id / text key vocabularies
# --------------------------------------------------------------------------- #

ID_KEYS = (
    "paragraph_id", "para_id", "paragraphid", "para", "p_id", "pid", "pidx",
    "id", "xml_id", "xmlid", "@id", "_id", "uid", "key", "label", "name_id",
    "para_key", "pkey", "xml:id", "n", "index", "unit_id", "block_id", "sent_id",
)

TEXT_KEYS = (
    "text", "content", "body", "passage", "paragraph", "sentence", "value",
    "plain", "raw", "string", "chunk", "utterance", "p_text", "snippet", "#text",
    "_", "t",
)

TITLE_KEYS = ("article_title", "article-title", "title", "title_zh", "heading", "head")
SECTION_KEYS = ("section", "section_title", "section-title", "sec", "chapter", "part_name")
SCOPE_KEYS = ("doi", "DOI", "source_id", "sourceId", "paper_id", "paper", "document_id",
              "doc_id", "corpus_id", "record_id", "pmid", "pmcid", "arxiv")
AUTHOR_KEYS = ("authors", "author", "contrib", "contributors", "creator", "creators")
LICENSE_KEYS = ("license", "licence", "rights", "copyright", "license_type", "licence_type")
HASH_KEYS = ("sha256", "hash", "source_hash", "content_hash", "checksum", "md5")

XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
WS_RE = re.compile(r"[ \t\u00a0\u2000-\u200a\u202f\u205f]+")
MULTI_NL_RE = re.compile(r"\n{3,}")

# A paragraph anchor written into plain text, e.g. "[[p12]]", "{#p12}", "^p12",
# or a leading "p12:" / "P12 |" token. Only used when the source carries no ids.
ANCHOR_RES = (
    re.compile(r"^\s*\[\[\s*(?P<id>[A-Za-z0-9_.:\-]{1,60})\s*\]\]\s*"),
    re.compile(r"^\s*\{#(?P<id>[A-Za-z0-9_.:\-]{1,60})\}\s*"),
    re.compile(r"^\s*\^(?P<id>[A-Za-z0-9_.:\-]{1,60})\s+"),
    re.compile(r"^\s*<\s*(?P<id>[A-Za-z0-9_.:\-]{1,60})\s*>\s*"),
    re.compile(r"^\s*(?P<id>(?:p|P|para|PARA)[-_]?\d{1,4})\s*[:|]\s+"),
)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def sha1(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_text(path: str) -> str:
    """Read a text file without assuming the encoding."""
    with open(path, "rb") as fh:
        raw = fh.read()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


def normalise_ws(text: str) -> str:
    """Collapse runs of spaces/newlines. Offsets are taken *after* this, so the
    stored ``char_start``/``char_end`` always index the stored ``text``."""
    if text is None:
        return ""
    text = str(text).replace("\r\n", "\n").replace("\r", "\n")
    text = WS_RE.sub(" ", text)
    text = MULTI_NL_RE.sub("\n\n", text)
    return text.strip()


def is_cjk(text: str) -> bool:
    return bool(CJK_RE.search(text or ""))


def _as_id(value):
    """Coerce an id-like value to a short string, or None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and value != int(value):
            return None
        return str(int(value))
    if isinstance(value, str):
        v = value.strip()
        if not v or len(v) > 120 or "\n" in v:
            return None
        return v
    if isinstance(value, dict):
        for key in ("$oid", "value", "_", "#text", "id", "text"):
            if key in value:
                got = _as_id(value[key])
                if got:
                    return got
    return None


def _as_text(value):
    """Flatten an arbitrarily nested value to plain text."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        parts = [_as_text(v) for v in value]
        return " ".join(p for p in parts if p)
    if isinstance(value, dict):
        for key in TEXT_KEYS:
            if key in value:
                got = _as_text(value[key])
                if got and got.strip():
                    return got
        # JATS-in-JSON often nests as {"p": [...]} or {"para": {"#text": ...}}
        parts = []
        for key, val in value.items():
            if key.startswith("@") or key in ("type", "id", "lang"):
                continue
            got = _as_text(val)
            if got:
                parts.append(got)
        return " ".join(parts)
    return ""


def _looks_like_id_key(key: str) -> bool:
    k = key.lower().lstrip("@")
    return k in ID_KEYS or k.endswith("_id") or k.endswith("_key")


def _short_scalar(value):
    """A short string usable as a title / section label / scope hint."""
    if isinstance(value, str):
        v = normalise_ws(value)
        if 0 < len(v) <= 200 and "\n" not in value.strip():
            return v
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return None


def _pick(record: dict, keys) -> str | None:
    for key in keys:
        if key in record:
            got = _short_scalar(record[key])
            if got:
                return got
    lowered = {str(k).lower(): k for k in record}
    for key in keys:
        real = lowered.get(key.lower())
        if real is not None:
            got = _short_scalar(record[real])
            if got:
                return got
    return None


def _authors_of(value):
    out = []
    if isinstance(value, str):
        for part in re.split(r"[;,]\s*(?:and\s+)?", value):
            part = part.strip()
            if part:
                out.append(part)
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, str):
                if item.strip():
                    out.append(item.strip())
            elif isinstance(item, dict):
                given = None
                for key in ("given", "given-names", "first", "first_name", "forename"):
                    if isinstance(item.get(key), str) and item[key].strip():
                        given = item[key].strip()
                        break
                surname = None
                for key in ("surname", "family", "last", "last_name"):
                    if isinstance(item.get(key), str) and item[key].strip():
                        surname = item[key].strip()
                        break
                if surname:
                    out.append(f"{given} {surname}".strip() if given else surname)
                    continue
                for key in ("name", "full_name", "fullname", "collab", "text"):
                    if isinstance(item.get(key), str) and item[key].strip():
                        out.append(item[key].strip())
                        break
    elif isinstance(value, dict):
        out.extend(_authors_of([value]))
    seen, uniq = set(), []
    for name in out:
        key = name.lower()
        if key not in seen and len(name) <= 120:
            seen.add(key)
            uniq.append(name)
    return uniq


# --------------------------------------------------------------------------- #
# data model (plain dicts so that everything survives json.dumps)
# --------------------------------------------------------------------------- #

def make_source(source_id, *, doi=None, title=None, authors=None, license=None,
                sha=None, origin=None, extra=None):
    return {
        "source_id": source_id,
        "doi": doi,
        "title": title,
        "authors": authors or [],
        "license": license,
        "source_hash": sha,
        "origin_files": [],
        "metadata_origin": origin,
        "extra": extra or {},
    }


def make_paragraph(source_id, paragraph_id, text, *, origin="source", section=None,
                   order=0, file=None, seen_in=None, lang=None,
                   refs=None, markup=None, role="body"):
    return {
        "source_id": source_id,
        "paragraph_id": paragraph_id,
        "paragraph_id_origin": origin,
        "section": section,
        "text": text,
        "char_length": len(text),
        "order": order,
        "role": role,
        "lang": lang or ("zh" if is_cjk(text) else "en"),
        "file": file,
        "seen_in": list(dict.fromkeys(seen_in or ([file] if file else []))),
        "jats_refs": refs or [],
        "markup": markup or [],
    }


# --------------------------------------------------------------------------- #
# JSON walker
# --------------------------------------------------------------------------- #

def _has_structured_children(value, depth=0):
    """True if a value still holds nested objects, i.e. it is a container.

    This is what stops ``{"body": {"sec": [...]}}`` from being read as one
    paragraph whose text happens to be the whole article.
    """
    if depth > 3:
        return False
    if isinstance(value, dict):
        return True
    if isinstance(value, list):
        return any(_has_structured_children(v, depth + 1) for v in value)
    return False


class _JsonWalker:
    def __init__(self):
        self.paragraphs = []
        self.scope_hints = []          # (doi, title, authors, license) seen at article level
        self.dropped = []              # records that looked like paragraphs but were empty
        self._seen_ids = set()

    # -- record level ------------------------------------------------------ #
    def _text_key(self, rec: dict):
        """The key whose value is this record's paragraph text, or None."""
        lowered = {str(k).lower(): k for k in rec}
        candidates = []
        for key in TEXT_KEYS:
            if key in rec:
                candidates.append(key)
            else:
                real = lowered.get(key.lower())
                if real is not None and real not in candidates:
                    candidates.append(real)
        for real in candidates:
            raw = rec.get(real)
            if isinstance(raw, str):
                text = raw
            elif raw is None or _has_structured_children(raw):
                continue
            else:
                text = _as_text(raw)
            if len(normalise_ws(text)) >= 24:
                return real
        return None

    def _is_paragraph_record(self, rec: dict):
        text_key = self._text_key(rec)
        if text_key is None:
            return None
        pid = None
        for key in ID_KEYS:
            if key in rec:
                pid = _as_id(rec[key])
                if pid:
                    break
        if pid is None:
            for key in list(rec.keys()):
                if _looks_like_id_key(str(key)):
                    pid = _as_id(rec[key])
                    if pid:
                        break
        return (pid, text_key)

    def _emit(self, rec, pid, text_key, section, scope):
        text = normalise_ws(_as_text(rec[text_key]))
        if len(text) < 24:
            self.dropped.append({"reason": "text_too_short", "paragraph_id": pid,
                                 "chars": len(text)})
            return
        role = "body"
        for key in ("role", "type", "kind", "section_type"):
            val = rec.get(key)
            if isinstance(val, str) and val.strip():
                low = val.strip().lower()
                if low in ("caption", "title", "abstract", "table", "figure", "note", "footnote"):
                    role = low
                break
        refs = []
        for key in ("xref", "refs", "references", "citations", "x"):
            val = rec.get(key)
            if isinstance(val, list):
                refs = [str(v) for v in val if isinstance(v, (str, int))]
                break
        extra_scope = dict(scope)
        for key in SCOPE_KEYS:
            if key in rec:
                got = _short_scalar(rec[key])
                if got and key.lower() in ("doi", "source_id", "paper_id", "document_id", "pmid", "arxiv"):
                    extra_scope["doi"] = got
                    break
        self.paragraphs.append({
            "paragraph_id": pid,
            "text": text,
            "section": section,
            "role": role,
            "jats_refs": refs,
            "scope": extra_scope,
        })

    # -- tree walk --------------------------------------------------------- #
    def walk(self, node, section=None, scope=None):
        scope = scope or {}
        if isinstance(node, list):
            for item in node:
                self.walk(item, section, scope)
            return
        if not isinstance(node, dict):
            return

        local_scope = dict(scope)
        for key in SCOPE_KEYS:
            if key in node:
                got = _short_scalar(node[key])
                if got:
                    local_scope[key.lower()] = got

        local_section = section
        for key in SECTION_KEYS:
            val = node.get(key)
            if isinstance(val, str) and 0 < len(val.strip()) <= 120:
                local_section = val.strip()
                break
        else:
            for key in TITLE_KEYS:
                val = node.get(key)
                if isinstance(val, str) and 0 < len(val.strip()) <= 160:
                    # a title on a *container* names the article or the section;
                    # remember it both as scope hint and as section
                    if any(k in local_scope for k in ("doi",)) or "article" in str(node.get("type", "")).lower():
                        local_scope.setdefault("title", val.strip())
                    elif local_section is None:
                        local_section = val.strip()
                    break

        hit = self._is_paragraph_record(node)
        if hit:
            pid, text_key = hit
            self._emit(node, pid, text_key, local_section, local_scope)
            # a paragraph record may still nest sub-paragraphs; keep walking
            for key, val in node.items():
                if key in (text_key,) or key.startswith("@"):
                    continue
                if isinstance(val, (list, dict)):
                    self.walk(val, local_section, local_scope)
            return

        # mapping form: {"p1": "text", "p2": "text"}
        str_vals = [(k, v) for k, v in node.items()
                    if isinstance(v, str) and len(normalise_ws(v)) >= 24]
        if str_vals and len(str_vals) >= max(2, int(0.6 * len(node))) \
                and all(_as_id(k) for k, _ in str_vals):
            for key, val in str_vals:
                self._emit({"_t": val}, _as_id(key), "_t", local_section, local_scope)
            for key, val in node.items():
                if isinstance(val, (list, dict)):
                    self.walk(val, local_section, local_scope)
            return

        # container metadata: record article-level scope
        if any(k in node for k in SCOPE_KEYS) or any(k in node for k in AUTHOR_KEYS):
            meta = {
                "doi": _short_scalar(node.get("doi") or node.get("DOI")),
                "title": _pick(node, TITLE_KEYS),
                "authors": _authors_of(node.get("authors") or node.get("author")
                                       or node.get("contrib") or node.get("contributors")),
                "license": _pick(node, LICENSE_KEYS),
                "sha256": _pick(node, HASH_KEYS),
            }
            if meta["doi"] or meta["title"]:
                self.scope_hints.append(meta)

        for key, val in node.items():
            if isinstance(val, (list, dict)):
                self.walk(val, local_section, local_scope)


# --------------------------------------------------------------------------- #
# JATS / generic XML walker
# --------------------------------------------------------------------------- #

def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _xml_text(elem) -> str:
    return normalise_ws("".join(elem.itertext()))


def _xml_attr(elem, name):
    for key, val in elem.attrib.items():
        if _strip_ns(key) == name or key == name:
            return val
    return None


class _SectionTracker:
    """Maintains the JATS <sec><title> path while iterating a document."""

    def __init__(self):
        self.stack = []

    def enter(self, title):
        self.stack.append(title)
        if len(self.stack) > 6:
            del self.stack[0]

    def leave(self):
        if self.stack:
            self.stack.pop()

    @property
    def path(self):
        return " > ".join(self.stack) if self.stack else None


def parse_jats(path: str, data: bytes):
    """Return (paragraphs, metadata) from a JATS or any XML document."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        # recover: some publisher files carry stray characters before the root
        start = data.find(b"<")
        try:
            root = ET.fromstring(data[start:])
        except ET.ParseError:
            return None, None

    meta = {"title": None, "authors": [], "doi": None, "license": None}
    for elem in root.iter():
        tag = _strip_ns(elem.tag)
        if tag in ("article-title", "title") and not meta["title"]:
            txt = _xml_text(elem)
            if txt and len(txt) <= 300:
                meta["title"] = txt
        elif tag == "article-id":
            kind = (_xml_attr(elem, "pub-id-type") or "").lower()
            if kind in ("doi", "publisher-id") and not meta["doi"]:
                meta["doi"] = (_xml_text(elem) or "").strip() or None
        elif tag in ("contrib", "collab"):
            name = None
            for child in elem.iter():
                if _strip_ns(child.tag) == "surname":
                    surname = _xml_text(child)
                    given = ""
                    for gc in elem.iter():
                        if _strip_ns(gc.tag) in ("given-names", "first-name"):
                            given = _xml_text(gc)
                            break
                    name = f"{given} {surname}".strip()
                    break
                if _strip_ns(child.tag) == "collab":
                    name = _xml_text(child)
                    break
            if name:
                meta["authors"].append(name)
        elif tag == "license":
            if not meta["license"]:
                meta["license"] = _xml_text(elem)[:200] or _xml_attr(elem, "xlink:href")
    meta["authors"] = list(dict.fromkeys(meta["authors"]))

    paragraphs = []
    tracker = _SectionTracker()
    counter = [0]

    def flush(elem, section, role, ids_ok=True):
        text = _xml_text(elem)
        if len(text) < 24:
            return
        pid = None
        for name in ("id", "xml:id", "rid"):
            got = _xml_attr(elem, name)
            if got:
                pid = str(got).strip()
                break
        origin = "source" if pid else "synthesized"
        counter[0] += 1
        if not pid:
            pid = f"x{counter[0]:04d}"
        refs = []
        markup = set()
        for child in elem.iter():
            tag = _strip_ns(child.tag)
            if tag in ("xref", "ext-link"):
                rid = _xml_attr(child, "rid") or _xml_text(child)
                if rid:
                    refs.append(str(rid))
            elif tag not in ("p", "sec", "title", "article", "body", "abstract",
                             "fig", "table-wrap", "caption", "label", "sub", "sup",
                             "italic", "bold", "roman", "sc", "named-content"):
                markup.add(tag)
            elif tag in ("sub", "sup"):
                markup.add(tag)
        paragraphs.append({
            "paragraph_id": pid,
            "paragraph_id_origin": origin,
            "text": text,
            "section": section,
            "role": role,
            "jats_refs": refs,
            "markup": sorted(markup),
            "scope": {},
        })

    def walk(elem, section, role="body"):
        tag = _strip_ns(elem.tag)
        if tag == "sec":
            title = None
            for child in elem:
                if _strip_ns(child.tag) == "title":
                    title = _xml_text(child)
                    break
            tracker.enter(title or section or "section")
            for child in elem:
                if _strip_ns(child.tag) == "title":
                    continue
                walk(child, tracker.path, role)
            tracker.leave()
            return
        if tag in ("p",):
            flush(elem, section or tracker.path, role)
            return
        if tag in ("abstract",):
            for child in elem:
                walk(child, section or "Abstract", "abstract")
            return
        if tag in ("article-title", "title", "label", "contrib", "aff", "author-notes"):
            return
        if tag in ("caption",):
            flush(elem, section or tracker.path, "caption")
            return
        if tag == "disp-quote":
            flush(elem, section or tracker.path, "quote")
            return
        for child in elem:
            walk(child, section or tracker.path, role)

    body = None
    for elem in root.iter():
        if _strip_ns(elem.tag) in ("body", "article", "document", "TEI"):
            body = elem
            break
    if body is None:
        body = root
    for child in list(body):
        walk(child, None)
    if not paragraphs:
        # last resort: any element that has a text body
        for elem in root.iter():
            flush(elem, None, "body")
    return paragraphs, meta


# --------------------------------------------------------------------------- #
# markdown / plain text walker
# --------------------------------------------------------------------------- #

FRONT_MATTER_KEYS = {
    "title": "title", "doi": "doi", "authors": "authors", "author": "authors",
    "license": "license", "licence": "license", "journal": "journal",
    "year": "year", "date": "date",
}


def parse_markdown(path: str, text: str):
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    meta = {"title": None, "authors": [], "doi": None, "license": None}
    i = 0
    n = len(lines)

    # YAML front matter
    if i < n and lines[i].strip() in ("---", "+++"):
        fence = lines[i].strip()
        j = i + 1
        while j < n and lines[j].strip() != fence:
            raw = lines[j]
            if ":" in raw:
                key, _, val = raw.partition(":")
                key = key.strip().lower()
                val = val.strip().strip('"').strip("'")
                if key in FRONT_MATTER_KEYS and val:
                    slot = FRONT_MATTER_KEYS[key]
                    if slot == "authors":
                        meta["authors"] = _authors_of(val)
                    elif meta.get(slot) is None:
                        meta[slot] = val
            j += 1
        i = j + 1

    paragraphs = []
    section_stack = []
    buf = []
    buf_anchor = None
    counter = [0]

    def flush(role="body"):
        nonlocal buf, buf_anchor, i
        if not buf:
            return
        raw = " ".join(buf).strip()
        buf = []
        text_body = normalise_ws(raw)
        anchor = buf_anchor
        buf_anchor = None
        if len(text_body) < 24:
            return
        if anchor is None:
            for pattern in ANCHOR_RES:
                match = pattern.match(text_body)
                if match:
                    anchor = match.group("id")
                    text_body = normalise_ws(text_body[match.end():])
                    break
        counter[0] += 1
        origin = "source" if anchor else "synthesized"
        paragraphs.append({
            "paragraph_id": anchor or f"p{counter[0]:04d}",
            "paragraph_id_origin": origin,
            "text": text_body,
            "section": " > ".join(section_stack) if section_stack else None,
            "role": role,
            "jats_refs": [],
            "markup": [],
            "scope": {},
        })

    while i < n:
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("#"):
            flush()
            level = len(stripped) - len(stripped.lstrip("#"))
            title = stripped[level:].strip()
            title = re.sub(r"\s*\{#[^}]*\}\s*$", "", title).strip()
            if title:
                del section_stack[level - 1:]
                section_stack.append(title)
                if meta["title"] is None and level == 1:
                    meta["title"] = title
            i += 1
            continue
        if stripped.startswith("<!--"):
            i += 1
            continue
        if not stripped:
            flush()
            i += 1
            continue
        # explicit anchor on its own line
        for pattern in ANCHOR_RES:
            match = pattern.match(stripped)
            if match and len(stripped) - match.end() < 24:
                flush()
                buf_anchor = match.group("id")
                break
        else:
            if stripped.startswith(("- ", "* ", "|", ">", "```")):
                if buf:
                    flush()
                # keep table/list rows as their own blocks only when they carry prose
                if not stripped.startswith("|"):
                    buf.append(stripped.lstrip("-* >"))
            else:
                buf.append(stripped)
        i += 1
    flush()
    return paragraphs, meta


# --------------------------------------------------------------------------- #
# source assembly
# --------------------------------------------------------------------------- #

def _scope_key(para, file_meta, file_id):
    scope = para.pop("scope", {}) or {}
    explicit = scope.get("doi") or scope.get("source_id") or scope.get("paper_id")
    if explicit:
        return ("doi", str(explicit).strip().lower()), scope
    if file_meta.get("doi"):
        return ("doi", str(file_meta["doi"]).strip().lower()), scope
    if scope.get("title") and len(scope["title"]) > 8:
        return ("title", normalise_ws(scope["title"]).lower()[:120]), scope
    if file_meta.get("title") and len(file_meta["title"]) > 8:
        return ("title", normalise_ws(file_meta["title"]).lower()[:120]), scope
    return ("file", file_id), scope


def build(entries, *, manifest=None, log=None):
    """Turn parsed files into sources + paragraphs.

    ``entries`` is a list of dicts: {path, kind, paragraphs, meta}.
    Paragraphs are grouped by scope, then deduplicated by (source, paragraph_id)
    keeping the longest text, so an index file and a full-text file that carry
    the same paragraph are one paragraph seen twice, not two paragraphs.
    """
    log = log or (lambda *a, **k: None)
    manifest = manifest or {}

    groups = {}
    order_counter = 0
    for entry in entries:
        file_id = os.path.basename(entry["path"])
        for para in entry["paragraphs"]:
            key, scope = _scope_key(para, entry["meta"], file_id)
            groups.setdefault(key, {"scope": scope, "meta": dict(entry["meta"]),
                                    "files": [], "paras": []})
            group = groups[key]
            group["files"].append(file_id)
            para["_file"] = file_id
            group["paras"].append(para)

    sources, paragraphs = [], []
    for key, group in sorted(groups.items(), key=lambda kv: (min(p["_file"] for p in kv[1]["paras"]), str(kv[0]))):
        meta = group["meta"]
        scope = group["scope"]
        canonical = manifest.get(key[1]) if key[0] == "doi" else None
        doi = canonical.get("doi") if canonical else (
            scope.get("doi") or scope.get("source_id") or meta.get("doi"))
        title = (canonical or {}).get("title") or scope.get("title") or meta.get("title")
        authors = (canonical or {}).get("authors") or meta.get("authors") or []
        license_ = (canonical or {}).get("license") or meta.get("license")
        sha = (canonical or {}).get("source_hash") or meta.get("sha256")
        sid_basis = str(doi or title or key[1])
        source_id = "src-" + sha1(sid_basis.lower())[:10]
        if canonical and canonical.get("source_id"):
            source_id = canonical["source_id"]
        source = make_source(
            source_id, doi=doi, title=title, authors=authors, license=license_, sha=sha,
            origin="manifest" if canonical else ("file-metadata" if (meta.get("doi") or meta.get("title")) else "file"),
            extra={"scope_key": f"{key[0]}:{key[1]}", "group_files": sorted(set(group["files"]))},
        )
        source["origin_files"] = sorted(set(group["files"]))

        seen_ids, deduped = {}, []
        for para in group["paras"]:
            pid = para["paragraph_id"]
            if pid in seen_ids:
                prior = seen_ids[pid]
                prior["seen"] = list(dict.fromkeys(
                    (prior.get("seen") or [prior["_file"]]) + [para["_file"]]))
                if len(para["text"]) > len(prior["text"]):
                    prior["text"] = para["text"]
                    prior["char_length"] = len(para["text"])
                continue
            para["seen"] = [para["_file"]]
            seen_ids[pid] = para
            deduped.append(para)

        for idx, para in enumerate(deduped):
            order_counter += 1
            record = make_paragraph(
                source_id, para["paragraph_id"], para["text"],
                origin=para.get("paragraph_id_origin", "source"),
                section=para.get("section"), order=order_counter,
                file=para["_file"], seen_in=para.get("seen") or [para["_file"]],
                refs=para.get("jats_refs"), markup=para.get("markup"),
                role=para.get("role", "body"),
            )
            paragraphs.append(record)
        source["paragraph_count"] = len(deduped)
        sources.append(source)

    sources.sort(key=lambda s: (s["origin_files"][0] if s["origin_files"] else "", s["source_id"]))
    return sources, paragraphs


# --------------------------------------------------------------------------- #
# case + manifest loading
# --------------------------------------------------------------------------- #

def load_manifest(path):
    """Corpus manifest -> {(kind, key): metadata}. Never invented: only copied."""
    if not path or not os.path.exists(path):
        return {}
    try:
        data = json.loads(read_text(path))
    except (ValueError, OSError):
        return {}

    records = []

    def collect(node, depth=0):
        if depth > 6:
            return
        if isinstance(node, list):
            for item in node:
                collect(item, depth + 1)
        elif isinstance(node, dict):
            looks_like_paper = any(k in node for k in ("doi", "DOI", "title", "authors"))
            if looks_like_paper:
                records.append(node)
            for val in node.values():
                if isinstance(val, (list, dict)):
                    collect(val, depth + 1)

    collect(data)
    out = {}
    for rec in records:
        doi = rec.get("doi") or rec.get("DOI")
        title = rec.get("title")
        authors = _authors_of(rec.get("authors") or rec.get("author") or rec.get("contributors"))
        license_ = rec.get("license") or rec.get("licence") or rec.get("license_type")
        sha = rec.get("source_hash") or rec.get("sha256") or rec.get("hash") or rec.get("content_hash")
        sid = rec.get("source_id") or rec.get("id") or rec.get("paper_id")
        entry = {"doi": doi, "title": title, "authors": authors, "license": license_,
                 "source_hash": sha, "source_id": sid if isinstance(sid, str) else None}
        if doi:
            out[("doi", str(doi).strip().lower())] = entry
        if title:
            out[("title", normalise_ws(str(title)).lower()[:120])] = entry
        if sid:
            out[("doi", str(sid).strip().lower())] = entry
    return out


def _resolve_paths(input_dir, case):
    """Discover the material files for a case."""
    found = []
    wanted = []
    for key in ("inputs", "input", "materials", "files", "documents"):
        val = case.get(key) if isinstance(case, dict) else None
        if isinstance(val, list):
            wanted.extend(v for v in val if isinstance(v, str))
        elif isinstance(val, str):
            wanted.append(val)

    def resolve(raw):
        raw = raw.strip()
        if not raw:
            return None
        candidates = [
            os.path.join(input_dir, raw),
            os.path.join(input_dir, raw.replace("\\", "/")),
            os.path.join(input_dir, os.path.basename(raw.replace("\\", "/"))),
            os.path.abspath(raw),
        ]
        for cand in candidates:
            if os.path.isfile(cand):
                return os.path.normpath(cand)
        return None

    for raw in wanted:
        got = resolve(raw)
        if got and got not in found:
            found.append(got)

    if not found:
        for dirpath, _dirnames, filenames in os.walk(input_dir):
            for name in sorted(filenames):
                low = name.lower()
                if low in ("case.json", "task.md", "readme.md"):
                    continue
                if low.rsplit(".", 1)[-1] in ("json", "jsonl", "xml", "md", "txt", "csv", "pdf"):
                    path = os.path.normpath(os.path.join(dirpath, name))
                    if path not in found:
                        found.append(path)
    return found


def load_case(input_path):
    """Load case.json (a file or the directory holding it)."""
    case, task, base = {}, "", os.path.dirname(os.path.abspath(input_path))
    path = os.path.abspath(input_path)
    if os.path.isdir(path):
        base = path
        cpath = os.path.join(path, "case.json")
    else:
        base = os.path.dirname(path)
        cpath = path if os.path.basename(path).lower() == "case.json" else path
    if os.path.isfile(cpath):
        try:
            case = json.loads(read_text(cpath))
        except (ValueError, OSError):
            case = {}
        if not isinstance(case, dict):
            case = {"inputs": case if isinstance(case, list) else []}
    tpath = os.path.join(base, "task.md")
    if os.path.isfile(tpath):
        task = read_text(tpath)
    if not case:
        alt = os.path.join(base, "task.md")
        if os.path.isfile(alt):
            task = read_text(alt)
    return case, task, base, cpath if os.path.isfile(cpath) else None


def ingest(input_path, *, log=None):
    """Full ingest: case -> sources, paragraphs, task text, declared contract."""
    log = log or (lambda *a, **k: None)
    case, task, base, case_path = load_case(input_path)
    log(f"case file: {case_path or '(none)'}")
    log(f"task.md chars: {len(task)}")

    files = []
    if case_path:
        files.append(case_path)
    files.extend(_resolve_paths(base, case))
    for extra in ("case.json", "task.md"):
        cand = os.path.join(base, extra)
        if os.path.isfile(cand) and cand not in files:
            files.append(os.path.normpath(cand))

    manifest_path = None
    for cand in files:
        if os.path.basename(cand).lower().endswith("manifest.json"):
            manifest_path = cand
            break
    if manifest_path is None:
        for dirpath, _dn, filenames in os.walk(base):
            for name in filenames:
                if name.lower().endswith("manifest.json"):
                    manifest_path = os.path.normpath(os.path.join(dirpath, name))
                    break
            if manifest_path:
                break
    manifest = load_manifest(manifest_path) if manifest_path else {}
    log(f"manifest: {manifest_path or '(none)'} -> {len(manifest)} entries")

    entries, problems = [], []
    for path in files:
        name = os.path.basename(path)
        if name.lower() in ("case.json", "task.md") or name.lower().endswith("manifest.json"):
            continue
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        data = None
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError as exc:
            problems.append({"file": name, "problem": "unreadable", "detail": str(exc)})
            continue
        if len(data) > 12 * 1024 * 1024:
            problems.append({"file": name, "problem": "too_large",
                             "detail": f"{len(data)} bytes; skipped"})
            continue
        parsed = None
        meta = {"title": None, "authors": [], "doi": None, "license": None,
                "sha256": sha256_bytes(data)}
        if ext == "json":
            try:
                doc = json.loads(read_text(path))
            except ValueError as exc:
                problems.append({"file": name, "problem": "json_parse_failed", "detail": str(exc)})
                continue
            walker = _JsonWalker()
            walker.walk(doc)
            for hint in walker.scope_hints[:1]:
                for slot in ("title", "authors", "doi", "license"):
                    if hint.get(slot):
                        meta[slot] = hint[slot]
            parsed = walker.paragraphs
        elif ext == "jsonl":
            parsed = []
            for line_no, line in enumerate(read_text(path).splitlines(), 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    problems.append({"file": f"{name}:{line_no}", "problem": "jsonl_line_failed"})
                    continue
                walker = _JsonWalker()
                walker.walk(rec)
                parsed.extend(walker.paragraphs)
                for hint in walker.scope_hints[:1]:
                    for slot in ("title", "authors", "doi", "license"):
                        if hint.get(slot) and not meta[slot]:
                            meta[slot] = hint[slot]
        elif ext == "xml":
            parsed, xml_meta = parse_jats(path, data)
            if parsed is None:
                problems.append({"file": name, "problem": "xml_parse_failed",
                                 "detail": "no recoverable root element"})
                continue
            for slot in ("title", "authors", "doi", "license"):
                if xml_meta and xml_meta.get(slot):
                    meta[slot] = xml_meta[slot]
        elif ext in ("md", "markdown", "txt", "text"):
            parsed, md_meta = parse_markdown(path, read_text(path))
            for slot in ("title", "authors", "doi", "license"):
                if md_meta.get(slot):
                    meta[slot] = md_meta[slot]
        elif ext == "csv":
            parsed = _parse_csv(path)
        elif ext == "pdf":
            parsed, pdf_meta = _parse_pdf(path)
            if parsed is None:
                problems.append({"file": name, "problem": "pdf_unparsed",
                                 "detail": "no PDF text engine available or no text layer"})
                continue
            meta.update(pdf_meta or {})
        else:
            problems.append({"file": name, "problem": "unsupported_format", "detail": ext})
            continue
        if not parsed:
            problems.append({"file": name, "problem": "no_paragraphs_found"})
            continue
        log(f"read {name}: {len(parsed)} paragraph candidates")
        entries.append({"path": path, "kind": ext, "paragraphs": parsed, "meta": meta})

    sources, paragraphs = build(entries, manifest=manifest, log=log)
    return {
        "case": case,
        "task": task,
        "base_dir": base,
        "case_path": case_path,
        "manifest_path": manifest_path,
        "sources": sources,
        "paragraphs": paragraphs,
        "problems": problems,
        "files_read": [os.path.basename(e["path"]) for e in entries],
    }


def _parse_csv(path):
    import csv
    parsed = []
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
    except OSError:
        return []
    for idx, row in enumerate(rows, 1):
        lowered = {str(k).lower(): v for k, v in row.items() if k}
        text = None
        for key in TEXT_KEYS:
            if key in lowered and isinstance(lowered[key], str) and len(lowered[key]) >= 24:
                text = lowered[key]
                break
        if not text:
            continue
        pid = None
        for key in ID_KEYS:
            if key in lowered and lowered[key]:
                pid = str(lowered[key])[:120]
                break
        parsed.append({"paragraph_id": pid or f"c{idx:04d}",
                       "paragraph_id_origin": "source" if pid else "synthesized",
                       "text": normalise_ws(text), "section": lowered.get("section"),
                       "role": "body", "jats_refs": [], "markup": [], "scope": {}})
    return parsed


def _parse_pdf(path):
    """Optional: only if a PDF text engine is importable. Honest failure otherwise."""
    try:
        import fitz  # PyMuPDF
    except Exception:
        try:
            import pymupdf as fitz
        except Exception:
            return None, None
    try:
        doc = fitz.open(path)
    except Exception:
        return None, None
    meta = {"title": (doc.metadata or {}).get("title"), "authors": [], "doi": None,
            "license": None}
    parsed = []
    for page_no in range(doc.page_count):
        text = doc.load_page(page_no).get_text("text") or ""
        blocks = [normalise_ws(b) for b in re.split(r"\n\s*\n", text)]
        for bidx, block in enumerate(blocks, 1):
            if len(block) < 24:
                continue
            # A PDF page number is a real page. The skill labels it as such and
            # never calls it a JATS paragraph id.
            parsed.append({"paragraph_id": f"pdf{page_no + 1:03d}-b{bidx:03d}",
                           "paragraph_id_origin": "synthesized",
                           "text": block, "section": None, "role": "body",
                           "jats_refs": [], "markup": ["pdf"],
                           "scope": {"_pdf_page": page_no + 1}})
    doc.close()
    if not parsed:
        return None, None
    return parsed, meta

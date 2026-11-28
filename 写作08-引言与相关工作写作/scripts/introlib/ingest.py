"""Read a case directory into documents, blocks and a material ledger.

The one rule this module enforces: **a case never succeeds on material it was not
given.**  A declared file that cannot be found is recorded as a gap and the run
ends ``failed``; it is not a licence to read whatever else is lying next to the
case.  The directory fallback only runs when the case declares no material at
all, and even then ``task.md`` / ``case.json`` / ``README.md`` /
``instructions.md`` are never treated as the paper, because a skill that writes
an introduction to its own instructions has produced a confident wrong answer.

What "the paper" means here is decided from the files, not from their labels:

* an explicitly declared primary material wins;
* otherwise the longest prose document is the paper and the rest are related
  material, ranked by prose length;
* a bibliography (``.bib``/``.ris``/``.enw``, or a file whose name says
  references/bibliography) is a *library*, not a paper, and is parsed as records
  instead of prose.
"""

from __future__ import annotations

import json
import os
import re
import zipfile
from pathlib import Path

from . import textutil as T

#: files that describe the *task*, never the paper
INSTRUCTION_NAMES = {
    "task.md", "task.txt", "case.json", "readme.md", "readme.txt",
    "instructions.md", "instruction.md", "prompt.md", "prompt.txt",
}

#: case.json keys that carry instructions rather than material
INSTRUCTION_KEYS = {
    "task", "tasks", "instruction", "instructions", "prompt", "prompts",
    "description", "goal", "objective", "requirements", "requirement",
    "rubric", "notes", "hint", "hints", "output_contract", "output",
    "expected_output", "expected_outputs", "evaluation", "grading",
}

TEXT_EXTS = {".md", ".markdown", ".txt", ".tex", ".rst", ".text", ".log"}
BIB_EXTS = {".bib", ".ris", ".enw", ".nbib"}
STRUCTURED_EXTS = {".docx", ".html", ".htm", ".xml", ".json", ".csv", ".tsv"}

CASE_ID_KEYS = ("case_id", "caseId", "id", "case", "name", "case_name")
MEDIA_KEYS = ("document", "documents", "material", "materials", "file", "files",
              "input", "inputs", "source", "sources", "manuscript", "paper",
              "primary", "primary_material", "primaryMaterial", "related",
              "related_work", "references_docs", "corpus", "attachments")
BIB_KEYS = ("bibliography", "bibliographies", "references", "reference_list",
            "refs", "library", "bib")


class Block(object):
    """One paragraph-like unit with a character span into its document."""

    __slots__ = ("id", "doc_id", "kind", "text", "start", "end", "page",
                 "order", "section", "section_role", "level")

    def __init__(self, id, doc_id, kind, text, start, end, page=None, order=0,
                 section="", section_role="", level=0):
        self.id = id
        self.doc_id = doc_id
        self.kind = kind          # heading | para | caption | ref | list_item
        self.text = text
        self.start = start
        self.end = end
        self.page = page
        self.order = order
        self.section = section
        self.section_role = section_role
        self.level = level

    def to_dict(self):
        return {
            "id": self.id, "doc_id": self.doc_id, "kind": self.kind,
            "order": self.order, "start": self.start, "end": self.end,
            "page": self.page, "section": self.section,
            "section_role": self.section_role,
            "chars": len(self.text), "text": self.text,
        }

    def __repr__(self):
        return "<Block %s %s %d chars>" % (self.id, self.kind, len(self.text))


class Doc(object):
    """A loaded file: its text, its blocks, and how it was read."""

    def __init__(self, doc_id, path, role="other"):
        self.doc_id = doc_id
        self.path = Path(path) if path else None
        self.role = role
        self.text = ""
        self.blocks = []
        self.language = "en"
        self.meta = {}
        self.diagnostics = {}
        self.source_format = ""
        self.notes = []

    @property
    def name(self):
        return self.path.name if self.path else self.doc_id

    def prose_blocks(self):
        return [b for b in self.blocks if b.kind in ("para", "list_item")]

    def block_by_id(self, block_id):
        for b in self.blocks:
            if b.id == block_id:
                return b
        return None

    def quote(self, block_id, start=None, end=None):
        """Exact source slice for a block (-relative or absolute character span)."""
        block = self.block_by_id(block_id)
        if block is None:
            return ""
        if start is None:
            return block.text
        return block.text[start:end if end is not None else None]

    def to_dict(self):
        return {
            "doc_id": self.doc_id, "path": str(self.path) if self.path else "",
            "name": self.name, "role": self.role,
            "source_format": self.source_format, "language": self.language,
            "chars": len(self.text), "blocks": len(self.blocks),
            "meta": self.meta, "diagnostics": self.diagnostics,
            "notes": self.notes,
        }


class Case(object):
    """The resolved input: task text, contract, documents and material gaps."""

    def __init__(self, root):
        self.root = Path(root)
        self.case_path = None
        self.case = {}
        self.case_id = ""
        self.task_text = ""
        self.docs = []
        self.bibliography_paths = []
        self.output_contract = {}
        self.declared = []          # declared-but-unresolved material paths
        self.gaps = []              # material gaps, honest and named
        self.notes = []
        self.language_hint = ""

    # -- convenience -------------------------------------------------------
    def doc(self, doc_id):
        for d in self.docs:
            if d.doc_id == doc_id:
                return d
        return None

    def role_docs(self, role):
        return [d for d in self.docs if d.role == role]

    @property
    def primary(self):
        docs = self.role_docs("primary")
        return docs[0] if docs else None

    @property
    def related(self):
        return self.role_docs("related")

    def all_blocks(self):
        for d in self.docs:
            for b in d.blocks:
                yield d, b

    def find_block(self, doc_id, block_id):
        d = self.doc(doc_id)
        if d is None:
            return None, None
        return d, d.block_by_id(block_id)

    def to_dict(self):
        return {
            "root": str(self.root),
            "case_path": str(self.case_path) if self.case_path else "",
            "case_id": self.case_id,
            "task_chars": len(self.task_text),
            "task_excerpt": T_split_excerpt(self.task_text, 400),
            "output_contract": self.output_contract,
            "language_hint": self.language_hint,
            "docs": [d.to_dict() for d in self.docs],
            "declared_unresolved": self.declared,
            "material_gaps": self.gaps,
            "notes": self.notes,
        }


def T_split_excerpt(text, limit=400):
    text = re.sub(r"\s+", " ", (text or "").strip())
    return text[:limit] + ("..." if len(text) > limit else "")


# ------------------------------------------------------------------ blocks ---

def _block_id(doc_id, idx):
    return "%s:b%04d" % (doc_id, idx)


def _append_block(doc, kind, text, parts):
    text = text.strip()
    if not text:
        return
    if parts:
        parts.append("\n\n")
    start = sum(len(p) for p in parts)
    parts.append(text)
    end = start + len(text)
    idx = len(doc.blocks)
    doc.blocks.append(Block(_block_id(doc.doc_id, idx), doc.doc_id, kind, text,
                            start, end, order=idx))


HEADING_MD_RE = re.compile(r"^(#{1,6})\s*(\S.*)$")
HEADING_NUM_RE = re.compile(
    r"^\s*(\d{1,2}(?:\.\d{1,2}){0,2})\.?\s+([A-Z\u4e00-\u9fff][^。]{0,80})$")
HEADING_ZH_RE = re.compile(
    r"^\s*(?:第[一二三四五六七八九十]+[章节部分]|[一二三四五六七八九十]+[、.．])\s*(\S.{0,40})$")
HEADING_BARE_RE = re.compile(
    r"^\s*(abstract|introduction|related works?|background|references|"
    r"bibliography|conclusions?|discussion|methods?|experiments?|results?|"
    r"appendix|appendices|摘要|引言|前言|绪论|相关工作|相关研究|研究现状|"
    r"参考文献|结论|总结|讨论|方法|实验|结果|附录)\s*[:：]?\s*$", re.IGNORECASE)


def _is_heading_line(line):
    """Heuristic heading test for one raw line (before block assembly)."""
    s = line.strip()
    if not s or len(s) > 90:
        return False
    if HEADING_MD_RE.match(s) or HEADING_BARE_RE.match(s):
        return True
    m = HEADING_NUM_RE.match(s)
    if m:
        title = m.group(2).strip()
        digits = len(re.findall(r"\d", title))
        letters = len(re.findall(r"[A-Za-z\u4e00-\u9fff]", title))
        if letters >= 3 and digits <= letters * 0.5 and title.count(",") <= 1:
            return True
    if HEADING_ZH_RE.match(s):
        return True
    return False


def _split_markdown(text):
    """Yield (kind, text) pairs from markdown-ish text."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    cur = []
    for raw in text.split("\n"):
        line = raw.rstrip()
        if not line.strip():
            if cur:
                yield ("para", " ".join(x.strip() for x in cur if x.strip()))
                cur = []
            continue
        m = HEADING_MD_RE.match(line.strip())
        if m:
            if cur:
                yield ("para", " ".join(x.strip() for x in cur if x.strip()))
                cur = []
            yield ("heading", m.group(2).strip())
            continue
        if _is_heading_line(line) and (not cur or len(" ".join(cur)) < 120):
            if cur:
                yield ("para", " ".join(x.strip() for x in cur if x.strip()))
                cur = []
            yield ("heading", line.strip())
            continue
        if re.match(r"^\s*(?:[-*+]|\d+[.)])\s+\S", line):
            if cur:
                yield ("para", " ".join(x.strip() for x in cur if x.strip()))
                cur = []
            yield ("list_item", re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", line).strip())
            continue
        cur.append(line)
    if cur:
        yield ("para", " ".join(x.strip() for x in cur if x.strip()))


def _split_pdf(text):
    text = _clean_pdf_text(text).replace("\r\n", "\n").replace("\r", "\n")
    for chunk in re.split(r"\n\s*\n", text):
        chunk = re.sub(r"[ \t]+", " ", chunk).strip()
        if not chunk:
            continue
        if _looks_like_debris(chunk):
            continue
        if _is_heading_line(chunk) and len(chunk) <= 90:
            yield ("heading", chunk)
        else:
            yield ("para", chunk)


#: ligature glyphs whose fonts ship no ToUnicode map; the codes below are what
#: Word/LaTeX exports actually produce (`speci\x02c` -> `specific`).
LIGATURE_CODES = {"\x01": "ff", "\x02": "fi", "\x03": "fl", "\x04": "ffi",
                  "\x05": "ffl", "\x06": "st"}
UNICODE_LIGATURES = {u"\ufb00": "ff", u"\ufb01": "fi", u"\ufb02": "fl",
                     u"\ufb03": "ffi", u"\ufb04": "ffl", u"\ufb05": "st",
                     u"\ufb06": "st"}


def _clean_pdf_text(text):
    """Repair ligatures and drop control bytes that no reader can render."""
    if not text:
        return ""
    for code, replacement in LIGATURE_CODES.items():
        text = text.replace(code, replacement)
    for glyph, replacement in UNICODE_LIGATURES.items():
        text = text.replace(glyph, replacement)
    text = re.sub(u"[\x00\x07\x08\x0b\x0c\x0e-\x1f]", "", text)
    text = text.replace("\x96", "-").replace("\x97", "-")
    return text


def _looks_like_debris(chunk):
    """True for equation/table debris: mostly symbols, almost no words."""
    body = re.sub(r"\s+", "", chunk)
    if len(body) < 8:
        return False
    letters = len(re.findall(u"[A-Za-z\u4e00-\u9fff]", body))
    return letters / float(len(body)) < 0.45


def _split_tex(text):
    """LaTeX -> blocks, keeping the heading structure.

    ``latex_to_text`` collapses whitespace, so it has to run *after* the document is
    cut into blocks: applying it first turns the whole paper into one line and every
    heading disappears with it.
    """
    text = re.sub(r"(?<!\\)%.*$", "", text, flags=re.M)
    text = re.sub(r"\\begin\{abstract\}", "\n\n## Abstract\n\n", text)
    text = re.sub(r"\\end\{abstract\}", "\n\n", text)
    text = re.sub(r"\\(?:begin|end)\{(?:document)\}", "", text)
    text = re.sub(r"\\title\{([^{}]*)\}", lambda m: "\n\n# " + m.group(1) + "\n\n", text)
    text = re.sub(r"\\section\*?\{([^{}]*)\}",
                  lambda m: "\n\n# " + m.group(1) + "\n\n", text)
    text = re.sub(r"\\subsection\*?\{([^{}]*)\}",
                  lambda m: "\n\n## " + m.group(1) + "\n\n", text)
    text = re.sub(r"\\subsubsection\*?\{([^{}]*)\}",
                  lambda m: "\n\n### " + m.group(1) + "\n\n", text)
    text = re.sub(r"\\paragraph\*?\{([^{}]*)\}",
                  lambda m: "\n\n#### " + m.group(1) + "\n\n", text)
    text = re.sub(r"\\(?:cite|citep|citet|ref|label|footnote|thanks)\*?\{[^{}]*\}", " ", text)
    text = re.sub(r"\\begin\{(?:itemize|enumerate)\}", "\n", text)
    text = re.sub(r"\\end\{(?:itemize|enumerate)\}", "\n", text)
    text = re.sub(r"\\item\s+", "\n- ", text)
    for kind, chunk in _split_markdown(text):
        rendered = T.latex_to_text(chunk).strip()
        if rendered:
            yield (kind, rendered)


def _split_docx(path):
    try:
        with zipfile.ZipFile(path) as zf:
            xml = zf.read("word/document.xml").decode("utf-8", "replace")
    except Exception as exc:                     # noqa: BLE001 - reported, not raised
        raise PDFReadError("docx unreadable: %s" % exc)
    xml = re.sub(r"</w:p>", "\n\n", xml)
    xml = re.sub(r"<w:tab[^>]*/>", " ", xml)
    xml = re.sub(r"<[^>]+>", "", xml)
    text = (xml.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
               .replace("&quot;", '"').replace("&apos;", "'"))
    for line in _split_markdown(text):
        yield line


def _split_html(text):
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text)
    text = re.sub(r"(?i)</(p|div|h[1-6]|li|tr)>", "\n\n", text)
    text = re.sub(r"(?i)<h[1-6][^>]*>", "\n\n### ", text)
    text = re.sub(r"<[^>]+>", "", text)
    for line in _split_markdown(text):
        yield line


class PDFReadError(Exception):
    pass


def _flatten_json_prose(obj, path=""):
    """Yield (label, text) for prose strings in a JSON case, skipping instructions."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            kl = str(key).strip().lower()
            if kl in INSTRUCTION_KEYS:
                continue
            for item in _flatten_json_prose(value, key):
                yield item
    elif isinstance(obj, list):
        for value in obj:
            for item in _flatten_json_prose(value, path):
                yield item
    elif isinstance(obj, str):
        if len(obj.strip()) >= 40:
            yield (path, obj)


# --------------------------------------------------------------- loaders ---

def _load_pdf(path):
    from . import pdftext
    text, diag = pdftext.extract(path)
    for tool in ("pdftotext", "mutool"):
        try:
            external = pdftext.run_external(tool, path)
        except Exception:                        # noqa: BLE001
            external = ""
        if external and len(external) > len(text) * 0.95:
            diag["external_tool"] = tool
            text = external
            break
    return text, diag, "pdf"


def load_document(path, doc_id, role="other"):
    """Read one file into a :class:`Doc`.  Raises nothing: failures are recorded."""
    path = Path(path)
    doc = Doc(doc_id, path, role)
    ext = path.suffix.lower()
    try:
        if ext == ".pdf":
            text, diag, fmt = _load_pdf(path)
            doc.diagnostics = diag or {}
            doc.source_format = fmt
            pieces = list(_split_pdf(text))
        elif ext == ".docx":
            pieces = list(_split_docx(path))
            doc.source_format = "docx"
        elif ext in (".html", ".htm", ".xml"):
            raw = T.read_str(path)
            pieces = list(_split_html(raw))
            doc.source_format = "html"
        elif ext == ".tex":
            raw = T.read_str(path)
            pieces = list(_split_tex(raw))
            doc.source_format = "latex"
        elif ext == ".json":
            raw = T.read_str(path)
            try:
                payload = json.loads(raw)
            except ValueError:
                pieces = list(_split_markdown(raw))
                doc.source_format = "text"
            else:
                pieces = []
                for label, value in _flatten_json_prose(payload):
                    # prose carried inside the JSON keeps whatever structure it has:
                    # a whole paper stored in one string still has headings
                    for kind, text in _split_markdown(value.strip()):
                        pieces.append((kind, text))
                doc.source_format = "json"
        elif ext in (".csv", ".tsv"):
            raw = T.read_str(path)
            pieces = [("para", line.strip()) for line in raw.splitlines() if len(line.strip()) > 40]
            doc.source_format = "table"
        else:
            raw = T.read_str(path)
            pieces = list(_split_markdown(raw))
            doc.source_format = "text" if ext in TEXT_EXTS else (ext.lstrip(".") or "text")
    except Exception as exc:                     # noqa: BLE001 - honest failure
        doc.diagnostics = {"error": "%s: %s" % (type(exc).__name__, exc)}
        doc.notes.append("unreadable: %s" % exc)
        doc.source_format = ext.lstrip(".") or "unknown"
        pieces = []

    parts = []
    for kind, text in pieces:
        _append_block(doc, kind, text, parts)
    doc.text = "".join(parts)
    doc.language = _language_of(doc.text)
    return doc


def _language_of(text):
    cjk = len(re.findall(u"[\u3400-\u4dbf\u4e00-\u9fff]", text or ""))
    latin = len(re.findall(r"[A-Za-z]", text or ""))
    if cjk == 0 and latin == 0:
        return ""
    if cjk >= 40 and cjk >= latin * 0.25:
        return "zh"
    return "en"


# ------------------------------------------------------------- resolution ---

def _find_case_file(root):
    if root.is_file():
        return root
    for name in ("case.json", "case.JSON", "case.Json"):
        candidate = root / name
        if candidate.is_file():
            return candidate
    return None


def _looks_instructional(path):
    return path.name.lower() in INSTRUCTION_NAMES


def _readable_material(path):
    ext = path.suffix.lower()
    if ext in BIB_EXTS:
        return True
    if ext == ".pdf":
        return True
    if ext in TEXT_EXTS or ext in STRUCTURED_EXTS:
        return True
    return False


def _is_bibliography(path):
    if path.suffix.lower() in BIB_EXTS:
        return True
    stem = path.stem.lower()
    return bool(re.search(r"(bibliograph|references?_list|^refs?$|citation)", stem))


def _collect_declared(node, out):
    """Walk a case value and collect every string that looks like a relative path."""
    if isinstance(node, dict):
        for value in node.values():
            _collect_declared(value, out)
    elif isinstance(node, list):
        for value in node:
            _collect_declared(value, out)
    elif isinstance(node, str):
        value = node.strip()
        if not value or len(value) > 400:
            return
        if re.search(r"[\\/]", value) and not value.startswith(("http://", "https://")):
            out.append(value)
        elif re.match(r"^[\w.\- ]+\.(pdf|md|txt|docx|tex|json|bib|ris|csv)$", value, re.I):
            out.append(value)


def _resolve_path(root, raw, case_dir):
    raw = raw.strip().strip('"').strip("'")
    candidates = []
    for base in (case_dir, root):
        candidates.append(base / raw)
        candidates.append(base / raw.replace("\\", "/"))
        try:
            candidates.append(base / Path(raw))
        except (OSError, ValueError):
            pass
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    if os.sep != "/" and "/" in raw:
        alt = raw.replace("/", os.sep)
        for base in (case_dir, root):
            candidate = base / alt
            if candidate.is_file():
                return candidate
    return None


def resolve_case(input_path):
    """Resolve an input path into a :class:`Case`."""
    root = Path(input_path)
    case = Case(root if root.is_dir() else root.parent)
    case_file = _find_case_file(root)
    if case_file is not None:
        case.case_path = case_file
        case.root = case_file.parent
        try:
            payload = T.read_json(case_file)
            if payload is None:
                raise ValueError("not valid JSON")
            case.case = payload
        except ValueError as exc:
            case.case = {}
            case.notes.append("case.json is not valid JSON: %s" % exc)
        if not isinstance(case.case, dict):
            case.case = {"materials": case.case}
    case_dir = case.root

    payload = case.case or {}
    for key in CASE_ID_KEYS:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            case.case_id = value.strip()
            break

    contract = payload.get("output_contract")
    if isinstance(contract, dict):
        case.output_contract = contract
    elif isinstance(contract, list):
        case.output_contract = {"fields": list(contract)}
    if not case.output_contract:
        fields = payload.get("output_fields") or payload.get("fields")
        if isinstance(fields, list):
            case.output_contract = {"fields": [str(f) for f in fields]}

    for key in ("language", "lang", "target_language", "output_language"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            case.language_hint = value.strip().lower()
            break

    # -- task text ---------------------------------------------------------
    task_parts = []
    for key in ("task", "instruction", "instructions", "prompt", "description",
                "goal", "objective", "requirements"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            task_parts.append(value.strip())
        elif isinstance(value, list):
            task_parts.extend(str(v).strip() for v in value if isinstance(v, str))
    task_md = case_dir / "task.md"
    if task_md.is_file():
        try:
            task_parts.insert(0, T.read_str(task_md).strip())
        except OSError:
            pass
    case.task_text = "\n\n".join(p for p in task_parts if p)

    # -- declared materials ------------------------------------------------
    declared = []
    for key in MEDIA_KEYS:
        if key in payload:
            _collect_declared(payload[key], declared)
    bib_declared = []
    for key in BIB_KEYS:
        if key in payload:
            _collect_declared(payload[key], bib_declared)

    resolved = []
    for raw in declared:
        found = _resolve_path(case_dir, raw, case_dir)
        if found is None:
            case.declared.append(raw)
            case.gaps.append({
                "kind": "declared_input_missing", "declared": raw,
                "searched": str(case_dir),
                "consequence": "the run cannot read the material this case names",
            })
        elif _is_bibliography(found):
            case.bibliography_paths.append(found)
        else:
            resolved.append(found)
    for raw in bib_declared:
        found = _resolve_path(case_dir, raw, case_dir)
        if found is None:
            case.declared.append(raw)
            case.gaps.append({"kind": "declared_input_missing", "declared": raw,
                              "searched": str(case_dir),
                              "consequence": "the bibliography this case names is missing"})
        else:
            case.bibliography_paths.append(found)

    # -- fallbacks ---------------------------------------------------------
    if not resolved and not case.declared and not case.bibliography_paths:
        if root.is_file() and root.suffix.lower() != ".json":
            resolved = [root]
        else:
            scanned = []
            for path in sorted(case_dir.iterdir()):
                if not path.is_file() or _looks_instructional(path):
                    continue
                if not _readable_material(path):
                    continue
                if _is_bibliography(path):
                    case.bibliography_paths.append(path)
                    continue
                scanned.append(path)
            resolved = scanned
            if scanned:
                case.notes.append(
                    "no material declared by the case; scanned the case directory for "
                    "readable documents (%d found)" % len(scanned))
    # a directory of materials the case never names (secondary corpus)
    if case.case.get("material_dir"):
        extra = case_dir / str(case.case["material_dir"])
        if extra.is_dir():
            for path in sorted(extra.rglob("*")):
                if path.is_file() and _readable_material(path) and not _looks_instructional(path):
                    if _is_bibliography(path):
                        case.bibliography_paths.append(path)
                    elif path not in resolved:
                        resolved.append(path)

    # -- load --------------------------------------------------------------
    seen = set()
    for path in resolved:
        key = str(path.resolve()) if path.exists() else str(path)
        if key in seen:
            continue
        seen.add(key)
        doc = load_document(path, "d%02d" % (len(case.docs) + 1), role="pending")
        case.docs.append(doc)
    case.bibliography_paths = list(dict.fromkeys(case.bibliography_paths))

    # -- roles -------------------------------------------------------------
    _assign_roles(case)
    if not case.case_id:
        primary = case.primary
        if primary is not None:
            case.case_id = "case-" + re.sub(r"[^\w\-]+", "-", primary.path.stem).strip("-")[:40]
        else:
            case.case_id = "case"
    for doc in case.docs:
        if doc.blocks:
            lang = doc.language or "en"
            if not case.language_hint:
                case.language_hint = lang
    if not case.language_hint:
        case.language_hint = "en"
    return case


def _assign_roles(case):
    """Decide which document is the paper and which are related material."""
    docs = [d for d in case.docs if d.blocks]
    if not docs:
        return
    # a declared "primary"-ish name wins when the case said so
    primary_hint = ""
    payload = case.case or {}
    for key in ("primary", "primary_material", "primaryMaterial", "paper", "manuscript"):
        value = payload.get(key)
        if isinstance(value, str):
            primary_hint = value
            break
    chosen = None
    if primary_hint:
        stem = Path(primary_hint.replace("\\", "/")).name.lower()
        for doc in docs:
            if doc.path and doc.path.name.lower() == stem:
                chosen = doc
                break
    if chosen is None:
        ranked = sorted(docs, key=lambda d: len(d.text), reverse=True)
        chosen = ranked[0]
    chosen.role = "primary"
    for doc in docs:
        if doc is chosen:
            continue
        doc.role = "related"
    # a document that is itself a bibliography gets no prose role
    for doc in docs:
        if doc.path and _is_bibliography(doc.path) and doc.role == "related":
            doc.role = "bibliography"

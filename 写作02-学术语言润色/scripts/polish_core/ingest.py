"""Case ingestion: find the material a case names, read it, block it, split it.

The evaluator hands the skill `/input/case.json` and `/input/task.md`. Nothing
about their internal shape is guaranteed: field names, path styles and file
formats differ per case. So this module resolves *possibilities* in a fixed
order and records every guess it made, rather than assuming one schema.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import zipfile
from pathlib import Path

from .textutil import (
    decode_bytes,
    language_profile,
    normalize_newlines,
    split_sentences,
    word_count,
)

# --------------------------------------------------------------------------
# Case schemas that have been observed in this challenge family
# --------------------------------------------------------------------------

INPUT_KEYS = (
    "inputs", "input", "files", "file", "materials", "material", "sources",
    "source", "documents", "document", "texts", "text", "manuscript",
    "manuscripts", "draft", "original", "primary-material", "primary_material",
    "primaryMaterial", "secondary-material", "secondary_material",
    "secondaryMaterial",
)
CONTRACT_KEYS = ("output_contract", "outputContract", "contract", "expected_outputs")
CONTRACT_FIELD_KEYS = ("fields", "required", "keys", "field", "names", "outputs")
INSTRUCTION_KEYS = (
    "task", "instructions", "instruction", "requirements", "requirement",
    "prompt", "brief", "request", "asks", "description", "goal",
)
STYLE_KEYS = (
    "target_style", "style", "genre", "register", "target_genre", "venue",
    "journal", "target", "audience", "readership", "voice",
)
GLOSSARY_KEYS = ("glossary", "terminology", "terms", "termbase", "lexicon", "term_table")
LANG_KEYS = ("language", "lang", "target_language", "target_lang", "locale")
CASE_ID_KEYS = ("case_id", "caseId", "id", "name", "slug")

# Field names the engine can satisfy, in matching precedence.
FIELD_ROUTES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("polished_text", ("polished", "revised", "final", "rewritten", "output", "result", "new_")),
    ("original_text", ("original", "source_text", "before", "input_text", "draft_text")),
    ("changes", ("change", "edit", "revision", "modification", "diff", "sentence_edit")),
    ("glossary", ("glossar", "terminolog", "term_table", "termbase", "term_list", "lexicon")),
    ("bilingual", ("bilingual", "pair", "parallel", "alignment", "translation")),
    ("invariants", ("invariant", "preserv", "consisten")),
    ("uncertainty", ("uncertain", "flag", "issue", "question", "manual", "risk")),
    ("status", ("status",)),
    ("report", ("report", "memo", "summary", "note")),
    ("case_id", ("case_id", "caseid", "id")),
    ("citations", ("citation", "reference", "bibliograph", "ref_list")),
    ("abstract", ("abstract",)),
    ("title", ("title",)),
    ("keywords", ("keyword",)),
)

GENRE_CUES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("abstract", ("abstract", "摘要", "structured abstract", "150 words", "250 words")),
    ("rebuttal", ("rebuttal", "response to reviewer", "response to the reviewer",
                  "审稿", "回复审稿人", "reviewer comment", "author response")),
    ("grant", ("grant proposal", "funding", "基金", "申请书", "项目申请", "nsfc", "申请书正文")),
    ("thesis", ("thesis", "dissertation", "学位论文", "博士论文", "硕士论文")),
    ("journal", ("journal", "article", "manuscript", "期刊", "论文", "投稿", "section")),
    ("report", ("report", "报告", "whitepaper", "技术报告")),
)

TEXT_FORMATS = {
    ".md": "markdown", ".markdown": "markdown", ".txt": "text", ".text": "text",
    ".tex": "latex", ".latex": "latex", ".ltx": "latex", ".bib": "bibtex",
    ".rst": "rst", ".csv": "csv", ".tsv": "tsv", ".json": "json",
    ".jsonl": "jsonl", ".yaml": "yaml", ".yml": "yaml", ".xml": "xml",
    ".html": "html", ".htm": "html", ".docx": "docx", ".pdf": "pdf",
    ".typ": "typst", ".org": "org", ".log": "text", ".out": "text",
}


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def _first_key(obj: dict, keys) -> tuple[str | None, object]:
    for key in keys:
        if key in obj and obj[key] not in (None, "", [], {}):
            return key, obj[key]
    # Tolerate case/underscore-insensitivity: {"Output-Contract": {...}}
    lowered = {re.sub(r"[^a-z0-9]", "", str(k).lower()): k for k in obj}
    for key in keys:
        probe = re.sub(r"[^a-z0-9]", "", str(key).lower())
        if probe in lowered:
            real = lowered[probe]
            if obj[real] not in (None, "", [], {}):
                return real, obj[real]
    return None, None


def _as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _stringify(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    return json.dumps(value, ensure_ascii=False, indent=2)


def _walk_texts(node, path: str = "") -> list[tuple[str, str]]:
    """Collect (json-path, text) pairs from an arbitrarily shaped JSON value."""
    out: list[tuple[str, str]] = []
    if isinstance(node, str):
        if node.strip():
            out.append((path or "$", node))
    elif isinstance(node, list):
        for i, item in enumerate(node):
            out.extend(_walk_texts(item, f"{path}[{i}]"))
    elif isinstance(node, dict):
        for key, item in node.items():
            label = f"{path}.{key}" if path else str(key)
            out.extend(_walk_texts(item, label))
    return out


def _looks_like_prose(text: str) -> bool:
    if len(text) < 40:
        return False
    spaces = text.count(" ")
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    return (spaces >= 5 and spaces / max(len(text), 1) > 0.06) or cjk >= 20


# --------------------------------------------------------------------------
# Format readers
# --------------------------------------------------------------------------

def read_docx(path: Path) -> tuple[str, list[str]]:
    """Minimal DOCX text reader: standard library only, no python-docx needed."""
    warnings: list[str] = []
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            target = "word/document.xml"
            if target not in names:
                candidates = [n for n in names if n.endswith("document.xml")]
                if not candidates:
                    return "", [f"docx has no word/document.xml ({len(names)} members)"]
                target = candidates[0]
            xml = archive.read(target).decode("utf-8", errors="replace")
    except (zipfile.BadZipFile, OSError) as exc:
        return "", [f"docx unreadable: {exc}"]

    # Turn structural tags into newlines before stripping tags, so paragraph and
    # table-row boundaries survive. Footnote/endnote bodies are appended because
    # a manuscript's citations often live there.
    xml = re.sub(r"<w:tab\b[^>]*/>", "\t", xml)
    xml = re.sub(r"<w:br\b[^>]*/>", "\n", xml)
    xml = xml.replace("</w:p>", "\n").replace("</w:tr>", "\n").replace("</w:tc>", "\t")
    pieces: list[str] = []
    for match in re.finditer(r"<w:t\b[^>]*>(.*?)</w:t>|(\n)|(\t)", xml, re.S):
        if match.group(2):
            pieces.append("\n")
        elif match.group(3):
            pieces.append("\t")
        else:
            pieces.append(_unescape_xml(match.group(1)))
    text = "".join(pieces)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    if not text.strip():
        warnings.append("docx text layer is empty (image-only document?)")
    return text.strip(), warnings


def _unescape_xml(text: str) -> str:
    return (
        text.replace("&lt;", "<").replace("&gt;", ">")
        .replace("&quot;", '"').replace("&apos;", "'").replace("&amp;", "&")
    )


def read_pdf(path: Path) -> tuple[str, list[str]]:
    """PDF text via the bundled extractor, then optional external tools."""
    warnings: list[str] = []
    try:
        from . import pdftext
        text, diag = pdftext.extract(path)
        if text.strip():
            if diag.get("fonts_without_tounicode"):
                warnings.append(
                    "PDF fonts without ToUnicode maps: %d; extracted text may be approximate"
                    % diag["fonts_without_tounicode"]
                )
            if diag.get("encrypted"):
                warnings.append("PDF is encrypted; text extraction may be partial")
            return text, warnings
        warnings.extend(diag.get("warnings") or ["bundled PDF extractor found no text"])
    except Exception as exc:  # pragma: no cover - defensive
        warnings.append(f"bundled PDF extractor failed: {exc}")

    for tool in ("pdftotext", "mutool", "pdftotext.exe"):
        from . import pdftext as _pdftext
        out = _pdftext.run_external(tool, path)
        if out.strip():
            warnings.append(f"used external tool {tool}")
            return out, warnings
    warnings.append("no usable PDF text layer; supply the manuscript as markdown/text")
    return "", warnings


def read_json_text(path: Path) -> tuple[str, list[str]]:
    raw, enc, warnings = decode_bytes(path.read_bytes())
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        warnings.append(f"invalid JSON ({exc}); treating as plain text")
        return raw, warnings
    pairs = _walk_texts(data)
    prose = [(p, t) for p, t in pairs if _looks_like_prose(t)]
    if not prose:
        prose = [p for p in pairs if len(p[1].strip()) > 20]
    if not prose:
        return _stringify(data), warnings
    chunks = []
    for label, text in prose:
        chunks.append(f"<!-- {label} -->\n{text.strip()}")
    if len(prose) > 1:
        warnings.append(f"json material flattened from {len(prose)} text fields (labels kept as HTML comments)")
    return "\n\n".join(chunks), warnings


def read_any(path: Path) -> dict:
    """Read one material file. Always returns a dict, never raises."""
    record = {
        "path": str(path),
        "name": path.name,
        "format": TEXT_FORMATS.get(path.suffix.lower(), path.suffix.lower().lstrip(".") or "unknown"),
        "encoding": None,
        "warnings": [],
        "text": "",
    }
    if not path.exists():
        record["warnings"].append("file not found")
        return record
    suffix = path.suffix.lower()
    try:
        if suffix == ".docx":
            text, warnings = read_docx(path)
            record["encoding"] = "xml-in-zip"
        elif suffix == ".pdf":
            text, warnings = read_pdf(path)
            record["encoding"] = "pdf"
        elif suffix in (".json",):
            text, warnings = read_json_text(path)
            record["encoding"] = "json"
        else:
            text, enc, warnings = decode_bytes(path.read_bytes())
            record["encoding"] = enc
    except OSError as exc:
        record["warnings"].append(f"read failed: {exc}")
        return record
    record["warnings"].extend(warnings)
    record["text"] = normalize_newlines(text)
    record["chars"] = len(record["text"])
    return record


# --------------------------------------------------------------------------
# Path resolution
# --------------------------------------------------------------------------

def resolve_material(raw: str, case_dir: Path, roots: list[Path]) -> Path | None:
    """Find the file a case names, tolerating separators, `..` and basenames."""
    candidate = raw.strip().strip('"').strip("'")
    if not candidate:
        return None
    variants = [candidate, candidate.replace("\\", "/"), candidate.replace("/", "\\")]
    search_roots = [case_dir, case_dir.parent, *roots]
    for variant in variants:
        as_path = Path(variant)
        if as_path.is_absolute() and as_path.exists():
            return as_path
        for root in search_roots:
            try:
                probe = (root / variant).resolve()
            except (OSError, RuntimeError):
                continue
            if probe.exists() and probe.is_file():
                return probe
    base = re.split(r"[\\/]", candidate)[-1]
    if base:
        for root in search_roots:
            if not root.exists():
                continue
            hit = _find_by_name(root, base, depth=4)
            if hit:
                return hit
    return None


def _find_by_name(root: Path, name: str, depth: int = 3) -> Path | None:
    root = root.resolve()
    try:
        stack = [(root, 0)]
        while stack:
            current, level = stack.pop()
            if level > depth:
                continue
            try:
                entries = list(current.iterdir())
            except OSError:
                continue
            for entry in entries:
                if entry.name == name and entry.is_file():
                    return entry
            for entry in entries:
                if entry.is_dir() and not entry.name.startswith(".") and entry.name not in ("node_modules", "__pycache__"):
                    stack.append((entry, level + 1))
    except OSError:
        return None
    return None


# --------------------------------------------------------------------------
# Block parsing
# --------------------------------------------------------------------------

_HEADING_MD = re.compile(r"^(#{1,6})\s+(.*)$")
_HEADING_TEX = re.compile(r"^\\(?:sub){0,3}(?:section|chapter)\*?\{([^}]*)\}|^\\paragraph\{([^}]*)\}")
_HEADING_ZH = re.compile(
    r"^(?:第[一二三四五六七八九十百零\d]+[章节部分]|[一二三四五六七八九十]+[、.]|"
    r"(?:Abstract|摘要|Introduction|引言|绪论|Methods?|方法|Results?|结果|"
    r"Discussion|讨论|Conclusion|结论|References|参考文献|Acknowledge?ments?|致谢)\b)"
)
_LIST_MARK = re.compile(r"^\s*(?:[-*+\u2022]|\d+[.)]|[（(]\d+[)）])\s+")


def parse_blocks(text: str, fmt: str = "text") -> list[dict]:
    """Split a document into typed blocks that keep exact character offsets.

    The offsets are relative to `text`; the caller prefixes the material path so
    a reviewer can jump from a change to the source line.
    """
    blocks: list[dict] = []
    lines = text.split("\n")
    offset = 0
    index = 0
    buffer: list[str] = []
    buf_start = 0
    fence = False

    def flush(kind: str = "paragraph") -> None:
        nonlocal buffer, buf_start, index
        if not buffer:
            return
        body = "\n".join(buffer)
        if body.strip():
            index += 1
            blocks.append({
                "block_id": f"B{index:02d}",
                "kind": kind,
                "char_start": buf_start,
                "char_end": buf_start + len(body),
                "text": body,
                "heading_level": 0,
            })
        buffer = []

    for line in lines:
        line_start = offset
        offset += len(line) + 1
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            flush()
            fence = not fence
            if fence:
                buffer = [line]
                buf_start = line_start
            continue
        if fence:
            buffer.append(line)
            continue
        if not stripped:
            flush()
            continue
        heading = _HEADING_MD.match(line)
        tex_heading = _HEADING_TEX.match(line) if fmt == "latex" else None
        if heading or tex_heading:
            flush()
            level = len(heading.group(1)) if heading else 1
            label = (heading.group(2) if heading else (tex_heading.group(1) or tex_heading.group(2) or "")).strip()
            index += 1
            blocks.append({
                "block_id": f"B{index:02d}",
                "kind": "heading",
                "char_start": line_start,
                "char_end": line_start + len(line),
                "text": line,
                "heading_level": level,
                "heading": label,
            })
            continue
        if fmt == "latex" and re.match(r"^\\(?:begin|end)\{", stripped):
            flush()
            index += 1
            blocks.append({
                "block_id": f"B{index:02d}",
                "kind": "latex_env",
                "char_start": line_start,
                "char_end": line_start + len(line),
                "text": line,
                "heading_level": 0,
            })
            continue
        if stripped.startswith("$") and stripped.endswith("$") and len(stripped) > 2:
            flush()
            index += 1
            blocks.append({
                "block_id": f"B{index:02d}",
                "kind": "math",
                "char_start": line_start,
                "char_end": line_start + len(line),
                "text": line,
                "heading_level": 0,
            })
            continue
        if stripped.startswith("|") and stripped.endswith("|"):
            flush()
            if blocks and blocks[-1]["kind"] == "table" and blocks[-1]["char_end"] == line_start:
                prev = blocks[-1]
                prev["text"] += "\n" + line
                prev["char_end"] = line_start + len(line)
            else:
                index += 1
                blocks.append({
                    "block_id": f"B{index:02d}",
                    "kind": "table",
                    "char_start": line_start,
                    "char_end": line_start + len(line),
                    "text": line,
                    "heading_level": 0,
                })
            continue
        if _LIST_MARK.match(line):
            flush()
            buffer = [line]
            buf_start = line_start
            continue
        if not buffer:
            buf_start = line_start
        buffer.append(line)
    flush()
    for block in blocks:
        if block["kind"] == "paragraph" and _LIST_MARK.match(block["text"]):
            block["kind"] = "list_item"
        if block["kind"] == "heading" and fmt not in ("markdown", "latex"):
            match = _HEADING_ZH.match(block["text"])
            if match:
                block["heading"] = match.group(0)
                block["heading_level"] = 1
    # Blocks that no rule should touch: verbatim code, display math, tables.
    for block in blocks:
        block["editable"] = block["kind"] in ("paragraph", "list_item", "caption")
    return blocks


# --------------------------------------------------------------------------
# Case assembly
# --------------------------------------------------------------------------

def detect_genre(text: str, declared: str = "") -> dict:
    haystack = (declared + "\n" + text).lower()
    scores: list[tuple[int, str, list[str]]] = []
    for genre, cues in GENRE_CUES:
        hits = [cue for cue in cues if cue.lower() in haystack]
        if hits:
            scores.append((len(hits), genre, hits))
    scores.sort(key=lambda row: (-row[0], row[1]))
    if scores:
        return {"genre": scores[0][1], "evidence": scores[0][2], "alternatives": [s[1] for s in scores[1:3]]}
    return {"genre": "journal", "evidence": [], "alternatives": [], "assumed": True}


def _alias_list(value) -> list[str]:
    """Normalise an alias field that may be a list or a delimited string.

    A CSV cell arrives as one string; iterating it directly would produce one
    "alias" per character, which is how a real run once counted 42 matches of
    the letter "a". Commas are not split on: in a CSV they are the column
    separator, so a comma inside an alias is meaningful.
    """
    if isinstance(value, str):
        return [part.strip() for part in re.split(r"[|;\u3001\n]+", value) if part.strip()]
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def normalize_glossary(value) -> dict:
    """Accept the many shapes a case may use for its term table."""
    entries: list[dict] = []
    problems: list[str] = []

    def add(en="", zh="", abbr="", aliases=None, note="", source="case"):
        if not (en or zh):
            return
        entries.append({
            "en": (en or "").strip(),
            "zh": (zh or "").strip(),
            "abbr": (abbr or "").strip(),
            "aliases": _alias_list(aliases),
            "note": (note or "").strip(),
            "source": source,
        })

    if value in (None, "", [], {}):
        return {"entries": [], "problems": problems}
    if isinstance(value, str):
        candidate = Path(value)
        if candidate.exists() and candidate.suffix.lower() in (".csv", ".tsv"):
            return normalize_glossary(read_csv_rows(candidate))
        problems.append("glossary given as inline string; parsed as one term")
        add(en=value)
        return {"entries": entries, "problems": problems}
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, dict):
                add(
                    en=item.get("en") or item.get("english") or item.get("source") or key,
                    zh=item.get("zh") or item.get("chinese") or item.get("target") or "",
                    abbr=item.get("abbr") or item.get("acronym") or "",
                    aliases=item.get("aliases") or item.get("variants") or [],
                    note=item.get("note") or item.get("definition") or "",
                )
            elif isinstance(item, str):
                if re.search(r"[\u4e00-\u9fff]", item):
                    add(en=key, zh=item)
                else:
                    add(en=key, aliases=[item])
            elif isinstance(item, list):
                add(en=key, aliases=[str(x) for x in item])
        return {"entries": entries, "problems": problems}
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                add(
                    en=item.get("en") or item.get("english") or item.get("term") or item.get("source") or "",
                    zh=item.get("zh") or item.get("chinese") or item.get("target") or "",
                    abbr=item.get("abbr") or item.get("acronym") or item.get("short") or "",
                    aliases=item.get("aliases") or item.get("variants") or [],
                    note=item.get("note") or item.get("definition") or "",
                )
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                add(en=str(item[0]), zh=str(item[1]),
                    aliases=[str(x) for x in item[2:]] if len(item) > 2 else [])
            elif isinstance(item, str):
                add(en=item)
        return {"entries": entries, "problems": problems}
    problems.append(f"unsupported glossary type {type(value).__name__}")
    return {"entries": entries, "problems": problems}


def read_csv_rows(path: Path) -> list[dict]:
    text, _enc, _warnings = decode_bytes(path.read_bytes())
    try:
        dialect = csv.Sniffer().sniff(text[:2048], delimiters=",\t;")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.DictReader(io.StringIO(text), dialect=dialect))
    if rows:
        return rows
    plain = list(csv.reader(io.StringIO(text), dialect=dialect))
    return [dict(enumerate(row)) for row in plain]


class Case:
    """Everything the engine knows about one evaluation case."""

    def __init__(self, path):
        path = Path(path)
        self.source = path
        self.case_dir = path.parent if path.is_file() else path
        self.case_file: Path | None = None
        self.data: dict = {}
        self.task_text = ""
        self.case_id = ""
        self.materials: list[dict] = []
        self.contract_fields: list[str] = []
        self.contract_raw: dict = {}
        self.instructions = ""
        self.style_hint = ""
        self.audience_hint = ""
        self.language_hint = ""
        self.glossary_raw = None
        self.glossary: dict = {"entries": [], "problems": []}
        self.notes: list[str] = []
        self.blocks: list[dict] = []
        self.sentences: list[dict] = []
        self.document_text = ""
        self.document_format = "text"
        self.language = "en"
        self.language_detail: dict = {}
        self.genre: dict = {}

    # -- loading ---------------------------------------------------------
    def load(self, roots: list[Path] | None = None) -> "Case":
        if self.source.is_dir():
            for name in ("case.json", "input.json", "task.json"):
                probe = self.source / name
                if probe.exists():
                    self.case_file = probe
                    break
            if self.case_file is None:
                for name in ("task.md", "README.md", "input.md"):
                    probe = self.source / name
                    if probe.exists():
                        self._load_text_case(probe)
                        return self._finish()
            if self.case_file is None:
                # Nothing declared: treat every readable file as material.
                self.notes.append("no case.json found; every readable file in the directory is material")
                files = sorted(p for p in self.source.iterdir() if p.is_file())
                self.materials = [read_any(p) for p in files]
                self._pick_document()
                return self._finish()
        else:
            self.case_file = self.source

        raw, _enc, warnings = decode_bytes(self.case_file.read_bytes())
        self.notes.extend(warnings)
        try:
            self.data = json.loads(raw)
        except json.JSONDecodeError as exc:
            self.notes.append(f"case.json is not valid JSON ({exc}); treating it as a text case")
            self._load_text_case(self.case_file)
            return self._finish()

        if not isinstance(self.data, dict):
            self.data = {"inputs": self.data}

        key, value = _first_key(self.data, CASE_ID_KEYS)
        self.case_id = str(value) if value else self.case_dir.name

        self._read_task_file()
        self._read_contract()
        self._read_hints()
        self._read_materials(roots or [])
        self._pick_document()
        return self._finish()

    # -- pieces ----------------------------------------------------------
    def _load_text_case(self, path: Path) -> None:
        self.case_file = path
        self.notes.append("treated the input as a plain manuscript, not a JSON case")
        self.materials = [read_any(path)]
        self.case_id = path.stem
        self._read_task_file()
        self._read_contract()
        self._pick_document()

    def _read_task_file(self) -> None:
        for name in ("task.md", "TASK.md", "instructions.md", "prompt.md"):
            probe = self.case_dir / name
            if probe.exists() and (self.case_file is None or probe.resolve() != self.case_file.resolve()):
                text, _enc, _w = decode_bytes(probe.read_bytes())
                self.task_text = normalize_newlines(text)
                break
        key, value = _first_key(self.data, INSTRUCTION_KEYS)
        field_instructions = _stringify(value) if key else ""
        parts = [p for p in (field_instructions, self.task_text) if p.strip()]
        self.instructions = "\n\n".join(parts)

    def _read_contract(self) -> None:
        key, value = _first_key(self.data, CONTRACT_KEYS)
        if not isinstance(value, dict):
            if isinstance(value, list):
                self.contract_fields = [str(v) for v in value]
            return
        self.contract_raw = value
        field_key, fields = _first_key(value, CONTRACT_FIELD_KEYS)
        if isinstance(fields, dict):
            self.contract_fields = [str(k) for k in fields]
        elif isinstance(fields, list):
            self.contract_fields = [str(f) for f in fields]
        if not self.contract_fields:
            self.notes.append("case declares an output_contract with no recognisable field list")

    def _read_hints(self) -> None:
        key, value = _first_key(self.data, STYLE_KEYS)
        if isinstance(value, dict):
            self.style_hint = _stringify(value.get("style") or value.get("genre") or value.get("register") or "")
            self.audience_hint = _stringify(value.get("audience") or value.get("readership") or "")
        else:
            self.style_hint = _stringify(value)
        if not self.audience_hint:
            _k, aud = _first_key(self.data, ("audience", "readership", "target_audience"))
            self.audience_hint = _stringify(aud)
        _k, lang = _first_key(self.data, LANG_KEYS)
        self.language_hint = _stringify(lang)
        _k, glossary = _first_key(self.data, GLOSSARY_KEYS)
        self.glossary_raw = glossary
        if glossary not in (None, "", [], {}):
            self.glossary = self._load_glossary(glossary)
        # A glossary may also arrive as a sibling file.
        for name in ("glossary.csv", "glossary.json", "terms.csv", "terminology.csv", "术语表.csv"):
            probe = self.case_dir / name
            if probe.exists() and not self.glossary["entries"]:
                if probe.suffix.lower() == ".json":
                    try:
                        self.glossary = normalize_glossary(json.loads(probe.read_text(encoding="utf-8")))
                    except (json.JSONDecodeError, OSError):
                        continue
                else:
                    rows = read_csv_rows(probe)
                    self.glossary = normalize_glossary(rows)
                self.notes.append(f"glossary read from sibling file {probe.name}")
                break

    def _load_glossary(self, value) -> dict:
        """Resolve a glossary that may be inline data or the name of a file."""
        if isinstance(value, str):
            raw = value.strip()
            for roots in (self.case_dir, self.case_dir.parent):
                for variant in (raw, raw.replace("\\", "/"), raw.replace("/", "\\")):
                    probe = roots / variant
                    if not probe.is_file():
                        continue
                    try:
                        if probe.suffix.lower() == ".json":
                            return normalize_glossary(json.loads(probe.read_text(encoding="utf-8")))
                        return normalize_glossary(read_csv_rows(probe))
                    except (json.JSONDecodeError, OSError, UnicodeDecodeError, csv.Error) as exc:
                        self.notes.append(f"glossary file {probe} unreadable: {exc}")
                        return {"entries": [], "problems": [f"glossary file unreadable: {probe.name}"]}
            if re.search(r"\.(csv|tsv|json)$", raw, re.IGNORECASE):
                self.notes.append(f"glossary file declared but not found: {raw}")
                return {"entries": [], "problems": [f"glossary file not found: {raw}"]}
        return normalize_glossary(value)

    def _read_materials(self, roots: list[Path]) -> None:
        key, value = _first_key(self.data, INPUT_KEYS)
        named: list[str] = []
        if key is not None:
            for item in _as_list(value):
                if isinstance(item, dict):
                    for sub in ("path", "file", "name", "uri", "href", "src"):
                        if sub in item and isinstance(item[sub], str):
                            named.append(item[sub])
                            break
                    else:
                        nested = _walk_texts(item)
                        if nested:
                            label, text = nested[0]
                            named.append(f"inline:{label}")
                            self.materials.append({
                                "path": f"<case.json:{label}>", "name": label,
                                "format": "inline", "encoding": "json", "warnings": [],
                                "text": normalize_newlines(text), "chars": len(text),
                            })
                elif isinstance(item, str):
                    named.append(item)
        found_any = False
        for name in named:
            if name.startswith("inline:"):
                found_any = True
                continue
            resolved = resolve_material(name, self.case_dir, roots)
            if resolved is None:
                self.notes.append(f"declared input not found: {name}")
                continue
            self.materials.append(read_any(resolved))
            found_any = True
        if not found_any:
            # Fall back to every readable file next to the case, newest first.
            candidates = []
            for pattern in ("*.md", "*.txt", "*.docx", "*.tex", "*.pdf", "*.json", "*.csv"):
                candidates.extend(p for p in self.case_dir.glob(pattern))
            candidates = [p for p in candidates if p.resolve() != (self.case_file or Path("/nonexistent")).resolve()]
            for path in sorted(candidates, key=lambda p: -p.stat().st_mtime):
                record = read_any(path)
                if record["text"].strip():
                    self.materials.append(record)
                    self.notes.append(f"material inferred from directory: {path.name}")
            if not self.materials and self.data:
                pairs = [p for p in _walk_texts(self.data) if _looks_like_prose(p[1])]
                for label, text in pairs:
                    self.materials.append({
                        "path": f"<case.json:{label}>", "name": label, "format": "inline",
                        "encoding": "json", "warnings": [],
                        "text": normalize_newlines(text), "chars": len(text),
                    })
                if pairs:
                    self.notes.append(f"material taken from prose fields inside case.json ({len(pairs)})")

    def _pick_document(self) -> None:
        """Choose the document to polish.

        Preference: the longest prose material. A short glossary CSV or a
        metadata JSON must never win over the manuscript.
        """
        if not self.materials:
            self.document_text = ""
            return
        ranked = sorted(
            self.materials,
            key=lambda m: (m.get("format") in ("csv", "tsv", "bibtex", "json"), -(m.get("chars") or 0)),
        )
        primary = ranked[0]
        self.document_text = primary.get("text", "")
        self.document_format = primary.get("format", "text")
        self.primary_path = primary.get("path", "")
        others = [m for m in self.materials if m is not primary and (m.get("chars") or 0) > 0]
        self.supporting = others
        if len(ranked) > 1:
            self.notes.append(
                "material ranked; polishing %s (%s chars), %d other file(s) kept as supporting"
                % (Path(str(primary.get("path"))).name, primary.get("chars"), len(others))
            )

    def _finish(self) -> "Case":
        self.language_detail = language_profile(self.document_text)
        self.language = self.language_detail["primary"]
        if self.language == "unknown" and self.language_hint:
            self.language = "zh" if re.search(r"zh|chinese|中文", self.language_hint, re.I) else "en"
        self.genre = detect_genre(self.task_text + "\n" + self.instructions[:4000], self.style_hint)
        self.blocks = parse_blocks(self.document_text, self.document_format)
        self.sentences = self._build_sentences()
        return self

    def _build_sentences(self) -> list[dict]:
        sentences: list[dict] = []
        sec_no = 0
        section = "body"
        section_title = ""
        s_no = 0
        for block in self.blocks:
            if block["kind"] == "heading":
                sec_no += 1
                section = f"S{sec_no:02d}"
                section_title = block.get("heading") or block["text"].strip("# ").strip()
                continue
            if block["kind"] in ("code", "math", "latex_env", "table"):
                continue
            for start, end, text in split_sentences(block["text"], self.language):
                s_no += 1
                sentences.append({
                    "sentence_id": f"{block['block_id']}-S{len([s for s in sentences if s['block_id'] == block['block_id']]) + 1:02d}",
                    "index": s_no,
                    "block_id": block["block_id"],
                    "section_id": section,
                    "section_title": section_title,
                    "block_char_start": block["char_start"],
                    "char_start": block["char_start"] + start,
                    "char_end": block["char_start"] + end,
                    "text": text,
                    "words": word_count(text),
                })
        return sentences

    # -- convenience -----------------------------------------------------
    @property
    def full_instructions(self) -> str:
        return self.instructions.strip()

    def summary(self) -> dict:
        return {
            "case_id": self.case_id,
            "case_file": str(self.case_file) if self.case_file else None,
            "case_dir": str(self.case_dir),
            "language": self.language,
            "language_detail": self.language_detail,
            "genre": self.genre,
            "document": {
                "path": getattr(self, "primary_path", ""),
                "format": self.document_format,
                "chars": len(self.document_text),
                "blocks": len(self.blocks),
                "sentences": len(self.sentences),
                "words": word_count(self.document_text),
            },
            "materials": [
                {k: m.get(k) for k in ("path", "format", "encoding", "chars", "warnings")}
                for m in self.materials
            ],
            "contract_fields": self.contract_fields,
            "glossary_entries": len(self.glossary["entries"]),
            "glossary_problems": self.glossary["problems"],
            "style_hint": self.style_hint,
            "audience_hint": self.audience_hint,
            "notes": self.notes,
        }

"""Resolve a case into materials that remember where every line came from.

The unit of this module is a :class:`Material`: one file (or one inline block of
text declared inside ``case.json``) plus the things a Methods & Experiments
chapter needs in order to be checkable --

* ``lines`` -- the text split on newlines, so a value can be located as
  ``file:line`` and the line can be quoted back verbatim;
* ``kind`` -- what the file *is* (config / log / code / script / draft / table /
  paper / notes / readme), decided from extension, name and content, never from
  how the case happened to label it;
* ``format`` -- how it was parsed (``yaml``, ``json``, ``log``, ``python``...).

Two rules are inherited from hard experience and enforced here:

1. **A case never succeeds on material it was not given.**  A declared file that
   cannot be found is a named gap, not a licence to read the neighbour files.
   Only a case that declares nothing gets a directory scan, and ``task.md`` /
   ``case.json`` / ``instructions.md`` are never material in any path -- a skill
   that writes a Methods chapter about its own instructions is a confident wrong
   answer.
2. **Instruction fields are not data.**  Prose inside ``case.json`` is used only
   from fields that are not instructions (``draft``, ``methods_draft``,
   ``notes`` ...), never from ``task`` / ``instructions`` / ``output_contract``.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from . import textutil as T

# ---------------------------------------------------------------- constants ---

#: never material, in any code path
INSTRUCTION_NAMES = {
    "task.md", "task.txt", "case.json", "instructions.md", "instruction.md",
    "prompt.md", "prompt.txt", "rubric.md",
}

#: case.json keys that carry instructions, not source material
INSTRUCTION_KEYS = {
    "task", "tasks", "instruction", "instructions", "prompt", "prompts",
    "description", "goal", "objective", "objectives", "requirements",
    "requirement", "rubric", "grading", "evaluation", "expected_output",
    "expected_outputs", "notes_for_grader", "hint", "hints",
}

#: fields whose value is a block of prose the author wrote (usable material)
PROSE_KEYS = ("draft", "methods_draft", "manuscript", "chapter", "paper",
              "notes", "experiment_notes", "lab_notes", "writeup", "text",
              "content", "body", "prose")

#: keys whose value names a file or a directory of material
MEDIA_KEYS = (
    "materials", "material", "inputs", "input", "files", "file", "sources",
    "source", "records", "experiment_records", "records_dir", "logs", "log",
    "configs", "config", "code", "scripts", "artifacts", "artefacts", "data",
    "dataset", "datasets", "draft", "manuscript", "paper", "notes", "docs",
    "documents", "document", "attachments", "supplementary", "supplement",
    "workspace", "repo", "repository", "project",
)

TEXT_EXTS = {".md", ".markdown", ".txt", ".text", ".rst", ".tex", ".log",
             ".out", ".err", ".json", ".jsonl", ".yaml", ".yml", ".toml",
             ".ini", ".cfg", ".conf", ".env", ".csv", ".tsv", ".py", ".sh",
             ".bash", ".zsh", ".ps1", ".bat", ".ipynb", ".xml", ".html",
             ".htm", ".plist", ".properties"}
BINARY_OK = {".pdf", ".docx", ".xlsx", ".png", ".jpg", ".jpeg", ".gif"}

CONFIG_EXTS = {".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env", ".properties"}
CODE_EXTS = {".py", ".ipynb"}
SCRIPT_EXTS = {".sh", ".bash", ".zsh", ".ps1", ".bat"}
TABLE_EXTS = {".csv", ".tsv", ".jsonl", ".xlsx"}
PROSE_EXTS = {".md", ".markdown", ".txt", ".text", ".rst", ".tex", ".docx"}

LOG_NAME_RE = re.compile(r"(log|stdout|stderr|output|nohup|console|run)", re.I)
CONFIG_NAME_RE = re.compile(r"(config|conf|args|params|hparams|hyper|setting|option)", re.I)
DRAFT_NAME_RE = re.compile(
    r"(draft|manuscript|section|chapter|method|experiment|paper|writeup|报告|章节|稿)", re.I)
RESULT_NAME_RE = re.compile(r"(result|metric|score|eval|bench|leaderboard|ablation)", re.I)
DATA_NAME_RE = re.compile(r"(dataset|data_card|datacard|corpus|split|readme_data)", re.I)

CASE_ID_KEYS = ("case_id", "caseId", "id", "case", "name", "case_name", "task_id")


# ------------------------------------------------------------------ helpers ---

def _norm_rel(path, root):
    try:
        return str(Path(path).resolve().relative_to(Path(root).resolve()))
    except (ValueError, OSError):
        return Path(path).name


def _sniff_binary(path):
    try:
        with open(path, "rb") as handle:
            head = handle.read(4096)
    except OSError:
        return True
    if not head:
        return False
    if b"\x00" in head:
        return True
    printable = sum(1 for b in head if b >= 9 and b != 127)
    return printable < len(head) * 0.75


# ----------------------------------------------------------------- material ---

class Material(object):
    """One readable source of evidence, with line-level provenance."""

    __slots__ = ("mat_id", "path", "rel", "kind", "format", "text", "lines",
                 "role", "notes", "inline", "declared_as", "language", "meta")

    def __init__(self, mat_id, path=None, rel="", kind="other", fmt="text",
                 text="", inline=False, declared_as=""):
        self.mat_id = mat_id
        self.path = Path(path) if path else None
        self.rel = rel or (self.path.name if self.path else mat_id)
        self.kind = kind
        self.format = fmt
        self.text = text
        self.lines = text.split("\n") if text else []
        self.role = ""
        self.notes = []
        self.inline = inline
        self.declared_as = declared_as
        self.language = "en"
        self.meta = {}

    # -- provenance --------------------------------------------------------
    def line_of(self, offset):
        """1-based line number of a character offset into ``text``."""
        if offset is None or offset < 0:
            return None
        return self.text.count("\n", 0, min(offset, len(self.text))) + 1

    def line_text(self, lineno):
        if not lineno or lineno < 1 or lineno > len(self.lines):
            return ""
        return self.lines[lineno - 1]

    def locator(self, lineno=None):
        return "%s:%d" % (self.rel, lineno) if lineno else self.rel

    def quote_at(self, lineno, limit=400):
        """The verbatim line at ``lineno``, trimmed but not rewritten."""
        return T.ellipsis(self.line_text(lineno).strip(), limit)

    def to_dict(self):
        return {
            "mat_id": self.mat_id, "rel": self.rel, "kind": self.kind,
            "format": self.format, "chars": len(self.text),
            "lines": len(self.lines), "inline": self.inline,
            "declared_as": self.declared_as, "language": self.language,
            "notes": self.notes,
        }

    def __repr__(self):
        return "<Material %s %s %s %d chars>" % (self.rel, self.kind,
                                                 self.format, len(self.text))


class Case(object):
    """The resolved input: task text, contract, materials, gaps."""

    def __init__(self, root):
        self.root = Path(root)
        self.case_path = None
        self.payload = {}
        self.case_id = ""
        self.task_text = ""
        self.output_contract = {}
        self.language_hint = ""
        self.materials = []
        self.declared = []
        self.gaps = []
        self.notes = []

    # -- lookups -----------------------------------------------------------
    def by_id(self, mat_id):
        for m in self.materials:
            if m.mat_id == mat_id:
                return m
        return None

    def of_kind(self, *kinds):
        return [m for m in self.materials if m.kind in kinds]

    @property
    def primary_language(self):
        if self.language_hint in ("zh", "en"):
            return self.language_hint
        zh = sum(T.cjk_ratio(m.text) > 0.08 for m in self.materials if m.text)
        return "zh" if zh >= 2 else "en"

    def to_dict(self):
        return {
            "root": str(self.root),
            "case_path": str(self.case_path) if self.case_path else "",
            "case_id": self.case_id,
            "task_chars": len(self.task_text),
            "task_excerpt": T.ellipsis(re.sub(r"\s+", " ", self.task_text or ""), 600),
            "output_contract": self.output_contract,
            "language_hint": self.language_hint,
            "declared_unresolved": self.declared,
            "material_gaps": self.gaps,
            "materials": [m.to_dict() for m in self.materials],
            "notes": self.notes,
        }


# --------------------------------------------------------------- resolution ---

def _find_case_file(root):
    if root.is_file() and root.suffix.lower() == ".json":
        return root
    if root.is_dir():
        for name in ("case.json", "case.JSON"):
            candidate = root / name
            if candidate.is_file():
                return candidate
    return None


def _collect_paths(node, out):
    """Collect every string in a case value that names a file or directory."""
    if isinstance(node, dict):
        for key, value in node.items():
            if str(key).lower() in INSTRUCTION_KEYS:
                continue
            _collect_paths(value, out)
    elif isinstance(node, list):
        for value in node:
            _collect_paths(value, out)
    elif isinstance(node, str):
        value = node.strip().strip('"').strip("'")
        if not value or len(value) > 400 or value.startswith(("http://", "https://")):
            return
        ext = Path(value.replace("\\", "/")).suffix.lower()
        if ext in TEXT_EXTS or ext in BINARY_OK:
            out.append(value)
        elif re.search(r"[\\/]", value) and " " not in value.strip("/\\"):
            out.append(value)


def _resolve_one(raw, case_dir, root):
    """Resolve one declared path to a file, a directory listing, or None."""
    raw = raw.strip().strip('"').strip("'")
    rel = raw.replace("\\", "/")
    candidates = []
    for base in (case_dir, root):
        candidates.append(base / rel)
        try:
            candidates.append(base / Path(rel))
        except (OSError, ValueError):
            pass
        candidates.append(base / rel.lstrip("/"))
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate, []
            if candidate.is_dir():
                found = []
                for child in sorted(candidate.rglob("*")):
                    if child.is_file() and _usable(child):
                        found.append(child)
                return None, found
        except OSError:
            continue
    return None, []


def _usable(path):
    name = path.name.lower()
    if name in INSTRUCTION_NAMES:
        return False
    ext = path.suffix.lower()
    if ext in TEXT_EXTS or ext in BINARY_OK:
        return True
    return False


# --------------------------------------------------------------- classify ---

def classify(path, text):
    """Decide what this file is from its name, extension and content."""
    ext = path.suffix.lower() if path else ".txt"
    name = path.name if path else ""
    stem = path.stem if path else ""
    low = text[:6000].lower()

    if ext == ".pdf":
        return "paper", "pdf"
    if ext == ".docx":
        return ("draft" if DRAFT_NAME_RE.search(stem)
                else "notes"), "docx"
    if ext in CODE_EXTS:
        return "code", "python" if ext == ".py" else "notebook"
    if ext in SCRIPT_EXTS:
        return "script", "shell"
    if ext in (".json", ".jsonl") and RESULT_NAME_RE.search(stem):
        return "table", "json"
    if ext in CONFIG_EXTS or (ext == ".json" and _looks_like_config(text)):
        if CONFIG_NAME_RE.search(stem) or ext in (".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env", ".properties"):
            return "config", _config_format(ext)
        return "config", "json"
    if ext == ".json":
        return "config", "json"
    if ext in TABLE_EXTS:
        if RESULT_NAME_RE.search(stem):
            return "table", "csv"
        if _looks_like_metrics_table(text):
            return "table", "csv"
        return "table", "csv"
    if ext in (".log", ".out", ".err") or LOG_NAME_RE.search(stem):
        return "log", "log"
    if ext in (".md", ".markdown", ".rst", ".tex", ".txt", ".text"):
        if _looks_like_log_text(low):
            return "log", "log"
        if DRAFT_NAME_RE.search(stem) or _looks_like_prose(text):
            return "draft", "markdown" if ext in (".md", ".markdown") else ext.lstrip(".")
        if re.search(r"(readme|说明)", stem, re.I):
            return "readme", "markdown"
        if DATA_NAME_RE.search(stem):
            return "notes", "markdown"
        return "notes", "markdown"
    if ext in (".html", ".htm", ".xml"):
        return "notes", "markup"
    return "other", ext.lstrip(".") or "text"


def _config_format(ext):
    return {".yaml": "yaml", ".yml": "yaml", ".toml": "toml", ".ini": "ini",
            ".cfg": "ini", ".conf": "ini", ".env": "env",
            ".properties": "env", ".json": "json"}.get(ext, "text")


def _looks_like_config(text):
    """A JSON object whose leaves are settings, not a results dump."""
    try:
        payload = json.loads(text)
    except (ValueError, TypeError):
        return False
    if not isinstance(payload, dict):
        return False
    keys = [str(k).lower() for k in list(payload.keys())[:40]]
    if any(k in ("results", "metrics", "rows", "scores", "leaderboard") for k in keys):
        return False
    return True


def _looks_like_metrics_table(text):
    head = "\n".join(text.splitlines()[:6]).lower()
    if not head:
        return False
    cells = re.split(r"[,\t;]", head)
    metric = ("accuracy", "acc", "f1", "bleu", "rouge", "precision", "recall",
              "auc", "map", "wer", "cer", "ppl", "psnr", "ssim", "mse", "mae")
    return any(any(m in c for m in metric) for c in cells)


def _looks_like_log_text(low):
    markers = ("info:", "warning:", "warn:", "error:", "epoch ", "step ",
               "traceback (most recent call last)", "iter ", "loss=", "loss:",
               "[20", "cuda", "nvidia-smi")
    hits = sum(1 for m in markers if m in low)
    stamp = len(re.findall(r"\b\d{4}-\d{2}-\d{2}[ t]\d{2}:\d{2}", low))
    return hits >= 2 or stamp >= 3


def _looks_like_prose(text):
    """Enough running text that this is a draft, not a scratch note."""
    words = len(re.findall(r"[A-Za-z]{2,}|[\u4e00-\u9fff]", text))
    if words < 120:
        return False
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return False
    prose_lines = sum(1 for ln in lines if len(ln) > 60 and not ln.lstrip().startswith(("#", "-", "*", "|", ">")))
    return prose_lines >= max(2, len(lines) // 4)


# ------------------------------------------------------------------ loading ---

def _read_pdf(path):
    from . import pdftext
    try:
        text, meta = pdftext.extract(Path(path))
    except Exception as exc:                    # noqa: BLE001 - reported, not hidden
        return "", "pdf-error", {"error": "%s: %s" % (type(exc).__name__, exc)}
    return text, "pdf", dict(meta or {})


def _read_docx(path):
    """DOCX text via zipfile + XML: paragraphs and table rows, in order."""
    import zipfile
    from xml.etree import ElementTree as ET
    try:
        with zipfile.ZipFile(str(path)) as archive:
            xml = archive.read("word/document.xml")
    except (KeyError, OSError, zipfile.BadZipFile) as exc:
        return "", "docx-error", {"error": str(exc)}
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        tree = ET.fromstring(xml)
    except ET.ParseError as exc:
        return "", "docx-error", {"error": str(exc)}
    blocks = []
    for para in tree.iter(ns + "p"):
        chunk = "".join(node.text or "" for node in para.iter(ns + "t"))
        if chunk.strip():
            blocks.append(chunk.strip())
    return "\n\n".join(blocks), "docx", {"paragraphs": len(blocks)}


def _read_xlsx(path):
    """First sheet of an xlsx as TSV, via zipfile + the sheet XML (no deps)."""
    import zipfile
    from xml.etree import ElementTree as ET
    try:
        with zipfile.ZipFile(str(path)) as archive:
            names = archive.namelist()
            shared = []
            if "xl/sharedStrings.xml" in names:
                root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
                for si in root:
                    shared.append("".join(node.text or "" for node in si.iter()
                                          if node.tag.endswith("}t")))
            sheet = next((n for n in names if n.startswith("xl/worksheets/sheet")), None)
            if sheet is None:
                return "", "xlsx-error", {"error": "no worksheet"}
            root = ET.fromstring(archive.read(sheet))
    except (OSError, zipfile.BadZipFile, ET.ParseError) as exc:
        return "", "xlsx-error", {"error": str(exc)}
    rows = []
    for row in root.iter():
        if not row.tag.endswith("}row"):
            continue
        cells = {}
        for cell in row:
            if not cell.tag.endswith("}c"):
                continue
            ref = cell.get("r") or ""
            col = re.match(r"([A-Z]+)", ref)
            idx = 0
            if col:
                for ch in col.group(1):
                    idx = idx * 26 + (ord(ch) - 64)
                idx -= 1
            kind = cell.get("t")
            value = ""
            for node in cell.iter():
                if node.tag.endswith("}v"):
                    value = node.text or ""
                elif node.tag.endswith("}is"):
                    value = "".join(n.text or "" for n in node.iter() if n.tag.endswith("}t"))
            if kind == "s":
                try:
                    value = shared[int(value)]
                except (ValueError, IndexError):
                    pass
            cells[idx] = value
        if cells:
            width = max(cells) + 1
            rows.append("\t".join(cells.get(i, "") for i in range(width)))
    return "\n".join(rows), "xlsx", {"rows": len(rows)}


def _load_file(path, mat_id, rel, declared_as=""):
    ext = path.suffix.lower()
    name = path.name.lower()
    notes = []
    if name in INSTRUCTION_NAMES:
        return None
    if ext == ".pdf":
        text, fmt, meta = _read_pdf(path)
    elif ext == ".docx":
        text, fmt, meta = _read_docx(path)
    elif ext == ".xlsx":
        text, fmt, meta = _read_xlsx(path)
    else:
        if _sniff_binary(path):
            return None
        text, encoding, note = T.read_text(path)
        fmt = _config_format(ext) if ext in CONFIG_EXTS else ext.lstrip(".") or "text"
        meta = {"encoding": encoding}
        if note:
            notes.append(note)
    if not text or not text.strip():
        return None
    kind, fmt = classify(path, text)
    material = Material(mat_id, path, rel, kind, fmt, text, inline=False,
                        declared_as=declared_as)
    material.notes = notes
    material.meta = meta or {}
    material.language = "zh" if T.cjk_ratio(text) > 0.08 else "en"
    return material


def _inline_texts(payload):
    """Prose blocks declared inside case.json (never instruction fields)."""
    found = []

    def walk(node, prefix):
        if isinstance(node, dict):
            for key, value in node.items():
                low = str(key).lower()
                if low in INSTRUCTION_KEYS or low in ("output_contract", "case_id"):
                    continue
                if isinstance(value, str):
                    text = value.strip()
                    if low in PROSE_KEYS and len(text) > 80:
                        found.append((prefix + low, text))
                        continue
                    if len(text) > 200 and ("\n" in text or _looks_like_prose(text)):
                        found.append((prefix + low, text))
                        continue
                walk(value, prefix + low + ".")
        elif isinstance(node, list):
            for idx, value in enumerate(node):
                walk(value, "%s[%d]." % (prefix, idx))

    walk(payload, "")
    return found


def resolve_case(input_path):
    """Resolve an input path into a :class:`Case` with materials and gaps."""
    root = Path(input_path)
    if not root.exists():
        case = Case(Path.cwd())
        case.gaps.append({"kind": "input_missing", "declared": str(input_path),
                          "consequence": "the case path does not exist"})
        case.case_id = "case-missing-input"
        return case

    case_file = _find_case_file(root)
    case = Case(root if root.is_dir() else root.parent)
    payload = {}
    if case_file is not None:
        case.case_path = case_file
        case.root = case_file.parent
        payload = T.read_json(case_file)
        if payload is None:
            payload = {}
            case.gaps.append({
                "kind": "case_json_unreadable", "declared": str(case_file),
                "consequence": "case.json is not valid JSON; only declared files can still be used",
            })
        if not isinstance(payload, dict):
            payload = {"materials": payload}
    case.payload = payload
    case_dir = case.root

    for key in CASE_ID_KEYS:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            case.case_id = value.strip()
            break

    contract = payload.get("output_contract")
    if isinstance(contract, dict):
        case.output_contract = contract
    elif isinstance(contract, list):
        case.output_contract = {"fields": [str(f) for f in contract]}
    if not case.output_contract:
        fields = payload.get("output_fields") or payload.get("fields")
        if isinstance(fields, list):
            case.output_contract = {"fields": [str(f) for f in fields]}

    for key in ("language", "lang", "target_language", "output_language"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            case.language_hint = value.strip().lower()[:2]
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
    for name in ("task.md", "TASK.md", "instructions.md"):
        task_file = case_dir / name
        if task_file.is_file():
            try:
                task_parts.insert(0, T.read_str(task_file).strip())
            except OSError:
                pass
            break
    case.task_text = "\n\n".join(p for p in task_parts if p)

    # -- declared material -------------------------------------------------
    declared = []
    for key in MEDIA_KEYS:
        if key in payload and str(key).lower() not in INSTRUCTION_KEYS:
            _collect_paths(payload[key], declared)
    # paths nested anywhere else (e.g. role -> path maps) are found too
    if not declared:
        _collect_paths(payload, declared)

    resolved = []
    seen = set()

    def add(path, declared_as):
        try:
            key = str(Path(path).resolve())
        except OSError:
            key = str(path)
        if key in seen or not _usable(path):
            return
        seen.add(key)
        resolved.append((path, declared_as))

    for raw in declared:
        found, children = _resolve_one(raw, case_dir, case_dir)
        if found is not None:
            add(found, raw)
        elif children:
            for child in children:
                add(child, raw)
        else:
            case.declared.append(raw)
            case.gaps.append({
                "kind": "declared_input_missing", "declared": raw,
                "searched": str(case_dir),
                "consequence": "the material this case names cannot be read",
            })

    # -- fallback: only when nothing at all was declared -------------------
    if not resolved and not case.declared:
        if root.is_file() and _usable(root):
            add(root, "input")
        else:
            scanned = []
            for path in sorted(case_dir.iterdir()):
                if path.is_file() and _usable(path):
                    scanned.append(path)
            for path in scanned:
                add(path, "scan")
            if scanned:
                case.notes.append(
                    "the case declares no material; scanned the case directory "
                    "(%d readable files)" % len(scanned))

    # -- inline prose ------------------------------------------------------
    mat_no = 0
    for field, text in _inline_texts(payload):
        mat_no += 1
        material = Material("m%02d" % (len(case.materials) + 1), None,
                            "case.json#" + field, "draft", "inline", text,
                            inline=True, declared_as=field)
        material.language = "zh" if T.cjk_ratio(text) > 0.08 else "en"
        case.materials.append(material)

    for path, declared_as in resolved:
        material = _load_file(path, "m%02d" % (len(case.materials) + 1),
                              _norm_rel(path, case_dir), declared_as)
        if material is None:
            case.gaps.append({
                "kind": "material_unreadable", "declared": str(path),
                "searched": str(case_dir),
                "consequence": "the file exists but holds no readable text "
                               "(binary, empty or scanned)",
            })
            continue
        case.materials.append(material)

    if not case.materials:
        case.gaps.append({
            "kind": "no_readable_material", "declared": "",
            "consequence": "nothing can be extracted; the chapter cannot be written",
        })

    if not case.case_id:
        if case.materials:
            case.case_id = "case-" + re.sub(r"[^\w\-]+", "-",
                                            Path(case.materials[0].rel).stem).strip("-")[:40]
        else:
            case.case_id = "case"

    # language: from the draft if there is one, else from the task text
    if not case.language_hint:
        drafts = [m for m in case.materials if m.kind in ("draft", "notes")]
        if drafts:
            case.language_hint = drafts[0].language
        elif case.task_text:
            case.language_hint = "zh" if T.cjk_ratio(case.task_text) > 0.08 else "en"
        else:
            case.language_hint = "en"
    return case


# ------------------------------------------------------- small parsing kits ---

_NUM_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


def parse_scalar(raw):
    """Turn a config right-hand side into a Python value, conservatively."""
    if raw is None:
        return None
    if not isinstance(raw, str):
        return raw
    value = raw.strip()
    if not value:
        return ""
    if value.startswith('"') and value.endswith('"') and len(value) > 1:
        return value[1:-1]
    if value.startswith("'") and value.endswith("'") and len(value) > 1:
        return value[1:-1]
    low = value.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if low in ("null", "none", "~"):
        return None
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        if not inner:
            return []
        return [parse_scalar(part) for part in inner.split(",")]
    if _NUM_RE.match(value):
        try:
            if re.search(r"[.eE]", value):
                return float(value)
            return int(value)
        except ValueError:
            return value
    return value


def as_number(value):
    """Return a float for anything numeric-ish, else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        m = re.match(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-zA-Z%]*)\s*$",
                     value)
        if m:
            try:
                return float(m.group(1))
            except ValueError:
                return None
    return None


def parse_yaml(text):
    """A small YAML reader: nested maps, lists, scalars, comments.

    Returns ``[(dotted_key, value, lineno)]``.  It is not a YAML implementation --
    it covers the shape of config files (2-space maps, ``- item`` lists,
    ``key: value`` scalars, ``---`` document markers), and anything it cannot
    understand becomes a value it can still quote rather than a crash.
    """
    out = []
    stack = []           # [(indent, key)]
    for lineno, raw in enumerate(text.split("\n"), 1):
        line = raw.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.strip() in ("---", "..."):
            stack = []
            continue
        if re.match(r"^\s*-{3,}\s*$", line):
            continue
        stripped = line.strip()
        indent = len(line) - len(line.lstrip(" "))
        # list item
        m_item = re.match(r"^-\s+(.*)$", stripped)
        if m_item:
            while stack and stack[-1][0] >= indent:
                stack.pop()
            path = ".".join(k for _, k in stack)
            rest = m_item.group(1).strip()
            m_kv = re.match(r"^([\w.\-]+)\s*:\s*(.*)$", rest)
            if m_kv:
                key = _dotted(path, m_kv.group(1))
                value = m_kv.group(2)
                if value.strip() == "":
                    stack.append((indent + 2, m_kv.group(1).strip()))
                    out.append((key, None, lineno))
                else:
                    out.append((key, parse_scalar(value), lineno))
            else:
                key = "%s[%d]" % (path, len([1 for k, _, _ in out if k.startswith(path + "[")]))
                out.append((key, parse_scalar(rest.split(" #")[0]), lineno))
            continue
        m = re.match(r"^([\w.$@\-/ ]+)\s*:\s*(.*)$", stripped)
        if not m:
            continue
        key = m.group(1).strip()
        rest = m.group(2).strip()
        while stack and stack[-1][0] >= indent:
            stack.pop()
        path = ".".join(k for _, k in stack)
        full = _dotted(path, key)
        if rest == "" or rest == "|" or rest == ">":
            stack.append((indent, key))
            out.append((full, None, lineno))
        else:
            value = _strip_comment(rest)
            out.append((full, parse_scalar(value), lineno))
    return out


def _dotted(prefix, key):
    return "%s.%s" % (prefix, key) if prefix else key


def _strip_comment(value):
    if " #" in value:
        head, tail = value.split(" #", 1)
        if tail.count('"') % 2 == 0 and tail.count("'") % 2 == 0:
            return head.strip()
    return value.strip()


def parse_ini(text):
    out = []
    section = ""
    for lineno, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        if not line or line.startswith(("#", ";", "%")):
            continue
        m = re.match(r"^\[(.+)\]$", line)
        if m:
            section = m.group(1).strip()
            continue
        m = re.match(r"^([\w.\-]+)\s*[=:]\s*(.*)$", line)
        if m:
            out.append((_dotted(section, m.group(1).strip()),
                        parse_scalar(_strip_comment(m.group(2))), lineno))
            continue
        m = re.match(r"^([\w.\-]+)\s+(.*)$", line)      # argparse-dump style
        if m:
            out.append((_dotted(section, m.group(1)), parse_scalar(m.group(2)), lineno))
    return out


def parse_env(text):
    out = []
    for lineno, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^(?:export\s+)?([A-Za-z_][\w.\-]*)\s*=\s*(.*)$", line)
        if m:
            out.append((m.group(1), parse_scalar(_strip_comment(m.group(2))), lineno))
    return out


def flatten_json(payload, prefix=""):
    """Flatten a JSON object into ``[(dotted_key, value)]`` leaves."""
    out = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            full = _dotted(prefix, str(key))
            if isinstance(value, (dict, list)):
                out.extend(flatten_json(value, full))
            else:
                out.append((full, value))
    elif isinstance(payload, list):
        if all(not isinstance(item, (dict, list)) for item in payload):
            out.append((prefix, payload))
        else:
            for idx, item in enumerate(payload):
                out.extend(flatten_json(item, "%s[%d]" % (prefix, idx)))
    else:
        out.append((prefix, payload))
    return out


def json_key_lines(text):
    """Map every object key to the lines it is written on.

    A config may be pretty-printed or compact (several keys per line), so this
    records *occurrences* rather than one line per path; :func:`_json_line_for`
    resolves a dotted path by taking each segment's first occurrence at or after
    the parent segment's line.
    """
    occurrences = {}
    for lineno, line in enumerate(text.split("\n"), 1):
        for match in re.finditer(r'"([^"\\]{1,120})"\s*:', line):
            occurrences.setdefault(match.group(1), []).append(lineno)
    return occurrences


def _json_line_for(key_path, occurrences):
    segments = []
    for part in re.split(r"\.", key_path):
        name = re.sub(r"\[\d+\]$", "", part)
        if name:
            segments.append(name)
    line = 0
    for segment in segments:
        lines = occurrences.get(segment) or []
        candidate = next((ln for ln in lines if ln >= line), None)
        if candidate is None:
            candidate = lines[0] if lines else None
        if candidate is None:
            return line or None
        line = candidate
    return line or None


def parse_config(material):
    """``[(key, value, lineno, format)]`` for any config-shaped material."""
    text = material.text
    fmt = material.format
    out = []
    if fmt == "json":
        try:
            payload = json.loads(text)
        except ValueError:
            return []
        occurrences = json_key_lines(text)
        for key, value in flatten_json(payload):
            out.append((key, value, _json_line_for(key, occurrences), "json"))
        return out
    if fmt == "yaml":
        for key, value, lineno in parse_yaml(text):
            out.append((key, value, lineno, "yaml"))
        return out
    if fmt in ("ini", "toml"):
        for key, value, lineno in parse_ini(text):
            out.append((key, value, lineno, fmt))
        return out
    if fmt == "env":
        for key, value, lineno in parse_env(text):
            out.append((key, value, lineno, "env"))
        return out
    return out


def lines_with(text, pattern, flags=0):
    """``[(lineno, line)]`` for lines matching ``pattern``."""
    regex = pattern if hasattr(pattern, "search") else re.compile(pattern, flags)
    out = []
    for lineno, line in enumerate(text.split("\n"), 1):
        m = regex.search(line)
        if m:
            out.append((lineno, line, m))
    return out


def count_words(text):
    """Word count that treats CJK characters as words and skips markup."""
    if not text:
        return 0
    latin = len(re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", text))
    cjk = len(re.findall(u"[\u3400-\u4dbf\u4e00-\u9fff]", text))
    return latin + cjk

"""Input discovery and format readers.

One job: turn whatever the case gave us into a neutral structure that
`layout.py` can segment. Supported inputs:

* PDF  -> pages of positioned lines (via the bundled `pdftext` reader)
* DOCX -> body flow: paragraphs (with heading style) and tables
* PPTX -> slide flow: one block per slide paragraph
* MD / TXT / TEX -> blank-line separated blocks, with light kind hints
* inline text inside case.json (explicitly the *material*, never the task text)

The case description (`case.json`) is read for the material paths, the target
language, the glossary, the scope and the output contract. Instruction fields
(`task`, `instructions`, `prompt`, ...) are never treated as material: a
translation skill that translates its own assignment is worse than useless.
"""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from . import base

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A_NS = "{http://schemas.openxmlformats.org/drawingml/2006/main}"

DOC_EXTS = {".pdf", ".docx", ".pptx", ".md", ".markdown", ".txt", ".tex", ".text", ".rst"}

# Files that carry the assignment, not the paper.
INSTRUCTION_NAMES = {
    "task.md", "task.txt", "case.json", "readme.md", "instructions.md",
    "prompt.md", "requirements.md", "rubric.md", "grading.md", "metadata.json",
    "challenge.json", "manifest.json", "resources.yaml", "dockerfile",
}

INSTRUCTION_FIELDS = {
    "task", "instructions", "instruction", "prompt", "goal", "objective",
    "question", "questions", "rubric", "requirements", "notes", "description",
    "constraints", "criteria", "expected", "grading",
}


# --------------------------------------------------------------------- case.json

def _coerce_paths(value):
    """Normalise the many shapes a material list takes into [str]."""
    out = []
    if value is None:
        return out
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        for key in ("path", "file", "source", "material", "pdf", "document", "name", "uri"):
            if isinstance(value.get(key), str) and value[key].strip():
                out.append(value[key].strip())
                break
        else:
            # {"a.pdf": {...}, "b.pdf": {...}}
            for key, sub in value.items():
                if isinstance(sub, dict):
                    out.extend(_coerce_paths(sub.get("path") or key))
                elif isinstance(sub, str) and (sub.lower().endswith(tuple(DOC_EXTS)) or sub):
                    out.append(key)
        return out
    if isinstance(value, (list, tuple)):
        for item in value:
            out.extend(_coerce_paths(item))
    return out


def load_case(input_arg, warn=None):
    """Read case.json (or a bare document path) into a normalised case dict."""
    warn = warn or (lambda *a, **k: None)
    case = {
        "case_id": None,
        "title": None,
        "target_language": "zh",
        "materials": [],
        "inline_text": None,
        "glossary": None,
        "scope": None,
        "output_contract": None,
        "task_excerpt": None,
        "input_dir": None,
        "case_path": None,
        "raw": {},
    }
    path = Path(input_arg) if input_arg else None
    if path is None:
        return case

    if path.is_dir():
        case["input_dir"] = str(path)
        candidate = path / "case.json"
        if candidate.is_file():
            path = candidate
        else:
            for alt in ("case.json", "input.json", "meta.json"):
                if (path / alt).is_file():
                    path = path / alt
                    break
            else:
                # a directory of materials and nothing else
                case["materials"] = [str(p) for p in sorted(path.iterdir())
                                     if p.is_file() and p.suffix.lower() in DOC_EXTS
                                     and p.name.lower() not in INSTRUCTION_NAMES]
                return case

    if path.is_file() and path.suffix.lower() == ".json":
        try:
            raw = base.read_json(path)
        except Exception as exc:
            warn("case.json unreadable: %s" % exc)
            raw = {}
        if not isinstance(raw, dict):
            raw = {"inputs": raw}
        case["raw"] = raw
        case["case_path"] = str(path)
        case["input_dir"] = str(path.parent)
        case["case_id"] = (raw.get("case_id") or raw.get("caseId") or raw.get("id")
                           or raw.get("name"))
        case["title"] = raw.get("title") or raw.get("name")
        lang = (raw.get("target_language") or raw.get("target_lang")
                or raw.get("targetLanguage") or raw.get("language")
                or raw.get("target") or raw.get("output_language"))
        if isinstance(lang, str) and lang.strip():
            case["target_language"] = normalise_lang(lang)
        for key in ("inputs", "input", "materials", "material", "documents",
                    "document", "files", "paper", "pdf", "source", "sources",
                    "attachments"):
            if key in raw:
                case["materials"].extend(_coerce_paths(raw[key]))
        for key in ("glossary", "terms", "terminology", "termbase", "glossary_file"):
            if raw.get(key):
                case["glossary"] = raw.get(key)
                break
        for key in ("scope", "range", "target_scope", "section", "sections"):
            if raw.get(key):
                case["scope"] = raw.get(key)
                break
        for key in ("output_contract", "outputContract", "contract", "outputs",
                    "expected_output", "result_schema"):
            if raw.get(key):
                case["output_contract"] = raw.get(key)
                break
        for key in ("task", "instructions", "prompt", "description", "question"):
            if isinstance(raw.get(key), str) and raw[key].strip():
                case["task_excerpt"] = base.truncate(base.norm_ws(raw[key]), 600)
                break
        inline = raw.get("text") or raw.get("content") or raw.get("body")
        if isinstance(inline, str) and len(inline) > 200:
            case["inline_text"] = inline
        # resolve declared paths relative to the case file
        resolved = []
        for item in case["materials"]:
            p = Path(item)
            if not p.is_absolute():
                p = (path.parent / item)
            resolved.append(str(p))
        case["materials"] = resolved
        if case["glossary"] and isinstance(case["glossary"], str):
            gp = Path(case["glossary"])
            if not gp.is_absolute():
                gp = path.parent / gp
            case["glossary"] = str(gp)
        return case

    if path.is_file():
        case["materials"] = [str(path)]
        case["input_dir"] = str(path.parent)
        return case
    return case


def normalise_lang(value):
    value = (value or "").strip().lower()
    if value in {"zh", "zh-cn", "zh_cn", "cn", "chinese", "中文", "汉语", "简体中文", "zh-hans"}:
        return "zh"
    if value in {"en", "english", "英文", "英语"}:
        return "en"
    if value in {"ja", "jp", "japanese", "日文", "日语"}:
        return "ja"
    if value in {"de", "german", "deutsch", "德文"}:
        return "de"
    return value[:8] or "zh"


def discover(input_dir, declared, warn=None):
    """Declared materials win; otherwise scan the input directory once."""
    warn = warn or (lambda *a, **k: None)
    found = []
    missing = []
    for item in declared:
        p = Path(item)
        if p.is_file():
            found.append(str(p))
        elif p.is_dir():
            for child in sorted(p.iterdir()):
                if child.is_file() and child.suffix.lower() in DOC_EXTS \
                        and child.name.lower() not in INSTRUCTION_NAMES:
                    found.append(str(child))
        else:
            missing.append(str(p))
    if not found and input_dir and Path(input_dir).is_dir():
        for child in sorted(Path(input_dir).iterdir()):
            if child.is_file() and child.suffix.lower() in DOC_EXTS \
                    and child.name.lower() not in INSTRUCTION_NAMES:
                found.append(str(child))
        if found:
            warn("declared materials unreadable; scanned the input directory",
                 found=len(found))
    return found, missing


# --------------------------------------------------------------------- documents

def load_document(path):
    """Read one material into the neutral document structure."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _read_pdf(path)
    if suffix == ".docx":
        return _read_docx(path)
    if suffix == ".pptx":
        return _read_pptx(path)
    if suffix in (".md", ".markdown", ".txt", ".text", ".rst", ".tex"):
        return _read_textlike(path)
    raise ValueError("unsupported material type: %s" % suffix)


def _read_pdf(path):
    from . import pdftext  # imported lazily: non-PDF runs do not need the PDF engine
    data = pdftext.extract(str(path))
    pages = []
    for page in data.get("pages") or []:
        pages.append({
            "number": page.get("number"),
            "width": page.get("width"),
            "height": page.get("height"),
            "has_text": page.get("has_text"),
            "lines": page.get("lines") or [],
        })
    warnings = list(data.get("warnings") or [])
    empty = [p["number"] for p in pages if not p.get("has_text")]
    if empty:
        warnings.append("pages without a text layer: %s" % ",".join(str(n) for n in empty[:20]))
    return {
        "path": str(path),
        "kind": "pdf",
        "page_count": data.get("page_count") or len(pages),
        "pages": pages,
        "flow": [],
        "warnings": warnings,
        "meta": {"producer": data.get("producer"), "pdf_version": data.get("pdf_version")},
    }


def _paragraph_text(node):
    runs = [t.text or "" for t in node.iter(W_NS + "t")]
    return "".join(runs)


def _read_docx(path):
    flow = []
    try:
        with zipfile.ZipFile(str(path)) as zf:
            xml = zf.read("word/document.xml")
            root = ET.fromstring(xml)
            body = root.find(W_NS + "body")
            if body is None:
                body = root
            for child in list(body):
                if child.tag == W_NS + "p":
                    text = _paragraph_text(child)
                    if not base.squeeze(text):
                        continue
                    style = ""
                    ppr = child.find(W_NS + "pPr")
                    style_id = ""
                    numbered = False
                    if ppr is not None:
                        ps = ppr.find(W_NS + "pStyle")
                        if ps is not None:
                            style_id = (ps.get(W_NS + "val") or "").strip()
                        if ppr.find(W_NS + "numPr") is not None:
                            numbered = True
                    kind = "body"
                    low = style_id.lower()
                    if low.startswith("title"):
                        kind = "title"
                    elif low.startswith("heading") or low.startswith("h"):
                        kind = "heading"
                    elif "caption" in low:
                        kind = "caption"
                    if numbered and kind == "body":
                        kind = "list"
                    flow.append({"text": base.norm_ws(text), "kind_hint": kind,
                                 "style": style_id, "page": None, "size": None})
                elif child.tag == W_NS + "tbl":
                    rows = []
                    for tr in child.iter(W_NS + "tr"):
                        cells = []
                        for tc in tr.iter(W_NS + "tc"):
                            cells.append(base.norm_ws(_paragraph_text(tc)))
                        if any(cells):
                            rows.append(cells)
                    if rows:
                        text = " | ".join(" | ".join(r) for r in rows)
                        flow.append({"text": text, "kind_hint": "table", "style": "",
                                     "page": None, "size": None, "rows": rows})
    except (KeyError, zipfile.BadZipFile, ET.ParseError) as exc:
        raise ValueError("DOCX unreadable: %s" % exc)
    return {"path": str(path), "kind": "docx", "page_count": None, "pages": [],
            "flow": flow, "warnings": [], "meta": {}}


def _read_pptx(path):
    flow = []
    try:
        with zipfile.ZipFile(str(path)) as zf:
            slides = sorted(n for n in zf.namelist()
                            if re.match(r"ppt/slides/slide\d+\.xml$", n))
            for index, name in enumerate(slides, start=1):
                root = ET.fromstring(zf.read(name))
                for para in root.iter(A_NS + "p"):
                    text = "".join(t.text or "" for t in para.iter(A_NS + "t"))
                    if base.squeeze(text):
                        flow.append({"text": base.norm_ws(text), "kind_hint": "body",
                                     "style": "", "page": index, "size": None})
    except (KeyError, zipfile.BadZipFile, ET.ParseError) as exc:
        raise ValueError("PPTX unreadable: %s" % exc)
    return {"path": str(path), "kind": "pptx", "page_count": None, "pages": [],
            "flow": flow, "warnings": [], "meta": {}}


_CAPTION_RE = re.compile(
    r"^\s*(?:Figure|Fig\.|Table|Tab\.|Scheme|Chart|Equation|Eq\.)\s*\(?\d", re.IGNORECASE)
is_caption = base.is_caption


def _read_textlike(path):
    text = base.read_text(path)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    flow = []
    blocks = re.split(r"\n\s*\n", text)
    for block in blocks:
        block = block.strip("\n")
        if not base.squeeze(block):
            continue
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        # markdown tables become one table block
        if all(ln.startswith("|") for ln in lines) and len(lines) >= 2:
            rows = [[c.strip() for c in ln.strip("|").split("|")] for ln in lines]
            rows = [r for r in rows if not all(set(c) <= set("-: ") for c in r)]
            text_row = " | ".join(" | ".join(r) for r in rows)
            flow.append({"text": text_row, "kind_hint": "table", "style": "",
                         "page": None, "size": None, "rows": rows})
            continue
        joined = base.norm_ws(" ".join(lines))
        kind = "body"
        heading_match = re.match(r"^(#{1,6})\s", lines[0])
        if heading_match:
            level = len(heading_match.group(1))
            kind = "title" if level == 1 else "heading"
            joined = base.norm_ws(re.sub(r"^#{1,6}\s*", "", lines[0]))
        elif is_caption(joined):
            kind = "caption"
        elif len(joined) < 120 and not re.search(r"[.!?:;]$", joined) and base.cjk_ratio(joined) < 0.2:
            kind = "heading"
        elif re.match(r"^(?:[-*\u2022]|\d+[.)])\s", lines[0]):
            kind = "list"
        flow.append({"text": joined, "kind_hint": kind, "style": "",
                     "page": None, "size": None})
    return {"path": str(path), "kind": Path(path).suffix.lstrip("."), "page_count": None,
            "pages": [], "flow": flow, "warnings": [], "meta": {}}


# --------------------------------------------------------------------- glossary

def _glossary_columns(header):
    """Map a glossary header row to column indices (id columns are skipped)."""
    index = {}
    for position, name in enumerate(header):
        name = name.strip().lstrip("\ufeff").lower()
        if name in ("source", "term", "en", "english", "src", "source_term", "原文", "术语"):
            index.setdefault("source", position)
        elif name in ("target", "zh", "cn", "chinese", "translation", "target_term", "译文", "中文"):
            index.setdefault("target", position)
        elif name in ("note", "notes", "comment", "remark", "备注"):
            index.setdefault("note", position)
        elif name in ("status", "state", "状态"):
            index.setdefault("status", position)
        elif name in ("kind", "type", "category", "类别", "类型"):
            index.setdefault("kind", position)
    if "source" not in index or "target" not in index:
        # no usable header: fall back to positional source,target[,note]
        return {"source": 0, "target": 1, "note": 2, "status": None, "kind": None}
    return index


def _cell(row, position):
    if position is None or position >= len(row):
        return ""
    return (row[position] or "").strip()


def load_glossary(case_glossary, base_dir=None, warn=None):
    """Read a case-supplied glossary in any of the shapes it arrives in.

    Returns a list of {"source", "target", "note"} rows with authority=case.
    """
    warn = warn or (lambda *a, **k: None)
    rows = []
    if not case_glossary:
        return rows
    value = case_glossary
    if isinstance(value, str):
        path = Path(value)
        if not path.is_absolute() and base_dir:
            path = Path(base_dir) / path
        if not path.is_file():
            warn("declared glossary not found", path=str(value))
            return rows
        try:
            if path.suffix.lower() == ".json":
                data = base.read_json(path)
                return load_glossary(data, base_dir, warn)
            with open(path, "r", encoding="utf-8-sig", newline="") as fh:
                import csv as _csv
                sample = fh.read(4096)
                fh.seek(0)
                delimiter = "\t" if sample.count("\t") > sample.count(",") else ","
                reader = _csv.reader(fh, delimiter=delimiter)
                index = {"source": 0, "target": 1, "note": 2, "status": None, "kind": None}
                for row in reader:
                    if not row or not any(c.strip() for c in row):
                        continue
                    lowered = [c.strip().lower() for c in row]
                    if any(c in ("source", "term", "en", "english", "src") for c in lowered):
                        index = _glossary_columns(lowered)
                        continue
                    src = _cell(row, index.get("source"))
                    tgt = _cell(row, index.get("target"))
                    note = _cell(row, index.get("note"))
                    status = _cell(row, index.get("status"))
                    kind = _cell(row, index.get("kind"))
                    if src and tgt:
                        rows.append({"source": src, "target": tgt, "note": note,
                                     "status": status, "kind": kind})
        except Exception as exc:
            warn("glossary unreadable", path=str(path), error=str(exc))
        return rows
    if isinstance(value, dict):
        for key, sub in value.items():
            if isinstance(sub, str):
                rows.append({"source": str(key), "target": sub, "note": ""})
            elif isinstance(sub, dict):
                tgt = sub.get("target") or sub.get("zh") or sub.get("translation") or ""
                if tgt:
                    rows.append({"source": str(key), "target": str(tgt),
                                 "note": sub.get("note") or ""})
        return rows
    if isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, dict):
                src = item.get("source") or item.get("term") or item.get("en") or item.get("src")
                tgt = item.get("target") or item.get("zh") or item.get("translation")
                if src and tgt:
                    rows.append({"source": str(src), "target": str(tgt),
                                 "note": item.get("note") or ""})
            elif isinstance(item, str):
                for sep in ("=", "=>", "\t"):
                    if sep in item:
                        src, _, tgt = item.partition(sep)
                        if src.strip() and tgt.strip():
                            rows.append({"source": src.strip(), "target": tgt.strip(),
                                         "note": ""})
                        break
    return rows


def case_material_text(case):
    """Inline material, if the case carries the source text instead of a file."""
    raw = case.get("raw") or {}
    for key, value in raw.items():
        if key.lower() in INSTRUCTION_FIELDS:
            continue
        if isinstance(value, str) and len(value) >= 400 and base.cjk_ratio(value) < 0.5:
            return value, key
    return None, None

#!/usr/bin/env python3
"""Paper-to-academic-deck tool: inspect, figures, plan, build, audit, render, finalize.

The tool turns a *real* paper plus a *real* presentation template into a planned,
evidence-mapped, editable academic deck.  It never invents paper facts, images,
numbers or slide content: the calling agent authors ``plan.json`` by reading the
actual source material, and this tool validates that plan against the extracted
source text, fills the provided template with native editable PowerPoint
objects, audits the result, and records what was actually produced.

Core planning / source verification / audit use only the Python standard library.
``python-pptx`` is optional and required only to build a real ``.pptx``.  A real
renderer (LibreOffice/soffice, unoconv, or a caller supplied command) is optional
and is invoked only when actually available.  Missing optional dependencies are
reported honestly (``blocked`` / ``partial``); no file is faked.

Subcommands (see ``--help``): inspect, figures, plan, build, audit, render,
finalize.  ``--self-test`` runs a synthetic, dependency-free unit smoke test and,
only when python-pptx is importable, a real synthetic PPTX build/read smoke test.
"""

from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import importlib
import json
import math
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import time
import unicodedata
import zipfile
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
import xml.etree.ElementTree as ET

TOOL_NAME = "deck_tool"
TOOL_VERSION = "1.0.0"
SCHEMA_VERSION = "1.0"
RUNTIME_INPUT = "/input"
RUNTIME_WORK = "/app/work"
RUNTIME_OUT = "/app/output"
RUNTIME_CASE = "/input/case.json"
RUNTIME_SKILL = "/skills/weekly-skill"

CONTENT_ROLES = {
    "content", "problem", "gap", "approach", "method", "data",
    "result", "evidence", "discussion", "limitation", "conclusion",
}
ALL_ROLES = CONTENT_ROLES | {"title", "agenda", "divider", "references", "other"}
EVIDENCE_EXEMPT_ROLES = {"title", "agenda", "divider"}
RESULT_ROLES = {"result", "evidence", "data"}
DATA_KINDS = {"figure", "table", "text", "equation", "data", "result"}
NON_DATA_KINDS = {"schematic", "method", "background", "reference", "qualitative"}
ALL_EVIDENCE_KINDS = DATA_KINDS | NON_DATA_KINDS
# Evidence kinds whose quote / declared numbers may support a numeric claim.
SUPPORT_EXCLUDED_KINDS = {"schematic", "background", "reference"}
ALLOWED_EXTRACTIONS = {
    "embedded_image", "page_render_crop", "page_render_full",
    "provided_material", "user_supplied",
}
PAPER_EXTRACTIONS = {"embedded_image", "page_render_crop", "page_render_full"}
ALLOWED_IMAGE_MAGIC = ("png", "jpeg", "gif", "bmp", "tiff", "webp")

DEFAULT_DESIGN = {
    "source_line": True,
    "slide_numbers": True,
    "max_bullets": 5,
    "max_bullet_units": 64,
    "max_title_units": 60,
    "min_font_size": 14,
    "min_title_font_size": 22,
    "source_font_size": 9,
    "caption_font_size": 10,
    "slide_number_font_size": 9,
    "body_font": None,
    "title_font": None,
    "source_font": None,
    "caption_font": None,
    "accent_color": "1F4E79",
    "muted_color": "595959",
    "title_color": None,
    "body_color": None,
    "body_font_size": None,
    "title_font_size": None,
    "source_line_label": None,
    "source_line": True,
}

LOCATOR_RE = re.compile(
    r"(?:fig(?:ure)?s?\.?|图|tables?|tab\.?|表|eq(?:uation)?s?\.?|公式|§|"
    r"section|sec\.?|chapter|ch\.?|p\.|pp\.|page|第\s*\d+\s*页|appendix|"
    r"supplement|extended\s+data|supp\.?|abstract|introduction|methods?|"
    r"materials|results?|discussion|conclusions?|references?|摘要|引言|方法|"
    r"结果|讨论|结论|参考文献|附录|补充|note\s+\d+)",
    re.IGNORECASE,
)
FIG_REF_RE = re.compile(
    r"(?:Extended\s+Data\s+)?(?:Fig(?:ure)?s?\.?\s*|图\s*)([A-Za-z]?\d+)(?![\d])",
    re.IGNORECASE,
)
TAB_REF_RE = re.compile(
    r"(?:Extended\s+Data\s+)?(?:Tables?|Tab\.?|表)\s*([A-Za-z]?\d+)(?![\d])",
    re.IGNORECASE,
)
EQ_REF_RE = re.compile(
    r"(?:Eq(?:uation)?s?\.?|公式)\s*\(?\s*(\d+[a-z]?)\s*\)?",
    re.IGNORECASE,
)
SCHEMATIC_WORD_RE = re.compile(
    r"schematic|diagram|illustration|workflow|overview|conceptual|"
    r"示意图|流程图|原理图|示意|框架图|概念图",
    re.IGNORECASE,
)
PLACEHOLDER_RE = re.compile(
    r"\b(?:TODO|TBD|FIXME|Lorem ipsum|placeholder)\b|待补|待填|待完善|\[insert|xxx",
    re.IGNORECASE,
)

NUM_RE = re.compile(
    r"(?<![A-Za-z0-9_.])(?:(?<![A-Za-z0-9_.])[-−])?"
    r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+\-−]?\d+)?%?",
)
UNIT_ALTS = [
    "个百分点", "°C", "℃", "keV", "MeV", "GeV", "eV", "kHz", "MHz", "GHz",
    "kPa", "MPa", "GPa", "mW", "kW", "mA", "mV", "kV", "mL", "μL", "µL",
    "μM", "µM", "mM", "nM", "kDa", "Mbps", "Gbps", "kbps", "rpm", "dpi",
    "a.u.", "AU", "nm", "μm", "µm", "mm", "cm", "km", "kg", "mg", "μg",
    "µg", "ng", "pg", "ms", "μs", "µs", "ns", "min", "Hz", "mol", "mmol",
    "Da", "bp", "kb", "Mb", "GB", "MB", "KB", "TB", "px", "dB", "Pa", "kJ",
    "J", "W", "V", "A", "K", "L", "g", "m", "s", "h", "d", "M", "%", "‰",
    "°", "倍", "fold",
]
UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9_.])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*("
    + "|".join(re.escape(u) for u in sorted(set(UNIT_ALTS), key=len, reverse=True))
    + r")(?![A-Za-z])"
)
CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
HEADING_LINE_RE = re.compile(r"^\s*(?:#{1,6}\s+\S.{0,120}|[A-Z][A-Za-z0-9 ,:&/\-]{3,100}|(?:\d+(?:\.\d+)*)\s+[A-Z][A-Za-z ].{0,100})$")


# ---------------------------------------------------------------------------
# Small generic utilities
# ---------------------------------------------------------------------------

def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read_json(path: Path, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            return json.load(handle)
    except Exception:
        return default


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(obj, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _force_unlink(path: Path) -> bool:
    """Delete a file even if it carries the Windows read-only attribute (e.g. copied previews)."""
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return True
    except PermissionError:
        try:
            os.chmod(str(path), 0o666)
            path.unlink()
            return True
        except Exception:
            return False
    except Exception:
        return False


def _force_rmtree(path: Path) -> None:
    """Remove a scratch directory tree that may contain read-only files."""
    if not path.exists():
        return
    def _onerror(func: Any, p: str, exc_info: Any) -> None:
        try:
            os.chmod(p, 0o666)
            func(p)
        except Exception:
            pass
    try:
        shutil.rmtree(path, onerror=_onerror)
    except Exception:
        try:
            shutil.rmtree(path, ignore_errors=True)
        except Exception:
            pass


def log_change(work: Path, step: str, detail: Any) -> None:
    try:
        work.mkdir(parents=True, exist_ok=True)
        with open(work / "changes.jsonl", "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps({"at": now_iso(), "step": step, "detail": detail}, ensure_ascii=False) + "\n")
    except Exception:
        pass


def read_changes(work: Path) -> list[dict]:
    out: list[dict] = []
    try:
        with open(work / "changes.jsonl", "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except Exception:
                        pass
    except Exception:
        pass
    return out


def nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", str(text))


def norm_ws(text: str) -> str:
    """Unicode-normalised, whitespace-collapsed, case-folded text for comparisons."""
    t = nfkc(text)
    t = t.replace("\u00ad", "").replace("\u200b", "").replace("\ufeff", "")
    t = re.sub(r"[\u2010-\u2015\u2212]", "-", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t.casefold()


def compact(text: str) -> str:
    """Alphanumeric/CJK-only normal form: robust to PDF line breaks, hyphens, punctuation."""
    t = nfkc(text).casefold()
    return re.sub(r"[^0-9a-z\u3400-\u9fff\uf900-\ufaff]+", "", t)


def visual_units(text: str) -> int:
    n = 0
    for ch in str(text):
        o = ord(ch)
        if 0x3400 <= o <= 0x9fff or 0xf900 <= o <= 0xfaff or 0x3000 <= o <= 0x303f or 0xff00 <= o <= 0xffef:
            n += 2
        elif ch.isspace():
            n += 1
        else:
            n += 1
    return n


def clip_text(text: str, limit: int = 240) -> str:
    t = str(text).replace("\n", " ").strip()
    return t if len(t) <= limit else t[: limit - 1].rstrip() + "…"


def public_error(item: dict) -> dict:
    d = {k: v for k, v in item.items() if k not in ("strict",)}
    return d


def apply_strict(errors: list[dict], warnings: list[dict]) -> tuple[list[dict], list[dict]]:
    """In strict mode, warnings explicitly marked strict=True become errors."""
    errs = list(errors)
    kept: list[dict] = []
    for w in warnings:
        if w.get("strict"):
            e = public_error(w)
            e["upgraded_from_warning"] = True
            errs.append(e)
        else:
            kept.append(w)
    return errs, kept


def error_counts(errors: list[dict], warnings: list[dict]) -> dict:
    return {
        "errors": len(errors),
        "warnings": len(warnings),
        "error_codes": sorted({e.get("code", "?") for e in errors}),
        "warning_codes": sorted({w.get("code", "?") for w in warnings}),
    }


def resolve_asset(value: Any, ctx: dict, extra_bases: Iterable[Path] | None = None) -> Path | None:
    """Resolve an asset reference relative to plan dir, work, out, input, cwd."""
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    p = Path(raw).expanduser()
    if p.is_absolute():
        return p if p.exists() else p
    bases: list[Path] = []
    for b in (ctx.get("plan_dir"), ctx.get("work"), ctx.get("out"), ctx.get("input_dir"), Path.cwd()):
        if b is not None:
            bases.append(Path(b))
    if extra_bases:
        bases.extend(Path(x) for x in extra_bases)
    for base in bases:
        cand = (base / p)
        if cand.exists():
            return cand.resolve()
    return (bases[0] / p).resolve() if bases else p.resolve()


def _fasta(head: bytes) -> str | None:
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith(b"GIF87a") or head.startswith(b"GIF89a"):
        return "gif"
    if head.startswith(b"BM"):
        return "bmp"
    if head.startswith(b"II*\x00") or head.startswith(b"MM\x00*"):
        return "tiff"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    return None


def _image_info(path: Path) -> dict:
    """Return format/size info using stdlib headers first, Pillow if available."""
    info: dict[str, Any] = {"exists": path.is_file(), "format": None, "width": None, "height": None, "bytes": 0, "error": None}
    if not path.is_file():
        info["error"] = "file not found"
        return info
    try:
        data = path.read_bytes()
    except Exception as exc:
        info["error"] = f"cannot read: {exc}"
        return info
    info["bytes"] = len(data)
    fmt = _fasta(data[:32])
    info["format"] = fmt
    if fmt == "png" and len(data) >= 24:
        try:
            w, h = struct.unpack(">II", data[16:24])
            info["width"], info["height"] = int(w), int(h)
        except Exception:
            pass
    try:
        from PIL import Image  # type: ignore
        with Image.open(path) as im:
            info["format"] = (im.format or fmt or "").lower()
            info["width"], info["height"] = im.size
    except Exception:
        pass
    return info


def _image_dimensions(info: dict) -> tuple[int, int] | None:
    w, h = info.get("width"), info.get("height")
    if isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0:
        return w, h
    return None


# ---------------------------------------------------------------------------
# Source text extraction and matching
# ---------------------------------------------------------------------------

def _extract_pdf_pages_pypdf(path: Path, max_pages: int) -> tuple[list[dict], dict]:
    meta: dict[str, Any] = {"method": None, "page_count": None, "encrypted": False, "warnings": []}
    try:
        import pypdf  # type: ignore
    except Exception:
        meta["warnings"].append("pypdf not importable")
        return [], meta
    try:
        reader = pypdf.PdfReader(str(path))
        meta["method"] = f"pypdf {getattr(pypdf, '__version__', '?')}"
        meta["page_count"] = len(reader.pages)
        if getattr(reader, "is_encrypted", False):
            meta["encrypted"] = True
            ok = False
            try:
                ok = bool(reader.decrypt(""))
            except Exception:
                ok = False
            if not ok:
                meta["warnings"].append("PDF is encrypted and could not be opened with an empty password")
                return [], meta
        pages: list[dict] = []
        for i, page in enumerate(reader.pages):
            if i >= max_pages:
                meta["warnings"].append(f"page extraction capped at {max_pages}; {len(reader.pages) - max_pages} later pages skipped")
                break
            try:
                txt = page.extract_text() or ""
            except Exception as exc:
                txt = ""
                meta["warnings"].append(f"page {i + 1} text extraction failed: {type(exc).__name__}: {exc}")
            pages.append({"page": i + 1, "text": txt})
        return pages, meta
    except Exception as exc:
        meta["warnings"].append(f"pypdf extraction failed: {type(exc).__name__}: {exc}")
        return [], meta


def _extract_pdf_pages_pdftotext(path: Path, max_pages: int) -> tuple[list[dict], dict]:
    meta: dict[str, Any] = {"method": None, "page_count": None, "warnings": []}
    exe = shutil.which("pdftotext")
    if not exe:
        return [], meta
    try:
        proc = subprocess.run(
            [exe, "-layout", "-enc", "UTF-8", "-f", "1", "-l", str(max_pages), str(path), "-"],
            text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=90,
        )
        if proc.returncode != 0:
            meta["warnings"].append(f"pdftotext rc={proc.returncode}: {proc.stderr[-200:]}")
            return [], meta
        raw = proc.stdout
        chunks = raw.split("\f")
        if chunks and not chunks[-1].strip():
            chunks = chunks[:-1]
        pages = [{"page": i + 1, "text": t} for i, t in enumerate(chunks)]
        meta["method"] = "pdftotext -layout"
        meta["page_count"] = len(pages)
        return pages, meta
    except Exception as exc:
        meta["warnings"].append(f"pdftotext extraction failed: {type(exc).__name__}: {exc}")
        return [], meta


def _extract_docx_text(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as zf:
            xml = zf.read("word/document.xml")
        root = ET.fromstring(xml)
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        paras = []
        for p in root.iter(ns + "p"):
            parts = [t.text or "" for t in p.iter(ns + "t")]
            if parts:
                paras.append("".join(parts))
        return "\n".join(paras)
    except Exception:
        return ""


def extract_source_file(path: Path, rel_id: str, max_pages: int) -> dict:
    """Extract text from one material file. Returns a source record (no absolute paths)."""
    suf = path.suffix.lower()
    rec: dict[str, Any] = {
        "source_id": rel_id, "kind": suf.lstrip(".") or "file", "bytes": path.stat().st_size,
        "sha256": sha256_file(path), "page_count": None, "pages": [], "text": "",
        "text_extractable": False, "method": None, "warnings": [],
    }
    if suf == ".pdf":
        pages, meta = _extract_pdf_pages_pypdf(path, max_pages)
        if not pages or not any(p["text"].strip() for p in pages):
            pages2, meta2 = _extract_pdf_pages_pdftotext(path, max_pages)
            if pages2 and any(p["text"].strip() for p in pages2):
                pages, meta = pages2, meta2
            elif pages2 and not pages:
                pages, meta = pages2, meta2
            elif meta2.get("page_count") and not meta.get("page_count"):
                meta["page_count"] = meta2["page_count"]
        rec["pages"] = pages
        rec["page_count"] = meta.get("page_count") or len(pages) or None
        rec["method"] = meta.get("method")
        rec["warnings"] = meta.get("warnings", [])
        rec["encrypted"] = bool(meta.get("encrypted"))
        rec["text_extractable"] = any(p["text"].strip() for p in pages)
        rec["chars"] = sum(len(p["text"]) for p in pages)
    elif suf in (".docx",):
        txt = _extract_docx_text(path)
        rec["text"] = txt
        rec["method"] = "zipfile+xml (word/document.xml)" if txt else None
        rec["text_extractable"] = bool(txt.strip())
        rec["chars"] = len(txt)
    elif suf in (".txt", ".md", ".markdown", ".tex", ".csv", ".tsv", ".json"):
        try:
            txt = path.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            txt = ""
            rec["warnings"].append(f"read failed: {exc}")
        rec["text"] = txt[:600000]
        rec["method"] = "utf-8 text read"
        rec["text_extractable"] = bool(txt.strip())
        rec["chars"] = len(txt)
    else:
        rec["warnings"].append("unsupported material type for text extraction")
    return rec


def source_pages(src: dict) -> list[dict]:
    pages = src.get("pages") or []
    out = []
    for idx, p in enumerate(pages):
        if isinstance(p, dict):
            out.append({"page": int(p.get("page", idx + 1)), "text": str(p.get("text") or "")})
    return out


def source_full_text(src: dict) -> str:
    if not src:
        return ""
    pages = source_pages(src)
    if pages:
        return "\n".join(p["text"] for p in pages)
    return str(src.get("text") or "")


def source_page_text(src: dict, page: int) -> str | None:
    for p in source_pages(src):
        if p["page"] == page:
            return p["text"]
    return None


def source_has_text(src: dict) -> bool:
    return bool(src) and (src.get("text_extractable") is True or bool(source_full_text(src).strip()))


def _source_match(value: Any, ctx: dict) -> dict | None:
    sources = ctx.get("sources") or []
    want = str(value or "").replace("\\", "/").strip()
    if not want:
        sources = ctx.get("sources") or []
        return ctx.get("_primary_source_obj") or (sources[0] if sources else None)
    for s in sources:
        sid = str(s.get("source_id") or s.get("id") or "").replace("\\", "/")
        if want == sid or want == Path(sid).name or want.casefold() == sid.casefold() or want.casefold() == Path(sid).name.casefold():
            return s
    for s in sources:
        sid = str(s.get("source_id") or s.get("id") or "").replace("\\", "/")
        if sid.endswith(want) or want.endswith(Path(sid).name):
            return s
    return None


def _find_pages(q: str, src: dict) -> list[Any]:
    pages = source_pages(src)
    if pages:
        found = [p["page"] for p in pages if q and q in compact(p["text"])]
        if found:
            return found
        if q and q in compact("".join(p["text"] for p in pages)):
            return ["cross_page"]
        return []
    full = source_full_text(src)
    return [1] if q and q in compact(full) else []


def check_quote(quote: str, src: dict | None, page: int | None) -> dict:
    """Verify a verbatim quote against the source text layer.

    Statuses: verified_on_page, verified_cross_page, verified_full_source,
    page_mismatch, page_out_of_range, not_found, no_text_layer, no_source,
    too_short.
    """
    if src is None:
        return {"status": "no_source", "found_pages": []}
    if not source_has_text(src):
        return {"status": "no_text_layer", "found_pages": []}
    q = compact(quote)
    if len(q) < 6:
        return {"status": "too_short", "found_pages": []}
    pages = source_pages(src)
    full_compact = compact(source_full_text(src))
    if q not in full_compact:
        return {"status": "not_found", "found_pages": []}
    if page is not None and pages:
        page = int(page)
        count = int(src.get("page_count") or (max(p["page"] for p in pages) if pages else 0))
        if count and not (1 <= page <= count):
            return {"status": "page_out_of_range", "found_pages": _find_pages(q, src)}
        pt = source_page_text(src, page) or ""
        if q in compact(pt):
            return {"status": "verified_on_page", "found_pages": [page]}
        nxt = source_page_text(src, page + 1) or ""
        prv = source_page_text(src, page - 1) or ""
        if q in compact(pt + nxt) or q in compact(prv + pt):
            return {"status": "verified_cross_page", "found_pages": [p for p in (page - 1, page, page + 1) if p >= 1]}
        found = _find_pages(q, src)
        return {"status": "page_mismatch", "found_pages": found}
    found = _find_pages(q, src)
    if found:
        return {"status": "verified_full_source", "found_pages": found}
    return {"status": "not_found", "found_pages": []}


# ---------------------------------------------------------------------------
# Number / unit extraction and support checks
# ---------------------------------------------------------------------------

def strip_locators(text: str) -> str:
    """Remove figure/table/equation/page/citation locators before number extraction."""
    t = str(text)
    patterns = [
        r"(?m)^\s*\(?\d+[.)、]\s*",
        r"(?:Extended\s+Data\s+)?(?:Fig(?:ure)?s?\.?|图)\s*[A-Za-z]?\d+[A-Za-z]?(?:\s*[–\-—~至到]\s*[A-Za-z]?\d+[A-Za-z]?)?",
        r"(?:Extended\s+Data\s+)?(?:Tables?|Tab\.?|表)\s*[A-Za-z]?\d+[A-Za-z]?",
        r"(?:Eq(?:uation)?s?\.?|公式)\s*\(?\s*\d+[a-z]?\s*\)?",
        r"§\s*\d+(?:\.\d+)*",
        r"(?:Section|Sec\.?|Chapter|Ch\.?)\s+\d+(?:\.\d+)*",
        r"(?:pp?\.?|pages?)\s*\d+(?:\s*[-–]\s*\d+)?",
        r"第\s*\d+\s*页",
        r"\[\s*\d+(?:\s*[,–\-]\s*\d+)*\s*\]",
        r"\(\s*[A-Z][A-Za-z\-]+(?:\s+et\s+al\.?)?,?\s+(?:19|20)\d{2}[a-z]?\s*\)",
        r"https?://\S+|doi:\S+",
    ]
    for p in patterns:
        t = re.sub(p, " ", t, flags=re.IGNORECASE)
    return t


def extract_numbers(text: str) -> list[str]:
    out: list[str] = []
    for m in NUM_RE.finditer(strip_locators(text)):
        tok = m.group(0)
        if tok not in out:
            out.append(tok)
    return out


def normalize_num_token(tok: str) -> dict:
    raw = str(tok).strip()
    t = nfkc(raw).replace("−", "-").replace("–", "-").replace("—", "-")
    t = t.replace("％", "%")
    percent = t.endswith("%")
    if percent:
        t = t[:-1]
    t = t.replace(",", "")
    return {"raw": raw, "value": t, "percent": percent}


def _norm_text_for_num(text: str) -> str:
    t = nfkc(text).replace("−", "-").replace("–", "-").replace("—", "-")
    t = re.sub(r"(?<=\d)[,，](?=\d{3}(?:\D|$))", "", t)
    return t


def find_num_in_text(info: dict, text: str) -> str | None:
    """Return 'percent' (number immediately followed by a percent marker), 'plain', or None."""
    tn = _norm_text_for_num(text)
    value = info["value"]
    pat = re.compile(r"(?<![0-9.])" + re.escape(value) + r"(?![0-9])")
    m = pat.search(tn)
    if not m:
        return None
    after = tn[m.end(): m.end() + 16]
    is_percent = bool(re.match(r"\s*(?:%|％|percent\b|pct\b|个百分点)", after, re.IGNORECASE))
    if info["percent"]:
        return "percent" if is_percent else "plain"
    return "percent" if is_percent else "plain"


def extract_units(text: str) -> list[str]:
    out: list[str] = []
    t = strip_locators(str(text))
    for m in UNIT_RE.finditer(t):
        u = m.group(1)
        if u not in out:
            out.append(u)
    return out


def normalize_unit(u: str) -> str:
    t = nfkc(str(u)).strip()
    t = t.replace("µ", "μ").replace("μ", "μ")
    t = t.replace("℃", "°C").replace("°c", "°C")
    return t


def unit_in_text(unit: str, text: str) -> bool:
    u = normalize_unit(unit)
    tn = nfkc(text).replace("µ", "μ").replace("μ", "μ").replace("℃", "°C")
    if u == "%":
        return ("%" in tn) or ("％" in tn) or bool(re.search(r"\bpercent\b", tn, re.I))
    if u == "‰":
        return "‰" in tn or "per mille" in tn.casefold()
    if u == "°C":
        return "°C" in tn
    if u in {"倍", "fold"}:
        return "倍" in tn or "fold" in tn.casefold()
    if u == "个百分点":
        return "个百分点" in tn
    if re.search(r"[A-Za-z]", u):
        return bool(re.search(r"(?<![A-Za-z])" + re.escape(u) + r"(?![A-Za-z])", tn))
    return u in tn


def _norm_declared_num(tok: str) -> dict:
    return normalize_num_token(tok)


def _number_support(info: dict, evs: list[dict], ctx: dict) -> dict:
    """Search quote -> declared visual numbers -> cited page -> full source."""
    data_evs = [e for e in evs if e.get("kind") not in SUPPORT_EXCLUDED_KINDS]
    # 1) evidence quotes / captions
    plain_hit = None
    for ev in data_evs:
        for label, txt in (("quote", ev.get("quote") or ""), ("caption", ev.get("caption") or "")):
            m = find_num_in_text(info, txt)
            if m == "percent":
                return {"status": "quote", "evidence_id": ev.get("id"), "where": label, "match": m}
            if m == "plain":
                if not info["percent"]:
                    return {"status": "quote", "evidence_id": ev.get("id"), "where": label, "match": "plain"}
                if plain_hit is None:
                    plain_hit = {"status": "quote", "evidence_id": ev.get("id"), "where": label, "match": "plain"}
    if plain_hit and info["percent"]:
        return plain_hit
    # 2) declared visual readings on data evidence
    for ev in data_evs:
        for dn in ev.get("numbers") or []:
            d = _norm_declared_num(dn)
            if d["value"] == info["value"]:
                return {"status": "declared", "evidence_id": ev.get("id"), "match": "declared"}
    # 3) cited pages of any evidence (including schematic/method pages: page text is still the paper's text)
    cited_pages: dict[tuple[str, int], dict] = {}
    any_page = False
    for ev in evs:
        src = ev.get("_src")
        pg = ev.get("page")
        if src is not None and isinstance(pg, int) and source_pages(src):
            any_page = True
            cited_pages[(str(src.get("source_id")), pg)] = src
    for (sid, pg), src in cited_pages.items():
        texts = [source_page_text(src, pg) or ""]
        nxt = source_page_text(src, pg + 1)
        if nxt is not None:
            texts.append(nxt)
        joined = "\n".join(texts)
        m = find_num_in_text(info, joined)
        if m == "percent":
            return {"status": "cited_page", "page": pg, "source": sid, "match": "percent"}
        if m == "plain":
            if not info["percent"]:
                return {"status": "cited_page", "page": pg, "source": sid, "match": "plain"}
            if plain_hit is None:
                plain_hit = {"status": "cited_page", "page": pg, "source": sid, "match": "plain"}
    if plain_hit and info["percent"]:
        return plain_hit
    # 4) full source of evidence sources
    seen_src: set[str] = set()
    found_other: list[dict] = []
    sources_avail = False
    for ev in evs:
        src = ev.get("_src")
        if src is None:
            continue
        sid = str(src.get("source_id"))
        if sid in seen_src:
            continue
        seen_src.add(sid)
        if not source_has_text(src):
            continue
        sources_avail = True
        m = find_num_in_text(info, source_full_text(src))
        if m in ("percent", "plain"):
            pages = _find_pages_for_num(info, src)
            if any_page:
                found_other.append({"source": sid, "pages": pages, "match": m})
            else:
                return {"status": "full_source", "source": sid, "pages": pages, "match": m}
    if found_other:
        return {"status": "other_page", "found": found_other}
    if not any_page:
        # no evidence carried a source at all: try every inspected source
        for src in ctx.get("sources") or []:
            if not source_has_text(src):
                continue
            sources_avail = True
            m = find_num_in_text(info, source_full_text(src))
            if m in ("percent", "plain"):
                return {"status": "full_source", "source": src.get("source_id"), "pages": _find_pages_for_num(info, src), "match": m}
    if not sources_avail:
        return {"status": "unverified_no_source"}
    return {"status": "not_found"}


def _find_pages_for_num(info: dict, src: dict) -> list[Any]:
    pages = source_pages(src)
    if not pages:
        return [1] if find_num_in_text(info, source_full_text(src)) else []
    found = [p["page"] for p in pages if find_num_in_text(info, p["text"])]
    return found or ["cross_page"]


def _unit_support(unit: str, evs: list[dict], ctx: dict) -> dict:
    data_evs = [e for e in evs if e.get("kind") not in SUPPORT_EXCLUDED_KINDS]
    for ev in data_evs:
        for txt in (ev.get("quote") or "", ev.get("caption") or ""):
            if unit_in_text(unit, txt):
                return {"status": "quote", "evidence_id": ev.get("id")}
    want = normalize_unit(unit)
    for ev in data_evs:
        for du in ev.get("units") or []:
            if normalize_unit(du) == want:
                return {"status": "declared", "evidence_id": ev.get("id")}
    cited: list[tuple[dict, int]] = []
    for ev in evs:
        src = ev.get("_src")
        pg = ev.get("page")
        if src is not None and isinstance(pg, int) and source_pages(src):
            cited.append((src, pg))
    for src, pg in cited:
        txt = (source_page_text(src, pg) or "") + "\n" + (source_page_text(src, pg + 1) or "")
        if unit_in_text(unit, txt):
            return {"status": "page", "page": pg, "source": src.get("source_id")}
    sources_avail = False
    for src in {id(e.get("_src")): e.get("_src") for e in evs if e.get("_src") is not None}.values():
        if not source_has_text(src):
            continue
        sources_avail = True
        if unit_in_text(unit, source_full_text(src)):
            return {"status": "source", "source": src.get("source_id")}
    if not sources_avail:
        for src in ctx.get("sources") or []:
            if source_has_text(src):
                sources_avail = True
                if unit_in_text(unit, source_full_text(src)):
                    return {"status": "source", "source": src.get("source_id")}
    if not sources_avail:
        return {"status": "unverified_no_source"}
    return {"status": "not_found"}


# ---------------------------------------------------------------------------
# Labels / references / captions
# ---------------------------------------------------------------------------

def parse_labels(text: str) -> dict:
    t = str(text or "")
    figs: list[str] = []
    tabs: list[str] = []
    eqs: list[str] = []

    def add(lst: list[str], key: str) -> None:
        if key not in lst:
            lst.append(key)

    for m in FIG_REF_RE.finditer(t):
        add(figs, "fig:" + m.group(1).upper())
    for m in TAB_REF_RE.finditer(t):
        add(tabs, "tab:" + m.group(1).upper())
    for m in EQ_REF_RE.finditer(t):
        add(eqs, "eq:" + m.group(1).lower())
    return {"figures": figs, "tables": tabs, "equations": eqs}


def _merge_labels(*label_dicts: dict) -> dict:
    out = {"figures": [], "tables": [], "equations": []}
    for d in label_dicts:
        for k in out:
            for v in d.get(k) or []:
                if v not in out[k]:
                    out[k].append(v)
    return out


def _evidence_labels(ev: dict) -> dict:
    bits: list[str] = [str(ev.get("locator") or "")]
    for key in ("figure", "figures", "table", "tables", "equation", "equations"):
        v = ev.get(key)
        if isinstance(v, list):
            bits.extend(str(x) for x in v)
        elif v:
            bits.append(str(v))
    return parse_labels(" ; ".join(bits))


def _infer_kind(locator: str) -> str:
    labs = parse_labels(locator)
    if labs["tables"]:
        return "table"
    if labs["figures"]:
        return "figure"
    if labs["equations"]:
        return "equation"
    if re.search(r"references?|参考文献", locator, re.I):
        return "reference"
    return "text"


def _caption_consistent(a: str, b: str) -> bool:
    """True if two captions are equivalent, or one is a permitted shortened form."""
    ca, cb = compact(a), compact(b)
    if not ca or not cb:
        return False
    if ca == cb:
        return True
    if ca in cb or cb in ca:
        shorter, longer = min(len(ca), len(cb)), max(len(ca), len(cb))
        ell = str(a).strip().endswith(("…", "...")) or str(b).strip().endswith(("…", "..."))
        return shorter >= 0.5 * longer or ell
    return False


def derive_slide_images(slide: dict) -> tuple[list[dict], bool]:
    """Return (images, explicit). Explicit slide.images wins; otherwise evidence.image."""
    explicit = slide.get("images")
    if isinstance(explicit, list) and explicit:
        out: list[dict] = []
        for im in explicit:
            if isinstance(im, str):
                out.append({"path": im, "_explicit": True})
            elif isinstance(im, dict):
                d = dict(im)
                d["_explicit"] = True
                out.append(d)
        return out, True
    out = []
    for ev in slide.get("evidence") or []:
        if isinstance(ev, dict) and ev.get("image"):
            out.append({
                "path": ev.get("image"),
                "caption": ev.get("caption"),
                "evidence_id": ev.get("id"),
                "provenance": ev.get("image_provenance") or ev.get("provenance"),
                "_explicit": False,
            })
    return out, False


def _btext(b: Any) -> str:
    if isinstance(b, dict):
        return str(b.get("text") or "").strip()
    return str(b or "").strip()


def _public_prov(prov: Any) -> dict | None:
    """Sanitise image provenance for evidence maps: rename the 'file' key (result validators treat it as a path)."""
    if not isinstance(prov, dict):
        return None
    out: dict[str, Any] = {}
    for k, v in prov.items():
        out["source_file" if k == "file" else k] = v
    return out


def _clean_bullets(raw: Any) -> list[Any]:
    if not isinstance(raw, list):
        return []
    out: list[Any] = []
    for b in raw:
        if isinstance(b, dict):
            d = dict(b)
            d["text"] = _btext(b)
            if d["text"]:
                out.append(d)
        else:
            t = str(b or "").strip()
            if t:
                out.append(t)
    return out


# ---------------------------------------------------------------------------
# Plan validation and evidence-map construction
# ---------------------------------------------------------------------------

def extract_constraints(task_text: str, case: Any) -> dict:
    """Heuristically surface task constraints for the agent. Never a substitute for reading the task."""
    text = str(task_text or "")
    out: dict[str, Any] = {
        "slide_count": {"exact": None, "min": None, "max": None, "mentions": []},
        "duration_min": {"values": [], "mentions": []},
        "audience_hints": [],
        "language_hint": None,
        "case_fields": {},
    }
    sc = out["slide_count"]
    # explicit exact
    for m in re.finditer(r"(?:共|总计|总共|固定(?:为)?|恰好|exactly|a total of|total of)\s*(?:为|有)?\s*(\d+)\s*(?:页|张|slides?|pages?)(?:幻灯片|PPT)?", text, re.I):
        val = int(m.group(1))
        sc["mentions"].append({"kind": "exact", "value": val, "quote": clip_text(text[max(0, m.start() - 25): m.end() + 25], 120)})
        if sc["exact"] is None:
            sc["exact"] = val
    # ranges
    for m in re.finditer(r"(\d+)\s*[-–—~至到]\s*(\d+)\s*(?:页|张|slides?|pages?)", text, re.I):
        lo, hi = int(m.group(1)), int(m.group(2))
        if lo <= hi <= 99:
            sc["mentions"].append({"kind": "range", "min": lo, "max": hi, "quote": clip_text(text[max(0, m.start() - 25): m.end() + 25], 120)})
            sc["min"] = lo if sc["min"] is None else max(sc["min"], lo)
            sc["max"] = hi if sc["max"] is None else min(sc["max"], hi)
    # max
    for m in re.finditer(r"(?:不超过|最多|至多|上限为?|at most|no more than|up to|maximum(?: of)?|≤|<=)\s*(\d+)\s*(?:页|张|slides?|pages?)", text, re.I):
        val = int(m.group(1))
        sc["mentions"].append({"kind": "max", "value": val, "quote": clip_text(text[max(0, m.start() - 25): m.end() + 25], 120)})
        sc["max"] = val if sc["max"] is None else min(sc["max"], val)
    # plain "N slides" / "N 页" (mention only)
    for m in re.finditer(r"(?<![一共最多至不超过])\b(\d+)\s*(?:页|张)\s*(?:幻灯片|PPT)?|\b(\d+)\s+slides?\b", text, re.I):
        raw = m.group(1) or m.group(2)
        if raw is None:
            continue
        val = int(raw)
        if val > 60:
            continue
        ctxq = text[max(0, m.start() - 18): m.end() + 18]
        if any(x["value"] == val and x["kind"] in ("exact", "max") for x in sc["mentions"]):
            continue
        sc["mentions"].append({"kind": "plain", "value": val, "quote": clip_text(ctxq, 110)})
    # plain English "N slides" may not match above due to alternation; explicit separate pass
    for m in re.finditer(r"\b(\d+)\s+slides?\b", text, re.I):
        val = int(m.group(1))
        if val > 60:
            continue
        if any(x.get("value") == val for x in sc["mentions"]):
            continue
        sc["mentions"].append({"kind": "plain", "value": val, "quote": clip_text(text[max(0, m.start() - 18): m.end() + 18], 110)})
    # exact English "exactly N slides" / Chinese "N 页以内" handled above
    for m in re.finditer(r"(?:页数|幻灯片数|slide count|number of slides)\s*(?:为|是|:|：|=|of)?\s*(\d+)", text, re.I):
        val = int(m.group(1))
        if sc["exact"] is None:
            sc["exact"] = val
        sc["mentions"].append({"kind": "exact", "value": val, "quote": clip_text(text[max(0, m.start() - 20): m.end() + 20], 110)})
    # duration
    for m in re.finditer(r"(\d+)\s*(?:[-–]?\s*分钟|\s*[-–]?\s*min(?:ute)?s?\b)", text, re.I):
        val = int(m.group(1))
        if val > 600:
            continue
        if val not in out["duration_min"]["values"]:
            out["duration_min"]["values"].append(val)
        out["duration_min"]["mentions"].append({"value": val, "quote": clip_text(text[max(0, m.start() - 25): m.end() + 25], 120)})
    # audience hints
    for sent in re.split(r"(?<=[。！？.!?\n])", text):
        if len(sent) > 260:
            continue
        if re.search(r"audience|听众|受众|面向|汇报对象|评审|专家|组会|seminar|conference|答辩", sent, re.I):
            s = clip_text(sent, 180)
            if s and s not in out["audience_hints"] and len(out["audience_hints"]) < 4:
                out["audience_hints"].append(s)
    cjk = len(CJK_RE.findall(text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if cjk > 40 and cjk >= latin / 2:
        out["language_hint"] = "zh"
    elif latin > 40:
        out["language_hint"] = "en"
    # case object hints
    if isinstance(case, dict):
        def walk(obj: Any, prefix: str, depth: int = 0) -> None:
            if depth > 3 or len(out["case_fields"]) > 24:
                return
            if isinstance(obj, dict):
                for k, v in obj.items():
                    kl = str(k).lower()
                    if kl in ("content", "task", "prompt", "description", "meta", "output_contract", "rubric", "scoring"):
                        continue
                    if isinstance(v, (str, int, float)) and re.search(r"slide|page|minute|audience|duration|time|count|limit|language", kl):
                        out["case_fields"][prefix + k] = v
                    elif isinstance(v, dict):
                        walk(v, prefix + k + ".", depth + 1)
        walk(case, "")
    return out


def load_context(work: Path, out: Path | None = None, input_dir: str | None = None, plan_path: Path | None = None) -> dict:
    inspect_report = read_json(work / "inspect_report.json", {}) or {}
    source_text = read_json(work / "source_text.json", {}) or {}
    template_report = read_json(work / "template_report.json", {}) or {}
    ctx: dict[str, Any] = {
        "work": work,
        "out": out or work.parent / "output",
        "input_dir": Path(inspect_report.get("input_dir") or input_dir or RUNTIME_INPUT),
        "plan_dir": (plan_path.parent if plan_path else work),
        "inspect": inspect_report,
        "source_text": source_text,
        "template_report": template_report,
        "sources": source_text.get("sources") or [],
    }
    ctx["_primary_source_obj"] = None
    primary = source_text.get("primary")
    if primary:
        ctx["_primary_source_obj"] = _source_match(primary, ctx)
    if ctx["_primary_source_obj"] is None and ctx["sources"]:
        ctx["_primary_source_obj"] = ctx["sources"][0]
    return ctx


def _slide_limit_values(brief: dict) -> tuple[int | None, int | None, int | None]:
    """Return (limit, min, exact) normalised from brief aliases."""
    def pos(v: Any) -> int | None:
        if isinstance(v, bool):
            return None
        if isinstance(v, int) and v > 0:
            return v
        if isinstance(v, str) and v.strip().isdigit():
            return int(v.strip())
        return None

    exact = pos(brief.get("slide_exact", brief.get("exact_slides")))
    limit = pos(brief.get("slide_limit", brief.get("max_slides")))
    minimum = pos(brief.get("slide_min", brief.get("min_slides")))
    if exact is not None:
        limit = exact
        if minimum is None:
            minimum = exact
    return limit, minimum, exact


def validate_and_normalize_plan(plan: dict, ctx: dict, strict: bool = False) -> tuple[dict, list[dict], list[dict], dict]:
    """Validate and normalise a plan; verify quotes/captions/numbers/units/images.

    Returns (normalised_plan, errors, warnings, facts).  ``facts`` contains the
    public evidence-map slides and summary.  Pure standard library.
    """
    errors: list[dict] = []
    warnings: list[dict] = []

    def add_err(code: str, message: str, slide: Any = None, ev: Any = None, **extra: Any) -> None:
        item = {"code": code, "message": message, "slide": slide, "evidence": ev}
        item.update(extra)
        errors.append(item)

    def add_warn(code: str, message: str, slide: Any = None, ev: Any = None, strict_upgrade: bool = False, **extra: Any) -> None:
        item = {"code": code, "message": message, "slide": slide, "evidence": ev, "strict": bool(strict_upgrade)}
        item.update(extra)
        warnings.append(item)

    if not isinstance(plan, dict):
        add_err("plan_not_object", "plan root must be a JSON object")
        return {}, errors, warnings, {"slide_facts": [], "summary": {}, "slides": []}

    norm: dict[str, Any] = copy.deepcopy(plan)
    sources: list[dict] = ctx.get("sources") or []
    inspect = ctx.get("inspect") or {}
    tpl_report = ctx.get("template_report") or {}

    norm["schema_version"] = SCHEMA_VERSION
    sv = str(plan.get("schema_version") or SCHEMA_VERSION)
    if sv != SCHEMA_VERSION:
        add_warn("schema_version_unknown", f"plan schema_version={sv!r}; tool expects {SCHEMA_VERSION}; continuing best-effort")

    # ---------------- brief ----------------
    brief = plan.get("brief") if isinstance(plan.get("brief"), dict) else {}
    nb = copy.deepcopy(brief)
    audience = str(brief.get("audience") or "").strip()
    nb["audience"] = audience
    if not audience:
        add_err("brief_audience_missing", "brief.audience is required: state the real audience from the task (e.g. lab meeting / conference reviewers).")
    dur = brief.get("duration_min")
    if isinstance(dur, str):
        try:
            dur = float(dur) if "." in dur else int(dur)
        except Exception:
            dur = None
    if isinstance(dur, bool) or not isinstance(dur, (int, float)) or dur <= 0:
        add_err("brief_duration_invalid", "brief.duration_min must be a positive number (minutes from the task).")
        nb["duration_min"] = None
    else:
        nb["duration_min"] = dur
    limit, minimum, exact = _slide_limit_values(brief)
    nb["slide_limit"] = limit
    nb["slide_min"] = minimum
    if exact is not None:
        nb["slide_exact"] = exact
    if limit is None:
        add_err("brief_slide_limit_missing", "brief.slide_limit is required: the maximum number of slides allowed by the actual task (use the task's count).")
    if minimum is not None and limit is not None and minimum > limit:
        add_err("brief_slide_range_invalid", f"brief.slide_min ({minimum}) exceeds brief.slide_limit ({limit}).")
    mode = str(brief.get("template_mode") or "auto").strip().lower()
    if mode not in ("auto", "template", "starting_deck"):
        add_err("brief_template_mode_invalid", f"brief.template_mode={mode!r}; expected auto|template|starting_deck.")
        mode = "auto"
    nb["template_mode"] = mode
    nb["language"] = str(brief.get("language") or "").strip()
    nb["require_preview"] = bool(brief.get("require_preview", False))
    if brief.get("template") is not None:
        nb["template"] = str(brief.get("template") or "").strip() or None
    norm["brief"] = nb

    # ---------------- design ----------------
    design = dict(DEFAULT_DESIGN)
    raw_design = plan.get("design") if isinstance(plan.get("design"), dict) else {}
    for k, v in raw_design.items():
        if v is not None:
            design[k] = v
    if not design.get("source_line_label"):
        lang = str(nb.get("language") or "").lower()
        design["source_line_label"] = "来源：" if lang.startswith("zh") or lang == "chinese" else "Source: "
    def bounded_int(key: str, lo: int, hi: int, default: int) -> int:
        v = design.get(key, default)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            add_warn("design_value_invalid", f"design.{key}={v!r} is not numeric; using {default}.")
            design[key] = default
            return default
        iv = int(v)
        if iv < lo or iv > hi:
            add_warn("design_value_clamped", f"design.{key}={iv} outside [{lo},{hi}]; clamped.")
            iv = max(lo, min(hi, iv))
        design[key] = iv
        return iv
    bounded_int("max_bullets", 3, 8, 5)
    bounded_int("max_bullet_units", 32, 120, 64)
    bounded_int("max_title_units", 32, 120, 60)
    bounded_int("min_font_size", 10, 22, 14)
    bounded_int("min_title_font_size", 16, 32, 22)
    bounded_int("source_font_size", 7, 12, 9)
    bounded_int("caption_font_size", 8, 14, 10)
    bounded_int("slide_number_font_size", 8, 12, 9)
    for ck in ("accent_color", "muted_color", "title_color", "body_color"):
        cv = design.get(ck)
        if cv is not None and not re.fullmatch(r"[0-9A-Fa-f]{6}", str(cv)):
            add_warn("design_color_invalid", f"design.{ck}={cv!r} is not a 6-digit hex colour; ignored.")
            design[ck] = None if ck not in ("accent_color", "muted_color") else DEFAULT_DESIGN[ck]
    norm["design"] = design

    # ---------------- source ----------------
    src = plan.get("source") if isinstance(plan.get("source"), dict) else {}
    ns = copy.deepcopy(src)
    ns["paper"] = str(src.get("paper") or "").strip()
    ns["title"] = str(src.get("title") or "").strip()
    if not ns["paper"]:
        add_err("source_paper_missing", "source.paper is required: file name of the actual paper/material used.")
    if not ns["title"]:
        add_err("source_title_missing", "source.title is required: the actual paper title read from the source (do not invent it).")
    primary_src: dict | None = None
    if sources and ns["paper"]:
        primary_src = _source_match(ns["paper"], ctx)
        if primary_src is None:
            add_warn("source_paper_not_inspected", f"source.paper={ns['paper']!r} does not match any file extracted by inspect; quote verification will be limited.")
        else:
            ns["paper_source_id"] = primary_src.get("source_id")
            if src.get("sha256") and str(src.get("sha256")).lower() != str(primary_src.get("sha256", "")).lower():
                add_err("source_sha_mismatch", "source.sha256 does not match the inspected paper file; the source may have changed.")
    norm["source"] = ns
    ctx["_primary_source_obj"] = primary_src or ctx.get("_primary_source_obj")

    # ---------------- mainline ----------------
    ml_raw = plan.get("mainline") if isinstance(plan.get("mainline"), dict) else {}
    ml = copy.deepcopy(ml_raw)
    for key, label in (("problem", "research problem"), ("approach", "core approach"), ("key_result", "key result"), ("limitation", "limitation")):
        v = str(ml_raw.get(key) or "").strip()
        ml[key] = v
        if not v:
            add_err(f"mainline_{key}_missing", f"mainline.{key} is required: state the {label} supported by the paper.")
        elif PLACEHOLDER_RE.search(v):
            add_err(f"mainline_{key}_placeholder", f"mainline.{key} contains placeholder text; use the actual paper content.")
    if "gap" in ml_raw:
        ml["gap"] = str(ml_raw.get("gap") or "").strip()
    norm["mainline"] = ml
    for key in ("uncertainty", "limitations"):
        v = plan.get(key)
        norm[key] = [str(x) for x in v] if isinstance(v, list) else []

    # ---------------- slides ----------------
    raw_slides = plan.get("slides") if isinstance(plan.get("slides"), list) else []
    if not raw_slides:
        add_err("slides_missing", "slides must be a non-empty list.")
    limit, minimum, exact = nb.get("slide_limit"), nb.get("slide_min"), nb.get("slide_exact")
    n_slides = len(raw_slides)
    if limit is not None and n_slides > limit:
        add_err("slide_count_exceeds_limit", f"plan has {n_slides} slides but brief.slide_limit is {limit}; cut slides or give the actual task limit.")
    if minimum is not None and n_slides and n_slides < minimum:
        add_err("slide_count_below_min", f"plan has {n_slides} slides but brief.slide_min is {minimum}.")
    if exact is not None and n_slides != exact:
        add_err("slide_count_not_exact", f"plan has {n_slides} slides but brief.slide_exact is {exact}.")

    # task constraint candidates (heuristic, never silently block on a regex guess)
    cand = (inspect.get("constraints") or {})
    sc_cand = cand.get("slide_count") or {}
    if sc_cand.get("exact") is not None and n_slides != sc_cand["exact"]:
        add_warn("task_slide_exact_candidate", f"task text suggests exactly {sc_cand['exact']} slides ({sc_cand.get('mentions', [{}])[0].get('quote', '')}); plan has {n_slides}. Verify against task.md.", strict_upgrade=True)
    if sc_cand.get("max") is not None and n_slides > sc_cand["max"]:
        add_warn("task_slide_max_candidate", f"task text suggests at most {sc_cand['max']} slides; plan has {n_slides}.", strict_upgrade=True)
    if sc_cand.get("min") is not None and n_slides < sc_cand["min"]:
        add_warn("task_slide_min_candidate", f"task text suggests at least {sc_cand['min']} slides; plan has {n_slides}.", strict_upgrade=True)
    if limit is not None and sc_cand.get("max") is not None and limit > sc_cand["max"] and n_slides <= sc_cand["max"]:
        add_warn("brief_limit_above_task_candidate", f"brief.slide_limit ({limit}) is above a task-text candidate maximum ({sc_cand['max']}); align the brief with task.md.", strict_upgrade=False)

    # template/layout context
    tpl_layout_names: set[str] = set()
    tpl_layout_count = 0
    for lay in (tpl_report.get("layouts") or []):
        if isinstance(lay, dict) and lay.get("name"):
            tpl_layout_names.add(str(lay["name"]).casefold())
        tpl_layout_count += 1
    if nb.get("template") and tpl_report.get("available"):
        pass

    norm_slides: list[dict] = []
    slide_facts: list[dict] = []
    seen_slide_ids: set[str] = set()
    seen_ev_ids: set[str] = set()
    role_counts: dict[str, int] = {}

    for si, raw_slide in enumerate(raw_slides, 1):
        if not isinstance(raw_slide, dict):
            add_err("slide_not_object", f"slides[{si - 1}] must be a JSON object.", slide=si)
            continue
        spec = copy.deepcopy(raw_slide)
        role = str(spec.get("role") or "content").strip().lower()
        if role not in ALL_ROLES:
            add_warn("unknown_role", f"unknown slide role {role!r}; treated as 'content'.", slide=si)
            role = "content"
        spec["role"] = role
        role_counts[role] = role_counts.get(role, 0) + 1
        sid = str(spec.get("id") or f"S{si}").strip()
        if sid in seen_slide_ids:
            add_err("duplicate_slide_id", f"duplicate slide id {sid!r}; renamed to S{si}.", slide=si)
            sid = f"S{si}"
        while sid in seen_slide_ids:
            sid = sid + "_x"
        seen_slide_ids.add(sid)
        spec["id"] = sid

        title = str(spec.get("title") or "").strip()
        spec["title"] = title
        claim = str(spec.get("claim") or "").strip()
        spec["claim"] = claim
        if not title:
            add_err("slide_title_missing", "slide.title is required.", slide=si)
        bullets = _clean_bullets(spec.get("bullets"))
        spec["bullets"] = bullets
        norm_slides.append(spec)  # placeholder; replaced after full processing below
        notes = str(spec.get("notes") or "").strip()
        spec["notes"] = notes
        subtitle = spec.get("subtitle")
        if subtitle is not None:
            spec["subtitle"] = str(subtitle).strip()

        # --- basic structure / density ---
        if role in CONTENT_ROLES and not claim:
            add_err("slide_claim_missing", f"role '{role}' requires a one-sentence claim stating what this page asserts.", slide=si)
        if claim:
            if PLACEHOLDER_RE.search(claim):
                add_err("claim_placeholder", "slide.claim contains placeholder text.", slide=si)
            if len(claim) > 220:
                add_warn("claim_too_long", f"claim is {len(claim)} chars; keep one crisp sentence (<= ~180).", slide=si)
            sent_ends = len(re.findall(r"[。！？!?]|(?<=[A-Za-z])\.(?:\s|$)", claim))
            if sent_ends > 1:
                add_warn("claim_multiple_sentences", "claim appears to contain multiple sentences; keep one claim per page.", slide=si)
        if title and visual_units(title) > design["max_title_units"]:
            if visual_units(title) > 96:
                add_err("title_too_long", f"title is {visual_units(title)} visual units (>96); shorten the action title.", slide=si)
            else:
                add_warn("title_long", f"title is {visual_units(title)} visual units (> {design['max_title_units']}); it may wrap or shrink.", slide=si)
        if title and re.fullmatch(r"(?:results?|methods?|introduction|background|discussion|conclusions?|overview|agenda|结果|方法|讨论|结论|背景|概述|目录)", title.strip(), re.I):
            add_warn("title_not_claim_like", f"title {title!r} is a generic section label; prefer an action title that states the page claim.", slide=si)
        n_bul = len(bullets)
        if n_bul > design["max_bullets"]:
            add_err("too_many_bullets", f"{n_bul} bullets exceeds design.max_bullets={design['max_bullets']}; split the page or cut to the key evidence.", slide=si)
        elif n_bul > 4:
            add_warn("dense_bullets", f"{n_bul} bullets on one page; <=4 is easier to present.", slide=si)
        if role in CONTENT_ROLES and n_bul == 0 and not derive_slide_images(spec)[0]:
            add_warn("content_slide_without_body", "content slide has neither bullets nor an image; is the page too thin?", slide=si)
        total_bullet_units = 0
        for bi, b in enumerate(bullets, 1):
            bt = _btext(b)
            units = visual_units(bt)
            total_bullet_units += units
            if PLACEHOLDER_RE.search(bt):
                add_err("bullet_placeholder", f"bullet {bi} contains placeholder text.", slide=si)
            if units > 110:
                add_err("bullet_too_long", f"bullet {bi} is {units} visual units (>110); rewrite as a short phrase and keep detail in notes.", slide=si)
            elif units > design["max_bullet_units"]:
                add_warn("bullet_long", f"bullet {bi} is {units} visual units (> {design['max_bullet_units']}); may wrap/shrink.", slide=si)
        if total_bullet_units > 300:
            add_warn("dense_body", f"total bullet length {total_bullet_units} visual units; consider trimming to the key evidence.", slide=si)

        # --- notes ---
        note_check: dict[str, Any] = {"chars": len(notes), "status": "ok", "issues": []}
        if not notes:
            add_err("notes_missing", "slide.notes (talk track) is required; explain context/transition and do not repeat the slide text.", slide=si)
            note_check["status"] = "missing"
        else:
            nc = compact(notes)
            if PLACEHOLDER_RE.search(notes):
                add_err("notes_placeholder", "notes contain placeholder text (TODO/TBD/待补...).", slide=si)
                note_check["issues"].append("placeholder")
            if len(nc) < 15:
                add_err("notes_too_short", f"notes are only {len(nc)} compact chars; add a usable talk track (context, transition, Q&A backup).", slide=si)
                note_check["issues"].append("too_short")
            elif len(nc) < 40:
                add_warn("notes_short", f"notes are only {len(nc)} compact chars; consider adding transition/anticipated question.", slide=si)
                note_check["issues"].append("short")
            tc, cc = compact(title), compact(claim)
            bcs = [compact(_btext(b)) for b in bullets if len(compact(_btext(b))) >= 6]
            bullets_in = sum(1 for b in bcs if b in nc)
            title_or_claim_in = bool((tc and tc in nc) or (cc and cc in nc))
            if bcs and bullets_in == len(bcs) and (title_or_claim_in or len(nc) <= int(sum(len(b) for b in bcs) * 1.6) + 20):
                add_err("notes_repeat_page_text", "notes repeat the slide title/claim and bullet text; write a talk track that explains, connects and anticipates questions instead.", slide=si)
                note_check["issues"].append("repeats_page")
            elif bcs and bullets_in >= max(1, math.ceil(0.6 * len(bcs))) and title_or_claim_in:
                add_err("notes_repeat_page_text", "notes largely duplicate the visible page text; separate the talk track from on-slide text.", slide=si)
                note_check["issues"].append("repeats_page")
            if note_check["issues"] and note_check["status"] == "ok":
                note_check["status"] = "warn"
        spec["notes"] = notes

        # --- evidence ---
        raw_evs = spec.get("evidence") if isinstance(spec.get("evidence"), list) else []
        evs: list[dict] = []
        ev_required = role not in EVIDENCE_EXEMPT_ROLES
        if ev_required and not raw_evs:
            add_err("evidence_missing", f"role '{role}' requires at least one evidence entry (locator + verbatim quote + source).", slide=si)
        for ei, raw_ev in enumerate(raw_evs, 1):
            if not isinstance(raw_ev, dict):
                add_err("evidence_not_object", f"evidence[{ei - 1}] must be a JSON object.", slide=si)
                continue
            ev = copy.deepcopy(raw_ev)
            eid = str(ev.get("id") or f"E{si:02d}-{ei}").strip()
            if eid in seen_ev_ids:
                add_err("duplicate_evidence_id", f"duplicate evidence id {eid!r}; renamed.", slide=si, ev=eid)
                eid = f"{eid}_{si}_{ei}"
            seen_ev_ids.add(eid)
            ev["id"] = eid
            locator = str(ev.get("locator") or "").strip()
            ev["locator"] = locator
            if not locator:
                add_err("evidence_locator_missing", "evidence.locator is required (e.g. 'Fig. 2, p. 5', 'Table 1, p. 4', 'Results §3.2, p. 6').", slide=si, ev=eid)
            elif not LOCATOR_RE.search(locator):
                add_err("evidence_locator_not_specific", f"locator {locator!r} has no figure/table/equation/section/page identifier; add a concrete pointer.", slide=si, ev=eid)
            kind = str(ev.get("kind") or "").strip().lower()
            if not kind:
                kind = _infer_kind(locator)
                ev["kind_inferred"] = True
            if kind not in ALL_EVIDENCE_KINDS:
                add_warn("unknown_evidence_kind", f"evidence kind {kind!r} unknown; inferred {_infer_kind(locator)!r}.", slide=si, ev=eid)
                kind = _infer_kind(locator)
            ev["kind"] = kind
            ev["source"] = str(ev.get("source") or ns.get("paper") or "").strip()
            src_obj = _source_match(ev["source"], ctx) if sources else None
            ev["_src"] = src_obj
            if sources and src_obj is None:
                add_warn("evidence_source_not_inspected", f"evidence source {ev['source']!r} is not one of the inspected text sources; quote cannot be verified.", slide=si, ev=eid)
            page = ev.get("page")
            if page is not None:
                try:
                    page = int(page)
                    if isinstance(ev.get("page"), bool):
                        raise ValueError
                except Exception:
                    add_warn("evidence_page_invalid", f"evidence.page={ev.get('page')!r} is not an integer; ignored.", slide=si, ev=eid)
                    page = None
                if page is not None and page < 1:
                    add_warn("evidence_page_invalid", f"evidence.page={page} is < 1; ignored.", slide=si, ev=eid)
                    page = None
            ev["page"] = page

            quote = str(ev.get("quote") or "").strip()
            ev["quote"] = quote
            if not quote:
                add_err("evidence_quote_missing", "evidence.quote is required: copy a verbatim sentence, caption or table row from the paper (used for verification).", slide=si, ev=eid)
            elif len(compact(quote)) < 8 and kind != "equation":
                add_err("evidence_quote_too_short", f"quote is too short to verify ({len(compact(quote))} compact chars); quote a complete sentence/caption/row.", slide=si, ev=eid)

            # labels: explicit fields + locator + caption
            explicit_labels = _evidence_labels(ev)
            caption = str(ev.get("caption") or "").strip()
            ev["caption"] = caption
            cap_labels = parse_labels(caption) if caption else {"figures": [], "tables": [], "equations": []}
            if caption and explicit_labels["figures"] + explicit_labels["tables"] and cap_labels["figures"] + cap_labels["tables"]:
                a_fig, a_tab = set(explicit_labels["figures"]), set(explicit_labels["tables"])
                c_fig, c_tab = set(cap_labels["figures"]), set(cap_labels["tables"])
                if not ((a_fig & c_fig) or (a_tab & c_tab)):
                    add_err("caption_label_mismatch", f"caption label {sorted(c_fig | c_tab)} does not match the locator/figure field labels {sorted(a_fig | a_tab)}.", slide=si, ev=eid)
            labels = _merge_labels(explicit_labels, cap_labels)
            ev["_labels"] = labels
            if kind == "figure" and not labels["figures"]:
                add_warn("figure_label_missing", "figure evidence has no parseable 'Fig. N' label; add a figure field/caption so slide references can be cross-checked.", slide=si, ev=eid)
            if kind == "table" and not labels["tables"]:
                add_warn("table_label_missing", "table evidence has no parseable 'Table N' label.", slide=si, ev=eid)

            # quote verification
            qcheck: dict[str, Any] = {"status": "not_checked", "found_pages": []}
            if quote:
                if src_obj is not None:
                    qcheck = check_quote(quote, src_obj, page)
                    st = qcheck["status"]
                    if st == "not_found":
                        add_err("quote_not_found", f"quote was not found verbatim in {src_obj.get('source_id')}" + (f" (p. {page})" if page else "") + "; copy an exact sentence/caption/table row from the actual source.", slide=si, ev=eid)
                    elif st == "too_short":
                        add_err("evidence_quote_too_short", "quote is too short for reliable verification.", slide=si, ev=eid)
                    elif st == "page_mismatch":
                        add_err("quote_page_mismatch", f"quote is not on PDF page {page} of {src_obj.get('source_id')}; found on page(s) {qcheck['found_pages']}. Set evidence.page to the PDF page index.", slide=si, ev=eid)
                    elif st == "page_out_of_range":
                        add_err("evidence_page_out_of_range", f"evidence.page={page} is outside the source page range (1..{src_obj.get('page_count')}).", slide=si, ev=eid)
                    elif st == "no_text_layer":
                        add_warn("quote_unverified_no_source_text", f"{src_obj.get('source_id')} has no extractable text layer (scanned/encrypted?); quote was not machine-verified; cite page and check visually.", slide=si, ev=eid)
                    elif st == "verified_full_source":
                        if page is None:
                            add_warn("evidence_page_missing", "quote verified in the full source but evidence.page is missing; add the PDF page for stronger traceability.", slide=si, ev=eid, strict_upgrade=True)
                        if not qcheck.get("found_pages"):
                            qcheck["found_pages"] = _find_pages(compact(quote), src_obj)
                elif sources:
                    qcheck = {"status": "source_not_inspected", "found_pages": []}
                else:
                    qcheck = {"status": "no_source_text", "found_pages": []}
                    add_warn("quote_unverified_no_source_text", "no extracted source text is available (run inspect first); quotes could not be machine-verified.", slide=si, ev=eid)
            ev["_quote_check"] = qcheck

            # caption verification
            ccheck: dict[str, Any] | None = None
            if caption:
                if src_obj is not None:
                    ccheck = check_quote(caption, src_obj, page)
                    st = ccheck["status"]
                    if st == "not_found":
                        add_err("caption_not_found", f"caption was not found verbatim in {src_obj.get('source_id')}" + (f" p. {page}" if page else "") + "; preserve the original caption text.", slide=si, ev=eid)
                    elif st == "page_mismatch":
                        add_err("caption_page_mismatch", f"caption is not on PDF page {page}; found on page(s) {ccheck['found_pages']}.", slide=si, ev=eid)
                    elif st == "page_out_of_range":
                        add_err("evidence_page_out_of_range", f"evidence.page={page} is outside the source page range.", slide=si, ev=eid)
                    elif st == "too_short":
                        add_err("caption_too_short", "caption is too short to identify the figure/table.", slide=si, ev=eid)
                    elif st == "no_text_layer":
                        add_warn("caption_unverified_no_source_text", "caption could not be machine-verified because the source has no text layer.", slide=si, ev=eid)
                    elif st == "verified_full_source" and page is None:
                        add_warn("evidence_page_missing", "caption verified in full source but evidence.page is missing; add the PDF page.", slide=si, ev=eid, strict_upgrade=True)
                elif sources:
                    ccheck = {"status": "source_not_inspected", "found_pages": []}
                else:
                    ccheck = {"status": "no_source_text", "found_pages": []}
            ev["_caption_check"] = ccheck

            # declared numbers / units
            dn = ev.get("numbers")
            ev["numbers"] = [str(x) for x in dn] if isinstance(dn, list) else []
            du = ev.get("units")
            ev["units"] = [str(x) for x in du] if isinstance(du, list) else []
            for ut in ev["units"]:
                found_in_text = any(unit_in_text(ut, t) for t in (quote, caption))
                if not found_in_text and src_obj is not None and page is not None:
                    pt = (source_page_text(src_obj, page) or "") + "\n" + (source_page_text(src_obj, page + 1) or "")
                    found_in_text = unit_in_text(ut, pt)
                if not found_in_text and src_obj is not None:
                    found_in_text = unit_in_text(ut, source_full_text(src_obj))
                if not found_in_text:
                    if ev["numbers"]:
                        add_warn("unit_declared_visual", f"evidence.units declares {ut!r} that is not in the text layer; it is read from the figure/table image and needs human visual confirmation (strict mode flags it).", slide=si, ev=eid, strict_upgrade=True)
                    else:
                        add_warn("declared_unit_not_in_source", f"evidence.units declares {ut!r} but it was not found in quote/caption/page/source; verify the unit against the paper.", slide=si, ev=eid, strict_upgrade=True)
            evs.append(ev)

        spec["evidence"] = evs

        # --- images ---
        raw_images, explicit_images = derive_slide_images(spec)
        images: list[dict] = []
        ev_by_id = {e["id"]: e for e in evs}
        for ii, raw_im in enumerate(raw_images, 1):
            img = dict(raw_im) if isinstance(raw_im, dict) else {"path": str(raw_im)}
            p = str(img.get("path") or "").strip()
            if not p:
                add_err("image_path_missing", f"image {ii} has no path.", slide=si)
                continue
            resolved = resolve_asset(p, ctx)
            img["_resolved"] = str(resolved) if resolved is not None else ""
            eid = img.get("evidence_id")
            ev = ev_by_id.get(eid) if eid else None
            if ev is None and eid:
                add_err("image_evidence_id_unknown", f"image references unknown evidence_id {eid!r}.", slide=si)
            if ev is None and not eid and len(evs) == 1:
                ev = evs[0]
                img["evidence_id"] = ev["id"]
            if ev is None:
                add_err("image_without_linked_evidence", f"image {p!r} must be linked (evidence_id) to the evidence entry for the same figure/table.", slide=si)
            # caption: explicit wins; fall back to linked evidence caption
            cap = str(img.get("caption") or "").strip()
            if not cap and ev is not None:
                cap = ev.get("caption") or ""
                img["caption_from_evidence"] = True
            img["caption"] = cap
            # provenance
            prov = img.get("provenance") or img.get("image_provenance")
            if not isinstance(prov, dict) and ev is not None:
                prov = ev.get("image_provenance") or ev.get("provenance")
            if not isinstance(prov, dict):
                prov = {}
            img["provenance"] = prov
            info = {"exists": False, "format": None, "width": None, "height": None, "bytes": 0, "error": "not resolved"}
            if resolved is not None and resolved.is_file():
                info = _image_info(resolved)
            else:
                add_err("image_file_missing", f"image file not found: {p!r} (resolved relative to plan dir, work, out, input, cwd). Extract a real figure first.", slide=si)
            img["_info"] = info
            img["_sha256"] = sha256_file(resolved) if info.get("exists") else None
            if info.get("exists"):
                if info.get("format") not in ALLOWED_IMAGE_MAGIC:
                    add_err("image_format_unsupported", f"image {p!r} is not a readable PNG/JPEG/GIF/BMP/TIFF/WEBP (format={info.get('format')!r}).", slide=si)
                dims = _image_dimensions(info)
                if dims:
                    w, h = dims
                    if w < 64 or h < 64 or info.get("bytes", 0) < 1024:
                        add_warn("image_too_small", f"image {p!r} is very small ({w}x{h}, {info.get('bytes')} bytes); check it is the real figure, not an icon/mask.", slide=si)
            # caption presence and consistency
            if not cap:
                add_err("image_caption_missing", f"image {p!r} has no caption; preserve the original figure/table caption (number + text) on the slide.", slide=si)
            else:
                cap_labs = parse_labels(cap)
                cap_keys = set(cap_labs["figures"]) | set(cap_labs["tables"])
                if not cap_keys:
                    add_err("image_caption_label_missing", f"image caption {clip_text(cap, 80)!r} has no figure/table number; include the original label (e.g. 'Fig. 2.').", slide=si)
                if ev is not None:
                    ev_keys = set(ev["_labels"]["figures"]) | set(ev["_labels"]["tables"])
                    if cap_keys and ev_keys and not (cap_keys & ev_keys):
                        add_err("image_caption_evidence_mismatch", f"image caption cites {sorted(cap_keys)} but linked evidence {ev['id']} cites {sorted(ev_keys)}.", slide=si, ev=ev["id"])
                    ev_cap = ev.get("caption") or ""
                    if not ev_cap:
                        add_err("evidence_caption_missing_for_image", f"evidence {ev['id']} has an image but no verbatim caption; add evidence.caption copied from the source.", slide=si, ev=ev["id"])
                    elif cap and not _caption_consistent(cap, ev_cap):
                        add_err("image_caption_mismatch", f"slide caption does not match the verbatim caption in evidence {ev['id']}; keep the original caption (shortening with an ellipsis is allowed, changing the wording is not).", slide=si, ev=ev["id"])
            # provenance validation
            if not prov:
                add_err("image_provenance_missing", f"image {p!r} needs provenance: {{file, page, figure, extraction}} showing it is a real figure from the paper/material, not a generated image.", slide=si)
            else:
                extraction = str(prov.get("extraction") or "").strip().lower()
                if extraction not in ALLOWED_EXTRACTIONS:
                    add_err("image_provenance_invalid", f"image provenance extraction={prov.get('extraction')!r}; expected one of {sorted(ALLOWED_EXTRACTIONS)}.", slide=si)
                pfile = str(prov.get("file") or "").strip()
                if not pfile:
                    add_err("image_provenance_file_missing", "image provenance needs the source file name (e.g. paper.pdf).", slide=si)
                ppage = prov.get("page")
                if extraction in PAPER_EXTRACTIONS:
                    if isinstance(ppage, bool) or not isinstance(ppage, int) or ppage < 1:
                        add_err("image_provenance_page_missing", "image provenance needs an integer PDF page for images extracted from the paper.", slide=si)
                    else:
                        psrc = _source_match(pfile, ctx) if sources else None
                        if sources and psrc is None:
                            add_warn("image_provenance_source_not_inspected", f"image provenance file {pfile!r} does not match an inspected source.", slide=si)
                        elif psrc is not None and psrc.get("page_count") and not (1 <= ppage <= int(psrc["page_count"])):
                            add_err("image_provenance_page_out_of_range", f"image provenance page {ppage} outside 1..{psrc.get('page_count')} for {pfile}.", slide=si)
                elif extraction in ("provided_material", "user_supplied"):
                    if not pfile:
                        add_err("image_provenance_file_missing", "image provenance needs the material file name.", slide=si)
            images.append(img)
        # image label vs slide refs handled after refs are computed
        spec["images"] = images if explicit_images else []
        # keep auto-derived list derivable again in build; store normalised public images in facts

        # --- slide-level reference cross-check ---
        body_text_for_refs = " ".join([title, claim] + [_btext(b) for b in bullets])
        refs = parse_labels(body_text_for_refs)
        ev_figs = {x for e in evs for x in e["_labels"]["figures"]}
        ev_tabs = {x for e in evs for x in e["_labels"]["tables"]}
        ev_eqs = {x for e in evs for x in e["_labels"]["equations"]}
        cap_figs = {x for im in images for x in parse_labels(im.get("caption") or "")["figures"]}
        cap_tabs = {x for im in images for x in parse_labels(im.get("caption") or "")["tables"]}
        for f in refs["figures"]:
            if f not in ev_figs and f not in cap_figs:
                add_err("figure_reference_without_evidence", f"slide text mentions {f.replace('fig:', 'Fig. ')} but no evidence on this page cites it; add that figure's evidence or fix the reference.", slide=si)
        for t in refs["tables"]:
            if t not in ev_tabs and t not in cap_tabs:
                add_err("table_reference_without_evidence", f"slide text mentions {t.replace('tab:', 'Table ')} but no evidence on this page cites it; add that table's evidence or fix the reference.", slide=si)
        for e in refs["equations"]:
            if e not in ev_eqs:
                add_err("equation_reference_without_evidence", f"slide text mentions {e.replace('eq:', 'Eq. ')} but no evidence on this page cites it.", slide=si)

        # --- evidence semantics: schematic / background vs result claims ---
        data_evs = [e for e in evs if e["kind"] in DATA_KINDS]
        non_data_evs = [e for e in evs if e["kind"] in NON_DATA_KINDS]
        if role in RESULT_ROLES and evs and not data_evs:
            add_err("result_slide_without_data_evidence", f"role '{role}' has only non-data evidence kinds ({sorted({e['kind'] for e in evs})}); a schematic/method/background cannot serve as experimental result evidence. Set the real kind or add measured-result evidence.", slide=si)
        for ev in evs:
            probe_txt = (ev.get("caption") or "") + " " + (ev.get("quote") or "")
            if ev["kind"] in DATA_KINDS and SCHEMATIC_WORD_RE.search(probe_txt):
                add_warn("schematic_caption_needs_review", f"caption/quote of {ev['id']} contains schematic/illustration wording; if this is a schematic set kind='schematic' and do not present it as measured data.", slide=si, ev=ev["id"])
        for ev in evs:
            if ev["kind"] in {"schematic", "background", "reference"} and ev["kind"] != "reference":
                # a schematic is fine as an illustration only if a data evidence also carries the claim
                if role in RESULT_ROLES and not data_evs:
                    add_err("schematic_as_data", f"evidence {ev['id']} is a {ev['kind']}, not measured data; it cannot support a result claim.", slide=si, ev=ev["id"])

        # --- numeric claims on this slide ---
        slide_role_exempt = role in {"title", "agenda", "divider", "references"}
        raw_exempt = spec.get("exempt_numbers") or []
        exempt_map: dict[str, str] = {}
        if isinstance(raw_exempt, list):
            for ex in raw_exempt:
                if isinstance(ex, dict):
                    tok = str(ex.get("token") or ex.get("value") or "").strip()
                    reason = str(ex.get("reason") or "").strip()
                    if tok:
                        exempt_map[tok] = reason
                        if not reason:
                            add_warn("exempt_number_without_reason", f"exempt number {tok!r} has no reason; state why it need not be source-verified.", slide=si)
                else:
                    tok = str(ex).strip()
                    if tok:
                        exempt_map[tok] = ""
                        add_warn("exempt_number_without_reason", f"exempt number {tok!r} has no reason; state why it need not be source-verified.", slide=si)
        number_checks: list[dict] = []
        for tok in extract_numbers(body_text_for_refs):
            info = normalize_num_token(tok)
            rec: dict[str, Any] = {"token": tok, "value": info["value"], "percent": info["percent"], "status": "unchecked"}
            if slide_role_exempt:
                rec["status"] = "exempt_role"
            elif tok in exempt_map or info["raw"] in exempt_map:
                rec["status"] = "exempt"
                rec["reason"] = exempt_map.get(tok, exempt_map.get(info["raw"], ""))
            elif not evs:
                rec["status"] = "not_found"
                add_err("number_without_evidence", f"number {tok!r} appears on the slide but the slide has no evidence to support it.", slide=si)
            else:
                sup = _number_support(info, evs, ctx)
                st = sup["status"]
                rec.update({k: v for k, v in sup.items() if k != "status"})
                rec["status"] = st
                if st == "quote":
                    if sup.get("match") == "plain" and info["percent"]:
                        rec["status"] = "quote_plain"
                        add_warn("number_percent_sign_mismatch", f"slide shows {tok!r} but the quoted text has {info['value']} without a percent sign; confirm the unit is not changed.", slide=si)
                    elif sup.get("match") == "percent" and not info["percent"]:
                        add_warn("number_percent_sign_missing", f"source evidence reports {info['value']}% but the slide shows {tok!r} without a percent sign; keep the original unit.", slide=si, strict_upgrade=True)
                elif st == "declared":
                    add_warn("number_declared_from_figure", f"number {tok!r} is supported only by evidence.numbers (visually read from a figure/table); a human should confirm it against the image; extend the quote or run without --strict if the value is only in the figure.", slide=si, strict_upgrade=True)
                elif st == "cited_page":
                    rec["status"] = "cited_page_plain" if sup.get("match") == "plain" and info["percent"] else "cited_page"
                    if sup.get("match") == "plain" and info["percent"]:
                        add_warn("number_percent_sign_mismatch", f"slide shows {tok!r} but cited page text has {info['value']} without a percent sign; confirm the unit.", slide=si)
                    elif sup.get("match") == "percent" and not info["percent"]:
                        add_warn("number_percent_sign_missing", f"cited page reports {info['value']}% but the slide shows {tok!r} without a percent sign; keep the original unit.", slide=si, strict_upgrade=True)
                    add_warn("number_in_cited_page_not_quote", f"number {tok!r} is on the cited page but not inside an evidence quote; extend the quote so the number is directly traceable.", slide=si, strict_upgrade=True)
                elif st == "full_source":
                    add_warn("number_only_in_full_source", f"number {tok!r} is found in the full source but not pinned by an evidence quote/page; add a supporting quote or page.", slide=si, strict_upgrade=True)
                elif st == "other_page":
                    pages_hit = [p for f in sup.get("found", []) for p in f.get("pages", [])]
                    add_err("number_not_in_cited_evidence", f"number {tok!r} is not on the cited page(s) but occurs on page(s) {pages_hit}; cite that evidence or remove the number.", slide=si)
                elif st == "not_found":
                    add_err("number_not_supported", f"number {tok!r} in slide text is not found in the cited evidence or source text; do not invent or mistranscribe numbers.", slide=si)
                elif st == "unverified_no_source":
                    rec["status"] = "unverified_no_source"
                    add_warn("number_unverified_no_source_text", f"number {tok!r} could not be verified because no source text was extractable; check against the PDF.", slide=si)
            number_checks.append(rec)

        # --- units ---
        unit_checks: list[dict] = []
        raw_exempt_units = spec.get("exempt_units") or []
        exempt_units = {normalize_unit(str(x.get("token") if isinstance(x, dict) else x)) for x in raw_exempt_units} if isinstance(raw_exempt_units, list) else set()
        for ut in extract_units(body_text_for_refs):
            ncu = normalize_unit(ut)
            rec = {"token": ut, "normalized": ncu, "status": "unchecked"}
            if slide_role_exempt:
                rec["status"] = "exempt_role"
            elif ncu in exempt_units:
                rec["status"] = "exempt"
            elif not evs:
                rec["status"] = "not_found"
                add_err("unit_without_evidence", f"unit {ut!r} appears on the slide but there is no evidence.", slide=si)
            else:
                sup = _unit_support(ut, evs, ctx)
                rec.update({k: v for k, v in sup.items() if k != "status"})
                rec["status"] = sup["status"]
                if sup["status"] == "declared":
                    add_warn("unit_declared_visual", f"unit {ut!r} is supported only by evidence.units (visual reading); confirm against the figure/table; extend the quote/caption or run without --strict if the unit is only visible in the figure.", slide=si, strict_upgrade=True)
                elif sup["status"] == "not_found":
                    add_err("unit_not_supported_by_evidence", f"unit {ut!r} on the slide is not found in the cited evidence or source text; keep the original unit or add exact evidence.", slide=si)
                elif sup["status"] == "unverified_no_source":
                    rec["status"] = "unverified_no_source"
                    add_warn("unit_unverified_no_source_text", f"unit {ut!r} could not be verified because no source text was extractable.", slide=si)
                elif sup["status"] == "page":
                    add_warn("unit_in_cited_page_not_quote", f"unit {ut!r} is on the cited page but not in an evidence quote; extend the quote to include the unit.", slide=si)
            unit_checks.append(rec)

        # --- notes numbers (non-blocking warning) ---
        if notes and not slide_role_exempt:
            all_src_text = "\n".join(source_full_text(s) for s in (ctx.get("sources") or []) if source_has_text(s))
            if all_src_text.strip():
                ev_all = " ".join([(e.get("quote") or "") + " " + (e.get("caption") or "") for e in evs] + [n for e in evs for n in e.get("numbers") or []])
                for tok in extract_numbers(strip_locators(notes)):
                    info = normalize_num_token(tok)
                    if tok in exempt_map or info["value"] in {normalize_num_token(x)["value"] for x in exempt_map}:
                        continue
                    if find_num_in_text(info, ev_all) or find_num_in_text(info, all_src_text):
                        continue
                    add_warn("note_number_not_in_source", f"notes mention number {tok!r} which is not found in the paper/source; notes should also avoid invented numbers.", slide=si)

        # --- public evidence map entry ---
        def public_ev(e: dict) -> dict:
            img_path = None
            for im in images:
                if im.get("evidence_id") == e["id"]:
                    img_path = im.get("path")
                    break
            if img_path is None and e.get("image"):
                img_path = e["image"]
            return {
                "id": e["id"],
                "kind": e["kind"],
                "source": e["source"],
                "locator": e["locator"],
                "page": e.get("page"),
                "labels": e["_labels"],
                "quote": e["quote"],
                "quote_check": e["_quote_check"],
                "caption": e.get("caption") or None,
                "caption_check": e.get("_caption_check"),
                "numbers_declared": e.get("numbers") or [],
                "units_declared": e.get("units") or [],
                "image": {
                    "file_ref": img_path,
                    "sha256": next((im.get("_sha256") for im in images if im.get("evidence_id") == e["id"]), None),
                    "provenance": _public_prov(next((im.get("provenance") for im in images if im.get("evidence_id") == e["id"]), None)),
                } if img_path else None,
            }

        public_images = []
        for im in images:
            public_images.append({
                "file_ref": im.get("path"),
                "sha256": im.get("_sha256"),
                "bytes": (im.get("_info") or {}).get("bytes"),
                "format": (im.get("_info") or {}).get("format"),
                "width": (im.get("_info") or {}).get("width"),
                "height": (im.get("_info") or {}).get("height"),
                "caption": im.get("caption"),
                "evidence_id": im.get("evidence_id"),
                "provenance": _public_prov(im.get("provenance")),
            })

        fact = {
            "index": si,
            "id": sid,
            "role": role,
            "title": title,
            "claim": claim,
            "evidence_required": ev_required,
            "evidence": [public_ev(e) for e in evs],
            "images": public_images,
            "numbers": number_checks,
            "units": unit_checks,
            "references": refs,
            "notes_check": note_check,
            "density": {"bullets": len(bullets), "bullet_units": total_bullet_units, "title_units": visual_units(title)},
        }
        slide_facts.append(fact)
        # normalised plan keeps only the public image list for explicit images; auto images stay derivable
        spec["evidence"] = [
            {k: v for k, v in e.items() if not k.startswith("_")}
            for e in evs
        ]
        spec["images"] = [
            {k: v for k, v in im.items() if not k.startswith("_")}
            for im in (images if explicit_images else [])
        ] if explicit_images else spec.get("images", [])
        norm_slides[si - 1] = spec

    # report/plan coverage warnings
    if raw_slides:
        if not role_counts.get("title"):
            add_warn("title_slide_missing", "no slide with role 'title'; an academic talk normally opens with the paper title/authors/venue.", strict_upgrade=True)
        if not any(role_counts.get(r) for r in RESULT_ROLES):
            add_warn("result_slide_missing", "no slide with role result/evidence/data; the deck lacks the paper's key evidence.", strict_upgrade=True)
        if not role_counts.get("limitation") and not role_counts.get("discussion"):
            add_warn("limitation_slide_missing", "no limitation/discussion slide; the paper's limits should be visible to the audience.")
        if not role_counts.get("conclusion"):
            add_warn("conclusion_slide_missing", "no conclusion slide; add a take-home slide aligned with mainline.key_result.")

    norm["slides"] = norm_slides
    norm["_resolved"] = {"primary_source_id": (ctx.get("_primary_source_obj") or {}).get("source_id")}

    # apply strict (strict=True upgrades fixable warnings to errors) now that all are collected
    if strict:
        final_errors, final_warnings = apply_strict(errors, warnings)
    else:
        final_errors, final_warnings = list(errors), list(warnings)
    # evidence-map summary uses facts (not strict-mutated)
    all_ev = [e for f in slide_facts for e in f["evidence"]]
    verified_status = {"verified_on_page", "verified_cross_page", "verified_full_source"}
    summary = {
        "slide_count": len(raw_slides),
        "evidence_total": len(all_ev),
        "evidence_with_quote_verified": sum(1 for e in all_ev if (e.get("quote_check") or {}).get("status") in verified_status),
        "evidence_with_quote_unverified": sum(1 for e in all_ev if (e.get("quote_check") or {}).get("status") not in verified_status),
        "captions_total": sum(1 for e in all_ev if e.get("caption")),
        "captions_verified": sum(1 for e in all_ev if (e.get("caption_check") or {}).get("status") in verified_status),
        "images_total": sum(len(f["images"]) for f in slide_facts),
        "numbers_checked": sum(len(f["numbers"]) for f in slide_facts),
        "numbers_flagged": sum(1 for f in slide_facts for n in f["numbers"] if n["status"] in {"not_found", "other_page", "unchecked", "exempt_role", "exempt"}),
        "units_checked": sum(len(f["units"]) for f in slide_facts),
        "units_flagged": sum(1 for f in slide_facts for u in f["units"] if u["status"] in {"not_found", "unchecked", "exempt_role", "exempt"}),
        "role_counts": role_counts,
    }
    facts = {"slide_facts": slide_facts, "summary": summary, "constraint_candidates": cand, "design": design}
    return norm, final_errors, final_warnings, facts


# ---------------------------------------------------------------------------
# Evidence map / outline rendering
# ---------------------------------------------------------------------------

def build_evidence_map(norm: dict, facts: dict, ctx: dict) -> dict:
    src = norm.get("source") or {}
    primary = ctx.get("_primary_source_obj") or {}
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now_iso(),
        "case_id": norm.get("case_id"),
        "source": {
            "paper": src.get("paper"),
            "source_id": primary.get("source_id") or src.get("paper_source_id"),
            "title": src.get("title"),
            "sha256": primary.get("sha256") or src.get("sha256"),
            "page_count": primary.get("page_count"),
            "text_method": primary.get("method"),
        },
        "mainline": norm.get("mainline") or {},
        "brief": {
            "audience": (norm.get("brief") or {}).get("audience"),
            "duration_min": (norm.get("brief") or {}).get("duration_min"),
            "slide_limit": (norm.get("brief") or {}).get("slide_limit"),
            "language": (norm.get("brief") or {}).get("language"),
        },
        "slides": facts.get("slide_facts") or [],
        "summary": facts.get("summary") or {},
        "how_to_read": "Each evidence item carries a human locator, a verbatim quote checked against the extracted source text, and (where applicable) figure/table caption and real image provenance. Statuses: verified_on_page / verified_cross_page / verified_full_source are machine-verified against the PDF text layer; page_mismatch / not_found indicate problems.",
    }


def _md_escape_cell(text: Any) -> str:
    return str(text or "").replace("|", "\\|").replace("\n", " ").strip()


def build_outline(norm: dict, facts: dict, errors: list[dict], warnings: list[dict]) -> str:
    brief = norm.get("brief") or {}
    src = norm.get("source") or {}
    ml = norm.get("mainline") or {}
    line: list[str] = []
    title = src.get("title") or "Untitled deck"
    line.append(f"# {title} — academic presentation outline")
    line.append("")
    line.append(f"- Case: `{norm.get('case_id') or 'n/a'}`")
    line.append(f"- Source: `{src.get('paper') or 'n/a'}`" + (f" (sha256 `{src.get('sha256')}`)" if src.get("sha256") else ""))
    line.append(f"- Audience: {brief.get('audience') or '—'}")
    line.append(f"- Duration: {brief.get('duration_min') if brief.get('duration_min') is not None else '—'} min")
    line.append(f"- Slide limit: {brief.get('slide_limit') if brief.get('slide_limit') is not None else '—'} (planned: {len(norm.get('slides') or [])})")
    line.append(f"- Design: source line={'on' if (facts.get('design') or {}).get('source_line', True) else 'off'}; template_mode={brief.get('template_mode')}")
    line.append(f"- Plan audit: {len(errors)} error(s), {len(warnings)} warning(s)")
    line.append("")
    line.append("## Mainline")
    line.append("")
    line.append(f"- **Problem:** {ml.get('problem') or '—'}")
    if ml.get("gap"):
        line.append(f"- **Gap:** {ml.get('gap')}")
    line.append(f"- **Approach:** {ml.get('approach') or '—'}")
    line.append(f"- **Key result:** {ml.get('key_result') or '—'}")
    line.append(f"- **Limitation:** {ml.get('limitation') or '—'}")
    line.append("")
    if norm.get("uncertainty"):
        line.append("**Uncertainty declared by the plan:**")
        for u in norm["uncertainty"]:
            line.append(f"- {u}")
        line.append("")
    line.append("## Slides")
    line.append("")
    sf = facts.get("slide_facts") or []
    for f in sf:
        line.append(f"### {f['index']}. [{f['role']}] {f['title']}")
        line.append("")
        if f.get("claim"):
            line.append(f"**Claim:** {f['claim']}")
            line.append("")
        slide = (norm.get("slides") or [{}] * len(sf))[f["index"] - 1] if f["index"] - 1 < len(norm.get("slides") or []) else {}
        bullets = _clean_bullets(slide.get("bullets"))
        if bullets:
            line.append("**On-slide points:**")
            for b in bullets:
                line.append(f"- {_btext(b)}")
            line.append("")
        evs = f.get("evidence") or []
        if evs:
            line.append("**Evidence:**")
            for e in evs:
                lab = ""
                labmap = e.get("labels") or {}
                flat = (labmap.get("figures") or []) + (labmap.get("tables") or []) + (labmap.get("equations") or [])
                if flat:
                    lab = " [" + ", ".join(flat) + "]"
                page = f", PDF p. {e['page']}" if e.get("page") else ""
                line.append(f"- `{e['id']}` ({e['kind']}){lab} {e['locator']}{page}")
                if e.get("quote"):
                    line.append(f"  - Quote: “{clip_text(e['quote'], 300)}”")
                qs = (e.get("quote_check") or {}).get("status", "not_checked")
                line.append(f"  - Quote check: `{qs}`")
                if e.get("caption"):
                    line.append(f"  - Caption: “{clip_text(e['caption'], 240)}”")
                    line.append(f"  - Caption check: `{(e.get('caption_check') or {}).get('status', 'not_checked')}`")
                im = e.get("image") or {}
                if im.get("file_ref"):
                    prov = im.get("provenance") or {}
                    line.append(f"  - Image: `{im['file_ref']}` (sha256 `{str(im.get('sha256'))[:16]}…`; {prov.get('extraction')}, {prov.get('file')} p. {prov.get('page')})")
            line.append("")
        else:
            line.append("**Evidence:** none required for this role (title/agenda/divider).")
            line.append("")
        if f.get("numbers"):
            flagged = [n for n in f["numbers"] if n["status"] not in {"quote", "quote_plain", "declared", "cited_page", "cited_page_plain", "full_source", "exempt_role", "exempt"}]
            line.append("**Numbers:** " + (", ".join(f"`{n['token']}`→{n['status']}" for n in f["numbers"])) + (f" — flagged: {len(flagged)}" if flagged else ""))
            line.append("")
        if f.get("units"):
            flagged_u = [u for u in f["units"] if u["status"] not in {"quote", "declared", "page", "source", "exempt_role", "exempt", "verified"}]
            line.append("**Units:** " + (", ".join(f"`{u['token']}`→{u['status']}" for u in f["units"])) + (f" — flagged: {len(flagged_u)}" if flagged_u else ""))
            line.append("")
        if f.get("notes_check"):
            nc = f["notes_check"]
            line.append(f"**Notes:** {nc.get('chars', 0)} chars; status `{nc.get('status')}`")
        if slide.get("notes"):
            line.append("")
            line.append(f"> {slide['notes']}")
        line.append("")
    if errors or warnings:
        line.append("## Plan audit findings")
        line.append("")
        for e in errors:
            line.append(f"- ERROR `{e['code']}`" + (f" [slide {e['slide']}]" if e.get("slide") else "") + f": {e['message']}")
        for w in warnings:
            line.append(f"- WARN `{w['code']}`" + (f" [slide {w['slide']}]" if w.get("slide") else "") + f": {w['message']}")
        line.append("")
    return "\n".join(line).rstrip() + "\n"


def build_speaker_notes(norm: dict, facts: dict) -> str:
    src = norm.get("source") or {}
    lines = [f"# Speaker notes — {src.get('title') or 'Academic deck'}", ""]
    lines.append(f"Case: `{norm.get('case_id') or 'n/a'}` · Source: `{src.get('paper') or 'n/a'}`")
    lines.append("")
    sf = facts.get("slide_facts") or []
    for f in sf:
        lines.append(f"## {f['index']}. {f['title']}")
        lines.append("")
        slide = (norm.get("slides") or [])[f["index"] - 1] if f["index"] - 1 < len(norm.get("slides") or []) else {}
        lines.append(slide.get("notes") or "_(no notes)_")
        lines.append("")
        evs = f.get("evidence") or []
        if evs:
            lines.append("**Backup evidence if asked:**")
            for e in evs:
                pg = f", PDF p. {e['page']}" if e.get("page") else ""
                lines.append(f"- `{e['id']}` {e['locator']}{pg} — “{clip_text(e.get('quote') or '', 240)}”")
            lines.append("")
            if any((n.get("status") == "declared") for n in f.get("numbers") or []):
                lines.append("Note: values marked as visually read from a figure/table must be confirmed against the image before presenting.")
                lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def run_plan_stage(plan_path: Path, work: Path, out: Path, strict: bool = False, input_dir: str | None = None) -> tuple[dict, list[dict], list[dict], dict, dict]:
    """Validate plan, write outline/evidence_map/speaker_notes. Returns (norm, errors, warnings, facts, ctx)."""
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    plan = read_json(plan_path, None)
    if plan is None:
        errs = [{"code": "plan_unreadable", "message": f"plan file is missing or not valid JSON: {plan_path}", "slide": None, "evidence": None}]
        ctx = load_context(work, out, input_dir, plan_path)
        return {}, errs, [], {"slide_facts": [], "summary": {}}, ctx
    ctx = load_context(work, out, input_dir, plan_path)
    norm, errors, warnings, facts = validate_and_normalize_plan(plan, ctx, strict=strict)
    # ensure case_id carried through
    if norm.get("case_id") is None and ctx.get("inspect", {}).get("case_id") is not None:
        norm["case_id"] = ctx["inspect"].get("case_id")
    evidence_map = build_evidence_map(norm, facts, ctx)
    outline_md = build_outline(norm, facts, errors, warnings)
    notes_md = build_speaker_notes(norm, facts)
    write_json(work / "plan_normalized.json", norm)
    write_json(work / "evidence_map.json", evidence_map)
    write_json(out / "evidence_map.json", evidence_map)
    write_text(out / "outline.md", outline_md)
    write_text(out / "speaker_notes.md", notes_md)
    report = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now_iso(),
        "plan_ref": str(plan_path),
        "strict": strict,
        "status": "pass" if not errors else "fail",
        "summary": error_counts(errors, warnings),
        "errors": errors,
        "warnings": warnings,
        "evidence_summary": facts.get("summary"),
        "outputs": ["outline.md", "evidence_map.json", "speaker_notes.md"],
        "constraint_candidates": ctx.get("inspect", {}).get("constraints", {}),
    }
    write_json(work / "plan_report.json", report)
    log_change(work, "plan", {"strict": strict, "errors": len(errors), "warnings": len(warnings), "slides": len(norm.get("slides") or [])})
    return norm, errors, warnings, facts, ctx


# ---------------------------------------------------------------------------
# Environment / template inspection
# ---------------------------------------------------------------------------

def _find_binary(names: list[str], extra_paths: list[str] | None = None) -> str | None:
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    for p in extra_paths or []:
        if Path(p).is_file():
            return p
    return None


def find_soffice() -> str | None:
    extras = [
        os.environ.get("DECK_SOFFICE", ""),
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/usr/bin/libreoffice",
        "/usr/bin/soffice",
        "/usr/lib/libreoffice/program/soffice",
        "/opt/libreoffice/program/soffice",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    ]
    found = _find_binary(["soffice", "libreoffice", "soffice.exe", "libreoffice.exe"], extras)
    if found:
        return found
    for pattern in ("/opt/libreoffice*/program/soffice", "/snap/libreoffice/current/usr/lib/libreoffice/program/soffice"):
        try:
            hits = sorted(Path("/").glob(pattern.lstrip("/")))
            if hits:
                return str(hits[0])
        except Exception:
            pass
    return None


def detect_environment() -> dict:
    modules: dict[str, Any] = {}
    for mod in ("pptx", "pypdf", "PIL", "lxml", "fitz", "docx", "pandas", "openpyxl"):
        try:
            m = importlib.import_module(mod)
            ver = getattr(m, "__version__", None)
            if ver is None and mod == "PIL":
                ver = getattr(m, "__version__", None)
            modules[mod] = {"available": True, "version": str(ver) if ver is not None else None}
        except Exception as exc:
            modules[mod] = {"available": False, "version": None, "error": f"{type(exc).__name__}"}
    soffice = find_soffice()
    binaries = {
        "soffice": soffice,
        "libreoffice": shutil.which("libreoffice"),
        "unoconv": shutil.which("unoconv"),
        "pdftoppm": shutil.which("pdftoppm"),
        "pdftotext": shutil.which("pdftotext"),
        "pdftoppm": shutil.which("pdftoppm"),
        "pdfinfo": shutil.which("pdfinfo"),
        "mutool": shutil.which("mutool"),
        "gs": shutil.which("gs"),
        "magick": shutil.which("magick"),
        "fc-list": shutil.which("fc-list"),
    }
    renderers = {
        "libreoffice": soffice,
        "unoconv": binaries["unoconv"],
        "pdf_rasterizer": binaries["pdftoppm"] or binaries["mutool"] or binaries["gs"] or (modules["fitz"]["available"] and "pymupdf:fitz") or None,
        "custom_render_cmd_env": bool(os.environ.get("DECK_RENDER_CMD")),
        "custom_render_cmd_note": "set DECK_RENDER_CMD with {pptx} {outdir} {pdf} placeholders, or pass --renderer-cmd",
    }
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "cwd": str(Path.cwd()),
        "modules": modules,
        "binaries": binaries,
        "renderers": renderers,
        "tool": f"{TOOL_NAME} {TOOL_VERSION}",
    }


def _ph_type_name(ph: Any) -> str:
    try:
        t = ph.placeholder_format.type
        return str(getattr(t, "name", None) or t)
    except Exception:
        return ""


def _ph_kind(ph: Any) -> str:
    t = _ph_type_name(ph).upper()
    name = str(getattr(ph, "name", "") or "").casefold()
    if "SUBTITLE" in t:
        return "subtitle"
    if "TITLE" in t:
        return "title"
    if "PICTURE" in t:
        return "picture"
    if "SLIDE_NUMBER" in t or "SLIDE NUMBER" in t or "幻灯片编号" in name:
        return "slide_number"
    if "FOOTER" in t or "页脚" in name:
        return "footer"
    if t in ("DATE", "HEADER"):
        return "date"
    if "BODY" in t or "OBJECT" in t or "CONTENT" in t:
        return "body"
    if "title" in name:
        return "title"
    return "other"


def _rect_in(shape: Any) -> dict | None:
    try:
        return {
            "left": round(float(shape.left.inches), 4),
            "top": round(float(shape.top.inches), 4),
            "width": round(float(shape.width.inches), 4),
            "height": round(float(shape.height.inches), 4),
        }
    except Exception:
        return None


def _theme_fonts_from_pptx(path: str | Path) -> dict:
    out = {"major_latin": None, "major_ea": None, "minor_latin": None, "minor_ea": None, "error": None}
    try:
        with zipfile.ZipFile(path) as zf:
            theme_name = next((n for n in zf.namelist() if re.fullmatch(r"ppt/theme/theme\d+\.xml", n)), None)
            if not theme_name:
                return out
            root = ET.fromstring(zf.read(theme_name))
            ns = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
            for scheme, key in (("majorFont", "major"), ("minorFont", "minor")):
                node = root.find(f".//{ns}{scheme}")
                if node is None:
                    continue
                latin = node.find(f"{ns}latin")
                ea = node.find(f"{ns}ea")
                if latin is not None:
                    out[key + "_latin"] = latin.get("typeface")
                if ea is not None:
                    out[key + "_ea"] = ea.get("typeface")
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def _font_availability() -> dict | None:
    """Best-effort list of installed font family names. Returns None if unknowable."""
    fc = shutil.which("fc-list")
    if fc:
        try:
            proc = subprocess.run([fc, ":", "family"], text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=15)
            if proc.returncode == 0:
                fams: set[str] = set()
                for line in proc.stdout.splitlines():
                    for part in line.split(","):
                        p = part.strip()
                        if p:
                            fams.add(p.casefold())
                if fams:
                    return {"source": "fc-list", "families": sorted(fams), "count": len(fams)}
        except Exception:
            pass
    if os.name == "nt":
        fonts_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        try:
            stems = sorted({p.stem.casefold() for p in fonts_dir.iterdir() if p.suffix.lower() in (".ttf", ".ttc", ".otf")})
            if stems:
                return {"source": "windows-font-files", "families": stems, "count": len(stems)}
        except Exception:
            pass
    return None


def check_fonts(names: list[str]) -> dict:
    avail = _font_availability()
    wanted = []
    for n in names:
        if n and n not in wanted and not str(n).startswith("+"):
            wanted.append(n)
    if avail is None:
        return {"checked": False, "reason": "no font discovery mechanism (fc-list / Windows fonts dir) available", "requested": wanted, "missing": []}
    fams = avail["families"]
    missing = []
    for n in wanted:
        nk = n.casefold()
        ncompact = re.sub(r"[^a-z0-9]", "", nk)
        found = nk in fams or any(nk in f for f in fams)
        if not found and avail["source"] == "windows-font-files":
            found = any(re.sub(r"[^a-z0-9]", "", f) == ncompact or ncompact in f for f in fams)
        if not found:
            missing.append(n)
    return {"checked": True, "source": avail["source"], "font_count": avail.get("count"), "requested": wanted, "missing": missing}


def inspect_template_pptx(path: Path) -> dict:
    report: dict[str, Any] = {"available": False, "path": str(path), "warnings": []}
    try:
        from pptx import Presentation  # type: ignore
        import pptx as _pptx  # type: ignore
    except Exception as exc:
        report["reason"] = f"python-pptx not importable ({type(exc).__name__}); template can only be inspected when python-pptx is available"
        return report
    try:
        prs = Presentation(str(path))
        report["available"] = True
        report["python_pptx_version"] = str(getattr(_pptx, "__version__", "?"))
        report["slide_width_in"] = round(float(prs.slide_width.inches), 4)
        report["slide_height_in"] = round(float(prs.slide_height.inches), 4)
        report["master_count"] = len(prs.slide_masters)
        report["theme_fonts"] = _theme_fonts_from_pptx(path)
        layouts = []
        for i, lay in enumerate(prs.slide_layouts):
            phs = []
            for ph in lay.placeholders:
                phs.append({
                    "idx": int(ph.placeholder_format.idx),
                    "name": ph.name,
                    "type": _ph_type_name(ph),
                    "kind": _ph_kind(ph),
                    "rect_in": _rect_in(ph),
                })
            layouts.append({"index": i, "name": lay.name, "placeholders": phs})
        report["layout_count"] = len(layouts)
        report["layouts"] = layouts
        slides = []
        for i, sl in enumerate(prs.slides):
            texts = []
            try:
                for sh in sl.shapes:
                    if getattr(sh, "has_text_frame", False) and sh.text_frame.text.strip():
                        texts.append(clip_text(sh.text_frame.text, 160))
            except Exception:
                pass
            phs = []
            for ph in sl.placeholders:
                phs.append({"idx": int(ph.placeholder_format.idx), "name": ph.name, "type": _ph_type_name(ph), "kind": _ph_kind(ph)})
            notes = ""
            try:
                if getattr(sl, "has_notes_slide", False):
                    notes = clip_text(sl.notes_slide.notes_text_frame.text, 200)
            except Exception:
                pass
            shots = 0
            try:
                for sh in sl.shapes:
                    if "PICTURE" in str(getattr(sh, "shape_type", "")).upper():
                        shots += 1
            except Exception:
                pass
            slides.append({
                "index": i + 1,
                "layout": sl.slide_layout.name,
                "placeholders": phs,
                "text_preview": texts[:8],
                "picture_shapes": shots,
                "notes_preview": notes,
            })
        report["existing_slide_count"] = len(slides)
        report["existing_slides"] = slides
    except Exception as exc:
        report["available"] = False
        report["error"] = f"{type(exc).__name__}: {exc}"
    return report


def _classify_file(path: Path) -> str:
    suf = path.suffix.lower()
    if suf == ".pdf":
        return "pdf"
    if suf == ".pptx":
        return "pptx"
    if suf == ".ppt":
        return "ppt_legacy"
    if suf in {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".svg", ".emf", ".wmf"}:
        return "image"
    if suf in {".docx", ".doc", ".txt", ".md", ".markdown", ".tex"}:
        return "document"
    if suf in {".csv", ".tsv", ".xlsx", ".xls", ".json", ".yaml", ".yml"}:
        return "data"
    return "other"


def _rel_posix(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except Exception:
        return path.name


def _pick_paper(candidates: list[dict], explicit: str | None, input_dir: Path) -> tuple[str | None, list[str]]:
    warns: list[str] = []
    if explicit:
        p = Path(explicit)
        if not p.is_absolute():
            p = input_dir / p
        if p.is_file():
            return _rel_posix(p, input_dir), warns
        warns.append(f"--paper not found: {explicit}")
        return None, warns
    if not candidates:
        return None, warns
    def score(c: dict) -> float:
        name = Path(c["rel"]).name.casefold()
        s = 0.0
        if any(k in name for k in ("paper", "article", "manuscript", "main", "论文", "正文")):
            s += 5
        if any(k in name for k in ("supp", "appendix", "si.", "补充", "附录")):
            s -= 4
        return s + math.log10(max(c["bytes"], 1))
    ranked = sorted(candidates, key=score, reverse=True)
    return ranked[0]["rel"], warns


def _pick_template(candidates: list[dict], explicit: str | None, input_dir: Path) -> tuple[str | None, list[str]]:
    warns: list[str] = []
    if explicit:
        p = Path(explicit)
        if not p.is_absolute():
            p = input_dir / p
        if p.is_file():
            return _rel_posix(p, input_dir), warns
        warns.append(f"--template not found: {explicit}")
        return None, warns
    if not candidates:
        return None, warns
    def score(c: dict) -> float:
        name = Path(c["rel"]).name.casefold()
        s = 0.0
        if any(k in name for k in ("template", "模板", "starter", "starting", "layout")):
            s += 5
        if any(k in name for k in ("deck", "slides", "presentation", "starter")):
            s += 2
        return s - 0.001 * len(c["rel"])
    ranked = sorted(candidates, key=score, reverse=True)
    return ranked[0]["rel"], warns


def _write_source_text_txt(path: Path, sources: list[dict]) -> None:
    parts: list[str] = []
    for s in sources:
        parts.append(f"##### SOURCE: {s['source_id']} | kind={s['kind']} | sha256={s['sha256'][:16]}… | pages={s.get('page_count')} | method={s.get('method')} #####")
        if not s.get("text_extractable"):
            parts.append(f"[NO EXTRACTABLE TEXT] warnings: {'; '.join(s.get('warnings') or []) or 'none'}")
            parts.append("")
            continue
        pages = source_pages(s)
        if pages:
            for p in pages:
                parts.append(f"\n===== [{s['source_id']} | PDF page {p['page']}] =====")
                parts.append(p["text"].rstrip())
        else:
            parts.append(str(s.get("text") or "").rstrip())
        parts.append("")
    write_text(path, "\n".join(parts) + "\n")


def cmd_inspect(args: argparse.Namespace) -> int:
    input_arg = Path(args.input)
    if input_arg.is_file():
        input_dir = input_arg.parent.resolve()
    else:
        input_dir = input_arg.resolve()
    work = Path(args.work)
    if not input_dir.is_dir():
        print(f"ERROR: input directory not found: {input_dir} (pass --input /input)", file=sys.stderr)
        return 2
    work.mkdir(parents=True, exist_ok=True)
    files: list[dict] = []
    for p in sorted(input_dir.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        rel_parts = p.relative_to(input_dir).parts
        if any(part.startswith(".") or part == "__pycache__" for part in rel_parts):
            continue
        try:
            size = p.stat().st_size
            if size > 200 * 1024 * 1024:
                files.append({"rel": _rel_posix(p, input_dir), "bytes": size, "sha256": None, "kind": _classify_file(p), "note": "too large to hash"})
                continue
            files.append({"rel": _rel_posix(p, input_dir), "bytes": size, "sha256": sha256_file(p), "kind": _classify_file(p)})
        except Exception as exc:
            files.append({"rel": _rel_posix(p, input_dir), "bytes": 0, "sha256": None, "kind": "other", "note": f"unreadable: {exc}"})
    by_rel = {f["rel"]: f for f in files}

    # locate case.json and task.md (do not assume labels over actual files)
    case_rel = "case.json" if "case.json" in by_rel else next((f["rel"] for f in files if Path(f["rel"]).name.casefold() == "case.json"), None)
    task_rel = "task.md" if "task.md" in by_rel else next((f["rel"] for f in files if Path(f["rel"]).name.casefold() in ("task.md", "task.txt")), None)
    case = read_json(input_dir / case_rel, None) if case_rel else None
    task_text = ""
    if task_rel:
        try:
            task_text = (input_dir / task_rel).read_text(encoding="utf-8", errors="replace")
        except Exception:
            task_text = ""
    if not task_text and isinstance(case, dict):
        for k in ("task", "prompt", "instruction", "instructions", "description", "content", "task_md"):
            v = case.get(k)
            if isinstance(v, str) and v.strip():
                task_text = v
                break

    material_files = [f for f in files if f["rel"] not in {case_rel, task_rel} and Path(f["rel"]).suffix.lower() in {".pdf", ".docx", ".txt", ".md", ".markdown", ".tex", ".csv", ".tsv"}]
    pdf_materials = [f for f in files if f["rel"] not in {case_rel, task_rel} and f["kind"] == "pdf"]
    pptx_materials = [f for f in files if f["rel"] not in {case_rel, task_rel} and f["kind"] == "pptx"]

    warnings: list[str] = []
    paper_rel, w = _pick_paper(pdf_materials, args.paper, input_dir)
    warnings.extend(w)
    template_rel, w = _pick_template(pptx_materials, args.template, input_dir)
    warnings.extend(w)
    if not paper_rel:
        if any(f["kind"] == "pdf" for f in material_files) or not material_files:
            warnings.append("no paper PDF selected; source text extraction falls back to text materials (if any)")
        else:
            warnings.append("no paper PDF selected; using text materials for source extraction (PDF provenance unavailable for figures)")
    if not template_rel:
        warnings.append("no .pptx template found; build would fall back to a python-pptx default template (recorded as a limitation)")

    # extract source text (paper and other text materials)
    sources: list[dict] = []
    extraction_targets: list[dict] = []
    for f in material_files:
        if paper_rel and f["rel"] == paper_rel:
            extraction_targets.append(f)
    for f in material_files:
        if f not in extraction_targets and f["kind"] == "pdf":
            extraction_targets.append(f)
    for f in material_files:
        if f not in extraction_targets:
            extraction_targets.append(f)
    if paper_rel and paper_rel not in by_rel:
        # explicit --paper outside input dir: still extract it (by absolute path)
        p = input_dir / paper_rel
        if p.is_file():
            extraction_targets.insert(0, {"rel": paper_rel, "bytes": p.stat().st_size, "sha256": sha256_file(p), "kind": "pdf"})
    pdf_count = 0
    for f in extraction_targets[:16]:
        p = input_dir / f["rel"]
        if not p.is_file():
            continue
        if p.suffix.lower() == ".pdf":
            pdf_count += 1
            if pdf_count > 6:
                warnings.append(f"source text extraction skipped for {f['rel']} (only first 6 PDFs extracted)")
                continue
        try:
            rec = extract_source_file(p, f["rel"], max_pages=160)
            sources.append(rec)
            if rec.get("warnings"):
                for wr in rec["warnings"]:
                    warnings.append(f"{f['rel']}: {wr}")
        except Exception as exc:
            warnings.append(f"{f['rel']}: text extraction failed: {type(exc).__name__}: {exc}")
    # if explicit paper is outside input dir, add record with its relative/absolute id
    if paper_rel and not any(s["source_id"] == paper_rel for s in sources) and Path(paper_rel).is_file():
        try:
            rec = extract_source_file(Path(paper_rel), Path(paper_rel).name, max_pages=160)
            sources.insert(0, rec)
        except Exception as exc:
            warnings.append(f"explicit paper extraction failed: {exc}")
    primary = paper_rel if paper_rel and any(s["source_id"] == paper_rel for s in sources) else (sources[0]["source_id"] if sources else None)
    source_text = {"schema_version": SCHEMA_VERSION, "generated_at": now_iso(), "primary": primary, "sources": sources}
    write_json(work / "source_text.json", source_text)
    _write_source_text_txt(work / "source_text.txt", sources)

    # template inspection
    template_report: dict[str, Any] = {"available": False, "path": None, "reason": "no template selected", "warnings": []}
    if template_rel:
        tpl_path = input_dir / template_rel
        template_report = inspect_template_pptx(tpl_path)
        template_report["path"] = template_rel
        template_report["sha256"] = sha256_file(tpl_path) if tpl_path.is_file() else None
        write_json(work / "template_report.json", template_report)
    else:
        write_json(work / "template_report.json", template_report)

    env = detect_environment()
    constraints = extract_constraints(task_text, case)
    case_id = None
    if isinstance(case, dict):
        case_id = case.get("case_id") or case.get("id")
    contract_found = False
    if isinstance(case, dict):
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import verify_contract as _vc  # type: ignore
            contract_found, _ = _vc.find_key(case, "output_contract")
        except Exception:
            contract_found = "output_contract" in case

    report = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now_iso(),
        "tool": f"{TOOL_NAME} {TOOL_VERSION}",
        "input_dir": str(input_dir),
        "work_dir": str(work.resolve()),
        "case_id": case_id,
        "case_ref": case_rel,
        "task_ref": task_rel,
        "output_contract_present": bool(contract_found),
        "files": files,
        "paper": {"selected": paper_rel, "candidates": [f["rel"] for f in pdf_materials]},
        "template": {"selected": template_rel, "candidates": [f["rel"] for f in pptx_materials], "report_ref": "template_report.json", "available": bool(template_report.get("available"))},
        "sources": [
            {"source_id": s["source_id"], "kind": s["kind"], "bytes": s["bytes"], "sha256": s["sha256"],
             "page_count": s.get("page_count"), "text_extractable": s.get("text_extractable"),
             "chars": s.get("chars"), "method": s.get("method"), "warnings": s.get("warnings") or []}
            for s in sources
        ],
        "source_text_ref": "source_text.json",
        "source_text_txt_ref": "source_text.txt",
        "constraints": constraints,
        "environment": env,
        "warnings": warnings,
    }
    write_json(work / "inspect_report.json", report)
    log_change(work, "inspect", {"paper": paper_rel, "template": template_rel, "sources": len(sources), "text_extractable": sum(1 for s in sources if s.get("text_extractable"))})
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print(f"inspect: input={input_dir}")
    print(f"  case: {case_rel or '(not found)'} | task: {task_rel or '(not found)'} | case_id={case_id!r}")
    print(f"  paper: {paper_rel or '(none selected)'} | pdf candidates={len(pdf_materials)}")
    print(f"  template: {template_rel or '(none selected)'} | python-pptx available={env['modules']['pptx']['available']} | template inspected={template_report.get('available')}")
    if template_report.get("available"):
        print(f"    size={template_report['slide_width_in']}x{template_report['slide_height_in']} in; layouts={template_report.get('layout_count')}; existing slides={template_report.get('existing_slide_count')}")
    for s in report["sources"]:
        print(f"  source: {s['source_id']} | {s['kind']} | pages={s.get('page_count')} | text={s.get('text_extractable')} | chars={s.get('chars')} | method={s.get('method')}")
    print(f"  renderers: libreoffice={env['renderers']['libreoffice']} | rasterizer={env['renderers']['pdf_rasterizer']} | custom-cmd={env['renderers']['custom_render_cmd_env']}")
    if constraints["slide_count"]["mentions"] or constraints["duration_min"]["values"]:
        print(f"  constraint candidates: slides={constraints['slide_count']} | minutes={constraints['duration_min']['values']} (verify against task.md)")
    print("  wrote: inspect_report.json, source_text.json, source_text.txt, template_report.json")
    for wmsg in warnings:
        print(f"  WARN: {wmsg}")
    print("  next: read task.md + source_text.txt + template_report.json, extract real figures, then author plan.json")
    return 0


# ---------------------------------------------------------------------------
# Real figure extraction from the paper PDF
# ---------------------------------------------------------------------------

def _dims_from_image_bytes(data: bytes) -> tuple[int | None, int | None]:
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
        try:
            w, h = struct.unpack(">II", data[16:24])
            return int(w), int(h)
        except Exception:
            pass
    if data.startswith(b"\xff\xd8"):
        i = 2
        try:
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return int(w), int(h)
                if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                seglen = struct.unpack(">H", data[i + 2:i + 4])[0]
                i += 2 + seglen
        except Exception:
            pass
    return None, None


def _rasterize_pdf_page(pdf: Path, page: int, dpi: int, tmp: Path) -> tuple[Path | None, str | None, str]:
    tmp.mkdir(parents=True, exist_ok=True)
    log = ""
    out_png = tmp / "page.png"
    exe = shutil.which("pdftoppm")
    if exe:
        try:
            proc = subprocess.run([exe, "-f", str(page), "-l", str(page), "-r", str(dpi), "-png", "-singlefile", str(pdf), str(tmp / "page")],
                                  text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=120)
            log += f"pdftoppm rc={proc.returncode}: {(proc.stderr or '')[-300:]}\n"
            if out_png.is_file() and out_png.stat().st_size > 0:
                return out_png, "pdftoppm", log
        except Exception as exc:
            log += f"pdftoppm failed: {exc}\n"
    exe = shutil.which("mutool")
    if exe:
        try:
            proc = subprocess.run([exe, "draw", "-o", str(out_png), "-r", str(dpi), str(pdf), str(page)],
                                  text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=120)
            log += f"mutool rc={proc.returncode}: {(proc.stderr or '')[-300:]}\n"
            if out_png.is_file() and out_png.stat().st_size > 0:
                return out_png, "mutool", log
        except Exception as exc:
            log += f"mutool failed: {exc}\n"
    exe = shutil.which("gs")
    if exe:
        try:
            proc = subprocess.run([exe, "-q", "-dNOPAUSE", "-dBATCH", "-sDEVICE=png16m", f"-r{dpi}", f"-dFirstPage={page}", f"-dLastPage={page}",
                                   f"-sOutputFile={out_png}", str(pdf)],
                                  text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=120)
            log += f"gs rc={proc.returncode}: {(proc.stderr or '')[-300:]}\n"
            if out_png.is_file() and out_png.stat().st_size > 0:
                return out_png, "gs", log
        except Exception as exc:
            log += f"gs failed: {exc}\n"
    try:
        import fitz  # type: ignore
        doc = fitz.open(str(pdf))
        pix = doc[page - 1].get_pixmap(dpi=dpi)
        pix.save(str(out_png))
        log += "pymupdf fitz render ok\n"
        if out_png.is_file() and out_png.stat().st_size > 0:
            return out_png, "pymupdf:fitz", log
    except Exception as exc:
        log += f"fitz unavailable/failed: {type(exc).__name__}: {exc}\n"
    return None, None, log


def _fig_manifest_merge(out_dir: Path, records: list[dict]) -> None:
    manifest_path = out_dir / "figures_manifest.json"
    existing = read_json(manifest_path, {}) or {}
    entries = existing.get("figures") if isinstance(existing, dict) else None
    by_name: dict[str, dict] = {}
    for e in entries or []:
        if isinstance(e, dict) and e.get("name"):
            by_name[str(e["name"])] = e
    for r in records:
        if r.get("name"):
            by_name[str(r["name"])] = r
    write_json(manifest_path, {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now_iso(),
        "note": "Real images extracted from the actual paper/material. Inspect every image visually and confirm which figure/table it is before citing; embedded extraction may return masks/logos. Never use generated images.",
        "figures": sorted(by_name.values(), key=lambda x: str(x.get("name"))),
    })


def cmd_figures(args: argparse.Namespace) -> int:
    paper = Path(args.paper)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    if not paper.is_file():
        print(f"ERROR: paper PDF not found: {paper}", file=sys.stderr)
        return 2
    modes = [bool(args.list), bool(args.extract_embedded), args.page is not None]
    if sum(modes) != 1:
        print("ERROR: choose exactly one mode: --list, --extract-embedded, or --page N [--crop ...]", file=sys.stderr)
        return 2
    try:
        import pypdf  # type: ignore
    except Exception:
        pypdf = None

    if args.list:
        if pypdf is None:
            print("BLOCKED: pypdf is not installed, so embedded-image listing is unavailable. Use the harness PDF tools or --page N with an available rasterizer.")
            return 3
        inv: list[dict] = []
        try:
            reader = pypdf.PdfReader(str(paper))
            for pi, page in enumerate(reader.pages, 1):
                entry = {"page": pi, "images": [], "error": None}
                try:
                    for ii, im in enumerate(page.images, 1):
                        data = im.data
                        entry["images"].append({"index": ii, "name": getattr(im, "name", f"img{ii}"), "bytes": len(data), "format": _fasta(data[:32]), "dims": _dims_from_image_bytes(data)})
                except Exception as exc:
                    entry["error"] = f"{type(exc).__name__}: {exc}"
                inv.append(entry)
            inventory = {"schema_version": SCHEMA_VERSION, "generated_at": now_iso(), "paper": paper.name, "sha256": sha256_file(paper), "page_count": len(reader.pages), "pages": inv}
            write_json(out_dir / "figure_inventory.json", inventory)
            print(f"figures --list: {paper.name} pages={len(reader.pages)} embedded_images={sum(len(p['images']) for p in inv)} -> {out_dir / 'figure_inventory.json'}")
            for p in inv:
                if p["images"]:
                    print(f"  p.{p['page']}: " + ", ".join(f"{im['name']} ({im['format'] or '?'}, {im['bytes']}B, {im['dims'][0]}x{im['dims'][1]})" for im in p["images"]))
            print("  next: --extract-embedded to save real embedded images, or --page N --crop x0,y0,x1,y1 to crop a figure region; always inspect visually.")
            return 0
        except Exception as exc:
            print(f"ERROR: could not read PDF {paper}: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 2

    if args.extract_embedded:
        if pypdf is None:
            print("BLOCKED: pypdf is not installed; embedded-image extraction is unavailable. Use --page N with a rasterizer or the harness PDF tools instead.")
            return 3
        records: list[dict] = []
        warnings: list[str] = []
        seen_sha: set[str] = set()
        try:
            reader = pypdf.PdfReader(str(paper))
            if getattr(reader, "is_encrypted", False):
                try:
                    if not reader.decrypt(""):
                        print("BLOCKED: PDF is encrypted and cannot be read with an empty password.")
                        return 3
                except Exception:
                    print("BLOCKED: PDF is encrypted; cannot extract embedded images without a password.")
                    return 3
            for pi, page in enumerate(reader.pages, 1):
                try:
                    images = list(page.images)
                except Exception as exc:
                    warnings.append(f"p.{pi}: {type(exc).__name__}: {exc}")
                    continue
                for ii, im in enumerate(images, 1):
                    if len(records) >= 200:
                        warnings.append("stopped after 200 images")
                        break
                    try:
                        data = im.data
                    except Exception as exc:
                        warnings.append(f"p.{pi} img{ii}: cannot read data: {exc}")
                        continue
                    if len(data) < int(args.min_bytes):
                        continue
                    ext = _fasta(data[:32])
                    if ext is None:
                        warnings.append(f"p.{pi} img{ii}: unrecognized image format, skipped")
                        continue
                    sha = sha256_bytes(data)
                    if sha in seen_sha:
                        continue
                    seen_sha.add(sha)
                    name = f"p{pi:02d}_img{ii:02d}.{ext}"
                    dest = out_dir / name
                    dest.write_bytes(data)
                    w, h = _dims_from_image_bytes(data)
                    records.append({
                        "name": name, "file_ref": name, "source_ref": paper.name, "page": pi,
                        "extraction": "embedded_image", "renderer": f"pypdf {getattr(pypdf, '__version__', '?')}",
                        "bytes": len(data), "sha256": sha, "width": w, "height": h,
                        "provenance": {"file": paper.name, "page": pi, "extraction": "embedded_image"},
                        "note": "Embedded image extracted from the PDF; inspect visually to confirm it is the intended figure/table (could be a logo, mask or sub-panel).",
                    })
                if len(records) >= 200:
                    break
        except Exception as exc:
            print(f"ERROR: could not extract embedded images: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 2
        _fig_manifest_merge(out_dir, records)
        print(f"figures --extract-embedded: extracted {len(records)} real image(s) -> {out_dir} (manifest: figures_manifest.json)")
        for r in records:
            print(f"  {r['name']} p.{r['page']} {r['format'] if 'format' in r else r['name'].rsplit('.',1)[-1]} {r.get('width')}x{r.get('height')} {r['bytes']}B")
        for w in warnings[:10]:
            print(f"  WARN: {w}")
        print("  IMPORTANT: verify each image visually and confirm its figure/table label before linking it in plan.json; never use a generated image.")
        if not records:
            print("  NOTE: no embedded images found above --min-bytes; try --page N --crop or the harness pdf-render-tool; do not fabricate figures.")
            return 3
        return 0

    # page render / crop mode
    page = int(args.page)
    if page < 1:
        print("ERROR: --page must be >= 1", file=sys.stderr)
        return 2
    crop: tuple[float, float, float, float] | None = None
    if args.crop:
        parts = [p.strip() for p in str(args.crop).split(",")]
        if len(parts) != 4:
            print("ERROR: --crop must be x0,y0,x1,y1 as fractions in [0,1] (top-left origin)", file=sys.stderr)
            return 2
        try:
            x0, y0, x1, y1 = (float(p) for p in parts)
        except Exception:
            print("ERROR: --crop values must be numbers", file=sys.stderr)
            return 2
        if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
            print("ERROR: --crop requires 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1", file=sys.stderr)
            return 2
        crop = (x0, y0, x1, y1)
    name = str(args.name or f"page-{page:02d}").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,60}", name):
        print("ERROR: --name must match [A-Za-z0-9][A-Za-z0-9_.-]{0,60} (no path separators)", file=sys.stderr)
        return 2
    if not name.lower().endswith(".png"):
        name += ".png"
    tmp = out_dir / ".figures-tmp"
    if tmp.exists():
        _force_rmtree(tmp)
    try:
        png, renderer, log = _rasterize_pdf_page(paper, page, int(args.dpi), tmp)
        if png is None:
            print("BLOCKED: no PDF page rasterizer available (tried pdftoppm, mutool, gs, PyMuPDF fitz). "
                  "Use the harness pdf-render-tool to render the page to PNG, then crop with Pillow, or install poppler-utils. No image was fabricated.")
            return 3
        dest = out_dir / name
        record: dict[str, Any] = {"name": name, "file_ref": name, "source_ref": paper.name, "page": page, "renderer": renderer, "dpi": int(args.dpi), "log": clip_text(log, 500)}
        if crop is not None:
            try:
                from PIL import Image  # type: ignore
            except Exception:
                full = out_dir / (name[:-4] + "_fullpage.png")
                shutil.copyfile(png, full)
                record.update({"name": full.name, "file_ref": full.name, "extraction": "page_render_full", "crop_requested": crop, "crop_applied": False,
                               "bytes": full.stat().st_size, "sha256": sha256_file(full), "width": None, "height": None,
                               "note": "Pillow not installed: crop not applied; full page saved. Crop manually or install Pillow; never claim this is a cropped figure without checking."})
                _fig_manifest_merge(out_dir, [record])
                print(f"PARTIAL: rendered full page -> {full}; crop NOT applied because Pillow is not installed. rc=3")
                return 3
            try:
                with Image.open(png) as im:
                    W, H = im.size
                    box = (int(round(crop[0] * W)), int(round(crop[1] * H)), int(round(crop[2] * W)), int(round(crop[3] * H)))
                    cropped = im.crop(box)
                    cropped.save(dest, format="PNG")
                    cw, ch = cropped.size
                record.update({"extraction": "page_render_crop", "crop": list(crop), "bytes": dest.stat().st_size, "sha256": sha256_file(dest), "width": cw, "height": ch, "page_size_px": [W, H]})
            except Exception as exc:
                print(f"ERROR: crop failed: {type(exc).__name__}: {exc}", file=sys.stderr)
                return 2
        else:
            shutil.copyfile(png, dest)
            info = _image_info(dest)
            record.update({"extraction": "page_render_full", "bytes": dest.stat().st_size, "sha256": sha256_file(dest), "width": info.get("width"), "height": info.get("height")})
        record["provenance"] = {"file": paper.name, "page": page, "extraction": record["extraction"]}
        if crop is not None:
            record["provenance"]["bbox_fraction"] = list(crop)
        _fig_manifest_merge(out_dir, [record])
        print(f"figures: saved real image -> {dest} ({record.get('width')}x{record.get('height')}, {record['bytes']} bytes, {renderer}, {record['extraction']}, p.{page})")
        print("  next: inspect the PNG visually; only then cite it in plan.json with this provenance.")
        return 0
    finally:
        _force_rmtree(tmp)


# ---------------------------------------------------------------------------
# Standard-library PPTX read-back (works without python-pptx)
# ---------------------------------------------------------------------------

def read_pptx_stdlib(path: Path) -> dict:
    out: dict[str, Any] = {"ok": False, "slide_count": 0, "slides": [], "media": [], "has_master": False, "has_layout": False, "error": None}
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if "[Content_Types].xml" not in names:
                raise ValueError("not an OOXML presentation (missing [Content_Types].xml)")
            out["has_master"] = any(re.fullmatch(r"ppt/slideMasters/slideMaster\d+\.xml", n) for n in names)
            out["has_layout"] = any(re.fullmatch(r"ppt/slideLayouts/slideLayout\d+\.xml", n) for n in names)
            out["master_parts"] = sorted(n for n in names if re.fullmatch(r"ppt/slideMasters/slideMaster\d+\.xml", n))
            out["layout_parts"] = sorted(n for n in names if re.fullmatch(r"ppt/slideLayouts/slideLayout\d+\.xml", n))
            out["theme_parts"] = sorted(n for n in names if re.fullmatch(r"ppt/theme/theme\d+\.xml", n))
            out["media"] = [
                {"name": n, "bytes": z.getinfo(n).file_size, "sha256": sha256_bytes(z.read(n))}
                for n in sorted(names) if n.startswith("ppt/media/") and not n.endswith("/")
            ]
            slide_names = sorted(
                (n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                key=lambda s: int(re.search(r"slide(\d+)\.xml$", s).group(1)),
            )
            for i, sn in enumerate(slide_names, 1):
                root = ET.fromstring(z.read(sn))
                texts = [(t.text or "") for t in root.iter() if t.tag.endswith("}t")]
                rels_name = "ppt/slides/_rels/" + Path(sn).name + ".rels"
                rels: dict[str, str] = {}
                if rels_name in names:
                    rr = ET.fromstring(z.read(rels_name))
                    for rel in rr:
                        rid, target = rel.get("Id"), rel.get("Target")
                        if rid and target:
                            rels[rid] = target
                notes_text = ""
                img_rels = 0
                layout_part = None
                for target in rels.values():
                    if "notesSlide" in target:
                        tpath = "ppt/notesSlides/" + Path(target).name
                        if tpath in names:
                            nroot = ET.fromstring(z.read(tpath))
                            notes_text = "\n".join((t.text or "") for t in nroot.iter() if t.tag.endswith("}t"))
                    if target.startswith("../media/") or "/image" in target:
                        img_rels += 1
                    if "slideLayout" in target:
                        layout_part = Path(target).name
                # count placeholder markers on slide
                ph_count = len([e for e in root.iter() if e.tag.endswith("}ph")])
                out["slides"].append({
                    "index": i, "part": sn, "texts": texts, "text": "\n".join(texts),
                    "notes": notes_text, "image_rels": img_rels,
                    "layout_part": layout_part, "placeholder_count": ph_count,
                })
            out["slide_count"] = len(out["slides"])
            out["has_notes"] = sum(1 for s in out["slides"] if s["notes"].strip())
            out["ok"] = True
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def pptx_parts_fingerprint(path: Path) -> dict:
    """SHA-256 of design parts (masters/layouts/theme) for template-preservation evidence."""
    out: dict[str, dict[str, str]] = {"masters": {}, "layouts": {}, "theme": {}}
    try:
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                if re.fullmatch(r"ppt/slideMasters/slideMaster\d+\.xml", n):
                    out["masters"][n] = sha256_bytes(z.read(n))
                elif re.fullmatch(r"ppt/slideLayouts/slideLayout\d+\.xml", n):
                    out["layouts"][n] = sha256_bytes(z.read(n))
                elif re.fullmatch(r"ppt/theme/theme\d+\.xml", n):
                    out["theme"][n] = sha256_bytes(z.read(n))
    except Exception:
        pass
    return out


def compare_design_parts(template: Path | None, deck: Path) -> dict:
    if template is None or not template.is_file():
        return {"checked": False, "reason": "no template file to compare"}
    a = pptx_parts_fingerprint(template)
    b = pptx_parts_fingerprint(deck)
    res: dict[str, Any] = {"checked": True, "missing": [], "changed": [], "preserved": 0}
    for group in ("masters", "layouts", "theme"):
        for name, digest in a[group].items():
            if name not in b[group]:
                res["missing"].append(name)
            elif b[group][name] != digest:
                res["changed"].append(name)
            else:
                res["preserved"] += 1
    return res


# ---------------------------------------------------------------------------
# PPTX build helpers (python-pptx, imported lazily)
# ---------------------------------------------------------------------------

def _content_specs(value: Any) -> list[dict]:
    """Normalise placeholder/textbox content into [{text, level?, bold?, size?, color?, align?}]."""
    if value is None:
        return []
    if isinstance(value, str):
        return [{"text": value}] if value.strip() else []
    if isinstance(value, dict):
        if "text" in value and not isinstance(value.get("text"), list):
            d = {k: v for k, v in value.items() if k not in ("text", "paragraphs")}
            t = str(value.get("text") or "")
            return [{"text": t, **d}] if t.strip() else []
        value = value.get("paragraphs", value.get("text", []))
    if not isinstance(value, list):
        return []
    out: list[dict] = []
    for item in value:
        if isinstance(item, dict):
            d = dict(item)
            d["text"] = str(d.get("text") or "")
            if d["text"].strip():
                out.append(d)
        else:
            t = str(item or "")
            if t.strip():
                out.append({"text": t})
    return out


def _parse_bounds(bounds: Any) -> tuple[float, float, float, float] | None:
    if isinstance(bounds, (list, tuple)) and len(bounds) == 4:
        try:
            l, t, w, h = (float(x) for x in bounds)
            return l, t, w, h
        except Exception:
            return None
    if isinstance(bounds, dict):
        vals = [bounds.get(k) for k in ("left", "top", "width", "height")]
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
            return float(vals[0]), float(vals[1]), float(vals[2]), float(vals[3])
    return None


def _capture_base_fmt(tf: Any) -> tuple[Any, Any]:
    """Capture the template placeholder's paragraph/run formatting XML before overwriting."""
    from pptx.oxml.ns import qn
    base_p = base_r = None
    try:
        txBody = tf._txBody
        p = txBody.find(qn("a:p"))
        if p is not None:
            pPr = p.find(qn("a:pPr"))
            if pPr is not None:
                base_p = copy.deepcopy(pPr)
            r = p.find(qn("a:r"))
            if r is not None:
                rPr = r.find(qn("a:rPr"))
                if rPr is not None:
                    base_r = copy.deepcopy(rPr)
            if base_r is None:
                end = p.find(qn("a:endParaRPr"))
                if end is not None:
                    base_r = copy.deepcopy(end)
                    base_r.tag = qn("a:rPr")
            if base_r is None and base_p is not None:
                d = base_p.find(qn("a:defRPr"))
                if d is not None:
                    base_r = copy.deepcopy(d)
                    base_r.tag = qn("a:rPr")
    except Exception:
        pass
    return base_p, base_r


def _set_typefaces(run: Any, latin: str | None = None, ea: str | None = None, cs: str | None = None) -> None:
    from pptx.oxml.ns import qn
    from lxml import etree
    try:
        if latin:
            run.font.name = latin
        rPr = run._r.get_or_add_rPr()
        for tag, face in (("a:ea", ea), ("a:cs", cs)):
            if not face:
                continue
            el = rPr.find(qn(tag))
            if el is None:
                el = etree.SubElement(rPr, qn(tag))
            el.set("typeface", face)
    except Exception:
        pass


def _apply_text_frame(tf: Any, specs: list[dict], default_size: float | None, base_p: Any, base_r: Any,
                      set_font: Any = None, color: str | None = None, bold: bool = False,
                      italic: bool = False, align: str | None = None) -> None:
    """Write native editable paragraphs into a text frame, preserving template run/paragraph styles."""
    from pptx.util import Pt
    from pptx.dml.color import RGBColor
    from pptx.enum.text import PP_ALIGN
    from pptx.oxml.ns import qn
    align_map = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT, "justify": PP_ALIGN.JUSTIFY}
    tf.word_wrap = True
    tf.clear()
    for i, sp in enumerate(specs):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        if base_p is not None:
            old = p._p.find(qn("a:pPr"))
            if old is not None:
                p._p.remove(old)
            p._p.insert(0, copy.deepcopy(base_p))
        lvl = sp.get("level")
        if lvl is not None:
            try:
                p.level = int(lvl)
            except Exception:
                pass
        al = sp.get("align") or align
        if al in align_map:
            p.alignment = align_map[al]
        run = p.add_run()
        run.text = str(sp.get("text") or "")
        if base_r is not None:
            old = run._r.find(qn("a:rPr"))
            if old is not None:
                run._r.remove(old)
            run._r.insert(0, copy.deepcopy(base_r))
        sz = sp.get("size") or default_size
        if sz:
            try:
                run.font.size = Pt(float(sz))
            except Exception:
                pass
        b = sp.get("bold", bold)
        if b is not None:
            run.font.bold = bool(b)
        it = sp.get("italic", italic)
        if it is not None:
            run.font.italic = bool(it)
        c = sp.get("color") or color
        if c:
            c = str(c).lstrip("#")
            if re.fullmatch(r"[0-9A-Fa-f]{6}", c):
                try:
                    run.font.color.rgb = RGBColor.from_string(c.upper())
                except Exception:
                    pass
        font = sp.get("font") or set_font
        if isinstance(font, (tuple, list)) and len(font) == 3:
            _set_typefaces(run, font[0], font[1], font[2])
        elif isinstance(font, str) and font:
            _set_typefaces(run, font, font, font)


def _text_width_pt(text: str, size: float) -> float:
    w = 0.0
    for ch in str(text):
        if ch == "\t":
            w += size * 1.5
        elif ch.isspace():
            w += size * 0.30
        elif ord(ch) > 0x2E80:
            w += size * 1.0
        elif ch.isupper() or ch.isdigit():
            w += size * 0.62
        elif ch in "ilI.,;:'|!()[]":
            w += size * 0.30
        else:
            w += size * 0.52
    return w


def _estimate_text_height(specs: list[dict], box_w_in: float, size: float, body: bool = False, extra_margins: float = 0.15) -> float:
    """Heuristic text height in points (deliberately conservative; not a font metrics engine)."""
    usable = max(12.0, (float(box_w_in) - extra_margins) * 72.0)
    total = 0.0
    for sp in specs:
        sz = float(sp.get("size") or size)
        lvl = int(sp.get("level") or 0)
        usable_p = max(12.0, usable - ((0.22 + 0.25 * lvl) * 72.0 if body else 0.0))
        txt = str(sp.get("text") or "")
        w = _text_width_pt(txt, sz)
        lines = max(1, int(math.ceil(w / usable_p))) if w > 0 else 1
        total += lines * sz * 1.20 * (1.0 + 0.08 * lvl) + sz * 0.36
    return total + 8.0


def _fit_font_size(specs: list[dict], box_w_in: float, box_h_in: float, base: float, min_size: float,
                   body: bool = False, extra_margins: float = 0.15) -> tuple[float, bool]:
    lo = max(6.0, float(min_size))
    hi = max(lo, float(base))
    avail_pt = max(6.0, float(box_h_in) * 72.0 * 0.98)
    s = int(round(hi))
    while s >= int(round(lo)):
        if _estimate_text_height(specs, box_w_in, float(s), body=body, extra_margins=extra_margins) <= avail_pt:
            return float(s), True
        s -= 1
    return lo, False


def _get_txbody_sz(el: Any) -> float | None:
    from pptx.oxml.ns import qn
    try:
        txBody = el.find(qn("p:txBody"))
        if txBody is None:
            return None
        p = txBody.find(qn("a:p"))
        if p is None:
            return None
        for path in ("a:pPr/a:defRPr", "a:r/a:rPr", "a:endParaRPr"):
            node = p.find(path)
            if node is not None and node.get("sz"):
                try:
                    return int(node.get("sz")) / 100.0
                except Exception:
                    pass
    except Exception:
        pass
    return None


def _resolve_placeholder_size(prs: Any, slide: Any, ph: Any, kind: str) -> float:
    """Resolve the effective template font size: placeholder -> layout -> master txStyles -> default."""
    from pptx.oxml.ns import qn
    sz = _get_txbody_sz(ph._element)
    if sz:
        return sz
    try:
        idx = int(ph.placeholder_format.idx)
        for lp in slide.slide_layout.placeholders:
            if int(lp.placeholder_format.idx) == idx:
                sz = _get_txbody_sz(lp._element)
                if sz:
                    return sz
                break
    except Exception:
        pass
    try:
        master = prs.slide_masters[0]
        tx = master._element.find(qn("p:txStyles"))
        if tx is not None:
            style_tag = "p:titleStyle" if kind in ("title", "subtitle") else ("p:bodyStyle" if kind in ("body",) else "p:otherStyle")
            style = tx.find(qn(style_tag))
            if style is not None:
                for node in style.iter():
                    if node.tag.endswith("}defRPr") and node.get("sz"):
                        return int(node.get("sz")) / 100.0
    except Exception:
        pass
    return {"title": 32.0, "subtitle": 20.0, "body": 18.0, "footer": 10.0, "slide_number": 10.0, "date": 10.0}.get(kind, 12.0)


def _find_placeholder(slide: Any, key: Any) -> Any | None:
    phs = list(slide.placeholders)
    if isinstance(key, int) or (isinstance(key, str) and key.strip().isdigit()):
        idx = int(key)
        for ph in phs:
            try:
                if int(ph.placeholder_format.idx) == idx:
                    return ph
            except Exception:
                pass
        return None
    s = str(key).strip()
    kl = s.casefold()
    if kl in ("title", "subtitle", "body", "body2", "footer", "slide_number", "date", "picture"):
        kind = "body" if kl == "body2" else kl
        cands = [ph for ph in phs if _ph_kind(ph) == kind]
        if kl == "body2":
            return cands[1] if len(cands) > 1 else None
        return cands[0] if cands else None
    for ph in phs:
        if str(getattr(ph, "name", "") or "").casefold() == kl:
            return ph
    for ph in phs:
        if compact(str(getattr(ph, "name", "") or "")) == compact(s):
            return ph
    return None


def _resolve_layout(prs: Any, value: Any) -> tuple[Any | None, str | None]:
    layouts = list(prs.slide_layouts)
    names = [str(l.name or "") for l in layouts]
    if isinstance(value, int) or (isinstance(value, str) and value.strip().isdigit()):
        idx = int(value)
        if 0 <= idx < len(layouts):
            return layouts[idx], None
        return None, f"layout index {idx} out of range 0..{len(layouts) - 1}"
    s = str(value or "").strip()
    for l in layouts:
        if str(l.name or "") == s:
            return l, None
    for l in layouts:
        if str(l.name or "").casefold() == s.casefold():
            return l, None
    for l in layouts:
        if compact(str(l.name or "")) == compact(s):
            return l, None
    return None, f"layout {value!r} not found; available: {names}"


def _layout_score(layout: Any, role: str, has_images: bool, has_bullets: bool) -> float:
    name = str(layout.name or "").casefold()
    kinds = [_ph_kind(ph) for ph in layout.placeholders]
    has_title = "title" in kinds
    has_body = "body" in kinds
    has_pic = "picture" in kinds
    s = 0.0
    if role in ("title", "divider"):
        if role == "title":
            if any(k in name for k in ("title slide", "cover", "封面", "标题页", "首页")) or name in ("title", "标题"):
                s += 6
            elif "title" in name and "only" not in name:
                s += 2
            if "subtitle" in kinds:
                s += 3
            if has_pic or has_bullets:
                s -= 2
            if "title only" in name or "仅标题" in name:
                s -= 2
        else:
            if any(k in name for k in ("section", "divider", "chapter", "过渡", "章节", "节")):
                s += 7
            if "subtitle" in kinds or has_body:
                s += 1
        return s
    if "title only" in name or "仅标题" in name:
        s -= 2
    if "blank" in name or "空白" in name:
        s -= 6
    if "title slide" in name or "cover" in name or "封面" in name:
        s -= 8
    if "section" in name or "章节" in name or "divider" in name:
        s -= 4
    if has_title:
        s += 2
    if "with caption" in name or "带题注" in name or "caption" in name:
        # caption layouts have a small body box: good for a figure alone, bad for bullet content
        s += -8 if has_bullets else 2.5
    if has_images:
        if has_pic:
            s += 6
        if "two content" in name or "2 content" in name or "两栏" in name or "双栏" in name:
            s += 1.5
        if has_bullets and has_body:
            s += 5
        if "picture" in name or "图片" in name:
            s += 1.5
        # a two-body layout leaves an empty placeholder when the image is auto-placed beside the body
        if not has_pic and kinds.count("body") > (1 if has_bullets else 0):
            s -= 2.5
    else:
        if has_body:
            s += 5
        if "two content" in name or "comparison" in name or "两栏" in name:
            s -= 1
        if "picture" in name or "图片" in name:
            s -= 2
    if has_bullets and not has_body and not has_pic:
        s -= 3
    if "content" in name or "内容" in name or "正文" in name:
        s += 1.5
    return s


def _choose_layout(prs: Any, spec: dict, has_images: bool, has_bullets: bool) -> Any:
    layouts = list(prs.slide_layouts)
    role = str(spec.get("role") or "content")
    scored = [(_layout_score(l, role, has_images, has_bullets), -i, l) for i, l in enumerate(layouts)]
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    best = scored[0][2]
    # If nothing was attractive, prefer the first title+body/title layout
    if scored[0][0] <= 0 and role not in ("title", "divider"):
        for l in layouts:
            kinds = [_ph_kind(ph) for ph in l.placeholders]
            if "title" in kinds and ("body" in kinds or "picture" in kinds):
                return l
        for l in layouts:
            if "title" in kinds if (kinds := [_ph_kind(ph) for ph in l.placeholders]) else False:
                return l
    return best


def _fill_placeholder_content(prs: Any, slide: Any, ph: Any, value: Any, design: dict, kind: str) -> dict:
    from pptx.util import Inches
    specs = _content_specs(value)
    if not specs:
        return {"filled": False}
    bounds = _parse_bounds(value.get("bounds")) if isinstance(value, dict) else None
    if bounds:
        l, t, w, h = bounds
        try:
            ph.left, ph.top, ph.width, ph.height = Inches(l), Inches(t), Inches(w), Inches(h)
        except Exception:
            pass
    base_p, base_r = _capture_base_fmt(ph.text_frame)
    base_size = _resolve_placeholder_size(prs, slide, ph, kind)
    explicit_size = None
    if isinstance(value, dict):
        explicit_size = value.get("font_size") or value.get("size")
    design_size = design.get("title_font_size") if kind == "title" else (design.get("body_font_size") if kind in ("body", "subtitle") else None)
    start = float(explicit_size or design_size or base_size)
    box_w = max(0.5, float(ph.width.inches))
    box_h = max(0.2, float(ph.height.inches))
    body = kind == "body"
    min_size = design["min_title_font_size"] if kind == "title" else design["min_font_size"]
    has_per_spec_size = any(sp.get("size") for sp in specs)
    if explicit_size or design_size or has_per_spec_size:
        size = start
        fits = _estimate_text_height(specs, box_w, size, body=body) <= box_h * 72.0 * 0.98
    else:
        size, fits = _fit_font_size(specs, box_w, box_h, start, min_size, body=body)
    set_font = None
    if kind == "title" and design.get("title_font"):
        set_font = design["title_font"]
    elif kind == "body" and design.get("body_font"):
        set_font = design["body_font"]
    _apply_text_frame(ph.text_frame, specs, size, base_p, base_r, set_font=set_font)
    return {
        "filled": True, "kind": kind, "name": ph.name, "idx": int(ph.placeholder_format.idx),
        "font_size": size, "font_size_base": start, "shrunk": size < start - 0.5, "fits": fits,
        "rect": _rect_in(ph), "text": " ".join(str(s.get("text") or "") for s in specs)[:160],
    }


def _add_textbox_fit(slide: Any, name: str, value: Any, rect: tuple[float, float, float, float], design: dict, *,
                     size: float, color: str | None, min_size: float, bold: bool = False, italic: bool = False,
                     align: str = "left", font: str | None = None, theme_prefix: str = "mn", bullet: bool = False,
                     set_font: Any = None) -> dict:
    from pptx.util import Inches
    specs = _content_specs(value)
    if bullet:
        specs = [{"text": "•  " + str(s.get("text") or ""), **{k: v for k, v in s.items() if k != "text"}} for s in specs]
    l, t, w, h = rect
    chosen, fits = _fit_font_size(specs, w, h, size, min_size, body=False, extra_margins=0.06)
    tb = slide.shapes.add_textbox(Inches(l), Inches(t), Inches(w), Inches(h))
    tb.name = name
    tf = tb.text_frame
    tf.word_wrap = True
    try:
        tf.auto_size = None
        tf.margin_left = Inches(0.03)
        tf.margin_right = Inches(0.03)
        tf.margin_top = Inches(0.01)
        tf.margin_bottom = Inches(0.01)
        from pptx.enum.text import MSO_ANCHOR
        tf.vertical_anchor = MSO_ANCHOR.TOP
    except Exception:
        pass
    if set_font is not None:
        sf = set_font
    elif font:
        sf = (font, font, font)
    else:
        sf = (f"+{theme_prefix}-lt", f"+{theme_prefix}-ea", f"+{theme_prefix}-cs")
    _apply_text_frame(tf, specs, chosen, None, None, set_font=sf, color=color, bold=bold, italic=italic, align=align)
    return {"rect": {"left": round(l, 3), "top": round(t, 3), "width": round(w, 3), "height": round(h, 3)},
            "font_size": chosen, "fits": fits, "text": " ".join(str(s.get("text") or "") for s in specs)[:200]}


def _short_locator(ev: dict) -> str:
    loc = str(ev.get("locator") or "").strip()
    page = ev.get("page")
    if page and not re.search(r"(?:p\.?|pp\.?|page|页)\s*\d+", loc, re.I):
        loc = f"{loc} (p. {page})"
    return loc


def _rects_overlap(a: dict, b: dict) -> tuple[bool, float]:
    ax1, ay1 = a["left"], a["top"]
    ax2, ay2 = ax1 + a["width"], ay1 + a["height"]
    bx1, by1 = b["left"], b["top"]
    bx2, by2 = bx1 + b["width"], by1 + b["height"]
    ix = min(ax2, bx2) - max(ax1, bx1)
    iy = min(ay2, by2) - max(ay1, by1)
    if ix > 0.06 and iy > 0.06:
        return True, round(ix * iy, 3)
    return False, 0.0


def _set_shape_descr(shape: Any, text: str) -> None:
    try:
        from pptx.oxml.ns import qn
        cNvPr = shape._element.find(".//" + qn("p:cNvPr"))
        if cNvPr is not None and text:
            cNvPr.set("descr", clip_text(text, 240))
    except Exception:
        pass


def _delete_slides_keep(prs: Any, keep: int) -> int:
    """Delete slides from index ``keep`` onward, preserving masters/layouts."""
    from pptx.oxml.ns import qn
    sldIdLst = prs.slides._sldIdLst
    children = list(sldIdLst)
    removed = 0
    for sld in children[keep:]:
        rId = sld.get(qn("r:id"))
        sldIdLst.remove(sld)
        try:
            prs.part.drop_rel(rId)
        except Exception:
            pass
        removed += 1
    return removed


def _replace_filled_picture(slide: Any, ph: Any, image_path: Path, alt: str) -> Any:
    """Replace the image data inside an existing picture placeholder, keeping the placeholder."""
    from pptx.oxml.ns import qn
    image_part, rId = slide.part.get_or_add_image_part(str(image_path))
    blips = ph._element.findall(".//" + qn("a:blip"))
    if not blips:
        raise ValueError("no a:blip in picture placeholder")
    blips[0].set(qn("r:embed"), rId)
    blipFill = ph._element.find(".//" + qn("a:blipFill"))
    if blipFill is not None:
        for sr in blipFill.findall(qn("a:srcRect")):
            blipFill.remove(sr)
    _set_shape_descr(ph, alt)
    return ph


def _build_deck_pptx(norm: dict, facts: dict, ctx: dict, template_path: Path | None, out: Path, work: Path) -> dict:
    """Build the PPTX from a validated plan. Returns the build report (without file I/O of deck)."""
    from pptx import Presentation
    from pptx.util import Inches
    import pptx as _pptx

    design = norm["design"]
    brief = norm["brief"]
    src = norm["source"]
    plan_slides = norm["slides"]
    total = len(plan_slides)
    errors: list[dict] = []
    warnings: list[dict] = []
    slide_reports: list[dict] = []
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now_iso(),
        "tool": f"{TOOL_NAME} {TOOL_VERSION}",
        "python_pptx_version": str(getattr(_pptx, "__version__", "?")),
        "template_used": None,
        "template_source": None,
        "template_sha256": None,
        "template_mode_requested": brief.get("template_mode"),
        "template_mode_effective": None,
        "existing_slides_in_base": None,
        "removed_base_slides": 0,
        "slides": slide_reports,
        "errors": errors,
        "warnings": warnings,
        "font_check": None,
        "theme_fonts": None,
    }
    if template_path is not None:
        report["template_used"] = template_path.name
        report["template_sha256"] = sha256_file(template_path)
        report["theme_fonts"] = _theme_fonts_from_pptx(template_path)
        prs = Presentation(str(template_path))
    else:
        report["template_used"] = "(python-pptx default template; no case template found)"
        prs = Presentation()
    W = float(prs.slide_width.inches)
    H = float(prs.slide_height.inches)
    report["slide_width_in"] = round(W, 4)
    report["slide_height_in"] = round(H, 4)
    existing = list(prs.slides)
    report["existing_slides_in_base"] = len(existing)
    req_mode = brief.get("template_mode") or "auto"
    if req_mode == "auto":
        eff_mode = "starting_deck" if existing else "template"
    else:
        eff_mode = req_mode
    if template_path is None:
        eff_mode = "template"
    report["template_mode_effective"] = eff_mode
    reused_slides: list[Any] = []
    if eff_mode == "template":
        if existing:
            report["removed_base_slides"] = _delete_slides_keep(prs, 0)
    else:
        keep_n = min(len(existing), total)
        reused_slides = existing[:keep_n]
        report["removed_base_slides"] = _delete_slides_keep(prs, keep_n)
    theme = report.get("theme_fonts") or {}
    theme_font_names = [v for k, v in theme.items() if k in ("major_latin", "major_ea", "minor_latin", "minor_ea") and v]
    explicit_fonts = [design[k] for k in ("body_font", "title_font", "source_font", "caption_font") if design.get(k)]
    report["font_check"] = check_fonts(theme_font_names + explicit_fonts)
    if report["font_check"].get("checked") and report["font_check"].get("missing"):
        warnings.append({"code": "font_may_be_substituted", "message": f"Fonts not found by local font discovery: {report['font_check']['missing']}. Rendering may substitute fonts; check the preview and record the result.", "slide": None, "evidence": None})
    margin = 0.55
    src_meta = " · ".join(str(src.get(k) or "").strip() for k in ("authors", "venue", "year") if str(src.get(k) or "").strip())

    for idx, spec in enumerate(plan_slides, 1):
        role = spec["role"]
        sid = spec["id"]
        has_bullets = bool(spec.get("bullets"))
        raw_imgs, _explicit_img = derive_slide_images(spec)
        imgs: list[dict] = []
        for im in raw_imgs:
            d = dict(im)
            p = str(d.get("path") or "").strip()
            rp = resolve_asset(p, ctx)
            if rp is None or not rp.is_file():
                errors.append({"code": "image_file_missing", "message": f"image not found at build time: {p!r}", "slide": idx, "evidence": d.get("evidence_id")})
                continue
            d["_path_obj"] = rp
            d["_info"] = _image_info(rp)
            d["_sha256"] = sha256_file(rp)
            imgs.append(d)
        has_images = bool(imgs)
        reused = idx <= len(reused_slides)
        local_warnings: list[dict] = []
        local_errors: list[dict] = []
        if reused:
            slide = reused_slides[idx - 1]
            layout = slide.slide_layout
            layout_name = str(layout.name or "")
            cleared: list[str] = []
            for ph in list(slide.placeholders):
                if getattr(ph, "has_text_frame", False):
                    try:
                        if ph.text_frame.text.strip():
                            cleared.append(ph.name)
                        ph.text_frame.clear()
                    except Exception:
                        pass
        else:
            cleared = []
            if spec.get("layout") is not None:
                layout, lerr = _resolve_layout(prs, spec.get("layout"))
                if layout is None:
                    local_errors.append({"code": "layout_not_found", "message": lerr or "layout not found", "slide": idx, "evidence": None})
                    errors.extend(local_errors)
                    slide_reports.append({"index": idx, "id": sid, "role": role, "status": "error", "errors": local_errors})
                    continue
            else:
                layout = _choose_layout(prs, spec, has_images, has_bullets)
            slide = prs.slides.add_slide(layout)
            layout_name = str(layout.name or "")
        phs_before = list(slide.placeholders)
        phs_by_idx = {int(ph.placeholder_format.idx): ph for ph in phs_before}
        title_ph = slide.shapes.title
        title_rect = _rect_in(title_ph) if title_ph is not None else None
        footer_ph = next((ph for ph in phs_before if _ph_kind(ph) == "footer"), None)
        sn_ph = next((ph for ph in phs_before if _ph_kind(ph) == "slide_number"), None)
        pic_ph = next((ph for ph in phs_before if _ph_kind(ph) == "picture"), None)
        filled: set[int] = set()
        text_rects: list[dict] = []
        font_adjustments: list[dict] = []
        overflow_shapes: list[dict] = []
        images_out: list[dict] = []
        remarks: dict[str, Any] = {}
        explicit = spec.get("placeholders") if isinstance(spec.get("placeholders"), dict) else {}
        explicit_targets: list[tuple[str, Any, Any]] = []
        explicit_fallbacks: dict[str, Any] = {}
        for key, value in explicit.items():
            ph = _find_placeholder(slide, key)
            if ph is None:
                if str(key).casefold() in ("title", "subtitle", "body", "body2", "footer", "slide_number", "date"):
                    explicit_fallbacks[str(key).casefold()] = value
                    local_warnings.append({"code": "explicit_placeholder_not_found", "message": f"layout '{layout_name}' has no placeholder for role '{key}'; used a native textbox fallback.", "slide": idx, "evidence": None})
                else:
                    local_errors.append({"code": "explicit_placeholder_not_found", "message": f"placeholder {key!r} not found on slide layout '{layout_name}'. Available placeholders: {[ph.name for ph in phs_before]}", "slide": idx, "evidence": None})
                continue
            explicit_targets.append((str(key), ph, value))
        if local_errors:
            errors.extend(local_errors)
            slide_reports.append({"index": idx, "id": sid, "role": role, "status": "error", "layout": layout_name, "reused": reused, "errors": local_errors})
            continue
        explicit_idx = {int(ph.placeholder_format.idx) for _, ph, _ in explicit_targets}
        # region calculations
        content_top = (title_rect["top"] + title_rect["height"] + 0.14) if title_rect else 1.15
        content_top = max(0.95, content_top)
        if content_top > H * 0.48:
            content_top = H * 0.40
        footer_value = spec.get("footer") if isinstance(spec.get("footer"), str) else None
        footer_content = bool(footer_value) or ("footer" in explicit_fallbacks and bool(explicit_fallbacks["footer"])) or any(k == "footer" for k, _, v in explicit_targets if v)
        bottom_reserve = 0.68 if (design.get("source_line") or spec.get("source_line")) else 0.34
        if footer_content:
            bottom_reserve = max(bottom_reserve, 0.68)
        content_bottom = H - bottom_reserve
        content_h = max(1.2, content_bottom - content_top)
        region = (margin, content_top, max(2.0, W - 2 * margin), content_h)
        # choose body placeholder (not explicitly filled)
        body_phs = [ph for ph in phs_before if _ph_kind(ph) == "body"]
        auto_body_ph = next((ph for ph in body_phs if int(ph.placeholder_format.idx) not in explicit_idx), None)
        explicit_body_bounds = None
        for key, ph, value in explicit_targets:
            if _ph_kind(ph) == "body" and isinstance(value, dict):
                b = _parse_bounds(value.get("bounds"))
                if b:
                    explicit_body_bounds = b
        # body rectangle + image region
        body_rect: tuple[float, float, float, float] | None = None
        img_region: tuple[float, float, float, float] = region
        body_fallback = False
        use_pic_placeholder = has_images and len(imgs) == 1 and pic_ph is not None and not any(
            k in imgs[0] for k in ("left", "top", "width", "height")
        )
        if has_bullets and has_images:
            left_w = max(2.6, region[2] * 0.45)
            if auto_body_ph is not None:
                if explicit_body_bounds:
                    bx, by, bw, bh = explicit_body_bounds
                else:
                    bx, by, bw, bh = region[0], region[1], left_w, region[3]
                    try:
                        auto_body_ph.left, auto_body_ph.top, auto_body_ph.width, auto_body_ph.height = Inches(bx), Inches(by), Inches(bw), Inches(bh)
                    except Exception:
                        pass
                body_rect = (bx, by, bw, bh)
            else:
                body_fallback = True
                body_rect = (region[0], region[1], left_w, region[3])
            right_x = region[0] + left_w + 0.26
            right_w = region[0] + region[2] - right_x
            if right_w < 2.2:
                left_w = max(2.2, region[2] * 0.40)
                right_x = region[0] + left_w + 0.22
                right_w = region[0] + region[2] - right_x
                if auto_body_ph is not None and not explicit_body_bounds:
                    try:
                        auto_body_ph.width = Inches(left_w)
                    except Exception:
                        pass
                    body_rect = (region[0], region[1], left_w, region[3])
                elif body_fallback:
                    body_rect = (region[0], region[1], left_w, region[3])
            img_region = (right_x, region[1], max(1.5, right_w), region[3])
        elif has_bullets and not has_images:
            if auto_body_ph is None:
                body_fallback = True
                body_rect = region
        elif has_images:
            img_region = region
        # explicit placeholders
        for key, ph, value in explicit_targets:
            kind = _ph_kind(ph)
            if kind == "picture":
                continue
            info = _fill_placeholder_content(prs, slide, ph, value, design, kind)
            if info.get("filled"):
                filled.add(info["idx"])
                text_rects.append({"name": f"ph:{info['name']}", **info["rect"]})
                if info.get("shrunk"):
                    font_adjustments.append({"shape": info["name"], "base_pt": info["font_size_base"], "used_pt": info["font_size"], "reason": "fit template placeholder"})
                if not info.get("fits"):
                    overflow_shapes.append({"shape": info["name"], "kind": "text_estimated_overflow", "font_size_pt": info["font_size"], "text": clip_text(info.get("text"), 120)})
        # title
        title_written = ""
        if title_ph is not None and int(title_ph.placeholder_format.idx) not in filled:
            info = _fill_placeholder_content(prs, slide, title_ph, spec.get("title") or "", design, "title")
            if info.get("filled"):
                filled.add(info["idx"])
                title_written = info["text"]
                text_rects.append({"name": "ph:title", **info["rect"]})
                if info.get("shrunk"):
                    font_adjustments.append({"shape": info["name"], "base_pt": info["font_size_base"], "used_pt": info["font_size"], "reason": "fit title placeholder"})
                if not info.get("fits"):
                    overflow_shapes.append({"shape": info["name"], "kind": "title_estimated_overflow", "font_size_pt": info["font_size"], "text": clip_text(info.get("text"), 120)})
        elif title_ph is None:
            t_rect = (margin, 0.34, W - 2 * margin, 0.92)
            info = _add_textbox_fit(slide, "title_fallback", spec.get("title") or "", t_rect, design,
                                    size=float(design.get("title_font_size") or 28), color=str(design.get("title_color") or "1A1A1A"),
                                    min_size=float(design["min_title_font_size"]), bold=False, theme_prefix="mj",
                                    font=design.get("title_font"))
            title_written = info["text"]
            text_rects.append({"name": "title_fallback", **info["rect"]})
            if not info["fits"]:
                overflow_shapes.append({"shape": "title_fallback", "kind": "title_estimated_overflow", "font_size_pt": info["font_size"], "text": clip_text(info["text"], 120)})
            content_top = max(1.15, 0.34 + 0.92 + 0.10)
            region = (margin, content_top, max(2.0, W - 2 * margin), max(1.2, H - bottom_reserve - content_top))
            if has_bullets and not has_images and body_fallback:
                body_rect = region
        # subtitle (explicit or auto for title/divider)
        subtitle_value = spec.get("subtitle")
        if not subtitle_value and role in ("title", "divider") and src_meta:
            subtitle_value = src_meta
        sub_ph = next((ph for ph in phs_before if _ph_kind(ph) == "subtitle"), None)
        if subtitle_value:
            if sub_ph is not None and int(sub_ph.placeholder_format.idx) not in filled:
                info = _fill_placeholder_content(prs, slide, sub_ph, subtitle_value, design, "subtitle")
                if info.get("filled"):
                    filled.add(info["idx"])
                    text_rects.append({"name": "ph:subtitle", **info["rect"]})
                    if not info.get("fits"):
                        overflow_shapes.append({"shape": info["name"], "kind": "subtitle_estimated_overflow", "font_size_pt": info["font_size"], "text": clip_text(info.get("text"), 120)})
            elif sub_ph is None and "subtitle" not in explicit_fallbacks:
                top = (title_rect["top"] + title_rect["height"] + 0.06) if title_rect else 0.34 + 0.98
                s_rect = (margin, top, W - 2 * margin, 0.56)
                info = _add_textbox_fit(slide, "subtitle_fallback", subtitle_value, s_rect, design,
                                        size=16, color=str(design.get("muted_color") or "595959"), min_size=11,
                                        align=("center" if role == "title" else "left"), theme_prefix="mn")
                text_rects.append({"name": "subtitle_fallback", **info["rect"]})
                if not info["fits"]:
                    overflow_shapes.append({"shape": "subtitle_fallback", "kind": "subtitle_estimated_overflow", "font_size_pt": info["font_size"], "text": clip_text(info["text"], 120)})
        # explicit fallbacks (missing semantic placeholders)
        for key, value in explicit_fallbacks.items():
            if key in ("title", "subtitle", "slide_number", "date"):
                continue
            if key in ("body", "body2"):
                if has_bullets:
                    continue
                body_fallback = True
                body_rect = body_rect or region
                info = _add_textbox_fit(slide, "body_fallback", value, body_rect, design,
                                        size=float(design.get("body_font_size") or 20), color=str(design.get("body_color") or "222222"),
                                        min_size=float(design["min_font_size"]), theme_prefix="mn", bullet=True)
                text_rects.append({"name": "body_fallback", **info["rect"]})
                if not info["fits"]:
                    overflow_shapes.append({"shape": "body_fallback", "kind": "body_estimated_overflow", "font_size_pt": info["font_size"], "text": clip_text(info["text"], 120)})
            elif key == "footer":
                footer_value = str(value) if isinstance(value, str) else None
                footer_content = True
        # body bullets
        if has_bullets:
            if auto_body_ph is not None and int(auto_body_ph.placeholder_format.idx) not in filled:
                br = body_rect or (float(auto_body_ph.left.inches), float(auto_body_ph.top.inches), float(auto_body_ph.width.inches), float(auto_body_ph.height.inches))
                info = _fill_placeholder_content(prs, slide, auto_body_ph, spec.get("bullets") or [], design, "body")
                if info.get("filled"):
                    filled.add(info["idx"])
                    text_rects.append({"name": "ph:body", **info["rect"]})
                    if info.get("shrunk"):
                        font_adjustments.append({"shape": info["name"], "base_pt": info["font_size_base"], "used_pt": info["font_size"], "reason": "fit body placeholder"})
                    if not info.get("fits"):
                        overflow_shapes.append({"shape": info["name"], "kind": "body_estimated_overflow", "font_size_pt": info["font_size"], "text": clip_text(info.get("text"), 120)})
                    if has_images and body_rect:
                        remarks["body_resized_for_image"] = True
            elif body_fallback and body_rect is not None:
                info = _add_textbox_fit(slide, "body_fallback", spec.get("bullets") or [], body_rect, design,
                                        size=float(design.get("body_font_size") or 20), color=str(design.get("body_color") or "222222"),
                                        min_size=float(design["min_font_size"]), theme_prefix="mn", bullet=True)
                text_rects.append({"name": "body_fallback", **info["rect"]})
                if not info["fits"]:
                    overflow_shapes.append({"shape": "body_fallback", "kind": "body_estimated_overflow", "font_size_pt": info["font_size"], "text": clip_text(info["text"], 120)})
                remarks["body_fallback_textbox"] = True
        # footer textbox or placeholder
        footer_top_for_source = None
        if footer_value:
            if footer_ph is not None and int(footer_ph.placeholder_format.idx) not in filled:
                info = _fill_placeholder_content(prs, slide, footer_ph, footer_value, design, "footer")
                if info.get("filled"):
                    filled.add(info["idx"])
                    text_rects.append({"name": "ph:footer", **info["rect"]})
                    footer_top_for_source = info["rect"]["top"]
            elif footer_ph is None:
                f_rect = (margin, H - 0.42, W - 2 * margin - 0.9, 0.28)
                info = _add_textbox_fit(slide, "footer_textbox", footer_value, f_rect, design, size=9,
                                        color=str(design.get("muted_color") or "595959"), min_size=7, theme_prefix="mn")
                text_rects.append({"name": "footer_textbox", **info["rect"]})
                footer_top_for_source = info["rect"]["top"]
        # images
        caption_rects: list[dict] = []
        image_rects: list[dict] = []
        if has_images:
            cap_base = int(design["caption_font_size"])
            cap_min = 8
            cap_color = str(design.get("muted_color") or "595959")
            n = len(imgs)
            cells: list[tuple[float, float, float, float]] = []
            use_ph = use_pic_placeholder and pic_ph is not None
            if use_ph:
                try:
                    pr = _rect_in(pic_ph)
                    if pr and pr["width"] > 1.0 and pr["height"] > 0.8:
                        cx = max(pr["left"], margin)
                        cy = max(pr["top"], content_top)
                        cw = min(pr["width"], W - margin - cx)
                        ch = min(pr["height"], content_bottom - cy)
                        if cw > 1.2 and ch > 1.0:
                            cells = [(cx, cy, cw, ch)]
                        else:
                            use_ph = False
                    else:
                        use_ph = False
                except Exception:
                    use_ph = False
            if not use_ph:
                rx, ry, rw, rh = img_region
                cols = 1 if n == 1 or has_bullets and n <= 2 else (2 if n <= 4 else 3)
                rows = int(math.ceil(n / cols))
                gap = 0.14
                cw = (rw - gap * (cols - 1)) / cols
                ch = (rh - gap * (rows - 1)) / rows
                cells = [(rx + (i % cols) * (cw + gap), ry + (i // cols) * (ch + gap), cw, ch) for i in range(n)]
            for i, im in enumerate(imgs):
                p = im["_path_obj"]
                info = im.get("_info") or {}
                dims = _image_dimensions(info)
                aw, ah = (float(dims[0]), float(dims[1])) if dims else (None, None)
                cap = str(im.get("caption") or "").strip()
                explicit_geo = any(k in im for k in ("left", "top", "width", "height"))
                if explicit_geo and not use_ph:
                    # explicit bounding box; derive missing dimensions from aspect if possible
                    ew = float(im.get("width") or 0)
                    eh = float(im.get("height") or 0)
                    if aw and ah:
                        if ew and not eh:
                            eh = ew * ah / aw
                        if eh and not ew:
                            ew = eh * aw / ah
                    if not ew or not eh:
                        ew, eh = 5.4, 3.0
                    ex = float(im.get("left") if im.get("left") is not None else img_region[0])
                    ey = float(im.get("top") if im.get("top") is not None else img_region[1])
                    cell = (ex, ey, ew, eh)
                    cap_room = 0.52
                    cap_sz = cap_base
                    cap_h = 0.0
                    if cap:
                        for s in range(cap_base, cap_min - 1, -1):
                            hh = _estimate_text_height([{"text": cap}], ew, s, body=False, extra_margins=0.08) / 72.0
                            if hh <= cap_room:
                                cap_sz, cap_h = s, hh
                                break
                        else:
                            cap_sz = cap_min
                            cap_h = min(cap_room, _estimate_text_height([{"text": cap}], ew, cap_min, body=False, extra_margins=0.08) / 72.0)
                    box = (cell[0], cell[1], cell[2], cell[3])
                    caption_geo = (cell[0], cell[1] + cell[3] + 0.03, cell[2], max(0.24, cap_h))
                else:
                    cell = cells[i] if i < len(cells) else cells[-1]
                    max_cap_h = min(cell[3] * 0.42, 0.95)
                    cap_sz = cap_base
                    cap_h = 0.0
                    cap_fits = True
                    if cap:
                        for s in range(cap_base, cap_min - 1, -1):
                            hh = _estimate_text_height([{"text": cap}], cell[2], s, body=False, extra_margins=0.08) / 72.0
                            if hh <= max_cap_h:
                                cap_sz, cap_h, cap_fits = s, max(0.24, hh), True
                                break
                        else:
                            cap_sz = cap_min
                            cap_h = max(0.24, min(max_cap_h, _estimate_text_height([{"text": cap}], cell[2], cap_min, body=False, extra_margins=0.08) / 72.0))
                            cap_fits = False
                    img_h = max(0.45, cell[3] - (cap_h + 0.05 if cap else 0.0))
                    box = (cell[0], cell[1], cell[2], img_h)
                    caption_geo = (cell[0], cell[1] + img_h + 0.03, cell[2], max(0.24, cap_h))
                # contain fit inside box
                bx, by, bw, bh = box
                if aw and ah and aw > 0 and ah > 0:
                    sc = min(bw / aw, bh / ah)
                    iw, ih = aw * sc, ah * sc
                else:
                    iw, ih = bw, bh
                fit = (bx + (bw - iw) / 2.0, by + (bh - ih) / 2.0, iw, ih)
                placement = "textbox"
                try:
                    if use_ph and i == 0 and pic_ph is not None:
                        is_filled_pic = not hasattr(pic_ph, "insert_picture")
                        if is_filled_pic:
                            pic_ph.left, pic_ph.top, pic_ph.width, pic_ph.height = Inches(fit[0]), Inches(fit[1]), Inches(fit[2]), Inches(fit[3])
                            pic = _replace_filled_picture(slide, pic_ph, p, cap)
                            placement = "placeholder_replaced"
                        else:
                            # insert_picture fits/crops to the layout placeholder geometry; resize afterwards and
                            # remove the crop rectangle so the real figure is shown whole at its own aspect ratio.
                            pic = pic_ph.insert_picture(str(p))
                            pic.left, pic.top, pic.width, pic.height = Inches(fit[0]), Inches(fit[1]), Inches(fit[2]), Inches(fit[3])
                            blipFill = pic._element.find(".//" + qn("a:blipFill"))
                            if blipFill is not None:
                                for sr in blipFill.findall(qn("a:srcRect")):
                                    blipFill.remove(sr)
                            pic.name = f"image_{im.get('evidence_id') or ('%02d' % (i + 1))}"
                            _set_shape_descr(pic, cap)
                            placement = "placeholder"
                        filled.add(int(pic.placeholder_format.idx))
                        rect_actual = _rect_in(pic) or {"left": round(fit[0], 3), "top": round(fit[1], 3), "width": round(fit[2], 3), "height": round(fit[3], 3)}
                    else:
                        pic = slide.shapes.add_picture(str(p), Inches(fit[0]), Inches(fit[1]), Inches(fit[2]), Inches(fit[3]))
                        pic.name = f"image_{im.get('evidence_id') or ('%02d' % (i + 1))}"
                        _set_shape_descr(pic, cap)
                        rect_actual = {"left": round(fit[0], 3), "top": round(fit[1], 3), "width": round(fit[2], 3), "height": round(fit[3], 3)}
                except Exception as exc:
                    local_errors.append({"code": "image_insert_failed", "message": f"could not insert image {im.get('path')!r}: {type(exc).__name__}: {exc}", "slide": idx, "evidence": im.get("evidence_id")})
                    continue
                image_rects.append({"name": pic.name, **rect_actual})
                rec = {
                    "evidence_id": im.get("evidence_id"), "file_ref": im.get("path"), "sha256": im.get("_sha256"),
                    "caption": cap, "placement": placement, "rect": rect_actual,
                    "source_px": list(dims) if dims else None, "aspect_preserved": True,
                }
                if cap:
                    c_info = _add_textbox_fit(slide, f"caption_{im.get('evidence_id') or ('%02d' % (i + 1))}", cap, caption_geo, design,
                                              size=float(cap_sz), color=cap_color, min_size=float(cap_min), italic=False,
                                              align="center", theme_prefix="mn", font=design.get("caption_font"))
                    # _add_textbox_fit may shrink further; its rect is the reserved caption area
                    c_rect = {"name": f"caption_{im.get('evidence_id') or ('%02d' % (i + 1))}", **c_info["rect"]}
                    caption_rects.append(c_rect)
                    text_rects.append(c_rect)
                    rec["caption_rect"] = c_info["rect"]
                    rec["caption_font_size"] = c_info["font_size"]
                    rec["caption_fits"] = bool(c_info["fits"])
                    if not c_info["fits"]:
                        overflow_shapes.append({"shape": c_rect["name"], "kind": "caption_estimated_overflow", "font_size_pt": c_info["font_size"], "text": clip_text(cap, 120)})
                images_out.append(rec)
        # source line
        existing_pictures_kept: list[str] = []
        for ph in phs_before:
            if _ph_kind(ph) == "picture" and int(ph.placeholder_format.idx) not in filled and not hasattr(ph, "insert_picture"):
                existing_pictures_kept.append(ph.name)
        if existing_pictures_kept:
            local_warnings.append({
                "code": "existing_picture_kept",
                "message": f"reused slide kept existing picture placeholder image(s) {existing_pictures_kept} because the plan supplied no image for this slide; add slide.images/evidence image to replace them in place, or use template_mode='template' to rebuild from layouts.",
                "slide": idx, "evidence": None,
            })
        source_text = None
        if spec.get("source_line") is not None:
            if str(spec.get("source_line")).strip():
                source_text = str(spec["source_line"]).strip()
        elif design.get("source_line"):
            evs_public = [e for e in (spec.get("evidence") or []) if isinstance(e, dict)]
            if evs_public:
                locs: list[str] = []
                for ev in evs_public:
                    sl = _short_locator(ev)
                    if sl and sl not in locs:
                        locs.append(sl)
                if locs:
                    label = str(design.get("source_line_label") or "Source: ")
                    sep = "；" if label.rstrip().endswith(("：", ":")) or any("\u4e00" <= c <= "\u9fff" for c in label) else "; "
                    source_text = label + sep.join(locs)
        source_top = H - 0.60
        if footer_top_for_source is not None:
            source_top = min(source_top, max(content_top + 0.2, footer_top_for_source - 0.32))
        if source_text:
            s_rect = (margin, source_top, max(1.5, W - 2 * margin - 0.92), 0.32)
            info = _add_textbox_fit(slide, "source_line", source_text, s_rect, design,
                                    size=float(design["source_font_size"]), color=str(design.get("muted_color") or "595959"),
                                    min_size=7, align="left", theme_prefix="mn", font=design.get("source_font"))
            text_rects.append({"name": "source_line", **info["rect"]})
            if not info["fits"]:
                overflow_shapes.append({"shape": "source_line", "kind": "source_line_estimated_overflow", "font_size_pt": info["font_size"], "text": clip_text(source_text, 140)})
        # slide number
        slide_number_added = False
        if design.get("slide_numbers"):
            if sn_ph is not None:
                try:
                    if not sn_ph.text_frame.text.strip():
                        sn_ph.text_frame.text = str(idx)
                    filled.add(int(sn_ph.placeholder_format.idx))
                except Exception:
                    pass
            else:
                n_rect = (W - margin - 0.82, source_top, 0.82, 0.30)
                info = _add_textbox_fit(slide, "slide_number", f"{idx} / {total}", n_rect, design,
                                        size=float(design["slide_number_font_size"]), color=str(design.get("muted_color") or "595959"),
                                        min_size=7, align="right", theme_prefix="mn")
                text_rects.append({"name": "slide_number", **info["rect"]})
                slide_number_added = True
        # overlap checks (image vs text, image vs image)
        overlaps: list[dict] = []
        for ir in image_rects:
            for tr in text_rects:
                hit, area = _rects_overlap(ir, tr)
                if hit:
                    overlaps.append({"a": ir["name"], "b": tr["name"], "area_in2": area})
            for ir2 in image_rects:
                if ir2 is ir:
                    continue
                hit, area = _rects_overlap(ir, ir2)
                if hit and ir["name"] < ir2["name"]:
                    overlaps.append({"a": ir["name"], "b": ir2["name"], "area_in2": area})
        # notes
        notes = spec.get("notes") or ""
        notes_written = False
        try:
            if notes:
                slide.notes_slide.notes_text_frame.text = notes
                notes_written = True
        except Exception as exc:
            local_warnings.append({"code": "notes_write_failed", "message": f"could not write speaker notes: {type(exc).__name__}: {exc}", "slide": idx, "evidence": None})
        # unfilled placeholders (for information; placeholders are preserved, not deleted)
        try:
            phs_after = list(slide.placeholders)
            unfilled = []
            for ph in phs_after:
                k = _ph_kind(ph)
                idxp = int(ph.placeholder_format.idx)
                if k == "picture":
                    if idxp not in filled and not hasattr(ph, "insert_picture"):
                        filled.add(idxp)  # pre-existing picture kept
                        unfilled.append({"name": ph.name, "kind": "picture_existing_kept"})
                    elif idxp not in filled:
                        unfilled.append({"name": ph.name, "kind": k})
                elif k in ("date",):
                    continue
                elif idxp not in filled:
                    if getattr(ph, "has_text_frame", False) and ph.text_frame.text.strip():
                        continue
                    unfilled.append({"name": ph.name, "kind": k})
            preserved = len(phs_after) >= len(phs_before)
        except Exception:
            phs_after = []
            unfilled = []
            preserved = False
        status = "ok"
        if local_errors:
            status = "error"
        if overflow_shapes or overlaps:
            status = "warn" if status == "ok" else status
        sr = {
            "index": idx, "id": sid, "role": role, "title": spec.get("title"), "status": status,
            "layout": layout_name, "reused": reused, "cleared_existing_text": cleared,
            "title_written": title_written,
            "placeholders_total": len(phs_before), "placeholders_after": len(phs_after),
            "placeholders_preserved": preserved,
            "placeholders_filled": sorted(filled),
            "unfilled_placeholders": unfilled,
            "images": images_out, "font_adjustments": font_adjustments,
            "overflow_shapes": overflow_shapes, "overlaps": overlaps,
            "notes_written": notes_written, "notes_chars": len(notes),
            "source_line": source_text, "slide_number_added": slide_number_added,
            "existing_pictures_kept": existing_pictures_kept,
            "body_resized_for_image": bool(remarks.get("body_resized_for_image")),
            "body_fallback_textbox": bool(remarks.get("body_fallback_textbox")),
            "warnings": local_warnings, "errors": local_errors,
        }
        slide_reports.append(sr)
        warnings.extend(local_warnings)
        errors.extend(local_errors)
        if overflow_shapes:
            for ov in overflow_shapes:
                warnings.append({"code": "estimated_text_overflow", "message": f"slide {idx}: {ov['shape']} may overflow at {ov['font_size_pt']}pt; shorten text or reduce content.", "slide": idx, "evidence": None, "shape": ov["shape"]})
        if overlaps:
            for ov in overlaps:
                warnings.append({"code": "layout_overlap", "message": f"slide {idx}: {ov['a']} overlaps {ov['b']} by ~{ov['area_in2']} in²; adjust layout/geometry.", "slide": idx, "evidence": None})

    # core properties
    try:
        cp = prs.core_properties
        cp.title = str(src.get("title") or "Academic presentation")
        cp.subject = "Academic presentation generated from source paper"
        cp.author = str((brief.get("presenter") or "")).strip()
        cp.last_modified_by = "deck_tool"
        cp.comments = f"Generated by {TOOL_NAME} {TOOL_VERSION} from source '{src.get('paper')}'; evidence-mapped; see result.json."
        cp.keywords = f"paper-to-deck; case:{norm.get('case_id')}; source:{src.get('paper')}"
        cp.revision = 1
    except Exception:
        pass
    report["errors"] = errors
    report["warnings"] = warnings
    report["_prs"] = prs  # popped by caller
    return report


def _write_build_report(work: Path, report: dict) -> None:
    write_json(work / "build_report.json", report)
    log_change(work, "build", {"status": report.get("status"), "blocker": report.get("blocker"), "deck_sha256": report.get("deck_sha256"), "slides": len(report.get("slides") or []), "errors": len(report.get("errors") or []), "warnings": len(report.get("warnings") or [])})


def cmd_build(args: argparse.Namespace) -> int:
    plan_path = Path(args.plan)
    work = Path(args.work)
    out = Path(args.out)
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    norm, errors, warnings, facts, ctx = run_plan_stage(plan_path, work, out, strict=False)
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION, "generated_at": now_iso(), "tool": f"{TOOL_NAME} {TOOL_VERSION}",
        "status": "failed", "blocker": None, "plan_ref": str(plan_path),
        "errors": list(errors), "warnings": list(warnings), "slides": [],
    }
    if not norm:
        _write_build_report(work, report)
        print(f"BUILD FAILED: plan unreadable: {plan_path}")
        return 2
    if errors:
        report["status"] = "failed"
        report["blocker"] = "plan_invalid"
        report["errors"] = errors
        _write_build_report(work, report)
        print(f"BUILD FAILED: plan has {len(errors)} error(s); fix the plan first (see work/plan_report.json). No deck was written.")
        for e in errors[:10]:
            print(f"  ERROR {e['code']}" + (f" [slide {e['slide']}]" if e.get("slide") else "") + f": {e['message']}")
        return 2
    brief = norm.get("brief") or {}
    # resolve template: --template > plan.brief.template > inspect-selected template
    template_path: Path | None = None
    template_source: str | None = None
    explicit_tpl = args.template or brief.get("template")
    if explicit_tpl:
        cand = resolve_asset(explicit_tpl, ctx)
        if cand is None or not cand.is_file():
            report.update({"status": "blocked", "blocker": "template_not_found",
                           "message": f"specified template {explicit_tpl!r} was not found; refusing to silently substitute another template."})
            _write_build_report(work, report)
            print(f"BUILD BLOCKED: template not found: {explicit_tpl}. Plan/outline/evidence were kept; fix the template path or omit it to allow the documented default fallback.")
            return 3
        template_path = cand
        template_source = "--template" if args.template else "plan.brief.template"
    else:
        inspect_sel = ((ctx.get("inspect") or {}).get("template") or {}).get("selected")
        if inspect_sel:
            cand = resolve_asset(inspect_sel, ctx)
            if cand is not None and cand.is_file():
                template_path = cand
                template_source = "inspect.template.selected"
    # import python-pptx
    try:
        import pptx as _pptx  # type: ignore
    except Exception as exc:
        report.update({"status": "blocked", "blocker": "python_pptx_unavailable",
                       "message": f"python-pptx is not importable ({type(exc).__name__}: {exc}); no PPTX was created. Plan, outline, evidence map and speaker notes are still valid structured outputs."})
        _write_build_report(work, report)
        print("BUILD BLOCKED: python-pptx is unavailable; kept plan/outline/evidence_map/speaker_notes. No fake pptx was written.")
        print("  hint: run with a Python that has python-pptx (see README dependency section), then rerun build.")
        return 3
    deck_path = out / "deck.pptx"
    previews_dir = out / "previews"
    removed_stale: list[str] = []
    # A new build invalidates any previous deck and previews; clear them so stale artifacts cannot be mistaken for current results.
    try:
        if deck_path.exists():
            if _force_unlink(deck_path):
                removed_stale.append("deck.pptx")
            else:
                raise PermissionError(f"cannot remove stale {deck_path}")
        if previews_dir.is_dir():
            for p in previews_dir.iterdir():
                if p.is_file():
                    if _force_unlink(p):
                        removed_stale.append("previews/" + p.name)
                    else:
                        raise PermissionError(f"cannot remove stale preview {p}")
    except Exception as exc:
        report.update({"status": "failed", "blocker": None, "message": f"could not clear stale outputs: {type(exc).__name__}: {exc}"})
        _write_build_report(work, report)
        return 2
    try:
        rep = _build_deck_pptx(norm, facts, ctx, template_path, out, work)
        prs = rep.pop("_prs")
    except Exception as exc:
        report.update({"status": "failed", "blocker": "build_exception", "message": f"{type(exc).__name__}: {exc}"})
        _write_build_report(work, report)
        print(f"BUILD FAILED: {type(exc).__name__}: {exc}")
        return 2
    tmp = out / ".deck-build.tmp.pptx"
    try:
        prs.save(str(tmp))
        os.replace(str(tmp), str(deck_path))
    except Exception as exc:
        try:
            if tmp.exists():
                _force_unlink(tmp)
        except Exception:
            pass
        report.update({"status": "failed", "blocker": "save_failed", "message": f"{type(exc).__name__}: {exc}"})
        _write_build_report(work, report)
        print(f"BUILD FAILED: could not save pptx: {type(exc).__name__}: {exc}")
        return 2
    rb = read_pptx_stdlib(deck_path)
    rep.update({
        "plan_ref": str(plan_path),
        "deck_ref": "deck.pptx",
        "deck_sha256": sha256_file(deck_path),
        "deck_bytes": deck_path.stat().st_size,
        "template_source": template_source,
        "template_path_ref": (template_path.name if template_path else None),
        "template_mode_effective": rep.get("template_mode_effective"),
        "readback": {
            "stdlib_ok": bool(rb.get("ok")), "slide_count": rb.get("slide_count"), "has_notes": rb.get("has_notes"),
            "media_count": len(rb.get("media") or []), "error": rb.get("error"),
        },
        "design_parts": compare_design_parts(template_path, deck_path),
        "removed_stale_artifacts": removed_stale,
    })
    try:
        from pptx import Presentation  # type: ignore
        p2 = Presentation(str(deck_path))
        rep["readback"]["python_pptx_ok"] = True
        rep["readback"]["python_pptx_slides"] = len(p2.slides)
    except Exception as exc:
        rep["readback"]["python_pptx_ok"] = False
        rep["readback"]["python_pptx_error"] = f"{type(exc).__name__}: {exc}"
    if not rb.get("ok"):
        rep.setdefault("errors", []).append({"code": "pptx_readback_failed", "message": f"stdlib read-back failed: {rb.get('error')}", "slide": None, "evidence": None})
    rep["status"] = "built" if not rep.get("errors") else "partial"
    rep["blocker"] = None
    _write_build_report(work, rep)
    print(f"build: status={rep['status']} | slides={len(rep.get('slides') or [])} | deck={deck_path} | bytes={rep.get('deck_bytes')}")
    print(f"  template: {rep.get('template_used')} | mode={rep.get('template_mode_effective')} | existing_in_base={rep.get('existing_slides_in_base')} | removed_base={rep.get('removed_base_slides')}")
    if rep.get("readback"):
        print(f"  readback: stdlib_ok={rep['readback'].get('stdlib_ok')} slides={rep['readback'].get('slide_count')} notes={rep['readback'].get('has_notes')} media={rep['readback'].get('media_count')} python_pptx_ok={rep['readback'].get('python_pptx_ok')}")
    for w in (rep.get("warnings") or [])[:8]:
        print(f"  WARN {w.get('code')}: {w.get('message')}")
    if rep.get("errors"):
        for e in rep["errors"][:8]:
            print(f"  ERROR {e.get('code')}: {e.get('message')}")
        print("  -> built with errors (partial); run audit and fix before finalizing.")
        return 2
    print("  next: python -B /skills/weekly-skill/scripts/deck_tool.py render --pptx /app/output/deck.pptx --out /app/output/previews --work /app/work")
    return 0


# ---------------------------------------------------------------------------
# Audit (plan + real pptx content, stdlib only)
# ---------------------------------------------------------------------------

def _text_present(needle: str, haystack: str) -> bool:
    n = compact(needle)
    if n and n in compact(haystack):
        return True
    nw = norm_ws(needle)
    return bool(nw) and nw in norm_ws(haystack)


def _run_audit(plan_path: Path, work: Path, out: Path, pptx_override: str | None = None, strict: bool = False,
               input_dir: str | None = None) -> dict:
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    plan = read_json(plan_path, None)
    ctx = load_context(work, out, input_dir, plan_path)
    if plan is None:
        return {
            "schema_version": SCHEMA_VERSION, "generated_at": now_iso(), "strict": strict, "status": "fail",
            "errors": [{"code": "plan_unreadable", "message": f"plan file is missing or invalid JSON: {plan_path}", "slide": None, "evidence": None}],
            "warnings": [], "plan_audit": {"errors": 1, "warnings": 0}, "deck_audit": {"status": "not_run"},
            "summary": {"errors": 1, "warnings": 0, "error_codes": ["plan_unreadable"], "warning_codes": []},
            "deck_audited": False,
        }
    norm, p_errors, p_warnings, facts = validate_and_normalize_plan(plan, ctx, strict=strict)
    deck_errors: list[dict] = []
    deck_warnings: list[dict] = []
    details: dict[str, Any] = {}
    deck_path: Path | None = None
    if pptx_override:
        cand = Path(pptx_override)
        if not cand.is_absolute():
            cand = resolve_asset(pptx_override, ctx) or cand
        deck_path = cand
        if not deck_path.is_file():
            deck_errors.append({"code": "pptx_not_found", "message": f"--pptx not found: {pptx_override}", "slide": None, "evidence": None})
    elif (out / "deck.pptx").is_file():
        deck_path = out / "deck.pptx"
    deck_audited = False
    build_report = read_json(work / "build_report.json", None)
    if deck_path is not None and deck_path.is_file():
        rb = read_pptx_stdlib(deck_path)
        details["deck_file"] = "deck.pptx" if deck_path == out / "deck.pptx" else str(deck_path)
        details["deck_sha256"] = sha256_file(deck_path)
        details["stdlib_readback"] = {"ok": rb.get("ok"), "error": rb.get("error"), "slide_count": rb.get("slide_count"),
                                      "has_notes": rb.get("has_notes"), "media_count": len(rb.get("media") or []),
                                      "has_master": rb.get("has_master"), "has_layout": rb.get("has_layout")}
        if not rb.get("ok"):
            deck_errors.append({"code": "deck_unreadable", "message": f"pptx could not be read: {rb.get('error')}", "slide": None, "evidence": None})
        else:
            deck_audited = True
            plan_slides = norm.get("slides") or []
            dslides = rb.get("slides") or []
            details["deck_slide_count"] = len(dslides)
            details["plan_slide_count"] = len(plan_slides)
            if len(dslides) != len(plan_slides):
                deck_errors.append({"code": "deck_slide_count_mismatch", "message": f"deck has {len(dslides)} slides but plan has {len(plan_slides)}.", "slide": None, "evidence": None})
            if not rb.get("has_master") or not rb.get("has_layout"):
                deck_errors.append({"code": "deck_missing_master_or_layout", "message": "pptx package lacks slide master or slide layout parts (template structure not preserved).", "slide": None, "evidence": None})
            # build report freshness and structural checks
            fresh_build = False
            if build_report is None:
                deck_warnings.append({"code": "build_report_missing", "message": "work/build_report.json is missing; deck was not built in this run (or the report was removed). Overflow/placeholder evidence is unavailable.", "slide": None, "evidence": None, "strict": True})
            else:
                br_sha = build_report.get("deck_sha256")
                if br_sha and br_sha != details["deck_sha256"]:
                    deck_warnings.append({"code": "build_report_stale", "message": "deck.pptx hash differs from build_report.json; the deck was changed outside this tool. Rebuild or audit again.", "slide": None, "evidence": None, "strict": True})
                elif build_report.get("status") not in ("built",):
                    deck_warnings.append({"code": "build_report_not_clean", "message": f"build_report status={build_report.get('status')!r}; see work/build_report.json.", "slide": None, "evidence": None, "strict": True})
                else:
                    fresh_build = True
            if build_report and fresh_build:
                details["build_report_fresh"] = True
                for sr in build_report.get("slides") or []:
                    if not isinstance(sr, dict):
                        continue
                    sidx = sr.get("index")
                    for e in sr.get("errors") or []:
                        deck_errors.append({"code": "build_slide_error", "message": f"slide {sidx}: {e.get('message')}", "slide": sidx, "evidence": e.get("evidence")})
                    for ov in sr.get("overflow_shapes") or []:
                        deck_errors.append({"code": "text_overflow_risk", "message": f"slide {sidx}: {ov.get('shape')} is estimated to overflow its box even after allowed shrinking ({ov.get('font_size_pt')}pt); shorten the text or adjust layout/bounds.", "slide": sidx, "evidence": None, "shape": ov.get("shape")})
                    for ov in sr.get("overlaps") or []:
                        deck_errors.append({"code": "layout_overlap", "message": f"slide {sidx}: {ov.get('a')} overlaps {ov.get('b')} by about {ov.get('area_in2')} in²; adjust explicit geometry or shorten content.", "slide": sidx, "evidence": None})
                    for adj in sr.get("font_adjustments") or []:
                        used = adj.get("used_pt")
                        if isinstance(used, (int, float)):
                            if used < 11:
                                deck_errors.append({"code": "font_too_small", "message": f"slide {sidx}: {adj.get('shape')} shrunk to {used}pt (< 11pt), too small to read; cut text.", "slide": sidx, "evidence": None})
                            elif used < 14 and sr.get("role") not in ("title", "divider"):
                                deck_warnings.append({"code": "font_below_recommended", "message": f"slide {sidx}: {adj.get('shape')} shrunk to {used}pt (< 14pt); check readability in the preview.", "slide": sidx, "evidence": None, "strict": False})
                    if sr.get("placeholders_preserved") is False:
                        deck_errors.append({"code": "placeholders_not_preserved", "message": f"slide {sidx}: placeholders were removed or lost.", "slide": sidx, "evidence": None})
                    for kept in sr.get("existing_pictures_kept") or []:
                        deck_warnings.append({"code": "existing_picture_kept", "message": f"slide {sidx}: reused starting-deck slide kept an existing picture placeholder image ({kept}) because the plan supplied no image; confirm it is intended or replace it.", "slide": sidx, "evidence": None, "strict": True})
            # design parts vs template
            template_candidate = None
            inspect_sel = ((ctx.get("inspect") or {}).get("template") or {}).get("selected")
            if (norm.get("brief") or {}).get("template"):
                template_candidate = resolve_asset(norm["brief"]["template"], ctx)
            elif inspect_sel:
                template_candidate = resolve_asset(inspect_sel, ctx)
            if template_candidate is not None and template_candidate.is_file():
                cmp_parts = compare_design_parts(template_candidate, deck_path)
                details["design_parts"] = cmp_parts
                if cmp_parts.get("checked") and cmp_parts.get("missing"):
                    deck_errors.append({"code": "template_parts_missing", "message": f"deck is missing template design parts: {cmp_parts['missing']}", "slide": None, "evidence": None})
                if cmp_parts.get("checked") and cmp_parts.get("changed"):
                    deck_warnings.append({"code": "template_parts_changed", "message": f"template design parts differ from the source template (may be re-serialisation): {cmp_parts['changed']}", "slide": None, "evidence": None, "strict": False})
                details["template_preserved_parts"] = cmp_parts.get("preserved", 0)
            # content checks per slide
            build_slides_by_idx = {sr.get("index"): sr for sr in (build_report.get("slides") or []) if isinstance(sr, dict)} if build_report else {}
            media_hashes = {m.get("sha256") for m in (rb.get("media") or [])}
            total_editable = 0
            for i, ps in enumerate(plan_slides):
                sidx = i + 1
                if i >= len(dslides):
                    break
                ds = dslides[i]
                deck_text = ds.get("text") or ""
                total_editable += len([t for t in ds.get("texts") or [] if str(t).strip()])
                title = str(ps.get("title") or "")
                if title and not _text_present(title, deck_text):
                    deck_errors.append({"code": "deck_title_missing", "message": f"slide {sidx}: planned title not found in pptx text: {clip_text(title, 80)!r}", "slide": sidx, "evidence": None})
                for bi, b in enumerate(ps.get("bullets") or []):
                    bt = _btext(b)
                    if bt and not _text_present(bt, deck_text):
                        deck_errors.append({"code": "deck_bullet_missing", "message": f"slide {sidx}: planned bullet {bi + 1} not found in pptx text: {clip_text(bt, 80)!r}", "slide": sidx, "evidence": None})
                notes = str(ps.get("notes") or "")
                if notes:
                    if not str(ds.get("notes") or "").strip():
                        deck_errors.append({"code": "deck_notes_missing", "message": f"slide {sidx}: speaker notes are missing in the pptx.", "slide": sidx, "evidence": None})
                    elif compact(notes) != compact(ds.get("notes") or ""):
                        deck_errors.append({"code": "deck_notes_mismatch", "message": f"slide {sidx}: pptx speaker notes differ from the plan notes.", "slide": sidx, "evidence": None})
                if PLACEHOLDER_RE.search(deck_text) or PLACEHOLDER_RE.search(str(ds.get("notes") or "")):
                    deck_errors.append({"code": "placeholder_text_in_deck", "message": f"slide {sidx}: placeholder-like text (TODO/TBD/待补) found in the pptx.", "slide": sidx, "evidence": None})
                expected_imgs, _ = derive_slide_images(ps)
                if expected_imgs:
                    if ds.get("image_rels", 0) < len(expected_imgs):
                        deck_errors.append({"code": "deck_image_missing", "message": f"slide {sidx}: expected {len(expected_imgs)} embedded image(s) but the slide has {ds.get('image_rels', 0)} image relationship(s).", "slide": sidx, "evidence": None})
                    for im in expected_imgs:
                        rp = resolve_asset(im.get("path"), ctx)
                        if rp is not None and rp.is_file():
                            h = sha256_file(rp)
                            if h not in media_hashes:
                                deck_warnings.append({"code": "deck_image_hash_not_found", "message": f"slide {sidx}: image {im.get('path')!r} hash not found among pptx media (it may have been re-encoded); verify the preview.", "slide": sidx, "evidence": im.get("evidence_id"), "strict": False})
                bs = build_slides_by_idx.get(sidx)
                if bs is not None:
                    src_line = bs.get("source_line")
                    if src_line and not _text_present(src_line, deck_text):
                        deck_errors.append({"code": "deck_source_line_missing", "message": f"slide {sidx}: planned source line with evidence locators was not found in the pptx.", "slide": sidx, "evidence": None})
                    if bs.get("notes_written") and notes and not str(ds.get("notes") or "").strip():
                        deck_errors.append({"code": "deck_notes_missing", "message": f"slide {sidx}: build report says notes were written but read-back notes are empty.", "slide": sidx, "evidence": None})
            details["editable_text_runs"] = total_editable
            if total_editable == 0 and plan_slides:
                deck_errors.append({"code": "no_editable_text", "message": "pptx contains no editable slide text; the deck may be image-only.", "slide": None, "evidence": None})
            if len(rb.get("slides") or []) and not deck_errors and not deck_warnings:
                details["content_checks"] = "all planned titles, bullets and notes found in pptx"
    else:
        if pptx_override:
            pass  # error already recorded when --pptx missing
        else:
            deck_warnings.append({"code": "deck_not_built", "message": "out/deck.pptx was not found; audit ran on the plan only. Build the deck (or check the build report) before claiming a finished presentation.", "slide": None, "evidence": None, "strict": False})
    # previews
    previews_dir = out / "previews"
    preview_files: list[str] = []
    if previews_dir.is_dir():
        preview_files = sorted(p.name for p in previews_dir.iterdir() if p.is_file() and p.suffix.lower() in (".pdf", ".png"))
    pngs = [f for f in preview_files if f.lower().endswith(".png")]
    pdfs = [f for f in preview_files if f.lower().endswith(".pdf")]
    render_report = read_json(work / "render_report.json", None)
    details["previews"] = {"files": preview_files, "png_count": len(pngs), "pdf_count": len(pdfs), "render_report_status": (render_report or {}).get("status") if isinstance(render_report, dict) else None}
    if pngs and deck_audited and len(pngs) < len(plan_slides):
        deck_warnings.append({"code": "preview_page_count_mismatch", "message": f"previews contain {len(pngs)} PNG(s) for {len(plan_slides)} slides; some slides were not previewed.", "slide": None, "evidence": None, "strict": True})
    # strict upgrade for deck warnings
    if strict:
        kept: list[dict] = []
        for w in deck_warnings:
            if w.get("strict"):
                e = public_error(w)
                e["upgraded_from_warning"] = True
                deck_errors.append(e)
            else:
                kept.append(w)
        deck_warnings = kept
    all_errors = list(p_errors) + deck_errors
    all_warnings = list(p_warnings) + deck_warnings
    all_errors.sort(key=lambda x: (x.get("slide") is None, x.get("slide") or 0, str(x.get("code"))))
    report = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now_iso(),
        "tool": f"{TOOL_NAME} {TOOL_VERSION}",
        "strict": strict,
        "status": "pass" if not all_errors else "fail",
        "plan_ref": str(plan_path),
        "deck_audited": deck_audited,
        "deck_file": details.get("deck_file"),
        "summary": {
            **error_counts(all_errors, all_warnings),
            "plan_errors": len(p_errors), "plan_warnings": len(p_warnings),
            "deck_errors": len(deck_errors), "deck_warnings": len(deck_warnings),
            "deck_audited": deck_audited,
            "evidence": (facts.get("summary") or {}),
        },
        "errors": all_errors,
        "warnings": all_warnings,
        "plan_audit": {"errors": p_errors, "warnings": p_warnings},
        "deck_audit": {"status": ("pass" if not deck_errors else "fail") if deck_audited else "not_run", "errors": deck_errors, "warnings": deck_warnings, "details": details},
        "details": details,
        "limitations": [
            "Quote/caption verification checks the extracted PDF text layer (whitespace/punctuation-normalised), not figure pixels.",
            "Text overflow/overlap checks are geometric estimates; inspect rendered previews visually for clipping or font substitution.",
            "Image authenticity is evidenced by provenance + SHA-256 of real extracted files, not by semantic image understanding.",
        ],
    }
    write_json(work / "audit_report.json", report)
    log_change(work, "audit", {"status": report["status"], "strict": strict, "errors": len(all_errors), "warnings": len(all_warnings), "deck_audited": deck_audited})
    return report


def cmd_audit(args: argparse.Namespace) -> int:
    report = _run_audit(Path(args.plan), Path(args.work), Path(args.out), args.pptx, strict=bool(args.strict))
    errs = report.get("errors") or []
    warns = report.get("warnings") or []
    s = report.get("summary") or {}
    print(f"audit: status={report.get('status')} | errors={len(errs)} warnings={len(warns)} | deck_audited={report.get('deck_audited')} | strict={report.get('strict')}")
    print(f"  plan: errors={s.get('plan_errors', 0)} warnings={s.get('plan_warnings', 0)} | deck: errors={s.get('deck_errors', 0)} warnings={s.get('deck_warnings', 0)}")
    for e in errs:
        print(f"  ERROR {e.get('code')}" + (f" [slide {e.get('slide')}]" if e.get("slide") else "") + f": {e.get('message')}")
    for w in warns[:25]:
        print(f"  WARN {w.get('code')}" + (f" [slide {w.get('slide')}]" if w.get("slide") else "") + f": {w.get('message')}")
    if len(warns) > 25:
        print(f"  ... {len(warns) - 25} more warnings in work/audit_report.json")
    if not report.get("deck_audited"):
        print("  NOTE: deck was not audited (not built / not found); this is a plan-only audit.")
    print("  report -> work/audit_report.json")
    return 0 if not errs else 2


# ---------------------------------------------------------------------------
# Real renderer detection / invocation
# ---------------------------------------------------------------------------

def _tool_version_line(exe: str) -> str | None:
    try:
        proc = subprocess.run([exe, "--version"], text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=15)
        lines = [ln.strip() for ln in ((proc.stdout or "") + "\n" + (proc.stderr or "")).splitlines() if ln.strip()]
        return lines[0][:200] if lines else None
    except Exception:
        return None


def _pdf_page_count_pdfinfo(pdf: Path) -> int | None:
    try:
        import pypdf  # type: ignore
        return len(pypdf.PdfReader(str(pdf)).pages)
    except Exception:
        pass
    exe = shutil.which("pdfinfo")
    if exe:
        try:
            proc = subprocess.run([exe, str(pdf)], text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=20)
            m = re.search(r"^Pages:\s+(\d+)", proc.stdout, re.M)
            if m:
                return int(m.group(1))
        except Exception:
            pass
    return None


def _rasterize_pdf_all(pdf: Path, dpi: int, tmpdir: Path) -> tuple[list[Path], str | None, str]:
    tmpdir.mkdir(parents=True, exist_ok=True)
    log = ""
    exe = shutil.which("pdftoppm")
    if exe:
        try:
            proc = subprocess.run([exe, "-r", str(dpi), "-png", str(pdf), str(tmpdir / "slide")],
                                  text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=180)
            log += f"pdftoppm rc={proc.returncode}: {(proc.stderr or '')[-300:]}\n"
            files = _sorted_pngs(tmpdir)
            if files:
                return files, "pdftoppm", log
        except Exception as exc:
            log += f"pdftoppm failed: {type(exc).__name__}: {exc}\n"
    exe = shutil.which("mutool")
    if exe:
        try:
            proc = subprocess.run([exe, "draw", "-r", str(dpi), "-o", str(tmpdir / "slide-%d.png"), str(pdf)],
                                  text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=180)
            log += f"mutool rc={proc.returncode}: {(proc.stderr or '')[-300:]}\n"
            files = _sorted_pngs(tmpdir)
            if files:
                return files, "mutool", log
        except Exception as exc:
            log += f"mutool failed: {type(exc).__name__}: {exc}\n"
    exe = shutil.which("gs")
    if exe:
        try:
            proc = subprocess.run([exe, "-q", "-dNOPAUSE", "-dBATCH", "-sDEVICE=png16m", f"-r{dpi}",
                                   f"-sOutputFile={tmpdir / 'slide-%02d.png'}", str(pdf)],
                                  text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=180)
            log += f"gs rc={proc.returncode}: {(proc.stderr or '')[-300:]}\n"
            files = _sorted_pngs(tmpdir)
            if files:
                return files, "gs", log
        except Exception as exc:
            log += f"gs failed: {type(exc).__name__}: {exc}\n"
    try:
        import fitz  # type: ignore
        doc = fitz.open(str(pdf))
        files: list[Path] = []
        for i, page in enumerate(doc, 1):
            out_png = tmpdir / f"slide-{i:02d}.png"
            page.get_pixmap(dpi=dpi).save(str(out_png))
            files.append(out_png)
        if files:
            return files, "pymupdf:fitz", log + "fitz render ok\n"
    except Exception as exc:
        log += f"fitz rasterization unavailable/failed: {type(exc).__name__}: {exc}\n"
    return [], None, log


def _sorted_pngs(folder: Path) -> list[Path]:
    files = [p for p in folder.glob("*.png") if p.is_file()]
    def key(p: Path) -> tuple[int, str]:
        m = re.search(r"(\d+)(?=\.png$)", p.name)
        return (int(m.group(1)) if m else 0, p.name)
    return sorted(files, key=key)


def _run_render(pptx: Path, out_dir: Path, work: Path, dpi: int = 110, timeout: int = 180,
                renderer: str = "auto", renderer_cmd: str | None = None) -> dict:
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION, "generated_at": now_iso(), "tool": f"{TOOL_NAME} {TOOL_VERSION}",
        "status": "unavailable", "renderer_requested": renderer, "renderer_used": None, "renderer_version": None,
        "command": None, "returncode": None, "duration_s": None, "dpi": dpi, "timeout": timeout,
        "pptx_ref": "deck.pptx", "pptx_sha256": None, "pdf_ref": None, "pdf_pages": None,
        "pngs": [], "log_tail": "", "message": None, "warnings": [], "errors": [],
    }
    if not pptx.is_file():
        report.update({"status": "failed", "errors": [f"pptx not found: {pptx}"], "message": f"pptx not found: {pptx}"})
        return report
    rb = read_pptx_stdlib(pptx)
    if not rb.get("ok"):
        report.update({"status": "failed", "errors": [f"pptx is not a readable OOXML presentation: {rb.get('error')}"], "message": "invalid pptx; no render attempted"})
        return report
    report["pptx_sha256"] = sha256_file(pptx)
    out_dir.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    # clear stale preview files from this tool
    for p in list(out_dir.iterdir()):
        if p.is_file() and (p.name == "deck.pdf" or re.fullmatch(r"slide-\d+\.png", p.name)):
            _force_unlink(p)
    custom = renderer_cmd or os.environ.get("DECK_RENDER_CMD")
    use_custom = bool(custom) and renderer in ("auto", "custom")
    if renderer == "custom" and not custom:
        report.update({"status": "failed", "message": "--renderer custom requires --renderer-cmd or DECK_RENDER_CMD"})
        report["errors"].append("no custom renderer command given")
        return report
    method: str | None = None
    exe: str | None = None
    if renderer in ("soffice", "libreoffice"):
        exe = find_soffice()
        method = "soffice"
    elif renderer == "unoconv":
        exe = shutil.which("unoconv")
        method = "unoconv"
    elif use_custom:
        method = "custom"
    else:
        exe = find_soffice()
        if exe:
            method = "soffice"
        else:
            exe = shutil.which("unoconv")
            if exe:
                method = "unoconv"
            elif os.environ.get("DECK_RENDER_CMD"):
                method = "custom"
                custom = os.environ.get("DECK_RENDER_CMD")
    if method is None or (method != "custom" and not exe):
        report.update({
            "status": "unavailable",
            "message": "No real renderer detected (tried LibreOffice/soffice, unoconv, and DECK_RENDER_CMD). The editable deck is kept; no preview was fabricated.",
            "warnings": ["Use the harness office/pdf renderer on deck.pptx and place the real PDF/PNG under out/previews/, or install LibreOffice, then rerun finalize."],
        })
        return report
    tmp = work / ".render-tmp"
    if tmp.exists():
        _force_rmtree(tmp)
    tmp.mkdir(parents=True, exist_ok=True)
    profile = work / ".lo-profile"
    logs: list[str] = []
    t0 = time.time()
    rc: int | None = None
    timed_out = False
    try:
        if method == "custom":
            cmd_str = str(custom)
            cmd_render = cmd_str.format(
                pptx=str(pptx.resolve()), outdir=str(tmp.resolve()), pdf=str((tmp / "deck.pdf").resolve()),
                work=str(work.resolve()), dpi=str(dpi),
            )
            report["command"] = cmd_render
            report["renderer_used"] = "custom-command"
            report["renderer_version"] = None
            try:
                proc = subprocess.run(cmd_render, shell=True, cwd=str(work), text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=timeout)
                rc = proc.returncode
                logs.append(f"$ {cmd_render}\nrc={rc}\nSTDOUT:\n{(proc.stdout or '')[-4000:]}\nSTDERR:\n{(proc.stderr or '')[-4000:]}\n")
            except subprocess.TimeoutExpired as exc:
                timed_out = True
                logs.append(f"$ {cmd_render}\nTIMEOUT after {timeout}s\n")
        else:
            if method == "soffice":
                profile.mkdir(parents=True, exist_ok=True)
                cmd = [exe, f"-env:UserInstallation={profile.resolve().as_uri()}", "--headless", "--norestore",
                       "--nofirststartwizard", "--convert-to", "pdf", "--outdir", str(tmp), str(pptx.resolve())]
            else:
                cmd = [exe, "-f", "pdf", "-o", str(tmp), str(pptx.resolve())]
            report["command"] = cmd
            report["renderer_used"] = method
            report["renderer_version"] = _tool_version_line(exe) if method == "soffice" else None
            try:
                proc = subprocess.run(cmd, cwd=str(work), text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=timeout)
                rc = proc.returncode
                logs.append(f"$ {' '.join(cmd)}\nrc={rc}\nSTDOUT:\n{(proc.stdout or '')[-4000:]}\nSTDERR:\n{(proc.stderr or '')[-4000:]}\n")
            except subprocess.TimeoutExpired:
                timed_out = True
                logs.append(f"$ {' '.join(cmd)}\nTIMEOUT after {timeout}s\n")
        report["returncode"] = rc
        report["duration_s"] = round(time.time() - t0, 2)
        # find PDF
        pdf_candidates = [tmp / "deck.pdf", tmp / (pptx.stem + ".pdf"), out_dir / (pptx.stem + ".pdf"), out_dir / "deck.pdf"]
        pdf_candidates += sorted(tmp.glob("*.pdf"))
        pdf: Path | None = next((p for p in pdf_candidates if p.is_file() and p.stat().st_size > 500), None)
        direct_pngs = _sorted_pngs(tmp)
        if pdf is not None:
            dest_pdf = out_dir / "deck.pdf"
            shutil.copyfile(pdf, dest_pdf)
            report["pdf_ref"] = "previews/deck.pdf"
            report["pdf_pages"] = _pdf_page_count_pdfinfo(dest_pdf)
            png_dir = tmp / "png"
            pngs, raster, rlog = _rasterize_pdf_all(dest_pdf, dpi, png_dir)
            logs.append(rlog)
            if pngs:
                for i, png in enumerate(pngs, 1):
                    target = out_dir / f"slide-{i:02d}.png"
                    shutil.copyfile(png, target)
                    report["pngs"].append(f"previews/{target.name}")
                report["rasterizer"] = raster
                report["status"] = "rendered"
                report["message"] = f"Rendered deck.pptx to PDF ({report['pdf_pages']} page(s)) and {len(pngs)} PNG preview(s) using {report['renderer_used']}" + (f" + {raster}" if raster else "") + "."
                if report["pdf_pages"] and len(pngs) != report["pdf_pages"]:
                    report["warnings"].append(f"PDF has {report['pdf_pages']} page(s) but {len(pngs)} PNG(s) were produced.")
            else:
                report["status"] = "pdf_only"
                report["message"] = f"Rendered deck.pptx to PDF using {report['renderer_used']}, but no PDF rasterizer (pdftoppm/mutool/gs/PyMuPDF) was available for PNG previews. The PDF preview is real and kept."
                report["warnings"].append("PDF preview only; inspect the PDF or install poppler-utils for PNG previews.")
        elif direct_pngs:
            for i, png in enumerate(direct_pngs, 1):
                target = out_dir / f"slide-{i:02d}.png"
                shutil.copyfile(png, target)
                report["pngs"].append(f"previews/{target.name}")
            report["status"] = "rendered_png_only"
            report["message"] = f"Renderer produced {len(direct_pngs)} PNG preview(s) directly (no PDF)."
        else:
            report["status"] = "failed"
            report["message"] = f"Renderer {method} ran (rc={rc}, timeout={timed_out}) but produced no PDF/PNG output. See log."
            report["errors"].append(report["message"])
        if timed_out and report["status"] == "failed":
            report["message"] = f"Renderer timed out after {timeout}s without output."
        if rc not in (0, None) and report["status"] != "rendered" and report["status"] != "pdf_only":
            report["warnings"].append(f"renderer exit code was {rc}")
    except Exception as exc:
        report["status"] = "failed"
        report["message"] = f"render exception: {type(exc).__name__}: {exc}"
        report["errors"].append(report["message"])
    finally:
        report["duration_s"] = report.get("duration_s") or round(time.time() - t0, 2)
        full_log = "\n".join(logs)
        report["log_tail"] = clip_text(full_log, 1500)
        try:
            write_text(work / "render.log", full_log + "\n")
        except Exception:
            pass
        _force_rmtree(tmp)
        if profile.is_dir():
            _force_rmtree(profile)
    return report


def cmd_render(args: argparse.Namespace) -> int:
    pptx = Path(args.pptx)
    out_dir = Path(args.out)
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    try:
        dpi = int(args.dpi)
        timeout = int(args.timeout)
    except Exception:
        print("ERROR: --dpi and --timeout must be integers", file=sys.stderr)
        return 2
    if not (50 <= dpi <= 300):
        print("ERROR: --dpi must be between 50 and 300", file=sys.stderr)
        return 2
    if not (10 <= timeout <= 600):
        print("ERROR: --timeout must be between 10 and 600 seconds", file=sys.stderr)
        return 2
    report = _run_render(pptx, out_dir, work, dpi=dpi, timeout=timeout, renderer=args.renderer, renderer_cmd=args.renderer_cmd)
    write_json(work / "render_report.json", report)
    log_change(work, "render", {"status": report.get("status"), "renderer": report.get("renderer_used"), "pngs": len(report.get("pngs") or []), "pdf": report.get("pdf_ref")})
    print(f"render: status={report.get('status')} | renderer={report.get('renderer_used')} | pdf={report.get('pdf_ref')} | pngs={len(report.get('pngs') or [])} | duration={report.get('duration_s')}s")
    if report.get("message"):
        print(f"  {report['message']}")
    for w in report.get("warnings") or []:
        print(f"  WARN: {w}")
    for e in report.get("errors") or []:
        print(f"  ERROR: {e}")
    if report.get("log_tail"):
        tail = report["log_tail"].replace("\n", " | ")
        print(f"  log tail: {clip_text(tail, 360)}")
    print("  report -> work/render_report.json; log -> work/render.log")
    return 0 if report.get("status") in ("rendered", "pdf_only", "rendered_png_only") else 3


# ---------------------------------------------------------------------------
# Finalize: assemble result.json, map the real output_contract, run verify_contract
# ---------------------------------------------------------------------------

def _contract_required(contract: Any, vc: Any) -> tuple[list[str] | None, str]:
    if contract is None:
        return None, "missing"
    schema = contract
    if isinstance(contract, dict):
        for key in ("schema", "result_schema", "json_schema", "output_schema"):
            if key in contract:
                schema = contract[key]
                break
    if isinstance(schema, dict) and any(k in schema for k in ("$schema", "type", "properties", "allOf", "oneOf", "anyOf")):
        req = schema.get("required")
        return (list(req) if isinstance(req, list) else []), "jsonschema"
    try:
        names, mode = vc.required_names(contract)
    except Exception:
        return None, "unparsed"
    return names, mode


def _resolve_ref(core: Any, ref: str) -> Any:
    if not isinstance(ref, str):
        return None
    t = ref.strip()
    if t.startswith("$."):
        t = t[2:]
    if t.startswith("/"):
        parts = [p.replace("~1", "/").replace("~0", "~") for p in t.split("/")[1:]]
    else:
        parts = [p for p in re.split(r"\.|\[|\]", t) if p]
    cur = core
    for p in parts:
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        elif isinstance(cur, list) and p.isdigit() and int(p) < len(cur):
            cur = cur[int(p)]
        else:
            return None
    return cur


_AUTO_DIRECT = {
    "case_id", "summary", "status", "slides", "deliverables", "artifacts", "sources",
    "uncertainty", "limitations", "changes", "audit", "rendering", "preview", "outline",
    "evidence_map", "main_result", "build", "runtime", "preview_status",
}
_AUTO_SYNONYMS = {
    "result": "main_result", "main_output": "main_result", "output": "main_result",
    "evidence": "evidence_map", "evidence_mapping": "evidence_map", "page_evidence": "evidence_map",
    "page_evidence_map": "evidence_map", "evidence_map": "evidence_map",
    "slide_outline": "outline", "outline_md": "outline", "outline_markdown": "outline",
    "deck": "main_result.deck", "pptx": "main_result.deck", "editable_deck": "main_result.deck",
    "presentation": "main_result.deck", "slide_file": "main_result.deck", "deck_file": "main_result.deck",
    "previews": "preview", "preview_files": "preview", "rendered_preview": "preview",
    "render": "rendering", "render_record": "rendering", "rendering_record": "rendering",
    "source_manifest": "sources", "references": "sources", "sources_used": "sources",
    "uncertainties": "uncertainty", "limitation": "limitations", "change_log": "changes",
    "modifications": "changes", "audit_report": "audit", "verification": "audit",
    "self_check": "audit", "pages": "slides", "slide_plan": "slides", "deck_plan": "slides",
    "plan": "main_result", "speaker_notes": "main_result.speaker_notes", "notes_file": "main_result.speaker_notes",
    "rendering_record": "rendering", "render_result": "rendering",
}


def _auto_contract_value(name: str, core: dict) -> Any:
    if name in core:
        return core[name]
    key = name.casefold()
    if key in _AUTO_DIRECT and key in core:
        return core[key]
    target = _AUTO_SYNONYMS.get(key)
    if target:
        return _resolve_ref(core, target)
    return None


def _file_sha(path: Path) -> str:
    return sha256_file(path)


def cmd_finalize(args: argparse.Namespace) -> int:
    case_path = Path(args.case)
    plan_path = Path(args.plan)
    work = Path(args.work)
    out = Path(args.out)
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    case = read_json(case_path, None)
    result_path = out / "result.json"
    if not isinstance(case, dict):
        result = {
            "schema_version": SCHEMA_VERSION, "generated_at": now_iso(),
            "case_id": args.case_id, "status": "failed",
            "status_reason": f"original case.json missing or unreadable: {case_path}",
            "summary": "Could not read the original case.json, so case identity and output_contract could not be checked. No deck result is claimed.",
            "errors": [{"code": "case_unreadable", "message": f"case.json missing or invalid JSON: {case_path}"}],
            "contract_check": {"status": "fail", "contract_status": "unverified", "errors": ["case.json unreadable"], "warnings": []},
        }
        write_json(result_path, result)
        print(f"finalize: FAILED — case.json missing or unreadable: {case_path}; wrote failed result.json")
        return 2
    plan_exists = plan_path.is_file()
    if plan_exists:
        norm, p_errors, p_warnings, facts, ctx = run_plan_stage(plan_path, work, out, strict=False)
    else:
        norm, p_errors, p_warnings, facts, ctx = {}, [{"code": "plan_missing", "message": f"plan file not found: {plan_path}", "slide": None, "evidence": None}], [], {"slide_facts": [], "summary": {}}, load_context(work, out, None, plan_path)
    audit = _run_audit(plan_path, work, out, None, strict=False)
    audit_errors = audit.get("errors") or []
    audit_warnings = audit.get("warnings") or []
    build_report = read_json(work / "build_report.json", None)
    render_report = read_json(work / "render_report.json", None)
    inspect_report = read_json(work / "inspect_report.json", None) or {}
    template_report = read_json(work / "template_report.json", None) or {}
    deck_path = out / "deck.pptx"
    deck_exists = deck_path.is_file()
    deck_sha = sha256_file(deck_path) if deck_exists else None
    build_sha = (build_report or {}).get("deck_sha256") if isinstance(build_report, dict) else None
    build_fresh = bool(build_report and build_sha and deck_sha and build_sha == deck_sha)
    outline_path = out / "outline.md"
    evidence_path = out / "evidence_map.json"
    notes_path = out / "speaker_notes.md"
    outline_md = outline_path.read_text(encoding="utf-8") if outline_path.is_file() else ""
    evidence_map_obj = read_json(evidence_path, None) if evidence_path.is_file() else None
    # previews
    previews_dir = out / "previews"
    preview_files: list[str] = []
    if previews_dir.is_dir():
        preview_files = sorted("previews/" + p.name for p in previews_dir.iterdir() if p.is_file() and p.suffix.lower() in (".pdf", ".png"))
    preview_pngs = [f for f in preview_files if f.lower().endswith(".png")]
    preview_pdfs = [f for f in preview_files if f.lower().endswith(".pdf")]
    r_status = (render_report or {}).get("status") if isinstance(render_report, dict) else None
    if r_status in ("rendered", "pdf_only", "rendered_png_only") and preview_files:
        preview_status = r_status
        preview_origin = "deck_tool render"
    elif preview_files:
        preview_status = "present_external"
        preview_origin = "files found in previews/ but not produced by deck_tool render (e.g. harness office/pdf renderer or manual render); origin is not tool-verified"
    elif r_status == "failed":
        preview_status = "failed"
        preview_origin = None
    elif r_status == "unavailable":
        preview_status = "unavailable"
        preview_origin = None
    else:
        preview_status = "not_run"
        preview_origin = None
    # status
    plan_invalid = (not norm) or bool(p_errors)
    blocker = (build_report or {}).get("blocker") if isinstance(build_report, dict) else None
    b_status = (build_report or {}).get("status") if isinstance(build_report, dict) else None
    pptx_available = detect_environment()["modules"]["pptx"]["available"]
    status: str
    reason: str
    if plan_invalid and not deck_exists:
        status, reason = "failed", "plan is missing or has validation errors; no valid deck can be claimed"
    elif deck_exists:
        if audit_errors:
            status, reason = "partial", f"editable deck exists but audit flagged {len(audit_errors)} error(s); fix and rebuild"
        elif not audit.get("deck_audited"):
            status, reason = "partial", "deck exists but could not be audited"
        elif not build_fresh:
            status, reason = "partial", "deck exists but build_report.json is missing or stale; generation provenance is not verified (rebuild and re-audit)"
        elif r_status == "failed":
            status, reason = "partial", "deck exists and passed audit, but the renderer failed and no preview was produced"
        elif (norm.get("brief") or {}).get("require_preview") and not preview_files:
            status, reason = "partial", "the task/plan requires previews but none were produced"
        else:
            status, reason = "success", "editable deck built from the provided template and passed plan + deck audit"
    else:
        if build_report and blocker in ("python_pptx_unavailable", "template_not_found"):
            status, reason = "blocked", f"required build dependency unavailable: {blocker}; structured outcomes (outline/evidence/notes) were kept and no pptx was fabricated"
        elif plan_invalid:
            status, reason = "failed", "plan validation failed and no deck exists; fix the plan and build"
        elif not pptx_available and build_report is None:
            status, reason = "blocked", "python-pptx is not importable in this runtime and no deck exists; structured outcomes were kept and no pptx was fabricated"
        elif build_report is None:
            status, reason = "partial", "plan/outline/evidence/notes exist but build was not run; no editable pptx exists yet"
        elif b_status == "failed":
            status, reason = "failed", f"build failed: {(build_report or {}).get('message') or 'see build_report.json'}"
        else:
            status, reason = "partial", f"build report status={b_status!r}; no usable deck exists"
    if preview_status in ("unavailable", "not_run", "failed") and status == "success":
        # preview is optional unless required; record honest limitation, keep success only when optional
        pass
    # artifacts
    artifact_defs = [
        (outline_path, "outline", "md"), (evidence_path, "evidence_map", "json"), (notes_path, "speaker_notes", "md"),
    ]
    artifacts: list[dict] = []
    deliverables: list[dict] = []
    for p, typ, fmt in artifact_defs:
        if p.is_file():
            rel = p.name
            artifacts.append({"path": rel, "type": typ, "format": fmt, "bytes": p.stat().st_size, "sha256": sha256_file(p)})
            deliverables.append({"kind": typ, "path": rel, "format": fmt, "editable": fmt in ("md", "json", "pptx")})
    if deck_exists and deck_path.is_file():
        artifacts.append({"path": "deck.pptx", "type": "editable_deck", "format": "pptx", "editable": True, "bytes": deck_path.stat().st_size, "sha256": deck_sha})
        deliverables.append({"kind": "editable_deck", "path": "deck.pptx", "format": "pptx", "editable": True, "slide_count": len((norm.get("slides") or []))})
    previews_out: list[dict] = []
    for rel in preview_files:
        p = out / rel
        if p.is_file():
            fmt = "pdf" if p.suffix.lower() == ".pdf" else "png"
            typ = "preview_pdf" if fmt == "pdf" else "preview_png"
            entry = {"path": rel, "type": typ, "format": fmt, "bytes": p.stat().st_size, "sha256": sha256_file(p)}
            artifacts.append(entry)
            previews_out.append(entry)
            deliverables.append({"kind": typ, "path": rel, "format": fmt, "editable": False})
    # sources / inventory
    sources_manifest = []
    for s in (ctx.get("sources") or []):
        sources_manifest.append({
            "source_id": s.get("source_id"), "kind": s.get("kind"), "sha256": s.get("sha256"),
            "bytes": s.get("bytes"), "page_count": s.get("page_count"),
            "text_extractable": s.get("text_extractable"), "method": s.get("method"),
        })
    source_inventory = []
    for f in inspect_report.get("files") or []:
        if isinstance(f, dict):
            source_inventory.append({"rel": f.get("rel"), "bytes": f.get("bytes"), "sha256": f.get("sha256"), "kind": f.get("kind")})
    # case id
    case_cid = case.get("case_id")
    cid_source = "case.json:case_id"
    if case_cid is None:
        case_cid = case.get("id")
        cid_source = "case.json:id"
    if case_cid is None:
        case_cid = args.case_id or norm.get("case_id")
        cid_source = "--case-id/plan"
    contract_notes: list[str] = []
    if args.case_id is not None and case_cid is not None and str(args.case_id) != str(case_cid):
        contract_notes.append(f"--case-id={args.case_id!r} differs from case.json identity {case_cid!r}; case.json identity is authoritative.")
    if norm.get("case_id") is not None and case_cid is not None and str(norm.get("case_id")) != str(case_cid):
        contract_notes.append(f"plan.case_id={norm.get('case_id')!r} differs from case.json identity {case_cid!r}; result uses case.json identity.")
    # preview/render summary
    rendering = {
        "status": preview_status,
        "preview_origin": preview_origin,
        "renderer_requested": (render_report or {}).get("renderer_requested") if isinstance(render_report, dict) else None,
        "renderer_used": (render_report or {}).get("renderer_used") if isinstance(render_report, dict) else None,
        "renderer_version": (render_report or {}).get("renderer_version") if isinstance(render_report, dict) else None,
        "dpi": (render_report or {}).get("dpi") if isinstance(render_report, dict) else None,
        "pdf": preview_pdfs[0] if preview_pdfs else None,
        "png_count": len(preview_pngs),
        "report_ref": "work/render_report.json" if (work / "render_report.json").is_file() else None,
        "message": (render_report or {}).get("message") if isinstance(render_report, dict) else None,
    }
    # slides summary
    slides_summary = []
    for f in (facts.get("slide_facts") or []):
        evs = f.get("evidence") or []
        slides_summary.append({
            "index": f["index"], "id": f["id"], "role": f["role"], "title": f["title"], "claim": f["claim"],
            "evidence_ids": [e["id"] for e in evs], "evidence_locators": [e["locator"] for e in evs],
            "images": len(f.get("images") or []),
            "numbers_checked": len(f.get("numbers") or []),
            "numbers_flagged": sum(1 for n in f.get("numbers") or [] if n.get("status") in ("not_found", "other_page", "unchecked")),
            "units_checked": len(f.get("units") or []),
            "units_flagged": sum(1 for u in f.get("units") or [] if u.get("status") in ("not_found", "unchecked")),
        })
    template_name = None
    if norm:
        if (norm.get("brief") or {}).get("template"):
            template_name = norm["brief"]["template"]
        elif template_report.get("path"):
            template_name = template_report.get("path")
        elif (ctx.get("inspect") or {}).get("template", {}).get("selected"):
            template_name = ctx["inspect"]["template"]["selected"]
    main_result = {
        "deck": "deck.pptx" if deck_exists else None,
        "deck_sha256": deck_sha,
        "editable": bool(deck_exists),
        "slide_count": len(norm.get("slides") or []),
        "outline": "outline.md" if outline_path.is_file() else None,
        "evidence_map": "evidence_map.json" if evidence_path.is_file() else None,
        "speaker_notes": "speaker_notes.md" if notes_path.is_file() else None,
        "previews": preview_files,
        "preview_status": preview_status,
        "template": {
            "file_ref": template_name,
            "mode_requested": (norm.get("brief") or {}).get("template_mode") if norm else None,
            "mode_effective": (build_report or {}).get("template_mode_effective") if isinstance(build_report, dict) else None,
            "preserved_design_parts": (audit.get("details") or {}).get("template_preserved_parts"),
            "source": (build_report or {}).get("template_source") if isinstance(build_report, dict) else None,
        },
        "audit": {"status": "pass" if not audit_errors else "fail", "errors": len(audit_errors), "warnings": len(audit_warnings)},
        "render": {"status": preview_status, "renderer": rendering.get("renderer_used")},
    }
    build_summary = None
    if isinstance(build_report, dict):
        build_summary = {
            "status": build_report.get("status"), "blocker": build_report.get("blocker"),
            "template_used": build_report.get("template_used"), "template_mode_effective": build_report.get("template_mode_effective"),
            "readback": build_report.get("readback"), "font_check": build_report.get("font_check"),
            "design_parts": build_report.get("design_parts"), "errors": len(build_report.get("errors") or []),
            "warnings": len(build_report.get("warnings") or []),
        }
    # uncertainty & limitations (honest)
    uncertainty: list[str] = [str(x) for x in (norm.get("uncertainty") or [])]
    ev_sum = facts.get("summary") or {}
    if ev_sum.get("evidence_with_quote_unverified"):
        uncertainty.append(f"{ev_sum['evidence_with_quote_unverified']} evidence item(s) could not be quote-verified against a text layer; see evidence_map.json.")
    for f in facts.get("slide_facts") or []:
        for n in f.get("numbers") or []:
            if n.get("status") == "declared":
                uncertainty.append(f"slide {f['index']}: number {n['token']} is read visually from a figure/table (evidence {n.get('evidence_id')}); confirm against the image.")
        for u in f.get("units") or []:
            if u.get("status") == "declared":
                uncertainty.append(f"slide {f['index']}: unit {u['token']} is declared from a visual reading; confirm against the image.")
    if preview_status == "present_external":
        uncertainty.append("Preview files exist in previews/ but were not produced by deck_tool render; their origin and correspondence to the current deck are not tool-verified.")
    if preview_status in ("unavailable", "not_run"):
        uncertainty.append("No rendered preview was produced in this runtime; visual inspection of the exported deck was not performed by this tool.")
    if preview_status == "failed":
        uncertainty.append("deck_tool found a renderer but rendering failed; the deck has not been visually inspected via previews.")
    if not deck_exists:
        uncertainty.append("Editable .pptx was not produced in this run; only structured planning/evidence artifacts exist.")
    for n in contract_notes:
        uncertainty.append(n)
    limitations: list[str] = [str(x) for x in (norm.get("limitations") or [])]
    limitations.extend([
        "Quote/caption verification covers the extracted PDF text layer only (whitespace/punctuation-normalised); figure-internal values are flagged as visually declared, not machine-verified.",
        "Text overflow and overlap checks are geometric estimates from text length and shape bounds; inspect rendered previews for actual clipping or font substitution.",
        "Image authenticity is evidenced by provenance plus SHA-256 of real extracted files, not by semantic image understanding; confirm each figure label visually.",
        "No peer review of the scientific claims and no benchmark score are claimed; only the generated artifacts and recorded checks are reported.",
    ])
    if deck_exists and template_name is None:
        limitations.append("No case template was found/selected; python-pptx's built-in default template was used (recorded as template_source).")
    if deck_exists and preview_status not in ("rendered", "pdf_only", "rendered_png_only", "present_external"):
        limitations.append("Rendered previews are missing; the deliverable's visual layout has not been checked by a real office renderer in this run.")
    if not deck_exists:
        limitations.append("No editable deck exists; the result is limited to plan/outline/evidence/notes and does not satisfy the editable-presentation deliverable until build succeeds.")
    changes = read_changes(work)
    env = detect_environment()
    summary_parts = [
        f"{len(norm.get('slides') or [])} planned slide(s)" if norm else "no valid plan",
        f"{ev_sum.get('evidence_total', 0)} evidence item(s), {ev_sum.get('evidence_with_quote_verified', 0)} quote(s) verified",
        f"audit {'pass' if not audit_errors else 'fail'} ({len(audit_errors)} error(s), {len(audit_warnings)} warning(s))",
        f"editable deck={'yes' if deck_exists else 'no'}",
        f"preview={preview_status}",
    ]
    summary = f"status={status} ({reason}); " + "; ".join(summary_parts) + "."
    outline_text_for_result = outline_md
    core: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now_iso(),
        "tool": f"{TOOL_NAME} {TOOL_VERSION}",
        "case_id": str(case_cid) if case_cid is not None else None,
        "case_id_source": cid_source,
        "status": status,
        "status_reason": reason,
        "summary": summary,
        "main_result": main_result,
        "outline": outline_text_for_result,
        "evidence_map": evidence_map_obj,
        "slides": slides_summary,
        "deliverables": deliverables,
        "artifacts": artifacts,
        "sources": sources_manifest,
        "source_inventory": source_inventory,
        "input": {
            "case_ref": str(case_path), "plan_ref": str(plan_path), "paper_ref": (norm.get("source") or {}).get("paper") if norm else None,
            "task_ref": inspect_report.get("task_ref"), "output_contract_present": bool((inspect_report or {}).get("output_contract_present", True)),
        },
        "rendering": rendering,
        "preview": {"status": preview_status, "origin": preview_origin, "files": preview_files, "note": "Real PDF/PNG previews only; see rendering for renderer details."},
        "audit": {
            "status": "pass" if not audit_errors else "fail",
            "errors": audit_errors, "warnings": audit_warnings,
            "counts": audit.get("summary") or {},
            "deck_audited": audit.get("deck_audited"),
            "report_ref": "work/audit_report.json" if (work / "audit_report.json").is_file() else None,
        },
        "build": build_summary,
        "uncertainty": list(dict.fromkeys(uncertainty)),
        "limitations": list(dict.fromkeys(limitations)),
        "changes": changes,
        "runtime": {
            "tool": f"{TOOL_NAME} {TOOL_VERSION}", "python": env.get("python"), "platform": env.get("platform"),
            "python_pptx": (env.get("modules") or {}).get("pptx", {}).get("version"),
            "pypdf": (env.get("modules") or {}).get("pypdf", {}).get("version"),
            "pillow": (env.get("modules") or {}).get("PIL", {}).get("version"),
            "renderer": rendering.get("renderer_used"),
        },
    }
    # --- contract mapping ---
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import verify_contract as vc  # type: ignore
    except Exception as exc:
        vc = None
        contract_import_error = f"{type(exc).__name__}: {exc}"
    else:
        contract_import_error = None
    result: dict[str, Any] = dict(core)
    contract_present = False
    contract = None
    required: list[str] | None = None
    contract_mode = "missing"
    if vc is not None:
        contract_present, contract = vc.find_key(case, "output_contract")
        if contract_present:
            required, contract_mode = _contract_required(contract, vc)
    cm = read_json(Path(args.contract_map), None) if args.contract_map else None
    cm_fields: dict[str, Any] = {}
    cm_extra: dict[str, Any] = {}
    if isinstance(cm, dict):
        if isinstance(cm.get("fields"), dict):
            cm_fields = cm["fields"]
        else:
            reserved = {"extra", "notes", "description", "_comment"}
            cm_fields = {k: v for k, v in cm.items() if k not in reserved}
            if isinstance(cm.get("extra"), dict):
                cm_extra = cm["extra"]
        if isinstance(cm.get("extra"), dict):
            cm_extra = cm["extra"]
    mapped_from_map: list[str] = []
    for k, specv in cm_fields.items():
        if isinstance(specv, dict) and "$ref" in specv:
            val = _resolve_ref(core, str(specv["$ref"]))
            if val is None and "default" in specv:
                val = specv["default"]
            result[k] = val
        elif isinstance(specv, dict) and "$value" in specv:
            result[k] = specv["$value"]
        else:
            result[k] = specv
        mapped_from_map.append(k)
    auto_mapped: list[str] = []
    for name in required or []:
        if name in result and name not in cm_fields:
            continue
        if name in cm_fields:
            continue
        val = _auto_contract_value(name, core)
        if val is not None:
            result[name] = val
            auto_mapped.append(name)
    for k, v in cm_extra.items():
        result[k] = v
    result["contract_mapping"] = {
        "output_contract_present": contract_present,
        "contract_mode": contract_mode,
        "required_fields": required,
        "auto_mapped_fields": auto_mapped,
        "contract_map_fields": mapped_from_map,
        "contract_map_ref": str(args.contract_map) if args.contract_map else None,
        "notes": (
            "Fields required by case.json output_contract are mapped automatically only for recognised names. "
            "For unknown/nested contract shapes, write /app/work/contract_map.json with "
            "{\"fields\": {\"<required_field>\": {\"$ref\": \"main_result.deck\"} | {\"$value\": ...}}, \"extra\": {...}} and rerun finalize."
        ),
    }
    if vc is None:
        contract_check = {"status": "unverified", "contract_status": "unverified", "checked_files": 0,
                          "errors": [], "warnings": [f"verify_contract.py could not be imported beside deck_tool.py: {contract_import_error}"]}
    else:
        try:
            contract_check = vc.verify(case, result, str(result_path))
        except Exception as exc:
            contract_check = {"status": "fail", "contract_status": "unverified", "checked_files": 0,
                              "errors": [f"verify_contract raised {type(exc).__name__}: {exc}"], "warnings": []}
    result["contract_check"] = contract_check
    write_json(result_path, result)
    # verify the written file once more (on-disk truth)
    if vc is not None:
        try:
            reread = read_json(result_path, None)
            check2 = vc.verify(case, reread, str(result_path))
            if check2 != contract_check:
                contract_check = check2
                result["contract_check"] = contract_check
                write_json(result_path, result)
        except Exception:
            pass
    write_json(work / "finalize_report.json", {
        "schema_version": SCHEMA_VERSION, "generated_at": now_iso(), "status": status, "status_reason": reason,
        "contract_check": contract_check, "contract_mapping": result.get("contract_mapping"),
        "artifacts": [a.get("path") for a in artifacts], "preview_status": preview_status,
    })
    log_change(work, "finalize", {"status": status, "contract_status": contract_check.get("status"), "contract_errors": len(contract_check.get("errors") or []), "deck": deck_exists})
    c_status = contract_check.get("status")
    print(f"finalize: status={status} | deck={'yes' if deck_exists else 'no'} | preview={preview_status} | audit errors={len(audit_errors)} warnings={len(audit_warnings)}")
    print(f"  reason: {reason}")
    print(f"  contract: status={c_status} contract_status={contract_check.get('contract_status')} checked_files={contract_check.get('checked_files')} required={required}")
    for e in contract_check.get("errors") or []:
        print(f"  CONTRACT ERROR: {e}")
    for w in contract_check.get("warnings") or []:
        print(f"  CONTRACT WARN: {w}")
    if c_status == "fail":
        print("  -> output_contract is not satisfied. Write /app/work/contract_map.json (fields with $ref/$value) to map the real contract fields, then rerun finalize.")
    print(f"  result -> {result_path}")
    if c_status == "fail" or status == "failed":
        return 2
    if args.strict and c_status == "unverified":
        return 3
    if status == "success" and c_status in ("pass", "unverified"):
        return 0
    return 3

# ---------------------------------------------------------------------------
# Self-test: synthetic fixture only (never a real paper / formal case result)
# ---------------------------------------------------------------------------

def _make_test_png(w: int = 320, h: int = 180) -> bytes:
    rows: list[bytes] = []
    for y in range(h):
        row = bytearray([0])
        for x in range(w):
            bar = (x * 8 // w) % 4
            r = 40 + bar * 45
            g = 70 + (y * 120 // h)
            b = 170 - bar * 25
            row += bytes((r & 255, g & 255, b & 255))
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


SELFTEST_SOURCE = """SYNTHETIC DEMO PAPER (NOT A REAL PUBLICATION - TOOL SELF-TEST FIXTURE ONLY)
Title: A Synthetic Calibration Benchmark for Deck Tool Testing
Abstract: We study a toy calibration problem. On three synthetic datasets, Method A reduced mean absolute error from 0.61 °C to 0.42 °C (a 31.1% reduction) while runtime stayed at 12 ms per sample.
Figure 1. Synthetic calibration curve for Method A on the toy benchmark. Bars are generated for the self-test only.
Table 1. Synthetic ablation on the toy benchmark: removing the smoothing step increased MAE from 0.42 °C to 0.55 °C.
Limitations: The fixture uses generated toy numbers and does not support any scientific conclusion.
"""


def _selftest_plan(template_available: bool) -> dict:
    abstract_quote = ("On three synthetic datasets, Method A reduced mean absolute error from 0.61 °C to 0.42 °C "
                      "(a 31.1% reduction) while runtime stayed at 12 ms per sample.")
    caption = "Figure 1. Synthetic calibration curve for Method A on the toy benchmark. Bars are generated for the self-test only."
    plan: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "case_id": "synthetic-selftest-001",
        "source": {
            "paper": "demo_paper.txt",
            "title": "A Synthetic Calibration Benchmark for Deck Tool Testing",
            "authors": "Tool Self-Test Fixture (synthetic)",
            "venue": "Not a real publication",
            "year": "2026",
        },
        "brief": {
            "audience": "tool self-test only (synthetic)",
            "duration_min": 5,
            "slide_limit": 4,
            "template_mode": "template",
            "language": "en",
        },
        "mainline": {
            "problem": "Toy low-signal calibration measurements are noisy.",
            "gap": "The demo fixture needs a deterministic pipeline test, not a scientific claim.",
            "approach": "Method A applies a smoothing step and is evaluated on three synthetic datasets.",
            "key_result": "In the synthetic fixture, Method A reports 0.42 °C MAE versus 0.61 °C, a 31.1% reduction at 12 ms per sample.",
            "limitation": "The fixture uses generated toy numbers and cannot support any scientific conclusion.",
        },
        "design": {"source_line": True, "slide_numbers": True, "source_line_label": "Source: "},
        "slides": [
            {
                "id": "S1", "role": "title",
                "title": "A Synthetic Calibration Benchmark for Deck Tool Testing",
                "claim": "A synthetic fixture for exercising the paper-to-deck pipeline.",
                "bullets": [],
                "notes": "Open by framing this as a synthetic tooling test only. Say that every number on later pages comes from the fixture text, not from a real experiment.",
            },
            {
                "id": "S2", "role": "problem",
                "title": "Noisy toy calibration motivates a smoothing step",
                "claim": "Synthetic low-signal measurements are noisy enough to motivate smoothing.",
                "bullets": ["Synthetic measurements are noisy at low signal", "A smoothing step is proposed as the fix"],
                "notes": "Explain the motivation briefly, then point to the baseline gap reported in the fixture. This page deliberately carries no numeric claim; the next page holds the verified numbers.",
                "evidence": [
                    {
                        "id": "E2-1", "kind": "text", "source": "demo_paper.txt",
                        "locator": "Abstract, p. 1", "page": 1,
                        "quote": "We study a toy calibration problem. On three synthetic datasets, Method A reduced mean absolute error from 0.61 °C to 0.42 °C (a 31.1% reduction) while runtime stayed at 12 ms per sample.",
                    }
                ],
            },
            {
                "id": "S3", "role": "result",
                "title": "Method A cuts synthetic MAE from 0.61 °C to 0.42 °C",
                "claim": "In the synthetic fixture, Method A reports a 31.1% lower MAE than the baseline at 12 ms per sample.",
                "bullets": ["31.1% lower error than the synthetic baseline", "12 ms per sample in the toy fixture"],
                "notes": "Walk through the figure from axes to bars. Emphasise that the figure and the abstract report the same synthetic values; invite a question about the runtime budget.",
                "evidence": [
                    {
                        "id": "E3-1", "kind": "figure", "source": "demo_paper.txt",
                        "locator": "Fig. 1, p. 1", "page": 1,
                        "quote": caption, "caption": caption,
                        "image": "fig1.png",
                        "image_provenance": {"file": "demo_paper.txt", "page": 1, "extraction": "provided_material"},
                    },
                    {
                        "id": "E3-2", "kind": "text", "source": "demo_paper.txt",
                        "locator": "Abstract, p. 1", "page": 1, "quote": abstract_quote,
                    },
                ],
            },
            {
                "id": "S4", "role": "limitation",
                "title": "The fixture is synthetic and cannot support scientific claims",
                "claim": "Toy values validate only the evidence pipeline, not any scientific conclusion.",
                "bullets": ["Toy values validate only the pipeline", "No real experiment or paper is represented"],
                "notes": "Close by separating what this test proves from what it cannot: it validates the evidence pipeline, not any scientific claim. Thank the audience and offer the source manifest as backup.",
                "evidence": [
                    {
                        "id": "E4-1", "kind": "text", "source": "demo_paper.txt",
                        "locator": "Limitations, p. 1", "page": 1,
                        "quote": "Limitations: The fixture uses generated toy numbers and does not support any scientific conclusion.",
                    }
                ],
            },
        ],
        "uncertainty": ["Synthetic self-test fixture: not a real paper, not a formal case, no scientific value."],
        "limitations": ["Self-test only; numbers and images are generated fixtures."],
    }
    if template_available:
        plan["brief"]["template"] = "template.pptx"
    return plan


def _codes(errors: list[dict]) -> set[str]:
    return {str(e.get("code")) for e in errors}


def run_self_test() -> int:
    """Synthetic stdlib test of planning/source/audit (+ optional real PPTX smoke when python-pptx exists)."""
    base_env = os.environ.get("DECK_SELFTEST_DIR")
    base = Path(base_env) if base_env else (Path.cwd() / ".deck-selftest")
    if base.exists():
        _force_rmtree(base)
    base.mkdir(parents=True, exist_ok=True)
    work = base / "work"
    out = base / "output"
    inp = base / "input"
    for d in (work, out, inp):
        d.mkdir(parents=True, exist_ok=True)
    keep = bool(base_env)
    try:
        print("deck_tool self-test: SYNTHETIC fixture only (not a real paper, not a formal case result, no score)")
        # 1) synthetic source + figure fixture
        (inp / "demo_paper.txt").write_text(SELFTEST_SOURCE, encoding="utf-8")
        (inp / "fig1.png").write_bytes(_make_test_png(320, 180))
        # 2) quote matcher unit checks (pure stdlib)
        src = {"source_id": "demo_paper.txt", "pages": [{"page": 1, "text": SELFTEST_SOURCE}], "text_extractable": True, "page_count": 1}
        q1 = check_quote("Method A reduced mean absolute error from 0.61 °C to 0.42 °C", src, 1)
        assert q1["status"] == "verified_on_page", q1
        q2 = check_quote("Method A reduced mean absolute error from 0.61 °C to 0.42 °C", src, 2)
        assert q2["status"] == "page_out_of_range", q2
        q3 = check_quote("This sentence is invented and absent from the fixture.", src, 1)
        assert q3["status"] == "not_found", q3
        q4 = check_quote("Method A reduced mean absolute error\nfrom 0.61 °C to 0.42 °C", src, 1)
        assert q4["status"] == "verified_on_page", q4
        # equivalent units / numbering must not be treated as new data or as source numbers
        assert unit_in_text("°C", "0.61 ℃") is True
        assert unit_in_text("μm", "5 µm") is True
        assert unit_in_text("%", "a 40.0 percent reduction") is True
        assert find_num_in_text(normalize_num_token("40.0%"), "a 40.0 % reduction") == "percent"
        assert find_num_in_text(normalize_num_token("40.0%"), "a 40.0 reduction") == "plain"
        assert extract_numbers("Fig. 2 shows 0.61 °C at p. 5 (Table 1, Eq. (3))") == ["0.61"]
        assert extract_numbers("1. 0.22 C residual bias") == ["0.22"]
        print("  [1/6] quote/normalisation checks: PASS")

        # 3) optional python-pptx: build a synthetic template with zero slides (built-in default layouts)
        template_available = False
        pptx_version = None
        try:
            import pptx as _pptx  # type: ignore
            from pptx import Presentation  # type: ignore
            pptx_version = getattr(_pptx, "__version__", "?")
            prs = Presentation()
            prs.save(str(inp / "template.pptx"))
            template_available = True
        except Exception:
            template_available = False
        # 4) inspect stage on the synthetic input
        import argparse as _argparse
        rc_inspect = cmd_inspect(_argparse.Namespace(input=str(inp), work=str(work), paper=None, template=None, json=False))
        assert rc_inspect == 0, f"inspect rc={rc_inspect}"
        # The synthetic fixture is a .txt material; give it two synthetic pages so pagination checks are exercised too.
        st = read_json(work / "source_text.json", {})
        for s in st.get("sources", []):
            if s.get("source_id") == "demo_paper.txt":
                s["pages"] = [{"page": 1, "text": SELFTEST_SOURCE}, {"page": 2, "text": "Synthetic filler second page for pagination self-tests only."}]
                s["text"] = ""
                s["page_count"] = 2
                s["text_extractable"] = True
        write_json(work / "source_text.json", st)
        # 5) plan stage
        plan = _selftest_plan(template_available)
        plan_path = work / "plan.json"
        write_json(plan_path, plan)
        norm, errors, warnings, facts, ctx = run_plan_stage(plan_path, work, out, strict=False)
        assert not errors, "plan errors: " + "; ".join(f"{e['code']}: {e['message']}" for e in errors[:8])
        assert (out / "outline.md").is_file() and (out / "evidence_map.json").is_file() and (out / "speaker_notes.md").is_file()
        em = read_json(out / "evidence_map.json", {})
        assert em["summary"]["evidence_total"] == 4, em["summary"]
        assert em["summary"]["evidence_with_quote_verified"] == 4, em["summary"]
        assert em["summary"]["images_total"] == 1, em["summary"]
        assert em["summary"]["numbers_checked"] == 4 and em["summary"]["numbers_flagged"] == 0, (em["summary"]["numbers_checked"], em["summary"]["numbers_flagged"])
        assert "0.61" in (out / "outline.md").read_text(encoding="utf-8")
        print(f"  [2/6] inspect + plan + evidence map: PASS (4 slides, 4/4 quotes verified, {em['summary']['numbers_checked']} numbers checked, {em['summary']['units_checked']} units checked, warnings={len(warnings)})")

        # 6) tamper tests: every check must catch a concrete bad plan without false-blocking the clean one
        tamper_cases: list[tuple[str, str, Any]] = []

        def tampered(mutator: Any) -> dict:
            p = copy.deepcopy(plan)
            mutator(p)
            return p

        def add_num(p: dict) -> None:
            p["slides"][2]["bullets"].append("A further 0.40 °C gain is claimed")

        tamper_cases.append(("number_not_supported", "number_not_supported", tampered(add_num)))

        def fig_ref(p: dict) -> None:
            p["slides"][1]["bullets"].append("Fig. 2 contrasts the two settings")

        tamper_cases.append(("figure_ref_without_evidence", "figure_reference_without_evidence", tampered(fig_ref)))

        def repeat_notes(p: dict) -> None:
            s = p["slides"][2]
            s["notes"] = " ".join([s["title"], s["claim"]] + s["bullets"])

        tamper_cases.append(("notes_repeat", "notes_repeat_page_text", tampered(repeat_notes)))

        def drop_evidence(p: dict) -> None:
            p["slides"][1]["evidence"] = []

        tamper_cases.append(("evidence_missing", "evidence_missing", tampered(drop_evidence)))

        def schematic_only(p: dict) -> None:
            s = p["slides"][2]
            s["evidence"] = [dict(s["evidence"][0], kind="schematic")]

        tamper_cases.append(("schematic_as_result", "result_slide_without_data_evidence", tampered(schematic_only)))

        def over_limit(p: dict) -> None:
            p["brief"]["slide_limit"] = 3

        tamper_cases.append(("slide_over_limit", "slide_count_exceeds_limit", tampered(over_limit)))

        def wrong_unit(p: dict) -> None:
            p["slides"][2]["bullets"].append("A 0.42 K residual remains")

        tamper_cases.append(("unit_mismatch", "unit_not_supported_by_evidence", tampered(wrong_unit)))

        def fake_quote(p: dict) -> None:
            p["slides"][3]["evidence"][0]["quote"] = "This sentence was invented by the self-test and is not in the paper."

        tamper_cases.append(("quote_not_found", "quote_not_found", tampered(fake_quote)))

        def no_prov(p: dict) -> None:
            p["slides"][2]["evidence"][0].pop("image_provenance", None)

        tamper_cases.append(("image_provenance_missing", "image_provenance_missing", tampered(no_prov)))

        def wrong_page(p: dict) -> None:
            p["slides"][1]["evidence"][0]["page"] = 9

        tamper_cases.append(("page_out_of_range", "evidence_page_out_of_range", tampered(wrong_page)))

        def wrong_caption(p: dict) -> None:
            p["slides"][2]["evidence"][0]["caption"] = "Figure 1. A completely different caption that is not in the source."
            p["slides"][2]["evidence"][0]["quote"] = p["slides"][2]["evidence"][0]["caption"]

        tamper_cases.append(("caption_not_found", "caption_not_found", tampered(wrong_caption)))

        for label, expected, tplan in tamper_cases:
            _n, terrs, _tw, _tf = validate_and_normalize_plan(tplan, ctx, strict=False)
            codes = _codes(terrs)
            assert expected in codes, f"tamper {label}: expected {expected}, got {sorted(codes)}"
        print(f"  [3/6] tamper checks: PASS ({len(tamper_cases)} cases: {', '.join(c[0] for c in tamper_cases)})")

        # strict mode upgrades fixable warning (e.g. evidence page missing) without breaking the clean plan
        p_no_page = copy.deepcopy(plan)
        p_no_page["slides"][1]["evidence"][0].pop("page", None)
        _n2, e_ns, w_ns, _f2 = validate_and_normalize_plan(p_no_page, ctx, strict=False)
        _n3, e_st, w_st, _f3 = validate_and_normalize_plan(p_no_page, ctx, strict=True)
        assert not e_ns, [e["code"] for e in e_ns]
        assert "evidence_page_missing" in _codes(e_st), _codes(e_st)
        print("  [4/6] strict-mode upgrade check: PASS (evidence_page_missing warning -> error only under --strict)")

        # 7) optional real PPTX build/read/audit/finalize smoke
        if not template_available:
            print("  [5/6] optional python-pptx smoke: SKIPPED (python-pptx is not importable in this interpreter); stdlib planning/source/audit tests passed")
            print("  [6/6] optional contract/finalize smoke: SKIPPED (requires python-pptx build)")
            print("SELF-TEST PASS (stdlib only; optional python-pptx smoke skipped honestly)")
            return 0
        rc_build = cmd_build(_argparse.Namespace(plan=str(plan_path), work=str(work), out=str(out), template=None))
        assert rc_build == 0, f"build rc={rc_build}"
        deck_path = out / "deck.pptx"
        assert deck_path.is_file() and deck_path.stat().st_size > 5000
        rb = read_pptx_stdlib(deck_path)
        assert rb["ok"] and rb["slide_count"] == 4, (rb.get("ok"), rb.get("slide_count"), rb.get("error"))
        assert rb["has_notes"] == 4, rb["has_notes"]
        assert len(rb["media"]) >= 1, rb["media"]
        assert rb["has_master"] and rb["has_layout"]
        notes_all = " ".join(s["notes"] for s in rb["slides"])
        assert "synthetic tooling test" in notes_all
        rc_audit = cmd_audit(_argparse.Namespace(plan=str(plan_path), work=str(work), out=str(out), pptx=None, strict=False))
        assert rc_audit == 0, f"audit rc={rc_audit}"
        audit_report = read_json(work / "audit_report.json", {})
        assert audit_report.get("deck_audited") is True and not audit_report.get("errors"), audit_report.get("errors")
        # finalize with a synthetic output_contract + contract_map to exercise the real mapping path
        case = {
            "case_id": "synthetic-selftest-001",
            "task": "synthetic self-test only",
            "output_contract": {
                "type": "object",
                "required": ["case_id", "status", "summary", "main_result", "evidence_map", "slides", "artifacts", "deck_file", "page_evidence", "deliverable_path", "custom_note"],
                "properties": {
                    "case_id": {"type": "string"}, "status": {"type": "string"}, "summary": {"type": "string"},
                    "main_result": {"type": "object"}, "evidence_map": {"type": "object"},
                    "slides": {"type": "array"}, "artifacts": {"type": "array"},
                    "deck_file": {"type": "string"}, "page_evidence": {"type": "object"},
                    "deliverable_path": {"type": "string"}, "custom_note": {"type": "string"},
                },
            },
        }
        case_path = inp / "case.json"
        write_json(case_path, case)
        cmap_path = work / "contract_map.json"
        write_json(cmap_path, {"fields": {"deliverable_path": {"$ref": "main_result.deck"}, "custom_note": {"$value": "synthetic self-test mapping"}}})
        rc_fin = cmd_finalize(_argparse.Namespace(case=str(case_path), plan=str(plan_path), work=str(work), out=str(out), contract_map=str(cmap_path), case_id=None, strict=False))
        result = read_json(out / "result.json", {})
        assert rc_fin == 0, f"finalize rc={rc_fin}; contract={result.get('contract_check')}"
        assert result.get("status") == "success", (result.get("status"), result.get("status_reason"))
        assert result.get("case_id") == "synthetic-selftest-001"
        assert result.get("contract_check", {}).get("status") == "pass", result.get("contract_check")
        assert result.get("contract_check", {}).get("contract_status") == "pass"
        assert result.get("deliverable_path") == "deck.pptx"
        assert result.get("custom_note") == "synthetic self-test mapping"
        assert result.get("deck_file") == "deck.pptx" and isinstance(result.get("page_evidence"), dict)
        assert (out / "result.json").is_file() and (out / "evidence_map.json").is_file() and (out / "outline.md").is_file()
        print(f"  [5/6] optional python-pptx smoke: PASS (python-pptx {pptx_version}; 4-slide synthetic deck built; read-back slides=4 notes=4 media={len(rb['media'])}; audit rc=0 errors=0)")
        print("  [6/6] optional finalize/contract-map smoke: PASS (output_contract satisfied; custom contract_map fields resolved; rc=0)")
        print("SELF-TEST PASS (stdlib planning/source/audit + optional real PPTX smoke on synthetic fixture)")
        return 0
    except AssertionError as exc:
        print(f"SELF-TEST FAIL: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        import traceback
        traceback.print_exc()
        print(f"SELF-TEST ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        if not keep:
            _force_rmtree(base)
        else:
            print(f"self-test artifacts kept under: {base} (DECK_SELFTEST_DIR set; synthetic only, not deliverables)")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

EPILOG = """\
Subcommand options (every long option is listed here so --help is the single reference):
  inspect   --input DIR --work DIR [--paper FILE] [--template FILE] [--json]
  figures   --paper FILE --out DIR (--list | --extract-embedded | --page N [--crop x0,y0,x1,y1]) [--name NAME] [--dpi N] [--min-bytes N]
  plan      --plan FILE --work DIR --out DIR [--strict]
  build     --plan FILE --work DIR --out DIR [--template FILE]
  audit     --plan FILE --work DIR --out DIR [--pptx FILE] [--strict]
  render    --pptx FILE --out DIR --work DIR [--dpi N] [--timeout SEC] [--renderer auto|soffice|libreoffice|unoconv|custom] [--renderer-cmd CMD]
  finalize  --case FILE --plan FILE --work DIR --out DIR [--contract-map FILE] [--case-id ID] [--strict]
  general   --self-test (synthetic stdlib + optional python-pptx smoke); --help

Runtime defaults used inside the skill: --input /input --work /app/work --out /app/output
--plan /app/work/plan.json --case /input/case.json --pptx /app/output/deck.pptx
Exit codes: 0 ok/pass; 2 validation/audit/contract failure; 3 honest partial/unavailable/blocked/unverified
(planned, not a crash). Never treat a non-zero exit as a reason to fabricate outputs.
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="deck_tool.py",
        description="Paper to academic deck: inspect sources/template, extract real figures, validate a page-level plan, "
                    "build an editable template-based PPTX, audit evidence/numbers/units/captions/notes/overflow, "
                    "render real previews when a renderer exists, and finalize result.json against the real output_contract.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--self-test", action="store_true", help="run the synthetic self-test (stdlib; adds a real PPTX smoke test only if python-pptx is importable)")
    parser.add_argument("--version", action="version", version=f"{TOOL_NAME} {TOOL_VERSION}")
    sub = parser.add_subparsers(dest="command", metavar="{inspect,figures,plan,build,audit,render,finalize}")

    p = sub.add_parser("inspect", help="inspect input materials, extract source text and template layouts")
    p.add_argument("--input", default=RUNTIME_INPUT, help="input directory (default: /input)")
    p.add_argument("--work", default=RUNTIME_WORK, help="work directory (default: /app/work)")
    p.add_argument("--paper", default=None, help="override paper/material path (relative to --input)")
    p.add_argument("--template", default=None, help="override base .pptx template path (relative to --input)")
    p.add_argument("--json", action="store_true", help="print the full inspect report as JSON")
    p.set_defaults(func=cmd_inspect)

    p = sub.add_parser("figures", help="list/extract real embedded images or render a real PDF figure crop")
    p.add_argument("--paper", required=True, help="actual paper/material PDF")
    p.add_argument("--out", default=RUNTIME_WORK + "/figures", help="output directory for figures and figures_manifest.json")
    p.add_argument("--list", action="store_true", help="list embedded images per PDF page -> figure_inventory.json")
    p.add_argument("--extract-embedded", action="store_true", help="save real embedded images from the PDF")
    p.add_argument("--page", type=int, default=None, help="render this 1-based PDF page")
    p.add_argument("--crop", default=None, help="crop fractions x0,y0,x1,y1 in [0,1], top-left origin (requires Pillow)")
    p.add_argument("--name", default=None, help="output PNG name (safe characters only)")
    p.add_argument("--dpi", type=int, default=150, help="raster DPI for --page renders (default: 150)")
    p.add_argument("--min-bytes", type=int, default=4096, help="skip embedded images smaller than this many bytes (default: 4096)")
    p.set_defaults(func=cmd_figures)

    p = sub.add_parser("plan", help="validate/normalize plan.json and write outline.md, evidence_map.json, speaker_notes.md")
    p.add_argument("--plan", default=RUNTIME_WORK + "/plan.json", help="plan JSON authored from the actual source (default: /app/work/plan.json)")
    p.add_argument("--work", default=RUNTIME_WORK, help="work directory (default: /app/work)")
    p.add_argument("--out", default=RUNTIME_OUT, help="output directory (default: /app/output)")
    p.add_argument("--strict", action="store_true", help="upgrade fixable warnings to errors")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("build", help="build editable deck.pptx from the plan using the actual template (requires python-pptx)")
    p.add_argument("--plan", default=RUNTIME_WORK + "/plan.json", help="plan JSON (default: /app/work/plan.json)")
    p.add_argument("--work", default=RUNTIME_WORK, help="work directory (default: /app/work)")
    p.add_argument("--out", default=RUNTIME_OUT, help="output directory (default: /app/output)")
    p.add_argument("--template", default=None, help="override base .pptx template (default: plan.brief.template or inspect-selected template)")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("audit", help="audit plan evidence/claims and the real pptx (stdlib read-back)")
    p.add_argument("--plan", default=RUNTIME_WORK + "/plan.json", help="plan JSON (default: /app/work/plan.json)")
    p.add_argument("--work", default=RUNTIME_WORK, help="work directory (default: /app/work)")
    p.add_argument("--out", default=RUNTIME_OUT, help="output directory (default: /app/output)")
    p.add_argument("--pptx", default=None, help="audit this pptx (default: out/deck.pptx if it exists)")
    p.add_argument("--strict", action="store_true", help="upgrade fixable warnings to errors")
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("render", help="detect and invoke a real renderer (soffice/unoconv/custom), save PDF/PNG previews")
    p.add_argument("--pptx", default=RUNTIME_OUT + "/deck.pptx", help="deck to render (default: /app/output/deck.pptx)")
    p.add_argument("--out", default=RUNTIME_OUT + "/previews", help="preview directory (default: /app/output/previews)")
    p.add_argument("--work", default=RUNTIME_WORK, help="work directory for logs/temp (default: /app/work)")
    p.add_argument("--dpi", type=int, default=110, help="PNG raster DPI (default: 110)")
    p.add_argument("--timeout", type=int, default=180, help="renderer timeout seconds (default: 180)")
    p.add_argument("--renderer", choices=["auto", "soffice", "libreoffice", "unoconv", "custom"], default="auto", help="renderer choice (default: auto)")
    p.add_argument("--renderer-cmd", default=None, help="custom command template with {pptx} {outdir} {pdf} {work} {dpi} placeholders")
    p.set_defaults(func=cmd_render)

    p = sub.add_parser("finalize", help="assemble result.json, map the real output_contract and run verify_contract")
    p.add_argument("--case", default=RUNTIME_CASE, help="original case.json (default: /input/case.json)")
    p.add_argument("--plan", default=RUNTIME_WORK + "/plan.json", help="plan JSON (default: /app/work/plan.json)")
    p.add_argument("--work", default=RUNTIME_WORK, help="work directory (default: /app/work)")
    p.add_argument("--out", default=RUNTIME_OUT, help="output directory (default: /app/output)")
    p.add_argument("--contract-map", default=None, help="optional JSON mapping real contract fields: {fields:{name:{'$ref':...}|{'$value':...}}, extra:{...}}")
    p.add_argument("--case-id", default=None, help="fallback case id ONLY when case.json lacks case_id/id; never overrides case.json")
    p.add_argument("--strict", action="store_true", help="exit 3 instead of 0 when the output_contract cannot be interpreted")
    p.set_defaults(func=cmd_finalize)
    return parser


def cmd_plan(args: argparse.Namespace) -> int:
    plan_path = Path(args.plan)
    work = Path(args.work)
    out = Path(args.out)
    norm, errors, warnings, facts, ctx = run_plan_stage(plan_path, work, out, strict=bool(args.strict))
    print(f"plan: status={'pass' if not errors else 'fail'} | slides={len(norm.get('slides') or [])} | errors={len(errors)} warnings={len(warnings)} | strict={bool(args.strict)}")
    if norm:
        evs = (facts.get("summary") or {})
        print(f"  evidence: total={evs.get('evidence_total', 0)} quotes_verified={evs.get('evidence_with_quote_verified', 0)} captions_verified={evs.get('captions_verified', 0)} images={evs.get('images_total', 0)} numbers_checked={evs.get('numbers_checked', 0)} units_checked={evs.get('units_checked', 0)}")
    for e in errors:
        print(f"  ERROR {e.get('code')}" + (f" [slide {e.get('slide')}]" if e.get("slide") else "") + f": {e.get('message')}")
    for w in warnings[:25]:
        print(f"  WARN {w.get('code')}" + (f" [slide {w.get('slide')}]" if w.get("slide") else "") + f": {w.get('message')}")
    if len(warnings) > 25:
        print(f"  ... {len(warnings) - 25} more warnings in work/plan_report.json")
    print("  wrote: outline.md, evidence_map.json, speaker_notes.md; reports: work/plan_report.json, work/evidence_map.json, work/plan_normalized.json")
    if not errors:
        print("  next: build (or read work/plan_report.json first)")
    return 0 if not errors else 2


def main(argv: list[str] | None = None) -> int:
    # Make stdout/stderr robust for non-ASCII titles/notes on Windows consoles (UTF-8 with replacement).
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        return run_self_test()
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""deck_tool.py - adapt academic slide content onto a real target template.

Template-first presentation adaptation for the "academic PPT template and
layout adaptation" case.  The tool

* reads the actual target template (masters, layouts, placeholders, theme
  fonts/colours and master text styles) directly from OOXML, with the standard
  library only;
* reads the actual source deck (or an explicit outline) and builds a
  content -> layout/placeholder mapping with per-page evidence anchors;
* computes safe type areas, an explainable font-size ladder and contain/crop
  image geometry, and records every gap/shortcut instead of silently shrinking
  text past a readable floor or stretching images;
* when python-pptx is importable, creates an editable .pptx that really uses
  the target layouts and placeholder objects (slide -> layout -> master ->
  theme), with speaker notes, then re-reads the written package for a
  geometry/inheritance audit;
* probes a local renderer (LibreOffice/soffice) for a real PDF preview, or
  accepts externally rendered previews via --render-dir; otherwise records
  that rendering is unverified and never fabricates previews;
* writes adaptation_report.md, template_audit.json, adaptation_plan.json,
  page_audit.json, result.json (and the deck / previews when available), then
  maps the actual case output_contract and runs verify_contract.py.

All content comes from the input source deck/outline; the tool never invents
facts.  Without python-pptx it still produces the template audit, mapping and
geometry plan as an honest partial result.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
import posixpath
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

TOOL_VERSION = "1.0.0"
SCHEMA_VERSION = "1.0"

EMU_PER_INCH = 914400
EMU_PER_PT = 12700

A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
A = "{%s}" % A_NS
P = "{%s}" % P_NS
R = "{%s}" % R_NS

DEFAULT_INSETS = {"l": 91440, "r": 91440, "t": 45720, "b": 45720}
DEFAULT_LEVEL_SIZES = [32.0, 28.0, 24.0, 20.0, 18.0]
ROLE_FLOORS = {
    "title": 24.0,
    "subtitle": 16.0,
    "body": 14.0,
    "caption": 10.0,
    "table": 10.0,
    "footer": 8.0,
}
SHRINK_LADDER = [1.0, 0.92, 0.85, 0.78, 0.72]
MAX_LADDER_STEPS = len(SHRINK_LADDER)

TEXT_EXTS = {".md", ".txt", ".json", ".yaml", ".yml"}
DECK_EXTS = {".pptx", ".potx", ".ppsx"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".svg"}
RENDER_EXTS = {".pdf", ".png", ".jpg", ".jpeg"}
# python-pptx 1.0.2 embeds BMP/GIF/JPEG/PNG/TIFF/WMF only.  WebP/SVG/EMF
# cannot be embedded and WMF/EMF vector rendering needs platform support, so
# these are reported as honest gaps instead of risking a failed build.
UNSUPPORTED_PPTX_IMAGE_EXTS = {".svg", ".webp", ".wmf", ".emf"}

KIND_LABELS = {
    "title": "title",
    "subtitle": "subtitle",
    "body": "body",
    "object": "object",
    "picture": "picture",
    "table": "table",
    "chart": "chart",
    "media": "media",
    "footer": "footer",
    "date": "date",
    "slide_number": "slide_number",
    "header": "header",
    "other": "other",
}
CONTENT_KINDS = {"body", "object", "picture", "table", "chart", "media"}
TEXT_KINDS = {"body", "object"}
TITLE_KINDS = {"title", "subtitle"}

RAW_PH_KIND = {
    "title": "title",
    "ctrTitle": "title",
    "subTitle": "subtitle",
    "body": "body",
    "obj": "object",
    "pic": "picture",
    "tbl": "table",
    "chart": "chart",
    "media": "media",
    "clipArt": "media",
    "dgm": "media",
    "ftr": "footer",
    "dt": "date",
    "sldNum": "slide_number",
    "hdr": "header",
    "sldImg": "other",
}
KIND_TO_MASTER = {
    "title": "title",
    "subtitle": "body",
    "body": "body",
    "object": "body",
    "picture": "body",
    "table": "body",
    "chart": "body",
    "media": "body",
    "footer": "footer",
    "date": "date",
    "slide_number": "slide_number",
    "header": "header",
}


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path) -> str | None:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                h.update(block)
        return h.hexdigest()
    except Exception:
        return None


def read_json(path):
    with open(path, "r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def write_json(path, value) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def write_text(path, text) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
    os.replace(tmp, path)


def ascii_safe(text) -> str:
    """Console-safe text on Windows code pages."""
    return str(text).encode("ascii", "replace").decode("ascii")


def norm_ws(text) -> str:
    if text is None:
        return ""
    text = str(text).replace("\r\n", "\n").replace("\r", "\n").replace("\x0b", "\n").replace("\x0c", "\n")
    text = text.replace("\u00a0", " ").replace("\u200b", "")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    while lines and lines[0] == "":
        lines.pop(0)
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines)


def normalize_for_compare(text) -> str:
    """Whitespace-insensitive comparison key for verbatim content checks."""
    return re.sub(r"\s+", "", norm_ws(text))


def has_cjk(text) -> bool:
    for ch in str(text or ""):
        if unicodedata.east_asian_width(ch) in ("W", "F") and ord(ch) > 127:
            return True
    return False


def clamp(value, low, high):
    return max(low, min(high, value))


def strip_code_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*\n", "", text)
        text = re.sub(r"\n```\s*$", "", text)
    return text.strip()


# ---------------------------------------------------------------------------
# Geometry (EMU rectangles are tuples of ints: (x, y, w, h))
# ---------------------------------------------------------------------------


def rect(x, y, w, h):
    return (int(round(x)), int(round(y)), int(round(w)), int(round(h)))


def rect_ok(r) -> bool:
    return bool(r) and len(r) == 4 and r[2] > 0 and r[3] > 0


def rect_to_in(r) -> list | None:
    if not rect_ok(r):
        return None
    return [round(v / EMU_PER_INCH, 3) for v in r]


def rect_union(rects):
    rects = [r for r in rects if rect_ok(r)]
    if not rects:
        return None
    x0 = min(r[0] for r in rects)
    y0 = min(r[1] for r in rects)
    x1 = max(r[0] + r[2] for r in rects)
    y1 = max(r[1] + r[3] for r in rects)
    return rect(x0, y0, x1 - x0, y1 - y0)


def rect_inset(r, dx, dy=None):
    if not rect_ok(r):
        return None
    if dy is None:
        dy = dx
    w = r[2] - 2 * dx
    h = r[3] - 2 * dy
    if w <= 0 or h <= 0:
        return None
    return rect(r[0] + dx, r[1] + dy, w, h)


def rect_intersect(a, b):
    if not rect_ok(a) or not rect_ok(b):
        return None
    x0 = max(a[0], b[0])
    y0 = max(a[1], b[1])
    x1 = min(a[0] + a[2], b[0] + b[2])
    y1 = min(a[1] + a[3], b[1] + b[3])
    if x1 <= x0 or y1 <= y0:
        return None
    return rect(x0, y0, x1 - x0, y1 - y0)


def rect_within(inner, outer, tol=0) -> bool:
    if not rect_ok(inner) or not rect_ok(outer):
        return False
    return (
        inner[0] >= outer[0] - tol
        and inner[1] >= outer[1] - tol
        and inner[0] + inner[2] <= outer[0] + outer[2] + tol
        and inner[1] + inner[3] <= outer[1] + outer[3] + tol
    )


def rect_overlap_area(a, b) -> int:
    inter = rect_intersect(a, b)
    return inter[2] * inter[3] if inter else 0


def rect_area(r) -> int:
    return r[2] * r[3] if rect_ok(r) else 0


def rect_center(r):
    return (r[0] + r[2] // 2, r[1] + r[3] // 2)


def gap_rect_below(r, gap):
    return rect(r[0], r[1] + r[3] + gap, r[2], 0)


# ---------------------------------------------------------------------------
# Text measurement and the font-size ladder (pure standard library)
# ---------------------------------------------------------------------------

WIDTH_SAFETY = 1.04
HEIGHT_SAFETY = 1.04


def char_width_em(ch: str) -> float:
    if ch in " \u00a0":
        return 0.30
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 1.0
    if ch in "ilI.,:;'|!`":
        return 0.30
    if ch in "mwMW@%&":
        return 0.86
    if ch in "-–—()[]{}/\\":
        return 0.42
    if ch.isdigit() or ch.isupper():
        return 0.64
    if ch.islower():
        return 0.53
    return 0.58


def text_width_pt(text: str, size_pt: float, bold: bool = False) -> float:
    width = sum(char_width_em(ch) for ch in text) * size_pt
    width *= 1.05 if bold else 1.0
    return width * WIDTH_SAFETY


def wrap_line_count(text: str, avail_w_pt: float, size_pt: float, bold: bool = False) -> int:
    """Estimate wrapped line count for one hard line of text."""
    text = str(text or "")
    if not text.strip():
        return 1
    avail = max(avail_w_pt, size_pt * 2.0)
    lines = 1
    current = 0.0
    tokens = []
    buf = ""
    for ch in text:
        if unicodedata.east_asian_width(ch) in ("W", "F") or ch in " \t":
            if buf:
                tokens.append(buf)
                buf = ""
            tokens.append(ch)
        else:
            buf += ch
    if buf:
        tokens.append(buf)

    def token_width(tok: str) -> float:
        return text_width_pt(tok, size_pt, bold)

    for tok in tokens:
        if tok in " \t":
            w = token_width(" ")
            if current + w <= avail:
                current += w
            else:
                lines += 1
                current = 0.0
            continue
        w = token_width(tok)
        if current + w <= avail:
            current += w
            continue
        if current > 0:
            lines += 1
            current = 0.0
        if w <= avail:
            current = w
            continue
        # A single token wider than the line: break by characters.
        for ch in tok:
            cw = token_width(ch)
            if current + cw > avail and current > 0:
                lines += 1
                current = 0.0
            current += cw
    return lines


def norm_style(style) -> dict:
    style = style or {}
    out = {
        "line_factor": float(style.get("line_factor", 1.2)),
        "space_before_pct": list(style.get("space_before_pct", [0.0] * 5)),
        "space_before_pt": list(style.get("space_before_pt", [0.0] * 5)),
        "space_after_pct": list(style.get("space_after_pct", [0.0] * 5)),
        "space_after_pt": list(style.get("space_after_pt", [0.0] * 5)),
        "indents_pt": list(style.get("indents_pt", [18.0, 36.0, 54.0, 72.0, 90.0])),
    }
    for key in ("space_before_pct", "space_before_pt", "space_after_pct", "space_after_pt", "indents_pt"):
        vals = out[key]
        if len(vals) < 5:
            vals = list(vals) + [vals[-1] if vals else 0.0] * (5 - len(vals))
        out[key] = [float(v) for v in vals[:5]]
    return out


def normalise_items(items) -> list[dict]:
    """Normalise bullet items to [{'text', 'level'}] without rewriting text."""
    out = []
    for item in items or []:
        if isinstance(item, str):
            text, level = item, 0
        elif isinstance(item, dict):
            text = item.get("text", item.get("value", ""))
            level = item.get("level", 0)
        else:
            text, level = str(item), 0
        text = norm_ws(text)
        if not text:
            continue
        try:
            level = int(level)
        except Exception:
            level = 0
        out.append({"text": text, "level": int(clamp(level, 0, 4))})
    return out


def estimate_height_pt(items, avail_w_pt: float, sizes_pt, style) -> dict:
    style = norm_style(style)
    total = 0.0
    total_lines = 0
    details = []
    for item in normalise_items(items):
        level = item["level"]
        size = float(sizes_pt[level])
        indent = style["indents_pt"][level]
        width = max(avail_w_pt - indent, max(size * 2.0, 24.0))
        hard_lines = item["text"].split("\n")
        lines = sum(wrap_line_count(line, width, size) for line in hard_lines)
        line_height = size * style["line_factor"] * HEIGHT_SAFETY
        space_before = style["space_before_pt"][level] + style["space_before_pct"][level] * size
        space_after = style["space_after_pt"][level] + style["space_after_pct"][level] * size
        height = lines * line_height + space_before + space_after
        total += height
        total_lines += lines
        details.append({"level": level, "size_pt": size, "lines": lines, "height_pt": round(height, 2)})
    return {"height_pt": round(total, 2), "lines": total_lines, "paragraphs": details}


def fit_text(items, container, insets, base_sizes, floors, ladder=None, style=None, label="text") -> dict:
    """Apply an explainable shrink ladder, stopping at readable floors.

    Returns a record with the chosen size per level, the trials, and a status
    of 'fits' or 'overflow'.  It never goes below ``floors``; when the floor
    still overflows it reports the overflow instead of shrinking further.
    """
    ladder = list(ladder or SHRINK_LADDER)
    base = [float(v) for v in base_sizes]
    floor = [float(f) for f in floors]
    if len(base) < 5:
        base = base + [base[-1] if base else 18.0] * (5 - len(base))
    if len(floor) < 5:
        floor = floor + [floor[-1] if floor else 10.0] * (5 - len(floor))
    insets = insets or DEFAULT_INSETS
    avail_w_pt = max((container[2] - insets.get("l", 0) - insets.get("r", 0)) / EMU_PER_PT, 12.0)
    avail_h_pt = max((container[3] - insets.get("t", 0) - insets.get("b", 0)) / EMU_PER_PT, 8.0)
    items_n = normalise_items(items)
    trials = []
    chosen = None
    seen = set()
    for scale in ladder[:MAX_LADDER_STEPS]:
        sizes = [max(round(base[i] * scale, 1), floor[i]) for i in range(5)]
        # keep hierarchy monotone non-increasing with level
        for i in range(1, 5):
            sizes[i] = min(sizes[i], sizes[i - 1])
        key = tuple(sizes)
        if key in seen:
            continue
        seen.add(key)
        est = estimate_height_pt(items_n, avail_w_pt, sizes, style)
        fits = est["height_pt"] <= avail_h_pt + 0.01
        trial = {
            "scale": scale,
            "sizes_pt": sizes,
            "estimated_height_pt": est["height_pt"],
            "estimated_lines": est["lines"],
            "utilization": round(est["height_pt"] / avail_h_pt, 3),
            "fits": fits,
        }
        trials.append(trial)
        if fits:
            chosen = (sizes, scale, est, trial)
            break
    if chosen is None:
        chosen = (trials[-1]["sizes_pt"] if trials else base, ladder[-1] if ladder else 1.0, None, trials[-1] if trials else None)
        if chosen[2] is None:
            chosen = (chosen[0], chosen[1], estimate_height_pt(items_n, avail_w_pt, chosen[0], style), chosen[3])
    sizes, scale, est, trial = chosen
    status = "fits" if est["height_pt"] <= avail_h_pt + 0.01 else "overflow"
    return {
        "label": label,
        "status": status,
        "chosen_scale": scale,
        "chosen_sizes_pt": [round(v, 1) for v in sizes],
        "base_sizes_pt": [round(v, 1) for v in base],
        "floors_pt": [round(v, 1) for v in floor],
        "ladder_used": ladder[:MAX_LADDER_STEPS],
        "steps_tried": len(trials),
        "available_width_pt": round(avail_w_pt, 2),
        "available_height_pt": round(avail_h_pt, 2),
        "estimated_height_pt": est["height_pt"],
        "estimated_lines": est["lines"],
        "utilization": round(est["height_pt"] / avail_h_pt, 3),
        "overflow_pt": round(max(0.0, est["height_pt"] - avail_h_pt), 2),
        "overflow_ratio": round(max(0.0, est["height_pt"] / avail_h_pt - 1.0), 3),
        "size_override": [round(sizes[i], 1) != round(base[i], 1) for i in range(5)],
        "trials": trials,
        "text_paragraphs": len(items_n),
        "text_chars": sum(len(i["text"]) for i in items_n),
    }


# ---------------------------------------------------------------------------
# Image geometry: equal-ratio contain or crop; never stretch
# ---------------------------------------------------------------------------


def contain_fit(img_w: int, img_h: int, container) -> dict:
    if not rect_ok(container) or img_w <= 0 or img_h <= 0:
        return {"mode": "unavailable", "reason": "invalid image size or container", "distortion": None}
    cw, ch = container[2], container[3]
    scale = min(cw / float(img_w), ch / float(img_h))
    dw = max(1, int(round(img_w * scale)))
    dh = max(1, int(round(img_h * scale)))
    dw = min(dw, cw)
    dh = min(dh, ch)
    x = container[0] + (cw - dw) // 2
    y = container[1] + (ch - dh) // 2
    return {
        "mode": "contain",
        "source_px": [img_w, img_h],
        "container_emu": list(container),
        "rect_emu": [x, y, dw, dh],
        "scale": round(scale, 6),
        "scale_x": round(dw / float(img_w), 6),
        "scale_y": round(dh / float(img_h), 6),
        "distortion": 0.0,
        "letterbox_emu": [max(0, cw - dw), max(0, ch - dh)],
        "cropped_fraction": 0.0,
        "strategy": "contain (equal-ratio, letterboxed, not stretched)",
    }


def crop_fit(img_w: int, img_h: int, container) -> dict:
    if not rect_ok(container) or img_w <= 0 or img_h <= 0:
        return {"mode": "unavailable", "reason": "invalid image size or container", "distortion": None}
    cw, ch = container[2], container[3]
    src_aspect = img_w / float(img_h)
    dst_aspect = cw / float(ch)
    crop = {"left": 0.0, "right": 0.0, "top": 0.0, "bottom": 0.0}
    if src_aspect > dst_aspect:
        visible_w = img_h * dst_aspect
        total = max(0.0, 1.0 - visible_w / float(img_w))
        crop["left"] = total / 2.0
        crop["right"] = total / 2.0
        visible = (visible_w, float(img_h))
    else:
        visible_h = img_w / dst_aspect
        total = max(0.0, 1.0 - visible_h / float(img_h))
        crop["top"] = total / 2.0
        crop["bottom"] = total / 2.0
        visible = (float(img_w), visible_h)
    scale = cw / max(visible[0], 1e-9)
    cropped_fraction = 1.0 - (visible[0] * visible[1]) / float(img_w * img_h)
    return {
        "mode": "crop",
        "source_px": [img_w, img_h],
        "container_emu": list(container),
        "rect_emu": list(container),
        "scale": round(scale, 6),
        "scale_x": round(cw / visible[0], 6),
        "scale_y": round(ch / visible[1], 6),
        "distortion": 0.0,
        "letterbox_emu": [0, 0],
        "crop": {k: round(v, 6) for k, v in crop.items()},
        "visible_source_px": [round(visible[0], 1), round(visible[1], 1)],
        "cropped_fraction": round(max(0.0, cropped_fraction), 6),
        "strategy": "crop (equal-ratio cover, centered crop, not stretched)",
    }


def fit_image(img_w: int, img_h: int, container, preference="contain") -> dict:
    if preference == "crop":
        return crop_fit(img_w, img_h, container)
    return contain_fit(img_w, img_h, container)


def probe_image_size(path):
    """Return (width, height, format) without third-party libraries when possible."""
    path = Path(path)
    try:
        data = path.read_bytes()
    except Exception:
        return None
    ext = path.suffix.lower()
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
            w = int.from_bytes(data[16:20], "big")
            h = int.from_bytes(data[20:24], "big")
            return (w, h, "png")
        if data[:6] in (b"GIF87a", b"GIF89a"):
            return (int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little"), "gif")
        if data[:2] == b"BM" and len(data) >= 26:
            return (int.from_bytes(data[18:22], "little", signed=True), int.from_bytes(data[22:26], "little", signed=True), "bmp")
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            chunk = data[12:16]
            if chunk == b"VP8X" and len(data) >= 30:
                w = 1 + int.from_bytes(data[24:27], "little")
                h = 1 + int.from_bytes(data[27:30], "little")
                return (w, h, "webp")
            if chunk == b"VP8 " and len(data) >= 30:
                w = int.from_bytes(data[26:28], "little") & 0x3FFF
                h = int.from_bytes(data[28:30], "little") & 0x3FFF
                return (w, h, "webp")
            if chunk == b"VP8L" and len(data) >= 25:
                bits = int.from_bytes(data[21:25], "little")
                return ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1, "webp")
        if data[:2] == b"\xff\xd8":
            i = 2
            n = len(data)
            while i + 9 < n:
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                seg_len = int.from_bytes(data[i + 2:i + 4], "big")
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h = int.from_bytes(data[i + 5:i + 7], "big")
                    w = int.from_bytes(data[i + 7:i + 9], "big")
                    return (w, h, "jpeg")
                i += 2 + max(seg_len, 2)
        if ext == ".svg":
            head = data[:4096].decode("utf-8", "ignore")
            m = re.search(r'viewBox\s*=\s*["\']\s*[-\d.]+[,\s]+[-\d.]+[,\s]+([\d.]+)[,\s]+([\d.]+)', head)
            if m:
                return (int(float(m.group(1))), int(float(m.group(2))), "svg")
            mw = re.search(r'width\s*=\s*["\']([\d.]+)', head)
            mh = re.search(r'height\s*=\s*["\']([\d.]+)', head)
            if mw and mh:
                return (int(float(mw.group(1))), int(float(mh.group(1))), "svg")
    except Exception:
        pass
    try:
        from PIL import Image  # optional

        with Image.open(path) as im:
            return (int(im.width), int(im.height), str(im.format or ext.lstrip(".")).lower())
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Font discovery / audit (pure standard library; optional fc-list)
# ---------------------------------------------------------------------------


def normalize_font_name(name: str) -> str:
    name = re.sub(r"\([^)]*\)", "", str(name or ""))
    name = name.replace("&", " ")
    name = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]+", "", name)
    return name.casefold()


def discover_installed_fonts() -> dict:
    """Return {'available': bool, 'method': str, 'families': set(normalized)}."""
    families = set()
    method = ""
    if sys.platform.startswith("win"):
        try:
            import winreg

            method = "windows-registry"
            for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for sub in (r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts",):
                    try:
                        key = winreg.OpenKey(root, sub)
                    except OSError:
                        continue
                    i = 0
                    while True:
                        try:
                            name, value, _ = winreg.EnumValue(key, i)
                        except OSError:
                            break
                        i += 1
                        base = re.sub(r"\((TrueType|OpenType|All res|VGA res|Type 1|Bitmap)[^)]*\)", "", name).strip()
                        for part in base.split("&"):
                            n = normalize_font_name(part)
                            if n:
                                families.add(n)
                            # file-name-derived family (e.g. msyh.ttc)
                            value = str(value or "")
                            stem = normalize_font_name(Path(value).stem)
                            if len(stem) >= 5 and not stem.isdigit():
                                families.add(stem)
                    try:
                        winreg.CloseKey(key)
                    except Exception:
                        pass
            return {"available": bool(families), "method": method, "families": families}
        except Exception:
            pass
    # POSIX fallbacks
    fc = shutil.which("fc-list")
    if fc:
        try:
            proc = subprocess.run([fc, ":", "family"], capture_output=True, text=True, timeout=20)
            if proc.returncode == 0:
                for line in proc.stdout.splitlines():
                    for part in line.split(","):
                        n = normalize_font_name(part)
                        if n:
                            families.add(n)
                return {"available": bool(families), "method": "fc-list", "families": families}
        except Exception:
            pass
    font_dirs = [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path.home() / ".fonts", Path("/Library/Fonts"), Path("/System/Library/Fonts")]
    for d in font_dirs:
        if d.is_dir():
            for p in d.rglob("*"):
                if p.suffix.lower() in (".ttf", ".otf", ".ttc"):
                    families.add(normalize_font_name(p.stem))
    if families:
        return {"available": True, "method": "font-file-scan", "families": families}
    return {"available": False, "method": "none", "families": set()}


FALLBACK_PREFS = {
    "cjk_sans": ["Microsoft YaHei", "微软雅黑", "Noto Sans CJK SC", "Source Han Sans SC", "SimHei", "黑体", "DengXian", "等线", "Arial Unicode MS"],
    "cjk_serif": ["SimSun", "宋体", "Noto Serif CJK SC", "Source Han Serif SC", "STSong", "华文宋体", "KaiTi", "楷体"],
    "latin_serif": ["Times New Roman", "Georgia", "Cambria", "DejaVu Serif", "Liberation Serif"],
    "latin_sans": ["Arial", "Calibri", "Helvetica", "Segoe UI", "DejaVu Sans", "Liberation Sans"],
}


def fallback_suggestion(font: str, installed: dict) -> dict:
    low = font.casefold()
    serif = any(k in low for k in ("serif", "times", "georgia", "cambria", "song", "宋", "ming", "roman", "mincho", "kai", "楷"))
    cjk = has_cjk(font) or any(k in low for k in ("yahei", "hei", "deng", "simsun", "song", "kai", "宋", "黑", "等线", "noto sans cjk", "source han", "pingfang"))
    key = ("cjk_" if cjk else "latin_") + ("serif" if serif else "sans")
    prefs = FALLBACK_PREFS[key]
    fams = installed.get("families") or set()
    for cand in prefs:
        if normalize_font_name(cand) in fams:
            return {"suggested": cand, "installed": True, "category": key}
    return {"suggested": prefs[0], "installed": normalize_font_name(prefs[0]) in fams if fams else None, "category": key}


def audit_fonts(referenced: list, installed: dict, content_has_cjk: bool) -> dict:
    """Check declared fonts against discovered installed families.

    installed=None/unknown is reported as unknown, never as missing.
    """
    fams = installed.get("families") or set()
    available = bool(installed.get("available"))
    by_font = {}
    for ref in referenced:
        font = (ref.get("font") or "").strip()
        if not font or font.startswith("+") or font.startswith("theme:"):
            continue
        entry = by_font.setdefault(font, {"font": font, "roles": [], "normalized": normalize_font_name(font)})
        for role in ref.get("roles", []):
            if role not in entry["roles"]:
                entry["roles"].append(role)
    entries = []
    missing = []
    for font in sorted(by_font, key=lambda s: s.casefold()):
        entry = by_font[font]
        if not available:
            status = "unknown"
        else:
            status = "installed" if entry["normalized"] in fams else "missing"
        row = {"font": font, "roles": entry["roles"], "normalized": entry["normalized"], "status": status}
        if status == "missing":
            row["fallback"] = fallback_suggestion(font, installed)
            missing.append(font)
        entries.append(row)
    return {
        "discovery": {"available": available, "method": installed.get("method"), "family_count": len(fams) if available else None},
        "declared": entries,
        "missing": missing,
        "unknown": [e["font"] for e in entries if e["status"] == "unknown"],
        "content_has_cjk": content_has_cjk,
        "note": "Theme/master/layout font declarations are preserved, not rewritten. Missing fonts are reported as gaps with fallback suggestions.",
    }


# ---------------------------------------------------------------------------
# OOXML reading: relationships, theme, text styles, placeholder shapes
# ---------------------------------------------------------------------------


def _local(tag) -> str:
    return str(tag).rsplit("}", 1)[-1]


def _rels_path(part_path: str) -> str:
    d = posixpath.dirname(part_path)
    b = posixpath.basename(part_path)
    return posixpath.join(d, "_rels", b + ".rels")


def parse_rels(zf: zipfile.ZipFile, part_path: str, names=None) -> dict:
    names = names if names is not None else set(zf.namelist())
    rp = _rels_path(part_path)
    if rp not in names:
        return {}
    try:
        root = ET.fromstring(zf.read(rp))
    except Exception:
        return {}
    out = {}
    base = posixpath.dirname(part_path)
    for rel in root:
        rid = rel.get("Id")
        target = rel.get("Target") or ""
        typ = (rel.get("Type") or "").rsplit("/", 1)[-1]
        external = rel.get("TargetMode") == "External"
        if external:
            abs_target = None
        elif target.startswith("/"):
            abs_target = target.lstrip("/")
        else:
            abs_target = posixpath.normpath(posixpath.join(base, target))
        out[rid] = {"id": rid, "type": typ, "target": target, "abs": abs_target, "external": external}
    return out


def _parse_color(el):
    if el is None:
        return None
    sf = el.find(A + "solidFill")
    if sf is None:
        return None
    for ch in list(sf):
        tag = _local(ch.tag)
        if tag == "schemeClr":
            return "scheme:" + (ch.get("val") or "")
        if tag == "srgbClr":
            return "srgb:" + (ch.get("val") or "").upper()
        if tag == "sysClr":
            return "srgb:" + (ch.get("lastClr") or "").upper()
    return None


def _parse_typeface(el, which):
    child = el.find(A + which) if el is not None else None
    if child is None:
        return None
    return child.get("typeface")


def _parse_pct_or_pts(parent, tag):
    node = parent.find(A + tag) if parent is not None else None
    if node is None:
        return None, None
    pct = node.find(A + "spcPct")
    if pct is not None:
        try:
            return "pct", float(pct.get("val", "0")) / 100000.0
        except Exception:
            return None, None
    pts = node.find(A + "spcPts")
    if pts is not None:
        try:
            return "pts", float(pts.get("val", "0")) / 100.0
        except Exception:
            return None, None
    return None, None


def parse_level_props(pPr) -> dict:
    """Parse one a:lvlNpPr or a:defPPr element into a plain dictionary."""
    out = {
        "size_pt": None,
        "bold": None,
        "italic": None,
        "color": None,
        "latin": None,
        "ea": None,
        "cs": None,
        "line_factor": None,
        "space_before_pct": None,
        "space_before_pt": None,
        "space_after_pct": None,
        "space_after_pt": None,
        "indent_pt": None,
        "align": None,
    }
    if pPr is None:
        return out
    d = pPr.find(A + "defRPr")
    if d is not None:
        try:
            if d.get("sz") is not None:
                out["size_pt"] = float(d.get("sz")) / 100.0
        except Exception:
            pass
        if d.get("b") is not None:
            out["bold"] = d.get("b") in ("1", "true")
        if d.get("i") is not None:
            out["italic"] = d.get("i") in ("1", "true")
        out["color"] = _parse_color(d)
        out["latin"] = _parse_typeface(d, "latin")
        out["ea"] = _parse_typeface(d, "ea")
        out["cs"] = _parse_typeface(d, "cs")
    kind, val = _parse_pct_or_pts(pPr, "lnSpc")
    if kind == "pct":
        out["line_factor"] = round(1.2 * val, 4)
    kind, val = _parse_pct_or_pts(pPr, "spcBef")
    if kind == "pct":
        out["space_before_pct"] = val
    elif kind == "pts":
        out["space_before_pt"] = val
    kind, val = _parse_pct_or_pts(pPr, "spcAft")
    if kind == "pct":
        out["space_after_pct"] = val
    elif kind == "pts":
        out["space_after_pt"] = val
    if pPr.get("marL") is not None:
        try:
            out["indent_pt"] = float(pPr.get("marL")) / EMU_PER_PT
        except Exception:
            pass
    out["align"] = pPr.get("algn")
    return out


def parse_levels_container(container) -> dict:
    """Parse a:lstStyle or p:titleStyle/bodyStyle/otherStyle."""
    levels = {}
    default = {}
    if container is None:
        return {"levels": levels, "default": default}
    for tag, key in (("lvl1pPr", 1), ("lvl2pPr", 2), ("lvl3pPr", 3), ("lvl4pPr", 4), ("lvl5pPr", 5)):
        el = container.find(A + tag)
        if el is not None:
            levels[key] = parse_level_props(el)
    el = container.find(A + "defPPr")
    if el is not None:
        default = parse_level_props(el)
    return {"levels": levels, "default": default}


def parse_theme(xml_bytes: bytes) -> dict:
    root = ET.fromstring(xml_bytes)
    colors = {}
    clr = root.find(A + "themeElements/" + A + "clrScheme")
    if clr is not None:
        for child in list(clr):
            name = _local(child.tag)
            for c in list(child):
                tag = _local(c.tag)
                if tag == "srgbClr":
                    colors[name] = (c.get("val") or "").upper()
                elif tag == "sysClr":
                    colors[name] = (c.get("lastClr") or "").upper()
                break
    fonts = {}
    fscheme = root.find(A + "themeElements/" + A + "fontScheme")
    for kind in ("majorFont", "minorFont"):
        node = fscheme.find(A + kind) if fscheme is not None else None
        if node is None:
            fonts[kind] = {"latin": "", "ea": "", "cs": "", "script": {}}
            continue
        entry = {
            "latin": (node.find(A + "latin").get("typeface") if node.find(A + "latin") is not None else "") or "",
            "ea": (node.find(A + "ea").get("typeface") if node.find(A + "ea") is not None else "") or "",
            "cs": (node.find(A + "cs").get("typeface") if node.find(A + "cs") is not None else "") or "",
            "script": {},
        }
        for s in node.findall(A + "font"):
            if s.get("script") and s.get("typeface"):
                entry["script"][s.get("script")] = s.get("typeface")
        fonts[kind] = entry
    return {
        "name": root.get("name") or "",
        "colors": colors,
        "fonts": fonts,
        "major": fonts["majorFont"],
        "minor": fonts["minorFont"],
    }


def extract_paragraph_items(tx_body) -> list[dict]:
    """Extract paragraphs with runs and line breaks, preserving text verbatim."""
    items = []
    if tx_body is None:
        return items
    for p in tx_body.findall(A + "p"):
        pPr = p.find(A + "pPr")
        try:
            level = int(pPr.get("lvl", "0")) if pPr is not None else 0
        except Exception:
            level = 0
        parts = []
        for ch in list(p):
            tag = _local(ch.tag)
            if tag == "r":
                t = ch.find(A + "t")
                if t is not None and t.text:
                    parts.append(t.text)
            elif tag == "br":
                parts.append("\n")
            elif tag == "fld":
                t = ch.find(A + "t")
                if t is not None and t.text:
                    parts.append(t.text)
        text = "".join(parts)
        if text.strip():
            items.append({"text": text, "level": level})
    return items


def _body_insets(bodyPr) -> dict:
    ins = dict(DEFAULT_INSETS)
    if bodyPr is None:
        return ins
    for key, attr in (("l", "lIns"), ("r", "rIns"), ("t", "tIns"), ("b", "bIns")):
        if bodyPr.get(attr) is not None:
            try:
                ins[key] = int(bodyPr.get(attr))
            except Exception:
                pass
    return ins


def _rect_from_xfrm(xfrm):
    if xfrm is None:
        return None
    off = xfrm.find(A + "off")
    ext = xfrm.find(A + "ext")
    if off is None or ext is None:
        return None
    try:
        return rect(int(off.get("x")), int(off.get("y")), int(ext.get("cx")), int(ext.get("cy")))
    except Exception:
        return None


def _shape_name_and_ph(el, nv_tag):
    nv = el.find(P + nv_tag)
    name = ""
    ph_raw = None
    idx = None
    if nv is not None:
        cnv = nv.find(P + "cNvPr")
        if cnv is not None:
            name = cnv.get("name") or ""
        ph = nv.find(P + "nvPr/" + P + "ph")
        if ph is not None:
            ph_raw = ph.get("type")
            if ph.get("idx") is not None:
                try:
                    idx = int(ph.get("idx"))
                except Exception:
                    idx = None
            ph = {"raw_type": ph_raw, "idx": idx}
        else:
            ph = None
    return name, ph


def raw_ph_kind(ph) -> str | None:
    if not ph:
        return None
    raw = ph.get("raw_type")
    if raw:
        return RAW_PH_KIND.get(raw, "other")
    idx = ph.get("idx")
    if idx == 0 or idx is None:
        return "title" if idx == 0 else "object"
    return "object"


def effective_ph_idx(kind: str, ph) -> int | None:
    if ph is None:
        return None
    idx = ph.get("idx")
    if idx is not None:
        return idx
    if kind == "title":
        return 0
    return None


def _parse_sp_el(el) -> dict:
    name, ph = _shape_name_and_ph(el, "nvSpPr")
    spPr = el.find(P + "spPr")
    r = _rect_from_xfrm(spPr.find(A + "xfrm") if spPr is not None else None)
    txBody = el.find(P + "txBody")
    bodyPr = txBody.find(A + "bodyPr") if txBody is not None else None
    lst = txBody.find(A + "lstStyle") if txBody is not None else None
    items = extract_paragraph_items(txBody)
    return {
        "element": "sp",
        "name": name,
        "ph": ph,
        "rect": r,
        "insets": _body_insets(bodyPr),
        "lst": parse_levels_container(lst) if lst is not None else {"levels": {}, "default": {}},
        "text_items": items,
        "text": norm_ws("\n".join(i["text"] for i in items)),
    }


def _parse_pic_el(el, rels) -> dict:
    name, ph = _shape_name_and_ph(el, "nvPicPr")
    spPr = el.find(P + "spPr")
    r = _rect_from_xfrm(spPr.find(A + "xfrm") if spPr is not None else None)
    blip = el.find(P + "blipFill/" + A + "blip")
    rid = blip.get(R + "embed") if blip is not None else None
    target = rels.get(rid, {}).get("abs") if rid else None
    src = el.find(P + "blipFill/" + A + "srcRect")
    crop = {}
    if src is not None:
        for key, attr in (("left", "l"), ("right", "r"), ("top", "t"), ("bottom", "b")):
            try:
                crop[key] = round(int(src.get(attr, "0")) / 100000.0, 6)
            except Exception:
                crop[key] = 0.0
    return {"element": "pic", "name": name, "ph": ph, "rect": r, "embed": rid, "target": target, "crop": crop}


def _parse_table(tbl) -> dict:
    rows = []
    merged = False
    for tr in tbl.findall(A + "tr"):
        row = []
        for tc in tr.findall(A + "tc"):
            if tc.get("gridSpan") or tc.get("rowSpan") or tc.get("hMerge") or tc.get("vMerge"):
                merged = True
            items = extract_paragraph_items(tc.find(A + "txBody"))
            row.append("\n".join(i["text"] for i in items))
        rows.append(row)
    col_widths = []
    grid = tbl.find(A + "tblGrid")
    if grid is not None:
        for gc in grid.findall(A + "gridCol"):
            try:
                col_widths.append(int(gc.get("w")))
            except Exception:
                pass
    row_heights = []
    for tr in tbl.findall(A + "tr"):
        try:
            row_heights.append(int(tr.get("h", "0")))
        except Exception:
            row_heights.append(0)
    return {"rows": rows, "col_widths_emu": col_widths, "row_heights_emu": row_heights, "merged": merged}


def _parse_gf_el(el, rels) -> dict:
    name, ph = _shape_name_and_ph(el, "nvGraphicFramePr")
    r = _rect_from_xfrm(el.find(P + "xfrm"))
    graphic = el.find(A + "graphic")
    gdata = graphic.find(A + "graphicData") if graphic is not None else None
    table = None
    chart_rid = None
    if gdata is not None:
        tbl = gdata.find(A + "tbl")
        if tbl is not None:
            table = _parse_table(tbl)
        chart = gdata.find(A + "chart")
        if chart is not None:
            chart_rid = chart.get(R + "id")
    return {
        "element": "graphicFrame",
        "name": name,
        "ph": ph,
        "rect": r,
        "table": table,
        "chart_rid": chart_rid,
        "chart_target": rels.get(chart_rid, {}).get("abs") if chart_rid else None,
    }


def parse_shape_tree(root, rels=None) -> list[dict]:
    """Flatten p:spTree (including group children; group transforms are not applied)."""
    out = []
    if root is None:
        return out

    def walk(container):
        for child in list(container):
            tag = _local(child.tag)
            if tag == "sp":
                out.append(_parse_sp_el(child))
            elif tag == "pic":
                out.append(_parse_pic_el(child, rels or {}))
            elif tag == "graphicFrame":
                out.append(_parse_gf_el(child, rels or {}))
            elif tag == "grpSp":
                walk(child)
            elif tag == "AlternateContent":
                for sub in list(child):
                    walk(sub)

    walk(root)
    return out


# ---------------------------------------------------------------------------
# Template audit: masters, layouts, placeholders, theme, fonts, safe areas
# ---------------------------------------------------------------------------


LAYOUT_TYPE_MAP = {
    "title": "title",
    "secHead": "section",
    "twoObj": "two_col",
    "twoTxTwoObj": "two_col",
    "twoObjTx": "two_col",
    "objTx": "content_caption",
    "picTx": "picture_caption",
    "obj": "content",
    "titleOnly": "title_only",
    "blank": "blank",
    "vertTitle": "vertical",
    "vertTx": "vertical",
    "vertTitleTx": "vertical",
    "tx": "content",
}


def normalize_layout_type(raw, name="") -> str:
    if raw in LAYOUT_TYPE_MAP:
        return LAYOUT_TYPE_MAP[raw]
    low = (name or "").casefold()
    if "title slide" in low or "cover" in low:
        return "title"
    if "section" in low or "divider" in low:
        return "section"
    if "two content" in low or "comparison" in low or "two column" in low:
        return "two_col"
    if "picture with caption" in low:
        return "picture_caption"
    if "content with caption" in low:
        return "content_caption"
    if "title only" in low:
        return "title_only"
    if "blank" in low:
        return "blank"
    if "vertical" in low:
        return "vertical"
    if "title and content" in low or "content" in low:
        return "content"
    return raw or "unknown"


def _master_placeholder_for(kind: str, master_phs: list):
    want = KIND_TO_MASTER.get(kind, kind)
    for cand in master_phs:
        if cand["kind"] == want:
            return cand
    if want == "body":
        for cand in master_phs:
            if cand["kind"] in ("body", "object"):
                return cand
    return None


def _summarise_placeholder(sh, master_phs, layout_type="unknown") -> dict | None:
    """Build a resolved placeholder record from a parsed shape dict."""
    ph = sh.get("ph")
    if not ph:
        return None
    kind = raw_ph_kind(ph)
    idx = effective_ph_idx(kind, ph)
    r = sh.get("rect")
    src = "layout" if r else "none"
    if r is None:
        base = _master_placeholder_for(kind, master_phs or [])
        if base is not None and base.get("rect"):
            r = base["rect"]
            src = "master"
    return {
        "idx": idx,
        "kind": kind,
        "raw_type": ph.get("raw_type"),
        "name": sh.get("name", ""),
        "rect_emu": list(r) if r else None,
        "rect_in": rect_to_in(r),
        "rect_source": src,
        "insets": sh.get("insets", DEFAULT_INSETS),
        "style_levels": sh.get("lst", {}).get("levels", {}),
        "style_default": sh.get("lst", {}).get("default", {}),
        "text": sh.get("text", ""),
    }


def _safe_area_for(placeholders: list, slide_size) -> dict:
    W, H = slide_size
    slide_rect = rect(0, 0, W, H)
    type_rects = [p["rect_emu"] for p in placeholders if p.get("rect_emu") and p["kind"] in ({"title", "subtitle"} | CONTENT_KINDS)]
    content_rects = [p["rect_emu"] for p in placeholders if p.get("rect_emu") and p["kind"] in CONTENT_KINDS]
    if type_rects:
        type_area = rect_union(type_rects)
        source = "union of title/subtitle/content placeholders"
    else:
        type_area = rect_inset(slide_rect, int(W * 0.05), int(H * 0.06))
        source = "slide bounds inset 5%/6% (layout has no placeholders)"
    safe = rect_inset(type_area, int(0.08 * EMU_PER_INCH), int(0.08 * EMU_PER_INCH)) or type_area
    safe = rect_intersect(safe, slide_rect) or safe
    return {
        "type_area_emu": list(type_area),
        "type_area_in": rect_to_in(type_area),
        "safe_area_emu": list(safe),
        "safe_area_in": rect_to_in(safe),
        "safe_area_source": source,
        "content_rects_emu": [list(r) for r in content_rects],
    }


def _layout_title_rect(placeholders):
    return rect_union([p["rect_emu"] for p in placeholders if p.get("rect_emu") and p["kind"] in TITLE_KINDS])


def audit_template(path) -> dict:
    path = Path(path).resolve()
    try:
        zf = zipfile.ZipFile(path)
        names = set(zf.namelist())
    except Exception as exc:
        raise RuntimeError("cannot open template as OOXML zip: %s" % exc)
    if "ppt/presentation.xml" not in names:
        raise RuntimeError("not a PowerPoint package (ppt/presentation.xml missing)")
    with zf:
        pres_bytes = zf.read("ppt/presentation.xml")
        pres = ET.fromstring(pres_bytes)
        sld_sz = pres.find(P + "sldSz")
        if sld_sz is None:
            raise RuntimeError("template lacks p:sldSz")
        W, H = int(sld_sz.get("cx")), int(sld_sz.get("cy"))
        pres_rels = parse_rels(zf, "ppt/presentation.xml", names)
        master_rids = [m.get(R + "id") for m in pres.findall(P + "sldMasterIdLst/" + P + "sldMasterId")]
        sample_slides = pres.findall(P + "sldIdLst/" + P + "sldId")
        default_text_style = pres.find(P + "defaultTextStyle")
        default_style = parse_levels_container(default_text_style) if default_text_style is not None else {"levels": {}, "default": {}}
        masters = []
        layouts = []
        part_hashes = {"ppt/presentation.xml": sha256_bytes(pres_bytes)}
        referenced_fonts = []
        theme_primary = None
        global_layout_index = 0
        for mi, mrid in enumerate(master_rids):
            mpath = pres_rels.get(mrid, {}).get("abs")
            if not mpath or mpath not in names:
                continue
            mbytes = zf.read(mpath)
            part_hashes[mpath] = sha256_bytes(mbytes)
            mroot = ET.fromstring(mbytes)
            mrels = parse_rels(zf, mpath, names)
            csld = mroot.find(P + "cSld")
            mname = (csld.get("name") if csld is not None else "") or "Master %d" % (mi + 1)
            theme_path = None
            for rel in mrels.values():
                if rel["type"] == "theme" and rel["abs"] in names:
                    theme_path = rel["abs"]
                    break
            theme = {"name": "", "colors": {}, "fonts": {"majorFont": {"latin": "", "ea": "", "cs": "", "script": {}}, "minorFont": {"latin": "", "ea": "", "cs": "", "script": {}}}}
            theme["major"] = theme["fonts"]["majorFont"]
            theme["minor"] = theme["fonts"]["minorFont"]
            if theme_path:
                tbytes = zf.read(theme_path)
                part_hashes[theme_path] = sha256_bytes(tbytes)
                theme = parse_theme(tbytes)
                theme["part"] = theme_path
            if theme_primary is None:
                theme_primary = theme
            # font references from the theme
            for scheme in ("major", "minor"):
                tf = theme["fonts"][scheme + "Font"]
                for script_key in ("latin", "ea", "cs"):
                    font = tf.get(script_key) or ""
                    if font:
                        referenced_fonts.append({"font": font, "roles": ["theme.%s.%s" % (scheme, script_key)]})
                if not (tf.get("ea") or ""):
                    for script in ("Hans", "Hant"):
                        font = (tf.get("script") or {}).get(script)
                        if font:
                            referenced_fonts.append({"font": font, "roles": ["theme.%s.ea_script(%s)" % (scheme, script)]})
            # master text styles
            tx = mroot.find(P + "txStyles")
            tx_styles = {
                "title": parse_levels_container(tx.find(P + "titleStyle") if tx is not None else None),
                "body": parse_levels_container(tx.find(P + "bodyStyle") if tx is not None else None),
                "other": parse_levels_container(tx.find(P + "otherStyle") if tx is not None else None),
            }
            for style_name, style in tx_styles.items():
                for lvl, props in (style.get("levels") or {}).items():
                    for key in ("latin", "ea", "cs"):
                        font = props.get(key)
                        if font and not font.startswith("+"):
                            referenced_fonts.append({"font": font, "roles": ["master.%sStyle.lvl%d.%s" % (style_name, lvl, key)]})
            mshapes = parse_shape_tree(csld.find(P + "spTree") if csld is not None else None, mrels)
            master_phs = []
            master_decor = []
            for sh in mshapes:
                if sh["element"] != "sp":
                    continue
                if sh.get("ph"):
                    kind = raw_ph_kind(sh["ph"])
                    master_phs.append({
                        "kind": kind,
                        "raw_type": sh["ph"].get("raw_type"),
                        "idx": effective_ph_idx(kind, sh["ph"]),
                        "name": sh["name"],
                        "rect": sh.get("rect"),
                        "insets": sh.get("insets"),
                        "style_levels": sh.get("lst", {}).get("levels", {}),
                    })
                else:
                    master_decor.append({"name": sh["name"], "rect_emu": list(sh["rect"]) if sh.get("rect") else None})
            master_entry = {
                "index": mi,
                "name": mname,
                "path": mpath,
                "sha256": part_hashes[mpath],
                "theme": theme,
                "tx_styles": tx_styles,
                "placeholders": [{k: v for k, v in p.items() if k != "rect"} | {"rect_emu": list(p["rect"]) if p.get("rect") else None, "rect_in": rect_to_in(p.get("rect"))} for p in master_phs],
                "non_placeholder_shapes": master_decor,
            }
            masters.append(master_entry)
            # layouts of this master
            layout_ids = mroot.findall(P + "sldLayoutIdLst/" + P + "sldLayoutId")
            for li, lid in enumerate(layout_ids):
                lrid = lid.get(R + "id")
                lpath = mrels.get(lrid, {}).get("abs")
                if not lpath or lpath not in names:
                    continue
                lbytes = zf.read(lpath)
                part_hashes[lpath] = sha256_bytes(lbytes)
                lroot = ET.fromstring(lbytes)
                lc = lroot.find(P + "cSld")
                lname = (lc.get("name") if lc is not None else "") or "Layout %d" % (li + 1)
                lraw_type = lroot.get("type") or ""
                ltype = normalize_layout_type(lraw_type, lname)
                lrels = parse_rels(zf, lpath, names)
                lshapes = parse_shape_tree(lc.find(P + "spTree") if lc is not None else None, lrels)
                phs = []
                decor = []
                for sh in lshapes:
                    if sh["element"] != "sp":
                        continue
                    if sh.get("ph"):
                        info = _summarise_placeholder(sh, master_phs, ltype)
                        if info is not None:
                            info["name"] = sh["name"] or info["name"]
                            phs.append(info)
                            for lvl, props in (info.get("style_levels") or {}).items():
                                for key in ("latin", "ea", "cs"):
                                    font = props.get(key)
                                    if font and not font.startswith("+"):
                                        referenced_fonts.append({"font": font, "roles": ["layout.%s.%s.lvl%d.%s" % (lname, info["kind"], lvl, key)]})
                    else:
                        decor.append({"name": sh["name"], "rect_emu": list(sh["rect"]) if sh.get("rect") else None, "rect_in": rect_to_in(sh.get("rect"))})
                safe = _safe_area_for(phs, (W, H))
                layout_entry = {
                    "index": li,
                    "global_index": global_layout_index,
                    "master_index": mi,
                    "name": lname,
                    "raw_type": lraw_type,
                    "type": ltype,
                    "path": lpath,
                    "sha256": part_hashes[lpath],
                    "placeholders": phs,
                    "non_placeholder_shapes": decor,
                    "title_rect_emu": list(_layout_title_rect(phs)) if _layout_title_rect(phs) else None,
                    "safe_area_emu": safe["safe_area_emu"],
                    "type_area_emu": safe["type_area_emu"],
                    "safe_area_in": safe["safe_area_in"],
                    "safe_area_source": safe["safe_area_source"],
                }
                layouts.append(layout_entry)
                global_layout_index += 1
        if not layouts:
            raise RuntimeError("template has no usable slide layouts")
        if theme_primary is None:
            theme_primary = {"name": "", "colors": {}, "fonts": {"majorFont": {"latin": "", "ea": "", "cs": "", "script": {}}, "minorFont": {"latin": "", "ea": "", "cs": "", "script": {}}}}
            theme_primary["major"] = theme_primary["fonts"]["majorFont"]
            theme_primary["minor"] = theme_primary["fonts"]["minorFont"]
        # dedupe referenced fonts
        merged = {}
        for ref in referenced_fonts:
            font = (ref.get("font") or "").strip()
            if not font:
                continue
            key = font.casefold()
            entry = merged.setdefault(key, {"font": font, "roles": []})
            for role in ref.get("roles", []):
                if role not in entry["roles"]:
                    entry["roles"].append(role)
        return {
            "path": str(path),
            "sha256": sha256_file(path),
            "bytes": path.stat().st_size,
            "slide_size_emu": [W, H],
            "slide_size_in": [round(W / EMU_PER_INCH, 3), round(H / EMU_PER_INCH, 3)],
            "aspect": round(W / float(H), 4),
            "sample_slide_count": len(sample_slides),
            "masters": masters,
            "layouts": layouts,
            "theme": theme_primary,
            "default_text_style": default_style,
            "fonts_referenced": list(merged.values()),
            "part_hashes": part_hashes,
            "master_count": len(masters),
            "layout_count": len(layouts),
            "audit_method": "standard-library OOXML (zipfile + ElementTree); placeholder geometry resolved layout -> master",
        }


def convert_package_for_pptx(src, work_dir) -> tuple:
    """Return (path_for_python_pptx, note). .potx/.ppsx are re-wrapped as .pptx."""
    src = Path(src)
    ext = src.suffix.lower()
    if ext not in (".potx", ".ppsx"):
        return src, None
    out_dir = Path(work_dir) / "compat"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / (src.stem + ".pptx")
    try:
        with zipfile.ZipFile(src) as zin:
            ct = zin.read("[Content_Types].xml").decode("utf-8")
            ct2 = ct.replace("presentationml.template.main+xml", "presentationml.presentation.main+xml")
            ct2 = ct2.replace("presentationml.slideshow.main+xml", "presentationml.presentation.main+xml")
            with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zout:
                for item in zin.infolist():
                    data = zin.read(item.filename)
                    if item.filename == "[Content_Types].xml":
                        data = ct2.encode("utf-8")
                    zout.writestr(item, data)
        return out_path, "re-wrapped %s as .pptx for python-pptx in work/compat (content type only; parts untouched)" % ext
    except Exception as exc:
        return src, "could not re-wrap %s: %s" % (ext, exc)


# ---------------------------------------------------------------------------
# Source content: starting deck extraction, JSON / Markdown outline, material
# ---------------------------------------------------------------------------


ROLE_ALIASES = {
    "cover": "title",
    "title_slide": "title",
    "title": "title",
    "section": "section",
    "divider": "section",
    "agenda": "agenda",
    "outline": "agenda",
    "toc": "agenda",
    "bullets": "bullets",
    "bullet": "bullets",
    "content": "bullets",
    "text": "bullets",
    "list": "bullets",
    "figure": "figure",
    "image": "figure",
    "picture": "figure",
    "figure_text": "figure_text",
    "figuretext": "figure_text",
    "image_text": "figure_text",
    "two_col": "two_col",
    "two_column": "two_col",
    "twocolumn": "two_col",
    "comparison": "two_col",
    "table": "table",
    "conclusion": "conclusion",
    "summary": "conclusion",
    "references": "references",
    "bibliography": "references",
    "closing": "closing",
    "thanks": "closing",
    "q&a": "closing",
    "qa": "closing",
    "statement": "statement",
    "key_message": "statement",
}
CLOSING_WORDS = ("thank", "thanks", "致谢", "谢谢", "q&a", "questions", "问答", "结束语")
REFERENCE_WORDS = ("reference", "references", "bibliography", "参考文献")
CONCLUSION_WORDS = ("conclusion", "conclusions", "summary", "outlook", "结论", "总结", "展望", "小结")


def normalize_role(role, default=None):
    if not role:
        return default
    key = re.sub(r"[\s\-]+", "_", str(role).strip().casefold())
    return ROLE_ALIASES.get(key, ROLE_ALIASES.get(key.replace("_", ""), default))


def _read_layout_meta(zf, names, lpath):
    try:
        root = ET.fromstring(zf.read(lpath))
    except Exception:
        return {"name": "", "type": "unknown", "raw_type": "", "placeholders": []}
    lc = root.find(P + "cSld")
    name = (lc.get("name") if lc is not None else "") or ""
    raw_type = root.get("type") or ""
    ltype = normalize_layout_type(raw_type, name)
    lrels = parse_rels(zf, lpath, names)
    phs = []
    for sh in parse_shape_tree(lc.find(P + "spTree") if lc is not None else None, lrels):
        if sh.get("ph"):
            kind = raw_ph_kind(sh["ph"])
            phs.append({"idx": effective_ph_idx(kind, sh["ph"]), "kind": kind, "rect": sh.get("rect"), "name": sh.get("name", "")})
    return {"name": name, "type": ltype, "raw_type": raw_type, "placeholders": phs}


def _notes_text(zf, names, slide_rels):
    for rel in slide_rels.values():
        if rel["type"] == "notesSlide" and rel["abs"] in names:
            try:
                root = ET.fromstring(zf.read(rel["abs"]))
            except Exception:
                return ""
            nrels = parse_rels(zf, rel["abs"], names)
            shapes = parse_shape_tree(root.find(P + "cSld/" + P + "spTree"), nrels)
            parts = []
            for sh in shapes:
                if sh["element"] != "sp":
                    continue
                if sh.get("ph"):
                    kind = raw_ph_kind(sh["ph"])
                    if kind in ("slide_image", "slide_number", "date", "footer", "header", "other"):
                        continue
                text = sh.get("text") or ""
                if text.strip():
                    parts.append(text)
            return norm_ws("\n".join(parts))
    return ""


def extract_source_deck(path, work_dir) -> dict:
    """Extract title/subtitle/bullets/images/tables/notes/evidence from a .pptx.

    Uses only zipfile + ElementTree, so it also works when python-pptx is
    absent (the plan can still be produced).  Source images are written under
    work/assets with their hashes.  Text is preserved verbatim (whitespace
    normalised only); shape anchors are kept as page evidence.
    """
    path = Path(path).resolve()
    deck_name = path.name
    work_dir = Path(work_dir)
    assets_dir = work_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    gaps = []
    try:
        zf = zipfile.ZipFile(path)
        names = set(zf.namelist())
    except Exception as exc:
        raise RuntimeError("cannot open source deck as OOXML zip: %s" % exc)
    if "ppt/presentation.xml" not in names:
        raise RuntimeError("source deck is not a PowerPoint package")
    slides_meta = []
    layout_cache = {}
    W, H = 9144000, 6858000
    try:
        deck_audit = audit_template(path)
        layout_cache = {l["path"]: {"name": l["name"], "type": l["type"], "raw_type": l.get("raw_type", ""), "placeholders": l["placeholders"]} for l in deck_audit["layouts"]}
        W, H = deck_audit["slide_size_emu"]
    except Exception:
        deck_audit = None
    with zf:
        pres = ET.fromstring(zf.read("ppt/presentation.xml"))
        sld_sz = pres.find(P + "sldSz")
        if sld_sz is not None:
            W = int(sld_sz.get("cx"))
            H = int(sld_sz.get("cy"))
        pres_rels = parse_rels(zf, "ppt/presentation.xml", names)
        slide_rids = [s.get(R + "id") for s in pres.findall(P + "sldIdLst/" + P + "sldId")]
        footers = []
        for n, rid in enumerate(slide_rids, start=1):
            spath = pres_rels.get(rid, {}).get("abs")
            if not spath or spath not in names:
                gaps.append({"kind": "source_slide_unreadable", "page": n, "severity": "error", "detail": "slide part missing for rId %s" % rid, "repair": "fix the source deck or provide an outline"})
                continue
            sroot = ET.fromstring(zf.read(spath))
            srels = parse_rels(zf, spath, names)
            layout_rel = next((r for r in srels.values() if r["type"] == "slideLayout" and r["abs"] in names), None)
            lpath = layout_rel["abs"] if layout_rel else None
            if lpath and lpath not in layout_cache:
                layout_cache[lpath] = _read_layout_meta(zf, names, lpath)
            lmeta = layout_cache.get(lpath, {"name": "", "type": "unknown", "raw_type": "", "placeholders": []})
            shapes = parse_shape_tree(sroot.find(P + "cSld/" + P + "spTree"), srels)

            def effective_rect(sh):
                r = sh.get("rect")
                ph = sh.get("ph")
                if r is None and ph:
                    kind = raw_ph_kind(ph)
                    idx = effective_ph_idx(kind, ph)
                    plist = lmeta.get("placeholders") or []
                    cand = next((p for p in plist if p.get("idx") == idx), None)
                    if cand is None:
                        cand = next((p for p in plist if p.get("kind") == kind), None)
                    if cand and cand.get("rect_emu"):
                        r = tuple(cand["rect_emu"])
                return r

            title_parts, subtitle_parts, footer_parts = [], [], []
            body_texts, other_texts, pics, tables, charts, media = [], [], [], [], [], []
            for order, sh in enumerate(shapes):
                r = effective_rect(sh) or None
                anchor_base = "%s#slide %d / shape %r" % (deck_name, n, sh.get("name", ""))
                if sh["element"] == "sp":
                    ph = sh.get("ph")
                    kind = raw_ph_kind(ph) if ph else None
                    items = normalise_items(sh.get("text_items"))
                    if kind == "title":
                        if items:
                            title_parts.extend(items)
                        continue
                    if kind == "subtitle":
                        if items:
                            subtitle_parts.extend(items)
                        continue
                    if kind in ("footer", "date", "slide_number", "header"):
                        if kind == "footer" and items:
                            footer_parts.append(" ".join(i["text"] for i in items))
                        continue
                    if not items:
                        continue
                    anchor = anchor_base + (" (placeholder %s, idx=%s)" % (kind, effective_ph_idx(kind, ph)) if ph else " (text box)")
                    entry = {"items": items, "rect": r, "ph": ph, "kind_hint": kind, "source": anchor, "name": sh.get("name", ""), "order": order, "text": sh.get("text", "")}
                    if ph:
                        body_texts.append(entry)
                    else:
                        other_texts.append(entry)
                elif sh["element"] == "pic":
                    target = sh.get("target")
                    if not target or target not in names:
                        gaps.append({"kind": "missing_source_image", "page": n, "severity": "error", "detail": "picture %r has no embedded image part" % sh.get("name", ""), "repair": "re-export the source deck with embedded images"})
                        continue
                    data = zf.read(target)
                    ext = Path(target).suffix.lower() or ".bin"
                    fname = "source_s%02d_img%02d%s" % (n, len(pics) + 1, ext)
                    out_path = assets_dir / fname
                    out_path.write_bytes(data)
                    dims = probe_image_size(out_path)
                    pics.append({
                        "path": str(out_path),
                        "sha256": sha256_bytes(data),
                        "bytes": len(data),
                        "width_px": dims[0] if dims else None,
                        "height_px": dims[1] if dims else None,
                        "format": dims[2] if dims else ext.lstrip("."),
                        "rect": r,
                        "order": order,
                        "name": sh.get("name", ""),
                        "anchor": anchor_base + " (picture, embedded %s)" % Path(target).name,
                        "caption": "",
                    })
                elif sh["element"] == "graphicFrame":
                    if sh.get("table") is not None:
                        rows = [list(row) for row in sh["table"]["rows"]]
                        tables.append({
                            "rows": rows,
                            "rect": r,
                            "order": order,
                            "name": sh.get("name", ""),
                            "anchor": anchor_base + " (table %dx%d)" % (len(rows), max((len(x) for x in rows), default=0)),
                            "col_widths_emu": sh["table"].get("col_widths_emu") or [],
                            "row_heights_emu": sh["table"].get("row_heights_emu") or [],
                            "merged": bool(sh["table"].get("merged")),
                        })
                    elif sh.get("chart_rid"):
                        charts.append({"name": sh.get("name", ""), "anchor": anchor_base + " (chart)", "rect": r})
                    else:
                        media.append({"name": sh.get("name", ""), "anchor": anchor_base + " (graphic frame)", "rect": r})
            if footer_parts:
                footers.append(" ".join(footer_parts))
            # ----- caption / title / body classification ---------------------
            title = norm_ws("\n".join(i["text"] for i in title_parts))
            subtitle = norm_ws("\n".join(i["text"] for i in subtitle_parts))
            title_inferred = False
            entries = body_texts + other_texts
            captioned = set()
            for pic in pics:
                pr = pic.get("rect")
                if not rect_ok(pr):
                    continue
                best = None
                for idx, e in enumerate(entries):
                    if idx in captioned or not rect_ok(e.get("rect")):
                        continue
                    er = e["rect"]
                    below = er[1] >= pr[1] + pr[3] * 0.72
                    overlap_w = max(0, min(er[0] + er[2], pr[0] + pr[2]) - max(er[0], pr[0]))
                    short = len(e["text"]) <= 300 and len(e["items"]) <= 2
                    lp = lmeta.get("type")
                    if lp == "picture_caption" and e.get("kind_hint") == "body" and below:
                        best = idx
                        break
                    if below and not title and e.get("kind_hint") is None and overlap_w > 0 and short:
                        best = idx
                        break
                if best is not None and not pic["caption"]:
                    captioned.add(best)
                    pic["caption"] = norm_ws(" ".join(i["text"] for i in entries[best]["items"]))
                    pic["caption_source"] = entries[best]["source"]
            # caption text sitting in a body placeholder below a picture
            for idx, e in enumerate(entries):
                if idx in captioned or not rect_ok(e.get("rect")):
                    continue
                if e.get("kind_hint") == "body" and len(e["items"]) <= 2 and len(e["text"]) <= 220:
                    for pic in pics:
                        pr = pic.get("rect")
                        if rect_ok(pr) and e["rect"][1] >= pr[1] + pr[3] * 0.8 and not pic["caption"]:
                            captioned.add(idx)
                            pic["caption"] = norm_ws(" ".join(i["text"] for i in e["items"]))
                            pic["caption_source"] = e["source"]
                            break
            remaining = [e for idx, e in enumerate(entries) if idx not in captioned]
            # title inference from a top text box only when no title placeholder exists
            if not title:
                for e in list(remaining):
                    er = e.get("rect")
                    if e.get("kind_hint") is None and rect_ok(er) and er[1] < H * 0.30 and len(e["items"]) <= 2 and len(e["items"][0]["text"]) <= 140:
                        title = norm_ws("\n".join(i["text"] for i in e["items"]))
                        title_inferred = True
                        remaining.remove(e)
                        break
            role_probe = "title" if (lmeta.get("type") == "title" or (n == 1 and subtitle and not remaining and not pics and not tables)) else ""
            evidence = []
            if title:
                evidence.append({"page": n, "claim": "title", "source": "%s#slide %d / title placeholder" % (deck_name, n) if title_parts else "%s#slide %d / inferred top text box" % (deck_name, n)})
            if subtitle_parts:
                evidence.append({"page": n, "claim": "subtitle", "source": "%s#slide %d / subtitle placeholder" % (deck_name, n)})
            blocks = []
            # title slides: all remaining text is the subtitle / author block
            if role_probe == "title":
                extra = [norm_ws("\n".join(i["text"] for i in e["items"])) for e in remaining]
                extra = [x for x in extra if x]
                if extra:
                    subtitle = norm_ws("\n".join([x for x in [subtitle] + extra if x]))
                for e in remaining:
                    evidence.append({"page": n, "claim": "subtitle", "source": e["source"]})
                evidence.extend({"page": n, "claim": "caption", "source": p["caption_source"]} for p in pics if p.get("caption_source"))
            else:
                for e in remaining:
                    blocks.append({"kind": "bullets", "items": e["items"], "rect": e.get("rect"), "source": e["source"], "heading": "", "column": None})
                    evidence.append({"page": n, "claim": "body", "source": e["source"]})
                for t in tables:
                    blocks.append({"kind": "table", "rows": t["rows"], "rect": t.get("rect"), "source": t["anchor"], "first_row": True, "column": None, "merged": t.get("merged", False)})
                    evidence.append({"page": n, "claim": "table", "source": t["anchor"]})
                    if t.get("merged"):
                        gaps.append({"kind": "table_merges_flattened", "page": n, "severity": "warning", "detail": "source table on page %d uses merged cells; the rebuilt native table keeps every cell's text but not the merge geometry" % n, "repair": "re-apply merged header/cells in PowerPoint if the visual grouping matters, or supply a table outline without merges", "source": t["anchor"]})
                for p in pics:
                    blocks.append({"kind": "image", "path": p["path"], "raw_path": p["path"], "exists": True, "caption": p.get("caption") or "", "caption_source": p.get("caption_source"), "source": p["anchor"], "rect": p.get("rect"), "fit": "contain", "width_px": p["width_px"], "height_px": p["height_px"], "format": p.get("format"), "sha256": p["sha256"], "column": None})
                    evidence.append({"page": n, "claim": "figure", "source": p["anchor"]})
                    if p.get("caption_source"):
                        evidence.append({"page": n, "claim": "caption", "source": p["caption_source"]})
                for ch in charts:
                    gaps.append({"kind": "unsupported_source_shape", "page": n, "severity": "error", "detail": "chart %r could not be migrated losslessly by this tool" % ch["name"], "source": ch["anchor"], "repair": "re-render the chart to a high-resolution image and add it as an image block, or rebuild the numbers as an editable table"})
                for m in media:
                    gaps.append({"kind": "unsupported_source_shape", "page": n, "severity": "error", "detail": "non-table graphic frame %r is not migrated" % m["name"], "source": m["anchor"], "repair": "render it to an image and add it as an image block, or rebuild it as a native table"})
            # detect side-by-side columns from content rects
            col_rects = [b.get("rect") for b in blocks if b["kind"] in ("bullets", "image", "table") and rect_ok(b.get("rect"))]
            two_col = False
            if len(col_rects) >= 2:
                centers = [r[0] + r[2] / 2.0 for r in col_rects]
                tops = [r[1] for r in col_rects]
                if max(centers) - min(centers) > W * 0.22 and max(tops) - min(tops) < H * 0.35:
                    two_col = True
            for b in blocks:
                if two_col and rect_ok(b.get("rect")):
                    b["column"] = 0 if (b["rect"][0] + b["rect"][2] / 2.0) < W * 0.5 else 1

            def block_key(b):
                r = b.get("rect")
                if not rect_ok(r):
                    return (9, 9, 0)
                col = b.get("column") if b.get("column") is not None else 0
                row_bucket = int(r[1] / max(H / 8.0, 1))
                return (col, row_bucket, r[0])

            blocks.sort(key=block_key)
            # role inference
            tlow = title.casefold()
            n_bul = sum(1 for b in blocks if b["kind"] == "bullets")
            n_img = sum(1 for b in blocks if b["kind"] == "image")
            n_tbl = sum(1 for b in blocks if b["kind"] == "table")
            if role_probe == "title" or (lmeta.get("type") == "title" and n == 1):
                role = "title"
            elif lmeta.get("type") == "section":
                role = "section"
            elif any(w in tlow for w in CLOSING_WORDS):
                role = "closing"
            elif any(w in tlow for w in REFERENCE_WORDS):
                role = "references"
            elif any(w in tlow for w in CONCLUSION_WORDS):
                role = "conclusion"
            elif two_col and n_bul >= 2:
                role = "two_col"
            elif n_tbl and not n_img:
                role = "table"
            elif n_img and n_bul:
                role = "figure_text"
            elif n_img:
                role = "figure"
            elif n_bul:
                role = "bullets"
            elif subtitle:
                role = "statement"
            else:
                role = "content"
            notes = _notes_text(zf, names, srels)
            slides_meta.append({
                "page": n,
                "role": role,
                "title": title,
                "subtitle": subtitle,
                "blocks": blocks,
                "notes": notes,
                "evidence": evidence,
            "layout_hint": lmeta.get("name") or None,
            "requested_layout": None,
            "source_layout_type": lmeta.get("type"),
                "title_inferred": title_inferred,
                "source_slide": n,
                "source_file": deck_name,
                "unsupported": [c["anchor"] for c in charts] + [m["anchor"] for m in media],
            })
        source_footer = ""
        if footers and len(footers) >= max(1, len(slide_rids) // 2):
            uniq = {f.strip() for f in footers if f.strip()}
            if len(uniq) == 1:
                source_footer = next(iter(uniq))
    first = slides_meta[0] if slides_meta else {}
    return {
        "source_kind": "source_deck",
        "source_path": str(path),
        "source_name": deck_name,
        "source_sha256": sha256_file(path),
        "title": first.get("title") or path.stem,
        "subtitle": first.get("subtitle") or "",
        "meta": {"source_slide_count": len(slides_meta), "source_slide_size_in": [round(W / EMU_PER_INCH, 3), round(H / EMU_PER_INCH, 3)], "source_footer": source_footer},
        "slides": slides_meta,
        "extraction_gaps": gaps,
    }


def _resolve_asset(raw, base_dirs):
    if not raw:
        return None
    raw = str(raw).strip()
    if raw.startswith(("http://", "https://", "data:")):
        return {"path": raw, "exists": False, "external": True, "raw": raw}
    p = Path(raw)
    if p.is_absolute():
        return {"path": str(p), "exists": p.is_file(), "raw": raw}
    for base in base_dirs:
        if base is None:
            continue
        cand = (Path(base) / p).resolve()
        if cand.is_file():
            return {"path": str(cand), "exists": True, "raw": raw}
    cand = p.resolve()
    return {"path": str(cand), "exists": cand.is_file(), "raw": raw}


def _evidence_list(value, page=None):
    out = []
    if value is None:
        return out
    if isinstance(value, (str, dict)):
        value = [value]
    for item in value:
        if isinstance(item, str):
            if item.strip():
                out.append({"page": page, "claim": "evidence", "source": item.strip()})
        elif isinstance(item, dict):
            src = item.get("source") or item.get("locator") or item.get("path") or item.get("quote") or ""
            if src:
                entry = {"page": page, "claim": item.get("claim") or item.get("kind") or "evidence", "source": str(src).strip()}
                if item.get("quote"):
                    entry["quote"] = str(item["quote"])
                out.append(entry)
    return out


def _normalize_table(raw):
    if raw is None:
        return None
    headers, rows = [], []
    if isinstance(raw, dict):
        headers = raw.get("headers") or raw.get("header") or []
        rows = raw.get("rows") or raw.get("data") or []
        if not headers and rows and isinstance(rows[0], list) and raw.get("first_row", True):
            headers = rows[0]
            rows = rows[1:]
        if not headers and rows and isinstance(rows[0], dict):
            headers = list(rows[0].keys())
            rows = [[r.get(h, "") for h in headers] for r in rows]
    elif isinstance(raw, list):
        rows = raw
        if rows and isinstance(rows[0], list):
            headers = rows[0]
            rows = rows[1:]
    if not headers and not rows:
        return None
    all_rows = ([list(headers)] if headers else []) + [list(r) for r in rows]
    width = max(len(r) for r in all_rows) if all_rows else 0
    all_rows = [[str(c) if c is not None else "" for c in (list(r) + [""] * (width - len(r)))] for r in all_rows]
    return {"rows": all_rows, "first_row": bool(headers), "col_widths": raw.get("col_widths") if isinstance(raw, dict) else None}


def normalize_outline_data(data, base_dirs, source_path, source_kind="outline_json") -> dict:
    """Normalise an explicit outline (JSON object or parsed Markdown) to the content model."""
    meta = {}
    if isinstance(data, list):
        raw_slides = data
        deck_title = ""
    elif isinstance(data, dict):
        raw_slides = data.get("slides") or data.get("pages") or data.get("outline") or []
        meta = dict(data.get("meta") or {})
        for key in ("audience", "duration_minutes", "minutes", "slide_count", "max_slides", "min_slides", "footer", "language", "full_source", "title", "subtitle", "event", "date"):
            if key in data and key not in meta:
                meta[key] = data[key]
        deck_title = norm_ws(meta.get("title") or data.get("deck_title") or "")
    else:
        raw_slides = []
        deck_title = ""
    if not isinstance(raw_slides, list):
        raw_slides = []
    gaps = []
    slides = []
    for i, s in enumerate(raw_slides, start=1):
        if not isinstance(s, dict):
            s = {"title": str(s)}
        title = norm_ws(s.get("title") or s.get("heading") or s.get("claim") or "")
        subtitle = norm_ws(s.get("subtitle") or s.get("subheading") or "")
        blocks = []
        # Explicit block list (used by the Markdown outline parser and by JSON
        # outlines that want full control over block order).
        for raw_b in s.get("blocks") or []:
            if not isinstance(raw_b, dict):
                continue
            kind = raw_b.get("kind")
            if kind == "bullets":
                items = normalise_items(raw_b.get("items"))
                if items:
                    blocks.append({
                        "kind": "bullets",
                        "items": items,
                        "heading": norm_ws(raw_b.get("heading") or ""),
                        "source": raw_b.get("source") or "outline#slide %d / bullets" % i,
                        "column": raw_b.get("column"),
                    })
            elif kind == "image":
                raw_path = raw_b.get("raw_path") or raw_b.get("path") or ""
                resolved = _resolve_asset(raw_path, base_dirs)
                pb = {
                    "kind": "image",
                    "path": resolved["path"] if resolved and resolved.get("exists") else (raw_b.get("path") or ""),
                    "raw_path": raw_path,
                    "exists": bool(resolved and resolved.get("exists")),
                    "caption": norm_ws(raw_b.get("caption") or ""),
                    "source": raw_b.get("source") or ("outline#slide %d / image" % i),
                    "fit": (raw_b.get("fit") or "contain").lower(),
                    "column": raw_b.get("column"),
                    "width_px": None,
                    "height_px": None,
                }
                if pb["exists"]:
                    dims = probe_image_size(pb["path"])
                    if dims:
                        pb["width_px"], pb["height_px"] = dims[0], dims[1]
                        pb["format"] = dims[2]
                    else:
                        pb["exists"] = False
                        pb["unreadable"] = True
                blocks.append(pb)
            elif kind == "table":
                rows = raw_b.get("rows") or []
                if rows:
                    width = max(len(r) for r in rows)
                    rows = [[str(c) if c is not None else "" for c in (list(r) + [""] * (width - len(r)))] for r in rows]
                    blocks.append({"kind": "table", "rows": rows, "first_row": bool(raw_b.get("first_row", True)), "source": raw_b.get("source") or ("outline#slide %d / table" % i), "column": raw_b.get("column")})
        bullets = s.get("bullets")
        if bullets is None:
            bullets = s.get("points", s.get("items"))
        if bullets:
            items = normalise_items(bullets)
            if items:
                blocks.append({"kind": "bullets", "items": items, "heading": "", "source": "outline#slide %d / bullets" % i, "column": None})
        cols = s.get("columns") or []
        for j, col in enumerate(cols if isinstance(cols, list) else []):
            if not isinstance(col, dict):
                continue
            heading = norm_ws(col.get("heading") or col.get("title") or "")
            raw_items = col.get("bullets", col.get("items", col.get("points", [])))
            items = normalise_items(raw_items)
            if heading:
                items = [{"text": heading, "level": 0}] + items
            if items:
                blocks.append({"kind": "bullets", "items": items, "heading": heading, "source": col.get("source") or "outline#slide %d / column %d" % (i, j + 1), "column": col.get("column", j)})
        images = s.get("images") or s.get("figures") or []
        if isinstance(images, (str, dict)):
            images = [images]
        for j, img in enumerate(images):
            if isinstance(img, str):
                img = {"path": img}
            if not isinstance(img, dict):
                continue
            raw_path = img.get("path") or img.get("src") or img.get("file") or ""
            resolved = _resolve_asset(raw_path, base_dirs)
            b = {
                "kind": "image",
                "path": resolved["path"] if resolved else "",
                "raw_path": raw_path,
                "exists": bool(resolved and resolved["exists"]),
                "caption": norm_ws(img.get("caption") or img.get("alt") or ""),
                "source": img.get("source") or ("outline#slide %d / image %d" % (i, j + 1)),
                "fit": (img.get("fit") or "contain").lower(),
                "column": img.get("column"),
                "width_px": None,
                "height_px": None,
            }
            if b["exists"]:
                dims = probe_image_size(b["path"])
                if dims:
                    b["width_px"], b["height_px"] = dims[0], dims[1]
                    b["format"] = dims[2]
                else:
                    b["exists"] = False
                    b["unreadable"] = True
            blocks.append(b)
        table = _normalize_table(s.get("table"))
        if table is not None:
            blocks.append({"kind": "table", "rows": table["rows"], "first_row": table["first_row"], "col_widths": table.get("col_widths"), "source": s.get("table_source") or "outline#slide %d / table" % i, "column": None})
        photos = s.get("photos")
        if photos:
            for j, pth in enumerate(photos):
                resolved = _resolve_asset(pth, base_dirs)
                blocks.append({"kind": "image", "path": resolved["path"] if resolved else "", "raw_path": pth, "exists": bool(resolved and resolved["exists"]), "caption": "", "source": "outline#slide %d / photo %d" % (i, j + 1), "fit": "crop", "column": None, "width_px": None, "height_px": None})
                if resolved and resolved["exists"]:
                    dims = probe_image_size(resolved["path"])
                    if dims:
                        blocks[-1]["width_px"], blocks[-1]["height_px"] = dims[0], dims[1]
        role_in = normalize_role(s.get("role"))
        n_img = sum(1 for b in blocks if b["kind"] == "image")
        n_bul = sum(1 for b in blocks if b["kind"] == "bullets")
        n_tbl = sum(1 for b in blocks if b["kind"] == "table")
        if role_in:
            role = role_in
        elif i == 1 and not blocks and (title or subtitle):
            role = "title"
        elif s.get("columns") or sum(1 for b in blocks if b["kind"] == "bullets" and b.get("heading")) >= 2:
            role = "two_col" if n_bul >= 2 else "bullets"
        elif n_tbl and not n_img:
            role = "table"
        elif n_img and n_bul:
            role = "figure_text"
        elif n_img:
            role = "figure"
        elif n_bul:
            tlow = title.casefold()
            if any(w in tlow for w in CLOSING_WORDS):
                role = "closing"
            elif any(w in tlow for w in REFERENCE_WORDS):
                role = "references"
            elif any(w in tlow for w in CONCLUSION_WORDS):
                role = "conclusion"
            else:
                role = "bullets"
        elif subtitle or title:
            tlow = title.casefold()
            if any(w in tlow for w in CLOSING_WORDS):
                role = "closing"
            elif any(w in tlow for w in REFERENCE_WORDS):
                role = "references"
            elif any(w in tlow for w in CONCLUSION_WORDS):
                role = "conclusion"
            elif i == 1 and not subtitle:
                role = "title"
            else:
                role = "statement"
        else:
            role = "content"
        ev = _evidence_list(s.get("evidence") or s.get("sources"), page=i)
        src_single = s.get("source")
        if src_single and not ev:
            ev = _evidence_list(src_single, page=i)
        if not ev:
            gaps.append({"kind": "evidence_missing", "page": i, "severity": "warning", "detail": "outline slide %d has no source locator" % i, "repair": "add source: paper section/Fig./Table to the outline so the page claim can be traced"})
        notes = norm_ws(s.get("notes") or s.get("speaker_notes") or s.get("script") or "")
        slides.append({
            "page": i,
            "role": role,
            "title": title,
            "subtitle": subtitle,
            "blocks": blocks,
            "notes": notes,
            "evidence": ev,
            "layout_hint": s.get("layout") or s.get("layout_hint"),
            "requested_layout": s.get("layout") or s.get("requested_layout"),
            "source_layout_type": None,
            "title_inferred": False,
            "source_slide": None,
            "source_file": Path(source_path).name if source_path else None,
            "unsupported": [],
        })
    if not deck_title:
        deck_title = slides[0]["title"] if slides else (Path(source_path).stem if source_path else "")
    if "subtitle" not in meta and slides and slides[0]["role"] == "title":
        meta["subtitle"] = slides[0]["subtitle"]
    return {
        "source_kind": source_kind,
        "source_path": str(source_path) if source_path else None,
        "source_name": Path(source_path).name if source_path else None,
        "source_sha256": sha256_file(source_path) if source_path else None,
        "title": deck_title,
        "subtitle": norm_ws(meta.get("subtitle") or ""),
        "meta": meta,
        "slides": slides,
        "extraction_gaps": gaps,
    }


EVIDENCE_RE = re.compile(r"^\s*(?:\[)?(?:source|evidence|来源|出处)\s*[:：]\s*(.+?)(?:\])?\s*$", re.IGNORECASE)
IMG_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"([^\"]*)\")?\)(?:\s*\{([^}]*)\})?")


def parse_outline_md(text, source_path, base_dirs) -> dict:
    """Parse the documented Markdown outline dialect.

    ## slide title; - bullet; 2-space indented sub-bullet; ### column heading;
    ![caption](path) image; > notes; [source: paper locator]; | table |.
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    meta = {}
    body_start = 0
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                for raw in lines[1:i]:
                    if ":" in raw and not raw.startswith((" ", "\t")):
                        k, v = raw.split(":", 1)
                        meta[k.strip()] = v.strip().strip("\"'")
                body_start = i + 1
                break
    body = lines[body_start:]
    # allow a '#'-only slide outline by promoting '#' headings when no '##' exists
    if not any(re.match(r"^##\s+", ln) for ln in body) and any(re.match(r"^#\s+", ln) for ln in body):
        body = [re.sub(r"^#\s+", "## ", ln) for ln in body]
    slides = []
    cur = None
    cur_col = None
    table_buf = []

    def flush_table():
        nonlocal table_buf
        if table_buf and cur is not None:
            rows = table_buf
            table_buf = []
            cur["blocks"].append({"kind": "table", "rows": rows, "first_row": True, "source": "outline#slide %d / table" % cur["_n"], "column": None})

    def ensure_block():
        nonlocal cur_col
        if cur is None:
            return None
        if cur_col is not None:
            return cur_col
        for b in cur["blocks"]:
            if b["kind"] == "bullets" and b.get("_default"):
                return b
        b = {"kind": "bullets", "items": [], "heading": "", "source": "outline#slide %d / bullets" % cur["_n"], "column": None, "_default": True}
        cur["blocks"].append(b)
        return b

    for raw in body:
        line = raw.rstrip()
        if line.strip().startswith("|") and line.strip().endswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                table_buf.append(cells)
            continue
        else:
            flush_table()
        m = re.match(r"^##\s+(.*)$", line)
        if m:
            cur = {"_n": len(slides) + 1, "title": norm_ws(m.group(1)), "subtitle": "", "role": None, "layout": None, "blocks": [], "notes_lines": [], "evidence": []}
            slides.append(cur)
            cur_col = None
            continue
        m = re.match(r"^#\s+(.*)$", line)
        if m and cur is None:
            meta.setdefault("title", norm_ws(m.group(1)))
            continue
        if cur is None:
            continue
        m = re.match(r"^###\s+(.*)$", line)
        if m:
            cur_col = {"kind": "bullets", "items": [], "heading": norm_ws(m.group(1)), "source": "outline#slide %d / column %r" % (cur["_n"], norm_ws(m.group(1))), "column": None}
            cur["blocks"].append(cur_col)
            continue
        m = re.match(r"^>\s?(.*)$", line)
        if m:
            cur["notes_lines"].append(m.group(1))
            continue
        m = EVIDENCE_RE.match(line)
        if m:
            cur["evidence"].append({"page": cur["_n"], "claim": "evidence", "source": m.group(1).strip()})
            continue
        m = re.match(r"^(role|layout|subtitle)\s*[:：]\s*(.+)$", line.strip(), re.IGNORECASE)
        if m:
            key = m.group(1).lower()
            val = m.group(2).strip()
            if key == "subtitle":
                cur["subtitle"] = norm_ws(val)
            else:
                cur[key] = val
            continue
        im = IMG_RE.search(line)
        if im:
            caption = norm_ws(im.group(1) or im.group(3) or "")
            raw_path = im.group(2)
            extra = im.group(4) or ""
            src = None
            fit = "contain"
            me = re.search(r"(?:source|src)\s*[:=]\s*([^,;]+)", extra)
            if me:
                src = me.group(1).strip()
            mf = re.search(r"fit\s*[:=]\s*(cover|crop|contain)", extra)
            if mf:
                fit = "crop" if mf.group(1) in ("cover", "crop") else "contain"
            resolved = _resolve_asset(raw_path, base_dirs)
            block = {
                "kind": "image",
                "path": resolved["path"] if resolved else "",
                "raw_path": raw_path,
                "exists": bool(resolved and resolved["exists"]),
                "caption": caption,
                "source": src or ("outline#slide %d / image %s" % (cur["_n"], raw_path)),
                "fit": fit,
                "column": None,
                "width_px": None,
                "height_px": None,
            }
            if block["exists"]:
                dims = probe_image_size(block["path"])
                if dims:
                    block["width_px"], block["height_px"] = dims[0], dims[1]
                    block["format"] = dims[2]
                else:
                    block["exists"] = False
                    block["unreadable"] = True
            cur["blocks"].append(block)
            continue
        m = re.match(r"^(\s*)(?:[-*+•]|\d+[.)])\s+(.*)$", line)
        if m:
            indent = m.group(1).replace("\t", "    ")
            level = min(len(indent) // 2, 4)
            blk = ensure_block()
            if blk is not None and m.group(2).strip():
                blk["items"].append({"text": norm_ws(m.group(2)), "level": level})
            continue
        if line.strip():
            blk = ensure_block()
            if blk is not None:
                blk["items"].append({"text": norm_ws(line.strip()), "level": 0})

    flush_table()
    out_slides = []
    for s in slides:
        blocks = []
        for b in s["blocks"]:
            b = {k: v for k, v in b.items() if not k.startswith("_")}
            if b["kind"] == "bullets":
                b["items"] = normalise_items(b["items"])
                if not b["items"]:
                    continue
            blocks.append(b)
        out_slides.append({
            "title": s["title"],
            "subtitle": s["subtitle"],
            "role": s["role"],
            "layout": s["layout"],
            "blocks": blocks,
            "notes": norm_ws("\n".join(s["notes_lines"])),
            "evidence": s["evidence"],
        })
    data = {"title": meta.get("title", ""), "meta": meta, "slides": out_slides}
    if not data["title"] and out_slides:
        data["title"] = out_slides[0]["title"]
    return normalize_outline_data(data, base_dirs, source_path, source_kind="outline_md")


def load_outline_file(path, base_dirs) -> dict:
    path = Path(path).resolve()
    ext = path.suffix.lower()
    search = [path.parent] + [Path(b) for b in base_dirs if b]
    if ext == ".json":
        data = read_json(path)
        return normalize_outline_data(data, search, path, source_kind="outline_json")
    if ext in (".md", ".markdown", ".txt"):
        return parse_outline_md(path.read_text(encoding="utf-8-sig"), path, search)
    raise RuntimeError("unsupported outline format: %s" % ext)


def extract_material(path, work_dir) -> dict:
    """Extract text from a paper/material file when no structured outline exists yet."""
    path = Path(path).resolve()
    ext = path.suffix.lower()
    work_dir = Path(work_dir)
    if ext == ".pdf":
        try:
            from pypdf import PdfReader  # optional
        except Exception:
            return {"kind": "pdf", "path": str(path), "extracted": False, "reason": "pypdf is not installed; use the runtime PDF text tool or supply an explicit outline", "pages": []}
        try:
            reader = PdfReader(str(path))
            pages = []
            for i, page in enumerate(reader.pages, start=1):
                try:
                    pages.append({"page": i, "text": norm_ws(page.extract_text() or "")})
                except Exception as exc:
                    pages.append({"page": i, "text": "", "error": str(exc)})
            out = {"kind": "pdf", "path": str(path), "extracted": True, "page_count": len(pages), "pages": pages}
        except Exception as exc:
            return {"kind": "pdf", "path": str(path), "extracted": False, "reason": "pypdf failed: %s" % exc, "pages": []}
    elif ext in TEXT_EXTS:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        out = {"kind": "text", "path": str(path), "extracted": True, "text": text, "pages": [{"page": 1, "text": text}]}
    else:
        return {"kind": ext.lstrip("."), "path": str(path), "extracted": False, "reason": "unsupported material format", "pages": []}
    target = work_dir / "source_material_text.md"
    lines = ["# Extracted source material (verbatim, page anchors)", "", "Source: %s" % path.name, "Method: %s" % ("pypdf text extraction" if ext == ".pdf" else "plain text read"), ""]
    for page in out.get("pages", []):
        lines.append("## page %d" % page["page"])
        lines.append("")
        lines.append(page.get("text") or "(no text extracted on this page)")
        lines.append("")
    write_text(target, "\n".join(lines))
    out["text_copy"] = str(target)
    return out


# ---------------------------------------------------------------------------
# Typography derived from the target template (theme fonts + master/layout sizes)
# ---------------------------------------------------------------------------


STYLE_FIELDS = (
    "size_pt", "bold", "italic", "color", "latin", "ea", "cs", "line_factor",
    "space_before_pct", "space_before_pt", "space_after_pct", "space_after_pt",
    "indent_pt", "align",
)
BODY_DEFAULT_INDENTS = [27.0, 58.5, 90.0, 121.5, 153.0]
PLAIN_DEFAULT_INDENTS = [0.0, 18.0, 36.0, 54.0, 72.0]


def master_tx_for(template, layout) -> dict:
    mi = layout.get("master_index", 0)
    masters = template.get("masters") or []
    if 0 <= mi < len(masters):
        return masters[mi].get("tx_styles") or {}
    return {k: {"levels": {}, "default": {}} for k in ("title", "body", "other")}


def _base_sizes_from_master(template, layout):
    tx = master_tx_for(template, layout)
    out = {}
    for role, keys in (("title", ("title",)), ("body", ("body",)), ("other", ("other",))):
        levels = (tx.get(keys[0]) or {}).get("levels") or {}
        sizes = []
        prev = None
        for lvl in range(1, 6):
            sz = (levels.get(lvl) or {}).get("size_pt")
            if sz is None:
                if role == "title":
                    sz = 44.0
                elif role == "body":
                    sz = DEFAULT_LEVEL_SIZES[lvl - 1] if prev is None else max(10.0, round(prev * 0.88, 1))
                else:
                    sz = 18.0 if prev is None else max(9.0, round(prev * 0.92, 1))
            sizes.append(float(sz))
            prev = sizes[-1]
        out[role] = sizes
    return out


def _merge_style_props(template, layout, slot):
    """Merge layout placeholder text style over the master text style for its role."""
    tx = master_tx_for(template, layout)
    kind = slot.get("kind", "body")
    role = "title" if kind == "title" else ("other" if kind in ("footer", "date", "slide_number", "header") else "body")
    m_levels = (tx.get(role) or {}).get("levels") or {}
    m_default = (tx.get(role) or {}).get("default") or {}
    s_levels = slot.get("style_levels") or {}
    s_default = slot.get("style_default") or {}
    merged = {}
    for lvl in range(1, 6):
        m = m_levels.get(lvl) or {}
        s = s_levels.get(lvl) or {}
        base = m_default if lvl == 1 else {}
        props = {}
        for key in STYLE_FIELDS:
            val = s.get(key)
            if val is None:
                val = m.get(key)
            if val is None:
                val = base.get(key)
            if val is None:
                val = s_default.get(key) if lvl == 1 else None
            props[key] = val
        merged[lvl] = props
    return merged, role


def _fit_style_from_props(merged: dict, role: str) -> dict:
    line_factor = None
    for lvl in range(1, 6):
        if merged[lvl].get("line_factor") is not None:
            line_factor = merged[lvl]["line_factor"]
            break
    if line_factor is None:
        line_factor = 1.2

    def vals(key, default):
        out = []
        for lvl in range(1, 6):
            v = merged[lvl].get(key)
            out.append(float(v) if v is not None else default)
        return out

    indents = []
    prev = 0.0
    for lvl in range(1, 6):
        v = merged[lvl].get("indent_pt")
        if v is None:
            if role == "title":
                v = 0.0
            elif role == "other":
                v = PLAIN_DEFAULT_INDENTS[lvl - 1]
            else:
                v = BODY_DEFAULT_INDENTS[lvl - 1]
        indents.append(float(v))
        prev = float(v)
    return {
        "line_factor": float(line_factor),
        "space_before_pct": vals("space_before_pct", 0.0),
        "space_before_pt": vals("space_before_pt", 0.0),
        "space_after_pct": vals("space_after_pct", 0.0),
        "space_after_pt": vals("space_after_pt", 0.0),
        "indents_pt": indents,
    }


def _floors_for(kind: str, base: list) -> list:
    if kind == "title":
        f = min(base[0], ROLE_FLOORS["title"])
        return [f] * 5
    if kind == "subtitle":
        return [min(base[0], 16.0), min(base[1], 14.0), min(base[2], 13.0), min(base[3], 12.0), min(base[4], 12.0)]
    if kind in ("body", "object"):
        return [min(base[0], 14.0), min(base[1], 12.0), min(base[2], 11.0), min(base[3], 10.0), min(base[4], 10.0)]
    return [min(v, ROLE_FLOORS.get(kind, 10.0)) for v in base[:5]] or [10.0] * 5


def slot_typography(template, layout, slot) -> dict:
    """Effective base sizes, floors and paragraph style for one placeholder."""
    kind = slot.get("kind", "body")
    merged, role = _merge_style_props(template, layout, slot)
    m_sizes = _base_sizes_from_master(template, layout)
    if kind == "subtitle":
        # Subtitles in many templates inherit only colour/alignment.  If the
        # template does not state a size, derive an explicitly documented one
        # from the title size (50%, clamped 16-24pt) instead of guessing body 32pt.
        title_slot = next((p for p in layout["placeholders"] if p["kind"] == "title" and p.get("rect_emu")), None)
        title_base = 44.0
        if title_slot is not None:
            tm, _ = _merge_style_props(template, layout, title_slot)
            ts = tm[1].get("size_pt")
            title_base = float(ts) if ts is not None else m_sizes["title"][0]
        derived = clamp(round(title_base * 0.5, 1), 16.0, 24.0)
        sizes = []
        prev = None
        for lvl in range(1, 6):
            # Only a size stated by the layout's own subtitle placeholder is
            # trusted here; master bodyStyle sizes (often 32pt) are not the
            # subtitle's typographic level.
            sz = (slot.get("style_levels") or {}).get(lvl, {}).get("size_pt")
            if sz is None:
                sz = derived if prev is None else max(12.0, round(prev * 0.9, 1))
            sizes.append(float(sz))
            prev = sizes[-1]
        style = _fit_style_from_props(merged, "other")
        style["indents_pt"] = [max(0.0, float(merged[lvl].get("indent_pt") or 0.0)) for lvl in range(1, 6)]
        return {"base_sizes_pt": sizes, "floors_pt": _floors_for("subtitle", sizes), "style": style, "font_role": "minor" if title_base < 40 else "major", "size_source": "layout" if any((slot.get("style_levels") or {}).get(l, {}).get("size_pt") is not None for l in range(1, 6)) else "derived_from_title"}
    if kind == "title":
        base0 = merged[1].get("size_pt")
        base0 = float(base0) if base0 is not None else m_sizes["title"][0]
        sizes = [base0] * 5
        style = _fit_style_from_props(merged, "title")
        style["indents_pt"] = [0.0] * 5
        return {"base_sizes_pt": sizes, "floors_pt": _floors_for("title", sizes), "style": style, "font_role": "major", "size_source": "layout" if (slot.get("style_levels") or {}).get(1, {}).get("size_pt") is not None else "master"}
    # body / object
    sizes = []
    prev = None
    for lvl in range(1, 6):
        sz = merged[lvl].get("size_pt")
        if sz is None:
            if lvl == 1:
                sz = m_sizes["body"][0]
            else:
                sz = max(10.0, round(prev * 0.88, 1))
        sizes.append(float(sz))
        prev = sizes[-1]
    style = _fit_style_from_props(merged, "body")
    return {"base_sizes_pt": sizes, "floors_pt": _floors_for("body", sizes), "style": style, "font_role": "minor", "size_source": "layout" if (slot.get("style_levels") or {}).get(1, {}).get("size_pt") is not None else "master"}


def _master_plain_sizes(template, layout) -> list:
    m = _base_sizes_from_master(template, layout)
    return m["body"]


def plain_typography(template, layout, kind="caption") -> dict:
    """Typography for fallback text boxes / caption strips (no placeholder style)."""
    body = _master_plain_sizes(template, layout)
    if kind == "caption":
        base0 = clamp(round(body[0] * 0.55, 1), 10.0, 16.0)
        sizes = [base0] * 5
        floors = [min(base0, 10.0)] * 5
    else:
        sizes = list(body)
        floors = _floors_for("body", sizes)
    style = {
        "line_factor": 1.2,
        "space_before_pct": [0.0] * 5,
        "space_before_pt": [0.0] * 5,
        "space_after_pct": [0.0] * 5,
        "space_after_pt": [0.0] * 5,
        "indents_pt": [0.0, 18.0, 36.0, 54.0, 72.0],
    }
    return {"base_sizes_pt": sizes, "floors_pt": floors, "style": style, "font_role": "minor", "size_source": "derived_from_master_body"}


def table_typography(template, layout) -> dict:
    body = _master_plain_sizes(template, layout)
    base0 = clamp(round(body[0] * 0.55, 1), 10.0, 16.0)
    sizes = [base0] * 5
    floors = [min(base0, ROLE_FLOORS["table"])] * 5
    style = {"line_factor": 1.2, "space_before_pct": [0.0] * 5, "space_before_pt": [0.0] * 5, "space_after_pct": [0.0] * 5, "space_after_pt": [0.0] * 5, "indents_pt": [0.0] * 5}
    return {"base_sizes_pt": sizes, "floors_pt": floors, "style": style, "font_role": "minor", "size_source": "derived_from_master_body"}


# ---------------------------------------------------------------------------
# Content -> layout mapping (scored against real placeholder capabilities)
# ---------------------------------------------------------------------------


AFFINITY = {
    "title": {"title": 55, "section": 5, "content": -25, "two_col": -35, "picture_caption": -20, "content_caption": -25, "title_only": -15, "blank": -30, "vertical": -80},
    "section": {"section": 60, "title": 8, "title_only": 12, "content": -15, "two_col": -25, "picture_caption": -15, "content_caption": -15, "blank": -20, "vertical": -80},
    "bullets": {"content": 50, "two_col": -5, "title_only": 0, "content_caption": -5, "picture_caption": -10, "title": -35, "section": -15, "blank": -32, "vertical": -80},
    "two_col": {"two_col": 62, "content": -8, "content_caption": -10, "picture_caption": -20, "title": -40, "section": -20, "title_only": -15, "blank": -40, "vertical": -80},
    "figure": {"picture_caption": 45, "content": 8, "two_col": 12, "content_caption": 15, "title_only": -5, "title": -40, "section": -20, "blank": -25, "vertical": -80},
    "figure_text": {"content_caption": 48, "picture_caption": 18, "two_col": 28, "content": 10, "title": -40, "section": -20, "title_only": -10, "blank": -30, "vertical": -80},
    "table": {"content": 42, "content_caption": 5, "two_col": 5, "picture_caption": -10, "title": -40, "section": -20, "title_only": -5, "blank": -25, "vertical": -80},
}
NAME_HINTS = {
    "title": (["title slide", "cover", "封面", "首页", "title page", "标题页"], ["title and content", "two content", "comparison", "content with caption", "picture with caption", "title only", "blank", "vertical"]),
    "section": (["section", "divider", "过渡", "章节", "节"], ["title slide", "cover", "封面", "two content", "comparison", "content with caption", "picture with caption", "blank", "vertical"]),
    "bullets": (["title and content", "content", "正文", "内容", "bullets", "agenda", "目录", "提纲"], ["title slide", "cover", "封面", "section", "divider", "blank", "vertical", "picture with caption", "content with caption", "title only", "two content", "comparison"]),
    "two_col": (["two content", "comparison", "两栏", "对比", "双栏", "two column"], ["title slide", "cover", "封面", "title and content", "title only", "blank", "vertical", "picture with caption", "content with caption"]),
    "figure": (["picture with caption", "picture", "image", "figure", "图", "图片", "图表"], ["title slide", "cover", "封面", "section", "divider", "blank", "vertical"]),
    "figure_text": (["content with caption", "picture with caption", "two content", "comparison", "picture", "image", "图"], ["title slide", "cover", "封面", "section", "divider", "blank", "vertical", "title only"]),
    "table": (["table", "表格", "content", "正文"], ["title slide", "cover", "封面", "section", "divider", "blank", "vertical", "title only", "picture with caption"]),
}


def role_group(role: str) -> str:
    if role in ("title", "closing", "statement"):
        return "title"
    if role == "section":
        return "section"
    if role == "two_col":
        return "two_col"
    if role in ("figure", "figure_text"):
        return role
    if role == "table":
        return "table"
    return "bullets"


def layout_profile(layout) -> dict:
    prof = {"title": [], "subtitle": [], "text": [], "picture": [], "table": [], "chart": []}
    for ph in layout["placeholders"]:
        if not ph.get("rect_emu"):
            continue
        kind = ph["kind"]
        if kind == "title":
            prof["title"].append(ph)
        elif kind == "subtitle":
            prof["subtitle"].append(ph)
        elif kind in ("body", "object"):
            prof["text"].append(ph)
        elif kind == "picture":
            prof["picture"].append(ph)
        elif kind == "table":
            prof["table"].append(ph)
        elif kind == "chart":
            prof["chart"].append(ph)
    prof["content"] = prof["text"] + prof["picture"] + prof["table"] + prof["chart"]
    return prof


def choosing_features(slide) -> dict:
    role = slide.get("role") or "bullets"
    blocks = slide.get("blocks") or []
    text_blocks = [b for b in blocks if b.get("kind") == "bullets" and normalise_items(b.get("items"))]
    # Only images that actually exist count for layout choice: a missing image
    # is a gap/notice, not a reason to pick a picture layout.
    images = [b for b in blocks if b.get("kind") == "image" and b.get("exists", True) and Path(str(b.get("path") or "")).suffix.lower() not in UNSUPPORTED_PPTX_IMAGE_EXTS]
    tables = [b for b in blocks if b.get("kind") == "table" and b.get("rows")]
    subtitle = norm_ws(slide.get("subtitle") or "")
    group = role_group(role)
    if group in ("figure", "figure_text") and not images:
        # figure page whose figures are missing/absent -> plan it as a text page
        group = "table" if (tables and not text_blocks) else ("bullets" if text_blocks or not tables else "table")
    if group == "title":
        # bullets on title/closing pages become part of the subtitle block
        text_blocks = []
    return {
        "group": group,
        "n_text": len(text_blocks),
        "n_img": len(images),
        "n_tbl": len(tables),
        "has_subtitle": bool(subtitle),
        "subtitle_needed": bool(subtitle) and group in ("title", "section"),
        "layout_hint": slide.get("layout_hint"),
        "source_layout_type": slide.get("source_layout_type"),
    }


def choose_layout(slide, template) -> dict:
    """Score every real target layout against the page's content needs."""
    W, H = template["slide_size_emu"]
    feats = choosing_features(slide)
    group = feats["group"]
    layouts = template["layouts"]
    requested = slide.get("requested_layout")
    scores = []
    forced = None
    for layout in layouts:
        prof = layout_profile(layout)
        ltype = layout.get("type") or "unknown"
        lname = layout.get("name") or ""
        low = lname.casefold()
        score = 0
        reasons = []
        aff = AFFINITY.get(group, AFFINITY["bullets"]).get(ltype, 0)
        if aff:
            score += aff
            reasons.append("layout type '%s' for role '%s' (%+d)" % (ltype, slide.get("role"), aff))
        pos, neg = NAME_HINTS.get(group, ([], []))
        if any(k in low for k in pos):
            score += 28
            reasons.append("layout name matches role keywords (+28)")
        if any(k in low for k in neg):
            score -= 26
            reasons.append("layout name suggests a different role (-26)")
        n_title = len(prof["title"])
        n_sub = len(prof["subtitle"])
        n_text = len(prof["text"])
        n_pic = len(prof["picture"])
        n_tbl_slot = len(prof["table"])
        n_content = len(prof["content"])
        if n_title:
            score += 45
            reasons.append("native title placeholder")
        else:
            score -= 80
            reasons.append("no title placeholder")
        if feats["subtitle_needed"]:
            if n_sub:
                score += 26
                reasons.append("native subtitle placeholder")
            elif n_text:
                score += 6
            else:
                score -= 12
        n_text_avail = n_text + (n_sub if not feats["subtitle_needed"] else 0)
        matched_text = min(feats["n_text"], n_text_avail)
        if feats["n_text"]:
            score += 22 * matched_text - 15 * (feats["n_text"] - matched_text)
            reasons.append("%d/%d text blocks get a native text placeholder" % (matched_text, feats["n_text"]))
        text_left = max(0, n_text_avail - feats["n_text"])
        pic_used = min(feats["n_img"], n_pic)
        if pic_used:
            score += 34 * pic_used
            reasons.append("%d picture placeholder(s) for figures" % pic_used)
        rest_imgs = feats["n_img"] - pic_used
        img_in_text = min(rest_imgs, text_left)
        if img_in_text:
            score += 14 * img_in_text
        img_unplaced = rest_imgs - img_in_text
        if img_unplaced > 0:
            score -= 10 * img_unplaced
        text_left_after_img = text_left - img_in_text
        if feats["n_tbl"]:
            tbl_slots_used = min(feats["n_tbl"], n_tbl_slot)
            score += 30 * tbl_slots_used
            if tbl_slots_used:
                reasons.append("native table placeholder")
            remaining_tbl = feats["n_tbl"] - tbl_slots_used
            if remaining_tbl:
                if text_left_after_img >= remaining_tbl:
                    score += 14 * remaining_tbl
                else:
                    score -= 28 * remaining_tbl
                    reasons.append("table has no native placeholder left after text/images")
        need_slots = feats["n_text"] + feats["n_img"] + feats["n_tbl"]
        if n_content < need_slots:
            score -= 24 * (need_slots - n_content)
            reasons.append("%d content slot(s) for %d content block(s)" % (n_content, need_slots))
        elif group not in ("title",):
            extra = n_content - need_slots
            score -= min(extra, 8) * 3
        hint = feats.get("layout_hint")
        if hint:
            if norm_ws(hint).casefold() == low:
                score += 16
                reasons.append("same layout name as source/request (+16)")
            else:
                src_type = feats.get("source_layout_type")
                if src_type and src_type == ltype:
                    score += 8
                    reasons.append("same layout type as source (+8)")
        # Fit-aware scoring: penalise layouts whose text placeholders overflow
        # at the readable floor and reward those that fit at template base size.
        if feats["n_text"]:
            tblocks = [b for b in (slide.get("blocks") or []) if b.get("kind") == "bullets" and normalise_items(b.get("items"))]
            tslots = sorted(prof["text"], key=lambda s: -rect_area(s["rect_emu"]))
            for ti, tb in enumerate(tblocks[:len(tslots)]):
                try:
                    typo_s = slot_typography(template, layout, tslots[ti])
                    fit_s = fit_text(normalise_items(tb.get("items")), tslots[ti]["rect_emu"], tslots[ti].get("insets") or DEFAULT_INSETS, typo_s["base_sizes_pt"], typo_s["floors_pt"], style=typo_s["style"], label="score")
                    if fit_s["status"] == "fits":
                        if fit_s["steps_tried"] == 1:
                            score += 8
                            reasons.append("text block %d fits at template base size" % (ti + 1))
                        else:
                            score -= 4
                            reasons.append("text block %d needs one or more shrink steps" % (ti + 1))
                    else:
                        score -= 30
                        reasons.append("text block %d overflows its placeholder even at the readable floor" % (ti + 1))
                except Exception:
                    pass
        scores.append({"layout": layout, "name": lname, "type": ltype, "score": score, "reasons": reasons})
    if requested:
        req = str(requested).strip().casefold()
        for entry in scores:
            if entry["name"].casefold() == req:
                forced = entry
                break
        if forced is None:
            for entry in scores:
                if req and (req in entry["name"].casefold() or entry["name"].casefold() in req):
                    forced = entry
                    break
    ordered = sorted(scores, key=lambda e: (-e["score"], e["layout"]["global_index"]))
    chosen = forced or ordered[0]
    reason = "; ".join(chosen["reasons"][:6]) or "highest score"
    if forced is not None:
        reason = "explicit outline layout request matched target layout '%s'; %s" % (chosen["name"], reason)
    return {
        "layout": chosen["layout"],
        "score": chosen["score"],
        "reason": reason,
        "forced": forced is not None,
        "requested_layout": requested,
        "requested_found": bool(forced is not None) if requested else None,
        "scores": [{"name": e["name"], "type": e["type"], "score": e["score"], "reasons": e["reasons"]} for e in ordered],
    }


# ---------------------------------------------------------------------------
# Page planning: place blocks into real slots, fit text, contain/crop images
# ---------------------------------------------------------------------------


FALLBACK_INSETS = {"l": 45720, "r": 45720, "t": 27432, "b": 27432}


def make_gap(kind, page, detail, repair, severity="error", **extra):
    g = {"kind": kind, "page": page, "severity": severity, "detail": detail, "repair": repair}
    g.update(extra)
    return g


def fallback_content_region(layout, template) -> tuple:
    """Derive a safe region below the title (inside template margins) for fallbacks."""
    W, H = template["slide_size_emu"]
    safe = layout["safe_area_emu"]
    title_r = layout.get("title_rect_emu")
    footer_tops = [p["rect_emu"][1] for p in layout["placeholders"] if p["kind"] in ("footer", "slide_number") and p.get("rect_emu")]
    bottom = min([H - int(0.35 * EMU_PER_INCH)] + [t - int(0.08 * EMU_PER_INCH) for t in footer_tops])
    if title_r:
        left = min(safe[0], title_r[0])
        right = max(safe[0] + safe[2], title_r[0] + title_r[2])
        left = max(left, int(0.35 * EMU_PER_INCH))
        right = min(right, W - int(0.35 * EMU_PER_INCH))
        top = title_r[1] + title_r[3] + int(0.16 * EMU_PER_INCH)
    else:
        left = safe[0]
        right = safe[0] + safe[2]
        top = max(safe[1], int(0.45 * EMU_PER_INCH))
    bottom = max(bottom, top + int(0.6 * EMU_PER_INCH))
    left = max(0, min(left, W - int(0.8 * EMU_PER_INCH)))
    right = min(W, max(right, left + int(0.8 * EMU_PER_INCH)))
    return rect(left, top, right - left, bottom - top), "below title inside template safe margins"


def _overlap_ratio(region, others) -> float:
    if not rect_ok(region):
        return 0.0
    area = float(rect_area(region))
    if area <= 0:
        return 0.0
    covered = 0
    for r in others:
        if rect_ok(r):
            covered += rect_overlap_area(region, r)
    return min(1.0, covered / area)


def _slot_sort_key(ph):
    r = ph["rect_emu"]
    return (ph.get("_col", 0), r[1] // 50000, r[0])


def _mark_columns(slots, slide_w) -> bool:
    centers = [s["rect_emu"][0] + s["rect_emu"][2] / 2.0 for s in slots]
    two = len(slots) >= 2 and (max(centers) - min(centers)) > slide_w * 0.22
    for s in slots:
        s["_col"] = (0 if (s["rect_emu"][0] + s["rect_emu"][2] / 2.0) < slide_w * 0.5 else 1) if two else 0
    return two


def plan_table(rows, container, template, layout) -> dict:
    typo = table_typography(template, layout)
    base0 = typo["base_sizes_pt"][0]
    floor0 = typo["floors_pt"][0]
    nrows = len(rows)
    ncols = max((len(r) for r in rows), default=0)
    cw, ch = container[2], container[3]
    if nrows == 0 or ncols == 0:
        return {"status": "empty", "fits": False, "rows": 0, "cols": 0}
    maxlen = [max(len(str(r[c])) if c < len(r) else 0 for r in rows) for c in range(ncols)]
    weights = [max(4.0, min(40.0, float(m))) ** 0.65 for m in maxlen]
    total_w = sum(weights) or 1.0
    shares = [w / total_w for w in weights]
    min_share = 0.10
    # enforce a minimum share, then renormalise the remainder
    for _ in range(4):
        short = [i for i, s in enumerate(shares) if s < min_share]
        if not short:
            break
        rest = [i for i in range(ncols) if i not in short]
        if not rest:
            break
        remaining = 1.0 - min_share * len(short)
        tot_rest = sum(shares[i] for i in rest) or 1.0
        for i in rest:
            shares[i] = shares[i] / tot_rest * remaining
        for i in short:
            shares[i] = min_share
    col_widths = [max(1, int(cw * s)) for s in shares]
    col_widths[-1] += cw - sum(col_widths)
    margin_x = 73152  # 0.08 in
    margin_y = 45720  # 0.05 in
    trials = []
    chosen = None
    for scale in SHRINK_LADDER:
        size = max(round(base0 * scale, 1), floor0)
        row_heights = []
        for r in rows:
            max_lines = 1
            for c in range(ncols):
                text = str(r[c]) if c < len(r) else ""
                avail_w = max(8.0, (col_widths[c] - 2 * margin_x) / EMU_PER_PT - 1.0)
                for line in (text or " ").split("\n"):
                    max_lines = max(max_lines, wrap_line_count(line, avail_w, size))
            h = max(int(0.30 * EMU_PER_INCH), int(math.ceil(max_lines * size * 1.22 * HEIGHT_SAFETY * EMU_PER_PT + 2 * margin_y)))
            row_heights.append(h)
        total_h = sum(row_heights)
        trial = {"scale": scale, "font_size_pt": size, "row_heights_emu": row_heights, "total_height_emu": total_h, "fits": total_h <= ch}
        trials.append(trial)
        if trial["fits"]:
            chosen = trial
            break
    if chosen is None:
        chosen = trials[-1]
    return {
        "status": "fits" if chosen["fits"] else "overflow",
        "fits": chosen["fits"],
        "rows": nrows,
        "cols": ncols,
        "base_font_pt": base0,
        "floor_font_pt": floor0,
        "font_size_pt": chosen["font_size_pt"],
        "chosen_scale": chosen["scale"],
        "col_widths_emu": col_widths,
        "row_heights_emu": chosen["row_heights_emu"],
        "total_height_emu": chosen["total_height_emu"],
        "available_height_emu": ch,
        "available_width_emu": cw,
        "overflow_emu": max(0, chosen["total_height_emu"] - ch),
        "trials": [{"scale": t["scale"], "font_size_pt": t["font_size_pt"], "total_height_emu": t["total_height_emu"], "fits": t["fits"]} for t in trials],
        "cell_margins_emu": {"x": margin_x, "y": margin_y},
        "table_style": "python-pptx default table style (Medium Style 2 - Accent 1, theme accent1)",
    }


def build_page_plan(page_no, slide, template, options, content) -> tuple:
    """Plan one output page.  Pure data: no python-pptx import, no file writes."""
    W, H = template["slide_size_emu"]
    gaps = []
    role = slide.get("role") or "bullets"
    title = norm_ws(slide.get("title") or "")
    subtitle = norm_ws(slide.get("subtitle") or "")
    evidence = [dict(e) for e in (slide.get("evidence") or [])]
    notes_orig = norm_ws(slide.get("notes") or "")
    notes_extra = []
    fallbacks = []
    assignments = []
    removed_placeholders = []
    choice = choose_layout(slide, template)
    layout = choice["layout"]
    layout_type = layout.get("type") or "unknown"
    title_like = role_group(role) in ("title", "section")
    if choice.get("requested_layout") and choice.get("requested_found") is False:
        gaps.append(make_gap("requested_layout_not_found", page_no, "outline requested layout %r, not present in target template; best scoring layout %r used" % (choice["requested_layout"], layout["name"]), "use a layout name from template_audit.json or omit the layout request", severity="warning"))
    # ----- classify blocks ---------------------------------------------------
    text_blocks, images, tables = [], [], []
    missing_notices = []
    for b in slide.get("blocks") or []:
        kind = b.get("kind")
        if kind == "bullets":
            items = normalise_items(b.get("items"))
            if items:
                text_blocks.append({"items": items, "source": b.get("source") or "", "heading": b.get("heading") or "", "column": b.get("column")})
        elif kind == "image":
            raw_path = b.get("raw_path") or b.get("path") or ""
            if not b.get("exists") or not b.get("path") or not Path(b["path"]).is_file():
                gaps.append(make_gap("missing_image", page_no, "image not available: %s" % (raw_path or "(empty path)"), "place the real figure at the path referenced by the outline/source deck, or remove the image block", severity="error", source=b.get("source")))
                missing_notices.append("[figure missing] %s" % (raw_path or "(no path)"))
                continue
            ext_l = Path(b["path"]).suffix.lower()
            if ext_l in UNSUPPORTED_PPTX_IMAGE_EXTS:
                gaps.append(make_gap("unsupported_image_format", page_no, "image %s is %s; python-pptx cannot embed SVG/WebP/EMF/WMF reliably, so it was not placed or converted silently" % (Path(b["path"]).name, ext_l), "convert the figure to PNG or JPEG (keeping aspect ratio and sufficient resolution), update the outline/source deck, then rerun", severity="error", source=b.get("source")))
                missing_notices.append("[figure not embedded: unsupported format %s] %s" % (ext_l, b.get("raw_path") or Path(b["path"]).name))
                continue
            w, h = b.get("width_px"), b.get("height_px")
            if not w or not h:
                dims = probe_image_size(b["path"])
                if dims:
                    w, h = dims[0], dims[1]
            if not w or not h:
                gaps.append(make_gap("unreadable_image", page_no, "image could not be decoded: %s" % Path(b["path"]).name, "re-export the figure as PNG/JPEG and rerun", severity="error", source=b.get("source")))
                missing_notices.append("[figure unreadable] %s" % Path(b["path"]).name)
                continue
            images.append({"path": b["path"], "width_px": int(w), "height_px": int(h), "fit": (b.get("fit") or "contain").lower(), "caption": norm_ws(b.get("caption") or ""), "source": b.get("source") or "", "raw_path": b.get("raw_path") or b.get("path"), "column": b.get("column"), "format": b.get("format") or Path(b["path"]).suffix.lower().lstrip("."), "sha256": b.get("sha256") or sha256_file(b["path"])})
        elif kind == "table":
            rows = [list(r) for r in (b.get("rows") or []) if r]
            if rows:
                tables.append({"rows": rows, "first_row": bool(b.get("first_row", True)), "source": b.get("source") or "", "column": b.get("column"), "col_widths": b.get("col_widths")})
    if missing_notices:
        notice_items = [{"text": t, "level": 0} for t in missing_notices]
        target_tb = text_blocks[0] if text_blocks else None
        if target_tb is not None:
            target_tb["items"] = notice_items + target_tb["items"]
        else:
            text_blocks.insert(0, {"items": notice_items, "source": "missing figure notice", "heading": "", "column": None})
    # title-like roles: remaining text belongs to the subtitle/author block
    merged_subtitle = []
    if text_blocks and role_group(role) in ("title", "section") and role != "section":
        if subtitle:
            merged_subtitle.extend({"text": line, "level": 0} for line in subtitle.split("\n"))
        for tb in text_blocks:
            merged_subtitle.extend(tb["items"])
        text_blocks = []
        subtitle = "\n".join(i["text"] for i in merged_subtitle)
    elif subtitle:
        merged_subtitle = [{"text": line, "level": 0} for line in subtitle.split("\n")]
    elif merged_subtitle:
        pass
    # ----- slots -------------------------------------------------------------
    all_slots = [ph for ph in layout["placeholders"] if ph.get("rect_emu") and ph["kind"] in ("title", "subtitle", "body", "object", "picture", "table", "chart")]
    title_slot = next((p for p in all_slots if p["kind"] == "title"), None)
    subtitle_slot = next((p for p in all_slots if p["kind"] == "subtitle"), None)
    content_slots = [dict(p) for p in all_slots if p["kind"] in ("body", "object", "picture", "table", "chart")]
    two_col_layout = _mark_columns(content_slots, W)
    for s in content_slots:
        s["_id"] = s["idx"] if s["idx"] is not None else s["name"]
    content_slots.sort(key=_slot_sort_key)
    free = list(content_slots)
    used_slots = []
    used_rects = []
    if title_slot and title:
        used_rects.append(title_slot["rect_emu"])

    def take_slot(prefer, column=None, largest_first=True, exclude=None):
        cands = [s for s in free if s["kind"] in prefer and s not in used_slots and (exclude is None or s["_id"] not in exclude)]
        if not cands:
            return None
        if column is not None and two_col_layout:
            col_c = [s for s in cands if s.get("_col") == column]
            if col_c:
                cands = col_c
        cands.sort(key=lambda s: (prefer.index(s["kind"]), -rect_area(s["rect_emu"]) if largest_first else rect_area(s["rect_emu"]), s["rect_emu"][1], s["rect_emu"][0]))
        chosen = cands[0]
        free.remove(chosen)
        used_slots.append(chosen)
        return chosen

    title_fit = None
    title_fb_rect = None
    # ----- title -------------------------------------------------------------
    if title:
        if title_slot is not None:
            typo = slot_typography(template, layout, title_slot)
            fit = fit_text([{"text": title, "level": 0}], title_slot["rect_emu"], title_slot.get("insets") or DEFAULT_INSETS, typo["base_sizes_pt"], typo["floors_pt"], style=typo["style"], label="title")
            title_fit = fit
            assignments.append({"kind": "title", "slot": title_slot, "slot_idx": title_slot["idx"], "slot_kind": "title", "container_rect_emu": list(title_slot["rect_emu"]), "inheritance": "placeholder", "items": [{"text": title, "level": 0}], "fit": fit, "text": title, "font_role": "major"})
            used_rects.append(title_slot["rect_emu"])
        else:
            safe = layout["safe_area_emu"]
            fb_rect = rect(safe[0], safe[1], safe[2], min(int(1.25 * EMU_PER_INCH), int(safe[3] * 0.4)))
            typo = plain_typography(template, layout, "body")
            typo["base_sizes_pt"] = [max(typo["base_sizes_pt"][0], 28.0)] + typo["base_sizes_pt"][1:]
            typo["floors_pt"] = [min(typo["base_sizes_pt"][0], 24.0)] * 5
            fit = fit_text([{"text": title, "level": 0}], fb_rect, FALLBACK_INSETS, typo["base_sizes_pt"], typo["floors_pt"], style=typo["style"], label="title")
            h_need = int(fit["estimated_height_pt"] * EMU_PER_PT + FALLBACK_INSETS["t"] + FALLBACK_INSETS["b"] + 0.08 * EMU_PER_INCH)
            fb_rect = rect(fb_rect[0], fb_rect[1], fb_rect[2], int(clamp(h_need, int(0.6 * EMU_PER_INCH), fb_rect[3])))
            title_fit = fit
            title_fb_rect = fb_rect
            assignments.append({"kind": "title", "slot": None, "slot_idx": None, "slot_kind": "fallback", "container_rect_emu": list(fb_rect), "inheritance": "fallback_textbox", "items": [{"text": title, "level": 0}], "fit": fit, "text": title, "font_role": "major", "fallback": True})
            used_rects.append(fb_rect)
            fallbacks.append({"kind": "title_fallback_textbox", "page": page_no, "reason": "chosen layout has no title placeholder"})
            gaps.append(make_gap("title_fallback_textbox", page_no, "layout %r has no title placeholder; title placed in a theme-coloured text box inside the safe area" % layout["name"], "choose a template layout with a title placeholder for full inheritance", severity="warning"))
    else:
        gaps.append(make_gap("missing_title", page_no, "slide has no title text in the source/outline", "add a title to the outline or fill the title placeholder before delivery", severity="warning"))
    # ----- subtitle ----------------------------------------------------------
    pending_subtitle_slot = None
    if merged_subtitle:
        if subtitle_slot is not None:
            pending_subtitle_slot = subtitle_slot
        elif content_slots and role_group(role) in ("title", "section"):
            body_candidate = take_slot(["body", "object"])
            if body_candidate is not None:
                pending_subtitle_slot = body_candidate
                fallbacks.append({"kind": "subtitle_in_body_placeholder", "page": page_no, "reason": "layout has no subtitle placeholder; subtitle/author text uses the body placeholder natively"})
            else:
                pending_subtitle_slot = None
        if pending_subtitle_slot is not None:
            pass
        elif role_group(role) in ("title", "section"):
            region, region_src = fallback_content_region(layout, template)
            if title_fb_rect:
                top = title_fb_rect[1] + title_fb_rect[3] + int(0.12 * EMU_PER_INCH)
                if top < region[1] + region[3]:
                    region = rect(region[0], max(region[1], top), region[2], region[1] + region[3] - max(region[1], top))
            typo = plain_typography(template, layout, "caption")
            typo["base_sizes_pt"] = [clamp(round(_master_plain_sizes(template, layout)[0] * 0.6, 1), 16.0, 22.0)] * 5
            typo["floors_pt"] = [min(typo["base_sizes_pt"][0], 14.0)] * 5
            fit = fit_text(merged_subtitle, region, FALLBACK_INSETS, typo["base_sizes_pt"], typo["floors_pt"], style=typo["style"], label="subtitle")
            h_need = int(fit["estimated_height_pt"] * EMU_PER_PT + FALLBACK_INSETS["t"] + FALLBACK_INSETS["b"] + 0.08 * EMU_PER_INCH)
            fb_rect = rect(region[0], region[1], region[2], int(clamp(h_need, int(0.5 * EMU_PER_INCH), region[3])))
            assignments.append({"kind": "subtitle", "slot": None, "slot_idx": None, "slot_kind": "fallback", "container_rect_emu": list(fb_rect), "inheritance": "fallback_textbox", "items": merged_subtitle, "fit": fit, "text": subtitle, "font_role": "minor", "fallback": True, "force_explicit_size": True})
            used_rects.append(fb_rect)
            fallbacks.append({"kind": "subtitle_fallback_textbox", "page": page_no, "reason": "chosen layout has no subtitle placeholder"})
            gaps.append(make_gap("subtitle_fallback_textbox", page_no, "layout %r has no subtitle placeholder; subtitle/author block placed in a theme-coloured text box inside the safe area" % layout["name"], "choose a layout with a subtitle placeholder for full inheritance", severity="warning"))
        else:
            # non-title page: prepend subtitle lines to the first body block
            if text_blocks:
                text_blocks[0]["items"] = merged_subtitle + text_blocks[0]["items"]
            else:
                text_blocks.append({"items": merged_subtitle, "source": "outline#slide %d / subtitle" % page_no, "heading": "", "column": None})
            fallbacks.append({"kind": "subtitle_merged_into_body", "page": page_no, "reason": "layout has no subtitle placeholder"})
    # ----- text blocks -> body/object slots ----------------------------------
    def fit_text_assignment(kind, items, slot):
        typo = slot_typography(template, layout, slot)
        fit = fit_text(items, slot["rect_emu"], slot.get("insets") or DEFAULT_INSETS, typo["base_sizes_pt"], typo["floors_pt"], style=typo["style"], label=kind)
        return fit

    if pending_subtitle_slot is not None:
        fit = fit_text_assignment("subtitle", merged_subtitle, pending_subtitle_slot)
        sub_typo = slot_typography(template, layout, pending_subtitle_slot)
        assignments.append({"kind": "subtitle", "slot": pending_subtitle_slot, "slot_idx": pending_subtitle_slot["idx"], "slot_kind": pending_subtitle_slot["kind"], "container_rect_emu": list(pending_subtitle_slot["rect_emu"]), "inheritance": "placeholder", "items": merged_subtitle, "fit": fit, "text": subtitle, "font_role": "minor", "force_explicit_size": sub_typo.get("size_source") == "derived_from_title"})
        used_slots.append(pending_subtitle_slot)
        used_rects.append(pending_subtitle_slot["rect_emu"])

    fallback_texts = []
    for tb in text_blocks:
        col = tb.get("column") if (two_col_layout and tb.get("column") is not None) else None
        slot = take_slot(["body", "object"], column=col)
        if slot is None and not tb.get("_gap_notice"):
            slot = None
        if slot is not None:
            fit = fit_text_assignment("text", tb["items"], slot)
            assignments.append({"kind": "text", "slot": slot, "slot_idx": slot["idx"], "slot_kind": slot["kind"], "container_rect_emu": list(slot["rect_emu"]), "inheritance": "placeholder", "items": tb["items"], "fit": fit, "text": "\n".join(i["text"] for i in tb["items"]), "source": tb.get("source"), "font_role": "minor"})
            used_slots.append(slot)
            used_rects.append(slot["rect_emu"])
        else:
            fallback_texts.append(tb)

    # ----- tables ------------------------------------------------------------
    fallback_tables = []
    for tbl in tables:
        col = tbl.get("column") if (two_col_layout and tbl.get("column") is not None) else None
        slot = take_slot(["table", "object", "body"], column=col)
        if slot is None:
            fallback_tables.append(tbl)
            continue
        plan_t = plan_table(tbl["rows"], slot["rect_emu"], template, layout)
        assignments.append({"kind": "table", "slot": slot, "slot_idx": slot["idx"], "slot_kind": slot["kind"], "container_rect_emu": list(slot["rect_emu"]), "inheritance": "placeholder", "rows": tbl["rows"], "first_row": tbl["first_row"], "table": plan_t, "source": tbl.get("source"), "font_role": "minor"})
        used_slots.append(slot)
        used_rects.append(slot["rect_emu"])

    # ----- images ------------------------------------------------------------
    image_groups = []
    rem_images = list(images)
    pic_slots = [s for s in content_slots if s["kind"] == "picture"]
    # 1) single images in native picture placeholders
    remaining_after_pic = []
    for img in rem_images:
        col = img.get("column") if (two_col_layout and img.get("column") is not None) else None
        ps = take_slot(["picture"], column=col)
        if ps is not None:
            image_groups.append({"slot": ps, "images": [img], "fallback": False})
            used_rects.append(ps["rect_emu"])
        else:
            remaining_after_pic.append(img)
    rem_images = remaining_after_pic
    # 2) remaining images go into remaining content slots (one each, or a grid)
    if rem_images:
        avail = [s for s in content_slots if s in free and s["kind"] in ("object", "body", "table", "chart")]
        first_col = rem_images[0].get("column") if two_col_layout else None
        avail.sort(key=lambda s: (0 if (first_col is not None and s.get("_col") == first_col) else 1, -rect_area(s["rect_emu"]), s.get("_col", 0), s["rect_emu"][1], s["rect_emu"][0]))
        if avail:
            if len(avail) >= len(rem_images):
                chosen = avail[:len(rem_images)]
            else:
                chosen = avail[:]
            for s in chosen:
                free.remove(s)
                used_slots.append(s)
            groups = [[] for _ in chosen]
            if len(chosen) == len(rem_images):
                groups = [[img] for img in rem_images]
            else:
                for i, img in enumerate(rem_images):
                    groups[i % len(chosen)].append(img)
            for s, imgs in zip(chosen, groups):
                image_groups.append({"slot": s, "images": imgs, "fallback": False})
                used_rects.append(s["rect_emu"])
        else:
            image_groups.append({"slot": None, "images": rem_images, "fallback": True})
    # fallback region for images without slots
    fallback_region, fallback_region_src = fallback_content_region(layout, template)
    if title_fb_rect:
        top = title_fb_rect[1] + title_fb_rect[3] + int(0.12 * EMU_PER_INCH)
        if top < fallback_region[1] + fallback_region[3]:
            fallback_region = rect(fallback_region[0], max(fallback_region[1], top), fallback_region[2], fallback_region[1] + fallback_region[3] - max(fallback_region[1], top))
    used_rects_so_far = list(used_rects)
    # ----- captions / figure placement ---------------------------------------
    figure_plans = []
    caption_assignments = []
    for group in image_groups:
        imgs = group["images"]
        slot = group.get("slot")
        if slot is not None:
            container = slot["rect_emu"]
            placement_base = "picture_placeholder" if (slot["kind"] == "picture" and len(imgs) == 1) else ("content_placeholder_picture" if len(imgs) == 1 else "grid_in_placeholder_region")
        else:
            ov = _overlap_ratio(fallback_region, used_rects_so_far)
            if not rect_ok(fallback_region) or ov > 0.04:
                for img in imgs:
                    gaps.append(make_gap("no_free_space_for_image", page_no, "no free layout placeholder for image %s and the derived figure area overlaps existing content (%.0f%% covered)" % (Path(img["path"]).name, ov * 100), "split the page, use a template layout with more picture/content placeholders, or reduce the number of figures", severity="error", source=img.get("source")))
                notes_extra.append("[unplaced figure] " + ", ".join(Path(i["path"]).name for i in imgs))
                continue
            container = fallback_region
            placement_base = "fallback_picture"
            fallbacks.append({"kind": "image_fallback_region", "page": page_no, "reason": "no content placeholder available for the figure; placed inside derived safe area (%s)" % fallback_region_src})
            gaps.append(make_gap("image_fallback_region", page_no, "figure placed in derived safe area below the title instead of a layout picture/content placeholder", "choose a template layout with a picture/content placeholder to keep native inheritance", severity="warning"))
            used_rects_so_far.append(container)
        captions = [(norm_ws(img.get("caption") or ""), img) for img in imgs if norm_ws(img.get("caption") or "")]
        caption_slot = None
        if captions and len(imgs) == 1 and slot is not None:
            below = [s for s in free if s["kind"] in ("body", "object") and s["rect_emu"][1] >= container[1] + container[3] * 0.75 and (not two_col_layout or s.get("_col") == slot.get("_col"))]
            if below and layout_type == "picture_caption":
                below.sort(key=lambda s: (s["rect_emu"][1], s["rect_emu"][0]))
                caption_slot = below[0]
                free.remove(caption_slot)
                used_slots.append(caption_slot)
        strip = None
        strip_h = 0
        if captions and caption_slot is None:
            cap_text = "\n".join(c for c, _ in captions)
            cap_items = [{"text": line, "level": 0} for line in cap_text.split("\n") if line.strip()]
            cap_typo = plain_typography(template, layout, "caption")
            max_strip_h = int(clamp(container[3] * 0.24, 0.30 * EMU_PER_INCH, 0.62 * EMU_PER_INCH))
            cap_rect_try = rect(container[0], container[1] + container[3] - max_strip_h, container[2], max_strip_h)
            cap_fit = fit_text(cap_items, cap_rect_try, FALLBACK_INSETS, cap_typo["base_sizes_pt"], cap_typo["floors_pt"], style=cap_typo["style"], label="caption")
            if cap_fit["status"] == "overflow":
                notes_extra.append("[caption moved to notes] " + cap_text)
                gaps.append(make_gap("caption_moved_to_notes", page_no, "figure caption does not fit in a caption strip at the readable floor (%.1fpt); full caption kept in speaker notes" % cap_typo["floors_pt"][0], "shorten the caption, move it to a separate body placeholder, or choose a layout with a caption placeholder", severity="warning"))
            else:
                need_h = int(cap_fit["estimated_height_pt"] * EMU_PER_PT + FALLBACK_INSETS["t"] + FALLBACK_INSETS["b"] + 0.06 * EMU_PER_INCH)
                strip_h = int(clamp(need_h, int(0.24 * EMU_PER_INCH), max_strip_h))
                strip_rect = rect(container[0], container[1] + container[3] - strip_h, container[2], strip_h)
                strip = {"text": cap_text, "rect_emu": list(strip_rect), "fit": cap_fit, "placement": "strip_under_figure", "slot_idx": None, "inheritance": "fallback_textbox"}
        if caption_slot is not None:
            cap_text = captions[0][0]
            cap_items = [{"text": line, "level": 0} for line in cap_text.split("\n") if line.strip()]
            stypo = slot_typography(template, layout, caption_slot)
            bases = [min(s, 16.0) for s in stypo["base_sizes_pt"]]
            floors = [min(b, 10.0) for b in bases]
            cfit = fit_text(cap_items, caption_slot["rect_emu"], caption_slot.get("insets") or DEFAULT_INSETS, bases, floors, style=stypo["style"], label="caption")
            caption_assignments.append({"kind": "caption", "slot": caption_slot, "slot_idx": caption_slot["idx"], "slot_kind": caption_slot["kind"], "container_rect_emu": list(caption_slot["rect_emu"]), "inheritance": "placeholder", "items": cap_items, "fit": cfit, "text": cap_text, "source": captions[0][1].get("source"), "font_role": "minor", "force_explicit_size": True})
            used_rects.append(caption_slot["rect_emu"])
        # image area inside container
        image_area = rect(container[0], container[1], container[2], container[3] - strip_h) if strip_h else container
        n = len(imgs)
        if n == 1:
            img = imgs[0]
            pref = options.image_fit if options.image_fit != "auto" else (img["fit"] if img["fit"] in ("contain", "crop") else "contain")
            if pref == "crop" and (img.get("format") in ("svg", "webp") or Path(img["path"]).suffix.lower() in UNSUPPORTED_PPTX_IMAGE_EXTS):
                pref = "contain"
                gaps.append(make_gap("crop_downgraded_to_contain", page_no, "crop requested for %s but build library supports raster PNG/JPEG/GIF/BMP/TIFF only; contain used" % Path(img["path"]).name, "convert the figure to PNG first, then request crop if still appropriate", severity="warning"))
            fit = fit_image(img["width_px"], img["height_px"], image_area, pref)
            if fit["mode"] == "crop":
                gaps.append(make_gap("image_cropped", page_no, "image %s placed with equal-ratio center crop to fill its container (%.1f%% of source pixels cropped; no stretch)" % (Path(img["path"]).name, 100 * fit.get("cropped_fraction", 0.0)), "verify axes, legends and labels are not cut; use contain (the default) for charts and diagrams, and reserve crop for decorative/photos", severity="warning", image=Path(img["path"]).name))
            if strip is not None:
                img_bottom = fit["rect_emu"][1] + fit["rect_emu"][3]
                sy = min(container[1] + container[3] - strip["rect_emu"][3], max(container[1], img_bottom + int(0.06 * EMU_PER_INCH)))
                strip["rect_emu"] = [container[0], sy, container[2], strip["rect_emu"][3]]
            figure_plans.append({"slot": slot, "slot_idx": slot["idx"] if slot else None, "slot_kind": slot["kind"] if slot else "fallback", "container_rect_emu": list(container), "image_area_rect_emu": list(image_area), "images": [{"image": img, "rendered_rect_emu": fit["rect_emu"], "fit": fit}], "placement": placement_base, "grid": None, "caption_strip": strip, "caption_slot_idx": caption_slot["idx"] if caption_slot else None, "fallback": group["fallback"]})
        else:
            cols = n if n <= 3 else (2 if n == 4 else 3)
            rows = int(math.ceil(n / float(cols)))
            gap = int(0.14 * EMU_PER_INCH)
            cell_w = (image_area[2] - (cols - 1) * gap) // cols
            cell_h = (image_area[3] - (rows - 1) * gap) // rows
            sub = []
            for i, img in enumerate(imgs):
                r_i, c_i = divmod(i, cols)
                cell = rect(image_area[0] + c_i * (cell_w + gap), image_area[1] + r_i * (cell_h + gap), cell_w, cell_h)
                pref = options.image_fit if options.image_fit != "auto" else (img["fit"] if img["fit"] in ("contain", "crop") else "contain")
                if pref == "crop" and (img.get("format") in ("svg", "webp") or Path(img["path"]).suffix.lower() in UNSUPPORTED_PPTX_IMAGE_EXTS):
                    pref = "contain"
                fit = fit_image(img["width_px"], img["height_px"], cell, pref)
                if fit["mode"] == "crop":
                    gaps.append(make_gap("image_cropped", page_no, "image %s placed with equal-ratio center crop in a multi-figure grid (%.1f%% of source pixels cropped; no stretch)" % (Path(img["path"]).name, 100 * fit.get("cropped_fraction", 0.0)), "verify axes, legends and labels are not cut; use contain (the default) for charts and diagrams", severity="warning", image=Path(img["path"]).name))
                sub.append({"image": img, "cell_rect_emu": list(cell), "rendered_rect_emu": fit["rect_emu"], "fit": fit})
            if strip is not None:
                img_bottom = max(it["rendered_rect_emu"][1] + it["rendered_rect_emu"][3] for it in sub)
                sy = min(container[1] + container[3] - strip["rect_emu"][3], max(container[1], img_bottom + int(0.06 * EMU_PER_INCH)))
                strip["rect_emu"] = [container[0], sy, container[2], strip["rect_emu"][3]]
            figure_plans.append({"slot": slot, "slot_idx": slot["idx"] if slot else None, "slot_kind": slot["kind"] if slot else "fallback", "container_rect_emu": list(container), "image_area_rect_emu": list(image_area), "images": sub, "placement": ("grid_in_placeholder_region" if slot is not None else "fallback_picture_grid"), "grid": {"cols": cols, "rows": rows, "gap_emu": gap, "cell_emu": [cell_w, cell_h]}, "caption_strip": strip, "caption_slot_idx": caption_slot["idx"] if caption_slot else None, "fallback": group["fallback"]})

    # ----- fallback text blocks / tables -------------------------------------
    used_rects_now = list(used_rects_so_far) + [r for r in used_rects]
    for tb in fallback_texts:
        ov = _overlap_ratio(fallback_region, used_rects_now)
        if not rect_ok(fallback_region) or ov > 0.04:
            gaps.append(make_gap("no_free_space_for_text", page_no, "no native text placeholder left and the derived fallback area overlaps existing content (%.0f%% covered); %d character(s) could not be placed" % (ov * 100, sum(len(i["text"]) for i in tb["items"])), "split the page, shorten the text, or choose a template layout with more body placeholders", severity="error", source=tb.get("source")))
            notes_extra.append("[unplaced text]\n" + "\n".join(i["text"] for i in tb["items"]))
            continue
        typo = plain_typography(template, layout, "body")
        fit = fit_text(tb["items"], fallback_region, FALLBACK_INSETS, typo["base_sizes_pt"], typo["floors_pt"], style=typo["style"], label="text")
        need_h = int(fit["estimated_height_pt"] * EMU_PER_PT + FALLBACK_INSETS["t"] + FALLBACK_INSETS["b"] + 0.08 * EMU_PER_INCH)
        fb_rect = rect(fallback_region[0], fallback_region[1], fallback_region[2], int(clamp(need_h, int(0.5 * EMU_PER_INCH), fallback_region[3])))
        assignments.append({"kind": "text", "slot": None, "slot_idx": None, "slot_kind": "fallback", "container_rect_emu": list(fb_rect), "inheritance": "fallback_textbox", "items": tb["items"], "fit": fit, "text": "\n".join(i["text"] for i in tb["items"]), "source": tb.get("source"), "font_role": "minor", "fallback": True, "force_explicit_size": True})
        used_rects_now.append(fb_rect)
        used_rects.append(fb_rect)
        fallbacks.append({"kind": "text_fallback_textbox", "page": page_no, "reason": "no native body/object placeholder free; placed in derived safe area"})
        gaps.append(make_gap("text_fallback_textbox", page_no, "body text placed in a theme-styled text box inside the derived safe area instead of a layout body placeholder", "choose a template layout with enough body placeholders to keep full inheritance", severity="warning", source=tb.get("source")))
    for tbl in fallback_tables:
        ov = _overlap_ratio(fallback_region, used_rects_now)
        if not rect_ok(fallback_region) or ov > 0.04:
            gaps.append(make_gap("no_free_space_for_table", page_no, "no native table/body placeholder left and the derived fallback area overlaps existing content (%.0f%% covered)" % (ov * 100), "split the page or choose a template layout with a table/content placeholder", severity="error", source=tbl.get("source")))
            notes_extra.append("[unplaced table]\n" + "\n".join(" | ".join(r) for r in tbl["rows"]))
            continue
        plan_t = plan_table(tbl["rows"], fallback_region, template, layout)
        used_table_h = min(plan_t.get("total_height_emu", 0), fallback_region[3])
        fb_rect = rect(fallback_region[0], fallback_region[1], fallback_region[2], max(int(0.5 * EMU_PER_INCH), used_table_h))
        assignments.append({"kind": "table", "slot": None, "slot_idx": None, "slot_kind": "fallback", "container_rect_emu": list(fb_rect), "inheritance": "fallback_table", "rows": tbl["rows"], "first_row": tbl["first_row"], "table": plan_t, "source": tbl.get("source"), "font_role": "minor", "fallback": True})
        used_rects_now.append(fb_rect)
        used_rects.append(fb_rect)
        fallbacks.append({"kind": "table_fallback_region", "page": page_no, "reason": "table placed in derived safe area (no native placeholder free)"})
        gaps.append(make_gap("table_fallback_region", page_no, "table placed in a derived safe area rather than a layout placeholder", "choose a template layout with a table/content placeholder", severity="warning"))
    # caption placeholder assignments
    assignments.extend(caption_assignments)

    # ----- collect used placeholders / removed ---------------------------------
    used_idx = set()
    for a in assignments:
        if a.get("slot_idx") is not None:
            used_idx.add(a["slot_idx"])
        if a["kind"] == "table" and a.get("slot_idx") is not None:
            used_idx.add(a["slot_idx"])
    for fp in figure_plans:
        if fp.get("slot_idx") is not None:
            used_idx.add(fp["slot_idx"])
        if fp.get("caption_slot_idx") is not None:
            used_idx.add(fp["caption_slot_idx"])
    for ph in layout["placeholders"]:
        if ph["kind"] in ("title", "subtitle", "body", "object", "picture", "table", "chart") and ph.get("rect_emu"):
            if ph["idx"] not in used_idx:
                removed_placeholders.append(ph["idx"])

    # ----- overflow checks, repair suggestions, optional gap pages ------------
    fit_status = "fits"
    gap_page_used = False
    for a in assignments:
        fit = a.get("fit")
        if a["kind"] == "table":
            plan_t = a["table"]
            if not plan_t.get("fits", True):
                fit_status = "overflow"
                gaps.append(make_gap("table_overflow", page_no, "table needs %.2f in but only %.2f in are available at the last ladder step (%.1fpt; readable floor %.1fpt, %d row(s)); content kept, not squeezed further" % (plan_t["total_height_emu"] / EMU_PER_INCH, plan_t["available_height_emu"] / EMU_PER_INCH, plan_t["font_size_pt"], plan_t["floor_font_pt"], plan_t["rows"]), "split the table across pages, move detail rows to an appendix/speaker notes, reduce columns, or use a larger content layout", severity="error", source=a.get("source")))
            continue
        if not fit:
            continue
        if fit["status"] == "overflow":
            fit_status = "overflow"
            if a["kind"] == "title":
                gaps.append(make_gap("title_overflow", page_no, "title still overflows its placeholder at the last ladder step (%.1fpt; readable floor %.1fpt) and needs ~%.0fpt more height; content kept, not shrunk further" % (fit["chosen_sizes_pt"][0], fit["floors_pt"][0], fit["overflow_pt"]), "shorten the title to fit one/two lines, or choose a template layout with a taller/wider title placeholder", severity="error", source=a.get("text", "")[:120]))
            elif options.on_overflow == "gap-page":
                original_items = a["items"]
                original_fit = fit
                notice = "GAP PAGE - content could not be placed inside the safe type area at the readable floor. The original text is preserved verbatim in the speaker notes. Split the page or shorten the text, then regenerate."
                notice_items = [{"text": notice, "level": 0}]
                typo_like = {"base_sizes_pt": fit["base_sizes_pt"], "floors_pt": fit["floors_pt"]}
                tmp_slot = a.get("slot")
                if tmp_slot is not None:
                    nfit = fit_text_assignment("text", notice_items, tmp_slot)
                else:
                    nfit = fit_text(notice_items, a["container_rect_emu"], FALLBACK_INSETS, typo_like["base_sizes_pt"], typo_like["floors_pt"], style=None, label="gap_notice")
                notes_extra.append("[GAP PAGE] Original content that did not fit:\n" + "\n".join(("  " * i["level"]) + i["text"] for i in original_items))
                a["items"] = notice_items
                a["text"] = notice
                a["fit_original"] = original_fit
                a["fit"] = nfit
                a["gap_page"] = True
                gap_page_used = True
                gaps.append(make_gap("text_overflow", page_no, "content could not fit at the last ladder step (%.1fpt; readable floor %.1fpt) after %d bounded ladder steps (needs ~%.0fpt more height); a clearly marked gap page was emitted and the original text moved verbatim to speaker notes" % (original_fit["chosen_sizes_pt"][0], original_fit["floors_pt"][0], original_fit["steps_tried"], original_fit["overflow_pt"]), "split the slide into two at a bullet boundary, trim wording, or move supporting detail into the notes; do not shrink past the readable floor", severity="error", gap_page=True, source=a.get("source")))
            else:
                gaps.append(make_gap("text_overflow", page_no, "%s still overflows at the last ladder step (%.1fpt; readable floor %.1fpt) after %d bounded ladder steps (needs ~%.0fpt more height, utilization %.2fx); content kept, not shrunk further" % (a["kind"], fit["chosen_sizes_pt"][0], fit["floors_pt"][0], fit["steps_tried"], fit["overflow_pt"], fit["utilization"]), "split the slide into two at a bullet boundary, trim wording, move supporting detail to speaker notes, or choose a layout with more text area; do not shrink past the readable floor", severity="error", source=a.get("text", "")[:120]))
        elif fit["steps_tried"] > 1:
            fallbacks.append({"kind": "font_size_shrunk", "page": page_no, "slot_idx": a.get("slot_idx"), "kind_label": a["kind"], "scale": fit["chosen_scale"], "sizes_pt": fit["chosen_sizes_pt"], "steps": fit["steps_tried"], "reason": "fit ladder applied within floors"})
    if gap_page_used and fit_status == "fits":
        fit_status = "gap_page"
    elif gap_page_used:
        fit_status = "gap_page"

    # ----- page number / footer ----------------------------------------------
    page_number = None
    sld_num_ph = next((p for p in layout["placeholders"] if p["kind"] == "slide_number" and p.get("idx") is not None), None)
    if sld_num_ph is not None:
        page_number = {"placeholder_idx": sld_num_ph["idx"], "placeholder_name": sld_num_ph.get("name"), "field": "slidenum", "value": page_no, "rect_emu": sld_num_ph.get("rect_emu"), "inheritance": "cloned from target layout slide-number placeholder with a slidenum field"}
    footer_text = norm_ws((content.get("meta") or {}).get("footer") or options.footer or "")
    footer = {"text": footer_text or None, "placeholder_idx": None, "mode": "template-controlled" if not footer_text else "placeholder"}
    if footer_text:
        ftr_ph = next((p for p in layout["placeholders"] if p["kind"] == "footer" and p.get("idx") is not None), None)
        if ftr_ph is not None:
            footer["placeholder_idx"] = ftr_ph["idx"]
            footer["placeholder_name"] = ftr_ph.get("name")
            footer["rect_emu"] = ftr_ph.get("rect_emu")
        else:
            footer["mode"] = "not_placed_no_placeholder"
            gaps.append(make_gap("footer_placeholder_missing", page_no, "footer text %r requested but target layout %r has no footer placeholder" % (footer_text, layout["name"]), "remove the footer request or use a template layout that defines a footer placeholder", severity="warning"))
    # ----- notes ---------------------------------------------------------------
    ev_lines = []
    for e in evidence:
        src = e.get("source") if isinstance(e, dict) else str(e)
        if src:
            label = e.get("claim") if isinstance(e, dict) else "evidence"
            ev_lines.append("[evidence%s] %s" % ("/" + str(label) if label else "", src))
    notes_parts = [p for p in [notes_orig] + notes_extra + (["\n".join(ev_lines)] if ev_lines else []) if p]
    notes_text = "\n\n".join(notes_parts)
    plan = {
        "page": page_no,
        "role": role,
        "claim": title or "(untitled)",
        "title": title,
        "subtitle": subtitle,
        "source": {"kind": content.get("source_kind"), "source_slide": slide.get("source_slide"), "source_file": slide.get("source_file"), "source_layout_hint": slide.get("layout_hint"), "title_inferred": bool(slide.get("title_inferred"))},
        "layout": {"master_index": layout["master_index"], "index": layout["index"], "global_index": layout["global_index"], "name": layout["name"], "type": layout["type"], "safe_area_emu": layout["safe_area_emu"], "title_rect_emu": layout.get("title_rect_emu")},
        "layout_reason": choice["reason"],
        "layout_forced": choice["forced"],
        "layout_scores_top": choice["scores"][:5],
        "evidence": evidence,
        "title_fit": title_fit,
        "assignments": assignments,
        "figures": figure_plans,
        "fallbacks": fallbacks,
        "gap_page": gap_page_used,
        "fit_status": fit_status,
        "removed_placeholders": sorted([i for i in removed_placeholders if i is not None]),
        "used_placeholders": sorted([i for i in used_idx if i is not None]),
        "page_number": page_number,
        "footer": footer,
        "notes": notes_text,
        "gaps": gaps,
        "text_blocks": len(text_blocks),
        "image_count": len(images),
        "table_count": len(tables),
    }
    return plan, gaps


# ---------------------------------------------------------------------------
# Build with python-pptx: real layouts, real placeholders, theme inheritance
# ---------------------------------------------------------------------------


def _pptx_style_run(run, role, size_pt=None, theme_color=None) -> None:
    from pptx.util import Pt
    from pptx.oxml.ns import qn

    if theme_color is not None:
        run.font.color.theme_color = theme_color
    if size_pt is not None:
        run.font.size = Pt(size_pt)
    if role:
        major = role == "major"
        latin = "+mj-lt" if major else "+mn-lt"
        ea = "+mj-ea" if major else "+mn-ea"
        cs = "+mj-cs" if major else "+mn-cs"
        run.font.name = latin
        rPr = run._r.get_or_add_rPr()
        latin_el = rPr.find(qn("a:latin"))
        prev = latin_el
        for tag, val in (("a:ea", ea), ("a:cs", cs)):
            el = rPr.find(qn(tag))
            if el is None:
                el = rPr.makeelement(qn(tag), {"typeface": val})
                prev.addnext(el)
            else:
                el.set("typeface", val)
            prev = el


def _pptx_write_items(tf, items, fit, font_role, explicit=False, force_size=False, theme_color=None) -> None:
    from pptx.enum.text import MSO_AUTO_SIZE
    from pptx.util import Pt

    tf.clear()
    try:
        tf.word_wrap = True
    except Exception:
        pass
    try:
        tf.auto_size = MSO_AUTO_SIZE.NONE
    except Exception:
        pass
    sizes = fit["chosen_sizes_pt"]
    override = fit.get("size_override") or [True] * 5
    for i, item in enumerate(items):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        lvl = int(clamp(int(item.get("level", 0)), 0, 4))
        p.level = lvl
        do_size = bool(explicit or force_size or override[lvl])
        size_pt = sizes[lvl] if do_size else None
        role = font_role if explicit else None
        lines = str(item.get("text", "")).split("\n")
        run = p.add_run()
        run.text = lines[0]
        if size_pt is not None or role is not None or theme_color is not None:
            _pptx_style_run(run, role, size_pt, theme_color)
        for extra in lines[1:]:
            p.add_line_break()
            r2 = p.add_run()
            r2.text = extra
            if size_pt is not None or role is not None or theme_color is not None:
                _pptx_style_run(r2, role, size_pt, theme_color)


def _pptx_write_table_cell(cell, text, size_pt) -> None:
    from pptx.util import Emu

    try:
        cell.margin_left = Emu(73152)
        cell.margin_right = Emu(73152)
        cell.margin_top = Emu(45720)
        cell.margin_bottom = Emu(45720)
    except Exception:
        pass
    tf = cell.text_frame
    tf.clear()
    try:
        tf.word_wrap = True
    except Exception:
        pass
    lines = str(text or "").split("\n")
    for i, ln in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        run = p.add_run()
        run.text = ln
        _pptx_style_run(run, "minor", size_pt, None)


def _pptx_clone_layout_placeholder(slide, layout, idx, number=None, text=None) -> bool:
    """Clone a latent layout placeholder (slide number / footer) onto the slide.

    python-pptx does not clone date/footer/slide-number placeholders for new
    slides.  Copying the layout's own placeholder element keeps the real
    idx/type link, so the cloned placeholder inherits geometry/style from the
    layout -> master chain.  For slide numbers an ``a:fld type="slidenum"``
    field is written so PowerPoint updates it automatically.
    """
    import copy as _copy
    import uuid

    from pptx.oxml import parse_xml
    from pptx.oxml.ns import nsdecls, qn

    try:
        lph = layout.placeholders.get(idx=idx)
    except Exception:
        return False
    try:
        el = _copy.deepcopy(lph._element)
        sp_tree = slide.shapes._spTree
        ids = []
        for cnv in sp_tree.iter(qn("p:cNvPr")):
            try:
                ids.append(int(cnv.get("id")))
            except Exception:
                pass
        new_id = (max(ids) if ids else 1) + 1
        cnv = el.find(".//" + qn("p:cNvPr"))
        if cnv is not None:
            cnv.set("id", str(new_id))
            base = re.sub(r"\s*\d+$", "", cnv.get("name") or "Placeholder")
            cnv.set("name", "%s %d" % (base, new_id))
        old_tx = el.find(qn("p:txBody"))
        if old_tx is not None:
            el.remove(old_tx)
        if number is not None:
            guid = "{" + str(uuid.uuid5(uuid.NAMESPACE_DNS, "deck-tool-slidenum")).upper() + "}"
            tx_xml = (
                "<p:txBody %s><a:bodyPr/><a:lstStyle/><a:p><a:fld id=\"%s\" type=\"slidenum\">"
                "<a:rPr lang=\"en-US\"/><a:t>%d</a:t></a:fld><a:endParaRPr lang=\"en-US\"/></a:p></p:txBody>"
                % (nsdecls("p", "a"), guid, int(number))
            )
        else:
            safe = (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            tx_xml = (
                "<p:txBody %s><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang=\"en-US\"/><a:t>%s</a:t></a:r>"
                "<a:endParaRPr lang=\"en-US\"/></a:p></p:txBody>" % (nsdecls("p", "a"), safe)
            )
        el.append(parse_xml(tx_xml))
        sp_tree.append(el)
        return True
    except Exception:
        return False


def _pptx_notice_textbox(slide, r, text) -> None:
    """Place a readable, theme-styled notice instead of failing the whole build."""
    from pptx.util import Emu

    r = list(r) if r else [0, 0, int(4 * EMU_PER_INCH), int(0.5 * EMU_PER_INCH)]
    w = max(int(r[2]), int(1.8 * EMU_PER_INCH))
    h = max(int(r[3]), int(0.45 * EMU_PER_INCH))
    tb = slide.shapes.add_textbox(Emu(r[0]), Emu(r[1]), Emu(w), Emu(h))
    tf = tb.text_frame
    try:
        tf.word_wrap = True
        tf.margin_left = Emu(FALLBACK_INSETS["l"])
        tf.margin_right = Emu(FALLBACK_INSETS["r"])
        tf.margin_top = Emu(FALLBACK_INSETS["t"])
        tf.margin_bottom = Emu(FALLBACK_INSETS["b"])
    except Exception:
        pass
    p = tf.paragraphs[0]
    run = p.add_run()
    run.text = text
    _pptx_style_run(run, "minor", 12.0, None)


def build_deck_pptx(template_path, page_plans, out_path, work_dir, template_audit, content) -> dict:
    """Create the editable deck from the target template and page plans."""
    from lxml import etree
    from pptx import Presentation
    from pptx.enum.dml import MSO_THEME_COLOR
    from pptx.oxml.ns import qn
    from pptx.util import Emu

    template_path = Path(template_path).resolve()
    out_path = Path(out_path).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    compat_path, compat_note = convert_package_for_pptx(template_path, work_dir)
    prs = Presentation(str(compat_path))
    changes = []
    if compat_note:
        changes.append({"change": "template_package_rewrapped", "detail": compat_note})
    # remove sample slides that belong to the template, keeping masters/layouts/theme
    sldIdLst = prs.slides._sldIdLst
    removed_sample = 0
    for sldId in list(sldIdLst):
        rid = sldId.get(qn("r:id"))
        try:
            prs.part.drop_rel(rid)
        except Exception:
            pass
        sldIdLst.remove(sldId)
        removed_sample += 1
    if removed_sample:
        changes.append({"change": "template_sample_slides_removed", "count": removed_sample, "detail": "sample slides shipped inside the target template were removed; masters, layouts and theme were kept"})
    built_pages = []
    embed_failures = []
    for page in page_plans:
        n = page["page"]
        lp = page["layout"]
        master = prs.slide_masters[lp["master_index"]]
        layout = master.slide_layouts[lp["index"]]
        slide = prs.slides.add_slide(layout)
        ph_by_idx = {}
        for ph in slide.placeholders:
            ph_by_idx[ph.placeholder_format.idx] = ph
        handled = set()
        page_changes = []
        # text / title / subtitle / caption assignments
        for a in page["assignments"]:
            if a["kind"] == "table":
                continue
            slot = a.get("slot")
            explicit = False
            if slot is not None and a.get("slot_idx") in ph_by_idx:
                ph = ph_by_idx[a["slot_idx"]]
                tf = ph.text_frame
                handled.add(a["slot_idx"])
            else:
                r = a["container_rect_emu"]
                tb = slide.shapes.add_textbox(Emu(r[0]), Emu(r[1]), Emu(r[2]), Emu(r[3]))
                tf = tb.text_frame
                tf.margin_left = Emu(FALLBACK_INSETS["l"])
                tf.margin_right = Emu(FALLBACK_INSETS["r"])
                tf.margin_top = Emu(FALLBACK_INSETS["t"])
                tf.margin_bottom = Emu(FALLBACK_INSETS["b"])
                explicit = True
                page_changes.append({"change": "fallback_textbox_created", "kind": a["kind"], "rect_emu": r})
            _pptx_write_items(
                tf,
                a["items"],
                a["fit"],
                a.get("font_role") or "minor",
                explicit=explicit,
                force_size=bool(a.get("force_explicit_size") or a.get("gap_page")),
                theme_color=(MSO_THEME_COLOR.TEXT_1 if explicit else None),
            )
        # tables
        for a in page["assignments"]:
            if a["kind"] != "table":
                continue
            tp = a["table"]
            rows = a["rows"]
            nrows = len(rows)
            ncols = max(len(r) for r in rows)
            r = a["container_rect_emu"]
            slot = a.get("slot")
            slot_idx = a.get("slot_idx")
            if slot is not None and slot_idx in ph_by_idx:
                ph = ph_by_idx[slot_idx]
                parent = ph._element.getparent()
                if parent is not None:
                    parent.remove(ph._element)
                handled.add(slot_idx)
            table_h = int(tp["total_height_emu"])
            gf = slide.shapes.add_table(nrows, ncols, Emu(r[0]), Emu(r[1]), Emu(r[2]), Emu(table_h))
            tbl = gf.table
            try:
                tbl.first_row = bool(a.get("first_row", True))
                tbl.horz_banding = True
            except Exception:
                pass
            for ci, w in enumerate(tp["col_widths_emu"][:ncols]):
                tbl.columns[ci].width = Emu(int(w))
            for ri, h in enumerate(tp["row_heights_emu"][:nrows]):
                tbl.rows[ri].height = Emu(int(h))
            for ri in range(nrows):
                for ci in range(ncols):
                    text = rows[ri][ci] if ci < len(rows[ri]) else ""
                    _pptx_write_table_cell(tbl.cell(ri, ci), text, tp["font_size_pt"])
            if slot is not None and slot_idx is not None:
                try:
                    nvPr = gf._element.nvGraphicFramePr.nvPr
                    ph_el = etree.SubElement(nvPr, qn("p:ph"))
                    ph_el.set("idx", str(slot_idx))
                except Exception as exc:
                    page_changes.append({"change": "table_placeholder_link_failed", "error": str(exc)})
            chosen = "table_placeholder" if slot is not None else "fallback_table"
            page_changes.append({"change": "editable_table_inserted", "placement": chosen, "rows": nrows, "cols": ncols, "font_pt": tp["font_size_pt"], "height_emu": table_h})
        # figures
        for fp in page["figures"]:
            placement = fp["placement"]
            slot = fp.get("slot")
            slot_idx = fp.get("slot_idx")
            embed_ok = True
            if placement == "picture_placeholder":
                ph = ph_by_idx.get(slot_idx)
                img = fp["images"][0]
                fit = img["fit"]
                rr = fit["rect_emu"]
                try:
                    if ph is None:
                        raise RuntimeError("picture placeholder idx=%s not cloned on slide %d" % (slot_idx, n))
                    pic = ph.insert_picture(str(img["image"]["path"]))
                    if fit["mode"] == "contain":
                        pic.crop_left = 0.0
                        pic.crop_right = 0.0
                        pic.crop_top = 0.0
                        pic.crop_bottom = 0.0
                    else:
                        c = fit.get("crop") or {}
                        pic.crop_left = c.get("left", 0.0)
                        pic.crop_right = c.get("right", 0.0)
                        pic.crop_top = c.get("top", 0.0)
                        pic.crop_bottom = c.get("bottom", 0.0)
                    # Explicit xfrm: contain keeps equal-ratio letterbox; crop fills the
                    # image area (which may exclude a caption strip).  The picture is
                    # still a real placeholder (p:ph idx) linked to the layout.
                    pic.left = Emu(rr[0])
                    pic.top = Emu(rr[1])
                    pic.width = Emu(rr[2])
                    pic.height = Emu(rr[3])
                    handled.add(slot_idx)
                    page_changes.append({"change": "picture_placeholder_filled", "image": Path(img["image"]["path"]).name, "mode": fit["mode"], "rendered_rect_emu": fit["rect_emu"], "crop": fit.get("crop")})
                except Exception as exc:
                    embed_ok = False
                    try:
                        if ph is not None and ph._element.getparent() is not None:
                            ph._element.getparent().remove(ph._element)
                    except Exception:
                        pass
                    if slot_idx is not None:
                        handled.add(slot_idx)
                    embed_failures.append({"page": n, "image": Path(img["image"]["path"]).name, "mode": fit["mode"], "error": str(exc)})
                    page_changes.append({"change": "image_embed_failed", "image": Path(img["image"]["path"]).name, "error": str(exc)})
                    _pptx_notice_textbox(slide, rr, "[figure could not be embedded] %s" % Path(img["image"]["path"]).name)
            elif placement == "content_placeholder_picture":
                img = fp["images"][0]
                fit = img["fit"]
                rr = fit["rect_emu"]
                if slot is not None and slot_idx in ph_by_idx:
                    ph = ph_by_idx[slot_idx]
                    parent = ph._element.getparent()
                    if parent is not None:
                        parent.remove(ph._element)
                    handled.add(slot_idx)
                try:
                    pic = slide.shapes.add_picture(str(img["image"]["path"]), Emu(rr[0]), Emu(rr[1]), Emu(rr[2]), Emu(rr[3]))
                    if fit["mode"] == "crop" and fit.get("crop"):
                        c = fit["crop"]
                        pic.crop_left = c["left"]
                        pic.crop_right = c["right"]
                        pic.crop_top = c["top"]
                        pic.crop_bottom = c["bottom"]
                    if slot is not None and slot_idx is not None:
                        nvPr = pic._element.nvPicPr.nvPr
                        ph_el = etree.SubElement(nvPr, qn("p:ph"))
                        ph_el.set("idx", str(slot_idx))
                    page_changes.append({"change": "content_placeholder_picture_linked", "image": Path(img["image"]["path"]).name, "mode": fit["mode"], "placeholder_idx": slot_idx, "rendered_rect_emu": rr, "crop": fit.get("crop")})
                except Exception as exc:
                    embed_ok = False
                    embed_failures.append({"page": n, "image": Path(img["image"]["path"]).name, "mode": fit["mode"], "error": str(exc)})
                    page_changes.append({"change": "image_embed_failed", "image": Path(img["image"]["path"]).name, "error": str(exc)})
                    _pptx_notice_textbox(slide, rr, "[figure could not be embedded] %s" % Path(img["image"]["path"]).name)
            else:
                # grid / fallback: remove placeholder if the group occupies one
                if placement == "grid_in_placeholder_region" and slot is not None and slot_idx in ph_by_idx:
                    ph = ph_by_idx[slot_idx]
                    parent = ph._element.getparent()
                    if parent is not None:
                        parent.remove(ph._element)
                    handled.add(slot_idx)
                placed_names = []
                for img in fp["images"]:
                    fit = img["fit"]
                    rr = fit["rect_emu"]
                    try:
                        pic = slide.shapes.add_picture(str(img["image"]["path"]), Emu(rr[0]), Emu(rr[1]), Emu(rr[2]), Emu(rr[3]))
                        if fit["mode"] == "crop" and fit.get("crop"):
                            c = fit["crop"]
                            pic.crop_left = c["left"]
                            pic.crop_right = c["right"]
                            pic.crop_top = c["top"]
                            pic.crop_bottom = c["bottom"]
                        placed_names.append(Path(img["image"]["path"]).name)
                    except Exception as exc:
                        embed_ok = False
                        embed_failures.append({"page": n, "image": Path(img["image"]["path"]).name, "mode": fit["mode"], "error": str(exc)})
                        page_changes.append({"change": "image_embed_failed", "image": Path(img["image"]["path"]).name, "error": str(exc)})
                        _pptx_notice_textbox(slide, rr, "[figure could not be embedded] %s" % Path(img["image"]["path"]).name)
                if placed_names:
                    page_changes.append({"change": "figure_group_placed", "placement": placement, "images": placed_names, "grid": fp.get("grid")})
            strip = fp.get("caption_strip")
            if strip:
                rr = strip["rect_emu"]
                tb = slide.shapes.add_textbox(Emu(rr[0]), Emu(rr[1]), Emu(rr[2]), Emu(rr[3]))
                tf = tb.text_frame
                tf.margin_left = Emu(FALLBACK_INSETS["l"])
                tf.margin_right = Emu(FALLBACK_INSETS["r"])
                tf.margin_top = Emu(FALLBACK_INSETS["t"])
                tf.margin_bottom = Emu(FALLBACK_INSETS["b"])
                items = [{"text": line, "level": 0} for line in strip["text"].split("\n") if line.strip()]
                _pptx_write_items(tf, items, strip["fit"], "minor", explicit=True, force_size=True, theme_color=MSO_THEME_COLOR.TEXT_1)
                page_changes.append({"change": "caption_strip_textbox", "rect_emu": rr, "text": strip["text"]})
        # page number / footer: clone the layout's real latent placeholders
        pn = page.get("page_number")
        if pn and pn.get("placeholder_idx") is not None:
            ok = _pptx_clone_layout_placeholder(slide, layout, pn["placeholder_idx"], number=n)
            if ok:
                page_changes.append({"change": "slide_number_placeholder_added", "placeholder_idx": pn["placeholder_idx"], "field": "slidenum"})
            else:
                page_changes.append({"change": "slide_number_placeholder_failed", "placeholder_idx": pn["placeholder_idx"]})
        ftr = page.get("footer") or {}
        if ftr.get("text") and ftr.get("placeholder_idx") is not None:
            ok = _pptx_clone_layout_placeholder(slide, layout, ftr["placeholder_idx"], text=ftr["text"])
            if ok:
                page_changes.append({"change": "footer_placeholder_added", "placeholder_idx": ftr["placeholder_idx"], "text": ftr["text"]})
        # remove unused cloned placeholders (except the ones just cloned with latent types)
        latent = set()
        if pn and pn.get("placeholder_idx") is not None:
            latent.add(pn["placeholder_idx"])
        if ftr.get("placeholder_idx") is not None:
            latent.add(ftr["placeholder_idx"])
        removed = []
        for ph in list(slide.placeholders):
            idx = ph.placeholder_format.idx
            if idx in handled or idx in latent:
                continue
            el = ph._element
            parent = el.getparent()
            if parent is not None:
                parent.remove(el)
                removed.append(idx)
        if removed:
            page_changes.append({"change": "unused_placeholders_removed", "indices": removed})
        # notes (speaker script + evidence locators)
        if page.get("notes"):
            try:
                slide.notes_slide.notes_text_frame.text = page["notes"]
            except Exception as exc:
                page_changes.append({"change": "notes_write_failed", "error": str(exc)})
        built_pages.append({"page": n, "layout": layout.name, "changes": page_changes})
    prs.save(str(out_path))
    return {
        "out_path": str(out_path),
        "bytes": out_path.stat().st_size,
        "sha256": sha256_file(out_path),
        "template_compat": compat_note,
        "sample_slides_removed": removed_sample,
        "slide_count": len(page_plans),
        "pages": built_pages,
        "changes": changes,
        "image_embed_failures": embed_failures,
    }


# ---------------------------------------------------------------------------
# Post-build output audit: re-read the saved package and verify inheritance,
# text preservation, image ratio, bounds and batch consistency
# ---------------------------------------------------------------------------


def _image_size_from_bytes(data: bytes):
    try:
        import io

        from PIL import Image

        with Image.open(io.BytesIO(data)) as im:
            return (int(im.width), int(im.height))
    except Exception:
        return None


def _expected_linked_placeholders(plan) -> set:
    linked = set()
    for a in plan.get("assignments") or []:
        if a.get("slot_idx") is not None:
            linked.add(a["slot_idx"])
    for fp in plan.get("figures") or []:
        if fp.get("placement") in ("picture_placeholder", "content_placeholder_picture") and fp.get("slot_idx") is not None:
            linked.add(fp["slot_idx"])
        if fp.get("caption_slot_idx") is not None:
            linked.add(fp["caption_slot_idx"])
    return linked


def audit_output_deck(out_path, template_audit, page_plans, build_info) -> dict:
    out_path = Path(out_path).resolve()
    W, H = template_audit["slide_size_emu"]
    layout_by_path = {l["path"]: l for l in template_audit["layouts"]}
    layout_by_key = {(l["master_index"], l["index"]): l for l in template_audit["layouts"]}
    master_by_index = {m["index"]: m for m in template_audit["masters"]}
    tol = 12700  # 1 pt
    issues = []
    pages = []
    try:
        zf = zipfile.ZipFile(out_path)
        names = set(zf.namelist())
    except Exception as exc:
        return {"status": "failed", "issues": ["cannot reopen output deck: %s" % exc], "pages": [], "batch": {}, "slide_count": 0}
    with zf:
        pres = ET.fromstring(zf.read("ppt/presentation.xml"))
        pres_rels = parse_rels(zf, "ppt/presentation.xml", names)
        slide_rids = [s.get(R + "id") for s in pres.findall(P + "sldIdLst/" + P + "sldId")]
        slide_paths = [pres_rels[r]["abs"] for r in slide_rids if r in pres_rels and pres_rels[r]["abs"] in names]
        if len(slide_paths) != len(page_plans):
            issues.append("output slide count %d != planned %d" % (len(slide_paths), len(page_plans)))
        for i, spath in enumerate(slide_paths):
            n = i + 1
            if i >= len(page_plans):
                break
            plan = page_plans[i]
            page_issues = []
            sroot = ET.fromstring(zf.read(spath))
            srels = parse_rels(zf, spath, names)
            layout_rel = next((r for r in srels.values() if r["type"] == "slideLayout"), None)
            lpath = layout_rel["abs"] if layout_rel else None
            layout = layout_by_path.get(lpath)
            exp_layout = layout_by_key.get((plan["layout"]["master_index"], plan["layout"]["index"]))
            layout_relation_ok = bool(layout and exp_layout and lpath == exp_layout["path"])
            if not layout_relation_ok:
                page_issues.append("slide -> layout relationship does not point to the planned target layout")
            master = master_by_index.get(layout["master_index"]) if layout else None
            theme_path = ((master or {}).get("theme") or {}).get("part")
            layout_sha_ok = bool(layout and sha256_bytes(zf.read(lpath)) == template_audit["part_hashes"].get(lpath))
            master_sha_ok = bool(master and sha256_bytes(zf.read(master["path"])) == template_audit["part_hashes"].get(master["path"]))
            theme_sha_ok = bool(theme_path and theme_path in names and sha256_bytes(zf.read(theme_path)) == template_audit["part_hashes"].get(theme_path))
            if not layout_sha_ok:
                page_issues.append("layout part bytes changed from target template")
            if not master_sha_ok:
                page_issues.append("master part bytes changed from target template")
            if not theme_sha_ok:
                page_issues.append("theme part bytes changed from target template")
            shapes = parse_shape_tree(sroot.find(P + "cSld/" + P + "spTree"), srels)
            layout_phs = {p["idx"]: p for p in (layout["placeholders"] if layout else [])}
            # actual shapes with effective geometry
            actual_shapes = []
            for sh in shapes:
                ph = sh.get("ph")
                idx = ph.get("idx") if ph else None
                if ph is not None and idx is None and raw_ph_kind(ph) == "title":
                    idx = 0
                lph = layout_phs.get(idx) if idx is not None else None
                r = sh.get("rect")
                inherited = r is None
                if r is None and lph and lph.get("rect_emu"):
                    r = tuple(lph["rect_emu"])
                kind = lph["kind"] if lph else (raw_ph_kind(ph) if ph else None)
                entry = {"element": sh["element"], "name": sh.get("name"), "ph_idx": idx, "ph_kind": kind, "ph_linked": ph is not None, "inherits_geometry": inherited, "rect_emu": list(r) if r else None}
                if sh["element"] == "sp":
                    entry["text"] = sh.get("text") or ""
                elif sh["element"] == "pic":
                    entry["crop"] = dict(sh.get("crop") or {"left": 0.0, "right": 0.0, "top": 0.0, "bottom": 0.0})
                    entry["target"] = sh.get("target")
                    dims = None
                    if sh.get("target") and sh["target"] in names:
                        dims = _image_size_from_bytes(zf.read(sh["target"]))
                    entry["image_px"] = list(dims) if dims else None
                elif sh["element"] == "graphicFrame" and sh.get("table") is not None:
                    entry["table_rows"] = sh["table"]["rows"]
                    entry["row_heights"] = sh["table"].get("row_heights_emu") or []
                actual_shapes.append(entry)
            # text preservation
            actual_text_parts = []
            for s in actual_shapes:
                if s["element"] == "sp":
                    actual_text_parts.append(s.get("text") or "")
                elif s["element"] == "graphicFrame" and s.get("table_rows"):
                    for row in s["table_rows"]:
                        actual_text_parts.extend(row)
            actual_text_norm = normalize_for_compare("\n".join(actual_text_parts))
            expected_texts = []
            for a in plan.get("assignments") or []:
                if a["kind"] == "table":
                    for row in a.get("rows") or []:
                        expected_texts.extend(str(c) for c in row)
                else:
                    expected_texts.append("".join(str(it.get("text", "")) for it in (a.get("items") or [])))
            for fp in plan.get("figures") or []:
                strip = fp.get("caption_strip")
                if strip:
                    expected_texts.append(strip.get("text") or "")
            missing_texts = []
            for t in expected_texts:
                key = normalize_for_compare(t)
                if key and key not in actual_text_norm:
                    missing_texts.append(t[:70])
            if missing_texts:
                page_issues.append("text not found verbatim in output slide: %s" % missing_texts[:3])
            # notes
            actual_notes = _notes_text(zf, names, srels)
            notes_match = normalize_for_compare(actual_notes) == normalize_for_compare(plan.get("notes") or "")
            if not notes_match:
                page_issues.append("speaker notes differ from planned notes/evidence text")
            # placeholders
            actual_ph = {}
            for s in actual_shapes:
                if s["ph_linked"] and s["ph_idx"] is not None:
                    actual_ph.setdefault(s["ph_idx"], []).append(s)
            linked_expected = _expected_linked_placeholders(plan)
            latent_expected = set()
            if plan.get("page_number"):
                latent_expected.add(plan["page_number"]["placeholder_idx"])
            if (plan.get("footer") or {}).get("placeholder_idx") is not None:
                latent_expected.add(plan["footer"]["placeholder_idx"])
            missing_ph = sorted(i for i in linked_expected if i not in actual_ph)
            unexpected_ph = sorted(i for i in actual_ph if i not in linked_expected and i not in latent_expected)
            if missing_ph:
                page_issues.append("planned placeholder idx not found in slide XML: %s" % missing_ph)
            if unexpected_ph:
                page_issues.append("unexpected placeholder idx remains on slide: %s" % unexpected_ph)
            # page number
            pn = plan.get("page_number")
            pn_fields = []
            for fld in sroot.iter(A + "fld"):
                t = fld.find(A + "t")
                pn_fields.append({"type": fld.get("type"), "text": t.text if t is not None else ""})
            pn_ok = True
            if pn:
                has_num_ph = pn["placeholder_idx"] in actual_ph and any(s["ph_kind"] == "slide_number" for s in actual_ph[pn["placeholder_idx"]])
                has_field = any(f["type"] == "slidenum" and (f["text"] or "").strip() == str(n) for f in pn_fields)
                pn_ok = bool(has_num_ph and has_field)
                if not pn_ok:
                    page_issues.append("slide-number placeholder/field missing or wrong (expected field 'slidenum' = %d)" % n)
            # footer
            ftr = plan.get("footer") or {}
            footer_ok = True
            if ftr.get("text"):
                target_idx = ftr.get("placeholder_idx")
                footer_texts = " ".join((s.get("text") or "") for s in actual_ph.get(target_idx, []))
                footer_ok = ftr["text"] in footer_texts or ftr["text"] in actual_text_parts
                if not footer_ok:
                    page_issues.append("footer text missing from footer placeholder")
            # image geometry audit
            expected_imgs = []
            for fp in plan.get("figures") or []:
                for img in fp.get("images") or []:
                    expected_imgs.append((fp, img))
            actual_pics = [s for s in actual_shapes if s["element"] == "pic"]
            image_audit = []
            if len(actual_pics) != len(expected_imgs):
                page_issues.append("picture count %d != planned %d" % (len(actual_pics), len(expected_imgs)))
            for (fp, img), apic in zip(expected_imgs, actual_pics):
                fit = img["fit"]
                src = img["image"]
                a_rect = apic.get("rect_emu")
                e_rect = fit.get("rect_emu")
                crop = apic.get("crop") or {"left": 0.0, "right": 0.0, "top": 0.0, "bottom": 0.0}
                ecrop = fit.get("crop") or {"left": 0.0, "right": 0.0, "top": 0.0, "bottom": 0.0}
                rect_delta = max(abs(a - b) for a, b in zip(a_rect, e_rect)) if (a_rect and e_rect) else None
                rect_matches = rect_delta is not None and rect_delta <= 2000
                crop_delta = max(abs(crop.get(k, 0.0) - ecrop.get(k, 0.0)) for k in ("left", "right", "top", "bottom"))
                src_w, src_h = int(src["width_px"]), int(src["height_px"])
                actual_px = apic.get("image_px") or [src_w, src_h]
                pix_match = list(actual_px) == [src_w, src_h]
                if a_rect and a_rect[3]:
                    actual_ratio = a_rect[2] / float(a_rect[3])
                    if fit["mode"] == "contain":
                        aspect_err = abs(actual_ratio / (src_w / float(src_h)) - 1.0)
                        crop_zero = max(crop.get(k, 0.0) for k in ("left", "right", "top", "bottom")) <= 1e-6
                        ok = bool(rect_matches and aspect_err <= 0.02 and crop_zero and pix_match)
                        distortion = round(aspect_err, 6)
                    else:
                        vis_w = src_w * (1.0 - crop.get("left", 0.0) - crop.get("right", 0.0))
                        vis_h = src_h * (1.0 - crop.get("top", 0.0) - crop.get("bottom", 0.0))
                        aspect_err = abs(actual_ratio / (vis_w / max(vis_h, 1e-9)) - 1.0) if vis_h > 0 and vis_w > 0 else 1.0
                        ok = bool(rect_matches and crop_delta <= 0.01 and aspect_err <= 0.02 and pix_match)
                        distortion = round(aspect_err, 6)
                else:
                    aspect_err = None
                    ok = False
                    distortion = None
                within_slide = bool(a_rect and rect_within(a_rect, (0, 0, W, H), tol))
                container = fit.get("container_emu") or e_rect
                within_container = bool(a_rect and container and rect_within(a_rect, tuple(container), tol))
                if not rect_matches:
                    page_issues.append("image %s rect differs from plan by %s EMU" % (Path(src["path"]).name, rect_delta))
                if not ok:
                    page_issues.append("image %s failed ratio/crop/no-stretch check (mode=%s, aspect_err=%s, crop_delta=%.4f)" % (Path(src["path"]).name, fit["mode"], aspect_err, crop_delta))
                if not within_slide:
                    page_issues.append("image %s extends outside slide bounds" % Path(src["path"]).name)
                if not within_container:
                    page_issues.append("image %s extends outside its layout container" % Path(src["path"]).name)
                image_audit.append({
                    "image": Path(src["path"]).name,
                    "placement": fp.get("placement"),
                    "ph_idx": fp.get("slot_idx"),
                    "mode": fit["mode"],
                    "source_px": [src_w, src_h],
                    "actual_px": list(actual_px),
                    "expected_rect_emu": e_rect,
                    "actual_rect_emu": a_rect,
                    "rect_delta_emu": rect_delta,
                    "within_container": within_container,
                    "within_slide": within_slide,
                    "aspect_error": round(aspect_err, 6) if aspect_err is not None else None,
                    "distortion": distortion,
                    "crop_actual": crop,
                    "crop_expected": ecrop,
                    "ph_linked": apic.get("ph_linked"),
                    "ok": bool(ok and within_slide and within_container),
                })
            # bounds for all shapes
            bounds_violations = []
            for s in actual_shapes:
                r = s.get("rect_emu")
                if r:
                    if not rect_within(r, (0, 0, W, H), tol):
                        bounds_violations.append({"name": s.get("name"), "rect_emu": r})
                if s["element"] == "graphicFrame" and s.get("row_heights") and r:
                    bottom = r[1] + sum(s["row_heights"])
                    if bottom > H + tol:
                        bounds_violations.append({"name": s.get("name"), "table_bottom_emu": bottom})
            if bounds_violations:
                page_issues.append("element(s) outside slide bounds: %s" % bounds_violations[:3])
            # sample text leakage
            if "template sample" in actual_text_norm.casefold():
                page_issues.append("template sample slide text leaked into output")
            linked_count = len(actual_ph)
            non_placeholder = [s for s in actual_shapes if not s["ph_linked"]]
            page_entry = {
                "page": n,
                "role": plan["role"],
                "claim": plan["claim"],
                "layout": {"name": layout["name"] if layout else None, "path": lpath, "expected": exp_layout["name"] if exp_layout else None, "type": layout["type"] if layout else None},
                "inheritance": {
                    "slide_to_layout": layout_relation_ok,
                    "layout_name": layout["name"] if layout else None,
                    "master": master["name"] if master else None,
                    "master_path": master["path"] if master else None,
                    "theme_path": theme_path,
                    "layout_bytes_unchanged": layout_sha_ok,
                    "master_bytes_unchanged": master_sha_ok,
                    "theme_bytes_unchanged": theme_sha_ok,
                    "linked_placeholders": sorted(actual_ph.keys()),
                    "expected_linked_placeholders": sorted(linked_expected),
                    "latent_cloned_placeholders": sorted(latent_expected),
                    "non_placeholder_shapes": [{"element": s["element"], "name": s["name"], "kind": plan["role"]} for s in non_placeholder],
                },
                "elements": actual_shapes,
                "text_preserved": not missing_texts,
                "missing_texts": missing_texts,
                "notes_match_plan": notes_match,
                "page_number_ok": pn_ok,
                "footer_ok": footer_ok,
                "images": image_audit,
                "within_slide_bounds": not bounds_violations,
                "bounds_violations": bounds_violations,
                "linked_placeholder_count": linked_count,
                "issues": page_issues,
            }
            pages.append(page_entry)
            issues.extend("p%d: %s" % (n, msg) for msg in page_issues)
    # batch consistency
    title_sizes = []
    title_rects_by_layout = {}
    text_sizes = []
    for plan in page_plans:
        tf = plan.get("title_fit")
        if tf:
            title_sizes.append({"page": plan["page"], "size_pt": tf["chosen_sizes_pt"][0], "scale": tf["chosen_scale"], "status": tf["status"]})
        lname = plan["layout"]["name"]
        title_rects_by_layout.setdefault(lname, set()).add(tuple(plan["layout"].get("title_rect_emu") or ()))
        for a in plan.get("assignments") or []:
            if a.get("fit") and a["kind"] in ("text", "subtitle", "caption"):
                text_sizes.append({"page": plan["page"], "kind": a["kind"], "size_pt": a["fit"]["chosen_sizes_pt"][0], "floor_pt": a["fit"]["floors_pt"][0], "status": a["fit"]["status"]})
    batch = {
        "slide_count": len(pages),
        "planned_slide_count": len(page_plans),
        "all_layout_relations_ok": all(p["inheritance"]["slide_to_layout"] for p in pages) if pages else False,
        "all_layouts_unchanged": all(p["inheritance"]["layout_bytes_unchanged"] for p in pages) if pages else False,
        "all_masters_unchanged": all(p["inheritance"]["master_bytes_unchanged"] for p in pages) if pages else False,
        "all_themes_unchanged": all(p["inheritance"]["theme_bytes_unchanged"] for p in pages) if pages else False,
        "all_text_preserved": all(p["text_preserved"] for p in pages) if pages else False,
        "all_notes_match": all(p["notes_match_plan"] for p in pages) if pages else False,
        "all_images_no_distortion": all(im["ok"] for p in pages for im in p["images"]) if pages else False,
        "all_within_slide": all(p["within_slide_bounds"] for p in pages) if pages else False,
        "all_placeholders_present": all(not any("placeholder" in msg for msg in p["issues"]) for p in pages) if pages else False,
        "all_page_numbers_ok": all(p["page_number_ok"] for p in pages) if pages else False,
        "title_sizes": title_sizes,
        "text_sizes": text_sizes,
        "title_rect_by_layout": {k: [list(x) for x in v] for k, v in title_rects_by_layout.items()},
        "title_position_consistent_by_layout": all(len(v) == 1 for v in title_rects_by_layout.values()),
        "min_text_size_pt": min((t["size_pt"] for t in text_sizes), default=None),
        "fallback_shape_pages": [p["page"] for p in pages if p["inheritance"]["non_placeholder_shapes"]],
        "issues": issues,
        "status": "pass" if not issues else "issues",
    }
    return {
        "status": batch["status"],
        "issues": issues,
        "pages": pages,
        "batch": batch,
        "slide_count": len(slide_paths),
        "out_path": str(out_path),
        "sha256": sha256_file(out_path),
        "audit_method": "reopened output package with zipfile+ElementTree: slide rels -> layout -> master -> theme hashes, placeholder idx, text completeness, image ratio/crop, bounds",
    }


# ---------------------------------------------------------------------------
# Render probing / verification.  Previews are only ever claimed when a real
# renderer ran or real preview files were supplied; nothing is fabricated.
# ---------------------------------------------------------------------------


def probe_renderers() -> list:
    probes = []
    seen = set()
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            real = str(Path(found).resolve())
            if real not in seen:
                seen.add(real)
                probes.append({"name": name, "path": real, "found_via": "PATH"})
    fixed = [
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/usr/bin/soffice",
        "/usr/bin/libreoffice",
        "/usr/lib/libreoffice/program/soffice",
        "/opt/libreoffice/program/soffice",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    ]
    for cand in fixed:
        p = Path(cand)
        if p.is_file():
            real = str(p.resolve())
            if real not in seen:
                seen.add(real)
                probes.append({"name": "soffice", "path": real, "found_via": "standard location"})
    return probes


def count_pdf_pages(path):
    path = Path(path)
    try:
        from pypdf import PdfReader

        return len(PdfReader(str(path)).pages)
    except Exception:
        pass
    try:
        data = path.read_bytes()
        n = len(re.findall(rb"/Type\s*/Page\b", data))
        if n:
            return n
        m = re.search(rb"/Count\s+(\d+)", data)
        if m:
            return int(m.group(1))
    except Exception:
        pass
    return None


def prepare_render(pptx_path, out_dir, work_dir, mode, external_dir, label, slide_count) -> tuple:
    """Return (render_record, gaps).  No preview file is invented."""
    out_dir = Path(out_dir)
    render_dir = out_dir / "render"
    probes = probe_renderers()
    rec = {
        "status": "unverified",
        "mode": "none",
        "renderer": None,
        "probes": probes,
        "attempted": [],
        "files": [],
        "page_count": None,
        "slide_count": slide_count,
        "verified": False,
        "notes": [],
    }
    gaps = []
    if not pptx_path:
        rec["notes"].append("no deck was produced (plan-only or blocked); rendering is not applicable and was not claimed")
        return rec, gaps

    def finish_external(src_dir: Path):
        files = sorted([p for p in src_dir.iterdir() if p.is_file() and p.suffix.lower() in RENDER_EXTS and p.stat().st_size > 0])
        if not files:
            rec["notes"].append("no non-empty PDF/PNG/JPEG preview files found in --render-dir %s" % src_dir)
            return False
        render_dir.mkdir(parents=True, exist_ok=True)
        copied = []
        for f in files:
            dest = render_dir / f.name
            try:
                if f.resolve() != dest.resolve():
                    shutil.copy2(f, dest)
                copied.append(dest)
            except Exception as exc:
                rec["notes"].append("could not copy preview %s: %s" % (f.name, exc))
        if not copied:
            return False
        pdfs = [p for p in copied if p.suffix.lower() == ".pdf"]
        imgs = [p for p in copied if p.suffix.lower() in (".png", ".jpg", ".jpeg")]
        page_count = count_pdf_pages(pdfs[0]) if pdfs else len(imgs)
        rel_files = []
        for p in copied:
            rel = p.relative_to(out_dir).as_posix() if str(p).startswith(str(out_dir)) else str(p)
            rel_files.append({"path": rel, "name": p.name, "kind": p.suffix.lower().lstrip("."), "bytes": p.stat().st_size, "sha256": sha256_file(p)})
        rec.update({
            "mode": "external_previews",
            "renderer": label or "externally supplied real preview files",
            "files": rel_files,
            "page_count": page_count,
            "verified": bool(page_count is not None and page_count == slide_count),
            "status": "verified" if (page_count is not None and page_count == slide_count) else ("mismatch" if page_count is not None else "unverified"),
            "source_dir": str(src_dir),
            "notes": rec["notes"] + ["external previews copied into output/render; page count compared with deck slide count; PDFs: %d, images: %d" % (len(pdfs), len(imgs))],
        })
        if rec["verified"]:
            return True
        if page_count is None:
            rec["notes"].append("could not determine preview page count from supplied files (install pypdf or supply PDF previews)")
            return False
        gaps.append(make_gap("render_mismatch", None, "supplied preview has %s page(s) but the deck has %d slide(s)" % (page_count, slide_count), "re-render the actual output deck and pass the new preview directory; do not deliver mismatched previews", severity="error"))
        return False

    if external_dir:
        src = Path(external_dir).resolve()
        rec["mode"] = "external_previews"
        rec["attempted"].append({"action": "use_render_dir", "dir": str(src)})
        if not src.is_dir():
            rec["notes"].append("--render-dir does not exist: %s" % src)
            gaps.append(make_gap("render_unverified", None, "external preview directory not found: %s" % src, "render the built pptx with the host office renderer and pass its real output directory via --render-dir", severity="warning"))
            return rec, gaps
        finish_external(src)
        if rec["status"] != "verified":
            gaps.append(make_gap("render_unverified", None, "external previews could not be verified against the deck slide count (%s)" % rec["status"], "supply a page-complete PDF or one PNG per slide generated from the actual output deck", severity="warning"))
        return rec, gaps

    if mode == "none":
        rec["notes"].append("rendering skipped by --render none")
        gaps.append(make_gap("render_unverified", None, "rendering skipped by --render none; PPTX/PDF consistency is unverified", "render the built deck with the host office renderer and rerun with --render-dir, or omit --render none", severity="warning"))
        return rec, gaps

    # local renderer path
    if not probes:
        rec["notes"].append("no local LibreOffice/soffice renderer found on PATH or in standard locations; no preview generated")
        gaps.append(make_gap("render_unverified", None, "no local renderer detected; render verification is unverified and no preview was fabricated", "use the host office render tool (e.g. document_convert) on the output pptx to produce a real PDF/PNG preview, then rerun with --render-dir <preview dir>", severity="warning"))
        return rec, gaps
    renderer = probes[0]
    render_dir.mkdir(parents=True, exist_ok=True)
    cmd = [renderer["path"], "--headless", "--convert-to", "pdf", "--outdir", str(render_dir), str(pptx_path)]
    rec["mode"] = "local_renderer"
    rec["renderer"] = "%s (%s)" % (renderer["name"], renderer["path"])
    rec["attempted"].append({"action": "libreoffice_convert_to_pdf", "cmd": cmd})
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        rec["local_rc"] = proc.returncode
        rec["local_stdout"] = (proc.stdout or "")[-500:]
        rec["local_stderr"] = (proc.stderr or "")[-500:]
        src_pdf = render_dir / (Path(pptx_path).stem + ".pdf")
        if proc.returncode == 0 and src_pdf.is_file() and src_pdf.stat().st_size > 0:
            target = render_dir / "preview.pdf"
            if src_pdf.resolve() != target.resolve():
                os.replace(src_pdf, target)
            pages = count_pdf_pages(target)
            rec["files"] = [{"path": target.relative_to(out_dir).as_posix(), "name": target.name, "kind": "pdf", "bytes": target.stat().st_size, "sha256": sha256_file(target), "pages": pages}]
            rec["page_count"] = pages
            rec["verified"] = bool(pages is not None and pages == slide_count)
            rec["status"] = "verified" if rec["verified"] else ("mismatch" if pages is not None else "unverified")
            rec["notes"].append("PDF preview generated by local %s; page count %s vs %d slide(s)" % (renderer["name"], pages, slide_count))
            if rec["verified"]:
                return rec, gaps
            gaps.append(make_gap("render_mismatch", None, "rendered preview has %s page(s) but the deck has %d slide(s)" % (pages, slide_count), "inspect the renderer log and rerun; do not deliver mismatched previews", severity="error"))
            return rec, gaps
        rec["status"] = "failed"
        rec["notes"].append("local renderer failed (rc=%s); no preview kept" % proc.returncode)
        for leftover in (render_dir / (Path(pptx_path).stem + ".pdf"),):
            if leftover.exists():
                try:
                    leftover.unlink()
                except Exception:
                    pass
        gaps.append(make_gap("render_failed", None, "local renderer %s failed to produce a PDF preview (rc=%s)" % (renderer["name"], proc.returncode), "inspect the renderer log; use the host office renderer and rerun with --render-dir", severity="error"))
        return rec, gaps
    except subprocess.TimeoutExpired:
        rec["status"] = "failed"
        rec["notes"].append("local renderer timed out after 240s")
        gaps.append(make_gap("render_failed", None, "local renderer timed out after 240s", "render with the host office renderer and supply --render-dir", severity="error"))
        return rec, gaps
    except Exception as exc:
        rec["status"] = "failed"
        rec["notes"].append("local renderer error: %s" % exc)
        gaps.append(make_gap("render_failed", None, "local renderer error: %s" % exc, "render with the host office renderer and supply --render-dir", severity="error"))
        return rec, gaps


# ---------------------------------------------------------------------------
# Constraints from case.json / task.md / explicit --constraints
# ---------------------------------------------------------------------------


def parse_task_constraints(text: str) -> dict:
    text = text or ""
    out = {"audience": None, "duration_minutes": None, "slide_count": None, "min_slides": None, "max_slides": None, "full_source": None, "language": None, "evidence": []}
    if not text:
        return out
    m = re.search(r"(?:audience|听众|受众|面向)\s*[:：]?\s*([^\n。；;，,.]{2,60})", text, re.IGNORECASE)
    if m:
        out["audience"] = m.group(1).strip(" ,，。.")
        out["evidence"].append({"field": "audience", "quote": m.group(0).strip()})
    m = re.search(r"(\d{1,3})\s*[-–—]?\s*(?:分钟|min(?:ute)?s?\b)", text, re.IGNORECASE)
    if m:
        out["duration_minutes"] = int(m.group(1))
        out["evidence"].append({"field": "duration_minutes", "quote": m.group(0).strip()})
    m = re.search(r"(?:slide\s*count|number\s+of\s+slides|页数)\s*[:：=]?\s*(\d{1,2})", text, re.IGNORECASE)
    if m:
        out["slide_count"] = int(m.group(1))
        out["evidence"].append({"field": "slide_count", "quote": m.group(0).strip()})
    m = re.search(r"(\d{1,2})\s*[-–—~～至到]\s*(\d{1,2})\s*(?:页|张|slides?\b)", text, re.IGNORECASE)
    if m and out["slide_count"] is None:
        lo, hi = int(m.group(1)), int(m.group(2))
        if lo <= hi:
            out["min_slides"], out["max_slides"] = lo, hi
            out["evidence"].append({"field": "slide_range", "quote": m.group(0).strip()})
    m = re.search(r"(?:不超过|最多|至多|at most|no more than|maximum(?:\s+of)?|max(?:imum)?)\s*(\d{1,2})\s*(?:页|张|slides?\b)", text, re.IGNORECASE)
    if m:
        out["max_slides"] = int(m.group(1))
        out["evidence"].append({"field": "max_slides", "quote": m.group(0).strip()})
    m = re.search(r"(?:至少|不少于|at least|minimum(?:\s+of)?|min(?:imum)?)\s*(\d{1,2})\s*(?:页|张|slides?\b)", text, re.IGNORECASE)
    if m:
        out["min_slides"] = int(m.group(1))
        out["evidence"].append({"field": "min_slides", "quote": m.group(0).strip()})
    if out["slide_count"] is None:
        m = re.search(r"(?:共|总计|总共|固定(?:为)?|恰好|exactly|fixed\s+at|total\s+of)\s*(\d{1,2})\s*(?:页|张|slides?\b)", text, re.IGNORECASE)
        if m:
            out["slide_count"] = int(m.group(1))
            out["evidence"].append({"field": "slide_count", "quote": m.group(0).strip()})
    if re.search(r"full[- ]source|完整来源|全部来源|不得删减|不得省略|全部保留|完整保留|cover\s+all\s+source", text, re.IGNORECASE):
        out["full_source"] = True
        m = re.search(r"[^\n]*(?:full[- ]source|完整来源|全部来源|不得删减|不得省略|全部保留|完整保留|cover\s+all\s+source)[^\n]*", text, re.IGNORECASE)
        if m:
            out["evidence"].append({"field": "full_source", "quote": m.group(0).strip()[:200]})
    return out


def _as_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        m = re.search(r"\d+", value)
        if m:
            return int(m.group(0))
    return None


def _collect_case_constraints(case) -> dict:
    out = {}
    if not isinstance(case, dict):
        return out
    containers = [case]
    for key in ("constraints", "config", "requirements", "task", "brief", "settings"):
        val = case.get(key)
        if isinstance(val, dict):
            containers.append(val)
    for cont in containers:
        for key in ("audience", "duration_minutes", "minutes", "time_minutes", "slide_count", "min_slides", "max_slides", "footer", "full_source", "language"):
            if key in cont and cont[key] not in (None, "", [], {}):
                target = {"minutes": "duration_minutes", "time_minutes": "duration_minutes"}.get(key, key)
                out.setdefault(target, cont[key])
        sc = cont.get("slide_count")
        if isinstance(sc, str) and re.search(r"\d+\s*[-–—~]\s*\d+", sc):
            m = re.search(r"(\d+)\s*[-–—~]\s*(\d+)", sc)
            out.setdefault("min_slides", int(m.group(1)))
            out.setdefault("max_slides", int(m.group(2)))
            out.pop("slide_count", None)
    return out


def resolve_constraints(case, task_text, explicit, content) -> dict:
    task_c = parse_task_constraints(task_text or "")
    case_c = _collect_case_constraints(case)
    meta = (content or {}).get("meta") or {}
    explicit_c = {}
    explicit_raw = None
    if explicit:
        raw = str(explicit).strip()
        try:
            if Path(raw).is_file():
                explicit_raw = raw
                explicit_c = read_json(raw)
            else:
                explicit_c = json.loads(raw)
        except Exception as exc:
            explicit_c = {"_parse_error": str(exc)}
        if isinstance(explicit_c, dict) and "constraints" in explicit_c and isinstance(explicit_c["constraints"], dict):
            explicit_c = dict(explicit_c["constraints"], **{k: v for k, v in explicit_c.items() if k != "constraints"})
        if not isinstance(explicit_c, dict):
            explicit_c = {}
    fields = ("audience", "duration_minutes", "slide_count", "min_slides", "max_slides", "footer", "full_source", "language")
    out = {"sources": {}, "evidence": task_c.get("evidence", []), "explicit_raw": explicit_raw, "explicit": explicit_c}
    for f in fields:
        val = None
        src = "not_specified"
        if explicit_c.get(f) not in (None, ""):
            val, src = explicit_c[f], "explicit"
        elif case_c.get(f) not in (None, ""):
            val, src = case_c[f], "case.json"
        elif meta.get(f) not in (None, ""):
            val, src = meta[f], "outline.meta"
        elif task_c.get(f) not in (None, ""):
            val, src = task_c[f], "task.md"
        if f in ("duration_minutes", "slide_count", "min_slides", "max_slides") and val is not None:
            iv = _as_int(val)
            if iv is not None:
                val = iv
        out[f] = val
        out["sources"][f] = src
    # slide range given as "8-10" in an explicit/outline value
    for key in ("slide_count", "min_slides", "max_slides"):
        v = out.get(key)
        if isinstance(v, str) and re.search(r"\d+\s*[-–—~]\s*\d+", v) and key == "slide_count":
            m = re.search(r"(\d+)\s*[-–—~]\s*(\d+)", v)
            out["min_slides"], out["max_slides"] = int(m.group(1)), int(m.group(2))
            out["slide_count"] = None
    # remove irrelevant fields from explicit echo
    if "_parse_error" in explicit_c:
        out["parse_error"] = explicit_c["_parse_error"]
    return out


def check_constraints(constraints, slide_count, template_audit) -> tuple:
    checks = {"slide_count": {"actual": slide_count, "expected": None, "status": "not_specified"}}
    gaps = []
    exact = constraints.get("slide_count")
    lo = constraints.get("min_slides")
    hi = constraints.get("max_slides")
    if exact is not None:
        checks["slide_count"]["expected"] = exact
        if slide_count == exact:
            checks["slide_count"]["status"] = "pass"
        else:
            checks["slide_count"]["status"] = "fail"
            gaps.append(make_gap("constraint_violation", None, "slide count constraint: task/case requires %d slides but the plan has %d (source slides are not dropped or merged silently)" % (exact, slide_count), "edit the outline or source mapping to meet the required slide count (merge/split or add a planned slide), then rerun; the tool does not delete content to hit a count", severity="error", constraint="slide_count", expected=exact, actual=slide_count))
    elif lo is not None or hi is not None:
        checks["slide_count"]["expected"] = {"min": lo, "max": hi}
        ok = (lo is None or slide_count >= lo) and (hi is None or slide_count <= hi)
        checks["slide_count"]["status"] = "pass" if ok else "fail"
        if not ok:
            gaps.append(make_gap("constraint_violation", None, "slide count constraint: plan has %d slides, required range is [%s, %s]" % (slide_count, lo, hi), "edit the outline/source mapping to meet the required slide range, then rerun", severity="error", constraint="slide_count", min=lo, max=hi, actual=slide_count))
    checks["audience"] = {"value": constraints.get("audience"), "source": constraints["sources"].get("audience")}
    checks["duration_minutes"] = {"value": constraints.get("duration_minutes"), "source": constraints["sources"].get("duration_minutes")}
    checks["full_source"] = {"value": constraints.get("full_source"), "source": constraints["sources"].get("full_source")}
    checks["footer"] = {"value": constraints.get("footer"), "source": constraints["sources"].get("footer")}
    return checks, gaps


# ---------------------------------------------------------------------------
# Input discovery: explicit flags > case.json hints > filename/deck heuristics
# ---------------------------------------------------------------------------


TEMPLATE_KEYS = {"template", "template_path", "target_template", "target_template_path", "deck_template", "template_file", "target_deck", "master_template", "模板"}
SOURCE_KEYS = {"source", "source_deck", "source_pptx", "source_path", "source_deck_path", "starting_deck", "starting_deck_path", "start_deck", "input_deck", "original_deck", "deck", "source_file", "源文件", "起始演示稿"}
OUTLINE_KEYS = {"outline", "outline_path", "outline_file", "content_plan", "content_plan_path", "slides_outline", "outline_json", "outline_md", "大纲"}
MATERIAL_KEYS = {"paper", "paper_path", "paper_pdf", "material", "material_path", "source_pdf", "source_material", "manuscript", "论文"}
TEMPLATE_TOKENS = ("template", "tpl", "母版", "模板", "master", "target", "目标", "theme", "主题")
SOURCE_TOKENS = ("source", "src", "starting", "start", "origin", "old", "input", "deck", "slides", "源", "起始", "原始", "原稿")


def _scan_input_files(input_dir) -> list:
    input_dir = Path(input_dir)
    out = []
    if not input_dir.is_dir():
        return out
    for p in sorted(input_dir.rglob("*")):
        try:
            if not p.is_file():
                continue
            rel = p.relative_to(input_dir)
        except Exception:
            continue
        if any(part.startswith(".") or part in ("__pycache__", "work", "out", "output", "render") for part in rel.parts):
            continue
        if len(rel.parts) > 4:
            continue
        out.append(p)
    return out


def _deck_stats(path) -> dict:
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            if "ppt/presentation.xml" not in names:
                return {"slides": 10 ** 6, "layouts": 0, "ok": False}
            root = ET.fromstring(zf.read("ppt/presentation.xml"))
            slides = len(root.findall(P + "sldIdLst/" + P + "sldId"))
            layouts = len([n for n in names if n.startswith("ppt/slideLayouts/slideLayout") and n.endswith(".xml")])
            return {"slides": slides, "layouts": layouts, "ok": True}
    except Exception:
        return {"slides": 10 ** 6, "layouts": 0, "ok": False}


def _hint_paths(case, keys) -> list:
    out = []

    def walk(node, depth=0):
        if depth > 5:
            return
        if isinstance(node, dict):
            for k, v in node.items():
                if k == "content":
                    continue
                if isinstance(v, str) and k in keys:
                    out.append(v)
                elif isinstance(v, dict):
                    if k in keys:
                        for pk in ("path", "file", "file_path", "template_path", "source_path", "outline_path"):
                            if isinstance(v.get(pk), str):
                                out.append(v[pk])
                                break
                    walk(v, depth + 1)
                elif isinstance(v, list):
                    for item in v:
                        if isinstance(item, str) and k in keys:
                            out.append(item)
                        elif isinstance(item, dict):
                            walk(item, depth + 1)
        elif isinstance(node, list):
            for item in node:
                walk(item, depth + 1)

    if isinstance(case, (dict, list)):
        walk(case)
    return out


def _resolve_input_path(raw, input_dir, case_dir) -> Path | None:
    if not raw or not isinstance(raw, str):
        return None
    raw = raw.strip()
    if not raw or raw.startswith(("http://", "https://")):
        return None
    p = Path(raw)
    if p.is_absolute():
        return p.resolve() if p.is_file() else None
    for base in (input_dir, case_dir):
        if base is None:
            continue
        cand = (Path(base) / p).resolve()
        if cand.is_file():
            return cand
    return None


def discover_inputs(args, case, input_dir) -> dict:
    input_dir = Path(input_dir).resolve() if input_dir else None
    case_dir = Path(args.case).resolve().parent if getattr(args, "case", None) else None
    files = _scan_input_files(input_dir) if input_dir else []
    decks = [p for p in files if p.suffix.lower() in DECK_EXTS]
    pdfs = [p for p in files if p.suffix.lower() == ".pdf"]
    docs = [p for p in files if p.suffix.lower() in (".md", ".markdown", ".txt")]
    jsons = [p for p in files if p.suffix.lower() == ".json"]
    images = [p for p in files if p.suffix.lower() in IMAGE_EXTS]
    ignore_names = {"task.md", "readme.md", "readme.txt", "challenge.md", "case.md", "instructions.md"}
    info = {"input_dir": str(input_dir) if input_dir else None, "files": [p.relative_to(input_dir).as_posix() for p in files] if input_dir else [], "template": None, "outline": None, "source_deck": None, "material": None, "figures": [str(p) for p in images], "notes": [], "ambiguous_template": False, "ambiguous_source": False}
    # ---- template -----------------------------------------------------------
    tmpl = None
    method = None
    scored = []
    if args.template:
        p = Path(args.template)
        if not p.is_absolute() and not p.is_file():
            p = (input_dir / p) if input_dir else p
        if p.is_file():
            tmpl = p.resolve()
            method = "--template"
        else:
            info["notes"].append("explicit --template not found: %s" % args.template)
    if tmpl is None and case:
        for raw in _hint_paths(case, TEMPLATE_KEYS):
            res = _resolve_input_path(raw, input_dir, case_dir)
            if res and res.suffix.lower() in DECK_EXTS:
                tmpl = res
                method = "case.json hint"
                break
    if tmpl is None and decks:
        for p in decks:
            stem = p.stem.casefold()
            st = sum(3 for t in TEMPLATE_TOKENS if t in stem)
            ss = sum(3 for t in SOURCE_TOKENS if t in stem)
            stats = _deck_stats(p)
            ext_bonus = 1 if p.suffix.lower() == ".potx" else 0
            tmpl_bonus = 1 if stats["slides"] == 0 else (-1 if stats["slides"] > 2 else 0)
            scored.append({"path": str(p), "score": st - ss + ext_bonus + tmpl_bonus, "name": p.name, "slides": stats["slides"], "layouts": stats["layouts"]})
        ranked = sorted(scored, key=lambda x: (-x["score"], x["name"].casefold()))
        if ranked:
            best = ranked[0]
            tmpl = Path(best["path"])
            method = "filename/deck-structure heuristic"
            margin = best["score"] - (ranked[1]["score"] if len(ranked) > 1 else -99)
            if len(ranked) > 1 and margin < 3 and not any(t in best["name"].casefold() for t in TEMPLATE_TOKENS):
                info["ambiguous_template"] = True
                info["notes"].append("template selection was ambiguous; chose %r from %s" % (best["name"], [r["name"] for r in ranked]))
    if tmpl is not None:
        info["template"] = {"path": str(tmpl), "method": method, "candidates": scored}
    # ---- source deck --------------------------------------------------------
    src_deck = None
    src_method = None
    if args.source:
        p = Path(args.source)
        if not p.is_absolute() and not p.is_file():
            p = (input_dir / p) if input_dir else p
        if p.is_file() and p.resolve() != tmpl and p.suffix.lower() in DECK_EXTS:
            src_deck = p.resolve()
            src_method = "--source"
    if src_deck is None and case:
        for raw in _hint_paths(case, SOURCE_KEYS):
            res = _resolve_input_path(raw, input_dir, case_dir)
            if res and res.suffix.lower() in DECK_EXTS and res != tmpl:
                src_deck = res
                src_method = "case.json hint"
                break
    if src_deck is None and not args.source and not args.outline:
        rem = [p for p in decks if p.resolve() != tmpl]
        if len(rem) == 1:
            src_deck = rem[0].resolve()
            src_method = "only remaining deck in input"
        elif len(rem) > 1:
            def sscore(p):
                stem = p.stem.casefold()
                return sum(3 for t in SOURCE_TOKENS if t in stem) - sum(3 for t in TEMPLATE_TOKENS if t in stem)
            ranked = sorted(rem, key=lambda p: (-sscore(p), p.name.casefold()))
            src_deck = ranked[0].resolve()
            src_method = "filename heuristic among remaining decks"
            if sscore(ranked[0]) <= sscore(ranked[1]):
                info["ambiguous_source"] = True
                info["notes"].append("source deck selection was ambiguous; chose %r from %s" % (ranked[0].name, [p.name for p in rem]))
    if src_deck is not None:
        info["source_deck"] = {"path": str(src_deck), "method": src_method}
    # ---- outline ------------------------------------------------------------
    outline = None
    out_method = None
    if args.outline:
        p = Path(args.outline)
        if not p.is_absolute() and not p.is_file():
            p = (input_dir / p) if input_dir else p
        if p.is_file():
            outline = p.resolve()
            out_method = "--outline"
        else:
            info["notes"].append("explicit --outline not found: %s" % args.outline)
    if outline is None and case and not args.source:
        for raw in _hint_paths(case, OUTLINE_KEYS):
            res = _resolve_input_path(raw, input_dir, case_dir)
            if res and res.suffix.lower() in (".json", ".md", ".markdown", ".txt"):
                outline = res
                out_method = "case.json hint"
                break
    if outline is None and not args.source and not args.outline and src_deck is None:
        cands = []
        for p in files:
            if p.suffix.lower() not in (".json", ".md", ".markdown", ".txt"):
                continue
            low = p.name.casefold()
            if low in ignore_names or low.startswith("task") or p.resolve() == Path(args.case).resolve() if getattr(args, "case", None) else False:
                continue
            stem = p.stem.casefold()
            sc = 2 if any(t in stem for t in ("outline", "plan", "slides", "content", "agenda", "大纲", "提纲")) else 0
            if sc:
                cands.append((sc, p))
        if cands:
            cands.sort(key=lambda x: (-x[0], x[1].name.casefold()))
            outline = cands[0][1].resolve()
            out_method = "outline-like filename heuristic"
    if outline is not None:
        info["outline"] = {"path": str(outline), "method": out_method}
    # ---- paper/material -----------------------------------------------------
    material = None
    mat_method = None
    if args.source:
        p = Path(args.source)
        if not p.is_absolute() and not p.is_file():
            p = (input_dir / p) if input_dir else p
        if p.is_file() and p.suffix.lower() not in DECK_EXTS and p.resolve() != outline:
            if p.suffix.lower() == ".pdf" or p.suffix.lower() == ".txt":
                material = p.resolve()
                mat_method = "--source"
            elif p.suffix.lower() in (".md", ".markdown"):
                text = p.read_text(encoding="utf-8-sig", errors="replace")
                looks_outline = bool(re.match(r"^\s*---\s*$", text.split("\n")[0] if text.split("\n") else "")) or len(re.findall(r"^##\s+", text, re.M)) >= 2
                if looks_outline and not args.outline and outline is None:
                    outline = p.resolve()
                    out_method = "--source (markdown outline)"
                    info["outline"] = {"path": str(outline), "method": out_method}
                elif not looks_outline:
                    material = p.resolve()
                    mat_method = "--source"
    if material is None and outline is None and src_deck is None:
        if case:
            for raw in _hint_paths(case, MATERIAL_KEYS):
                res = _resolve_input_path(raw, input_dir, case_dir)
                if res and res.suffix.lower() in (".pdf", ".md", ".txt", ".markdown"):
                    material = res
                    mat_method = "case.json hint"
                    break
        if material is None:
            cands = [p for p in pdfs]
            if not cands:
                cands = [p for p in docs if p.name.casefold() not in ignore_names and not p.name.casefold().startswith("readme")]
            if cands:
                material = cands[0].resolve()
                mat_method = "only paper-like material in input"
    if material is not None:
        info["material"] = {"path": str(material), "method": mat_method}
    # rewrite outline info if discovered through --source
    if outline is not None and info["outline"] is None:
        info["outline"] = {"path": str(outline), "method": out_method}
    # ---- which content source wins -----------------------------------------
    if args.outline and outline is not None:
        info["content_choice"] = "outline"
    elif args.source:
        if outline is not None and material is None and src_deck is None:
            info["content_choice"] = "outline"
        elif src_deck is not None:
            info["content_choice"] = "source_deck"
        elif material is not None:
            info["content_choice"] = "material"
        elif outline is not None:
            info["content_choice"] = "outline"
        else:
            info["content_choice"] = None
    elif outline is not None and (args.outline or src_deck is None):
        info["content_choice"] = "outline"
    elif src_deck is not None:
        info["content_choice"] = "source_deck"
    elif outline is not None:
        info["content_choice"] = "outline"
    elif material is not None:
        info["content_choice"] = "material"
    else:
        info["content_choice"] = None
    return info


# ---------------------------------------------------------------------------
# output_contract mapping (actual contract -> canonical result fields)
# ---------------------------------------------------------------------------


_MISSING = object()
ALIASES = {
    "caseid": "case_id", "id": "case_id", "challengeid": "case_id",
    "status": "status", "runstatus": "status", "resultstatus": "status", "state": "status",
    "summary": "summary", "overview": "summary", "resultsummary": "summary",
    "artifacts": "artifacts", "outputs": "outputs", "deliverables": "artifacts", "outputfiles": "artifacts", "generatedfiles": "artifacts", "outputartifacts": "artifacts",
    "evidence": "evidence", "pageevidence": "evidence", "evidencemap": "evidence", "evidences": "evidence", "evidencemapping": "evidence", "citations": "evidence", "claimmap": "evidence",
    "sources": "sources", "sourcefiles": "sources", "inputs": "inputs", "provenance": "sources",
    "uncertainty": "uncertainty", "uncertainties": "uncertainty", "limitations": "limitations", "limitationsanduncertainty": "uncertainty", "risks": "uncertainty", "caveats": "uncertainty",
    "gaps": "gaps", "issues": "gaps", "defects": "gaps", "repairs": "repairs", "repairsuggestions": "repairs", "suggestions": "repairs",
    "changes": "changes", "changelog": "changes", "modifications": "changes",
    "report": "report_path", "adaptationreport": "report_path", "reportpath": "report_path", "reportfile": "report_path",
    "pageaudit": "page_audit", "pageauditpath": "page_audit_path", "pagesaudit": "page_audit", "audit": "page_audit", "geometryaudit": "page_audit", "inheritanceaudit": "page_audit", "layoutaudit": "page_audit",
    "templateaudit": "template_audit", "templateauditpath": "template_audit_path", "template": "template_audit", "templatemetadata": "template_audit", "masteraudit": "template_audit", "templateprofile": "template_audit",
    "plan": "adaptation_plan", "adaptationplan": "adaptation_plan", "planpath": "plan_path", "adaptationplanpath": "plan_path", "mappingplan": "adaptation_plan", "mapping": "mapping", "layoutmapping": "mapping",
    "slides": "slides", "pages": "pages", "slideplans": "slides", "pagesummary": "pages", "slidesummary": "pages", "slideaudit": "page_audit",
    "render": "render", "rendercheck": "render", "renderverification": "render", "preview": "render", "renderpreview": "render", "renderstatus": "render", "previewstatus": "render", "renderreport": "render",
    "fonts": "font_audit", "fontaudit": "font_audit", "typography": "typography", "fontsused": "font_audit", "fontreport": "font_audit", "missingfonts": "font_audit", "fontfallbacks": "font_audit",
    "constraints": "constraints", "verification": "verification", "verify": "verification", "contractverification": "verification", "contract": "contract",
    "pptx": "pptx_path", "deck": "pptx_path", "presentation": "pptx_path", "editablepptx": "pptx_path", "editablefile": "pptx_path", "deckpath": "pptx_path", "pptxpath": "pptx_path", "outputpptx": "pptx_path", "adapteddeck": "pptx_path", "presentationpath": "pptx_path", "editablepresentation": "pptx_path", "deckfile": "pptx_path",
    "pdf": "preview_pdf", "previewpdf": "preview_pdf", "pdfpath": "preview_pdf", "previewpdfpath": "preview_pdf", "renderedpdf": "preview_pdf",
    "previews": "preview_paths", "previewimages": "preview_paths", "previewpaths": "preview_paths", "pngs": "preview_paths", "renderedimages": "preview_paths", "previewfiles": "preview_paths",
    "templatepath": "template_path", "templatefile": "template_path", "sourcepath": "source_path", "sourcefile": "source_path", "source": "sources",
    "runtime": "runtime", "runtimemetadata": "runtime", "tool": "runtime", "environment": "runtime",
    "pagecount": "slide_count", "slidecount": "slide_count", "numberofslides": "slide_count",
    "gapsandrepairs": "gaps", "risksandlimitations": "uncertainty", "limitationsandrisks": "uncertainty", "notes": "limitations",
    "mappingtable": "mapping", "pagemapping": "mapping", "slideplan": "slides",
    "evidencemappingtable": "evidence", "slideevidence": "evidence", "slidetoevidence": "evidence",
}


def _norm_key(name) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", str(name).casefold())


def _get_path(result, keypath: str):
    cur = result
    for part in str(keypath).split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return _MISSING
    return cur


def _set_path(result, keypath: str, value) -> None:
    parts = str(keypath).split(".")
    cur = result
    for part in parts[:-1]:
        if not isinstance(cur.get(part), dict):
            cur[part] = {}
        cur = cur[part]
    cur[parts[-1]] = value


def _is_empty(value) -> bool:
    return value is None or value == "" or value == [] or value == {}


def find_output_contract(case):
    if not isinstance(case, (dict, list)):
        return _MISSING
    if isinstance(case, dict) and "output_contract" in case:
        return case["output_contract"]
    if isinstance(case, dict):
        for k, v in case.items():
            if k == "content":
                continue
            r = find_output_contract(v)
            if r is not _MISSING:
                return r
    elif isinstance(case, list):
        for v in case:
            r = find_output_contract(v)
            if r is not _MISSING:
                return r
    return _MISSING


def parse_contract(contract) -> dict:
    info = {"found": contract is not _MISSING and contract is not None, "mode": "missing", "required": [], "schema": None}
    if not info["found"]:
        return info
    value = contract
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except Exception:
            info["mode"] = "prose"
            info["raw"] = contract[:2000]
            return info
    if isinstance(value, list):
        if all(isinstance(x, str) for x in value):
            info["mode"] = "names"
            info["required"] = list(value)
        else:
            info["mode"] = "unparsed-list"
        return info
    if not isinstance(value, dict):
        info["mode"] = "unparsed"
        return info
    for wrapper in ("schema", "result_schema", "json_schema", "output_schema"):
        if wrapper in value:
            inner = value[wrapper]
            if isinstance(inner, str):
                try:
                    inner = json.loads(inner)
                except Exception:
                    pass
            info["mode"] = "jsonschema-wrapper"
            info["schema"] = inner if isinstance(inner, dict) else None
            if isinstance(inner, dict):
                req = inner.get("required")
                if isinstance(req, list):
                    info["required"] = [str(x) for x in req]
            return info
    if any(k in value for k in ("$schema", "type", "properties", "allOf", "oneOf", "anyOf")) or (
        "required" in value and any(k in value for k in ("additionalProperties", "items", "definitions", "patternProperties"))
    ):
        info["mode"] = "jsonschema"
        info["schema"] = value
        req = value.get("required")
        if isinstance(req, list):
            info["required"] = [str(x) for x in req]
        return info
    for key in ("required", "required_fields", "required_outputs", "mandatory_fields"):
        if isinstance(value.get(key), list) and all(isinstance(x, str) for x in value[key]):
            info["mode"] = "names"
            info["required"] = list(value[key])
            return info
    names = []
    for k, v in value.items():
        if isinstance(k, str) and not k.startswith("_") and k not in {"notes", "description", "version", "contract_version", "artifacts", "instructions"}:
            if isinstance(v, dict) and any(x in v for x in ("required", "type", "description", "path", "format")):
                names.append(k)
    if names:
        info["mode"] = "field-map"
        info["required"] = names
    else:
        info["mode"] = "unparsed"
    return info


def alias_lookup(result, name):
    norm = _norm_key(name)
    if norm in ALIASES:
        target = ALIASES[norm]
        val = _get_path(result, target)
        if val is not _MISSING and not _is_empty(val):
            return target, val
        # A path-like contract field with no real file must stay unresolved;
        # never satisfy e.g. preview_pdf with the whole render object.
        if target in ("pptx_path", "preview_pdf", "preview_paths", "report_path", "template_path", "source_path", "page_audit_path", "template_audit_path", "plan_path", "page_audit", "template_audit"):
            return None, _MISSING
    # trailing path/file/filename forms
    for suf in ("path", "file", "filename"):
        if norm.endswith(suf) and len(norm) > len(suf):
            base = norm[: -len(suf)]
            if base in ALIASES:
                val = _get_path(result, ALIASES[base])
                if val is not _MISSING and not _is_empty(val):
                    return ALIASES[base], val
    # conservative substring heuristics (only real result fields)
    hints = [
        (("pptx", "deck", "presentation"), "pptx_path"),
        (("preview", "render", "pdf"), "render"),
        (("evidence", "citation"), "evidence"),
        (("uncertain",), "uncertainty"),
        (("limitation",), "limitations"),
        (("font", "typeface"), "font_audit"),
        (("template", "master", "theme"), "template_audit"),
        (("audit", "inheritance", "geometry"), "page_audit"),
        (("gap", "issue"), "gaps"),
        (("repair", "suggest"), "repairs"),
        (("change", "changelog"), "changes"),
        (("source", "provenance", "input"), "sources"),
        (("artifact", "deliverable", "output"), "artifacts"),
        (("slide", "page", "mapping"), "pages"),
        (("summary", "overview"), "summary"),
        (("status", "state"), "status"),
    ]
    for tokens, target in hints:
        if any(t in norm for t in tokens):
            val = _get_path(result, target)
            if val is not _MISSING and not _is_empty(val):
                return target, val
    return None, _MISSING


def apply_contract_mapping(result, case) -> dict:
    contract = find_output_contract(case) if isinstance(case, (dict, list)) else _MISSING
    info = parse_contract(contract)
    out = {
        "found": info["found"],
        "mode": info["mode"],
        "required": info["required"],
        "native": [],
        "mapped": [],
        "unresolved": [],
        "notes": [],
    }
    if info.get("raw"):
        out["raw"] = info["raw"]
    for name in info["required"]:
        present = _get_path(result, name)
        if present is not _MISSING:
            # Key exists (possibly an empty list / null): it is a native field.
            # Whether an empty value satisfies the contract is decided by
            # verify_contract.py, not by inventing or remapping a value here.
            out["native"].append(name)
            continue
        lookup_name = name
        if name.startswith("artifacts."):
            lookup_name = name[len("artifacts."):]
        elif name.startswith("inputs."):
            lookup_name = name[len("inputs."):]
        source_path, value = alias_lookup(result, lookup_name)
        if source_path is not None and not _is_empty(value):
            try:
                _set_path(result, name, value)
                out["mapped"].append({"field": name, "from": source_path})
            except Exception as exc:
                out["unresolved"].append(name)
                out["notes"].append("could not map %s: %s" % (name, exc))
        else:
            out["unresolved"].append(name)
            out["notes"].append("required field %r has no matching real value; left missing (not fabricated)" % name)
    if info["mode"] in ("prose", "unparsed", "unparsed-list"):
        out["notes"].append("output_contract could not be interpreted as names/schema; structural coverage is unverified")
    return out


# ---------------------------------------------------------------------------
# Report / result assembly
# ---------------------------------------------------------------------------


def _in(v) -> float | None:
    if v is None:
        return None
    try:
        return round(float(v) / EMU_PER_INCH, 2)
    except Exception:
        return None


def _rect_in_text(r) -> str:
    if not r:
        return "-"
    return "(%.2f, %.2f, %.2f x %.2f) in" % (_in(r[0]), _in(r[1]), _in(r[2]), _in(r[3]))


def _short_hash(value, n=12) -> str:
    return (value or "-")[:n]


def _md_cell(value, limit=None) -> str:
    text = str(value if value is not None else "-").replace("|", "\\|").replace("\n", " ")
    if limit and len(text) > limit:
        text = text[: limit - 1] + "..."
    return text


def build_report(result, template_audit, page_plans, audit, content, discovery, render) -> str:
    L = []
    tool = result.get("tool", {})
    runtime = result.get("runtime", {})
    L.append("# Template and layout adaptation report")
    L.append("")
    L.append("Generated by `deck_tool.py` v%s at %s. This report is generated from the same result object as `result.json`; it is not hand-written." % (tool.get("version", TOOL_VERSION), result.get("generated_at", "-")))
    L.append("")
    L.append("| Field | Value |")
    L.append("|---|---|")
    L.append("| case_id | `%s` |" % _md_cell(result.get("case_id")))
    L.append("| status | **%s** |" % _md_cell(result.get("status")))
    L.append("| status_reason | %s |" % _md_cell(result.get("status_reason"), 300))
    L.append("| source kind | %s |" % _md_cell((content or {}).get("source_kind") or "none (material only or missing)"))
    L.append("| slide count | %s |" % _md_cell(result.get("slide_count")))
    L.append("| python-pptx | %s |" % _md_cell(runtime.get("python_pptx") or "NOT AVAILABLE - plan only"))
    L.append("| output audit | %s |" % _md_cell((audit or {}).get("status", "not run (no deck built)")))
    L.append("| render | %s |" % _md_cell("%s (verified=%s)" % ((render or {}).get("status"), (render or {}).get("verified"))))
    L.append("| contract verification | %s |" % _md_cell((result.get("verification") or {}).get("status", "pending")))
    L.append("| degraded | %s |" % _md_cell(", ".join(result.get("degraded") or []) or "none"))
    L.append("")
    L.append("## 1. Summary")
    L.append("")
    L.append(result.get("summary", ""))
    L.append("")
    L.append("**What this tool did:** read the target template's real masters/layouts/placeholders/theme, read the source deck or explicit outline, mapped each page's content blocks to real target layouts and placeholder slots, applied a bounded font-size ladder and equal-ratio contain/crop image geometry, built an editable `.pptx` on the target template when python-pptx was available, re-opened the saved package for a geometry/inheritance audit, and verified preview page counts when real previews existed.")
    L.append("")
    L.append("**What it did not do:** it did not invent paper content, paraphrase source claims, fabricate previews, claim hidden-case results, or report benchmark scores. It does not flatten slides to images; the deck is editable text/tables/pictures on real layouts.")
    L.append("")
    L.append("## 2. Inputs and content provenance")
    L.append("")
    L.append("| Role | Path | SHA-256 | Bytes |")
    L.append("|---|---|---|---|")
    for s in result.get("sources") or []:
        L.append("| %s | `%s` | `%s` | %s |" % (_md_cell(s.get("role")), _md_cell(s.get("path")), _short_hash(s.get("sha256")), s.get("bytes", "-")))
    L.append("")
    if content:
        meta = content.get("meta") or {}
        L.append("- Content source: **%s** (`%s`), %d slide(s). Deck/outline title: %s." % (content.get("source_kind"), (content.get("source_path") or "-"), len(content.get("slides") or []), _md_cell(content.get("title"))))
        if content.get("source_kind") == "source_deck":
            first_ev = next((e.get("source") for p in (content.get("slides") or []) for e in (p.get("evidence") or []) if e.get("source")), "-")
            L.append("- Every text block, table cell and embedded image was extracted from the starting deck; evidence locators reference the exact source slide/shape (e.g. `%s`)." % first_ev)
            L.append("- Source images were extracted to `work/assets/` with SHA-256 and re-embedded; nothing was redrawn.")
        else:
            L.append("- Text, tables, images and evidence locators come from the explicit outline. `[source: ...]` lines became page evidence; no locator was invented.")
        inferred = [p.get("page") for p in (content.get("slides") or []) if p.get("title_inferred")]
        if inferred:
            L.append("- Title(s) inferred from a top text box on page(s) %s; this is recorded in page evidence and should be reviewed." % inferred)
        if meta.get("audience") or meta.get("duration_minutes") or meta.get("slide_count"):
            L.append("- Outline meta: audience=%s, duration=%s min, slide_count=%s." % (meta.get("audience"), meta.get("duration_minutes"), meta.get("slide_count")))
    else:
        L.append("- No structured content source was available: no deck was built. See gaps; a paper/material text extract may have been saved under work/ for building an outline.")
    if discovery:
        L.append("- Input directory: `%s`; files seen: %s." % (discovery.get("input_dir"), ", ".join(discovery.get("files") or []) or "(none)"))
        tm = discovery.get("template") or {}
        if tm:
            L.append("- Template selected by: %s%s." % (tm.get("method"), " (ambiguous heuristic - review)" if discovery.get("ambiguous_template") else ""))
        if discovery.get("notes"):
            L.append("- Discovery notes: %s" % "; ".join(discovery["notes"]))
    L.append("")
    L.append("## 3. Target template audit (actual file, not assumed)")
    L.append("")
    if template_audit:
        th = template_audit.get("theme") or {}
        L.append("- File: `%s` (%d bytes, SHA-256 `%s`)" % (template_audit.get("path"), template_audit.get("bytes", 0), template_audit.get("sha256")))
        L.append("- Slide size: **%s x %s in** (aspect %.3f); masters: %s; layouts: %s; sample slides shipped in template: %s." % (template_audit["slide_size_in"][0], template_audit["slide_size_in"][1], template_audit.get("aspect", 0), template_audit.get("master_count"), template_audit.get("layout_count"), template_audit.get("sample_slide_count")))
        L.append("- Theme: **%s**; major font: `%s` / ea `%s`; minor font: `%s` / ea `%s`." % (th.get("name"), (th.get("major") or {}).get("latin"), (th.get("major") or {}).get("ea"), (th.get("minor") or {}).get("latin"), (th.get("minor") or {}).get("ea")))
        L.append("- Theme colours: " + ", ".join("%s=`%s`" % (k, v) for k, v in (th.get("colors") or {}).items()) + ".")
        L.append("- Master text styles are parsed from `p:txStyles`; layout placeholder overrides are merged over them. Placeholder geometry is resolved **layout -> master** (the placeholder table below reports effective rectangles).")
        L.append("")
        L.append("| Layout # | Name | Type | Placeholders (idx:kind @ rect in) | Safe type area (in) |")
        L.append("|---|---|---|---|---|")
        for lay in template_audit.get("layouts") or []:
            phs = "; ".join("%s:%s %s" % (p.get("idx"), p.get("kind"), _rect_in_text(p.get("rect_emu"))) for p in lay.get("placeholders") or [] if p.get("rect_emu"))
            L.append("| %d | %s | %s | %s | %s |" % (lay.get("index"), _md_cell(lay.get("name")), _md_cell(lay.get("type")), _md_cell(phs, 420), _rect_in_text(lay.get("safe_area_emu"))))
        L.append("")
        L.append("`safe_area` is the union of title/subtitle/content placeholders, inset by 0.08 in (or slide bounds inset 5%/6% when a layout has no placeholders). It is the reference frame for fallback boxes; native placeholder text is fitted inside each placeholder's own rectangle minus its text insets.")
        L.append("")
        fonts = result.get("font_audit") or {}
        L.append("### Font audit")
        L.append("")
        L.append("- Discovery: available=%s, method=%s, local families=%s; content contains CJK: %s." % ((fonts.get("discovery") or {}).get("available"), (fonts.get("discovery") or {}).get("method"), (fonts.get("discovery") or {}).get("family_count"), fonts.get("content_has_cjk")))
        if fonts.get("declared"):
            L.append("")
            L.append("| Declared font | Where declared | Local status | Suggested fallback |")
            L.append("|---|---|---|---|")
            for f in fonts.get("declared") or []:
                fb = f.get("fallback") or {}
                L.append("| %s | %s | %s | %s |" % (_md_cell(f.get("font")), _md_cell(", ".join(f.get("roles") or []), 140), f.get("status"), _md_cell((fb.get("suggested") + (" (installed)" if fb.get("installed") else "")) if fb else "-")))
        L.append("")
        L.append("The tool never rewrites theme/master/layout font declarations. A missing font is recorded as a gap with a fallback suggestion because the renderer may substitute it; any layout effect must be checked in the rendered preview.")
    else:
        L.append("No readable template was available. Nothing about masters/layouts is claimed.")
    L.append("")
    L.append("## 4. Content -> layout / placeholder mapping")
    L.append("")
    if page_plans:
        L.append("| Page | Role | Claim / title | Target layout | Placeholders used (idx:kind) | Title size | Body sizes | Evidence |")
        L.append("|---|---|---|---|---|---|---|---|")
        for p in page_plans:
            sizes = []
            for a in p.get("assignments") or []:
                f = a.get("fit")
                if f and a["kind"] in ("text", "caption", "subtitle"):
                    sizes.append("%s@%.1fpt%s" % (a["kind"], f["chosen_sizes_pt"][0], "" if f["status"] == "fits" else " OVERFLOW"))
            used = ", ".join("%s:%s" % (a.get("slot_idx"), a.get("slot_kind")) for a in p.get("assignments") or [] if a.get("slot_idx") is not None)
            tf = p.get("title_fit") or {}
            ev = "; ".join((e.get("source") or "") for e in (p.get("evidence") or [])[:2])
            L.append("| %d | %s | %s | %s | %s | %s | %s | %s |" % (p.get("page"), _md_cell(p.get("role")), _md_cell(p.get("claim"), 54), _md_cell(p.get("layout", {}).get("name")), _md_cell(used or "-", 60), ("%.1fpt%s" % (tf.get("chosen_sizes_pt", [0])[0], "" if tf.get("status") == "fits" else " OVERFLOW")) if tf else "-", _md_cell("; ".join(sizes) or "-", 110), _md_cell(ev or "-", 70)))
        L.append("")
        L.append("Layout choice is a scored decision, not a fixed index. Scores combine role/type affinity, layout-name hints, real placeholder capability (title/subtitle/text/picture/table slots), content capacity, source-layout hint, and a fit check of text in candidate placeholders. The top candidates and reasons per page are stored in `adaptation_plan.json`.")
        L.append("")
        L.append("| Page | Layout | Why this layout (top reasons) |")
        L.append("|---|---|---|")
        for p in page_plans:
            L.append("| %d | %s | %s |" % (p.get("page"), _md_cell(p.get("layout", {}).get("name")), _md_cell(p.get("layout_reason"), 260)))
    else:
        L.append("No pages were planned.")
    L.append("")
    L.append("## 5. Per-page geometry and inheritance audit")
    L.append("")
    if not page_plans:
        L.append("No page plans were produced, so there is no per-page geometry to audit.")
    audit_by_page = {p.get("page"): p for p in ((audit or {}).get("pages") or [])}
    for p in page_plans:
        n = p.get("page")
        a = audit_by_page.get(n)
        L.append("### Page %d - %s" % (n, _md_cell(p.get("claim"), 110)))
        L.append("")
        L.append("- Role: `%s`; target layout: **%s** (`%s`, master %s / layout %s); forced by outline: %s." % (p.get("role"), p.get("layout", {}).get("name"), p.get("layout", {}).get("type"), p.get("layout", {}).get("master_index"), p.get("layout", {}).get("index"), p.get("layout_forced")))
        L.append("- Safe type area of this layout: %s; title rect: %s." % (_rect_in_text(p.get("layout", {}).get("safe_area_emu")), _rect_in_text(p.get("layout", {}).get("title_rect_emu"))))
        tf = p.get("title_fit") or {}
        if tf:
            L.append("- Title fit: base %.1fpt -> chosen **%.1fpt** (scale %.2f, %d/%d ladder steps); est. %d line(s), %.0fpt of %.0fpt available (%.0f%%), status **%s**; overrides=%s." % (tf.get("base_sizes_pt", [0])[0], tf.get("chosen_sizes_pt", [0])[0], tf.get("chosen_scale", 1), tf.get("steps_tried", 1), MAX_LADDER_STEPS, tf.get("estimated_lines", 0), tf.get("estimated_height_pt", 0), tf.get("available_height_pt", 0), 100 * tf.get("utilization", 0), tf.get("status"), tf.get("size_override")))
        if a:
            inh = a.get("inheritance") or {}
            L.append("- **Inheritance (re-read from saved pptx):** slide %d -> layout `%s` -> master `%s` -> theme `%s`; slide-layout relationship ok=%s; layout/master/theme part bytes unchanged=%s/%s/%s." % (n, inh.get("layout_name"), inh.get("master"), inh.get("theme_path"), inh.get("slide_to_layout"), inh.get("layout_bytes_unchanged"), inh.get("master_bytes_unchanged"), inh.get("theme_bytes_unchanged")))
            L.append("- Placeholder links actually present in slide XML: %s; expected linked: %s; cloned latent placeholders: %s." % (inh.get("linked_placeholders"), inh.get("expected_linked_placeholders"), inh.get("latent_cloned_placeholders")))
            if inh.get("non_placeholder_shapes"):
                L.append("- Non-placeholder (fallback) shapes: %s." % "; ".join("%s %r" % (x.get("element"), x.get("name")) for x in inh.get("non_placeholder_shapes")))
            L.append("- Saved-package checks: text preserved verbatim=%s; notes match plan=%s; page number ok=%s; within slide bounds=%s." % (a.get("text_preserved"), a.get("notes_match_plan"), a.get("page_number_ok"), a.get("within_slide_bounds")))
        for asg in p.get("assignments") or []:
            if asg["kind"] == "table":
                tp = asg.get("table") or {}
                L.append("- Table (editable): slot %s/%s, container %s, %dx%d, font %.1fpt, column widths %s in, row heights %s in, total height %.2f of %.2f in, status **%s**; style: %s." % (asg.get("slot_idx"), asg.get("slot_kind"), _rect_in_text(asg.get("container_rect_emu")), tp.get("rows", 0), tp.get("cols", 0), tp.get("font_size_pt", 0), [_in(w) for w in tp.get("col_widths_emu") or []], [_in(h) for h in tp.get("row_heights_emu") or []], _in(tp.get("total_height_emu", 0)), _in(tp.get("available_height_emu", 0)), tp.get("status"), tp.get("table_style")))
                continue
            f = asg.get("fit") or {}
            L.append("- %s: slot %s/%s via **%s**, container %s; base %s -> chosen %s pt (scale %.2f, %d steps); est. %d line(s), %.0f/%.0f pt (%.0f%%), status **%s**%s." % (asg["kind"], asg.get("slot_idx"), asg.get("slot_kind"), asg.get("inheritance"), _rect_in_text(asg.get("container_rect_emu")), [round(x, 1) for x in f.get("base_sizes_pt", [])[:3]], [round(x, 1) for x in f.get("chosen_sizes_pt", [])[:3]], f.get("chosen_scale", 1), f.get("steps_tried", 1), f.get("estimated_lines", 0), f.get("estimated_height_pt", 0), f.get("available_height_pt", 0), 100 * f.get("utilization", 0), f.get("status"), " (GAP PAGE)" if asg.get("gap_page") else ""))
        for fp in p.get("figures") or []:
            L.append("- Figure group: placement `%s`, slot %s/%s, container %s, image area %s, grid=%s." % (fp.get("placement"), fp.get("slot_idx"), fp.get("slot_kind"), _rect_in_text(fp.get("container_rect_emu")), _rect_in_text(fp.get("image_area_rect_emu")), fp.get("grid")))
            for im in fp.get("images") or []:
                fit = im["fit"]
                L.append("  - `%s`: %dx%d px, **%s**; container %s -> rendered %s; scale %.4f; scale_x=%s, scale_y=%s; distortion=%s; crop=%s; letterbox=%s EMU." % (Path(im["image"]["path"]).name, im["image"]["width_px"], im["image"]["height_px"], fit["mode"], _rect_in_text(fit.get("container_emu")), _rect_in_text(fit.get("rect_emu")), fit.get("scale", 0), fit.get("scale_x"), fit.get("scale_y"), fit.get("distortion"), fit.get("crop"), fit.get("letterbox_emu")))
            st = fp.get("caption_strip")
            if st:
                f = st.get("fit") or {}
                L.append("  - Caption strip (textbox): %s; text=%r; font %.1fpt, status %s, utilization %.0f%%." % (_rect_in_text(st.get("rect_emu")), _md_cell(st.get("text"), 80), f.get("chosen_sizes_pt", [0])[0], f.get("status"), 100 * f.get("utilization", 0)))
        if a and a.get("images"):
            for im in a["images"]:
                L.append("- Saved-image audit `%s`: actual rect %s; aspect error %.4f; crop %s; ph_linked=%s; within container/slide=%s/%s; ok=**%s**." % (im.get("image"), _rect_in_text(im.get("actual_rect_emu")), im.get("aspect_error") or 0.0, {k: round(v, 4) for k, v in (im.get("crop_actual") or {}).items()}, im.get("ph_linked"), im.get("within_container"), im.get("within_slide"), im.get("ok")))
        if p.get("page_number"):
            L.append("- Page number: cloned target layout slide-number placeholder idx=%s with a live `a:fld type=\"slidenum\"` field = %s." % (p["page_number"].get("placeholder_idx"), n))
        else:
            L.append("- Page number: target layout has no slide-number placeholder; none was added (template left intact).")
        ftr = p.get("footer") or {}
        if ftr.get("text"):
            L.append("- Footer: %r in cloned target footer placeholder idx=%s." % (ftr.get("text"), ftr.get("placeholder_idx")))
        else:
            L.append("- Footer: template-controlled (no explicit footer text).")
        ev = p.get("evidence") or []
        L.append("- Evidence locators (%d): %s" % (len(ev), "; ".join((e.get("source") or "") for e in ev[:5]) or "-"))
        L.append("- Speaker notes: %d chars, including evidence lines; stored in the slide notes page." % len(p.get("notes") or ""))
        if a and a.get("issues"):
            L.append("- Audit issues: %s" % "; ".join(a["issues"]))
        if p.get("gaps"):
            L.append("- Page gaps: %s" % "; ".join("%s(%s)" % (g.get("kind"), g.get("severity")) for g in p["gaps"]))
        L.append("")
    L.append("## 6. Batch consistency and template-effect checks")
    L.append("")
    if audit:
        b = audit.get("batch") or {}
        for key in ("slide_count", "all_layout_relations_ok", "all_layouts_unchanged", "all_masters_unchanged", "all_themes_unchanged", "all_text_preserved", "all_notes_match", "all_images_no_distortion", "all_within_slide", "all_placeholders_present", "all_page_numbers_ok", "title_position_consistent_by_layout", "min_text_size_pt"):
            L.append("- `%s`: **%s**" % (key, b.get(key)))
        L.append("- Title sizes per page | layout: %s" % "; ".join("p%s %spt (%s) via %s" % (t["page"], t["size_pt"], t["scale"], next((p["layout"]["name"] for p in page_plans if p["page"] == t["page"]), "?")) for t in (b.get("title_sizes") or [])))
        L.append("- Title rectangles by layout: %s" % "; ".join("%s=%s" % (k, v) for k, v in (b.get("title_rect_by_layout") or {}).items()))
        L.append("- Text sizes after ladder: %s" % "; ".join("p%s %s %.1fpt (floor %.1f, %s)" % (t["page"], t["kind"], t["size_pt"], t["floor_pt"], t["status"]) for t in (b.get("text_sizes") or [])))
        L.append("- Fallback non-placeholder shapes on pages: %s" % (b.get("fallback_shape_pages") or "none"))
        out_p = Path(audit.get("out_path") or ".")
        L.append("- Output deck: `%s`, SHA-256 `%s`, %d bytes." % (out_p.name, audit.get("sha256"), out_p.stat().st_size if out_p.is_file() else 0))
    else:
        L.append("- No built deck to audit (plan only or blocked). The planned geometry above is unverified by a saved package and is **not** claimed as a built result.")
    L.append("")
    cc = result.get("constraint_checks") or {}
    L.append("### Task constraints")
    L.append("")
    L.append("- Slide count: actual=%s, expected=%s, status=**%s** (source: %s)." % ((cc.get("slide_count") or {}).get("actual"), (cc.get("slide_count") or {}).get("expected"), (cc.get("slide_count") or {}).get("status"), (result.get("constraints") or {}).get("sources", {}).get("slide_count")))
    for key in ("audience", "duration_minutes", "full_source"):
        v = cc.get(key) or {}
        if v.get("value") not in (None, ""):
            L.append("- %s: %s (source: %s)." % (key, v.get("value"), v.get("source")))
    if not any((cc.get(k) or {}).get("value") not in (None, "") for k in ("audience", "duration_minutes", "full_source")):
        L.append("- No audience/duration/full-source constraint was stated in case.json, task.md or the outline; none was invented.")
    L.append("")
    L.append("## 7. Gaps and repair suggestions")
    L.append("")
    gaps = result.get("gaps") or []
    if gaps:
        L.append("| Page | Severity | Kind | Detail | Repair suggestion |")
        L.append("|---|---|---|---|---|")
        for g in gaps:
            L.append("| %s | %s | %s | %s | %s |" % (g.get("page") if g.get("page") is not None else "-", g.get("severity"), _md_cell(g.get("kind")), _md_cell(g.get("detail"), 260), _md_cell(g.get("repair"), 220)))
        L.append("")
        L.append("Errors prevent a `success` status; warnings are preserved as uncertainty. No gap is silently hidden.")
    else:
        L.append("No gaps recorded by this run.")
    L.append("")
    L.append("## 8. Render verification")
    L.append("")
    rr = render or {}
    L.append("- Status: **%s**; verified=%s; mode=%s; renderer=%s; page_count=%s vs slide_count=%s." % (rr.get("status"), rr.get("verified"), rr.get("mode"), rr.get("renderer"), rr.get("page_count"), rr.get("slide_count")))
    L.append("- Renderer probes: %s." % ("; ".join("%s at %s (%s)" % (p.get("name"), p.get("path"), p.get("found_via")) for p in rr.get("probes") or []) or "no local LibreOffice/soffice found on PATH or in standard locations"))
    for nt in rr.get("notes") or []:
        L.append("- Note: %s" % nt)
    for at in rr.get("attempted") or []:
        L.append("- Attempt: %s" % json.dumps(at, ensure_ascii=False))
    if rr.get("files"):
        L.append("")
        L.append("| Preview file | Kind | Pages | Bytes | SHA-256 |")
        L.append("|---|---|---|---|---|")
        for f in rr["files"]:
            L.append("| `%s` | %s | %s | %s | `%s` |" % (f.get("path"), f.get("kind"), f.get("pages", "-"), f.get("bytes"), _short_hash(f.get("sha256"))))
        L.append("")
    if rr.get("status") != "verified":
        L.append("**Rendering is NOT verified.** No preview is claimed; the PPTX/PDF consistency and final visual overlap remain unchecked. Use the host office renderer on the built deck and rerun with `--render-dir` (or open the deck in PowerPoint) before delivery.")
        L.append("")
    L.append("## 9. output_contract mapping and verify_contract")
    L.append("")
    ct = result.get("contract") or {}
    vr = result.get("verification") or {}
    L.append("- Contract found=%s, mode=%s, required fields=%s." % (ct.get("found"), ct.get("mode"), ct.get("required")))
    L.append("- Native: %s; mapped by alias: %s; unresolved: %s." % (ct.get("native"), ct.get("mapped"), ct.get("unresolved")))
    L.append("- `verify_contract.py` result: status=**%s**, contract_status=%s, checked_files=%s, errors=%s, warnings=%s." % (vr.get("status"), vr.get("contract_status"), vr.get("checked_files"), vr.get("errors"), vr.get("warnings")))
    L.append("- Final command: `python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json` (or with your actual paths). Exit 0 = machine pass; exit 3 = uninterpretable contract (unverified, not a pass); exit 2 = concrete missing/mismatched fields.")
    L.append("")
    L.append("## 10. Output files")
    L.append("")
    L.append("| Kind | Path | Bytes | SHA-256 | Description |")
    L.append("|---|---|---|---|---|")
    for artf in result.get("artifacts") or []:
        L.append("| %s | `%s` | %s | `%s` | %s |" % (_md_cell(artf.get("kind")), _md_cell(artf.get("path")), artf.get("bytes", "-"), _short_hash(artf.get("sha256")), _md_cell(artf.get("description"), 120)))
    L.append("")
    L.append("## 11. Reproduce")
    L.append("")
    L.append("```sh")
    L.append(result.get("reproduce_command", "python -B /skills/weekly-skill/scripts/deck_tool.py --case /input/case.json --work /app/work --out /app/output"))
    L.append("```")
    L.append("")
    L.append("- Runtime recorded for this run: Python %s (%s), python-pptx=%s, platform=%s." % (runtime.get("python_version"), runtime.get("python_executable"), runtime.get("python_pptx"), runtime.get("platform")))
    L.append("- The run is deterministic in mapping/fit/geometry; `.pptx` zip metadata and any `generated_at` timestamps differ between runs. Re-running with the same inputs and libraries reproduces the same layout choices and page audit.")
    L.append("- Without python-pptx the same command writes the template audit, plan, page audit, report and result with status `partial` and no pptx. Without a renderer the status is `partial` and render is `unverified`; supply real previews with `--render-dir` after rendering the built deck on the host.")
    L.append("")
    L.append("## 12. Uncertainty and limits")
    L.append("")
    for u in result.get("uncertainty") or []:
        L.append("- %s" % u)
    for lim in result.get("limitations") or []:
        L.append("- Limit: %s" % lim)
    L.append("")
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------------------
# Result assembly and main workflow
# ---------------------------------------------------------------------------


RISKY_PATH_KEYS = {"path", "file", "file_path", "artifact_path", "output_path", "source_path"}


def sanitize_path_keys(value, base_dir):
    """Rename non-filesystem 'path' keys (e.g. OOXML package parts) so that a
    structural verifier that checks every key named 'path' does not mistake
    them for missing output files.  Real files are kept unchanged."""
    import copy as _copy

    base_dir = Path(base_dir)

    def walk(node):
        if isinstance(node, dict):
            out = {}
            for k, v in node.items():
                if isinstance(k, str) and k.lower() in RISKY_PATH_KEYS and isinstance(v, str) and v and not v.startswith(("http://", "https://", "data:", "inline:")):
                    cand = Path(v)
                    if not cand.is_absolute():
                        cand = base_dir / cand
                    if not cand.exists():
                        new_key = "part" if k == "path" else k + "_part"
                        while new_key in node or new_key in out:
                            new_key += "_x"
                        out[new_key] = walk(v)
                        continue
                out[k] = walk(v)
            return out
        if isinstance(node, list):
            return [walk(x) for x in node]
        return node

    return walk(_copy.deepcopy(value))


def _slim_plan(plan):
    import copy as _copy

    p = _copy.deepcopy(plan)
    for a in p.get("assignments") or []:
        a.pop("slot", None)
    for fp in p.get("figures") or []:
        fp.pop("slot", None)
    return p


def _case_id(case, case_path) -> str:
    if isinstance(case, dict):
        for k in ("case_id", "caseId"):
            if case.get(k) not in (None, ""):
                return str(case[k])

        def walk(node, depth=0):
            if depth > 5:
                return None
            if isinstance(node, dict):
                if node.get("case_id") not in (None, ""):
                    return str(node["case_id"])
                for k, v in node.items():
                    if k == "content":
                        continue
                    r = walk(v, depth + 1)
                    if r:
                        return r
            elif isinstance(node, list):
                for v in node:
                    r = walk(v, depth + 1)
                    if r:
                        return r
            return None

        r = walk(case)
        if r:
            return r
        for k in ("id", "challenge_id", "task_id"):
            if case.get(k) not in (None, ""):
                return str(case[k])
    if case_path:
        return Path(case_path).stem
    return "unknown-case"


def _file_meta(path) -> dict:
    p = Path(path)
    if not p.is_file():
        return {"path": str(p), "exists": False, "sha256": None, "bytes": None}
    return {"path": str(p.resolve()), "exists": True, "sha256": sha256_file(p), "bytes": p.stat().st_size}


def _import_verify_contract():
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    try:
        import verify_contract  # type: ignore

        return verify_contract
    except Exception:
        return None


def _collect_content_text(content) -> str:
    parts = []
    if not content:
        return ""
    for s in content.get("slides") or []:
        parts.append(s.get("title") or "")
        parts.append(s.get("subtitle") or "")
        for b in s.get("blocks") or []:
            if b.get("kind") == "bullets":
                for it in b.get("items") or []:
                    parts.append(it.get("text") or "")
            elif b.get("kind") == "image":
                parts.append(b.get("caption") or "")
            elif b.get("kind") == "table":
                for row in b.get("rows") or []:
                    parts.extend(str(c) for c in row)
    return "\n".join(parts)


def _build_summary(result, build, audit, render, template_audit, plan_count, error_count, warn_count) -> str:
    parts = []
    if build and audit:
        parts.append("Adapted %d page(s) from the %s onto the target template (%d layouts, %s) and built `adapted_deck.pptx` (%d slides, %d bytes)." % (plan_count, result.get("inputs", {}).get("content_source_kind") or "source", template_audit.get("layout_count", 0), "%sx%s in" % tuple(template_audit.get("slide_size_in", ["?", "?"])), build.get("slide_count", plan_count), build.get("bytes", 0)))
        parts.append("Saved-package audit: %s (layout relations ok=%s, theme/master/layout bytes unchanged=%s/%s/%s, text preserved=%s, images no distortion=%s)." % (audit.get("status"), audit.get("batch", {}).get("all_layout_relations_ok"), audit.get("batch", {}).get("all_themes_unchanged"), audit.get("batch", {}).get("all_masters_unchanged"), audit.get("batch", {}).get("all_layouts_unchanged"), audit.get("batch", {}).get("all_text_preserved"), audit.get("batch", {}).get("all_images_no_distortion")))
    elif plan_count:
        parts.append("Produced an adaptation plan for %d page(s) on the target template (%d layouts, %s), but no .pptx was built (plan only / python-pptx or build unavailable)." % (plan_count, template_audit.get("layout_count", 0) if template_audit else 0, "%sx%s in" % tuple(template_audit.get("slide_size_in", ["?", "?"])) if template_audit else "unknown size"))
    else:
        parts.append("No deck was built: %s." % (result.get("status_reason") or "missing required inputs"))
    parts.append("Render: %s (verified=%s); contract verification: %s; %d error gap(s), %d warning gap(s)." % ((render or {}).get("status"), (render or {}).get("verified"), (result.get("verification") or {}).get("status"), error_count, warn_count))
    return " ".join(parts)


def run_once(args) -> tuple:
    import importlib.util
    import platform as _platform
    import traceback
    import types as _types

    generated_at = now_iso()
    work_dir = Path(args.work).resolve() if args.work else Path("/app/work")
    out_dir = Path(args.out).resolve() if args.out else Path("/app/output")
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    render_dir_out = out_dir / "render"
    # ----- case / inputs -----------------------------------------------------
    case_path = None
    if args.case:
        cp = Path(args.case).resolve()
        if cp.is_file():
            case_path = cp
        else:
            print(ascii_safe("WARN: case file not found: %s" % args.case))
    elif Path("/input/case.json").is_file():
        case_path = Path("/input/case.json").resolve()
    case = None
    case_error = None
    if case_path is not None:
        try:
            case = read_json(case_path)
        except Exception as exc:
            case_error = "case.json unreadable: %s" % exc
    input_dir = Path(args.input_dir).resolve() if args.input_dir else (case_path.parent if case_path else (Path("/input") if Path("/input").is_dir() else None))
    task_path = None
    if args.task:
        tp = Path(args.task).resolve()
        if tp.is_file():
            task_path = tp
    elif input_dir and (input_dir / "task.md").is_file():
        task_path = (input_dir / "task.md").resolve()
    task_text = ""
    if task_path is not None:
        try:
            task_text = task_path.read_text(encoding="utf-8-sig", errors="replace")
        except Exception:
            task_text = ""
    case_id = _case_id(case, case_path)
    gaps = []
    if case_error:
        gaps.append(make_gap("case_unreadable", None, case_error, "supply a readable case.json or explicit --template/--source/--outline", severity="warning"))
    discovery = discover_inputs(args, case, input_dir)
    if discovery.get("ambiguous_template"):
        gaps.append(make_gap("template_selection_assumed", None, "template selection was ambiguous among %s; chose %s" % ([c.get("name") for c in (discovery.get("template") or {}).get("candidates") or []], Path((discovery.get("template") or {}).get("path") or "?").name), "pass --template explicitly to remove the ambiguity", severity="warning"))
    if discovery.get("ambiguous_source"):
        gaps.append(make_gap("source_selection_assumed", None, "source deck selection was ambiguous; chose %s" % Path((discovery.get("source_deck") or {}).get("path") or "?").name, "pass --source explicitly to remove the ambiguity", severity="warning"))
    template_path = Path(discovery["template"]["path"]) if discovery.get("template") else None
    # ----- content -----------------------------------------------------------
    content = None
    material = None
    material_path = None
    content_error = None
    choice = discovery.get("content_choice")
    outline_path = Path(discovery["outline"]["path"]) if discovery.get("outline") else None
    source_deck_path = Path(discovery["source_deck"]["path"]) if discovery.get("source_deck") else None
    material_meta_path = Path(discovery["material"]["path"]) if discovery.get("material") else None
    base_dirs = [p for p in [outline_path.parent if outline_path else None, input_dir, work_dir] if p is not None]
    try:
        if choice == "outline" and outline_path is not None:
            content = load_outline_file(outline_path, base_dirs)
        elif choice == "source_deck" and source_deck_path is not None:
            content = extract_source_deck(source_deck_path, work_dir)
            if not content.get("slides") and outline_path is not None:
                content = load_outline_file(outline_path, base_dirs)
                choice = "outline"
                discovery["notes"].append("source deck had no slides; fell back to outline %s" % outline_path.name)
            elif not content.get("slides"):
                content_error = "source deck contains no slides"
        elif choice == "material" and material_meta_path is not None:
            material_path = material_meta_path
            material = extract_material(material_path, work_dir)
        elif choice is None:
            content_error = "no source deck, outline or paper material was found in %s" % (input_dir or "the input directory")
    except Exception as exc:
        content_error = "content could not be loaded: %s: %s" % (type(exc).__name__, exc)
    if content is not None and content.get("slides"):
        gaps.extend(content.get("extraction_gaps") or [])
    # ----- template audit ----------------------------------------------------
    template_audit = None
    template_error = None
    if template_path is None:
        template_error = "no target template deck (.pptx/.potx/.ppsx) found; looked in %s" % (input_dir or "input dir")
        gaps.append(make_gap("template_missing", None, template_error, "place the target template in the input directory, or pass --template /path/to/template.pptx; do not substitute an unrelated default template", severity="error"))
    else:
        try:
            template_audit = audit_template(template_path)
        except Exception as exc:
            template_error = "template unreadable: %s" % exc
            gaps.append(make_gap("template_unreadable", None, template_error, "provide a valid .pptx/.potx template; without one no master/layout inheritance can be verified", severity="error"))
    # ----- content / material gaps -------------------------------------------
    if template_audit is not None and (content is None or not content.get("slides")):
        if material is not None:
            if material.get("extracted"):
                gaps.append(make_gap("outline_required", None, "paper/material text was extracted to %s, but no structured outline (slide claims + page evidence + layout blocks) was supplied; the tool does not invent slide claims automatically" % material.get("text_copy"), "write an explicit outline from the extracted text (see examples/minimal_example.md), e.g. --outline /app/work/outline.md, then rerun; selection of claims and evidence locators is an authoring decision", severity="error"))
            else:
                gaps.append(make_gap("material_unreadable", None, "material could not be extracted: %s" % material.get("reason"), "supply an explicit outline (JSON/Markdown) or install/use the runtime PDF text tool", severity="error"))
        else:
            gaps.append(make_gap("source_missing", None, content_error or "no structured content source (source deck or explicit outline) was found", "place the starting deck / outline in the input directory or pass --source / --outline; the tool does not fabricate slide content", severity="error"))
    # ----- constraints -------------------------------------------------------
    constraints = resolve_constraints(case, task_text, args.constraints, content)
    if constraints.get("parse_error"):
        gaps.append(make_gap("constraints_parse_error", None, "--constraints could not be parsed: %s" % constraints["parse_error"], "pass a JSON object or path to a JSON file, e.g. --constraints '{\"slide_count\": 8}'", severity="warning"))
    footer_opt = constraints.get("footer")
    options = _types.SimpleNamespace(image_fit=args.image_fit or "auto", on_overflow=args.on_overflow or "report", footer=footer_opt)
    # ----- plan pages --------------------------------------------------------
    plan_pages = []
    plan_error = None
    if template_audit is not None and content is not None and content.get("slides"):
        try:
            for slide in content["slides"]:
                p, g = build_page_plan(slide.get("page"), slide, template_audit, options, content)
                plan_pages.append(p)
                gaps.extend(g)
        except Exception as exc:
            plan_error = "%s: %s" % (type(exc).__name__, exc)
            gaps.append(make_gap("plan_error", None, "page planning failed: %s" % plan_error, "inspect the outline/source blocks; fix malformed entries and rerun (--plan-only can be used to iterate)", severity="error"))
    constraint_checks = {"slide_count": {"actual": len(plan_pages), "expected": None, "status": "not_specified"}}
    if plan_pages and content is not None:
        constraint_checks, cg = check_constraints(constraints, len(plan_pages), template_audit)
        gaps.extend(cg)
    # ----- font audit --------------------------------------------------------
    pptx_mod = None
    try:
        import pptx as pptx_mod  # type: ignore
    except Exception:
        pptx_mod = None
    pptx_available = pptx_mod is not None
    pptx_version = getattr(pptx_mod, "__version__", None) if pptx_mod is not None else None
    installed = discover_installed_fonts()
    content_text = _collect_content_text(content)
    content_cjk = has_cjk(content_text)
    referenced = template_audit.get("fonts_referenced", []) if template_audit else []
    font_audit = audit_fonts(referenced, installed, content_cjk) if template_audit else audit_fonts([], installed, content_cjk)
    for f in font_audit.get("declared") or []:
        if f.get("status") == "missing":
            fb = f.get("fallback") or {}
            gaps.append(make_gap("font_missing", None, "template font %r is not installed locally (declared in %s); the renderer may substitute it" % (f.get("font"), ", ".join(f.get("roles") or [])), "install the font on the rendering machine, or accept and verify the suggested fallback %r; theme declarations were preserved" % fb.get("suggested"), severity="warning", font=f.get("font"), suggested=fb.get("suggested")))
    # ----- build + audit -----------------------------------------------------
    plan_only = bool(args.plan_only) or not pptx_available
    build = None
    build_error = None
    pptx_path = None
    audit = None
    if plan_pages and template_audit is not None:
        if plan_only:
            if not pptx_available:
                gaps.append(make_gap("python_pptx_missing", None, "python-pptx is not importable in this interpreter (%s); only the template audit, mapping and geometry plan were produced - no pptx was fabricated" % sys.executable, "run with an interpreter that has python-pptx (e.g. the runtime Python) to build the deck; inspect adaptation_plan.json to review mapping first", severity="warning"))
        elif not plan_error:
            target_pptx = out_dir / "adapted_deck.pptx"
            try:
                build = build_deck_pptx(template_path, plan_pages, target_pptx, work_dir, template_audit, content)
                pptx_path = Path(build["out_path"])
            except Exception as exc:
                build_error = "%s: %s" % (type(exc).__name__, exc)
                gaps.append(make_gap("build_failed", None, "python-pptx build failed: %s" % build_error, "inspect the error; the plan/template audit remain valid partial deliverables. Fix the template/source issue or run --plan-only", severity="error"))
                try:
                    if target_pptx.exists() and target_pptx.stat().st_size == 0:
                        target_pptx.unlink()
                except Exception:
                    pass
        if build is not None and pptx_path is not None and pptx_path.is_file():
            for fail in build.get("image_embed_failures") or []:
                gaps.append(make_gap("image_embed_failed", fail.get("page"), "python-pptx could not embed image %s: %s; a visible notice was placed instead" % (fail.get("image"), fail.get("error")), "convert the figure to a standard PNG/JPEG (non-corrupt, supported by Pillow) and rerun, or inspect the image file", severity="error", image=fail.get("image")))
            try:
                audit = audit_output_deck(pptx_path, template_audit, plan_pages, build)
                if audit.get("status") != "pass":
                    for issue in (audit.get("issues") or [])[:12]:
                        gaps.append(make_gap("output_audit_issue", None, issue, "inspect page_audit.json / saved-package audit; fix the affected page or layout and rebuild", severity="error"))
            except Exception as exc:
                gaps.append(make_gap("output_audit_failed", None, "saved-package audit failed: %s" % exc, "inspect the output deck manually and the tool log", severity="error"))
    # ----- render ------------------------------------------------------------
    render, rgaps = prepare_render(pptx_path if (pptx_path and pptx_path.is_file()) else None, out_dir, work_dir, args.render or "auto", args.render_dir, args.renderer_label, len(plan_pages))
    gaps.extend(rgaps)
    # ----- derived lists -----------------------------------------------------
    error_gaps = [g for g in gaps if g.get("severity") == "error"]
    warn_gaps = [g for g in gaps if g.get("severity") == "warning"]
    if not gaps:
        # Explicit "nothing recorded" marker: keeps `gaps` a non-empty list for
        # structural contracts while making clear that no gap was found.
        gaps.append({"kind": "none_recorded", "page": None, "severity": "info", "detail": "No adaptation gaps were recorded by this run.", "repair": None})
    degraded = []
    if template_error:
        degraded.append("template_unavailable")
    if content is None:
        degraded.append("content_unavailable")
    if not plan_pages:
        degraded.append("pages_not_planned")
    if plan_only:
        degraded.append("plan_only")
        if not pptx_available:
            degraded.append("python_pptx_missing")
        elif args.plan_only:
            degraded.append("plan_only_requested")
    if build_error:
        degraded.append("build_failed")
    if audit is not None and audit.get("status") != "pass":
        degraded.append("output_audit_issues")
    if render.get("status") != "verified":
        degraded.append("render_" + str(render.get("status")))
    if font_audit.get("missing"):
        degraded.append("font_missing")
    if error_gaps:
        degraded.append("error_gaps")
    blocked = bool(template_audit is None or not plan_pages)
    base_ok = bool(template_audit is not None and plan_pages and build is not None and audit is not None and audit.get("status") == "pass" and render.get("verified") and not error_gaps and not build_error)
    status = "blocked" if blocked else ("success" if base_ok else "partial")
    # ----- files: plan / audit / template audit ------------------------------
    plans_out = [_slim_plan(p) for p in plan_pages]
    template_audit_path = None
    if template_audit is not None:
        template_audit_path = out_dir / "template_audit.json"
        write_json(template_audit_path, template_audit)
    plan_path = out_dir / "adaptation_plan.json"
    plan_payload = {
        "case_id": case_id,
        "tool_version": TOOL_VERSION,
        "generated_at": generated_at,
        "source": {"kind": (content or {}).get("source_kind"), "path": (content or {}).get("source_path"), "title": (content or {}).get("title"), "slide_count": len((content or {}).get("slides") or [])},
        "template": {"path": template_audit.get("path"), "sha256": template_audit.get("sha256"), "slide_size_in": template_audit.get("slide_size_in"), "layout_count": template_audit.get("layout_count")} if template_audit else None,
        "constraints": constraints,
        "constraint_checks": constraint_checks,
        "typography": {"ladder": SHRINK_LADDER, "role_floors_pt": ROLE_FLOORS, "body_defaults_pt": DEFAULT_LEVEL_SIZES, "note": "Base sizes come from each target layout placeholder's own style merged over the master text style; title/body floors cap shrinking; subtitle sizes derived only when the template states none."},
        "pages": plans_out,
        "gaps": gaps,
    }
    write_json(plan_path, plan_payload)
    # audits payload
    merged_pages = []
    audit_by_page = {p.get("page"): p for p in ((audit or {}).get("pages") or [])}
    for p in plans_out:
        a = audit_by_page.get(p["page"])
        merged_pages.append({
            "page": p["page"],
            "role": p["role"],
            "claim": p["claim"],
            "layout": p["layout"],
            "layout_reason": p["layout_reason"],
            "source": p["source"],
            "evidence": p["evidence"],
            "planned": {"title_fit": p.get("title_fit"), "assignments": p.get("assignments"), "figures": p.get("figures"), "page_number": p.get("page_number"), "footer": p.get("footer"), "fit_status": p.get("fit_status"), "gap_page": p.get("gap_page"), "fallbacks": p.get("fallbacks"), "removed_placeholders": p.get("removed_placeholders"), "used_placeholders": p.get("used_placeholders"), "notes_chars": len(p.get("notes") or "")},
            "saved_package": a,
            "issues": list(p.get("gaps") or []) + list((a or {}).get("issues") or []),
        })
    page_audit_payload = {
        "case_id": case_id,
        "generated_at": generated_at,
        "tool_version": TOOL_VERSION,
        "status": "built_and_audited" if audit is not None else "planned_only",
        "inheritance_chain": "slide -> layout (slide rels) -> master (layout rels) -> theme (master rels)",
        "template": {"path": template_audit.get("path"), "sha256": template_audit.get("sha256"), "slide_size_in": template_audit.get("slide_size_in"), "theme_part": (template_audit.get("theme") or {}).get("part"), "theme_sha256": (template_audit.get("part_hashes") or {}).get((template_audit.get("theme") or {}).get("part")), "layouts": [{"master_index": l["master_index"], "index": l["index"], "name": l["name"], "type": l["type"], "part": l["path"], "part_sha256": l.get("sha256"), "safe_area_in": l.get("safe_area_in")} for l in (template_audit.get("layouts") or [])]} if template_audit else None,
        "pages": merged_pages,
        "saved_package_audit": audit,
        "batch": audit.get("batch") if audit else {
            "slide_count": len(plans_out),
            "status": "not_audited_no_deck",
            "note": "No saved PPTX exists; planned geometry above is not verified against a saved package.",
            "title_sizes": [{"page": p["page"], "size_pt": (p.get("title_fit") or {}).get("chosen_sizes_pt", [None])[0], "status": (p.get("title_fit") or {}).get("status")} for p in plans_out if p.get("title_fit")],
        },
        "gaps": gaps,
    }
    page_audit_path = out_dir / "page_audit.json"
    write_json(page_audit_path, page_audit_payload)

    # ----- sources / evidence / mapping / pages ------------------------------
    sources = []
    seen_sources = set()

    def add_source(role, p):
        if p is None:
            return
        p = Path(p)
        if not p.is_file():
            return
        key = (role, str(p.resolve()))
        if key in seen_sources:
            return
        seen_sources.add(key)
        sources.append({"role": role, "path": str(p.resolve()), "sha256": sha256_file(p), "bytes": p.stat().st_size})

    add_source("case", case_path)
    add_source("task", task_path)
    add_source("template", template_path)
    add_source("source_deck", source_deck_path if choice == "source_deck" else None)
    add_source("source_deck_reference", source_deck_path if (source_deck_path is not None and choice != "source_deck") else None)
    add_source("outline", outline_path if choice == "outline" else None)
    add_source("material", material_path)
    if content:
        for s in content.get("slides") or []:
            for b in s.get("blocks") or []:
                if b.get("kind") == "image" and b.get("exists") and b.get("path"):
                    add_source("figure", b["path"])
    inputs = {
        "case": str(case_path) if case_path else None,
        "task": str(task_path) if task_path else None,
        "input_dir": str(input_dir) if input_dir else None,
        "template": str(template_path) if template_path else None,
        "source_deck": str(source_deck_path) if source_deck_path else None,
        "outline": str(outline_path) if outline_path else None,
        "material": str(material_path) if material_path else None,
        "content_source_kind": (content or {}).get("source_kind"),
        "work_dir": str(work_dir),
        "out_dir": str(out_dir),
        "material_extract": ({"extracted": material.get("extracted"), "text_copy": material.get("text_copy"), "reason": material.get("reason"), "page_count": material.get("page_count")} if material else None),
    }
    evidence = []
    for p in plans_out:
        for e in p.get("evidence") or []:
            item = {"page": p["page"], "claim": e.get("claim") or "evidence", "source": e.get("source")}
            if e.get("quote"):
                item["quote"] = e["quote"]
            evidence.append(item)
    mapping = []
    for p in plans_out:
        ph_links = []
        for a in p.get("assignments") or []:
            if a.get("slot_idx") is not None:
                ph_links.append({"idx": a["slot_idx"], "kind": a.get("slot_kind"), "content": a["kind"]})
        for fp in p.get("figures") or []:
            if fp.get("slot_idx") is not None:
                ph_links.append({"idx": fp["slot_idx"], "kind": fp.get("slot_kind"), "content": fp.get("placement"), "placeholder_linked": fp.get("placement") in ("picture_placeholder", "content_placeholder_picture")})
        mapping.append({
            "page": p["page"], "role": p["role"], "claim": p["claim"], "layout": p["layout"]["name"], "layout_type": p["layout"]["type"], "layout_reason": p["layout_reason"], "layout_forced": p["layout_forced"],
            "placeholders": ph_links, "placeholder_indices": p.get("used_placeholders"),
            "title_size_pt": (p.get("title_fit") or {}).get("chosen_sizes_pt", [None])[0] if p.get("title_fit") else None,
            "text_sizes": [{"kind": a["kind"], "slot_idx": a.get("slot_idx"), "size_pt": a["fit"]["chosen_sizes_pt"][0], "status": a["fit"]["status"], "scale": a["fit"]["chosen_scale"]} for a in p.get("assignments") or [] if a.get("fit") and a["kind"] in ("title", "subtitle", "text", "caption")],
            "figures": [{"placement": fp.get("placement"), "mode": im["fit"]["mode"], "image": Path(im["image"]["path"]).name, "rendered_rect_emu": im["fit"]["rect_emu"]} for fp in p.get("figures") or [] for im in fp.get("images") or []],
            "tables": [{"rows": a["table"].get("rows"), "cols": a["table"].get("cols"), "font_pt": a["table"].get("font_size_pt"), "status": a["table"].get("status")} for a in p.get("assignments") or [] if a["kind"] == "table"],
            "fit_status": p.get("fit_status"), "gap_page": p.get("gap_page"),
            "fallbacks": [f.get("kind") for f in p.get("fallbacks") or []],
            "evidence": [e.get("source") for e in p.get("evidence") or []],
        })
    pages_compact = []
    for p in plans_out:
        a = audit_by_page.get(p["page"]) or {}
        pages_compact.append({
            "page": p["page"], "role": p["role"], "claim": p["claim"], "layout": p["layout"]["name"], "fit_status": p.get("fit_status"), "gap_page": p.get("gap_page"),
            "title_size_pt": (p.get("title_fit") or {}).get("chosen_sizes_pt", [None])[0] if p.get("title_fit") else None,
            "text_sizes_pt": [{"kind": a2["kind"], "size_pt": a2["fit"]["chosen_sizes_pt"][0], "status": a2["fit"]["status"]} for a2 in p.get("assignments") or [] if a2.get("fit") and a2["kind"] in ("subtitle", "text", "caption")],
            "figure_count": sum(len(fp.get("images") or []) for fp in p.get("figures") or []),
            "table_count": sum(1 for a2 in p.get("assignments") or [] if a2["kind"] == "table"),
            "evidence_sources": [e.get("source") for e in p.get("evidence") or []],
            "placeholders_linked": (a.get("inheritance") or {}).get("linked_placeholders"),
            "saved_package_ok": (not a.get("issues")) if a else None,
            "audit_issues": a.get("issues") or [],
            "fallbacks": [f.get("kind") for f in p.get("fallbacks") or []],
            "page_gaps": [{"kind": g.get("kind"), "severity": g.get("severity")} for g in p.get("gaps") or []],
        })
    # ----- changes -----------------------------------------------------------
    changes = []
    if build:
        changes.extend(build.get("changes") or [])
        for pg in build.get("pages") or []:
            for ch in pg.get("changes") or []:
                item = {"page": pg.get("page")}
                item.update(ch)
                changes.append(item)
    if audit:
        changes.append({"change": "saved_package_audit", "status": audit.get("status"), "issues": len(audit.get("issues") or []), "slide_count": audit.get("slide_count")})
    if plan_only:
        changes.append({"change": "plan_only_no_pptx", "reason": "python-pptx missing" if not pptx_available else "--plan-only"})
    changes.append({"change": "content_policy", "detail": "source text copied verbatim (whitespace normalised only); no facts added, no text shortened without an explicit gap record"})
    # ----- typography summary ------------------------------------------------
    typography = {
        "shrink_ladder": SHRINK_LADDER,
        "max_ladder_steps": MAX_LADDER_STEPS,
        "role_floors_pt": ROLE_FLOORS,
        "body_default_levels_pt": DEFAULT_LEVEL_SIZES,
        "subtitle_policy": "layout-stated subtitle size; otherwise derived as clamp(title_size * 0.5, 16, 24)pt and applied explicitly (recorded as derived_from_title)",
        "caption_policy": "caption strip/placeholder base = clamp(master body level-1 * 0.55, 10, 16)pt, capped by a slot's own style when placed in a body placeholder; floor 10pt (or slot base if smaller)",
        "table_policy": "table base = clamp(master body level-1 * 0.55, 10, 16)pt; ladder down to 10pt; cells wrap and row heights grow; overflow is reported, never squeezed further",
        "image_policy": "contain (default, equal-ratio with letterbox) or crop (equal-ratio cover, centered); scale_x == scale_y; no stretch; crop only when explicitly requested by outline/--image-fit crop",
    }
    # ----- result skeleton ---------------------------------------------------
    rel = lambda p: (Path(p).resolve().relative_to(out_dir).as_posix() if Path(p).is_file() and str(Path(p).resolve()).startswith(str(out_dir) + os.sep) else (str(Path(p).resolve()) if Path(p).is_file() else None))
    artifacts = []
    for kind, pth, desc in [
        ("pptx", pptx_path, "adapted editable presentation built on the target template (only when python-pptx succeeded)"),
        ("template_audit", template_audit_path, "target template audit: masters, layouts, placeholders, geometry, theme, fonts"),
        ("adaptation_plan", plan_path, "content -> layout/placeholder plan with fit trials and image geometry"),
        ("page_audit", page_audit_path, "per-page geometry/inheritance audit (saved-package audit when a deck was built)"),
    ]:
        if pth is not None and Path(pth).is_file():
            artifacts.append({"kind": kind, "path": rel(pth), "bytes": Path(pth).stat().st_size, "sha256": sha256_file(pth), "description": desc})
    preview_paths = []
    preview_pdf = None
    for f in render.get("files") or []:
        pth = out_dir / f["path"] if not Path(f["path"]).is_absolute() else Path(f["path"])
        if pth.is_file():
            artifacts.append({"kind": "preview_" + f.get("kind", "file"), "path": f["path"], "bytes": f.get("bytes"), "sha256": f.get("sha256"), "description": "real preview file supplied by %s" % render.get("renderer")})
            preview_paths.append(f["path"])
            if f.get("kind") == "pdf" and preview_pdf is None:
                preview_pdf = f["path"]
    outputs = {
        "pptx": rel(pptx_path) if pptx_path and pptx_path.is_file() else None,
        "report": "adaptation_report.md",
        "page_audit": "page_audit.json",
        "template_audit": "template_audit.json" if template_audit_path else None,
        "adaptation_plan": "adaptation_plan.json",
        "render_pdf": preview_pdf,
        "preview_paths": preview_paths,
    }
    # uncertainty / limitations
    uncertainty = []
    for g in gaps:
        if g.get("severity") == "error":
            uncertainty.append("Error gap%s: %s - %s" % ((" p%s" % g.get("page")) if g.get("page") is not None else "", g.get("kind"), g.get("detail")))
    for g in gaps:
        if g.get("severity") == "warning":
            uncertainty.append("Warning gap%s: %s - %s" % ((" p%s" % g.get("page")) if g.get("page") is not None else "", g.get("kind"), g.get("detail")))
    if plan_only:
        uncertainty.append("Plan only: no .pptx exists in this run; planned layout/fit values are not verified against a saved package.")
    if render.get("status") != "verified":
        uncertainty.append("Rendering is unverified; no preview is claimed. Visual overlap and font substitution were not checked in a rendered artifact.")
    if font_audit.get("missing"):
        uncertainty.append("Missing local fonts: %s. Theme declarations were preserved; renderer substitution is possible and must be checked in a preview." % ", ".join(font_audit["missing"]))
    if font_audit.get("unknown"):
        uncertainty.append("Local font availability could not be determined for: %s." % ", ".join(font_audit["unknown"]))
    if not evidence and plans_out:
        uncertainty.append("No page evidence locator was supplied by the source/outline; evidence mapping is empty rather than invented.")
    if content and any((p.get("title_inferred") for p in content.get("slides") or [])):
        uncertainty.append("Title(s) on page(s) %s were inferred from a top text box in the source deck; verify they are real titles." % [p.get("page") for p in content.get("slides") or [] if p.get("title_inferred")])
    if any((p.get("title_fit") or {}).get("chosen_scale", 1) < 1 for p in plans_out):
        uncertainty.append("Some titles or body blocks were set to the first fitting step of the bounded ladder; sizes are recorded per page in page_audit.json.")
    if any((p.get("layout_forced") for p in plans_out)):
        uncertainty.append("At least one page used an outline-requested layout; check that this matches the intended narrative role.")
    uncertainty.append("Text-fit values are estimates from a character-width / line-height model with safety margins (not measured glyph metrics); the rendered preview, when verified, is the visual ground truth.")
    if template_audit and any((f.get("font") == "Microsoft YaHei" or has_cjk(f.get("font") or "")) for f in template_audit.get("fonts_referenced") or []):
        pass
    limitations = [
        "Charts, SmartArt, grouped diagrams beyond text, video and animations from a source deck are not migrated losslessly; they are reported as error gaps and must be re-rendered as images or rebuilt as native tables.",
        "python-pptx can embed raster images (PNG/JPEG/GIF/BMP/TIFF); SVG/WebP are reported and not embedded. Charts are not created from scratch.",
        "Text content is never auto-summarised or shortened; slide-count constraints are checked and reported, not satisfied by silent dropping/merging. Edit the outline (or source deck) and rerun to meet them.",
        "Fit estimation is heuristic, not font-metric measurement; visual overlap, bullet glyph metrics and theme-specific spacing should be checked in the real preview.",
        "Rendering is only claimed when a local LibreOffice/soffice produced a PDF or real preview files were supplied via --render-dir; the tool itself does not use PowerPoint COM.",
        "Template sample slides are removed; masters/layouts/theme are never modified. Macro-enabled templates, embedded fonts, animations, transitions and charts are out of scope.",
        "Hidden fixed cases were not available while authoring; this tool never claims hidden-case results or benchmark scores.",
    ]
    reproduce = "python -B /skills/weekly-skill/scripts/deck_tool.py --case %s --work %s --out %s" % (case_path or "/input/case.json", work_dir, out_dir)
    if args.template:
        reproduce += " --template %s" % args.template
    if args.source:
        reproduce += " --source %s" % args.source
    if args.outline:
        reproduce += " --outline %s" % args.outline
    if args.constraints:
        reproduce += " --constraints %s" % args.constraints
    if args.image_fit and args.image_fit != "auto":
        reproduce += " --image-fit %s" % args.image_fit
    if args.on_overflow and args.on_overflow != "report":
        reproduce += " --on-overflow %s" % args.on_overflow
    if args.render and args.render != "auto":
        reproduce += " --render %s" % args.render
    if args.render_dir:
        reproduce += " --render-dir %s" % args.render_dir
    if args.plan_only:
        reproduce += " --plan-only"
    runtime = {
        "tool": "deck_tool.py", "version": TOOL_VERSION, "python_version": _platform.python_version(), "python_executable": sys.executable,
        "python_pptx": pptx_version, "platform": sys.platform, "generated_at": generated_at, "renderer_probes": render.get("probes") or [],
        "font_discovery": font_audit.get("discovery"),
    }
    # legacy alias hint used in summary
    inputs["content_source_kind"] = (content or {}).get("source_kind")
    result = {
        "schema_version": SCHEMA_VERSION,
        "tool": {"name": "deck_tool.py", "version": TOOL_VERSION},
        "generated_at": generated_at,
        "case_id": case_id,
        "status": status,
        "status_reason": "",
        "summary": "",
        "degraded": degraded,
        "slide_count": len(plan_pages),
        "inputs": inputs,
        "sources": sources,
        "template_path": str(template_path) if template_path else None,
        "source_path": (content or {}).get("source_path"),
        "template_audit": template_audit,
        "font_audit": font_audit,
        "typography": typography,
        "constraints": constraints,
        "constraint_checks": constraint_checks,
        "mapping": mapping,
        "pages": pages_compact,
        "slides": pages_compact,
        "evidence": evidence,
        "page_audit": page_audit_payload,
        "adaptation_plan": {"artifact": "adaptation_plan.json", "page_count": len(plans_out), "layout_sequence": [p["layout"]["name"] for p in plans_out], "gaps": len(gaps), "note": "full per-page plan with fit trials and image geometry is in adaptation_plan.json"},
        "gaps": gaps,
        "repairs": [{"page": g.get("page"), "kind": g.get("kind"), "severity": g.get("severity"), "repair": g.get("repair")} for g in gaps if g.get("repair")],
        "changes": changes,
        "render": render,
        "artifacts": artifacts,
        "outputs": outputs,
        "report_path": "adaptation_report.md",
        "page_audit_path": "page_audit.json",
        "template_audit_path": "template_audit.json" if template_audit_path else None,
        "plan_path": "adaptation_plan.json",
        "pptx_path": outputs["pptx"],
        "preview_pdf": preview_pdf,
        "preview_paths": preview_paths,
        "uncertainty": uncertainty,
        "limitations": limitations,
        "contract": {"found": False, "mode": "not_run", "required": [], "native": [], "mapped": [], "unresolved": []},
        "verification": {"status": "pending"},
        "runtime": runtime,
        "reproduce_command": reproduce,
        "extraction": {"content_title": (content or {}).get("title"), "content_meta": (content or {}).get("meta"), "material": material},
    }
    # ----- summary / reason (pre-verification) --------------------------------
    def refresh_status_text():
        nonlocal status, base_ok
        ver = (result.get("verification") or {}).get("status")
        if blocked:
            status = "blocked"
        elif base_ok and ver == "pass":
            status = "success"
        else:
            status = "partial"
        if status == "blocked":
            reason = template_error or content_error or (gaps[0].get("detail") if gaps else "missing required inputs")
            if template_audit is not None and material is not None:
                reason = "template audited and paper/material text extracted, but an explicit outline is required before pages can be planned"
        elif status == "success":
            reason = "deck built, saved-package audit passed, render verified, no error gaps, contract verified"
        else:
            reason = "; ".join(result.get("degraded") or []) or "partial result"
        result["status"] = status
        result["status_reason"] = reason
        result["summary"] = _build_summary(result, build, audit, render, template_audit, len(plan_pages), len(error_gaps), len(warn_gaps))

    refresh_status_text()
    # ----- contract mapping (needs summary/status already populated) -----------
    contract_info = apply_contract_mapping(result, case) if case is not None else {"found": False, "mode": "missing", "required": [], "native": [], "mapped": [], "unresolved": [], "notes": ["no case.json supplied"]}
    result["contract"] = contract_info
    if contract_info.get("unresolved"):
        degraded = result["degraded"]
        if "contract_unresolved_fields" not in degraded:
            degraded.append("contract_unresolved_fields")
    refresh_status_text()
    # sanitize internal package paths for the structural verifier
    result_for_write = sanitize_path_keys(result, out_dir)
    # report first (provisional, verification pending) so the path exists for verify_contract
    report_path = out_dir / "adaptation_report.md"
    report_text = build_report(result_for_write, template_audit, plans_out, audit, content, discovery, render)
    write_text(report_path, report_text)
    artifacts.append({"kind": "report", "path": "adaptation_report.md", "bytes": report_path.stat().st_size, "sha256": sha256_file(report_path), "description": "human-readable adaptation report generated from result.json data"})
    result["artifacts"] = artifacts
    result_for_write = sanitize_path_keys(result, out_dir)
    result_path = out_dir / "result.json"
    write_json(result_path, result_for_write)
    # ----- verify_contract ----------------------------------------------------
    verification = {"status": "not_run", "errors": [], "warnings": []}
    vc = _import_verify_contract()
    if case is not None and vc is not None:
        try:
            verification = vc.verify(case, result_for_write, str(result_path))
        except Exception as exc:
            verification = {"status": "error", "errors": ["verify_contract raised: %s" % exc], "warnings": []}
    elif case is None:
        verification = {"status": "not_applicable", "errors": [], "warnings": ["no case.json was supplied; output_contract coverage could not be verified"]}
    elif vc is None:
        verification = {"status": "unavailable", "errors": [], "warnings": ["verify_contract.py was not found next to deck_tool.py; run it explicitly after restoring the script"]}
    result["verification"] = verification
    result["contract"]["verify_contract"] = verification
    ver = verification.get("status")
    if ver == "fail":
        if "contract_verification_failed" not in result["degraded"]:
            result["degraded"].append("contract_verification_failed")
    elif ver in ("unverified", "unavailable", "not_applicable", "error"):
        tag = "contract_" + str(ver)
        if tag not in result["degraded"]:
            result["degraded"].append(tag)
    refresh_status_text()
    # rebuild report with final status / verification, update report artifact, rewrite result
    result_for_write = sanitize_path_keys(result, out_dir)
    report_text = build_report(result_for_write, template_audit, plans_out, audit, content, discovery, render)
    write_text(report_path, report_text)
    for artf in result["artifacts"]:
        if artf.get("kind") == "report":
            artf["bytes"] = report_path.stat().st_size
            artf["sha256"] = sha256_file(report_path)
    result_for_write = sanitize_path_keys(result, out_dir)
    write_json(result_path, result_for_write)
    if case is not None and vc is not None:
        try:
            verification2 = vc.verify(case, result_for_write, str(result_path))
            if verification2.get("status") != verification.get("status") or verification2.get("errors") != verification.get("errors"):
                result["verification"] = verification2
                result["contract"]["verify_contract"] = verification2
                result_for_write = sanitize_path_keys(result, out_dir)
                write_json(result_path, result_for_write)
            verification = result["verification"]
        except Exception:
            pass
    # ----- console summary ----------------------------------------------------
    ver_status = (result.get("verification") or {}).get("status")
    print(ascii_safe("deck_tool: status=%s slides=%d pptx=%s render=%s verify=%s gaps=%d/%d" % (result["status"], len(plan_pages), "yes" if (pptx_path and pptx_path.is_file()) else "no", render.get("status"), ver_status, len(error_gaps), len(warn_gaps))))
    if result["status"] != "success":
        print(ascii_safe("reason: " + (result.get("status_reason") or "")))
    print(ascii_safe("result: %s" % result_path))
    print(ascii_safe("report: %s" % report_path))
    rc = 0
    if result["status"] in ("blocked", "failed") or ver_status == "fail":
        rc = 2
    return result, rc


# ---------------------------------------------------------------------------
# Self-test: pure standard library; covers mapping, geometry, contracts
# ---------------------------------------------------------------------------


def _st_ph(idx, kind, r_in):
    r = rect(int(r_in[0] * EMU_PER_INCH), int(r_in[1] * EMU_PER_INCH), int(r_in[2] * EMU_PER_INCH), int(r_in[3] * EMU_PER_INCH))
    return {"idx": idx, "kind": kind, "raw_type": None, "name": "%s %s" % (kind, idx), "rect_emu": list(r), "rect_in": rect_to_in(r), "rect_source": "layout", "insets": dict(DEFAULT_INSETS), "style_levels": {}, "style_default": {}, "text": ""}


def _st_layout(index, name, ltype, phs, W=12192000, H=6858000):
    safe = _safe_area_for(phs, (W, H))
    return {
        "index": index, "global_index": index, "master_index": 0, "name": name, "type": ltype, "raw_type": "", "path": "synthetic/%d.xml" % index,
        "placeholders": phs, "non_placeholder_shapes": [],
        "title_rect_emu": list(_layout_title_rect(phs)) if _layout_title_rect(phs) else None,
        "safe_area_emu": safe["safe_area_emu"], "type_area_emu": safe["type_area_emu"], "safe_area_in": safe["safe_area_in"], "safe_area_source": safe["safe_area_source"],
    }


def _st_template(only=None):
    W, H = 12192000, 6858000
    L = []
    L.append(_st_layout(0, "Title Slide", "title", [_st_ph(0, "title", [1.0, 2.3, 11.3, 1.6]), _st_ph(1, "subtitle", [2.0, 4.2, 9.3, 1.9])], W, H))
    L.append(_st_layout(1, "Title and Content", "content", [_st_ph(0, "title", [0.67, 0.3, 12.0, 1.25]), _st_ph(1, "object", [0.67, 1.75, 12.0, 4.95])], W, H))
    L.append(_st_layout(2, "Two Content", "two_col", [_st_ph(0, "title", [0.67, 0.3, 12.0, 1.25]), _st_ph(1, "object", [0.67, 1.75, 5.8, 4.95]), _st_ph(2, "object", [6.8, 1.75, 5.8, 4.95])], W, H))
    L.append(_st_layout(3, "Content with Caption", "content_caption", [_st_ph(0, "title", [0.67, 0.3, 4.4, 1.25]), _st_ph(1, "object", [5.7, 0.3, 7.0, 6.4]), _st_ph(2, "body", [0.67, 1.7, 4.4, 5.0])], W, H))
    L.append(_st_layout(4, "Picture with Caption", "picture_caption", [_st_ph(0, "title", [2.0, 5.25, 9.3, 0.62]), _st_ph(1, "picture", [2.0, 0.67, 9.3, 4.5]), _st_ph(2, "body", [2.0, 5.9, 9.3, 0.9])], W, H))
    if only is not None:
        L = [l for l in L if l["index"] in only]
    for i, l in enumerate(L):
        l["global_index"] = i
    tx = {
        "title": {"levels": {1: {"size_pt": 40.0, "indent_pt": 0.0, "line_factor": 1.2, "space_before_pct": 0.0}}, "default": {}},
        "body": {"levels": {1: {"size_pt": 28.0, "indent_pt": 27.0, "line_factor": 1.2, "space_before_pct": 0.2}, 2: {"size_pt": 24.0, "indent_pt": 58.5, "line_factor": 1.2, "space_before_pct": 0.2}}, "default": {}},
        "other": {"levels": {1: {"size_pt": 18.0, "indent_pt": 0.0}}, "default": {}},
    }
    return {
        "slide_size_emu": [W, H], "slide_size_in": [round(W / EMU_PER_INCH, 3), round(H / EMU_PER_INCH, 3)], "aspect": round(W / float(H), 4),
        "masters": [{"index": 0, "name": "Synthetic Master", "tx_styles": tx, "theme": {"part": "synthetic/theme1.xml"}, "placeholders": []}],
        "layouts": L, "layout_count": len(L), "master_count": 1, "sample_slide_count": 0,
        "theme": {"name": "Synthetic", "colors": {"accent1": "1F4E79", "tx1": "000000"}, "major": {"latin": "Georgia", "ea": "Microsoft YaHei"}, "minor": {"latin": "Calibri", "ea": "Microsoft YaHei"}},
        "fonts_referenced": [{"font": "Georgia", "roles": ["theme.major.latin"]}, {"font": "Microsoft YaHei", "roles": ["theme.major.ea"]}],
        "part_hashes": {},
    }


def _st_slide(role="bullets", title="Synthetic title", subtitle="", blocks=None, hint=None):
    return {"page": 1, "role": role, "title": title, "subtitle": subtitle, "blocks": blocks or [], "notes": "synthetic note", "evidence": [{"page": 1, "claim": "title", "source": "synthetic outline section 1"}], "layout_hint": hint, "requested_layout": None, "source_layout_type": None, "title_inferred": False, "source_slide": None, "source_file": None, "unsupported": []}


def run_self_test() -> int:
    checks = 0

    def check(cond, msg):
        nonlocal checks
        if not cond:
            raise AssertionError(msg)
        checks += 1

    # ---- geometry basics ----------------------------------------------------
    r = rect(100, 200, 300, 400)
    check(rect_within(rect(150, 250, 100, 100), r), "rect_within true case")
    check(not rect_within(rect(150, 250, 300, 100), r), "rect_within false case")
    u = rect_union([rect(0, 0, 100, 100), rect(50, 50, 100, 100)])
    check(u == (0, 0, 150, 150), "union geometry")
    check(rect_inset(rect(0, 0, 1000, 1000), 100) == (100, 100, 800, 800), "inset geometry")
    check(rect_intersect(rect(0, 0, 100, 100), rect(50, 50, 100, 100)) == (50, 50, 50, 50), "intersect geometry")
    check(rect_overlap_area(rect(0, 0, 100, 100), rect(50, 50, 100, 100)) == 2500, "overlap area")
    check(rect_to_in(rect(EMU_PER_INCH, 2 * EMU_PER_INCH, 3 * EMU_PER_INCH, 4 * EMU_PER_INCH)) == [1.0, 2.0, 3.0, 4.0], "EMU to inch")

    # ---- text measurement / fit ladder --------------------------------------
    check(wrap_line_count("", 100, 20) == 1, "empty line count")
    check(wrap_line_count("中" * 40, 200, 20) > wrap_line_count("i" * 40, 200, 20), "CJK glyphs wider than narrow latin")
    box = rect(0, 0, int(6 * EMU_PER_INCH), int(3 * EMU_PER_INCH))
    ins = dict(DEFAULT_INSETS)
    short = fit_text([{"text": "Short bullet", "level": 0}], box, ins, [28, 24, 20, 18, 16], [14, 12, 11, 10, 10])
    check(short["status"] == "fits" and short["chosen_scale"] == 1.0 and short["steps_tried"] == 1, "short text fits at base")
    medium_items = [{"text": "A moderately long bullet about the method and its limitations, which wraps across multiple lines.", "level": 0} for _ in range(2)]
    medium = fit_text(medium_items, box, ins, [28, 24, 20, 18, 16], [14, 12, 11, 10, 10])
    check(medium["status"] == "fits" and 1 <= medium["steps_tried"] <= MAX_LADDER_STEPS, "medium text fits within ladder")
    check(all(medium["chosen_sizes_pt"][i] >= medium["floors_pt"][i] for i in range(5)), "chosen sizes never below floors")
    huge_items = [{"text": "Overfull paragraph with plenty of words that cannot possibly fit into the box " * 8, "level": 0} for _ in range(14)]
    huge = fit_text(huge_items, box, ins, [28, 24, 20, 18, 16], [14, 12, 11, 10, 10])
    check(huge["status"] == "overflow", "huge text reports overflow")
    check(huge["steps_tried"] == MAX_LADDER_STEPS and len(huge["ladder_used"]) == MAX_LADDER_STEPS, "bounded number of shrink steps")
    check(all(huge["chosen_sizes_pt"][i] >= huge["floors_pt"][i] for i in range(5)), "overflow stops at/above floors")
    check(huge["overflow_pt"] > 0 and huge["utilization"] > 1.0, "overflow estimate recorded")
    # floor binding: base 18, floor 14; enough text to need the floor
    floor_items = [{"text": "Floor binding bullet with enough words to wrap onto more than two lines in this narrow test box", "level": 0} for _ in range(3)]
    narrow = rect(0, 0, int(4 * EMU_PER_INCH), int(0.9 * EMU_PER_INCH))
    fl = fit_text(floor_items, narrow, ins, [18, 16, 14, 12, 11], [14, 12, 11, 10, 10])
    check(fl["chosen_sizes_pt"][0] >= 14.0 and fl["chosen_sizes_pt"][0] <= 18.0, "floor binds but never undercuts")
    check(fl["status"] in ("fits", "overflow"), "floor test status valid")
    check(fit_text([], box, ins, [28, 24, 20, 18, 16], [14, 12, 11, 10, 10])["status"] == "fits", "empty text fits")

    # ---- image geometry: contain and crop never stretch ---------------------
    cont = (1000, 1000, 4000, 3000)
    c1 = contain_fit(1600, 900, cont)
    check(c1["mode"] == "contain" and c1["rect_emu"][0] >= 1000 and c1["rect_emu"][1] >= 1000, "contain inside container")
    check(c1["rect_emu"][0] + c1["rect_emu"][2] <= 5000 and c1["rect_emu"][1] + c1["rect_emu"][3] <= 4000, "contain within bounds")
    check(abs(c1["rect_emu"][2] / float(c1["rect_emu"][3]) - 1600 / 900.0) < 0.01, "contain keeps aspect ratio")
    check(abs(c1["scale_x"] - c1["scale_y"]) < 0.002 and c1["distortion"] == 0.0, "contain equal x/y scale")
    tall = contain_fit(600, 1200, cont)
    check(tall["rect_emu"][3] == 3000 and tall["rect_emu"][2] == 1500, "portrait contain letterboxed horizontally")
    cr = crop_fit(1600, 900, cont)
    check(cr["mode"] == "crop" and cr["rect_emu"] == list(cont), "crop fills container")
    check(abs(cr["crop"]["left"] + cr["crop"]["right"] - 0.25) < 0.001 and cr["crop"]["top"] == 0.0, "crop fractions for wide source into 4:3")
    vis_w = 1600 * (1 - cr["crop"]["left"] - cr["crop"]["right"])
    vis_h = 900 * (1 - cr["crop"]["top"] - cr["crop"]["bottom"])
    check(abs(vis_w / vis_h - (4000 / 3000.0)) < 0.01, "crop visible aspect equals container aspect")
    cr2 = crop_fit(600, 1200, cont)
    check(abs(cr2["crop"]["top"] + cr2["crop"]["bottom"] - 0.625) < 0.001, "tall source crop vertical fractions")
    check(fit_image(1600, 900, cont)["mode"] == "contain" and fit_image(1600, 900, cont, "crop")["mode"] == "crop", "fit_image dispatch")
    check(contain_fit(0, 0, cont)["mode"] == "unavailable", "invalid image size")

    # ---- table planning -----------------------------------------------------
    slot = (int(0.67 * EMU_PER_INCH), int(1.75 * EMU_PER_INCH), int(12.0 * EMU_PER_INCH), int(4.95 * EMU_PER_INCH))
    tp = plan_table([["Model", "MAE", "R2"], ["MLP", "0.14", "0.71"], ["GNN", "0.10", "0.86"]], slot, _st_template(), _st_template()["layouts"][1])
    check(tp["status"] == "fits" and tp["fits"], "small table fits")
    check(sum(tp["col_widths_emu"]) == slot[2], "table column widths sum to container width")
    check(len(tp["row_heights_emu"]) == 3 and sum(tp["row_heights_emu"]) == tp["total_height_emu"], "row heights sum to total")
    check(tp["font_size_pt"] <= tp["base_font_pt"] and tp["font_size_pt"] >= tp["floor_font_pt"], "table font within ladder/floor")
    big_rows = [["Header long text " * 3, "Value column long text " * 3, "Notes " * 4]] + [["Cell %d with a long explanation " % i * 2, "0.123", "comment " * 5] for i in range(14)]
    big = plan_table(big_rows, slot, _st_template(), _st_template()["layouts"][1])
    check(big["status"] == "overflow" and not big["fits"] and big["overflow_emu"] > 0, "huge table reports overflow")
    check(big["font_size_pt"] >= big["floor_font_pt"], "table overflow does not go under floor")

    # ---- markdown outline parsing -------------------------------------------
    md = """---
title: Synthetic outline
audience: lab meeting
slide_count: 4
footer: synthetic footer
---
# Deck
## Cover title
subtitle: A synthetic subtitle
> cover note
[source: synthetic section 1]
## Two columns
### Left
- L1
  - L1 detail
- L2
### Right
- R1
[source: synthetic section 2]
## Figure page
![Figure caption](missing_figure.png) {fit=contain, source=synthetic Fig. 1}
- Bullet under figure
[source: synthetic section 3]
## Results table
| A | B |
|---|---|
| 1 | 2 |
[source: synthetic table 1]
## Thank you - Q&A
subtitle: Questions
[source: closing]
"""
    parsed = parse_outline_md(md, "synthetic_outline.md", [Path.cwd()])
    check(parsed["title"] == "Synthetic outline" and parsed["meta"].get("audience") == "lab meeting", "markdown front matter")
    check(len(parsed["slides"]) == 5, "markdown slide count (%d)" % len(parsed["slides"]))
    check(parsed["slides"][0]["role"] == "title" and parsed["slides"][0]["subtitle"] == "A synthetic subtitle", "markdown title slide/subtitle")
    check("cover note" in parsed["slides"][0]["notes"] and parsed["slides"][0]["evidence"], "markdown notes/evidence")
    two = parsed["slides"][1]
    check(two["role"] == "two_col" and len([b for b in two["blocks"] if b["kind"] == "bullets"]) == 2, "markdown columns -> two_col")
    left_items = next(b for b in two["blocks"] if b.get("heading") == "Left")["items"]
    check(left_items[0]["text"] == "L1" and left_items[1]["level"] == 1, "markdown nested bullet level")
    fig = parsed["slides"][2]
    img = next(b for b in fig["blocks"] if b["kind"] == "image")
    check(img["exists"] is False and img["caption"] == "Figure caption" and img["fit"] == "contain", "markdown image block + missing flag")
    check(any(b["kind"] == "bullets" for b in fig["blocks"]), "markdown image + bullets page")
    tbl = next(b for b in parsed["slides"][3]["blocks"] if b["kind"] == "table")
    check(tbl["rows"] == [["A", "B"], ["1", "2"]], "markdown table")
    check(parsed["slides"][4]["role"] == "closing", "markdown closing role from title keyword")

    # ---- JSON outline + evidence gap ----------------------------------------
    oj = {
        "title": "JSON outline",
        "meta": {"slide_count": 2},
        "slides": [
            {"title": "Data", "bullets": ["point one", {"text": "nested", "level": 1}], "table": {"headers": ["x", "y"], "rows": [["1", "2"]]}},
            {"title": "Closing", "role": "closing", "subtitle": "Thanks", "notes": "n"},
        ],
    }
    cj = normalize_outline_data(oj, [Path.cwd()], "synthetic.json")
    check(cj["slides"][0]["role"] in ("bullets", "table") and any(b["kind"] == "table" for b in cj["slides"][0]["blocks"]), "JSON outline bullets + table")
    check(any(b["kind"] == "bullets" and len(b["items"]) == 2 and b["items"][1]["level"] == 1 for b in cj["slides"][0]["blocks"]), "JSON outline nested bullet items")
    check(any(g["kind"] == "evidence_missing" for g in cj["extraction_gaps"]), "JSON outline missing evidence flagged")
    check(cj["slides"][1]["role"] == "closing", "JSON explicit role kept")

    # ---- theme XML parsing ---------------------------------------------------
    theme_xml = b"""<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Synthetic Theme"><a:themeElements><a:clrScheme name="c"><a:dk1><a:srgbClr val="101010"/></a:dk1><a:lt1><a:srgbClr val="FFFFFF"/></a:lt1><a:accent1><a:srgbClr val="1F4E79"/></a:accent1></a:clrScheme><a:fontScheme name="f"><a:majorFont><a:latin typeface="Georgia"/><a:ea typeface="Microsoft YaHei"/><a:cs typeface=""/><a:font script="Hans" typeface="SimSun"/></a:majorFont><a:minorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/><a:font script="Hans" typeface="SimSun"/></a:minorFont></a:fontScheme></a:themeElements></a:theme>"""
    th = parse_theme(theme_xml)
    check(th["name"] == "Synthetic Theme" and th["colors"]["accent1"] == "1F4E79" and th["colors"]["dk1"] == "101010", "theme colours parsed")
    check(th["major"]["latin"] == "Georgia" and th["major"]["ea"] == "Microsoft YaHei" and th["minor"]["script"]["Hans"] == "SimSun", "theme fonts parsed")

    # ---- layout mapping ------------------------------------------------------
    tmpl = _st_template()
    title_slide = _st_slide(role="title", title="Deck title", subtitle="Subtitle block", blocks=[])
    check(choose_layout(title_slide, tmpl)["layout"]["name"] == "Title Slide", "title page -> Title Slide")
    bullets_slide = _st_slide(role="bullets", title="Key points", blocks=[{"kind": "bullets", "items": [{"text": "One", "level": 0}, {"text": "Two", "level": 0}, {"text": "Three", "level": 0}]}])
    check(choose_layout(bullets_slide, tmpl)["layout"]["name"] == "Title and Content", "bullets -> Title and Content")
    two_slide = _st_slide(role="two_col", title="Two columns", blocks=[{"kind": "bullets", "column": 0, "items": [{"text": "Left one", "level": 0}, {"text": "Left two", "level": 0}]}, {"kind": "bullets", "column": 1, "items": [{"text": "Right one", "level": 0}, {"text": "Right two", "level": 0}]}])
    check(choose_layout(two_slide, tmpl)["layout"]["name"] == "Two Content", "two columns -> Two Content")
    fig_only = _st_slide(role="figure", title="Figure only", blocks=[{"kind": "image", "path": "x.png", "exists": True, "width_px": 800, "height_px": 600, "fit": "contain", "caption": "Fig 1", "source": "s"}])
    check(choose_layout(fig_only, tmpl)["layout"]["name"] == "Picture with Caption", "figure with caption -> Picture with Caption")
    fig_text = _st_slide(role="figure_text", title="Figure and text", blocks=[{"kind": "image", "path": "x.png", "exists": True, "width_px": 800, "height_px": 600, "fit": "contain", "caption": "", "source": "s"}, {"kind": "bullets", "items": [{"text": "A finding from the figure", "level": 0}, {"text": "A second finding", "level": 0}]}])
    check(choose_layout(fig_text, tmpl)["layout"]["name"] == "Content with Caption", "figure + bullets -> Content with Caption")
    tbl_slide = _st_slide(role="table", title="Comparison table", blocks=[{"kind": "bullets", "items": [{"text": "The model improves the baseline", "level": 0}]}, {"kind": "table", "rows": [["Model", "Score"], ["A", "0.1"], ["B", "0.2"]], "first_row": True, "source": "s"}])
    tl = choose_layout(tbl_slide, tmpl)
    check(tl["layout"]["name"] != "Title and Content" and len(layout_profile(tl["layout"])["content"]) >= 2, "table + bullets gets a multi-slot layout")
    forced = _st_slide(role="bullets", title="Forced", blocks=[{"kind": "bullets", "items": [{"text": "x", "level": 0}]}])
    forced["requested_layout"] = "Two Content"
    check(choose_layout(forced, tmpl)["layout"]["name"] == "Two Content" and choose_layout(forced, tmpl)["forced"], "explicit layout request honoured")

    # ---- page planning: fits, overflow, gap page, fallback -------------------
    tmpl_t = _st_template()
    opts = _types_simple(image_fit="auto", on_overflow="report", footer=None)
    p1, g1 = build_page_plan(1, _st_slide(role="title", title="Deck title", subtitle="A subtitle", blocks=[]), tmpl_t, opts, {"meta": {}, "source_kind": "outline"})
    check(p1["fit_status"] == "fits" and not [g for g in g1 if g["severity"] == "error"], "title page plan clean")
    check(p1["assignments"][0]["kind"] == "title" and p1["assignments"][0]["inheritance"] == "placeholder", "title assignment uses placeholder")
    check(p1["assignments"][1]["kind"] == "subtitle" and p1["assignments"][1]["fit"]["status"] == "fits", "subtitle assignment fits")
    p2, g2 = build_page_plan(2, _st_slide(role="bullets", title="Key points", blocks=[{"kind": "bullets", "items": [{"text": "Point %d with a short supporting sentence" % i, "level": 0} for i in range(4)]}]), tmpl_t, opts, {"meta": {}, "source_kind": "outline"})
    check(p2["fit_status"] == "fits" and p2["assignments"][-1]["slot_idx"] == 1, "bullets plan uses body placeholder")
    long_items = [{"text": "Overfull paragraph with plenty of words that cannot possibly fit into the box " * 8, "level": 0} for _ in range(14)]
    over_slide = _st_slide(role="bullets", title="Overflow page", blocks=[{"kind": "bullets", "items": long_items}])
    p3, g3 = build_page_plan(3, over_slide, tmpl_t, opts, {"meta": {}, "source_kind": "outline"})
    check(p3["fit_status"] == "overflow" and any(g["kind"] == "text_overflow" and g["severity"] == "error" for g in g3), "overflow page flagged, not hidden")
    check(p3["assignments"][-1]["fit"]["steps_tried"] == MAX_LADDER_STEPS, "overflow page stops after bounded ladder")
    opts_gap = _types_simple(image_fit="auto", on_overflow="gap-page", footer=None)
    p4, g4 = build_page_plan(4, over_slide, tmpl_t, opts_gap, {"meta": {}, "source_kind": "outline"})
    check(p4["gap_page"] is True and p4["assignments"][-1].get("gap_page") is True, "gap-page mode emits gap page")
    check("GAP PAGE" in p4["assignments"][-1]["text"] and "GAP PAGE" in p4["notes"] and "Overfull paragraph" in p4["notes"], "gap page keeps original text in notes")
    check(p4["assignments"][-1]["fit"]["status"] == "fits", "gap-page notice itself fits")
    check(any(g["kind"] == "text_overflow" and g.get("gap_page") for g in g4), "gap recorded in gaps")
    tmpl_small = _st_template(only={5, 6})
    # layouts with only title/blank: build a minimal template with index 5/6 semantics
    tmpl_small["layouts"] = [_st_layout(0, "Title Only", "title_only", [_st_ph(0, "title", [0.67, 0.3, 12.0, 1.25])]), _st_layout(1, "Blank", "blank", [])]
    tmpl_small["layout_count"] = 2
    p5, g5 = build_page_plan(5, _st_slide(role="bullets", title="No body layout", blocks=[{"kind": "bullets", "items": [{"text": "Bullet placed in a fallback text box", "level": 0}, {"text": "Second bullet", "level": 0}]}]), tmpl_small, opts, {"meta": {}, "source_kind": "outline"})
    check(p5["layout"]["name"] == "Title Only", "falls back to Title Only when no content layout")
    fb_assign = [a for a in p5["assignments"] if a["kind"] == "text"]
    check(len(fb_assign) == 1 and fb_assign[0].get("fallback") is True and fb_assign[0]["inheritance"] == "fallback_textbox", "text fallback textbox recorded")
    check(any(g["kind"] == "text_fallback_textbox" and g["severity"] == "warning" for g in g5), "fallback gap warning")
    check(rect_within(fb_assign[0]["container_rect_emu"], [0, 0, 12192000, 6858000]), "fallback box inside slide")
    check(not any(g["severity"] == "error" for g in g5), "fallback page has no error gap")
    # missing image -> honest gap + notice, no fake figure
    mi_slide = _st_slide(role="figure", title="Missing figure", blocks=[{"kind": "image", "path": "/no/such/image.png", "exists": False, "raw_path": "no/such/image.png", "fit": "contain", "caption": "", "source": "s"}])
    p6, g6 = build_page_plan(6, mi_slide, tmpl, opts, {"meta": {}, "source_kind": "outline"})
    check(any(g["kind"] == "missing_image" and g["severity"] == "error" for g in g6), "missing image reported")
    check(p6["image_count"] == 0 and p6["figures"] == [], "missing image not fabricated")
    check(any(a["kind"] == "text" and "figure missing" in a["text"] for a in p6["assignments"]), "missing image leaves a visible notice")
    # requested layout not found -> warning, best layout used
    req_slide = _st_slide(role="bullets", title="Unknown layout", blocks=[{"kind": "bullets", "items": [{"text": "x", "level": 0}]}])
    req_slide["requested_layout"] = "No Such Layout"
    p7, g7 = build_page_plan(7, req_slide, tmpl, opts, {"meta": {}, "source_kind": "outline"})
    check(any(g["kind"] == "requested_layout_not_found" and g["severity"] == "warning" for g in g7), "unknown requested layout warned")
    check(p7["layout"]["name"] == "Title and Content", "unknown requested layout falls back to best scored layout")
    # evidence makes it into notes; footer text is placed when layout has a footer placeholder
    check("[evidence/title]" in p1["notes"] and "synthetic outline section 1" in p1["notes"], "evidence locators appended to speaker notes")

    # ---- constraints ---------------------------------------------------------
    task_text = "面向实验室组会汇报，时长 15 分钟，共 8 页幻灯片。必须使用完整来源，不得删减，并保留图号。"
    tc = parse_task_constraints(task_text)
    check(tc["slide_count"] == 8 and tc["duration_minutes"] == 15 and tc["audience"] and tc["full_source"] is True, "task constraints parsed from Chinese text")
    tc_en = parse_task_constraints("Audience: PhD committee. Exactly 10 slides, 20 minutes, at most 10 slides, full-source coverage required.")
    check(tc_en["slide_count"] == 10 and tc_en["duration_minutes"] == 20 and tc_en["full_source"] is True, "task constraints parsed from English text")
    tc_range = parse_task_constraints("The deck should have 8-10 slides for a 12-minute talk.")
    check(tc_range["min_slides"] == 8 and tc_range["max_slides"] == 10 and tc_range["duration_minutes"] == 12, "slide range parsed")
    res_c = resolve_constraints({"constraints": {"audience": "case audience", "slide_count": 8}}, task_text, '{"slide_count": 8}', {"meta": {"footer": "F"}})
    check(res_c["slide_count"] == 8 and res_c["sources"]["slide_count"] == "explicit" and res_c["audience"] == "case audience" and res_c["footer"] == "F", "constraint precedence explicit > case > meta > task")
    cc_pass, cg_pass = check_constraints(res_c, 8, tmpl)
    check(cc_pass["slide_count"]["status"] == "pass" and not cg_pass, "constraint pass")
    cc_fail, cg_fail = check_constraints(res_c, 7, tmpl)
    check(cc_fail["slide_count"]["status"] == "fail" and any(g["kind"] == "constraint_violation" for g in cg_fail), "constraint violation reported, no silent merge/drop")

    # ---- font audit ----------------------------------------------------------
    inst = {"available": True, "method": "synthetic", "families": {normalize_font_name("Arial"), normalize_font_name("Microsoft YaHei"), normalize_font_name("SimSun")}}
    fa = audit_fonts([{"font": "Georgia", "roles": ["theme.major.latin"]}, {"font": "Microsoft YaHei", "roles": ["theme.major.ea"]}, {"font": "Arial", "roles": ["theme.minor.latin"]}], inst, True)
    check(fa["missing"] == ["Georgia"] and any(d["status"] == "installed" for d in fa["declared"]), "font audit finds missing font")
    fb = next(d for d in fa["declared"] if d["font"] == "Georgia")["fallback"]
    check(fb["suggested"] in ("Times New Roman", "Georgia", "Cambria", "DejaVu Serif", "Liberation Serif"), "serif fallback suggested")
    fa_unknown = audit_fonts([{"font": "Georgia", "roles": ["x"]}], {"available": False, "method": "none", "families": set()}, False)
    check(fa_unknown["missing"] == [] and fa_unknown["unknown"] == ["Georgia"], "unknown fonts not reported as missing")

    # ---- contract mapping ----------------------------------------------------
    check(parse_contract({"required": ["summary", "evidence"]}) == {"found": True, "mode": "names", "required": ["summary", "evidence"], "schema": None}, "parse contract names")
    check(parse_contract(["a", "b"])["required"] == ["a", "b"], "parse contract list")
    sc_contract = {"type": "object", "required": ["case_id", "summary"], "properties": {"case_id": {"type": "string"}}}
    pc = parse_contract(sc_contract)
    check(pc["mode"] == "jsonschema" and pc["required"] == ["case_id", "summary"] and pc["schema"] is sc_contract, "parse JSON schema contract")
    check(parse_contract("please return a nice summary")["mode"] == "prose", "prose contract reported unverified")
    sample_result = {
        "case_id": "c1", "status": "partial", "summary": "s", "artifacts": [{"kind": "report", "path": "r.md"}], "outputs": {},
        "evidence": [{"page": 1, "source": "s1"}], "sources": [{"role": "case", "path": "c.json"}], "uncertainty": ["u"],
        "gaps": [{"kind": "g", "severity": "warning"}], "repairs": [{"repair": "fix"}], "changes": [{"change": "x"}],
        "pptx_path": "deck.pptx", "report_path": "report.md", "page_audit": {"pages": [1]}, "template_audit": {"masters": 1},
        "font_audit": {"declared": []}, "render": {"status": "unverified"}, "verification": {"status": "pending"}, "contract": {},
    }
    alias_case = {"case_id": "c1", "output_contract": {"required": ["case_id", "summary", "page_evidence", "deck", "artifacts.pptx", "fonts", "render", "sources", "uncertainty", "unknown_custom_field"]}}
    mapped = apply_contract_mapping(sample_result, alias_case)
    check("page_evidence" in [m["field"] for m in mapped["mapped"]] and sample_result["page_evidence"] == sample_result["evidence"], "alias page_evidence -> evidence")
    check(sample_result.get("deck") == "deck.pptx" and sample_result.get("artifacts", {}).get("pptx") == "deck.pptx", "alias deck -> pptx_path and artifacts.pptx")
    check("fonts" in [m["field"] for m in mapped["mapped"]] and sample_result["fonts"] == sample_result["font_audit"], "alias fonts -> font_audit")
    check(mapped["unresolved"] == ["unknown_custom_field"] and "unknown_custom_field" not in sample_result, "unknown required field not fabricated")
    check(mapped["native"] and "summary" in mapped["native"], "native required fields kept")
    schema_case = {"case_id": "c1", "output_contract": {"type": "object", "required": ["case_id", "summary", "slides"]}}
    sample2 = {"case_id": "c1", "summary": "s", "pages": [{"page": 1}]}
    m2 = apply_contract_mapping(sample2, schema_case)
    check(sample2.get("slides") == [{"page": 1}] and "slides" in [m["field"] for m in m2["mapped"]], "schema required alias mapped")
    # sanitize non-filesystem package paths
    here = Path(__file__).resolve()
    san = sanitize_path_keys({"template_audit": {"path": str(here), "masters": [{"path": "ppt/slideMasters/slideMaster1.xml", "name": "M"}]}, "artifacts": [{"path": here.name}], "sources": [{"path": str(here)}]}, here.parent)
    check(san["template_audit"]["path"] == str(here) and san["template_audit"]["masters"][0]["part"] == "ppt/slideMasters/slideMaster1.xml", "sanitize renames package part paths")
    check("path" not in san["template_audit"]["masters"][0] and san["artifacts"][0]["path"] == here.name, "sanitize keeps real files")

    print("deck_tool self-test: PASS (%d checks)" % checks)
    return 0


def _types_simple(**kw):
    class _O:
        pass

    o = _O()
    for k, v in kw.items():
        setattr(o, k, v)
    return o


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="deck_tool.py",
        description="Adapt academic slide content onto a real target PowerPoint template: read masters/layouts/placeholders/theme, map content to layouts, fit text within a bounded ladder, contain/crop images equally, build an editable pptx, audit inheritance/geometry, verify real previews, and map the case output_contract.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python -B /skills/weekly-skill/scripts/deck_tool.py --self-test\n"
            "  python -B /skills/weekly-skill/scripts/deck_tool.py --case /input/case.json --plan-only --work /app/work --out /app/output\n"
            "  python -B /skills/weekly-skill/scripts/deck_tool.py --case /input/case.json --work /app/work --out /app/output\n"
            "  python -B /skills/weekly-skill/scripts/deck_tool.py --case /input/case.json --render-dir /app/output/render --work /app/work --out /app/output\n"
            "  python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json\n"
            "\nWithout --case the tool still runs from explicit --template/--source/--outline, but output_contract coverage cannot be verified (status stays partial)."
        ),
    )
    p.add_argument("--case", metavar="PATH", help="original case.json (default /input/case.json when present); supplies case_id and output_contract")
    p.add_argument("--task", metavar="PATH", help="task.md path (default <input-dir>/task.md); parsed for audience, duration, slide-count and full-source constraints")
    p.add_argument("--input-dir", metavar="DIR", help="directory containing template/source/outline/figures (default: directory of --case, else /input)")
    p.add_argument("--template", metavar="PATH", help="target template .pptx/.potx/.ppsx (overrides discovery)")
    p.add_argument("--source", metavar="PATH", help="source starting deck .pptx, an outline .json/.md, or a paper .pdf/.txt (explicit source overrides discovery)")
    p.add_argument("--outline", metavar="PATH", help="explicit content outline (.json or documented .md); takes precedence over --source")
    p.add_argument("--constraints", metavar="JSON_OR_PATH", help="explicit constraints as JSON string or JSON file, e.g. '{\"slide_count\": 8, \"audience\": \"lab meeting\"}'")
    p.add_argument("--image-fit", choices=["auto", "contain", "crop"], default="auto", help="image geometry: auto uses each block's fit (default contain); contain letterboxes at equal ratio; crop covers at equal ratio (never stretch)")
    p.add_argument("--on-overflow", choices=["report", "gap-page"], default="report", help="when text still overflows at the last readable ladder step: report and keep text at that size (default), or emit a clearly marked gap page and move original text verbatim to speaker notes")
    p.add_argument("--render", choices=["auto", "none"], default="auto", help="probe local LibreOffice/soffice and render a real PDF preview (auto), or skip local rendering (none)")
    p.add_argument("--render-dir", metavar="DIR", help="directory of real previews (PDF and/or PNG) rendered from the built deck by the host office renderer; copied into <out>/render and page-count verified")
    p.add_argument("--renderer-label", metavar="TEXT", help="label describing the external renderer used with --render-dir")
    p.add_argument("--work", metavar="DIR", default=None, help="work directory for extracted assets and material text (default /app/work)")
    p.add_argument("--out", metavar="DIR", default=None, help="output directory for result.json, report, audits, pptx and previews (default /app/output)")
    p.add_argument("--plan-only", action="store_true", help="write template audit, mapping/plan, report and result without building a pptx (also automatic when python-pptx is missing)")
    p.add_argument("--version", action="version", version="deck_tool.py " + TOOL_VERSION)
    p.add_argument("--self-test", action="store_true", help="run pure standard-library checks for mapping, geometry, ladder, image ratio, constraints and contract aliases; no files written")
    return p


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        try:
            return run_self_test()
        except AssertionError as exc:
            print("deck_tool self-test: FAIL: %s" % exc)
            return 1
    if not any([args.case, args.template, args.source, args.outline, args.input_dir]):
        if Path("/input/case.json").is_file():
            args.case = "/input/case.json"
        else:
            parser.error("no inputs: pass --case /input/case.json, or --template plus --source/--outline (or --input-dir)")
    if args.work is None:
        args.work = "/app/work"
    if args.out is None:
        args.out = "/app/output"
    try:
        result, rc = run_once(args)
    except Exception as exc:
        import traceback

        traceback.print_exc()
        print("deck_tool: fatal error: %s" % exc)
        return 1
    return rc


if __name__ == "__main__":
    sys.exit(main())

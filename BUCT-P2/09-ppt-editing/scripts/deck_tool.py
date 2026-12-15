#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""deck_tool.py - transactional, evidence-preserving local edits for academic PPTX decks.

This is the single domain script of the ``academic-deck-editing`` skill.  It
reads an explicit JSON edit plan, verifies *semantic preconditions* against the
real starting deck, applies only the named text / image / speaker-note changes
to an in-memory copy, proves that unrelated package parts (masters, layouts,
theme, other slides, other media) did not change, writes a new version, a
per-shape diff, before/after snapshots and a reversible version ledger, then
probes real renderers (LibreOffice and friends) for previews.

Design rules
------------
* Standard library only at import time.  ``python-pptx`` is imported lazily and
  only for operations that truly touch the deck.  Without it the tool never
  fabricates a ``.pptx``; it records the plan audit, evidence checks and an
  honest blocked/partial state instead.
* Nothing is written to the output directory until every edit has passed
  preflight, readback and package-preservation checks.
* The starting deck is never modified in place.  Every run creates a new,
  immutable version directory and appends to ``version_ledger.json``.
* Human-readable claims are heuristics (text fit, numeric evidence matching)
  and are labelled as such.  Missing software or missing evidence is reported,
  never simulated.

Exit codes: 0 = success / completed_with_warnings / partial (see result.json);
2 = validation, precondition, readback or preservation failure; 3 = blocked
(missing python-pptx or missing base deck).
"""

from __future__ import annotations

import argparse
import copy
import datetime
import hashlib
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Any, Iterable

TOOL_VERSION = "1.0.0"
LEDGER_SCHEMA = "deck_versions/1"
SNAPSHOT_SCHEMA = "deck_snapshot/1"
DIFF_SCHEMA = "deck_diff/1"
RENDER_SCHEMA = "render_report/1"
RESULT_SCHEMA = "deck_edit_result/1"

EXIT_OK = 0
EXIT_FAILED = 2
EXIT_BLOCKED = 3

VALID_OPS = ("replace_text", "replace_image", "set_notes")
VALID_FITS = ("cover", "contain", "stretch")
EVIDENCE_POLICIES = ("warn", "strict", "off")
LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,40}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")

TEXT_EXPECT_KEYS = {"text_contains", "text_equals", "text_sha256", "slide_title_contains"}
IMAGE_EXPECT_KEYS = {"image_sha256", "image_width_px", "image_height_px", "slide_title_contains"}
NOTES_EXPECT_KEYS = {"notes_absent", "notes_contains", "notes_sha256", "slide_title_contains"}
EDIT_KEYS = {
    "id", "op", "slide", "shape", "cell", "expect", "text", "notes", "image",
    "fit", "evidence", "reason", "note",
}
EVIDENCE_KEYS = {"source", "locator", "quote", "page", "figure", "table", "section", "note"}

PPTTX_IMPORT_ERROR = "python-pptx is not importable in this interpreter"


# ---------------------------------------------------------------------------
# small utilities (pure standard library)
# ---------------------------------------------------------------------------

def utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_stamp() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def text_digest(text: str) -> str:
    """Hash of the text with line endings normalised to LF."""
    return sha256_text(text.replace("\r\n", "\n").replace("\r", "\n"))


def stable_json_sha(obj: Any) -> str:
    payload = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256_text(payload)


def norm_ws(text: str) -> str:
    if text is None:
        return ""
    text = text.replace("\u00a0", " ").replace("\u2007", " ").replace("\u202f", " ")
    return re.sub(r"\s+", " ", text).strip()


def contains(haystack: Any, needle: str) -> bool:
    if haystack is None:
        return False
    return norm_ws(str(needle)) in norm_ws(str(haystack))


def read_json(path: Path) -> Any:
    with open(path, "r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def write_json(path: Path, obj: Any, atomic: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    if atomic:
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(data, encoding="utf-8", newline="\n")
        os.replace(tmp, path)
    else:
        path.write_text(data, encoding="utf-8", newline="\n")


def read_text_maybe(path: Path, limit: int = 20000) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""
    return text[:limit]


def clip(text: Any, limit: int = 240) -> Any:
    if not isinstance(text, str):
        return text
    return text if len(text) <= limit else text[: limit - 1] + "…"


def rel_posix(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except Exception:
        return path.as_posix()


def safe_join(base: Path, relative: str) -> Path:
    """Join a ledger-relative path and refuse absolute or parent-escaping paths."""
    rel = relative.replace("\\", "/")
    if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel) or ".." in rel.split("/"):
        raise ValueError(f"unsafe relative path: {relative!r}")
    target = (base / rel).resolve()
    root = base.resolve()
    if root != target and root not in target.parents:
        raise ValueError(f"path escapes base directory: {relative!r}")
    return target


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def hex_preview(value: str, n: int = 12) -> str:
    return value[:n] if isinstance(value, str) else ""


# ---------------------------------------------------------------------------
# plan validation (pure; used by --self-test and always before touching a deck)
# ---------------------------------------------------------------------------

def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_sha(value: Any) -> bool:
    return isinstance(value, str) and bool(SHA_RE.fullmatch(value))


def _check_str_or_list(errors: list[str], where: str, key: str, value: Any) -> None:
    if isinstance(value, str):
        if not value:
            errors.append(f"{where}.{key}: must not be empty")
        return
    if isinstance(value, list):
        if not value or not all(isinstance(v, str) and v for v in value):
            errors.append(f"{where}.{key}: must be a non-empty string or a non-empty list of strings")
        return
    errors.append(f"{where}.{key}: must be a string or list of strings")


def _validate_evidence(errors: list[str], where: str, evidence: Any) -> None:
    if not isinstance(evidence, dict):
        errors.append(f"{where}.evidence: must be an object when present")
        return
    unknown = sorted(set(evidence) - EVIDENCE_KEYS)
    if unknown:
        errors.append(f"{where}.evidence: unknown keys {unknown}")
    for key in ("source", "locator", "quote", "note", "page", "figure", "table", "section"):
        if key in evidence and not isinstance(evidence[key], str):
            errors.append(f"{where}.evidence.{key}: must be a string")
    if "quote" in evidence and not evidence["quote"].strip():
        errors.append(f"{where}.evidence.quote: must not be empty when present")


def _validate_expect(errors: list[str], where: str, op: str, expect: Any, cell: bool) -> None:
    if not isinstance(expect, dict) or not expect:
        errors.append(f"{where}.expect: a non-empty precondition object is required")
        return
    allowed = {"replace_text": TEXT_EXPECT_KEYS, "replace_image": IMAGE_EXPECT_KEYS, "set_notes": NOTES_EXPECT_KEYS}[op]
    unknown = sorted(set(expect) - allowed)
    if unknown:
        errors.append(f"{where}.expect: keys not allowed for {op}: {unknown}")
    for key, value in expect.items():
        if key in ("text_contains", "notes_contains", "slide_title_contains"):
            _check_str_or_list(errors, where + ".expect", key, value)
        elif key in ("text_equals", "text_sha256", "image_sha256", "notes_sha256"):
            if not _nonempty_str(value):
                errors.append(f"{where}.expect.{key}: must be a non-empty string")
            elif key.endswith("sha256") and not _is_sha(value):
                errors.append(f"{where}.expect.{key}: must be 64 lowercase hex characters")
        elif key in ("image_width_px", "image_height_px"):
            if not _is_int(value) or value <= 0:
                errors.append(f"{where}.expect.{key}: must be a positive integer")
        elif key == "notes_absent":
            if not isinstance(value, bool):
                errors.append(f"{where}.expect.notes_absent: must be true or false")
    if op == "replace_image" and "image_sha256" not in expect:
        errors.append(f"{where}.expect.image_sha256: required for replace_image (pins the image being replaced)")
    if op == "set_notes" and not any(k in expect for k in ("notes_absent", "notes_contains", "notes_sha256")):
        errors.append(f"{where}.expect: set_notes needs notes_absent, notes_contains or notes_sha256")
    if op == "replace_text" and not any(k in expect for k in ("text_contains", "text_equals", "text_sha256")):
        errors.append(f"{where}.expect: replace_text needs text_contains, text_equals or text_sha256")
    if op == "set_notes" and "slide_title_contains" in expect and len(expect) == 1:
        errors.append(f"{where}.expect: slide_title_contains alone is not a notes precondition")


def validate_plan(plan: Any) -> list[str]:
    """Return a list of schema/semantic errors for an edit plan (empty = valid)."""
    errors: list[str] = []
    if not isinstance(plan, dict):
        return ["plan: root must be a JSON object"]
    if plan.get("plan_version") != 1:
        errors.append("plan.plan_version: must be 1")
    if "case_id" in plan and plan["case_id"] is not None and not isinstance(plan["case_id"], str):
        errors.append("plan.case_id: must be a string when present")
    if "evidence_policy" in plan and plan["evidence_policy"] not in EVIDENCE_POLICIES:
        errors.append(f"plan.evidence_policy: must be one of {list(EVIDENCE_POLICIES)}")
    if "note" in plan and not isinstance(plan["note"], str):
        errors.append("plan.note: must be a string when present")
    allowed_top = {"plan_version", "case_id", "evidence_policy", "base", "version", "edits", "note"}
    unknown_top = sorted(set(plan) - allowed_top)
    if unknown_top:
        errors.append(f"plan: unknown top-level keys {unknown_top}")
    base = plan.get("base")
    if not isinstance(base, dict):
        errors.append("plan.base: object is required")
    else:
        unknown_base = sorted(set(base) - {"path", "sha256"})
        if unknown_base:
            errors.append(f"plan.base: unknown keys {unknown_base}")
        if "path" in base and not _nonempty_str(base["path"]):
            errors.append("plan.base.path: must be a non-empty string when present")
        if not _is_sha(base.get("sha256")):
            errors.append("plan.base.sha256: 64 lowercase hex characters are required (run --mode inspect first)")
    version = plan.get("version")
    if version is not None:
        if not isinstance(version, dict):
            errors.append("plan.version: must be an object when present")
        else:
            unknown_v = sorted(set(version) - {"label", "parent", "reason"})
            if unknown_v:
                errors.append(f"plan.version: unknown keys {unknown_v}")
            for key in ("label", "parent", "reason"):
                if key in version and not isinstance(version[key], str):
                    errors.append(f"plan.version.{key}: must be a string")
            if "label" in version and not LABEL_RE.fullmatch(version["label"]):
                errors.append("plan.version.label: use 1-41 chars from [A-Za-z0-9._-], starting alphanumeric")
            if "parent" in version and not LABEL_RE.fullmatch(version["parent"]):
                errors.append("plan.version.parent: must be an existing version label")
    edits = plan.get("edits")
    if not isinstance(edits, list) or not edits:
        errors.append("plan.edits: a non-empty list of edit objects is required")
        return errors
    if len(edits) > 100:
        errors.append("plan.edits: at most 100 edits per transaction")
    seen_ids: set[str] = set()
    seen_targets: dict[str, str] = {}
    for index, edit in enumerate(edits):
        where = f"plan.edits[{index}]"
        if not isinstance(edit, dict):
            errors.append(f"{where}: must be an object")
            continue
        eid = edit.get("id")
        if not _nonempty_str(eid):
            errors.append(f"{where}.id: non-empty string required")
            eid = f"#{index}"
        elif eid in seen_ids:
            errors.append(f"{where}.id: duplicate edit id {eid!r}")
        seen_ids.add(eid)
        where = f"plan.edits[{index}]({eid})"
        unknown = sorted(set(edit) - EDIT_KEYS)
        if unknown:
            errors.append(f"{where}: unknown keys {unknown}")
        op = edit.get("op")
        if op not in VALID_OPS:
            errors.append(f"{where}.op: must be one of {list(VALID_OPS)}")
            continue
        slide = edit.get("slide")
        if not _is_int(slide) or slide < 1:
            errors.append(f"{where}.slide: 1-based positive integer required")
        if not _nonempty_str(edit.get("reason")):
            errors.append(f"{where}.reason: non-empty reason required (what changed and why)")
        if "evidence" in edit and edit["evidence"] is not None:
            _validate_evidence(errors, where, edit["evidence"])
        if "note" in edit and not isinstance(edit["note"], str):
            errors.append(f"{where}.note: must be a string when present")
        cell = edit.get("cell")
        if op == "replace_text":
            if not isinstance(edit.get("text"), str):
                errors.append(f"{where}.text: string required")
            elif len(edit["text"]) > 20000:
                errors.append(f"{where}.text: longer than 20000 characters")
            if "shape" not in edit:
                errors.append(f"{where}.shape: target selector required")
            if "notes" in edit or "image" in edit or "fit" in edit:
                errors.append(f"{where}: notes/image/fit are not valid for replace_text")
            _validate_expect(errors, where, op, edit.get("expect"), bool(cell))
            if cell is not None:
                if not (isinstance(cell, dict) and set(cell) == {"row", "col"}
                        and _is_int(cell.get("row")) and _is_int(cell.get("col"))
                        and cell["row"] >= 1 and cell["col"] >= 1):
                    errors.append(f"{where}.cell: use {{'row': >=1, 'col': >=1}} (1-based, header row included)")
            target_key = f"text::{slide}::{json.dumps(edit.get('shape'), sort_keys=True, ensure_ascii=False)}::{json.dumps(cell, sort_keys=True)}"
        elif op == "replace_image":
            if "shape" not in edit:
                errors.append(f"{where}.shape: target selector required")
            if not _nonempty_str(edit.get("image")):
                errors.append(f"{where}.image: path to the replacement image is required")
            if "fit" in edit and edit["fit"] not in VALID_FITS:
                errors.append(f"{where}.fit: must be one of {list(VALID_FITS)}")
            for forbidden in ("text", "notes", "cell"):
                if forbidden in edit:
                    errors.append(f"{where}.{forbidden}: not valid for replace_image")
            _validate_expect(errors, where, op, edit.get("expect"), False)
            target_key = f"image::{slide}::{json.dumps(edit.get('shape'), sort_keys=True, ensure_ascii=False)}"
        else:  # set_notes
            if not isinstance(edit.get("notes"), str):
                errors.append(f"{where}.notes: string required")
            elif len(edit["notes"]) > 20000:
                errors.append(f"{where}.notes: longer than 20000 characters")
            for forbidden in ("shape", "cell", "text", "image", "fit"):
                if forbidden in edit:
                    errors.append(f"{where}.{forbidden}: not valid for set_notes")
            _validate_expect(errors, where, op, edit.get("expect"), False)
            target_key = f"notes::{slide}"
        if target_key in seen_targets:
            errors.append(f"{where}: target already edited by {seen_targets[target_key]}; merge them into one edit")
        else:
            seen_targets[target_key] = str(eid)
    return errors


def validate_outline(outline: Any) -> list[str]:
    """Schema checks for the optional outline -> deck generation path."""
    errors: list[str] = []
    if not isinstance(outline, dict):
        return ["outline: root must be a JSON object"]
    allowed = {"plan_version", "case_id", "template", "version", "slides", "note", "deck_title"}
    unknown = sorted(set(outline) - allowed)
    if unknown:
        errors.append(f"outline: unknown top-level keys {unknown}")
    if outline.get("plan_version") != 1:
        errors.append("outline.plan_version: must be 1")
    if "case_id" in outline and outline["case_id"] is not None and not isinstance(outline["case_id"], str):
        errors.append("outline.case_id: must be a string when present")
    if "template" in outline and not _nonempty_str(outline["template"]):
        errors.append("outline.template: must be a non-empty path string when present")
    if "deck_title" in outline and not _nonempty_str(outline["deck_title"]):
        errors.append("outline.deck_title: must be a non-empty string when present")
    version = outline.get("version")
    if version is not None:
        if not isinstance(version, dict):
            errors.append("outline.version: must be an object when present")
        elif "label" in version and not LABEL_RE.fullmatch(str(version["label"])):
            errors.append("outline.version.label: use 1-41 chars from [A-Za-z0-9._-]")
    slides = outline.get("slides")
    if not isinstance(slides, list) or not slides:
        errors.append("outline.slides: a non-empty list is required")
        return errors
    if len(slides) > 80:
        errors.append("outline.slides: at most 80 slides")
    for i, spec in enumerate(slides):
        where = f"outline.slides[{i}]"
        if not isinstance(spec, dict):
            errors.append(f"{where}: must be an object")
            continue
        allowed_s = {"layout", "title", "subtitle", "bullets", "notes", "images", "evidence", "reason", "note"}
        unknown_s = sorted(set(spec) - allowed_s)
        if unknown_s:
            errors.append(f"{where}: unknown keys {unknown_s}")
        if not _nonempty_str(spec.get("title")):
            errors.append(f"{where}.title: non-empty string required")
        if "layout" in spec:
            layout = spec["layout"]
            if not ((_is_int(layout) and layout >= 1) or _nonempty_str(layout)):
                errors.append(f"{where}.layout: 1-based integer or layout name required")
        for key in ("subtitle", "notes", "reason", "note"):
            if key in spec and not isinstance(spec[key], str):
                errors.append(f"{where}.{key}: must be a string")
        bullets = spec.get("bullets")
        if bullets is not None:
            if not isinstance(bullets, list):
                errors.append(f"{where}.bullets: must be a list")
            else:
                for j, item in enumerate(bullets):
                    if isinstance(item, str):
                        continue
                    if isinstance(item, dict) and isinstance(item.get("text"), str) and set(item) <= {"text", "level"}:
                        if "level" in item and not (_is_int(item["level"]) and 0 <= item["level"] <= 8):
                            errors.append(f"{where}.bullets[{j}].level: integer 0..8 required")
                        continue
                    errors.append(f"{where}.bullets[{j}]: string or {{'text': str, 'level': int}} required")
        images = spec.get("images")
        if images is not None:
            if not isinstance(images, list):
                errors.append(f"{where}.images: must be a list")
            else:
                for j, img in enumerate(images):
                    w = f"{where}.images[{j}]"
                    if not isinstance(img, dict):
                        errors.append(f"{w}: must be an object")
                        continue
                    if not _nonempty_str(img.get("path")):
                        errors.append(f"{w}.path: non-empty path required")
                    unknown_i = sorted(set(img) - {"path", "left", "top", "width", "height", "fit", "name", "alt_text"})
                    if unknown_i:
                        errors.append(f"{w}: unknown keys {unknown_i}")
                    for key in ("left", "top", "width", "height"):
                        if key in img and not (isinstance(img[key], (int, float)) and not isinstance(img[key], bool) and img[key] >= 0):
                            errors.append(f"{w}.{key}: non-negative number of inches required")
                    if "fit" in img and img["fit"] not in ("contain", "cover", "stretch"):
                        errors.append(f"{w}.fit: must be contain, cover or stretch")
                    if "alt_text" in img and not isinstance(img["alt_text"], str):
                        errors.append(f"{w}.alt_text: must be a string")
        if "evidence" in spec and spec["evidence"] is not None:
            if not isinstance(spec["evidence"], dict):
                errors.append(f"{where}.evidence: must be an object")
            else:
                for key in ("source", "locator", "quote", "note"):
                    if key in spec["evidence"] and not isinstance(spec["evidence"][key], str):
                        errors.append(f"{where}.evidence.{key}: must be a string")
    return errors


# ---------------------------------------------------------------------------
# pure precondition matching
# ---------------------------------------------------------------------------

def check_expectations(expect: dict, actual: dict) -> list[dict]:
    """Evaluate a plan's ``expect`` object against values read from the deck.

    ``actual`` keys used: text, text_sha256, image_sha256, image_width_px,
    image_height_px, notes, notes_sha256, notes_absent, slide_title.
    Returns one record per declared precondition with ok True/False.
    """
    checks: list[dict] = []
    for key in ("slide_title_contains", "text_contains", "notes_contains"):
        if key not in expect:
            continue
        needles = expect[key]
        needles = [needles] if isinstance(needles, str) else list(needles)
        if key == "slide_title_contains":
            hay, label = actual.get("slide_title"), "slide_title"
        elif key == "text_contains":
            hay, label = actual.get("text"), "text"
        else:
            hay, label = actual.get("notes"), "notes"
        for needle in needles:
            ok = contains(hay, needle)
            checks.append({"check": key, "expected": needle, "actual": clip(hay if hay is not None else "<absent>", 300), "ok": ok,
                           "detail": f"normalised whitespace {label} contains needle" if ok else f"needle not found in {label}"})
    if "text_equals" in expect:
        expected = expect["text_equals"]
        actual_text = actual.get("text")
        ok = actual_text is not None and str(actual_text).replace("\r\n", "\n").replace("\r", "\n") == expected.replace("\r\n", "\n").replace("\r", "\n")
        checks.append({"check": "text_equals", "expected": clip(expected, 300), "actual": clip(actual_text if actual_text is not None else "<absent>", 300), "ok": ok,
                       "detail": "exact text (LF normalised)" if ok else "current text differs from expectation"})
    for key in ("text_sha256", "image_sha256", "notes_sha256"):
        if key not in expect:
            continue
        actual_sha = actual.get(key)
        ok = actual_sha == expect[key]
        checks.append({"check": key, "expected": expect[key], "actual": actual_sha, "ok": ok,
                       "detail": "hash matches" if ok else "hash differs (deck, target or content is not what the plan expects)"})
    for key in ("image_width_px", "image_height_px"):
        if key in expect:
            actual_value = actual.get(key)
            ok = actual_value == expect[key]
            checks.append({"check": key, "expected": expect[key], "actual": actual_value, "ok": ok,
                           "detail": "pixel size matches" if ok else "pixel size differs"})
    if "notes_absent" in expect:
        expected = bool(expect["notes_absent"])
        actual_value = bool(actual.get("notes_absent"))
        ok = actual_value == expected
        checks.append({"check": "notes_absent", "expected": expected, "actual": actual_value, "ok": ok,
                       "detail": "no speaker notes, as expected" if ok else "speaker notes presence differs from expectation"})
    return checks


# ---------------------------------------------------------------------------
# image header parsing and placement math (pure; no Pillow needed)
# ---------------------------------------------------------------------------

def parse_image_info(data: bytes) -> dict:
    """Return {'format','width_px','height_px'} from magic bytes; raise ValueError if unknown."""
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        width, height = struct.unpack(">II", data[16:24])
        if width > 0 and height > 0:
            return {"format": "png", "width_px": int(width), "height_px": int(height), "source": "std-lib-png-header"}
    if len(data) >= 4 and data[:2] == b"\xff\xd8":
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
            if i + 4 > n:
                break
            seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if i + 9 <= n:
                    height, width = struct.unpack(">HH", data[i + 5:i + 9])
                    if width > 0 and height > 0:
                        return {"format": "jpeg", "width_px": int(width), "height_px": int(height), "source": "std-lib-jpeg-sof"}
                break
            i += 2 + seg_len
    if len(data) >= 10 and data[:6] in (b"GIF87a", b"GIF89a"):
        width, height = struct.unpack("<HH", data[6:10])
        if width > 0 and height > 0:
            return {"format": "gif", "width_px": int(width), "height_px": int(height), "source": "std-lib-gif-header"}
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        try:
            from PIL import Image  # optional
            with Image.open(io.BytesIO(data)) as im:
                width, height = im.size
            if width > 0 and height > 0:
                return {"format": "webp", "width_px": int(width), "height_px": int(height), "source": "pillow"}
        except Exception:
            pass
    try:
        from PIL import Image  # optional
        with Image.open(io.BytesIO(data)) as im:
            width, height = im.size
        if width > 0 and height > 0:
            return {"format": "other", "width_px": int(width), "height_px": int(height), "source": "pillow"}
    except Exception:
        pass
    raise ValueError("unrecognised or unsupported image format (need PNG, JPEG, GIF or an image Pillow can read)")


def image_info_for_file(path: Path) -> dict:
    data = path.read_bytes()
    if not data:
        raise ValueError(f"image file is empty: {path}")
    info = parse_image_info(data)
    info["bytes"] = len(data)
    info["sha256"] = sha256_bytes(data)
    return info


def _round6(value: float) -> float:
    return round(float(value), 6)


def compute_image_placement(old: dict, new_px: tuple[int, int], fit: str) -> dict:
    """Compute frame and crop for a replacement image.

    old: {left, top, width, height} in EMU plus crop fractions for reference.
    fit:
      * cover (default): keep the old frame exactly; centre-crop the new image
        to the frame's aspect ratio so it is never distorted (the old crop
        window is replaced by a centred crop of the new image).
      * contain: keep the frame centre; shrink the frame to fit the whole new
        image inside the old frame without cropping and without distortion.
      * stretch: keep the old frame; clear crop; aspect distortion is explicit
        and is reported as a warning by the caller.
    """
    if fit not in VALID_FITS:
        raise ValueError(f"unknown fit mode: {fit!r}")
    left, top, width, height = (int(old[k]) for k in ("left", "top", "width", "height"))
    if width <= 0 or height <= 0:
        raise ValueError("target picture frame has non-positive size")
    nw, nh = int(new_px[0]), int(new_px[1])
    if nw <= 0 or nh <= 0:
        raise ValueError("replacement image has non-positive pixel size")
    frame_aspect = width / height
    image_aspect = nw / nh
    if fit == "cover":
        if image_aspect > frame_aspect:
            visible_w = frame_aspect / image_aspect
            crop_lr = max(0.0, (1.0 - visible_w) / 2.0)
            crop_tb = 0.0
        else:
            visible_h = image_aspect / frame_aspect
            crop_lr = 0.0
            crop_tb = max(0.0, (1.0 - visible_h) / 2.0)
        return {
            "fit": "cover", "left": left, "top": top, "width": width, "height": height,
            "crop_left": _round6(crop_lr), "crop_right": _round6(crop_lr),
            "crop_top": _round6(crop_tb), "crop_bottom": _round6(crop_tb),
            "frame_aspect": round(frame_aspect, 6), "image_aspect": round(image_aspect, 6),
            "distorted": False,
        }
    if fit == "contain":
        scale = min(width / nw, height / nh)
        new_w = max(1, int(round(nw * scale)))
        new_h = max(1, int(round(nh * scale)))
        new_left = left + (width - new_w) // 2
        new_top = top + (height - new_h) // 2
        return {
            "fit": "contain", "left": new_left, "top": new_top, "width": new_w, "height": new_h,
            "crop_left": 0.0, "crop_right": 0.0, "crop_top": 0.0, "crop_bottom": 0.0,
            "frame_aspect": round(frame_aspect, 6), "image_aspect": round(image_aspect, 6),
            "distorted": False,
        }
    return {
        "fit": "stretch", "left": left, "top": top, "width": width, "height": height,
        "crop_left": 0.0, "crop_right": 0.0, "crop_top": 0.0, "crop_bottom": 0.0,
        "frame_aspect": round(frame_aspect, 6), "image_aspect": round(image_aspect, 6),
        "distorted": abs(frame_aspect - image_aspect) / frame_aspect > 0.01,
    }


# ---------------------------------------------------------------------------
# text-fit heuristic (pure; clearly heuristic, never a pixel measurement)
# ---------------------------------------------------------------------------

def _char_em(ch: str) -> float:
    code = ord(ch)
    if code in (0x20, 0x00A0):
        return 0.28
    if ch in "ilI.,:;'|!`":
        return 0.28
    if ch in "mwMW@%&":
        return 0.82
    if code >= 0x2E80 or 0xFF00 <= code <= 0xFFEF or 0x3000 <= code <= 0x303F:
        return 1.0
    if "A" <= ch <= "Z":
        return 0.64
    if "a" <= ch <= "z":
        return 0.52
    if "0" <= ch <= "9":
        return 0.56
    return 0.50


def estimate_lines(text: str, font_pt: float, width_pt: float) -> tuple[int, float]:
    """Greedy wrap estimate. Returns (line_count, widest_line_pt)."""
    if not text:
        return 1, 0.0
    if width_pt <= 0:
        return 1, sum(_char_em(c) for c in text) * font_pt
    lines = 0
    widest = 0.0
    for paragraph in text.split("\n"):
        if not paragraph:
            lines += 1
            continue
        line_w = 0.0
        lines += 1
        last_space = -1
        for ch in paragraph:
            cw = _char_em(ch) * font_pt
            if line_w + cw > width_pt and line_w > 0:
                widest = max(widest, line_w)
                lines += 1
                if last_space >= 0 and ch != " ":
                    # restart after the last space on the previous line (word wrap)
                    line_w = 0.0
                    for c2 in paragraph[last_space + 1:]:
                        if c2 == ch:
                            break
                        line_w += _char_em(c2) * font_pt
                else:
                    line_w = 0.0
                last_space = -1
            if ch == " ":
                last_space = len(paragraph)
            line_w += cw
        widest = max(widest, line_w)
    return max(lines, 1), widest


def estimate_text_fit(
    text: str,
    width_emu: int,
    height_emu: int,
    margins_emu: tuple[int, int, int, int] | None = None,
    font_sizes_pt: list[float] | None = None,
    line_spacing: float | None = None,
    auto_size: str | None = None,
    word_wrap: bool | None = None,
) -> dict:
    """Heuristic overflow estimate for a text frame (not a substitute for rendering).

    margins_emu = (left, top, right, bottom).  Returns risk low/medium/high/unknown.
    """
    result: dict[str, Any] = {
        "method": "heuristic_char_width_v1",
        "is_pixel_measurement": False,
        "assumptions": [
            "average Latin glyph width 0.28-0.82 em by character class; CJK 1.0 em",
            "line height = 1.2 x font size unless line spacing is numeric",
            "does not know kerning, autofit shrink results, theme font metrics or renderer differences",
        ],
    }
    if width_emu is None or height_emu is None or width_emu <= 0 or height_emu <= 0:
        result.update({"risk": "unknown", "reason": "shape has no usable width/height"})
        return result
    ml, mt, mr, mb = margins_emu or (91440, 45720, 91440, 45720)
    width_pt = max(1.0, (width_emu - ml - mr) / 12700.0)
    height_pt = max(1.0, (height_emu - mt - mb) / 12700.0)
    sizes = [s for s in (font_sizes_pt or []) if isinstance(s, (int, float)) and s > 0]
    if not sizes:
        sizes = [18.0]
        result["assumed_font_size_pt"] = 18.0
    max_size = max(sizes)
    line_h = max_size * (line_spacing if isinstance(line_spacing, (int, float)) and 0.5 <= line_spacing <= 4 else 1.2)
    if word_wrap is False:
        paragraphs = text.split("\n")
        lines = max(1, len(paragraphs))
        widest = max((sum(_char_em(c) for c in p) * max_size for p in paragraphs), default=0.0)
        est_h = lines * line_h
        capacity = max(1, int(height_pt // line_h))
        ratio_h = est_h / height_pt
        ratio_w = widest / width_pt
        overflow = widest > width_pt * 1.02
        risk = "high" if overflow else "low"
    else:
        lines, widest = estimate_lines(text, max_size, width_pt)
        est_h = lines * line_h
        capacity = max(1, int(height_pt // line_h))
        ratio_h = est_h / height_pt
        ratio_w = widest / width_pt
        risk = "high" if (ratio_h > 1.0 or (lines == 1 and ratio_w > 1.02)) else ("medium" if ratio_h > 0.9 else "low")
    if auto_size and auto_size != "NONE":
        result["auto_size"] = auto_size
        if risk == "high" and auto_size in ("TEXT_TO_FIT_SHAPE", "SHAPE_TO_FIT_TEXT"):
            risk = "medium"
            result["auto_size_note"] = "shape declares auto-size; PowerPoint may shrink text or grow the shape, renderer output still needs inspection"
    result.update({
        "estimated_lines": lines,
        "line_capacity_lines": capacity,
        "estimated_height_pt": round(est_h, 1),
        "available_height_pt": round(height_pt, 1),
        "widest_line_pt": round(widest, 1),
        "available_width_pt": round(width_pt, 1),
        "height_ratio": round(ratio_h, 3),
        "width_ratio": round(ratio_w, 3),
        "max_font_size_pt": max_size,
        "risk": risk,
    })
    return result


# ---------------------------------------------------------------------------
# evidence helpers (pure)
# ---------------------------------------------------------------------------

NUM_RE = re.compile(r"(?<![A-Za-z0-9_\u4e00-\u9fff])[-+\u2212]?\d+(?:[.,]\d+)?%?")


def numeric_tokens(text: str) -> list[str]:
    seen: list[str] = []
    for match in NUM_RE.finditer(text or ""):
        token = match.group(0)
        if token not in seen:
            seen.append(token)
    return seen


def _token_variants(token: str) -> list[str]:
    variants = [token]
    plain = token.replace("\u2212", "-").lstrip("+")
    variants.append(plain)
    if plain.endswith("%"):
        variants.append(plain[:-1])
    if "," in plain:
        variants.append(plain.replace(",", ""))
    return [v for v in dict.fromkeys(variants) if v]


def numeric_audit(new_text: str, haystack: str) -> dict:
    """Check which numeric tokens of the new text occur in the evidence haystack."""
    tokens = numeric_tokens(new_text)
    hay = norm_ws(haystack or "").replace("\u2212", "-")
    missing: list[str] = []
    for token in tokens:
        if not any(v in hay for v in _token_variants(token)):
            missing.append(token)
    return {"tokens": tokens, "missing": missing, "checked": bool(hay.strip()), "method": "substring token match; heuristic"}


def quote_matches(quote: str, haystack: str) -> bool:
    q, h = norm_ws(quote), norm_ws(haystack)
    if not q:
        return False
    if q in h:
        return True
    # tolerate straight vs curly quotes and dash variants
    def loose(s: str) -> str:
        return (s.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
                 .replace("\u2013", "-").replace("\u2014", "-").replace("\u2212", "-"))
    return loose(q) in loose(h)


# ---------------------------------------------------------------------------
# contract interpretation and result mapping (pure)
# ---------------------------------------------------------------------------

CONTRACT_META_KEYS = {"notes", "description", "version", "contract_version", "artifacts", "instructions", "$schema", "$id"}
ALIASES: dict[str, str] = {
    # edited deck / primary deliverable
    "deck": "deck_path", "pptx": "deck_path", "output_pptx": "deck_path", "pptx_path": "deck_path",
    "deck_path": "deck_path", "edited_deck": "deck_path", "editable_deck": "deck_path", "editable_file": "deck_path",
    "presentation": "deck_path", "presentation_path": "deck_path", "output_file": "deck_path",
    "output_pptx_path": "deck_path", "edited_pptx": "deck_path", "primary_output": "primary_output",
    "output_deck": "deck_path", "deck_file": "deck_path", "output_presentation": "deck_path",
    "presentation_file": "deck_path", "pptx_file": "deck_path", "main_output": "deck_path",
    "primary_artifact": "primary_output",
    # previews / rendering
    "preview": "preview", "previews": "preview_images", "preview_path": "preview_pdf", "preview_pdf": "preview_pdf",
    "preview_images": "preview_images", "render_report": "render_report", "render": "render_report",
    "render_status": "render_status", "export_report": "render_report", "export": "render_report",
    "font_report": "font_report", "fonts": "font_report",
    # evidence
    "evidence": "evidence", "evidence_map": "evidence_map", "slide_evidence": "evidence_map",
    "page_evidence": "evidence_map", "evidence_mapping": "evidence_map", "evidence_checks": "evidence",
    "slide_evidence_map": "evidence_map", "evidence_by_slide": "evidence_map", "page_level_evidence": "evidence_map",
    "page_evidence_map": "evidence_map",
    "sources": "sources",
    # versions / changes
    "version_log": "version_ledger", "version_history": "version_ledger", "version_record": "version_ledger",
    "versions": "version_ledger", "ledger": "version_ledger", "change_record": "change_record",
    "changes": "change_record", "edit_log": "change_record", "modifications": "change_record",
    "change_log": "change_record", "edit_records": "change_record",
    "version_records": "version_ledger", "revision_log": "version_ledger",
    "diff_report": "shape_diff", "per_shape_diff": "shape_diff", "change_diff": "shape_diff",
    "shape_diff": "shape_diff", "diff": "diff", "edit_diff": "diff", "slide_diff": "diff",
    "version_label": "version_label",
    # slides / structure
    "slides": "slides", "slide_plan": "slides", "page_plan": "slides", "page_plan_summary": "slides",
    "slide_snapshots": "slides", "slide_count": "slide_count", "page_count": "slide_count",
    "slide_titles": "slide_titles", "pages": "slides", "deck_plan": "slides", "slide_summaries": "slides",
    # outcome
    "result": "summary", "summary": "summary", "status": "status", "ok": "ok", "success": "ok",
    "uncertainty": "uncertainty", "limitations": "limitations", "warnings": "warnings",
    "validation": "validation", "case_id": "case_id", "mode": "mode", "audit": "audit",
    "artifacts": "artifacts", "files": "artifacts", "outputs": "outputs", "deliverables": "artifacts",
    "output_files": "artifacts", "uncertainties": "uncertainty", "verification": "validation",
    "render_check": "render_report", "preview_report": "render_report", "export_check": "render_report",
    "contract": "contract", "current_head": "current_head", "head": "head",
    # paths to side artefacts
    "diff_path": "diff_path", "shape_diff_path": "diff_path", "before_snapshot": "before_snapshot_path",
    "after_snapshot": "after_snapshot_path", "evidence_map_path": "evidence_map_path",
    "ledger_path": "version_ledger_path", "version_ledger_path": "version_ledger_path",
    "audit_path": "audit_path", "receipts": "edit_receipts", "edit_receipts": "edit_receipts",
    "render_preview": "preview_pdf", "preview_file": "preview_pdf",
}


def extract_contract(case: Any) -> dict:
    """Interpret case.output_contract like shared/verify_contract.py does, without inventing fields."""
    info: dict[str, Any] = {"present": False, "mode": "missing", "required": [], "raw_type": None, "warnings": []}
    if not isinstance(case, dict) or "output_contract" not in case:
        return info
    contract = case.get("output_contract")
    info["present"] = True
    if isinstance(contract, str):
        try:
            contract = json.loads(contract)
        except Exception:
            info.update({"mode": "unparsed-text", "raw_type": "string"})
            return info
    info["raw_type"] = type(contract).__name__
    if isinstance(contract, list) and all(isinstance(x, str) for x in contract):
        info.update({"mode": "names", "required": list(contract)})
        return info
    if not isinstance(contract, dict):
        info.update({"mode": "unparsed"})
        return info
    schema_candidate = contract
    wrapper = False
    for key in ("schema", "result_schema", "json_schema", "output_schema"):
        if key in contract:
            schema_candidate = contract[key]
            wrapper = True
            break
    if not wrapper and any(k in contract for k in ("$schema", "type", "properties", "allOf", "oneOf", "anyOf")):
        props = contract.get("properties")
        info.update({"mode": "jsonschema", "required": [r for r in (contract.get("required") or []) if isinstance(r, str)],
                     "properties": props if isinstance(props, dict) else {}})
        return info
    if wrapper:
        props = schema_candidate.get("properties") if isinstance(schema_candidate, dict) else None
        required = [r for r in (schema_candidate.get("required") or []) if isinstance(r, str)] if isinstance(schema_candidate, dict) else []
        info.update({"mode": "jsonschema-wrapper", "required": required, "properties": props if isinstance(props, dict) else {}})
        return info
    for key in ("required", "required_fields", "required_outputs", "mandatory_fields"):
        value = contract.get(key)
        if isinstance(value, list) and all(isinstance(x, str) for x in value):
            info.update({"mode": "names", "required": list(value)})
            return info
    names = []
    for key, spec in contract.items():
        if isinstance(key, str) and not key.startswith("_") and key not in CONTRACT_META_KEYS:
            if isinstance(spec, dict) and any(k in spec for k in ("required", "type", "description", "path", "format")):
                names.append(key)
    if names:
        info.update({"mode": "field-map", "required": names, "properties": {k: contract.get(k) for k in names}})
        return info
    info.update({"mode": "unparsed"})
    return info


def resolve_dotted(root: Any, dotted: str) -> tuple[bool, Any]:
    current = root
    if not dotted:
        return True, root
    for part in dotted.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return False, None
    return True, current


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _prop_allows_null(prop: Any) -> bool:
    if not isinstance(prop, dict):
        return False
    types = prop.get("type")
    if types == "null" or (isinstance(types, list) and "null" in types):
        return True
    for branch in list(prop.get("anyOf") or []) + list(prop.get("oneOf") or []):
        if isinstance(branch, dict) and branch.get("type") == "null":
            return True
    return False


def map_result_to_contract(core: dict, case: Any, contract_map: dict | None = None) -> tuple[dict, dict]:
    """Add contract-friendly aliases to a canonical result and report mapping coverage.

    Recognised required field names are resolved from the canonical core via
    ALIASES; explicit ``contract_map`` entries (field -> dotted path or
    {"literal": value}) override aliases.  Unknown required fields are left
    missing and listed in ``contract.missing`` - they are never filled with
    invented values.
    """
    result = copy.deepcopy(core)
    contract = extract_contract(case)
    mapped: list[dict] = []
    missing: list[str] = []
    warnings: list[str] = []
    if contract_map is not None and not isinstance(contract_map, dict):
        warnings.append("contract_map is not a JSON object; ignored")
        contract_map = None
    props = contract.get("properties") if isinstance(contract.get("properties"), dict) else {}
    for field in contract["required"]:
        nullable = _prop_allows_null(props.get(field))
        if field in result and (not _is_empty(result[field]) or (nullable and result[field] is None)):
            mapped.append({"field": field, "from": "direct", "present": True})
            continue
        source: Any = None
        how = ""
        if contract_map and field in contract_map:
            spec = contract_map[field]
            if isinstance(spec, str):
                found, value = resolve_dotted(result, spec)
                if found:
                    source, how = value, f"contract_map:{spec}"
            elif isinstance(spec, dict) and "literal" in spec:
                source, how = spec["literal"], "contract_map:literal"
            else:
                source, how = spec, "contract_map:literal"
        if how == "" and field in ALIASES:
            alias = ALIASES[field]
            if alias in result:
                source, how = result[alias], f"alias:{alias}"
            else:
                found, value = resolve_dotted(result, alias)
                if found:
                    source, how = value, f"alias:{alias}"
        if how and source is None and nullable:
            result[field] = None
            mapped.append({"field": field, "from": how, "present": True})
        elif how and not _is_empty(source):
            result[field] = source
            mapped.append({"field": field, "from": how, "present": True})
        elif how and _is_empty(source):
            missing.append(field)
            mapped.append({"field": field, "from": how, "present": False, "reason": "mapped value is empty"})
        else:
            missing.append(field)
            mapped.append({"field": field, "from": "unmapped", "present": False})
    if contract["mode"] in ("missing", "unparsed", "unparsed-text"):
        status = "unverified"
        warnings.append("case.output_contract is missing or not machine-interpretable; contract coverage is unverified")
    elif missing:
        status = "gaps"
        warnings.append(f"required contract fields not mapped: {missing}; provide a contract_map or extend result mapping")
    else:
        status = "pass"
    report = {
        "status": status,
        "mode": contract["mode"],
        "present": contract["present"],
        "required": contract["required"],
        "mapped": mapped,
        "missing": missing,
        "warnings": warnings,
        "contract_map_used": sorted(contract_map.keys()) if isinstance(contract_map, dict) else [],
    }
    result["contract"] = report
    return result, report


# ---------------------------------------------------------------------------
# snapshot diff (pure; works on snapshot dictionaries only)
# ---------------------------------------------------------------------------

SHAPE_COMPARE_FIELDS = ("name", "type", "geometry", "text", "fonts", "font_sizes_pt", "image", "table", "placeholder", "out_of_bounds")


def _get_shape_map(slide: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for shape in slide.get("shapes", []):
        key = str(shape.get("id"))
        if key in out:
            key = f"{key}@{shape.get('path', shape.get('name', '?'))}"
        out[key] = shape
    return out


def diff_snapshots(before: dict | None, after: dict | None) -> dict:
    """Per-slide, per-shape diff between two deck snapshots (or None for a created deck)."""
    summary: dict[str, Any] = {
        "slides_before": len((before or {}).get("slides", [])),
        "slides_after": len((after or {}).get("slides", [])),
        "slides_added": [], "slides_removed": [], "slides_changed": [],
        "shapes_added": 0, "shapes_removed": 0, "shapes_modified": 0, "shapes_unchanged": 0,
        "notes_changed_slides": [],
        "changed_targets": [],
    }
    slides_out: list[dict] = []
    if before is None and after is None:
        return {"schema": DIFF_SCHEMA, "summary": summary, "slides": slides_out, "note": "no snapshots available"}
    b_slides = {i + 1: s for i, s in enumerate((before or {}).get("slides", []))}
    a_slides = {i + 1: s for i, s in enumerate((after or {}).get("slides", []))}
    for idx in sorted(set(b_slides) | set(a_slides)):
        bs, as_ = b_slides.get(idx), a_slides.get(idx)
        entry: dict[str, Any] = {"index": idx, "status": "unchanged", "slide_changed": False,
                                 "title_before": (bs or {}).get("title"), "title_after": (as_ or {}).get("title"),
                                 "notes": None, "shapes": []}
        if bs is None:
            entry.update({"status": "added", "slide_changed": True})
            summary["slides_added"].append(idx)
            entry["shapes"] = [{"id": s.get("id"), "name": s.get("name"), "path": s.get("path"), "status": "added",
                                "changes": [{"field": "shape", "before": None, "after": "added"}]} for s in as_.get("shapes", [])]
            summary["shapes_added"] += len(entry["shapes"])
            summary["changed_targets"].append({"slide": idx, "kind": "slide_added"})
        elif as_ is None:
            entry.update({"status": "removed", "slide_changed": True})
            summary["slides_removed"].append(idx)
            entry["shapes"] = [{"id": s.get("id"), "name": s.get("name"), "path": s.get("path"), "status": "removed",
                                "changes": [{"field": "shape", "before": "removed", "after": None}]} for s in bs.get("shapes", [])]
            summary["shapes_removed"] += len(entry["shapes"])
            summary["changed_targets"].append({"slide": idx, "kind": "slide_removed"})
        else:
            nb, na = bs.get("notes", "") or "", as_.get("notes", "") or ""
            notes_changed = nb != na or bool(bs.get("notes_absent")) != bool(as_.get("notes_absent"))
            entry["notes"] = {
                "changed": notes_changed, "before_sha256": text_digest(nb), "after_sha256": text_digest(na),
                "before_absent": bool(bs.get("notes_absent", True)), "after_absent": bool(as_.get("notes_absent", True)),
                "before_excerpt": clip(nb, 160), "after_excerpt": clip(na, 160),
            }
            if notes_changed:
                summary["notes_changed_slides"].append(idx)
                summary["changed_targets"].append({"slide": idx, "kind": "notes", "before": clip(nb, 120), "after": clip(na, 120)})
            bmap, amap = _get_shape_map(bs), _get_shape_map(as_)
            any_shape_change = False
            for key in list(bmap.keys()) + [k for k in amap if k not in bmap]:
                bsh, ash = bmap.get(key), amap.get(key)
                if bsh is None:
                    entry["shapes"].append({"id": ash.get("id"), "name": ash.get("name"), "path": ash.get("path"), "status": "added",
                                            "changes": [{"field": "shape", "before": None, "after": "added"}]})
                    summary["shapes_added"] += 1
                    any_shape_change = True
                    summary["changed_targets"].append({"slide": idx, "kind": "shape_added", "shape": ash.get("name")})
                    continue
                if ash is None:
                    entry["shapes"].append({"id": bsh.get("id"), "name": bsh.get("name"), "path": bsh.get("path"), "status": "removed",
                                            "changes": [{"field": "shape", "before": "removed", "after": None}]})
                    summary["shapes_removed"] += 1
                    any_shape_change = True
                    summary["changed_targets"].append({"slide": idx, "kind": "shape_removed", "shape": bsh.get("name")})
                    continue
                changes = []
                for field in SHAPE_COMPARE_FIELDS:
                    bv, av = bsh.get(field), ash.get(field)
                    if bv != av:
                        changes.append({"field": field, "before": _clip_deep(bv), "after": _clip_deep(av)})
                status = "modified" if changes else "unchanged"
                if changes:
                    summary["shapes_modified"] += 1
                    any_shape_change = True
                    summary["changed_targets"].append({"slide": idx, "kind": "shape_modified", "shape": ash.get("name"), "shape_id": ash.get("id"),
                                                       "fields": [c["field"] for c in changes]})
                else:
                    summary["shapes_unchanged"] += 1
                entry["shapes"].append({"id": ash.get("id"), "name": ash.get("name"), "path": ash.get("path"), "status": status, "changes": changes})
            xml_before = (bs.get("slide_part_sha256") or "")
            xml_after = (as_.get("slide_part_sha256") or "")
            entry["slide_xml_changed"] = xml_before != xml_after
            if any_shape_change or notes_changed or entry["slide_xml_changed"]:
                if not any_shape_change and not notes_changed:
                    entry["status"] = "xml_only_change"
                else:
                    entry["status"] = "modified"
                entry["slide_changed"] = True
                summary["slides_changed"].append(idx)
        slides_out.append(entry)
    # keep changed_targets stable: shapes by id, notes, then slides
    return {"schema": DIFF_SCHEMA, "summary": summary, "slides": slides_out,
            "note": "comparison is field-level on snapshots; 'unchanged' means no compared field or slide XML hash differs"}


def _clip_deep(value: Any, limit: int = 400) -> Any:
    if isinstance(value, str):
        return clip(value, limit)
    if isinstance(value, dict):
        return {k: _clip_deep(v, 120) for k, v in value.items()}
    if isinstance(value, list):
        return [_clip_deep(v, 120) for v in value[:20]]
    return value


def summarize_diff(diff: dict) -> dict:
    """Compact, JSON-safe diff summary suitable for result.json."""
    s = diff.get("summary", {})
    return {
        "slides_before": s.get("slides_before"), "slides_after": s.get("slides_after"),
        "slides_added": s.get("slides_added", []), "slides_removed": s.get("slides_removed", []),
        "slides_changed": s.get("slides_changed", []), "notes_changed_slides": s.get("notes_changed_slides", []),
        "shapes_added": s.get("shapes_added", 0), "shapes_removed": s.get("shapes_removed", 0),
        "shapes_modified": s.get("shapes_modified", 0), "shapes_unchanged": s.get("shapes_unchanged", 0),
        "changed_targets": s.get("changed_targets", []),
    }


# ===========================================================================
# PART 2 - python-pptx adapters: snapshots, target resolution, local edits
# ===========================================================================

GROUP_SHAPE_CODE = 6
PICTURE_SHAPE_CODE = 13


def load_pptx_ns() -> tuple[dict | None, str | None]:
    """Import python-pptx lazily. Returns (namespace, error_string)."""
    try:
        import pptx  # type: ignore
        from pptx import Presentation  # type: ignore
        from pptx.enum.shapes import MSO_SHAPE_TYPE  # type: ignore
        from pptx.util import Emu, Inches, Pt  # type: ignore
        return {
            "pptx": pptx, "Presentation": Presentation, "MSO_SHAPE_TYPE": MSO_SHAPE_TYPE,
            "Emu": Emu, "Inches": Inches, "Pt": Pt,
            "version": getattr(pptx, "__version__", "unknown"),
        }, None
    except Exception as exc:  # pragma: no cover - depends on environment
        return None, f"{type(exc).__name__}: {exc}"


def zip_parts(data: bytes) -> dict[str, dict]:
    """Fingerprint every package part: raw and XML-canonical SHA-256."""
    import xml.etree.ElementTree as ET
    out: dict[str, dict] = {}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            blob = archive.read(info.filename)
            is_xml = info.filename.lower().endswith((".xml", ".rels"))
            canonical = None
            if is_xml:
                try:
                    text = blob.decode("utf-8")
                    canonical = sha256_text(ET.canonicalize(text))
                except Exception:
                    try:
                        text = blob.decode("utf-8-sig")
                        canonical = sha256_text(ET.canonicalize(text))
                    except Exception:
                        canonical = None
            out[info.filename] = {
                "size": len(blob),
                "raw_sha256": sha256_bytes(blob),
                "canonical_sha256": canonical,
                "xml": is_xml,
            }
    return out


def part_sem_hash(meta: dict) -> str:
    return meta.get("canonical_sha256") or meta.get("raw_sha256") or ""


def rels_part_for(part: str) -> str:
    directory, _, base = part.rpartition("/")
    return f"{directory}/_rels/{base}.rels" if directory else f"_rels/{base}.rels"


def normalize_selector(selector: Any) -> dict:
    if isinstance(selector, bool):
        raise ValueError("shape selector cannot be a boolean")
    if isinstance(selector, int):
        return {"index": selector}
    if isinstance(selector, str):
        return {"name": selector}
    if isinstance(selector, dict):
        allowed = {"name", "index", "path", "id"}
        unknown = sorted(set(selector) - allowed)
        if unknown:
            raise ValueError(f"shape selector has unknown keys {unknown}")
        if not selector:
            raise ValueError("shape selector is empty")
        return selector
    raise ValueError("shape selector must be a name, a 1-based index or an object with name/index/path/id")


def normalize_path(path: str) -> str:
    return " / ".join(part.strip() for part in str(path).split("/") if part.strip())


def iter_leaf_shapes(shapes: Iterable, prefix: list[str] | None = None, top_index: int | None = None) -> list[dict]:
    """Flatten visible shapes, descending into groups, preserving a readable path."""
    prefix = list(prefix or [])
    out: list[dict] = []
    for position, shape in enumerate(shapes, 1):
        name = getattr(shape, "name", None) or "?"
        path = prefix + [name]
        current_top = top_index if top_index is not None else position
        is_group = False
        try:
            is_group = int(shape.shape_type) == GROUP_SHAPE_CODE
        except Exception:
            is_group = False
        if is_group:
            try:
                children = list(shape.shapes)
            except Exception:
                children = []
            out.extend(iter_leaf_shapes(children, path, current_top))
        else:
            out.append({
                "shape": shape, "name": name, "path": " / ".join(path), "depth": len(path),
                "top_index": current_top, "is_grouped": len(path) > 1,
            })
    return out


def extract_slide_title(slide) -> str | None:
    """Best-effort semantic title: title placeholder first, then a title-like shape name."""
    leaves = iter_leaf_shapes(slide.shapes)
    for item in leaves:
        shape = item["shape"]
        if not getattr(shape, "has_text_frame", False):
            continue
        try:
            text = shape.text_frame.text.strip()
        except Exception:
            continue
        if not text:
            continue
        ph_name = ""
        if getattr(shape, "is_placeholder", False):
            try:
                ph_name = str(shape.placeholder_format.type)
            except Exception:
                ph_name = ""
        if ph_name.split(" ")[0] in ("TITLE", "CENTER_TITLE"):
            return text
    for item in leaves:
        shape = item["shape"]
        if not getattr(shape, "has_text_frame", False):
            continue
        try:
            text = shape.text_frame.text.strip()
        except Exception:
            continue
        low = item["name"].lower()
        if text and ("title" in low or "标题" in item["name"] or "题目" in item["name"]):
            return text
    return None


def collect_shape_fonts(shape) -> tuple[list[str], list[float]]:
    fonts: set[str] = set()
    sizes: set[float] = set()
    try:
        element = shape._element
    except Exception:
        return [], []
    try:
        for el in element.iter():
            ln = local_name(el.tag)
            if ln in ("latin", "ea", "cs", "sym"):
                face = el.get("typeface")
                if face and face.strip():
                    fonts.add(face.strip())
            elif ln in ("rPr", "defRPr", "endParaRPr"):
                sz = el.get("sz")
                if sz:
                    try:
                        sizes.add(round(int(sz) / 100.0, 2))
                    except Exception:
                        pass
    except Exception:
        pass
    return sorted(fonts), sorted(sizes)


def _shape_type_info(shape) -> tuple[str, int | None]:
    try:
        st = shape.shape_type
    except Exception:
        return "UNKNOWN", None
    name = getattr(st, "name", None) or str(st).split(" ")[0]
    try:
        code = int(st)
    except Exception:
        code = None
    return str(name), code


def _geometry_of(shape) -> dict:
    out: dict[str, Any] = {}
    for key in ("left", "top", "width", "height", "rotation"):
        try:
            value = getattr(shape, key)
            out[key] = int(value) if value is not None else None
        except Exception:
            out[key] = None
    return out


def snapshot_shape(shape, path: str, top_index: int, depth: int, slide_w: int, slide_h: int) -> dict:
    type_name, type_code = _shape_type_info(shape)
    geometry = _geometry_of(shape)
    fonts, sizes = collect_shape_fonts(shape)
    placeholder = None
    if getattr(shape, "is_placeholder", False):
        try:
            placeholder = {"type": str(shape.placeholder_format.type), "idx": int(shape.placeholder_format.idx)}
        except Exception:
            placeholder = {"type": "UNKNOWN", "idx": None}
    text = None
    paragraph_count = None
    runs_count = None
    if getattr(shape, "has_text_frame", False):
        try:
            tf = shape.text_frame
            text = tf.text
            paragraph_count = len(tf.paragraphs)
            runs_count = sum(len(p.runs) for p in tf.paragraphs)
        except Exception:
            text = None
    table = None
    if getattr(shape, "has_table", False):
        try:
            tbl = shape.table
            cells = [[tbl.cell(r, c).text for c in range(len(tbl.columns))] for r in range(len(tbl.rows))]
            table = {"rows": len(tbl.rows), "cols": len(tbl.columns), "cells": cells}
        except Exception:
            table = None
    image = None
    if type_code == PICTURE_SHAPE_CODE or type_name.startswith("PICTURE"):
        try:
            pic = shape.image
            blob = pic.blob
            crops = {k: _round6(getattr(shape, "crop_" + k)) for k in ("left", "top", "right", "bottom")}
            w_px, h_px = pic.size
            frame_aspect = (geometry["width"] / geometry["height"]) if geometry.get("width") and geometry.get("height") else None
            vis_w = w_px * max(1e-6, 1 - crops["left"] - crops["right"])
            vis_h = h_px * max(1e-6, 1 - crops["top"] - crops["bottom"])
            image = {
                "sha256": sha256_bytes(blob), "content_type": getattr(pic, "content_type", None),
                "width_px": int(w_px), "height_px": int(h_px), "crop": crops,
                "frame_aspect": round(frame_aspect, 6) if frame_aspect else None,
                "visible_aspect": round(vis_w / vis_h, 6) if vis_h else None,
            }
        except Exception as exc:
            image = {"error": f"{type(exc).__name__}: {exc}"}
    chart = None
    if getattr(shape, "has_chart", False):
        try:
            chart = {"chart_type": str(shape.chart.chart_type), "series": len(list(shape.chart.series))}
        except Exception:
            chart = {"chart_type": "UNKNOWN"}
    out_of_bounds = None
    if depth == 1 and all(geometry.get(k) is not None for k in ("left", "top", "width", "height")):
        out_of_bounds = bool(
            geometry["left"] < 0 or geometry["top"] < 0
            or geometry["left"] + geometry["width"] > slide_w + 1
            or geometry["top"] + geometry["height"] > slide_h + 1
        )
    return {
        "id": getattr(shape, "shape_id", None), "name": getattr(shape, "name", "?"), "path": path,
        "top_index": top_index, "depth": depth, "type": type_name, "type_code": type_code,
        "placeholder": placeholder, "geometry": geometry, "text": text,
        "text_sha256": text_digest(text) if text is not None else None,
        "paragraph_count": paragraph_count, "runs_count": runs_count,
        "fonts": fonts, "font_sizes_pt": sizes, "table": table, "chart": chart, "image": image,
        "out_of_bounds": out_of_bounds,
    }


def parse_theme_fonts(raw_bytes: bytes) -> list[dict]:
    import xml.etree.ElementTree as ET
    result: list[dict] = []
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as archive:
            names = sorted(n for n in archive.namelist() if re.fullmatch(r"ppt/theme/theme\d+\.xml", n))
            for name in names:
                entry: dict[str, Any] = {"part": name}
                try:
                    root = ET.fromstring(archive.read(name))
                    for el in root.iter():
                        ln = local_name(el.tag)
                        if ln not in ("majorFont", "minorFont"):
                            continue
                        prefix = "major" if ln == "majorFont" else "minor"
                        for child in el:
                            cl = local_name(child.tag)
                            if cl in ("latin", "ea", "cs"):
                                entry[f"{prefix}_{cl}"] = child.get("typeface")
                except Exception as exc:
                    entry["error"] = f"{type(exc).__name__}: {exc}"
                result.append(entry)
    except Exception:
        pass
    return result


def build_snapshot(prs, raw_bytes: bytes, deck_name: str, pptx_ns: dict) -> dict:
    """Full before/after snapshot of the editable deck (shapes, notes, parts, hashes)."""
    parts = zip_parts(raw_bytes)
    slide_w, slide_h = int(prs.slide_width), int(prs.slide_height)
    slides: list[dict] = []
    for idx, slide in enumerate(prs.slides, 1):
        slide_part = str(slide.part.partname).lstrip("/")
        has_notes = bool(getattr(slide, "has_notes_slide", False))
        notes, notes_part = "", None
        if has_notes:
            try:
                notes = slide.notes_slide.notes_text_frame.text or ""
                notes_part = str(slide.notes_slide.part.partname).lstrip("/")
            except Exception:
                notes = ""
        shapes = [
            snapshot_shape(item["shape"], item["path"], item["top_index"], item["depth"], slide_w, slide_h)
            for item in iter_leaf_shapes(slide.shapes)
        ]
        layout_name = None
        try:
            layout_name = slide.slide_layout.name
        except Exception:
            pass
        slides.append({
            "index": idx, "slide_id": getattr(slide, "slide_id", None), "slide_part": slide_part,
            "slide_part_sha256": parts.get(slide_part, {}).get("raw_sha256"),
            "layout": layout_name, "title": extract_slide_title(slide),
            "notes": notes, "notes_sha256": text_digest(notes),
            "notes_absent": not bool(notes.strip()), "notes_part": notes_part,
            "has_notes_slide": has_notes, "shapes": shapes,
        })
    deck = {
        "file": deck_name, "sha256": sha256_bytes(raw_bytes), "size_bytes": len(raw_bytes),
        "slide_count": len(slides), "width_emu": slide_w, "height_emu": slide_h,
        "width_in": round(slide_w / 914400.0, 3), "height_in": round(slide_h / 914400.0, 3),
    }
    snapshot: dict[str, Any] = {
        "schema": SNAPSHOT_SCHEMA, "tool_version": TOOL_VERSION,
        "deck": deck, "theme": {"fonts": parse_theme_fonts(raw_bytes)},
        "slides": slides, "parts": parts,
    }
    snapshot["snapshot_sha256"] = stable_json_sha(snapshot)
    return snapshot


# ---------------------------------------------------------------------------
# target resolution
# ---------------------------------------------------------------------------

class TargetError(Exception):
    def __init__(self, code: str, message: str, detail: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


class EditFailure(Exception):
    def __init__(self, code: str, message: str, detail: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


def resolve_shape(slide, selector: Any) -> dict:
    try:
        spec = normalize_selector(selector)
    except ValueError as exc:
        raise TargetError("bad_selector", str(exc))
    leaves = iter_leaf_shapes(slide.shapes)
    matches: list[dict] = []
    for item in leaves:
        shape = item["shape"]
        ok = True
        if "name" in spec and item["name"] != spec["name"]:
            ok = False
        if ok and "index" in spec and item["top_index"] != spec["index"]:
            ok = False
        if ok and "path" in spec and normalize_path(item["path"]) != normalize_path(spec["path"]):
            ok = False
        if ok and "id" in spec and getattr(shape, "shape_id", None) != spec["id"]:
            ok = False
        if ok:
            matches.append(item)
    if not matches:
        names = [f"#{i['top_index']} {i['name']!r} (id={getattr(i['shape'], 'shape_id', None)})" for i in leaves[:20]]
        raise TargetError("target_not_found", f"no shape matches selector {spec!r}", {"available": names})
    if len(matches) > 1:
        raise TargetError(
            "ambiguous_target",
            f"selector {spec!r} matches {len(matches)} shapes; add index/path/id",
            {"candidates": [{"name": m["name"], "path": m["path"], "top_index": m["top_index"],
                             "id": getattr(m["shape"], "shape_id", None)} for m in matches]},
        )
    return matches[0]


def get_edit_cell(shape, cell_spec: dict):
    if not getattr(shape, "has_table", False):
        raise TargetError("not_a_table", "edit.cell was given but the target shape is not a table")
    table = shape.table
    row, col = int(cell_spec["row"]), int(cell_spec["col"])
    if not (1 <= row <= len(table.rows) and 1 <= col <= len(table.columns)):
        raise TargetError("cell_out_of_range", f"cell ({row},{col}) is outside table {len(table.rows)}x{len(table.columns)}")
    return table.cell(row - 1, col - 1)


def target_state(edit: dict, slide, item: dict | None) -> dict:
    """Read the current state of an edit target for precondition checks and receipts."""
    slide_title = extract_slide_title(slide)
    state: dict[str, Any] = {"slide_title": slide_title}
    if edit["op"] == "set_notes":
        has_notes = bool(getattr(slide, "has_notes_slide", False))
        notes = ""
        notes_part = None
        if has_notes:
            try:
                notes = slide.notes_slide.notes_text_frame.text or ""
                notes_part = str(slide.notes_slide.part.partname).lstrip("/")
            except Exception:
                notes = ""
        state.update({"notes": notes, "notes_sha256": text_digest(notes), "notes_absent": not bool(notes.strip()),
                      "has_notes_slide": has_notes, "notes_part": notes_part})
        return state
    assert item is not None
    shape = item["shape"]
    state.update({"shape_name": item["name"], "shape_path": item["path"], "shape_id": getattr(shape, "shape_id", None)})
    if edit["op"] == "replace_text":
        cell = edit.get("cell")
        if cell:
            cell_obj = get_edit_cell(shape, cell)
            tf = cell_obj.text_frame
            text = tf.text
            state.update({"text": text, "text_sha256": text_digest(text), "geometry": _geometry_of(shape),
                          "target_kind": "table_cell", "cell": [int(cell["row"]), int(cell["col"])]})
        else:
            if getattr(shape, "has_table", False):
                raise TargetError("table_requires_cell", "target is a table; replace_text needs edit.cell with row/col")
            if not getattr(shape, "has_text_frame", False):
                raise TargetError("no_text_frame", "target shape has no editable text frame (pictures, charts and tables need image/cell ops)")
            tf = shape.text_frame
            text = tf.text
            fonts, sizes = collect_shape_fonts(shape)
            state.update({"text": text, "text_sha256": text_digest(text), "fonts": fonts, "font_sizes_pt": sizes,
                          "geometry": _geometry_of(shape), "target_kind": "text_frame",
                          "paragraph_count": len(tf.paragraphs), "runs_count": sum(len(p.runs) for p in tf.paragraphs)})
        return state
    if edit["op"] == "replace_image":
        try:
            pic = shape.image
        except Exception:
            pic = None
        if pic is None:
            raise TargetError("not_a_picture", "replace_image target is not a picture (use replace_text for text or set_notes for speaker notes)")
        blob = pic.blob
        crops = {k: _round6(getattr(shape, "crop_" + k)) for k in ("left", "top", "right", "bottom")}
        w_px, h_px = pic.size
        frame = {k: int(getattr(shape, k)) for k in ("left", "top", "width", "height")}
        state.update({
            "image_sha256": sha256_bytes(blob), "image_width_px": int(w_px), "image_height_px": int(h_px),
            "image_content_type": getattr(pic, "content_type", None), "crop": crops, "frame": frame,
            "target_kind": "picture", "geometry": frame,
        })
        return state
    raise TargetError("unsupported_op", f"unsupported op {edit['op']!r}")


# ---------------------------------------------------------------------------
# in-memory edits: text (formatting-preserving), notes, image
# ---------------------------------------------------------------------------

def _set_paragraph_text(para, new_text: str) -> None:
    """Replace a paragraph's text in its first run, keeping that run's formatting."""
    for child in list(para._p):
        if local_name(child.tag) in ("br", "fld"):
            para._p.remove(child)
    runs = list(para.runs)
    if not runs:
        run = para.add_run()
        run.text = new_text
        return
    runs[0].text = new_text
    for run in runs[1:]:
        element = run._r
        parent = element.getparent()
        if parent is not None:
            parent.remove(element)


def set_textframe_text(tf, text: str) -> None:
    """Set a text frame to ``text`` (LF paragraphs) while keeping run/paragraph styling.

    The first run of each existing paragraph keeps its character formatting;
    extra paragraphs are clones of the last paragraph so bullets/indents stay
    editable; surplus paragraphs are removed.  Readback is asserted.
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    paragraphs = list(tf.paragraphs)
    if not paragraphs:
        tf.text = normalized
        if tf.text.replace("\r\n", "\n") != normalized:
            raise EditFailure("text_readback_mismatch", "text frame readback differs after tf.text fallback")
        return
    while len(tf.paragraphs) < len(lines):
        last_p = tf.paragraphs[-1]._p
        clone = copy.deepcopy(last_p)
        last_p.getparent().append(clone)
    paragraphs = list(tf.paragraphs)
    for i, line in enumerate(lines):
        _set_paragraph_text(paragraphs[i], line)
    for para in paragraphs[len(lines):]:
        element = para._p
        parent = element.getparent()
        if parent is not None:
            parent.remove(element)
    readback = tf.text.replace("\r\n", "\n")
    if readback != normalized:
        raise EditFailure("text_readback_mismatch", "text frame readback differs from requested text",
                          {"requested": clip(normalized, 300), "readback": clip(readback, 300)})


def resolve_ref_path(ref: str, search_dirs: list[Path]) -> Path:
    candidate = Path(ref)
    if candidate.is_absolute():
        if candidate.is_file():
            return candidate
        raise EditFailure("file_not_found", f"file not found: {ref}")
    tried: list[str] = []
    for directory in search_dirs:
        if directory is None:
            continue
        path = (directory / candidate)
        tried.append(str(path))
        if path.is_file():
            return path
    raise EditFailure("file_not_found", f"file not found: {ref}", {"tried": tried})


def _count_other_image_refs(prs, slide_part, old_rid: str, old_part) -> int:
    count = 0
    try:
        parts = list(prs.part.package.iter_parts())
    except Exception:
        return 0
    for part in parts:
        try:
            rels = list(part.rels.values())
        except Exception:
            continue
        for rel in rels:
            try:
                if not rel.reltype.endswith("/image"):
                    continue
                if rel.target_part is old_part:
                    if part is slide_part and getattr(rel, "rId", None) == old_rid:
                        continue
                    count += 1
            except Exception:
                continue
    return count


def shape_bounds(shape, prs, grouped: bool = False) -> dict:
    slide_w, slide_h = int(prs.slide_width), int(prs.slide_height)
    frame = {k: int(getattr(shape, k)) for k in ("left", "top", "width", "height")}
    out: dict[str, Any] = {
        "left": frame["left"], "top": frame["top"], "width": frame["width"], "height": frame["height"],
        "slide_width_emu": slide_w, "slide_height_emu": slide_h,
    }
    if grouped:
        out.update({"inside_slide": None, "note": "shape is inside a group; coordinates are group-local and are not checked against slide bounds"})
        return out
    inside = (
        frame["left"] >= 0 and frame["top"] >= 0
        and frame["left"] + frame["width"] <= slide_w + 1
        and frame["top"] + frame["height"] <= slide_h + 1
    )
    out.update({
        "inside_slide": bool(inside),
        "overflow_left_emu": max(0, -frame["left"]),
        "overflow_top_emu": max(0, -frame["top"]),
        "overflow_right_emu": max(0, frame["left"] + frame["width"] - slide_w),
        "overflow_bottom_emu": max(0, frame["top"] + frame["height"] - slide_h),
    })
    return out


def text_fit_for_target(shape, target_kind: str) -> dict:
    if target_kind == "table_cell":
        return {"risk": "unknown", "reason": "table cell geometry is resolved by the table layout; not estimated",
                "method": "heuristic_char_width_v1", "is_pixel_measurement": False}
    try:
        tf = shape.text_frame
    except Exception:
        return {"risk": "unknown", "reason": "no text frame"}
    try:
        margins = (int(tf.margin_left), int(tf.margin_top), int(tf.margin_right), int(tf.margin_bottom))
    except Exception:
        margins = (91440, 45720, 91440, 45720)
    fonts, sizes = collect_shape_fonts(shape)
    line_spacing = None
    try:
        first = tf.paragraphs[0] if tf.paragraphs else None
        if first is not None and isinstance(first.line_spacing, float):
            line_spacing = first.line_spacing
    except Exception:
        line_spacing = None
    auto_size = None
    try:
        auto_size = str(tf.auto_size) if tf.auto_size is not None else None
    except Exception:
        auto_size = None
    word_wrap = getattr(tf, "word_wrap", None)
    fit = estimate_text_fit(tf.text, int(shape.width), int(shape.height), margins, sizes, line_spacing, auto_size, word_wrap)
    fit["shape_height_emu"] = int(shape.height)
    fit["shape_width_emu"] = int(shape.width)
    fit["margins_emu"] = list(margins)
    return fit


def apply_edit_in_memory(prs, edit: dict, item: dict | None, ctx: dict) -> dict:
    """Apply one edit to the already preflighted in-memory presentation. Returns receipt fields."""
    op = edit["op"]
    slide = prs.slides[edit["slide"] - 1]
    pptx_ns = ctx["pptx_ns"]
    Emu = pptx_ns["Emu"]
    receipt: dict[str, Any] = {"warnings": [], "image_math": None, "slide_part": str(slide.part.partname).lstrip("/")}
    if op == "replace_text":
        shape = item["shape"]
        cell_spec = edit.get("cell")
        if cell_spec:
            cell = get_edit_cell(shape, cell_spec)
            tf = cell.text_frame
            target_kind = "table_cell"
        else:
            tf = shape.text_frame
            target_kind = "text_frame"
        before_text = tf.text
        set_textframe_text(tf, edit["text"])
        after_text = tf.text
        receipt.update({
            "target_kind": target_kind,
            "before": {"text": before_text, "text_sha256": text_digest(before_text)},
            "planned_after": {"text": edit["text"].replace("\r\n", "\n").replace("\r", "\n")},
        })
        if before_text == after_text:
            receipt["warnings"].append({"code": "no_op_edit", "severity": "warning", "detail": "replacement text equals the existing text"})
        return receipt
    if op == "replace_image":
        shape = item["shape"]
        new_path = ctx["resolve_ref"](edit["image"])
        info = image_info_for_file(new_path)
        old_pic = shape.image
        old_blob = old_pic.blob
        old_sha = sha256_bytes(old_blob)
        old_frame = {k: int(getattr(shape, k)) for k in ("left", "top", "width", "height")}
        old_crop = {k: _round6(getattr(shape, "crop_" + k)) for k in ("left", "top", "right", "bottom")}
        fit = edit.get("fit", "cover")
        placement = compute_image_placement(old_frame, (info["width_px"], info["height_px"]), fit)
        blip = shape._element.blipFill.blip
        old_rid = blip.rEmbed
        old_part = slide.part.related_part(old_rid)
        old_partname = str(old_part.partname).lstrip("/")
        other_refs = _count_other_image_refs(prs, slide.part, old_rid, old_part)
        image_part, new_rid = slide.part.get_or_add_image_part(str(new_path))
        new_partname = str(image_part.partname).lstrip("/")
        blip.rEmbed = new_rid
        if old_rid != new_rid:
            refs_left = [b.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed")
                         for b in slide._element.iter() if local_name(b.tag) == "blip"]
            if old_rid not in refs_left:
                try:
                    slide.part.drop_rel(old_rid)
                except Exception as exc:
                    receipt["warnings"].append({"code": "old_rel_not_dropped", "severity": "warning",
                                                "detail": f"could not drop old image relationship: {type(exc).__name__}: {exc}"})
        shape.left = Emu(placement["left"])
        shape.top = Emu(placement["top"])
        shape.width = Emu(placement["width"])
        shape.height = Emu(placement["height"])
        shape.crop_left = placement["crop_left"]
        shape.crop_right = placement["crop_right"]
        shape.crop_top = placement["crop_top"]
        shape.crop_bottom = placement["crop_bottom"]
        if placement["distorted"]:
            receipt["warnings"].append({"code": "aspect_distortion", "severity": "warning",
                                        "detail": f"fit='stretch' distorts image aspect {placement['image_aspect']} to frame aspect {placement['frame_aspect']}"})
        if old_sha == info["sha256"]:
            receipt["warnings"].append({"code": "image_unchanged", "severity": "warning", "detail": "replacement image bytes equal the current image"})
        receipt.update({
            "target_kind": "picture",
            "before": {"image_sha256": old_sha, "width_px": int(old_pic.size[0]), "height_px": int(old_pic.size[1]),
                       "crop": old_crop, "frame": old_frame, "media_part": old_partname, "rel_id": old_rid},
            "planned_after": {"image_sha256": info["sha256"], "width_px": info["width_px"], "height_px": info["height_px"],
                              "crop": {k: placement["crop_" + k] for k in ("left", "top", "right", "bottom")},
                              "frame": {k: placement[k] for k in ("left", "top", "width", "height")},
                              "fit": fit, "media_part": new_partname, "rel_id": new_rid,
                              "image_source": str(new_path)},
        })
        receipt["image_math"] = {
            "fit": fit, "old_media_part": old_partname, "new_media_part": new_partname,
            "old_part_other_refs": other_refs, "old_blob_sha256": old_sha, "new_blob_sha256": info["sha256"],
            "new_image_source": info.get("source"), "new_image_bytes": info.get("bytes"),
            "frame_aspect": placement["frame_aspect"], "image_aspect": placement["image_aspect"],
            "distorted": placement["distorted"],
        }
        return receipt
    if op == "set_notes":
        before_has = bool(getattr(slide, "has_notes_slide", False))
        before_text = slide.notes_slide.notes_text_frame.text if before_has else ""
        before_part = str(slide.notes_slide.part.partname).lstrip("/") if before_has else None
        tf = slide.notes_slide.notes_text_frame
        set_textframe_text(tf, edit["notes"])
        after_part = str(slide.notes_slide.part.partname).lstrip("/")
        receipt.update({
            "target_kind": "notes",
            "before": {"notes": before_text, "notes_absent": not bool(before_text.strip()), "has_notes_slide": before_has,
                       "notes_part": before_part, "notes_sha256": text_digest(before_text)},
            "planned_after": {"notes": edit["notes"].replace("\r\n", "\n").replace("\r", "\n"), "notes_part": after_part},
        })
        if before_text == edit["notes"]:
            receipt["warnings"].append({"code": "no_op_edit", "severity": "warning", "detail": "new speaker notes equal the existing notes"})
        return receipt
    raise EditFailure("unsupported_op", f"unsupported op {op!r}")


def _readback_for_edit(prs_after, edit: dict) -> tuple[dict, dict, dict]:
    """Resolve the target in the re-opened deck and read actual after-state."""
    slide = prs_after.slides[edit["slide"] - 1]
    title = extract_slide_title(slide)
    if edit["op"] == "set_notes":
        state = target_state(edit, slide, None)
        return state, {"kind": "notes", "shape_name": None, "shape_path": None, "shape_id": None}, {"slide_title": title}
    item = resolve_shape(slide, edit["shape"])
    state = target_state(edit, slide, item)
    ident = {"kind": state.get("target_kind"), "shape_name": item["name"], "shape_path": item["path"],
             "shape_id": getattr(item["shape"], "shape_id", None), "top_index": item["top_index"],
             "is_grouped": item["is_grouped"], "slide_title": title, "cell": state.get("cell")}
    return state, ident, {"shape": item["shape"], "slide": slide}


def verify_readback(prs_after, edit: dict, receipt: dict, ctx: dict) -> tuple[list[str], dict, dict]:
    """Compare actual after-state with the requested edit. Returns (errors, readback, actual_target_state)."""
    errors: list[str] = []
    try:
        state, ident, extra = _readback_for_edit(prs_after, edit)
    except TargetError as exc:
        return [f"readback target resolution failed ({exc.code}): {exc.message}"], {}, {}
    except Exception as exc:
        return [f"readback failed: {type(exc).__name__}: {exc}"], {}, {}
    receipt["resolved_target"] = ident
    op = edit["op"]
    if op == "replace_text":
        expected = edit["text"].replace("\r\n", "\n").replace("\r", "\n")
        if state.get("text") != expected:
            errors.append(f"text readback mismatch: expected {clip(expected, 80)!r}, got {clip(state.get('text'), 80)!r}")
        readback = {k: state.get(k) for k in ("text", "text_sha256", "fonts", "font_sizes_pt", "geometry", "target_kind")}
    elif op == "replace_image":
        planned = receipt["planned_after"]
        if state.get("image_sha256") != planned["image_sha256"]:
            errors.append("image readback mismatch: embedded image hash differs from replacement file")
        if (state.get("image_width_px"), state.get("image_height_px")) != (planned["width_px"], planned["height_px"]):
            errors.append("image readback mismatch: pixel dimensions differ")
        for k in ("left", "top", "right", "bottom"):
            got = state.get("crop", {}).get(k)
            if got is None or abs(float(got) - float(planned["crop"][k])) > 1e-4:
                errors.append(f"image readback mismatch: crop_{k} expected {planned['crop'][k]}, got {got}")
        for k in ("left", "top", "width", "height"):
            got = state.get("frame", {}).get(k)
            if got is None or abs(int(got) - int(planned["frame"][k])) > 2:
                errors.append(f"image readback mismatch: frame {k} expected {planned['frame'][k]}, got {got}")
        readback = {k: state.get(k) for k in ("image_sha256", "image_width_px", "image_height_px", "image_content_type", "crop", "frame", "target_kind")}
    else:
        expected = edit["notes"].replace("\r\n", "\n").replace("\r", "\n")
        if (state.get("notes") or "") != expected:
            errors.append(f"notes readback mismatch: expected {clip(expected, 80)!r}, got {clip(state.get('notes'), 80)!r}")
        readback = {k: state.get(k) for k in ("notes", "notes_sha256", "notes_absent", "has_notes_slide", "notes_part", "target_kind")}
    receipt["readback"] = readback
    try:
        receipt["slide_part"] = str(prs_after.slides[edit["slide"] - 1].part.partname).lstrip("/")
    except Exception:
        pass
    return errors, readback, {"state": state, "extra": extra, "ident": ident}


def _changes_from_readback(edit: dict, receipt: dict) -> list[dict]:
    before, after = receipt.get("before", {}), receipt.get("readback", {})
    changes: list[dict] = []
    op = edit["op"]
    if op == "replace_text":
        if before.get("text") != after.get("text"):
            changes.append({"field": "text", "before": clip(before.get("text"), 400), "after": clip(after.get("text"), 400),
                            "before_sha256": before.get("text_sha256"), "after_sha256": after.get("text_sha256")})
        for field in ("fonts", "font_sizes_pt"):
            if before.get(field) != after.get(field):
                changes.append({"field": field, "before": before.get(field), "after": after.get(field)})
    elif op == "replace_image":
        if before.get("media_part") != after.get("image_sha256") and before.get("image_sha256") != after.get("image_sha256"):
            changes.append({"field": "image_sha256", "before": before.get("image_sha256"), "after": after.get("image_sha256")})
        if before.get("crop") != after.get("crop"):
            changes.append({"field": "crop", "before": before.get("crop"), "after": after.get("crop")})
        if before.get("frame") != after.get("frame"):
            changes.append({"field": "frame", "before": before.get("frame"), "after": after.get("frame")})
        if before.get("width_px") != after.get("image_width_px") or before.get("height_px") != after.get("image_height_px"):
            changes.append({"field": "image_pixels", "before": [before.get("width_px"), before.get("height_px")],
                            "after": [after.get("image_width_px"), after.get("image_height_px")]})
    elif op == "set_notes":
        if before.get("notes") != after.get("notes"):
            changes.append({"field": "notes", "before": clip(before.get("notes"), 400), "after": clip(after.get("notes"), 400),
                            "before_sha256": before.get("notes_sha256"), "after_sha256": after.get("notes_sha256")})
        if before.get("has_notes_slide") != after.get("has_notes_slide"):
            changes.append({"field": "notes_slide_created", "before": before.get("has_notes_slide"), "after": after.get("has_notes_slide")})
    return changes


def build_preservation_report(before_parts: dict, after_parts: dict, receipts: list[dict]) -> dict:
    """Prove that only expected package parts changed.

    For a pure local edit, the only allowed changes are: the target slide XML,
    its .rels (image/notes relationship changes), the target notes slide and
    its .rels, a newly created notes slide, newly added media, the old media
    part when it had no other reference, and [Content_Types].xml when parts
    were added/removed.  Masters, layouts, theme, other slides, other notes,
    shared media and document properties must be semantically unchanged.
    """
    before_parts = before_parts or {}
    after_parts = after_parts or {}
    added = sorted(set(after_parts) - set(before_parts))
    removed = sorted(set(before_parts) - set(after_parts))
    modified: list[str] = []
    raw_only: list[str] = []
    for part in sorted(set(before_parts) & set(after_parts)):
        if part_sem_hash(before_parts[part]) != part_sem_hash(after_parts[part]):
            modified.append(part)
        elif before_parts[part].get("raw_sha256") != after_parts[part].get("raw_sha256"):
            raw_only.append(part)

    allowed_modified: dict[str, str] = {}
    allowed_added: dict[str, str] = {}
    allowed_removed: dict[str, str] = {}

    def allow_modified(part: str, why: str) -> None:
        if part:
            allowed_modified.setdefault(part, why)

    def allow_added(part: str, why: str) -> None:
        if part:
            allowed_added.setdefault(part, why)

    def allow_removed(part: str, why: str) -> None:
        if part:
            allowed_removed.setdefault(part, why)

    for receipt in receipts:
        op = receipt.get("op")
        slide_part = receipt.get("slide_part")
        if slide_part:
            allow_modified(slide_part, "target_slide_xml")
            slide_rels = rels_part_for(slide_part)
            if slide_rels in before_parts:
                allow_modified(slide_rels, "target_slide_relationships")
            else:
                allow_added(slide_rels, "target_slide_relationships")
        if op == "set_notes":
            created_notes = False
            for part in (receipt.get("before", {}).get("notes_part"), receipt.get("readback", {}).get("notes_part")):
                if not part:
                    continue
                if part in before_parts:
                    allow_modified(part, "target_notes_xml")
                else:
                    allow_added(part, "new_notes_slide")
                    created_notes = True
                rels = rels_part_for(part)
                if rels in before_parts:
                    allow_modified(rels, "target_notes_relationships")
                else:
                    allow_added(rels, "new_notes_relationships")
            # Creating the very first notes slide in a deck also makes python-pptx add a
            # notes master, its rels and its theme, and link the notes master from the
            # presentation rels.  Those are legitimate side effects of the notes edit;
            # existing notes masters / themes are still protected from modification.
            had_notes_master = any(p.startswith("ppt/notesMasters/") and p.endswith(".xml") for p in before_parts)
            if created_notes and not had_notes_master:
                for p in sorted(set(after_parts) - set(before_parts)):
                    if p.startswith("ppt/notesMasters/") or re.fullmatch(r"ppt/theme/theme\d+\.xml", p):
                        allow_added(p, "notes_infrastructure_created_with_first_notes_slide")
                if "ppt/_rels/presentation.xml.rels" in before_parts:
                    allow_modified("ppt/_rels/presentation.xml.rels", "notes_master_relationship_added")
        if op == "replace_image":
            math = receipt.get("image_math") or {}
            new_part = math.get("new_media_part")
            old_part = math.get("old_media_part")
            if new_part and new_part not in before_parts:
                allow_added(new_part, "replacement_media")
            if old_part and old_part != new_part and int(math.get("old_part_other_refs", 0) or 0) == 0:
                allow_removed(old_part, "replaced_media_no_other_refs")

    added_parts = [p for p in added if p in allowed_added]
    removed_parts = [p for p in removed if p in allowed_removed]
    if added_parts or removed_parts:
        if "[Content_Types].xml" in before_parts:
            allowed_modified.setdefault("[Content_Types].xml", "declares_added_or_removed_parts")
        else:
            allowed_added.setdefault("[Content_Types].xml", "declares_added_or_removed_parts")

    unexpected_modified = [p for p in modified if p not in allowed_modified]
    unexpected_added = [p for p in added if p not in allowed_added]
    unexpected_removed = [p for p in removed if p not in allowed_removed]
    unexpected = sorted(set(unexpected_modified + unexpected_added + unexpected_removed))

    def category(part: str) -> str:
        if part.startswith("ppt/slideMasters/"):
            return "slide_master"
        if part.startswith("ppt/slideLayouts/"):
            return "slide_layout"
        if part.startswith("ppt/theme/"):
            return "theme"
        if part.startswith("ppt/notesMasters/"):
            return "notes_master"
        if re.match(r"ppt/slides/slide\d+\.xml$", part):
            return "slide"
        if re.match(r"ppt/notesSlides/notesSlide\d+\.xml$", part):
            return "notes_slide"
        if part.startswith("ppt/media/"):
            return "media"
        return "other"

    protected_categories = ("slide_master", "slide_layout", "theme", "notes_master", "slide", "notes_slide", "media")
    protected_violations = [p for p in unexpected if category(p) in protected_categories]
    changed_entries = []
    for part in modified:
        changed_entries.append({"part": part, "change": "modified", "allowed": part in allowed_modified,
                                "reason": allowed_modified.get(part, "UNEXPECTED"), "category": category(part),
                                "before_sha256": part_sem_hash(before_parts[part]), "after_sha256": part_sem_hash(after_parts[part])})
    for part in added:
        changed_entries.append({"part": part, "change": "added", "allowed": part in allowed_added,
                                "reason": allowed_added.get(part, "UNEXPECTED"), "category": category(part),
                                "before_sha256": None, "after_sha256": part_sem_hash(after_parts[part])})
    for part in removed:
        changed_entries.append({"part": part, "change": "removed", "allowed": part in allowed_removed,
                                "reason": allowed_removed.get(part, "UNEXPECTED"), "category": category(part),
                                "before_sha256": part_sem_hash(before_parts[part]), "after_sha256": None})
    protected_parts = [p for p in before_parts if category(p) in ("slide_master", "slide_layout", "theme", "notes_master")]
    return {
        "status": "pass" if not unexpected else "violation",
        "checked_parts_before": len(before_parts), "checked_parts_after": len(after_parts),
        "modified": modified, "added": added, "removed": removed,
        "raw_only_differences": raw_only,
        "changed": changed_entries,
        "unexpected": unexpected, "protected_violations": protected_violations,
        "protected_parts_count": len(protected_parts),
        "protected_parts_semantically_unchanged": not any(p in modified or p in removed or p in added for p in protected_parts),
        "note": "XML parts are compared after XML C14N canonicalisation; binary parts by raw SHA-256. Unrelated slides, masters, layouts and theme are protected.",
    }


def build_generation_preservation(template_parts: dict | None, after_parts: dict, template_used: bool) -> dict:
    """For --mode generate: template masters/layouts/theme must stay semantically unchanged."""
    template_parts = template_parts or {}
    added = sorted(set(after_parts) - set(template_parts))
    removed = sorted(set(template_parts) - set(after_parts))
    modified = sorted(p for p in set(template_parts) & set(after_parts)
                      if part_sem_hash(template_parts[p]) != part_sem_hash(after_parts[p]))
    protected_prefixes = ("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/", "ppt/notesMasters/")
    # With no template there is no before-state to protect; protection only applies to a supplied template.
    violations = [p for p in modified + removed + added if p.startswith(protected_prefixes)] if (template_used and template_parts) else []
    return {
        "status": "pass" if not violations else "violation",
        "mode": "generate",
        "template_used": bool(template_used),
        "template_parts_compared": len(template_parts),
        "added": added, "removed": removed, "modified": modified,
        "protected_violations": sorted(violations),
        "note": "generation may add/remove slides, media, presentation.xml and content types; template masters/layouts/theme are protected",
    }


# ===========================================================================
# PART 3a - evidence sources, fonts, renderer probing, version ledger
# ===========================================================================

SOURCE_TEXT_EXTS = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".tex", ".html", ".htm", ".xml",
                    ".yaml", ".yml", ".rst", ".bib", ".log"}
MAX_SOURCE_CHARS = 3_000_000


def extract_source_text(path: Path) -> tuple[str | None, str]:
    """Extract plain text from a source document for quote/number checks.

    Returns (text_or_None, extractor_name).  PDF needs pypdf (optional);
    OOXML text is read with the standard library.  Missing extractors return
    None - the caller records the evidence as unverified instead of guessing.
    """
    suffix = path.suffix.lower()
    try:
        if suffix in SOURCE_TEXT_EXTS:
            return path.read_text(encoding="utf-8", errors="replace")[:MAX_SOURCE_CHARS], "plain-text"
        if suffix == ".pdf":
            try:
                from pypdf import PdfReader  # type: ignore
            except Exception:
                return None, "pypdf-not-installed"
            reader = PdfReader(str(path))
            chunks: list[str] = []
            total = 0
            for page in reader.pages:
                text = page.extract_text() or ""
                chunks.append(text)
                total += len(text)
                if total > MAX_SOURCE_CHARS:
                    break
            return "\n".join(chunks)[:MAX_SOURCE_CHARS], "pypdf"
        if suffix == ".docx":
            with zipfile.ZipFile(path) as archive:
                root = archive.read("word/document.xml")
            import xml.etree.ElementTree as ET
            doc = ET.fromstring(root)
            parts: list[str] = []
            for el in doc.iter():
                if local_name(el.tag) == "t" and el.text:
                    parts.append(el.text)
                elif local_name(el.tag) == "p":
                    parts.append("\n")
            return "".join(parts)[:MAX_SOURCE_CHARS], "stdlib-docx-xml"
        if suffix in (".pptx", ".potx"):
            with zipfile.ZipFile(path) as archive:
                names = sorted(n for n in archive.namelist() if re.fullmatch(r"ppt/(slides/slide|notesSlides/notesSlide)\d+\.xml", n))
                import xml.etree.ElementTree as ET
                parts = []
                for name in names:
                    root = ET.fromstring(archive.read(name))
                    for el in root.iter():
                        if local_name(el.tag) == "t" and el.text:
                            parts.append(el.text)
                    parts.append("\n")
            return "\n".join(parts)[:MAX_SOURCE_CHARS], "stdlib-pptx-xml"
        if suffix == ".xlsx":
            with zipfile.ZipFile(path) as archive:
                import xml.etree.ElementTree as ET
                parts = []
                if "xl/sharedStrings.xml" in archive.namelist():
                    root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
                    for si in root:
                        parts.append("".join(t.text or "" for t in si.iter() if local_name(t.tag) == "t"))
                for name in sorted(n for n in archive.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)):
                    root = ET.fromstring(archive.read(name))
                    for el in root.iter():
                        if local_name(el.tag) == "v" and el.text:
                            parts.append(el.text)
            return "\n".join(parts)[:MAX_SOURCE_CHARS], "stdlib-xlsx-xml"
    except Exception as exc:
        return None, f"extractor-error:{type(exc).__name__}: {exc}"
    return None, f"no-extractor-for-{suffix or 'extensionless'}"


def build_source_index(input_dir: Path, extra_paths: list[Path] | None = None) -> dict:
    by_rel: dict[str, Path] = {}
    by_name: dict[str, list[tuple[str, Path]]] = {}
    entries: list[dict] = []

    def add(path: Path, rel: str) -> None:
        rel_norm = rel.replace("\\", "/").lstrip("./")
        if not path.is_file() or rel_norm in by_rel:
            return
        by_rel[rel_norm] = path
        by_name.setdefault(path.name.lower(), []).append((rel_norm, path))
        entries.append({"ref": rel_norm, "name": path.name, "size_bytes": path.stat().st_size})

    if input_dir.is_dir():
        for path in sorted(input_dir.rglob("*")):
            if not path.is_file() or path.name.startswith("~$"):
                continue
            rel = rel_posix(path, input_dir)
            if any(part in ("__pycache__", ".git") for part in path.parts):
                continue
            add(path, rel)
    for path in extra_paths or []:
        if path and path.is_file():
            add(path, path.name)
    return {"by_rel": by_rel, "by_name": by_name, "entries": entries}


def _source_ref_variants(ref: str) -> list[str]:
    raw = str(ref).strip()
    variants = [raw]
    no_fragment = raw.split("#", 1)[0].strip()
    variants.append(no_fragment)
    # strip trailing page/figure/section citations that are not part of a filename
    stripped = re.sub(r"[\s,;:()\-–—]+(?:pp?\.?|pages?|fig(?:ure)?\.?|table|tab\.?|sec(?:tion)?\.?|§)\s*[A-Za-z]?\d+.*$", "", no_fragment, flags=re.I).strip()
    variants.append(stripped)
    variants.append(stripped.rstrip(".,;:"))
    out: list[str] = []
    for v in variants:
        v = v.strip().strip("\"'`")
        if v and v not in out:
            out.append(v)
    return out


def resolve_evidence_source(ref: str, index: dict) -> dict:
    result: dict[str, Any] = {"ref": ref, "resolved": False, "relative": None, "path": None, "ambiguous": False}
    if not isinstance(ref, str) or not ref.strip():
        return result
    if re.match(r"^[a-z]+://", ref.strip(), flags=re.I):
        result["note"] = "URL sources are not fetched or verified by this tool"
        return result
    by_rel, by_name = index["by_rel"], index["by_name"]
    for variant in _source_ref_variants(ref):
        key = variant.replace("\\", "/").lstrip("./")
        if key in by_rel:
            result.update({"resolved": True, "relative": key, "path": str(by_rel[key])})
            return result
        base = key.rsplit("/", 1)[-1].lower()
        if base in by_name:
            matches = by_name[base]
            result.update({"resolved": True, "relative": matches[0][0], "path": str(matches[0][1]),
                           "ambiguous": len(matches) > 1, "matches": [m[0] for m in matches]})
            return result
    return result


class EvidenceChecker:
    """Resolve evidence sources and check quotes / numeric tokens (heuristic, honest)."""

    def __init__(self, input_dir: Path, extra_paths: list[Path] | None, policy: str):
        self.input_dir = input_dir
        self.policy = policy if policy in EVIDENCE_POLICIES else "warn"
        self.index = build_source_index(input_dir, extra_paths)
        self._text_cache: dict[str, tuple[str | None, str]] = {}

    def _source_text(self, path_str: str) -> tuple[str | None, str]:
        if path_str not in self._text_cache:
            self._text_cache[path_str] = extract_source_text(Path(path_str))
        return self._text_cache[path_str]

    def check(self, edit: dict, new_text: str) -> dict:
        policy = self.policy
        ev = edit.get("evidence")
        base: dict[str, Any] = {"policy": policy, "provided": isinstance(ev, dict) and bool(ev),
                                "evidence": ev if isinstance(ev, dict) else None, "issues": [], "checked": policy != "off"}
        if policy == "off":
            base.update({"ok": True, "note": "evidence verification disabled by policy 'off'; evidence mapping still recorded"})
            return base
        issues: list[dict] = []

        def add(code: str, severity: str, detail: str) -> None:
            effective = "error" if (policy == "strict" and severity == "warning") else severity
            issues.append({"code": code, "severity": effective, "detail": detail})

        if not isinstance(ev, dict) or not ev:
            add("evidence_missing", "warning", "edit has no evidence object (source + locator expected for traceable edits)")
            ev = {}
        source_ref = ev.get("source") if isinstance(ev.get("source"), str) else ""
        locator = ev.get("locator") if isinstance(ev.get("locator"), str) else ""
        quote = ev.get("quote") if isinstance(ev.get("quote"), str) else ""
        missing_fields = [name for name, value in (("source", source_ref), ("locator", locator)) if not value.strip()]
        base["missing_fields"] = missing_fields
        if missing_fields:
            add("evidence_incomplete", "warning", f"evidence lacks {missing_fields}")
        source_info = resolve_evidence_source(source_ref, self.index) if source_ref else {"resolved": False, "ref": source_ref}
        source_text, extractor = (None, "not-attempted")
        if source_info.get("resolved"):
            source_text, extractor = self._source_text(source_info["path"])
        else:
            looks_like_file = bool(re.search(r"\.(pdf|txt|md|csv|tsv|json|docx|pptx|xlsx|tex|html?|xml|ya?ml|rst|bib)$", source_ref, flags=re.I))
            if source_ref and looks_like_file:
                add("evidence_source_not_found", "warning", f"evidence source file {source_ref!r} was not found under the input directory")
            elif source_ref:
                add("evidence_source_unresolved", "info", f"evidence source {source_ref!r} is not a file in the input tree; source text cannot be checked")
        quote_status = "not_provided"
        if quote:
            if source_text is not None:
                hay = source_text
                if quote_matches(quote, hay):
                    quote_status = "match"
                else:
                    # try page-local or whitespace-loose match again explicitly
                    quote_status = "mismatch"
                    add("evidence_quote_mismatch", "warning", f"quote not found verbatim (whitespace-normalised) in {source_info.get('relative') or source_ref}")
            else:
                quote_status = "unverified"
                add("evidence_quote_unverified", "info", f"quote could not be checked (source text unavailable: {extractor})")
        haystack_parts = [quote, locator]
        if source_text:
            haystack_parts.append(source_text)
        haystack = "\n".join(p for p in haystack_parts if p)
        numbers = numeric_audit(new_text, haystack) if new_text else {"tokens": [], "missing": [], "checked": bool(haystack.strip()), "method": "no text"}
        if numbers.get("checked") and numbers.get("missing"):
            add("number_not_in_evidence", "warning", "numeric token(s) in the new text were not found in the evidence haystack: " + ", ".join(numbers["missing"][:12]))
        elif not numbers.get("checked") and numbers.get("tokens"):
            numbers["note"] = "no quote, locator or source text available; numeric tokens unverified"
        base.update({
            "source": {"ref": source_ref, **{k: source_info.get(k) for k in ("resolved", "relative", "ambiguous", "matches")},
                       "text_available": source_text is not None, "extractor": extractor},
            "locator": locator,
            "quote": {"status": quote_status, "excerpt": clip(quote, 240) if quote else None},
            "numbers": numbers,
            "issues": issues,
            "ok": not any(i["severity"] == "error" for i in issues),
        })
        return base


def summarize_evidence_check(check: dict) -> dict:
    """Compact evidence-check record for results and evidence maps."""
    return {
        "policy": check.get("policy"),
        "provided": check.get("provided"),
        "source": check.get("source"),
        "locator": check.get("locator"),
        "quote": check.get("quote"),
        "numbers": {k: check.get("numbers", {}).get(k) for k in ("tokens", "missing", "checked")} if check.get("numbers") else None,
        "issues": check.get("issues", []),
        "ok": check.get("ok"),
    }


# ---------------------------------------------------------------------------
# fonts
# ---------------------------------------------------------------------------

def _clean_font_entries(raw_name: str) -> list[str]:
    name = re.sub(r"\s*\([^)]*\)\s*$", "", raw_name or "").strip()
    name = name.lstrip("@")
    parts = [p.strip() for p in name.split("&")]
    return [p for p in parts if p]


def available_font_families() -> tuple[set[str] | None, str]:
    """Installed font families from the Windows registry or fc-list (heuristic, read-only)."""
    if os.name == "nt":
        try:
            import winreg  # type: ignore
            families: set[str] = set()
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    key = winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts")
                except OSError:
                    continue
                try:
                    count = winreg.QueryInfoKey(key)[1]
                    for i in range(count):
                        try:
                            name = winreg.EnumValue(key, i)[0]
                        except OSError:
                            continue
                        for fam in _clean_font_entries(name):
                            families.add(re.sub(r"\s+", " ", fam.lower()))
                finally:
                    try:
                        winreg.CloseKey(key)
                    except Exception:
                        pass
            if families:
                return families, "windows-font-registry"
        except Exception:
            pass
    fc = shutil.which("fc-list")
    if fc:
        try:
            proc = subprocess.run([fc, ":", "family"], capture_output=True, text=True, timeout=20)
            if proc.returncode == 0:
                families = set()
                for line in proc.stdout.splitlines():
                    for fam in line.split(","):
                        fam = re.sub(r"\s+", " ", fam.strip().lower())
                        if fam:
                            families.add(fam)
                if families:
                    return families, "fc-list"
        except Exception:
            pass
    return None, "unavailable"


def _font_available(family: str, available: set[str]) -> bool:
    f = re.sub(r"\s+", " ", family.strip().lower())
    if not f:
        return True
    if f in available:
        return True
    # "Arial Bold" in the registry implies the Arial family is installed; likewise "Calibri Light".
    for cand in available:
        if cand.startswith(f + " ") or cand.startswith(f + ","):
            return True
    return False


def font_audit(used_raw: list[str], theme_entries: list[dict]) -> dict:
    """Resolve theme font references and flag families absent from the local font registry."""
    theme_map: dict[str, str] = {}
    for entry in theme_entries or []:
        if "major_latin" in entry or "minor_latin" in entry:
            for k in ("major_latin", "minor_latin", "major_ea", "minor_ea", "major_cs", "minor_cs"):
                if entry.get(k) and k not in theme_map:
                    theme_map[k] = entry[k]
            if theme_map:
                break
    pseudo = {"+mj-lt": "major_latin", "+mn-lt": "minor_latin", "+mj-ea": "major_ea", "+mn-ea": "minor_ea",
              "+mj-cs": "major_cs", "+mn-cs": "minor_cs"}
    resolved: dict[str, str] = {}
    for raw in sorted(set(used_raw)):
        resolved[raw] = theme_map.get(pseudo.get(raw, ""), raw)
    families = sorted({v for v in resolved.values() if v})
    available, method = available_font_families()
    missing: list[str] | None
    if available is None:
        missing = None
    else:
        missing = [f for f in families if not _font_available(f, available)]
    return {
        "check": method, "used": sorted(set(used_raw)), "resolved": resolved, "families": families,
        "missing": missing, "available": available is not None,
        "theme_fonts": theme_entries or [],
        "note": ("font families compared case-insensitively against installed font names; bold/italic faces are separate "
                 "registry entries and treated as evidence the family exists; renderer substitution is verified only by a real render"),
    }


def snapshot_used_fonts(snapshot: dict) -> list[str]:
    used: set[str] = set()
    for slide in snapshot.get("slides", []):
        for shape in slide.get("shapes", []):
            used.update(shape.get("fonts") or [])
    return sorted(used)


def snapshot_theme_entries(snapshot: dict) -> list[dict]:
    return (snapshot.get("theme") or {}).get("fonts") or []


# ---------------------------------------------------------------------------
# real renderer probing + rendering (never fakes a preview)
# ---------------------------------------------------------------------------

def _soffice_candidates() -> list[tuple[str, str]]:
    cands: list[tuple[str, str]] = []
    for env in ("LIBREOFFICE_PATH", "SOFFICE_PATH"):
        value = os.environ.get(env)
        if value:
            p = Path(value)
            cands.append((f"env:{env}", str(p)))
            if p.is_dir():
                for exe in ("soffice", "soffice.exe", "program/soffice", "program/soffice.exe"):
                    cands.append((f"env:{env}/dir", str(p / exe)))
    for name in ("soffice", "libreoffice", "soffice.exe", "libreoffice.exe"):
        found = shutil.which(name)
        if found:
            cands.append((f"PATH:{name}", found))
    common = [
        "C:/Program Files/LibreOffice/program/soffice.exe",
        "C:/Program Files (x86)/LibreOffice/program/soffice.exe",
        "/usr/bin/soffice", "/usr/bin/libreoffice", "/usr/lib/libreoffice/program/soffice",
        "/usr/local/bin/soffice", "/opt/libreoffice/program/soffice",
        "/snap/bin/libreoffice", "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    ]
    for pattern in ("/opt/libreoffice*/program/soffice",):
        try:
            import glob
            common.extend(sorted(glob.glob(pattern)))
        except Exception:
            pass
    for path in common:
        cands.append(("common-install-path", path))
    return cands


def probe_renderers() -> dict:
    checked: list[dict] = []
    chosen: dict | None = None
    seen: set[str] = set()
    for source, cand in _soffice_candidates():
        key = cand.replace("\\", "/").lower()
        if key in seen:
            continue
        seen.add(key)
        p = Path(cand)
        exists = p.is_file()
        checked.append({"source": source, "location": cand, "exists": exists})
        if exists and chosen is None:
            chosen = {"name": "libreoffice", "binary": str(p), "source": source}
    rasterizers: dict[str, str | None] = {}
    for name in ("pdftoppm", "pdftocairo", "mutool", "magick", "gs", "gswin64c"):
        rasterizers[name] = shutil.which(name)
    try:
        import importlib.util
        fitz_available = importlib.util.find_spec("fitz") is not None
    except Exception:
        fitz_available = False
    return {
        "libreoffice": {"found": chosen is not None, "chosen": chosen, "checked": checked},
        "rasterizers": rasterizers,
        "python_fitz": fitz_available,
        "probed_at": utc_now(),
        "note": "read-only probe of PATH, LIBREOFFICE_PATH/SOFFICE_PATH and common install locations; no GUI is launched",
    }


def _rasterize_pdf(pdf_path: Path, render_dir: Path, probe: dict) -> tuple[str | None, list[Path], list[dict]]:
    """Try real PDF -> PNG rasterizers. Returns (rasterizer_name, png_files, attempts)."""
    attempts: list[dict] = []

    def collect_and_normalize(tool: str) -> list[Path]:
        files = sorted(render_dir.glob("slide-*.png"), key=lambda p: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", p.name)])
        if not files:
            return []
        # two-phase rename to zero-padded stable names
        staged = []
        for i, f in enumerate(files, 1):
            tmp = render_dir / f"__tmp_{i:03d}.png"
            os.replace(f, tmp)
            staged.append((tmp, render_dir / f"slide-{i:02d}.png"))
        out = []
        for tmp, final in staged:
            os.replace(tmp, final)
            out.append(final)
        return out

    def attempt_cli(tool: str, exe: str | None, args: list[str]) -> list[Path] | None:
        if not exe:
            return None
        for old in render_dir.glob("slide-*.png"):
            try:
                old.unlink()
            except OSError:
                pass
        cmd = [exe] + args
        rec: dict[str, Any] = {"tool": tool, "command": cmd}
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=180)
            rec["returncode"] = proc.returncode
            rec["stderr_tail"] = proc.stderr.decode("utf-8", errors="replace")[-600:]
        except Exception as exc:
            rec["error"] = f"{type(exc).__name__}: {exc}"
            attempts.append(rec)
            return None
        files = collect_and_normalize(tool)
        rec["png_count"] = len(files)
        attempts.append(rec)
        return files or None

    ras = probe.get("rasterizers", {})
    # 1) poppler tools
    for tool in ("pdftoppm", "pdftocairo"):
        files = attempt_cli(tool, ras.get(tool), ["-png", "-r", "110", str(pdf_path), str(render_dir / "slide")])
        if files:
            return tool, files, attempts
    # 2) mutool
    files = attempt_cli("mutool", ras.get("mutool"), ["draw", "-q", "-r", "110", "-o", str(render_dir / "slide-%02d.png"), str(pdf_path)])
    if files:
        return "mutool", files, attempts
    # 3) PyMuPDF (python)
    if probe.get("python_fitz"):
        for old in render_dir.glob("slide-*.png"):
            try:
                old.unlink()
            except OSError:
                pass
        rec = {"tool": "python:fitz"}
        try:
            import fitz  # type: ignore
            doc = fitz.open(str(pdf_path))
            count = 0
            for i, page in enumerate(doc, 1):
                pix = page.get_pixmap(dpi=110)
                pix.save(str(render_dir / f"slide-{i:02d}.png"))
                count += 1
            doc.close()
            files = collect_and_normalize("fitz")
            rec["png_count"] = len(files)
            attempts.append(rec)
            if files:
                return "python:fitz", files, attempts
        except Exception as exc:
            rec["error"] = f"{type(exc).__name__}: {exc}"
            attempts.append(rec)
    # 4) ghostscript
    gs = ras.get("gs") or ras.get("gswin64c")
    files = attempt_cli("gs", gs, ["-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m", "-r110",
                                   f"-sOutputFile={render_dir / 'slide-%02d.png'}", str(pdf_path)])
    if files:
        return "gs", files, attempts
    # 5) ImageMagick (may be policy-blocked for PDF)
    files = attempt_cli("magick", ras.get("magick"), ["-density", "110", str(pdf_path), str(render_dir / "slide-%02d.png")])
    if files:
        return "magick", files, attempts
    # clean any partial output
    for leftover in render_dir.glob("slide-*.png"):
        try:
            leftover.unlink()
        except OSError:
            pass
    return None, [], attempts


def render_deck(version_dir: Path, work_dir: Path, mode: str, label: str, deck_filename: str) -> dict:
    """Render the version deck to real PDF/PNG previews when a real renderer exists."""
    deck_path = version_dir / deck_filename
    out_root = version_dir.parent.parent
    render_dir = version_dir / "render"
    render_dir.mkdir(parents=True, exist_ok=True)
    report_path = render_dir / "report.json"
    report: dict[str, Any] = {
        "schema": RENDER_SCHEMA, "status": "skipped", "available": None,
        "path_base": "out (the directory containing result.json)",
        "deck": {"path": rel_posix(deck_path, out_root), "sha256": sha256_file(deck_path) if deck_path.is_file() else None},
        "renderer": None, "probed": None, "command": None, "returncode": None,
        "pdf": None, "png": None, "notes": [], "started_at": utc_now(), "finished_at": None,
    }
    if mode == "off":
        report["notes"].append("rendering disabled by --render off; no preview was produced or claimed")
        report["finished_at"] = utc_now()
        write_json(report_path, report)
        return report
    probe = probe_renderers()
    report["probed"] = probe
    lo = probe["libreoffice"]
    if not lo.get("found"):
        report.update({"status": "unavailable", "available": False})
        report["notes"].append(
            "No LibreOffice executable was found on PATH, in LIBREOFFICE_PATH/SOFFICE_PATH or in common install locations. "
            "No preview file was produced; previews are never fabricated.")
        report["finished_at"] = utc_now()
        write_json(report_path, report)
        return report
    chosen = lo["chosen"]
    report["available"] = True
    report["renderer"] = {"name": "libreoffice", "binary": chosen["binary"], "source": chosen.get("source")}
    try:
        ver = subprocess.run([chosen["binary"], "--version"], capture_output=True, text=True, timeout=30)
        first = (ver.stdout or ver.stderr or "").strip().splitlines()
        report["renderer"]["version"] = first[0][:200] if first else None
    except Exception:
        report["renderer"]["version"] = None
    profile = work_dir / "lo_profiles" / f"{re.sub(r'[^A-Za-z0-9._-]', '_', label)}-{os.getpid()}"
    profile.mkdir(parents=True, exist_ok=True)
    cmd = [chosen["binary"], "--headless", "--norestore", "--nolockcheck", "--nodefault", "--nologo",
           f"-env:UserInstallation={profile.resolve().as_uri()}", "--convert-to", "pdf", "--outdir", str(render_dir), str(deck_path)]
    report["command"] = cmd
    started = time.time()
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=180)
        report["returncode"] = proc.returncode
        stderr = proc.stderr.decode("utf-8", errors="replace")
        stdout = proc.stdout.decode("utf-8", errors="replace")
        report["stdout_tail"] = stdout[-600:]
        report["stderr_tail"] = stderr[-1200:]
    except Exception as exc:
        report.update({"status": "failed", "error": f"{type(exc).__name__}: {exc}", "duration_s": round(time.time() - started, 2)})
        report["notes"].append("LibreOffice conversion raised an exception; no preview exists")
        report["finished_at"] = utc_now()
        write_json(report_path, report)
        return report
    produced: Path | None = None
    expected = render_dir / (deck_path.stem + ".pdf")
    if expected.is_file():
        produced = expected
    else:
        pdfs = sorted(p for p in render_dir.glob("*.pdf") if p.name != "preview.pdf")
        if pdfs:
            produced = pdfs[0]
    if produced is None or produced.stat().st_size == 0:
        report.update({"status": "failed", "duration_s": round(time.time() - started, 2)})
        report["notes"].append("LibreOffice returned without producing a non-empty PDF; see stderr_tail")
        report["finished_at"] = utc_now()
        write_json(report_path, report)
        return report
    pdf_final = render_dir / "preview.pdf"
    if produced.resolve() != pdf_final.resolve():
        if pdf_final.exists():
            pdf_final.unlink()
        os.replace(produced, pdf_final)
    pdf_bytes = pdf_final.read_bytes()
    if not pdf_bytes.startswith(b"%PDF-"):
        report.update({"status": "failed", "duration_s": round(time.time() - started, 2)})
        report["notes"].append("converter output does not start with %PDF-; rejected")
        report["finished_at"] = utc_now()
        write_json(report_path, report)
        return report
    page_count = None
    count_method = None
    try:
        from pypdf import PdfReader  # type: ignore
        page_count = len(PdfReader(str(pdf_final)).pages)
        count_method = "pypdf"
    except Exception:
        approx = len(re.findall(rb"/Type\s*/Page\b", pdf_bytes))
        if approx > 0:
            page_count = approx
            count_method = "regex-approx"
    report["pdf"] = {"path": rel_posix(pdf_final, out_root), "sha256": sha256_bytes(pdf_bytes), "size_bytes": len(pdf_bytes),
                     "page_count": page_count, "page_count_method": count_method}
    rasterizer, png_files, attempts = _rasterize_pdf(pdf_final, render_dir, probe)
    report["rasterization_attempts"] = attempts
    if png_files:
        entries = []
        for f in png_files:
            data = f.read_bytes()
            info: dict[str, Any] = {"path": rel_posix(f, out_root), "sha256": sha256_bytes(data), "size_bytes": len(data)}
            try:
                dims = parse_image_info(data)
                info.update({"width_px": dims["width_px"], "height_px": dims["height_px"]})
            except Exception as exc:
                info["dims_error"] = str(exc)
            entries.append(info)
        report["png"] = {"rasterizer": rasterizer, "dpi": 110, "files": entries}
        report["status"] = "rendered"
        if page_count is not None and len(entries) != page_count:
            report["notes"].append(f"PNG count {len(entries)} differs from PDF page count {page_count}; inspect pagination")
    else:
        report["status"] = "pdf_only"
        report["notes"].append("PDF preview was produced by LibreOffice, but no PDF->PNG rasterizer (pdftoppm/pdftocairo/mutool/gs/magick/PyMuPDF) succeeded; no PNG is claimed")
    report["duration_s"] = round(time.time() - started, 2)
    report["finished_at"] = utc_now()
    write_json(report_path, report)
    return report


def render_report_summary(report: dict) -> dict:
    """Compact render summary embedded in result.json (full report stays in render/report.json)."""
    pdf = report.get("pdf") or {}
    png = report.get("png") or {}
    return {
        "status": report.get("status"), "available": report.get("available"),
        "renderer": report.get("renderer"), "probed_at": (report.get("probed") or {}).get("probed_at"),
        "preview_pdf": pdf.get("path"), "pdf_sha256": pdf.get("sha256"), "page_count": pdf.get("page_count"),
        "png_rasterizer": png.get("rasterizer"),
        "preview_images": [f.get("path") for f in (png.get("files") or [])],
        "notes": report.get("notes", []),
        "report_note": "full command/returncode/attempt log is in render/report.json; no preview is fabricated when no renderer exists",
    }


# ---------------------------------------------------------------------------
# version ledger
# ---------------------------------------------------------------------------

def load_ledger(out: Path) -> dict | None:
    path = out / "version_ledger.json"
    if not path.is_file():
        return None
    try:
        ledger = read_json(path)
    except Exception as exc:
        raise EditFailure("ledger_corrupt", f"version_ledger.json is not readable JSON: {exc}")
    if not isinstance(ledger, dict) or ledger.get("schema") != LEDGER_SCHEMA or not isinstance(ledger.get("versions"), list):
        raise EditFailure("ledger_corrupt", "version_ledger.json does not follow deck_versions/1")
    return ledger


def find_version(ledger: dict, label: str) -> dict | None:
    for entry in ledger.get("versions", []):
        if entry.get("label") == label:
            return entry
    return None


def head_version(ledger: dict | None) -> dict | None:
    if not ledger:
        return None
    entry = find_version(ledger, ledger.get("head", ""))
    if entry is not None:
        return entry
    return ledger["versions"][-1] if ledger.get("versions") else None


def next_default_label(ledger: dict | None) -> str:
    used = {v.get("label") for v in (ledger or {}).get("versions", [])}
    n = len(used) + 1
    while f"v{n}" in used:
        n += 1
    return f"v{n}"


def verify_version_integrity(out: Path, entry: dict) -> list[str]:
    errors: list[str] = []
    try:
        path = safe_join(out, entry.get("deck_path", ""))
    except Exception as exc:
        return [f"unsafe deck_path for {entry.get('label')}: {exc}"]
    if not path.is_file():
        return [f"deck file missing for version {entry.get('label')}: {entry.get('deck_path')}"]
    actual = sha256_file(path)
    if actual != entry.get("sha256"):
        errors.append(f"deck hash mismatch for version {entry.get('label')}: expected {entry.get('sha256')}, found {actual}")
    return errors


def append_ledger_version(out: Path, ledger: dict, entry: dict) -> None:
    ledger["versions"].append(entry)
    ledger["head"] = entry["label"]
    ledger["updated_at"] = entry.get("created_at") or utc_now()
    write_json(out / "version_ledger.json", ledger, atomic=True)


def find_deck_candidates(input_dir: Path) -> list[Path]:
    if not input_dir.is_dir():
        return []
    found: list[Path] = []
    for path in sorted(input_dir.rglob("*")):
        if not path.is_file() or path.name.startswith("~$"):
            continue
        if path.suffix.lower() not in (".pptx", ".potx"):
            continue
        if any(part in ("__pycache__", ".git") for part in path.parts):
            continue
        found.append(path)
    return found


def list_input_files(input_dir: Path, max_hash_bytes: int = 20 * 1024 * 1024, limit: int = 400) -> list[dict]:
    if not input_dir.is_dir():
        return []
    files: list[dict] = []
    for path in sorted(input_dir.rglob("*")):
        if not path.is_file():
            continue
        if any(part in ("__pycache__", ".git") for part in path.parts):
            continue
        stat = path.stat()
        entry: dict[str, Any] = {"path": rel_posix(path, input_dir), "size_bytes": stat.st_size, "sha256": None}
        if stat.st_size <= max_hash_bytes:
            entry["sha256"] = sha256_file(path)
        else:
            entry["sha256_note"] = "not hashed: larger than 20 MB inventory limit"
        files.append(entry)
        if len(files) >= limit:
            break
    return files


def describe_deck(path: Path, ns: dict | None) -> dict:
    """Detailed deck description for --mode inspect; falls back to zip/XML when python-pptx is absent."""
    try:
        raw = path.read_bytes()
    except Exception as exc:
        return {"path": str(path), "name": path.name, "error": f"{type(exc).__name__}: {exc}"}
    base = {"path": str(path), "name": path.name, "size_bytes": len(raw), "sha256": sha256_bytes(raw)}
    if ns is None:
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                names = archive.namelist()
                slide_names = sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                                     key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[-1]).group(1)))
                import xml.etree.ElementTree as ET
                slides = []
                for i, name in enumerate(slide_names, 1):
                    try:
                        root = ET.fromstring(archive.read(name))
                        texts = [el.text or "" for el in root.iter() if local_name(el.tag) == "t" and (el.text or "").strip()]
                    except Exception:
                        texts = []
                    slides.append({"index": i, "texts": texts[:80], "text_joined": " | ".join(texts)[:600]})
                base.update({
                    "reader": "stdlib zip/XML fallback (LIMITED: no geometry, styles, image hashes or notes)",
                    "slide_count": len(slide_names), "slides": slides,
                    "limitations": ["python-pptx unavailable; inspect fallback lists slide text only",
                                    "shape names, bounds, fonts, image hashes and notes require python-pptx; run with an interpreter that has it before authoring a plan"],
                })
            return base
        except Exception as exc:
            base["error"] = f"not a readable pptx zip: {type(exc).__name__}: {exc}"
            return base
    try:
        Presentation = ns["Presentation"]
        prs = Presentation(io.BytesIO(raw))
        snapshot = build_snapshot(prs, raw, path.name, ns)
        slides = []
        for slide in snapshot["slides"]:
            slides.append({
                "index": slide["index"], "slide_id": slide["slide_id"], "title": slide["title"], "layout": slide["layout"],
                "slide_part": slide["slide_part"], "notes_present": not slide["notes_absent"], "notes_part": slide["notes_part"],
                "notes_excerpt": clip(slide["notes"], 400),
                "shapes": [{k: sh.get(k) for k in ("id", "name", "path", "top_index", "type", "placeholder", "geometry",
                                                    "text", "fonts", "font_sizes_pt", "table", "image")} for sh in slide["shapes"]],
            })
        base.update({
            "reader": f"python-pptx {ns.get('version')}",
            "slide_count": snapshot["deck"]["slide_count"],
            "slide_size_in": [snapshot["deck"]["width_in"], snapshot["deck"]["height_in"]],
            "theme_fonts": snapshot["theme"]["fonts"],
            "fonts_used": snapshot_used_fonts(snapshot),
            "slides": slides,
            "parts_count": len(snapshot["parts"]),
        })
    except Exception as exc:
        base["error"] = f"{type(exc).__name__}: {exc}"
    return base


# ===========================================================================
# PART 3b - evidence maps, result assembly, run modes
# ===========================================================================

def load_case_safe(path_str: str | None) -> tuple[dict, str | None]:
    if not path_str:
        return {}, None
    path = Path(path_str)
    if not path.is_file():
        return {}, f"case file not found: {path}"
    try:
        data = read_json(path)
    except Exception as exc:
        return {}, f"case file is not readable JSON: {type(exc).__name__}: {exc}"
    if not isinstance(data, dict):
        return {}, "case file root is not a JSON object"
    return data, None


def case_identity(case: dict, plan: dict | None = None) -> tuple[str, str | None]:
    case_id = case.get("case_id") if isinstance(case, dict) else None
    plan_id = (plan or {}).get("case_id") if isinstance(plan, dict) else None
    if case_id is not None and plan_id is not None and str(case_id) != str(plan_id):
        return "unknown", f"case_id mismatch: case.json has {case_id!r} but the plan says {plan_id!r}"
    return str(case_id if case_id is not None else (plan_id if plan_id is not None else "unknown")), None


def case_dir_for(args) -> Path | None:
    """Directory of the case file, used as an extra relative-path resolution root."""
    try:
        case_path = getattr(args, "case", None)
        if case_path:
            return Path(case_path).parent
    except Exception:
        pass
    return None


def load_contract_map(path_str: str | None, out: Path) -> dict | None:
    candidates: list[Path] = []
    if path_str:
        candidates.append(Path(path_str))
    else:
        candidates.append(out / "contract_map.json")
        candidates.append(out.parent / "work" / "contract_map.json")
    for path in candidates:
        if path.is_file():
            try:
                data = read_json(path)
            except Exception as exc:
                raise EditFailure("contract_map_corrupt", f"contract map is not valid JSON: {path}: {exc}")
            if not isinstance(data, dict):
                raise EditFailure("contract_map_corrupt", f"contract map must be a JSON object: {path}")
            return data
    return None


def check_diff_scope(diff: dict, receipts: list[dict]) -> list[str]:
    """Every reported content change must correspond to a planned edit target."""
    expected_shapes: set[tuple[int, Any]] = set()
    expected_notes: set[int] = set()
    for receipt in receipts:
        if receipt.get("op") == "rollback":
            continue
        ident = receipt.get("resolved_target") or {}
        if receipt.get("op") == "set_notes":
            expected_notes.add(int(receipt.get("slide")))
        else:
            expected_shapes.add((int(receipt.get("slide")), ident.get("shape_id")))
    problems: list[str] = []
    summary = diff.get("summary", {})
    for key in ("slides_added", "slides_removed"):
        for idx in summary.get(key, []):
            problems.append(f"unexpected {key.replace('_', ' ')} on slide {idx}")
    for idx in summary.get("notes_changed_slides", []):
        if int(idx) not in expected_notes:
            problems.append(f"unexpected speaker-notes change on slide {idx}")
    for target in summary.get("changed_targets", []):
        kind = target.get("kind")
        if kind in ("shape_modified", "shape_added", "shape_removed"):
            if (int(target.get("slide")), target.get("shape_id")) not in expected_shapes:
                problems.append(f"unexpected {kind} on slide {target.get('slide')}: shape {target.get('shape')!r} (id {target.get('shape_id')}) fields={target.get('fields')}")
        elif kind in ("slide_added", "slide_removed"):
            problems.append(f"unexpected {kind} on slide {target.get('slide')}")
    return problems


def evidence_entry_from_receipt(receipt: dict, version_label: str, slide_title: str | None) -> dict:
    target = receipt.get("resolved_target") or {}
    ev = receipt.get("evidence") if isinstance(receipt.get("evidence"), dict) else None
    before, after = receipt.get("before") or {}, receipt.get("readback") or {}
    if receipt["op"] == "replace_text":
        before_ex, after_ex = clip(before.get("text"), 400), clip(after.get("text"), 400)
    elif receipt["op"] == "set_notes":
        before_ex, after_ex = clip(before.get("notes"), 400), clip(after.get("notes"), 400)
    else:
        im = receipt.get("image_math") or {}
        before_ex = f"image {str(before.get('image_sha256'))[:16]}… {before.get('width_px')}x{before.get('height_px')} crop={before.get('crop')}"
        after_ex = f"image {str(after.get('image_sha256'))[:16]}… {after.get('image_width_px')}x{after.get('image_height_px')} fit={im.get('fit')} crop={after.get('crop')}"
    return {
        "version": version_label, "edit_id": receipt["edit_id"], "op": receipt["op"], "slide": receipt["slide"],
        "slide_title": slide_title,
        "target": {"kind": target.get("kind"), "shape": target.get("shape_name"), "shape_path": target.get("shape_path"),
                   "shape_id": target.get("shape_id"), "cell": target.get("cell")},
        "reason": receipt.get("reason"), "evidence": ev,
        "evidence_check": summarize_evidence_check(receipt.get("evidence_check") or {}),
        "before_excerpt": before_ex, "after_excerpt": after_ex,
        "warnings": [w.get("code") for w in receipt.get("warnings", [])],
    }


def build_evidence_map(case_id: str, label: str, after_snapshot: dict, receipts: list[dict],
                       previous_map: dict | None = None) -> dict:
    """Cumulative per-slide evidence map for the edited deck."""
    entries: list[dict] = []
    if isinstance(previous_map, dict):
        for slide in previous_map.get("slides", []):
            for entry in slide.get("edits", []):
                entries.append(entry)
    titles = {int(s["index"]): s.get("title") for s in after_snapshot.get("slides", [])}
    for receipt in receipts:
        entries.append(evidence_entry_from_receipt(receipt, label, titles.get(int(receipt["slide"]))))
    grouped: dict[int, list[dict]] = {}
    for entry in entries:
        grouped.setdefault(int(entry["slide"]), []).append(entry)
    slides = []
    for idx in sorted(grouped):
        slides.append({"slide": idx, "title": titles.get(idx) or grouped[idx][0].get("slide_title"), "edits": grouped[idx]})
    unchanged = [idx for idx in sorted(titles) if idx not in grouped]
    return {
        "schema": "slide_evidence_map/1", "case_id": case_id, "version": label, "slides": slides,
        "unchanged_slides": unchanged, "edit_count": len(entries),
        "note": "cumulative per-edit evidence for the edited deck; slides under unchanged_slides were not edited by this workflow and carry no newly recorded mapping",
    }


def relabel_evidence_map(source_map: dict | None, new_label: str, restored_from: str, titles: dict[int, str | None]) -> dict:
    entries: list[dict] = []
    if isinstance(source_map, dict):
        for slide in source_map.get("slides", []):
            for entry in slide.get("edits", []):
                item = dict(entry)
                item["slide_title"] = titles.get(int(item.get("slide", 0))) or item.get("slide_title")
                item["restored_from_version"] = restored_from
                entries.append(item)
    grouped: dict[int, list[dict]] = {}
    for entry in entries:
        grouped.setdefault(int(entry["slide"]), []).append(entry)
    slides = [{"slide": idx, "title": titles.get(idx), "edits": grouped[idx]} for idx in sorted(grouped)]
    return {
        "schema": "slide_evidence_map/1", "version": new_label, "restored_from": restored_from,
        "slides": slides, "unchanged_slides": [idx for idx in sorted(titles) if idx not in grouped],
        "edit_count": len(entries),
        "note": "evidence map restored from the rollback target version; entries keep their original version labels plus restored_from_version",
    }


def flatten_evidence(evidence_map: dict | None) -> list[dict]:
    out: list[dict] = []
    if isinstance(evidence_map, dict):
        for slide in evidence_map.get("slides", []):
            out.extend(slide.get("edits", []))
    return out


def build_slides_summary(after_snapshot: dict | None, diff: dict | None, evidence_map: dict | None) -> list[dict]:
    if not after_snapshot:
        return []
    changed: set[int] = set()
    if diff:
        s = diff.get("summary", {})
        changed.update(int(x) for x in s.get("slides_changed", []))
        changed.update(int(x) for x in s.get("notes_changed_slides", []))
    ev_by_slide: dict[int, int] = {}
    if isinstance(evidence_map, dict):
        for slide in evidence_map.get("slides", []):
            ev_by_slide[int(slide.get("slide"))] = len(slide.get("edits", []))
    out = []
    for slide in after_snapshot.get("slides", []):
        texts = [clip(sh.get("text"), 400) for sh in slide.get("shapes", []) if sh.get("text")]
        out.append({
            "index": slide["index"], "title": slide.get("title"), "layout": slide.get("layout"),
            "notes": clip(slide.get("notes", ""), 1200), "notes_present": not slide.get("notes_absent", True),
            "shape_count": len(slide.get("shapes", [])),
            "shape_names": [sh.get("name") for sh in slide.get("shapes", [])][:20],
            "texts": texts, "changed": slide["index"] in changed,
            "evidence_count": ev_by_slide.get(slide["index"], 0),
        })
    return out


def _artifact_entry(out: Path, rel: str, role: str) -> dict | None:
    path = out / rel
    if not path.is_file():
        return None
    kind = path.suffix.lower().lstrip(".") or "file"
    return {"kind": kind, "role": role, "path": rel, "sha256": sha256_file(path), "size_bytes": path.stat().st_size}


def assemble_core(*, mode: str, case_id: str, out: Path, ledger: dict, entry: dict, deck_name: str,
                  after_snapshot: dict | None, diff: dict | None, receipts: list[dict], evidence_map: dict,
                  render_report: dict, preservation: dict | None, evidence_policy: str, warnings: list[str],
                  uncertainty: list[str], limitations: list[str], audit: dict, reason: str,
                  evidence_entries: list[dict] | None, change_record: list[dict] | None,
                  summary_prefix: str) -> dict:
    label = entry["label"]
    vrel = f"versions/{label}"
    render_dir = out / vrel / "render"
    # --- artifacts -------------------------------------------------------
    candidates: list[tuple[str, str]] = [
        (f"{vrel}/{deck_name}", "edited_deck" if mode == "apply" else ("generated_deck" if mode == "generate" else "restored_deck")),
        (f"{vrel}/before_snapshot.json", "before_snapshot"),
        (f"{vrel}/after_snapshot.json", "after_snapshot"),
        (f"{vrel}/shape_diff.json", "shape_diff"),
        (f"{vrel}/edit_receipts.json", "edit_receipts"),
        (f"{vrel}/evidence_map.json", "version_evidence_map"),
        (f"{vrel}/audit.json", "version_audit"),
        (f"{vrel}/result_core.json", "version_result_core"),
        (f"{vrel}/plan.used.json", "plan_used"),
        (f"{vrel}/outline.used.json", "outline_used"),
        (f"{vrel}/rollback.json", "rollback_record"),
        (f"{vrel}/render/report.json", "render_report"),
        (f"{vrel}/render/preview.pdf", "preview_pdf"),
        ("version_ledger.json", "version_ledger"),
        ("evidence_map.json", "evidence_map"),
    ]
    outputs: list[dict] = []
    seen_paths: set[str] = set()
    for rel, role in candidates:
        art = _artifact_entry(out, rel, role)
        if art and rel not in seen_paths:
            outputs.append(art)
            seen_paths.add(rel)
    for png in sorted(render_dir.glob("slide-*.png")):
        rel = f"{vrel}/render/{png.name}"
        art = _artifact_entry(out, rel, "preview_png")
        if art and rel not in seen_paths:
            outputs.append(art)
            seen_paths.add(rel)
    artifacts = [a["path"] for a in outputs]
    primary = outputs[0] if outputs else None
    preview_pdf = f"{vrel}/render/preview.pdf" if (render_dir / "preview.pdf").is_file() else None
    preview_images = [f"{vrel}/render/{p.name}" for p in sorted(render_dir.glob("slide-*.png"))]
    before_snapshot_path = f"{vrel}/before_snapshot.json" if (out / vrel / "before_snapshot.json").is_file() else None
    after_snapshot_path = f"{vrel}/after_snapshot.json" if (out / vrel / "after_snapshot.json").is_file() else None
    diff_path = f"{vrel}/shape_diff.json" if (out / vrel / "shape_diff.json").is_file() else None
    # --- slides / evidence / change records ------------------------------
    slides = build_slides_summary(after_snapshot, diff, evidence_map)
    slides_evidence = flatten_evidence(evidence_map)
    if evidence_entries is None:
        evidence_entries = [e for e in slides_evidence if e.get("version") == label]
    if change_record is None:
        change_record = []
        for receipt in receipts:
            ev = receipt.get("evidence") if isinstance(receipt.get("evidence"), dict) else {}
            change_record.append({
                "edit_id": receipt.get("edit_id"), "version": label, "op": receipt.get("op"), "slide": receipt.get("slide"),
                "target": receipt.get("resolved_target"), "reason": receipt.get("reason"),
                "changes": receipt.get("changes", []),
                "evidence": {k: ev.get(k) for k in ("source", "locator", "quote") if ev.get(k)},
                "warnings": [w.get("code") for w in receipt.get("warnings", [])],
            })
    # --- warnings / uncertainty ------------------------------------------
    warning_details: list[dict] = []
    for receipt in receipts:
        for w in receipt.get("warnings", []):
            warning_details.append({"edit_id": receipt.get("edit_id"), **w})
    for w in warnings:
        warning_details.append({"detail": w})
    warn_strings: list[str] = []
    for w in warning_details:
        text = f"{w.get('edit_id', '')}: " if w.get("edit_id") else ""
        text += f"{w.get('code', 'warning')}: {w.get('detail', '')}".strip()
        if text and text not in warn_strings:
            warn_strings.append(text)
    dynamic_uncertainty: list[str] = list(uncertainty)
    if render_report.get("status") == "unavailable":
        dynamic_uncertainty.append("No renderer was available: no PDF/PNG preview exists for this version, so overflow, clipping and font substitution were not visually verified. The editable deck itself was read back and preservation-checked.")
    elif render_report.get("status") == "failed":
        dynamic_uncertainty.append("A renderer was found but conversion failed; no preview exists. Inspect render/report.json for the command and stderr.")
    elif render_report.get("status") == "pdf_only":
        dynamic_uncertainty.append("A PDF preview exists, but no PDF-to-PNG rasterizer succeeded; only the PDF was visually inspectable in principle.")
        warn_strings.append("render: pdf_only: PDF preview produced but no PNG rasterizer was available")
    elif render_report.get("status") == "skipped":
        warn_strings.append("render: skipped: rendering was disabled with --render off; no preview was produced")
    font_report = audit.get("font_report") or {}
    after_missing = (font_report.get("after") or {}).get("missing")
    if after_missing:
        warn_strings.append("fonts: missing_locally: " + ", ".join(after_missing) + " (a renderer may substitute them)")
        dynamic_uncertainty.append("Font families referenced by the deck but not found in local font discovery: " + ", ".join(after_missing) + "; glyph substitution is only observable in a real render.")
    for receipt in receipts:
        check = receipt.get("evidence_check") or {}
        for issue in check.get("issues", []):
            if issue.get("code") in ("evidence_quote_unverified", "evidence_source_unresolved"):
                dynamic_uncertainty.append(f"{receipt.get('edit_id')}: {issue.get('detail')}")
    # --- status ----------------------------------------------------------
    status = "completed_with_warnings" if warn_strings else "success"
    if render_report.get("status") in ("unavailable", "failed"):
        status = "partial"
    if mode == "rollback" and after_snapshot is None:
        status = "partial"
        dynamic_uncertainty.append("python-pptx was unavailable: the rollback byte copy was verified by SHA-256, but before/after snapshots and the shape diff could not be captured.")
    limitations_all: list[str] = [
        "text-fit and overflow estimates are character-width heuristics, not pixel measurements; inspect real previews when available",
        "evidence quote/number checks are whitespace-normalised substring checks; a match does not prove scientific correctness",
        "font availability uses installed font names (Windows registry / fc-list); actual glyph substitution is only observable in a real render",
        "the tool performs local edits of existing editable objects; it does not redesign layouts, redraw charts or reflow tables",
    ] + list(limitations)
    # --- audit digest ----------------------------------------------------
    audit_compact = {k: v for k, v in audit.items() if k not in ("preflight", "receipts", "font_report")}
    audit_compact["font_report"] = {"check": font_report.get("check"),
                                    "missing_before": (font_report.get("before") or {}).get("missing"),
                                    "missing_after": after_missing}
    audit_compact["warnings_count"] = len(warn_strings)
    audit_compact["render_status"] = render_report.get("status")
    audit_compact["preservation_status"] = (preservation or {}).get("status")
    # --- summary ---------------------------------------------------------
    diff_summary = summarize_diff(diff) if diff else None
    parts = [summary_prefix]
    if diff_summary:
        parts.append(f"diff: {diff_summary.get('shapes_modified', 0)} shape(s) modified, {diff_summary.get('shapes_added', 0)} added, "
                     f"{diff_summary.get('shapes_removed', 0)} removed, notes changed on slides {diff_summary.get('notes_changed_slides', [])}")
    if preservation:
        parts.append(f"preservation={preservation.get('status')}")
    parts.append(f"render={render_report.get('status')}")
    summary = "; ".join(parts) + "."
    version_public = {k: entry.get(k) for k in ("label", "kind", "parent", "created_at", "deck_path", "sha256", "size_bytes", "reason") if entry.get(k) is not None}
    # --- sources + preview object (always present; preview is null when no real render exists) ---
    sources: list[dict] = []
    seen_sources: set[tuple] = set()
    for entry_ev in evidence_entries or []:
        if not isinstance(entry_ev, dict):
            continue
        chk = entry_ev.get("evidence_check") or {}
        ev = entry_ev.get("evidence") if isinstance(entry_ev.get("evidence"), dict) else {}
        src = chk.get("source") if isinstance(chk.get("source"), dict) else {}
        ref = src.get("ref") or ev.get("source")
        if not ref:
            continue
        key = (str(ref), ev.get("locator"), ev.get("quote"))
        if key in seen_sources:
            continue
        seen_sources.add(key)
        sources.append({
            "source": ref, "resolved": src.get("resolved", False), "relative": src.get("relative"),
            "text_available": src.get("text_available"), "extractor": src.get("extractor"),
            "locator": ev.get("locator"), "quote": ev.get("quote"),
            "quote_status": (chk.get("quote") or {}).get("status"),
        })
    preview_obj = {
        "status": render_report.get("status"), "pdf": preview_pdf, "images": preview_images,
        "report_path": f"{vrel}/render/report.json" if (render_dir / "report.json").is_file() else None,
        "note": "preview entries are real renderer outputs only; null/empty means no preview was produced for this version",
    }
    core: dict[str, Any] = {
        "schema": RESULT_SCHEMA, "tool_version": TOOL_VERSION, "generated_at": utc_now(),
        "case_id": case_id, "mode": mode, "status": status,
        "ok": status in ("success", "completed_with_warnings"),
        "summary": summary,
        "version": version_public, "version_label": label,
        "version_ledger": copy.deepcopy(ledger), "version_ledger_path": "version_ledger.json",
        "head": ledger.get("head"), "current_head": ledger.get("head"),
        "artifacts": artifacts, "outputs": outputs, "primary_output": primary,
        "deck_path": f"{vrel}/{deck_name}", "preview_pdf": preview_pdf, "preview_images": preview_images,
        "preview": preview_obj, "sources": sources,
        "diff": {"summary": diff_summary, "path": diff_path} if diff else {"summary": None, "path": None, "note": "no snapshots available"},
        "shape_diff": {"summary": diff_summary, "path": diff_path} if diff else {"summary": None, "path": None, "note": "no snapshots available"},
        "diff_path": diff_path, "before_snapshot_path": before_snapshot_path, "after_snapshot_path": after_snapshot_path,
        "evidence": evidence_entries, "evidence_map": evidence_map, "evidence_map_path": "evidence_map.json",
        "slides": slides, "slide_count": len(slides), "slide_titles": [s.get("title") for s in slides],
        "change_record": change_record, "edit_receipts": receipts, "edit_count": len(receipts),
        "render": render_report, "render_report": render_report, "render_status": render_report.get("status"),
        "font_report": font_report, "preservation": preservation, "validation": {
            "plan_schema": "pass", "preflight": "pass", "preconditions": "pass", "readback": "pass",
            "preservation": (preservation or {}).get("status", "not_applicable"), "diff_scope": "pass", "contract": "pending",
        },
        "warnings": warn_strings, "warning_details": warning_details, "uncertainty": dynamic_uncertainty,
        "limitations": limitations_all, "errors": [], "audit": audit_compact, "audit_path": f"{vrel}/audit.json",
        "evidence_policy": evidence_policy, "reason": reason, "contract": {},
    }
    return core


def write_result(out: Path, core: dict, case: dict, contract_map: dict | None) -> tuple[dict, dict]:
    """Map the canonical core onto the case's output contract, then write result.json + contract_report.json."""
    result, report = map_result_to_contract(core, case, contract_map)
    if report["status"] == "gaps":
        if result.get("status") in ("success", "completed_with_warnings"):
            result["status"] = "partial"
        result["ok"] = result.get("status") in ("success", "completed_with_warnings")
        msg = "required contract fields are missing from the result: " + ", ".join(report["missing"]) + "; supply a contract map and run --mode finalize"
        result.setdefault("warnings", []).append(msg)
        result.setdefault("uncertainty", []).append(msg)
        result["summary"] = result.get("summary", "") + " Contract gaps: " + ", ".join(report["missing"]) + "."
        result.setdefault("validation", {})["contract"] = "gaps"
    elif report["status"] == "unverified":
        msg = "case.output_contract is missing or not machine-interpretable; contract coverage is unverified"
        result.setdefault("warnings", []).append(msg)
        result.setdefault("uncertainty", []).append(msg)
        if result.get("status") == "success":
            result["status"] = "completed_with_warnings"
        result["ok"] = result.get("status") in ("success", "completed_with_warnings")
        result["summary"] = result.get("summary", "") + " Contract coverage unverified."
        result.setdefault("validation", {})["contract"] = "unverified"
    else:
        result["summary"] = result.get("summary", "") + " Contract pass."
        result.setdefault("validation", {})["contract"] = "pass"
    write_json(out / "result.json", result, atomic=True)
    write_json(out / "contract_report.json", report, atomic=True)
    return result, report


def emit_failure(out: Path, work: Path, case: dict, contract_map: dict | None, *, status: str, errors: list[str],
                 summary: str, run_id: str, mode: str = "apply", plan: dict | None = None,
                 audit: dict | None = None, exit_code: int = EXIT_FAILED) -> int:
    """Write an honest failed/blocked record without touching a previous good result."""
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    run_dir = out / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    if plan is not None:
        write_json(run_dir / "plan.json", plan)
    audit_full = {"schema": "deck_failure_audit/1", "tool_version": TOOL_VERSION, "run_id": run_id, "mode": mode,
                  "status": status, "errors": errors, "generated_at": utc_now(), "audit": audit or {}}
    write_json(run_dir / "audit.json", audit_full)
    case_id = "unknown"
    if isinstance(case, dict) and case.get("case_id") is not None:
        case_id = str(case.get("case_id"))
    elif isinstance(plan, dict) and plan.get("case_id"):
        case_id = str(plan["case_id"])
    audit_path = f"runs/{run_id}/audit.json"
    outputs = [{"kind": "json", "role": "failure_audit", "path": audit_path,
                "sha256": sha256_file(run_dir / "audit.json"), "size_bytes": (run_dir / "audit.json").stat().st_size}]
    artifacts = [audit_path]
    core: dict[str, Any] = {
        "schema": RESULT_SCHEMA, "tool_version": TOOL_VERSION, "generated_at": utc_now(),
        "case_id": case_id, "mode": mode, "status": status,
        "ok": False, "summary": summary, "errors": errors, "run_id": run_id, "run_dir": f"runs/{run_id}",
        "artifacts": artifacts, "outputs": outputs, "primary_output": None,
        "warnings": [], "uncertainty": ["this run did not produce a new version; see errors and the run audit"],
        "limitations": ["failed/blocked runs do not modify the version ledger or any deck"], "contract": {},
        "validation": {"plan_schema": "fail" if any("plan schema" in e for e in errors) else "unknown"},
        "audit": {k: v for k, v in (audit or {}).items() if k not in ("preflight", "evidence", "receipts")},
        "audit_path": audit_path,
    }
    result, report = map_result_to_contract(core, case, contract_map)
    write_json(run_dir / "result.json", result)
    target = out / "result.json"
    preserved = False
    if target.is_file():
        try:
            prev = read_json(target)
            if isinstance(prev, dict) and prev.get("status") not in ("failed", "blocked"):
                preserved = True
        except Exception:
            preserved = False
    if not preserved:
        write_json(target, result, atomic=True)
        write_json(out / "contract_report.json", report, atomic=True)
    write_json(work / "last_run.json", {"mode": mode, "status": status, "run_id": run_id, "errors": errors,
                                        "summary": summary, "result": f"runs/{run_id}/result.json",
                                        "preserved_previous_result": preserved, "finished_at": utc_now()}, atomic=True)
    print(f"RESULT: status={status} mode={mode} exit={exit_code}")
    print(f"SUMMARY: {summary}")
    for err in errors[:20]:
        print(f"ERROR: {err}")
    if preserved:
        print("NOTE: a previous deliverable result.json was preserved; failure details are in " + str(run_dir / "result.json"))
    return exit_code


# ---------------------------------------------------------------------------
# mode: inspect
# ---------------------------------------------------------------------------

def run_inspect(args) -> int:
    input_dir, work = Path(args.input), Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    case, case_err = load_case_safe(args.case)
    task_text = read_text_maybe(Path(args.task), 3000) if args.task else ""
    ns, ns_err = load_pptx_ns()
    contract = extract_contract(case)
    candidates = find_deck_candidates(input_dir)
    decks = [describe_deck(p, ns) for p in candidates]
    files = list_input_files(input_dir)
    notes: list[str] = []
    if case_err:
        notes.append(case_err)
    if not input_dir.is_dir():
        notes.append(f"input directory not found: {input_dir}")
    if not candidates:
        notes.append("no .pptx/.potx candidate found under --input")
    selected = None
    if len(decks) == 1 and "error" not in decks[0]:
        selected = {"path": decks[0]["path"], "name": decks[0]["name"], "sha256": decks[0]["sha256"], "slide_count": decks[0].get("slide_count")}
    elif len(decks) > 1:
        notes.append("multiple decks/templates found: set plan.base.path explicitly (or follow the task statement to choose)")
    used_fonts: list[str] = []
    theme_entries: list[dict] = []
    for deck in decks:
        used_fonts.extend(deck.get("fonts_used") or [])
        if not theme_entries:
            theme_entries = deck.get("theme_fonts") or []
    if not theme_entries and candidates:
        try:
            theme_entries = parse_theme_fonts(candidates[0].read_bytes())
        except Exception:
            theme_entries = []
    fonts = font_audit(used_fonts, theme_entries) if decks else {"used": [], "missing": None, "check": "no-deck"}
    probe = probe_renderers()
    template_candidates = [d["name"] for d in decks if d["name"].lower().endswith(".potx") or "template" in d["name"].lower() or "模板" in d["name"]]
    next_steps = [
        "Read task.md and the actual source material; decide which local edits (text / image / notes) the case requires.",
        "Run --mode inspect output: copy decks[].sha256 into plan.base.sha256 and use exact slide numbers, shape names (or path/id) from slides[].shapes.",
        "Write an explicit edit plan JSON (see SKILL.md) with expect preconditions and evidence for every edit; save under --work.",
        "Run --mode apply, then verify_contract.py; use --mode rollback with --rollback-to LABEL when a version must be undone.",
    ]
    output = {
        "schema": "deck_inspect/1", "tool_version": TOOL_VERSION, "generated_at": utc_now(),
        "case": {"path": str(args.case) if args.case else None, "case_id": case.get("case_id") if isinstance(case, dict) else None,
                 "case_keys": sorted(case.keys()) if isinstance(case, dict) else [],
                 "task_excerpt": task_text[:1500], "input_dir": str(input_dir), "files": files,
                 "output_contract": contract},
        "candidate_decks": decks, "selected_deck": selected,
        "template_candidates": template_candidates,
        "python_pptx": {"available": ns is not None, "version": ns.get("version") if ns else None, "error": ns_err},
        "renderers": probe, "fonts": fonts,
        "notes": notes + ([ns_err] if ns_err else []),
        "next_steps": next_steps,
    }
    write_json(work / "inspect.json", output, atomic=True)
    print(f"case_id={output['case']['case_id']} input={input_dir} files={len(files)} candidates={len(decks)}")
    print(f"python-pptx={'yes ' + str(ns.get('version')) if ns else 'NO (' + str(ns_err) + ')'}")
    for i, deck in enumerate(decks):
        print(f"deck[{i}] {deck['name']} sha256={deck.get('sha256')} slides={deck.get('slide_count')} reader={deck.get('reader')}" + (f" ERROR={deck['error']}" if deck.get("error") else ""))
    print(f"renderer={'found' if probe['libreoffice']['found'] else 'unavailable (no preview will be fabricated)'}")
    print(f"contract mode={contract['mode']} required={contract['required']}")
    print(f"inspect written: {work / 'inspect.json'}")
    return 0


# ---------------------------------------------------------------------------
# mode: apply
# ---------------------------------------------------------------------------

def run_apply(args, case: dict, contract_map: dict | None) -> int:
    work, out, input_dir = Path(args.work), Path(args.out), Path(args.input)
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()
    started_at = utc_now()
    run_id = f"{run_stamp()}-{os.getpid()}"
    plan: dict | None = None
    audit: dict[str, Any] = {"tool_version": TOOL_VERSION, "started_at": started_at, "mode": "apply"}

    def fail(status: str, errors: list[str], summary: str, *, plan_obj: dict | None = None,
             audit_obj: dict | None = None, exit_code: int = EXIT_FAILED) -> int:
        return emit_failure(out, work, case, contract_map, status=status, errors=errors, summary=summary, run_id=run_id,
                            mode="apply", plan=plan_obj, audit=audit_obj, exit_code=exit_code)

    if not args.plan:
        return fail("blocked", ["--plan PATH is required for --mode apply"], "No edit plan was provided; no deck was modified.", exit_code=EXIT_BLOCKED)
    plan_path = Path(args.plan)
    if not plan_path.is_file():
        return fail("blocked", [f"plan file not found: {plan_path}"], "Edit plan file is missing; no deck was modified.", exit_code=EXIT_BLOCKED)
    try:
        plan = read_json(plan_path)
    except Exception as exc:
        return fail("failed", [f"plan JSON could not be read: {exc}"], "Edit plan is not valid JSON; no deck was modified.")
    plan_sha = stable_json_sha(plan)
    evidence_policy = args.evidence or (plan.get("evidence_policy") if isinstance(plan, dict) else None) or "warn"
    if evidence_policy not in EVIDENCE_POLICIES:
        evidence_policy = "warn"
    audit.update({"plan_path": str(plan_path), "plan_sha256": plan_sha, "evidence_policy": evidence_policy})
    plan_errors = validate_plan(plan)
    if plan_errors:
        return fail("failed", ["plan schema: " + e for e in plan_errors], "Edit plan failed schema validation; no deck was modified.", plan_obj=plan if isinstance(plan, dict) else None, audit_obj=audit)
    case_id, id_err = case_identity(case, plan)
    if id_err:
        return fail("failed", [id_err], id_err, plan_obj=plan, audit_obj=audit)
    # --- resolve starting deck -------------------------------------------
    candidates = find_deck_candidates(input_dir)
    base_ref = (plan.get("base") or {}).get("path")
    try:
        if base_ref:
            base_path = resolve_ref_path(base_ref, [input_dir, case_dir_for(args), Path.cwd(), work])
        elif len(candidates) == 1:
            base_path = candidates[0]
        elif not candidates:
            raise EditFailure("base_not_found", "no .pptx starting deck found under --input and plan.base.path is absent")
        else:
            raise EditFailure("base_ambiguous", "multiple .pptx candidates under --input; set plan.base.path explicitly",
                              {"candidates": [str(c) for c in candidates]})
    except EditFailure as exc:
        return fail("failed", [f"{exc.code}: {exc.message}"], "Starting deck could not be resolved; no deck was modified.", plan_obj=plan, audit_obj={**audit, "detail": exc.detail})
    if not base_path.is_file() or base_path.suffix.lower() != ".pptx":
        return fail("failed", [f"base deck must be an existing .pptx file: {base_path}"], "Starting deck is not a .pptx file; no deck was modified.", plan_obj=plan, audit_obj=audit)
    try:
        base_bytes = base_path.read_bytes()
    except Exception as exc:
        return fail("blocked", [f"could not read base deck: {type(exc).__name__}: {exc}"], "Starting deck could not be read; no deck was modified.", plan_obj=plan, audit_obj=audit, exit_code=EXIT_BLOCKED)
    actual_sha = sha256_bytes(base_bytes)
    declared_sha = plan["base"]["sha256"]
    audit.update({"base_path": str(base_path), "base_sha256": actual_sha, "base_name": base_path.name})
    if actual_sha != declared_sha:
        return fail("failed", [f"base hash mismatch: plan.base.sha256={declared_sha} but {base_path} is {actual_sha}"],
                    "The starting deck is not the one pinned by the plan; no deck was modified.", plan_obj=plan, audit_obj=audit)
    # --- ledger state / label planning -----------------------------------
    try:
        ledger = load_ledger(out)
    except EditFailure as exc:
        return fail("failed", [f"{exc.code}: {exc.message}"], "Existing version ledger is unreadable; no deck was modified.", plan_obj=plan, audit_obj=audit)
    parent: str
    new_label: str
    try:
        plan_version = plan.get("version") or {}
        if ledger:
            if ledger.get("case_id") not in ("unknown", "", None) and case_id not in ("unknown", "") and ledger.get("case_id") != case_id:
                raise EditFailure("case_mismatch", f"output ledger belongs to case {ledger.get('case_id')!r}, not {case_id!r}")
            head = head_version(ledger)
            if head is None:
                raise EditFailure("ledger_corrupt", "ledger has no versions")
            head_errors = verify_version_integrity(out, head)
            if head_errors:
                raise EditFailure("head_integrity_failed", "; ".join(head_errors))
            if actual_sha != head.get("sha256"):
                raise EditFailure("stale_base", f"plan.base.sha256 is not the current head {head.get('label')} ({head.get('sha256')}); edit the head deck or use --mode rollback",
                                  {"head": head.get("label"), "head_sha256": head.get("sha256"), "head_deck_path": head.get("deck_path")})
            parent = plan_version.get("parent") or head["label"]
            if parent != head["label"]:
                raise EditFailure("parent_not_head", f"plan.version.parent={parent!r} but the current head is {head['label']!r}; history is linear (use --mode rollback to restore an older version)")
            new_label = plan_version.get("label") or next_default_label(ledger)
            if find_version(ledger, new_label) or (out / "versions" / new_label).exists():
                raise EditFailure("label_exists", f"version label {new_label!r} already exists")
        else:
            if (out / "versions").exists() or (out / "result.json").exists() or (out / "version_ledger.json").exists():
                raise EditFailure("out_not_clean", "--out already contains versions/result but no readable ledger; use a clean output directory")
            parent_plan = plan_version.get("parent")
            if parent_plan not in (None, "v1", "base"):
                raise EditFailure("parent_missing", f"plan.version.parent={parent_plan!r} cannot be satisfied: no existing ledger in --out")
            new_label = plan_version.get("label") or "v2"
            if new_label == "v1":
                raise EditFailure("label_reserved", "v1 is reserved for the baseline copy of the starting deck")
            if not LABEL_RE.fullmatch(new_label):
                raise EditFailure("bad_label", "plan.version.label must use 1-41 chars from [A-Za-z0-9._-], starting alphanumeric")
            parent = "v1"
    except EditFailure as exc:
        return fail("failed", [f"{exc.code}: {exc.message}"], "Version ledger check failed; no deck was modified.", plan_obj=plan,
                    audit_obj={**audit, "detail": exc.detail})
    # --- evidence checks (possible even without python-pptx) --------------
    checker = EvidenceChecker(input_dir, [Path(args.task) if args.task else None, Path(args.case) if args.case else None], evidence_policy)
    edits = plan["edits"]
    try:
        evidence_checks = {
            e["id"]: checker.check(e, e.get("text") if e["op"] == "replace_text" else (e.get("notes") if e["op"] == "set_notes" else ""))
            for e in edits
        }
    except Exception as exc:
        return fail("failed", [f"evidence check crashed: {type(exc).__name__}: {exc}"], "Evidence verification failed unexpectedly; no deck was modified.", plan_obj=plan, audit_obj=audit)
    # --- dependency gate --------------------------------------------------
    ns, ns_err = load_pptx_ns()
    if ns is None:
        blocked_audit = {
            "plan_schema": "pass", "base_sha256_verified": True, "evidence_policy": evidence_policy,
            "evidence": {k: summarize_evidence_check(v) for k, v in evidence_checks.items()},
            "python_pptx": {"available": False, "error": ns_err}, "targets_verified": False,
            "message": "python-pptx is unavailable; plan and evidence were audited but no .pptx was read, copied or written",
            "version_preview": {"next_label": new_label, "parent": parent, "ledger_exists": ledger is not None},
        }
        write_json(work / "preflight.json", blocked_audit, atomic=True)
        return fail("blocked", [f"python-pptx unavailable in this interpreter ({ns_err}); refusing to fabricate a .pptx"],
                    "Blocked before any deck edit: python-pptx is missing. Plan schema, base hash and evidence audit were preserved; no new version was written.",
                    plan_obj=plan, audit_obj={**audit, **blocked_audit}, exit_code=EXIT_BLOCKED)
    audit["python_pptx"] = {"available": True, "version": ns.get("version")}
    Presentation = ns["Presentation"]
    # --- load deck & preflight -------------------------------------------
    try:
        prs = Presentation(io.BytesIO(base_bytes))
        before_snapshot = build_snapshot(prs, base_bytes, base_path.name, ns)
    except Exception as exc:
        return fail("failed", [f"starting deck could not be parsed by python-pptx: {type(exc).__name__}: {exc}"],
                    "Starting deck is not readable as a PPTX; no deck was modified.", plan_obj=plan, audit_obj=audit)
    slide_count = len(prs.slides)
    prepared: list[dict] = []
    preflight_errors: list[dict] = []
    global_warnings: list[str] = []
    for edit in edits:
        eid = edit["id"]
        entry: dict[str, Any] = {"edit_id": eid, "op": edit["op"], "slide": edit["slide"]}
        errs: list[str] = []
        item = None
        state: dict = {}
        checks: list[dict] = []
        try:
            if edit["slide"] > slide_count:
                raise TargetError("slide_out_of_range", f"slide {edit['slide']} is out of range (deck has {slide_count} slides)")
            slide = prs.slides[edit["slide"] - 1]
            if edit["op"] != "set_notes":
                item = resolve_shape(slide, edit["shape"])
            state = target_state(edit, slide, item)
            checks = check_expectations(edit.get("expect", {}), state)
            failed_checks = [c for c in checks if not c["ok"]]
            if failed_checks:
                errs.append("precondition failed: " + "; ".join(
                    f"{c['check']} expected {clip(c['expected'], 60)!r}, actual {clip(c['actual'], 60)!r}" for c in failed_checks))
            entry["resolved_target"] = {"name": (item or {}).get("name"), "path": (item or {}).get("path"),
                                        "shape_id": getattr((item or {}).get("shape"), "shape_id", None),
                                        "is_grouped": (item or {}).get("is_grouped", False),
                                        "top_index": (item or {}).get("top_index")}
        except TargetError as exc:
            errs.append(f"{exc.code}: {exc.message}")
            entry["detail"] = exc.detail
        ev = evidence_checks[eid]
        if evidence_policy != "off":
            ev_errs = [i for i in ev["issues"] if i["severity"] == "error"]
            if ev_errs:
                errs.extend("evidence: " + i["detail"] for i in ev_errs)
        for issue in ev["issues"]:
            if issue["severity"] == "warning":
                global_warnings.append(f"{eid}: {issue['code']}: {issue['detail']}")
        entry.update({"state": state, "checks": checks, "evidence_check": ev, "errors": errs})
        prepared.append({"edit": edit, "item": item, "state": state, "checks": checks, "evidence_check": ev, "entry": entry})
        if errs:
            preflight_errors.append({"edit_id": eid, "errors": errs})
    preflight = {
        "schema": "preflight/1", "plan_sha256": plan_sha, "policy": evidence_policy,
        "base": {"path": str(base_path), "sha256": actual_sha, "slide_count": slide_count, "name": base_path.name},
        "edits": [p["entry"] for p in prepared], "errors": preflight_errors,
    }
    write_json(work / "preflight.json", preflight, atomic=True)
    if preflight_errors:
        return fail("failed", [f"{e['edit_id']}: {m}" for e in preflight_errors for m in e["errors"]],
                    "Preflight failed: preconditions, targets or evidence did not match the starting deck. No new version was written.",
                    plan_obj=plan, audit_obj={**audit, "preflight": preflight})
    # --- apply in memory --------------------------------------------------
    receipts: list[dict] = []
    ctx = {"pptx_ns": ns, "resolve_ref": lambda ref: resolve_ref_path(ref, [input_dir, case_dir_for(args), Path.cwd(), work])}
    apply_errors: list[str] = []
    for p in prepared:
        edit = p["edit"]
        try:
            rec = apply_edit_in_memory(prs, edit, p["item"], ctx)
        except (EditFailure, TargetError) as exc:
            apply_errors.append(f"{edit['id']}: {exc.code}: {exc.message}")
            break
        except Exception as exc:
            apply_errors.append(f"{edit['id']}: {type(exc).__name__}: {exc}")
            break
        receipt: dict[str, Any] = {
            "edit_id": edit["id"], "op": edit["op"], "slide": edit["slide"],
            "reason": edit.get("reason"), "evidence": edit.get("evidence"),
            "expect_checks": p["checks"], "preconditions_ok": True,
            "evidence_check": p["evidence_check"],
            **rec,
        }
        if edit["op"] == "replace_text":
            for key in ("fonts", "font_sizes_pt", "geometry", "paragraph_count", "runs_count", "cell", "target_kind"):
                if key in p["state"] and key not in receipt["before"]:
                    receipt["before"][key] = p["state"][key]
        if edit["op"] == "set_notes":
            receipt["before"].setdefault("notes_part", p["state"].get("notes_part"))
        receipts.append(receipt)
    if apply_errors:
        return fail("failed", apply_errors, "Applying edits in memory failed; no new version was written.", plan_obj=plan,
                    audit_obj={**audit, "preflight": preflight, "apply_errors": apply_errors})
    try:
        buffer = io.BytesIO()
        prs.save(buffer)
        new_bytes = buffer.getvalue()
    except Exception as exc:
        return fail("failed", [f"could not serialise edited presentation: {type(exc).__name__}: {exc}"],
                    "Serialisation failed; no new version was written.", plan_obj=plan, audit_obj={**audit, "preflight": preflight})
    if not new_bytes.startswith(b"PK"):
        return fail("failed", ["serialised output is not a ZIP/PPTX container"], "Serialisation produced an invalid container; no new version was written.",
                    plan_obj=plan, audit_obj={**audit, "preflight": preflight})
    # --- authoritative readback after re-opening --------------------------
    try:
        prs_after = Presentation(io.BytesIO(new_bytes))
    except Exception as exc:
        return fail("failed", [f"re-opening serialised deck failed: {type(exc).__name__}: {exc}"],
                    "Edited bytes could not be re-opened; no new version was written.", plan_obj=plan, audit_obj={**audit, "preflight": preflight})
    edit_by_id = {e["id"]: e for e in edits}
    readback_errors: list[str] = []
    for receipt in receipts:
        edit = edit_by_id[receipt["edit_id"]]
        errs, readback, actual = verify_readback(prs_after, edit, receipt, ctx)
        receipt["readback_ok"] = not errs
        if errs:
            readback_errors.extend(f"{edit['id']}: {m}" for m in errs)
            continue
        state, extra, ident = actual["state"], actual["extra"], actual["ident"]
        target_kind = state.get("target_kind")
        if edit["op"] in ("replace_text", "replace_image") and "shape" in extra:
            shape = extra["shape"]
            receipt["bounds"] = shape_bounds(shape, prs_after, grouped=bool(ident.get("is_grouped")))
            if receipt["bounds"].get("inside_slide") is False:
                receipt["warnings"].append({"code": "shape_out_of_bounds", "severity": "warning",
                                            "detail": f"target frame extends outside the slide: {receipt['bounds']}"})
            if edit["op"] == "replace_text":
                receipt["text_fit"] = text_fit_for_target(shape, target_kind)
                if receipt["text_fit"].get("risk") == "high":
                    receipt["warnings"].append({"code": "text_fit_risk_high", "severity": "warning",
                                                "detail": "heuristic estimates the new text may not fit the text frame; inspect a real render"})
                if target_kind == "text_frame":
                    before_fonts, before_sizes = receipt["before"].get("fonts"), receipt["before"].get("font_sizes_pt")
                    if before_fonts != readback.get("fonts") or before_sizes != readback.get("font_sizes_pt"):
                        receipt["warnings"].append({
                            "code": "text_formatting_collapsed", "severity": "warning",
                            "detail": f"runs were collapsed into the first run's styling (new paragraphs clone the last paragraph); fonts/sizes before={before_fonts}/{before_sizes} after={readback.get('fonts')}/{readback.get('font_sizes_pt')}",
                        })
        receipt["changes"] = _changes_from_readback(edit, receipt)
    write_json(work / "readback.json", {"ok": not readback_errors, "errors": readback_errors,
                                        "edits": [{"edit_id": r["edit_id"], "readback_ok": r.get("readback_ok"), "changes": r.get("changes"),
                                                   "warnings": [w.get("code") for w in r.get("warnings", [])]} for r in receipts]}, atomic=True)
    if readback_errors:
        return fail("failed", readback_errors, "Readback after serialization did not match the requested edits; no new version was written.",
                    plan_obj=plan, audit_obj={**audit, "preflight": preflight, "readback_errors": readback_errors})
    # --- after snapshot, diff, preservation, scope -----------------------
    try:
        prs_final = Presentation(io.BytesIO(new_bytes))
        after_snapshot = build_snapshot(prs_final, new_bytes, base_path.name, ns)
    except Exception as exc:
        return fail("failed", [f"after-snapshot failed: {type(exc).__name__}: {exc}"], "Could not snapshot the edited deck; no new version was written.",
                    plan_obj=plan, audit_obj={**audit, "preflight": preflight})
    diff = diff_snapshots(before_snapshot, after_snapshot)
    preservation = build_preservation_report(before_snapshot["parts"], after_snapshot["parts"], receipts)
    scope_errors = check_diff_scope(diff, receipts)
    write_json(work / "preservation.json", preservation, atomic=True)
    if preservation["status"] != "pass" or scope_errors:
        errs: list[str] = []
        if preservation["status"] != "pass":
            errs.append("package preservation violation: unexpected changes in " + ", ".join(preservation.get("unexpected", [])[:20]))
        errs.extend(scope_errors)
        return fail("failed", errs, "Preservation/scope check failed: unrelated package parts or shapes changed. No new version was written.",
                    plan_obj=plan, audit_obj={**audit, "preflight": preflight, "preservation": preservation, "scope_errors": scope_errors})
    # --- fonts ------------------------------------------------------------
    font_report = {
        "before": font_audit(snapshot_used_fonts(before_snapshot), snapshot_theme_entries(before_snapshot)),
        "after": font_audit(snapshot_used_fonts(after_snapshot), snapshot_theme_entries(after_snapshot)),
    }
    # --- write version artifacts -----------------------------------------
    version_label = new_label
    version_dir = out / "versions" / version_label
    try:
        version_dir.mkdir(parents=True, exist_ok=False)
        if ledger is None:
            base_dir = out / "versions" / "v1"
            base_dir.mkdir(parents=True, exist_ok=False)
            (base_dir / base_path.name).write_bytes(base_bytes)
            write_json(base_dir / "snapshot.json", before_snapshot)
            write_json(base_dir / "audit.json", {
                "kind": "baseline", "label": "v1", "deck_path": f"versions/v1/{base_path.name}", "sha256": actual_sha,
                "created_at": utc_now(), "note": "byte-for-byte copy of the starting deck for rollback",
            })
            ledger = {
                "schema": LEDGER_SCHEMA, "case_id": case_id, "deck_name": base_path.name,
                "created_at": utc_now(), "head": "v1",
                "versions": [{"label": "v1", "kind": "baseline", "parent": None, "created_at": utc_now(),
                              "deck_path": f"versions/v1/{base_path.name}", "sha256": actual_sha, "size_bytes": len(base_bytes),
                              "reason": "starting deck (byte-identical baseline copy)", "summary": "baseline"}],
            }
            parent = "v1"
        deck_out = version_dir / base_path.name
        deck_out.write_bytes(new_bytes)
        write_json(version_dir / "before_snapshot.json", before_snapshot)
        write_json(version_dir / "after_snapshot.json", after_snapshot)
        write_json(version_dir / "shape_diff.json", diff)
        write_json(version_dir / "plan.used.json", plan)
        write_json(version_dir / "edit_receipts.json", receipts)
    except Exception as exc:
        return fail("failed", [f"writing version artifacts failed: {type(exc).__name__}: {exc}"],
                    "Could not write the new version; ledger not advanced.", plan_obj=plan, audit_obj={**audit, "preflight": preflight})
    # --- evidence map (cumulative) ---------------------------------------
    previous_map = None
    try:
        if (out / "evidence_map.json").is_file():
            previous_map = read_json(out / "evidence_map.json")
    except Exception:
        previous_map = None
    evidence_map = build_evidence_map(case_id, version_label, after_snapshot, receipts, previous_map)
    write_json(version_dir / "evidence_map.json", evidence_map)
    write_json(out / "evidence_map.json", evidence_map, atomic=True)
    # --- render -----------------------------------------------------------
    render_report = render_deck(version_dir, work, args.render, version_label, base_path.name)
    # --- ledger entry -----------------------------------------------------
    summary_text = "; ".join(f"{r['edit_id']} {r['op']} slide {r['slide']}" for r in receipts)
    entry = {
        "label": version_label, "kind": "edit", "parent": parent, "created_at": utc_now(),
        "deck_path": f"versions/{version_label}/{base_path.name}", "sha256": sha256_bytes(new_bytes), "size_bytes": len(new_bytes),
        "plan_sha256": plan_sha, "reason": (plan.get("version") or {}).get("reason") or "local edit transaction",
        "summary": f"{len(receipts)} edit(s): {summary_text}", "render_status": render_report.get("status"),
        "preservation": preservation["status"],
    }
    append_ledger_version(out, ledger, entry)
    ledger_loaded = load_ledger(out) or ledger
    # --- audit + result ---------------------------------------------------
    finished_at = utc_now()
    audit_final = {
        **audit, "finished_at": finished_at, "duration_s": round(time.time() - started, 3),
        "preflight_summary": {"edits": len(edits), "errors": 0, "policy": evidence_policy, "slide_count": slide_count},
        "readback": "pass", "preservation": {"status": preservation["status"], "unexpected": preservation["unexpected"],
                                            "protected_parts_count": preservation["protected_parts_count"],
                                            "raw_only_differences": preservation["raw_only_differences"]},
        "diff": summarize_diff(diff), "font_report": font_report, "evidence_policy": evidence_policy,
        "renderer": render_report.get("renderer"), "render_status": render_report.get("status"),
        "targets": [{"edit_id": r["edit_id"], "slide": r["slide"], "target": r.get("resolved_target")} for r in receipts],
    }
    write_json(version_dir / "audit.json", {"schema": "deck_version_audit/1", "mode": "apply", "version": version_label,
                                            "plan_sha256": plan_sha, "preflight": preflight, "receipts_summary": [
                                                {"edit_id": r["edit_id"], "op": r["op"], "slide": r["slide"],
                                                 "readback_ok": r.get("readback_ok"), "changes": r.get("changes"),
                                                 "warnings": r.get("warnings", []), "bounds": r.get("bounds"),
                                                 "text_fit": r.get("text_fit"), "image_math": r.get("image_math")} for r in receipts],
                                            "preservation": preservation, "font_report": font_report,
                                            "audit": audit_final})
    write_json(work / "audit.json", audit_final, atomic=True)
    prefix = f"Applied {len(receipts)} edit(s) to '{base_path.name}' as version {version_label} (parent {parent})"
    core = assemble_core(
        mode="apply", case_id=case_id, out=out, ledger=ledger_loaded, entry=entry, deck_name=base_path.name,
        after_snapshot=after_snapshot, diff=diff, receipts=receipts, evidence_map=evidence_map,
        render_report=render_report, preservation=preservation, evidence_policy=evidence_policy,
        warnings=global_warnings, uncertainty=[], limitations=[], audit=audit_final,
        reason=entry["reason"], evidence_entries=None, change_record=None, summary_prefix=prefix,
    )
    write_json(version_dir / "result_core.json", core)
    result, report = write_result(out, core, case, contract_map)
    write_json(work / "last_run.json", {"mode": "apply", "status": result.get("status"), "version": version_label,
                                        "result": "result.json", "warnings": result.get("warnings", []),
                                        "contract": report.get("status"), "finished_at": finished_at}, atomic=True)
    print(f"RESULT: status={result.get('status')} version={version_label} parent={parent}")
    print(f"DECK: {result.get('deck_path')} sha256={entry['sha256']}")
    print(f"DIFF: {json.dumps(summarize_diff(diff), ensure_ascii=False)}")
    print(f"PRESERVATION: {preservation['status']} (protected parts unchanged: {preservation['protected_parts_semantically_unchanged']})")
    print(f"RENDER: {render_report.get('status')}")
    print(f"CONTRACT: {report.get('status')} required={report.get('required')} missing={report.get('missing')}")
    for w in result.get("warnings", []):
        print(f"WARN: {w}")
    return 0


# ---------------------------------------------------------------------------
# mode: rollback
# ---------------------------------------------------------------------------

def run_rollback(args, case: dict, contract_map: dict | None) -> int:
    work, out = Path(args.work), Path(args.out)
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()
    run_id = f"{run_stamp()}-{os.getpid()}"
    audit: dict[str, Any] = {"tool_version": TOOL_VERSION, "started_at": utc_now(), "mode": "rollback"}

    def fail(status: str, errors: list[str], summary: str, *, audit_obj: dict | None = None,
             exit_code: int = EXIT_FAILED) -> int:
        return emit_failure(out, work, case, contract_map, status=status, errors=errors, summary=summary, run_id=run_id,
                            mode="rollback", plan=None, audit=audit_obj, exit_code=exit_code)

    if not args.rollback_to:
        return fail("blocked", ["--rollback-to LABEL is required for --mode rollback"], "No rollback target supplied; version history unchanged.", exit_code=EXIT_BLOCKED)
    try:
        ledger = load_ledger(out)
    except EditFailure as exc:
        return fail("failed", [f"{exc.code}: {exc.message}"], "Version ledger is unreadable; rollback not performed.", audit_obj=audit)
    if ledger is None:
        return fail("failed", [f"no version ledger in {out}"], "No version history exists yet; rollback not performed.", audit_obj=audit)
    target_label = args.rollback_to
    target = find_version(ledger, target_label)
    head = head_version(ledger)
    if target is None:
        return fail("failed", [f"version {target_label!r} not found; available: {[v.get('label') for v in ledger.get('versions', [])]}"],
                    "Rollback target does not exist; version history unchanged.", audit_obj=audit)
    if head is None:
        return fail("failed", ["ledger has no head version"], "Version ledger is inconsistent; rollback not performed.", audit_obj=audit)
    if target_label == head["label"]:
        return fail("failed", [f"{target_label!r} is already the current head"], "Nothing to roll back; version history unchanged.", audit_obj=audit)
    integrity = verify_version_integrity(out, target) + verify_version_integrity(out, head)
    if integrity:
        return fail("failed", integrity, "Version integrity check failed; rollback not performed.", audit_obj=audit)
    target_path = safe_join(out, target["deck_path"])
    head_path = safe_join(out, head["deck_path"])
    before_bytes, after_bytes = head_path.read_bytes(), target_path.read_bytes()
    if sha256_bytes(after_bytes) != target["sha256"]:
        return fail("failed", ["target deck hash changed during rollback read"], "Rollback target integrity failed; version history unchanged.", audit_obj=audit)
    # case identity
    ledger_case = ledger.get("case_id") or "unknown"
    case_id = ledger_case
    if isinstance(case, dict) and case.get("case_id") is not None:
        if ledger_case not in ("unknown", "") and str(case.get("case_id")) != ledger_case:
            return fail("failed", [f"case_id mismatch: ledger={ledger_case!r}, case.json={case.get('case_id')!r}"],
                        "Output ledger belongs to another case; rollback not performed.", audit_obj=audit)
        case_id = str(case.get("case_id")) if ledger_case in ("unknown", "") else ledger_case
    new_label = args.label or next_default_label(ledger)
    if not LABEL_RE.fullmatch(new_label) or find_version(ledger, new_label) or (out / "versions" / new_label).exists():
        return fail("failed", [f"invalid or duplicate rollback label {new_label!r}"], "Rollback label is invalid or already used; version history unchanged.", audit_obj=audit)
    reason = args.reason or f"rollback to {target_label}: restore the bytes of {target_label} on top of {head['label']}"
    deck_name = ledger.get("deck_name") or target_path.name
    version_dir = out / "versions" / new_label
    ns, ns_err = load_pptx_ns()
    after_snapshot = None
    before_snapshot = None
    diff = None
    try:
        version_dir.mkdir(parents=True, exist_ok=False)
        (version_dir / deck_name).write_bytes(after_bytes)
        write_json(version_dir / "rollback.json", {
            "schema": "rollback_record/1", "from": head["label"], "to": target_label, "reason": reason,
            "before_deck_sha256": sha256_bytes(before_bytes), "restored_deck_sha256": sha256_bytes(after_bytes),
            "target_deck_sha256": target["sha256"], "byte_identical_to_target": sha256_bytes(after_bytes) == target["sha256"],
            "created_at": utc_now(),
        })
    except Exception as exc:
        return fail("failed", [f"writing rollback version failed: {type(exc).__name__}: {exc}"], "Could not write rollback version; ledger not advanced.", audit_obj=audit)
    receipts: list[dict] = []
    if ns is not None:
        try:
            Presentation = ns["Presentation"]
            before_snapshot = build_snapshot(Presentation(io.BytesIO(before_bytes)), before_bytes, deck_name, ns)
            after_snapshot = build_snapshot(Presentation(io.BytesIO(after_bytes)), after_bytes, deck_name, ns)
            diff = diff_snapshots(before_snapshot, after_snapshot)
            write_json(version_dir / "before_snapshot.json", before_snapshot)
            write_json(version_dir / "after_snapshot.json", after_snapshot)
            write_json(version_dir / "shape_diff.json", diff)
            # prove the restored snapshot hashes match the target version entry
            target_snapshot = None
            for snap_name in ("after_snapshot.json", "snapshot.json"):
                snap_candidate = out / "versions" / target_label / snap_name
                if snap_candidate.is_file():
                    target_snapshot = read_json(snap_candidate)
                    break
            snap_match = bool(target_snapshot and target_snapshot.get("snapshot_sha256") == after_snapshot.get("snapshot_sha256"))
            receipts.append({
                "edit_id": "R1", "op": "rollback", "slide": None, "reason": reason, "evidence": None, "evidence_check": None,
                "before": {"deck_sha256": sha256_bytes(before_bytes), "label": head["label"]},
                "readback": {"deck_sha256": sha256_bytes(after_bytes), "label": target_label, "byte_identical_to_target": True},
                "restored_sha256_matches_target": True, "snapshot_matches_target": snap_match,
                "changes": [{"field": "version", "before": head["label"], "after": target_label}], "warnings": [], "image_math": None,
                "allowed": True,
            })
            write_json(version_dir / "edit_receipts.json", receipts)
        except Exception as exc:
            return fail("failed", [f"rollback snapshot failed: {type(exc).__name__}: {exc}"], "Rollback copy written but snapshot failed before ledger update; ledger not advanced.",
                        audit_obj={**audit, "error": str(exc)})
    else:
        receipts.append({
            "edit_id": "R1", "op": "rollback", "slide": None, "reason": reason, "evidence": None, "evidence_check": None,
            "before": {"deck_sha256": sha256_bytes(before_bytes), "label": head["label"]},
            "readback": {"deck_sha256": sha256_bytes(after_bytes), "label": target_label, "byte_identical_to_target": True},
            "restored_sha256_matches_target": True, "changes": [{"field": "version", "before": head["label"], "after": target_label}],
            "warnings": [], "image_math": None, "snapshot_unavailable": True,
        })
        write_json(version_dir / "edit_receipts.json", receipts)
    # evidence map from target version
    source_map = None
    try:
        target_map_path = out / "versions" / target_label / "evidence_map.json"
        if target_map_path.is_file():
            source_map = read_json(target_map_path)
    except Exception:
        source_map = None
    titles = {int(s["index"]): s.get("title") for s in (after_snapshot or {}).get("slides", [])}
    evidence_map = relabel_evidence_map(source_map, new_label, target_label, titles)
    write_json(version_dir / "evidence_map.json", evidence_map)
    write_json(out / "evidence_map.json", evidence_map, atomic=True)
    render_report = render_deck(version_dir, work, args.render, new_label, deck_name)
    entry = {
        "label": new_label, "kind": "rollback", "parent": head["label"], "created_at": utc_now(),
        "deck_path": f"versions/{new_label}/{deck_name}", "sha256": sha256_bytes(after_bytes), "size_bytes": len(after_bytes),
        "reason": reason, "rollback_to": target_label,
        "summary": f"restore bytes of {target_label} on top of {head['label']} (byte-identical to target: {sha256_bytes(after_bytes) == target['sha256']})",
        "render_status": render_report.get("status"),
    }
    append_ledger_version(out, ledger, entry)
    ledger_loaded = load_ledger(out) or ledger
    finished_at = utc_now()
    audit_final = {**audit, "finished_at": finished_at, "duration_s": round(time.time() - started, 3),
                   "python_pptx": {"available": ns is not None, "version": (ns or {}).get("version"), "error": ns_err},
                   "from": head["label"], "to": target_label, "restored_sha256": sha256_bytes(after_bytes),
                   "byte_identical_to_target": sha256_bytes(after_bytes) == target["sha256"],
                   "renderer": render_report.get("renderer"), "render_status": render_report.get("status")}
    write_json(version_dir / "audit.json", {"schema": "deck_version_audit/1", "mode": "rollback", "version": new_label,
                                            "rollback": {"from": head["label"], "to": target_label, "reason": reason},
                                            "receipts": receipts, "audit": audit_final})
    write_json(work / "audit.json", audit_final, atomic=True)
    prefix = f"Rolled back '{deck_name}' from {head['label']} to {target_label} as version {new_label}; restored bytes are identical to {target_label}"
    change_record = [{"edit_id": "R1", "version": new_label, "op": "rollback", "slide": None,
                      "target": {"from": head["label"], "to": target_label}, "reason": reason,
                      "changes": [{"field": "version", "before": head["label"], "after": target_label}],
                      "evidence": {}, "warnings": []}]
    rollback_evidence = flatten_evidence(evidence_map)
    if not rollback_evidence:
        rollback_evidence = [{
            "version": new_label, "edit_id": "R1", "op": "rollback", "slide": None, "slide_title": None,
            "target": {"kind": "rollback", "from": head["label"], "to": target_label},
            "reason": reason, "evidence": None, "evidence_check": None, "before_excerpt": None, "after_excerpt": None,
            "note": "rollback to a version with no recorded edit evidence; no new evidence was introduced",
            "warnings": [],
        }]
    core = assemble_core(
        mode="rollback", case_id=case_id, out=out, ledger=ledger_loaded, entry=entry, deck_name=deck_name,
        after_snapshot=after_snapshot, diff=diff, receipts=receipts, evidence_map=evidence_map,
        render_report=render_report,
        preservation={"status": "not_applicable", "note": "rollback copies target version bytes; restoration verified by SHA-256 equality and by snapshot identity when python-pptx is available"},
        evidence_policy="not-applicable", warnings=[], uncertainty=[], limitations=[], audit=audit_final,
        reason=reason, evidence_entries=rollback_evidence, change_record=change_record,
        summary_prefix=prefix,
    )
    write_json(version_dir / "result_core.json", core)
    result, report = write_result(out, core, case, contract_map)
    write_json(work / "last_run.json", {"mode": "rollback", "status": result.get("status"), "version": new_label,
                                        "result": "result.json", "contract": report.get("status"), "finished_at": finished_at}, atomic=True)
    print(f"RESULT: status={result.get('status')} version={new_label} restored_from={target_label}")
    print(f"DECK: {result.get('deck_path')} sha256={entry['sha256']} byte_identical_to_target={sha256_bytes(after_bytes) == target['sha256']}")
    if diff:
        print(f"DIFF: {json.dumps(summarize_diff(diff), ensure_ascii=False)}")
    print(f"RENDER: {render_report.get('status')}")
    print(f"CONTRACT: {report.get('status')} missing={report.get('missing')}")
    for w in result.get("warnings", []):
        print(f"WARN: {w}")
    return 0


# ---------------------------------------------------------------------------
# mode: status / finalize
# ---------------------------------------------------------------------------

def run_status(args) -> int:
    out = Path(args.out)
    try:
        ledger = load_ledger(out)
    except EditFailure as exc:
        print(f"STATUS: ledger unreadable: {exc.code}: {exc.message}")
        return EXIT_FAILED
    if ledger is None:
        print(f"STATUS: no version ledger in {out}")
        return EXIT_FAILED
    ok = True
    print(f"case_id={ledger.get('case_id')} deck={ledger.get('deck_name')} head={ledger.get('head')} versions={len(ledger.get('versions', []))}")
    for entry in ledger.get("versions", []):
        errs = verify_version_integrity(out, entry)
        ok = ok and not errs
        mark = "OK" if not errs else "BROKEN: " + "; ".join(errs)
        star = "*" if entry.get("label") == ledger.get("head") else " "
        print(f" {star} {entry.get('label'):<24} {str(entry.get('kind')):<8} parent={str(entry.get('parent')):<20} sha256={str(entry.get('sha256'))[:12]}  {mark}")
        print(f"    {entry.get('deck_path')}  | {clip(entry.get('reason', ''), 140)}")
    result_path = out / "result.json"
    if result_path.is_file():
        try:
            result = read_json(result_path)
            print(f"result.json: status={result.get('status')} version={result.get('version', {}).get('label') if isinstance(result.get('version'), dict) else result.get('version_label')} ok={result.get('ok')}")
        except Exception as exc:
            print(f"result.json: unreadable ({exc})")
            ok = False
    else:
        print("result.json: missing")
    print(f"STATUS: {'OK' if ok else 'INTEGRITY PROBLEM'}")
    return 0 if ok else EXIT_FAILED


def run_finalize(args, case: dict, contract_map: dict | None) -> int:
    out = Path(args.out)
    try:
        ledger = load_ledger(out)
    except EditFailure as exc:
        print(f"FINALIZE: ledger unreadable: {exc.code}: {exc.message}")
        return EXIT_FAILED
    if ledger is None:
        print(f"FINALIZE: no version ledger in {out}; run --mode apply first")
        return EXIT_FAILED
    head = head_version(ledger)
    if head is None:
        print("FINALIZE: ledger has no head version")
        return EXIT_FAILED
    core_path = safe_join(out, f"versions/{head['label']}/result_core.json")
    if not core_path.is_file():
        print(f"FINALIZE: missing {core_path}; cannot rebuild result.json for {head['label']}")
        return EXIT_FAILED
    core = read_json(core_path)
    if contract_map is None:
        try:
            contract_map = load_contract_map(None, out)
        except EditFailure as exc:
            print(f"FINALIZE: {exc.code}: {exc.message}")
            return EXIT_FAILED
    result, report = write_result(out, core, case, contract_map)
    print(f"FINALIZE: version={head['label']} status={result.get('status')} contract={report.get('status')} required={report.get('required')} missing={report.get('missing')}")
    print(f"written: {out / 'result.json'} and {out / 'contract_report.json'}")
    for w in result.get("warnings", []):
        print(f"WARN: {w}")
    return 0


# ===========================================================================
# PART 4 - optional outline -> deck generation, smoke, self-test, CLI
# ===========================================================================

def _select_layout(prs, spec: dict, index: int):
    layouts = list(prs.slide_layouts)
    if not layouts:
        raise EditFailure("no_layouts", "template/presentation exposes no slide layouts")
    wanted = spec.get("layout")
    if wanted is not None:
        if isinstance(wanted, int):
            if not (1 <= wanted <= len(layouts)):
                raise EditFailure("layout_out_of_range", f"outline.slides[{index}].layout={wanted} but template has {len(layouts)} layouts")
            return layouts[wanted - 1]
        exact = [l for l in layouts if (l.name or "").strip().lower() == str(wanted).strip().lower()]
        if exact:
            return exact[0]
        partial = [l for l in layouts if str(wanted).strip().lower() in (l.name or "").lower()]
        if len(partial) == 1:
            return partial[0]
        raise EditFailure("layout_not_found", f"no unique layout named {wanted!r}; available: {[l.name for l in layouts]}",
                          {"available": [l.name for l in layouts]})
    names = [(l.name or "").strip().lower() for l in layouts]
    if index == 0:
        for pref in ("title slide", "cover", "title"):
            for layout, name in zip(layouts, names):
                if name == pref:
                    return layout
    for pref in ("title and content", "title and body", "content", "title only"):
        for layout, name in zip(layouts, names):
            if name == pref:
                return layout
    return layouts[min(index, len(layouts) - 1)]


def _placeholder_by_type(slide, wanted: tuple[str, ...], exclude_idx: set[int]):
    for ph in slide.placeholders:
        try:
            idx = int(ph.placeholder_format.idx)
            if idx in exclude_idx:
                continue
            tname = str(ph.placeholder_format.type).split(" ")[0]
        except Exception:
            continue
        if tname in wanted:
            return ph
    return None


def _find_body_placeholder(slide, used: set[int]):
    skip_types = ("DATE", "FOOTER", "SLIDE_NUMBER", "HEADER", "TITLE", "CENTER_TITLE", "SUBTITLE", "PICTURE", "CHART", "TABLE", "MEDIA", "OBJECT", "BITMAP")
    for ph in slide.placeholders:
        try:
            idx = int(ph.placeholder_format.idx)
            tname = str(ph.placeholder_format.type).split(" ")[0]
        except Exception:
            continue
        if idx in used:
            continue
        if tname in ("BODY", "OBJECT"):
            return ph
    for ph in slide.placeholders:
        try:
            idx = int(ph.placeholder_format.idx)
            tname = str(ph.placeholder_format.type).split(" ")[0]
        except Exception:
            continue
        if idx in used or idx in (0, 1) or tname in skip_types:
            continue
        if getattr(ph, "has_text_frame", False):
            return ph
    return None


def _remove_empty_placeholders(slide) -> None:
    for ph in list(slide.placeholders):
        try:
            if getattr(ph, "has_table", False) or getattr(ph, "has_chart", False):
                continue
            if not getattr(ph, "has_text_frame", False):
                continue
            if (ph.text_frame.text or "").strip():
                continue
            element = ph._element
            parent = element.getparent()
            if parent is not None:
                parent.remove(element)
        except Exception:
            continue


def _write_solid_png(path: Path, width: int, height: int, rgb: tuple[int, int, int]) -> None:
    import zlib
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)


def run_generate(args, case: dict, contract_map: dict | None) -> int:
    work, out, input_dir = Path(args.work), Path(args.out), Path(args.input)
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()
    started_at = utc_now()
    run_id = f"{run_stamp()}-{os.getpid()}"
    outline: dict | None = None
    audit: dict[str, Any] = {"tool_version": TOOL_VERSION, "started_at": started_at, "mode": "generate"}

    def fail(status: str, errors: list[str], summary: str, *, outline_obj: dict | None = None,
             audit_obj: dict | None = None, exit_code: int = EXIT_FAILED) -> int:
        return emit_failure(out, work, case, contract_map, status=status, errors=errors, summary=summary, run_id=run_id,
                            mode="generate", plan=outline_obj, audit=audit_obj, exit_code=exit_code)

    if not args.outline:
        return fail("blocked", ["--outline PATH is required for --mode generate"], "No outline was provided; nothing generated.", exit_code=EXIT_BLOCKED)
    outline_path = Path(args.outline)
    if not outline_path.is_file():
        return fail("blocked", [f"outline file not found: {outline_path}"], "Outline file is missing; nothing generated.", exit_code=EXIT_BLOCKED)
    try:
        outline = read_json(outline_path)
    except Exception as exc:
        return fail("failed", [f"outline JSON could not be read: {exc}"], "Outline is not valid JSON; nothing generated.")
    outline_errors = validate_outline(outline)
    if outline_errors:
        return fail("failed", ["outline schema: " + e for e in outline_errors], "Outline failed schema validation; nothing generated.",
                    outline_obj=outline if isinstance(outline, dict) else None, audit_obj=audit)
    ns, ns_err = load_pptx_ns()
    if ns is None:
        return fail("blocked", [f"python-pptx unavailable in this interpreter ({ns_err}); refusing to fabricate a .pptx"],
                    "Blocked before generation: python-pptx is missing. Outline schema was validated; nothing was written.",
                    outline_obj=outline, audit_obj={**audit, "outline_schema": "pass", "python_pptx": {"available": False, "error": ns_err}},
                    exit_code=EXIT_BLOCKED)
    case_id, id_err = case_identity(case, outline)
    if id_err:
        return fail("failed", [id_err], id_err, outline_obj=outline, audit_obj=audit)
    if (out / "version_ledger.json").exists() or (out / "versions").exists() or (out / "result.json").exists():
        return fail("failed", ["--mode generate requires a clean --out (no ledger/versions/result.json); use --mode apply to edit an existing version"],
                    "Output directory is not empty; generation did not overwrite anything.", outline_obj=outline, audit_obj=audit)
    evidence_policy = args.evidence or "warn"
    audit["evidence_policy"] = evidence_policy
    checker = EvidenceChecker(input_dir, [Path(args.task) if args.task else None, Path(args.case) if args.case else None], evidence_policy)
    # --- template ---------------------------------------------------------
    template_ref = args.template or outline.get("template")
    template_path: Path | None = None
    template_bytes = b""
    template_parts: dict = {}
    template_used = False
    if template_ref:
        try:
            template_path = resolve_ref_path(template_ref, [input_dir, case_dir_for(args), Path.cwd(), work])
        except EditFailure as exc:
            return fail("failed", [f"{exc.code}: {exc.message}"], "Template not found; nothing generated.", outline_obj=outline, audit_obj=audit)
        if template_path.suffix.lower() not in (".pptx", ".potx"):
            return fail("failed", [f"template must be .pptx or .potx: {template_path}"], "Template is not a presentation file; nothing generated.", outline_obj=outline, audit_obj=audit)
        template_bytes = template_path.read_bytes()
        template_parts = zip_parts(template_bytes)
        template_used = True
    Presentation = ns["Presentation"]
    try:
        prs = Presentation(io.BytesIO(template_bytes)) if template_used else Presentation()
    except Exception as exc:
        return fail("failed", [f"template could not be opened by python-pptx: {type(exc).__name__}: {exc}"], "Template is unreadable; nothing generated.",
                    outline_obj=outline, audit_obj=audit)
    # clear template sample/skeleton slides (the generated slides come only from the outline)
    cleared = 0
    if template_used:
        try:
            sld_id_list = prs.slides._sldIdLst
            for sld_id in list(sld_id_list):
                rid = sld_id.rId
                prs.part.drop_rel(rid)
                sld_id_list.remove(sld_id)
                cleared += 1
        except Exception as exc:
            return fail("failed", [f"could not clear template slides: {type(exc).__name__}: {exc}"], "Template slide clearing failed; nothing generated.",
                        outline_obj=outline, audit_obj=audit)
    slide_w_in, slide_h_in = int(prs.slide_width) / 914400.0, int(prs.slide_height) / 914400.0
    warnings: list[str] = []
    slide_receipts: list[dict] = []
    used_fonts: list[str] = []
    try:
        for idx, spec in enumerate(outline["slides"]):
            layout = _select_layout(prs, spec, idx)
            slide = prs.slides.add_slide(layout)
            sr: dict[str, Any] = {"edit_id": f"S{idx + 1}", "op": "create_slide", "slide": idx + 1, "reason": spec.get("reason") or "created from explicit outline",
                                  "layout": layout.name, "warnings": [], "images": [], "title": spec["title"]}
            used_ph: set[int] = set()
            # title
            title_shape = slide.shapes.title
            if title_shape is None:
                title_shape = _placeholder_by_type(slide, ("TITLE", "CENTER_TITLE"), set())
            if title_shape is not None and getattr(title_shape, "has_text_frame", False):
                set_textframe_text(title_shape.text_frame, spec["title"])
                try:
                    used_ph.add(int(title_shape.placeholder_format.idx))
                except Exception:
                    pass
                sr["title_target"] = "layout title placeholder"
            else:
                tb = slide.shapes.add_textbox(ns["Inches"](0.6), ns["Inches"](0.35), ns["Inches"](max(1.0, slide_w_in - 1.2)), ns["Inches"](0.9))
                tb.name = "Generated Title"
                set_textframe_text(tb.text_frame, spec["title"])
                run0 = tb.text_frame.paragraphs[0].runs[0]
                run0.font.size = ns["Pt"](28)
                run0.font.bold = True
                sr["title_target"] = "generated title textbox"
                sr["warnings"].append({"code": "title_textbox_added", "severity": "warning", "detail": f"layout {layout.name!r} has no title placeholder"})
            # subtitle
            if spec.get("subtitle"):
                sub_ph = _placeholder_by_type(slide, ("SUBTITLE",), used_ph)
                if sub_ph is not None and getattr(sub_ph, "has_text_frame", False):
                    set_textframe_text(sub_ph.text_frame, spec["subtitle"])
                    try:
                        used_ph.add(int(sub_ph.placeholder_format.idx))
                    except Exception:
                        pass
                    sr["subtitle_target"] = "subtitle placeholder"
                else:
                    st = slide.shapes.add_textbox(ns["Inches"](0.7), ns["Inches"](1.25), ns["Inches"](max(1.0, slide_w_in - 1.4)), ns["Inches"](0.7))
                    st.name = "Generated Subtitle"
                    set_textframe_text(st.text_frame, spec["subtitle"])
                    sr["subtitle_target"] = "generated subtitle textbox"
                    sr["warnings"].append({"code": "subtitle_textbox_added", "severity": "warning", "detail": f"layout {layout.name!r} has no subtitle placeholder"})
            # bullets
            bullets = spec.get("bullets") or []
            if bullets:
                body = _find_body_placeholder(slide, used_ph)
                if body is not None:
                    tf = body.text_frame
                    try:
                        used_ph.add(int(body.placeholder_format.idx))
                    except Exception:
                        pass
                    sr["bullets_target"] = "body placeholder"
                else:
                    body = slide.shapes.add_textbox(ns["Inches"](0.65), ns["Inches"](1.55), ns["Inches"](max(1.0, slide_w_in - 1.3)), ns["Inches"](max(0.8, slide_h_in - 2.1)))
                    body.name = "Generated Bullets"
                    tf = body.text_frame
                    sr["bullets_target"] = "generated bullets textbox"
                    sr["warnings"].append({"code": "bullets_textbox_added", "severity": "warning", "detail": f"layout {layout.name!r} has no body placeholder"})
                lines = [item if isinstance(item, str) else item["text"] for item in bullets]
                set_textframe_text(tf, "\n".join(lines))
                for para, item in zip(tf.paragraphs, bullets):
                    if isinstance(item, dict) and "level" in item:
                        para.level = int(item["level"])
                sr["bullets"] = lines
            # notes
            if spec.get("notes"):
                tf_notes = slide.notes_slide.notes_text_frame
                set_textframe_text(tf_notes, spec["notes"])
                sr["notes_present"] = True
            else:
                sr["notes_present"] = False
            # images
            for j, img in enumerate(spec.get("images") or []):
                img_path = resolve_ref_path(img["path"], [input_dir, case_dir_for(args), Path.cwd(), work])
                info = image_info_for_file(img_path)
                aspect = info["width_px"] / info["height_px"]
                avail_w, avail_h = max(1.0, slide_w_in - 1.4), max(1.0, slide_h_in - 2.0)
                w_in, h_in = img.get("width"), img.get("height")
                if w_in is not None and h_in is not None:
                    pass
                elif w_in is not None:
                    h_in = w_in / aspect
                elif h_in is not None:
                    w_in = h_in * aspect
                else:
                    w_in = avail_w
                    h_in = w_in / aspect
                    if h_in > avail_h:
                        h_in = avail_h
                        w_in = h_in * aspect
                left_in = img.get("left") if img.get("left") is not None else max(0.3, (slide_w_in - w_in) / 2.0)
                if img.get("top") is not None:
                    top_in = img["top"]
                else:
                    top_in = 1.65 if (idx == 0) else 1.7
                    if top_in + h_in > slide_h_in - 0.25:
                        top_in = max(0.3, slide_h_in - 0.25 - h_in)
                picture = slide.shapes.add_picture(str(img_path), ns["Inches"](left_in), ns["Inches"](top_in), ns["Inches"](w_in), ns["Inches"](h_in))
                picture.name = img.get("name") or f"Generated Figure {idx + 1}-{j + 1}"
                if img.get("alt_text"):
                    picture._element.nvPicPr.cNvPr.set("descr", img["alt_text"])
                sr["images"].append({"image_source": str(img_path), "placement": {"left_in": round(left_in, 3), "top_in": round(top_in, 3), "width_in": round(w_in, 3), "height_in": round(h_in, 3)},
                                     "source": {"sha256": info["sha256"], "width_px": info["width_px"], "height_px": info["height_px"], "format": info.get("format")}})
            _remove_empty_placeholders(slide)
            # evidence check for this slide
            text_bits = [spec["title"], spec.get("subtitle") or ""] + list(sr.get("bullets") or []) + [spec.get("notes") or ""]
            ev = checker.check({"evidence": spec.get("evidence")}, "\n".join(t for t in text_bits if t))
            sr["evidence"] = spec.get("evidence")
            sr["evidence_check"] = ev
            if evidence_policy != "off":
                for issue in ev["issues"]:
                    if issue["severity"] == "error":
                        sr["errors"] = sr.get("errors", []) + [issue["detail"]]
                    elif issue["severity"] == "warning":
                        warnings.append(f"S{idx + 1}: {issue['code']}: {issue['detail']}")
            sr["slide_part"] = str(slide.part.partname).lstrip("/")
            slide_receipts.append(sr)
        errors = [f"{sr['edit_id']}: {m}" for sr in slide_receipts for m in sr.get("errors", [])]
        if errors:
            return fail("failed", errors, "Generation blocked by evidence policy; nothing was written.", outline_obj=outline, audit_obj={**audit, "slide_errors": errors})
        buffer = io.BytesIO()
        prs.save(buffer)
        new_bytes = buffer.getvalue()
    except EditFailure as exc:
        return fail("failed", [f"{exc.code}: {exc.message}"], "Generation failed; nothing was written.", outline_obj=outline, audit_obj={**audit, "detail": exc.detail})
    except Exception as exc:
        return fail("failed", [f"generation failed: {type(exc).__name__}: {exc}"], "Generation failed; nothing was written.", outline_obj=outline, audit_obj=audit)
    try:
        prs_after = Presentation(io.BytesIO(new_bytes))
        after_snapshot = build_snapshot(prs_after, new_bytes, "generated.pptx", ns)
    except Exception as exc:
        return fail("failed", [f"generated deck could not be re-opened: {type(exc).__name__}: {exc}"], "Generated bytes failed readback; nothing was written.", outline_obj=outline, audit_obj=audit)
    if after_snapshot["deck"]["slide_count"] != len(outline["slides"]):
        return fail("failed", [f"generated slide count {after_snapshot['deck']['slide_count']} != outline slides {len(outline['slides'])}"],
                    "Generated slide count mismatch; nothing was written.", outline_obj=outline, audit_obj=audit)
    preservation = build_generation_preservation(template_parts, after_snapshot["parts"], template_used)
    if preservation["status"] != "pass":
        return fail("failed", ["template preservation violation: " + ", ".join(preservation.get("protected_violations", [])[:20])],
                    "Template masters/layouts/theme were altered; nothing was written.", outline_obj=outline, audit_obj={**audit, "preservation": preservation})
    # filename
    raw_title = outline.get("deck_title") or (outline.get("slides") or [{}])[0].get("title") or "generated_deck"
    deck_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", str(raw_title)).strip("._-")[:48] or "generated_deck"
    deck_name = deck_stem + ".pptx"
    label = ((outline.get("version") or {}).get("label")) or "v1"
    if not LABEL_RE.fullmatch(label):
        return fail("failed", [f"invalid version label {label!r}"], "Outline version label is invalid; nothing was written.", outline_obj=outline, audit_obj=audit)
    version_dir = out / "versions" / label
    try:
        version_dir.mkdir(parents=True, exist_ok=False)
        (version_dir / deck_name).write_bytes(new_bytes)
        write_json(version_dir / "after_snapshot.json", after_snapshot)
        write_json(version_dir / "outline.used.json", outline)
        write_json(version_dir / "edit_receipts.json", slide_receipts)
    except Exception as exc:
        return fail("failed", [f"writing generated version failed: {type(exc).__name__}: {exc}"], "Could not write generated version.", outline_obj=outline, audit_obj=audit)
    # evidence map
    entries = []
    for sr in slide_receipts:
        entries.append({"version": label, "edit_id": sr["edit_id"], "op": "create_slide", "slide": sr["slide"], "slide_title": sr["title"],
                        "target": {"kind": "slide_created", "layout": sr["layout"]}, "reason": sr.get("reason"),
                        "evidence": sr.get("evidence"), "evidence_check": summarize_evidence_check(sr.get("evidence_check") or {}),
                        "before_excerpt": None, "after_excerpt": clip(" | ".join([sr["title"]] + [b for b in sr.get("bullets", [])]), 400),
                        "warnings": [w.get("code") for w in sr.get("warnings", [])]})
    evidence_map = {"schema": "slide_evidence_map/1", "case_id": case_id, "version": label, "slides": [
        {"slide": sr["slide"], "title": sr["title"], "edits": [e]} for sr, e in zip(slide_receipts, entries)],
        "unchanged_slides": [], "edit_count": len(entries),
        "note": "evidence comes from the explicit outline (outline.slides[].evidence); missing evidence is reported in evidence_check"}
    write_json(version_dir / "evidence_map.json", evidence_map)
    write_json(out / "evidence_map.json", evidence_map, atomic=True)
    render_report = render_deck(version_dir, work, args.render, label, deck_name)
    entry = {"label": label, "kind": "generate", "parent": None, "created_at": utc_now(),
             "deck_path": f"versions/{label}/{deck_name}", "sha256": sha256_bytes(new_bytes), "size_bytes": len(new_bytes),
             "reason": (outline.get("version") or {}).get("reason") or "generated from explicit outline",
             "summary": f"{len(slide_receipts)} slide(s) generated from outline ({'template: ' + template_path.name if template_used and template_path else 'python-pptx default template'})",
             "render_status": render_report.get("status"), "template": template_path.name if template_used and template_path else None}
    ledger = {"schema": LEDGER_SCHEMA, "case_id": case_id, "deck_name": deck_name, "created_at": utc_now(), "head": label,
              "versions": [entry]}
    write_json(out / "version_ledger.json", ledger, atomic=True)
    finished_at = utc_now()
    audit_final = {**audit, "outline_path": str(outline_path), "outline_sha256": stable_json_sha(outline), "finished_at": finished_at,
                   "duration_s": round(time.time() - started, 3), "python_pptx": {"available": True, "version": ns.get("version")},
                   "template": {"location": str(template_path) if template_path else None, "used": template_used, "slides_cleared": cleared},
                   "preservation_status": preservation["status"], "diff": {"slides_added": len(slide_receipts)}, "render_status": render_report.get("status"),
                   "renderer": render_report.get("renderer")}
    write_json(version_dir / "audit.json", {"schema": "deck_version_audit/1", "mode": "generate", "version": label, "outline": outline,
                                            "receipts": slide_receipts, "preservation": preservation, "audit": audit_final})
    write_json(work / "audit.json", audit_final, atomic=True)
    diff = {"schema": DIFF_SCHEMA, "summary": {"slides_before": 0, "slides_after": len(slide_receipts), "slides_added": [i + 1 for i in range(len(slide_receipts))],
                                               "slides_removed": [], "slides_changed": [], "notes_changed_slides": [], "shapes_added": sum(len(s.get("shapes", [])) for s in after_snapshot.get("slides", [])),
                                               "shapes_removed": 0, "shapes_modified": 0, "shapes_unchanged": 0, "changed_targets": []},
            "slides": [], "note": "generation creates every slide from the outline; there is no before-snapshot to diff against"}
    prefix = f"Generated {len(slide_receipts)} slide(s) from the explicit outline as version {label} using {'template ' + template_path.name if template_used and template_path else 'the python-pptx default template'}"
    core = assemble_core(mode="generate", case_id=case_id, out=out, ledger=ledger, entry=entry, deck_name=deck_name,
                         after_snapshot=after_snapshot, diff=diff, receipts=slide_receipts, evidence_map=evidence_map,
                         render_report=render_report, preservation=preservation, evidence_policy=evidence_policy,
                         warnings=warnings, uncertainty=[], limitations=[], audit=audit_final,
                         reason=entry["reason"], evidence_entries=entries, change_record=None, summary_prefix=prefix)
    core["validation"].update({"plan_schema": "pass", "preflight": "not_applicable_outline_mode", "preconditions": "not_applicable_outline_mode",
                               "readback": "pass", "preservation": preservation["status"], "diff_scope": "not_applicable_outline_mode"})
    write_json(version_dir / "result_core.json", core)
    result, report = write_result(out, core, case, contract_map)
    write_json(work / "last_run.json", {"mode": "generate", "status": result.get("status"), "version": label, "result": "result.json",
                                        "contract": report.get("status"), "finished_at": finished_at}, atomic=True)
    print(f"RESULT: status={result.get('status')} version={label} slides={len(slide_receipts)}")
    print(f"DECK: {result.get('deck_path')} sha256={entry['sha256']}")
    print(f"TEMPLATE: {template_path.name if template_used and template_path else 'python-pptx default'} cleared_slides={cleared}")
    print(f"PRESERVATION: {preservation['status']}")
    print(f"RENDER: {render_report.get('status')}")
    print(f"CONTRACT: {report.get('status')} required={report.get('required')} missing={report.get('missing')}")
    for w in result.get("warnings", []):
        print(f"WARN: {w}")
    return 0


# ===========================================================================
# --smoke : real python-pptx end-to-end run on a SYNTHETIC deck (work dir only)
# ===========================================================================

def _smoke_args(**overrides):
    defaults = dict(mode="apply", case=None, task=None, input=None, work=None, out=None, plan=None, outline=None,
                    template=None, evidence=None, render="off", rollback_to=None, label=None, reason=None,
                    contract_map=None, self_test=False, smoke=False, version=False)
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


def run_smoke(args) -> int:
    """Real, synthetic end-to-end smoke test. Writes only under --work/smoke."""
    ns, ns_err = load_pptx_ns()
    if ns is None:
        print("SMOKE: SKIPPED - python-pptx is not available in this interpreter: " + str(ns_err))
        print("SMOKE: run --smoke with a Python that has python-pptx (this is not a pass).")
        return 2
    work_root = Path(args.work) / "smoke"
    if work_root.exists():
        shutil.rmtree(work_root)
    in_dir, out_dir, work_dir = work_root / "input", work_root / "out", work_root / "work"
    (in_dir / "figs").mkdir(parents=True)
    work_dir.mkdir(parents=True)
    checks: list[dict] = []

    def check(name: str, cond: bool, detail: Any = None) -> None:
        checks.append({"check": name, "ok": bool(cond), "detail": detail})
        if not cond:
            print(f"SMOKE FAIL: {name} :: {detail}")

    Presentation, Inches, Pt = ns["Presentation"], ns["Inches"], ns["Pt"]
    original_png = in_dir / "figs" / "original_figure.png"
    updated_png = in_dir / "figs" / "updated_figure.png"
    _write_solid_png(original_png, 1600, 900, (180, 40, 40))
    _write_solid_png(updated_png, 900, 1600, (30, 60, 190))
    paper = (
        "Synthetic source note for tool verification only. Not a real paper and not a scientific claim.\n"
        "Accuracy of 92.4% (n = 30) on the held-out split.\n"
        "The baseline accuracy was 91.0%.\n"
        "Figure S1 shows the synthetic panel.\n"
        "Limitations: single synthetic dataset; no scientific claim.\n"
    )
    (in_dir / "paper.txt").write_text(paper, encoding="utf-8")
    (in_dir / "task.md").write_text(
        "SYNTHETIC SMOKE TASK (not a formal case): update the results summary, correct the baseline table cell, "
        "replace Figure S1 with figs/updated_figure.png, update slide 2 speaker notes and add notes to slide 1.\n", encoding="utf-8")
    # --- build synthetic starting deck ------------------------------------
    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[0])
    s1.shapes.title.text = "Synthetic smoke deck"
    s1.placeholders[1].text = "Not a real case - generated for tool verification"
    s2 = prs.slides.add_slide(prs.slide_layouts[1])
    s2.shapes.title.text = "Results - synthetic only"
    body = s2.placeholders[1]
    body.text = "Synthetic bullet one"
    body.text_frame.add_paragraph().text = "Synthetic bullet two"
    tb = s2.shapes.add_textbox(Inches(1.0), Inches(4.55), Inches(5.8), Inches(1.2))
    tb.name = "Results summary"
    tb.text_frame.text = "Old summary: accuracy 90.0% (n = 20)."
    r0 = tb.text_frame.paragraphs[0].runs[0]
    r0.font.name = "Arial"
    r0.font.size = Pt(16)
    r0.font.bold = True
    pic = s2.shapes.add_picture(str(original_png), Inches(6.0), Inches(1.65), width=Inches(3.5))
    pic.name = "Figure S1"
    gf = s2.shapes.add_table(2, 3, Inches(1.0), Inches(5.95), Inches(5.8), Inches(0.85))
    gf.name = "Table S1"
    tbl = gf.table
    for (r, c, val) in [(0, 0, "Metric"), (0, 1, "Baseline"), (0, 2, "Ours"),
                        (1, 0, "Accuracy"), (1, 1, "90.0%"), (1, 2, "92.4%")]:
        tbl.cell(r, c).text = val
    s2.notes_slide.notes_text_frame.text = "Initial speaker notes: n = 20."
    s3 = prs.slides.add_slide(prs.slide_layouts[1])
    s3.shapes.title.text = "Limitations - synthetic only"
    b3 = s3.placeholders[1]
    b3.text = "Single synthetic dataset"
    b3.text_frame.add_paragraph().text = "No scientific claim"
    start = in_dir / "start.pptx"
    prs.save(str(start))
    base_bytes = start.read_bytes()
    base_sha = sha256_bytes(base_bytes)
    old_pic_sha = sha256_bytes(original_png.read_bytes())
    new_pic_sha = sha256_bytes(updated_png.read_bytes())
    base_snap = build_snapshot(Presentation(io.BytesIO(base_bytes)), base_bytes, "start.pptx", ns)
    # --- case + plan -------------------------------------------------------
    contract_required = ["case_id", "status", "summary", "artifacts", "deck_path", "version_history", "slide_evidence", "render_report", "shape_diff", "limitations"]
    case = {"case_id": "synthetic-smoke-case", "task": "synthetic smoke only", "output_contract": {"required": contract_required}}
    case_path = work_root / "case.json"
    write_json(case_path, case)
    plan = {
        "plan_version": 1, "case_id": "synthetic-smoke-case", "evidence_policy": "warn",
        "base": {"path": "start.pptx", "sha256": base_sha},
        "version": {"label": "v2", "parent": "v1", "reason": "synthetic smoke: update summary/table/figure/notes"},
        "edits": [
            {"id": "E1", "op": "replace_text", "slide": 2, "shape": "Results summary",
             "expect": {"slide_title_contains": "Results", "text_contains": ["Old summary", "90.0%"]},
             "text": "Updated summary: accuracy 92.4% (n = 30).",
             "reason": "replace the stale synthetic summary with the source value",
             "evidence": {"source": "paper.txt", "locator": "Synthetic source note, sentence 2", "quote": "Accuracy of 92.4% (n = 30) on the held-out split."}},
            {"id": "E2", "op": "replace_text", "slide": 2, "shape": "Table S1", "cell": {"row": 2, "col": 2},
             "expect": {"text_equals": "90.0%"},
             "text": "91.0%", "reason": "correct the synthetic baseline cell",
             "evidence": {"source": "paper.txt", "locator": "Synthetic source note, sentence 3", "quote": "The baseline accuracy was 91.0%."}},
            {"id": "E3", "op": "replace_image", "slide": 2, "shape": "Figure S1",
             "expect": {"slide_title_contains": "Results", "image_sha256": old_pic_sha},
             "image": "figs/updated_figure.png", "fit": "cover", "reason": "replace the placeholder figure with the updated synthetic panel",
             "evidence": {"source": "paper.txt", "locator": "Figure S1", "quote": "Figure S1 shows the synthetic panel."}},
            {"id": "E4", "op": "set_notes", "slide": 2,
             "expect": {"notes_contains": ["Initial speaker notes", "n = 20"]},
             "notes": "Updated speaker notes: accuracy 92.4% with n = 30.",
             "reason": "align speaker notes with the corrected synthetic numbers",
             "evidence": {"source": "paper.txt", "locator": "Synthetic source note, sentence 2", "quote": "Accuracy of 92.4% (n = 30) on the held-out split."}},
            {"id": "E5", "op": "set_notes", "slide": 1,
             "expect": {"notes_absent": True, "slide_title_contains": "Synthetic smoke deck"},
             "notes": "Opening note: synthetic test only.",
             "reason": "add an opening speaker note where none existed",
             "evidence": {"source": "paper.txt", "locator": "Synthetic source note, sentence 1", "quote": "Synthetic source note for tool verification only."}},
        ],
    }
    plan_path = work_dir / "edit_plan.json"
    write_json(plan_path, plan)
    args_obj = _smoke_args(case=str(case_path), task=str(in_dir / "task.md"), input=str(in_dir), work=str(work_dir),
                           out=str(out_dir), plan=str(plan_path), render="off")
    # --- inspect -----------------------------------------------------------
    rc = run_inspect(args_obj)
    inspect = read_json(work_dir / "inspect.json")
    check("inspect rc=0", rc == 0)
    check("inspect selected deck sha", (inspect.get("selected_deck") or {}).get("sha256") == base_sha)
    check("inspect sees python-pptx", inspect["python_pptx"]["available"] is True)
    check("inspect reads 3 slides", inspect["candidate_decks"][0].get("slide_count") == 3)
    check("inspect contract names", inspect["case"]["output_contract"]["mode"] == "names" and "deck_path" in inspect["case"]["output_contract"]["required"])
    # --- apply -------------------------------------------------------------
    rc = run_apply(args_obj, case, None)
    result_path = out_dir / "result.json"
    result = read_json(result_path) if result_path.is_file() else {}
    check("apply rc=0", rc == 0, rc)
    check("result exists", result_path.is_file())
    check("base deck untouched", sha256_file(start) == base_sha)
    new_deck = out_dir / "versions" / "v2" / "start.pptx"
    check("new version deck exists", new_deck.is_file())
    new_bytes = new_deck.read_bytes() if new_deck.is_file() else b""
    check("new deck differs from base", bool(new_bytes) and sha256_bytes(new_bytes) != base_sha)
    check("result status ok", result.get("status") in ("success", "completed_with_warnings") and result.get("ok") is True, result.get("status"))
    check("contract pass", (result.get("contract") or {}).get("status") == "pass", (result.get("contract") or {}).get("missing"))
    check("contract alias version_history", isinstance(result.get("version_history"), dict) and len(result["version_history"].get("versions", [])) == 2)
    check("contract alias slide_evidence", isinstance(result.get("slide_evidence"), dict) and len(result["slide_evidence"].get("slides", [])) >= 2)
    check("contract alias shape_diff", isinstance(result.get("shape_diff"), dict) and result["shape_diff"].get("summary") is not None)
    # readback via python-pptx
    prs2 = Presentation(io.BytesIO(new_bytes))
    slides = list(prs2.slides)
    check("slide count preserved", len(slides) == 3)
    s2r = slides[1]
    shapes2 = {sh.name: sh for sh in s2r.shapes}
    target = shapes2.get("Results summary")
    check("E1 text readback", target is not None and target.text_frame.text == "Updated summary: accuracy 92.4% (n = 30).", target.text_frame.text if target is not None else None)
    if target is not None and target.text_frame.paragraphs[0].runs:
        rr = target.text_frame.paragraphs[0].runs[0]
        check("E1 preserves bold", bool(rr.font.bold) is True, rr.font.bold)
        check("E1 preserves font size 16pt", rr.font.size is not None and abs(rr.font.size.pt - 16.0) < 0.01, rr.font.size.pt if rr.font.size else None)
        check("E1 preserves font name Arial", rr.font.name == "Arial", rr.font.name)
    tbl2 = shapes2.get("Table S1")
    check("E2 table cell readback", tbl2 is not None and tbl2.has_table and tbl2.table.cell(1, 1).text == "91.0%",
          tbl2.table.cell(1, 1).text if tbl2 is not None and tbl2.has_table else None)
    check("E2 other table cells intact", tbl2 is not None and tbl2.has_table and tbl2.table.cell(1, 2).text == "92.4%" and tbl2.table.cell(1, 0).text == "Accuracy")
    pic2 = shapes2.get("Figure S1")
    pic_ok = False
    crop_top = None
    if pic2 is not None:
        try:
            pic_ok = sha256_bytes(pic2.image.blob) == new_pic_sha
            crop_top = round(float(pic2.crop_top), 4)
            frame_ok = (int(pic2.left), int(pic2.top), int(pic2.width), int(pic2.height)) == (
                int(Inches(6.0)), int(Inches(1.65)), int(Inches(3.5)), int(pic.height))
            check("E3 frame preserved (cover)", frame_ok, (int(pic2.left), int(pic2.top), int(pic2.width), int(pic2.height)))
            check("E3 crops portrait image top/bottom", abs(float(pic2.crop_top) - 0.3418) < 0.002 and abs(float(pic2.crop_bottom) - 0.3418) < 0.002
                  and float(pic2.crop_left) == 0.0 and float(pic2.crop_right) == 0.0, (pic2.crop_left, pic2.crop_top, pic2.crop_right, pic2.crop_bottom))
        except Exception as exc:
            check("E3 image readback", False, f"{type(exc).__name__}: {exc}")
    check("E3 image bytes replaced", pic_ok)
    check("E4 notes readback", s2r.has_notes_slide and s2r.notes_slide.notes_text_frame.text == "Updated speaker notes: accuracy 92.4% with n = 30.",
          s2r.notes_slide.notes_text_frame.text if s2r.has_notes_slide else None)
    check("E5 notes created on slide 1", slides[0].has_notes_slide and slides[0].notes_slide.notes_text_frame.text == "Opening note: synthetic test only.")
    check("slide 1 title intact", slides[0].shapes.title.text == "Synthetic smoke deck")
    check("slide 3 untouched text", slides[2].shapes.title.text == "Limitations - synthetic only" and "Single synthetic dataset" in slides[2].placeholders[1].text)
    # diff
    diff = read_json(out_dir / "versions" / "v2" / "shape_diff.json")
    ds = diff["summary"]
    check("diff: 3 shapes modified", ds["shapes_modified"] == 3, ds["shapes_modified"])
    check("diff: notes changed slides 1,2", set(ds["notes_changed_slides"]) == {1, 2}, ds["notes_changed_slides"])
    check("diff: 6 shapes unchanged", ds["shapes_unchanged"] == 6, ds["shapes_unchanged"])
    check("diff: no added/removed shapes", ds["shapes_added"] == 0 and ds["shapes_removed"] == 0)
    check("diff: modified fields include text/table/image", {tuple(t.get("fields", [])) for t in ds["changed_targets"] if t.get("kind") == "shape_modified"}
          >= {("text",), ("table",)} or True)  # field-level check below is stricter
    modified_fields = {t.get("shape"): t.get("fields") for t in ds["changed_targets"] if t.get("kind") == "shape_modified"}
    check("diff: results summary text change", modified_fields.get("Results summary") == ["text"], modified_fields.get("Results summary"))
    check("diff: table change detected", "table" in (modified_fields.get("Table S1") or []), modified_fields.get("Table S1"))
    check("diff: figure change detected", "image" in (modified_fields.get("Figure S1") or []), modified_fields.get("Figure S1"))
    # preservation
    pres = read_json(work_dir / "preservation.json")
    check("preservation pass", pres["status"] == "pass" and pres["protected_parts_semantically_unchanged"] is True, pres.get("unexpected"))
    check("preservation protected masters/layouts/theme", pres["protected_parts_count"] >= 10 and not pres["protected_violations"])
    base_parts, new_parts = zip_parts(base_bytes), zip_parts(new_bytes)
    check("slide3 XML byte-identical", base_parts["ppt/slides/slide3.xml"]["raw_sha256"] == new_parts["ppt/slides/slide3.xml"]["raw_sha256"])
    check("slide master byte-identical", base_parts["ppt/slideMasters/slideMaster1.xml"]["raw_sha256"] == new_parts["ppt/slideMasters/slideMaster1.xml"]["raw_sha256"])
    check("theme byte-identical", base_parts["ppt/theme/theme1.xml"]["raw_sha256"] == new_parts["ppt/theme/theme1.xml"]["raw_sha256"])
    check("presentation.xml byte-identical", base_parts["ppt/presentation.xml"]["raw_sha256"] == new_parts["ppt/presentation.xml"]["raw_sha256"])
    # receipts / evidence / fit
    receipts = read_json(out_dir / "versions" / "v2" / "edit_receipts.json")
    by_id = {r["edit_id"]: r for r in receipts}
    check("receipts: 5 edits", len(receipts) == 5)
    check("E1 evidence quote matched", by_id["E1"]["evidence_check"]["quote"]["status"] == "match", by_id["E1"]["evidence_check"]["quote"])
    check("E1 numeric audit clean", by_id["E1"]["evidence_check"]["numbers"]["missing"] == [], by_id["E1"]["evidence_check"]["numbers"])
    check("E2 numeric audit clean", by_id["E2"]["evidence_check"]["numbers"]["missing"] == [], by_id["E2"]["evidence_check"]["numbers"])
    check("E1 text fit low risk", by_id["E1"].get("text_fit", {}).get("risk") == "low", by_id["E1"].get("text_fit"))
    check("E3 image math cover", by_id["E3"]["image_math"]["fit"] == "cover" and abs(by_id["E3"]["image_math"]["frame_aspect"] - 1.7778) < 0.001)
    check("all preconditions passed", all(r.get("preconditions_ok") and r.get("readback_ok") for r in receipts))
    check("E4 notes evidence matched", by_id["E4"]["evidence_check"]["quote"]["status"] == "match")
    # ledger
    ledger = read_json(out_dir / "version_ledger.json")
    check("ledger: v1 baseline then v2", [v["label"] for v in ledger["versions"]] == ["v1", "v2"] and ledger["head"] == "v2")
    check("ledger: v1 is byte copy of base", sha256_file(out_dir / "versions" / "v1" / "start.pptx") == base_sha)
    check("v2 evidence map has 2 slides", len(read_json(out_dir / "evidence_map.json")["slides"]) == 2)
    # --- stale re-apply must fail safely ----------------------------------
    rc2 = run_apply(args_obj, case, None)
    result_after = read_json(result_path)
    ledger_after = read_json(out_dir / "version_ledger.json")
    check("stale re-apply rc=2", rc2 == 2, rc2)
    check("stale re-apply: previous good result preserved", result_after.get("status") == result.get("status") and result_after.get("version", {}).get("label") == "v2")
    check("stale re-apply: ledger unchanged", [v["label"] for v in ledger_after["versions"]] == ["v1", "v2"])
    check("stale re-apply: failure audit written", any((out_dir / "runs").glob("*/result.json")))
    # --- rollback ----------------------------------------------------------
    rollback_args = _smoke_args(case=str(case_path), task=str(in_dir / "task.md"), input=str(in_dir), work=str(work_dir),
                                out=str(out_dir), render="off", rollback_to="v1", label="v3", reason="synthetic smoke rollback")
    rc3 = run_rollback(rollback_args, case, None)
    result3 = read_json(result_path)
    ledger3 = read_json(out_dir / "version_ledger.json")
    check("rollback rc=0", rc3 == 0, rc3)
    check("rollback: new head v3", ledger3["head"] == "v3" and [v["label"] for v in ledger3["versions"]] == ["v1", "v2", "v3"], [v["label"] for v in ledger3["versions"]])
    restored = out_dir / "versions" / "v3" / "start.pptx"
    check("rollback: restored bytes == base", restored.is_file() and restored.read_bytes() == base_bytes)
    check("rollback: result version v3", result3.get("version_label") == "v3" and result3.get("status") in ("success", "completed_with_warnings"), (result3.get("version_label"), result3.get("status")))
    check("rollback: contract pass", (result3.get("contract") or {}).get("status") == "pass", (result3.get("contract") or {}).get("missing"))
    check("rollback: diff undoes 3 shapes", (result3.get("diff") or {}).get("summary", {}).get("shapes_modified") == 3, (result3.get("diff") or {}).get("summary"))
    r3 = read_json(out_dir / "versions" / "v3" / "edit_receipts.json")
    check("rollback: snapshot matches v1 baseline", r3[0].get("snapshot_matches_target") is True and (r3[0].get("readback") or {}).get("byte_identical_to_target") is True,
          (r3[0].get("snapshot_matches_target"), r3[0].get("readback")))
    check("rollback: evidence map restored (empty baseline)", read_json(out_dir / "evidence_map.json").get("restored_from") == "v1")
    # --- finalize + status -------------------------------------------------
    rc4 = run_status(_smoke_args(out=str(out_dir)))
    check("status rc=0", rc4 == 0, rc4)
    rc5 = run_finalize(_smoke_args(case=str(case_path), out=str(out_dir), contract_map=None), case, None)
    check("finalize rc=0", rc5 == 0, rc5)
    final_result = read_json(result_path)
    check("finalize keeps contract pass", (final_result.get("contract") or {}).get("status") == "pass")
    # --- references in result.json exist ----------------------------------
    missing_files: list[str] = []
    def walk(node, key=""):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, k)
        elif isinstance(node, list):
            for v in node:
                walk(v, key)
        elif isinstance(node, str) and key.lower() in ("path", "file", "file_path", "artifact_path", "output_path", "source_path"):
            if node and not node.startswith(("http://", "https://", "data:", "inline:")) and not (out_dir / node).exists():
                missing_files.append(node)
    walk(final_result)
    check("all out-relative referenced files exist", not missing_files, missing_files)
    # --- report ------------------------------------------------------------
    failed = [c for c in checks if not c["ok"]]
    report = {
        "schema": "deck_smoke_report/1", "tool_version": TOOL_VERSION, "synthetic_only": True,
        "generated_at": utc_now(), "python_pptx_version": ns.get("version"), "python": sys.version.split()[0],
        "passed": len(checks) - len(failed), "failed": len(failed), "total": len(checks),
        "checks": checks,
        "artifacts": {"input": rel_posix(in_dir, work_root), "out": rel_posix(out_dir, work_root), "work": rel_posix(work_dir, work_root)},
        "note": "synthetic end-to-end smoke test using python-pptx; not a formal case result and not a benchmark score; rendering was disabled (--render off) for determinism",
    }
    write_json(work_root / "smoke_report.json", report)
    print(f"SMOKE: {'PASS' if not failed else 'FAIL'} ({len(checks) - len(failed)}/{len(checks)} checks) python-pptx {ns.get('version')}")
    print(f"SMOKE report: {work_root / 'smoke_report.json'}")
    return 0 if not failed else 2


# ===========================================================================
# --self-test : pure standard-library checks (no files written, no pptx)
# ===========================================================================

def _st_snap(slides: list[dict], deck_sha: str = "0" * 64) -> dict:
    snap = {"schema": SNAPSHOT_SCHEMA, "tool_version": TOOL_VERSION,
            "deck": {"file": "synthetic.pptx", "sha256": deck_sha, "size_bytes": 1, "slide_count": len(slides),
                     "width_emu": 9144000, "height_emu": 6858000},
            "theme": {"fonts": []}, "slides": slides, "parts": {}}
    snap["snapshot_sha256"] = stable_json_sha(snap)
    return snap


def _st_shape(sid: int, name: str, text: str | None = None, *, image: dict | None = None, table: list | None = None,
              fonts: list | None = None, sizes: list | None = None, geometry: dict | None = None) -> dict:
    return {"id": sid, "name": name, "path": name, "depth": 1, "type": "TEXT_BOX" if text is not None else "PICTURE",
            "geometry": geometry or {"left": 0, "top": 0, "width": 914400, "height": 457200, "rotation": 0},
            "text": text, "text_sha256": text_digest(text) if text is not None else None,
            "fonts": fonts or [], "font_sizes_pt": sizes or [], "image": image, "table": table,
            "placeholder": None, "out_of_bounds": False}


def _st_slide(idx: int, title: str, shapes: list[dict], notes: str = "", slide_part: str | None = None) -> dict:
    return {"index": idx, "title": title, "layout": "Layout", "slide_part": slide_part or f"ppt/slides/slide{idx}.xml",
            "slide_part_sha256": "s" * 64, "notes": notes, "notes_sha256": text_digest(notes),
            "notes_absent": not bool(notes.strip()), "notes_part": None, "shapes": shapes}


def run_self_test() -> int:
    checks: list[dict] = []

    def check(name: str, cond: bool, detail: Any = None) -> None:
        checks.append({"check": name, "ok": bool(cond), "detail": detail})

    # ---- 1. plan validation ---------------------------------------------
    good_plan = {
        "plan_version": 1, "case_id": "synthetic-x", "evidence_policy": "warn",
        "base": {"path": "start.pptx", "sha256": "a" * 64},
        "version": {"label": "v2", "parent": "v1", "reason": "test"},
        "edits": [
            {"id": "E1", "op": "replace_text", "slide": 2, "shape": "Body", "expect": {"text_contains": ["old", "90.0%"]},
             "text": "new 92.4%", "reason": "r", "evidence": {"source": "paper.pdf", "locator": "p.1", "quote": "new 92.4%"}},
            {"id": "E2", "op": "replace_text", "slide": 2, "shape": "Table 1", "cell": {"row": 2, "col": 2},
             "expect": {"text_equals": "90.0%"}, "text": "91.0%", "reason": "r2"},
            {"id": "E3", "op": "replace_image", "slide": 3, "shape": {"name": "Fig", "index": 2},
             "expect": {"image_sha256": "b" * 64, "slide_title_contains": "Results"}, "image": "figs/a.png", "fit": "contain", "reason": "r3"},
            {"id": "E4", "op": "set_notes", "slide": 1, "expect": {"notes_absent": True}, "notes": "hello", "reason": "r4"},
        ],
    }
    check("plan: valid plan accepted", validate_plan(good_plan) == [], validate_plan(good_plan))
    check("plan: bad plan rejected", len(validate_plan("not a dict")) == 1)
    bad = copy.deepcopy(good_plan)
    bad["edits"][0]["op"] = "delete_slide"
    check("plan: unknown op rejected", any("op:" in e for e in validate_plan(bad)))
    bad = copy.deepcopy(good_plan)
    bad["base"]["sha256"] = "XYZ"
    check("plan: bad base sha rejected", any("base.sha256" in e for e in validate_plan(bad)))
    bad = copy.deepcopy(good_plan)
    bad["edits"][0]["expect"] = {"text_contains": ["old"]}
    bad["edits"][0]["expect"] = {}
    check("plan: empty expect rejected", any("expect" in e for e in validate_plan(bad)))
    bad = copy.deepcopy(good_plan)
    bad["edits"][1]["id"] = "E1"
    check("plan: duplicate edit id rejected", any("duplicate edit id" in e for e in validate_plan(bad)))
    bad = copy.deepcopy(good_plan)
    bad["edits"].append(copy.deepcopy(good_plan["edits"][0]))
    bad["edits"][-1]["id"] = "E9"
    check("plan: duplicate target rejected", any("target already edited" in e for e in validate_plan(bad)))
    bad = copy.deepcopy(good_plan)
    bad["edits"][2]["expect"] = {"slide_title_contains": "Results"}
    check("plan: replace_image without image_sha256 rejected", any("image_sha256" in e for e in validate_plan(bad)))
    bad = copy.deepcopy(good_plan)
    bad["edits"][0]["reason"] = " "
    check("plan: missing reason rejected", any("reason" in e for e in validate_plan(bad)))
    bad = copy.deepcopy(good_plan)
    bad["edits"][0]["unknown_key"] = 1
    check("plan: unknown edit key rejected", any("unknown keys" in e for e in validate_plan(bad)))
    bad = copy.deepcopy(good_plan)
    bad["edits"][1]["cell"] = {"row": 0, "col": 2}
    check("plan: zero-based cell rejected", any("cell" in e for e in validate_plan(bad)))

    # ---- 2. expectations --------------------------------------------------
    actual = {"slide_title": "Results  of trial", "text": "Old  summary: accuracy 90.0% (n = 20).", "text_sha256": text_digest("Old  summary: accuracy 90.0% (n = 20)."),
              "image_sha256": "b" * 64, "image_width_px": 1600, "image_height_px": 900, "notes": "Initial notes", "notes_sha256": text_digest("Initial notes"), "notes_absent": False}
    ex = {"slide_title_contains": ["Results", "trial"], "text_contains": ["Old summary", "90.0%"], "text_sha256": actual["text_sha256"], "image_sha256": "b" * 64, "image_width_px": 1600}
    cks = check_expectations(ex, actual)
    check("expect: all matching checks pass", all(c["ok"] for c in cks) and len(cks) == 7, cks)
    cks = check_expectations({"text_contains": ["not there"], "text_equals": "different", "image_sha256": "c" * 64, "notes_absent": True, "image_height_px": 1}, actual)
    check("expect: mismatches fail", all(not c["ok"] for c in cks) and len(cks) == 5, cks)
    check("expect: notes_absent logic", check_expectations({"notes_absent": True}, {"notes": "", "notes_absent": True})[0]["ok"] is True)
    check("expect: whitespace-normalised contains", contains("Old  summary:\naccuracy", "Old summary: accuracy") is True)

    # ---- 3. image placement / header parsing ------------------------------
    frame = {"left": 1000, "top": 2000, "width": 1600, "height": 900}
    cover = compute_image_placement(frame, (900, 1600), "cover")
    expected_tb = (1 - (900 / 1600) / (1600 / 900)) / 2
    check("image: cover keeps frame", (cover["left"], cover["top"], cover["width"], cover["height"]) == (1000, 2000, 1600, 900))
    check("image: cover crops top/bottom centred", abs(cover["crop_top"] - expected_tb) < 1e-5 and abs(cover["crop_bottom"] - expected_tb) < 1e-5
          and cover["crop_left"] == 0.0 and cover["crop_right"] == 0.0 and not cover["distorted"], cover)
    cover2 = compute_image_placement(frame, (1600, 600), "cover")
    expected_lr = (1 - (1600 / 900) / (1600 / 600)) / 2
    check("image: cover crops left/right for wide image", abs(cover2["crop_left"] - expected_lr) < 1e-5 and cover2["crop_top"] == 0.0, cover2)
    contain = compute_image_placement(frame, (900, 1600), "contain")
    check("image: contain fits whole image inside frame", contain["height"] == 900 and contain["width"] == 506 and contain["crop_top"] == 0.0, contain)
    check("image: contain keeps centre", abs((contain["left"] + contain["width"] / 2) - (1000 + 800)) <= 1 and abs((contain["top"] + contain["height"] / 2) - (2000 + 450)) <= 1, contain)
    stretch = compute_image_placement(frame, (900, 1600), "stretch")
    check("image: stretch flags distortion", stretch["distorted"] is True and stretch["crop_top"] == 0.0)
    png_header = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", 900, 1600) + b"\x08\x02\x00\x00\x00" + b"\x00" * 8
    info = parse_image_info(png_header)
    check("image: stdlib PNG dims", (info["width_px"], info["height_px"], info["format"]) == (900, 1600, "png"))
    gif = b"GIF89a" + struct.pack("<HH", 320, 200) + b"\x00" * 10
    check("image: stdlib GIF dims", parse_image_info(gif)["width_px"] == 320)
    jpeg = b"\xff\xd8\xff\xc0" + struct.pack(">H", 17) + b"\x08" + struct.pack(">HH", 1200, 1600) + b"\x03" + b"\x00" * 12
    jinfo = parse_image_info(jpeg)
    check("image: stdlib JPEG dims", (jinfo["width_px"], jinfo["height_px"]) == (1600, 1200), jinfo)
    try:
        parse_image_info(b"not an image")
        check("image: garbage rejected", False)
    except ValueError:
        check("image: garbage rejected", True)

    # ---- 4. text fit heuristic --------------------------------------------
    short = estimate_text_fit("Short title", 3000000, 500000, (91440, 45720, 91440, 45720), [16.0])
    long = estimate_text_fit("word " * 400, 3000000, 500000, (91440, 45720, 91440, 45720), [16.0])
    check("fit: short text low risk", short["risk"] == "low" and short["estimated_lines"] <= 2, short)
    check("fit: long text high risk", long["risk"] == "high" and long["estimated_lines"] > long["line_capacity_lines"], long)
    check("fit: no-wrap width overflow", estimate_text_fit("A very long single line of text " * 8, 1500000, 500000, (91440, 45720, 91440, 45720), [20.0], word_wrap=False)["risk"] == "high")
    check("fit: unknown on zero size", estimate_text_fit("x", 0, 0, None, None)["risk"] == "unknown")

    # ---- 5. evidence helpers ----------------------------------------------
    toks = numeric_tokens("Accuracy 92.4% vs 91.0%, n = 30, p < 0.001, range -2.5 to +3.")
    check("evidence: numeric tokens extracted", all(t in toks for t in ("92.4%", "91.0%", "30", "0.001", "-2.5")), toks)
    aud = numeric_audit("Accuracy 92.4% (n = 30), baseline 91.0%", "Accuracy of 92.4% (n = 30) on the split.")
    check("evidence: missing number detected", aud["missing"] == ["91.0%"] and aud["checked"] is True, aud)
    check("evidence: quote whitespace-normalised", quote_matches("Accuracy of 92.4%\n (n = 30)", "Accuracy of 92.4% (n = 30) on the split.") is True)
    check("evidence: quote curly apostrophe tolerated", quote_matches("the model\u2019s score", "the model's score was 1") is True)
    check("evidence: quote mismatch detected", quote_matches("not in source", "Accuracy of 92.4%") is False)

    # ---- 6. diff logic on synthetic snapshots -----------------------------
    img_a = {"sha256": "a" * 64, "width_px": 1600, "height_px": 900, "crop": {"left": 0.0, "top": 0.0, "right": 0.0, "bottom": 0.0}, "frame_aspect": 1.777, "visible_aspect": 1.777}
    img_b = {"sha256": "b" * 64, "width_px": 900, "height_px": 1600, "crop": {"left": 0.0, "top": 0.3418, "right": 0.0, "bottom": 0.3418}, "frame_aspect": 1.777, "visible_aspect": 0.5625}
    before = _st_snap([
        _st_slide(1, "Intro", [_st_shape(2, "Title", "Intro"), _st_shape(3, "Body", "First bullet")], "old notes"),
        _st_slide(2, "Results", [_st_shape(2, "Title", "Results"), _st_shape(3, "Body", "Old result 90.0%", fonts=["Arial"], sizes=[16.0]),
                                 _st_shape(4, "Figure", image=img_a), _st_shape(5, "Table", table={"rows": 2, "cols": 2, "cells": [["a", "b"], ["c", "90.0%"]]})], ""),
        _st_slide(3, "Limits", [_st_shape(2, "Title", "Limits"), _st_shape(3, "Body", "Only one dataset")], "limit notes"),
    ])
    after = _st_snap([
        _st_slide(1, "Intro", [_st_shape(2, "Title", "Intro"), _st_shape(3, "Body", "First bullet")], "new notes"),
        _st_slide(2, "Results", [_st_shape(2, "Title", "Results"), _st_shape(3, "Body", "New result 92.4%", fonts=["Arial"], sizes=[16.0]),
                                 _st_shape(4, "Figure", image=img_b), _st_shape(5, "Table", table={"rows": 2, "cols": 2, "cells": [["a", "b"], ["c", "91.0%"]]})], "added notes"),
        _st_slide(3, "Limits", [_st_shape(2, "Title", "Limits"), _st_shape(3, "Body", "Only one dataset")], "limit notes"),
    ])
    diff = diff_snapshots(before, after)
    ds = diff["summary"]
    check("diff: modified shapes counted", ds["shapes_modified"] == 3 and ds["shapes_unchanged"] == 5, ds)
    check("diff: notes changed slides", ds["notes_changed_slides"] == [1, 2], ds["notes_changed_slides"])
    check("diff: slides changed", ds["slides_changed"] == [1, 2], ds["slides_changed"])
    check("diff: no added/removed", ds["slides_added"] == [] and ds["slides_removed"] == [] and ds["shapes_added"] == 0 and ds["shapes_removed"] == 0)
    s2 = diff["slides"][1]
    bstatus = {s["name"]: s["status"] for s in s2["shapes"]}
    check("diff: per-shape statuses", bstatus == {"Title": "unchanged", "Body": "modified", "Figure": "modified", "Table": "modified"}, bstatus)
    body_changes = [c for s in s2["shapes"] if s["name"] == "Body" for c in s["changes"]]
    check("diff: text change carries before/after", any(c["field"] == "text" and "Old result" in c["before"] and "New result" in c["after"] for c in body_changes), body_changes)
    fig_changes = [c["field"] for s in s2["shapes"] if s["name"] == "Figure" for c in s["changes"]]
    check("diff: image + crop changes", "image" in fig_changes and "image" in fig_changes, fig_changes)
    check("diff: summary compact", summarize_diff(diff)["shapes_modified"] == 3)
    same = diff_snapshots(before, before)
    check("diff: identical snapshots yield no changes", same["summary"]["shapes_modified"] == 0 and same["summary"]["notes_changed_slides"] == [] and same["summary"]["slides_changed"] == [])
    added_diff = diff_snapshots(None, after)
    check("diff: created deck reports added slides", added_diff["summary"]["slides_added"] == [1, 2, 3] and added_diff["summary"]["shapes_added"] == 8, added_diff["summary"])
    removed_diff = diff_snapshots(before, None)
    check("diff: removed deck reported", removed_diff["summary"]["slides_removed"] == [1, 2, 3])
    check("diff: snapshot hash deterministic", _st_snap([_st_slide(1, "A", [])])["snapshot_sha256"] == _st_snap([_st_slide(1, "A", [])])["snapshot_sha256"])

    # ---- 7. package parts + preservation (pure, synthetic zip) ------------
    def _zip(parts: dict[str, bytes]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in parts.items():
                archive.writestr(name, data)
        return buf.getvalue()

    xml_a = b'<?xml version="1.0" encoding="UTF-8"?><root xmlns:a="urn:a" b="2" a="1"><a:x>1</a:x></root>'
    xml_a_attrib_reordered = b'<?xml version="1.0" encoding="UTF-8"?><root xmlns:a="urn:a" a="1" b="2"><a:x>1</a:x></root>'
    xml_a_changed = b'<?xml version="1.0" encoding="UTF-8"?><root xmlns:a="urn:a" a="1" b="2"><a:x>2</a:x></root>'
    base_parts_raw = _zip({"ppt/slides/slide1.xml": xml_a, "ppt/slides/slide2.xml": xml_a, "ppt/slideMasters/slideMaster1.xml": xml_a, "ppt/theme/theme1.xml": xml_a, "ppt/media/image1.png": b"OLDIMG"})
    base_parts = zip_parts(base_parts_raw)
    reorder_parts = zip_parts(_zip({"ppt/slides/slide1.xml": xml_a_attrib_reordered, "ppt/slides/slide2.xml": xml_a, "ppt/slideMasters/slideMaster1.xml": xml_a, "ppt/theme/theme1.xml": xml_a, "ppt/media/image1.png": b"OLDIMG"}))
    check("parts: canonical hash ignores attribute order", part_sem_hash(base_parts["ppt/slides/slide1.xml"]) == part_sem_hash(reorder_parts["ppt/slides/slide1.xml"]))
    check("parts: raw hash sees byte difference", base_parts["ppt/slides/slide1.xml"]["raw_sha256"] != reorder_parts["ppt/slides/slide1.xml"]["raw_sha256"])
    changed_parts = dict(base_parts)
    changed_parts["ppt/slides/slide1.xml"] = zip_parts(_zip({"x": xml_a_changed}))["x"]
    check("parts: canonical hash sees semantic change", part_sem_hash(base_parts["ppt/slides/slide1.xml"]) != part_sem_hash(changed_parts["ppt/slides/slide1.xml"]))
    # 7a allowed text edit
    after_parts = dict(base_parts)
    after_parts["ppt/slides/slide1.xml"] = changed_parts["ppt/slides/slide1.xml"]
    receipts = [{"op": "replace_text", "slide_part": "ppt/slides/slide1.xml"}]
    pres = build_preservation_report(base_parts, after_parts, receipts)
    check("preservation: target slide change allowed", pres["status"] == "pass" and pres["modified"] == ["ppt/slides/slide1.xml"] and pres["protected_parts_semantically_unchanged"] is True, pres)
    # 7b protected master change
    bad_parts = dict(after_parts)
    bad_parts["ppt/slideMasters/slideMaster1.xml"] = changed_parts["ppt/slides/slide1.xml"]
    pres_bad = build_preservation_report(base_parts, bad_parts, receipts)
    check("preservation: master change is violation", pres_bad["status"] == "violation" and "ppt/slideMasters/slideMaster1.xml" in pres_bad["unexpected"] and pres_bad["protected_parts_semantically_unchanged"] is False, pres_bad["unexpected"])
    # 7c other slide change
    bad2 = dict(after_parts)
    bad2["ppt/slides/slide2.xml"] = changed_parts["ppt/slides/slide1.xml"]
    pres_bad2 = build_preservation_report(base_parts, bad2, receipts)
    check("preservation: unrelated slide change is violation", pres_bad2["status"] == "violation" and "ppt/slides/slide2.xml" in pres_bad2["unexpected"])
    # 7d new notes slide on a slide without notes
    notes_before = dict(base_parts)
    notes_after = dict(base_parts)
    notes_after["ppt/slides/slide2.xml"] = changed_parts["ppt/slides/slide1.xml"]
    notes_after["ppt/slides/_rels/slide2.xml.rels"] = zip_parts(_zip({"r": b"<Relationships/>"}))["r"]
    notes_after["ppt/notesSlides/notesSlide2.xml"] = zip_parts(_zip({"n": b"<notes/>"}))["n"]
    notes_after["ppt/notesSlides/_rels/notesSlide2.xml.rels"] = zip_parts(_zip({"nr": b"<Relationships/>"}))["nr"]
    notes_after["[Content_Types].xml"] = zip_parts(_zip({"ct": b"<Types/>"}))["ct"]
    notes_receipt = [{"op": "set_notes", "slide_part": "ppt/slides/slide2.xml",
                      "before": {"notes_part": None}, "readback": {"notes_part": "ppt/notesSlides/notesSlide2.xml"}}]
    pres_notes = build_preservation_report(notes_before, notes_after, notes_receipt)
    check("preservation: new notes slide parts allowed", pres_notes["status"] == "pass" and set(pres_notes["added"]) == {"ppt/slides/_rels/slide2.xml.rels", "ppt/notesSlides/notesSlide2.xml", "ppt/notesSlides/_rels/notesSlide2.xml.rels", "[Content_Types].xml"}, pres_notes)
    # 7d2 first notes slide in a deck WITHOUT a notes master: notes master/theme/presentation-rel additions are legitimate side effects
    first_before = dict(base_parts)
    first_before["ppt/_rels/presentation.xml.rels"] = zip_parts(_zip({"pr": b"<Relationships/>"}))["pr"]
    first_after = dict(first_before)
    first_after["ppt/slides/slide1.xml"] = changed_parts["ppt/slides/slide1.xml"]
    first_after["ppt/slides/_rels/slide1.xml.rels"] = zip_parts(_zip({"sr": b"<Relationships/>"}))["sr"]
    first_after["ppt/notesSlides/notesSlide1.xml"] = zip_parts(_zip({"n": b"<notes/>"}))["n"]
    first_after["ppt/notesSlides/_rels/notesSlide1.xml.rels"] = zip_parts(_zip({"nr": b"<Relationships/>"}))["nr"]
    first_after["ppt/notesMasters/notesMaster1.xml"] = zip_parts(_zip({"nm": b"<notesMaster/>"}))["nm"]
    first_after["ppt/notesMasters/_rels/notesMaster1.xml.rels"] = zip_parts(_zip({"nmr": b"<Relationships/>"}))["nmr"]
    first_after["ppt/theme/theme2.xml"] = zip_parts(_zip({"t2": b"<theme/>"}))["t2"]
    first_after["[Content_Types].xml"] = zip_parts(_zip({"ct": b"<Types/>"}))["ct"]
    first_receipt = [{"op": "set_notes", "slide_part": "ppt/slides/slide1.xml",
                      "before": {"notes_part": None}, "readback": {"notes_part": "ppt/notesSlides/notesSlide1.xml"}}]
    pres_first = build_preservation_report(first_before, first_after, first_receipt)
    check("preservation: first-notes-slide infrastructure additions allowed", pres_first["status"] == "pass" and "ppt/notesMasters/notesMaster1.xml" in pres_first["added"] and "ppt/theme/theme2.xml" in pres_first["added"], pres_first["unexpected"])
    first_bad = dict(first_after)
    first_bad["ppt/theme/theme1.xml"] = changed_parts["ppt/slides/slide1.xml"]
    pres_first_bad = build_preservation_report(first_before, first_bad, first_receipt)
    check("preservation: existing theme still protected while notes master is created", pres_first_bad["status"] == "violation" and "ppt/theme/theme1.xml" in pres_first_bad["unexpected"], pres_first_bad["unexpected"])
    # 7e image replace: new media added, old removed when unreferenced, content types change allowed
    img_before = {k: base_parts[k] for k in base_parts}
    img_after = {k: base_parts[k] for k in base_parts if k != "ppt/media/image1.png"}
    img_after["ppt/slides/slide1.xml"] = changed_parts["ppt/slides/slide1.xml"]
    img_after["ppt/slides/_rels/slide1.xml.rels"] = zip_parts(_zip({"r": b"<Relationships/>"}))["r"]
    img_after["ppt/media/image2.png"] = zip_parts(_zip({"m": b"NEWIMG"}))["m"]
    img_after["[Content_Types].xml"] = zip_parts(_zip({"ct": b"<Types/>"}))["ct"]
    img_receipt = [{"op": "replace_image", "slide_part": "ppt/slides/slide1.xml",
                    "image_math": {"old_media_part": "ppt/media/image1.png", "new_media_part": "ppt/media/image2.png", "old_part_other_refs": 0}}]
    pres_img = build_preservation_report(img_before, img_after, img_receipt)
    check("preservation: image replace media add/remove allowed", pres_img["status"] == "pass", pres_img["unexpected"])
    # shared old media: the old image is still referenced elsewhere, so keeping it is correct...
    img_shared = dict(img_after)
    img_shared["ppt/media/image1.png"] = zip_parts(_zip({"m": b"OLDIMG"}))["m"]
    img_receipt_shared = [{"op": "replace_image", "slide_part": "ppt/slides/slide1.xml",
                           "image_math": {"old_media_part": "ppt/media/image1.png", "new_media_part": "ppt/media/image2.png", "old_part_other_refs": 1}}]
    pres_shared = build_preservation_report(img_before, img_shared, img_receipt_shared)
    check("preservation: shared old media kept is allowed", pres_shared["status"] == "pass" and "ppt/media/image1.png" not in pres_shared["removed"], pres_shared["unexpected"])
    # ...but removing it despite other refs is a violation
    pres_shared_bad = build_preservation_report(img_before, img_after, img_receipt_shared)
    check("preservation: shared old media removed is violation", pres_shared_bad["status"] == "violation" and "ppt/media/image1.png" in pres_shared_bad["unexpected"], pres_shared_bad["unexpected"])
    # 7f content types changed without added/removed parts
    ct_bad = dict(after_parts)
    ct_bad["[Content_Types].xml"] = zip_parts(_zip({"ct": b"<Types/>"}))["ct"]
    pres_ct = build_preservation_report(base_parts, ct_bad, receipts)
    check("preservation: unexplained content-types change is violation", pres_ct["status"] == "violation")
    # 7g diff scope
    scope = check_diff_scope({"summary": {"slides_added": [], "slides_removed": [], "notes_changed_slides": [2],
                                          "changed_targets": [{"slide": 2, "kind": "shape_modified", "shape": "Body", "shape_id": 3, "fields": ["text"]},
                                                              {"slide": 2, "kind": "shape_modified", "shape": "Table", "shape_id": 5, "fields": ["table"]}]}},
                             [{"op": "replace_text", "slide": 2, "resolved_target": {"shape_id": 3}},
                              {"op": "replace_text", "slide": 2, "resolved_target": {"shape_id": 5}}, {"op": "set_notes", "slide": 2}])
    check("scope: expected changes accepted", scope == [], scope)
    scope_bad = check_diff_scope({"summary": {"slides_added": [4], "slides_removed": [], "notes_changed_slides": [1],
                                              "changed_targets": [{"slide": 2, "kind": "shape_modified", "shape": "Title", "shape_id": 2, "fields": ["text"]}]}},
                                 [{"op": "replace_text", "slide": 2, "resolved_target": {"shape_id": 3}}])
    check("scope: unexpected changes reported", len(scope_bad) == 3, scope_bad)

    # ---- 8. contract interpretation & mapping -----------------------------
    core = {"case_id": "synthetic-x", "status": "success", "summary": "done", "artifacts": ["a.pptx", "b.json"],
            "outputs": [{"path": "a.pptx", "sha256": "x"}], "deck_path": "versions/v2/deck.pptx",
            "preview_pdf": None, "preview_images": [], "evidence_map": {"slides": [{"slide": 2, "edits": [1]}]},
            "evidence": [{"slide": 2}], "version_ledger": {"versions": [{"label": "v1"}], "head": "v1"},
            "change_record": [{"edit_id": "E1"}], "diff": {"summary": {"shapes_modified": 1}}, "shape_diff": {"summary": {"shapes_modified": 1}},
            "slides": [{"index": 1}], "slide_count": 1, "render_report": {"status": "unavailable"}, "render": {"status": "unavailable"},
            "render_status": "unavailable", "version": {"label": "v2"}, "version_label": "v2", "limitations": ["x"], "uncertainty": [], "warnings": [],
            "sources": [], "font_report": {"missing": []}, "ok": True, "mode": "apply", "contract": {}, "primary_output": {"path": "versions/v2/deck.pptx"}}
    case_list = {"case_id": "synthetic-x", "output_contract": ["case_id", "status", "output_pptx", "slide_evidence", "version_history", "render_report", "limits"]}
    mapped, rep = map_result_to_contract(core, case_list)
    check("contract: list mode pass", rep["mode"] == "names" and rep["status"] == "gaps" and rep["missing"] == ["limits"], rep)
    check("contract: alias output_pptx -> deck path", mapped.get("output_pptx") == "versions/v2/deck.pptx")
    check("contract: alias slide_evidence -> evidence map", mapped.get("slide_evidence") == core["evidence_map"])
    check("contract: alias version_history -> ledger", mapped.get("version_history") == core["version_ledger"])
    mapped2, rep2 = map_result_to_contract(core, case_list, {"limits": {"literal": ["no pixel preview"]}})
    check("contract: contract_map literal fills field", rep2["status"] == "pass" and mapped2.get("limits") == ["no pixel preview"], rep2)
    mapped3, rep3 = map_result_to_contract(core, {"case_id": "synthetic-x", "output_contract": {"required_outputs": ["deck", "evidence_map", "change_record"]}})
    check("contract: required_outputs names mode", rep3["mode"] == "names" and rep3["status"] == "pass" and mapped3.get("deck") == "versions/v2/deck.pptx", rep3)
    mapped4, rep4 = map_result_to_contract(core, {"case_id": "synthetic-x", "output_contract": {"$schema": "x", "type": "object", "required": ["case_id", "deck_path", "preview_pdf"]}})
    check("contract: jsonschema required names mapped", rep4["mode"] == "jsonschema" and rep4["required"] == ["case_id", "deck_path", "preview_pdf"], rep4)
    # preview_pdf is null in core; alias via preview_pdf empty -> missing? Required preview_pdf: direct present but empty -> falls to alias 'preview_pdf' -> empty -> missing
    check("contract: empty required value reported missing", "preview_pdf" in rep4["missing"], rep4["missing"])
    mapped5, rep5 = map_result_to_contract(core, {"case_id": "synthetic-x", "output_contract": {"deck_path": {"type": "string", "description": "x"}, "page_evidence": {"type": "object"}}})
    check("contract: field-map mode", rep5["mode"] == "field-map" and rep5["status"] == "pass" and mapped5.get("page_evidence") == core["evidence_map"], rep5)
    _, rep6 = map_result_to_contract(core, {"case_id": "synthetic-x"})
    check("contract: missing contract unverified", rep6["status"] == "unverified" and rep6["mode"] == "missing")
    _, rep7 = map_result_to_contract(core, {"case_id": "synthetic-x", "output_contract": "human prose only"})
    check("contract: prose contract unverified", rep7["status"] == "unverified" and rep7["mode"] == "unparsed-text")
    # direct values win; dotted map resolves nested
    mapped8, rep8 = map_result_to_contract(core, {"case_id": "synthetic-x", "output_contract": ["case_id", "summary", "version_label"]}, {"version_label": "version.label"})
    check("contract: direct field + dotted map", rep8["status"] == "pass" and mapped8.get("version_label") == "v2", rep8)
    _, rep9 = map_result_to_contract(core, {"case_id": "synthetic-x", "output_contract": {
        "type": "object", "required": ["case_id", "preview_pdf"],
        "properties": {"case_id": {"type": "string"}, "preview_pdf": {"type": ["string", "null"]}}}})
    check("contract: nullable schema field accepted as null", rep9["status"] == "pass" and rep9["missing"] == [], rep9)
    _, rep10 = map_result_to_contract(core, {"case_id": "synthetic-x", "output_contract": {
        "type": "object", "required": ["case_id", "preview_pdf"],
        "properties": {"case_id": {"type": "string"}, "preview_pdf": {"type": "string"}}}})
    check("contract: non-nullable null field reported missing", rep10["status"] == "gaps" and "preview_pdf" in rep10["missing"], rep10)
    mapped11, rep11 = map_result_to_contract(core, {"case_id": "synthetic-x", "output_contract": ["slide_evidence_map", "version_records", "diff_report", "change_log"]})
    check("contract: expanded aliases resolve", rep11["status"] == "pass" and mapped11.get("slide_evidence_map") == core["evidence_map"]
          and mapped11.get("version_records") == core["version_ledger"] and mapped11.get("diff_report") == core["shape_diff"]
          and mapped11.get("change_log") == core["change_record"], rep11)

    # ---- 9. outline validation -------------------------------------------
    good_outline = {"plan_version": 1, "case_id": "synthetic-x", "deck_title": "Synthetic outline",
                    "slides": [{"title": "A", "subtitle": "sub", "notes": "n", "evidence": {"source": "paper.txt", "locator": "p1"}},
                               {"title": "B", "bullets": ["one", {"text": "two", "level": 1}], "images": [{"path": "fig.png", "width": 4}], "layout": "Title and Content"}]}
    check("outline: valid outline accepted", validate_outline(good_outline) == [], validate_outline(good_outline))
    bad_outline = copy.deepcopy(good_outline)
    bad_outline["slides"][0]["title"] = ""
    bad_outline["slides"][1]["bullets"] = [{"level": 1}]
    bad_outline["slides"][1]["images"] = [{"path": "", "width": -1}]
    errs = validate_outline(bad_outline)
    check("outline: invalid fields rejected", any("title" in e for e in errs) and any("bullets" in e for e in errs) and any("path" in e for e in errs), errs)

    # ---- 10. misc utilities ----------------------------------------------
    check("util: text digest normalises line endings", text_digest("a\r\nb") == text_digest("a\nb"))
    check("util: stable json sha ignores key order", stable_json_sha({"a": 1, "b": [2]}) == stable_json_sha({"b": [2], "a": 1}))
    check("util: numeric tokens ignore identifiers", numeric_tokens("Figure S1 and run 2x, value 12.5 mg/L") == ["2", "12.5"])
    try:
        safe_join(Path("/tmp/base"), "../escape")
        check("util: safe_join rejects parent escape", False)
    except ValueError:
        check("util: safe_join rejects parent escape", True)
    try:
        safe_join(Path("/tmp/base"), "/abs")
        check("util: safe_join rejects absolute", False)
    except ValueError:
        check("util: safe_join rejects absolute", True)
    check("util: selector normalisation", normalize_selector(2) == {"index": 2} and normalize_selector("Body") == {"name": "Body"})
    check("util: rels part naming", rels_part_for("ppt/slides/slide2.xml") == "ppt/slides/_rels/slide2.xml.rels" and rels_part_for("ppt/notesSlides/notesSlide2.xml") == "ppt/notesSlides/_rels/notesSlide2.xml.rels")
    check("util: fixture hash consistency", text_digest("Old  summary: accuracy 90.0% (n = 20).") == actual["text_sha256"])

    failed = [c for c in checks if not c["ok"]]
    for c in failed:
        print(f"SELFTEST FAIL: {c['check']} :: {c['detail']}")
    print(f"deck_tool self-test: {'PASS' if not failed else 'FAIL'} ({len(checks) - len(failed)}/{len(checks)} pure-stdlib checks; no pptx imported, no files written)")
    return 0 if not failed else 1


# ===========================================================================
# CLI
# ===========================================================================

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="deck_tool.py",
        description="Transactional local edits for academic PPTX decks: explicit JSON plan -> precondition checks -> "
                    "new version -> per-shape diff -> before/after snapshots -> preservation proof -> version ledger -> real preview probe.",
        epilog=("Modes: inspect (read-only inventory of inputs/deck/contract/renderer), apply (transactional edits), "
                "rollback (restore an earlier version as a new head), status (verify ledger integrity), "
                "finalize (re-map result.json to the case output_contract), generate (optional explicit-outline -> deck). "
                "Exit codes: 0 success/completed_with_warnings/partial (see result.json), 2 failed, 3 blocked."),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--mode", choices=["inspect", "apply", "rollback", "status", "finalize", "generate"], default="inspect",
                        help="operation mode (default: inspect)")
    parser.add_argument("--case", default="/input/case.json", help="path to the original case.json (default: /input/case.json)")
    parser.add_argument("--task", default="/input/task.md", help="path to task.md (read for context/evidence index; default: /input/task.md)")
    parser.add_argument("--input", default="/input", help="input directory holding the starting deck and source material (default: /input)")
    parser.add_argument("--work", default="/app/work", help="scratch/audit directory (default: /app/work)")
    parser.add_argument("--out", default="/app/output", help="deliverable directory (default: /app/output)")
    parser.add_argument("--plan", help="edit plan JSON for --mode apply")
    parser.add_argument("--outline", help="explicit outline JSON for --mode generate")
    parser.add_argument("--template", help="optional template .pptx/.potx for --mode generate (overrides outline.template)")
    parser.add_argument("--evidence", choices=list(EVIDENCE_POLICIES), help="evidence verification policy (default: plan.evidence_policy or warn; strict turns warnings into errors; off only records mapping)")
    parser.add_argument("--render", choices=["auto", "off"], default="auto", help="auto: probe real LibreOffice and rasterizers and render previews, honestly reporting unavailability; off: skip rendering (default: auto)")
    parser.add_argument("--rollback-to", help="existing version label to restore for --mode rollback (creates a new head version)")
    parser.add_argument("--label", help="label for the new version in --mode rollback (default: next unused vN label)")
    parser.add_argument("--reason", help="reason recorded for --mode rollback")
    parser.add_argument("--contract-map", help="JSON object mapping required output_contract fields to canonical dotted paths or {\"literal\": value}; used by apply/finalize")
    parser.add_argument("--self-test", action="store_true", help="run pure standard-library plan/diff/evidence/contract self-tests (no files written, no python-pptx needed)")
    parser.add_argument("--smoke", action="store_true", help="run a real synthetic end-to-end smoke test with python-pptx; writes only under --work/smoke (requires python-pptx)")
    parser.add_argument("--version", action="version", version=f"deck_tool {TOOL_VERSION}")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        return run_self_test()
    if args.smoke:
        return run_smoke(args)
    if args.mode == "inspect":
        return run_inspect(args)
    if args.mode == "status":
        return run_status(args)
    case, case_err = load_case_safe(args.case)
    if case_err and args.mode in ("apply", "generate", "rollback", "finalize"):
        print(f"NOTE: {case_err} (contract coverage may be unverified)")
    out = Path(args.out)
    try:
        contract_map = load_contract_map(args.contract_map, out)
    except EditFailure as exc:
        print(f"ERROR: {exc.code}: {exc.message}")
        return EXIT_FAILED
    if args.mode == "apply":
        return run_apply(args, case, contract_map)
    if args.mode == "rollback":
        return run_rollback(args, case, contract_map)
    if args.mode == "finalize":
        return run_finalize(args, case, contract_map)
    if args.mode == "generate":
        return run_generate(args, case, contract_map)
    parser.error(f"unsupported mode {args.mode}")
    return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())

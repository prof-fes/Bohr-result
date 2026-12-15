#!/usr/bin/env python3
"""G04 label correction + bilingual typesetting tool (standard library only).

Commands (positional):
  plan          Read /input/case.json + task.md + runtime resources, build the exact
                label plan using ONLY text/language/order given in the input
                (never translates or drops qualifiers), write label_plan.json.
  apply-svg     Safely replace only the target labels in an editable SVG: exact
                codepoint text, wrapping/font-size/bounds estimates, and a proof
                that every non-target element/text/attribute is unchanged.
  bitmap-plan   Prepare exact edit prompts + real image-tool call plan for raster
                originals (blocked if no image editing tool is declared).
  check-bitmap  Validate a raster output (signature/dimensions) and run OCR label
                checks only if a real OCR tool is available; otherwise mark the
                text check unverified. Bitmap visual checks always remain manual.
  audit         Audit actual outputs in --out against label_plan.json: codepoint
                exactness, language/order assembly, non-target structure diff,
                layout/overlap estimates, OCR status and missing tools.

Exit codes: 0 = pass/ready, 3 = needs review / mapping / missing tool, 2 = failure.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Optional

SCHEMA_VERSION = "1.0"
SCRIPT_VERSION = "1.0.0"

FIGURE_EXTS = {".svg", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".pdf", ".eps", ".gif"}
RASTER_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".gif"}
IMAGE_EXTS = FIGURE_EXTS
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
XLINK_HREF = "{%s}href" % XLINK_NS

DEFAULT_LINE_HEIGHT_FACTOR = 1.25
BUILT_IN_LAYOUT_FLOOR_PX = 8.0       # design floor only when the input states no minimum
BUILT_IN_MAX_WIDTH_MARGIN_PX = 0.0

SCRIPT_RUNTIME = "/skills/weekly-skill/scripts/fix_labels.py"


# ---------------------------------------------------------------------------
# Small generic helpers
# ---------------------------------------------------------------------------

def norm_key(text: Any) -> str:
    s = str(text).strip().lower()
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "_", s)
    return s.strip("_")


def slugify(text: Any, fallback: str = "item") -> str:
    s = str(text).strip().lower()
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff._-]+", "-", s)
    s = re.sub(r"-{2,}", "-", s).strip("-._")
    return s or fallback


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def read_text(path: Path) -> str:
    return Path(path).read_text(encoding="utf-8-sig")


def write_text(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".writing")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(str(tmp), str(path))


def write_json(path: Path, data: Any) -> None:
    write_text(path, json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False) + "\n")


def read_json(path: Path) -> Any:
    return json.loads(read_text(path))


def posix_path(path: Optional[Path]) -> Optional[str]:
    if path is None:
        return None
    try:
        return Path(path).resolve().as_posix()
    except OSError:
        return Path(path).as_posix()


def rel_posix(target: Path, start: Path) -> str:
    try:
        return os.path.relpath(str(target), str(start)).replace(os.sep, "/")
    except ValueError:
        return Path(target).as_posix()


def dedupe(items: Iterable[Any]) -> list[Any]:
    seen = set()
    out = []
    for item in items:
        key = json.dumps(item, ensure_ascii=False, sort_keys=True) if isinstance(item, (dict, list)) else str(item)
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def first_present(d: dict, keys: Iterable[str]) -> Any:
    for key in keys:
        if key in d and d[key] not in (None, "", [], {}):
            return d[key]
    return None


def as_number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        m = re.search(r"[-+]?\d+(?:\.\d+)?", value.replace(",", ""))
        if m:
            try:
                return float(m.group(0))
            except ValueError:
                return None
    return None


def _px_value(value: Any) -> Optional[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, dict):
        value = first_present(value, ["value", "px", "pt", "size", "font_size"])
    if value is None:
        return None
    s = str(value).strip().lower()
    m = re.search(r"(\d+(?:\.\d+)?)\s*(px|pt|em)?", s)
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2) or "px"
    if unit == "pt":
        return num * 4.0 / 3.0
    return num


def truncate(text: Any, limit: int = 240) -> str:
    text = str(text)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def shell_quote(value: Any) -> str:
    value = str(value)
    if re.fullmatch(r"[A-Za-z0-9_./:=@%+\-]+", value):
        return value
    return '"' + value.replace('"', '\\"') + '"'


def local_name(tag: Any) -> str:
    if not isinstance(tag, str):
        if tag is ET.Comment:
            return "#comment"
        if tag is ET.ProcessingInstruction:
            return "#pi"
        return str(tag)
    return tag.rsplit("}", 1)[-1]


def format_number(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return ("%.4f" % value).rstrip("0").rstrip(".")


def format_font_family(family: str, fallbacks: list[str]) -> str:
    parts = []
    for name in [family] + list(fallbacks or []):
        name = str(name).strip()
        if not name:
            continue
        if name.lower() in {"sans-serif", "serif", "monospace", "system-ui", "cursive", "fantasy"}:
            parts.append(name.lower())
        elif re.search(r"\s", name):
            parts.append("'%s'" % name.replace("'", ""))
        else:
            parts.append(name)
    out, seen = [], set()
    for p in parts:
        key = p.lower().strip("'")
        if key not in seen:
            seen.add(key)
            out.append(p)
    return ", ".join(out)


def split_font_list(value: Any) -> list[str]:
    if isinstance(value, (list, tuple)):
        names: list[str] = []
        for item in value:
            names.extend(split_font_list(item))
        return names
    if isinstance(value, dict):
        names = []
        for key in ("family", "name", "font_family", "primary", "default"):
            if key in value:
                names.extend(split_font_list(value[key]))
        return names
    if not isinstance(value, str):
        return []
    return [_yaml_unquote(p.strip()) for p in re.split(r"[,;/、|]+", value.strip()) if p.strip()]


def _selftest_dir() -> Path:
    base = Path(os.environ.get("TMPDIR") or os.environ.get("TEMP") or os.environ.get("TMP") or "/tmp")
    d = base / f"fix_labels_selftest_{os.getpid()}"
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------------------
# Runtime environment/resources.yaml discovery + tiny YAML subset parser
# ---------------------------------------------------------------------------

def find_resources_yaml(case_dir: Optional[Path], input_root: Optional[Path], explicit: Optional[str], cwd: Optional[Path] = None) -> tuple[Optional[Path], list[str]]:
    searched: list[str] = []
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    if case_dir is not None:
        candidates.extend([
            case_dir / "environment" / "resources.yaml",
            case_dir / "environment" / "resources.yml",
            case_dir / "resources.yaml",
            case_dir / "resources.yml",
            case_dir.parent / "environment" / "resources.yaml",
        ])
    if input_root is not None and input_root != case_dir:
        candidates.extend([
            input_root / "environment" / "resources.yaml",
            input_root / "environment" / "resources.yml",
            input_root / "resources.yaml",
        ])
    candidates.extend([
        Path("/input/environment/resources.yaml"),
        Path("/app/environment/resources.yaml"),
        Path("/environment/resources.yaml"),
        Path("/app/input/environment/resources.yaml"),
    ])
    base = cwd or Path.cwd()
    candidates.extend([
        base / "environment" / "resources.yaml",
        base / "environment" / "resources.yml",
        base / "resources.yaml",
        base.parent / "environment" / "resources.yaml",
    ])
    seen_paths = set()
    for cand in candidates:
        key = str(cand)
        if key in seen_paths:
            continue
        seen_paths.add(key)
        searched.append(key)
        try:
            if cand.is_file():
                return cand, searched
        except OSError:
            continue
    return None, searched


def _yaml_unquote(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        return s[1:-1]
    return s


def _yaml_scalar(s: str) -> Any:
    s = s.strip()
    if s == "" or s in ("~", "null", "Null", "NULL"):
        return None
    low = s.lower()
    if low in ("true", "false"):
        return low == "true"
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        return s[1:-1]
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        return [_yaml_scalar(part) for part in _split_inline(inner)]
    if s.startswith("{") and s.endswith("}"):
        inner = s[1:-1].strip()
        out: dict[str, Any] = {}
        if not inner:
            return out
        for part in _split_inline(inner):
            if ":" in part:
                k, v = part.split(":", 1)
                out[_yaml_unquote(k)] = _yaml_scalar(v)
        return out
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        pass
    return s


def _split_inline(text: str) -> list[str]:
    parts, buf, quote = [], [], None
    for ch in text:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            buf.append(ch)
        elif ch == ",":
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if "".join(buf).strip():
        parts.append("".join(buf).strip())
    return parts


def parse_yaml_subset(text: str) -> Any:
    """Parse the small YAML subset used by resources manifests.

    Supports nested mappings/lists, inline [a, b] / {k: v}, quoted scalars,
    comments and | / > block scalars.  Not a general YAML implementation.
    """
    raw_lines = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "  ").split("\n")
    lines: list[tuple[int, str]] = []
    for raw in raw_lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or stripped in ("---", "..."):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        lines.append((indent, stripped))
    if not lines:
        return {}

    def parse_node(idx: int, indent: int) -> tuple[Any, int]:
        if idx >= len(lines):
            return None, idx
        cur_indent, content = lines[idx]
        if content.startswith("- ") or content == "-":
            arr: list[Any] = []
            i = idx
            while i < len(lines) and lines[i][0] == cur_indent and (lines[i][1].startswith("- ") or lines[i][1] == "-"):
                rest = lines[i][1][1:].strip()
                i += 1
                if rest == "":
                    if i < len(lines) and lines[i][0] > cur_indent:
                        val, i = parse_node(i, lines[i][0])
                    else:
                        val = None
                    arr.append(val)
                    continue
                if re.match(r"^[^:\"'\[\]{},]+:(?:\s|$)", rest):
                    key, _, valstr = rest.partition(":")
                    item: dict[str, Any] = {}
                    valstr = valstr.strip()
                    if valstr in ("|", ">", "|-", ">-"):
                        buf = []
                        while i < len(lines) and lines[i][0] > cur_indent:
                            buf.append(lines[i][1])
                            i += 1
                        item[key.strip()] = "\n".join(buf) if valstr.startswith("|") else " ".join(buf)
                    elif valstr == "":
                        if i < len(lines) and lines[i][0] > cur_indent:
                            val, i = parse_node(i, lines[i][0])
                            item[key.strip()] = val
                        else:
                            item[key.strip()] = None
                    else:
                        item[key.strip()] = _yaml_scalar(valstr)
                    if i < len(lines) and lines[i][0] > cur_indent and not lines[i][1].startswith("- "):
                        extra, i = parse_node(i, lines[i][0])
                        if isinstance(extra, dict):
                            item.update(extra)
                    arr.append(item)
                    continue
                arr.append(_yaml_scalar(rest))
            return arr, i
        if ":" in content:
            mapping: dict[str, Any] = {}
            i = idx
            while i < len(lines) and lines[i][0] == indent and not (lines[i][1].startswith("- ") or lines[i][1] == "-"):
                line_indent, line_content = lines[i]
                if line_indent < indent:
                    break
                if line_indent > indent:
                    break
                key, _, valstr = line_content.partition(":")
                key = _yaml_unquote(key)
                valstr = valstr.strip()
                i += 1
                if valstr in ("|", ">", "|-", ">-"):
                    buf = []
                    while i < len(lines) and lines[i][0] > line_indent:
                        buf.append(lines[i][1])
                        i += 1
                    mapping[key] = "\n".join(buf) if valstr.startswith("|") else " ".join(buf)
                elif valstr == "":
                    if i < len(lines) and lines[i][0] > line_indent:
                        val, i = parse_node(i, lines[i][0])
                        mapping[key] = val
                    else:
                        mapping[key] = None
                else:
                    mapping[key] = _yaml_scalar(valstr)
            return mapping, i
        return _yaml_scalar(content), idx + 1

    value, _ = parse_node(0, lines[0][0])
    return value


def parse_resources(path: Path) -> tuple[Any, str]:
    text = read_text(path)
    try:
        import yaml  # type: ignore
        data = yaml.safe_load(text)
        if data is not None:
            return data, "pyyaml"
    except Exception:
        pass
    try:
        data = parse_yaml_subset(text)
        if data:
            return data, "builtin_yaml_subset"
    except Exception:
        pass
    items = []
    cur: Optional[dict[str, Any]] = None
    for raw in text.split("\n"):
        m = re.match(r"^\s*-\s*(?:name|tool|id|tool_name)\s*:\s*(.+?)\s*$", raw)
        if m:
            cur = {"name": _yaml_unquote(m.group(1))}
            items.append(cur)
            continue
        m2 = re.match(r"^\s*(name|tool|id|tool_name|description|type|kind)\s*:\s*(.+?)\s*$", raw)
        if m2 and cur is not None and m2.group(1) not in cur:
            cur[m2.group(1)] = _yaml_unquote(m2.group(2))
    return ({"tools": items} if items else {}), "line_scan"


NAME_KEYS = ["name", "id", "tool", "tool_name", "model", "model_name", "title", "provider_name"]
TOOLISH_KEYS = {
    "type", "kind", "category", "role", "description", "desc", "capabilities", "capability",
    "command", "cmd", "cli", "entrypoint", "bin", "executable", "path", "endpoint", "url",
    "provider", "module", "package", "function", "available", "enabled", "env", "notes",
    "note", "usage", "api", "tool", "tools", "models", "languages",
}
TOOL_GROUP_RE = re.compile(r"(tool|model|capabilit|resource|image|ocr|render|service|skill|api|provider|vision|multimodal)", re.I)
OCR_RE = re.compile(r"ocr|tesseract|optical character|文字识别|文本识别|recognize text|easyocr|paddleocr", re.I)
IMAGE_EDIT_RE = re.compile(
    r"image[\s_-]*(?:edit(?:ing|or)?|inpaint(?:ing)?)|image[\s_-]*to[\s_-]*image|edit[\s_-]*image|inpaint|"
    r"图像编辑|图片编辑|局部重绘|图生图|redraw|instruction[\s_-]*based[\s_-]*image",
    re.I,
)
IMAGE_GEN_RE = re.compile(
    r"image[\s_-]*(?:gen(?:eration|erator|erate)?|synthesis)|text[\s_-]*to[\s_-]*image|generate[\s_-]*image|"
    r"image_gen|生图|图像生成|文生图|绘图模型|文生图模型|diffusion|seedream|dall[\s-]*e|flux|imagen|"
    r"stable[\s_-]*diffusion|figure[\s_-]*(?:gen|draw)",
    re.I,
)
RENDER_RE = re.compile(
    r"svg[\s_-]*(?:to[\s_-]*)?(?:png|raster|render)|rasteri[sz]|cairosvg|rsvg|inkscape|resvg|chromium|"
    r"playwright|screenshot|renderer|渲染器|栅格化|转\s*png",
    re.I,
)
VISION_ONLY_RE = re.compile(r"vision|multimodal|vlm|image[\s_-]*understanding|caption|图像理解|看图|视觉理解", re.I)


def _tool_entry_from_dict(d: dict[str, Any], group_path: list[str]) -> dict[str, Any]:
    name = None
    for key in NAME_KEYS:
        val = d.get(key)
        if isinstance(val, (str, int, float)) and str(val).strip():
            name = str(val).strip()
            break
    if not name:
        name = group_path[-1] if group_path else "unnamed"
    type_val = ""
    for key in ("type", "kind", "category", "role"):
        if isinstance(d.get(key), str) and d[key].strip():
            type_val = d[key].strip()
            break
    description = ""
    for key in ("description", "desc", "notes", "note", "usage"):
        if isinstance(d.get(key), str) and d[key].strip():
            description = d[key].strip()
            break
    text_parts = [name, type_val, description, "/".join(group_path)]
    fields: dict[str, Any] = {}
    for k, v in d.items():
        if isinstance(v, (str, int, float, bool)):
            fields[str(k)] = v
            if isinstance(v, str):
                text_parts.append(v)
        elif isinstance(v, list) and all(isinstance(x, (str, int, float)) for x in v):
            fields[str(k)] = v
            text_parts.extend(str(x) for x in v)
    return {
        "name": name,
        "type": type_val,
        "description": description,
        "group_path": "/".join(group_path),
        "fields": fields,
        "raw_keys": sorted(str(k) for k in d.keys()),
        "search_text": " ".join(text_parts),
    }


def collect_tool_entries(data: Any) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(entry: dict[str, Any]) -> None:
        key = json.dumps([entry["name"], entry["type"], entry["description"], entry["group_path"]], ensure_ascii=False)
        if key not in seen:
            seen.add(key)
            entries.append(entry)

    def walk(node: Any, path: list[str]) -> None:
        if isinstance(node, dict):
            has_name = any(k in node and isinstance(node[k], (str, int, float)) and str(node[k]).strip() for k in NAME_KEYS)
            toolish = any(norm_key(k) in TOOLISH_KEYS for k in node.keys())
            if has_name and (path or toolish):
                add(_tool_entry_from_dict(node, path))
                # A tool dict may still contain nested models/tools; keep walking children.
            for k, v in node.items():
                if isinstance(v, (dict, list)):
                    walk(v, path + [str(k)])
        elif isinstance(node, list):
            for item in node:
                if isinstance(item, dict):
                    has_name = any(k in item and isinstance(item[k], str) and item[k].strip() for k in NAME_KEYS)
                    if has_name:
                        add(_tool_entry_from_dict(item, path))
                    for k, v in item.items():
                        if isinstance(v, (dict, list)):
                            walk(v, path + [str(k)])
                elif isinstance(item, list):
                    walk(item, path)
                elif isinstance(item, str) and item.strip() and path and TOOL_GROUP_RE.search(" ".join(path[-2:])):
                    d = {"name": item.strip()}
                    add(_tool_entry_from_dict(d, path))

    walk(data, [])
    return entries


def classify_tool(entry: dict[str, Any]) -> list[str]:
    text = entry.get("search_text", "")
    roles = set()
    is_ocr = bool(OCR_RE.search(text))
    if is_ocr:
        roles.add("ocr")
    if RENDER_RE.search(text) and not IMAGE_EDIT_RE.search(text) and not IMAGE_GEN_RE.search(text):
        roles.add("render")
    if IMAGE_EDIT_RE.search(text):
        roles.add("image_edit")
    if IMAGE_GEN_RE.search(text):
        roles.add("image_generate")
    if VISION_ONLY_RE.search(text) and not roles:
        roles.add("vision_analysis")
    return sorted(roles)


def _local_module_available(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except Exception:
        return False


def probe_tool_entry(entry: dict[str, Any]) -> dict[str, Any]:
    fields = entry.get("fields", {})
    command = first_present(fields, ["command", "cmd", "cli", "entrypoint", "bin", "executable"])
    module = first_present(fields, ["module", "package"])
    endpoint = first_present(fields, ["endpoint", "url"])
    probe: dict[str, Any] = {
        "declared_in_resources": True,
        "invocable_from_script": False,
        "invocation_mode": "runtime_tool_declared",
        "probe": "not_executed",
        "command_hint": command if isinstance(command, str) else None,
        "module_hint": module if isinstance(module, str) else None,
        "endpoint_hint": endpoint if isinstance(endpoint, str) else None,
        "notes": [],
    }
    if isinstance(command, str) and command.strip():
        first = command.strip().split()[0].strip("'\"")
        resolved = shutil.which(first) if not any(sep in first for sep in ("/", "\\")) else (first if Path(first).exists() else None)
        probe["invocation_mode"] = "shell_command"
        probe["invocable_from_script"] = bool(resolved)
        probe["probe"] = "found" if resolved else "command_not_found"
        probe["resolved_command"] = resolved
        return probe
    if isinstance(module, str) and module.strip():
        ok = _local_module_available(module.strip().split(".")[0])
        probe["invocation_mode"] = "python_module"
        probe["invocable_from_script"] = bool(ok)
        probe["probe"] = "importable" if ok else "module_not_importable"
        return probe
    if isinstance(endpoint, str) and endpoint.strip():
        probe["invocation_mode"] = "http_endpoint"
        probe["probe"] = "endpoint_declared_not_called"
        probe["notes"].append("Endpoint declared; connectivity was not tested by this script.")
        return probe
    probe["notes"].append("Declared as a runtime tool/capability; the agent must invoke it through the actual runtime interface. The script never calls it and never claims it ran.")
    return probe


def probe_local_renderers() -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if _local_module_available("cairosvg"):
        found.append({
            "name": "cairosvg", "kind": "python_module", "available": True,
            "command": "python -B -c \"import cairosvg; cairosvg.svg2png(url='INPUT.svg', write_to='OUTPUT.png')\"",
        })
    for name, template in [
        ("rsvg-convert", "rsvg-convert -o OUTPUT.png INPUT.svg"),
        ("inkscape", "inkscape INPUT.svg --export-type=png --export-filename=OUTPUT.png"),
        ("resvg", "resvg INPUT.svg OUTPUT.png"),
        ("magick", "magick INPUT.svg OUTPUT.png"),
    ]:
        path = shutil.which(name)
        if path:
            found.append({"name": name, "kind": "cli", "available": True, "path": path, "command": template})
    for name in ("chromium", "chromium-browser", "google-chrome", "chrome"):
        path = shutil.which(name)
        if path:
            found.append({
                "name": name, "kind": "cli", "available": True, "path": path,
                "command": f"{name} --headless --disable-gpu --screenshot=OUTPUT.png --window-size=1200,900 file:///ABS/INPUT.svg",
            })
            break
    return found


def probe_resources(resources_path: Optional[Path], searched: list[str]) -> dict[str, Any]:
    probe: dict[str, Any] = {
        "path": posix_path(resources_path),
        "found": bool(resources_path),
        "searched": searched,
        "parser": None,
        "tools": [],
        "image_tools": [],
        "ocr_tools": [],
        "renderer_tools": [],
        "missing": [],
        "local_renderers": probe_local_renderers(),
        "notes": [],
    }
    if not resources_path:
        probe["missing"].append("environment/resources.yaml (not found at any searched path)")
        probe["notes"].append("No runtime resources manifest was found. No image/OCR/render tool is assumed to exist; the script does not fabricate one.")
        return probe
    try:
        data, parser = parse_resources(resources_path)
        probe["parser"] = parser
    except Exception as exc:
        probe["missing"].append(f"environment/resources.yaml could not be parsed: {type(exc).__name__}: {exc}")
        return probe
    entries = collect_tool_entries(data)
    tools = []
    for entry in entries:
        roles = classify_tool(entry)
        if not roles:
            continue
        info = {
            "name": entry["name"],
            "type": entry["type"],
            "roles": roles,
            "description": entry["description"],
            "group_path": entry["group_path"],
            "declared_in_resources": True,
            "probe": probe_tool_entry(entry),
        }
        tools.append(info)
    probe["tools"] = tools
    probe["image_tools"] = [t for t in tools if set(t["roles"]) & {"image_generate", "image_edit"}]
    probe["ocr_tools"] = [t for t in tools if "ocr" in t["roles"]]
    probe["renderer_tools"] = [t for t in tools if "render" in t["roles"]]
    if not probe["image_tools"]:
        probe["missing"].append("image_generation_or_editing_tool (none declared in resources.yaml)")
    if not probe["ocr_tools"]:
        probe["missing"].append("ocr_tool (none declared in resources.yaml)")
    if not probe["renderer_tools"] and not probe["local_renderers"]:
        probe["missing"].append("svg_rasterizer (none declared or locally available)")
    return probe


def pick_tool(probe: dict[str, Any], requested: Optional[str], prefer: str = "image_edit") -> tuple[Optional[dict[str, Any]], dict[str, Any]]:
    """Choose only among tools actually declared in resources.yaml."""
    info: dict[str, Any] = {"requested": requested, "selected": None, "reason": ""}
    image_tools = probe.get("image_tools", [])
    if not image_tools:
        info["reason"] = "no image generation/editing tool is declared in the runtime resources manifest"
        return None, info
    if requested:
        req = requested.strip().lower()
        for tool in image_tools:
            if tool["name"].strip().lower() == req:
                info["selected"] = tool["name"]
                info["reason"] = "requested tool matches a tool declared in resources.yaml"
                return tool, info
        info["reason"] = f"requested tool {requested!r} is not declared in resources.yaml; refusing to assume it exists"
        info["requested_tool_declared"] = False
        return None, info
    role_prefs = [prefer, "image_generate", "image_edit"] if prefer != "image_generate" else ["image_generate", "image_edit"]
    for role in role_prefs:
        for tool in image_tools:
            if role in tool["roles"]:
                info["selected"] = tool["name"]
                info["reason"] = f"first declared tool with role {role} (order from resources.yaml)"
                info["requested_tool_declared"] = True
                return tool, info
    tool = image_tools[0]
    info["selected"] = tool["name"]
    info["reason"] = "first image tool declared in resources.yaml"
    info["requested_tool_declared"] = True
    return tool, info



# ---------------------------------------------------------------------------
# Codepoint-exact text verification (never normalises away a difference)
# ---------------------------------------------------------------------------

def contains_cjk(text: str) -> bool:
    for ch in text:
        o = ord(ch)
        if 0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF or 0x20000 <= o <= 0x2FA1F or 0x3040 <= o <= 0x30FF or 0xAC00 <= o <= 0xD7AF:
            return True
    return False


def contains_latin(text: str) -> bool:
    return bool(re.search(r"[A-Za-z]", text))


def codepoint_table(text: str) -> list[dict[str, Any]]:
    """One entry per Python code point (so astral characters are visible too)."""
    return [{"i": i, "ch": ch, "cp": f"U+{ord(ch):04X}", "name": unicodedata.name(ch, "UNNAMED")} for i, ch in enumerate(text)]


def codepoint_diff(expected: str, actual: str, context: int = 10) -> Optional[dict[str, Any]]:
    """First differing codepoint between expected and actual, or None if identical."""
    n = max(len(expected), len(actual))
    for i in range(n):
        e = expected[i] if i < len(expected) else None
        a = actual[i] if i < len(actual) else None
        if e != a:
            return {
                "index": i,
                "expected": {"ch": e, "cp": f"U+{ord(e):04X}" if e is not None else None} if e is not None else None,
                "actual": {"ch": a, "cp": f"U+{ord(a):04X}" if a is not None else None} if a is not None else None,
                "expected_len": len(expected),
                "actual_len": len(actual),
                "expected_context": truncate(expected[max(0, i - context): i + context + 1], 60),
                "actual_context": truncate(actual[max(0, i - context): i + context + 1], 60),
            }
    return None


def match_lines_with_joins(expected: str, lines: list[str]) -> Optional[list[str]]:
    """Try to reconstruct `expected` by joining `lines` with inserted break separators.

    Allowed inserted separators are: "" (CJK/word-boundary auto wrap), a run of
    spaces (Latin word wrap, spaces removed at the line break), or "\n" (explicit
    paragraph break already present in the expected input text).  No character of
    `expected` may be dropped or changed; this is how both explicit newlines and
    auto-wrapped lines are verified codepoint-by-codepoint.
    """
    n = len(lines)
    memo: dict[tuple[int, int], Optional[list[str]]] = {}

    def rec(i: int, pos: int) -> Optional[list[str]]:
        key = (i, pos)
        if key in memo:
            return memo[key]
        if i == n:
            res = [] if pos == len(expected) else None
            memo[key] = res
            return res
        line = lines[i]
        if not expected.startswith(line, pos):
            memo[key] = None
            return None
        end = pos + len(line)
        if i == n - 1:
            res = [] if end == len(expected) else None
            memo[key] = res
            return res
        seps: list[str] = []
        if end < len(expected) and expected[end] == "\n":
            seps.append("\n")
        j = end
        while j < len(expected) and expected[j] == " ":
            j += 1
        if j > end:
            seps.append(expected[end:j])
        seps.append("")
        for sep in seps:
            r = rec(i + 1, end + len(sep))
            if r is not None:
                res = [sep] + r
                memo[key] = res
                return res
        memo[key] = None
        return None

    return rec(0, 0)


def check_lines_against_expected(expected: str, actual_lines: list[str]) -> dict[str, Any]:
    """Codepoint-level check of visible lines against the exact expected text."""
    expected_visible = expected.split("\n")
    visible_exact = actual_lines == expected_visible
    joins = match_lines_with_joins(expected, actual_lines)
    if joins is not None:
        reconstruct = actual_lines[0] if actual_lines else ""
        for join, line in zip(joins, actual_lines[1:]):
            reconstruct += join + line
        content_exact = reconstruct == expected
        joins_used = joins
    else:
        reconstruct = None
        content_exact = False
        joins_used = None
    flat_expected = expected.replace("\n", "")
    flat_actual = "".join(actual_lines)
    diff = None if content_exact else codepoint_diff(flat_expected, flat_actual)
    return {
        "visible_exact": visible_exact,
        "content_codepoint_exact": content_exact,
        "layout_breaks_only": bool(content_exact and not visible_exact),
        "joins": joins_used,
        "reconstructed": reconstruct,
        "expected_visible_lines": expected_visible,
        "actual_lines": actual_lines,
        "expected_len": len(expected),
        "actual_len": len("".join(actual_lines)),
        "codepoints_compared": max(len(flat_expected), len(flat_actual)),
        "first_diff": diff,
    }


# ---------------------------------------------------------------------------
# Heuristic text metrics (documented as estimates, not real font metrics)
# ---------------------------------------------------------------------------

def char_width_em(ch: str) -> float:
    """Conservative deterministic em-width estimate for mixed CJK/Latin labels."""
    if unicodedata.combining(ch):
        return 0.0
    if ch in "\t":
        return 1.0
    ea = unicodedata.east_asian_width(ch)
    if ea in ("W", "F"):
        return 1.0
    if ch == " ":
        return 0.28
    if ch in "il.,:;'`|!()[]{}":
        return 0.30
    if ch in "mwMW":
        return 0.84
    if ch.isupper():
        return 0.66
    if ch.isdigit():
        return 0.56
    if ch.islower():
        return 0.52
    if ch in "-–—/+":
        return 0.38
    return 0.56


def text_width_px(text: str, font_size_px: float) -> float:
    return sum(char_width_em(ch) for ch in text) * float(font_size_px)


def _is_breakable_cjk(ch: str) -> bool:
    if not (_is_cjk_char(ch)):
        return False
    ea = unicodedata.east_asian_width(ch)
    return ea in ("W", "F") and ch not in "，。、；：！？）》】」』”’）"


def _is_cjk_char(ch: str) -> bool:
    o = ord(ch)
    return 0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF or 0x20000 <= o <= 0x2FA1F or 0x3040 <= o <= 0x30FF or 0xAC00 <= o <= 0xD7AF


OPENING_PUNCT = "（【「《“‘([{"
CLOSING_PUNCT = "，。、；：！？）》】」』”’)]},.;:!?%"


def tokenize_for_wrap(paragraph: str) -> list[tuple[str, str]]:
    """Split a paragraph into atomic pieces: space runs, CJK chars, Latin words.

    Break opportunities exist only between pieces; Latin words/numbers and
    scientific symbols stay together (never hyphenated or split mid-token).
    """
    tokens: list[tuple[str, str]] = []
    buf = ""
    prefix = ""

    def flush_word() -> None:
        nonlocal buf, prefix
        if buf or prefix:
            tokens.append(("word", prefix + buf))
            buf = ""
            prefix = ""

    for ch in paragraph:
        if ch in " \t":
            flush_word()
            if tokens and tokens[-1][0] == "space":
                tokens[-1] = ("space", tokens[-1][1] + ch)
            else:
                tokens.append(("space", ch))
            continue
        if _is_breakable_cjk(ch):
            flush_word()
            tokens.append(("cjk", prefix + ch))
            prefix = ""
            continue
        if ch in OPENING_PUNCT:
            flush_word()
            prefix += ch
            continue
        if ch in CLOSING_PUNCT:
            if buf:
                buf += ch
            elif tokens and tokens[-1][0] != "space":
                tokens[-1] = (tokens[-1][0], tokens[-1][1] + ch)
            else:
                buf += ch
            continue
        if prefix:
            buf = prefix + ch
            prefix = ""
        else:
            buf += ch
    flush_word()
    if prefix:
        tokens.append(("word", prefix))
    return tokens


def wrap_one_paragraph(paragraph: str, font_size_px: float, max_width_px: float) -> tuple[list[str], list[str], bool]:
    """Greedy wrap. Returns (lines, joins, any_overflow); joins[i] reconstructs between lines."""
    if max_width_px is None or text_width_px(paragraph, font_size_px) <= max_width_px + 1e-6:
        return [paragraph], [], False
    tokens = tokenize_for_wrap(paragraph)
    lines: list[str] = []
    joins: list[str] = []
    cur = ""
    for kind, text in tokens:
        if kind == "space":
            cur += text
            continue
        if not cur.strip():
            cur += text
            continue
        cand = cur + text
        if text_width_px(cand, font_size_px) <= max_width_px + 1e-6:
            cur = cand
            continue
        m = re.search(r"[ \t]+$", cur)
        if m:
            join = m.group(0)
            cur = cur[: m.start()]
        else:
            join = ""
        if cur == "":
            # A single token is wider than max_width; keep it whole on one line.
            cur = text
            continue
        lines.append(cur)
        joins.append(join)
        cur = text
    lines.append(cur)
    overflow = any(text_width_px(line, font_size_px) > max_width_px + 1e-6 for line in lines)
    return lines, joins, overflow


def wrap_paragraphs(expected: str, font_size_px: float, max_width_px: Optional[float]) -> dict[str, Any]:
    """Wrap each explicit paragraph; returns lines plus exact reconstruction joins."""
    paragraphs = expected.split("\n")
    lines: list[str] = []
    joins: list[str] = []
    overflow = False
    for pidx, para in enumerate(paragraphs):
        sub_lines, sub_joins, sub_over = wrap_one_paragraph(para, font_size_px, max_width_px)
        overflow = overflow or sub_over
        lines.extend(sub_lines)
        for j in range(len(sub_lines) - 1):
            joins.append(sub_joins[j])
        if pidx < len(paragraphs) - 1:
            joins.append("\n")
    reconstruct = lines[0] if lines else ""
    for join, line in zip(joins, lines[1:]):
        reconstruct += join + line
    auto_wrapped = lines != paragraphs
    return {
        "paragraphs": paragraphs,
        "lines": lines,
        "joins": joins,
        "auto_wrapped": auto_wrapped,
        "overflow": overflow,
        "reconstruct_exact": reconstruct == expected,
        "line_widths_px": [round(text_width_px(l, font_size_px), 2) for l in lines],
    }


def image_info(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"format": None, "width": None, "height": None, "bytes": None}
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        info["error"] = f"{type(exc).__name__}: {exc}"
        return info
    info["bytes"] = len(data)
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        info["format"] = "png"
        if data[12:16] == b"IHDR":
            info["width"] = int.from_bytes(data[16:20], "big")
            info["height"] = int.from_bytes(data[20:24], "big")
        return info
    if len(data) >= 10 and data[:6] in (b"GIF87a", b"GIF89a"):
        info["format"] = "gif"
        info["width"] = int.from_bytes(data[6:8], "little")
        info["height"] = int.from_bytes(data[8:10], "little")
        return info
    if len(data) >= 26 and data[:2] == b"BM":
        info["format"] = "bmp"
        info["width"] = int.from_bytes(data[18:22], "little", signed=True)
        info["height"] = abs(int.from_bytes(data[22:26], "little", signed=True))
        return info
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        info["format"] = "webp"
        chunk = data[12:16]
        if chunk == b"VP8X" and len(data) >= 30:
            info["width"] = 1 + int.from_bytes(data[24:27], "little")
            info["height"] = 1 + int.from_bytes(data[27:30], "little")
        elif chunk == b"VP8 " and len(data) >= 30:
            info["width"] = int.from_bytes(data[26:28], "little") & 0x3FFF
            info["height"] = int.from_bytes(data[28:30], "little") & 0x3FFF
        return info
    if len(data) >= 4 and data[:2] == b"\xff\xd8":
        info["format"] = "jpeg"
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            seg_len = int.from_bytes(data[i + 2:i + 4], "big")
            if marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF} and i + 9 <= len(data):
                info["height"] = int.from_bytes(data[i + 5:i + 7], "big")
                info["width"] = int.from_bytes(data[i + 7:i + 9], "big")
                break
            if seg_len < 2:
                break
            i += 2 + seg_len
        return info
    if len(data) >= 5 and data[:4] == b"%PDF":
        info["format"] = "pdf"
        return info
    if data[:4] == b"%!PS":
        info["format"] = "eps"
        return info
    return info


# ---------------------------------------------------------------------------
# Case extraction: figures / outputs / language / fonts / targets
# ---------------------------------------------------------------------------

SKIP_SEARCH_KEYS = {"output_contract", "content", "figuredata"}
FIGURE_ALIASES = {
    "figures", "figure_list", "images", "image_list", "input_images", "source_images", "originals",
    "original_images", "input_figures", "source_figures", "figures_to_fix", "target_figures",
    "图稿", "原图", "原图列表", "图片", "图像", "待修正图稿", "输入图像", "图件",
}
OUTPUT_CONTAINER_ALIASES = {
    "outputs", "output_files", "expected_outputs", "required_outputs", "required_output_files",
    "deliverables", "target_outputs", "generated_outputs", "output_artifacts", "artifacts",
    "输出文件", "输出", "交付物", "产出",
}
LABEL_CONTAINER_ALIASES = {
    "labels", "label_fixes", "label_corrections", "text_corrections", "text_fixes", "corrections",
    "target_labels", "label_targets", "replacements", "text_replacements", "text_updates",
    "label_updates", "annotations", "fixes", "typos", "labels_to_fix", "bilingual_labels",
    "bilingual_terms", "terms", "glossary", "label_table", "text_map", "target_texts", "texts",
    "text_labels", "label_list", "labels_list", "label_map", "text_fixes", "label_edits",
    "标签", "目标标签", "文字修正", "标签修正", "文字替换", "标签替换", "中英对照", "中英对照表",
    "术语表", "双语标签", "标签列表", "文字错误", "修改项", "标签修改", "文字修改",
}
LANG_DEFAULT_KEYS = {
    "target_language", "output_language", "output_lang", "language", "lang", "locale",
    "language_version", "output_version", "target_version", "required_language", "语言版本",
    "目标语言", "输出语言", "语言",
}
ORDER_KEYS = {
    "order", "bilingual_order", "language_order", "lang_order", "zh_order", "sequence",
    "layout_order", "arrangement", "display_order", "中英顺序", "语言顺序", "排列顺序", "显示顺序",
}
SEPARATOR_KEYS = {"separator", "sep", "joiner", "join", "line_separator", "delimiter", "bilingual_separator", "分隔符", "连接符"}

FONT_CONTAINER_ALIASES = {
    "fonts", "font", "font_family", "font_families", "font_requirements", "required_fonts", "typography",
    "typography_rules", "text_style", "label_style", "font_spec", "font_specs", "style", "styles",
    "style_rules", "style_requirements", "字体", "字体要求", "字体规范", "字体设置", "文字样式", "样式", "样式要求",
}
FONT_FAMILY_KEYS = {"font_family", "font_families", "font", "fonts", "family", "typeface", "font_name", "primary_font", "required_font", "label_font", "字体", "字体家族", "字体名称", "字体族"}
FONT_MIN_KEYS = {"min_font_size", "min_font_size_px", "min_font_size_pt", "minimum_font_size", "font_size_min", "min_size", "min_font", "最小字号", "字号下限"}
FONT_SIZE_KEYS = {"font_size", "font_size_px", "font_size_pt", "label_font_size", "base_font_size", "text_size", "字号", "字体大小"}
FONT_LINE_HEIGHT_KEYS = {"line_height", "line_height_factor", "line_spacing", "line_spacing_factor", "行距", "行高"}
FONT_MAX_LINES_KEYS = {"max_lines", "max_line_count", "lines_max", "max_line", "最多行数", "最大行数"}
FONT_NOTE_KEYS = {"rules", "requirements", "notes", "note", "description", "guidelines", "instructions", "说明", "要求", "备注"}

KNOWN_FONTS_06 = sorted([
    "Arial Unicode MS", "Times New Roman", "Noto Sans SC", "Noto Serif SC", "Source Han Sans",
    "Source Han Serif", "Microsoft YaHei", "PingFang SC", "Hiragino Sans GB", "WenQuanYi Micro Hei",
    "SimHei", "SimSun", "DejaVu Sans", "DejaVu Serif", "Liberation Sans", "Liberation Serif",
    "Noto Sans", "Noto Serif", "Helvetica Neue", "Helvetica", "Arial", "Calibri", "Cambria",
    "Georgia", "Verdana", "Tahoma", "Roboto", "Inter", "Segoe UI", "sans-serif", "serif", "monospace",
], key=len, reverse=True)

OLD_KEYS = [
    "old_text", "old_label", "old", "original_text", "original", "wrong_text", "wrong", "incorrect_text",
    "incorrect", "erroneous", "typo", "from", "before", "current_text", "current", "source_text",
    "text_to_replace", "find", "existing_text", "existing", "mislabeled", "old_value", "错误文字", "原文字", "原标签", "旧文字",
]
NEW_KEYS = [
    "new_text", "new_label", "new", "correct_text", "corrected_text", "corrected", "correct", "expected_text",
    "expected", "final_text", "final", "replacement", "replace_with", "to", "after", "fixed", "target_text",
    "target_label", "new_value", "correction", "right_text", "修正文字", "正确文字", "新文字", "替换文字", "新标签",
]
ZH_KEYS = ["zh", "cn", "zh_text", "cn_text", "chinese", "chinese_text", "zh_cn", "chinese_label", "中文", "中文文本", "中文标签"]
EN_KEYS = ["en", "english", "en_text", "english_text", "en_us", "english_label", "英文", "英文文本", "英文标签"]
COMBINED_KEYS = ["zh_en", "en_zh", "bilingual", "both", "combined", "combined_text", "display", "display_text", "rendered", "final_label", "full_text", "label_text", "双语文本", "中英文本"]
GENERIC_TEXT_KEYS = ["text", "label", "value", "content", "term", "name", "caption"]
TARGET_ID_KEYS = ["target_ids", "target_id", "element_ids", "element_id", "svg_ids", "svg_id", "node_ids", "node_id", "ids", "label_ids", "label_id", "text_ids", "text_id", "element", "elements"]
OCCURRENCE_KEYS = ["occurrences", "occurrence", "expected_count", "count", "num_occurrences", "times"]
BOX_KEYS = ["box", "bbox", "rect", "region", "area", "bounds", "label_box", "safe_box"]
POSITION_KEYS = ["position", "pos", "location", "coordinates", "anchor", "center"]
MAX_WIDTH_KEYS = ["max_width_px", "max_width", "max_width_pt", "available_width", "wrap_width", "width_px", "label_width"]
TARGET_FONT_KEYS = ["font_size", "font_size_px", "font_size_pt", "size", "字号"]
TARGET_MIN_FONT_KEYS = ["min_font_size", "min_font_size_px", "min_font_size_pt", "min_size", "最小字号"]
TARGET_FIGURE_KEYS = ["figure", "figure_id", "panel", "panel_id", "image", "image_id", "file", "source", "figure_name"]
TARGET_LANG_KEYS = ["language", "lang", "target_language", "language_version", "version", "locale", "语言版本", "语言"]
TARGET_ORDER_KEYS = ["order", "zh_order", "language_order", "lang_order", "sequence", "layout_order", "arrangement", "bilingual_order", "display_order", "中英顺序", "排列顺序"]
TARGET_SEP_KEYS = ["separator", "sep", "joiner", "join", "line_separator", "delimiter", "分隔符", "连接符"]
TARGET_ANCHOR_KEYS = ["text_anchor", "align", "alignment", "对齐"]
TARGET_QUALIFIER_KEYS = ["qualifiers", "must_keep", "required_terms", "keep_terms", "限定语", "必须保留"]
TARGET_NOTE_KEYS = ["note", "notes", "reason", "description", "comment", "explanation", "说明", "备注", "原因"]


def iter_key_matches(node: Any, aliases: set[str], path: str = "$case", skip_keys: Optional[set[str]] = None, depth: int = 0):
    if depth > 12:
        return
    skip = SKIP_SEARCH_KEYS if skip_keys is None else skip_keys
    if isinstance(node, dict):
        for k, v in node.items():
            nk = norm_key(k)
            if nk in skip:
                continue
            child_path = f"{path}.{k}"
            if nk in aliases:
                yield child_path, str(k), v
            if isinstance(v, (dict, list)):
                yield from iter_key_matches(v, aliases, child_path, skip, depth + 1)
    elif isinstance(node, list):
        for i, item in enumerate(node):
            if isinstance(item, (dict, list)):
                yield from iter_key_matches(item, aliases, f"{path}[{i}]", skip, depth + 1)


def _as_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict):
                val = first_present(item, ["id", "name", "label", "text", "key", "target_id"])
                if val is not None:
                    out.append(str(val))
        return out
    return [str(value)]


def resolve_input_path(declared: Any, bases: list[Path], search_root: Optional[Path]) -> tuple[Optional[Path], Optional[str]]:
    if declared is None:
        return None, None
    if isinstance(declared, dict):
        declared = first_present(declared, ["path", "file", "file_path", "source", "src", "href", "name"])
    if not isinstance(declared, str):
        return None, None
    s = declared.strip()
    if not s or s.startswith("data:"):
        return None, s or None
    p = Path(s.replace("\\", "/"))
    if p.is_absolute():
        if p.is_file():
            return p.resolve(), s
    else:
        for base in bases:
            if base is None:
                continue
            try:
                cand = base / p
                if cand.is_file():
                    return cand.resolve(), s
            except OSError:
                continue
    name = Path(s.replace("\\", "/")).name
    if search_root is not None and name:
        try:
            hits = sorted(h for h in search_root.rglob(name) if h.is_file())
            if hits:
                return hits[0].resolve(), s
        except OSError:
            pass
    return None, s


# ---- language / order normalisation ---------------------------------------

BILINGUAL_RE = re.compile(r"bilingual|双语|中英|英汉|中英文|英中文|zh[-_/+& ]?en|en[-_/+& ]?zh|both|chinese.*english|english.*chinese|中文.*英文|英文.*中文|zh\s*(?:and|&|\+)\s*en|en\s*(?:and|&|\+)\s*zh", re.I)
EN_FIRST_RE = re.compile(r"en[-_/+& ]?zh|en[_-]?first|english[ _-]?first|英汉|英中|英文在前|英语在前|英文优先|english\s+first|en\s*(?:then|before)\s*zh", re.I)
ZH_FIRST_RE = re.compile(r"zh[-_/+& ]?en|zh[_-]?first|chinese[ _-]?first|中英|汉英|中文在前|中文优先|chinese\s+first|zh\s*(?:then|before)\s*en", re.I)
ZH_CODE_RE = re.compile(r"^(?:zh|zh[-_](?:cn|hans|hant|tw|sg)|cn|chinese|中文|汉语|简体中文|繁体中文|中文版)$", re.I)
EN_CODE_RE = re.compile(r"^(?:en|en[-_](?:us|gb|uk|au)|english|英文|英语|英文版)$", re.I)


def normalize_order(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        codes = []
        for item in value:
            v = str(item).strip().lower()
            if v in {"zh", "cn", "chinese", "中文", "中"}:
                codes.append("zh")
            elif v in {"en", "english", "英文", "英"}:
                codes.append("en")
        if codes == ["zh", "en"]:
            return "zh-en"
        if codes == ["en", "zh"]:
            return "en-zh"
        return normalize_order(" ".join(str(x) for x in value))
    if isinstance(value, dict):
        for key in ("value", "order", "bilingual_order", "language_order"):
            if key in value:
                o = normalize_order(value[key])
                if o:
                    return o
        # e.g. {"zh": 1, "en": 2}
        pairs = []
        for k, v in value.items():
            nk = norm_key(k)
            if nk in {"zh", "cn", "chinese", "中文"}:
                pairs.append((as_number(v) or 0, "zh"))
            elif nk in {"en", "english", "英文"}:
                pairs.append((as_number(v) or 0, "en"))
        if len(pairs) == 2:
            pairs.sort()
            return "-".join([p[1] for p in pairs])
        return None
    s = str(value).strip()
    if not s:
        return None
    if EN_FIRST_RE.search(s) and not ZH_FIRST_RE.search(s.replace("中英", "")):
        return "en-zh"
    if EN_FIRST_RE.search(s):
        return "en-zh"
    if ZH_FIRST_RE.search(s):
        return "zh-en"
    low = s.lower()
    izh = low.find("zh") if "zh" in low else (low.find("中文") if "中文" in low else low.find("chinese"))
    ien = low.find("en") if "en" in low else (low.find("英文") if "英文" in low else low.find("english"))
    if izh >= 0 and ien >= 0 and izh < ien:
        return "zh-en"
    if izh >= 0 and ien >= 0 and ien < izh:
        return "en-zh"
    return None


def normalize_language(value: Any) -> dict[str, Any]:
    raw = value
    order: Optional[str] = None
    if isinstance(value, dict):
        for key in ("order", "bilingual_order", "language_order", "lang_order", "sequence"):
            if key in value:
                order = normalize_order(value[key]) or order
        core = first_present(value, ["code", "language", "lang", "target", "target_language", "value", "output_language", "version", "name", "label"])
        if core is not None and core is not value:
            sub = normalize_language(core)
            code = sub["code"]
            order = order or sub.get("order")
            return {"code": code, "order": order, "raw": raw, "source": None}
        combined = " ".join(str(v) for v in value.values() if isinstance(v, (str, int, float)))
        return normalize_language(combined)
    if isinstance(value, (list, tuple)):
        parts = [normalize_language(v) for v in value]
        codes = [p["code"] for p in parts if p["code"]]
        order = order or (normalize_order(value) or None)
        if "bilingual" in codes or ({"zh", "en"} <= set(codes)):
            return {"code": "bilingual", "order": order or ("zh-en" if codes and codes[0] == "zh" and "en" in codes else ("en-zh" if codes and codes[0] == "en" and "zh" in codes else None)), "raw": raw, "source": None}
        if codes:
            return {"code": codes[0], "order": order, "raw": raw, "source": None}
        return {"code": None, "order": order, "raw": raw, "source": None}
    s = str(value).strip()
    if not s:
        return {"code": None, "order": None, "raw": raw, "source": None}
    low = s.lower().strip()
    if BILINGUAL_RE.search(s):
        order = normalize_order(s)
        return {"code": "bilingual", "order": order, "raw": raw, "source": None}
    if EN_CODE_RE.match(low) or re.fullmatch(r"en", low):
        return {"code": "en", "order": None, "raw": raw, "source": None}
    if ZH_CODE_RE.match(low) or re.fullmatch(r"zh", low):
        return {"code": "zh", "order": None, "raw": raw, "source": None}
    if re.fullmatch(r"(?:keep|original|unchanged|as[ _-]?is|保持原文|保持原样)", low):
        return {"code": "keep", "order": None, "raw": raw, "source": None}
    return {"code": "unknown", "order": normalize_order(s), "raw": raw, "source": None}


def scan_task_language(task_text: str) -> list[dict[str, Any]]:
    found = []
    directive = re.compile(r"(输出语言|目标语言|语言版本|output\s+language|target\s+language|language\s+version|请(?:输出|提供|制作|生成)|必须(?:为|使用|输出)|保持(?:英文|中文)|中英双语|双语版|英文版|中文版|英文图|中文图|bilingual|English\s+version|Chinese\s+version)", re.I)
    for lineno, line in enumerate(task_text.splitlines(), start=1):
        if not directive.search(line):
            continue
        if not re.search(r"中文|英文|英语|双语|中英|英汉|Chinese|English|bilingual|zh|en", line, re.I):
            continue
        lang = normalize_language(line)
        if lang["code"] in ("zh", "en", "bilingual"):
            found.append({"line": lineno, "text": truncate(line.strip(), 240), "code": lang["code"], "order": lang["order"], "source": f"task.md:line {lineno}"})
    return found


def extract_language_defaults(case: dict[str, Any], spec: dict[str, Any], task_text: str) -> tuple[dict[str, Any], list[str]]:
    warnings: list[str] = []
    lang_candidates: list[tuple[str, dict[str, Any]]] = []
    order_candidates: list[tuple[str, str]] = []
    sep_candidates: list[tuple[str, str]] = []

    def consider(value: Any, path: str) -> None:
        if value is None:
            return
        lang = normalize_language(value)
        if lang["code"] in ("zh", "en", "bilingual", "keep"):
            lang["source"] = path
            lang_candidates.append((path, lang))
            if lang.get("order"):
                order_candidates.append((lang["order"], path + ".order_hint"))

    skip_for_lang = set(FIGURE_ALIASES) | set(LABEL_CONTAINER_ALIASES) | SKIP_SEARCH_KEYS
    # top-level direct keys first
    for k, v in (case.items() if isinstance(case, dict) else []):
        nk = norm_key(k)
        if nk in LANG_DEFAULT_KEYS:
            consider(v, f"$case.{k}")
        elif nk in ORDER_KEYS:
            o = normalize_order(v)
            if o:
                order_candidates.append((o, f"$case.{k}"))
        elif nk in SEPARATOR_KEYS and isinstance(v, str) and v:
            sep_candidates.append((v, f"$case.{k}"))
    # nested (not inside figures/labels)
    for path, _key, value in iter_key_matches(case, LANG_DEFAULT_KEYS, skip_keys=skip_for_lang):
        consider(value, path)
    for path, _key, value in iter_key_matches(case, ORDER_KEYS, skip_keys=skip_for_lang):
        o = normalize_order(value)
        if o:
            order_candidates.append((o, path))
    for path, _key, value in iter_key_matches(case, SEPARATOR_KEYS, skip_keys=skip_for_lang):
        if isinstance(value, str) and value:
            sep_candidates.append((value, path))

    # task.md scan
    task_langs = scan_task_language(task_text)
    if task_langs:
        codes = {t["code"] for t in task_langs}
        if len(codes) == 1:
            first = task_langs[0]
            lang_candidates.append((first["source"], {"code": first["code"], "order": first["order"], "raw": first["text"], "source": first["source"]}))
            if first["order"]:
                order_candidates.append((first["order"], first["source"]))
        else:
            warnings.append("task.md contains conflicting language directives; they were not used automatically. Set the language explicitly via --spec.")

    # spec overrides
    spec_lang = spec.get("language", spec.get("target_language"))
    spec_order = spec.get("order", spec.get("bilingual_order"))
    spec_sep = spec.get("separator")
    if isinstance(spec_lang, dict):
        if spec_sep is None and isinstance(spec_lang.get("separator"), str):
            spec_sep = spec_lang["separator"]
        if spec_order is None:
            spec_order = spec_lang.get("order")
    chosen_lang = None
    if spec_lang is not None:
        chosen_lang = normalize_language(spec_lang)
        chosen_lang["source"] = "$spec.language"
        if chosen_lang["code"] is None and spec_order is None:
            warnings.append(f"spec.language {spec_lang!r} was not recognised as zh/en/bilingual.")
    elif lang_candidates:
        # Prefer explicit top-level case value; otherwise first candidate; warn on conflicts.
        codes = [c[1]["code"] for c in lang_candidates]
        if len(set(codes)) > 1:
            warnings.append(f"multiple different language directives were found {[(p, c['code']) for p, c in lang_candidates]}; using the first ({lang_candidates[0][0]}). Set --spec.language to resolve.")
        chosen_lang = dict(lang_candidates[0][1])
    else:
        chosen_lang = {"code": None, "order": None, "raw": None, "source": None}

    chosen_order = None
    order_source = None
    if spec_order is not None:
        chosen_order = normalize_order(spec_order)
        order_source = "$spec.order"
        if chosen_order is None:
            warnings.append(f"spec.order {spec_order!r} was not recognised as zh-en or en-zh.")
    elif order_candidates:
        vals = [o for o, _p in order_candidates]
        if len(set(vals)) > 1:
            warnings.append(f"multiple different bilingual orders were found {order_candidates}; using the first.")
        chosen_order = order_candidates[0][0]
        order_source = order_candidates[0][1]
    chosen_sep = None
    sep_source = None
    if isinstance(spec_sep, str) and spec_sep != "":
        chosen_sep = spec_sep
        sep_source = "$spec.separator"
    elif sep_candidates:
        chosen_sep = sep_candidates[0][0]
        sep_source = sep_candidates[0][1]

    return {
        "language": chosen_lang,
        "order": {"value": chosen_order, "source": order_source},
        "separator": {"value": chosen_sep, "source": sep_source},
        "all_language_candidates": [{"source": p, "code": c["code"], "order": c.get("order")} for p, c in lang_candidates],
        "all_order_candidates": [{"source": p, "value": o} for o, p in order_candidates],
    }, warnings


# ---- fonts / canvas -------------------------------------------------------

def parse_canvas(value: Any) -> Optional[dict[str, Any]]:
    if value is None:
        return None
    if isinstance(value, str):
        m = re.search(r"(\d+(?:\.\d+)?)\s*[x×*]\s*(\d+(?:\.\d+)?)", value)
        if m:
            return {"width": float(m.group(1)), "height": float(m.group(2))}
        return None
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        w, h = as_number(value[0]), as_number(value[1])
        if w and h:
            return {"width": w, "height": h}
        return None
    if isinstance(value, dict):
        w = as_number(first_present(value, ["width", "w", "width_px", "宽"]))
        h = as_number(first_present(value, ["height", "h", "height_px", "高"]))
        if w and h:
            return {"width": w, "height": h}
    return None


def parse_box(value: Any) -> Optional[list[float]]:
    if value is None:
        return None
    if isinstance(value, (list, tuple)) and len(value) >= 4:
        vals = [as_number(v) for v in value[:4]]
        if all(v is not None for v in vals):
            return [float(v) for v in vals]  # type: ignore[arg-type]
    if isinstance(value, dict):
        x = as_number(first_present(value, ["x", "left", "x0", "min_x"]))
        y = as_number(first_present(value, ["y", "top", "y0", "min_y"]))
        w = as_number(first_present(value, ["width", "w", "x1"]))
        h = as_number(first_present(value, ["height", "h", "y1"]))
        if x is not None and y is not None and w is not None and h is not None:
            return [x, y, w, h]
        x2 = as_number(first_present(value, ["x1", "right"]))
        y2 = as_number(first_present(value, ["y1", "bottom"]))
        if x is not None and y is not None and x2 is not None and y2 is not None:
            return [x, y, x2 - x, y2 - y]
    return None


def parse_position(value: Any) -> Optional[list[float]]:
    if value is None:
        return None
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        a, b = as_number(value[0]), as_number(value[1])
        if a is not None and b is not None:
            return [a, b]
    if isinstance(value, dict):
        x = as_number(first_present(value, ["x", "cx", "left", "center_x"]))
        y = as_number(first_present(value, ["y", "cy", "top", "baseline", "center_y"]))
        if x is not None and y is not None:
            return [x, y]
    return None


def extract_fonts(case: dict[str, Any], spec: dict[str, Any], task_text: str) -> tuple[dict[str, Any], list[str], list[dict[str, str]]]:
    warnings: list[str] = []
    raw: dict[str, Any] = {
        "font_names": [], "font_fallbacks": [], "min_font_size_px": None, "font_size_px": None,
        "line_height_factor": None, "max_lines": None, "notes": [], "sources": {},
    }

    def add_font(value: Any, source: str) -> None:
        for name in split_font_list(value):
            name = name.strip().strip("'\"")
            if name and name.lower() not in {"none", "inherit", "auto", "default"} and name not in raw["font_names"]:
                raw["font_names"].append(name)
                raw["sources"].setdefault("font_names", source)

    def harvest(value: Any, path: str, depth: int = 0) -> None:
        if depth > 6 or value is None:
            return
        if isinstance(value, str):
            m = re.search(r"(?:font[-\s_]?family|字体(?:家族|名称)?)\s*[:=：为是]\s*([^,;；。\n]+)", value, re.I)
            if m:
                add_font(m.group(1), path)
            if value.strip() and len(raw["notes"]) < 30 and path.startswith("$spec") is False:
                pass
            return
        if isinstance(value, list):
            for i, item in enumerate(value):
                harvest(item, f"{path}[{i}]", depth + 1)
            return
        if not isinstance(value, dict):
            return
        for k, v in value.items():
            nk = norm_key(k)
            src = f"{path}.{k}"
            if nk in {"font_fallbacks", "fallback_fonts", "fallbacks", "font_fallback", "备用字体"}:
                for name in split_font_list(v):
                    if name and name not in raw["font_fallbacks"]:
                        raw["font_fallbacks"].append(name)
                        raw["sources"].setdefault("font_fallbacks", src)
            elif nk in FONT_FAMILY_KEYS:
                if isinstance(v, str):
                    add_font(v, src)
                elif isinstance(v, (list, dict)):
                    harvest(v, src, depth + 1)
            elif nk in FONT_MIN_KEYS:
                px = _px_value(v)
                if px is not None and raw["min_font_size_px"] is None:
                    raw["min_font_size_px"] = px
                    raw["sources"]["min_font_size_px"] = src
            elif nk in FONT_SIZE_KEYS:
                px = _px_value(v)
                if px is not None and raw["font_size_px"] is None:
                    raw["font_size_px"] = px
                    raw["sources"]["font_size_px"] = src
            elif nk in FONT_LINE_HEIGHT_KEYS:
                num = as_number(v)
                if num is not None and raw["line_height_factor"] is None:
                    raw["line_height_factor"] = num if num >= 1.0 else num
                    raw["sources"]["line_height_factor"] = src
            elif nk in FONT_MAX_LINES_KEYS:
                num = as_number(v)
                if num is not None and int(num) > 0 and raw["max_lines"] is None:
                    raw["max_lines"] = int(num)
                    raw["sources"]["max_lines"] = src
            elif nk in FONT_NOTE_KEYS and isinstance(v, str):
                if v.strip() and v.strip() not in [n["text"] for n in raw["notes"]]:
                    raw["notes"].append({"text": truncate(v.strip(), 300), "source": src})
            elif isinstance(v, (dict, list)):
                harvest(v, src, depth + 1)

    for path, _key, value in iter_key_matches(case, FONT_CONTAINER_ALIASES):
        harvest(value, path)
    for path, _key, value in iter_key_matches(case, FONT_MIN_KEYS):
        px = _px_value(value)
        if px is not None and raw["min_font_size_px"] is None:
            raw["min_font_size_px"] = px
            raw["sources"]["min_font_size_px"] = path
    if isinstance(spec.get("fonts"), dict):
        harvest(spec["fonts"], "$spec.fonts")
    if isinstance(spec.get("style"), dict):
        harvest(spec["style"], "$spec.style")

    # task.md: explicit font / minimum-size requirements
    for lineno, line in enumerate(task_text.splitlines(), start=1):
        if not line.strip():
            continue
        src = f"task.md:line {lineno}"
        if re.search(r"font|字体|字号|typeface", line, re.I):
            m = re.search(r"(?:最小值?字号|字号[^0-9\n]{0,12}|min(?:imum)?[-\s_]?font[-\s_]?size[^0-9\n]{0,12}|font[-\s_]?size[-\s_]?min[^0-9\n]{0,12}|not\s+smaller\s+than|no\s+smaller\s+than|at\s+least)[^0-9\n]{0,8}(\d+(?:\.\d+)?)\s*(px|pt)", line, re.I)
            if m:
                num = float(m.group(1)) * (4.0 / 3.0 if m.group(2).lower() == "pt" else 1.0)
                if raw["min_font_size_px"] is None:
                    raw["min_font_size_px"] = num
                    raw["sources"]["min_font_size_px"] = src
            if re.search(r"font[-\s_]?family|typeface|字体(?:家族|名称|要求)?|使用.{0,4}字体", line, re.I):
                for fname in KNOWN_FONTS_06:
                    if len(fname) <= 2:
                        continue
                    if re.search(r"(?<![A-Za-z])" + re.escape(fname) + r"(?![A-Za-z])", line, re.I):
                        add_font(fname, src)
                        break
            m2 = re.search(r"(?:font[-\s_]?size|字号|字体大小)\s*(?:[:=：为是])?\s*(\d+(?:\.\d+)?)\s*(px|pt)", line, re.I)
            if m2 and raw["font_size_px"] is None:
                raw["font_size_px"] = float(m2.group(1)) * (4.0 / 3.0 if m2.group(2).lower() == "pt" else 1.0)
                raw["sources"]["font_size_px"] = src
            if re.search(r"line[-\s_]?height|行距|行高", line, re.I):
                m3 = re.search(r"(?:line[-\s_]?height|行距|行高)\s*(?:[:=：为是])?\s*(\d+(?:\.\d+)?)", line, re.I)
                if m3 and raw["line_height_factor"] is None:
                    raw["line_height_factor"] = float(m3.group(1))
                    raw["sources"]["line_height_factor"] = src
            if line.strip() not in [n["text"] for n in raw["notes"]]:
                raw["notes"].append({"text": truncate(line.strip(), 300), "source": src})

    family = raw["font_names"][0] if raw["font_names"] else None
    fallbacks: list[str] = []
    for name in list(raw["font_fallbacks"]) + raw["font_names"][1:]:
        if name and (family is None or name.lower() != family.lower()) and name not in fallbacks:
            fallbacks.append(name)
    if family and family.lower() not in {"sans-serif", "serif", "monospace"} and "sans-serif" not in [f.lower() for f in fallbacks]:
        fallbacks.append("sans-serif")
    fonts = {
        "family": family,
        "fallbacks": fallbacks,
        "size_px": raw["font_size_px"],
        "min_size_px": raw["min_font_size_px"],
        "line_height_factor": raw["line_height_factor"] if raw["line_height_factor"] else DEFAULT_LINE_HEIGHT_FACTOR,
        "line_height_origin": raw["sources"].get("line_height_factor", "built_in_default"),
        "max_lines": raw["max_lines"],
        "notes": [n["text"] for n in raw["notes"]],
        "note_sources": [n["source"] for n in raw["notes"]],
        "sources": dict(raw["sources"]),
        "origin": raw["sources"].get("font_names", "not_stated"),
    }
    return fonts, warnings, raw["notes"]


def extract_canvas(case: dict[str, Any], spec: dict[str, Any]) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    if spec.get("canvas") is not None:
        cv = parse_canvas(spec["canvas"])
        if cv:
            return cv, "$spec.canvas"
    for path, _key, value in iter_key_matches(case, {"canvas", "canvas_size", "image_size", "figure_size", "dimensions", "画布", "画布尺寸", "图像尺寸"}):
        cv = parse_canvas(value)
        if cv:
            return cv, path
    return None, None


# ---- figures / outputs / targets ------------------------------------------

def _extract_output_paths(value: Any, origin: str, figure_hint: Optional[str] = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def add(item: Any, hint: Optional[str] = None) -> None:
        if isinstance(item, str):
            s = item.strip()
            if s:
                ext = Path(s).suffix.lower().lstrip(".")
                out.append({"path": s, "format": ext, "description": None, "figure_hint": hint or figure_hint, "source": origin})
        elif isinstance(item, dict):
            p = first_present(item, ["path", "file", "file_path", "output", "output_file", "output_path", "name", "filename", "target", "target_path", "href"])
            if isinstance(p, dict):
                p = first_present(p, ["path", "file", "name"])
            if p is None:
                return
            hint2 = first_present(item, ["figure", "figure_id", "panel", "panel_id", "image", "image_id"])
            ext = Path(str(p)).suffix.lower().lstrip(".")
            fmt = first_present(item, ["format", "type", "media_type", "kind"])
            out.append({"path": str(p).strip(), "format": ext or (str(fmt).strip().lower().lstrip(".") if isinstance(fmt, str) else ""), "description": None, "figure_hint": str(hint2) if hint2 is not None else (hint or figure_hint), "source": origin})
        elif isinstance(item, list):
            for sub in item:
                add(sub, hint)

    if isinstance(value, str):
        add(value)
    elif isinstance(value, list):
        for item in value:
            add(item)
    elif isinstance(value, dict):
        if any(k in value for k in ("path", "file", "file_path", "output", "output_file", "output_path", "filename", "target", "target_path")):
            add(value)
        else:
            for k, v in value.items():
                if isinstance(v, str) and Path(str(k)).suffix.lower() in (IMAGE_EXTS | {".json", ".txt", ".yaml", ".yml"}):
                    out.append({"path": str(k), "format": Path(str(k)).suffix.lower().lstrip("."), "description": v, "figure_hint": figure_hint, "source": origin})
                elif isinstance(v, dict):
                    e = dict(v)
                    e.setdefault("path", str(k))
                    add(e)
    return out


def figure_id_from_dict(entry: dict[str, Any]) -> str:
    v = first_present(entry, ["id", "figure_id", "name", "panel_id", "key", "slug", "title"])
    return str(v).strip() if v is not None else ""


def _figure_from_entry(entry: Any, origin: str, bases: list[Path], search_root: Optional[Path]) -> Optional[dict[str, Any]]:
    if isinstance(entry, str):
        s = entry.strip()
        if not s:
            return None
        if Path(s.replace("\\", "/")).suffix.lower() in IMAGE_EXTS:
            resolved, declared = resolve_input_path(s, bases, search_root)
            stem = Path(s.replace("\\", "/")).stem
            return {"id": stem, "title": None, "source": posix_path(resolved) if resolved else declared, "source_resolved": posix_path(resolved), "source_exists": bool(resolved), "outputs": [], "language_raw": None, "order_raw": None, "source_origin": origin, "raw_labels": []}
        return {"id": slugify(s), "title": s, "source": None, "source_resolved": None, "source_exists": False, "outputs": [], "language_raw": None, "order_raw": None, "source_origin": origin, "raw_labels": []}
    if not isinstance(entry, dict):
        return None
    fid = figure_id_from_dict(entry)
    title = first_present(entry, ["title", "caption", "name", "description"])
    src_raw = first_present(entry, ["source", "input", "input_file", "input_path", "source_path", "original", "original_file", "original_path", "image", "image_path", "file", "path", "src", "from", "figure_path"])
    if isinstance(src_raw, dict):
        src_raw = first_present(src_raw, ["path", "file", "name", "src"])
    resolved, declared = resolve_input_path(src_raw, bases, search_root) if src_raw is not None else (None, None)
    outputs: list[dict[str, Any]] = []
    for key in ("outputs", "output", "output_file", "output_path", "output_files", "target", "target_path", "targets", "deliverables", "result", "result_file", "out"):
        if key in entry:
            outputs.extend(_extract_output_paths(entry[key], origin))
    if not fid and resolved is not None:
        fid = resolved.stem
    if not fid:
        fid = "figure-1"
    return {
        "id": fid,
        "title": str(title).strip() if title is not None else None,
        "source": posix_path(resolved) if resolved else (declared if isinstance(declared, str) else None),
        "source_resolved": posix_path(resolved),
        "source_exists": bool(resolved),
        "outputs": outputs,
        "language_raw": first_present(entry, ["target_language", "output_language", "language", "lang", "language_version", "output_version", "语言版本", "目标语言"]),
        "order_raw": first_present(entry, ["order", "bilingual_order", "language_order", "zh_order", "中英顺序", "语言顺序"]),
        "source_origin": origin,
        "raw_labels": [],
    }


def discover_input_figures(input_root: Optional[Path], known_roles: dict[str, str]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if input_root is None or not input_root.is_dir():
        return found
    skip_dirs = {"environment", "output", "assets", "asset", "icons", "icon", "materials", "references", "reference", "style", "templates", "__pycache__", "node_modules"}
    try:
        paths = sorted(input_root.rglob("*"))
    except OSError:
        return found
    for p in paths:
        try:
            if not p.is_file():
                continue
            rel = p.relative_to(input_root)
        except (OSError, ValueError):
            continue
        parts = rel.parts
        if any(part.startswith(".") for part in parts):
            continue
        if any(part.lower() in skip_dirs for part in parts[:-1]):
            continue
        if p.suffix.lower() not in IMAGE_EXTS:
            continue
        abs_p = posix_path(p)
        if abs_p in known_roles:
            continue
        found.append({"abs": abs_p, "relative": rel.as_posix(), "name": p.stem, "suffix": p.suffix.lower()})
    return found


def _normalize_occurrences(value: Any) -> Optional[int]:
    n = as_number(value)
    if n is None or n <= 0:
        return None
    return int(n)


def _looks_like_label_dict(d: dict[str, Any]) -> bool:
    keys = {norm_key(k) for k in d.keys()}
    label_keys = set(OLD_KEYS) | set(NEW_KEYS) | set(ZH_KEYS) | set(EN_KEYS) | set(COMBINED_KEYS) | set(TARGET_ID_KEYS) | set(GENERIC_TEXT_KEYS)
    return bool(keys & label_keys) and not all(isinstance(v, (dict, list)) for v in d.values())


def _label_from_dict(d: dict[str, Any], origin: str, figure: Optional[str] = None, forced_old: Optional[str] = None, forced_id: Optional[str] = None) -> dict[str, Any]:
    warnings: list[str] = []
    target: dict[str, Any] = {
        "id": None, "figure": None, "old_text": None, "old_texts": [], "new_literal": None, "zh": None, "en": None,
        "combined": None, "language_raw": None, "order_raw": None, "separator": None,
        "target_ids": [], "occurrences": None, "box": None, "position": None,
        "max_width_px": None, "font_size_px": None, "min_font_size_px": None,
        "allow_shrink": True, "max_lines": None, "text_anchor": None,
        "qualifiers": [], "note": None, "origin": origin, "raw_keys": sorted(str(k) for k in d.keys()),
        "extraction_warnings": warnings,
    }
    # old
    old_raw = first_present(d, OLD_KEYS)
    old_texts_raw = first_present(d, ["old_texts", "original_texts", "wrong_texts"])
    old_texts = [str(x) for x in (old_texts_raw if isinstance(old_texts_raw, (list, tuple)) else [old_texts_raw] if old_texts_raw is not None else []) if isinstance(x, (str, int, float))]
    if old_raw is not None and not isinstance(old_raw, (dict, list)):
        target["old_text"] = str(old_raw)
    elif isinstance(old_raw, list):
        old_texts = [str(x) for x in old_raw if isinstance(x, (str, int, float))] + old_texts
    if forced_old is not None:
        target["old_text"] = str(forced_old)
    if target["old_text"] is None and old_texts:
        target["old_text"] = old_texts[0]
    target["old_texts"] = old_texts

    # new literal
    new_raw = first_present(d, NEW_KEYS)
    if isinstance(new_raw, dict):
        z = first_present(new_raw, ZH_KEYS)
        e = first_present(new_raw, EN_KEYS)
        o = normalize_order(first_present(new_raw, ["order", "bilingual_order", "language_order"]))
        if z is not None:
            target["zh"] = str(z)
        if e is not None:
            target["en"] = str(e)
        if o and target["order_raw"] is None:
            target["order_raw"] = o
    elif isinstance(new_raw, (list, tuple)):
        strs = [str(x) for x in new_raw if isinstance(x, (str, int, float))]
        if len(strs) == 2:
            if contains_cjk(strs[0]) and not contains_cjk(strs[1]):
                target["zh"], target["en"] = strs[0], strs[1]
            elif contains_cjk(strs[1]) and not contains_cjk(strs[0]):
                target["zh"], target["en"] = strs[1], strs[0]
            else:
                warnings.append("list-valued new text could not be split into zh/en by script; use spec with explicit zh/en/order.")
        elif len(strs) == 1:
            target["new_literal"] = strs[0]
    elif new_raw is not None:
        target["new_literal"] = str(new_raw)

    for key, field in ((ZH_KEYS, "zh"), (EN_KEYS, "en"), (COMBINED_KEYS, "combined")):
        val = first_present(d, key)
        if val is not None and not isinstance(val, (dict, list)):
            target[field] = str(val)
        elif isinstance(val, list) and all(isinstance(x, str) for x in val) and field == "combined":
            target[field] = "\n".join(val)
    # generic text: old when another text field exists, otherwise unresolved generic
    if target["old_text"] is None:
        generic = first_present(d, GENERIC_TEXT_KEYS)
        if isinstance(generic, str):
            if any(target.get(k) is not None for k in ("new_literal", "zh", "en", "combined")):
                target["old_text"] = generic
            else:
                target["generic_text"] = generic
    # ids
    ids_raw = first_present(d, TARGET_ID_KEYS)
    ids: list[str] = []
    if ids_raw is not None:
        if isinstance(ids_raw, (list, tuple)):
            ids = [str(x) for x in ids_raw if isinstance(x, (str, int, float))]
        elif isinstance(ids_raw, (str, int, float)):
            ids = [str(ids_raw)]
    if forced_id is not None and not ids:
        ids = [str(forced_id)]
    target["target_ids"] = [x for x in ids if x]
    occ = _normalize_occurrences(first_present(d, OCCURRENCE_KEYS))
    if occ is not None:
        target["occurrences"] = occ
    # figure
    fig_hint = first_present(d, TARGET_FIGURE_KEYS)
    target["figure"] = str(fig_hint) if fig_hint is not None else figure
    target["id"] = str(first_present(d, ["id", "label_id", "key", "label_key", "slug"]) or forced_id or "")
    # language/order/separator
    target["language_raw"] = first_present(d, TARGET_LANG_KEYS)
    target["order_raw"] = first_present(d, TARGET_ORDER_KEYS) or target["order_raw"]
    sep = first_present(d, TARGET_SEP_KEYS)
    if isinstance(sep, str) and sep != "":
        target["separator"] = sep
    # layout hints
    target["box"] = parse_box(first_present(d, BOX_KEYS))
    target["position"] = parse_position(first_present(d, POSITION_KEYS))
    mw = first_present(d, MAX_WIDTH_KEYS)
    if mw is not None:
        target["max_width_px"] = _px_value(mw)
    fsz = first_present(d, TARGET_FONT_KEYS)
    if fsz is not None and not isinstance(fsz, dict):
        target["font_size_px"] = _px_value(fsz)
    mfsz = first_present(d, TARGET_MIN_FONT_KEYS)
    if mfsz is not None:
        target["min_font_size_px"] = _px_value(mfsz)
    if d.get("allow_shrink") is False or d.get("preserve_font_size") is True or d.get("no_shrink") is True:
        target["allow_shrink"] = False
    ml = first_present(d, ["max_lines", "max_line_count", "lines_max"])
    if ml is not None:
        n = as_number(ml)
        if n and n > 0:
            target["max_lines"] = int(n)
    anchor = first_present(d, TARGET_ANCHOR_KEYS)
    if isinstance(anchor, str) and anchor.strip().lower() in {"start", "middle", "end"}:
        target["text_anchor"] = anchor.strip().lower()
    quals = first_present(d, TARGET_QUALIFIER_KEYS)
    if quals is not None:
        target["qualifiers"] = _as_str_list(quals)
    note = first_present(d, TARGET_NOTE_KEYS)
    if isinstance(note, str):
        target["note"] = note
    elif isinstance(note, (list, tuple)):
        target["note"] = "; ".join(str(x) for x in note)
    target["extraction_warnings"] = warnings
    return target


def normalize_label_container(value: Any, origin: str, figure: Optional[str] = None) -> tuple[list[dict[str, Any]], list[str]]:
    entries: list[dict[str, Any]] = []
    problems: list[str] = []
    if value is None:
        return entries, problems
    if isinstance(value, str):
        problems.append(f"{origin}: a bare string is not enough to locate and replace a label; provide old/new/target_ids via --spec.")
        return entries, problems
    if isinstance(value, list):
        for i, item in enumerate(value):
            if isinstance(item, dict):
                entries.append(_label_from_dict(item, f"{origin}[{i}]", figure=figure))
            elif isinstance(item, str):
                problems.append(f"{origin}[{i}]: bare string label entry could not be interpreted as a replacement; use --spec.")
    elif isinstance(value, dict):
        if _looks_like_label_dict(value):
            entries.append(_label_from_dict(value, origin, figure=figure))
        else:
            for k, v in value.items():
                if isinstance(v, str):
                    entry = _label_from_dict({"old_text": str(k), "new_text": v}, f"{origin}.{k}", figure=figure)
                    entries.append(entry)
                elif isinstance(v, dict):
                    e = dict(v)
                    if not any(norm_key(x) in set(OLD_KEYS) | set(NEW_KEYS) | set(ZH_KEYS) | set(EN_KEYS) for x in e.keys()):
                        e["old_text"] = str(k)
                    entries.append(_label_from_dict(e, f"{origin}.{k}", figure=figure))
                elif isinstance(v, (list, tuple)) and all(isinstance(x, str) for x in v) and len(v) == 2:
                    e = {"old_text": str(k)}
                    if contains_cjk(v[0]) and not contains_cjk(v[1]):
                        e["zh"], e["en"] = v[0], v[1]
                    elif contains_cjk(v[1]) and not contains_cjk(v[0]):
                        e["zh"], e["en"] = v[1], v[0]
                    else:
                        e["new_text"] = v[0]
                    entries.append(_label_from_dict(e, f"{origin}.{k}", figure=figure))
                elif isinstance(v, (list, tuple)):
                    e = {"old_text": str(k), "new_text": "\n".join(str(x) for x in v)}
                    entries.append(_label_from_dict(e, f"{origin}.{k}", figure=figure))
    return entries, problems


def extract_targets(case: dict[str, Any], spec: dict[str, Any], figures_raw: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    targets: list[dict[str, Any]] = []
    problems: list[str] = []
    if "labels" in spec or "targets" in spec:
        val = spec.get("labels", spec.get("targets"))
        entries, probs = normalize_label_container(val, "$spec.labels")
        targets.extend(entries)
        problems.extend(probs)
    else:
        # top-level / nested label containers, skipping figure subtrees (handled per figure)
        skip = set(FIGURE_ALIASES) | SKIP_SEARCH_KEYS
        for path, _key, value in iter_key_matches(case, LABEL_CONTAINER_ALIASES, skip_keys=skip):
            entries, probs = normalize_label_container(value, path)
            targets.extend(entries)
            problems.extend(probs)
        # per-figure labels
        for path, _key, value in iter_key_matches(case, FIGURE_ALIASES, skip_keys=SKIP_SEARCH_KEYS):
            entries_raw = value if isinstance(value, list) else [value]
            if isinstance(value, dict):
                if figure_id_from_dict(value):
                    entries_raw = [value]
                else:
                    entries_raw = []
                    for k, v in value.items():
                        if isinstance(v, dict):
                            e = dict(v)
                            e.setdefault("id", str(k))
                            entries_raw.append(e)
            for entry in entries_raw:
                if not isinstance(entry, dict):
                    continue
                fid = figure_id_from_dict(entry)
                for k, v in entry.items():
                    if norm_key(k) in LABEL_CONTAINER_ALIASES:
                        entries, probs = normalize_label_container(v, f"{path}.{k}", figure=fid or None)
                        targets.extend(entries)
                        problems.extend(probs)
    # dedupe by content signature
    out: list[dict[str, Any]] = []
    seen = set()
    for t in targets:
        sig = json.dumps({k: t.get(k) for k in ("figure", "old_text", "new_literal", "zh", "en", "combined", "target_ids", "occurrences", "language_raw", "order_raw")}, ensure_ascii=False, sort_keys=True, default=str)
        if sig in seen:
            continue
        seen.add(sig)
        out.append(t)
    return out, problems


def normalize_figures(case: dict[str, Any], spec: dict[str, Any], bases: list[Path], input_root: Optional[Path]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """Returns (figures, declared_outputs, warnings)."""
    warnings: list[str] = []
    if "figures" in spec:
        figures = []
        entries = spec["figures"] if isinstance(spec["figures"], list) else [spec["figures"]]
        for i, entry in enumerate(entries):
            fig = _figure_from_entry(entry, f"$spec.figures[{i}]", bases, input_root)
            if fig:
                figures.append(fig)
        figures_origin = "spec"
    else:
        figures = []
        for path, _key, value in iter_key_matches(case, FIGURE_ALIASES, skip_keys=SKIP_SEARCH_KEYS):
            entries: list[Any] = []
            if isinstance(value, list):
                entries = value
            elif isinstance(value, dict):
                if figure_id_from_dict(value) or any(k in value for k in ("source", "input", "input_file", "source_path", "original", "image", "path")):
                    entries = [value]
                else:
                    for k, v in value.items():
                        if isinstance(v, dict):
                            e = dict(v)
                            e.setdefault("id", str(k))
                            entries.append(e)
                        elif isinstance(v, str):
                            entries.append({"id": str(k), "source": v})
            elif isinstance(value, str):
                entries = [value]
            for entry in entries:
                fig = _figure_from_entry(entry, path, bases, input_root)
                if fig:
                    figures.append(fig)
        figures_origin = "case"
    # discovery
    known_roles = {f["source_resolved"]: "figure" for f in figures if f.get("source_resolved")}
    discovered = discover_input_figures(input_root, known_roles)
    existing_ids = {norm_key(f["id"]) for f in figures}
    existing_stems = {norm_key(Path(str(f.get("source") or "")).stem) for f in figures}
    for d in discovered:
        if d["name"] and norm_key(d["name"]) in existing_ids:
            continue
        if not figures or (norm_key(d["name"]) not in existing_stems and d["abs"] not in known_roles):
            fig = _figure_from_entry(d["relative"], f"$discovery:{d['relative']}", bases, input_root)
            if fig:
                fig["discovered"] = True
                figures.append(fig)
                existing_ids.add(norm_key(fig["id"]))
    # unique ids
    used: set[str] = set()
    for fig in figures:
        base = fig["id"]
        fid = base
        n = 2
        while norm_key(fid) in used:
            fid = f"{base}-{n}"
            n += 1
        fig["id"] = fid
        used.add(norm_key(fid))

    # outputs
    if "outputs" in spec:
        outputs = _extract_output_paths(spec["outputs"], "$spec.outputs")
    else:
        outputs = []
        for path, _key, value in iter_key_matches(case, OUTPUT_CONTAINER_ALIASES, skip_keys=SKIP_SEARCH_KEYS):
            outputs.extend(_extract_output_paths(value, path))
    figure_outputs = []
    seen = set()
    for o in outputs:
        ext = Path(o["path"]).suffix.lower()
        if ext in IMAGE_EXTS - {".gif"}:
            key = o["path"].replace("\\", "/")
            if key not in seen:
                seen.add(key)
                figure_outputs.append(o)

    claimed = set()
    for fig in figures:
        own = []
        for o in fig.get("outputs", []):
            if Path(o["path"]).suffix.lower() in IMAGE_EXTS - {".gif"}:
                own.append(o)
                claimed.add(o["path"].replace("\\", "/"))
        fig["outputs"] = own
    unclaimed = [o for o in figure_outputs if o["path"].replace("\\", "/") not in claimed]
    for fig in figures:
        if fig["outputs"]:
            continue
        matched = []
        stem = Path(str(fig.get("source") or fig["id"])).stem
        for o in list(unclaimed):
            hint = (o.get("figure_hint") or "").strip()
            pn = norm_key(o["path"])
            if (hint and norm_key(hint) in {norm_key(fig["id"]), norm_key(stem)}) or (len(norm_key(fig["id"])) >= 3 and norm_key(fig["id"]) in pn) or (len(norm_key(stem)) >= 3 and norm_key(stem) in pn):
                matched.append(o)
        for o in matched:
            fig["outputs"].append(o)
            unclaimed.remove(o)
    figs_without = [f for f in figures if not f["outputs"]]
    if not figures and unclaimed:
        for o in list(unclaimed):
            figures.append({"id": slugify(Path(o["path"]).stem), "title": None, "source": None, "source_resolved": None, "source_exists": False, "outputs": [o], "language_raw": None, "order_raw": None, "source_origin": "$outputs", "raw_labels": []})
            unclaimed.remove(o)
        figs_without = []
    elif figs_without and unclaimed and len(unclaimed) == len(figs_without):
        for fig, o in zip(figs_without, unclaimed):
            fig["outputs"].append(o)
        unclaimed = []
    # propose outputs
    for fig in figures:
        if fig["outputs"]:
            continue
        src = fig.get("source") or ""
        suffix = Path(src).suffix.lower() if src else ".png"
        if suffix not in {".svg", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"}:
            suffix = ".png"
        stem = slugify(Path(src).stem if src else fig["id"])
        prop = f"{stem}_corrected{suffix}"
        fig["outputs"].append({"path": prop, "format": suffix.lstrip("."), "description": "proposed by fix_labels.py because the case did not name an output", "figure_hint": fig["id"], "source": "proposed"})
        warnings.append(f"figure {fig['id']}: no output filename in input; proposed {prop} (source='proposed'; override with --spec.outputs or spec.figures[].outputs).")
    if unclaimed:
        warnings.append("some declared outputs were not attached to any figure: " + ", ".join(o["path"] for o in unclaimed[:8]))
    return figures, unclaimed, warnings


# ---- target text assembly (input-only, no translation) --------------------

def resolve_target_text(target: dict[str, Any], defaults: dict[str, Any]) -> dict[str, Any]:
    """Assemble the exact expected text from input fields only.

    Never translates, never deletes qualifiers, never chooses a bilingual order
    that the input did not state.  Returns status `resolved` or an unresolved
    status code with a concrete issue.
    """
    issues: list[dict[str, str]] = []
    warnings: list[str] = []
    lang_raw = target.get("language_raw")
    if lang_raw is not None:
        lang = normalize_language(lang_raw)
        lang["source"] = "target.language"
    else:
        lang = dict(defaults["language"])
    code = lang.get("code")
    explicit_order = normalize_order(target.get("order_raw"))
    if target.get("order_raw") is not None and explicit_order is None:
        warnings.append(f"target order {target.get('order_raw')!r} was not recognised as zh-en/en-zh.")
    order = explicit_order or lang.get("order") or defaults["order"]["value"]
    sep = target.get("separator")
    if sep is None:
        sep = defaults["separator"]["value"] if defaults["separator"]["value"] is not None else "\n"
    literal = target.get("new_literal")
    combined = target.get("combined")
    zh = target.get("zh")
    en = target.get("en")
    old = target.get("old_text")

    def unresolved(code_: str, detail: str) -> dict[str, Any]:
        issues.append({"code": code_, "detail": detail})
        return {
            "status": "unresolved", "status_code": code_, "expected_text": None, "expected_paragraphs": None,
            "expected_codepoints": None, "old_codepoints": codepoint_table(old) if isinstance(old, str) else None,
            "language": {**lang, "resolved_code": code}, "order": order, "separator": sep,
            "issues": issues, "warnings": warnings, "script_check": None,
        }

    # combined literal (e.g. zh_en / both) is a literal final text, take precedence over new_literal
    if combined is not None and literal is None:
        literal = combined

    # If no language was stated anywhere and new_literal exists, exact literal is enough.
    if code is None:
        if literal is not None:
            code = "unspecified"
        elif zh is not None and en is not None:
            code = "bilingual"
            warnings.append("target language was not stated; bilingual output inferred from supplied zh+en texts.")
        elif zh is not None:
            code = "zh"
            warnings.append("target language was not stated; zh inferred from the supplied zh text.")
        elif en is not None:
            code = "en"
            warnings.append("target language was not stated; en inferred from the supplied en text.")
        else:
            return unresolved("no_expected_text", "no new_text / expected text / zh / en was given for this label; refusing to invent text.")
    if code == "unknown":
        return unresolved("unknown_language", f"language directive {lang_raw!r} was not recognised; set --spec.language to zh, en or bilingual.")
    if code == "keep":
        if old is not None:
            literal = old
            code = "unspecified"
        else:
            return unresolved("keep_without_old_text", "language='keep/original' was stated but no old text is known to keep.")

    # explicit literal path
    if literal is not None:
        if code == "bilingual":
            both_scripts = contains_cjk(literal) and contains_latin(literal)
            if zh is not None and en is not None:
                if order is None:
                    if both_scripts:
                        expected = literal
                        warnings.append("bilingual order was not stated; the supplied literal new text already contains both languages and is used verbatim.")
                    else:
                        return unresolved("bilingual_order_unstated", "zh and en are supplied but the bilingual order (zh-en vs en-zh) is not stated; refusing to guess.")
                else:
                    assembled = zh + sep + en if order == "zh-en" else en + sep + zh
                    if literal == assembled:
                        expected = literal
                    elif both_scripts:
                        expected = literal
                        warnings.append("literal new text differs from the zh/en table order assembly; the explicit literal new text was used. Verify against the input.")
                    else:
                        expected = assembled
                        warnings.append("literal new text conflicts with the bilingual zh/en table (literal appears monolingual); assembled from zh/en in the stated order.")
            else:
                if both_scripts:
                    expected = literal
                    warnings.append("bilingual literal new text supplied; bilingual order was not machine-verified from the literal itself.")
                else:
                    return unresolved("bilingual_literal_incomplete", "target language is bilingual but the supplied literal appears to contain only one language and no complete zh/en table/order was given; refusing to output a monolingual label or translate it.")
        else:
            expected = literal
        status = "resolved"
    else:
        # assemble from zh/en only
        if code == "bilingual":
            missing = [name for name, val in (("zh", zh), ("en", en)) if val is None]
            if missing:
                return unresolved("missing_language_text", "target language is bilingual but missing " + "/".join(missing) + " text; refusing to translate or reuse the other language.")
            if order is None:
                return unresolved("bilingual_order_unstated", "zh and en are supplied but the bilingual order (zh-en vs en-zh) is not stated; refusing to guess.")
            expected = zh + sep + en if order == "zh-en" else en + sep + zh
        elif code == "zh":
            if zh is None:
                return unresolved("missing_language_text", "target language is zh but no zh text was given; refusing to translate from en or any other field.")
            expected = zh
        elif code == "en":
            if en is None:
                return unresolved("missing_language_text", "target language is en but no en text was given; refusing to translate from zh or any other field.")
            expected = en
        else:
            return unresolved("no_expected_text", "no exact expected text could be assembled from the given fields.")
        status = "resolved"

    # script sanity warnings (never mutate the exact text)
    if code in ("zh", "bilingual") and not contains_cjk(expected):
        warnings.append("language_script_warning: target expects zh/bilingual output but the exact text contains no CJK characters; confirm against the input (text was not altered).")
    if code == "en" and contains_cjk(expected):
        warnings.append("language_script_warning: target language is en but the exact text contains CJK characters; confirm against the input (text was not altered).")
    if code == "bilingual" and contains_cjk(expected) and not contains_latin(expected):
        warnings.append("language_script_warning: bilingual target text contains no Latin characters; confirm both languages are present.")
    if code == "bilingual" and order is None and literal is None:
        # defensive; handled above
        return unresolved("bilingual_order_unstated", "bilingual order is not stated; refusing to guess.")

    resolved_code = code if code in ("zh", "en", "bilingual") else "unspecified"
    return {
        "status": "resolved",
        "status_code": "resolved",
        "expected_text": expected,
        "expected_paragraphs": expected.split("\n"),
        "expected_codepoints": codepoint_table(expected),
        "old_codepoints": codepoint_table(old) if isinstance(old, str) else None,
        "language": {**lang, "resolved_code": resolved_code},
        "order": order,
        "separator": sep,
        "issues": issues,
        "warnings": warnings,
        "script_check": None,
        "literal_used": literal is not None,
    }


def build_plan_model(case_path: Path, task_path: Optional[Path], spec_path: Optional[str], input_root: Optional[Path], out_dir: Path) -> dict[str, Any]:
    case = read_json(case_path)
    if not isinstance(case, dict):
        case = {"value": case}
    task_text = ""
    if task_path is not None and Path(task_path).is_file():
        try:
            task_text = read_text(Path(task_path))
        except OSError:
            task_text = ""
    spec = load_spec(spec_path)
    case_dir = case_path.parent
    input_root = Path(input_root) if input_root is not None else case_dir
    bases = [case_dir, input_root]
    case_id = str(spec.get("case_id") or case.get("case_id") or case.get("caseId") or case.get("id") or case_path.stem)
    warnings: list[str] = []
    issues: list[dict[str, Any]] = []

    figures, unassigned_outputs, fig_warnings = normalize_figures(case, spec, bases, input_root)
    warnings.extend(fig_warnings)
    targets_raw, target_problems = extract_targets(case, spec, figures)
    for p in target_problems:
        warnings.append(p)
    language_defaults, lang_warnings = extract_language_defaults(case, spec, task_text)
    warnings.extend(lang_warnings)
    fonts, font_warnings, font_notes = extract_fonts(case, spec, task_text)
    warnings.extend(font_warnings)
    canvas, canvas_source = extract_canvas(case, spec)

    # figure id matching for targets
    fig_ids = [f["id"] for f in figures]
    fig_by_norm = {}
    for f in figures:
        fig_by_norm[norm_key(f["id"])] = f["id"]
        if f.get("title"):
            fig_by_norm[norm_key(f["title"])] = f["id"]
        if f.get("source"):
            fig_by_norm[norm_key(Path(f["source"]).stem)] = f["id"]
    for t in targets_raw:
        hint = t.get("figure")
        if hint is None or str(hint).strip() == "":
            if len(figures) == 1:
                t["figure"] = figures[0]["id"]
            else:
                t["figure"] = None
        else:
            hs = str(hint).strip()
            matched = fig_by_norm.get(norm_key(hs))
            if matched is None:
                # match by source filename
                hb = norm_key(Path(hs).stem)
                matched = fig_by_norm.get(hb)
            if matched is None:
                warnings.append(f"target {t.get('id') or t.get('old_text')}: figure hint {hs!r} does not match any figure; treating as series-level (applies to the selected figure).")
                t["figure"] = None
            else:
                t["figure"] = matched
    if len(figures) > 1 and any(t.get("figure") is None for t in targets_raw):
        warnings.append("multiple figures exist and some targets have no figure binding; assign figures via --spec before applying/auditing per-figure targets.")

    # per-figure language defaults
    fig_lang_cache: dict[str, dict[str, Any]] = {}
    for f in figures:
        if f.get("language_raw") is not None or f.get("order_raw") is not None:
            loc = dict(language_defaults)
            loc["language"] = dict(language_defaults["language"])
            loc["order"] = dict(language_defaults["order"])
            if f.get("language_raw") is not None:
                nl = normalize_language(f["language_raw"])
                nl["source"] = "figure.language"
                loc["language"] = nl
            if f.get("order_raw") is not None:
                no = normalize_order(f["order_raw"])
                if no:
                    loc["order"] = {"value": no, "source": "figure.order"}
            fig_lang_cache[f["id"]] = loc

    # resolve targets
    resolved_targets: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    for i, t in enumerate(targets_raw):
        defaults = fig_lang_cache.get(t.get("figure"), language_defaults)
        res = resolve_target_text(t, defaults)
        tid = t.get("id") or ""
        if not tid:
            tid = f"label-{i + 1}"
            base = tid
            n = 2
            while tid in used_ids:
                tid = f"{base}-{n}"
                n += 1
        else:
            base = tid
            n = 2
            while tid in used_ids:
                tid = f"{base}-{n}"
                n += 1
        used_ids.add(tid)
        entry = {
            "id": tid,
            "figure": t.get("figure"),
            "old_text": t.get("old_text"),
            "old_texts": t.get("old_texts", []),
            "new_literal": t.get("new_literal"),
            "zh": t.get("zh"), "en": t.get("en"), "combined": t.get("combined"),
            "language": res["language"],
            "resolved_language_code": res["language"].get("resolved_code"),
            "order": res["order"],
            "separator": res["separator"],
            "target_ids": t.get("target_ids", []),
            "occurrences": t.get("occurrences"),
            "box": t.get("box"),
            "position": t.get("position"),
            "max_width_px": t.get("max_width_px"),
            "font_size_px": t.get("font_size_px"),
            "min_font_size_px": t.get("min_font_size_px"),
            "allow_shrink": t.get("allow_shrink", True),
            "max_lines": t.get("max_lines"),
            "text_anchor": t.get("text_anchor"),
            "qualifiers": t.get("qualifiers", []),
            "note": t.get("note"),
            "status": res["status"],
            "status_code": res["status_code"],
            "issues": res["issues"],
            "warnings": res["warnings"] + list(t.get("extraction_warnings", [])),
            "expected_text": res["expected_text"],
            "expected_paragraphs": res["expected_paragraphs"],
            "expected_codepoints": res["expected_codepoints"],
            "old_codepoints": res["old_codepoints"],
            "origin": t.get("origin"),
            "raw_keys": t.get("raw_keys", []),
            "locator": "target_ids" if t.get("target_ids") else ("old_text" if t.get("old_text") is not None else "none"),
            "figure_hint_raw": t.get("figure"),
            "script_check": res["script_check"],
        }
        if entry["locator"] == "none" and entry["status"] == "resolved":
            warnings.append(f"target {tid}: neither old_text nor target_ids is given; it can be used for bitmap prompts but cannot be safely located in an SVG. Provide target_ids or old_text via --spec.")
        for w in entry["warnings"]:
            warnings.append(f"target {tid}: {w}")
        for issue in entry["issues"]:
            issues.append({"target": tid, **issue})
        resolved_targets.append(entry)

    for f in figures:
        f["labels"] = [t["id"] for t in resolved_targets if t["figure"] in (f["id"], None)]
        f["language"] = {
            "raw": f.get("language_raw"),
            "code": normalize_language(f["language_raw"])["code"] if f.get("language_raw") is not None else language_defaults["language"]["code"],
            "order": (normalize_order(f.get("order_raw")) or (normalize_language(f["language_raw"])["order"] if f.get("language_raw") is not None else None) or language_defaults["order"]["value"] or language_defaults["language"].get("order")),
        }

    if not targets_raw:
        status = "needs_agent_mapping"
    elif any(t["status"] != "resolved" for t in resolved_targets):
        status = "needs_agent_input"
    else:
        status = "ready"

    assumptions: list[str] = []
    if fonts["family"] is None:
        assumptions.append("no font family requirement was stated; apply-svg keeps each target's existing font-family and only changes text/layout as needed.")
    if fonts["min_size_px"] is None:
        assumptions.append(f"no minimum font size was stated; the built-in layout floor {BUILT_IN_LAYOUT_FLOOR_PX} px is used only when shrinking is required for wrapping, never below the original size.")
    if fonts["line_height_origin"] == "built_in_default":
        assumptions.append(f"line height factor not stated; built-in {DEFAULT_LINE_HEIGHT_FACTOR} is used for multi-line labels (estimated layout only).")
    assumptions.append("text width/bounds are deterministic heuristic estimates (per-character em widths at the given px size), not real font metrics; compare with actual rendering when possible.")

    uncertainties: list[str] = [
        "This plan does not modify any image and does not prove that any label was corrected. Only apply-svg / a real image tool output + audit can show actual results.",
    ]
    if language_defaults["language"]["code"] is None:
        uncertainties.append("no output language directive was found in case.json or task.md; targets with explicit literal new_text are usable, others remain unresolved until --spec.language is set. The question language is never used as a language directive.")
    if language_defaults["order"]["value"] is None:
        uncertainties.append("no bilingual order (zh-en / en-zh) was found; bilingual targets that need assembly remain unresolved rather than guessing an order.")
    if any(o.get("source") == "proposed" for f in figures for o in f.get("outputs", [])):
        uncertainties.append("at least one output filename was proposed because the case did not name one; align it with the output_contract/task.md before delivery.")
    if targets_raw and any(t["locator"] == "none" for t in resolved_targets):
        uncertainties.append("some targets have no locator (old_text/target_ids); they cannot be edited safely in an SVG without --spec.")

    next_steps: list[str] = []
    if status == "needs_agent_mapping":
        next_steps.append("No label targets were extractable. Read /input/case.json and task.md, write /app/work/spec.json with exact targets/language/order/fonts from the input (README has the shape), then re-run plan with --spec /app/work/spec.json. Do not translate or invent corrections.")
    if status == "needs_agent_input":
        next_steps.append("Resolve every target with status=unresolved: supply missing language text/order/target ids/old text via --spec (from the input only), then re-run plan. Do not guess translations or bilingual order.")
    if any((f.get("source") or "").lower().endswith(".svg") for f in figures):
        next_steps.append("For editable SVG figures: run apply-svg with --plan /app/output/label_plan.json, then read the apply report (codepoint_exact, non_target_structure.match, layout).")
    if any((f.get("source") or "").lower().endswith(tuple(RASTER_EXTS)) or not (f.get("source") or "").lower().endswith(".svg") for f in figures):
        next_steps.append("For raster figures: run bitmap-plan; if a real image editing tool is declared, call it with the exact prompt and save the output, then run check-bitmap. If no tool is declared, mark the output blocked instead of fabricating it.")
    next_steps.append("Run audit on the actual outputs, then write /app/output/result.json per output_contract and run verify_contract.py.")

    plan = {
        "schema_version": SCHEMA_VERSION,
        "kind": "g04_label_plan",
        "case_id": case_id,
        "status": status,
        "case_path": posix_path(case_path),
        "task_path": posix_path(task_path) if task_path is not None and Path(task_path).is_file() else None,
        "spec_used": posix_path(Path(spec_path)) if spec_path else None,
        "input_root": posix_path(input_root),
        "output_dir": posix_path(out_dir),
        "inputs": {
            "case_sha256": sha256_file(case_path),
            "task_sha256": sha256_file(Path(task_path)) if task_path is not None and Path(task_path).is_file() else None,
            "spec_sha256": sha256_file(Path(spec_path)) if spec_path and Path(spec_path).is_file() else None,
        },
        "language": {k: language_defaults[k] for k in ("language", "order", "separator")},
        "language_candidates": {"language": language_defaults["all_language_candidates"], "order": language_defaults["all_order_candidates"]},
        "fonts": fonts,
        "font_notes": font_notes,
        "canvas": canvas,
        "canvas_source": canvas_source,
        "figures": figures,
        "targets": resolved_targets,
        "unassigned_outputs": unassigned_outputs,
        "issues": issues,
        "warnings": dedupe(warnings),
        "assumptions": assumptions,
        "uncertainties": dedupe(uncertainties),
        "next_steps": next_steps,
        "used_text_fields_only": True,
        "never_translates": True,
        "artifacts": {"label_plan": posix_path(out_dir / "label_plan.json")},
    }
    return {"plan": plan, "spec": spec, "case": case, "task_text": task_text}


# ---------------------------------------------------------------------------
# SVG helpers: parse/serialise, geometry, structure records, target matching
# ---------------------------------------------------------------------------

def load_spec(spec_path: Optional[str]) -> dict[str, Any]:
    if not spec_path:
        return {}
    p = Path(spec_path)
    if not p.is_file():
        raise FileNotFoundError(f"spec file not found: {spec_path}")
    data = read_json(p)
    if not isinstance(data, dict):
        raise ValueError("spec file must contain a JSON object")
    return data


def parse_svg(path: Path) -> tuple[ET.Element, bytes]:
    data = Path(path).read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    root = ET.fromstring(data, parser=parser)
    return root, data


def register_svg_namespaces(data: bytes) -> None:
    try:
        for _event, (prefix, uri) in ET.iterparse(io.BytesIO(data), events=("start-ns",)):
            try:
                ET.register_namespace(prefix or "", uri)
            except ValueError:
                pass
    except ET.ParseError:
        pass


def serialize_svg(root: ET.Element) -> bytes:
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def reparse_svg_bytes(data: bytes) -> ET.Element:
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    return ET.fromstring(data, parser=parser)


def build_parents(root: ET.Element) -> dict[int, Optional[ET.Element]]:
    parents: dict[int, Optional[ET.Element]] = {id(root): None}

    def walk(el: ET.Element) -> None:
        for child in list(el):
            parents[id(child)] = el
            walk(child)

    walk(root)
    return parents


def style_declarations(style_text: str) -> list[tuple[str, str]]:
    out = []
    for part in str(style_text).split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            k = k.strip().lower()
            if k:
                out.append((k, v.strip()))
    return out


def style_map(style_text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in style_declarations(style_text):
        out[k] = v
    return out


def visible_text_lines(el: ET.Element) -> list[str]:
    """Visible label lines of a <text> element: direct tspan children = separate lines."""
    tspans = [c for c in list(el) if local_name(c.tag) in ("tspan", "textPath")]
    if tspans:
        lines = []
        prefix = el.text or ""
        if prefix.strip():
            lines.append(prefix.strip("\n"))
        for c in tspans:
            lines.append("".join(c.itertext()))
        return lines
    return ["".join(el.itertext())]


def element_paths(root: ET.Element) -> dict[int, str]:
    paths: dict[int, str] = {}

    def walk(el: ET.Element, path: str) -> None:
        paths[id(el)] = path
        for i, child in enumerate(list(el)):
            walk(child, path + "/" + str(i))

    walk(root, "0")
    return paths


def element_at_path(root: ET.Element, path: str) -> Optional[ET.Element]:
    parts = path.split("/")
    if not parts or parts[0] != "0":
        return None
    cur: Optional[ET.Element] = root
    for part in parts[1:]:
        if cur is None:
            return None
        try:
            idx = int(part)
            cur = list(cur)[idx]
        except (ValueError, IndexError):
            return None
    return cur


def svg_canvas(root: ET.Element) -> Optional[list[float]]:
    vb = root.get("viewBox")
    if vb:
        nums = [float(x) for x in re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", vb)]
        if len(nums) == 4 and nums[2] > 0 and nums[3] > 0:
            return nums
    w_raw, h_raw = root.get("width"), root.get("height")
    if w_raw and h_raw and "%" not in str(w_raw) and "%" not in str(h_raw):
        w, h = as_number(w_raw), as_number(h_raw)
        if w and h and w > 0 and h > 0:
            return [0.0, 0.0, float(w), float(h)]
    return None


def _first_number(value: Any) -> Optional[float]:
    if value is None:
        return None
    m = re.search(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", str(value))
    return float(m.group(0)) if m else None


def text_geometry(el: ET.Element, parents: dict[int, Optional[ET.Element]]) -> dict[str, Any]:
    fs: Optional[float] = None
    family: Optional[str] = None
    anchor: Optional[str] = None
    cur: Optional[ET.Element] = el
    while cur is not None:
        st = style_map(cur.get("style", ""))
        if fs is None:
            v = st.get("font-size") or cur.get("font-size")
            if v is not None:
                parsed = _px_value(v)
                if parsed and parsed > 0:
                    fs = parsed
        if family is None:
            v = st.get("font-family") or cur.get("font-family")
            if v:
                family = v
        if anchor is None:
            v = st.get("text-anchor") or cur.get("text-anchor")
            if v and v.strip().lower() in {"start", "middle", "end"}:
                anchor = v.strip().lower()
        cur = parents.get(id(cur))
    fs = fs if fs and fs > 0 else 16.0
    anchor = anchor or "start"
    tspans = [c for c in list(el) if local_name(c.tag) in ("tspan", "textPath")]
    sources = ([tspans[0]] if tspans else []) + [el]
    x = y = dx = dy = None
    for source in sources:
        st = style_map(source.get("style", ""))
        if x is None:
            v = source.get("x") or st.get("x")
            if v is not None:
                x = _first_number(v)
        if y is None:
            v = source.get("y") or st.get("y")
            if v is not None:
                y = _first_number(v)
        if dx is None:
            v = source.get("dx") or st.get("dx")
            if v is not None:
                dx = _first_number(v)
        if dy is None:
            v = source.get("dy") or st.get("dy")
            if v is not None:
                dy = _first_number(v)
    x = (x if x is not None else 0.0) + (dx or 0.0)
    y = (y if y is not None else 0.0) + (dy or 0.0)
    return {
        "font_size_px": fs,
        "font_family": family,
        "text_anchor": anchor,
        "x": x,
        "y": y,
        "has_transform": el.get("transform") is not None,
    }


def text_bbox(lines: list[str], fs: float, anchor: str, x: float, y: float, line_height_px: float) -> list[float]:
    widths = [text_width_px(line, fs) for line in lines] or [0.0]
    block_w = max(widths)
    n = max(1, len(lines))
    ascent, descent = 0.8 * fs, 0.25 * fs
    left = x if anchor == "start" else (x - block_w / 2.0 if anchor == "middle" else x - block_w)
    top = y - ascent
    return [left, top, left + block_w, top + ascent + descent + (n - 1) * line_height_px]


def compute_max_width(target: dict[str, Any], anchor: str, x: float, canvas: Optional[list[float]]) -> Optional[float]:
    if target.get("max_width_px"):
        return float(target["max_width_px"])
    box = target.get("box")
    if box:
        return float(box[2])
    if canvas:
        cx0, _cy0, cw, _ch = canvas
        left, right = cx0, cx0 + cw
        if anchor == "middle":
            avail = 2.0 * min(x - left, right - x)
        elif anchor == "end":
            avail = x - left
        else:
            avail = right - x
        if avail > 1.0:
            return float(avail)
    return None


def compute_layout(target: dict[str, Any], expected: str, geom: dict[str, Any], canvas: Optional[list[float]], fonts: dict[str, Any]) -> dict[str, Any]:
    """Choose font size and line breaks; estimate bounds; never delete/edit characters."""
    warnings: list[str] = []
    orig_fs = float(geom["font_size_px"])
    required_min = target.get("min_font_size_px")
    if required_min is None:
        required_min = fonts.get("min_size_px")
    font_size_rule = fonts.get("size_px")
    base_fs = target.get("font_size_px") or font_size_rule or orig_fs
    base_fs = float(base_fs)
    raised = False
    if required_min is not None and base_fs < float(required_min) - 1e-9:
        base_fs = float(required_min)
        raised = True
        warnings.append(f"font size raised from {format_number(orig_fs)} to required minimum {format_number(float(required_min))} px.")
    floor = float(required_min) if required_min is not None else BUILT_IN_LAYOUT_FLOOR_PX
    if floor > base_fs:
        floor = base_fs
    allow_shrink = target.get("allow_shrink", True)
    max_width = compute_max_width(target, geom["text_anchor"], geom["x"], canvas)
    box = target.get("box")
    bounds = box if box else canvas
    max_lines = target.get("max_lines")
    lh_factor = float(fonts.get("line_height_factor") or DEFAULT_LINE_HEIGHT_FACTOR)
    if max_width is not None and max_width <= 0:
        max_width = None
        warnings.append("available width is not positive; wrapping disabled for this label.")

    candidates: list[float] = []
    if allow_shrink:
        fs = base_fs
        while fs > floor + 1e-9:
            candidates.append(round(fs, 2))
            fs -= 0.5
        candidates.append(round(floor, 2))
    else:
        candidates = [round(base_fs, 2)]

    def evaluate(fs: float) -> dict[str, Any]:
        wrapped = wrap_paragraphs(expected, fs, max_width)
        widths = wrapped["line_widths_px"]
        over = bool(max_width is not None and any(w > max_width + 1e-6 for w in widths))
        n = max(1, len(wrapped["lines"]))
        lh = fs * lh_factor
        block_w = max(widths) if widths else 0.0
        block_h = 0.8 * fs + 0.25 * fs + (n - 1) * lh
        left = geom["x"] if geom["text_anchor"] == "start" else (geom["x"] - block_w / 2.0 if geom["text_anchor"] == "middle" else geom["x"] - block_w)
        top = geom["y"] - 0.8 * fs
        right, bottom = left + block_w, top + block_h
        dx = dy = 0.0
        fits = True
        if bounds:
            bx0, by0, bw, bh = bounds[0], bounds[1], bounds[2], bounds[3]
            bx1, by1 = bx0 + bw, by0 + bh
            fits_x = block_w <= bw + 1e-6
            fits_y = block_h <= bh + 1e-6
            if fits_x:
                if left < bx0:
                    dx = bx0 - left
                elif right > bx1:
                    dx = bx1 - right
            if fits_y:
                if top < by0:
                    dy = by0 - top
                elif bottom > by1:
                    dy = by1 - bottom
            fits = fits_x and fits_y
        lines_ok = max_lines is None or len(wrapped["lines"]) <= int(max_lines)
        ok = (not over) and fits and lines_ok
        return {
            "font_size_px": fs, "wrapped": wrapped, "overflow": over, "lines_ok": lines_ok,
            "fits": fits, "shift": [dx, dy], "block_w": block_w, "block_h": block_h,
            "bbox_before": [left, top, right, bottom],
            "bbox_after": [left + dx, top + dy, right + dx, bottom + dy],
            "line_height_px": lh,
        }

    fitting: list[dict[str, Any]] = []
    for fs in candidates:
        ev = evaluate(fs)
        if not ev["overflow"] and ev["fits"] and ev["lines_ok"]:
            fitting.append(ev)
        if len(fitting) == 1 and allow_shrink is False:
            break
    chosen = fitting[0] if fitting else evaluate(floor if allow_shrink else base_fs)
    # collect min fitting size across all candidates when shrinking is allowed
    min_fit = None
    if allow_shrink and fitting:
        for fs in candidates:
            ev = evaluate(fs)
            if not ev["overflow"] and ev["fits"] and ev["lines_ok"]:
                min_fit = ev["font_size_px"]
    if not fitting:
        if chosen["overflow"]:
            warnings.append(f"text still exceeds max_width {format_number(max_width or 0)} px at font size {format_number(chosen['font_size_px'])} px; a single unbreakable token or box is too narrow.")
        if not chosen["fits"]:
            warnings.append(f"estimated text block does not fit inside the {'target box' if box else 'canvas'} at {format_number(chosen['font_size_px'])} px; manual layout may be needed.")
        if not chosen["lines_ok"]:
            warnings.append(f"wrapped label needs {len(chosen['wrapped']['lines'])} lines, exceeding max_lines={max_lines}.")
    if chosen["font_size_px"] < orig_fs - 1e-6 and chosen["font_size_px"] <= floor + 1e-6 and fitting:
        warnings.append(f"font size reduced from {format_number(orig_fs)} to {format_number(chosen['font_size_px'])} px to fit the label; confirm readability on the rendered figure.")
    if required_min is not None and chosen["font_size_px"] < float(required_min) - 0.01:
        warnings.append(f"selected font size {format_number(chosen['font_size_px'])} px is below the required minimum {format_number(float(required_min))} px.")
    wrapped = chosen["wrapped"]
    return {
        "original_font_size_px": orig_fs,
        "base_font_size_px": base_fs,
        "selected_font_size_px": chosen["font_size_px"],
        "required_min_font_size_px": float(required_min) if required_min is not None else None,
        "layout_floor_px": floor,
        "font_raised_to_minimum": raised,
        "estimated_min_fit_font_size_px": min_fit,
        "allow_shrink": allow_shrink,
        "max_width_px": max_width,
        "max_lines": max_lines,
        "lines": wrapped["lines"],
        "joins": wrapped["joins"],
        "auto_wrapped": wrapped["auto_wrapped"],
        "reconstruct_exact": wrapped["reconstruct_exact"],
        "line_widths_px": chosen["wrapped"]["line_widths_px"],
        "line_height_px": chosen["line_height_px"],
        "text_anchor": geom["text_anchor"],
        "anchor_x": geom["x"],
        "anchor_y": geom["y"],
        "position_shift_px": chosen["shift"],
        "bbox_before_shift_estimate": [round(v, 2) for v in chosen["bbox_before"]],
        "bbox_after_shift_estimate": [round(v, 2) for v in chosen["bbox_after"]],
        "within_bounds": chosen["fits"],
        "overflow": chosen["overflow"],
        "lines_exceed_max": not chosen["lines_ok"],
        "bounds_source": "target_box" if box else ("canvas" if canvas else "none"),
        "estimate_method": "heuristic_em_width_v1 (not real font metrics)",
        "below_min_font_size": bool(required_min is not None and chosen["font_size_px"] < float(required_min) - 0.01),
        "warnings": warnings,
    }


def _replace_inline_prop(style_text: str, prop: str, value: str) -> str:
    parts = []
    replaced = False
    for part in str(style_text).split(";"):
        if ":" in part:
            k, _v = part.split(":", 1)
            if k.strip().lower() == prop:
                parts.append(f"{k.strip()}: {value}")
                replaced = True
                continue
            if part.strip():
                parts.append(part.strip())
        elif part.strip():
            parts.append(part.strip())
    if not replaced:
        parts.append(f"{prop}: {value}")
    return "; ".join(parts)


def _write_label(el: ET.Element, layout: dict[str, Any], fonts: dict[str, Any], warnings: list[str]) -> None:
    lines = layout["lines"]
    new_x = layout["anchor_x"] + layout["position_shift_px"][0]
    new_y = layout["anchor_y"] + layout["position_shift_px"][1]
    lh = layout["line_height_px"]
    old_tspans = [c for c in list(el) if local_name(c.tag) in ("tspan", "textPath")]
    other_children = [c for c in list(el) if local_name(c.tag) not in ("tspan", "textPath")]
    if other_children:
        warnings.append("target label contained non-tspan child elements; they were replaced together with the old label text as part of the target element.")
    # preserve shared old tspan styling on the text element before flattening
    for attr in ("font-weight", "font-style", "font-variant", "letter-spacing", "fill", "fill-opacity", "font-family", "font-size"):
        if attr in el.attrib:
            continue
        vals = set()
        for ts in old_tspans:
            v = ts.get(attr)
            if v is None:
                v = style_map(ts.get("style", "")).get(attr)
            vals.add(v)
        if len(vals) == 1 and None not in vals:
            el.set(attr, next(iter(vals)))
        elif len(vals) > 1:
            warnings.append(f"old tspans carried differing {attr} values; they could not be kept per-line and were flattened to the text element style.")
    for child in list(el):
        el.remove(child)
    el.text = None
    for a in ("dx", "dy"):
        if a in el.attrib:
            del el.attrib[a]
    el.set("x", format_number(new_x))
    el.set("y", format_number(new_y))
    family = fonts.get("family")
    if family:
        fstr = format_font_family(str(family), [str(x) for x in fonts.get("fallbacks", [])])
        el.set("font-family", fstr)
        inline = el.get("style", "")
        if inline and "font-family" in style_map(inline):
            el.set("style", _replace_inline_prop(inline, "font-family", fstr))
    fs_str = format_number(layout["selected_font_size_px"])
    el.set("font-size", fs_str)
    inline = el.get("style", "")
    if inline and "font-size" in style_map(inline):
        el.set("style", _replace_inline_prop(inline, "font-size", fs_str))
    if len(lines) == 1:
        el.text = lines[0]
    else:
        ns = el.tag[: el.tag.index("}") + 1] if isinstance(el.tag, str) and el.tag.startswith("{") else ""
        for i, line in enumerate(lines):
            ts = ET.SubElement(el, ns + "tspan")
            ts.text = line
            ts.set("x", format_number(new_x))
            ts.set("y", format_number(new_y + i * lh))


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def old_lines_match(old_text: str, lines: list[str]) -> bool:
    if lines == old_text.split("\n"):
        return True
    return _norm_ws(" ".join(lines)) == _norm_ws(old_text)


def match_source_elements(root: ET.Element, target: dict[str, Any], paths: Optional[dict[int, str]] = None) -> tuple[list[tuple[str, ET.Element]], Optional[str], Optional[str]]:
    """Locate the target label element(s) in the original SVG. Ambiguity is an error, not a guess."""
    paths = paths or element_paths(root)
    id_map = {el.get("id"): el for el in root.iter() if el.get("id")}
    text_els = [el for el in root.iter() if local_name(el.tag) == "text"]
    tids = target.get("target_ids") or []
    if tids:
        matched = []
        for tid in tids:
            el = id_map.get(str(tid))
            if el is None:
                return [], "target_id_not_found", f"target_id {tid!r} does not exist in the source SVG"
            if local_name(el.tag) != "text":
                return [], "target_id_not_text", f"target_id {tid!r} is a <{local_name(el.tag)}>, not a <text> label"
            if target.get("old_text") is not None and not old_lines_match(str(target["old_text"]), visible_text_lines(el)):
                return [], "old_text_mismatch_at_target_id", f"element {tid!r} reads {visible_text_lines(el)!r}, not the stated old_text {target['old_text']!r}"
            matched.append((paths[id(el)], el))
        return matched, None, None
    old = target.get("old_text")
    if old is None:
        return [], "no_locator", "neither target_ids nor old_text is given; cannot locate the label safely"
    candidates = [(paths[id(el)], el) for el in text_els if old_lines_match(str(old), visible_text_lines(el))]
    occ = target.get("occurrences")
    if occ is not None:
        if len(candidates) != int(occ):
            return [], "occurrence_mismatch", f"old text {old!r} occurs {len(candidates)} time(s) in the SVG but occurrences={occ}; refusing to choose"
        return candidates, None, None
    if len(candidates) == 0:
        return [], "old_text_not_found", f"old text {old!r} was not found verbatim/whitespace-normalised in any <text> element"
    if len(candidates) > 1:
        return [], "ambiguous_old_text", f"old text {old!r} matches {len(candidates)} <text> elements; add target_ids or occurrences to disambiguate"
    return candidates, None, None


def match_output_elements(root: ET.Element, target: dict[str, Any], strict: bool = True) -> dict[str, Any]:
    """Locate the target label element(s) in an output SVG by id or by expected text."""
    paths = element_paths(root)
    id_map = {el.get("id"): el for el in root.iter() if el.get("id")}
    expected = target.get("expected_text")
    text_els = [el for el in root.iter() if local_name(el.tag) == "text"]
    tids = target.get("target_ids") or []
    result: dict[str, Any] = {"elements": [], "issue": None, "detail": None, "checks": []}
    if tids:
        for tid in tids:
            el = id_map.get(str(tid))
            if el is None:
                result["issue"] = "target_id_not_found"
                result["detail"] = f"target_id {tid!r} does not exist in the output SVG"
                return result
            if local_name(el.tag) != "text":
                result["issue"] = "target_id_not_text"
                result["detail"] = f"target_id {tid!r} is not a <text> label"
                return result
            result["elements"].append((paths[id(el)], el))
        if expected is not None:
            for _p, el in result["elements"]:
                lines = visible_text_lines(el)
                chk = check_lines_against_expected(expected, lines)
                result["checks"].append({"element_id": el.get("id"), "actual_lines": lines, **chk})
    else:
        if expected is None:
            result["issue"] = "no_expected_text"
            result["detail"] = "no expected text to match against"
            return result
        for el in text_els:
            lines = visible_text_lines(el)
            chk = check_lines_against_expected(expected, lines)
            if chk["content_codepoint_exact"]:
                result["elements"].append((paths[id(el)], el))
                result["checks"].append({"element_id": el.get("id"), "actual_lines": lines, **chk})
        occ = target.get("occurrences")
        if occ is not None and len(result["elements"]) != int(occ):
            result["issue"] = "occurrence_mismatch"
            result["detail"] = f"expected text occurs {len(result['elements'])} time(s) but occurrences={occ}"
            return result
        if not result["elements"]:
            result["issue"] = "label_missing_or_mismatch"
            result["detail"] = "no <text> element carries the exact expected text (codepoint comparison, layout breaks allowed only)"
            return result
    return result


def structure_records(root: ET.Element, excluded_paths: Iterable[str]) -> list[dict[str, Any]]:
    """Records for all elements outside excluded target-label subtrees (all attrs/text matter)."""
    excluded = set(excluded_paths)
    out: list[dict[str, Any]] = []

    def walk(el: ET.Element, path: str) -> None:
        if path in excluded:
            return
        tag = local_name(el.tag)
        attrs = sorted([[k, re.sub(r"\s+", " ", str(v).strip())] for k, v in el.attrib.items()])
        if tag == "text":
            text: Optional[str] = "\n".join(visible_text_lines(el))
        elif tag in ("#comment", "style"):
            text = el.text or ""
        else:
            text = el.text.strip() if el.text and el.text.strip() else None
        out.append({"path": path, "tag": tag, "attrs": attrs, "text": text})
        for i, child in enumerate(list(el)):
            walk(child, path + "/" + str(i))

    walk(root, "0")
    return out


def compare_structure(root_a: ET.Element, root_b: ET.Element, excluded_a: Iterable[str], excluded_b: Iterable[str], limit: int = 12) -> dict[str, Any]:
    a = structure_records(root_a, excluded_a)
    b = structure_records(root_b, excluded_b)
    ma = {r["path"]: r for r in a}
    mb = {r["path"]: r for r in b}
    diffs: list[dict[str, Any]] = []
    for path in sorted(set(ma) | set(mb)):
        ra, rb = ma.get(path), mb.get(path)
        if ra is None:
            diffs.append({"path": path, "change": "added", "tag": rb["tag"] if rb else None})
        elif rb is None:
            diffs.append({"path": path, "change": "removed", "tag": ra["tag"]})
        elif ra != rb:
            field = "tag" if ra["tag"] != rb["tag"] else ("attrs" if ra["attrs"] != rb["attrs"] else "text")
            diffs.append({"path": path, "change": "changed", "tag": ra["tag"], "field": field, "before": truncate(json.dumps(ra.get(field), ensure_ascii=False), 160), "after": truncate(json.dumps(rb.get(field), ensure_ascii=False), 160)})
        if len(diffs) >= limit:
            break
    return {
        "match": not diffs and len(a) == len(b),
        "compared_elements": len(a),
        "non_target_elements": len(a),
        "output_non_target_elements": len(b),
        "differences": diffs,
        "method": "all tags/attributes/text of elements outside target label subtrees, keyed by document-order path",
    }


# ---------------------------------------------------------------------------
# apply-svg
# ---------------------------------------------------------------------------

def select_targets_for_svg(plan: dict[str, Any], svg_path: Path, figure_id: Optional[str]) -> tuple[Optional[str], list[dict[str, Any]], list[str]]:
    warnings: list[str] = []
    figures = plan.get("figures", [])
    targets = plan.get("targets", [])
    if figure_id:
        fid = str(figure_id)
        if fid not in {f["id"] for f in figures} and figures:
            return None, [], [f"--figure {fid!r} does not match any figure in the plan: {[f['id'] for f in figures]}"]
        return fid, [t for t in targets if t.get("figure") in (None, fid)], warnings
    svg_abs = posix_path(svg_path)
    matched = []
    for f in figures:
        if f.get("source_resolved") == svg_abs:
            matched.append(f)
        elif norm_key(f["id"]) == norm_key(svg_path.stem):
            matched.append(f)
        elif f.get("source") and norm_key(Path(f["source"]).stem) == norm_key(svg_path.stem):
            matched.append(f)
    if len(matched) == 1:
        fid = matched[0]["id"]
        return fid, [t for t in targets if t.get("figure") in (None, fid)], warnings
    if len(figures) == 1 and any(t.get("figure") in (None, figures[0]["id"]) for t in targets):
        fid = figures[0]["id"]
        return fid, [t for t in targets if t.get("figure") in (None, fid)], warnings
    if all(t.get("figure") is None for t in targets):
        warnings.append("plan has no figure binding for targets; applying all series-level targets to the given SVG.")
        return None, list(targets), warnings
    if not targets:
        return None, [], ["plan contains no label targets; nothing to apply"]
    return None, [], ["could not determine which figure this SVG is; pass --figure explicitly. Candidates: " + json.dumps([{"id": f["id"], "source": f.get("source")} for f in figures], ensure_ascii=False)]


def apply_labels_to_svg(svg_path: Path, out_path: Path, plan: dict[str, Any], figure_id: Optional[str] = None) -> tuple[dict[str, Any], int]:
    svg_path, out_path = Path(svg_path), Path(out_path)
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION, "kind": "g04_apply_report", "status": "fail",
        "source": posix_path(svg_path), "output": posix_path(out_path), "figure": figure_id,
        "applied": [], "unresolved": [], "warnings": [], "uncertainties": [], "errors": [],
    }
    if not svg_path.is_file():
        report["errors"].append(f"source SVG not found: {svg_path}")
        return report, 2
    try:
        before_root, original_bytes = parse_svg(svg_path)
    except Exception as exc:
        report["errors"].append(f"source SVG could not be parsed: {type(exc).__name__}: {exc}")
        return report, 2
    register_svg_namespaces(original_bytes)
    before_paths = element_paths(before_root)
    fid, targets, sel_issues = select_targets_for_svg(plan, svg_path, figure_id)
    report["figure"] = fid
    if sel_issues:
        report["errors"].extend(sel_issues)
        if not targets:
            return report, 2
    fonts = plan.get("fonts", {})
    canvas = svg_canvas(before_root)
    warnings: list[str] = []
    uncertainties: list[str] = []
    errors: list[str] = []
    unresolved: list[dict[str, Any]] = []
    applied: list[dict[str, Any]] = []

    edits: list[dict[str, Any]] = []
    excluded_paths: list[str] = []
    for t in targets:
        tid = t.get("id")
        if t.get("status") != "resolved" or not t.get("expected_text"):
            unresolved.append({"target": tid, "code": t.get("status_code", "unresolved"), "issues": t.get("issues", []), "old_text": t.get("old_text")})
            continue
        matches, code, detail = match_source_elements(before_root, t, before_paths)
        if code:
            unresolved.append({"target": tid, "code": code, "detail": detail, "old_text": t.get("old_text")})
            continue
        for path, el in matches:
            edits.append({"target": t, "path": path, "source_text": visible_text_lines(el)})
            if path not in excluded_paths:
                excluded_paths.append(path)

    if not edits:
        report["unresolved"] = unresolved
        report["errors"].append("no target label could be safely located and edited" + ("" if not unresolved else "; see unresolved"))
        report["warnings"] = warnings
        return report, 2

    work_root = copy.deepcopy(before_root)
    parent_map = build_parents(work_root)
    applied_by_path: dict[str, dict[str, Any]] = {}
    for edit in edits:
        t = edit["target"]
        path = edit["path"]
        el = element_at_path(work_root, path)
        if el is None:
            errors.append(f"internal: edited element at path {path} could not be located after deep copy")
            continue
        geom = text_geometry(el, parent_map)
        expected = t["expected_text"]
        layout = compute_layout(t, expected, geom, canvas, fonts)
        for w in layout["warnings"]:
            warnings.append(f"target {t.get('id')}: {w}")
        _write_label(el, layout, fonts, warnings)
        applied_by_path[path] = {"target_id": t.get("id"), "path": path, "element_id": el.get("id"), "layout": layout, "expected_text": expected}

    # verify edited labels in memory (codepoint exact)
    applied: list[dict[str, Any]] = []
    for path, rec in applied_by_path.items():
        el = element_at_path(work_root, path)
        actual_lines = visible_text_lines(el) if el is not None else []
        chk = check_lines_against_expected(rec["expected_text"], actual_lines)
        layout = rec["layout"]
        item = {
            "target_id": rec["target_id"],
            "element_id": rec["element_id"],
            "path": path,
            "old_text": next((e["source_text"] for e in edits if e["path"] == path), None),
            "expected_text": rec["expected_text"],
            "actual_lines": actual_lines,
            "visible_exact": chk["visible_exact"],
            "content_codepoint_exact": chk["content_codepoint_exact"],
            "layout_breaks_only": chk["layout_breaks_only"],
            "joins": chk["joins"],
            "first_diff": chk["first_diff"],
            "codepoints_compared": chk["codepoints_compared"],
            "expected_codepoints": codepoint_table(rec["expected_text"]),
            "font_size_px": layout["selected_font_size_px"],
            "original_font_size_px": layout["original_font_size_px"],
            "estimated_min_fit_font_size_px": layout["estimated_min_fit_font_size_px"],
            "required_min_font_size_px": layout["required_min_font_size_px"],
            "auto_wrapped": layout["auto_wrapped"],
            "line_count": len(actual_lines),
            "line_widths_px_estimate": layout["line_widths_px"],
            "max_width_px": layout["max_width_px"],
            "position_shift_px": layout["position_shift_px"],
            "bbox_after_shift_estimate": layout["bbox_after_shift_estimate"],
            "within_bounds_estimate": layout["within_bounds"],
            "overflow_estimate": layout["overflow"],
            "below_min_font_size": layout["below_min_font_size"],
            "layout_warnings": layout["warnings"],
            "layout": layout,
        }
        applied.append(item)
        if not chk["content_codepoint_exact"]:
            errors.append(f"target {rec['target_id']}: written text does not match the expected codepoints exactly: {json.dumps(chk['first_diff'], ensure_ascii=False)}")
        for w in layout["warnings"]:
            if "below the required minimum" in w or "does not fit" in w or "exceeds max_width" in w or "exceeding max_lines" in w:
                uncertainties.append(f"target {rec['target_id']}: {w}")

    # non-target structure: before vs edited (in memory)
    before_non = structure_records(before_root, excluded_paths)
    after_non = structure_records(work_root, excluded_paths)
    struct_mem = compare_structure(before_root, work_root, excluded_paths, excluded_paths)
    # also verify edit paths still point to the same target elements (no sibling moved)
    target_paths_ok = all(element_at_path(work_root, p) is not None for p in excluded_paths)
    if not struct_mem["match"]:
        errors.append("non-target structure changed during editing: " + json.dumps(struct_mem["differences"][:4], ensure_ascii=False))
    if not target_paths_ok:
        errors.append("target label elements could not be re-located at their original document paths after editing")

    # serialise + reparse + re-verify
    payload = serialize_svg(work_root)
    serialized = {"ok": False, "structure_match": False, "checks": []}
    if not errors:
        try:
            re_root = reparse_svg_bytes(payload)
            struct_ser = compare_structure(before_root, re_root, excluded_paths, excluded_paths)
            serialized["structure_match"] = struct_ser["match"]
            serialized["differences"] = struct_ser["differences"]
            if not struct_ser["match"]:
                errors.append("serialised output differs from the source outside target labels: " + json.dumps(struct_ser["differences"][:4], ensure_ascii=False))
                struct_mem = struct_ser
            for item in applied:
                el = element_at_path(re_root, item["path"])
                lines = visible_text_lines(el) if el is not None else []
                chk2 = check_lines_against_expected(item["expected_text"], lines)
                serialized["checks"].append({"target_id": item["target_id"], "content_codepoint_exact": chk2["content_codepoint_exact"], "actual_lines": lines, "first_diff": chk2["first_diff"]})
                if not chk2["content_codepoint_exact"] or lines != item["actual_lines"]:
                    errors.append(f"target {item['target_id']}: serialised output does not reproduce the expected text: {json.dumps(chk2['first_diff'], ensure_ascii=False)}")
            serialized["ok"] = not errors
        except Exception as exc:
            errors.append(f"serialised SVG could not be re-parsed: {type(exc).__name__}: {exc}")

    if unresolved:
        uncertainties.append(f"{len(unresolved)} target(s) could not be applied safely and were left unchanged; see unresolved.")
    if errors:
        report.update({"status": "fail", "applied": applied, "unresolved": unresolved, "warnings": dedupe(warnings), "uncertainties": dedupe(uncertainties), "errors": dedupe(errors), "non_target_structure": {**struct_mem, "source": posix_path(svg_path)}})
        return report, 2

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".writing")
    tmp.write_bytes(payload)
    os.replace(str(tmp), str(out_path))

    status = "pass"
    if unresolved or uncertainties:
        status = "needs_review"
    report.update({
        "status": status,
        "applied": applied,
        "unresolved": unresolved,
        "non_target_structure": {
            **struct_mem,
            "source_records_hash": sha256_bytes(json.dumps(before_non, ensure_ascii=False, sort_keys=True).encode("utf-8")),
            "output_records_hash": sha256_bytes(json.dumps(after_non, ensure_ascii=False, sort_keys=True).encode("utf-8")),
            "excluded_target_paths": excluded_paths,
            "target_elements": len(excluded_paths),
            "target_paths_stable": target_paths_ok,
            "serialized_verification": serialized,
        },
        "font_requirement": {"family": fonts.get("family"), "min_size_px": fonts.get("min_size_px"), "source": fonts.get("origin")},
        "canvas": canvas,
        "estimate_method": "heuristic_em_width_v1; not real font metrics",
        "code_point_policy": "expected strings are compared codepoint-by-codepoint without Unicode normalisation; only layout breaks (newlines / spaces removed at break points, recorded in joins) may be inserted by auto-wrap; no non-whitespace character may be added, removed or substituted",
        "warnings": dedupe(warnings),
        "uncertainties": dedupe(uncertainties),
        "errors": [],
    })
    return report, (0 if status == "pass" else 3)


# ---------------------------------------------------------------------------
# OCR + bitmap plan / bitmap check
# ---------------------------------------------------------------------------

def build_ocr_probe(resources: dict[str, Any], enabled: bool = True) -> dict[str, Any]:
    tess = shutil.which("tesseract")
    declared = [t.get("name") for t in resources.get("ocr_tools", []) if isinstance(t, dict) and t.get("name")]
    info: dict[str, Any] = {
        "enabled": bool(enabled),
        "local_tesseract": tess,
        "available": bool(tess) and bool(enabled),
        "runner": "tesseract_cli" if (tess and enabled) else None,
        "declared_ocr_tools": declared,
        "languages": [],
        "status": None,
        "reason": None,
        "auxiliary_only": True,
    }
    if not enabled:
        info["status"] = "skipped"
        info["reason"] = "OCR was disabled by --no-ocr; label text in the raster is unverified by this script."
        return info
    if tess:
        try:
            proc = subprocess.run([tess, "--list-langs"], capture_output=True, text=True, timeout=20)
            langs = []
            for line in (proc.stdout or "").splitlines():
                s = line.strip()
                if s and not s.lower().startswith("list of available"):
                    langs.append(s)
            info["languages"] = langs
        except Exception as exc:
            info["languages"] = []
            info["list_langs_error"] = f"{type(exc).__name__}: {exc}"
        info["status"] = "available"
        info["reason"] = "local tesseract CLI found; OCR is auxiliary only and never replaces visual inspection of the output image."
    elif declared:
        info["status"] = "declared_not_invocable"
        info["reason"] = "resources.yaml declares OCR tool(s) " + ", ".join(str(x) for x in declared) + " but no local tesseract CLI is available; this script cannot invoke the declared runtime tool. Run it through the runtime interface and record the result, or mark OCR unverified."
    else:
        info["status"] = "unavailable"
        info["reason"] = "no OCR tool is declared in resources.yaml and tesseract is not installed; raster label text cannot be OCR-verified by this script."
    return info


def run_ocr_on_image(image_path: Path, ocr: dict[str, Any], language_code: Optional[str], targets: list[dict[str, Any]]) -> dict[str, Any]:
    base: dict[str, Any] = {
        "status": ocr.get("status"), "performed": False, "runner": ocr.get("runner"),
        "requested_language": None, "language_used": None, "text": "", "text_truncated": "", "labels": [],
        "reason": ocr.get("reason"),
    }
    if not ocr.get("available"):
        return base
    langs = ocr.get("languages") or []
    want_zh = language_code in ("zh", "bilingual")
    lang = "eng"
    if want_zh and "chi_sim" in langs:
        lang = "chi_sim+eng"
    elif want_zh and "chi_sim_vert" in langs:
        lang = "chi_sim_vert+eng"
    base["requested_language"] = lang
    attempts = [lang] + (["eng"] if lang != "eng" else [])
    last_err = ""
    for attempt in attempts:
        try:
            proc = subprocess.run([ocr["local_tesseract"], str(image_path), "stdout", "--psm", "6", "-l", attempt], capture_output=True, text=True, timeout=120)
            if proc.returncode == 0:
                text = proc.stdout or ""
                compact = re.sub(r"\s+", "", text)
                label_results = []
                for t in targets:
                    expected = t.get("expected_text") or ""
                    compact_exp = re.sub(r"\s+", "", expected)
                    found = bool(compact_exp) and compact_exp in compact
                    label_results.append({
                        "target_id": t.get("id"), "expected_text": expected,
                        "found_in_ocr": found, "match_method": "whitespace_insensitive_substring_in_ocr_text (auxiliary OCR only; NOT codepoint proof)",
                    })
                return {
                    **base, "status": "performed", "performed": True, "language_used": attempt,
                    "text": text, "text_truncated": truncate(text, 4000), "labels": label_results,
                    "all_found": bool(label_results) and all(x["found_in_ocr"] for x in label_results),
                    "note": "OCR output is noisy and cannot prove exact codepoints, sub/superscripts, full-width forms or layout; manual visual inspection of the output image is still required.",
                }
            last_err = f"rc={proc.returncode}: {(proc.stderr or '')[-240:]}"
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"
    return {**base, "status": "failed", "performed": False, "error": last_err, "reason": "tesseract was found but the OCR run failed; label text remains unverified."}


def check_bitmap_core(image_path: Path, source_path: Optional[Path], targets: list[dict[str, Any]], plan: dict[str, Any], resources: dict[str, Any], out_dir: Path, ocr_enabled: bool = True, rel: Optional[str] = None, image_tool_declared: Optional[bool] = None) -> dict[str, Any]:
    image_path = Path(image_path)
    result: dict[str, Any] = {
        "file": rel or posix_path(image_path),
        "kind": "raster",
        "status": "fail",
        "errors": [], "warnings": [], "uncertainties": [],
        "checks": {},
    }
    if not image_path.is_file():
        result["errors"].append(f"image file not found: {image_path}")
        return result
    info = image_info(image_path)
    result["image"] = info
    if info.get("format") is None:
        result["errors"].append("file does not have a recognised raster image signature (png/jpeg/webp/gif/bmp)")
    if info.get("bytes") is not None and info["bytes"] < 32:
        result["errors"].append(f"raster file is implausibly small ({info['bytes']} bytes) and may be a placeholder")
    if info.get("format") not in (None, "png", "jpeg", "webp", "gif", "bmp"):
        result["errors"].append(f"format {info.get('format')!r} is not a supported raster image for this check")
    source_info = None
    if source_path is not None and Path(source_path).is_file():
        source_info = image_info(Path(source_path))
        result["source_image"] = {"path": posix_path(Path(source_path)), **source_info}
        same_dims = None
        if source_info.get("width") and info.get("width"):
            same_dims = (source_info["width"], source_info["height"]) == (info["width"], info["height"])
        result["checks"]["dimensions_match_source"] = same_dims
        if same_dims is False:
            canvas = plan.get("canvas") or {}
            if canvas.get("width") and canvas.get("height") and (canvas["width"], canvas["height"]) == (info["width"], info["height"]):
                result["warnings"].append("output dimensions differ from the source but match the declared canvas; confirm re-layout was intended.")
            else:
                result["warnings"].append(f"output dimensions {info['width']}x{info['height']} differ from source {source_info['width']}x{source_info['height']}; confirm no cropping/rescaling occurred.")
    else:
        result["source_image"] = None
        result["warnings"].append("source image was not available for a dimension comparison.")

    lang_code = None
    for t in targets:
        code = (t.get("language") or {}).get("resolved_code") if isinstance(t.get("language"), dict) else t.get("resolved_language_code")
        if code in ("zh", "en", "bilingual"):
            lang_code = code
            break
    if lang_code is None:
        lang_code = (plan.get("language", {}).get("language", {}) or {}).get("code")
    ocr_info = build_ocr_probe(resources, ocr_enabled)
    ocr_run = run_ocr_on_image(image_path, ocr_info, lang_code, targets)
    result["checks"]["ocr_probe"] = ocr_info
    result["checks"]["ocr"] = ocr_run
    if ocr_run.get("performed"):
        for lab in ocr_run.get("labels", []):
            if not lab.get("found_in_ocr"):
                result["warnings"].append(f"OCR (auxiliary) did not find label {lab.get('target_id')!r} in the raster text; OCR is unreliable for scripts/sub-superscripts, so inspect the image manually.")
        if ocr_run.get("all_found"):
            result["uncertainties"].append("OCR (auxiliary) found all expected label strings after whitespace removal, but OCR is not codepoint proof; manual visual confirmation of labels, font, wrapping and non-target graphics is still required.")
        else:
            result["uncertainties"].append("OCR could not confirm every expected label; label accuracy in the raster is unverified and requires manual visual inspection.")
    else:
        result["uncertainties"].append(f"label text in the raster is unverified: {ocr_run.get('reason') or ocr_info.get('reason')}")
        result["checks"]["label_match"] = "unverified"
    result["checks"]["visual_content"] = "unverified_by_script"
    result["uncertainties"].append("visual content, fonts, wrapping quality, non-target graphics and label positions in a raster output were NOT verified by this script; inspect the actual image (and record what was checked).")
    if image_tool_declared is False:
        result["uncertainties"].append("no image generation/editing tool is declared in resources.yaml; provenance of this raster output is unverified — only a real runtime tool call log can establish it.")
    if ocr_info.get("status") == "declared_not_invocable":
        result["uncertainties"].append("resources.yaml declares OCR tool(s) " + ", ".join(str(x) for x in ocr_info.get("declared_ocr_tools", [])) + "; run them through the runtime interface and record the result.")
    result["checks"]["labels_expected"] = [{"target_id": t.get("id"), "expected_text": t.get("expected_text"), "old_text": t.get("old_text"), "language": t.get("language"), "order": t.get("order")} for t in targets]
    if result["errors"]:
        result["status"] = "fail"
    else:
        result["status"] = "needs_review"
    return result


def build_bitmap_prompt(fig: Optional[dict[str, Any]], targets: list[dict[str, Any]], fonts: dict[str, Any], source_info: Optional[dict[str, Any]], source_path: str, out_abs: str, case_id: str) -> str:
    lines = []
    lines.append("Edit the supplied raster scientific figure by replacing ONLY the text labels listed below. Keep every other pixel, shape, colour, arrow, leader line, axis, tick, legend, panel and caption exactly as in the source image.")
    lines.append("")
    lines.append(f"CASE: {case_id}")
    if fig:
        lines.append(f"FIGURE: {fig.get('id')}" + (f" — {fig.get('title')}" if fig.get("title") else ""))
    lines.append(f"SOURCE IMAGE: {source_path}" + (f" ({source_info.get('width')}x{source_info.get('height')} px)" if source_info and source_info.get("width") else ""))
    lines.append(f"OUTPUT: exactly one file at {out_abs}" + (f"; same format ({source_info.get('format')}) and same pixel dimensions as the source" if source_info and source_info.get("format") else "; same format, dimensions and aspect ratio as the source"))
    lines.append("")
    lines.append("LABEL CHANGES (exact strings; replace the old text with the new text):")
    for i, t in enumerate(targets, start=1):
        tid = t.get("id")
        old = t.get("old_text")
        expected = t.get("expected_text") or ""
        lines.append(f"Label {i} [{tid}]" + (f" — target element id(s): {', '.join(t.get('target_ids', []))}" if t.get("target_ids") else ""))
        if old is not None:
            lines.append(f"  OLD TEXT to remove: {json.dumps(old, ensure_ascii=False)}")
        else:
            lines.append("  OLD TEXT: not supplied; locate the label by the target description/target ids/position and the NEW TEXT's role in the figure.")
        lines.append(f"  NEW TEXT (copy verbatim, codepoint for codepoint): {json.dumps(expected, ensure_ascii=False)}")
        if "\n" in expected:
            lines.append(f"  Rendered lines (keep this exact stack order): {json.dumps(expected.split(chr(10)), ensure_ascii=False)}")
        lang = t.get("language") or {}
        code = lang.get("resolved_code") if isinstance(lang, dict) else None
        if code == "bilingual":
            lines.append(f"  Language: bilingual, order = {t.get('order') or 'as given in NEW TEXT'}; do not swap the order, do not translate, do not add a third language, do not drop either language.")
        elif code in ("zh", "en"):
            lines.append(f"  Language: {code}; keep exactly this language and script.")
        else:
            lines.append("  Language: exactly as given in NEW TEXT; do not translate.")
        if t.get("box"):
            b = t["box"]
            lines.append(f"  Placement: keep the label inside source-pixel box x={format_number(b[0])} y={format_number(b[1])} w={format_number(b[2])} h={format_number(b[3])}; wrap at spaces/CJK boundaries if needed; shrink the font only if necessary and never below {format_number(t.get('min_font_size_px') or fonts.get('min_size_px') or 8)} px; do not cover key graphics.")
        elif t.get("position"):
            pos = t["position"]
            lines.append(f"  Placement: keep the label anchored near source-pixel position ({format_number(pos[0])}, {format_number(pos[1])}); expand away from the graphics; do not cover key graphics.")
        if t.get("max_width_px"):
            lines.append(f"  Max label width: {format_number(t['max_width_px'])} px; wrap onto multiple lines rather than exceeding it or shrinking below the minimum font size.")
        if t.get("qualifiers"):
            lines.append("  Must keep these qualifiers verbatim: " + "; ".join(json.dumps(q, ensure_ascii=False) for q in t["qualifiers"]))
        lines.append("  Do not substitute look-alike characters (e.g. micro sign U+00B5 µ vs Greek mu U+03BC μ, subscript ₂ U+2082 vs digit 2, U+2212 minus vs hyphen, full-width vs ASCII punctuation).")
    lines.append("")
    lines.append("TYPOGRAPHY (if the label must be re-rendered):")
    if fonts.get("family"):
        lines.append(f"- font family: {fonts['family']} (fallbacks: {', '.join(fonts.get('fallbacks', []))}); match the source figure's weight/style/hierarchy; do not switch to a decorative or different typeface.")
    else:
        lines.append("- font family: no explicit requirement was given; match the source figure's existing font, weight and size hierarchy as closely as possible.")
    if fonts.get("min_size_px") is not None:
        lines.append(f"- minimum font size: {format_number(fonts['min_size_px'])} px — never render label text smaller than this.")
    elif fonts.get("size_px") is not None:
        lines.append(f"- label font size: {format_number(fonts['size_px'])} px.")
    lines.append(f"- line spacing: about {format_number(fonts.get('line_height_factor') or DEFAULT_LINE_HEIGHT_FACTOR)}x font size for stacked lines.")
    for note in (fonts.get("notes") or [])[:8]:
        lines.append(f"- stated rule: {truncate(note, 240)}")
    lines.append("")
    lines.append("HARD CONSTRAINTS:")
    lines.append("- Modify ONLY the labels listed above. Do not add, remove, move, rotate, recolour or redraw any other text, shape, arrow, axis, tick, legend, panel or background.")
    lines.append("- Never translate, paraphrase, abbreviate or omit words/qualifiers; never change numbers, units, superscripts/subscripts or symbols; never change the reading direction or swap languages.")
    lines.append("- If the new text is longer, use wrapping and, only if needed, a smaller font not below the stated minimum, while keeping the label clear of key graphics. Do not let labels overlap each other or clip at the image edge.")
    lines.append("- Do not crop, flip, mirror or change the aspect ratio; do not add watermarks, borders, captions or extra panels.")
    lines.append(f"- Output exactly one image file at {out_abs}; if you cannot produce a genuine edited image, do not output a placeholder or text description.")
    return "\n".join(lines)


def build_bitmap_plan(plan: dict[str, Any], resources: dict[str, Any], out_dir: Path, image_path: Optional[str] = None, figure_id: Optional[str] = None, requested_tool: Optional[str] = None) -> dict[str, Any]:
    figures = plan.get("figures", [])
    all_targets = plan.get("targets", [])
    fonts = plan.get("fonts", {})
    case_id = plan.get("case_id")
    image_tool, tool_choice = pick_tool(resources, requested_tool, prefer="image_edit")
    ocr_info = build_ocr_probe(resources, True)
    issues: list[str] = []
    warnings: list[str] = []
    requests: list[dict[str, Any]] = []

    selected_figs: list[dict[str, Any]] = []
    if image_path:
        ip = Path(image_path)
        ip_abs = posix_path(ip)
        matched = [f for f in figures if f.get("source_resolved") == ip_abs or (f.get("source") and norm_key(Path(f["source"]).stem) == norm_key(ip.stem))]
        if matched:
            selected_figs = [matched[0]]
        else:
            selected_figs = [{"id": figure_id or f"image-{slugify(ip.stem)}", "title": None, "source": ip_abs, "source_resolved": ip_abs if ip.is_file() else None, "source_exists": ip.is_file(), "source_format": ip.suffix.lower().lstrip("."), "outputs": [], "labels": [], "_adhoc": True}]
            warnings.append(f"--image {image_path} does not match any figure in the plan; a one-off request was created for it.")
    elif figure_id:
        matched = [f for f in figures if norm_key(f["id"]) == norm_key(figure_id)]
        if not matched:
            issues.append(f"--figure {figure_id!r} does not match any figure in the plan: {[f['id'] for f in figures]}")
        selected_figs = matched
    else:
        selected_figs = [f for f in figures if (f.get("source_format") in {x.lstrip('.') for x in RASTER_EXTS}) or (not (f.get("source") or "").lower().endswith(".svg"))]
        if not selected_figs:
            issues.append("no raster figure source was found in the plan; bitmap-plan applies only to raster originals (use apply-svg for editable SVG).")

    for fig in selected_figs:
        fid = fig["id"]
        if figure_id and not fig.get("_adhoc") and norm_key(fid) != norm_key(figure_id):
            continue
        if image_path:
            tlist = [t for t in all_targets if t.get("figure") in (None, fid)] if not fig.get("_adhoc") else list(all_targets)
        else:
            tlist = [t for t in all_targets if t.get("figure") in (None, fid)]
        resolved = [t for t in tlist if t.get("status") == "resolved" and t.get("expected_text")]
        unresolved = [{"target": t.get("id"), "code": t.get("status_code"), "issues": t.get("issues")} for t in tlist if t not in resolved]
        src = image_path if image_path else (fig.get("source_resolved") or fig.get("source"))
        src_path = Path(src) if src else None
        src_info = image_info(src_path) if src_path is not None and src_path.is_file() else None
        raster_outs = [o for o in fig.get("outputs", []) if Path(o["path"]).suffix.lower() in RASTER_EXTS]
        if image_path and fig.get("_adhoc"):
            if src_path is not None:
                suffix = src_path.suffix.lower() or ".png"
                out_rel = f"{slugify(src_path.stem)}_edited{suffix}"
                out_abs = out_dir / out_rel
                output_declared = False
                out_format = suffix.lstrip(".")
            else:
                out_rel, out_abs, output_declared, out_format = None, None, False, None
        elif raster_outs:
            out_rel = raster_outs[0]["path"]
            out_abs = raster_outs[0]["path"] if Path(out_rel).is_absolute() else out_dir / out_rel
            output_declared = raster_outs[0].get("source") not in (None, "proposed")
            out_format = raster_outs[0].get("format") or Path(out_rel).suffix.lower().lstrip(".")
        else:
            suffix = (src_path.suffix.lower() if src_path else ".png")
            out_rel = f"{slugify(fig.get('id') or (src_path.stem if src_path else 'figure'))}_edited{suffix}"
            out_abs = out_dir / out_rel
            output_declared = False
            out_format = suffix.lstrip(".")
            warnings.append(f"figure {fid}: no raster output filename in the plan; proposed {out_rel}.")
        rid = f"{fid}--{slugify(Path(out_rel).stem)}"
        prompt = build_bitmap_prompt(None if fig.get("_adhoc") else fig, resolved, fonts, src_info, str(src), posix_path(out_abs) or str(out_abs), case_id)
        status = "ready_for_agent_edit"
        blocked_by: list[str] = []
        if not resolved:
            status = "blocked_unresolved_targets"
            blocked_by.append("no resolved target label with exact text")
        if not image_tool:
            status = "blocked_tool_not_declared" if tool_choice.get("requested") else "blocked_missing_image_tool"
            blocked_by.append(tool_choice.get("reason", "no image editing tool declared"))
            if not resolved and "no resolved target label with exact text" not in blocked_by:
                blocked_by.append("no resolved target label with exact text")
        request = {
            "request_id": rid,
            "figure": fid,
            "source_image": posix_path(src_path) if src_path is not None else None,
            "source_exists": bool(src_path is not None and src_path.is_file()),
            "source_dimensions": {"width": src_info.get("width"), "height": src_info.get("height")} if src_info else None,
            "output": out_rel,
            "output_abs": posix_path(out_abs) if out_abs is not None else None,
            "format": out_format,
            "output_declared_in_case": output_declared,
            "status": status,
            "blocked_by": blocked_by,
            "tool": ({
                "name": image_tool["name"], "type": image_tool.get("type"), "roles": image_tool.get("roles"),
                "declared_in_resources": True, "resources_yaml": resources.get("path"),
                "probe": image_tool.get("probe"), "invocation": "The agent must call this tool through the runtime's actual interface. This script never calls it and never claims it ran.",
            } if image_tool else None),
            "tool_choice": tool_choice,
            "inputs": ([{"role": "source_image", "path": posix_path(src_path), "exists": bool(src_path is not None and src_path.is_file())}] if src_path is not None else []),
            "labels": [
                {
                    "id": t.get("id"), "old_text": t.get("old_text"), "expected_text": t.get("expected_text"),
                    "expected_lines": t.get("expected_paragraphs"), "language": t.get("resolved_language_code"),
                    "order": t.get("order"), "target_ids": t.get("target_ids", []), "occurrences": t.get("occurrences"),
                    "box": t.get("box"), "position": t.get("position"), "max_width_px": t.get("max_width_px"),
                    "min_font_size_px": t.get("min_font_size_px"), "qualifiers": t.get("qualifiers", []),
                } for t in resolved
            ],
            "unresolved_targets": unresolved,
            "prompt": prompt,
            "negative_constraints": [
                "do not change non-target text, shapes, colours, arrows, axes, legends or background",
                "do not translate, paraphrase, abbreviate or omit qualifiers/units/symbols",
                "do not swap bilingual order or add a third language",
                "do not crop, flip, stretch or change dimensions/aspect ratio",
                "no watermark, caption, extra panel or placeholder",
            ],
            "post_checks": [
                "Confirm the returned file is a real image (signature + dimensions) and inspect it visually.",
                "Check every label against label_plan.json codepoint by codepoint (including sub/superscripts, µ/μ, full-width punctuation).",
                "Verify non-target labels, shapes, arrows, axes and colours are unchanged.",
                "Run check-bitmap on the actual output; if no OCR tool is available the label match stays unverified and must be checked visually.",
            ],
            "check_command": f"python -B {SCRIPT_RUNTIME} check-bitmap --image {shell_quote(str(out_abs))} --source {shell_quote(str(src_path))} --plan {shell_quote(str(out_dir / 'bitmap_edit_plan.json'))} --json",
        }
        requests.append(request)

    if not requests and not issues:
        issues.append("no bitmap request could be built from the plan (no raster figure source and no --image).")
    if any(r["status"] == "blocked_missing_image_tool" for r in requests):
        overall = "blocked_missing_tool"
    elif any(r["status"] == "blocked_tool_not_declared" for r in requests):
        overall = "blocked_missing_tool"
    elif any(r["status"] == "blocked_unresolved_targets" for r in requests) or issues:
        overall = "needs_agent_input"
    else:
        overall = "ready"
    uncertainties = [
        "This bitmap plan is not evidence that any image was edited. Only a real image-tool call, its saved output, and subsequent checks count.",
    ]
    if image_tool is None:
        uncertainties.append("No image editing/generation tool declared in environment/resources.yaml is available for this plan; requests are blocked and no image may be claimed as generated.")
    else:
        uncertainties.append(f"requests target the declared runtime tool {image_tool['name']!r}; the script did not call it. The agent must make the call and record the real output.")
    if not ocr_info.get("available"):
        uncertainties.append("OCR is unavailable to this script (" + str(ocr_info.get("reason")) + "); bitmap label checks will remain unverified unless a real OCR/vision check is run by the agent.")
    if image_path is None:
        uncertainties.append("bitmap requests are keyed to the raster figures found in the plan; pass --image for a specific file.")
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "g04_bitmap_edit_plan",
        "case_id": case_id,
        "status": overall,
        "resources": resources,
        "tool_choice": tool_choice,
        "ocr_probe": ocr_info,
        "requests": requests,
        "issues": issues,
        "warnings": dedupe(warnings),
        "uncertainties": uncertainties,
        "notes": [
            "Prompts contain only exact text/language/order/font requirements from the input or a documented built-in default; no translation is performed by this tool.",
            "A raster output is never considered fully verified by this script: OCR is auxiliary at best and visual inspection remains required.",
        ],
    }


# ---------------------------------------------------------------------------
# Audit: target labels, layout estimates, overlap, non-target structure, OCR
# ---------------------------------------------------------------------------

def collect_text_boxes(root: ET.Element) -> list[dict[str, Any]]:
    parents = build_parents(root)
    paths = element_paths(root)
    out: list[dict[str, Any]] = []
    for el in root.iter():
        if local_name(el.tag) != "text":
            continue
        geom = text_geometry(el, parents)
        lines = visible_text_lines(el)
        lh = geom["font_size_px"] * DEFAULT_LINE_HEIGHT_FACTOR
        bbox = text_bbox(lines, geom["font_size_px"], geom["text_anchor"], geom["x"], geom["y"], lh)
        out.append({
            "path": paths[id(el)], "id": el.get("id"), "lines": lines, "text": "\n".join(lines),
            "bbox": [round(v, 2) for v in bbox], "font_size_px": geom["font_size_px"],
            "text_anchor": geom["text_anchor"], "x": geom["x"], "y": geom["y"], "has_transform": geom["has_transform"],
        })
    return out


def estimate_overlaps(boxes: list[dict[str, Any]], min_area: float = 4.0) -> list[dict[str, Any]]:
    overlaps = []
    for i in range(len(boxes)):
        a = boxes[i]
        if not a["text"].strip():
            continue
        ax0, ay0, ax1, ay1 = a["bbox"]
        for j in range(i + 1, len(boxes)):
            b = boxes[j]
            if not b["text"].strip():
                continue
            bx0, by0, bx1, by1 = b["bbox"]
            ix0, iy0 = max(ax0, bx0), max(ay0, by0)
            ix1, iy1 = min(ax1, bx1), min(ay1, by1)
            if ix1 > ix0 and iy1 > iy0:
                area = (ix1 - ix0) * (iy1 - iy0)
                if area >= min_area:
                    overlaps.append({
                        "a": {"path": a["path"], "id": a["id"], "text": truncate(a["text"], 60)},
                        "b": {"path": b["path"], "id": b["id"], "text": truncate(b["text"], 60)},
                        "intersection_area_px2_estimate": round(area, 2),
                    })
    return overlaps


def audit_svg_output(path: Path, rel: str, out_dir: Path, fig: Optional[dict[str, Any]], targets: list[dict[str, Any]], plan: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {"file": rel, "kind": "svg", "status": "fail", "errors": [], "warnings": [], "uncertainties": [], "checks": {}}
    try:
        root, _data = parse_svg(path)
    except Exception as exc:
        result["errors"].append(f"SVG could not be parsed: {type(exc).__name__}: {exc}")
        return result
    fonts = plan.get("fonts", {})
    canvas = svg_canvas(root)
    parents = build_parents(root)
    paths = element_paths(root)
    boxes = collect_text_boxes(root)
    box_by_path = {b["path"]: b for b in boxes}
    errors: list[str] = []
    warnings: list[str] = []
    uncertainties: list[str] = []
    label_checks: list[dict[str, Any]] = []
    layout_checks: list[dict[str, Any]] = []
    output_target_paths: list[str] = []
    output_all_located = True
    old_remaining: list[dict[str, Any]] = []

    for t in targets:
        tid = t.get("id")
        expected = t.get("expected_text")
        if t.get("status") != "resolved" or not expected:
            errors.append(f"target {tid}: unresolved in label_plan ({t.get('status_code')}); the label cannot be verified")
            output_all_located = False
            continue
        m = match_output_elements(root, t, strict=True)
        if m["issue"]:
            output_all_located = False
            old_count = sum(1 for b in boxes if t.get("old_text") is not None and old_lines_match(str(t["old_text"]), b["lines"]))
            errors.append(f"target {tid}: {m['issue']}: {m['detail']}" + (f" (old text still present in {old_count} <text> element(s))" if old_count else ""))
            continue
        paths_found = [p for p, _el in m["elements"]]
        for p in paths_found:
            if p not in output_target_paths:
                output_target_paths.append(p)
        per_el = []
        all_exact = True
        for chk in m["checks"]:
            if not chk.get("content_codepoint_exact"):
                all_exact = False
            per_el.append({k: v for k, v in chk.items() if k not in ("expected_visible_lines", "joins", "reconstructed")})
        label_checks.append({
            "target_id": tid,
            "expected_text": expected,
            "expected_paragraphs": t.get("expected_paragraphs"),
            "language": t.get("resolved_language_code"),
            "order": t.get("order"),
            "element_ids": [el.get("id") for _p, el in m["elements"]],
            "matched_count": len(m["elements"]),
            "occurrences_expected": t.get("occurrences"),
            "all_content_exact": all_exact,
            "checks": per_el,
        })
        if not all_exact:
            diff = next((c.get("first_diff") for c in m["checks"] if c.get("first_diff")), None)
            errors.append(f"target {tid}: label text is not codepoint-exact against the input text: {json.dumps(diff, ensure_ascii=False)}")
        if t.get("occurrences") is not None and len(m["elements"]) != int(t["occurrences"]):
            errors.append(f"target {tid}: expected {t['occurrences']} occurrence(s) of the corrected text, found {len(m['elements'])}")
        for p, el in m["elements"]:
            b = box_by_path.get(p)
            if b is None:
                continue
            geom = text_geometry(el, parents)
            fs = geom["font_size_px"]
            req_min = t.get("min_font_size_px") if t.get("min_font_size_px") is not None else fonts.get("min_size_px")
            below = bool(req_min is not None and fs < float(req_min) - 0.01)
            if below:
                errors.append(f"target {tid}: font-size {format_number(fs)} px is below the required minimum {format_number(float(req_min))} px")
            max_w = compute_max_width(t, geom["text_anchor"], geom["x"], canvas)
            widths = [text_width_px(line, fs) for line in b["lines"]]
            over = bool(max_w is not None and any(w > max_w + 1e-6 for w in widths))
            bounds = t.get("box") or canvas
            within = True
            if bounds:
                bx0, by0, bw, bh = bounds[0], bounds[1], bounds[2], bounds[3]
                bb = b["bbox"]
                tolerance = 1.5
                within = bb[0] >= bx0 - tolerance and bb[1] >= by0 - tolerance and bb[2] <= bx0 + bw + tolerance and bb[3] <= by0 + bh + tolerance
            if over:
                warnings.append(f"target {tid}: estimated line width {max(widths):.1f} px exceeds available width {max_w:.1f} px (heuristic estimate; inspect the rendered image).")
            if not within:
                warnings.append(f"target {tid}: estimated text bbox {b['bbox']} is outside the {'target box' if t.get('box') else 'canvas'}; inspect the rendered image.")
            layout_checks.append({
                "target_id": tid, "element_id": el.get("id"), "element_path": p,
                "actual_lines": b["lines"], "font_size_px": fs,
                "required_min_font_size_px": float(req_min) if req_min is not None else None,
                "below_min_font_size": below,
                "max_width_px": max_w, "line_widths_px_estimate": [round(w, 2) for w in widths],
                "bbox_estimate": b["bbox"], "within_bounds_estimate": within,
                "overflow_estimate": over, "estimate_method": "heuristic_em_width_v1 (not real font metrics)",
                "text_anchor": geom["text_anchor"], "has_transform": geom["has_transform"],
            })
            if geom.get("has_transform"):
                uncertainties.append(f"target {tid}: the <text> element has a transform; bbox/overlap estimates are in local coordinates and may be inaccurate.")
        # old text remnants
        if t.get("old_text") is not None and str(t["old_text"]) != expected:
            rem = [b for b in boxes if b["path"] not in output_target_paths and old_lines_match(str(t["old_text"]), b["lines"])]
            if rem:
                old_remaining.append({"target": tid, "old_text": t["old_text"], "remaining": [{"id": b["id"], "text": truncate(b["text"], 60)} for b in rem]})
                warnings.append(f"target {tid}: the old text {t['old_text']!r} still appears in {len(rem)} non-target <text> element(s); confirm this is intentional (e.g. a repeated label elsewhere).")

    overlaps = estimate_overlaps(boxes)
    if overlaps:
        warnings.append(f"estimated text/text overlap in {len(overlaps)} pair(s); inspect the rendered image (heuristic bbox estimate).")
    # non-target structure check
    structure: dict[str, Any] = {"match": None, "reason": "no_source_svg"}
    src = fig.get("source_resolved") if fig else None
    if src and Path(src).is_file() and Path(src).suffix.lower() == ".svg":
        if Path(src).resolve() == path.resolve():
            structure = {"match": None, "reason": "in_place_edit"}
            uncertainties.append("the output path equals the source SVG path; the original was overwritten in place, so source-vs-output non-target structure could not be independently compared. Never overwrite /input originals.")
        else:
            try:
                src_root, _ = parse_svg(Path(src))
                src_paths = element_paths(src_root)
                source_target_paths: list[str] = []
                src_ok = True
                for t in targets:
                    if t.get("status") != "resolved":
                        continue
                    sm, code, detail = match_source_elements(src_root, t, src_paths)
                    if code:
                        src_ok = False
                        uncertainties.append(f"target {t.get('id')}: source label for the non-target structure exclusion could not be located ({code}: {detail}); non-target structure could not be verified.")
                    else:
                        for p, _el in sm:
                            if p not in source_target_paths:
                                source_target_paths.append(p)
                if src_ok and output_all_located and output_target_paths:
                    cmp = compare_structure(src_root, root, source_target_paths, output_target_paths)
                    structure = {
                        **cmp,
                        "source": posix_path(Path(src)),
                        "excluded_source_targets": sorted(set(source_target_paths)),
                        "excluded_output_targets": sorted(set(output_target_paths)),
                        "target_elements_excluded": len(set(output_target_paths)),
                    }
                    if not cmp["match"]:
                        errors.append("non-target structure differs from the source SVG (elements/attributes/text outside target labels changed): " + json.dumps(cmp["differences"][:4], ensure_ascii=False))
                else:
                    structure = {"match": None, "reason": "target_locations_unverified"}
            except Exception as exc:
                structure = {"match": None, "reason": "source_parse_error"}
                uncertainties.append(f"source SVG could not be compared: {type(exc).__name__}: {exc}")
    else:
        if fig is None:
            uncertainties.append("no figure binding and no editable source SVG available; non-target structure could not be verified.")
        elif (fig.get("source_format") or "") != "svg":
            uncertainties.append(f"source format is {fig.get('source_format')!r}, not editable SVG; non-target structure cannot be diffed by this script — compare the output against the source image visually.")
        else:
            uncertainties.append("the source SVG was not available at audit time; non-target structure could not be compared.")

    result["checks"] = {
        "labels": label_checks,
        "layout": layout_checks,
        "overlaps": overlaps,
        "old_text_remaining": old_remaining,
        "non_target_structure": structure,
        "font_requirement": {"family": fonts.get("family"), "min_size_px": fonts.get("min_size_px"), "source": fonts.get("origin")},
        "canvas": canvas,
        "text_element_count": len(boxes),
        "target_text_element_count": len(set(output_target_paths)),
        "non_target_text_element_count": len([b for b in boxes if b["path"] not in set(output_target_paths)]),
    }
    result["errors"] = dedupe(errors)
    result["warnings"] = dedupe(warnings)
    result["uncertainties"] = dedupe(uncertainties)
    if errors:
        result["status"] = "fail"
    elif warnings or uncertainties:
        result["status"] = "needs_review"
    else:
        result["status"] = "pass"
    return result


def discover_output_files(out_dir: Path) -> list[Path]:
    skip_dirs = {"assets", "asset", "icons", "icon", "materials", "references", "reference", "__pycache__", "environment"}
    out: list[Path] = []
    if not out_dir.is_dir():
        return out
    for p in sorted(out_dir.rglob("*")):
        try:
            if not p.is_file():
                continue
            rel = p.relative_to(out_dir)
        except (OSError, ValueError):
            continue
        if any(part.startswith(".") for part in rel.parts):
            continue
        if any(part.lower() in skip_dirs for part in rel.parts[:-1]):
            continue
        if p.suffix.lower() in FIGURE_EXTS:
            out.append(p)
    return out


def _load_plan_source(args: argparse.Namespace, out_dir: Path) -> tuple[dict[str, Any], Optional[Path], Optional[Path]]:
    plan_path = Path(args.plan) if getattr(args, "plan", None) else (out_dir / "label_plan.json")
    case_path = Path(args.case) if getattr(args, "case", None) else Path("/input/case.json")
    if plan_path.is_file():
        return read_json(plan_path), plan_path, case_path
    if not case_path.is_file():
        raise FileNotFoundError(f"neither plan {plan_path} nor case {case_path} exists")
    task_path: Optional[Path] = Path(args.task) if getattr(args, "task", None) else None
    if task_path is None:
        default_task = case_path.parent / "task.md"
        if default_task.is_file():
            task_path = default_task
    input_root = Path(args.input_root) if getattr(args, "input_root", None) else None
    model = build_plan_model(case_path, task_path, getattr(args, "spec", None), input_root, out_dir)
    return model["plan"], None, case_path


def targets_for_bitmap_image(plan: dict[str, Any], image_path: Path, figure_id: Optional[str] = None) -> list[dict[str, Any]]:
    if plan.get("kind") == "g04_bitmap_edit_plan":
        reqs = plan.get("requests", [])
        ip = posix_path(image_path)
        matched = [r for r in reqs if r.get("output_abs") == ip or (r.get("output") and Path(r["output"]).name == image_path.name)]
        if not matched:
            if len(reqs) == 1:
                matched = reqs
            else:
                return []
        out = []
        for r in matched:
            for lab in r.get("labels", []):
                out.append({
                    "id": lab.get("id"), "old_text": lab.get("old_text"), "expected_text": lab.get("expected_text"),
                    "expected_paragraphs": lab.get("expected_lines") or (lab.get("expected_text") or "").split("\n"),
                    "target_ids": lab.get("target_ids", []), "occurrences": lab.get("occurrences"),
                    "box": lab.get("box"), "position": lab.get("position"), "max_width_px": lab.get("max_width_px"),
                    "min_font_size_px": lab.get("min_font_size_px"), "allow_shrink": True,
                    "resolved_language_code": lab.get("language"), "order": lab.get("order"),
                    "language": {"resolved_code": lab.get("language")}, "status": "resolved", "status_code": "resolved",
                })
        return out
    figures = plan.get("figures", [])
    targets = plan.get("targets", [])
    ip = posix_path(image_path)
    matched_figs = []
    for f in figures:
        for o in f.get("outputs", []):
            if posix_path(out_abs_path(o["path"], image_path.parent)) == ip or Path(o["path"]).name == image_path.name:
                matched_figs.append(f)
                break
        else:
            if f.get("source_resolved") and norm_key(Path(f["source_resolved"]).stem) == norm_key(image_path.stem):
                matched_figs.append(f)
    if figure_id:
        matched_figs = [f for f in matched_figs if norm_key(f["id"]) == norm_key(figure_id)]
        if not matched_figs and any(norm_key(f["id"]) == norm_key(figure_id) for f in figures):
            matched_figs = [f for f in figures if norm_key(f["id"]) == norm_key(figure_id)]
    if len(matched_figs) == 1:
        fid = matched_figs[0]["id"]
        return [t for t in targets if t.get("figure") in (None, fid)]
    if len(figures) == 1:
        return [t for t in targets if t.get("figure") in (None, figures[0]["id"])]
    return [t for t in targets if t.get("figure") is None]


def out_abs_path(declared: str, out_dir: Path) -> Path:
    p = Path(str(declared).replace("\\", "/"))
    return p if p.is_absolute() else (out_dir / p)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def command_plan(args: argparse.Namespace) -> int:
    out_dir = Path(args.out or "/app/output")
    case_path = Path(args.case)
    if not case_path.is_file():
        print(f"ERROR: case file not found: {case_path}", file=sys.stderr)
        return 2
    task_path: Optional[Path] = Path(args.task) if args.task else None
    if task_path is None:
        default_task = case_path.parent / "task.md"
        if default_task.is_file():
            task_path = default_task
    input_root = Path(args.input_root) if args.input_root else None
    try:
        model = build_plan_model(case_path, task_path, args.spec, input_root, out_dir)
    except Exception as exc:
        print(f"ERROR: plan failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    plan = model["plan"]
    out_dir.mkdir(parents=True, exist_ok=True)
    write_json(out_dir / "label_plan.json", plan)
    rc = 0 if plan["status"] == "ready" else 3
    if args.json:
        print(json.dumps({"status": plan["status"], "label_plan": plan}, ensure_ascii=False, indent=2))
    else:
        print(f"plan: {plan['status']} | targets={len(plan['targets'])} resolved={sum(1 for t in plan['targets'] if t['status'] == 'resolved')} figures={len(plan['figures'])} issues={len(plan['issues'])}")
        print(f"language: {plan['language']['language'].get('code')} (source: {plan['language']['language'].get('source')}); order: {plan['language']['order'].get('value')} (source: {plan['language']['order'].get('source')}); separator: {json.dumps(plan['language']['separator'].get('value'), ensure_ascii=False)}")
        print(f"fonts: {plan['fonts'].get('family')} (source: {plan['fonts'].get('origin')}); min_size_px={plan['fonts'].get('min_size_px')}")
        print(f"artifact: {out_dir / 'label_plan.json'}")
        for w in plan["warnings"]:
            print(f"WARN: {w}")
        for i in plan["issues"]:
            print(f"ISSUE [{i.get('target')}] {i.get('code')}: {i.get('detail')}")
        for u in plan["uncertainties"]:
            print(f"REVIEW: {u}")
        print("NEXT:")
        for n in plan["next_steps"]:
            print(f"  - {n}")
    return rc


def command_apply_svg(args: argparse.Namespace) -> int:
    if not args.svg or not args.out:
        print("ERROR: apply-svg requires --svg and --out", file=sys.stderr)
        return 2
    svg_path = Path(args.svg)
    out_path = Path(args.out)
    out_dir = Path(args.out_dir) if args.out_dir else out_path.parent
    try:
        plan, plan_path, _case = _load_plan_source(args, out_dir)
    except Exception as exc:
        print(f"ERROR: could not load/build label plan: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    report, rc = apply_labels_to_svg(svg_path, out_path, plan, figure_id=args.figure)
    report["plan"] = posix_path(plan_path) if plan_path else "built in memory from case/spec"
    report_path = Path(args.report) if args.report else out_path.with_name(out_path.name + ".apply_report.json")
    write_json(report_path, report)
    report["report_path"] = posix_path(report_path)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        st = report.get("non_target_structure", {})
        print(f"apply-svg: {report.get('status')} | applied={len(report.get('applied', []))} unresolved={len(report.get('unresolved', []))} non_target_structure_match={st.get('match')} | output={report.get('output')} | report={report_path}")
        for u in report.get("unresolved", []):
            print(f"UNRESOLVED {u.get('target')}: {u.get('code')} {u.get('detail', '')}")
        for w in report.get("warnings", []):
            print(f"WARN: {w}")
        for u in report.get("uncertainties", []):
            print(f"REVIEW: {u}")
        for e in report.get("errors", []):
            print(f"ERROR: {e}")
    return rc


def command_bitmap_plan(args: argparse.Namespace) -> int:
    out_dir = Path(args.out or "/app/output")
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        plan, plan_path, case_path = _load_plan_source(args, out_dir)
    except Exception as exc:
        print(f"ERROR: could not load/build label plan: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    case_dir = Path(plan.get("case_path")).parent if plan.get("case_path") else (case_path.parent if case_path is not None and case_path.is_file() else None)
    resources_path, searched = find_resources_yaml(case_dir, None, args.resources)
    probe = probe_resources(resources_path, searched)
    requested = args.tool
    if not requested and args.spec:
        try:
            sp = load_spec(args.spec)
            st = sp.get("image_tool", sp.get("tool"))
            requested = st.get("name") if isinstance(st, dict) else st
        except Exception:
            pass
    if not requested and plan.get("image_tool"):
        requested = plan["image_tool"]
    bplan = build_bitmap_plan(plan, probe, out_dir, image_path=args.image, figure_id=args.figure, requested_tool=requested)
    bplan["plan_source"] = posix_path(plan_path) if plan_path else "built in memory from case/spec"
    report_path = Path(args.report) if args.report else (out_dir / "bitmap_edit_plan.json")
    write_json(report_path, bplan)
    bplan["report_path"] = posix_path(report_path)
    if args.json:
        print(json.dumps(bplan, ensure_ascii=False, indent=2))
    else:
        print(f"bitmap-plan: {bplan['status']} | requests={len(bplan['requests'])} | tool={bplan.get('tool_choice', {}).get('selected')} | resources={probe.get('path') or 'NOT FOUND'} | report={report_path}")
        for r in bplan["requests"]:
            print(f"  request {r['request_id']}: {r['status']} -> {r['output']} (tool={r['tool']['name'] if r['tool'] else None})")
        for i in bplan.get("issues", []):
            print(f"ISSUE: {i}")
        for w in bplan.get("warnings", []):
            print(f"WARN: {w}")
        for u in bplan.get("uncertainties", []):
            print(f"REVIEW: {u}")
    return 0 if bplan["status"] == "ready" else 3


def command_check_bitmap(args: argparse.Namespace) -> int:
    if not args.image:
        print("ERROR: check-bitmap requires --image", file=sys.stderr)
        return 2
    image_path = Path(args.image)
    out_dir = Path(args.out) if args.out else image_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        plan, plan_path, case_path = _load_plan_source(args, out_dir)
    except Exception as exc:
        print(f"ERROR: could not load/build label plan: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    targets = targets_for_bitmap_image(plan, image_path, figure_id=args.figure)
    if args.figure and plan.get("kind") != "g04_bitmap_edit_plan":
        targets = [t for t in targets if t.get("figure") in (None, args.figure)]
    source_path = Path(args.source) if args.source else None
    if source_path is None:
        # derive from matching figure / request
        if plan.get("kind") == "g04_bitmap_edit_plan":
            for r in plan.get("requests", []):
                if r.get("output_abs") == posix_path(image_path) or (r.get("output") and Path(r["output"]).name == image_path.name):
                    source_path = Path(r["source_image"]) if r.get("source_image") else None
                    break
        else:
            for f in plan.get("figures", []):
                for o in f.get("outputs", []):
                    if Path(o["path"]).name == image_path.name or posix_path(out_abs_path(o["path"], image_path.parent)) == posix_path(image_path):
                        source_path = Path(f["source_resolved"]) if f.get("source_resolved") else None
                        break
                if source_path:
                    break
    case_dir = Path(plan.get("case_path")).parent if plan.get("case_path") else (case_path.parent if case_path is not None and case_path.is_file() else None)
    resources_path, searched = find_resources_yaml(case_dir, None, args.resources)
    probe = probe_resources(resources_path, searched)
    image_tool, _choice = pick_tool(probe, args.tool, prefer="image_edit")
    report = check_bitmap_core(image_path, source_path, targets, plan, probe, out_dir, ocr_enabled=not args.no_ocr, rel=posix_path(image_path), image_tool_declared=bool(image_tool) if (probe.get("image_tools") or args.tool) else None)
    report["kind"] = "g04_bitmap_check"
    report["case_id"] = plan.get("case_id")
    report["plan_source"] = posix_path(plan_path) if plan_path else "built in memory from case/spec"
    report["resources"] = {"resources_yaml": probe.get("path"), "found": probe.get("found"), "image_tools": [t["name"] for t in probe.get("image_tools", [])], "ocr_tools": [t["name"] for t in probe.get("ocr_tools", [])], "missing": probe.get("missing", [])}
    report_path = Path(args.report) if args.report else (out_dir / f"bitmap_check_{slugify(image_path.stem)}.json")
    write_json(report_path, report)
    report["report_path"] = posix_path(report_path)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        ocr = report["checks"].get("ocr", {})
        print(f"check-bitmap: {report['status']} | image={report.get('image', {}).get('format')} {report.get('image', {}).get('width')}x{report.get('image', {}).get('height')} | ocr={ocr.get('status')} | labels={len(report['checks'].get('labels_expected', []))} | report={report_path}")
        for w in report.get("warnings", []):
            print(f"WARN: {w}")
        for u in report.get("uncertainties", []):
            print(f"REVIEW: {u}")
        for e in report.get("errors", []):
            print(f"ERROR: {e}")
    return 2 if report["status"] == "fail" else 3


def command_audit(args: argparse.Namespace) -> int:
    out_dir = Path(args.out or "/app/output")
    out_dir.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []
    uncertainties: list[str] = []
    errors: list[str] = []
    plan_path = out_dir / "label_plan.json"
    plan = None
    if plan_path.is_file():
        try:
            plan = read_json(plan_path)
        except Exception as exc:
            errors.append(f"label_plan.json is unreadable: {type(exc).__name__}: {exc}")
    else:
        errors.append(f"label_plan.json is missing in {out_dir}; run plan first (or pass a case to rebuild a plan is not supported by audit).")
    if plan is None:
        plan = {"case_id": None, "figures": [], "targets": [], "fonts": {}, "language": {}, "canvas": None}
    case_id = plan.get("case_id") or "unknown"
    figures = plan.get("figures", [])
    all_targets = plan.get("targets", [])
    out_to_fig: dict[str, dict[str, Any]] = {}
    required: dict[str, Optional[dict[str, Any]]] = {}
    for f in figures:
        for o in f.get("outputs", []):
            p = out_abs_path(o["path"], out_dir)
            out_to_fig[str(p.resolve())] = f
            if o.get("source") not in (None, "proposed"):
                required[str(p.resolve())] = f
    explicit_declared = bool(required)

    # resources / tools
    case_path = Path(plan.get("case_path")) if plan.get("case_path") else None
    case_dir = case_path.parent if case_path is not None and case_path.is_file() else None
    resources_path, searched = find_resources_yaml(case_dir, None, args.resources)
    probe = probe_resources(resources_path, searched)
    image_tool, _choice = pick_tool(probe, args.tool, prefer="image_edit")
    ocr_info = build_ocr_probe(probe, enabled=not args.no_ocr)

    discovered = discover_output_files(out_dir)
    actual_paths: dict[str, Path] = {str(p.resolve()): p for p in discovered}
    for key in required:
        p = Path(key)
        if p.is_file():
            actual_paths.setdefault(key, p)
    output_checks = []
    for key, fig in required.items():
        p = Path(key)
        ok = p.is_file() and p.stat().st_size > 0
        output_checks.append({"path": posix_path(p), "required": True, "exists": ok, "figure": fig["id"] if fig else None, "source": "declared"})
        if not ok:
            errors.append(f"required output is missing or empty: {key}")
    for key, p in sorted(actual_paths.items()):
        if key not in required:
            output_checks.append({"path": posix_path(p), "required": False, "exists": True, "figure": (out_to_fig.get(key) or {}).get("id"), "source": "discovered"})
    if not explicit_declared and not actual_paths:
        errors.append("no figure output files were found in the output directory; nothing has been generated yet")

    missing_tools: list[str] = []
    file_reports: list[dict[str, Any]] = []
    any_raster = False
    for key, p in sorted(actual_paths.items()):
        try:
            rel = p.relative_to(out_dir).as_posix()
        except ValueError:
            rel = posix_path(p) or str(p)
        fig = out_to_fig.get(key)
        if fig is None:
            for f in figures:
                if Path(str(f.get("source") or "")).stem and p.stem and norm_key(Path(str(f.get("source") or "")).stem) == norm_key(p.stem):
                    fig = f
                    break
        if fig is not None:
            targets = [t for t in all_targets if t.get("figure") in (None, fig["id"])]
        else:
            targets = [t for t in all_targets if t.get("figure") is None]
        if p.suffix.lower() == ".svg":
            rep = audit_svg_output(p, rel, out_dir, fig, targets, plan)
        elif p.suffix.lower() in RASTER_EXTS:
            any_raster = True
            source_p = Path(fig["source_resolved"]) if fig and fig.get("source_resolved") else None
            rep = check_bitmap_core(p, source_p, targets, plan, probe, out_dir, ocr_enabled=not args.no_ocr, rel=rel, image_tool_declared=bool(probe.get("image_tools")))
            rep["kind"] = "g04_bitmap_audit"
        elif p.suffix.lower() in {".pdf", ".eps"}:
            info = image_info(p)
            rep = {"file": rel, "kind": p.suffix.lower().lstrip("."), "status": "needs_review", "errors": [], "warnings": [], "uncertainties": ["vector export content could not be inspected by this script"], "image": info}
            if info.get("format") is None:
                rep["errors"].append("file does not have the expected %PDF / %!PS signature")
                rep["status"] = "fail"
        else:
            continue
        file_reports.append(rep)
        for e in rep.get("errors", []):
            errors.append(f"{rel}: {e}")
        for w in rep.get("warnings", []):
            warnings.append(f"{rel}: {w}")
        for u in rep.get("uncertainties", []):
            uncertainties.append(f"{rel}: {u}")

    if any_raster:
        if not probe.get("image_tools"):
            missing_tools.append("image_generation_or_editing_tool")
            uncertainties.append("raster output(s) exist but no image generation/editing tool is declared in environment/resources.yaml; tool provenance is unverified.")
        if not ocr_info.get("available"):
            missing_tools.append("ocr_tool")
            uncertainties.append("ocr_tool unavailable: " + str(ocr_info.get("reason")))
    # include blocked tools recorded by a bitmap plan, if present
    bplan_path = out_dir / "bitmap_edit_plan.json"
    if bplan_path.is_file():
        try:
            bplan = read_json(bplan_path)
            for r in bplan.get("requests", []):
                if r.get("status") in ("blocked_missing_image_tool", "blocked_tool_not_declared"):
                    if "image_generation_or_editing_tool" not in missing_tools:
                        missing_tools.append("image_generation_or_editing_tool")
        except Exception:
            warnings.append("bitmap_edit_plan.json exists but could not be parsed for tool status.")
    if missing_tools:
        uncertainties.append("missing runtime tool(s) recorded: " + ", ".join(missing_tools) + ". No output requiring them was fabricated; missing required outputs are reported above.")

    status = "fail" if errors else ("needs_review" if (warnings or uncertainties or any(r["status"] == "needs_review" for r in file_reports)) else "pass")
    report = {
        "schema_version": SCHEMA_VERSION,
        "kind": "g04_label_audit",
        "case_id": case_id,
        "status": status,
        "generated_by": "fix_labels.py audit (deterministic checks; OCR only if a real local OCR tool exists; no vision model called)",
        "output_dir": posix_path(out_dir),
        "plan_source": posix_path(plan_path),
        "expected_outputs": output_checks,
        "files": file_reports,
        "resource_probe": {
            "resources_yaml": probe.get("path"), "found": probe.get("found"),
            "image_tools": [t["name"] for t in probe.get("image_tools", [])],
            "ocr_tools": [t["name"] for t in probe.get("ocr_tools", [])],
            "ocr_probe": ocr_info,
            "missing": probe.get("missing", []),
        },
        "missing_tools": missing_tools,
        "warnings": dedupe(warnings),
        "uncertainties": dedupe(uncertainties),
        "errors": dedupe(errors),
        "next_steps": [
            "Resolve every ERROR before claiming a pass; do not edit audit JSON or label_plan.json to hide a mismatch.",
            "For needs_review items (layout estimates, raster visual content, OCR auxiliary, missing OCR), inspect the actual output image and record what was checked and what remains unverified in /app/output/result.json.",
            "Ensure /app/output/result.json satisfies the case output_contract, then run verify_contract.py.",
        ],
    }
    report_path = Path(args.report) if args.report else (out_dir / "label_audit.json")
    write_json(report_path, report)
    report["report_path"] = posix_path(report_path)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"audit: {status} | expected={len(required)} actual={len(actual_paths)} errors={len(report['errors'])} warnings={len(report['warnings'])} uncertainties={len(report['uncertainties'])}")
        for e in report["errors"]:
            print(f"ERROR: {e}")
        for w in report["warnings"]:
            print(f"WARN: {w}")
        for u in report["uncertainties"]:
            print(f"REVIEW: {u}")
        print(f"report: {report_path}")
    return 0 if status == "pass" else (3 if status == "needs_review" else 2)


# ---------------------------------------------------------------------------
# Self-test (synthetic fixture only; never a formal case answer)
# ---------------------------------------------------------------------------

def self_test() -> int:
    import base64
    import contextlib

    root = _selftest_dir()
    try:
        # ---- codepoint / wrap unit checks --------------------------------
        d = codepoint_diff("CO₂ production", "CO2 production")
        assert d is not None and d["index"] == 2 and d["expected"]["cp"] == "U+2082" and d["actual"]["cp"] == "U+0032", d
        assert not check_lines_against_expected("CO₂ production", ["CO2 production"])["content_codepoint_exact"]
        assert not check_lines_against_expected("5 µm", ["5 μm"])["content_codepoint_exact"]
        assert check_lines_against_expected("Mitochondria", ["Mitochondria"])["content_codepoint_exact"]
        chk = check_lines_against_expected("Mitochondria", ["Mitochondria"])
        assert chk["visible_exact"] is True
        w = wrap_paragraphs("ROS level (arbitrary units)", 16, 160)
        assert w["reconstruct_exact"] and len(w["lines"]) >= 2 and not w["overflow"], w
        joined = "".join(w["lines"])
        assert "".join(w["lines"]) != "ROS level (arbitrary units)"  # a space is consumed at the Latin break
        recon = w["lines"][0]
        for join, line in zip(w["joins"], w["lines"][1:]):
            recon += join + line
        assert recon == "ROS level (arbitrary units)"
        chk_wrap = check_lines_against_expected("ROS level (arbitrary units)", w["lines"])
        assert chk_wrap["content_codepoint_exact"] and chk_wrap["layout_breaks_only"] and not chk_wrap["visible_exact"]
        assert not check_lines_against_expected("ROS level (arbitrary units)", ["ROS level", "units)"])["content_codepoint_exact"]

        # ---- never translate / never guess order --------------------------
        defaults_bi = {"language": {"code": "bilingual", "order": None, "raw": None, "source": None}, "order": {"value": None, "source": None}, "separator": {"value": None, "source": None}}
        r = resolve_target_text({"old_text": "x", "zh": "线粒体", "en": "Mitochondria"}, defaults_bi)
        assert r["status"] == "unresolved" and r["status_code"] == "bilingual_order_unstated", r["status_code"]
        defaults_zh = {"language": {"code": "zh", "order": None, "raw": None, "source": None}, "order": {"value": None, "source": None}, "separator": {"value": None, "source": None}}
        r2 = resolve_target_text({"old_text": "x", "en": "Mitochondria"}, defaults_zh)
        assert r2["status"] == "unresolved" and r2["status_code"] == "missing_language_text", r2["status_code"]
        defaults_en = {"language": {"code": "en", "order": None, "raw": None, "source": None}, "order": {"value": None, "source": None}, "separator": {"value": None, "source": None}}
        r3 = resolve_target_text({"old_text": "x", "new_literal": "Mitochondria"}, defaults_en)
        assert r3["status"] == "resolved" and r3["expected_text"] == "Mitochondria"
        assert normalize_language("中英双语")["code"] == "bilingual" and normalize_language("中英双语")["order"] == "zh-en"
        assert normalize_language("英汉双语")["order"] == "en-zh"
        assert normalize_order("zh-first") == "zh-en" and normalize_order("en_zh") == "en-zh"
        assert normalize_language("English")["code"] == "en" and normalize_language("中文")["code"] == "zh"

        # ---- fixture: SVG + case -----------------------------------------
        inp = root / "input"
        out = root / "output"
        inp.mkdir(parents=True)
        out.mkdir(parents=True)
        svg_text = '''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 420" width="600" height="420">
  <rect id="shape1" x="20" y="20" width="200" height="100" fill="#1f4e79"/>
  <circle id="shape2" cx="400" cy="80" r="30" fill="#c55a11"/>
  <line id="leader" x1="200" y1="70" x2="300" y2="70" stroke="#333333" stroke-width="2"/>
  <text id="label-mito" x="300" y="58" font-family="DejaVu Sans" font-size="16" text-anchor="middle">Mitochondira</text>
  <text id="label-ros" x="300" y="140" font-family="DejaVu Sans" font-size="16" text-anchor="middle">ROS level (a.u.)</text>
  <text id="label-co2" x="300" y="260" font-family="DejaVu Sans" font-size="16" text-anchor="middle">CO2 production</text>
  <text id="keep-1" x="40" y="360" font-family="DejaVu Sans" font-size="12">Figure 1. Synthetic control</text>
  <circle id="node" cx="100" cy="300" r="10" fill="#000000"/>
</svg>
'''
        (inp / "fig.svg").write_text(svg_text, encoding="utf-8", newline="\n")
        (inp / "task.md").write_text("请输出中英双语版本：中文在前、英文在后；修正错字和科学符号，标签字号不得小于 10 pt；不要翻译或删减限定语。\n", encoding="utf-8", newline="\n")
        case = {
            "case_id": "synthetic-g04-selftest",
            "target_language": "bilingual",
            "bilingual_order": "zh-en",
            "labels": [
                {"id": "lbl_mito", "old_text": "Mitochondira", "zh": "线粒体", "en": "Mitochondria", "target_ids": ["label-mito"]},
                {"id": "lbl_co2", "old_text": "CO2 production", "zh": "CO₂生成量", "en": "CO₂ production", "target_ids": ["label-co2"]},
                {"id": "lbl_ros", "old_text": "ROS level (a.u.)", "new_text": "ROS level (arbitrary units)", "language": "en", "target_ids": ["label-ros"], "max_width_px": 160, "box": [200, 120, 200, 70]},
            ],
            "figures": [{"id": "fig1", "source": "fig.svg", "outputs": ["fig_fixed.svg"]}],
            "outputs": ["fig_fixed.svg"],
            "fonts": {"font_family": "Arial"},
        }
        (inp / "case.json").write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8", newline="\n")

        # 1) plan
        p_args = build_parser().parse_args(["plan", "--case", str(inp / "case.json"), "--task", str(inp / "task.md"), "--out", str(out)])
        with contextlib.redirect_stdout(io.StringIO()):
            prc = command_plan(p_args)
        assert prc == 0, prc
        plan = read_json(out / "label_plan.json")
        assert plan["status"] == "ready", (plan["status"], plan["issues"])
        assert plan["language"]["language"]["code"] == "bilingual" and plan["language"]["order"]["value"] == "zh-en", plan["language"]
        assert plan["fonts"]["family"] == "Arial" and abs(plan["fonts"]["min_size_px"] - 40.0 / 3.0) < 1e-6, plan["fonts"]
        by_id = {t["id"]: t for t in plan["targets"]}
        assert len(by_id) == 3, list(by_id)
        assert by_id["lbl_mito"]["expected_text"] == "线粒体\nMitochondria", by_id["lbl_mito"]["expected_text"]
        assert by_id["lbl_co2"]["expected_text"] == "CO₂生成量\nCO₂ production", by_id["lbl_co2"]["expected_text"]
        assert by_id["lbl_ros"]["expected_text"] == "ROS level (arbitrary units)", by_id["lbl_ros"]["expected_text"]
        assert by_id["lbl_ros"]["resolved_language_code"] == "en"
        assert by_id["lbl_co2"]["resolved_language_code"] == "bilingual" and by_id["lbl_co2"]["order"] == "zh-en"
        # codepoint table is the literal Python codepoints of the exact expected text
        for t in plan["targets"]:
            assert [c["cp"] for c in t["expected_codepoints"]] == [f"U+{ord(c):04X}" for c in t["expected_text"]]
        # input given "CO2" must not silently appear as the expected text for the corrected label
        assert "CO2" not in by_id["lbl_co2"]["expected_text"]

        # 2) apply-svg
        rep, arc = apply_labels_to_svg(inp / "fig.svg", out / "fig_fixed.svg", plan)
        write_json(out / "fig_fixed.svg.apply_report.json", rep)
        assert arc == 0 and rep["status"] == "pass", (arc, rep["status"], rep["errors"], rep["warnings"], rep["uncertainties"])
        assert rep["non_target_structure"]["match"] is True, rep["non_target_structure"]
        assert len(rep["applied"]) == 3 and not rep["unresolved"]
        applied = {a["target_id"]: a for a in rep["applied"]}
        for a in rep["applied"]:
            assert a["content_codepoint_exact"] is True, a
            assert a["actual_lines"] == [x for x in a["actual_lines"]]
        assert applied["lbl_ros"]["auto_wrapped"] is True and applied["lbl_ros"]["line_count"] >= 2
        assert applied["lbl_ros"]["within_bounds_estimate"] is True and applied["lbl_ros"]["overflow_estimate"] is False
        assert applied["lbl_co2"]["actual_lines"] == ["CO₂生成量", "CO₂ production"]
        # source untouched
        assert (inp / "fig.svg").read_text(encoding="utf-8") == svg_text
        # output checks
        new_root, _ = parse_svg(out / "fig_fixed.svg")
        parents = build_parents(new_root)
        id_map = {el.get("id"): el for el in new_root.iter() if el.get("id")}
        assert visible_text_lines(id_map["label-mito"]) == ["线粒体", "Mitochondria"]
        assert visible_text_lines(id_map["label-co2"]) == ["CO₂生成量", "CO₂ production"]
        ros_lines = visible_text_lines(id_map["label-ros"])
        chk_ros = check_lines_against_expected("ROS level (arbitrary units)", ros_lines)
        assert chk_ros["content_codepoint_exact"] and chk_ros["layout_breaks_only"], chk_ros
        assert visible_text_lines(id_map["keep-1"]) == ["Figure 1. Synthetic control"]
        assert id_map["keep-1"].get("font-family") == "DejaVu Sans"  # non-target kept
        assert "Arial" in (id_map["label-mito"].get("font-family") or "")
        assert id_map["shape1"].get("x") == "20" and id_map["shape1"].get("fill") == "#1f4e79"
        assert id_map["label-mito"].get("text-anchor") == "middle"

        # 3) audit clean
        a_args = build_parser().parse_args(["audit", "--case", str(inp / "case.json"), "--out", str(out)])
        with contextlib.redirect_stdout(io.StringIO()):
            ac = command_audit(a_args)
        assert ac == 0, (ac, (out / "label_audit.json").read_text(encoding="utf-8")[:1200])
        arep = read_json(out / "label_audit.json")
        assert arep["status"] == "pass", (arep["status"], arep["errors"], arep["warnings"], arep["uncertainties"])
        frep = arep["files"][0]
        assert frep["checks"]["non_target_structure"]["match"] is True
        assert all(l["all_content_exact"] for l in frep["checks"]["labels"])
        assert frep["checks"]["overlaps"] == []
        assert frep["checks"]["old_text_remaining"] == []

        # 4) tamper: geometry
        tampered = root / "tampered"
        shutil.copytree(out, tampered)
        t_text = (tampered / "fig_fixed.svg").read_text(encoding="utf-8").replace('x="20" y="20"', 'x="21" y="20"', 1)
        (tampered / "fig_fixed.svg").write_text(t_text, encoding="utf-8", newline="\n")
        trep = audit_svg_output(tampered / "fig_fixed.svg", "fig_fixed.svg", tampered, plan["figures"][0], plan["targets"], plan)
        assert trep["status"] == "fail" and any("non-target structure differs" in e for e in trep["errors"]), trep["errors"]
        # 5) tamper: label typo + look-alike digit for subscript
        t_text2 = (out / "fig_fixed.svg").read_text(encoding="utf-8").replace("Mitochondria", "Mitochondira", 1)
        (tampered / "fig_fixed.svg").write_text(t_text2, encoding="utf-8", newline="\n")
        trep2 = audit_svg_output(tampered / "fig_fixed.svg", "fig_fixed.svg", tampered, plan["figures"][0], plan["targets"], plan)
        assert trep2["status"] == "fail" and any("not codepoint-exact" in e for e in trep2["errors"]), trep2["errors"]
        t_text3 = (out / "fig_fixed.svg").read_text(encoding="utf-8").replace("CO₂生成量", "CO2生成量", 1)
        (tampered / "fig_fixed.svg").write_text(t_text3, encoding="utf-8", newline="\n")
        trep3 = audit_svg_output(tampered / "fig_fixed.svg", "fig_fixed.svg", tampered, plan["figures"][0], plan["targets"], plan)
        assert trep3["status"] == "fail" and any("not codepoint-exact" in e for e in trep3["errors"]), trep3["errors"]
        lbl = next(l for l in trep3["checks"]["labels"] if l["target_id"] == "lbl_co2")
        diff = next(c["first_diff"] for c in lbl["checks"] if c.get("first_diff"))
        assert diff["expected"]["cp"] == "U+2082" and diff["actual"]["cp"] == "U+0032", diff
        # 6) missing output
        empty = root / "empty_out"
        empty.mkdir()
        shutil.copyfile(out / "label_plan.json", empty / "label_plan.json")
        e_args = build_parser().parse_args(["audit", "--case", str(inp / "case.json"), "--out", str(empty)])
        with contextlib.redirect_stdout(io.StringIO()):
            erc = command_audit(e_args)
        assert erc == 2, erc
        erep = read_json(empty / "label_audit.json")
        assert any("missing or empty" in e for e in erep["errors"]), erep["errors"]

        # ---- bitmap branch (no resources.yaml => blocked, OCR absent/unverified) ----
        binp = root / "bitmap_input"
        bout = root / "bitmap_out"
        binp.mkdir(parents=True)
        bout.mkdir(parents=True)
        png_bytes = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
        (binp / "orig.png").write_bytes(png_bytes)
        case2 = {
            "case_id": "synthetic-g04-bitmap",
            "target_language": "en",
            "labels": [{"id": "lbl1", "old_text": "Old label", "new_text": "New label", "figure": "figR"}],
            "figures": [{"id": "figR", "source": "orig.png", "outputs": ["orig_fixed.png"]}],
            "outputs": ["orig_fixed.png"],
        }
        (binp / "case.json").write_text(json.dumps(case2, ensure_ascii=False), encoding="utf-8", newline="\n")
        p2 = build_parser().parse_args(["plan", "--case", str(binp / "case.json"), "--out", str(bout)])
        with contextlib.redirect_stdout(io.StringIO()):
            rc_p2 = command_plan(p2)
        assert rc_p2 == 0, rc_p2
        b2 = build_parser().parse_args(["bitmap-plan", "--case", str(binp / "case.json"), "--out", str(bout)])
        with contextlib.redirect_stdout(io.StringIO()):
            rc_bp = command_bitmap_plan(b2)
        assert rc_bp == 3, rc_bp
        bplan = read_json(bout / "bitmap_edit_plan.json")
        assert bplan["status"] == "blocked_missing_tool", bplan["status"]
        req = bplan["requests"][0]
        assert req["status"] == "blocked_missing_image_tool" and req["tool"] is None, req["status"]
        assert json.dumps("Old label", ensure_ascii=False) in req["prompt"] and json.dumps("New label", ensure_ascii=False) in req["prompt"]
        assert "replace ONLY the text labels" in req["prompt"] or "ONLY the text labels" in req["prompt"]
        assert not (bout / "orig_fixed.png").exists()  # no fabricated image
        # simulate an output file to exercise check-bitmap (it is only a 1x1 PNG fixture, not a real edit)
        (bout / "orig_fixed.png").write_bytes(png_bytes)
        c2 = build_parser().parse_args(["check-bitmap", "--image", str(bout / "orig_fixed.png"), "--source", str(binp / "orig.png"), "--plan", str(bout / "bitmap_edit_plan.json"), "--out", str(bout), "--json"])
        with contextlib.redirect_stdout(io.StringIO()):
            rc_cb = command_check_bitmap(c2)
        assert rc_cb == 3, rc_cb  # valid file but bitmap visual check never auto-passes
        crep = read_json(bout / "bitmap_check_orig_fixed.json")
        assert crep["status"] == "needs_review" and not crep["errors"], crep
        ocr = crep["checks"]["ocr"]
        assert ocr["status"] in ("unavailable", "declared_not_invocable", "performed", "failed", "skipped"), ocr["status"]
        if ocr["status"] in ("unavailable", "declared_not_invocable", "skipped"):
            assert crep["checks"].get("label_match") == "unverified"
        # audit of bitmap out: needs_review and missing tools recorded (no image tool declared)
        a2 = build_parser().parse_args(["audit", "--case", str(binp / "case.json"), "--out", str(bout)])
        with contextlib.redirect_stdout(io.StringIO()):
            rc_a2 = command_audit(a2)
        assert rc_a2 == 3, rc_a2
        arep2 = read_json(bout / "label_audit.json")
        assert arep2["status"] == "needs_review", (arep2["status"], arep2["errors"])
        assert "image_generation_or_editing_tool" in arep2["missing_tools"], arep2["missing_tools"]
        assert "ocr_tool" in arep2["missing_tools"], arep2["missing_tools"]
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print("fix_labels self-test: PASS (codepoint diff incl. U+2082/U+00B5 vs U+03BC, wrap reconstruction, no-translation/no-order-guess, plan->apply->audit, structure/label tamper, missing output, bitmap blocked + OCR-honest check)")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fix_labels.py",
        description="G04 label correction + bilingual typesetting: plan, apply-svg, bitmap-plan, check-bitmap, audit.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  fix_labels.py plan --case /input/case.json --task /input/task.md --out /app/output\n"
            "  fix_labels.py apply-svg --svg /input/fig.svg --out /app/output/fig_fixed.svg --plan /app/output/label_plan.json\n"
            "  fix_labels.py bitmap-plan --case /input/case.json --task /input/task.md --out /app/output\n"
            "  fix_labels.py check-bitmap --image /app/output/orig_fixed.png --source /input/orig.png --plan /app/output/bitmap_edit_plan.json --json\n"
            "  fix_labels.py audit --case /input/case.json --out /app/output --json\n"
            "Exit codes: 0 pass/ready, 3 needs review/mapping/missing tool, 2 failure.\n"
        ),
    )
    parser.add_argument("command", nargs="?", choices=["plan", "apply-svg", "bitmap-plan", "check-bitmap", "audit"], help="plan | apply-svg | bitmap-plan | check-bitmap | audit")
    parser.add_argument("--case", default="/input/case.json", help="path to /input/case.json (default: /input/case.json)")
    parser.add_argument("--task", default=None, help="path to task.md (default: task.md next to the case)")
    parser.add_argument("--spec", default=None, help="optional JSON spec written by the agent from explicit input (labels/language/order/fonts/figures overrides)")
    parser.add_argument("--input-root", default=None, help="input directory used for file discovery (default: directory of --case)")
    parser.add_argument("--resources", default=None, help="explicit path to environment/resources.yaml (default: search runtime paths)")
    parser.add_argument("--out", default=None, help="output directory for plan/bitmap/audit/check-bitmap reports (default: /app/output); output SVG for apply-svg")
    parser.add_argument("--plan", default=None, help="path to label_plan.json or bitmap_edit_plan.json (default: <out>/label_plan.json for apply-svg/audit)")
    parser.add_argument("--figure", default=None, help="figure id to select targets/requests for")
    parser.add_argument("--image", default=None, help="bitmap-plan: raster source image; check-bitmap: raster output image to check")
    parser.add_argument("--source", default=None, help="check-bitmap: original source image for the dimension comparison")
    parser.add_argument("--svg", default=None, help="apply-svg: source editable SVG path")
    parser.add_argument("--out-dir", default=None, help="apply-svg: output root for plan lookup (default: directory of --out)")
    parser.add_argument("--report", default=None, help="path for the JSON report (default: next to the output)")
    parser.add_argument("--tool", default=None, help="request a specific image tool name; accepted only if declared in environment/resources.yaml")
    parser.add_argument("--no-ocr", action="store_true", help="do not run OCR in check-bitmap/audit (label match stays unverified)")
    parser.add_argument("--json", action="store_true", help="print the machine-readable report to stdout")
    parser.add_argument("--self-test", action="store_true", help="run the built-in synthetic self-test and exit")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    # Non-UTF-8 Windows consoles (e.g. GBK) must not crash on Chinese labels or U+2082/U+00B5.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        return self_test()
    if not args.command:
        parser.print_help()
        return 2
    if args.command == "plan":
        return command_plan(args)
    if args.command == "apply-svg":
        if not args.svg or not args.out:
            parser.error("apply-svg requires --svg and --out")
        return command_apply_svg(args)
    if args.command == "bitmap-plan":
        return command_bitmap_plan(args)
    if args.command == "check-bitmap":
        if not args.image:
            parser.error("check-bitmap requires --image")
        return command_check_bitmap(args)
    if args.command == "audit":
        return command_audit(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())


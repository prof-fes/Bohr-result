#!/usr/bin/env python3
"""G01 series-figure asset/style unification tool (standard library only).

Commands (positional):
  plan       Read /input/case.json + task.md + runtime resources, extract and
             validate objects -> assets -> figures -> style rules, and write
             style_config.json, asset_map.json, image_plan.json, plan_report.json.
  apply-svg  Apply the resolved style (font, palette, strokes, icon references)
             to an editable SVG and prove non-target structure is unchanged.
  audit      Audit the actual output files in --out: structure, style, icon
             references, object/node/orientation checks; record missing tools
             and every item that could not be verified deterministically.

Exit codes: 0 = pass/ready, 3 = needs review / mapping / missing tool,
2 = hard failure.  Nothing here invents scientific objects, assets, figures,
tool availability, image results or visual checks.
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
import sys
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter, OrderedDict
from pathlib import Path
from typing import Any, Iterable, Optional

SCHEMA_VERSION = "1.0"
SCRIPT_VERSION = "1.0.0"

FIGURE_EXTS = {".svg", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".pdf", ".eps", ".gif"}
RASTER_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".gif"}
IMAGE_EXTS = FIGURE_EXTS
NON_FIGURE_OUTPUT_EXTS = {".json", ".yaml", ".yml", ".txt", ".md", ".csv", ".tsv", ".toml"}

DEFAULT_FONT = "Arial"
DEFAULT_FALLBACKS = ["DejaVu Sans", "Liberation Sans", "Noto Sans", "sans-serif"]
DEFAULT_PALETTE = [
    {"name": "okabe_blue", "hex": "#0072b2"},
    {"name": "okabe_vermillion", "hex": "#d55e00"},
    {"name": "okabe_green", "hex": "#009e73"},
    {"name": "okabe_purple", "hex": "#cc79a7"},
    {"name": "okabe_orange", "hex": "#e69f00"},
    {"name": "okabe_sky", "hex": "#56b4e9"},
    {"name": "okabe_yellow", "hex": "#f0e442"},
]
DEFAULT_STROKE_WIDTH = 1.5
DEFAULT_BACKGROUND = "#ffffff"
DEFAULT_TEXT = "#1a1a1a"

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
XLINK_HREF = "{%s}href" % XLINK_NS

# Style properties that apply-svg is allowed to rewrite.  Every other attribute
# and style declaration is part of the non-target structure and must survive.
STYLE_PROPS_TO_IGNORE = {
    "fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin",
    "font-family", "font-size", "color", "stop-color",
}
REF_ATTRS_TO_IGNORE = {"href", "data-asset"}

# CSS colour names we are willing to parse deterministically (unknown names are
# preserved and reported as unparsed, never silently guessed).
NAMED_COLORS = {
    "black": "#000000", "white": "#ffffff", "red": "#ff0000", "green": "#008000",
    "blue": "#0000ff", "yellow": "#ffff00", "gray": "#808080", "grey": "#808080",
    "orange": "#ffa500", "purple": "#800080", "brown": "#a52a2a", "pink": "#ffc0cb",
    "cyan": "#00ffff", "magenta": "#ff00ff", "silver": "#c0c0c0", "navy": "#000080",
    "teal": "#008080", "olive": "#808000", "maroon": "#800000", "lime": "#00ff00",
    "aqua": "#00ffff", "fuchsia": "#ff00ff", "darkgray": "#a9a9a9", "lightgray": "#d3d3d3",
    "lightgrey": "#d3d3d3", "darkgrey": "#a9a9a9", "darkblue": "#00008b",
    "darkgreen": "#006400", "darkred": "#8b0000", "lightblue": "#add8e6",
}

KNOWN_FONTS = [
    "Arial Unicode MS", "Times New Roman", "Noto Sans SC", "Noto Serif SC",
    "Source Han Sans", "Source Han Serif", "Microsoft YaHei", "PingFang SC",
    "Hiragino Sans GB", "WenQuanYi Micro Hei", "WenQuanYi Zen Hei", "SimHei",
    "SimSun", "Songti SC", "STHeiti", "STSong", "DejaVu Sans", "DejaVu Serif",
    "Liberation Sans", "Liberation Serif", "Liberation Mono", "Noto Sans",
    "Noto Serif", "Helvetica Neue", "Helvetica", "Arial", "Calibri", "Cambria",
    "Georgia", "Verdana", "Tahoma", "Trebuchet MS", "Roboto", "Inter", "Lato",
    "Open Sans", "Source Sans Pro", "Fira Sans", "IBM Plex Sans", "Segoe UI",
    "Menlo", "Consolas", "Courier New", "sans-serif", "serif", "monospace",
]
KNOWN_FONTS_SORTED = sorted(KNOWN_FONTS, key=len, reverse=True)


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


def as_int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, list):
        return len(value)
    if isinstance(value, str):
        m = re.search(r"\d+", value)
        if m:
            return int(m.group(0))
    return None


def truncate(text: str, limit: int = 240) -> str:
    text = str(text)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def shell_quote(value: str) -> str:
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
# Colour helpers
# ---------------------------------------------------------------------------

def normalize_hex(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip().lower()
    if not s:
        return None
    if s in NAMED_COLORS:
        return NAMED_COLORS[s]
    m = re.fullmatch(r"#([0-9a-f]{6})", s)
    if m:
        return "#" + m.group(1)
    m = re.fullmatch(r"#([0-9a-f]{3})", s)
    if m:
        return "#" + "".join(ch * 2 for ch in m.group(1))
    m = re.fullmatch(r"rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)", s)
    if m:
        vals = [int(x) for x in m.groups()]
        if all(0 <= v <= 255 for v in vals):
            return "#" + "".join(f"{v:02x}" for v in vals)
    return None


def hex_to_rgb(color: str) -> tuple[int, int, int]:
    h = normalize_hex(color) or "#000000"
    return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)


def rgb_distance(a: str, b: str) -> float:
    ra, ga, ba = hex_to_rgb(a)
    rb, gb, bb = hex_to_rgb(b)
    return ((ra - rb) ** 2 + (ga - gb) ** 2 + (ba - bb) ** 2) ** 0.5


def is_neutral_color(color: str) -> bool:
    r, g, b = hex_to_rgb(color)
    return max(r, g, b) - min(r, g, b) <= 14


def extract_hexes(text: Any) -> list[str]:
    out = []
    for m in re.finditer(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b", str(text)):
        h = normalize_hex(m.group(0))
        if h and h not in out:
            out.append(h)
    return out


def parse_color(value: Any) -> Optional[str]:
    """Parse a concrete colour token; return lower-case #rrggbb or None."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    if s.startswith("url(") or s.lower() in {
        "none", "transparent", "currentcolor", "inherit", "initial", "unset", "context-fill", "context-stroke",
    }:
        return None
    # Strip !important in CSS declarations.
    s = re.sub(r"\s*!important\s*$", "", s, flags=re.I).strip()
    return normalize_hex(s)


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
        elif re.search(r"[\s]", name):
            parts.append("'%s'" % name.replace("'", ""))
        else:
            parts.append(name)
    # Preserve order, drop duplicates case-insensitively.
    seen = set()
    out = []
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
    text = value.strip()
    if not text:
        return []
    parts = re.split(r"[,;/、|]+", text)
    return [_yaml_unquote(p.strip()) for p in parts if p.strip()]


# ---------------------------------------------------------------------------
# SVG helpers: parse, serialise, style/colour collection, invariants
# ---------------------------------------------------------------------------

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


def effective_object(el: ET.Element, parents: dict[int, Optional[ET.Element]]) -> Optional[str]:
    cur: Optional[ET.Element] = el
    while cur is not None:
        val = cur.get("data-object")
        if val:
            return str(val)
        cur = parents.get(id(cur))
    return None


def effective_attr(el: ET.Element, parents: dict[int, Optional[ET.Element]], name: str) -> Optional[str]:
    cur: Optional[ET.Element] = el
    while cur is not None:
        if name in cur.attrib:
            return cur.attrib[name]
        st = style_map(cur.get("style", ""))
        if name in st:
            return st[name]
        cur = parents.get(id(cur))
    return None


def visible_text_lines(el: ET.Element) -> list[str]:
    """Visible label lines of a <text> element (tspans = separate lines)."""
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


def collect_svg_colors(root: ET.Element) -> Counter:
    """Count concrete colour usage in presentation attributes, inline styles and <style>."""
    counter: Counter = Counter()

    def add(value: Any) -> None:
        h = parse_color(value)
        if h:
            counter[h] += 1

    for el in root.iter():
        tag = local_name(el.tag)
        for prop in ("fill", "stroke", "stop-color", "color"):
            if prop in el.attrib:
                add(el.attrib[prop])
        st = el.get("style", "")
        if st:
            for k, v in style_declarations(st):
                if k in ("fill", "stroke", "stop-color", "color"):
                    add(v)
        if tag == "style" and el.text:
            for _sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", el.text):
                for k, v in style_declarations(body):
                    if k in ("fill", "stroke", "stop-color", "color"):
                        add(v)
                fm = re.search(r"font-family\s*:\s*([^;{}]+)", body, flags=re.I)
                _ = fm  # fonts are handled in style audit, not colour counts
    return counter


def _canonical_nonstyle_decls(style_text: str) -> list[tuple[str, str]]:
    kept = []
    for k, v in style_declarations(style_text):
        if k in STYLE_PROPS_TO_IGNORE:
            continue
        kept.append((k, re.sub(r"\s+", " ", v.strip())))
    return sorted(kept)


def _semantic_node(el: ET.Element) -> bool:
    if el.get("data-node") is not None and str(el.get("data-node")).lower() not in ("false", "0", "no"):
        return True
    role = (el.get("data-role") or "").strip().lower()
    if role in {"node", "atom", "cell", "unit", "molecule", "vertex", "monomer"}:
        return True
    classes = (el.get("class") or "").split()
    return any(c.lower() in {"node", "semantic-node", "object-node"} for c in classes)


def svg_records(root: ET.Element) -> list[dict[str, Any]]:
    """Records of everything that is not an allow-listed style/reference change."""
    records: list[dict[str, Any]] = []

    def walk(el: ET.Element, path: str) -> None:
        tag = local_name(el.tag)
        attrs: list[list[str]] = []
        for k, v in sorted(el.attrib.items()):
            lk = local_name(k)
            if lk in REF_ATTRS_TO_IGNORE:
                continue
            if lk == "style":
                non = _canonical_nonstyle_decls(v)
                if non:
                    attrs.append(["style", json.dumps(non, ensure_ascii=False)])
                continue
            if lk in STYLE_PROPS_TO_IGNORE:
                continue
            attrs.append([k, re.sub(r"\s+", " ", str(v).strip())])
        if tag == "style":
            own_text = "<style-content-ignored>"
        elif tag in ("text", "tspan", "textPath", "title", "desc"):
            own_text = None  # text content is checked separately for <text>; title/desc handled below
            if tag in ("title", "desc"):
                own_text = "".join(el.itertext())
        elif tag == "#comment":
            own_text = el.text or ""
        else:
            own_text = el.text.strip() if el.text and el.text.strip() else None
        records.append({"path": path, "tag": tag, "attrs": attrs, "text": own_text})
        for i, child in enumerate(list(el)):
            walk(child, path + "/" + str(i))

    walk(root, "0")
    return records


def svg_snapshot(root: ET.Element) -> dict[str, Any]:
    """Structural invariants independent of allow-listed style/reference attributes."""
    records = svg_records(root)
    rec_json = json.dumps(records, ensure_ascii=False, separators=(",", ":"))
    tag_counts: Counter = Counter()
    text_lines: list[dict[str, Any]] = []
    semantic_nodes = 0
    node_marker_counts = {"data-node": 0, "role_node": 0, "class_node": 0}
    object_node_counts: dict[str, int] = {}
    object_markers: list[str] = []
    orientation_markers: dict[str, str] = {}
    node_counts = {
        "elements": 0, "shapes": 0, "paths": 0, "path_commands": 0, "polygon_vertices": 0,
        "circles": 0, "rects": 0, "ellipses": 0, "lines": 0, "images": 0, "uses": 0,
    }
    root_attrs: dict[str, str] = {}

    def walk(el: ET.Element, path: str, inherited_obj: Optional[str]) -> None:
        nonlocal semantic_nodes
        tag = local_name(el.tag)
        tag_counts[tag] += 1
        node_counts["elements"] += 1
        obj = el.get("data-object") or inherited_obj
        if el.get("data-object") and el.get("data-object") not in object_markers:
            object_markers.append(str(el.get("data-object")))
        orient = el.get("data-orientation")
        if orient:
            key = el.get("data-object") or el.get("id") or ("__canvas__" if el is root else "__unassigned__")
            orientation_markers[str(key)] = str(orient)
        if el is root:
            for k in ("viewBox", "width", "height", "data-orientation"):
                if k in el.attrib:
                    root_attrs[k] = el.attrib[k]
        if tag in ("rect", "circle", "ellipse", "line", "polyline", "polygon", "path", "image", "use"):
            node_counts["shapes"] += 1
        if tag == "rect":
            node_counts["rects"] += 1
        elif tag == "circle":
            node_counts["circles"] += 1
        elif tag == "ellipse":
            node_counts["ellipses"] += 1
        elif tag == "line":
            node_counts["lines"] += 1
        elif tag == "image":
            node_counts["images"] += 1
        elif tag == "use":
            node_counts["uses"] += 1
        elif tag == "path":
            node_counts["paths"] += 1
            d = el.get("d") or ""
            node_counts["path_commands"] += len(re.findall(r"[A-Za-z]", d))
        elif tag in ("polygon", "polyline"):
            pts = re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", el.get("points") or "")
            node_counts["polygon_vertices"] += len(pts) // 2
        if _semantic_node(el):
            semantic_nodes += 1
            if el.get("data-node") is not None:
                node_marker_counts["data-node"] += 1
            role = (el.get("data-role") or "").strip().lower()
            if role in {"node", "atom", "cell", "unit", "molecule", "vertex", "monomer"}:
                node_marker_counts["role_node"] += 1
            classes = (el.get("class") or "").split()
            if any(c.lower() in {"node", "semantic-node", "object-node"} for c in classes):
                node_marker_counts["class_node"] += 1
            if obj:
                object_node_counts[obj] = object_node_counts.get(obj, 0) + 1
        if tag == "text":
            lines = visible_text_lines(el)
            text_lines.append({"path": path, "id": el.get("id"), "lines": lines, "text": "\n".join(lines)})
        for i, child in enumerate(list(el)):
            walk(child, path + "/" + str(i), obj)

    walk(root, "0", None)
    text_hash = sha256_bytes(json.dumps(text_lines, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    return {
        "records_count": len(records),
        "records_hash": sha256_bytes(rec_json.encode("utf-8")),
        "element_count": node_counts["elements"],
        "tag_counts": dict(sorted(tag_counts.items())),
        "text_lines": text_lines,
        "text_hash": text_hash,
        "semantic_nodes": semantic_nodes,
        "node_marker_counts": node_marker_counts,
        "object_node_counts": dict(sorted(object_node_counts.items())),
        "object_markers": object_markers,
        "orientation_markers": orientation_markers,
        "node_counts": node_counts,
        "root_attrs": root_attrs,
    }


def structure_diff(root_a: ET.Element, root_b: ET.Element, limit: int = 12) -> list[dict[str, Any]]:
    a = svg_records(root_a)
    b = svg_records(root_b)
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
            diffs.append({
                "path": path, "change": "changed", "tag": ra["tag"], "field": field,
                "before": truncate(json.dumps(ra.get(field), ensure_ascii=False), 180),
                "after": truncate(json.dumps(rb.get(field), ensure_ascii=False), 180),
            })
        if len(diffs) >= limit:
            break
    return diffs


def snapshot_summary(snap: dict[str, Any]) -> dict[str, Any]:
    """Compact invariants for reports (text_lines can be long, keep them)."""
    return snap


# ---------------------------------------------------------------------------
# Case extraction: objects / assets / references / figures / outputs / style
# ---------------------------------------------------------------------------

SKIP_SEARCH_KEYS = {"output_contract", "content", "figuredata"}

OBJECT_ALIASES = {
    "objects", "object_list", "scientific_objects", "object_specs", "object_specifications",
    "target_objects", "entities", "object_inventory", "object_descriptions", "object_definitions",
    "对象", "对象说明", "科学对象", "对象清单",
}
ASSET_ALIASES = {
    "assets", "available_assets", "asset_library", "supplied_assets", "materials", "asset_files",
    "icon_assets", "icons", "icon_library", "input_assets", "asset_inventory", "graphic_assets",
    "素材", "可用素材", "图标素材", "图标库", "素材库", "可用图标",
}
REFERENCE_ALIASES = {
    "reference_images", "reference_figures", "style_references", "style_reference", "references",
    "ref_images", "refs", "reference_style_images", "moodboard", "style_refs", "reference_style",
    "参考图", "风格参考", "风格参考图", "参考图片",
}
FIGURE_ALIASES = {
    "figures", "figure_list", "figure_specs", "figures_series", "series", "series_figures",
    "target_figures", "source_figures", "input_figures", "existing_figures", "figure_items",
    "panels", "图稿", "图稿列表", "系列图", "待生成图稿", "已有图稿", "图件",
}
OUTPUT_CONTAINER_ALIASES = {
    "outputs", "output_files", "expected_outputs", "required_outputs", "required_output_files",
    "deliverables", "target_outputs", "generated_outputs", "output_artifacts", "artifacts",
    "输出文件", "输出", "交付物", "产出",
}
STYLE_CONTAINER_ALIASES = {
    "style", "styles", "style_rules", "style_rule", "style_guide", "style_spec", "style_config",
    "style_requirements", "visual_style", "visual_spec", "visual_rules", "design_rules",
    "design_system", "theme", "styling", "style_preferences", "reference_style", "aesthetic",
    "format_rules", "visual_guidelines", "style_guidelines", "样式", "样式规则", "样式要求",
    "视觉规范", "视觉风格", "风格", "风格要求", "设计规范", "视觉规则",
}
FONT_KEYS = {
    "font", "fonts", "font_family", "font_families", "typeface", "typefaces", "font_name",
    "primary_font", "default_font", "text_font", "font_stack", "字体", "字体家族", "字体名称",
    "字体族", "主字体", "统一字体",
}
FONT_FALLBACK_KEYS = {"font_fallbacks", "fallback_fonts", "fallbacks", "font_fallback", "备用字体"}
PALETTE_KEYS = {
    "palette", "colors", "colours", "color_scheme", "colour_scheme", "palette_colors",
    "color_palette", "colors_palette", "color_set", "swatches", "配色", "色板", "色彩", "颜色",
    "color_list", "primary_colors", "series_colors", "colors_used", "allowed_colors", "swatch",
}
OBJECT_COLOR_KEYS = {
    "object_colors", "colors_by_object", "object_palette", "semantic_colors", "by_object_colors",
    "object_color_map", "category_colors", "colors_per_object", "object_colour_map",
}
ALIAS_KEYS = {
    "color_aliases", "colour_aliases", "color_map", "colour_map", "remap_colors", "color_mapping",
    "color_remap", "replace_colors", "old_to_new_colors", "配色映射", "颜色映射",
}
STROKE_WIDTH_KEYS = {
    "stroke_width", "stroke_width_px", "stroke_px", "line_width", "line_width_px", "outline_width",
    "outline_width_px", "border_width", "stroke_size", "描边宽度", "描边粗细", "线宽",
}
STROKE_KEYS = {"stroke", "strokes", "outline", "outlines", "line_style", "border", "描边"}
STROKE_COLOR_KEYS = {"stroke_color", "stroke_colour", "outline_color", "line_color", "描边颜色"}
BG_KEYS = {"background", "background_color", "background_colour", "bg_color", "bg", "canvas_background", "背景", "背景色"}
TEXT_COLOR_KEYS = {"text_color", "text_colour", "font_color", "font_colour", "label_color", "label_colour", "文字颜色", "字色", "字体颜色"}
ICON_STYLE_KEYS = {"icon_style", "icon_theme", "icon_set", "icon_style_name", "icons_style", "icon_rule", "图标风格", "图标样式", "图标规范"}
CANVAS_KEYS = {"canvas", "canvas_size", "figure_size", "image_size", "dimensions", "size", "resolution", "画布", "画布尺寸", "图像尺寸", "尺寸"}
FONT_SIZE_KEYS = {"font_size", "font_size_px", "font_size_pt", "base_font_size", "text_size", "label_font_size", "字号", "字体大小"}
MIN_FONT_SIZE_KEYS = {"min_font_size", "min_font_size_px", "min_font_size_pt", "minimum_font_size", "font_size_min", "min_size", "最小字号", "字号下限"}
STROKE_CAP_KEYS = {"linecap", "stroke_linecap", "stroke_cap", "cap"}
STROKE_JOIN_KEYS = {"linejoin", "stroke_linejoin", "stroke_join", "join"}
NOTE_KEYS = {
    "rules", "requirements", "notes", "note", "description", "constraints", "guidelines", "guidance",
    "principles", "instructions", "说明", "要求", "规则", "备注", "注意", "style_notes",
}
ALL_STYLE_TOKEN_KEYS = (
    FONT_KEYS | FONT_FALLBACK_KEYS | PALETTE_KEYS | OBJECT_COLOR_KEYS | ALIAS_KEYS | STROKE_WIDTH_KEYS
    | STROKE_KEYS | STROKE_COLOR_KEYS | BG_KEYS | TEXT_COLOR_KEYS | ICON_STYLE_KEYS | CANVAS_KEYS
    | FONT_SIZE_KEYS | MIN_FONT_SIZE_KEYS | STROKE_CAP_KEYS | STROKE_JOIN_KEYS | NOTE_KEYS
)


def load_case(case_path: Path) -> dict[str, Any]:
    data = read_json(case_path)
    if isinstance(data, dict):
        return data
    return {"value": data}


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
                val = first_present(item, ["id", "name", "label", "object", "object_id", "key", "asset", "asset_id", "path"])
                if val is not None:
                    out.append(str(val))
        return out
    if isinstance(value, dict):
        out = []
        for k, v in value.items():
            if isinstance(v, bool) and not v:
                continue
            out.append(str(k))
        return out
    return [str(value)]


def _looks_like_object_dict(d: dict[str, Any]) -> bool:
    scalar_name = any(k in d and isinstance(d[k], str) and d[k].strip() for k in ("name", "id", "object_id", "label", "object", "title", "object_name"))
    if not scalar_name:
        return False
    spec_hint = any(norm_key(k) in {
        "count", "quantity", "number", "num", "n", "instances", "node_count", "nodes", "orientation",
        "direction", "description", "meaning", "asset", "asset_id", "icon", "material", "figures",
        "scientific_meaning", "role",
    } for k in d.keys())
    return spec_hint or "name" in d or "object_id" in d


def _object_from_dict(d: dict[str, Any], origin: str) -> dict[str, Any]:
    oid_raw = first_present(d, ["id", "object_id", "key", "slug", "object_key"])
    name_raw = first_present(d, ["name", "label", "title", "object", "object_name", "display_name", "scientific_name"])
    if oid_raw is None and name_raw is None:
        oid_raw = first_present(d, ["id", "name"])
    oid = str(oid_raw).strip() if oid_raw is not None else str(name_raw).strip()
    name = str(name_raw).strip() if name_raw is not None else oid
    count_val = first_present(d, ["count", "quantity", "number", "num", "n", "instances", "occurrences", "instance_count", "copies", "multiplicity"])
    count = as_int(count_val) if not isinstance(count_val, dict) else None
    node_val = first_present(d, ["node_count", "nodes", "node_total", "n_nodes", "vertex_count", "vertices", "site_count", "sites", "atom_count", "atoms"])
    node_count = as_int(node_val)
    orient = first_present(d, ["orientation", "direction", "polarity", "axis", "flow", "layout_orientation", "arrangement"])
    desc = first_present(d, ["description", "meaning", "scientific_meaning", "role", "note", "notes", "function", "semantic", "details", "detail"])
    if isinstance(desc, list):
        desc = "; ".join(str(x) for x in desc)
    asset_hint = first_present(d, ["asset", "asset_id", "asset_path", "icon", "icon_asset", "icon_id", "material", "material_id", "graphic", "sprite", "uses_asset"])
    if isinstance(asset_hint, dict):
        asset_hint = first_present(asset_hint, ["id", "name", "path", "file", "href"])
    figs = _as_str_list(first_present(d, ["figures", "figure_ids", "applies_to", "panels", "figure", "panel", "figure_list"]))
    counts_by_fig = first_present(d, ["counts", "by_figure", "per_figure", "counts_by_figure", "figure_counts"])
    if not isinstance(counts_by_fig, dict):
        counts_by_fig = {}
    return {
        "id": oid,
        "name": name,
        "label": str(first_present(d, ["label", "display_name", "caption"]) or name),
        "count": count,
        "node_count": node_count,
        "orientation": str(orient).strip() if orient is not None and str(orient).strip() else None,
        "description": str(desc).strip() if desc is not None else None,
        "asset_hint": str(asset_hint).strip() if asset_hint is not None else None,
        "figures": figs,
        "counts_by_figure": {str(k): as_int(v) for k, v in counts_by_fig.items()},
        "source": origin,
    }


def normalize_objects(value: Any, origin: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if value is None:
        return []
    if isinstance(value, str):
        items = [{"name": value}]
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, str):
                items.append({"name": item})
            elif isinstance(item, dict):
                items.append(item)
    elif isinstance(value, dict):
        if _looks_like_object_dict(value):
            items = [value]
        else:
            for k, v in value.items():
                if isinstance(v, dict):
                    entry = dict(v)
                    entry.setdefault("name", str(k))
                    items.append(entry)
                elif isinstance(v, str):
                    items.append({"name": str(k), "description": v})
                elif v is not None:
                    items.append({"name": str(k), "count": v if isinstance(v, (int, float)) else None})
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in items:
        obj = _object_from_dict(item, origin)
        key = norm_key(obj["id"])
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(obj)
    return out


def _media_type(path: Optional[Path], suffix: str = "") -> str:
    ext = (path.suffix if path is not None else suffix).lower()
    return {
        ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".webp": "image/webp", ".tif": "image/tiff", ".tiff": "image/tiff", ".bmp": "image/bmp",
        ".gif": "image/gif", ".pdf": "application/pdf", ".eps": "application/postscript",
    }.get(ext, "application/octet-stream")


def normalize_assets(value: Any, origin: str, bases: list[Path], search_root: Optional[Path], role: str = "asset") -> list[dict[str, Any]]:
    raw_items: list[Any] = []
    if isinstance(value, str):
        raw_items = [value]
    elif isinstance(value, list):
        raw_items = list(value)
    elif isinstance(value, dict):
        if any(k in value for k in ("path", "file", "file_path", "src", "source", "href", "location", "asset_path", "image_path", "inline_svg", "svg")):
            raw_items = [value]
        else:
            temp = []
            for k, v in value.items():
                if isinstance(v, dict):
                    entry = dict(v)
                    entry.setdefault("name", str(k))
                    temp.append(entry)
                elif isinstance(v, str):
                    if Path(v).suffix.lower() in IMAGE_EXTS or v.lstrip().startswith("<svg"):
                        temp.append({"name": str(k), "path": v} if not v.lstrip().startswith("<svg") else {"name": str(k), "inline_svg": v})
                    else:
                        temp.append({"name": str(k), "description": v})
                else:
                    temp.append({"name": str(k)})
            raw_items = temp
    out: list[dict[str, Any]] = []
    used_ids: Counter = Counter()
    for item in raw_items:
        if isinstance(item, str):
            entry: dict[str, Any] = {"path": item}
        elif isinstance(item, dict):
            entry = dict(item)
        else:
            continue
        declared_path = first_present(entry, ["path", "file", "file_path", "src", "source", "source_path", "href", "location", "asset_path", "image_path", "url"])
        if isinstance(declared_path, dict):
            declared_path = first_present(declared_path, ["path", "file", "href"])
        inline_svg = first_present(entry, ["inline_svg", "svg", "content", "data"])
        if not (isinstance(inline_svg, str) and inline_svg.lstrip().startswith("<svg")):
            inline_svg = None
        name_raw = first_present(entry, ["name", "label", "title", "filename", "file_name", "asset_name", "description"])
        id_raw = first_present(entry, ["id", "asset_id", "key", "filename", "file_name", "name", "label", "title"])
        if id_raw is None and declared_path is not None:
            id_raw = Path(str(declared_path).replace("\\", "/")).stem
        if id_raw is None and inline_svg is not None:
            id_raw = "inline-svg"
        if id_raw is None:
            id_raw = "asset"
        base_id = slugify(str(id_raw))
        used_ids[base_id] += 1
        aid = base_id if used_ids[base_id] == 1 else f"{base_id}-{used_ids[base_id]}"
        name = str(name_raw).strip() if name_raw is not None else aid
        desc = first_present(entry, ["description", "desc", "meaning", "note", "notes", "caption", "role"])
        objects = _as_str_list(first_present(entry, ["objects", "for", "applies_to", "target_objects", "object_ids", "object", "targets", "used_by", "maps_to", "icon_for", "object_names"]))
        resolved, declared = resolve_input_path(declared_path, bases, search_root) if declared_path is not None else (None, None)
        suffix = (resolved.suffix if resolved is not None else (Path(str(declared_path)).suffix if declared_path else "")).lower()
        if inline_svg is not None and not suffix:
            suffix = ".svg"
        record: dict[str, Any] = {
            "id": aid,
            "name": name,
            "role": role,
            "declared_path": declared or (posix_path(resolved) if resolved else None),
            "source_path": posix_path(resolved),
            "exists": bool(resolved),
            "source_kind": "file" if resolved else ("inline" if inline_svg is not None else "missing"),
            "media_type": _media_type(resolved, suffix),
            "suffix": suffix,
            "bytes": None,
            "sha256": None,
            "description": str(desc).strip() if desc is not None else None,
            "objects": objects,
            "source": origin,
        }
        if resolved is not None:
            try:
                record["bytes"] = resolved.stat().st_size
                record["sha256"] = sha256_file(resolved)
            except OSError:
                pass
        if inline_svg is not None:
            record["inline_svg"] = inline_svg
        out.append(record)
    return out


def normalize_references(value: Any, origin: str, bases: list[Path], search_root: Optional[Path]) -> list[dict[str, Any]]:
    assets = normalize_assets(value, origin, bases, search_root, role="reference")
    for i, a in enumerate(assets):
        if a["id"] in ("asset", "inline-svg"):
            a["id"] = f"reference-{i + 1}"
        a["role"] = "reference"
    return assets


def _extract_output_paths(value: Any, origin: str, figure_hint: Optional[str] = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def add(item: Any, hint: Optional[str] = None) -> None:
        if item is None:
            return
        if isinstance(item, str):
            s = item.strip()
            if s:
                out.append({"path": s, "format": Path(s).suffix.lower().lstrip("."), "description": None, "figure_hint": hint or figure_hint, "source": origin})
        elif isinstance(item, dict):
            p = first_present(item, ["path", "file", "file_path", "output", "output_file", "output_path", "name", "filename", "target", "target_path", "href"])
            if isinstance(p, dict):
                p = first_present(p, ["path", "file", "name"])
            if p is None:
                return
            hint2 = first_present(item, ["figure", "figure_id", "panel", "panel_id", "image", "image_id"])
            desc = first_present(item, ["description", "desc", "note", "kind", "role"])
            fmt = first_present(item, ["format", "type", "media_type", "kind"])
            fmt_s = str(fmt).strip().lower().lstrip(".") if isinstance(fmt, str) else Path(str(p)).suffix.lower().lstrip(".")
            # Prefer file-extension format when available.
            ext_fmt = Path(str(p)).suffix.lower().lstrip(".")
            if ext_fmt:
                fmt_s = ext_fmt
            out.append({
                "path": str(p).strip(), "format": fmt_s,
                "description": str(desc).strip() if desc is not None else None,
                "figure_hint": str(hint2) if hint2 is not None else (hint or figure_hint),
                "source": origin,
            })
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
                if isinstance(v, str) and Path(str(k)).suffix.lower() in (IMAGE_EXTS | NON_FIGURE_OUTPUT_EXTS):
                    out.append({"path": str(k), "format": Path(str(k)).suffix.lower().lstrip("."), "description": v, "figure_hint": figure_hint, "source": origin})
                elif isinstance(v, dict):
                    entry = dict(v)
                    entry.setdefault("path", str(k))
                    add(entry)
    return out


def normalize_figure_entry(entry: Any, origin: str, bases: list[Path], search_root: Optional[Path]) -> Optional[dict[str, Any]]:
    if isinstance(entry, str):
        s = entry.strip()
        if not s:
            return None
        if Path(s.replace("\\", "/")).suffix.lower() in IMAGE_EXTS:
            resolved, declared = resolve_input_path(s, bases, search_root)
            stem = Path(s.replace("\\", "/")).stem
            return {
                "id": stem, "title": None, "source": posix_path(resolved) if resolved else declared,
                "source_resolved": posix_path(resolved), "source_exists": bool(resolved),
                "outputs": [], "objects": [], "description": None, "source_origin": origin,
            }
        return {
            "id": slugify(s), "title": s, "source": None, "source_resolved": None, "source_exists": False,
            "outputs": [], "objects": [], "description": None, "source_origin": origin,
        }
    if not isinstance(entry, dict):
        return None
    fid_raw = first_present(entry, ["id", "figure_id", "figure", "name", "panel_id", "key", "slug", "title"])
    title = first_present(entry, ["title", "caption", "name", "description"])
    src_raw = first_present(entry, [
        "source", "input", "input_file", "input_path", "source_path", "original", "original_file",
        "original_path", "src", "from", "image", "image_path", "file", "path", "figure_path",
    ])
    if isinstance(src_raw, dict):
        src_raw = first_present(src_raw, ["path", "file", "name", "src"])
    resolved, declared = resolve_input_path(src_raw, bases, search_root) if src_raw is not None else (None, None)
    outputs_raw: list[dict[str, Any]] = []
    for key in ("outputs", "output", "output_file", "output_path", "output_files", "target", "target_path", "targets", "deliverables", "result", "result_file", "generated", "out"):
        if key in entry:
            outputs_raw.extend(_extract_output_paths(entry[key], origin))
    objs = _as_str_list(first_present(entry, ["objects", "object_ids", "object_list", "object_names", "items", "elements", "components"]))
    desc = first_present(entry, ["description", "notes", "note", "caption", "task"])
    fid = str(fid_raw).strip() if fid_raw is not None else None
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
        "outputs": outputs_raw,
        "objects": objs,
        "description": str(desc).strip() if desc is not None else None,
        "source_origin": origin,
    }


def discover_input_files(input_root: Optional[Path], known_roles: dict[str, str]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if input_root is None or not input_root.is_dir():
        return found
    asset_dir_re = re.compile(r"(^|/)(assets?|icons?|materials?|sprites?|library|素材|图标)(/|$)", re.I)
    ref_dir_re = re.compile(r"(^|/)(references?|refs?|style|styles|palette|moodboard|templates?|示例|参考)(/|$)", re.I)
    ref_name_re = re.compile(r"(^|[/_.-])(ref|reference|style[_-]?guide|palette|moodboard)([/_.-]|$)", re.I)
    fig_dir_re = re.compile(r"(^|/)(figures?|figs?|panels?|plots?|charts?|series|图稿|图)(/|$)", re.I)
    fig_name_re = re.compile(r"(^|[/_.-])(fig|figure|panel|plot|chart)([/_.-]|$)", re.I)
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
        if any(part.lower() in {"environment", "output", "__pycache__", "node_modules"} for part in parts):
            continue
        if p.suffix.lower() not in IMAGE_EXTS:
            continue
        abs_p = posix_path(p)
        if abs_p in known_roles:
            continue
        rel_s = rel.as_posix()
        role = "figure"
        if asset_dir_re.search(rel_s):
            role = "asset"
        elif ref_dir_re.search(rel_s) or ref_name_re.search(stem_or_leaf(rel_s)):
            role = "reference"
        elif fig_dir_re.search(rel_s) or fig_name_re.search(stem_or_leaf(rel_s)):
            role = "figure"
        found.append({
            "role": role,
            "abs": abs_p,
            "relative": rel_s,
            "name": p.stem,
            "suffix": p.suffix.lower(),
        })
    return found


def stem_or_leaf(rel_s: str) -> str:
    leaf = rel_s.rsplit("/", 1)[-1]
    return leaf.rsplit(".", 1)[0]


# ---------------------------------------------------------------------------
# Style harvesting (structured keys + text rules) and resolution
# ---------------------------------------------------------------------------

def new_style_raw() -> dict[str, Any]:
    return {
        "font_names": [], "font_fallbacks": [],
        "font_size_px": None, "min_font_size_px": None,
        "palette": [], "object_colors": {}, "aliases": {},
        "stroke_width_px": None, "stroke_color": None, "linecap": None, "linejoin": None,
        "background": None, "text_color": None, "icon_style": None, "canvas": None,
        "notes": [], "sources": {},
    }


def _set_raw(raw: dict[str, Any], field: str, value: Any, source: str) -> None:
    current = raw.get(field)
    if current is None:
        raw[field] = value
        raw["sources"][field] = source


def _px_value(value: Any) -> Optional[float]:
    if isinstance(value, dict):
        value = first_present(value, ["value", "px", "pt", "size"])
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


def _add_font_names(raw: dict[str, Any], names: list[str], source: str) -> None:
    for name in names:
        name = str(name).strip().strip("'\"")
        if not name or name.lower() in {"none", "inherit", "default", "auto"}:
            continue
        if name not in raw["font_names"]:
            raw["font_names"].append(name)
            raw["sources"].setdefault("font_names", source)


def _add_palette(raw: dict[str, Any], color: Optional[str], source: str, name: Optional[str] = None) -> None:
    if not color:
        return
    color = color.lower()
    for entry in raw["palette"]:
        if entry["hex"] == color:
            if name and (not entry.get("name") or str(entry.get("name", "")).startswith("color_")):
                entry["name"] = str(name).strip()
            return
    raw["palette"].append({"name": str(name).strip() if name else f"color_{len(raw['palette']) + 1}", "hex": color, "source": source})
    raw["sources"].setdefault("palette", source)


def _parse_palette(raw: dict[str, Any], value: Any, source: str, default_name: Optional[str] = None) -> None:
    if value is None:
        return
    if isinstance(value, str):
        hexes = extract_hexes(value)
        if hexes:
            for i, h in enumerate(hexes):
                _add_palette(raw, h, source)
        else:
            for i, part in enumerate(re.split(r"[,;、/|]+", value)):
                c = parse_color(part.strip())
                if c:
                    _add_palette(raw, c, source)
                elif part.strip().lower() in {"黑", "黑色"}:
                    _add_palette(raw, "#000000", source)
                elif part.strip().lower() in {"白", "白色"}:
                    _add_palette(raw, "#ffffff", source)
        return
    if isinstance(value, list):
        for item in value:
            _parse_palette(raw, item, source, default_name)
        return
    if isinstance(value, dict):
        for k, v in value.items():
            nk = norm_key(k)
            if nk in {"colors", "colours", "palette", "items", "swatches", "list", "values", "series"}:
                _parse_palette(raw, v, source)
                continue
            nm = str(k).strip()
            if isinstance(v, str):
                hx = parse_color(v) or (extract_hexes(v)[0] if extract_hexes(v) else None)
                if hx:
                    _add_palette(raw, hx, source, nm)
                else:
                    _parse_palette(raw, v, source, nm)
            elif isinstance(v, dict):
                hx = None
                for key in ("hex", "color", "colour", "value", "fill", "stroke", "main"):
                    if key in v:
                        hx = parse_color(v[key]) or (extract_hexes(v[key])[0] if isinstance(v[key], str) and extract_hexes(v[key]) else None)
                        if hx:
                            break
                if hx:
                    _add_palette(raw, hx, source, first_present(v, ["name", "label", "role"]) or nm)
                else:
                    _parse_palette(raw, v, source, nm)
            elif isinstance(v, list):
                for sub in v:
                    _parse_palette(raw, sub, source, nm)
            elif isinstance(v, (int, float)) and len(extract_hexes(str(v))) == 0:
                # numeric colour components are not interpreted
                continue


def _parse_color_map(raw: dict[str, Any], value: Any, source: str, object_mode: bool) -> None:
    if not isinstance(value, dict):
        return
    for k, v in value.items():
        target: Optional[str] = None
        if isinstance(v, str):
            target = parse_color(v) or (extract_hexes(v)[0] if extract_hexes(v) else None) or v.strip()
        elif isinstance(v, dict):
            for key in ("hex", "color", "colour", "value", "to", "target", "fill", "stroke"):
                if key in v:
                    vv = v[key]
                    if isinstance(vv, str):
                        target = parse_color(vv) or (extract_hexes(vv)[0] if extract_hexes(vv) else None) or vv.strip()
                        if target:
                            break
        if not target:
            continue
        if object_mode:
            raw["object_colors"][str(k).strip()] = {"value": target, "source": source}
        else:
            old = parse_color(k) or (extract_hexes(k)[0] if extract_hexes(k) else None)
            if not old:
                # Non-colour key: keep as object colour if it looks like a semantic key.
                if not str(k).startswith("#"):
                    raw["object_colors"][str(k).strip()] = {"value": target, "source": source}
                continue
            raw["aliases"][old] = {"value": target, "source": source}


def _parse_stroke(raw: dict[str, Any], value: Any, source: str) -> None:
    if value is None:
        return
    if isinstance(value, str):
        hx = parse_color(value) or (extract_hexes(value)[0] if extract_hexes(value) else None)
        if hx:
            _set_raw(raw, "stroke_color", hx, source)
            return
        m = re.search(r"(\d+(?:\.\d+)?)\s*(px|pt)?", value)
        if m:
            num = float(m.group(1))
            if (m.group(2) or "px") == "pt":
                num = num * 4.0 / 3.0
            _set_raw(raw, "stroke_width_px", num, source)
        return
    if isinstance(value, dict):
        for k, v in value.items():
            nk = norm_key(k)
            if nk in {"width", "width_px", "stroke_width", "stroke_width_px", "line_width", "size", "粗细", "宽度"}:
                px = _px_value(v)
                if px is not None:
                    _set_raw(raw, "stroke_width_px", px, source)
            elif nk in {"color", "colour", "stroke_color", "颜色"}:
                hx = parse_color(v) or (extract_hexes(v)[0] if isinstance(v, str) and extract_hexes(v) else None)
                if hx:
                    _set_raw(raw, "stroke_color", hx, source)
            elif nk in {"cap", "linecap"} and isinstance(v, str):
                _set_raw(raw, "linecap", v.strip(), source)
            elif nk in {"join", "linejoin"} and isinstance(v, str):
                _set_raw(raw, "linejoin", v.strip(), source)
            elif isinstance(v, (dict, list)):
                _parse_stroke(raw, v, source)
            elif isinstance(v, str):
                _scan_style_text(v, f"{source}.{k}", raw, add_notes=False)


def _parse_canvas(value: Any) -> Optional[dict[str, Any]]:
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
        w = first_present(value, ["width", "w", "width_px", "宽"])
        h = first_present(value, ["height", "h", "height_px", "高"])
        w, h = as_number(w), as_number(h)
        if w and h:
            return {"width": w, "height": h}
    return None


def _parse_font_value(raw: dict[str, Any], value: Any, source: str) -> None:
    if value is None:
        return
    if isinstance(value, str):
        _add_font_names(raw, split_font_list(value), source)
        return
    if isinstance(value, list):
        for item in value:
            _parse_font_value(raw, item, source)
        return
    if isinstance(value, dict):
        handled = False
        for k, v in value.items():
            nk = norm_key(k)
            if nk in {"family", "name", "font_family", "font", "primary", "default", "main", "字体", "字体家族"}:
                _add_font_names(raw, split_font_list(v), f"{source}.{k}")
                handled = True
            elif nk in {"fallbacks", "fallback", "fallback_fonts", "font_fallbacks"}:
                for name in split_font_list(v):
                    if name not in raw["font_fallbacks"]:
                        raw["font_fallbacks"].append(name)
                        raw["sources"].setdefault("font_fallbacks", f"{source}.{k}")
                handled = True
            elif nk in {"size", "font_size", "font_size_px", "font_size_pt", "字号"}:
                px = _px_value(v)
                if px is not None:
                    _set_raw(raw, "font_size_px", px, f"{source}.{k}")
                handled = True
            elif nk in {"min_size", "min_font_size", "min_font_size_px", "min_font_size_pt", "最小字号"}:
                px = _px_value(v)
                if px is not None:
                    _set_raw(raw, "min_font_size_px", px, f"{source}.{k}")
                handled = True
            elif isinstance(v, (dict, list)):
                _parse_font_value(raw, v, f"{source}.{k}")
        if not handled and value and all(isinstance(k, str) for k in value.keys()):
            # e.g. {"Arial": 12}: treat keys as font names only if values are numeric
            if all(isinstance(v, (int, float)) for v in value.values()):
                _add_font_names(raw, list(value.keys()), source)


def _scan_style_text(text: str, source: str, raw: dict[str, Any], add_notes: bool = True) -> None:
    if not isinstance(text, str) or not text.strip():
        return
    if add_notes:
        note = re.sub(r"\s+", " ", text).strip()
        if note and note not in [n["text"] for n in raw["notes"]] and len(raw["notes"]) < 60:
            raw["notes"].append({"text": truncate(note, 400), "source": source})
    # Colours
    for hx in extract_hexes(text):
        _add_palette(raw, hx, source)
    # Fonts (known names, longest first; only when a font cue is present)
    if re.search(r"font|typeface|字体|字号|typography", text, re.I):
        for fname in KNOWN_FONTS_SORTED:
            if len(fname) <= 2:
                continue
            if re.search(r"(?<![A-Za-z])" + re.escape(fname) + r"(?![A-Za-z])", text, re.I):
                _add_font_names(raw, [fname], source)
                break
    # Stroke width
    for m in re.finditer(r"(?:stroke[-\s_]?width|line[-\s_]?width|outline[-\s_]?width|border[-\s_]?width|描边(?:宽度|粗细)?|线宽)\s*(?:[:=：为是]|unified\s+to|set\s+to)?\s*(\d+(?:\.\d+)?)\s*(px|pt)?", text, re.I):
        num = float(m.group(1))
        if (m.group(2) or "px").lower() == "pt":
            num *= 4.0 / 3.0
        _set_raw(raw, "stroke_width_px", num, source)
    # Background colour
    for m in re.finditer(r"(?:background(?:[-\s_]?colou?r)?|背景色?)\s*(?:[:=：为是])?\s*(#[0-9a-fA-F]{3,6})\b", text, re.I):
        hx = normalize_hex(m.group(1))
        if hx:
            _set_raw(raw, "background", hx, source)
    # Text colour
    for m in re.finditer(r"(?:text[-\s_]?colou?r|font[-\s_]?colou?r|label[-\s_]?colou?r|文字颜色|字色|字体颜色)\s*(?:[:=：为是])?\s*(#[0-9a-fA-F]{3,6})\b", text, re.I):
        hx = normalize_hex(m.group(1))
        if hx:
            _set_raw(raw, "text_color", hx, source)
    # Minimum font size
    for m in re.finditer(r"(?:min(?:imum)?[-\s_]?font[-\s_]?size|font[-\s_]?size[-\s_]?min|最小字号|字号(?:不得|不小于|至少|下限)|not\s+smaller\s+than|at\s+least)\s*(?:[:=：为是])?\s*(\d+(?:\.\d+)?)\s*(px|pt)", text, re.I):
        num = float(m.group(1))
        if m.group(2).lower() == "pt":
            num *= 4.0 / 3.0
        _set_raw(raw, "min_font_size_px", num, source)
    # Font size (plain)
    for m in re.finditer(r"(?:font[-\s_]?size|字号|字体大小)\s*(?:[:=：为是])?\s*(\d+(?:\.\d+)?)\s*(px|pt)", text, re.I):
        num = float(m.group(1))
        if m.group(2).lower() == "pt":
            num *= 4.0 / 3.0
        _set_raw(raw, "font_size_px", num, source)
    # Icon style
    m = re.search(r"(?:icon(?:ography)?[-\s_]?(?:style|theme|set)?|图标(?:风格|样式|规范)?)\s*(?:[:=：为是]|use|using)?\s*([A-Za-z\u4e00-\u9fff][A-Za-z\u4e00-\u9fff\s_-]{1,28})", text, re.I)
    if m and re.search(r"line|outline|linear|filled|solid|flat|duotone|monochrome|线性|面性|填充|描边|统一|一致", m.group(1), re.I):
        _set_raw(raw, "icon_style", m.group(1).strip(), source)
    # Line cap / join
    for m in re.finditer(r"(?:linecap|stroke[-\s_]?cap)\s*(?:[:=：为是]|use)?\s*(round|butt|square)", text, re.I):
        _set_raw(raw, "linecap", m.group(1).lower(), source)
    for m in re.finditer(r"(?:linejoin|stroke[-\s_]?join)\s*(?:[:=：为是]|use)?\s*(round|miter|bevel)", text, re.I):
        _set_raw(raw, "linejoin", m.group(1).lower(), source)


def harvest_style_value(value: Any, path: str, raw: dict[str, Any], depth: int = 0) -> None:
    if depth > 8 or value is None:
        return
    if isinstance(value, str):
        _scan_style_text(value, path, raw)
        return
    if isinstance(value, list):
        for i, item in enumerate(value):
            harvest_style_value(item, f"{path}[{i}]", raw, depth + 1)
        return
    if not isinstance(value, dict):
        return
    for k, v in value.items():
        nk = norm_key(k)
        src = f"{path}.{k}"
        if nk in FONT_FALLBACK_KEYS:
            for name in split_font_list(v):
                if name not in raw["font_fallbacks"]:
                    raw["font_fallbacks"].append(name)
                    raw["sources"].setdefault("font_fallbacks", src)
        elif nk in FONT_KEYS:
            _parse_font_value(raw, v, src)
        elif nk in FONT_SIZE_KEYS:
            px = _px_value(v)
            if px is not None:
                _set_raw(raw, "font_size_px", px, src)
            elif isinstance(v, (dict, list)):
                harvest_style_value(v, src, raw, depth + 1)
        elif nk in MIN_FONT_SIZE_KEYS:
            px = _px_value(v)
            if px is not None:
                _set_raw(raw, "min_font_size_px", px, src)
        elif nk in PALETTE_KEYS:
            _parse_palette(raw, v, src)
        elif nk in OBJECT_COLOR_KEYS:
            _parse_color_map(raw, v, src, object_mode=True)
        elif nk in ALIAS_KEYS:
            _parse_color_map(raw, v, src, object_mode=False)
        elif nk in STROKE_WIDTH_KEYS:
            px = _px_value(v)
            if px is not None:
                _set_raw(raw, "stroke_width_px", px, src)
            elif isinstance(v, str):
                _scan_style_text(v, src, raw)
        elif nk in STROKE_KEYS:
            _parse_stroke(raw, v, src)
        elif nk in STROKE_COLOR_KEYS:
            hx = parse_color(v) or (extract_hexes(v)[0] if isinstance(v, str) and extract_hexes(v) else None)
            if hx:
                _set_raw(raw, "stroke_color", hx, src)
        elif nk in BG_KEYS:
            hx = parse_color(v) or (extract_hexes(v)[0] if isinstance(v, str) and extract_hexes(v) else None)
            if hx:
                _set_raw(raw, "background", hx, src)
            elif isinstance(v, (dict, list)):
                harvest_style_value(v, src, raw, depth + 1)
        elif nk in TEXT_COLOR_KEYS:
            hx = parse_color(v) or (extract_hexes(v)[0] if isinstance(v, str) and extract_hexes(v) else None)
            if hx:
                _set_raw(raw, "text_color", hx, src)
        elif nk in ICON_STYLE_KEYS:
            if isinstance(v, str):
                _set_raw(raw, "icon_style", v.strip(), src)
            elif isinstance(v, dict):
                st = first_present(v, ["style", "name", "set", "theme", "description", "rule"])
                if st is not None:
                    _set_raw(raw, "icon_style", str(st).strip(), src)
                else:
                    harvest_style_value(v, src, raw, depth + 1)
            elif isinstance(v, list):
                _set_raw(raw, "icon_style", "; ".join(str(x) for x in v if isinstance(x, str)), src)
        elif nk in CANVAS_KEYS:
            cv = _parse_canvas(v)
            if cv:
                _set_raw(raw, "canvas", cv, src)
            elif isinstance(v, (dict, list)):
                harvest_style_value(v, src, raw, depth + 1)
        elif nk in STROKE_CAP_KEYS:
            if isinstance(v, str) and v.strip().lower() in {"round", "butt", "square"}:
                _set_raw(raw, "linecap", v.strip().lower(), src)
        elif nk in STROKE_JOIN_KEYS:
            if isinstance(v, str) and v.strip().lower() in {"round", "miter", "bevel"}:
                _set_raw(raw, "linejoin", v.strip().lower(), src)
        elif nk in NOTE_KEYS:
            if isinstance(v, str):
                _scan_style_text(v, src, raw, add_notes=True)
            else:
                harvest_style_value(v, src, raw, depth + 1)
        elif isinstance(v, (dict, list)):
            harvest_style_value(v, src, raw, depth + 1)
        elif isinstance(v, str):
            # Unknown scalar in a style container: scan text for concrete tokens, keep as note.
            _scan_style_text(v, src, raw, add_notes=True)


def extract_style_raw(case: dict[str, Any], task_text: str) -> dict[str, Any]:
    raw = new_style_raw()
    seen_container_paths: set[str] = set()
    for path, key, value in iter_key_matches(case, STYLE_CONTAINER_ALIASES):
        if path in seen_container_paths:
            continue
        seen_container_paths.add(path)
        harvest_style_value(value, path, raw)
    # Top-level direct style keys (e.g. case["font_family"], case["palette"]).
    if isinstance(case, dict):
        for k, v in case.items():
            nk = norm_key(k)
            if nk in ALL_STYLE_TOKEN_KEYS and nk not in STYLE_CONTAINER_ALIASES:
                harvest_style_value({k: v}, f"$case.{k}", raw)
    # task.md: only style-looking lines; never the generic task prose as a rule source.
    style_line_re = re.compile(r"(font|typeface|字体|字号|配色|色板|palette|colou?r|颜色|stroke|描边|线宽|icon|图标|background|背景|style|风格)", re.I)
    for lineno, line in enumerate(task_text.splitlines(), start=1):
        if not line.strip():
            continue
        if style_line_re.search(line) and (extract_hexes(line) or re.search(r"\d|Arial|Times|Helvetica|Sans|Serif|SimSun|SimHei|YaHei|Source Han|Noto|图标|icon", line, re.I)):
            _scan_style_text(line.strip(), f"task.md:line {lineno}", raw, add_notes=False)
    return raw


def merge_style_raw(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key in ("font_names", "font_fallbacks"):
        if override.get(key):
            out[key] = list(override[key])
    if override.get("palette"):
        out["palette"] = copy.deepcopy(override["palette"])
    for key in ("font_size_px", "min_font_size_px", "stroke_width_px", "stroke_color", "linecap", "linejoin", "background", "text_color", "icon_style"):
        if override.get(key) is not None:
            out[key] = override[key]
    if override.get("canvas") is not None:
        out["canvas"] = copy.deepcopy(override["canvas"])
    for key in ("object_colors", "aliases"):
        out[key].update(copy.deepcopy(override.get(key, {})))
    for note in override.get("notes", []):
        if note not in out["notes"] and len(out["notes"]) < 60:
            out["notes"].append(note)
    out["sources"].update(override.get("sources", {}))
    return out


# ---------------------------------------------------------------------------
# Model assembly: extraction + spec overlay -> objects/assets/figures/outputs
# ---------------------------------------------------------------------------

def out_abs(out_dir: Path, declared: str) -> Path:
    p = Path(str(declared).replace("\\", "/"))
    return p if p.is_absolute() else (out_dir / p)


def build_model(case: dict[str, Any], spec: dict[str, Any], case_dir: Optional[Path], input_root: Optional[Path], task_text: str, out_dir: Path) -> dict[str, Any]:
    bases = [b for b in [case_dir, input_root] if b is not None]
    warnings: list[str] = []
    extraction_notes: list[str] = []

    # --- objects ---------------------------------------------------------
    if "objects" in spec:
        objects = normalize_objects(spec["objects"], "$spec.objects")
        object_origin = "spec"
    else:
        objects = []
        for path, _key, value in iter_key_matches(case, OBJECT_ALIASES):
            objects.extend(normalize_objects(value, path))
        object_origin = "case"
    # de-duplicate by normalised id
    deduped = []
    seen_obj = set()
    for obj in objects:
        key = norm_key(obj["id"])
        if key in seen_obj:
            continue
        seen_obj.add(key)
        deduped.append(obj)
    objects = deduped

    # --- assets / references ---------------------------------------------
    if "assets" in spec:
        assets = normalize_assets(spec["assets"], "$spec.assets", bases, input_root, role="asset")
        assets_origin = "spec"
    else:
        assets = []
        for path, _key, value in iter_key_matches(case, ASSET_ALIASES):
            assets.extend(normalize_assets(value, path, bases, input_root, role="asset"))
        assets_origin = "case"
    if "references" in spec:
        references = normalize_references(spec["references"], "$spec.references", bases, input_root)
        references_origin = "spec"
    else:
        references = []
        for path, _key, value in iter_key_matches(case, REFERENCE_ALIASES):
            references.extend(normalize_references(value, path, bases, input_root))
        references_origin = "case"

    # --- figures ----------------------------------------------------------
    if "figures" in spec:
        figures = []
        for i, entry in enumerate(spec["figures"] if isinstance(spec["figures"], list) else [spec["figures"]]):
            fig = normalize_figure_entry(entry, f"$spec.figures[{i}]", bases, input_root)
            if fig:
                figures.append(fig)
        figures_origin = "spec"
    else:
        figures = []
        for path, _key, value in iter_key_matches(case, FIGURE_ALIASES):
            entries = value if isinstance(value, list) else [value]
            if isinstance(value, dict) and not any(k in value for k in (
                "id", "figure_id", "source", "input", "input_file", "source_path", "outputs", "output",
                "title", "objects", "name",
            )):
                # mapping id -> spec
                entries = []
                for k, v in value.items():
                    if isinstance(v, dict):
                        e = dict(v)
                        e.setdefault("id", str(k))
                        entries.append(e)
                    else:
                        entries.append({"id": str(k), "source": v if isinstance(v, str) else None})
            for entry in entries:
                fig = normalize_figure_entry(entry, path, bases, input_root)
                if fig:
                    figures.append(fig)
        for path, _key, value in iter_key_matches(case, OUTPUT_CONTAINER_ALIASES):
            # Output containers with figure hints but no figure list are handled below.
            _ = (path, value)
        figures_origin = "case"

    # --- file discovery (only fills gaps) ---------------------------------
    known_roles: dict[str, str] = {}
    for a in assets:
        if a.get("source_path"):
            known_roles[a["source_path"]] = "asset"
    for r in references:
        if r.get("source_path"):
            known_roles[r["source_path"]] = "reference"
    for f in figures:
        if f.get("source_resolved"):
            known_roles[f["source_resolved"]] = "figure"
    discovered = discover_input_files(input_root, known_roles)
    discovered_counts = Counter()
    existing_fig_ids = {norm_key(f["id"]) for f in figures}
    existing_fig_stems = {norm_key(Path(str(f.get("source") or "")).stem) for f in figures}
    for d in discovered:
        if d["role"] == "asset":
            new_items = normalize_assets([d["relative"]], f"$discovery:{d['relative']}", bases, input_root, role="asset")
            for a in new_items:
                if a.get("source_path") and a["source_path"] not in {x.get("source_path") for x in assets}:
                    assets.append(a)
                    discovered_counts["assets"] += 1
        elif d["role"] == "reference":
            new_items = normalize_references([d["relative"]], f"$discovery:{d['relative']}", bases, input_root)
            for r in new_items:
                if r.get("source_path") and r["source_path"] not in {x.get("source_path") for x in references}:
                    references.append(r)
                    discovered_counts["references"] += 1
        elif d["role"] == "figure":
            stem_key = norm_key(d["name"])
            if not figures or (stem_key not in existing_fig_ids and stem_key not in existing_fig_stems and d["abs"] not in known_roles):
                if d["abs"] not in known_roles:
                    fig = normalize_figure_entry(d["relative"], f"$discovery:{d['relative']}", bases, input_root)
                    if fig is not None:
                        fig["id"] = fig["id"] if norm_key(fig["id"]) not in existing_fig_ids else f"{fig['id']}-{len(figures) + 1}"
                        existing_fig_ids.add(norm_key(fig["id"]))
                        figures.append(fig)
                        discovered_counts["figures"] += 1

    # de-duplicate assets/references by resolved path or inline content
    def dedupe_assets(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out, seen_paths, seen_ids = [], set(), set()
        for item in items:
            key = item.get("source_path") or ("inline:" + sha256_bytes((item.get("inline_svg") or "").encode("utf-8")))
            if key in seen_paths and item.get("source_path"):
                continue
            if key.startswith("inline:") and key in seen_paths:
                continue
            seen_paths.add(key)
            base = item["id"]
            n = 2
            while item["id"] in seen_ids:
                item["id"] = f"{base}-{n}"
                n += 1
            seen_ids.add(item["id"])
            out.append(item)
        return out

    assets = dedupe_assets(assets)
    references = dedupe_assets(references)
    for i, r in enumerate(references):
        r["role"] = "reference"
        if r["id"] in {"asset", "reference", "inline-svg", "reference-1"} and not r.get("source_path"):
            r["id"] = f"reference-{i + 1}"

    # --- explicit outputs --------------------------------------------------
    if "outputs" in spec:
        declarative_outputs: list[dict[str, Any]] = []
        for path, _key, value in [("$spec.outputs", "outputs", spec["outputs"])]:
            declarative_outputs.extend(_extract_output_paths(value, path))
        outputs_origin = "spec"
    else:
        declarative_outputs = []
        for path, _key, value in iter_key_matches(case, OUTPUT_CONTAINER_ALIASES):
            declarative_outputs.extend(_extract_output_paths(value, path))
        outputs_origin = "case"

    figure_exts = IMAGE_EXTS - {".gif"}
    all_outputs = []
    seen_out_paths = set()
    for o in declarative_outputs:
        ext = Path(o["path"]).suffix.lower()
        o["is_figure"] = ext in figure_exts
        key = o["path"].replace("\\", "/")
        if key in seen_out_paths:
            continue
        seen_out_paths.add(key)
        all_outputs.append(o)
    non_figure_outputs = [o for o in all_outputs if not o["is_figure"]]
    figure_outputs_declared = [o for o in all_outputs if o["is_figure"]]

    # de-duplicate figure ids
    used_fig_ids: set[str] = set()
    for i, fig in enumerate(figures):
        base = fig["id"]
        fid = base
        n = 2
        while norm_key(fid) in used_fig_ids:
            fid = f"{base}-{n}"
            n += 1
        fig["id"] = fid
        used_fig_ids.add(norm_key(fid))

    # attach outputs
    claimed_paths: set[str] = set()
    for fig in figures:
        own = []
        for o in fig.get("outputs", []):
            o = dict(o)
            o["is_figure"] = Path(o["path"]).suffix.lower() in figure_exts
            if o["is_figure"]:
                own.append(o)
                claimed_paths.add(o["path"].replace("\\", "/"))
        fig["outputs"] = own
    unclaimed = [o for o in figure_outputs_declared if o["path"].replace("\\", "/") not in claimed_paths]
    # match by hint / substring
    for fig in figures:
        if fig["outputs"]:
            continue
        matched = []
        for o in list(unclaimed):
            hint = (o.get("figure_hint") or "").strip()
            stem = Path(fig.get("source") or fig["id"]).stem
            path_n = norm_key(o["path"])
            if (hint and (norm_key(hint) == norm_key(fig["id"]) or norm_key(hint) == norm_key(stem))) or \
               (len(norm_key(fig["id"])) >= 3 and norm_key(fig["id"]) in path_n) or \
               (len(norm_key(stem)) >= 3 and norm_key(stem) in path_n):
                matched.append(o)
        for o in matched:
            fig["outputs"].append(o)
            unclaimed.remove(o)
    figs_without = [f for f in figures if not f["outputs"]]
    if not figures and unclaimed:
        for o in list(unclaimed):
            stem = Path(o["path"]).stem
            figures.append({
                "id": slugify(stem), "title": None, "source": None, "source_resolved": None,
                "source_exists": False, "outputs": [], "objects": [], "description": None,
                "source_origin": "$outputs", "discovered": True,
            })
            figures[-1]["outputs"].append(o)
            unclaimed.remove(o)
        figs_without = []
    elif figs_without and unclaimed and len(unclaimed) == len(figs_without):
        for fig, o in zip(figs_without, unclaimed):
            fig["outputs"].append(o)
        unclaimed = []
    unassigned_outputs = unclaimed

    # propose outputs when the case did not name any
    proposed_outputs = []
    for fig in figures:
        if fig["outputs"]:
            continue
        src = fig.get("source") or ""
        src_suffix = Path(src).suffix.lower() if src else ""
        ext = src_suffix if src_suffix in {".svg", ".png", ".jpg", ".jpeg"} else (".svg" if not src_suffix else ".png")
        prop = f"{slugify(Path(src).stem if src else fig['id'])}_unified{ext}"
        o = {"path": prop, "format": ext.lstrip("."), "description": "proposed by figure_series.py because the case did not name an output", "figure_hint": fig["id"], "source": "proposed", "is_figure": True}
        fig["outputs"].append(o)
        proposed_outputs.append({"figure": fig["id"], "path": prop})
        warnings.append(f"figure {fig['id']}: no output filename in input; proposed {prop} (source='proposed', can be overridden with --spec)")

    # --- style ------------------------------------------------------------
    style_raw = extract_style_raw(case, task_text)
    if "style" in spec and isinstance(spec["style"], dict):
        spec_raw = new_style_raw()
        harvest_style_value(spec["style"], "$spec.style", spec_raw)
        style_raw = merge_style_raw(style_raw, spec_raw)

    return {
        "objects": objects,
        "assets": assets,
        "references": references,
        "figures": figures,
        "outputs_all": all_outputs,
        "non_figure_outputs": non_figure_outputs,
        "unassigned_outputs": unassigned_outputs,
        "style_raw": style_raw,
        "warnings": warnings,
        "assumptions": [],
        "origins": {
            "objects": object_origin, "assets": assets_origin, "references": references_origin,
            "figures": figures_origin, "outputs": outputs_origin,
            "discovered": dict(discovered_counts),
        },
    }


# ---------------------------------------------------------------------------
# Style resolution, asset mapping and derived colours
# ---------------------------------------------------------------------------

def resolve_style_base(raw: dict[str, Any], references: list[dict[str, Any]], warnings: list[str], assumptions: list[str]) -> dict[str, Any]:
    font_names = list(raw["font_names"])
    family = font_names[0] if font_names else DEFAULT_FONT
    fallbacks: list[str] = []
    for name in list(raw["font_fallbacks"]) + font_names[1:] + DEFAULT_FALLBACKS:
        name = str(name).strip()
        if not name or name.lower() == family.lower():
            continue
        if name not in fallbacks:
            fallbacks.append(name)
    font_origin = raw["sources"].get("font_names", "built_in_default")
    if not raw["font_names"]:
        assumptions.append("font family was not stated in the input; built-in default 'Arial' is used so the series shares one typeface.")
    elif font_origin.startswith("task.md"):
        assumptions.append(f"font family {family!r} was read from a task.md style line; verify it against the case text.")

    palette = [dict(p) for p in raw["palette"]]
    palette_origin = raw["sources"].get("palette", "built_in_default")
    if not palette:
        # Try reference SVG colours (never the source figures' current colours).
        ref_colors: Counter = Counter()
        ref_svgs = [r for r in references if r.get("exists") and r.get("suffix") == ".svg" and r.get("source_path")]
        for r in ref_svgs:
            try:
                root, _ = parse_svg(Path(r["source_path"]))
                ref_colors.update(collect_svg_colors(root))
            except Exception as exc:
                warnings.append(f"reference SVG {r.get('declared_path')} could not be parsed for colours: {type(exc).__name__}")
        if ref_colors:
            chromatic = [(c, n) for c, n in ref_colors.items() if not is_neutral_color(c)]
            chosen = chromatic if chromatic else list(ref_colors.items())
            chosen.sort(key=lambda t: (-t[1], t[0]))
            for i, (hx, _n) in enumerate(chosen[:8]):
                palette.append({"name": f"ref_{i + 1}", "hex": hx, "source": "derived_from_reference_svg"})
            palette_origin = "derived_from_reference_svg"
            assumptions.append("palette was derived from the supplied reference SVG colour frequencies (top colours).")
    if not palette:
        palette = [dict(p) for p in DEFAULT_PALETTE]
        palette_origin = "built_in_default"
        assumptions.append("no palette or extractable reference colours were supplied; built-in Okabe-Ito colour-blind-safe palette is used for series consistency.")
    else:
        normalised = []
        seen_hex = set()
        for i, entry in enumerate(palette):
            hx = normalize_hex(entry.get("hex"))
            if not hx or hx in seen_hex:
                continue
            seen_hex.add(hx)
            normalised.append({"name": entry.get("name") or f"color_{len(normalised) + 1}", "hex": hx})
        palette = normalised

    background = raw["background"] or DEFAULT_BACKGROUND
    bg_origin = raw["sources"].get("background", "built_in_default")
    if not raw["background"]:
        assumptions.append("background colour was not stated; built-in default '#ffffff' is recorded as a token (the SVG background is not repainted).")
    text_color = raw["text_color"] or DEFAULT_TEXT
    text_origin = raw["sources"].get("text_color", "built_in_default")
    if not raw["text_color"]:
        assumptions.append("text colour was not stated; built-in default '#1a1a1a' is used for label fills.")
    stroke_color = raw["stroke_color"]
    stroke_width = raw["stroke_width_px"] if raw["stroke_width_px"] is not None else DEFAULT_STROKE_WIDTH
    stroke_width_origin = raw["sources"].get("stroke_width_px", "built_in_default")
    if raw["stroke_width_px"] is None:
        assumptions.append("stroke width was not stated; built-in default 1.5 px is used for every explicit stroke.")
    if references:
        raster_refs = [r for r in references if r.get("suffix") in RASTER_EXTS]
        if raster_refs and raw["palette"] == []:
            assumptions.append("raster reference images were not colour-mined (standard library only); their visual palette is not assumed.")
    style = {
        "schema_version": SCHEMA_VERSION,
        "kind": "g01_series_style",
        "fonts": {
            "family": family,
            "fallbacks": fallbacks,
            "size_px": raw["font_size_px"],
            "min_size_px": raw["min_font_size_px"],
            "origin": font_origin if raw["font_names"] else "built_in_default",
        },
        "palette": palette,
        "palette_origin": palette_origin,
        "tokens": {
            "background": background, "text": text_color,
            "stroke": stroke_color,
            "origin": {"background": bg_origin, "text": text_origin, "stroke": raw["sources"].get("stroke_color", "not_stated")},
        },
        "strokes": {
            "width_px": stroke_width,
            "color": stroke_color,
            "linecap": raw["linecap"],
            "linejoin": raw["linejoin"],
            "origin": stroke_width_origin,
        },
        "icons": {
            "style": raw["icon_style"],
            "rule": "Reuse the supplied asset files mapped in asset_map.json (same shape, proportions and internal details); do not redraw them as generic icons or add new icon styles.",
            "origin": raw["sources"].get("icon_style", "not_stated"),
        },
        "object_colors": {},
        "color_aliases": {},
        "color_alias_origins": {},
        "recolor_policy": "alias_then_nearest",
        "allow_nearest_recolor": True,
        "canvas": raw["canvas"],
        "notes": [n["text"] for n in raw["notes"]],
        "note_sources": [n["source"] for n in raw["notes"]],
        "assumptions": assumptions,
        "sources": dict(raw["sources"]),
        "reuse": {
            "new_figures": "Reuse this file unchanged for every figure in the series. For a new figure, put it in a case/spec, re-run plan, then apply-svg with this style_config.json. Keep applying the same font family, palette, stroke width and object colour rules; inspect audit output before delivery.",
            "color_mapping": "color_aliases maps source colours found in the series to canonical palette/token colours; new out-of-palette colours are mapped to the nearest palette token under alias_then_nearest and recorded in the apply report.",
            "asset_mapping": "asset_map.json binds each object id to one supplied asset file, with counts/orientation/node counts per figure; reuse the same binding for added or replaced figures.",
        },
    }
    return style


def resolve_asset_hrefs(assets: list[dict[str, Any]], out_dir: Path, warnings: list[str]) -> None:
    used = set()
    for asset in assets:
        if asset.get("role") == "reference":
            continue
        suffix = asset.get("suffix") or Path(str(asset.get("declared_path") or "")).suffix.lower() or ".bin"
        base = slugify(asset["id"])[:60] or "asset"
        href = f"assets/{base}{suffix}"
        n = 2
        while href in used:
            href = f"assets/{base}-{n}{suffix}"
            n += 1
        used.add(href)
        asset["href"] = href
        asset["delivery_path"] = posix_path(out_dir / href)
        # Materialise inline SVG assets into the output assets directory.
        if asset.get("source_kind") == "inline" and asset.get("inline_svg"):
            target = out_dir / href
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(asset["inline_svg"], encoding="utf-8", newline="\n")
            asset["exists"] = True
            asset["source_path"] = posix_path(target)
            asset["bytes"] = target.stat().st_size
            asset["sha256"] = sha256_file(target)
            asset["source_kind"] = "inline_materialised"
        if not asset.get("exists") and asset.get("source_kind") != "inline":
            warnings.append(f"asset {asset['id']!r} declared at {asset.get('declared_path')!r} was not found in the input; its mapping is recorded but icon references cannot be applied until the file exists.")


def map_objects_to_assets(objects: list[dict[str, Any]], assets: list[dict[str, Any]]) -> dict[str, Any]:
    report: dict[str, Any] = {"unmapped_objects": [], "ambiguous": [], "unreferenced_assets": [], "mappings": []}
    asset_keys: list[tuple[dict[str, Any], set[str]]] = []
    for asset in assets:
        if asset.get("role") != "asset":
            continue
        keys = set()
        for v in [asset["id"], asset["name"], Path(str(asset.get("source_path") or asset.get("declared_path") or "")).stem]:
            if v:
                keys.add(norm_key(v))
                keys.add(slugify(v))
        asset_keys.append((asset, keys))

    def obj_keys(obj: dict[str, Any]) -> set[str]:
        keys = set()
        for v in [obj["id"], obj["name"], obj.get("label")]:
            if v:
                keys.add(norm_key(v))
                keys.add(slugify(v))
        return keys

    used_assets: set[str] = set()
    for obj in objects:
        okeys = obj_keys(obj)
        candidates: list[tuple[int, str, dict[str, Any]]] = []
        hint = obj.get("asset_hint")
        if hint:
            hn = norm_key(hint)
            hbase = norm_key(Path(str(hint).replace("\\", "/")).stem)
            for asset, keys in asset_keys:
                if hn in keys or (hbase and hbase in keys) or norm_key(asset["id"]) == hn:
                    candidates.append((100, "explicit object.asset field", asset))
        for asset, keys in asset_keys:
            aobjs = asset.get("objects") or []
            if any(norm_key(x) in okeys or slugify(x) in okeys for x in aobjs):
                candidates.append((90, "explicit asset.objects list", asset))
        for asset, keys in asset_keys:
            if any(s == 100 for s, _b, a in candidates if a["id"] == asset["id"]):
                continue
            hay = " ".join([asset["id"], asset["name"], str(asset.get("description") or ""), str(asset.get("declared_path") or "")]).lower()
            hay_norm = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", hay)
            for token in {norm_key(obj["id"]), norm_key(obj["name"])}:
                if len(token) >= 3 and (token in hay_norm.replace(" ", "_") or token.replace("_", " ") in hay_norm):
                    candidates.append((50 + min(len(token), 10), "name/description match", asset))
                    break
        if not candidates:
            report["unmapped_objects"].append({"object": obj["id"], "name": obj["name"], "asset_hint": hint})
            continue
        best_score = max(c[0] for c in candidates)
        best = [c for c in candidates if c[0] == best_score]
        # de-duplicate same asset at same tier
        uniq = OrderedDict()
        for score, basis, asset in best:
            uniq.setdefault(asset["id"], (score, basis, asset))
        if len(uniq) > 1:
            report["ambiguous"].append({"object": obj["id"], "candidates": [{"asset": a["id"], "basis": b} for _s, b, a in uniq.values()]})
            continue
        score, basis, asset = next(iter(uniq.values()))
        obj["asset_id"] = asset["id"]
        obj["asset_href"] = asset.get("href")
        obj["asset_source_path"] = asset.get("source_path")
        obj["match_basis"] = basis
        obj["match_confidence"] = "high" if score >= 90 else "medium"
        used_assets.add(asset["id"])
        report["mappings"].append({"object": obj["id"], "asset": asset["id"], "basis": basis, "confidence": obj["match_confidence"]})
    report["unreferenced_assets"] = [
        {"asset": a["id"], "name": a["name"]} for a in assets
        if a.get("role") == "asset" and a["id"] not in used_assets
    ]
    return report


def finalize_colors(style: dict[str, Any], raw: dict[str, Any], objects: list[dict[str, Any]], figures: list[dict[str, Any]], spec: dict[str, Any], warnings: list[str], assumptions: list[str]) -> None:
    obj_lookup: dict[str, str] = {}
    for obj in objects:
        for k in [obj["id"], obj["name"], obj.get("label")]:
            if k:
                obj_lookup[norm_key(k)] = obj["id"]
                obj_lookup[slugify(k)] = obj["id"]
    palette_names = {norm_key(p["name"]): p["hex"] for p in style["palette"]}
    tokens = style["tokens"]
    allowed = {p["hex"] for p in style["palette"]} | {tokens["background"], tokens["text"]}
    if tokens.get("stroke"):
        allowed.add(tokens["stroke"])

    def resolve_target(value: str) -> Optional[str]:
        hx = parse_color(value)
        if hx:
            return hx
        val = str(value).strip()
        low = norm_key(val)
        if low in palette_names:
            return palette_names[low]
        if low in {"background", "bg"}:
            return tokens["background"]
        if low in {"text", "foreground", "font"}:
            return tokens["text"]
        if low in {"stroke", "outline", "line"}:
            return tokens.get("stroke")
        return None

    # object colours (explicit / semantic)
    for key, spec_val in raw["object_colors"].items():
        target = resolve_target(spec_val["value"])
        oid = obj_lookup.get(norm_key(key)) or obj_lookup.get(slugify(key))
        if target and oid:
            style["object_colors"][oid] = target
            style["color_alias_origins"][f"object:{oid}"] = spec_val["source"]
            allowed.add(target)
        elif target:
            style["object_colors"][str(key)] = target
            style["color_alias_origins"][f"object:{key}"] = spec_val["source"]
            allowed.add(target)
            warnings.append(f"object colour key {key!r} did not match an extracted object id/name; kept verbatim in style_config.object_colors.")
        else:
            warnings.append(f"object colour target for {key!r} could not be resolved to a hex colour or palette token: {spec_val['value']!r}")

    # explicit aliases
    for old, spec_val in raw["aliases"].items():
        target = resolve_target(spec_val["value"])
        if target:
            style["color_aliases"][old] = target
            style["color_alias_origins"][old] = spec_val["source"]
        else:
            warnings.append(f"colour alias {old} -> {spec_val['value']!r} could not be resolved; alias ignored.")

    # derived aliases from source SVGs (injective mapping for chromatic colours)
    used: Counter = Counter()
    for fig in figures:
        src = fig.get("source_resolved")
        if src and Path(src).suffix.lower() == ".svg" and Path(src).is_file():
            try:
                root, _ = parse_svg(Path(src))
                used.update(collect_svg_colors(root))
            except Exception as exc:
                warnings.append(f"source SVG {fig.get('source')} could not be parsed for colour derivation: {type(exc).__name__}")
    token_hexes = {tokens["background"], tokens["text"]} | ({tokens["stroke"]} if tokens.get("stroke") else set())
    chromatic_pool = [p["hex"] for p in style["palette"] if p["hex"] not in token_hexes]
    if not chromatic_pool:
        chromatic_pool = [p["hex"] for p in style["palette"]]
    assigned_targets: set[str] = set(style["color_aliases"].values()) | set(style["object_colors"].values())
    derived = 0
    for old, count in sorted(used.items(), key=lambda kv: (-kv[1], kv[0])):
        if old in style["color_aliases"] or old in allowed:
            continue
        if is_neutral_color(old):
            neutral_candidates = [tokens["text"], tokens["background"]]
            if tokens.get("stroke"):
                neutral_candidates.insert(1, tokens["stroke"])
            target = min(neutral_candidates, key=lambda c: rgb_distance(old, c))
            basis = "derived:neutral_to_nearest_token"
        else:
            free = [c for c in chromatic_pool if c not in assigned_targets]
            if free:
                target = free[0]
                basis = "derived:chromatic_in_order_of_usage"
            else:
                target = min(chromatic_pool, key=lambda c: rgb_distance(old, c))
                basis = "derived:nearest_palette_after_pool_exhausted"
            assigned_targets.add(target)
        style["color_aliases"][old] = target
        style["color_alias_origins"][old] = basis
        allowed.add(target)
        derived += 1
    # aliases' targets are allowed output colours
    allowed |= set(style["color_aliases"].values())
    style["allowed_colors"] = sorted(allowed)
    policy = spec.get("recolor_policy")
    if policy is None and isinstance(raw.get("_recolor_policy"), str):
        policy = raw["_recolor_policy"]
    if policy not in (None, "alias_only", "alias_then_nearest"):
        warnings.append(f"recolor_policy {policy!r} is not recognised; using alias_then_nearest.")
        policy = None
    style["recolor_policy"] = policy or "alias_then_nearest"
    style["allow_nearest_recolor"] = style["recolor_policy"] != "alias_only"
    style["color_mapping_summary"] = {
        "source_colors_seen_in_svgs": len(used),
        "explicit_or_semantic_aliases": len(style["color_aliases"]) - derived,
        "derived_aliases": derived,
        "policy": style["recolor_policy"],
    }
    if derived:
        style["reuse"]["color_mapping"] = (
            "color_aliases maps source colours found in the series to canonical palette/token colours "
            f"({derived} derived from the supplied source SVGs; {len(style['color_aliases']) - derived} explicit). "
            "Unseen colours are mapped by the recolor_policy and every change is recorded in the apply report."
        )


def build_asset_map(model: dict[str, Any], style: dict[str, Any], object_assets: dict[str, Any], case_id: str) -> dict[str, Any]:
    objects = model["objects"]
    assets = model["assets"]
    references = model["references"]
    figures = model["figures"]
    asset_by_id = {a["id"]: a for a in assets}
    obj_by_id = {o["id"]: o for o in objects}
    obj_lookup: dict[str, str] = {}
    for obj in objects:
        for k in [obj["id"], obj["name"], obj.get("label")]:
            if k:
                obj_lookup[norm_key(k)] = obj["id"]
                obj_lookup[slugify(k)] = obj["id"]

    fig_summaries = []
    unknown_refs = []
    for fig in figures:
        raw_objs = fig.get("objects") or []
        explicit = bool(raw_objs)
        resolved_ids: list[str] = []
        if explicit:
            for ref in raw_objs:
                oid = obj_lookup.get(norm_key(ref)) or obj_lookup.get(slugify(ref))
                if oid:
                    if oid not in resolved_ids:
                        resolved_ids.append(oid)
                else:
                    unknown_refs.append({"figure": fig["id"], "ref": ref})
        else:
            for obj in objects:
                if obj.get("figures"):
                    if any(norm_key(x) in {norm_key(fig["id"]), norm_key(fig["title"] or "")} for x in obj["figures"]):
                        resolved_ids.append(obj["id"])
                else:
                    resolved_ids.append(obj["id"])
        fig_objects = []
        for oid in resolved_ids:
            obj = obj_by_id[oid]
            counts = obj.get("counts_by_figure") or {}
            count_for = None
            for k, v in counts.items():
                if norm_key(k) in {norm_key(fig["id"]), norm_key(fig["title"] or "")}:
                    count_for = v
                    break
            if count_for is None:
                count_for = obj.get("count")
            fig_objects.append({
                "id": oid, "name": obj["name"], "label": obj.get("label"),
                "count": count_for,
                "count_scope": "figure" if count_for is not None else "unspecified",
                "counts_by_figure": counts,
                "node_count": obj.get("node_count"),
                "orientation": obj.get("orientation"),
                "description": obj.get("description"),
                "asset_id": obj.get("asset_id"),
                "asset_href": obj.get("asset_href"),
                "asset_source_path": obj.get("asset_source_path"),
                "match_basis": obj.get("match_basis"),
            })
        fig_summaries.append({
            "id": fig["id"],
            "title": fig.get("title"),
            "description": fig.get("description"),
            "source": fig.get("source"),
            "source_resolved": fig.get("source_resolved"),
            "source_exists": fig.get("source_exists"),
            "source_format": (Path(fig.get("source") or "").suffix.lower().lstrip(".") or None),
            "objects": resolved_ids,
            "objects_explicit": explicit,
            "objects_inferred": not explicit,
            "object_details": fig_objects,
            "outputs": [
                {"path": o["path"], "format": o.get("format"), "source": o.get("source"), "description": o.get("description")}
                for o in fig["outputs"]
            ],
        })

    map_objects = []
    for obj in objects:
        map_objects.append({
            "id": obj["id"], "name": obj["name"], "label": obj.get("label"),
            "count": obj.get("count"), "counts_by_figure": obj.get("counts_by_figure") or {},
            "node_count": obj.get("node_count"), "orientation": obj.get("orientation"),
            "description": obj.get("description"), "asset_hint": obj.get("asset_hint"),
            "asset_id": obj.get("asset_id"), "asset_href": obj.get("asset_href"),
            "asset_source_path": obj.get("asset_source_path"),
            "match_basis": obj.get("match_basis"), "match_confidence": obj.get("match_confidence"),
            "figures": [f["id"] for f in fig_summaries if obj["id"] in f["objects"]],
            "color": style["object_colors"].get(obj["id"]),
            "source": obj.get("source"),
        })

    map_assets = []
    for a in assets:
        entry = {k: a.get(k) for k in (
            "id", "name", "role", "declared_path", "source_path", "exists", "source_kind", "media_type",
            "suffix", "bytes", "sha256", "description", "objects", "href", "delivery_path", "source",
        )}
        entry["mapped_objects"] = [m["object"] for m in object_assets.get("mappings", []) if m["asset"] == a["id"]]
        map_assets.append(entry)

    map_refs = []
    for r in references:
        map_refs.append({k: r.get(k) for k in ("id", "name", "role", "declared_path", "source_path", "exists", "source_kind", "media_type", "suffix", "bytes", "sha256", "description", "source")})

    declared_outputs = [
        {"path": o["path"], "format": o.get("format"), "source": o.get("source"), "description": o.get("description"), "figure": o.get("figure_hint")}
        for o in model["outputs_all"] if o.get("is_figure")
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "g01_asset_map",
        "case_id": case_id,
        "objects": map_objects,
        "assets": map_assets,
        "references": map_refs,
        "figures": fig_summaries,
        "declared_expected_outputs": declared_outputs,
        "non_figure_outputs": [
            {"path": o["path"], "format": o.get("format"), "source": o.get("source")} for o in model["non_figure_outputs"]
        ],
        "unassigned_outputs": [
            {"path": o["path"], "format": o.get("format"), "source": o.get("source")} for o in model["unassigned_outputs"]
        ],
        "mapping_report": {
            "unmapped_objects": object_assets.get("unmapped_objects", []),
            "ambiguous": object_assets.get("ambiguous", []),
            "unreferenced_assets": object_assets.get("unreferenced_assets", []),
            "mappings": object_assets.get("mappings", []),
            "unknown_object_refs": unknown_refs,
        },
        "reuse_rules": [
            "An object id maps to exactly one supplied asset via asset_id/asset_href; reuse that asset for every figure in which the object appears.",
            "Per-figure object lists and counts come from the case (objects_inferred=true means the figure did not name objects and the series inventory is listed for reference).",
            "Do not add, remove, merge, rotate or duplicate objects or nodes; do not redraw a mapped asset.",
            "Keep this file with style_config.json; a new or replaced figure reuses both and is re-audited.",
        ],
    }


# ---------------------------------------------------------------------------
# Image plan: routing + constrained prompts
# ---------------------------------------------------------------------------

def classify_figure_routes(fig: dict[str, Any], out_dir: Path, probe: dict[str, Any], image_tool: Optional[dict[str, Any]], tool_choice: dict[str, Any], renderer_state: dict[str, Any]) -> list[dict[str, Any]]:
    src = fig.get("source_resolved") or fig.get("source")
    src_suffix = Path(str(src or "")).suffix.lower()
    routes = []
    for o in fig["outputs"]:
        path = o["path"]
        ext = Path(path).suffix.lower()
        rec = {
            "output": path,
            "output_abs": posix_path(out_abs(out_dir, path)),
            "format": ext.lstrip("."),
            "output_source": o.get("source"),
            "route": None,
            "status": None,
        }
        if ext == ".svg":
            if src_suffix == ".svg":
                rec["route"] = "editable_svg"
                rec["status"] = "ready_apply_svg" if fig.get("source_exists") else "blocked_source_missing"
            elif src_suffix in RASTER_EXTS:
                rec["route"] = "redraw_to_svg"
                rec["status"] = "ready_for_agent_redraw" if image_tool else ("blocked_tool_not_declared" if tool_choice.get("requested") else "blocked_missing_image_tool")
            else:
                rec["route"] = "author_new_svg"
                rec["status"] = "manual_new_svg_required"
        elif ext in RASTER_EXTS:
            if src_suffix == ".svg":
                rec["route"] = "rasterize_svg"
                rec["status"] = "ready_renderer" if renderer_state.get("available") else "blocked_missing_renderer"
            elif src_suffix in RASTER_EXTS or not src_suffix:
                rec["route"] = "image_tool"
                if image_tool:
                    rec["status"] = "ready_for_agent_call"
                elif tool_choice.get("requested"):
                    rec["status"] = "blocked_tool_not_declared"
                else:
                    rec["status"] = "blocked_missing_image_tool"
            else:
                rec["route"] = "image_tool"
                rec["status"] = "ready_for_agent_call" if image_tool else ("blocked_tool_not_declared" if tool_choice.get("requested") else "blocked_missing_image_tool")
        elif ext in {".pdf", ".eps"}:
            rec["route"] = "export_vector"
            rec["status"] = "manual_or_external_tool_required"
        else:
            rec["route"] = "unknown_format"
            rec["status"] = "needs_agent_review"
        routes.append(rec)
    return routes


def _object_prompt_lines(fig_objects: list[dict[str, Any]], inferred: bool) -> list[str]:
    lines = []
    for o in fig_objects:
        bits = [f"- {o['name']} (id: {o['id']})"]
        if o.get("count") is not None:
            bits.append(f"count = {o['count']}")
        if o.get("node_count") is not None:
            bits.append(f"nodes = {o['node_count']}")
        if o.get("orientation"):
            bits.append(f"orientation = {o['orientation']}")
        if o.get("description"):
            bits.append(f"meaning: {truncate(o['description'], 160)}")
        if o.get("asset_id"):
            bits.append(f"must reuse asset '{o['asset_id']}' ({o.get('asset_href') or o.get('asset_source_path')})")
        lines.append("; ".join(bits) + ".")
    if inferred and lines:
        lines.append("(This object list is the series-level inventory because the case did not list per-figure objects. Apply the constraints only to the objects actually present in the supplied source figure; do not add or remove objects.)")
    return lines


def build_series_prompt(fig: dict[str, Any], fig_objects: list[dict[str, Any]], inferred: bool, style: dict[str, Any], request_output: str, route: str, source_desc: str) -> str:
    ext = Path(request_output).suffix.lower()
    is_svg = ext == ".svg"
    lines = []
    if route == "redraw_to_svg":
        lines.append("Redraw the supplied scientific figure as an editable vector (SVG) figure for a multi-figure series.")
        lines.append("If the available image tool cannot emit a genuine editable SVG, do not pretend it did: stop and report that limitation for this output.")
    elif is_svg:
        lines.append("Produce an editable vector (SVG) figure for a multi-figure scientific series, preserving every object and relation of the supplied figure.")
    else:
        lines.append("Edit the supplied figure (or generate the requested new figure) as one image in a scientific figure series. Output exactly one image file.")
    lines.append("")
    lines.append(f"FIGURE: {fig['id']}" + (f" — {fig['title']}" if fig.get("title") else ""))
    if fig.get("description"):
        lines.append(f"FIGURE BRIEF: {truncate(fig['description'], 600)}")
    lines.append(f"SOURCE: {source_desc}")
    lines.append("")
    if fig_objects:
        lines.append("OBJECTS (must match exactly; do not add, remove, merge, duplicate or rotate them):")
        lines.extend(_object_prompt_lines(fig_objects, inferred))
    else:
        lines.append("OBJECTS: the case did not provide an extractable object list for this figure; preserve exactly the objects visible in the source figure. Do not invent objects or icons.")
    lines.append("")
    assets_used = [o for o in fig_objects if o.get("asset_id")]
    if assets_used:
        lines.append("ASSETS (reuse the supplied files; keep their shape, proportions and internal details; do not replace them with generic icons):")
        for o in assets_used:
            lines.append(f"- {o['name']} -> {o.get('asset_id')} at {o.get('asset_href') or o.get('asset_source_path')}; source: {o.get('asset_source_path')}")
    else:
        lines.append("ASSETS: no object-asset mapping was extractable from the case. Do not invent icon assets; keep the original iconography of the source figure.")
    lines.append("")
    lines.append("STYLE (must be identical across every figure in this series):")
    lines.append(f"- font family: {style['fonts']['family']} (fallbacks: {', '.join(style['fonts']['fallbacks'])}); do not use any other typeface for labels.")
    if style["fonts"].get("size_px"):
        lines.append(f"- font size: {format_number(style['fonts']['size_px'])} px where the source figure does not specify a role-specific size.")
    lines.append("- palette: " + "; ".join(f"{p['name']} {p['hex']}" for p in style["palette"]))
    lines.append(f"- background: {style['tokens']['background']}; text/label colour: {style['tokens']['text']}")
    if style["tokens"].get("stroke"):
        lines.append(f"- stroke colour: {style['tokens']['stroke']}")
    lines.append(f"- stroke width: {format_number(style['strokes']['width_px'])} px for every outline/stroke"
                 + (f"; linecap {style['strokes']['linecap']}" if style["strokes"].get("linecap") else "")
                 + (f"; linejoin {style['strokes']['linejoin']}" if style["strokes"].get("linejoin") else ""))
    if style.get("icons", {}).get("style"):
        lines.append(f"- icon style: {style['icons']['style']}")
    lines.append(f"- icon rule: {style['icons']['rule']}")
    if style.get("object_colors"):
        lines.append("- object colours: " + "; ".join(f"{k} = {v}" for k, v in style["object_colors"].items()))
    for note in style.get("notes", [])[:12]:
        lines.append(f"- stated rule: {truncate(note, 260)}")
    lines.append("")
    lines.append("PRESERVE / HARD CONSTRAINTS:")
    lines.append("- Preserve all scientific content: object identities, counts, positions/order, orientation (left-to-right / top-to-bottom as in the source), node counts, connections/arrows, axes, ticks, units, scale bars and every text label exactly as in the source figure.")
    lines.append("- Change only typography, palette, stroke weight and icon rendering as specified above. Do not add, remove, move or rotate scientific objects; do not invent data points, nodes, labels, legends or watermarks.")
    lines.append("- Do not crop, flip, mirror or change the aspect ratio; keep the layout/reading direction of the source figure.")
    lines.append("- Do not change any label text or language; this task is about style and asset reuse only.")
    if is_svg:
        lines.append("- Output must be genuine editable SVG text/markup (not a raster image wrapped in an SVG shell).")
    else:
        lines.append(f"- Output must be a real {ext.lstrip('.').upper() or 'image'} image file, not a prompt, placeholder or description.")
    lines.append("")
    lines.append(f"OUTPUT: one file at {request_output}. Do not output extra images or markdown.")
    return "\n".join(lines)


def build_image_plan(model: dict[str, Any], style: dict[str, Any], asset_map: dict[str, Any], routes_by_fig: dict[str, list[dict[str, Any]]], probe: dict[str, Any], image_tool: Optional[dict[str, Any]], tool_choice: dict[str, Any], renderer_state: dict[str, Any], case_id: str, out_dir: Path) -> dict[str, Any]:
    requests = []
    svg_actions = []
    render_actions = []
    for fig in asset_map["figures"]:
        routes = routes_by_fig.get(fig["id"], [])
        for r in routes:
            out_rel = r["output"]
            out_abs_path = r["output_abs"]
            if r["route"] == "editable_svg":
                action = {
                    "action": "apply-svg",
                    "figure": fig["id"],
                    "source": fig.get("source_resolved") or fig.get("source"),
                    "source_exists": fig.get("source_exists"),
                    "output": out_rel,
                    "output_abs": out_abs_path,
                    "status": r["status"],
                    "command": (
                        "python -B /skills/weekly-skill/scripts/figure_series.py apply-svg "
                        f"--svg {shell_quote(str(fig.get('source_resolved') or fig.get('source') or ''))} "
                        f"--out {shell_quote(str(out_abs_path))} "
                        f"--style {shell_quote(str(out_dir / 'style_config.json'))} "
                        f"--asset-map {shell_quote(str(out_dir / 'asset_map.json'))} "
                        f"--out-dir {shell_quote(str(out_dir))}"
                    ),
                    "notes": "Deterministic editable-SVG route; no image model is needed for this output. The apply report proves non-target structure is unchanged.",
                }
                svg_actions.append(action)
            elif r["route"] == "rasterize_svg":
                candidates = list(renderer_state.get("local", [])) + [{"name": t["name"], "kind": "declared_in_resources", "available": True, "declared": True} for t in renderer_state.get("declared", [])]
                chosen = renderer_state.get("local", [None])[0] if renderer_state.get("local") else (renderer_state.get("declared", [None])[0] if renderer_state.get("declared") else None)
                cmd = None
                if renderer_state.get("local"):
                    cmd = renderer_state["local"][0]["command"].replace("INPUT.svg", str(fig.get("source_resolved") or "")).replace("OUTPUT.png", str(out_abs_path))
                render_actions.append({
                    "action": "rasterize-svg",
                    "figure": fig["id"],
                    "source_svg": fig.get("source_resolved") or fig.get("source"),
                    "output": out_rel, "output_abs": out_abs_path,
                    "status": r["status"],
                    "candidates": candidates,
                    "suggested_command": cmd,
                    "notes": "Rasterize the styled editable SVG with a real renderer; do not use an image-generation model to fake a faithful preview, and do not hand-edit PNG metadata.",
                })
            elif r["route"] in ("image_tool", "redraw_to_svg"):
                src_desc = f"{fig.get('source_resolved') or fig.get('source')}" if fig.get("source") else "no source figure supplied — create the requested figure using only the listed objects/assets and stated style"
                prompt = build_series_prompt(fig, fig["object_details"], fig["objects_inferred"], style, out_abs_path, r["route"], src_desc)
                inputs = []
                if fig.get("source"):
                    inputs.append({"role": "source_figure", "path": fig.get("source_resolved") or fig.get("source"), "exists": bool(fig.get("source_exists"))})
                for o in fig["object_details"]:
                    if o.get("asset_source_path") or o.get("asset_href"):
                        inputs.append({"role": "asset", "object": o["id"], "asset": o.get("asset_id"), "path": o.get("asset_source_path") or o.get("asset_href"), "exists": bool(o.get("asset_source_path") and Path(o["asset_source_path"]).exists())})
                for ref in asset_map.get("references", []):
                    inputs.append({"role": "style_reference", "path": ref.get("source_path") or ref.get("declared_path"), "exists": bool(ref.get("exists"))})
                blocked_by = []
                if fig["objects_inferred"] and not fig["object_details"]:
                    blocked_by.append("no_objects")
                if not image_tool:
                    blocked_by.append(tool_choice.get("reason", "no image tool declared"))
                request = {
                    "request_id": f"{fig['id']}--{slugify(Path(out_rel).stem)}",
                    "figure": fig["id"],
                    "type": "redraw_to_svg" if r["route"] == "redraw_to_svg" else "image_edit" if fig.get("source") else "image_generate",
                    "output": out_rel,
                    "output_abs": out_abs_path,
                    "format": r["format"],
                    "route": r["route"],
                    "status": "ready_for_agent_call" if not blocked_by else ("blocked_tool_not_declared" if tool_choice.get("requested") else "blocked_missing_image_tool"),
                    "blocked_by": blocked_by,
                    "tool": ({
                        "name": image_tool["name"], "type": image_tool.get("type"), "roles": image_tool.get("roles"),
                        "declared_in_resources": True, "resources_yaml": probe.get("path"),
                        "probe": image_tool.get("probe"), "invocation": "The agent must call this tool through the runtime's actual interface. This script does not execute it.",
                    } if image_tool else None),
                    "tool_choice": tool_choice,
                    "inputs": inputs,
                    "prompt": prompt,
                    "negative_constraints": [
                        "no extra, missing, merged, duplicated or rotated scientific objects",
                        "no invented assets, icons, data points or labels",
                        "no change to text, language, axes, units, scale or reading direction",
                        "no raster image wrapped in SVG when SVG output is requested",
                        "no watermark, caption or extra panel",
                    ],
                    "post_checks": [
                        "Confirm the output file exists, is non-empty and is a real image of the requested format.",
                        "Compare objects, counts, orientation and node counts with asset_map.json and the source figure.",
                        "Check fonts, palette, stroke width and icon references against style_config.json.",
                        "Run: python -B /skills/weekly-skill/scripts/figure_series.py audit --case /input/case.json --out /app/output",
                    ],
                }
                requests.append(request)
            elif r["route"] == "author_new_svg":
                svg_actions.append({
                    "action": "author-svg", "figure": fig["id"], "output": out_rel, "output_abs": out_abs_path,
                    "status": "manual_new_svg_required",
                    "notes": "No editable SVG source exists and the requested output is SVG. Author it manually from the stated objects/style (or with an image tool only if it can emit genuine SVG); then run audit. Style/asset configs must still be reused.",
                })
            elif r["route"] == "export_vector":
                render_actions.append({"action": "export-vector", "figure": fig["id"], "output": out_rel, "output_abs": out_abs_path, "status": r["status"], "notes": "Vector export needs a real converter (e.g. cairosvg/inkscape); the skill does not fake PDF/EPS exports."})
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "g01_image_plan",
        "case_id": case_id,
        "resources": probe,
        "tool_choice": tool_choice,
        "renderers": renderer_state,
        "requests": requests,
        "svg_actions": svg_actions,
        "render_actions": render_actions,
        "notes": [
            "This file is a call plan, not evidence that any image was generated. Only a real runtime tool call and its saved output count.",
            "When no image generation/editing tool is declared in environment/resources.yaml, image requests stay blocked_missing_image_tool; deliver the deterministic editable-SVG route and record the limitation instead of inventing an image.",
            "Prompts contain only objects/assets/style extracted from the input (or a documented built-in default recorded in style_config.assumptions).",
        ],
    }


# ---------------------------------------------------------------------------
# apply-svg: deterministic style/asset application with structure proof
# ---------------------------------------------------------------------------

def _new_apply_state() -> dict[str, Any]:
    return {
        "changes": [],
        "warnings": [],
        "errors": [],
        "uncertainties": [],
        "unparsed_colors": [],
        "skipped_color_changes": [],
        "asset_copies": [],
        "asset_bindings": [],
        "origin_to_target": {},
        "target_to_origins": {},
        "collisions": [],
    }


def _record_change(state: dict[str, Any], where: str, prop: str, old: Any, new: Any, basis: str) -> None:
    if old == new:
        return
    if len(state["changes"]) < 2000:
        state["changes"].append({"where": where, "prop": prop, "from": old, "to": new, "basis": basis})


def apply_style_to_svg(svg_path: Path, out_path: Path, style: dict[str, Any], asset_map: Optional[dict[str, Any]], out_dir: Path, copy_assets: bool = True) -> tuple[dict[str, Any], int]:
    svg_path = Path(svg_path)
    out_path = Path(out_path)
    out_dir = Path(out_dir)
    state = _new_apply_state()
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "kind": "g01_apply_report",
        "source": posix_path(svg_path),
        "output": posix_path(out_path),
        "status": "fail",
    }
    if not svg_path.is_file():
        state["errors"].append(f"source SVG not found: {svg_path}")
        report.update({"errors": state["errors"], "status": "fail"})
        return report, 2
    try:
        root, original_bytes = parse_svg(svg_path)
    except Exception as exc:
        state["errors"].append(f"source SVG could not be parsed: {type(exc).__name__}: {exc}")
        report.update({"errors": state["errors"], "status": "fail"})
        return report, 2
    register_svg_namespaces(original_bytes)
    before_snap = svg_snapshot(root)
    parents = build_parents(root)
    asset_map = asset_map or {"objects": [], "assets": [], "references": []}

    fonts = style.get("fonts", {})
    strokes = style.get("strokes", {})
    tokens = style.get("tokens", {})
    font_family = fonts.get("family") or DEFAULT_FONT
    fallbacks = fonts.get("fallbacks") or DEFAULT_FALLBACKS
    canonical_font = format_font_family(font_family, fallbacks)
    font_size_px = fonts.get("size_px")
    stroke_width = strokes.get("width_px")
    stroke_width_s = format_number(stroke_width) if stroke_width is not None else None
    linecap = strokes.get("linecap")
    linejoin = strokes.get("linejoin")
    aliases = style.get("color_aliases", {}) or {}
    object_colors = style.get("object_colors", {}) or {}
    policy = style.get("recolor_policy", "alias_then_nearest")
    palette_hexes = {p["hex"] for p in style.get("palette", []) if p.get("hex")}
    allowed = set(palette_hexes)
    for key in ("background", "text", "stroke"):
        if tokens.get(key):
            allowed.add(tokens[key])
    allowed |= set(aliases.values()) | set(object_colors.values())
    allowed = {normalize_hex(c) or c for c in allowed}

    def map_color(value: Any, obj: Optional[str], prop: str, loc: str) -> Optional[str]:
        if value is None:
            return None
        raw = str(value).strip()
        low = raw.lower()
        if not raw or low in {"none", "transparent", "currentcolor", "inherit", "initial", "unset"} or low.startswith("url("):
            return None
        hx = parse_color(raw)
        if hx is None:
            if raw not in state["unparsed_colors"]:
                state["unparsed_colors"].append(raw)
            return None
        target: Optional[str] = None
        basis: Optional[str] = None
        if obj and prop in ("fill", "stroke") and obj in object_colors:
            target, basis = object_colors[obj], "object_colors"
        elif hx in aliases:
            target, basis = aliases[hx], "color_alias"
        elif hx in allowed:
            return None
        elif policy == "alias_only":
            state["skipped_color_changes"].append({"where": loc, "prop": prop, "from": hx, "reason": "not in palette and recolor_policy=alias_only"})
            return None
        else:
            pool = sorted(allowed)
            target = min(pool, key=lambda c: (rgb_distance(hx, c), c))
            basis = "nearest_palette"
            state["origin_to_target"][hx] = target
            origins = state["target_to_origins"].setdefault(target, [])
            if hx not in origins:
                origins.append(hx)
            if len(origins) > 1 and len(state["collisions"]) < 40:
                state["collisions"].append({"target": target, "sources": sorted(origins)})
        if target and target != hx:
            if len(state["changes"]) < 2000:
                state["changes"].append({"where": loc, "prop": prop, "from": hx, "to": target, "basis": basis})
            return target
        return None

    def rewrite_value(prop: str, value: Any, obj: Optional[str], loc: str) -> Optional[str]:
        low = prop.lower()
        if low in ("fill", "stroke", "stop-color"):
            return map_color(value, obj if low != "stop-color" else None, low, loc)
        if low == "color":
            return map_color(value, obj, "color", loc)
        if low == "stroke-width":
            if stroke_width_s is None:
                return None
            return stroke_width_s
        if low == "stroke-linecap":
            return linecap if linecap else None
        if low == "stroke-linejoin":
            return linejoin if linejoin else None
        if low == "font-family":
            return canonical_font
        if low == "font-size":
            return format_number(font_size_px) if font_size_px is not None else None
        return None

    def rewrite_decls(style_text: str, obj: Optional[str], loc: str) -> str:
        parts = []
        for raw_part in str(style_text).split(";"):
            if not raw_part.strip():
                continue
            if ":" not in raw_part:
                parts.append(raw_part.strip())
                continue
            key, val = raw_part.split(":", 1)
            key_s = key.strip()
            val_s = val.strip()
            new = rewrite_value(key_s, val_s, obj, loc)
            if new is not None and new != val_s:
                if len(state["changes"]) < 2000:
                    state["changes"].append({"where": loc, "prop": key_s.lower(), "from": val_s, "to": new, "basis": "inline_style"})
                val_s = new
            parts.append(f"{key_s}: {val_s}")
        return "; ".join(parts)

    # 1) Rewrite <style> CSS blocks (fonts, fill/stroke, stroke-width).
    for el in list(root.iter()):
        if local_name(el.tag) != "style" or not el.text:
            continue
        css = el.text
        if "@" in css:
            state["warnings"].append("a <style> block contains an at-rule (@...); its nested CSS was left untouched and must be reviewed.")
            continue

        def _css_repl(m: re.Match) -> str:
            sel, body = m.group(1), m.group(2)
            parts = []
            for raw_part in body.split(";"):
                if not raw_part.strip():
                    continue
                if ":" not in raw_part:
                    parts.append(raw_part.strip())
                    continue
                key, val = raw_part.split(":", 1)
                key_s, val_s = key.strip(), val.strip()
                new = rewrite_value(key_s, val_s, None, "style-tag")
                if new is not None and new != val_s:
                    if len(state["changes"]) < 2000:
                        state["changes"].append({"where": "style-tag", "prop": key_s.lower(), "from": val_s, "to": new, "basis": "css_rule"})
                    val_s = new
                parts.append(f"{key_s}: {val_s}")
            return sel + "{" + "; ".join(parts) + "}"

        new_css = re.sub(r"([^{}]+)\{([^{}]*)\}", _css_repl, css)
        if new_css != css:
            el.text = new_css

    # 2) Prepare assets / icon references.
    assets = [a for a in asset_map.get("assets", []) if a.get("role") != "reference"]
    asset_by_id = {a["id"]: a for a in assets}
    object_asset: dict[str, dict[str, Any]] = {}
    for o in asset_map.get("objects", []):
        aid = o.get("asset_id")
        if aid and aid in asset_by_id:
            object_asset[o["id"]] = asset_by_id[aid]
    basename_asset: dict[str, dict[str, Any]] = {}
    for a in assets:
        for candidate in [a.get("source_path"), a.get("declared_path"), a.get("href")]:
            if candidate:
                base = Path(str(candidate).replace("\\", "/")).name.lower()
                stem = Path(base).stem
                if base:
                    basename_asset.setdefault(base, a)
                if stem:
                    basename_asset.setdefault(stem, a)
                if a["id"].lower() != stem:
                    basename_asset.setdefault(a["id"].lower(), a)

    # Copy mapped assets into the deliverable assets/ directory so SVG hrefs resolve.
    copied: dict[str, bool] = {}
    source_root = svg_path.parent
    for a in assets:
        href = a.get("href")
        if not href:
            continue
        target = out_dir / href
        src = Path(a["source_path"]) if a.get("source_path") else None
        if target.is_file() and src is not None and target.resolve() == src.resolve():
            copied[a["id"]] = True
            continue
        if target.is_file() and not copy_assets:
            copied[a["id"]] = True
            continue
        if src is None or not src.is_file():
            # Allow assets already placed next to the output directory by the caller.
            if target.is_file():
                copied[a["id"]] = True
                state["asset_copies"].append({"asset": a["id"], "href": href, "action": "already_present_at_destination"})
            else:
                copied[a["id"]] = False
                state["warnings"].append(f"asset {a['id']!r} has no readable source file; icon reference cannot be delivered.")
            continue
        if copy_assets:
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(str(src), str(target))
                sha_ok = sha256_file(src) == sha256_file(target)
                copied[a["id"]] = sha_ok
                state["asset_copies"].append({"asset": a["id"], "from": posix_path(src), "to": posix_path(target), "sha256": sha256_file(target), "sha256_match": sha_ok, "action": "copied"})
                if not sha_ok:
                    state["errors"].append(f"asset copy checksum mismatch for {a['id']}")
            except OSError as exc:
                copied[a["id"]] = False
                state["errors"].append(f"could not copy asset {a['id']}: {type(exc).__name__}: {exc}")
        else:
            copied[a["id"]] = target.is_file()
            if not target.is_file():
                state["warnings"].append(f"asset {a['id']!r} is not at {href} and --skip-asset-copy was requested; href will be dangling.")

    def set_attr(el: ET.Element, attr: str, new: str, prop: str, obj: Optional[str], loc: str, basis: str) -> None:
        old = el.get(attr)
        if old == new:
            return
        el.set(attr, new)
        _record_change(state, loc, prop, old, new, basis)

    # 3) Apply presentation attributes / inline styles / icon references.
    for el in list(root.iter()):
        tag = local_name(el.tag)
        if tag in ("style", "#comment", "#pi"):
            continue
        obj = effective_object(el, parents)
        loc = tag + (f"#{el.get('id')}" if el.get("id") else "") + (f"[object={obj}]" if obj else "")

        # inline style attribute
        if "style" in el.attrib:
            old_style = el.attrib["style"]
            new_style = rewrite_decls(old_style, obj, loc + ".style")
            if new_style != old_style:
                el.set("style", new_style)

        # colour / stroke / font attributes already present
        for prop in ("fill", "stroke", "stop-color", "color", "stroke-width", "stroke-linecap", "stroke-linejoin", "font-family", "font-size"):
            if prop in el.attrib:
                old = el.attrib[prop]
                new = rewrite_value(prop, old, obj, loc)
                if new is not None and new != old:
                    el.set(prop, new)
                    _record_change(state, loc, prop, old, new, "nearest_palette" if prop in ("fill", "stroke", "stop-color", "color") and parse_color(old) not in aliases and obj not in object_colors else "style_rule")

        # text defaults and canonical typography
        if tag in ("text", "tspan", "textPath"):
            inline_props = style_map(el.get("style", ""))
            if "fill" not in el.attrib and "fill" not in inline_props and tokens.get("text"):
                set_attr(el, "fill", tokens["text"], "fill", obj, loc, "text_token_default")
            set_attr(el, "font-family", canonical_font, "font-family", obj, loc, "canonical_font")
            if font_size_px is not None:
                set_attr(el, "font-size", format_number(font_size_px), "font-size", obj, loc, "canonical_font_size")
        if el is root:
            set_attr(el, "font-family", canonical_font, "font-family", obj, loc, "canonical_font")

        # stroke normalisation for elements with an explicit visible stroke
        inline_props = style_map(el.get("style", ""))
        stroke_val = el.get("stroke") if "stroke" in el.attrib else inline_props.get("stroke")
        visible_stroke = bool(stroke_val) and str(stroke_val).strip().lower() not in {"none", "transparent", "currentcolor"} and not str(stroke_val).strip().lower().startswith("url(")
        if visible_stroke:
            if stroke_width_s is not None:
                has_inline_sw = "stroke-width" in inline_props
                if not has_inline_sw:
                    set_attr(el, "stroke-width", stroke_width_s, "stroke-width", obj, loc, "canonical_stroke_width")
                else:
                    old = inline_props.get("stroke-width")
                    if old is not None and old.strip() != stroke_width_s:
                        new_style = rewrite_decls(el.get("style", ""), obj, loc + ".style")
                        el.set("style", new_style)
            if linecap:
                set_attr(el, "stroke-linecap", linecap, "stroke-linecap", obj, loc, "canonical_linecap")
            if linejoin:
                set_attr(el, "stroke-linejoin", linejoin, "stroke-linejoin", obj, loc, "canonical_linejoin")

        # icon / asset references
        href_keys = [k for k in el.attrib if local_name(k) == "href"]
        current_href = el.attrib[href_keys[0]] if href_keys else None
        asset = None
        basis = None
        if obj and obj in object_asset:
            asset = object_asset[obj]
            basis = "data-object mapping"
        elif tag in ("image", "use"):
            if current_href and not current_href.startswith("#") and not current_href.startswith("data:"):
                base = Path(current_href.split("#", 1)[0].replace("\\", "/")).name.lower()
                stem = Path(base).stem
                asset = basename_asset.get(base) or basename_asset.get(stem)
                basis = "href basename match" if asset else None
            if asset is None and el.get("id"):
                eid = el.get("id")
                if eid in asset_by_id:
                    asset = asset_by_id[eid]
                    basis = "element id match"
                elif eid in object_asset:
                    asset = object_asset[eid]
                    basis = "element id -> object mapping"
        if asset is not None:
            if not copied.get(asset["id"], False) and not (out_dir / asset["href"]).is_file():
                state["errors"].append(f"icon reference for {obj or tag} needs asset {asset['id']!r} at {asset.get('href')}, but the file is not available in the output.")
            else:
                target_href = rel_posix(out_dir / asset["href"], out_path.parent)
                fragment = ""
                if current_href and "#" in current_href:
                    fragment = "#" + current_href.split("#", 1)[1]
                new_href = target_href + fragment
                if tag in ("image", "use"):
                    if href_keys:
                        for hk in href_keys:
                            if el.attrib.get(hk) != new_href:
                                old = el.attrib.get(hk)
                                el.set(hk, new_href)
                                _record_change(state, loc, local_name(hk) + " (icon ref)", old, new_href, basis or "asset mapping")
                    else:
                        el.set("href", new_href)
                        _record_change(state, loc, "href (icon ref)", None, new_href, basis or "asset mapping")
                    state["asset_bindings"].append({"where": loc, "object": obj, "element": tag, "asset": asset["id"], "href": new_href, "basis": basis})
                elif obj:
                    if el.get("data-asset") != target_href:
                        old = el.get("data-asset")
                        el.set("data-asset", target_href)
                        _record_change(state, loc, "data-asset (icon ref)", old, target_href, basis or "asset mapping")
                    state["asset_bindings"].append({"where": loc, "object": obj, "element": tag, "asset": asset["id"], "href": target_href, "basis": basis})
        elif tag in ("image", "use") and current_href and not current_href.startswith("#") and not current_href.startswith("data:"):
            resolved = (source_root / current_href.split("#", 1)[0])
            state["warnings"].append(f"external icon reference {current_href!r} on <{tag}> was not matched to a mapped asset and was left unchanged (exists={resolved.is_file()}).")

    # 4) Prove non-target structure is unchanged (in memory and after serialisation).
    after_snap = svg_snapshot(root)
    structure_ok_mem = before_snap == after_snap
    diffs = [] if structure_ok_mem else structure_diff(reparse_svg_bytes(original_bytes), root)
    payload = serialize_svg(root)
    serialized_ok = False
    after_reparse_snap = None
    if structure_ok_mem:
        try:
            re_root = reparse_svg_bytes(payload)
            after_reparse_snap = svg_snapshot(re_root)
            serialized_ok = before_snap == after_reparse_snap
            if not serialized_ok:
                diffs = structure_diff(reparse_svg_bytes(original_bytes), re_root)
        except Exception as exc:
            state["errors"].append(f"serialised SVG could not be re-parsed: {type(exc).__name__}: {exc}")
    structure_ok = structure_ok_mem and serialized_ok
    if not structure_ok:
        state["errors"].append("non-target structure changed during apply-svg; output was NOT written")

    # change summary
    by_prop: Counter = Counter()
    for ch in state["changes"]:
        by_prop[ch["prop"]] += 1
    alias_hits: Counter = Counter()
    for ch in state["changes"]:
        if ch.get("basis") == "color_alias":
            alias_hits[ch["to"]] += 1
    nearest = [ch for ch in state["changes"] if ch.get("basis") == "nearest_palette"]
    uncertainties = []
    if not before_snap["text_lines"] and not any(ch["prop"] == "font-family" for ch in state["changes"] if "text" in str(ch.get("where", ""))):
        if fonts.get("family"):
            uncertainties.append("no <text> elements were found; the font family was applied to the SVG root/CSS only and text typography could not be checked in this file.")
    if not asset_map.get("assets"):
        uncertainties.append("asset_map contains no assets; icon references were not applicable for this SVG.")
    if not style.get("notes"):
        uncertainties.append("no free-text style rules were extracted; verify that the structured style_config covers every rule in the task text.")

    warnings = list(state["warnings"])
    errors = list(state["errors"])
    if state["unparsed_colors"]:
        warnings.append("some colour values could not be parsed and were left unchanged: " + ", ".join(state["unparsed_colors"][:10]))
    if state["skipped_color_changes"]:
        warnings.append(f"{len(state['skipped_color_changes'])} colours were outside the palette and left unchanged because recolor_policy=alias_only.")
    if state["collisions"]:
        uncertainties.append("nearest-palette recolouring mapped multiple distinct source colours to the same target: " + json.dumps(state["collisions"][:6], ensure_ascii=False))

    status = "fail" if errors or not structure_ok else ("needs_review" if (state["unparsed_colors"] or state["skipped_color_changes"] or state["collisions"]) else "pass")

    report.update({
        "status": status,
        "style_config": posix_path(Path(out_dir) / "style_config.json") if (Path(out_dir) / "style_config.json").exists() else None,
        "structure": {
            "match": structure_ok,
            "in_memory_match": structure_ok_mem,
            "serialized_match": serialized_ok,
            "before_digest": before_snap["records_hash"],
            "after_digest": after_snap["records_hash"],
            "serialized_digest": after_reparse_snap["records_hash"] if after_reparse_snap else None,
            "diffs": diffs[:12],
            "text_hash_before": before_snap["text_hash"],
            "text_hash_after": (after_reparse_snap or after_snap)["text_hash"],
            "element_count_before": before_snap["element_count"],
            "element_count_after": (after_reparse_snap or after_snap)["element_count"],
        },
        "invariants_after": {
            "element_count": (after_reparse_snap or after_snap)["element_count"],
            "tag_counts": (after_reparse_snap or after_snap)["tag_counts"],
            "object_markers": (after_reparse_snap or after_snap)["object_markers"],
            "object_node_counts": (after_reparse_snap or after_snap)["object_node_counts"],
            "semantic_nodes": (after_reparse_snap or after_snap)["semantic_nodes"],
            "orientation_markers": (after_reparse_snap or after_snap)["orientation_markers"],
            "node_counts": (after_reparse_snap or after_snap)["node_counts"],
            "text_lines": (after_reparse_snap or after_snap)["text_lines"],
        },
        "style_applied": {
            "font_family": canonical_font,
            "font_size_px": font_size_px,
            "palette": [p["hex"] for p in style.get("palette", [])],
            "stroke_width_px": stroke_width,
            "stroke_color": tokens.get("stroke"),
            "text_color": tokens.get("text"),
            "background_token": tokens.get("background"),
            "recolor_policy": policy,
        },
        "change_summary": {
            "total": len(state["changes"]),
            "by_prop": dict(sorted(by_prop.items())),
            "color_alias_targets_used": dict(sorted(alias_hits.items())),
            "nearest_recolor_count": len(nearest),
            "nearest_recolor_samples": nearest[:20],
            "collisions": state["collisions"][:20],
        },
        "changes": state["changes"][:400],
        "changes_truncated": len(state["changes"]) > 400,
        "asset_copies": state["asset_copies"],
        "asset_bindings": state["asset_bindings"][:200],
        "unparsed_colors": state["unparsed_colors"],
        "skipped_color_changes": state["skipped_color_changes"][:40],
        "warnings": warnings,
        "errors": errors,
        "uncertainties": uncertainties,
    })
    if not structure_ok:
        return report, 2
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".writing")
    tmp.write_bytes(payload)
    os.replace(str(tmp), str(out_path))
    return report, (0 if status == "pass" else (3 if status == "needs_review" else 2))


def command_apply_svg(args: argparse.Namespace) -> int:
    svg_path = Path(args.svg)
    out_path = Path(args.out)
    out_dir = Path(args.out_dir) if getattr(args, "out_dir", None) else out_path.parent
    style_path = Path(args.style) if args.style else (out_dir / "style_config.json")
    if not style_path.is_file():
        print(f"ERROR: style config not found: {style_path}. Run `plan` first or pass --style.", file=sys.stderr)
        return 2
    try:
        style = read_json(style_path)
    except Exception as exc:
        print(f"ERROR: could not read style config {style_path}: {exc}", file=sys.stderr)
        return 2
    asset_map_path = Path(args.asset_map) if args.asset_map else (style_path.parent / "asset_map.json")
    asset_map = None
    if asset_map_path.is_file():
        try:
            asset_map = read_json(asset_map_path)
        except Exception as exc:
            print(f"ERROR: could not read asset map {asset_map_path}: {exc}", file=sys.stderr)
            return 2
    else:
        print(f"WARN: asset map not found at {asset_map_path}; icon references are skipped.", file=sys.stderr)
    report, rc = apply_style_to_svg(svg_path, out_path, style, asset_map, out_dir, copy_assets=not args.skip_asset_copy)
    report_path = Path(args.report) if args.report else out_path.with_name(out_path.name + ".apply_report.json")
    write_json(report_path, report)
    report["report_path"] = posix_path(report_path)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        st = report.get("structure", {})
        print(f"apply-svg: {report.get('status')} | structure_match={st.get('match')} | changes={report.get('change_summary', {}).get('total')} | output={report.get('output')} | report={report_path}")
        for w in report.get("warnings", []):
            print(f"WARN: {w}")
        for u in report.get("uncertainties", []):
            print(f"REVIEW: {u}")
        for e in report.get("errors", []):
            print(f"ERROR: {e}")
    return rc


# ---------------------------------------------------------------------------
# audit: verify actual outputs, style compliance, objects and structure
# ---------------------------------------------------------------------------

def snapshot_for_report(snap: dict[str, Any]) -> dict[str, Any]:
    return {
        "element_count": snap["element_count"],
        "tag_counts": snap["tag_counts"],
        "text_lines": snap["text_lines"],
        "text_hash": snap["text_hash"],
        "semantic_nodes": snap["semantic_nodes"],
        "object_node_counts": snap["object_node_counts"],
        "object_markers": snap["object_markers"],
        "orientation_markers": snap["orientation_markers"],
        "node_counts": snap["node_counts"],
        "root_attrs": snap["root_attrs"],
        "records_hash": snap["records_hash"],
    }


def audit_svg_style(root: ET.Element, style: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "declared_font_families": [],
        "colors": [],
        "stroke_widths": [],
        "font_sizes": [],
        "unparsed_colors": [],
        "violations": [],
        "warnings": [],
        "text_element_count": 0,
        "visible_stroke_elements": 0,
    }
    canonical_family = str(style.get("fonts", {}).get("family") or DEFAULT_FONT)
    palette_hexes = {p["hex"] for p in style.get("palette", []) if p.get("hex")}
    tokens = style.get("tokens", {})
    allowed = set(style.get("allowed_colors") or [])
    allowed |= palette_hexes
    for key in ("background", "text", "stroke"):
        if tokens.get(key):
            allowed.add(normalize_hex(tokens[key]) or tokens[key])
    allowed |= set(style.get("color_aliases", {}).values()) | set(style.get("object_colors", {}).values())
    special = {"none", "transparent", "currentcolor", "inherit", "initial", "unset", "context-fill", "context-stroke"}

    def handle(prop: str, value: Any, where: str) -> None:
        raw = str(value).strip()
        low = raw.lower()
        if prop == "font-family":
            names = split_font_list(raw)
            first = names[0] if names else ""
            if first and first not in out["declared_font_families"]:
                out["declared_font_families"].append(first)
            return
        if prop in ("fill", "stroke", "stop-color", "color"):
            if not raw or low in special or low.startswith("url("):
                return
            hx = parse_color(raw)
            if hx is None:
                if raw not in out["unparsed_colors"]:
                    out["unparsed_colors"].append(raw)
                return
            out["colors"].append({"prop": prop, "value": hx, "where": where})
            return
        if prop == "stroke-width":
            num = _px_value(raw)
            if num is not None:
                out["stroke_widths"].append({"value": num, "raw": raw, "where": where})
            return
        if prop == "font-size":
            num = _px_value(raw)
            if num is not None:
                out["font_sizes"].append({"value": num, "raw": raw, "where": where})
            return

    for el in root.iter():
        tag = local_name(el.tag)
        loc = tag + (f"#{el.get('id')}" if el.get("id") else "")
        if tag == "text":
            out["text_element_count"] += 1
        for prop in ("font-family", "fill", "stroke", "stop-color", "color", "stroke-width", "font-size"):
            if prop in el.attrib:
                handle(prop, el.attrib[prop], loc + ".@" + prop)
        inline = style_map(el.get("style", ""))
        for prop in ("font-family", "fill", "stroke", "stop-color", "color", "stroke-width", "font-size"):
            if prop in inline:
                handle(prop, inline[prop], loc + ".style")
        if tag in ("rect", "circle", "ellipse", "line", "polyline", "polygon", "path", "text", "tspan", "g", "use"):
            sv = el.get("stroke") if "stroke" in el.attrib else inline.get("stroke")
            if sv and str(sv).strip().lower() not in special and not str(sv).strip().lower().startswith("url("):
                out["visible_stroke_elements"] += 1
        if tag == "style" and el.text:
            for _sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", el.text):
                for k, v in style_declarations(body):
                    if k in ("font-family", "fill", "stroke", "stop-color", "color", "stroke-width", "font-size"):
                        handle(k, v, "style-tag")
    # font family compliance
    noncanonical = sorted({f for f in out["declared_font_families"] if f.strip("'\"").lower() != canonical_family.strip().lower()})
    if noncanonical:
        out["violations"].append({"check": "font_family", "detail": f"non-canonical font families declared: {noncanonical}", "expected": canonical_family})
    if out["text_element_count"] > 0 and not out["declared_font_families"]:
        out["violations"].append({"check": "font_family", "detail": "text elements exist but no font-family declaration was found (SVG default serif would be used)", "expected": canonical_family})
    # colour compliance
    by_hex: dict[str, list[dict[str, Any]]] = {}
    for c in out["colors"]:
        by_hex.setdefault(c["value"], []).append(c)
    for hx, items in sorted(by_hex.items()):
        if hx not in allowed:
            out["violations"].append({
                "check": "palette", "detail": f"colour {hx} is not in the resolved palette/tokens", "expected": sorted(allowed),
                "where": [i["where"] for i in items[:4]], "occurrences": len(items),
            })
    # stroke width compliance
    canonical_width = style.get("strokes", {}).get("width_px")
    if canonical_width is not None:
        bad = sorted({round(w["value"], 4) for w in out["stroke_widths"] if abs(w["value"] - canonical_width) > 1e-6})
        if bad:
            out["violations"].append({"check": "stroke_width", "detail": f"stroke-width values {bad} differ from canonical {canonical_width}", "expected": canonical_width})
        if not out["stroke_widths"] and out["visible_stroke_elements"] > 0 and abs(canonical_width - 1.0) > 1e-6:
            out["violations"].append({"check": "stroke_width", "detail": f"{out['visible_stroke_elements']} stroked elements have no stroke-width declaration; SVG default 1 would apply", "expected": canonical_width})
    # font size compliance (only when a single canonical size was stated in input/spec)
    canonical_size = style.get("fonts", {}).get("size_px")
    size_origin = style.get("fonts", {}).get("origin", "")
    if canonical_size is not None and not str(size_origin).startswith("built_in"):
        bad_sizes = sorted({round(s["value"], 2) for s in out["font_sizes"] if abs(s["value"] - canonical_size) > 0.01})
        if bad_sizes:
            out["violations"].append({"check": "font_size", "detail": f"font-size values {bad_sizes} differ from canonical {canonical_size}", "expected": canonical_size})
    if out["unparsed_colors"]:
        out["warnings"].append("colour values not parsed by the audit (left unverified): " + ", ".join(out["unparsed_colors"][:12]))
    return out


def audit_icon_refs(root: ET.Element, out_path: Path, out_dir: Path, asset_map: dict[str, Any], fig: Optional[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {"external_refs": [], "unresolved_refs": [], "missing_bindings": [], "missing_deliverables": [], "bindings": [], "expected_bindings": 0}
    for el in root.iter():
        tag = local_name(el.tag)
        href = el.get("href") or el.get(XLINK_HREF)
        if tag in ("image", "use") and href and not href.startswith(("#", "data:")):
            target = out_path.parent / href.split("#", 1)[0]
            exists = target.is_file()
            out["external_refs"].append({"tag": tag, "href": href, "exists": exists, "id": el.get("id")})
            if not exists:
                out["unresolved_refs"].append(href)
        if el.get("data-object") and (el.get("data-asset") or href):
            out["bindings"].append({"object": el.get("data-object"), "asset": el.get("data-asset"), "href": href, "tag": tag})
    if fig:
        assets_by_id = {a["id"]: a for a in asset_map.get("assets", []) if a.get("role") != "reference"}
        for o in fig.get("object_details", []):
            aid = o.get("asset_id")
            if not aid:
                continue
            out["expected_bindings"] += 1
            bound = [b for b in out["bindings"] if b["object"] == o["id"]]
            if not bound:
                out["missing_bindings"].append({"object": o["id"], "asset": aid, "detail": "no element with this data-object carries a data-asset/href binding"})
            asset = assets_by_id.get(aid)
            if asset and asset.get("href"):
                delivered = out_dir / asset["href"]
                if not delivered.is_file():
                    out["missing_deliverables"].append({"asset": aid, "expected": posix_path(delivered)})
    return out


def audit_objects_and_nodes(snap: dict[str, Any], fig: Optional[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {"status": "not_checked", "missing_objects": [], "unexpected_objects": [], "node_count_mismatches": [], "orientation_mismatches": [], "uncertainties": [], "warnings": []}
    if not fig:
        out["uncertainties"].append("no figure binding was found for this output; object/count/orientation checks are limited to structural invariants")
        return out
    details = {o["id"]: o for o in fig.get("object_details", [])}
    markers = list(snap.get("object_markers", []))
    marker_by_norm = {norm_key(m): m for m in markers}
    explicit = bool(fig.get("objects_explicit"))
    matched: dict[str, str] = {}
    for oid in details:
        if oid in markers:
            matched[oid] = oid
        elif norm_key(oid) in marker_by_norm:
            matched[oid] = marker_by_norm[norm_key(oid)]
    if not markers:
        out["status"] = "unverifiable_no_object_markers"
        out["uncertainties"].append("the SVG carries no data-object markers, so semantic objects, per-object node counts and orientation could not be verified from markup; inspect visually or add data-object markers.")
        return out
    if explicit:
        out["missing_objects"] = [oid for oid in details if oid not in matched]
    else:
        for oid in details:
            if oid not in matched and oid in {norm_key(m) for m in markers}:
                matched[oid] = marker_by_norm[norm_key(oid)]
    out["matched_objects"] = sorted(matched.values())
    if explicit:
        out["unexpected_objects"] = [m for m in markers if m not in details and norm_key(m) not in {norm_key(o) for o in details}]
    for oid, o in details.items():
        marker = matched.get(oid)
        if marker is None:
            continue
        expected_nodes = o.get("node_count")
        if expected_nodes is not None:
            actual = snap.get("object_node_counts", {}).get(marker)
            if actual is None:
                out["uncertainties"].append(f"object {oid}: node_count={expected_nodes} expected but no elements under data-object={marker!r} are marked as nodes (data-node/data-role='node'/class='node'); node count unverified.")
            elif actual != expected_nodes:
                out["node_count_mismatches"].append({"object": oid, "expected": expected_nodes, "actual": actual})
        orient = o.get("orientation")
        if orient:
            actual_o = snap.get("orientation_markers", {}).get(marker)
            if actual_o is None:
                out["uncertainties"].append(f"object {oid}: orientation {orient!r} expected but no data-orientation marker exists on data-object={marker!r}; orientation unverified.")
            elif norm_key(actual_o) != norm_key(orient) and str(actual_o).strip().lower() != str(orient).strip().lower():
                out["orientation_mismatches"].append({"object": oid, "expected": orient, "actual": actual_o})
    ok = not (out["missing_objects"] or out["unexpected_objects"] or out["node_count_mismatches"] or out["orientation_mismatches"]) and not out["uncertainties"]
    out["status"] = "pass" if ok else ("review" if out["uncertainties"] and not (out["missing_objects"] or out["unexpected_objects"] or out["node_count_mismatches"] or out["orientation_mismatches"]) else "fail")
    return out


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


def discover_output_files(out_dir: Path) -> list[Path]:
    skip_dirs = {"assets", "asset", "icons", "icon", "materials", "references", "reference", "__pycache__", "environment"}
    out = []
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


def audit_raster_file(path: Path, rel: str, figure: Optional[dict[str, Any]], style: Optional[dict[str, Any]], out_dir: Path) -> dict[str, Any]:
    result: dict[str, Any] = {"file": rel, "kind": "raster", "status": "pass", "errors": [], "warnings": [], "uncertainties": [], "checks": {}}
    info = image_info(path)
    result["image"] = info
    if info.get("format") is None:
        result["errors"].append("file does not have a recognised raster image signature (png/jpeg/webp/gif/bmp)")
        result["status"] = "fail"
        return result
    if info.get("bytes", 0) < 32:
        result["errors"].append(f"raster file is implausibly small ({info.get('bytes')} bytes) and may be a placeholder")
    if info.get("width") is None or info.get("height") is None:
        result["uncertainties"].append("raster dimensions could not be parsed from the header")
    src = figure.get("source_resolved") if figure else None
    if src and Path(src).is_file() and Path(src).suffix.lower() in RASTER_EXTS:
        sinfo = image_info(Path(src))
        result["checks"]["source_dimensions"] = {"width": sinfo.get("width"), "height": sinfo.get("height")}
        if sinfo.get("width") and info.get("width") and (sinfo["width"], sinfo["height"]) != (info["width"], info["height"]):
            canvas = (style or {}).get("canvas") or {}
            if canvas.get("width") and canvas.get("height") and (canvas["width"], canvas["height"]) == (info["width"], info["height"]):
                result["warnings"].append("raster dimensions differ from the source but match the style canvas; confirm that re-layout was intended.")
            else:
                result["warnings"].append(f"raster dimensions {info['width']}x{info['height']} differ from source {sinfo['width']}x{sinfo['height']}.")
    result["checks"]["visual_content"] = "unverified_by_script"
    result["uncertainties"].append("visual content, fonts, palette, objects, counts and labels of an image-tool raster output were NOT verified by this script. Inspect the actual image visually (or with an OCR/vision tool declared at runtime) and record the result honestly.")
    result["uncertainties"].append("image generation/editing provenance was not verified: only the runtime tool call log can show which tool produced this file.")
    if result["errors"]:
        result["status"] = "fail"
    else:
        result["status"] = "needs_review"
    return result


def audit_svg_file(path: Path, rel: str, out_dir: Path, figure: Optional[dict[str, Any]], style: dict[str, Any], asset_map: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {"file": rel, "kind": "svg", "status": "pass", "errors": [], "warnings": [], "uncertainties": [], "checks": {}}
    try:
        root, _data = parse_svg(path)
    except Exception as exc:
        result["errors"].append(f"SVG could not be parsed: {type(exc).__name__}: {exc}")
        result["status"] = "fail"
        return result
    snap = svg_snapshot(root)
    result["invariants"] = snapshot_for_report(snap)

    # 1) style compliance
    style_check = audit_svg_style(root, style)
    result["checks"]["style"] = style_check
    for v in style_check["violations"]:
        result["errors"].append(f"style:{v['check']}: {v['detail']}")
    for w in style_check["warnings"]:
        result["warnings"].append(w)

    # 2) icon references
    icons = audit_icon_refs(root, path, out_dir, asset_map, figure)
    result["checks"]["icons"] = icons
    for u in icons["unresolved_refs"]:
        result["errors"].append(f"icon reference does not resolve to an existing file: {u}")
    for b in icons["missing_bindings"]:
        result["errors"].append(f"object {b['object']!r} is mapped to asset {b['asset']!r} but no data-asset/href binding was found on its elements")
    for d in icons["missing_deliverables"]:
        result["errors"].append(f"mapped asset {d['asset']!r} is not delivered at {d['expected']}")

    # 3) objects / nodes / orientation from markers
    obj_check = audit_objects_and_nodes(snap, figure)
    result["checks"]["objects"] = obj_check
    for m in obj_check.get("missing_objects", []):
        result["errors"].append(f"expected object {m!r} has no data-object marker in the SVG")
    for m in obj_check.get("unexpected_objects", []):
        result["errors"].append(f"unexpected object marker {m!r} is not in the figure's object list")
    for m in obj_check.get("node_count_mismatches", []):
        result["errors"].append(f"object {m['object']}: node count {m['actual']} != expected {m['expected']}")
    for m in obj_check.get("orientation_mismatches", []):
        result["errors"].append(f"object {m['object']}: orientation {m['actual']!r} != expected {m['expected']!r}")
    for u in obj_check.get("uncertainties", []):
        result["uncertainties"].append(u)

    # 4) compare against the editable source SVG
    src = figure.get("source_resolved") if figure else None
    if src and Path(src).is_file() and Path(src).suffix.lower() == ".svg":
        if Path(src).resolve() == path.resolve():
            result["uncertainties"].append("the output path equals the source SVG path; the original was overwritten in place, so source-vs-output structure could not be independently compared. Do not modify /input originals.")
            result["checks"]["structure"] = {"match": None, "reason": "in_place_edit"}
        else:
            try:
                src_root, _ = parse_svg(Path(src))
                src_snap = svg_snapshot(src_root)
                match = src_snap == snap
                diffs = [] if match else structure_diff(src_root, root)
                changed_keys = sorted(k for k in src_snap if k != "records_hash" and k != "tag_counts" and src_snap.get(k) != snap.get(k))
                result["checks"]["structure"] = {
                    "match": match,
                    "source": posix_path(Path(src)),
                    "source_records_hash": src_snap["records_hash"],
                    "output_records_hash": snap["records_hash"],
                    "changed_invariant_keys": changed_keys,
                    "diffs": diffs[:12],
                    "source_element_count": src_snap["element_count"],
                    "output_element_count": snap["element_count"],
                    "text_preserved": src_snap["text_hash"] == snap["text_hash"] and src_snap["text_lines"] == snap["text_lines"],
                    "object_markers_preserved": src_snap["object_markers"] == snap["object_markers"],
                    "object_node_counts_preserved": src_snap["object_node_counts"] == snap["object_node_counts"],
                    "orientation_preserved": src_snap["orientation_markers"] == snap["orientation_markers"],
                }
                if not match:
                    result["errors"].append("non-target structure differs from the source SVG (element/attribute/text/geometry/object markers changed): " + json.dumps(diffs[:4], ensure_ascii=False))
            except Exception as exc:
                result["uncertainties"].append(f"source SVG could not be parsed for structure comparison: {type(exc).__name__}: {exc}")
    else:
        result["checks"]["structure"] = {"match": None, "reason": "no_editable_source_svg"}
        if not figure:
            result["uncertainties"].append("no source SVG or figure binding was available; structure could not be compared against an original.")
        elif figure.get("source_format") != "svg":
            result["uncertainties"].append(f"source figure format is {figure.get('source_format')!r}; no editable SVG original exists for a structural diff. Compare visually against the source.")
        else:
            result["uncertainties"].append("the source SVG file was not available at audit time; source-vs-output structure could not be compared.")

    if result["errors"]:
        result["status"] = "fail"
    elif result["warnings"] or result["uncertainties"]:
        result["status"] = "needs_review"
    else:
        result["status"] = "pass"
    return result


def command_audit(args: argparse.Namespace) -> int:
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    case_path = Path(args.case) if args.case else Path("/input/case.json")
    warnings: list[str] = []
    uncertainties: list[str] = []
    errors: list[str] = []
    if case_path.is_file():
        try:
            case = load_case(case_path)
        except Exception as exc:
            case = {}
            warnings.append(f"case file could not be parsed: {type(exc).__name__}: {exc}")
    else:
        case = {}
        warnings.append(f"case file not found at {case_path}; audit relies on plan artifacts in {out_dir} (case identity / output contract not re-checked).")
    case_id = case.get("case_id") or case.get("caseId") or case.get("id") or case_path.stem

    style = None
    asset_map = None
    image_plan = None
    style_path = out_dir / "style_config.json"
    asset_path = out_dir / "asset_map.json"
    plan_path = out_dir / "image_plan.json"
    if style_path.is_file():
        try:
            style = read_json(style_path)
        except Exception as exc:
            errors.append(f"style_config.json is unreadable: {type(exc).__name__}: {exc}")
    else:
        errors.append(f"style_config.json is missing in {out_dir}; run plan first.")
    if asset_path.is_file():
        try:
            asset_map = read_json(asset_path)
        except Exception as exc:
            errors.append(f"asset_map.json is unreadable: {type(exc).__name__}: {exc}")
    else:
        errors.append(f"asset_map.json is missing in {out_dir}; run plan first.")
    if plan_path.is_file():
        try:
            image_plan = read_json(plan_path)
        except Exception as exc:
            warnings.append(f"image_plan.json is unreadable: {type(exc).__name__}: {exc}")
    else:
        warnings.append("image_plan.json is missing; tool probe and route status are re-derived from the runtime resources manifest.")
    if asset_map is None:
        asset_map = {"objects": [], "assets": [], "references": [], "figures": [], "declared_expected_outputs": []}
    if style is None:
        style = {"fonts": {"family": DEFAULT_FONT, "fallbacks": DEFAULT_FALLBACKS}, "palette": [], "tokens": {}, "strokes": {}, "color_aliases": {}, "object_colors": {}, "allowed_colors": []}

    figures = {f["id"]: f for f in asset_map.get("figures", [])}
    out_to_fig: dict[str, dict[str, Any]] = {}
    required: dict[str, Optional[dict[str, Any]]] = {}
    for f in asset_map.get("figures", []):
        for o in f.get("outputs", []):
            p = out_abs(out_dir, o["path"])
            out_to_fig[str(p.resolve())] = f
            if o.get("source") not in (None, "", "proposed"):
                required[str(p.resolve())] = f
    for o in asset_map.get("declared_expected_outputs", []):
        p = out_abs(out_dir, o["path"])
        if o.get("source") not in (None, "", "proposed"):
            required.setdefault(str(p.resolve()), out_to_fig.get(str(p.resolve())))
    explicit_declared = len(required) > 0

    # tool / missing-tool summary
    if image_plan is not None:
        resources = image_plan.get("resources", {})
        requests = image_plan.get("requests", [])
        render_actions = image_plan.get("render_actions", [])
        svg_actions = image_plan.get("svg_actions", [])
    else:
        resources_path, searched = find_resources_yaml(case_path.parent if case_path.is_file() else None, None, args.resources)
        resources = probe_resources(resources_path, searched)
        image_tool, tool_choice = pick_tool(resources, args.tool)
        renderer_state = {"available": bool(resources["local_renderers"] or resources["renderer_tools"]), "local": resources["local_renderers"], "declared": resources["renderer_tools"]}
        requests = []
        render_actions = []
        svg_actions = []
    missing_tools: list[str] = []
    for r in requests:
        if r.get("status") in ("blocked_missing_image_tool", "blocked_tool_not_declared"):
            if "image_generation_or_editing_tool" not in missing_tools:
                missing_tools.append("image_generation_or_editing_tool")
    for r in render_actions:
        if r.get("status") == "blocked_missing_renderer":
            if "svg_rasterizer" not in missing_tools:
                missing_tools.append("svg_rasterizer")
    for s in svg_actions:
        if str(s.get("status", "")).startswith("blocked_"):
            if "editable_svg_source" not in missing_tools:
                missing_tools.append("editable_svg_source")

    # actual files
    discovered = discover_output_files(out_dir)
    actual_paths: dict[str, Path] = {}
    for p in discovered:
        actual_paths[str(p.resolve())] = p
    for key in required:
        p = Path(key)
        if p.is_file():
            actual_paths.setdefault(key, p)
    # assess declared expected outputs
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

    file_reports = []
    for key, p in sorted(actual_paths.items()):
        try:
            rel = p.relative_to(out_dir).as_posix()
        except ValueError:
            rel = posix_path(p) or str(p)
        fig = out_to_fig.get(key)
        if fig is None:
            for f in asset_map.get("figures", []):
                if p.stem == Path(f.get("source") or "").stem or p.name == Path(f.get("source") or "").name:
                    fig = f
                    break
        if p.suffix.lower() == ".svg":
            rep = audit_svg_file(p, rel, out_dir, fig, style, asset_map)
        elif p.suffix.lower() in RASTER_EXTS:
            rep = audit_raster_file(p, rel, fig, style, out_dir)
            if missing_tools and "image_generation_or_editing_tool" in missing_tools:
                rep["uncertainties"].append("this raster output exists even though no image tool is declared in resources.yaml; provenance is unverified. Do not claim the skill generated it without a real tool call record.")
                if rep["status"] == "pass":
                    rep["status"] = "needs_review"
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

    if missing_tools:
        uncertainties.append("missing runtime tool(s) recorded: " + ", ".join(missing_tools) + ". No output requiring them was fabricated; any remaining required output is reported missing above.")

    status = "fail" if errors else ("needs_review" if (warnings or uncertainties or any(r["status"] == "needs_review" for r in file_reports)) else "pass")
    report = {
        "schema_version": SCHEMA_VERSION,
        "kind": "g01_series_audit",
        "case_id": case_id,
        "status": status,
        "generated_by": "figure_series.py audit (deterministic checks only; no visual model was called)",
        "output_dir": posix_path(out_dir),
        "expected_outputs": output_checks,
        "files": file_reports,
        "resource_probe": {
            "resources_yaml": resources.get("path"),
            "found": resources.get("found"),
            "image_tools": [{"name": t["name"], "roles": t["roles"], "probe": t.get("probe", {}).get("probe")} for t in resources.get("image_tools", [])],
            "ocr_tools": [{"name": t["name"], "roles": t["roles"]} for t in resources.get("ocr_tools", [])],
            "local_renderers": [r["name"] for r in resources.get("local_renderers", [])],
            "missing": resources.get("missing", []),
        },
        "missing_tools": missing_tools,
        "warnings": dedupe(warnings),
        "uncertainties": dedupe(uncertainties),
        "errors": dedupe(errors),
        "next_steps": [
            "Resolve every ERROR above before claiming a pass; do not edit audit JSON to hide a failure.",
            "For needs_review items, inspect the actual outputs (and image-tool call evidence) and record the result honestly in /app/output/result.json.",
            "Ensure /app/output/result.json satisfies the case output_contract, then run verify_contract.py.",
        ],
    }
    report_path = Path(args.report) if args.report else (out_dir / "series_audit.json")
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
# plan command
# ---------------------------------------------------------------------------

ALLOWED_SPEC_KEYS = {
    "case_id", "objects", "assets", "references", "figures", "outputs", "style",
    "image_tool", "tool", "recolor_policy", "notes", "comment",
}


def execute_plan(case_path: Path, task_path: Optional[Path], spec_path: Optional[str], resources_arg: Optional[str], input_root: Optional[Path], out_dir: Path, requested_tool: Optional[str] = None, write: bool = True) -> tuple[dict[str, Any], int]:
    case = load_case(case_path)
    task_text = ""
    if task_path is not None and Path(task_path).is_file():
        try:
            task_text = read_text(Path(task_path))
        except OSError:
            task_text = ""
    spec = load_spec(spec_path)
    case_dir = case_path.parent
    input_root = Path(input_root) if input_root is not None else case_dir
    out_dir = Path(out_dir)
    case_id = str(spec.get("case_id") or case.get("case_id") or case.get("caseId") or case.get("id") or case_path.stem)

    resources_path, searched = find_resources_yaml(case_dir, input_root, resources_arg)
    probe = probe_resources(resources_path, searched)
    model = build_model(case, spec, case_dir, input_root, task_text, out_dir)
    warnings: list[str] = list(model["warnings"])
    assumptions: list[str] = []
    style = resolve_style_base(model["style_raw"], model["references"], warnings, assumptions)
    resolve_asset_hrefs(model["assets"], out_dir, warnings)
    object_assets = map_objects_to_assets(model["objects"], model["assets"])
    finalize_colors(style, model["style_raw"], model["objects"], model["figures"], spec, warnings, assumptions)
    asset_map = build_asset_map(model, style, object_assets, case_id)
    asset_map["declared_expected_outputs"] = [
        o for o in asset_map["declared_expected_outputs"]
    ]

    # requested tool: spec.image_tool or --tool; only declared tools are accepted.
    req_tool = requested_tool
    spec_tool = spec.get("image_tool", spec.get("tool"))
    if isinstance(spec_tool, dict):
        spec_tool = spec_tool.get("name")
    if spec_tool and not req_tool:
        req_tool = str(spec_tool)
    image_tool, tool_choice = pick_tool(probe, req_tool)
    renderer_state = {
        "available": bool(probe["local_renderers"] or probe["renderer_tools"]),
        "local": probe["local_renderers"],
        "declared": [{"name": t["name"], "type": t.get("type"), "roles": t["roles"]} for t in probe["renderer_tools"]],
    }
    routes_by_fig: dict[str, list[dict[str, Any]]] = {}
    for fig in asset_map["figures"]:
        routes_by_fig[fig["id"]] = classify_figure_routes(fig, out_dir, probe, image_tool, tool_choice, renderer_state)
    image_plan = build_image_plan(model, style, asset_map, routes_by_fig, probe, image_tool, tool_choice, renderer_state, case_id, out_dir)
    for fig in asset_map["figures"]:
        fig["routes"] = routes_by_fig.get(fig["id"], [])

    # --- aggregate status / findings -------------------------------------
    needs_mapping: list[str] = []
    blocked_by: list[str] = []
    if not model["objects"]:
        needs_mapping.append("objects: no object list was extractable from case.json")
    if not asset_map["figures"]:
        needs_mapping.append("figures: no figure list or figure output was extractable from case.json")
    if model["assets"] and model["objects"] and not object_assets["mappings"]:
        needs_mapping.append("object_asset_mapping: assets exist but no object<->asset mapping could be established")
    if object_assets["ambiguous"]:
        needs_mapping.append("ambiguous object<->asset mapping: " + ", ".join(a["object"] for a in object_assets["ambiguous"]))
    if asset_map["mapping_report"]["unknown_object_refs"]:
        needs_mapping.append("unknown figure object refs: " + ", ".join(f"{u['figure']}:{u['ref']}" for u in asset_map["mapping_report"]["unknown_object_refs"][:8]))
    if not model["assets"] and model["objects"]:
        warnings.append("no asset files were extracted from the input; object->asset mapping is empty (icon reuse cannot be verified).")

    for r in image_plan["requests"]:
        st = r.get("status", "")
        if st.startswith("blocked_"):
            blocked_by.append(f"{r['request_id']}: {st} ({'; '.join(r.get('blocked_by') or [])})")
    for r in image_plan["render_actions"]:
        if str(r.get("status", "")).startswith("blocked_"):
            blocked_by.append(f"{r['figure']} render: {r['status']}")
    for a in image_plan["svg_actions"]:
        if str(a.get("status", "")).startswith("blocked_"):
            blocked_by.append(f"{a['figure']} svg: {a['status']}")

    if needs_mapping:
        status = "needs_agent_mapping"
    elif any("blocked_source_missing" in b or "no_objects" in b for b in blocked_by):
        status = "blocked_missing_input"
    elif blocked_by:
        status = "blocked_missing_tool"
    else:
        status = "ready"

    for u in object_assets.get("unmapped_objects", []):
        warnings.append(f"object {u['object']!r} has no matched asset; asset_hint={u.get('asset_hint')!r}.")
    for a in object_assets.get("ambiguous", []):
        warnings.append(f"object {a['object']!r} matches several assets {a['candidates']}; no asset assigned.")
    for a in object_assets.get("unreferenced_assets", []):
        warnings.append(f"asset {a['asset']!r} is not referenced by any object mapping.")
    for fig in asset_map["figures"]:
        if fig.get("source") and not fig.get("source_exists") and not (out_dir / (fig.get("source") or "")).is_file():
            # A missing source is only a hard issue for editable-svg routes; otherwise record it.
            if not any(r.get("route") == "image_tool" for r in fig.get("routes", [])):
                warnings.append(f"figure {fig['id']}: source file {fig.get('source')!r} was not found in the input.")
    if req_tool and not image_tool:
        warnings.append(f"requested image tool {req_tool!r} was not accepted: {tool_choice.get('reason')}")

    uncertainties: list[str] = [
        "This is a plan only: no image was generated and no output file was verified. Only a real tool call and its saved output count.",
    ]
    if not probe["found"]:
        uncertainties.append("environment/resources.yaml was not found at any searched path; no image/OCR/render tool availability could be confirmed. No tool was invented.")
    if image_plan["requests"]:
        if not image_tool:
            uncertainties.append("image generation/editing is required by at least one output route, but no such tool is declared in resources.yaml (or the requested tool is undeclared). Those routes are blocked; do not claim generated images.")
        else:
            uncertainties.append(f"image requests target tool {image_tool['name']!r} declared in resources.yaml; the script did not call it. The agent must make the real call and verify the returned file.")
    if image_plan["render_actions"]:
        if not renderer_state["available"]:
            uncertainties.append("SVG->raster rendering is required by at least one output route, but no renderer is declared or locally available; preview outputs are blocked.")
    if any(f.get("objects_inferred") for f in asset_map["figures"]):
        uncertainties.append("some figures did not list objects explicitly; their object list is the series-level inventory and per-figure counts/positions must be confirmed against the source figure.")
    if any(o.get("source") == "proposed" for f in asset_map["figures"] for o in f.get("outputs", [])):
        uncertainties.append("at least one output filename was proposed because the case did not name one; align it with the case output_contract/task.md before delivery.")
    if model["references"]:
        refs_raster = [r for r in model["references"] if r.get("suffix") in RASTER_EXTS]
        if refs_raster:
            uncertainties.append(f"{len(refs_raster)} raster style reference(s) are recorded by path only; their colours/layout were not machine-analysed.")
    if any(str(a.get("format", "")) in {"png", "jpg", "jpeg", "webp", "tif", "tiff"} for f in asset_map["figures"] for a in f.get("outputs", [])):
        uncertainties.append("raster outputs cannot be checked for object/style fidelity by this script; the agent must visually inspect them against the source and record the check.")

    next_steps: list[str] = []
    if needs_mapping:
        next_steps.append("Read /input/case.json and task.md, then write /app/work/spec.json with the exact objects/assets/figures/style from the input (see README for the spec shape) and re-run plan with --spec /app/work/spec.json. Do not invent values.")
    for a in image_plan["svg_actions"]:
        if a.get("status") == "ready_apply_svg":
            next_steps.append(f"Figure {a['figure']}: run the editable-SVG command in image_plan.svg_actions (apply-svg), then read its report.")
    for r in image_plan["requests"]:
        if r.get("status") == "ready_for_agent_call":
            next_steps.append(f"Figure {r['figure']}: call the declared runtime tool {r['tool']['name']!r} with prompt/inputs from image_plan.requests and save the real output to {r['output']}.")
        elif str(r.get("status", "")).startswith("blocked_"):
            next_steps.append(f"Figure {r['figure']}: {r['output']} is blocked ({r['status']}); record the missing tool honestly, do not fabricate the image. Deliver the deterministic SVG route if available.")
    for r in image_plan["render_actions"]:
        if r.get("status") == "ready_renderer":
            next_steps.append(f"Figure {r['figure']}: rasterize the styled SVG to {r['output']} with the renderer listed in image_plan.render_actions.")
        else:
            next_steps.append(f"Figure {r['figure']}: raster preview {r['output']} is blocked (no real renderer); record the missing renderer honestly.")
    next_steps.extend([
        "Run audit after producing outputs; resolve every ERROR and inspect every REVIEW item.",
        "Write /app/output/result.json against the case output_contract with case_id, actual artifacts, style_config, asset_map, tool usage/provenance and uncertainties, then run verify_contract.py.",
    ])

    # --- report ------------------------------------------------------------
    declared_fig_outputs = [o for f in asset_map["figures"] for o in f.get("outputs", []) if o.get("source") not in (None, "", "proposed")]
    report = {
        "schema_version": SCHEMA_VERSION,
        "kind": "g01_plan_report",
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
            "resources_yaml": probe.get("path"),
            "resources_yaml_sha256": sha256_file(Path(probe["path"])) if probe.get("path") and Path(probe["path"]).is_file() else None,
            "spec_sha256": sha256_file(Path(spec_path)) if spec_path and Path(spec_path).is_file() else None,
        },
        "extraction": {
            "counts": {
                "objects": len(model["objects"]), "assets": len(model["assets"]), "references": len(model["references"]),
                "figures": len(asset_map["figures"]), "declared_figure_outputs": len(declared_fig_outputs),
                "proposed_outputs": sum(1 for f in asset_map["figures"] for o in f.get("outputs", []) if o.get("source") == "proposed"),
                "mapped_objects": len(object_assets.get("mappings", [])),
            },
            "origins": model["origins"],
            "mapping": asset_map["mapping_report"],
            "style": {
                "font_family": style["fonts"]["family"],
                "font_origin": style["fonts"]["origin"],
                "palette": [p["hex"] for p in style["palette"]],
                "palette_origin": style["palette_origin"],
                "stroke_width_px": style["strokes"]["width_px"],
                "stroke_width_origin": style["strokes"]["origin"],
                "color_aliases": style["color_aliases"],
                "color_alias_origins": style["color_alias_origins"],
                "color_mapping_summary": style["color_mapping_summary"],
            },
            "tool_choice": tool_choice,
            "ignored_spec_keys": sorted(set(spec.keys()) - ALLOWED_SPEC_KEYS),
        },
        "resources": probe,
        "routes": {f["id"]: f.get("routes", []) for f in asset_map["figures"]},
        "status_reasons": {"needs_mapping": needs_mapping, "blocked_by": blocked_by},
        "missing_tools": [m for m in [
            "image_generation_or_editing_tool" if (image_plan["requests"] and not image_tool) else None,
            "svg_rasterizer" if any(r.get("status") == "blocked_missing_renderer" for r in image_plan["render_actions"]) else None,
            "editable_svg_source" if any(str(a.get("status", "")).startswith("blocked_") for a in image_plan["svg_actions"]) else None,
        ] if m],
        "style_assumptions": style["assumptions"],
        "warnings": dedupe(warnings),
        "uncertainties": dedupe(uncertainties),
        "next_steps": next_steps,
        "artifacts": {
            "style_config": posix_path(out_dir / "style_config.json"),
            "asset_map": posix_path(out_dir / "asset_map.json"),
            "image_plan": posix_path(out_dir / "image_plan.json"),
            "plan_report": posix_path(out_dir / "plan_report.json"),
        },
    }

    if write:
        out_dir.mkdir(parents=True, exist_ok=True)
        write_json(out_dir / "style_config.json", style)
        write_json(out_dir / "asset_map.json", asset_map)
        write_json(out_dir / "image_plan.json", image_plan)
        write_json(out_dir / "plan_report.json", report)
    rc = 0 if status == "ready" else 3
    return {"style": style, "asset_map": asset_map, "image_plan": image_plan, "report": report}, rc


def command_plan(args: argparse.Namespace) -> int:
    case_path = Path(args.case)
    if not case_path.is_file():
        print(f"ERROR: case file not found: {case_path}", file=sys.stderr)
        return 2
    task_path: Optional[Path] = None
    if args.task:
        task_path = Path(args.task)
    else:
        default_task = case_path.parent / "task.md"
        if default_task.is_file():
            task_path = default_task
    input_root = Path(args.input_root) if args.input_root else None
    out_dir = Path(args.out or "/app/output")
    try:
        bundle, rc = execute_plan(case_path, task_path, args.spec, args.resources, input_root, out_dir, requested_tool=args.tool)
    except Exception as exc:
        print(f"ERROR: plan failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    report = bundle["report"]
    if args.json:
        print(json.dumps({"status": report["status"], "plan_report": report, "image_plan": bundle["image_plan"]}, ensure_ascii=False, indent=2))
    else:
        print(f"plan: {report['status']} | objects={report['extraction']['counts']['objects']} assets={report['extraction']['counts']['assets']} figures={report['extraction']['counts']['figures']} mapped={report['extraction']['counts']['mapped_objects']}")
        print(f"resources.yaml: {report['resources'].get('path') or 'NOT FOUND'}; image tools declared: {[t['name'] for t in report['resources'].get('image_tools', [])]}")
        print(f"artifacts: {out_dir}/style_config.json, asset_map.json, image_plan.json, plan_report.json")
        for w in report["warnings"]:
            print(f"WARN: {w}")
        for u in report["uncertainties"]:
            print(f"REVIEW: {u}")
        for s in report["status_reasons"]["needs_mapping"]:
            print(f"NEEDS MAPPING: {s}")
        for b in report["status_reasons"]["blocked_by"]:
            print(f"BLOCKED: {b}")
        print("NEXT:")
        for n in report["next_steps"]:
            print(f"  - {n}")
    return rc


# ---------------------------------------------------------------------------
# Self-test (synthetic fixture only; never a formal case answer)
# ---------------------------------------------------------------------------

def _selftest_dir() -> Path:
    base = Path(os.environ.get("TMPDIR") or os.environ.get("TEMP") or os.environ.get("TMP") or "/tmp")
    d = base / f"figure_series_selftest_{os.getpid()}"
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True, exist_ok=True)
    return d


def self_test() -> int:
    import base64
    import contextlib

    root = _selftest_dir()
    try:
        inp = root / "input"
        out = root / "output"
        (inp / "figures").mkdir(parents=True)
        (inp / "assets").mkdir(parents=True)
        (inp / "environment").mkdir(parents=True)
        out.mkdir(parents=True)
        (inp / "assets" / "mito.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 30"><ellipse cx="20" cy="15" rx="18" ry="11" fill="#1f4e79"/></svg>',
            encoding="utf-8", newline="\n",
        )
        svg = f'''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 800 500" width="800" height="500" data-orientation="left-to-right">
  <rect id="panel" x="10" y="10" width="780" height="480" fill="#ffffff" stroke="#123456" stroke-width="4"/>
  <g data-object="mitochondria" data-orientation="left-to-right">
    <image x="60" y="80" width="80" height="60" href="../assets/mito_old.svg" data-object="mitochondria"/>
    <circle data-node="1" cx="80" cy="180" r="8" fill="#ff00ff" stroke="#000000" stroke-width="2"/>
    <circle data-node="1" cx="120" cy="180" r="8" fill="#ff00ff" stroke="#000000" stroke-width="2"/>
    <circle data-node="1" cx="160" cy="180" r="8" fill="#ff00ff" stroke="#000000" stroke-width="2"/>
    <line x1="80" y1="180" x2="160" y2="180" stroke="#00ff00" stroke-width="4"/>
  </g>
  <g data-object="nucleus" data-orientation="center">
    <circle data-node="1" cx="500" cy="220" r="40" fill="#0000ff" stroke="#000000" stroke-width="2"/>
  </g>
  <text id="label1" x="350" y="420" font-family="Times New Roman" font-size="18" fill="#111111">Mitochondria</text>
  <text id="label2" x="500" y="450" font-family="Comic Sans MS" font-size="16" fill="#222222">Nucleus</text>
</svg>
'''
        (inp / "figures" / "fig1.svg").write_text(svg, encoding="utf-8", newline="\n")
        (inp / "task.md").write_text("Unify the series style: use Arial, one palette, unified stroke width and the supplied icon assets.\n", encoding="utf-8", newline="\n")
        case = {
            "case_id": "synthetic-g01-selftest",
            "objects": [
                {"id": "mitochondria", "name": "Mitochondria", "count": 3, "node_count": 3, "orientation": "left-to-right"},
                {"id": "nucleus", "name": "Nucleus", "count": 1, "node_count": 1, "orientation": "center"},
            ],
            "assets": [{"id": "mito", "path": "assets/mito.svg", "objects": ["mitochondria"]}],
            "style": {"font_family": "Arial", "palette": ["#1f4e79", "#c55a11", "#7f7f7f", "#2e7d32", "#6a1b9a", "#00838f"], "stroke_width_px": 1.5},
            "figures": [{"id": "fig1", "source": "figures/fig1.svg", "outputs": ["fig1_unified.svg"], "objects": ["mitochondria", "nucleus"]}],
            "outputs": ["fig1_unified.svg"],
        }
        (inp / "case.json").write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8", newline="\n")
        (inp / "environment" / "resources.yaml").write_text(
            "tools:\n  - name: image-edit-demo\n    type: image_editing\n    description: synthetic declared image editing tool for the self-test only\n    endpoint: https://invalid.example/not-called\n",
            encoding="utf-8", newline="\n",
        )

        # 1) YAML subset + resources parsing
        parsed = parse_yaml_subset((inp / "environment" / "resources.yaml").read_text(encoding="utf-8"))
        assert parsed["tools"][0]["name"] == "image-edit-demo", parsed
        # 2) plan with declared tool
        bundle, rc = execute_plan(inp / "case.json", inp / "task.md", None, None, None, out)
        rep = bundle["report"]
        assert rc == 0 and rep["status"] == "ready", (rc, rep["status"], rep["status_reasons"])
        assert rep["resources"]["found"] is True
        assert [t["name"] for t in rep["resources"]["image_tools"]] == ["image-edit-demo"], rep["resources"]["image_tools"]
        assert rep["extraction"]["counts"]["mapped_objects"] == 1
        assert bundle["image_plan"]["requests"] == [], bundle["image_plan"]["requests"]
        assert len(bundle["image_plan"]["svg_actions"]) == 1
        assert bundle["style"]["fonts"]["family"] == "Arial"
        assert set(bundle["style"]["color_aliases"].values()) <= set(bundle["style"]["allowed_colors"])
        assert bundle["asset_map"]["objects"][0]["asset_id"] == "mito"
        assert bundle["asset_map"]["objects"][0]["asset_href"] == "assets/mito.svg"
        for name in ("style_config.json", "asset_map.json", "image_plan.json", "plan_report.json"):
            assert (out / name).is_file(), name

        # 3) apply-svg
        style = bundle["style"]
        asset_map = bundle["asset_map"]
        apply_rep, arc = apply_style_to_svg(inp / "figures" / "fig1.svg", out / "fig1_unified.svg", style, asset_map, out)
        write_json(out / "fig1_unified.svg.apply_report.json", apply_rep)
        assert arc == 0, (arc, apply_rep["errors"], apply_rep["uncertainties"])
        assert apply_rep["status"] == "pass", apply_rep["status"]
        assert apply_rep["structure"]["match"] is True
        assert apply_rep["invariants_after"]["object_node_counts"] == {"mitochondria": 3, "nucleus": 1}, apply_rep["invariants_after"]["object_node_counts"]
        assert apply_rep["invariants_after"]["orientation_markers"]["mitochondria"] == "left-to-right"
        out_text = (out / "fig1_unified.svg").read_text(encoding="utf-8")
        assert "Arial" in out_text and "Times New Roman" not in out_text and "Comic Sans MS" not in out_text
        assert "../assets/mito_old.svg" not in out_text and 'href="assets/mito.svg"' in out_text
        assert (out / "assets" / "mito.svg").is_file()
        assert 'stroke-width="1.5"' in out_text
        # text content preserved
        re_root = reparse_svg_bytes((out / "fig1_unified.svg").read_bytes())
        assert [t["text"] for t in svg_snapshot(re_root)["text_lines"]] == ["Mitochondria", "Nucleus"]
        # colours now all within palette/tokens
        src_style = audit_svg_style(re_root, style)
        assert src_style["violations"] == [], src_style["violations"]

        # 4) audit pass
        ns = argparse.Namespace(case=str(inp / "case.json"), out=str(out), spec=None, resources=None, tool=None, report=None, json=False)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            ac = command_audit(ns)
        assert ac == 0, (ac, buf.getvalue())
        arep = read_json(out / "series_audit.json")
        assert arep["status"] == "pass", (arep["status"], arep["errors"], arep["uncertainties"], arep["warnings"])
        assert arep["files"][0]["checks"]["structure"]["match"] is True
        assert arep["files"][0]["checks"]["objects"]["status"] == "pass"
        assert arep["files"][0]["checks"]["icons"]["unresolved_refs"] == []

        # 5) tampered geometry must fail structural check
        tampered = root / "tampered"
        shutil.copytree(out, tampered)
        t_text = (tampered / "fig1_unified.svg").read_text(encoding="utf-8").replace('x="10" y="10"', 'x="11" y="10"', 1)
        (tampered / "fig1_unified.svg").write_text(t_text, encoding="utf-8", newline="\n")
        trep = audit_svg_file(tampered / "fig1_unified.svg", "fig1_unified.svg", tampered, asset_map["figures"][0], style, asset_map)
        assert trep["status"] == "fail" and any("structure differs" in e for e in trep["errors"]), trep["errors"]
        # tampered colour must fail style audit
        t_text2 = (out / "fig1_unified.svg").read_text(encoding="utf-8").replace("#1f4e79", "#ff0000", 1)
        (tampered / "fig1_unified.svg").write_text(t_text2, encoding="utf-8", newline="\n")
        trep2 = audit_svg_file(tampered / "fig1_unified.svg", "fig1_unified.svg", tampered, asset_map["figures"][0], style, asset_map)
        assert trep2["status"] == "fail" and any("style:palette" in e for e in trep2["errors"]), trep2["errors"]

        # 6) missing output must fail audit
        empty_out = root / "empty_out"
        empty_out.mkdir()
        shutil.copyfile(out / "style_config.json", empty_out / "style_config.json")
        shutil.copyfile(out / "asset_map.json", empty_out / "asset_map.json")
        shutil.copyfile(out / "image_plan.json", empty_out / "image_plan.json")
        ns2 = argparse.Namespace(case=str(inp / "case.json"), out=str(empty_out), spec=None, resources=None, tool=None, report=None, json=False)
        with contextlib.redirect_stdout(io.StringIO()):
            ac2 = command_audit(ns2)
        assert ac2 == 2, ac2
        arep2 = read_json(empty_out / "series_audit.json")
        assert any("missing or empty" in e for e in arep2["errors"]), arep2["errors"]

        # 7) image-tool route without resources.yaml: blocked, tool not fabricated
        inp2 = root / "input2"
        (inp2 / "figures").mkdir(parents=True)
        png_bytes = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
        (inp2 / "figures" / "raster.png").write_bytes(png_bytes)
        case2 = {
            "case_id": "synthetic-g01-selftest-raster",
            "objects": [{"id": "cell", "name": "Cell", "count": 1}],
            "style": {"font_family": "Arial", "palette": ["#1f4e79"]},
            "figures": [{"id": "figR", "source": "figures/raster.png", "outputs": ["figR_unified.png"], "objects": ["cell"]}],
            "outputs": ["figR_unified.png"],
        }
        (inp2 / "case.json").write_text(json.dumps(case2, ensure_ascii=False), encoding="utf-8", newline="\n")
        out2 = root / "output2"
        out2.mkdir()
        b2, rc2 = execute_plan(inp2 / "case.json", None, None, None, None, out2)
        r2 = b2["report"]
        assert rc2 == 3 and r2["status"] == "blocked_missing_tool", (rc2, r2["status"], r2["status_reasons"])
        assert b2["image_plan"]["resources"]["image_tools"] == []
        assert b2["image_plan"]["requests"][0]["status"] == "blocked_missing_image_tool"
        assert b2["image_plan"]["requests"][0]["tool"] is None
        assert b2["image_plan"]["requests"][0]["prompt"]  # prompt prepared, but nothing generated
        assert "Cell" in b2["image_plan"]["requests"][0]["prompt"]
        # no image output was fabricated by plan
        assert not (out2 / "figR_unified.png").exists()
        # audit of that out dir must fail (missing required output) and record missing tool
        ns3 = argparse.Namespace(case=str(inp2 / "case.json"), out=str(out2), spec=None, resources=None, tool=None, report=None, json=False)
        with contextlib.redirect_stdout(io.StringIO()):
            ac3 = command_audit(ns3)
        assert ac3 == 2, ac3
        arep3 = read_json(out2 / "series_audit.json")
        assert "image_generation_or_editing_tool" in arep3["missing_tools"], arep3["missing_tools"]

        # 8) spec override fixes a mapping gap (label fixtures as synthetic spec)
        inp3 = root / "input3"
        (inp3 / "figures").mkdir(parents=True)
        (inp3 / "figures" / "a.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect x="1" y="1" width="20" height="20" fill="#ff00ff"/></svg>', encoding="utf-8", newline="\n")
        (inp3 / "case.json").write_text(json.dumps({"case_id": "synthetic-spec", "figures": ["figures/a.svg"]}, ensure_ascii=False), encoding="utf-8", newline="\n")
        out3 = root / "output3"
        b3, rc3 = execute_plan(inp3 / "case.json", None, None, None, None, out3)
        assert b3["report"]["status"] == "needs_agent_mapping" and rc3 == 3, (b3["report"]["status"], rc3)
        spec3 = {
            "case_id": "synthetic-spec",
            "objects": [{"id": "box", "name": "Box", "count": 1}],
            "figures": [{"id": "figA", "source": "figures/a.svg", "outputs": ["figA_unified.svg"], "objects": ["box"]}],
            "style": {"font_family": "Arial", "palette": ["#1f4e79"], "object_colors": {"box": "#1f4e79"}},
        }
        spec_path = root / "spec.json"
        spec_path.write_text(json.dumps(spec3), encoding="utf-8", newline="\n")
        b3b, rc3b = execute_plan(inp3 / "case.json", None, str(spec_path), None, None, out3)
        assert rc3b == 0 and b3b["report"]["status"] == "ready", (rc3b, b3b["report"]["status"], b3b["report"]["status_reasons"])
        assert b3b["style"]["object_colors"] == {"box": "#1f4e79"}
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print("figure_series self-test: PASS (plan->apply->audit, structure tamper, palette tamper, missing output, missing tool, spec override)")
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="figure_series.py",
        description="G01 series-figure asset/style unification: plan, apply-svg, audit.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  figure_series.py plan --case /input/case.json --task /input/task.md --out /app/output\n"
            "  figure_series.py apply-svg --svg /input/figures/fig1.svg --out /app/output/fig1_unified.svg --style /app/output/style_config.json --asset-map /app/output/asset_map.json\n"
            "  figure_series.py audit --case /input/case.json --out /app/output\n"
            "Exit codes: 0 pass/ready, 3 needs review/mapping/missing tool, 2 hard failure.\n"
        ),
    )
    parser.add_argument("command", nargs="?", choices=["plan", "apply-svg", "audit"], help="plan | apply-svg | audit")
    parser.add_argument("--case", default="/input/case.json", help="path to /input/case.json (default: /input/case.json)")
    parser.add_argument("--task", default=None, help="path to task.md (default: task.md next to the case)")
    parser.add_argument("--spec", default=None, help="optional JSON spec written by the agent from explicit input (overrides extracted objects/assets/figures/outputs and style fields)")
    parser.add_argument("--resources", default=None, help="explicit path to environment/resources.yaml (default: search runtime paths)")
    parser.add_argument("--input-root", default=None, help="input directory used for file discovery (default: directory of --case)")
    parser.add_argument("--out", default=None, help="output directory for plan/audit (default: /app/output); output SVG file for apply-svg")
    parser.add_argument("--tool", default=None, help="request a specific image tool name; accepted only if declared in environment/resources.yaml")
    parser.add_argument("--svg", default=None, help="apply-svg: source editable SVG path")
    parser.add_argument("--style", default=None, help="apply-svg: style_config.json path (default: style_config.json next to --out)")
    parser.add_argument("--asset-map", default=None, help="apply-svg: asset_map.json path (default: asset_map.json next to the style config)")
    parser.add_argument("--out-dir", default=None, help="apply-svg: output root directory for assets/ and default style lookup (default: directory of --out)")
    parser.add_argument("--report", default=None, help="path for the JSON report (default: next to the output)")
    parser.add_argument("--skip-asset-copy", action="store_true", help="apply-svg: do not copy mapped assets into <out-dir>/assets")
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
    if args.command == "audit":
        return command_audit(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())



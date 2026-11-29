"""Read the harness input.

The harness gives ``/input/case.json`` and ``/input/task.md``; the case file
declares the materials and the output contract.  Real cases differ in shape
(``inputs``/``materials``/``files``, string or object entries), so the loader
accepts all of them and records what it could not resolve instead of guessing.
"""

from __future__ import annotations

import json
import os

from . import scanner

TEXT_EXTS = (".tex", ".md", ".markdown", ".txt", ".csv", ".tsv", ".bib", ".json",
             ".yaml", ".yml", ".rst", ".org", ".html")
SKIP_NAMES = {"case.json", "task.md", "readme.md", "instructions.md", "prompt.md",
              "output_contract.json"}
SKIP_DIRS = {"build", "out", "output", "outputs", "work", "__pycache__", ".git"}


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return list(value.values())
    if isinstance(value, str):
        return [value]
    return []


def _entry_path(entry):
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        for key in ("path", "file", "rel", "relpath", "name", "source"):
            if isinstance(entry.get(key), str):
                return entry[key]
        values = [v for k, v in entry.items() if isinstance(v, str)]
        if len(values) == 1:
            return values[0]
    return None


def load(input_path, default_root="/input"):
    """Return a case description.

    ``input_path`` may be case.json, a directory (case dir or project) or a
    single .tex file.  When it is absent the harness default /input is used.
    """
    input_path = input_path or default_root
    info = {
        "input_path": input_path, "case_dir": None, "case_id": None,
        "task": "", "declared": [], "missing_declared": [], "materials": [],
        "contract_fields": [], "language": None, "engine": None,
        "template": None, "raw": {}, "warnings": [], "main_hint": None,
    }
    path = os.path.abspath(input_path)
    case_file = None
    if os.path.isfile(path):
        if path.lower().endswith(".json"):
            case_file = path
            info["case_dir"] = os.path.dirname(path)
        else:
            info["case_dir"] = os.path.dirname(path)
            info["main_hint"] = os.path.basename(path)
    elif os.path.isdir(path):
        info["case_dir"] = path
        for cand in ("case.json", "input.json", "task.json"):
            if os.path.isfile(os.path.join(path, cand)):
                case_file = os.path.join(path, cand)
                break
    else:
        info["warnings"].append("input path does not exist: %s" % input_path)
        # Never fall back to the parent of a missing path: for the harness
        # default /input that would be "/" and the material walk would scan the
        # whole filesystem.
        info["case_dir"] = None

    raw = {}
    if case_file:
        try:
            with open(case_file, "r", encoding="utf-8-sig") as fh:
                raw = json.load(fh)
        except Exception as exc:
            info["warnings"].append("case.json is not valid JSON: %s" % exc)
            raw = {}
    info["raw"] = raw if isinstance(raw, dict) else {}
    raw = info["raw"]

    info["case_id"] = _first(raw, ("case_id", "caseId", "id", "task_id"))
    if not info["case_id"]:
        info["case_id"] = os.path.basename(info["case_dir"] or "case")
    info["task"] = _first(raw, ("task", "instruction", "instructions", "prompt", "description")) or ""
    info["language"] = _first(raw, ("language", "lang", "locale"))
    info["engine"] = _first(raw, ("engine", "tex_engine"))
    info["template"] = _first(raw, ("template", "class", "documentclass"))
    info["title"] = _first(raw, ("title", "paper_title", "manuscript_title"))
    authors = raw.get("authors") or raw.get("author") or raw.get("author_names")
    if isinstance(authors, str):
        authors = [authors]
    if isinstance(authors, list):
        info["authors"] = [a for a in authors if isinstance(a, str) and a.strip()]
    else:
        info["authors"] = []

    contract = raw.get("output_contract") or raw.get("outputContract") or raw.get("contract")
    fields = []
    if isinstance(contract, dict):
        fields = _as_list(contract.get("fields") or contract.get("required") or
                          contract.get("keys") or contract.get("outputs"))
    elif isinstance(contract, list):
        fields = contract
    elif isinstance(contract, str):
        fields = [contract]
    info["contract_fields"] = [str(f) for f in fields if isinstance(f, (str, int))]

    declared = []
    for key in ("inputs", "materials", "files", "documents", "sources", "artifacts"):
        for entry in _as_list(raw.get(key)):
            p = _entry_path(entry)
            if p:
                declared.append(p)
    info["declared"] = declared

    # task.md travels with the case and is a requirement source, not a material.
    task_md = os.path.join(info["case_dir"], "task.md") if info["case_dir"] else None
    if task_md and os.path.isfile(task_md):
        text = scanner.read_text(task_md) or ""
        if not info["task"]:
            info["task"] = text
        info["task_md"] = text

    root = info["case_dir"]
    resolved = []
    for rel in (declared if root else []):
        rel = rel.replace("\\", "/")
        full = os.path.join(root, rel)
        if os.path.isfile(full) or os.path.isdir(full):
            resolved.append(rel)
        else:
            info["missing_declared"].append(rel)

    # Everything else in the case directory is a candidate material too; the
    # harness often drops files next to case.json without listing them.
    present = []
    if root and os.path.isdir(root):
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS and not d.startswith(".")]
            for name in sorted(filenames):
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, root).replace("\\", "/")
                if name.lower() in SKIP_NAMES:
                    continue
                ext = os.path.splitext(name)[1].lower()
                if ext not in TEXT_EXTS and ext not in (".pdf", ".png", ".jpg", ".jpeg", ".eps", ".bib"):
                    continue
                if rel not in present:
                    present.append(rel)

    info["materials"] = [{"rel": r, "declared": r in resolved, "kind": _kind(r)}
                         for r in present]
    if not present:
        info["warnings"].append("no material files found next to case.json")

    # Inline text in case.json is a material as well.
    inline = []
    for key in ("text", "manuscript", "content", "source_text", "draft", "document"):
        value = raw.get(key)
        if isinstance(value, str) and len(value.strip()) > 40:
            inline.append({"key": key, "text": value})
    info["inline"] = inline
    return info


def _first(raw, keys):
    for key in keys:
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _kind(rel):
    ext = os.path.splitext(rel)[1].lower()
    return {
        ".tex": "tex", ".bib": "bib", ".csv": "csv", ".tsv": "csv",
        ".md": "markdown", ".markdown": "markdown", ".txt": "text",
        ".json": "json", ".yaml": "yaml", ".yml": "yaml", ".rst": "text",
        ".org": "text", ".html": "text",
        ".pdf": "pdf", ".png": "image", ".jpg": "image", ".jpeg": "image",
        ".eps": "image",
    }.get(ext, "other")


def project_root(case):
    """Where the .tex sources live."""
    return case.get("case_dir") or "."


def find_main(case):
    """Best candidate for the main .tex file, or None."""
    root = project_root(case)
    if not root or not os.path.isdir(root):
        return None
    rels = [m["rel"] for m in case.get("materials", []) if m["kind"] == "tex"]
    for rel in case.get("materials", []):
        if rel["rel"] == case.get("main_hint"):
            return rel["rel"]
    if not rels:
        rels = scanner.discover_tex(root)
    if not rels:
        return None
    main, _ = scanner.pick_main(root, rels)
    return main

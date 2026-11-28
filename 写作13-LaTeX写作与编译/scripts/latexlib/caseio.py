"""Case ingestion.

A Playground case is ``/input/case.json`` plus whatever files sit next to it.
The shape of ``case.json`` is not fixed across tasks, so this module reads it
defensively and records every assumption it makes:

* ``output_contract`` may be ``{"fields": [...]}``, a bare list, or a mapping of
  field -> description.  All three are normalised to an ordered list.
* ``inputs``/``materials``/``files`` may be strings, dicts, or nested lists;
  each entry is resolved against the case directory and reported missing when
  it does not exist (a missing declared material is a gap, not a silent skip).
* A ``template``/``class``/``main_tex`` hint is honoured when present, but a
  wrong hint never overrides what is actually on disk.
"""

from __future__ import annotations

import os
import re

from . import textutil

TEX_EXT = (".tex", ".ltx")
BIB_EXT = (".bib",)
CLASS_EXT = (".cls", ".sty", ".bst", ".clo")
DOC_EXT = (".md", ".markdown", ".txt", ".rst")
DATA_EXT = (".json", ".csv", ".tsv", ".yaml", ".yml", ".toml", ".ini")
IMG_EXT = (".png", ".jpg", ".jpeg", ".pdf", ".eps", ".svg")

TASK_NAMES = {"case.json", "task.md", "readme.md", "instructions.md", "prompt.md"}

# Directories that hold *outputs* of a previous run, not case material.  Without
# this list a second run would treat its own deliverables as input.
OUTPUT_DIRS = {
    "output", "outputs", "out", "result", "work", "build", "_fixtures",
    "selftest", "benchmark", "example_output", "dist", "tmp", "temp",
}


def load_case(input_path):
    """Return a normalised case dict.

    ``input_path`` may be a case.json, a directory holding one, or any file -
    the directory is then the case root.
    """
    info = {
        "case_id": None, "case_dir": None, "case_json": None,
        "raw": {}, "task_text": "", "contract_fields": [],
        "contract_raw": None, "declared_inputs": [], "materials": [],
        "missing_declared": [], "notes": [], "title": None, "authors": [],
        "abstract": None, "hints": {}, "warnings": [],
    }
    if not input_path:
        info["warnings"].append("no input path")
        return info
    p = os.path.abspath(input_path)
    if os.path.isdir(p):
        case_dir = p
        case_json = os.path.join(p, "case.json")
    elif os.path.basename(p).lower() == "case.json":
        case_dir = os.path.dirname(p)
        case_json = p
    else:
        case_dir = os.path.dirname(p)
        case_json = os.path.join(case_dir, "case.json")
    info["case_dir"] = case_dir
    if os.path.isfile(case_json):
        data = textutil.read_json(case_json, {}) or {}
        info["case_json"] = case_json
        info["raw"] = data if isinstance(data, dict) else {"_": data}
    else:
        info["warnings"].append("case.json not found in %s" % case_dir)

    raw = info["raw"]
    info["case_id"] = _first(raw, ("case_id", "caseId", "id", "case", "slug"))
    if not info["case_id"]:
        info["case_id"] = os.path.basename(case_dir.rstrip("\\/")) or "case"

    contract = _first(raw, ("output_contract", "outputContract", "contract",
                            "outputs", "expected_outputs", "expected"))
    info["contract_raw"] = contract
    info["contract_fields"] = _contract_fields(contract)

    task = _first(raw, ("task", "task_md", "instruction", "instructions", "prompt", "goal"))
    if isinstance(task, str) and task.strip():
        info["task_text"] = task
    for cand in ("task.md", "TASK.md", "instructions.md", "prompt.md"):
        tp = os.path.join(case_dir, cand)
        if os.path.isfile(tp):
            txt, _ = textutil.read_text(tp)
            info["task_text"] = (info["task_text"] + "\n\n" + txt).strip() if info["task_text"] else txt
            break

    info["title"] = _first(raw, ("title", "paper_title", "name"))
    authors = _first(raw, ("authors", "author", "by"))
    if isinstance(authors, str):
        authors = [a.strip() for a in re.split(r"[;,]", authors) if a.strip()]
    info["authors"] = authors or []
    info["abstract"] = _first(raw, ("abstract", "summary"))

    for key in ("template", "template_dir", "documentclass", "docclass", "main_tex",
                "main", "bib", "bibliography", "style", "language", "venue"):
        val = _first(raw, (key,))
        if val:
            info["hints"][key] = val

    declared = []
    for key in ("inputs", "materials", "files", "sources", "input_files", "artifacts"):
        val = raw.get(key)
        if val:
            declared.extend(_flatten_paths(val))
    resolved = []
    for item in declared:
        if not isinstance(item, str) or not item.strip():
            continue
        cand = item if os.path.isabs(item) else os.path.join(case_dir, item)
        if os.path.exists(cand):
            resolved.append(os.path.abspath(cand))
        else:
            info["missing_declared"].append(item)
    info["declared_inputs"] = resolved

    info["materials"] = discover_materials(case_dir, resolved)
    return info


def _first(raw, keys):
    for k in keys:
        if k in raw and raw[k] not in (None, "", [], {}):
            return raw[k]
    lower = {str(k).lower(): k for k in raw}
    for k in keys:
        lk = k.lower()
        if lk in lower:
            v = raw[lower[lk]]
            if v not in (None, "", [], {}):
                return v
    return None


def _contract_fields(contract):
    """Normalise the many shapes of output_contract into an ordered field list."""
    if contract is None:
        return []
    if isinstance(contract, str):
        return [contract]
    if isinstance(contract, list):
        out = []
        for item in contract:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict):
                for key in ("name", "field", "key", "id", "path"):
                    if item.get(key):
                        out.append(str(item[key]))
                        break
        return _uniq(out)
    if isinstance(contract, dict):
        for key in ("fields", "required", "keys", "columns", "outputs"):
            if isinstance(contract.get(key), list):
                return _contract_fields(contract[key])
        if all(isinstance(v, str) for v in contract.values()):
            return _uniq(list(contract.keys()))
        out = []
        for key, val in contract.items():
            out.append(str(key))
            if isinstance(val, dict) and isinstance(val.get("fields"), list):
                out.extend(str(x) for x in val["fields"])
        return _uniq([o for o in out if o not in ("fields", "notes", "note")])
    return []


def _uniq(seq):
    seen, out = set(), []
    for x in seq:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _flatten_paths(val, depth=0):
    out = []
    if depth > 4:
        return out
    if isinstance(val, str):
        out.append(val)
    elif isinstance(val, list):
        for item in val:
            out.extend(_flatten_paths(item, depth + 1))
    elif isinstance(val, dict):
        for key in ("path", "file", "name", "src", "uri", "url"):
            if isinstance(val.get(key), str):
                out.append(val[key])
                break
        else:
            for key, sub in val.items():
                if isinstance(sub, (list, dict)):
                    out.extend(_flatten_paths(sub, depth + 1))
    return out


def classify(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in TEX_EXT:
        return "tex"
    if ext in BIB_EXT:
        return "bib"
    if ext in CLASS_EXT:
        return "class"
    if ext in DOC_EXT:
        return "doc"
    if ext in DATA_EXT:
        return "data"
    if ext in IMG_EXT:
        return "image"
    return "other"


def discover_materials(case_dir, declared=()):
    """Every file under the case dir that a LaTeX task could consume."""
    mats = []
    seen = set()
    candidates = list(declared) + textutil.walk_files(case_dir, skip_dirs=OUTPUT_DIRS)
    for path in candidates:
        p = os.path.abspath(path)
        if p in seen or not os.path.isfile(p):
            continue
        rel_parts = textutil.rel(p, case_dir).split("/")[:-1]
        if any(part.lower() in OUTPUT_DIRS for part in rel_parts):
            continue
        name = os.path.basename(p).lower()
        if name in TASK_NAMES:
            continue
        if os.path.dirname(p) == os.path.abspath(case_dir) and name == "case.json":
            continue
        seen.add(p)
        mats.append({
            "path": p,
            "rel": textutil.rel(p, case_dir),
            "kind": classify(p),
            "bytes": os.path.getsize(p),
            "declared": p in set(declared),
        })
    mats.sort(key=lambda m: (m["kind"] != "tex", textutil.natural_key(m["rel"])))
    return mats


def find_tex_project(case_dir, materials):
    """Locate the main .tex file: the one with \\documentclass, preferring hints."""
    tex_files = [m["path"] for m in materials if m["kind"] == "tex"]
    if not tex_files:
        return None, [], ["case 目录里没有 .tex 文件"]
    mains = []
    notes = []
    for path in tex_files:
        text, _ = textutil.read_text(path, "")
        if re.search(r"\\documentclass", text):
            mains.append(path)
    if not mains:
        notes.append("有 %d 个 .tex，但没有一个含 \\documentclass；按包含关系推断" % len(tex_files))
        included = set()
        blobs = {}
        for path in tex_files:
            text, _ = textutil.read_text(path, "")
            blobs[path] = text
            for m in re.finditer(r"\\(?:input|include|subfile)\s*\{([^}]*)\}", text):
                included.add(os.path.basename(m.group(1)).replace(".tex", ""))
        root = [p for p in tex_files
                if os.path.splitext(os.path.basename(p))[0] not in included]
        if root:
            return root[0], tex_files, notes
        return tex_files[0], tex_files, notes
    if len(mains) == 1:
        return mains[0], tex_files, notes
    # prefer main.tex / paper.tex / manuscript.tex, then the largest
    for pref in ("main.tex", "paper.tex", "manuscript.tex", "article.tex", "ms.tex"):
        for path in mains:
            if os.path.basename(path).lower() == pref:
                notes.append("多个候选主文件，按文件名优先选 %s" % pref)
                return path, tex_files, notes
    best = max(mains, key=lambda p: os.path.getsize(p))
    notes.append("多个含 \\documentclass 的文件，选最大的 %s" % os.path.basename(best))
    return best, tex_files, notes

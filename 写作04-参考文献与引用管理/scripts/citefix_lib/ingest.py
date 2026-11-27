"""Case discovery: find the manuscript, the library and the target style.

The evaluator hands over ``/input/case.json`` plus ``task.md`` and whatever
material the case ships.  Case shapes differ: sometimes ``case.json`` names every
file, sometimes it only names a directory, sometimes the manuscript *is* the
input and the bibliography sits beside it.  This module resolves all of that, and
when it cannot, it says what it looked for instead of guessing silently.

Nothing here reads a file it was not pointed at, and a declared path that does
not exist becomes a reported gap, never an empty substitute.
"""
import json
import os
import re

from . import textutil as T

MANUSCRIPT_EXT = {".md": 5, ".markdown": 5, ".tex": 4, ".docx": 3, ".txt": 2,
                  ".rst": 2, ".pdf": 1}
LIBRARY_EXT = {".bib": 5, ".ris": 4, ".enw": 4, ".nbib": 3, ".csl": 3, ".json": 2,
               ".csv": 2, ".tsv": 2, ".txt": 1}

CASE_FILE_NAMES = ("case.json", "input.json", "task.json")
TASK_FILE_NAMES = ("task.md", "task.txt", "instruction.md", "instructions.md",
                   "prompt.md", "requirements.md", "要求.md")

STYLE_HINTS = [
    ("gbt7714-2015-author", [r"著者[-—\s]*出版年", r"author[- ]date", r"著者出版年制"]),
    ("gbt7714-2015", [r"GB\s*/?\s*T\s*7714", r"GB\s*7714", r"国标", r"顺序编码制", r"顺序编码"]),
    ("apa7", [r"\bAPA\b", r"apastyle"]),
    ("ieee", [r"\bIEEE\b"]),
    ("vancouver", [r"vancouver", r"温哥华"]),
    ("nature", [r"\bnature\b(?!\s*(?:of|and))"]),
    ("harvard", [r"harvard", r"哈佛"]),
    ("acs", [r"\bACS\b"]),
]


class Case(object):
    def __init__(self):
        self.case_id = ""
        self.input_path = ""
        self.base = ""
        self.raw = {}
        self.task_text = ""
        self.task_path = ""
        self.manuscript_path = ""
        self.manuscript_candidates = []
        self.library_paths = []
        self.library_candidates = []
        self.other_files = []
        self.style_id = ""
        self.style_source = ""
        self.style_candidates = []
        self.output_contract = {}
        self.options = {}
        self.notes = []
        self.gaps = []
        self.warnings = []

    def to_dict(self):
        return {
            "case_id": self.case_id, "input_path": self.input_path,
            "manuscript": self.manuscript_path, "libraries": self.library_paths,
            "style": self.style_id, "style_source": self.style_source,
            "style_candidates": self.style_candidates,
            "output_contract_fields": list((self.output_contract.get("fields") or [])),
            "task_chars": len(self.task_text), "options": self.options,
            "notes": self.notes, "gaps": self.gaps, "warnings": self.warnings,
            "other_files": self.other_files,
        }


def discover(path, cli_task="", cli_style="", cli_manuscript="", cli_library=None):
    """Resolve a case from a directory, a case.json, or a bare manuscript."""
    case = Case()
    case.input_path = os.path.abspath(path)
    if os.path.isdir(case.input_path):
        case.base = case.input_path
        files = _list_files(case.base)
        case_file = _first_existing(case.base, CASE_FILE_NAMES)
        if case_file:
            case.raw = _load_json(case_file)
            case.notes.append("case file: %s" % os.path.basename(case_file))
    elif os.path.isfile(case.input_path):
        case.base = os.path.dirname(case.input_path) or "."
        ext = os.path.splitext(case.input_path)[1].lower()
        if ext == ".json":
            case.raw = _load_json(case.input_path)
            if not _looks_like_case(case.raw):
                case.raw = {"materials": [os.path.basename(case.input_path)]}
                case.notes.append("json input does not look like a case file; treating it as a material")
        files = _list_files(case.base)
        files = [f for f in files if os.path.abspath(f) != case.input_path] + [case.input_path]
    else:
        case.gaps.append("input path does not exist: %s" % path)
        files = []

    case.case_id = _str(case.raw.get("case_id") or case.raw.get("id") or case.raw.get("case")
                        or case.raw.get("name") or "")
    if not case.case_id:
        case.case_id = os.path.basename(case.base.rstrip("/\\")) or "case"

    # ---- task text
    task_file = _first_existing(case.base, TASK_FILE_NAMES)
    if task_file:
        case.task_text, enc, note = T.read_text(task_file)
        case.task_path = task_file
        if note:
            case.notes.append("task.md: " + note)
    for key in ("task", "instruction", "instructions", "prompt", "requirement",
                "requirements", "brief"):
        v = case.raw.get(key)
        if isinstance(v, str) and len(v) > len(case.task_text) and not os.path.exists(v):
            case.task_text = v
    if cli_task:
        case.task_text = (case.task_text + "\n" + cli_task).strip()

    # ---- declared materials
    declared = []
    for key in ("inputs", "input", "files", "materials", "sources", "documents",
                "attachments", "attachments_paths", "paths"):
        declared.extend(_as_paths(case.raw.get(key)))
    manuscript_declared = []
    for key in ("manuscript", "paper", "draft", "article", "document", "text_file",
                "source_manuscript", "main"):
        manuscript_declared.extend(_as_paths(case.raw.get(key)))
    library_declared = []
    for key in ("bibliography", "bibliographies", "references", "reference_list",
                "library", "libraries", "bib", "refs", "citations", "citation_library"):
        library_declared.extend(_as_paths(case.raw.get(key)))

    resolved = []
    for p in declared + manuscript_declared + library_declared:
        rp = _resolve(p, case.base)
        if rp and rp not in resolved:
            resolved.append(rp)
    for rp in resolved:
        if not os.path.exists(rp):
            case.gaps.append("declared file not found: %s" % rp)
    existing = [p for p in resolved if os.path.exists(p)]

    # ---- classify
    pool = list(existing)
    if not pool:
        pool = [f for f in files if _is_material(f)]
        case.notes.append("no declared materials; scanning %d files beside the case" % len(pool))
    pool = _drop_case_files(pool)
    man, lib = _classify(pool)
    if cli_manuscript:
        mp = _resolve(cli_manuscript, case.base) or cli_manuscript
        if os.path.exists(mp):
            man = [(5, mp)]
        else:
            case.gaps.append("--manuscript not found: %s" % cli_manuscript)
    if cli_library:
        libs = []
        for p in cli_library:
            rp = _resolve(p, case.base) or p
            if os.path.exists(rp):
                libs.append((5, rp))
            else:
                case.gaps.append("--library not found: %s" % p)
        if libs:
            lib = libs
    man.sort(key=lambda x: (-x[0], x[1]))
    lib.sort(key=lambda x: (-x[0], x[1]))
    case.manuscript_candidates = [p for _, p in man]
    case.library_candidates = [p for _, p in lib]
    if man:
        case.manuscript_path = man[0][1]
        if len(man) > 1:
            case.notes.append("manuscript candidates: %s" % ", ".join(
                "%s(rank %d)" % (os.path.basename(p), r) for r, p in man))
    else:
        case.gaps.append("no manuscript found (looked for .md/.tex/.docx/.txt/.pdf)")
    case.library_paths = [p for _, p in lib]
    case.other_files = [os.path.basename(f) for f in pool
                        if f not in case.library_paths and f != case.manuscript_path]

    # ---- style
    style, source, cands = _resolve_style(case, cli_style)
    case.style_id = style
    case.style_source = source
    case.style_candidates = cands

    # ---- output contract
    oc = case.raw.get("output_contract")
    if isinstance(oc, dict):
        case.output_contract = oc
    elif isinstance(oc, list):
        case.output_contract = {"fields": oc}
    for key in ("output_fields", "required_fields", "expected_outputs", "fields"):
        v = case.raw.get(key)
        if isinstance(v, list) and v and not case.output_contract.get("fields"):
            case.output_contract = {"fields": [str(x) for x in v]}
    if isinstance(case.output_contract.get("fields"), str):
        case.output_contract["fields"] = [case.output_contract["fields"]]
    case.output_contract["fields"] = [str(f) for f in (case.output_contract.get("fields") or [])]

    # ---- options
    opts = case.raw.get("options") or case.raw.get("settings") or {}
    if isinstance(opts, dict):
        case.options.update({k: v for k, v in opts.items()})
    for key in ("numbering", "uncited", "keep_uncited", "prune_uncited", "emphasis",
                "merge_threshold", "dedupe", "dry_run"):
        if key in case.raw:
            case.options[key] = case.raw[key]
    return case


def _resolve_style(case, cli_style):
    cands = []
    explicit = ""
    for key in ("style", "citation_style", "target_style", "reference_style",
                "ref_style", "format", "target_format", "citation_format"):
        v = case.raw.get(key)
        if isinstance(v, str) and v.strip():
            explicit = v.strip()
            break
        if isinstance(v, dict):
            for kk in ("id", "name", "style"):
                if isinstance(v.get(kk), str):
                    explicit = v[kk]
                    break
            if explicit:
                break
    if cli_style:
        return cli_style, "command line", [cli_style]
    if explicit:
        from . import style as S
        spec = S.get_style(explicit)
        return spec.id, "case.json field (%s)" % explicit, [spec.id]
    text = (case.task_text or "") + "\n" + json.dumps(
        {k: v for k, v in case.raw.items() if isinstance(v, (str, list))}, ensure_ascii=False)[:4000]
    for sid, pats in STYLE_HINTS:
        for pat in pats:
            if re.search(pat, text, re.I):
                cands.append(sid)
    # de-duplicate, keep order
    seen = []
    for c in cands:
        if c not in seen:
            seen.append(c)
    if seen:
        return seen[0], "task text", seen
    return "gbt7714-2015", "default (no style named in the case)", []


def _load_json(path):
    try:
        text, enc, note = T.read_text(path)
        data = json.loads(text)
        return data if isinstance(data, dict) else {"materials": data}
    except Exception as exc:
        return {"__error__": "cannot parse %s: %s" % (os.path.basename(path), exc)}


def _looks_like_case(d):
    if not isinstance(d, dict):
        return False
    keys = {str(k).lower() for k in d.keys()}
    return bool(keys & {"case_id", "id", "output_contract", "task", "instruction", "materials",
                        "manuscript", "bibliography", "inputs", "prompt", "requirements"})


def _str(v):
    return v.strip() if isinstance(v, str) else ("" if v is None else str(v))


def _as_paths(v, depth=0):
    out = []
    if v is None:
        return out
    if isinstance(v, str):
        return [v]
    if isinstance(v, list):
        for item in v:
            out.extend(_as_paths(item, depth + 1))
        return out
    if isinstance(v, dict):
        for key in ("path", "file", "filename", "name", "href", "src"):
            if isinstance(v.get(key), str) and (os.sep in v[key] or "." in v[key]):
                return [v[key]]
        for key in ("files", "items", "contents"):
            if key in v:
                out.extend(_as_paths(v[key], depth + 1))
    return out


def _resolve(p, base):
    if not p:
        return ""
    p = str(p).strip().strip('"').strip("'")
    if not p:
        return ""
    p = p.replace("\\", "/")
    if os.path.isabs(p):
        return p
    cand = os.path.join(base, p)
    if os.path.exists(cand):
        return os.path.normpath(cand)
    cand2 = os.path.abspath(p)
    if os.path.exists(cand2):
        return cand2
    return os.path.normpath(cand)


def _first_existing(base, names):
    for n in names:
        p = os.path.join(base, n)
        if os.path.isfile(p):
            return p
    return ""


def _list_files(base):
    out = []
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("__pycache__", "node_modules")]
        for f in files:
            if f.startswith("."):
                continue
            out.append(os.path.join(root, f))
    return sorted(out)


def _is_material(path):
    ext = os.path.splitext(path)[1].lower()
    return ext in MANUSCRIPT_EXT or ext in LIBRARY_EXT


def _drop_case_files(pool):
    out = []
    for p in pool:
        name = os.path.basename(p).lower()
        if name in CASE_FILE_NAMES or name in TASK_FILE_NAMES:
            continue
        out.append(p)
    return out


def _classify(pool):
    """Split the pool into manuscript candidates and library candidates (ranked)."""
    man, lib = [], []
    for p in pool:
        ext = os.path.splitext(p)[1].lower()
        kind = _sniff(p, ext)
        if kind == "manuscript":
            man.append((MANUSCRIPT_EXT.get(ext, 1), p))
        elif kind == "library":
            lib.append((LIBRARY_EXT.get(ext, 1), p))
    return man, lib


def _sniff(path, ext):
    if ext in (".bib", ".ris", ".enw", ".nbib"):
        return "library"
    try:
        head = T.read_text(path)[0][:4000]
    except Exception:
        return "library" if ext in LIBRARY_EXT else "manuscript"
    s = head.lstrip("\ufeff \t\r\n")
    if s.startswith("@") and re.search(r"@\w+\s*\{", s):
        return "library"
    if re.search(r"(?m)^TY\s{1,3}-\s", s):
        return "library"
    if re.search(r"(?m)^%0\s", s):
        return "library"
    if ext in (".csv", ".tsv"):
        first = s.split("\n", 1)[0].lower()
        if any(k in first for k in ("title", "author", "doi", "题名", "作者", "year", "年")):
            return "library"
        return "manuscript"
    if ext == ".json":
        try:
            d = json.loads(head if len(head) < 4000 else T.read_text(path)[0])
        except Exception:
            return "library"
        if isinstance(d, list) and d and isinstance(d[0], dict):
            keys = set(k.lower() for k in d[0].keys())
            if keys & {"doi", "title", "author", "container-title", "id", "issued"}:
                return "library"
        if isinstance(d, dict) and "items" in d and isinstance(d["items"], list):
            return "library"
        return "manuscript"
    if ext == ".txt":
        lines = [ln for ln in s.splitlines() if ln.strip()]
        num_entries = sum(1 for ln in lines if re.match(r"^\s*(?:\[\d{1,3}\]|\d{1,3}[.)])\s+\S", ln))
        if lines and num_entries >= max(2, int(len(lines) * 0.5)):
            long_prose = sum(1 for ln in lines if len(ln) > 240)
            if long_prose <= 1:
                return "library"
        if re.search(r"\[\d{1,3}\]", s) and re.search(r"\b(?:doi|DOI)[: ]", s):
            return "library"
    return "manuscript"

"""Structural scanner for LaTeX sources.

This is the part of the skill that reads a project *before* any TeX engine
starts.  It answers questions that the compiler only answers by failing:
where a brace group was left open, which environment never closed, which
``\\ref`` has no ``\\label``, which table row has the wrong number of cells,
which ``_`` sits in text mode, which character pdfTeX cannot set.

The scanner is deliberately conservative: every fact carries the file and
line it came from, and nothing here rewrites the source.
"""

from __future__ import annotations

import os
import re

MATH_ENVS = {
    "equation", "equation*", "align", "align*", "gather", "gather*",
    "multline", "multline*", "eqnarray", "eqnarray*", "flalign", "flalign*",
    "alignat", "alignat*", "split", "aligned", "gathered", "cases",
    "displaymath", "math", "dmath", "dgroup",
}

VERBATIM_ENVS = {
    "verbatim", "verbatim*", "Verbatim", "lstlisting", "minted",
    "comment", "filecontents", "filecontents*",
}

# Commands whose brace argument is a literal name, not typeset text.
LITERAL_ARG_CMDS = {
    "label", "ref", "eqref", "pageref", "autoref", "nameref", "cref",
    "Cref", "vref", "Vref", "cite", "citep", "citet", "citeauthor",
    "citeyear", "nocite", "includegraphics", "input", "include",
    "bibliography", "bibliographystyle", "url", "href", "usepackage",
    "RequirePackage", "documentclass", "graphicspath", "definecolor",
    "usepackage", "setlength", "addtolength", "multicolumn", "multirow",
    "captionsetup", "hypersetup", "sisetup", "lstset",
}

TEX_ESCAPE = {
    "\u2013": "--", "\u2014": "---", "\u2018": "`", "\u2019": "'",
    "\u201c": "``", "\u201d": "''", "\u2026": "\\ldots{}",
    "\u00d7": "$\\times$", "\u00b1": "$\\pm$", "\u00b5": "$\\mu$",
    "\u00b0": "$^{\\circ}$", "\u00b2": "$^{2}$", "\u00b3": "$^{3}$",
    "\u00bd": "$\\frac{1}{2}$", "\u00e9": "\\'e", "\u00e8": "\\`e",
    "\u00fc": "\\\"u", "\u00f6": "\\\"o", "\u00e4": "\\\"a",
    "\u00df": "\\ss{}", "\u00e7": "\\c{c}", "\u00f1": "\\~n",
    "\u00a0": "~", "\u2192": "$\\rightarrow$", "\u2264": "$\\leq$",
    "\u2265": "$\\geq$", "\u2248": "$\\approx$", "\u00b1": "$\\pm$",
}

CJK_RANGES = (
    (0x2E80, 0x9FFF), (0xAC00, 0xD7AF), (0xF900, 0xFAFF),
    (0xFF00, 0xFFEF), (0x3000, 0x303F), (0x3040, 0x30FF),
    (0x1F300, 0x1FAFF), (0x2600, 0x27BF),
)


def is_cjk(ch):
    o = ord(ch)
    for lo, hi in CJK_RANGES:
        if lo <= o <= hi:
            return True
    return False


def read_text(path):
    """Read a source file without ever guessing wrong about the encoding."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except (OSError, IOError):
        return None
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc).replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace").replace("\r\n", "\n")


def write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def strip_comment(line):
    """Remove a TeX comment from one line, honouring escaped percent signs."""
    out = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "\\" and i + 1 < n:
            out.append(line[i:i + 2])
            i += 2
            continue
        if ch == "%":
            break
        out.append(ch)
        i += 1
    return "".join(out)


def strip_comments(text):
    """Comment-strip a whole file while keeping line numbers stable."""
    lines = text.split("\n")
    return "\n".join(strip_comment(l) for l in lines)


def _verbatim_mask(lines):
    """Return a set of line indexes that live inside a verbatim environment."""
    mask = set()
    inside = None
    for idx, line in enumerate(lines):
        stripped = strip_comment(line).strip()
        m = re.search(r"\\begin\{(%s)\}" % "|".join(re.escape(v) for v in VERBATIM_ENVS), stripped)
        if inside is None and m:
            inside = m.group(1)
            mask.add(idx)
            continue
        if inside is not None:
            mask.add(idx)
            if ("\\end{%s}" % inside) in stripped:
                inside = None
    return mask


def line_of(text, pos):
    return text.count("\n", 0, pos) + 1


def count_columns(spec):
    """Count the columns a tabular preamble declares."""
    spec = spec or ""
    total = 0
    i = 0
    while i < len(spec):
        ch = spec[i]
        if ch in "lcrXSPM":
            total += 1
            i += 1
        elif ch in "pmb":
            total += 1
            if i + 1 < len(spec) and spec[i + 1] == "{":
                i = _skip_group(spec, i + 1)
            else:
                i += 1
        elif ch == "*":
            m = re.match(r"\*\{(\d+)\}", spec[i:])
            if m:
                n = int(m.group(1))
                j = i + m.end()
                if j < len(spec) and spec[j] == "{":
                    inner = spec[j + 1:_matching(spec, j)]
                    total += n * count_columns(inner)
                    i = _matching(spec, j) + 1
                else:
                    i = j
            else:
                i += 1
        elif ch in "{}@!<>":
            i += 1
        else:
            i += 1
    return total


def _matching(text, start):
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    return len(text) - 1


def _skip_group(text, start):
    end = _matching(text, start)
    return end + 1


class Project:
    """Facts about one LaTeX project directory."""

    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.files = {}          # rel -> text
        self.main = None         # rel main file
        self.documentclass = None
        self.packages = []
        self.labels = {}         # name -> [(rel, line)]
        self.refs = []           # {kind, name, rel, line}
        self.cites = []          # {kind, name, rel, line}
        self.graphics = []       # {name, rel, line}
        self.inputs = []         # {kind, target, rel, line}
        self.envs = []           # {name, begin, end, rel, line, ok}
        self.unclosed_braces = []
        self.extra_braces = []
        self.text_mode_scripts = []
        self.nonascii = []
        self.tabulars = []
        self.commands = {}
        self.bib_files = []
        self.tex_files = []
        self.graphicspath = []

    def rel_label(self, rel):
        return rel.replace("\\", "/")


def discover_tex(root):
    """All .tex files under root, skipping build/output directories."""
    found = []
    skip = {"build", "out", "output", "outputs", "work", ".git", "__pycache__", ".texcache"}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d.lower() not in skip and not d.startswith(".")]
        for name in sorted(filenames):
            if name.lower().endswith(".tex"):
                full = os.path.join(dirpath, name)
                found.append(os.path.relpath(full, root).replace("\\", "/"))
    return sorted(found)


def pick_main(root, rels):
    """Pick the main .tex file: the one that declares a documentclass."""
    candidates = []
    for rel in rels:
        text = read_text(os.path.join(root, rel)) or ""
        clean = strip_comments(text)
        if re.search(r"\\documentclass\b", clean):
            candidates.append(rel)
    if not candidates:
        return None, "no file declares \\documentclass"
    if len(candidates) == 1:
        return candidates[0], "single file with \\documentclass"

    def rank(rel):
        base = os.path.basename(rel).lower()
        score = 0
        if base in ("main.tex", "paper.tex", "manuscript.tex", "article.tex"):
            score -= 100
        if "/" not in rel:
            score -= 20
        text = read_text(os.path.join(root, rel)) or ""
        score -= len(re.findall(r"\\begin\{document\}", text)) * 10
        score -= len(re.findall(r"\\section\b", text))
        return score

    candidates.sort(key=lambda r: (rank(r), len(r)))
    return candidates[0], "several files declare \\documentclass; picked the shortest document root"


def scan_project(root, main_rel=None):
    """Scan every .tex file reachable from the main document."""
    proj = Project(root)
    rels = discover_tex(root)
    proj.tex_files = rels
    if main_rel is None:
        main_rel, _ = pick_main(root, rels)
    proj.main = main_rel

    # Read every .tex file; the include graph decides what belongs to the build.
    for rel in rels:
        proj.files[rel] = read_text(os.path.join(root, rel)) or ""

    # Resolve the include graph from the main file.
    order = []
    if main_rel:
        _walk_includes(proj, main_rel, order, set())

    for rel in order or ([main_rel] if main_rel else []):
        text = proj.files.get(rel)
        if text is None:
            continue
        _scan_file(proj, rel, text)

    # Bibliography files are facts about citations, not TeX source.
    for rel in rels:
        text = proj.files.get(rel) or ""
        for m in re.finditer(r"\\bibliography\s*\{([^}]*)\}", strip_comments(text)):
            for name in m.group(1).split(","):
                name = name.strip()
                if not name:
                    continue
                for cand in (name + ".bib", os.path.join(os.path.dirname(rel), name + ".bib")):
                    if os.path.isfile(os.path.join(root, cand)):
                        if cand not in proj.bib_files:
                            proj.bib_files.append(cand.replace("\\", "/"))
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d.lower() not in ("build", "out", "output", "outputs", "work", "__pycache__") and not d.startswith(".")]
        for name in filenames:
            if name.lower().endswith(".bib"):
                rel = os.path.relpath(os.path.join(dirpath, name), root).replace("\\", "/")
                if rel not in proj.bib_files:
                    proj.bib_files.append(rel)
    return proj


def _walk_includes(proj, rel, order, seen):
    if rel in seen:
        return
    seen.add(rel)
    order.append(rel)
    text = proj.files.get(rel) or ""
    clean = strip_comments(text)
    for m in re.finditer(r"\\(?:input|include|subfile)\s*\{([^}]+)\}", clean):
        target = m.group(1).strip()
        if not target.lower().endswith(".tex"):
            target += ".tex"
        for cand in (target.replace("\\", "/"), os.path.join(os.path.dirname(rel), target).replace("\\", "/")):
            if cand in proj.files:
                _walk_includes(proj, cand, order, seen)
                break


def _scan_file(proj, rel, text):
    clean = strip_comments(text)
    lines = clean.split("\n")
    raw_lines = text.split("\n")
    vmask = _verbatim_mask(lines)
    proj.commands.setdefault("__files__", []).append(rel)

    # ---- document class -------------------------------------------------
    m = re.search(r"\\documentclass\s*(?:\[([^\]]*)\])?\s*\{([^}]+)\}", clean)
    if m and rel == proj.main:
        proj.documentclass = {
            "name": m.group(2).strip(),
            "options": [o.strip() for o in (m.group(1) or "").split(",") if o.strip()],
            "rel": rel, "line": line_of(clean, m.start()),
        }

    # ---- packages -------------------------------------------------------
    for m in re.finditer(r"\\(?:usepackage|RequirePackage)\s*(?:\[([^\]]*)\])?\s*\{([^}]+)\}", clean):
        names = [n.strip() for n in m.group(2).split(",") if n.strip()]
        opts = [o.strip() for o in (m.group(1) or "").split(",") if o.strip()]
        for name in names:
            proj.packages.append({"name": name, "options": opts,
                                  "rel": rel, "line": line_of(clean, m.start())})

    # ---- labels / refs / cites -----------------------------------------
    label_re = re.compile(r"\\label\s*\{([^}]*)\}")
    for m in label_re.finditer(clean):
        name = m.group(1).strip()
        proj.labels.setdefault(name, []).append((rel, line_of(clean, m.start())))
    ref_re = re.compile(r"\\(ref|eqref|pageref|autoref|nameref|cref|Cref|vref|Vref)\*?\s*\{([^}]*)\}")
    for m in ref_re.finditer(clean):
        for name in m.group(2).split(","):
            name = name.strip()
            if name:
                proj.refs.append({"kind": m.group(1), "name": name,
                                  "rel": rel, "line": line_of(clean, m.start())})
    cite_re = re.compile(r"\\(cite|citep|citet|citeauthor|citeyear|nocite|parencite|textcite|autocite|footcite)\*?\s*(?:\[[^\]]*\]\s*){0,2}\{([^}]*)\}")
    for m in cite_re.finditer(clean):
        for name in m.group(2).split(","):
            name = name.strip()
            if name and name != "*":
                proj.cites.append({"kind": m.group(1), "name": name,
                                   "rel": rel, "line": line_of(clean, m.start())})

    # ---- graphics / includes -------------------------------------------
    for m in re.finditer(r"\\graphicspath\s*\{((?:\{[^}]*\})+)\}", clean):
        for item in re.finditer(r"\{([^}]*)\}", m.group(1)):
            prefix = item.group(1).strip().strip("/")
            if prefix and prefix not in proj.graphicspath:
                proj.graphicspath.append(prefix)
    for m in re.finditer(r"\\includegraphics\*?\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}", clean):
        proj.graphics.append({"name": m.group(1).strip(), "rel": rel,
                              "line": line_of(clean, m.start())})
    for m in re.finditer(r"\\(input|include|subfile)\s*\{([^}]*)\}", clean):
        proj.inputs.append({"kind": m.group(1), "target": m.group(2).strip(),
                            "rel": rel, "line": line_of(clean, m.start())})

    # ---- commands -------------------------------------------------------
    for m in re.finditer(r"\\([A-Za-z@]+)", clean):
        name = m.group(1)
        proj.commands[name] = proj.commands.get(name, 0) + 1

    # ---- tabulars -------------------------------------------------------
    for m in re.finditer(r"\\begin\{(tabular\*?|tabularx|longtable|array)\}", clean):
        env = m.group(1)
        start = m.end()
        # Skip the column spec argument(s); tabularx has a width argument first.
        i = start
        while i < len(clean) and clean[i] in " \t":
            i += 1
        if i < len(clean) and clean[i] == "[":
            i = clean.find("]", i) + 1
        groups = 0
        while groups < (2 if env == "tabularx" else 1) and i < len(clean) and clean[i] == "{":
            i = _matching(clean, i) + 1
            groups += 1
        spec = ""
        spec_start = start
        gfound = 0
        j = start
        while j < len(clean) and clean[j] in " \t":
            j += 1
        if j < len(clean) and clean[j] == "[":
            j = clean.find("]", j) + 1
        while gfound < (2 if env == "tabularx" else 1) and j < len(clean) and clean[j] == "{":
            end = _matching(clean, j)
            if gfound == (1 if env == "tabularx" else 0):
                spec = clean[j + 1:end]
                spec_start = j
            j = end + 1
            gfound += 1
        end_m = re.search(r"\\end\{%s\}" % re.escape(env), clean[i:])
        if end_m is None:
            continue
        body = clean[i:i + end_m.start()]
        rows = []
        for raw in body.split("\\\\"):
            row = raw.strip()
            if not row or row.startswith("\\toprule") and row.count("&") == 0:
                if row and row.count("&") == 0:
                    continue
            row = re.sub(r"\\(toprule|midrule|bottomrule|hline|cline\s*\{[^}]*\}|cmidrule\s*(\([^)]*\))?\s*\{[^}]*\})", "", row)
            row = re.sub(r"\\multicolumn\s*\{(\d+)\}", lambda mm: "\\multicolumn{%s}" % mm.group(1), row)
            if not row.strip():
                continue
            cells = _count_cells(row)
            if cells:
                rows.append({"cells": cells, "text": row.strip()[:120]})
        expected = count_columns(spec)
        proj.tabulars.append({
            "env": env, "rel": rel, "line": line_of(clean, m.start()),
            "spec": spec.strip(), "expected": expected, "rows": rows,
        })

    # ---- braces / environments / math state -----------------------------
    stack = []
    env_stack = []
    math = None
    for idx, line in enumerate(lines):
        if idx in vmask:
            continue
        i = 0
        n = len(line)
        while i < n:
            ch = line[i]
            if ch == "\\":
                m2 = re.match(r"\\([A-Za-z@]+)", line[i:])
                if m2:
                    cmd = m2.group(1)
                    if cmd in ("begin", "end"):
                        bm = re.match(r"\\(begin|end)\s*\{([^}]*)\}", line[i:])
                        if bm:
                            which, env = bm.group(1), bm.group(2).strip()
                            if which == "begin":
                                env_stack.append((env, idx + 1, rel))
                                if env in MATH_ENVS:
                                    math = math or ("env", env)
                            else:
                                if env_stack:
                                    top, bline, brel = env_stack.pop()
                                    proj.envs.append({
                                        "name": top, "rel": rel, "begin": bline,
                                        "end": idx + 1, "ok": top == env,
                                        "closed_by": env if top != env else None})
                                else:
                                    proj.envs.append({"name": env, "rel": rel, "begin": None,
                                                      "end": idx + 1, "ok": False,
                                                      "stray_end": True})
                                if math and math[0] == "env" and math[1] == env:
                                    math = None
                            i += bm.end()
                            continue
                    if cmd in ("verb", "lstinline"):
                        i += _skip_verb(line, i)
                        continue
                    if cmd in LITERAL_ARG_CMDS:
                        k = m2.end() + i
                        while k < n and line[k] in " \t":
                            k += 1
                        if k < n and line[k] == "[":
                            close = line.find("]", k)
                            if close != -1:
                                k = close + 1
                        while k < n and line[k] in " \t":
                            k += 1
                        if k < n and line[k] == "{":
                            k = _matching(line, k) + 1
                        i = k
                        continue
                    i += m2.end()
                    continue
                if i + 1 < n and line[i + 1] in "([":
                    math = math or ("display", line[i + 1])
                elif i + 1 < n and line[i + 1] in ")]":
                    math = None
                elif i + 1 < n and line[i + 1] in "\\":
                    i += 2
                    continue
                i += 2
                continue
            if ch == "$":
                if i + 1 < n and line[i + 1] == "$":
                    math = None if math else ("display", "$$")
                    i += 2
                    continue
                math = None if math else ("inline", "$")
                i += 1
                continue
            if ch == "%":
                break
            if ch == "{":
                stack.append((rel, idx + 1))
                i += 1
                continue
            if ch == "}":
                if stack:
                    stack.pop()
                else:
                    proj.extra_braces.append({"rel": rel, "line": idx + 1})
                i += 1
                continue
            if ch in "_^" and math is None:
                proj.text_mode_scripts.append({"ch": ch, "rel": rel, "line": idx + 1,
                                               "col": i + 1, "text": line[i:i + 40]})
            i += 1

    for rel2, line2 in stack:
        proj.unclosed_braces.append({"rel": rel2, "line": line2})
    for env, bline, erel in env_stack:
        proj.envs.append({"name": env, "rel": erel, "begin": bline, "end": None, "ok": False})

    # ---- non-ASCII ------------------------------------------------------
    for idx, line in enumerate(raw_lines):
        for col, ch in enumerate(line):
            if ord(ch) > 127:
                proj.nonascii.append({"ch": ch, "rel": rel, "line": idx + 1,
                                      "col": col + 1, "cjk": is_cjk(ch)})


def _skip_verb(line, i):
    # \verb|...| or \verb{...}; the delimiter may not be a letter.
    j = i
    while j < len(line) and line[j].isalpha():
        j += 1
    j += 1  # backslash
    j = i + 5 if line.startswith("\\verb", i) else i + 10
    j = min(j, len(line))
    while j < len(line) and line[j].isspace():
        j += 1
    if j >= len(line):
        return len(line) - i
    delim = line[j]
    end = line.find(delim, j + 1)
    return (end + 1 - i) if end != -1 else (len(line) - i)


def _count_cells(row):
    depth = 0
    cells = 1
    i = 0
    while i < len(row):
        ch = row[i]
        if ch == "\\":
            if i + 1 < len(row) and row[i + 1].isalpha():
                m = re.match(r"\\([A-Za-z@]+)", row[i:])
                cmd = m.group(1) if m else ""
                i += m.end() if m else 2
                if cmd == "multicolumn":
                    mm = re.match(r"\s*\{(\d+)\}", row[i:])
                    if mm:
                        cells += int(mm.group(1)) - 1
                        i += mm.end()
                continue
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        elif ch == "&" and depth == 0:
            cells += 1
        i += 1
    if cells == 1 and not row.strip():
        return 0
    return cells

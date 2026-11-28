"""A tolerant LaTeX scanner.

The scanner answers one question: *where* in a .tex file is each construct, and
what shape does it have?  It never tries to typeset anything and it never raises
on malformed input - a broken file is exactly the input this skill is built for.

Design rules that matter for correctness:

* Comments are stripped before structural scanning, but the raw line is kept so
  every finding can quote the line the author actually wrote.
* Verbatim-like environments are opaque: braces, ``%`` and ``\\`` inside them
  are data, not syntax.  Skipping this is the single most common source of
  false "unbalanced brace" reports.
* The escape rule is "an odd number of backslashes before the character",
  because ``\\\\%`` is a line break followed by a comment while ``\\%`` is a
  literal percent sign.
* Scanning continues past the first error.  A file with five problems yields
  five findings, not one.
"""

from __future__ import annotations

import re

VERBATIM_ENVS = (
    "verbatim", "verbatim*", "Verbatim", "Verbatim*", "BVerbatim", "lstlisting",
    "minted", "comment", "filecontents", "filecontents*", "alltt",
)

# Environments that start display math.
MATH_ENVS = (
    "equation", "equation*", "align", "align*", "alignat", "alignat*", "gather",
    "gather*", "multline", "multline*", "flalign", "flalign*", "eqnarray",
    "eqnarray*", "displaymath", "math", "split", "aligned", "gathered",
)

NUMBERED_MATH_ENVS = (
    "equation", "align", "alignat", "gather", "multline", "flalign", "eqnarray",
)

FLOAT_ENVS = ("figure", "figure*", "table", "table*", "wrapfigure", "SCfigure")

LIST_ENVS = ("itemize", "enumerate", "description", "list", "compactitem",
             "compactenum", "inparaenum")

KNOWN_ENVS = set("""
document abstract itemize enumerate description list quote quotation verse
center flushleft flushright verbatim verbatim* minipage figure figure* table
table* tabular tabular* tabularx longtable array matrix pmatrix bmatrix vmatrix
Vmatrix Bmatrix smallmatrix cases equation equation* align align* alignat
alignat* gather gather* multline multline* split aligned gathered flalign
flalign* eqnarray eqnarray* displaymath math theorem lemma proof corollary
definition proposition remark example conjecture claim note notation
appendix thebibliography bibliography titlepage titling abstract keywords
lstlisting minted comment filecontents filecontents* picture tikzpicture
wrapfigure SCfigure subfigure subtable landscape multicols multicols* threeparttable
threeparttablex tablenotes longtabu sidewaystable sidewaysfigure algorithm
algorithmic algorithmicx algorithm2e frame block columns column
thebibliography acknowledgment acknowledgments
""".split())

# Environments whose rows are separated by & and \\.
TABULAR_ENVS = ("tabular", "tabular*", "tabularx", "longtable", "array",
                "tabulary", "longtabu", "tabu", "supertabular", "xtabular")

_SPECIAL = set("$&%#_^{}~\\")


def _escaped(text, idx):
    """True when text[idx] is escaped by an odd number of backslashes."""
    n = 0
    j = idx - 1
    while j >= 0 and text[j] == "\\":
        n += 1
        j -= 1
    return n % 2 == 1


def strip_comment(line):
    """Return the part of line before an unescaped %."""
    for i, ch in enumerate(line):
        if ch == "%" and not _escaped(line, i):
            return line[:i]
    return line


def find_all(pattern, text, flags=0):
    return [(m.start(), m.group(0), m.groups()) for m in re.finditer(pattern, text, flags)]


def split_braces(text, start=0):
    """Read a balanced {...} group starting at or after start.

    Returns (content, end_index) or (None, start) when no balanced group exists.
    """
    i = start
    n = len(text)
    while i < n and text[i] != "{":
        i += 1
    if i >= n:
        return None, start
    depth = 0
    j = i
    while j < n:
        ch = text[j]
        if ch == "\\":
            j += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[i + 1:j], j + 1
        j += 1
    return None, start


def split_top_commas(spec):
    """Split a keyval/package list on commas that are not inside braces."""
    out, buf, depth = [], [], 0
    for ch in spec:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        if ch == "," and depth <= 0:
            out.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if buf:
        out.append("".join(buf).strip())
    return [p for p in out if p]


class TexFile(object):
    """One scanned .tex file."""

    def __init__(self, path, text, kind="tex"):
        self.path = path
        self.name = path.replace("\\", "/").rsplit("/", 1)[-1]
        self.raw = text
        self.lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        self.kind = kind
        self.code = []            # comment-stripped, verbatim-preserved
        self.masked = []          # comment-stripped with verbatim content blanked
        self.verbatim_lines = set()
        self._scan_verbatim()
        self.depth = []           # brace depth after each line
        self.open_at_eof = []     # line numbers of braces still open at EOF
        self.math = []            # bool: line ends inside math
        self._scan_depth_and_math()

    # ---- phase 1: comments + verbatim ------------------------------------
    def _scan_verbatim(self):
        env = None
        for i, line in enumerate(self.lines):
            code = strip_comment(line)
            if env is not None:
                self.verbatim_lines.add(i + 1)
                end = re.search(r"\\end\{%s\}" % re.escape(env), code)
                if end:
                    env = None
                self.code.append(code)
                self.masked.append("")
                continue
            m = re.search(r"\\begin\{(%s)\}" % "|".join(re.escape(e) for e in VERBATIM_ENVS), code)
            if m:
                env = m.group(1)
                self.verbatim_lines.add(i + 1)
                self.code.append(code[: m.start()] + "\x00" * (len(code) - m.start()))
                self.masked.append(code[: m.start()])
                continue
            self.code.append(code)
            self.masked.append(code)

    def masked_text(self, upto=None):
        lines = self.masked if upto is None else self.masked[:upto]
        return "\n".join(lines)

    def full_text(self):
        return "\n".join(self.masked)

    # ---- phase 2: brace depth + math state -------------------------------
    def _scan_depth_and_math(self):
        depth = 0
        open_stack = []
        in_math = False
        math_env = None
        disp = False
        for i, code in enumerate(self.code):
            if i + 1 in self.verbatim_lines:
                self.depth.append(depth)
                self.math.append(in_math or math_env is not None)
                continue
            j = 0
            n = len(code)
            while j < n:
                ch = code[j]
                if ch == "\\":
                    two = code[j:j + 2]
                    if two in ("\\[", "\\("):
                        in_math = True
                    elif two in ("\\]", "\\)"):
                        in_math = False
                    elif two == "\\\\":
                        j += 2
                        continue
                    j += 2
                    continue
                if ch == "%":
                    break
                if ch == "$":
                    if code[j:j + 2] == "$$":
                        disp = not disp
                        j += 2
                        continue
                    in_math = not in_math
                elif ch == "{":
                    depth += 1
                    open_stack.append(i + 1)
                elif ch == "}":
                    depth -= 1
                    if open_stack:
                        open_stack.pop()
                j += 1
            m = re.search(r"\\begin\{(%s)\}" % "|".join(re.escape(e) for e in MATH_ENVS), code)
            m2 = re.search(r"\\end\{(%s)\}" % "|".join(re.escape(e) for e in MATH_ENVS), code)
            if m and not m2:
                math_env = m.group(1)
            elif m2 and not m:
                math_env = None
            self.depth.append(depth)
            self.math.append(bool(in_math or disp or math_env is not None))
        self.open_at_eof = list(open_stack)

    # ---- accessors -------------------------------------------------------
    def brace_balance(self):
        return self.depth[-1] if self.depth else 0

    def last_unclosed(self):
        """Deepest line number at which a brace was left open (0 when balanced)."""
        if not self.depth:
            return 0
        best, best_depth = 0, 0
        for i, d in enumerate(self.depth):
            if d > best_depth:
                best_depth, best = d, i + 1
        return best

    def first_negative(self):
        for i, d in enumerate(self.depth):
            if d < 0:
                return i + 1
        return 0

    def quote(self, lineno, width=110):
        if 1 <= lineno <= len(self.lines):
            text = re.sub(r"\s+", " ", self.lines[lineno - 1]).strip()
            return text[:width]
        return ""


class TexProject(object):
    """All .tex files of one project plus the cross-file facts."""

    def __init__(self):
        self.files = {}          # path -> TexFile
        self.main = None         # path
        self.root = None
        self.tex_order = []      # main first, then includes in input order

    def add(self, path, text):
        self.files[path] = TexFile(path, text)
        return self.files[path]

    def get(self, path):
        return self.files.get(path)

    def by_name(self, name):
        for p, f in self.files.items():
            if f.name == name:
                return f
        return None


# ---------------------------------------------------------------------------
# Structural extraction (preamble, packages, labels, refs, tabulars, ...)
# ---------------------------------------------------------------------------

DOC_RE = re.compile(r"\\documentclass\s*(?:\[([^\]]*)\])?\s*\{([^}]*)\}")
PKG_RE = re.compile(r"\\usepackage\s*(?:\[([^\]]*)\])?\s*\{([^}]*)\}")
REQUIREPKG_RE = re.compile(r"\\RequirePackage\s*(?:\[([^\]]*)\])?\s*\{([^}]*)\}")
NEWCMD_RE = re.compile(
    r"\\(?:newcommand|renewcommand|providecommand|DeclareMathOperator|DeclareRobustCommand)\*?\s*"
    r"(?:\{\\([A-Za-z@]+)\}|\\\\([A-Za-z@]+))")
DEF_RE = re.compile(r"\\[gex]?def\s*\\([A-Za-z@]+)")
LETTERDEF_RE = re.compile(r"\\def\s*\\([^A-Za-z@\s])")
LABEL_RE = re.compile(r"\\label\s*\{([^}]*)\}")
REF_RE = re.compile(r"\\(?:ref|eqref|pageref|autoref|cref|Cref|vref|nameref)\s*\{([^}]*)\}")
CITE_RE = re.compile(r"\\(?:cite|citep|citet|citealp|citealt|citeauthor|citeyear|parencite|textcite|autocite|footcite|nocite)\*?\s*(?:\[[^\]]*\]\s*){0,2}\{([^}]*)\}")
BIBLIO_RE = re.compile(r"\\bibliography\s*\{([^}]*)\}")
ADDBIB_RE = re.compile(r"\\addbibresource\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")
BIBSTYLE_RE = re.compile(r"\\bibliographystyle\s*\{([^}]*)\}")
INCLUDE_RE = re.compile(r"\\(?:input|include|subfile)\s*\{([^}]*)\}")
GRAPHICS_RE = re.compile(r"\\includegraphics\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")
USETHEOREM_RE = re.compile(r"\\newtheorem\s*\{([^}]*)\}")
TABULAR_BEGIN_RE = re.compile(
    r"\\begin\s*\{(%s)\}" % "|".join(TABULAR_ENVS))
BEGIN_RE = re.compile(r"\\begin\s*\{([^}]*)\}")
END_RE = re.compile(r"\\end\s*\{([^}]*)\}")


def parse_tabular_spec(spec):
    """Column letters of a tabular preamble, expanding *{n}{spec} and @{..}."""
    out = []
    i, n = 0, len(spec)
    while i < n:
        ch = spec[i]
        if ch in " \t":
            i += 1
            continue
        if ch == "*":
            inner, end = split_braces(spec, i + 1)
            if inner is None:
                break
            cnt, end2 = split_braces(spec, end)
            try:
                cnt = int((cnt or "1").strip())
            except ValueError:
                cnt = 1
            out.extend(parse_tabular_spec(inner or "") * max(cnt, 0))
            i = end2
            continue
        if ch in "@!><":
            _, end = split_braces(spec, i + 1)
            i = end if end > i else i + 1
            continue
        if ch in "pmbXwlcrS":
            out.append(ch)
            i += 1
            continue
        if ch in "|()./":
            i += 1
            continue
        i += 1
    return out


def extract(project):
    """Populate a project-level fact dict from all scanned files."""
    facts = {
        "documentclass": None,
        "class_options": [],
        "packages": [],        # [{name, options, line, file, raw}]
        "macros": {},          # name -> line
        "labels": [],          # {key, line, file, env}
        "refs": [],            # {key, line, file, cmd}
        "cites": [],           # {key, line, file}
        "bibfiles": [],
        "bibstyle": None,
        "addbibresources": [],
        "includes": [],        # {target, line, file, cmd}
        "graphics": [],        # {target, line, file}
        "environments": [],    # {name, line, file}
        "env_errors": [],      # {kind, name, line, file, other}
        "tabulars": [],        # {start, end, env, spec, cols, rows:[{line,n_amp,tail}], file}
        "theorems": [],
        "math_envs": [],
        "preamble": [],        # (file, line) ranges
    }
    class_seen = False
    for path in project.tex_order:
        tf = project.files.get(path)
        if tf is None:
            continue
        text = tf.full_text()
        lines = tf.code
        # documentclass (first wins across the project)
        if not class_seen:
            m = DOC_RE.search(text)
            if m:
                facts["documentclass"] = m.group(2).strip()
                facts["class_options"] = split_top_commas(m.group(1) or "")
                class_seen = True
        for m in PKG_RE.finditer(text):
            facts["packages"].append({
                "name": m.group(2).strip(),
                "options": split_top_commas(m.group(1) or ""),
                "line": text.count("\n", 0, m.start()) + 1,
                "file": path,
                "raw": m.group(0),
            })
        for m in REQUIREPKG_RE.finditer(text):
            facts["packages"].append({
                "name": m.group(2).strip(),
                "options": split_top_commas(m.group(1) or ""),
                "line": text.count("\n", 0, m.start()) + 1,
                "file": path,
                "raw": m.group(0),
            })
        for rx in (NEWCMD_RE, DEF_RE):
            for m in rx.finditer(text):
                name = m.group(1) or (m.group(2) if m.lastindex and m.lastindex >= 2 else None)
                if name:
                    facts["macros"][name] = text.count("\n", 0, m.start()) + 1
        for m in USETHEOREM_RE.finditer(text):
            facts["theorems"].append(m.group(1).strip())
        for m in LABEL_RE.finditer(text):
            facts["labels"].append({"key": m.group(1).strip(), "file": path,
                                    "line": text.count("\n", 0, m.start()) + 1})
        for m in REF_RE.finditer(text):
            facts["refs"].append({"key": m.group(1).strip(), "file": path,
                                  "line": text.count("\n", 0, m.start()) + 1,
                                  "cmd": m.group(0).split("{")[0].strip()})
        for m in CITE_RE.finditer(text):
            for key in split_top_commas(m.group(1)):
                facts["cites"].append({"key": key, "file": path,
                                       "line": text.count("\n", 0, m.start()) + 1})
        for m in BIBLIO_RE.finditer(text):
            for name in split_top_commas(m.group(1)):
                facts["bibfiles"].append({"name": name, "file": path,
                                          "line": text.count("\n", 0, m.start()) + 1})
        for m in ADDBIB_RE.finditer(text):
            facts["addbibresources"].append(m.group(1).strip())
        for m in BIBSTYLE_RE.finditer(text):
            facts["bibstyle"] = m.group(1).strip()
        for m in INCLUDE_RE.finditer(text):
            facts["includes"].append({"target": m.group(1).strip(), "file": path,
                                      "line": text.count("\n", 0, m.start()) + 1,
                                      "cmd": m.group(0).split("{")[0].strip()})
        for m in GRAPHICS_RE.finditer(text):
            facts["graphics"].append({"target": m.group(1).strip(), "file": path,
                                      "line": text.count("\n", 0, m.start()) + 1})
        # environments, with a per-file stack for mismatch detection
        stack = []
        events = []
        for m in BEGIN_RE.finditer(text):
            events.append((m.start(), "begin", m.group(1).strip()))
        for m in END_RE.finditer(text):
            events.append((m.start(), "end", m.group(1).strip()))
        events.sort()
        for pos, kind, name in events:
            lineno = text.count("\n", 0, pos) + 1
            facts["environments"].append({"name": name, "line": lineno, "file": path})
            if kind == "begin":
                stack.append((name, lineno))
            else:
                if not stack:
                    facts["env_errors"].append({"kind": "end_without_begin", "name": name,
                                                "line": lineno, "file": path, "other": None})
                else:
                    top, top_line = stack[-1]
                    if top == name:
                        stack.pop()
                    else:
                        # tolerate a properly closed inner mismatch: search the stack
                        found = None
                        for idx in range(len(stack) - 1, -1, -1):
                            if stack[idx][0] == name:
                                found = idx
                                break
                        if found is None:
                            facts["env_errors"].append({"kind": "end_without_begin", "name": name,
                                                        "line": lineno, "file": path, "other": None})
                        else:
                            for nm, ln in stack[found + 1:]:
                                facts["env_errors"].append({
                                    "kind": "unclosed", "name": nm, "line": ln,
                                    "file": path, "other": name})
                            del stack[found:]
        for name, lineno in stack:
            facts["env_errors"].append({"kind": "unclosed_at_eof", "name": name,
                                        "line": lineno, "file": path, "other": None})
        facts["math_envs"].extend(
            [e for e in facts["environments"] if e["name"] in MATH_ENVS and e["file"] == path])
        facts["tabulars"].extend(_parse_tabulars(tf, path))
    return facts


def _parse_tabulars(tf, path):
    """Locate tabular-like environments and count & per row."""
    out = []
    lines = tf.code
    # absolute offset of each line start, so a match index inside one line can
    # be turned into an index into the whole document
    offsets = []
    acc = 0
    for line in lines:
        offsets.append(acc)
        acc += len(line) + 1
    full = "\n".join(lines)
    i = 0
    while i < len(lines):
        code = lines[i]
        m = TABULAR_BEGIN_RE.search(code)
        if not m or (i + 1) in tf.verbatim_lines:
            i += 1
            continue
        name = m.group(1)
        abs_pos = offsets[i] + m.end()
        spec, _ = split_braces(full, abs_pos)
        if spec is None and full[abs_pos:abs_pos + 1] == "[":
            close = full.find("]", abs_pos)
            if close > 0:
                spec, _ = split_braces(full, close)
        cols = parse_tabular_spec(spec or "")
        rows = []
        end_line = i + 1
        j = i
        depth = 0
        while j < len(lines):
            if j > i:
                b = TABULAR_BEGIN_RE.search(lines[j])
                e = re.search(r"\\end\s*\{%s\}" % re.escape(name), lines[j])
                if b:
                    depth += 1
                if e:
                    if depth == 0:
                        end_line = j + 1
                        break
                    depth -= 1
            j += 1
        if j >= len(lines):
            end_line = len(lines)
        for k in range(i, min(end_line, len(lines))):
            row = lines[k]
            if k == i:
                row = row[m.end():]
            if re.search(r"\\(?:toprule|midrule|bottomrule|hline|cline|cmidrule|addlinespace|endhead|endfirsthead|endfoot|endlastfoot)", row):
                row = re.sub(r"\\(?:toprule|midrule|bottomrule|hline|cline\{[^}]*\}|cmidrule(?:\([^)]*\))?\{[^}]*\}|addlinespace(?:\[[^\]]*\])?|endhead|endfirsthead|endfoot|endlastfoot)", "", row)
            if not row.strip():
                continue
            amp = len(re.findall(r"(?<!\\)&", row))
            if amp:
                rows.append({"line": k + 1, "amp": amp, "text": row.strip()[:120]})
        out.append({"env": name, "start": i + 1, "end": end_line, "spec": spec or "",
                    "cols": cols, "rows": rows, "file": path})
        i = max(end_line, i + 1)
    return out

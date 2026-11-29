"""Read TeX, BibTeX and .aux artefacts.

A TeX log interleaves file opens, errors, warnings and package banners.  The
parser keeps the order, resolves the file a message belongs to from the open
file stack, understands both ``file:line: message`` (with ``-file-line-error``)
and the classic ``! message`` + ``l.N`` pair, and never counts the same error
twice.

The output is plain data; the diagnosis layer decides what is cause and what is
cascade.
"""

from __future__ import annotations

import os
import re

FATAL = (
    "Emergency stop", "Fatal error occurred", "job aborted",
    "no output PDF file produced", "==> Fatal error occurred",
)

CATEGORY_PATTERNS = [
    (r"Undefined control sequence", "undefined_cs"),
    (r"Missing \$ inserted", "missing_math"),
    (r"Runaway argument", "runaway_argument"),
    (r"File `([^']+)' not found", "missing_file"),
    (r"I can't find file `([^']+)'", "missing_file"),
    (r"Unknown option `([^']+)' for package `([^']+)'", "unknown_option"),
    (r"Option `([^']+)' for package `([^']+)' is not supported", "unknown_option"),
    (r"Too many \}", "extra_brace"),
    (r"Missing \} inserted", "missing_brace"),
    (r"Missing \\(begin|end)\{document\}", "document_structure"),
    (r"TeX capacity exceeded", "capacity"),
    (r"Font .* not found", "missing_font"),
    (r"Font shape .* undefined", "font_shape"),
    (r"LaTeX Error: (.+)", "latex_error"),
    (r"Package (\S+) Error: (.+)", "package_error"),
    (r"Class (\S+) Error: (.+)", "class_error"),
    (r"^\s*! (.+)$", "tex_error"),
]

FILE_OPEN = re.compile(r"\((?:\./)?([^\s()\[\]]+\.(?:tex|sty|cls|def|cfg|clo|fd|ldf|bib|aux|bbl))")
THIS_IS = re.compile(r"This is ([\w\-]+), Version ([^()]+?) \(([^)]*)\)")
OUTPUT = re.compile(r"Output written on .*?\((\d+)\s+pages?,\s*(\d+)\s+bytes\)")
PKG_VERSION = re.compile(r"^Package: (\S+) (\d{4}/\d{2}/\d{2}) (.+?)\s*$")
ERR_FILELINE = re.compile(r"^(.+?\.(?:tex|sty|cls|def|cfg|clo|fd|ldf|bbl)):(\d+):\s+(.*)$")
ERR_CLASSIC = re.compile(r"^!\s*(.+)$")
LINE_MARK = re.compile(r"^l\.(\d+)\s?(.*)$")
OVERFULL = re.compile(r"^(Overfull|Underfull) \\([hv])box \(([-\d.]+)pt too (wide|high)\)")
UNDEF_REF = re.compile(r"Warning: Reference `([^']*)' on page (\d+) undefined")
UNDEF_CITE = re.compile(r"Warning: Citation `([^']*)' on page (\d+) undefined")
DUP_LABEL = re.compile(r"Label `([^']*)' multiply defined")
MISSING_CHAR = re.compile(r"Missing character: There is no (.+?) in font")
FONT_SHAPE = re.compile(r"Font shape `([^']*)' undefined")
RERUN = re.compile(r"(Rerun to get|Label\(s\) may have changed|There were undefined references|"
                   r"rerunfilecheck|Please \(re\)run)")
NO_ROOM = re.compile(r"No room for a new \\[A-Za-z]+")
FILE_LIST_LINE = re.compile(r"^\s*\*(\S+)\s+(.*)$")


def read_text(path):
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except (OSError, IOError):
        return ""
    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def parse_tex_log(text, default_file="main.tex"):
    facts = {
        "errors": [], "warnings": [], "overfull": [], "packages": [],
        "engine": None, "version": None, "distribution": None,
        "pages": None, "bytes": None, "rerun": False, "files": [],
        "fatal": [], "events": [], "lines": 0,
    }
    if not text:
        return facts
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    facts["lines"] = len(lines)

    m = THIS_IS.search(text[:3000])
    if m:
        facts["engine"] = m.group(1)
        facts["version"] = m.group(2).strip()
        facts["distribution"] = m.group(3).strip()
    om = OUTPUT.search(text)
    if om:
        facts["pages"] = int(om.group(1))
        facts["bytes"] = int(om.group(2))

    stack = []
    i = 0
    while i < len(lines):
        line = lines[i]

        for fm in FILE_OPEN.finditer(line):
            name = fm.group(1)
            stack.append(os.path.basename(name))
            facts["files"].append(name)
        opens = len(FILE_OPEN.findall(line))
        closes = line.count(")") - line.count("(")
        for _ in range(max(0, closes - opens)):
            if stack:
                stack.pop()
        current = stack[-1] if stack else os.path.basename(default_file)

        pm = PKG_VERSION.match(line.strip())
        if pm and pm.group(1) not in [p["name"] for p in facts["packages"]]:
            facts["packages"].append({"name": pm.group(1), "date": pm.group(2),
                                      "version": pm.group(3).strip()})

        err = None
        em = ERR_FILELINE.match(line)
        if em and not line.startswith("("):
            err = {"file": os.path.basename(em.group(1)), "line": int(em.group(2)),
                   "message": em.group(3).strip(), "raw": line.strip()}
            # -file-line-error suppresses the "!" line but the following "l.N"
            # line still carries the offending source text; repairs that need to
            # name a control sequence depend on it.
            for k in range(i + 1, min(i + 6, len(lines))):
                lm = LINE_MARK.match(lines[k])
                if lm:
                    err["context"] = lm.group(2).strip()[:160]
                    break
        else:
            cm = ERR_CLASSIC.match(line)
            if cm:
                message = cm.group(1).strip()
                lineno = None
                follow = ""
                for k in range(i + 1, min(i + 6, len(lines))):
                    lm = LINE_MARK.match(lines[k])
                    if lm:
                        lineno = int(lm.group(1))
                        follow = lm.group(2)
                        break
                err = {"file": current, "line": lineno, "message": message,
                       "raw": line.strip(), "context": follow.strip()[:160]}
        if err:
            err["category"] = categorize(err["message"])
            err["cascade"] = any(f.lower() in err["message"].lower() for f in FATAL) or \
                any(f.lower() in (err.get("raw") or "").lower() for f in FATAL)
            facts["errors"].append(err)
            facts["events"].append({"type": "error", "file": err["file"], "line": err["line"]})
            if err["cascade"]:
                facts["fatal"].append(err["message"])
            i += 1
            continue

        warning = None
        for label, regex in (("undefined_reference", UNDEF_REF), ("undefined_citation", UNDEF_CITE),
                             ("duplicate_label", DUP_LABEL), ("missing_character", MISSING_CHAR),
                             ("font_shape", FONT_SHAPE)):
            wm = regex.search(line)
            if wm:
                warning = {"kind": label, "file": current,
                           "line": None, "message": line.strip()[:200],
                           "detail": [g for g in wm.groups()]}
                break
        if warning is None and OVERFULL.match(line):
            om2 = OVERFULL.match(line)
            warning = {"kind": "overfull_box", "file": current, "line": None,
                       "message": line.strip()[:200],
                       "detail": [om2.group(3), om2.group(2), om2.group(4)]}
            facts["overfull"].append(warning)
        if warning is None and RERUN.search(line):
            facts["rerun"] = True
            warning = {"kind": "rerun_required", "file": current, "line": None,
                       "message": line.strip()[:200], "detail": []}
        if warning:
            facts["warnings"].append(warning)
        i += 1

    # -file-line-error duplicates the classic form; drop identical pairs.
    deduped = []
    for e in facts["errors"]:
        key = (e["file"], e["line"], re.sub(r"\s+", " ", e["message"]))
        if deduped and deduped[-1]["file"] == key[0] and deduped[-1]["line"] == key[1] \
                and re.sub(r"\s+", " ", deduped[-1]["message"]) == key[2]:
            continue
        deduped.append(e)
    facts["errors"] = deduped
    return facts


def categorize(message):
    msg = message or ""
    for pattern, cat in CATEGORY_PATTERNS:
        m = re.search(pattern, msg)
        if m:
            return cat
    return "other"


def error_signature(err):
    """A stable identity for one error, used to prove a repair was not repeated."""
    return "%s|%s|%s" % (err.get("file") or "", err.get("line") or "",
                         re.sub(r"[0-9]+", "N", err.get("message") or "")[:90])


def parse_bibtex_log(text):
    out = {"errors": [], "warnings": []}
    if not text:
        return out
    for line in text.replace("\r", "\n").split("\n"):
        s = line.strip()
        if not s:
            continue
        if s.startswith("I couldn't open") or s.startswith("I found no") or "error message" in s.lower():
            out["errors"].append(s[:200])
        elif s.startswith("Warning--"):
            out["warnings"].append(s[:200])
        elif re.match(r"^\(There (was|were) \d+ (warning|error)", s):
            continue
    return out


def parse_aux(text):
    out = {"labels": {}, "citations": [], "bibdata": [], "bibstyle": None,
           "rerun": False, "pages": None}
    if not text:
        return out
    for m in re.finditer(r"\\newlabel\{([^}]*)\}\{\{(.*?)\}\{([^}]*)\}", text, re.S):
        out["labels"][m.group(1)] = {"number": m.group(2), "page": m.group(3)}
    for m in re.finditer(r"\\citation\{([^}]*)\}", text):
        for key in m.group(1).split(","):
            if key.strip():
                out["citations"].append(key.strip())
    bd = re.search(r"\\bibdata\{([^}]*)\}", text)
    if bd:
        out["bibdata"] = [x.strip() for x in bd.group(1).split(",") if x.strip()]
    bs = re.search(r"\\bibstyle\{([^}]*)\}", text)
    if bs:
        out["bibstyle"] = bs.group(1).strip()
    return out


def find_logs(build_dir):
    """Return {stem: {'log': path, 'blg': path, 'aux': path}} for a build tree."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(build_dir):
        for name in filenames:
            stem, ext = os.path.splitext(name)
            if ext.lower() in (".log", ".blg", ".aux"):
                out.setdefault(stem, {})[ext.lower()[1:]] = os.path.join(dirpath, name)
    return out

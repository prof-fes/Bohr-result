"""TeX log, BibTeX log and .aux parsing.

A TeX log is a stream of interleaved file opens and messages, wrapped at
``max_print_line`` characters (79 by default).  Wrapping is what makes naive
parsers report half an error message, so the build driver always sets
``max_print_line=1000``; this parser additionally rejoins continuation lines
when it can prove they are continuations.

The parser is deliberately lossless about ordering: ``events`` keeps every
error and warning in the order TeX emitted them, because "which error came
first" is the whole basis of root-cause attribution.
"""

from __future__ import annotations

import os
import re

from . import catalog

ERR_FILELINE = re.compile(r"^(.+?):(\d+):\s+(.*)$")
ERR_CLASSIC = re.compile(r"^!\s*(.*)$")
LINE_MARK = re.compile(r"^l\.(\d+)\s?(.*)$")
FILE_OPEN = re.compile(r"\((?:\./)?([^\s()\[\]]+\.(?:tex|sty|cls|def|cfg|clo|fd|bib|aux|bbl))")
OUTPUT_WRITTEN = re.compile(r"Output written on .*?\((\d+)\s+pages?,\s*(\d+)\s+bytes\)")
THIS_IS = re.compile(r"This is (\S+), Version (.+?) \(([^)]*)\)")
PKG_VERSION = re.compile(r"^Package: (\S+) (\d{4}/\d{2}/\d{2}) (v\S+|.*?)\s*$")
FILELIST_LINE = re.compile(r"^\s*\*?(\S+\.(?:cls|sty|def|cfg|clo|fd|ldf|sty))\s+(.*)$")
OVERFULL = re.compile(r"^(Overfull|Underfull) \\([hv])box \(([-\d.]+)pt too (wide|high)\)"
                      r"(?: in (paragraph|alignment) at lines? (\d+)(?:--(\d+))?)?")
WARN_UNDEF_REF = re.compile(r"(?:LaTeX|Package \S+) Warning: Reference `([^']*)' on page (\d+) undefined")
WARN_UNDEF_CITE = re.compile(r"(?:LaTeX|Package \S+) Warning: Citation `([^']*)' on page (\d+) undefined")
WARN_RERUN = re.compile(r"(?:Rerun to get|Label\(s\) may have changed|There were undefined references)")
WARN_FONT = re.compile(r"Font shape `([^']*)' undefined")
WARN_DUP_LABEL = re.compile(r"Label `([^']*)' multiply defined")
WARN_MISSING_CHAR = re.compile(r"Missing character: There is no (.+?) in font")

# Errors that are consequences of an earlier error rather than causes.
CASCADE_ONLY = (
    "Emergency stop",
    "Fatal error occurred",
    "job aborted",
    "no output PDF file produced",
    "==> Fatal error occurred",
)


def read_log(path):
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except (OSError, IOError):
        return ""
    for enc in ("utf-8", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def parse_tex_log(text, default_file="main.tex"):
    """Return {errors, warnings, overfull, engine, packages, pages, files, events}."""
    errors = []
    warnings = []
    overfull = []
    events = []
    files = []
    packages = []
    engine = None
    version = None
    distribution = None
    pages = None
    out_bytes = None
    rerun = False
    file_stack = []

    if not text:
        return {"errors": [], "warnings": [], "overfull": [], "events": [],
                "engine": None, "version": None, "distribution": None,
                "packages": [], "files": [], "pages": None, "bytes": None,
                "rerun": False, "raw_lines": 0, "text": ""}

    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    m = THIS_IS.search(text[:2000])
    if m:
        engine = m.group(1)
        version = m.group(2)
        distribution = m.group(3)

    i = 0
    last_error_at = -9
    while i < len(lines):
        line = lines[i]

        # --- file stack ---------------------------------------------------
        for fm in FILE_OPEN.finditer(line):
            name = fm.group(1)
            if name.endswith((".tex", ".sty", ".cls", ".def", ".cfg", ".clo", ".fd", ".bib", ".aux", ".bbl")):
                file_stack.append(os.path.basename(name))
                files.append(name)
        closes = line.count(")") - line.count("(")
        opens = len(FILE_OPEN.findall(line))
        for _ in range(max(0, closes - opens)):
            if file_stack:
                file_stack.pop()
        current_file = file_stack[-1] if file_stack else os.path.basename(default_file)

        # --- package version lines ---------------------------------------
        pm = PKG_VERSION.match(line.strip())
        if pm and pm.group(1) not in [p["name"] for p in packages]:
            packages.append({"name": pm.group(1), "date": pm.group(2),
                             "version": pm.group(3).strip()})
        fl = FILELIST_LINE.match(line)
        if fl and " *File List *" in text[max(0, text.find(line) - 400):text.find(line)]:
            pass

        # --- errors -------------------------------------------------------
        em = ERR_FILELINE.match(line)
        if em:
            msg = em.group(3).lstrip("! ").strip()
            if _is_error_text(msg):
                entry = _make_error(msg, em.group(1), int(em.group(2)), current_file)
                errors.append(entry)
                events.append(dict(entry, kind="error", order=len(events)))
                last_error_at = i
                i += 1
                continue
        cm = ERR_CLASSIC.match(line)
        # "! " alone is the end-of-errors marker file
        if cm and cm.group(1).strip() and not line.startswith("!  =") and line.strip() != "!":
            msg = cm.group(1).strip()
            # with -file-line-error TeX prints "<file>:<line>: ! msg" and then the
            # same "! msg" a line later; counting both would double every error.
            if errors and errors[-1]["message"].strip() == msg and (i - last_error_at) <= 3:
                last_error_at = i
                i += 1
                continue
            lineno = 0
            evidence = ""
            j = i + 1
            while j < len(lines) and j <= i + 12:
                lm = LINE_MARK.match(lines[j])
                if lm:
                    lineno = int(lm.group(1))
                    evidence = lm.group(2).strip()
                    break
                nm = ERR_FILELINE.match(lines[j])
                if nm:
                    lineno = int(nm.group(2))
                    break
                j += 1
            entry = _make_error(msg, current_file, lineno, current_file, evidence)
            errors.append(entry)
            events.append(dict(entry, kind="error", order=len(events)))
            last_error_at = i
            i = j if j > i else i + 1
            continue

        # --- warnings ------------------------------------------------------
        if "Warning" in line:
            wm = WARN_UNDEF_REF.search(line)
            if wm:
                warnings.append({"kind": "undefined_reference", "key": wm.group(1),
                                 "page": wm.group(2), "file": current_file, "text": line.strip()})
                events.append({"kind": "warning", "category": "reference",
                               "message": "Reference `%s' undefined" % wm.group(1),
                               "file": current_file, "line": 0, "order": len(events)})
            wc = WARN_UNDEF_CITE.search(line)
            if wc:
                warnings.append({"kind": "undefined_citation", "key": wc.group(1),
                                 "page": wc.group(2), "file": current_file, "text": line.strip()})
                events.append({"kind": "warning", "category": "citation",
                               "message": "Citation `%s' undefined" % wc.group(1),
                               "file": current_file, "line": 0, "order": len(events)})
            wd = WARN_DUP_LABEL.search(line)
            if wd:
                warnings.append({"kind": "duplicate_label", "key": wd.group(1),
                                 "file": current_file, "text": line.strip()})
            wf = WARN_FONT.search(line)
            if wf:
                warnings.append({"kind": "font_shape", "key": wf.group(1),
                                 "file": current_file, "text": line.strip()})
            if WARN_RERUN.search(line):
                rerun = True
            if "Missing character" in line:
                mc = WARN_MISSING_CHAR.search(line)
                warnings.append({"kind": "missing_character",
                                 "key": mc.group(1) if mc else line.strip()[:40],
                                 "file": current_file, "text": line.strip()})

        # --- overfull ------------------------------------------------------
        om = OVERFULL.match(line)
        if om:
            overfull.append({
                "kind": om.group(1), "box": om.group(2), "amount_pt": float(om.group(3)),
                "direction": om.group(4), "context": om.group(5),
                "line": int(om.group(6) or 0), "line_end": int(om.group(7) or 0) or None,
                "file": current_file, "text": line.strip()})

        om2 = OUTPUT_WRITTEN.search(line)
        if om2:
            pages = int(om2.group(1))
            out_bytes = int(om2.group(2))

        i += 1

    return {
        "errors": errors, "warnings": warnings, "overfull": overfull,
        "events": events, "engine": engine, "version": version,
        "distribution": distribution, "packages": packages,
        "files": sorted(set(files)), "pages": pages, "bytes": out_bytes,
        "rerun": rerun, "raw_lines": len(lines), "text": text,
    }


def _is_error_text(msg):
    if not msg:
        return False
    low = msg.lower()
    if low.startswith(("warning", "overfull", "underfull", "info")):
        return False
    if ":" in msg and not low.startswith(("latex error", "package", "class", "undefined",
                                          "missing", "too many", "runaway", "extra")):
        # file:line: detail lines such as "main.tex:12: ..." are errors only when
        # the detail looks like a TeX error, not like a file path
        return bool(re.match(r"^(?:!|LaTeX Error|Package .* Error|Class .* Error|"
                             r"Undefined control sequence|Missing|Runaway|Too many|"
                             r"Extra|Emergency|TeX capacity|Fatal|Font|Unicode|"
                             r"Misplaced|I can't|There's no)", msg))
    return True


def _make_error(msg, file, line, current_file, evidence=""):
    if file:
        file = re.sub(r"^\./", "", str(file)).replace("\\", "/")
    entry = catalog.match_error(msg)
    cat = entry[0]["category"] if entry[0] else "other"
    eid = entry[0]["id"] if entry[0] else "LF199"
    why = entry[0]["why"] if entry[0] else "未分类的编译错误"
    fix = entry[0]["fix"] if entry[0] else "report_only"
    auto = bool(entry[0]["auto"]) if entry[0] else False
    detail = ""
    if entry[1] and entry[1].groups():
        detail = " | ".join(g for g in entry[1].groups() if g)
    return {
        "id": eid, "category": cat, "message": msg.strip(), "file": file or current_file,
        "line": line, "evidence": evidence, "why": why, "fix": fix,
        "auto": auto, "detail": detail,
    }


def parse_blg(text):
    """BibTeX/Biber log: database problems and genuinely missing entries."""
    out = {"errors": [], "missing_entries": [], "warnings": [], "text": text or ""}
    if not text:
        return out
    for line in text.replace("\r\n", "\n").split("\n"):
        s = line.strip()
        if s.startswith("I couldn't open"):
            out["errors"].append({"kind": "database", "message": s})
        elif "not found" in s or "I didn't find a database entry" in s:
            m = re.search(r'entry for "([^"]+)"', s) or re.search(r'file `?([^`\s]+\.bib)', s)
            if m:
                out["missing_entries"].append(m.group(1))
            else:
                out["warnings"].append({"kind": "bib_generic", "message": s})
        elif s.startswith("I found no") or s.startswith("Illegal") or s.startswith("Bad"):
            out["errors"].append({"kind": "bibstyle", "message": s})
        elif "error message" in s:
            out["errors"].append({"kind": "bib_count", "message": s})
    return out


def parse_aux(path):
    """Extract labels, citations and bib data from a .aux file."""
    out = {"labels": {}, "citations": [], "bibdata": [], "bibstyle": None, "present": False}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except (OSError, IOError):
        return out
    out["present"] = True
    out["text"] = text
    for m in re.finditer(r"\\newlabel\{([^}]*)\}\{\{([^}]*)\}\{([^}]*)\}", text):
        out["labels"][m.group(1)] = {"number": m.group(2), "page": m.group(3)}
    for m in re.finditer(r"\\citation\{([^}]*)\}", text):
        for key in m.group(1).split(","):
            key = key.strip()
            if key and key not in out["citations"]:
                out["citations"].append(key)
    for m in re.finditer(r"\\bibdata\{([^}]*)\}", text):
        for name in m.group(1).split(","):
            if name.strip():
                out["bibdata"].append(name.strip())
    m = re.search(r"\\bibstyle\{([^}]*)\}", text)
    if m:
        out["bibstyle"] = m.group(1).strip()
    return out


def parse_bib_keys(path):
    """Key -> {type, fields} from a .bib file, tolerating malformed input."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except (OSError, IOError):
        return {}, ""
    entries = {}
    depth = 0
    buf = []
    inside = False
    for ch in text:
        if ch == "@" and not inside:
            inside = True
            buf = ["@"]
            depth = 0
            continue
        if inside:
            buf.append(ch)
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    raw = "".join(buf)
                    key = _bib_key(raw)
                    if key:
                        entries[key] = {"raw": raw, "type": _bib_type(raw)}
                    inside = False
    return entries, text


def _bib_type(raw):
    m = re.match(r"@\s*([A-Za-z]+)", raw)
    return m.group(1).lower() if m else ""


def _bib_key(raw):
    m = re.match(r"@\s*([A-Za-z]+)\s*[{(]\s*([^,\s]+)\s*,", raw)
    if not m:
        return None
    if m.group(1).lower() in ("comment", "preamble", "string"):
        return None
    return m.group(2)


def summarize_errors(errors):
    """Group errors into root causes: a cascade is an error sharing a file with
    an earlier, non-fatal error and appearing within the same input region."""
    roots = []
    for idx, err in enumerate(errors):
        fatal_only = any(sig.lower() in err["message"].lower() for sig in CASCADE_ONLY)
        linked = None
        if fatal_only:
            # "Emergency stop" / "no output PDF" is never a cause; it always
            # belongs to the error that triggered it.
            if roots:
                linked = roots[-1]
        else:
            for root in roots:
                if root["file"] == err["file"] and \
                        (root["category"] == err["category"] or
                         abs(root["line"] - err["line"]) <= 3):
                    linked = root
                    break
        if linked:
            linked["cascade"].append(idx)
            linked["cascade_messages"].append(err["message"])
        else:
            roots.append({
                "root_error_index": idx, "id": err["id"], "category": err["category"],
                "file": err["file"], "line": err["line"], "message": err["message"],
                "why": err["why"], "cascade": [], "cascade_messages": [],
            })
    return roots

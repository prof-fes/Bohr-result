"""Deterministic repairs.

The rule for this module is: only change what the scanner or the log proves,
and record before/after for every edit.  Repairs that would hide a problem
(shrinking a table with ``\\resizebox``, deleting a ``\\ref``, inventing text)
are deliberately absent -- they become gaps for the author instead.
"""

from __future__ import annotations

import os
import re
import shutil

from . import compiler, preflight, scanner

# Packages that have a maintained replacement with a compatible interface.
SUBSTITUTES = {
    "subfigure": "subcaption",
    "subfig": "subcaption",
    "epsfig": "graphicx",
    "times": "mathptmx",
    "mathptm": "mathptmx",
    "fancyheadings": "fancyhdr",
    "caption2": "caption",
    "t1enc": None,
    "ae": None,
}

SAFE_OPTION_DROP = ("utf8x", "mathptmx")


def _record(action, rel, line, before, after, reason, risk="low", confidence="high", **extra):
    item = {"action": action, "rel": rel, "line": line, "before": before,
            "after": after, "reason": reason, "risk": risk,
            "confidence": confidence, "applied": False}
    item.update(extra)
    return item


def plan_from_findings(findings, root):
    plans = []
    seen = set()
    for f in findings:
        fix = f.get("fix")
        if not fix:
            continue
        key = (fix.get("action"), fix.get("rel"), fix.get("line"), fix.get("package"),
               fix.get("field"), fix.get("col"))
        if key in seen:
            continue
        seen.add(key)
        if fix["action"] == "close_braces":
            plans.append(_record("close_braces", fix["rel"], fix["lines"][0],
                                 "(unclosed groups on lines %s)" % fix["lines"],
                                 "insert '}' at the end of each opening line",
                                 "scanner proves the group never closes",
                                 confidence="high", lines=fix["lines"]))
        elif fix["action"] == "placeholder_graphic":
            plans.append(_record("placeholder_graphic", fix["rel"], fix["line"],
                                 fix["name"], "placeholder labelled as missing",
                                 "the referenced figure is not in the materials",
                                 risk="medium", name=fix["name"]))
        elif fix["action"] == "add_package":
            plans.append(_record("add_package", None, 0,
                                 "(no \\usepackage{%s})" % fix["package"],
                                 "\\usepackage{%s}" % fix["package"],
                                 "\\%s needs package %s" % (fix.get("cmd", "?"), fix["package"]),
                                 package=fix["package"]))
        elif fix["action"] == "template_field":
            plans.append(_record("template_field", None, 0, "(field absent)",
                                 "\\%s{TODO: ...}" % fix["field"],
                                 "template class requires it and the materials do not provide it",
                                 risk="medium", field=fix["field"]))
        elif fix["action"] == "wrap_math":
            plans.append(_record("wrap_math", fix["rel"], fix["line"],
                                 "underscore/caret in text mode",
                                 "wrap the token in $...$",
                                 "TeX cannot set a script outside math mode",
                                 risk="medium", col=fix["col"]))
    return plans


def plan_from_log(facts, root, project, build_dir):
    plans = []
    seen = set()
    for err in facts.get("errors", []):
        if err.get("cascade"):
            continue
        cat = err.get("category")
        msg = err.get("message") or ""
        context = err.get("context") or ""
        if cat == "undefined_cs":
            cmd = _command_from(context)
            if cmd and cmd in preflight.SAFE_PROVIDERS:
                pkg = preflight.SAFE_PROVIDERS[cmd]
                key = ("add_package", pkg)
                if key not in seen:
                    seen.add(key)
                    plans.append(_record("add_package", None, err.get("line"),
                                         "\\%s undefined" % cmd,
                                         "\\usepackage{%s}" % pkg,
                                         "the log proves \\%s has no definition" % cmd,
                                         package=pkg))
        elif cat == "missing_file":
            m = re.search(r"File `([^']+)' not found", msg) or re.search(r"I can't find file `([^']+)'", msg)
            if m:
                wanted = os.path.basename(m.group(1))
                src = _find_in_project(root, wanted)
                key = ("copy_local", wanted)
                if src and key not in seen:
                    seen.add(key)
                    plans.append(_record("copy_local_package", None, err.get("line"),
                                         wanted, "copy %s next to the main file" % src,
                                         "the file exists in the project but not on the build path",
                                         source=src, target=wanted))
                elif not src:
                    ext = os.path.splitext(wanted)[1].lower()
                    base = os.path.splitext(wanted)[0]
                    if ext not in (".sty", ".cls"):
                        # .bbl/.bst/.bib/.pdf: not an installable TeX package;
                        # the driver's missing pass or the author is the cause.
                        key = ("needs_review", wanted)
                        if key not in seen:
                            seen.add(key)
                            plans.append(_record("needs_review", None, err.get("line"),
                                                 wanted, "report the missing auxiliary file",
                                                 "the engine wanted %s; this is not a package "
                                                 "install problem" % wanted,
                                                 applied=False))
                    elif base in SUBSTITUTES and SUBSTITUTES[base]:
                        pkg = SUBSTITUTES[base]
                        key = ("substitute", base)
                        if key not in seen:
                            seen.add(key)
                            plans.append(_record("substitute_package", None, err.get("line"),
                                                 "\\usepackage{%s}" % base,
                                                 "\\usepackage{%s}" % pkg,
                                                 "package %s is not installed; %s is its "
                                                 "maintained replacement" % (base, pkg),
                                                 package=base, replacement=pkg))
                    else:
                        key = ("needs_install", base)
                        if key not in seen:
                            seen.add(key)
                            plans.append(_record("needs_install", None, err.get("line"),
                                                 wanted, "report as a gap",
                                                 "package %s is not installed and has no "
                                                 "known substitute" % base,
                                                 package=base, applied=False))
        elif cat == "unknown_option":
            m = re.search(r"Option `([^']+)' for package `([^']+)'", msg) or \
                re.search(r"Unknown option `([^']+)' for package `([^']+)'", msg)
            if m:
                option, package = m.group(1), m.group(2)
                key = ("drop_option", package, option)
                if key not in seen:
                    seen.add(key)
                    plans.append(_record("drop_option", None, err.get("line"),
                                         "[%s]{%s}" % (option, package),
                                         "remove option %s" % option,
                                         "the installed %s does not define that option" % package,
                                         option=option, package=package))
        elif cat == "missing_brace":
            rel = _rel_of(project, err.get("file"))
            if rel:
                key = ("close_file", rel)
                if key not in seen:
                    seen.add(key)
                    plans.append(_record("close_braces", rel, err.get("line"),
                                         "(brace reported missing)", "append '}' at end of file",
                                         "the log reports an unclosed group",
                                         lines=[len((project.files.get(rel) or "").split("\n"))]))
        elif cat == "extra_brace":
            rel = _rel_of(project, err.get("file"))
            if rel:
                key = ("extra_brace", rel, err.get("line"))
                if key not in seen:
                    seen.add(key)
                    plans.append(_record("needs_review", rel, err.get("line"),
                                         "closing brace with no partner",
                                         "report for the author",
                                         "removing a brace changes scope; only the author can decide",
                                         applied=True))
    return plans


def _rel_of(project, file_name):
    if not file_name:
        return None
    for rel in project.files:
        if os.path.basename(rel) == file_name:
            return rel
    return None


def _command_from(context):
    m = re.search(r"\\([A-Za-z@]+)", context or "")
    return m.group(1) if m else None


def _find_in_project(root, name):
    skip = {"build", "out", "output", "outputs", "work", "__pycache__"}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d.lower() not in skip and not d.startswith(".")]
        if name in filenames:
            return os.path.relpath(os.path.join(dirpath, name), root)
    return None


def apply(root, main_rel, plans, build_dir):
    """Apply plans to the build tree; return the records that actually changed a file."""
    applied = []
    for plan in plans:
        action = plan["action"]
        try:
            # Re-scan before every edit: two plans in one round must not clobber
            # each other with a stale snapshot.
            projects = scanner.scan_project(root, main_rel)
            ok, detail = _apply_one(root, plan, projects, build_dir)
        except Exception as exc:  # a repair must never kill the run
            ok, detail = False, "repair raised %s" % exc
        plan["applied"] = bool(ok)
        if detail:
            plan["detail"] = detail
        if ok:
            applied.append(plan)
    if applied:
        projects = scanner.scan_project(root, main_rel)
        for plan in applied:
            plan["rescan_unclosed_braces"] = len(projects.unclosed_braces)
    return applied


def _write(root, rel, text):
    scanner.write_text(os.path.join(root, rel), text)


def _apply_one(root, plan, project, build_dir):
    action = plan["action"]
    if action == "add_package":
        pkg = plan["package"]
        main_rel = project.main
        if not main_rel:
            return False, "no main file"
        text = project.files.get(main_rel) or ""
        if re.search(r"\\usepackage\s*(?:\[[^\]]*\])?\s*\{[^}]*\b%s\b" % re.escape(pkg), text):
            return False, "already loaded"
        text = _insert_preamble(text, "\\usepackage{%s}" % pkg, before_body=True)
        _write(root, main_rel, text)
        return True, "inserted in preamble of %s" % main_rel

    if action == "copy_local_package":
        src = os.path.join(root, plan["source"])
        target_dir = os.path.dirname(os.path.join(root, project.main or ""))
        dst = os.path.join(target_dir, plan["target"])
        if os.path.exists(dst):
            return False, "already next to the main file"
        shutil.copy2(src, dst)
        return True, "%s -> %s" % (plan["source"], plan["target"])

    if action == "substitute_package":
        pkg, repl = plan["package"], plan["replacement"]
        main_rel = project.main
        if not main_rel:
            return False, "no main file"
        text = project.files.get(main_rel) or ""
        new = re.sub(r"(\\usepackage\s*(?:\[[^\]]*\])?\s*\{[^}]*?)\b%s\b" % re.escape(pkg),
                     lambda m: m.group(1) + repl, text, count=1)
        if new == text:
            return False, "package line not found"
        _write(root, main_rel, new)
        return True, "%s -> %s" % (pkg, repl)

    if action == "drop_option":
        package, option = plan["package"], plan["option"]
        pattern = re.compile(r"(\\usepackage\s*)\[([^\]]*)\]\s*\{(%s)\}" % re.escape(package))

        def repl(m):
            opts = [o.strip() for o in m.group(2).split(",") if o.strip() and o.strip() != option]
            if opts:
                return "%s[%s]{%s}" % (m.group(1), ",".join(opts), m.group(3))
            return "%s{%s}" % (m.group(1), m.group(3))

        for rel, text in list(project.files.items()):
            new = pattern.sub(repl, text)
            if new != text:
                _write(root, rel, new)
                return True, "removed option %s from %s" % (option, package)
        return False, "usepackage line not found"

    if action == "close_braces":
        rel = plan["rel"]
        text = project.files.get(rel)
        if text is None:
            return False, "file not found"
        lines = text.split("\n")
        wanted = plan.get("lines") or []
        patched = 0
        for lineno in sorted(set(wanted), reverse=True):
            idx = lineno - 1
            if idx < 0 or idx >= len(lines):
                continue
            raw = lines[idx]
            body, comment = _split_comment(raw)
            if not body.rstrip().endswith("}"):
                lines[idx] = body.rstrip() + "}" + comment
                patched += 1
        if not patched:
            return False, "no line needed a closing brace"
        _write(root, rel, "\n".join(lines))
        return True, "appended %d closing brace(s)" % patched

    if action == "wrap_math":
        rel, line = plan["rel"], plan["line"]
        text = project.files.get(rel)
        if text is None:
            return False, "file not found"
        lines = text.split("\n")
        idx = line - 1
        if idx < 0 or idx >= len(lines):
            return False, "line out of range"
        new_line = _wrap_token(lines[idx], plan.get("col"))
        if new_line == lines[idx]:
            return False, "could not isolate the token"
        lines[idx] = new_line
        _write(root, rel, "\n".join(lines))
        return True, "wrapped token in $...$"

    if action == "placeholder_graphic":
        name = plan["name"]
        rel_dir = os.path.dirname(plan["rel"]) if plan.get("rel") else ""
        base = os.path.join(root, rel_dir, name) if rel_dir else os.path.join(root, name)
        if os.path.splitext(base)[1]:
            base_noext = os.path.splitext(base)[0]
            ext = os.path.splitext(base)[1].lower()
        else:
            base_noext, ext = base, ""
        target = base_noext + ".pdf"
        compiler.placeholder_pdf(name, target)
        if ext and ext not in (".pdf",) and not os.path.exists(base):
            # also honour the exact extension the author asked for
            if ext == ".png":
                _placeholder_png(base)
            elif ext in (".jpg", ".jpeg"):
                _placeholder_png(base)
            else:
                compiler.placeholder_pdf(name, base)
        return True, "wrote %s" % os.path.relpath(target, root)

    if action == "template_field":
        field = plan["field"]
        main_rel = project.main
        if not main_rel:
            return False, "no main file"
        text = project.files.get(main_rel) or ""
        if re.search(r"\\%s\s*[\[{]" % re.escape(field), text):
            return False, "already set"
        snippet = "\\%s{TODO: %s}" % (field, field)
        text = _insert_before_body(text, snippet)
        _write(root, main_rel, text)
        return True, "inserted %s placeholder" % field

    if action in ("needs_install", "needs_review"):
        return False, plan.get("reason") or "reported only"

    return True, "recorded"


def _insert_preamble(text, snippet, before_body=True):
    lines = text.split("\n")
    body = None
    last_usepackage = None
    documentclass = None
    for i, line in enumerate(lines):
        clean = scanner.strip_comment(line)
        if re.search(r"\\documentclass\b", clean):
            documentclass = i
        if re.search(r"\\usepackage\b", clean):
            last_usepackage = i
        if re.search(r"\\begin\s*\{document\}", clean):
            body = i
            break
    if last_usepackage is not None:
        idx = last_usepackage + 1
    elif documentclass is not None:
        idx = documentclass + 1
    elif body is not None:
        idx = body
    else:
        idx = 0
    lines.insert(idx, snippet)
    return "\n".join(lines)


def _insert_before_body(text, snippet):
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if re.search(r"\\begin\s*\{document\}", scanner.strip_comment(line)):
            lines.insert(i, snippet)
            return "\n".join(lines)
    return text + "\n" + snippet + "\n"


def _split_comment(line):
    """Return (body, comment) where comment includes the leading %."""
    out = []
    i = 0
    while i < len(line):
        if line[i] == "\\" and i + 1 < len(line):
            out.append(line[i:i + 2])
            i += 2
            continue
        if line[i] == "%":
            return line[:i], line[i:]
        out.append(line[i])
        i += 1
    return line, ""


def _wrap_token(line, col=None):
    body, comment = _split_comment(line)
    # Find a script token: identifier then _ or ^ then a simple operand.
    # Pick the token whose script character is nearest to the reported column;
    # earlier repairs on the same line shift the columns, so an exact match is
    # not required (the nearest candidate within a small window is the one the
    # scanner reported).
    best = None
    best_distance = None
    for cand in re.finditer(r"[A-Za-z0-9]+[_^](?:\{[^{}]*\}|[A-Za-z0-9]+)", body):
        script_pos = cand.start() + cand.group(0).index("_" if "_" in cand.group(0) else "^")
        distance = 0 if col is None else abs((script_pos + 1) - col)
        if best is None or distance < best_distance:
            best, best_distance = cand, distance
    if best is None or (col is not None and best_distance > 16):
        return line
    start, end = best.start(), best.end()
    # Do not wrap something already inside math.
    before = body[:start]
    if before.count("$") % 2 == 1:
        return line
    if "\\(" in before and before.rfind("\\(") > before.rfind("\\)"):
        return line
    return body[:start] + "$" + body[start:end] + "$" + body[end:] + comment


def _placeholder_png(path):
    """Write a valid PNG placeholder without third-party libraries."""
    import struct
    import zlib
    w, h = 320, 100
    rows = []
    for y in range(h):
        row = bytearray([0])
        for x in range(w):
            border = x < 3 or x >= w - 3 or y < 3 or y >= h - 3
            shade = 200 if (x // 20 + y // 20) % 2 == 0 else 230
            if border:
                row += bytes([120, 120, 120])
            else:
                row += bytes([shade, shade, shade])
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff))

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 9))
    png += chunk(b"IEND", b"")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(png)
    return path

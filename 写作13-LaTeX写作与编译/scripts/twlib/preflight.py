"""Static preflight.

Every check here is something a TeX run would otherwise discover by stopping at
the first error.  Findings carry a stable code, the file and line, the root
cause, and (when the cause is mechanically provable) the repair to apply.

Severity ``error`` means the document cannot build as written; ``warn`` means it
may build but the result is wrong or fragile.
"""

from __future__ import annotations

import os
import re

from . import scanner

# Control sequences that only exist when a package is loaded.
COMMAND_PROVIDER = {
    "toprule": "booktabs", "midrule": "booktabs", "bottomrule": "booktabs",
    "cmidrule": "booktabs", "addlinespace": "booktabs",
    "multirow": "multirow", "makecell": "makecell", "thead": "makecell",
    "SI": "siunitx", "si": "siunitx", "num": "siunitx", "qty": "siunitx",
    "cref": "cleveref", "Cref": "cleveref", "crefrange": "cleveref",
    "citet": "natbib", "citep": "natbib", "citealt": "natbib", "citealp": "natbib",
    "citeauthor": "natbib", "citeyear": "natbib",
    "captionsetup": "caption", "subcaption": "subcaption", "subfloat": "subcaption",
    "textcolor": "xcolor", "color": "xcolor", "definecolor": "xcolor",
    "href": "hyperref", "url": "hyperref", "hypersetup": "hyperref",
    "includegraphics": "graphicx", "rotatebox": "graphicx", "scalebox": "graphicx",
    "mathbb": "amssymb", "mathfrak": "amssymb", "checkmark": "amssymb",
    "text": "amsmath", "eqref": "amsmath", "dfrac": "amsmath", "tfrac": "amsmath",
    "operatorname": "amsmath", "boxed": "amsmath", "align": "amsmath",
    "bm": "bm",
    "enquote": "csquotes", "blockquote": "csquotes",
    "setlist": "enumitem", "titleformat": "titlesec", "fancyhead": "fancyhdr",
    "fancyfoot": "fancyhdr", "lstinputlisting": "listings", "lstset": "listings",
    "FloatBarrier": "placeins", "adjustbox": "adjustbox",
    "thead": "makecell", "arrayrulecolor": "colortbl",
}

# A control sequence missing because the author used a package command without
# loading the package is safe to fix only when the provider is unambiguous.
SAFE_PROVIDERS = {
    "toprule": "booktabs", "midrule": "booktabs", "bottomrule": "booktabs",
    "multirow": "multirow", "SI": "siunitx", "si": "siunitx", "qty": "siunitx",
    "cref": "cleveref", "Cref": "cleveref", "citet": "natbib", "citep": "natbib",
    "includegraphics": "graphicx", "mathbb": "amssymb", "eqref": "amsmath",
    "enquote": "csquotes", "FloatBarrier": "placeins",
}

TEMPLATE_CLASSES = {
    "article", "report", "book", "IEEEtran", "acmart", "elsarticle",
    "revtex4-1", "revtex4-2", "aa", "aastex63", "aastex7",
}

GRAPHIC_EXTS = (".pdf", ".png", ".jpg", ".jpeg", ".eps", ".ps")


def _finding(code, severity, rel, line, message, root, fix=None, **extra):
    item = {"code": code, "severity": severity, "rel": rel, "line": line,
            "where": "%s:%s" % (rel, line) if line else rel,
            "message": message, "root": root}
    if fix:
        item["fix"] = fix
    item.update(extra)
    return item


def _exists_graphic(root, rel, name, prefixes=()):
    bases = [name.replace("\\", "/")]
    for prefix in prefixes or ():
        bases.append(prefix.rstrip("/") + "/" + name.replace("\\", "/"))
    for base in bases:
        cand = os.path.join(root, base)
        if os.path.isfile(cand):
            return cand
        if not os.path.splitext(base)[1]:
            for ext in GRAPHIC_EXTS:
                if os.path.isfile(cand + ext):
                    return cand + ext
        # relative to the including file as well
        alt = os.path.join(root, os.path.dirname(rel), base)
        if os.path.isfile(alt):
            return alt
    return None


def run(project, root, engine_hint="pdflatex"):
    """Return (findings, stats)."""
    findings = []
    stats = {"files": len(project.files), "labels": len(project.labels),
             "refs": len(project.refs), "cites": len(project.cites)}

    if project.main is None:
        findings.append(_finding(
            "LF101", "error", ".", 0,
            "no .tex file declares \\documentclass, so there is no document root",
            "no_document_root"))
        return findings, stats

    main_text = project.files.get(project.main) or ""
    clean_main = scanner.strip_comments(main_text)

    if project.documentclass is None:
        findings.append(_finding("LF102", "error", project.main, 0,
                                 "\\documentclass is missing", "no_documentclass"))

    bd = re.search(r"\\begin\s*\{document\}", clean_main)
    if not bd:
        findings.append(_finding("LF103", "error", project.main, 0,
                                 "\\begin{document} is missing", "no_document_body"))
    ed = len(re.findall(r"\\end\s*\{document\}", clean_main))
    if bd and ed == 0:
        findings.append(_finding("LF104", "error", project.main, 0,
                                 "\\end{document} is missing", "unclosed_document_body"))

    # ---- brace balance --------------------------------------------------
    by_file = {}
    for item in project.unclosed_braces:
        by_file.setdefault(item["rel"], []).append(item["line"])
    for rel, lines in sorted(by_file.items()):
        findings.append(_finding(
            "LF201", "error", rel, min(lines),
            "%d unclosed brace(s); the first one opened on line %d and TeX will "
            "either run away or report the error at the end of the file"
            % (len(lines), min(lines)),
            "unclosed_brace",
            fix={"action": "close_braces", "rel": rel, "lines": sorted(lines)}))
    for item in project.extra_braces:
        findings.append(_finding("LF202", "error", item["rel"], item["line"],
                                 "closing brace with no matching opening brace",
                                 "extra_brace"))

    # ---- environments ---------------------------------------------------
    for env in project.envs:
        if not env.get("ok"):
            if env.get("stray_end"):
                findings.append(_finding(
                    "LF204", "error", env["rel"], env.get("end") or 0,
                    "\\end{%s} has no matching \\begin" % env["name"],
                    "stray_environment_end"))
                continue
            if env.get("begin") is None:
                continue
            detail = ""
            if env.get("closed_by"):
                detail = "; it is closed by \\end{%s} on line %s" % (
                    env["closed_by"], env.get("end"))
            findings.append(_finding(
                "LF203", "error", env["rel"], env.get("begin") or 0,
                "environment {%s} opened on line %s is never closed%s"
                % (env["name"], env.get("begin"), detail),
                "unclosed_environment"))

    # ---- text-mode scripts ---------------------------------------------
    for item in project.text_mode_scripts:
        findings.append(_finding(
            "LF205", "error", item["rel"], item["line"],
            "'%s' outside math mode (column %d): TeX will report 'Missing $ inserted'"
            % (item["ch"], item["col"]),
            "text_mode_script",
            fix={"action": "wrap_math", "rel": item["rel"], "line": item["line"],
                 "col": item["col"]}))

    # ---- tables ---------------------------------------------------------
    for tab in project.tabulars:
        if not tab["expected"]:
            continue
        for row in tab["rows"]:
            if row["cells"] != tab["expected"]:
                findings.append(_finding(
                    "LF206", "error", tab["rel"], tab["line"],
                    "table row has %d cells but the preamble declares %d (%s): %s"
                    % (row["cells"], tab["expected"], tab["spec"], row["text"]),
                    "column_mismatch"))
                break

    # ---- graphics and includes -----------------------------------------
    for g in project.graphics:
        if not _exists_graphic(root, g["rel"], g["name"], project.graphicspath):
            findings.append(_finding(
                "LF207", "error", g["rel"], g["line"],
                "figure file not found: %s" % g["name"], "missing_graphic",
                fix={"action": "placeholder_graphic", "rel": g["rel"],
                     "line": g["line"], "name": g["name"]}))
    for inc in project.inputs:
        target = inc["target"]
        if not target.lower().endswith(".tex"):
            target += ".tex"
        cands = [target, os.path.join(os.path.dirname(inc["rel"]), target)]
        if not any(os.path.isfile(os.path.join(root, c)) for c in cands):
            findings.append(_finding(
                "LF208", "error", inc["rel"], inc["line"],
                "\\%s target not found: %s" % (inc["kind"], inc["target"]),
                "missing_input"))

    # ---- references and citations --------------------------------------
    for name, places in sorted(project.labels.items()):
        if name and len(places) > 1:
            findings.append(_finding(
                "LF209", "warn", places[0][0], places[0][1],
                "label %r is defined %d times (%s); \\ref will resolve to the last one"
                % (name, len(places),
                   ", ".join("%s:%d" % p for p in places)),
                "duplicate_label"))
    known = set(project.labels)
    for ref in project.refs:
        if ref["name"] and ref["name"] not in known:
            findings.append(_finding(
                "LF210", "error", ref["rel"], ref["line"],
                "\\%s{%s} has no matching \\label" % (ref["kind"], ref["name"]),
                "undefined_reference"))

    bib_keys = _read_bib_keys(root, project.bib_files)
    if project.cites and not project.bib_files:
        findings.append(_finding(
            "LF217", "warn", project.main, 0,
            "%d citation(s) but no .bib file is referenced" % len(project.cites),
            "no_bibliography"))
    for cite in project.cites:
        if bib_keys and cite["name"] not in bib_keys:
            findings.append(_finding(
                "LF211", "error", cite["rel"], cite["line"],
                "citation key %r is not in %s" % (cite["name"], ", ".join(project.bib_files)),
                "missing_bib_entry"))

    # ---- packages -------------------------------------------------------
    loaded = [p["name"] for p in project.packages]
    seen = set()
    for name in loaded:
        if name in seen:
            findings.append(_finding("LF213", "warn", project.main, 0,
                                     "package %s is loaded more than once" % name,
                                     "duplicate_package"))
        seen.add(name)
    for cmd, provider in sorted(COMMAND_PROVIDER.items()):
        if project.commands.get(cmd) and provider not in loaded:
            if provider in ("amsmath", "amssymb", "graphicx", "hyperref") and cmd in (
                    "text", "mathbb", "includegraphics", "url", "href"):
                # \text/\mathbb are also defined by amsmath's siblings; only
                # report when neither provider is loaded.
                if provider in loaded:
                    continue
            severity = "error" if cmd in ("toprule", "midrule", "bottomrule", "includegraphics",
                                          "SI", "cref", "citet", "citep", "multicolumn") else "warn"
            fix = None
            if cmd in SAFE_PROVIDERS and provider not in loaded:
                fix = {"action": "add_package", "package": provider, "cmd": cmd}
            findings.append(_finding(
                "LF219", severity, project.main, 0,
                "\\%s is used %d time(s) but package %s is not loaded"
                % (cmd, project.commands[cmd], provider),
                "missing_package_for_command", fix=fix))

    # ---- template required fields --------------------------------------
    cls = (project.documentclass or {}).get("name", "")
    if cls in TEMPLATE_CLASSES and re.search(r"\\maketitle\b", clean_main):
        if not re.search(r"\\title\s*[\[{]", clean_main):
            findings.append(_finding("LF215", "error", project.main, 0,
                                     "\\maketitle is used but \\title is never set",
                                     "missing_template_field",
                                     fix={"action": "template_field", "field": "title"}))
        if not re.search(r"\\author\s*[\[{]", clean_main):
            findings.append(_finding("LF215", "error", project.main, 0,
                                     "\\maketitle is used but \\author is never set",
                                     "missing_template_field",
                                     fix={"action": "template_field", "field": "author"}))

    # ---- non-ASCII ------------------------------------------------------
    loaded_set = set(p.lower() for p in loaded)
    unicode_capable = bool(loaded_set & {"ctex", "xecjk", "fontspec", "unicode-math",
                                         "polyglossia", "luatexja", "luaotfload"})
    chars = {}
    for item in project.nonascii:
        if item["cjk"]:
            chars.setdefault(item["ch"], item)
    for ch, item in sorted(chars.items(), key=lambda kv: kv[1]["line"]):
        findings.append(_finding(
            "LF212", "warn" if unicode_capable else "error", item["rel"], item["line"],
            "character %r (U+%04X) %s" % (
                ch, ord(ch),
                "is typeset through a Unicode package; confirm the engine is XeLaTeX/LuaLaTeX"
                if unicode_capable else
                "cannot be typeset by pdfLaTeX; use XeLaTeX + ctex/fontspec or replace it"),
            "unicode_needs_unicode_engine" if not unicode_capable else "unicode_engine_expected"))
    latin = {}
    for item in project.nonascii:
        if not item["cjk"] and item["ch"] not in scanner.TEX_ESCAPE:
            latin.setdefault(item["ch"], item)
    for ch, item in sorted(latin.items(), key=lambda kv: kv[1]["line"])[:10]:
        findings.append(_finding(
            "LF220", "warn", item["rel"], item["line"],
            "non-ASCII character %r (U+%04X) relies on UTF-8 support; verify the log has no "
            "'Unicode character' error" % (ch, ord(ch)),
            "nonascii_character"))

    # ---- caption presence ----------------------------------------------
    for env in ("figure", "table"):
        for m in re.finditer(r"\\begin\{%s\*?\}(.*?)\\end\{%s\*?\}" % (env, env),
                             clean_main, re.S):
            if "\\caption" not in m.group(1):
                line = scanner.line_of(clean_main, m.start())
                findings.append(_finding("LF214", "warn", project.main, line,
                                         "%s environment has no \\caption" % env,
                                         "missing_caption"))

    stats["findings"] = len(findings)
    stats["errors"] = len([f for f in findings if f["severity"] == "error"])
    return findings, stats


def _read_bib_keys(root, bib_files):
    keys = set()
    for rel in bib_files:
        text = scanner.read_text(os.path.join(root, rel)) or ""
        for m in re.finditer(r"@\w+\s*\{\s*([^,\s]+)\s*,", text):
            keys.add(m.group(1))
    return keys


def group_by_root(findings):
    """Collapse findings into root causes, keeping the earliest location."""
    groups = {}
    for f in findings:
        key = (f["code"], f["root"])
        if key not in groups:
            groups[key] = {"code": f["code"], "root": f["root"],
                           "severity": f["severity"], "count": 0,
                           "first": f, "items": []}
        groups[key]["count"] += 1
        groups[key]["items"].append(f)
    out = list(groups.values())
    order = {"error": 0, "warn": 1}
    out.sort(key=lambda g: (order.get(g["severity"], 2), g["first"]["rel"],
                            g["first"]["line"] or 0))
    return out

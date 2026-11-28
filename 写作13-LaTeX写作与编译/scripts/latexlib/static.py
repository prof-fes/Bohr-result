"""Static preflight: everything that can be proved wrong without TeX running.

The rule codes (LF2xx) are stable and documented in reference/ERRORS.md.  A
finding is a fact plus an explanation plus (optionally) a fix plan:

    {id, severity, category, file, line, message, evidence, root_cause,
     confidence, fix}

``confidence`` decides what the repair loop may touch on its own.  Structural
facts (a brace that is never closed, a label used twice) are ``high``; guesses
about undefined macros are ``medium`` and never rewritten without a provider
package being available.
"""

from __future__ import annotations

import os
import re

from . import catalog, texscan


def _fx(path, line, severity, category, code, message, evidence="", root_cause="",
        confidence="high", fix=None):
    return {
        "id": code, "severity": severity, "category": category,
        "file": path, "line": int(line or 0), "message": message,
        "evidence": evidence, "root_cause": root_cause or message,
        "confidence": confidence, "fix": fix,
    }


def chars_outside_math(tf):
    """Yield (lineno, col, char) for characters outside math and comments.

    Mirrors TexFile._scan_depth_and_math so ``_``/``^`` findings point at the
    real column rather than at the whole line.
    """
    in_math = False
    disp = False
    math_env = None
    env_stack = []
    for idx, code in enumerate(tf.code):
        lineno = idx + 1
        if lineno in tf.verbatim_lines:
            continue
        m = re.search(r"\\begin\{(%s)\}" % "|".join(re.escape(e) for e in texscan.MATH_ENVS), code)
        if m:
            math_env = m.group(1)
            env_stack.append(m.group(1))
        m2 = re.search(r"\\end\{(%s)\}" % "|".join(re.escape(e) for e in texscan.MATH_ENVS), code)
        if m2 and env_stack:
            env_stack.pop()
            math_env = env_stack[-1] if env_stack else None
        j, n = 0, len(code)
        while j < n:
            ch = code[j]
            if ch == "\\":
                two = code[j:j + 2]
                if two in ("\\[", "\\("):
                    in_math = True
                elif two in ("\\]", "\\)"):
                    in_math = False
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
                j += 1
                continue
            if not (in_math or disp or math_env):
                yield lineno, j, ch
            j += 1


def env_open_lines(tf, names):
    """Line numbers where one of ``names`` is open (begin..end inclusive)."""
    out = set()
    depth = {}
    for idx, code in enumerate(tf.code):
        lineno = idx + 1
        if lineno in tf.verbatim_lines:
            continue
        for m in re.finditer(r"\\begin\{(%s)\}" % "|".join(re.escape(n) for n in names), code):
            depth[m.group(1)] = depth.get(m.group(1), 0) + 1
        if depth:
            out.add(lineno)
        for m in re.finditer(r"\\end\{(%s)\}" % "|".join(re.escape(n) for n in names), code):
            depth[m.group(1)] = max(0, depth.get(m.group(1), 0) - 1)
            if depth.get(m.group(1)) == 0:
                depth.pop(m.group(1), None)
    return out


def run_static(project, facts, rel_base):
    """Return (findings, stats)."""
    findings = []
    loaded = {p["name"] for p in facts["packages"]}
    user_macros = set(facts["macros"])
    known = set(catalog.CORE_MACROS) | user_macros
    for pkg in loaded:
        known |= catalog.PACKAGE_MACROS.get(pkg, set())

    doc_begin_files = []
    for path in project.tex_order:
        tf = project.files.get(path)
        if tf is None:
            continue
        rel = _rel(path, rel_base)
        code_text = tf.full_text()

        # -- LF201 brace balance -------------------------------------------
        bal = tf.brace_balance()
        if bal != 0:
            line = tf.last_unclosed() if bal > 0 else tf.first_negative()
            findings.append(_fx(
                rel, line, "error", "brace", "LF201",
                "花括号不配平：文件结束时深度为 %+d" % bal,
                tf.quote(line),
                "第 %d 行附近有一个 %s 花括号没有闭合" % (
                    line, "左" if bal > 0 else "右"),
                "high",
                {"action": "balance_braces", "delta": bal, "line": line}))

        # -- LF202 document structure --------------------------------------
        has_begin = "\\begin{document}" in code_text
        has_end = "\\end{document}" in code_text
        if has_begin:
            doc_begin_files.append(path)
        if not has_begin:
            findings.append(_fx(
                rel, 1, "error", "structure", "LF202",
                "缺少 \\begin{document}", "", "文档没有正文起点", "high",
                {"action": "insert_begin_document"}))
        if has_begin and not has_end:
            findings.append(_fx(
                rel, len(tf.lines), "error", "structure", "LF202",
                "缺少 \\end{document}", tf.quote(len(tf.lines)),
                "正文没有结束标记，TeX 会读到文件尾", "high",
                {"action": "append_end_document"}))

        # -- LF203 environments --------------------------------------------
        for err in facts["env_errors"]:
            if err["file"] != path:
                continue
            if err["kind"] == "unclosed":
                msg = "环境 %s 在第 %d 行打开，却先遇到 \\end{%s}" % (
                    err["name"], err["line"], err["other"])
            elif err["kind"] == "unclosed_at_eof":
                msg = "环境 %s 在第 %d 行打开后没有闭合" % (err["name"], err["line"])
            else:
                msg = "\\end{%s} 没有对应的 \\begin" % err["name"]
            findings.append(_fx(rel, err["line"], "error", "env", "LF203", msg,
                                tf.quote(err["line"]), msg, "high", None))

        # -- LF204 math delimiter balance ----------------------------------
        dollar = _count_dollars(tf)
        if dollar % 2:
            line = _last_dollar_line(tf)
            findings.append(_fx(rel, line, "error", "math", "LF204",
                                "数学定界符 $ 个数为奇数（%d）" % dollar,
                                tf.quote(line), "$ 未成对，TeX 会把后文当数学读",
                                "high", None))

        # -- LF205 _ / ^ outside math --------------------------------------
        bad = []
        for lineno, col, ch in chars_outside_math(tf):
            if ch in "_^":
                bad.append((lineno, col, ch))
        for lineno, col, ch in bad[:6]:
            findings.append(_fx(
                rel, lineno, "error", "math", "LF205",
                "文本模式出现 %s（第 %d 列）" % (ch, col + 1),
                tf.quote(lineno),
                "下标/上标只能出现在数学模式里", "high", None))

        # -- LF206 & outside tabular ---------------------------------------
        tab_lines = env_open_lines(tf, texscan.TABULAR_ENVS + tuple(texscan.MATH_ENVS) + ("matrix",))
        stray = []
        for lineno, col, ch in chars_outside_math(tf):
            if ch == "&" and lineno not in tab_lines:
                stray.append((lineno, col))
        for lineno, col in stray[:6]:
            findings.append(_fx(
                rel, lineno, "error", "tabular", "LF206",
                "表格对齐符 & 出现在 tabular/align 之外（第 %d 列）" % (col + 1),
                tf.quote(lineno), "& 只在表格与对齐环境里有意义", "high", None))

        # -- LF207 undefined control sequences (prediction) -----------------
        unknown = {}
        for m in re.finditer(r"\\([A-Za-z@]+)", tf.full_text()):
            name = m.group(1)
            if name in known:
                continue
            lineno = tf.full_text().count("\n", 0, m.start()) + 1
            if lineno in tf.verbatim_lines:
                continue
            # a command being defined right here is not a use
            head = tf.lines[lineno - 1][:80] if lineno - 1 < len(tf.lines) else ""
            if re.search(r"\\(?:newcommand|renewcommand|providecommand|def|DeclareMathOperator)\b", head):
                continue
            unknown.setdefault(name, lineno)
        for name, lineno in sorted(unknown.items(), key=lambda kv: kv[1]):
            provider = catalog.macro_provider(name)
            findings.append(_fx(
                rel, lineno, "warning", "undefined_cs", "LF207",
                "命令 \\%s 既不在内置命令表，也不在已加载宏包/本工程定义中" % name,
                tf.quote(lineno),
                ("疑似由 %s 提供但该宏包未加载" % provider) if provider
                else "可能是拼写错误，或在未包含的文件里定义",
                "medium",
                {"action": "add_package", "package": provider} if provider else None))

        # -- LF208 usepackage after begin{document} -------------------------
        if has_begin:
            begin_at = code_text.find("\\begin{document}")
            for pkg in facts["packages"]:
                if pkg["file"] != path:
                    continue
                m = re.search(re.escape(pkg["raw"]), code_text)
                if m and m.start() > begin_at:
                    findings.append(_fx(
                        rel, pkg["line"], "error", "structure", "LF208",
                        "\\usepackage{%s} 出现在 \\begin{document} 之后" % pkg["name"],
                        tf.quote(pkg["line"]),
                        "宏包必须在导言区加载", "high",
                        {"action": "move_to_preamble", "package": pkg["name"],
                         "options": pkg["options"]}))

    # -- project-level rules ------------------------------------------------
    findings.extend(_label_rules(facts, rel_base))
    findings.extend(_ref_rules(facts, rel_base))
    findings.extend(_graphics_rules(facts, project, rel_base))
    findings.extend(_include_rules(facts, project, rel_base))
    findings.extend(_tabular_rules(facts, project, rel_base))
    findings.extend(_template_rules(facts, project, rel_base))
    findings.extend(_order_rules(facts, rel_base))
    findings.extend(_unicode_rules(project, facts, rel_base))
    findings.extend(_float_rules(facts, project, rel_base))

    findings.sort(key=lambda f: (f["file"], f["line"], f["id"]))
    stats = {
        "files_scanned": len(project.files),
        "macros_known": len(known),
        "findings": len(findings),
        "errors": sum(1 for f in findings if f["severity"] == "error"),
    }
    return findings, stats


def _rel(path, base):
    try:
        return os.path.relpath(path, base).replace("\\", "/")
    except ValueError:
        return path.replace("\\", "/")


def _count_dollars(tf):
    n = 0
    for code in tf.code:
        for i, ch in enumerate(code):
            if ch == "%" and not texscan._escaped(code, i):
                break
            if ch == "$" and not texscan._escaped(code, i):
                n += 1
    return n


def _last_dollar_line(tf):
    last = 0
    for idx, code in enumerate(tf.code):
        for i, ch in enumerate(code):
            if ch == "%" and not texscan._escaped(code, i):
                break
            if ch == "$" and not texscan._escaped(code, i):
                last = idx + 1
    return last


def _label_rules(facts, rel_base):
    out = []
    seen = {}
    for lab in facts["labels"]:
        key = lab["key"]
        if key in seen:
            out.append(_fx(_rel(lab["file"], rel_base), lab["line"], "error", "label",
                           "LF209", "\\label{%s} 重复定义（另一处在第 %d 行）" % (key, seen[key]),
                           "", "重复标签会让所有 \\ref 指向最后一次定义", "high", None))
        else:
            seen[key] = lab["line"]
    return out


def _ref_rules(facts, rel_base):
    out = []
    keys = {lab["key"] for lab in facts["labels"]}
    missing = {}
    for ref in facts["refs"]:
        if ref["key"] not in keys:
            missing.setdefault(ref["key"], ref)
    for key, ref in sorted(missing.items(), key=lambda kv: kv[1]["line"]):
        out.append(_fx(_rel(ref["file"], rel_base), ref["line"], "warning", "reference",
                       "LF210", "\\ref{%s} 指向不存在的标签" % key, "",
                       "未定义的交叉引用；多遍编译后仍是 ??", "high",
                       {"action": "report_only", "key": key}))
    return out


def _graphics_rules(facts, project, rel_base):
    out = []
    root = project.root
    for g in facts["graphics"]:
        target = g["target"]
        if re.search(r"#\d|\{", target):
            continue
        cands = [target]
        for ext in (".pdf", ".png", ".jpg", ".jpeg", ".eps"):
            cands.append(target + ext)
        hit = False
        for c in cands:
            p = c if os.path.isabs(c) else os.path.join(root, c)
            if os.path.exists(p):
                hit = True
                break
        if not hit:
            out.append(_fx(_rel(g["file"], rel_base), g["line"], "error", "graphics",
                           "LF212", "\\includegraphics{%s} 的图片不存在" % target, "",
                           "图片文件缺失，编译会在该行中断", "high",
                           {"action": "placeholder_graphic", "target": target}))
    return out


def _include_rules(facts, project, rel_base):
    out = []
    root = project.root
    for inc in facts["includes"]:
        t = inc["target"]
        p = t if os.path.isabs(t) else os.path.join(root, t)
        if not (os.path.exists(p) or os.path.exists(p + ".tex")):
            out.append(_fx(_rel(inc["file"], rel_base), inc["line"], "error", "include",
                           "LF213", "%s{%s} 的文件不存在" % (inc["cmd"], t), "",
                           "子文件缺失；编译时报 File not found", "high",
                           {"action": "report_only", "target": t}))
    return out


def _tabular_rules(facts, project, rel_base):
    out = []
    for tab in facts["tabulars"]:
        cols = len(tab["cols"])
        if cols == 0:
            continue
        for row in tab["rows"]:
            cells = row["amp"] + 1
            if cells > cols:
                out.append(_fx(
                    _rel(tab["file"], rel_base), row["line"], "error", "tabular",
                    "LF214",
                    "表格第 %d 行有 %d 个单元格，列格式只声明了 %d 列" % (
                        row["line"], cells, cols),
                    row["text"],
                    "多余的对齐符会被改成 \\cr，整行错位", "high",
                    {"action": "report_only", "cols": cols, "cells": cells}))
    return out


# Classes whose style file really does demand a full title block, versus the
# generic classes where a fragment appendix legitimately has no \title at all.
STRICT_CLASSES = {
    "revtex4-2", "revtex4-1", "elsarticle", "acmart", "IEEEtran", "aaai22",
    "neurips_2023", "cvpr",
}


def effective_requirements(docclass, blob):
    """Required template fields that actually apply to this document.

    A document that never calls \\maketitle and has no \\title is a fragment or an
    appendix; demanding \\author there makes the skill edit documents nobody asked
    it to edit.  Journal templates are strict regardless.
    """
    rules = catalog.TEMPLATE_RULES.get(docclass)
    if rules is None:
        for key in catalog.TEMPLATE_RULES:
            if docclass.startswith(key):
                rules = catalog.TEMPLATE_RULES[key]
                break
    if not rules:
        return [], False
    strict = docclass in STRICT_CLASSES
    has_maketitle = "\\maketitle" in blob or "\\maketitle" in blob.replace(" ", "")
    has_title = bool(re.search(r"\\title\b", blob))
    if not strict and not has_maketitle and not has_title:
        return [], False
    required = [f for f in rules.get("required", [])
                if not re.search(r"\\%s\b" % re.escape(f), blob)
                and not re.search(r"\\begin\{%s\}" % re.escape(f), blob)]
    return required, has_maketitle


def _template_rules(facts, project, rel_base):
    out = []
    docclass = facts["documentclass"]
    if not docclass:
        return out
    blob = ""
    for path in project.tex_order:
        tf = project.files.get(path)
        if tf:
            blob += tf.full_text() + "\n"
    main = project.files.get(project.main)
    rel = _rel(project.main, rel_base) if project.main else "main.tex"
    missing, has_maketitle = effective_requirements(docclass, blob)
    for field in missing:
        out.append(_fx(rel, 1, "warning", "template", "LF215",
                       "模板 %s 的必填项 \\%s 缺失" % (docclass, field), "",
                       "模板要求该字段，缺失会被版式检查或审稿人指出", "high",
                       {"action": "add_template_field", "field": field,
                        "docclass": docclass}))
    if re.search(r"\\title\b", blob) and not has_maketitle:
        out.append(_fx(rel, 1, "note", "template", "LF215",
                       "有 \\title/\\author 但没有 \\maketitle，标题不会出现在 PDF 里", "",
                       "模板期望正文开头调用 \\maketitle", "high",
                       {"action": "insert_maketitle"}))
    return out


def _order_rules(facts, rel_base):
    out = []
    order = [p["name"] for p in facts["packages"]]
    pos = {}
    for i, name in enumerate(order):
        pos.setdefault(name, i)
    for pkg, after in catalog.LOAD_ORDER_AFTER.items():
        if pkg not in pos:
            continue
        for other in after:
            if other in pos and pos[other] < pos[pkg]:
                out.append(_fx(_rel(facts["packages"][pos[pkg]]["file"], rel_base),
                               facts["packages"][pos[pkg]]["line"], "warning",
                               "preamble", "LF216",
                               "%s 应在 %s 之前加载" % (other, pkg), "",
                               "宏包加载顺序错误会导致选项/命令被覆盖", "medium",
                               {"action": "reorder_packages", "before": other,
                                "after": pkg}))
    for pkg, before in catalog.LOAD_ORDER_BEFORE.items():
        if pkg not in pos:
            continue
        for other in before:
            if other in pos and pos[other] > pos[pkg]:
                out.append(_fx(_rel(facts["packages"][pos[pkg]]["file"], rel_base),
                               facts["packages"][pos[pkg]]["line"], "warning",
                               "preamble", "LF216",
                               "%s 应在 %s 之后加载" % (pkg, other), "",
                               "宏包加载顺序错误会让先加载的一方失效", "medium",
                               {"action": "reorder_packages", "before": pkg,
                                "after": other}))
    # duplicate package loads
    seen = {}
    for p in facts["packages"]:
        key = (p["name"], tuple(p["options"]))
        if p["name"] in seen and seen[p["name"]] != tuple(p["options"]):
            out.append(_fx(_rel(p["file"], rel_base), p["line"], "warning", "preamble",
                           "LF217", "宏包 %s 被用不同选项重复加载" % p["name"], "",
                           "选项冲突时后一次加载会被拒（Option clash）", "high",
                           {"action": "merge_options", "package": p["name"],
                            "options": p["options"]}))
        seen.setdefault(p["name"], tuple(p["options"]))
    return out


def _unicode_rules(project, facts, rel_base):
    """Non-ASCII is only a problem for engines that cannot typeset it.

    CJK text under a Unicode engine is the normal case, so reporting it would be
    noise; the rule fires for Latin-1/Greek symbols that pdfLaTeX lacks, and for
    any non-ASCII when the project has no Unicode-aware package loaded.
    """
    out = []
    pkgs = {p["name"] for p in facts["packages"]}
    unicode_engine = bool(pkgs & {"fontspec", "unicode-math", "xeCJK", "ctex",
                                  "polyglossia", "luaotfload"})
    for path in project.tex_order:
        tf = project.files.get(path)
        if tf is None:
            continue
        hits = []
        for idx, line in enumerate(tf.lines):
            if idx + 1 in tf.verbatim_lines:
                continue
            for ch in texscan.strip_comment(line):
                if ord(ch) <= 127:
                    continue
                cjk = 0x3400 <= ord(ch) <= 0x9FFF or 0xF900 <= ord(ch) <= 0xFAFF
                if cjk and unicode_engine:
                    continue
                if cjk and not unicode_engine:
                    hits.append((idx + 1, ch, "CJK 文本需要 xelatex/lualatex + ctex/xeCJK"))
                    break
                if ch in catalog.UNICODE_MAP or not cjk:
                    hits.append((idx + 1, ch, None))
                    break
        for lineno, ch, note in hits[:5]:
            out.append(_fx(_rel(path, rel_base), lineno, "warning", "unicode", "LF218",
                           "源文件含非 ASCII 字符 %r（U+%04X）" % (ch, ord(ch)),
                           tf.quote(lineno),
                           note or "pdfLaTeX 在缺少 inputenc/fontenc 或该字形时无法排版",
                           "medium",
                           {"action": "map_unicode", "char": ch}))
    return out


def _float_rules(facts, project, rel_base):
    out = []
    for path in project.tex_order:
        tf = project.files.get(path)
        if tf is None:
            continue
        text = tf.full_text()
        for m in re.finditer(r"\\begin\{(figure|table)\*?\}", text):
            lineno = text.count("\n", 0, m.start()) + 1
            end = text.find("\\end{%s" % m.group(0)[7:], m.start())
            body = text[m.end(): end if end > 0 else m.end() + 400]
            if "\\caption" not in body:
                out.append(_fx(_rel(path, rel_base), lineno, "note", "float", "LF219",
                               "%s 环境没有 \\caption" % m.group(1), tf.quote(lineno),
                               "没有标题的浮动体不会进入图表目录，也不可被引用",
                               "high", {"action": "report_only"}))
    return out

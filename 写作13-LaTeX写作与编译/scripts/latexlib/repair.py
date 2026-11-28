"""Repair plans and patch application.

Every change is a *record*: what was wrong, what was changed, where, and how
confident the diagnosis was.  The pipeline re-reads the patched file from disk
after applying a batch, so a patch that silently failed to apply is detected
instead of being reported as a success.

Policies that keep this honest:

* Only ``high`` confidence structural facts are patched before the first
  compile.  Guesses about undefined macros wait for TeX to confirm them.
* A patch never invents content.  Missing template fields become empty
  placeholders **plus** a gap, never a fabricated author name.
* Repairing braces is capped: closing a file whose imbalance is huge hides the
  real error, so it is reported instead.
"""

from __future__ import annotations

import os
import re

from . import catalog, texscan, textutil

MAX_BRACE_PATCH = 40


def _record(action, file, line, before, after, confidence, reason, patch_kind):
    return {
        "action": action, "file": file, "line": int(line or 0),
        "before": before, "after": after, "confidence": confidence,
        "reason": reason, "kind": patch_kind, "applied": True,
    }


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------

def plan_from_static(findings, facts, engine_name=None):
    """Fixes that are safe to apply before TeX runs."""
    plans = []
    loaded = {p["name"] for p in facts["packages"]}
    is_pdftex = (engine_name or "pdflatex") in ("pdflatex", "latexmk")
    for f in findings:
        fix = f.get("fix") or {}
        action = fix.get("action")
        if not action:
            continue
        if action == "add_package":
            pkg = fix.get("package")
            if pkg and pkg not in loaded:
                plans.append({"action": "add_package", "package": pkg,
                              "file": f["file"], "line": f["line"],
                              "confidence": f["confidence"],
                              "reason": f["message"]})
        elif action == "balance_braces" and f["confidence"] == "high":
            if abs(fix.get("delta", 0)) <= MAX_BRACE_PATCH:
                plans.append({"action": "balance_braces", "delta": fix["delta"],
                              "file": f["file"], "line": f["line"],
                              "confidence": "high", "reason": f["message"]})
        elif action == "append_end_document":
            plans.append({"action": "append_end_document", "file": f["file"],
                          "line": f["line"], "confidence": "high",
                          "reason": f["message"]})
        elif action == "move_to_preamble":
            plans.append({"action": "move_to_preamble", "package": fix.get("package"),
                          "options": fix.get("options") or [], "file": f["file"],
                          "line": f["line"], "confidence": "high",
                          "reason": f["message"]})
        elif action == "map_unicode" and is_pdftex:
            ch = fix.get("char")
            if ch and ch in catalog.UNICODE_MAP:
                plans.append({"action": "map_unicode", "char": ch, "file": f["file"],
                              "line": f["line"], "confidence": "medium",
                              "reason": "非 ASCII 字符在 pdfLaTeX 下无字形"})
        elif action == "merge_options":
            plans.append({"action": "merge_options", "package": fix.get("package"),
                          "file": f["file"], "line": f["line"],
                          "confidence": "medium", "reason": f["message"]})
        elif action == "placeholder_graphic":
            plans.append({"action": "placeholder_graphic", "target": fix.get("target"),
                          "file": f["file"], "line": f["line"],
                          "confidence": "high", "reason": f["message"]})
        elif action == "add_template_field":
            plans.append({"action": "add_template_field",
                          "field": fix.get("field"), "file": f["file"],
                          "line": f["line"], "confidence": "high",
                          "reason": f["message"]})
        elif action == "insert_maketitle":
            plans.append({"action": "insert_maketitle", "file": f["file"],
                          "line": f["line"], "confidence": "medium",
                          "reason": f["message"]})
    return _dedupe(plans)


def plan_from_errors(parsed, facts, toolchain, engine_name=None):
    """Fixes derived from the real TeX log."""
    plans = []
    loaded = {p["name"] for p in facts["packages"]}
    for err in parsed.get("errors", []):
        cat = err["category"]
        msg = err["message"]
        if cat == "missing_package":
            m = re.search(r"File `([^']+\.sty)'", msg)
            if m:
                # "declared but the file is missing" is exactly the template case:
                # the .sty may sit deeper in the project, or need a substitute.
                pkg = os.path.splitext(m.group(1))[0]
                plans.append({"action": "locate_package", "package": pkg,
                              "file": err["file"], "line": err["line"],
                              "confidence": "high",
                              "reason": "TeX 报缺宏包 %s.sty" % pkg})
        elif cat == "missing_class":
            m = re.search(r"File `([^']+\.cls)'", msg)
            if m:
                plans.append({"action": "locate_package", "package": os.path.splitext(m.group(1))[0],
                              "kind": "cls", "missing": m.group(1),
                              "file": err["file"], "line": err["line"],
                              "confidence": "high",
                              "reason": "文档类 %s 缺失" % m.group(1)})
        elif cat == "undefined_cs":
            name = _undefined_name(parsed, err)
            if name:
                provider = catalog.macro_provider(name)
                if provider and provider not in loaded:
                    plans.append({"action": "add_package", "package": provider,
                                  "file": err["file"], "line": err["line"],
                                  "confidence": "high",
                                  "reason": "\\%s 由 %s 提供" % (name, provider)})
                elif name in _MACRO_ALIASES:
                    plans.append({"action": "provide_macro", "name": name,
                                  "file": err["file"], "line": err["line"],
                                  "confidence": "medium",
                                  "reason": "\\%s 未定义，使用等价定义" % name})
        elif cat == "env":
            m = re.search(r"Environment (\S+) undefined", msg)
            if m:
                env = m.group(1)
                provider = catalog.env_provider(env)
                if provider and provider not in loaded:
                    plans.append({"action": "add_package", "package": provider,
                                  "file": err["file"], "line": err["line"],
                                  "confidence": "high",
                                  "reason": "环境 %s 由 %s 提供" % (env, provider)})
        elif cat == "package_option":
            m = re.search(r"Unknown option(?:s)? `([^']*)'", msg)
            if m:
                for opt in [o.strip() for o in m.group(1).split(",")]:
                    if opt:
                        plans.append({"action": "drop_option", "option": opt,
                                      "file": err["file"], "line": err["line"],
                                      "confidence": "high",
                                      "reason": "未知选项 " + opt})
            m2 = re.search(r"Option clash for package (\S+)", msg)
            if m2:
                plans.append({"action": "merge_options", "package": m2.group(1),
                              "file": err["file"], "line": err["line"],
                              "confidence": "high", "reason": msg})
        elif cat == "float":
            plans.append({"action": "add_package", "package": "float",
                          "file": err["file"], "line": err["line"],
                          "confidence": "high", "reason": msg})
        elif cat == "unicode":
            plans.append({"action": "map_unicode_all", "file": err["file"],
                          "line": err["line"], "confidence": "high",
                          "reason": "pdfLaTeX 无法排版该字符"})
        elif cat == "missing_file":
            m = re.search(r"File `([^']+)'", msg)
            if m:
                target = m.group(1)
                if os.path.splitext(target)[1].lower() in (".pdf", ".png", ".jpg", ".jpeg", ".eps"):
                    plans.append({"action": "placeholder_graphic", "target": target,
                                  "file": err["file"], "line": err["line"],
                                  "confidence": "high", "reason": msg})
        elif cat == "brace":
            plans.append({"action": "brace_hint", "file": err["file"],
                          "line": err["line"], "confidence": "low",
                          "reason": msg})
        elif cat == "tabar":
            pass
    # warnings worth acting on
    for w in parsed.get("warnings", []):
        if w.get("kind") == "duplicate_label":
            plans.append({"action": "rename_duplicate_label", "key": w.get("key"),
                          "file": w.get("file"), "line": 0, "confidence": "low",
                          "reason": "标签重复"})
    return _dedupe(plans)


_MACRO_ALIASES = {
    "R": r"\providecommand{\R}{\mathbb{R}}",
    "N": r"\providecommand{\N}{\mathbb{N}}",
    "Z": r"\providecommand{\Z}{\mathbb{Z}}",
    "Q": r"\providecommand{\Q}{\mathbb{Q}}",
    "C": r"\providecommand{\C}{\mathbb{C}}",
    "eps": r"\providecommand{\eps}{\varepsilon}",
    "argmax": r"\providecommand{\argmax}{\operatorname*{arg\,max}}",
    "argmin": r"\providecommand{\argmin}{\operatorname*{arg\,min}}",
    "bm": r"\providecommand{\bm}[1]{\boldsymbol{#1}}",
    "keywords": r"\providecommand{\keywords}[1]{\par\noindent\textbf{Keywords:} #1}",
}


def _undefined_name(parsed, err):
    text = parsed.get("text") or ""
    idx = text.find(err["message"])
    if idx < 0:
        return None
    tail = text[idx: idx + 400]
    m = re.search(r"Undefined control sequence\.\s*\n?\s*l\.\d+\s+(\\[A-Za-z@]+)", tail)
    if m:
        return m.group(1)[1:]
    m = re.search(r"Undefined control sequence\.\s*\n?\s*(\\[A-Za-z@]+)", tail)
    return m.group(1)[1:] if m else None


def _dedupe(plans):
    seen = set()
    out = []
    for p in plans:
        key = (p.get("action"), p.get("package") or p.get("option") or
               p.get("name") or p.get("target") or p.get("char") or
               p.get("field") or p.get("delta"))
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------

def apply_plans(build_dir, main_path, plans, rel_base):
    """Apply the plans to the build copy; return the change records."""
    records = []
    for plan in plans:
        try:
            rec = _apply_one(build_dir, main_path, plan, rel_base)
        except Exception as exc:  # a failed patch must not stop the others
            rec = {"action": plan.get("action"), "file": plan.get("file"),
                   "line": plan.get("line", 0), "applied": False,
                   "error": "%s: %s" % (type(exc).__name__, exc),
                   "reason": plan.get("reason", ""), "confidence": plan.get("confidence")}
        if rec:
            records.append(rec)
    return records


def _path_of(build_dir, main_path, plan, rel_base):
    f = plan.get("file")
    if not f:
        return main_path
    cand = os.path.join(build_dir, f)
    if os.path.isfile(cand):
        return cand
    base = os.path.basename(f)
    for dirpath, _dirs, files in os.walk(build_dir):
        if base in files:
            return os.path.join(dirpath, base)
    return main_path


def _apply_one(build_dir, main_path, plan, rel_base):
    action = plan["action"]
    target = _path_of(build_dir, main_path, plan, rel_base)
    rel = os.path.relpath(target, build_dir).replace("\\", "/")
    if action == "add_package":
        return _add_package(build_dir, main_path, plan, rel)
    if action == "locate_package":
        return _locate_package(build_dir, main_path, plan, rel)
    if action == "fallback_class":
        return _fallback_class(build_dir, main_path, plan, rel)
    if action == "balance_braces":
        return _balance_braces(target, plan, rel)
    if action == "append_end_document":
        return _append_end_document(target, plan, rel)
    if action == "move_to_preamble":
        return _move_to_preamble(build_dir, main_path, plan, rel)
    if action == "map_unicode":
        return _map_unicode(target, plan, rel)
    if action == "map_unicode_all":
        return _map_unicode_all(target, plan, rel)
    if action == "placeholder_graphic":
        return _placeholder_graphic(build_dir, plan, rel)
    if action == "merge_options":
        return _merge_options(build_dir, main_path, plan, rel)
    if action == "drop_option":
        return _drop_option(build_dir, main_path, plan, rel)
    if action == "provide_macro":
        return _provide_macro(build_dir, main_path, plan, rel)
    if action == "add_template_field":
        return _add_template_field(build_dir, main_path, plan, rel)
    if action == "insert_maketitle":
        return _insert_maketitle(build_dir, main_path, plan, rel)
    if action in ("report_only", "brace_hint", "tabular_hint", "bib_hint",
                  "env_hint", "extra_pass", "rescan_bib", "rename_duplicate_label",
                  "wrap_math", "change_output_dir", "add_shell_escape"):
        return {"action": action, "file": rel, "line": plan.get("line", 0),
                "applied": False, "skipped": True, "confidence": plan.get("confidence"),
                "reason": plan.get("reason", "")}
    return {"action": action, "file": rel, "line": plan.get("line", 0),
            "applied": False, "skipped": True, "reason": "未知动作"}


def _preamble_insert(text, snippet):
    """Insert a preamble snippet just before \\begin{document}.

    Inserting at the end of the last \\usepackage line looks tidier but glues the
    snippet to whatever follows when that line has no trailing newline - a real
    bug that produced ``\\title{...}\\begin{document}``.  Inserting before the
    document start is always valid, and multi-line snippets are kept whole.
    """
    begin = text.find("\\begin{document}")
    block = snippet if snippet.endswith("\n") else snippet + "\n"
    if begin >= 0:
        head = text[:begin]
        if not head.endswith("\n"):
            head += "\n"
        return head + block + text[begin:]
    m = re.search(r"\\documentclass\s*(?:\[[^\]]*\])?\s*\{[^}]*\}", text)
    if m:
        return text[: m.end()] + "\n" + block + text[m.end():].lstrip("\n")
    return block + text


def _body_insert(text, snippet):
    """Insert a snippet right after \\begin{document} (environment snippets)."""
    m = re.search(r"\\begin\{document\}", text)
    block = snippet if snippet.endswith("\n") else snippet + "\n"
    if not m:
        return text + "\n" + block
    return text[: m.end()] + "\n" + block + text[m.end():].lstrip("\n")


def _add_package(build_dir, main_path, plan, rel):
    pkg = plan.get("package")
    if not pkg:
        return None
    text, _enc = textutil.read_text(main_path)
    if re.search(r"\\usepackage(?:\[[^\]]*\])?\{[^}]*\b%s\b[^}]*\}" % re.escape(pkg), text):
        return {"action": "add_package", "file": rel, "line": plan.get("line", 0),
                "applied": False, "skipped": True, "reason": "%s 已加载" % pkg,
                "confidence": plan.get("confidence")}
    snippet = "\\usepackage{%s}" % pkg
    new = _preamble_insert(text, snippet)
    if new == text:
        return None
    textutil.write_text(main_path, new)
    return _record("add_package", rel, plan.get("line", 0), "",
                   snippet, plan.get("confidence", "high"),
                   plan.get("reason", ""), "preamble")


def _locate_package(build_dir, main_path, plan, rel):
    """A missing .sty/.cls is never fixed by another \\usepackage.

    The order is: the file may exist deeper in the project and only need to be
    on the search path; otherwise a documented substitute may provide the same
    commands; otherwise the honest answer is "install it" and a gap.
    """
    pkg = plan.get("package") or ""
    kind = plan.get("kind") or ("cls" if plan.get("missing", "").endswith(".cls") else "sty")
    ext = ".cls" if kind == "cls" else ".sty"
    target_name = pkg + ext
    hits = []
    for path in textutil.walk_files(build_dir):
        if os.path.basename(path).lower() == target_name.lower():
            if os.path.dirname(os.path.abspath(path)) != os.path.abspath(build_dir):
                hits.append(path)
    if hits:
        src = hits[0]
        dst = os.path.join(build_dir, target_name)
        textutil.write_text(dst, textutil.read_text(src, "")[0])
        return _record("locate_package", rel, plan.get("line", 0),
                       textutil.rel(src, build_dir), target_name, "high",
                       "文件在工程子目录里，TeX 搜索路径找不到；已复制到主目录", "package")
    sub = catalog.PACKAGE_SUBSTITUTES.get(pkg)
    if sub:
        text, _ = textutil.read_text(main_path)
        pat = re.compile(r"\\usepackage(\[[^\]]*\])?\{([^}]*)\}")
        changed = [False]

        def repl(m):
            names = texscan.split_top_commas(m.group(2))
            if pkg not in names:
                return m.group(0)
            names = [sub[0] if n == pkg else n for n in names]
            changed[0] = True
            return "\\usepackage%s{%s}" % (m.group(1) or "", ",".join(names))

        new = pat.sub(repl, text)
        if changed[0]:
            textutil.write_text(main_path, new)
            return _record("substitute_package", rel, plan.get("line", 0),
                           "\\usepackage{%s}" % pkg, "\\usepackage{%s}" % sub[0], "medium",
                           "宏包 %s 不可用，换成提供同样命令的 %s（%s）" % (pkg, sub[0], sub[1]),
                           "package")
    if kind == "cls":
        return _fallback_class(build_dir, main_path, plan, rel)
    return {"action": "locate_package", "file": rel, "line": plan.get("line", 0),
            "applied": False, "needs_install": pkg,
            "confidence": "high",
            "reason": "宏包 %s 不在环境中，也无法用同义宏包替代；需要安装（tlmgr install %s / "
                      "mpm --install=%s）" % (pkg, pkg, pkg)}


def _fallback_class(build_dir, main_path, plan, rel):
    text, _ = textutil.read_text(main_path)
    m = re.search(r"\\documentclass\s*(?:\[([^\]]*)\])?\s*\{([^}]*)\}", text)
    if not m:
        return None
    missing = plan.get("missing", "")
    fallback = "article"
    for cand in ("article", "report", "ctexart"):
        if _class_available(build_dir, cand):
            fallback = cand
            break
    new = text[: m.start()] + "\\documentclass{%s}" % fallback + text[m.end():]
    textutil.write_text(main_path, new)
    return _record("fallback_class", rel, 0 or plan.get("line", 0), m.group(0),
                   "\\documentclass{%s}" % fallback, "high",
                   "文档类 %s 不在环境中，降级为 %s（版式会变化，已记为 gap）" % (missing, fallback),
                   "documentclass")


def _class_available(build_dir, name):
    return os.path.exists(os.path.join(build_dir, name + ".cls")) or name in (
        "article", "report", "book", "letter", "beamer", "minimal")


def _balance_braces(target, plan, rel):
    text, _ = textutil.read_text(target)
    delta = int(plan.get("delta", 0))
    if delta > 0:
        # Close the construct that is actually open instead of dumping braces at
        # EOF: "Runaway argument" points at the opening line, so that is where
        # the missing brace belongs.
        tf = texscan.TexFile(target, text)
        opens = tf.open_at_eof[-delta:]
        lines = text.split("\n")
        closed = []
        for lineno in sorted(set(opens), reverse=True):
            idx = min(max(lineno - 1, 0), len(lines) - 1)
            lines[idx] = _append_code(lines[idx], "}")
            closed.append(lineno)
        if closed:
            textutil.write_text(target, "\n".join(lines))
            return _record("balance_braces", rel, closed[0],
                           tf.quote(closed[0]),
                           _append_code(tf.quote(closed[0]), "}"), "high",
                           "第 %s 行有个花括号没闭合，已在行尾补上（不是补在文件尾）"
                           % ",".join(str(c) for c in closed), "brace")
        new = text + ("\n" if not text.endswith("\n") else "") + "}" * delta + "\n"
        textutil.write_text(target, new)
        return _record("balance_braces", rel, plan.get("line", 0),
                       text[-60:].replace("\n", " "), "}" * delta, "medium",
                       "未能定位未闭合花括号的行，只能在文件末尾补齐 %d 个" % delta, "brace")
    if delta < 0:
        # remove the last stray closing brace(s) on the reported line
        lines = text.split("\n")
        idx = max(0, int(plan.get("line", len(lines))) - 1)
        if idx >= len(lines):
            idx = len(lines) - 1
        before = lines[idx]
        removed = 0
        while removed < -delta and "}" in lines[idx]:
            pos = lines[idx].rfind("}")
            if pos >= 0 and not (pos > 0 and lines[idx][pos - 1] == "\\"):
                lines[idx] = lines[idx][:pos] + lines[idx][pos + 1:]
                removed += 1
            else:
                break
        if removed:
            textutil.write_text(target, "\n".join(lines))
            return _record("balance_braces", rel, idx + 1, before, lines[idx], "high",
                           "多出 %d 个右花括号，已在该行移除" % removed, "brace")
    return None


def _append_code(line, suffix):
    """Append ``suffix`` at the end of the code part of a line, before a comment."""
    for i, ch in enumerate(line):
        if ch == "%" and not texscan._escaped(line, i):
            return line[:i].rstrip() + suffix + " " + line[i:]
    return line.rstrip() + suffix if line.strip() else line + suffix


def _append_end_document(target, plan, rel):
    text, _ = textutil.read_text(target)
    if "\\end{document}" in text:
        return None
    textutil.write_text(target, text.rstrip("\n") + "\n\\end{document}\n")
    return _record("append_end_document", rel, len(text.split("\n")), "",
                   "\\end{document}", "high", "缺少 \\end{document}", "structure")


def _move_to_preamble(build_dir, main_path, plan, rel):
    pkg = plan.get("package")
    text, _ = textutil.read_text(main_path)
    begin = text.find("\\begin{document}")
    if begin < 0 or not pkg:
        return None
    pattern = re.compile(r"\\usepackage(?:\[[^\]]*\])?\{[^}]*\b%s\b[^}]*\}[ \t]*\n?" % re.escape(pkg))
    m = pattern.search(text, begin)
    if not m:
        return None
    removed = m.group(0)
    text2 = text[: m.start()] + text[m.end():]
    snippet = "\\usepackage{%s}" % pkg
    if plan.get("options"):
        snippet = "\\usepackage[%s]{%s}" % (",".join(plan["options"]), pkg)
    text2 = _preamble_insert(text2, snippet)
    textutil.write_text(main_path, text2)
    return _record("move_to_preamble", rel, plan.get("line", 0), removed.strip(),
                   snippet, "high", "宏包加载位置在正文之后", "preamble")


def _map_unicode(target, plan, rel):
    return _map_unicode_all(target, plan, rel, only=plan.get("char"))


def _map_unicode_all(target, plan, rel, only=None):
    text, _ = textutil.read_text(target)
    changed = []
    out = []
    for line in text.split("\n"):
        new_line, hits = _replace_unicode_line(line, only)
        if hits:
            changed.extend(hits)
        out.append(new_line)
    if not changed:
        return None
    textutil.write_text(target, "\n".join(out))
    return _record("map_unicode", rel, plan.get("line", 0),
                   " ".join(sorted({c for c, _ in changed})[:6]),
                   " ".join(sorted({r for _, r in changed})[:6]), "high",
                   "pdfLaTeX 字体编码无法排版这些字符，已换成等价 LaTeX 写法", "unicode")


def _replace_unicode_line(line, only=None):
    hits = []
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
            out.append(line[i:])
            break
        if ord(ch) > 127 and (only is None or ch == only):
            rep = catalog.UNICODE_MAP.get(ch)
            if rep:
                out.append(rep)
                hits.append((ch, rep))
                i += 1
                continue
        out.append(ch)
        i += 1
    return "".join(out), hits


def _placeholder_graphic(build_dir, plan, rel):
    target = plan.get("target") or ""
    clean = target.split("#")[0].strip()
    ext = os.path.splitext(clean)[1].lower()
    if ext not in (".pdf", ".png", ".jpg", ".jpeg", ".eps"):
        clean = clean + ".pdf"
    dst = clean if os.path.isabs(clean) else os.path.join(build_dir, clean)
    if os.path.exists(dst):
        return None
    d = os.path.dirname(os.path.abspath(dst))
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    if dst.lower().endswith(".pdf"):
        write_placeholder_pdf(dst, "missing figure: %s" % os.path.basename(clean))
    elif dst.lower().endswith(".png"):
        write_placeholder_png(dst, 480, 240)
    else:
        write_placeholder_pdf(dst + ".pdf", "missing figure")
    return _record("placeholder_graphic", rel, plan.get("line", 0),
                   "(缺图)", os.path.relpath(dst, build_dir).replace("\\", "/"),
                   "high", "图片缺失；生成带标注的占位图并记为 gap（不是原图）", "graphics")


def _merge_options(build_dir, main_path, plan, rel):
    pkg = plan.get("package")
    if not pkg:
        return None
    text, _ = textutil.read_text(main_path)
    pats = list(re.finditer(r"\\usepackage(?:\[([^\]]*)\])?\{([^}]*)\}", text))
    same = [m for m in pats if pkg in texscan.split_top_commas(m.group(2) or "")]
    if len(same) < 2:
        return None
    all_opts = []
    for m in same:
        for opt in texscan.split_top_commas(m.group(1) or ""):
            if opt not in all_opts:
                all_opts.append(opt)
    first = same[0]
    merged = "\\usepackage%s{%s}" % (
        ("[%s]" % ",".join(all_opts)) if all_opts else "", pkg)
    out = text
    for m in reversed(same[1:]):
        out = out[: m.start()] + out[m.end():]
    first = list(re.finditer(r"\\usepackage(?:\[([^\]]*)\])?\{([^}]*)\}", out))
    first = [m for m in first if pkg in texscan.split_top_commas(m.group(2) or "")]
    if first:
        m0 = first[0]
        out = out[: m0.start()] + merged + out[m0.end():]
    textutil.write_text(main_path, out)
    return _record("merge_options", rel, 0, pkg, merged, "high",
                   "同一宏包重复加载且选项不同，已合并为一次", "preamble")


def _drop_option(build_dir, main_path, plan, rel):
    opt = plan.get("option")
    text, _ = textutil.read_text(main_path)
    if not opt:
        return None
    changed = False

    def repl(m):
        nonlocal changed
        opts = [o for o in texscan.split_top_commas(m.group(1) or "")]
        if opt not in opts:
            return m.group(0)
        opts = [o for o in opts if o != opt]
        changed = True
        return "\\documentclass%s{%s}" % (("[%s]" % ",".join(opts)) if opts else "", m.group(2))

    out = re.sub(r"\\documentclass(?:\[([^\]]*)\])?\{([^}]*)\}", repl, text)
    if not changed:
        return None
    textutil.write_text(main_path, out)
    return _record("drop_option", rel, plan.get("line", 0), opt, "(removed)", "high",
                   "文档类不认识该选项", "documentclass")


def _provide_macro(build_dir, main_path, plan, rel):
    name = plan.get("name")
    snippet = _MACRO_ALIASES.get(name)
    if not snippet:
        return None
    text, _ = textutil.read_text(main_path)
    if re.search(r"\\(?:providecommand|newcommand|def)\s*\{?\\%s\b" % re.escape(name), text):
        return None
    if "\\usepackage{amsmath}" not in text and "mathbb" in snippet:
        text = _preamble_insert(text, "\\usepackage{amsmath}")
    text = _preamble_insert(text, snippet)
    textutil.write_text(main_path, text)
    return _record("provide_macro", rel, plan.get("line", 0), "\\" + name,
                   snippet, "medium", "命令未定义，补一个等价定义（不改动正文）", "preamble")


def _add_template_field(build_dir, main_path, plan, rel):
    field = plan.get("field")
    if not field:
        return None
    text, _ = textutil.read_text(main_path)
    if re.search(r"\\%s\b" % re.escape(field), text):
        return None
    # ASCII only, and no '%': a snippet containing an unescaped % comments out
    # the rest of itself including the closing brace, and non-ASCII text breaks
    # pdfLaTeX on the next pass.  Both were real failures before this comment.
    defaults = {
        "title": "\\title{%sTITLE pending - template requires a title}",
        "author": "\\author{%sAUTHOR pending - template requires an author}",
        "date": "\\date{\\today}",
        "affiliation": "\\affiliation{%sAFFILIATION pending}",
        "abstract": "\\begin{abstract}\n%sABSTRACT pending\n\\end{abstract}",
        "keywords": "\\keywords{%sKEYWORDS pending}",
        "IEEEkeywords": "\\begin{IEEEkeywords}\n%sKEYWORDS pending\n\\end{IEEEkeywords}",
        "ccsdesc": "\\ccsdesc[500]{%sCCS concept pending}",
        "journal": "\\journal{%sJOURNAL pending}",
    }
    snippet = (defaults.get(field) or ("\\%s{}" % field)) % "TODO: "
    text = _body_insert(text, snippet) if snippet.lstrip().startswith("\\begin{") \
        else _preamble_insert(text, snippet)
    textutil.write_text(main_path, text)
    return _record("add_template_field", rel, plan.get("line", 0), "",
                   snippet, "high",
                   "模板必填项 \\%s 缺失；插入带 TODO 的占位并列为待作者确认（不编造内容）"
                   % field, "template")


def _insert_maketitle(build_dir, main_path, plan, rel):
    text, _ = textutil.read_text(main_path)
    if "\\maketitle" in text:
        return None
    m = re.search(r"\\begin\{document\}", text)
    if not m:
        return None
    text = text[: m.end()] + "\n\\maketitle" + text[m.end():]
    textutil.write_text(main_path, text)
    return _record("insert_maketitle", rel, 0, "", "\\maketitle", "medium",
                   "有标题信息但没有 \\maketitle，PDF 里看不到标题", "structure")


# ---------------------------------------------------------------------------
# Placeholder image writers (real files, labelled as placeholders)
# ---------------------------------------------------------------------------

def write_placeholder_pdf(path, label, width=432, height=200):
    def esc(s):
        return s.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")

    content = ("0.94 0.94 0.94 rg\n0 0 %d %d re f\n0.6 0.6 0.6 RG\n2 w\n"
               "8 8 %d %d re S\n0 0 0 rg\nBT /F1 11 Tf 24 %d Td (%s) Tj ET\n"
               % (width, height, width - 16, height - 16, height // 2, esc(label[:80])))
    objs = []
    objs.append("<< /Type /Catalog /Pages 2 0 R >>")
    objs.append("<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    objs.append("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
                "/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>" % (width, height))
    objs.append("<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content))
    objs.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = ["%PDF-1.4"]
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len("\n".join(out).encode("latin-1")) + 1)
        out.append("%d 0 obj\n%s\nendobj" % (i, body))
    xref_at = len("\n".join(out).encode("latin-1")) + 1
    out.append("xref\n0 %d" % (len(objs) + 1))
    out.append("0000000000 65535 f ")
    for off in offsets:
        out.append("%010d 00000 n " % off)
    out.append("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF"
               % (len(objs) + 1, xref_at))
    data = "\n".join(out).encode("latin-1", "replace")
    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    return path


def write_placeholder_png(path, width=480, height=240):
    import struct
    import zlib

    raw = b""
    for y in range(height):
        row = b"\x00"
        for x in range(width):
            edge = 20 < x < width - 20 and 20 < y < height - 20
            row += b"\xdd\xdd\xdd" if edge else b"\xf2\xf2\xf2"
        raw += row

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 6))
    png += chunk(b"IEND", b"")
    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(png)
    return path

"""Composition: build a compilable .tex from case materials.

This is the *writing* half of the skill.  It runs when the case ships facts but
no .tex project.  Two invariants:

* **Nothing is invented.**  Every paragraph carries a ``% src: file#line``
  comment and a row in ``sources.csv``; numbers that cannot be traced are left
  in the text only if they came from a material line (never from the model).
* **The output must be editable LaTeX**, not a PDF dump.  One main file,
  optional section files, a real bibliography, booktabs tables.

Materials are read as Markdown-ish text, JSON, CSV or LaTeX fragments.  A file
that already speaks LaTeX is embedded verbatim instead of being escaped twice -
getting that decision wrong is what turns a math subscript into a textbackslash.
"""

from __future__ import annotations

import os
import re

from . import catalog, caseio, texscan, textutil

SPECIALS = {
    "\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#",
    "_": r"\_", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}


def _is_latexy(text):
    """A file is treated as LaTeX when commands outnumber markdown headings."""
    if not text:
        return False
    cmds = len(re.findall(r"\\[A-Za-z]{2,}", text))
    heads = len(re.findall(r"^\s{0,3}#{1,6}\s", text, re.M))
    math = len(re.findall(r"\$[^$]+\$|\\begin\{(equation|align|table|figure)", text))
    return cmds >= max(3, heads * 2) or math >= 2


def escape_text(text):
    out = []
    for ch in text:
        out.append(SPECIALS.get(ch, ch))
    return "".join(out)


def parse_markdown(text):
    """Split markdown-ish text into [(level, heading, [paragraphs])] blocks."""
    blocks = []
    current = {"level": 0, "heading": None, "paras": []}
    buf = []
    in_code = False
    in_table = False
    table_buf = []

    def flush_para():
        if buf:
            para = " ".join(x.strip() for x in buf if x.strip())
            if para:
                current["paras"].append({"type": "para", "text": para})
            del buf[:]

    def flush_table():
        if table_buf:
            current["paras"].append({"type": "table", "rows": list(table_buf)})
            del table_buf[:]

    for raw in text.split("\n"):
        line = raw.rstrip()
        if line.strip().startswith("```"):
            flush_para()
            in_code = not in_code
            current["paras"].append({"type": "code", "text": ""})
            current["paras"][-1]["lines"] = []
            continue
        if in_code:
            if current["paras"] and current["paras"][-1]["type"] == "code":
                current["paras"][-1]["lines"].append(raw)
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            flush_para()
            flush_table()
            if current["heading"] or current["paras"]:
                blocks.append(current)
            current = {"level": len(m.group(1)), "heading": m.group(2).strip(), "paras": []}
            continue
        if line.strip().startswith("|") and line.count("|") >= 2:
            in_table = True
            table_buf.append(line)
            continue
        if in_table and not line.strip().startswith("|"):
            in_table = False
            flush_table()
        if not line.strip():
            flush_para()
            continue
        if re.match(r"^\s*[-*+]\s+", line):
            flush_para()
            current["paras"].append({"type": "item", "text": re.sub(r"^\s*[-*+]\s+", "", line)})
            continue
        buf.append(line)
    flush_para()
    flush_table()
    if current["heading"] or current["paras"]:
        blocks.append(current)
    return blocks


def md_table_to_rows(lines):
    rows = []
    for line in lines:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if all(re.match(r"^:?-{2,}:?$", c) for c in cells if c):
            continue
        rows.append(cells)
    return rows


def compose(case, build_dir, log=None):
    """Write ``main.tex`` (and helpers) into build_dir.  Returns a dict."""
    notes = []
    sources = []
    gaps = []
    mats = case["materials"]
    docs = [m for m in mats if m["kind"] == "doc"]
    texfrags = [m for m in mats if m["kind"] == "tex"]
    bibs = [m for m in mats if m["kind"] == "bib"]
    csvs = [m for m in mats if m["kind"] == "data" and m["path"].lower().endswith((".csv", ".tsv"))]
    images = [m for m in mats if m["kind"] == "image" and _is_figure(m)]
    classes = [m for m in mats if m["kind"] == "class" and m["path"].lower().endswith(".cls")]

    docclass = "article"
    class_note = None
    if case["hints"].get("documentclass") or case["hints"].get("docclass"):
        docclass = str(case["hints"].get("documentclass") or case["hints"].get("docclass"))
        class_note = "case 声明文档类 %s" % docclass
    elif classes:
        docclass = os.path.splitext(os.path.basename(classes[0]["path"]))[0]
        class_note = "使用材料中的文档类 %s" % docclass
        _copy_into(classes[0]["path"], build_dir)
    if class_note:
        notes.append(class_note)

    title = case.get("title") or _first_heading(docs) or "Untitled manuscript"
    authors = case.get("authors") or []
    abstract = case.get("abstract")

    body = []
    section_no = 0
    for doc in docs:
        text, enc = textutil.read_text(doc["path"], "")
        if not text.strip():
            gaps.append({"what": "材料为空", "where": doc["rel"], "why": "读不到正文"})
            continue
        raw_mode = _is_latexy(text)
        notes.append("%s 按 %s 处理" % (doc["rel"], "LaTeX" if raw_mode else "纯文本转义"))
        blocks = parse_markdown(text)
        if not blocks:
            blocks = [{"level": 0, "heading": None, "paras": [{"type": "para", "text": text.strip()}]}]
        for block in blocks:
            if block["heading"]:
                level = max(1, min(3, block["level"]))
                cmd = {1: "section", 2: "subsection", 3: "subsubsection"}[level]
                heading = block["heading"] if raw_mode else escape_text(block["heading"])
                body.append("%% src: %s (heading)" % doc["rel"])
                body.append("\\%s{%s}" % (cmd, heading))
                section_no += 1
                sources.append({"artifact": "main.tex", "kind": "heading",
                                "source": doc["rel"], "quote": block["heading"][:160]})
            for para in block["paras"]:
                if para["type"] == "para":
                    body.append("%% src: %s" % doc["rel"])
                    body.append(para["text"] if raw_mode else escape_text(para["text"]))
                    body.append("")
                    sources.append({"artifact": "main.tex", "kind": "paragraph",
                                    "source": doc["rel"], "quote": para["text"][:160]})
                elif para["type"] == "item":
                    if body and not body[-1].startswith("\\begin{itemize}"):
                        body.append("\\begin{itemize}")
                    body.append("  \\item %s" % (para["text"] if raw_mode else escape_text(para["text"])))
                    sources.append({"artifact": "main.tex", "kind": "list_item",
                                    "source": doc["rel"], "quote": para["text"][:160]})
                    if para is block["paras"][-1]:
                        body.append("\\end{itemize}")
                elif para["type"] == "code":
                    body.append("\\begin{verbatim}")
                    body.extend(para.get("lines") or [])
                    body.append("\\end{verbatim}")
                elif para["type"] == "table":
                    rows = md_table_to_rows(para["rows"])
                    if len(rows) >= 1:
                        body.append(_table_from_rows(rows, caption="Table from %s" % doc["rel"]))
                        sources.append({"artifact": "main.tex", "kind": "table",
                                        "source": doc["rel"], "quote": "%d rows" % len(rows)})
            if body and body[-1] == "\\begin{itemize}":
                body.append("\\end{itemize}")

    for tf in texfrags:
        if tf["path"] == case.get("main_tex"):
            continue
        text, _ = textutil.read_text(tf["path"], "")
        if not text.strip() or "\\documentclass" in text:
            continue
        body.append("%% src: %s (latex fragment, verbatim)" % tf["rel"])
        body.extend(_strip_preamble(text).split("\n"))
        sources.append({"artifact": "main.tex", "kind": "latex_fragment",
                        "source": tf["rel"], "quote": textlib_clip(text)})
        notes.append("材料 %s 作为 LaTeX 片段原样嵌入" % tf["rel"])

    for csv in csvs:
        rows = textutil.csv_read(csv["path"])
        if len(rows) < 2:
            continue
        body.append(_table_from_rows(rows, caption=os.path.splitext(os.path.basename(csv["path"]))[0]))
        sources.append({"artifact": "main.tex", "kind": "csv_table",
                        "source": csv["rel"], "quote": "%d rows" % len(rows)})

    for img in images[:6]:
        rel = img["rel"]
        body.append("\\begin{figure}[htbp]\n  \\centering\n  \\includegraphics[width=0.8\\linewidth]{%s}\n"
                    "  \\caption{%s}\n  \\label{fig:%s}\n\\end{figure}" % (
                        os.path.splitext(rel)[0], escape_text(os.path.basename(rel)),
                        re.sub(r"[^A-Za-z0-9]", "-", os.path.splitext(os.path.basename(rel))[0])))
        sources.append({"artifact": "main.tex", "kind": "figure", "source": rel,
                        "quote": "includegraphics"})

    if not body:
        body = ["% TODO: case 没有提供可写材料；本文件只是可编译骨架。", ""]
        gaps.append({"what": "没有可写材料", "where": case["case_dir"],
                     "why": "case 目录里没有 doc/tex/csv 材料，只生成了骨架"})

    packages = {"amsmath", "amssymb", "graphicx", "booktabs", "hyperref", "geometry"}
    if bibs:
        packages.add("natbib")
    if any("\\textbackslash" in line or "\\textasciitilde" in line for line in body):
        packages.add("textcomp")
    preamble = ["\\documentclass{article}"]
    if docclass != "article":
        preamble = ["\\documentclass{%s}" % docclass]
    if not docclass.startswith("ctex"):
        preamble.append("\\usepackage[utf8]{inputenc}")
        preamble.append("\\usepackage[T1]{fontenc}")
    preamble.append("\\usepackage{geometry}")
    for pkg in ("amsmath", "amssymb", "graphicx", "booktabs"):
        preamble.append("\\usepackage{%s}" % pkg)
    preamble.append("\\usepackage[colorlinks=true,linkcolor=blue,citecolor=blue]{hyperref}")
    if bibs:
        preamble.append("\\usepackage{natbib}")
    preamble.append("\\title{%s}" % (title if _is_latexy(title) else escape_text(title)))
    if authors:
        preamble.append("\\author{%s}" % escape_text(" \\and ".join(str(a) for a in authors)))
    else:
        preamble.append("\\author{}")
        gaps.append({"what": "作者信息", "where": "case.json", "why": "没有声明作者，留空占位"})
    preamble.append("\\date{}")

    doc = []
    doc.extend(preamble)
    doc.append("\\begin{document}")
    doc.append("\\maketitle")
    if abstract:
        doc.append("\\begin{abstract}")
        doc.append(abstract if _is_latexy(abstract) else escape_text(abstract))
        doc.append("\\end{abstract}")
    doc.extend(body)
    if bibs:
        _copy_into(bibs[0]["path"], build_dir)
        stem = os.path.splitext(os.path.basename(bibs[0]["path"]))[0]
        doc.append("\\bibliographystyle{plainnat}")
        doc.append("\\bibliography{%s}" % stem)
    doc.append("\\end{document}")

    main_path = os.path.join(build_dir, "main.tex")
    textutil.write_text(main_path, "\n".join(doc) + "\n")
    return {
        "main_path": main_path,
        "docclass": docclass,
        "sections": section_no,
        "sources": sources,
        "gaps": gaps,
        "notes": notes,
        "packages": sorted(packages),
        "materials_used": [m["rel"] for m in mats],
    }


def _is_figure(material):
    """A PDF in the case directory is usually the paper, not a figure."""
    name = os.path.basename(material["path"]).lower()
    stem = os.path.splitext(name)[0]
    if stem in ("paper", "article", "manuscript", "main", "document", "thesis",
                "source", "preprint"):
        return False
    if material["kind"] == "image" and name.endswith(".pdf") and material["bytes"] > 3 * 1024 * 1024:
        return False
    parts = material["rel"].replace("\\", "/").lower().split("/")
    return any(p in ("figures", "figs", "images", "plots", "fig") for p in parts[:-1]) \
        or not name.endswith(".pdf")


def _strip_preamble(text):
    m = re.search(r"\\begin\{document\}", text)
    if m:
        inner = text[m.end():]
        inner = inner.split("\\end{document}")[0]
        return inner.strip("\n")
    return text


def _copy_into(src, build_dir):
    dst = os.path.join(build_dir, os.path.basename(src))
    if os.path.abspath(src) == os.path.abspath(dst):
        return dst
    text, _ = textutil.read_text(src, "")
    if text:
        textutil.write_text(dst, text)
    else:
        import shutil
        shutil.copy2(src, dst)
    return dst


def _first_heading(docs):
    for doc in docs:
        text, _ = textutil.read_text(doc["path"], "")
        m = re.search(r"^\s{0,3}#\s+(.+)$", text, re.M)
        if m:
            return m.group(1).strip()
    return None


def textlib_clip(text, n=160):
    return re.sub(r"\s+", " ", text).strip()[:n]


def _table_from_rows(rows, caption="Table"):
    header = rows[0]
    body = rows[1:]
    ncol = max(len(r) for r in rows)
    header = header + [""] * (ncol - len(header))
    # choose fixed-width columns when cells are long, so the table cannot overflow
    long_cell = max((len(c) for r in rows for c in r), default=0) > 18
    if long_cell:
        width = min(0.9 / ncol, 0.3)
        spec = "".join(">{\\raggedright\\arraybackslash}p{%.2f\\linewidth}" % width
                       for _ in range(ncol))
    else:
        spec = "l" * ncol
    lines = ["\\begin{table}[htbp]", "  \\centering", "  \\small",
             "  \\begin{tabular}{%s}" % spec, "    \\toprule",
             " & ".join(escape_text(c) for c in header) + " \\\\", "    \\midrule"]
    for r in body:
        r = list(r) + [""] * (ncol - len(r))
        lines.append(" & ".join(escape_text(c) for c in r) + " \\\\")
    lines += ["    \\bottomrule", "  \\end{tabular}",
              "  \\caption{%s}" % escape_text(caption), "\\end{table}", ""]
    return "\n".join(lines)

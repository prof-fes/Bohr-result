"""Compose a compilable manuscript from non-TeX materials.

When the case ships Markdown, CSV or a bibliography instead of a .tex project,
the deliverable is still editable source: one ``main.tex`` whose every block
carries a ``% src: file:line`` comment back to the material it came from.

This is deliberately not a prose generator.  It structures what the author
supplied; anything it cannot know (title, author, missing numbers) is left as a
marked gap rather than invented.
"""

from __future__ import annotations

import os
import re

from . import scanner

TEX_SPECIAL = {
    "\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$",
    "#": r"\#", "_": r"\_", "{": r"\{", "}": r"\}",
    "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
}


def tex_escape(text):
    out = []
    for ch in text:
        out.append(TEX_SPECIAL.get(ch, ch))
    return "".join(out)


def _is_probably_numeric(value):
    v = value.strip().replace(",", "").replace("%", "").replace("\u00a0", "")
    if not v:
        return False
    return re.match(r"^[-+\u2212]?\d+(\.\d+)?([eE][-+]?\d+)?$", v) is not None


class Composer:
    def __init__(self, case, build_dir):
        self.case = case
        self.root = case.get("case_dir") or "."
        self.out = build_dir
        self.sources = []
        self.gaps = []
        self.blocks = []
        self.citations = set()
        self.has_bib = False
        self.title = None
        self.placeholders = []
        self.bib_files = []

    # -- material readers -------------------------------------------------
    def _read(self, rel):
        return scanner.read_text(os.path.join(self.root, rel)) or ""

    def add_markdown(self, rel, text, inline=False):
        lines = text.split("\n")
        para = []
        start = 0

        def flush():
            if not para:
                return
            body = " ".join(x.strip() for x in para).strip()
            if body:
                self._para(body, rel, start + 1)
            del para[:]

        in_code = False
        code_buf = []
        for i, line in enumerate(lines):
            s = line.rstrip()
            if s.strip().startswith("```"):
                if in_code:
                    self._verbatim("\n".join(code_buf), rel, i + 1)
                    code_buf = []
                    in_code = False
                else:
                    flush()
                    in_code = True
                continue
            if in_code:
                code_buf.append(line)
                continue
            if not s.strip():
                flush()
                continue
            h = re.match(r"^(#{1,4})\s+(.*)$", s)
            if h:
                flush()
                self._heading(h.group(2).strip(), len(h.group(1)), rel, i + 1)
                continue
            if re.match(r"^\s*[-*+]\s+", s):
                flush()
                self._list(lines, i, rel, bullet=True)
                continue
            if re.match(r"^\s*\d+[.)]\s+", s):
                flush()
                self._list(lines, i, rel, bullet=False)
                continue
            if s.strip().startswith("|") and s.strip().endswith("|"):
                flush()
                self._table(lines, i, rel)
                continue
            if s.strip().startswith("$$"):
                flush()
                self._display_math(lines, i, rel)
                continue
            if s.strip().startswith(">"):
                flush()
                self._para(s.strip()[1:].strip(), rel, i + 1)
                continue
            if not para:
                start = i
            para.append(s)
        flush()
        if in_code and code_buf:
            self._verbatim("\n".join(code_buf), rel, len(lines))

    def _heading(self, text, level, rel, line):
        level = min(max(level, 1), 3)
        cmd = {1: "section", 2: "subsection", 3: "subsubsection"}[level]
        clean = self._inline(text)
        if level == 1 and not self.title and not self.blocks:
            self.title = text
        self.blocks.append((rel, line, "\\%s{%s}" % (cmd, clean)))
        self.sources.append({"rel": rel, "line": line, "block": cmd})

    def _para(self, text, rel, line):
        body = self._inline(text)
        self.blocks.append((rel, line, body + "\n"))
        self.sources.append({"rel": rel, "line": line, "block": "paragraph"})

    def _list(self, lines, start, rel, bullet):
        env = "itemize" if bullet else "enumerate"
        items = []
        i = start
        while i < len(lines):
            line = lines[i]
            m = re.match(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$", line)
            if not m:
                break
            items.append("  \\item %s" % self._inline(m.group(1).strip()))
            i += 1
        if items:
            self.blocks.append((rel, start + 1,
                                "\\begin{%s}\n%s\n\\end{%s}" % (env, "\n".join(items), env)))
            self.sources.append({"rel": rel, "line": start + 1, "block": env})

    def _table(self, lines, start, rel):
        rows = []
        i = start
        while i < len(lines) and lines[i].strip().startswith("|"):
            raw = lines[i].strip().strip("|")
            cells = [c.strip() for c in raw.split("|")]
            if not all(re.match(r"^:?-{2,}:?$", c.replace(" ", "")) for c in cells if c):
                rows.append(cells)
            i += 1
        if len(rows) < 2:
            return
        header, body = rows[0], rows[1:]
        width = len(header)
        spec = "l" + "r" * (width - 1)
        numeric_cols = [True] * width
        for row in body:
            for j, cell in enumerate(row[:width]):
                if not _is_probably_numeric(cell):
                    numeric_cols[j] = False
        spec = "".join("r" if numeric_cols[j] and j > 0 else "l" for j in range(width))
        tex_rows = [" & ".join(self._inline(c) for c in header[:width]) + r" \\"]
        for row in body:
            cells = row + [""] * (width - len(row))
            tex_rows.append(" & ".join(self._inline(c) for c in cells[:width]) + r" \\")
        body_tex = "\n  \\midrule\n  ".join(tex_rows[:1] + ["\n  ".join(tex_rows[1:])])
        caption = "Table from %s" % rel
        self.blocks.append((rel, start + 1, "\n".join([
            "\\begin{table}[htbp]",
            "  \\centering",
            "  \\caption{%s}" % tex_escape(caption),
            "  \\begin{tabular}{%s}" % spec,
            "  \\toprule",
            "  " + body_tex,
            "  \\bottomrule",
            "  \\end{tabular}",
            "\\end{table}",
        ])))
        self.sources.append({"rel": rel, "line": start + 1, "block": "table"})

    def _display_math(self, lines, start, rel):
        i = start
        buf = []
        opened = lines[i].strip().startswith("$$")
        rest = lines[i].strip()[2:]
        if rest.endswith("$$") and rest[:-2].strip():
            buf.append(rest[:-2])
            i += 1
        else:
            if rest:
                buf.append(rest)
            i += 1
            while i < len(lines) and "$$" not in lines[i]:
                buf.append(lines[i])
                i += 1
            if i < len(lines):
                buf.append(lines[i].split("$$")[0])
                i += 1
        body = "\n".join(buf).strip()
        if body:
            self.blocks.append((rel, start + 1,
                                "\\begin{equation}\n  %s\n\\end{equation}" % body))
            self.sources.append({"rel": rel, "line": start + 1, "block": "equation"})

    def _verbatim(self, text, rel, line):
        if not text.strip():
            return
        self.blocks.append((rel, line,
                            "\\begin{verbatim}\n%s\n\\end{verbatim}" % text))
        self.sources.append({"rel": rel, "line": line, "block": "verbatim"})

    def _inline(self, text):
        text = tex_escape(text)
        # Markdown emphasis -> LaTeX (only paired, non-greedy).
        text = re.sub(r"\*\*([^*]+)\*\*", r"\\textbf{\1}", text)
        text = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"\\emph{\1}", text)
        text = re.sub(r"`([^`]+)`", r"\\texttt{\1}", text)
        # Pandoc-style citations: [@key; @key2] or @key
        def cite_repl(m):
            keys = [k.strip().lstrip("@") for k in re.split(r"[;,]", m.group(1)) if k.strip()]
            keys = [k for k in keys if re.match(r"^[\w:.\-]+$", k)]
            for k in keys:
                self.citations.add(k)
            return r"\citep{%s}" % ",".join(keys) if keys else m.group(0)
        text = re.sub(r"\[([^\[\]]*@[^\[\]]+)\]", cite_repl, text)
        return text

    def add_csv(self, rel, text):
        rows = _read_csv(text)
        if len(rows) < 2:
            self.gaps.append({"what": "表格材料", "where": rel,
                              "why": "CSV 少于两行，未生成表格"})
            return
        header, body = rows[0], rows[1:]
        width = len(header)
        numeric = [True] * width
        for row in body:
            for j in range(min(width, len(row))):
                if not _is_probably_numeric(row[j]):
                    numeric[j] = False
        spec = "".join("r" if numeric[j] else "l" for j in range(width))
        tex_rows = [" & ".join(tex_escape(c) for c in header) + r" \\"]
        for row in body:
            cells = (row + [""] * width)[:width]
            tex_rows.append(" & ".join(tex_escape(c) for c in cells) + r" \\")
        caption = os.path.splitext(os.path.basename(rel))[0].replace("_", " ")
        self.blocks.append((rel, 1, "\n".join([
            "\\begin{table}[htbp]",
            "  \\centering",
            "  \\caption{%s (from %s)}" % (tex_escape(caption), tex_escape(rel)),
            "  \\begin{tabular}{%s}" % spec,
            "  \\toprule",
            "  " + tex_rows[0],
            "  \\midrule",
            "  " + "\n  ".join(tex_rows[1:]),
            "  \\bottomrule",
            "  \\end{tabular}",
            "\\end{table}",
        ])))
        self.sources.append({"rel": rel, "line": 1, "block": "table",
                             "rows": len(body)})

    def add_plain(self, rel, text):
        self.add_markdown(rel, text)

    # -- assemble ---------------------------------------------------------
    def write(self):
        os.makedirs(self.out, exist_ok=True)
        for rel in self.bib_files:
            src = os.path.join(self.root, rel)
            dst = os.path.join(self.out, os.path.basename(rel))
            if os.path.isfile(src) and not os.path.exists(dst):
                scanner.write_text(dst, self._read(rel))

        if not self.blocks:
            self.gaps.append({"what": "可写材料", "where": self.root,
                              "why": "材料里没有可结构化的正文（只有标题或空文件）"})
            self.blocks.append(("<none>", 0, "% No writable prose was found in the materials.\n"
                                            "% The author must supply the manuscript body.\n"))
        uses_bib = bool(self.bib_files) and bool(self.citations)
        preamble = [
            "\\documentclass[11pt]{article}",
            "\\usepackage[margin=1in]{geometry}",
            "\\usepackage{amsmath,amssymb}",
            "\\usepackage{booktabs,array}",
            "\\usepackage{graphicx}",
            "\\usepackage{xcolor}",
            "\\usepackage[hidelinks]{hyperref}",
        ]
        if uses_bib:
            preamble.append("\\usepackage{natbib}")
            preamble.append("\\bibliographystyle{plainnat}")
        preamble.append("% Generated by texwright from the case materials. Every block keeps its source.")
        lines = list(preamble)
        lines.append("")
        title = self.title or self.case.get("title")
        if not isinstance(title, str) or not title.strip():
            title = None
        authors = self.case.get("authors") or []
        if title:
            lines.append("\\title{%s}" % self._inline(title))
            if authors:
                lines.append("\\author{%s}" % self._inline("; ".join(authors)))
            else:
                lines.append("\\author{%s}" % "TODO: author information")
                self.placeholders.append("author")
            lines.append("\\date{}")
            lines.append("")
        lines.append("\\begin{document}")
        if title:
            lines.append("\\maketitle")
            if not authors:
                self.gaps.append({"what": "作者信息", "where": "main.tex",
                                  "why": "材料没有提供作者，已写 TODO 占位，需作者确认",
                                  "needs": "作者姓名与单位"})
        elif not self.title:
            self.gaps.append({"what": "标题", "where": "main.tex",
                              "why": "材料没有可用标题，未生成 \\maketitle",
                              "needs": "标题"})
        lines.append("")
        for rel, line, body in self.blocks:
            lines.append("%% src: %s:%s" % (rel, line))
            lines.append(body.rstrip())
            lines.append("")
        if uses_bib:
            lines.append("\\bibliography{%s}" % os.path.splitext(
                os.path.basename(self.bib_files[0]))[0])
        lines.append("\\end{document}")
        main = os.path.join(self.out, "main.tex")
        scanner.write_text(main, "\n".join(lines) + "\n")

        # Unknown citations are a gap: a missing entry would compile to [?].
        if self.bib_files and self.citations:
            keys = set()
            for rel in self.bib_files:
                for m in re.finditer(r"@\w+\s*\{\s*([^,\s]+)\s*,", self._read(rel)):
                    keys.add(m.group(1))
            unknown = sorted(self.citations - keys)
            if unknown:
                self.gaps.append({"what": "引用键", "where": ", ".join(self.bib_files),
                                  "why": "正文引用但 .bib 里没有这些条目: " + ", ".join(unknown)})
        return {"main_rel": "main.tex", "sources": self.sources,
                "gaps": self.gaps, "citations": sorted(self.citations),
                "uses_bibliography": uses_bib}


def _title_from_task(task):
    """Use the first short line of the task as a title only if it looks like one."""
    for line in (task or "").split("\n"):
        s = line.strip().lstrip("#").strip()
        if 8 <= len(s) <= 120 and not s.endswith((".", "。", ":", "：")):
            return s
    return None


def _read_csv(text):
    import csv
    import io
    try:
        return [row for row in csv.reader(io.StringIO(text)) if any(c.strip() for c in row)]
    except Exception:
        return []


def compose(case, build_dir):
    """Compose from all usable materials; return the writer result."""
    comp = Composer(case, build_dir)
    materials = case.get("materials") or []
    for mat in materials:
        rel, kind = mat["rel"], mat["kind"]
        if kind == "bib":
            comp.bib_files.append(rel)
            continue
        if kind in ("pdf", "image"):
            comp.gaps.append({"what": "二进制材料", "where": rel,
                              "why": "图片/PDF 只能被引用，不能被转写为正文"})
            continue
        if kind == "tex":
            comp.gaps.append({"what": "LaTeX 片段", "where": rel,
                              "why": "该文件没有 \\documentclass，不能单独作为文档根；"
                                     "compose 模式不会擅自把它包进模板",
                              "needs": "提供主文件，或说明用哪个模板迁入"})
            continue
        text = comp._read(rel)
        if kind == "csv":
            comp.add_csv(rel, text)
        elif kind == "markdown":
            comp.add_markdown(rel, text)
        elif kind in ("text", "json", "yaml"):
            comp.add_plain(rel, text)
    for item in case.get("inline") or []:
        comp.add_markdown("<case.json:%s>" % item["key"], item["text"])
    if not materials and not (case.get("inline") or []):
        comp.gaps.append({"what": "材料", "where": comp.root,
                          "why": "case 目录里没有任何材料文件"})
    result = comp.write()
    result["notes"] = []
    result["placeholders"] = list(comp.placeholders)
    return result

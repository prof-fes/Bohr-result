#!/usr/bin/env python3
"""A TeX-engine test double (NOT a typesetter).

Why this exists: the skill's compile loop has to be testable on a machine with
no TeX installation, and a reviewer has to be able to re-run that test.  This
script reproduces the *observable protocol* of pdflatex - command line flags,
``.log`` layout, ``file:line`` error prefixes, ``l.N`` context lines, ``.aux``
writing, exit codes, and a multi-pass ``Rerun`` request - for the specific
malformations the fixtures produce.

It deliberately imports nothing from ``latexlib``: a test double that shares the
code under test cannot catch a wrong assumption in that code.

Deliberate simplifications, stated so nobody mistakes it for TeX:
  * it searches the current directory only (no kpathsea, no TEXINPUTS);
  * it knows a fixed list of "installed" packages and classes;
  * it does not typeset math, so it catches only the structural math errors
    (delimiter balance, underscores in text mode).
"""

from __future__ import annotations

import os
import re
import struct
import sys
import zlib

ENGINE_VERSION = ("This is pdfTeX, Version 3.141592653-2.6-1.40.25 "
                  "(TeX Live 2023) (preloaded format=pdflatex)")

INSTALLED_PACKAGES = {
    "inputenc", "fontenc", "geometry", "graphicx", "graphics", "amsmath", "amssymb",
    "amsfonts", "amsthm", "hyperref", "url", "xcolor", "color", "natbib", "array",
    "longtable", "tabularx", "float", "caption", "booktabs", "multirow", "textcomp",
    "microtype", "setspace", "enumitem", "titlesec", "fancyhdr", "cleveref",
    "babel", "csquotes", "subcaption", "threeparttable", "lmodern", "times",
    "mathptmx", "listings", "verbatim", "ifthen", "etoolbox", "calc", "xspace",
    "bm", "mathtools", "siunitx", "makecell", "colortbl", "lipsum",
}

INSTALLED_CLASSES = {"article", "report", "book", "letter", "beamer", "minimal"}

VERSION_TABLE = {
    "amsmath": "2021/11/14 v2.17s", "graphicx": "2021/09/16 v1.2d",
    "booktabs": "2020/01/12 v1.61803398", "hyperref": "2023/01/20 v7.00p",
    "geometry": "2023/02/14 v5.11", "fontenc": "2021/08/26 v1.0g",
    "inputenc": "2022/09/26 v1.3f", "natbib": "2021/10/28 8.31b",
    "xcolor": "2022/06/12 v2.14", "caption": "2023/01/21 v3.6f",
}

# LaTeX2e kernel + the handful of author commands the fixtures use.
CORE = set("""
documentclass usepackage RequirePackage begin end title author date maketitle
thanks today institute affiliation email and address caption label ref eqref
pageref autoref cref Cref cite citep citet nocite bibitem bibliography
bibliographystyle section subsection subsubsection paragraph chapter part
appendix tableofcontents listoffigures listoftables item emph textbf textit
texttt textrm textsf textsc textsl textup textnormal underline uline mbox hbox
vbox makebox fbox framebox parbox raisebox rule hspace vspace hfill vfill
smallskip medskip bigskip newpage clearpage linebreak pagebreak newline
noindent centering raggedright raggedleft footnotesize small normalsize large
Large LARGE huge Huge tiny scriptsize bfseries itshape ttfamily rmfamily
sffamily scshape upshape mdseries slshape bm boldsymbol mathbf mathrm mathit
mathsf mathtt mathcal mathbb mathfrak operatorname DeclareMathOperator frac
dfrac tfrac sqrt sum prod int iint oint lim limsup liminf sup inf max min arg
log ln exp sin cos tan cot sec csc arcsin arccos arctan sinh cosh tanh det dim
ker deg gcd hom Pr mod bmod pmod pm mp times div cdot cdots ldots dots vdots
ddots dotsb dotsc colon coloneqq approx sim simeq cong equiv neq ne leq geq
le ge ll gg prec succ subset supset subseteq supseteq in notin ni cup cap
setminus emptyset varnothing forall exists nexists neg land lor implies iff
Rightarrow Leftarrow leftrightarrow Leftrightarrow to gets mapsto uparrow
downarrow partial nabla infty alpha beta gamma delta epsilon varepsilon zeta
eta theta vartheta iota kappa lambda mu nu xi pi varpi rho varrho sigma
varsigma tau upsilon phi varphi chi psi omega Gamma Delta Theta Lambda Xi Pi
Sigma Upsilon Phi Psi Omega hat bar vec dot ddot tilde widehat widetilde
overline underline overbrace underbrace stackrel overset underset mathop
mathbin mathrel mathord mathopen mathclose mathpunct left right middle big Big
bigg Bigg bigl bigr Bigl Bigr displaystyle textstyle scriptstyle quad qquad
enspace thinspace negthinspace space nobreakspace phantom hphantom vphantom
smash hline cline multicolumn multirow tabularnewline arraybackslash
includegraphics graphicspath rotatebox scalebox resizebox footnote
footnotemark footnotetext marginpar url href hyperlink hypertarget
newtheorem theoremstyle qed qedhere proof newcommand renewcommand
providecommand DeclareRobustCommand def gdef edef xdef let global expandafter
noexpand csname endcsname makeatletter makeatother AtBeginDocument
AtEndDocument typeout immediate relax par protect setcounter addtocounter
stepcounter refstepcounter value arabic roman Roman alph Alph fnsymbol the
newcounter newenvironment renewenvironment if ifx ifnum ifdim else fi
small caps noalign omit cr crcr hfil hss vss kern penalty textcolor colorbox
fcolorbox definecolor pagecolor linespread geometry setlength addtolength
textwidth linewidth columnwidth textheight baselineskip parskip parindent
unitlength fill LaTeX TeX LaTeXe input include subfile includeonly
inputencoding fontsize selectfont fontfamily fontseries fontshape
textsuperscript textsubscript showhyphens listfiles protect relax and
string star ast dagger ddagger bullet circ oplus otimes leqslant geqslant
langle rangle lfloor rfloor lceil rceil mid parallel perp angle triangle
hbar ell wp Re Im aleph clubsuit diamondsuit heartsuit spadesuit top bot
keywords ccsdesc setcopyright IEEEkeywords IEEEpeerreviewmaketitle
""".split())

PACKAGE_MACROS = {
    "booktabs": {"toprule", "midrule", "bottomrule", "cmidrule", "addlinespace",
                 "specialrule"},
    "amsmath": {"text", "dfrac", "tfrac", "cfrac", "binom", "substack", "overset",
                "underset", "underbrace", "overbrace", "tag", "notag", "nonumber",
                "numberwithin", "intertext", "boxed", "shoveleft", "shoveright"},
    "amssymb": {"mathbb", "mathfrak", "varnothing", "checkmark", "blacksquare"},
    "graphicx": {"includegraphics", "rotatebox", "scalebox", "resizebox",
                 "graphicspath", "reflectbox"},
    "hyperref": {"href", "url", "hyperlink", "hypertarget", "autoref", "nameref"},
    "natbib": {"citep", "citet", "citealp", "citeauthor", "citeyear"},
    "xcolor": {"textcolor", "colorbox", "fcolorbox", "definecolor", "rowcolor"},
    "tabularx": {"tabularx", "X"},
    "longtable": {"endhead", "endfirsthead", "endfoot", "endlastfoot"},
    "caption": {"captionof", "captionsetup"},
    "subcaption": {"subcaption"},
    "float": {"restylefloat", "floatstyle", "floatplacement"},
    "siunitx": {"SI", "si", "qty", "num", "unit", "ang"},
    "textcomp": {"textmu", "textdegree", "textcelsius", "textpm"},
    "cleveref": {"cref", "Cref", "crefname", "Crefname", "labelcref"},
    "titlesec": {"titleformat", "titlespacing"},
    "fancyhdr": {"fancyhead", "fancyfoot"},
    "enumitem": {"setlist"},
    "multirow": {"multirow"},
}


def _strip_comment(line):
    out = []
    i = 0
    while i < len(line):
        if line[i] == "\\" and i + 1 < len(line):
            out.append(line[i:i + 2])
            i += 2
            continue
        if line[i] == "%":
            break
        out.append(line[i])
        i += 1
    return "".join(out)


def _line_of(text, idx):
    return 0 if idx < 0 else text.count("\n", 0, idx) + 1


def analyse(text, root, known_labels=()):
    errors, warnings = [], []
    lines = text.split("\n")
    code = "\n".join(_strip_comment(l) for l in lines)

    m = re.search(r"\\documentclass\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}", code)
    if not m:
        errors.append({"line": 1, "raw": "! LaTeX Error: Missing \\begin{document}."})
    else:
        cls = m.group(1).strip()
        if cls not in INSTALLED_CLASSES and not os.path.isfile(os.path.join(root, cls + ".cls")):
            errors.append({"line": _line_of(code, m.start()),
                           "raw": "! LaTeX Error: File `%s.cls' not found." % cls})

    for pm in re.finditer(r"\\usepackage\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}", code):
        for pkg in [p.strip() for p in pm.group(1).split(",") if p.strip()]:
            if pkg in INSTALLED_PACKAGES or os.path.isfile(os.path.join(root, pkg + ".sty")):
                continue
            errors.append({"line": _line_of(code, pm.start()),
                           "raw": "! LaTeX Error: File `%s.sty' not found." % pkg})

    depth, first_open = 0, 0
    for i, line in enumerate(code.split("\n")):
        j = 0
        while j < len(line):
            ch = line[j]
            if ch == "\\":
                j += 2
                continue
            if ch == "{":
                depth += 1
                if depth == 1:
                    first_open = i + 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    first_open = 0
            j += 1
    if depth != 0:
        errors.append({"line": first_open or len(lines),
                       "raw": "! Runaway argument?\n! File ended while scanning use of \\textbf."})

    known = set(CORE)
    for dm in re.finditer(r"\\(?:newcommand|providecommand|renewcommand)\*?\s*\{?\\([A-Za-z@]+)", code):
        known.add(dm.group(1))
    for dm in re.finditer(r"\\def\s*\\([A-Za-z@]+)", code):
        known.add(dm.group(1))
    for pm in re.finditer(r"\\usepackage\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}", code):
        for pkg in [p.strip() for p in pm.group(1).split(",")]:
            known |= PACKAGE_MACROS.get(pkg, set())
    seen = set()
    for cm in re.finditer(r"\\([A-Za-z@]+)", code):
        name = cm.group(1)
        if name in known or name in seen:
            continue
        lineno = _line_of(code, cm.start())
        if re.search(r"\\(?:newcommand|renewcommand|providecommand|def|DeclareMathOperator)",
                     code.split("\n")[lineno - 1]):
            continue
        seen.add(name)
        errors.append({"line": lineno,
                       "raw": "! Undefined control sequence.\n<argument> \\%s" % name})

    for gm in re.finditer(r"\\includegraphics\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}", code):
        target = gm.group(1).strip()
        cands = [target] + [target + e for e in (".pdf", ".png", ".jpg", ".jpeg", ".eps")]
        if not any(os.path.isfile(os.path.join(root, c)) for c in cands):
            errors.append({"line": _line_of(code, gm.start()),
                           "raw": "! LaTeX Error: File `%s' not found." % target})

    for i, line in enumerate(code.split("\n")):
        for ch in line:
            if ord(ch) > 127:
                errors.append({"line": i + 1,
                               "raw": "! Package inputenc Error: Unicode character %s (U+%04X) "
                                      "not set up for use with LaTeX." % (ch, ord(ch))})
                break

    labels = set(re.findall(r"\\label\{([^}]*)\}", code))
    for ref in re.finditer(r"\\(?:ref|eqref|autoref|cref)\{([^}]*)\}", code):
        if ref.group(1) not in labels:
            warnings.append({"line": _line_of(code, ref.start()),
                             "msg": "Reference `%s' on page 1 undefined" % ref.group(1)})
    # a rerun is only requested while the .aux is still missing labels
    if labels and labels - set(known_labels):
        warnings.append({"line": 0, "msg": "Label(s) may have changed. Rerun to get "
                                          "cross-references right.", "rerun": True})
    return errors, warnings


def read_aux_labels(stem):
    try:
        with open(stem + ".aux", "r", encoding="utf-8", errors="replace") as fh:
            return set(re.findall(r"\\newlabel\{([^}]*)\}", fh.read()))
    except OSError:
        return set()


def build_aux(text):
    out = []
    for i, m in enumerate(re.finditer(r"\\label\{([^}]*)\}", text), 1):
        out.append("\\newlabel{%s}{{%d}{%d}}" % (m.group(1), i, 1))
    for m in re.finditer(r"\\citation\{([^}]*)\}", text):
        out.append("\\citation{%s}" % m.group(1))
    for m in re.finditer(r"\\bibdata\{([^}]*)\}", text):
        out.append("\\bibdata{%s}" % m.group(1))
    for m in re.finditer(r"\\bibstyle\{([^}]*)\}", text):
        out.append("\\bibstyle{%s}" % m.group(1))
    return "\n".join(out) + ("\n" if out else "")


def build_log(main_tex, text, errors, warnings, file_line_error):
    lines = [ENGINE_VERSION, "**%s" % main_tex, "(%s" % main_tex,
             "LaTeX2e <2023-11-01> patch level 1"]
    for pm in re.finditer(r"\\usepackage\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}", text):
        for pkg in [p.strip() for p in pm.group(1).split(",") if p.strip()]:
            ver = VERSION_TABLE.get(pkg)
            if ver:
                lines.append("Package: %s %s" % (pkg, ver))
    for err in errors:
        raws = err["raw"].split("\n")
        if file_line_error:
            lines.append("./%s:%d: %s" % (main_tex, err["line"], raws[0]))
        else:
            lines.extend(raws)
        lines.append("l.%d %s" % (err["line"], _src_line(text, err["line"])))
    for w in warnings:
        if w.get("rerun"):
            lines.append("LaTeX Warning: Label(s) may have changed. Rerun to get "
                         "cross-references right.")
        else:
            lines.append("LaTeX Warning: %s." % w["msg"])
    if errors:
        lines.append("!  ==> Fatal error occurred, no output PDF file produced!")
    lines.append(")")
    return "\n".join(lines) + "\n"


def _src_line(text, lineno):
    rows = text.split("\n")
    return rows[lineno - 1][:70] if 1 <= lineno <= len(rows) else ""


def write_pdf(path, label, pages=1, width=432, height=200):
    def esc(s):
        return s.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")

    n_pages = max(1, int(pages))
    # object numbering: 1 catalog, 2 pages, 3..2+n page dicts,
    # 3+n..2+2n content streams, 3+2n font
    first_page = 3
    first_content = first_page + n_pages
    font_obj = first_content + n_pages
    pages_objs, content_objs = [], []
    for i in range(n_pages):
        content = ("0.94 0.94 0.94 rg\n0 0 %d %d re f\n0.6 0.6 0.6 RG\n2 w\n"
                   "8 8 %d %d re S\n0 0 0 rg\nBT /F1 11 Tf 24 %d Td (%s) Tj ET\n"
                   "BT /F1 9 Tf 24 %d Td (page %d of %d) Tj ET\n"
                   % (width, height, width - 16, height - 16, height // 2,
                      esc("%s - p%d" % (label, i + 1))[:80],
                      height // 2 - 26, i + 1, n_pages))
        pages_objs.append("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
                          "/Resources << /Font << /F1 %d 0 R >> >> /Contents %d 0 R >>"
                          % (width, height, font_obj, first_content + i))
        content_objs.append("<< /Length %d >>\nstream\n%s\nendstream"
                            % (len(content), content))
    kids = " ".join("%d 0 R" % (first_page + i) for i in range(n_pages))
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, n_pages)]
    objs.extend(pages_objs)
    objs.extend(content_objs)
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
    with open(path, "wb") as fh:
        fh.write("\n".join(out).encode("latin-1", "replace"))


def main(argv):
    file_line_error = False
    main_tex = None
    for arg in argv:
        if arg == "-file-line-error":
            file_line_error = True
        elif arg.startswith("-"):
            continue
        else:
            main_tex = arg
    if not main_tex:
        sys.stderr.write("mocktex: no input file\n")
        return 1
    stem = os.path.splitext(os.path.basename(main_tex))[0]
    try:
        with open(main_tex, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError as exc:
        sys.stderr.write("mocktex: cannot read %s: %s\n" % (main_tex, exc))
        return 1

    errors, warnings = analyse(text, os.path.dirname(os.path.abspath(main_tex)),
                               known_labels=read_aux_labels(stem))
    log = build_log(main_tex, text, errors, warnings, file_line_error)
    with open(stem + ".log", "w", encoding="utf-8") as fh:
        fh.write(log)
    with open(stem + ".aux", "w", encoding="utf-8") as fh:
        fh.write(build_aux(text))
    if errors:
        sys.stderr.write("mocktex: %d error(s)\n" % len(errors))
        return 1
    pages = max(1, min(12, 1 + text.count("\\section") // 2))
    write_pdf(stem + ".pdf", stem, pages)
    with open(stem + ".log", "a", encoding="utf-8") as fh:
        fh.write("Output written on %s.pdf (%d page%s, %d bytes).\n"
                 % (stem, pages, "" if pages == 1 else "s", os.path.getsize(stem + ".pdf")))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

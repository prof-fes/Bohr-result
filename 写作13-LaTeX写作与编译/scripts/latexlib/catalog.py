"""The knowledge base: error catalog, package tables, symbol map, template rules.

Everything here is data, not logic.  The point of keeping it in one module is
that a wrong entry is fixable without touching the pipeline, and that the whole
diagnosis can be explained by pointing at a row.

Sources for the error signatures (all standard TeX behaviour, no vendor docs
required at runtime):
  * TeX Live / MiKTeX ``.log`` formats for pdflatex, xelatex, lualatex;
  * the ``-file-line-error`` message shape (``file.tex:12: ! message``);
  * LaTeX2e kernel error texts, which have been stable since 1994;
  * the package-load-order constraints documented in each package's own .sty
    (hyperref last-ish, cleveref after hyperref, xcolor before tikz, ...).
"""

from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# 1. Error catalog.  ``sig`` matches a log line; ``category`` groups cascades.
# ---------------------------------------------------------------------------

ERROR_CATALOG = [
    {
        "id": "LF101", "category": "missing_package", "severity": "error",
        "sig": r"File `([^']+\.sty)' not found",
        "why": "宏包未安装，或宏包名拼错（大小写敏感）",
        "fix": "add_package", "auto": True,
    },
    {
        "id": "LF102", "category": "missing_class", "severity": "error",
        "sig": r"File `([^']+\.cls)' not found",
        "why": "文档类文件不在搜索路径；模板目录通常需要与本文件同级",
        "fix": "fallback_class", "auto": True,
    },
    {
        "id": "LF103", "category": "missing_file", "severity": "error",
        "sig": r"File `([^']+)' not found",
        "why": "\\input/\\include/\\includegraphics 引用的文件不存在或路径写错",
        "fix": "placeholder_or_drop", "auto": False,
    },
    {
        "id": "LF110", "category": "undefined_cs", "severity": "error",
        "sig": r"Undefined control sequence",
        "why": "命令未定义：漏加载宏包、拼错命令名、或该命令只在数学模式可用",
        "fix": "provide_macro", "auto": True,
    },
    {
        "id": "LF111", "category": "math_mode", "severity": "error",
        "sig": r"Missing \$ inserted",
        "why": "在文本模式用了数学符号（_ ^ 或 \\alpha 等），TeX 自动补 $ 后位置错位",
        "fix": "wrap_math", "auto": False,
    },
    {
        "id": "LF112", "category": "math_mode", "severity": "error",
        "sig": r"Missing \{ inserted|Missing \} inserted",
        "why": "上下标/分式的参数没有成组，或数学环境里少了花括号",
        "fix": "brace_hint", "auto": False,
    },
    {
        "id": "LF113", "category": "brace", "severity": "error",
        "sig": r"Too many \}'s|Extra \}, or forgotten \$",
        "why": "右花括号多余：常见于手写表格/公式后多写一个 }",
        "fix": "brace_hint", "auto": False,
    },
    {
        "id": "LF114", "category": "brace", "severity": "error",
        "sig": r"Runaway argument\?",
        "why": "某个命令的参数没有闭合，TeX 一路吞到文件尾——真正的错误在报告行之前",
        "fix": "brace_hint", "auto": False,
    },
    {
        "id": "LF115", "category": "env", "severity": "error",
        "sig": r"Environment (\S+) undefined",
        "why": "环境未定义：提供该环境的宏包没加载（如 tabularx/longtable/algorithm）",
        "fix": "add_env_package", "auto": True,
    },
    {
        "id": "LF116", "category": "env", "severity": "error",
        "sig": r"\\begin\{(\S+)\} on input line (\d+) ended by \\end\{(\S+)\}",
        "why": "环境不配对：\\begin 与 \\end 名字不一致，或内层环境漏闭合",
        "fix": "env_hint", "auto": False,
    },
    {
        "id": "LF117", "category": "package_option", "severity": "error",
        "sig": r"Option clash for package (\S+)",
        "why": "同一宏包被用两套选项加载；后一次被拒",
        "fix": "merge_options", "auto": True,
    },
    {
        "id": "LF118", "category": "package_option", "severity": "error",
        "sig": r"Unknown option(?:s)? `([^']*)'",
        "why": "文档类/宏包不认识该选项（常见于把 beamer 选项写进 article）",
        "fix": "drop_option", "auto": True,
    },
    {
        "id": "LF119", "category": "float", "severity": "error",
        "sig": r"Unknown float option `([^']*)'",
        "why": "浮动体位置说明符不合法；H 需要 float 宏包",
        "fix": "add_package", "auto": True,
    },
    {
        "id": "LF120", "category": "tabular", "severity": "error",
        "sig": r"Extra alignment tab has been changed to \\cr",
        "why": "某一行 & 的数量超过列格式声明的列数",
        "fix": "tabular_hint", "auto": False,
    },
    {
        "id": "LF121", "category": "tabular", "severity": "error",
        "sig": r"Misplaced alignment tab character &|Misplaced \\noalign",
        "why": "在 tabular 之外用了 &，或表格行在错误的层级",
        "fix": "tabular_hint", "auto": False,
    },
    {
        "id": "LF130", "category": "font", "severity": "error",
        "sig": r"Font \\?\S+ not loadable|Font shape \S+ undefined",
        "why": "字体缺失或该字号无字形；pdfLaTeX 无法用系统 TTF/OTF",
        "fix": "switch_engine", "auto": True,
    },
    {
        "id": "LF131", "category": "unicode", "severity": "error",
        "sig": r"Unicode character (\S+) \(U\+([0-9A-Fa-f]+)\) not set up for use with LaTeX",
        "why": "pdfLaTeX 的字体编码里没有这个字符", "fix": "map_unicode", "auto": True,
    },
    {
        "id": "LF132", "category": "unicode", "severity": "error",
        "sig": r"Package inputenc Error: Unicode character",
        "why": "inputenc 无法为该字符找到声明", "fix": "map_unicode", "auto": True,
    },
    {
        "id": "LF140", "category": "citation", "severity": "warning",
        "sig": r"Citation `([^']*)' (?:on page \d+ )?undefined",
        "why": "正文引用了 .bib 里没有的键，或 bibtex 尚未跑",
        "fix": "rescan_bib", "auto": True,
    },
    {
        "id": "LF141", "category": "reference", "severity": "warning",
        "sig": r"Reference `([^']*)' (?:on page \d+ )?undefined",
        "why": "\\ref 指向不存在的 \\label，或需要再编译一遍",
        "fix": "extra_pass", "auto": True,
    },
    {
        "id": "LF142", "category": "bibliography", "severity": "error",
        "sig": r"\\bibliography|There's no line here to end|no \\bibdata",
        "why": "参考文献数据库/样式缺失或路径错误", "fix": "bib_hint", "auto": False,
    },
    {
        "id": "LF143", "category": "bibliography", "severity": "warning",
        "sig": r"Label\(s\) may have changed|Rerun to get",
        "why": "交叉引用尚未收敛，需要再编译一遍", "fix": "extra_pass", "auto": True,
    },
    {
        "id": "LF150", "category": "capacity", "severity": "error",
        "sig": r"TeX capacity exceeded",
        "why": "宏递归、内存或输入缓冲溢出；常由递归定义或超长行引发",
        "fix": "report_only", "auto": False,
    },
    {
        "id": "LF151", "category": "emergency", "severity": "error",
        "sig": r"Emergency stop|Fatal error occurred",
        "why": "TeX 无法继续；真正的根因通常在它之前的第一条错误",
        "fix": "report_only", "auto": False,
    },
    {
        "id": "LF152", "category": "permission", "severity": "error",
        "sig": r"I can't write on file|Permission denied",
        "why": "输出目录不可写（只读输入目录、或文件被占用）",
        "fix": "change_output_dir", "auto": True,
    },
    {
        "id": "LF153", "category": "shell", "severity": "error",
        "sig": r"shell escape|restricted \\write18",
        "why": "宏包需要 -shell-escape（minted/pygments 等）",
        "fix": "add_shell_escape", "auto": True,
    },
    {
        "id": "LF160", "category": "class_option", "severity": "error",
        "sig": r"Class (\S+) Warning: Unknown option",
        "why": "文档类不认识该选项", "fix": "drop_option", "auto": True,
    },
    {
        "id": "LF161", "category": "include", "severity": "error",
        "sig": r"Can be used only in preamble|Missing \\begin\{document\}",
        "why": "导言区命令写进了正文，或缺少 \\begin{document}",
        "fix": "move_preamble", "auto": True,
    },
]

ERROR_BY_ID = {e["id"]: e for e in ERROR_CATALOG}


def match_error(line):
    """Return the first catalog entry whose signature matches this log line."""
    for entry in ERROR_CATALOG:
        m = re.search(entry["sig"], line)
        if m:
            return entry, m
    return None, None


# ---------------------------------------------------------------------------
# 2. Macro knowledge: built-in macros and macros provided by common packages.
#    Only used to *predict* undefined control sequences before TeX runs; the
#    real compile always has the last word.
# ---------------------------------------------------------------------------

CORE_MACROS = set("""
documentclass usepackage RequirePackage begin end title author date maketitle
thanks institute affiliation email and address caption label ref eqref pageref
autoref cref Cref cite citep citet citealp citeauthor citeyear nocite bibitem
bibliography bibliographystyle addbibresource printbibliography textcite
parencite autocite footcite section subsection subsubsection paragraph
subparagraph chapter part appendix tableofcontents listoffigures listoftables
item emph textbf textit texttt textrm textsf textsc textsl textup textnormal
underline uline sout mbox hbox vbox makebox fbox framebox parbox raisebox
rule hspace vspace hfill vfill smallskip medskip bigskip newpage clearpage
cleardoublepage linebreak nolinebreak pagebreak newline noindent indent
centering raggedright raggedleft footnotesize small normalsize large Large LARGE
huge Huge tiny scriptsize normalsize bfseries itshape ttfamily rmfamily
sffamily scshape upshape mdseries slshape bm boldsymbol mathbf mathrm mathit
mathsf mathtt mathcal mathbb mathfrak mathscr operatorname DeclareMathOperator
frac dfrac tfrac sqrt sum prod int oint lim limsup liminf sup inf max min arg
log ln exp sin cos tan cot sec csc arcsin arccos arctan sinh cosh tanh det dim
ker deg gcd hom Pr mod bmod pmod pm mp times div cdot cdots ldots dots vdots
ddots dotsb dotsc dotsi dotso colon coloneqq eqqcolon approx sim simeq cong
equiv neq ne leq geq le ge ll gg prec succ subset supset subseteq supseteq
in notin ni cup cap setminus emptyset varnothing forall exists nexists neg
land lor implies iff Rightarrow Leftarrow leftrightarrow Leftrightarrow
to gets mapsto uparrow downarrow partial nabla infty alpha beta gamma delta
epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu nu xi pi varpi
rho varrho sigma varsigma tau upsilon phi varphi chi psi omega Gamma Delta
Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega hat bar vec dot ddot tilde
widehat widetilde overline underline overbrace underbrace stackrel overset
underset mathop mathbin mathrel mathord mathopen mathclose mathpunct
left right middle big Big bigg Bigg bigl bigr Bigl Bigr displaystyle
textstyle scriptstyle scriptscriptstyle quad qquad enspace thinspace
negthinspace space nobreakspace phantom hphantom vphantom smash
hline cline multicolumn tabularnewline arraybackslash raggedleft centering
includegraphics graphicspath rotatebox scalebox resizebox
footnote footnotemark footnotetext marginpar
url href hyperlink hypertarget hyperref autoref nameref
newtheorem theoremstyle qed qedhere proof
newcommand renewcommand providecommand DeclareRobustCommand def gdef edef xdef
let global expandafter noexpand csname endcsname makeatletter makeatother
AtBeginDocument AtEndDocument typeout immediate write openout closeout
setcounter addtocounter stepcounter refstepcounter value arabic roman Roman
alph Alph fnsymbol the newcounter newenvironment renewenvironment
renewenvironment if ifx ifnum ifdim else fi relax par protect
small caps noalign omit cr crcr hfil hss vss kern penalty
color textcolor colorbox fcolorbox definecolor pagecolor
linespread baselinestretch geometry setlength addtolength setto width
textwidth linewidth columnwidth textheight paperwidth paperheight
baselineskip parskip parindent unitlength fill
today LaTeX TeX LaTeXe
input include subfile includeonly inputencoding
fontsize selectfont fontfamily fontseries fontshape
emph textsuperscript textsubscript
looseness widowpenalty clubpenalty
showhyphens listfiles string protect relax star ast dagger ddagger bullet circ
oplus otimes odot leqslant geqslant langle rangle lfloor rfloor lceil rceil
mid nmid parallel perp angle triangle hbar ell wp Re Im aleph flat natural
sharp clubsuit diamondsuit heartsuit spadesuit top bot vdash models vDash
dashv subsetneq supsetneq bigcup bigcap bigoplus bigotimes bigodot intop
smallint varliminf varlimsup
si unit num SI qty ang
todo fxnote
""".split())

PACKAGE_MACROS = {
    "amsmath": set("""
    text operatorname DeclareMathOperator dfrac tfrac cfrac binom dbinom tbinom
    substack sideset overset underset underbrace overbrace tag notag nonumber
    numberwithin eqref boxed shoveleft shoveright intertext mathstrut
    """.split()),
    "amssymb": set("mathbb mathbb mathfrak mathscr varnothing nexists checkmark "
                   "blacksquare square lozenge therefore because".split()),
    "amsthm": set("newtheorem theoremstyle qedhere qed proof".split()),
    "booktabs": set("toprule midrule bottomrule cmidrule addlinespace specialrule".split()),
    "graphicx": set("includegraphics rotatebox scalebox resizebox graphicspath "
                    "reflectbox".split()),
    "hyperref": set("href url hyperlink hypertarget autoref nameref pdfbookmark "
                    "texorpdfstring".split()),
    "cleveref": set("cref Cref crefname Crefname labelcref cpageref".split()),
    "xcolor": set("textcolor colorbox fcolorbox definecolor pagecolor color "
                  "rowcolor cellcolor".split()),
    "multirow": set("multirow".split()),
    "tabularx": set("tabularx X".split()),
    "longtable": set("longtable endhead endfirsthead endfoot endlastfoot".split()),
    "caption": set("captionof captionsetup".split()),
    "subcaption": set("subcaption subfigure".split()),
    "float": set("restylefloat floatstyle floatplacement".split()),
    "siunitx": set("SI si qty num unit numlist ang".split()),
    "bm": set("bm".split()),
    "mathtools": set("coloneqq eqqcolon DeclarePairedDelimiter mathclap "
                     "xrightarrow xleftarrow prescript".split()),
    "algorithm": set("algorithmic".split()),
    "algorithmicx": set("State Require Ensure Procedure EndProcedure".split()),
    "algorithm2e": set("SetAlgoLined KwIn KwOut KwResult".split()),
    "listings": set("lstinputlisting lstlisting lstset".split()),
    "minted": set("mintinline".split()),
    "enumitem": set("setlist".split()),
    "titlesec": set("titleformat titlespacing".split()),
    "fancyhdr": set("fancyhead fancyfoot pagestyle thispagestyle".split()),
    "natbib": set("citep citet citealp citeauthor citeyear citetext citealt".split()),
    "biblatex": set("printbibliography addbibresource parencite textcite autocite "
                    "footcite".split()),
    "geometry": set("geometry newgeometry restoregeometry".split()),
    "microtype": set("textls".split()),
    "csquotes": set("enquote blockquote".split()),
    "threeparttable": set("tnote tablenotes".split()),
    "url": set("url".split()),
    "amsfonts": set("mathbb mathfrak".split()),
    "csquotes2": set(),
    "wrapfig": set("wrapfigure wraptable".split()),
    "todonotes": set("todo missingfigure".split()),
    "setspace": set("singlespacing onehalfspacing doublespacing".split()),
    "amsmath2": set(),
    "ctex": set("ctexset".split()),
    "fontspec": set("setmainfont setsansfont setmonofont newfontfamily".split()),
    "xeCJK": set("setCJKmainfont setCJKsansfont setCJKmonofont".split()),
    "pgfplots": set("addplot addplot3 axis".split()),
    "tikz": set("tikz draw node fill coordinate path foreach".split()),
    "pifont": set("ding".split()),
    "latexsym": set(),
    "textcomp": set("textdegree textmu textcelsius textpm".split()),
    "upgreek": set("upalpha upbeta upmu".split()),
}

# Environment -> package that provides it.
ENV_PROVIDERS = {
    "tabularx": "tabularx", "longtable": "longtable", "align": "amsmath",
    "align*": "amsmath", "gather": "amsmath", "gather*": "amsmath",
    "equation*": "amsmath", "multline": "amsmath", "split": "amsmath",
    "cases": "amsmath", "matrix": "amsmath", "pmatrix": "amsmath",
    "bmatrix": "amsmath", "vmatrix": "amsmath", "Vmatrix": "amsmath",
    "smallmatrix": "amsmath", "aligned": "amsmath", "gathered": "amsmath",
    "tabular": None, "array": None, "longtable": "longtable",
    "algorithm": "algorithm", "algorithmic": "algorithmic",
    "lstlisting": "listings", "minted": "minted",
    "subfigure": "subcaption", "subtable": "subcaption",
    "theorem": "amsthm", "lemma": "amsthm", "proof": "amsthm",
    "landscape": "lscape", "multicols": "multicol",
    "wrapfigure": "wrapfig", "tikzpicture": "tikz",
    "threeparttable": "threeparttable", "tablenotes": "threeparttable",
    "sidewaystable": "rotating", "sidewaysfigure": "rotating",
    "comment": "verbatim", "verbatim": None, "quote": None,
}

# Packages that must appear after / before another package.
LOAD_ORDER_AFTER = {
    "hyperref": {"cleveref", "nameref", "url", "bookmark"},
    "cleveref": set(),
    "xcolor": {"tikz", "pgfplots", "colortbl"},
    "amsmath": {"mathtools", "empheq"},
    "graphicx": {"epstopdf", "transparent"},
    "caption": {"subcaption", "subfig"},
    "natbib": {"bibentry"},
    "babel": {"biblatex"},
}
LOAD_ORDER_BEFORE = {
    "hyperref": {"xcolor", "amsmath", "graphicx", "caption", "longtable",
                 "float", "tabularx", "algorithm"},
    "cleveref": {"hyperref", "amsmath"},
    "tikz": {"xcolor", "pgfplots"},
    "mathtools": {"amsmath"},
    "subcaption": {"caption"},
}

# Unicode -> LaTeX replacement, for engines that cannot typeset the character.
UNICODE_MAP = {
    "\u2014": "---", "\u2013": "--", "\u2018": "`", "\u2019": "'",
    "\u201c": "``", "\u201d": "''", "\u2026": "\\ldots{}", "\u00a0": "~",
    "\u00d7": "$\\times$", "\u00b7": "$\\cdot$", "\u00b1": "$\\pm$",
    "\u00b0": "$^\\circ$", "\u00b5": "$\\mu$", "\u00b2": "$^2$",
    "\u00b3": "$^3$", "\u2264": "$\\leq$", "\u2265": "$\\geq$",
    "\u2260": "$\\neq$", "\u2248": "$\\approx$", "\u221e": "$\\infty$",
    "\u2192": "$\\rightarrow$", "\u2190": "$\\leftarrow$",
    "\u21d2": "$\\Rightarrow$", "\u2208": "$\\in$", "\u2200": "$\\forall$",
    "\u2203": "$\\exists$", "\u2211": "$\\sum$", "\u220f": "$\\prod$",
    "\u222b": "$\\int$", "\u221a": "$\\sqrt{}$", "\u03b1": "$\\alpha$",
    "\u03b2": "$\\beta$", "\u03b3": "$\\gamma$", "\u03b4": "$\\delta$",
    "\u03b5": "$\\epsilon$", "\u03b7": "$\\eta$", "\u03b8": "$\\theta$",
    "\u03bb": "$\\lambda$", "\u03bc": "$\\mu$", "\u03c0": "$\\pi$",
    "\u03c1": "$\\rho$", "\u03c3": "$\\sigma$", "\u03c4": "$\\tau$",
    "\u03c6": "$\\phi$", "\u03c9": "$\\omega$", "\u0394": "$\\Delta$",
    "\u03a3": "$\\Sigma$", "\u03a9": "$\\Omega$", "\u00e9": "\\'e",
    "\u00e8": "\\`e", "\u00ea": "\\^e", "\u00eb": "\\\"e", "\u00e0": "\\`a",
    "\u00e7": "\\c{c}", "\u00fc": "\\\"u", "\u00f6": "\\\"o", "\u00e4": "\\\"a",
    "\u00df": "\\ss{}", "\u00f1": "\\~n", "\u00e1": "\\'a", "\u00ed": "\\'i",
    "\u00f3": "\\'o", "\u00fa": "\\'u",
}

# Template required fields, keyed by document class family.
TEMPLATE_RULES = {
    "article": {"required": ["title", "author"], "recommend": ["abstract", "maketitle"]},
    "report": {"required": ["title", "author"], "recommend": ["maketitle"]},
    "book": {"required": ["title", "author"], "recommend": ["maketitle"]},
    "ctexart": {"required": ["title", "author"], "recommend": ["maketitle"]},
    "ctexrep": {"required": ["title", "author"], "recommend": ["maketitle"]},
    "revtex4-2": {"required": ["title", "author", "affiliation", "abstract"],
                  "recommend": ["maketitle", "keywords"]},
    "revtex4-1": {"required": ["title", "author", "affiliation", "abstract"],
                  "recommend": ["maketitle"]},
    "elsarticle": {"required": ["title", "author", "abstract", "keywords"],
                   "recommend": ["maketitle", "journal"]},
    "acmart": {"required": ["title", "author", "abstract", "keywords", "ccsdesc"],
               "recommend": ["maketitle", "setcopyright"]},
    "IEEEtran": {"required": ["title", "author", "abstract", "IEEEkeywords"],
                 "recommend": ["maketitle", "IEEEpeerreviewmaketitle"]},
    "aaai22": {"required": ["title", "author", "abstract"], "recommend": ["maketitle"]},
    "neurips_2023": {"required": ["title", "author", "abstract"],
                     "recommend": ["maketitle"]},
    "cvpr": {"required": ["title", "author", "abstract"], "recommend": ["maketitle"]},
    "beamer": {"required": ["title", "author"], "recommend": ["maketitle"]},
}

# A missing .sty is not fixed by adding \usepackage - the file is not there.
# These are real substitutions: the left package provides the same commands.
PACKAGE_SUBSTITUTES = {
    "subfigure": ("subcaption", "子图命令改为 subcaption 的 \\subfigure"),
    "subfig": ("subcaption", "同上，subfig 已停止维护"),
    "epsfig": ("graphicx", "\\includegraphics 已覆盖 epsfig 的用法"),
    "graphics": ("graphicx", "graphicx 是 graphics 的超集"),
    "times": ("mathptmx", "times 宏包已并入 psnfss/mathptmx"),
    "mathptmx2": ("mathptmx", ""),
    "ucs": ("inputenc", "utf8 输入用 inputenc 即可"),
    "fancyheadings": ("fancyhdr", "fancyheadings 已由 fancyhdr 取代"),
    "t1enc": ("fontenc", "用 \\usepackage[T1]{fontenc}"),
    "a4": ("geometry", "页面尺寸用 geometry 设置"),
    "a4wide": ("geometry", "页面尺寸用 geometry 设置"),
    "here": ("float", "\\begin{figure}[H] 需要 float 宏包"),
    "caption2": ("caption", "caption2 是 caption 的旧版"),
    "natbib2": ("natbib", ""),
    "amstex": ("amsmath", "amstex 已由 amsmath 取代"),
    "bm2": ("bm", ""),
    "xcolor2": ("xcolor", ""),
    "microtype2": ("microtype", ""),
    "textpos2": ("textpos", ""),
}

STANDARD_CLASSES = ("article", "report", "book", "letter", "beamer", "minimal",
                    "slides", "proc")

# Text width in TeX points, used to estimate whether a table overflows.
TEXT_WIDTH_PT = {
    "article": {10: 345.0, 11: 360.0, 12: 390.0},
    "report": {10: 345.0, 11: 360.0, 12: 390.0},
    "book": {10: 345.0, 11: 360.0, 12: 390.0},
    "ctexart": {10: 345.0, 11: 360.0, 12: 390.0},
    "revtex4-2": {10: 510.0},
    "elsarticle": {10: 468.0, 11: 468.0, 12: 468.0},
    "acmart": {10: 505.0},
    "IEEEtran": {10: 516.0},
    "beamer": {10: 307.0, 11: 307.0},
}
DEFAULT_TEXT_WIDTH_PT = 345.0
PAGE_TEXT_WIDTH_CM = 16.0


def macro_provider(name):
    """Which package is most likely to provide macro ``name``."""
    hits = [pkg for pkg, macs in PACKAGE_MACROS.items() if name in macs]
    return hits[0] if hits else None


def env_provider(name):
    return ENV_PROVIDERS.get(name)


def text_width_pt(docclass, size=10, twocolumn=False):
    table = TEXT_WIDTH_PT.get(docclass or "article") or {}
    pt = table.get(size) or table.get(10) or DEFAULT_TEXT_WIDTH_PT
    if twocolumn and docclass not in ("IEEEtran", "revtex4-2"):
        pt = pt * 0.47
    return pt

"""Detection of the things a translation is not allowed to lose.

The module is deliberately lexical. It finds numbers, units, citation markers,
figure/table/equation/section references, verbatim formula tokens and the
logical cues (negation, hedging, limiting, causal, concessive) in a source
paragraph, and it knows the Chinese forms that count as "kept" in the target.

What it can prove: the token survived. What it cannot prove: the sentence means
the same. checks.py states that boundary and review_queue.csv lists the
paragraphs where a human has to look.
"""

from __future__ import annotations

import re

# --------------------------------------------------------------------- numbers

_NUM_CORE = r"\d+(?:[.,]\d+)*"
NUMBER_RE = re.compile(r"(?<![\w.])" + _NUM_CORE + r"(?![\w])")
PERCENT_RE = re.compile(r"(?<![\w.])" + _NUM_CORE + r"\s*[%‰]")
RANGE_RE = re.compile(r"(?<![\w.])(" + _NUM_CORE + r")\s*[-\u2010-\u2015~]\s*(" + _NUM_CORE + r")(?![\w])")

_MONTHS = ("January February March April May June July August September "
           "October November December").split()

# A unit token is only accepted right after a number, so ordinary prose does not
# produce unit noise.
UNIT_TOKENS = [
    "%", "‰", "°C", "°F", "K", "kg", "g", "mg", "µg", "μg", "ng", "t",
    "m", "cm", "mm", "µm", "μm", "nm", "pm", "km", "Å", "A",
    "L", "mL", "µL", "μL", "dL", "s", "ms", "µs", "μs", "min", "h", "hr", "d",
    "Hz", "kHz", "MHz", "GHz", "eV", "keV", "MeV", "GeV", "TeV",
    "Pa", "kPa", "MPa", "GPa", "bar", "atm", "Torr", "mbar",
    "N", "kN", "mN", "J", "kJ", "MJ", "cal", "kcal", "W", "kW", "MW", "Wh", "kWh",
    "V", "mV", "kV", "A", "mA", "µA", "μA", "Ω", "kΩ", "MΩ", "ohm",
    "mol", "mmol", "µmol", "μmol", "nmol", "M", "mM", "µM", "μM", "nM", "wt%",
    "vol%", "at%", "ppm", "ppb", "Da", "kDa", "bp", "kbp", "kb", "nt",
    "rpm", "g/L", "mg/L", "µg/mL", "μg/mL", "mg/mL", "g/mol", "kJ/mol",
    "dB", "FPS", "FLOPs", "GB", "MB", "KB", "TB", "GB/s", "MB/s",
]
_UNIT_ALT = "|".join(sorted((re.escape(u) for u in UNIT_TOKENS), key=len, reverse=True))
UNIT_RE = re.compile(r"(?<![\w.])(" + _NUM_CORE + r")\s*(" + _UNIT_ALT + r")(?![\w])")

# --------------------------------------------------------------------- citations

CITATION_RE = re.compile(
    r"\[(\d{1,3}(?:\s*[,\u2013\u2014-]\s*\d{1,3})*)\]"
)
PAREN_CITATION_RE = re.compile(
    r"\(([A-Z][A-Za-z'\u2019-]+(?:\s+(?:et\s+al\.?|and\s+[A-Z][A-Za-z'\u2019-]+))?[^()]{0,40}?"
    r"(?:19|20)\d{2}[a-z]?(?:[;,]\s*(?:19|20)\d{2}[a-z]?)*)\)"
)

# --------------------------------------------------------------------- references

_REF_KINDS = {
    "figure": r"(?:Figures?|Figs?\.)",
    "table": r"(?:Tables?|Tabs?\.)",
    "equation": r"(?:Equations?|Eqs?\.)",
    "section": r"(?:Sections?|Secs?\.|\u00a7)",
    "algorithm": r"(?:Algorithms?|Algs?\.)",
    "appendix": r"(?:Appendix|Appendices|App\.)",
}
_REF_KIND_ALT = "|".join(_REF_KINDS.values())
REF_RE = re.compile(
    r"(?P<label>" + _REF_KIND_ALT + r")\s*\(?\s*(?P<num>[A-Z]?\d+(?:\.\d+)*[a-z]?|[IVX]+)\s*\)?",
    re.IGNORECASE,
)

# --------------------------------------------------------------------- formulas

FORMULA_PATTERNS = [
    re.compile(r"\b[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9{}]+"),          # d_model, attn_mask
    re.compile(r"\b[A-Za-z]\s*=\s*[-\u2212]?\d+(?:\.\d+)?"),        # h = 8
    re.compile(r"\bO\([^()]{1,24}\)"),                              # O(n^2)
    re.compile(r"[A-Za-z0-9)}\]]\s*\^\s*[A-Za-z0-9({[]+"),          # x^2
    re.compile(r"[∑∏∫∂∇√≈≤≥±∝∞∈∀∃][^\s]{0,12}"),                   # math symbols
    re.compile(r"\b(?:softmax|sigmoid|tanh|relu|argmax|argmin|logit|"
               r"cross-entropy|normalis(?:ed|ation)|normaliz(?:ed|ation))\b", re.I),
    re.compile(r"\\[A-Za-z]{2,}\{[^}]{0,20}\}"),                     # \frac{a}{b}
    re.compile(r"\b\d+(?:\.\d+)?\s*(?:×|x|\*)\s*10\s*\^?\s*[-\u2212]?\d+"),
]
FORMULA_WORDY = re.compile(r"^(?:softmax|sigmoid|tanh|relu|argmax|argmin|logit)$", re.I)

# --------------------------------------------------------------------- cues

NEGATION_EN = re.compile(
    r"\b(?:not|no|none|never|neither|nor|without|hardly|barely|scarcely|"
    r"cannot|can't|don't|doesn't|didn't|isn't|aren't|wasn't|weren't|won't|"
    r"fail(?:s|ed)?\s+to|unable\s+to|rather\s+than|instead\s+of|free\s+of|"
    r"lack(?:s|ed|ing)?\s+of|absence\s+of)\b", re.IGNORECASE)
NEGATION_ZH = re.compile(r"[不未无非否]|没有|缺乏|并非|而不是|无法|不能|难以|缺少")

HEDGE_EN = re.compile(
    r"\b(?:may|might|could|would|should|suggest(?:s|ed|ing)?|indicat(?:e|es|ed|ing)|"
    r"appear(?:s|ed)?|seem(?:s|ed)?|likely|unlikely|probably|probable|possibly|"
    r"perhaps|presumably|arguably|tend(?:s|ed)?\s+to|typically|generally|often|"
    r"sometimes|roughly|approximately|about|nearly|mostly|largely|in\s+most\s+cases|"
    r"to\s+our\s+knowledge|it\s+is\s+believed)\b", re.IGNORECASE)
HEDGE_ZH = re.compile(r"可能|或许|也许|似乎|看起来|大约|约|往往|通常|一般|倾向|"
                      r"表明|提示|暗示|猜测|推测|据我们所知|多数情况|大致|很可能")

LIMIT_EN = re.compile(
    r"\b(?:only|solely|merely|exclusively|except|unless|apart\s+from|other\s+than|"
    r"at\s+most|at\s+least|no\s+more\s+than|no\s+less\s+than|up\s+to|"
    r"limited\s+to|restricted\s+to|just\s+\w+)\b", re.IGNORECASE)
LIMIT_ZH = re.compile(r"仅|只|仅限|除|除非|至多|至少|不超过|不少于|局限|专门|唯一|唯一")

CAUSAL_EN = re.compile(
    r"\b(?:because|since|due\s+to|owing\s+to|therefore|thus|hence|consequently|"
    r"as\s+a\s+result|so\s+that|leading\s+to|leads?\s+to|result(?:s|ed)?\s+in|"
    r"thereby|accordingly)\b", re.IGNORECASE)
CAUSAL_ZH = re.compile(r"因为|由于|因此|所以|从而|导致|因而|鉴于|结果|致使|进而|故")

CONCESSIVE_EN = re.compile(
    r"\b(?:although|though|even\s+though|while|whereas|despite|in\s+spite\s+of|"
    r"nevertheless|nonetheless|however|but)\b", re.IGNORECASE)
CONCESSIVE_ZH = re.compile(r"虽然|尽管|但|然而|不过|却|即使|即便|相反|相比之下")

CUES = {
    "negation": (NEGATION_EN, NEGATION_ZH),
    "hedge": (HEDGE_EN, HEDGE_ZH),
    "limit": (LIMIT_EN, LIMIT_ZH),
    "causal": (CAUSAL_EN, CAUSAL_ZH),
    "concessive": (CONCESSIVE_EN, CONCESSIVE_ZH),
}

# --------------------------------------------------------------------- normalisation

_FW_DIGITS = str.maketrans("０１２３４５６７８９．，％", "0123456789.,%")
_MINUS = str.maketrans({"−": "-", "–": "-", "—": "-", "﹣": "-", "－": "-"})


def normalise(text):
    return (text or "").translate(_FW_DIGITS).translate(_MINUS)


def number_value(raw):
    """'1,000' -> '1000'; '3.10' -> '3.10' (trailing zeros kept, as written)."""
    raw = normalise(raw).replace(",", "").replace(" ", "")
    return raw


_ZH_DIGITS = "零一二三四五六七八九"


def _zh_int(n):
    """Chinese reading of 0..9999, used to accept 一千 for 1,000."""
    if n < 0:
        return ""
    if n < 10:
        return _ZH_DIGITS[n]
    if n < 20:
        return "十" + (_ZH_DIGITS[n % 10] if n % 10 else "")
    if n < 100:
        return _ZH_DIGITS[n // 10] + "十" + (_ZH_DIGITS[n % 10] if n % 10 else "")
    if n < 1000:
        rest = n % 100
        head = _ZH_DIGITS[n // 100] + "百"
        if rest == 0:
            return head
        if rest < 10:
            return head + "零" + _ZH_DIGITS[rest]
        return head + _zh_int(rest)
    if n < 10000:
        rest = n % 1000
        head = _ZH_DIGITS[n // 1000] + "千"
        if rest == 0:
            return head
        if rest < 100:
            return head + "零" + _zh_int(rest)
        return head + _zh_int(rest)
    return ""


def number_forms(value):
    """All textual forms that count as 'this number is present'."""
    forms = {value}
    trimmed = value
    if "." in value:
        trimmed = value.rstrip("0").rstrip(".")
        forms.add(trimmed)
    # 1000 -> 1,000 as written in English sources
    try:
        as_int = int(trimmed)
        if as_int >= 1000:
            forms.add("{:,}".format(as_int))
        zh = _zh_int(as_int)
        if zh:
            forms.add(zh)
            if 10 <= as_int <= 99:
                forms.add("两" + zh[1:]) if zh.startswith("二") else None
    except (TypeError, ValueError):
        pass
    if "." in value:
        head, _, tail = value.partition(".")
        try:
            if int(head) and tail:
                forms.add(head + "点" + "".join(_ZH_DIGITS[int(c)] for c in tail if c.isdigit()))
        except (TypeError, ValueError):
            pass
    return {f for f in forms if f}


def present_number(text, value):
    text = normalise(text)
    for form in number_forms(value):
        if not form:
            continue
        if re.search(r"(?<![\d.])" + re.escape(form) + r"(?![\d])", text):
            return True
    return False


# --------------------------------------------------------------------- extraction

def _collect(pattern, text, kind, groups=True):
    out = []
    for m in pattern.finditer(text):
        raw = m.group(0)
        out.append({"type": kind, "raw": raw, "start": m.start(), "end": m.end()})
    return out


def ref_kind(label):
    label = label.lower()
    if label.startswith("fig"):
        return "figure"
    if label.startswith("tab"):
        return "table"
    if label.startswith("eq"):
        return "equation"
    if label.startswith("sec") or label == "\u00a7":
        return "section"
    if label.startswith("alg"):
        return "algorithm"
    return "appendix"


def ref_forms(kind, num):
    """Chinese and English renderings that count as the reference being kept."""
    num = num.strip()
    if kind == "figure":
        bases = ["图", "Fig", "Figure", "附图"]
    elif kind == "table":
        bases = ["表", "Tab", "Table"]
    elif kind == "equation":
        bases = ["式", "公式", "Eq", "Equation"]
    elif kind == "section":
        bases = ["节", "§", "Sec", "Section", "部分"]
    elif kind == "algorithm":
        bases = ["算法", "Algorithm", "Alg"]
    else:
        bases = ["附录", "Appendix", "App"]
    forms = []
    for base in bases:
        forms.append(base + num)
        forms.append(base + " " + num)
        forms.append(base + "(" + num + ")")
        forms.append(base + " (" + num + ")")
    if kind in ("section", "equation"):
        forms.append("第" + num + "节")
        forms.append("第 " + num + " 节")
        forms.append("第(" + num + ")式")
        forms.append("第（" + num + "）式")
        forms.append("(" + num + ")")
        forms.append("（" + num + "）")
    return forms


def extract_marks(text, sentences=None):
    """All protected marks of one paragraph."""
    text = text or ""
    norm = normalise(text)
    citations = []
    for m in CITATION_RE.finditer(norm):
        ids = re.findall(r"\d{1,3}", m.group(1))
        citations.append({"raw": m.group(0), "ids": ids,
                          "start": m.start(), "end": m.end()})
    for m in PAREN_CITATION_RE.finditer(text):
        citations.append({"raw": m.group(0), "ids": [],
                          "key": re.sub(r"\s+", " ", m.group(1)).strip().lower(),
                          "start": m.start(), "end": m.end(), "kind": "author-year"})
    citation_spans = [(c["start"], c["end"]) for c in citations]

    def in_citation(position):
        return any(start <= position < end for start, end in citation_spans)

    numbers = []
    seen = set()
    for m in PERCENT_RE.finditer(norm):
        value = number_value(m.group(0).rstrip("%‰ ").strip())
        key = (value, "%")
        if key not in seen:
            seen.add(key)
            numbers.append({"raw": m.group(0), "value": value, "unit": "%",
                            "start": m.start(), "end": m.end()})
    for m in NUMBER_RE.finditer(norm):
        if in_citation(m.start()):
            continue
        value = number_value(m.group(0))
        if (value, "") in seen or (value, "%") in seen:
            continue
        # skip numbers that are part of a reference label (handled separately)
        prefix = norm[max(0, m.start() - 4):m.start()].lower()
        suffix = norm[m.end():m.end() + 2]
        if re.search(r"(fig|tab|eq|sec|alg|app)\s*\.?\s*\(?$", prefix):
            continue
        if re.match(r"^\s*\.\s*\d", suffix):  # 3.1 handled as one number
            continue
        seen.add((value, ""))
        numbers.append({"raw": m.group(0), "value": value, "unit": "",
                        "start": m.start(), "end": m.end()})
    units = []
    for m in UNIT_RE.finditer(norm):
        if in_citation(m.start()):
            continue
        units.append({"raw": m.group(0), "value": number_value(m.group(1)),
                      "unit": m.group(2), "start": m.start(), "end": m.end()})
    refs = []
    for m in REF_RE.finditer(norm):
        kind = ref_kind(m.group("label"))
        num = m.group("num").strip()
        refs.append({"raw": m.group(0), "kind": kind, "num": num,
                     "start": m.start(), "end": m.end()})
    formulas = []
    fseen = set()
    for pattern in FORMULA_PATTERNS:
        for m in pattern.finditer(text):
            raw = m.group(0).strip()
            if not raw or raw.lower() in fseen:
                continue
            if FORMULA_WORDY.match(raw):
                raw = raw.lower()
            if len(raw) < 3:
                continue
            fseen.add(raw.lower())
            formulas.append({"raw": raw, "start": m.start(), "end": m.end()})
    cues = {}
    for name, (en_re, zh_re) in CUES.items():
        hits = [m.group(0) for m in en_re.finditer(text)]
        cues[name] = {"en": hits, "count": len(hits)}
    return {
        "numbers": numbers,
        "units": units,
        "citations": citations,
        "refs": refs,
        "formulas": formulas,
        "cues": cues,
    }


def cue_in_target(name, target):
    """True when the target carries at least one cue of the same class."""
    en_re, zh_re = CUES[name]
    return bool(zh_re.search(target or "") or en_re.search(target or ""))


def citation_in_target(citation, target):
    target = normalise(target or "")
    if citation.get("kind") == "author-year":
        key = citation.get("key") or ""
        year = re.search(r"(19|20)\d{2}", key)
        if not year:
            return True
        return year.group(0) in target
    for cid in citation.get("ids") or []:
        if re.search(r"[\[\(（［]\s*(?:[\d,\s-]*[\s,])?" + re.escape(cid) + r"\s*[\]\)）］]", target):
            return True
        if re.search(r"[\[\(（［][^\]\)）］]{0,40}\b" + re.escape(cid) + r"\b[^\]\)）］]{0,40}[\]\)）］]", target):
            return True
    return False


def ref_in_target(ref, target):
    target = normalise(target or "")
    for form in ref_forms(ref["kind"], ref["num"]):
        if form in target:
            return True
    num = re.escape(ref["num"])
    # a bare number right after a Chinese class label is also a match
    zh_label = {"figure": "图", "table": "表", "equation": "式",
                "section": "节", "algorithm": "算法", "appendix": "附录"}[ref["kind"]]
    return re.search(re.escape(zh_label) + r"\s*\(?\s*" + num, target) is not None


def formula_in_target(formula, target):
    raw = formula["raw"]
    target = target or ""
    if raw in target:
        return True
    if raw.lower() in target.lower():
        return True
    # subscript form: d_model may be written dmodel or d_{model}
    simplified = re.sub(r"[_\s{}]", "", raw)
    if simplified and simplified.lower() in re.sub(r"[_\s{}]", "", target).lower():
        return True
    return False

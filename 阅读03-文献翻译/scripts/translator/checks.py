"""Automated translation checks.

A translation can read beautifully and still be wrong for a reviewer: a dropped
``[13]``, a ``N = 6`` that became ``N``, a negation that vanished, a figure
number that moved. These checks are deliberately mechanical and conservative —
each one is a string test with a stated rule, so a reviewer can see why it fired.

Severity
--------
``error``  the unit is not acceptable as a checked translation
``warn``   a human should look; the rule has known blind spots
``info``   recorded for completeness, never fails a unit
"""

from __future__ import annotations

import re

from . import util

ERROR = "error"
WARN = "warn"
INFO = "info"


class Issue(object):
    __slots__ = ("kind", "severity", "unit_id", "detail", "expected", "found")

    def __init__(self, kind, severity, unit_id, detail, expected=None, found=None):
        self.kind = kind
        self.severity = severity
        self.unit_id = unit_id
        self.detail = detail
        self.expected = expected
        self.found = found

    def to_dict(self):
        d = {"kind": self.kind, "severity": self.severity,
             "unit_id": self.unit_id, "detail": self.detail}
        if self.expected is not None:
            d["expected"] = self.expected
        if self.found is not None:
            d["found"] = self.found
        return d

    def __repr__(self):  # pragma: no cover - debugging aid
        return "<%s %s unit=%s %s>" % (self.severity, self.kind, self.unit_id, self.detail)


# ---------------------------------------------------------------------------
# language-specific rule tables
# ---------------------------------------------------------------------------

NEGATION_CUES = {
    "zh": ["\u4e0d", "\u6ca1", "\u65e0", "\u672a", "\u975e", "\u5426", "\u7981"],
    "en": [r"\bnot\b", r"\bno\b", r"\bnever\b", r"\bnone\b", r"\bwithout\b",
           r"\bcannot\b", r"\bnor\b", r"\bneither\b", r"\bfails?\b",
           r"\bun(?:able|likely)\b"],
}
NEGATION_EXTRA_ZH = ["\u65e0\u6cd5", "\u4e0d\u80fd", "\u4e0d\u53ef", "\u5e76\u975e",
                     "\u4e0d\u662f", "\u6ca1\u6709", "\u4e0d\u4f1a"]

# "only / except / at most / however" style limits and contrasts
LIMIT_CUES = {
    "zh": ["\u4ec5", "\u53ea", "\u9664", "\u4f8b\u5916", "\u6700\u591a",
           "\u81f3\u5c11", "\u4e0d\u8d85\u8fc7", "\u4f46", "\u7136\u800c",
           "\u867d\u7136", "\u5c3d\u7ba1"],
    "en": [r"\bonly\b", r"\bexcept\b", r"\bunless\b", r"\bat most\b",
           r"\bat least\b", r"\bup to\b", r"\bhowever\b", r"\balthough\b",
           # ``while`` only reads as a contrast mid-sentence ("..., while ...");
           # "work performed while at Google" is temporal and would be a false hit
           r"(?:^|,\s*)while\b", r"\bwhereas\b", r"\bno more than\b",
           r"\brather than\b", r"\bin contrast\b"],
}

REF_MARKERS = {
    "zh": {
        "figure": ["\u56fe"],
        "table": ["\u8868"],
        "equation": ["\u5f0f", "\u516c\u5f0f"],
        "section": ["\u8282", "\u7ae0\u8282"],
        "appendix": ["\u9644\u5f55"],
        "algorithm": ["\u7b97\u6cd5"],
        "chapter": ["\u7ae0"],
        "theorem": ["\u5b9a\u7406"],
        "lemma": ["\u5f15\u7406"],
    },
    "en": {
        "figure": ["Figure", "Fig."],
        "table": ["Table"],
        "equation": ["Equation", "Eq."],
        "section": ["Section", "Sec."],
        "appendix": ["Appendix"],
        "algorithm": ["Algorithm"],
        "chapter": ["Chapter"],
        "theorem": ["Theorem"],
        "lemma": ["Lemma"],
    },
}

REF_PATTERNS = [
    (r"\b(?:Figure|Fig\.)\s*(\d+[A-Za-z]?)", "figure"),
    (r"\b(?:Table|Tab\.)\s*(\d+[A-Za-z]?)", "table"),
    (r"\b(?:Equation|Eq\.)\s*\(?(\d+[A-Za-z]?)\)?", "equation"),
    (r"\b(?:Section|Sec\.)\s*(\d+(?:\.\d+)*)", "section"),
    (r"\bAppendix\s+([A-Z]\d?)", "appendix"),
    (r"\bAlgorithm\s+(\d+)", "algorithm"),
    (r"\bTheorem\s+(\d+)", "theorem"),
]

CITATION_RE = re.compile(r"\[\s*\d+(?:\s*[,\u2013\-]\s*\d+)*\s*\]")
# ``31st`` counts as 31, but ``tensor2tensor`` is not a number.
NUM_RE = re.compile(
    r"(?<![A-Za-z\u4e00-\u9fff])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)"
    r"(?:st|nd|rd|th)?(?![A-Za-z])")
# Units that are unambiguous in running text. Single letters (m, s, g, K, M, B)
# are deliberately excluded: "2 Method" and "3 GPU" would fire every time.
UNIT_SUFFIX_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(%|\u2030|GB|MB|KB|TB|GiB|MiB|ms|\u00b5s|ns|min|h|Hz|kHz|MHz|GHz|"
    r"mm|cm|km|kg|mg|\u00b0C|dB|bp|FLOPS|FLOPs|TFLOPs|GFLOPs|x|times)(?![A-Za-z0-9])")
FORMULA_TOKEN_RE = re.compile(
    r"[A-Za-z]\w*_[A-Za-z0-9{]+|\^\{?[-+]?\d+\}?|[A-Za-z]\s*=\s*[-+]?\d+(?:\.\d+)?"
    r"|\u2200|\u2203|\u2211|\u220f|\u221a|\u2264|\u2265|\u2260|\u2248|\u221d|\u00b1")

# math-ish inline tokens worth protecting verbatim
MATH_SYMBOLS = "\u03b1\u03b2\u03b3\u03b4\u03b5\u03b7\u03b8\u03bb\u03bc\u03c3\u03c4\u03c6\u03c9"


def _cue_count(cues, text, lang):
    n = 0
    for cue in cues:
        if lang == "zh":
            n += text.count(cue)
        else:
            n += len(re.findall(cue, text))
    return n


def negation_count(text, lang):
    lang = "zh" if lang.startswith("zh") else "en"
    if lang == "zh":
        n = _cue_count(NEGATION_CUES["zh"], text, "zh")
        n += sum(text.count(c) for c in NEGATION_EXTRA_ZH) * 0.5
        return int(n)
    return _cue_count(NEGATION_CUES["en"], text, "en")


def limit_count(text, lang):
    lang = "zh" if lang.startswith("zh") else "en"
    return _cue_count(LIMIT_CUES[lang], text, lang)


def normalise_number(token):
    t = token.replace(",", "")
    try:
        if "." in t:
            return str(float(t)).rstrip("0").rstrip(".") if "." in str(float(t)) else str(float(t))
        return str(int(t))
    except Exception:
        return t


def extract_numbers(text):
    """Multiset of numbers in a string, normalised (1,000 -> 1000, 1.50 -> 1.5)."""
    out = []
    for m in NUM_RE.finditer(text or ""):
        out.append(normalise_number(m.group(1)))
    return out


def extract_units_measures(text):
    return [m.group(0).replace(" ", "") for m in UNIT_SUFFIX_RE.finditer(text or "")]


def extract_citations(text):
    return [re.sub(r"\s+", "", m.group(0)) for m in CITATION_RE.finditer(text or "")]


def extract_refs(text):
    """Return ``[(kind, number_or_letter), ...]`` for figure/table/section refs."""
    out = []
    for pattern, kind in REF_PATTERNS:
        for m in re.finditer(pattern, text or ""):
            out.append((kind, m.group(1)))
    return out


def extract_formula_tokens(text):
    return util.unique_preserve([m.group(0).strip() for m in FORMULA_TOKEN_RE.finditer(text or "")])


# ---------------------------------------------------------------------------
# target-side helpers
# ---------------------------------------------------------------------------


def ref_present(target_text, kind, number, target_lang):
    """Is ``Figure 2`` rendered as a Chinese/English figure reference to 2?"""
    lang = "zh" if target_lang.startswith("zh") else "en"
    markers = REF_MARKERS[lang].get(kind) or REF_MARKERS[lang].get("section")
    if not markers:
        return True
    num = re.escape(number)
    if lang == "zh":
        for marker in markers:
            # 图 2 / 图2 / 图 2(a) / 第 2 节 / 式 (3)
            if re.search(re.escape(marker) + r"\s*[\(\uff08]?\s*" + num + r"(?![\d.])",
                         target_text):
                return True
        if re.search(r"\u7b2c\s*" + num + r"\s*(?:\u8282|\u7ae0|\u6bb5)", target_text):
            return True
        return False
    for marker in markers:
        if re.search(re.escape(marker) + r"\s*[\(\uff08]?\s*" + num + r"(?![\d.])",
                     target_text, re.IGNORECASE):
            return True
    return False


def citation_present(target_text, citation, target_lang):
    """Citation brackets must survive translation (numbers may not be localised)."""
    compact = re.sub(r"\s+", "", target_text)
    if citation in compact:
        return True
    inner = citation.strip("[]")
    numbers = [n for n in re.split(r"[,\u2013\-]", inner) if n.strip()]
    # accept "[13]" turned into "文献[13]" or "13]"? keep it strict but allow
    # the bracket style to change to full-width brackets
    if "[" + inner + "]" in target_text:
        return True
    if "\uff3b" + inner + "\uff3d" in target_text:
        return True
    for n in numbers:
        if not re.search(r"(?<![\d.])" + re.escape(n.strip()) + r"(?![\d.])", target_text):
            return False
    return bool(numbers)


def number_present(target_text, number):
    if not number:
        return True
    for m in NUM_RE.finditer(target_text or ""):
        if normalise_number(m.group(1)) == number:
            return True
    return False


# ---------------------------------------------------------------------------
# per-unit check
# ---------------------------------------------------------------------------


def check_unit(unit, target_text, terms=None, target_lang="zh", policy=None):
    """Run every mechanical check for one unit.

    Returns ``(issues, stats)`` where stats is the compact per-unit record stored
    in ``result.json``.
    """
    issues = []
    src = unit.text or ""
    tgt = target_text or ""
    policy = policy or unit.policy
    lang = "zh" if target_lang.startswith("zh") else "en"
    verbatim = policy == "verbatim"

    stats = {
        "policy": policy,
        "translated": bool(tgt.strip()),
        "numbers_ok": None, "citations_ok": None, "refs_ok": None,
        "negation_ok": None, "glossary_ok": None,
        "length_ratio": None,
    }

    if not tgt.strip():
        if verbatim:
            issues.append(Issue("missing_translation", ERROR, unit.id,
                                "no translation and no verbatim copy", expected=src[:120]))
        else:
            issues.append(Issue("missing_translation", ERROR, unit.id,
                                "unit has no translation", expected=src[:120]))
        stats["numbers_ok"] = stats["citations_ok"] = False
        stats["refs_ok"] = stats["negation_ok"] = stats["glossary_ok"] = False
        return issues, stats

    # --- numbers -----------------------------------------------------------
    src_numbers = extract_numbers(src)
    tgt_numbers = extract_numbers(tgt)
    missing = _multiset_missing(src_numbers, tgt_numbers)
    extra = _multiset_missing(tgt_numbers, src_numbers)
    stats["numbers_ok"] = not missing
    if missing:
        issues.append(Issue("number_missing", ERROR, unit.id,
                            "number(s) in the source are missing from the translation",
                            expected=missing[:10], found=None))
    if extra:
        issues.append(Issue("number_extra", WARN, unit.id,
                            "number(s) appear in the translation but not in the source "
                            "(could be a legitimate numeral, e.g. 第一)", expected=None,
                            found=extra[:10]))

    # --- units / measures --------------------------------------------------
    src_measures = extract_units_measures(src)
    tgt_measures = extract_units_measures(tgt)
    lost_measures = _multiset_missing(src_measures, tgt_measures)
    if lost_measures:
        issues.append(Issue("unit_missing", WARN, unit.id,
                            "measurement with a unit may have lost its unit or value",
                            expected=lost_measures[:8]))

    # --- citations ---------------------------------------------------------
    src_cites = extract_citations(src)
    stats["citations_ok"] = True
    if src_cites:
        bad = [c for c in util.unique_preserve(src_cites) if not citation_present(tgt, c, lang)]
        stats["citations_ok"] = not bad
        if bad:
            issues.append(Issue("citation_missing", ERROR, unit.id,
                                "citation marker(s) not preserved", expected=bad[:8]))

    # --- cross references --------------------------------------------------
    src_refs = extract_refs(src)
    stats["refs_ok"] = True
    if src_refs and not verbatim:
        bad_refs = [(k, n) for k, n in util.unique_preserve(src_refs)
                    if not ref_present(tgt, k, n, lang)]
        stats["refs_ok"] = not bad_refs
        if bad_refs:
            issues.append(Issue("ref_missing", WARN, unit.id,
                                "figure/table/section reference not found in the translation",
                                expected=["%s %s" % kn for kn in bad_refs[:8]]))

    # --- formula tokens ----------------------------------------------------
    src_formula = extract_formula_tokens(src)
    lost_formula = [f for f in src_formula if f and f not in tgt]
    if lost_formula and not verbatim:
        sev = WARN if len(lost_formula) <= 3 else ERROR
        issues.append(Issue("formula_token_missing", sev, unit.id,
                            "math token(s) not carried over verbatim",
                            expected=lost_formula[:8]))

    # --- negation ----------------------------------------------------------
    src_neg = negation_count(src, unit.src_lang or "en")
    tgt_neg = negation_count(tgt, lang)
    stats["negation_ok"] = True
    if src_neg and not tgt_neg:
        stats["negation_ok"] = False
        issues.append(Issue("negation_missing", ERROR if src_neg >= 2 else WARN, unit.id,
                            "source has %d negation cue(s); translation has none" % src_neg))
    elif src_neg and tgt_neg and abs(src_neg - tgt_neg) > max(2, src_neg):
        issues.append(Issue("negation_count", WARN, unit.id,
                            "negation cue count differs a lot (source %d, target %d)"
                            % (src_neg, tgt_neg)))

    # --- limits / contrast -------------------------------------------------
    src_lim = limit_count(src, unit.src_lang or "en")
    tgt_lim = limit_count(tgt, lang)
    if src_lim and not tgt_lim and not verbatim:
        issues.append(Issue("limitation_missing", WARN, unit.id,
                            "a limiting or contrastive cue (only/except/however/...) "
                            "may have been dropped (source %d, target 0)" % src_lim))

    # --- untranslated ------------------------------------------------------
    if not verbatim and util.norm_key(tgt) == util.norm_key(src) and len(src) > 25:
        issues.append(Issue("not_translated", ERROR, unit.id,
                            "target is identical to the source"))
    if lang == "zh" and not verbatim:
        cjk = len(re.findall(r"[\u4e00-\u9fff]", tgt))
        if cjk == 0 and len(src) > 40:
            issues.append(Issue("no_target_script", ERROR, unit.id,
                                "translation contains no Chinese characters"))
        elif util.ascii_letter_ratio(tgt) > 0.6 and len(src) > 80:
            issues.append(Issue("mostly_untranslated", WARN, unit.id,
                                "translation is still mostly Latin letters"))

    # --- length ratio ------------------------------------------------------
    src_len = max(1, unit.n_words or len(src.split()))
    tgt_len = len(re.sub(r"\s+", "", tgt))
    ratio = round(tgt_len / src_len, 2)
    stats["length_ratio"] = ratio
    if not verbatim and len(src) > 60:
        lo, hi = (0.8, 3.4) if lang == "zh" else (0.25, 2.6)
        if ratio < lo:
            issues.append(Issue("too_short", WARN, unit.id,
                                "translation looks much shorter than the source (%.2f)" % ratio,
                                expected=">= %.1f" % lo))
        elif ratio > hi:
            issues.append(Issue("too_long", WARN, unit.id,
                                "translation looks much longer than the source (%.2f)" % ratio,
                                expected="<= %.1f" % hi))

    # --- source quality (reported, never silently repaired) ---------------
    welds = util.find_hyphen_joins(src)
    if welds:
        issues.append(Issue("source_hyphen_join", WARN, unit.id,
                            "the extraction welded words that a line-end hyphen split; "
                            "read them from context before translating",
                            expected=welds[:6]))

    # --- glossary (per-term is checked globally, this is a local reminder) --
    stats["glossary_ok"] = True
    return issues, stats


def _multiset_missing(expected, found):
    """Items of ``expected`` not covered by ``found`` (multiset difference)."""
    pool = list(found)
    missing = []
    for item in expected:
        if item in pool:
            pool.remove(item)
        else:
            missing.append(item)
    return missing


def check_table(unit, target_text):
    """Tables must keep their shape; numeric cells must survive."""
    from .units import parse_markdown_table

    issues = []
    meta = unit.meta or {}
    src_rows = parse_markdown_table(unit.text)
    tgt_rows = parse_markdown_table(target_text)
    if src_rows is None:
        return issues
    if tgt_rows is None:
        issues.append(Issue("table_shape", ERROR, unit.id,
                            "translated table is not a Markdown table any more"))
        return issues
    if len(src_rows) != len(tgt_rows):
        issues.append(Issue("table_row_count", ERROR, unit.id,
                            "table row count changed",
                            expected=len(src_rows), found=len(tgt_rows)))
    src_cols = max(len(r) for r in src_rows)
    tgt_cols = max(len(r) for r in tgt_rows)
    if src_cols != tgt_cols:
        issues.append(Issue("table_col_count", ERROR, unit.id,
                            "table column count changed", expected=src_cols, found=tgt_cols))
    # numeric cells preserved
    src_nums = []
    for row in src_rows:
        for cell in row:
            src_nums.extend(extract_numbers(cell))
    tgt_nums = []
    for row in tgt_rows:
        for cell in row:
            tgt_nums.extend(extract_numbers(cell))
    missing = _multiset_missing(src_nums, tgt_nums)
    if missing:
        issues.append(Issue("table_numbers", ERROR, unit.id,
                            "numeric cells lost values", expected=missing[:10]))
    # citation markers in the table body
    return issues

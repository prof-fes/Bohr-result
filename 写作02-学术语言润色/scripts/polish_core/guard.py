"""Edit guard: what a polish is NOT allowed to change.

The whole value of this skill sits in one property: a revision may look better
but must still say the same thing. So every edit -- whether it came from a rule
or from a model draft -- is measured against the original sentence on the
dimensions where an innocent-looking rewrite silently misrepresents science:

    numbers, units, citations, figure/table targets, inline math, markup
    claim strength (hedges, intensifiers, attenuators)
    negation, quantifiers, modality class
    causal vs. correlational framing
    how much of the original content survives, and how much is new

A *hard* violation means the revision is reverted and the reason is recorded.
A *soft* finding is kept but surfaced for a human.
"""

from __future__ import annotations

import re

from .textutil import content_signature, coverage, novelty, word_count

# ==========================================================================
# Claim strength
# ==========================================================================

# Ordered strongest -> weakest. A revision may not move between grades.
HEDGES: list[tuple[int, str, list[str]]] = [
    (5, "absolute", [
        r"\bundoubtedly\b", r"\bunquestionably\b", r"\bindisputably\b",
        r"\bincontrovertibly\b", r"\bcertainly\b", r"\bdefinitely\b",
        r"\babsolutely\b", r"\bunambiguously\b", r"\bconclusively\b",
        r"\buniversally\b", r"\balways\b", r"\bnever\b", r"\bproves?\b",
        r"\bwill prove\b", r"\bguarantee[sd]?\b", r"\binevitably\b",
        r"毫无疑问", r"毋庸置疑", r"必然", r"必将", r"绝对", r"一定",
        r"始终", r"从来", r"永远",
    ]),
    (4, "strong-claim", [
        r"\bdemonstrat(?:e|es|ed|ing)\b", r"\bestablish(?:es|ed|ing)?\b",
        r"\bconfirm(?:s|ed|ing)?\b", r"\bshow(?:s|ed|n)?\b", r"\bshows?\b",
        r"\bwe find\b", r"\bwe found\b", r"\bwe show\b", r"\bwe demonstrate\b",
        r"\bshowed that\b", r"\bit is clear that\b", r"\bclearly\b",
        r"\bprove[sd]?\b", r"\bverif(?:y|ies|ied)\b", r"\bes tablish\b",
        r"证明", r"证实", r"表明", r"显示", r"说明", r"揭示", r"确定了",
    ]),
    (3, "moderate", [
        r"\bindicat(?:e|es|ed|ing)\b", r"\bsuggest(?:s|ed|ing)?\b",
        r"\bimpl(?:y|ies|ied)\b", r"\bobserv(?:e|es|ed|ing)\b",
        r"\breport(?:s|ed|ing)?\b", r"\bfind(?:s|ing)?\b", r"\bfound that\b",
        r"\bis consistent with\b", r"\bare consistent with\b",
        r"\bis compatible with\b", r"\bwe conclude\b", r"\bconclusion\b",
        r"提示", r"暗示", r"意味着", r"观察到", r"发现", r"报告", r"结论",
    ]),
    (2, "weak", [
        r"\bmay\b", r"\bmight\b", r"\bcould\b", r"\blikely\b",
        r"\bprobably\b", r"\bpresumably\b", r"\bplausibl[ey]\b",
        r"\bar guably\b", r"\bseemingly\b", r"\btends? to\b", r"\btended to\b",
        r"\bin our view\b", r"\bwe suspect\b", r"\bwe hypothesi[sz]e\b",
        r"可能", r"或许", r"也许", r"倾向于", r"很可能会", r"大概",
    ]),
    (1, "very-weak", [
        r"\bappears? to\b", r"\bappeared to\b", r"\bseems? to\b",
        r"\bseemed to\b", r"\bpossibly\b", r"\bpotentially\b",
        r"\bin principle\b", r"\bpreliminar(?:y|ily)\b", r"\btentatively\b",
        r"\bto our knowledge\b", r"\bif anything\b", r"\bat best\b",
        r"\bcannot exclude\b", r"\bcannot rule out\b",
        r"似乎", r"似乎表明", r"有待", r"尚需", r"初步", r"据我们所知",
    ]),
]

INTENSIFIERS = [
    r"\bsignificantly\b", r"\bsubstantially\b", r"\bmarkedly\b",
    r"\bconsiderably\b", r"\bdramatically\b", r"\brobustly\b",
    r"\bstrongly\b", r"\bgreatly\b", r"\bnotably\b", r"\bremarkably\b",
    r"\bhighly\b", r"\bobviously\b", r"\bclearly\b", r"\bdecidedly\b",
    r"\bentirely\b", r"\bcompletely\b", r"\btotally\b",
    # "far" alone is temporal ("so far") as often as it is intensive, so only
    # the comparative pattern counts as an intensifier.
    r"\bfar (?:more|less|higher|lower|greater|better|worse|fewer|larger|smaller)\b",
    r"显著", r"明显", r"大幅", r"极大", r"强烈", r"非常", r"极为", r"相当",
    r"尤为", r"尤其",
]

ATTENUATORS = [
    r"\bslightly\b", r"\bmarginally\b", r"\bsomewhat\b", r"\bmodestly\b",
    r"\bpartially\b", r"\bpartly\b", r"\bweakly\b", r"\bmildly\b",
    r"\bonly\b", r"\bmerely\b", r"\bjust\b", r"\bbarely\b", r"\bnarrowly\b",
    r"\ba bit\b", r"\ba little\b", r"\btiny bit\b",
    r"略微", r"稍有", r"略显", r"部分", r"仅", r"只", r"勉强", r"有点儿",
]

# ==========================================================================
# Negation
# ==========================================================================

NEGATIONS_EN = [
    r"\bnot\b", r"\bn't\b", r"\bno\b", r"\bnever\b", r"\bnone\b",
    r"\bnothing\b", r"\bnobody\b", r"\bneither\b", r"\bnor\b",
    r"\bcannot\b", r"\bwithout\b", r"\bfail(?:s|ed|ing)? to\b",
    r"\black(?:s|ed|ing)?\b", r"\babsent\b", r"\bunable\b",
    r"\binsufficient\b", r"\birrespective\b", r"\brather than\b",
    r"\bdoes not\b", r"\bdo not\b", r"\bdid not\b",
]

# Counted as characters, not as tokens. Chinese negation is a closed class of
# single characters and any reordering that changes the count changes scope.
NEGATION_ZH_CHARS = {"不": r"不", "未": r"未", "无": r"无", "没": r"没", "非": r"非", "勿": r"勿"}

# ==========================================================================
# Quantifiers
# ==========================================================================

QUANTIFIER_LEVELS: list[tuple[int, str, list[str]]] = [
    (0, "none", [r"\bnone\b", r"\bno one\b", r"\bno\b", r"\bnothing\b", r"没有", r"无", r"零"]),
    (1, "few", [r"\bfew\b", r"\bhardly\b", r"\bscarcely\b", r"\brarely\b",
                r"\bseldom\b", r"\boccasionally\b", r"极少", r"很少", r"罕见", r"少数"]),
    (2, "some", [r"\bsome\b", r"\bseveral\b", r"\ba few\b", r"\ba handful of\b",
                 r"\bpart of\b", r"一些", r"若干", r"部分", r"某些"]),
    (3, "many", [r"\bmany\b", r"\bmuch\b", r"\bmost\b", r"\bmajority\b",
                 r"\bnumerous\b", r"\bwidely\b", r"\ba lot of\b", r"\blots of\b",
                 r"\bplenty of\b", r"\balot\b",
                 r"许多", r"大量", r"多数", r"大多数", r"很多"]),
    (4, "nearly-all", [r"\balmost all\b", r"\bnearly all\b", r"\bvirtually all\b",
                       r"\bthe vast majority\b", r"几乎所有", r"绝大部分"]),
    (5, "all", [r"\ball\b", r"\bevery\b", r"\beach\b", r"\bany\b", r"\bentire\b",
                r"\bwhole\b", r"\buniversal\b", r"所有", r"全部", r"每个", r"任何",
                r"一切", r"逐一"]),
    (6, "exclusive", [r"\bonly\b", r"\bsolely\b", r"\bexclusively\b", r"\bsingle\b",
                      r"\bunique\b", r"唯一", r"仅", r"只"]),
]

# ==========================================================================
# Causal framing
# ==========================================================================

CAUSAL_CLASSES: dict[str, list[str]] = {
    "causal": [
        r"\bcaus(?:e|es|ed|ing)\b", r"\blead(?:s|ing)? to\b", r"\bled to\b",
        r"\bresult(?:s|ed|ing)? in\b", r"\bdue to\b", r"\bowing to\b",
        r"\bbecause(?: of)?\b", r"\bas a result of\b", r"\bdrive(?:s|n)?\b",
        r"\binduc(?:e|es|ed|ing)\b", r"\btrigger(?:s|ed|ing)?\b",
        r"\bresponsible for\b", r"\battributable to\b", r"\bconsequently\b",
        r"导致", r"引起", r"造成", r"使得", r"因为", r"由于", r"从而", r"因而",
        r"起因于", r"归因于",
    ],
    "correlational": [
        r"\bassociat(?:e|es|ed|ing|ion)\b", r"\bcorrelat(?:e|es|ed|ing|ion)\b",
        r"\brelat(?:e|es|ed|ing)\b", r"\brelationship\b", r"\blinked to\b",
        r"\blink(?:s|ed|ing)?\b", r"\bconnection\b", r"\bcovaries\b",
        r"相关", r"关联", r"有关", r"伴随", r"联系",
    ],
    "contribution": [
        r"\bcontribut(?:e|es|ed|ing|ion)\b", r"\bplay(?:s|ed)? a role\b",
        r"\bhelp(?:s|ed)? (?:to )?(?:explain|improv)", r"有助于", r"贡献", r"起到",
    ],
    "conditional": [
        r"\bif\b", r"\bunless\b", r"\bprovided that\b", r"\bwhenever\b",
        r"\bwhen\b", r"\bin case\b", r"若", r"如果", r"除非", r"倘若", r"一旦",
    ],
}

# Purpose is a different relation from causation, and "in order to" -> "to" is a
# safe editorial simplification, so it is deliberately not part of the causal
# equivalence class above.

# ==========================================================================
# Modality class
# ==========================================================================

MODALITY_CLASSES: dict[str, list[str]] = {
    "obligation": [r"\bmust\b", r"\bshould\b", r"\bought to\b", r"\bneed(?:s|ed)? to\b",
                   r"\brequir(?:e|es|ed|ing)\b", r"\bshall\b", r"\bnecessary\b",
                   r"必须", r"应当", r"应该", r"需要", r"须", r"务必"],
    "ability": [r"\bcan\b", r"\bcannot\b", r"\bable to\b", r"\bcapable of\b",
                r"\bability\b", r"能够", r"能", r"可以", r"有能力"],
    "future": [r"\bwill\b", r"\bshall\b", r"\bgoing to\b", r"\bfuture\b",
               r"将", r"将会", r"未来", r"今后"],
}

# ==========================================================================
# Protected tokens: anything a revision must reproduce byte for byte
# ==========================================================================

# A number is protected together with its digits only. The lookahead forbids a
# following digit or ".digit" (which would mean the match is a prefix of a longer
# number) but deliberately allows letters: "5kg", "3D", "1990s" all start a
# number token, and refusing to see them would let "5kg" become "5000mg" here.
_RE_NUMBER = re.compile(
    r"(?<![\w.])[+-]?\d+(?:[.,]\d+)*(?:[eE][+-]?\d+)?(?!\d)(?!\.\d)")
_RE_PERCENT = re.compile(r"\d+(?:\.\d+)?\s*[%‰]")
_RE_RANGE = re.compile(r"\d+(?:\.\d+)?\s*(?:-|–|—|~|至|到)\s*\d+(?:\.\d+)?")
_RE_CITATION = re.compile(
    r"\[\s*\d+(?:\s*[-,–]\s*\d+)*\s*\]"
    r"|\\cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{[^}]*\}"
    r"|\\citep?\{[^}]*\}"
    r"|\\ref\{[^}]*\}"
    r"|\\eqref\{[^}]*\}"
    r"|\\label\{[^}]*\}"
    r"|\[@[^\]]+\]"
    r"|【\s*\d+\s*】"
    r"|［\s*\d+\s*］"
)
_RE_NARRATIVE_CITE = re.compile(
    r"\b[A-Z][A-Za-z\-']{1,20}(?:\s+(?:et\s+al\.?|and\s+[A-Z][A-Za-z\-']{1,20}))"
    r"\s*,?\s*\(?\s*(?:19|20)\d{2}[a-z]?\s*\)?"
)
_RE_XREF = re.compile(
    r"\b(?:Figs?\.?|Figures?|Tabs?\.?|Tables?|Eqs?\.?|Equations?|Sections?|Secs?\.|"
    r"Appendix|Algorithms?|Theorems?|Lemmas?|Chapters?|Scheme|Schemes|Supplementary\s+"
    r"(?:Fig(?:ure)?s?|Tables?))\s*[A-Z]?\.?\s*\d+(?:[.\-–]\d+)?[a-z]?"
    r"|图\s*\d+(?:[.\-–]\d+)*"
    r"|表\s*\d+(?:[.\-–]\d+)*"
    r"|式\s*\(?\d+(?:[.\-–]\d+)*\)?"
    r"|第\s*\d+\s*[章节表图]"
)
_RE_MATH = re.compile(
    r"\$[^$\n]{1,400}\$"
    r"|\\\((?:[^()\\]|\\.){1,400}\\\)"
    r"|\\\[[\s\S]{1,600}?\\\]"
    r"|\\begin\{(?:equation|align|gather|eqnarray|array|matrix)\*?\}[\s\S]{1,2000}?\\end\{(?:equation|align|gather|eqnarray|array|matrix)\*?\}"
)
_RE_CODE = re.compile(r"`[^`\n]{1,300}`")
_RE_LINK = re.compile(r"https?://[^\s)\]}>,;]+|\b[\w.-]+@[\w.-]+\.\w{2,}\b|\b10\.\d{4,9}/\S+")
_RE_ACRONYM = re.compile(r"\b[A-Z][A-Z0-9]{1,7}(?:-[A-Z0-9]{1,7})?\b")
_RE_MARKUP = re.compile(r"\*\*|__|(?<!\*)\*(?!\*)|\$\$|\\textbf|\\emph|\\textit")
_RE_STAT = re.compile(r"\bp\s*[<>=≤≥]\s*0?\.\d+|\b\d+\s*%\s*CI\b|\bCI\s*[:=]?\s*\[[^\]]+\]")

PROTECTED_KINDS = (
    ("math", _RE_MATH),
    ("code", _RE_CODE),
    ("link", _RE_LINK),
    ("citation", _RE_CITATION),
    ("narrative_citation", _RE_NARRATIVE_CITE),
    ("xref", _RE_XREF),
    ("stat", _RE_STAT),
    ("percent", _RE_PERCENT),
    ("range", _RE_RANGE),
    ("number", _RE_NUMBER),
)

# Kinds a rule may still edit through. All three are punctuation/space-sensitive
# and the guard compares them with punctuation folded, so "Fig 3" -> "Fig. 3",
# "et al," -> "et al.," and "5 %" -> "5%" are not changed references, while a
# changed number still is.
MASK_EXCLUDED_KINDS = frozenset({"xref", "narrative_citation", "percent"})

# Units are tracked as an adjacency property rather than as tokens, because
# "5 mg" vs "5g" differ only in whitespace but "5 mm" vs "5 cm" differ in meaning.
UNIT_TOKENS = {
    "ms", "s", "sec", "min", "h", "hr", "d", "day", "wk", "mo", "yr", "y",
    "mm", "cm", "m", "km", "nm", "um", "µm", "μm", "pm", "in", "ft", "mi",
    "kg", "g", "mg", "µg", "μg", "ng", "pg", "t", "lb", "oz",
    "k", "km", "c", "µl", "μl", "ml", "l", "dl",
    "pa", "kpa", "mpa", "gpa", "bar", "atm", "torr", "psi",
    "hz", "khz", "mhz", "ghz", "v", "mv", "kv", "a", "ma", "µa", "w", "kw",
    "mw", "j", "kj", "cal", "kcal", "ev", "kev", "mev", "gev",
    "mol", "mmol", "µmol", "μmol", "nmol", "m", "mm", "nm", "molar",
    "°c", "c", "k", "°f", "f",
    "db", "ph", "au", "ppm", "ppb", "rpm", "g", "×g", "da", "kda", "bp",
    "kb", "mb", "gb", "tb", "fps", "px", "dpi", "ppi", "bp", "nt", "aa",
    "s-1", "min-1", "h-1", "day-1", "hr", "w/m2", "kwh", "mah", "wh", "µm", "μm",
}


def _find_all(patterns: list[str], text: str) -> list[re.Match]:
    matches: list[re.Match] = []
    for pattern in patterns:
        matches.extend(re.finditer(pattern, text, re.IGNORECASE))
    return matches


def _multiset(values) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return counts


def _multiset_diff(before: dict[str, int], after: dict[str, int]) -> dict[str, list]:
    removed = {k: v for k, v in before.items() if after.get(k, 0) < v}
    added = {k: v for k, v in after.items() if before.get(k, 0) < v}
    return {"removed": removed, "added": added, "changed": bool(removed or added)}


def _canon_value(kind: str, value: str) -> str:
    value = " ".join(value.split())
    if kind == "number":
        return value
    if kind == "acronym":
        return value.upper()
    if kind in ("xref", "narrative_citation"):
        # "Fig 3", "Fig. 3" and "Fig.3" are the same pointer; the number is what
        # matters. Normalising punctuation here is what lets a mechanics rule add
        # the period without the guard mistaking it for a changed target.
        return re.sub(r"[\s.,;\-–—]", "", value).lower()
    if kind == "percent":
        return value.replace(" ", "")
    return value


def protected_tokens(text: str) -> list[dict]:
    """Every span a revision must not disturb, in source order."""
    found: list[dict] = []
    taken: list[tuple[int, int]] = []
    for kind, regex in PROTECTED_KINDS:
        for match in regex.finditer(text):
            start, end = match.start(), match.end()
            if any(start < t_end and t_start < end for t_start, t_end in taken):
                continue
            taken.append((start, end))
            found.append({"kind": kind, "text": match.group(0), "start": start, "end": end})
    for match in _RE_ACRONYM.finditer(text):
        start, end = match.start(), match.end()
        if any(start < t_end and t_start < end for t_start, t_end in taken):
            continue
        token = match.group(0)
        if token in UNIT_TOKENS or token.strip("-").lower() in UNIT_TOKENS:
            continue
        taken.append((start, end))
        found.append({"kind": "acronym", "text": token, "start": start, "end": end})
    for match in _RE_MARKUP.finditer(text):
        found.append({"kind": "markup", "text": match.group(0), "start": match.start(), "end": match.end()})
    found.sort(key=lambda item: item["start"])
    return found


def units_after_numbers(text: str) -> list[str]:
    """Pairs of (number, following unit) so `5 mm` -> `5 cm` is caught."""
    pairs: list[str] = []
    for match in re.finditer(r"(\d+(?:\.\d+)?)\s*([A-Za-zµμ°%/^²³·-]+)", text):
        unit = match.group(2).strip("/^-").lower()
        if unit and (unit in UNIT_TOKENS or unit.rstrip("s") in UNIT_TOKENS):
            pairs.append(f"{match.group(1)} {unit.rstrip('s')}")
    return pairs


# ==========================================================================
# Profiles
# ==========================================================================

def hedge_profile(text: str) -> dict:
    hits: list[dict] = []
    for grade, label, patterns in HEDGES:
        for match in _find_all(patterns, text):
            hits.append({"grade": grade, "label": label, "cue": match.group(0).lower().strip()})
    grade = max((h["grade"] for h in hits), default=0)
    intensifiers = sorted({m.group(0).lower() for m in _find_all(INTENSIFIERS, text)})
    attenuators = sorted({m.group(0).lower() for m in _find_all(ATTENUATORS, text)})
    return {
        "grade": grade,
        "label": next((label for g, label, _p in HEDGES if g == grade), "unhedged") if grade else "unhedged",
        "cues": sorted({h["cue"] for h in hits}),
        "intensifiers": intensifiers,
        "attenuators": attenuators,
    }


def negation_profile(text: str) -> dict:
    en = [m.group(0).lower() for m in _find_all(NEGATIONS_EN, text)]
    zh = [ch for ch in text if ch in NEGATION_ZH_CHARS]
    return {"en": sorted(en), "zh": sorted(zh), "en_count": len(en), "zh_count": len(zh)}


def quantifier_profile(text: str) -> dict:
    levels = set()
    cues: list[str] = []
    for level, label, patterns in QUANTIFIER_LEVELS:
        for match in _find_all(patterns, text):
            levels.add(level)
            cues.append(match.group(0).lower().strip())
    return {"levels": sorted(levels), "cues": sorted(set(cues))}


def causal_profile(text: str) -> dict:
    classes: dict[str, list[str]] = {}
    for name, patterns in CAUSAL_CLASSES.items():
        hits = sorted({m.group(0).lower().strip() for m in _find_all(patterns, text)})
        if hits:
            classes[name] = hits
    return {"classes": sorted(classes), "cues": classes}


def modality_profile(text: str) -> dict:
    classes: dict[str, list[str]] = {}
    for name, patterns in MODALITY_CLASSES.items():
        hits = sorted({m.group(0).lower().strip() for m in _find_all(patterns, text)})
        if hits:
            classes[name] = hits
    return {"classes": sorted(classes), "cues": classes}


def sentence_count_profile(text: str) -> int:
    """Count sentences the same way the splitter does.

    A naive `[.!?]` count is wrong here: inserting the period in "Fig 3" ->
    "Fig. 3" would look like a new sentence and a legitimate mechanics fix would
    be rejected as a structural change.
    """
    from .textutil import split_sentences
    return max(1, len(split_sentences(text)))


def fingerprint(text: str, language: str = "en") -> dict:
    """The full comparable profile of one sentence (or concatenation)."""
    return {
        "hedge": hedge_profile(text),
        "negation": negation_profile(text),
        "quantifier": quantifier_profile(text),
        "causal": causal_profile(text),
        "modality": modality_profile(text),
        "protected": protected_tokens(text),
        "units": units_after_numbers(text),
        "content": content_signature(text, language),
        "words": word_count(text),
    }


# ==========================================================================
# Verification
# ==========================================================================

def _hard(kind: str, detail: str, **extra) -> dict:
    record = {"severity": "hard", "kind": kind, "detail": detail}
    record.update(extra)
    return record


def _soft(kind: str, detail: str, **extra) -> dict:
    record = {"severity": "soft", "kind": kind, "detail": detail}
    record.update(extra)
    return record


_SKELETON_STRIP = re.compile(r"[\s\u00a0\-_/]+")


def typographic_skeleton(text: str) -> str:
    """The text with separators removed: spaces, hyphens, slashes, underscores.

    Two strings with the same skeleton contain the same characters in the same
    order -- only their separation differs. Such an edit cannot change a number,
    a sign, a quantifier word or a hedge, so the whole invariant battery is
    vacuous for it. This is what lets "state of the art" -> "state-of-the-art"
    and "Fig 3" -> "Fig. 3" through without loosening the real checks.
    """
    return _SKELETON_STRIP.sub("", text)


def verify_edit(before: str, after: str, language: str = "en",
                allow_split: bool = False, max_content_drop: float = 0.45,
                known_vocabulary: set[str] | None = None) -> dict:
    """Compare one original sentence with its revision.

    `known_vocabulary` is a set of content terms that already exist somewhere in
    the source document. Spelling out an abbreviation at first use introduces
    words that are new *to that sentence* but not new *to the document*, so they
    must not be scored as invented content.

    Returns {"ok": bool, "violations": [...], "checks": {...}}. `ok` is False
    exactly when a hard violation exists.
    """
    violations: list[dict] = []
    checks: dict[str, object] = {}

    if before.strip() == after.strip():
        return {"ok": True, "violations": [], "checks": {"identical": True}}

    if typographic_skeleton(before) == typographic_skeleton(after):
        return {"ok": True, "violations": [], "checks": {"typographic_only": True},
                "note": "same characters in the same order; only separators differ"}

    b = fingerprint(before, language)
    a = fingerprint(after, language)

    # -- protected tokens -------------------------------------------------
    kinds = ("number", "percent", "range", "citation", "narrative_citation",
             "xref", "stat", "math", "code", "link", "acronym", "markup")
    protected_report: dict[str, dict] = {}
    for kind in kinds:
        b_tokens = _multiset([_canon_value(kind, t["text"]) for t in b["protected"] if t["kind"] == kind])
        a_tokens = _multiset([_canon_value(kind, t["text"]) for t in a["protected"] if t["kind"] == kind])
        diff = _multiset_diff(b_tokens, a_tokens)
        protected_report[kind] = diff
        if diff["changed"]:
            violations.append(_hard(
                f"protected_{kind}",
                f"{kind} tokens changed: removed={sorted(diff['removed'])} added={sorted(diff['added'])}",
                before=sorted(diff["removed"]), after=sorted(diff["added"]),
            ))
    checks["protected"] = protected_report

    # -- units ------------------------------------------------------------
    unit_diff = _multiset_diff(_multiset(b["units"]), _multiset(a["units"]))
    checks["units"] = unit_diff
    if unit_diff["changed"]:
        violations.append(_hard(
            "unit_changed",
            f"number-unit pairing changed: removed={sorted(unit_diff['removed'])} added={sorted(unit_diff['added'])}",
        ))

    # -- claim strength ---------------------------------------------------
    checks["hedge_before"] = b["hedge"]
    checks["hedge_after"] = a["hedge"]
    if b["hedge"]["grade"] != a["hedge"]["grade"]:
        direction = "strengthened" if a["hedge"]["grade"] > b["hedge"]["grade"] else "weakened"
        violations.append(_hard(
            "hedge_strength_changed",
            f"claim {direction}: {b['hedge']['grade']} ({b['hedge']['label']}) -> "
            f"{a['hedge']['grade']} ({a['hedge']['label']})",
            before=b["hedge"]["cues"], after=a["hedge"]["cues"],
        ))
    for field, label in (("intensifiers", "intensifier"), ("attenuators", "attenuator")):
        diff = _multiset_diff(_multiset(b["hedge"][field]), _multiset(a["hedge"][field]))
        checks[label] = diff
        if diff["changed"]:
            violations.append(_hard(
                f"{label}_changed",
                f"{label} list changed: removed={sorted(diff['removed'])} added={sorted(diff['added'])}",
            ))

    # -- negation ---------------------------------------------------------
    checks["negation"] = {"before": b["negation"], "after": a["negation"]}
    if b["negation"]["en"] != a["negation"]["en"]:
        violations.append(_hard(
            "negation_changed",
            f"English negation changed: removed={sorted(set(b['negation']['en']) - set(a['negation']['en']))} "
            f"added={sorted(set(a['negation']['en']) - set(b['negation']['en']))}",
        ))
    if b["negation"]["zh"] != a["negation"]["zh"]:
        violations.append(_hard(
            "negation_scope_changed",
            f"negation characters changed: {b['negation']['zh']} -> {a['negation']['zh']}",
        ))

    # -- quantifier -------------------------------------------------------
    checks["quantifier"] = {"before": b["quantifier"], "after": a["quantifier"]}
    if b["quantifier"]["levels"] != a["quantifier"]["levels"]:
        violations.append(_hard(
            "quantifier_changed",
            f"quantifier level changed: {b['quantifier']['levels']} -> {a['quantifier']['levels']}",
            before=b["quantifier"]["cues"], after=a["quantifier"]["cues"],
        ))

    # -- causal framing ---------------------------------------------------
    checks["causal"] = {"before": b["causal"], "after": a["causal"]}
    if b["causal"]["classes"] != a["causal"]["classes"]:
        violations.append(_hard(
            "causal_framing_changed",
            f"causal/correlational framing changed: {b['causal']['classes']} -> {a['causal']['classes']}",
            before=b["causal"]["cues"], after=a["causal"]["cues"],
        ))

    # -- modality ---------------------------------------------------------
    checks["modality"] = {"before": b["modality"], "after": a["modality"]}
    if b["modality"]["classes"] != a["modality"]["classes"]:
        violations.append(_hard(
            "modality_changed",
            f"modality class changed: {b['modality']['classes']} -> {a['modality']['classes']}",
        ))

    # -- content survival -------------------------------------------------
    cov = coverage(b["content"], a["content"])
    nov = novelty(b["content"], a["content"])
    checks["content"] = {
        "original_terms": len(set(b["content"])),
        "revised_terms": len(set(a["content"])),
        "coverage": round(cov, 3),
        "novelty": round(nov, 3),
        "words_before": b["words"],
        "words_after": a["words"],
    }
    sizeable = len(set(b["content"])) >= 4
    new_terms = set(a["content"]) - set(b["content"])
    if known_vocabulary:
        new_terms = {t for t in new_terms if t not in known_vocabulary}
    known_novelty = (len(new_terms) / max(len(set(a["content"])), 1)) if a["content"] else 0.0
    checks["content"]["novelty_after_known"] = round(known_novelty, 3)
    if sizeable and cov < (1.0 - max_content_drop):
        violations.append(_hard(
            "content_lost",
            f"only {cov:.0%} of the original content terms survive (floor {1 - max_content_drop:.0%})",
            lost=sorted(set(b["content"]) - set(a["content"]))[:20],
        ))
    if sizeable and known_novelty > 0.40:
        violations.append(_hard(
            "content_added",
            f"{known_novelty:.0%} of the revised content terms are new and absent from the source "
            f"document (ceiling 40%)",
            added=sorted(new_terms)[:20],
        ))
    if b["words"] >= 8:
        ratio = a["words"] / max(b["words"], 1)
        checks["length_ratio"] = round(ratio, 3)
        if ratio < 0.55 or ratio > 1.75:
            violations.append(_hard(
                "length_jump",
                f"length changed {b['words']} -> {a['words']} words (ratio {ratio:.2f}); "
                "this is a rewrite, not an edit",
            ))
        elif ratio < 0.75 or ratio > 1.35:
            violations.append(_soft(
                "length_drift",
                f"length changed {b['words']} -> {a['words']} words (ratio {ratio:.2f})",
            ))

    # -- structure --------------------------------------------------------
    b_sent = sentence_count_profile(before)
    a_sent = sentence_count_profile(after)
    if b_sent != a_sent:
        record = {
            "severity": "soft" if allow_split else "hard",
            "kind": "sentence_split",
            "detail": f"sentence count {b_sent} -> {a_sent}",
        }
        violations.append(record)

    hard = [v for v in violations if v["severity"] == "hard"]
    return {"ok": not hard, "violations": violations, "checks": checks}


def summarize_violations(violations: list[dict]) -> dict:
    counts: dict[str, int] = {}
    for item in violations:
        keys = item["kind"]
        counts[keys] = counts.get(keys, 0) + 1
    return {
        "hard": sum(1 for v in violations if v["severity"] == "hard"),
        "soft": sum(1 for v in violations if v["severity"] == "soft"),
        "by_kind": counts,
    }

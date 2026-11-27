"""Rule engine: the mechanical edits a polish is allowed to make on its own.

Three tiers, and the tier is part of the contract shown to the reviewer:

    auto=True   applied. The edit cannot change what the sentence claims.
    auto=False  proposed only. Tone, voice and claim words are the author's
                call, so they are shown with a reason and left alone.
    structural  never applied, only reported (long sentences, drifting style).

The extended pack `lexicon_phrases.json` is loaded if present and valid; it is
an extension, never a dependency, because a missing rule pack must degrade the
skill to "fewer suggestions", not to "crash".
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import guard as guard_mod
from .textutil import match_case, word_count

# ==========================================================================
# Core rules.
#
# Layout: (pattern, replacement, category, note, risk, auto_apply)
#
# `auto_apply=True` is only used where the rewrite is a strict truth-conditional
# equivalent: spelling, punctuation, spacing, duplicated words, light-verb
# collapse, and padding removal. Anything that could move claim strength,
# quantity or stance is `False` and becomes a suggestion instead.
# ==========================================================================

CORE_RULES: list[tuple[str, str, str, str, str, bool]] = [
    # -- mechanics -------------------------------------------------------
    (r"[ \t]{2,}", " ", "mechanics", "合并连续空格。", "low", True),
    (r"\s+([,;:!?])", r"\1", "mechanics", "删除标点前的多余空格。", "low", True),
    (r"\s+\.(?=\s|$)", ".", "mechanics", "删除句号前的多余空格。", "low", True),
    (r"(?<=[A-Za-z]),(?=[A-Za-z])", ", ", "mechanics", "逗号后补空格。", "low", True),
    (r"(?<=[A-Za-z]);(?=[A-Za-z])", "; ", "mechanics", "分号后补空格。", "low", True),
    (r"(?<=[A-Za-z]):(?=[A-Za-z])", ": ", "mechanics", "冒号后补空格。", "low", True),
    (r"([,;:])\1+", r"\1", "mechanics", "删除重复标点。", "low", True),
    (r"(?<!\.)\.\.(?!\.)", ".", "mechanics", "重复句点合并。", "low", True),
    (r"\u00a0", " ", "mechanics", "不间断空格替换为普通空格，避免复制后错位。", "low", True),
    (r"(?<=\d)\s+%", "%", "mechanics", "百分号紧贴数字。", "low", True),
    (r"(?<=\d)\s*(mg|ml|mL|kg|cm|mm|nm|ms|µg|μg|ng|µL|μL|km|min|hr|"
     r"Hz|kHz|MHz|GHz|eV|keV|MeV|µM|μM|nM|pM|kDa|mmol|µmol|μmol|dL)\b",
     r" \1", "mechanics", "数值与单位之间补空格。", "low", True),
    # `(?![\w.])` stops the optional period from being left behind: without it
    # "et al.," would match "et al" and produce "et al..".
    (r"\bet\.?\s*al\.?(?![\w.])", "et al.", "mechanics", "et al. 写法统一。", "low", True),
    (r"\be\.g\.?,", "e.g.,", "mechanics", "e.g., 写法统一。", "low", True),
    (r"\bi\.e\.?,", "i.e.,", "mechanics", "i.e., 写法统一。", "low", True),
    (r"\be\.\s?g\.(?=\s)", "e.g.", "mechanics", "e.g. 写法统一。", "low", True),
    (r"\bi\.\s?e\.(?=\s)", "i.e.", "mechanics", "i.e. 写法统一。", "low", True),
    (r"\b(Fig|Eq|Ref|Sec|Tab|Alg|App)(?=\s?\d)", r"\1.", "mechanics",
     "图/表/式引用缩写加点。", "low", True),
    (r"\bthe the\b", "the", "mechanics", "删除重复冠词。", "low", True),
    (r"\bof of\b", "of", "mechanics", "删除重复介词。", "low", True),
    (r"\band and\b", "and", "mechanics", "删除重复连词。", "low", True),
    (r"\bto to\b", "to", "mechanics", "删除重复不定式标记。", "low", True),
    (r"\bin in\b", "in", "mechanics", "删除重复介词。", "low", True),
    (r"\bthat that\b", "that", "mechanics", "删除重复连词。", "low", True),
    (r"\bfor for\b", "for", "mechanics", "删除重复介词。", "low", True),
    (r"\bis is\b", "is", "mechanics", "删除重复系动词。", "low", True),
    (r"\bwas was\b", "was", "mechanics", "删除重复系动词。", "low", True),

    # -- spelling ---------------------------------------------------------
    (r"\balot\b", "a lot", "spelling", "拼写错误：a lot 分写。", "low", True),
    (r"\bteh\b", "the", "spelling", "字母顺序错乱。", "low", True),
    (r"\brecieved?\b", "received", "spelling", "拼写错误：i before e。", "low", True),
    (r"\bseperate[sd]?\b", "separate", "spelling", "拼写错误：separate。", "low", True),
    (r"\boccured\b", "occurred", "spelling", "拼写错误：双写 r。", "low", True),
    (r"\boccurence\b", "occurrence", "spelling", "拼写错误：双写 r 与 c。", "low", True),
    (r"\bthier\b", "their", "spelling", "字母顺序错乱。", "low", True),
    (r"\bdefinately\b", "definitely", "spelling", "拼写错误：definitely。", "low", True),
    (r"\bcomprised of\b", "composed of", "grammar", "comprise 为及物动词，不用 comprised of。", "low", True),
    (r"\bthese data is\b", "these data are", "grammar", "data 作复数时谓语用 are。", "low", True),
    (r"\bthese data shows\b", "these data show", "grammar", "data 复数主谓一致。", "low", True),
    (r"\ba number of (\w+) is\b", r"a number of \1 are", "grammar",
     "a number of + 复数名词，谓语用 are。", "low", True),
    (r"\beach of the (\w+) are\b", r"each of the \1 is", "grammar",
     "each of 为单数，谓语用 is。", "low", True),
    (r"\bdue to the fact that\b", "because", "grammar",
     "冗长连接结构还原为 because，命题不变。", "low", True),
    (r"\bin spite of the fact that\b", "although", "grammar",
     "冗长连接结构还原为 although。", "low", True),
    (r"\bdespite of\b", "despite", "grammar", "despite 后不加 of。", "low", True),
    (r"\bcan be able to\b", "can", "grammar", "can 与 be able to 语义重复。", "low", True),
    (r"\bmore better\b", "better", "grammar", "双重比较级。", "low", True),
    (r"\bmost optimal\b", "optimal", "grammar", "optimal 已是最高级。", "low", True),
    (r"\bvery unique\b", "unique", "grammar", "unique 不可分级。", "low", True),

    # -- style, safe ------------------------------------------------------
    (r"\bin order to\b", "to", "style", "in order to 可简化为 to，语义不变。", "low", True),
    (r"\bat this point in time\b", "currently", "style", "冗长短语简化。", "low", True),
    (r"\bfor the purpose of\b", "to", "style", "冗余目的结构简化。", "low", True),
    (r"\bit is worth noting that\s+", "", "style", "删除纯铺垫，不承载命题。", "low", True),
    (r"\bit should be noted that\s+", "", "style", "删除纯铺垫，不承载命题。", "low", True),
    (r"\bit is important to note that\s+", "", "style", "删除纯铺垫。", "low", True),
    (r"\bIn our opinion,?\s+", "", "style",
     "个人立场铺垫；删除会改变断言立场，需作者确认。", "high", False),
    (r"\bin the event that\b", "if", "style", "条件句简化。", "medium", False),

    # -- register: suggestions only ---------------------------------------
    # "a lot of" is countable-only: "a lot of studies" -> "many studies" is
    # right, "a lot of work" -> "many work" is wrong. Requiring a plural noun
    # keeps the rule inside the case where the mapping is exact.
    (r"\ba lot of (\w+s)\b", r"many \1", "colloquial", "口语化量词改为书面量词（仅复数可数名词）。", "low", True),
    (r"\blots of (\w+s)\b", r"many \1", "colloquial", "口语化量词改为书面量词（仅复数可数名词）。", "low", True),
    (r"\bpretty\b", "reasonably", "colloquial", "口语化程度副词。", "medium", False),
    (r"\breally\b", "", "colloquial", "口语化强调词，学术文本通常删除。", "medium", False),
    (r"\bhuge\b", "substantial", "colloquial", "口语化形容词。", "medium", False),
    (r"\bbig\b", "large", "colloquial", "口语化形容词。", "medium", False),
    (r"\bkind of\b", "somewhat", "colloquial", "口语化模糊限制语。", "medium", False),
    (r"\bsort of\b", "somewhat", "colloquial", "口语化模糊限制语。", "medium", False),
    (r"\bot\b", "", "promotional", "宣传化表述，需作者决定。", "high", False),
    (r"\brevolutionary\b", "novel", "promotional", "宣传化表述，需作者决定。", "high", False),
    (r"\bgroundbreaking\b", "novel", "promotional", "宣传化表述，需作者决定。", "high", False),
    (r"\bcutting[- ]edge\b", "state of the art", "promotional", "宣传化表述。", "high", False),
    (r"\bgame[- ]changing\b", "significant", "promotional", "宣传化表述。", "high", False),
    (r"\bmiraculous\b", "notable", "promotional", "宣传化表述。", "high", False),
    (r"\bunprecedented\b", "unusual", "promotional", "宣传化表述。", "high", False),
    (r"\byou can see\b", "the results show", "person",
     "第二人称改为结果主语，属改写，需作者确认。", "high", False),
    (r"\bwe all know\b", "it is established", "person", "口语化共识表述。", "high", False),

    # -- Chinese mechanics ------------------------------------------------
    (r"，{2,}", "，", "zh_mechanics", "重复逗号合并。", "low", True),
    (r"。{3,}", "……", "zh_mechanics", "中文省略号统一为……。", "low", True),
    (r"(?<=[\u4e00-\u9fff]),(?=[\u4e00-\u9fff])", "，", "zh_mechanics",
     "中文语境使用全角逗号。", "low", True),
    (r"(?<=[\u4e00-\u9fff]);(?=[\u4e00-\u9fff])", "；", "zh_mechanics",
     "中文语境使用全角分号。", "low", True),
    (r"(?<=[\u4e00-\u9fff]):(?=[\u4e00-\u9fff])", "：", "zh_mechanics",
     "中文语境使用全角冒号。", "low", True),
    (r"(?<=[\u4e00-\u9fff])\?(?=[\u4e00-\u9fff]|$)", "？", "zh_mechanics",
     "中文语境使用全角问号。", "low", True),
    (r"(?<=[\u4e00-\u9fff])!(?=[\u4e00-\u9fff]|$)", "！", "zh_mechanics",
     "中文语境使用全角叹号。", "low", True),
    (r"(?<=[\u4e00-\u9fff])\.(?=\s|$)", "。", "zh_mechanics", "中文句末使用句号。", "low", True),
    (r'"(?P<inner>[\u4e00-\u9fff][^"\n]{0,80})"', "“\\g<inner>”", "zh_mechanics",
     "中文引号改为全角。", "low", True),
    (r"（\s+", "（", "zh_mechanics", "删除全角括号内侧空格。", "low", True),
    (r"\s+）", "）", "zh_mechanics", "删除全角括号内侧空格。", "low", True),
    (r"\(\s*(?=[\u4e00-\u9fff])", "（", "zh_mechanics", "中文语境使用全角左括号。", "low", True),
    (r"(?<=[\u4e00-\u9fff])\s*\)", "）", "zh_mechanics", "中文语境使用全角右括号。", "low", True),

    # -- Chinese style: suggestions only ----------------------------------
    (r"的的", "的", "zh_style", "删除重复结构助词。", "low", True),
    (r"然后", "随后", "zh_style", "口语连接词改为书面表达。", "medium", False),
    (r"接下来", "进而", "zh_style", "口语连接词改为书面表达。", "medium", False),
    (r"那么", "", "zh_style", "口语连接词，学术文本通常删除。", "medium", False),
    (r"挺好", "较好", "zh_style", "口语化评价。", "medium", False),
    (r"特别", "尤为", "zh_style", "口语化程度副词。", "medium", False),
    (r"搞(?:定|清楚|明白)", "解决", "zh_style", "口语动词。", "medium", False),
    (r"弄", "处理", "zh_style", "口语动词。", "medium", False),
]

# Full-width forms a rule cannot map by regex class.
FULLWIDTH_DIGITS = {chr(0xFF10 + i): str(i) for i in range(10)}
FULLWIDTH_LATIN = {chr(0xFF21 + i): chr(ord("A") + i) for i in range(26)}
FULLWIDTH_LATIN.update({chr(0xFF41 + i): chr(ord("a") + i) for i in range(26)})


class CompiledRule:
    __slots__ = ("pattern", "replacement", "category", "note", "risk", "auto",
                 "rule_id", "origin", "example_before", "example_after")

    def __init__(self, pattern: str, replacement: str, category: str, note: str,
                 risk: str, auto: bool, rule_id: str, origin: str, flags: int = 0,
                 example_before: str = "", example_after: str = ""):
        self.pattern = re.compile(pattern, flags)
        self.replacement = replacement
        self.category = category
        self.note = note
        self.risk = risk
        self.auto = auto
        self.rule_id = rule_id
        self.origin = origin
        self.example_before = example_before or ""
        self.example_after = example_after or ""


class RuleBook:
    """Loads the core rules plus an optional extended pack."""

    def __init__(self, lexicon_path: Path | None = None):
        self.rules: list[CompiledRule] = []
        self.report = {"core": 0, "extended": 0, "extended_file": None,
                       "extended_error": None, "skipped_entries": []}
        self._load_core()
        if lexicon_path is not None:
            self._load_extended(Path(lexicon_path))

    # -- loading ---------------------------------------------------------
    def _load_core(self) -> None:
        for index, spec in enumerate(CORE_RULES):
            pattern, replacement, category, note, risk, auto = spec
            try:
                rule = CompiledRule(pattern, replacement, category, note, risk, auto,
                                    "core.%03d.%s" % (index, category), "core", re.IGNORECASE)
            except re.error as exc:  # pragma: no cover - all patterns are compiled at import
                self.report["skipped_entries"].append("core[%d]: %s" % (index, exc))
                continue
            self.rules.append(rule)
        self.report["core"] = len(self.rules)

    def _load_extended(self, path: Path) -> None:
        self.report["extended_file"] = str(path)
        if not path.exists():
            self.report["extended_error"] = "extended lexicon not found; running core rules only"
            return
        try:
            # utf-8-sig: an editor that adds a BOM must not disable the pack.
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
            self.report["extended_error"] = "extended lexicon unreadable (%s); core rules only" % exc
            return
        if not isinstance(data, dict):
            self.report["extended_error"] = "extended lexicon is not a JSON object; core rules only"
            return
        loaded = 0
        for group, entries in data.items():
            if not isinstance(entries, list):
                continue
            for index, entry in enumerate(entries):
                if not isinstance(entry, dict):
                    continue
                try:
                    pattern = entry["pattern"]
                    replacement = entry["replacement"]
                    flags = re.IGNORECASE if "i" in str(entry.get("flags", "")) else 0
                    re.compile(pattern, flags)
                    if re.search(r"\\[1-9]", replacement):
                        groups = re.compile(pattern, flags).groups
                        highest = max(int(d) for d in re.findall(r"\\([1-9])", replacement))
                        if highest > groups:
                            raise ValueError("replacement references group %d of %d" % (highest, groups))
                    rule = CompiledRule(
                        pattern, replacement,
                        str(entry.get("category") or group),
                        str(entry.get("note") or ""),
                        str(entry.get("risk") or "medium"),
                        bool(entry.get("auto", False)),
                        "ext.%s.%03d" % (group, index),
                        "extended",
                        flags,
                        str(entry.get("example_before") or ""),
                        str(entry.get("example_after") or ""),
                    )
                except (KeyError, TypeError, re.error, ValueError) as exc:
                    self.report["skipped_entries"].append("%s[%d]: %s" % (group, index, exc))
                    continue
                self.rules.append(rule)
                loaded += 1
        self.report["extended"] = loaded
        if loaded == 0:
            self.report["extended_error"] = "extended lexicon contributed no usable rule"

    # -- lookup ----------------------------------------------------------
    def candidates(self, sentence: str, protected: list[dict]) -> tuple[list[dict], list[dict]]:
        """Return (auto_edits, proposals) for one sentence."""
        spans = [(item["start"], item["end"]) for item in protected
                 if item["kind"] not in guard_mod.MASK_EXCLUDED_KINDS]
        edits: list[dict] = []
        proposals: list[dict] = []
        for rule in self.rules:
            for match in rule.pattern.finditer(sentence):
                if match.start() == match.end():
                    continue
                if _overlaps(spans, match.start(), match.end()):
                    continue
                try:
                    replacement = match.expand(rule.replacement)
                except (re.error, IndexError):
                    replacement = rule.replacement
                if replacement == match.group(0):
                    continue
                if replacement:
                    replacement = match_case(match.group(0), replacement)
                record = {
                    "start": match.start(),
                    "end": match.end(),
                    "before": match.group(0),
                    "after": replacement,
                    "category": rule.category,
                    "rule_id": rule.rule_id,
                    "risk": rule.risk,
                    "auto": rule.auto,
                    "note": rule.note,
                    "origin": rule.origin,
                }
                (edits if rule.auto else proposals).append(record)
        return edits, proposals

    def stats(self) -> dict:
        by_category: dict[str, int] = {}
        for rule in self.rules:
            by_category[rule.category] = by_category.get(rule.category, 0) + 1
        return {
            "rules": len(self.rules),
            "by_category": dict(sorted(by_category.items(), key=lambda kv: -kv[1])),
            **self.report,
        }


def _overlaps(spans: list[tuple[int, int]], start: int, end: int) -> bool:
    for s, e in spans:
        if start < e and s < end:
            return True
    return False


# ==========================================================================
# Code-level edits a regex substitution cannot express
# ==========================================================================

def width_edits(sentence: str, protected: list[dict]) -> list[dict]:
    """Full-width normalisation and Chinese/Latin spacing."""
    edits: list[dict] = []
    spans = [(item["start"], item["end"]) for item in protected
             if item["kind"] not in guard_mod.MASK_EXCLUDED_KINDS]
    for index, ch in enumerate(sentence):
        if _overlaps(spans, index, index + 1):
            continue
        replacement = FULLWIDTH_DIGITS.get(ch) or FULLWIDTH_LATIN.get(ch)
        if replacement:
            edits.append({
                "start": index, "end": index + 1, "before": ch, "after": replacement,
                "category": "mechanics", "rule_id": "mech.width", "risk": "low",
                "auto": True, "note": "全角字符改半角。", "origin": "core",
            })
    # Space between Chinese and Latin *letters* (GB/T 15834 house style).
    # Digits are deliberately excluded: "12小时" and "第3章" are ordinary Chinese
    # usage, and inserting spaces there is noise a reviewer would reject.
    pattern = re.compile(r"(?<=[\u4e00-\u9fff])(?=[A-Za-z])|(?<=[A-Za-z])(?=[\u4e00-\u9fff])")
    for match in pattern.finditer(sentence):
        pos = match.start()
        if _overlaps(spans, max(0, pos - 1), pos + 1):
            continue
        before_char = sentence[pos - 1] if pos else ""
        after_char = sentence[pos] if pos < len(sentence) else ""
        if before_char in "，。；：、！？（）“”" or after_char in "，。；：、！？（）“”":
            continue
        edits.append({
            "start": pos, "end": pos, "before": "", "after": " ",
            "category": "mechanics", "rule_id": "mech.cjk_latin_space", "risk": "low",
            "auto": True, "note": "中文与西文字母之间补空格（排版规范）。", "origin": "core",
        })
    return edits


def structural_findings(sentences: list[dict], language: str) -> list[dict]:
    """Things worth telling the author about that are not edits."""
    findings: list[dict] = []
    for sentence in sentences:
        text = sentence["text"]
        if language == "zh":
            length = len(re.findall(r"[\u4e00-\u9fff]", text))
            if length > 80:
                findings.append({
                    "kind": "long_sentence", "sentence_id": sentence["sentence_id"],
                    "detail": "%d 个汉字，建议拆分" % length, "severity": "low",
                    "suggestion": "在「，而」「，这」「；」处断句，并保留全部限定词",
                })
        else:
            length = word_count(text)
            if length > 45:
                findings.append({
                    "kind": "long_sentence", "sentence_id": sentence["sentence_id"],
                    "detail": "%d words; consider splitting" % length, "severity": "low",
                    "suggestion": "split at a comma before a coordinating connective, keep every qualifier",
                })
    connectives = re.findall(
        r"\b(?:Moreover|Furthermore|Additionally|Besides|In addition|Firstly|Secondly|"
        r"Finally|However|Therefore|Thus|Hence)\b|此外|而且|并且|首先|其次|然后|另外",
        " ".join(s["text"] for s in sentences),
    )
    if sentences and len(connectives) / max(len(sentences), 1) > 0.6:
        findings.append({
            "kind": "connective_overuse",
            "detail": "%d discourse connectives over %d sentences" % (len(connectives), len(sentences)),
            "severity": "low",
            "suggestion": "delete connectives that add no logical relation; keep the ones that do",
        })
    return findings


def register_findings(sentences: list[dict], language: str) -> list[dict]:
    """Genre-level red flags that are never auto-applied."""
    findings: list[dict] = []
    pattern = re.compile(
        r"\b(absolutely|certainly|definitely|undoubtedly|always|never|completely|"
        r"totally|entirely|obviously|clearly|proves?|guarantees?)\b|"
        r"绝对|必然|完全|毫无疑问|始终|从来|证明|保证",
        re.IGNORECASE,
    )
    for sentence in sentences:
        text = sentence["text"]
        for match in pattern.finditer(text):
            findings.append({
                "kind": "absolutist_wording", "sentence_id": sentence["sentence_id"],
                "surface": match.group(0), "severity": "medium",
                "action": "reported only: softening this would change the strength of the claim",
            })
        if language != "zh":
            for match in re.finditer(r"\b(we|our|I|my|you|your)\b", text, re.IGNORECASE):
                findings.append({
                    "kind": "person_usage", "sentence_id": sentence["sentence_id"],
                    "surface": match.group(0), "severity": "low",
                    "action": "reported only: first person is correct in many venues and wrong in others",
                })
    return findings

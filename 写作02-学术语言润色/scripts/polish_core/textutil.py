"""Text primitives: decoding, language detection, sentence splitting, tokens.

Everything here is pure standard library and deliberately conservative. A wrong
sentence boundary is worse than a coarse one, so every heuristic has an explicit
escape hatch and the reasons are documented next to the code.
"""

from __future__ import annotations

import re
import unicodedata

# --------------------------------------------------------------------------
# Decoding
# --------------------------------------------------------------------------

# Order matters: utf-8-sig strips a BOM that would otherwise become U+FEFF in
# the first heading; gb18030 is a strict superset of gb2312/gbk and decodes far
# more real Chinese manuscripts than gbk alone; latin-1 never fails and is the
# last resort so a mangled file still yields *something* rather than a crash.
DECODE_ORDER = ("utf-8-sig", "utf-8", "gb18030", "utf-16", "big5", "latin-1")

# Bytes that mean "this was probably UTF-16 without a BOM".
_UTF16_HINT = re.compile(rb"(?:\x00[\x20-\x7e]){6,}")


def decode_bytes(data: bytes) -> tuple[str, str, list[str]]:
    """Return (text, encoding, warnings). Never raises for arbitrary bytes."""
    warnings: list[str] = []
    if not data.strip():
        return "", "empty", ["empty input"]
    if _UTF16_HINT.search(data[:4096]):
        try:
            return data.decode("utf-16"), "utf-16(heuristic)", warnings
        except UnicodeError:
            pass
    for enc in DECODE_ORDER:
        try:
            text = data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        if enc == "latin-1" and any(ord(ch) > 0x7F for ch in text[:2000]):
            warnings.append("fell back to latin-1; non-ASCII characters may be mangled")
        if text.count("\ufffd"):
            warnings.append(f"encoding {enc} produced replacement characters")
        return text, enc, warnings
    return data.decode("latin-1", errors="replace"), "latin-1(replace)", warnings


def normalize_newlines(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Keep the tab so column-aligned tables still line up; strip other C0 noise.
    return "".join(ch for ch in text if ch == "\n" or ch == "\t" or ch >= " ")


# --------------------------------------------------------------------------
# Language
# --------------------------------------------------------------------------

_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN = re.compile(r"[A-Za-z]")
_KANA = re.compile(r"[\u3040-\u30ff]")
_HANGUL = re.compile(r"[\uac00-\ud7af]")


def language_profile(text: str) -> dict:
    """Count scripts and decide a primary language.

    `zh` requires CJK characters to make up a real share of the letters, so an
    English manuscript quoting four Chinese terms is not relabelled `zh`.
    """
    cjk = len(_CJK.findall(text))
    latin = len(_LATIN.findall(text))
    kana = len(_KANA.findall(text))
    hangul = len(_HANGUL.findall(text))
    cjk_total = cjk + kana + hangul
    total = cjk_total + latin
    ratio = (cjk_total / total) if total else 0.0
    if total == 0:
        lang = "unknown"
    elif ratio >= 0.30:
        lang = "zh"
    elif ratio <= 0.02:
        lang = "en"
    else:
        lang = "mixed"
    scripts = []
    if cjk:
        scripts.append("han")
    if kana:
        scripts.append("kana")
    if hangul:
        scripts.append("hangul")
    if latin:
        scripts.append("latin")
    return {
        "primary": lang,
        "cjk_ratio": round(ratio, 4),
        "han": cjk,
        "kana": kana,
        "hangul": hangul,
        "latin": latin,
        "scripts": scripts,
        "multilingual": len(scripts) > 1,
    }


def has_cjk(text: str) -> bool:
    return bool(_CJK.search(text) or _KANA.search(text))


# --------------------------------------------------------------------------
# Sentence splitting
# --------------------------------------------------------------------------

# Abbreviations whose trailing period is not a sentence boundary. Stored
# lower-case and compared without the period.
_ABBREVIATIONS = {
    "al", "e.g", "i.e", "cf", "vs", "etc", "fig", "figs", "eq", "eqs", "ref",
    "refs", "sec", "secs", "no", "nos", "approx", "resp", "ca", "viz", "ibid",
    "dr", "prof", "mr", "mrs", "ms", "st", "jr", "sr", "phd", "md", "inc",
    "ltd", "co", "vol", "vols", "pp", "p", "ch", "chap", "tab", "suppl",
    "supp", "min", "max", "avg", "std", "dev", "est", "obs", "resp",
    "esp", "incl", "excl", "w.r.t", "i.e", "e.g", "a.k.a", "dept", "univ",
    "figs", "eqn", "eqns", "ver", "rev", "ed", "eds", "trans", "proc",
    "conf", "symp", "ser", "art", "aug", "sep", "oct", "nov", "dec",
    "jan", "feb", "mar", "apr", "jun", "jul", "mon", "tue", "wed", "thu",
    "fri", "sat", "sun", "am", "pm", "u.s", "u.k", "e.u", "a.m", "p.m",
}

_TERMINATORS = ".!?。！？"
_CLOSERS = "\"'”’)]}」』）】》"

# Inline math / code / url regions must never be cut on an internal period.
_PROTECT = re.compile(
    r"\$[^$\n]{1,400}\$"
    r"|\\\((?:[^()\\]|\\.){1,400}\\\)"
    r"|\\\[[\s\S]{1,600}?\\\]"
    r"|\\begin\{(equation|align|gather|eqnarray)\*?\}[\s\S]{1,2000}?\\end\{\1\*?\}"
    r"|`[^`\n]{1,300}`"
    r"|https?://[^\s)\]}>,;]+"
    r"|\b[\w.-]+@[\w.-]+\.\w{2,}\b"
)

# A single capital letter followed by a period is an initial ("A. Vaswani").
_INITIAL = re.compile(r"(?:^|[\s(\[])[A-Z]$")


def _protect_spans(text: str) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for m in _PROTECT.finditer(text)]


def _inside(spans: list[tuple[int, int]], pos: int) -> bool:
    for start, end in spans:
        if start <= pos < end:
            return True
        if start > pos:
            break
    return False


def _preceding_word(text: str, dot: int) -> str:
    """The token immediately before the dot, lower-cased, without the dot."""
    i = dot
    while i > 0 and (text[i - 1].isalnum() or text[i - 1] in ".-&/'"):
        i -= 1
    return text[i:dot].lower().strip(".")


def split_sentences(text: str, language: str = "en") -> list[tuple[int, int, str]]:
    """Split `text` into (start, end, sentence) triples.

    `end` is exclusive and includes trailing closing quotes/brackets. Leading
    whitespace between sentences is *not* part of any sentence, so a sentence's
    text never starts with a space -- that matters because the change log quotes
    `text[start:end]` back to the reviewer.

    Escaping rules, in order of how expensive they are to get wrong:
      * spans inside inline math, code, URLs and emails are never cut;
      * a period after a known abbreviation or an author initial is not a
        boundary;
      * a numeric period is treated as an enumeration marker only when the
        number is short and starts the block, so "2014." still ends a sentence.
    """
    if not text:
        return []
    protected = _protect_spans(text)
    boundaries: list[int] = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch in _TERMINATORS and not _inside(protected, i):
            j = i + 1
            # Collapse runs like "?!" or "..." into one boundary.
            while j < n and text[j] in _TERMINATORS:
                j += 1
            k = j
            while k < n and text[k] in _CLOSERS:
                k += 1
            nxt = text[k] if k < n else ""
            ok = True
            if ch == ".":
                word = _preceding_word(text, i)
                if word in _ABBREVIATIONS:
                    ok = False
                elif re.fullmatch(r"[a-z]", word) and _INITIAL.search(text[:i]):
                    # "A." right after a space or bracket is an author initial.
                    ok = False
                elif re.fullmatch(r"\d+", word):
                    # "1. Introduction" is an enumeration; "2014." is a year.
                    at_block_start = not text[: i - len(word)].strip()
                    if len(word) <= 2 and at_block_start:
                        ok = False
            if ok:
                if nxt and not (nxt.isspace() or nxt in _CLOSERS or has_cjk(nxt)):
                    ok = False
            if ok:
                boundaries.append(k)
                i = k
                continue
        i += 1
    sentences: list[tuple[int, int, str]] = []
    start = 0
    for end in boundaries:
        chunk_start = start
        while chunk_start < end and text[chunk_start].isspace():
            chunk_start += 1
        chunk = text[chunk_start:end]
        if chunk.strip():
            sentences.append((chunk_start, end, chunk))
        start = end
    tail_start = start
    while tail_start < n and text[tail_start].isspace():
        tail_start += 1
    if tail_start < n and text[tail_start:].strip():
        sentences.append((tail_start, n, text[tail_start:]))
    if not sentences and text.strip():
        head = len(text) - len(text.lstrip())
        sentences.append((head, n, text[head:]))
    return sentences


# --------------------------------------------------------------------------
# Tokens
# --------------------------------------------------------------------------

_WORD = re.compile(r"[A-Za-z][A-Za-z'\u2019\-]*|\d+(?:[.,]\d+)*|[\u3400-\u4dbf\u4e00-\u9fff]")

STOPWORDS_EN = {
    "a", "an", "the", "and", "or", "but", "if", "then", "than", "that",
    "this", "these", "those", "it", "its", "it's", "as", "at", "by", "for",
    "from", "in", "into", "of", "on", "onto", "to", "with", "within",
    "without", "about", "above", "after", "again", "against", "all", "am",
    "also", "any", "are", "because", "been", "before", "being", "below",
    "between", "both", "can", "could", "did", "do", "does", "doing", "down",
    "during", "each", "few", "further", "had", "has", "have", "having", "he",
    "her", "here", "hers", "him", "his", "how", "i", "is", "just", "me",
    "more", "most", "my", "no", "nor", "not", "now", "off", "once", "only",
    "other", "our", "ours", "out", "over", "own", "same", "she", "should",
    "so", "some", "such", "their", "theirs", "them", "there", "therefore",
    "they", "through", "thus", "too", "under", "until", "up", "very", "was",
    "we", "were", "what", "when", "where", "which", "while", "who", "whom",
    "why", "will", "would", "you", "your", "yours", "via", "per", "may",
    "might", "must", "shall", "us", "one", "two", "three", "many", "much",
    "however", "moreover", "furthermore", "although", "though", "yet",
}

ZH_FUNCTION_CHARS = set(
    "的了是在和与及或而但若则故因此所其之以为于对从向把被让给就都也还很更最"
    "一个这不没有可需要将能够会要并且如果因为所以通过进行具有包括以及等中上"
    "下前后里外时种些个各种该此那这哪什么吗呢吧啊么着过地得"
)


def words(text: str) -> list[str]:
    return _WORD.findall(text)


def en_content_words(text: str) -> list[str]:
    """Lower-cased content words, crude singularisation, hyphens folded."""
    out: list[str] = []
    for raw in text.split():
        token = raw.strip(".,;:!?()[]{}\"'“”‘’*_`")
        if not token:
            continue
        token = token.replace("\u2019", "'")
        low = token.lower()
        if not re.search(r"[a-z]", low):
            continue
        if low.endswith("'s"):
            low = low[:-2]
        low = low.strip("-'")
        if not low or low in STOPWORDS_EN:
            continue
        for suffix, repl in (("ies", "y"), ("sses", "ss"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
            if len(low) > len(suffix) + 3 and low.endswith(suffix):
                low = low[: -len(suffix)] + repl
                break
        out.append(low.replace("-", ""))
    return out


def zh_content_bigrams(text: str) -> list[str]:
    """Character bigrams over runs of non-function Chinese characters.

    Bigrams are a blunt instrument, but for the questions this skill asks --
    "did the revision keep the same content?" -- they are stable under the
    surface edits a polish is allowed to make, and they degrade gracefully on
    OOV technical vocabulary where word segmentation would silently fail.
    """
    out: list[str] = []
    run: list[str] = []
    for ch in text:
        if _CJK.match(ch) and ch not in ZH_FUNCTION_CHARS:
            run.append(ch)
        else:
            if len(run) >= 2:
                out.extend("".join(run[i:i + 2]) for i in range(len(run) - 1))
            run = []
    if len(run) >= 2:
        out.extend("".join(run[i:i + 2]) for i in range(len(run) - 1))
    return out


def content_signature(text: str, language: str = "en") -> list[str]:
    if language == "zh":
        return zh_content_bigrams(text)
    if language == "mixed":
        return en_content_words(text) + zh_content_bigrams(text)
    return en_content_words(text)


def word_count(text: str) -> int:
    latin = len(re.findall(r"[A-Za-z][A-Za-z'\u2019\-]*", text))
    cjk = len(_CJK.findall(text))
    return latin + cjk


def jaccard(a: list[str], b: list[str]) -> float:
    sa, sb = set(a), set(b)
    if not sa and not sb:
        return 1.0
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def coverage(before: list[str], after: list[str]) -> float:
    """Share of the original content signature still present afterwards."""
    sb = set(before)
    if not sb:
        return 1.0
    return len(sb & set(after)) / len(sb)


def novelty(before: list[str], after: list[str]) -> float:
    """Share of the revised content signature that was not there before."""
    sa = set(after)
    if not sa:
        return 0.0
    return len(sa - set(before)) / len(sa)


def match_case(original: str, replacement: str) -> str:
    """Carry the source's capitalisation onto a lower-case replacement."""
    if not replacement or not original:
        return replacement
    first = original[0]
    if first.isupper() and replacement[0].islower():
        return replacement[0].upper() + replacement[1:]
    if first.islower() and replacement[0].isupper() and replacement[1:].islower():
        return replacement[0].lower() + replacement[1:]
    return replacement


def sentence_initial_capital(text: str, index: int) -> bool:
    prefix = text[:index].rstrip()
    return not prefix or prefix[-1] in ".!?。！？:;\"'“”‘’("


def smart_replace(text: str, start: int, end: int, replacement: str) -> str:
    return text[:start] + replacement + text[end:]


def width(ch: str) -> str:
    return "F" if unicodedata.east_asian_width(ch) in ("F", "W", "A") else "H"


def snippet(text: str, limit: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "\u2026"

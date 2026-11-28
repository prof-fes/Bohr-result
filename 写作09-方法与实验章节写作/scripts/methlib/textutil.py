"""Text utilities shared by every stage: encoding, folding, similarity, offsets.

Pure standard library, Python 3.8+.  No module here knows about citations; the
only job is to make two strings comparable without destroying the difference
that matters.
"""
import io
import json
import os
import re
import unicodedata

# ---------------------------------------------------------------- encoding ---

ENCODINGS = (
    ("utf-8-sig", 8),
    ("utf-8", 8),
    ("gb18030", 3),
    ("big5", 2),
    ("utf-16", 2),
    ("latin-1", 0),
)


def read_text(path):
    """Read a text file, trying the encodings Chinese bibliographies actually use.

    Returns (text, encoding, note).  ``note`` is non-empty when a fallback was
    needed, or when the result still looks mojibake -- the caller is expected to
    surface that instead of silently shipping garbage.
    """
    with open(path, "rb") as fh:
        raw = fh.read()
    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            return raw.decode("utf-8-sig"), "utf-8-sig", ""
        except UnicodeDecodeError:
            pass
    best = None
    for enc, rank in ENCODINGS:
        try:
            text = raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        note = ""
        if enc != "utf-8" and enc != "utf-8-sig":
            note = "decoded as %s" % enc
        bad = text.count("\ufffd")
        if rank == 0 or bad or (enc == "latin-1" and _looks_mojibake(text)):
            # latin-1 never fails, so it is only a last resort
            if best is None:
                best = (text, enc, "fallback to %s" % enc)
            continue
        return text, enc, note
    if best:
        return best
    return raw.decode("latin-1"), "latin-1", "fallback to latin-1"


def _looks_mojibake(text):
    """latin-1 decoded GBK/UTF-8 shows as runs of U+00C0-U+00FF punctuation soup."""
    if not text:
        return False
    hi = sum(1 for ch in text if "\u00c0" <= ch <= "\u00ff")
    return hi > max(8, len(text) // 20)


def looks_mojibake(text):
    return _looks_mojibake(text)


def write_text(path, text):
    """Write UTF-8 without BOM, creating parent directories."""
    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def write_json(path, obj, indent=2):
    write_text(path, json.dumps(obj, ensure_ascii=False, indent=indent) + "\n")


def write_csv(path, rows, header=None):
    """Minimal RFC4180 writer (no csv module surprises with newlines in cells)."""
    if header is None:
        header = list(rows[0].keys()) if rows else []
    lines = [",".join(_csv_cell(h) for h in header)]
    for row in rows:
        lines.append(",".join(_csv_cell(row.get(h, "")) for h in header))
    write_text(path, "\n".join(lines) + "\n")


def _csv_cell(v):
    s = "" if v is None else str(v)
    if any(c in s for c in ',"\r\n'):
        return '"' + s.replace('"', '""') + '"'
    return s


# ------------------------------------------------------------------ folding ---

LATEX_ACCENTS = {
    '"': "\u0308", "'": "\u0301", "`": "\u0300", "^": "\u0302",
    "~": "\u0303", "=": "\u0304", ".": "\u0307", "u": "\u0306", "v": "\u030c",
    "H": "\u030b", "c": "\u0327", "k": "\u0328", "r": "\u030a", "d": "\u0323",
}

LATEX_SPECIALS = {
    "\\&": "&", "\\%": "%", "\\$": "$", "\\#": "#", "\\_": "_",
    "\\{": "{", "\\}": "}", "~": " ", "\\textendash": "\u2013",
    "\\textemdash": "\u2014", "\\ss": "\u00df", "\\ae": "\u00e6",
    "\\AE": "\u00c6", "\\oe": "\u0153", "\\oe": "\u0153", "\\O": "\u00d8",
    "\\o": "\u00f8", "\\aa": "\u00e5", "\\AA": "\u00c5", "\\l": "\u0142",
    "\\L": "\u0141", "\\i": "i", "\\j": "j", "\\\\": " ",
}

_ACCENT_RE = re.compile(r"\\([\"'`^~=.]|[uvHckrd])\s*\{?\s*([A-Za-z])\s*\}?")
_MACRO_RE = re.compile(r"\\(?:emph|textit|textbf|textrm|textsf|texttt|textsc|mbox|hbox|"
                       r"url|href|text|mathrm|mathit|mathbf|textsuperscript|textsubscript)\s*")
_CMD_RE = re.compile(r"\\[A-Za-z]+\*?")


def latex_to_text(s):
    """Fold a BibTeX/LaTeX field into readable Unicode.

    Deterministic and lossless enough for comparison and for rendering: accents
    become combining marks and are then NFC-composed, braces are dropped, and
    known macros get their character.
    """
    if not s:
        return ""
    out = s
    for k, v in sorted(LATEX_SPECIALS.items(), key=lambda kv: -len(kv[0])):
        out = out.replace(k, v)
    prev = None
    while prev != out:  # accents can nest ({\'{\i}})
        prev = out
        out = _ACCENT_RE.sub(lambda m: unicodedata.normalize(
            "NFC", m.group(2) + LATEX_ACCENTS.get(m.group(1), "")), out)
    out = _MACRO_RE.sub("", out)
    out = _CMD_RE.sub("", out)
    out = out.replace("---", "\u2014").replace("--", "\u2013")
    out = out.replace("{", "").replace("}", "")
    out = re.sub(r"\s+", " ", out).strip()
    return out


def strip_diacritics(s):
    if not s:
        return ""
    d = unicodedata.normalize("NFKD", s)
    d = "".join(ch for ch in d if not unicodedata.combining(ch))
    # stroked letters that NFKD does not decompose
    for a, b in (("\u00f8", "o"), ("\u00d8", "O"), ("\u0142", "l"), ("\u0141", "L"),
                 ("\u0111", "d"), ("\u0110", "D"), ("\u00df", "ss"), ("\u00e6", "ae"),
                 ("\u00c6", "AE"), ("\u0153", "oe"), ("\u0152", "OE"), ("\u0131", "i")):
        d = d.replace(a, b)
    return d


PUNCT_FOLD = {
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-",
    "\u2015": "-", "\u2212": "-", "\uff0d": "-", "\u00ad": "",
    "\uff0c": ",", "\uff1b": ";", "\uff1a": ":", "\uff01": "!", "\uff1f": "?",
    "\uff08": "(", "\uff09": ")", "\uff3b": "[", "\uff3d": "]",
    "\u3002": ".", "\u3001": ",", "\u300a": "<", "\u300b": ">",
    "\u201c": '"', "\u201d": '"', "\u00a0": " ", "\u3000": " ",
}

_CJK_RE = re.compile(u"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff]")
_LATIN_RE = re.compile(r"[A-Za-z\u00c0-\u024f]")


def has_cjk(s):
    return bool(s) and bool(_CJK_RE.search(s))


def has_latin(s):
    return bool(s) and bool(_LATIN_RE.search(s))


def cjk_ratio(s):
    if not s:
        return 0.0
    n = sum(1 for ch in s if _CJK_RE.match(ch))
    return n / float(len(re.sub(r"\s+", "", s)) or 1)


def fold_punct(s, lower=True):
    if not s:
        return ""
    out = unicodedata.normalize("NFKC", s)
    out = "".join(PUNCT_FOLD.get(ch, ch) for ch in out)
    if lower:
        out = out.casefold()
    return out


def norm_key(s, drop_articles=True):
    """Comparison key: no accents, no punctuation, no spaces, no case.

    Digits survive -- years, volumes and 'BERT2' must stay distinguishable.
    Article-stripping is English-only and only at the head, because Chinese
    titles have no articles and stripping CJK prefixes would merge nonsense.
    """
    if not s:
        return ""
    s = latex_to_text(s) if ("\\" in s or "{" in s) else s
    s = fold_punct(s, lower=True)
    s = strip_diacritics(s)
    if drop_articles and has_latin(s) and not has_cjk(s):
        s = re.sub(r"^(the|a|an)\s+", "", s)
    s = re.sub(r"[^0-9a-z\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff]+", "", s)
    return s


def words(s):
    """Latin word tokens plus CJK bigrams -- a unit for overlap scoring."""
    if not s:
        return []
    s = fold_punct(strip_diacritics(s), lower=True)
    toks = re.findall(r"[a-z0-9]+", s)
    cjk = re.findall(u"[\u3400-\u4dbf\u4e00-\u9fff]+", s)
    for run in cjk:
        if len(run) == 1:
            toks.append(run)
        else:
            toks.extend(run[i:i + 2] for i in range(len(run) - 1))
    return toks


def dice(a, b):
    """Sorensen-Dice over multisets of tokens."""
    if not a or not b:
        return 0.0
    from collections import Counter
    ca, cb = Counter(a), Counter(b)
    inter = sum((ca & cb).values())
    return 2.0 * inter / (sum(ca.values()) + sum(cb.values()))


def jaccard(a, b):
    if not a or not b:
        return 0.0
    sa, sb = set(a), set(b)
    return len(sa & sb) / float(len(sa | sb))


def char_ngrams(s, n=3):
    s = re.sub(r"\s+", "", fold_punct(strip_diacritics(s or ""), lower=True))
    if len(s) <= n:
        return [s] if s else []
    return [s[i:i + n] for i in range(len(s) - n + 1)]


def ngram_dice(a, b, n=3):
    return dice(char_ngrams(a, n), char_ngrams(b, n))


def prefix_ratio(a, b):
    """Share of the shorter key that is a prefix of the other (truncation guard)."""
    if not a or not b:
        return 0.0
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    return 1.0 if long_.startswith(short) else 0.0


def title_similarity(a, b):
    """Blend of token overlap and character n-gram overlap.

    Tokens alone miss 'BERT-base' vs 'BERT base' style variation; n-grams alone
    over-reward shared boilerplate ('... for natural language processing').
    The geometric mean keeps both honest.
    """
    ka, kb = norm_key(a), norm_key(b)
    if not ka or not kb:
        return 0.0
    if ka == kb:
        return 1.0
    t = dice(words(a), words(b))
    g = ngram_dice(a, b, 3)
    if len(ka) < 12 or len(kb) < 12:
        # short titles: n-grams carry almost all the signal
        return max(t, g)
    return (t * g) ** 0.5 if (t > 0 and g > 0) else 0.0


# ---------------------------------------------------------------- sentences ---

ABBREV = {
    "al", "e.g", "i.e", "etc", "fig", "figs", "eq", "eqs", "ref", "refs", "vs",
    "cf", "resp", "approx", "ca", "no", "nos", "vol", "vols", "pp", "p", "sec",
    "secs", "tab", "tabs", "dr", "prof", "mr", "mrs", "ms", "st", "jr", "sr",
    "inc", "ltd", "co", "corp", "ed", "eds", "eds", "ibid", "op", "cit", "viz",
    "suppl", "ch", "chap", "dept", "univ", "assoc", "soc", "proc", "trans",
    "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
}


def split_sentences(text):
    """Sentence spans for mixed English/Chinese prose.

    Returns [(start, end)] with trailing whitespace trimmed.  Rules: a boundary
    needs terminal punctuation plus a following space/capital/CJK char, or a CJK
    terminal mark, and must not sit inside a bracket, after a known abbreviation,
    or inside a decimal/initials run.
    """
    if not text:
        return []
    spans = []
    n = len(text)
    depth = 0
    start = 0
    i = 0
    while i < n:
        ch = text[i]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif ch in ".!?" and depth == 0:
            nxt = text[i + 1] if i + 1 < n else " "
            prev = text[i - 1] if i > 0 else " "
            ok = True
            if ch == ".":
                if prev.isdigit() and nxt.isdigit():
                    ok = False
                tail = re.search(r"([A-Za-z][A-Za-z.]*)$", text[max(0, i - 12):i])
                if tail and tail.group(1).lower().strip(".") in ABBREV:
                    ok = False
                if tail and re.fullmatch(r"[A-Za-z]\.", tail.group(1)):
                    ok = False
                if tail and re.fullmatch(r"(?:[A-Za-z]\.)+[A-Za-z]?", tail.group(1)):
                    ok = False
            if ok and (nxt == "" or nxt in " \t\n\r" or has_cjk(nxt) or nxt.isupper()
                       or nxt in "\"'(\u201c\u2018"):
                # a following citation bracket does not end the sentence
                if nxt in " \t\n":
                    j = i + 1
                    while j < n and text[j] in " \t\n":
                        j += 1
                    if j < n and text[j] in "])\u201d\u2019":
                        i += 1
                        continue
                spans.append((start, i + 1))
                start = i + 1
        elif ch in u"\u3002\uff01\uff1f":
            if depth == 0:
                # a closing quote before the pause belongs to the sentence
                end = i + 1
                while end < n and text[end] in u"\u300d\u300f\u201d\uff09)":
                    end += 1
                spans.append((start, end))
                start = end
                i = end - 1
        i += 1
    if start < n:
        spans.append((start, n))
    out = []
    for s, e in spans:
        while s < e and text[s].isspace():
            s += 1
        while e > s and text[e - 1].isspace():
            e -= 1
        if e > s:
            out.append((s, e))
    return out


def sentence_of(spans, pos):
    for idx, (s, e) in enumerate(spans):
        if s <= pos < e:
            return idx
    return len(spans) - 1 if spans else 0


# ------------------------------------------------------------------ helpers ---

def ellipsis(s, limit=90):
    s = re.sub(r"\s+", " ", (s or "").strip())
    if len(s) <= limit:
        return s
    return s[: max(0, limit - 1)].rstrip() + "\u2026"


def num_int(v):
    if v is None:
        return None
    m = re.search(r"\d{1,4}", str(v))
    return int(m.group(0)) if m else None


def norm_pages(pages):
    """'45--67' / '45–67' / '45 - 67' -> '45-67'; keeps article numbers intact."""
    if not pages:
        return ""
    p = latex_to_text(str(pages))
    p = p.replace("\u2013", "-").replace("\u2014", "-").replace("--", "-")
    p = re.sub(r"\s*-\s*", "-", p)
    p = re.sub(r"\s+", " ", p).strip(" .;,")
    return p


def first_page(pages):
    p = norm_pages(pages)
    m = re.match(r"([A-Za-z]?\d+)", p)
    return m.group(1) if m else ""


def is_probably_year(v):
    y = num_int(v)
    return y is not None and 1400 <= y <= 2100


def safe_slice(text, start, end):
    if start is None or end is None or start < 0 or end > len(text or "") or end < start:
        return ""
    return text[start:end]


# ------------------------------------------------------------- identifiers ---
# Kept here (and re-exported by ``record``) so that renderers and parsers can
# normalise an identifier without importing the record model.

_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"<>]+", re.I)
_DOI_RESOLVER_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*|https?://doi\.org/)", re.I)
_ARXIV_RE = re.compile(r"(?:arxiv[:.\s/]*)?(\d{4}\.\d{4,5})(?:v\d+)?", re.I)


def norm_doi(v):
    """Normalise a DOI to bare lowercase form, or '' if it is not one."""
    if not v:
        return ""
    s = str(v).strip()
    s = _DOI_RESOLVER_RE.sub("", s)
    m = _DOI_RE.search(s)
    if not m:
        return ""
    doi = m.group(0).strip().rstrip(".,;)")
    return doi.lower()


def clean_doi(v):
    """Strip a resolver prefix and trailing punctuation but keep the DOI's case.

    DOIs are case-insensitive for resolution, but publishers and journals print
    them in their own casing; rewriting `10.1109/CVPR.2016.90` as
    `10.1109/cvpr.2016.90` in a reference list is a needless change.
    """
    if not v:
        return ""
    s = str(v).strip()
    s = _DOI_RESOLVER_RE.sub("", s)
    m = _DOI_RE.search(s)
    if not m:
        return ""
    return m.group(0).strip().rstrip(".,;)")


def doi_is_structurally_valid(v):
    doi = norm_doi(v)
    if not doi:
        return False
    prefix, _, suffix = doi.partition("/")
    if not re.fullmatch(r"10\.\d{4,9}", prefix):
        return False
    return bool(suffix.strip())


def norm_arxiv(v):
    if not v:
        return ""
    m = _ARXIV_RE.search(str(v).lower())
    return m.group(1) if m else ""


# ------------------------------------------------------ added for paper-intro ---
# Appended to the vendored text toolkit: the writer needs a content signature that
# ignores numbers, and a coverage ratio.  The helpers above are unchanged.

_CJK_CHAR_RE = re.compile(u"[\u3400-\u4dbf\u4e00-\u9fff]")
_EN_STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "of", "for", "in", "on", "at", "to",
    "is", "are", "was", "were", "be", "been", "being", "with", "by", "as",
    "this", "that", "these", "those", "it", "its", "we", "our", "they", "their",
    "which", "while", "where", "when", "how", "can", "may", "also", "such",
    "have", "has", "had", "not", "no", "than", "then", "from", "into", "over",
    "more", "most", "much", "some", "any", "all", "both", "each", "other",
}


def content_signature(text, language="en"):
    """Content tokens of ``text`` for set comparison (numbers dropped).

    A number is never part of a signature: signatures decide whether two sentences
    say the same thing, and two sentences differing only in a number must not look
    identical.
    """
    tokens = []
    for token in words(text or ""):
        if re.fullmatch(r"\d+(?:[.,]\d+)*", token or ""):
            continue
        if _CJK_CHAR_RE.match(token):
            tokens.append(token)
            continue
        low = token.lower()
        if len(low) >= 4 and low not in _EN_STOPWORDS:
            tokens.append(low)
    return tokens


def coverage_ratio(source_tokens, target_tokens):
    """Share of ``source_tokens`` that survive in ``target_tokens``."""
    if not source_tokens:
        return 1.0
    target = set(target_tokens)
    hit = sum(1 for token in source_tokens if token in target)
    return hit / float(len(source_tokens))

def read_str(path):
    """read_text() without the encoding bookkeeping: just the decoded string."""
    result = read_text(path)
    if isinstance(result, tuple):
        return result[0]
    return result


def read_utf8(path):
    """Read a file this skill wrote itself: UTF-8 first, no mojibake guessing.

    ``read_text`` tries several encodings and rejects a result that *looks* like
    mojibake, which is right for a file from the wild but wrong for our own output:
    a CJK-heavy JSON artefact trips that heuristic and comes back decoded as UTF-16
    nonsense.  Artefacts are read with this, inputs with ``read_text``.
    """
    with open(path, "rb") as handle:
        raw = handle.read()
    for encoding in ("utf-8-sig", "utf-8"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return read_str(path)


def read_json(path):
    """Parse a JSON file, trying encodings until one of them is actually JSON."""
    raw = b""
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError:
        return None
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "utf-16", "big5", "latin-1"):
        try:
            text = raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
        try:
            return json.loads(text)
        except ValueError:
            continue
    return None
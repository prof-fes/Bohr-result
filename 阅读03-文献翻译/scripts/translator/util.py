"""Small shared helpers.

Everything here is standard library only, and nothing raises on odd input: the
skill would rather record a diagnostic than lose a whole case to one bad file.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import io
import json
import os
import re
import sys
import unicodedata

SKILL_NAME = "paper-bilingual-translator"
SKILL_VERSION = "1.0.0"
SCHEMA_VERSION = "1.0"

# ---------------------------------------------------------------------------
# logging
# ---------------------------------------------------------------------------

_LOG_PREFIX_RE = re.compile(r"^\[(\d{2}):(\d{2}):(\d{2})\]$")


def _stderr_safe(text):
    """Write to stderr without ever dying on a console encoding error."""
    try:
        sys.stderr.write(text)
        sys.stderr.flush()
    except Exception:
        try:
            buf = getattr(sys.stderr, "buffer", None)
            if buf is not None:
                buf.write(text.encode("utf-8", "replace"))
                buf.flush()
        except Exception:
            pass


def now_iso():
    return _dt.datetime.now().astimezone().replace(microsecond=0).isoformat()


def log(msg, logfile=None):
    """Timestamped progress line to stderr and, when given, to the run log."""
    stamp = _dt.datetime.now().strftime("%H:%M:%S")
    line = "[%s] %s" % (stamp, msg)
    _stderr_safe(line + "\n")
    if logfile:
        try:
            with open(logfile, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except Exception:
            pass
    return line


# ---------------------------------------------------------------------------
# json helpers
# ---------------------------------------------------------------------------


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    except Exception:
        return default


def write_json(path, obj, indent=2):
    ensure_dir(os.path.dirname(os.path.abspath(path)))
    tmp = str(path) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=indent)
        fh.write("\n")
    os.replace(tmp, path)
    return path


def read_jsonl(path):
    rows = []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except Exception:
                    continue
    except FileNotFoundError:
        return []
    return rows


def write_jsonl(path, rows):
    ensure_dir(os.path.dirname(os.path.abspath(path)))
    tmp = str(path) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, path)
    return path


def read_text(path):
    with open(path, "rb") as fh:
        raw = fh.read()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def write_text(path, text):
    ensure_dir(os.path.dirname(os.path.abspath(path)))
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return path


def ensure_dir(path):
    if path:
        os.makedirs(path, exist_ok=True)
    return path


# ---------------------------------------------------------------------------
# hashing
# ---------------------------------------------------------------------------


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return None


def short_hash(obj):
    payload = json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


# ---------------------------------------------------------------------------
# text normalisation
# ---------------------------------------------------------------------------

# Characters that extraction can legitimately emit but that make a source
# string hostile to a translator or to a diff. Each replacement is lossless.
_CHAR_FIX = {
    "\u00ad": "",      # soft hyphen
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl",
    "\ufb03": "ffi", "\ufb04": "ffl", "\ufb05": "st", "\ufb06": "st",
    "\u00a0": " ",     # nbsp
    "\u2007": " ", "\u2008": " ", "\u2009": " ", "\u200a": " ",
    "\u202f": " ", "\u205f": " ", "\u3000": " ",
    "\u200b": "", "\u200c": "", "\u200d": "", "\ufeff": "",
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-",
    "\u2212": "-",     # unicode minus: keep the maths meaning, normalise glyph
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
}

_WS_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")


def clean_text(text):
    """Normalise a source or target string without changing its meaning."""
    if not text:
        return ""
    out = []
    for ch in text:
        out.append(_CHAR_FIX.get(ch, ch))
    s = "".join(out)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = _WS_RE.sub(" ", s)
    s = "\n".join(line.strip() for line in s.split("\n"))
    s = _MULTI_NL_RE.sub("\n\n", s)
    return s.strip()


def one_line(text):
    """Collapse to a single line (for CSV cells, anchors and log lines)."""
    return _WS_RE.sub(" ", (text or "").replace("\n", " ")).strip()


def split_sentences(text):
    """Sentence split that keeps abbreviations and decimals intact.

    Deliberately conservative: it is used for sentence-count parity checks, not
    for cutting a paragraph the translator must see whole.
    """
    if not text:
        return []
    s = one_line(text)
    # protect common abbreviations and numbers
    s = re.sub(r"\b(e\.g|i\.e|et al|vs|Fig|Eq|No|Sec|Dr|Prof|approx|cf|resp)\.",
               lambda m: m.group(1).replace(".", "\u0001"), s)
    s = re.sub(r"(\d)\.(\d)", "\\1\u0002\\2", s)
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(\[\"\u2018\u201c])|(?<=[.!?])$", s)
    out = []
    for p in parts:
        p = p.replace("\u0001", ".").replace("\u0002", ".").strip()
        if p:
            out.append(p)
    return out


def count_sentences(text, lang="en"):
    if lang.startswith("zh"):
        n = len(re.findall(r"[。！？；]", one_line(text)))
        return max(1, n)
    return max(1, len(split_sentences(text)))


# Tokens that usually mean "two words were welded together when a line-end
# hyphen was dropped" (e.g. ``sequencealigned`` from ``sequence-`` + ``aligned``).
_WELD_PREFIXES = (
    "sequence", "position", "token", "multi", "self", "cross", "semi", "non",
    "pre", "post", "sub", "state", "end", "real", "well", "high", "low",
    "long", "short", "full", "open", "fine", "co", "re",
)


def find_hyphen_joins(text):
    """Report suspicious welded tokens so a human/agent can verify them.

    This never rewrites the text: a wrong repair would corrupt the very quote
    the result is supposed to be evidence for.
    """
    found = []
    text = text or ""
    for tok in re.findall(r"[A-Za-z]{12,}", text):
        low = tok.lower()
        for pre in _WELD_PREFIXES:
            if not low.startswith(pre):
                continue
            rest = low[len(pre):]
            if len(rest) < 5:
                continue
            # ``pre`` + a word that clearly starts a new morpheme
            if rest[:2] in ("al", "ed", "at", "is", "in", "ar", "or", "to", "of"):
                found.append(tok)
                break
    # ``English-to-German`` extracted as ``Englishto-German``: a dropped hyphen
    # swallowed the space too, which is visible as a function word inside a word
    for m in re.finditer(r"[A-Za-z]{4,}(?:to|of|and|in)(?=[A-Z][a-z])", text):
        found.append(m.group(0))
    return unique_preserve(found)


def is_cjk(text):
    if not text:
        return False
    cjk = len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]", text))
    letters = len(re.findall(r"[A-Za-z]", text))
    return cjk > 0 and cjk >= letters * 0.5


def detect_lang(text):
    """Coarse language guess: ``zh`` or ``en`` (enough to pick check rules)."""
    if not text:
        return "en"
    cjk = len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if cjk == 0:
        return "en"
    if latin == 0:
        return "zh"
    return "zh" if cjk >= latin * 0.3 else "en"


def ascii_letter_ratio(text):
    if not text:
        return 0.0
    letters = sum(1 for ch in text if ("a" <= ch <= "z") or ("A" <= ch <= "Z"))
    visible = sum(1 for ch in text if not ch.isspace())
    return letters / visible if visible else 0.0


def truncate(text, limit):
    text = text or ""
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "\u2026"


def safe_relpath(path, root):
    try:
        return os.path.relpath(path, root)
    except Exception:
        return path


def unique_preserve(items):
    seen = set()
    out = []
    for it in items:
        if it in seen:
            continue
        seen.add(it)
        out.append(it)
    return out


def clamp(value, low, high):
    return max(low, min(high, value))


def norm_key(text):
    """Key used to compare terms: lowercase, single spaces, no trailing s."""
    s = unicodedata.normalize("NFKC", one_line(text or "")).lower()
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def open_text_stream(path):
    """Open a possibly-BOM'd UTF-8 file for reading."""
    return io.open(path, "r", encoding="utf-8-sig")

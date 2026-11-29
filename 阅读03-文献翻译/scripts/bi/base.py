"""Small shared helpers: file IO, hashes, language statistics, logging, sentences.

Everything here is standard library only (Python 3.8+) and side-effect free apart
from the explicit write helpers.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

SKILL_VERSION = "2.0.0"
MANIFEST_SCHEMA = "paper-translate/manifest/2"
RESULT_SCHEMA = "paper-translate/result/2"

STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_FAILED = "failed"
STATUS_REFUSED = "refused"

# ---------------------------------------------------------------- text input

_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "cp1252", "latin-1")


def read_text(path):
    """Read a text file, trying the encodings that show up in real submissions."""
    raw = Path(path).read_bytes()
    for enc in _ENCODINGS:
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def read_json(path):
    """Read JSON produced by us or by the platform (BOM tolerant)."""
    return json.loads(read_text(path))


def write_text(path, text):
    """Write UTF-8 without BOM, creating parents; atomic on the same volume."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, str(path))
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def write_json(path, obj, indent=1):
    write_text(path, json.dumps(obj, ensure_ascii=False, indent=indent,
                                sort_keys=False) + "\n")


def write_csv(path, header, rows):
    """RFC-4180 CSV, UTF-8 no BOM, \\n line endings, no trailing blank row."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = []
    import io
    sio = io.StringIO()
    writer = csv.writer(sio, lineterminator="\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(header)
    for row in rows:
        writer.writerow(["" if c is None else str(c) for c in row])
    buf.append(sio.getvalue())
    write_text(path, "".join(buf))


def read_csv(path):
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        return [row for row in csv.DictReader(fh)]


# ---------------------------------------------------------------- hashes

def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def short_hash(text, n=10):
    return sha256_text(text)[:n]


# ---------------------------------------------------------------- text utilities

_WS_RE = re.compile(r"[ \t\u00a0\u2000-\u200a\u202f\u205f\u3000]+")
_SPACE_EDGE_RE = re.compile(r"^\s+|\s+$")


def norm_ws(text):
    """Collapse horizontal whitespace; keep the string on one line."""
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _WS_RE.sub(" ", text.replace("\n", " "))
    return _SPACE_EDGE_RE.sub("", text)


def squeeze(text):
    """Whitespace-free form used for comparing text across line joins."""
    return re.sub(r"\s+", "", text or "")


def is_cjk(ch):
    cp = ord(ch)
    return (0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF
            or 0xF900 <= cp <= 0xFAFF or 0x3040 <= cp <= 0x30FF
            or 0xAC00 <= cp <= 0xD7AF)


CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]")
LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'\u2019-]*")


def cjk_chars(text):
    return CJK_RE.findall(text or "")


def cjk_ratio(text):
    """Share of CJK characters among all non-space characters."""
    if not text:
        return 0.0
    packed = re.sub(r"\s+", "", text)
    if not packed:
        return 0.0
    return len(cjk_chars(packed)) / float(len(packed))


def latin_word_count(text):
    return len(LATIN_WORD_RE.findall(text or ""))


def char_len(text):
    return len(re.sub(r"\s+", "", text or ""))


def truncate(text, limit):
    text = text or ""
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "\u2026"


def sentence_split_en(text):
    """Split English prose into sentences without losing abbreviations."""
    text = (text or "").strip()
    if not text:
        return []
    protected = [
        r"\bet al", r"\be\.g", r"\bi\.e", r"\bvs", r"\bcf", r"\bFig", r"\bFigs",
        r"\bEq", r"\bEqs", r"\bSec", r"\bSecs", r"\bTab", r"\bNo", r"\bNos",
        r"\bDr", r"\bProf", r"\bMr", r"\bMs", r"\bapprox", r"\bal", r"\bRef",
        r"\bRefs", r"\bresp", r"\bversion", r"\bviz", r"\betc", r"\bInc",
    ]
    guard = re.compile(r"(?:%s)\.$" % "|".join(protected), re.IGNORECASE)
    parts = []
    buf = ""
    tokens = re.split(r"(?<=[.!?\u3002\uff01\uff1f])\s+", text)
    for tok in tokens:
        buf = (buf + " " + tok).strip() if buf else tok
        ended = re.search(r"[.!?\u3002\uff01\uff1f]$", buf) is not None
        if not ended:
            continue
        if guard.search(buf):
            continue
        if re.search(r"\b[A-Z]\.$", buf):  # initials like "A." (authors)
            continue
        parts.append(buf.strip())
        buf = ""
    if buf.strip():
        parts.append(buf.strip())
    return [p for p in parts if p]


def sentence_split_zh(text):
    text = (text or "").strip()
    if not text:
        return []
    parts = re.split(r"(?<=[\u3002\uff01\uff1f\uff1b])\s*", text)
    return [p for p in (s.strip() for s in parts) if p]


def sentence_split(text, target_lang="zh"):
    """Split source text (usually English) into sentences for anchors."""
    if not text:
        return []
    if cjk_ratio(text) > 0.4:
        return sentence_split_zh(text)
    return sentence_split_en(text)


_CAPTION_LABEL_RE = re.compile(
    r"^\s*(?:Figure|Fig\.|Table|Tab\.|Scheme|Chart|Equation|Eq\.)\s*\(?\d", re.IGNORECASE)
_CAPTION_SEP_RE = re.compile(r"^\s*[:.:|\u2014\u2013-]")


def is_caption(text):
    """A figure/table label only makes the block a caption when it reads like one.

    "Table 1: BLEU scores" and "Figure 2 Model architecture" are captions;
    "Table 1 reports BLEU on three test sets." is body text that happens to
    reference a table - that false positive poisons kind classification and the
    caption priority in the batch planner.
    """
    text = (text or "").strip()
    match = _CAPTION_LABEL_RE.match(text)
    if not match:
        return False
    rest = text[match.end():]
    if _CAPTION_SEP_RE.match(rest):
        return True
    body = text.rstrip()
    return len(body) <= 110 and not body.endswith((".", "\u3002"))


def dedupe(seq):
    seen = set()
    out = []
    for item in seq:
        key = item
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def safe_name(text, limit=48):
    text = unicodedata.normalize("NFKC", text or "").strip()
    text = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff._-]+", "-", text)
    return (text.strip("-") or "x")[:limit]


def relposix(path, root):
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except Exception:
        return str(path).replace("\\", "/")


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


# ---------------------------------------------------------------- logging

class RunLog:
    """Append-only log that is both printed and persisted as run.log."""

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.lines = []
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, message, **fields):
        parts = [message]
        for key, value in fields.items():
            parts.append("%s=%s" % (key, value))
        line = "[%s] %s" % (time.strftime("%H:%M:%S"), " ".join(parts))
        self.lines.append(line)
        # progress goes to stderr so that stdout stays machine-readable (the
        # `next` payload and the `status` table are parsed by agents).
        try:
            print(line, file=sys.stderr)
        except UnicodeEncodeError:
            print(line.encode("ascii", "replace").decode("ascii"), file=sys.stderr)
        if self.path:
            with open(self.path, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(line + "\n")
        return line

    def blank(self):
        self.lines.append("")
        if self.path:
            with open(self.path, "a", encoding="utf-8", newline="\n") as fh:
                fh.write("\n")


def utf8_stdio():
    """Make stdout/stderr survive a cp1252/cp936 console without crashing."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

"""Small, dependency-free helpers: robust text IO, hashing, ordering, CSV/JSON writing.

Everything in latexforge is standard library only.  This module is deliberately
dumb: it never guesses an encoding it cannot prove, and it records what it did.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sys

ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "latin-1")


def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def read_text(path, default=""):
    """Read a text file, remembering the encoding that worked.

    Returns (text, encoding).  Undecodable bytes are replaced, never raised:
    a half-broken .tex still has to be scanned and reported on.
    """
    try:
        raw = read_bytes(path)
    except (OSError, IOError):
        return default, "missing"
    if not raw:
        return "", "empty"
    for enc in ENCODINGS:
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        if enc in ("utf-8-sig", "utf-8") and "\x00" in text[:4096]:
            continue
        return text, enc
    return raw.decode("utf-8", "replace"), "utf-8/replace"


def write_text(path, text, newline="\n"):
    """Write UTF-8 without BOM.  Creates parent directories."""
    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    if newline != "\n":
        text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", newline)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    return path


def write_json(path, obj, indent=2):
    return write_text(path, json.dumps(obj, ensure_ascii=False, indent=indent) + "\n")


def read_json(path, default=None):
    text, _ = read_text(path, "")
    if not text.strip():
        return default
    for enc in ("utf-8-sig",):
        try:
            return json.loads(text)
        except ValueError:
            pass
    try:
        return json.loads(text, strict=False)
    except ValueError:
        return default


def sha256_file(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    except (OSError, IOError):
        return None
    return h.hexdigest()


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def rel(path, base):
    """POSIX-style path relative to base, or the absolute path when outside."""
    try:
        r = os.path.relpath(path, base)
    except ValueError:
        return path.replace("\\", "/")
    return r.replace("\\", "/")


def norm(path):
    return os.path.normpath(os.path.abspath(path))


def ext(path):
    return os.path.splitext(path)[1].lower()


def natural_key(name):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", str(name))]


def walk_files(root, skip_dirs=None, max_files=4000):
    """Deterministic recursive file walk (sorted), skipping build/cache dirs."""
    skip = set(skip_dirs or ())
    skip.update({".git", "__pycache__", ".pytest_cache", ".mypy_cache", "node_modules",
                 ".ipynb_checkpoints", "_minted", ".texcache"})
    out = []
    if os.path.isfile(root):
        return [root]
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip and not d.startswith("."))
        for name in sorted(filenames):
            if name.startswith(".") and name not in (".latexmkrc",):
                continue
            out.append(os.path.join(dirpath, name))
            if len(out) >= max_files:
                return out
    return out


def clip(text, n=200):
    text = (text or "").replace("\r", " ").replace("\n", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text[: n - 1] + "…" if len(text) > n else text


def csv_write(path, rows, header=None):
    """Write CSV with a UTF-8 BOM-free encoding and RFC-4180 quoting."""
    import csv

    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        if header:
            w.writerow(header)
        for row in rows:
            w.writerow(["" if v is None else v for v in row])
    return path


def csv_read(path):
    import csv

    text, _ = read_text(path, "")
    if not text.strip():
        return []
    try:
        return [row for row in csv.reader(io.StringIO(text)) if any(c.strip() for c in row)]
    except Exception:
        return []


def die(msg, code=1):
    sys.stderr.write("latexforge: %s\n" % msg)
    raise SystemExit(code)

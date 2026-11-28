"""Number handling shared by the writer and the verifier.

One place decides what counts as a number in prose, what counts as a reference to
the chapter's own structure, and how a value may legitimately be re-rendered
(``0.0003`` vs ``3e-4`` vs ``3000`` are the same number only when they are).
Keeping this in one module is what lets the writer declare numbers and the
verifier check them with the same rules.
"""

from __future__ import annotations

import re

NUM_RE = re.compile(
    r"(?<![\w.\-])[+-]?(?:\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)(?![\w])")

#: "表 4-1", "Table 5-2", "第 4 章", "§4.3", "见 4.2 节" -- references, not data.
#: A bare decimal like ``0.1234`` is *not* a section number: treating it as one
#: would let any fabricated decimal slip past the number check.
SECTION_REF_RE = re.compile(
    r"(?:表|图|附录|第|Table|Figure|Section|Chapter|Sec\.|§|Tab\.)[\s\u00a0]*"
    r"[\dA-Za-z]+(?:[.\-–]\d+)*")
SECTION_NUM_RE = re.compile(
    r"(?:见|参见|see|Sections?|§)\s*\d+(?:\.\d+){1,2}(?![\w.])", re.I)

#: a provenance locator printed in prose: ``conf\train.yaml:7``, ``logs/x.log:12``
LOCATOR_RE = re.compile(
    r"[\w./\\\-]+\.(?:yaml|yml|json|jsonl|log|out|err|py|sh|csv|tsv|md|txt|toml|"
    r"ini|cfg|conf|env|pdf|docx|xlsx):\d+")


def strip_locators(text):
    """Drop ``file:line`` locators: their line numbers are addresses, not values."""
    return LOCATOR_RE.sub(" ", text or "")


def numbers_in_text(text):
    """All numeric tokens in ``text`` as written."""
    return NUM_RE.findall(text or "")


def structural_numbers(text):
    """Numbers that are references to the chapter's own structure."""
    out = []
    for match in SECTION_REF_RE.finditer(text or ""):
        out.extend(NUM_RE.findall(match.group(0)))
    for match in SECTION_NUM_RE.finditer(text or ""):
        out.extend(NUM_RE.findall(match.group(0)))
    return out


def data_numbers(text):
    """Numbers in ``text`` minus the structural ones (order preserved)."""
    structural = set(structural_numbers(text))
    out = []
    for match in NUM_RE.finditer(text or ""):
        token = match.group(0)
        if token in structural and _only_structural(text, match):
            continue
        out.append(token)
    return out


def _only_structural(text, match):
    for ref in SECTION_REF_RE.finditer(text or ""):
        if ref.start() <= match.start() and match.end() <= ref.end():
            return True
    return False


def normalize(value):
    """A comparison key for a number printed anywhere."""
    text = str(value).strip()
    if not text:
        return ""
    try:
        return repr(float(text.replace(",", "")))
    except ValueError:
        return text.lower()


def variants(value):
    """Every spelling of the same value that a chapter may legitimately print."""
    out = set()
    text = str(value).strip()
    if not text:
        return out
    out.add(text)
    try:
        number = float(text.replace(",", ""))
    except ValueError:
        return out
    out.add(repr(number).rstrip("0").rstrip(".") if "." in repr(number) else repr(number))
    for fmt in ("%g", "%.4g", "%.6g", "%.10g", "%d"):
        try:
            out.add(fmt % number)
        except (TypeError, ValueError):
            continue
    if number == int(number):
        out.add("{:,}".format(int(number)))
        out.add(str(int(number)))
    return {v for v in out if v}


def same_value(a, b):
    """True when two printed tokens denote the same number."""
    try:
        return float(str(a).replace(",", "")) == float(str(b).replace(",", ""))
    except (TypeError, ValueError):
        return str(a).strip() == str(b).strip()

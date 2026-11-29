"""The glossary: where a term stops being a suggestion and becomes a constraint.

A row is one English term and the Chinese rendering it must receive. Rows carry
an authority, and the authority decides whether a violation is an error or a
warning:

* `case`      - the case file declared it. Enforced as an error.
* `agent`     - a human/agent accepted it with `terms --set/--accept`. Error.
* `seed`      - matched the bundled seed glossary. Warning unless accepted.
* `discovered`- found in this document (acronym definition, repeated name). Warn.

Terms are only counted where they occur, and a shorter term that always occurs
inside a longer term is marked `covered_by` and not enforced separately - that is
what stops 卷积神经网络 from also demanding 卷积的.
"""

from __future__ import annotations

import re

from . import base

TERM_FIELDS = ["term_id", "source", "target", "status", "kind", "note",
               "occurrences", "pages", "authority", "covered_by"]

STATUSES = ("locked", "keep", "proposed", "rejected")
ENFORCED = ("locked", "keep")

_ACRONYM_RE = re.compile(r"^[A-Z][A-Z0-9]{1,8}$")
_DEFINITION_RE = re.compile(
    r"(?P<name>[A-Z][A-Za-z\u2010-]*(?:\s+(?:of|for|and|in|with|[A-Z][A-Za-z\u2010-]*)){0,5})"
    r"\s*\((?P<acr>[A-Z][A-Z0-9]{1,8})\)")
_DEFINITION_REV_RE = re.compile(
    r"\((?P<acr>[A-Z][A-Z0-9]{1,8})\)\s*(?P<name>[A-Z][A-Za-z\u2010-]*(?:\s+[A-Za-z\u2010-]+){0,5})")
_STOP_PHRASE_START = {
    "we", "the", "this", "these", "those", "our", "in", "on", "for", "with",
    "figure", "table", "section", "eq", "equation", "appendix", "however",
    "moreover", "furthermore", "therefore", "thus", "hence", "although",
    "using", "based", "here", "there", "it", "its", "they", "their", "a", "an",
}


def _plural_alt(token):
    """spelling-tolerant token pattern: normalisation/normalization, model/models."""
    token = token.replace("\u2010", "-")
    pattern = re.escape(token)
    if re.search(r"i[sz]ation$", token):
        pattern = re.escape(token[:-5]) + r"i[sz]ation"
    elif re.search(r"i[sz]e$", token):
        pattern = re.escape(token[:-2]) + r"i[sz]e"
    elif token.endswith("y") and len(token) > 3:
        pattern = re.escape(token[:-1]) + r"(?:y|ies)"
    elif token.endswith("s"):
        pattern = re.escape(token)
    else:
        pattern = re.escape(token) + r"s?"
    return pattern


def pattern_for(source, case_sensitive=False):
    """Regex matching the term with tolerant spacing, hyphens and spelling."""
    tokens = [tok for tok in re.split(r"[\s\-]+", source.strip()) if tok]
    if not tokens:
        return None
    body = r"[\s\u2010-]+".join(_plural_alt(tok) for tok in tokens)
    flags = 0 if case_sensitive else re.IGNORECASE
    return re.compile(r"(?<![\w\u2010-])" + body + r"(?![\w\u2010-])", flags)


def _is_case_sensitive(row):
    source = row.get("source") or ""
    return bool(_ACRONYM_RE.match(source)) or row.get("status") == "keep" \
        or any(ch.isupper() for ch in source[1:])


def _make_row(source, target, status, kind, note, authority):
    return {
        "term_id": "",
        "source": base.norm_ws(source),
        "target": base.norm_ws(target),
        "status": status,
        "kind": kind or "concept",
        "note": base.norm_ws(note),
        "occurrences": 0,
        "pages": [],
        "authority": authority,
        "covered_by": "",
        "unit_ids": [],
    }


# --------------------------------------------------------------------- seeds

def load_seed(path):
    rows = []
    try:
        for raw in base.read_csv(path):
            source = base.norm_ws(raw.get("source") or "")
            target = base.norm_ws(raw.get("target") or "")
            if not source or not target:
                continue
            status = (raw.get("status") or "proposed").strip().lower()
            if status not in ("proposed", "keep", "locked"):
                status = "proposed"
            target_kind = (raw.get("kind") or "concept").strip().lower()
            rows.append(_make_row(source, target, status, target_kind,
                                  raw.get("note") or "", "seed"))
    except Exception:
        return []
    return rows


# --------------------------------------------------------------------- discovery

def discover_terms(units, min_occurrences=3, limit=60):
    """Terms the document itself declares: acronym definitions and repeated names.

    Only translatable paragraphs are mined. The reference list and the author
    block are full of capitalised names ("Yoshua Bengio") that would otherwise
    become "terms" nobody wants a translation for.
    """
    found = {}
    scoped = [unit for unit in units if unit.get("translatable", True)]
    full_text = "\n".join(unit["text"] for unit in scoped)
    for match in _DEFINITION_RE.finditer(full_text):
        acronym = match.group("acr")
        name = base.norm_ws(match.group("name"))
        if acronym in found or len(name.split()) < 2:
            continue
        if name.split()[0].lower() in _STOP_PHRASE_START:
            continue
        found[acronym] = _make_row(acronym, acronym, "keep", "abbrev",
                                   "document defines %s (%s); keep the acronym"
                                   % (name, acronym), "discovered")
    for match in _DEFINITION_REV_RE.finditer(full_text):
        acronym = match.group("acr")
        name = base.norm_ws(match.group("name"))
        if acronym in found or len(name.split()) < 2:
            continue
        found[acronym] = _make_row(acronym, acronym, "keep", "abbrev",
                                   "document defines %s (%s); keep the acronym"
                                   % (name, acronym), "discovered")

    # repeated capitalised phrases, e.g. "Multi-Head Attention"
    phrase_re = re.compile(r"\b([A-Z][A-Za-z\u2010-]+(?:\s+[A-Z][A-Za-z\u2010-]+){1,3})\b")
    counts = {}
    for match in phrase_re.finditer(full_text):
        phrase = match.group(1)
        if phrase.split()[0].lower() in _STOP_PHRASE_START:
            continue
        if len(phrase) < 8:
            continue
        counts[phrase] = counts.get(phrase, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    for phrase, count in ranked:
        if len(found) >= limit:
            break
        if count < min_occurrences:
            continue
        key = phrase.lower()
        if any(row["source"].lower() == key for row in found.values()):
            continue
        found[phrase] = _make_row(phrase, "", "proposed", "concept",
                                  "repeated %d times in this document" % count,
                                  "discovered")
    return list(found.values())[:limit]


# --------------------------------------------------------------------- build

def build(units, case_rows=None, seed_rows=None, min_occurrences=2, warn=None):
    """Merge case/seed/discovered rows into one glossary with counts."""
    warn = warn or (lambda *a, **k: None)
    rows = []
    seen = {}

    def add(row, priority):
        key = row["source"].strip().lower()
        if not key:
            return
        if key in seen:
            existing = seen[key]
            if priority > existing["_priority"]:
                existing.update({k: row[k] for k in
                                 ("target", "status", "authority", "kind", "note")})
                existing["_priority"] = priority
            return
        row["_priority"] = priority
        seen[key] = row
        rows.append(row)

    for row in case_rows or []:
        if row.get("source") and row.get("target"):
            declared = (row.get("status") or "").strip().lower()
            status = "keep" if declared in ("keep", "locked", "fixed") and row["source"] == row["target"] \
                else ("keep" if declared == "keep" else "locked")
            add(_make_row(row["source"], row["target"], status,
                          row.get("kind") or "concept",
                          row.get("note") or "declared by the case", "case"), 3)

    unit_texts = [unit["text"] for unit in units]
    if seed_rows:
        for seed in seed_rows:
            pattern = pattern_for(seed["source"], _is_case_sensitive(seed))
            if pattern is None:
                continue
            hits = sum(len(pattern.findall(text)) for text in unit_texts)
            if hits < 1:
                continue
            status = "keep" if seed["status"] == "keep" else "proposed"
            row = _make_row(seed["source"], seed["target"], status, seed["kind"],
                            seed["note"], "seed")
            if hits >= min_occurrences and status == "proposed":
                row["note"] = (row["note"] + "; " if row["note"] else "") + \
                    "matched %d times, accept to enforce" % hits
            add(row, 1)

    for row in discover_terms(units):
        add(row, 0)

    _count_occurrences(rows, units)
    _resolve_overlap(rows, units)
    for index, row in enumerate(rows, start=1):
        row["term_id"] = "G%03d" % index
        row.pop("_priority", None)
    return rows


def _count_occurrences(rows, units):
    for row in rows:
        pattern = pattern_for(row["source"], _is_case_sensitive(row))
        total = 0
        pages = []
        unit_ids = []
        if pattern is None:
            continue
        for unit in units:
            hits = len(pattern.findall(unit["text"]))
            if not hits:
                continue
            total += hits
            unit_ids.append(unit["id"])
            for page in unit.get("pages") or [unit.get("page")]:
                if page is not None and page not in pages:
                    pages.append(page)
        row["occurrences"] = total
        row["pages"] = sorted(pages)
        row["unit_ids"] = unit_ids


def _resolve_overlap(rows, units):
    """Mark a term as covered when every occurrence sits inside a longer term."""
    enforced = [r for r in rows if r["occurrences"] > 0]
    if len(enforced) < 2:
        return
    spans_by_row = {}
    for row in enforced:
        pattern = pattern_for(row["source"], _is_case_sensitive(row))
        if pattern is None:
            spans_by_row[row["source"]] = {}
            continue
        per_unit = {}
        for unit in units:
            spans = [(m.start(), m.end()) for m in pattern.finditer(unit["text"])]
            if spans:
                per_unit[unit["id"]] = spans
        spans_by_row[row["source"]] = per_unit
    for row in enforced:
        mine = spans_by_row.get(row["source"]) or {}
        if not mine:
            continue
        longer = []
        for other in enforced:
            if other is row or len(other["source"]) <= len(row["source"]):
                continue
            theirs = spans_by_row.get(other["source"]) or {}
            if not theirs:
                continue
            covered_all = True
            for unit_id, spans in mine.items():
                outers = theirs.get(unit_id) or []
                for start, end in spans:
                    if not any(s <= start and end <= e for s, e in outers):
                        covered_all = False
                        break
                if not covered_all:
                    break
            if covered_all:
                longer.append(other["source"])
        if longer:
            longer.sort(key=len, reverse=True)
            row["covered_by"] = longer[0]


# --------------------------------------------------------------------- queries

def enforced_rows(rows, include_covered=False):
    out = []
    for row in rows:
        if row.get("status") not in ENFORCED:
            continue
        if row.get("covered_by") and not include_covered:
            continue
        if not row.get("target"):
            continue
        out.append(row)
    return out


def for_units(rows, unit_ids):
    """The subset of glossary rows that occur in these units (payload helper)."""
    wanted = set(unit_ids)
    out = [row for row in rows if set(row.get("unit_ids") or []) & wanted]
    order = {"case": 0, "agent": 1, "seed": 2, "discovered": 3}
    out.sort(key=lambda r: (order.get(r.get("authority"), 9), -r.get("occurrences", 0),
                            r.get("source", "")))
    return out


def update(rows, source, target=None, status=None, kind=None, note=None):
    """Edit one row in place; returns the row or None."""
    key = base.norm_ws(source).lower()
    for row in rows:
        if row["source"].lower() == key:
            if target is not None:
                row["target"] = base.norm_ws(target)
            if status is not None:
                row["status"] = status
                if status in ENFORCED:
                    row["authority"] = "agent"
            if kind is not None:
                row["kind"] = kind
            if note is not None:
                row["note"] = base.norm_ws(note)
            return row
    return None


def accept(rows, min_occurrences=2, kinds=None):
    accepted = 0
    for row in rows:
        if row["status"] != "proposed":
            continue
        if row["occurrences"] < min_occurrences:
            continue
        if kinds and row["kind"] not in kinds:
            continue
        if not row.get("target"):
            continue
        row["status"] = "locked"
        row["authority"] = "agent"
        row["note"] = (row["note"] + "; " if row["note"] else "") + "accepted by agent"
        accepted += 1
    return accepted


def to_rows(rows):
    out = []
    for row in rows:
        out.append([row.get("term_id"), row.get("source"), row.get("target"),
                    row.get("status"), row.get("kind"), row.get("note"),
                    row.get("occurrences"), ",".join(str(p) for p in row.get("pages") or []),
                    row.get("authority"), row.get("covered_by") or ""])
    return out


def summary(rows):
    locked = [r for r in rows if r["status"] in ENFORCED]
    return {
        "terms": len(rows),
        "enforced": len(locked),
        "locked": len([r for r in rows if r["status"] == "locked"]),
        "keep": len([r for r in rows if r["status"] == "keep"]),
        "proposed": len([r for r in rows if r["status"] == "proposed"]),
        "covered": len([r for r in rows if r.get("covered_by")]),
        "with_occurrences": len([r for r in rows if r.get("occurrences")]),
    }

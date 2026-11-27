"""Terminology control: extract candidates, lock a glossary, enforce it.

The point of this module is that a glossary stops being advice in a prompt and
becomes a check that can fail. A term is only *enforced* once its status is
``locked`` (or ``keep``), and enforcement is by string search over the finished
translation, per paragraph, so a violation names the paragraph it is in.

Statuses
--------
``locked``    the target rendering is fixed; every occurrence must use it
``keep``      keep the source form verbatim (acronyms, model names, file formats)
``proposed``  a suggestion with a target but no enforcement yet
``rejected``  explicitly not a term; never reported again

Term ids are stable (``T0007``) so a glossary can be reviewed, edited and
re-applied without renumbering work already done.
"""

from __future__ import annotations

import csv
import os
import re
from functools import lru_cache

from . import util

STATUS_LOCKED = "locked"
STATUS_KEEP = "keep"
STATUS_PROPOSED = "proposed"
STATUS_REJECTED = "rejected"
ENFORCED = (STATUS_LOCKED, STATUS_KEEP)

KIND_ACRONYM = "acronym"
KIND_PHRASE = "phrase"
KIND_WORD = "word"

CSV_COLUMNS = ["term_id", "source", "target", "status", "kind",
               "occurrences", "pages", "note", "covered_by"]

# Words that look like terms but are not worth a glossary row.
STOP_ACRONYMS = {
    "PDF", "HTML", "HTTP", "HTTPS", "URL", "URI", "API", "CPU", "GPU", "RAM",
    "USB", "ISO", "IEEE", "ACM", "USA", "UK", "EU", "FIG", "EQ", "REF", "ET",
    "AL", "EG", "IE", "VS", "CF", "II", "III", "IV", "VI", "VII", "VIII",
    "TABLE", "APPENDIX", "NOTE", "SEE", "THE", "AND", "FOR", "WITH", "THIS",
}

# Generic English words that must never become a "term" on their own.
STOP_WORDS = {
    "the", "and", "for", "with", "that", "this", "from", "have", "has", "are",
    "was", "were", "which", "these", "those", "such", "than", "then", "there",
    "their", "they", "them", "when", "where", "while", "would", "could",
    "should", "also", "into", "over", "under", "about", "more", "most", "much",
    "many", "some", "only", "very", "well", "both", "each", "other", "same",
    "used", "use", "using", "based", "given", "shown", "show", "shows", "one",
    "two", "three", "first", "second", "third", "new", "our", "its", "can",
    "may", "not", "however", "therefore", "thus", "between", "within",
    "because", "during", "after", "before", "here", "figure", "table",
    "section", "equation", "paper", "work", "results", "result", "approach",
    "method", "methods", "study", "propose", "proposed", "propose", "compare",
    "compared", "different", "several", "various", "large", "small", "high",
    "low", "good", "better", "best", "important", "significant", "recent",
    "however", "further", "general", "number", "case", "case", "part", "time",
    "way", "type", "types", "form", "forms", "level", "levels",
}

DEFINITION_PATTERNS = [
    # Full Name (ABC)
    re.compile(r"\b([A-Z][A-Za-z0-9\-]+(?:\s+[A-Za-z0-9\-]+){1,5})\s*\(([A-Z][A-Z0-9]{1,7})s?\)"),
    # ABC (Full Name)
    re.compile(r"\b([A-Z][A-Z0-9]{1,7})s?\s*\(([A-Z][A-Za-z0-9\-]+(?:\s+[A-Za-z0-9\-]+){1,5})\)"),
]

CAP_PHRASE = re.compile(
    r"\b([A-Z][a-z][A-Za-z\-]*(?:\s+(?:of|for|and|to|in)\s+|\s+)[A-Z][A-Za-z\-]*"
    r"(?:(?:\s+(?:of|for|and|to|in)\s+|\s+)[A-Z][A-Za-z\-]*){0,2})\b")

# Domain head words: a repeated phrase ending in one of these is worth proposing.
DOMAIN_HEADS = (
    "network", "networks", "layer", "layers", "attention", "model", "models",
    "encoder", "decoder", "embedding", "embeddings", "gradient", "gradients",
    "loss", "function", "functions", "training", "inference", "translation",
    "dataset", "data", "corpus", "token", "tokens", "tokenizer", "sequence",
    "sequences", "representation", "representations", "dimension", "vector",
    "vectors", "matrix", "probability", "distribution", "optimization",
    "regularization", "architecture", "block", "module", "head", "query",
    "key", "value", "position", "positional", "normalization", "convolution",
    "recurrence", "beam", "search", "metric", "metrics", "score", "accuracy",
    "parameter", "parameters", "weight", "weights", "cell", "state", "noise",
    "dropout", "mask", "masking", "sampling", "batch", "epoch", "learning",
    "rate", "schedule", "baseline", "ablation", "benchmark", "task", "tasks",
)


# ---------------------------------------------------------------------------
# term matching
# ---------------------------------------------------------------------------


def _is_acronym(source):
    return bool(re.fullmatch(r"[A-Z][A-Z0-9&\-]{1,9}", source or "")) and not any(
        ch.islower() for ch in (source or ""))


def term_pattern(source):
    """Regex for one glossary source form, tolerant of plurals and spacing.

    Cached: the compliance pass matches every term against every unit, so a
    recompile there would dominate the run time on a long paper.
    """
    return _term_pattern(source)


@lru_cache(maxsize=8192)
def _term_pattern(source):
    words = [w for w in re.split(r"\s+", (source or "").strip()) if w]
    if not words:
        return None
    parts = []
    for i, w in enumerate(words):
        w_pat = re.escape(w)
        w_pat = w_pat.replace(r"\-", "[\\-\u2010\u2011]")
        parts.append(w_pat)
    body = r"[\s\-]*".join(parts) if len(parts) > 1 else parts[0]
    # plural tolerance only on the last word
    if words[-1].lower().endswith("y") and len(words[-1]) > 2:
        body += r"(?:ies|ys)?"
    elif not _is_acronym(words[-1]):
        body += r"(?:e?s)?"
    flags = re.IGNORECASE if not _is_acronym(source) else 0
    try:
        return re.compile(r"(?<![A-Za-z0-9])" + body + r"(?![A-Za-z0-9])", flags)
    except re.error:
        return None


def find_matches(source, text):
    pat = term_pattern(source)
    if pat is None or not text:
        return []
    return [m.group(0) for m in pat.finditer(text)]


def count_term(source, text):
    return len(find_matches(source, text))


# ---------------------------------------------------------------------------
# candidate extraction
# ---------------------------------------------------------------------------


def extract_candidates(units, provided=None, seed_rows=None, min_count=2, max_terms=120):
    """Build the glossary from three evidence sources.

    1. terms the case file supplied (authoritative: locked immediately);
    2. matches against the bundled seed glossary (proposed, target prefilled);
    3. terms discovered in this document: acronyms, ``Full Name (ABC)``
       definitions, and repeated capitalised domain phrases (proposed).
    """
    text_by_unit = [(u.id, u.text or "", u.page) for u in units]
    full_text = "\n".join(t for _, t, _ in text_by_unit)
    terms = []
    by_key = {}

    def add(source, target="", status=STATUS_PROPOSED, kind=None, note="", origin=""):
        source = util.clean_text(source)
        if not source or len(source) > 80:
            return None
        key = util.norm_key(source)
        if not key:
            return None
        existing = by_key.get(key)
        if existing:
            if status in ENFORCED and existing["status"] not in ENFORCED:
                existing["status"] = status
                existing["target"] = target or existing["target"]
                existing["note"] = note or existing["note"]
            return existing
        term = {
            "term_id": None,
            "source": source,
            "target": util.clean_text(target),
            "status": status,
            "kind": kind or (_is_acronym(source) and KIND_ACRONYM or KIND_PHRASE),
            "occurrences": 0,
            "pages": [],
            "note": note,
            "origin": origin,
        }
        by_key[key] = term
        terms.append(term)
        return term

    # 1. case-supplied terms
    for row in provided or []:
        t = add(row.get("source"), row.get("target"),
                status=row.get("status") or STATUS_LOCKED,
                note=row.get("note") or "supplied by the case",
                origin="case")
        if t and row.get("status") not in (STATUS_PROPOSED, STATUS_REJECTED):
            t["status"] = row.get("status") or STATUS_LOCKED

    # 2. expansion (case file abbreviations)
    for row in provided or []:
        src = row.get("source") or ""
        if len(src) <= 8 and src.isupper():
            for m in re.finditer(r"\b([A-Z][A-Za-z0-9\-]+(?:\s+[A-Za-z0-9\-]+){1,5})s?\s*\("
                                 + re.escape(src) + r"\)", full_text):
                add(m.group(1), "", status=STATUS_PROPOSED, kind=KIND_PHRASE,
                    note="expansion of %s found in the document" % src, origin="document")

    # 3. seed glossary matches
    for row in seed_rows or []:
        src = row.get("source") or ""
        if not src:
            continue
        n = count_term(src, full_text)
        if n < min_count:
            continue
        status = STATUS_PROPOSED
        target = row.get("target") or ""
        keep = (row.get("status") or "").lower() == STATUS_KEEP
        if keep:
            status = STATUS_KEEP
            target = ""
        t = add(src, target, status=status, kind=row.get("kind") or None,
                note=row.get("note") or "seed glossary (verify before locking)",
                origin="seed")
        if t is not None:
            t["_seed_hits"] = n

    # 4. definitions in the document: Full Name (ABC) / ABC (Full Name)
    for pat in DEFINITION_PATTERNS:
        for m in pat.finditer(full_text):
            a, b = m.group(1), m.group(2)
            acronym, expansion = (b, a) if (b.isupper() and len(b) <= 8) else (a, b)
            if not acronym.isupper() or len(acronym) < 2:
                continue
            if acronym in STOP_ACRONYMS:
                continue
            if count_term(acronym, full_text) < min_count:
                continue
            add(acronym, "", status=STATUS_PROPOSED, kind=KIND_ACRONYM,
                note="defined in text as \"%s\"" % util.truncate(expansion, 60),
                origin="definition")

    # 5. repeated capitalised domain phrases
    seen_phrase = {}
    for m in CAP_PHRASE.finditer(full_text):
        phrase = util.one_line(m.group(1))
        words = phrase.split()
        if not (2 <= len(words) <= 4):
            continue
        if words[-1].lower().strip("-,.") not in DOMAIN_HEADS:
            continue
        seen_phrase[phrase] = seen_phrase.get(phrase, 0) + 1
    for phrase, n in sorted(seen_phrase.items(), key=lambda kv: -kv[1]):
        if n < min_count:
            continue
        add(phrase, "", status=STATUS_PROPOSED, kind=KIND_PHRASE,
            note="repeated %dx in capitals" % n, origin="document")

    # 6. frequent single domain words (lowercase), only when clearly domain-ish
    word_counts = {}
    for w in re.findall(r"\b[a-z][a-z\-]{4,}\b", full_text):
        word_counts[w] = word_counts.get(w, 0) + 1
    for w, n in sorted(word_counts.items(), key=lambda kv: -kv[1])[:400]:
        if n < max(4, min_count * 2):
            break
        if w in STOP_WORDS:
            continue
        if w not in DOMAIN_HEADS and not any(w.endswith(h) for h in ("tion", "ity", "ness")):
            continue
        if w in DOMAIN_HEADS:
            add(w, "", status=STATUS_PROPOSED, kind=KIND_WORD,
                note="domain head word, %dx" % n, origin="document")

    # fill occurrences/pages, then rank and trim
    for t in terms:
        pages = []
        for uid, text, page in text_by_unit:
            if find_matches(t["source"], text):
                if page not in pages:
                    pages.append(page)
        t["occurrences"] = count_term(t["source"], full_text)
        t["pages"] = [p for p in pages if p is not None]
        if "occurrences" in t and t.get("_seed_hits"):
            t["occurrences"] = max(t["occurrences"], t["_seed_hits"])
            t.pop("_seed_hits", None)

    terms = [t for t in terms if t["occurrences"] >= 1]
    terms = _merge_plural_duplicates(terms)
    terms.sort(key=lambda t: (0 if t["status"] in ENFORCED else 1,
                              -t["occurrences"], t["source"].lower()))
    if len(terms) > max_terms:
        keep = [t for t in terms if t["status"] in ENFORCED]
        rest = [t for t in terms if t["status"] not in ENFORCED][: max(0, max_terms - len(keep))]
        terms = keep + rest
    for i, t in enumerate(terms, 1):
        t["term_id"] = "T%04d" % i
    return terms


# ---------------------------------------------------------------------------
# glossary files
# ---------------------------------------------------------------------------


def _merge_plural_duplicates(terms):
    """Collapse ``transformers``/``transformer`` into one row.

    Both spellings arrive from different evidence sources (seed match and
    capitalised-phrase discovery). Keeping two rows would split the enforcement
    count and show the reviewer the same term twice.
    """
    by_base = {}
    out = []
    for term in terms:
        key = util.norm_key(term.get("source"))
        if not key:
            continue
        base = key
        if key.endswith("s") and not key.endswith("ss") and len(key) > 4:
            base = key[:-1]
        other = by_base.get(base)
        if other is None:
            by_base[base] = term
            out.append(term)
            continue
        keep, drop = other, term
        if (term["status"] in ENFORCED) and (other["status"] not in ENFORCED):
            keep, drop = term, other
        elif (term.get("occurrences") or 0) > (other.get("occurrences") or 0) \
                and other["status"] not in ENFORCED:
            keep, drop = term, other
        keep["occurrences"] = (keep.get("occurrences") or 0) + (drop.get("occurrences") or 0)
        pages = list(keep.get("pages") or [])
        for page in drop.get("pages") or []:
            if page not in pages:
                pages.append(page)
        keep["pages"] = sorted(p for p in pages if p is not None)
        if keep is not other:
            out[out.index(other)] = keep
            by_base[base] = keep
    return out


def load_glossary_csv(path):
    terms = []
    if not os.path.isfile(path):
        return terms
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            src = (row.get("source") or "").strip()
            if not src:
                continue
            pages = row.get("pages") or ""
            term = {
                "term_id": (row.get("term_id") or "").strip() or None,
                "source": src,
                "target": (row.get("target") or "").strip(),
                "status": ((row.get("status") or "").strip().lower() or STATUS_PROPOSED),
                "kind": (row.get("kind") or "").strip() or None,
                "occurrences": _int(row.get("occurrences")),
                "pages": [p for p in re.split(r"[;,\s]+", pages) if p.isdigit()],
                "note": (row.get("note") or "").strip(),
                "covered_by": (row.get("covered_by") or "").strip(),
            }
            terms.append(term)
    return terms


def save_glossary_csv(path, terms):
    util.ensure_dir(os.path.dirname(os.path.abspath(path)))
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for t in terms:
            row = dict(t)
            row["pages"] = ";".join(str(p) for p in (t.get("pages") or []))
            writer.writerow(row)
    return path


def _int(value):
    try:
        return int(str(value).strip())
    except Exception:
        return 0


def load_seed(path):
    return load_glossary_csv(path)


def seed_path():
    """Where the bundled seed glossary lives, relative to this file."""
    here = os.path.dirname(os.path.abspath(__file__))       # scripts/translator
    root = os.path.dirname(os.path.dirname(here))           # submission root
    return os.path.join(root, "reference", "glossary_seed_ml.csv")


def accept_proposed(terms, min_occurrences=2, respect_confirm=True):
    """Lock every proposed term that already has a target.

    Terms whose note starts with ``confirm`` are skipped: they are renderings the
    seed glossary cannot decide on its own (e.g. whether to keep *Transformer* in
    Latin script), and locking them silently would make every paragraph agree on
    a debatable choice.
    """
    n = 0
    for term in terms:
        if term.get("status") != STATUS_PROPOSED:
            continue
        if not (term.get("target") or "").strip():
            continue
        if min_occurrences and (term.get("occurrences") or 0) < min_occurrences:
            continue
        if respect_confirm and (term.get("note") or "").lower().startswith("confirm"):
            continue
        term["status"] = STATUS_LOCKED
        n += 1
    return n


def merge_edits(fresh, previous):
    """Keep human/agent decisions from an earlier glossary run.

    A rebuild only discovers terms; it must never silently undo a locked target
    or resurrect a term someone rejected.
    """
    prev_by_key = {}
    for row in previous:
        key = util.norm_key(row.get("source"))
        if key:
            prev_by_key[key] = row
    used = set()
    for term in fresh:
        key = util.norm_key(term.get("source"))
        old = prev_by_key.get(key)
        if not old:
            continue
        used.add(key)
        status = (old.get("status") or "").lower()
        if status in (STATUS_LOCKED, STATUS_KEEP, STATUS_REJECTED, STATUS_PROPOSED):
            term["status"] = status
        if old.get("target"):
            term["target"] = old["target"]
        if old.get("note"):
            term["note"] = old["note"]
    # terms the user added by hand are not discoverable, so carry them over
    for key, old in prev_by_key.items():
        if key in used:
            continue
        if (old.get("status") or "") in (STATUS_REJECTED,):
            continue
        if not old.get("target"):
            continue
        fresh.insert(0, dict(old))
    return fresh


def lock(terms):
    """Freeze the enforced subset into a hashable record."""
    enforced = [t for t in terms if t.get("status") in ENFORCED and t.get("source")]
    payload = [{"source": t["source"], "target": t.get("target") or "",
                "status": t["status"]} for t in enforced]
    return {
        "locked_at": util.now_iso(),
        "count": len(payload),
        "terms": payload,
        "sha256": util.short_hash(payload),
        "enforced_statuses": list(ENFORCED),
    }


def enforced_terms(terms):
    """Terms whose rendering is checked.

    A term covered by a longer term is skipped: enforcing both would create a
    constraint no translation can satisfy (``convolutional`` -> 卷积的 would have
    to appear inside 卷积神经网络).
    """
    return [t for t in terms
            if t.get("status") in ENFORCED and t.get("source")
            and not (t.get("covered_by") or "").strip()]


def resolve_overlaps(terms, doc_text):
    """Mark terms whose every occurrence sits inside a longer enforced term.

    Runs once, at prepare time, over the whole document: "every occurrence" is
    what makes this safe. ``attention`` is only skipped if it never appears on
    its own, so a standalone mention keeps its own constraint.
    """
    doc_text = doc_text or ""
    locked = [t for t in terms if t.get("status") == STATUS_LOCKED and t.get("source")]
    spans = {}
    for term in locked:
        pattern = term_pattern(term["source"])
        spans[term["source"]] = ([(m.start(), m.end()) for m in pattern.finditer(doc_text)]
                                 if pattern else [])
    for term in terms:
        term["covered_by"] = ""
    for term in locked:
        own = spans.get(term["source"]) or []
        if not own:
            continue
        longer = [t for t in locked
                  if len(t["source"]) > len(term["source"]) and spans.get(t["source"])]
        if not longer:
            continue
        covered = 0
        cover_name = ""
        for start, end in own:
            for other in longer:
                if any(s <= start and end <= e for s, e in spans[other["source"]]):
                    covered += 1
                    cover_name = other["source"]
                    break
        if covered == len(own) and cover_name:
            term["covered_by"] = cover_name
    return terms


# ---------------------------------------------------------------------------
# compliance
# ---------------------------------------------------------------------------


def _spans(term, text):
    pattern = term_pattern(term.get("source"))
    if pattern is None or not text:
        return []
    return [(m.start(), m.end()) for m in pattern.finditer(text)]


def unit_terms(unit_text, terms):
    """Which enforced terms apply to this unit.

    A term only applies if it has at least one occurrence that is *not* inside a
    longer enforced term: ``convolutional`` inside ``convolutional neural
    network`` is already answered by 卷积神经网络, and demanding 卷积的 as well
    would make the constraint impossible to satisfy.
    """
    text = unit_text or ""
    if not text or not terms:
        return []
    present = []
    spans = {}
    for term in terms:
        own = _spans(term, text)
        if own:
            spans[term["source"]] = own
            present.append(term)
    if len(present) <= 1:
        return present
    out = []
    for term in present:
        own = spans[term["source"]]
        longer = [t for t in present
                  if len(t["source"]) > len(term["source"]) and spans.get(t["source"])]
        if not longer:
            out.append(term)
            continue
        for start, end in own:
            inside = False
            for other in longer:
                if any(s <= start and end <= e for s, e in spans[other["source"]]):
                    inside = True
                    break
            if not inside:
                out.append(term)
                break
    return out


def check_target(term, source_text, target_text):
    """Return ``(ok, detail)`` for one enforced term in one unit."""
    if not target_text:
        return False, "no translation"
    if term["status"] == STATUS_KEEP:
        forms = [term["source"]]
        ok = any(_contains_form(target_text, f) for f in forms)
        return ok, "" if ok else "source form %r must be kept" % term["source"]
    target = (term.get("target") or "").strip()
    if not target:
        return False, "locked term has no target"
    alternatives = [a.strip() for a in re.split(r"[/|;]", target) if a.strip()]
    for alt in alternatives:
        if alt and alt in target_text:
            return True, ""
    return False, "expected %r" % " / ".join(alternatives)


def _contains_form(text, form):
    if not form:
        return False
    if form in text:
        return True
    if _is_acronym(form):
        return False
    return bool(re.search(r"(?<![A-Za-z])" + re.escape(form) + r"(?![A-Za-z])",
                          text, re.IGNORECASE))


def compliance(units, translations, terms):
    """Per-term, per-unit enforcement result over the finished translation."""
    enforced = enforced_terms(terms)
    stats = {}
    for t in enforced:
        stats[t["term_id"] or t["source"]] = {
            "term_id": t.get("term_id"), "source": t["source"],
            "target": t.get("target") or "", "status": t["status"],
            "units": 0, "units_ok": 0, "violations": [],
        }
    if not enforced:
        return {"enforced": 0, "checked_units": 0, "violations": 0,
                "terms": stats, "unit_terms": {}}
    per_unit = {}
    total_violations = 0
    checked_units = 0
    for u in units:
        text = u.text or ""
        hits = unit_terms(text, enforced)
        if not hits:
            continue
        checked_units += 1
        target_text = translations.get(u.id, "")
        ids = []
        for t in hits:
            key = t["term_id"] or t["source"]
            ids.append(t.get("term_id") or t["source"])
            entry = stats[key]
            entry["units"] += 1
            ok, detail = check_target(t, text, target_text)
            if ok:
                entry["units_ok"] += 1
            else:
                entry["violations"].append({"unit_id": u.id, "page": u.page,
                                            "detail": detail})
                total_violations += 1
        per_unit[u.id] = ids
    return {
        "enforced": len(enforced),
        "checked_units": checked_units,
        "violations": total_violations,
        "terms": stats,
        "unit_terms": per_unit,
    }


def batch_terms(units_in_batch, terms):
    """The enforced (and proposed) terms present in one batch, for injection.

    Only terms that actually apply to a unit in this batch are injected, so a
    batch payload stays small even when the document glossary is long.
    """
    enforced = [t for t in terms if t.get("status") in ENFORCED]
    proposed = [t for t in terms if t.get("status") == STATUS_PROPOSED and t.get("target")]
    applied = set()
    for unit in units_in_batch:
        for term in unit_terms(unit.text or "", enforced):
            applied.add(term.get("term_id") or term["source"])
    text = "\n".join(u.text or "" for u in units_in_batch)
    picked = []
    seen = set()
    for term in enforced:
        key = term.get("term_id") or term["source"]
        if key not in applied or term["source"] in seen:
            continue
        seen.add(term["source"])
        picked.append({"source": term["source"], "target": term.get("target") or "",
                       "status": term["status"]})
    for term in proposed:
        if term["source"] in seen or not find_matches(term["source"], text):
            continue
        seen.add(term["source"])
        picked.append({"source": term["source"], "target": term.get("target") or "",
                       "status": term["status"]})
    return picked


def score(terms):
    """Compact glossary health summary for result.json."""
    enforced = enforced_terms(terms)
    return {
        "total": len(terms),
        "locked": sum(1 for t in terms if t.get("status") == STATUS_LOCKED),
        "keep": sum(1 for t in terms if t.get("status") == STATUS_KEEP),
        "proposed": sum(1 for t in terms if t.get("status") == STATUS_PROPOSED),
        "rejected": sum(1 for t in terms if t.get("status") == STATUS_REJECTED),
        "enforced": len(enforced),
        "enforced_occurrences": sum(t.get("occurrences") or 0 for t in enforced),
    }

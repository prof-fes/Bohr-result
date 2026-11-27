"""Terminology: build the term table, then sweep the whole document with it.

The failure this module exists for is the one an LLM is worst at: the same
concept written three ways across a manuscript ("fine-tuning", "finetuning",
"Fine Tuning") and an abbreviation defined twice or used before it is defined.
A human editor catches these by reading the whole paper; a chat turn does not.

Two rules keep the sweep honest:

1. Only *typographic* variants are rewritten automatically -- case, hyphen,
   internal space, full-width forms. Two different words for one concept are a
   scientific decision, so they are reported, never applied.
2. A single-word term is never case-normalised automatically unless a provided
   glossary or an explicit definition says which form is right, because
   "transformer" is also a piece of electrical equipment.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from .textutil import (
    STOPWORDS_EN,
    ZH_FUNCTION_CHARS,
    has_cjk,
    sentence_initial_capital,
    words,
)

# Words that make a multi-word sequence a generic phrase rather than a term.
GENERIC_HEADS = {
    "result", "results", "study", "studies", "paper", "work", "works", "method",
    "methods", "approach", "approaches", "effect", "effects", "analysis",
    "performance", "value", "values", "data", "dataset", "datasets", "figure",
    "table", "section", "example", "examples", "case", "cases", "number",
    "numbers", "level", "levels", "set", "sets", "type", "types", "group",
    "groups", "part", "parts", "way", "ways", "time", "times", "year", "years",
    "sample", "samples", "model", "models", "system", "systems", "task",
    "tasks", "score", "scores", "improvement", "difference", "condition",
    "conditions", "experiment", "experiments", "training", "test", "setting",
    "settings", "order", "term", "terms", "aspect", "factor", "factors",
}

# Suffixes that suggest a technical nominal rather than an ordinary phrase.
DOMAIN_SUFFIXES = (
    "tion", "sion", "ment", "ity", "ness", "ance", "ence", "ism", "sis",
    "ics", "graphy", "metry", "scopy", "lysis", "genesis", "plasty", "ectomy",
    "ase", "in", "ogen", "cyte", "phage", "some", "ase", "ide", "ate", "ite",
)

# Chinese phrases that are structure, not terminology.
ZH_STOP_PHRASES = {
    "本文", "本研究", "我们", "结果表明", "结果显示", "值得一提", "综上所述",
    "另一方面", "与此", "同时", "此外", "因此", "然而", "但是", "而且",
    "目前", "近年来", "越来越", "大量", "一种", "这些", "那些", "其中",
    "可以", "能够", "具有", "存在", "进行", "通过", "由于", "为了", "以及",
}

MAX_GLOSSARY_ENTRIES = 60


# --------------------------------------------------------------------------
# Keys and surfaces
# --------------------------------------------------------------------------

_NON_TERM_CHARS = re.compile(r"[\s\-_/·.、，,()（）\[\]【】\u2013\u2014]+")


def term_key(surface: str) -> str:
    """Fold the typographic dimensions a sweep is allowed to normalise.

    Case, hyphens, internal spaces, slashes and full-width punctuation are
    folded. Plurality is deliberately *not* folded: "algorithm" and "algorithms"
    are different grammatical forms of one term, not different spellings.
    """
    folded = _NON_TERM_CHARS.sub("", surface.strip())
    return folded.lower()


def surface_words(surface: str) -> list[str]:
    return [w for w in re.split(r"[\s\-_/·]+", surface.strip()) if w]


def _is_technical_ngram(tokens: list[str]) -> bool:
    if not tokens or len(tokens) < 2:
        return False
    first, last = tokens[0].lower(), tokens[-1].lower()
    if first in STOPWORDS_EN or last in STOPWORDS_EN:
        return False
    if first in GENERIC_HEADS and last in GENERIC_HEADS:
        return False
    if all(token.lower() in GENERIC_HEADS for token in tokens):
        return False
    joined = " ".join(tokens)
    if re.search(r"\d", joined):
        return False
    long_token = any(len(token) >= 5 for token in tokens)
    suffix_hit = any(token.lower().endswith(DOMAIN_SUFFIXES) for token in tokens)
    hyphen = any("-" in token for token in tokens)
    capitalised = sum(1 for token in tokens if token[:1].isupper())
    return bool(long_token or suffix_hit or hyphen or capitalised >= 2)


# --------------------------------------------------------------------------
# Glossary construction
# --------------------------------------------------------------------------

def _surface_pattern(surface: str) -> re.Pattern | None:
    """A regex that matches any typographic variant of `surface`."""
    if has_cjk(surface):
        body = re.escape(surface)
        return re.compile(body)
    parts = surface_words(surface)
    if not parts:
        return None
    body = r"[\s\-]{0,2}".join(re.escape(part) for part in parts)
    return re.compile(r"(?<![A-Za-z0-9])" + body + r"(?![A-Za-z0-9])", re.IGNORECASE)


def _collect_surfaces(pattern: re.Pattern, sentences: list[dict]) -> list[dict]:
    hits: list[dict] = []
    for sentence in sentences:
        for match in pattern.finditer(sentence["text"]):
            hits.append({
                "surface": match.group(0),
                "sentence_id": sentence["sentence_id"],
                "section_id": sentence["section_id"],
                "start": match.start(),
                "end": match.end(),
                "sentence_index": sentence["index"],
                "sentence_text": sentence["text"],
            })
    return hits


ACRONYM_DEF = re.compile(
    r"(?P<expansion>[A-Z][A-Za-z0-9\-]*(?:\s+(?:of|and|for|the|in|to|with|on|a|an)?\s*[A-Za-z0-9\-]+){1,6})"
    r"\s*[\(\（]\s*(?P<abbr>[A-Z][A-Za-z0-9\-]{1,9}s?)\s*[\)\）]"
)
ACRONYM_DEF_REVERSED = re.compile(
    r"\b(?P<abbr>[A-Z][A-Za-z0-9\-]{1,9})\s*[\(\（]\s*"
    r"(?P<expansion>[a-z][a-z0-9\-]*(?:\s+[a-z0-9\-]+){1,6})\s*[\)\）]"
)


def _initials_match(expansion: str, abbr: str) -> bool:
    letters = [w[0].lower() for w in re.split(r"[\s\-]+", expansion) if w]
    target = re.sub(r"[^A-Za-z]", "", abbr).lower()
    if not target or not letters:
        return False
    pointer = 0
    for letter in target:
        while pointer < len(letters) and letters[pointer] != letter:
            pointer += 1
        if pointer >= len(letters):
            return False
        pointer += 1
    return True


def find_abbreviations(sentences: list[dict]) -> dict:
    """Locate acronym definitions, then audit usage against them."""
    definitions: list[dict] = []
    for sentence in sentences:
        for regex in (ACRONYM_DEF, ACRONYM_DEF_REVERSED):
            for match in regex.finditer(sentence["text"]):
                expansion = " ".join(match.group("expansion").split())
                # "The Sparse Adaptor Layer (SAL)" defines "Sparse Adaptor Layer".
                expansion = re.sub(r"^(?:the|a|an)\s+", "", expansion, flags=re.IGNORECASE)
                abbr = match.group("abbr")
                if not _initials_match(expansion, abbr):
                    continue
                if expansion.lower() == abbr.lower():
                    continue
                definitions.append({
                    "abbr": abbr,
                    "expansion": expansion,
                    "sentence_id": sentence["sentence_id"],
                    "sentence_index": sentence["index"],
                    "section_id": sentence["section_id"],
                    "char_start": match.start(),
                    "char_end": match.end(),
                    "plausible_initials": True,
                })
    by_abbr: dict[str, list[dict]] = defaultdict(list)
    for record in definitions:
        by_abbr[re.sub(r"s$", "", record["abbr"]).upper()].append(record)

    usage: dict[str, list[dict]] = defaultdict(list)
    for sentence in sentences:
        for match in re.finditer(r"\b[A-Z][A-Za-z0-9]{1,9}s?\b", sentence["text"]):
            token = match.group(0)
            if token.islower() or token.isdigit():
                continue
            key = re.sub(r"s$", "", token).upper()
            if len(key) < 2 or len(key) > 10:
                continue
            if key not in by_abbr and not re.fullmatch(r"[A-Z0-9]{2,10}", key):
                continue
            usage[key].append({
                "surface": token,
                "sentence_id": sentence["sentence_id"],
                "sentence_index": sentence["index"],
                "start": match.start(),
                "sentence_text": sentence["text"],
            })

    findings: list[dict] = []
    registry: dict[str, dict] = {}
    for key, records in sorted(by_abbr.items()):
        records.sort(key=lambda r: r["sentence_index"])
        first = records[0]
        uses = usage.get(key, [])
        entry = {
            "abbr": first["abbr"],
            "expansion": first["expansion"],
            "defined_at": {"sentence_id": first["sentence_id"], "section_id": first["section_id"]},
            "definition_count": len(records),
            "use_count": len(uses),
            "surfaces": sorted({u["surface"] for u in uses}),
        }
        registry[key] = entry
        if len(records) > 1:
            findings.append({
                "kind": "abbr_defined_twice",
                "abbr": first["abbr"],
                "detail": "defined %d times at %s" % (
                    len(records), ", ".join(r["sentence_id"] for r in records)),
                "severity": "medium",
                "suggestion": "keep the definition at the first occurrence and drop the later one",
            })
        earlier = [u for u in uses if u["sentence_index"] < first["sentence_index"]]
        if earlier:
            findings.append({
                "kind": "abbr_used_before_definition",
                "abbr": first["abbr"],
                "detail": "used at %s before the definition at %s" % (
                    earlier[0]["sentence_id"], first["sentence_id"]),
                "severity": "medium",
                "suggestion": "move the definition to the first use, or spell the term out there",
            })
        cases = sorted({u["surface"] for u in uses if u["surface"] != first["abbr"] and
                        u["surface"].upper() == first["abbr"].upper()})
        if cases:
            findings.append({
                "kind": "abbr_case_variant",
                "abbr": first["abbr"],
                "detail": "spelled %s but also %s" % (first["abbr"], ", ".join(cases)),
                "severity": "low",
                "suggestion": "use %s everywhere" % first["abbr"],
            })
    for key, uses in sorted(usage.items()):
        if key in by_abbr:
            continue
        if len(uses) < 1:
            continue
        registry.setdefault(key, {
            "abbr": uses[0]["surface"],
            "expansion": "",
            "defined_at": None,
            "definition_count": 0,
            "use_count": len(uses),
            "surfaces": sorted({u["surface"] for u in uses}),
        })
        findings.append({
            "kind": "abbr_never_defined",
            "abbr": uses[0]["surface"],
            "detail": "used %d time(s) with no expansion in the text" % len(uses),
            "severity": "low",
            "suggestion": "spell out %s at first use, or confirm it is standard for the venue" % key,
        })
    return {"definitions": definitions, "registry": registry, "findings": findings}


def _english_candidates(sentences: list[dict], limit: int) -> list[dict]:
    counts: Counter = Counter()
    for sentence in sentences:
        tokens = words(sentence["text"])
        lowered = [t.lower() for t in tokens]
        for size in (4, 3, 2):
            for i in range(len(lowered) - size + 1):
                gram = lowered[i:i + size]
                if any(has_cjk(t) for t in gram):
                    continue
                counts[" ".join(gram)] += 1
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], -len(kv[0])))
    kept: list[dict] = []
    kept_grams: list[list[str]] = []
    for gram, count in ordered:
        if count < 3 or len(kept) >= limit:
            break
        tokens = gram.split(" ")
        if not _is_technical_ngram(tokens):
            continue
        if any(set(tokens) <= set(existing) for existing in kept_grams):
            continue
        if any(set(existing) <= set(tokens) and counts[" ".join(existing)] >= count
               for existing in kept_grams):
            continue
        kept.append({"surface": gram, "count": count, "origin": "frequency"})
        kept_grams.append(tokens)
    return kept


def _chinese_candidates(sentences: list[dict], limit: int) -> list[dict]:
    counts: Counter = Counter()
    for sentence in sentences:
        text = sentence["text"]
        runs = re.findall(r"[\u4e00-\u9fff]+", text)
        for run in runs:
            for size in (2, 3, 4, 5, 6):
                for i in range(len(run) - size + 1):
                    gram = run[i:i + size]
                    if any(ch in ZH_FUNCTION_CHARS for ch in gram):
                        continue
                    if gram in ZH_STOP_PHRASES:
                        continue
                    counts[gram] += 1
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1] * len(kv[0]), -len(kv[0])))
    kept: list[dict] = []
    for gram, count in ordered:
        if count < 3 or len(kept) >= limit:
            break
        if any(gram in existing["surface"] and existing["count"] >= count for existing in kept):
            continue
        if any(existing["surface"] in gram and count <= existing["count"] for existing in kept):
            continue
        kept.append({"surface": gram, "count": count, "origin": "frequency"})
    return kept


def _capitalised_candidates(sentences: list[dict], limit: int) -> list[dict]:
    counts: Counter = Counter()
    for sentence in sentences:
        for match in re.finditer(r"\b([A-Z][a-z][A-Za-z\-]*(?:\s+[A-Z][a-z][A-Za-z\-]*)+)\b", sentence["text"]):
            counts[match.group(1)] += 1
    out = []
    for surface, count in counts.most_common(limit):
        if count < 2:
            break
        if any(w.lower() in STOPWORDS_EN for w in surface.split()[-1:]):
            continue
        out.append({"surface": surface, "count": count, "origin": "capitalised"})
    return out


def build_glossary(case, sentences: list[dict]) -> dict:
    """Combine the provided term table with terms mined from the document."""
    entries: list[dict] = []
    findings: list[dict] = []
    seen_keys: dict[str, int] = {}

    def add(en="", zh="", abbr="", aliases=None, origin="provided", confidence="high", note=""):
        en = (en or "").strip()
        zh = (zh or "").strip()
        abbr = (abbr or "").strip()
        if not (en or zh or abbr):
            return None
        key = term_key(en or zh or abbr)
        if not key:
            return None
        if key in seen_keys:
            existing = entries[seen_keys[key]]
            for field, value in (("en", en), ("zh", zh), ("abbr", abbr)):
                if value and not existing.get(field):
                    existing[field] = value
            for alias in aliases or []:
                if alias and alias not in existing["aliases"]:
                    existing["aliases"].append(alias)
            return existing
        entry = {
            "term_id": f"T{len(entries) + 1:02d}",
            "key": key,
            "en": en,
            "zh": zh,
            "abbr": abbr,
            "aliases": list(aliases or []),
            "origin": origin,
            "confidence": confidence,
            "note": note,
            "occurrences": 0,
            "surfaces": [],
            "canonical_surface": en or zh or abbr,
            "first_occurrence": None,
            "sections": {},
            "autofix_allowed": False,
            "findings": [],
        }
        seen_keys[key] = len(entries)
        entries.append(entry)
        return entry

    provided_count = 0
    for record in case.glossary["entries"]:
        if add(en=record["en"], zh=record["zh"], abbr=record["abbr"],
               aliases=record["aliases"], origin="provided", note=record["note"]) is not None:
            provided_count += 1
    if case.glossary["problems"]:
        findings.extend({
            "kind": "glossary_input_problem",
            "detail": problem,
            "severity": "low",
        } for problem in case.glossary["problems"])

    abbreviations = find_abbreviations(sentences)
    for definition in abbreviations["definitions"]:
        entry = add(en=definition["expansion"], abbr=definition["abbr"],
                    origin="extraction_definition", confidence="high",
                    note="abbreviation defined in the text at " + definition["sentence_id"])
        if entry is not None and entry["canonical_surface"] == definition["expansion"]:
            entry["canonical_surface"] = definition["expansion"]

    limit = max(10, MAX_GLOSSARY_ENTRIES - len(entries))
    for candidate in _english_candidates(sentences, limit // 2):
        add(en=candidate["surface"], origin="extraction_frequency", confidence="medium")
    for candidate in _capitalised_candidates(sentences, limit // 4):
        add(en=candidate["surface"], origin="extraction_capitalised", confidence="medium")
    for candidate in _chinese_candidates(sentences, limit // 2):
        add(zh=candidate["surface"], origin="extraction_frequency", confidence="medium")

    # -- locate every surface, decide the canonical form -------------------
    for entry in entries:
        canonical = entry["canonical_surface"]
        pattern = _surface_pattern(canonical)
        hits: list[dict] = []
        if pattern is not None:
            hits = _collect_surfaces(pattern, sentences)
        for alias in entry["aliases"] + ([entry["zh"]] if entry["zh"] else []) + (
                [entry["abbr"]] if entry["abbr"] else []):
            alias_pattern = _surface_pattern(alias) if alias else None
            if alias_pattern is None:
                continue
            for hit in _collect_surfaces(alias_pattern, sentences):
                hit["alias_of"] = canonical
                hits.append(hit)
        if entry["abbr"] and entry["abbr"] != canonical:
            abbr_pattern = re.compile(r"(?<![A-Za-z0-9])" + re.escape(entry["abbr"]) + r"s?(?![A-Za-z0-9])")
            for hit in _collect_surfaces(abbr_pattern, sentences):
                hit["abbreviation_use"] = True
                hit["alias_of"] = canonical
                hits.append(hit)
        hits.sort(key=lambda h: (h["sentence_index"], h["start"]))
        # The canonical pattern and an alias usually compile to the same regex
        # ("sparse adaptor" and "sparse-adaptor" fold to one pattern), so the
        # same occurrence can arrive twice. Count each span once.
        unique: list[dict] = []
        seen_spans: set[tuple] = set()
        for hit in hits:
            key = (hit["sentence_id"], hit["start"], hit["end"])
            if key in seen_spans:
                continue
            seen_spans.add(key)
            unique.append(hit)
        hits = unique
        entry["occurrences"] = len(hits)
        surface_counts: Counter = Counter(hit["surface"] for hit in hits)
        entry["surfaces"] = [
            {"surface": surface, "count": count}
            for surface, count in sorted(surface_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        entry["sections"] = dict(Counter(hit["section_id"] for hit in hits))
        entry["_hits"] = hits
        if hits:
            entry["first_occurrence"] = {
                "sentence_id": hits[0]["sentence_id"],
                "section_id": hits[0]["section_id"],
                "surface": hits[0]["surface"],
            }
        # Canonical choice. The declared form wins when one exists, otherwise the
        # *most frequent* surface wins -- not the first one. The first occurrence
        # is very often a sentence-initial or heading occurrence, and promoting
        # that would lowercase or capitalise the whole document by accident.
        if entry["origin"] in ("provided", "extraction_definition"):
            declared = entry["en"] or entry["zh"] or entry["abbr"]
            if declared:
                entry["canonical_surface"] = declared
        elif surface_counts:
            best = sorted(surface_counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            entry["canonical_surface"] = best
            if not entry["en"] and not has_cjk(best):
                entry["en"] = best
            elif not entry["zh"] and has_cjk(best):
                entry["zh"] = best

        tokens = surface_words(entry["canonical_surface"])
        multiword = len(tokens) >= 2 or has_cjk(entry["canonical_surface"])
        declared = entry["origin"] in ("provided", "extraction_definition")
        dominant = False
        if surface_counts and entry["canonical_surface"] in surface_counts:
            top = surface_counts[entry["canonical_surface"]]
            others = [c for s, c in surface_counts.items() if s != entry["canonical_surface"]]
            dominant = bool(others) and top >= 3 * max(others)
        elif surface_counts:
            dominant = len(surface_counts) == 1
        entry["autofix_allowed"] = bool(
            declared or multiword or len(surface_counts) == 1
        )
        if entry["origin"] == "extraction_frequency" and not multiword:
            entry["autofix_allowed"] = False
        # Case is a different kind of normalisation from hyphenation: a heading
        # may be Title Case on purpose while the prose is lower case. So case is
        # rewritten only when the author declared the form, or when the term is
        # an acronym, or when a single one-token term is overwhelmingly dominant.
        entry["case_autofix_allowed"] = bool(
            declared
            or (entry["canonical_surface"].isupper() and 2 <= len(entry["canonical_surface"]) <= 10)
            or (dominant and not multiword)
        )

    # -- findings ----------------------------------------------------------
    for entry in entries:
        surfaces = [s["surface"] for s in entry["surfaces"]]
        variants = [s for s in surfaces if term_key(s) == entry["key"] and s != entry["canonical_surface"]]
        if len(surfaces) > 1 and variants:
            entry["findings"].append({
                "kind": "typographic_variants",
                "detail": "same term written as " + " / ".join(sorted(surfaces)),
                "severity": "low",
                "count": entry["occurrences"],
            })
        if entry["sections"]:
            by_section = {sec: c for sec, c in entry["sections"].items() if c}
            entry["section_count"] = len(by_section)
        entry.pop("_hits", None)

    # Internal conflicts inside a provided glossary.
    by_key: dict[str, list[dict]] = defaultdict(list)
    for entry in entries:
        if entry["origin"] == "provided":
            by_key[entry["key"]].append(entry)
    for key, group in by_key.items():
        en_forms = {e["en"].lower() for e in group if e["en"]}
        zh_forms = {e["zh"] for e in group if e["zh"]}
        if len(en_forms) > 1 or len(zh_forms) > 1:
            findings.append({
                "kind": "glossary_internal_conflict",
                "detail": f"term {key} declared with both {sorted(en_forms)} and {sorted(zh_forms)}",
                "severity": "high",
                "action": "left unchanged; needs an author decision",
            })

    return {
        "entries": entries,
        "findings": findings,
        "provided_entries": provided_count,
        "extracted_entries": len(entries) - provided_count,
        "abbreviations": abbreviations,
        "limits": {"max_entries": MAX_GLOSSARY_ENTRIES},
    }


# --------------------------------------------------------------------------
# Cross-section drift
# --------------------------------------------------------------------------

def cross_section_drift(glossary: dict, sentences: list[dict]) -> list[dict]:
    """Report a term that is spelled one way in one section and another way later."""
    section_order: list[str] = []
    for sentence in sentences:
        if sentence["section_id"] not in section_order:
            section_order.append(sentence["section_id"])
    drift: list[dict] = []
    for entry in glossary["entries"]:
        if entry["section_count"] < 2 if "section_count" in entry else len(entry["sections"]) < 2:
            continue
        pattern = _surface_pattern(entry["canonical_surface"])
        if pattern is None:
            continue
        per_section: dict[str, Counter] = defaultdict(Counter)
        for hit in _collect_surfaces(pattern, sentences):
            per_section[hit["section_id"]][hit["surface"]] += 1
        dominant = {sec: counter.most_common(1)[0][0] for sec, counter in per_section.items() if counter}
        if len(set(dominant.values())) > 1:
            ordered = [dominant[s] for s in section_order if s in dominant]
            drift.append({
                "term_id": entry["term_id"],
                "term": entry["canonical_surface"],
                "by_section": {s: dominant[s] for s in section_order if s in dominant},
                "detail": "dominant spelling changes across sections: " + " -> ".join(ordered),
                "severity": "medium",
                "action": "reported only; normalising across sections changes how the paper names its own objects",
            })
    return drift


# --------------------------------------------------------------------------
# The sweep
# --------------------------------------------------------------------------

def case_map(surface: str) -> str:
    """Upper/lower fingerprint with separators removed.

    "fine-tuning" and "finetuning" produce the same map (the change is only
    typographic); "Dot-product attention" and "Dot-Product Attention" do not
    (the change is capitalisation, which may be deliberate).
    """
    folded = re.sub(r"[\s\-_/·.]+", "", surface)
    return "".join("U" if ch.isupper() else "l" for ch in folded)


_WORD_EDGE = re.compile(r"[\w\u4e00-\u9fff\-]")


def _inside_capitalised_run(text: str, start: int, end: int) -> bool:
    """Is this span glued to another capitalised word on either side?"""
    tail = text[end:end + 2]
    if tail[:1] == " " and tail[1:2].isupper():
        return True
    if tail[:1] and tail[0].isupper() and _WORD_EDGE.match(tail[0]):
        return True
    head_start = max(0, start - 2)
    head = text[head_start:start]
    if len(head) >= 1 and head.endswith(" "):
        return False
    if head and _WORD_EDGE.match(head[-1]) and head[-1].isupper():
        return True
    return False


def consistency_edits(glossary: dict, sentences: list[dict],
                      heading_block_ids: set[str] | None = None) -> list[dict]:
    """Edits that make every typographic variant match the canonical surface.

    Two classes, deliberately treated differently:

      separator  "finetuning" / "fine tuning" -> "fine-tuning". Same words, so it
                 is applied whenever the term is safe to normalise at all.
      case       "Multi-Head Attention" in a title vs "multi-head attention" in
                 prose. Only applied for a declared term or an overwhelmingly
                 dominant single token, never inside a heading.
    """
    edits: list[dict] = []
    headings = heading_block_ids or set()
    for entry in glossary["entries"]:
        canonical = entry["canonical_surface"]
        if not canonical:
            continue
        # Aliases are the author's own list of wrong spellings ("sparse adapter"
        # for "sparse adaptor"). They do not share a term_key with the canonical
        # form, so they are matched and replaced explicitly.
        targets: list[tuple[str, bool]] = [(canonical, False)]
        for alias in entry.get("aliases") or []:
            if alias and term_key(alias) != entry["key"]:
                targets.append((alias, True))
        for target, is_alias in targets:
            pattern = _surface_pattern(target)
            if pattern is None:
                continue
            for sentence in sentences:
                text = sentence["text"]
                for match in pattern.finditer(text):
                    surface = match.group(0)
                    if surface == canonical:
                        continue
                    if not is_alias and term_key(surface) != entry["key"]:
                        continue
                    # A separator fix may also carry a case fix ("Fine Tuning" ->
                    # "fine-tuning"). Case is the stricter permission of the two,
                    # so when the case fingerprint differs, case governs.
                    case_diff = case_map(surface) != case_map(canonical)
                    if is_alias:
                        kind = "alias"
                        allowed = bool(entry.get("autofix_allowed"))
                    elif case_diff:
                        kind = "case"
                        allowed = bool(entry.get("case_autofix_allowed")) and \
                            sentence["block_id"] not in headings
                        if allowed and _inside_capitalised_run(text, match.start(), match.end()):
                            # "Sparse Adaptor" inside "Sparse Adaptor Layer (SAL)"
                            # is part of a longer proper name; lowering the prefix
                            # would leave a half-lowered name behind.
                            allowed = False
                            kind = "case_in_proper_name"
                    else:
                        kind = "separator"
                        allowed = bool(entry.get("autofix_allowed"))
                    replacement = canonical
                    if not has_cjk(canonical) and sentence_initial_capital(text, match.start()):
                        replacement = canonical[:1].upper() + canonical[1:]
                    if surface == replacement:
                        continue
                    if is_alias:
                        note = "别名统一为规范写法 %s" % canonical
                    elif kind == "separator":
                        note = "统一术语分隔写法：全篇使用 %s" % canonical
                    else:
                        note = "统一术语大小写：全篇使用 %s" % canonical
                    if not allowed:
                        note += "（需作者确认：可能是刻意的，如标题、专名或不同的构词）"
                    edits.append({
                        "sentence_id": sentence["sentence_id"],
                        "start": match.start(),
                        "end": match.end(),
                        "before": surface,
                        "after": replacement,
                        "category": "terminology",
                        "rule_id": "term.consistency",
                        "risk": "low" if kind in ("separator", "alias") else "medium",
                        "auto": bool(allowed),
                        "note": note,
                        "origin": "terminology",
                        "term_id": entry["term_id"],
                        "term_key": entry["key"],
                    })
    return edits


def abbreviation_edits(abbreviations: dict, sentences: list[dict]) -> list[dict]:
    """Spell an abbreviation out at its first use when the text defines it later."""
    edits: list[dict] = []
    for finding in abbreviations["findings"]:
        if finding["kind"] != "abbr_used_before_definition":
            continue
        key = re.sub(r"s$", "", finding["abbr"]).upper()
        record = abbreviations["registry"].get(key)
        if not record or not record.get("expansion"):
            continue
        found = False
        for sentence in sentences:
            if found:
                break
            for match in re.finditer(r"(?<![A-Za-z0-9])" + re.escape(record["abbr"]) + r"(?![A-Za-z0-9])",
                                     sentence["text"]):
                edits.append({
                    "sentence_id": sentence["sentence_id"],
                    "start": match.start(),
                    "end": match.end(),
                    "before": match.group(0),
                    "after": "%s (%s)" % (record["expansion"], record["abbr"]),
                    "category": "terminology",
                    "rule_id": "term.abbrev_first_use",
                    "risk": "low",
                    "auto": True,
                    "origin": "terminology",
                    "note": "缩写首次出现应给出全称：%s" % finding["detail"],
                })
                found = True
                break
    return edits

"""Planning the translation work around a request budget, and ingesting answers.

The harness that runs a skill has a hard budget (a cap on model requests and on
wall-clock time). A translation skill that plans "one batch per page" and then
discovers the budget is gone produces nothing. So planning happens up front and
is deliberately pessimistic:

* the whole document is planned when it fits the budget;
* otherwise the budget is spent in priority order - title, abstract, headings and
  captions first (they carry the structure and most of the terminology), then
  body paragraphs in reading order;
* whatever is deferred is listed by id, and the result says so.

Every batch is self-contained: glossary subset, previous context tail, the exact
output path and schema. The agent writes one JSON file per batch and never has
to re-read the paper to know what to translate.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import base
from . import terms as terms_mod

PRIORITY = {
    "title": 0,
    "abstract": 1,
    "heading": 2,
    "caption": 3,
    "table": 4,
    "body": 5,
    "list": 6,
    "formula": 7,
}

RULES = [
    "Translate into {lang}. Keep every number, unit, citation marker ([12]), "
    "cross-reference (Figure 2 / Table 1 / Eq. (3) / Section 3.1) and formula token "
    "(d_model, h = 8, O(n^2), softmax) exactly as it appears in the source.",
    "Use the glossary term listed for a source term verbatim; do not invent a "
    "second rendering for the same term.",
    "Keep the paragraph's argument intact: preserve negation, hedging (may/might/"
    "suggest), limiting words (only/except/unless) and causal/concessive links.",
    "Do not merge or split the units: one target string per unit id, no headings "
    "added, no commentary, no transliteration of an English term that has a "
    "glossary entry.",
    "If a sentence genuinely cannot be determined, translate it as best you can "
    "and add an uncertainty entry naming the unit id and what is unclear.",
]


def _scope_filter(units, scope, warn=None):
    """Restrict to a case-declared scope when one is given.

    A dict is read structurally (sections/section_ids, pages, unit_ids); only a
    free-text scope is mined for patterns. Mining a JSON dump for every number
    would match "1" in a caption and silently translate the wrong page.
    """
    warn = warn or (lambda *a, **k: None)
    if not scope:
        return units, None
    wanted_sections = set()
    wanted_ids = set()
    page_from = page_to = None
    if isinstance(scope, dict):
        for key in ("sections", "section", "section_ids", "sectionKeys", "chapters"):
            value = scope.get(key)
            if isinstance(value, str):
                wanted_sections.add(value.strip())
            elif isinstance(value, (list, tuple)):
                wanted_sections.update(str(item).strip() for item in value if str(item).strip())
        for key in ("unit_ids", "units", "paragraphs", "paragraph_ids"):
            value = scope.get(key)
            if isinstance(value, (list, tuple)):
                wanted_ids.update(str(item).strip() for item in value)
            elif isinstance(value, str):
                wanted_ids.add(value.strip())
        start = scope.get("page_start") or scope.get("from_page") or scope.get("pages_from")
        end = scope.get("page_end") or scope.get("to_page") or scope.get("pages_to")
        if start is not None and end is not None:
            page_from, page_to = int(start), int(end)
    else:
        text = str(scope)
        for match in re.finditer(r"(?<![\w.])(\d{1,2}(?:\.\d{1,2}){0,3})(?![\w.])", text):
            wanted_sections.add(match.group(1))
        for match in re.finditer(r"\bP\d{4}\b", text):
            wanted_ids.add(match.group(0))
        pmatch = re.search(r"pages?\s*[:\-]?\s*(\d+)\s*[-~\u2013to]+\s*(\d+)", text, re.IGNORECASE)
        if pmatch:
            page_from, page_to = int(pmatch.group(1)), int(pmatch.group(2))
    if not (wanted_sections or wanted_ids or page_from):
        return units, None

    def in_sections(unit):
        key = str(unit.get("section_key") or "").strip()
        section = str(unit.get("section") or "")
        for wanted in wanted_sections:
            if key == wanted:
                return True
            if re.search(r"(?:^|[\s>])" + re.escape(wanted) + r"(?:\s|$|>)", section):
                return True
            if section.strip() == wanted:
                return True
        return False

    selected = []
    for unit in units:
        keep = True
        if wanted_ids and unit["id"] not in wanted_ids:
            keep = False
        if keep and (wanted_sections or page_from is not None):
            by_section = in_sections(unit) if wanted_sections else False
            by_page = page_from is not None and any(
                page_from <= int(page or 0) <= (page_to or page_from)
                for page in (unit.get("pages") or [unit.get("page")]))
            keep = by_section or by_page
        if keep:
            selected.append(unit)
    if not selected:
        warn("declared scope matched no paragraph; using the whole document")
        return units, "scope_unmatched"
    if len(selected) < len(units):
        return selected, "scoped"
    return selected, None


def plan(units, config):
    """Split the work into batches under the request budget."""
    warn = config.get("warn") or (lambda *a, **k: None)
    max_batches = int(config.get("max_batches") or 12)
    chars_per_batch = int(config.get("chars_per_batch") or 2400)
    scope_note = None
    candidates, scope_note = _scope_filter(units, config.get("scope"), warn)
    translatable = [unit for unit in candidates if unit.get("translatable")]
    unreadable = [unit["id"] for unit in units if unit.get("suspect")]
    if unreadable:
        warn("paragraphs with an unreconstructable source line were excluded from the plan",
             count=len(unreadable))
    # priority order, but preserve reading order inside each priority class
    ordered = sorted(enumerate(translatable),
                     key=lambda pair: (PRIORITY.get(pair[1]["kind"], 9), pair[0]))
    budget_chars = max_batches * chars_per_batch
    chosen = []
    used_chars = 0
    for _, unit in ordered:
        length = base.char_len(unit["text"])
        if used_chars + length > budget_chars and chosen:
            continue
        chosen.append(unit)
        used_chars += length
    chosen_ids = {unit["id"] for unit in chosen}
    deferred = [unit for unit in translatable if unit["id"] not in chosen_ids]
    # keep reading order inside batches
    chosen.sort(key=lambda unit: unit["id"])

    batches = []
    current = []
    current_chars = 0
    for unit in chosen:
        length = base.char_len(unit["text"])
        if current and current_chars + length > chars_per_batch:
            batches.append(current)
            current = []
            current_chars = 0
        current.append(unit)
        current_chars += length
    if current:
        batches.append(current)

    plan_rows = []
    for index, group in enumerate(batches, start=1):
        plan_rows.append({
            "batch_id": "batch-%03d" % index,
            "unit_ids": [unit["id"] for unit in group],
            "chars": sum(base.char_len(unit["text"]) for unit in group),
            "output": "work/translations/batch-%03d.json" % index,
        })
    # max_batches is a hard cap on model requests, not only on characters: a
    # document of very long paragraphs can exceed it after packing.
    if len(plan_rows) > max_batches:
        dropped = plan_rows[max_batches:]
        plan_rows = plan_rows[:max_batches]
        deferred_ids = set()
        for row in dropped:
            deferred_ids.update(row["unit_ids"])
        deferred = [unit for unit in translatable if unit["id"] in deferred_ids] + deferred
        chosen = [unit for unit in chosen if unit["id"] not in deferred_ids]
    return {
        "batches": plan_rows,
        "budget": {
            "max_batches": max_batches,
            "chars_per_batch": chars_per_batch,
            "budget_chars": budget_chars,
            "planned_batches": len(plan_rows),
            "planned_chars": sum(row["chars"] for row in plan_rows),
            "units_planned": len(chosen),
            "units_deferred": len(deferred),
            "deferred_chars": sum(base.char_len(unit["text"]) for unit in deferred),
        },
        "deferred_ids": [unit["id"] for unit in deferred],
        "unreadable_ids": unreadable,
        "scope": scope_note,
    }


def build_payload(batch_entry, units_by_id, glossary, config, previous=None):
    """The self-contained JSON a translator (agent or human) works from."""
    units = [units_by_id[uid] for uid in batch_entry["unit_ids"] if uid in units_by_id]
    subset = terms_mod.for_units(glossary, [unit["id"] for unit in units])
    glossary_payload = []
    for row in subset:
        if row.get("status") == "rejected":
            continue
        if not row.get("target") and row.get("status") != "keep":
            continue
        glossary_payload.append({
            "source": row["source"],
            "target": row["target"] or row["source"],
            "status": row["status"],
            "note": row.get("note") or "",
        })
    lang = config.get("target_language") or "zh"
    return {
        "batch_id": batch_entry["batch_id"],
        "target_language": lang,
        "rules": [rule.format(lang=lang) for rule in RULES],
        "context": previous or {},
        "glossary": glossary_payload,
        "units": [{
            "id": unit["id"],
            "kind": unit["kind"],
            "page": unit.get("page"),
            "section": unit.get("section"),
            "text": unit["text"],
        } for unit in units],
        "output": {
            "path": batch_entry["output"],
            "schema": {
                "batch_id": batch_entry["batch_id"],
                "translations": [{"id": "P0001", "target": "<translation>"}],
                "uncertainty": [{"id": "P0002", "what": "<what is unclear>",
                                 "why": "<why>"}],
            },
            "note": "One entry per unit id, no commentary, no markdown fences.",
        },
    }


def write_batches(out_dir, plan_rows, units_by_id, glossary, config):
    """Persist every payload so the agent can work through them one by one."""
    out_dir = Path(out_dir)
    paths = []
    previous_tail = {}
    for row in plan_rows:
        payload = build_payload(row, units_by_id, glossary, config,
                                previous=_context_tail(units_by_id, row, previous_tail))
        path = out_dir / "work" / "batches" / (row["batch_id"] + ".json")
        base.write_json(path, payload)
        paths.append(str(path))
    return paths


def _context_tail(units_by_id, row, cache):
    ids = row["unit_ids"]
    if not ids:
        return {}
    first = units_by_id.get(ids[0])
    last = units_by_id.get(ids[-1])
    if not first or not last:
        return {}
    return {
        "previous_unit_id": first["id"],
        "previous_source_tail": base.truncate(first["text"], 160),
        "next_unit_id": last["id"],
        "next_source_head": base.truncate(last["text"], 160),
        "section": first.get("section"),
    }


# --------------------------------------------------------------------- ingest

_MD_FENCE = re.compile(r"^\s*```[a-zA-Z]*\s*|\s*```\s*$")
_PREFIX = re.compile(r"^\s*(?:\u8bd1\u6587|\u8bd1|\u4e2d\u8bd1|translation|target)\s*[:\uff1a]\s*",
                     re.IGNORECASE)


def _clean_target(value):
    if not isinstance(value, str):
        return ""
    text = value.strip()
    text = _MD_FENCE.sub("", text).strip()
    text = _PREFIX.sub("", text).strip()
    return text


def load_translations(out_dir, units_by_id):
    """Read every translation file under <out>/work/translations (tolerant)."""
    out_dir = Path(out_dir)
    folder = out_dir / "work" / "translations"
    accepted = {}
    problems = []
    files = []
    if not folder.is_dir():
        return accepted, problems, files
    for path in sorted(folder.glob("*.json")):
        files.append(str(path))
        try:
            data = base.read_json(path)
        except Exception as exc:
            problems.append({"file": path.name, "problem": "unreadable JSON: %s" % exc})
            continue
        pairs = _pairs_from_payload(data, problems, path)
        for uid, target in pairs:
            if uid not in units_by_id:
                problems.append({"file": path.name, "problem": "unknown unit id %s" % uid})
                continue
            cleaned = _clean_target(target)
            if not cleaned:
                problems.append({"file": path.name, "problem": "empty translation for %s" % uid})
                continue
            accepted[uid] = cleaned
    return accepted, problems, files


def _pairs_from_payload(data, problems, path):
    pairs = []
    if isinstance(data, dict) and isinstance(data.get("translations"), list):
        for item in data["translations"]:
            if isinstance(item, dict):
                uid = item.get("id") or item.get("unit_id") or item.get("paragraph_id")
                target = (item.get("target") or item.get("translation") or
                          item.get("text") or item.get("zh") or item.get("output"))
                if uid and isinstance(target, str):
                    pairs.append((str(uid).strip(), target))
        if not pairs:
            problems.append({"file": path.name,
                             "problem": "translations[] empty or missing ids"})
        return pairs
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                uid = item.get("id") or item.get("unit_id")
                target = (item.get("target") or item.get("translation") or
                          item.get("text") or item.get("zh"))
                if uid and isinstance(target, str):
                    pairs.append((str(uid).strip(), target))
        return pairs
    if isinstance(data, dict):
        for key, value in data.items():
            if re.match(r"^P\d{4}$", str(key)) and isinstance(value, str):
                pairs.append((str(key), value))
            elif isinstance(value, dict) and (value.get("target") or value.get("translation")):
                pairs.append((str(key), value.get("target") or value.get("translation")))
    return pairs


def load_uncertainty(out_dir):
    """Collect the translator's own uncertainty entries from the batch files.

    The payload asks for `uncertainty: [{id, what, why}]`; dropping those on
    ingest would throw away exactly the part of the contract that says "this bit
    is not certain", so they are merged into the result.
    """
    out_dir = Path(out_dir)
    folder = out_dir / "work" / "translations"
    entries = []
    if not folder.is_dir():
        return entries
    for path in sorted(folder.glob("*.json")):
        try:
            data = base.read_json(path)
        except Exception:
            continue
        items = None
        if isinstance(data, dict):
            items = data.get("uncertainty") or data.get("uncertainties")
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            unit_id = item.get("id") or item.get("unit_id")
            what = item.get("what") or item.get("issue") or item.get("note")
            why = item.get("why") or item.get("reason") or ""
            if not what:
                continue
            entries.append({"unit_id": unit_id, "what": str(what)[:400],
                            "why": str(why)[:400], "source_file": path.name})
    return entries


def coverage(units, translations):
    translatable = [unit for unit in units if unit.get("translatable")]
    done = [unit for unit in translatable if (translations.get(unit["id"]) or "").strip()]
    missing = [unit["id"] for unit in translatable if unit["id"] not in translations]
    return {
        "translatable": len(translatable),
        "translated": len(done),
        "missing_ids": missing,
        "chars_done": sum(base.char_len(translations.get(unit["id"], "")) for unit in done),
    }

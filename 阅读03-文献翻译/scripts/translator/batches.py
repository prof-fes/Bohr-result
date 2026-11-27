"""Batching: cut the unit list into translation jobs that carry their context.

A batch is the unit of work handed to the translating agent. It is deliberately
self-contained — the units, the glossary subset that applies to them, the tail of
the previous paragraph in both languages, and the output schema — so translating
batch 7 never requires re-reading the paper.
"""

from __future__ import annotations

import os

from . import glossary as glossary_mod
from . import util

DEFAULT_MAX_CHARS = 5000
DEFAULT_MAX_UNITS = 10

STYLE_RULES = [
    "Translate into {lang_name}. Keep the paragraph boundaries exactly: one target string per source unit, in the same order.",
    "Use the glossary targets verbatim wherever the source term appears; a locked term is a hard constraint, not a preference.",
    "Keep every number, unit, percentage, citation marker such as [13], figure/table/equation/section reference and inline math token unchanged in value.",
    "Keep NO negation or limitation weaker or stronger than the source: 不/无/未/仅/除非/然而 must appear where the source has not/no/only/except/however.",
    "Do not add sentences, commentary, translator notes or headings that are not in the source.",
    "If a span is unreadable or a term genuinely has no accepted rendering, translate your best reading and record it in \"uncertainty\" instead of silently guessing.",
    "Return JSON only, in the schema below. No prose before or after it.",
]

LANG_NAMES = {
    "zh": "Simplified Chinese (\u7b80\u4f53\u4e2d\u6587)",
    "zh-Hant": "Traditional Chinese (\u7e41\u9ad4\u4e2d\u6587)",
    "en": "English",
    "ja": "Japanese (\u65e5\u672c\u8a9e)",
    "ko": "Korean (\ud55c\uad6d\uc5b4)",
}


def lang_name(target_lang):
    return LANG_NAMES.get(target_lang, target_lang)


def plan(units, max_chars=DEFAULT_MAX_CHARS, max_units=DEFAULT_MAX_UNITS,
         scope_sections=None, scope_ids=None):
    """Split translatable units into batches that respect section boundaries.

    Rules, in priority order:
      1. never start a batch in the middle of a linked continuation;
      2. keep a section's units in as few batches as possible;
      3. respect the per-batch character and unit caps.
    """
    todo = [u for u in units if u.policy != "verbatim"]
    if scope_ids:
        wanted = set(scope_ids)
        todo = [u for u in todo if u.id in wanted]
    elif scope_sections:
        keep = []
        for u in todo:
            label = (u.section or "").lower()
            if any(s.lower() in label for s in scope_sections):
                keep.append(u)
        if keep:
            todo = keep

    batches = []
    cur = []
    cur_chars = 0
    cur_section = None

    def flush():
        nonlocal cur, cur_chars, cur_section
        if cur:
            batches.append(cur)
        cur = []
        cur_chars = 0
        cur_section = None

    for u in todo:
        u_chars = max(1, u.n_chars)
        section_changed = cur_section is not None and (u.section or "") != cur_section
        too_big = cur and (cur_chars + u_chars > max_chars or len(cur) >= max_units)
        # A section change is a soft break: it only splits the batch once the
        # batch is reasonably full. Splitting on every heading produced one
        # batch per heading, which costs a model request each.
        full_enough = cur and (cur_chars >= max_chars * 0.35
                               or len(cur) >= max(2, max_units // 2))
        if too_big or (section_changed and full_enough):
            flush()
        cur.append(u)
        cur_chars += u_chars
        cur_section = u.section or ""
    flush()
    return batches


def write_batches(out_dir, batches, units_by_id, terms, target_lang, case_id,
                  style_extra=None):
    """Write one JSON payload per batch under ``<out>/work/batches``."""
    batch_dir = os.path.join(out_dir, "work", "batches")
    util.ensure_dir(batch_dir)
    written = []
    prev_target = {}
    for i, batch in enumerate(batches, 1):
        batch_id = "batch-%03d" % i
        units_in = [units_by_id[u.id] for u in batch]
        payload_units = []
        for u in units_in:
            item = {
                "id": u.id, "kind": u.kind, "page": u.page,
                "section": u.section, "text": u.text, "policy": u.policy,
            }
            if u.continued_from:
                item["continued_from"] = u.continued_from
                item["continuation"] = True
            if u.continues_to:
                item["continues_to"] = u.continues_to
            if u.kind == "table":
                item["table_shape"] = {"rows": (u.meta or {}).get("n_rows"),
                                       "cols": (u.meta or {}).get("n_cols")}
                item["note"] = ((u.meta or {}).get("note") or "")
            payload_units.append(item)

        first = units_in[0]
        prev_id = None
        prev_src = ""
        if first.continued_from:
            prev_id = first.continued_from
            prev = units_by_id.get(first.continued_from)
            prev_src = util.truncate(prev.text if prev else "", 400)

        rules = [r.format(lang_name=lang_name(target_lang)) for r in STYLE_RULES]
        if style_extra:
            rules.extend(style_extra)
        payload = {
            "batch_id": batch_id,
            "case_id": case_id,
            "target_language": target_lang,
            "target_language_name": lang_name(target_lang),
            "unit_count": len(payload_units),
            "source_chars": sum(len(u.text) for u in units_in),
            "glossary": glossary_mod.batch_terms(units_in, terms),
            "rules": rules,
            "context": {
                "previous_unit_id": prev_id,
                "previous_source_tail": prev_src,
                "previous_target_tail": util.truncate(prev_target.get(prev_id, ""), 400)
                if prev_id else "",
            },
            "units": payload_units,
            "output": {
                "path": "work/translations/%s.json" % batch_id,
                "schema": {
                    "batch_id": batch_id,
                    "translations": [{"id": "<unit id>", "target": "<translated paragraph>"}],
                    "uncertainty": [{"id": "<unit id>", "what": "<what is doubtful>",
                                     "why": "<source problem or unresolved term>"}],
                },
                "rules": [
                    "one object per unit id, in the same order as the source units",
                    "the target must be plain text: no Markdown fences, no numbering, no notes",
                    "for a table unit keep the same Markdown table shape (same rows and columns)",
                ],
            },
        }
        path = os.path.join(batch_dir, "%s.json" % batch_id)
        util.write_json(path, payload)
        written.append({"batch_id": batch_id, "path": path,
                        "units": [u.id for u in units_in], "chars": payload["source_chars"]})
    return written


# ---------------------------------------------------------------------------
# reading translations back
# ---------------------------------------------------------------------------


def read_translations(out_dir):
    """Collect every translation file the agent wrote.

    Accepts the documented shape and the obvious variants, because a batch that
    is 95% right should not be thrown away over its envelope.
    """
    tdir = os.path.join(out_dir, "work", "translations")
    merged = {}
    per_batch = []
    problems = []
    if not os.path.isdir(tdir):
        return merged, per_batch, problems

    for name in sorted(os.listdir(tdir)):
        if not name.lower().endswith(".json"):
            continue
        path = os.path.join(tdir, name)
        raw = util.read_json(path)
        if raw is None:
            problems.append({"file": name, "problem": "not valid JSON"})
            continue
        batch_id = None
        rows = []
        if isinstance(raw, dict):
            batch_id = raw.get("batch_id") or os.path.splitext(name)[0]
            rows = raw.get("translations")
            if rows is None:
                rows = raw.get("units") or raw.get("targets") or raw.get("output")
            if rows is None:
                # {"U0001": "..."} or {"U0001": {"target": ...}}
                rows = [{"id": k, "target": (v if isinstance(v, str)
                                             else (v or {}).get("target") or (v or {}).get("text"))}
                        for k, v in raw.items()
                        if isinstance(k, str) and k[:1].upper() == "U" and k[1:].isdigit()]
        elif isinstance(raw, list):
            batch_id = os.path.splitext(name)[0]
            rows = raw
        else:
            problems.append({"file": name, "problem": "unexpected JSON type"})
            continue

        if isinstance(rows, dict):
            rows = [{"id": k, "target": v} for k, v in rows.items()]
        if not isinstance(rows, list):
            problems.append({"file": name, "problem": "no translations list"})
            continue

        got = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            uid = (row.get("id") or row.get("unit_id") or row.get("unit") or "").strip()
            target = row.get("target")
            if target is None:
                target = row.get("translation")
            if target is None:
                target = row.get("text") or row.get("zh") or row.get("output")
            if not uid or target is None:
                continue
            target = util.clean_text(str(target))
            if uid in merged and merged[uid] and target:
                # last write wins, but say so
                problems.append({"file": name, "problem": "duplicate unit id %s" % uid})
            merged[uid] = target
            got += 1
        per_batch.append({"file": name, "batch_id": batch_id, "units": got,
                          "uncertainty": raw.get("uncertainty") if isinstance(raw, dict) else None})
    return merged, per_batch, problems


def batch_progress(out_dir, batches_meta, units_by_id):
    """Which batches still have units without a translation."""
    merged, _, _ = read_translations(out_dir)
    rows = []
    for meta in batches_meta:
        missing = [uid for uid in meta["units"] if not (merged.get(uid) or "").strip()]
        rows.append({
            "batch_id": meta["batch_id"],
            "units": len(meta["units"]),
            "done": len(meta["units"]) - len(missing),
            "missing": missing,
            "path": os.path.relpath(meta["path"], out_dir).replace("\\", "/"),
        })
    return rows, merged

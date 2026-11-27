"""Artifacts: result.json, report.md, claims.jsonl/csv, evidence.jsonl, map.

`result.json` is the contract object.  It always carries `case_id`, the statuses
and every field the case declared; a declared field is filled only when a value
exists, and anything else is listed under `output_contract.missing` *and* in
`gaps[]` with where a human should look.  Nothing is invented to make the
contract look satisfied.
"""

from __future__ import annotations

import csv
import json
import os
import re

from . import SCHEMA_VERSION, SKILL_NAME, SKILL_VERSION
from . import checks as CK
from . import model as M


def public_np(np_):
    """Drop the in-memory writer before the nanopublication is serialised."""
    return {k: v for k, v in (np_ or {}).items() if not str(k).startswith("_")}


def write_json(path, obj):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    return path


def write_jsonl(path, rows):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def write_text(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


# ---------------------------------------------------------------------------
# flattening
# ---------------------------------------------------------------------------

def evidence_rows(claims):
    rows = []
    seen = set()
    for c in claims:
        for ev in c.get("evidence") or []:
            key = (ev.get("block_id"), tuple(ev.get("span") or ()),
                   (ev.get("quote") or "")[:80])
            if key in seen:
                continue
            seen.add(key)
            rows.append({
                "claim_id": c.get("claim_id"),
                "claim_status": c.get("status"),
                "evidence_role": ev.get("role"),
                "evidence_type": ev.get("type"),
                "page": ev.get("page"),
                "block_id": ev.get("block_id"),
                "section": ev.get("section_title"),
                "span": ev.get("span"),
                "global_span": ev.get("global_span"),
                "bbox": ev.get("bbox"),
                "quote": ev.get("quote"),
                "covers": ev.get("covers"),
                "grade": c.get("evidence_grade"),
            })
    return rows


def _claim_brief(c):
    return {
        "claim_id": c.get("claim_id"),
        "text": c.get("text"),
        "text_mode": c.get("text_mode"),
        "subject": ((c.get("subject") or {}).get("label")),
        "subject_type": ((c.get("subject") or {}).get("type")),
        "relation": (c.get("relation") or {}).get("id"),
        "relation_iri": (c.get("relation") or {}).get("iri"),
        "relation_cue": (c.get("relation") or {}).get("cue"),
        "polarity": c.get("polarity"),
        "object": ((c.get("object") or {}).get("label")),
        "object_type": ((c.get("object") or {}).get("type")),
        "object_value": ((c.get("object") or {}).get("value")),
        "object_unit": ((c.get("object") or {}).get("unit")),
        "qualifiers": {k: [v.get("value") for v in vs]
                       for k, vs in (c.get("qualifiers") or {}).items()},
        "scope": c.get("scope"),
        "hedge": (c.get("hedge") or {}).get("level"),
        "page": ((c.get("evidence") or [{}])[0]).get("page"),
        "block_id": ((c.get("evidence") or [{}])[0]).get("block_id"),
        "section": ((c.get("evidence") or [{}])[0]).get("section_title"),
        "quote": ((c.get("evidence") or [{}])[0]).get("quote"),
        "evidence_grade": c.get("evidence_grade"),
        "evidence_count": len(c.get("evidence") or []),
        "minimal": (c.get("minimality") or {}).get("minimal"),
        "window_chars": (c.get("minimality") or {}).get("window_chars"),
        "confidence": c.get("confidence"),
        "status": c.get("status"),
        "atomicity": c.get("atomicity"),
        "issues": [i["rule"] for i in (c.get("issues") or [])],
        "source": c.get("source"),
    }


def claim_rows(claims):
    return [_claim_brief(c) for c in claims]


# ---------------------------------------------------------------------------
# markdown report
# ---------------------------------------------------------------------------

def _tag(ev):
    return f"[p{ev.get('page')}\u00b7{ev.get('block_id')}]"


def render_report(pack):
    src = pack.get("source") or {}
    claims = pack.get("claims") or []
    q = pack.get("quality") or {}
    lines = []
    title = src.get("title") or pack.get("case_id") or "untitled"
    lines.append(f"# Nanopublications from *{title}*")
    lines.append("")
    lines.append(pack.get("summary") or "")
    lines.append("")
    lines.append(f"- status: **{pack.get('status')}**"
                 + (f" ({'; '.join(pack.get('status_reasons') or [])})"
                    if pack.get("status_reasons") else ""))
    lines.append(f"- claims bound to evidence: **{(q.get('summary') or {}).get('bound', 0)}**"
                 f" of {len(claims)}"
                 f" (atomic {((q.get('summary') or {}).get('atomic_claims'))}"
                 f"/{len(claims)})")
    lines.append(f"- nanopublications: **{len(pack.get('nanopublications') or [])}**")
    if pack.get("answers"):
        lines.append(f"- answers: **{len(pack['answers'])}**")
    lines.append("")

    lines.append("## 1. Source")
    lines.append("")
    lines.append("| field | value |")
    lines.append("|-|-|")
    for k in ("path", "sha256", "bytes", "page_count", "title", "authors", "year",
              "doi", "arxiv_id", "venue", "parser"):
        v = src.get(k)
        if v in (None, "", [], {}):
            continue
        if isinstance(v, list):
            v = ", ".join(str(x) for x in v)
        if k == "sha256":
            v = str(v)[:24] + "\u2026"
        lines.append(f"| {k} | {str(v)[:180]} |")
    lines.append("")
    stats = pack.get("document") or {}
    lines.append(f"Parsed {stats.get('sections')} sections, {stats.get('units')} blocks, "
                 f"{stats.get('chars')} characters; reading order `{stats.get('alignment')}`.")
    lines.append("")

    oc = pack.get("output_contract") or {}
    declared = oc.get("declared") or []
    lines.append("## 2. Output contract")
    lines.append("")
    if declared:
        for f in declared:
            ok = f in (oc.get("satisfied") or {})
            lines.append(f"- `{f}`: {'filled' if ok else '**missing**'}")
    else:
        lines.append("- the case declared no fields; the full claim set is the deliverable")
    lines.append("")

    lines.append("## 3. Claim table")
    lines.append("")
    lines.append("| # | page | section | subject | relation | object | grade | status |")
    lines.append("|-|-|-|-|-|-|-|-|")
    for i, c in enumerate(claims):
        ev = (c.get("evidence") or [{}])[0]
        lines.append("| {i} | p{p} | {s} | {sub} | {rel} | {obj} | {g} | {st} |".format(
            i=i + 1, p=ev.get("page"), s=str(ev.get("section_title") or "")[:22],
            sub=str((c.get("subject") or {}).get("label") or "")[:40],
            rel=f"{c.get('relation', {}).get('id')}"
                + (" (neg)" if c.get("polarity") == -1 else ""),
            obj=str((c.get("object") or {}).get("label") or "")[:40],
            g=c.get("evidence_grade"), st=c.get("status")))
    lines.append("")

    lines.append("## 4. Claim cards")
    lines.append("")
    shown = 0
    for i, c in enumerate(claims):
        ev = (c.get("evidence") or [{}])[0]
        issues = c.get("issues") or []
        if shown >= 40 and not issues:
            continue
        shown += 1
        lines.append(f"### C{i + 1} \u00b7 p{ev.get('page')} \u00b7 "
                     f"{ev.get('section_title') or ''} \u00b7 grade {c.get('evidence_grade')}"
                     f" \u00b7 confidence {c.get('confidence')}")
        lines.append("")
        lines.append(f"> {(ev.get('quote') or '').strip()}")
        lines.append("")
        lines.append(f"- **subject**: {(c.get('subject') or {}).get('label')} "
                     f"({(c.get('subject') or {}).get('type')})")
        lines.append(f"- **relation**: {(c.get('relation') or {}).get('id')} "
                     f"\u2014 `{(c.get('relation') or {}).get('iri')}`")
        lines.append(f"- **object**: {(c.get('object') or {}).get('label')} "
                     f"({(c.get('object') or {}).get('type')})")
        qb = c.get("qualifiers") or {}
        if qb:
            lines.append("- **qualifiers**: " + "; ".join(
                f"{k}={', '.join(str(v.get('value')) for v in vs[:3])}"
                for k, vs in qb.items()))
        m = c.get("minimality") or {}
        lines.append(f"- **evidence**: {_tag(ev)} span {ev.get('span')} "
                     f"\u00b7 {m.get('window_chars')} chars "
                     f"\u00b7 {'minimal' if m.get('minimal') else 'wider than minimal'}"
                     f"\u00b7 {'one sentence' if m.get('single_sentence') else 'spans sentences'}")
        if len(c.get("evidence") or []) > 1:
            for extra in c["evidence"][1:]:
                lines.append(f"- **antecedent**: {_tag(extra)} \u201c"
                             f"{(extra.get('quote') or '')[:120]}\u201d")
        lines.append(f"- **nanopublication**: `{c.get('claim_id')}`")
        if issues:
            lines.append("- **issues**: " + ", ".join(
                f"{x['rule']} ({x['severity']})" for x in issues))
        lines.append("")

    if pack.get("answers"):
        lines.append("## 5. Answers")
        lines.append("")
        for a in pack["answers"]:
            lines.append(f"### {a.get('question_id')} ({a.get('kind')}): {a.get('question')}")
            lines.append("")
            lines.append(f"**{a.get('status')}** \u2014 {a.get('answer')}")
            lines.append("")
            for ev in a.get("evidence") or []:
                lines.append(f"- {ev.get('locator')} \u201c{(ev.get('quote') or '')[:200]}\u201d")
            if a.get("where_to_look"):
                lines.append("- closest passages the reader should check:")
                for p in a["where_to_look"]:
                    lines.append(f"  - {p.get('locator')} \u201c{(p.get('quote') or '')[:160]}\u201d")
            lines.append("")

    lines.append("## 6. Quality")
    lines.append("")
    s = q.get("summary") or {}
    lines.append("| metric | value |")
    lines.append("|-|-|")
    for k in ("claims", "bound", "unbound", "conflicted", "atomic_claims", "atomic_rate",
              "claims_without_fatal_issue"):
        lines.append(f"| {k} | {s.get(k)} |")
    lines.append("")
    if s.get("evidence_grades"):
        lines.append("Evidence grades: " + ", ".join(
            f"{k}={v}" for k, v in sorted(s["evidence_grades"].items())))
        lines.append("")
    if s.get("issues_by_rule"):
        lines.append("| rule | count |")
        lines.append("|-|-|")
        for rule, n in s["issues_by_rule"].items():
            lines.append(f"| {rule} | {n} |")
        lines.append("")

    v = pack.get("verification") or {}
    lines.append("## 7. Verification")
    lines.append("")
    lines.append(f"- status: **{v.get('status')}**")
    lines.append(f"- evidence spans checked: {v.get('checked')}; ok {v.get('ok')}; "
                 f"relocated {v.get('relocated')}; broken {v.get('block_missing')}; "
                 f"span mismatch {v.get('span_mismatch')}; numeric mismatch "
                 f"{v.get('numeric_mismatch')}")
    lines.append(f"- anchor precision: {v.get('precision')}")
    lines.append(f"- canonical text sha256: `{v.get('text_sha256')}`")
    for w in v.get("warnings") or []:
        lines.append(f"- \u26a0 {w}")
    lines.append("")
    if pack.get("conflicts"):
        lines.append("## 8. Conflicts")
        lines.append("")
        for c in pack["conflicts"]:
            ctx = c.get("context") or {}
            lines.append(f"- **{c.get('subject')}** / `{c.get('relation')}`"
                         f" (dataset={ctx.get('dataset')}, metric={ctx.get('metric')}): "
                         f"values {c.get('values')} \u2014 both are reported, "
                         f"neither is picked")
        lines.append("")
    if pack.get("gaps") or pack.get("uncertainty"):
        lines.append("## 9. Gaps and uncertainty")
        lines.append("")
        for g in pack.get("gaps") or []:
            lines.append(f"- **{g.get('field')}**: {g.get('reason')} "
                         f"(where to look: {g.get('where_to_look')})")
        for u in pack.get("uncertainty") or []:
            lines.append(f"- {u}")
        lines.append("")
    lines.append("## 10. How to reproduce")
    lines.append("")
    lines.append("```bash")
    lines.append("python3 scripts/nanopub.py run --input /input/case.json --out /app/output")
    lines.append("python3 scripts/nanopub.py verify --result /app/output/result.json \\")
    lines.append("    --input /input/case.json --out /app/output")
    lines.append("```")
    lines.append("")
    lines.append(f"*{SKILL_NAME} {SKILL_VERSION}, schema {SCHEMA_VERSION}, "
                 f"vocabulary {pack.get('vocab_version')}.*")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# contract
# ---------------------------------------------------------------------------

def _norm_field(name):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", (name or "").lower()).strip("_")


def contract_values(pack):
    claims = pack.get("claims") or []
    values = {
        "claims": claims,
        "claim": claims,
        "assertions": claims,
        "triples": [np_.get("assertion") for np_ in pack.get("nanopublications") or []],
        "nanopublications": [public_np(n) for n in pack.get("nanopublications") or []],
        "nanopubs": [public_np(n) for n in pack.get("nanopublications") or []],
        "nanopub_ids": [n.get("nanopub_id") for n in pack.get("nanopublications") or []],
        "evidence": pack.get("evidence"),
        "sources": pack.get("evidence"),
        "quotes": [e.get("quote") for e in pack.get("evidence") or []],
        "answer": pack.get("answers"),
        "answers": pack.get("answers"),
        "questions": pack.get("questions"),
        "quality": pack.get("quality"),
        "verification": pack.get("verification"),
        "source": pack.get("source"),
        "source_metadata": pack.get("source"),
        "metadata": pack.get("source"),
        "paper": pack.get("source"),
        "title": (pack.get("source") or {}).get("title"),
        "authors": (pack.get("source") or {}).get("authors"),
        "year": (pack.get("source") or {}).get("year"),
        "doi": (pack.get("source") or {}).get("doi"),
        "page_count": (pack.get("source") or {}).get("page_count"),
        "status": pack.get("status"),
        "summary": pack.get("summary"),
        "overview": pack.get("summary"),
        "gaps": pack.get("gaps"),
        "uncertainty": pack.get("uncertainty"),
        "conflicts": pack.get("conflicts"),
        "relations": (pack.get("quality") or {}).get("relations"),
        "sections": (pack.get("document") or {}).get("sections_named"),
        "claim_evidence": [{"claim_id": c.get("claim_id"),
                            "evidence": c.get("evidence")} for c in claims],
        "evidence_spans": pack.get("evidence"),
        "report": pack.get("report_markdown"),
        "report_markdown": pack.get("report_markdown"),
    }
    return values


def resolve_contract(declared, values):
    satisfied, missing = {}, []
    normed = {_norm_field(k): v for k, v in values.items()}
    for raw in declared or []:
        key = _norm_field(raw)
        if key in normed and normed[key] not in (None, [], {}):
            satisfied[raw] = normed[key]
            continue
        hit = None
        for nk, v in normed.items():
            if v in (None, [], {}) or len(nk) < 4:
                continue
            if key and (key in nk or nk in key):
                hit = v
                break
        if hit is None:
            missing.append(raw)
        else:
            satisfied[raw] = hit
    return satisfied, missing


# ---------------------------------------------------------------------------
# result.json
# ---------------------------------------------------------------------------

def build_result(pack):
    declared = pack.get("declared") or []
    values = contract_values(pack)
    satisfied, missing = resolve_contract(declared, values)
    status = pack.get("status") or "ok"
    reasons = list(pack.get("status_reasons") or [])
    if declared and missing and status == "ok":
        status = "partial"
        reasons.append(f"{len(missing)} declared field(s) have no value: "
                       + ", ".join(missing[:8]))
    if missing:
        for f in missing:
            pack.setdefault("gaps", []).append({
                "field": f,
                "reason": "the case declared this field but no claim or answer covers it",
                "where_to_look": "the sections listed under claims[]; if it is genuinely "
                                 "absent the paper does not report it",
            })
    result = {
        "case_id": pack.get("case_id"),
        "status": status,
        "status_reasons": reasons,
        "skill": {"name": SKILL_NAME, "version": SKILL_VERSION,
                  "schema_version": SCHEMA_VERSION,
                  "vocab_version": pack.get("vocab_version")},
        "generated_at": pack.get("generated_at"),
        "task": {"excerpt": pack.get("task_excerpt"),
                 "questions": pack.get("questions")},
        "inputs": [pack.get("source")],
        "source": pack.get("source"),
        "output_contract": {
            "declared": declared,
            "raw": pack.get("raw_contract"),
            "satisfied": satisfied,
            "missing": missing,
            "note": ("a field is filled only when a claim, answer or source value exists; "
                     "anything else is listed in 'missing' and in gaps[] rather than invented"),
        },
        "claims": pack.get("claims"),
        "nanopublications": [public_np(n) for n in pack.get("nanopublications") or []],
        "answers": pack.get("answers"),
        "evidence": pack.get("evidence"),
        "evidence_count": len(pack.get("evidence") or []),
        "quality": pack.get("quality"),
        "verification": pack.get("verification"),
        "conflicts": pack.get("conflicts"),
        "rejected": pack.get("rejected"),
        "document": pack.get("document"),
        "gaps": pack.get("gaps") or [],
        "uncertainty": pack.get("uncertainty") or [],
        "change_log": pack.get("change_log") or [],
        "artifacts": pack.get("artifacts") or [],
        "runtime": pack.get("runtime") or {},
    }
    for key in ("keys", "dedupe", "provenance"):
        if pack.get(key) is not None:
            result[key] = pack[key]
    return result


# ---------------------------------------------------------------------------
# figure
# ---------------------------------------------------------------------------

def draw_claim_map(pack, path):
    """Claims per page, split by evidence grade, plus the issue counts."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        return None
    claims = pack.get("claims") or []
    pages = int((pack.get("source") or {}).get("page_count") or 1)
    if not claims:
        return None
    colors = {"A": (70, 140, 100), "B": (200, 160, 60), "C": (200, 110, 70),
              "D": (180, 70, 70)}
    w, h = 980, 380
    img = Image.new("RGB", (w, h), (255, 255, 255))
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default()
    except Exception:
        font = None
    d.text((16, 12), f"claims per page by evidence grade  "
                     f"(claims={len(claims)}, pages={pages}, "
                     f"status={(pack.get('source') or {}).get('title', '')[:40]})",
           fill=(20, 20, 20), font=font)
    x0, x1 = 60, w - 40
    y0, y1 = 60, h - 70
    per_page = {}
    for c in claims:
        p = ((c.get("evidence") or [{}])[0]).get("page") or 1
        per_page.setdefault(p, {}).setdefault(c.get("evidence_grade"), 0)
        per_page[p][c.get("evidence_grade")] += 1
    top = max([sum(v.values()) for v in per_page.values()] or [1])
    slot = (x1 - x0) / float(max(1, pages))
    for p in range(1, pages + 1):
        bar_x = x0 + (p - 1) * slot + 2
        bar_w = max(3, slot - 4)
        y = y1
        for g in ("A", "B", "C", "D"):
            n = per_page.get(p, {}).get(g, 0)
            if not n:
                continue
            hh = int(n / float(top) * (y1 - y0))
            d.rectangle([bar_x, y - hh, bar_x + bar_w, y], fill=colors[g])
            y -= hh
        d.text((bar_x, y1 + 4), str(p), fill=(110, 110, 110), font=font)
    d.line([x0, y1, x1, y1], fill=(120, 120, 120))
    d.text((x0, y0 - 18), f"max {top} claims/page", fill=(90, 90, 90), font=font)
    qs = ((pack.get("quality") or {}).get("summary") or {}).get("issues_by_rule") or {}
    legend = "  ".join(f"{g}:{sum(v.get(g, 0) for v in per_page.values())}"
                       for g in ("A", "B", "C", "D"))
    d.text((16, h - 46), "grade " + legend, fill=(40, 40, 40), font=font)
    top_rules = sorted(qs.items(), key=lambda kv: -kv[1])[:5]
    d.text((16, h - 30), "top issues: " + (", ".join(f"{k}={v}" for k, v in top_rules)
                                          or "none"), fill=(70, 70, 70), font=font)
    d.text((16, h - 14), "x axis: page number; bar height: bound claims on that page",
           fill=(120, 120, 120), font=font)
    img.save(path, "PNG")
    return path


# ---------------------------------------------------------------------------
# everything at once
# ---------------------------------------------------------------------------

def export_all(pack, out_dir, trig_text=None, csv_rows=True):
    os.makedirs(out_dir, exist_ok=True)
    claims = pack.get("claims") or []
    artifacts = []

    def note(path, fmt):
        if os.path.exists(path):
            artifacts.append({"name": os.path.basename(path),
                              "bytes": os.path.getsize(path), "format": fmt})

    p = os.path.join(out_dir, "claims.jsonl")
    write_jsonl(p, claim_rows(claims))
    note(p, "jsonl")

    p = os.path.join(out_dir, "evidence.jsonl")
    write_jsonl(p, evidence_rows(claims))
    note(p, "jsonl")

    if csv_rows:
        p = os.path.join(out_dir, "claims.csv")
        fields = ["claim_id", "page", "section", "subject", "relation", "object",
                  "object_value", "object_unit", "evidence_grade", "confidence",
                  "status", "scope", "block_id", "quote"]
        with open(p, "w", encoding="utf-8", newline="") as fh:
            wr = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
            wr.writeheader()
            for c in claims:
                ev = (c.get("evidence") or [{}])[0]
                wr.writerow({
                    "claim_id": c.get("claim_id"),
                    "page": ev.get("page"),
                    "section": ev.get("section_title"),
                    "subject": (c.get("subject") or {}).get("label"),
                    "relation": (c.get("relation") or {}).get("id"),
                    "object": (c.get("object") or {}).get("label"),
                    "object_value": (c.get("object") or {}).get("value"),
                    "object_unit": (c.get("object") or {}).get("unit"),
                    "evidence_grade": c.get("evidence_grade"),
                    "confidence": c.get("confidence"),
                    "status": c.get("status"),
                    "scope": c.get("scope"),
                    "block_id": ev.get("block_id"),
                    "quote": (ev.get("quote") or "")[:500],
                })
        note(p, "csv")

    p = os.path.join(out_dir, "nanopubs.json")
    write_json(p, [{
        "nanopub_id": n.get("nanopub_id"),
        "claim_id": n.get("claim_id"),
        "graphs": n.get("graphs"),
        "sentence": n.get("sentence"),
        "assertion": n.get("assertion"),
        "canonical_hash": n.get("canonical_hash"),
        "triples": n.get("triples"),
    } for n in pack.get("nanopublications") or []])
    note(p, "json")

    if trig_text:
        p = os.path.join(out_dir, "nanopubs.trig")
        write_text(p, trig_text)
        note(p, "trig")

    p = os.path.join(out_dir, "verification.json")
    write_json(p, pack.get("verification"))
    note(p, "json")

    p = os.path.join(out_dir, "source.json")
    write_json(p, pack.get("source"))
    note(p, "json")

    p = os.path.join(out_dir, "claims_map.png")
    try:
        if draw_claim_map(pack, p):
            note(p, "png")
    except Exception:          # a figure must never sink the deliverable
        pass

    report = render_report(pack)
    pack["report_markdown"] = report
    p = os.path.join(out_dir, "report.md")
    write_text(p, report)
    note(p, "md")

    return artifacts

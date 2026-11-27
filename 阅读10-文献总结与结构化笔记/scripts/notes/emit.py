"""Render a note pack into the files a reader (or the next agent) actually uses.

    notes.md            the reading artefact: section by section, every line anchored
    notes.json          the same content, machine-readable
    paper_card.json/md  the comparable fields
    knowledge_points.json
    evidence.jsonl      one anchor per line, so a check can be run with jq
    index.json          the inverted index behind `search`
    worksheet.md        what the writing model reads before it writes
    result.json         the harness contract: case_id + every declared field
"""

from __future__ import annotations

import json
import os
import re

from . import model as M


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def anchor_tag(a):
    if not a:
        return ""
    page = a.get("page")
    bid = a.get("block_id")
    if page and bid:
        return f"[p{page}·{bid}]"
    if page:
        return f"[p{page}]"
    return ""


def _cell(text, limit=400):
    s = (text or "").replace("|", "\\|").replace("\n", " ")
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > limit:
        s = s[:limit - 1] + "…"
    return s


def _tags(anchors, limit=2):
    tags = []
    for a in anchors or []:
        t = anchor_tag(a)
        if t and t not in tags:
            tags.append(t)
        if len(tags) >= limit:
            break
    return " ".join(tags)


def _slot_text(val):
    if isinstance(val, dict):
        return (val.get("text") or "").strip(), val.get("evidence") or [], val.get("provenance", "?")
    if isinstance(val, str):
        return val.strip(), [], "?"
    return "", [], "?"


def _short_title(sec):
    t = (f"{sec.get('number')} {sec.get('title')}").strip()
    return t or (sec.get("title") or sec.get("section_id"))


# ---------------------------------------------------------------------------
# notes.md
# ---------------------------------------------------------------------------

def render_notes_md(pack):
    src = pack.get("source") or {}
    card = pack.get("paper_card") or {}
    fields = card.get("fields") or {}
    q = pack.get("quality") or {}
    v = pack.get("verification") or {}
    L = []
    add = L.append

    add(f"# {src.get('title') or 'Untitled'} — 结构化笔记 / structured notes")
    add("")
    meta = [
        f"**文件** `{os.path.basename(src.get('path') or '')}`",
        f"sha256 `{(src.get('sha256') or '')[:16]}…`",
        f"{src.get('page_count')} 页",
        f"**案例** `{pack.get('case_id')}`",
        f"**状态** `{pack.get('status')}`",
    ]
    add(" · ".join(x for x in meta if x))
    add("")
    add(f"**核验** 锚点 {v.get('anchor_ok', 0)}/{v.get('anchor_total', 0)} 通过"
        f"（precision {v.get('anchor_precision')}）；"
        f"章节切分{'可复现' if (v.get('reproduced') or {}).get('equal') else '未见复现记录'}；"
        f"未报告字段 {len(card.get('not_reported') or [])} 个。")
    add("")
    add("> 章节骨架取自论文自身的标题层级与阅读顺序，不是通用摘要模板。"
        "每条笔记后面的 `[p页·块号]` 是可回指的锚点：同一份 PDF 里该文本块的位置。"
        "核验方式见第 6 节。")
    add("")

    # ---- 0. one-page view
    add("## 0. 一页概览")
    add("")
    add("| 字段 | 内容 | 锚点 |")
    add("|-|-|-|")
    for fid in ("research_question", "data", "method", "findings", "conclusion", "limitations"):
        f = fields.get(fid)
        if not f:
            continue
        claims = f.get("claims") or []
        text = " / ".join(_cell(c["text"], 180) for c in claims[:2]) if claims else "—（未报告）"
        anchors = " ".join(_tags(c.get("evidence")) for c in claims[:2]).strip()
        add(f"| {f.get('label') or fid} | {text} | {anchors} |")
    add("")
    overview = (pack.get("overview") or {}).get("text")
    if overview:
        add(f"**综述**：{overview}")
        add("")

    # ---- 1. paper card
    add("## 1. 论文卡片")
    add("")
    add("统一字段，便于同一领域多篇论文并排比较。`status`：supported / weak / not_reported。")
    add("")
    add("| 字段 | status | 内容 | 锚点 |")
    add("|-|-|-|-|")
    for fid, f in fields.items():
        claims = f.get("claims") or []
        if claims:
            text = " ; ".join(_cell(c["text"], 240) for c in claims[:3])
            tags = " ".join(_tags(c.get("evidence")) for c in claims[:3]).strip()
        else:
            text = f"未报告 — {((f.get('gap') or {}).get('where_to_look') or '')}"
            tags = ""
        add(f"| {f.get('label') or fid} | {f.get('status')} | {text} | {tags} |")
    add("")
    ents = {}
    for fid in ("data", "method", "findings"):
        e = (fields.get(fid) or {}).get("entities") or {}
        for k in ("datasets", "metrics", "hyperparameters"):
            if e.get(k):
                ents.setdefault(k, set()).update(e[k])
    if ents:
        add("**自动识别的实体**（正则匹配，可能含噪声）：")
        add("")
        for k, vals in ents.items():
            add(f"- `{k}`: " + ", ".join(sorted(vals)[:14]))
        add("")
    meta_info = card.get("meta") or {}
    bits = []
    for k in ("venue", "year", "arxiv"):
        if meta_info.get(k):
            bits.append(f"{k}={meta_info[k]}")
    if bits:
        add("**出版信息** " + " · ".join(bits)
            + (" " + _tags(meta_info.get("anchors")) if meta_info.get("anchors") else ""))
        add("")
    add(f"**论文类型**：{(card.get('paper_type') or {}).get('value')} "
        f"（依据：{(card.get('paper_type') or {}).get('source')}，"
        f"置信度 {(card.get('paper_type') or {}).get('confidence')}）")
    add("")

    # ---- 2. sections
    add("## 2. 章节笔记（按论文原有顺序）")
    add("")
    add("每节先给该节在论证中的位置（角色/页范围/承接），再给四个字段。")
    add("")
    for sec in pack.get("sections") or []:
        if not sec.get("include_in_notes"):
            continue
        role = sec.get("role")
        add(f"### {_short_title(sec)} — `{sec.get('section_id')}` · {role} · p{sec.get('page_range')}")
        add("")
        bits = [f"角色来源 `{sec.get('role_source')}`"]
        own_chars = sec.get("chars") or 0
        sub_chars = sec.get("subtree_chars") or 0
        if own_chars:
            bits.append(f"本节 {own_chars} 字")
        elif sub_chars:
            bits.append(f"本节无正文，小节共 {sub_chars} 字")
        bits.append(f"含 {len(sec.get('block_ids') or [])} 段")
        if sec.get("parent"):
            bits.append(f"上级 `{sec['parent']}`")
        if sec.get("continues_from"):
            bits.append(f"承接 `{sec['continues_from']}`")
        if sec.get("continues_to"):
            bits.append(f"下接 `{sec['continues_to']}`")
        add("*" + " · ".join(bits) + "*")
        add("")
        notes = sec.get("notes") or {}
        for slot in M.SLOTS:
            text, ev, prov = _slot_text(notes.get(slot))
            if not text:
                continue
            label = M.SLOT_LABEL.get(slot, slot)
            add(f"- **{label}**（{prov}）：{text} {_tags(ev)}")
        for slot in ("conditions", "limitation", "future_work", "data"):
            text, ev, prov = _slot_text(notes.get(slot))
            if not text:
                continue
            label = M.SLOT_LABEL.get(slot, slot)
            add(f"- **{label}**（{prov}）：{text} {_tags(ev)}")
        if sec.get("key_points"):
            add("")
            add("**关键点**")
            add("")
            for kp in sec["key_points"][:6]:
                add(f"- {_cell(kp.get('text'), 300)} {_tags(kp.get('evidence'), 2)}")
        objs = []
        for t in (sec.get("tables") or [])[:6]:
            objs.append(f"表 `{t.get('id')}`（p{t.get('page')}，{t.get('n_rows')}×{t.get('n_cols')}）")
        for f in (sec.get("figures") or [])[:6]:
            cap = (f.get("caption") or "")[:80]
            objs.append(f"图 p{f.get('page')}" + (f"：{cap}" if cap else ""))
        for f in (sec.get("formulas") or [])[:4]:
            objs.append(f"式 `{(f.get('equation_number') or f.get('id') or '')}`（p{f.get('page')}）")
        if objs:
            add("")
            add("**本节图表**：" + "；".join(objs))
        add("")

    # ---- 3. knowledge points
    add("## 3. 知识点")
    add("")
    kps = pack.get("knowledge_points") or []
    if not kps:
        add("未抽取到定义/缩写/数据集/指标条目（见第 5 节）。")
        add("")
    else:
        add("| # | 类型 | 术语 | 缩写/别名 | 释义 | 锚点 |")
        add("|-|-|-|-|-|-|")
        for kp in kps[:80]:
            alias = kp.get("abbreviation") or ""
            others = [a for a in (kp.get("aliases") or []) if a != alias][:2]
            if others:
                alias = ", ".join([x for x in [alias] + others if x])
            add(f"| {kp.get('kp_id')} | {kp.get('type')} | {_cell(kp.get('term'), 60)} | "
                f"{_cell(alias, 60)} | {_cell(kp.get('definition') or '—', 160)} | "
                f"{_tags(kp.get('anchors'), 2)} |")
        add("")
        for kp in kps:
            if kp.get("conflicts"):
                add(f"> **冲突** `{kp.get('term')}` 在同一篇论文里被定义两次且不一致；"
                    f"两个定义都保留，见 knowledge_points.json 的 conflicts 字段。")
                add("")

    # ---- 4. section map
    add("## 4. 章节骨架")
    add("")
    add("| 节 | 标题 | 角色 | 页码 | 块数 | 字数 |")
    add("|-|-|-|-|-|-|")
    for sec in pack.get("sections") or []:
        if not sec.get("include_in_notes"):
            continue
        add(f"| `{sec.get('section_id')}` | {_cell(_short_title(sec), 70)} | {sec.get('role')} | "
            f"p{sec.get('page_range')} | {len(sec.get('subtree_block_ids') or [])} | {sec.get('chars')} |")
    add("")

    # ---- 5. gaps
    add("## 5. 缺口、未报告与不确定")
    add("")
    gaps = pack.get("gaps") or []
    if not gaps:
        add("无。")
        add("")
    else:
        add("| 类型 | 位置 | 原因 | 人工复核入口 |")
        add("|-|-|-|-|")
        for g in gaps[:40]:
            add(f"| {g.get('kind')} | `{_cell(g.get('field'), 60)}` | {_cell(g.get('reason'), 220)} | "
                f"{_cell(g.get('where_to_look'), 160)} |")
        add("")
    for u in pack.get("uncertainty") or []:
        add(f"- {u}")
    if pack.get("uncertainty"):
        add("")

    # ---- 6. verification
    add("## 6. 复核记录")
    add("")
    add(f"- 锚点核验：{v.get('anchor_ok', 0)}/{v.get('anchor_total', 0)} 通过"
        f"（relocated {v.get('relocated', 0)}，broken "
        f"{(v.get('block_missing') or 0) + (v.get('quote_mismatch') or 0) + (v.get('page_mismatch') or 0)}）")
    part = v.get("partition") or {}
    if part:
        add(f"- 章节切分：{part.get('assigned')}/{part.get('blocks_non_heading')} 个正文块各归属唯一章节；"
            f"重叠 {part.get('overlap')}，悬空 {len(part.get('dangling_ids') or [])}")
    hd = v.get("headings") or {}
    if hd:
        add(f"- 标题回指：{hd.get('ok')}/{hd.get('checked')} 个节标题与其原文块匹配")
    if v.get("reproduced"):
        add(f"- 二次解析：{'边界完全一致' if v['reproduced'].get('equal') else '边界不一致，见 verification.json'}")
    add(f"- 数值核验：{v.get('claims_numbers_ok', 0)} 条带数字的论断中，数字全部出现在其引文里；"
        f"不通过 {len(v.get('number_issues') or [])} 条")
    add("")
    add("复核命令（同一份 PDF，独立于本笔记）：")
    add("")
    add("```bash")
    add("python3 scripts/notes_builder.py verify --pdf <paper.pdf> --notes <out>/notes.json --out <out>")
    add("python3 scripts/notes_builder.py search --notes <out>/notes.json --query \"<term>\"")
    add("```")
    add("")
    add(f"由 {M.SKILL_NAME} {M.SKILL_VERSION} 生成。")
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------------------
# paper card and worksheet
# ---------------------------------------------------------------------------

def render_card_md(pack):
    card = pack.get("paper_card") or {}
    src = pack.get("source") or {}
    L = [f"# 论文卡片 — {src.get('title') or 'Untitled'}", ""]
    L.append("| 字段 | status | 内容 | 锚点 |")
    L.append("|-|-|-|-|")
    for fid, f in (card.get("fields") or {}).items():
        claims = f.get("claims") or []
        text = " ; ".join(_cell(c["text"], 300) for c in claims[:3]) if claims else "未报告"
        tags = " ".join(_tags(c.get("evidence")) for c in claims[:3]).strip()
        L.append(f"| {f.get('label') or fid} | {f.get('status')} | {text} | {tags} |")
    L.append("")
    if card.get("not_reported"):
        L.append("**未报告字段**: " + ", ".join(card["not_reported"]))
        L.append("")
    L.append("```json")
    L.append(json.dumps(card.get("compare_row") or {}, ensure_ascii=False, indent=2))
    L.append("```")
    return "\n".join(L) + "\n"


def render_worksheet(pack):
    """The writing model's input: compact, ordered, id-first, no prose to copy."""
    src = pack.get("source") or {}
    L = [f"# Worksheet — {src.get('title') or 'Untitled'}", ""]
    L.append(f"case_id: `{pack.get('case_id')}` · pages: {src.get('page_count')} · "
             f"alignment: `{(pack.get('alignment') or {}).get('mode')}`")
    L.append("")
    L.append("Each section lists the machine-chosen evidence. Anchor id = `p<page>_b<k>`; "
             "cite it in `quotes` when you write. Text marked `extractive` is the "
             "paper's own sentence, not a summary.")
    L.append("")
    for sec in pack.get("sections") or []:
        if not sec.get("include_in_notes"):
            continue
        L.append(f"## {sec.get('section_id')} · {_short_title(sec)} · role={sec.get('role')} · "
                 f"p{sec.get('page_range')}")
        L.append("")
        for slot in ("purpose", "method", "result", "conclusion", "conditions", "data",
                     "limitation", "future_work"):
            evs = [c for c in (sec.get("evidence") or []) if c.get("slot") == slot]
            if not evs:
                continue
            L.append(f"- **{slot}**")
            for c in evs[:4]:
                a = c.get("anchor") or {}
                L.append(f"  - `{a.get('block_id')}` p{a.get('page')} "
                         f"({c.get('confidence')}, {c.get('kind')}): {_cell(c.get('text'), 260)}")
        if sec.get("key_points"):
            L.append("- **key_points (verbatim, already useful)**")
            for kp in sec["key_points"][:5]:
                a = (kp.get("evidence") or [{}])[0]
                L.append(f"  - `{a.get('block_id')}` p{a.get('page')} "
                         f"({kp.get('kind')}): {_cell(kp.get('text'), 240)}")
        L.append("")
    L.append("## paper card candidates")
    L.append("")
    for fid, f in ((pack.get("paper_card") or {}).get("fields") or {}).items():
        claims = f.get("claims") or []
        if not claims:
            L.append(f"- **{fid}**: (none found — write `not_reported` unless you spot it)")
            continue
        L.append(f"- **{fid}** ({f.get('status')})")
        for c in claims[:3]:
            a = (c.get("evidence") or [{}])[0]
            L.append(f"  - `{a.get('block_id')}` p{a.get('page')}: {_cell(c.get('text'), 260)}")
    L.append("")
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------------------
# index and search
# ---------------------------------------------------------------------------

def _entry_terms(text):
    return M.tokens(text)


def build_index(pack):
    entries = []

    def add(kind, eid, text, anchors, extra=None):
        anchors = [a for a in anchors or [] if isinstance(a, dict)]
        entries.append({
            "kind": kind,
            "id": eid,
            "text": text,
            "anchor": anchors[0] if anchors else None,
            "terms": sorted(_entry_terms(text))[:60],
            **(extra or {}),
        })

    for sec in pack.get("sections") or []:
        if not sec.get("include_in_notes"):
            continue
        sid = sec.get("section_id")
        for slot, val in (sec.get("notes") or {}).items():
            text, ev, prov = _slot_text(val)
            if text:
                add("section_slot", f"{sid}.{slot}", text, ev,
                    {"section_id": sid, "slot": slot, "provenance": prov})
        for i, kp in enumerate(sec.get("key_points") or []):
            add("key_point", f"{sid}.kp{i}", kp.get("text") or "",
                kp.get("evidence") or [], {"section_id": sid, "kind_hint": kp.get("kind")})
    for fid, f in ((pack.get("paper_card") or {}).get("fields") or {}).items():
        for i, c in enumerate(f.get("claims") or []):
            add("card", f"card.{fid}[{i}]", c.get("text") or "",
                c.get("evidence") or [], {"field": fid})
    for kp in pack.get("knowledge_points") or []:
        text = " / ".join(x for x in [kp.get("term"), kp.get("definition")] if x)
        add("knowledge_point", kp.get("kp_id") or "", text, kp.get("anchors") or [],
            {"type": kp.get("type"), "term": kp.get("term")})

    terms = {}
    for e in entries:
        for t in e["terms"]:
            terms.setdefault(t, []).append(e["id"])
    return {
        "schema_version": M.SCHEMA_VERSION,
        "entry_count": len(entries),
        "term_count": len(terms),
        "entries": entries,
        "terms": terms,
    }


def search(index, query, top=8, kinds=None):
    q = M.tokens(query)
    if not q:
        return []
    n = max(1, index.get("entry_count") or 1)
    postings = index.get("terms") or {}
    scores = {}
    for term in q:
        ids = postings.get(term) or []
        if not ids:
            continue
        idf = 1.0 + (n / float(1 + len(ids)))
        for eid in ids:
            scores[eid] = scores.get(eid, 0.0) + idf
    by_id = {e["id"]: e for e in index.get("entries") or []}
    out = []
    for eid, s in sorted(scores.items(), key=lambda x: -x[1]):
        e = by_id.get(eid)
        if not e:
            continue
        if kinds and e.get("kind") not in kinds:
            continue
        out.append({
            "score": round(s, 3),
            "kind": e.get("kind"),
            "id": e.get("id"),
            "text": (e.get("text") or "")[:400],
            "anchor": e.get("anchor"),
        })
        if len(out) >= top:
            break
    return out


# ---------------------------------------------------------------------------
# evidence table
# ---------------------------------------------------------------------------

def evidence_rows(pack):
    rows = []
    seen = set()
    for sec in pack.get("sections") or []:
        if not sec.get("include_in_notes"):
            continue
        for c in sec.get("evidence") or []:
            a = c.get("anchor") or {}
            key = (a.get("block_id"), tuple(a.get("span") or ()), c.get("slot"))
            if key in seen:
                continue
            seen.add(key)
            rows.append({
                "anchor_id": c.get("anchor_id"),
                "page": a.get("page"),
                "block_id": a.get("block_id"),
                "bbox": a.get("bbox"),
                "span": a.get("span"),
                "quote": a.get("quote"),
                "section_id": sec.get("section_id"),
                "slot": c.get("slot"),
                "confidence": c.get("confidence"),
                "score": c.get("score"),
                "kind": c.get("kind"),
            })
    return rows


# ---------------------------------------------------------------------------
# the harness contract
# ---------------------------------------------------------------------------

def _card_text(card, fid):
    f = (card.get("fields") or {}).get(fid)
    if not f or not f.get("claims"):
        return None
    vals = [c["text"] for c in f["claims"]]
    return vals[0] if len(vals) == 1 else vals


def contract_values(pack, notes_md, parse_mirrors):
    card = pack.get("paper_card") or {}
    values = dict(parse_mirrors)
    values.update({
        "paper_card": card,
        "card": card,
        "sections": pack.get("sections"),
        "section_summaries": [{k: v for k, v in s.items()
                               if k in ("section_id", "title", "role", "page_range", "notes")}
                              for s in pack.get("sections") or [] if s.get("include_in_notes")],
        "section_map": (pack.get("alignment") or {}).get("sections"),
        "knowledge_points": pack.get("knowledge_points"),
        "key_points": pack.get("knowledge_points"),
        "concepts": pack.get("knowledge_points"),
        "glossary": pack.get("knowledge_points"),
        "evidence": pack.get("evidence"),
        "sources": pack.get("evidence"),
        "anchors": pack.get("evidence"),
        "quotes": [e.get("quote") for e in pack.get("evidence") or []],
        "gaps": pack.get("gaps"),
        "uncertainty": pack.get("uncertainty"),
        "notes": notes_md,
        "notes_markdown": notes_md,
        "summary": (pack.get("overview") or {}).get("text"),
        "overview": (pack.get("overview") or {}).get("text"),
        "verification": pack.get("verification"),
        "quality": pack.get("quality"),
        "status": pack.get("status"),
        "research_question": _card_text(card, "research_question"),
        "question": _card_text(card, "research_question"),
        "rq": _card_text(card, "research_question"),
        "data": _card_text(card, "data"),
        "datasets": (((card.get("fields") or {}).get("data") or {}).get("entities") or {}).get("datasets"),
        "method": _card_text(card, "method"),
        "methods": _card_text(card, "method"),
        "approach": _card_text(card, "method"),
        "findings": _card_text(card, "findings"),
        "main_findings": _card_text(card, "findings"),
        "results": _card_text(card, "findings"),
        "limitations": _card_text(card, "limitations"),
        "limitation": _card_text(card, "limitations"),
        "conclusion": _card_text(card, "conclusion"),
        "conclusions": _card_text(card, "conclusion"),
        "contributions": _card_text(card, "contributions"),
        "conditions": _card_text(card, "conditions"),
        "future_work": _card_text(card, "future_work"),
        "paper_type": (card.get("paper_type") or {}).get("value"),
        "venue": (card.get("meta") or {}).get("venue"),
        "year": (card.get("meta") or {}).get("year"),
    })
    return values


def _norm_field(name):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", (name or "").lower()).strip("_")


def resolve_contract(declared, values):
    satisfied, missing = {}, []
    normed = {_norm_field(k): (k, v) for k, v in values.items()}
    for raw in declared:
        key = _norm_field(raw)
        hit = None
        if key in normed:
            hit = normed[key][1]
        else:
            for nk, (_k, v) in normed.items():
                if len(nk) > 3 and (key in nk or nk in key):
                    hit = v
                    break
        if hit is None:
            missing.append(raw)
        else:
            satisfied[raw] = hit
    return satisfied, missing


def build_result(pack, notes_md, parse_mirrors, declared, raw_contract, runtime,
                 task_excerpt, errors, change_log):
    satisfied, missing = resolve_contract(declared, contract_values(pack, notes_md, parse_mirrors))
    status = pack.get("status") or "ok"
    reasons = list(pack.get("status_reasons") or [])
    if declared and missing and status == "ok":
        status = "partial"
        reasons.append(f"{len(missing)} declared field(s) have no machine or model value: "
                       + ", ".join(missing[:8]))
    parse = pack.get("parse") or {}
    result = {
        "case_id": pack.get("case_id"),
        "status": status,
        "status_reasons": reasons,
        "skill": {"name": M.SKILL_NAME, "version": M.SKILL_VERSION,
                  "schema_version": M.SCHEMA_VERSION},
        "generated_at": pack.get("generated_at"),
        "coordinate_system": "PDF user space: origin bottom-left, y increases upward",
        "inputs": [pack.get("source")],
        "output_contract": {
            "declared": declared,
            "raw": raw_contract,
            "satisfied": satisfied,
            "missing": missing,
            "note": ("a field is filled only when a value exists in notes.json or the paper card; "
                     "anything else is listed in 'missing' and in gaps[] rather than invented"),
        },
        "paper_card": pack.get("paper_card"),
        "sections": pack.get("sections"),
        "section_map": (pack.get("alignment") or {}).get("sections"),
        "alignment": pack.get("alignment"),
        "knowledge_points": pack.get("knowledge_points"),
        "gaps": pack.get("gaps"),
        "overview": pack.get("overview"),
        "quality": pack.get("quality"),
        "verification": pack.get("verification"),
        "evidence_count": len(pack.get("evidence") or []),
        "notes_markdown": notes_md,
        "result": {
            "page_count": parse.get("page_count"),
            "typography": parse.get("typography"),
            "front_matter": parse.get("front_matter"),
            "headings": parse.get("headings"),
            "quality": parse.get("quality"),
            "note": ("the full parse -- every block, table, formula and figure -- is in "
                     "documents[0], parsed.md and structure.json"),
        },
        "documents": [parse] if parse else [],
        "uncertainty": pack.get("uncertainty"),
        "errors": errors,
        "change_log": change_log,
        "runtime": runtime,
        "task_excerpt": task_excerpt,
    }
    # convenience mirrors, so a reader does not have to walk documents[0]
    for key, val in (parse_mirrors or {}).items():
        if key == "markdown":
            continue
        result.setdefault(key, val)
    return result


def write_json(path, obj):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    return path

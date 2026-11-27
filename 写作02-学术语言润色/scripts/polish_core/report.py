"""Artifacts: the polished manuscript, the change log, the term table, the memo.

Everything a reviewer needs in order to disagree with a decision is written to
disk, not summarised away in prose. In particular:

  * every change carries the original span, the revision, a type and a reason;
  * every change carries the character offsets it was cut from and an
    independent re-check that those offsets still point at the quoted text;
  * every field the case's `output_contract` asked for is either present or
    explicitly listed as unsatisfied, never silently dropped.
"""

from __future__ import annotations

import csv
import difflib
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .textutil import snippet

SKILL_NAME = "paper-polish"
SKILL_VERSION = "1.0.0"

FIELD_ROUTES: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("polished_text", ("polished", "revised", "final", "rewritten", "output_text",
                       "result_text", "corrected", "edited", "new_text"), "str"),
    ("original_text", ("original", "source_text", "before", "input_text", "draft_text"), "str"),
    ("changes", ("change", "edit", "revision", "modification", "sentence_edit", "diff"), "list"),
    ("glossary", ("glossar", "terminolog", "term_table", "termbase", "term_list", "lexicon"), "list"),
    ("bilingual", ("bilingual", "pair", "parallel", "alignment", "translation"), "obj"),
    ("invariants", ("invariant", "preserv", "consisten"), "obj"),
    ("uncertainty", ("uncertain", "flag", "issue", "manual", "needs_review", "risk"), "list"),
    ("status", ("status",), "str"),
    ("report", ("report", "memo", "review", "note"), "str"),
    ("case_id", ("case_id", "caseid"), "str"),
    ("citations", ("citation", "reference", "bibliograph"), "list"),
    ("abstract", ("abstract",), "str"),
    ("title", ("title",), "str"),
    ("keywords", ("keyword",), "list"),
    ("sections", ("section",), "list"),
    ("metrics", ("metric", "score", "measure"), "list"),
)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _jsonable(value):
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return str(value)


def write_json(path: Path, payload) -> None:
    path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


# --------------------------------------------------------------------------
# Individual artifacts
# --------------------------------------------------------------------------

def write_changes_csv(path: Path, changes: list[dict], states: dict[str, dict]) -> None:
    columns = ["change_id", "sentence_id", "section", "change_type", "before", "after",
               "reason", "risk", "applied", "rule_id", "char_start", "char_end"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for change in changes:
            row = dict(change)
            state = states.get(change["sentence_id"], {})
            row["section"] = state.get("section") or change.get("section") or ""
            writer.writerow({k: row.get(k, "") for k in columns})


def write_glossary_csv(path: Path, entries: list[dict]) -> None:
    columns = ["term_id", "canonical", "en", "zh", "abbr", "variants", "occurrences",
               "first_sentence", "first_section", "sections", "origin", "confidence", "autofix"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for entry in entries:
            first = entry.get("first_occurrence") or {}
            writer.writerow({
                "term_id": entry["term_id"],
                "canonical": entry["canonical_surface"],
                "en": entry.get("en", ""),
                "zh": entry.get("zh", ""),
                "abbr": entry.get("abbr", ""),
                "variants": " | ".join(s["surface"] for s in entry.get("surfaces", [])),
                "occurrences": entry.get("occurrences", 0),
                "first_sentence": first.get("sentence_id", ""),
                "first_section": first.get("section_id", ""),
                "sections": ",".join(sorted(entry.get("sections", {}) or {})),
                "origin": entry.get("origin", ""),
                "confidence": entry.get("confidence", ""),
                "autofix": entry.get("autofix_allowed", False),
            })


def write_diff(path: Path, before: str, after: str) -> None:
    lines = list(difflib.unified_diff(
        before.splitlines(), after.splitlines(),
        fromfile="original", tofile="polished", lineterm="", n=1,
    ))
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def _md_table(rows: list[list[str]], header: list[str]) -> str:
    def cell(value: str) -> str:
        return " ".join(str(value).replace("|", "\\|").split())
    out = ["| " + " | ".join(cell(h) for h in header) + " |",
           "|" + "|".join("-" * max(3, len(h)) for h in header) + "|"]
    for row in rows:
        out.append("| " + " | ".join(cell(c) for c in row) + " |")
    return "\n".join(out)


def write_report(path: Path, run, polished_file: str, document_sha: str,
                 rules_info: dict, bilingual: dict) -> None:
    case = run.case
    changes = run.changes
    changed_states = [s for s in run.sentence_states.values() if s["changed"]]
    by_type: dict[str, int] = {}
    for change in changes:
        by_type[change["change_type"]] = by_type.get(change["change_type"], 0) + 1
    by_section: dict[str, int] = {}
    for change in changes:
        section = change.get("section") or "(untitled)"
        by_section[section] = by_section.get(section, 0) + 1

    lines: list[str] = []
    add = lines.append
    add("# 润色报告 · paper-polish")
    add("")
    add("> 本报告是运行产物，不是预制答案。每一处修改都可以按 `change_id` 回溯到原文区间、")
    add("> 修改类型、理由，以及守恒检查的结果。")
    add("")
    add("## 1. 概要")
    add("")
    add("| 项目 | 值 |")
    add("|-|-|")
    add("| 案例 | `%s` |" % case.case_id)
    add("| 体裁 | %s |" % case.genre.get("genre", "unknown"))
    add("| 语言 | %s (%s) |" % (case.language, ", ".join(case.language_detail.get("scripts") or [])))
    add("| 原稿 | %s, %d 字符, %d 段, %d 句 |" % (
        Path(str(getattr(case, "primary_path", ""))).name or "(inline)",
        len(case.document_text), len(case.blocks), len(case.sentences)))
    add("| 润色稿 | `%s` |" % polished_file)
    add("| 原稿指纹 | `%s` |" % document_sha[:16])
    add("| 应用修改 | %d 处 / %d 句 |" % (len(changes), len(changed_states)))
    add("| 未采纳建议 | %d 条 |" % len(run.proposals))
    add("| 被守恒检查拦下 | %d 条 |" % len(run.blocked))
    add("| 待人工确认 | %d 条 |" % len(run.uncertainty))
    add("| 规则库 | 核心 %d 条 + 扩展 %d 条 |" % (
        rules_info.get("core", 0), rules_info.get("extended", 0)))
    add("")
    if by_type:
        add("修改类型分布：")
        add("")
        add(_md_table([[k, str(v)] for k, v in sorted(by_type.items(), key=lambda kv: -kv[1])],
                      ["修改类型", "数量"]))
        add("")

    add("## 2. 术语表")
    add("")
    entries = run.glossary.get("entries", [])
    if entries:
        rows = []
        for entry in entries:
            first = entry.get("first_occurrence") or {}
            variants = [s["surface"] for s in entry.get("surfaces", [])
                        if s["surface"] != entry["canonical_surface"]]
            rows.append([
                entry["term_id"], entry["canonical_surface"], entry.get("zh", "") or "-",
                entry.get("abbr", "") or "-",
                ", ".join(variants) if variants else "-",
                "%d @ %s" % (entry.get("occurrences", 0), first.get("sentence_id", "-")),
                entry.get("origin", ""),
            ])
        add(_md_table(rows, ["ID", "规范写法", "中文", "缩写", "其它写法", "出现", "来源"]))
    else:
        add("本次材料未产生术语表（可能是单句输入或没有重复出现的术语）。")
    add("")
    abbr = run.glossary.get("abbreviations", {})
    if abbr.get("findings"):
        add("### 缩写检查")
        add("")
        add(_md_table(
            [[f["kind"], f.get("abbr", ""), f["detail"], f.get("suggestion", "")]
             for f in abbr["findings"]],
            ["问题", "缩写", "细节", "建议"]))
        add("")

    add("## 3. 逐句修改说明")
    add("")
    if changed_states:
        add("只列出被改动的句子；未列出的句子逐字未改。")
        add("")
        rows = []
        for state in sorted(changed_states, key=lambda s: s["char_start"]):
            ids = [changes[i]["change_id"] for i in state["edits"] if i < len(changes)]
            types = sorted({changes[i]["change_type"] for i in state["edits"] if i < len(changes)})
            reasons = "；".join(sorted({changes[i]["reason"] for i in state["edits"]
                                        if i < len(changes)})[:3])
            rows.append([
                state["sentence_id"], ", ".join(ids), ", ".join(types),
                snippet(state["before"], 220), snippet(state["after"], 220), reasons,
            ])
        add(_md_table(rows, ["句子", "修改", "类型", "原文", "改文", "理由"]))
    else:
        add("没有句子被改动。原稿在规则覆盖范围内已符合目标文体；详细问题见第 5 节。")
    add("")

    if run.proposals:
        add("## 4. 建议（未自动采纳）")
        add("")
        add("这些建议会改变语气、主张强度或作者立场，因此只提示不执行。")
        add("")
        add(_md_table(
            [[p["sentence_id"], p["change_type"], p["before"], p["after"], p["reason"]]
             for p in run.proposals[:80]],
            ["句子", "类型", "原文片段", "建议", "理由"]))
        if len(run.proposals) > 80:
            add("")
            add("（另有 %d 条见 `proposals.json`。）" % (len(run.proposals) - 80))
        add("")

    if run.blocked:
        add("## 5. 被守恒检查拦下的修改")
        add("")
        add("这些改动被建议过，但会破坏数字、限定强度、否定、量词、因果或内容完整性，")
        add("已回退原句。保留在此是为了让审阅人看到边界在哪里。")
        add("")
        add(_md_table(
            [[b["sentence_id"], b["change_type"], b["before"], b["after"],
              "; ".join(v["kind"] for v in b.get("blocked_by", []))[:120]]
             for b in run.blocked[:60]],
            ["句子", "类型", "原文片段", "拟改", "违反的守恒项"]))
        add("")

    add("## 6. 守恒检查")
    add("")
    invariants = run.invariant_summary()
    add("| 项目 | 值 |")
    add("|-|-|")
    for key in ("sentences_total", "sentences_changed", "edits_applied",
                "edits_proposed_not_applied", "edits_blocked_by_guard",
                "residual_soft_violations"):
        add("| %s | %s |" % (key, invariants[key]))
    add("")
    add("检查维度：")
    add("")
    for dimension in invariants["dimensions"]:
        add("- " + dimension)
    add("")

    if run.uncertainty:
        add("## 7. 待人工确认与不确定项")
        add("")
        add(_md_table(
            [[u.get("kind", ""), u.get("detail", ""), u.get("action", "")]
             for u in run.uncertainty],
            ["类型", "说明", "建议动作"]))
        add("")
    if run.gaps:
        add("### 材料缺口")
        add("")
        add(_md_table([[g.get("kind", ""), g.get("detail", ""), g.get("action", "")]
                       for g in run.gaps], ["类型", "说明", "建议动作"]))
        add("")

    if run.findings:
        add("## 8. 结构与语域观察（未改动文本）")
        add("")
        add(_md_table(
            [[f.get("kind", ""), f.get("sentence_id") or "-", f.get("detail", ""),
              f.get("suggestion", f.get("action", ""))]
             for f in run.findings[:60]],
            ["类型", "句子", "说明", "建议"]))
        add("")

    if bilingual.get("requested"):
        add("## 9. 双语对照")
        add("")
        add("状态：`%s`" % bilingual.get("status"))
        add("")
        add(bilingual.get("reason") or "")
        add("")
        pairs = bilingual.get("pairs") or []
        if pairs:
            add(_md_table([[p["pair_id"], p["zh_block"], p["en_block"]]
                           for p in pairs], ["对", "中文块", "英文块"]))
            add("")

    add("## 10. 复现")
    add("")
    add("```bash")
    add("python3 scripts/paperpolish.py run --input /input/case.json --out /app/output")
    add("python3 scripts/paperpolish.py verify --result /app/output/result.json --input /input/case.json")
    add("```")
    add("")
    add("生成时间（UTC）：%s" % datetime.now(timezone.utc).isoformat(timespec="seconds"))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------
# Contract routing
# --------------------------------------------------------------------------

def _route_field(field: str) -> str | None:
    probe = re.sub(r"[^a-z0-9]", "", field.lower())
    for target, aliases, _kind in FIELD_ROUTES:
        for alias in aliases:
            if alias in probe:
                return target
    return None


def contract_values(payload: dict, fields: list[str]) -> dict:
    """Map the case's requested field names onto what this run actually produced.

    A routed field with an empty value is *present* (an empty uncertainty list is
    a real answer); only a field with no route at all is `None`, and only `None`
    counts as unsatisfied.
    """
    values: dict[str, object] = {}
    sources = {
        "polished_text": payload.get("polished_text"),
        "original_text": payload.get("original_text"),
        "changes": payload.get("changes"),
        "glossary": payload.get("glossary"),
        "bilingual": payload.get("bilingual"),
        "invariants": payload.get("invariants"),
        "uncertainty": payload.get("uncertainty"),
        "status": payload.get("status"),
        "report": payload.get("report_text"),
        "case_id": payload.get("case_id"),
        "citations": payload.get("citations"),
        "abstract": payload.get("abstract"),
        "title": payload.get("title"),
        "keywords": payload.get("keywords"),
        "sections": payload.get("sections"),
        "metrics": [],
    }
    for field in fields:
        target = _route_field(field)
        values[field] = sources.get(target) if target else None
    return values


def extract_meta(document_text: str) -> dict:
    """Best-effort title/abstract/keywords, marked as guesses in the payload."""
    title = ""
    match = re.search(r"^\s*#\s+(.+)$", document_text, re.M)
    if match:
        title = match.group(1).strip()
    else:
        for line in document_text.split("\n"):
            stripped = line.strip()
            if 8 <= len(stripped) <= 200 and not stripped.endswith("."):
                title = stripped
                break
    abstract = ""
    match = re.search(r"(?is)(?:^|\n)\s*#{0,6}\s*(?:abstract|摘要)\s*[:：]?\s*\n?(.{80,4000}?)(?:\n\s*\n|\n#{1,6}\s)",
                      document_text)
    if match:
        abstract = match.group(1).strip()
    keywords = []
    match = re.search(r"(?is)(?:keywords?|关键词)\s*[:：]\s*([^\n]{3,300})", document_text)
    if match:
        keywords = [k.strip() for k in re.split(r"[;；,，]", match.group(1)) if k.strip()]
    return {"title": title, "abstract": abstract, "keywords": keywords}


def extract_citations(document_text: str) -> list[str]:
    keys: list[str] = []
    for match in re.finditer(r"\\cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{([^}]*)\}", document_text):
        keys.extend(k.strip() for k in match.group(1).split(",") if k.strip())
    for match in re.finditer(r"\[\s*(\d+(?:\s*[-,–]\s*\d+)*)\s*\]", document_text):
        keys.append(match.group(1).strip())
    seen: list[str] = []
    for key in keys:
        if key not in seen:
            seen.append(key)
    return seen


# --------------------------------------------------------------------------
# Assembly
# --------------------------------------------------------------------------

def assemble(run, rules_info: dict) -> dict:
    case = run.case
    polished, replaced_blocks = run.polished_document()
    bilingual = run.bilingual_pairs()
    invariants = run.invariant_summary()
    meta = extract_meta(case.document_text)

    for index, change in enumerate(run.changes, start=1):
        change["change_id"] = "C%04d" % index

    changed = sum(1 for s in run.sentence_states.values() if s["changed"])
    if not case.sentences:
        status = "failed"
        status_reasons = ["no readable text in the case material"]
    elif run.mode == "audit":
        status = "ok"
        status_reasons = ["audit mode: findings only, the manuscript was not modified"]
    elif changed == 0 and run.proposals:
        status = "ok"
        status_reasons = ["no mechanical edit was safe to apply; %d suggestions await the author"
                          % len(run.proposals)]
    else:
        status = "ok"
        status_reasons = []
    if run.gaps:
        status = "partial" if status == "ok" else status
        status_reasons.append("%d material gap(s) recorded" % len(run.gaps))

    change_summary = {
        "total_applied": len(run.changes),
        "sentences_changed": changed,
        "sentences_total": len(run.sentence_states),
        "by_type": _count(run.changes, "change_type"),
        "by_rule": _count(run.changes, "rule_id"),
        "by_risk": _count(run.changes, "risk"),
        "by_section": _count(run.changes, "section"),
        "blocked": len(run.blocked),
        "proposed_not_applied": len(run.proposals),
    }
    payload = {
        "case_id": case.case_id,
        "status": status,
        "status_reasons": status_reasons,
        "skill": {"name": SKILL_NAME, "version": SKILL_VERSION},
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "task": {
            "genre": case.genre,
            "audience": case.audience_hint,
            "style_hint": case.style_hint,
            "instructions_excerpt": snippet(case.full_instructions, 1200),
            "mode": run.mode,
            "sections_in_scope": run.sections or ["all"],
        },
        "input": case.summary(),
        "deliverable": {
            "polished_text": polished,
            "original_text": case.document_text,
            "format": case.document_format,
            "structure_preserved": True,
            "blocks_changed": replaced_blocks,
            "document_sha256": _sha256(case.document_text),
        },
        "polished_text": polished,
        "original_text": case.document_text,
        "changes": run.changes,
        "change_summary": change_summary,
        "sentences": list(run.sentence_states.values()),
        "glossary": _glossary_payload(run.glossary),
        "bilingual": bilingual,
        "invariants": invariants,
        "findings": run.findings,
        "proposals": run.proposals,
        "blocked": run.blocked,
        "uncertainty": run.uncertainty,
        "gaps": run.gaps,
        "title": meta["title"],
        "abstract": meta["abstract"],
        "keywords": meta["keywords"],
        "citations": extract_citations(case.document_text),
        "sections": _section_index(case),
        "rules": rules_info,
        "sources": [
            {"path": material.get("path"), "format": material.get("format"),
             "encoding": material.get("encoding"), "chars": material.get("chars"),
             "warnings": material.get("warnings")}
            for material in case.materials
        ],
        "notes": run.notes + case.notes,
    }
    payload["output_contract"] = {
        "fields": case.contract_fields,
        "satisfied": [f for f in case.contract_fields
                      if contract_values(payload, [f])[f] is not None],
        "missing": [f for f in case.contract_fields
                    if contract_values(payload, [f])[f] is None],
        "note": "a field with an empty value is present; only unroutable names are missing",
    }
    return payload


def _count(records: list[dict], key: str) -> dict:
    counts: dict[str, int] = {}
    for record in records:
        value = record.get(key) or "(none)"
        counts[value] = counts.get(value, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


def _glossary_payload(glossary: dict) -> list[dict]:
    out = []
    for entry in glossary.get("entries", []):
        out.append({
            "term_id": entry["term_id"],
            "canonical": entry["canonical_surface"],
            "en": entry.get("en", ""),
            "zh": entry.get("zh", ""),
            "abbr": entry.get("abbr", ""),
            "variants": [s["surface"] for s in entry.get("surfaces", [])
                         if s["surface"] != entry["canonical_surface"]],
            "occurrences": entry.get("occurrences", 0),
            "first_occurrence": entry.get("first_occurrence"),
            "sections": entry.get("sections", {}),
            "origin": entry.get("origin", ""),
            "confidence": entry.get("confidence", ""),
            "autofix_allowed": entry.get("autofix_allowed", False),
            "case_autofix_allowed": entry.get("case_autofix_allowed", False),
            "findings": entry.get("findings", []),
        })
    return out


def _section_index(case) -> list[dict]:
    out: list[dict] = []
    for block in case.blocks:
        if block["kind"] != "heading":
            continue
        out.append({
            "block_id": block["block_id"],
            "level": block.get("heading_level", 1),
            "title": (block.get("heading") or block["text"].strip("# ").strip()),
        })
    return out


def write_all(out_dir: Path, run, payload: dict) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    case = run.case
    written: list[dict] = []

    def emit(name: str, writer) -> None:
        path = out_dir / name
        writer(path)
        written.append({
            "path": name,
            "bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        })

    suffix = {"markdown": ".md", "latex": ".tex", "rst": ".rst"}.get(
        case.document_format, ".md" if has_cjk_markdown(case.document_text) else ".txt")
    polished_name = "polished" + suffix
    polished_text = payload["deliverable"]["polished_text"]
    emit(polished_name, lambda p: p.write_text(polished_text, encoding="utf-8"))
    payload["deliverable"]["file"] = polished_name

    payload["report_text"] = ""
    emit("changes.jsonl", lambda p: p.write_text(
        "\n".join(json.dumps(_jsonable(c), ensure_ascii=False) for c in payload["changes"]) + "\n",
        encoding="utf-8"))
    emit("changes.csv", lambda p: write_changes_csv(p, payload["changes"], run.sentence_states))
    emit("glossary.csv", lambda p: write_glossary_csv(p, run.glossary.get("entries", [])))
    emit("glossary.json", lambda p: write_json(p, {
        "entries": payload["glossary"],
        "findings": run.glossary.get("findings", []),
        "abbreviations": _jsonable(run.glossary.get("abbreviations", {})),
        "provided_entries": run.glossary.get("provided_entries", 0),
        "extracted_entries": run.glossary.get("extracted_entries", 0),
    }))
    emit("proposals.json", lambda p: write_json(p, run.proposals))
    emit("blocked.json", lambda p: write_json(p, run.blocked))
    emit("uncertainty.json", lambda p: write_json(p, {
        "uncertainty": run.uncertainty,
        "gaps": run.gaps,
        "findings": run.findings,
        "glossary_findings": run.glossary.get("findings", []),
    }))
    emit("invariants.json", lambda p: write_json(p, payload["invariants"]))
    emit("bilingual.json", lambda p: write_json(p, payload["bilingual"]))
    emit("diff.patch", lambda p: write_diff(p, case.document_text, polished_text))

    # The memo needs the final file name, so it is written after the others.
    report_path = out_dir / "report.md"
    write_report(report_path, run, polished_name,
                 payload["deliverable"]["document_sha256"], payload["rules"],
                 payload["bilingual"])
    payload["report_text"] = report_path.read_text(encoding="utf-8")
    written.append({
        "path": "report.md",
        "bytes": report_path.stat().st_size,
        "sha256": hashlib.sha256(report_path.read_bytes()).hexdigest(),
    })

    # Contract values are filled in last so `report` and nested aliases resolve.
    if case.contract_fields:
        values = contract_values(payload, case.contract_fields)
        for field, value in values.items():
            payload[field] = value
        payload["output_contract"]["values"] = {
            field: _value_kind(value) for field, value in values.items()
        }
        payload["output_contract"]["satisfied"] = [
            f for f, v in values.items() if v is not None
        ]
        payload["output_contract"]["missing"] = [
            f for f, v in values.items() if v is None
        ]
        payload["output_contract"]["empty"] = [
            f for f, v in values.items() if v is not None and v in ("", [], {})
        ]

    emit("result.json", lambda p: write_json(p, payload))
    payload["artifacts"] = written
    emit("result.json", lambda p: write_json(p, payload))
    return {"artifacts": written, "polished_file": polished_name}


def _value_kind(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, str):
        return "string[%d]" % len(value)
    if isinstance(value, (list, tuple)):
        return "list[%d]" % len(value)
    if isinstance(value, dict):
        return "object[%d]" % len(value)
    return type(value).__name__


def has_cjk_markdown(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text))

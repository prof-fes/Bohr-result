"""Deliverable writing: result.json, the human report, and the evidence tables.

The contract is the risky part.  A case declares ``output_contract.fields`` with
names nobody can predict, so the routing below is a *table of aliases*: a field
is satisfied only when a real artifact backs it, and an unmatched field is
written as ``null`` and listed under ``output_contract.missing`` with the reason.
Writing a plausible-looking string for an unknown field would make the result
look complete and be wrong, which is the failure mode this skill exists to
avoid.
"""

from __future__ import annotations

import os
import re
import sys

from . import textutil

ROUTES = [
    # (regex on the field name, artifact key, kind)
    (r"^(case_?id)$", "case_id", "value"),
    (r"(main_?)?(tex|latex)_?(source|file|code|path)?$|^(source|document|manuscript)$|\.tex$",
     "main_tex", "path"),
    (r"pdf|compiled|render", "pdf", "path"),
    (r"log|build_?log|compile_?log|console", "log", "path"),
    (r"^(aux)$|aux_?file", "aux", "path"),
    (r"bib(tex)?_?(file|path)?$|references?_?(file|path)$", "bib", "path"),
    (r"error|diagnos|problem|failure", "diagnosis", "json"),
    (r"fix|change|patch|repair|diff", "fixes", "json"),
    (r"source|provenance|trace|evidence|mapping", "sources", "json"),
    (r"gap|uncertain|missing|todo|todo_?item|need", "gaps", "json"),
    (r"check|verif|validat|assert", "checks", "json"),
    (r"(?:^|_)(status|state|outcome)$", "status", "value"),
    (r"page|pages|page_?count", "pages", "value"),
    (r"engine|toolchain|tex_?version|compiler|environment|distribution", "toolchain", "json"),
    (r"reproduc|rebuild|command|makefile", "reproduce", "json"),
    (r"ref|label|crossref", "refs", "json"),
    (r"cite|bibliograph|bib_?entry", "citations", "json"),
    (r"table", "tables", "json"),
    (r"equation|math|formula", "equations", "json"),
    (r"summary|report|note|memo", "summary", "text"),
    (r"warn", "warnings", "json"),
    (r"artifact|deliverable|output|file_?list", "artifacts_list", "json"),
]

KIND_HINT = {
    "main_tex": "text/tex", "pdf": "binary/pdf", "log": "text",
    "diagnosis": "object", "fixes": "array", "sources": "array",
    "gaps": "array", "checks": "array", "status": "string",
    "pages": "number", "toolchain": "object", "reproduce": "object",
    "refs": "array", "citations": "array", "tables": "array",
    "equations": "array", "summary": "string", "warnings": "array",
    "artifacts_list": "array", "case_id": "string", "aux": "path",
    "bib": "path",
}


def route_field(field, ctx):
    """Resolve one contract field name to (value, note)."""
    name = field.strip()
    key_norm = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    for pattern, key, kind in ROUTES:
        if re.search(pattern, key_norm):
            value = _fetch(key, ctx)
            if value in (None, "", [], {}):
                return None, "字段 %s 映射到 %s，但本次运行没有产出它" % (name, key)
            return value, "routed:%s" % key
    return None, "字段 %s 不在路由表内，未编造内容" % name


def _fetch(key, ctx):
    artifacts = ctx.get("artifacts") or {}
    if key == "case_id":
        return ctx.get("case_id")
    if key == "status":
        return ctx.get("status")
    if key == "pages":
        return ctx.get("pages")
    if key == "main_tex":
        return _artifact_value(artifacts, "main_tex", ctx, "text")
    if key == "pdf":
        return _artifact_value(artifacts, "pdf", ctx, "text")
    if key == "log":
        return _artifact_value(artifacts, "log", ctx, "text")
    if key == "aux":
        return _artifact_value(artifacts, "aux", ctx, "text")
    if key == "bib":
        return _artifact_value(artifacts, "bib", ctx, "text")
    if key in ("diagnosis", "fixes", "sources", "gaps", "checks", "toolchain",
               "reproduce", "refs", "citations", "tables", "equations",
               "warnings", "artifacts_list", "summary"):
        return ctx.get(key)
    return None


def _artifact_value(artifacts, key, ctx, mode):
    path = artifacts.get(key)
    if not path or not os.path.isfile(path):
        return None
    if key in ("main_tex", "log") and mode == "text":
        text, _ = textutil.read_text(path, "")
        return text if key == "main_tex" else os.path.basename(path)
    return os.path.basename(path)


def build_result(ctx):
    """Assemble the result.json object (contract routing included)."""
    fields = ctx.get("contract_fields") or []
    routed = {}
    missing = []
    satisfaction = []
    for field in fields:
        value, note = route_field(field, ctx)
        routed[field] = value
        satisfaction.append({"field": field, "satisfied": value is not None, "note": note})
        if value is None:
            missing.append({"field": field, "reason": note})

    result = {
        "case_id": ctx.get("case_id"),
        "skill": {"name": "latexforge", "version": ctx.get("skill_version", "1.0.0")},
        "status": ctx.get("status"),
        "status_reasons": ctx.get("status_reasons") or [],
        "mode": ctx.get("mode"),
        "input": ctx.get("input") or {},
        "deliverable": ctx.get("deliverable") or {},
        "artifacts": {k: textutil.rel(v, ctx["out_dir"]) if (ctx.get("out_dir") and isinstance(v, str))
                      else v for k, v in (ctx.get("artifacts") or {}).items()},
        "build": ctx.get("build") or {},
        "diagnosis": ctx.get("diagnosis") or {},
        "changes": ctx.get("fixes") or [],
        "checks": ctx.get("checks") or [],
        "check_summary": ctx.get("check_summary") or {},
        "sources": ctx.get("sources") or [],
        "gaps": ctx.get("gaps") or [],
        "uncertainty": ctx.get("uncertainty") or {},
        "toolchain": ctx.get("toolchain") or {},
        "reproduce": ctx.get("reproduce") or {},
        "output_contract": {
            "fields": fields,
            "satisfied": [s["field"] for s in satisfaction if s["satisfied"]],
            "missing": missing,
            "detail": satisfaction,
        },
    }
    # contract fields also appear at top level, which is where the harness looks
    for field, value in routed.items():
        if field in result:
            if result[field] == value:
                continue          # already there with the same content
            key = field + "_field"
        else:
            key = field
        result[key] = value
    return result


def write_reports(out_dir, ctx, result):
    """Write the human-readable report and the CSV evidence tables."""
    artifacts = ctx.get("artifacts") or {}
    main_tex = artifacts.get("main_tex")
    report = _compile_report(ctx, result)
    path = os.path.join(out_dir, "compile_report.md")
    textutil.write_text(path, report)
    artifacts["compile_report"] = path

    fixes = ctx.get("fixes") or []
    textutil.csv_write(os.path.join(out_dir, "fixes.csv"),
                       [[f.get("n", i + 1), f.get("action"), f.get("file"), f.get("line"),
                         f.get("confidence"), f.get("reason"), f.get("applied"),
                         textutil.clip(f.get("before"), 80), textutil.clip(f.get("after"), 80)]
                        for i, f in enumerate(fixes)],
                       ["n", "action", "file", "line", "confidence", "reason", "applied",
                        "before", "after"])

    diag = ctx.get("diagnosis") or {}
    rows = []
    for f in diag.get("initial_findings") or []:
        rows.append(["static", f.get("id"), f.get("category"), f.get("file"), f.get("line"),
                     f.get("root_cause") or f.get("message"),
                     textutil.clip(f.get("message"), 120), textutil.clip(f.get("evidence"), 80)])
    for e in diag.get("initial_errors") or []:
        rows.append(["tex", e.get("id"), e.get("category"), e.get("file"), e.get("line"),
                     e.get("root_cause") or e.get("why"),
                     textutil.clip(e.get("message"), 120), textutil.clip(e.get("evidence"), 80)])
    for e in diag.get("errors") or []:
        rows.append(["tex-final", e.get("id"), e.get("category"), e.get("file"), e.get("line"),
                     e.get("root_cause") or e.get("why"),
                     textutil.clip(e.get("message"), 120), textutil.clip(e.get("evidence"), 80)])
    textutil.csv_write(os.path.join(out_dir, "errors.csv"), rows,
                       ["stage", "id", "category", "file", "line", "root_cause",
                        "message", "evidence"])

    textutil.csv_write(os.path.join(out_dir, "sources.csv"),
                       [[s.get("artifact"), s.get("kind"), s.get("source"),
                         textutil.clip(s.get("quote"), 160)] for s in (ctx.get("sources") or [])],
                       ["artifact", "kind", "source", "quote"])

    textutil.csv_write(os.path.join(out_dir, "gaps.csv"),
                       [[i + 1, g.get("what"), g.get("where"), g.get("why"),
                         g.get("needs") or "作者确认"]
                        for i, g in enumerate(ctx.get("gaps") or [])],
                       ["n", "what", "where", "why", "needs"])

    textutil.csv_write(os.path.join(out_dir, "checks.csv"),
                       [[c.get("id"), c.get("name"), c.get("status"), c.get("detail")]
                        for c in (ctx.get("checks") or [])],
                       ["id", "name", "status", "detail"])

    textutil.write_json(os.path.join(out_dir, "result.json"), result)
    artifacts["result_json"] = os.path.join(out_dir, "result.json")
    return path


def _compile_report(ctx, result):
    b = ctx.get("build") or {}
    lines = []
    lines.append("# Compile report — %s" % ctx.get("case_id"))
    lines.append("")
    lines.append("| 项 | 值 |")
    lines.append("|---|---|")
    lines.append("| 状态 | `%s` |" % ctx.get("status"))
    lines.append("| 模式 | `%s` |" % ctx.get("mode"))
    lines.append("| 主文件 | `%s` |" % (ctx.get("deliverable") or {}).get("main_file", "?"))
    lines.append("| 引擎 | `%s` |" % (b.get("engine") or "无"))
    lines.append("| 编译遍数 | %s |" % (b.get("passes") or []).__len__())
    lines.append("| 页数 | %s |" % (b.get("pages") if b.get("pages") is not None else "—"))
    lines.append("| 硬错误 | %s |" % len((ctx.get("diagnosis") or {}).get("errors") or []))
    lines.append("| 自动修复 | %s |" % sum(1 for f in (ctx.get("fixes") or []) if f.get("applied")))
    cs = ctx.get("check_summary") or {}
    lines.append("| 检查 | pass %s / warn %s / fail %s / skip %s |" % (
        cs.get("pass", 0), cs.get("warn", 0), cs.get("fail", 0), cs.get("skip", 0)))
    lines.append("")
    if ctx.get("status_reasons"):
        lines.append("## 状态原因")
        lines.append("")
        for r in ctx["status_reasons"]:
            lines.append("* %s" % r)
        lines.append("")
    roots = (ctx.get("diagnosis") or {}).get("root_causes") or []
    if roots:
        lines.append("## 根因（按首次出现排序）")
        lines.append("")
        lines.append("| # | 类别 | 位置 | 根因 | 级联错误 |")
        lines.append("|---|---|---|---|---|")
        for i, r in enumerate(roots, 1):
            lines.append("| %d | `%s` | `%s:%s` | %s | %d |" % (
                i, r.get("category"), os.path.basename(r.get("file") or "?"),
                r.get("line") or 0, textutil.clip(r.get("why") or r.get("message"), 90),
                len(r.get("cascade") or [])))
        lines.append("")
    checks = ctx.get("checks") or []
    if checks:
        lines.append("## 机器检查")
        lines.append("")
        lines.append("| id | 检查 | 结果 | 说明 |")
        lines.append("|---|---|---|---|")
        for c in checks:
            lines.append("| %s | %s | %s | %s |" % (
                c.get("id"), c.get("name"),
                {"pass": "✅ pass", "fail": "❌ fail", "warn": "⚠️ warn",
                 "skip": "— skip"}.get(c.get("status"), c.get("status")),
                textutil.clip(c.get("detail"), 100)))
        lines.append("")
    fixes = ctx.get("fixes") or []
    if fixes:
        lines.append("## 改动记录")
        lines.append("")
        lines.append("| # | 动作 | 位置 | 置信度 | 说明 |")
        lines.append("|---|---|---|---|---|")
        for i, f in enumerate(fixes, 1):
            lines.append("| %d | %s | `%s:%s` | %s | %s |" % (
                i, f.get("action"), os.path.basename(f.get("file") or "?"),
                f.get("line") or 0, f.get("confidence"),
                textutil.clip(f.get("reason"), 90)))
        lines.append("")
    gaps = ctx.get("gaps") or []
    if gaps:
        lines.append("## 材料缺口与待确认")
        lines.append("")
        for g in gaps:
            lines.append("* **%s** — %s（%s）" % (g.get("what"), g.get("why"), g.get("where")))
        lines.append("")
    lines.append("## 复现")
    lines.append("")
    rep = ctx.get("reproduce") or {}
    lines.append("```")
    lines.append(rep.get("command") or "(no engine)")
    lines.append("```")
    lines.append("")
    lines.append("环境：%s" % (rep.get("env_summary") or "—"))
    lines.append("")
    lines.append("> 本报告由 `latexforge` 自动生成；`checks.csv` 与 `errors.csv` 是机器可读的证据。")
    return "\n".join(lines) + "\n"

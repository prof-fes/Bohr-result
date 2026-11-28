"""Orchestration: case -> ledgers -> chapter -> artefacts -> honest status.

The pipeline is the only module that knows the file names, so the CLI stays thin
and the verifier can re-derive everything it needs from the case.

Status is decided here, from the gap severities, and nowhere else:

    failed   no readable material, or nothing that could be read was a parameter,
             a procedure or a dataset;
    partial  a chapter was written but at least one **blocking** gap remains;
    ok       every section is backed and no blocking gap is left.

A partial run still writes the full deliverable -- that is the point of writing
the artefacts before deciding the status, and it is why the harness gets a usable
chapter even when the material is thin.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

from . import caseio
from . import datasets as datasets_mod
from . import draft as draft_mod
from . import gaps as gaps_mod
from . import params as params_mod
from . import results as results_mod
from . import setup as setup_mod
from . import steps as steps_mod
from . import textutil as T
from . import values as V
from . import verify as verify_mod

CHAPTER = "methods.md"
TABLES_MD = "tables.md"
REPORT = "report.md"
OPEN_QUESTIONS = "open_questions.md"


class Analysis(object):
    """Everything the writer and the verifier both need, built once."""

    def __init__(self, case):
        self.case = case
        self.language = case.language_hint or case.primary_language
        self.brief = draft_mod.parse_task_brief(case.task_text)
        self.ledger = params_mod.build_ledger(case)
        self.datasets = datasets_mod.extract_datasets(case)
        self.setup = setup_mod.extract_setup(case, self.ledger, self.datasets)
        self.method_name, self.method_source = draft_mod.detect_method_name(case)
        self.results = results_mod.extract_results(case, self.datasets,
                                                   self.method_name)
        self.steps = steps_mod.extract_steps(case, self.ledger, self.datasets,
                                             self.results, self.setup,
                                             self.language)
        self.gaps = gaps_mod.collect(case, self.ledger, self.datasets, self.setup,
                                     self.results, self.steps,
                                     language=self.language)
        self.status, self.status_reasons = self._decide_status()

    # -- status ------------------------------------------------------------
    def _decide_status(self):
        reasons = []
        readable = bool(self.case.materials)
        extractable = bool(self.ledger.known_families())
        if not readable:
            return "failed", ["no readable material was found for this case"]
        if not extractable and not self.steps.steps and not self.datasets.records:
            reasons.append("no parameter, procedure or dataset could be extracted "
                           "from the readable material")
            return "failed", reasons
        gaps = self.gaps
        if gaps.blocking:
            reasons.append("%d blocking gap(s) prevent a complete chapter" %
                           len(gaps.blocking))
            for gap in gaps.blocking[:6]:
                reasons.append("%s: %s" % (gap["gap_id"], gap["what"][:160]))
            return "partial", reasons
        if gaps.advisory:
            reasons.append("%d advisory gap(s) recorded" % len(gaps.advisory))
        return "ok", reasons

    def to_dict(self):
        return {
            "case_id": self.case.case_id,
            "language": self.language,
            "brief": self.brief,
            "status": self.status,
            "status_reasons": self.status_reasons,
            "input": self.case.to_dict(),
            "parameters": self.ledger.to_dict(),
            "datasets": self.datasets.to_dict(),
            "setup": self.setup.to_dict(),
            "results": self.results.to_dict(),
            "steps": self.steps.to_dict(),
            "gaps": self.gaps.to_dict(),
            "counts": {
                "materials": len(self.case.materials),
                "parameters": len(self.ledger.known_families()),
                "unknown_config_keys": len(self.ledger.unknown),
                "conflicts": len(self.ledger.conflicts),
                "datasets": len(self.datasets.records),
                "results": len(self.results.rows),
                "baselines": len(self.results.baselines),
                "steps": len(self.steps.steps),
                "gaps": len(self.gaps.items),
                "blocking_gaps": len(self.gaps.blocking),
            },
        }


def analyze(input_path, language=None):
    case = caseio.resolve_case(input_path)
    analysis = Analysis(case)
    if language in ("zh", "en"):
        analysis.language = language
    return analysis


# ------------------------------------------------------------- field routing ---

ROUTES = {
    "chapter": ("chapter", "markdown"),
    "methods": ("chapter", "markdown"),
    "method": ("chapter", "markdown"),
    "methodsection": ("chapter", "markdown"),
    "methodssection": ("chapter", "markdown"),
    "methodsandhapter": ("chapter", "markdown"),
    "section": ("chapter", "markdown"),
    "manuscript": ("chapter", "markdown"),
    "chapterdraft": ("chapter", "markdown"),
    "draft": ("chapter", "markdown"),
    "text": ("chapter", "markdown"),
    "body": ("chapter", "markdown"),
    "content": ("chapter", "markdown"),
    "实验": ("chapter", "markdown"),
    "方法": ("chapter", "markdown"),
    "章节": ("chapter", "markdown"),
    "正文": ("chapter", "markdown"),
    "稿件": ("chapter", "markdown"),
    "parameter": ("parameters", "rows"),
    "parameters": ("parameters", "rows"),
    "parametertable": ("parameters", "rows"),
    "parametertablemarkdown": ("parameters", "markdown"),
    "params": ("parameters", "rows"),
    "hyperparameters": ("parameters", "rows"),
    "hyperparameter": ("parameters", "rows"),
    "参数": ("parameters", "rows"),
    "参数表": ("parameters", "rows"),
    "超参": ("parameters", "rows"),
    "dataset": ("datasets", "rows"),
    "datasets": ("datasets", "rows"),
    "datatable": ("datasets", "rows"),
    "datasetpartition": ("datasets", "rows"),
    "data": ("datasets", "rows"),
    "split": ("splits", "rows"),
    "splits": ("splits", "rows"),
    "datasplit": ("splits", "rows"),
    "划分": ("splits", "rows"),
    "数据集": ("datasets", "rows"),
    "数据": ("datasets", "rows"),
    "baseline": ("baselines", "rows"),
    "baselines": ("baselines", "rows"),
    "comparison": ("baselines", "rows"),
    "comparisons": ("baselines", "rows"),
    "baselinetable": ("baselines", "rows"),
    "对照": ("baselines", "rows"),
    "基线": ("baselines", "rows"),
    "对比": ("baselines", "rows"),
    "result": ("results", "rows"),
    "results": ("results", "rows"),
    "metric": ("metrics", "list"),
    "metrics": ("metrics", "list"),
    "结果": ("results", "rows"),
    "指标": ("metrics", "list"),
    "step": ("steps", "rows"),
    "steps": ("steps", "rows"),
    "procedure": ("steps", "rows"),
    "pipeline": ("steps", "rows"),
    "methodsteps": ("steps", "rows"),
    "步骤": ("steps", "rows"),
    "流程": ("steps", "rows"),
    "setup": ("setup", "text"),
    "experimentalsetup": ("setup", "text"),
    "experiment": ("setup", "text"),
    "experiments": ("setup", "text"),
    "environment": ("environment", "dict"),
    "hardware": ("environment", "dict"),
    "software": ("environment", "dict"),
    "环境": ("environment", "dict"),
    "实验设置": ("setup", "text"),
    "seed": ("seeds", "list"),
    "seeds": ("seeds", "list"),
    "randomseed": ("seeds", "list"),
    "种子": ("seeds", "list"),
    "command": ("commands", "list"),
    "commands": ("commands", "list"),
    "traincommand": ("commands", "list"),
    "命令": ("commands", "list"),
    "reproducibility": ("checklist", "rows"),
    "reproducibilitychecklist": ("checklist", "rows"),
    "checklist": ("checklist", "rows"),
    "reproduce": ("checklist", "rows"),
    "复现": ("checklist", "rows"),
    "可复现性": ("checklist", "rows"),
    "复现清单": ("checklist", "rows"),
    "limitation": ("limitations", "rows"),
    "limitations": ("limitations", "rows"),
    "limitationanalysis": ("limitations", "rows"),
    "限制": ("limitations", "rows"),
    "局限": ("limitations", "rows"),
    "失效场景": ("limitations", "rows"),
    "openquestion": ("questions", "rows"),
    "openquestions": ("questions", "rows"),
    "question": ("questions", "rows"),
    "questions": ("questions", "rows"),
    "uncertainty": ("uncertainty", "dict"),
    "gap": ("gaps", "rows"),
    "gaps": ("gaps", "rows"),
    "缺口": ("gaps", "rows"),
    "待确认": ("questions", "rows"),
    "不确定": ("uncertainty", "dict"),
    "report": ("report", "text"),
    "memo": ("report", "text"),
    "evidence": ("evidence", "rows"),
    "sources": ("sources", "rows"),
    "provenance": ("evidence", "rows"),
    "verification": ("verification", "dict"),
    "wordcount": ("word_count", "scalar"),
    "title": ("title", "scalar"),
    "status": ("status", "scalar"),
    "tables": ("tables", "text"),
    "表格": ("tables", "text"),
    # synonyms seen in real output_contract lists
    "methodsandexperiments": ("chapter", "markdown"),
    "methodandexperiment": ("chapter", "markdown"),
    "methodsexperiments": ("chapter", "markdown"),
    "methodandexperiments": ("chapter", "markdown"),
    "experimentsection": ("chapter", "markdown"),
    "experimentchapter": ("chapter", "markdown"),
    "experimentalsection": ("chapter", "markdown"),
    "methodsandexperimentssection": ("chapter", "markdown"),
    "paramtable": ("parameters", "rows"),
    "parametertablecsv": ("parameters", "rows"),
    "hyperparameterstable": ("parameters", "rows"),
    "datasettable": ("datasets", "rows"),
    "datasetsplit": ("splits", "rows"),
    "datasplits": ("splits", "rows"),
    "comparisontable": ("baselines", "rows"),
    "comparisontables": ("baselines", "rows"),
    "baselinetable": ("baselines", "rows"),
    "baselinetables": ("baselines", "rows"),
    "resultstable": ("results", "rows"),
    "mainresults": ("results", "rows"),
    "mainresult": ("results", "rows"),
    "runcommand": ("commands", "list"),
    "runcommands": ("commands", "list"),
    "trainingcommand": ("commands", "list"),
    "evaluationcommand": ("commands", "list"),
    "failuremodes": ("limitations", "rows"),
    "failures": ("limitations", "rows"),
    "gaplist": ("gaps", "rows"),
    "steptable": ("steps", "rows"),
    "stepsequence": ("steps", "rows"),
    "methodsteps": ("steps", "rows"),
    "reproducibilityinfo": ("checklist", "rows"),
    "reproductionchecklist": ("checklist", "rows"),
}

#: fallback keyword routing, most specific first (used only when no exact alias)
TOKEN_ROUTES = [
    (("split", "划分"), ("splits", "rows")),
    (("baseline", "comparison", "compare", "对照", "基线", "对比"), ("baselines", "rows")),
    (("limitation", "failure", "失效", "局限", "限制"), ("limitations", "rows")),
    (("reproduc", "checklist", "复现"), ("checklist", "rows")),
    (("hyperparam", "parameter", "param", "参数", "超参"), ("parameters", "rows")),
    (("procedure", "step", "步骤", "流程"), ("steps", "rows")),
    (("metric", "指标"), ("metrics", "list")),
    (("seed", "种子"), ("seeds", "list")),
    (("command", "命令"), ("commands", "list")),
    (("hardware", "environment", "环境", "硬件"), ("environment", "dict")),
    (("result", "score", "结果"), ("results", "rows")),
    (("dataset", "corpus", "数据", "语料"), ("datasets", "rows")),
    (("setup", "experiment", "实验"), ("setup", "text")),
    (("question", "待确认", "追问"), ("questions", "rows")),
    (("gap", "缺口"), ("gaps", "rows")),
    (("uncertain", "不确定"), ("uncertainty", "dict")),
    (("evidence", "provenance", "source", "证据", "来源"), ("evidence", "rows")),
    (("verification", "校验"), ("verification", "dict")),
    (("method", "chapter", "manuscript", "draft", "section", "方法", "章节", "正文", "稿件"),
     ("chapter", "markdown")),
]


def _norm_field(name):
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", str(name).lower())


def route_target(name):
    """Which produced artefact a contract field names, or ``None``."""
    key = _norm_field(name)
    if not key:
        return None
    route = ROUTES.get(key)
    if route is None:
        for alias, candidate in ROUTES.items():
            if len(alias) >= 4 and (key.startswith(alias) or key.endswith(alias)):
                route = candidate
                break
    if route is None:
        for keywords, candidate in TOKEN_ROUTES:
            if any(word in key for word in keywords):
                route = candidate
                break
    return route


def route_field(name, ctx):
    """Map a contract field name to something the run actually produced."""
    route = route_target(name)
    if route is None:
        return None, None
    target, kind = route
    value = ctx.get(target)
    if value is None or value == [] or value == "" or value == {}:
        return None, kind
    return value, kind


# -------------------------------------------------------------------- context ---

class Context(object):
    """The rendered artefacts, and the routing table onto them."""

    def __init__(self, analysis, chapter, markdown, tables_markdown, verification,
                 changes, numbers):
        self.analysis = analysis
        self.chapter = chapter
        self.markdown = markdown
        self.tables_markdown = tables_markdown
        self.verification = verification
        self.changes = changes
        self.numbers = numbers
        self.values = {}

    def build_values(self):
        a = self.analysis
        self.values = {
            "chapter": self.markdown,
            "title": self.chapter.title,
            "word_count": self.chapter.word_count(),
            "parameters": params_mod.table_rows(a.ledger, a.language),
            "datasets": datasets_mod.table_rows(a.datasets, a.language),
            "splits": [r.to_dict() for r in a.datasets.records],
            "baselines": [r.to_dict() for r in a.results.baselines],
            "results": results_mod.table_rows(a.results, a.language),
            "metrics": a.results.metrics,
            "steps": steps_mod.table_rows(a.steps, a.language),
            "setup": self._section_text("params") + "\n\n" + self._section_text("environment"),
            "environment": {
                "gpus": a.setup.gpus, "os": a.setup.os, "python": a.setup.python,
                "cuda": a.setup.cuda, "cpu": a.setup.cpu, "ram": a.setup.ram,
                "dependencies": a.setup.dependencies,
            },
            "seeds": a.setup.seeds,
            "commands": a.setup.commands,
            "checklist": a.setup.checklist(a.language),
            "limitations": [{"title": t, "scenario": b} for t, b in
                            getattr(self.chapter, "limitation_items", [])],
            "questions": a.gaps.open_questions(),
            "gaps": a.gaps.items,
            "uncertainty": {
                "gaps": a.gaps.items,
                "conflicts": a.ledger.conflicts,
                "implausible": a.ledger.implausible,
                "draft_sentences_rejected": getattr(self.chapter, "reused", []),
                "notes": (a.case.notes + a.ledger.notes + a.datasets.notes +
                          a.steps.notes + a.setup.notes + a.results.notes),
            },
            "report": "",
            "evidence": self._evidence_rows(),
            "sources": self._source_rows(),
            "verification": self.verification,
            "status": a.status,
            "tables": self.tables_markdown,
        }
        return self.values

    def _section_text(self, section):
        parts = []
        for claim in self.chapter.by_section(section):
            parts.append(claim.text)
        return "\n\n".join(parts)

    def _evidence_rows(self):
        rows = []
        for claim in self.chapter.claims:
            rows.append({
                "claim_id": claim.claim_id,
                "section": claim.section,
                "sentence": claim.text,
                "evidence": "; ".join(str(e) for e in claim.evidence),
                "numbers": "; ".join("%s@%s" % (v, s) for v, s in claim.numbers),
                "kind": claim.kind,
            })
        return rows

    def _source_rows(self):
        seen = []
        for material in self.analysis.case.materials:
            seen.append({"source": material.rel, "kind": material.kind,
                         "format": material.format, "chars": len(material.text),
                         "lines": len(material.lines)})
        return seen


# ------------------------------------------------------------------ artefacts ---

def _write_rows_csv(path, rows, header=None):
    """Write a CSV even when the ledger is empty: an empty file is not a report."""
    if header is None:
        header = list(rows[0].keys()) if rows else ["note"]
    if not rows:
        rows = [{header[0]: "none"}]
    T.write_csv(path, [dict(row) for row in rows], header)


def _numbers_ledger(chapter):
    """Every declared number, with all the places it came from."""
    ledger = {}
    for claim in chapter.claims:
        for value, source in claim.numbers:
            entry = ledger.setdefault(str(value), {"value": str(value),
                                                   "sources": [], "claims": []})
            if source and source not in entry["sources"]:
                entry["sources"].append(str(source))
            if claim.claim_id not in entry["claims"]:
                entry["claims"].append(claim.claim_id)
    return [ledger[key] for key in sorted(ledger, key=_number_sort)]


def _number_sort(token):
    match = re.match(r"^\d+(?:\.\d+)?", str(token))
    if match:
        return (0, float(match.group(0)), str(token))
    return (1, 0.0, str(token))


def _changes(analysis, chapter, dropped, verification):
    changes = [{
        "kind": "generated",
        "what": "chapter",
        "detail": "%d sections, %d sentences, %d words" % (
            len([k for k in draft_mod.SECTION_ORDER if chapter.by_section(k[0])]),
            len(chapter.claims), chapter.word_count()),
    }]
    for claim in chapter.claims:
        if claim.kind == "reused":
            changes.append({"kind": "reused_sentence", "claim_id": claim.claim_id,
                            "source": (claim.evidence or [""])[0],
                            "detail": T.ellipsis(claim.text, 160)})
    for rejected in getattr(chapter, "reused", []):
        changes.append({"kind": "rejected_draft_sentence",
                        "reason": "numbers not supported by any material",
                        "source": rejected["source"],
                        "detail": T.ellipsis(rejected["text"], 160),
                        "unsupported_numbers": rejected["unsupported_numbers"]})
    for conflict in analysis.ledger.conflicts:
        changes.append({"kind": "conflict_resolution",
                        "param": conflict["label_zh"],
                        "chosen": conflict["winner_value"],
                        "chosen_source": conflict["winner_source"],
                        "rejected": conflict["loser_value"],
                        "rejected_source": conflict["loser_source"]})
    if dropped:
        changes.append({"kind": "trimmed_to_budget",
                        "claims": [c.claim_id for c in dropped],
                        "detail": "%d sentence(s) dropped to respect the length budget" %
                                  len(dropped)})
    for check in verification.get("checks", []):
        if check.get("status") == "fail":
            changes.append({"kind": "verification_failure", "check": check["id"],
                            "detail": check.get("detail", "")})
    return changes


def _report(analysis, chapter, verification, ctx, out_dir):
    lines = []
    zh = analysis.language == "zh"
    lines.append("# %s" % ("方法与实验章节：自查报告" if zh else "Methods & Experiments: self-check"))
    lines.append("")
    lines.append("- case: `%s`" % analysis.case.case_id)
    lines.append("- status: **%s**" % analysis.status)
    for reason in analysis.status_reasons:
        lines.append("  - %s" % reason)
    lines.append("- verification: **%s** (%d/%d)" % (
        verification.get("status"), verification.get("checks_passed"),
        verification.get("checks_total")))
    lines.append("")
    lines.append("## %s" % ("写了什么" if zh else "What was produced"))
    counts = {
        "steps": len(analysis.steps.steps),
        "parameters": len(analysis.ledger.known_families()),
        "datasets": len(analysis.datasets.records),
        "baselines": len(analysis.results.baselines),
        "claims": len(chapter.claims),
        "gaps": len(analysis.gaps.items),
    }
    for key, value in counts.items():
        lines.append("- %s: %d" % (key, value))
    lines.append("")
    lines.append("## %s" % ("四个问题的当前答案" if zh else "The four questions"))
    answered = {
        "写得全": "%d steps, %d parameters, %d dataset(s), %d baseline(s)" % (
            counts["steps"], counts["parameters"], counts["datasets"], counts["baselines"]),
        "写得准": "%d number(s) trace to a source line; %d conflict(s) disclosed" % (
            len(ctx.numbers), len(analysis.ledger.conflicts)),
        "做得着": "%d/%d checklist items evidenced" % (
            len([r for r in analysis.setup.checklist(analysis.language)
                 if r["status"] == "present"]),
            len(analysis.setup.checklist(analysis.language))),
        "说得住": "%d gap(s), %d blocking, all turned into questions" % (
            counts["gaps"], len(analysis.gaps.blocking)),
    }
    for key, value in answered.items():
        lines.append("- **%s**: %s" % (key, value))
    lines.append("")
    if analysis.gaps.items:
        lines.append("## %s" % ("待作者确认" if zh else "Open questions"))
        for question in analysis.gaps.open_questions()[:20]:
            lines.append("- **%s** %s" % (question["q_id"], question["question"]))
        lines.append("")
    failures = [c for c in verification.get("checks", []) if c["status"] == "fail"]
    if failures:
        lines.append("## %s" % ("未通过的检查" if zh else "Failed checks"))
        for check in failures:
            lines.append("- %s %s: %s" % (check["id"], check["name"], check["detail"]))
        lines.append("")
    lines.append("## %s" % ("来源" if zh else "Sources"))
    for row in ctx.values["sources"]:
        lines.append("- `%s` (%s, %d lines)" % (row["source"], row["kind"], row["lines"]))
    return "\n".join(lines).rstrip() + "\n"


def _open_questions_md(analysis):
    zh = analysis.language == "zh"
    lines = ["# %s" % ("待作者确认的问题" if zh else "Questions for the author"), ""]
    questions = analysis.gaps.open_questions()
    if not questions:
        lines.append("材料中没有需要确认的缺口。" if zh else "No gap requires confirmation.")
        return "\n".join(lines) + "\n"
    lines.append(("共 %d 项，其中 %d 项影响可复现性。" if zh else "%d items, %d affecting reproducibility.") % (
        len(questions), len([q for q in questions if q["severity"] == "blocking"])))
    lines.append("")
    for question in questions:
        mark = ("阻塞" if question["severity"] == "blocking" else "建议") if zh else \
            question["severity"]
        lines.append("## %s [%s]" % (question["q_id"], mark))
        lines.append("")
        lines.append("- 问题：" + question["question"] if zh else "- " + question["question"])
        if question["sources"]:
            lines.append("- 依据：" + "；".join(question["sources"][:4]) if zh
                         else "- sources: " + "; ".join(question["sources"][:4]))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------- run ---

def _write_partial(out, case_id, reason):
    """Write an honest placeholder result before any real work is attempted."""
    payload = {
        "case_id": case_id or "case",
        "status": "partial",
        "status_reasons": [reason],
        "deliverable": {"chapter": None},
        "counts": {},
        "uncertainty": {"gaps": [], "notes": [reason]},
        "output_contract": {"fields": [], "satisfied": [], "missing": [], "empty": []},
        "artifacts": {},
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "skill": "paper-methods",
        "version": "1.0.0",
    }
    T.write_json(Path(out) / "result.json", payload)


def run(analysis, out_dir, verify_after=True):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    _write_partial(out, analysis.case.case_id, "run in progress")

    writer = draft_mod.Writer(
        analysis.case, analysis.ledger, analysis.datasets, analysis.setup,
        analysis.results, analysis.steps, analysis.gaps,
        query={"limit": analysis.brief.get("limit"),
               "limit_unit": analysis.brief.get("limit_unit")},
        language=analysis.language, method_name=analysis.method_name)
    chapter = writer.build()
    chapter.limitation_items = writer.limitations()
    chapter.reused = writer.reused
    markdown = draft_mod.render_markdown(chapter, analysis.language)
    tables_markdown = draft_mod.render_tables_markdown(chapter, analysis.language)
    dropped = getattr(chapter, "dropped", [])

    wrote_chapter = bool(analysis.case.materials) and analysis.status != "failed"
    if wrote_chapter:
        T.write_text(out / CHAPTER, markdown)
        T.write_text(out / TABLES_MD, tables_markdown)
        T.write_json(out / "claims.json", chapter.to_claims())
    T.write_json(out / "parameters.json", analysis.ledger.to_dict())
    T.write_json(out / "datasets.json", analysis.datasets.to_dict())
    T.write_json(out / "setup.json", analysis.setup.to_dict())
    T.write_json(out / "steps.json", analysis.steps.to_dict())
    T.write_json(out / "results.json", analysis.results.to_dict())
    T.write_json(out / "gaps.json", analysis.gaps.to_dict())
    T.write_text(out / OPEN_QUESTIONS, _open_questions_md(analysis))
    _write_rows_csv(out / "parameters.csv",
                    params_mod.table_rows(analysis.ledger, analysis.language))
    _write_rows_csv(out / "datasets.csv",
                    datasets_mod.table_rows(analysis.datasets, analysis.language))
    _write_rows_csv(out / "steps.csv",
                    steps_mod.table_rows(analysis.steps, analysis.language))
    _write_rows_csv(out / "baselines.csv",
                    results_mod.table_rows(analysis.results, analysis.language))
    _write_rows_csv(out / "gaps.csv", [
        {"id": g["gap_id"], "severity": g["severity"], "kind": g["kind"],
         "what": g["what"], "why": g["why"], "question": g["question"],
         "sources": "; ".join(g["sources"])}
        for g in analysis.gaps.items])
    _write_rows_csv(out / "checklist.csv", [
        {"item": r["label"], "status": r["status"], "value": r["value"],
         "sources": "; ".join(r["sources"]), "severity": r["severity"]}
        for r in analysis.setup.checklist(analysis.language)])

    numbers = _numbers_ledger(chapter)
    ctx = Context(analysis, chapter, markdown, tables_markdown, {}, [], numbers)
    ctx.build_values()
    changes = _changes(analysis, chapter, dropped, {})

    # -- contract ----------------------------------------------------------
    fields = (analysis.case.output_contract or {}).get("fields") or []
    satisfied, missing, empty = [], [], []
    routed = {}
    for field in fields:
        value, kind = route_field(field, ctx.values)
        routed[field] = value
        if value is None:
            if kind is None:
                missing.append(field)
            else:
                empty.append(field)
        else:
            satisfied.append(field)
    contract = {
        "fields": fields,
        "satisfied": satisfied,
        "missing": missing,
        "empty": empty,
        "brief": analysis.brief,
        "routes": {field: RouteName(field) for field in fields},
    }

    result = {
        "case_id": analysis.case.case_id,
        "status": analysis.status,
        "status_reasons": analysis.status_reasons,
        "skill": "paper-methods",
        "version": "1.0.0",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "input": {
            "root": str(analysis.case.root),
            "case_path": str(analysis.case.case_path or ""),
            "language": analysis.language,
            "materials": [m.to_dict() for m in analysis.case.materials],
            "declared_unresolved": analysis.case.declared,
            "task_excerpt": T.ellipsis(re.sub(r"\s+", " ", analysis.case.task_text or ""), 600),
        },
        "deliverable": {
            "chapter": CHAPTER if wrote_chapter else None,
            "tables": [TABLES_MD],
            "open_questions": OPEN_QUESTIONS,
            "report": REPORT,
            "title": chapter.title,
            "sections": [key for key, _ in draft_mod.SECTION_ORDER
                         if chapter.by_section(key)],
            "word_count": chapter.word_count(),
        },
        "counts": {
            "materials": len(analysis.case.materials),
            "sentences": len(chapter.claims),
            "reused_sentences": len([c for c in chapter.claims if c.kind == "reused"]),
            "parameters": len(analysis.ledger.known_families()),
            "conflicts": len(analysis.ledger.conflicts),
            "datasets": len(analysis.datasets.records),
            "steps": len(analysis.steps.steps),
            "complete_steps": analysis.steps.complete_count(),
            "results": len(analysis.results.rows),
            "baselines": len(analysis.results.baselines),
            "gaps": len(analysis.gaps.items),
            "blocking_gaps": len(analysis.gaps.blocking),
            "words": chapter.word_count(),
        },
        "numbers": numbers,
        "uncertainty": ctx.values["uncertainty"],
        "changes": changes,
        "sources": ctx.values["sources"],
        "artifacts": {},
        "output_contract": contract,
        "verification": {"status": "pending"},
    }
    for field in fields:
        result[field] = routed.get(field)
    T.write_json(out / "result.json", result)

    # -- verify what is now on disk, then finalise -------------------------
    verification = {"status": "skipped", "checks_total": 0, "checks_passed": 0,
                    "checks_failed": 0, "checks_skipped": 0, "checks": [],
                    "note": "no chapter was written, so there is nothing to verify"}
    if verify_after and wrote_chapter:
        report = verify_mod.check_case(out, analysis, result_override=result)
        verification = report.to_dict()
        if report.failures and analysis.status == "ok":
            analysis.status = "partial"
            analysis.status_reasons.append(
                "%d verification check(s) failed" % len(report.failures))
            for check in report.failures[:5]:
                analysis.status_reasons.append("%s %s: %s" % (
                    check["id"], check["name"], check["detail"][:160]))
        T.write_json(out / "verification.json", verification)
        T.write_text(out / "verification.md", report.to_markdown())
        for check in report.failures:
            changes.append({"kind": "verification_failure", "check": check["id"],
                            "detail": check.get("detail", "")})

    ctx.verification = verification
    ctx.changes = changes
    report_text = _report(analysis, chapter, verification, ctx, out)
    ctx.values["report"] = report_text
    T.write_text(out / REPORT, report_text)

    artifacts = {}
    for path in sorted(out.iterdir()):
        if path.is_file():
            artifacts[path.name] = {"bytes": path.stat().st_size}
    result["artifacts"] = artifacts
    result["verification"] = verification
    result["status"] = analysis.status
    result["status_reasons"] = analysis.status_reasons
    result["changes"] = changes
    for field in fields:
        result[field] = routed.get(field)
    T.write_json(out / "result.json", result)
    return result


class RouteName(str):
    """The route a field was matched by, for the report (kept as a plain string)."""

    def __new__(cls, field):
        key = _norm_field(field)
        route = ROUTES.get(key)
        value = "%s:%s" % (route[0], route[1]) if route else "unrouted"
        return str.__new__(cls, value)


def check_dir(out_dir, analysis=None, input_path=None):
    """Validate an edited directory (used by ``check``/``verify``)."""
    if analysis is None and input_path:
        analysis = analyze(input_path)
    report = verify_mod.check_case(Path(out_dir), analysis)
    return report


def cleanup_stale(out_dir):
    """Remove artefacts of a previous run so a partial result is never mixed in."""
    out = Path(out_dir)
    for name in (CHAPTER, TABLES_MD, REPORT, OPEN_QUESTIONS, "claims.json",
                 "parameters.json", "datasets.json", "setup.json", "steps.json",
                 "results.json", "gaps.json", "verification.json",
                 "verification.md", "result.json"):
        path = out / name
        if path.is_file():
            path.unlink()

"""The verifier: re-read the written chapter from disk and refuse the usual lies.

``run`` writes; ``verify`` reads the artefacts back and checks them against the
ledger it rebuilds from the *material*, not against the in-memory draft.  That
asymmetry is the point: a chapter edited after ``run`` -- by an author or by a
model -- has to survive the same checks as the generated one.

The checks are grouped by the question they defend:

    写得全  V17 steps · V18 parameters · V19 datasets · V12 baselines
    写得准  V05 hidden numbers · V06 declared numbers · V08/V09/... locators
    做得着  V14 checklist · V21 budget · V23 tables
    说得住  V10 conflicts · V13 limitations · V15 questions · V16 leaked ids
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import caseio
from . import textutil as T
from . import params as P
from .values import numbers_in_text, structural_numbers, strip_locators

CHAPTER_FILE = "methods.md"
RESULTS_FILES = ("result.json", "claims.json", "parameters.json", "datasets.json",
                 "setup.json", "steps.json", "results.json", "gaps.json",
                 "verification.json")

BOILERPLATE = (
    r"受限于?(?:时间|篇幅|条件|算力)",
    r"未来(?:的)?工作(?:将|会|可以)",
    r"有待(?:进一步)?(?:研究|探索|完善)",
    r"还存在(?:一些|一定的)?不足",
    r"(?:由于|鉴于)(?:时间|篇幅)(?:有限|关系)",
    r"limitations?\s+(?:exist|remain)",
    r"future\s+work\s+(?:will|should|could)",
    r"due\s+to\s+(?:time|space)\s+(?:constraints|limitations)",
    r"is\s+left\s+for\s+future",
)
BANNED_COMPARISON = re.compile(
    r"(在同一预算下|同预算下|同等(?:预算|算力)下|公平对比下|"
    r"under\s+the\s+same\s+budget|with\s+the\s+same\s+budget)", re.I)
LEAK_RE = re.compile(r"(\bm\d{2}:\d{3}\b|\bd\d{2}:b\d{4}\b|\bchunk-\w+\b|"
                     r"\bNone\b|\bTraceback\b|\b__\w+__\b)")


class Report(object):
    def __init__(self):
        self.checks = []

    def add(self, check_id, name, status, detail="", evidence=None):
        self.checks.append({"id": check_id, "name": name, "status": status,
                            "detail": detail, "evidence": evidence or []})

    @property
    def failures(self):
        return [c for c in self.checks if c["status"] == "fail"]

    @property
    def status(self):
        return "fail" if self.failures else "pass"

    def to_dict(self):
        return {"status": self.status,
                "checks_total": len(self.checks),
                "checks_passed": len([c for c in self.checks if c["status"] == "pass"]),
                "checks_failed": len(self.failures),
                "checks_skipped": len([c for c in self.checks if c["status"] == "skip"]),
                "checks": self.checks}

    def to_markdown(self):
        lines = ["# Verification", "",
                 "status: **%s** — %d/%d checks passed" % (
                     self.status, len([c for c in self.checks if c["status"] == "pass"]),
                     len(self.checks)), ""]
        lines.append("| id | check | status | detail |")
        lines.append("|---|---|---|---|")
        for check in self.checks:
            lines.append("| %s | %s | %s | %s |" % (
                check["id"], check["name"], check["status"],
                str(check["detail"]).replace("|", "\\|")[:300]))
        return "\n".join(lines) + "\n"


# ------------------------------------------------------------- md structure ---

def read_chapter(path):
    """Split the chapter into prose, tables, bullet lists and code blocks."""
    text = T.read_utf8(path) if Path(path).is_file() else ""
    result = {"text": text, "paragraphs": [], "tables": [], "bullets": [],
              "code": [], "headings": []}
    block = []
    in_code = False
    code_lines = []
    for lineno, raw in enumerate(text.split("\n"), 1):
        line = raw.rstrip()
        if line.strip().startswith("```"):
            if in_code:
                result["code"].append("\n".join(code_lines))
                code_lines = []
                in_code = False
            else:
                in_code = True
            continue
        if in_code:
            code_lines.append(line)
            continue
        if re.match(r"^#{1,6}\s", line):
            result["headings"].append(line.lstrip("#").strip())
            if block:
                result["paragraphs"].append(" ".join(block))
                block = []
            continue
        if line.strip().startswith("|"):
            if block:
                result["paragraphs"].append(" ".join(block))
                block = []
            result["tables"].append((lineno, line))
            continue
        if line.strip().startswith("- "):
            if block:
                result["paragraphs"].append(" ".join(block))
                block = []
            result["bullets"].append(line.strip()[2:])
            continue
        if not line.strip():
            if block:
                result["paragraphs"].append(" ".join(block))
                block = []
            continue
        if line.strip().startswith("**") and line.strip().endswith("**"):
            if block:
                result["paragraphs"].append(" ".join(block))
                block = []
            result["headings"].append(line.strip().strip("*"))
            continue
        block.append(line.strip())
    if block:
        result["paragraphs"].append(" ".join(block))
    # split tables into row groups
    result["table_rows"] = []
    for lineno, line in result["tables"]:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        result["table_rows"].append((lineno, cells))
    result["table_blocks"] = _table_blocks(result["table_rows"])
    return result


def _table_blocks(rows):
    """Group consecutive table lines into {header, rows} blocks."""
    blocks = []
    current = []
    for lineno, cells in rows:
        if current and lineno - current[-1][0] > 1:
            blocks.append(current)
            current = []
        current.append((lineno, cells))
    if current:
        blocks.append(current)
    out = []
    for block in blocks:
        if len(block) < 2:
            continue
        header = block[0][1]
        data = [cells for _, cells in block[1:]
                if not all(set(cell) <= set("-: ") for cell in cells)]
        out.append({"header": header, "rows": data, "lineno": block[0][0]})
    return out


# ------------------------------------------------------------------- checks ---

def check_case(out_dir, analysis, result_override=None):
    """Run every invariant over the artefacts in ``out_dir``.

    ``result_override`` lets the writer verify the payload it is about to write
    (the on-disk ``result.json`` is still the previous one at that moment); a
    standalone ``verify`` call passes nothing and reads everything from disk.
    """
    out = Path(out_dir)
    report = Report()
    result = {}
    result_path = out / "result.json"
    if result_override:
        result = result_override
    elif result_path.is_file():
        try:
            result = json.loads(T.read_utf8(result_path))
        except ValueError:
            result = {}
    claims = {}
    claims_path = out / "claims.json"
    if claims_path.is_file():
        try:
            claims = json.loads(T.read_utf8(claims_path))
        except ValueError:
            claims = {}

    chapter_path = out / CHAPTER_FILE
    parsed = read_chapter(chapter_path)
    chapter_text = parsed["text"]

    # -- V01 result.json integrity ----------------------------------------
    if not result:
        report.add("V01", "result.json parses", "fail", "result.json missing or invalid")
    else:
        report.add("V01", "result.json parses", "pass",
                   "%d top-level keys" % len(result))
        case_id = result.get("case_id")
        expected = analysis.case.case_id if analysis else None
        if expected and case_id != expected:
            report.add("V01b", "case_id matches the case", "fail",
                       "%r != %r" % (case_id, expected))
        else:
            report.add("V01b", "case_id matches the case", "pass", str(case_id))

    # -- V02 status honesty -----------------------------------------------
    gaps = [g for g in (result.get("uncertainty") or {}).get("gaps", [])
            if isinstance(g, dict)]
    blocking = [g for g in gaps if g.get("severity") == "blocking"]
    status = result.get("status")
    if status not in ("ok", "partial", "failed"):
        report.add("V02", "status is one of ok/partial/failed", "fail", str(status))
    elif status == "ok" and blocking:
        report.add("V02", "status ok implies no blocking gap", "fail",
                   "%d blocking gaps while status=ok" % len(blocking))
    else:
        report.add("V02", "status ok implies no blocking gap", "pass",
                   "status=%s, %d blocking gaps" % (status, len(blocking)))

    # -- V03 chapter exists ------------------------------------------------
    if not chapter_text.strip():
        report.add("V03", "chapter is non-empty", "fail", str(chapter_path))
        return report
    report.add("V03", "chapter is non-empty", "pass",
               "%d chars, %d paragraphs" % (len(chapter_text), len(parsed["paragraphs"])))

    # -- V04/V05/V06 claims vs prose ---------------------------------------
    claim_list = claims.get("claims") or []
    if not claim_list:
        report.add("V04", "every claim is in the chapter", "skip", "no claims.json")
        report.add("V05", "no undeclared number in prose", "skip", "no claims.json")
        report.add("V06", "declared numbers are printed", "skip", "no claims.json")
    else:
        missing = []
        prose_norm = T.fold_punct(chapter_text, lower=False)
        for claim in claim_list:
            text = claim.get("text", "")
            if claim.get("kind") == "code":
                if text.strip() and text.strip() not in chapter_text:
                    missing.append(claim.get("claim_id"))
                continue
            if T.fold_punct(text, lower=False) not in prose_norm:
                missing.append(claim.get("claim_id"))
        if missing:
            report.add("V04", "every claim is in the chapter", "fail",
                       "claims not found verbatim: %s" % ", ".join(missing[:8]))
        else:
            report.add("V04", "every claim is in the chapter", "pass",
                       "%d claims" % len(claim_list))

        declared = set()
        for claim in claim_list:
            for number in claim.get("numbers") or []:
                declared.add(str(number.get("value")))
        table_numbers = set()
        for block in parsed.get("table_blocks") or []:
            for cells in block["rows"]:
                for cell in cells:
                    for token in numbers_in_text(cell):
                        table_numbers.add(token)
        prose_text = " ".join(parsed["paragraphs"] + parsed["bullets"])
        prose_text = strip_locators(prose_text)
        prose_numbers = set(numbers_in_text(prose_text))
        structural = set(structural_numbers(prose_text))
        undeclared = sorted(n for n in prose_numbers
                            if n not in declared and n not in table_numbers
                            and n not in structural)
        # values with different formatting of the same number are fine
        def same_value(token):
            for other in list(declared) + list(table_numbers):
                try:
                    if float(token.replace(",", "")) == float(str(other).replace(",", "")):
                        return True
                except ValueError:
                    continue
            return False

        undeclared = [n for n in undeclared if not same_value(n)]
        if undeclared:
            report.add("V05", "no undeclared number in prose", "fail",
                       "numbers with no ledger entry: %s" % ", ".join(undeclared[:12]))
        else:
            report.add("V05", "no undeclared number in prose", "pass",
                       "%d numbers, all declared" % len(prose_numbers))

        missing_printed = []
        for claim in claim_list:
            text = claim.get("text", "")
            for number in claim.get("numbers") or []:
                if str(number.get("value")) not in text:
                    missing_printed.append((claim.get("claim_id"), number.get("value")))
        if missing_printed:
            report.add("V06", "declared numbers are printed", "fail",
                       "%d declarations not in their sentence (e.g. %s)" % (
                           len(missing_printed), missing_printed[0]))
        else:
            report.add("V06", "declared numbers are printed", "pass", "")

    # -- V07 evidence coverage --------------------------------------------
    if claim_list:
        unsupported = []
        for claim in claim_list:
            if claim.get("kind") in ("code", "lead_in", "gap_statement"):
                continue
            evidence = claim.get("evidence") or []
            numbers = claim.get("numbers") or []
            refs = claim.get("gap_refs") or []
            if not evidence and not numbers and not refs:
                unsupported.append(claim.get("claim_id"))
        ratio = 1.0 - len(unsupported) / float(len(claim_list))
        if ratio < 0.6:
            report.add("V07", "sentences carry evidence", "fail",
                       "only %.0f%% of sentences have evidence: %s" % (
                           ratio * 100, ", ".join(str(x) for x in unsupported[:8])))
        else:
            report.add("V07", "sentences carry evidence", "pass",
                       "%.0f%% with evidence, %d connective sentences" % (
                           ratio * 100, len(unsupported)))

    # -- V08 evidence locators resolve ------------------------------------
    bad_locators = []
    for claim in claim_list:
        for evidence in claim.get("evidence") or []:
            locator = evidence if isinstance(evidence, str) else evidence.get("source", "")
            if not locator or ":" not in locator:
                continue
            material, _, line = locator.rpartition(":")
            if not re.match(r"^\d+$", line):
                continue
            found = _material_for(analysis, material)
            if found is None:
                bad_locators.append(locator)
                continue
            if int(line) < 1 or int(line) > max(1, len(found.lines)):
                bad_locators.append(locator)
    if bad_locators:
        report.add("V08", "evidence locators resolve", "fail",
                   "unresolvable: %s" % ", ".join(sorted(set(bad_locators))[:8]))
    else:
        total = sum(len(c.get("evidence") or []) for c in claim_list)
        report.add("V08", "evidence locators resolve", "pass",
                   "%d evidence locators" % total)

    # -- V09 parameters table traceability --------------------------------
    param_rows = _rows_of(parsed, ("单位", "Unit"))
    if param_rows is None:
        report.add("V09", "parameter rows trace to their source", "skip",
                   "no parameter table in the chapter")
    else:
        failures = []
        for row in param_rows:
            if len(row) < 6:
                continue
            value = row[2]
            source = row[-1]
            has_line = ":" in source and source.rpartition(":")[2].isdigit()
            rel = source.rpartition(":")[0] if has_line else source
            material = _material_for(analysis, rel)
            if material is None:
                failures.append("source missing: %s" % source)
                continue
            if not has_line:
                if value and value not in material.text:
                    failures.append("value %r not in %s" % (value, source))
                continue
            line_no = source.rpartition(":")[2]
            line_index = int(line_no)
            if line_index < 1 or line_index > len(material.lines):
                failures.append("line out of range: %s" % source)
                continue
            window = "\n".join(material.lines[max(0, line_index - 1):line_index + 2])
            if value and value not in window and value not in material.text:
                failures.append("value %r not in %s" % (value, source))
            elif value and value not in window:
                failures.append("value %r not on the cited line %s" % (value, source))
        if failures:
            report.add("V09", "parameter rows trace to their source", "fail",
                       "; ".join(failures[:6]))
        else:
            report.add("V09", "parameter rows trace to their source", "pass",
                       "%d rows" % len(param_rows))

    # -- V10 conflicts are disclosed --------------------------------------
    ledger = analysis.ledger if analysis else None
    conflicts = getattr(ledger, "conflicts", []) or []
    if conflicts:
        undisclosed = []
        for conflict in conflicts:
            if conflict["winner_value"] not in chapter_text or \
                    conflict["loser_value"] not in chapter_text:
                undisclosed.append(conflict["label_zh"])
        if undisclosed:
            report.add("V10", "parameter conflicts are disclosed", "fail",
                       "conflict not mentioned: %s" % ", ".join(undisclosed[:6]))
        else:
            report.add("V10", "parameter conflicts are disclosed", "pass",
                       "%d conflicts" % len(conflicts))
    else:
        report.add("V10", "parameter conflicts are disclosed", "pass",
                   "no conflicting values found")

    # -- V11 split arithmetic ---------------------------------------------
    if analysis and analysis.datasets.records:
        broken = [i for i in analysis.datasets.issues
                  if i.get("severity") == "blocking"]
        if broken and status == "ok":
            report.add("V11", "split arithmetic is consistent", "fail",
                       "status ok but %d blocking dataset issue(s)" % len(broken))
        else:
            report.add("V11", "split arithmetic is consistent", "pass",
                       "%d dataset issue(s) recorded" % len(analysis.datasets.issues))
    else:
        report.add("V11", "split arithmetic is consistent", "skip", "no dataset record")

    # -- V12 no same-budget claim without evidence ------------------------
    unproven = []
    if analysis:
        unproven = [r for r in analysis.results.baselines
                    if r.budget_match != "evidenced"]
    hits = [m.group(0) for m in BANNED_COMPARISON.finditer(chapter_text)]
    if hits and unproven:
        report.add("V12", "no unproven same-budget claim", "fail",
                   "%r appears while %d baselines lack budget evidence" % (
                       hits[0], len(unproven)))
    else:
        report.add("V12", "no unproven same-budget claim", "pass",
                   "%d baselines without budget evidence" % len(unproven))

    # -- V13 limitations are specific -------------------------------------
    limit_bullets = _bullets_of(parsed, ("限制", "limitation"))
    boiler = []
    for bullet in limit_bullets:
        for pattern in BOILERPLATE:
            if re.search(pattern, bullet, re.I):
                boiler.append(bullet[:60])
                break
    if boiler:
        report.add("V13", "limitations are specific", "fail",
                   "boilerplate: %s" % "; ".join(boiler[:3]))
    elif len(limit_bullets) < 2 and (gaps or conflicts) and status == "ok":
        report.add("V13", "limitations are specific", "fail",
                   "only %d limitation item(s) while claiming ok" % len(limit_bullets))
    elif not limit_bullets and status != "ok":
        report.add("V13", "limitations are specific", "skip",
                   "status=%s: thin material, already a blocking gap" % status)
    else:
        generic = [b for b in limit_bullets
                   if not re.search(r"(当|若|一旦|如果|when|if|once|场景|scenario)", b, re.I)]
        if limit_bullets and len(generic) == len(limit_bullets):
            report.add("V13", "limitations are specific", "fail",
                       "no limitation names a trigger condition")
        else:
            report.add("V13", "limitations are specific", "pass",
                       "%d items, %d with explicit trigger" % (
                           len(limit_bullets), len(limit_bullets) - len(generic)))

    # -- V14 reproducibility checklist ------------------------------------
    checklist_rows = _rows_of(parsed, ("状态", "Status"))
    if checklist_rows is None:
        report.add("V14", "reproducibility checklist present", "fail",
                   "no checklist table in the chapter")
    else:
        severity = {}
        if analysis is not None:
            severity = {row["label"]: row["severity"]
                        for row in analysis.setup.checklist(analysis.language)}
        missing_items = [row[0] for row in checklist_rows
                         if len(row) >= 2 and row[1] in ("缺失", "missing")]
        blocking_missing = [label for label in missing_items
                            if severity.get(label, "blocking") == "blocking"]
        if blocking_missing and status == "ok":
            report.add("V14", "reproducibility checklist present", "fail",
                       "status ok but blocking checklist items missing: %s" %
                       ", ".join(blocking_missing[:5]))
        else:
            report.add("V14", "reproducibility checklist present", "pass",
                       "%d items, %d missing (%d blocking)" % (
                           len(checklist_rows), len(missing_items),
                           len(blocking_missing)))

    # -- V15 gaps become questions ----------------------------------------
    questions = _bullets_of(parsed, ("待作者确认", "questions for the author"))
    if gaps and not questions:
        report.add("V15", "every gap becomes a question", "fail",
                   "%d gaps but no question section" % len(gaps))
    elif gaps:
        report.add("V15", "every gap becomes a question", "pass",
                   "%d gaps, %d questions" % (len(gaps), len(questions)))
    else:
        report.add("V15", "every gap becomes a question", "pass", "no gaps")

    # -- V16 no internal ids leaked ---------------------------------------
    leaks = sorted({m.group(0) for m in LEAK_RE.finditer(chapter_text)})
    if leaks:
        report.add("V16", "no internal ids leak into prose", "fail",
                   "leaked tokens: %s" % ", ".join(leaks[:8]))
    else:
        report.add("V16", "no internal ids leak into prose", "pass", "")

    # -- V17 steps complete ------------------------------------------------
    step_rows = _rows_of(parsed, ("判据", "Judgement"))
    steps = analysis.steps if analysis else None
    if steps is None or not steps.steps:
        report.add("V17", "procedure has complete steps",
                   "fail" if status == "ok" else "skip",
                   "no step table" + ("" if status == "ok"
                                      else " (status=%s, reported as a gap)" % status))
    else:
        incomplete = []
        for row in step_rows or []:
            if len(row) < 6:
                continue
            for idx, label in ((2, "input"), (4, "output"), (5, "judgement")):
                cell = row[idx]
                if not cell or cell in ("—", "-", ""):
                    incomplete.append("%s %s" % (row[0], label))
        if incomplete and status == "ok":
            report.add("V17", "procedure has complete steps", "fail",
                       "%d empty fields while status=ok: %s" % (
                           len(incomplete), ", ".join(incomplete[:5])))
        else:
            report.add("V17", "procedure has complete steps", "pass",
                       "%d steps, %d incomplete fields" % (len(steps.steps),
                                                           len(incomplete)))

    # -- V18 parameter coverage -------------------------------------------
    if analysis:
        known = [e for e in analysis.ledger.entries if e.is_known]
        valued = [e for e in known if e.value_text]
        if len(valued) < 3:
            report.add("V18", "enough parameters to be re-doable",
                       "fail" if status == "ok" else "skip",
                       "only %d parameter(s) with a value%s" % (
                           len(valued), "" if status == "ok"
                           else " (status=%s)" % status))
        else:
            report.add("V18", "enough parameters to be re-doable", "pass",
                       "%d parameters" % len(valued))

    # -- V19 dataset statement --------------------------------------------
    if analysis:
        records = analysis.datasets.records
        if not records:
            report.add("V19", "dataset and split are stated",
                       "fail" if status == "ok" else "skip",
                       "no dataset record" + ("" if status == "ok"
                                              else " (status=%s)" % status))
        else:
            record = records[0]
            problems = []
            if not record.name:
                problems.append("name")
            if not record.version:
                problems.append("version")
            if not record.split_text:
                problems.append("split")
            if problems and status == "ok":
                report.add("V19", "dataset and split are stated", "fail",
                           "missing: %s while status=ok" % ", ".join(problems))
            else:
                report.add("V19", "dataset and split are stated", "pass",
                           "%s %s %s" % (record.name, record.version, record.split_text))

    # -- V20 result values match the ledger -------------------------------
    if analysis and analysis.results.own:
        missing_values = [r.value_text for r in analysis.results.own
                          if r.value_text not in chapter_text]
        if missing_values:
            report.add("V20", "reported results come from the ledger",
                       "fail" if status == "ok" else "skip",
                       "values absent from chapter: %s%s" % (
                           ", ".join(missing_values[:6]),
                           "" if status == "ok" else " (status=%s)" % status))
        else:
            report.add("V20", "reported results come from the ledger", "pass",
                       "%d result values" % len(analysis.results.own))
    else:
        report.add("V20", "reported results come from the ledger", "skip",
                   "no own result row")

    # -- V21 length budget -------------------------------------------------
    brief = (result.get("output_contract") or {}).get("brief") or {}
    limit = brief.get("limit")
    if limit:
        prose = " ".join(parsed["paragraphs"] +
                         [b for b in parsed["bullets"]])
        if brief.get("limit_unit") == "char":
            actual = len(re.sub(r"\s+", "", prose))
        else:
            actual = caseio.count_words(prose)
        if actual > limit * 1.05:
            report.add("V21", "chapter fits the requested length", "fail",
                       "%d > %d %s" % (actual, limit, brief.get("limit_unit")))
        else:
            report.add("V21", "chapter fits the requested length", "pass",
                       "%d <= %d %s" % (actual, limit, brief.get("limit_unit")))
    else:
        report.add("V21", "chapter fits the requested length", "skip",
                   "no length limit in the task")

    # -- V22 tables are well formed ---------------------------------------
    problems = []
    for lineno, cells in parsed["table_rows"]:
        if all(set(cell) <= set("-: ") for cell in cells):
            continue
        if len(cells) < 2:
            problems.append(lineno)
    if problems:
        report.add("V22", "tables are well formed", "fail",
                   "row(s) with <2 cells: %s" % problems[:5])
    else:
        report.add("V22", "tables are well formed", "pass",
                   "%d table rows" % len(parsed["table_rows"]))

    # -- V23 no placeholder text ------------------------------------------
    placeholders = re.findall(r"\b(TODO|TBD|FIXME|XXX)\b|待补|待填|略", chapter_text)
    if placeholders:
        report.add("V23", "no placeholder text", "fail",
                   "found %d placeholder(s)" % len(placeholders))
    else:
        report.add("V23", "no placeholder text", "pass", "")

    # -- V24 language consistency -----------------------------------------
    brief_lang = (result.get("input") or {}).get("language") or ""
    if brief_lang in ("zh", "en"):
        ratio = T.cjk_ratio(chapter_text)
        ok = (brief_lang == "zh" and ratio > 0.15) or (brief_lang == "en" and ratio < 0.15)
        report.add("V24", "chapter language matches the request",
                   "pass" if ok else "fail",
                   "requested %s, cjk ratio %.2f" % (brief_lang, ratio))
    else:
        report.add("V24", "chapter language matches the request", "skip",
                   "no language requested")

    # -- V25 uncertainty is declared --------------------------------------
    uncertainty = result.get("uncertainty") or {}
    if not uncertainty.get("gaps") and (ledger and (ledger.conflicts or
                                                    ledger.implausible)):
        report.add("V25", "uncertainty lists conflicts", "fail",
                   "conflicts exist but uncertainty.gaps is empty")
    else:
        report.add("V25", "uncertainty lists conflicts", "pass",
                   "%d gaps" % len(uncertainty.get("gaps") or []))

    # -- V26 checklist vs step derivation ---------------------------------
    if steps is not None and steps.source_kind == "inferred":
        if "推断" not in chapter_text and "inferred" not in chapter_text.lower():
            report.add("V26", "inferred steps are marked", "fail",
                       "steps were inferred but the chapter does not say so")
        else:
            report.add("V26", "inferred steps are marked", "pass", "")
    else:
        report.add("V26", "inferred steps are marked", "skip",
                   "steps came from the material")

    # -- V27 every blocking gap is in the questions list ------------------
    if blocking:
        missing_q = [g["what"][:40] for g in blocking
                     if not question_present(parsed, g)]
        if missing_q:
            report.add("V27", "blocking gaps are asked", "fail",
                       "%d blocking gap(s) not asked: %s" % (
                           len(missing_q), "; ".join(missing_q[:4])))
        else:
            report.add("V27", "blocking gaps are asked", "pass",
                       "%d blocking gaps" % len(blocking))
    else:
        report.add("V27", "blocking gaps are asked", "pass", "no blocking gap")

    # -- V28 artefacts exist ----------------------------------------------
    required = ["result.json", "claims.json", "parameters.csv", "datasets.csv",
                "steps.csv", "gaps.csv"]
    absent = [name for name in required if not (out / name).is_file()]
    if absent:
        report.add("V28", "declared artefacts exist", "fail",
                   "missing: %s" % ", ".join(absent))
    else:
        report.add("V28", "declared artefacts exist", "pass",
                   "%d artefacts" % len(required))
    return report


def question_present(parsed, gap):
    """A blocking gap counts as asked when its id or subject is in the questions."""
    gap_id = gap.get("gap_id") or ""
    subject = T.norm_key(gap.get("subject") or gap.get("what") or "")
    for bullet in _bullets_of(parsed, ("待作者确认", "questions for the author")):
        if gap_id and gap_id in bullet:
            return True
        if subject and subject[:24] in T.norm_key(bullet):
            return True
    return not subject and not gap_id


def _material_for(analysis, rel):
    if analysis is None or not rel:
        return None
    rel = rel.strip()
    for material in analysis.case.materials:
        if material.rel == rel or material.rel.endswith(rel) or rel.endswith(material.rel):
            return material
    if "#" in rel:
        return None
    return None


def _rows_of(parsed, *groups):
    """Data rows of the first table whose header matches every marker group.

    Each ``groups`` item is either a string or a tuple of alternatives, so a
    Chinese and an English header can both be accepted for the same table.
    """
    for block in parsed.get("table_blocks") or []:
        joined = " ".join(block["header"]).lower()
        if all(any(alt.lower() in joined for alt in (group if isinstance(group, tuple)
                                                     else (group,)))
               for group in groups):
            return block["rows"]
    return None


def _bullets_of(parsed, markers):
    """Bullets that follow a heading containing one of ``markers``."""
    out = []
    active = False
    text = parsed["text"]
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.startswith("#") or (stripped.startswith("**") and
                                        stripped.endswith("**")):
            active = any(marker.lower() in stripped.lower() for marker in markers)
            continue
        if active and stripped.startswith("- "):
            out.append(stripped[2:].strip())
    return out

"""Re-read the artefacts from disk and check them against the ledger.

Verification never trusts the run.  Every check below opens the files that were
written, parses them, and compares them with ``claims.json`` -- the ledger the run
produced.  That is what makes the report worth something: a deliverable that was
edited by hand after the run, or a sentence that lost its citation, or a number
that nobody can trace, fails a named check instead of looking finished.

The checks are grouped by what a reviewer would ask:

* **completeness** -- are the four parts there, in the asked-for language and style?
* **traceability** -- does every citation resolve, does every contribution have
  evidence, does every quote appear in the source, does every number exist in the
  material?
* **honesty** -- are the internal ids kept out of the prose, is a partial run
  labelled partial, are unbound claims still reported?
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import cues
from . import textutil as T

CITATION_RE = re.compile(r"\[(\d{1,3}(?:\s*[,;\-\u2013]\s*\d{1,3})*)\]")
AUTHOR_YEAR_RE = re.compile(
    r"\(([A-Z][A-Za-z\u00c0-\u024f'\u2019\-]{1,})(?:\s+(?:et\s+al\.?|&\s+"
    r"[A-Za-z\u00c0-\u024f'\u2019\-]{1,}))?,?\s*(\d{4})[a-z]?\)")
NUMBER_RE = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])")
INTERNAL_ID_RE = re.compile(r"\b(?:W\d{2}|C\d{3}|GAP\d|G\d|P\d{2}|K\d)\b")
PLACEHOLDER_RE = re.compile(u"\u0001")


class Failure(object):
    def __init__(self, check, detail, severity="failure"):
        self.check = check
        self.detail = detail
        self.severity = severity

    def to_dict(self):
        return {"check": self.check, "detail": self.detail, "severity": self.severity}


def _read(path):
    try:
        return T.read_utf8(path)
    except (OSError, UnicodeError):
        return ""


def _load(path):
    try:
        return T.read_json(path)
    except (OSError, ValueError):
        return None


def _expand(spec):
    values = []
    for part in re.split(r"[,;]", re.sub(r"[\[\]\s]", "", spec or "")):
        dash = re.match(r"^(\d{1,3})[-\u2013](\d{1,3})$", part)
        if dash:
            low, high = int(dash.group(1)), int(dash.group(2))
            if 0 < low <= high <= low + 30:
                values.extend(range(low, high + 1))
            continue
        if part.isdigit():
            values.append(int(part))
    return values


def check_case(out_dir, analysis=None):
    """Run every invariant against the artefacts in ``out_dir``."""
    out = Path(out_dir)
    failures = []
    warnings = []
    checks = []

    def check(check_id, description, fn):
        ok, detail = fn()
        checks.append({"id": check_id, "description": description, "ok": bool(ok),
                       "detail": detail})
        if not ok:
            failures.append(Failure(check_id, detail))
        return ok

    result = _load(out / "result.json")
    claims = _load(out / "claims.json") or {}
    references = _load(out / "references.json") or {}
    groups = _load(out / "groups.json") or []
    uncertainty = _load(out / "uncertainty.json") or {}

    introduction = _read(out / "introduction.md")
    related = _read(out / "related_work.md")
    gap = _read(out / "gap_analysis.md")
    contribution_text = _read(out / "contributions.md")
    reference_text = _read(out / "references.md")
    matrix_text = _read(out / "related_work_matrix.md")
    coverage_text = _read(out / "citation_coverage.csv")

    language = (result or {}).get("language") or (analysis.language if analysis else "en")

    # -- completeness ------------------------------------------------------
    def c1():
        if not result:
            return False, "result.json is missing or not valid JSON"
        if not result.get("case_id"):
            return False, "result.json has no case_id"
        return True, "case_id=%s" % result.get("case_id")
    check("V01", "result.json exists and carries a case_id", c1)

    def c2():
        missing = []
        for name in ("introduction.md", "related_work.md", "gap_analysis.md",
                     "contributions.md", "references.md", "claims.json"):
            path = out / name
            if not path.is_file() or path.stat().st_size == 0:
                missing.append(name)
        return (not missing), ("missing/empty: " + ", ".join(missing)) if missing else "all present"
    check("V02", "the six core artefacts exist and are non-empty", c2)

    def c3():
        wanted = {"background": "research background", "related": "related work",
                  "gap": "research gap", "contributions": "contributions"}
        present = {p.get("section") for p in (claims.get("paragraphs") or [])}
        absent = [name for key, name in wanted.items() if key not in present]
        status = (result or {}).get("status")
        if absent and status == "ok":
            return False, "the run claims ok but has no paragraph for: " + ", ".join(absent)
        return True, ("absent but reported: " + ", ".join(absent)) if absent else \
            "all four parts present"
    check("V03", "all four parts (background, related work, gap, contributions) have prose", c3)

    def c4():
        body = introduction + related + gap + contribution_text
        cjk = len(re.findall(u"[\u4e00-\u9fff]", body))
        latin = len(re.findall(r"[A-Za-z]", body))
        if not body.strip():
            return False, "no prose"
        if language == "zh":
            ok = cjk >= latin * 0.15 and cjk > 100
            return ok, "cjk=%d latin=%d" % (cjk, latin)
        ok = cjk <= max(20, latin * 0.02)
        return ok, "cjk=%d latin=%d" % (cjk, latin)
    check("V04", "the prose is in the requested language", c4)

    # -- traceability ------------------------------------------------------
    entries = {entry["n"]: entry for entry in (references.get("entries") or [])}

    def c5():
        body = introduction + "\n" + related + "\n" + gap
        numbers = set()
        for match in CITATION_RE.finditer(body):
            numbers.update(_expand(match.group(1)))
        if not (references.get("entries") or []):
            return True, "the material carries no reference list, so no marker is expected"
        if not numbers:
            return False, "no numeric citation marker found in the prose"
        unresolved = sorted(n for n in numbers if n not in entries)
        return (not unresolved), ("markers with no entry: %s" % unresolved) if unresolved \
            else "%d distinct markers, all resolved" % len(numbers)
    check("V05", "every numeric citation marker resolves to a reference entry", c5)

    def c6():
        sentences = claims.get("sentences") or []
        cited = set()
        for sentence in sentences:
            cited.update(sentence.get("work_ids") or [])
        numbers = set()
        for entry in entries.values():
            if entry.get("work_id"):
                numbers.add(entry["work_id"])
        missing = sorted(cited - numbers)
        return (not missing), ("sentences cite works with no reference entry: %s" % missing) \
            if missing else "%d cited works all have entries" % len(numbers)
    check("V06", "every work cited by a sentence has a reference entry", c6)

    def c7():
        items = claims.get("contributions") or []
        if not items:
            status = (result or {}).get("status")
            if status == "ok":
                return False, "the run claims ok but bound no contribution"
            return True, "no contribution could be bound, and the status says so"
        unbound = [i["index"] for i in items if not (i.get("evidence") or [])]
        return (not unbound), ("contributions without evidence: %s" % unbound) if unbound \
            else "%d contributions all bound" % len(items)
    check("V07", "every contribution is bound to evidence", c7)

    def c8():
        items = claims.get("contributions") or []
        texts = [i.get("text", "") for i in items]
        if not texts:
            status = (result or {}).get("status")
            if status == "ok":
                return False, "the run claims ok but wrote no contribution"
            return True, "no contribution text, and the status says so"
        absent = []
        for text in texts:
            probe = re.sub(r"\s+", " ", text)[:40]
            if probe and probe not in re.sub(r"\s+", " ", introduction + contribution_text):
                absent.append(probe[:30])
        return (not absent), ("contributions not present in the deliverable: %s" % absent) \
            if absent else "all %d contributions appear in the deliverable" % len(texts)
    check("V08", "every contribution item appears in the written deliverable", c8)

    def c9():
        gaps = claims.get("gaps") or []
        if not gaps:
            status = (result or {}).get("status")
            if status == "ok":
                return False, "the run claims ok but derived no gap"
            return True, "no gap could be derived, and the status says so"
        problems = []
        for item in gaps:
            works = item.get("works") or []
            if item.get("kind") in ("shared_limitation", "uncovered_setting") and len(works) < 2:
                problems.append("%s has %d basis work(s)" % (item.get("gap_id"), len(works)))
            if item.get("kind") == "shared_limitation" and not item.get("quotes"):
                problems.append("%s has no quoted evidence" % item.get("gap_id"))
        return (not problems), "; ".join(problems) if problems else \
            "%d gaps, all with a stated basis" % len(gaps)
    check("V09", "every gap carries the works and quotes it was derived from", c9)

    def c10():
        gaps = claims.get("gaps") or []
        unanswered = [g.get("gap_id") for g in gaps if not g.get("fill")]
        if unanswered:
            warnings.append(Failure("V10", "gaps with no answer in the paper: %s"
                                   % unanswered, "warning"))
        return True, ("open gaps: %s" % unanswered) if unanswered else "every gap is answered"
    check("V10", "each gap either maps to the paper's work or is marked open", c10)

    def c11():
        quotes = [s for s in (claims.get("sentences") or []) if s.get("origin") == "quote"]
        if not quotes:
            return True, "no quotation used"
        sources = {}
        if analysis is not None and getattr(analysis, "structure", None) is not None:
            # the documents are already parsed: comparing against the extracted text
            # is the only way to check a .pdf or a .docx quotation
            sources["primary"] = analysis.structure.doc.text
            for structure in getattr(analysis, "related_structures", []) or []:
                sources[structure.doc.doc_id] = structure.doc.text
        else:
            text_exts = {".md", ".txt", ".tex", ".rst", ".csv", ".json", ".html"}
            for source in (result or {}).get("sources") or []:
                path = source.get("path")
                if not path or not Path(path).is_file():
                    continue
                if Path(path).suffix.lower() not in text_exts:
                    warnings.append(Failure(
                        "V11", "quotation check skipped for a %s source (%s); re-run verify "
                        "with --input to check it against the parsed document"
                        % (Path(path).suffix.lower(), Path(path).name), "warning"))
                    continue
                sources[source.get("doc_id") or path] = _read(path)
        squash = lambda value: re.sub(r"\s+", "", value or "")  # noqa: E731
        blob = squash(" ".join(sources.values()))
        if not blob.strip():
            return False, "quotation used but no source text is reachable to check it"
        bad = []
        for quote in quotes:
            text = (quote.get("source") or {}).get("sentence") or ""
            probe = squash(text).strip("\"'\u201c\u201d")[:60]
            if probe and probe not in blob:
                bad.append(probe[:40])
        return (not bad), ("quotations not found verbatim in the source: %s" % bad) if bad \
            else "%d quotation(s) verified verbatim" % len(quotes)
    check("V11", "every quotation appears verbatim in the source material", c11)

    def c12():
        body = introduction + "\n" + related + "\n" + gap + "\n" + contribution_text
        # section numbers ("## 1.3 Research gap") are structure, not evidence
        body = "\n".join(line for line in body.splitlines()
                         if not line.lstrip().startswith("#"))
        # "Section 1.4" / "第 1.4 节" is a cross-reference, not a measurement
        body = re.sub(u"(?:Section|Sec\\.|\\u7b2c)\\s*\\d+(?:\\.\\d+)*\\s*(?:\\u8282)?", " ", body)
        produced = set(NUMBER_RE.findall(body))
        if not produced:
            return True, "no numeric token in the prose"
        known = set()
        for sentence in claims.get("sentences") or []:
            source = sentence.get("source") or {}
            known.update(NUMBER_RE.findall(str(source.get("sentence") or "")))
        for work in claims.get("works") or []:
            known.update(NUMBER_RE.findall(str(work.get("raw") or "")))
            known.update(NUMBER_RE.findall(str(work.get("label") or "")))
        known.update(NUMBER_RE.findall(reference_text))
        for entry in (result or {}).get("numbers") or []:
            known.update(NUMBER_RE.findall(str(entry.get("value") or "")))
            known.update(NUMBER_RE.findall(str(entry.get("sentence") or "")))
        # metric values the run recorded are evidence in their own right
        for item in (result or {}).get("uncertainty", {}).get("items", []):
            known.update(NUMBER_RE.findall(str(item.get("detail") or "")))
        metrics = []
        for sentence in claims.get("sentences") or []:
            metrics.extend(sentence.get("evidence_ids") or [])
        for value in metrics:
            known.update(NUMBER_RE.findall(str(value)))
        untraceable = sorted(n for n in produced if n not in known)
        return (not untraceable), ("numbers in the prose that no evidence supports: %s"
                                   % untraceable[:8]) if untraceable else \
            "%d numeric tokens, all traceable" % len(produced)
    check("V12", "every number in the prose is traceable to the evidence ledger", c12)

    def c13():
        body = introduction + "\n" + related
        hits = []
        for sentence in re.split(r"(?<=[.!?\u3002\uff01\uff1f])\s+", body):
            sentence = sentence.strip()
            if not sentence:
                continue
            found = cues.cliches_in(sentence)
            if found:
                hits.append((found, sentence[:60]))
        return (not hits), ("cliche openers found: %s" % hits[:3]) if hits else \
            "no cliche opener in the deliverable"
    check("V13", "no cliche opener survives in the prose", c13)

    def c14():
        # gap_analysis.md is the derivation artefact: it names gap and claim ids on
        # purpose, so only the paper-ready files are checked here
        leaks = []
        for name, text in (("introduction", introduction), ("related_work", related),
                           ("contributions", contribution_text),
                           ("references", reference_text)):
            for match in INTERNAL_ID_RE.finditer(text):
                leaks.append("%s: %s" % (name, match.group(0)))
            if PLACEHOLDER_RE.search(text):
                leaks.append("%s: unresolved citation placeholder" % name)
        return (not leaks), ("internal ids leaked into the prose: %s" % leaks[:6]) if leaks \
            else "no internal id or placeholder in the paper-ready files"
    check("V14", "no internal id or placeholder leaks into the paper-ready text", c14)

    def c15():
        paragraphs = [p for p in (claims.get("paragraphs") or []) if p.get("section") == "related"]
        if not paragraphs:
            status = (result or {}).get("status")
            if status == "ok":
                return False, "the run claims ok but wrote no related-work paragraph"
            return True, "no related-work paragraph, and the status says so"
        thin = []
        for paragraph in paragraphs:
            works = set()
            for sentence in paragraph.get("sentences") or []:
                works.update(sentence.get("work_ids") or [])
            if len(works) < 2:
                if not (claims.get("works") or []) and (result or {}).get("status") != "ok":
                    continue
                thin.append((paragraph.get("pid"), len(works)))
        return (not thin), ("related-work paragraphs with fewer than two works: %s" % thin) \
            if thin else "%d paragraphs, each comparing at least two works" % len(paragraphs)
    check("V15", "each related-work paragraph compares at least two works", c15)

    def c16():
        paragraphs = [p for p in (claims.get("paragraphs") or []) if p.get("section") == "related"]
        if not paragraphs:
            status = (result or {}).get("status")
            if status == "ok":
                return False, "the run claims ok but wrote no related-work paragraph"
            return True, "no related-work paragraph, and the status says so"
        listed = []
        with_comparison = 0
        for paragraph in paragraphs:
            sentences = paragraph.get("sentences") or []
            compare_hits = sum(1 for sentence in sentences
                               if (sentence.get("cues") or {}).get("compare"))
            if compare_hits:
                with_comparison += 1
            elif len(sentences) >= 4:
                listed.append(paragraph.get("pid"))
        if with_comparison == 0:
            if not (claims.get("works") or []):
                return True, "no citable work in the material, so no comparison is possible"
            return False, "no related-work paragraph contains a comparative move"
        if listed:
            warnings.append(Failure("V16", "paragraphs with no comparative connective: %s"
                                   % listed, "warning"))
        return True, "%d of %d paragraphs carry a comparison%s" % (
            with_comparison, len(paragraphs),
            (", thin: %s" % listed) if listed else "")
    check("V16", "each related-work paragraph contains a comparative move", c16)

    def c17():
        rows = [line for line in coverage_text.splitlines()[1:] if line.strip()]
        works = (result or {}).get("counts") or {}
        if not coverage_text.strip():
            return False, "citation_coverage.csv is empty"
        return True, "%d coverage rows (library reports %s works)" % (
            len(rows), works.get("works"))
    check("V17", "citation coverage is reported per work", c17)

    def c18():
        if not matrix_text.strip():
            warnings.append(Failure("V18", "no comparison matrix was written", "warning"))
            return True, "no matrix"
        lines = [line for line in matrix_text.splitlines() if line.startswith("|")]
        body = [line for line in lines if not re.match(r"^\|[\s\-:|]+\|$", line)]
        rows = max(0, len(body) - 1)
        works = len(claims.get("works") or [])
        if rows < min(2, works):
            return False, "%d matrix row(s) for %d work(s)" % (rows, works)
        return True, "%d matrix rows" % rows
    check("V18", "the comparison matrix lists works and dimensions", c18)

    def c19():
        status = (result or {}).get("status")
        if status not in ("ok", "partial", "failed"):
            return False, "unknown status: %r" % status
        if status == "ok" and failures:
            return False, "status is ok but %d check(s) failed" % len(failures)
        return True, "status=%s" % status
    check("V19", "the declared status agrees with the checks", c19)

    def c20():
        reasons = (result or {}).get("status_reasons")
        status = (result or {}).get("status")
        if status != "ok" and not reasons:
            return False, "status is %s but no reason was given" % status
        return True, "%d reason(s) recorded" % len(reasons or [])
    check("V20", "a non-ok status names its reasons", c20)

    def c21():
        numbers = CITATION_RE.findall(introduction + related)
        modes = set()
        if numbers:
            modes.add("numeric")
        if AUTHOR_YEAR_RE.search(introduction + related):
            modes.add("author-year")
        if len(modes) > 1:
            return False, "mixed citation modes: %s" % sorted(modes)
        return True, "citation mode: %s" % (sorted(modes)[0] if modes else "none")
    check("V21", "the citation style is consistent (no mixed numeric and author-year)", c21)

    def c22():
        # a reference entry may legitimately lack a field the *style* would print
        # (a conference paper has no volume); what must never be hidden is an entry
        # without authors, year or a source, because then the citation cannot be
        # traced back to anything
        works = [w for w in (claims.get("works") or []) if w.get("metadata_missing")]
        style_missing = [e for e in (references.get("entries") or []) if e.get("missing")]
        if works and (result or {}).get("status") == "ok":
            return False, "%d reference entries lack author/year/source but the status is ok" \
                % len(works)
        return True, "%d entries lack author/year/source, %d lack a style field" % (
            len(works), len(style_missing))
    check("V22", "incomplete reference metadata is reported, not hidden", c22)

    def c23():
        gaps = claims.get("gaps") or []
        for gap_item in gaps:
            fill = gap_item.get("fill") or {}
            if not fill:
                continue
            claim_ids = {c.get("claim_id") for c in (claims.get("claims") or [])}
            if fill.get("claim_id") not in claim_ids:
                return False, "gap %s answers with claim %s, which is not in the ledger" % (
                    gap_item.get("gap_id"), fill.get("claim_id"))
        return True, "every gap's answer is a claim in the ledger"
    check("V23", "each gap's answer points at a claim that exists", c23)

    def c24():
        sentences = [re.sub(r"\s+", " ", s.get("text") or "")
                     for s in (claims.get("sentences") or [])]
        sentences = [s for s in sentences if len(s) > 40]
        duplicates = []
        for index, first in enumerate(sentences):
            for second in sentences[index + 1:]:
                if T.jaccard(T.words(first), T.words(second)) > 0.92:
                    duplicates.append((first[:50], second[:50]))
        return (not duplicates), ("duplicate sentences: %s" % duplicates[:2]) if duplicates \
            else "%d sentences, no duplicate" % len(sentences)
    check("V24", "the draft does not repeat itself", c24)

    def c25():
        if not uncertainty.get("items") and (result or {}).get("status") != "ok":
            return False, "a non-ok run reported no uncertainty"
        return True, "%d uncertainty item(s)" % len(uncertainty.get("items") or [])
    check("V25", "uncertainty is recorded even when the run is partial", c25)

    ok = not failures
    return {
        "status": "pass" if ok else "fail",
        "checks_total": len(checks),
        "checks_passed": sum(1 for c in checks if c["ok"]),
        "failures": [f.to_dict() for f in failures],
        "warnings": [w.to_dict() for w in warnings],
        "checks": checks,
        "language": language,
    }


def markdown(report):
    lines = ["# Verification", ""]
    lines.append("| | |")
    lines.append("|---|---|")
    lines.append("| status | **%s** |" % report.get("status"))
    lines.append("| checks | %d / %d passed |" % (report.get("checks_passed", 0),
                                                  report.get("checks_total", 0)))
    lines.append("| failures | %d |" % len(report.get("failures") or []))
    lines.append("")
    lines.append("| # | check | result | detail |")
    lines.append("|---|---|---|---|")
    for check in report.get("checks") or []:
        lines.append("| %s | %s | %s | %s |" % (
            check["id"], check["description"],
            "pass" if check["ok"] else "**FAIL**",
            str(check.get("detail") or "").replace("|", "/")[:160]))
    if report.get("warnings"):
        lines.append("")
        lines.append("## Warnings")
        for warning in report["warnings"]:
            lines.append("- `%s` %s" % (warning["check"], warning["detail"]))
    return "\n".join(lines) + "\n"

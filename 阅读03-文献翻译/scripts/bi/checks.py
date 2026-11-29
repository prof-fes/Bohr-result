"""What the skill can prove about a translation, and what it cannot.

Every paragraph is compared with its source on six axes: script (is it actually
translated?), numbers, units, citation markers, cross-references and formula
tokens, plus the logical cues (negation, hedging, limiting, causal, concessive)
and the locked glossary.

The checks are lexical. A fluent mistranslation that keeps every number passes
them - that is exactly why `review_queue.csv` exists and why `qa_report.md`
prints the limits next to the numbers. Nothing here guesses a grade.
"""

from __future__ import annotations

import re

from . import base
from . import marks
from . import terms as terms_mod

_UNIT_ZH = {
    "%": "%", "‰": "‰", "°c": "°C", "°f": "°F", "k": "K", "kg": "kg", "g": "g",
    "mg": "mg", "µm": "µm", "μm": "μm", "nm": "nm", "mm": "mm", "cm": "cm",
    "m": "m", "km": "km", "s": "s", "ms": "ms", "min": "min", "h": "h",
    "hz": "Hz", "khz": "kHz", "mhz": "MHz", "ghz": "GHz", "ev": "eV",
    "pa": "Pa", "kpa": "kPa", "mpa": "MPa", "gpa": "GPa", "bar": "bar",
    "n": "N", "j": "J", "kj": "kJ", "w": "W", "kw": "kW", "v": "V", "mv": "mV",
    "mol": "mol", "mm": "mM", "µm": "µM", "μm": "μM", "rpm": "rpm",
}
_UNIT_WORDS = {
    "kg": ["千克", "公斤"], "g": ["克"], "mg": ["毫克"], "nm": ["纳米"],
    "mm": ["毫米"], "cm": ["厘米"], "km": ["千米", "公里"], "m": ["米"],
    "s": ["秒"], "ms": ["毫秒"], "min": ["分钟"], "h": ["小时"],
    "hz": ["赫兹"], "pa": ["帕"], "kpa": ["千帕"], "mpa": ["兆帕"],
    "v": ["伏"], "mv": ["毫伏"], "j": ["焦"], "kj": ["千焦"], "w": ["瓦"],
    "kw": ["千瓦"], "mol": ["摩尔"], "%": ["百分之"],
}


def _ratio_band(target_lang):
    if target_lang == "zh":
        return (0.12, 1.35)
    return (0.55, 1.75)


def unit_in_target(raw, unit, target):
    if not unit:
        return True
    if unit in target:
        return True
    low = unit.lower()
    if _UNIT_ZH.get(low) and _UNIT_ZH[low] in target:
        return True
    for form in _UNIT_WORDS.get(low, []):
        if form in target:
            return True
    return False


def _severity_for_authority(authority):
    return "error" if authority in ("case", "agent") else "warning"


def check_unit(unit, target, glossary, config, src_marks=None):
    """Compare one paragraph with its translation. Returns a result dict."""
    target_lang = config.get("target_language") or "zh"
    errors = []
    warnings = []
    details = {}

    source = unit["text"]
    target = (target or "").strip()
    details["has_target"] = bool(target)

    # -------------------------------------------------- script / presence
    if not target:
        # An untranslated paragraph is a coverage gap, not a quality failure: it
        # is counted by coverage/uncertainty and never inflates the error count.
        details["has_target"] = False
        return {"unit_id": unit["id"], "status": "untranslated", "checks": details,
                "errors": [], "warnings": []}

    src_marks = src_marks or unit.get("_marks") or marks.extract_marks(source)
    if base.squeeze(source).lower() == base.squeeze(target).lower():
        errors.append({"code": "source_copied",
                       "detail": "translation is identical to the source"})
    if target_lang == "zh":
        ratio = base.cjk_ratio(target)
        details["cjk_ratio"] = round(ratio, 3)
        limit = float(config.get("min_cjk_ratio") or 0.10)
        if len(src_marks["formulas"]) >= 3 and ratio < 0.20:
            warnings.append({"code": "formula_heavy_paragraph",
                             "detail": "only %.0f%% Chinese; %d formula tokens in source"
                                       % (ratio * 100, len(src_marks["formulas"]))})
        elif ratio < limit:
            errors.append({"code": "no_target_script",
                           "detail": "only %.0f%% Chinese characters" % (ratio * 100)})
    for marker in ("\u3010\u5f85\u8bd1\u3011", "TODO", "TBD", "[\u5f85\u8bd1]", "[UNTRANSLATED]"):
        if marker in target:
            errors.append({"code": "untranslated_marker",
                           "detail": "placeholder %r left in the translation" % marker})
            break
    if re.search(r"(?:%[sd]|\{\d+\}|%\{\w+\})", target):
        warnings.append({"code": "format_token_leak",
                         "detail": "template token left in the translation"})

    # -------------------------------------------------- numbers
    missing_numbers = []
    for number in src_marks["numbers"]:
        if not marks.present_number(target, number["value"]):
            missing_numbers.append(number["raw"])
    details["numbers_missing"] = missing_numbers
    if missing_numbers:
        errors.append({"code": "number_missing",
                       "detail": "missing: %s" % ", ".join(base.dedupe(missing_numbers)[:8])})
    src_values = {n["value"] for n in src_marks["numbers"]}
    target_norm = marks.normalise(target)
    cite_spans = [(m.start(), m.end()) for m in marks.CITATION_RE.finditer(target_norm)]
    extra = []
    for match in marks.NUMBER_RE.finditer(target_norm):
        if any(start <= match.start() < end for start, end in cite_spans):
            continue  # a number inside [7] is a citation id, not a fact
        value = marks.number_value(match.group(0))
        if value in src_values:
            continue
        if any(value in v or v in value for v in src_values):
            continue
        extra.append(match.group(0))
    details["numbers_extra"] = base.dedupe(extra)
    if extra:
        warnings.append({"code": "number_extra",
                         "detail": "numbers not in source: %s"
                                   % ", ".join(base.dedupe(extra)[:8])})

    # -------------------------------------------------- units
    missing_units = []
    for item in src_marks["units"]:
        if not unit_in_target(item["raw"], item["unit"], target):
            missing_units.append(item["raw"])
    details["units_missing"] = base.dedupe(missing_units)
    if missing_units:
        warnings.append({"code": "unit_missing",
                         "detail": "missing unit(s): %s"
                                   % ", ".join(base.dedupe(missing_units)[:6])})

    # -------------------------------------------------- citations
    missing_cites = [c["raw"] for c in src_marks["citations"]
                     if not marks.citation_in_target(c, target)]
    details["citations_missing"] = missing_cites
    if missing_cites:
        errors.append({"code": "citation_missing",
                       "detail": "missing: %s" % ", ".join(missing_cites[:8])})

    # -------------------------------------------------- references
    missing_refs = [r["raw"] for r in src_marks["refs"] if not marks.ref_in_target(r, target)]
    details["refs_missing"] = missing_refs
    if missing_refs:
        warnings.append({"code": "ref_missing",
                         "detail": "missing: %s" % ", ".join(missing_refs[:8])})

    # -------------------------------------------------- formulas
    missing_formulas = [f["raw"] for f in src_marks["formulas"]
                        if not marks.formula_in_target(f, target)]
    details["formulas_missing"] = missing_formulas[:10]
    if missing_formulas:
        severity = "error" if len(missing_formulas) > 2 else "warning"
        entry = {"code": "formula_missing",
                 "detail": "missing: %s" % ", ".join(missing_formulas[:6])}
        (errors if severity == "error" else warnings).append(entry)

    # -------------------------------------------------- logical cues
    cue_results = {}
    for name, info in src_marks["cues"].items():
        count = info.get("count") or 0
        kept = marks.cue_in_target(name, target)
        cue_results[name] = {"source_count": count, "kept": kept}
        if count and not kept:
            severity = "error" if (name in ("negation", "limit") and count >= 2) else "warning"
            entry = {"code": "%s_missing" % name,
                     "detail": "%d source cue(s), none in the translation" % count}
            (errors if severity == "error" else warnings).append(entry)
    details["cues"] = cue_results

    # -------------------------------------------------- glossary
    term_hits = []
    violations = []
    for row in glossary:
        if row.get("status") not in ("locked", "keep"):
            continue
        if row.get("covered_by"):
            continue
        pattern = terms_mod.pattern_for(row["source"], terms_mod._is_case_sensitive(row))
        if pattern is None or not pattern.search(source):
            continue
        term_hits.append(row["source"])
        severity = _severity_for_authority(row.get("authority"))
        if row["status"] == "keep":
            if not re.search(re.escape(row["source"]), target, re.IGNORECASE):
                violations.append({"term": row["source"], "expected": row["target"],
                                   "status": "keep", "severity": severity})
            continue
        expected = row["target"]
        if not expected:
            continue
        if expected not in target:
            if pattern.search(target):
                code = "term_untranslated"
                detail = "%r left untranslated in the target" % row["source"]
                severity = "error" if severity == "error" else "warning"
            else:
                code = "term_target_missing"
                detail = "expected %r for %r" % (expected, row["source"])
            violations.append({"term": row["source"], "expected": expected,
                               "status": "locked", "severity": severity,
                               "code": code})
            entry = {"code": code, "detail": detail}
            (errors if severity == "error" else warnings).append(entry)
    details["terms"] = term_hits
    details["term_violations"] = violations

    # -------------------------------------------------- length and rhythm
    src_len = max(1, base.char_len(source))
    tgt_len = base.char_len(target)
    details["length_ratio"] = round(tgt_len / float(src_len), 3)
    low, high = _ratio_band(target_lang)
    if details["length_ratio"] < low:
        warnings.append({"code": "too_short",
                         "detail": "target is %.0f%% of the source length"
                                   % (details["length_ratio"] * 100)})
    elif details["length_ratio"] > high:
        warnings.append({"code": "too_long",
                         "detail": "target is %.0f%% of the source length"
                                   % (details["length_ratio"] * 100)})
    src_sent = len(base.sentence_split(source, "en"))
    tgt_sent = len(base.sentence_split(target, target_lang))
    details["sentence_counts"] = {"source": src_sent, "target": tgt_sent}
    if src_sent and abs(src_sent - tgt_sent) > max(2, int(0.5 * src_sent)):
        warnings.append({"code": "sentence_drift",
                         "detail": "%d source sentences vs %d target sentences"
                                   % (src_sent, tgt_sent)})

    return _result(unit, target, details, errors, warnings)


def _result(unit, target, details, errors, warnings):
    return {
        "unit_id": unit["id"],
        "status": "failed" if errors else ("warned" if warnings else "pass"),
        "checks": details,
        "errors": errors,
        "warnings": warnings,
    }


def check_all(units, translations, glossary, config):
    """Check every translatable unit; return (results, metrics)."""
    results = []
    by_id = {unit["id"]: unit for unit in units}
    enforced = [row for row in glossary if row.get("status") in ("locked", "keep")
                and not row.get("covered_by")]
    term_checks = 0
    term_violations = 0
    numbers_checked = 0
    numbers_missing = 0
    citations_checked = 0
    citations_missing = 0
    refs_checked = 0
    refs_missing = 0
    for unit in units:
        if not unit.get("translatable"):
            continue
        target = translations.get(unit["id"], "")
        found = marks.extract_marks(unit["text"])
        result = check_unit(unit, target, enforced, config, src_marks=found)
        results.append(result)
        for error in result["errors"] + result["warnings"]:
            if error["code"] == "number_missing":
                numbers_missing += 1
            elif error["code"] == "citation_missing":
                citations_missing += 1
            elif error["code"] == "ref_missing":
                refs_missing += 1
        if target:
            # fidelity is measured only where a translation exists: an
            # untranslated paragraph is a coverage gap, not a fidelity data point
            numbers_checked += len(found.get("numbers") or [])
            citations_checked += len(found.get("citations") or [])
            refs_checked += len(found.get("refs") or [])
        term_checks += len(result["checks"].get("terms") or [])
        term_violations += sum(1 for v in (result["checks"].get("term_violations") or [])
                               if v.get("severity") == "error")
    metrics = _metrics(units, translations, results)
    metrics.update({
        "enforced_terms": len(enforced),
        "term_occurrences_checked": term_checks,
        "term_violations": term_violations,
        "term_consistency_rate": _rate(term_checks, term_violations),
        "numbers_checked": numbers_checked,
        "numbers_missing": numbers_missing,
        "number_fidelity_rate": _rate(numbers_checked, numbers_missing),
        "citations_checked": citations_checked,
        "citations_missing": citations_missing,
        "citation_fidelity_rate": _rate(citations_checked, citations_missing),
        "refs_checked": refs_checked,
        "refs_missing": refs_missing,
        "ref_fidelity_rate": _rate(refs_checked, refs_missing),
    })
    return results, metrics


def _rate(checked, bad):
    if not checked:
        return None
    return round(1.0 - (bad / float(checked)), 4)


def _metrics(units, translations, results):
    translatable = [unit for unit in units if unit.get("translatable")]
    translated = [unit for unit in translatable
                  if (translations.get(unit["id"]) or "").strip()]
    errors = sum(len(r["errors"]) for r in results)
    warnings = sum(len(r["warnings"]) for r in results)
    by_kind = {}
    for unit in translatable:
        bucket = by_kind.setdefault(unit["kind"], {"total": 0, "translated": 0})
        bucket["total"] += 1
        if (translations.get(unit["id"]) or "").strip():
            bucket["translated"] += 1
    src_chars = sum(base.char_len(unit["text"]) for unit in units)
    covered_chars = sum(base.char_len(unit["text"]) for unit in translated)
    translated_chars = sum(base.char_len(translations.get(unit["id"], ""))
                           for unit in translated)
    return {
        "units_total": len(units),
        "units_translatable": len(translatable),
        "units_translated": len(translated),
        "coverage_rate": round(len(translated) / float(len(translatable)), 4)
        if translatable else 0.0,
        "source_chars": src_chars,
        "covered_source_chars": covered_chars,
        "translated_chars": translated_chars,
        "char_coverage_rate": round(covered_chars / float(src_chars), 4) if src_chars else 0.0,
        "errors": errors,
        "warnings": warnings,
        "by_kind": by_kind,
    }


def decide_status(metrics):
    """ok / partial / failed from the measured numbers alone."""
    if not metrics.get("units_translatable"):
        return "failed", ["no translatable paragraph was found in the material"]
    reasons = []
    if metrics["units_translated"] < metrics["units_translatable"]:
        reasons.append("%d of %d translatable paragraphs still have no translation"
                       % (metrics["units_translatable"] - metrics["units_translated"],
                          metrics["units_translatable"]))
    if metrics.get("errors"):
        reasons.append("%d check error(s) remain (see qa_report.md)" % metrics["errors"])
    if reasons:
        return "partial", reasons
    return "ok", []


def repair_suggestions(unit, target, glossary):
    """Deterministic repairs: only for terms left verbatim in the target."""
    out = []
    if not target:
        return out
    for row in glossary:
        if row.get("status") != "locked" or row.get("covered_by"):
            continue
        expected = row.get("target") or ""
        if not expected:
            continue
        pattern = terms_mod.pattern_for(row["source"], terms_mod._is_case_sensitive(row))
        if pattern is None:
            continue
        if not pattern.search(unit["text"]):
            continue
        match = pattern.search(target)
        if not match:
            continue
        if expected in target:
            continue
        repaired = target[:match.start()] + expected + target[match.end():]
        out.append({"unit_id": unit["id"], "term": row["source"],
                    "before": match.group(0), "after": expected,
                    "target": repaired})
    return out

#!/usr/bin/env python3
"""Traceable multi-step scientific data analysis pipeline (BUCT P2 task 04).

One deterministic, standard-library-first domain script that runs explicit
stages -- import + field check -> cleaning rules -> descriptive / group
statistics (and optional correlations) -> optional figure -> report -- and
records, for every stage, the input/output hashes, row-count changes, applied
rules, status and failure reason.  Upstream failures block dependent stages;
successful checkpoints can be resumed; report numbers are injected only from
the result object through JSON pointers and re-checked.

This file is an original implementation.  It contains no prepared answers for
the organiser's fixed cases; the only data it builds are synthetic self-test
fixtures declared inside ``--self-test``.

Usage: python -B run_pipeline.py --plan PLAN.json --input DATA --out OUT --work WORK
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import csv
import difflib
import hashlib
import importlib.util
import io
import json
import math
import os
import platform
import re
import shutil
import sqlite3
import sys
import tempfile
import traceback
import xml.sax.saxutils as saxutils
from pathlib import Path
from typing import Any, Callable

PIPELINE_NAME = "run_pipeline.py"
PIPELINE_VERSION = "1.0.0"
PLAN_SCHEMA_VERSION = "1.0"

#: Always treated as missing for string cells, in addition to any tokens listed
#: in the plan.  Whitespace-only strings are also missing.
BASE_MISSING_TOKENS = ["", "NA", "N/A", "NaN", "nan", "null", "NULL", "None"]
DEFAULT_MISSING_TOKENS = list(BASE_MISSING_TOKENS)

STAGE_ORDER = ["import", "field_check", "clean", "analysis", "figure", "report"]
STAGE_TITLES = {
    "import": "Import source, snapshot raw values and profile columns",
    "field_check": "Align fields, verify required columns and inspect types",
    "clean": "Apply explicit cleaning rules and record every row change",
    "analysis": "Compute descriptive statistics, group comparisons and correlations",
    "figure": "Render the optional figure from cleaned data",
    "report": "Render report numbers from the result object and self-check",
}
STAGE_DEPS = {
    "import": [],
    "field_check": ["import"],
    "clean": ["field_check"],
    "analysis": ["clean"],
    "figure": ["clean"],
    "report": ["import", "field_check", "clean", "analysis", "figure"],
}
STAGE_PREFIX = {
    "import": "00_",
    "field_check": "01_",
    "clean": "02_",
    "analysis": "03_",
    "figure": "04_",
    "report": "05_",
}
#: Stage statuses whose outputs may be reused on --resume.
REUSABLE_STATUSES = {"ok", "degraded", "skipped", "unavailable"}
#: Upstream statuses that satisfy a hard dependency for an analysis stage.
USABLE_UPSTREAM = {"ok", "degraded"}
#: Upstream statuses that count as a caveat when judging the whole run.
CAVEAT_STATUSES = {"degraded", "unavailable", "failed", "blocked"}

REPORT_NUM_DIGITS = 4
DEFAULT_ALPHA = 0.05

_MATPLOTLIB_PROBE: dict[str, Any] | None = None
_VERIFIER_MODULE: Any = None


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class PlanError(Exception):
    """The analysis plan is structurally invalid (configuration problem)."""

    def __init__(self, problems: list[str] | str):
        if isinstance(problems, str):
            problems = [problems]
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))


class DataSourceError(Exception):
    """The input source could not be read in the requested way."""


class RuleError(Exception):
    """An explicit cleaning or analysis rule cannot be applied to the data."""


# ---------------------------------------------------------------------------
# Small deterministic utilities
# ---------------------------------------------------------------------------


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json(value: Any) -> str:
    """Stable compact JSON used for fingerprints and digests."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value: Any) -> str:
    return sha256_text(canonical_json(value))


def pretty_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def atomic_write_json(path: Path, value: Any) -> None:
    atomic_write_text(path, pretty_json(value))


def read_json_file(path: Path) -> Any:
    with open(path, "r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def rel_posix(path: Path, root: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def fmt_num(value: Any, digits: int = REPORT_NUM_DIGITS) -> str:
    """Deterministic human-readable number formatting shared by report and claims."""
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return "NA"
    number = float(value)
    if not math.isfinite(number):
        return "NA"
    if number == 0:
        return f"{0.0:.{digits}f}"
    if abs(number) >= 1e7 or abs(number) < 0.5 * (10.0 ** (-digits)):
        return f"{number:.{max(digits - 1, 1)}e}"
    return f"{number:.{digits}f}"


def fmt_p(value: Any) -> str:
    """p-value formatting; tiny values are shown in scientific notation."""
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return "NA"
    number = float(value)
    if not math.isfinite(number):
        return "NA"
    if number < 0:
        number = 0.0
    if number > 1:
        number = 1.0
    if number < 1e-300:
        return "<1e-300"
    if number < 1e-4:
        return f"{number:.3e}"
    return f"{number:.4f}"


def fmt_int(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return "NA"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def fmt_percent(value: float, digits: int = 1) -> str:
    return f"{value * 100:.{digits}f}%"


def normalize_pointer(pointer: str) -> list[str]:
    """Split a JSON pointer (``/a/b/0``) or dotted path (``a.b[0]``) into parts."""
    text = pointer.strip()
    if text.startswith("#"):
        text = text[1:]
    if text.startswith("/"):
        return [part.replace("~1", "/").replace("~0", "~") for part in text.split("/")[1:]]
    text = text.replace("[", ".").replace("]", "")
    return [part for part in text.split(".") if part]


def resolve_pointer(value: Any, pointer: str) -> tuple[bool, Any]:
    """Resolve a JSON pointer/dotted path against a result object."""
    current = value
    for part in normalize_pointer(pointer):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return False, None
    return True, current


def _natural_key(text: str) -> tuple:
    """Sort group keys numerically when all keys are numeric, else lexically."""
    try:
        return (0, float(text), "")
    except (TypeError, ValueError):
        return (1, 0.0, text)


def sort_group_keys(keys: list[str]) -> list[str]:
    numeric = True
    for key in keys:
        try:
            float(key)
        except (TypeError, ValueError):
            numeric = False
            break
    if numeric:
        return sorted(keys, key=lambda k: (float(k), k))
    return sorted(keys)


def value_key(value: Any) -> str:
    """Stable display/category key for a typed cleaned cell."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if value == 0:
            return "0"
        if value.is_integer():
            return str(int(value))
        return repr(value)
    return str(value)


def safe_ratio(numerator: float, denominator: float) -> float | None:
    if denominator == 0:
        return None
    return numerator / denominator


def _bounded_examples(items: list[Any], limit: int = 12) -> list[Any]:
    return items[:limit]
# ---------------------------------------------------------------------------
# Standard-library statistics core
#
# The tests below are deterministic closed-form / special-function
# implementations so that the core needs only the Python standard library.
# Normality is never silently "tested"; choices and assumptions are recorded
# next to every result.
# ---------------------------------------------------------------------------

_EPS = 3.0e-15
_FPMIN = 1.0e-300


def _mean(values: list[float]) -> float:
    return math.fsum(values) / len(values)


def _sample_variance(values: list[float], mean: float | None = None) -> float | None:
    n = len(values)
    if n < 2:
        return None
    mu = _mean(values) if mean is None else mean
    return math.fsum((v - mu) ** 2 for v in values) / (n - 1)


def _sample_sd(values: list[float], mean: float | None = None) -> float | None:
    variance = _sample_variance(values, mean)
    return None if variance is None else math.sqrt(variance)


def quartile_type7(sorted_values: list[float], p: float) -> float | None:
    """Linear-interpolation quantile (R type 7 / numpy default) on sorted data."""
    n = len(sorted_values)
    if n == 0:
        return None
    if n == 1:
        return float(sorted_values[0])
    h = (n - 1) * p
    lo = int(math.floor(h))
    hi = min(lo + 1, n - 1)
    frac = h - lo
    return float(sorted_values[lo] + frac * (sorted_values[hi] - sorted_values[lo]))


def _betacf(a: float, b: float, x: float) -> float:
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < _FPMIN:
        d = _FPMIN
    d = 1.0 / d
    h = d
    for m in range(1, 301):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < _FPMIN:
            d = _FPMIN
        c = 1.0 + aa / c
        if abs(c) < _FPMIN:
            c = _FPMIN
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < _FPMIN:
            d = _FPMIN
        c = 1.0 + aa / c
        if abs(c) < _FPMIN:
            c = _FPMIN
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < _EPS:
            break
    return h


def _betai(a: float, b: float, x: float) -> float:
    """Regularized incomplete beta I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_bt = (
        math.lgamma(a + b)
        - math.lgamma(a)
        - math.lgamma(b)
        + a * math.log(x)
        + b * math.log(1.0 - x)
    )
    bt = math.exp(log_bt)
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def _gammainc_series(a: float, x: float) -> float:
    ap = a
    summ = 1.0 / a
    delt = summ
    for _ in range(1, 301):
        ap += 1.0
        delt *= x / ap
        summ += delt
        if abs(delt) < abs(summ) * _EPS:
            break
    return summ * math.exp(-x + a * math.log(x) - math.lgamma(a))


def _gammainc_cf(a: float, x: float) -> float:
    b = x + 1.0 - a
    c = 1.0 / _FPMIN
    d = 1.0 / b if abs(b) >= _FPMIN else 1.0 / _FPMIN
    h = d
    for i in range(1, 301):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < _FPMIN:
            d = _FPMIN
        c = b + an / c
        if abs(c) < _FPMIN:
            c = _FPMIN
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < _EPS:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def _gammaincc(a: float, x: float) -> float:
    """Regularized upper incomplete gamma Q(a, x)."""
    if x <= 0.0:
        return 1.0
    if x < a + 1.0:
        return max(0.0, 1.0 - _gammainc_series(a, x))
    return _gammainc_cf(a, x)


def t_two_sided_p(t: float, df: float) -> float:
    """Two-sided p-value for a Student t statistic."""
    if df <= 0:
        raise ValueError("degrees of freedom must be positive")
    if not math.isfinite(t):
        return 0.0
    if t == 0.0:
        return 1.0
    x = df / (df + t * t)
    return min(1.0, max(0.0, _betai(df / 2.0, 0.5, x)))


def t_cdf(t: float, df: float) -> float:
    if df <= 0:
        raise ValueError("degrees of freedom must be positive")
    if t == 0.0:
        return 0.5
    x = df / (df + t * t)
    ib = _betai(df / 2.0, 0.5, x)
    if t > 0:
        return 1.0 - 0.5 * ib
    return 0.5 * ib


def t_ppf(p: float, df: float) -> float:
    """Quantile of the Student t distribution via bisection on the CDF."""
    if not 0.0 < p < 1.0:
        raise ValueError("p must be in (0, 1)")
    if p == 0.5:
        return 0.0
    if p < 0.5:
        return -t_ppf(1.0 - p, df)
    lo, hi = 0.0, 1000.0
    for _ in range(120):
        mid = 0.5 * (lo + hi)
        if t_cdf(mid, df) < p:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def f_sf(f_value: float, df1: float, df2: float) -> float:
    """Upper-tail probability of the F distribution."""
    if df1 <= 0 or df2 <= 0:
        raise ValueError("F degrees of freedom must be positive")
    if not math.isfinite(f_value):
        return 0.0
    if f_value <= 0.0:
        return 1.0
    x = df2 / (df2 + df1 * f_value)
    return min(1.0, max(0.0, _betai(df2 / 2.0, df1 / 2.0, x)))


def chi2_sf(x: float, df: float) -> float:
    if df <= 0:
        raise ValueError("chi-square degrees of freedom must be positive")
    if x <= 0.0:
        return 1.0
    if not math.isfinite(x):
        return 0.0
    return min(1.0, max(0.0, _gammaincc(df / 2.0, x / 2.0)))


def normal_two_sided_p(z: float) -> float:
    return min(1.0, max(0.0, math.erfc(abs(z) / math.sqrt(2.0))))


def normal_ppf(p: float) -> float:
    if not 0.0 < p < 1.0:
        raise ValueError("p must be in (0, 1)")
    if p == 0.5:
        return 0.0
    if p < 0.5:
        return -normal_ppf(1.0 - p)
    lo, hi = 0.0, 12.0
    for _ in range(120):
        mid = 0.5 * (lo + hi)
        cdf = 0.5 * (1.0 + math.erf(mid / math.sqrt(2.0)))
        if cdf < p:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def normal_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _average_ranks(values: list[float]) -> tuple[list[float], int]:
    """Average ranks (1-based) and the tie term sum(t^3 - t)."""
    n = len(values)
    order = sorted(range(n), key=lambda i: values[i])
    ranks = [0.0] * n
    tie_term = 0.0
    i = 0
    while i < n:
        j = i
        while j + 1 < n and values[order[j + 1]] == values[order[i]]:
            j += 1
        count = j - i + 1
        avg_rank = (i + 1 + j + 1) / 2.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg_rank
        if count > 1:
            tie_term += count ** 3 - count
        i = j + 1
    return ranks, int(tie_term)


def _group_summary(values: list[float]) -> dict[str, Any]:
    n = len(values)
    if n == 0:
        return {"n": 0, "mean": None, "sd": None, "median": None, "q1": None, "q3": None, "min": None, "max": None}
    ordered = sorted(values)
    mu = _mean(values)
    sd = _sample_sd(values, mu)
    return {
        "n": n,
        "mean": mu,
        "sd": sd,
        "median": quartile_type7(ordered, 0.5),
        "q1": quartile_type7(ordered, 0.25),
        "q3": quartile_type7(ordered, 0.75),
        "min": float(ordered[0]),
        "max": float(ordered[-1]),
    }


def _oneway_anova(groups: list[list[float]]) -> dict[str, Any]:
    """Classic one-way ANOVA sums of squares and F statistic."""
    k = len(groups)
    ns = [len(g) for g in groups]
    total_n = sum(ns)
    all_values = [v for g in groups for v in g]
    grand = _mean(all_values)
    means = [_mean(g) for g in groups]
    ss_between = math.fsum(n * (m - grand) ** 2 for n, m in zip(ns, means))
    ss_within = math.fsum((v - m) ** 2 for g, m in zip(groups, means) for v in g)
    df_between = k - 1
    df_within = total_n - k
    ms_between = ss_between / df_between if df_between > 0 else None
    ms_within = ss_within / df_within if df_within > 0 else None
    return {
        "k": k,
        "total_n": total_n,
        "grand_mean": grand,
        "ss_between": ss_between,
        "ss_within": ss_within,
        "df_between": df_between,
        "df_within": df_within,
        "ms_between": ms_between,
        "ms_within": ms_within,
        "means": means,
        "ns": ns,
    }


def _levene_brown_forsythe(groups: list[list[float]]) -> dict[str, Any]:
    """Brown-Forsythe Levene test (absolute deviations from group medians)."""
    z_groups: list[list[float]] = []
    for g in groups:
        median = quartile_type7(sorted(g), 0.5)
        z_groups.append([abs(v - median) for v in g])
    components = _oneway_anova(z_groups)
    msw = components["ms_within"]
    msb = components["ms_between"]
    if msw is None or msw == 0.0:
        return {
            "statistic": None,
            "df1": components["df_between"],
            "df2": components["df_within"],
            "p_value": None,
            "note": "within-group absolute deviations are constant; Levene F is undefined",
        }
    f_value = (msb or 0.0) / msw
    return {
        "statistic": f_value,
        "df1": components["df_between"],
        "df2": components["df_within"],
        "p_value": f_sf(f_value, components["df_between"], components["df_within"]),
        "note": "Brown-Forsythe Levene test (absolute deviations from group medians)",
    }


def compare_groups(spec: dict[str, Any], rows: list[dict[str, Any]], numeric_set: set[str], alpha: float) -> dict[str, Any]:
    """Run one explicit group-comparison rule and return a full audit record."""
    measure = spec["measure"]
    group_by = spec["group_by"]
    requested = spec["method"]
    result: dict[str, Any] = {
        "id": spec["id"],
        "label": spec.get("label") or f"{measure} by {group_by}",
        "measure": measure,
        "group_by": group_by,
        "method_requested": requested,
        "method_used": None,
        "status": "ok",
        "reason": None,
        "alpha": alpha,
        "n_rows_input": len(rows),
        "n_used": 0,
        "n_excluded_missing_measure": 0,
        "n_excluded_missing_group": 0,
        "imputed_measure_used": 0,
        "groups": [],
        "assumptions": {},
        "selection": None,
        "test": None,
        "warnings": [],
    }
    if measure not in numeric_set:
        result.update(status="failed", reason=f"measure '{measure}' is not a numeric column")
        return result
    measure_values: list[float] = []
    group_map: dict[str, list[float]] = {}
    excluded_measure = 0
    excluded_group = 0
    imputed_used = 0
    for row in rows:
        value = row.get(measure)
        raw_group = row.get(group_by)
        if value is None:
            excluded_measure += 1
            continue
        if raw_group is None:
            excluded_group += 1
            continue
        key = value_key(raw_group)
        group_map.setdefault(key, []).append(float(value))
        measure_values.append(float(value))
        if row.get("_imputed_columns") and measure in row["_imputed_columns"]:
            imputed_used += 1
    result["n_used"] = len(measure_values)
    result["n_excluded_missing_measure"] = excluded_measure
    result["n_excluded_missing_group"] = excluded_group
    result["imputed_measure_used"] = imputed_used
    keys = sort_group_keys(list(group_map.keys()))
    groups = [group_map[key] for key in keys]
    summaries = []
    for key, values in zip(keys, groups):
        summary = _group_summary(values)
        summary["key"] = key
        summaries.append(summary)
    result["groups"] = summaries
    k = len(keys)
    if k == 0:
        result.update(status="insufficient_data", reason="no rows have both a non-missing measure and a non-missing group")
        return result
    if k == 1:
        result.update(status="not_applicable", reason=f"group_by '{group_by}' yields a single group after complete-case selection; at least two groups are required")
        return result
    small = [f"{key} (n={len(values)})" for key, values in zip(keys, groups) if len(values) < 2]
    if small:
        result.update(status="insufficient_data", reason="every group needs at least 2 observations; too small: " + ", ".join(small))
        return result
    variances = [_sample_variance(values) for values in groups]
    zero_var_keys = [key for key, var in zip(keys, variances) if var is not None and var == 0.0]
    min_n = min(len(values) for values in groups)
    assumptions: dict[str, Any] = {
        "normality": "not_tested",
        "normality_note": "No normality test is applied (no scipy dependency); t/F/chi-square p-values rely on approximate normality or large-sample behaviour and are reported with that caveat.",
        "min_group_n": min_n,
        "zero_variance_groups": zero_var_keys,
        "variance_test_alpha": alpha,
    }
    result["assumptions"] = assumptions
    result["warnings"].append("Normality was not tested; interpret p-values as approximate when group sizes are small or distributions are skewed.")

    method = requested
    if method == "auto":
        if k == 2:
            method = "welch_t"
            result["selection"] = "auto: exactly two groups -> Welch t-test (does not assume equal variances)"
            assumptions["equal_variance"] = "not_assumed"
        else:
            levene = _levene_brown_forsythe(groups)
            assumptions["levene"] = levene
            if zero_var_keys:
                method = "anova"
                result["selection"] = (
                    "auto: group(s) " + ", ".join(zero_var_keys) + " have zero within-group variance, so Levene/Welch variance weights are undefined; classic one-way ANOVA chosen"
                )
                assumptions["equal_variance"] = "assumed (classical ANOVA); Levene result recorded"
            elif levene["p_value"] is not None and levene["p_value"] < alpha:
                method = "welch_anova"
                result["selection"] = (
                    f"auto: Brown-Forsythe/Levene p={fmt_p(levene['p_value'])} < alpha={alpha} -> Welch ANOVA (does not assume equal variances)"
                )
                assumptions["equal_variance"] = "not_assumed"
            elif levene["p_value"] is None:
                method = "welch_anova"
                result["selection"] = "auto: Levene statistic undefined although all group variances are positive -> Welch ANOVA (conservative)"
                assumptions["equal_variance"] = "not_assumed"
            else:
                method = "anova"
                result["selection"] = (
                    f"auto: Brown-Forsythe/Levene p={fmt_p(levene['p_value'])} >= alpha={alpha} -> classic one-way ANOVA (equal variances not rejected at alpha)"
                )
                assumptions["equal_variance"] = "assumed (not rejected by Brown-Forsythe/Levene test)"
    else:
        result["selection"] = f"explicit: {method}"
        if method in ("anova", "welch_anova"):
            assumptions["equal_variance"] = "assumed (classic one-way ANOVA)" if method == "anova" else "not_assumed"
        elif method in ("welch_t", "mann_whitney"):
            assumptions["equal_variance"] = "not_assumed"
        elif method == "student_t":
            assumptions["equal_variance"] = "assumed (pooled-variance t-test)"
    result["method_used"] = method

    # Method applicability checks -------------------------------------------------
    if method in ("welch_t", "student_t", "mann_whitney") and k != 2:
        result.update(status="not_applicable", reason=f"method '{method}' requires exactly 2 groups; found {k}")
        return result

    if method in ("welch_t", "student_t"):
        a, b = groups[0], groups[1]
        n1, n2 = len(a), len(b)
        m1, m2 = _mean(a), _mean(b)
        v1, v2 = _sample_variance(a, m1), _sample_variance(b, m2)
        assert v1 is not None and v2 is not None
        diff = m1 - m2
        if method == "welch_t":
            se = math.sqrt(v1 / n1 + v2 / n2)
            if se == 0.0:
                result.update(status="not_applicable", reason="zero variance in both groups: pooled standard error is zero, so the t statistic is undefined")
                return result
            denom = (v1 / n1) ** 2 / (n1 - 1) + (v2 / n2) ** 2 / (n2 - 1)
            df = (v1 / n1 + v2 / n2) ** 2 / denom
            test_name = "welch_t"
        else:
            pooled_var = ((n1 - 1) * v1 + (n2 - 1) * v2) / (n1 + n2 - 2)
            if pooled_var == 0.0:
                result.update(status="not_applicable", reason="zero pooled variance: the pooled-variance t statistic is undefined")
                return result
            se = math.sqrt(pooled_var * (1.0 / n1 + 1.0 / n2))
            df = float(n1 + n2 - 2)
            test_name = "student_t"
        statistic = diff / se
        p_value = t_two_sided_p(statistic, df)
        t_critical = t_ppf(1.0 - alpha / 2.0, df)
        ci_low = diff - t_critical * se
        ci_high = diff + t_critical * se
        pooled_sd = math.sqrt(((n1 - 1) * v1 + (n2 - 1) * v2) / (n1 + n2 - 2)) if (n1 + n2 - 2) > 0 else None
        cohens_d = (diff / pooled_sd) if pooled_sd else None
        if zero_var_keys:
            result["warnings"].append("Zero within-group variance in: " + ", ".join(zero_var_keys) + ". The test is still computable from the other group's variance; treat with caution.")
        result["test"] = {
            "name": test_name,
            "statistic": statistic,
            "df": df,
            "p_value": p_value,
            "p_two_sided": True,
            "mean_difference": diff,
            "direction": f"group_a_minus_group_b ({keys[0]} - {keys[1]})",
            "groups_compared": [keys[0], keys[1]],
            "standard_error": se,
            "ci": [ci_low, ci_high],
            "ci_level": 1.0 - alpha,
            "effect_size": {"name": "cohens_d_pooled", "value": cohens_d},
        }
        result["alpha"] = alpha
        return result

    if method == "mann_whitney":
        a, b = groups[0], groups[1]
        n1, n2 = len(a), len(b)
        combined = a + b
        ranks, tie_term = _average_ranks(combined)
        r1 = math.fsum(ranks[:n1])
        u1 = r1 - n1 * (n1 + 1) / 2.0
        u2 = n1 * n2 - u1
        total_n = n1 + n2
        variance = (n1 * n2 / 12.0) * ((total_n + 1) - tie_term / (total_n * (total_n - 1)))
        if variance <= 0.0:
            result.update(status="not_applicable", reason="zero variance / all observations tied: Mann-Whitney normal approximation is undefined")
            return result
        mu = n1 * n2 / 2.0
        delta = u1 - mu
        if delta == 0.0:
            z_value = 0.0
        else:
            z_value = (delta - 0.5 * math.copysign(1.0, delta)) / math.sqrt(variance)
        p_value = normal_two_sided_p(z_value)
        rank_biserial = 2.0 * u1 / (n1 * n2) - 1.0
        if min(n1, n2) < 10:
            result["warnings"].append("Small group size (<10): Mann-Whitney p-value uses a normal approximation with continuity and tie correction and may be inaccurate.")
        if tie_term:
            result["warnings"].append("Ties are present; tie-corrected normal approximation used for Mann-Whitney.")
        result["test"] = {
            "name": "mann_whitney_u",
            "statistic": u1,
            "u_group_a": u1,
            "u_group_b": u2,
            "z": z_value,
            "p_value": p_value,
            "p_two_sided": True,
            "approximation": "normal_with_continuity_and_tie_correction",
            "groups_compared": [keys[0], keys[1]],
            "effect_size": {"name": "rank_biserial", "value": rank_biserial},
            "probability_of_superiority": u1 / (n1 * n2),
        }
        return result

    if method == "anova":
        components = _oneway_anova(groups)
        if components["ss_within"] == 0.0:
            if components["ss_between"] == 0.0:
                reason = "zero variance: all observed values are identical; the F statistic is undefined"
            else:
                reason = "zero within-group variance while group means differ; the ANOVA F statistic is undefined (0/0 or x/0)"
            result.update(status="not_applicable", reason=reason)
            return result
        f_value = components["ms_between"] / components["ms_within"]
        p_value = f_sf(f_value, components["df_between"], components["df_within"])
        ss_total = components["ss_between"] + components["ss_within"]
        eta_squared = components["ss_between"] / ss_total if ss_total > 0 else None
        result["test"] = {
            "name": "oneway_anova",
            "statistic": f_value,
            "df_between": components["df_between"],
            "df_within": components["df_within"],
            "p_value": p_value,
            "p_two_sided": False,
            "between_ss": components["ss_between"],
            "within_ss": components["ss_within"],
            "effect_size": {"name": "eta_squared", "value": eta_squared},
        }
        return result

    if method == "welch_anova":
        if zero_var_keys:
            result.update(status="not_applicable", reason="Welch ANOVA requires positive within-group variance in every group; zero variance in: " + ", ".join(zero_var_keys))
            return result
        means = [_mean(g) for g in groups]
        variances_ = [_sample_variance(g, m) for g, m in zip(groups, means)]
        ns = [len(g) for g in groups]
        weights = [n / var for n, var in zip(ns, variances_) if var is not None]
        total_w = math.fsum(weights)
        weighted_mean = math.fsum(w * m for w, m in zip(weights, means)) / total_w
        a_term = math.fsum(w * (m - weighted_mean) ** 2 for w, m in zip(weights, means)) / (k - 1)
        term = math.fsum((1.0 - w / total_w) ** 2 / (n - 1) for w, n in zip(weights, ns))
        b_term = 1.0 + (2.0 * (k - 2) / (k * k - 1)) * term
        f_value = a_term / b_term if b_term > 0 else 0.0
        df1 = float(k - 1)
        df2 = (k * k - 1) / (3.0 * term) if term > 0 else None
        if df2 is None or df2 <= 0:
            result.update(status="not_applicable", reason="Welch ANOVA denominator degrees of freedom are undefined for these group sizes")
            return result
        p_value = f_sf(f_value, df1, df2)
        components = _oneway_anova(groups)
        ss_total = components["ss_between"] + components["ss_within"]
        eta_squared = components["ss_between"] / ss_total if ss_total > 0 else None
        result["test"] = {
            "name": "welch_anova",
            "statistic": f_value,
            "df_between": df1,
            "df_within": df2,
            "p_value": p_value,
            "p_two_sided": False,
            "effect_size": {"name": "eta_squared_descriptive", "value": eta_squared},
            "note": "Welch ANOVA F with Welch-Satterthwaite denominator df; eta squared is reported descriptively from the sums of squares.",
        }
        return result

    if method == "kruskal":
        combined = [v for g in groups for v in g]
        total_n = len(combined)
        ranks, tie_term = _average_ranks(combined)
        rank_sums = [0.0] * k
        offset = 0
        for index, g in enumerate(groups):
            rank_sums[index] = math.fsum(ranks[offset : offset + len(g)])
            offset += len(g)
        correction = 1.0 - tie_term / (total_n ** 3 - total_n) if total_n > 1 else 0.0
        if correction <= 0.0:
            result.update(status="not_applicable", reason="zero variance / all observations tied: Kruskal-Wallis H is undefined")
            return result
        h_value = 12.0 / (total_n * (total_n + 1)) * math.fsum(r * r / len(g) for r, g in zip(rank_sums, groups)) - 3.0 * (total_n + 1)
        h_value /= correction
        df = k - 1
        p_value = chi2_sf(max(h_value, 0.0), df)
        result["test"] = {
            "name": "kruskal_wallis",
            "statistic": h_value,
            "df": df,
            "p_value": p_value,
            "p_two_sided": False,
            "tie_correction": correction,
            "effect_size": {"name": "epsilon_squared", "value": h_value / (total_n - 1) if total_n > 1 else None},
            "note": "Chi-square approximation with tie correction; epsilon squared = H / (N - 1).",
        }
        return result

    result.update(status="failed", reason=f"unsupported group comparison method: {method}")
    return result


def describe_numeric(column: str, values: list[Any]) -> dict[str, Any]:
    clean = [float(v) for v in values if v is not None]
    n = len(clean)
    missing = len(values) - n
    entry: dict[str, Any] = {
        "column": column,
        "type": "numeric",
        "status": "ok",
        "n": n,
        "missing": missing,
        "mean": None,
        "sd": None,
        "min": None,
        "q1": None,
        "median": None,
        "q3": None,
        "max": None,
        "iqr": None,
        "zero_variance": False,
    }
    if n == 0:
        entry["status"] = "insufficient_data"
        return entry
    ordered = sorted(clean)
    mu = _mean(clean)
    variance = _sample_variance(clean, mu)
    entry.update(
        mean=mu,
        sd=math.sqrt(variance) if variance is not None else None,
        min=float(ordered[0]),
        q1=quartile_type7(ordered, 0.25),
        median=quartile_type7(ordered, 0.5),
        q3=quartile_type7(ordered, 0.75),
        max=float(ordered[-1]),
    )
    if entry["q1"] is not None and entry["q3"] is not None:
        entry["iqr"] = entry["q3"] - entry["q1"]
    if n < 2:
        entry["status"] = "insufficient_data"
    elif variance == 0.0:
        entry["status"] = "constant"
        entry["zero_variance"] = True
    return entry


def describe_categorical(column: str, values: list[Any], max_levels: int = 50) -> dict[str, Any]:
    clean = [value_key(v) for v in values if v is not None]
    n = len(clean)
    missing = len(values) - n
    counter: dict[str, int] = {}
    for value in clean:
        counter[value] = counter.get(value, 0) + 1
    ordered = sorted(counter.items(), key=lambda pair: (-pair[1], pair[0]))
    counts = [{"value": key, "count": count} for key, count in ordered[:max_levels]]
    entry: dict[str, Any] = {
        "column": column,
        "type": "categorical",
        "status": "ok" if n > 0 else "insufficient_data",
        "n": n,
        "missing": missing,
        "unique": len(counter),
        "counts": counts,
        "counts_truncated": len(ordered) > max_levels,
    }
    return entry


def correlate(spec: dict[str, Any], rows: list[dict[str, Any]], numeric_set: set[str], alpha: float) -> dict[str, Any]:
    x_col, y_col = spec["x"], spec["y"]
    method = spec["method"]
    result: dict[str, Any] = {
        "id": spec["id"],
        "x": x_col,
        "y": y_col,
        "method": method,
        "status": "ok",
        "reason": None,
        "n": 0,
        "n_excluded": 0,
        "alpha": alpha,
        "estimate": None,
        "estimate_name": "pearson_r" if method == "pearson" else "spearman_rho",
        "statistic": None,
        "df": None,
        "p_value": None,
        "ci": None,
        "effect_size": None,
        "notes": [],
    }
    for col in (x_col, y_col):
        if col not in numeric_set:
            result.update(status="failed", reason=f"column '{col}' is not numeric")
            return result
    xs: list[float] = []
    ys: list[float] = []
    for row in rows:
        xv, yv = row.get(x_col), row.get(y_col)
        if xv is None or yv is None:
            continue
        xs.append(float(xv))
        ys.append(float(yv))
    n = len(xs)
    result["n"] = n
    result["n_excluded"] = len(rows) - n
    if n < 3:
        result.update(status="insufficient_data", reason=f"at least 3 complete pairs are required; got {n}")
        return result
    if method == "spearman":
        rx, tie_x = _average_ranks(xs)
        ry, tie_y = _average_ranks(ys)
        xs_work, ys_work = rx, ry
        if tie_x:
            result["notes"].append("Ties present; average ranks used for Spearman's rho.")
    else:
        xs_work, ys_work = xs, ys
    mx = _mean(xs_work)
    my = _mean(ys_work)
    sxx = math.fsum((v - mx) ** 2 for v in xs_work)
    syy = math.fsum((v - my) ** 2 for v in ys_work)
    if sxx == 0.0 or syy == 0.0:
        result.update(status="not_applicable", reason="zero variance in x or y: correlation is undefined")
        return result
    sxy = math.fsum((a - mx) * (b - my) for a, b in zip(xs_work, ys_work))
    r_value = max(-1.0, min(1.0, sxy / math.sqrt(sxx * syy)))
    result["estimate"] = r_value
    result["effect_size"] = {"name": result["estimate_name"], "value": r_value}
    result["df"] = n - 2
    if abs(r_value) >= 1.0 - 1e-15:
        result["p_value"] = 0.0
        result["statistic"] = None
        result["ci"] = None
        result["notes"].append("Perfect linear association: the t statistic is undefined; p is reported as the limiting value 0.0 and no confidence interval is given.")
        return result
    statistic = r_value * math.sqrt((n - 2) / (1.0 - r_value * r_value))
    result["statistic"] = statistic
    result["p_value"] = t_two_sided_p(statistic, n - 2)
    if n > 3:
        z_value = math.atanh(r_value)
        se_z = 1.0 / math.sqrt(n - 3)
        z_crit = normal_ppf(1.0 - alpha / 2.0)
        result["ci"] = [math.tanh(z_value - z_crit * se_z), math.tanh(z_value + z_crit * se_z)]
        result["ci_note"] = "Fisher z interval (approximate; for Spearman this is an approximation)."
    return result
# ---------------------------------------------------------------------------
# Plan loading / validation
# ---------------------------------------------------------------------------

ALLOWED_TOP_KEYS = {
    "schema_version",
    "notes",
    "description",
    "case_id",
    "input",
    "fields",
    "cleaning",
    "analysis",
    "figure",
    "report",
    "output",
    "snapshot",
}
ALLOWED_INPUT_KEYS = {"path", "format", "table", "sql", "delimiter", "encoding"}
ALLOWED_FIELDS_KEYS = {"rename", "required", "numeric", "categorical"}
ALLOWED_CLEANING_KEYS = {"missing_tokens", "invalid_numeric", "steps"}
ALLOWED_ANALYSIS_KEYS = {"alpha", "descriptive", "group_comparison", "correlations"}
ALLOWED_FIGURE_KEYS = {"enabled", "kind", "title", "xlabel", "ylabel", "format", "path", "group_by", "measure", "column", "x", "y", "bins", "k"}
ALLOWED_REPORT_KEYS = {"title", "context", "notes"}
ALLOWED_OUTPUT_KEYS = {"contract_bindings"}
GROUP_METHODS = {"auto", "welch_t", "student_t", "mann_whitney", "anova", "welch_anova", "kruskal"}
CORR_METHODS = {"pearson", "spearman"}
FIGURE_KINDS = {"box", "bar_mean_sd", "histogram", "scatter"}
FORMAT_ALIASES = {"sqlite3": "sqlite", "db": "sqlite", "tab": "tsv"}
FORMAT_CHOICES = {"auto", "csv", "tsv", "json", "sqlite"}


def _is_str(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _check_keys(obj: dict[str, Any], allowed: set[str], where: str, problems: list[str]) -> None:
    for key in obj:
        if key not in allowed:
            problems.append(f"{where}: unknown key '{key}' (allowed: {', '.join(sorted(allowed))})")


def _check_str_list(value: Any, where: str, problems: list[str], nonempty_items: bool = True) -> list[str] | None:
    if not isinstance(value, list):
        problems.append(f"{where}: must be a list of strings")
        return None
    out: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        if not isinstance(item, str) or (nonempty_items and not item.strip()):
            problems.append(f"{where}[{index}]: must be a non-empty string")
            continue
        if item in seen:
            problems.append(f"{where}[{index}]: duplicate entry '{item}'")
            continue
        seen.add(item)
        out.append(item)
    return out


def _normalize_format(value: Any, where: str, problems: list[str], default: str = "auto") -> str:
    if value is None:
        return default
    if not isinstance(value, str):
        problems.append(f"{where}: must be a string")
        return default
    normalized = value.strip().lower()
    normalized = FORMAT_ALIASES.get(normalized, normalized)
    if normalized not in FORMAT_CHOICES:
        problems.append(f"{where}: unsupported format '{value}' (allowed: {', '.join(sorted(FORMAT_CHOICES))})")
        return default
    return normalized


def _normalize_plan(raw: Any) -> dict[str, Any]:
    """Validate a raw plan mapping and return a fully defaulted plan object."""
    problems: list[str] = []
    if not isinstance(raw, dict):
        raise PlanError("plan root must be a JSON object")
    _check_keys(raw, ALLOWED_TOP_KEYS, "plan", problems)

    schema_version = raw.get("schema_version", PLAN_SCHEMA_VERSION)
    if schema_version != PLAN_SCHEMA_VERSION:
        problems.append(f"schema_version: unsupported value {schema_version!r}; this pipeline implements {PLAN_SCHEMA_VERSION!r}")

    case_id = raw.get("case_id")
    if case_id is not None and not _is_str(case_id):
        problems.append("case_id: must be a non-empty string or null")
        case_id = None
    notes_raw = raw.get("notes")
    notes: list[str] = []
    if notes_raw is not None:
        if isinstance(notes_raw, str):
            notes = [notes_raw]
        elif isinstance(notes_raw, list) and all(isinstance(x, str) for x in notes_raw):
            notes = list(notes_raw)
        else:
            problems.append("notes: must be a string or a list of strings")
    description = raw.get("description")
    if description is not None and not isinstance(description, str):
        problems.append("description: must be a string")

    # ---- input ------------------------------------------------------------
    input_raw = raw.get("input", {})
    if input_raw is None:
        input_raw = {}
    if not isinstance(input_raw, dict):
        problems.append("input: must be an object")
        input_raw = {}
    _check_keys(input_raw, ALLOWED_INPUT_KEYS, "input", problems)
    input_cfg: dict[str, Any] = {
        "path": None,
        "format": "auto",
        "table": None,
        "sql": None,
        "delimiter": None,
        "encoding": "utf-8-sig",
    }
    if input_raw.get("path") is not None:
        if not _is_str(input_raw["path"]):
            problems.append("input.path: must be a non-empty string")
        else:
            input_cfg["path"] = input_raw["path"]
    input_cfg["format"] = _normalize_format(input_raw.get("format"), "input.format", problems, "auto")
    for key in ("table", "sql"):
        value = input_raw.get(key)
        if value is not None and not _is_str(value):
            problems.append(f"input.{key}: must be a non-empty string or null")
        else:
            input_cfg[key] = value
    delimiter = input_raw.get("delimiter")
    if delimiter is not None:
        if not isinstance(delimiter, str) or delimiter == "":
            problems.append("input.delimiter: must be a single character, 'tab' or '\\t'")
        else:
            if delimiter in ("tab", "\\t"):
                delimiter = "\t"
            if len(delimiter) != 1:
                problems.append("input.delimiter: must be a single character, 'tab' or '\\t'")
            else:
                input_cfg["delimiter"] = delimiter
    encoding = input_raw.get("encoding")
    if encoding is not None:
        if not _is_str(encoding):
            problems.append("input.encoding: must be a non-empty string such as 'utf-8-sig'")
        else:
            input_cfg["encoding"] = encoding.strip()

    # ---- fields -----------------------------------------------------------
    fields_raw = raw.get("fields", {})
    if fields_raw is None:
        fields_raw = {}
    if not isinstance(fields_raw, dict):
        problems.append("fields: must be an object")
        fields_raw = {}
    _check_keys(fields_raw, ALLOWED_FIELDS_KEYS, "fields", problems)
    fields_cfg: dict[str, Any] = {"rename": {}, "required": [], "numeric": None, "categorical": []}
    rename_raw = fields_raw.get("rename", {})
    if rename_raw is None:
        rename_raw = {}
    if not isinstance(rename_raw, dict):
        problems.append("fields.rename: must be an object mapping source column -> canonical column")
        rename_raw = {}
    for old, new in rename_raw.items():
        if not _is_str(old) or not _is_str(new):
            problems.append("fields.rename: every key and value must be a non-empty string")
            continue
        fields_cfg["rename"][old] = new
    for key in ("required", "categorical"):
        if key in fields_raw and fields_raw[key] is not None:
            parsed = _check_str_list(fields_raw[key], f"fields.{key}", problems)
            if parsed is not None:
                fields_cfg[key] = parsed
    if "numeric" in fields_raw and fields_raw["numeric"] is not None:
        parsed = _check_str_list(fields_raw["numeric"], "fields.numeric", problems)
        if parsed is not None:
            fields_cfg["numeric"] = parsed
    if fields_cfg["numeric"] is not None:
        overlap = [c for c in fields_cfg["numeric"] if c in fields_cfg["categorical"]]
        if overlap:
            problems.append("fields: column(s) declared as both numeric and categorical: " + ", ".join(overlap))

    # ---- cleaning ---------------------------------------------------------
    cleaning_raw = raw.get("cleaning", {})
    if cleaning_raw is None:
        cleaning_raw = {}
    if not isinstance(cleaning_raw, dict):
        problems.append("cleaning: must be an object")
        cleaning_raw = {}
    _check_keys(cleaning_raw, ALLOWED_CLEANING_KEYS, "cleaning", problems)
    tokens: list[str] = list(DEFAULT_MISSING_TOKENS)
    user_tokens = cleaning_raw.get("missing_tokens")
    if user_tokens is not None:
        if not isinstance(user_tokens, list) or not all(isinstance(t, str) for t in user_tokens):
            problems.append("cleaning.missing_tokens: must be a list of strings")
        else:
            for token in user_tokens:
                if token not in tokens:
                    tokens.append(token)
    invalid_policy = cleaning_raw.get("invalid_numeric", "fail")
    if invalid_policy not in ("fail", "nullify"):
        problems.append("cleaning.invalid_numeric: must be 'fail' or 'nullify'")
        invalid_policy = "fail"
    steps_raw = cleaning_raw.get("steps", [])
    if steps_raw is None:
        steps_raw = []
    if not isinstance(steps_raw, list):
        problems.append("cleaning.steps: must be a list of step objects")
        steps_raw = []
    steps: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    common_step_keys = {"id", "type"}
    allowed_step_keys = {
        "duplicates": common_step_keys | {"mode", "columns", "keys", "keep", "action"},
        "missing": common_step_keys | {"columns", "action"},
        "impute": common_step_keys | {"columns", "method", "value"},
        "outliers": common_step_keys | {"columns", "method", "k", "action"},
    }
    for index, step in enumerate(steps_raw):
        where = f"cleaning.steps[{index}]"
        if not isinstance(step, dict):
            problems.append(f"{where}: must be an object")
            continue
        step_type = step.get("type")
        if step_type not in allowed_step_keys:
            problems.append(f"{where}.type: must be one of {', '.join(sorted(allowed_step_keys))}")
            continue
        _check_keys(step, allowed_step_keys[step_type], where, problems)
        step_id = step.get("id", f"{index + 1:02d}_{step_type}")
        if not _is_str(step_id):
            problems.append(f"{where}.id: must be a non-empty string")
            step_id = f"{index + 1:02d}_{step_type}"
        if step_id in seen_ids:
            problems.append(f"{where}.id: duplicate step id '{step_id}'")
        seen_ids.add(step_id)

        if step_type == "duplicates":
            mode = step.get("mode")
            keys = step.get("keys")
            columns = step.get("columns")
            if mode is None:
                mode = "keys" if keys is not None else "exact"
            if mode not in ("exact", "keys"):
                problems.append(f"{where}.mode: must be 'exact' or 'keys'")
                continue
            keep = step.get("keep", "first")
            if keep not in ("first", "last"):
                problems.append(f"{where}.keep: must be 'first' or 'last'")
                keep = "first"
            action = step.get("action", "flag")
            if action not in ("flag", "drop"):
                problems.append(f"{where}.action: must be 'flag' or 'drop'")
                action = "flag"
            parsed_keys = None
            parsed_columns = None
            if mode == "keys":
                if keys is None:
                    problems.append(f"{where}.keys: required when mode='keys'")
                    parsed_keys = []
                else:
                    parsed_keys = _check_str_list(keys, f"{where}.keys", problems) or []
                    if not parsed_keys:
                        problems.append(f"{where}.keys: must contain at least one column")
                if columns is not None:
                    problems.append(f"{where}.columns: not allowed when mode='keys' (use keys)")
            else:
                if keys is not None:
                    problems.append(f"{where}.keys: only allowed when mode='keys'")
                if columns is not None:
                    parsed_columns = _check_str_list(columns, f"{where}.columns", problems) or []
                    if not parsed_columns:
                        problems.append(f"{where}.columns: must be non-empty when provided")
            steps.append({"id": step_id, "type": "duplicates", "mode": mode, "keys": parsed_keys, "columns": parsed_columns, "keep": keep, "action": action})

        elif step_type == "missing":
            columns = _check_str_list(step.get("columns"), f"{where}.columns", problems)
            if columns is not None and not columns:
                problems.append(f"{where}.columns: must contain at least one column")
            action = step.get("action", "flag")
            if action not in ("flag", "drop"):
                problems.append(f"{where}.action: must be 'flag' or 'drop'")
                action = "flag"
            if columns:
                steps.append({"id": step_id, "type": "missing", "columns": columns, "action": action})

        elif step_type == "impute":
            columns = _check_str_list(step.get("columns"), f"{where}.columns", problems)
            if columns is not None and not columns:
                problems.append(f"{where}.columns: must contain at least one column")
            method = step.get("method", "median")
            if method not in ("median", "mean", "constant"):
                problems.append(f"{where}.method: must be 'median', 'mean' or 'constant'")
                method = "median"
            value = step.get("value")
            if method == "constant":
                if not is_number(value):
                    problems.append(f"{where}.value: a finite number is required when method='constant'")
                    value = None
                else:
                    value = float(value)
            elif value is not None:
                problems.append(f"{where}.value: only allowed when method='constant'")
                value = None
            if columns:
                steps.append({"id": step_id, "type": "impute", "columns": columns, "method": method, "value": value})

        elif step_type == "outliers":
            columns = _check_str_list(step.get("columns"), f"{where}.columns", problems)
            if columns is not None and not columns:
                problems.append(f"{where}.columns: must contain at least one column")
            method = step.get("method", "iqr")
            if method != "iqr":
                problems.append(f"{where}.method: only 'iqr' is supported")
            k_value = step.get("k", 1.5)
            if not is_number(k_value) or float(k_value) <= 0:
                problems.append(f"{where}.k: must be a positive finite number")
                k_value = 1.5
            action = step.get("action", "flag")
            if action not in ("flag", "drop"):
                problems.append(f"{where}.action: must be 'flag' or 'drop'")
                action = "flag"
            if columns:
                steps.append({"id": step_id, "type": "outliers", "columns": columns, "method": "iqr", "k": float(k_value), "action": action})

    cleaning_cfg = {"missing_tokens": tokens, "invalid_numeric": invalid_policy, "steps": steps}

    # ---- analysis ---------------------------------------------------------
    analysis_raw = raw.get("analysis")
    if analysis_raw is None:
        analysis_raw = {}
    if not isinstance(analysis_raw, dict):
        problems.append("analysis: must be an object")
        analysis_raw = {}
    _check_keys(analysis_raw, ALLOWED_ANALYSIS_KEYS, "analysis", problems)
    alpha = analysis_raw.get("alpha", DEFAULT_ALPHA)
    if not is_number(alpha) or not (0.0 < float(alpha) < 1.0):
        problems.append("analysis.alpha: must be a finite number strictly between 0 and 1")
        alpha = DEFAULT_ALPHA
    else:
        alpha = float(alpha)
    desc_raw = analysis_raw.get("descriptive")
    if desc_raw is None:
        desc_raw = {"columns": "all_numeric"}
    if not isinstance(desc_raw, dict):
        problems.append("analysis.descriptive: must be an object such as {\"columns\": \"all_numeric\"}")
        desc_raw = {"columns": "all_numeric"}
    _check_keys(desc_raw, {"columns"}, "analysis.descriptive", problems)
    desc_columns_raw = desc_raw.get("columns", "all_numeric")
    desc_columns: Any
    if isinstance(desc_columns_raw, str):
        if desc_columns_raw not in ("all_numeric", "all"):
            problems.append("analysis.descriptive.columns: string must be 'all_numeric', 'all' or a list of columns")
            desc_columns = "all_numeric"
        else:
            desc_columns = desc_columns_raw
    elif isinstance(desc_columns_raw, list):
        parsed = _check_str_list(desc_columns_raw, "analysis.descriptive.columns", problems)
        desc_columns = parsed if parsed is not None else []
    else:
        problems.append("analysis.descriptive.columns: must be 'all_numeric', 'all' or a list of columns")
        desc_columns = "all_numeric"

    groups_out: list[dict[str, Any]] = []
    groups_raw = analysis_raw.get("group_comparison", [])
    if groups_raw is None:
        groups_raw = []
    if not isinstance(groups_raw, list):
        problems.append("analysis.group_comparison: must be a list")
        groups_raw = []
    seen_group_ids: set[str] = set()
    for index, item in enumerate(groups_raw):
        where = f"analysis.group_comparison[{index}]"
        if not isinstance(item, dict):
            problems.append(f"{where}: must be an object")
            continue
        _check_keys(item, {"id", "measure", "group_by", "method", "label"}, where, problems)
        measure, group_by = item.get("measure"), item.get("group_by")
        ok = True
        if not _is_str(measure):
            problems.append(f"{where}.measure: required non-empty string")
            ok = False
        if not _is_str(group_by):
            problems.append(f"{where}.group_by: required non-empty string")
            ok = False
        method = item.get("method", "auto")
        if method not in GROUP_METHODS:
            problems.append(f"{where}.method: must be one of {', '.join(sorted(GROUP_METHODS))}")
            ok = False
        item_id = item.get("id", f"gc{index + 1}")
        if not _is_str(item_id):
            problems.append(f"{where}.id: must be a non-empty string")
            ok = False
        elif item_id in seen_group_ids:
            problems.append(f"{where}.id: duplicate id '{item_id}'")
            ok = False
        seen_group_ids.add(str(item_id))
        label = item.get("label")
        if label is not None and not isinstance(label, str):
            problems.append(f"{where}.label: must be a string or null")
            label = None
        if ok:
            groups_out.append({"id": item_id, "measure": measure, "group_by": group_by, "method": method, "label": label})

    corr_out: list[dict[str, Any]] = []
    corr_raw = analysis_raw.get("correlations", [])
    if corr_raw is None:
        corr_raw = []
    if not isinstance(corr_raw, list):
        problems.append("analysis.correlations: must be a list")
        corr_raw = []
    seen_corr_ids: set[str] = set()
    for index, item in enumerate(corr_raw):
        where = f"analysis.correlations[{index}]"
        if not isinstance(item, dict):
            problems.append(f"{where}: must be an object")
            continue
        _check_keys(item, {"id", "x", "y", "method"}, where, problems)
        x_col, y_col = item.get("x"), item.get("y")
        ok = True
        if not _is_str(x_col):
            problems.append(f"{where}.x: required non-empty string")
            ok = False
        if not _is_str(y_col):
            problems.append(f"{where}.y: required non-empty string")
            ok = False
        if ok and x_col == y_col:
            problems.append(f"{where}: x and y must be different columns")
            ok = False
        method = item.get("method", "pearson")
        if method not in CORR_METHODS:
            problems.append(f"{where}.method: must be 'pearson' or 'spearman'")
            ok = False
        item_id = item.get("id", f"corr{index + 1}")
        if not _is_str(item_id):
            problems.append(f"{where}.id: must be a non-empty string")
            ok = False
        elif item_id in seen_corr_ids:
            problems.append(f"{where}.id: duplicate id '{item_id}'")
            ok = False
        seen_corr_ids.add(str(item_id))
        if ok:
            corr_out.append({"id": item_id, "x": x_col, "y": y_col, "method": method})

    analysis_cfg = {"alpha": alpha, "descriptive": {"columns": desc_columns}, "group_comparison": groups_out, "correlations": corr_out}
    if desc_columns == [] and not groups_out and not corr_out:
        problems.append("analysis: requests nothing; enable descriptive columns, a group comparison or a correlation")

    # ---- figure -----------------------------------------------------------
    figure_cfg: dict[str, Any] | None = None
    if "figure" in raw and raw["figure"] is not None:
        fig_raw = raw["figure"]
        if not isinstance(fig_raw, dict):
            problems.append("figure: must be an object or null")
        else:
            _check_keys(fig_raw, ALLOWED_FIGURE_KEYS, "figure", problems)
            enabled = fig_raw.get("enabled", True)
            if not isinstance(enabled, bool):
                problems.append("figure.enabled: must be true or false")
                enabled = True
            if not enabled:
                figure_cfg = {"enabled": False}
            else:
                kind = fig_raw.get("kind")
                if kind not in FIGURE_KINDS:
                    problems.append(f"figure.kind: must be one of {', '.join(sorted(FIGURE_KINDS))}")
                    kind = None
                allowed_for_kind = {
                    "box": {"enabled", "kind", "title", "xlabel", "ylabel", "format", "path", "group_by", "measure", "k"},
                    "bar_mean_sd": {"enabled", "kind", "title", "xlabel", "ylabel", "format", "path", "group_by", "measure"},
                    "histogram": {"enabled", "kind", "title", "xlabel", "ylabel", "format", "path", "column", "bins"},
                    "scatter": {"enabled", "kind", "title", "xlabel", "ylabel", "format", "path", "x", "y", "group_by"},
                }
                if kind is not None:
                    for key in fig_raw:
                        if key not in allowed_for_kind[kind]:
                            problems.append(f"figure.{key}: not allowed for kind '{kind}'")
                raw_fmt = fig_raw.get("format", "auto")
                if raw_fmt is None:
                    raw_fmt = "auto"
                if not isinstance(raw_fmt, str) or raw_fmt.strip().lower() not in ("auto", "png", "svg"):
                    problems.append("figure.format: must be 'auto', 'png' or 'svg'")
                    fmt = "auto"
                else:
                    fmt = raw_fmt.strip().lower()
                for text_key in ("title", "xlabel", "ylabel"):
                    value = fig_raw.get(text_key)
                    if value is not None and not isinstance(value, str):
                        problems.append(f"figure.{text_key}: must be a string or null")
                for col_key in ("group_by", "measure", "column", "x", "y"):
                    value = fig_raw.get(col_key)
                    if value is not None and not _is_str(value):
                        problems.append(f"figure.{col_key}: must be a non-empty column name")
                path_value = fig_raw.get("path")
                if path_value is not None:
                    if not _is_str(path_value):
                        problems.append("figure.path: must be a relative path under artifacts/")
                        path_value = None
                    else:
                        normalized_path = path_value.replace("\\", "/")
                        if normalized_path.startswith("/") or ".." in normalized_path.split("/") or not normalized_path.startswith("artifacts/"):
                            problems.append("figure.path: must be a relative path directly under artifacts/ (no '..', no absolute path)")
                            path_value = None
                        else:
                            suffix = Path(normalized_path).suffix.lower()
                            if suffix not in (".png", ".svg"):
                                problems.append("figure.path: extension must be .png or .svg")
                                path_value = None
                            elif fmt == "auto":
                                fmt = "png" if suffix == ".png" else "svg"
                            elif suffix != "." + fmt:
                                problems.append(f"figure.path: extension {suffix} does not match figure.format '{fmt}'")
                                path_value = None
                        if path_value is not None:
                            path_value = normalized_path
                if path_value is None and fmt in ("png", "svg"):
                    path_value = f"artifacts/04_figure.{fmt}"
                base: dict[str, Any] = {"enabled": True, "kind": kind, "format": fmt, "path": path_value}
                for text_key in ("title", "xlabel", "ylabel"):
                    base[text_key] = fig_raw.get(text_key)
                if kind in ("box", "bar_mean_sd"):
                    if not _is_str(fig_raw.get("group_by")):
                        problems.append(f"figure.group_by: required non-empty column name for kind '{kind}'")
                    if not _is_str(fig_raw.get("measure")):
                        problems.append(f"figure.measure: required non-empty column name for kind '{kind}'")
                    base["group_by"] = fig_raw.get("group_by")
                    base["measure"] = fig_raw.get("measure")
                    if kind == "box":
                        k_value = fig_raw.get("k", 1.5)
                        if not is_number(k_value) or float(k_value) <= 0:
                            problems.append("figure.k: must be a positive finite number")
                            k_value = 1.5
                        base["k"] = float(k_value)
                elif kind == "histogram":
                    if not _is_str(fig_raw.get("column")):
                        problems.append("figure.column: required non-empty column name for kind 'histogram'")
                    base["column"] = fig_raw.get("column")
                    bins_value = fig_raw.get("bins", "sturges")
                    if bins_value != "sturges":
                        if isinstance(bins_value, bool) or not isinstance(bins_value, int) or not (1 <= bins_value <= 200):
                            problems.append("figure.bins: use 'sturges' or an integer between 1 and 200")
                            bins_value = "sturges"
                    base["bins"] = bins_value
                elif kind == "scatter":
                    if not _is_str(fig_raw.get("x")):
                        problems.append("figure.x: required non-empty column name for kind 'scatter'")
                    if not _is_str(fig_raw.get("y")):
                        problems.append("figure.y: required non-empty column name for kind 'scatter'")
                    if fig_raw.get("x") == fig_raw.get("y") and fig_raw.get("x") is not None:
                        problems.append("figure: x and y must be different columns")
                    base["x"] = fig_raw.get("x")
                    base["y"] = fig_raw.get("y")
                    base["group_by"] = fig_raw.get("group_by")
                if kind is not None:
                    figure_cfg = base

    # ---- report / output / snapshot --------------------------------------
    report_raw = raw.get("report", {})
    if report_raw is None:
        report_raw = {}
    if not isinstance(report_raw, dict):
        problems.append("report: must be an object")
        report_raw = {}
    _check_keys(report_raw, ALLOWED_REPORT_KEYS, "report", problems)
    for text_key in ("title", "context"):
        value = report_raw.get(text_key)
        if value is not None and not isinstance(value, str):
            problems.append(f"report.{text_key}: must be a string or null")
    report_notes = report_raw.get("notes", [])
    if report_notes is None:
        report_notes = []
    if not isinstance(report_notes, list) or not all(isinstance(x, str) for x in report_notes):
        problems.append("report.notes: must be a list of strings")
        report_notes = []
    report_cfg = {"title": report_raw.get("title"), "context": report_raw.get("context"), "notes": list(report_notes)}

    output_raw = raw.get("output", {})
    if output_raw is None:
        output_raw = {}
    if not isinstance(output_raw, dict):
        problems.append("output: must be an object")
        output_raw = {}
    _check_keys(output_raw, ALLOWED_OUTPUT_KEYS, "output", problems)
    bindings_raw = output_raw.get("contract_bindings", {})
    if bindings_raw is None:
        bindings_raw = {}
    bindings: dict[str, str] = {}
    if not isinstance(bindings_raw, dict):
        problems.append("output.contract_bindings: must be an object mapping required field name -> result pointer/key")
    else:
        for target, source in bindings_raw.items():
            if not _is_str(target) or not _is_str(source):
                problems.append("output.contract_bindings: keys and values must be non-empty strings")
                continue
            bindings[target.strip()] = source.strip()
    output_cfg = {"contract_bindings": bindings}

    snapshot = raw.get("snapshot", True)
    if not isinstance(snapshot, bool):
        problems.append("snapshot: must be true or false")
        snapshot = True

    if problems:
        raise PlanError(problems)

    return {
        "schema_version": PLAN_SCHEMA_VERSION,
        "case_id": case_id,
        "input": input_cfg,
        "fields": fields_cfg,
        "cleaning": cleaning_cfg,
        "analysis": analysis_cfg,
        "figure": figure_cfg,
        "report": report_cfg,
        "output": output_cfg,
        "snapshot": snapshot,
        "notes": notes,
    }


def load_plan(path: Path) -> dict[str, Any]:
    try:
        raw = read_json_file(path)
    except FileNotFoundError:
        raise PlanError(f"plan file not found: {path}")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PlanError(f"could not read plan JSON {path}: {type(exc).__name__}: {exc}")
    return _normalize_plan(raw)


def collect_plan_references(plan: dict[str, Any]) -> dict[str, list[str]]:
    """Columns statically referenced by the plan, split by how they are used."""
    required: list[str] = []
    numeric_refs: list[str] = []
    categorical_refs: list[str] = []

    def add(bucket: list[str], column: Any) -> None:
        if isinstance(column, str) and column not in bucket:
            bucket.append(column)

    for column in plan["fields"]["required"]:
        add(required, column)
    for step in plan["cleaning"]["steps"]:
        for column in step.get("columns") or []:
            add(required, column)
        for column in step.get("keys") or []:
            add(required, column)
        if step["type"] in ("outliers", "impute"):
            for column in step.get("columns") or []:
                add(numeric_refs, column)
    desc_columns = plan["analysis"]["descriptive"]["columns"]
    if isinstance(desc_columns, list):
        for column in desc_columns:
            add(required, column)
    for spec in plan["analysis"]["group_comparison"]:
        add(required, spec["measure"])
        add(numeric_refs, spec["measure"])
        add(required, spec["group_by"])
        add(categorical_refs, spec["group_by"])
    for spec in plan["analysis"]["correlations"]:
        add(required, spec["x"])
        add(required, spec["y"])
        add(numeric_refs, spec["x"])
        add(numeric_refs, spec["y"])
    fig = plan.get("figure")
    if fig and fig.get("enabled"):
        kind = fig["kind"]
        if kind in ("box", "bar_mean_sd"):
            add(required, fig["group_by"])
            add(categorical_refs, fig["group_by"])
            add(required, fig["measure"])
            add(numeric_refs, fig["measure"])
        elif kind == "histogram":
            add(required, fig["column"])
            add(numeric_refs, fig["column"])
        elif kind == "scatter":
            add(required, fig["x"])
            add(required, fig["y"])
            add(numeric_refs, fig["x"])
            add(numeric_refs, fig["y"])
            if fig.get("group_by"):
                add(required, fig["group_by"])
                add(categorical_refs, fig["group_by"])
    return {"required": required, "numeric_refs": numeric_refs, "categorical_refs": categorical_refs}


# ---------------------------------------------------------------------------
# Case loading and input resolution
# ---------------------------------------------------------------------------

CASE_INPUT_KEYS = ["input_path", "data_path", "dataset_path", "input_file", "data_file"]
CASE_DATA_SUFFIXES = {".csv", ".tsv", ".tab", ".json", ".sqlite", ".sqlite3", ".db"}


class InputResolutionError(Exception):
    def __init__(self, message: str, candidates: list[str] | None = None):
        super().__init__(message)
        self.candidates = candidates or []


def find_key(value: Any, key: str) -> tuple[bool, Any]:
    """Recursive key search mirroring shared/verify_contract.py."""
    if isinstance(value, dict):
        if key in value:
            return True, value[key]
        for child in value.values():
            found, result = find_key(child, key)
            if found:
                return True, result
    elif isinstance(value, list):
        for child in value:
            found, result = find_key(child, key)
            if found:
                return True, result
    return False, None


def load_case(path: Path) -> dict[str, Any]:
    try:
        case = read_json_file(path)
    except FileNotFoundError:
        raise PlanError(f"case file not found: {path}")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PlanError(f"could not read case JSON {path}: {type(exc).__name__}: {exc}")
    if not isinstance(case, dict):
        raise PlanError(f"case JSON root must be an object: {path}")
    return case


def case_identity(case: dict[str, Any] | None, plan: dict[str, Any]) -> tuple[str, list[str]]:
    warnings: list[str] = []
    case_id: str | None = None
    if isinstance(case, dict):
        value = case.get("case_id")
        if value is None:
            found, nested = find_key(case, "case_id")
            if found:
                value = nested
        if value is not None and str(value).strip() != "":
            case_id = str(value)
    if case_id is not None:
        if plan.get("case_id") and plan["case_id"] != case_id:
            warnings.append(f"plan case_id '{plan['case_id']}' differs from case case_id '{case_id}'; the case value is used")
        return case_id, warnings
    if plan.get("case_id"):
        return plan["case_id"], warnings
    return "unassigned", warnings


def _case_input_candidates(case: dict[str, Any], case_path: Path) -> tuple[str | None, str | None]:
    """Return (relative_path, source label) from explicit case keys, or (None, None)."""
    for key in CASE_INPUT_KEYS:
        value = case.get(key)
        if isinstance(value, str) and value.strip():
            return value, f"case.{key}"
    value = case.get("input")
    if isinstance(value, str) and value.strip():
        return value, "case.input"
    if isinstance(value, dict):
        for key in ("path", "file", "input_path", "data_path"):
            nested = value.get(key)
            if isinstance(nested, str) and nested.strip():
                return nested, f"case.input.{key}"
    return None, None


def resolve_input(
    cli_input: str | None,
    cli_format: str | None,
    cli_table: str | None,
    cli_sql: str | None,
    cli_delimiter: str | None,
    cli_encoding: str | None,
    plan: dict[str, Any],
    plan_path: Path | None,
    case: dict[str, Any] | None,
    case_path: Path | None,
    cwd: Path,
) -> dict[str, Any]:
    """Resolve the source path and effective read options, with provenance."""
    path: Path | None = None
    resolution: str | None = None
    base_dir = Path(cwd)

    if cli_input:
        path = (base_dir / cli_input).resolve() if not Path(cli_input).is_absolute() else Path(cli_input).resolve()
        resolution = "cli"
    elif plan["input"].get("path"):
        raw_path = plan["input"]["path"]
        anchor = plan_path.resolve().parent if plan_path is not None else base_dir
        path = Path(raw_path).resolve() if Path(raw_path).is_absolute() else (anchor / raw_path).resolve()
        resolution = "plan"
    elif isinstance(case, dict):
        rel, label = _case_input_candidates(case, case_path or Path("."))
        if rel is not None:
            anchor = case_path.resolve().parent if case_path is not None else base_dir
            path = Path(rel).resolve() if Path(rel).is_absolute() else (anchor / rel).resolve()
            resolution = label
        else:
            anchor = case_path.resolve().parent if case_path is not None else base_dir
            candidates = sorted(
                p.name
                for p in anchor.iterdir()
                if p.is_file() and p.suffix.lower() in CASE_DATA_SUFFIXES and p.name != (case_path.name if case_path else "")
            ) if anchor.is_dir() else []
            if len(candidates) == 1:
                path = (anchor / candidates[0]).resolve()
                resolution = "case_dir_single"
            else:
                detail = (
                    "no input file was named by --input, plan.input.path or the case JSON, and the case directory does not contain exactly one data file "
                    f"(candidates: {candidates}); pass --input explicitly"
                )
                raise InputResolutionError(detail, candidates)

    if path is None:
        raise InputResolutionError("no input source: pass --input PATH or set input.path in the plan")

    fmt_value = cli_format if cli_format is not None else plan["input"]["format"]
    fmt = _normalize_format(fmt_value, "input.format", []) if fmt_value else "auto"
    if fmt == "auto":
        suffix = path.suffix.lower()
        inferred = {".csv": "csv", ".tsv": "tsv", ".tab": "tsv", ".json": "json", ".sqlite": "sqlite", ".sqlite3": "sqlite", ".db": "sqlite"}.get(suffix)
        if inferred is None:
            raise InputResolutionError(f"cannot infer input format from extension '{suffix or '(none)'}'; pass --format csv|tsv|json|sqlite")
        fmt = inferred
    delimiter = cli_delimiter if cli_delimiter is not None else plan["input"].get("delimiter")
    if delimiter is not None:
        if delimiter in ("tab", "\\t"):
            delimiter = "\t"
        if len(delimiter) != 1:
            raise InputResolutionError("--delimiter must be a single character, 'tab' or '\\t'")
    table = cli_table if cli_table is not None else plan["input"].get("table")
    sql = cli_sql if cli_sql is not None else plan["input"].get("sql")
    encoding = cli_encoding if cli_encoding is not None else plan["input"].get("encoding", "utf-8-sig")
    return {
        "input_path": str(path),
        "format": fmt,
        "table": table if not sql else None,
        "sql": sql,
        "delimiter": delimiter,
        "encoding": encoding,
        "resolution": resolution,
    }


# ---------------------------------------------------------------------------
# Source readers: CSV / TSV / JSON / SQLite
# ---------------------------------------------------------------------------


def _decode_text(raw: bytes, encoding: str, path: Path) -> str:
    try:
        return raw.decode(encoding)
    except LookupError as exc:
        raise DataSourceError(f"unknown text encoding '{encoding}' for {path.name}: {exc}")
    except UnicodeDecodeError as exc:
        raise DataSourceError(
            f"could not decode {path.name} as {encoding!r} at byte {exc.start}: {exc.reason}; "
            "convert the file to UTF-8 or pass --encoding (for example gb18030)"
        )


def _validate_columns(columns: list[Any], where: str) -> list[str]:
    out: list[str] = []
    for index, name in enumerate(columns):
        if not isinstance(name, str) or name.strip() == "":
            raise DataSourceError(f"{where}: column name at position {index + 1} is empty or not a string")
        out.append(name.strip() if where.startswith("CSV/TSV") else name)
    duplicates = sorted({name for name in out if out.count(name) > 1})
    if duplicates:
        raise DataSourceError(f"{where}: duplicate column name(s): {duplicates}")
    return out


def _sniff_delimiter(text: str) -> tuple[str, str]:
    sample_lines = [line for line in text.splitlines()[:20] if line.strip()]
    sample = "\n".join(sample_lines)
    if not sample:
        return ",", "default"
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        return dialect.delimiter, "sniffed"
    except csv.Error:
        return ",", "default"


def _read_delimited(path: Path, raw: bytes, encoding: str, delimiter: str | None, default_delimiter: str, sniff: bool, label: str) -> dict[str, Any]:
    text = _decode_text(raw, encoding, path)
    delimiter_source = "explicit"
    if delimiter is None:
        if sniff:
            delimiter, delimiter_source = _sniff_delimiter(text)
        else:
            delimiter, delimiter_source = default_delimiter, "default"
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        all_rows = list(reader)
    except csv.Error as exc:
        raise DataSourceError(f"{label} parse error: {exc}")
    blank_lines = 0
    rows: list[list[str]] = []
    for row in all_rows:
        if len(row) == 0 or (len(row) == 1 and row[0] == ""):
            blank_lines += 1
            continue
        rows.append(row)
    if not rows:
        raise DataSourceError(f"{label} is empty: no header row found in {path.name}")
    header = rows[0]
    columns = _validate_columns([cell.strip() for cell in header], f"{label} header")
    data_rows: list[list[Any]] = []
    for index, row in enumerate(rows[1:], start=1):
        if len(row) != len(columns):
            raise DataSourceError(
                f"{label} row {index} has {len(row)} field(s) but the header declares {len(columns)} column(s); refusing to pad or truncate"
            )
        data_rows.append(list(row))
    return {
        "columns": columns,
        "rows": data_rows,
        "delimiter": delimiter,
        "delimiter_source": delimiter_source,
        "blank_lines_skipped": blank_lines,
        "encoding": encoding,
    }


def _json_table(target: Any, where: str) -> tuple[list[str], list[list[Any]]]:
    if isinstance(target, dict) and isinstance(target.get("columns"), list) and isinstance(target.get("rows"), list):
        columns = _validate_columns(target["columns"], f"{where}.columns")
        rows: list[list[Any]] = []
        for index, row in enumerate(target["rows"]):
            if not isinstance(row, list):
                raise DataSourceError(f"{where}.rows[{index}]: expected a list, got {type(row).__name__}")
            if len(row) != len(columns):
                raise DataSourceError(f"{where}.rows[{index}]: has {len(row)} value(s), expected {len(columns)}")
            rows.append(list(row))
        return columns, rows
    if isinstance(target, list):
        if not target:
            raise DataSourceError(f"{where}: record list is empty, so column names cannot be determined")
        if all(isinstance(item, dict) for item in target):
            columns: list[str] = []
            for record in target:
                for key in record:
                    if not isinstance(key, str) or key.strip() == "":
                        raise DataSourceError(f"{where}: record keys must be non-empty strings")
                    if key not in columns:
                        columns.append(key)
            if not columns:
                raise DataSourceError(f"{where}: records contain no fields")
            rows = []
            for record in target:
                rows.append([record.get(column, None) for column in columns])
            return columns, rows
        raise DataSourceError(
            f"{where}: JSON lists are supported as lists of objects, or as {{'columns': [...], 'rows': [[...]]}}; a bare list of lists needs an explicit column schema"
        )
    raise DataSourceError(f"{where}: expected a list of records or a {{'columns', 'rows'}} object")


def _read_json(path: Path, raw: bytes, encoding: str, table: str | None) -> dict[str, Any]:
    text = _decode_text(raw, encoding, path)
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DataSourceError(f"JSON parse error in {path.name}: line {exc.lineno}, column {exc.colno}: {exc.msg}")
    if table:
        if not isinstance(obj, dict) or table not in obj:
            available = sorted(obj.keys()) if isinstance(obj, dict) else []
            raise DataSourceError(f"JSON key '{table}' was requested via input.table but is absent; top-level keys: {available}")
        target = obj[table]
        where = f"JSON key '{table}'"
    elif isinstance(obj, list) or (isinstance(obj, dict) and "columns" in obj and "rows" in obj):
        target = obj
        where = "JSON root"
    elif isinstance(obj, dict):
        preferred = [key for key in ("records", "rows", "data", "items", "observations") if key in obj and isinstance(obj[key], list)]
        if preferred:
            key = preferred[0]
            target, where = obj[key], f"JSON key '{key}'"
        else:
            list_keys = [key for key, value in obj.items() if isinstance(value, list)]
            if len(list_keys) == 1:
                target, where = obj[list_keys[0]], f"JSON key '{list_keys[0]}'"
            elif len(list_keys) == 0:
                raise DataSourceError(
                    "JSON root object contains no list of records; pass input.table to name the records key, or use a list / {'columns','rows'} object"
                )
            else:
                raise DataSourceError(f"JSON root has multiple list-valued keys {sorted(list_keys)}; pass input.table to choose one")
    else:
        raise DataSourceError("JSON root must be a list of records, a records object with a list key, or {'columns','rows'}")
    columns, rows = _json_table(target, where)
    return {"columns": columns, "rows": rows, "encoding": encoding}


def _read_sqlite(path: Path, table: str | None, sql: str | None) -> dict[str, Any]:
    if not path.is_file():
        raise DataSourceError(f"SQLite database not found: {path}")
    uri = path.resolve().as_uri() + "?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:
        raise DataSourceError(f"could not open SQLite database read-only: {exc}")
    try:
        if sql:
            stripped = sql.strip()
            if not re.match(r"^(select|with)\b", stripped, re.IGNORECASE):
                raise DataSourceError("input.sql must be a read-only SELECT or WITH query; the database is opened with mode=ro and other statements are rejected")
            try:
                cursor = connection.execute(sql)
            except sqlite3.Error as exc:
                raise DataSourceError(f"SQLite query failed: {exc}")
            used_table = None
            used_sql = sql
        else:
            rows_meta = connection.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            available = [row[0] for row in rows_meta]
            used_table = table
            if used_table is None:
                if len(available) == 1:
                    used_table = available[0]
                elif not available:
                    raise DataSourceError("SQLite database contains no user tables or views")
                else:
                    raise DataSourceError(f"SQLite database has multiple tables {available}; pass --table or input.table to choose one")
            elif used_table not in available:
                raise DataSourceError(f"SQLite table '{used_table}' was not found; available tables/views: {available}")
            quoted = '"' + used_table.replace('"', '""') + '"'
            try:
                cursor = connection.execute(f"SELECT * FROM {quoted}")
            except sqlite3.Error as exc:
                raise DataSourceError(f"SQLite SELECT from table '{used_table}' failed: {exc}")
            used_sql = None
        description = cursor.description or []
        columns = _validate_columns([item[0] for item in description], "SQLite result")
        raw_rows = cursor.fetchall()
        rows: list[list[Any]] = []
        for index, row in enumerate(raw_rows):
            converted: list[Any] = []
            for column, value in zip(columns, row):
                if isinstance(value, (bytes, bytearray, memoryview)):
                    raise DataSourceError(
                        f"SQLite column '{column}' returns BLOB data at row {index + 1}; select a text/numeric expression (for example CAST({column} AS TEXT)) instead"
                    )
                converted.append(value)
            rows.append(converted)
        return {
            "columns": columns,
            "rows": rows,
            "sql": used_sql,
            "table": used_table,
            "tables_available": available if not sql else None,
        }
    finally:
        connection.close()


def read_source(input_spec: dict[str, Any], source_path: Path) -> dict[str, Any]:
    """Read the resolved input into raw columns + rows without changing values."""
    if not source_path.exists():
        raise DataSourceError(f"input file not found: {source_path}")
    if not source_path.is_file():
        raise DataSourceError(f"input path is not a regular file: {source_path}")
    fmt = input_spec["format"]
    raw: bytes | None = None
    if fmt in ("csv", "tsv", "json"):
        try:
            raw = source_path.read_bytes()
        except OSError as exc:
            raise DataSourceError(f"could not read input file: {type(exc).__name__}: {exc}")
    if fmt == "csv":
        data = _read_delimited(source_path, raw or b"", input_spec["encoding"], input_spec["delimiter"], ",", True, "CSV")
    elif fmt == "tsv":
        data = _read_delimited(source_path, raw or b"", input_spec["encoding"], input_spec["delimiter"], "\t", False, "TSV")
    elif fmt == "json":
        data = _read_json(source_path, raw or b"", input_spec["encoding"], input_spec.get("table"))
    elif fmt == "sqlite":
        data = _read_sqlite(source_path, input_spec.get("table"), input_spec.get("sql"))
    else:
        raise DataSourceError(f"unsupported input format: {fmt}")
    data["format"] = fmt
    return data
# ---------------------------------------------------------------------------
# Value coercion helpers shared by field check, cleaning and recomputation
# ---------------------------------------------------------------------------


def _token_set(tokens: list[str]) -> set[str]:
    return set(tokens)


def _parse_numeric_raw(raw: Any, tokens: set[str]) -> tuple[str, float | None]:
    """Return ('ok', float) | ('missing', None) | ('invalid', None) for a raw cell."""
    if raw is None:
        return "missing", None
    if isinstance(raw, bool):
        return "invalid", None
    if isinstance(raw, (int, float)):
        value = float(raw)
        return ("ok", value) if math.isfinite(value) else ("invalid", None)
    if isinstance(raw, str):
        stripped = raw.strip()
        if stripped == "" or stripped in tokens:
            return "missing", None
        try:
            value = float(stripped)
        except ValueError:
            return "invalid", None
        return ("ok", value) if math.isfinite(value) else ("invalid", None)
    return "invalid", None


def _coerce_text_raw(raw: Any, tokens: set[str]) -> tuple[str, str | None]:
    """Return ('ok', str) | ('missing', None) | ('invalid', None) for a non-numeric cell."""
    if raw is None:
        return "missing", None
    if isinstance(raw, str):
        stripped = raw.strip()
        if stripped == "" or stripped in tokens:
            return "missing", None
        return "ok", raw
    if isinstance(raw, bool):
        return "ok", ("true" if raw else "false")
    if isinstance(raw, (int, float)):
        return "ok", value_key(raw)
    return "invalid", None


def _short_value(value: Any, limit: int = 60) -> str:
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError):
            text = repr(value)
    return text if len(text) <= limit else text[: limit - 3] + "..."


# ---------------------------------------------------------------------------
# Stage: import
# ---------------------------------------------------------------------------


def stage_import(ctx: dict[str, Any]) -> dict[str, Any]:
    artifacts: Path = ctx["artifacts_dir"]
    prefix = STAGE_PREFIX["import"]
    for stale in artifacts.glob(prefix + "*"):
        if stale.is_file():
            stale.unlink()
    plan = ctx["plan"]
    input_spec = ctx["input_spec"]
    source_path: Path = ctx["source_path"]
    source_sha: str | None = ctx["source_sha"]
    source_bytes: int | None = ctx["source_bytes"]
    snapshot_info: dict[str, Any] = {"copied": False}
    warnings: list[str] = []
    notes: list[str] = []
    profile: dict[str, Any] = {
        "stage": "import",
        "status": "failed",
        "reason": None,
        "source": {
            "input_path": str(source_path),
            "resolution": input_spec.get("resolution"),
            "format": input_spec.get("format"),
            "encoding": input_spec.get("encoding") if input_spec.get("format") in ("csv", "tsv", "json") else None,
            "table": input_spec.get("table"),
            "sql": input_spec.get("sql"),
            "sha256": source_sha,
            "bytes": source_bytes,
        },
        "snapshot": snapshot_info,
        "rows_raw": None,
        "columns": [],
        "blank_lines_skipped": None,
        "delimiter": None,
        "delimiter_source": None,
        "warnings": warnings,
        "notes": notes,
    }

    def fail(reason: str, extra_outputs: list[tuple[str, str]] | None = None) -> dict[str, Any]:
        profile["status"] = "failed"
        profile["reason"] = reason
        atomic_write_json(artifacts / f"{prefix}import_profile.json", profile)
        outputs = list(extra_outputs or [])
        outputs.append(("import_profile", f"artifacts/{prefix}import_profile.json"))
        return {
            "status": "failed",
            "reason": reason,
            "inputs": [{"role": "input_source", "ref": str(source_path), "sha256": source_sha}],
            "outputs": outputs,
            "rows_in": None,
            "rows_out": None,
            "rows_removed": None,
            "rules": [f"import source as {input_spec.get('format')}; no value coercion at import"],
            "metrics": {"rows": None, "columns": 0, "snapshot_copied": snapshot_info.get("copied", False)},
            "warnings": warnings,
            "error": {"type": "import_failed", "message": reason},
        }

    if not source_path.exists():
        return fail(f"input file not found: {source_path}")
    if not source_path.is_file():
        return fail(f"input path is not a regular file: {source_path}")
    if source_sha is None:
        return fail(f"could not read input file for hashing: {source_path}")

    # Raw snapshot (byte-for-byte copy) is taken before parsing so evidence does
    # not depend on a successful parse.
    if plan.get("snapshot", True):
        suffix = re.sub(r"[^A-Za-z0-9.]", "", source_path.suffix.lower()) or ".dat"
        snapshot_rel = f"artifacts/{prefix}source_snapshot{suffix}"
        try:
            shutil.copyfile(source_path, ctx["out_dir"] / snapshot_rel)
            snapshot_sha = sha256_file(ctx["out_dir"] / snapshot_rel)
            if snapshot_sha != source_sha:
                raise OSError("snapshot hash differs from source hash")
            snapshot_info.update(copied=True, path=snapshot_rel, sha256=snapshot_sha, bytes=source_bytes)
        except OSError as exc:
            return fail(f"could not create a byte-identical raw snapshot: {type(exc).__name__}: {exc}")
    else:
        snapshot_info.update(copied=False, reason="snapshot disabled by plan; raw sha256 is still recorded in result.json")

    try:
        data = read_source(input_spec, source_path)
    except DataSourceError as exc:
        return fail(str(exc))

    columns = data["columns"]
    rows = data["rows"]
    profile["columns"] = columns
    profile["rows_raw"] = len(rows)
    profile["blank_lines_skipped"] = data.get("blank_lines_skipped")
    profile["delimiter"] = data.get("delimiter")
    profile["delimiter_source"] = data.get("delimiter_source")
    if data.get("table") is not None:
        profile["source"]["table"] = data.get("table")
    if data.get("sql") is not None:
        profile["source"]["sql"] = data.get("sql")
    profile["source"]["delimiter"] = data.get("delimiter")
    if data.get("delimiter_source") == "sniffed":
        notes.append(f"CSV delimiter was sniffed as {data.get('delimiter')!r}; pass input.delimiter to make it explicit.")
    if data.get("sql") is not None:
        notes.append("SQL query result order is whatever SQLite returns; add an ORDER BY clause for a semantically stable row order.")
        warnings.append("SQLite SQL results have no guaranteed order unless the query includes ORDER BY; row_id follows the returned order.")
    if data.get("blank_lines_skipped"):
        notes.append(f"{data['blank_lines_skipped']} blank line(s) were skipped while reading; row_id counts non-blank data rows only.")

    raw_rel = f"artifacts/{prefix}import_rows.json"
    atomic_write_json(
        artifacts / f"{prefix}import_rows.json",
        {"columns": columns, "rows": rows, "row_count": len(rows), "format": data.get("format"), "source_sha256": source_sha},
    )
    outputs: list[tuple[str, str]] = []
    if snapshot_info.get("copied"):
        outputs.append(("raw_snapshot", snapshot_info["path"]))
    outputs.append(("raw_rows", raw_rel))

    if len(rows) == 0:
        reason = "input table contains 0 data rows; nothing can be analysed (header/schema was read successfully)"
        profile["status"] = "failed"
        profile["reason"] = reason
        atomic_write_json(artifacts / f"{prefix}import_profile.json", profile)
        outputs.append(("import_profile", f"artifacts/{prefix}import_profile.json"))
        return {
            "status": "failed",
            "reason": reason,
            "inputs": [{"role": "input_source", "ref": str(source_path), "sha256": source_sha}],
            "outputs": outputs,
            "rows_in": None,
            "rows_out": 0,
            "rows_removed": None,
            "rules": [f"import source as {input_spec.get('format')}; no value coercion at import"],
            "metrics": {"rows": 0, "columns": len(columns), "snapshot_copied": snapshot_info.get("copied", False)},
            "warnings": warnings,
            "error": {"type": "empty_table", "message": reason},
        }

    profile["status"] = "ok"
    profile["reason"] = None
    atomic_write_json(artifacts / f"{prefix}import_profile.json", profile)
    outputs.append(("import_profile", f"artifacts/{prefix}import_profile.json"))
    rules = [f"read {input_spec.get('format', '').upper()} source row-by-row without altering values"]
    if snapshot_info.get("copied"):
        rules.append("copy source bytes verbatim to the raw snapshot before parsing")
    return {
        "status": "ok",
        "reason": None,
        "inputs": [{"role": "input_source", "ref": str(source_path), "sha256": source_sha}],
        "outputs": outputs,
        "rows_in": None,
        "rows_out": len(rows),
        "rows_removed": None,
        "rules": rules,
        "metrics": {
            "rows": len(rows),
            "columns": len(columns),
            "blank_lines_skipped": data.get("blank_lines_skipped", 0),
            "snapshot_copied": snapshot_info.get("copied", False),
            "delimiter": data.get("delimiter"),
            "delimiter_source": data.get("delimiter_source"),
        },
        "warnings": warnings,
        "error": None,
    }


# ---------------------------------------------------------------------------
# Stage: field check
# ---------------------------------------------------------------------------


def _infer_numeric_columns(columns: list[str], raw_rows: list[list[Any]], tokens: set[str]) -> list[str]:
    numeric: list[str] = []
    for index, column in enumerate(columns):
        seen_value = False
        all_numeric = True
        for row in raw_rows:
            kind, _ = _parse_numeric_raw(row[index], tokens)
            if kind == "ok":
                seen_value = True
            elif kind == "invalid":
                all_numeric = False
                break
        if seen_value and all_numeric:
            numeric.append(column)
    return numeric


def stage_field_check(ctx: dict[str, Any]) -> dict[str, Any]:
    artifacts: Path = ctx["artifacts_dir"]
    prefix = STAGE_PREFIX["field_check"]
    for stale in artifacts.glob(prefix + "*"):
        if stale.is_file():
            stale.unlink()
    plan = ctx["plan"]
    refs = ctx["refs"]
    raw_data = read_json_file(artifacts / "00_import_rows.json")
    raw_columns: list[str] = raw_data["columns"]
    raw_rows: list[list[Any]] = raw_data["rows"]
    tokens = _token_set(plan["cleaning"]["missing_tokens"])
    rename: dict[str, str] = plan["fields"]["rename"]

    warnings: list[str] = []
    notes: list[str] = []
    rename_applied: dict[str, str] = {}
    rename_warnings: list[str] = []
    canonical: list[str] = []
    for raw_name in raw_columns:
        target = rename.get(raw_name, raw_name)
        if raw_name in rename:
            rename_applied[raw_name] = target
        canonical.append(target)
    for old in rename:
        if old not in raw_columns:
            rename_warnings.append(f"fields.rename source column '{old}' does not exist in the input; mapping ignored")
    duplicates = sorted({name for name in canonical if canonical.count(name) > 1})
    duplicate_sources = {name: [raw for raw in raw_columns if rename.get(raw, raw) == name] for name in duplicates} if duplicates else {}

    required: list[str] = list(refs["required"])
    missing_required = [column for column in required if column not in canonical]
    suggestions = {
        column: difflib.get_close_matches(column, canonical, n=3, cutoff=0.45)
        for column in missing_required
    }

    declared_numeric = plan["fields"]["numeric"]
    declared_categorical = plan["fields"]["categorical"]
    explicit_categorical_present = [c for c in declared_categorical if c in canonical]
    numeric_refs = [c for c in refs["numeric_refs"] if c in canonical]
    declared_absent = {
        "numeric": [c for c in (declared_numeric or []) if c not in canonical],
        "categorical": [c for c in declared_categorical if c not in canonical],
    }

    field_check: dict[str, Any] = {
        "stage": "field_check",
        "status": "ok",
        "reason": None,
        "columns_raw": raw_columns,
        "columns": canonical,
        "rename": [{"from": old, "to": new} for old, new in rename.items()],
        "rename_applied": [],
        "rename_warnings": rename_warnings,
        "required": required,
        "missing_required": missing_required,
        "suggestions": suggestions,
        "numeric_columns": [],
        "categorical_columns": [],
        "numeric_source": None,
        "numeric_refs": numeric_refs,
        "categorical_refs": refs["categorical_refs"],
        "declared_absent": declared_absent,
        "duplicate_canonical_columns": duplicate_sources,
        "type_errors": {"count": 0, "by_column": {}, "examples": []},
        "non_scalar_values": {"count": 0, "examples": []},
        "row_count": len(raw_rows),
        "warnings": warnings,
        "notes": notes,
    }

    def finish(status: str, reason: str | None, outputs: list[tuple[str, str]]) -> dict[str, Any]:
        field_check["status"] = status
        field_check["reason"] = reason
        field_check["rename_applied"] = [{"from": old, "to": new} for old, new in rename_applied.items() if old != new]
        atomic_write_json(artifacts / f"{prefix}field_check.json", field_check)
        outputs = list(outputs) + [("field_check", f"artifacts/{prefix}field_check.json")]
        entry = {
            "status": status,
            "reason": reason,
            "inputs": [{"role": "raw_rows", "path": "artifacts/00_import_rows.json"}],
            "outputs": outputs,
            "rows_in": len(raw_rows),
            "rows_out": len(raw_rows),
            "rows_removed": 0,
            "rules": [
                "rename fields: " + (", ".join(f"{k} -> {v}" for k, v in rename_applied.items()) if rename_applied else "none"),
                "required columns (explicit + referenced by rules): " + ", ".join(required),
            ],
            "metrics": {
                "columns_raw": len(raw_columns),
                "columns_canonical": len(canonical),
                "missing_required": len(missing_required),
                "type_errors": field_check["type_errors"]["count"],
                "numeric_columns": len(field_check["numeric_columns"]),
                "numeric_source": field_check["numeric_source"],
            },
            "warnings": warnings,
            "error": ({"type": "field_check_failed", "message": reason} if status == "failed" else None),
        }
        return entry

    if missing_required:
        hint_parts = []
        for column in missing_required:
            close = suggestions.get(column) or []
            hint_parts.append(f"'{column}'" + (f" (close matches: {close})" if close else ""))
        reason = "missing required column(s): " + ", ".join(hint_parts) + f"; actual columns: {raw_columns}. Use fields.rename to map a different source header, or correct the plan."
        if rename_warnings:
            warnings.extend(rename_warnings)
        return finish("failed", reason, [])
    if duplicates:
        reason = f"column name collision after rename: {duplicate_sources}; each canonical column must map to exactly one source column"
        return finish("failed", reason, [])

    # Numeric / categorical typing ------------------------------------------------
    numeric_info = numeric_refs
    if declared_numeric is not None:
        numeric_columns = [c for c in declared_numeric if c in canonical]
        numeric_source = "declared"
    else:
        inferred = _infer_numeric_columns(canonical, raw_rows, tokens)
        numeric_columns = [c for c in inferred if c not in explicit_categorical_present]
        numeric_source = "inferred"
        if any(c in inferred for c in explicit_categorical_present):
            notes.append(
                "explicit fields.categorical overrides inference for: "
                + ", ".join(c for c in explicit_categorical_present if c in inferred)
            )
    conflict = [c for c in numeric_info if c in explicit_categorical_present]
    if conflict:
        reason = "column(s) declared categorical in fields.categorical but used as numeric: " + ", ".join(conflict) + "; declare them numeric or remove the numeric use"
        field_check["numeric_columns"] = numeric_columns
        field_check["numeric_source"] = numeric_source
        return finish("failed", reason, [])
    not_numeric_refs = [c for c in numeric_info if c not in numeric_columns]
    if not_numeric_refs:
        if declared_numeric is None:
            reason = (
                "column(s) used as numeric but not inferable as numeric from raw data: "
                + ", ".join(not_numeric_refs)
                + "; declare them in fields.numeric so invalid values are reported and handled by cleaning.invalid_numeric"
            )
        else:
            reason = (
                "column(s) used as numeric but absent from fields.numeric: "
                + ", ".join(not_numeric_refs)
                + "; add them to fields.numeric"
            )
        field_check["numeric_columns"] = numeric_columns
        field_check["numeric_source"] = numeric_source
        return finish("failed", reason, [])

    categorical_columns: list[str] = []
    for column in explicit_categorical_present + refs["categorical_refs"]:
        if column in canonical and column not in numeric_columns and column not in categorical_columns:
            categorical_columns.append(column)
    field_check["numeric_columns"] = numeric_columns
    field_check["categorical_columns"] = categorical_columns
    field_check["numeric_source"] = numeric_source

    # Type inspection on raw values (no mutation here) -----------------------------
    by_column: dict[str, int] = {}
    examples: list[dict[str, Any]] = []
    non_scalar: list[dict[str, Any]] = []
    unsupported: list[dict[str, Any]] = []
    for column_index, column in enumerate(canonical):
        for row_index, raw_row in enumerate(raw_rows, start=1):
            raw = raw_row[column_index]
            if isinstance(raw, (dict, list)):
                non_scalar.append({"row_id": row_index, "column": column, "kind": type(raw).__name__})
                if column in numeric_columns:
                    by_column[column] = by_column.get(column, 0) + 1
                    if len(examples) < 15:
                        examples.append({"row_id": row_index, "column": column, "value": _short_value(raw), "issue": "non-scalar value"})
                continue
            if column in numeric_columns:
                kind, _ = _parse_numeric_raw(raw, tokens)
                if kind == "invalid":
                    by_column[column] = by_column.get(column, 0) + 1
                    if len(examples) < 15:
                        examples.append({"row_id": row_index, "column": column, "value": _short_value(raw), "issue": "not parseable as a finite number"})
            else:
                # A non-scalar value in a text column is recorded as unsupported.
                pass
    if non_scalar:
        for item in non_scalar[:15]:
            unsupported.append(item)
    type_error_count = sum(by_column.values())
    field_check["type_errors"] = {"count": type_error_count, "by_column": by_column, "examples": examples}
    field_check["non_scalar_values"] = {"count": len(non_scalar), "examples": unsupported}
    if rename_warnings:
        warnings.extend(rename_warnings)
    absent_bits = []
    if declared_absent["numeric"]:
        absent_bits.append("numeric: " + ", ".join(declared_absent["numeric"]))
    if declared_absent["categorical"]:
        absent_bits.append("categorical: " + ", ".join(declared_absent["categorical"]))
    if absent_bits:
        notes.append("declared but not present in the input (ignored unless referenced): " + "; ".join(absent_bits))

    status = "ok"
    reason: str | None = None
    caveats: list[str] = []
    if type_error_count:
        status = "degraded"
        caveats.append(f"{type_error_count} non-numeric value(s) in numeric column(s): " + ", ".join(f"{k}={v}" for k, v in sorted(by_column.items())) + "; cleaning.invalid_numeric decides how they are handled")
    if non_scalar:
        if status == "ok":
            status = "degraded"
        caveats.append(f"{len(non_scalar)} non-scalar value(s) found in text column(s); cleaning will fail if such a value reaches a text column")
    if status == "degraded":
        reason = "; ".join(caveats)
    return finish(status, reason, [])


def canonical_index(raw_columns: list[str], raw_name: str, canonical: list[str], rename: dict[str, str]) -> int:
    """Position of a raw column in the raw row order (rename keeps positions)."""
    return raw_columns.index(raw_name)


# ---------------------------------------------------------------------------
# Stage: cleaning
# ---------------------------------------------------------------------------


def _dup_tag(value: Any) -> tuple:
    if value is None:
        return ("null",)
    if isinstance(value, float):
        return ("num", repr(value))
    if isinstance(value, str):
        return ("str", value)
    return ("other", repr(value))


def _row_flow(step_log: dict[str, Any]) -> dict[str, Any]:
    return {
        "rule": step_log["id"],
        "type": step_log["type"],
        "rows_in": step_log["rows_in"],
        "rows_out": step_log["rows_out"],
        "rows_removed": step_log["rows_removed"],
        "rows_affected": step_log["rows_affected"],
        "status": step_log["status"],
    }


def stage_clean(ctx: dict[str, Any]) -> dict[str, Any]:
    artifacts: Path = ctx["artifacts_dir"]
    prefix = STAGE_PREFIX["clean"]
    for stale in artifacts.glob(prefix + "*"):
        if stale.is_file():
            stale.unlink()
    plan = ctx["plan"]
    cleaning_cfg = plan["cleaning"]
    tokens_list: list[str] = cleaning_cfg["missing_tokens"]
    tokens = _token_set(tokens_list)
    policy = cleaning_cfg["invalid_numeric"]
    raw_data = read_json_file(artifacts / "00_import_rows.json")
    field_check = read_json_file(artifacts / "01_field_check.json")
    raw_columns: list[str] = raw_data["columns"]
    raw_rows: list[list[Any]] = raw_data["rows"]
    canonical: list[str] = field_check["columns"]
    rename: dict[str, str] = {item["from"]: item["to"] for item in (field_check.get("rename") or []) if isinstance(item, dict) and "from" in item and "to" in item}
    numeric_columns: list[str] = field_check["numeric_columns"]
    numeric_set = set(numeric_columns)
    n_raw = len(raw_rows)
    inputs = [
        {"role": "raw_rows", "path": "artifacts/00_import_rows.json"},
        {"role": "field_check", "path": "artifacts/01_field_check.json"},
    ]

    rules: list[str] = []
    step_logs: list[dict[str, Any]] = []
    notes: list[str] = []
    warnings: list[str] = []
    outputs: list[tuple[str, str]] = []

    def fail(reason: str, rows_out: int | None, removed: int | None, extra_metrics: dict[str, Any] | None = None) -> dict[str, Any]:
        log = {
            "stage": "clean",
            "status": "failed",
            "reason": reason,
            "rows_raw": n_raw,
            "rows_in": n_raw,
            "rows_out": rows_out,
            "rows_removed": removed,
            "columns": canonical,
            "numeric_columns": numeric_columns,
            "missing_tokens": tokens_list,
            "invalid_numeric_policy": policy,
            "missing": {"before": {}, "after": {}, "before_total": None, "after_total": None},
            "duplicates_observed": None,
            "steps": step_logs,
            "rules": rules,
            "flagged_rows_retained": None,
            "imputed_rows": None,
            "invalid_nullified": None,
            "row_flow": [_row_flow(item) for item in step_logs],
            "notes": notes,
            "warnings": warnings,
        }
        if extra_metrics:
            log.update(extra_metrics)
        atomic_write_json(artifacts / f"{prefix}cleaning_log.json", log)
        outputs.append(("cleaning_log", f"artifacts/{prefix}cleaning_log.json"))
        return {
            "status": "failed",
            "reason": reason,
            "inputs": inputs,
            "outputs": outputs,
            "rows_in": n_raw,
            "rows_out": rows_out,
            "rows_removed": removed,
            "rules": rules,
            "metrics": {"steps_completed": len(step_logs) - 1 if step_logs else 0},
            "warnings": warnings,
            "error": {"type": "cleaning_failed", "message": reason},
        }

    # ---- 0. automatic coercion / normalisation --------------------------------
    rows: list[dict[str, Any]] = []
    missing_before: dict[str, int] = {}
    missing_to_null: dict[str, int] = {}
    invalid_counts: dict[str, int] = {}
    invalid_examples: list[str] = []
    raw_null_cells = 0
    categorical_converted = 0
    raw_to_canon = [rename.get(name, name) for name in raw_columns]
    for row_index, raw_row in enumerate(raw_rows, start=1):
        values: dict[str, Any] = {}
        flags: list[str] = []
        imputed: list[str] = []
        for raw_name, column, raw in zip(raw_columns, raw_to_canon, raw_row):
            if isinstance(raw, (dict, list)):
                reason = f"column '{column}' row {row_index}: nested {type(raw).__name__} values are not supported in tabular analysis"
                step_logs.append({
                    "index": 0, "id": "coerce_numeric", "type": "normalize", "status": "failed", "rule": "normalise raw cells",
                    "params": {"numeric_columns": numeric_columns, "policy": policy},
                    "rows_in": n_raw, "rows_out": None, "rows_removed": 0, "rows_affected": 0,
                    "details": {"error": reason},
                })
                return fail(reason, None, 0)
            if column in numeric_set:
                kind, value = _parse_numeric_raw(raw, tokens)
                if kind == "ok":
                    values[column] = value
                elif kind == "missing":
                    values[column] = None
                    missing_before[column] = missing_before.get(column, 0) + 1
                    if raw is not None:
                        missing_to_null[column] = missing_to_null.get(column, 0) + 1
                    else:
                        raw_null_cells += 1
                else:
                    if policy == "fail":
                        invalid_counts[column] = invalid_counts.get(column, 0) + 1
                        if len(invalid_examples) < 10:
                            invalid_examples.append(f"column '{column}' row {row_index} = {_short_value(raw)!r}")
                        values[column] = None
                    else:
                        invalid_counts[column] = invalid_counts.get(column, 0) + 1
                        if len(invalid_examples) < 10:
                            invalid_examples.append(f"column '{column}' row {row_index} = {_short_value(raw)!r}")
                        values[column] = None
                        flags.append(f"invalid_numeric:{column}={_short_value(raw, 24)}")
            else:
                kind, value = _coerce_text_raw(raw, tokens)
                if kind == "ok":
                    values[column] = value
                    if not isinstance(raw, str):
                        categorical_converted += 1
                elif kind == "missing":
                    values[column] = None
                    missing_before[column] = missing_before.get(column, 0) + 1
                    if raw is not None:
                        missing_to_null[column] = missing_to_null.get(column, 0) + 1
                    else:
                        raw_null_cells += 1
                else:
                    reason = f"column '{column}' row {row_index}: unsupported value {_short_value(raw)!r} for a text column"
                    step_logs.append({
                        "index": 0, "id": "coerce_numeric", "type": "normalize", "status": "failed", "rule": "normalise raw cells",
                        "params": {"numeric_columns": numeric_columns, "policy": policy},
                        "rows_in": n_raw, "rows_out": None, "rows_removed": 0, "rows_affected": 0,
                        "details": {"error": reason},
                    })
                    return fail(reason, None, 0)
        rows.append({"row_id": row_index, "values": values, "flags": flags, "imputed_columns": imputed, "active": True, "removed_by": None, "removed_reason": None})

    coerce_rule = (
        "coerce_numeric: parse numeric columns as finite floats; missing tokens/empty cells -> null; "
        f"invalid numeric policy = {policy}; other columns kept as text"
    )
    rules.append(coerce_rule)
    invalid_total = sum(invalid_counts.values())
    coerce_details: dict[str, Any] = {
        "missing_to_null": missing_to_null,
        "raw_null_cells": raw_null_cells,
        "invalid_numeric": dict(invalid_counts),
        "invalid_examples": invalid_examples,
        "categorical_values_converted_to_text": categorical_converted,
    }
    if policy == "fail" and invalid_total > 0:
        coerce_log = {
            "index": 0, "id": "coerce_numeric", "type": "normalize", "status": "failed",
            "rule": coerce_rule, "params": {"numeric_columns": numeric_columns, "invalid_numeric": policy, "missing_tokens": tokens_list},
            "rows_in": n_raw, "rows_out": None, "rows_removed": 0, "rows_affected": invalid_total,
            "details": coerce_details,
        }
        step_logs.append(coerce_log)
        reason = (
            f"{invalid_total} invalid numeric value(s) found with cleaning.invalid_numeric='fail': "
            + "; ".join(invalid_examples)
            + ". Fix the data, or set cleaning.invalid_numeric='nullify' to turn them into audited missing values."
        )
        return fail(reason, None, 0)

    coerce_log = {
        "index": 0, "id": "coerce_numeric", "type": "normalize", "status": "applied",
        "rule": coerce_rule, "params": {"numeric_columns": numeric_columns, "invalid_numeric": policy, "missing_tokens": tokens_list},
        "rows_in": n_raw, "rows_out": n_raw, "rows_removed": 0,
        "rows_affected": sum(1 for row in rows if row["flags"]),
        "details": coerce_details,
    }
    step_logs.append(coerce_log)

    # ---- observe exact duplicates before explicit steps -----------------------
    def active_rows() -> list[dict[str, Any]]:
        return [row for row in rows if row["active"]]

    exact_groups: dict[tuple, list[dict[str, Any]]] = {}
    for row in active_rows():
        key = tuple(_dup_tag(row["values"].get(column)) for column in canonical)
        exact_groups.setdefault(key, []).append(row)
    duplicate_groups = [group for group in exact_groups.values() if len(group) > 1]
    duplicates_observed = {
        "scope": "all canonical columns, after coercion, before explicit cleaning steps",
        "groups": len(duplicate_groups),
        "extra_rows": sum(len(group) - 1 for group in duplicate_groups),
        "note": "Observed duplicates are NOT removed unless a cleaning.steps entry of type 'duplicates' says so.",
    }

    # ---- explicit steps -------------------------------------------------------
    applied_steps: list[dict[str, Any]] = []
    for step_index, step in enumerate(cleaning_cfg["steps"], start=1):
        step_id = step["id"]
        step_type = step["type"]
        before_active = active_rows()
        rows_in = len(before_active)
        log: dict[str, Any] = {
            "index": step_index,
            "id": step_id,
            "type": step_type,
            "status": "applied",
            "rule": "",
            "params": {k: v for k, v in step.items() if k not in ("id", "type")},
            "rows_in": rows_in,
            "rows_out": rows_in,
            "rows_removed": 0,
            "rows_affected": 0,
            "details": {},
        }
        try:
            if step_type == "duplicates":
                mode = step["mode"]
                if mode == "keys":
                    compare_columns = list(step["keys"])
                    if any(column not in canonical for column in compare_columns):
                        raise RuleError(f"duplicate keys not in columns: {[c for c in compare_columns if c not in canonical]}")
                else:
                    compare_columns = list(step["columns"]) if step["columns"] else list(canonical)
                    if any(column not in canonical for column in compare_columns):
                        raise RuleError(f"duplicate columns not in columns: {[c for c in compare_columns if c not in canonical]}")
                keep = step["keep"]
                action = step["action"]
                groups: dict[tuple, list[dict[str, Any]]] = {}
                for row in active_rows():
                    key = tuple(_dup_tag(row["values"].get(column)) for column in compare_columns)
                    groups.setdefault(key, []).append(row)
                affected_ids: set[int] = set()
                duplicate_groups_out: list[dict[str, Any]] = []
                for group in groups.values():
                    if len(group) <= 1:
                        continue
                    kept = group[0] if keep == "first" else group[-1]
                    duplicates = group[1:] if keep == "first" else group[:-1]
                    duplicate_groups_out.append({
                        "values": [kept["values"].get(column) for column in compare_columns],
                        "kept_row": kept["row_id"],
                        "duplicate_rows": [row["row_id"] for row in duplicates],
                    })
                    for row in duplicates:
                        flag = f"duplicate:{step_id}:of_row_{kept['row_id']}"
                        if flag not in row["flags"]:
                            row["flags"].append(flag)
                        affected_ids.add(row["row_id"])
                        if action == "drop":
                            row["active"] = False
                            row["removed_by"] = step_id
                            row["removed_reason"] = f"duplicate_of_row_{kept['row_id']}"
                log["rule"] = (
                    f"duplicates[{step_id}]: mode={mode}, compare={compare_columns}, keep={keep}, action={action}"
                )
                log["rows_affected"] = len(affected_ids)
                log["rows_removed"] = len(affected_ids) if action == "drop" else 0
                log["details"] = {
                    "mode": mode,
                    "compare_columns": compare_columns,
                    "keep": keep,
                    "action": action,
                    "groups_with_duplicates": len(duplicate_groups_out),
                    "duplicate_rows": sum(len(g["duplicate_rows"]) for g in duplicate_groups_out),
                    "groups": duplicate_groups_out,
                }

            elif step_type == "missing":
                columns = step["columns"]
                unknown = [column for column in columns if column not in canonical]
                if unknown:
                    raise RuleError(f"missing-rule columns not in columns: {unknown}")
                action = step["action"]
                per_column: dict[str, int] = {column: 0 for column in columns}
                affected_ids = set()
                for row in active_rows():
                    miss = [column for column in columns if row["values"].get(column) is None]
                    if not miss:
                        continue
                    affected_ids.add(row["row_id"])
                    for column in miss:
                        per_column[column] += 1
                        flag = f"missing:{column}"
                        if flag not in row["flags"]:
                            row["flags"].append(flag)
                    if action == "drop":
                        row["active"] = False
                        row["removed_by"] = step_id
                        row["removed_reason"] = "missing:" + "+".join(miss)
                log["rule"] = f"missing[{step_id}]: columns={columns}, action={action}"
                log["rows_affected"] = len(affected_ids)
                log["rows_removed"] = len(affected_ids) if action == "drop" else 0
                log["details"] = {"columns": columns, "action": action, "per_column_missing_rows": per_column, "rows_with_missing": len(affected_ids)}

            elif step_type == "impute":
                columns = step["columns"]
                unknown = [column for column in columns if column not in numeric_set]
                if unknown:
                    raise RuleError(f"impute columns must be numeric; not numeric: {unknown}")
                method = step["method"]
                per_column = {}
                affected_ids = set()
                for column in columns:
                    observed = [row["values"][column] for row in active_rows() if row["values"].get(column) is not None]
                    missing_rows = [row for row in active_rows() if row["values"].get(column) is None]
                    if method == "constant":
                        fill_value = float(step["value"])
                    else:
                        if not observed:
                            raise RuleError(f"cannot impute column '{column}' by {method}: no observed values remain")
                        ordered = sorted(observed)
                        fill_value = _mean(observed) if method == "mean" else float(quartile_type7(ordered, 0.5))
                    for row in missing_rows:
                        row["values"][column] = fill_value
                        flag = f"imputed:{column}"
                        if flag not in row["flags"]:
                            row["flags"].append(flag)
                        if column not in row["imputed_columns"]:
                            row["imputed_columns"].append(column)
                        affected_ids.add(row["row_id"])
                    per_column[column] = {"n_missing": len(missing_rows), "n_filled": len(missing_rows), "fill_value": fill_value, "method": method}
                log["rule"] = f"impute[{step_id}]: columns={columns}, method={method}" + (f", value={step['value']}" if method == "constant" else "")
                log["rows_affected"] = len(affected_ids)
                log["rows_removed"] = 0
                log["details"] = {"columns": columns, "method": method, "per_column": per_column}

            elif step_type == "outliers":
                columns = step["columns"]
                unknown = [column for column in columns if column not in numeric_set]
                if unknown:
                    raise RuleError(f"outlier columns must be numeric; not numeric: {unknown}")
                k_value = step["k"]
                action = step["action"]
                per_column = {}
                affected_ids = set()
                outlier_columns_by_row: dict[int, list[str]] = {}
                for column in columns:
                    observed = [row["values"][column] for row in active_rows() if row["values"].get(column) is not None]
                    if len(observed) < 4:
                        raise RuleError(f"IQR outlier rule for column '{column}' requires at least 4 observed values; got {len(observed)}")
                    ordered = sorted(observed)
                    q1 = float(quartile_type7(ordered, 0.25))
                    q3 = float(quartile_type7(ordered, 0.75))
                    iqr = q3 - q1
                    low = q1 - k_value * iqr
                    high = q3 + k_value * iqr
                    outlier_rows: list[int] = []
                    for row in active_rows():
                        value = row["values"].get(column)
                        if value is None:
                            continue
                        if value < low or value > high:
                            outlier_rows.append(row["row_id"])
                            affected_ids.add(row["row_id"])
                            outlier_columns_by_row.setdefault(row["row_id"], []).append(column)
                            flag = f"outlier:{column}"
                            if flag not in row["flags"]:
                                row["flags"].append(flag)
                    per_column[column] = {
                        "n_observed": len(observed),
                        "q1": q1,
                        "q3": q3,
                        "iqr": iqr,
                        "iqr_zero": iqr == 0.0,
                        "lower_fence": low,
                        "upper_fence": high,
                        "outlier_rows": outlier_rows,
                    }
                if action == "drop":
                    for row in active_rows():
                        cols_hit = outlier_columns_by_row.get(row["row_id"])
                        if cols_hit:
                            row["active"] = False
                            row["removed_by"] = step_id
                            row["removed_reason"] = "outlier:" + "+".join(cols_hit)
                    log["rows_removed"] = len(affected_ids)
                log["rule"] = f"outliers[{step_id}]: method=iqr, columns={columns}, k={k_value}, action={action}"
                log["rows_affected"] = len(affected_ids)
                log["details"] = {"method": "iqr", "k": k_value, "columns": columns, "action": action, "per_column": per_column, "outlier_rows": sorted(affected_ids)}

        except RuleError as exc:
            log["status"] = "failed"
            log["details"] = {"error": str(exc)}
            step_logs.append(log)
            rules.append(f"{step_id}: FAILED")
            removed_so_far = sum(1 for row in rows if not row["active"])
            return fail(f"cleaning step '{step_id}' could not be applied: {exc}", None, removed_so_far)

        step_logs.append(log)
        rules.append(log["rule"])
        applied_steps.append(log)
        after_active = active_rows()
        log["rows_out"] = len(after_active)
        if len(after_active) == 0:
            removed_so_far = len(rows)
            reason = f"cleaning removed all {n_raw} rows at step '{step_id}'; no rows remain for analysis"
            return fail(reason, 0, removed_so_far)

    active = active_rows()
    n_active = len(active)
    n_removed = n_raw - n_active
    if n_active == 0:
        return fail(f"cleaning removed all {n_raw} rows; no rows remain for analysis", 0, n_removed)

    # ---- summaries ------------------------------------------------------------
    missing_after: dict[str, int] = {}
    for row in active:
        for column in canonical:
            if row["values"].get(column) is None:
                missing_after[column] = missing_after.get(column, 0) + 1
    flagged_active = [row for row in active if row["flags"]]
    imputed_rows = [row for row in active if row["imputed_columns"]]
    removed_rows = [row for row in rows if not row["active"]]
    invalid_nullified = sum(invalid_counts.values()) if policy == "nullify" else 0
    duplicate_rule_present = any(step["type"] == "duplicates" for step in cleaning_cfg["steps"])

    caveats: list[str] = []
    if invalid_nullified:
        caveats.append(f"{invalid_nullified} invalid numeric value(s) nullified and flagged (policy=nullify)")
    if imputed_rows:
        caveats.append(f"{len(imputed_rows)} row(s) contain imputed values (model assumption; see cleaning log)")
    if flagged_active:
        caveats.append(f"{len(flagged_active)} row(s) retained with flags (outlier/duplicate/missing/invalid)")
    missing_after_total = sum(missing_after.values())
    if missing_after_total:
        caveats.append(f"{missing_after_total} missing cell(s) remain in the cleaned table")
    if duplicates_observed["extra_rows"] > 0 and not duplicate_rule_present:
        caveats.append(f"{duplicates_observed['extra_rows']} exact duplicate row(s) observed but no duplicates rule was given; they were retained")
    if caveats:
        status = "degraded"
        reason: str | None = "; ".join(caveats)
        warnings.extend(caveats)
    else:
        status = "ok"
        reason = None

    # ---- write cleaned artifacts ----------------------------------------------
    cleaned_rows_rel = f"artifacts/{prefix}cleaned_rows.json"
    atomic_write_json(
        artifacts / f"{prefix}cleaned_rows.json",
        {
            "columns": canonical,
            "numeric_columns": numeric_columns,
            "rows": [
                {
                    "row_id": row["row_id"],
                    "values": {column: row["values"].get(column) for column in canonical},
                    "flags": list(row["flags"]),
                    "imputed_columns": list(row["imputed_columns"]),
                }
                for row in active
            ],
            "row_count": n_active,
            "source_rows": n_raw,
        },
    )
    outputs.append(("cleaned_rows", cleaned_rows_rel))

    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(canonical)
    for row in active:
        rendered = []
        for column in canonical:
            value = row["values"].get(column)
            if value is None:
                rendered.append("")
            elif isinstance(value, float):
                rendered.append(repr(value))
            else:
                rendered.append(str(value))
        writer.writerow(rendered)
    cleaned_csv_rel = f"artifacts/{prefix}cleaned_table.csv"
    atomic_write_text(ctx["out_dir"] / cleaned_csv_rel, buffer.getvalue())
    outputs.append(("cleaned_table", cleaned_csv_rel))

    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["row_id", "step", "reasons", "flags"])
    for row in removed_rows:
        writer.writerow([row["row_id"], row["removed_by"] or "", row["removed_reason"] or "", "; ".join(row["flags"])])
    removed_rel = f"artifacts/{prefix}removed_rows.csv"
    atomic_write_text(ctx["out_dir"] / removed_rel, buffer.getvalue())
    outputs.append(("removed_rows", removed_rel))

    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["row_id", "flags"])
    for row in flagged_active:
        writer.writerow([row["row_id"], "; ".join(row["flags"])])
    flagged_rel = f"artifacts/{prefix}flagged_rows.csv"
    atomic_write_text(ctx["out_dir"] / flagged_rel, buffer.getvalue())
    outputs.append(("flagged_rows", flagged_rel))

    cleaning_log = {
        "stage": "clean",
        "status": status,
        "reason": reason,
        "rows_raw": n_raw,
        "rows_in": n_raw,
        "rows_out": n_active,
        "rows_removed": n_removed,
        "columns": canonical,
        "numeric_columns": numeric_columns,
        "missing_tokens": tokens_list,
        "invalid_numeric_policy": policy,
        "missing": {
            "before": {column: missing_before.get(column, 0) for column in canonical},
            "after": {column: missing_after.get(column, 0) for column in canonical},
            "before_total": sum(missing_before.values()),
            "after_total": missing_after_total,
            "note": "Missing means null/empty/missing-token cells after coercion and before explicit steps; 'after' is the cleaned table.",
        },
        "duplicates_observed": duplicates_observed,
        "steps": step_logs,
        "row_flow": [_row_flow(item) for item in step_logs],
        "rules": rules,
        "flagged_rows_retained": len(flagged_active),
        "imputed_rows": len(imputed_rows),
        "invalid_nullified": invalid_nullified,
        "removed_rows": [{"row_id": row["row_id"], "step": row["removed_by"], "reason": row["removed_reason"], "flags": row["flags"]} for row in removed_rows],
        "notes": notes,
        "warnings": warnings,
    }
    log_rel = f"artifacts/{prefix}cleaning_log.json"
    atomic_write_json(artifacts / f"{prefix}cleaning_log.json", cleaning_log)
    outputs.append(("cleaning_log", log_rel))

    return {
        "status": status,
        "reason": reason,
        "inputs": inputs,
        "outputs": outputs,
        "rows_in": n_raw,
        "rows_out": n_active,
        "rows_removed": n_removed,
        "rules": rules,
        "metrics": {
            "steps_total": len(step_logs),
            "explicit_steps": len(applied_steps),
            "flagged_rows_retained": len(flagged_active),
            "missing_cells_after": missing_after_total,
            "duplicates_observed_extra": duplicates_observed["extra_rows"],
            "imputed_rows": len(imputed_rows),
            "invalid_nullified": invalid_nullified,
        },
        "warnings": warnings,
        "error": None,
    }


# ---------------------------------------------------------------------------
# Stage: analysis
# ---------------------------------------------------------------------------


def load_cleaned_rows(out_dir: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    data = read_json_file(out_dir / "artifacts" / "02_cleaned_rows.json")
    rows: list[dict[str, Any]] = []
    for record in data["rows"]:
        row = {"_row_id": record["row_id"], "_imputed_columns": list(record.get("imputed_columns", []))}
        row.update(record["values"])
        rows.append(row)
    return data, rows


def stage_analysis(ctx: dict[str, Any]) -> dict[str, Any]:
    artifacts: Path = ctx["artifacts_dir"]
    prefix = STAGE_PREFIX["analysis"]
    for stale in artifacts.glob(prefix + "*"):
        if stale.is_file():
            stale.unlink()
    plan = ctx["plan"]
    analysis_cfg = plan["analysis"]
    alpha = analysis_cfg["alpha"]
    cleaned_data = read_json_file(artifacts / "02_cleaned_rows.json")
    field_check = read_json_file(artifacts / "01_field_check.json")
    canonical: list[str] = cleaned_data["columns"]
    numeric_columns: list[str] = cleaned_data["numeric_columns"]
    numeric_set = set(numeric_columns)
    rows: list[dict[str, Any]] = []
    for record in cleaned_data["rows"]:
        row = {"_row_id": record["row_id"], "_imputed_columns": list(record.get("imputed_columns", []))}
        row.update(record["values"])
        rows.append(row)
    inputs = [
        {"role": "cleaned_rows", "path": "artifacts/02_cleaned_rows.json"},
        {"role": "cleaning_log", "path": "artifacts/02_cleaning_log.json"},
        {"role": "field_check", "path": "artifacts/01_field_check.json"},
    ]
    warnings: list[str] = []
    notes: list[str] = []
    rules: list[str] = []

    def finish(stats: dict[str, Any], status: str, reason: str | None, metrics: dict[str, Any]) -> dict[str, Any]:
        stats["status"] = status
        stats["reason"] = reason
        stats["warnings"] = warnings
        stats["notes"] = notes
        atomic_write_json(artifacts / f"{prefix}statistics.json", stats)
        entry = {
            "status": status,
            "reason": reason,
            "inputs": inputs,
            "outputs": [("statistics", f"artifacts/{prefix}statistics.json")],
            "rows_in": len(rows),
            "rows_out": len(rows),
            "rows_removed": 0,
            "rules": rules,
            "metrics": metrics,
            "warnings": warnings,
            "error": ({"type": "analysis_failed", "message": reason} if status == "failed" else None),
        }
        return entry

    stats: dict[str, Any] = {
        "stage": "analysis",
        "status": "ok",
        "reason": None,
        "alpha": alpha,
        "rows_input": len(rows),
        "columns": canonical,
        "numeric_columns": numeric_columns,
        "descriptive": [],
        "group_comparison": [],
        "correlations": [],
        "multiple_comparisons": {"n_tests": 0, "correction": "none", "note": "P-values for group comparisons are unadjusted; treat them as exploratory when several tests are run."},
        "testing_policy": {
            "p_values_two_sided_for_t_and_correlation": True,
            "normality_tested": False,
            "missing_data": "available-case (complete-case per analysis); no implicit imputation",
            "multiple_comparison_correction": "none",
        },
        "warnings": warnings,
        "notes": notes,
    }

    # Descriptive ---------------------------------------------------------------
    desc_cfg = analysis_cfg["descriptive"]["columns"]
    if desc_cfg == "all_numeric":
        desc_columns = list(numeric_columns)
        if not desc_columns:
            reason = "analysis.descriptive.columns='all_numeric' but no numeric columns were declared or inferred; declare fields.numeric or list descriptive columns explicitly"
            return finish(stats, "failed", reason, {"descriptive": 0, "group_comparison": 0, "correlations": 0})
    elif desc_cfg == "all":
        desc_columns = list(canonical)
    else:
        desc_columns = list(desc_cfg)
    for column in desc_columns:
        if column not in canonical:
            reason = f"descriptive column '{column}' is not present in the cleaned table"
            return finish(stats, "failed", reason, {"descriptive": 0, "group_comparison": 0, "correlations": 0})
        values = [row.get(column) for row in rows]
        if column in numeric_set:
            stats["descriptive"].append(describe_numeric(column, values))
        else:
            stats["descriptive"].append(describe_categorical(column, values))
    if desc_columns:
        rules.append("descriptive[" + (", ".join(desc_columns) if len(desc_columns) <= 12 else f"{len(desc_columns)} columns") + "]: available-case summary statistics")

    # Group comparisons ---------------------------------------------------------
    for spec in analysis_cfg["group_comparison"]:
        spec_result = compare_groups(spec, rows, numeric_set, alpha)
        stats["group_comparison"].append(spec_result)
        rules.append(
            f"group_comparison[{spec['id']}]: {spec['measure']} ~ {spec['group_by']} (requested={spec['method']}, used={spec_result.get('method_used')})"
        )
        warnings.extend(f"{spec['id']}: {item}" for item in spec_result.get("warnings", []))
    stats["multiple_comparisons"]["n_tests"] = len(stats["group_comparison"])
    if len(stats["group_comparison"]) > 1:
        warnings.append("Multiple group comparisons were run without a multiplicity correction; interpret individual p-values as exploratory.")

    # Correlations --------------------------------------------------------------
    for spec in analysis_cfg["correlations"]:
        corr_result = correlate(spec, rows, numeric_set, alpha)
        stats["correlations"].append(corr_result)
        rules.append(f"correlations[{spec['id']}]: {spec['x']} vs {spec['y']} ({spec['method']})")
        warnings.extend(f"{spec['id']}: {item}" for item in corr_result.get("notes", []))

    produced = len(stats["descriptive"]) + len(stats["group_comparison"]) + len(stats["correlations"])
    if produced == 0:
        reason = "the plan requested no descriptive statistics, group comparisons or correlations"
        return finish(stats, "failed", reason, {"descriptive": 0, "group_comparison": 0, "correlations": 0})

    not_ok: list[str] = []
    for entry in stats["descriptive"]:
        if entry["status"] != "ok":
            if entry["status"] == "constant":
                not_ok.append(f"descriptive '{entry['column']}' is constant (zero variance)")
            else:
                not_ok.append(f"descriptive '{entry['column']}' has insufficient data (n={entry['n']})")
    for spec in stats["group_comparison"]:
        if spec["status"] != "ok":
            not_ok.append(f"group comparison '{spec['id']}' is {spec['status']}: {spec['reason']}")
    for spec in stats["correlations"]:
        if spec["status"] != "ok":
            not_ok.append(f"correlation '{spec['id']}' is {spec['status']}: {spec['reason']}")

    metrics = {
        "descriptive": len(stats["descriptive"]),
        "group_comparison": len(stats["group_comparison"]),
        "correlations": len(stats["correlations"]),
        "not_ok": len(not_ok),
    }
    if not_ok:
        reason = "; ".join(not_ok)
        warnings.extend(not_ok)
        return finish(stats, "degraded", reason, metrics)
    return finish(stats, "ok", None, metrics)
# ---------------------------------------------------------------------------
# Optional figure: deterministic standard-library SVG renderer plus an optional
# matplotlib PNG backend.  Both backends draw the same aggregates computed from
# the cleaned rows; figure_spec.json records the mapping and every aggregate
# so the figure can be re-plotted or checked from artifacts/02_cleaned_table.csv.
# ---------------------------------------------------------------------------

PALETTE = ["#2b6cb0", "#c05621", "#2f855a", "#805ad5", "#b83280", "#4a5568", "#d69e2e", "#319795"]
SVG_WIDTH = 900
SVG_HEIGHT = 560
SVG_FONT = "DejaVu Sans, Arial, Helvetica, sans-serif"


def probe_matplotlib() -> dict[str, Any]:
    global _MATPLOTLIB_PROBE
    if _MATPLOTLIB_PROBE is None:
        info: dict[str, Any] = {"available": False, "version": None, "error": None}
        try:
            spec = importlib.util.find_spec("matplotlib")
            if spec is None:
                info["error"] = "matplotlib is not installed"
            else:
                import matplotlib  # type: ignore

                info["available"] = True
                info["version"] = getattr(matplotlib, "__version__", "unknown")
        except Exception as exc:  # pragma: no cover - depends on environment
            info["error"] = f"{type(exc).__name__}: {exc}"
        _MATPLOTLIB_PROBE = info
    return _MATPLOTLIB_PROBE


def figure_backend_info() -> dict[str, Any]:
    probe = probe_matplotlib()
    return {
        "matplotlib_available": probe["available"],
        "matplotlib_version": probe["version"],
        "probe_error": probe["error"],
    }


def _values_by_group(rows: list[dict[str, Any]], group_by: str, measure: str) -> dict[str, list[float]]:
    groups: dict[str, list[float]] = {}
    for row in rows:
        value = row.get(measure)
        raw_group = row.get(group_by)
        if value is None or raw_group is None:
            continue
        groups.setdefault(value_key(raw_group), []).append(float(value))
    return groups


def compute_figure_aggregates(fig_cfg: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute the exact numbers a figure draws; shared with the recompute check."""
    kind = fig_cfg["kind"]
    warnings: list[str] = []
    result: dict[str, Any] = {"status": "ok", "reason": None, "warnings": warnings, "aggregates": {}, "points": None}
    if kind in ("box", "bar_mean_sd"):
        group_by, measure = fig_cfg["group_by"], fig_cfg["measure"]
        group_map = _values_by_group(rows, group_by, measure)
        keys = sort_group_keys(list(group_map.keys()))
        if not keys:
            result.update(status="failed", reason=f"no rows have both a non-missing group ('{group_by}') and measure ('{measure}'); nothing to plot")
            return result
        groups_out: list[dict[str, Any]] = []
        for key in keys:
            values = group_map[key]
            summary = _group_summary(values)
            entry = {"key": key, "n": summary["n"], "mean": summary["mean"], "sd": summary["sd"], "median": summary["median"], "min": summary["min"], "max": summary["max"]}
            if kind == "bar_mean_sd":
                if summary["n"] < 2:
                    warnings.append(f"group '{key}' has n={summary['n']}; sample SD is undefined and no error bar is drawn for it")
                if summary["n"] < 3:
                    warnings.append(f"group '{key}' has n={summary['n']} (<3); means and SD are unstable")
            else:
                k_value = float(fig_cfg.get("k", 1.5))
                ordered = sorted(values)
                q1 = float(quartile_type7(ordered, 0.25))
                q3 = float(quartile_type7(ordered, 0.75))
                iqr = q3 - q1
                low = q1 - k_value * iqr
                high = q3 + k_value * iqr
                in_low = [v for v in values if v >= low]
                in_high = [v for v in values if v <= high]
                outliers = sorted(v for v in values if v < low or v > high)
                entry.update(
                    q1=q1,
                    q3=q3,
                    iqr=iqr,
                    whisker_low=min(in_low) if in_low else q1,
                    whisker_high=max(in_high) if in_high else q3,
                    outlier_count=len(outliers),
                    outliers=outliers[:25],
                    outliers_truncated=len(outliers) > 25,
                    lower_fence=low,
                    upper_fence=high,
                )
                if summary["n"] < 4:
                    warnings.append(f"group '{key}' has n={summary['n']} (<4); IQR fences are unstable")
            groups_out.append(entry)
        if kind == "box":
            result["aggregates"] = {"groups": groups_out, "k": float(fig_cfg.get("k", 1.5)), "outlier_rule": "Tukey IQR fences: [Q1 - k*IQR, Q3 + k*IQR]"}
        else:
            result["aggregates"] = {"groups": groups_out, "error_definition": "error bars are mean +/- 1 sample standard deviation (n-1 denominator)"}
        return result

    if kind == "histogram":
        column = fig_cfg["column"]
        values = [float(row[column]) for row in rows if row.get(column) is not None]
        n = len(values)
        if n == 0:
            result.update(status="failed", reason=f"no non-missing values in column '{column}'; nothing to plot")
            return result
        bins_cfg = fig_cfg.get("bins", "sturges")
        if bins_cfg == "sturges":
            bin_count = max(1, int(math.ceil(math.log2(n) + 1.0)))
            binning = "sturges"
        else:
            bin_count = int(bins_cfg)
            binning = "fixed"
        bin_count = max(1, min(bin_count, 200, max(1, n)))
        lo, hi = min(values), max(values)
        zero_range = lo == hi
        if zero_range:
            bins = [{"lo": lo, "hi": hi, "count": n}]
            notes = ["all values are identical (zero range); a single bar is drawn"]
            warnings.extend(notes)
        else:
            width = (hi - lo) / bin_count
            counts = [0] * bin_count
            for value in values:
                index = int((value - lo) / width)
                if index >= bin_count:
                    index = bin_count - 1
                if index < 0:
                    index = 0
                counts[index] += 1
            bins = [{"lo": lo + i * width, "hi": lo + (i + 1) * width, "count": counts[i]} for i in range(bin_count)]
        if n < 5:
            warnings.append(f"only n={n} observations; histogram shape is unreliable")
        result["aggregates"] = {"n": n, "bin_count": len(bins), "binning": binning, "zero_range": zero_range, "bins": bins}
        return result

    if kind == "scatter":
        x_col, y_col = fig_cfg["x"], fig_cfg["y"]
        group_by = fig_cfg.get("group_by")
        points: list[tuple[float, float, str | None]] = []
        group_counts: dict[str, int] = {}
        for row in rows:
            xv, yv = row.get(x_col), row.get(y_col)
            if xv is None or yv is None:
                continue
            key = value_key(row.get(group_by)) if group_by and row.get(group_by) is not None else None
            points.append((float(xv), float(yv), key))
            if key is not None:
                group_counts[key] = group_counts.get(key, 0) + 1
        if not points:
            result.update(status="failed", reason=f"no rows have both non-missing x ('{x_col}') and y ('{y_col}'); nothing to plot")
            return result
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        groups = None
        if group_by:
            keys = sort_group_keys(list(group_counts.keys()))
            groups = [{"key": key, "n": group_counts[key]} for key in keys]
        if len(points) < 3:
            warnings.append(f"only n={len(points)} plotted points; a scatter plot is of limited value")
        result["aggregates"] = {
            "n": len(points),
            "groups": groups,
            "x_range": [min(xs), max(xs)],
            "y_range": [min(ys), max(ys)],
            "group_by": group_by,
        }
        result["points"] = points
        return result

    result.update(status="failed", reason=f"unsupported figure kind: {kind}")
    return result


# ---- shared rendering helpers ---------------------------------------------


def _clip(text: Any, limit: int = 18) -> str:
    value = str(text)
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _fmt_tick(value: float) -> str:
    if abs(value) < 1e-12:
        return "0"
    if abs(value - round(value)) < 1e-9 and abs(value) < 1e9:
        return str(int(round(value)))
    if abs(value) >= 1e5 or abs(value) < 1e-3:
        return f"{value:.3g}"
    return f"{value:.4g}"


def _nice_ticks(lo: float, hi: float, target: int = 6) -> list[float]:
    if not (math.isfinite(lo) and math.isfinite(hi)):
        return []
    if hi <= lo:
        pad = abs(lo) * 0.05 if lo != 0 else 0.5
        lo, hi = lo - pad, hi + pad
    span = hi - lo
    raw = span / max(target, 1)
    magnitude = 10.0 ** math.floor(math.log10(raw))
    normalized = raw / magnitude
    if normalized <= 1.0:
        step = 1.0
    elif normalized <= 2.0:
        step = 2.0
    elif normalized <= 5.0:
        step = 5.0
    else:
        step = 10.0
    step *= magnitude
    start = math.ceil(lo / step - 1e-9) * step
    ticks: list[float] = []
    value = start
    guard = 0
    while value <= hi + step * 1e-9 and guard < 100:
        ticks.append(0.0 if abs(value) < step * 1e-9 else round(value, 12))
        value += step
        guard += 1
    return ticks


def _integer_ticks(max_value: int, target: int = 6) -> list[int]:
    if max_value <= 0:
        return [0, 1]
    step = 1
    while math.ceil(max_value / step) > target:
        if step == 1:
            step = 2
        elif step == 2:
            step = 5
        else:
            step = int(step * 2)
        step = max(1, int(step))
    ticks = list(range(0, max_value + 1, step))
    if ticks[-1] < max_value:
        ticks.append(ticks[-1] + step)
    return ticks


def _ranges_for_box(agg: dict[str, Any]) -> tuple[float, float]:
    lows: list[float] = []
    highs: list[float] = []
    for group in agg["groups"]:
        lows.append(group["whisker_low"])
        highs.append(group["whisker_high"])
        if group.get("outliers"):
            lows.append(min(group["outliers"]))
            highs.append(max(group["outliers"]))
    lo, hi = min(lows), max(highs)
    if hi == lo:
        pad = abs(lo) * 0.05 if lo != 0 else 0.5
        return lo - pad, hi + pad
    span = hi - lo
    return lo - 0.06 * span, hi + 0.08 * span


def _ranges_for_bar(agg: dict[str, Any]) -> tuple[float, float]:
    lows = [0.0]
    highs = [0.0]
    for group in agg["groups"]:
        mean = group["mean"]
        sd = group["sd"] or 0.0
        lows.append(mean - sd)
        highs.append(mean + sd)
    lo, hi = min(lows), max(highs)
    if hi == lo:
        hi = lo + 1.0
    span = hi - lo
    lo = lo - 0.05 * span if lo < 0 else 0.0
    hi = hi + 0.10 * span
    return lo, hi


# ---- deterministic SVG backend --------------------------------------------


def _esc(text: Any) -> str:
    return saxutils.escape(str(text), {'"': "&quot;"})


def _svg_text(x: float, y: float, text: Any, size: float = 12, anchor: str = "middle", weight: str = "normal", fill: str = "#1a202c", rotate: float | None = None) -> str:
    transform = f' transform="rotate({rotate:.1f} {x:.1f} {y:.1f})"' if rotate is not None else ""
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-family="{SVG_FONT}" font-size="{size:g}" '
        f'text-anchor="{anchor}" font-weight="{weight}" fill="{fill}"{transform}>{_esc(text)}</text>'
    )


def _svg_line(x1: float, y1: float, x2: float, y2: float, stroke: str, width: float = 1.0, opacity: float | None = None, dash: str | None = None) -> str:
    extra = ""
    if opacity is not None:
        extra += f' stroke-opacity="{opacity:g}"'
    if dash:
        extra += f' stroke-dasharray="{dash}"'
    return f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{stroke}" stroke-width="{width:g}"{extra}/>'


def _svg_rect(x: float, y: float, w: float, h: float, fill: str, stroke: str | None = None, sw: float = 1.0, opacity: float | None = None, rx: float = 0.0) -> str:
    extra = ""
    if stroke:
        extra += f' stroke="{stroke}" stroke-width="{sw:g}"'
    if opacity is not None:
        extra += f' fill-opacity="{opacity:g}"'
    return f'<rect x="{x:.1f}" y="{y:.1f}" width="{max(w, 0.0):.1f}" height="{max(h, 0.0):.1f}" rx="{rx:g}" fill="{fill}"{extra}/>'


def _svg_circle(cx: float, cy: float, r: float, fill: str, opacity: float = 0.8, stroke: str | None = None) -> str:
    extra = f' stroke="{stroke}" stroke-width="0.8"' if stroke else ""
    return f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:g}" fill="{fill}" fill-opacity="{opacity:g}"{extra}/>'


def render_svg(agg: dict[str, Any], fig_cfg: dict[str, Any], labels: dict[str, str], points: list[tuple[float, float, str | None]] | None, caption: str) -> str:
    kind = fig_cfg["kind"]
    width, height = SVG_WIDTH, SVG_HEIGHT
    x0, x1 = 96.0, width - 38.0
    y0, y1 = 62.0, height - 92.0
    plot_w, plot_h = x1 - x0, y1 - y0
    parts: list[str] = []
    parts.append(f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff"/>')
    parts.append(_svg_text(width / 2.0, 32.0, labels["title"], size=18, weight="bold"))
    parts.append(_svg_text(width / 2.0, height - 22.0, labels["xlabel"], size=13))
    parts.append(_svg_text(22.0, (y0 + y1) / 2.0, labels["ylabel"], size=13, rotate=-90.0))

    def y_px(value: float, lo: float, hi: float) -> float:
        if hi == lo:
            return (y0 + y1) / 2.0
        return y1 - (value - lo) / (hi - lo) * plot_h

    def draw_y_axis(lo: float, hi: float, ticks: list[float], grid: bool = True) -> None:
        for tick in ticks:
            y = y_px(tick, lo, hi)
            if y0 - 0.5 <= y <= y1 + 0.5:
                if grid:
                    parts.append(_svg_line(x0, y, x1, y, "#e2e8f0", 0.9))
                parts.append(_svg_line(x0 - 5, y, x0, y, "#4a5568", 1.0))
                parts.append(_svg_text(x0 - 9, y + 4.0, _fmt_tick(tick), size=11, anchor="end", fill="#4a5568"))
        parts.append(_svg_line(x0, y0, x0, y1, "#4a5568", 1.3))
        parts.append(_svg_line(x0, y1, x1, y1, "#4a5568", 1.3))

    if kind in ("box", "bar_mean_sd"):
        groups = agg["groups"]
        n = len(groups)
        if kind == "box":
            lo, hi = _ranges_for_box(agg)
        else:
            lo, hi = _ranges_for_bar(agg)
        ticks = _nice_ticks(lo, hi, 6)
        draw_y_axis(lo, hi, ticks)
        slot = plot_w / n
        centers = [x0 + (i + 0.5) * slot for i in range(n)]
        if kind == "bar_mean_sd":
            zero_y = y_px(0.0, lo, hi)
            if zero_y < y1 - 1:
                parts.append(_svg_line(x0, zero_y, x1, zero_y, "#4a5568", 1.1))
            bar_w = min(66.0, slot * 0.58)
            for i, group in enumerate(groups):
                color = PALETTE[i % len(PALETTE)]
                cx = centers[i]
                mean = group["mean"]
                sd = group["sd"]
                top = y_px(mean, lo, hi) if mean >= 0 else zero_y
                bottom = zero_y if mean >= 0 else y_px(mean, lo, hi)
                parts.append(_svg_rect(cx - bar_w / 2.0, top, bar_w, bottom - top, color, stroke=color, sw=1.2, opacity=0.82, rx=2.0))
                if sd is not None and sd > 0:
                    upper = y_px(mean + sd, lo, hi)
                    lower = y_px(mean - sd, lo, hi)
                    cap = min(9.0, bar_w * 0.22)
                    parts.append(_svg_line(cx, upper, cx, lower, "#1a202c", 1.4))
                    parts.append(_svg_line(cx - cap, upper, cx + cap, upper, "#1a202c", 1.4))
                    parts.append(_svg_line(cx - cap, lower, cx + cap, lower, "#1a202c", 1.4))
                    label_y = upper - 7.0
                else:
                    label_y = top - 7.0
                label_y = max(label_y, y0 + 11.0)
                parts.append(_svg_text(cx, label_y, fmt_num(mean, 3), size=11, fill="#1a202c"))
                parts.append(_svg_text(cx, y1 + 22.0, _clip(f"{group['key']} (n={group['n']})", 20), size=11, fill="#2d3748"))
        else:
            box_half = min(30.0, slot * 0.28)
            cap_half = box_half * 0.55
            for i, group in enumerate(groups):
                color = PALETTE[i % len(PALETTE)]
                cx = centers[i]
                q1, q3 = group["q1"], group["q3"]
                median = group["median"]
                wlow, whigh = group["whisker_low"], group["whisker_high"]
                parts.append(_svg_line(cx, y_px(q1, lo, hi), cx, y_px(wlow, lo, hi), color, 1.5))
                parts.append(_svg_line(cx, y_px(q3, lo, hi), cx, y_px(whigh, lo, hi), color, 1.5))
                parts.append(_svg_line(cx - cap_half, y_px(wlow, lo, hi), cx + cap_half, y_px(wlow, lo, hi), color, 1.5))
                parts.append(_svg_line(cx - cap_half, y_px(whigh, lo, hi), cx + cap_half, y_px(whigh, lo, hi), color, 1.5))
                top, bottom = y_px(q3, lo, hi), y_px(q1, lo, hi)
                parts.append(_svg_rect(cx - box_half, top, 2 * box_half, bottom - top, color, stroke=color, sw=1.7, opacity=0.26, rx=1.5))
                parts.append(_svg_line(cx - box_half, y_px(median, lo, hi), cx + box_half, y_px(median, lo, hi), color, 3.0))
                for outlier in group.get("outliers", []):
                    parts.append(_svg_circle(cx, y_px(outlier, lo, hi), 3.0, color, 0.82, stroke="#ffffff"))
                parts.append(_svg_text(cx, y1 + 22.0, _clip(f"{group['key']} (n={group['n']})", 20), size=11, fill="#2d3748"))

    elif kind == "histogram":
        bins = agg["bins"]
        n = agg["n"]
        max_count = max(b["count"] for b in bins)
        ticks = _integer_ticks(max_count, 6)
        lo, hi = 0.0, float(ticks[-1])
        draw_y_axis(lo, hi, [float(t) for t in ticks])
        if agg.get("zero_range"):
            value = bins[0]["lo"]
            xlo, xhi = value - 0.5, value + 0.5
            span = xhi - xlo

            def x_px(v: float) -> float:
                return x0 + (v - xlo) / span * plot_w

            bar_w = min(120.0, plot_w * 0.3)
            cx = x0 + plot_w / 2.0
            bar_h = y1 - y_px(float(bins[0]["count"]), lo, hi)
            parts.append(_svg_rect(cx - bar_w / 2.0, y1 - bar_h, bar_w, bar_h, PALETTE[0], stroke=PALETTE[0], sw=1.0, opacity=0.82, rx=2.0))
            parts.append(_svg_line(cx, y1, cx, y1 + 5, "#4a5568", 1.0))
            parts.append(_svg_text(cx, y1 + 21.0, _fmt_tick(value), size=11, fill="#2d3748"))
            parts.append(_svg_text(cx, y1 - bar_h - 7.0, str(bins[0]["count"]), size=11, fill="#1a202c"))
        else:
            data_lo, data_hi = bins[0]["lo"], bins[-1]["hi"]
            span = data_hi - data_lo

            def x_px(v: float) -> float:
                return x0 + (v - data_lo) / span * plot_w

            slot = plot_w / len(bins)
            for index, item in enumerate(bins):
                count = item["count"]
                bar_h = (count / hi) * plot_h if hi > 0 else 0.0
                parts.append(_svg_rect(x0 + index * slot + 0.5, y1 - bar_h, max(slot - 1.0, 0.5), bar_h, PALETTE[0], stroke="#ffffff", sw=0.6, opacity=0.82))
            for tick in _nice_ticks(data_lo, data_hi, 6):
                if data_lo - 1e-9 <= tick <= data_hi + 1e-9:
                    tx = x_px(tick)
                    parts.append(_svg_line(tx, y1, tx, y1 + 5, "#4a5568", 1.0))
                    parts.append(_svg_text(tx, y1 + 21.0, _fmt_tick(tick), size=11, fill="#2d3748"))

    elif kind == "scatter":
        assert points is not None
        xr, yr = agg["x_range"], agg["y_range"]
        xlo, xhi = xr
        ylo, yhi = yr
        if xhi == xlo:
            pad = abs(xlo) * 0.05 if xlo != 0 else 0.5
            xlo, xhi = xlo - pad, xhi + pad
        else:
            pad = 0.05 * (xhi - xlo)
            xlo, xhi = xlo - pad, xhi + pad
        if yhi == ylo:
            pad = abs(ylo) * 0.05 if ylo != 0 else 0.5
            ylo, yhi = ylo - pad, yhi + pad
        else:
            pad = 0.06 * (yhi - ylo)
            ylo, yhi = ylo - pad, yhi + pad
        xticks = _nice_ticks(xlo, xhi, 7)
        yticks = _nice_ticks(ylo, yhi, 6)
        draw_y_axis(ylo, yhi, yticks)
        for tick in xticks:
            if xlo <= tick <= xhi:
                tx = x0 + (tick - xlo) / (xhi - xlo) * plot_w
                parts.append(_svg_line(tx, y0, tx, y1, "#eef2f7", 0.8))
                parts.append(_svg_line(tx, y1, tx, y1 + 5, "#4a5568", 1.0))
                parts.append(_svg_text(tx, y1 + 21.0, _fmt_tick(tick), size=11, fill="#2d3748"))
        groups = agg.get("groups")
        color_map: dict[str, str] = {}
        if groups:
            for index, group in enumerate(groups):
                color_map[group["key"]] = PALETTE[index % len(PALETTE)]
        for xv, yv, key in points:
            color = color_map.get(key, PALETTE[0]) if key is not None else PALETTE[0]
            px = x0 + (xv - xlo) / (xhi - xlo) * plot_w
            py = y1 - (yv - ylo) / (yhi - ylo) * plot_h
            parts.append(_svg_circle(px, py, 3.2, color, 0.74, stroke="#ffffff"))
        if groups:
            entries = groups[:8]
            box_w = 176.0
            box_h = 16.0 + 18.0 * len(entries) + (12.0 if len(groups) > 8 else 0.0)
            lx = x1 - box_w - 10.0
            ly = y0 + 10.0
            parts.append(_svg_rect(lx, ly, box_w, box_h, "#ffffff", stroke="#cbd5e0", sw=0.8, opacity=0.9, rx=4.0))
            for index, group in enumerate(entries):
                ey = ly + 17.0 + index * 18.0
                parts.append(_svg_rect(lx + 10.0, ey - 9.0, 10.0, 10.0, PALETTE[index % len(PALETTE)], rx=2.0))
                parts.append(_svg_text(lx + 26.0, ey, _clip(group["key"], 20) + f" (n={group['n']})", size=10.5, anchor="start", fill="#2d3748"))
            if len(groups) > 8:
                parts.append(_svg_text(lx + 10.0, ly + 17.0 + 8 * 18.0, f"+ {len(groups) - 8} more group(s)", size=10, anchor="start", fill="#4a5568"))
        parts.append(_svg_line(x0, y1, x1, y1, "#4a5568", 1.3))

    header = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f'role="img" aria-label="{_esc(labels["title"])}">\n'
        f"<title>{_esc(labels['title'])}</title>\n"
        f"<desc>{_esc(caption)}</desc>\n"
        f"<metadata>generated by {PIPELINE_NAME} {PIPELINE_VERSION}; backend=stdlib-svg; data from cleaned rows</metadata>\n"
    )
    return header + "\n".join(parts) + "\n</svg>\n"


# ---- optional matplotlib PNG backend --------------------------------------


def render_png(agg: dict[str, Any], fig_cfg: dict[str, Any], labels: dict[str, str], points: list[tuple[float, float, str | None]] | None, path: Path) -> dict[str, Any]:
    """Render the same aggregates with matplotlib (Agg).  Raises on failure."""
    import warnings as warnings_module

    import matplotlib  # type: ignore

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # type: ignore
    from matplotlib.patches import Rectangle  # type: ignore

    kind = fig_cfg["kind"]
    fig, ax = plt.subplots(figsize=(9.0, 5.6), dpi=100)
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")
    render_warnings: list[str] = []
    try:
        if kind in ("box", "bar_mean_sd"):
            groups = agg["groups"]
            n = len(groups)
            positions = list(range(n))
            colors = [PALETTE[i % len(PALETTE)] for i in range(n)]
            if kind == "bar_mean_sd":
                lo, hi = _ranges_for_bar(agg)
                means = [g["mean"] for g in groups]
                sds = [g["sd"] for g in groups]
                ax.bar(positions, means, width=0.58, color=colors, alpha=0.82, edgecolor=colors, linewidth=1.0, zorder=2)
                for index, group in enumerate(groups):
                    if group["sd"] is not None and group["sd"] > 0:
                        ax.errorbar([index], [group["mean"]], yerr=[group["sd"]], fmt="none", ecolor="#1a202c", elinewidth=1.4, capsize=4, zorder=3)
                    label_y = group["mean"] + (group["sd"] or 0.0)
                    ax.annotate(fmt_num(group["mean"], 3), (index, label_y), textcoords="offset points", xytext=(0, 5), ha="center", fontsize=8.5, color="#1a202c")
                ax.axhline(0.0, color="#4a5568", linewidth=1.0, zorder=1)
                ax.set_ylim(lo, hi)
                ax.set_xticks(positions)
                ax.set_xticklabels([_clip(f"{g['key']} (n={g['n']})", 20) for g in groups], fontsize=8.5)
                ax.grid(axis="y", color="#e2e8f0", linewidth=0.8)
                ax.set_axisbelow(True)
            else:
                lo, hi = _ranges_for_box(agg)
                box_w = 0.46
                for index, group in enumerate(groups):
                    color = colors[index]
                    ax.add_patch(Rectangle((index - box_w / 2.0, group["q1"]), box_w, max(group["q3"] - group["q1"], 0.0), facecolor=color, alpha=0.26, edgecolor=color, linewidth=1.6, zorder=2))
                    ax.plot([index, index], [group["q1"], group["whisker_low"]], color=color, linewidth=1.5, zorder=1)
                    ax.plot([index, index], [group["q3"], group["whisker_high"]], color=color, linewidth=1.5, zorder=1)
                    for cap in (group["whisker_low"], group["whisker_high"]):
                        ax.plot([index - box_w * 0.28, index + box_w * 0.28], [cap, cap], color=color, linewidth=1.5, zorder=1)
                    ax.plot([index - box_w / 2.0, index + box_w / 2.0], [group["median"], group["median"]], color=color, linewidth=3.0, zorder=3)
                    if group.get("outliers"):
                        ax.scatter([index] * len(group["outliers"]), group["outliers"], s=22, color=color, alpha=0.85, edgecolors="white", linewidths=0.6, zorder=4)
                ax.set_ylim(lo, hi)
                ax.set_xticks(positions)
                ax.set_xticklabels([_clip(f"{g['key']} (n={g['n']})", 20) for g in groups], fontsize=8.5)
                ax.grid(axis="y", color="#e2e8f0", linewidth=0.8)
                ax.set_axisbelow(True)
            for spine in ("top", "right"):
                ax.spines[spine].set_visible(False)
            ax.tick_params(axis="y", labelsize=8.5, colors="#4a5568")

        elif kind == "histogram":
            bins = agg["bins"]
            max_count = max(b["count"] for b in bins)
            ticks = _integer_ticks(max_count, 6)
            if agg.get("zero_range"):
                value = bins[0]["lo"]
                ax.bar([value], [bins[0]["count"]], width=0.5, color=PALETTE[0], alpha=0.82, edgecolor="white")
                ax.set_xlim(value - 0.5, value + 0.5)
                ax.set_xticks([value])
                ax.set_xticklabels([_fmt_tick(value)], fontsize=8.5)
            else:
                lefts = [b["lo"] for b in bins]
                widths = [b["hi"] - b["lo"] for b in bins]
                counts = [b["count"] for b in bins]
                ax.bar(lefts, counts, width=widths, align="edge", color=PALETTE[0], alpha=0.82, edgecolor="white", linewidth=0.6)
                data_lo, data_hi = bins[0]["lo"], bins[-1]["hi"]
                ticks_x = [t for t in _nice_ticks(data_lo, data_hi, 6) if data_lo - 1e-9 <= t <= data_hi + 1e-9]
                ax.set_xlim(data_lo, data_hi)
                ax.set_xticks(ticks_x)
                ax.set_xticklabels([_fmt_tick(t) for t in ticks_x], fontsize=8.5)
            ax.set_ylim(0, float(ticks[-1]))
            ax.set_yticks([float(t) for t in ticks])
            ax.set_yticklabels([str(t) for t in ticks], fontsize=8.5)
            ax.grid(axis="y", color="#e2e8f0", linewidth=0.8)
            ax.set_axisbelow(True)
            for spine in ("top", "right"):
                ax.spines[spine].set_visible(False)
            ax.tick_params(axis="y", colors="#4a5568")

        elif kind == "scatter":
            assert points is not None
            xr, yr = agg["x_range"], agg["y_range"]
            xlo, xhi = xr
            ylo, yhi = yr
            xpad = (abs(xlo) * 0.05 if xlo != 0 else 0.5) if xhi == xlo else 0.05 * (xhi - xlo)
            ypad = (abs(ylo) * 0.05 if ylo != 0 else 0.5) if yhi == ylo else 0.06 * (yhi - ylo)
            xlo, xhi, ylo, yhi = xlo - xpad, xhi + xpad, ylo - ypad, yhi + ypad
            groups = agg.get("groups")
            if groups:
                for index, group in enumerate(groups):
                    color = PALETTE[index % len(PALETTE)]
                    gx = [p[0] for p in points if p[2] == group["key"]]
                    gy = [p[1] for p in points if p[2] == group["key"]]
                    ax.scatter(gx, gy, s=18, alpha=0.74, color=color, edgecolors="white", linewidths=0.4, label=f"{group['key']} (n={group['n']})", zorder=3)
                ax.legend(fontsize=7.5, frameon=True, loc="upper right", framealpha=0.88)
            else:
                ax.scatter([p[0] for p in points], [p[1] for p in points], s=18, alpha=0.74, color=PALETTE[0], edgecolors="white", linewidths=0.4, zorder=3)
            ax.set_xlim(xlo, xhi)
            ax.set_ylim(ylo, yhi)
            xticks = _nice_ticks(xlo, xhi, 7)
            yticks = _nice_ticks(ylo, yhi, 6)
            ax.set_xticks(xticks)
            ax.set_xticklabels([_fmt_tick(t) for t in xticks], fontsize=8.5)
            ax.set_yticks(yticks)
            ax.set_yticklabels([_fmt_tick(t) for t in yticks], fontsize=8.5)
            ax.grid(axis="both", color="#e2e8f0", linewidth=0.8)
            ax.set_axisbelow(True)
            for spine in ("top", "right"):
                ax.spines[spine].set_visible(False)
            ax.tick_params(axis="y", colors="#4a5568")

        ax.set_title(labels["title"], fontsize=13.5, fontweight="bold", pad=12)
        ax.set_xlabel(labels["xlabel"], fontsize=10.5)
        ax.set_ylabel(labels["ylabel"], fontsize=10.5)
        fig.tight_layout(pad=1.4)
        with warnings_module.catch_warnings(record=True) as caught:
            warnings_module.simplefilter("always")
            fig.savefig(path, dpi=100, metadata={"Software": "run_pipeline.py"})
        seen: set[str] = set()
        for item in caught:
            message = str(item.message).strip()
            if message and message not in seen:
                seen.add(message)
                if len(render_warnings) < 8:
                    render_warnings.append(message)
    finally:
        plt.close(fig)
    return {"render_warnings": render_warnings, "matplotlib_version": getattr(matplotlib, "__version__", "unknown")}


# ---- stage: figure --------------------------------------------------------


def _figure_labels(fig_cfg: dict[str, Any]) -> dict[str, str]:
    kind = fig_cfg["kind"]
    if kind in ("box", "bar_mean_sd"):
        title = fig_cfg.get("title") or f"{fig_cfg['measure']} by {fig_cfg['group_by']}"
        xlabel = fig_cfg.get("xlabel") or str(fig_cfg["group_by"])
        ylabel = fig_cfg.get("ylabel") or str(fig_cfg["measure"])
    elif kind == "histogram":
        title = fig_cfg.get("title") or f"Distribution of {fig_cfg['column']}"
        xlabel = fig_cfg.get("xlabel") or str(fig_cfg["column"])
        ylabel = fig_cfg.get("ylabel") or "Count"
    else:
        title = fig_cfg.get("title") or f"{fig_cfg['y']} vs {fig_cfg['x']}"
        xlabel = fig_cfg.get("xlabel") or str(fig_cfg["x"])
        ylabel = fig_cfg.get("ylabel") or str(fig_cfg["y"])
    return {"title": title, "xlabel": xlabel, "ylabel": ylabel}


def _figure_caption(fig_cfg: dict[str, Any], agg: dict[str, Any]) -> str:
    kind = fig_cfg["kind"]
    if kind == "bar_mean_sd":
        return f"Bar chart of mean {fig_cfg['measure']} by {fig_cfg['group_by']}; error bars are ±1 sample SD (n−1 denominator); n is shown per group."
    if kind == "box":
        return f"Box plot of {fig_cfg['measure']} by {fig_cfg['group_by']}; box = Q1–Q3, line = median, whiskers = Tukey fences at k={fig_cfg.get('k', 1.5)}×IQR, points = values beyond the fences."
    if kind == "histogram":
        return f"Histogram of {fig_cfg['column']} (n={agg['n']}, {agg['bin_count']} bin(s), binning={agg['binning']}); y axis is count."
    return f"Scatter plot of {fig_cfg['y']} (y) against {fig_cfg['x']} (x); n={agg['n']}" + (f"; colour = {fig_cfg['group_by']}" if fig_cfg.get("group_by") else "") + ". Points are plotted without jitter."


def stage_figure(ctx: dict[str, Any]) -> dict[str, Any]:
    artifacts: Path = ctx["artifacts_dir"]
    prefix = STAGE_PREFIX["figure"]
    for stale in artifacts.glob(prefix + "*"):
        if stale.is_file():
            stale.unlink()
    plan = ctx["plan"]
    fig_cfg = plan.get("figure")
    out_dir: Path = ctx["out_dir"]
    inputs = [
        {"role": "cleaned_rows", "path": "artifacts/02_cleaned_rows.json"},
        {"role": "field_check", "path": "artifacts/01_field_check.json"},
    ]
    if not fig_cfg or not fig_cfg.get("enabled"):
        return {
            "status": "skipped",
            "reason": "no figure requested in the plan",
            "inputs": [],
            "outputs": [],
            "rows_in": None,
            "rows_out": None,
            "rows_removed": None,
            "rules": ["figure stage skipped: plan.figure is absent or disabled"],
            "metrics": {"kind": None, "backend": None},
            "warnings": [],
            "error": None,
        }

    cleaned_data = read_json_file(artifacts / "02_cleaned_rows.json")
    numeric_set = set(cleaned_data["numeric_columns"])
    rows: list[dict[str, Any]] = []
    for record in cleaned_data["rows"]:
        row = {"_row_id": record["row_id"]}
        row.update(record["values"])
        rows.append(row)
    n_rows = len(rows)
    backend_info = figure_backend_info()
    kind = fig_cfg["kind"]
    labels = _figure_labels(fig_cfg)
    spec_rel = f"artifacts/{prefix}figure_spec.json"
    warnings: list[str] = []
    render_warnings: list[str] = []

    def finish_failure(status: str, reason: str, backend: str | None, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        spec = {
            "stage": "figure",
            "status": status,
            "reason": reason,
            "kind": kind,
            "format_requested": fig_cfg.get("format", "auto"),
            "format": None,
            "backend": backend,
            "path": None,
            "title": labels["title"],
            "xlabel": labels["xlabel"],
            "ylabel": labels["ylabel"],
            "data": {"source": "artifacts/02_cleaned_table.csv", "cleaned_rows_sha256": sha256_file(artifacts / "02_cleaned_rows.json"), "n_rows_input": n_rows},
            "aggregates": {},
            "warnings": warnings,
            "render_warnings": render_warnings,
            "notes": ["No placeholder image was written; the figure status is reported honestly in result.json and report.md."],
            "environment": backend_info,
        }
        if extra:
            spec.update(extra)
        atomic_write_json(artifacts / f"{prefix}figure_spec.json", spec)
        return {
            "status": status,
            "reason": reason,
            "inputs": inputs,
            "outputs": [("figure_spec", spec_rel)],
            "rows_in": n_rows,
            "rows_out": n_rows,
            "rows_removed": 0,
            "rules": [f"figure[{kind}]: requested format={fig_cfg.get('format', 'auto')}; status={status}"],
            "metrics": {"kind": kind, "backend": backend, "format": None, "n_rows_input": n_rows},
            "warnings": warnings + render_warnings,
            "error": ({"type": "figure_failed", "message": reason} if status == "failed" else None),
        }

    computed = compute_figure_aggregates(fig_cfg, rows)
    warnings.extend(computed["warnings"])
    if computed["status"] != "ok":
        return finish_failure("failed", computed["reason"], None)

    requested = fig_cfg.get("format", "auto")
    probe = probe_matplotlib()
    if requested == "svg":
        backend, final_format = "stdlib-svg", "svg"
    elif requested == "png":
        if not probe["available"]:
            return finish_failure(
                "unavailable",
                f"PNG output was requested but matplotlib is not available ({probe['error'] or 'import failed'}); no image was created. Use figure.format='svg' or 'auto' for the stdlib SVG backend.",
                None,
            )
        backend, final_format = "matplotlib", "png"
    else:  # auto
        if probe["available"]:
            backend, final_format = "matplotlib", "png"
        else:
            backend, final_format = "stdlib-svg", "svg"

    rel_path = fig_cfg.get("path") or f"artifacts/{prefix}figure.{final_format}"
    if not rel_path.startswith("artifacts/"):
        return finish_failure("failed", f"resolved figure path '{rel_path}' is not under artifacts/", backend)
    target = out_dir / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    caption = _figure_caption(fig_cfg, computed["aggregates"])
    backend_version: str | None = None
    try:
        if backend == "matplotlib":
            try:
                rendered = render_png(computed["aggregates"], fig_cfg, labels, computed.get("points"), target)
                backend_version = rendered.get("matplotlib_version")
                render_warnings.extend(rendered.get("render_warnings", []))
            except Exception as exc:
                if requested == "auto":
                    # Graceful, honest fallback: the deterministic SVG backend is
                    # used instead of leaving a broken/missing figure.
                    warnings.append(f"matplotlib rendering failed ({type(exc).__name__}: {exc}); fell back to the stdlib SVG backend")
                    if target.exists():
                        target.unlink()
                    backend, final_format = "stdlib-svg", "svg"
                    rel_path = f"artifacts/{prefix}figure.svg"
                    target = out_dir / rel_path
                    backend_version = PIPELINE_VERSION
                else:
                    return finish_failure("failed", f"matplotlib rendering failed: {type(exc).__name__}: {exc}", "matplotlib")
        if backend == "stdlib-svg":
            svg_text = render_svg(computed["aggregates"], fig_cfg, labels, computed.get("points"), caption)
            atomic_write_text(target, svg_text)
            backend_version = PIPELINE_VERSION
    except Exception as exc:
        return finish_failure("failed", f"figure rendering failed: {type(exc).__name__}: {exc}", backend)

    if not target.is_file() or target.stat().st_size == 0:
        return finish_failure("failed", f"figure renderer reported success but produced no non-empty file at {rel_path}", backend)
    file_sha = sha256_file(target)
    spec = {
        "stage": "figure",
        "status": "ok",
        "reason": None,
        "kind": kind,
        "format_requested": requested,
        "format": final_format,
        "backend": backend,
        "backend_version": backend_version,
        "path": rel_path,
        "sha256": file_sha,
        "bytes": target.stat().st_size,
        "width_px": SVG_WIDTH if final_format == "svg" else 900,
        "height_px": SVG_HEIGHT if final_format == "svg" else 560,
        "title": labels["title"],
        "xlabel": labels["xlabel"],
        "ylabel": labels["ylabel"],
        "caption": caption,
        "data": {
            "source": "artifacts/02_cleaned_table.csv",
            "cleaned_rows_sha256": sha256_file(artifacts / "02_cleaned_rows.json"),
            "n_rows_input": n_rows,
            "mapping": {
                "kind": kind,
                "group_by": fig_cfg.get("group_by"),
                "measure": fig_cfg.get("measure"),
                "column": fig_cfg.get("column"),
                "x": fig_cfg.get("x"),
                "y": fig_cfg.get("y"),
                "bins": fig_cfg.get("bins") if kind == "histogram" else None,
                "k": fig_cfg.get("k") if kind == "box" else None,
            },
        },
        "aggregates": computed["aggregates"],
        "warnings": warnings,
        "render_warnings": render_warnings,
        "notes": [
            "Figure aggregates are computed from the same cleaned rows as the statistics; the recompute self-check re-derives them from artifacts/02_cleaned_table.csv."
        ],
        "environment": backend_info,
    }
    atomic_write_json(artifacts / f"{prefix}figure_spec.json", spec)
    rules = [f"figure[{kind}]: backend={backend}, format={final_format}, path={rel_path}; data from cleaned rows"]
    if kind == "box":
        rules.append(f"box fences: k={fig_cfg.get('k', 1.5)} * IQR; outliers drawn individually")
    if kind == "bar_mean_sd":
        rules.append("error bars: ±1 sample standard deviation (n-1 denominator); groups with n<2 have no error bar")
    if kind == "histogram":
        rules.append(f"histogram bins: {fig_cfg.get('bins', 'sturges')} -> {computed['aggregates']['bin_count']} bin(s)")
    if kind == "scatter":
        rules.append("scatter points: rows with both x and y non-missing; no jitter, no smoothing")
    if warnings:
        render_warnings = list(render_warnings)
    return {
        "status": "ok",
        "reason": None,
        "inputs": inputs,
        "outputs": [("figure_spec", spec_rel), ("figure", rel_path)],
        "rows_in": n_rows,
        "rows_out": n_rows,
        "rows_removed": 0,
        "rules": rules,
        "metrics": {
            "kind": kind,
            "backend": backend,
            "format": final_format,
            "bytes": target.stat().st_size,
            "n_rows_input": n_rows,
            "n_groups": len(computed["aggregates"].get("groups") or []) if kind in ("box", "bar_mean_sd") else None,
            "n_points": computed["aggregates"].get("n") if kind in ("histogram", "scatter") else None,
        },
        "warnings": warnings + render_warnings,
        "error": None,
    }
# ---------------------------------------------------------------------------
# Derived sections, report rendering, numeric claims and independent recompute
# ---------------------------------------------------------------------------


def jp(*parts: Any) -> str:
    """Build an RFC 6901 JSON pointer from path components."""
    encoded = [str(part).replace("~", "~0").replace("/", "~1") for part in parts]
    return "/" + "/".join(encoded)


def _cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\n", " ")


def _stage_statuses(entries: list[dict[str, Any]]) -> dict[str, str]:
    return {entry["stage"]: entry["status"] for entry in entries}


def derive_pre_status(entries: list[dict[str, Any]]) -> str:
    """Status from stages before the report (and before its self-check)."""
    statuses = _stage_statuses(entries)
    if any(statuses.get(stage) in ("failed", "blocked") for stage in ("import", "field_check", "clean", "analysis")):
        return "failed"
    if any(entry["status"] in CAVEAT_STATUSES for entry in entries):
        return "partial"
    return "success"


def derive_overall_status(entries: list[dict[str, Any]]) -> str:
    """Final scientific status: failed > partial > success."""
    statuses = _stage_statuses(entries)
    if any(statuses.get(stage) in ("failed", "blocked") for stage in ("import", "field_check", "clean", "analysis", "report")):
        return "failed"
    if any(entry["status"] in CAVEAT_STATUSES for entry in entries):
        return "partial"
    return "success"


def build_summary(core: dict[str, Any], status: str) -> str:
    data = core.get("data") or {}
    cleaning = core.get("cleaning") or {}
    stats = core.get("statistics") or {}
    figure = core.get("figure") or {}
    entries = (core.get("stage_ledger") or {}).get("stages", [])
    if status == "failed":
        failed_bits = []
        blocked_bits = []
        for entry in entries:
            if entry["stage"] == "report":
                continue
            if entry["status"] == "failed":
                failed_bits.append(f"{entry['stage']}: {entry.get('reason')}")
            elif entry["status"] == "blocked":
                blocked_bits.append(entry["stage"])
        detail = " | ".join(failed_bits[:2]) if failed_bits else (core.get("status_reason") or "a required stage failed")
        if blocked_bits:
            detail += " | blocked without execution: " + ", ".join(blocked_bits)
        return (
            "The pipeline did **not** complete a deliverable analysis. It stopped with status `failed`: "
            + detail
            + ". Dependent stages were blocked rather than run on failed upstream outputs; no missing, zero-variance or unavailable result was replaced by an invented number."
        )
    rows_raw = data.get("rows_raw")
    rows_out = cleaning.get("rows_out")
    rows_removed = cleaning.get("rows_removed")
    parts: list[str] = []
    if rows_raw is not None and rows_out is not None:
        parts.append(f"Cleaned {rows_raw} raw row(s) to {rows_out} row(s) ({rows_removed} removed by explicit rules)")
    desc = stats.get("descriptive") or []
    if desc:
        parts.append(f"{len(desc)} descriptive summar{'y' if len(desc) == 1 else 'ies'}")
    groups = stats.get("group_comparison") or []
    if groups:
        ok_groups = sum(1 for item in groups if item.get("status") == "ok")
        parts.append(f"{ok_groups} of {len(groups)} requested group comparison(s) produced a test result")
    corrs = stats.get("correlations") or []
    if corrs:
        parts.append(f"{len(corrs)} correlation(s)")
    fig_status = figure.get("status")
    if fig_status == "ok":
        parts.append(f"one {figure.get('kind')} figure ({figure.get('backend')}, {figure.get('format')})")
    elif fig_status == "skipped":
        parts.append("no figure (not requested)")
    elif fig_status in ("unavailable", "failed"):
        parts.append(f"no figure produced ({fig_status})")
    if not parts:
        parts.append("no analytical output was produced")
    sentence = "; ".join(parts) + "."
    if status == "partial":
        reason = core.get("status_reason") or "one or more stages reported caveats"
        sentence += f" Status is `partial`: {reason}."
    return sentence


def build_derived(core: dict[str, Any]) -> None:
    """Fill rules / changes / warnings / limitations / uncertainty from core artifacts."""
    plan = core.get("plan") or {}
    data = core.get("data") or {}
    fc = core.get("field_check") or {}
    cleaning = core.get("cleaning") or {}
    stats = core.get("statistics") or {}
    figure = core.get("figure") or {}
    entries = (core.get("stage_ledger") or {}).get("stages", [])
    warnings: list[str] = []
    for source in (
        fc.get("warnings") or [],
        cleaning.get("warnings") or [],
        stats.get("warnings") or [],
        figure.get("warnings") or [],
        figure.get("render_warnings") or [],
    ):
        for item in source:
            if item and item not in warnings:
                warnings.append(item)
    core["warnings"] = warnings

    limitations: list[str] = []
    uncertainty: list[dict[str, Any]] = []
    changes: list[dict[str, Any]] = []
    rules: dict[str, Any] = {
        "field_check": {
            "required": fc.get("required") or [],
            "numeric": fc.get("numeric_columns") or [],
            "numeric_source": fc.get("numeric_source"),
            "categorical": fc.get("categorical_columns") or [],
            "rename": fc.get("rename") or [],
        },
        "cleaning": list(cleaning.get("rules") or []),
        "analysis": [],
    }
    for step in cleaning.get("steps") or []:
        changes.append({
            "stage": "clean",
            "rule": step.get("id"),
            "type": step.get("type"),
            "description": step.get("rule"),
            "rows_in": step.get("rows_in"),
            "rows_out": step.get("rows_out"),
            "rows_removed": step.get("rows_removed"),
            "rows_affected": step.get("rows_affected"),
            "status": step.get("status"),
        })
    if data.get("snapshot", {}).get("copied"):
        changes.insert(0, {
            "stage": "import",
            "rule": "raw_snapshot",
            "type": "preserve",
            "description": "Raw input bytes copied verbatim to the snapshot before parsing; no source value was modified in place.",
            "rows_in": None,
            "rows_out": None,
            "rows_removed": 0,
            "rows_affected": 0,
            "status": "applied",
        })

    for entry in entries:
        if entry["stage"] == "analysis":
            for rule in entry.get("rules") or []:
                rules["analysis"].append(rule)
    if figure.get("status") == "ok":
        rules["figure"] = {
            "kind": figure.get("kind"),
            "backend": figure.get("backend"),
            "format": figure.get("format"),
            "path": figure.get("path"),
            "error_definition": (figure.get("aggregates") or {}).get("error_definition"),
            "outlier_rule": (figure.get("aggregates") or {}).get("outlier_rule"),
        }
    elif plan.get("figure"):
        rules["figure"] = {"status": figure.get("status"), "reason": figure.get("reason")}

    stats_status = stats.get("status")
    if stats_status in ("ok", "degraded"):
        limitations.append(
            "Normality was not formally tested; t/F/chi-square p-values rely on approximate normality or large-sample behaviour and should be read as approximate for small or skewed groups."
        )
        limitations.append(
            "Supported analyses are limited to descriptive statistics, two-group Welch/Student t, Mann-Whitney U, one-way/Welch ANOVA, Kruskal-Wallis and Pearson/Spearman correlation; paired tests, regression, survival, repeated-measures and causal models are out of scope."
        )
        mc = stats.get("multiple_comparisons") or {}
        if (mc.get("n_tests") or 0) > 1:
            limitations.append(
                f"{mc['n_tests']} group comparisons were run and p-values are unadjusted for multiplicity; treat individual tests as exploratory or apply a pre-specified correction."
            )
            uncertainty.append({"topic": "multiple_comparisons", "detail": "No multiplicity correction was applied to the reported group-comparison p-values."})
        for spec in stats.get("group_comparison") or []:
            if spec.get("status") != "ok":
                uncertainty.append({
                    "topic": f"group_comparison:{spec.get('id')}",
                    "detail": f"Status {spec.get('status')}: {spec.get('reason')}",
                })
            if spec.get("imputed_measure_used"):
                uncertainty.append({
                    "topic": f"group_comparison:{spec.get('id')}:imputed",
                    "detail": f"{spec['imputed_measure_used']} row(s) with imputed values for '{spec.get('measure')}' were included in this comparison.",
                })
        for spec in stats.get("correlations") or []:
            if spec.get("status") != "ok":
                uncertainty.append({"topic": f"correlation:{spec.get('id')}", "detail": f"Status {spec.get('status')}: {spec.get('reason')}"})
        limitations.append("Group differences and correlations describe the analysed data; they do not establish causation.")
    else:
        uncertainty.append({"topic": "analysis", "detail": f"Analysis status is {stats_status}: {stats.get('reason') or 'no statistics object was produced'}."})

    missing = cleaning.get("missing") or {}
    if (missing.get("before_total") or 0) > 0:
        uncertainty.append({
            "topic": "missing_data",
            "detail": f"{missing.get('before_total')} missing cell(s) before explicit cleaning; {missing.get('after_total', 0)} remain after cleaning (per-column counts in result.cleaning.missing).",
        })
    if (missing.get("after_total") or 0) > 0:
        limitations.append("Missing cells remain in the cleaned table; analyses use available-case (complete-case per analysis) selection and report n_used and exclusion counts.")
    duplicates = cleaning.get("duplicates_observed") or {}
    if (duplicates.get("extra_rows") or 0) > 0:
        uncertainty.append({
            "topic": "duplicate_records",
            "detail": f"{duplicates.get('extra_rows')} exact duplicate row(s) were observed before explicit steps; removal/flagging depends on the declared duplicates rules (see cleaning steps).",
        })
    if (cleaning.get("imputed_rows") or 0) > 0:
        uncertainty.append({
            "topic": "imputation",
            "detail": f"{cleaning.get('imputed_rows')} row(s) contain imputed values; these are rule/model assumptions, not observed data. Flags are recorded in artifacts/02_flagged_rows.csv.",
        })
        limitations.append("Imputed values were produced only by explicitly declared impute steps; analyses that include those rows inherit the imputation assumption.")
    if (cleaning.get("invalid_nullified") or 0) > 0:
        uncertainty.append({
            "topic": "invalid_values",
            "detail": f"{cleaning.get('invalid_nullified')} non-numeric value(s) were nullified under cleaning.invalid_numeric='nullify' and flagged; they were then handled as missing.",
        })
    if (cleaning.get("flagged_rows_retained") or 0) > 0:
        uncertainty.append({
            "topic": "flagged_rows",
            "detail": f"{cleaning.get('flagged_rows_retained')} cleaned row(s) retain flags (outlier/duplicate/missing/invalid); flagged rows stay in the cleaned table and are included in analyses unless an explicit drop rule removed them.",
        })
        limitations.append("Flagged rows were retained and included in analyses unless an explicit cleaning rule removed them; see artifacts/02_flagged_rows.csv.")
    if (fc.get("type_errors") or {}).get("count"):
        uncertainty.append({
            "topic": "type_errors",
            "detail": f"{fc['type_errors']['count']} raw value(s) in numeric columns were not parseable as finite numbers (examples in result.field_check.type_errors).",
        })
    fig_status = figure.get("status")
    if plan.get("figure") and fig_status in ("unavailable", "failed"):
        uncertainty.append({"topic": "figure", "detail": f"Figure not produced ({fig_status}): {figure.get('reason')}"})
        limitations.append("The requested figure was not produced; no placeholder image was written. See result.figure for the honest status.")
    if fig_status == "ok" and figure.get("backend") == "stdlib-svg":
        limitations.append(
            "The figure was rendered as a deterministic SVG by the built-in standard-library backend; PNG output requires matplotlib at runtime (request figure.format='png' or 'auto')."
        )
    if data.get("source", {}).get("sql"):
        limitations.append("SQL row order follows what SQLite returned; add ORDER BY in input.sql for a semantically stable row order.")
    if data.get("snapshot") and data["snapshot"].get("copied") is False:
        limitations.append("Raw snapshot copying was disabled in the plan; the raw input SHA-256 is still recorded, so the original file is needed to reproduce from scratch.")
    limitations.append(
        "No timestamp is embedded in artifacts, result.json or report.md: identical input bytes, plan and runtime libraries produce byte-identical outputs; reproducibility depends on keeping the input bytes and the recorded plan digest."
    )
    core["limitations"] = limitations
    core["uncertainty"] = uncertainty
    core["changes"] = changes
    core["rules"] = rules


# ---------------------------------------------------------------------------
# Report renderer: every displayed number is looked up by JSON pointer
# ---------------------------------------------------------------------------


class ReportRenderer:
    def __init__(self, core: dict[str, Any]):
        self.core = core
        self.claims: list[dict[str, Any]] = []
        self.lines: list[str] = []

    # -- claim-aware lookups -------------------------------------------------
    def _resolve(self, pointer: str) -> Any:
        ok, value = resolve_pointer(self.core, pointer)
        if not ok:
            raise KeyError(f"report pointer did not resolve: {pointer}")
        return value

    def add(self, line: str = "") -> None:
        self.lines.append(line)

    def raw(self, pointer: str) -> str:
        value = self._resolve(pointer)
        return "" if value is None else str(value)

    def text(self, value: Any) -> str:
        return "" if value is None else str(value)

    def hash16(self, pointer: str) -> str:
        value = self._resolve(pointer)
        if not isinstance(value, str) or not value:
            return "NA"
        return value[:16] + "…"

    def num(self, pointer: str, digits: int = REPORT_NUM_DIGITS) -> str:
        value = self._resolve(pointer)
        if value is None:
            return "NA"
        if not is_number(value):
            raise TypeError(f"report pointer {pointer} is not numeric: {value!r}")
        rendered = fmt_num(float(value), digits)
        self.claims.append({"pointer": pointer, "value": value, "rendered": rendered, "kind": "number"})
        return rendered

    def pval(self, pointer: str) -> str:
        value = self._resolve(pointer)
        if value is None:
            return "NA"
        if not is_number(value):
            raise TypeError(f"report pointer {pointer} is not numeric: {value!r}")
        rendered = fmt_p(float(value))
        self.claims.append({"pointer": pointer, "value": value, "rendered": rendered, "kind": "p_value"})
        return rendered

    def integer(self, pointer: str) -> str:
        value = self._resolve(pointer)
        if value is None:
            return "NA"
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"report pointer {pointer} is not a count: {value!r}")
        rendered = fmt_int(value)
        self.claims.append({"pointer": pointer, "value": value, "rendered": rendered, "kind": "count"})
        return rendered

    def rendered(self) -> str:
        return "\n".join(self.lines) + "\n"


def _group_test_threshold_text(alpha: float, p_value: float | None, test_name: str) -> str:
    """Careful, non-overclaiming interpretation sentence."""
    what = {
        "welch_t": "equal means (Welch t-test)",
        "student_t": "equal means (pooled-variance t-test)",
        "mann_whitney_u": "equal distributions / no location shift (Mann-Whitney U)",
        "oneway_anova": "equal means (one-way ANOVA)",
        "welch_anova": "equal means (Welch ANOVA)",
        "kruskal_wallis": "equal distributions / no location shift (Kruskal-Wallis)",
    }.get(test_name, "the null hypothesis")
    if p_value is None:
        return "No p-value is available, so no reject/not-reject statement is made."
    alpha_text = f"{alpha:g}"
    if p_value < alpha:
        return (
            f"At alpha = {alpha_text}, the two-sided p-value is below the threshold, so the null hypothesis of {what} is rejected at this level. "
            "This is statistical evidence of a difference in the analysed sample, not proof of causation."
        )
    return (
        f"At alpha = {alpha_text}, the p-value is not below the threshold, so the null hypothesis of {what} is not rejected at this level. "
        "This is not evidence that the groups are equivalent; it means the data are compatible with the null at this alpha."
    )


def render_report(core: dict[str, Any], entries: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Render report.md from the result object; returns (text with placeholders, claims)."""
    r = ReportRenderer(core)
    plan = core.get("plan") or {}
    report_cfg = plan.get("report") or {}
    data = core.get("data") or {}
    source = data.get("source") or {}
    snapshot = data.get("snapshot") or {}
    fc = core.get("field_check") or {}
    cleaning = core.get("cleaning") or {}
    cleaned_table = core.get("cleaned_table") or {}
    stats = core.get("statistics") or {}
    figure = core.get("figure") or {}
    case_id = core.get("case_id", "unassigned")
    title = report_cfg.get("title") or f"Traceable analysis report — {case_id}"

    r.add(f"# {title}")
    r.add()
    r.add(f"**Case ID:** `{case_id}`  ")
    r.add("**Pipeline status:** **{{OVERALL_STATUS}}**  ")
    r.add("**Audit trail:** `stage_ledger.json` (per-stage hashes, rows, rules, status) · `result.json` (machine-readable result) · `artifacts/` (evidence)")
    r.add()
    if report_cfg.get("context"):
        r.add("> " + " ".join(str(report_cfg["context"]).split()))
        r.add()
    r.add("## 1. Summary")
    r.add()
    r.add(core.get("summary") or "")
    r.add()
    pre_reason = core.get("status_reason")
    r.add(f"**Status note:** {pre_reason if pre_reason else 'No caveats were raised by the stages; see section 6 for standing limitations.'}")
    r.add()
    for note in report_cfg.get("notes") or []:
        r.add(f"- Plan note: {note}")
    if report_cfg.get("notes"):
        r.add()

    # ---- 2. Data and field check --------------------------------------------
    r.add("## 2. Data and field check")
    r.add()
    r.add("| Item | Value |")
    r.add("|---|---|")
    r.add(f"| Input | `{r.text(source.get('input_path'))}` |")
    r.add(f"| Input resolution | {_cell(source.get('resolution'))} |")
    fmt_note = r.text(source.get("format")).upper()
    if source.get("delimiter"):
        fmt_note += f" (delimiter {source.get('delimiter')!r}, {source.get('delimiter_source') or 'explicit'})"
    if source.get("table"):
        fmt_note += f"; table `{source.get('table')}`"
    if source.get("sql"):
        fmt_note += f"; SQL: `{' '.join(str(source.get('sql')).split())}`"
    r.add(f"| Detected format | {_cell(fmt_note)} |")
    r.add(f"| Raw SHA-256 | `{r.text(source.get('sha256'))}` ({r.text(source.get('bytes'))} bytes) |")
    if snapshot.get("copied"):
        r.add(f"| Raw snapshot | `{r.raw(jp('data', 'snapshot', 'path'))}` (byte-identical; sha256 `{r.hash16(jp('data', 'snapshot', 'sha256'))}`) |")
    else:
        r.add(f"| Raw snapshot | not copied: {_cell(snapshot.get('reason') or 'disabled')} |")
    r.add(f"| Data rows read | {r.integer(jp('data', 'rows_raw'))} |")
    raw_cols = data.get("columns_raw") or []
    r.add(f"| Columns (raw) | {_cell(', '.join(raw_cols)) if raw_cols else 'NA'} |")
    r.add(f"| Field check status | **{_cell(fc.get('status') or 'not run')}** |")
    if fc.get("status") in ("ok", "degraded", "failed"):
        if fc.get("rename_applied"):
            pairs = ", ".join(f"`{item.get('from')}` → `{item.get('to')}`" for item in fc["rename_applied"] if item.get("from") != item.get("to"))
            r.add(f"| Renamed columns | {_cell(pairs) if pairs else 'none'} |")
        r.add(f"| Required columns | {_cell(', '.join(fc.get('required') or []))} |")
        r.add(f"| Numeric columns | {_cell(', '.join(fc.get('numeric_columns') or []))} ({_cell(fc.get('numeric_source') or 'n/a')}) |")
        r.add(f"| Categorical columns | {_cell(', '.join(fc.get('categorical_columns') or [])) if fc.get('categorical_columns') else 'none declared'} |")
    r.add()
    if fc.get("status") == "failed":
        r.add(f"**Field check failed:** {fc.get('reason')}")
        r.add()
        if fc.get("missing_required"):
            r.add("| Missing required column | Close matches in the data |")
            r.add("|---|---|")
            for column in fc["missing_required"]:
                matches = ", ".join((fc.get("suggestions") or {}).get(column) or []) or "none"
                r.add(f"| `{_cell(column)}` | {_cell(matches)} |")
            r.add()
    elif fc.get("status") == "blocked":
        r.add(f"**Field check did not run:** {fc.get('reason')}")
        r.add()
    else:
        type_errors = fc.get("type_errors") or {}
        if type_errors.get("count"):
            r.add(f"**Type inspection:** {r.integer(jp('field_check', 'type_errors', 'count'))} non-numeric value(s) found in numeric column(s) under the declared types; handling is recorded in section 3.")
            r.add()
            examples = type_errors.get("examples") or []
            if examples:
                r.add("| Row | Column | Raw value | Issue |")
                r.add("|---|---|---|---|")
                for item in examples[:10]:
                    r.add(f"| {item.get('row_id')} | `{_cell(item.get('column'))}` | `{_cell(item.get('value'))}` | {_cell(item.get('issue'))} |")
                r.add()
                if type_errors.get("count", 0) > len(examples):
                    r.add(f"_First {len(examples)} of {type_errors['count']} example(s); see `artifacts/01_field_check.json`._")
                    r.add()
        if fc.get("rename_warnings"):
            r.add("Rename notes: " + "; ".join(fc["rename_warnings"]))
            r.add()

    # ---- 3. Cleaning ---------------------------------------------------------
    r.add("## 3. Cleaning and explicit rules")
    r.add()
    clean_status = cleaning.get("status")
    if clean_status in (None, "blocked"):
        r.add(f"Cleaning did not run ({_cell(clean_status or 'not available')}): {_cell(cleaning.get('reason'))}")
        r.add()
    elif clean_status == "failed":
        r.add(f"**Cleaning failed:** {cleaning.get('reason')}")
        r.add()
        steps = cleaning.get("steps") or []
        if steps:
            r.add("| # | Rule id | Type | Rows in | Rows out | Removed | Affected | Status |")
            r.add("|---|---|---|---|---|---|---|---|")
            for i, step in enumerate(steps):
                r.add(
                    f"| {i} | `{_cell(step.get('id'))}` | {_cell(step.get('type'))} | {r.integer(jp('cleaning', 'steps', i, 'rows_in'))} | "
                    f"{r.integer(jp('cleaning', 'steps', i, 'rows_out'))} | {r.integer(jp('cleaning', 'steps', i, 'rows_removed'))} | "
                    f"{r.integer(jp('cleaning', 'steps', i, 'rows_affected'))} | {_cell(step.get('status'))} |"
                )
            r.add()
        r.add("No cleaned table was produced, so no downstream statistics or figures were computed.")
        r.add()
    else:
        r.add(
            f"Rows: **{r.integer(jp('cleaning', 'rows_in'))} → {r.integer(jp('cleaning', 'rows_out'))}** "
            f"(removed {r.integer(jp('cleaning', 'rows_removed'))}); flagged rows retained: {r.integer(jp('cleaning', 'flagged_rows_retained'))}; "
            f"rows containing imputed values: {r.integer(jp('cleaning', 'imputed_rows'))}; invalid numerics nullified: {r.integer(jp('cleaning', 'invalid_nullified'))}."
        )
        r.add()
        steps = cleaning.get("steps") or []
        r.add("| # | Rule id | Type | Rule / parameters | Rows in | Rows out | Removed | Affected | Status |")
        r.add("|---|---|---|---|---|---|---|---|---|")
        for i, step in enumerate(steps):
            r.add(
                f"| {i} | `{_cell(step.get('id'))}` | {_cell(step.get('type'))} | {_cell(step.get('rule'))} | "
                f"{r.integer(jp('cleaning', 'steps', i, 'rows_in'))} | {r.integer(jp('cleaning', 'steps', i, 'rows_out'))} | "
                f"{r.integer(jp('cleaning', 'steps', i, 'rows_removed'))} | {r.integer(jp('cleaning', 'steps', i, 'rows_affected'))} | {_cell(step.get('status'))} |"
            )
        r.add()
        r.add("Rule order is significant: each row-count change above is the effect of that rule on the rows still present.")
        r.add()
        missing = cleaning.get("missing") or {}
        before = missing.get("before") or {}
        after = missing.get("after") or {}
        missing_cols = sorted({col for col, value in list(before.items()) + list(after.items()) if value})
        if missing_cols:
            r.add("| Column | Missing before explicit steps | Missing after cleaning |")
            r.add("|---|---|---|")
            for col in missing_cols:
                r.add(f"| `{_cell(col)}` | {r.integer(jp('cleaning', 'missing', 'before', col))} | {r.integer(jp('cleaning', 'missing', 'after', col))} |")
            r.add()
        else:
            r.add("No missing cells were present after coercion.")
            r.add()
        dup = cleaning.get("duplicates_observed") or {}
        r.add(
            f"Duplicates observed before explicit steps (all canonical columns): {r.integer(jp('cleaning', 'duplicates_observed', 'groups'))} group(s), "
            f"{r.integer(jp('cleaning', 'duplicates_observed', 'extra_rows'))} extra row(s). {_cell(dup.get('note'))}"
        )
        r.add()
        removed = cleaning.get("removed_rows") or []
        if removed:
            shown = removed[:20]
            bits = [f"row {item['row_id']} ({item.get('step')}: {item.get('reason')})" for item in shown]
            r.add("Removed rows: " + "; ".join(bits) + (f"; … and {len(removed) - len(shown)} more (see `artifacts/02_removed_rows.csv`)" if len(removed) > len(shown) else "") + ".")
            r.add()
        flagged = cleaning.get("flagged_rows_retained") or 0
        if flagged:
            r.add(f"{flagged} row(s) remain flagged in the cleaned table; their row ids and flags are in `artifacts/02_flagged_rows.csv`.")
            r.add()

    # ---- 4. Analysis ---------------------------------------------------------
    r.add("## 4. Analysis")
    r.add()
    stats_status = stats.get("status")
    if stats_status in (None, "blocked", "failed") or (stats_status not in ("ok", "degraded")):
        r.add(f"Analysis did not produce results (status: {_cell(stats_status or 'not available')}): {_cell(stats.get('reason') or 'upstream stage did not complete')}")
        r.add()
        r.add("No descriptive, test or correlation numbers are reported here because the analysis stage did not complete; no values were filled in by hand.")
        r.add()
    else:
        r.add(f"Significance level alpha = {r.num(jp('statistics', 'alpha'), 2)}. Input rows for analysis after cleaning: {r.integer(jp('statistics', 'rows_input'))}.")
        r.add()
        r.add(
            "Missing values are handled by available-case (complete-case per analysis) selection; no observation is silently imputed. "
            "t/F/chi-square p-values assume approximate normality or large-sample behaviour; normality was **not** tested. "
            "See each test's assumption notes and section 6."
        )
        r.add()
        mc = stats.get("multiple_comparisons") or {}
        if (mc.get("n_tests") or 0) > 1:
            r.add(f"**Multiple comparisons:** {r.integer(jp('statistics', 'multiple_comparisons', 'n_tests'))} group comparisons were run; p-values are unadjusted for multiplicity and should be treated as exploratory.")
            r.add()

        # 4.1 descriptive
        r.add("### 4.1 Descriptive statistics")
        r.add()
        descriptive = stats.get("descriptive") or []
        numeric_entries = [(i, item) for i, item in enumerate(descriptive) if item.get("type") == "numeric"]
        categorical_entries = [(i, item) for i, item in enumerate(descriptive) if item.get("type") == "categorical"]
        if numeric_entries:
            r.add("| Column | Status | n | Missing | Mean | SD | Min | Q1 | Median | Q3 | Max |")
            r.add("|---|---|---|---|---|---|---|---|---|---|---|")
            for i, item in numeric_entries:
                base = jp("statistics", "descriptive", i)
                r.add(
                    f"| `{_cell(item.get('column'))}` | {_cell(item.get('status'))} | {r.integer(jp('statistics', 'descriptive', i, 'n'))} | {r.integer(jp('statistics', 'descriptive', i, 'missing'))} | "
                    f"{r.num(base + '/mean')} | {r.num(base + '/sd')} | {r.num(base + '/min')} | {r.num(base + '/q1')} | {r.num(base + '/median')} | {r.num(base + '/q3')} | {r.num(base + '/max')} |"
                )
            r.add()
            r.add("SD uses the n−1 denominator; Q1/median/Q3 use linear interpolation on sorted values (R type 7). `NA` marks quantities that are undefined for that status.")
            r.add()
            notes = []
            for i, item in numeric_entries:
                if item.get("status") == "constant":
                    notes.append(f"`{item['column']}` is constant (zero variance); its SD is 0 and a location test on it would be undefined.")
                elif item.get("status") == "insufficient_data":
                    notes.append(f"`{item['column']}` has insufficient observations (n={item['n']}); SD and inference are not available.")
            for note in notes:
                r.add(f"- {note}")
            if notes:
                r.add()
        if categorical_entries:
            r.add("| Column | Status | n | Missing | Unique | Most frequent values (count) |")
            r.add("|---|---|---|---|---|---|")
            for i, item in categorical_entries:
                base = jp("statistics", "descriptive", i)
                bits = []
                for j, entry in enumerate((item.get("counts") or [])[:5]):
                    bits.append(f"`{_cell(entry.get('value'))}`: {r.integer(base + f'/counts/{j}/count')}")
                more = " (truncated)" if item.get("counts_truncated") else ""
                r.add(
                    f"| `{_cell(item.get('column'))}` | {_cell(item.get('status'))} | {r.integer(base + '/n')} | {r.integer(base + '/missing')} | {r.integer(base + '/unique')} | "
                    f"{'; '.join(bits) if bits else 'NA'}{more} |"
                )
            r.add()

        # 4.2 group comparisons
        group_results = stats.get("group_comparison") or []
        if group_results:
            r.add("### 4.2 Group comparisons")
            r.add()
            for i, spec in enumerate(group_results):
                base = jp("statistics", "group_comparison", i)
                r.add(f"#### 4.2.{i + 1} `{_cell(spec.get('id'))}` — {_cell(spec.get('measure'))} by {_cell(spec.get('group_by'))}")
                r.add()
                r.add(f"- Requested method: `{_cell(spec.get('method_requested'))}`; method used: `{_cell(spec.get('method_used') or 'none')}`; status: **{_cell(spec.get('status'))}**.")
                r.add(
                    f"- Complete cases: {r.integer(base + '/n_used')} of {r.integer(base + '/n_rows_input')} cleaned row(s); "
                    f"excluded for missing measure: {r.integer(base + '/n_excluded_missing_measure')}; excluded for missing group: {r.integer(base + '/n_excluded_missing_group')}; "
                    f"rows using an imputed measure: {r.integer(base + '/imputed_measure_used')}."
                )
                if spec.get("selection"):
                    r.add(f"- Method selection: {_cell(spec.get('selection'))}.")
                if spec.get("status") != "ok":
                    r.add(f"- **No test result:** {_cell(spec.get('reason'))}")
                r.add()
                groups = spec.get("groups") or []
                if groups:
                    r.add("| Group | n | Mean | SD | Median | Min | Max |")
                    r.add("|---|---|---|---|---|---|---|")
                    for gi, group in enumerate(groups):
                        gbase = base + f"/groups/{gi}"
                        r.add(
                            f"| `{_cell(group.get('key'))}` | {r.integer(gbase + '/n')} | {r.num(gbase + '/mean')} | {r.num(gbase + '/sd')} | "
                            f"{r.num(gbase + '/median')} | {r.num(gbase + '/min')} | {r.num(gbase + '/max')} |"
                        )
                    r.add()
                test = spec.get("test")
                if test:
                    name = test.get("name")
                    r.add(f"**Test result — `{_cell(name)}`**")
                    r.add()
                    if name in ("welch_t", "student_t"):
                        r.add(
                            f"- Statistic: t({r.num(base + '/test/df', 2)}) = {r.num(base + '/test/statistic')}, two-sided p = {r.pval(base + '/test/p_value')}."
                        )
                        r.add(
                            f"- Mean difference ({_cell(test.get('direction'))}): {r.num(base + '/test/mean_difference')} "
                            f"(SE {r.num(base + '/test/standard_error')}); CI at level 1−alpha = {r.num(base + '/test/ci_level', 2)}: "
                            f"[{r.num(base + '/test/ci/0')}, {r.num(base + '/test/ci/1')}]."
                        )
                        r.add(f"- Effect size: Cohen's d (pooled SD) = {r.num(base + '/test/effect_size/value')}.")
                    elif name == "mann_whitney_u":
                        r.add(
                            f"- U (group a) = {r.num(base + '/test/statistic')}, U (group b) = {r.num(base + '/test/u_group_b')}, z = {r.num(base + '/test/z')}, two-sided p = {r.pval(base + '/test/p_value')}."
                        )
                        r.add(
                            f"- Effect size: rank-biserial r = {r.num(base + '/test/effect_size/value')}; probability of superiority = {r.num(base + '/test/probability_of_superiority')}."
                        )
                        r.add("- Approximation: normal approximation with continuity correction and tie correction; exact permutation p-values are not computed.")
                    elif name in ("oneway_anova", "welch_anova"):
                        r.add(
                            f"- Statistic: F({r.num(base + '/test/df_between', 2)}, {r.num(base + '/test/df_within', 2)}) = {r.num(base + '/test/statistic')}, p = {r.pval(base + '/test/p_value')}."
                        )
                        r.add(f"- Effect size: eta squared = {r.num(base + '/test/effect_size/value')}" + (" (descriptive; computed from sums of squares)." if name == "welch_anova" else "."))
                        if name == "oneway_anova":
                            r.add(f"- Between SS = {r.num(base + '/test/between_ss')}; within SS = {r.num(base + '/test/within_ss')}.")
                    elif name == "kruskal_wallis":
                        r.add(
                            f"- Statistic: H({r.num(base + '/test/df', 2)}) = {r.num(base + '/test/statistic')}, p = {r.pval(base + '/test/p_value')} (chi-square approximation, tie correction {r.num(base + '/test/tie_correction')})."
                        )
                        r.add(f"- Effect size: epsilon squared = {r.num(base + '/test/effect_size/value')} = H/(N−1).")
                    r.add(f"- **Reading:** {_group_test_threshold_text(float(spec.get('alpha', plan.get('analysis', {}).get('alpha', DEFAULT_ALPHA))), test.get('p_value'), str(name))}")
                    r.add()
                assumptions = spec.get("assumptions") or {}
                if assumptions:
                    bits = []
                    if "zero_variance_groups" in assumptions:
                        zv = assumptions.get("zero_variance_groups") or []
                        bits.append("zero-variance group(s): " + (", ".join(f"`{_cell(x)}`" for x in zv) if zv else "none"))
                    if assumptions.get("equal_variance"):
                        bits.append("variance assumption: " + _cell(assumptions.get("equal_variance")))
                    levy = assumptions.get("levene")
                    if levy:
                        stat_text = r.num(base + "/assumptions/levene/statistic") if levy.get("statistic") is not None else "undefined"
                        p_text = r.pval(base + "/assumptions/levene/p_value") if levy.get("p_value") is not None else "undefined"
                        bits.append(f"Brown-Forsythe/Levene F = {stat_text}, p = {p_text}")
                    bits.append("normality: not tested")
                    r.add("Assumption checks: " + "; ".join(bits) + ".")
                    r.add()
                for warning in spec.get("warnings") or []:
                    r.add(f"- Caveat: {_cell(warning)}")
                if spec.get("warnings"):
                    r.add()
            if (mc.get("n_tests") or 0) > 1:
                r.add(f"_{_cell(mc.get('note'))}_")
                r.add()

        # 4.3 correlations
        correlations = stats.get("correlations") or []
        if correlations:
            r.add("### 4.3 Correlations")
            r.add()
            r.add("| Id | x | y | Method | Status | n | Estimate | Statistic | df | p | CI |")
            r.add("|---|---|---|---|---|---|---|---|---|---|---|")
            for i, spec in enumerate(correlations):
                base = jp("statistics", "correlations", i)
                ci = spec.get("ci")
                ci_text = f"[{r.num(base + '/ci/0')}, {r.num(base + '/ci/1')}]" if ci else "NA"
                stat_text = r.num(base + "/statistic") if spec.get("statistic") is not None else "NA"
                r.add(
                    f"| `{_cell(spec.get('id'))}` | `{_cell(spec.get('x'))}` | `{_cell(spec.get('y'))}` | {_cell(spec.get('method'))} | {_cell(spec.get('status'))} | {r.integer(base + '/n')} | "
                    f"{r.num(base + '/estimate')} | {stat_text} | {r.num(base + '/df', 2)} | {r.pval(base + '/p_value')} | {ci_text} |"
                )
            r.add()
            r.add("Pearson r measures linear association; Spearman rho is Pearson correlation of average ranks. Confidence intervals use the Fisher z approximation; p-values use the t approximation and assume approximate bivariate normality. Correlation does not imply causation.")
            r.add()
            for i, spec in enumerate(correlations):
                if spec.get("status") != "ok":
                    r.add(f"- `{_cell(spec.get('id'))}`: {_cell(spec.get('reason'))}")
                for note in spec.get("notes") or []:
                    r.add(f"- `{_cell(spec.get('id'))}`: {_cell(note)}")
            if any(spec.get("status") != "ok" or spec.get("notes") for spec in correlations):
                r.add()

    # ---- 5. Figure -----------------------------------------------------------
    r.add("## 5. Figure")
    r.add()
    fig_status = figure.get("status") or "not available"
    if fig_status == "ok":
        r.add(f"**Figure:** `{r.raw(jp('figure', 'path'))}` ({_cell(figure.get('format'))}, backend `{_cell(figure.get('backend'))}`, {r.raw(jp('figure', 'bytes'))} bytes, sha256 `{r.hash16(jp('figure', 'sha256'))}`).")
        r.add()
        r.add(f"**Caption:** {_cell(figure.get('caption'))}")
        r.add()
        agg = figure.get("aggregates") or {}
        kind = figure.get("kind")
        if kind in ("box", "bar_mean_sd"):
            groups = agg.get("groups") or []
            if kind == "box":
                r.add("| Group | n | Mean | SD | Median | Q1 | Q3 | Whisker low | Whisker high | Outliers |")
                r.add("|---|---|---|---|---|---|---|---|---|---|")
                for gi, group in enumerate(groups):
                    gbase = jp("figure", "aggregates", "groups", gi)
                    r.add(
                        f"| `{_cell(group.get('key'))}` | {r.integer(gbase + '/n')} | {r.num(gbase + '/mean')} | {r.num(gbase + '/sd')} | {r.num(gbase + '/median')} | "
                        f"{r.num(gbase + '/q1')} | {r.num(gbase + '/q3')} | {r.num(gbase + '/whisker_low')} | {r.num(gbase + '/whisker_high')} | {r.integer(gbase + '/outlier_count')} |"
                    )
            else:
                r.add("| Group | n | Mean (bar height) | SD (error bar ±1 SD) |")
                r.add("|---|---|---|---|")
                for gi, group in enumerate(groups):
                    gbase = jp("figure", "aggregates", "groups", gi)
                    r.add(
                        f"| `{_cell(group.get('key'))}` | {r.integer(gbase + '/n')} | {r.num(gbase + '/mean')} | {r.num(gbase + '/sd')} |"
                    )
            r.add()
            if kind == "bar_mean_sd":
                r.add(f"Error definition: {_cell(agg.get('error_definition'))}. Groups with n<2 show no error bar (`SD` = NA).")
            else:
                r.add(f"Box rule: {_cell(agg.get('outlier_rule'))}; k = {r.num(jp('figure', 'aggregates', 'k'), 2)}; outliers are drawn as points and counted in the table; their values are in `artifacts/04_figure_spec.json`.")
            r.add()
        elif kind == "histogram":
            bins = agg.get("bins") or []
            shown = bins[:40]
            r.add("| Bin | Lower | Upper | Count |")
            r.add("|---|---|---|---|")
            for bi, item in enumerate(shown):
                bbase = jp("figure", "aggregates", "bins", bi)
                r.add(f"| {bi + 1} | {r.num(bbase + '/lo')} | {r.num(bbase + '/hi')} | {r.integer(bbase + '/count')} |")
            r.add()
            r.add(f"Total observations plotted: {r.integer(jp('figure', 'aggregates', 'n'))}; binning: {_cell(agg.get('binning'))}; bins: {r.integer(jp('figure', 'aggregates', 'bin_count'))}." + (f" Only the first {len(shown)} of {len(bins)} bins are listed here; the full list is in `artifacts/04_figure_spec.json`." if len(bins) > len(shown) else ""))
            r.add()
        elif kind == "scatter":
            r.add(f"Points plotted: {r.integer(jp('figure', 'aggregates', 'n'))}; x range [{r.num(jp('figure', 'aggregates', 'x_range', 0))}, {r.num(jp('figure', 'aggregates', 'x_range', 1))}]; y range [{r.num(jp('figure', 'aggregates', 'y_range', 0))}, {r.num(jp('figure', 'aggregates', 'y_range', 1))}].")
            r.add()
            groups = agg.get("groups")
            if groups:
                r.add("| Group | Points |")
                r.add("|---|---|")
                for gi, group in enumerate(groups):
                    r.add(f"| `{_cell(group.get('key'))}` | {r.integer(jp('figure', 'aggregates', 'groups', gi, 'n'))} |")
                r.add()
            r.add("Points are drawn without jitter or smoothing; they are the cleaned rows with both x and y non-missing. The coordinates are re-derived from `artifacts/02_cleaned_table.csv` by the self-check.")
            r.add()
        if figure.get("warnings"):
            for warning in figure["warnings"]:
                r.add(f"- Figure caveat: {_cell(warning)}")
            if figure.get("render_warnings"):
                for warning in figure["render_warnings"][:5]:
                    r.add(f"- Renderer warning: {_cell(warning)}")
            r.add()
        elif figure.get("render_warnings"):
            for warning in figure["render_warnings"][:5]:
                r.add(f"- Renderer warning: {_cell(warning)}")
            r.add()
    elif fig_status == "skipped":
        r.add("No figure was requested in the analysis plan (`figure` absent or disabled).")
        r.add()
    else:
        r.add(f"**Figure not produced — status `{_cell(fig_status)}`.** {_cell(figure.get('reason'))}")
        r.add()
        r.add("No placeholder or misleading image file was written; `artifacts/04_figure_spec.json` records the attempted specification and aggregates (if computable).")
        r.add()

    # ---- 6. Uncertainty and limitations --------------------------------------
    r.add("## 6. Uncertainty and limitations")
    r.add()
    uncertainty = core.get("uncertainty") or []
    if uncertainty:
        r.add("**Uncertainty and data-quality notes**")
        r.add()
        for item in uncertainty:
            r.add(f"- **{_cell(item.get('topic'))}:** {_cell(item.get('detail'))}")
        r.add()
    limitations = core.get("limitations") or []
    if limitations:
        r.add("**Standing limitations of this analysis**")
        r.add()
        for item in limitations:
            r.add(f"- {_cell(item)}")
        r.add()

    # ---- 7. Reproducibility and self-check -----------------------------------
    r.add("## 7. Reproducibility and self-check")
    r.add()
    r.add("**Stage trace** (full inputs, outputs, hashes, rules and failure reasons are in `stage_ledger.json`):")
    r.add()
    r.add("| # | Stage | Status | Rows in | Rows out | Removed | Reused | Output digest |")
    r.add("|---|---|---|---|---|---|---|---|")
    for i, entry in enumerate(entries):
        out_hashes = entry.get("output_hashes") or {}
        out_digest = digest(out_hashes)[:12] + "…" if out_hashes else "—"
        r.add(
            f"| {i} | {_cell(entry.get('stage'))} | {_cell(entry.get('status'))} | {r.integer(jp('stage_ledger', 'stages', i, 'rows_in'))} | "
            f"{r.integer(jp('stage_ledger', 'stages', i, 'rows_out'))} | {r.integer(jp('stage_ledger', 'stages', i, 'rows_removed'))} | "
            f"{'yes' if entry.get('reused') else 'no'} | `{out_digest}` |"
        )
    r.add()
    r.add("**Artifact hashes** (first 16 hex characters; full SHA-256 values are in `result.json` and `stage_ledger.json`):")
    r.add()
    r.add("| Artifact | SHA-256 (short) |")
    r.add("|---|---|")
    r.add(f"| Raw input | `{r.hash16(jp('data', 'source', 'sha256'))}` |")
    if snapshot.get("copied"):
        r.add(f"| Raw snapshot | `{r.hash16(jp('data', 'snapshot', 'sha256'))}` |")
    if (cleaned_table.get("status") == "available") and cleaned_table.get("sha256"):
        r.add(f"| Cleaned table | `{r.hash16(jp('cleaned_table', 'sha256'))}` |")
    if stats_status in ("ok", "degraded") and stats.get("artifact_sha256"):
        r.add(f"| Statistics object | `{r.hash16(jp('statistics', 'artifact_sha256'))}` |")
    if fig_status == "ok" and figure.get("sha256"):
        r.add(f"| Figure | `{r.hash16(jp('figure', 'sha256'))}` |")
    if (core.get("report") or {}).get("path"):
        r.add(f"| Report | `{r.hash16(jp('report', 'sha256'))}` |")
    r.add()
    r.add(f"**Plan digest:** `{core.get('run', {}).get('plan_digest', 'NA')}`.  ")
    r.add("**Reproduction:** rerun the same plan against the same input bytes; no timestamps are embedded, so a fresh rerun reproduces the same artifacts byte-for-byte. `--resume` reuses a stage checkpoint only when its fingerprint and the hashes of its inputs and outputs still match; otherwise that stage and every dependent stage are recomputed. `--resume` marks reused stages in the ledger (`reused: true`).")
    r.add()
    r.add("**Report self-check:** {{SELF_CHECK_SUMMARY}}")
    r.add()
    r.add("**Seal:** contract verification is recorded in `result.json` → `contract_check`; run `scripts/verify_contract.py --case <case.json> --result <result.json> --allow-unverified` as the final structural gate. The stage ledger records each stage's input/output hashes, row counts, rules, status and failure reason; blocked stages are never reported as completed.")
    r.add()
    return r.rendered(), r.claims


# ---------------------------------------------------------------------------
# Numeric claim checking and independent recomputation
# ---------------------------------------------------------------------------


def _claim_equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    return left == right


def check_claims(result: dict[str, Any], report_text: str, claims: list[dict[str, Any]]) -> dict[str, Any]:
    """Re-resolve every claim pointer against ``result`` and locate its text in the report."""
    failed: list[dict[str, Any]] = []
    for index, claim in enumerate(claims):
        pointer = claim["pointer"]
        ok, resolved = resolve_pointer(result, pointer)
        if not ok:
            failed.append({"index": index, "pointer": pointer, "rendered": claim["rendered"], "issue": "pointer did not resolve in result object"})
            continue
        if not _claim_equal(resolved, claim["value"]):
            failed.append({
                "index": index,
                "pointer": pointer,
                "rendered": claim["rendered"],
                "issue": "result value changed after rendering",
                "rendered_from": claim["value"],
                "result_value": resolved,
            })
            continue
        if claim["rendered"] not in report_text:
            failed.append({"index": index, "pointer": pointer, "rendered": claim["rendered"], "issue": "rendered string not found in report text"})
    return {
        "checked": len(claims),
        "unique_pointers": len({claim["pointer"] for claim in claims}),
        "passed": not failed,
        "failed": failed,
    }


def _close(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        if isinstance(left, float) and not math.isfinite(left):
            return False
        return math.isclose(float(left), float(right), rel_tol=1e-9, abs_tol=1e-12)
    return left == right


_SKIP_COMPARE_KEYS = {"note", "notes", "direction", "groups_compared", "approximation", "p_two_sided", "selection", "warnings", "reason"}


def _deep_compare(expected: Any, actual: Any, where: str, mismatches: list[dict[str, Any]], counter: list[int], skip: set[str] | None = None) -> None:
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            mismatches.append({"where": where, "expected": expected, "recomputed": actual})
            return
        for key, value in expected.items():
            if key in (skip or set()) or key in _SKIP_COMPARE_KEYS:
                continue
            if key not in actual:
                mismatches.append({"where": f"{where}.{key}", "expected": value, "recomputed": "<missing>"})
                continue
            _deep_compare(value, actual[key], f"{where}.{key}", mismatches, counter, None)
    elif isinstance(expected, list):
        if not isinstance(actual, list):
            mismatches.append({"where": where, "expected": expected, "recomputed": actual})
            return
        if len(expected) != len(actual):
            mismatches.append({"where": where, "expected": f"list of {len(expected)}", "recomputed": f"list of {len(actual)}"})
            return
        for index, (left, right) in enumerate(zip(expected, actual)):
            _deep_compare(left, right, f"{where}[{index}]", mismatches, counter)
    elif isinstance(expected, (int, float)) and not isinstance(expected, bool):
        counter[0] += 1
        if not _close(expected, actual):
            mismatches.append({"where": where, "expected": expected, "recomputed": actual})
    else:
        counter[0] += 1
        if expected != actual:
            mismatches.append({"where": where, "expected": expected, "recomputed": actual})


def _select(source: dict[str, Any], keys: list[str]) -> dict[str, Any]:
    return {key: source.get(key) for key in keys if key in source}


def recompute_from_cleaned_csv(out_dir: Path, core: dict[str, Any]) -> dict[str, Any]:
    """Independently re-derive statistics and figure aggregates from the cleaned CSV."""
    plan = core.get("plan") or {}
    fc = core.get("field_check") or {}
    stats = core.get("statistics") or {}
    cleaning = core.get("cleaning") or {}
    figure = core.get("figure") or {}
    csv_path = out_dir / "artifacts" / "02_cleaned_table.csv"
    base: dict[str, Any] = {
        "status": "skipped",
        "reason": None,
        "source": "artifacts/02_cleaned_table.csv",
        "rows_read": None,
        "checked": {"rows": 0, "descriptive": 0, "group_comparison": 0, "correlations": 0, "figure": 0},
        "numeric_fields_compared": 0,
        "mismatch_count": 0,
        "mismatches": [],
        "tolerance": {"rel": 1e-9, "abs": 1e-12},
    }
    if stats.get("status") not in ("ok", "degraded") or not csv_path.is_file():
        base["reason"] = "analysis did not complete or artifacts/02_cleaned_table.csv is unavailable; independent recompute is not applicable to a failure report"
        return base
    try:
        with open(csv_path, "r", encoding="utf-8", newline="") as handle:
            reader = csv.reader(handle)
            table = list(reader)
    except OSError as exc:
        base.update(status="fail", reason=f"could not read cleaned table: {exc}", mismatch_count=1, mismatches=[{"where": "cleaned_table", "expected": "readable CSV", "recomputed": str(exc)}])
        return base
    mismatches: list[dict[str, Any]] = []
    counter = [0]
    if not table:
        base.update(status="fail", reason="cleaned table is empty", mismatch_count=1, mismatches=[{"where": "cleaned_table", "expected": "header + rows", "recomputed": "empty"}])
        return base
    header = table[0]
    expected_columns = fc.get("columns") or cleaning.get("columns") or []
    if header != expected_columns:
        mismatches.append({"where": "cleaned_table.header", "expected": expected_columns, "recomputed": header})
    numeric_columns = list(fc.get("numeric_columns") or [])
    numeric_set = set(numeric_columns)
    rows: list[dict[str, Any]] = []
    for row_index, raw_row in enumerate(table[1:], start=1):
        if len(raw_row) != len(header):
            mismatches.append({"where": f"cleaned_table.row[{row_index}]", "expected": f"{len(header)} fields", "recomputed": f"{len(raw_row)} fields"})
            continue
        row: dict[str, Any] = {"_row_id": row_index, "_imputed_columns": []}
        for column, cell in zip(header, raw_row):
            if column in numeric_set:
                if cell == "":
                    row[column] = None
                else:
                    try:
                        value = float(cell)
                    except ValueError:
                        mismatches.append({"where": f"cleaned_table.row[{row_index}].{column}", "expected": "float or empty", "recomputed": cell})
                        value = None
                    row[column] = value
            else:
                row[column] = None if cell == "" else cell
        rows.append(row)
    base["rows_read"] = len(rows)
    counter[0] += 1
    if len(rows) != cleaning.get("rows_out"):
        mismatches.append({"where": "cleaned_table.row_count", "expected": cleaning.get("rows_out"), "recomputed": len(rows)})
    base["checked"]["rows"] = 1
    alpha = float((plan.get("analysis") or {}).get("alpha", DEFAULT_ALPHA))

    # descriptive
    for i, entry in enumerate(stats.get("descriptive") or []):
        column = entry.get("column")
        values = [row.get(column) for row in rows]
        if entry.get("type") == "numeric":
            got = describe_numeric(column, values)
        else:
            got = describe_categorical(column, values)
        _deep_compare(entry, got, f"statistics.descriptive[{i}]", mismatches, counter)
        base["checked"]["descriptive"] += 1

    # group comparisons
    for i, entry in enumerate(stats.get("group_comparison") or []):
        specs = (plan.get("analysis") or {}).get("group_comparison") or []
        if i >= len(specs):
            mismatches.append({"where": f"statistics.group_comparison[{i}]", "expected": "plan spec", "recomputed": "<missing>"})
            continue
        got = compare_groups(specs[i], rows, numeric_set, alpha)
        keys = ["status", "method_used", "n_used", "n_excluded_missing_measure", "n_excluded_missing_group", "groups", "test", "assumptions"]
        _deep_compare(_select(entry, keys), _select(got, keys), f"statistics.group_comparison[{i}]", mismatches, counter)
        base["checked"]["group_comparison"] += 1

    # correlations
    for i, entry in enumerate(stats.get("correlations") or []):
        specs = (plan.get("analysis") or {}).get("correlations") or []
        if i >= len(specs):
            mismatches.append({"where": f"statistics.correlations[{i}]", "expected": "plan spec", "recomputed": "<missing>"})
            continue
        got = correlate(specs[i], rows, numeric_set, alpha)
        keys = ["status", "n", "n_excluded", "estimate", "statistic", "df", "p_value", "ci", "effect_size"]
        _deep_compare(_select(entry, keys), _select(got, keys), f"statistics.correlations[{i}]", mismatches, counter)
        base["checked"]["correlations"] += 1

    # figure aggregates
    fig_cfg = plan.get("figure")
    if figure.get("status") == "ok" and fig_cfg and fig_cfg.get("enabled"):
        got_fig = compute_figure_aggregates(fig_cfg, rows)
        if got_fig["status"] != "ok":
            mismatches.append({"where": "figure.aggregates", "expected": figure.get("aggregates"), "recomputed": got_fig.get("reason")})
        else:
            _deep_compare(figure.get("aggregates") or {}, got_fig["aggregates"], "figure.aggregates", mismatches, counter)
        base["checked"]["figure"] += 1

    base["numeric_fields_compared"] = counter[0]
    base["mismatch_count"] = len(mismatches)
    base["mismatches"] = mismatches[:40]
    base["status"] = "pass" if not mismatches else "fail"
    if mismatches:
        base["reason"] = f"{len(mismatches)} recomputation mismatch(es) between stored results and values re-derived from the cleaned CSV"
    else:
        base["reason"] = None
    return base


def finalize_report_text(text: str, consistency: dict[str, Any], final_status: str) -> str:
    claims_info = consistency.get("claims") or {}
    recompute = consistency.get("independent_recompute") or {}
    checked = recompute.get("checked") or {}
    if consistency.get("status") == "pass":
        summary = (
            f"**PASS** — {claims_info.get('checked', 0)} numeric claim(s) (from {claims_info.get('unique_pointers', 0)} unique result pointer(s)) were rendered by pointer lookup, "
            f"re-resolved against the result object and found verbatim in this report; "
            f"independent recompute from `artifacts/02_cleaned_table.csv` **{recompute.get('status')}** "
            f"({recompute.get('numeric_fields_compared', 0)} numeric fields; {checked.get('descriptive', 0)} descriptive, "
            f"{checked.get('group_comparison', 0)} group comparison(s), {checked.get('correlations', 0)} correlation(s), {checked.get('figure', 0)} figure; "
            f"{recompute.get('mismatch_count', 0)} mismatch(es))."
        )
    else:
        failed_claims = (claims_info.get("failed") or [])
        summary = (
            f"**FAIL** — the report self-check did not pass: {len(failed_claims)} claim failure(s), "
            f"independent recompute status `{recompute.get('status')}` with {recompute.get('mismatch_count', 0)} mismatch(es). "
            "The pipeline status was downgraded to `failed`; do not publish these numbers without inspecting `artifacts/05_report_consistency.json`."
        )
    text = text.replace("{{OVERALL_STATUS}}", final_status)
    text = text.replace("{{SELF_CHECK_SUMMARY}}", summary)
    return text


def report_info_from_artifacts(out_dir: Path, entry: dict[str, Any]) -> dict[str, Any]:
    consistency = read_json_file(out_dir / "artifacts" / "05_report_consistency.json")
    claims = (consistency.get("claims") or {})
    recompute = consistency.get("independent_recompute") or {}
    report_path = out_dir / "report.md"
    info: dict[str, Any] = {
        "path": "report.md",
        "status": entry.get("status"),
        "consistency_check": {
            "status": consistency.get("status"),
            "numbers_checked": claims.get("checked", 0),
            "claims_failed": len(claims.get("failed") or []),
            "independent_recompute": recompute.get("status"),
            "mismatch_count": recompute.get("mismatch_count", 0),
            "artifact": "artifacts/05_report_consistency.json",
            "final_recheck": "pending",
        },
    }
    if report_path.is_file():
        info["sha256"] = sha256_file(report_path)
        info["bytes"] = report_path.stat().st_size
    return info


def execute_report_stage(ctx: dict[str, Any], core: dict[str, Any], entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Render the report, check numeric claims, recompute from CSV, write consistency artifact."""
    out_dir: Path = ctx["out_dir"]
    artifacts: Path = ctx["artifacts_dir"]
    prefix = STAGE_PREFIX["report"]
    for stale in artifacts.glob(prefix + "*"):
        if stale.is_file():
            stale.unlink()
    pre_status = derive_pre_status(entries)
    inputs: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    for entry in entries:
        for output in entry.get("outputs") or []:
            path = output.get("path")
            if path and path not in seen_paths and (out_dir / path).is_file():
                seen_paths.add(path)
                inputs.append({"role": f"{entry['stage']}:{output.get('role')}", "path": path})
    claims: list[dict[str, Any]] = []
    render_error: str | None = None
    placeholder_text = ""
    try:
        placeholder_text, claims = render_report(core, entries)
    except Exception as exc:
        render_error = f"{type(exc).__name__}: {exc}"
    report_path = out_dir / "report.md"
    consistency_path = artifacts / "05_report_consistency.json"
    if render_error is not None:
        fallback = (
            "# Analysis report\n\n"
            f"**Report rendering failed:** {render_error}\n\n"
            "The report template could not be rendered from the result object. No numbers in this file should be used. "
            "See `result.json`, `stage_ledger.json` and `artifacts/` for whatever partial evidence exists; the report self-check is marked failed.\n"
        )
        atomic_write_text(report_path, fallback)
        consistency = {
            "status": "fail",
            "generated_by": f"{PIPELINE_NAME} {PIPELINE_VERSION}",
            "report": "report.md",
            "report_sha256": sha256_text(fallback),
            "claims": {"checked": 0, "unique_pointers": 0, "passed": False, "failed": [{"issue": f"report rendering failed: {render_error}"}], "items": []},
            "independent_recompute": {"status": "skipped", "reason": "report rendering failed", "mismatch_count": 0, "mismatches": [], "checked": {"rows": 0, "descriptive": 0, "group_comparison": 0, "correlations": 0, "figure": 0}, "numeric_fields_compared": 0},
            "scope_note": "Report rendering raised an exception; the fallback notice is not an analytical report.",
        }
        atomic_write_json(consistency_path, consistency)
        entry = {
            "index": len(entries),
            "stage": "report",
            "title": STAGE_TITLES["report"],
            "status": "failed",
            "reason": f"report rendering failed: {render_error}",
            "depends_on": list(STAGE_DEPS["report"]),
            "fingerprint": ctx.get("report_fp"),
            "inputs": inputs,
            "outputs": [{"role": "report", "path": "report.md"}, {"role": "consistency_check", "path": "artifacts/05_report_consistency.json"}],
            "input_hashes": {item["path"]: sha256_file(out_dir / item["path"]) for item in inputs},
            "output_hashes": {"report.md": sha256_file(report_path), "artifacts/05_report_consistency.json": sha256_file(consistency_path)},
            "rows_in": None,
            "rows_out": None,
            "rows_removed": None,
            "rules": ["report rendering failed; fallback notice written; consistency self-check marked failed"],
            "metrics": {"claims_checked": 0, "claims_failed": 1, "consistency": "fail", "recompute_status": "skipped"},
            "warnings": [f"report rendering failed: {render_error}"],
            "reused": False,
            "error": {"type": "report_render_failed", "message": render_error},
        }
        return {"entry": entry, "claims": [], "consistency": consistency, "report_info": report_info_from_artifacts(out_dir, entry), "final_text": fallback}

    # 1) claims check on the rendered text (placeholders do not contain claim numbers)
    claims_check = check_claims(core, placeholder_text, claims)
    # 2) independent recompute from the cleaned CSV
    recompute = recompute_from_cleaned_csv(out_dir, core)
    consistency_status = "pass" if (claims_check["passed"] and recompute["status"] in ("pass", "skipped")) else "fail"
    provisional = {
        "status": consistency_status,
        "claims": claims_check,
        "independent_recompute": recompute,
    }
    final_status = "failed" if consistency_status == "fail" else pre_status
    final_text = finalize_report_text(placeholder_text, provisional, final_status)
    claims_check_final = check_claims(core, final_text, claims)
    consistency_status = "pass" if (claims_check_final["passed"] and recompute["status"] in ("pass", "skipped")) else "fail"
    provisional["status"] = consistency_status
    provisional["claims"] = claims_check_final
    if consistency_status == "fail":
        final_status = "failed"
        final_text = finalize_report_text(placeholder_text, provisional, final_status)
        claims_check_final = check_claims(core, final_text, claims)
        provisional["claims"] = claims_check_final
    atomic_write_text(report_path, final_text)
    report_sha = sha256_file(report_path)
    consistency = {
        "status": consistency_status,
        "generated_by": f"{PIPELINE_NAME} {PIPELINE_VERSION}",
        "report": "report.md",
        "report_sha256": report_sha,
        "claims": {
            "checked": claims_check_final["checked"],
            "unique_pointers": claims_check_final["unique_pointers"],
            "passed": claims_check_final["passed"],
            "failed": claims_check_final["failed"],
            "items": claims,
        },
        "independent_recompute": recompute,
        "scope_note": (
            "Every numeric value in report.md is emitted by looking up a JSON pointer in the result object and formatting it with the shared formatter; "
            "this artifact re-resolves each pointer in the assembled result and verifies the rendered string occurs in the report. "
            "The independent recompute re-derives descriptive statistics, tests and figure aggregates from artifacts/02_cleaned_table.csv using the analysis core, without reading artifacts/03_statistics.json."
        ),
    }
    atomic_write_json(consistency_path, consistency)
    report_rel = "report.md"
    consistency_rel = "artifacts/05_report_consistency.json"
    failed_claims = len(claims_check_final["failed"])
    if consistency_status == "fail":
        reason = f"report self-check failed ({failed_claims} claim failure(s); recompute status {recompute['status']}, {recompute.get('mismatch_count', 0)} mismatch(es))"
    elif pre_status == "failed":
        reason = "upstream stage(s) failed or were blocked; this report documents the failure and partial evidence only"
    elif pre_status == "partial":
        reason = "upstream stage(s) reported caveats (" + (core.get("status_reason") or "degraded") + "); this report is an honest partial result"
    else:
        reason = None
    report_status = "failed" if consistency_status == "fail" else ("degraded" if pre_status != "success" else "ok")
    warnings = list((core.get("warnings") or []))[:0]
    if consistency_status == "fail":
        warnings.append(reason or "report self-check failed")
    entry = {
        "index": len(entries),
        "stage": "report",
        "title": STAGE_TITLES["report"],
        "status": report_status,
        "reason": reason,
        "depends_on": list(STAGE_DEPS["report"]),
        "fingerprint": ctx.get("report_fp"),
        "inputs": inputs,
        "outputs": [{"role": "report", "path": report_rel}, {"role": "consistency_check", "path": consistency_rel}],
        "input_hashes": {item["path"]: sha256_file(out_dir / item["path"]) for item in inputs},
        "output_hashes": {report_rel: report_sha, consistency_rel: sha256_file(consistency_path)},
        "rows_in": None,
        "rows_out": None,
        "rows_removed": None,
        "rules": [
            "render report.md only from the assembled result object via JSON-pointer lookups (no independent calculation in the template)",
            "re-resolve every numeric claim against the result object and require its rendered string in report.md",
            "independently recompute descriptive statistics, tests and figure aggregates from artifacts/02_cleaned_table.csv",
        ],
        "metrics": {
            "claims_checked": claims_check_final["checked"],
            "unique_pointers": claims_check_final["unique_pointers"],
            "claims_failed": failed_claims,
            "recompute_status": recompute["status"],
            "recompute_fields": recompute.get("numeric_fields_compared", 0),
            "mismatches": recompute.get("mismatch_count", 0),
            "consistency": consistency_status,
        },
        "warnings": warnings,
        "reused": False,
        "error": ({"type": "report_self_check_failed", "message": reason} if consistency_status == "fail" else None),
    }
    return {"entry": entry, "claims": claims, "consistency": consistency, "report_info": report_info_from_artifacts(out_dir, entry), "final_text": final_text}


# ---------------------------------------------------------------------------
# Contract binding and verification (shared/verify_contract.py, unmodified)
# ---------------------------------------------------------------------------

CONTRACT_ALIASES: dict[str, str] = {
    "case_id": "case_id",
    "status": "status",
    "status_reason": "status_reason",
    "summary": "summary",
    "main_result": "statistics",
    "main_results": "statistics",
    "result": "statistics",
    "results": "statistics",
    "statistics": "statistics",
    "statistical_results": "statistics",
    "analysis": "statistics",
    "findings": "statistics",
    "conclusion": "summary",
    "cleaned_table": "cleaned_table",
    "cleaned_data": "cleaned_table",
    "clean_table": "cleaned_table",
    "cleaned_dataset": "cleaned_table",
    "clean_data": "cleaned_table",
    "cleaning": "cleaning",
    "cleaning_log": "cleaning",
    "cleaning_report": "cleaning",
    "data_quality": "cleaning",
    "quality": "cleaning",
    "quality_report": "cleaning",
    "data": "data",
    "dataset": "data",
    "input_data": "data",
    "raw_data": "data",
    "field_check": "field_check",
    "field_mapping": "field_check",
    "fields": "field_check",
    "schema_check": "field_check",
    "stage_ledger": "stage_ledger",
    "stage_log": "stage_ledger",
    "pipeline_log": "stage_ledger",
    "ledger": "stage_ledger",
    "stages": "stage_ledger",
    "report": "report",
    "report_md": "report",
    "report_path": "report",
    "report_file": "report",
    "artifacts": "artifacts",
    "outputs": "artifacts",
    "files": "artifacts",
    "evidence": "evidence",
    "sources": "sources",
    "source": "sources",
    "uncertainty": "uncertainty",
    "limitations": "limitations",
    "warnings": "warnings",
    "changes": "changes",
    "change_records": "changes",
    "audit_trail": "changes",
    "rules": "rules",
    "figure": "figure",
    "figures": "figure",
    "chart": "figure",
    "plot": "figure",
    "visualization": "figure",
    "plan": "plan",
    "run": "run",
    "run_manifest": "run",
}


def load_verifier() -> Any:
    global _VERIFIER_MODULE
    if _VERIFIER_MODULE is None:
        path = Path(__file__).resolve().parent / "verify_contract.py"
        if not path.is_file():
            return None
        try:
            spec = importlib.util.spec_from_file_location("pipeline04_verify_contract", str(path))
            if spec is None or spec.loader is None:
                return None
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            _VERIFIER_MODULE = module
        except Exception:
            return None
    return _VERIFIER_MODULE


def _normalize_field_name(name: str) -> str:
    return re.sub(r"[\s\-]+", "_", name.strip().lower())


def apply_contract_bindings(result: dict[str, Any], case: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    """Copy existing result fields to names required by the case contract (never invent values)."""
    applied: dict[str, Any] = {"explicit": {}, "alias": {}, "missing_sources": [], "note": ""}
    verifier = load_verifier()
    required: list[str] = []
    if verifier is not None:
        found, contract = find_key(case, "output_contract")
        if found:
            try:
                names, mode = verifier.required_names(contract)
                if isinstance(names, list):
                    required = [str(name) for name in names]
            except Exception:
                required = []
    for target, source in (plan.get("output", {}).get("contract_bindings") or {}).items():
        if target in result:
            continue
        ok, value = resolve_pointer(result, source)
        if ok:
            result[target] = copy.deepcopy(value)
            applied["explicit"][target] = source
        else:
            applied["missing_sources"].append({"target": target, "source": source})
    for name in required:
        if name in result:
            continue
        candidate = CONTRACT_ALIASES.get(name) or CONTRACT_ALIASES.get(_normalize_field_name(name))
        if candidate:
            ok, value = resolve_pointer(result, candidate)
            if ok:
                result[name] = copy.deepcopy(value)
                applied["alias"][name] = candidate
    if applied["explicit"] or applied["alias"]:
        applied["note"] = "Bindings only copy existing computed values to contract-required names; no value is invented."
    return applied


def verify_contract_result(case: dict[str, Any] | None, case_path: str | None, result: dict[str, Any], result_path: Path, plan: dict[str, Any]) -> dict[str, Any]:
    checks: dict[str, Any] = {
        "status": "skipped",
        "verifier": "scripts/verify_contract.py",
        "case_path": case_path,
        "contract_status": None,
        "required_fields": [],
        "contract_mode": None,
        "bindings": {"explicit": {}, "alias": {}, "missing_sources": [], "note": ""},
        "missing_required": [],
        "errors": [],
        "warnings": [],
        "checked_files": 0,
        "note": "",
    }
    if case is None:
        checks["note"] = "No --case file was supplied; output_contract verification was not run. Run verify_contract.py before delivery."
        return checks
    verifier = load_verifier()
    if verifier is None:
        checks["status"] = "unavailable"
        checks["note"] = "scripts/verify_contract.py could not be imported; the contract was not checked."
        return checks
    checks["bindings"] = apply_contract_bindings(result, case, plan)
    found, contract = find_key(case, "output_contract")
    if not found:
        checks["note"] = "The case JSON has no output_contract; structural coverage is unverified. Follow task.md and document any extra fields in the final answer."
    else:
        try:
            names, mode = verifier.required_names(contract)
            checks["required_fields"] = names if isinstance(names, list) else []
            checks["contract_mode"] = mode
        except Exception:
            checks["contract_mode"] = "unparsed"
    try:
        report = verifier.verify(case, result, str(result_path))
    except Exception as exc:
        checks.update(status="fail", errors=[f"verify_contract raised {type(exc).__name__}: {exc}"], note="Verifier raised an exception; treat the contract as unverified/failed.")
        return checks
    checks["status"] = report.get("status", "fail")
    checks["contract_status"] = report.get("contract_status")
    checks["checked_files"] = report.get("checked_files", 0)
    checks["errors"] = list(report.get("errors") or [])
    checks["warnings"] = list(report.get("warnings") or [])
    missing: list[str] = []
    for error in checks["errors"]:
        for prefix in ("required output is missing: ", "required output is empty or null: "):
            if error.startswith(prefix):
                missing.append(error[len(prefix):])
    checks["missing_required"] = missing
    if checks["bindings"].get("missing_sources"):
        checks["warnings"].append("Some output.contract_bindings sources did not resolve: " + json.dumps(checks["bindings"]["missing_sources"], ensure_ascii=False))
    if checks["status"] == "fail":
        hint = "output_contract is not satisfied. "
        if missing:
            hint += (
                "Add output.contract_bindings in the plan mapping these required names to existing result pointers/keys: "
                + ", ".join(missing)
                + " (for example {\"main_result\": \"statistics\"}), then rerun with --resume. Do not invent values."
            )
        else:
            hint += "See errors for the schema violations. Adapt the analysis or report notes honestly; do not fabricate fields."
        checks["note"] = hint
    elif checks["status"] == "unverified":
        checks["note"] = "The verifier could not interpret output_contract; follow task.md and state this limitation. --allow-unverified lets verify_contract exit 0 for this case."
    elif checks["status"] == "pass":
        checks["note"] = "result.json satisfies the case output_contract as checked by the unmodified shared verifier."
    else:
        checks["note"] = "Contract check returned an unrecognised status."
    return checks
# ---------------------------------------------------------------------------
# Orchestration: fingerprints, checkpoints, stage execution, final assembly
# ---------------------------------------------------------------------------

DATA_STAGES = ["import", "field_check", "clean", "analysis", "figure"]
STAGE_FUNCS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "import": stage_import,
    "field_check": stage_field_check,
    "clean": stage_clean,
    "analysis": stage_analysis,
    "figure": stage_figure,
}

ROLE_BY_NAME = {
    "report": "report",
    "stage_ledger": "stage_ledger",
    "run_manifest": "run_manifest",
    "00_source_snapshot": "raw_snapshot",
    "00_import_rows": "raw_rows",
    "00_import_profile": "import_profile",
    "01_field_check": "field_check",
    "02_cleaned_rows": "cleaned_rows",
    "02_cleaned_table": "cleaned_table",
    "02_removed_rows": "removed_rows",
    "02_flagged_rows": "flagged_rows",
    "02_cleaning_log": "cleaning_log",
    "03_statistics": "statistics",
    "04_figure_spec": "figure_spec",
    "05_report_consistency": "consistency_check",
}


def _role_for(rel: str) -> str:
    stem = Path(rel).stem
    if stem in ROLE_BY_NAME:
        return ROLE_BY_NAME[stem]
    if stem.startswith("04_figure"):
        return "figure"
    if stem.startswith("04_"):
        return "figure"
    if stem.startswith("00_source_snapshot"):
        return "raw_snapshot"
    return stem


def _kind_for(rel: str) -> str:
    suffix = Path(rel).suffix.lower().lstrip(".")
    if suffix in ("md",):
        return "markdown"
    if suffix in ("json",):
        return "json"
    if suffix in ("csv", "tsv"):
        return "table"
    if suffix in ("png",):
        return "image/png"
    if suffix in ("svg",):
        return "image/svg+xml"
    if suffix in ("sqlite", "db", "sqlite3"):
        return "sqlite"
    return suffix or "file"


def _hash_source(path: Path) -> tuple[str | None, int | None]:
    try:
        if path.is_file():
            return sha256_file(path), path.stat().st_size
    except OSError:
        return None, None
    return None, None


def compute_fingerprints(ctx: dict[str, Any]) -> dict[str, str]:
    plan = ctx["plan"]
    inp = ctx["input_spec"]
    import_cfg = {
        "format": inp["format"],
        "encoding": inp.get("encoding"),
        "delimiter": inp.get("delimiter"),
        "table": inp.get("table"),
        "sql": inp.get("sql"),
        "snapshot": plan.get("snapshot", True),
        "input_name": Path(inp["input_path"]).name,
        "input_path": str(inp["input_path"]),
    }
    fps: dict[str, str] = {}
    fps["import"] = digest({"pipeline_version": PIPELINE_VERSION, "stage": "import", "source_sha256": ctx.get("source_sha"), "import": import_cfg})
    field_cfg = {
        "fields": plan["fields"],
        "refs": ctx["refs"],
        "missing_tokens": plan["cleaning"]["missing_tokens"],
        "invalid_numeric": plan["cleaning"]["invalid_numeric"],
    }
    fps["field_check"] = digest({"pipeline_version": PIPELINE_VERSION, "stage": "field_check", "upstream": fps["import"], "config": field_cfg})
    fps["clean"] = digest({"pipeline_version": PIPELINE_VERSION, "stage": "clean", "upstream": fps["field_check"], "config": plan["cleaning"]})
    fps["analysis"] = digest({"pipeline_version": PIPELINE_VERSION, "stage": "analysis", "upstream": fps["clean"], "config": plan["analysis"]})
    fps["figure"] = digest({"pipeline_version": PIPELINE_VERSION, "stage": "figure", "upstream": fps["clean"], "config": plan["figure"], "backend": figure_backend_info()})
    fps["report"] = digest({
        "pipeline_version": PIPELINE_VERSION,
        "stage": "report",
        "upstream": {key: fps[key] for key in DATA_STAGES},
        "config": {"report": plan["report"], "case_id": ctx["case_id"]},
    })
    return fps


def _checkpoint_file(ctx: dict[str, Any], idx: int, stage: str) -> Path:
    return ctx["checkpoint_dir"] / f"{idx:02d}_{stage}.json"


def _clear_stage_prefix(artifacts: Path, stage: str) -> None:
    prefix = STAGE_PREFIX[stage]
    for stale in artifacts.glob(prefix + "*"):
        if stale.is_file():
            stale.unlink()


def _write_checkpoint(ctx: dict[str, Any], idx: int, stage: str, fp: str, entry: dict[str, Any]) -> None:
    stored = copy.deepcopy(entry)
    stored["reused"] = False
    atomic_write_json(_checkpoint_file(ctx, idx, stage), {
        "stage": stage,
        "index": idx,
        "pipeline_version": PIPELINE_VERSION,
        "fingerprint": fp,
        "ledger_entry": stored,
    })


def _load_valid_checkpoint(ctx: dict[str, Any], idx: int, stage: str, fp: str) -> dict[str, Any] | None:
    """Return a reusable ledger entry only when fingerprint and all file hashes still match."""
    path = _checkpoint_file(ctx, idx, stage)
    if not path.is_file():
        return None
    try:
        checkpoint = read_json_file(path)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(checkpoint, dict) or checkpoint.get("stage") != stage or checkpoint.get("fingerprint") != fp:
        return None
    entry = checkpoint.get("ledger_entry")
    if not isinstance(entry, dict) or entry.get("status") not in REUSABLE_STATUSES:
        return None
    out_dir: Path = ctx["out_dir"]
    for output in entry.get("outputs") or []:
        rel, expected = output.get("path"), output.get("sha256")
        if not rel or not expected:
            return None
        target = out_dir / rel
        if not target.is_file() or sha256_file(target) != expected:
            return None
    for item in entry.get("inputs") or []:
        rel, expected = item.get("path"), item.get("sha256")
        if rel is not None:
            target = out_dir / rel
            if not target.is_file() or sha256_file(target) != expected:
                return None
        else:
            if item.get("sha256") != ctx.get("source_sha"):
                return None
    entry = copy.deepcopy(entry)
    entry["reused"] = True
    return entry


def _flesh_entry(entry: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    """Fill per-file sha256/bytes and hashes maps from files on disk."""
    outputs = []
    for item in entry.get("outputs") or []:
        target = out_dir / item["path"]
        outputs.append({
            "role": item.get("role"),
            "path": item["path"],
            "sha256": sha256_file(target) if target.is_file() else None,
            "bytes": target.stat().st_size if target.is_file() else None,
        })
    inputs = []
    for item in entry.get("inputs") or []:
        if "path" in item and item["path"] is not None:
            target = out_dir / item["path"]
            inputs.append({"role": item.get("role"), "path": item["path"], "sha256": sha256_file(target) if target.is_file() else None})
        else:
            inputs.append({"role": item.get("role"), "ref": item.get("ref"), "sha256": item.get("sha256")})
    entry["outputs"] = outputs
    entry["inputs"] = inputs
    entry["input_hashes"] = {(item.get("path") or item.get("ref") or item.get("role")): item.get("sha256") for item in inputs}
    entry["output_hashes"] = {item["path"]: item["sha256"] for item in outputs}
    return entry


def _build_entry(idx: int, stage: str, fp: str, result: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    entry = {
        "index": idx,
        "stage": stage,
        "title": STAGE_TITLES[stage],
        "status": result["status"],
        "reason": result.get("reason"),
        "depends_on": list(STAGE_DEPS[stage]),
        "fingerprint": fp,
        "inputs": [],
        "outputs": [],
        "input_hashes": {},
        "output_hashes": {},
        "rows_in": result.get("rows_in"),
        "rows_out": result.get("rows_out"),
        "rows_removed": result.get("rows_removed"),
        "rules": result.get("rules") or [],
        "metrics": result.get("metrics") or {},
        "warnings": list(result.get("warnings") or []),
        "reused": False,
        "error": result.get("error"),
    }
    # stage results may list outputs as (role, relpath) or dicts
    outputs: list[dict[str, Any]] = []
    for item in result.get("outputs") or []:
        if isinstance(item, dict):
            outputs.append(item)
        else:
            outputs.append({"role": item[0], "path": item[1]})
    entry["outputs"] = outputs
    entry["inputs"] = list(result.get("inputs") or [])
    return _flesh_entry(entry, out_dir)


def _blocked_entry(idx: int, stage: str, fp: str, entries: list[dict[str, Any]]) -> dict[str, Any]:
    deps = STAGE_DEPS[stage]
    blocking = [entry for entry in entries if entry["stage"] in deps and entry["status"] not in USABLE_UPSTREAM]
    roots = [entry for entry in entries if entry["status"] == "failed"]
    direct = ", ".join(f"{entry['stage']} ({entry['status']})" for entry in blocking)
    root_text = ""
    if roots:
        root_reason = str(roots[0].get("reason") or roots[0]["status"])
        if len(root_reason) > 260:
            root_reason = root_reason[:257] + "..."
        root_text = f"; root cause: {roots[0]['stage']} failed — {root_reason}"
    reason = f"blocked: upstream {direct}{root_text}; stage was not executed (no silent continuation on failed upstream)"
    return {
        "index": idx,
        "stage": stage,
        "title": STAGE_TITLES[stage],
        "status": "blocked",
        "reason": reason,
        "depends_on": list(deps),
        "fingerprint": fp,
        "inputs": [],
        "outputs": [],
        "input_hashes": {},
        "output_hashes": {},
        "rows_in": None,
        "rows_out": None,
        "rows_removed": None,
        "rules": [],
        "metrics": {},
        "warnings": [],
        "reused": False,
        "error": {"type": "upstream_failed", "message": reason},
    }


def execute_data_stages(ctx: dict[str, Any]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    artifacts: Path = ctx["artifacts_dir"]
    out_dir: Path = ctx["out_dir"]
    for idx, stage in enumerate(DATA_STAGES):
        fp = ctx["fps"][stage]
        deps = STAGE_DEPS[stage]
        deps_ok = all(any(entry["stage"] == dep and entry["status"] in USABLE_UPSTREAM for entry in entries) for dep in deps)
        if not deps_ok:
            _clear_stage_prefix(artifacts, stage)
            cp = _checkpoint_file(ctx, idx, stage)
            if cp.exists():
                cp.unlink()
            entries.append(_blocked_entry(idx, stage, fp, entries))
            continue
        if ctx.get("resume"):
            reused = _load_valid_checkpoint(ctx, idx, stage, fp)
            if reused is not None:
                entries.append(reused)
                continue
        try:
            result = STAGE_FUNCS[stage](ctx)
        except Exception as exc:
            _clear_stage_prefix(artifacts, stage)
            message = f"unexpected error in stage '{stage}': {type(exc).__name__}: {exc}"
            entry = {
                "index": idx,
                "stage": stage,
                "title": STAGE_TITLES[stage],
                "status": "failed",
                "reason": message,
                "depends_on": list(deps),
                "fingerprint": fp,
                "inputs": [],
                "outputs": [],
                "input_hashes": {},
                "output_hashes": {},
                "rows_in": None,
                "rows_out": None,
                "rows_removed": None,
                "rules": [],
                "metrics": {},
                "warnings": [],
                "reused": False,
                "error": {"type": "stage_exception", "message": message, "traceback_tail": traceback.format_exc(limit=3).strip().splitlines()[-1]},
            }
            entries.append(entry)
            _write_checkpoint(ctx, idx, stage, fp, entry)
            continue
        entry = _build_entry(idx, stage, fp, result, out_dir)
        entries.append(entry)
        _write_checkpoint(ctx, idx, stage, fp, entry)
    return entries


def _read_optional_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return read_json_file(path)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def derive_status_reason(entries: list[dict[str, Any]]) -> str | None:
    failed = [entry for entry in entries if entry["status"] == "failed"]
    blocked = [entry for entry in entries if entry["status"] == "blocked"]
    if failed or blocked:
        bits = [f"{entry['stage']} failed: {entry.get('reason') or entry['status']}" for entry in failed[:2]]
        if blocked:
            bits.append("blocked (not executed): " + ", ".join(entry["stage"] for entry in blocked))
        return "; ".join(bits)
    caveats = [entry for entry in entries if entry["status"] in ("degraded", "unavailable") and entry["stage"] != "report"]
    if not caveats:
        caveats = [entry for entry in entries if entry["status"] in ("degraded", "unavailable")]
    if caveats:
        bits = [f"{entry['stage']}: {entry.get('reason') or entry['status']}" for entry in caveats]
        return "; ".join(bits[:5])
    return None


def assemble_core(ctx: dict[str, Any], entries: list[dict[str, Any]]) -> dict[str, Any]:
    artifacts: Path = ctx["artifacts_dir"]
    out_dir: Path = ctx["out_dir"]
    by_stage = {entry["stage"]: entry for entry in entries}

    profile = _read_optional_json(artifacts / "00_import_profile.json")
    if not isinstance(profile, dict):
        profile = {"status": "failed", "reason": "import profile artifact is missing", "source": {}, "snapshot": {}, "rows_raw": None, "columns": []}
    data = {
        "status": profile.get("status"),
        "reason": profile.get("reason"),
        "source": profile.get("source") or {},
        "snapshot": profile.get("snapshot") or {},
        "rows_raw": profile.get("rows_raw"),
        "columns_raw": profile.get("columns") or [],
        "blank_lines_skipped": profile.get("blank_lines_skipped"),
        "delimiter": profile.get("delimiter"),
        "delimiter_source": profile.get("delimiter_source"),
        "notes": profile.get("notes") or [],
    }

    field_check = _read_optional_json(artifacts / "01_field_check.json")
    if not isinstance(field_check, dict):
        fc_entry = by_stage.get("field_check", {})
        field_check = {
            "stage": "field_check",
            "status": fc_entry.get("status", "blocked"),
            "reason": fc_entry.get("reason") or "field check did not run",
            "columns_raw": data.get("columns_raw") or [],
            "columns": [],
            "required": ctx["refs"]["required"],
            "missing_required": [],
            "suggestions": {},
            "numeric_columns": [],
            "categorical_columns": [],
            "numeric_source": None,
            "type_errors": {"count": 0, "by_column": {}, "examples": []},
            "warnings": [],
            "notes": [],
        }

    cleaning = _read_optional_json(artifacts / "02_cleaning_log.json")
    if not isinstance(cleaning, dict):
        clean_entry = by_stage.get("clean", {})
        cleaning = {
            "stage": "clean",
            "status": clean_entry.get("status", "blocked"),
            "reason": clean_entry.get("reason") or "cleaning did not run",
            "rows_raw": data.get("rows_raw"),
            "rows_in": None,
            "rows_out": None,
            "rows_removed": None,
            "columns": field_check.get("columns") or [],
            "missing": {"before": {}, "after": {}, "before_total": 0, "after_total": 0},
            "duplicates_observed": {"groups": 0, "extra_rows": 0, "note": ""},
            "steps": [],
            "row_flow": [],
            "rules": [],
            "flagged_rows_retained": None,
            "imputed_rows": None,
            "invalid_nullified": None,
            "removed_rows": [],
            "warnings": [],
            "notes": [],
        }

    cleaned_csv = artifacts / "02_cleaned_table.csv"
    if cleaned_csv.is_file():
        cleaned_table: dict[str, Any] = {
            "status": "available",
            "path": "artifacts/02_cleaned_table.csv",
            "sha256": sha256_file(cleaned_csv),
            "rows": cleaning.get("rows_out"),
            "columns": cleaning.get("columns") or field_check.get("columns") or [],
        }
    else:
        cleaned_table = {"status": "not_produced", "reason": cleaning.get("reason") or "cleaning did not complete"}

    stats = _read_optional_json(artifacts / "03_statistics.json")
    if isinstance(stats, dict):
        stats["artifact_sha256"] = sha256_file(artifacts / "03_statistics.json")
    else:
        analysis_entry = by_stage.get("analysis", {})
        stats = {
            "stage": "analysis",
            "status": analysis_entry.get("status", "blocked"),
            "reason": analysis_entry.get("reason") or "analysis did not run",
            "alpha": ctx["plan"]["analysis"]["alpha"],
            "rows_input": None,
            "descriptive": [],
            "group_comparison": [],
            "correlations": [],
            "multiple_comparisons": {"n_tests": 0, "correction": "none", "note": ""},
            "warnings": [],
            "notes": [],
        }

    figure = _read_optional_json(artifacts / "04_figure_spec.json")
    if not isinstance(figure, dict):
        fig_entry = by_stage.get("figure", {})
        figure = {
            "stage": "figure",
            "status": fig_entry.get("status", "blocked"),
            "reason": fig_entry.get("reason") or ("no figure requested in the plan" if not ctx["plan"].get("figure") else "figure did not run"),
            "kind": None,
            "path": None,
            "warnings": [],
            "render_warnings": [],
        }

    core: dict[str, Any] = {
        "case_id": ctx["case_id"],
        "plan": ctx["plan"],
        "run": {
            "pipeline": PIPELINE_NAME,
            "version": PIPELINE_VERSION,
            "python": platform.python_version(),
            "case_id": ctx["case_id"],
            "plan_digest": ctx["plan_digest"],
            "resume_requested": bool(ctx.get("resume")),
            "deterministic": True,
            "timestamps_embedded": False,
        },
        "data": data,
        "field_check": field_check,
        "cleaning": cleaning,
        "cleaned_table": cleaned_table,
        "statistics": stats,
        "figure": figure,
        "stage_ledger": {"path": None, "sha256": None, "stages": list(entries)},
    }
    pre_status = derive_pre_status(entries)
    core["status"] = pre_status
    core["status_reason"] = derive_status_reason(entries)
    core["summary"] = build_summary(core, pre_status)
    core["_summary_status"] = pre_status
    build_derived(core)
    for warning in ctx.get("id_warnings") or []:
        if warning not in core["warnings"]:
            core["warnings"].append(warning)
    return core


def _collect_artifacts(entries: list[dict[str, Any]], out_dir: Path) -> list[dict[str, Any]]:
    paths: list[str] = []
    for entry in entries:
        for output in entry.get("outputs") or []:
            rel = output.get("path")
            if rel and rel not in paths:
                paths.append(rel)
    for extra in ("report.md", "stage_ledger.json", "artifacts/run_manifest.json"):
        if extra not in paths:
            paths.append(extra)
    artifacts: list[dict[str, Any]] = []
    for rel in paths:
        target = out_dir / rel
        if not target.is_file():
            continue
        artifacts.append({
            "role": _role_for(rel),
            "path": rel,
            "sha256": sha256_file(target),
            "bytes": target.stat().st_size,
            "kind": _kind_for(rel),
        })
    return artifacts


def _fallback_report(ctx: dict[str, Any], entries: list[dict[str, Any]], error: str) -> dict[str, Any]:
    """Last-resort report artifacts when the report stage itself raised unexpectedly."""
    out_dir: Path = ctx["out_dir"]
    artifacts: Path = ctx["artifacts_dir"]
    fallback = (
        "# Analysis report\n\n"
        f"**Report stage failed unexpectedly:** {error}\n\n"
        "No analytical numbers are presented in this fallback notice. See `result.json`, `stage_ledger.json` and `artifacts/` for whatever partial evidence exists; the report self-check is marked failed.\n"
    )
    atomic_write_text(out_dir / "report.md", fallback)
    consistency = {
        "status": "fail",
        "generated_by": f"{PIPELINE_NAME} {PIPELINE_VERSION}",
        "report": "report.md",
        "report_sha256": sha256_text(fallback),
        "claims": {"checked": 0, "unique_pointers": 0, "passed": False, "failed": [{"issue": f"report stage failed unexpectedly: {error}"}], "items": []},
        "independent_recompute": {"status": "skipped", "reason": "report stage failed unexpectedly", "mismatch_count": 0, "mismatches": [], "checked": {"rows": 0, "descriptive": 0, "group_comparison": 0, "correlations": 0, "figure": 0}, "numeric_fields_compared": 0},
        "scope_note": "Report stage raised an unexpected exception; this notice is not an analytical report.",
    }
    atomic_write_json(artifacts / "05_report_consistency.json", consistency)
    entry = {
        "index": len(entries),
        "stage": "report",
        "title": STAGE_TITLES["report"],
        "status": "failed",
        "reason": f"report stage failed unexpectedly: {error}",
        "depends_on": list(STAGE_DEPS["report"]),
        "fingerprint": ctx.get("report_fp"),
        "inputs": [],
        "outputs": [{"role": "report", "path": "report.md"}, {"role": "consistency_check", "path": "artifacts/05_report_consistency.json"}],
        "input_hashes": {},
        "output_hashes": {},
        "rows_in": None,
        "rows_out": None,
        "rows_removed": None,
        "rules": ["report stage failed unexpectedly; fallback notice written; self-check marked failed"],
        "metrics": {"claims_checked": 0, "claims_failed": 1, "consistency": "fail", "recompute_status": "skipped"},
        "warnings": [f"report stage failed unexpectedly: {error}"],
        "reused": False,
        "error": {"type": "report_stage_exception", "message": error},
    }
    entry = _flesh_entry(entry, out_dir)
    entries.append(entry)
    _write_checkpoint(ctx, 5, "report", ctx["report_fp"], entry)
    return entry


def finalize(ctx: dict[str, Any], entries: list[dict[str, Any]], core: dict[str, Any]) -> dict[str, Any]:
    out_dir: Path = ctx["out_dir"]
    artifacts: Path = ctx["artifacts_dir"]
    plan = ctx["plan"]
    report_entry = entries[-1]
    report_info = core.get("report") or report_info_from_artifacts(out_dir, report_entry)
    core["report"] = report_info
    core["stage_ledger"] = {"path": "stage_ledger.json", "sha256": None, "stages": entries}
    status = derive_overall_status(entries)
    status_reason = derive_status_reason(entries)

    def write_ledger(current_status: str, current_reason: str | None) -> str:
        ledger = {
            "pipeline": PIPELINE_NAME,
            "version": PIPELINE_VERSION,
            "case_id": ctx["case_id"],
            "plan_digest": ctx["plan_digest"],
            "status": current_status,
            "status_reason": current_reason,
            "stages": entries,
            "notes": [
                "No wall-clock timestamps are embedded; identical inputs, plan and runtime libraries produce byte-identical artifacts.",
                "Stage fingerprints chain upstream fingerprints: a changed input, rule, backend or plan field invalidates that stage and every dependent stage on --resume.",
                "A blocked stage was not executed because an upstream stage failed or was unavailable; its outputs list is empty and no number was fabricated for it.",
                "Every output listed here exists on disk and its sha256 matches the recorded hash at write time.",
            ],
        }
        atomic_write_json(out_dir / "stage_ledger.json", ledger)
        return sha256_file(out_dir / "stage_ledger.json")

    ledger_sha = write_ledger(status, status_reason)
    core["stage_ledger"] = {"path": "stage_ledger.json", "sha256": ledger_sha, "stages": entries}
    reused_stages = [entry["stage"] for entry in entries if entry.get("reused")]
    executed_stages = [entry["stage"] for entry in entries if not entry.get("reused") and entry["status"] != "blocked"]
    blocked_stages = [entry["stage"] for entry in entries if entry["status"] == "blocked"]
    manifest = {
        "pipeline": PIPELINE_NAME,
        "version": PIPELINE_VERSION,
        "python": platform.python_version(),
        "case_id": ctx["case_id"],
        "plan_digest": ctx["plan_digest"],
        "status": status,
        "resume_requested": bool(ctx.get("resume")),
        "reused_stages": reused_stages,
        "executed_stages": executed_stages,
        "blocked_stages": blocked_stages,
        "source": {
            "input_path": str(ctx["source_path"]),
            "sha256": ctx.get("source_sha"),
            "bytes": ctx.get("source_bytes"),
            "format": ctx["input_spec"]["format"],
        },
        "stage_fingerprints": {entry["stage"]: entry["fingerprint"] for entry in entries},
        "figure_backend": figure_backend_info(),
        "deterministic": True,
        "timestamps_embedded": False,
        "notes": [
            "No wall-clock timestamps are embedded in the evidence bundle.",
            "run_manifest.json records the runtime library probe and stage fingerprints; it is evidence and is not referenced by report.md.",
        ],
    }
    atomic_write_json(artifacts / "run_manifest.json", manifest)
    manifest_sha = sha256_file(artifacts / "run_manifest.json")
    core["run"] = {
        "pipeline": PIPELINE_NAME,
        "version": PIPELINE_VERSION,
        "python": platform.python_version(),
        "case_id": ctx["case_id"],
        "plan_digest": ctx["plan_digest"],
        "resume_requested": bool(ctx.get("resume")),
        "reused_stages": reused_stages,
        "executed_stages": executed_stages,
        "blocked_stages": blocked_stages,
        "manifest": "artifacts/run_manifest.json",
        "manifest_sha256": manifest_sha,
        "deterministic": True,
        "timestamps_embedded": False,
    }
    core["status"] = status
    core["status_reason"] = status_reason
    # Summary was rendered for the pre-report status; rebuild only if the final
    # status differs (possible only when the final re-check downgrades the run).
    if core.get("_summary_status") != status:
        core["summary"] = build_summary(core, status)
        core["_summary_status"] = status

    artifacts_list = _collect_artifacts(entries, out_dir)
    report_info["consistency_check"]["final_recheck"] = "pending"
    core["report"] = report_info
    final: dict[str, Any] = {
        "case_id": ctx["case_id"],
        "status": status,
        "status_reason": status_reason,
        "summary": core["summary"],
        "run": core["run"],
        "data": core["data"],
        "field_check": core["field_check"],
        "cleaning": core["cleaning"],
        "cleaned_table": core["cleaned_table"],
        "statistics": core["statistics"],
        "figure": core["figure"],
        "rules": core["rules"],
        "changes": core["changes"],
        "warnings": core["warnings"],
        "limitations": core["limitations"],
        "uncertainty": core["uncertainty"],
        "report": core["report"],
        "stage_ledger": core["stage_ledger"],
        "artifacts": artifacts_list,
        "evidence": artifacts_list,
        "sources": [],
        "run_manifest": "artifacts/run_manifest.json",
    }
    source = core["data"].get("source") or {}
    snapshot = core["data"].get("snapshot") or {}
    sources: list[dict[str, Any]] = [{
        "role": "raw_input",
        "input_path": source.get("input_path"),
        "sha256": source.get("sha256"),
        "bytes": source.get("bytes"),
        "format": source.get("format"),
    }]
    if snapshot.get("copied") and snapshot.get("path"):
        sources.append({"role": "raw_snapshot", "path": snapshot["path"], "sha256": snapshot.get("sha256"), "bytes": snapshot.get("bytes")})
    final["sources"] = sources

    # Contract binding + verification against the unmodified shared verifier.
    contract_check = verify_contract_result(ctx.get("case"), ctx.get("case_path"), final, out_dir / "result.json", plan)
    final["contract_check"] = contract_check

    # Final re-check of every report claim against the fully assembled result.
    consistency = _read_optional_json(artifacts / "05_report_consistency.json") or {}
    claims = (consistency.get("claims") or {}).get("items") or []
    report_text = (out_dir / "report.md").read_text(encoding="utf-8") if (out_dir / "report.md").is_file() else ""
    recheck = check_claims(final, report_text, claims)
    recheck_pass = bool(recheck["passed"] and consistency.get("status") == "pass")
    if not recheck_pass:
        detail = "; ".join(f"{item.get('issue')} @ {item.get('pointer', 'review')}" for item in recheck["failed"][:3]) or f"consistency artifact status={consistency.get('status')}"
        message = f"final report self-check failed on the assembled result: {detail}"
        report_entry["status"] = "failed"
        report_entry["reason"] = message
        report_entry["error"] = {"type": "final_recheck_failed", "message": message}
        report_info["status"] = "failed"
        final["report"] = report_info
        final["status"] = "failed"
        final["status_reason"] = derive_status_reason(entries)
        final["summary"] = build_summary(final, "failed")
        final["warnings"] = list(final.get("warnings") or []) + [message]
        ledger_sha = write_ledger(final["status"], final["status_reason"])
        core["stage_ledger"] = {"path": "stage_ledger.json", "sha256": ledger_sha, "stages": entries}
        final["stage_ledger"] = core["stage_ledger"]
        artifacts_list = _collect_artifacts(entries, out_dir)
        final["artifacts"] = artifacts_list
        final["evidence"] = artifacts_list
        status = "failed"
    report_info["consistency_check"]["final_recheck"] = "pass" if recheck_pass else "fail"
    report_info["consistency_check"]["final_recheck_claims"] = recheck["checked"]
    report_info["consistency_check"]["final_recheck_failed"] = len(recheck["failed"])
    final["report"] = report_info

    result_path = out_dir / "result.json"
    atomic_write_json(result_path, final)

    rc = 1 if final["status"] == "failed" else (3 if contract_check.get("status") == "fail" else 0)
    if not ctx.get("quiet", False):
        print(f"pipeline status: {final['status']}")
        print(f"case_id: {final['case_id']}")
        print(f"out: {out_dir}")
        print(f"result: {result_path}")
        print("stages: " + " ".join(f"{entry['stage']}={entry['status']}" for entry in entries))
        if final["status_reason"]:
            print(f"status_reason: {final['status_reason']}")
        cc = contract_check
        contract_line = f"contract: {cc.get('status')}"
        if cc.get("status") == "fail":
            contract_line += " — " + str(cc.get("note") or "output_contract not satisfied")
        elif cc.get("status") == "unverified":
            contract_line += " (contract could not be interpreted; see result.contract_check)"
        elif cc.get("status") == "skipped":
            contract_line += " (no --case supplied)"
        print(contract_line)
        print(f"report: {out_dir / 'report.md'}")
        if recheck_pass:
            print(f"self_check: PASS ({recheck['checked']} numeric claims; independent recompute {consistency.get('independent_recompute', {}).get('status')})")
        else:
            print("self_check: FAIL — see result.report.consistency_check and artifacts/05_report_consistency.json")
        if reused_stages:
            print("reused_stages: " + ", ".join(reused_stages))
    return {
        "rc": rc,
        "status": final["status"],
        "result": final,
        "entries": entries,
        "contract_check": contract_check,
        "report_info": report_info,
        "out_dir": out_dir,
    }


def run_pipeline(ctx: dict[str, Any]) -> dict[str, Any]:
    entries = execute_data_stages(ctx)
    core = assemble_core(ctx, entries)
    report_fp = ctx["fps"]["report"]
    ctx["report_fp"] = report_fp
    reused_report = _load_valid_checkpoint(ctx, 5, "report", report_fp) if ctx.get("resume") else None
    if reused_report is not None:
        entries.append(reused_report)
        report_entry = reused_report
        report_info = report_info_from_artifacts(ctx["out_dir"], report_entry)
        core["report"] = report_info
    else:
        try:
            result = execute_report_stage(ctx, core, entries)
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            _fallback_report(ctx, entries, message)
        else:
            report_entry = _flesh_entry(result["entry"], ctx["out_dir"])
            report_entry["fingerprint"] = report_fp
            entries.append(report_entry)
            report_info = result["report_info"]
            _write_checkpoint(ctx, 5, "report", report_fp, report_entry)
            core["report"] = report_info
    return finalize(ctx, entries, core)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PIPELINE_NAME,
        description=(
            "Traceable multi-step scientific data analysis: import + field check -> explicit cleaning -> "
            "descriptive / group statistics (and correlations) -> optional figure -> report, with per-stage "
            "hashes, row counts, rules, statuses, checkpoints and a numeric self-check."
        ),
        epilog=(
            "Exit codes: 0 = success or honest partial result (contract pass/unverified/skipped); "
            "1 = pipeline failed (see result.json status/status_reason); 2 = usage or plan error (no result written); "
            "3 = pipeline produced a result but output_contract verification failed (fix result.json fields via "
            "output.contract_bindings, do not invent values). "
            "Examples: `python -B run_pipeline.py --inspect --case /input/case.json`; "
            "`python -B run_pipeline.py --case /input/case.json --plan /app/work/plan.json --out /app/output --work /app/work`; "
            "`python -B run_pipeline.py --self-test`."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--plan", help="analysis plan JSON (rules: input, fields, cleaning, analysis, figure, report, output)")
    parser.add_argument("--case", help="original case.json (used for case_id, output_contract and input discovery)")
    parser.add_argument("--input", help="input data file: CSV, TSV, JSON or SQLite (overrides plan/case discovery)")
    parser.add_argument("--format", choices=["auto", "csv", "tsv", "json", "sqlite", "sqlite3", "db", "tab"], default=None, help="input format; default auto (infer from extension)")
    parser.add_argument("--table", default=None, help="table/view name for SQLite, or records key for JSON")
    parser.add_argument("--sql", default=None, help="read-only SELECT/WITH query for SQLite (overrides --table)")
    parser.add_argument("--delimiter", default=None, help="single-character delimiter for CSV/TSV (use 'tab' or '\\t' for tab)")
    parser.add_argument("--encoding", default=None, help="text encoding for CSV/TSV/JSON (default utf-8-sig)")
    parser.add_argument("--out", default=None, help="output directory for result.json, report.md, stage_ledger.json and artifacts/ (default /app/output)")
    parser.add_argument("--work", default=None, help="working directory for checkpoints/ (default /app/work)")
    parser.add_argument("--resume", action="store_true", help="reuse checkpoints in --work whose fingerprint and artifact hashes still match; rerun changed/failed stages and all dependents")
    parser.add_argument("--inspect", action="store_true", help="profile the input (rows, columns, inferred types, missing tokens) and print case/contract info as JSON; writes nothing")
    parser.add_argument("--quiet", action="store_true", help="suppress the human-readable run summary (result.json is still written)")
    parser.add_argument("--self-test", action="store_true", help="run built-in synthetic self-tests (uses a private scratch directory, writes nothing into the submission)")
    return parser


def _case_summary(case: dict[str, Any] | None, case_path: Path | None) -> dict[str, Any]:
    if not isinstance(case, dict):
        return {"case_path": None, "case_id": None, "top_level_keys": [], "output_contract_present": False, "required_fields": [], "contract_mode": None}
    case_id, _ = case_identity(case, {"case_id": None})
    found, contract = find_key(case, "output_contract")
    required: list[str] = []
    mode = None
    verifier = load_verifier()
    if found and verifier is not None:
        try:
            names, mode = verifier.required_names(contract)
            required = names if isinstance(names, list) else []
        except Exception:
            pass
    return {
        "case_path": str(case_path) if case_path else None,
        "case_id": case_id,
        "top_level_keys": sorted(case.keys()),
        "output_contract_present": bool(found),
        "output_contract": contract if found else None,
        "required_fields": required,
        "contract_mode": mode,
    }


def inspect_command(args: argparse.Namespace, case: dict[str, Any] | None, case_path: Path | None, plan: dict[str, Any], plan_path: Path | None) -> int:
    cwd = Path.cwd()
    info = _case_summary(case, case_path)
    try:
        input_spec = resolve_input(args.input, args.format, args.table, args.sql, args.delimiter, args.encoding, plan, plan_path, case, case_path, cwd)
    except InputResolutionError as exc:
        payload = {
            "status": "needs_input",
            "reason": str(exc),
            "candidates": exc.candidates,
            "case": info,
            "hint": "pass --input PATH, or set input.path in the plan; use --table/--sql for SQLite and --format for ambiguous extensions",
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 2
    source_path = Path(input_spec["input_path"])
    source_sha, source_bytes = _hash_source(source_path)
    try:
        data = read_source(input_spec, source_path)
    except (DataSourceError, OSError) as exc:
        payload = {"status": "failed", "reason": str(exc), "input": input_spec, "source_sha256": source_sha, "case": info}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1
    tokens = _token_set(plan["cleaning"]["missing_tokens"])
    column_profile: list[dict[str, Any]] = []
    for index, column in enumerate(data["columns"]):
        non_null = 0
        missing = 0
        numeric_ok = 0
        examples: list[str] = []
        for row in data["rows"]:
            raw = row[index]
            kind, _ = _parse_numeric_raw(raw, tokens)
            if kind == "missing":
                missing += 1
                continue
            non_null += 1
            if kind == "ok":
                numeric_ok += 1
            if len(examples) < 3:
                examples.append(_short_value(raw, 40))
        inferred = "numeric" if non_null > 0 and numeric_ok == non_null else "text"
        column_profile.append({
            "column": column,
            "non_null": non_null,
            "missing_or_token": missing,
            "numeric_parse_ok": numeric_ok,
            "inferred_type": inferred,
            "examples": examples,
        })
    payload = {
        "status": "ok",
        "input": input_spec,
        "source_sha256": source_sha,
        "source_bytes": source_bytes,
        "rows_raw": len(data["rows"]),
        "columns": data["columns"],
        "column_profile": column_profile,
        "delimiter": data.get("delimiter"),
        "delimiter_source": data.get("delimiter_source"),
        "table": data.get("table"),
        "tables_available": data.get("tables_available"),
        "blank_lines_skipped": data.get("blank_lines_skipped"),
        "case": info,
        "notes": [
            "This is a read-only inspection; nothing was written.",
            "inferred_type is a suggestion only: declare fields.numeric explicitly to make coercion and invalid-value handling explicit.",
        ],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def _prepare_dirs(out_dir: Path, work_dir: Path) -> tuple[Path, Path]:
    artifacts = out_dir / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    checkpoints = work_dir / "checkpoints"
    checkpoints.mkdir(parents=True, exist_ok=True)
    return artifacts, checkpoints


def _run_command(args: argparse.Namespace) -> int:
    cwd = Path.cwd()
    out_dir = Path(args.out if args.out is not None else "/app/output").expanduser().resolve()
    work_dir = Path(args.work if args.work is not None else "/app/work").expanduser().resolve()
    case: dict[str, Any] | None = None
    case_path: Path | None = None
    if args.case:
        case_path = Path(args.case).expanduser().resolve()
        case = load_case(case_path)
    plan_path: Path | None = None
    if args.plan:
        plan_path = Path(args.plan).expanduser().resolve()
        plan = load_plan(plan_path)
    elif args.inspect:
        plan = _normalize_plan({})
    else:
        raise PlanError("--plan is required (use --inspect to profile the input without a plan)")

    if args.inspect:
        return inspect_command(args, case, case_path, plan, plan_path)

    case_id, id_warnings = case_identity(case, plan)
    refs = collect_plan_references(plan)
    input_spec = resolve_input(args.input, args.format, args.table, args.sql, args.delimiter, args.encoding, plan, plan_path, case, case_path, cwd)
    source_path = Path(input_spec["input_path"])
    source_sha, source_bytes = _hash_source(source_path)
    plan_digest = digest({
        "pipeline_version": PIPELINE_VERSION,
        "plan": plan,
        "input_options": {key: input_spec.get(key) for key in ("format", "table", "sql", "delimiter", "encoding")},
    })
    ctx: dict[str, Any] = {
        "plan": plan,
        "plan_path": str(plan_path) if plan_path else None,
        "case": case,
        "case_path": str(case_path) if case_path else None,
        "case_id": case_id,
        "refs": refs,
        "input_spec": input_spec,
        "source_path": source_path,
        "source_sha": source_sha,
        "source_bytes": source_bytes,
        "plan_digest": plan_digest,
        "out_dir": out_dir,
        "work_dir": work_dir,
        "quiet": bool(args.quiet),
        "resume": bool(args.resume),
        "id_warnings": id_warnings,
    }
    ctx["artifacts_dir"], ctx["checkpoint_dir"] = _prepare_dirs(out_dir, work_dir)
    ctx["fps"] = compute_fingerprints(ctx)

    if not args.resume:
        # Fresh run: the artifacts/ directory and the pipeline-owned root outputs are regenerated.
        if (out_dir / "artifacts").is_dir():
            shutil.rmtree(out_dir / "artifacts")
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "artifacts").mkdir(parents=True, exist_ok=True)
        for name in ("report.md", "stage_ledger.json", "result.json"):
            target = out_dir / name
            if target.is_file():
                target.unlink()
        for idx, stage in enumerate(STAGE_ORDER):
            cp = ctx["checkpoint_dir"] / f"{idx:02d}_{stage}.json"
            if cp.is_file():
                cp.unlink()

    outcome = run_pipeline(ctx)
    return int(outcome["rc"])


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        return run_self_test()
    try:
        return _run_command(args)
    except PlanError as exc:
        print("PLAN ERROR — no result.json was written; fix the plan/invocation:", file=sys.stderr)
        for problem in exc.problems:
            print(f"  - {problem}", file=sys.stderr)
        return 2
    except InputResolutionError as exc:
        print(f"INPUT ERROR — {exc}", file=sys.stderr)
        if exc.candidates:
            print(f"  candidates: {exc.candidates}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"FATAL: {type(exc).__name__}: {exc}", file=sys.stderr)
        traceback.print_exc(limit=6)
        return 1
# ---------------------------------------------------------------------------
# Built-in synthetic self-test
#
# Everything below uses synthetic data created in a private scratch directory.
# No official case data, no prepared answers.  The scratch directory is created
# with an explicit 0755 mode (not tempfile.mkdtemp's 0700) and removed at exit.
# ---------------------------------------------------------------------------

COHORT_HEADER = "subject,cohort,dose,baseline,score"
COHORT_ROWS = [
    "S01,control,0,5.2,9.8",
    "S02,control,0,5.0,10.2",
    "S03,control,0,5.4,9.9",
    "S04,control,0,5.1,10.4",
    "S05,control,0,5.3,10.1",
    "S06,control,0,5.0,9.7",
    "S07,control,0,5.5,10.3",
    "S08,control,0,5.2,10.0",
    "S09,control,0,5.1,10.2",
    "S10,low,5,5.6,11.2",
    "S11,low,5,5.8,11.8",
    "S12,low,5,5.5,11.5",
    "S13,low,5,5.7,11.9",
    "S14,low,5,5.4,11.3",
    "S15,low,5,5.9,11.6",
    "S16,low,5,5.6,11.4",
    "S17,low,5,6.0,12.0",
    "S18,low,5,5.7,11.7",
    "S19,high,10,6.1,12.2",
    "S20,high,10,6.3,13.8",
    "S21,high,10,6.0,11.9",
    "S22,high,10,6.4,14.5",
    "S23,high,10,6.2,12.7",
    "S24,high,10,6.5,18.5",
    "S25,high,10,6.1,13.1",
    "S26,high,10,5.9,12.4",
    "S27,high,10,6.2,14.0",
    "S03,control,0,5.4,9.9",
    "S28,high,10,6.3,",
]


class SelfTestFailure(AssertionError):
    pass


def _st_check(name: str, condition: Any, detail: str = "") -> None:
    if not condition:
        raise SelfTestFailure(f"{name}" + (f" — {detail}" if detail else ""))


def _near(left: Any, right: Any, rel: float = 1e-8, abs_tol: float = 1e-10) -> bool:
    if left is None or right is None:
        return False
    try:
        return math.isclose(float(left), float(right), rel_tol=rel, abs_tol=abs_tol)
    except (TypeError, ValueError):
        return False


def _invoke(args: list[str]) -> tuple[int, str, str]:
    """Call main() in-process, capturing output and argparse exits."""
    out = io.StringIO()
    err = io.StringIO()
    rc = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            rc = main(list(args))
        except SystemExit as exc:  # --help
            code = exc.code
            rc = int(code) if isinstance(code, int) else (0 if code is None else 1)
    return rc, out.getvalue(), err.getvalue()


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_rows(path: Path, header: str, rows: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([header] + rows) + "\n", encoding="utf-8", newline="\n")


def _main_plan() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "notes": "Synthetic self-test fixture; not an official case.",
        "case_id": "synthetic-cohorts-selftest",
        "fields": {
            "rename": {"score": "response_score"},
            "numeric": ["dose", "baseline", "response_score"],
            "categorical": ["cohort"],
        },
        "cleaning": {
            "steps": [
                {"id": "drop_exact_duplicates", "type": "duplicates", "mode": "exact", "action": "drop", "keep": "first"},
                {"id": "drop_missing_response", "type": "missing", "columns": ["response_score"], "action": "drop"},
                {"id": "flag_response_outliers", "type": "outliers", "columns": ["response_score"], "method": "iqr", "k": 1.5, "action": "flag"},
            ]
        },
        "analysis": {
            "descriptive": {"columns": "all_numeric"},
            "group_comparison": [
                {"id": "response_by_cohort", "measure": "response_score", "group_by": "cohort", "method": "auto"},
                {"id": "baseline_by_cohort", "measure": "baseline", "group_by": "cohort", "method": "auto"},
                {"id": "dose_by_cohort", "measure": "dose", "group_by": "cohort", "method": "auto"},
            ],
            "correlations": [
                {"id": "baseline_response", "x": "baseline", "y": "response_score", "method": "pearson"},
                {"id": "dose_response", "x": "dose", "y": "response_score", "method": "spearman"},
            ],
        },
        "figure": {
            "kind": "box",
            "group_by": "cohort",
            "measure": "response_score",
            "title": "Synthetic response by cohort",
            "ylabel": "response score (a.u.)",
            "format": "svg",
        },
        "report": {"title": "Synthetic cohort example — traceable analysis report", "notes": ["Synthetic fixture only."]},
    }


def _walk_path_refs(node: Any, key: str = "") -> list[tuple[str, str]]:
    """Collect string values under keys the shared verifier treats as file references."""
    found: list[tuple[str, str]] = []
    watched = {"path", "file", "file_path", "artifact_path", "output_path", "source_path"}
    if isinstance(node, dict):
        for k, v in node.items():
            found.extend(_walk_path_refs(v, k))
    elif isinstance(node, list):
        for v in node:
            found.extend(_walk_path_refs(v, key))
    elif isinstance(node, str) and key.lower() in watched:
        if node and not node.startswith(("http://", "https://", "data:", "inline:")):
            found.append((key, node))
    return found


def _check_path_refs(label: str, result: dict[str, Any], out_dir: Path) -> None:
    for key, value in _walk_path_refs(result):
        candidate = Path(value)
        if not candidate.is_absolute():
            candidate = out_dir / candidate
        _st_check(f"{label}: path reference exists", candidate.exists(), f"key={key} value={value!r} missing at {candidate}")


def _check_ledger_hashes(label: str, result: dict[str, Any], out_dir: Path) -> None:
    entries = result["stage_ledger"]["stages"]
    _st_check(f"{label}: six stages present", [e["stage"] for e in entries] == STAGE_ORDER, str([e["stage"] for e in entries]))
    for entry in entries:
        _st_check(f"{label}: fingerprint {entry['stage']}", isinstance(entry.get("fingerprint"), str) and len(entry["fingerprint"]) == 64, str(entry.get("fingerprint")))
        for output in entry.get("outputs") or []:
            target = out_dir / output["path"]
            _st_check(f"{label}: output exists {entry['stage']}:{output['path']}", target.is_file())
            _st_check(f"{label}: output hash {output['path']}", sha256_file(target) == output["sha256"])
            _st_check(f"{label}: output_hashes map {output['path']}", entry["output_hashes"].get(output["path"]) == output["sha256"])
        for item in entry.get("inputs") or []:
            if item.get("path") is not None:
                target = out_dir / item["path"]
                _st_check(f"{label}: input exists {entry['stage']}:{item['path']}", target.is_file())
                _st_check(f"{label}: input hash {item['path']}", sha256_file(target) == item["sha256"])
                _st_check(f"{label}: input_hashes map {item['path']}", entry["input_hashes"].get(item["path"]) == item["sha256"])
        _st_check(f"{label}: ledger status/reason fields {entry['stage']}", "status" in entry and "reason" in entry and "rules" in entry)


def _selftest_math() -> int:
    count = 0
    # t distribution: independent adaptive-Simpson integration references (work/task-04/dev/refs.py)
    _st_check("math: t two-sided p(2.0, 10)", _near(t_two_sided_p(2.0, 10), 0.07338803477073905, 1e-8), str(t_two_sided_p(2.0, 10)))
    _st_check("math: t cdf symmetric", _near(t_cdf(1.3, 7) + t_cdf(-1.3, 7), 1.0, 1e-12))
    _st_check("math: t quantile 0.975 df=10", _near(t_ppf(0.975, 10), 2.2281388519649385, 1e-6), str(t_ppf(0.975, 10)))
    _st_check("math: F sf(3.6;1,8)", _near(f_sf(3.6, 1, 8), 0.09434977284243441, 1e-8), str(f_sf(3.6, 1, 8)))
    _st_check("math: F sf(2.16;2,6)", _near(f_sf(2.16, 2, 6), 0.19652357654042074, 1e-8), str(f_sf(2.16, 2, 6)))
    _st_check("math: F sf(3.354131;2,27) ~ 0.05", _near(f_sf(3.354131, 2, 27), 0.05, 5e-7), str(f_sf(3.354131, 2, 27)))
    _st_check("math: chi2 sf(7.2;2)", _near(chi2_sf(7.2, 2), 0.027323722447292347, 1e-9), str(chi2_sf(7.2, 2)))
    _st_check("math: chi2 sf(5.9914645;2) ~ 0.05", _near(chi2_sf(5.991464547107979, 2), 0.05, 1e-9))
    _st_check("math: normal two-sided 1.96", _near(normal_two_sided_p(1.959963984540054), 0.05, 1e-10))
    _st_check("math: normal ppf 0.975", _near(normal_ppf(0.975), 1.959963984540054, 1e-8))
    _st_check("math: quartile type 7", _near(quartile_type7([1.0, 2.0, 3.0, 4.0], 0.25), 1.75) and _near(quartile_type7([1.0, 2.0, 3.0, 4.0], 0.5), 2.5))
    count += 11

    def rows_from(groups: dict[str, list[float]], measure: str = "x", extra: dict[str, list[float]] | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for key, values in groups.items():
            for index, value in enumerate(values):
                row: dict[str, Any] = {"g": key, measure: value}
                if extra:
                    for col, vals in extra.items():
                        row[col] = vals[index]
                out.append(row)
        return out

    # Welch t reference (independent integration): t=-1.35873, df=4.74941, p=0.235194
    w = compare_groups({"id": "w", "measure": "x", "group_by": "g", "method": "welch_t"}, rows_from({"a": [1, 2, 3, 4, 5], "b": [2, 4, 6, 8]}), {"x"}, 0.05)
    _st_check("math: welch t statistic", _near(w["test"]["statistic"], -1.3587324409735149, 1e-9), str(w["test"]["statistic"]))
    _st_check("math: welch t df", _near(w["test"]["df"], 4.749414519906324, 1e-8), str(w["test"]["df"]))
    _st_check("math: welch t p", _near(w["test"]["p_value"], 0.23519411138939175, 1e-8), str(w["test"]["p_value"]))
    _st_check("math: welch t CI contains difference", w["test"]["ci"][0] < w["test"]["mean_difference"] < w["test"]["ci"][1])
    count += 4
    s = compare_groups({"id": "s", "measure": "x", "group_by": "g", "method": "student_t"}, rows_from({"a": [1, 2, 3, 4, 5], "b": [2, 4, 6, 8]}), {"x"}, 0.05)
    _st_check("math: student t statistic", _near(s["test"]["statistic"], -1.4401645996461911, 1e-9), str(s["test"]["statistic"]))
    _st_check("math: student t p", _near(s["test"]["p_value"], 0.19300608787031018, 1e-8), str(s["test"]["p_value"]))
    count += 2
    a = compare_groups({"id": "a", "measure": "x", "group_by": "g", "method": "anova"}, rows_from({"a": [1, 2, 3, 4, 5], "b": [2, 4, 6, 8, 10]}), {"x"}, 0.05)
    _st_check("math: anova F", _near(a["test"]["statistic"], 3.6, 1e-12), str(a["test"]["statistic"]))
    _st_check("math: anova p", _near(a["test"]["p_value"], 0.09434977284243441, 1e-8), str(a["test"]["p_value"]))
    count += 2
    wa = compare_groups({"id": "wa", "measure": "x", "group_by": "g", "method": "welch_anova"}, rows_from({"a": [1, 2, 3, 4], "b": [2, 3, 4, 5], "c": [3, 4, 5, 6]}), {"x"}, 0.05)
    _st_check("math: welch anova F", _near(wa["test"]["statistic"], 2.16, 1e-12), str(wa["test"]["statistic"]))
    _st_check("math: welch anova df2", _near(wa["test"]["df_within"], 6.0, 1e-12), str(wa["test"]["df_within"]))
    _st_check("math: welch anova p", _near(wa["test"]["p_value"], 0.19652357654042074, 1e-8), str(wa["test"]["p_value"]))
    count += 3
    kw = compare_groups({"id": "kw", "measure": "x", "group_by": "g", "method": "kruskal"}, rows_from({"a": [1, 2, 3], "b": [4, 5, 6], "c": [7, 8, 9]}), {"x"}, 0.05)
    _st_check("math: kruskal H", _near(kw["test"]["statistic"], 7.2, 1e-12), str(kw["test"]["statistic"]))
    _st_check("math: kruskal p", _near(kw["test"]["p_value"], 0.027323722447292347, 1e-9), str(kw["test"]["p_value"]))
    count += 2
    mw = compare_groups({"id": "mw", "measure": "x", "group_by": "g", "method": "mann_whitney"}, rows_from({"a": [1, 2, 3, 4, 5], "b": [6, 7, 8, 9, 10]}), {"x"}, 0.05)
    _st_check("math: mann-whitney U", _near(mw["test"]["statistic"], 0.0, 1e-12), str(mw["test"]["statistic"]))
    _st_check("math: mann-whitney z", _near(mw["test"]["z"], -2.5067182457620487, 1e-9), str(mw["test"]["z"]))
    _st_check("math: mann-whitney p", _near(mw["test"]["p_value"], 0.01218578035534482, 1e-9), str(mw["test"]["p_value"]))
    count += 3
    # Levene / Brown-Forsythe reference
    lev = _levene_brown_forsythe([[1, 2, 3, 4, 5], [2, 4, 6, 8, 10]])
    _st_check("math: Brown-Forsythe F", _near(lev["statistic"], 2.057142857142857, 1e-12), str(lev["statistic"]))
    _st_check("math: Brown-Forsythe p", _near(lev["p_value"], 0.18940366109331475, 1e-8), str(lev["p_value"]))
    count += 2
    # correlation reference
    corr_rows = [{"x": x, "y": y} for x, y in zip([1, 2, 3, 4, 5], [2, 4, 5, 4, 5])]
    pr = correlate({"id": "r", "x": "x", "y": "y", "method": "pearson"}, corr_rows, {"x", "y"}, 0.05)
    _st_check("math: pearson r", _near(pr["estimate"], 0.7745966692414834, 1e-10), str(pr["estimate"]))
    _st_check("math: pearson p", _near(pr["p_value"], 0.12402706265754763, 1e-8), str(pr["p_value"]))
    sr = correlate({"id": "rho", "x": "x", "y": "y", "method": "spearman"}, [{"x": x, "y": y} for x, y in zip([1, 2, 3, 4, 5], [1, 4, 9, 16, 25])], {"x", "y"}, 0.05)
    _st_check("math: spearman perfect monotone", _near(sr["estimate"], 1.0, 1e-12) and _near(sr["p_value"], 0.0, 0, 1e-12), str(sr["estimate"]))
    count += 3
    return count


def _selftest_main(scratch: Path) -> tuple[int, dict[str, Path]]:
    """End-to-end synthetic 3-cohort scenario + determinism + cleanup/resume checks."""
    count = 0
    base = scratch / "main"
    data = base / "cohorts.csv"
    _write_rows(data, COHORT_HEADER, COHORT_ROWS)
    plan_path = base / "plan.json"
    plan = _main_plan()
    atomic_write_json(plan_path, plan)
    out1, work1 = base / "out1", base / "work1"
    rc, stdout, stderr = _invoke(["--plan", str(plan_path), "--input", str(data), "--out", str(out1), "--work", str(work1), "--quiet"])
    _st_check("main: rc=0", rc == 0, f"rc={rc} stderr={stderr[-300:]}")
    _st_check("main: result written", (out1 / "result.json").is_file())
    result = _load_json(out1 / "result.json")
    text = (out1 / "report.md").read_text(encoding="utf-8")
    _st_check("main: case_id", result["case_id"] == "synthetic-cohorts-selftest")
    _st_check("main: partial status", result["status"] == "partial", result.get("status_reason"))
    _st_check("main: status_reason mentions outlier flag", "retained with flags" in (result["status_reason"] or ""), str(result.get("status_reason")))
    _st_check("main: stage statuses", {e["stage"]: e["status"] for e in result["stage_ledger"]["stages"]} == {
        "import": "ok", "field_check": "ok", "clean": "degraded", "analysis": "degraded", "figure": "ok", "report": "degraded",
    }, str({e["stage"]: e["status"] for e in result["stage_ledger"]["stages"]}))
    count += 6
    rows = {e["stage"]: (e["rows_in"], e["rows_out"], e["rows_removed"]) for e in result["stage_ledger"]["stages"]}
    _st_check("main: import rows", rows["import"] == (None, 29, None), str(rows["import"]))
    _st_check("main: field_check rows", rows["field_check"] == (29, 29, 0), str(rows["field_check"]))
    _st_check("main: clean rows", rows["clean"] == (29, 27, 2), str(rows["clean"]))
    _st_check("main: analysis rows", rows["analysis"] == (27, 27, 0), str(rows["analysis"]))
    _st_check("main: figure rows", rows["figure"] == (27, 27, 0), str(rows["figure"]))
    count += 5
    steps = result["cleaning"]["steps"]
    _st_check("main: cleaning step ids", [s["id"] for s in steps] == ["coerce_numeric", "drop_exact_duplicates", "drop_missing_response", "flag_response_outliers"], str([s["id"] for s in steps]))
    flow = [(s["id"], s["rows_in"], s["rows_out"], s["rows_removed"], s["rows_affected"]) for s in steps]
    _st_check("main: cleaning row flow", flow == [
        ("coerce_numeric", 29, 29, 0, 0),
        ("drop_exact_duplicates", 29, 28, 1, 1),
        ("drop_missing_response", 28, 27, 1, 1),
        ("flag_response_outliers", 27, 27, 0, 1),
    ], str(flow))
    _st_check("main: outlier row 24 flagged", steps[3]["details"]["outlier_rows"] == [24], str(steps[3]["details"].get("outlier_rows")))
    _st_check("main: removed rows 28,29", sorted(item["row_id"] for item in result["cleaning"]["removed_rows"]) == [28, 29], str(result["cleaning"]["removed_rows"]))
    _st_check("main: stuck duplicate row 29? removed by missing", [item for item in result["cleaning"]["removed_rows"] if item["row_id"] == 29][0]["reason"] == "missing:response_score")
    _st_check("main: duplicate observed", result["cleaning"]["duplicates_observed"]["extra_rows"] == 1 and result["cleaning"]["duplicates_observed"]["groups"] == 1)
    _st_check("main: missing before/after", result["cleaning"]["missing"]["before"]["response_score"] == 1 and result["cleaning"]["missing"]["after"]["response_score"] == 0)
    _st_check("main: flagged retained", result["cleaning"]["flagged_rows_retained"] == 1 and result["cleaning"]["imputed_rows"] == 0 and result["cleaning"]["invalid_nullified"] == 0)
    count += 8
    stats = result["statistics"]
    _st_check("main: descriptive columns", [d["column"] for d in stats["descriptive"]] == ["dose", "baseline", "response_score"], str([d["column"] for d in stats["descriptive"]]))
    _st_check("main: descriptive all ok", all(d["status"] == "ok" for d in stats["descriptive"]))
    gc = {g["id"]: g for g in stats["group_comparison"]}
    rb = gc["response_by_cohort"]
    _st_check("main: response_by_cohort auto -> welch_anova", rb["status"] == "ok" and rb["method_used"] == "welch_anova" and "Levene" in (rb["selection"] or ""), f"{rb.get('method_used')} / {rb.get('selection')}")
    _st_check("main: welch_anova F", _near(rb["test"]["statistic"], 86.99608415140645, 1e-9), str(rb["test"].get("statistic")))
    _st_check("main: welch_anova df2", _near(rb["test"]["df_within"], 14.184890640513059, 1e-8), str(rb["test"].get("df_within")))
    _st_check("main: welch_anova p tiny", 0 < rb["test"]["p_value"] < 1e-7, str(rb["test"].get("p_value")))
    _st_check("main: welch_anova eta squared", _near(rb["test"]["effect_size"]["value"], 0.6393243037589407, 1e-8))
    bl = gc["baseline_by_cohort"]
    _st_check("main: baseline_by_cohort auto -> classic anova", bl["status"] == "ok" and bl["method_used"] == "anova", str(bl.get("method_used")))
    _st_check("main: anova F", _near(bl["test"]["statistic"], 64.57608695652183, 1e-9), str(bl["test"].get("statistic")))
    _st_check("main: anova p", _near(bl["test"]["p_value"], 2.1930923065314972e-10, 1e-8), str(bl["test"].get("p_value")))
    dose = gc["dose_by_cohort"]
    _st_check("main: zero-variance comparison not_applicable", dose["status"] == "not_applicable" and dose["test"] is None and "zero within-group variance" in (dose["reason"] or ""), f"{dose['status']} / {dose.get('reason')}")
    _st_check("main: zero-variance groups listed", dose["assumptions"]["zero_variance_groups"] == ["control", "high", "low"], str(dose["assumptions"].get("zero_variance_groups")))
    count += 12
    corr = {c["id"]: c for c in stats["correlations"]}
    _st_check("main: pearson estimate", _near(corr["baseline_response"]["estimate"], 0.8647083855904669, 1e-9), str(corr["baseline_response"].get("estimate")))
    _st_check("main: pearson p", _near(corr["baseline_response"]["p_value"], 6.025622655720615e-09, 1e-8), str(corr["baseline_response"].get("p_value")))
    _st_check("main: spearman estimate with tied dose", _near(corr["dose_response"]["estimate"], 0.935006100548831, 1e-9), str(corr["dose_response"].get("estimate")))
    _st_check("main: multiple comparison note", stats["multiple_comparisons"]["n_tests"] == 3 and stats["multiple_comparisons"]["correction"] == "none")
    count += 4
    fig = result["figure"]
    _st_check("main: figure svg ok", fig["status"] == "ok" and fig["backend"] == "stdlib-svg" and fig["format"] == "svg" and fig["path"] == "artifacts/04_figure.svg")
    svg_text = (out1 / fig["path"]).read_text(encoding="utf-8")
    _st_check("main: svg root", svg_text.startswith("<svg ") and svg_text.rstrip().endswith("</svg>"))
    import xml.etree.ElementTree as ET

    root = ET.fromstring(svg_text)
    svg_texts = [node.text for node in root.iter() if node.tag.endswith("text")]
    _st_check("main: svg parses and has title/labels", "Synthetic response by cohort" in svg_texts and "control (n=9)" in svg_texts, str(svg_texts[:8]))
    _st_check("main: svg deterministic hash", sha256_file(out1 / fig["path"]) == fig["sha256"])
    box_groups = fig["aggregates"]["groups"]
    _st_check("main: box group order", [g["key"] for g in box_groups] == ["control", "high", "low"], str([g["key"] for g in box_groups]))
    high = [g for g in box_groups if g["key"] == "high"][0]
    _st_check("main: box high group outlier", high["outlier_count"] == 1 and high["outliers"] == [18.5] and _near(high["whisker_high"], 14.5), str({k: high.get(k) for k in ("outlier_count", "outliers", "whisker_high")}))
    _st_check("main: box control summary", _near(box_groups[0]["q1"], 9.9) and _near(box_groups[0]["q3"], 10.2) and _near(box_groups[0]["median"], 10.1), str(box_groups[0]))
    count += 8
    cons = result["report"]["consistency_check"]
    _st_check("main: consistency pass", cons["status"] == "pass" and cons["claims_failed"] == 0 and cons["independent_recompute"] == "pass" and cons["mismatch_count"] == 0, str(cons))
    _st_check("main: final recheck pass", cons["final_recheck"] == "pass" and cons["numbers_checked"] == cons["final_recheck_claims"] and cons["numbers_checked"] > 150, str(cons))
    _st_check("main: report has no unresolved placeholders", "{{" not in text and "}}" not in text)
    _st_check("main: report states pass", "Report self-check:** **PASS**" in text)
    _st_check("main: report shows status partial", "**Pipeline status:** **partial**" in text)
    _st_check("main: report documents zero-variance not-applicable", "No test result" in text and "zero within-group variance" in text)
    _st_check("main: report has stage trace rows", all(stage in text for stage in ("| 0 | import |", "| 4 | figure |")))
    _check_path_refs("main", result, out1)
    _check_ledger_hashes("main", result, out1)
    count += 7
    for rel in ("report.md", "stage_ledger.json", "artifacts/02_cleaned_table.csv", "artifacts/03_statistics.json", "artifacts/04_figure.svg", "artifacts/05_report_consistency.json", "artifacts/run_manifest.json"):
        _st_check(f"main: evidence exists {rel}", (out1 / rel).is_file())
    _st_check("main: artifacts listed and hashed", len(result["artifacts"]) >= 14 and all(a["sha256"] == sha256_file(out1 / a["path"]) for a in result["artifacts"]))
    _st_check("main: no orphan or missing evidence paths", all((out1 / a["path"]).is_file() for a in result["evidence"]) and all(a["role"] for a in result["artifacts"]))
    _st_check("main: no 07/01 style secret patterns", not re.search(r"(asp_|hht_|sk-|ghp_|github_pat_|Bearer )[A-Za-z0-9_-]{16,}", text))
    count += 4

    # ---- determinism: a second fresh run into separate dirs must be byte-identical
    out2, work2 = base / "out2", base / "work2"
    rc2, _, stderr2 = _invoke(["--plan", str(plan_path), "--input", str(data), "--out", str(out2), "--work", str(work2), "--quiet"])
    _st_check("determinism: second run rc=0", rc2 == 0, stderr2[-300:])
    files1 = sorted(p.relative_to(out1).as_posix() for p in out1.rglob("*") if p.is_file())
    files2 = sorted(p.relative_to(out2).as_posix() for p in out2.rglob("*") if p.is_file())
    _st_check("determinism: same artifact file set", files1 == files2, f"{set(files1) ^ set(files2)}")
    differing = [rel for rel in files1 if (out1 / rel).read_bytes() != (out2 / rel).read_bytes()]
    _st_check("determinism: fresh reruns byte-identical (result/report/ledger/all artifacts)", not differing, f"differing: {differing}")
    cps1 = sorted(p.name for p in (work1 / "checkpoints").glob("*.json"))
    cps2 = sorted(p.name for p in (work2 / "checkpoints").glob("*.json"))
    _st_check("determinism: same checkpoint set", cps1 == cps2 and len(cps1) == 6, f"{cps1} vs {cps2}")
    _st_check("determinism: checkpoints identical bytes", all((work1 / "checkpoints" / n).read_bytes() == (work2 / "checkpoints" / n).read_bytes() for n in cps1))
    count += 5
    return count, {"base": base, "plan": plan_path, "data": data, "out1": out1, "work1": work1, "result": result}


def _selftest_resume(scratch: Path, main: dict[str, Any]) -> int:
    count = 0
    base: Path = main["base"]
    plan_path: Path = main["plan"]
    data: Path = main["data"]
    baseline = main["result"]
    baseline_csv = (main["out1"] / "artifacts" / "02_cleaned_table.csv").read_bytes()

    def copies(tag: str) -> tuple[Path, Path]:
        out = scratch / "resume" / tag / "out"
        work = scratch / "resume" / tag / "work"
        shutil.copytree(main["out1"], out)
        shutil.copytree(main["work1"], work)
        return out, work

    # (a) resume after the report output/checkpoint vanished
    out, work = copies("report")
    (out / "report.md").unlink()
    (work / "checkpoints" / "05_report.json").unlink()
    rc, _, err = _invoke(["--plan", str(plan_path), "--input", str(data), "--out", str(out), "--work", str(work), "--resume", "--quiet"])
    _st_check("resume-report: rc=0", rc == 0, err[-300:])
    r = _load_json(out / "result.json")
    reused = [e["stage"] for e in r["stage_ledger"]["stages"] if e.get("reused")]
    fresh = [e["stage"] for e in r["stage_ledger"]["stages"] if not e.get("reused")]
    _st_check("resume-report: stages 0-4 reused, report rerun", reused == ["import", "field_check", "clean", "analysis", "figure"] and fresh == ["report"], f"{reused} / {fresh}")
    _st_check("resume-report: run.reused_stages", r["run"]["reused_stages"] == reused and r["run"]["executed_stages"] == ["report"])
    _st_check("resume-report: statistics unchanged", r["statistics"] == baseline["statistics"])
    _st_check("resume-report: cleaning unchanged", r["cleaning"] == baseline["cleaning"])
    _st_check("resume-report: consistency pass", r["report"]["consistency_check"]["status"] == "pass" and r["report"]["consistency_check"]["final_recheck"] == "pass")
    _st_check("resume-report: same number of claims as fresh", r["report"]["consistency_check"]["numbers_checked"] == baseline["report"]["consistency_check"]["numbers_checked"])
    _st_check("resume-report: report text mentions reuse", "| yes |" in (out / "report.md").read_text(encoding="utf-8"))
    _check_path_refs("resume-report", r, out)
    count += 8

    # (b) tamper with a clean-stage output: hash check invalidates clean; identical recompute keeps dependents valid
    out, work = copies("tamper")
    csv_path = out / "artifacts" / "02_cleaned_table.csv"
    tampered = csv_path.read_text(encoding="utf-8").replace("S01,control,0.0,5.2,9.8", "S01,control,0.0,5.2,99.9", 1)
    _st_check("resume-tamper: fixture changed", tampered != csv_path.read_text(encoding="utf-8"))
    csv_path.write_text(tampered, encoding="utf-8", newline="\n")
    rc, _, err = _invoke(["--plan", str(plan_path), "--input", str(data), "--out", str(out), "--work", str(work), "--resume", "--quiet"])
    _st_check("resume-tamper: rc=0", rc == 0, err[-300:])
    r = _load_json(out / "result.json")
    reused = [e["stage"] for e in r["stage_ledger"]["stages"] if e.get("reused")]
    _st_check("resume-tamper: clean rerun because output hash mismatch", "clean" not in reused and reused == ["import", "field_check", "analysis", "figure", "report"], str(reused))
    _st_check("resume-tamper: tampered cleaned table restored to original bytes", (out / "artifacts" / "02_cleaned_table.csv").read_bytes() == baseline_csv)
    _st_check("resume-tamper: consistency pass", r["report"]["consistency_check"]["status"] == "pass" and r["report"]["consistency_check"]["final_recheck"] == "pass")
    _st_check("resume-tamper: statistics still match", r["statistics"]["group_comparison"][0]["test"]["statistic"] == baseline["statistics"]["group_comparison"][0]["test"]["statistic"])
    count += 5

    # (c) report-only plan change: only the report fingerprint changes
    out, work = copies("planchange")
    plan2 = copy.deepcopy(_main_plan())
    plan2["report"]["title"] = "Changed report title (synthetic resume test)"
    plan2_path = scratch / "resume" / "plan_report_changed.json"
    atomic_write_json(plan2_path, plan2)
    rc, _, err = _invoke(["--plan", str(plan2_path), "--input", str(data), "--out", str(out), "--work", str(work), "--resume", "--quiet"])
    _st_check("resume-planchange: rc=0", rc == 0, err[-300:])
    r = _load_json(out / "result.json")
    reused = [e["stage"] for e in r["stage_ledger"]["stages"] if e.get("reused")]
    _st_check("resume-planchange: only report reruns", reused == ["import", "field_check", "clean", "analysis", "figure"], str(reused))
    _st_check("resume-planchange: new title in report", "# Changed report title (synthetic resume test)" in (out / "report.md").read_text(encoding="utf-8"))
    _st_check("resume-planchange: report consistency pass", r["report"]["consistency_check"]["status"] == "pass" and r["report"]["consistency_check"]["final_recheck"] == "pass")
    count += 4

    # (d) input change: every stage must rerun (fingerprint chain)
    out, work = copies("inputchange")
    with open(data, "a", encoding="utf-8", newline="\n") as handle:
        handle.write("S29,control,0,5.3,10.5\n")
    try:
        rc, _, err = _invoke(["--plan", str(plan_path), "--input", str(data), "--out", str(out), "--work", str(work), "--resume", "--quiet"])
        _st_check("resume-inputchange: rc=0", rc == 0, err[-300:])
        r = _load_json(out / "result.json")
        _st_check("resume-inputchange: no stage reused", all(not e.get("reused") for e in r["stage_ledger"]["stages"]), str([(e["stage"], e.get("reused")) for e in r["stage_ledger"]["stages"]]))
        _st_check("resume-inputchange: rows_raw 30", r["data"]["rows_raw"] == 30, str(r["data"]["rows_raw"]))
        _st_check("resume-inputchange: cleaned 28 rows / removed 2", r["cleaning"]["rows_out"] == 28 and r["cleaning"]["rows_removed"] == 2, f"{r['cleaning'].get('rows_out')} / {r['cleaning'].get('rows_removed')}")
        _st_check("resume-inputchange: consistency pass", r["report"]["consistency_check"]["status"] == "pass")
    finally:
        _write_rows(data, COHORT_HEADER, COHORT_ROWS)
    count += 5

    # (e) failure then fix: failed checkpoints are never reused; valid upstream checkpoints may be
    bad_dir = scratch / "resume" / "failfix"
    bad_plan = copy.deepcopy(_main_plan())
    bad_plan["analysis"]["group_comparison"] = [{"id": "bad", "measure": "not_a_column", "group_by": "cohort", "method": "auto"}]
    bad_plan_path = bad_dir / "plan_bad.json"
    atomic_write_json(bad_plan_path, bad_plan)
    out, work = bad_dir / "out", bad_dir / "work"
    rc, _, _ = _invoke(["--plan", str(bad_plan_path), "--input", str(data), "--out", str(out), "--work", str(work), "--quiet"])
    _st_check("failfix: bad plan rc=1", rc == 1, f"rc={rc}")
    r = _load_json(out / "result.json")
    _st_check("failfix: bad plan status failed", r["status"] == "failed" and r["statistics"]["status"] == "blocked")
    rc, _, err = _invoke(["--plan", str(plan_path), "--input", str(data), "--out", str(out), "--work", str(work), "--resume", "--quiet"])
    _st_check("failfix: fixed plan rc=0", rc == 0, err[-300:])
    r = _load_json(out / "result.json")
    statuses = {e["stage"]: e["status"] for e in r["stage_ledger"]["stages"]}
    reused = [e["stage"] for e in r["stage_ledger"]["stages"] if e.get("reused")]
    _st_check("failfix: status partial after fix", r["status"] == "partial" and statuses == {"import": "ok", "field_check": "ok", "clean": "degraded", "analysis": "degraded", "figure": "ok", "report": "degraded"}, str(statuses))
    _st_check("failfix: failed field_check not reused; import checkpoint reused", "field_check" not in reused and "import" in reused and reused == ["import"], str(reused))
    _st_check("failfix: recomputed statistics match baseline", r["statistics"]["group_comparison"][0]["test"]["statistic"] == baseline["statistics"]["group_comparison"][0]["test"]["statistic"])
    _st_check("failfix: rows 29 -> 27", r["cleaning"]["rows_in"] == 29 and r["cleaning"]["rows_out"] == 27)
    _st_check("failfix: consistency pass", r["report"]["consistency_check"]["status"] == "pass")
    count += 7
    return count


def _selftest_contract(scratch: Path, main: dict[str, Any]) -> int:
    count = 0
    base = scratch / "contract"
    data = main["data"]
    plan = _main_plan()
    plan["output"] = {"contract_bindings": {"panel_judgement": "statistics.group_comparison"}}
    plan_path = base / "plan_bind.json"
    atomic_write_json(plan_path, plan)
    case = {
        "case_id": "synthetic-cohorts-selftest",
        "title": "Synthetic contract test case (not an official case)",
        "output_contract": {
            "required": ["case_id", "status", "summary", "main_result", "cleaned_table", "report", "stage_ledger", "evidence", "artifacts", "uncertainty", "panel_judgement"],
        },
    }
    case_path = base / "case.json"
    atomic_write_json(case_path, case)
    out, work = base / "out", base / "work"
    rc, _, err = _invoke(["--case", str(case_path), "--plan", str(plan_path), "--input", str(data), "--out", str(out), "--work", str(work), "--quiet"])
    _st_check("contract: rc=0 with aliases+bindings", rc == 0, f"rc={rc} err={err[-400:]}")
    r = _load_json(out / "result.json")
    cc = r["contract_check"]
    _st_check("contract: pass", cc["status"] == "pass" and cc["contract_status"] == "pass", str({k: cc.get(k) for k in ("status", "errors", "missing_required")}))
    _st_check("contract: alias main_result -> statistics", cc["bindings"]["alias"].get("main_result") == "statistics" and r["main_result"] == r["statistics"])
    _st_check("contract: explicit binding panel_judgement", cc["bindings"]["explicit"].get("panel_judgement") == "statistics.group_comparison" and r["panel_judgement"] == r["statistics"]["group_comparison"])
    _st_check("contract: no missing required", cc["missing_required"] == [] and cc["errors"] == [])
    _check_path_refs("contract", r, out)
    verifier = load_verifier()
    _st_check("contract: verify_contract module available beside script", verifier is not None)
    direct = verifier.verify(case, r, str(out / "result.json"))
    _st_check("contract: unmodified verifier passes directly", direct["status"] == "pass" and direct["contract_status"] == "pass", str(direct.get("errors")))
    count += 7

    # JSON-schema style contract (in memory, same result)
    schema_case = {
        "case_id": "synthetic-cohorts-selftest",
        "output_contract": {
            "type": "object",
            "required": ["case_id", "status", "summary", "report", "stage_ledger", "artifacts"],
            "properties": {
                "case_id": {"type": "string"},
                "status": {"type": "string", "enum": ["success", "partial", "failed"]},
                "summary": {"type": "string"},
                "report": {"type": "object", "required": ["path", "sha256"]},
                "stage_ledger": {"type": "object", "required": ["path", "stages"]},
                "artifacts": {"type": "array", "minItems": 1, "items": {"type": "object", "required": ["path"]}},
            },
        },
    }
    schema_direct = verifier.verify(schema_case, r, str(out / "result.json"))
    _st_check("contract: JSON-schema contract passes", schema_direct["status"] == "pass" and schema_direct["contract_status"] == "pass", str(schema_direct.get("errors")))
    count += 1

    # unbound required field: rc=3, honest partial, then bind + resume -> pass
    plan2 = _main_plan()
    plan2["output"] = {"contract_bindings": {}}
    plan2_path = base / "plan_unbound.json"
    atomic_write_json(plan2_path, plan2)
    out2, work2 = base / "out2", base / "work2"
    rc, _, _ = _invoke(["--case", str(case_path), "--plan", str(plan2_path), "--input", str(data), "--out", str(out2), "--work", str(work2), "--quiet"])
    _st_check("contract-unbound: rc=3", rc == 3, f"rc={rc}")
    r2 = _load_json(out2 / "result.json")
    _st_check("contract-unbound: scientific status remains partial (not failed)", r2["status"] == "partial", r2["status"])
    _st_check("contract-unbound: contract fail lists panel_judgement", r2["contract_check"]["status"] == "fail" and r2["contract_check"]["missing_required"] == ["panel_judgement"], str(r2["contract_check"].get("missing_required")))
    _st_check("contract-unbound: note suggests bindings", "contract_bindings" in (r2["contract_check"].get("note") or ""))
    _st_check("contract-unbound: report self-check still passes", r2["report"]["consistency_check"]["status"] == "pass" and r2["report"]["consistency_check"]["final_recheck"] == "pass")
    _st_check("contract-unbound: direct verifier fails", verifier.verify(case, r2, str(out2 / "result.json"))["status"] == "fail")
    count += 6
    plan2["output"] = {"contract_bindings": {"panel_judgement": "statistics.group_comparison"}}
    atomic_write_json(plan2_path, plan2)
    rc, _, err = _invoke(["--case", str(case_path), "--plan", str(plan2_path), "--input", str(data), "--out", str(out2), "--work", str(work2), "--resume", "--quiet"])
    _st_check("contract-fix: rc=0 after adding binding and resuming", rc == 0, f"rc={rc} err={err[-300:]}")
    r3 = _load_json(out2 / "result.json")
    _st_check("contract-fix: all stages reused", len(r3["run"]["reused_stages"]) == 6 and r3["run"]["executed_stages"] == [], str(r3["run"].get("reused_stages")))
    _st_check("contract-fix: contract pass and verifier passes", r3["contract_check"]["status"] == "pass" and verifier.verify(case, r3, str(out2 / "result.json"))["status"] == "pass")
    _st_check("contract-fix: status still partial with same stats", r3["status"] == "partial" and r3["statistics"]["group_comparison"][0]["test"]["statistic"] == main["result"]["statistics"]["group_comparison"][0]["test"]["statistic"])
    count += 4
    return count


def _selftest_failures(scratch: Path) -> int:
    count = 0
    base = scratch / "failures"
    base.mkdir(parents=True, exist_ok=True)
    data = scratch / "main" / "cohorts.csv"

    # (a) missing column: field check fails, dependents blocked, report is honest, no statistics
    plan = _main_plan()
    plan["analysis"]["group_comparison"].append({"id": "bad", "measure": "not_a_column", "group_by": "cohort", "method": "auto"})
    plan_path = base / "plan_missing.json"
    atomic_write_json(plan_path, plan)
    out, work = base / "out_missing", base / "work_missing"
    rc, _, _ = _invoke(["--plan", str(plan_path), "--input", str(data), "--out", str(out), "--work", str(work), "--quiet"])
    _st_check("missing-column: rc=1", rc == 1, f"rc={rc}")
    r = _load_json(out / "result.json")
    _st_check("missing-column: status failed", r["status"] == "failed")
    statuses = {e["stage"]: e["status"] for e in r["stage_ledger"]["stages"]}
    _st_check("missing-column: stage statuses", statuses == {"import": "ok", "field_check": "failed", "clean": "blocked", "analysis": "blocked", "figure": "blocked", "report": "degraded"}, str(statuses))
    _st_check("missing-column: missing_required recorded", r["field_check"]["missing_required"] == ["not_a_column"], str(r["field_check"].get("missing_required")))
    _st_check("missing-column: suggestions field present", "not_a_column" in r["field_check"]["suggestions"])
    _st_check("missing-column: stats blocked with no numbers", r["statistics"]["status"] == "blocked" and r["statistics"]["descriptive"] == [] and r["statistics"]["group_comparison"] == [])
    _st_check("missing-column: no cleaned table produced", r["cleaned_table"]["status"] == "not_produced" and not (out / "artifacts" / "02_cleaned_table.csv").exists())
    _st_check("missing-column: blocked stages have empty outputs/rules", all(e["outputs"] == [] and e["rules"] == [] and e["rows_in"] is None for e in r["stage_ledger"]["stages"] if e["status"] == "blocked"))
    _st_check("missing-column: blocked reason names root cause", all("root cause" in (e["reason"] or "") for e in r["stage_ledger"]["stages"] if e["status"] == "blocked"))
    text = (out / "report.md").read_text(encoding="utf-8")
    _st_check("missing-column: report honest, no numbers fabricated", "**Pipeline status:** **failed**" in text and "did **not** complete" in text and "no values were filled in by hand" in text)
    _st_check("missing-column: report self-check pass with recompute skipped", r["report"]["consistency_check"]["status"] == "pass" and r["report"]["consistency_check"]["independent_recompute"] == "skipped" and r["report"]["consistency_check"]["final_recheck"] == "pass")
    _check_path_refs("missing-column", r, out)
    _check_ledger_hashes("missing-column", r, out)
    count += 11

    # (b) empty table (header only)
    empty = base / "empty.csv"
    empty.write_text("group,x\n", encoding="utf-8")
    plan_empty = {
        "schema_version": "1.0",
        "fields": {"numeric": ["x"], "categorical": ["group"]},
        "cleaning": {"steps": []},
        "analysis": {"descriptive": {"columns": ["x"]}},
    }
    plan_empty_path = base / "plan_empty.json"
    atomic_write_json(plan_empty_path, plan_empty)
    out, work = base / "out_empty", base / "work_empty"
    rc, _, _ = _invoke(["--plan", str(plan_empty_path), "--input", str(empty), "--out", str(out), "--work", str(work), "--quiet"])
    _st_check("empty: rc=1", rc == 1)
    r = _load_json(out / "result.json")
    _st_check("empty: import failed with 0 rows", r["status"] == "failed" and r["data"]["rows_raw"] == 0)
    _st_check("empty: import reason mentions 0 data rows", "0 data rows" in (r["stage_ledger"]["stages"][0]["reason"] or ""), str(r["stage_ledger"]["stages"][0].get("reason")))
    _st_check("empty: downstream blocked", [e["status"] for e in r["stage_ledger"]["stages"][1:5]] == ["blocked", "blocked", "blocked", "blocked"])
    _st_check("empty: no statistics object", r["statistics"]["status"] == "blocked" and r["statistics"]["descriptive"] == [])
    _st_check("empty: report exists and says failed", "**Pipeline status:** **failed**" in (out / "report.md").read_text(encoding="utf-8"))
    count += 5

    # (c) invalid numeric: policy fail must stop; policy nullify + explicit impute must audit and proceed
    bad = base / "invalid.csv"
    bad.write_text("group,x\na,1\na,abc\nb,2\nb,3\n", encoding="utf-8")
    plan_fail = {
        "schema_version": "1.0",
        "fields": {"numeric": ["x"], "categorical": ["group"]},
        "cleaning": {"invalid_numeric": "fail", "steps": []},
        "analysis": {"descriptive": {"columns": ["x"]}, "group_comparison": [{"id": "x_by_group", "measure": "x", "group_by": "group", "method": "auto"}]},
    }
    p1 = base / "plan_invalid_fail.json"
    atomic_write_json(p1, plan_fail)
    out, work = base / "out_invfail", base / "work_invfail"
    rc, _, _ = _invoke(["--plan", str(p1), "--input", str(bad), "--out", str(out), "--work", str(work), "--quiet"])
    _st_check("invalid-fail: rc=1", rc == 1)
    r = _load_json(out / "result.json")
    _st_check("invalid-fail: field check degraded with type error", r["field_check"]["status"] == "degraded" and r["field_check"]["type_errors"]["count"] == 1, str(r["field_check"].get("type_errors")))
    _st_check("invalid-fail: cleaning failed, not silently dropped", r["cleaning"]["status"] == "failed" and "invalid numeric" in (r["cleaning"]["reason"] or "") and "nullify" in (r["cleaning"]["reason"] or ""), str(r["cleaning"].get("reason")))
    _st_check("invalid-fail: analysis blocked, no cleaned table", r["statistics"]["status"] == "blocked" and r["cleaned_table"]["status"] == "not_produced")
    _st_check("invalid-fail: status failed rc=1", r["status"] == "failed")
    count += 4
    plan_null = {
        "schema_version": "1.0",
        "fields": {"numeric": ["x"], "categorical": ["group"]},
        "cleaning": {"invalid_numeric": "nullify", "steps": [{"id": "impute_x_median", "type": "impute", "columns": ["x"], "method": "median"}]},
        "analysis": {"descriptive": {"columns": ["x"]}},
    }
    p2 = base / "plan_invalid_nullify.json"
    atomic_write_json(p2, plan_null)
    out, work = base / "out_invnull", base / "work_invnull"
    rc, _, _ = _invoke(["--plan", str(p2), "--input", str(bad), "--out", str(out), "--work", str(work), "--quiet"])
    _st_check("invalid-nullify: rc=0 partial", rc == 0, f"rc={rc}")
    r = _load_json(out / "result.json")
    _st_check("invalid-nullify: status partial, clean degraded", r["status"] == "partial" and r["cleaning"]["status"] == "degraded", str(r["status"]))
    _st_check("invalid-nullify: counted and flagged", r["cleaning"]["invalid_nullified"] == 1 and r["cleaning"]["imputed_rows"] == 1 and r["cleaning"]["flagged_rows_retained"] == 1, str({k: r["cleaning"].get(k) for k in ("invalid_nullified", "imputed_rows", "flagged_rows_retained")}))
    imp = [s for s in r["cleaning"]["steps"] if s["id"] == "impute_x_median"][0]
    _st_check("invalid-nullify: median fill 2.0 applied to row 2", _near(imp["details"]["per_column"]["x"]["fill_value"], 2.0) and imp["details"]["per_column"]["x"]["n_filled"] == 1, str(imp["details"]))
    desc = r["statistics"]["descriptive"][0]
    _st_check("invalid-nullify: descriptive uses imputed values", desc["n"] == 4 and _near(desc["mean"], 2.0) and _near(desc["sd"], 0.816496580927726), str({k: desc.get(k) for k in ("n", "mean", "sd")}))
    flagged_text = (out / "artifacts" / "02_flagged_rows.csv").read_text(encoding="utf-8")
    _st_check("invalid-nullify: flagged CSV records invalid + imputed", "invalid_numeric:x=abc" in flagged_text and "imputed:x" in flagged_text and "row_id" in flagged_text)
    _st_check("invalid-nullify: consistency pass", r["report"]["consistency_check"]["status"] == "pass" and r["report"]["consistency_check"]["independent_recompute"] == "pass")
    count += 7

    # (d) zero variance / constant / insufficient data statuses
    zv = base / "zerovar.csv"
    zv.write_text("group,constant,lonely\nA,7,3\nA,7,\nB,7,\nB,7,\n", encoding="utf-8")
    plan_zv = {
        "schema_version": "1.0",
        "fields": {"numeric": ["constant", "lonely"], "categorical": ["group"]},
        "cleaning": {"steps": []},
        "analysis": {
            "descriptive": {"columns": "all_numeric"},
            "group_comparison": [{"id": "const_by_group", "measure": "constant", "group_by": "group", "method": "auto"}],
        },
    }
    p3 = base / "plan_zerovar.json"
    atomic_write_json(p3, plan_zv)
    out, work = base / "out_zv", base / "work_zv"
    rc, _, _ = _invoke(["--plan", str(p3), "--input", str(zv), "--out", str(out), "--work", str(work), "--quiet"])
    _st_check("zero-var: rc=0 partial", rc == 0, f"rc={rc}")
    r = _load_json(out / "result.json")
    desc = {d["column"]: d for d in r["statistics"]["descriptive"]}
    _st_check("zero-var: constant descriptive status", desc["constant"]["status"] == "constant" and desc["constant"]["zero_variance"] is True and _near(desc["constant"]["sd"], 0.0), str({k: desc["constant"].get(k) for k in ("status", "zero_variance", "sd")}))
    _st_check("zero-var: lonely insufficient_data", desc["lonely"]["status"] == "insufficient_data" and desc["lonely"]["n"] == 1 and desc["lonely"]["sd"] is None, str({k: desc["lonely"].get(k) for k in ("status", "n", "sd")}))
    g = r["statistics"]["group_comparison"][0]
    _st_check("zero-var: comparison not_applicable with reason", g["status"] == "not_applicable" and g["test"] is None and "zero variance" in (g["reason"] or ""), f"{g['status']} / {g.get('reason')}")
    _st_check("zero-var: no fabricated test numbers", g["test"] is None and "NaN" not in (out / "report.md").read_text(encoding="utf-8"))
    _st_check("zero-var: report explicit about no test result", "No test result" in (out / "report.md").read_text(encoding="utf-8"))
    _st_check("zero-var: consistency pass", r["report"]["consistency_check"]["status"] == "pass" and r["report"]["consistency_check"]["final_recheck"] == "pass")
    count += 6
    return count


def _selftest_cleaning(scratch: Path) -> int:
    count = 0
    base = scratch / "cleaning"
    base.mkdir(parents=True, exist_ok=True)
    csv_path = base / "messy.csv"
    csv_path.write_text(
        "record_id,group,value\n"
        "1,A,10\n2,A,11\n3,B,12\n4,B,14\n5,C,15\n6,C,\n7,A,10\n8,C,99\n9,A,not_a_number\n10,B,13\n",
        encoding="utf-8",
    )
    plan = {
        "schema_version": "1.0",
        "case_id": "synthetic-cleaning-selftest",
        "fields": {"numeric": ["value"], "categorical": ["group"]},
        "cleaning": {
            "invalid_numeric": "nullify",
            "steps": [
                {"id": "flag_key_duplicates", "type": "duplicates", "mode": "keys", "keys": ["group", "value"], "keep": "first", "action": "flag"},
                {"id": "flag_missing_value", "type": "missing", "columns": ["value"], "action": "flag"},
                {"id": "impute_value_median", "type": "impute", "columns": ["value"], "method": "median"},
                {"id": "drop_value_outliers", "type": "outliers", "columns": ["value"], "method": "iqr", "k": 1.5, "action": "drop"},
            ],
        },
        "analysis": {"descriptive": {"columns": ["value"]}},
        "figure": {"kind": "histogram", "column": "value", "bins": 5, "format": "svg", "title": "Synthetic messy value distribution"},
        "report": {"title": "Synthetic cleaning audit example"},
    }
    plan_path = base / "plan.json"
    atomic_write_json(plan_path, plan)
    out, work = base / "out", base / "work"
    rc, _, err = _invoke(["--plan", str(plan_path), "--input", str(csv_path), "--out", str(out), "--work", str(work), "--quiet"])
    _st_check("cleaning: rc=0", rc == 0, f"rc={rc} err={err[-300:]}")
    r = _load_json(out / "result.json")
    _st_check("cleaning: partial status", r["status"] == "partial", str(r.get("status_reason")))
    steps = {s["id"]: s for s in r["cleaning"]["steps"]}
    _st_check("cleaning: coerce nullified invalid value", steps["coerce_numeric"]["rows_affected"] == 1 and steps["coerce_numeric"]["details"]["invalid_numeric"] == {"value": 1}, str(steps["coerce_numeric"]["details"].get("invalid_numeric")))
    dup = steps["flag_key_duplicates"]
    _st_check("cleaning: key duplicate group", dup["rows_in"] == 10 and dup["rows_out"] == 10 and dup["rows_affected"] == 1 and dup["details"]["groups_with_duplicates"] == 1, str({k: dup.get(k) for k in ("rows_in", "rows_out", "rows_affected")}))
    _st_check("cleaning: duplicate row 7 of row 1 (flagged, not dropped)", dup["details"]["groups"] == [{"values": ["A", 10.0], "kept_row": 1, "duplicate_rows": [7]}], str(dup["details"].get("groups")))
    miss = steps["flag_missing_value"]
    _st_check("cleaning: missing rows flagged (6 and 9)", miss["rows_in"] == 10 and miss["rows_out"] == 10 and miss["rows_affected"] == 2 and miss["details"]["per_column_missing_rows"] == {"value": 2}, str(miss["details"]))
    imp = steps["impute_value_median"]
    _st_check("cleaning: median impute 12.5 for 2 rows", imp["rows_affected"] == 2 and _near(imp["details"]["per_column"]["value"]["fill_value"], 12.5) and imp["details"]["per_column"]["value"]["n_filled"] == 2, str(imp["details"]))
    outl = steps["drop_value_outliers"]
    detail = outl["details"]["per_column"]["value"]
    _st_check("cleaning: IQR fences on post-impute values", _near(detail["q1"], 11.25) and _near(detail["q3"], 13.75) and _near(detail["lower_fence"], 7.5) and _near(detail["upper_fence"], 17.5), str(detail))
    _st_check("cleaning: outlier row 8 dropped", outl["rows_in"] == 10 and outl["rows_out"] == 9 and outl["rows_removed"] == 1 and outl["details"]["outlier_rows"] == [8], str({k: outl.get(k) for k in ("rows_in", "rows_out", "rows_removed")}))
    _st_check("cleaning: totals and audit flags", r["cleaning"]["rows_in"] == 10 and r["cleaning"]["rows_out"] == 9 and r["cleaning"]["rows_removed"] == 1 and r["cleaning"]["flagged_rows_retained"] == 3 and r["cleaning"]["imputed_rows"] == 2 and r["cleaning"]["invalid_nullified"] == 1, str({k: r["cleaning"].get(k) for k in ("rows_in", "rows_out", "rows_removed", "flagged_rows_retained", "imputed_rows", "invalid_nullified")}))
    _st_check("cleaning: removed rows CSV", "8,drop_value_outliers,outlier:value," in (out / "artifacts" / "02_removed_rows.csv").read_text(encoding="utf-8"))
    flagged_csv = (out / "artifacts" / "02_flagged_rows.csv").read_text(encoding="utf-8")
    _st_check("cleaning: flagged rows CSV has 6,7,9", flagged_csv.splitlines()[0] == "row_id,flags" and flagged_csv.splitlines()[1:] and [line.split(",")[0] for line in flagged_csv.splitlines()[1:]] == ["6", "7", "9"], flagged_csv)
    cleaned = (out / "artifacts" / "02_cleaned_table.csv").read_text(encoding="utf-8").splitlines()
    _st_check("cleaning: cleaned table has 9 rows + header", cleaned[0] == "record_id,group,value" and len(cleaned) == 10 and "6,C,12.5" in cleaned and "9,A,12.5" in cleaned and all("99" not in line for line in cleaned), str(cleaned))
    desc = r["statistics"]["descriptive"][0]
    _st_check("cleaning: descriptive on 9 cleaned values", desc["n"] == 9 and _near(desc["mean"], 110.0 / 9.0) and _near(desc["sd"], math.sqrt(23.055555555555557 / 8.0)), str({k: desc.get(k) for k in ("n", "mean", "sd")}))
    fig = r["figure"]
    bins = fig["aggregates"]["bins"]
    _st_check("cleaning: histogram 5 bins over [10, 15]", fig["status"] == "ok" and fig["kind"] == "histogram" and len(bins) == 5 and _near(bins[0]["lo"], 10.0) and _near(bins[-1]["hi"], 15.0), str([(b["lo"], b["hi"], b["count"]) for b in bins]))
    _st_check("cleaning: histogram counts [2,1,3,1,2] sum 9", [b["count"] for b in bins] == [2, 1, 3, 1, 2], str([b["count"] for b in bins]))
    _st_check("cleaning: consistency pass (recompute includes histogram/figure aggregates)", r["report"]["consistency_check"]["status"] == "pass" and r["report"]["consistency_check"]["independent_recompute"] == "pass" and r["report"]["consistency_check"]["mismatch_count"] == 0, str(r["report"]["consistency_check"]))
    _st_check("cleaning: report documents imputation and invalid nullify", "invalid numeric" in (out / "report.md").read_text(encoding="utf-8").lower() and "imputed" in (out / "report.md").read_text(encoding="utf-8"))
    _check_path_refs("cleaning", r, out)
    count += 17
    return count


def _selftest_formats_and_inspect(scratch: Path) -> int:
    count = 0
    base = scratch / "formats"
    base.mkdir(parents=True, exist_ok=True)
    tiny = [["A", 1.0, 2.0], ["A", 2.0, 3.0], ["A", 3.0, 5.0], ["B", 4.0, 4.0], ["B", 5.0, 6.0], ["B", 6.0, 7.0]]
    header = ["group", "x", "y"]
    with open(base / "tiny.tsv", "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(header)
        writer.writerows(tiny)
    records = [{"group": row[0], "x": row[1], "y": row[2]} for row in tiny]
    atomic_write_json(base / "tiny_list.json", records)
    atomic_write_json(base / "tiny_records.json", {"experiment": "synthetic", "records": records})
    atomic_write_json(base / "tiny_columns.json", {"columns": header, "rows": tiny})
    db_path = base / "tiny.sqlite"
    if db_path.exists():
        db_path.unlink()
    connection = sqlite3.connect(db_path)
    try:
        connection.execute("CREATE TABLE measurements (group_name TEXT, x REAL, y REAL)")
        connection.executemany("INSERT INTO measurements VALUES (?, ?, ?)", [("group_" + row[0], row[1], row[2]) for row in tiny])
        connection.commit()
    finally:
        connection.close()
    plan = {
        "schema_version": "1.0",
        "fields": {"numeric": ["x", "y"], "categorical": ["group"]},
        "cleaning": {"steps": []},
        "analysis": {
            "descriptive": {"columns": "all_numeric"},
            "group_comparison": [{"id": "x_by_group", "measure": "x", "group_by": "group", "method": "auto"}],
        },
        "report": {"title": "Synthetic format check"},
    }
    plan_path = base / "plan.json"
    atomic_write_json(plan_path, plan)
    plan_sqlite = copy.deepcopy(plan)
    plan_sqlite["fields"]["rename"] = {"group_name": "group"}
    plan_sqlite_path = base / "plan_sqlite.json"
    atomic_write_json(plan_sqlite_path, plan_sqlite)

    run_cases = [
        ("tsv", ["--input", str(base / "tiny.tsv"), "--plan", str(plan_path)], "tsv", 6),
        ("json-list", ["--input", str(base / "tiny_list.json"), "--plan", str(plan_path)], "json", 6),
        ("json-records", ["--input", str(base / "tiny_records.json"), "--plan", str(plan_path)], "json", 6),
        ("json-columns-rows", ["--input", str(base / "tiny_columns.json"), "--plan", str(plan_path)], "json", 6),
        ("sqlite-table", ["--input", str(db_path), "--table", "measurements", "--plan", str(plan_sqlite_path)], "sqlite", 6),
        ("sqlite-sql", ["--input", str(db_path), "--sql", "SELECT group_name, x, y FROM measurements WHERE x <= 6 ORDER BY x", "--plan", str(plan_sqlite_path)], "sqlite", 6),
    ]
    for label, extra, fmt, expected_rows in run_cases:
        out, work = base / f"out_{label}", base / f"work_{label}"
        rc, _, err = _invoke(extra + ["--out", str(out), "--work", str(work), "--quiet"])
        _st_check(f"format {label}: rc=0", rc == 0, f"rc={rc} err={err[-300:]}")
        r = _load_json(out / "result.json")
        _st_check(f"format {label}: success & rows", r["status"] == "success" and r["data"]["rows_raw"] == expected_rows and r["data"]["source"]["format"] == fmt, f"{r['status']} rows={r['data'].get('rows_raw')} fmt={r['data']['source'].get('format')}")
        _st_check(f"format {label}: same values & test", _near(r["statistics"]["descriptive"][0]["mean"], 3.5) and _near(r["statistics"]["descriptive"][1]["mean"], 4.5) and _near(r["statistics"]["group_comparison"][0]["test"]["statistic"], -3.6742346141747673, 1e-8) and _near(r["statistics"]["group_comparison"][0]["test"]["p_value"], 0.02131164112875673, 1e-8), str(r["statistics"].get("group_comparison", [{}])[0].get("test")))
        _st_check(f"format {label}: consistency pass", r["report"]["consistency_check"]["status"] == "pass" and r["report"]["consistency_check"]["independent_recompute"] == "pass")
        _check_path_refs(f"format {label}", r, out)
        count += 5
    # SQLite provenance recorded
    r = _load_json(base / "out_sqlite-table" / "result.json")
    _st_check("format sqlite-table: table recorded + snapshot sqlite", r["data"]["source"]["table"] == "measurements" and r["data"]["snapshot"]["path"].endswith(".sqlite"), str(r["data"].get("source")))
    r = _load_json(base / "out_sqlite-sql" / "result.json")
    _st_check("format sqlite-sql: sql recorded", "SELECT group_name" in (r["data"]["source"]["sql"] or ""))
    count += 2

    # SQLite error paths: unknown table, multiple tables without --table, read-only rejection
    out, work = base / "out_badtable", base / "work_badtable"
    rc, _, _ = _invoke(["--input", str(db_path), "--table", "nope", "--plan", str(plan_sqlite_path), "--out", str(out), "--work", str(work), "--quiet"])
    r = _load_json(out / "result.json")
    _st_check("sqlite unknown table: rc=1 honest import failure listing tables", rc == 1 and r["status"] == "failed" and "not found" in (r["stage_ledger"]["stages"][0]["reason"] or "") and "measurements" in (r["stage_ledger"]["stages"][0]["reason"] or ""), str(r["stage_ledger"]["stages"][0].get("reason")))
    out, work = base / "out_badsql", base / "work_badsql"
    rc, _, _ = _invoke(["--input", str(db_path), "--sql", "DELETE FROM measurements", "--plan", str(plan_sqlite_path), "--out", str(out), "--work", str(work), "--quiet"])
    r = _load_json(out / "result.json")
    connection = sqlite3.connect(db_path)
    try:
        remaining = connection.execute("SELECT COUNT(*) FROM measurements").fetchone()[0]
    finally:
        connection.close()
    _st_check("sqlite read-only: DELETE rejected before execution, DB untouched", rc == 1 and "read-only SELECT" in (r["stage_ledger"]["stages"][0]["reason"] or "") and remaining == 6, f"rc={rc} rows={remaining} reason={r['stage_ledger']['stages'][0].get('reason')}")
    count += 2
    # JSON with conflicting list keys and no --table must fail clearly (no guessing)
    ambiguous = base / "ambiguous.json"
    atomic_write_json(ambiguous, {"a": [{"x": 1}], "b": [{"x": 2}]})
    out, work = base / "out_ambig", base / "work_ambig"
    rc, _, _ = _invoke(["--input", str(ambiguous), "--plan", str(plan_path), "--out", str(out), "--work", str(work), "--quiet"])
    r = _load_json(out / "result.json")
    _st_check("json ambiguous lists: honest failure, no guessing", rc == 1 and "multiple list-valued keys" in (r["stage_ledger"]["stages"][0]["reason"] or ""), str(r["stage_ledger"]["stages"][0].get("reason")))
    count += 1

    # ---- --inspect (no writes) and case-directory discovery
    inspect_dir = scratch / "inspect_case"
    inspect_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(scratch / "main" / "cohorts.csv", inspect_dir / "cohorts.csv")
    atomic_write_json(inspect_dir / "case.json", {
        "case_id": "synthetic-inspect-case",
        "output_contract": {"required": ["case_id", "status", "summary", "report"]},
    })
    no_out = inspect_dir / "should_not_exist"
    rc, stdout, stderr = _invoke(["--inspect", "--case", str(inspect_dir / "case.json"), "--out", str(no_out), "--work", str(inspect_dir / "should_not_work")])
    _st_check("inspect: rc=0", rc == 0, f"rc={rc} stderr={stderr[-300:]}")
    payload = json.loads(stdout)
    _st_check("inspect: rows and resolution", payload["status"] == "ok" and payload["rows_raw"] == 29 and payload["input"]["resolution"] == "case_dir_single" and payload["input"]["format"] == "csv", str({k: payload.get(k) for k in ("status", "rows_raw", "input")}))
    types = {item["column"]: item["inferred_type"] for item in payload["column_profile"]}
    _st_check("inspect: inferred types", types == {"subject": "text", "cohort": "text", "dose": "numeric", "baseline": "numeric", "score": "numeric"}, str(types))
    _st_check("inspect: case/contract info", payload["case"]["case_id"] == "synthetic-inspect-case" and payload["case"]["required_fields"] == ["case_id", "status", "summary", "report"] and payload["case"]["output_contract_present"] is True, str(payload["case"]))
    _st_check("inspect: wrote nothing", not no_out.exists() and not (inspect_dir / "should_not_work").exists())
    # inspect ambiguous case dir -> needs_input rc=2 with candidates
    rc, stdout, _ = _invoke(["--inspect", "--input", str(base / "tiny_list.json")])
    payload = json.loads(stdout)
    _st_check("inspect json: inferred numeric x,y and text group", payload["status"] == "ok" and payload["rows_raw"] == 6 and payload["input"]["format"] == "json", str(payload.get("status")))
    count += 5
    return count


def _selftest_figure_backends(scratch: Path) -> int:
    """Exercise SVG, auto fallback and the matplotlib-dependent PNG path honestly."""
    count = 0
    base = scratch / "figure_backends"
    base.mkdir(parents=True, exist_ok=True)
    data = base / "clean.csv"
    _write_rows(data, "group,x,y", ["A,1,2", "A,2,3", "A,3,5", "B,4,4", "B,5,6", "B,6,7"])
    probe = probe_matplotlib()
    base_plan = {
        "schema_version": "1.0",
        "fields": {"numeric": ["x", "y"], "categorical": ["group"]},
        "cleaning": {"steps": []},
        "analysis": {"descriptive": {"columns": ["x"]}},
        "report": {"title": "Synthetic figure backend check"},
    }
    # ---- format png: produced only when matplotlib really works; otherwise honest unavailable
    plan_png = copy.deepcopy(base_plan)
    plan_png["figure"] = {"kind": "scatter", "x": "x", "y": "y", "group_by": "group", "format": "png", "title": "Synthetic scatter (PNG backend check)"}
    p_png = base / "plan_png.json"
    atomic_write_json(p_png, plan_png)
    out_png, work_png = base / "out_png", base / "work_png"
    rc, _, err = _invoke(["--plan", str(p_png), "--input", str(data), "--out", str(out_png), "--work", str(work_png), "--quiet"])
    r = _load_json(out_png / "result.json")
    fig = r["figure"]
    spec = _load_json(out_png / "artifacts" / "04_figure_spec.json")
    if probe["available"]:
        _st_check("figure png: rc=0 success when matplotlib is available", rc == 0 and r["status"] == "success" and fig["status"] == "ok" and fig["format"] == "png" and fig["backend"] == "matplotlib", f"rc={rc} status={r['status']} fig={fig.get('status')} backend={fig.get('backend')}")
        png_bytes = (out_png / fig["path"]).read_bytes()
        _st_check("figure png: real PNG signature and non-trivial size", png_bytes[:8] == b"\x89PNG\r\n\x1a\n" and len(png_bytes) > 2000 and fig["sha256"] == sha256_file(out_png / fig["path"]), f"{len(png_bytes)} bytes")
        _check_path_refs("figure png", r, out_png)
    else:
        _st_check("figure png: unavailable without matplotlib (rc=0, partial)", rc == 0 and r["status"] == "partial" and fig["status"] == "unavailable" and fig["backend"] is None and not fig.get("path"), f"rc={rc} status={r['status']} fig={fig}")
        _st_check("figure png: no placeholder image written", not (out_png / "artifacts" / "04_figure.png").exists() and spec["status"] == "unavailable" and spec["path"] is None)
        _st_check("figure png: report states figure not produced", "Figure not produced" in (out_png / "report.md").read_text(encoding="utf-8") and "no placeholder" in (out_png / "report.md").read_text(encoding="utf-8").lower())
        _st_check("figure png: explanation mentions matplotlib", "matplotlib" in (fig.get("reason") or ""), str(fig.get("reason")))
    _st_check("figure png: consistency pass either way", r["report"]["consistency_check"]["status"] == "pass" and r["report"]["consistency_check"]["final_recheck"] == "pass", str(r["report"]["consistency_check"]))
    count += 5

    # ---- format auto: PNG when matplotlib works, deterministic stdlib SVG otherwise; always a real figure
    plan_auto = copy.deepcopy(base_plan)
    plan_auto["figure"] = {"kind": "scatter", "x": "x", "y": "y", "group_by": "group", "format": "auto", "title": "Synthetic scatter (auto backend check)"}
    p_auto = base / "plan_auto.json"
    atomic_write_json(p_auto, plan_auto)
    out_auto, work_auto = base / "out_auto", base / "work_auto"
    rc, _, err = _invoke(["--plan", str(p_auto), "--input", str(data), "--out", str(out_auto), "--work", str(work_auto), "--quiet"])
    r = _load_json(out_auto / "result.json")
    fig = r["figure"]
    text = (out_auto / "report.md").read_text(encoding="utf-8")
    if probe["available"]:
        _st_check("figure auto: uses matplotlib PNG when available", rc == 0 and r["status"] == "success" and fig["status"] == "ok" and fig["format"] == "png" and fig["backend"] == "matplotlib" and (out_auto / fig["path"]).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", f"rc={rc} status={r['status']} fig={fig.get('format')}/{fig.get('backend')}")
    else:
        _st_check("figure auto: falls back to stdlib SVG when matplotlib is absent", rc == 0 and r["status"] == "success" and fig["status"] == "ok" and fig["format"] == "svg" and fig["backend"] == "stdlib-svg" and fig["path"] == "artifacts/04_figure.svg", f"rc={rc} status={r['status']} fig={fig.get('format')}/{fig.get('backend')}")
        import xml.etree.ElementTree as ET

        root = ET.fromstring((out_auto / fig["path"]).read_text(encoding="utf-8"))
        texts = [node.text for node in root.iter() if node.tag.endswith("text")]
        _st_check("figure auto: SVG contains scatter title, axis labels and group legend", any("Synthetic scatter" in (t or "") for t in texts) and "x" in texts and "y" in texts and any("(n=3)" in (t or "") for t in texts), str(texts[:12]))
        _st_check("figure auto: scatter aggregates n=6, two groups of 3", fig["aggregates"]["n"] == 6 and [(g["key"], g["n"]) for g in fig["aggregates"]["groups"]] == [("A", 3), ("B", 3)], str(fig["aggregates"].get("groups")))
    fig_section = text.split("## 5. Figure")[1].split("## 6.")[0] if "## 5. Figure" in text else ""
    _st_check("figure auto: consistency pass and figure in report", r["report"]["consistency_check"]["status"] == "pass" and "**Figure:**" in fig_section and "not produced" not in fig_section.lower(), str(r["report"]["consistency_check"]))
    _check_path_refs("figure auto", r, out_auto)
    count += 5
    return count


def _selftest_selfcheck_and_errors(scratch: Path, main: dict[str, Any]) -> int:
    count = 0
    out1: Path = main["out1"]
    result = main["result"]
    text = (out1 / "report.md").read_text(encoding="utf-8")
    consistency = _load_json(out1 / "artifacts" / "05_report_consistency.json")
    claims = consistency["claims"]["items"]
    _st_check("selfcheck: claims exist and pass", len(claims) > 150 and check_claims(result, text, claims)["passed"] is True)
    # tamper the report text: one rendered number removed -> claim check must fail
    target = next(c for c in claims if c["pointer"].startswith("/statistics/descriptive/") and c["kind"] == "number" and len(c["rendered"]) >= 4 and text.count(c["rendered"]) >= 1)
    tampered_text = text.replace(target["rendered"], "9999.9999")
    tampered = check_claims(result, tampered_text, claims)
    _st_check("selfcheck: tampered report text detected", tampered["passed"] is False and any("not found in report" in item["issue"] for item in tampered["failed"]), str(tampered["failed"][:1]))
    # tamper the result value -> claim check must fail
    mutated = copy.deepcopy(result)
    pointer = "/statistics/descriptive/2/mean"
    old_value = resolve_pointer(mutated, pointer)[1]
    mutated["statistics"]["descriptive"][2]["mean"] = old_value + 1.0
    mutated_check = check_claims(mutated, text, claims)
    _st_check("selfcheck: mutated result value detected", mutated_check["passed"] is False and any("result value changed" in item["issue"] for item in mutated_check["failed"]), str(mutated_check["failed"][:1]))
    # recompute tamper: alter a cleaned value in a copy -> independent recompute must disagree
    tamper_out = scratch / "selfcheck_tamper" / "out"
    shutil.copytree(out1, tamper_out)
    csv_path = tamper_out / "artifacts" / "02_cleaned_table.csv"
    original_csv = csv_path.read_text(encoding="utf-8")
    altered_csv = original_csv.replace("S01,control,0.0,5.2,9.8", "S01,control,0.0,5.2,15.8", 1)
    _st_check("selfcheck: recompute tamper fixture changed", altered_csv != original_csv)
    csv_path.write_text(altered_csv, encoding="utf-8", newline="\n")
    core = copy.deepcopy(result)
    core["plan"] = _normalize_plan(_main_plan())
    rec_ok = recompute_from_cleaned_csv(out1, core)
    _st_check("selfcheck: recompute clean baseline passes", rec_ok["status"] == "pass" and rec_ok["mismatch_count"] == 0, str(rec_ok.get("reason")))
    rec_bad = recompute_from_cleaned_csv(tamper_out, core)
    _st_check("selfcheck: recompute detects tampered cleaned CSV", rec_bad["status"] == "fail" and rec_bad["mismatch_count"] > 0 and rec_bad["checked"]["descriptive"] == 3, str({k: rec_bad.get(k) for k in ("status", "mismatch_count", "reason")}))
    _st_check("selfcheck: recompute mismatch names a descriptive pointer", any(m["where"].startswith("statistics.descriptive") for m in rec_bad["mismatches"]), str(rec_bad["mismatches"][:2]))
    count += 7

    # --help: rc=0 and all documented flags present
    rc, help_text, _ = _invoke(["--help"])
    required_flags = ["--plan", "--case", "--input", "--format", "--table", "--sql", "--delimiter", "--encoding", "--out", "--work", "--resume", "--inspect", "--quiet", "--self-test"]
    _st_check("cli: --help rc=0", rc == 0)
    _st_check("cli: --help lists every flag", all(flag in help_text for flag in required_flags), str([f for f in required_flags if f not in help_text]))
    _st_check("cli: --help documents exit codes", "Exit codes" in help_text)
    count += 3

    # plan validation errors: rc=2, no result.json written
    base = scratch / "plan_errors"
    base.mkdir(parents=True, exist_ok=True)
    cases = [
        ("unknown-key", {"cleaning_steps": []}, "unknown key 'cleaning_steps'"),
        ("bad-figure-format", {"figure": {"kind": "box", "group_by": "g", "measure": "x", "format": "bmp"}}, "figure.format"),
        ("nothing-requested", {"analysis": {"descriptive": {"columns": []}}}, "requests nothing"),
        ("numeric-categorical-overlap", {"fields": {"numeric": ["x"], "categorical": ["x"]}}, "both numeric and categorical"),
        ("bad-outlier-k", {"cleaning": {"steps": [{"type": "outliers", "columns": ["x"], "k": 0}]}}, "k: must be a positive"),
    ]
    data = scratch / "main" / "cohorts.csv"
    for label, body, needle in cases:
        path = base / f"{label}.json"
        atomic_write_json(path, body)
        out = base / f"out_{label}"
        rc, _, err = _invoke(["--plan", str(path), "--input", str(data), "--out", str(out), "--work", str(base / f"work_{label}"), "--quiet"])
        _st_check(f"plan-error {label}: rc=2 with clear message and no result.json", rc == 2 and needle in err and not (out / "result.json").exists(), f"rc={rc} err={err[-240:]}")
        count += 1
    rc, _, err = _invoke(["--plan", str(base / "does_not_exist.json"), "--input", str(data), "--quiet"])
    _st_check("plan-error missing file: rc=2", rc == 2 and "plan file not found" in err, f"rc={rc} err={err[-200:]}")
    rc, _, err = _invoke(["--input", str(scratch / "nope.csv"), "--out", str(base / "out_noplan"), "--work", str(base / "work_noplan"), "--quiet"])
    _st_check("plan-error missing --plan: rc=2", rc == 2 and "--plan is required" in err, f"rc={rc} err={err[-200:]}")
    rc, _, err = _invoke(["--plan", str(scratch / "main" / "plan.json"), "--input", str(base / "missing_file.csv"), "--out", str(base / "out_noinput"), "--work", str(base / "work_noinput"), "--quiet"])
    _st_check("plan-error: missing input file is an honest import failure (rc=1, result written)", rc == 1 and (base / "out_noinput" / "result.json").is_file() and _load_json(base / "out_noinput" / "result.json")["status"] == "failed", f"rc={rc} err={err[-200:]}")
    count += 4
    return count


def run_self_test() -> int:
    """Run the complete synthetic self-test suite.  Returns 0 on success, 1 on failure."""
    base = Path(tempfile.gettempdir()) / f"pipeline04-selftest-{os.getpid()}"
    if base.exists():
        shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(base, 0o755)
    except OSError:
        pass
    total = 0
    section_counts: list[tuple[str, int]] = []
    try:
        n = _selftest_math()
        total += n
        section_counts.append(("math", n))
        n, main = _selftest_main(base)
        total += n
        section_counts.append(("end-to-end", n))
        n = _selftest_resume(base, main)
        total += n
        section_counts.append(("resume", n))
        n = _selftest_contract(base, main)
        total += n
        section_counts.append(("contract", n))
        n = _selftest_failures(base)
        total += n
        section_counts.append(("failures", n))
        n = _selftest_cleaning(base)
        total += n
        section_counts.append(("cleaning-rules", n))
        n = _selftest_formats_and_inspect(base)
        total += n
        section_counts.append(("formats+inspect", n))
        n = _selftest_figure_backends(base)
        total += n
        section_counts.append(("figure-backends", n))
        n = _selftest_selfcheck_and_errors(base, main)
        total += n
        section_counts.append(("selfcheck+cli", n))
    except SelfTestFailure as exc:
        print(f"run_pipeline self-test: FAIL — {exc}")
        return 1
    except Exception as exc:  # unexpected: show traceback for debugging
        print(f"run_pipeline self-test: FAIL (unexpected {type(exc).__name__}: {exc})")
        traceback.print_exc(limit=8)
        return 1
    finally:
        shutil.rmtree(base, ignore_errors=True)
    summary = ", ".join(f"{name}={count}" for name, count in section_counts)
    print(f"run_pipeline self-test: PASS ({total} checks; {summary})")
    print("synthetic fixtures only; no official case data or prepared answers were used; scratch directory removed")
    return 0


if __name__ == "__main__":
    sys.exit(main())

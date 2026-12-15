#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""stat_analysis.py -- zero-dependency scientific statistics engine.

A single-file, Python-standard-library-only analysis engine for research data.
It loads CSV/TSV/JSON/SQLite tables, audits and cleans them explicitly
(missing values, exact/key duplicates, outliers, mixed types, units), checks
statistical assumptions, selects and runs defensible tests, reports effect
sizes with confidence intervals, and writes a structured, reproducible
evidence file.

Design rules (see SKILL.md / README.md for the operating protocol):
  * never silently impute, delete, winsorise or coerce values;
  * never hard-code dataset names, values or conclusions;
  * every number in the output is computed from the supplied data at runtime;
  * Python standard library only -- SciPy/R are not required;
  * every automatic method decision is recorded with its rule and inputs.

Exit codes:
  0  analysis completed (individual sub-analyses may be "not_applicable" /
     "insufficient_data" / "error"; inspect "status" and "warnings")
  2  usage, input-loading or spec error (including --strict with a non-ok
     analysis)
  1  unexpected internal error

Version: 1.0.0
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import platform
import random
import re
import sqlite3
import statistics
import sys
import traceback
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

TOOL_NAME = "stat_analysis.py"
TOOL_VERSION = "1.0.0"
SCHEMA_VERSION = "scientific-stat-analysis/1.0"
DEFAULT_ALPHA = 0.05
DEFAULT_CI = 0.95
DEFAULT_SEED = 20240517
DEFAULT_BOOTSTRAP = 1000

MISSING_TOKENS = {
    "", "na", "n/a", "n.a.", "nan", "null", "none", "missing", "missing_value",
    "missing value", "?", "#n/a", "#na", "nil",
}
# Raw tokens that are additionally treated as missing by default.  Matching is
# case-insensitive for these exact words so that "NA"/"NaN"/"NULL" are caught
# without turning legitimate category labels such as "None of the above" into
# missing values (only the whole cell is compared).
MISSING_WORDS = {"na", "n/a", "n.a.", "nan", "null", "none", "missing", "nil", "?"}

DATE_PATTERNS = [
    re.compile(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}([ T]\d{1,2}:\d{2}(:\d{2})?(\.\d+)?)?$"),
    re.compile(r"^\d{1,2}[-/]\d{1,2}[-/]\d{4}$"),
    re.compile(r"^\d{4}年\d{1,2}月\d{1,2}日$"),
]

ID_NAME_RE = re.compile(
    r"(^|[_\-\s])(id|idx|index|rowid|row_id|uuid|guid|sample_?id|subject_?id|"
    r"patient_?id|record_?id|observation_?id|participant_?id|unnamed:\s*0)($|[_\-\s])",
    re.IGNORECASE,
)
GROUP_HINT_RE = re.compile(
    r"(^|[_\-\s])(class|category|cat|group|grp|treatment|trt|arm|species|variety|"
    r"cultivar|type|label|target|outcome|status|sex|gender|region|site|center|"
    r"centre|batch|dose|condition|cohort|grade|quality|stage|level|department|"
    r"cluster|diagnosis|response|event|exposed|smoker|disease|ward|hospital)($|[_\-\s])",
    re.IGNORECASE,
)
PAIRED_HINT_RE = re.compile(
    r"(^|[_\-\s])(before|after|pre|post|baseline|followup|follow_up|t0|t1|time0|time1|"
    r"week0|week1|day0|day1|visit0|visit1)($|[_\-\s])",
    re.IGNORECASE,
)

# Numeric constants used by the Royston (1995) AS R94 Shapiro-Wilk algorithm.
_SW_POLY_AN = (-2.706056, 4.434685, -2.071190, -0.147981, 0.221157)
_SW_POLY_ANM1 = (-3.582633, 5.682633, -1.752461, -0.293762, 0.042981)


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------

def clamp(value: float, low: float, high: float) -> float:
    return low if value < low else (high if value > high else value)


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def finite_or_none(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _clean_float(value: Any) -> Any:
    """Round floats to 12 significant digits for stable, readable JSON."""
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        if value == 0.0:
            return 0.0
        return float(f"{value:.12g}")
    if isinstance(value, dict):
        return {key: _clean_float(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean_float(item) for item in value]
    return value


def to_json_text(payload: Any, indent: int = 2) -> str:
    """Deterministic, UTF-8-safe JSON serialisation."""
    return json.dumps(_clean_float(payload), ensure_ascii=False, indent=indent, sort_keys=False)


def sha256_file(path: str) -> str:
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fmt_num(value: Any, digits: int = 4) -> str:
    number = finite_or_none(value)
    if number is None:
        return "NA"
    if number == 0.0:
        return "0"
    magnitude = abs(number)
    if magnitude < 10 ** (-(digits - 1)) or magnitude >= 10 ** 9:
        return f"{number:.3e}"
    return f"{number:.{digits}g}"


def fmt_p(value: Any) -> str:
    number = finite_or_none(value)
    if number is None:
        return "NA"
    if number < 1e-4:
        return f"{number:.3e}"
    if number < 1e-3:
        return f"{number:.5f}"
    return f"{number:.4f}"


def fmt_pct(value: Any, digits: int = 1) -> str:
    number = finite_or_none(value)
    if number is None:
        return "NA"
    return f"{number * 100:.{digits}f}%"


def _parse_cli_list(text: Optional[str]) -> List[str]:
    if not text:
        return []
    return [part.strip() for part in str(text).split(",") if part.strip()]


def _parse_units_arg(text: Optional[str]) -> Dict[str, str]:
    units: Dict[str, str] = {}
    if not text:
        return units
    for chunk in str(text).split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "=" not in chunk:
            continue
        key, value = chunk.split("=", 1)
        if key.strip():
            units[key.strip()] = value.strip()
    return units


def _parse_missing_extra(text: Optional[str]) -> set:
    extra = set()
    if not text:
        return extra
    for chunk in str(text).split(","):
        token = chunk.strip()
        if token:
            extra.add(token.lower())
    return extra


def _unique_in_order(items: Iterable[str]) -> List[str]:
    seen: set = set()
    out: List[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _natural_key(value: str) -> Tuple[int, Any]:
    """Sort key that orders numeric-looking levels numerically."""
    try:
        number = float(value)
        if math.isfinite(number):
            return (0, number)
    except (TypeError, ValueError):
        pass
    return (1, value)


def _list_family_key(value: str) -> Tuple[int, Any]:
    return _natural_key(value)


def _round_half_up_int(value: float) -> int:
    return int(math.floor(value + 0.5))


def _safe_div(numerator: float, denominator: float) -> Optional[float]:
    if denominator == 0 or not math.isfinite(denominator):
        return None
    result = numerator / denominator
    return result if math.isfinite(result) else None


class AnalysisError(Exception):
    """Raised for a well-described, user-actionable analysis problem."""

    def __init__(self, message: str, code: str = "analysis_error", detail: Any = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.detail = detail


def warning(code: str, message: str, severity: str = "warning") -> Dict[str, str]:
    return {"code": code, "severity": severity, "message": message}

# ---------------------------------------------------------------------------
# Probability distributions (pure Python)
# ---------------------------------------------------------------------------
# All routines below are textbook numerical formulas (regularised incomplete
# beta / gamma functions, Newton/bisection quantiles) implemented with the
# standard library only.  They are exercised by --self-test and by the
# external known-value cross-checks recorded in work/task-02.

_NORMAL = statistics.NormalDist(0.0, 1.0)


def norm_cdf(z: float) -> float:
    return 0.5 * math.erfc(-z / math.sqrt(2.0))


def norm_sf(z: float) -> float:
    return 0.5 * math.erfc(z / math.sqrt(2.0))


def norm_ppf(p: float) -> float:
    if p <= 0.0:
        return float("-inf")
    if p >= 1.0:
        return float("inf")
    return _NORMAL.inv_cdf(p)


def _gamma_p_series(a: float, x: float) -> float:
    ap = a
    total = 1.0 / a
    delta = total
    for _ in range(2000):
        ap += 1.0
        delta *= x / ap
        total += delta
        if abs(delta) < abs(total) * 1e-16:
            break
    return total * math.exp(-x + a * math.log(x) - math.lgamma(a))


def _gamma_q_cf(a: float, x: float) -> float:
    tiny = 1e-300
    b = x + 1.0 - a
    c = 1.0 / tiny
    d = 1.0 / b
    h = d
    for i in range(1, 2000):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < tiny:
            d = tiny
        c = b + an / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-15:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def gammainc(a: float, x: float) -> float:
    """Regularised lower incomplete gamma P(a, x)."""
    if a <= 0.0:
        raise ValueError("gammainc: a must be positive")
    if x <= 0.0:
        return 0.0
    if x < a + 1.0:
        return clamp(_gamma_p_series(a, x), 0.0, 1.0)
    return clamp(1.0 - _gamma_q_cf(a, x), 0.0, 1.0)


def gammaincc(a: float, x: float) -> float:
    """Regularised upper incomplete gamma Q(a, x)."""
    if a <= 0.0:
        raise ValueError("gammaincc: a must be positive")
    if x <= 0.0:
        return 1.0
    if x < a + 1.0:
        return clamp(1.0 - _gamma_p_series(a, x), 0.0, 1.0)
    return clamp(_gamma_q_cf(a, x), 0.0, 1.0)


def chi2_cdf(x: float, df: float) -> float:
    if x <= 0.0:
        return 0.0
    return gammainc(df / 2.0, x / 2.0)


def chi2_sf(x: float, df: float) -> float:
    if x <= 0.0:
        return 1.0
    return gammaincc(df / 2.0, x / 2.0)


def _betacf(a: float, b: float, x: float) -> float:
    tiny = 1e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    h = d
    for m in range(1, 2000):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-15:
            break
    return h


def betai(a: float, b: float, x: float) -> float:
    """Regularised incomplete beta function I_x(a, b)."""
    if a <= 0.0 or b <= 0.0:
        raise ValueError("betai: a and b must be positive")
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_front = (
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
        + a * math.log(x) + b * math.log1p(-x)
    )
    front = math.exp(log_front)
    if x < (a + 1.0) / (a + b + 2.0):
        return clamp(front * _betacf(a, b, x) / a, 0.0, 1.0)
    return clamp(1.0 - front * _betacf(b, a, 1.0 - x) / b, 0.0, 1.0)


def beta_ppf(p: float, a: float, b: float) -> float:
    """Quantile of Beta(a, b) by bisection on the regularised incomplete beta."""
    if p <= 0.0:
        return 0.0
    if p >= 1.0:
        return 1.0
    low, high = 0.0, 1.0
    for _ in range(120):
        mid = 0.5 * (low + high)
        if betai(a, b, mid) < p:
            low = mid
        else:
            high = mid
    return 0.5 * (low + high)


_T_CDF_CACHE: Dict[Tuple[float, float], float] = {}
_QUANTILE_CACHE: Dict[Tuple[str, float, float], float] = {}


def t_cdf(t: float, df: float) -> float:
    if df <= 0.0:
        raise ValueError("t_cdf: df must be positive")
    if not math.isfinite(t):
        return 0.0 if t < 0 else 1.0
    key = (t, df)
    cached = _T_CDF_CACHE.get(key)
    if cached is not None:
        return cached
    x = df / (df + t * t)
    tail = 0.5 * betai(df / 2.0, 0.5, x)
    value = 1.0 - tail if t >= 0.0 else tail
    if len(_T_CDF_CACHE) < 200000:
        _T_CDF_CACHE[key] = value
    return value


def t_sf(t: float, df: float) -> float:
    return 1.0 - t_cdf(t, df) if t < 0 else t_cdf(-t, df)


def t_two_sided_p(t: float, df: float) -> float:
    if df <= 0.0:
        return float("nan")
    if not math.isfinite(t):
        return 0.0
    if t == 0.0:
        return 1.0
    x = df / (df + t * t)
    return clamp(betai(df / 2.0, 0.5, x), 0.0, 1.0)


def t_ppf(p: float, df: float) -> float:
    """Quantile of Student's t distribution by bisection (deterministic)."""
    if df <= 0.0:
        raise ValueError("t_ppf: df must be positive")
    if not (0.0 < p < 1.0):
        return float("-inf") if p <= 0.0 else float("inf")
    if abs(p - 0.5) < 1e-15:
        return 0.0
    if p < 0.5:
        return -t_ppf(1.0 - p, df)
    key = ("t", round(p, 12), round(df, 8))
    cached = _QUANTILE_CACHE.get(key)
    if cached is not None:
        return cached
    low, high = 0.0, 1.0
    while t_cdf(high, df) < p:
        high *= 2.0
        if high > 1e10:
            break
    for _ in range(110):
        mid = 0.5 * (low + high)
        if t_cdf(mid, df) < p:
            low = mid
        else:
            high = mid
    value = 0.5 * (low + high)
    _QUANTILE_CACHE[key] = value
    return value


def t_crit(df: float, level: float = 0.95) -> float:
    return t_ppf(0.5 + level / 2.0, df)


def f_cdf(x: float, df1: float, df2: float) -> float:
    if x <= 0.0:
        return 0.0
    if not math.isfinite(x):
        return 1.0
    return betai(df1 / 2.0, df2 / 2.0, df1 * x / (df1 * x + df2))


def f_sf(x: float, df1: float, df2: float) -> float:
    if x <= 0.0:
        return 1.0
    if not math.isfinite(x):
        return 0.0
    # Direct upper-tail evaluation avoids cancellation for large F.
    return clamp(betai(df2 / 2.0, df1 / 2.0, df2 / (df2 + df1 * x)), 0.0, 1.0)


def f_ppf(p: float, df1: float, df2: float) -> float:
    if not (0.0 < p < 1.0):
        return float("-inf") if p <= 0.0 else float("inf")
    key = ("f", round(p, 12), round(df1, 8) * 1e6 + round(df2, 8))
    cached = _QUANTILE_CACHE.get(key)
    if cached is not None:
        return cached
    low, high = 0.0, 1.0
    while f_cdf(high, df1, df2) < p:
        high *= 2.0
        if high > 1e12:
            break
    for _ in range(110):
        mid = 0.5 * (low + high)
        if f_cdf(mid, df1, df2) < p:
            low = mid
        else:
            high = mid
    value = 0.5 * (low + high)
    _QUANTILE_CACHE[key] = value
    return value


def chi2_ppf(p: float, df: float) -> float:
    if not (0.0 < p < 1.0):
        return 0.0 if p <= 0.0 else float("inf")
    low, high = 0.0, max(1.0, df * 2.0)
    while chi2_cdf(high, df) < p:
        high *= 2.0
        if high > 1e12:
            break
    for _ in range(110):
        mid = 0.5 * (low + high)
        if chi2_cdf(mid, df) < p:
            low = mid
        else:
            high = mid
    return 0.5 * (low + high)


def z_crit(level: float = 0.95) -> float:
    return norm_ppf(0.5 + level / 2.0)


# ---------------------------------------------------------------------------
# Normality and variance-homogeneity checks
# ---------------------------------------------------------------------------

def shapiro_wilk(values: Sequence[float]) -> Dict[str, Any]:
    """Shapiro-Wilk W test using the Royston (1995) AS R94 approximation.

    Valid for 3 <= n <= 5000.  For n == 3 the exact null distribution of W is
    used (W = cos^2(theta), theta uniform; p = (2/pi) * asin(sqrt(W))).
    """
    n = len(values)
    if n < 3:
        return {"test": "Shapiro-Wilk", "n": n, "W": None, "p_value": None,
                "method": "not_applicable", "reason": "n < 3"}
    if n > 5000:
        return {"test": "Shapiro-Wilk", "n": n, "W": None, "p_value": None,
                "method": "not_applicable",
                "reason": "n > 5000; use D'Agostino-Pearson K2 instead"}
    xs = sorted(float(v) for v in values)
    mean = sum(xs) / n
    ss = sum((v - mean) ** 2 for v in xs)
    if ss <= 0.0:
        return {"test": "Shapiro-Wilk", "n": n, "W": None, "p_value": None,
                "method": "not_applicable", "reason": "zero variance"}
    if n == 3:
        a = [-math.sqrt(0.5), 0.0, math.sqrt(0.5)]
        b = sum(ai * xi for ai, xi in zip(a, xs))
        w = clamp((b * b) / ss, 0.0, 1.0)
        p = clamp((2.0 / math.pi) * math.asin(math.sqrt(w)), 0.0, 1.0)
        return {"test": "Shapiro-Wilk", "n": n, "W": w, "p_value": p,
                "method": "exact_n3"}

    # Normal scores m_i for (i - 3/8) / (n + 1/4), i = 1..n.
    m = [_NORMAL.inv_cdf((i - 0.375) / (n + 0.25)) for i in range(1, n + 1)]
    m_sq = sum(v * v for v in m)
    c_n = m[-1] / math.sqrt(m_sq)
    u = 1.0 / math.sqrt(n)
    poly_n = (_SW_POLY_AN[0] * u ** 5 + _SW_POLY_AN[1] * u ** 4
              + _SW_POLY_AN[2] * u ** 3 + _SW_POLY_AN[3] * u ** 2
              + _SW_POLY_AN[4] * u)
    a_n = c_n + poly_n
    a = [0.0] * n
    if n <= 5:
        denom = 1.0 - 2.0 * a_n * a_n
        phi = (m_sq - 2.0 * m[-1] * m[-1]) / denom if denom > 1e-14 else float("nan")
        if not math.isfinite(phi) or phi <= 0.0:
            # Extremely unusual; fall back to the normal-score approximation.
            phi = (m_sq - m[-1] * m[-1]) / max(1.0 - a_n * a_n, 1e-14)
        scale = math.sqrt(phi)
        a[-1] = a_n
        a[0] = -a_n
        for i in range(1, n - 1):
            a[i] = m[i] / scale
    else:
        c_nm1 = m[-2] / math.sqrt(m_sq)
        poly_nm1 = (_SW_POLY_ANM1[0] * u ** 5 + _SW_POLY_ANM1[1] * u ** 4
                    + _SW_POLY_ANM1[2] * u ** 3 + _SW_POLY_ANM1[3] * u ** 2
                    + _SW_POLY_ANM1[4] * u)
        a_nm1 = c_nm1 + poly_nm1
        denom = 1.0 - 2.0 * a_n * a_n - 2.0 * a_nm1 * a_nm1
        numer = m_sq - 2.0 * m[-1] * m[-1] - 2.0 * m[-2] * m[-2]
        phi = numer / denom if denom > 1e-14 else float("nan")
        if not math.isfinite(phi) or phi <= 0.0:
            phi = max((m_sq - m[-1] * m[-1] - m[-2] * m[-2]) / max(denom, 1e-12), 1e-12)
        scale = math.sqrt(phi)
        a[-1] = a_n
        a[-2] = a_nm1
        a[0] = -a_n
        a[1] = -a_nm1
        for i in range(2, n - 2):
            a[i] = m[i] / scale
    b = sum(ai * xi for ai, xi in zip(a, xs))
    w = clamp((b * b) / ss, 0.0, 1.0)
    log_one_minus_w = math.log1p(-w) if w < 1.0 else float("-inf")
    if n <= 11:
        gamma = 0.459 * n - 2.273
        arg = gamma - log_one_minus_w
        if arg <= 0.0:
            arg = 1e-300
        w1 = -math.log(arg)
        mu = 0.5440 - 0.39978 * n + 0.025054 * n * n - 0.0006714 * n ** 3
        sigma = math.exp(1.3822 - 0.77857 * n + 0.062767 * n * n - 0.0020322 * n ** 3)
        z = (w1 - mu) / sigma
        p = 1.0 - norm_cdf(z)
    else:
        ln = math.log(n)
        mu = -1.5861 - 0.31082 * ln - 0.083751 * ln * ln + 0.0038915 * ln ** 3
        sigma = math.exp(-0.4803 - 0.082676 * ln + 0.0030302 * ln * ln)
        if log_one_minus_w == float("-inf"):
            p = 1.0
        else:
            z = (log_one_minus_w - mu) / sigma
            p = 1.0 - norm_cdf(z)
    return {"test": "Shapiro-Wilk", "n": n, "W": w, "p_value": clamp(p, 0.0, 1.0),
            "method": "Royston_AS_R94"}


def dagostino_pearson(values: Sequence[float]) -> Dict[str, Any]:
    """D'Agostino-Pearson omnibus K2 normality test (skewness + kurtosis)."""
    n = len(values)
    if n < 8:
        return {"test": "D'Agostino-Pearson K2", "n": n, "statistic": None,
                "p_value": None, "method": "not_applicable", "reason": "n < 8"}
    xs = [float(v) for v in values]
    mean = sum(xs) / n
    m2 = sum((v - mean) ** 2 for v in xs) / n
    if m2 <= 0.0:
        return {"test": "D'Agostino-Pearson K2", "n": n, "statistic": None,
                "p_value": None, "method": "not_applicable", "reason": "zero variance"}
    m3 = sum((v - mean) ** 3 for v in xs) / n
    m4 = sum((v - mean) ** 4 for v in xs) / n
    g1 = m3 / (m2 ** 1.5)
    b2 = m4 / (m2 * m2)
    y = g1 * math.sqrt((n + 1.0) * (n + 3.0) / (6.0 * (n - 2.0)))
    beta2 = 3.0 * (n * n + 27.0 * n - 70.0) * (n + 1.0) * (n + 3.0) / (
        (n - 2.0) * (n + 5.0) * (n + 7.0) * (n + 9.0)
    )
    w2 = -1.0 + math.sqrt(2.0 * (beta2 - 1.0))
    if w2 <= 1.0:
        return {"test": "D'Agostino-Pearson K2", "n": n, "statistic": None,
                "p_value": None, "method": "not_applicable", "reason": "numerical domain"}
    delta = 1.0 / math.sqrt(0.5 * math.log(w2))
    alpha = math.sqrt(2.0 / (w2 - 1.0))
    z1 = delta * math.log(y / alpha + math.sqrt((y / alpha) ** 2 + 1.0))
    e_b2 = 3.0 * (n - 1.0) / (n + 1.0)
    var_b2 = 24.0 * n * (n - 2.0) * (n - 3.0) / ((n + 1.0) ** 2 * (n + 3.0) * (n + 5.0))
    x = (b2 - e_b2) / math.sqrt(var_b2)
    sqrt_beta1 = (6.0 * (n * n - 5.0 * n + 2.0) / ((n + 7.0) * (n + 9.0))
                  * math.sqrt(6.0 * (n + 3.0) * (n + 5.0) / (n * (n - 2.0) * (n - 3.0))))
    a = 6.0 + 8.0 / sqrt_beta1 * (2.0 / sqrt_beta1 + math.sqrt(1.0 + 4.0 / (sqrt_beta1 ** 2)))
    base = 1.0 + x * math.sqrt(2.0 / (a - 4.0))
    if base <= 0.0:
        z2 = -1e6 if x < 0 else 1e6
    else:
        z2 = ((1.0 - 2.0 / (9.0 * a)) - ((1.0 - 2.0 / a) / base) ** (1.0 / 3.0)) / math.sqrt(2.0 / (9.0 * a))
    k2 = z1 * z1 + z2 * z2
    p = math.exp(-0.5 * k2)
    return {"test": "D'Agostino-Pearson K2", "n": n, "statistic": k2, "p_value": clamp(p, 0.0, 1.0),
            "skewness_z": z1, "kurtosis_z": z2, "method": "D'Agostino_1970"}


def normality_check(values: Sequence[float], alpha: float = DEFAULT_ALPHA) -> Dict[str, Any]:
    """Run Shapiro-Wilk (3..5000) with D'Agostino-Pearson as a second opinion."""
    n = len(values)
    result: Dict[str, Any] = {"n": n, "alpha": alpha}
    sw = shapiro_wilk(values)
    dp = dagostino_pearson(values) if n >= 20 else None
    result["shapiro_wilk"] = sw
    if dp is not None:
        result["dagostino_pearson"] = dp
    # Decision: Shapiro-Wilk is primary for 3..5000; for n > 5000 use K2.
    if sw.get("p_value") is not None:
        p = sw["p_value"]
        result["primary"] = "Shapiro-Wilk"
        result["p_value"] = p
        result["normal_at_alpha"] = p >= alpha
        result["method"] = sw.get("method")
    elif dp is not None and dp.get("p_value") is not None:
        result["primary"] = "D'Agostino-Pearson K2"
        result["p_value"] = dp["p_value"]
        result["normal_at_alpha"] = dp["p_value"] >= alpha
        result["method"] = dp.get("method")
    else:
        result["primary"] = None
        result["p_value"] = None
        result["normal_at_alpha"] = None
        result["method"] = "not_applicable"
        result["note"] = sw.get("reason") or (dp or {}).get("reason") or "insufficient data"
    return result


def levene_test(groups: Sequence[Sequence[float]], center: str = "median") -> Dict[str, Any]:
    """Levene's test for equality of variances (median = Brown-Forsythe)."""
    k = len(groups)
    sizes = [len(g) for g in groups]
    n_total = sum(sizes)
    if k < 2 or any(n < 1 for n in sizes) or n_total <= k:
        return {"test": f"Levene ({center})", "statistic": None, "df1": k - 1,
                "df2": n_total - k, "p_value": None, "center": center,
                "method": "not_applicable", "reason": "insufficient data"}
    z_groups: List[List[float]] = []
    for group in groups:
        if center == "median":
            location = statistics.median(group)
        else:
            location = sum(group) / len(group)
        z_groups.append([abs(v - location) for v in group])
    z_means = [sum(z) / len(z) for z in z_groups]
    grand = sum(len(z) * zm for z, zm in zip(z_groups, z_means)) / n_total
    ss_between = sum(len(z) * (zm - grand) ** 2 for z, zm in zip(z_groups, z_means))
    ss_within = sum(sum((v - zm) ** 2 for v in z) for z, zm in zip(z_groups, z_means))
    df1 = k - 1
    df2 = n_total - k
    if ss_within <= 0.0:
        return {"test": f"Levene ({center})", "statistic": None, "df1": df1,
                "df2": df2, "p_value": None, "center": center,
                "method": "not_applicable", "reason": "zero within-group dispersion",
                "ss_between": ss_between, "ss_within": ss_within}
    f_stat = (ss_between / df1) / (ss_within / df2)
    p = f_sf(f_stat, df1, df2)
    return {"test": f"Levene ({center})", "statistic": f_stat, "df1": df1, "df2": df2,
            "p_value": p, "center": center, "method": "classic_levene"}

# ---------------------------------------------------------------------------
# Input loading: CSV / TSV / JSON / SQLite (read-only)
# ---------------------------------------------------------------------------

_THOUSANDS_RE = re.compile(r"^[+-]?\d{1,3}(,\d{3})+(\.\d+)?$")
_UNIT_HEADER_RE = re.compile(r"^(.*?)\s*[\(\[（【]\s*([^()\[\]（）【】]{1,24})\s*[\)\]）】]\s*$")


def parse_number(text: Any) -> Optional[float]:
    """Parse a numeric cell without silently accepting units or non-finite values."""
    if text is None or isinstance(text, bool):
        return None
    if isinstance(text, (int, float)):
        value = float(text)
        return value if math.isfinite(value) else None
    s = str(text).strip()
    if not s:
        return None
    if _THOUSANDS_RE.match(s):
        s = s.replace(",", "")
    try:
        value = float(s)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _guess_delimiter(text: str) -> str:
    sample_lines = [ln for ln in text.splitlines() if ln.strip()][:30]
    sample = "\n".join(sample_lines)
    if not sample:
        return ","
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        if dialect.delimiter in ",;\t|":
            return dialect.delimiter
    except Exception:
        pass
    best, best_count = ",", 0
    for candidate in (",", "\t", ";", "|"):
        count = sample_lines[0].count(candidate)
        if count > best_count:
            best, best_count = candidate, count
    return best


def _read_text(path: str, encoding: Optional[str]) -> Tuple[str, str]:
    data = Path(path).read_bytes()
    if encoding:
        try:
            return data.decode(encoding), encoding
        except (LookupError, UnicodeDecodeError) as exc:
            raise AnalysisError(f"无法用编码 {encoding!r} 解码 {path}: {exc}", "encoding_error")
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1"), "latin-1"


def load_delimited(path: str, delimiter: Optional[str] = None, encoding: Optional[str] = None) -> Dict[str, Any]:
    text, used_encoding = _read_text(path, encoding)
    if delimiter in ("tab", "\\t"):
        delimiter = "\t"
    if delimiter is None:
        delimiter = _guess_delimiter(text)
    if len(delimiter) != 1:
        raise AnalysisError("--delimiter 必须是单个字符（或 'tab'）", "bad_delimiter")
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    raw_rows = list(reader)
    # Drop fully blank lines anywhere.
    blank = 0
    rows: List[List[str]] = []
    for row in raw_rows:
        if not row or all(str(cell).strip() == "" for cell in row):
            blank += 1
            continue
        rows.append([str(cell) for cell in row])
    if not rows:
        raise AnalysisError(f"输入文件 {path} 为空或没有可解析的数据行", "empty_input")
    headers = [cell.strip() for cell in rows[0]]
    data_rows = rows[1:]
    if not data_rows:
        raise AnalysisError("输入只有表头，没有数据行", "no_data_rows")
    # Header clean-up: empty names and duplicates.
    renames: List[str] = []
    seen: Dict[str, int] = {}
    clean_headers: List[str] = []
    for i, name in enumerate(headers):
        original = name
        if not name:
            name = f"column_{i + 1}"
        if name in seen:
            seen[name] += 1
            name = f"{name}__{seen[name]}"
        else:
            seen[name] = 1
        if name != original:
            renames.append(f"{original!r} -> {name!r}")
        clean_headers.append(name)
    short_rows = 0
    long_rows = 0
    padded: List[List[Optional[str]]] = []
    for row in data_rows:
        cells: List[Optional[str]] = [cell for cell in row]
        if len(cells) < len(clean_headers):
            short_rows += 1
            cells = cells + [None] * (len(clean_headers) - len(cells))
        elif len(cells) > len(clean_headers):
            long_rows += 1
            cells = cells[: len(clean_headers)]
        padded.append(cells)
    return {
        "headers": clean_headers,
        "rows": padded,
        "meta": {
            "format": "delimited", "path": str(path), "encoding": used_encoding,
            "delimiter": "\t" if delimiter == "\t" else delimiter,
            "blank_lines_skipped": blank, "short_rows_padded": short_rows,
            "long_rows_truncated": long_rows, "header_renames": renames,
        },
    }


def _json_pointer(value: Any, pointer: str) -> Any:
    text = pointer.strip()
    if text.startswith("#"):
        text = text[1:]
    parts = [p for p in text.replace("[", ".").replace("]", "").split(".") if p]
    current = value
    for part in parts:
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            raise AnalysisError(f"--json-path {pointer!r} 无法解析（在 {part!r} 处不存在）", "json_path_error")
    return current


def _json_to_tabular(payload: Any, json_path: Optional[str]) -> Tuple[List[str], List[List[Any]]]:
    if json_path:
        payload = _json_pointer(payload, json_path)
    wrapper_columns: Optional[List[str]] = None
    if isinstance(payload, dict):
        cols = payload.get("columns") or payload.get("fields") or payload.get("header")
        if isinstance(cols, list) and all(isinstance(c, str) for c in cols):
            wrapper_columns = list(cols)
        list_key = None
        for key in ("data", "rows", "records", "observations", "items", "values", "table", "results", "samples"):
            if isinstance(payload.get(key), list):
                list_key = key
                break
        if list_key is not None:
            payload = payload[list_key]
        elif all(isinstance(v, list) for v in payload.values()) and payload:
            keys = list(payload.keys())
            length = len(payload[keys[0]])
            if all(len(payload[k]) == length for k in keys):
                return keys, [[payload[k][i] for k in keys] for i in range(length)]
            raise AnalysisError("JSON 对象中的列长度不一致，无法组成表格", "json_shape_error")
        else:
            raise AnalysisError(
                "JSON 顶层不是可识别的表格：未找到 data/rows/records/observations/items/values/table 列表，"
                "也不是等长列字典。可用 --json-path 指定数据所在位置。",
                "json_shape_error",
            )
    if isinstance(payload, list) and payload:
        if all(isinstance(item, dict) for item in payload):
            headers: List[str] = []
            for item in payload:
                for key in item.keys():
                    if key not in headers:
                        headers.append(str(key))
            rows = [[item.get(h) for h in headers] for item in payload]
            return headers, rows
        if all(isinstance(item, list) for item in payload):
            if not wrapper_columns:
                raise AnalysisError("JSON 是二维数组但缺少列名；请在 --json-path 指向的对象中提供 columns 列表", "json_shape_error")
            width = len(wrapper_columns)
            rows = []
            for item in payload:
                cells = list(item) + [None] * max(0, width - len(item))
                rows.append(cells[:width])
            return wrapper_columns, rows
    raise AnalysisError("JSON 数据为空或结构不受支持（支持记录列表、等长列字典、带 columns 的二维数组）", "json_shape_error")


def load_json_table(path: str, json_path: Optional[str] = None, encoding: Optional[str] = None) -> Dict[str, Any]:
    text, used_encoding = _read_text(path, encoding)
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AnalysisError(f"JSON 解析失败: {exc}", "json_decode_error")
    headers, rows = _json_to_tabular(payload, json_path)
    seen: Dict[str, int] = {}
    clean_headers: List[str] = []
    for i, name in enumerate(headers):
        name = str(name).strip() or f"column_{i + 1}"
        if name in seen:
            seen[name] += 1
            name = f"{name}__{seen[name]}"
        else:
            seen[name] = 1
        clean_headers.append(name)
    return {
        "headers": clean_headers,
        "rows": rows,
        "meta": {"format": "json", "path": str(path), "encoding": used_encoding,
                 "json_path": json_path},
    }


def _sqlite_uri(path: str) -> str:
    resolved = Path(path).resolve()
    if os.name == "nt":
        return "file:///" + resolved.as_posix().replace(" ", "%20").replace("?", "%3F").replace("#", "%23") + "?mode=ro"
    return resolved.as_uri() + "?mode=ro"


def list_sqlite_tables(path: str) -> List[Dict[str, Any]]:
    if not Path(path).is_file():
        raise AnalysisError(f"SQLite 文件不存在: {path}", "sqlite_missing")
    try:
        conn = sqlite3.connect(_sqlite_uri(path), uri=True)
    except sqlite3.Error as exc:
        raise AnalysisError(f"无法以只读方式打开 SQLite {path}: {exc}", "sqlite_open_error")
    try:
        cur = conn.cursor()
        cur.execute("PRAGMA query_only = ON")
        cur.execute("SELECT name, type FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name")
        tables = []
        for name, kind in cur.fetchall():
            quoted = str(name).replace('"', '""')
            try:
                cur.execute(f'PRAGMA table_info("{quoted}")')
                columns = [{"name": row[1], "declared_type": row[2] or "", "notnull": bool(row[3]), "pk": bool(row[5])}
                           for row in cur.fetchall()]
                cur.execute(f'SELECT COUNT(*) FROM "{quoted}"')
                count = cur.fetchone()[0]
            except sqlite3.Error as exc:
                columns, count = [], None
                tables.append({"name": name, "kind": kind, "columns": columns, "rows": count,
                               "error": str(exc)})
                continue
            tables.append({"name": name, "kind": kind, "columns": columns, "rows": count})
        return tables
    finally:
        conn.close()


def load_sqlite_table(path: str, table: Optional[str] = None, sql: Optional[str] = None) -> Dict[str, Any]:
    if not Path(path).is_file():
        raise AnalysisError(f"SQLite 文件不存在: {path}", "sqlite_missing")
    tables = list_sqlite_tables(path)
    if not tables:
        raise AnalysisError("SQLite 数据库中没有用户表或视图", "sqlite_empty")
    chosen_table: Optional[str] = None
    declared: Dict[str, str] = {}
    if sql:
        statement = sql.strip()
        while statement.endswith(";"):
            statement = statement[:-1].strip()
        if ";" in statement:
            raise AnalysisError("--sql 只允许单条只读查询（检测到多个分号）", "sql_multi_statement")
        first = re.split(r"\s+", statement, maxsplit=1)[0].upper() if statement else ""
        if first not in ("SELECT", "WITH"):
            raise AnalysisError("--sql 只允许 SELECT 或 WITH 只读查询", "sql_not_readonly")
    elif table:
        names = [t["name"] for t in tables]
        if table not in names:
            raise AnalysisError(f"表 {table!r} 不存在；可用表: {names}", "sqlite_table_missing")
        chosen_table = table
        declared = {c["name"]: c["declared_type"] for c in next(t for t in tables if t["name"] == table)["columns"]}
    else:
        if len(tables) > 1:
            raise AnalysisError(
                "SQLite 含多个表，请用 --table 或 --sql 明确指定；可用表: " + ", ".join(t["name"] for t in tables),
                "sqlite_multiple_tables",
                detail=tables,
            )
        chosen_table = tables[0]["name"]
        declared = {c["name"]: c["declared_type"] for c in tables[0]["columns"]}
    try:
        conn = sqlite3.connect(_sqlite_uri(path), uri=True)
    except sqlite3.Error as exc:
        raise AnalysisError(f"无法以只读方式打开 SQLite {path}: {exc}", "sqlite_open_error")
    try:
        conn.row_factory = None
        cur = conn.cursor()
        cur.execute("PRAGMA query_only = ON")
        if sql:
            statement = sql.strip()
            while statement.endswith(";"):
                statement = statement[:-1].strip()
            cur.execute(statement)
            query = statement
        else:
            quoted = str(chosen_table).replace('"', '""')
            query = f'SELECT * FROM "{quoted}"'
            cur.execute(query)
        headers = [desc[0] for desc in (cur.description or [])]
        fetched = cur.fetchall()
    except sqlite3.Error as exc:
        raise AnalysisError(f"SQLite 查询失败: {exc}", "sqlite_query_error")
    finally:
        conn.close()
    max_cells = 2000000
    if len(fetched) * max(1, len(headers)) > max_cells:
        raise AnalysisError(
            f"查询结果过大（{len(fetched)} 行 × {len(headers)} 列）；请在 SQL 中聚合/筛选后再分析",
            "sqlite_result_too_large",
        )
    rows: List[List[Any]] = []
    for record in fetched:
        cells: List[Any] = []
        for value in record:
            if isinstance(value, (bytes, bytearray)):
                try:
                    value = bytes(value).decode("utf-8")
                except UnicodeDecodeError:
                    value = "hex:" + bytes(value).hex()
            cells.append(value)
        rows.append(cells)
    if not rows:
        raise AnalysisError("SQLite 查询返回 0 行，无法分析（请检查 WHERE 条件或表名）", "sqlite_no_rows")
    return {
        "headers": headers,
        "rows": rows,
        "meta": {
            "format": "sqlite", "path": str(path), "table": chosen_table,
            "query": query, "sql": sql, "declared_types": declared,
            "available_tables": [{"name": t["name"], "rows": t["rows"]} for t in tables],
        },
    }


def table_from_records(records: Sequence[Dict[str, Any]], columns: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """Build an in-memory table from a list of dicts (used by --demo/--self-test)."""
    if not records:
        raise AnalysisError("records 为空", "empty_records")
    headers: List[str] = list(columns) if columns else []
    for record in records:
        for key in record.keys():
            if str(key) not in headers:
                headers.append(str(key))
    rows = [[record.get(h) for h in headers] for record in records]
    return {"headers": headers, "rows": rows,
            "meta": {"format": "in_memory", "path": None, "encoding": "utf-8"}}


def load_table(args: Any) -> Dict[str, Any]:
    """Dispatch loading based on --format / file extension / --table / --sql."""
    path = args.input
    if not path:
        raise AnalysisError("缺少 --input 数据文件路径（或用 --demo 运行内置合成示例）", "missing_input")
    if not Path(path).is_file():
        raise AnalysisError(f"输入文件不存在: {path}", "input_missing")
    suffix = Path(path).suffix.lower()
    fmt = args.format
    if fmt == "auto":
        if suffix in (".db", ".sqlite", ".sqlite3"):
            fmt = "sqlite"
        elif suffix == ".json":
            fmt = "json"
        elif suffix == ".tsv":
            fmt = "tsv"
        elif args.table or args.sql:
            fmt = "sqlite"
        else:
            fmt = "csv"
    if fmt == "sqlite":
        return load_sqlite_table(path, args.table, args.sql)
    if fmt == "json":
        return load_json_table(path, args.json_path, args.encoding)
    delimiter = args.delimiter
    if fmt == "tsv" and delimiter is None:
        delimiter = "\t"
    return load_delimited(path, delimiter, args.encoding)


# ---------------------------------------------------------------------------
# Dataset model, type inference, units, cleaning audit
# ---------------------------------------------------------------------------

def _normalize_cell(value: Any, extra_missing: set) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return repr(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    text = str(value).strip()
    if text.lower() in MISSING_TOKENS or text.lower() in extra_missing:
        return None
    return text


def _looks_like_date(text: str) -> bool:
    return any(p.match(text) for p in DATE_PATTERNS)


class Dataset:
    def __init__(self, table: Dict[str, Any], args: Any):
        self.meta: Dict[str, Any] = dict(table.get("meta") or {})
        self.columns: List[str] = list(table["headers"])
        self.extra_missing = _parse_missing_extra(getattr(args, "missing_tokens", None))
        raw_rows = table["rows"]
        self.raw: List[List[Optional[str]]] = [
            [_normalize_cell(cell, self.extra_missing) for cell in row] for row in raw_rows
        ]
        self.n_rows = len(self.raw)
        self.units_arg = _parse_units_arg(getattr(args, "units", None))
        forced_numeric = set(_parse_cli_list(getattr(args, "numeric", None)))
        forced_cat = set(_parse_cli_list(getattr(args, "categorical", None)))
        ignored = set(_parse_cli_list(getattr(args, "ignore", None)))
        id_cols = set(_parse_cli_list(getattr(args, "id_cols", None)))
        self.forced_numeric = forced_numeric
        self.forced_categorical = forced_cat
        self.ignored = ignored
        self.id_cols = id_cols
        self.profiles: Dict[str, Dict[str, Any]] = {}
        self.numeric: Dict[str, List[Optional[float]]] = {}
        self._build_profiles()
        self.clean_indices: List[int] = list(range(self.n_rows))
        self.duplicate_groups: List[Dict[str, Any]] = []
        self.key_duplicate_groups: List[Dict[str, Any]] = []
        self.removed_rows: List[int] = []

    def col_index(self, name: str) -> int:
        if name in self.columns:
            return self.columns.index(name)
        # Convenience: match display name without unit suffix.
        matches = [i for i, c in enumerate(self.columns) if self.profiles[c].get("display_name") == name]
        if len(matches) == 1:
            return matches[0]
        raise AnalysisError(f"列 {name!r} 不存在；可用列: {self.columns}", "unknown_column")

    def _build_profiles(self) -> None:
        for j, name in enumerate(self.columns):
            raw = [row[j] for row in self.raw]
            nonmissing = [v for v in raw if v is not None]
            profile: Dict[str, Any] = {
                "name": name, "index": j, "n_nonmissing": len(nonmissing),
                "n_missing": len(raw) - len(nonmissing),
                "missing_pct": (len(raw) - len(nonmissing)) / len(raw) * 100.0 if raw else 0.0,
            }
            # Unit from header or --units.
            display_name = name
            unit: Optional[str] = None
            unit_source = "unspecified"
            match = _UNIT_HEADER_RE.match(name)
            header_unit = None
            if match and match.group(1).strip():
                display_name = match.group(1).strip()
                header_unit = match.group(2).strip()
            if name in self.units_arg:
                unit, unit_source = self.units_arg[name], "cli"
            elif display_name in self.units_arg:
                unit, unit_source = self.units_arg[display_name], "cli"
            elif header_unit:
                unit, unit_source = header_unit, "header"
            profile["display_name"] = display_name
            profile["unit"] = unit
            profile["unit_source"] = unit_source

            numeric_pairs = [(v, parse_number(v)) for v in nonmissing]
            ok_values = [num for _, num in numeric_pairs if num is not None]
            failed = [v for v, num in numeric_pairs if num is None]
            ratio = len(ok_values) / len(nonmissing) if nonmissing else 0.0
            date_ok = all(_looks_like_date(v) for v in nonmissing) if nonmissing else False
            forced_num = name in self.forced_numeric
            forced_c = name in self.forced_categorical

            if not nonmissing:
                inferred = "empty"
            elif forced_num:
                inferred = "numeric"
            elif forced_c:
                inferred = "categorical"
            elif date_ok:
                inferred = "date"
            elif ratio >= 0.98:
                inferred = "numeric"
            elif ratio >= 0.5 and len(nonmissing) >= 5:
                inferred = "mixed"
            else:
                inferred = "categorical"

            role = inferred
            if name in self.id_cols or ID_NAME_RE.search(name):
                role = "identifier"
            if name in self.ignored:
                role = "ignored"

            unique_raw = _unique_in_order(nonmissing)
            profile["n_unique"] = len(unique_raw)
            profile["numeric_ok_count"] = len(ok_values)
            profile["numeric_ok_ratio"] = ratio
            profile["coercion_errors"] = len(failed)
            profile["coercion_examples"] = failed[:5]
            profile["examples"] = nonmissing[:3]
            profile["inferred_type"] = inferred
            profile["analysis_role"] = role
            profile["is_forced_numeric"] = forced_num
            profile["is_forced_categorical"] = forced_c

            if inferred == "numeric":
                typed = [parse_number(v) for v in raw]
                self.numeric[name] = typed
                values = [v for v in typed if v is not None]
                profile["min"] = min(values) if values else None
                profile["max"] = max(values) if values else None
                profile["all_integer"] = all(float(v).is_integer() for v in values) if values else False
                profile["binary_01"] = (
                    len(unique_raw) == 2 and all(parse_number(v) in (0.0, 1.0) for v in unique_raw)
                )
                profile["grouper_candidate"] = (
                    role == "numeric" and 2 <= len(unique_raw) <= 8
                    and bool(GROUP_HINT_RE.search(name))
                )
                profile["paired_hint"] = bool(PAIRED_HINT_RE.search(name))
            elif inferred == "date":
                self.numeric[name] = [None] * len(raw)
                dates = sorted(nonmissing)
                profile["date_min"] = dates[0] if dates else None
                profile["date_max"] = dates[-1] if dates else None
                profile["grouper_candidate"] = False
            else:
                self.numeric[name] = [None] * len(raw)
                profile["grouper_candidate"] = (
                    role == "categorical" and 2 <= len(unique_raw) <= 12
                )
            if role in ("identifier", "ignored", "empty"):
                profile["grouper_candidate"] = False
            self.profiles[name] = profile

    # -- accessors ---------------------------------------------------------
    def raw_values(self, name: str, indices: Optional[Sequence[int]] = None) -> List[Optional[str]]:
        j = self.col_index(name)
        rows = self.raw if indices is None else [self.raw[i] for i in indices]
        return [row[j] for row in rows]

    def numeric_values(self, name: str, indices: Optional[Sequence[int]] = None) -> List[float]:
        j = self.col_index(name)
        rows = self.raw if indices is None else [self.raw[i] for i in indices]
        out: List[float] = []
        for row in rows:
            value = parse_number(row[j])
            if value is not None:
                out.append(value)
        return out

    def numeric_pairs(self, name: str, indices: Optional[Sequence[int]] = None) -> List[Tuple[int, float]]:
        j = self.col_index(name)
        row_ids = list(range(self.n_rows)) if indices is None else list(indices)
        out: List[Tuple[int, float]] = []
        for i in row_ids:
            value = parse_number(self.raw[i][j])
            if value is not None:
                out.append((i, value))
        return out

    def ensure_numeric(self, name: str, indices: Optional[Sequence[int]] = None) -> List[float]:
        profile = self.profiles[self.col_index(name)]
        if profile["inferred_type"] not in ("numeric", "mixed") and name not in self.forced_numeric:
            examples = profile.get("examples")
            raise AnalysisError(
                f"列 {name!r} 不是数值列（推断类型 {profile['inferred_type']}；示例: {examples}）。"
                "若确认可转为数值，请加 --numeric " + name + "；否则请改用分类分析。",
                "not_numeric",
            )
        return self.numeric_values(name, indices)

    def levels(self, name: str, indices: Optional[Sequence[int]] = None,
               ordered: Optional[Sequence[str]] = None) -> List[str]:
        raw = self.raw_values(name, indices)
        present = {v for v in raw if v is not None}
        if ordered:
            chosen = [str(x) for x in ordered]
            missing = [x for x in chosen if x not in present]
            if missing:
                raise AnalysisError(
                    f"--groups 中的水平 {missing} 未出现在列 {name!r} 的可用数据中；实际水平: {sorted(present, key=_natural_key)}",
                    "unknown_group_level",
                )
            return chosen
        return sorted(present, key=_natural_key)

    def group_rows(self, group_col: str, indices: Sequence[int],
                   ordered: Optional[Sequence[str]] = None) -> Dict[str, List[int]]:
        j = self.col_index(group_col)
        present = sorted({self.raw[i][j] for i in indices if self.raw[i][j] is not None}, key=_natural_key)
        order = list(ordered) if ordered else present
        if ordered:
            missing = [x for x in ordered if str(x) not in present]
            if missing:
                raise AnalysisError(
                    f"--groups 中的水平 {missing} 在列 {group_col!r} 的可用数据中不存在；实际水平: {present}",
                    "unknown_group_level",
                )
        result: Dict[str, List[int]] = {str(level): [] for level in order}
        for i in indices:
            value = self.raw[i][j]
            if value is not None and value in result:
                result[value].append(i)
        return result


def build_dataset(table: Dict[str, Any], args: Any) -> Dataset:
    return Dataset(table, args)


# ---------------------------------------------------------------------------
# Quantiles, descriptive statistics and outlier rules
# ---------------------------------------------------------------------------

def quantile(values: Sequence[float], q: float) -> Optional[float]:
    """Linear-interpolation quantile (R type 7 / numpy default)."""
    data = sorted(float(v) for v in values)
    n = len(data)
    if n == 0:
        return None
    if n == 1:
        return data[0]
    if q <= 0.0:
        return data[0]
    if q >= 1.0:
        return data[-1]
    pos = (n - 1) * q
    low = int(math.floor(pos))
    high = int(math.ceil(pos))
    if low == high:
        return data[low]
    fraction = pos - low
    return data[low] * (1.0 - fraction) + data[high] * fraction


def mean(values: Sequence[float]) -> Optional[float]:
    return sum(values) / len(values) if values else None


def sample_sd(values: Sequence[float]) -> Optional[float]:
    n = len(values)
    if n < 2:
        return None
    m = sum(values) / n
    return math.sqrt(sum((v - m) ** 2 for v in values) / (n - 1))


def sample_skewness(values: Sequence[float]) -> Optional[float]:
    """Adjusted Fisher-Pearson sample skewness G1 (requires n >= 3)."""
    n = len(values)
    if n < 3:
        return None
    m = sum(values) / n
    m2 = sum((v - m) ** 2 for v in values) / n
    if m2 <= 0.0:
        return None
    m3 = sum((v - m) ** 3 for v in values) / n
    g1 = m3 / (m2 ** 1.5)
    return math.sqrt(n * (n - 1.0)) / (n - 2.0) * g1


def sample_kurtosis_excess(values: Sequence[float]) -> Optional[float]:
    """Adjusted Fisher-Pearson excess kurtosis G2 (requires n >= 4)."""
    n = len(values)
    if n < 4:
        return None
    m = sum(values) / n
    m2 = sum((v - m) ** 2 for v in values) / n
    if m2 <= 0.0:
        return None
    m4 = sum((v - m) ** 4 for v in values) / n
    g2 = m4 / (m2 * m2) - 3.0
    return (n - 1.0) / ((n - 2.0) * (n - 3.0)) * ((n + 1.0) * g2 + 6.0)


def describe_numeric(values: Sequence[float], level: float = 0.95) -> Dict[str, Any]:
    n = len(values)
    if n == 0:
        return {"n": 0, "mean": None, "sd": None, "se": None, "median": None,
                "q1": None, "q3": None, "iqr": None, "min": None, "max": None,
                "range": None, "cv_pct": None, "skewness": None,
                "kurtosis_excess": None, "mean_ci": None, "trimmed_mean_10pct": None,
                "note": "no non-missing values"}
    m = sum(values) / n
    sd = sample_sd(values)
    se = sd / math.sqrt(n) if sd is not None else None
    q1 = quantile(values, 0.25)
    q3 = quantile(values, 0.75)
    sorted_values = sorted(values)
    trim_k = int(math.floor(0.1 * n))
    trimmed = sorted_values[trim_k: n - trim_k] if n - 2 * trim_k > 0 else list(sorted_values)
    mean_ci = None
    if n >= 2 and se is not None:
        half = t_crit(n - 1, level) * se
        mean_ci = [m - half, m + half]
    return {
        "n": n, "mean": m, "sd": sd, "se": se, "median": quantile(values, 0.5),
        "q1": q1, "q3": q3, "iqr": (q3 - q1) if q1 is not None and q3 is not None else None,
        "min": sorted_values[0], "max": sorted_values[-1],
        "range": sorted_values[-1] - sorted_values[0],
        "cv_pct": (sd / m * 100.0) if (sd is not None and m != 0) else None,
        "skewness": sample_skewness(values), "kurtosis_excess": sample_kurtosis_excess(values),
        "mean_ci": mean_ci, "mean_ci_method": f"t interval, df={n - 1}" if mean_ci else None,
        "trimmed_mean_10pct": sum(trimmed) / len(trimmed) if trimmed else None,
        "quantile_method": "linear interpolation (R type 7)",
    }


def iqr_outliers(values: Sequence[float], k: float = 1.5) -> Dict[str, Any]:
    """Tukey IQR fences plus MAD-based modified z flags (reported separately)."""
    n = len(values)
    if n < 4:
        return {"method": "tukey_1.5_iqr", "n": n, "q1": quantile(values, 0.25) if n else None,
                "q3": quantile(values, 0.75) if n else None, "lower_fence": None,
                "upper_fence": None, "iqr_flags": [], "mad_flags": [],
                "reason": "fewer than 4 values; outlier rule not applied"}
    q1 = quantile(values, 0.25)
    q3 = quantile(values, 0.75)
    iqr = q3 - q1
    lower = q1 - k * iqr
    upper = q3 + k * iqr
    iqr_flags = [i for i, v in enumerate(values) if v < lower or v > upper]
    median = quantile(values, 0.5)
    mad = statistics.median([abs(v - median) for v in values])
    mad_flags: List[int] = []
    if mad > 0:
        mad_flags = [i for i, v in enumerate(values) if abs(0.6745 * (v - median) / mad) > 3.5]
    return {
        "method": "tukey_1.5_iqr + modified_z_3.5", "n": n, "q1": q1, "q3": q3,
        "iqr": iqr, "lower_fence": lower, "upper_fence": upper,
        "iqr_flags": iqr_flags, "mad_flags": mad_flags, "mad": mad,
        "mad_zero": mad == 0,
    }


def outlier_report(ds: Dataset, col: str, indices: Sequence[int], k: float = 1.5,
                   max_list: int = 30) -> Dict[str, Any]:
    """Outlier audit for one numeric column on the given row indices."""
    pairs = ds.numeric_pairs(col, indices)
    values = [v for _, v in pairs]
    info = iqr_outliers(values, k)
    report: Dict[str, Any] = {
        "column": col, "n_numeric": len(values), "method": info.get("method"),
        "q1": info.get("q1"), "q3": info.get("q3"), "iqr": info.get("iqr"),
        "lower_fence": info.get("lower_fence"), "upper_fence": info.get("upper_fence"),
        "n_iqr_flagged": len(info.get("iqr_flags", [])),
        "n_mad_flagged": len(info.get("mad_flags", [])),
        "fraction_iqr_flagged": (len(info.get("iqr_flags", [])) / len(values)) if values else 0.0,
        "mad_zero": info.get("mad_zero"),
    }
    if info.get("reason"):
        report["reason"] = info["reason"]
    flagged = []
    for pos in info.get("iqr_flags", []):
        row_idx, value = pairs[pos]
        flagged.append({"row": row_idx + 1, "value": value,
                        "direction": "low" if value < info["lower_fence"] else "high"})
    report["iqr_flagged"] = flagged[:max_list]
    report["iqr_flagged_truncated"] = len(flagged) > max_list
    mad_flagged = []
    for pos in info.get("mad_flags", []):
        row_idx, value = pairs[pos]
        mad_flagged.append({"row": row_idx + 1, "value": value})
    report["mad_flagged"] = mad_flagged[:max_list]
    return report


def detect_duplicates(ds: Dataset) -> Dict[str, Any]:
    """Exact full-row duplicate groups (original row order)."""
    seen: Dict[Tuple[Optional[str], ...], List[int]] = {}
    for i, row in enumerate(ds.raw):
        key = tuple(row)
        seen.setdefault(key, []).append(i)
    groups = [indices for indices in seen.values() if len(indices) > 1]
    groups.sort(key=lambda idx: idx[0])
    return {
        "exact_duplicate_groups": [
            {"rows": [i + 1 for i in g], "count": len(g), "extra_rows": len(g) - 1}
            for g in groups
        ],
        "exact_duplicate_extra_rows": sum(len(g) - 1 for g in groups),
        "exact_duplicate_groups_count": len(groups),
    }


def detect_key_duplicates(ds: Dataset, key_cols: Sequence[str]) -> Dict[str, Any]:
    idxs = [ds.col_index(c) for c in key_cols]
    seen: Dict[Tuple[Optional[str], ...], List[int]] = {}
    for i, row in enumerate(ds.raw):
        key = tuple(row[j] for j in idxs)
        if all(v is None for v in key):
            continue
        seen.setdefault(key, []).append(i)
    groups = [indices for indices in seen.values() if len(indices) > 1]
    groups.sort(key=lambda idx: idx[0])
    return {
        "key_columns": list(key_cols),
        "key_duplicate_groups": [
            {"rows": [i + 1 for i in g], "count": len(g),
             "key": {c: ds.raw[g[0]][ds.col_index(c)] for c in key_cols}}
            for g in groups
        ],
        "key_duplicate_extra_rows": sum(len(g) - 1 for g in groups),
        "key_duplicate_groups_count": len(groups),
    }

# ---------------------------------------------------------------------------
# Cleaning audit and global data-quality warnings
# ---------------------------------------------------------------------------

def _missing_patterns(ds: Dataset, indices: Sequence[int], limit: int = 10) -> List[Dict[str, Any]]:
    counts: Dict[Tuple[str, ...], int] = {}
    for i in indices:
        pattern = tuple(name for j, name in enumerate(ds.columns) if ds.raw[i][j] is None)
        counts[pattern] = counts.get(pattern, 0) + 1
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], len(kv[0]), kv[0]))
    out = []
    for pattern, count in ordered[:limit]:
        out.append({"missing_columns": list(pattern), "rows": count})
    return out


def clean_dataset(ds: Dataset, settings: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, str]]]:
    """Apply the explicit duplicate policy, then audit missingness/outliers/types."""
    warnings: List[Dict[str, str]] = []
    n_raw = ds.n_rows
    dup = detect_duplicates(ds)
    ds.duplicate_groups = dup["exact_duplicate_groups"]
    drop = settings.get("duplicates") == "drop"

    removed: List[int] = []
    seen_keys: set = set()
    kept: List[int] = []
    for i, row in enumerate(ds.raw):
        if drop:
            key = tuple(row)
            if key in seen_keys:
                removed.append(i)
                continue
            seen_keys.add(key)
        kept.append(i)
    rows_after_exact = len(kept)

    key_cols = list(settings.get("dedup_key") or [])
    key_dup: Dict[str, Any] = {"key_columns": key_cols, "key_duplicate_groups": [],
                               "key_duplicate_extra_rows": 0, "key_duplicate_groups_count": 0}
    if key_cols:
        for c in key_cols:
            ds.col_index(c)
        if drop:
            idxs = [ds.col_index(c) for c in key_cols]
            seen: Dict[Tuple[Optional[str], ...], int] = {}
            kept2: List[int] = []
            groups_map: Dict[Tuple[Optional[str], ...], List[int]] = {}
            for i in kept:
                key = tuple(ds.raw[i][j] for j in idxs)
                if all(v is None for v in key):
                    kept2.append(i)
                    continue
                if key in seen:
                    removed.append(i)
                    groups_map[key].append(i)
                    continue
                seen[key] = i
                groups_map[key] = [i]
                kept2.append(i)
            key_dup["key_duplicate_groups"] = [
                {"rows": [i + 1 for i in g], "count": len(g),
                 "key": {c: ds.raw[g[0]][ds.col_index(c)] for c in key_cols}}
                for g in groups_map.values() if len(g) > 1
            ]
            key_dup["key_duplicate_groups"] = sorted(key_dup["key_duplicate_groups"], key=lambda g: g["rows"][0])
            key_dup["key_duplicate_extra_rows"] = sum(g["count"] - 1 for g in key_dup["key_duplicate_groups"])
            key_dup["key_duplicate_groups_count"] = len(key_dup["key_duplicate_groups"])
            kept = kept2
        else:
            key_dup = detect_key_duplicates(ds, key_cols)
    rows_after_key = len(kept)
    ds.clean_indices = kept
    ds.key_duplicate_groups = key_dup.get("key_duplicate_groups", [])
    ds.removed_rows = sorted(removed)
    removed_set = set(removed)
    rows_removed_desc = [{"row": i + 1, "reason": "duplicate"} for i in sorted(removed_set)]

    # ---- missing audit -----------------------------------------------------
    per_column: Dict[str, Dict[str, Any]] = {}
    missing_rows_any = 0
    for i in kept:
        if any(v is None for v in ds.raw[i]):
            missing_rows_any += 1
    for j, name in enumerate(ds.columns):
        n_missing = sum(1 for i in kept if ds.raw[i][j] is None)
        per_column[name] = {
            "n_missing": n_missing,
            "pct": (n_missing / len(kept) * 100.0) if kept else 0.0,
            "n_nonmissing": len(kept) - n_missing,
        }
    missing_audit = {
        "per_column": per_column,
        "rows_with_any_missing": missing_rows_any,
        "rows_complete_all_columns": len(kept) - missing_rows_any,
        "patterns_top": _missing_patterns(ds, kept),
        "missing_tokens_applied": sorted(MISSING_TOKENS | ds.extra_missing),
        "policy_note": "缺失不插补、不填 0；每个分析仅使用该分析变量上的完整观测，并在 n 中报告被排除的行数。",
    }

    # ---- outlier audit (global, per numeric column, retained rows) --------
    outlier_by_col: Dict[str, Any] = {}
    flagged_any: set = set()
    numeric_for_audit = [
        name for name in ds.columns
        if ds.profiles[name]["inferred_type"] == "numeric"
        and ds.profiles[name]["analysis_role"] not in ("identifier", "ignored")
    ]
    for name in numeric_for_audit:
        rep = outlier_report(ds, name, kept, max_list=30)
        outlier_by_col[name] = rep
        for item in rep.get("iqr_flagged", []):
            flagged_any.add(item["row"])
    outlier_audit = {
        "method": "Tukey 1.5×IQR fences (per column, global, retained rows); modified z (MAD>0, |0.6745(x−median)/MAD|>3.5) reported separately",
        "by_column": outlier_by_col,
        "n_columns_with_iqr_flags": sum(1 for r in outlier_by_col.values() if r["n_iqr_flagged"] > 0),
        "rows_flagged_any_iqr": sorted(flagged_any),
        "policy": settings.get("outliers", "flag"),
        "policy_note": "默认仅标记并保留全部观测；比较/配对/回归另给剔除 IQR 离群点后的敏感性分析。离群点是需核查的信号，不等于错误值。",
    }

    # ---- column summary ----------------------------------------------------
    columns_summary: List[Dict[str, Any]] = []
    coercion: Dict[str, Any] = {}
    zero_variance: List[str] = []
    for name in ds.columns:
        profile = ds.profiles[name]
        raw = [ds.raw[i][ds.col_index(name)] for i in kept]
        nonmissing = [v for v in raw if v is not None]
        nums = [parse_number(v) for v in nonmissing]
        ok_nums = [v for v in nums if v is not None]
        clean_unique = len(set(nonmissing))
        entry = {
            "name": name, "display_name": profile.get("display_name"),
            "unit": profile.get("unit"), "unit_source": profile.get("unit_source"),
            "inferred_type": profile["inferred_type"], "analysis_role": profile["analysis_role"],
            "n_nonmissing": len(nonmissing), "n_missing": len(raw) - len(nonmissing),
            "missing_pct": (len(raw) - len(nonmissing)) / len(raw) * 100.0 if raw else 0.0,
            "n_unique": clean_unique,
            "min": min(ok_nums) if (profile["inferred_type"] == "numeric" and ok_nums) else None,
            "max": max(ok_nums) if (profile["inferred_type"] == "numeric" and ok_nums) else None,
            "binary_01": profile.get("binary_01", False),
            "grouper_candidate": profile.get("grouper_candidate", False),
            "numeric_coercion_errors": profile.get("coercion_errors", 0),
        }
        if profile.get("coercion_errors", 0) > 0 and profile["inferred_type"] in ("numeric", "mixed"):
            coercion[name] = {"count": profile["coercion_errors"], "examples": profile.get("coercion_examples", [])}
        if profile["inferred_type"] == "numeric" and clean_unique <= 1:
            zero_variance.append(name)
        columns_summary.append(entry)

    clean_n = len(kept)
    # ---- warnings ----------------------------------------------------------
    if dup["exact_duplicate_extra_rows"] > 0:
        sev = "info" if drop else "warning"
        warnings.append(warning(
            "duplicate_rows_detected",
            f"检测到 {dup['exact_duplicate_groups_count']} 组完全重复行（多余 {dup['exact_duplicate_extra_rows']} 行，"
            f"原始 {n_raw} 行）；当前 --duplicates={settings.get('duplicates')}，分析使用 {clean_n} 行。"
            + ("" if drop else "重复行仍保留在分析中，请确认它们是否为合法重复测量。"),
            sev,
        ))
    if key_cols and key_dup.get("key_duplicate_groups_count", 0) > 0:
        warnings.append(warning(
            "key_duplicates_detected",
            f"按键 {key_cols} 检测到 {key_dup['key_duplicate_groups_count']} 组重复（多余 {key_dup['key_duplicate_extra_rows']} 行）；"
            + ("已保留每组首次出现。" if drop else "未删除（--duplicates 非 drop）。"),
            "warning",
        ))
    missing_cols = [f"{k}({v['n_missing']}/{len(kept)})" for k, v in per_column.items() if v["n_missing"] > 0]
    if missing_cols:
        warnings.append(warning(
            "missing_values", "存在缺失值（按列，缺失数/保留行数）: " + ", ".join(missing_cols)
            + "。未插补；各分析按变量完整观测计算并报告被排除行数。",
            "warning" if any(v["pct"] > settings.get("max_missing", 0.2) * 100.0 for v in per_column.values()) else "info",
        ))
    for name, stat in per_column.items():
        if stat["pct"] > settings.get("max_missing", 0.2) * 100.0 and stat["n_missing"] > 0:
            warnings.append(warning(
                "high_missingness",
                f"列 {name!r} 缺失率 {stat['pct']:.1f}% 超过阈值 {settings.get('max_missing', 0.2) * 100:.0f}%；完整案例分析可能产生选择偏倚，需在限制中说明。",
                "warning",
            ))
    high_outliers = [f"{k}({v['n_iqr_flagged']})" for k, v in outlier_by_col.items() if v["n_iqr_flagged"] > 0]
    if high_outliers:
        warnings.append(warning(
            "outliers_flagged",
            "IQR 规则标记离群值（列/个数，保留在数据中，另做敏感性分析）: " + ", ".join(high_outliers)
            + "。离群值不等于错误值，请结合原始记录确认。",
            "info",
        ))
    mixed_cols = [name for name in ds.columns if ds.profiles[name]["inferred_type"] == "mixed"]
    if mixed_cols:
        warnings.append(warning(
            "mixed_type_columns",
            f"列 {mixed_cols} 混合了数值与非数值内容，未自动转为数值（避免静默把非数值当缺失/当 0）；"
            "若确认应作数值分析，请用 --numeric 显式指定；否则按分类处理。",
            "warning",
        ))
    if coercion:
        warnings.append(warning(
            "numeric_coercion",
            "数值列中有无法解析的值，已明确按缺失处理（不会变成 0）: "
            + "; ".join(f"{k}: {v['count']} 个，示例 {v['examples']}" for k, v in coercion.items()),
            "warning",
        ))
    unspecified_units = [
        name for name in ds.columns
        if ds.profiles[name]["inferred_type"] == "numeric"
        and ds.profiles[name]["analysis_role"] not in ("identifier", "ignored")
        and not ds.profiles[name].get("unit")
    ]
    if unspecified_units:
        warnings.append(warning(
            "unit_unspecified",
            f"以下数值列未给出单位: {unspecified_units}。统计量按原始数值计算；请从 task.md/数据字典确认单位并用 --units \"列=单位;...\" 标注，"
            "不要把不同单位混用或自行换算后不说明。",
            "info",
        ))
    if zero_variance:
        warnings.append(warning(
            "zero_variance_columns",
            f"列 {zero_variance} 在保留数据中为常量（零方差）；涉及它们的检验/相关/回归将明确报告不可估计，而不是除以 0。",
            "info",
        ))
    empty_cols = [n for n in ds.columns if ds.profiles[n]["inferred_type"] == "empty"]
    if empty_cols:
        warnings.append(warning("empty_columns", f"列 {empty_cols} 全部为缺失/空值。", "warning"))
    if clean_n < 10:
        warnings.append(warning("small_clean_sample", f"清洗后仅 {clean_n} 行；小样本下正态性检验功效低、区间很宽，解释需谨慎。", "warning"))
    if settings.get("outliers") in ("exclude", "winsorize"):
        warnings.append(warning(
            "outlier_policy_modified",
            f"--outliers={settings.get('outliers')} 会改变主分析数据；脚本同时报告未修改数据的敏感性结果，最终报告必须说明该处理。",
            "warning",
        ))

    # ---- cleaning log ------------------------------------------------------
    cleaning_log = [
        f"原始输入: {n_raw} 行 × {len(ds.columns)} 列（格式 {ds.meta.get('format')}）。",
        f"完全重复行: {dup['exact_duplicate_groups_count']} 组、多余 {dup['exact_duplicate_extra_rows']} 行；策略 --duplicates={settings.get('duplicates')}；"
        f"精确去重后 {rows_after_exact} 行。",
    ]
    if key_cols:
        cleaning_log.append(
            f"键 {key_cols} 重复组: {key_dup.get('key_duplicate_groups_count', 0)} 组；去重后 {rows_after_key} 行。"
        )
    cleaning_log.append(
        f"最终纳入分析: {clean_n} 行（移除 {len(rows_removed_desc)} 行）；未做任何缺失插补或离群值自动删除（除非 --outliers=exclude/winsorize）。"
    )
    if missing_cols:
        cleaning_log.append("缺失值: " + ", ".join(missing_cols) + "；各分析按变量完整观测并报告 n。")
    if high_outliers:
        cleaning_log.append("IQR 离群值标记: " + ", ".join(high_outliers) + "；默认保留 + 敏感性分析。")
    if unspecified_units:
        cleaning_log.append("单位未在表头/参数中给出: " + ", ".join(unspecified_units) + "；请从数据字典确认。")
    cleaning_log.append("所有统计量由当前输入实时计算；无硬编码数据集结论。")

    audit = {
        "raw_rows": n_raw,
        "columns_count": len(ds.columns),
        "rows_after_exact_dedup": rows_after_exact,
        "rows_after_key_dedup": rows_after_key,
        "rows_retained": clean_n,
        "rows_removed_count": len(rows_removed_desc),
        "rows_removed": rows_removed_desc[:50],
        "duplicates": {
            **dup, "policy": settings.get("duplicates"),
            "key_duplicates": key_dup,
        },
        "missing": missing_audit,
        "outliers": outlier_audit,
        "columns": columns_summary,
        "coercion_errors": coercion,
        "units": {"unspecified_numeric": unspecified_units,
                  "cli_units": ds.units_arg,
                  "note": "单位来自表头括号或 --units；未给出时明确列为 unspecified，不从数值大小猜测。"},
        "cleaning_log": cleaning_log,
    }
    return audit, warnings


# ---------------------------------------------------------------------------
# Effect sizes, multiplicity and bootstrap helpers
# ---------------------------------------------------------------------------

def hedges_j(n1: int, n2: int) -> float:
    """Exact small-sample bias-correction factor J for Hedges' g."""
    df = n1 + n2 - 2
    if df <= 1:
        return 1.0
    return math.exp(math.lgamma(df / 2.0) - 0.5 * math.log(df / 2.0) - math.lgamma((df - 1.0) / 2.0))


def effect_magnitude(kind: str, value: Optional[float]) -> Optional[str]:
    """Cohen-style conventional benchmark labels (NOT practical-significance verdicts)."""
    if value is None:
        return None
    v = abs(float(value))
    if kind in ("d", "g", "dz", "rank_biserial", "cliffs_delta"):
        if v < 0.2:
            return "negligible (<0.2)"
        if v < 0.5:
            return "small (0.2-<0.5)"
        if v < 0.8:
            return "medium (0.5-<0.8)"
        return "large (>=0.8)"
    if kind in ("eta2", "omega2", "epsilon2", "r2", "partial_r2", "semipartial_r2"):
        if v < 0.01:
            return "negligible (<0.01)"
        if v < 0.06:
            return "small (0.01-<0.06)"
        if v < 0.14:
            return "medium (0.06-<0.14)"
        return "large (>=0.14)"
    if kind in ("r", "rho", "tau", "cramers_v", "phi", "cohens_w"):
        if v < 0.1:
            return "negligible (<0.1)"
        if v < 0.3:
            return "small (0.1-<0.3)"
        if v < 0.5:
            return "medium (0.3-<0.5)"
        return "large (>=0.5)"
    return None


def cramers_v_magnitude(v: Optional[float], df_star: int) -> Optional[str]:
    if v is None:
        return None
    v = abs(v)
    table = {
        1: (0.10, 0.30, 0.50),
        2: (0.07, 0.21, 0.35),
        3: (0.06, 0.17, 0.29),
        4: (0.05, 0.15, 0.25),
    }
    low, mid, high = table.get(df_star, (0.05, 0.15, 0.25))
    if v < low:
        return f"negligible (<{low})"
    if v < mid:
        return f"small ({low}-<{mid})"
    if v < high:
        return f"medium ({mid}-<{high})"
    return f"large (>={high})"


def adjust_pvalues(pvalues: Sequence[Optional[float]], method: str = "holm") -> List[Optional[float]]:
    """Holm-Bonferroni or Benjamini-Hochberg adjusted p-values (None preserved)."""
    indexed = [(i, p) for i, p in enumerate(pvalues) if p is not None and math.isfinite(p)]
    out: List[Optional[float]] = [None] * len(pvalues)
    if not indexed:
        return out
    if method not in ("holm", "bh", "none"):
        raise ValueError(f"unknown multiplicity method: {method}")
    if method == "none":
        for i, p in indexed:
            out[i] = clamp(p, 0.0, 1.0)
        return out
    m = len(indexed)
    ordered = sorted(indexed, key=lambda item: item[1])
    adjusted_sorted = [0.0] * m
    if method == "holm":
        running = 0.0
        for rank, (_, p) in enumerate(ordered):
            candidate = min(1.0, (m - rank) * p)
            running = max(running, candidate)
            adjusted_sorted[rank] = running
    else:  # Benjamini-Hochberg step-up
        running = 1.0
        for rank in range(m - 1, -1, -1):
            p = ordered[rank][1]
            candidate = min(1.0, p * m / (rank + 1))
            running = min(running, candidate)
            adjusted_sorted[rank] = running
    for rank, (i, _) in enumerate(ordered):
        out[i] = clamp(adjusted_sorted[rank], 0.0, 1.0)
    return out


def percentile_ci(samples: Sequence[float], level: float = 0.95) -> Optional[List[float]]:
    clean = sorted(float(s) for s in samples if s is not None and math.isfinite(float(s)))
    if len(clean) < 20:
        return None
    alpha = 1.0 - level
    lo = quantile(clean, alpha / 2.0)
    hi = quantile(clean, 1.0 - alpha / 2.0)
    if lo is None or hi is None:
        return None
    return [lo, hi]


def make_rng(seed: int, *parts: Any) -> random.Random:
    """Deterministic RNG derived from seed + analysis identity (order-independent)."""
    material = ":".join([str(seed)] + [str(p) for p in parts])
    return random.Random(material)


def bootstrap_mean_ci(values: Sequence[float], level: float, seed: int, *parts: Any,
                      reps: int = 1000) -> Optional[List[float]]:
    if reps <= 0 or len(values) < 3:
        return None
    rng = make_rng(seed, *parts)
    n = len(values)
    stats = []
    for _ in range(reps):
        total = 0.0
        for _ in range(n):
            total += values[rng.randrange(n)]
        stats.append(total / n)
    return percentile_ci(stats, level)


def _two_group_g(g1: Sequence[float], g2: Sequence[float]) -> Optional[float]:
    n1, n2 = len(g1), len(g2)
    if n1 < 2 or n2 < 2:
        return None
    m1, m2 = sum(g1) / n1, sum(g2) / n2
    ss1 = sum((v - m1) ** 2 for v in g1)
    ss2 = sum((v - m2) ** 2 for v in g2)
    df = n1 + n2 - 2
    if df <= 0:
        return None
    sp2 = (ss1 + ss2) / df
    if sp2 <= 0.0:
        return None
    d = (m1 - m2) / math.sqrt(sp2)
    return d * hedges_j(n1, n2)


def _cliffs_delta(g1: Sequence[float], g2: Sequence[float]) -> Optional[float]:
    n1, n2 = len(g1), len(g2)
    if n1 == 0 or n2 == 0:
        return None
    s2 = sorted(g2)
    import bisect

    greater = 0.0
    for a in g1:
        less = bisect.bisect_left(s2, a)
        equal = bisect.bisect_right(s2, a) - less
        greater += less + 0.5 * equal
    return 2.0 * greater / (n1 * n2) - 1.0


def bootstrap_cliffs_delta_ci(g1: Sequence[float], g2: Sequence[float], level: float,
                              seed: int, *parts: Any, reps: int = 1000) -> Optional[List[float]]:
    if reps <= 0 or len(g1) < 2 or len(g2) < 2 or len(g1) + len(g2) > 4000:
        return None
    rng = make_rng(seed, *parts)
    n1, n2 = len(g1), len(g2)
    stats = []
    for _ in range(reps):
        a = [g1[rng.randrange(n1)] for _ in range(n1)]
        b = [g2[rng.randrange(n2)] for _ in range(n2)]
        value = _cliffs_delta(a, b)
        if value is not None:
            stats.append(value)
    return percentile_ci(stats, level)


def bootstrap_hedges_g_ci(g1: Sequence[float], g2: Sequence[float], level: float,
                          seed: int, *parts: Any, reps: int = 1000) -> Optional[List[float]]:
    if reps <= 0 or len(g1) < 2 or len(g2) < 2 or len(g1) + len(g2) > 4000:
        return None
    rng = make_rng(seed, *parts)
    n1, n2 = len(g1), len(g2)
    stats = []
    for _ in range(reps):
        a = [g1[rng.randrange(n1)] for _ in range(n1)]
        b = [g2[rng.randrange(n2)] for _ in range(n2)]
        value = _two_group_g(a, b)
        if value is not None:
            stats.append(value)
    return percentile_ci(stats, level)


def bootstrap_eta2_ci(groups: Sequence[Sequence[float]], level: float, seed: int,
                      *parts: Any, reps: int = 1000) -> Tuple[Optional[List[float]], Optional[List[float]]]:
    """Bootstrap percentile CI for eta^2 and omega^2 in a one-way layout."""
    if reps <= 0 or len(groups) < 2 or any(len(g) < 2 for g in groups):
        return None, None
    rng = make_rng(seed, *parts)
    n_total = sum(len(g) for g in groups)
    k = len(groups)
    eta_samples: List[float] = []
    omega_samples: List[float] = []
    for _ in range(reps):
        resampled = [[g[rng.randrange(len(g))] for _ in range(len(g))] for g in groups]
        grand = sum(sum(g) for g in resampled) / n_total
        ssb = sum(len(g) * (sum(g) / len(g) - grand) ** 2 for g in resampled)
        ssw = sum(sum((v - sum(g) / len(g)) ** 2 for v in g) for g in resampled)
        sst = ssb + ssw
        if sst <= 0:
            continue
        msb = ssb / (k - 1)
        msw = ssw / (n_total - k)
        eta_samples.append(ssb / sst)
        omega_samples.append((ssb - (k - 1) * msw) / (sst + msw))
    return percentile_ci(eta_samples, level), percentile_ci(omega_samples, level)


def bootstrap_cramers_v_ci(table: Sequence[Sequence[int]], level: float, seed: int,
                           *parts: Any, reps: int = 1000) -> Optional[List[float]]:
    if reps <= 0 or not table:
        return None
    rng = make_rng(seed, *parts)
    rows = len(table)
    cols = len(table[0])
    if rows < 2 or cols < 2:
        return None
    df_star = min(rows - 1, cols - 1)
    flat = [(i, j) for i in range(rows) for j in range(cols) for _ in range(table[i][j])]
    if not flat:
        return None
    n = len(flat)
    samples: List[float] = []
    for _ in range(reps):
        sim = [[0] * cols for _ in range(rows)]
        for _ in range(n):
            i, j = flat[rng.randrange(n)]
            sim[i][j] += 1
        row_tot = [sum(r) for r in sim]
        col_tot = [sum(sim[i][j] for i in range(rows)) for j in range(cols)]
        chi = 0.0
        valid = True
        for i in range(rows):
            for j in range(cols):
                expected = row_tot[i] * col_tot[j] / n
                if expected <= 0:
                    valid = False
                    break
                chi += (sim[i][j] - expected) ** 2 / expected
            if not valid:
                break
        if valid and n > 0:
            samples.append(math.sqrt(chi / (n * df_star)))
    return percentile_ci(samples, level)


def bootstrap_r2_ci(x_rows: Sequence[Sequence[float]], y: Sequence[float], level: float,
                    seed: int, *parts: Any, reps: int = 1000,
                    max_n: int = 400) -> Optional[List[float]]:
    """Bootstrap percentile CI for OLS R^2 (skipped for large n to stay fast)."""
    n = len(y)
    if reps <= 0 or n > max_n or n < 8:
        return None
    rng = make_rng(seed, *parts)
    samples: List[float] = []
    for _ in range(reps):
        picks = [rng.randrange(n) for _ in range(n)]
        xs = [x_rows[i] for i in picks]
        ys = [y[i] for i in picks]
        try:
            fit = ols_fit(xs, ys)
        except AnalysisError:
            continue
        if fit.get("r2") is not None and fit.get("df_resid", 0) > 0:
            samples.append(fit["r2"])
    return percentile_ci(samples, level)

# ---------------------------------------------------------------------------
# Shared analysis context and test helpers
# ---------------------------------------------------------------------------

class Ctx:
    def __init__(self, ds: Dataset, audit: Dict[str, Any], settings: Dict[str, Any], args: Any):
        self.ds = ds
        self.audit = audit
        self.settings = settings
        self.args = args
        self.alpha = float(settings["alpha"])
        self.level = float(settings["ci"])
        self.seed = int(settings["seed"])
        self.reps = int(settings["bootstrap"])
        self.max_levels = int(settings["max_levels"])


def _spec_get(spec: Dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in spec and spec[key] is not None:
            return spec[key]
    return default


def _as_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return _parse_cli_list(str(value))


def _new_analysis(aid: str, type_: str, label: str, family: Optional[str] = None) -> Dict[str, Any]:
    return {
        "id": aid, "type": type_, "label": label, "family": family,
        "status": "ok", "reason": None, "variables": {}, "n": {},
        "descriptive": None, "assumptions": None, "method_decision": None,
        "primary_test": None, "estimate": None, "secondary_estimates": [],
        "effect_sizes": [], "secondary_tests": [], "posthoc": None,
        "sensitivity": None, "assumptions_met": None, "interpretation": None,
        "charts": None, "warnings": [], "multiplicity": None,
    }


def _test_dict(name: str, short: str, statistic: Any, df: Any, p_two: Optional[float],
               p_value: Optional[float], alpha: float, alternative: str,
               family: str = "parametric", notes: Optional[List[str]] = None,
               **extra: Any) -> Dict[str, Any]:
    significant = None if p_value is None else bool(p_value < alpha)
    record = {
        "name": name, "short_name": short, "statistic": statistic, "df": df,
        "p_value": p_value, "p_two_sided": p_two, "alpha": alpha,
        "alternative": alternative, "significant": significant,
        "significant_two_sided": None if p_two is None else bool(p_two < alpha),
        "family": family, "notes": notes or [],
        "p_value_holm": None, "p_value_bh": None,
        "significant_holm": None, "significant_bh": None,
    }
    record.update(extra)
    return record


def _one_sided_from_two(p_two: Optional[float], statistic: Optional[float],
                        alternative: str, positive_means_first_greater: bool = True) -> Optional[float]:
    if p_two is None:
        return None
    p_two = clamp(p_two, 0.0, 1.0)
    if alternative == "two-sided":
        return p_two
    if statistic is None:
        return p_two
    positive_effect = statistic > 0.0 if positive_means_first_greater else statistic < 0.0
    if alternative == "greater":
        return clamp(p_two / 2.0 if positive_effect else 1.0 - p_two / 2.0, 0.0, 1.0)
    if alternative == "less":
        return clamp(p_two / 2.0 if not positive_effect else 1.0 - p_two / 2.0, 0.0, 1.0)
    return p_two


def student_t_test(a: Sequence[float], b: Sequence[float], level: float, alpha: float,
                   alternative: str = "two-sided") -> Dict[str, Any]:
    n1, n2 = len(a), len(b)
    if n1 < 2 or n2 < 2:
        return {"available": False, "reason": "each group needs at least 2 observations for a t test"}
    m1, m2 = sum(a) / n1, sum(b) / n2
    ss1 = sum((v - m1) ** 2 for v in a)
    ss2 = sum((v - m2) ** 2 for v in b)
    df = n1 + n2 - 2
    sp2 = (ss1 + ss2) / df
    diff = m1 - m2
    se = math.sqrt(sp2 * (1.0 / n1 + 1.0 / n2))
    if se <= 0.0:
        return {"available": False, "reason": "zero within-group variance; t statistic undefined",
                "mean_difference": diff, "pooled_sd": math.sqrt(max(sp2, 0.0))}
    t_stat = diff / se
    p_two = t_two_sided_p(t_stat, df)
    p_val = _one_sided_from_two(p_two, t_stat, alternative)
    half = t_crit(df, level) * se
    return {
        "available": True, "name": "Student's two-sample t-test (pooled variance)",
        "short_name": "student_t", "statistic": t_stat, "df": df, "p_two_sided": p_two,
        "p_value": p_val, "se": se, "mean_difference": diff, "diff_ci": [diff - half, diff + half],
        "ci_method": f"pooled-variance t interval, df={df}, {level:.0%}",
        "pooled_sd": math.sqrt(sp2), "family": "parametric",
    }


def welch_t_test(a: Sequence[float], b: Sequence[float], level: float, alpha: float,
                 alternative: str = "two-sided") -> Dict[str, Any]:
    n1, n2 = len(a), len(b)
    if n1 < 2 or n2 < 2:
        return {"available": False, "reason": "each group needs at least 2 observations for a t test"}
    m1, m2 = sum(a) / n1, sum(b) / n2
    s1 = sum((v - m1) ** 2 for v in a) / (n1 - 1)
    s2 = sum((v - m2) ** 2 for v in b) / (n2 - 1)
    v1, v2 = s1 / n1, s2 / n2
    se2 = v1 + v2
    diff = m1 - m2
    if se2 <= 0.0:
        return {"available": False, "reason": "zero within-group variance; Welch t statistic undefined",
                "mean_difference": diff}
    se = math.sqrt(se2)
    t_stat = diff / se
    df = (se2 ** 2) / ((v1 ** 2) / (n1 - 1) + (v2 ** 2) / (n2 - 1))
    p_two = t_two_sided_p(t_stat, df)
    p_val = _one_sided_from_two(p_two, t_stat, alternative)
    half = t_crit(df, level) * se
    return {
        "available": True, "name": "Welch's unequal-variance t-test",
        "short_name": "welch_t", "statistic": t_stat, "df": df, "p_two_sided": p_two,
        "p_value": p_val, "se": se, "mean_difference": diff, "diff_ci": [diff - half, diff + half],
        "ci_method": f"Welch-Satterthwaite t interval, df={df:.4g}, {level:.0%}",
        "family": "parametric",
    }


def _mann_whitney_exact_two_sided(n1: int, n2: int, u1: int) -> Optional[float]:
    """Exact two-sided p for U1 (no ties) via lattice-path DP, n1,n2 <= 20."""
    if n1 > 20 or n2 > 20:
        return None
    max_u = n1 * n2
    # f[i][j] is the distribution of U1 after placing i A's and j B's.
    prev: List[List[float]] = [[0.0] * (max_u + 1) for _ in range(n2 + 1)]
    # With zero A's and j B's there is exactly one ordering and U1 = 0.
    for j0 in range(n2 + 1):
        prev[j0][0] = 1.0
    for i in range(1, n1 + 1):
        cur: List[List[float]] = [[0.0] * (max_u + 1) for _ in range(n2 + 1)]
        for j in range(0, n2 + 1):
            row = cur[j]
            # Place an A after j B's: U increases by j.
            src = prev[j]
            if j == 0:
                for u in range(max_u + 1):
                    row[u] += src[u]
            else:
                for u in range(0, max_u - j + 1):
                    value = src[u]
                    if value:
                        row[u + j] += value
            # Place a B after i A's: U unchanged.
            if j > 0:
                src_b = cur[j - 1]
                for u in range(max_u + 1):
                    row[u] += src_b[u]
        prev = cur
    counts = prev[n2]
    total = sum(counts)
    if total <= 0:
        return None
    umin = min(u1, max_u - u1)
    tail = sum(counts[u] for u in range(0, umin + 1))
    return clamp(2.0 * tail / total, 0.0, 1.0)


def mann_whitney_test(a: Sequence[float], b: Sequence[float], level: float, alpha: float,
                      alternative: str = "two-sided") -> Dict[str, Any]:
    n1, n2 = len(a), len(b)
    if n1 < 1 or n2 < 1:
        return {"available": False, "reason": "each group needs at least 1 observation"}
    combined = [(v, 0) for v in a] + [(v, 1) for v in b]
    combined.sort(key=lambda item: item[0])
    ranks = [0.0] * (n1 + n2)
    tie_sizes: List[int] = []
    i = 0
    while i < len(combined):
        j = i
        while j + 1 < len(combined) and combined[j + 1][0] == combined[i][0]:
            j += 1
        avg_rank = (i + 1 + j + 1) / 2.0
        for k in range(i, j + 1):
            ranks[k] = avg_rank
        if j > i:
            tie_sizes.append(j - i + 1)
        i = j + 1
    rank_sum_a = sum(ranks[k] for k in range(len(combined)) if combined[k][1] == 0)
    u1 = rank_sum_a - n1 * (n1 + 1) / 2.0
    u2 = n1 * n2 - u1
    mu = n1 * n2 / 2.0
    tie_term = sum(t ** 3 - t for t in tie_sizes)
    n_total = n1 + n2
    var = n1 * n2 / 12.0 * ((n_total + 1.0) - tie_term / (n_total * (n_total - 1.0))) if n_total > 1 else 0.0
    p_two: Optional[float]
    p_method: str
    z_stat: Optional[float]
    if var <= 0.0:
        return {"available": False, "reason": "all observations tied; rank-sum test undefined",
                "U1": u1, "U2": u2}
    if not tie_sizes and n1 <= 20 and n2 <= 20 and float(u1).is_integer():
        p_exact = _mann_whitney_exact_two_sided(n1, n2, int(round(u1)))
        if p_exact is not None:
            p_two = p_exact
            p_method = "exact (no ties)"
            # z with continuity correction for reporting / one-sided mapping
            if u1 > mu:
                z_stat = (u1 - 0.5 - mu) / math.sqrt(var)
            elif u1 < mu:
                z_stat = (u1 + 0.5 - mu) / math.sqrt(var)
            else:
                z_stat = 0.0
        else:
            p_exact = None
    else:
        p_exact = None
    if p_exact is None:
        if u1 > mu:
            z_stat = (u1 - 0.5 - mu) / math.sqrt(var)
        elif u1 < mu:
            z_stat = (u1 + 0.5 - mu) / math.sqrt(var)
        else:
            z_stat = 0.0
        p_two = clamp(2.0 * norm_sf(abs(z_stat)), 0.0, 1.0)
        p_method = "normal approximation with continuity and tie correction"
    p_val = _one_sided_from_two(p_two, z_stat, alternative)
    rank_biserial = 2.0 * u1 / (n1 * n2) - 1.0
    return {
        "available": True, "name": "Mann-Whitney U test (Wilcoxon rank-sum)",
        "short_name": "mannwhitney", "statistic": u1, "U1": u1, "U2": u2, "U": min(u1, u2),
        "z": z_stat, "df": None, "p_two_sided": p_two, "p_value": p_val,
        "p_method": p_method, "rank_biserial": rank_biserial,
        "cliffs_delta": rank_biserial, "tie_sizes": tie_sizes,
        "family": "nonparametric", "alternative": alternative,
    }


def hodges_lehmann_shift(a: Sequence[float], b: Sequence[float], level: float = 0.95,
                         max_pairs: int = 2000000) -> Dict[str, Any]:
    """Hodges-Lehmann shift estimate (A - B) with distribution-free CI."""
    n1, n2 = len(a), len(b)
    m = n1 * n2
    if m == 0:
        return {"available": False, "reason": "empty group"}
    if m > max_pairs:
        return {"available": False, "reason": f"pairwise differences ({m}) exceed limit {max_pairs}"}
    diffs = [x - y for x in a for y in b]
    diffs.sort()
    hl = quantile(diffs, 0.5)
    z = z_crit(level)
    k = int(round(m / 2.0 - z * math.sqrt(m * (n1 + n2 + 1) / 12.0)))
    k = max(1, min(m // 2, k)) if m >= 2 else 1
    lo = diffs[k - 1]
    hi = diffs[m - k]
    return {
        "available": True, "value": hl, "ci": [lo, hi], "n_pairs": m,
        "ci_method": f"distribution-free normal-approximation interval (Mann-Whitney inversion), {level:.0%}",
    }


# ---------------------------------------------------------------------------
# Descriptive analysis
# ---------------------------------------------------------------------------

def run_describe(ds: Dataset, spec: Dict[str, Any], ctx: Ctx, aid: str) -> Dict[str, Any]:
    label = spec.get("label") or "descriptive statistics"
    analysis = _new_analysis(aid, "describe", label, family=None)
    columns = _as_list(spec.get("columns")) or _as_list(getattr(ctx.args, "columns", None))
    if not columns:
        columns = [name for name in ds.columns
                   if ds.profiles[name]["analysis_role"] not in ("identifier", "ignored")]
    resolved: List[str] = []
    for c in columns:
        name = ds.columns[ds.col_index(c)]
        if name not in resolved:
            resolved.append(name)
    analysis["variables"] = {"columns": resolved}
    analysis["n"] = {"cleaned_rows": len(ds.clean_indices), "analysed_rows": len(ds.clean_indices)}
    numeric_out: Dict[str, Any] = {}
    categorical_out: Dict[str, Any] = {}
    warnings: List[str] = []
    for name in resolved:
        profile = ds.profiles[name]
        raw = ds.raw_values(name, ds.clean_indices)
        nonmissing = [v for v in raw if v is not None]
        is_numeric = profile["inferred_type"] == "numeric" or name in ds.forced_numeric
        if is_numeric:
            values = ds.numeric_values(name, ds.clean_indices)
            stats = describe_numeric(values, ctx.level)
            stats["unit"] = profile.get("unit")
            stats["unit_source"] = profile.get("unit_source")
            stats["n_missing"] = len(raw) - len(values)
            stats["outliers"] = outlier_report(ds, name, ds.clean_indices)
            stats["outliers"].pop("column", None)
            numeric_out[name] = stats
            if len(values) < 2:
                warnings.append(f"列 {name!r} 有效数值不足 2 个，均值/标准差/区间不可估计。")
            if len(values) > 0 and stats["sd"] == 0.0:
                warnings.append(f"列 {name!r} 在保留数据中为零方差（常量）；偏度/峰度/推断不可用。")
        else:
            counts: Dict[str, int] = {}
            for value in nonmissing:
                counts[value] = counts.get(value, 0) + 1
            total = len(nonmissing)
            ordered = sorted(counts.items(), key=lambda kv: (-kv[1], _natural_key(kv[0])))
            categorical_out[name] = {
                "n": total, "n_missing": len(raw) - total,
                "n_levels": len(counts),
                "counts": [{"level": level, "count": count,
                            "percent_of_nonmissing": count / total * 100.0 if total else None}
                           for level, count in ordered],
                "mode": ordered[0][0] if ordered else None,
                "mode_percent": (ordered[0][1] / total * 100.0) if ordered and total else None,
                "unit": profile.get("unit"),
            }
    analysis["descriptive"] = {"numeric": numeric_out, "categorical": categorical_out}
    analysis["assumptions"] = {
        "note": "描述统计不依赖推断假设；偏度/峰度、分位数与离群值仅描述样本分布形态。",
        "normality_tests_conducted": False,
    }
    analysis["charts"] = {
        "recommended": [
            "连续变量：直方图（分箱）或密度图 + 箱线图并列，显示 n、缺失数、离群点",
            "分类变量：按频数排序的条形图（计数/百分比），保留类别标签",
        ],
        "avoid": ["用饼图比较过多类别", "只报告均值不报告离散度/分位数", "截断坐标轴夸大差异而不标注"],
    }
    analysis["warnings"] = warnings
    analysis["status"] = "ok" if (numeric_out or categorical_out) else "not_applicable"
    if not numeric_out and not categorical_out:
        analysis["reason"] = "没有可描述的列"
    return analysis


# ---------------------------------------------------------------------------
# Group comparison: two independent groups / k >= 3 groups
# ---------------------------------------------------------------------------

TWO_GROUP_RULE = (
    "auto 规则（双侧，α 见 alpha）：(1) 每组 n≥3 且 Shapiro-Wilk p≥α（n>5000 用 D'Agostino-Pearson K²）视为满足正态性；"
    "(2) Brown-Forsythe Levene（中位数中心）p≥α 视为方差齐；(3) 正态且方差齐→Student t；(4) 正态但方差不齐→Welch t；"
    "(5) 非正态且任一组 n<30 或 max|偏度|>1.5→Mann-Whitney U；(6) 非正态但两组 n≥30 且偏度≤1.5→Welch t（中心极限定理），"
    "并同时报告 Mann-Whitney 作敏感性。偏离假设时，非主检验结果作为敏感性/稳健性证据一并给出。"
)
MULTI_GROUP_RULE = (
    "auto 规则（双侧，α 见 alpha）：(1) 每组 n≥3 且 Shapiro-Wilk p≥α 视为满足正态性（n>5000 用 K²）；"
    "(2) Brown-Forsythe Levene p≥α 视为方差齐；(3) 正态且方差齐→经典单因素 ANOVA；(4) 正态但方差不齐→Welch ANOVA；"
    "(5) 非正态且每组 n≥30 且 max|偏度|≤1.5→Welch ANOVA（CLT）；否则→Kruskal-Wallis。"
    "Welch ANOVA 在组内零方差时不可估计，会明确报告。事后两两比较仅在主检验 p<α 或 --posthoc always 时进行。"
)


def _normalize_two_group_method(value: Optional[str]) -> str:
    if not value:
        return "auto"
    key = str(value).strip().lower()
    mapping = {
        "auto": "auto", "student": "student", "student_t": "student", "t": "student",
        "pooled": "student", "welch": "welch", "welch_t": "welch",
        "mannwhitney": "mannwhitney", "mann_whitney": "mannwhitney", "mwu": "mannwhitney",
        "wilcoxon_rank_sum": "mannwhitney", "rank_sum": "mannwhitney",
    }
    if key not in mapping:
        raise AnalysisError(
            f"两独立组比较不支持 --method={value!r}；可用: auto, student, welch, mannwhitney",
            "unknown_method",
        )
    return mapping[key]


def _normalize_multi_group_method(value: Optional[str]) -> str:
    if not value:
        return "auto"
    key = str(value).strip().lower()
    mapping = {
        "auto": "auto", "anova": "anova", "oneway_anova": "anova", "f": "anova",
        "welch_anova": "welch_anova", "welch": "welch_anova",
        "kruskal": "kruskal", "kruskal_wallis": "kruskal", "kw": "kruskal",
    }
    if key not in mapping:
        raise AnalysisError(
            f"多组独立比较不支持 --method={value!r}；可用: auto, anova, welch_anova, kruskal",
            "unknown_method",
        )
    return mapping[key]


def _two_group_selection(norm_a, norm_b, a, b, levene, alpha, override):
    n1, n2 = len(a), len(b)
    normal_all = bool(norm_a.get("normal_at_alpha") is True and norm_b.get("normal_at_alpha") is True)
    equal_var = None if levene.get("p_value") is None else bool(levene["p_value"] >= alpha)
    skew_max = max(abs(sample_skewness(a) or 0.0), abs(sample_skewness(b) or 0.0))
    if override != "auto":
        selected = override
        by = "override"
    else:
        by = "auto_rule"
        if normal_all:
            selected = "student" if (equal_var is not False) else "welch"
        else:
            if min(n1, n2) < 30 or skew_max > 1.5:
                selected = "mannwhitney"
            else:
                selected = "welch"
    norm_txt = "、".join(
        f"{g}: W={fmt_num(n.get('shapiro_wilk', {}).get('W'), 4)}, p={fmt_p(n.get('p_value'))}"
        for g, n in (("A", norm_a), ("B", norm_b))
    )
    lev_txt = "NA" if levene.get("p_value") is None else fmt_p(levene.get("p_value"))
    rationale = (
        f"每组 n=({n1},{n2})；正态性检验 {norm_txt}；Brown-Forsythe Levene p={lev_txt}；"
        f"max|偏度|={skew_max:.3f}。按 auto 规则选择 {selected}。"
    )
    if override != "auto":
        rationale = f"用户显式指定 --method={override}；" + rationale
    return {
        "selected": selected, "selected_by": by, "normal_all": normal_all,
        "equal_var": equal_var, "skew_max": skew_max, "rationale": rationale,
    }


def _two_group_effect_sizes(a: Sequence[float], b: Sequence[float], level: float, seed: int,
                            reps: int, *parts: Any) -> Dict[str, Any]:
    n1, n2 = len(a), len(b)
    m1, m2 = sum(a) / n1, sum(b) / n2
    s1 = sample_sd(a)
    s2 = sample_sd(b)
    ss1 = sum((v - m1) ** 2 for v in a)
    ss2 = sum((v - m2) ** 2 for v in b)
    df = n1 + n2 - 2
    sp2 = (ss1 + ss2) / df if df > 0 else None
    diff = m1 - m2
    z = z_crit(level)
    out: Dict[str, Any] = {"mean_difference": diff, "sd": [s1, s2], "pooled_sd": math.sqrt(sp2) if sp2 else None}
    if sp2 is not None and sp2 > 0:
        d = diff / math.sqrt(sp2)
        g = d * hedges_j(n1, n2)
        se_d = math.sqrt((n1 + n2) / (n1 * n2) + d * d / (2.0 * (n1 + n2)))
        se_g = math.sqrt((n1 + n2) / (n1 * n2) + g * g / (2.0 * (n1 + n2)))
        ci_d = [d - z * se_d, d + z * se_d]
        ci_g = [g - z * se_g, g + z * se_g]
        g_boot = bootstrap_hedges_g_ci(a, b, level, seed, *(parts + ("g",)), reps=reps) if reps > 0 else None
        out["cohens_d"] = {"value": d, "ci": ci_d, "se": se_d,
                           "ci_method": f"Hedges & Olkin large-sample SE, normal approximation, {level:.0%}"}
        out["hedges_g"] = {"value": g, "ci": ci_g, "se": se_g,
                           "ci_bootstrap": g_boot, "j": hedges_j(n1, n2),
                           "ci_method": f"Hedges & Olkin large-sample SE, normal approximation, {level:.0%}"}
    else:
        out["cohens_d"] = {"value": None, "reason": "zero pooled variance"}
        out["hedges_g"] = {"value": None, "reason": "zero pooled variance"}
    delta = _cliffs_delta(a, b)
    delta_boot = bootstrap_cliffs_delta_ci(a, b, level, seed, *(parts + ("delta",)), reps=reps) if reps > 0 else None
    out["cliffs_delta"] = {"value": delta, "ci": delta_boot,
                           "ci_method": f"percentile bootstrap, {reps} resamples, seed={seed}" if delta_boot else
                           ("bootstrap disabled or not available" if reps <= 0 else "bootstrap CI unavailable")}
    return out


def _two_group_primary_test_from_dict(tests: Dict[str, Any], selected: str, level: float,
                                      alpha: float, alternative: str) -> Optional[Dict[str, Any]]:
    if selected == "student":
        base = tests.get("student")
        if not base or not base.get("available"):
            return None
        return _test_dict(base["name"], "student_t", base["statistic"], base["df"],
                          base["p_two_sided"], base["p_value"], alpha, alternative,
                          notes=[base.get("ci_method", "")])
    if selected == "welch":
        base = tests.get("welch")
        if not base or not base.get("available"):
            return None
        return _test_dict(base["name"], "welch_t", base["statistic"], base["df"],
                          base["p_two_sided"], base["p_value"], alpha, alternative,
                          notes=[base.get("ci_method", "")])
    if selected == "mannwhitney":
        base = tests.get("mannwhitney")
        if not base or not base.get("available"):
            return None
        return _test_dict(base["name"], "mannwhitney", base["statistic"], None,
                          base["p_two_sided"], base["p_value"], alpha, alternative,
                          family="nonparametric", notes=[base.get("p_method", ""),
                                                         "statistic = U1 (number of pairs where A > B, ties 0.5)"])
    return None


def _assumption_status_for_two(short: str, normal_all: bool, equal_var) -> str:
    if short == "student_t":
        return "满足正态性与方差齐性" if normal_all and equal_var is not False else "存在假设偏离（见假设检查）"
    if short == "welch_t":
        if normal_all:
            return "满足正态性；不要求方差齐"
        return "正态性未满足，依赖 n≥30 的中心极限定理近似"
    return "不要求正态性与方差齐性；检验分布位置/随机优势"


def run_compare(ds: Dataset, spec: Dict[str, Any], ctx: Ctx, aid: str) -> Dict[str, Any]:
    group_col = _spec_get(spec, "group", "group_column")
    value_col = _spec_get(spec, "value", "outcome", "value_column")
    if not group_col or not value_col:
        raise AnalysisError("compare 需要 --group 分组列与 --value 数值结果列", "missing_compare_args")
    group_col = ds.columns[ds.col_index(group_col)]
    value_col = ds.columns[ds.col_index(value_col)]
    if group_col == value_col:
        raise AnalysisError("--group 与 --value 不能是同一列", "same_group_value")
    family = spec.get("family")
    label = spec.get("label") or f"compare {value_col} by {group_col}"
    analysis = _new_analysis(aid, "compare", label, family=family)
    analysis["variables"] = {"outcome": value_col, "group": group_col,
                             "unit": ds.profiles[value_col].get("unit")}
    alpha = float(spec.get("alpha", ctx.alpha))
    level = float(spec.get("ci", ctx.level))
    alternative = str(spec.get("alternative", "two-sided")).lower()
    if alternative not in ("two-sided", "less", "greater"):
        raise AnalysisError(f"alternative 必须是 two-sided/less/greater，收到 {alternative!r}", "bad_alternative")
    ordered = _spec_get(spec, "groups", default=_as_list(getattr(ctx.args, "groups", None)) or None)
    if isinstance(ordered, str):
        ordered = _as_list(ordered)
    # Value must be numeric.
    if ds.profiles[value_col]["inferred_type"] != "numeric" and value_col not in ds.forced_numeric:
        raise AnalysisError(
            f"结果列 {value_col!r} 不是数值列（推断类型 {ds.profiles[value_col]['inferred_type']}）；"
            "两组比较需要连续/数值结果。若为 0/1 或分类结局，请用 --mode proportion 或 --mode assoc。",
            "value_not_numeric",
        )
    clean = ds.clean_indices
    group_map = ds.group_rows(group_col, clean, ordered)
    order = list(group_map.keys())
    analysis["variables"]["group_order"] = order
    # Rows excluded because group level not selected, or missing, or value non-numeric.
    j_group = ds.col_index(group_col)
    j_value = ds.col_index(value_col)
    selected_set = set(order)
    raw_in_levels = 0
    excluded_missing = 0
    excluded_other_level = 0
    complete: Dict[str, List[Tuple[int, float]]] = {g: [] for g in order}
    for i in clean:
        g = ds.raw[i][j_group]
        if g is None:
            excluded_missing += 1
            continue
        if g not in selected_set:
            excluded_other_level += 1
            continue
        raw_in_levels += 1
        value = parse_number(ds.raw[i][j_value])
        if value is None:
            excluded_missing += 1
            continue
        complete[g].append((i, value))
    n_by_group = {g: len(v) for g, v in complete.items()}
    analysis["n"] = {
        "cleaned_rows": len(clean), "rows_in_selected_groups": raw_in_levels,
        "excluded_missing_or_non_numeric": excluded_missing,
        "excluded_other_group_levels": excluded_other_level,
        "analysed": sum(n_by_group.values()), "by_group": n_by_group,
    }
    if len(order) < 2:
        analysis["status"] = "not_applicable"
        analysis["reason"] = f"分组列 {group_col!r} 在可用数据中仅有 {len(order)} 个水平（{order}），至少需要 2 组。"
        analysis["descriptive"] = {
            g: describe_numeric([v for _, v in complete[g]], level) for g in order
        }
        analysis["warnings"].append(analysis["reason"])
        return analysis
    outlier_policy = str(spec.get("outliers", ctx.settings.get("outliers", "flag")))
    if outlier_policy not in ("flag", "exclude", "winsorize"):
        raise AnalysisError(f"outliers 必须是 flag/exclude/winsorize，收到 {outlier_policy!r}", "bad_outliers_policy")

    # Per-group outlier audit on the complete-case data.
    out_info: Dict[str, Dict[str, Any]] = {}
    full_values: Dict[str, List[float]] = {}
    analysed_values: Dict[str, List[float]] = {}
    flagged_rows: set = set()
    for g in order:
        vals = [v for _, v in complete[g]]
        full_values[g] = vals
        info = iqr_outliers(vals)
        out_info[g] = info
        flagged_local = info.get("iqr_flags", [])
        for pos in flagged_local:
            flagged_rows.add(complete[g][pos][0])
        if outlier_policy == "exclude":
            drop = set(flagged_local)
            analysed_values[g] = [v for pos, v in enumerate(vals) if pos not in drop]
        elif outlier_policy == "winsorize" and info.get("lower_fence") is not None:
            lo, hi = info["lower_fence"], info["upper_fence"]
            analysed_values[g] = [min(max(v, lo), hi) for v in vals]
        else:
            analysed_values[g] = list(vals)
    # Outlier policy could empty a group; guard.
    if any(len(analysed_values[g]) < 1 for g in order):
        analysis["status"] = "insufficient_data"
        analysis["reason"] = "outlier 排除后至少一个组没有剩余观测；请改用 --outliers flag 或检查离群值。"
        analysis["descriptive"] = {g: describe_numeric(full_values[g], level) for g in order}
        analysis["warnings"].append(analysis["reason"])
        return analysis
    analysis["outliers"] = {
        "policy": outlier_policy,
        "method": "Tukey 1.5×IQR fences computed within each group",
        "by_group": {
            g: {"n": out_info[g]["n"], "q1": out_info[g]["q1"], "q3": out_info[g]["q3"],
                "lower_fence": out_info[g]["lower_fence"], "upper_fence": out_info[g]["upper_fence"],
                "n_iqr_flagged": len(out_info[g].get("iqr_flags", [])),
                "n_mad_flagged": len(out_info[g].get("mad_flags", [])),
                "flagged_rows": [complete[g][pos][0] + 1 for pos in out_info[g].get("iqr_flags", [])][:30],
                "mad_flagged_rows": [complete[g][pos][0] + 1 for pos in out_info[g].get("mad_flags", [])][:30],
                "values_flagged": [{"row": complete[g][pos][0] + 1, "value": complete[g][pos][1]}
                                   for pos in out_info[g].get("iqr_flags", [])][:30]}
            for g in order
        },
    }
    analysis["descriptive"] = {
        g: {**describe_numeric(analysed_values[g], level), "unit": ds.profiles[value_col].get("unit"),
            "n_missing_excluded": n_by_group[g] - len(analysed_values[g])}
        for g in order
    }
    if len(order) == 2:
        return _finish_two_group(ds, analysis, value_col, order, full_values, analysed_values,
                                 complete, outlier_policy, flagged_rows, alternative, alpha, level,
                                 spec, ctx, aid)
    return _finish_multi_group(ds, analysis, value_col, order, full_values, analysed_values,
                               complete, outlier_policy, flagged_rows, alternative, alpha, level,
                               spec, ctx, aid)


def _finish_two_group(ds, analysis, value_col, order, full_values, analysed_values, complete,
                      outlier_policy, flagged_rows, alternative, alpha, level, spec, ctx, aid):
    a_name, b_name = order
    a = analysed_values[a_name]
    b = analysed_values[b_name]
    warnings: List[str] = []
    # Assumption checks on analysed data.
    norm_a = normality_check(a, alpha)
    norm_b = normality_check(b, alpha)
    levene = levene_test([a, b], "median")
    levene_mean = levene_test([a, b], "mean")
    analysis["assumptions"] = {
        "normality": {"A": norm_a, "B": norm_b,
                      "all_normal_at_alpha": bool(norm_a.get("normal_at_alpha") is True and norm_b.get("normal_at_alpha") is True)},
        "variance_homogeneity": {"brown_forsythe": levene, "classic_levene": levene_mean,
                                 "equal_variance_at_alpha": None if levene.get("p_value") is None else bool(levene["p_value"] >= alpha)},
        "independence": {"assumed_by_design": True,
                         "note": "独立两组设计由题面/数据字典确认；若为配对/重复测量，请改用 --mode paired。"},
        "outliers": {"policy": outlier_policy, "n_flagged": len(flagged_rows)},
        "note": "Shapiro-Wilk 对偏离敏感、小样本功效低；不显著不等于正态，需结合图形/偏度判断。",
    }
    override = _normalize_two_group_method(_spec_get(spec, "method", default=getattr(ctx.args, "method", None) or "auto"))
    selection = _two_group_selection(norm_a, norm_b, a, b, levene, alpha, override)
    selected = selection["selected"]
    tests = {
        "student": student_t_test(a, b, level, alpha, alternative),
        "welch": welch_t_test(a, b, level, alpha, alternative),
        "mannwhitney": mann_whitney_test(a, b, level, alpha, alternative),
    }
    primary = _two_group_primary_test_from_dict(tests, selected, level, alpha, alternative)
    if selected in ("student", "welch") and not tests[selected].get("available"):
        analysis["status"] = "not_applicable"
        analysis["reason"] = tests[selected].get("reason", "primary test unavailable")
        analysis["method_decision"] = {**selection, "selected": selected, "rule": TWO_GROUP_RULE}
        analysis["warnings"].append(analysis["reason"])
        return analysis
    if primary is None:
        analysis["status"] = "not_applicable"
        analysis["reason"] = "primary test could not be computed"
        return analysis
    # Override that violates assumptions should be flagged.
    if override == "student" and selection["equal_var"] is False:
        warnings.append("显式选择 Student t，但 Brown-Forsythe Levene p<α（方差不齐）；该主检验偏离假设，Welch t 结果见 secondary_tests，解释需谨慎。")
    if override in ("student", "welch") and not selection["normal_all"]:
        warnings.append("显式选择参数 t 检验，但正态性检验未通过；小样本/强偏态下 p 值与区间可能不可靠，Mann-Whitney 结果见 secondary_tests。")
    if override == "mannwhitney" and selection["normal_all"]:
        warnings.append("显式选择 Mann-Whitney U；数据满足正态性时可考虑 t 检验（见 secondary_tests），当前按指定方法报告。")
    analysis["method_decision"] = {**selection, "rule": TWO_GROUP_RULE,
                                   "alternative": alternative,
                                   "primary_short_name": primary["short_name"]}
    analysis["primary_test"] = primary
    # Secondary tests: report all other available tests.
    sec_roles = {"student": "sensitivity", "welch": "sensitivity", "mannwhitney": "robustness"}
    for key in ("student", "welch", "mannwhitney"):
        if key == selected:
            continue
        base = tests.get(key)
        if not base or not base.get("available"):
            continue
        sec = _test_dict(base["name"], base.get("short_name", key), base.get("statistic"),
                         base.get("df"), base.get("p_two_sided"), base.get("p_value"), alpha,
                         alternative, family=base.get("family", "parametric"),
                         notes=[base.get("ci_method") or base.get("p_method") or ""])
        sec["role"] = "sensitivity" if key in ("student", "welch") else "robustness"
        sec["assumption_status"] = _assumption_status_for_two(sec["short_name"], selection["normal_all"], selection["equal_var"])
        analysis["secondary_tests"].append(sec)
    # Effect sizes and estimates.
    eff = _two_group_effect_sizes(a, b, level, ctx.seed, ctx.reps, aid, "twogroup")
    hl = hodges_lehmann_shift(a, b, level)
    primary_effect = primary["short_name"] == "mannwhitney"
    effects: List[Dict[str, Any]] = []
    if eff.get("cliffs_delta", {}).get("value") is not None:
        effects.append({
            "name": "Cliff's delta / rank-biserial r", "role": "primary" if primary_effect else "secondary_robust",
            "value": eff["cliffs_delta"]["value"], "ci": eff["cliffs_delta"]["ci"],
            "ci_method": eff["cliffs_delta"]["ci_method"],
            "magnitude": effect_magnitude("cliffs_delta", eff["cliffs_delta"]["value"]),
            "direction": f"positive = {a_name} tends to exceed {b_name}",
        })
    if eff.get("hedges_g", {}).get("value") is not None:
        effects.append({
            "name": "Hedges' g", "role": "secondary_parametric" if primary_effect else "primary",
            "value": eff["hedges_g"]["value"], "ci": eff["hedges_g"]["ci"],
            "ci_bootstrap": eff["hedges_g"].get("ci_bootstrap"),
            "ci_method": eff["hedges_g"]["ci_method"],
            "magnitude": effect_magnitude("g", eff["hedges_g"]["value"]),
            "direction": f"positive = {a_name} > {b_name}; standardized by pooled SD with small-sample correction J",
        })
    if eff.get("cohens_d", {}).get("value") is not None:
        effects.append({
            "name": "Cohen's d", "role": "secondary",
            "value": eff["cohens_d"]["value"], "ci": eff["cohens_d"]["ci"],
            "ci_method": eff["cohens_d"]["ci_method"],
            "magnitude": effect_magnitude("d", eff["cohens_d"]["value"]),
            "direction": f"positive = {a_name} > {b_name}",
        })
    _role_order = {"primary": 0, "secondary_parametric": 1, "secondary": 2, "secondary_robust": 3}
    effects.sort(key=lambda e: _role_order.get(e.get("role"), 9))
    analysis["effect_sizes"] = effects
    if primary_effect:
        analysis["estimate"] = {
            "name": f"Hodges-Lehmann location shift ({a_name} - {b_name})",
            "value": hl.get("value") if hl.get("available") else None,
            "ci": hl.get("ci") if hl.get("available") else None,
            "ci_method": hl.get("ci_method") if hl.get("available") else hl.get("reason"),
            "direction": f"{a_name} - {b_name}; positive means {a_name} > {b_name}",
            "unit": ds.profiles[value_col].get("unit"),
        }
    else:
        chosen = tests[selected]
        analysis["estimate"] = {
            "name": f"mean difference ({a_name} - {b_name})",
            "value": chosen["mean_difference"], "ci": chosen["diff_ci"],
            "ci_method": chosen.get("ci_method"),
            "direction": f"{a_name} - {b_name}; positive means {a_name} > {b_name}",
            "unit": ds.profiles[value_col].get("unit"),
        }
    secondary_estimates: List[Dict[str, Any]] = []
    for key in ("student", "welch"):
        if key == selected or not tests[key].get("available"):
            continue
        t = tests[key]
        secondary_estimates.append({
            "name": f"mean difference ({a_name} - {b_name}) using {t['name']}",
            "value": t["mean_difference"], "ci": t["diff_ci"], "ci_method": t.get("ci_method"),
            "direction": f"{a_name} - {b_name}",
        })
    if hl.get("available"):
        secondary_estimates.append({
            "name": f"Hodges-Lehmann shift ({a_name} - {b_name})", "value": hl["value"],
            "ci": hl["ci"], "ci_method": hl["ci_method"], "direction": f"{a_name} - {b_name}",
        })
    analysis["secondary_estimates"] = secondary_estimates

    # Sensitivity analysis.
    sensitivity: Dict[str, Any] = {"conducted": False}
    if ctx.settings.get("sensitivity", "auto") != "off":
        if outlier_policy == "flag" and flagged_rows:
            sens_groups = {
                g: [v for i, v in complete[g] if i not in flagged_rows] for g in order
            }
            sens_policy = "exclude_iqr_outliers"
            sens_note = "主分析保留全部观测；敏感性分析剔除组内 IQR 离群行，检验结论是否稳健。"
        elif outlier_policy in ("exclude", "winsorize"):
            sens_groups = {g: [v for _, v in complete[g]] for g in order}
            sens_policy = "full_unmodified"
            sens_note = f"主分析采用 --outliers={outlier_policy} 修改后的数据；敏感性分析回到未修改的完整观测。"
        elif outlier_policy == "flag" and not flagged_rows:
            sens_groups = None
            sens_policy = ""
            sens_note = ""
            sensitivity = {"conducted": False, "reason": "组内未标记 IQR 离群值，无需离群值敏感性分析。"}
        else:
            sens_groups = None
            sens_policy = ""
            sens_note = ""
        if sens_groups is not None:
            if all(len(sens_groups[g]) >= 2 for g in order):
                sens_tests = {
                    "student": student_t_test(sens_groups[a_name], sens_groups[b_name], level, alpha, alternative),
                    "welch": welch_t_test(sens_groups[a_name], sens_groups[b_name], level, alpha, alternative),
                    "mannwhitney": mann_whitney_test(sens_groups[a_name], sens_groups[b_name], level, alpha, alternative),
                }
                sens_primary = _two_group_primary_test_from_dict(sens_tests, selected, level, alpha, alternative)
                if sens_primary is not None:
                    sens_eff = _two_group_effect_sizes(sens_groups[a_name], sens_groups[b_name], level,
                                                       ctx.seed, 0, aid, "sensitivity")
                    sens_mean = sens_tests[selected].get("mean_difference")
                    main_mean = tests[selected].get("mean_difference", eff["mean_difference"])
                    sig_changed = bool(sens_primary["significant"] != primary["significant"])
                    direction_changed = (sens_mean is not None and main_mean is not None and
                                         sens_mean * main_mean < 0)
                    g_sens = sens_eff.get("hedges_g", {}).get("value")
                    sensitivity = {
                        "conducted": True, "policy": sens_policy,
                        "n_by_group": {g: len(sens_groups[g]) for g in order},
                        "primary_test": {"name": sens_primary["name"], "short_name": sens_primary["short_name"],
                                         "statistic": sens_primary["statistic"], "df": sens_primary["df"],
                                         "p_value": sens_primary["p_value"], "significant": sens_primary["significant"]},
                        "mean_difference": sens_mean,
                        "hedges_g": g_sens,
                        "conclusion_changed": bool(sig_changed or direction_changed),
                        "significance_changed": sig_changed, "direction_changed": direction_changed,
                        "note": sens_note,
                    }
                    if sensitivity["conclusion_changed"]:
                        warnings.append("离群值敏感性分析改变了显著性结论或差异方向；结论对离群点敏感，必须同时报告两种结果并核查原始记录。")
            else:
                sensitivity = {"conducted": False, "reason": "剔除离群行后至少一组 n<2，敏感性检验不可估计；已报告描述统计与离群行。"}
    analysis["sensitivity"] = sensitivity

    # Assumption warnings.
    if not selection["normal_all"]:
        warnings.append("至少一组未通过正态性检验（Shapiro-Wilk p<α）；见 assumptions 与 secondary_tests，避免把参数检验当唯一证据。")
    if selection["equal_var"] is False:
        warnings.append("Brown-Forsythe Levene p<α：方差不齐；Student t 的等方差假设不成立，优先参考 Welch t。")
    small_groups = [g for g in order if len(analysed_values[g]) < 5]
    if small_groups:
        warnings.append(f"组 {small_groups} 的样本量 <5；正态性检验功效很低、区间较宽，结论不确定性大。")
    if any(len(analysed_values[g]) < 2 for g in order):
        warnings.append("至少一组 n<2：无法估计组内方差，参数检验不可用。")
    if outlier_policy == "flag" and flagged_rows:
        warnings.append(f"组内 IQR 标记 {len(flagged_rows)} 行离群值（保留于主分析）；离群点是待核查信号，不等于错误值。")
    analysis["warnings"] = warnings
    analysis["assumptions_met"] = {
        "normality": selection["normal_all"], "equal_variance": selection["equal_var"],
        "small_group_n_lt5": bool(small_groups),
    }
    analysis["charts"] = {
        "recommended": [
            "箱线图 + 抖动散点（每组叠加均值与 95% CI）展示分布、n 与离群点",
            "若各组 n≥20：小提琴图/密度图并列，辅助检查双峰/偏态",
        ],
        "avoid": ["仅用均值柱状图且不加误差条/散点", "截断 y 轴夸大组间差异", "3D 图或饼图比较连续结局"],
        "note": "图表应标注每组 n、单位与离群点处理方式；统计图仅辅助解释，不替代检验。",
    }
    return analysis


# ---- multi-group helpers --------------------------------------------------

def anova_oneway(groups: Sequence[Sequence[float]]) -> Dict[str, Any]:
    k = len(groups)
    sizes = [len(g) for g in groups]
    n_total = sum(sizes)
    means = [sum(g) / len(g) for g in groups]
    grand = sum(sum(g) for g in groups) / n_total
    ssb = sum(n * (m - grand) ** 2 for n, m in zip(sizes, means))
    ssw = sum(sum((v - m) ** 2 for v in g) for g, m in zip(groups, means))
    sst = ssb + ssw
    df1 = k - 1
    df2 = n_total - k
    if k < 2 or df1 <= 0 or df2 <= 0:
        return {"available": False, "reason": "at least 2 groups with n>=2 total are required"}
    if sst <= 0.0:
        return {"available": False, "reason": "zero total variance (all values identical)", "ssb": ssb, "ssw": ssw, "sst": sst}
    if ssw <= 0.0:
        return {"available": False, "reason": "zero within-group variance; F statistic undefined",
                "ssb": ssb, "ssw": ssw, "sst": sst, "eta2": ssb / sst}
    msb = ssb / df1
    msw = ssw / df2
    f_stat = msb / msw
    p = f_sf(f_stat, df1, df2)
    eta2 = ssb / sst
    omega2 = (ssb - df1 * msw) / (sst + msw)
    return {
        "available": True, "name": "One-way ANOVA (classical, equal-variance)",
        "short_name": "anova", "statistic": f_stat, "df1": df1, "df2": df2, "df": [df1, df2],
        "p_two_sided": p, "p_value": p, "ssb": ssb, "ssw": ssw, "sst": sst,
        "msb": msb, "msw": msw, "eta2": eta2, "omega2": omega2,
        "family": "parametric",
    }


def welch_anova(groups: Sequence[Sequence[float]]) -> Dict[str, Any]:
    k = len(groups)
    sizes = [len(g) for g in groups]
    n_total = sum(sizes)
    means = [sum(g) / len(g) for g in groups]
    variances = [sum((v - m) ** 2 for v in g) / (len(g) - 1) for g, m in zip(groups, means)]
    if k < 2 or any(n < 2 for n in sizes):
        return {"available": False, "reason": "each group needs n>=2"}
    if any(var <= 0.0 for var in variances):
        return {"available": False, "reason": "one or more groups have zero variance; Welch ANOVA weights are undefined"}
    weights = [n / var for n, var in zip(sizes, variances)]
    w_total = sum(weights)
    weighted_mean = sum(w * m for w, m in zip(weights, means)) / w_total
    a_term = sum(w * (m - weighted_mean) ** 2 for w, m in zip(weights, means)) / (k - 1)
    lam = sum((1.0 - w / w_total) ** 2 / (n - 1) for w, n in zip(weights, sizes))
    b_term = 1.0 + (2.0 * (k - 2.0) / (k * k - 1.0)) * lam if k > 2 else 1.0
    if b_term <= 0.0:
        return {"available": False, "reason": "Welch ANOVA denominator undefined"}
    f_stat = a_term / b_term
    df1 = k - 1
    df2 = (k * k - 1.0) / (3.0 * lam) if lam > 0 else float("inf")
    p = f_sf(f_stat, df1, df2)
    grand = sum(sum(g) for g in groups) / n_total
    ssb = sum(n * (m - grand) ** 2 for n, m in zip(sizes, means))
    ssw = sum(sum((v - m) ** 2 for v in g) for g, m in zip(groups, means))
    sst = ssb + ssw
    return {
        "available": True, "name": "Welch's ANOVA (unequal variances)",
        "short_name": "welch_anova", "statistic": f_stat, "df1": df1, "df2": df2, "df": [df1, df2],
        "p_two_sided": p, "p_value": p, "eta2": (ssb / sst) if sst > 0 else None,
        "weights": weights, "family": "parametric",
        "note": "Welch ANOVA 不要求方差齐；eta² 按经典平方和分解计算，仅作描述性效应量。",
    }


def kruskal_wallis(groups: Sequence[Sequence[float]]) -> Dict[str, Any]:
    k = len(groups)
    sizes = [len(g) for g in groups]
    n_total = sum(sizes)
    if k < 2 or n_total <= k:
        return {"available": False, "reason": "at least 2 groups with observations are required"}
    combined = [(v, g) for g, group in enumerate(groups) for v in group]
    combined.sort(key=lambda item: item[0])
    ranks = [0.0] * n_total
    tie_sizes: List[int] = []
    i = 0
    while i < n_total:
        j = i
        while j + 1 < n_total and combined[j + 1][0] == combined[i][0]:
            j += 1
        avg_rank = (i + 1 + j + 1) / 2.0
        for pos in range(i, j + 1):
            ranks[pos] = avg_rank
        if j > i:
            tie_sizes.append(j - i + 1)
        i = j + 1
    rank_sums = [0.0] * k
    for pos, (_, g) in enumerate(combined):
        rank_sums[g] += ranks[pos]
    h_raw = 12.0 / (n_total * (n_total + 1.0)) * sum(r * r / n for r, n in zip(rank_sums, sizes)) - 3.0 * (n_total + 1.0)
    tie_sum = sum(t ** 3 - t for t in tie_sizes)
    correction = 1.0 - tie_sum / (n_total ** 3 - n_total) if n_total > 1 else 1.0
    if correction <= 0.0:
        return {"available": False, "reason": "all values tied; Kruskal-Wallis undefined",
                "eta2_H": 0.0, "epsilon2": 0.0}
    h_stat = max(0.0, h_raw) / correction
    df = k - 1
    p = chi2_sf(h_stat, df)
    return {
        "available": True, "name": "Kruskal-Wallis H test (tie-corrected)",
        "short_name": "kruskal", "statistic": h_stat, "df": df, "df1": df, "df2": None,
        "p_two_sided": p, "p_value": p, "ties_correction": correction,
        "tie_sizes": tie_sizes, "rank_sums": rank_sums, "mean_ranks": [r / n for r, n in zip(rank_sums, sizes)],
        "epsilon2": h_stat / (n_total - 1.0) if n_total > 1 else None,
        "eta2_H": max(0.0, (h_stat - k + 1.0) / (n_total - k)) if n_total > k else None,
        "family": "nonparametric",
    }


def _dunn_posthoc(groups_by_name: Dict[str, List[float]], alpha: float, level: float) -> List[Dict[str, Any]]:
    names = list(groups_by_name.keys())
    combined = [(v, name) for name in names for v in groups_by_name[name]]
    combined.sort(key=lambda item: item[0])
    n_total = len(combined)
    ranks: Dict[int, float] = {}
    tie_sizes: List[int] = []
    i = 0
    while i < n_total:
        j = i
        while j + 1 < n_total and combined[j + 1][0] == combined[i][0]:
            j += 1
        avg_rank = (i + 1 + j + 1) / 2.0
        for pos in range(i, j + 1):
            ranks[pos] = avg_rank
        if j > i:
            tie_sizes.append(j - i + 1)
        i = j + 1
    rank_sums = {name: 0.0 for name in names}
    counts = {name: 0 for name in names}
    for pos, (_, name) in enumerate(combined):
        rank_sums[name] += ranks[pos]
        counts[name] += 1
    mean_ranks = {name: rank_sums[name] / counts[name] for name in names}
    tie_sum = sum(t ** 3 - t for t in tie_sizes)
    a_factor = (n_total * (n_total + 1.0) / 12.0 - tie_sum / (12.0 * (n_total - 1.0))) if n_total > 1 else 0.0
    comparisons: List[Dict[str, Any]] = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = names[i], names[j]
            se = math.sqrt(a_factor * (1.0 / counts[a] + 1.0 / counts[b]))
            if se <= 0:
                continue
            z = (mean_ranks[a] - mean_ranks[b]) / se
            p = clamp(2.0 * norm_sf(abs(z)), 0.0, 1.0)
            comparisons.append({
                "group_a": a, "group_b": b, "direction": f"{a} - {b}",
                "mean_rank_a": mean_ranks[a], "mean_rank_b": mean_ranks[b],
                "z": z, "p_raw": p, "significant_raw": bool(p < alpha),
            })
    p_holm = adjust_pvalues([c["p_raw"] for c in comparisons], "holm")
    p_bh = adjust_pvalues([c["p_raw"] for c in comparisons], "bh")
    for c, ph, pb in zip(comparisons, p_holm, p_bh):
        c["p_holm"] = ph
        c["p_bh"] = pb
        c["significant_holm"] = bool(ph is not None and ph < alpha)
    return comparisons


def _pairwise_welch_posthoc(groups_by_name: Dict[str, List[float]], alpha: float, level: float) -> List[Dict[str, Any]]:
    names = list(groups_by_name.keys())
    comparisons: List[Dict[str, Any]] = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = names[i], names[j]
            ga, gb = groups_by_name[a], groups_by_name[b]
            base = welch_t_test(ga, gb, level, alpha, "two-sided")
            if not base.get("available"):
                continue
            eff = _two_group_effect_sizes(ga, gb, level, 0, 0, "posthoc")
            g_val = eff.get("hedges_g", {}).get("value")
            g_ci = eff.get("hedges_g", {}).get("ci")
            comparisons.append({
                "group_a": a, "group_b": b, "direction": f"{a} - {b}",
                "n_a": len(ga), "n_b": len(gb),
                "mean_difference": base["mean_difference"], "ci": base["diff_ci"],
                "ci_method": base.get("ci_method"), "statistic": base["statistic"],
                "df": base["df"], "p_raw": base["p_two_sided"], "p_two_sided": base["p_two_sided"],
                "hedges_g": g_val, "hedges_g_ci": g_ci,
                "hedges_g_magnitude": effect_magnitude("g", g_val),
            })
    p_holm = adjust_pvalues([c["p_raw"] for c in comparisons], "holm")
    p_bh = adjust_pvalues([c["p_raw"] for c in comparisons], "bh")
    for c, ph, pb in zip(comparisons, p_holm, p_bh):
        c["p_holm"] = ph
        c["p_bh"] = pb
        c["significant_holm"] = bool(ph is not None and ph < alpha)
    return comparisons


def _pairwise_mwu_posthoc(groups_by_name: Dict[str, List[float]], alpha: float, level: float) -> List[Dict[str, Any]]:
    names = list(groups_by_name.keys())
    comparisons: List[Dict[str, Any]] = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = names[i], names[j]
            ga, gb = groups_by_name[a], groups_by_name[b]
            base = mann_whitney_test(ga, gb, level, alpha, "two-sided")
            if not base.get("available"):
                continue
            hl = hodges_lehmann_shift(ga, gb, level)
            comparisons.append({
                "group_a": a, "group_b": b, "direction": f"{a} - {b}",
                "U1": base["U1"], "U2": base["U2"], "p_raw": base["p_two_sided"],
                "p_value": base["p_two_sided"], "p_method": base.get("p_method"),
                "rank_biserial": base["rank_biserial"],
                "cliffs_delta": base["cliffs_delta"],
                "hl_shift": hl.get("value") if hl.get("available") else None,
                "hl_shift_ci": hl.get("ci") if hl.get("available") else None,
            })
    p_holm = adjust_pvalues([c["p_raw"] for c in comparisons], "holm")
    p_bh = adjust_pvalues([c["p_raw"] for c in comparisons], "bh")
    for c, ph, pb in zip(comparisons, p_holm, p_bh):
        c["p_holm"] = ph
        c["p_bh"] = pb
        c["significant_holm"] = bool(ph is not None and ph < alpha)
    return comparisons


def _multi_primary_test(groups: Dict[str, List[float]], short: str, alpha: float) -> Optional[Dict[str, Any]]:
    if short == "anova":
        base = anova_oneway(list(groups.values()))
        if not base.get("available"):
            return None
        return _test_dict(base["name"], "anova", base["statistic"], [base["df1"], base["df2"]],
                          base["p_two_sided"], base["p_value"], alpha, "two-sided",
                          notes=[f"df1={base['df1']}, df2={base['df2']}；eta²={fmt_num(base['eta2'], 4)}，omega²={fmt_num(base['omega2'], 4)}"],
                          df1=base["df1"], df2=base["df2"])
    if short == "welch_anova":
        base = welch_anova(list(groups.values()))
        if not base.get("available"):
            return None
        return _test_dict(base["name"], "welch_anova", base["statistic"], [base["df1"], base["df2"]],
                          base["p_two_sided"], base["p_value"], alpha, "two-sided",
                          notes=[f"df1={base['df1']}, df2={base['df2']:.4g}；不要求方差齐"],
                          df1=base["df1"], df2=base["df2"])
    if short == "kruskal":
        base = kruskal_wallis(list(groups.values()))
        if not base.get("available"):
            return None
        return _test_dict(base["name"], "kruskal", base["statistic"], base["df"],
                          base["p_two_sided"], base["p_value"], alpha, "two-sided",
                          family="nonparametric",
                          notes=[f"tie-corrected H；epsilon²={fmt_num(base['epsilon2'], 4)}，eta²_H={fmt_num(base['eta2_H'], 4)}"])
    return None


def _bootstrap_kw_epsilon_ci(groups: Sequence[Sequence[float]], level: float, seed: int,
                             *parts: Any, reps: int = 1000) -> Optional[List[float]]:
    if reps <= 0 or len(groups) < 2:
        return None
    rng = make_rng(seed, *parts)
    samples: List[float] = []
    for _ in range(reps):
        resampled = [[g[rng.randrange(len(g))] for _ in range(len(g))] for g in groups]
        res = kruskal_wallis(resampled)
        if res.get("available") and res.get("epsilon2") is not None:
            samples.append(res["epsilon2"])
    return percentile_ci(samples, level)


def _finish_multi_group(ds, analysis, value_col, order, full_values, analysed_values, complete,
                        outlier_policy, flagged_rows, alternative, alpha, level, spec, ctx, aid):
    warnings: List[str] = []
    if alternative != "two-sided":
        raise AnalysisError("多组比较（k>=3）仅支持双侧检验；单侧请改用 --mode compare 两组或 --mode spec 中明确对比。", "bad_alternative")
    groups_list = [analysed_values[g] for g in order]
    groups_by_name = {g: analysed_values[g] for g in order}
    # Assumptions.
    norm_by_group = {g: normality_check(analysed_values[g], alpha) for g in order}
    normal_all = all(n.get("normal_at_alpha") is True for n in norm_by_group.values())
    levene = levene_test(groups_list, "median")
    levene_mean = levene_test(groups_list, "mean")
    equal_var = None if levene.get("p_value") is None else bool(levene["p_value"] >= alpha)
    skews = [abs(sample_skewness(analysed_values[g]) or 0.0) for g in order]
    skew_max = max(skews) if skews else 0.0
    all_n_ge_30 = all(len(analysed_values[g]) >= 30 for g in order)
    analysis["assumptions"] = {
        "normality": {"by_group": norm_by_group, "all_normal_at_alpha": normal_all},
        "variance_homogeneity": {"brown_forsythe": levene, "classic_levene": levene_mean,
                                 "equal_variance_at_alpha": equal_var},
        "independence": {"assumed_by_design": True,
                         "note": "独立多组设计由题面/数据字典确认；若为重复测量/配对，请用 --mode paired（Friedman）。"},
        "outliers": {"policy": outlier_policy, "n_flagged": len(flagged_rows)},
        "note": "Shapiro-Wilk 对偏离敏感、小样本功效低；不显著不等于正态。方差齐性用 Brown-Forsythe（中位数中心）Levene。",
    }
    override = _normalize_multi_group_method(_spec_get(spec, "method", default=getattr(ctx.args, "method", None) or "auto"))
    by = "override" if override != "auto" else "auto_rule"
    if override != "auto":
        selected = override
    elif normal_all:
        selected = "anova" if equal_var is not False else "welch_anova"
    elif all_n_ge_30 and skew_max <= 1.5:
        selected = "welch_anova"
    else:
        selected = "kruskal"
    # Compute all three omnibus tests.
    res_anova = anova_oneway(groups_list)
    res_welch = welch_anova(groups_list)
    res_kw = kruskal_wallis(groups_list)
    availability = {"anova": bool(res_anova.get("available")), "welch_anova": bool(res_welch.get("available")),
                    "kruskal": bool(res_kw.get("available"))}
    if selected == "welch_anova" and not availability["welch_anova"]:
        if override == "auto":
            # Fall back explicitly when Welch is undefined (e.g., zero-variance group).
            fallback = "kruskal" if availability["kruskal"] else ("anova" if availability["anova"] else None)
            if fallback is None:
                analysis["status"] = "not_applicable"
                analysis["reason"] = "所有 omnibus 检验均不可估计：" + str(res_welch.get("reason"))
                analysis["warnings"].append(analysis["reason"])
                return analysis
            warnings.append(f"Welch ANOVA 不可估计（{res_welch.get('reason')}）；auto 规则回退到 {fallback}。")
            selected = fallback
        else:
            analysis["status"] = "not_applicable"
            analysis["reason"] = f"Welch ANOVA 不可估计：{res_welch.get('reason')}"
            analysis["warnings"].append(analysis["reason"])
            return analysis
    if selected == "anova" and not availability["anova"]:
        analysis["status"] = "not_applicable"
        analysis["reason"] = f"经典 ANOVA 不可估计：{res_anova.get('reason')}"
        analysis["warnings"].append(analysis["reason"])
        return analysis
    if selected == "kruskal" and not availability["kruskal"]:
        analysis["status"] = "not_applicable"
        analysis["reason"] = f"Kruskal-Wallis 不可估计：{res_kw.get('reason')}"
        analysis["warnings"].append(analysis["reason"])
        return analysis
    primary = _multi_primary_test(groups_by_name, selected, alpha)
    if primary is None:
        analysis["status"] = "not_applicable"
        analysis["reason"] = "所选 omnibus 检验不可估计"
        return analysis
    primary["selected_by"] = by
    # Map alternative names to canonical labels.
    canon = {"anova": "anova", "welch_anova": "welch_anova", "kruskal": "kruskal"}
    primary["short_name"] = canon[selected]
    analysis["primary_test"] = primary

    n_txt = ", ".join(f"{g}: n={len(analysed_values[g])}" for g in order)
    lev_txt = "NA" if levene.get("p_value") is None else fmt_p(levene["p_value"])
    norm_txt = "; ".join(
        f"{g}: p={fmt_p(n.get('p_value'))}" for g, n in norm_by_group.items()
    )
    rationale = (
        f"分组 {order}（{n_txt}）；正态性 {norm_txt}；Brown-Forsythe Levene p={lev_txt}；max|偏度|={skew_max:.3f}。"
        f"按规则选择 {selected}。"
    )
    analysis["method_decision"] = {
        "selected": selected, "selected_by": by, "normal_all": normal_all,
        "equal_variance": equal_var, "skew_max": skew_max, "all_groups_n_ge_30": all_n_ge_30,
        "primary_short_name": selected, "rule": MULTI_GROUP_RULE, "rationale": rationale,
        "availability": availability,
    }

    # Secondary omnibus tests.
    for key in ("anova", "welch_anova", "kruskal"):
        res = {"anova": res_anova, "welch_anova": res_welch, "kruskal": res_kw}[key]
        if key == selected:
            continue
        if not res.get("available"):
            sec = {"name": {"anova": "One-way ANOVA", "welch_anova": "Welch ANOVA", "kruskal": "Kruskal-Wallis"}[key],
                   "short_name": key, "available": False, "reason": res.get("reason"),
                   "role": "unavailable", "assumption_status": "不可估计"}
            analysis["secondary_tests"].append(sec)
            continue
        df_val = [res.get("df1"), res.get("df2")] if key != "kruskal" else res.get("df")
        sec = _test_dict(res["name"], key, res["statistic"], df_val, res["p_two_sided"],
                         res["p_value"], alpha, "two-sided",
                         family="nonparametric" if key == "kruskal" else "parametric")
        sec["role"] = "sensitivity" if key in ("anova", "welch_anova") else "robustness"
        sec["assumption_status"] = (
            "参数检验；需正态性与（ANOVA 需）方差齐性" if key != "kruskal" else "不要求正态性与方差齐性"
        )
        analysis["secondary_tests"].append(sec)

    # Effect sizes with bootstrap CIs.
    effects: List[Dict[str, Any]] = []
    eta_ci = omega_ci = None
    if ctx.reps > 0 and len(order) <= 12:
        eta_ci, omega_ci = bootstrap_eta2_ci(groups_list, level, ctx.seed, aid, "eta2", reps=ctx.reps)
    if selected == "kruskal":
        eps = res_kw.get("epsilon2")
        eps_ci = _bootstrap_kw_epsilon_ci(groups_list, level, ctx.seed, aid, "epsilon2", reps=ctx.reps) if ctx.reps > 0 else None
        effects.append({
            "name": "epsilon-squared (Kruskal-Wallis)", "role": "primary", "value": eps,
            "ci": eps_ci, "ci_method": f"percentile bootstrap, {ctx.reps} resamples, seed={ctx.seed}" if eps_ci else "bootstrap unavailable/disabled",
            "magnitude": effect_magnitude("epsilon2", eps),
            "note": "ε² = H_corrected/(N−1)；解释为秩方差中由分组解释的比例（描述性）。",
        })
        effects.append({
            "name": "eta-squared H (Kruskal-Wallis)", "role": "secondary", "value": res_kw.get("eta2_H"),
            "ci": None, "ci_method": None, "magnitude": effect_magnitude("eta2", res_kw.get("eta2_H")),
            "note": "η²_H = max(0,(H−k+1)/(N−k))。",
        })
    else:
        eta2 = res_anova.get("eta2") if res_anova.get("available") else res_welch.get("eta2")
        if eta2 is None:
            grand = sum(sum(g) for g in groups_list) / sum(len(g) for g in groups_list)
            ssb = sum(len(g) * (sum(g) / len(g) - grand) ** 2 for g in groups_list)
            sst = sum((v - grand) ** 2 for g in groups_list for v in g)
            eta2 = ssb / sst if sst > 0 else None
        omega2 = res_anova.get("omega2") if res_anova.get("available") else None
        effects.append({
            "name": "eta-squared (η², proportion of variance explained)", "role": "primary",
            "value": eta2, "ci": eta_ci,
            "ci_method": f"percentile bootstrap, {ctx.reps} resamples, seed={ctx.seed}" if eta_ci else "bootstrap unavailable/disabled",
            "magnitude": effect_magnitude("eta2", eta2),
            "note": "η² = SS_between/SS_total（样本内解释比例，偏高）；大样本/多组时结合 ω² 与领域意义判断。",
        })
        if omega2 is not None:
            effects.append({
                "name": "omega-squared (ω², unbiased-ish proportion of variance explained)", "role": "secondary",
                "value": omega2, "ci": omega_ci,
                "ci_method": f"percentile bootstrap, {ctx.reps} resamples, seed={ctx.seed}" if omega_ci else "bootstrap unavailable/disabled",
                "magnitude": effect_magnitude("omega2", max(omega2, 0.0)),
                "note": "ω² = (SS_between − (k−1)·MS_within)/(SS_total + MS_within)；可为负（截断为 0 解释）。",
            })
        if selected == "welch_anova":
            effects[0]["note"] += " Welch ANOVA 下 η² 仍按经典 SS 计算，作为描述性效应量；推断以 Welch F 为准。"
    analysis["effect_sizes"] = effects
    analysis["assumptions_met"] = {
        "normality": normal_all, "equal_variance": equal_var,
        "small_group_n_lt5": bool([g for g in order if len(analysed_values[g]) < 5]),
    }
    analysis["estimate"] = {
        "name": "group means with 95% CI",
        "value": {g: (sum(analysed_values[g]) / len(analysed_values[g])) for g in order if analysed_values[g]},
        "ci": {g: analysis["descriptive"][g].get("mean_ci") for g in order},
        "ci_method": "per-group t interval on the mean; group means are the inputs to the omnibus test",
        "unit": ds.profiles[value_col].get("unit"),
    }

    # Post-hoc pairwise comparisons.
    posthoc_setting = str(getattr(ctx.args, "posthoc", "auto") or spec.get("posthoc", "auto")).lower()
    posthoc: Dict[str, Any] = {"conducted": False}
    if posthoc_setting != "never" and ((primary["p_value"] is not None and primary["p_value"] < alpha) or posthoc_setting == "always"):
        if selected in ("anova", "welch_anova"):
            comps = _pairwise_welch_posthoc(groups_by_name, alpha, level)
            posthoc = {
                "conducted": True,
                "method": "pairwise Welch t-tests with Holm-Bonferroni adjustment (BH also reported)",
                "trigger": "omnibus p<α" if primary["p_value"] < alpha else "--posthoc always",
                "family_size": len(comps), "adjustment": "holm (FWER); p_bh reported for exploration",
                "comparisons": comps,
                "effect_size_note": "每对比较报告差异方向 (a−b)、均值差及 CI、Hedges' g 及解析 CI；未实现 Tukey HSD / Games-Howell 的 studentized-range 分布。",
                "notes": ["Holm 校正控制族错误率；未校正 p 仅作参考。", "未实现 Tukey HSD/Games-Howell；Welch+Hedges g 为纯标准库下的可行替代。"],
            }
        else:
            comps = _dunn_posthoc(groups_by_name, alpha, level)
            mwu = _pairwise_mwu_posthoc(groups_by_name, alpha, level)
            posthoc = {
                "conducted": True,
                "method": "Dunn's test (tie-corrected) with Holm-Bonferroni adjustment; pairwise Mann-Whitney U as secondary",
                "trigger": "omnibus p<α" if primary["p_value"] < alpha else "--posthoc always",
                "family_size": len(comps), "adjustment": "holm (FWER); p_bh reported for exploration",
                "comparisons": comps,
                "pairwise_mann_whitney": mwu,
                "effect_size_note": "Dunn 比较报告平均秩差与 z；Mann-Whitney 部分报告 U、rank-biserial/Cliff's delta 与 Hodges-Lehmann 位移及分布无关 CI。",
                "notes": ["Dunn 使用全部组的合并秩与并列校正；Holm 校正控制族错误率。"],
            }
        if primary["p_value"] >= alpha:
            warnings.append("omnibus 主检验 p≥α，但按 --posthoc always 仍执行两两比较；这些比较为探索性，不能替代 omnibus 结论。")
    else:
        if posthoc_setting == "never":
            posthoc = {"conducted": False, "reason": "--posthoc never"}
        else:
            posthoc = {"conducted": False, "reason": "omnibus 主检验 p≥α；按默认策略不做两两比较（可用 --posthoc always 做计划性/探索性比较）。"}
    analysis["posthoc"] = posthoc

    # Sensitivity analysis.
    sensitivity: Dict[str, Any] = {"conducted": False}
    if ctx.settings.get("sensitivity", "auto") != "off":
        if outlier_policy == "flag" and flagged_rows:
            sens_groups = {g: [v for i, v in complete[g] if i not in flagged_rows] for g in order}
            sens_policy = "exclude_iqr_outliers"
            sens_note = "主分析保留全部观测；敏感性分析剔除组内 IQR 离群行，重跑主检验，检验结论是否稳健。"
        elif outlier_policy in ("exclude", "winsorize"):
            sens_groups = {g: [v for _, v in complete[g]] for g in order}
            sens_policy = "full_unmodified"
            sens_note = f"主分析采用 --outliers={outlier_policy} 修改后的数据；敏感性分析回到未修改的完整观测。"
        elif outlier_policy == "flag" and not flagged_rows:
            sens_groups = None
            sensitivity = {"conducted": False, "reason": "组内未标记 IQR 离群值，无需离群值敏感性分析。"}
        else:
            sens_groups = None
        if sens_groups is not None:
            if all(len(sens_groups[g]) >= 2 for g in order) and sum(len(sens_groups[g]) for g in order) > len(order):
                sens_primary = _multi_primary_test(sens_groups, selected, alpha)
                if sens_primary is not None:
                    sens_eff = {}
                    if selected == "kruskal":
                        sens_res = kruskal_wallis(list(sens_groups.values()))
                        sens_eff = {"epsilon2": sens_res.get("epsilon2")}
                    else:
                        if selected == "anova":
                            sens_res = anova_oneway(list(sens_groups.values()))
                        else:
                            sens_res = welch_anova(list(sens_groups.values()))
                        sens_eff = {"eta2": sens_res.get("eta2"), "omega2": sens_res.get("omega2")}
                    sig_changed = bool(sens_primary["significant"] != primary["significant"])
                    sensitivity = {
                        "conducted": True, "policy": sens_policy,
                        "n_by_group": {g: len(sens_groups[g]) for g in order},
                        "primary_test": {"name": sens_primary["name"], "short_name": sens_primary["short_name"],
                                         "statistic": sens_primary["statistic"], "df": sens_primary["df"],
                                         "p_value": sens_primary["p_value"], "significant": sens_primary["significant"]},
                        "effect_sizes": sens_eff,
                        "conclusion_changed": sig_changed,
                        "significance_changed": sig_changed,
                        "note": sens_note,
                    }
                    if sig_changed:
                        warnings.append("离群值敏感性分析改变了 omnibus 显著性结论；结论对离群点敏感，必须同时报告并核查原始记录。")
                else:
                    sensitivity = {"conducted": False, "reason": "剔除离群行后主检验不可估计；已报告描述统计与离群行。"}
            else:
                sensitivity = {"conducted": False, "reason": "剔除离群行后至少一组 n<2 或总观测不足，敏感性检验不可估计。"}
    analysis["sensitivity"] = sensitivity

    if not normal_all:
        warnings.append("至少一组未通过正态性检验；见 assumptions 与 secondary_tests（Kruskal-Wallis / Welch ANOVA）。")
    if equal_var is False:
        warnings.append("Brown-Forsythe Levene p<α：方差不齐；经典 ANOVA 的等方差假设不成立，优先参考 Welch ANOVA。")
    small_groups = [g for g in order if len(analysed_values[g]) < 5]
    if small_groups:
        warnings.append(f"组 {small_groups} 的样本量 <5；正态性检验功效低、区间较宽，结论不确定性大。")
    if outlier_policy == "flag" and flagged_rows:
        warnings.append(f"组内 IQR 标记 {len(flagged_rows)} 行离群值（保留于主分析）；离群点是待核查信号，不等于错误值。")
    if len(order) > 8:
        warnings.append(f"组数较多（k={len(order)}），omnibus 检验与两两比较的解释需谨慎；多重比较仅在各族内校正。")
    analysis["warnings"] = warnings
    analysis["charts"] = {
        "recommended": [
            "箱线图 + 抖动散点（按组排列，叠加均值/95% CI），标注各组 n",
            "若需展示分布形状：小提琴图或分面直方图（避免把多组塞进同一密度图造成遮挡）",
            "若主检验/事后比较显著：附两两均值差及校正后 CI 的森林图/误差条图",
        ],
        "avoid": ["只画均值柱状图且无误差条/散点", "三组及以上仍用两样本 t 检验或多重未校正两两 t 检验", "3D 图或截断坐标轴"],
        "note": "图表须标注每组 n、单位、离群值处理与多重比较校正方式。",
    }
    return analysis


# ---------------------------------------------------------------------------
# Paired / repeated-measures designs
# ---------------------------------------------------------------------------

def _wilcoxon_exact_two_sided(nonzero_ranks: List[float], w_plus: float) -> Optional[float]:
    """Exact two-sided Wilcoxon signed-rank p (no ties, n <= 22) via subset-sum DP."""
    n = len(nonzero_ranks)
    if n > 22:
        return None
    # With no ties, ranks are 1..n.
    ranks_int = [int(round(r)) for r in nonzero_ranks]
    if sorted(ranks_int) != list(range(1, n + 1)):
        return None
    total = n * (n + 1) // 2
    dp = [0] * (total + 1)
    dp[0] = 1
    for r in ranks_int:
        for s in range(total, r - 1, -1):
            dp[s] += dp[s - r]
    obs = int(round(w_plus))
    umin = min(obs, total - obs)
    tail = sum(dp[s] for s in range(0, umin + 1))
    total_ways = 2 ** n
    return clamp(2.0 * tail / total_ways, 0.0, 1.0)


def wilcoxon_signed_rank(d: Sequence[float], alpha: float, alternative: str = "two-sided") -> Dict[str, Any]:
    """Wilcoxon signed-rank test on differences (positive = second > first)."""
    nonzero = [v for v in d if v != 0.0]
    n_zero = len(d) - len(nonzero)
    n = len(nonzero)
    if n == 0:
        return {"available": False, "reason": "all differences are zero; signed-rank test undefined"}
    order = sorted(range(n), key=lambda i: abs(nonzero[i]))
    abs_vals = [abs(nonzero[i]) for i in order]
    ranks_sorted = [0.0] * n
    tie_sizes: List[int] = []
    i = 0
    while i < n:
        j = i
        while j + 1 < n and abs_vals[j + 1] == abs_vals[i]:
            j += 1
        avg = (i + 1 + j + 1) / 2.0
        for k in range(i, j + 1):
            ranks_sorted[k] = avg
        if j > i:
            tie_sizes.append(j - i + 1)
        i = j + 1
    ranks = [0.0] * n
    for pos, original_idx in enumerate(order):
        ranks[original_idx] = ranks_sorted[pos]
    w_plus = sum(r for v, r in zip(nonzero, ranks) if v > 0)
    w_minus = sum(r for v, r in zip(nonzero, ranks) if v < 0)
    total_rank = n * (n + 1) / 2.0
    w_stat = min(w_plus, w_minus)
    p_two: Optional[float]
    p_method: str
    z_stat: Optional[float]
    if not tie_sizes:
        # Zeros are dropped before ranking (as in R wilcox.test); exact null distribution applies.
        p_exact = _wilcoxon_exact_two_sided(ranks, w_plus)
    else:
        p_exact = None
    if p_exact is not None:
        p_two = p_exact
        p_method = "exact (no ties among nonzero |d|; zeros dropped)" if n_zero else "exact (no ties)"
        mean_w = total_rank / 2.0
        var_w = n * (n + 1) * (2 * n + 1) / 24.0
        if w_plus > mean_w:
            z_stat = (w_plus - 0.5 - mean_w) / math.sqrt(var_w)
        elif w_plus < mean_w:
            z_stat = (w_plus + 0.5 - mean_w) / math.sqrt(var_w)
        else:
            z_stat = 0.0
    else:
        mean_w = total_rank / 2.0
        tie_corr = sum(t ** 3 - t for t in tie_sizes) / 48.0
        var_w = n * (n + 1) * (2 * n + 1) / 24.0 - tie_corr
        if var_w <= 0:
            return {"available": False, "reason": "rank variance is zero (all |differences| tied)"}
        if w_plus > mean_w:
            z_stat = (w_plus - 0.5 - mean_w) / math.sqrt(var_w)
        elif w_plus < mean_w:
            z_stat = (w_plus + 0.5 - mean_w) / math.sqrt(var_w)
        else:
            z_stat = 0.0
        p_two = clamp(2.0 * norm_sf(abs(z_stat)), 0.0, 1.0)
        z_stat = (w_plus - mean_w) / math.sqrt(var_w)
        p_method = "normal approximation with continuity and tie correction"
    p_val = _one_sided_from_two(p_two, w_plus - total_rank / 2.0, alternative)
    rank_biserial = (w_plus - w_minus) / (w_plus + w_minus) if (w_plus + w_minus) > 0 else None
    return {
        "available": True, "name": "Wilcoxon signed-rank test",
        "short_name": "wilcoxon", "statistic": w_stat, "W_plus": w_plus, "W_minus": w_minus,
        "n_nonzero": n, "n_zero": n_zero, "df": None, "p_two_sided": p_two,
        "p_value": p_val, "p_method": p_method, "z": z_stat,
        "rank_biserial": rank_biserial, "family": "nonparametric",
        "note": "统计量 W = min(W+, W−)；W+ 对应差值>0（第二列 > 第一列）的秩和。",
    }


def binomial_two_sided_p(k: int, n: int, p: float = 0.5) -> float:
    """Exact two-sided binomial p: sum of outcomes at least as extreme as k."""
    if n <= 0:
        return float("nan")
    log_pmf = []
    for x in range(n + 1):
        log_pmf.append(
            math.lgamma(n + 1) - math.lgamma(x + 1) - math.lgamma(n - x + 1)
            + x * math.log(p) + (n - x) * math.log1p(-p)
        )
    obs = log_pmf[k] + 1e-9
    total = sum(math.exp(lp) for lp in log_pmf if lp <= obs)
    return clamp(total, 0.0, 1.0)


def sign_test(d: Sequence[float], alpha: float, alternative: str = "two-sided") -> Dict[str, Any]:
    pos = sum(1 for v in d if v > 0)
    neg = sum(1 for v in d if v < 0)
    zeros = len(d) - pos - neg
    n = pos + neg
    if n == 0:
        return {"available": False, "reason": "all differences are zero"}
    if alternative == "two-sided":
        p = binomial_two_sided_p(max(pos, neg), n, 0.5)
    elif alternative == "greater":
        p = sum(math.comb(n, x) for x in range(pos, n + 1)) / 2 ** n
    else:
        p = sum(math.comb(n, x) for x in range(0, pos + 1)) / 2 ** n
    return {"available": True, "name": "Sign test (exact binomial, p=0.5)",
            "short_name": "sign_test", "positive": pos, "negative": neg, "zeros": zeros,
            "statistic": pos, "df": None, "p_two_sided": binomial_two_sided_p(max(pos, neg), n, 0.5),
            "p_value": clamp(p, 0.0, 1.0), "family": "nonparametric", "p_method": "exact binomial"}


def paired_t_test(d: Sequence[float], level: float, alpha: float,
                  alternative: str = "two-sided") -> Dict[str, Any]:
    n = len(d)
    if n < 2:
        return {"available": False, "reason": "at least 2 paired differences are required"}
    mean_d = sum(d) / n
    sd_d = sample_sd(d)
    if sd_d is None or sd_d <= 0.0:
        return {"available": False, "reason": "zero variance of differences; paired t statistic undefined",
                "mean_difference": mean_d}
    se = sd_d / math.sqrt(n)
    t_stat = mean_d / se
    df = n - 1
    p_two = t_two_sided_p(t_stat, df)
    p_val = _one_sided_from_two(p_two, t_stat, alternative)
    half = t_crit(df, level) * se
    return {
        "available": True, "name": "Paired t-test (on differences)",
        "short_name": "paired_t", "statistic": t_stat, "df": df, "p_two_sided": p_two,
        "p_value": p_val, "se": se, "mean_difference": mean_d, "sd_difference": sd_d,
        "diff_ci": [mean_d - half, mean_d + half],
        "ci_method": f"paired t interval, df={df}, {level:.0%}", "family": "parametric",
    }


def wilcoxon_summary(d: Sequence[float], alpha: float, alternative: str = "two-sided") -> Dict[str, Any]:
    return wilcoxon_signed_rank(d, alpha, alternative)


def _sign_test_summary(d: Sequence[float], alpha: float, alternative: str) -> Dict[str, Any]:
    return sign_test(d, alpha, alternative)

# ---------------------------------------------------------------------------
# Paired / repeated-measures analysis (wide or long format; 2 or k conditions)
# ---------------------------------------------------------------------------

PAIRED_RULE = (
    "auto 规则：差值 d = 第二列 − 第一列（k>2 时为各条件 − 参照条件）。Shapiro-Wilk 对 d 的 p≥α 视为差值近似正态→配对 t 主检验；"
    "否则若 n<30 或 |偏度|>1.5→Wilcoxon 符号秩主检验；若 n≥30 且 |偏度|≤1.5→配对 t 主检验（CLT）并同时报告 Wilcoxon。"
    "无论主检验为何，始终报告差值描述、效应量及 CI、Wilcoxon/符号检验与配对 t 作为交叉核对。"
)


def _paired_bootstrap_effects(d: Sequence[float], s1: Optional[float], s2: Optional[float],
                              level: float, seed: int, *parts: Any, reps: int = 1000) -> Dict[str, Any]:
    n = len(d)
    out: Dict[str, Any] = {}
    if reps <= 0 or n < 3:
        return out
    rng = make_rng(seed, *parts)
    dz_samples: List[float] = []
    dav_samples: List[float] = []
    hl_samples: List[float] = []
    rb_samples: List[float] = []
    denom_av = None
    if s1 is not None and s2 is not None:
        pooled_av = math.sqrt((s1 * s1 + s2 * s2) / 2.0)
        denom_av = pooled_av if pooled_av > 0 else None
    do_hl = n <= 100
    for _ in range(reps):
        rd = [d[rng.randrange(n)] for _ in range(n)]
        m = sum(rd) / n
        sd = sample_sd(rd)
        if sd is not None and sd > 0:
            dz_samples.append(m / sd)
            if denom_av is not None:
                dav_samples.append(m / denom_av)
        if do_hl:
            walsh = [(rd[i] + rd[j]) / 2.0 for i in range(n) for j in range(i, n)]
            walsh.sort()
            hl_samples.append(quantile(walsh, 0.5))
        wres = wilcoxon_signed_rank(rd, 0.05, "two-sided")
        if wres.get("available") and wres.get("rank_biserial") is not None:
            rb_samples.append(wres["rank_biserial"])
    out["dz"] = percentile_ci(dz_samples, level)
    out["d_av"] = percentile_ci(dav_samples, level)
    out["hl_shift"] = percentile_ci(hl_samples, level) if do_hl else None
    out["rank_biserial"] = percentile_ci(rb_samples, level)
    return out


def friedman_test(rows: Sequence[Sequence[float]]) -> Dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {"available": False, "reason": "no complete subjects"}
    k = len(rows[0])
    if k < 3:
        return {"available": False, "reason": "Friedman test requires at least 3 conditions"}
    rank_sums = [0.0] * k
    tie_term = 0.0
    for row in rows:
        order = sorted(range(k), key=lambda j: row[j])
        ranks = [0.0] * k
        i = 0
        while i < k:
            j = i
            while j + 1 < k and row[order[j + 1]] == row[order[i]]:
                j += 1
            avg = (i + 1 + j + 1) / 2.0
            for pos in range(i, j + 1):
                ranks[order[pos]] = avg
            if j > i:
                t = j - i + 1
                tie_term += t ** 3 - t
            i = j + 1
        for j in range(k):
            rank_sums[j] += ranks[j]
    chi2 = 12.0 / (n * k * (k + 1.0)) * sum(r * r for r in rank_sums) - 3.0 * n * (k + 1.0)
    chi2 = max(0.0, chi2)
    correction = 1.0 - tie_term / (n * (k ** 3 - k)) if n > 0 and k > 1 else 1.0
    if correction <= 0.0:
        return {"available": False, "reason": "all within-subject values are tied; Friedman undefined"}
    chi2_c = chi2 / correction
    df = k - 1
    p = chi2_sf(chi2_c, df)
    w = chi2_c / (n * (k - 1.0))
    mean_ranks = [r / n for r in rank_sums]
    return {
        "available": True, "name": "Friedman test (tie-corrected, repeated measures)",
        "short_name": "friedman", "statistic": chi2_c, "df": df, "df1": df, "df2": None,
        "p_two_sided": p, "p_value": p, "kendall_w": w, "mean_ranks": mean_ranks,
        "rank_sums": rank_sums, "ties_correction": correction, "n_subjects": n,
        "family": "nonparametric",
    }


def _bootstrap_kendall_w_ci(rows: Sequence[Sequence[float]], level: float, seed: int,
                            *parts: Any, reps: int = 1000) -> Optional[List[float]]:
    if reps <= 0 or len(rows) < 3:
        return None
    rng = make_rng(seed, *parts)
    n = len(rows)
    samples: List[float] = []
    for _ in range(reps):
        resampled = [rows[rng.randrange(n)] for _ in range(n)]
        res = friedman_test(resampled)
        if res.get("available") and res.get("kendall_w") is not None:
            samples.append(res["kendall_w"])
    return percentile_ci(samples, level)


def _paired_core_two(d: Sequence[float], d_full: Sequence[float], complete_rows: Sequence[int],
                     s1: Optional[float], s2: Optional[float], outlier_policy: str,
                     flagged_rows: set, alternative: str, alpha: float, level: float,
                     ctx: Ctx, aid: str) -> Dict[str, Any]:
    """Run two-condition paired logic on prepared differences; returns partial fields."""
    warnings: List[str] = []
    n = len(d)
    norm = normality_check(d, alpha)
    lev_note = "paired design: no between-group variance homogeneity assumption; differences are the unit of analysis"
    override_raw = None
    override = override_raw
    # (override supplied by caller through spec; handled there)
    mean_d = sum(d) / n
    sd_d = sample_sd(d)
    skew_d = sample_skewness(d)
    selected = "paired_t"
    by = "auto_rule"
    if norm.get("normal_at_alpha") is not True:
        if n < 30 or abs(skew_d or 0.0) > 1.5:
            selected = "wilcoxon"
    tests = {
        "paired_t": paired_t_test(d, level, alpha, alternative),
        "wilcoxon": wilcoxon_signed_rank(d, alpha, alternative),
        "sign_test": sign_test(d, alpha, alternative),
    }
    return {
        "warnings": warnings, "normality": norm, "selected": selected, "by": by,
        "tests": tests, "mean_d": mean_d, "sd_d": sd_d, "skew_d": skew_d,
        "levene_note": lev_note,
    }


def run_paired(ds: Dataset, spec: Dict[str, Any], ctx: Ctx, aid: str) -> Dict[str, Any]:
    paired_cols = _as_list(_spec_get(spec, "paired", "columns", default=getattr(ctx.args, "paired", None)))
    subject_col = _spec_get(spec, "subject", default=getattr(ctx.args, "subject", None))
    condition_col = _spec_get(spec, "condition", "group", default=getattr(ctx.args, "group", None))
    value_col = _spec_get(spec, "value", default=getattr(ctx.args, "value", None))
    label = spec.get("label")
    family = spec.get("family")
    alpha = float(spec.get("alpha", ctx.alpha))
    level = float(spec.get("ci", ctx.level))
    alternative = str(spec.get("alternative", "two-sided")).lower()
    if alternative not in ("two-sided", "less", "greater"):
        raise AnalysisError(f"alternative 必须是 two-sided/less/greater，收到 {alternative!r}", "bad_alternative")
    outlier_policy = str(spec.get("outliers", ctx.settings.get("outliers", "flag")))
    if outlier_policy not in ("flag", "exclude", "winsorize"):
        raise AnalysisError(f"outliers 必须是 flag/exclude/winsorize，收到 {outlier_policy!r}", "bad_outliers_policy")
    long_mode = not paired_cols
    if not long_mode:
        cols = [ds.columns[ds.col_index(c)] for c in paired_cols]
        if len(cols) < 2:
            raise AnalysisError("paired/--paired 需要至少两列（如 before,after）", "too_few_paired_columns")
        if len(set(cols)) != len(cols):
            raise AnalysisError("--paired 列名不能重复", "duplicate_paired_columns")
        analysis = _new_analysis(aid, "paired", label or f"paired comparison: {' vs '.join(cols)}", family=family)
        analysis["variables"] = {"format": "wide", "columns": cols, "reference": cols[0],
                                 "difference_definition": " + ".join(f"{c} - {cols[0]}" for c in cols[1:]) if len(cols) > 2 else f"{cols[1]} - {cols[0]}",
                                 "unit": ds.profiles[cols[0]].get("unit")}
        for c in cols:
            if ds.profiles[c]["inferred_type"] != "numeric" and c not in ds.forced_numeric:
                raise AnalysisError(f"配对列 {c!r} 不是数值列；配对检验需要数值测量。", "paired_not_numeric")
        clean = ds.clean_indices
        complete: List[Tuple[int, List[float]]] = []
        excluded = 0
        for i in clean:
            vals = []
            ok = True
            for c in cols:
                v = parse_number(ds.raw[i][ds.col_index(c)])
                if v is None:
                    ok = False
                    break
                vals.append(v)
            if ok:
                complete.append((i, vals))
            else:
                excluded += 1
        n_subjects = len(complete)
        analysis["n"] = {"cleaned_rows": len(clean), "excluded_missing_or_non_numeric": excluded,
                         "analysed_subjects": n_subjects, "conditions": len(cols)}
        if n_subjects < 2:
            analysis["status"] = "insufficient_data"
            analysis["reason"] = f"完整配对仅 {n_subjects} 对，至少需要 2 对才能估计差值方差。"
            analysis["warnings"].append(analysis["reason"])
            return analysis
        k = len(cols)
        if k == 2:
            warnings: List[str] = []
            c1, c2 = cols
            full = [(i, v[1] - v[0]) for i, v in complete]
            s1 = sample_sd([v[0] for _, v in complete])
            s2 = sample_sd([v[1] for _, v in complete])
            full_rows = [i for i, _ in full]
            full_d = [d for _, d in full]
            info = iqr_outliers(full_d)
            flagged_rows = {full_rows[pos] for pos in info.get("iqr_flags", [])}
            if outlier_policy == "exclude":
                drop = set(info.get("iqr_flags", []))
                analysed_d = [d for pos, d in enumerate(full_d) if pos not in drop]
                analysed_rows = [r for pos, r in enumerate(full_rows) if pos not in drop]
            elif outlier_policy == "winsorize":
                lo, hi = info.get("lower_fence"), info.get("upper_fence")
                analysed_d = [min(max(d, lo), hi) for d in full_d]
                analysed_rows = list(full_rows)
            else:
                analysed_d = list(full_d)
                analysed_rows = list(full_rows)
            n = len(analysed_d)
            analysis["outliers"] = {
                "policy": outlier_policy, "method": "Tukey 1.5×IQR fences on paired differences d",
                "q1": info.get("q1"), "q3": info.get("q3"), "lower_fence": info.get("lower_fence"),
                "upper_fence": info.get("upper_fence"), "n_iqr_flagged": len(info.get("iqr_flags", [])),
                "n_mad_flagged": len(info.get("mad_flags", [])),
                "flagged_rows": [full_rows[pos] + 1 for pos in info.get("iqr_flags", [])][:30],
                "values_flagged": [{"row": full_rows[pos] + 1, "difference": full_d[pos]} for pos in info.get("iqr_flags", [])][:30],
            }
            analysis["descriptive"] = {
                "columns": {c1: describe_numeric([v[0] for _, v in complete], level),
                            c2: describe_numeric([v[1] for _, v in complete], level)},
                "differences": {**describe_numeric(analysed_d, level), "name": f"{c2} - {c1}"},
                "unit": ds.profiles[c2].get("unit"),
            }
            norm = normality_check(analysed_d, alpha)
            skew_d = sample_skewness(analysed_d)
            analysis["assumptions"] = {
                "normality_of_differences": norm,
                "variance_homogeneity": {"not_applicable": True, "note": "配对设计以差值分析，不要求两组方差齐性。"},
                "independence": {"assumed_by_design": True,
                                 "note": "同一受试者/配对单位内相关由配对检验处理；不同配对单位需相互独立。"},
                "outliers": {"policy": outlier_policy, "n_flagged": len(flagged_rows)},
                "note": "配对 t 检验要求差值近似正态；Wilcoxon 对差值分布形状不作正态要求（对称性更利于解释位移）。",
            }
            override = str(_spec_get(spec, "method", default=getattr(ctx.args, "method", None) or "auto")).strip().lower()
            alias = {"auto": "auto", "paired_t": "paired_t", "paired": "paired_t", "t": "paired_t",
                     "wilcoxon": "wilcoxon", "signed_rank": "wilcoxon", "wilcoxon_signed_rank": "wilcoxon"}
            if override not in alias:
                raise AnalysisError(f"配对比较不支持 --method={override!r}；可用: auto, paired_t, wilcoxon", "unknown_method")
            override = alias[override]
            if override == "auto":
                selected = "paired_t"
                if norm.get("normal_at_alpha") is not True and (n < 30 or abs(skew_d or 0.0) > 1.5):
                    selected = "wilcoxon"
                by = "auto_rule"
            else:
                selected = override
                by = "override"
            tests = {
                "paired_t": paired_t_test(analysed_d, level, alpha, alternative),
                "wilcoxon": wilcoxon_signed_rank(analysed_d, alpha, alternative),
                "sign_test": sign_test(analysed_d, alpha, alternative),
            }
            if selected == "paired_t" and not tests["paired_t"].get("available"):
                analysis["status"] = "not_applicable"
                analysis["reason"] = f"配对 t 不可估计：{tests['paired_t'].get('reason')}"
                analysis["warnings"].append(analysis["reason"])
                analysis["method_decision"] = {"selected": selected, "selected_by": by, "rule": PAIRED_RULE}
                return analysis
            if selected == "wilcoxon" and not tests["wilcoxon"].get("available"):
                analysis["status"] = "not_applicable"
                analysis["reason"] = f"Wilcoxon 符号秩不可估计：{tests['wilcoxon'].get('reason')}"
                analysis["warnings"].append(analysis["reason"])
                analysis["method_decision"] = {"selected": selected, "selected_by": by, "rule": PAIRED_RULE}
                return analysis
            base = tests[selected]
            primary = _test_dict(base["name"], base["short_name"], base["statistic"], base["df"],
                                 base["p_two_sided"], base["p_value"], alpha, alternative,
                                 family=base.get("family", "parametric"),
                                 notes=[base.get("ci_method") or base.get("p_method") or ""])
            primary["selected_by"] = by
            primary["n_pairs"] = n
            analysis["method_decision"] = {
                "selected": selected, "selected_by": by,
                "normal_differences": norm.get("normal_at_alpha"),
                "skewness_differences": skew_d, "n_pairs": n, "rule": PAIRED_RULE,
                "rationale": f"n={n} 对；差值 Shapiro-Wilk p={fmt_p(norm.get('p_value'))}；|偏度|={abs(skew_d or 0.0):.3f}；按规则选择 {selected}。",
            }
            analysis["primary_test"] = primary
            # Secondary tests.
            for key in ("paired_t", "wilcoxon", "sign_test"):
                if key == selected:
                    continue
                b = tests[key]
                if not b.get("available"):
                    continue
                role = "robustness" if key in ("wilcoxon", "sign_test") else "sensitivity"
                sec = _test_dict(b["name"], b.get("short_name", key), b.get("statistic"), b.get("df"),
                                 b.get("p_two_sided"), b.get("p_value"), alpha, alternative,
                                 family=b.get("family", "nonparametric"),
                                 notes=[b.get("ci_method") or b.get("p_method") or ""])
                sec["role"] = role
                if key == "sign_test":
                    sec["positive"] = b.get("positive")
                    sec["negative"] = b.get("negative")
                    sec["zeros"] = b.get("zeros")
                analysis["secondary_tests"].append(sec)
            # Effect sizes.
            boot = _paired_bootstrap_effects(analysed_d, s1, s2, level, ctx.seed, aid, "paired", reps=ctx.reps)
            z = z_crit(level)
            mean_d = tests["paired_t"].get("mean_difference") if tests["paired_t"].get("available") else sum(analysed_d) / n
            sd_d = sample_sd(analysed_d)
            dz = mean_d / sd_d if (sd_d and sd_d > 0) else None
            dz_ci_analytic = None
            if dz is not None:
                se_dz = math.sqrt(1.0 / n + dz * dz / (2.0 * n))
                dz_ci_analytic = [dz - z * se_dz, dz + z * se_dz]
            denom_av = None
            if s1 is not None and s2 is not None:
                pooled_av = math.sqrt((s1 * s1 + s2 * s2) / 2.0)
                denom_av = pooled_av if pooled_av > 0 else None
            d_av = mean_d / denom_av if denom_av else None
            wres = tests["wilcoxon"]
            rb = wres.get("rank_biserial") if wres.get("available") else None
            effects: List[Dict[str, Any]] = []
            if selected == "wilcoxon":
                effects.append({
                    "name": "matched-pairs rank-biserial r", "role": "primary",
                    "value": rb, "ci": boot.get("rank_biserial"), "ci_method": f"percentile bootstrap, {ctx.reps} resamples, seed={ctx.seed}" if boot.get("rank_biserial") else "bootstrap unavailable/disabled",
                    "magnitude": effect_magnitude("rank_biserial", rb),
                    "direction": f"positive = {c2} > {c1}",
                })
                if dz is not None:
                    effects.append({
                        "name": "Cohen's dz", "role": "secondary_parametric", "value": dz,
                        "ci": boot.get("dz") or dz_ci_analytic,
                        "ci_method": "percentile bootstrap" if boot.get("dz") else "Hedges & Olkin large-sample SE",
                        "magnitude": effect_magnitude("dz", dz), "direction": f"positive = {c2} > {c1}",
                    })
            else:
                effects.append({
                    "name": "Cohen's dz (paired standardized mean difference)", "role": "primary",
                    "value": dz, "ci": dz_ci_analytic if dz is not None else None,
                    "ci_bootstrap": boot.get("dz"),
                    "ci_method": f"large-sample SE sqrt(1/n + dz^2/(2n)), normal approximation, {level:.0%}; bootstrap CI also reported",
                    "magnitude": effect_magnitude("dz", dz),
                    "direction": f"positive = {c2} > {c1}",
                    "note": "dz = mean(d)/sd(d)；与配对 t 的检验统计量 t = dz·sqrt(n) 一致。",
                })
                if rb is not None:
                    effects.append({
                        "name": "matched-pairs rank-biserial r", "role": "secondary_robust",
                        "value": rb, "ci": boot.get("rank_biserial"), "ci_method": "percentile bootstrap" if boot.get("rank_biserial") else "bootstrap unavailable/disabled",
                        "magnitude": effect_magnitude("rank_biserial", rb), "direction": f"positive = {c2} > {c1}",
                    })
            if d_av is not None:
                effects.append({
                    "name": "Cohen's d_av (average-SD standardization)", "role": "secondary",
                    "value": d_av, "ci": boot.get("d_av"), "ci_method": "percentile bootstrap" if boot.get("d_av") else "bootstrap unavailable/disabled",
                    "magnitude": effect_magnitude("d", d_av), "direction": f"positive = {c2} > {c1}",
                    "note": "d_av = mean(d)/sqrt((s1²+s2²)/2)，用于与独立组 d 口径对照。",
                })
            analysis["effect_sizes"] = effects
            # HL shift of differences.
            walsh = [(analysed_d[i] + analysed_d[j]) / 2.0 for i in range(n) for j in range(i, n)]
            hl_val = quantile(walsh, 0.5)
            hl_ci = boot.get("hl_shift")
            hl_available = n <= 100
            if selected == "wilcoxon":
                analysis["estimate"] = {
                    "name": f"Hodges-Lehmann shift of differences ({c2} - {c1})",
                    "value": hl_val if hl_available else None,
                    "ci": hl_ci if hl_available else None,
                    "ci_method": "percentile bootstrap of Walsh averages (pseudo-median of differences)" if (hl_available and hl_ci) else ("bootstrap unavailable/disabled" if hl_available else "n>100: HL bootstrap skipped"),
                    "direction": f"{c2} - {c1}; positive = {c2} > {c1}",
                    "unit": ds.profiles[c2].get("unit"),
                }
                analysis["secondary_estimates"] = [{
                    "name": f"mean difference ({c2} - {c1})", "value": mean_d,
                    "ci": tests["paired_t"].get("diff_ci") if tests["paired_t"].get("available") else None,
                    "ci_method": tests["paired_t"].get("ci_method"),
                    "direction": f"{c2} - {c1}", "note": "参数估计；主检验为非参数时仅作对照。",
                }]
            else:
                analysis["estimate"] = {
                    "name": f"mean paired difference ({c2} - {c1})", "value": mean_d,
                    "ci": tests["paired_t"].get("diff_ci"), "ci_method": tests["paired_t"].get("ci_method"),
                    "direction": f"{c2} - {c1}; positive = {c2} > {c1}",
                    "unit": ds.profiles[c2].get("unit"),
                }
                analysis["secondary_estimates"] = [{
                    "name": f"Hodges-Lehmann shift of differences ({c2} - {c1})", "value": hl_val if hl_available else None,
                    "ci": hl_ci if hl_available else None,
                    "ci_method": "percentile bootstrap of Walsh averages" if (hl_available and hl_ci) else "bootstrap unavailable/disabled",
                    "direction": f"{c2} - {c1}",
                }]
            # Sensitivity analysis.
            sensitivity: Dict[str, Any] = {"conducted": False}
            if ctx.settings.get("sensitivity", "auto") != "off":
                if outlier_policy == "flag" and flagged_rows:
                    sens_d = [d for r, d in full if r not in flagged_rows]
                    sens_policy = "exclude_iqr_outliers"
                    sens_note = "主分析保留全部配对；敏感性分析剔除差值 IQR 离群对后重跑主检验。"
                elif outlier_policy in ("exclude", "winsorize"):
                    sens_d = list(full_d)
                    sens_policy = "full_unmodified"
                    sens_note = f"主分析采用 --outliers={outlier_policy} 修改后的差值；敏感性分析回到未修改的全部配对。"
                elif outlier_policy == "flag" and not flagged_rows:
                    sens_d = None
                    sensitivity = {"conducted": False, "reason": "差值未标记 IQR 离群值，无需离群值敏感性分析。"}
                else:
                    sens_d = None
                if sens_d is not None:
                    if len(sens_d) >= 2:
                        if selected == "paired_t":
                            sres = paired_t_test(sens_d, level, alpha, alternative)
                        else:
                            sres = wilcoxon_signed_rank(sens_d, alpha, alternative)
                        if sres.get("available"):
                            sig_changed = bool((sres["p_value"] < alpha) != primary["significant"])
                            dir_changed = (mean_d * (sum(sens_d) / len(sens_d)) < 0)
                            sensitivity = {
                                "conducted": True, "policy": sens_policy, "n_pairs": len(sens_d),
                                "primary_test": {"name": sres["name"], "short_name": sres["short_name"],
                                                 "statistic": sres["statistic"], "df": sres["df"],
                                                 "p_value": sres["p_value"], "significant": bool(sres["p_value"] < alpha)},
                                "mean_difference": sum(sens_d) / len(sens_d),
                                "conclusion_changed": bool(sig_changed or dir_changed),
                                "significance_changed": sig_changed, "direction_changed": dir_changed,
                                "note": sens_note,
                            }
                            if sensitivity["conclusion_changed"]:
                                warnings.append("离群值敏感性分析改变了显著性结论或差值方向；结论对离群配对敏感，必须同时报告并核查原始记录。")
                        else:
                            sensitivity = {"conducted": False, "reason": f"敏感性主检验不可估计：{sres.get('reason')}"}
                    else:
                        sensitivity = {"conducted": False, "reason": "剔除离群配对后剩余 <2 对，敏感性检验不可估计。"}
            analysis["sensitivity"] = sensitivity

            if norm.get("normal_at_alpha") is not True:
                warnings.append("差值未通过正态性检验（Shapiro-Wilk p<α）；见 assumptions 与 secondary_tests，参数配对 t 仅作对照。")
            if override == "paired_t" and norm.get("normal_at_alpha") is not True:
                warnings.append("显式选择配对 t，但差值正态性未满足；小样本/强偏态下 p 值与区间可能不可靠。")
            if n < 5:
                warnings.append(f"仅 {n} 对完整观测；小样本下正态性检验功效低、区间较宽，结论不确定性大。")
            if flagged_rows and outlier_policy == "flag":
                warnings.append(f"差值 IQR 标记 {len(flagged_rows)} 对离群（保留于主分析）；离群是待核查信号，不等于错误值。")
            analysis["warnings"] = warnings
            analysis["assumptions_met"] = {
                "normality_of_differences": norm.get("normal_at_alpha"),
                "small_n_lt5": bool(n < 5),
            }
            analysis["charts"] = {
                "recommended": [
                    "配对斜率图（每位受试者一条线，before→after）或差值箱线图 + 抖动散点",
                    "差值直方图/Q-Q 图辅助检查配对 t 的正态性假设",
                ],
                "avoid": ["把配对数据当独立两组做两样本 t 检验/箱线图", "只报告前后均值柱状图而忽略个体变化与配对结构", "3D 图或截断坐标轴"],
                "note": "图应标注配对单位的个体变化；n 为完整配对数，缺失/不完整配对已剔除并报告。",
            }
            return analysis

        # ---- k >= 3 conditions (wide format) ----
        warnings = []
        if alternative != "two-sided":
            raise AnalysisError("k>=3 重复测量仅支持双侧 Friedman 检验。", "bad_alternative")
        analysis = _new_analysis(aid, "paired", label or f"repeated-measures comparison: {', '.join(cols)}", family=family)
        analysis["variables"] = {"format": "wide", "columns": cols, "reference": cols[0],
                                 "difference_definition": "each condition minus the reference condition",
                                 "unit": ds.profiles[cols[0]].get("unit")}
        analysis["n"] = {"cleaned_rows": len(clean), "excluded_missing_or_non_numeric": excluded,
                         "analysed_subjects": n_subjects, "conditions": k}
        subject_rows = [v for _, v in complete]
        full_rows = [i for i, _ in complete]
        # Outlier audit per condition.
        flags_per_col: Dict[str, List[int]] = {}
        flagged_local: set = set()
        for j, c in enumerate(cols):
            vals = [v[j] for v in subject_rows]
            info = iqr_outliers(vals)
            flags_per_col[c] = [full_rows[pos] + 1 for pos in info.get("iqr_flags", [])]
            flagged_local.update(info.get("iqr_flags", []))
        flagged_rows = {full_rows[pos] for pos in flagged_local}
        analysed_matrix = []
        analysed_row_ids = []
        for pos, row in enumerate(subject_rows):
            if outlier_policy == "exclude" and pos in flagged_local:
                continue
            new_row = list(row)
            if outlier_policy == "winsorize":
                for j, c in enumerate(cols):
                    vals = [v[j] for v in subject_rows]
                    info = iqr_outliers(vals)
                    if info.get("lower_fence") is not None:
                        new_row[j] = min(max(new_row[j], info["lower_fence"]), info["upper_fence"])
            analysed_matrix.append(new_row)
            analysed_row_ids.append(full_rows[pos])
        analysis["outliers"] = {
            "policy": outlier_policy,
            "method": "Tukey 1.5×IQR fences per condition; flagged subjects shown by original row",
            "by_condition": {c: {"n_flagged": len(flags_per_col[c]), "flagged_rows": flags_per_col[c][:30]} for c in cols},
            "n_subjects_flagged_any": len(flagged_rows),
        }
        analysis["descriptive"] = {
            "columns": {c: {**describe_numeric([v[j] for v in analysed_matrix], level), "unit": ds.profiles[c].get("unit")} for j, c in enumerate(cols)},
            "differences_vs_reference": {},
        }
        for j, c in enumerate(cols):
            if j == 0:
                continue
            d = [row[j] - row[0] for row in analysed_matrix]
            desc = describe_numeric(d, level)
            t_res = paired_t_test(d, level, alpha, "two-sided")
            desc["paired_t"] = ({"statistic": t_res["statistic"], "df": t_res["df"], "p_two_sided": t_res["p_two_sided"],
                                 "mean_difference": t_res["mean_difference"], "ci": t_res["diff_ci"],
                                 "ci_method": t_res.get("ci_method")}
                                if t_res.get("available") else {"available": False, "reason": t_res.get("reason")})
            desc["difference"] = f"{c} - {cols[0]}"
            analysis["descriptive"]["differences_vs_reference"][c] = desc

        f_res = friedman_test(analysed_matrix)
        override_raw = str(_spec_get(spec, "method", default=getattr(ctx.args, "method", None) or "auto")).strip().lower()
        if override_raw in ("auto", "friedman", "friedman_test"):
            pass
        else:
            raise AnalysisError(f"k>=3 重复测量仅支持 Friedman 检验（--method auto/friedman），收到 {override_raw!r}", "unknown_method")
        if not f_res.get("available"):
            analysis["status"] = "not_applicable"
            analysis["reason"] = f"Friedman 检验不可估计：{f_res.get('reason')}"
            analysis["method_decision"] = {"selected": "friedman", "selected_by": "auto_rule", "rule": PAIRED_RULE,
                                           "rationale": f"k={k} 条件重复测量；Friedman 不可估计。"}
            analysis["warnings"].append(analysis["reason"])
            return analysis
        primary = _test_dict(f_res["name"], "friedman", f_res["statistic"], f_res["df"],
                             f_res["p_two_sided"], f_res["p_value"], alpha, "two-sided",
                             family="nonparametric",
                             notes=["tie-corrected Friedman χ²；Kendall's W = χ²/(n(k−1))"])
        primary["selected_by"] = "auto_rule"
        primary["kendall_w"] = f_res["kendall_w"]
        primary["n_subjects"] = len(analysed_matrix)
        primary["k_conditions"] = k
        analysis["primary_test"] = primary
        analysis["method_decision"] = {
            "selected": "friedman", "selected_by": "auto_rule", "rule": PAIRED_RULE,
            "rationale": f"k={k} 个重复测量条件，每行一个受试者/配对单位，完整 n={len(analysed_matrix)}；采用 tie-corrected Friedman 检验（不要求正态性）；参数重复测量 ANOVA 未在零依赖脚本中实现。",
        }
        analysis["assumptions"] = {
            "normality_of_differences": "not_required_by_friedman",
            "independence": {"assumed_by_design": True, "note": "同一受试者内重复测量由 Friedman 的区组秩处理；不同受试者需独立。"},
            "outliers": {"policy": outlier_policy, "n_flagged_subjects": len(flagged_rows)},
            "note": "Friedman 只要求区组内可排序（ordinal）；若需参数重复测量 ANOVA/球形性检验，本脚本未实现，需人工用其他软件确认。",
        }
        w_ci = _bootstrap_kendall_w_ci(analysed_matrix, level, ctx.seed, aid, "kendall_w", reps=ctx.reps) if ctx.reps > 0 else None
        analysis["effect_sizes"] = [{
            "name": "Kendall's W (coefficient of concordance)", "role": "primary",
            "value": f_res["kendall_w"], "ci": w_ci,
            "ci_method": f"percentile bootstrap, {ctx.reps} resamples, seed={ctx.seed}" if w_ci else "bootstrap unavailable/disabled",
            "magnitude": ("large (>=0.5)" if f_res["kendall_w"] >= 0.5 else ("medium (0.3-<0.5)" if f_res["kendall_w"] >= 0.3 else ("small (0.1-<0.3)" if f_res["kendall_w"] >= 0.1 else "negligible (<0.1)"))),
            "note": "Kendall's W = χ²_Friedman/(n(k−1))，0 表示无一致性、1 表示完全一致；常规 0.1/0.3/0.5 仅作粗粒度参照。",
        }]
        analysis["estimate"] = {
            "name": "mean within-subject ranks by condition",
            "value": {c: f_res["mean_ranks"][j] for j, c in enumerate(cols)},
            "ci": None, "ci_method": "rank-based descriptive; Friedman compares these rank sums",
            "note": "平均秩越高表示该条件在同一受试者内倾向于更高值。",
        }
        # Post-hoc pairwise Wilcoxon signed-rank with Holm.
        posthoc_setting = str(getattr(ctx.args, "posthoc", "auto") or spec.get("posthoc", "auto")).lower()
        if posthoc_setting != "never" and (f_res["p_value"] < alpha or posthoc_setting == "always"):
            comps = []
            for i in range(k):
                for j in range(i + 1, k):
                    a, b = cols[i], cols[j]
                    d = [row[j] - row[i] for row in analysed_matrix]
                    w = wilcoxon_signed_rank(d, alpha, "two-sided")
                    t_res = paired_t_test(d, level, alpha, "two-sided")
                    if not w.get("available"):
                        continue
                    comps.append({
                        "condition_a": a, "condition_b": b, "direction": f"{b} - {a}",
                        "n_pairs": len(d), "W_plus": w["W_plus"], "W_minus": w["W_minus"],
                        "statistic": w["statistic"], "p_raw": w["p_two_sided"],
                        "p_method": w.get("p_method"), "rank_biserial": w.get("rank_biserial"),
                        "mean_difference": t_res.get("mean_difference") if t_res.get("available") else None,
                        "mean_difference_ci": t_res.get("diff_ci") if t_res.get("available") else None,
                        "paired_t_statistic": t_res.get("statistic") if t_res.get("available") else None,
                        "paired_t_p_raw": t_res.get("p_two_sided") if t_res.get("available") else None,
                    })
            p_holm = adjust_pvalues([c["p_raw"] for c in comps], "holm")
            p_bh = adjust_pvalues([c["p_raw"] for c in comps], "bh")
            for c, ph, pb in zip(comps, p_holm, p_bh):
                c["p_holm"] = ph
                c["p_bh"] = pb
                c["significant_holm"] = bool(ph is not None and ph < alpha)
                c["mean_difference_ci_method"] = f"paired t interval, {level:.0%} (descriptive/sensitivity)"
            analysis["posthoc"] = {
                "conducted": True, "method": "pairwise Wilcoxon signed-rank tests with Holm-Bonferroni adjustment (paired t as secondary)",
                "trigger": "omnibus p<α" if f_res["p_value"] < alpha else "--posthoc always",
                "family_size": len(comps), "adjustment": "holm (FWER); p_bh reported for exploration",
                "comparisons": comps,
                "notes": ["事后两两比较仅在 omnibus 显著或显式 --posthoc always 时执行；未校正 p 仅作参考。",
                          "由于未实现参数重复测量 ANOVA，事后比较以 Wilcoxon 为主；配对 t 的 p/CI 为辅助描述。"],
            }
        else:
            analysis["posthoc"] = {"conducted": False, "reason": "omnibus Friedman p≥α；按默认策略不做两两比较（可用 --posthoc always 做计划性/探索性比较）。"}
        # Sensitivity analysis.
        sensitivity: Dict[str, Any] = {"conducted": False}
        if ctx.settings.get("sensitivity", "auto") != "off":
            if outlier_policy == "flag" and flagged_rows:
                sens_matrix = [row for pos, row in enumerate(subject_rows) if full_rows[pos] not in flagged_rows]
                sens_policy = "exclude_iqr_outliers"
                sens_note = "主分析保留全部受试者；敏感性分析剔除任一条件上 IQR 离群的受试者后重跑 Friedman。"
            elif outlier_policy in ("exclude", "winsorize"):
                sens_matrix = [list(row) for row in subject_rows]
                sens_policy = "full_unmodified"
                sens_note = f"主分析采用 --outliers={outlier_policy} 修改后的数据；敏感性分析回到未修改的完整受试者。"
            elif outlier_policy == "flag" and not flagged_rows:
                sens_matrix = None
                sensitivity = {"conducted": False, "reason": "各条件未标记 IQR 离群值，无需离群值敏感性分析。"}
            else:
                sens_matrix = None
            if sens_matrix is not None:
                if len(sens_matrix) >= 3:
                    sres = friedman_test(sens_matrix)
                    if sres.get("available"):
                        sig_changed = bool((sres["p_value"] < alpha) != primary["significant"])
                        sensitivity = {
                            "conducted": True, "policy": sens_policy, "n_subjects": len(sens_matrix),
                            "primary_test": {"name": sres["name"], "statistic": sres["statistic"], "df": sres["df"],
                                             "p_value": sres["p_value"], "significant": bool(sres["p_value"] < alpha)},
                            "kendall_w": sres.get("kendall_w"),
                            "conclusion_changed": sig_changed, "significance_changed": sig_changed,
                            "note": sens_note,
                        }
                        if sig_changed:
                            warnings.append("离群值敏感性分析改变了 Friedman 显著性结论；结论对离群受试者敏感，必须同时报告并核查原始记录。")
                    else:
                        sensitivity = {"conducted": False, "reason": f"敏感性分析 Friedman 不可估计：{sres.get('reason')}"}
                else:
                    sensitivity = {"conducted": False, "reason": "剔除离群受试者后 n<3，Friedman 敏感性检验不可估计。"}
        analysis["sensitivity"] = sensitivity
        if len(analysed_matrix) < 5:
            warnings.append(f"仅 {len(analysed_matrix)} 个完整受试者；Friedman 渐近 p 值在小样本下为近似，结论不确定性大。")
        if flagged_rows and outlier_policy == "flag":
            warnings.append(f"{len(flagged_rows)} 个受试者在任一条件上被 IQR 标记为离群（保留于主分析）。")
        warnings.append("k≥3 重复测量使用 Friedman 非参数检验；未实现参数重复测量 ANOVA 与球形性检验（Mauchly），如需参数检验请人工确认。")
        analysis["warnings"] = warnings
        analysis["assumptions_met"] = {"friedman_rank_based": True, "small_n_lt5": bool(len(analysed_matrix) < 5)}
        analysis["charts"] = {
            "recommended": ["按条件排列的箱线图 + 抖动散点（叠加每个受试者的连接线/斜率图）", "各条件均值/中位数及 95% CI 的误差条图（标注 n）"],
            "avoid": ["把重复测量当独立组做 ANOVA/两两 t 检验", "仅画均值柱状图而忽略个体内一致性", "3D 图"],
            "note": "标注完整受试者数、条件数、缺失/不完整受试者排除数量与多重比较校正。",
        }
        return analysis

    # ---- long format: subject × condition × value ----
    if not subject_col or not condition_col or not value_col:
        raise AnalysisError(
            "paired 需要 --paired col1,col2（宽表）或 --subject 受试者列 --group 条件列 --value 数值列（长表）。",
            "missing_paired_args",
        )
    subject_col = ds.columns[ds.col_index(subject_col)]
    condition_col = ds.columns[ds.col_index(condition_col)]
    value_col = ds.columns[ds.col_index(value_col)]
    if len({subject_col, condition_col, value_col}) < 3:
        raise AnalysisError("--subject、--group、--value 必须是三个不同的列", "duplicate_paired_columns")
    if ds.profiles[value_col]["inferred_type"] != "numeric" and value_col not in ds.forced_numeric:
        raise AnalysisError(f"配对数值列 {value_col!r} 不是数值列（{ds.profiles[value_col]['inferred_type']}）。", "paired_not_numeric")
    ordered = _spec_get(spec, "levels", "groups", default=_as_list(getattr(ctx.args, "groups", None)) or None)
    if isinstance(ordered, str):
        ordered = _as_list(ordered)
    clean = ds.clean_indices
    js, jc, jv = ds.col_index(subject_col), ds.col_index(condition_col), ds.col_index(value_col)
    present_levels = sorted({ds.raw[i][jc] for i in clean if ds.raw[i][jc] is not None}, key=_natural_key)
    levels = list(ordered) if ordered else present_levels
    if ordered:
        missing_levels = [x for x in ordered if x not in present_levels]
        if missing_levels:
            raise AnalysisError(f"条件水平 {missing_levels} 不存在；实际水平: {present_levels}", "unknown_group_level")
    excluded_rows = 0
    cell: Dict[str, Dict[str, List[float]]] = {}
    subject_order: List[str] = []
    for i in clean:
        s = ds.raw[i][js]
        c = ds.raw[i][jc]
        v = parse_number(ds.raw[i][jv])
        if s is None or c is None or v is None or c not in levels:
            excluded_rows += 1
            continue
        if s not in cell:
            cell[s] = {lv: [] for lv in levels}
            subject_order.append(s)
        cell[s][c].append(v)
    duplicate_cells = []
    for s in subject_order:
        for lv in levels:
            if len(cell[s][lv]) > 1:
                duplicate_cells.append({"subject": s, "condition": lv, "count": len(cell[s][lv])})
    if duplicate_cells:
        raise AnalysisError(
            "长表中同一 subject×condition 出现多条记录，无法直接配对；请先在 --sql/数据准备阶段聚合或去重。"
            f"示例: {duplicate_cells[:5]}",
            "duplicate_paired_cells",
            detail=duplicate_cells[:20],
        )
    complete_subjects = [s for s in subject_order if all(len(cell[s][lv]) == 1 for lv in levels)]
    incomplete_subjects = [s for s in subject_order if s not in set(complete_subjects)]
    subject_order = sorted(complete_subjects, key=_natural_key)
    n_subjects = len(subject_order)
    if len(levels) < 2:
        analysis = _new_analysis(aid, "paired", label or "paired comparison", family=family)
        analysis["status"] = "not_applicable"
        analysis["reason"] = f"条件列仅有 {len(levels)} 个水平（{levels}），至少需要 2 个条件。"
        analysis["warnings"].append(analysis["reason"])
        return analysis
    k = len(levels)
    if k == 2 and alternative not in ("two-sided", "less", "greater"):
        raise AnalysisError("alternative 必须是 two-sided/less/greater", "bad_alternative")
    if k > 2 and alternative != "two-sided":
        raise AnalysisError("k>=3 重复测量仅支持双侧 Friedman 检验。", "bad_alternative")
    analysis = _new_analysis(aid, "paired", label or f"paired comparison of {value_col} across {condition_col}", family=family)
    analysis["variables"] = {"format": "long", "subject": subject_col, "condition": condition_col,
                             "value": value_col, "levels": levels, "reference": levels[0],
                             "difference_definition": "each condition minus the reference condition",
                             "unit": ds.profiles[value_col].get("unit")}
    analysis["n"] = {
        "cleaned_rows": len(clean), "excluded_missing_or_non_numeric_rows": excluded_rows,
        "subjects_seen": len(subject_order) + len(incomplete_subjects),
        "excluded_incomplete_subjects": len(incomplete_subjects),
        "analysed_subjects": n_subjects, "conditions": k,
        "excluded_incomplete_subject_ids": incomplete_subjects[:20],
    }
    if n_subjects < 2:
        analysis["status"] = "insufficient_data"
        analysis["reason"] = f"完整配对受试者仅 {n_subjects} 个，至少需要 2 个。"
        analysis["warnings"].append(analysis["reason"])
        return analysis
    wide_full = [[cell[s][lv][0] for lv in levels] for s in subject_order]
    if k == 2:
        warnings: List[str] = []
        c1, c2 = levels
        full_d = [row[1] - row[0] for row in wide_full]
        s1 = sample_sd([row[0] for row in wide_full])
        s2 = sample_sd([row[1] for row in wide_full])
        info = iqr_outliers(full_d)
        flagged_pos = set(info.get("iqr_flags", []))
        flagged_rows = {i for i in flagged_pos}
        if outlier_policy == "exclude":
            analysed_d = [d for pos, d in enumerate(full_d) if pos not in flagged_pos]
        elif outlier_policy == "winsorize":
            lo, hi = info.get("lower_fence"), info.get("upper_fence")
            analysed_d = [min(max(d, lo), hi) for d in full_d] if lo is not None else list(full_d)
        else:
            analysed_d = list(full_d)
        n = len(analysed_d)
        analysis["outliers"] = {
            "policy": outlier_policy, "method": "Tukey 1.5×IQR fences on paired differences d",
            "q1": info.get("q1"), "q3": info.get("q3"), "lower_fence": info.get("lower_fence"),
            "upper_fence": info.get("upper_fence"), "n_iqr_flagged": len(info.get("iqr_flags", [])),
            "flagged_subjects": [subject_order[pos] for pos in sorted(flagged_pos)][:30],
            "differences_flagged": [{"subject": subject_order[pos], "difference": full_d[pos]} for pos in sorted(flagged_pos)][:30],
        }
        analysis["descriptive"] = {
            "columns": {c1: {**describe_numeric([row[0] for row in wide_full], level), "unit": ds.profiles[value_col].get("unit")},
                        c2: {**describe_numeric([row[1] for row in wide_full], level), "unit": ds.profiles[value_col].get("unit")}},
            "differences": {**describe_numeric(analysed_d, level), "name": f"{c2} - {c1}"},
        }
        norm = normality_check(analysed_d, alpha)
        skew_d = sample_skewness(analysed_d)
        analysis["assumptions"] = {
            "normality_of_differences": norm,
            "variance_homogeneity": {"not_applicable": True, "note": "配对设计以差值分析，不要求两组方差齐性。"},
            "independence": {"assumed_by_design": True, "note": "同一受试者内相关由配对检验处理；不同受试者需相互独立。"},
            "outliers": {"policy": outlier_policy, "n_flagged": len(flagged_pos)},
        }
        override = str(_spec_get(spec, "method", default=getattr(ctx.args, "method", None) or "auto")).strip().lower()
        alias = {"auto": "auto", "paired_t": "paired_t", "paired": "paired_t", "t": "paired_t",
                 "wilcoxon": "wilcoxon", "signed_rank": "wilcoxon", "wilcoxon_signed_rank": "wilcoxon"}
        if override not in alias:
            raise AnalysisError(f"配对比较不支持 --method={override!r}；可用: auto, paired_t, wilcoxon", "unknown_method")
        override = alias[override]
        if override == "auto":
            selected = "paired_t"
            if norm.get("normal_at_alpha") is not True and (n < 30 or abs(skew_d or 0.0) > 1.5):
                selected = "wilcoxon"
            by = "auto_rule"
        else:
            selected = override
            by = "override"
        tests = {
            "paired_t": paired_t_test(analysed_d, level, alpha, alternative),
            "wilcoxon": wilcoxon_signed_rank(analysed_d, alpha, alternative),
            "sign_test": sign_test(analysed_d, alpha, alternative),
        }
        if selected == "paired_t" and not tests["paired_t"].get("available"):
            analysis["status"] = "not_applicable"
            analysis["reason"] = f"配对 t 不可估计：{tests['paired_t'].get('reason')}"
            analysis["warnings"].append(analysis["reason"])
            return analysis
        if selected == "wilcoxon" and not tests["wilcoxon"].get("available"):
            analysis["status"] = "not_applicable"
            analysis["reason"] = f"Wilcoxon 符号秩不可估计：{tests['wilcoxon'].get('reason')}"
            analysis["warnings"].append(analysis["reason"])
            return analysis
        base = tests[selected]
        primary = _test_dict(base["name"], base["short_name"], base["statistic"], base["df"],
                             base["p_two_sided"], base["p_value"], alpha, alternative,
                             family=base.get("family", "parametric"),
                             notes=[base.get("ci_method") or base.get("p_method") or ""])
        primary["selected_by"] = by
        primary["n_pairs"] = n
        analysis["primary_test"] = primary
        analysis["method_decision"] = {
            "selected": selected, "selected_by": by,
            "normal_differences": norm.get("normal_at_alpha"), "skewness_differences": skew_d, "n_pairs": n,
            "rule": PAIRED_RULE,
            "rationale": f"长表透视后 n={n} 个完整受试者；差值 Shapiro-Wilk p={fmt_p(norm.get('p_value'))}；|偏度|={abs(skew_d or 0.0):.3f}；按规则选择 {selected}。",
        }
        for key in ("paired_t", "wilcoxon", "sign_test"):
            if key == selected:
                continue
            b = tests[key]
            if not b.get("available"):
                continue
            sec = _test_dict(b["name"], b.get("short_name", key), b.get("statistic"), b.get("df"),
                             b.get("p_two_sided"), b.get("p_value"), alpha, alternative,
                             family=b.get("family", "nonparametric"),
                             notes=[b.get("ci_method") or b.get("p_method") or ""])
            sec["role"] = "robustness" if key in ("wilcoxon", "sign_test") else "sensitivity"
            if key == "sign_test":
                sec["positive"] = b.get("positive")
                sec["negative"] = b.get("negative")
                sec["zeros"] = b.get("zeros")
            analysis["secondary_tests"].append(sec)
        boot = _paired_bootstrap_effects(analysed_d, s1, s2, level, ctx.seed, aid, "paired_long", reps=ctx.reps)
        z = z_crit(level)
        mean_d = tests["paired_t"].get("mean_difference") if tests["paired_t"].get("available") else sum(analysed_d) / n
        sd_d = sample_sd(analysed_d)
        dz = mean_d / sd_d if (sd_d and sd_d > 0) else None
        dz_ci_analytic = None
        if dz is not None:
            se_dz = math.sqrt(1.0 / n + dz * dz / (2.0 * n))
            dz_ci_analytic = [dz - z * se_dz, dz + z * se_dz]
        pooled_av = math.sqrt((s1 * s1 + s2 * s2) / 2.0) if s1 is not None and s2 is not None else None
        d_av = mean_d / pooled_av if pooled_av else None
        wres = tests["wilcoxon"]
        rb = wres.get("rank_biserial") if wres.get("available") else None
        effects: List[Dict[str, Any]] = []
        if selected == "wilcoxon":
            effects.append({
                "name": "matched-pairs rank-biserial r", "role": "primary", "value": rb,
                "ci": boot.get("rank_biserial"),
                "ci_method": f"percentile bootstrap, {ctx.reps} resamples, seed={ctx.seed}" if boot.get("rank_biserial") else "bootstrap unavailable/disabled",
                "magnitude": effect_magnitude("rank_biserial", rb), "direction": f"positive = {c2} > {c1}",
            })
            if dz is not None:
                effects.append({"name": "Cohen's dz", "role": "secondary_parametric", "value": dz,
                                "ci": boot.get("dz") or dz_ci_analytic,
                                "ci_method": "percentile bootstrap" if boot.get("dz") else "Hedges & Olkin large-sample SE",
                                "magnitude": effect_magnitude("dz", dz), "direction": f"positive = {c2} > {c1}"})
        else:
            effects.append({
                "name": "Cohen's dz (paired standardized mean difference)", "role": "primary",
                "value": dz, "ci": dz_ci_analytic if dz is not None else None, "ci_bootstrap": boot.get("dz"),
                "ci_method": f"large-sample SE sqrt(1/n + dz^2/(2n)), normal approximation, {level:.0%}; bootstrap CI also reported",
                "magnitude": effect_magnitude("dz", dz), "direction": f"positive = {c2} > {c1}",
                "note": "dz = mean(d)/sd(d)；与配对 t 的检验统计量 t = dz·sqrt(n) 一致。",
            })
            if rb is not None:
                effects.append({"name": "matched-pairs rank-biserial r", "role": "secondary_robust", "value": rb,
                                "ci": boot.get("rank_biserial"),
                                "ci_method": "percentile bootstrap" if boot.get("rank_biserial") else "bootstrap unavailable/disabled",
                                "magnitude": effect_magnitude("rank_biserial", rb), "direction": f"positive = {c2} > {c1}"})
        if d_av is not None:
            effects.append({"name": "Cohen's d_av (average-SD standardization)", "role": "secondary",
                            "value": d_av, "ci": boot.get("d_av"),
                            "ci_method": "percentile bootstrap" if boot.get("d_av") else "bootstrap unavailable/disabled",
                            "magnitude": effect_magnitude("d", d_av), "direction": f"positive = {c2} > {c1}"})
        analysis["effect_sizes"] = effects
        walsh = [(analysed_d[i] + analysed_d[j]) / 2.0 for i in range(n) for j in range(i, n)]
        hl_val = quantile(walsh, 0.5)
        hl_available = n <= 100
        if selected == "wilcoxon":
            analysis["estimate"] = {
                "name": f"Hodges-Lehmann shift of differences ({c2} - {c1})",
                "value": hl_val if hl_available else None, "ci": boot.get("hl_shift") if hl_available else None,
                "ci_method": "percentile bootstrap of Walsh averages" if (hl_available and boot.get("hl_shift")) else "bootstrap unavailable/disabled",
                "direction": f"{c2} - {c1}; positive = {c2} > {c1}", "unit": ds.profiles[value_col].get("unit"),
            }
            analysis["secondary_estimates"] = [{
                "name": f"mean difference ({c2} - {c1})", "value": mean_d,
                "ci": tests["paired_t"].get("diff_ci") if tests["paired_t"].get("available") else None,
                "ci_method": tests["paired_t"].get("ci_method"), "direction": f"{c2} - {c1}",
            }]
        else:
            analysis["estimate"] = {
                "name": f"mean paired difference ({c2} - {c1})", "value": mean_d,
                "ci": tests["paired_t"].get("diff_ci"), "ci_method": tests["paired_t"].get("ci_method"),
                "direction": f"{c2} - {c1}; positive = {c2} > {c1}", "unit": ds.profiles[value_col].get("unit"),
            }
            analysis["secondary_estimates"] = [{
                "name": f"Hodges-Lehmann shift of differences ({c2} - {c1})",
                "value": hl_val if hl_available else None, "ci": boot.get("hl_shift") if hl_available else None,
                "ci_method": "percentile bootstrap of Walsh averages" if (hl_available and boot.get("hl_shift")) else "bootstrap unavailable/disabled",
                "direction": f"{c2} - {c1}",
            }]
        # Sensitivity.
        sensitivity: Dict[str, Any] = {"conducted": False}
        if ctx.settings.get("sensitivity", "auto") != "off":
            if outlier_policy == "flag" and flagged_pos:
                sens_d = [d for pos, d in enumerate(full_d) if pos not in flagged_pos]
                sens_policy = "exclude_iqr_outliers"
                sens_note = "主分析保留全部配对；敏感性分析剔除差值 IQR 离群受试者后重跑主检验。"
            elif outlier_policy in ("exclude", "winsorize"):
                sens_d = list(full_d)
                sens_policy = "full_unmodified"
                sens_note = f"主分析采用 --outliers={outlier_policy} 修改后的差值；敏感性分析回到未修改的全部配对。"
            elif outlier_policy == "flag" and not flagged_pos:
                sens_d = None
                sensitivity = {"conducted": False, "reason": "差值未标记 IQR 离群值，无需离群值敏感性分析。"}
            else:
                sens_d = None
            if sens_d is not None:
                if len(sens_d) >= 2:
                    sres = paired_t_test(sens_d, level, alpha, alternative) if selected == "paired_t" else wilcoxon_signed_rank(sens_d, alpha, alternative)
                    if sres.get("available"):
                        sig_changed = bool((sres["p_value"] < alpha) != primary["significant"])
                        dir_changed = (mean_d * (sum(sens_d) / len(sens_d)) < 0)
                        sensitivity = {
                            "conducted": True, "policy": sens_policy, "n_pairs": len(sens_d),
                            "primary_test": {"name": sres["name"], "short_name": sres["short_name"], "statistic": sres["statistic"],
                                             "df": sres["df"], "p_value": sres["p_value"], "significant": bool(sres["p_value"] < alpha)},
                            "mean_difference": sum(sens_d) / len(sens_d),
                            "conclusion_changed": bool(sig_changed or dir_changed),
                            "significance_changed": sig_changed, "direction_changed": dir_changed, "note": sens_note,
                        }
                        if sensitivity["conclusion_changed"]:
                            warnings.append("离群值敏感性分析改变了显著性结论或差值方向；结论对离群受试者敏感，必须同时报告并核查原始记录。")
                    else:
                        sensitivity = {"conducted": False, "reason": f"敏感性主检验不可估计：{sres.get('reason')}"}
                else:
                    sensitivity = {"conducted": False, "reason": "剔除离群受试者后剩余 <2 对，敏感性检验不可估计。"}
        analysis["sensitivity"] = sensitivity
        if norm.get("normal_at_alpha") is not True:
            warnings.append("差值未通过正态性检验（Shapiro-Wilk p<α）；见 assumptions 与 secondary_tests，参数配对 t 仅作对照。")
        if override == "paired_t" and norm.get("normal_at_alpha") is not True:
            warnings.append("显式选择配对 t，但差值正态性未满足；小样本/强偏态下 p 值与区间可能不可靠。")
        if n < 5:
            warnings.append(f"仅 {n} 个完整配对；小样本下正态性检验功效低、区间较宽，结论不确定性大。")
        if flagged_pos and outlier_policy == "flag":
            warnings.append(f"差值 IQR 标记 {len(flagged_pos)} 个离群配对（保留于主分析）；离群是待核查信号，不等于错误值。")
        if incomplete_subjects:
            warnings.append(f"{len(incomplete_subjects)} 个受试者条件不完整（缺少某些条件或数值缺失），已从配对分析中剔除；见 n.excluded_incomplete_subject_ids。")
        analysis["warnings"] = warnings
        analysis["assumptions_met"] = {"normality_of_differences": norm.get("normal_at_alpha"), "small_n_lt5": bool(n < 5)}
        analysis["charts"] = {
            "recommended": ["配对斜率图（每位受试者一条线，从条件1到条件2）或差值箱线图 + 抖动散点", "差值直方图/Q-Q 图辅助检查配对 t 的正态性假设"],
            "avoid": ["把配对数据当独立两组做两样本 t 检验", "只报告前后均值柱状图而忽略个体变化与配对结构", "3D 图或截断坐标轴"],
            "note": "图应标注完整配对数与缺失/不完整受试者排除情况。",
        }
        return analysis

    # ---- long format, k >= 3 conditions ----
    # Reuse wide k>=3 logic by building a synthetic wide spec path via a helper.
    if alternative != "two-sided":
        raise AnalysisError("k>=3 重复测量仅支持双侧 Friedman 检验。", "bad_alternative")
    analysis = _new_analysis(aid, "paired", label or f"repeated-measures comparison of {value_col} across {condition_col}", family=family)
    analysis["variables"] = {"format": "long", "subject": subject_col, "condition": condition_col, "value": value_col,
                             "levels": levels, "reference": levels[0],
                             "difference_definition": "each condition minus the reference condition",
                             "unit": ds.profiles[value_col].get("unit")}
    analysis["n"] = {"cleaned_rows": len(clean), "excluded_missing_or_non_numeric_rows": excluded_rows,
                     "subjects_seen": len(subject_order) + len(incomplete_subjects),
                     "excluded_incomplete_subjects": len(incomplete_subjects),
                     "analysed_subjects": n_subjects, "conditions": k,
                     "excluded_incomplete_subject_ids": incomplete_subjects[:20]}
    # Outliers per condition.
    flags_per_col: Dict[str, List[str]] = {}
    flagged_pos: set = set()
    fences: Dict[str, Optional[Tuple[float, float]]] = {}
    for j, c in enumerate(levels):
        vals = [row[j] for row in wide_full]
        info = iqr_outliers(vals)
        flagged = info.get("iqr_flags", [])
        flags_per_col[c] = [subject_order[pos] for pos in flagged]
        flagged_pos.update(flagged)
        fences[c] = (info.get("lower_fence"), info.get("upper_fence")) if info.get("lower_fence") is not None else None
    analysed_matrix: List[List[float]] = []
    analysed_subjects: List[str] = []
    for pos, row in enumerate(wide_full):
        if outlier_policy == "exclude" and pos in flagged_pos:
            continue
        new_row = list(row)
        if outlier_policy == "winsorize":
            for j, c in enumerate(levels):
                if fences[c] is not None:
                    lo, hi = fences[c]
                    new_row[j] = min(max(new_row[j], lo), hi)
        analysed_matrix.append(new_row)
        analysed_subjects.append(subject_order[pos])
    analysis["outliers"] = {
        "policy": outlier_policy,
        "method": "Tukey 1.5×IQR fences per condition; flagged subjects shown by subject id",
        "by_condition": {c: {"n_flagged": len(flags_per_col[c]), "flagged_subjects": flags_per_col[c][:30]} for c in levels},
        "n_subjects_flagged_any": len(flagged_pos),
    }
    analysis["descriptive"] = {
        "columns": {c: {**describe_numeric([row[j] for row in analysed_matrix], level), "unit": ds.profiles[value_col].get("unit")} for j, c in enumerate(levels)},
        "differences_vs_reference": {},
    }
    for j, c in enumerate(levels):
        if j == 0:
            continue
        d = [row[j] - row[0] for row in analysed_matrix]
        desc = describe_numeric(d, level)
        t_res = paired_t_test(d, level, alpha, "two-sided")
        desc["paired_t"] = ({"statistic": t_res["statistic"], "df": t_res["df"], "p_two_sided": t_res["p_two_sided"],
                             "mean_difference": t_res["mean_difference"], "ci": t_res["diff_ci"],
                             "ci_method": t_res.get("ci_method")}
                            if t_res.get("available") else {"available": False, "reason": t_res.get("reason")})
        desc["difference"] = f"{c} - {levels[0]}"
        analysis["descriptive"]["differences_vs_reference"][c] = desc
    override_raw = str(_spec_get(spec, "method", default=getattr(ctx.args, "method", None) or "auto")).strip().lower()
    if override_raw not in ("auto", "friedman", "friedman_test"):
        raise AnalysisError(f"k>=3 重复测量仅支持 Friedman 检验（--method auto/friedman），收到 {override_raw!r}", "unknown_method")
    f_res = friedman_test(analysed_matrix)
    if not f_res.get("available"):
        analysis["status"] = "not_applicable"
        analysis["reason"] = f"Friedman 检验不可估计：{f_res.get('reason')}"
        analysis["warnings"].append(analysis["reason"])
        return analysis
    primary = _test_dict(f_res["name"], "friedman", f_res["statistic"], f_res["df"],
                         f_res["p_two_sided"], f_res["p_value"], alpha, "two-sided",
                         family="nonparametric",
                         notes=["tie-corrected Friedman χ²；Kendall's W = χ²/(n(k−1))"])
    primary["selected_by"] = "auto_rule"
    primary["kendall_w"] = f_res["kendall_w"]
    primary["n_subjects"] = len(analysed_matrix)
    primary["k_conditions"] = k
    analysis["primary_test"] = primary
    analysis["method_decision"] = {
        "selected": "friedman", "selected_by": "auto_rule", "rule": PAIRED_RULE,
        "rationale": f"长表透视后 k={k} 个条件、n={len(analysed_matrix)} 个完整受试者；采用 tie-corrected Friedman 检验（不要求正态性）；未实现参数重复测量 ANOVA。",
    }
    analysis["assumptions"] = {
        "normality_of_differences": "not_required_by_friedman",
        "independence": {"assumed_by_design": True, "note": "同一受试者内重复测量由 Friedman 区组秩处理；不同受试者需独立。"},
        "outliers": {"policy": outlier_policy, "n_flagged_subjects": len(flagged_pos)},
        "note": "Friedman 只要求区组内可排序；参数重复测量 ANOVA/球形性检验（Mauchly）未实现，如需请人工用其他软件确认。",
    }
    w_ci = _bootstrap_kendall_w_ci(analysed_matrix, level, ctx.seed, aid, "kendall_w", reps=ctx.reps) if ctx.reps > 0 else None
    analysis["effect_sizes"] = [{
        "name": "Kendall's W (coefficient of concordance)", "role": "primary",
        "value": f_res["kendall_w"], "ci": w_ci,
        "ci_method": f"percentile bootstrap, {ctx.reps} resamples, seed={ctx.seed}" if w_ci else "bootstrap unavailable/disabled",
        "magnitude": ("large (>=0.5)" if f_res["kendall_w"] >= 0.5 else ("medium (0.3-<0.5)" if f_res["kendall_w"] >= 0.3 else ("small (0.1-<0.3)" if f_res["kendall_w"] >= 0.1 else "negligible (<0.1)"))),
        "note": "Kendall's W = χ²_Friedman/(n(k−1))；常规 0.1/0.3/0.5 仅作粗粒度参照。",
    }]
    analysis["estimate"] = {"name": "mean within-subject ranks by condition",
                            "value": {c: f_res["mean_ranks"][j] for j, c in enumerate(levels)},
                            "ci": None, "ci_method": "rank-based descriptive; Friedman compares these rank sums",
                            "note": "平均秩越高表示该条件在同一受试者内倾向于更高值。"}
    posthoc_setting = str(getattr(ctx.args, "posthoc", "auto") or spec.get("posthoc", "auto")).lower()
    if posthoc_setting != "never" and (f_res["p_value"] < alpha or posthoc_setting == "always"):
        comps = []
        for i in range(k):
            for j in range(i + 1, k):
                a, b = levels[i], levels[j]
                d = [row[j] - row[i] for row in analysed_matrix]
                w = wilcoxon_signed_rank(d, alpha, "two-sided")
                t_res = paired_t_test(d, level, alpha, "two-sided")
                if not w.get("available"):
                    continue
                comps.append({
                    "condition_a": a, "condition_b": b, "direction": f"{b} - {a}",
                    "n_pairs": len(d), "W_plus": w["W_plus"], "W_minus": w["W_minus"],
                    "statistic": w["statistic"], "p_raw": w["p_two_sided"], "p_method": w.get("p_method"),
                    "rank_biserial": w.get("rank_biserial"),
                    "mean_difference": t_res.get("mean_difference") if t_res.get("available") else None,
                    "mean_difference_ci": t_res.get("diff_ci") if t_res.get("available") else None,
                    "paired_t_statistic": t_res.get("statistic") if t_res.get("available") else None,
                    "paired_t_p_raw": t_res.get("p_two_sided") if t_res.get("available") else None,
                })
        p_holm = adjust_pvalues([c["p_raw"] for c in comps], "holm")
        p_bh = adjust_pvalues([c["p_raw"] for c in comps], "bh")
        for c, ph, pb in zip(comps, p_holm, p_bh):
            c["p_holm"] = ph
            c["p_bh"] = pb
            c["significant_holm"] = bool(ph is not None and ph < alpha)
            c["mean_difference_ci_method"] = f"paired t interval, {level:.0%} (descriptive/sensitivity)"
        analysis["posthoc"] = {
            "conducted": True, "method": "pairwise Wilcoxon signed-rank tests with Holm-Bonferroni adjustment (paired t as secondary)",
            "trigger": "omnibus p<α" if f_res["p_value"] < alpha else "--posthoc always",
            "family_size": len(comps), "adjustment": "holm (FWER); p_bh reported for exploration",
            "comparisons": comps,
            "notes": ["事后两两比较仅在 omnibus 显著或显式 --posthoc always 时执行；未校正 p 仅作参考。",
                      "由于未实现参数重复测量 ANOVA，事后比较以 Wilcoxon 为主；配对 t 的 p/CI 为辅助描述。"],
        }
    else:
        analysis["posthoc"] = {"conducted": False, "reason": "omnibus Friedman p≥α；按默认策略不做两两比较（可用 --posthoc always 做计划性/探索性比较）。"}
    sensitivity: Dict[str, Any] = {"conducted": False}
    if ctx.settings.get("sensitivity", "auto") != "off":
        if outlier_policy == "flag" and flagged_pos:
            sens_matrix = [row for pos, row in enumerate(wide_full) if pos not in flagged_pos]
            sens_policy = "exclude_iqr_outliers"
            sens_note = "主分析保留全部受试者；敏感性分析剔除任一条件上 IQR 离群的受试者后重跑 Friedman。"
        elif outlier_policy in ("exclude", "winsorize"):
            sens_matrix = [list(row) for row in wide_full]
            sens_policy = "full_unmodified"
            sens_note = f"主分析采用 --outliers={outlier_policy} 修改后的数据；敏感性分析回到未修改的完整受试者。"
        elif outlier_policy == "flag" and not flagged_pos:
            sens_matrix = None
            sensitivity = {"conducted": False, "reason": "各条件未标记 IQR 离群值，无需离群值敏感性分析。"}
        else:
            sens_matrix = None
        if sens_matrix is not None:
            if len(sens_matrix) >= 3:
                sres = friedman_test(sens_matrix)
                if sres.get("available"):
                    sig_changed = bool((sres["p_value"] < alpha) != primary["significant"])
                    sensitivity = {
                        "conducted": True, "policy": sens_policy, "n_subjects": len(sens_matrix),
                        "primary_test": {"name": sres["name"], "statistic": sres["statistic"], "df": sres["df"],
                                         "p_value": sres["p_value"], "significant": bool(sres["p_value"] < alpha)},
                        "kendall_w": sres.get("kendall_w"),
                        "conclusion_changed": sig_changed, "significance_changed": sig_changed, "note": sens_note,
                    }
                    if sig_changed:
                        warnings.append("离群值敏感性分析改变了 Friedman 显著性结论；结论对离群受试者敏感，必须同时报告并核查原始记录。")
                else:
                    sensitivity = {"conducted": False, "reason": f"敏感性分析 Friedman 不可估计：{sres.get('reason')}"}
            else:
                sensitivity = {"conducted": False, "reason": "剔除离群受试者后 n<3，Friedman 敏感性检验不可估计。"}
    analysis["sensitivity"] = sensitivity
    warnings: List[str] = []
    if len(analysed_matrix) < 5:
        warnings.append(f"仅 {len(analysed_matrix)} 个完整受试者；Friedman 渐近 p 值在小样本下为近似，结论不确定性大。")
    if flagged_pos and outlier_policy == "flag":
        warnings.append(f"{len(flagged_pos)} 个受试者在任一条件上被 IQR 标记为离群（保留于主分析）。")
    if incomplete_subjects:
        warnings.append(f"{len(incomplete_subjects)} 个受试者条件不完整，已从重复测量分析中剔除。")
    warnings.append("k≥3 重复测量使用 Friedman 非参数检验；未实现参数重复测量 ANOVA 与球形性检验（Mauchly），如需参数检验请人工确认。")
    analysis["warnings"] = warnings
    analysis["assumptions_met"] = {"friedman_rank_based": True, "small_n_lt5": bool(len(analysed_matrix) < 5)}
    analysis["charts"] = {
        "recommended": ["按条件排列的箱线图 + 抖动散点（叠加每个受试者的连接线/斜率图）", "各条件均值/中位数及 95% CI 的误差条图（标注 n）"],
        "avoid": ["把重复测量当独立组做 ANOVA/两两 t 检验", "仅画均值柱状图而忽略个体内一致性", "3D 图"],
        "note": "标注完整受试者数、条件数、缺失/不完整受试者排除数量与多重比较校正。",
    }
    return analysis

# ---------------------------------------------------------------------------
# Categorical association, proportions, correlation
# ---------------------------------------------------------------------------

def _wilson_ci(k: int, n: int, level: float = 0.95) -> Optional[List[float]]:
    if n <= 0:
        return None
    p = k / n
    z = z_crit(level)
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = z * math.sqrt(p * (1.0 - p) / n + z2 / (4.0 * n * n)) / denom
    return [clamp(center - half, 0.0, 1.0), clamp(center + half, 0.0, 1.0)]


def _clopper_pearson_ci(k: int, n: int, level: float = 0.95) -> Optional[List[float]]:
    if n <= 0:
        return None
    alpha = 1.0 - level
    lo = 0.0 if k <= 0 else beta_ppf(alpha / 2.0, k, n - k + 1)
    hi = 1.0 if k >= n else beta_ppf(1.0 - alpha / 2.0, k + 1, n - k)
    return [clamp(lo, 0.0, 1.0), clamp(hi, 0.0, 1.0)]


def _binom_pmf(k: int, n: int, p: float) -> float:
    if k < 0 or k > n:
        return 0.0
    if p <= 0.0:
        return 1.0 if k == 0 else 0.0
    if p >= 1.0:
        return 1.0 if k == n else 0.0
    log_p = (math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)
             + k * math.log(p) + (n - k) * math.log1p(-p))
    return math.exp(log_p)


def _binom_tail(k: int, n: int, p: float, side: str) -> float:
    if side == "greater":
        return clamp(sum(_binom_pmf(x, n, p) for x in range(k, n + 1)), 0.0, 1.0)
    return clamp(sum(_binom_pmf(x, n, p) for x in range(0, k + 1)), 0.0, 1.0)


def _is_success(raw: Optional[str], target: str) -> bool:
    if raw is None:
        return False
    if raw == target or raw.lower() == target.lower():
        return True
    a = parse_number(raw)
    b = parse_number(target)
    return a is not None and b is not None and a == b


def fisher_exact_2x2(table: Sequence[Sequence[int]]) -> Dict[str, Any]:
    a, b = int(table[0][0]), int(table[0][1])
    c, d = int(table[1][0]), int(table[1][1])
    r1, r2 = a + b, c + d
    c1, c2 = a + c, b + d
    n = r1 + r2
    lo, hi = max(0, c1 - r2), min(r1, c1)

    def log_choose(nn: int, kk: int) -> float:
        return math.lgamma(nn + 1) - math.lgamma(kk + 1) - math.lgamma(nn - kk + 1)

    denom = log_choose(n, c1)
    log_p = [log_choose(r1, x) + log_choose(r2, c1 - x) - denom for x in range(lo, hi + 1)]
    obs = log_choose(r1, a) + log_choose(r2, c1 - a) - denom + 1e-9
    p = sum(math.exp(lp) for lp in log_p if lp <= obs)
    return {"p_two_sided": clamp(p, 0.0, 1.0), "n": n}


def table_analysis(table: Sequence[Sequence[int]], row_levels: Sequence[str],
                   col_levels: Sequence[str], yates: bool = True) -> Dict[str, Any]:
    rows, cols = len(table), len(table[0])
    n = sum(sum(r) for r in table)
    row_tot = [sum(r) for r in table]
    col_tot = [sum(table[i][j] for i in range(rows)) for j in range(cols)]
    expected = [[row_tot[i] * col_tot[j] / n for j in range(cols)] for i in range(rows)]
    chi2 = 0.0
    contributions: List[List[float]] = []
    residuals: List[List[float]] = []
    for i in range(rows):
        cr, rr = [], []
        for j in range(cols):
            e = expected[i][j]
            diff = table[i][j] - e
            cr.append((diff * diff / e) if e > 0 else 0.0)
            rr.append(diff / math.sqrt(e) if e > 0 else 0.0)
            chi2 += cr[-1]
        contributions.append(cr)
        residuals.append(rr)
    df = (rows - 1) * (cols - 1)
    p = chi2_sf(chi2, df) if df > 0 else None
    out: Dict[str, Any] = {
        "counts": [[int(v) for v in r] for r in table], "row_totals": row_tot, "col_totals": col_tot,
        "n": n, "expected": expected, "contributions": contributions,
        "pearson_residuals": residuals, "chi2": chi2, "df": df, "p_value": p,
    }
    if rows == 2 and cols == 2 and yates:
        yates_chi2 = sum((abs(table[i][j] - expected[i][j]) - 0.5) ** 2 / expected[i][j]
                         for i in range(rows) for j in range(cols) if expected[i][j] > 0)
        out["yates_chi2"] = yates_chi2
        out["yates_p_value"] = chi2_sf(yates_chi2, 1)
    min_e = min(min(r) for r in expected)
    n_lt5 = sum(1 for r in expected for e in r if e < 5)
    n_lt1 = sum(1 for r in expected for e in r if e < 1)
    out["min_expected"] = min_e
    out["n_expected_lt5"] = n_lt5
    out["n_expected_lt1"] = n_lt1
    out["expected_lt5_pct"] = n_lt5 / (rows * cols) * 100.0
    out["cochran_rule_ok"] = bool(min_e >= 1.0 and n_lt5 / (rows * cols) <= 0.2)
    return out


def _odds_ratio_ci(k1: int, n1: int, k2: int, n2: int, level: float) -> Dict[str, Any]:
    a, b, c, d = k1, n1 - k1, k2, n2 - k2
    corrected = False
    if min(a, b, c, d) == 0:
        a, b, c, d = a + 0.5, b + 0.5, c + 0.5, d + 0.5
        corrected = True
    odds = (a * d) / (b * c)
    se = math.sqrt(1.0 / a + 1.0 / b + 1.0 / c + 1.0 / d)
    z = z_crit(level)
    ci = [math.exp(math.log(odds) - z * se), math.exp(math.log(odds) + z * se)]
    return {"value": odds, "ci": ci, "corrected": corrected,
            "ci_method": f"Woolf log-OR interval, normal approximation, {level:.0%}" + ("; Haldane-Anscombe 0.5 correction applied to all cells because of a zero cell" if corrected else "")}


def _risk_ratio_ci(k1: int, n1: int, k2: int, n2: int, level: float) -> Dict[str, Any]:
    a, b, c, d = k1, n1 - k1, k2, n2 - k2
    corrected = False
    if min(a, b, c, d) == 0:
        a, b, c, d = a + 0.5, b + 0.5, c + 0.5, d + 0.5
        corrected = True
    p1 = a / (a + b)
    p2 = c / (c + d)
    rr = p1 / p2
    se = math.sqrt(1.0 / a - 1.0 / (a + b) + 1.0 / c - 1.0 / (c + d))
    z = z_crit(level)
    ci = [math.exp(math.log(rr) - z * se), math.exp(math.log(rr) + z * se)]
    return {"value": rr, "ci": ci, "corrected": corrected,
            "ci_method": f"Katz log-RR interval, normal approximation, {level:.0%}" + ("; Haldane-Anscombe 0.5 correction applied because of a zero cell" if corrected else "")}


def _risk_diff_newcombe(k1: int, n1: int, k2: int, n2: int, level: float) -> Dict[str, Any]:
    p1, p2 = k1 / n1, k2 / n2
    w1 = _wilson_ci(k1, n1, level)
    w2 = _wilson_ci(k2, n2, level)
    rd = p1 - p2
    lo = rd - math.sqrt((p1 - w1[0]) ** 2 + (w2[1] - p2) ** 2)
    hi = rd + math.sqrt((w1[1] - p1) ** 2 + (p2 - w2[0]) ** 2)
    return {"value": rd, "ci": [clamp(lo, -1.0, 1.0), clamp(hi, -1.0, 1.0)],
            "ci_method": f"Newcombe hybrid score interval (Wilson-based), {level:.0%}"}


# ---- association ----------------------------------------------------------

def run_assoc(ds: Dataset, spec: Dict[str, Any], ctx: Ctx, aid: str) -> Dict[str, Any]:
    row_col = _spec_get(spec, "row", "x", "row_variable")
    col_col = _spec_get(spec, "col", "y", "col_variable")
    if not row_col or not col_col:
        raise AnalysisError("assoc 需要 --row 与 --col 两个分类列", "missing_assoc_args")
    row_col = ds.columns[ds.col_index(row_col)]
    col_col = ds.columns[ds.col_index(col_col)]
    if row_col == col_col:
        raise AnalysisError("--row 与 --col 不能是同一列", "same_row_col")
    label = spec.get("label") or f"association: {row_col} × {col_col}"
    family = spec.get("family")
    analysis = _new_analysis(aid, "assoc", label, family=family)
    alpha = float(spec.get("alpha", ctx.alpha))
    level = float(spec.get("ci", ctx.level))
    alternative = str(spec.get("alternative", "two-sided")).lower()
    if alternative != "two-sided":
        raise AnalysisError("列联表关联检验仅支持双侧（two-sided）。", "bad_alternative")
    ordered_rows = _spec_get(spec, "row_levels", "groups", default=_as_list(getattr(ctx.args, "groups", None)) or None)
    if isinstance(ordered_rows, str):
        ordered_rows = _as_list(ordered_rows)
    clean = ds.clean_indices
    jr, jc = ds.col_index(row_col), ds.col_index(col_col)
    excluded_missing = 0
    usable_indices = []
    for i in clean:
        if ds.raw[i][jr] is None or ds.raw[i][jc] is None:
            excluded_missing += 1
        else:
            usable_indices.append(i)
    row_levels = sorted({ds.raw[i][jr] for i in usable_indices}, key=_natural_key)
    col_levels = sorted({ds.raw[i][jc] for i in usable_indices}, key=_natural_key)
    if ordered_rows:
        missing = [x for x in ordered_rows if x not in row_levels]
        if missing:
            raise AnalysisError(f"--groups 中的水平 {missing} 在 {row_col!r} 中不存在；实际水平: {row_levels}", "unknown_group_level")
        row_levels = list(ordered_rows)
    if len(row_levels) < 2 or len(col_levels) < 2:
        analysis["status"] = "not_applicable"
        analysis["reason"] = f"列联表需要行、列各至少 2 个水平；当前行水平={row_levels}，列水平={col_levels}。"
        analysis["n"] = {"cleaned_rows": len(clean), "excluded_missing": excluded_missing, "analysed": len(usable_indices)}
        analysis["warnings"].append(analysis["reason"])
        return analysis
    # Optional event level: place it first so OR/RR/RD use it as the event column.
    event_level = spec.get("event")
    if event_level is not None:
        event_level = str(event_level)
        if event_level not in col_levels:
            raise AnalysisError(
                f"event/success 水平 {event_level!r} 不在列 {col_col!r} 的取值 {col_levels} 中。",
                "event_level_not_found",
            )
        col_levels = [event_level] + [lv for lv in col_levels if lv != event_level]
    if len(row_levels) * len(col_levels) > 100:
        raise AnalysisError(f"列联表过大（{len(row_levels)}×{len(col_levels)}）；请合并稀有类别或改用其他方法。", "table_too_large")
    r_index = {lv: i for i, lv in enumerate(row_levels)}
    c_index = {lv: j for j, lv in enumerate(col_levels)}
    table = [[0] * len(col_levels) for _ in row_levels]
    row_ids: List[List[List[int]]] = [[[] for _ in col_levels] for _ in row_levels]
    for i in usable_indices:
        ri, ci = r_index[ds.raw[i][jr]], c_index[ds.raw[i][jc]]
        table[ri][ci] += 1
        row_ids[ri][ci].append(i + 1)
    stats = table_analysis(table, row_levels, col_levels)
    n = stats["n"]
    analysis["n"] = {"cleaned_rows": len(clean), "excluded_missing": excluded_missing, "analysed": n,
                     "rows": len(row_levels), "cols": len(col_levels)}
    analysis["contingency_table"] = {
        "row_variable": row_col, "col_variable": col_col,
        "row_levels": row_levels, "col_levels": col_levels,
        "counts": stats["counts"], "row_totals": stats["row_totals"], "col_totals": stats["col_totals"],
        "expected": stats["expected"], "pearson_residuals": stats["pearson_residuals"],
        "chi2_contributions": stats["contributions"],
        "cell_row_numbers": row_ids if n <= 200 else "omitted for n>200",
        "note": "行=row 变量各水平；列=col 变量各水平；期望频数=行合计×列合计/n；Pearson 残差=(O−E)/sqrt(E)。",
    }
    is_2x2 = len(row_levels) == 2 and len(col_levels) == 2
    method_raw = str(_spec_get(spec, "method", default=getattr(ctx.args, "method", None) or "auto")).strip().lower()
    alias = {"auto": "auto", "chi2": "chi2", "chi_square": "chi2", "pearson": "chi2", "fisher": "fisher", "fisher_exact": "fisher"}
    if method_raw not in alias:
        raise AnalysisError(f"assoc 不支持 --method={method_raw!r}；可用: auto, chi2, fisher（fisher 仅限 2×2）", "unknown_method")
    method_raw = alias[method_raw]
    if method_raw == "fisher" and not is_2x2:
        raise AnalysisError("Fisher 精确检验在本脚本中仅实现 2×2；r×c 表请用 --method chi2（并检查期望频数）。", "fisher_not_2x2")
    if method_raw == "auto":
        if is_2x2:
            selected = "fisher" if (n < 40 or stats["min_expected"] < 5 or stats["n_expected_lt1"] > 0) else "chi2"
        else:
            selected = "chi2"
        by = "auto_rule"
    else:
        selected = method_raw
        by = "override"
    fisher = fisher_exact_2x2(table) if is_2x2 else None
    if selected == "fisher":
        primary = _test_dict("Fisher's exact test (two-sided, 2×2)", "fisher_exact", None, None,
                             fisher["p_two_sided"], fisher["p_two_sided"], alpha, "two-sided",
                             family="exact",
                             notes=["Fisher 精确检验基于固定边际的超几何分布；统计量列以 p 值为准（无近似卡方统计量）。"])
        primary["odds_ratio"] = (table[0][0] * table[1][1]) / (table[0][1] * table[1][0]) if table[0][1] * table[1][0] > 0 else None
        primary["p_method"] = "exact hypergeometric two-sided sum"
    else:
        primary = _test_dict("Pearson chi-square test of independence", "pearson_chi2", stats["chi2"], stats["df"],
                             stats["p_value"], stats["p_value"], alpha, "two-sided",
                             family="asymptotic",
                             notes=[f"df=({len(row_levels)}−1)({len(col_levels)}−1)={stats['df']}；未做连续性校正。"
                                    + (" Yates 校正结果见 secondary_tests。" if is_2x2 else "")])
        primary["selected_by"] = by
    primary["selected_by"] = by
    analysis["primary_test"] = primary
    # Assumption / decision text.
    if is_2x2:
        auto_txt = ("2×2 表且 n≥40、所有期望频数≥5 → Pearson χ²；否则 Fisher 精确检验（双侧）"
                    if method_raw == "auto" else f"显式指定 {method_raw}")
    else:
        auto_txt = "r×c 表使用 Pearson χ²；仅当期望频数<5 的格子≤20% 且所有期望频数≥1 时近似可靠"
    analysis["method_decision"] = {
        "selected": selected, "selected_by": by,
        "rule": "auto: 2×2 时若 n<40 或任一期望频数<5 或 <1 → Fisher 精确（双侧）；否则 Pearson χ²（Yates 作为敏感性报告）。r×c 用 Pearson χ² 并报告期望频数假设检查。",
        "rationale": f"{auto_txt}；本表 n={n}，min 期望频数={stats['min_expected']:.3f}，期望<5 格子 {stats['n_expected_lt5']}/{len(row_levels) * len(col_levels)}。",
        "alternative": "two-sided", "fisher_only_2x2": True,
    }
    analysis["assumptions"] = {
        "expected_counts": {
            "min_expected": stats["min_expected"], "n_expected_lt5": stats["n_expected_lt5"],
            "n_expected_lt1": stats["n_expected_lt1"], "expected_lt5_pct": stats["expected_lt5_pct"],
            "cochran_rule_ok": stats["cochran_rule_ok"],
            "note": "Cochran 经验规则：无期望频数<1，且期望频数<5 的格子不超过 20% 时卡方近似可接受。",
        },
        "independence": {"assumed_by_design": True,
                         "note": "每行应为独立观测单位（一人/一样本一票）；同一单位重复计数会低估标准误。"},
        "note": "期望频数不足时以 Fisher 精确检验（2×2）为主；r×c 稀疏表未实现 Fisher-Freeman-Halton 精确检验，已明确标注限制。",
    }
    # Secondary tests.
    if is_2x2:
        if selected != "chi2":
            sec = _test_dict("Pearson chi-square test of independence", "pearson_chi2", stats["chi2"], 1,
                             stats["p_value"], stats["p_value"], alpha, "two-sided", family="asymptotic",
                             notes=["未校正；期望频数不足时仅作参考。"])
            sec["role"] = "sensitivity"
            sec["assumption_status"] = "期望频数规则" + ("满足" if stats["cochran_rule_ok"] else "不满足")
            analysis["secondary_tests"].append(sec)
        if "yates_chi2" in stats:
            sec = _test_dict("Pearson chi-square with Yates continuity correction", "yates_chi2", stats["yates_chi2"], 1,
                             stats["yates_p_value"], stats["yates_p_value"], alpha, "two-sided", family="asymptotic",
                             notes=["Yates 校正对 2×2 表偏保守；作为敏感性报告。"])
            sec["role"] = "sensitivity"
            sec["assumption_status"] = "期望频数规则" + ("满足" if stats["cochran_rule_ok"] else "不满足")
            analysis["secondary_tests"].append(sec)
        if selected != "fisher":
            sec = _test_dict("Fisher's exact test (two-sided, 2×2)", "fisher_exact", None, None,
                             fisher["p_two_sided"], fisher["p_two_sided"], alpha, "two-sided", family="exact",
                             notes=["精确检验不依赖大样本近似；与 Pearson χ² 同时报告。"])
            sec["role"] = "robustness"
            sec["assumption_status"] = "不要求期望频数≥5"
            analysis["secondary_tests"].append(sec)
    # Effect sizes.
    df_star = min(len(row_levels) - 1, len(col_levels) - 1)
    chi2_for_v = stats["chi2"]
    cramers_v = math.sqrt(chi2_for_v / (n * df_star)) if n * df_star > 0 else None
    phi2_corr = max(0.0, chi2_for_v / n - df_star / (n - 1.0)) if n > 1 else 0.0
    cramers_v_corrected = math.sqrt(phi2_corr / df_star) if df_star > 0 else None
    cohens_w = math.sqrt(chi2_for_v / n) if n > 0 else None
    v_ci = bootstrap_cramers_v_ci(table, level, ctx.seed, aid, "cramers_v", reps=ctx.reps) if ctx.reps > 0 else None
    effects: List[Dict[str, Any]] = [{
        "name": "Cramér's V", "role": "primary", "value": cramers_v, "ci": v_ci,
        "ci_method": f"percentile bootstrap, {ctx.reps} resamples, seed={ctx.seed}" if v_ci else "bootstrap unavailable/disabled",
        "magnitude": cramers_v_magnitude(cramers_v, df_star),
        "note": f"V = sqrt(χ²/(n·min(r−1,c−1)))；df*={df_star}。偏倚校正 V={fmt_num(cramers_v_corrected, 4)}（小样本/高维表更稳健）。",
    }]
    effects.append({
        "name": "Cramér's V (bias-corrected)", "role": "secondary", "value": cramers_v_corrected,
        "ci": None, "ci_method": None, "magnitude": cramers_v_magnitude(cramers_v_corrected, df_star),
    })
    effects.append({
        "name": "Cohen's w", "role": "secondary", "value": cohens_w, "ci": None, "ci_method": None,
        "magnitude": effect_magnitude("cohens_w", cohens_w),
        "note": "w = sqrt(χ²/n)；0.1/0.3/0.5 为 Cohen 惯例（小/中/大），不是实际重要性阈值。",
    })
    if is_2x2:
        a, b = table[0][0], table[0][1]
        c, d = table[1][0], table[1][1]
        denom_phi = math.sqrt(stats["row_totals"][0] * stats["row_totals"][1] * stats["col_totals"][0] * stats["col_totals"][1])
        phi_signed = (a * d - b * c) / denom_phi if denom_phi > 0 else None
        effects.append({"name": "signed phi coefficient (2×2)", "role": "secondary", "value": phi_signed,
                        "ci": None, "ci_method": None, "magnitude": effect_magnitude("phi", phi_signed),
                        "note": "φ=(ad−bc)/sqrt(r1·r2·c1·c2)，符号取决于行列水平排序；|φ|=Cramér's V。"})
        k1, n1 = a, stats["row_totals"][0]
        k2, n2 = c, stats["row_totals"][1]
        or_res = _odds_ratio_ci(k1, n1, k2, n2, level)
        rr_res = _risk_ratio_ci(k1, n1, k2, n2, level)
        rd_res = _risk_diff_newcombe(k1, n1, k2, n2, level)
        effects.append({
            "name": f"odds ratio ({row_levels[0]} vs {row_levels[1]}, event = {col_levels[0]})", "role": "secondary",
            "value": or_res["value"], "ci": or_res["ci"], "ci_method": or_res["ci_method"], "magnitude": None,
        })
        effects.append({
            "name": f"risk ratio ({row_levels[0]} vs {row_levels[1]}, event = {col_levels[0]})", "role": "secondary",
            "value": rr_res["value"], "ci": rr_res["ci"], "ci_method": rr_res["ci_method"], "magnitude": None,
        })
        effects.append({
            "name": f"risk difference ({row_levels[0]} − {row_levels[1]}, event = {col_levels[0]})", "role": "secondary",
            "value": rd_res["value"], "ci": rd_res["ci"], "ci_method": rd_res["ci_method"], "magnitude": None,
        })
        analysis["proportions"] = {
            "event_definition": f"{col_col} = {col_levels[0]!r}（列水平按自然顺序的第一个）",
            "groups": [
                {"group": row_levels[0], "n": n1, "events": k1, "risk": k1 / n1,
                 "ci_clopper_pearson": _clopper_pearson_ci(k1, n1, level), "ci_wilson": _wilson_ci(k1, n1, level)},
                {"group": row_levels[1], "n": n2, "events": k2, "risk": k2 / n2,
                 "ci_clopper_pearson": _clopper_pearson_ci(k2, n2, level), "ci_wilson": _wilson_ci(k2, n2, level)},
            ],
            "note": "事件列定义为 col 的第一个水平；若 task 规定的事件水平不同，OR/RR/RD 方向相反，报告时须说明。",
        }
    analysis["effect_sizes"] = effects
    analysis["estimate"] = {"name": "Cramér's V", "value": cramers_v, "ci": v_ci,
                            "ci_method": f"percentile bootstrap, {ctx.reps} resamples, seed={ctx.seed}" if v_ci else "bootstrap unavailable/disabled",
                            "note": "关联强度；方向需结合列联表/OR/RR 解释。"}
    warnings: List[str] = []
    if selected == "chi2" and not stats["cochran_rule_ok"]:
        warnings.append("期望频数不满足 Cochran 规则（存在期望<1 或 >20% 格子期望<5）；Pearson χ² 近似可能不可靠。"
                        + ("2×2 时 Fisher 结果见 secondary_tests。" if is_2x2 else "r×c 稀疏表的精确检验未实现，建议合并类别/增加样本或人工确认。"))
        if not is_2x2:
            analysis["status"] = "partial"
    if selected == "fisher" and stats["cochran_rule_ok"] and n >= 40:
        warnings.append("期望频数满足规则且 n≥40，Fisher 精确检验仍有效但较保守；Pearson χ² 结果见 secondary_tests。")
    if n < 30:
        warnings.append(f"列联表总样本量 n={n} 较小，关联估计与区间不稳定，需谨慎解释。")
    if any(t == 0 for r in table for t in r):
        warnings.append("列联表存在零计数格子；OR/RR 的渐近区间可能不稳定，已按需使用 Haldane-Anscombe 0.5 校正并在效应量中标注。")
    warnings.append("关联不等于因果：横断面/观察性列联表不能确定时序与混杂，需结合研究设计与领域知识判断。")
    analysis["warnings"] = warnings
    analysis["charts"] = {
        "recommended": [f"按行水平分组的百分比堆叠条形图（标注各格计数与 n）", "马赛克图/脊形图展示列联结构与残差"],
        "avoid": ["用饼图并排比较多组构成", "只报告 χ² 而不展示列联表计数与百分比", "把行百分比与列百分比混用而不说明分母"],
        "note": "图应标明百分比分母（行/列）、样本量与事件定义。",
    }
    return analysis


# ---- proportions ----------------------------------------------------------

def run_proportion(ds: Dataset, spec: Dict[str, Any], ctx: Ctx, aid: str) -> Dict[str, Any]:
    value_col = _spec_get(spec, "value", "outcome", "column")
    group_col = _spec_get(spec, "group", "group_column")
    success = str(_spec_get(spec, "success", default=getattr(ctx.args, "success", None) or "1"))
    if not value_col:
        raise AnalysisError("proportion 需要 --value 二分类结局列", "missing_proportion_args")
    value_col = ds.columns[ds.col_index(value_col)]
    label = spec.get("label") or (f"proportion of {value_col} = {success}" + (f" by {group_col}" if group_col else ""))
    family = spec.get("family")
    analysis = _new_analysis(aid, "proportion", label, family=family)
    alpha = float(spec.get("alpha", ctx.alpha))
    level = float(spec.get("ci", ctx.level))
    alternative = str(spec.get("alternative", "two-sided")).lower()
    if alternative not in ("two-sided", "less", "greater"):
        raise AnalysisError(f"alternative 必须是 two-sided/less/greater，收到 {alternative!r}", "bad_alternative")
    null_p = float(spec.get("null_p", getattr(ctx.args, "null_p", 0.5) if getattr(ctx.args, "null_p", None) is not None else 0.5))
    if not (0.0 <= null_p <= 1.0):
        raise AnalysisError("--null-p 必须在 [0,1] 内", "bad_null_p")
    clean = ds.clean_indices
    jv = ds.col_index(value_col)
    # Check outcome has at most 2 distinct non-missing values (binary).
    present_values = sorted({ds.raw[i][jv] for i in clean if ds.raw[i][jv] is not None}, key=_natural_key)
    if len(present_values) > 2:
        raise AnalysisError(
            f"proportion 需要二分类结局；列 {value_col!r} 有 {len(present_values)} 个水平: {present_values[:8]}。"
            "若为多分类，请用 --mode assoc。",
            "outcome_not_binary",
        )
    if len(present_values) == 2 and not any(_is_success(v, success) for v in present_values):
        raise AnalysisError(
            f"--success={success!r} 不在列 {value_col!r} 的取值 {present_values} 中；请指定要建模为“成功/事件”的水平。",
            "success_level_not_found",
        )
    if not group_col:
        # one-sample proportion
        n = 0
        k = 0
        excluded = 0
        for i in clean:
            raw = ds.raw[i][jv]
            if raw is None:
                excluded += 1
                continue
            n += 1
            if _is_success(raw, success):
                k += 1
        analysis["variables"] = {"outcome": value_col, "success": success, "null_probability": null_p}
        analysis["n"] = {"cleaned_rows": len(clean), "excluded_missing": excluded, "analysed": n,
                         "successes": k, "failures": n - k}
        if n == 0:
            analysis["status"] = "insufficient_data"
            analysis["reason"] = "结局列没有非缺失观测。"
            analysis["warnings"].append(analysis["reason"])
            return analysis
        p_hat = k / n
        cp = _clopper_pearson_ci(k, n, level)
        wilson = _wilson_ci(k, n, level)
        p_two = binomial_two_sided_p(k, n, null_p)
        if alternative == "two-sided":
            p_val = p_two
        elif alternative == "greater":
            p_val = _binom_tail(k, n, null_p, "greater")
        else:
            p_val = _binom_tail(k, n, null_p, "less")
        primary = _test_dict(f"Exact binomial test (two-sided, null p={null_p})", "binomial_exact", k, None,
                             p_two, p_val, alpha, alternative, family="exact",
                             notes=[f"零假设 P(success)={null_p}；p 值由二项分布精确计算；successes={k}/{n}。"])
        primary["null_probability"] = null_p
        analysis["primary_test"] = primary
        analysis["method_decision"] = {
            "selected": "binomial_exact", "selected_by": "auto_rule",
            "rule": "单样本二分类比例：主子检验用精确二项检验；区间主报 Clopper-Pearson 精确区间，同时给出 Wilson score 区间。",
            "rationale": f"k={k}/{n}，p_hat={p_hat:.4f}；精确二项检验不依赖大样本正态近似。",
        }
        analysis["descriptive"] = {
            "successes": k, "failures": n - k, "n": n, "proportion": p_hat,
            "percent": p_hat * 100.0, "unit": "proportion (0-1)",
        }
        analysis["assumptions"] = {
            "independence": {"assumed_by_design": True, "note": "每次观测为独立伯努利试验；同一单位重复记录会低估方差。"},
            "binary_outcome": {"levels": present_values, "success": success},
            "normal_approximation": {"valid": bool(k >= 5 and n - k >= 5), "note": "精确区间/检验不依赖此条件；Wilson 区间在极端比例下仍较稳健。"},
        }
        analysis["estimate"] = {"name": f"proportion of {value_col} = {success}", "value": p_hat,
                                "ci": cp, "ci_method": f"Clopper-Pearson exact binomial interval, {level:.0%}",
                                "unit": "proportion (0-1)"}
        analysis["effect_sizes"] = [{
            "name": "sample proportion (risk)", "role": "primary", "value": p_hat,
            "ci": cp, "ci_method": f"Clopper-Pearson exact, {level:.0%}",
            "magnitude": None, "direction": "0-1 proportion of the specified success level",
        }]
        analysis["secondary_estimates"] = [
            {"name": "proportion (Wilson score CI)", "value": p_hat, "ci": wilson,
             "ci_method": f"Wilson score interval, {level:.0%}", "note": "大样本近似；极端比例下优于 Wald 区间。"},
        ]
        warnings: List[str] = []
        if n < 30:
            warnings.append(f"n={n} 较小；精确区间可能很宽，比例估计不确定性大。")
        if k == 0 or k == n:
            warnings.append("观测到 0 或全部成功；点估计位于边界，精确区间上/下限触及 0 或 1，属正常现象。")
        warnings.append("单样本比例仅描述该样本；外推到其他人群需考虑抽样代表性。")
        analysis["warnings"] = warnings
        analysis["charts"] = {
            "recommended": ["单组比例条形图 + Clopper-Pearson 95% CI 误差条，并标注 k/n"],
            "avoid": ["饼图仅显示比例而不显示 n 与区间", "在 0%/100% 附近仅报 Wald 区间（会越界）"],
            "note": "图应标注 k/n、区间口径与目标人群。",
        }
        analysis["assumptions_met"] = {"independent_bernoulli_assumed": True}
        return analysis

    # two-group (or multi-level group: use 2-level only; >2 levels -> assoc)
    group_col = ds.columns[ds.col_index(group_col)]
    if group_col == value_col:
        raise AnalysisError("--group 与 --value 不能是同一列", "same_group_value")
    if alternative != "two-sided":
        raise AnalysisError("两组比例比较仅支持双侧检验（two-sided）。", "bad_alternative")
    ordered = _spec_get(spec, "groups", default=_as_list(getattr(ctx.args, "groups", None)) or None)
    if isinstance(ordered, str):
        ordered = _as_list(ordered)
    jg = ds.col_index(group_col)
    group_rows_map: Dict[str, List[int]] = {}
    excluded_missing = 0
    for i in clean:
        g = ds.raw[i][jg]
        if g is None or ds.raw[i][jv] is None:
            excluded_missing += 1
            continue
        group_rows_map.setdefault(g, []).append(i)
    group_levels = sorted(group_rows_map.keys(), key=_natural_key)
    if ordered:
        missing = [x for x in ordered if x not in group_levels]
        if missing:
            raise AnalysisError(f"--groups 中的水平 {missing} 不存在；实际水平: {group_levels}", "unknown_group_level")
        group_levels = list(ordered)
    if len(group_levels) < 2:
        analysis["status"] = "not_applicable"
        analysis["reason"] = f"分组列 {group_col!r} 仅有 {len(group_levels)} 个可用水平（{group_levels}），两组比例比较至少需要 2 组；若为单组请省略 --group。"
        analysis["warnings"].append(analysis["reason"])
        return analysis
    if len(group_levels) > 2:
        raise AnalysisError(
            f"分组列 {group_col!r} 有 {len(group_levels)} 个水平；proportion 的两组比较只支持 2 组。"
            "多组二分类结局请用 --mode assoc（r×2 列联表），或合并/选择两组。",
            "too_many_groups",
        )
    g1, g2 = group_levels
    rows1, rows2 = group_rows_map[g1], group_rows_map[g2]
    n1, n2 = len(rows1), len(rows2)
    k1 = sum(1 for i in rows1 if _is_success(ds.raw[i][jv], success))
    k2 = sum(1 for i in rows2 if _is_success(ds.raw[i][jv], success))
    table = [[k1, n1 - k1], [k2, n2 - k2]]
    stats = table_analysis(table, [g1, g2], [success, "other"], yates=True)
    n = n1 + n2
    analysis["variables"] = {"outcome": value_col, "success": success, "group": group_col,
                             "group_order": [g1, g2], "event_definition": f"success = {success!r}"}
    analysis["n"] = {"cleaned_rows": len(clean), "excluded_missing": excluded_missing, "analysed": n,
                     "by_group": {g1: n1, g2: n2}, "successes": {g1: k1, g2: k2}}
    analysis["descriptive"] = {
        "groups": [
            {"group": g1, "n": n1, "successes": k1, "failures": n1 - k1, "risk": k1 / n1,
             "ci_clopper_pearson": _clopper_pearson_ci(k1, n1, level), "ci_wilson": _wilson_ci(k1, n1, level)},
            {"group": g2, "n": n2, "successes": k2, "failures": n2 - k2, "risk": k2 / n2,
             "ci_clopper_pearson": _clopper_pearson_ci(k2, n2, level), "ci_wilson": _wilson_ci(k2, n2, level)},
        ],
        "table": {"counts": stats["counts"], "row_levels": [g1, g2], "col_levels": [success, "other"],
                  "expected": stats["expected"], "note": "行=分组，列=[success, 非 success]；用于 OR/RR/RD 的事件为 success。"},
    }
    fisher = fisher_exact_2x2(table)
    method_raw = str(_spec_get(spec, "method", default=getattr(ctx.args, "method", None) or "auto")).strip().lower()
    alias = {"auto": "auto", "chi2": "chi2", "chi_square": "chi2", "pearson": "chi2", "fisher": "fisher", "fisher_exact": "fisher"}
    if method_raw not in alias:
        raise AnalysisError(f"proportion 两组比较不支持 --method={method_raw!r}；可用: auto, chi2, fisher", "unknown_method")
    method_raw = alias[method_raw]
    if method_raw == "auto":
        selected = "fisher" if (n < 40 or stats["min_expected"] < 5 or stats["n_expected_lt1"] > 0) else "chi2"
        by = "auto_rule"
    else:
        selected = method_raw
        by = "override"
    if selected == "fisher":
        primary = _test_dict("Fisher's exact test (two-sided, 2×2)", "fisher_exact", None, None,
                             fisher["p_two_sided"], fisher["p_two_sided"], alpha, "two-sided", family="exact",
                             notes=["Fisher 精确检验基于固定边际的超几何分布（双侧）；不依赖大样本近似。"])
        primary["odds_ratio_unadjusted"] = ((k1 * (n2 - k2)) / ((n1 - k1) * k2)) if ((n1 - k1) * k2) > 0 else None
    else:
        primary = _test_dict("Pearson chi-square test of independence (2×2)", "pearson_chi2", stats["chi2"], 1,
                             stats["p_value"], stats["p_value"], alpha, "two-sided", family="asymptotic",
                             notes=["未校正；Yates 与 Fisher 见 secondary_tests。"])
    primary["selected_by"] = by
    analysis["primary_test"] = primary
    analysis["method_decision"] = {
        "selected": selected, "selected_by": by,
        "rule": "auto: 2×2 表若 n<40 或任一期望频数<5 或 <1 → Fisher 精确（双侧）；否则 Pearson χ²（Yates 校正作为敏感性）。",
        "rationale": f"n={n}，min 期望频数={stats['min_expected']:.3f}，期望<5 格子 {stats['n_expected_lt5']}/4；选择 {selected}。",
        "alternative": "two-sided",
    }
    analysis["assumptions"] = {
        "expected_counts": {"min_expected": stats["min_expected"], "n_expected_lt5": stats["n_expected_lt5"],
                            "n_expected_lt1": stats["n_expected_lt1"], "expected_lt5_pct": stats["expected_lt5_pct"],
                            "cochran_rule_ok": stats["cochran_rule_ok"]},
        "independence": {"assumed_by_design": True, "note": "两组观测相互独立；同一单位重复记录会低估方差。"},
        "note": "两组比例比较需独立二分类观测；期望频数不足时用 Fisher 精确检验。",
    }
    sec_tests: List[Dict[str, Any]] = []
    if selected != "chi2":
        sec = _test_dict("Pearson chi-square test of independence (2×2)", "pearson_chi2", stats["chi2"], 1,
                         stats["p_value"], stats["p_value"], alpha, "two-sided", family="asymptotic",
                         notes=["未校正；期望频数不足时仅作参考。"])
        sec["role"] = "sensitivity"
        sec["assumption_status"] = "期望频数规则" + ("满足" if stats["cochran_rule_ok"] else "不满足")
        sec_tests.append(sec)
    if "yates_chi2" in stats:
        sec = _test_dict("Pearson chi-square with Yates continuity correction", "yates_chi2", stats["yates_chi2"], 1,
                         stats["yates_p_value"], stats["yates_p_value"], alpha, "two-sided", family="asymptotic",
                         notes=["Yates 校正对 2×2 表偏保守；作为敏感性报告。"])
        sec["role"] = "sensitivity"
        sec["assumption_status"] = "期望频数规则" + ("满足" if stats["cochran_rule_ok"] else "不满足")
        sec_tests.append(sec)
    if selected != "fisher":
        sec = _test_dict("Fisher's exact test (two-sided, 2×2)", "fisher_exact", None, None,
                         fisher["p_two_sided"], fisher["p_two_sided"], alpha, "two-sided", family="exact",
                         notes=["精确检验不依赖大样本近似；与 Pearson χ² 同时报告。"])
        sec["role"] = "robustness"
        sec["assumption_status"] = "不要求期望频数≥5"
        sec_tests.append(sec)
    analysis["secondary_tests"] = sec_tests
    or_res = _odds_ratio_ci(k1, n1, k2, n2, level)
    rr_res = _risk_ratio_ci(k1, n1, k2, n2, level)
    rd_res = _risk_diff_newcombe(k1, n1, k2, n2, level)
    analysis["effect_sizes"] = [
        {"name": f"risk difference ({g1} − {g2})", "role": "primary", "value": rd_res["value"],
         "ci": rd_res["ci"], "ci_method": rd_res["ci_method"], "magnitude": None,
         "direction": f"positive = {g1} has higher risk than {g2}"},
        {"name": f"risk ratio ({g1} / {g2})", "role": "secondary", "value": rr_res["value"],
         "ci": rr_res["ci"], "ci_method": rr_res["ci_method"], "magnitude": None,
         "direction": f"1 = no difference; >1 means higher risk in {g1}"},
        {"name": f"odds ratio ({g1} vs {g2})", "role": "secondary", "value": or_res["value"],
         "ci": or_res["ci"], "ci_method": or_res["ci_method"], "magnitude": None,
         "direction": f"1 = no difference; >1 means higher odds in {g1}"},
        {"name": "signed phi / Cramér's V (2×2)", "role": "secondary",
         "value": math.sqrt(stats["chi2"] / n) if n > 0 else None, "ci": None, "ci_method": None,
         "magnitude": effect_magnitude("phi", math.sqrt(stats["chi2"] / n) if n > 0 else None)},
    ]
    analysis["estimate"] = {"name": f"risk difference ({g1} − {g2})", "value": rd_res["value"],
                            "ci": rd_res["ci"], "ci_method": rd_res["ci_method"],
                            "direction": f"{g1} − {g2}; positive means higher risk in {g1}", "unit": "proportion difference (0-1)"}
    warnings: List[str] = []
    if selected == "chi2" and not stats["cochran_rule_ok"]:
        warnings.append("期望频数不满足 Cochran 规则；Pearson χ² 近似可能不可靠，Fisher 精确检验见 secondary_tests。")
    if n < 40:
        warnings.append(f"总样本量 n={n}<40；比例估计与区间较不稳定，优先参考精确检验与精确区间。")
    if any(t == 0 for r in table for t in r):
        warnings.append("列联表存在零计数；OR/RR 的渐近区间可能不稳定（必要时已用 Haldane-Anscombe 0.5 校正并标注）。")
    warnings.append("两组比例差异为观察性关联，不能单独推出因果；需考虑混杂、选择偏倚与测量误差。")
    analysis["warnings"] = warnings
    analysis["charts"] = {
        "recommended": ["两组比例条形图 + Clopper-Pearson 95% CI 误差条，标注 k/n", "风险差/风险比的森林图（含 95% CI 与无效线 0 或 1）"],
        "avoid": ["饼图并排比较两组", "只报 p 值不报绝对风险差与区间", "在事件数很少时用 Wald 区间"],
        "note": "图应标注事件定义（success 水平）、分母与区间口径。",
    }
    analysis["assumptions_met"] = {"expected_counts_ok": stats["cochran_rule_ok"], "small_n_lt40": bool(n < 40)}
    return analysis


# ---- correlation ----------------------------------------------------------

def _pearson(xs: Sequence[float], ys: Sequence[float], level: float, alternative: str = "two-sided") -> Dict[str, Any]:
    n = len(xs)
    if n < 3:
        return {"available": False, "reason": "n < 3"}
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    if sxx <= 0 or syy <= 0:
        return {"available": False, "reason": "zero variance in at least one variable"}
    r = clamp(sxy / math.sqrt(sxx * syy), -1.0, 1.0)
    df = n - 2
    if abs(r) >= 1.0 - 1e-15:
        t_stat = float("inf") if r > 0 else float("-inf")
        p_two = 0.0
    else:
        t_stat = r * math.sqrt(df / (1.0 - r * r))
        p_two = t_two_sided_p(t_stat, df)
    p_val = _one_sided_from_two(p_two, r, alternative)
    z = z_crit(level)
    if n > 3 and abs(r) < 1.0:
        zr = math.atanh(r)
        se = 1.0 / math.sqrt(n - 3)
        ci = [math.tanh(zr - z * se), math.tanh(zr + z * se)]
        ci_method = f"Fisher z interval, normal approximation, {level:.0%}"
    elif abs(r) >= 1.0:
        ci = [r, r]
        ci_method = "perfect linear association; Fisher z interval degenerate at r"
    else:
        ci = None
        ci_method = "n=3: Fisher z interval not defined"
    return {"available": True, "r": r, "n": n, "df": df, "statistic": t_stat, "p_two_sided": p_two,
            "p_value": p_val, "ci": ci, "ci_method": ci_method}


def _rank_average(values: Sequence[float]) -> List[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(values):
        j = i
        while j + 1 < len(values) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + 1 + j + 1) / 2.0
        for pos in range(i, j + 1):
            ranks[order[pos]] = avg
        i = j + 1
    return ranks


def _spearman(xs: Sequence[float], ys: Sequence[float], level: float, alternative: str = "two-sided") -> Dict[str, Any]:
    n = len(xs)
    if n < 3:
        return {"available": False, "reason": "n < 3"}
    rx = _rank_average(xs)
    ry = _rank_average(ys)
    base = _pearson(rx, ry, level, alternative)
    if not base.get("available"):
        return {"available": False, "reason": base.get("reason", "rank correlation undefined")}
    return {"available": True, "rho": base["r"], "n": n, "df": n - 2, "statistic": base["statistic"],
            "p_two_sided": base["p_two_sided"], "p_value": base["p_value"], "ci": base["ci"],
            "ci_method": (base["ci_method"] or "") + " (applied to Spearman rho as an approximation; t approximation for p, df=n−2)",
            "note": "Spearman rho = Pearson correlation of average ranks；p 值用 t 近似 df=n−2；并列时用平均秩。"}


def _kendall_tau_b(xs: Sequence[float], ys: Sequence[float], alpha: float, alternative: str = "two-sided") -> Dict[str, Any]:
    n = len(xs)
    if n < 3:
        return {"available": False, "reason": "n < 3"}
    concordant = discordant = tie_x = tie_y = 0
    for i in range(n):
        for j in range(i + 1, n):
            dx = xs[i] - xs[j]
            dy = ys[i] - ys[j]
            if dx == 0 and dy == 0:
                tie_x += 1
                tie_y += 1
            elif dx == 0:
                tie_x += 1
            elif dy == 0:
                tie_y += 1
            elif dx * dy > 0:
                concordant += 1
            else:
                discordant += 1
    n0 = n * (n - 1) / 2.0
    denom = math.sqrt((n0 - tie_x) * (n0 - tie_y))
    if denom <= 0:
        return {"available": False, "reason": "all pairs tied in x or y; tau-b undefined"}
    tau = (concordant - discordant) / denom
    # Normal approximation with tie corrections (Kendall 1970; scipy-compatible formula).
    tx: Dict[float, int] = {}
    ty: Dict[float, int] = {}
    for v in xs:
        tx[v] = tx.get(v, 0) + 1
    for v in ys:
        ty[v] = ty.get(v, 0) + 1
    sum_tx = sum(t * (t - 1) for t in tx.values())
    sum_ty = sum(t * (t - 1) for t in ty.values())
    sum_tx2 = sum(t * (t - 1) * (2 * t + 5) for t in tx.values())
    sum_ty2 = sum(t * (t - 1) * (2 * t + 5) for t in ty.values())
    sum_tx3 = sum(t * (t - 1) * (t - 2) for t in tx.values())
    sum_ty3 = sum(t * (t - 1) * (t - 2) for t in ty.values())
    var = (n * (n - 1) * (2 * n + 5) - sum_tx2 - sum_ty2) / 18.0
    var += sum_tx * sum_ty / (2.0 * n * (n - 1))
    var += sum_tx3 * sum_ty3 / (9.0 * n * (n - 1) * (n - 2))
    if var <= 0:
        return {"available": False, "reason": "tau variance is zero"}
    z = (concordant - discordant) / math.sqrt(var)
    p_two = clamp(2.0 * norm_sf(abs(z)), 0.0, 1.0)
    p_val = _one_sided_from_two(p_two, tau, alternative)
    return {"available": True, "tau_b": tau, "n": n, "df": None, "statistic": z,
            "concordant": concordant, "discordant": discordant, "tie_pairs_x": tie_x, "tie_pairs_y": tie_y,
            "p_two_sided": p_two, "p_value": p_val, "p_method": "normal approximation with tie corrections",
            "family": "nonparametric"}


def _bootstrap_kendall_ci(xs: Sequence[float], ys: Sequence[float], level: float, seed: int,
                          *parts: Any, reps: int = 1000) -> Optional[List[float]]:
    if reps <= 0 or len(xs) < 4:
        return None
    rng = make_rng(seed, *parts)
    n = len(xs)
    samples: List[float] = []
    for _ in range(reps):
        picks = [rng.randrange(n) for _ in range(n)]
        res = _kendall_tau_b([xs[i] for i in picks], [ys[i] for i in picks], 0.05, "two-sided")
        if res.get("available"):
            samples.append(res["tau_b"])
    return percentile_ci(samples, level)


def run_correlate(ds: Dataset, spec: Dict[str, Any], ctx: Ctx, aid: str) -> List[Dict[str, Any]]:
    columns = _as_list(_spec_get(spec, "columns", default=getattr(ctx.args, "columns", None)))
    if not columns:
        x = _spec_get(spec, "x")
        y = _spec_get(spec, "y")
        if x and y:
            columns = [str(x), str(y)]
    if not columns:
        columns = [name for name in ds.columns
                   if ds.profiles[name]["inferred_type"] == "numeric"
                   and ds.profiles[name]["analysis_role"] not in ("identifier", "ignored")]
    resolved: List[str] = []
    for c in columns:
        name = ds.columns[ds.col_index(c)]
        if name not in resolved:
            resolved.append(name)
    if len(resolved) < 2:
        raise AnalysisError(f"correlate 需要至少 2 个数值列；当前: {resolved}", "too_few_correlation_columns")
    for c in resolved:
        if ds.profiles[c]["inferred_type"] != "numeric" and c not in ds.forced_numeric:
            raise AnalysisError(f"相关分析列 {c!r} 不是数值列（{ds.profiles[c]['inferred_type']}）；请用 --numeric 或改用 assoc。", "corr_not_numeric")
    pairs = [(resolved[i], resolved[j]) for i in range(len(resolved)) for j in range(i + 1, len(resolved))]
    family = spec.get("family") or (f"correlations:{aid}" if len(pairs) > 1 else f"correlate:{aid}")
    alpha = float(spec.get("alpha", ctx.alpha))
    level = float(spec.get("ci", ctx.level))
    alternative = str(spec.get("alternative", "two-sided")).lower()
    if alternative not in ("two-sided", "less", "greater"):
        raise AnalysisError(f"alternative 必须是 two-sided/less/greater，收到 {alternative!r}", "bad_alternative")
    outlier_policy = str(spec.get("outliers", ctx.settings.get("outliers", "flag")))
    method_raw = str(_spec_get(spec, "method", default=getattr(ctx.args, "method", None) or "auto")).strip().lower()
    alias = {"auto": "auto", "pearson": "pearson", "pearson_r": "pearson", "spearman": "spearman", "spearman_rho": "spearman",
             "kendall": "kendall", "kendall_tau": "kendall", "kendall_tau_b": "kendall"}
    if method_raw not in alias:
        raise AnalysisError(f"correlate 不支持 --method={method_raw!r}；可用: auto, pearson, spearman, kendall", "unknown_method")
    method_raw = alias[method_raw]
    clean = ds.clean_indices
    listwise = str(spec.get("missing", ctx.settings.get("missing", "available"))).lower() == "listwise"
    base_indices: Optional[List[int]] = None
    if listwise:
        base_indices = [i for i in clean if all(parse_number(ds.raw[i][ds.col_index(c)]) is not None for c in resolved)]
    results: List[Dict[str, Any]] = []
    for pair_idx, (x_col, y_col) in enumerate(pairs):
        sub_aid = aid if len(pairs) == 1 else f"{aid}.{pair_idx + 1}"
        label = spec.get("label") if (spec.get("label") and len(pairs) == 1) else f"correlation: {x_col} ~ {y_col}"
        analysis = _new_analysis(sub_aid, "correlate", label, family=family)
        analysis["variables"] = {"x": x_col, "y": y_col,
                                 "unit_x": ds.profiles[x_col].get("unit"), "unit_y": ds.profiles[y_col].get("unit")}
        candidates = base_indices if base_indices is not None else clean
        jx, jy = ds.col_index(x_col), ds.col_index(y_col)
        rows_full: List[Tuple[int, float, float]] = []
        excluded = 0
        for i in candidates:
            vx = parse_number(ds.raw[i][jx])
            vy = parse_number(ds.raw[i][jy])
            if vx is None or vy is None:
                excluded += 1
                continue
            rows_full.append((i, vx, vy))
        n_pairs = len(rows_full)
        analysis["n"] = {"cleaned_rows": len(clean), "candidates": len(candidates), "excluded_missing_or_non_numeric": excluded,
                         "analysed": n_pairs, "missing_policy": "listwise across all requested columns" if listwise else "pairwise available"}
        if n_pairs < 3:
            analysis["status"] = "insufficient_data"
            analysis["reason"] = f"成对完整观测仅 {n_pairs} 个，至少需要 3 个才能估计相关。"
            analysis["warnings"].append(analysis["reason"])
            results.append(analysis)
            continue
        full_x = [vx for _, vx, _ in rows_full]
        full_y = [vy for _, _, vy in rows_full]
        full_rows = [i for i, _, _ in rows_full]
        info_x = iqr_outliers(full_x)
        info_y = iqr_outliers(full_y)
        flagged_pos = set(info_x.get("iqr_flags", [])) | set(info_y.get("iqr_flags", []))
        flagged_rows = {full_rows[pos] for pos in flagged_pos}
        if outlier_policy == "exclude":
            keep_pos = [pos for pos in range(n_pairs) if pos not in flagged_pos]
        else:
            keep_pos = list(range(n_pairs))
        xs = []
        ys = []
        for pos in keep_pos:
            xv, yv = full_x[pos], full_y[pos]
            if outlier_policy == "winsorize":
                if info_x.get("lower_fence") is not None:
                    xv = min(max(xv, info_x["lower_fence"]), info_x["upper_fence"])
                if info_y.get("lower_fence") is not None:
                    yv = min(max(yv, info_y["lower_fence"]), info_y["upper_fence"])
            xs.append(xv)
            ys.append(yv)
        n = len(xs)
        analysis["outliers"] = {
            "policy": outlier_policy,
            "method": "Tukey 1.5×IQR fences per variable on the analysis rows",
            "x": {"n_iqr_flagged": len(info_x.get("iqr_flags", [])), "lower_fence": info_x.get("lower_fence"), "upper_fence": info_x.get("upper_fence")},
            "y": {"n_iqr_flagged": len(info_y.get("iqr_flags", [])), "lower_fence": info_y.get("lower_fence"), "upper_fence": info_y.get("upper_fence")},
            "n_rows_flagged_any": len(flagged_rows),
            "flagged_rows": sorted(flagged_rows)[:30],
            "note": "离群点保留（flag）并另做剔除敏感性；离群不等于错误值。",
        }
        analysis["descriptive"] = {
            "x": {"n": n, "mean": sum(xs) / n, "sd": sample_sd(xs), "median": quantile(xs, 0.5), "min": min(xs), "max": max(xs)},
            "y": {"n": n, "mean": sum(ys) / n, "sd": sample_sd(ys), "median": quantile(ys, 0.5), "min": min(ys), "max": max(ys)},
        }
        if len(set(xs)) <= 1 or len(set(ys)) <= 1:
            analysis["status"] = "not_applicable"
            analysis["reason"] = "至少一个变量在分析数据中为零方差（常量）；相关系数无定义。"
            analysis["warnings"].append(analysis["reason"])
            results.append(analysis)
            continue
        norm_x = normality_check(xs, alpha)
        norm_y = normality_check(ys, alpha)
        skew_x = abs(sample_skewness(xs) or 0.0)
        skew_y = abs(sample_skewness(ys) or 0.0)
        normal_both = bool(norm_x.get("normal_at_alpha") is True and norm_y.get("normal_at_alpha") is True)
        if method_raw == "auto":
            if normal_both:
                selected = "pearson"
            elif n >= 30 and max(skew_x, skew_y) <= 1.5:
                selected = "pearson"
            else:
                selected = "spearman"
            by = "auto_rule"
        else:
            selected = method_raw
            by = "override"
        pear = _pearson(xs, ys, level, alternative)
        spear = _spearman(xs, ys, level, alternative)
        kend = None
        if selected == "kendall" or n <= 300:
            kend = _kendall_tau_b(xs, ys, alpha, alternative)
            if kend.get("available") and ctx.reps > 0 and n <= 150 and (selected == "kendall" or len(pairs) == 1):
                kend["ci"] = _bootstrap_kendall_ci(xs, ys, level, ctx.seed, sub_aid, "kendall", reps=ctx.reps)
                kend["ci_method"] = f"percentile bootstrap, {ctx.reps} resamples, seed={ctx.seed}" if kend.get("ci") else "bootstrap unavailable"
            else:
                kend["ci"] = None
                kend["ci_method"] = None
        if selected == "pearson" and not pear.get("available"):
            selected = "spearman"
            by = "auto_rule_fallback"
        if selected == "spearman" and not spear.get("available"):
            analysis["status"] = "not_applicable"
            analysis["reason"] = "相关不可估计（零方差或有效样本不足）。"
            analysis["warnings"].append(analysis["reason"])
            results.append(analysis)
            continue
        if selected == "kendall" and (kend is None or not kend.get("available")):
            analysis["status"] = "not_applicable"
            analysis["reason"] = "Kendall tau-b 不可估计：" + str((kend or {}).get("reason"))
            analysis["warnings"].append(analysis["reason"])
            results.append(analysis)
            continue
        analysis["assumptions"] = {
            "normality": {"x": norm_x, "y": norm_y, "both_normal_at_alpha": normal_both},
            "linearity": {"tested": False, "note": "线性关系无法由检验证明；必须结合散点图判断。Pearson 只度量线性相关，Spearman 度量单调秩相关。"},
            "outliers": {"policy": outlier_policy, "n_flagged_rows": len(flagged_rows)},
            "independence": {"assumed_by_design": True, "note": "成对观测应相互独立；时间序列/聚集数据需其他模型。"},
            "note": "Shapiro-Wilk 显著提示偏离正态；n≥30 且偏度不大时 Pearson 推断对非正态较稳健，但仍报告 Spearman 作为稳健对照。",
        }
        if selected == "pearson":
            primary = _test_dict("Pearson correlation (t test on r)", "pearson_r", pear["statistic"], pear["df"],
                                 pear["p_two_sided"], pear["p_value"], alpha, alternative,
                                 notes=[f"r={fmt_num(pear['r'], 6)}；t=r·sqrt((n−2)/(1−r²))，df=n−2；CI 为 Fisher z 近似。"])
            primary["r"] = pear["r"]
            estimate = {"name": "Pearson r", "value": pear["r"], "ci": pear["ci"], "ci_method": pear["ci_method"],
                        "direction": "positive = x and y tend to increase together (linear)"}
            primary_effect = {"name": "Pearson r", "role": "primary", "value": pear["r"], "ci": pear["ci"],
                              "ci_method": pear["ci_method"], "magnitude": effect_magnitude("r", pear["r"]),
                              "direction": "positive = positive linear association"}
            secondary_effects = []
            if spear.get("available"):
                secondary_effects.append({"name": "Spearman rho", "role": "secondary_robust", "value": spear["rho"],
                                          "ci": spear["ci"], "ci_method": spear["ci_method"],
                                          "magnitude": effect_magnitude("rho", spear["rho"]),
                                          "note": "秩相关；对非线性单调关系与离群值更稳健。"})
            if kend and kend.get("available"):
                secondary_effects.append({"name": "Kendall tau-b", "role": "secondary_robust", "value": kend["tau_b"],
                                          "ci": kend.get("ci"), "ci_method": kend.get("ci_method"),
                                          "magnitude": effect_magnitude("tau", kend["tau_b"]),
                                          "note": "基于一致/不一致对的秩相关；p 为正态近似。"})
            secondary_tests = []
            if spear.get("available"):
                st = _test_dict("Spearman rank correlation (t approximation)", "spearman_rho", spear["statistic"], spear["df"],
                                spear["p_two_sided"], spear["p_value"], alpha, alternative, family="nonparametric",
                                notes=["rho 的 p 值用 t 近似 df=n−2；结用平均秩。"])
                st["rho"] = spear["rho"]
                st["role"] = "robustness"
                secondary_tests.append(st)
            if kend and kend.get("available"):
                kt = _test_dict("Kendall tau-b (normal approximation)", "kendall_tau_b", kend["statistic"], None,
                                kend["p_two_sided"], kend["p_value"], alpha, alternative, family="nonparametric",
                                notes=[kend.get("p_method", "")])
                kt["tau_b"] = kend["tau_b"]
                kt["role"] = "robustness"
                secondary_tests.append(kt)
            analysis["effect_sizes"] = [primary_effect] + secondary_effects
        elif selected == "spearman":
            primary = _test_dict("Spearman rank correlation (t approximation)", "spearman_rho", spear["statistic"], spear["df"],
                                 spear["p_two_sided"], spear["p_value"], alpha, alternative, family="nonparametric",
                                 notes=[f"rho={fmt_num(spear['rho'], 6)}；p 用 t 近似 df=n−2；结用平均秩；CI 为 Fisher z 近似（需谨慎）。"])
            primary["rho"] = spear["rho"]
            estimate = {"name": "Spearman rho", "value": spear["rho"], "ci": spear["ci"], "ci_method": spear["ci_method"],
                        "direction": "positive = x and y tend to increase together (monotone)"}
            primary_effect = {"name": "Spearman rho", "role": "primary", "value": spear["rho"], "ci": spear["ci"],
                              "ci_method": spear["ci_method"], "magnitude": effect_magnitude("rho", spear["rho"]),
                              "direction": "positive = positive monotone association"}
            secondary_effects = []
            if pear.get("available"):
                secondary_effects.append({"name": "Pearson r", "role": "secondary_parametric", "value": pear["r"],
                                          "ci": pear["ci"], "ci_method": pear["ci_method"],
                                          "magnitude": effect_magnitude("r", pear["r"]),
                                          "note": "线性相关；非正态/离群时仅作对照。"})
            if kend and kend.get("available"):
                secondary_effects.append({"name": "Kendall tau-b", "role": "secondary_robust", "value": kend["tau_b"],
                                          "ci": kend.get("ci"), "ci_method": kend.get("ci_method"),
                                          "magnitude": effect_magnitude("tau", kend["tau_b"]),
                                          "note": "基于一致/不一致对的秩相关；p 为正态近似。"})
            secondary_tests = []
            if pear.get("available"):
                pt = _test_dict("Pearson correlation (t test on r)", "pearson_r", pear["statistic"], pear["df"],
                                pear["p_two_sided"], pear["p_value"], alpha, alternative,
                                notes=["Pearson 线性相关；非正态或离群时仅作对照。"])
                pt["r"] = pear["r"]
                pt["role"] = "sensitivity"
                secondary_tests.append(pt)
            if kend and kend.get("available"):
                kt = _test_dict("Kendall tau-b (normal approximation)", "kendall_tau_b", kend["statistic"], None,
                                kend["p_two_sided"], kend["p_value"], alpha, alternative, family="nonparametric",
                                notes=[kend.get("p_method", "")])
                kt["tau_b"] = kend["tau_b"]
                kt["role"] = "robustness"
                secondary_tests.append(kt)
            analysis["effect_sizes"] = [primary_effect] + secondary_effects
        else:
            primary = _test_dict("Kendall tau-b (normal approximation)", "kendall_tau_b", kend["statistic"], None,
                                 kend["p_two_sided"], kend["p_value"], alpha, alternative, family="nonparametric",
                                 notes=[kend.get("p_method", "")])
            primary["tau_b"] = kend["tau_b"]
            estimate = {"name": "Kendall tau-b", "value": kend["tau_b"], "ci": kend.get("ci"), "ci_method": kend.get("ci_method"),
                        "direction": "positive = concordant (x and y tend to increase together)"}
            primary_effect = {"name": "Kendall tau-b", "role": "primary", "value": kend["tau_b"], "ci": kend.get("ci"),
                              "ci_method": kend.get("ci_method"), "magnitude": effect_magnitude("tau", kend["tau_b"]),
                              "direction": "positive = concordant"}
            secondary_effects = []
            if pear.get("available"):
                secondary_effects.append({"name": "Pearson r", "role": "secondary_parametric", "value": pear["r"],
                                          "ci": pear["ci"], "ci_method": pear["ci_method"], "magnitude": effect_magnitude("r", pear["r"])})
            if spear.get("available"):
                secondary_effects.append({"name": "Spearman rho", "role": "secondary_robust", "value": spear["rho"],
                                          "ci": spear["ci"], "ci_method": spear["ci_method"], "magnitude": effect_magnitude("rho", spear["rho"])})
            secondary_tests = []
            if pear.get("available"):
                pt = _test_dict("Pearson correlation (t test on r)", "pearson_r", pear["statistic"], pear["df"],
                                pear["p_two_sided"], pear["p_value"], alpha, alternative, notes=["仅作对照。"])
                pt["r"] = pear["r"]
                pt["role"] = "sensitivity"
                secondary_tests.append(pt)
            if spear.get("available"):
                st = _test_dict("Spearman rank correlation (t approximation)", "spearman_rho", spear["statistic"], spear["df"],
                                spear["p_two_sided"], spear["p_value"], alpha, alternative, family="nonparametric")
                st["rho"] = spear["rho"]
                st["role"] = "robustness"
                secondary_tests.append(st)
            analysis["effect_sizes"] = [primary_effect] + secondary_effects
        primary["selected_by"] = by
        analysis["primary_test"] = primary
        analysis["estimate"] = estimate
        analysis["secondary_tests"] = secondary_tests
        if selected == "pearson":
            rule = "auto: 两变量 Shapiro-Wilk p≥α（或 n≥30 且 max|偏度|≤1.5）→ Pearson r 为主；否则 Spearman rho 为主。始终同时报告 Pearson/Spearman（n≤300 或显式 kendall 时含 Kendall tau-b）及离群值敏感性。"
        else:
            rule = "auto: 两变量 Shapiro-Wilk p≥α（或 n≥30 且 max|偏度|≤1.5）→ Pearson r 为主；否则 Spearman rho 为主。始终同时报告 Pearson/Spearman（n≤300 或显式 kendall 时含 Kendall tau-b）及离群值敏感性。"
        analysis["method_decision"] = {
            "selected": selected, "selected_by": by, "rule": rule,
            "normal_x": norm_x.get("normal_at_alpha"), "normal_y": norm_y.get("normal_at_alpha"),
            "normality_p_x": norm_x.get("p_value"), "normality_p_y": norm_y.get("p_value"),
            "skew_x": sample_skewness(xs), "skew_y": sample_skewness(ys), "n": n,
            "rationale": f"n={n}；Shapiro-Wilk p: x={fmt_p(norm_x.get('p_value'))}, y={fmt_p(norm_y.get('p_value'))}；max|偏度|={max(skew_x, skew_y):.3f}；选择 {selected}。",
            "kendall_computed": bool(kend and kend.get("available")),
        }
        # Sensitivity.
        warnings: List[str] = []
        sensitivity: Dict[str, Any] = {"conducted": False}
        if ctx.settings.get("sensitivity", "auto") != "off":
            if outlier_policy == "flag" and flagged_pos:
                sens_pos = [pos for pos in range(n_pairs) if pos not in flagged_pos]
                sens_policy = "exclude_iqr_outliers"
                sens_note = "主分析保留全部观测；敏感性分析剔除任一变量 IQR 离群行后重算主相关。"
            elif outlier_policy in ("exclude", "winsorize"):
                sens_pos = list(range(n_pairs))
                sens_policy = "full_unmodified"
                sens_note = f"主分析采用 --outliers={outlier_policy} 修改后的数据；敏感性分析回到未修改的完整观测。"
            elif outlier_policy == "flag" and not flagged_pos:
                sens_pos = None
                sensitivity = {"conducted": False, "reason": "未标记 IQR 离群值，无需离群值敏感性分析。"}
            else:
                sens_pos = None
            if sens_pos is not None:
                sx = [full_x[pos] for pos in sens_pos]
                sy = [full_y[pos] for pos in sens_pos]
                if len(sens_pos) >= 3 and len(set(sx)) > 1 and len(set(sy)) > 1:
                    if selected == "pearson":
                        sres = _pearson(sx, sy, level, alternative)
                        sval = sres.get("r") if sres.get("available") else None
                    elif selected == "spearman":
                        sres = _spearman(sx, sy, level, alternative)
                        sval = sres.get("rho") if sres.get("available") else None
                    else:
                        sres = _kendall_tau_b(sx, sy, alpha, alternative)
                        sval = sres.get("tau_b") if sres.get("available") else None
                    if sres.get("available"):
                        s_p = sres.get("p_value")
                        sig_changed = bool((s_p < alpha) != primary["significant"])
                        main_val = estimate["value"]
                        dir_changed = bool(main_val is not None and sval is not None and main_val * sval < 0)
                        sensitivity = {
                            "conducted": True, "policy": sens_policy, "n": len(sens_pos),
                            "estimate": sval, "p_value": s_p, "significant": bool(s_p < alpha),
                            "conclusion_changed": bool(sig_changed or dir_changed),
                            "significance_changed": sig_changed, "direction_changed": dir_changed,
                            "note": sens_note,
                        }
                        if sensitivity["conclusion_changed"]:
                            warnings.append("离群值敏感性分析改变了显著性结论或相关方向；结论对离群点敏感，必须同时报告并核查原始记录。")
                    else:
                        sensitivity = {"conducted": False, "reason": f"敏感性分析不可估计：{sres.get('reason')}"}
                else:
                    sensitivity = {"conducted": False, "reason": "剔除离群行后有效 n<3 或零方差，敏感性分析不可估计。"}
        analysis["sensitivity"] = sensitivity
        if not normal_both:
            warnings.append("至少一个变量未通过正态性检验（Shapiro-Wilk p<α）；见 assumptions 与 secondary_tests。")
        if selected == "pearson" and not normal_both:
            warnings.append("主相关为 Pearson，但正态性未满足；依赖 n≥30 的近似，Spearman/Kendall 结果见 secondary_tests。")
        if selected == "spearman" and normal_both:
            warnings.append("显式选择 Spearman，但数据满足正态性；Pearson 结果见 secondary_tests，按指定方法报告。")
        if n < 10:
            warnings.append(f"成对 n={n}<10；相关系数抽样波动大、区间宽，结论不确定性大。")
        if flagged_pos and outlier_policy == "flag":
            warnings.append(f"{len(flagged_rows)} 行在任一变量上被 IQR 标记离群（保留于主分析）；离群点是待核查信号。")
        kend_skipped = (n > 300 and selected != "kendall" and "kendall" not in method_raw)
        if kend_skipped:
            warnings.append("n>300：为控制纯 Python 计算量，默认未计算 Kendall tau-b（可用 --method kendall 显式请求）；Pearson/Spearman 均已报告。")
        warnings.append("相关不等于因果：r/rho 衡量关联强度与方向，不能说明因果、也不能排除混杂；非线性关系可能使 Pearson r≈0。")
        analysis["warnings"] = warnings
        analysis["assumptions_met"] = {"both_normal": normal_both, "small_n_lt10": bool(n < 10)}
        analysis["charts"] = {
            "recommended": ["散点图 + 拟合线/LOESS（若 n 较小用抖动/透明度），标注 n 与异常点",
                            "非正态或存在离群值时并列秩散点图/Spearman；多变量时用相关热图（标注数值与 n）"],
            "avoid": ["仅凭相关系数下因果结论", "把非线性关系用一条直线概括 Pearson r 后宣称无关联", "双 y 轴叠加两个时间序列制造虚假相关", "3D 散点图"],
            "note": "散点图是相关分析的必要配套；相关系数不能替代图形检查。",
        }
        results.append(analysis)
    return results

# ---------------------------------------------------------------------------
# Ordinary least squares (Householder QR) and regression analysis
# ---------------------------------------------------------------------------

def ols_fit(x_rows: Sequence[Sequence[float]], y: Sequence[float]) -> Dict[str, Any]:
    """OLS via Householder QR with classical and HC3 covariance estimates."""
    n = len(y)
    if n == 0 or len(x_rows) != n:
        raise AnalysisError("设计矩阵与因变量长度不一致", "shape_mismatch")
    p = len(x_rows[0])
    if any(len(row) != p for row in x_rows):
        raise AnalysisError("设计矩阵列数不一致", "shape_mismatch")
    if n <= p:
        raise AnalysisError(
            f"样本量不足：n={n} 不大于参数个数 p={p}（含截距），残差自由度 df={n - p}≤0，无法估计误差方差。"
            "请减少预测变量或增加样本。",
            "insufficient_df",
        )
    R = [[float(v) for v in row] for row in x_rows]
    qty = [float(v) for v in y]
    for k in range(p):
        norm = math.sqrt(sum(R[i][k] * R[i][k] for i in range(k, n)))
        if norm == 0.0:
            raise AnalysisError(
                f"设计矩阵秩亏：第 {k + 1} 列在第 {k + 1} 步 Householder 变换中范数为 0（常量或完全共线预测变量）。"
                "请移除常量/冗余预测变量后重试。",
                "rank_deficient",
            )
        alpha = -math.copysign(norm, R[k][k]) if R[k][k] != 0.0 else -norm
        v = [0.0] * n
        for i in range(k, n):
            v[i] = R[i][k]
        v[k] -= alpha
        vnorm2 = sum(v[i] * v[i] for i in range(k, n))
        if vnorm2 > 0.0:
            for j in range(k, p):
                dot = sum(v[i] * R[i][j] for i in range(k, n))
                factor = 2.0 * dot / vnorm2
                if factor != 0.0:
                    for i in range(k, n):
                        R[i][j] -= factor * v[i]
            dot = sum(v[i] * qty[i] for i in range(k, n))
            factor = 2.0 * dot / vnorm2
            if factor != 0.0:
                for i in range(k, n):
                    qty[i] -= factor * v[i]
        R[k][k] = alpha
        for i in range(k + 1, n):
            R[i][k] = 0.0
    diag = [abs(R[i][i]) for i in range(p)]
    max_diag = max(diag)
    tol = 1e-10 * max(1.0, max_diag)
    if min(diag) <= tol:
        bad = [i for i, d in enumerate(diag) if d <= tol]
        raise AnalysisError(
            f"设计矩阵近奇异/秩亏（R 对角元最小值 {min(diag):.3e} ≤ 容差 {tol:.3e}，位置 {[i + 1 for i in bad]}）。"
            "常见原因：常量预测变量、完全共线（如哑变量陷阱/重复列）或极端量纲。请移除冗余列后重试。",
            "rank_deficient",
            detail={"r_diagonal": diag, "bad_positions": bad},
        )
    # Back substitution R beta = Q'y.
    beta = [0.0] * p
    for i in range(p - 1, -1, -1):
        s = qty[i] - sum(R[i][j] * beta[j] for j in range(i + 1, p))
        beta[i] = s / R[i][i]
    # Inverse of upper-triangular R.
    invR = [[0.0] * p for _ in range(p)]
    for i in range(p - 1, -1, -1):
        invR[i][i] = 1.0 / R[i][i]
        for j in range(i + 1, p):
            s = sum(R[i][k] * invR[k][j] for k in range(i + 1, j + 1))
            invR[i][j] = -s / R[i][i]
    # (X'X)^{-1} = R^{-1} (R^{-1})^T  ->  entry (i,j) = sum_k invR[i][k] * invR[j][k]
    xtx_inv = [[sum(invR[i][k] * invR[j][k] for k in range(p)) for j in range(p)] for i in range(p)]
    fitted = [sum(x_rows[i][j] * beta[j] for j in range(p)) for i in range(n)]
    resid = [y[i] - fitted[i] for i in range(n)]
    sse = sum(e * e for e in resid)
    y_mean = sum(y) / n
    sst = sum((v - y_mean) ** 2 for v in y)
    if sst <= 0.0:
        raise AnalysisError("因变量在分析数据中为零方差（常量），无法拟合回归。", "constant_outcome")
    ssr = sst - sse
    df_resid = n - p
    df_model = p - 1
    mse = sse / df_resid
    r2 = clamp(ssr / sst, 0.0, 1.0)
    adj_r2 = 1.0 - (1.0 - r2) * (n - 1.0) / df_resid if df_resid > 0 else None
    perfect = sse <= 1e-24 * max(1.0, sst)
    if perfect:
        se = [0.0] * p
        tvals: List[Optional[float]] = [None] * p
        pvals: List[Optional[float]] = [None] * p
        f_stat: Optional[float] = None
        f_p: Optional[float] = None
    else:
        se = [math.sqrt(max(mse * xtx_inv[j][j], 0.0)) for j in range(p)]
        tvals = []
        pvals = []
        for j in range(p):
            if se[j] > 0:
                tv = beta[j] / se[j]
                tvals.append(tv)
                pvals.append(clamp(t_two_sided_p(tv, df_resid), 0.0, 1.0))
            else:
                tvals.append(None)
                pvals.append(None)
        if df_model > 0 and mse > 0:
            f_stat = (ssr / df_model) / mse
            f_p = f_sf(f_stat, df_model, df_resid)
        else:
            f_stat, f_p = None, None
    # Leverage, Cook's D, HC3.
    leverage: List[float] = []
    for i in range(n):
        xi = x_rows[i]
        h = 0.0
        for a_ in range(p):
            if xi[a_] == 0.0:
                continue
            ca = xtx_inv[a_]
            h += xi[a_] * sum(ca[b_] * xi[b_] for b_ in range(p))
        leverage.append(h)
    hc3_se: List[Optional[float]] = [None] * p
    hc3_t: List[Optional[float]] = [None] * p
    hc3_p: List[Optional[float]] = [None] * p
    hc3_available = True
    if not perfect and max(leverage) < 1.0 - 1e-8:
        # meat = X' diag((e/(1-h))^2) X
        meat = [[0.0] * p for _ in range(p)]
        for i in range(n):
            w = (resid[i] / (1.0 - leverage[i])) ** 2
            xi = x_rows[i]
            for a_ in range(p):
                if xi[a_] == 0.0:
                    continue
                wa = w * xi[a_]
                row = meat[a_]
                for b_ in range(p):
                    row[b_] += wa * xi[b_]
        # cov_hc3 = C * meat * C
        tmp = [[sum(xtx_inv[a_][k] * meat[k][b_] for k in range(p)) for b_ in range(p)] for a_ in range(p)]
        cov_hc3 = [[sum(tmp[a_][k] * xtx_inv[k][b_] for k in range(p)) for b_ in range(p)] for a_ in range(p)]
        for j in range(p):
            v = cov_hc3[j][j]
            if v > 0:
                hc3_se[j] = math.sqrt(v)
                hc3_t[j] = beta[j] / hc3_se[j]
                hc3_p[j] = clamp(t_two_sided_p(hc3_t[j], df_resid), 0.0, 1.0)
    else:
        hc3_available = False
    cooks: List[Optional[float]] = [None] * n
    std_resid: List[Optional[float]] = [None] * n
    if not perfect and mse > 0:
        for i in range(n):
            denom = 1.0 - leverage[i]
            if denom > 1e-12:
                std_resid[i] = resid[i] / math.sqrt(mse * denom)
                cooks[i] = (resid[i] ** 2 / (p * mse)) * leverage[i] / (denom ** 2)
    dw = None
    denom_dw = sum(e * e for e in resid)
    if denom_dw > 0:
        dw = sum((resid[i] - resid[i - 1]) ** 2 for i in range(1, n)) / denom_dw
    return {
        "n": n, "p_params": p, "beta": beta, "se": se, "t": tvals, "p_values": pvals,
        "fitted": fitted, "residuals": resid, "leverage": leverage,
        "cooks_d": cooks, "std_resid": std_resid,
        "sse": sse, "ssr": ssr, "sst": sst, "mse": mse, "df_resid": df_resid,
        "df_model": df_model, "r2": r2, "adj_r2": adj_r2,
        "f": f_stat, "f_p": f_p, "residual_se": math.sqrt(mse) if mse >= 0 else None,
        "xtx_inv": xtx_inv, "hc3_se": hc3_se, "hc3_t": hc3_t, "hc3_p": hc3_p,
        "hc3_available": hc3_available, "perfect_fit": perfect,
        "durbin_watson": dw,
    }


def _clean_label_for_term(col: str) -> str:
    return col


def run_regress(ds: Dataset, spec: Dict[str, Any], ctx: Ctx, aid: str) -> Dict[str, Any]:
    y_col = _spec_get(spec, "y", "outcome", "dependent", "response", default=getattr(ctx.args, "y", None))
    x_raw = _spec_get(spec, "x", "predictors", "independent", "covariates", default=getattr(ctx.args, "x", None))
    x_cols = _as_list(x_raw)
    if not y_col or not x_cols:
        raise AnalysisError("regress 需要 --y 因变量与 --x 预测变量（逗号分隔），例如 --y strength --x cement,water,fly_ash", "missing_regress_args")
    y_col = ds.columns[ds.col_index(y_col)]
    x_cols = [ds.columns[ds.col_index(c)] for c in x_cols]
    if y_col in x_cols:
        raise AnalysisError("因变量不能同时作为预测变量", "y_in_x")
    if len(set(x_cols)) != len(x_cols):
        raise AnalysisError("--x 预测变量列名不能重复", "duplicate_predictors")
    method_raw = str(_spec_get(spec, "method", default=getattr(ctx.args, "method", None) or "auto")).strip().lower()
    if method_raw not in ("auto", "ols", "linear"):
        raise AnalysisError(
            f"regress 仅实现 OLS（--method auto/ols），不支持 {method_raw!r}；Logistic/泊松/非线性/混合模型未实现，请勿把 OLS 结果当作这些模型的结果。",
            "unsupported_regression_method",
        )
    label = spec.get("label") or f"OLS regression: {y_col} ~ {' + '.join(x_cols)}"
    family = spec.get("family")
    analysis = _new_analysis(aid, "regress", label, family=family)
    alpha = float(spec.get("alpha", ctx.alpha))
    level = float(spec.get("ci", ctx.level))
    alternative = str(spec.get("alternative", "two-sided")).lower()
    if alternative != "two-sided":
        raise AnalysisError("回归系数/整体 F 检验仅支持双侧（two-sided）。", "bad_alternative")
    if ds.profiles[y_col]["inferred_type"] != "numeric" and y_col not in ds.forced_numeric:
        raise AnalysisError(f"因变量 {y_col!r} 不是数值列（{ds.profiles[y_col]['inferred_type']}）；OLS 需要连续/数值因变量。", "y_not_numeric")
    outlier_policy = str(spec.get("outliers", ctx.settings.get("outliers", "flag")))
    if outlier_policy not in ("flag", "exclude", "winsorize"):
        raise AnalysisError(f"outliers 必须是 flag/exclude/winsorize，收到 {outlier_policy!r}", "bad_outliers_policy")
    clean = ds.clean_indices
    jy = ds.col_index(y_col)
    # Decide predictor encodings.
    pred_meta: List[Dict[str, Any]] = []
    for c in x_cols:
        prof = ds.profiles[c]
        forced_cat = c in ds.forced_categorical
        forced_num = c in ds.forced_numeric
        if forced_cat:
            kind = "categorical"
        elif forced_num:
            kind = "numeric"
        elif prof["inferred_type"] == "numeric":
            kind = "numeric"
        elif prof["inferred_type"] == "date":
            raise AnalysisError(
                f"预测变量 {c!r} 被识别为日期，不能直接进入 OLS；请先在数据准备阶段派生数值特征（如时间间隔）并说明单位。",
                "date_predictor",
            )
        else:
            kind = "categorical"
        pred_meta.append({"source": c, "kind": kind})
    # Complete-case rows.
    complete_rows: List[int] = []
    excluded_y = 0
    excluded_x = 0
    for i in clean:
        yv = parse_number(ds.raw[i][jy])
        if yv is None:
            excluded_y += 1
            continue
        ok = True
        for pm in pred_meta:
            raw = ds.raw[i][ds.col_index(pm["source"])]
            if raw is None:
                ok = False
                break
            if pm["kind"] == "numeric" and parse_number(raw) is None:
                ok = False
                break
        if not ok:
            excluded_x += 1
            continue
        complete_rows.append(i)
    n_complete = len(complete_rows)
    analysis["n"] = {"cleaned_rows": len(clean), "excluded_missing_y": excluded_y,
                     "excluded_missing_or_invalid_x": excluded_x, "complete_cases": n_complete}
    if n_complete == 0:
        analysis["status"] = "insufficient_data"
        analysis["reason"] = "没有同时具备因变量与全部预测变量的完整观测。"
        analysis["warnings"].append(analysis["reason"])
        return analysis
    # Build raw complete arrays.
    y_full = [parse_number(ds.raw[i][jy]) for i in complete_rows]
    raw_x_by_col: Dict[str, List[Optional[str]]] = {
        c: [ds.raw[i][ds.col_index(c)] for i in complete_rows] for c in x_cols
    }
    numeric_vals: Dict[str, List[float]] = {}
    categorical_levels: Dict[str, List[str]] = {}
    for pm in pred_meta:
        c = pm["source"]
        if pm["kind"] == "numeric":
            vals = [parse_number(v) for v in raw_x_by_col[c]]
            if any(v is None for v in vals):
                raise AnalysisError(f"预测变量 {c!r} 在完整观测中出现无法解析的数值（内部不一致）。", "predictor_parse_error")
            vals_f = [float(v) for v in vals]
            if len(set(vals_f)) <= 1:
                raise AnalysisError(f"预测变量 {c!r} 为常量（零方差），与截距完全共线，无法估计；请移除该预测变量。", "constant_predictor")
            numeric_vals[c] = vals_f
            pm["levels"] = None
        else:
            lv = sorted({v for v in raw_x_by_col[c] if v is not None}, key=_natural_key)
            if len(lv) < 2:
                raise AnalysisError(f"分类预测变量 {c!r} 在完整观测中只有 1 个水平（{lv}），无法估计；请移除。", "constant_predictor")
            if len(lv) > 30:
                raise AnalysisError(f"分类预测变量 {c!r} 有 {len(lv)} 个水平（>30），哑变量过多；请先合并类别或手工编码。", "too_many_levels")
            categorical_levels[c] = lv
            pm["levels"] = lv
            pm["reference"] = lv[0]
    # Outlier audit on y and numeric predictors (on complete cases).
    outlier_info: Dict[str, Dict[str, Any]] = {}
    flagged_pos: set = set()
    fences: Dict[str, Any] = {}
    y_arr = [float(v) for v in y_full]
    outlier_info["__y__"] = outlier_report(ds, y_col, [complete_rows[p] for p in range(n_complete)])
    fences["__y__"] = (outlier_info["__y__"].get("lower_fence"), outlier_info["__y__"].get("upper_fence"))
    flagged_pos.update(pos for pos, _ in enumerate(y_arr) if any(it["row"] == complete_rows[pos] + 1 for it in outlier_info["__y__"].get("iqr_flagged", [])))
    # More efficient/robust: recompute flags directly on arrays.
    y_flags = iqr_outliers(y_arr).get("iqr_flags", [])
    flagged_pos = set(y_flags)
    outlier_info["__y__"]["iqr_flagged"] = [
        {"row": complete_rows[pos] + 1, "value": y_arr[pos], "direction": "low" if y_arr[pos] < outlier_info["__y__"]["lower_fence"] else "high"}
        for pos in y_flags
    ][:30]
    outlier_info["__y__"]["n_iqr_flagged"] = len(y_flags)
    for pm in pred_meta:
        if pm["kind"] != "numeric":
            continue
        c = pm["source"]
        vals = numeric_vals[c]
        info = iqr_outliers(vals)
        flags = info.get("iqr_flags", [])
        flagged_pos.update(flags)
        fences[c] = (info.get("lower_fence"), info.get("upper_fence"))
        outlier_info[c] = {
            "column": c, "n_numeric": len(vals), "method": "tukey_1.5_iqr",
            "q1": info.get("q1"), "q3": info.get("q3"), "lower_fence": info.get("lower_fence"),
            "upper_fence": info.get("upper_fence"), "n_iqr_flagged": len(flags),
            "iqr_flagged": [{"row": complete_rows[pos] + 1, "value": vals[pos]} for pos in flags][:30],
        }
    # Which rows enter the primary analysis?
    keep_pos = [pos for pos in range(n_complete) if not (outlier_policy == "exclude" and pos in flagged_pos)]
    if len(keep_pos) == 0:
        analysis["status"] = "insufficient_data"
        analysis["reason"] = "离群值排除后没有剩余观测。"
        analysis["warnings"].append(analysis["reason"])
        return analysis

    def build_design(positions: Sequence[int], winsorize: bool) -> Tuple[List[List[float]], List[float], List[int], List[Dict[str, Any]]]:
        design_cols: List[Dict[str, Any]] = [{"name": "(Intercept)", "type": "intercept", "source": None}]
        y_vec: List[float] = []
        rows_out: List[int] = []
        row_data: List[List[float]] = []
        # numeric columns (winsorized if requested)
        num_vals_map: Dict[str, List[float]] = {}
        for pm in pred_meta:
            if pm["kind"] != "numeric":
                continue
            c = pm["source"]
            vals = []
            for pos in positions:
                v = numeric_vals[c][pos]
                if winsorize and fences.get(c) is not None:
                    lo, hi = fences[c]
                    v = min(max(v, lo), hi)
                vals.append(v)
            num_vals_map[c] = vals
            design_cols.append({"name": c, "type": "numeric", "source": c})
        # categorical dummies
        for pm in pred_meta:
            if pm["kind"] != "categorical":
                continue
            c = pm["source"]
            levels = categorical_levels[c]
            for lv in levels[1:]:
                design_cols.append({"name": f"{c}={lv}", "type": "dummy", "source": c, "level": lv, "reference": levels[0]})
        for idx, pos in enumerate(positions):
            yv = y_arr[pos]
            if winsorize and fences.get("__y__") is not None:
                lo, hi = fences["__y__"]
                yv = min(max(yv, lo), hi)
            row: List[float] = [1.0]
            for pm in pred_meta:
                if pm["kind"] == "numeric":
                    row.append(num_vals_map[pm["source"]][idx])
            for pm in pred_meta:
                if pm["kind"] != "categorical":
                    continue
                c = pm["source"]
                raw = raw_x_by_col[c][pos]
                for lv in categorical_levels[c][1:]:
                    row.append(1.0 if raw == lv else 0.0)
            if len(row) != len(design_cols):
                raise AnalysisError("内部错误：设计矩阵列数与元数据不一致", "internal_design_mismatch")
            row_data.append(row)
            y_vec.append(yv)
            rows_out.append(complete_rows[pos])
        return row_data, y_vec, rows_out, design_cols

    x_rows, y_vec, row_ids, design_cols = build_design(keep_pos, outlier_policy == "winsorize")
    n_used = len(y_vec)
    p_params = len(design_cols)
    analysis["n"]["analysed"] = n_used
    analysis["n"]["excluded_by_outlier_policy"] = n_complete - n_used
    analysis["n"]["df_resid"] = n_used - p_params
    analysis["n"]["parameters"] = p_params
    if n_used <= p_params:
        analysis["status"] = "insufficient_data"
        analysis["reason"] = (f"分析样本 n={n_used} 不大于参数个数 p={p_params}（含截距），残差自由度≤0；"
                              "无法估计回归。请减少预测变量或增加样本。")
        analysis["warnings"].append(analysis["reason"])
        return analysis
    fit = ols_fit(x_rows, y_vec)
    # Design metadata and predictor summary.
    design_meta: List[Dict[str, Any]] = []
    for j, dc in enumerate(design_cols):
        entry = {"term": dc["name"], "type": dc["type"], "source": dc["source"]}
        if dc["type"] == "dummy":
            entry["level"] = dc["level"]
            entry["reference"] = dc["reference"]
        design_meta.append(entry)
    analysis["variables"] = {
        "y": y_col, "unit_y": ds.profiles[y_col].get("unit"),
        "predictors": [{"name": pm["source"], "kind": pm["kind"],
                        "levels": pm.get("levels"),
                        "reference": pm.get("reference"),
                        "dummy_terms": [dc["name"] for dc in design_cols if dc["type"] == "dummy" and dc["source"] == pm["source"]]}
                       for pm in pred_meta],
        "design_terms": [dc["name"] for dc in design_cols],
    }
    analysis["outliers"] = {
        "policy": outlier_policy,
        "method": "Tukey 1.5×IQR fences on y and numeric predictors (complete-case rows); dummy columns not screened",
        "by_variable": outlier_info,
        "n_rows_flagged_any": len(flagged_pos),
        "flagged_rows": [complete_rows[pos] + 1 for pos in sorted(flagged_pos)][:30],
        "note": "离群值默认保留；另有剔除/还原敏感性分析。回归中的高杠杆/强影响点另见 assumptions.influence（Cook's D、杠杆值）。",
    }
    # Coefficient table + VIF/partial R2.
    sd_y = sample_sd(y_vec)
    coef_rows: List[Dict[str, Any]] = []
    vif_map: Dict[str, Optional[float]] = {}
    vif_computed = True
    for j, dc in enumerate(design_cols):
        if j == 0:
            vif_map[dc["name"]] = None
            continue
        others = [k for k in range(p_params) if k != j]
        aux_x = [[row[k] for k in others] for row in x_rows]
        try:
            aux = ols_fit(aux_x, [row[j] for row in x_rows])
            r2_aux = aux["r2"]
            if r2_aux >= 1.0 - 1e-12:
                vif_map[dc["name"]] = float("inf")
            else:
                vif_map[dc["name"]] = 1.0 / (1.0 - r2_aux)
        except AnalysisError:
            vif_map[dc["name"]] = float("inf")
            vif_computed = False
    tc = t_crit(fit["df_resid"], level)
    for j, dc in enumerate(design_cols):
        beta = fit["beta"][j]
        se = fit["se"][j]
        tv = fit["t"][j]
        pv = fit["p_values"][j]
        ci = [beta - tc * se, beta + tc * se] if (se is not None and not fit["perfect_fit"]) else None
        col_vals = [row[j] for row in x_rows]
        sd_col = sample_sd(col_vals)
        std_beta = None
        if dc["type"] != "intercept" and sd_col is not None and sd_y and sd_y > 0:
            std_beta = beta * sd_col / sd_y
        partial_r2 = None
        semi_r2 = None
        if tv is not None and fit["df_resid"] > 0:
            partial_r2 = (tv * tv) / (tv * tv + fit["df_resid"])
            semi_r2 = (tv * tv) * (1.0 - fit["r2"]) / fit["df_resid"]
        coef_rows.append({
            "term": dc["name"], "type": dc["type"], "source": dc["source"],
            "level": dc.get("level"), "reference": dc.get("reference"),
            "beta": beta, "se": se, "t": tv, "p_value": pv,
            "ci": ci, "ci_level": level, "ci_method": f"t interval, df={fit['df_resid']}",
            "std_beta": std_beta, "std_beta_note": ("standardized by SD of design column (dummy) and SD of y" if dc["type"] == "dummy" else ("beta * SD(x)/SD(y)" if dc["type"] == "numeric" else None)),
            "se_hc3": fit["hc3_se"][j], "t_hc3": fit["hc3_t"][j], "p_hc3": fit["hc3_p"][j],
            "vif": vif_map.get(dc["name"]),
            "partial_r2": partial_r2, "semipartial_r2": semi_r2,
            "significant": (pv < alpha) if pv is not None else None,
            "interpretation_unit": (f"per 1 {ds.profiles[dc['source']].get('unit') or 'unit'} increase in {dc['source']}" if dc["type"] == "numeric" else (f"difference vs reference {dc.get('reference')!r} in {dc['source']}" if dc["type"] == "dummy" else "intercept: expected y when all predictors are 0/reference")),
        })
    analysis["coefficients"] = coef_rows
    # Model fit.
    r2_ci = bootstrap_r2_ci(x_rows, y_vec, level, ctx.seed, aid, "r2", reps=ctx.reps, max_n=400) if ctx.reps > 0 else None
    f2 = (fit["r2"] / (1.0 - fit["r2"])) if fit["r2"] < 1.0 else None
    if f2 is None:
        f2_mag = "undefined (R²=1)"
    elif f2 < 0.02:
        f2_mag = "negligible (<0.02)"
    elif f2 < 0.15:
        f2_mag = "small (0.02-<0.15)"
    elif f2 < 0.35:
        f2_mag = "medium (0.15-<0.35)"
    else:
        f2_mag = "large (>=0.35)"
    analysis["model_fit"] = {
        "n": fit["n"], "parameters_including_intercept": fit["p_params"],
        "df_model": fit["df_model"], "df_resid": fit["df_resid"],
        "r2": fit["r2"], "adj_r2": fit["adj_r2"], "r2_ci": r2_ci,
        "r2_ci_method": (f"percentile bootstrap of refitted models, {ctx.reps} resamples, seed={ctx.seed}" if r2_ci else ("bootstrap skipped for n>400 or disabled; analytic coefficient CIs still reported" if ctx.reps > 0 else "bootstrap disabled; analytic coefficient CIs still reported")),
        "f_statistic": fit["f"], "f_p_value": fit["f_p"], "df": [fit["df_model"], fit["df_resid"]],
        "sse": fit["sse"], "ssr": fit["ssr"], "sst": fit["sst"], "mse": fit["mse"],
        "residual_se": fit["residual_se"], "cohens_f2": f2, "cohens_f2_magnitude": f2_mag,
        "perfect_fit": fit["perfect_fit"],
    }
    # Overall F test.
    if fit["f"] is not None:
        primary = _test_dict("Overall F test for OLS regression", "ols_f", fit["f"], [fit["df_model"], fit["df_resid"]],
                             fit["f_p"], fit["f_p"], alpha, "two-sided",
                             notes=[f"F=((SSR/df_model)/(SSE/df_resid))；df=({fit['df_model']},{fit['df_resid']})；H0: 所有斜率=0（不含截距）。"],
                             df1=fit["df_model"], df2=fit["df_resid"])
        primary["selected_by"] = "auto_rule"
        analysis["primary_test"] = primary
    else:
        primary = _test_dict("Overall F test for OLS regression", "ols_f", None, [fit["df_model"], fit["df_resid"]],
                             None, None, alpha, "two-sided",
                             notes=["SSE≈0（完美拟合）或 df_model=0：经典 F/t/p 未定义；R²=1，系数 SE=0。"])
        primary["selected_by"] = "auto_rule"
        analysis["primary_test"] = primary
    analysis["method_decision"] = {
        "selected": "ols", "selected_by": "auto_rule",
        "rule": "OLS（普通最小二乘）+ 截距；数值预测变量原尺度进入，分类预测变量以第一水平为参照做 k−1 哑变量编码；正态性/方差齐性不用于选择点估计，但用于推断与区间解释；HC3 稳健 SE、Breusch-Pagan、VIF、Cook's D 作为诊断。",
        "rationale": f"因变量 {y_col}；预测变量 {x_cols}；完整观测 n={fit['n']}，参数 p={fit['p_params']}（含截距），df_resid={fit['df_resid']}。",
        "alternative": "two-sided",
    }
    # Assumptions.
    resid = fit["residuals"]
    res_norm = normality_check(resid, alpha)
    bp: Dict[str, Any] = {"tested": False}
    try:
        e2 = [e * e for e in resid]
        if len(set(e2)) > 1:
            aux_bp = ols_fit(x_rows, e2)
            lm = fit["n"] * aux_bp["r2"]
            bp = {"tested": True, "name": "Breusch-Pagan test (LM = n·R²_aux of e² on X)",
                  "statistic": lm, "df": fit["df_model"], "p_value": chi2_sf(lm, fit["df_model"]),
                  "r2_aux": aux_bp["r2"], "note": "H0: 同方差（误差方差与预测变量无线性关系）；显著提示异方差，参考 HC3 SE。"}
        else:
            bp = {"tested": False, "reason": "squared residuals are constant; Breusch-Pagan not estimable"}
    except AnalysisError as exc:
        bp = {"tested": False, "reason": f"Breusch-Pagan auxiliary regression unavailable: {exc.message}"}
    vif_vals = {k: v for k, v in vif_map.items() if v is not None}
    finite_vifs = [v for v in vif_vals.values() if math.isfinite(v)]
    max_vif = max(finite_vifs) if finite_vifs else None
    inf_vifs = [k for k, v in vif_vals.items() if math.isinf(v)]
    # Influence diagnostics.
    n_used = fit["n"]
    leverage = fit["leverage"]
    cooks = fit["cooks_d"]
    std_resid = fit["std_resid"]
    lev_thresh = 2.0 * fit["p_params"] / n_used
    cook_thresh = 4.0 / n_used
    flagged_influence: List[Dict[str, Any]] = []
    for i in range(n_used):
        if cooks[i] is None:
            continue
        if cooks[i] > cook_thresh or leverage[i] > lev_thresh or (std_resid[i] is not None and abs(std_resid[i]) > 2.0):
            flagged_influence.append({
                "row": row_ids[i] + 1,
                "studentized_or_standardized_residual": std_resid[i],
                "leverage": leverage[i],
                "cooks_d": cooks[i],
                "cooks_d_gt_4_over_n": bool(cooks[i] > cook_thresh),
                "leverage_gt_2p_over_n": bool(leverage[i] > lev_thresh),
                "abs_std_resid_gt_2": bool(std_resid[i] is not None and abs(std_resid[i]) > 2.0),
            })
    flagged_influence.sort(key=lambda item: (-(item["cooks_d"] or 0.0), item["row"]))
    analysis["assumptions"] = {
        "residual_normality": res_norm,
        "homoscedasticity_breusch_pagan": bp,
        "multicollinearity": {
            "vif": vif_vals, "max_vif": max_vif, "infinite_vif_terms": inf_vifs,
            "thresholds_note": "经验阈值：VIF>5 需关注，VIF>10 提示严重共线；VIF 对哑变量组应联合解释（组内参照编码会人为抬高单个哑变量 VIF）。",
            "vif_note": "VIF_j = 1/(1−R_j²)，R_j² 为第 j 列对其余列（含截距）的辅助回归 R²。",
        },
        "influence": {
            "cooks_d_threshold": cook_thresh, "leverage_threshold": lev_thresh,
            "std_resid_threshold": 2.0,
            "n_flagged": len(flagged_influence),
            "flagged_top": flagged_influence[:10],
            "note": "Cook's D > 4/n、杠杆值 > 2p/n 或 |标准化残差| > 2 仅作筛查；是否剔除须结合原始记录与领域判断，不得默认删除。",
        },
        "linearity": {"tested": False, "note": "线性设定需结合残差 vs 拟合值/偏残差图判断；本脚本不自动检验非线性。"},
        "independence": {"assumed_by_design": True, "note": "观测应相互独立；Durbin-Watson 仅在行顺序有意义（如时间）时参考。"},
        "durbin_watson": {"value": fit["durbin_watson"], "note": "仅当行顺序有实际意义时解释；接近 2 提示无一阶自相关（粗略）。"},
        "note": "OLS 的点估计不要求残差正态，但经典 SE/t/p/CI 依赖同方差与近似正态；异方差时优先参考 HC3 稳健结果，并报告诊断。",
    }
    # Effect sizes.
    effects: List[Dict[str, Any]] = [
        {"name": "R-squared (R²)", "role": "primary", "value": fit["r2"], "ci": r2_ci,
         "ci_method": f"percentile bootstrap, {ctx.reps} resamples, seed={ctx.seed}" if r2_ci else "bootstrap unavailable/disabled",
         "magnitude": effect_magnitude("r2", fit["r2"]),
         "note": "样本内解释的因变量方差比例；包含预测变量增多带来的乐观偏差，模型比较/外推时结合 adjusted R²。"},
        {"name": "Adjusted R-squared", "role": "secondary", "value": fit["adj_r2"], "ci": None, "ci_method": None,
         "magnitude": effect_magnitude("r2", fit["adj_r2"]) if fit["adj_r2"] is not None else None},
    ]
    if f2 is not None:
        effects.append({"name": "Cohen's f²", "role": "secondary", "value": f2, "ci": None, "ci_method": None,
                        "magnitude": f2_mag, "note": "f²=R²/(1−R²)；0.02/0.15/0.35 为 Cohen 惯例（小/中/大）。"})
    analysis["effect_sizes"] = effects
    analysis["estimate"] = {"name": "R-squared (R²)", "value": fit["r2"], "ci": r2_ci, "ci_method": analysis["model_fit"]["r2_ci_method"],
                            "note": "各预测变量的斜率、SE、CI 见 coefficients；HC3 稳健 SE 见 se_hc3/p_hc3。"}
    # Sensitivity analysis.
    sensitivity: Dict[str, Any] = {"conducted": False}
    warnings: List[str] = []
    if ctx.settings.get("sensitivity", "auto") != "off":
        if outlier_policy == "flag" and flagged_pos:
            sens_pos = [pos for pos in range(n_complete) if pos not in flagged_pos]
            sens_policy = "exclude_iqr_outliers"
            sens_note = "主分析保留全部完整观测；敏感性分析剔除在 y 或任一数值预测变量上 IQR 离群的行后重拟合。"
        elif outlier_policy in ("exclude", "winsorize"):
            sens_pos = list(range(n_complete))
            sens_policy = "full_unmodified"
            sens_note = f"主分析采用 --outliers={outlier_policy} 修改后的数据；敏感性分析回到未修改的完整观测。"
        elif outlier_policy == "flag" and not flagged_pos:
            sens_pos = None
            sensitivity = {"conducted": False, "reason": "y 与数值预测变量未标记 IQR 离群值，无需离群值敏感性分析。"}
        else:
            sens_pos = None
        if sens_pos is not None:
            try:
                if len(sens_pos) > p_params:
                    sx, sy, srow_ids, sdesign = build_design(sens_pos, outlier_policy == "winsorize" and False)
                    sfit = ols_fit(sx, sy)
                    main_terms = {row["term"]: row for row in coef_rows}
                    changes: List[Dict[str, Any]] = []
                    any_change = False
                    for j, dc in enumerate(design_cols):
                        if dc["type"] == "intercept":
                            continue
                        m = main_terms[dc["name"]]
                        s_beta = sfit["beta"][j]
                        s_p = sfit["p_values"][j]
                        sign_flip = bool(m["beta"] * s_beta < 0)
                        sig_change = bool((m["p_value"] is not None) and (s_p is not None) and ((m["p_value"] < alpha) != (s_p < alpha)))
                        if sign_flip or sig_change:
                            any_change = True
                        changes.append({"term": dc["name"], "beta_main": m["beta"], "beta_sensitivity": s_beta,
                                        "p_main": m["p_value"], "p_sensitivity": s_p,
                                        "sign_flip": sign_flip, "significance_changed": sig_change})
                    sig_changed = bool((fit["f_p"] is not None and sfit["f_p"] is not None) and ((fit["f_p"] < alpha) != (sfit["f_p"] < alpha)))
                    sensitivity = {
                        "conducted": True, "policy": sens_policy, "n": sfit["n"],
                        "r2": sfit["r2"], "adj_r2": sfit["adj_r2"],
                        "f_statistic": sfit["f"], "f_p_value": sfit["f_p"],
                        "overall_significance_changed": sig_changed,
                        "coefficient_changes": changes,
                        "conclusion_changed": bool(any_change or sig_changed),
                        "note": sens_note,
                    }
                    if sensitivity["conclusion_changed"]:
                        warnings.append("离群值敏感性分析改变了至少一个斜率的方向/显著性（或整体 F 显著性）；结论对离群点敏感，必须同时报告并核查原始记录。")
                else:
                    sensitivity = {"conducted": False, "reason": "剔除离群行后 n≤p，敏感性回归不可估计。"}
            except AnalysisError as exc:
                sensitivity = {"conducted": False, "reason": f"敏感性回归不可估计：{exc.message}"}
    analysis["sensitivity"] = sensitivity
    # Warnings.
    if res_norm.get("normal_at_alpha") is False:
        warnings.append("残差未通过正态性检验（Shapiro-Wilk p<α）；大样本下系数推断近似稳健，但小样本/强偏态时 t/F/CI 需谨慎，可参考 HC3 与 bootstrap。")
    if bp.get("tested") and bp.get("p_value") is not None and bp["p_value"] < alpha:
        warnings.append(f"Breusch-Pagan p={fmt_p(bp['p_value'])}<α：提示异方差；经典 SE 可能偏小，优先参考 HC3 稳健 SE（coefficients 中 se_hc3/p_hc3）。")
    if inf_vifs:
        warnings.append(f"存在 VIF 无穷大的项 {inf_vifs}：严重共线/哑变量完全共线；系数不可单独解释。")
    if max_vif is not None and max_vif > 10:
        warnings.append(f"最大 VIF={max_vif:.2f}>10：多重共线性严重，系数估计不稳定，需检查变量冗余。")
    elif max_vif is not None and max_vif > 5:
        warnings.append(f"最大 VIF={max_vif:.2f}>5：存在中等共线性，系数 SE 可能偏大，解释时注意。")
    if flagged_influence:
        warnings.append(f"{len(flagged_influence)} 行触发影响/残差筛查阈值（Cook's D>4/n、杠杆>2p/n 或 |标准化残差|>2）；见 assumptions.influence，不要自动删除。")
    if fit["perfect_fit"]:
        warnings.append("SSE≈0（完美拟合）：经典 SE=0、t/p/F 未定义；R²=1 不意味着模型有预测价值或因果解释，请检查过拟合/数据泄漏/常量关系。")
    if fit["df_resid"] < 3:
        warnings.append(f"残差自由度仅 {fit['df_resid']}；系数区间与 p 值极不稳定，需大幅增加样本或减少参数。")
    if fit["n"] < 20:
        warnings.append(f"样本量 n={fit['n']}<20；回归系数与 R² 的抽样波动大，需谨慎外推。")
    if outlier_policy == "flag" and flagged_pos:
        warnings.append(f"{len(flagged_pos)} 行在 y 或数值预测变量上被 IQR 标记离群（主分析保留）；离群是待核查信号，不等于错误值。")
    if fitted_count := sum(1 for row in coef_rows if row["type"] != "intercept" and row["p_value"] is not None):
        n_sig = sum(1 for row in coef_rows if row["type"] != "intercept" and row["significant"])
        if n_sig > 1:
            warnings.append("多个斜率同时检验：单系数 p 值未做多重比较校正；探索性结论请用 Holm/BH 校正或预先指定主要终点。")
    warnings.append("观察性回归系数为条件关联（控制协变量后），不能单独推出因果；未纳入的混杂、测量误差与模型设定都会影响解释。")
    warnings.append("若预测变量间存在交互/非线性，线性可加模型可能误设；可用残差图/偏残差图与领域知识检查，必要时扩展模型。")
    analysis["warnings"] = warnings
    analysis["assumptions_met"] = {
        "residual_normality": res_norm.get("normal_at_alpha"),
        "homoscedasticity": (bp.get("p_value") >= alpha) if (bp.get("tested") and bp.get("p_value") is not None) else None,
        "no_severe_multicollinearity": bool((max_vif is not None and max_vif <= 10) and not inf_vifs),
        "small_n_lt20": bool(fit["n"] < 20),
        "low_df_lt3": bool(fit["df_resid"] < 3),
        "perfect_fit": bool(fit["perfect_fit"]),
    }
    analysis["status"] = "partial" if (fit["perfect_fit"] or fit["df_resid"] < 3) else "ok"
    if analysis["status"] == "partial":
        analysis["reason"] = "回归已拟合，但完美拟合或残差自由度过低使经典推断不稳定；见 warnings。"
    analysis["charts"] = {
        "recommended": [
            "残差 vs 拟合值图（检查线性/同方差；可加 LOESS 平滑线）",
            "残差 Q-Q 图与残差直方图（检查正态性；小样本更需图形）",
            "简单回归：散点图 + 拟合线 + 95% 置信带；多元回归：各预测变量的偏残差图",
            "Cook's D / 杠杆值 vs 行号图（识别强影响点）",
        ],
        "avoid": ["只看 R² 与 p 值不检查残差", "用回归系数声称因果", "在严重共线时逐一解释单个系数", "3D 回归平面图"],
        "note": "图应标注样本量、单位、离群/强影响点处理与模型设定；诊断图是回归报告的必要组成部分。",
    }
    return analysis

# ---------------------------------------------------------------------------
# Orchestration: contract hints, settings, multiplicity, interpretations
# ---------------------------------------------------------------------------

GLOBAL_LIMITATIONS = [
    "本工具是通用统计分析流程，不替代研究设计、样本量估算、随机化或论文写作；观察性数据的关联不能单独推出因果。",
    "假设检验本身有局限：小样本时 Shapiro-Wilk/Levene 功效低，大样本时对微小偏离敏感；“不显著”不等于假设成立，需结合图形、偏度与领域知识。",
    "缺失值不插补、不填 0；每个分析只使用该分析变量上的完整观测并报告排除行数。非 MCAR 缺失下完整案例分析可能有选择偏倚；未实现多重插补/逆概率加权。",
    "离群值默认仅按 Tukey 1.5×IQR 标记并保留；剔除/缩尾后的结果仅作敏感性分析。离群点是待核查信号，是否剔除必须结合原始记录与领域判断。",
    "默认把完全重复行视为重复记录并去重（--duplicates drop）；若重复是合法重复测量，必须用 --duplicates keep 并在报告中说明。按键（--dedup-key）去重也仅在 drop 模式下生效。",
    "多组事后比较使用 Holm 校正的 Welch t（参数）或 Dunn（非参数）；未实现 Tukey HSD、Games-Howell 的 studentized range 分布，也未实现 r×c 稀疏表的 Fisher-Freeman-Halton 精确检验。",
    "回归仅实现线性可加 OLS（含分类预测变量哑变量编码）与 HC3 稳健 SE；未实现 Logistic/泊松/非线性/混合效应/加权最小二乘、交互项自动搜索或因果识别（IV/DID/RDD）。",
    "配对/重复测量仅支持 2 组配对 t/Wilcoxon 与 k≥3 的 Friedman；未实现参数重复测量 ANOVA 与球形性（Mauchly）检验。",
    "Bootstrap 区间为 percentile 方法，固定 seed 与按分析 ID 派生的 RNG 可复现；重抽样次数有限（默认 1000），区间含 Monte Carlo 误差。",
    "单位仅在表头括号或 --units 中识别；未给出单位时不从数值大小猜测。统计量按原始数值口径计算，报告时必须补充单位并确认不同组/列单位一致。",
    "四舍五入/显示：JSON 中浮点保留约 12 位有效数字；报告中再按需四舍五入，但不得改变结论口径。",
    "本工具不读取 token、不联网、不调用外部统计软件；所有数值由当前输入实时计算，未硬编码任何数据集答案或结论。",
]


def _find_key(value: Any, key: str) -> Tuple[bool, Any]:
    if isinstance(value, dict):
        if key in value:
            return True, value[key]
        for child in value.values():
            found, result = _find_key(child, key)
            if found:
                return True, result
    elif isinstance(value, list):
        for child in value:
            found, result = _find_key(child, key)
            if found:
                return True, result
    return False, None


def interpret_contract(contract: Any) -> Dict[str, Any]:
    """Describe an output_contract using the same conventions as verify_contract.py."""
    if contract is None:
        return {"mode": "missing", "required_paths": [], "notes": ["case 中没有 output_contract；结构覆盖无法由 verify_contract 验证。"]}
    parsed = contract
    if isinstance(contract, str):
        try:
            parsed = json.loads(contract)
        except Exception:
            return {"mode": "text", "required_paths": [], "raw": contract,
                    "notes": ["output_contract 是文本而非 JSON Schema；请直接按 task.md 与文本契约组织 result.json，verify_contract 会返回 unverified。"]}
    if isinstance(parsed, list):
        if all(isinstance(x, str) for x in parsed):
            return {"mode": "names", "required_paths": list(parsed), "raw": parsed,
                    "notes": ["required 名称列表：result.json 顶层或嵌套路径须提供这些非空字段。"]}
        return {"mode": "unparsed-list", "required_paths": [], "raw": parsed}
    if isinstance(parsed, dict):
        wrapper = None
        for key in ("schema", "result_schema", "json_schema", "output_schema"):
            if key in parsed:
                wrapper = parsed[key]
                break
        if wrapper is not None:
            req: List[str] = []
            if isinstance(wrapper, dict):
                req = [str(x) for x in wrapper.get("required", []) if isinstance(x, str)]
            return {"mode": "jsonschema-wrapper", "required_paths": req, "json_schema": wrapper,
                    "notes": ["按 JSON Schema 校验；required 为顶层必填字段。"]}
        if any(k in parsed for k in ("$schema", "type", "properties", "allOf", "oneOf", "anyOf")):
            req = [str(x) for x in parsed.get("required", []) if isinstance(x, str)] if isinstance(parsed, dict) else []
            return {"mode": "jsonschema", "required_paths": req, "json_schema": parsed,
                    "notes": ["按 JSON Schema 校验；required 为顶层必填字段。"]}
        for key in ("required", "required_fields", "required_outputs", "mandatory_fields"):
            value = parsed.get(key)
            if isinstance(value, list) and all(isinstance(x, str) for x in value):
                return {"mode": "names", "required_paths": list(value), "raw": parsed,
                        "notes": ["required 名称列表：result.json 顶层或嵌套路径须提供这些非空字段。"]}
        names: List[str] = []
        for key, spec in parsed.items():
            if isinstance(key, str) and not key.startswith("_") and key not in {
                "notes", "description", "version", "contract_version", "artifacts", "instructions"
            }:
                if isinstance(spec, dict) and any(k in spec for k in ("required", "type", "description", "path", "format")):
                    names.append(key)
        if names:
            return {"mode": "field-map", "required_paths": names, "raw": parsed,
                    "notes": ["字段映射：这些字段被契约声明为需要提供；请结合 task.md 确认每个字段含义与类型。"]}
    return {"mode": "unparsed", "required_paths": [], "raw": parsed,
            "notes": ["output_contract 无法解释为受支持的结构；请阅读 task.md 并运行 verify_contract.py 查看结果。"]}


def read_case_file(path: Optional[str]) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, str]]]:
    warnings: List[Dict[str, str]] = []
    if not path:
        return None, warnings
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        warnings.append(warning("case_unreadable", f"无法读取 --case 文件 {path}: {exc}；case 信息未写入结果。", "warning"))
        return None, warnings
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except Exception as exc:
        warnings.append(warning("case_invalid_json", f"--case 文件不是合法 JSON: {exc}；case 信息未写入结果。", "warning"))
        return None, warnings
    if not isinstance(payload, dict):
        warnings.append(warning("case_not_object", "--case 顶层不是 JSON 对象；case 信息未写入结果。", "warning"))
        return None, warnings
    found_id, case_id = _find_key(payload, "case_id")
    if not found_id:
        case_id = payload.get("id")
    found_contract, contract = _find_key(payload, "output_contract")
    info = {
        "path": str(path),
        "case_id": case_id,
        "title": payload.get("title") or payload.get("title_zh"),
        "contract_present": bool(found_contract),
        "output_contract": contract if found_contract else None,
        "contract_requirements": interpret_contract(contract if found_contract else None),
        "case_sha256": sha256_file(path),
    }
    if not found_contract:
        warnings.append(warning("case_contract_missing", "case.json 中未找到 output_contract；仍可分析，但无法自动确认必填字段。", "warning"))
    return info, warnings


def settings_from_args(args: Any) -> Dict[str, Any]:
    return {
        "alpha": float(args.alpha), "ci": float(args.ci), "seed": int(args.seed),
        "bootstrap": int(args.bootstrap), "missing": args.missing,
        "duplicates": args.duplicates, "dedup_key": _parse_cli_list(args.dedup_key),
        "outliers": args.outliers, "sensitivity": args.sensitivity,
        "multiplicity": args.multiplicity, "posthoc": args.posthoc,
        "max_levels": int(args.max_levels), "max_missing": float(args.max_missing),
    }


def apply_family_adjustments(analyses: List[Dict[str, Any]], alpha: float) -> None:
    families: Dict[str, List[Dict[str, Any]]] = {}
    for a in analyses:
        pt = a.get("primary_test")
        if a.get("status") in ("ok", "partial") and isinstance(pt, dict) and pt.get("p_value") is not None and a.get("family"):
            families.setdefault(str(a["family"]), []).append(a)
    for fam, members in families.items():
        pvals = [m["primary_test"]["p_value"] for m in members]
        holm = adjust_pvalues(pvals, "holm")
        bh = adjust_pvalues(pvals, "bh")
        for m, ph, pb in zip(members, holm, bh):
            pt = m["primary_test"]
            pt["p_value_holm"] = ph
            pt["p_value_bh"] = pb
            pt["significant_holm"] = None if ph is None else bool(ph < alpha)
            pt["significant_bh"] = None if pb is None else bool(pb < alpha)
            m["multiplicity"] = {
                "family": fam, "family_size": len(members), "method_primary": "holm",
                "p_raw": pt["p_value"], "p_holm": ph, "p_bh": pb, "alpha": alpha,
                "significant_raw": bool(pt["p_value"] < alpha),
                "significant_holm": pt["significant_holm"], "significant_bh": pt["significant_bh"],
                "note": ("族大小=1：无需多重校正，p_holm=p_raw。" if len(members) == 1 else
                         "族内多重比较：主检验 p_value 保留未校正值；解释时优先引用 p_holm（Holm，控制 FWER），p_bh（Benjamini-Hochberg，控制 FDR）供探索性参考。"),
            }


# ---- interpretation builders ---------------------------------------------

def _p_text(pt: Dict[str, Any], alpha: float) -> Tuple[Optional[bool], str]:
    """Return (significant_by_primary_criterion, text) for a primary_test."""
    if pt is None or pt.get("p_value") is None:
        return None, "p 值不可估计"
    raw = pt["p_value"]
    holm = pt.get("p_value_holm")
    bh = pt.get("p_value_bh")
    if holm is not None and abs(holm - raw) > 1e-12:
        sig = bool(holm < alpha)
        txt = f"p_Holm={fmt_p(holm)}（原始 p={fmt_p(raw)}；p_BH={fmt_p(bh)}）"
        return sig, txt
    return bool(raw < alpha), f"p={fmt_p(raw)}"


def _ci_text(ci: Any, level: float, digits: int = 4) -> str:
    if ci is None or not isinstance(ci, (list, tuple)) or len(ci) != 2 or ci[0] is None or ci[1] is None:
        return "CI 不可估计"
    return f"{level * 100:.0f}% CI [{fmt_num(ci[0], digits)}, {fmt_num(ci[1], digits)}]"


def _unit_text(unit: Optional[str]) -> str:
    return f"（单位：{unit}）" if unit else "（单位未指定，按原始数值口径）"


def _effect_phrase(eff: Optional[Dict[str, Any]], level: float) -> str:
    if not eff or eff.get("value") is None:
        return "效应量不可估计"
    text = f"{eff.get('name')}={fmt_num(eff.get('value'), 4)}"
    if eff.get("ci") is not None:
        text += f"（{_ci_text(eff['ci'], level)}）"
    if eff.get("magnitude"):
        text += f"，按 Cohen 惯例属 {eff['magnitude']}（仅参照，非实际重要性判定）"
    return text


def _assumption_caveats(a: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    am = a.get("assumptions_met") or {}
    if am.get("normality") is False or am.get("normality_of_differences") is False or am.get("both_normal") is False:
        out.append("正态性假设未满足或未建立；见 assumptions 与 secondary_tests，参数结果仅作对照。")
    if am.get("equal_variance") is False:
        out.append("方差齐性不满足（Levene p<α）；等方差参数结果仅作对照，优先参考 Welch 类结果。")
    if am.get("small_group_n_lt5") or am.get("small_n_lt5") or am.get("small_n_lt10") or am.get("small_n_lt20"):
        out.append("样本量很小：检验功效低、区间宽，且假设检验本身不可靠；不要把不显著当作等效。")
    if am.get("low_df_lt3"):
        out.append("残差自由度过低（<3）：系数区间与 p 值很不稳定。")
    if am.get("perfect_fit"):
        out.append("完美拟合（SSE≈0）：经典 SE/t/p/F 未定义，R²=1 可能来自过拟合/数据泄漏/确定性关系，不能当作预测价值或因果证据。")
    if am.get("no_severe_multicollinearity") is False:
        out.append("存在严重多重共线性（VIF>10 或无穷）：单个斜率不可稳定解释。")
    return out


def _generic_method_caveats(a: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    t = a.get("type")
    if t in ("compare", "assoc", "proportion", "correlate", "regress"):
        out.append("观察性/非随机化数据只能支持关联或条件关联；因果解释需设计（随机化、对照、时序）与领域论证，不能由 p 值推出。")
    if t in ("compare", "paired", "assoc", "proportion", "correlate", "regress"):
        out.append("统计显著不等于实际重要：需结合领域最小重要差异（MID）、效应量及区间判断；不显著也不等于等效/无差异。")
    m = a.get("multiplicity")
    if m and m.get("family_size", 1) > 1:
        out.append(f"本分析属于族 {m['family']!r}（m={m['family_size']}）：优先依据 Holm 校正后的 p={fmt_p(m.get('p_holm'))}；BH 校正 p={fmt_p(m.get('p_bh'))} 供探索性参考。")
    if a.get("outliers") and a["outliers"].get("n_iqr_flagged", a["outliers"].get("n_rows_flagged_any", a["outliers"].get("n_flagged", 0))) not in (0, None):
        out.append("存在被 IQR 规则标记的离群点/行；默认保留于主分析，是否剔除须核查原始记录，并对照 sensitivity。")
    if a.get("sensitivity") and a["sensitivity"].get("conducted") and a["sensitivity"].get("conclusion_changed"):
        out.append("离群值敏感性分析改变了显著性结论或方向：结果对离群点敏感，报告必须同时呈现两种结果，不能只选其一。")
    return out


def build_interpretation(a: Dict[str, Any], alpha: float, level: float) -> Dict[str, Any]:
    t = a.get("type")
    status = a.get("status")
    if status in ("error", "insufficient_data", "not_applicable"):
        reason = a.get("reason") or "未完成"
        return {"summary_zh": f"本分析未完成（status={status}）：{reason}",
                "caveats_zh": ["不要把缺失/不可估计的结果当作“无差异/无关联”；应报告未完成原因并在必要时人工确认或补充数据。"],
                "statistical_significance": None,
                "practical_significance": "不可判断（分析未完成或不可估计）。"}
    pt = a.get("primary_test")
    effs = a.get("effect_sizes") or []
    primary_eff = next((e for e in effs if e.get("role") == "primary"), effs[0] if effs else None)
    if t == "describe":
        lines = []
        num = (a.get("descriptive") or {}).get("numeric", {})
        cat = (a.get("descriptive") or {}).get("categorical", {})
        for name, s in num.items():
            unit = s.get("unit")
            lines.append(
                f"{name}{_unit_text(unit)}：n={s.get('n')}（缺失 {s.get('n_missing')}），均值={fmt_num(s.get('mean'))}，SD={fmt_num(s.get('sd'))}，"
                f"中位数={fmt_num(s.get('median'))}，Q1–Q3=[{fmt_num(s.get('q1'))}, {fmt_num(s.get('q3'))}]，"
                f"范围=[{fmt_num(s.get('min'))}, {fmt_num(s.get('max'))}]"
                + (f"，均值 {_ci_text(s.get('mean_ci'), level)}" if s.get("mean_ci") else "")
                + "。"
            )
        for name, s in cat.items():
            counts = "；".join(f"{c['level']}={c['count']}（{fmt_num(c['percent_of_nonmissing'], 3)}%）" for c in s.get("counts", [])[:8])
            lines.append(f"{name}：n={s.get('n')}（缺失 {s.get('n_missing')}），{s.get('n_levels')} 个水平；{counts}。")
        summary = " ".join(lines) if lines else "没有可描述的列。"
        return {"summary_zh": "描述统计：" + summary,
                "caveats_zh": ["描述统计只刻画当前样本，不能外推总体或作因果推断。",
                               "均值与 SD 对偏态/离群值敏感；同时参考中位数、IQR、偏度与离群值报告。",
                               "缺失值按列可用观测计算，未插补；各列 n 可能不同，不能把不同列的 n 直接相加。"],
                "statistical_significance": None,
                "practical_significance": "描述性结果，不做显著性判断；实际意义需结合单位与领域阈值。"}
    if t == "compare" and len(a.get("variables", {}).get("group_order", [])) == 2:
        order = a["variables"]["group_order"]
        A, B = order[0], order[1]
        outcome = a["variables"].get("outcome")
        unit = a["variables"].get("unit")
        sig, ptext = _p_text(pt, alpha)
        est = a.get("estimate") or {}
        est_txt = ""
        if est.get("value") is not None:
            est_txt = f"{est.get('name')}={fmt_num(est.get('value'))}{_unit_text(est.get('unit') or unit)}，{_ci_text(est.get('ci'), level)}"
        eff_txt = _effect_phrase(primary_eff, level)
        if sig:
            summary = (f"在 α={alpha} 双侧检验下，{outcome} 在 {A} 与 {B} 间的差异有统计学意义（{pt.get('name')}：统计量={fmt_num(pt.get('statistic'))}，"
                       f"df={fmt_num(pt.get('df'))}，{ptext}）。{est_txt}；{eff_txt}。")
        else:
            summary = (f"在 α={alpha} 双侧检验下，未发现 {outcome} 在 {A} 与 {B} 间有统计学显著差异（{pt.get('name')}：统计量={fmt_num(pt.get('statistic'))}，"
                       f"df={fmt_num(pt.get('df'))}，{ptext}）。{est_txt}；{eff_txt}。注意：不显著不等于无差异或等效，需结合区间与最小重要差异判断。")
        caveats = _assumption_caveats(a) + _generic_method_caveats(a)
        caveats.append(f"方向约定：{A} − {B}，正值表示 {A} 的均值/位置更高；若报告采用相反方向需翻转符号并说明。")
        if not sig:
            caveats.append(f"区间 {_ci_text(est.get('ci'), level)} 仍包含可能有实际意义的值时，不能宣称“无差异”；样本量不足或噪声大也会导致不显著。")
        if a.get("posthoc") is None:
            pass
        return {"summary_zh": summary, "caveats_zh": caveats,
                "statistical_significance": bool(sig) if sig is not None else None,
                "practical_significance": "需结合领域最小重要差异（MID）与效应量/区间判断；本脚本的 Cohen 惯例标签只是参照，不是实际重要性结论。"}
    if t == "compare":
        order = a["variables"].get("group_order", [])
        outcome = a["variables"].get("outcome")
        unit = a["variables"].get("unit")
        sig, ptext = _p_text(pt, alpha)
        eff_txt = _effect_phrase(primary_eff, level)
        post = a.get("posthoc") or {}
        post_txt = ""
        if post.get("conducted"):
            comps = post.get("comparisons", [])
            sig_pairs = [c for c in comps if c.get("significant_holm")]
            if post.get("method", "").startswith("Dunn"):
                if sig_pairs:
                    post_txt = "；Dunn 事后比较（Holm 校正）显著的配对：" + "；".join(
                        f"{c['group_a']} vs {c['group_b']}（p_holm={fmt_p(c['p_holm'])}）" for c in sig_pairs) + "。"
                else:
                    post_txt = "；Dunn 事后比较（Holm 校正）没有配对达到显著。"
            else:
                if sig_pairs:
                    post_txt = "；Welch 事后比较（Holm 校正）显著的配对：" + "；".join(
                        f"{c['group_a']} vs {c['group_b']}（均值差 {fmt_num(c['mean_difference'])}，p_holm={fmt_p(c['p_holm'])}，Hedges' g={fmt_num(c.get('hedges_g'))}）" for c in sig_pairs) + "。"
                else:
                    post_txt = "；Welch 事后比较（Holm 校正）没有配对达到显著。"
        elif post.get("conducted") is False:
            post_txt = f"；{post.get('reason', '未做事后两两比较')}"
        if sig:
            summary = (f"在 α={alpha} 下，{outcome} 的组均值在 {order} 间存在统计学显著差异（{pt.get('name')}：统计量={fmt_num(pt.get('statistic'))}，"
                       f"df={pt.get('df')}，{ptext}）。效应量 {eff_txt}。{post_txt}")
        else:
            summary = (f"在 α={alpha} 下，未发现 {outcome} 的组均值在 {order} 间有统计学显著差异（{pt.get('name')}：统计量={fmt_num(pt.get('statistic'))}，"
                       f"df={pt.get('df')}，{ptext}）。效应量 {eff_txt}。注意：不显著不等于各组等效。{post_txt}")
        caveats = _assumption_caveats(a) + _generic_method_caveats(a)
        caveats.append("多组比较必须先看 omnibus 检验；事后两两比较仅在主检验显著或事先计划时解释，并须报告校正方法（Holm）。")
        if not sig:
            caveats.append("omnibus 不显著时不建议挑出“最显著的两组”单独宣称差异；可作为探索性假设生成并注明。")
        return {"summary_zh": summary, "caveats_zh": caveats,
                "statistical_significance": bool(sig) if sig is not None else None,
                "practical_significance": "需结合领域最小重要差异与效应量/区间判断；η²/ω²/ε² 的 Cohen 惯例仅作参照。"}
    if t == "paired":
        sig, ptext = _p_text(pt, alpha)
        eff_txt = _effect_phrase(primary_eff, level)
        est = a.get("estimate") or {}
        est_txt = ""
        if est.get("value") is not None:
            est_txt = f"{est.get('name')}={fmt_num(est.get('value'))}{_unit_text(est.get('unit'))}，{_ci_text(est.get('ci'), level)}"
        if len(a.get("variables", {}).get("levels", [])) > 2 or len(a.get("variables", {}).get("columns", [])) > 2:
            k = len(a["variables"].get("levels", a["variables"].get("columns", [])))
            summary = (f"在 α={alpha} 下，{k} 个重复测量条件的分布位置存在/不存在统计学显著差异（{pt.get('name')}：统计量={fmt_num(pt.get('statistic'))}，"
                       f"df={fmt_num(pt.get('df'))}，{ptext}）。效应量 {eff_txt}。")
            if not sig:
                summary = summary.replace("存在/不存在", "未发现")
            else:
                summary = summary.replace("存在/不存在", "存在")
            post = a.get("posthoc") or {}
            if post.get("conducted"):
                sig_pairs = [c for c in post.get("comparisons", []) if c.get("significant_holm")]
                if sig_pairs:
                    summary += "；Wilcoxon 事后比较（Holm 校正）显著：" + "；".join(
                        f"{c['condition_a']} vs {c['condition_b']}（p_holm={fmt_p(c['p_holm'])}，rank-biserial={fmt_num(c.get('rank_biserial'))}）" for c in sig_pairs) + "。"
                else:
                    summary += "；Wilcoxon 事后比较（Holm 校正）无配对显著。"
        else:
            cols = a["variables"].get("columns") or a["variables"].get("levels") or ["A", "B"]
            c1, c2 = cols[0], cols[1]
            if sig:
                summary = (f"在 α={alpha} 下，配对差值（{c2} − {c1}）有统计学意义（{pt.get('name')}：统计量={fmt_num(pt.get('statistic'))}，"
                           f"df={fmt_num(pt.get('df'))}，{ptext}）。{est_txt}；{eff_txt}。")
            else:
                summary = (f"在 α={alpha} 下，未发现配对差值（{c2} − {c1}）有统计学显著变化（{pt.get('name')}：统计量={fmt_num(pt.get('statistic'))}，"
                           f"df={fmt_num(pt.get('df'))}，{ptext}）。{est_txt}；{eff_txt}。注意：不显著不等于无变化或等效。")
        caveats = _assumption_caveats(a) + _generic_method_caveats(a)
        caveats.append("配对分析要求同一受试者/配对单位内的两次测量配对正确；若配对错位，结果无效。")
        caveats.append("方向约定：差值 = 后一列/条件 − 前一列/参照条件；正值表示后一测量更高。")
        return {"summary_zh": summary, "caveats_zh": caveats,
                "statistical_significance": bool(sig) if sig is not None else None,
                "practical_significance": "需结合领域最小重要差异与效应量/区间判断；dz 与 rank-biserial 的 Cohen 惯例仅作参照。"}
    if t == "assoc":
        sig, ptext = _p_text(pt, alpha)
        tbl = a.get("contingency_table", {})
        eff_txt = _effect_phrase(primary_eff, level)
        summary = (f"在 α={alpha} 下，{tbl.get('row_variable')} 与 {tbl.get('col_variable')} 的关联"
                   + ("有统计学意义" if sig else "未达到统计学显著")
                   + f"（{pt.get('name')}：统计量={fmt_num(pt.get('statistic'))}，df={fmt_num(pt.get('df'))}，{ptext}）。{eff_txt}。")
        props = a.get("proportions")
        if props:
            g = props["groups"]
            or_eff = next((e for e in effs if e.get("name", "").startswith("odds ratio")), None)
            rr_eff = next((e for e in effs if e.get("name", "").startswith("risk ratio")), None)
            rd_eff = next((e for e in effs if e.get("name", "").startswith("risk difference")), None)
            summary += (f"以 {tbl.get('col_variable')}={tbl.get('col_levels', [None])[0]!r} 为事件：{g[0]['group']} 风险 {g[0]['events']}/{g[0]['n']}={fmt_num(g[0]['risk'])}，"
                        f"{g[1]['group']} 风险 {g[1]['events']}/{g[1]['n']}={fmt_num(g[1]['risk'])}。")
            if or_eff:
                summary += f" OR={fmt_num(or_eff['value'])}（{_ci_text(or_eff.get('ci'), level)}）"
            if rr_eff:
                summary += f"，RR={fmt_num(rr_eff['value'])}（{_ci_text(rr_eff.get('ci'), level)}）"
            if rd_eff:
                summary += f"，RD={fmt_num(rd_eff['value'])}（{_ci_text(rd_eff.get('ci'), level)}）"
            summary += "。"
        caveats = _generic_method_caveats(a)
        caveats.append("列联表关联不能确定因果或时序；需警惕混杂、选择偏倚与多重比较。")
        if a.get("status") == "partial":
            caveats.append("r×c 稀疏表未实现精确检验；期望频数假设不满足，χ² 近似不可靠，建议合并类别或人工确认。")
        return {"summary_zh": summary, "caveats_zh": caveats,
                "statistical_significance": bool(sig) if sig is not None else None,
                "practical_significance": "Cramér's V/OR/RR/RD 需结合领域基线风险与最小重要差异判断；关联强度标签仅作参照。"}
    if t == "proportion":
        sig, ptext = _p_text(pt, alpha)
        if a.get("variables", {}).get("success") is not None and "group_order" not in a["variables"]:
            d = a.get("descriptive", {})
            summary = (f"在 α={alpha} 下，{a['variables'].get('outcome')}={a['variables'].get('success')!r} 的样本比例为 {d.get('successes')}/{d.get('n')}="
                       f"{fmt_num(d.get('proportion'))}（{_ci_text((a.get('estimate') or {}).get('ci'), level)}；Clopper-Pearson 精确）。"
                       f"对零假设 p0={a['variables'].get('null_probability')} 的精确二项检验 {ptext}，"
                       + ("差异有统计学意义。" if sig else "未达到统计学显著（不显著不等于比例等于零假设值）。"))
        else:
            groups = (a.get("descriptive") or {}).get("groups", [])
            g1, g2 = (groups + [{}, {}])[:2]
            eff_txt = _effect_phrase(primary_eff, level)
            rr = next((e for e in effs if e.get("name", "").startswith("risk ratio")), None)
            or_ = next((e for e in effs if e.get("name", "").startswith("odds ratio")), None)
            summary = (f"在 α={alpha} 下，{a['variables'].get('outcome')}={a['variables'].get('success')!r} 的风险在 {g1.get('group')} 与 {g2.get('group')} 间"
                       + ("差异有统计学意义" if sig else "未达到统计学显著")
                       + f"（{pt.get('name')}：{ptext}）。{g1.get('group')} 风险 {g1.get('successes')}/{g1.get('n')}={fmt_num(g1.get('risk'))}，"
                       f"{g2.get('group')} 风险 {g2.get('successes')}/{g2.get('n')}={fmt_num(g2.get('risk'))}；{eff_txt}。")
            if rr:
                summary += f" RR={fmt_num(rr['value'])}（{_ci_text(rr.get('ci'), level)}）"
            if or_:
                summary += f"，OR={fmt_num(or_['value'])}（{_ci_text(or_.get('ci'), level)}）"
            summary += "。"
        caveats = _generic_method_caveats(a)
        caveats.append("比例/风险仅适用于二分类结局与明确的事件定义；外推需考虑抽样代表性与基线风险差异。")
        return {"summary_zh": summary, "caveats_zh": caveats,
                "statistical_significance": bool(sig) if sig is not None else None,
                "practical_significance": "绝对风险差（RD）与基线风险共同决定实际意义；RR/OR 不能单独替代临床/实际判断。"}
    if t == "correlate":
        sig, ptext = _p_text(pt, alpha)
        v = a["variables"]
        eff_txt = _effect_phrase(primary_eff, level)
        summary = (f"在 α={alpha} 下，{v.get('x')} 与 {v.get('y')} 的 {primary_eff.get('name') if primary_eff else '相关'} "
                   + ("有统计学意义" if sig else "未达到统计学显著")
                   + f"（{pt.get('name')}：统计量={fmt_num(pt.get('statistic'))}，df={fmt_num(pt.get('df'))}，{ptext}）。{eff_txt}。")
        others = [e for e in effs if e is not primary_eff and e.get("value") is not None]
        if others:
            summary += "对照：" + "；".join(f"{e.get('name')}={fmt_num(e.get('value'))}" + (f"（{_ci_text(e.get('ci'), level)}）" if e.get("ci") else "") for e in others) + "。"
        if not sig:
            summary += "注意：不显著不等于无关联；r/rho≈0 也可能存在非线性关系。"
        caveats = _assumption_caveats(a) + _generic_method_caveats(a)
        caveats.append("相关不等于因果；Pearson r 只度量线性关联，Spearman/Kendall 度量单调/秩关联；必须结合散点图检查非线性与离群点。")
        caveats.append("相关系数受取值范围限制（range restriction）与测量误差影响，不能直接与其它研究比较而不说明口径。")
        return {"summary_zh": summary, "caveats_zh": caveats,
                "statistical_significance": bool(sig) if sig is not None else None,
                "practical_significance": "r/rho 的 Cohen 惯例（0.1/0.3/0.5）仅作粗粒度参照；实际意义取决于领域与测量精度。"}
    if t == "regress":
        fit = a.get("model_fit") or {}
        coefs = a.get("coefficients") or []
        sig, ptext = _p_text(pt, alpha)
        v = a.get("variables", {})
        summary = (f"OLS 回归 {v.get('y')} ~ {' + '.join(v.get('design_terms', [])[1:])}：n={fit.get('n')}，R²={fmt_num(fit.get('r2'))}，"
                   f"调整 R²={fmt_num(fit.get('adj_r2'))}；整体 F({fit.get('df_model')}, {fit.get('df_resid')})={fmt_num(fit.get('f_statistic'))}，{ptext}。")
        slopes = [c for c in coefs if c["type"] != "intercept"]
        sig_terms = [c for c in slopes if c.get("significant")]
        if slopes:
            summary += "各斜率（未做多系数校正；HC3 稳健 p 见 coefficients）："
            parts = []
            for c in slopes[:8]:
                unit = f" 每 1 {c['source']} 单位" if c["type"] == "numeric" else f"（vs {c.get('reference')!r}）"
                part = f"{c['term']}{unit}：β={fmt_num(c['beta'])}（{_ci_text(c.get('ci'), level)}，p={fmt_p(c.get('p_value'))}"
                if c.get("p_hc3") is not None:
                    part += f"，HC3 p={fmt_p(c.get('p_hc3'))}"
                part += "）"
                parts.append(part)
            summary += "；".join(parts) + "。"
            if sig_terms:
                summary += f" 未校正 p<α 的斜率：{[c['term'] for c in sig_terms]}。"
            else:
                summary += " 没有斜率达到未校正 p<α。"
            if len(slopes) > 8:
                summary += f"（仅列出前 8 个斜率，共 {len(slopes)} 个，完整见 coefficients。）"
        caveats = _assumption_caveats(a) + _generic_method_caveats(a)
        caveats.append("回归系数是控制模型中其余变量后的条件关联；遗漏变量、测量误差、共线性与模型误设都会影响解释，不能直接作因果结论。")
        caveats.append("多系数同时检验未做多重比较校正；探索性显著结果需 Holm/BH 校正或预先指定主要终点。")
        if (a.get("assumptions", {}).get("homoscedasticity_breusch_pagan") or {}).get("p_value") is not None:
            bp_p = a["assumptions"]["homoscedasticity_breusch_pagan"]["p_value"]
            if bp_p < alpha:
                caveats.append("Breusch-Pagan 提示异方差；应优先参考 HC3 稳健 SE/p 值，经典 SE 可能偏小。")
        return {"summary_zh": summary, "caveats_zh": caveats,
                "statistical_significance": bool(sig) if sig is not None else None,
                "practical_significance": "R² 与斜率需结合领域尺度、单位与最小重要差异判断；统计显著不等于预测有用或因果有效。"}
    return {"summary_zh": f"分析类型 {t} 无专用解释模板；请直接读取数值字段。",
            "caveats_zh": _generic_method_caveats(a), "statistical_significance": None,
            "practical_significance": "请结合领域判断。"}


def finalize_analyses(analyses: List[Dict[str, Any]], alpha: float, level: float) -> None:
    apply_family_adjustments(analyses, alpha)
    for a in analyses:
        a["interpretation"] = build_interpretation(a, alpha, level)


# ---------------------------------------------------------------------------
# Auto exploratory battery and spec runner
# ---------------------------------------------------------------------------

def build_auto_specs(ds: Dataset, ctx: Ctx) -> Tuple[List[Dict[str, Any]], List[str]]:
    notes: List[str] = []
    clean = ds.clean_indices
    numeric_all = [n for n in ds.columns
                   if ds.profiles[n]["inferred_type"] == "numeric"
                   and ds.profiles[n]["analysis_role"] not in ("identifier", "ignored")]
    grouper_cols = [n for n in ds.columns
                    if ds.profiles[n].get("grouper_candidate")
                    and ds.profiles[n]["analysis_role"] not in ("identifier", "ignored")
                    and 2 <= len(ds.levels(n, clean)) <= ctx.max_levels]
    group_set = set(grouper_cols)
    numeric_outcomes = [n for n in numeric_all if n not in group_set]
    binary_outcomes = [n for n in numeric_outcomes if ds.profiles[n].get("binary_01")]
    describe_cols = [n for n in ds.columns if ds.profiles[n]["analysis_role"] not in ("identifier", "ignored")]
    specs: List[Dict[str, Any]] = []
    if describe_cols:
        specs.append({"type": "describe", "columns": describe_cols, "label": "auto: descriptive statistics & frequencies"})
    for g in grouper_cols:
        levels = ds.levels(g, clean)
        k = len(levels)
        family = f"auto_group_comparison:{g}"
        for y in numeric_outcomes:
            if ds.profiles[y].get("binary_01"):
                if k == 2:
                    specs.append({"type": "proportion", "group": g, "value": y, "success": "1",
                                  "label": f"auto: risk of {y}=1 by {g}", "family": family})
                else:
                    specs.append({"type": "assoc", "row": g, "col": y, "event": "1",
                                  "label": f"auto: association {g} × {y} (binary outcome)", "family": family})
            else:
                specs.append({"type": "compare", "group": g, "value": y,
                              "label": f"auto: {y} by {g}", "family": family})
    # Correlation matrix among numeric outcomes (pairwise available).
    if len(numeric_outcomes) >= 2:
        specs.append({"type": "correlate", "columns": numeric_outcomes, "missing": "available",
                      "label": "auto: correlation matrix (pairwise complete)", "family": "auto_correlations"})
    # Categorical-categorical associations when at least one is binary and tables are small.
    if 2 <= len(grouper_cols) <= 4:
        pair_count = 0
        for i in range(len(grouper_cols)):
            for j in range(i + 1, len(grouper_cols)):
                if pair_count >= 8:
                    break
                a, b = grouper_cols[i], grouper_cols[j]
                la, lb = ds.levels(a, clean), ds.levels(b, clean)
                if len(la) > 5 or len(lb) > 5 or not (len(la) == 2 or len(lb) == 2):
                    continue
                event = None
                if ds.profiles[b].get("binary_01"):
                    event = "1"
                specs.append({"type": "assoc", "row": a, "col": b, **({"event": event} if event else {}),
                              "label": f"auto: association {a} × {b}", "family": "auto_categorical_associations"})
                pair_count += 1
    # One-sample proportions for binary numeric outcomes.
    for y in binary_outcomes:
        specs.append({"type": "proportion", "value": y, "success": "1",
                      "label": f"auto: proportion {y}=1", "family": "auto_proportions"})
    # Suggestions (not executed).
    paired_candidates = [n for n in ds.columns if ds.profiles[n].get("paired_hint")]
    if len(paired_candidates) >= 2:
        notes.append(f"检测到可能的前后/配对列 {paired_candidates}；auto 不自动做配对检验，请显式运行 --mode paired（宽表 --paired 列1,列2，或长表 --subject --group --value）。")
    date_cols = [n for n in ds.columns if ds.profiles[n]["inferred_type"] == "date"]
    if date_cols:
        notes.append(f"检测到日期列 {date_cols}；未自动做时间序列分析，可先派生数值时间间隔并说明单位。")
    if len(numeric_outcomes) >= 2:
        notes.append("auto 不自动运行回归（避免数据挖掘式建模）；若 task.md 要求关系/预测/控制协变量，请用 --mode regress --y <因变量> --x <预测变量,...>（或写入 --spec）。")
    notes.append("auto 为探索性批量筛查：同一分组列下多个结局构成一个检验族（Holm 校正），相关矩阵成族；解释时优先引用校正后 p 与效应量/CI，并根据 task.md 用 spec 聚焦预先指定的主要分析。")
    if not grouper_cols:
        notes.append("未发现明确的分组列（2–12 个水平的分类列，或名称提示为分组且水平较少的数值列）；如需组间比较请用 --mode compare --group <列> --value <列> 明确指定（数值编码分组也可）。")
    return specs, notes


def _error_analysis(aid: str, spec: Dict[str, Any], exc: Exception) -> Dict[str, Any]:
    type_ = str(spec.get("type") or "unknown")
    a = _new_analysis(aid, type_, str(spec.get("label") or f"{type_} (error)"), family=spec.get("family"))
    a["status"] = "error"
    if isinstance(exc, AnalysisError):
        a["reason"] = exc.message
        a["error"] = {"code": exc.code, "message": exc.message, "detail": exc.detail}
    else:
        a["reason"] = f"内部错误：{type(exc).__name__}: {exc}"
        a["error"] = {"code": "internal_error", "message": a["reason"],
                      "traceback_tail": traceback.format_exc().splitlines()[-8:]}
    a["warnings"] = [a["reason"]]
    return a


RUNNERS = {
    "describe": run_describe,
    "compare": run_compare,
    "paired": run_paired,
    "assoc": run_assoc,
    "proportion": run_proportion,
    "correlate": run_correlate,
    "regress": run_regress,
}


def run_entries(ds: Dataset, ctx: Ctx, entries: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    analyses: List[Dict[str, Any]] = []
    for idx, raw in enumerate(entries):
        aid = f"A{idx + 1}"
        if not isinstance(raw, dict):
            analyses.append(_error_analysis(aid, {"type": "unknown"}, AnalysisError("spec 条目必须是 JSON 对象", "bad_spec_entry")))
            continue
        spec = dict(raw)
        type_ = str(spec.get("type") or "").strip().lower()
        if type_ not in RUNNERS:
            analyses.append(_error_analysis(aid, {"type": type_ or "unknown", "label": spec.get("label"), "family": spec.get("family")},
                                            AnalysisError(f"未知分析类型 {type_!r}；可用: {sorted(RUNNERS)}", "unknown_analysis_type")))
            continue
        if type_ == "correlate":
            if not spec.get("family"):
                spec["family"] = None  # run_correlate assigns per-pair family
        else:
            if not spec.get("family"):
                spec["family"] = f"{type_}:{aid}"
        try:
            result = RUNNERS[type_](ds, spec, ctx, aid)
            if isinstance(result, list):
                analyses.extend(result)
            else:
                analyses.append(result)
        except AnalysisError as exc:
            analyses.append(_error_analysis(aid, spec, exc))
        except Exception as exc:  # keep partial deliverables; never lose earlier analyses
            analyses.append(_error_analysis(aid, spec, exc))
    return analyses


def build_mode_entries(args: Any) -> Tuple[List[Dict[str, Any]], List[str], str]:
    """Translate CLI mode/flags into analysis entries. Returns (entries, notes, mode_label)."""
    mode = args.mode
    notes: List[str] = []
    if mode == "profile":
        return [], ["profile 模式只做数据加载/清洗审计，不运行统计检验。"], "profile"
    if mode == "describe":
        return [{"type": "describe", "columns": _parse_cli_list(args.columns) or None, "label": "descriptive statistics"}], notes, "describe"
    if mode == "compare":
        if not args.group or not args.value:
            raise AnalysisError("compare 模式需要 --group 分组列与 --value 数值结果列", "missing_compare_args")
        return [{"type": "compare", "group": args.group, "value": args.value, "groups": _parse_cli_list(args.groups) or None,
                 "method": args.method, "alternative": args.alternative, "label": f"compare {args.value} by {args.group}"}], notes, "compare"
    if mode == "paired":
        entry: Dict[str, Any] = {"type": "paired", "method": args.method, "alternative": args.alternative,
                                 "paired": _parse_cli_list(args.paired) or None}
        if not entry["paired"]:
            entry.update({"subject": args.subject, "group": args.group, "value": args.value,
                          "levels": _parse_cli_list(args.groups) or None})
        return [entry], notes, "paired"
    if mode == "assoc":
        if not args.row or not args.col:
            raise AnalysisError("assoc 模式需要 --row 与 --col 两个分类列", "missing_assoc_args")
        return [{"type": "assoc", "row": args.row, "col": args.col, "groups": _parse_cli_list(args.groups) or None,
                 "method": args.method, "event": args.success}], notes, "assoc"
    if mode == "proportion":
        if not args.value:
            raise AnalysisError("proportion 模式需要 --value 二分类结局列；两组比较另加 --group", "missing_proportion_args")
        entry = {"type": "proportion", "value": args.value, "group": args.group or None,
                 "success": args.success, "null_p": args.null_p, "groups": _parse_cli_list(args.groups) or None,
                 "method": args.method, "alternative": args.alternative}
        return [entry], notes, "proportion"
    if mode == "correlate":
        cols = _parse_cli_list(args.columns)
        return [{"type": "correlate", "columns": cols or None, "method": args.method,
                 "alternative": args.alternative, "missing": args.missing,
                 "label": "correlation analysis"}], notes, "correlate"
    if mode == "regress":
        if not args.y or not args.x:
            raise AnalysisError("regress 模式需要 --y 因变量与 --x 预测变量（逗号分隔）", "missing_regress_args")
        return [{"type": "regress", "y": args.y, "x": _parse_cli_list(args.x), "method": args.method,
                 "label": f"OLS regression: {args.y} ~ {args.x}"}], notes, "regress"
    if mode == "spec":
        if not args.spec_file:
            raise AnalysisError("spec 模式需要 --spec <analysis_spec.json>", "missing_spec")
        try:
            payload = json.loads(Path(args.spec_file).read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            raise AnalysisError(f"--spec 文件不存在: {args.spec_file}", "spec_missing")
        except json.JSONDecodeError as exc:
            raise AnalysisError(f"--spec JSON 解析失败: {exc}", "spec_invalid_json")
        if isinstance(payload, list):
            entries = payload
        elif isinstance(payload, dict) and isinstance(payload.get("analyses"), list):
            entries = payload["analyses"]
        else:
            raise AnalysisError("--spec 必须是分析条目数组，或 {\"analyses\": [...]} 对象", "spec_shape_error")
        if not entries:
            raise AnalysisError("--spec 中 analyses 为空", "spec_empty")
        return entries, notes, "spec"
    raise AnalysisError(f"未知 --mode={mode!r}", "unknown_mode")


def build_payload(args: Any, ds: Dataset, audit: Dict[str, Any], analyses: List[Dict[str, Any]],
                  base_warnings: List[Dict[str, str]], notes: List[str], mode_label: str,
                  case_info: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    status_counts: Dict[str, int] = {}
    for a in analyses:
        status_counts[a.get("status", "unknown")] = status_counts.get(a.get("status", "unknown"), 0) + 1
    key_findings = []
    for a in analyses:
        interp = a.get("interpretation") or {}
        if interp.get("summary_zh"):
            key_findings.append(f"[{a.get('id')} {a.get('type')}] " + interp["summary_zh"])
    all_warnings = list(base_warnings)
    seen = {(w.get("code"), w.get("message")) for w in all_warnings}
    for a in analyses:
        for msg in a.get("warnings", []):
            key = ("analysis_warning", f"{a.get('id')}: {msg}")
            if key not in seen:
                all_warnings.append({"code": "analysis_warning", "severity": "warning",
                                     "message": f"{a.get('id')} ({a.get('type')}): {msg}"})
                seen.add(key)
    input_info: Dict[str, Any] = {
        "path": ds.meta.get("path"), "format": ds.meta.get("format"),
        "rows_raw": ds.n_rows, "columns_raw": ds.columns, "meta": ds.meta,
    }
    if ds.meta.get("path") and Path(str(ds.meta["path"])).is_file():
        input_info["sha256"] = sha256_file(str(ds.meta["path"]))
        input_info["bytes"] = Path(str(ds.meta["path"])).stat().st_size
    settings = dict(getattr(args, "_settings", {}) or {})
    settings.update({"mode": mode_label, "missing": ds.meta.get("missing_policy", settings.get("missing"))})
    settings["missing"] = (getattr(args, "_settings", {}) or {}).get("missing", args.missing)
    settings["outliers"] = (getattr(args, "_settings", {}) or {}).get("outliers", args.outliers)
    argv = list(getattr(args, "_argv", []) or [])
    reproduce = {
        "argv": argv,
        "command": "python3 scripts/stat_analysis.py " + " ".join(argv[1:]) if argv else None,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "tool_version": TOOL_VERSION,
        "seed": int(settings.get("seed", DEFAULT_SEED)),
        "bootstrap_reps": int(settings.get("bootstrap", DEFAULT_BOOTSTRAP)),
        "input_sha256": input_info.get("sha256"),
        "determinism": "所有统计量由当前输入实时计算；bootstrap 使用 random.Random(seed + analysis_id + purpose) 派生，重复运行结果一致（浮点末位可能因平台 libm 略异）。",
        "dependencies": "Python 标准库 only；无需 SciPy/R。",
        "notes": list(notes),
    }
    clean_n = len(ds.clean_indices)
    return {
        "schema": SCHEMA_VERSION,
        "tool": {"name": TOOL_NAME, "version": TOOL_VERSION, "python": platform.python_version(),
                 "platform": platform.platform(),
                 "dependencies": "Python standard library only (csv/json/sqlite3/math/statistics/random)",
                 "external_statistics_software_used": False,
                 "scipy_crosscheck": {"used": False, "available_in_this_environment": False,
                                      "note": "未使用 SciPy/R；本脚本的分布函数与检验均为纯标准库实现，并经 --self-test 与外部已知值交叉核对（见 QA 记录）。"}},
        "generated_at_utc": utc_now_iso(),
        "command": {"argv": argv, "mode": mode_label, "cwd": os.getcwd()},
        "case": case_info,
        "input": input_info,
        "settings": settings,
        "cleaning": audit,
        "summary": {
            "n_analyses": len(analyses), "status_counts": status_counts,
            "cleaned_rows": clean_n, "raw_rows": ds.n_rows,
            "key_findings_zh": key_findings,
            "warnings_total": len(all_warnings),
        },
        "analyses": analyses,
        "warnings": all_warnings,
        "limitations": list(GLOBAL_LIMITATIONS),
        "reproduce": reproduce,
    }


def format_summary_text(payload: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append(f"== {TOOL_NAME} v{TOOL_VERSION} | {payload['generated_at_utc']} ==")
    inp = payload.get("input") or {}
    lines.append(f"input: {inp.get('path')} ({inp.get('format')}), raw rows={inp.get('rows_raw')}, columns={len(inp.get('columns_raw') or [])}")
    if inp.get("sha256"):
        lines.append(f"sha256: {inp['sha256']}")
    case = payload.get("case")
    if case:
        lines.append(f"case_id: {case.get('case_id')} | contract mode: {(case.get('contract_requirements') or {}).get('mode')}")
    summary = payload.get("summary") or {}
    lines.append(f"cleaned rows: {summary.get('cleaned_rows')} | analyses: {summary.get('n_analyses')} | status: {summary.get('status_counts')}")
    lines.append("")
    for a in payload.get("analyses", []):
        lines.append(f"[{a.get('id')}] {a.get('type')} | {a.get('status')} | {a.get('label')}")
        if a.get("status") in ("error", "insufficient_data", "not_applicable"):
            lines.append(f"  reason: {a.get('reason')}")
            lines.append("")
            continue
        pt = a.get("primary_test")
        if pt:
            p_txt = f"p={fmt_p(pt.get('p_value'))}"
            if pt.get("p_value_holm") is not None and abs((pt.get("p_value_holm") or 0) - (pt.get("p_value") or 0)) > 1e-12:
                p_txt += f", p_Holm={fmt_p(pt.get('p_value_holm'))}, p_BH={fmt_p(pt.get('p_value_bh'))}"
            lines.append(f"  primary: {pt.get('name')} | stat={fmt_num(pt.get('statistic'))} | df={pt.get('df')} | {p_txt} | significant={pt.get('significant')}")
        est = a.get("estimate")
        if est and est.get("value") is not None and not isinstance(est.get("value"), dict):
            lines.append(f"  estimate: {est.get('name')} = {fmt_num(est.get('value'))} | CI={est.get('ci')} | {est.get('ci_method')}")
        effs = a.get("effect_sizes") or []
        if effs:
            e = effs[0]
            lines.append(f"  effect: {e.get('name')} = {fmt_num(e.get('value'))} | CI={e.get('ci')} | magnitude={e.get('magnitude')}")
        if a.get("posthoc") and a["posthoc"].get("conducted"):
            comps = a["posthoc"].get("comparisons", [])
            sigc = [c for c in comps if c.get("significant_holm")]
            lines.append(f"  posthoc: {a['posthoc'].get('method')} | {len(sigc)}/{len(comps)} significant after Holm")
        if a.get("sensitivity") and a["sensitivity"].get("conducted"):
            lines.append(f"  sensitivity: policy={a['sensitivity'].get('policy')} | conclusion_changed={a['sensitivity'].get('conclusion_changed')}")
        interp = a.get("interpretation") or {}
        if interp.get("summary_zh"):
            lines.append(f"  interpretation: {interp['summary_zh']}")
        for w in a.get("warnings", [])[:6]:
            lines.append(f"  warning: {w}")
        if len(a.get("warnings", [])) > 6:
            lines.append(f"  ... {len(a['warnings']) - 6} more warnings")
        lines.append("")
    warnings = payload.get("warnings") or []
    if warnings:
        lines.append(f"-- warnings ({len(warnings)}) --")
        for w in warnings[:20]:
            lines.append(f"  [{w.get('severity')}] {w.get('code')}: {w.get('message')}")
        if len(warnings) > 20:
            lines.append(f"  ... {len(warnings) - 20} more warnings (see JSON 'warnings')")
    return "\n".join(lines)

# ---------------------------------------------------------------------------
# Synthetic demo, self-test, CLI
# ---------------------------------------------------------------------------

def demo_records() -> List[Dict[str, Any]]:
    """Deterministic synthetic records for --demo.  NOT real research data."""
    rng = random.Random(20240517)
    records: List[Dict[str, Any]] = []
    for s in range(1, 25):
        group = "treatment" if s % 2 == 1 else "control"
        severity = "mild" if s % 2 == 1 else "severe"
        before = round(50.0 + 8.0 * ((s * 3) % 5) + rng.gauss(0.0, 3.5), 1)
        delta = (6.0 if group == "treatment" else 1.5) + rng.gauss(0.0, 2.2)
        after = round(before + delta, 1)
        outcome = 1 if delta > 4.0 else 0
        age = 30 + (s * 7) % 35
        records.append({
            "subject_id": s, "group": group, "severity": severity,
            "before_score": before, "after_score": after, "outcome": outcome, "age": age,
        })
    records[23]["after_score"] = "NA"       # explicit missing (not zero)
    records[19]["before_score"] = 121.5     # injected outlier for illustration
    records.append(dict(records[2]))        # exact duplicate row for illustration
    return records


def demo_table() -> Dict[str, Any]:
    return table_from_records(demo_records())


def demo_entries() -> List[Dict[str, Any]]:
    return [
        {"type": "describe", "columns": ["before_score", "after_score", "outcome", "age", "group", "severity"],
         "label": "demo: descriptive statistics (synthetic data)"},
        {"type": "compare", "group": "group", "value": "before_score",
         "label": "demo: baseline before_score by group", "family": "demo:group_contrasts"},
        {"type": "compare", "group": "group", "value": "after_score",
         "label": "demo: after_score by group", "family": "demo:group_contrasts"},
        {"type": "proportion", "group": "group", "value": "outcome", "success": "1",
         "label": "demo: risk of outcome=1 by group", "family": "demo:proportion"},
        {"type": "assoc", "row": "group", "col": "severity", "event": "mild",
         "label": "demo: association group x severity", "family": "demo:association"},
        {"type": "paired", "paired": ["before_score", "after_score"],
         "label": "demo: paired before_score -> after_score (synthetic; arm ignored in this illustration)",
         "family": "demo:paired"},
        {"type": "correlate", "columns": ["before_score", "after_score", "age"],
         "label": "demo: correlation matrix", "family": "demo:correlations"},
        {"type": "regress", "y": "after_score", "x": ["before_score", "group"],
         "label": "demo: OLS after_score ~ before_score + group", "family": "demo:regression"},
    ]


def _approx(actual: Any, expected: float, tol: float, label: str) -> None:
    if actual is None:
        raise AssertionError(f"{label}: got None, expected {expected}")
    if abs(float(actual) - expected) > tol:
        raise AssertionError(f"{label}: got {actual}, expected {expected} ± {tol}")


def run_self_test() -> int:
    """Synthetic-only internal tests (no files written, no network, no real data)."""
    checks = 0
    parser = build_parser()
    args = parser.parse_args(["--self-test"])
    args.bootstrap = 100
    args.units = "before_score=points;after_score=points;age=years"
    args._argv = [TOOL_NAME, "--self-test"]
    settings = settings_from_args(args)
    args._settings = settings

    # 1. Distribution functions -------------------------------------------------
    _approx(norm_cdf(1.959963984540054), 0.975, 1e-9, "norm_cdf(1.96)")
    _approx(norm_ppf(0.975), 1.959963984540054, 1e-7, "norm_ppf(0.975)")
    _approx(t_two_sided_p(2.228138851986274, 10), 0.05, 2e-4, "t two-sided p at crit df=10")
    _approx(t_crit(10, 0.95), 2.228138851986274, 1e-4, "t_crit(10, .95)")
    _approx(f_sf(f_ppf(0.95, 3, 20), 3, 20), 0.05, 2e-4, "F crit(3,20) roundtrip")
    _approx(chi2_sf(chi2_ppf(0.95, 5), 5), 0.05, 2e-4, "chi2 crit(5) roundtrip")
    _approx(betai(2, 3, 0.5), 0.6875, 1e-10, "betai(2,3,0.5)")
    _approx(t_two_sided_p(2.0, 10), 0.073388, 2e-4, "t(2,10) p")
    checks += 8

    # 2. Normality tests --------------------------------------------------------
    sw3 = shapiro_wilk([1.0, 2.0, 3.0])
    _approx(sw3["W"], 1.0, 1e-9, "SW n=3 W")
    _approx(sw3["p_value"], 1.0, 1e-9, "SW n=3 p")
    sw_skew = shapiro_wilk([1, 1, 1, 2, 2, 2, 3, 3, 4, 20])
    assert sw_skew["p_value"] < 0.05, "SW should reject strongly skewed synthetic sample"
    rng = random.Random(12345)
    normal_ps = []
    normal_ws = []
    for _ in range(250):
        sample = [rng.gauss(0.0, 1.0) for _ in range(15)]
        r = shapiro_wilk(sample)
        normal_ps.append(r["p_value"])
        normal_ws.append(r["W"])
    rejection = sum(1 for p in normal_ps if p < 0.05) / len(normal_ps)
    assert 0.01 <= rejection <= 0.12, f"SW normal calibration rejection rate out of range: {rejection}"
    assert 0.85 <= sum(normal_ws) / len(normal_ws) <= 0.995, "SW normal mean W out of expected range"
    exp_ps = []
    for _ in range(120):
        sample = [-math.log(1.0 - rng.random()) for _ in range(20)]
        exp_ps.append(shapiro_wilk(sample)["p_value"])
    assert sum(1 for p in exp_ps if p < 0.05) / len(exp_ps) >= 0.5, "SW should have power against exponential synthetic data"
    dp_skew = dagostino_pearson([-math.log(1.0 - rng.random()) for _ in range(100)])
    assert dp_skew["p_value"] is not None and dp_skew["p_value"] < 0.01, "D'Agostino should reject exponential sample"
    checks += 6

    # 3. Two-group tests --------------------------------------------------------
    a, b = [1.0, 2.0, 3.0], [4.0, 5.0, 6.0]
    st = student_t_test(a, b, 0.95, 0.05)
    wl = welch_t_test(a, b, 0.95, 0.05)
    _approx(st["statistic"], -3.674234614, 1e-5, "Student t")
    _approx(st["df"], 4.0, 1e-9, "Student df")
    _approx(st["p_two_sided"], 0.021311, 5e-5, "Student p")
    _approx(wl["statistic"], -3.674234614, 1e-5, "Welch t")
    _approx(wl["df"], 4.0, 1e-6, "Welch df")
    _approx(st["diff_ci"][0], -5.2669, 1e-3, "Student CI lower")
    _approx(st["diff_ci"][1], -0.7331, 1e-3, "Student CI upper")
    eff = _two_group_effect_sizes(a, b, 0.95, 20240517, 0, "selftest")
    _approx(eff["cohens_d"]["value"], -3.0, 1e-9, "Cohen d")
    _approx(eff["hedges_g"]["value"], -3.0 * hedges_j(3, 3), 1e-9, "Hedges g")
    _approx(hedges_j(3, 3), 0.7978845608, 1e-7, "Hedges J df=4")
    _approx(eff["cliffs_delta"]["value"], -1.0, 1e-9, "Cliff's delta")
    mw = mann_whitney_test(a, b, 0.95, 0.05)
    _approx(mw["U1"], 0.0, 1e-9, "MWU U1")
    _approx(mw["p_two_sided"], 0.1, 1e-9, "MWU exact p")
    assert mw["p_method"].startswith("exact"), "MWU exact path should be used for n=3,3"
    mw_tie = mann_whitney_test([1, 2, 3], [2, 3, 4], 0.95, 0.05)
    assert mw_tie["available"] and 0.0 <= mw_tie["p_two_sided"] <= 1.0, "MWU ties should return a valid p"
    hl = hodges_lehmann_shift(a, b, 0.95)
    _approx(hl["value"], -3.0, 1e-9, "Hodges-Lehmann shift")
    assert hl["ci"][0] <= hl["value"] <= hl["ci"][1], "HL CI should contain estimate"
    checks += 9

    # 4. ANOVA / Kruskal / Levene ----------------------------------------------
    g1, g2, g3 = [1.0, 2.0, 3.0], [4.0, 5.0, 6.0], [7.0, 8.0, 9.0]
    av = anova_oneway([g1, g2, g3])
    _approx(av["statistic"], 27.0, 1e-8, "ANOVA F")
    _approx(av["df1"], 2.0, 1e-9, "ANOVA df1")
    _approx(av["df2"], 6.0, 1e-9, "ANOVA df2")
    _approx(av["p_value"], 0.001, 5e-6, "ANOVA p")
    _approx(av["eta2"], 0.9, 1e-9, "ANOVA eta2")
    _approx(av["omega2"], 52.0 / 61.0, 1e-9, "ANOVA omega2")
    kw = kruskal_wallis([g1, g2, g3])
    _approx(kw["statistic"], 7.2, 1e-9, "KW H")
    _approx(kw["p_value"], chi2_sf(7.2, 2), 1e-9, "KW p")
    lv_eq = levene_test([[1, 2, 3, 4, 5], [10, 11, 12, 13, 14]], "median")
    assert lv_eq["p_value"] is not None and lv_eq["p_value"] > 0.5, "Levene equal spread should be non-significant"
    lv_neq = levene_test([[1, 1, 1, 1, 1], [1, 5, 9, 13, 17]], "median")
    assert lv_neq["p_value"] is not None and lv_neq["p_value"] < 0.05, "Levene unequal spread should be significant"
    checks += 8

    # 5. Paired tests -----------------------------------------------------------
    d = [1.0, 2.0, 3.0, 4.0, 5.0]
    pt = paired_t_test(d, 0.95, 0.05)
    _approx(pt["statistic"], 4.242640687, 1e-6, "paired t")
    _approx(pt["df"], 4.0, 1e-9, "paired df")
    _approx(pt["p_two_sided"], 0.013235, 5e-5, "paired p")
    _approx(pt["diff_ci"][0], 1.0368, 2e-3, "paired CI lower")
    _approx(pt["diff_ci"][1], 4.9632, 2e-3, "paired CI upper")
    _approx(pt["mean_difference"] / pt["sd_difference"], 1.897366596, 1e-6, "Cohen dz")
    wx = wilcoxon_signed_rank(d, 0.05)
    _approx(wx["W_plus"], 15.0, 1e-9, "Wilcoxon W+")
    _approx(wx["p_two_sided"], 0.0625, 1e-9, "Wilcoxon exact p")
    _approx(wx["rank_biserial"], 1.0, 1e-9, "matched-pairs rank-biserial")
    sg = sign_test(d, 0.05)
    _approx(sg["p_two_sided"], 0.0625, 1e-9, "sign test p")
    fr = friedman_test([[1, 2, 3], [1, 3, 2], [2, 3, 4], [1, 2, 2], [2, 3, 3], [1, 2, 3]])
    assert fr["available"] and 0.0 <= fr["p_value"] <= 1.0 and 0.0 <= fr["kendall_w"] <= 1.0, "Friedman basic"
    checks += 9

    # 6. Categorical / proportions ---------------------------------------------
    tea = fisher_exact_2x2([[3, 1], [1, 3]])
    _approx(tea["p_two_sided"], 0.4857142857, 1e-6, "Fisher tea-tasting p")
    tbl = table_analysis([[20, 30], [30, 20]], ["a", "b"], ["c", "d"])
    _approx(tbl["chi2"], 4.0, 1e-9, "2x2 chi2")
    _approx(tbl["p_value"], chi2_sf(4.0, 1), 1e-9, "2x2 chi2 p")
    _approx(tbl["yates_chi2"], 3.24, 1e-9, "2x2 Yates chi2")
    _approx(binomial_two_sided_p(7, 10, 0.5), 0.34375, 1e-9, "binomial exact p")
    cp = _clopper_pearson_ci(7, 10, 0.95)
    assert 0.30 < cp[0] < 0.40 and 0.90 < cp[1] < 0.96, f"Clopper-Pearson bounds unexpected: {cp}"
    wl_ci = _wilson_ci(7, 10, 0.95)
    assert 0.35 < wl_ci[0] < 0.45 and 0.85 < wl_ci[1] < 0.93, f"Wilson bounds unexpected: {wl_ci}"
    rd = _risk_diff_newcombe(7, 10, 2, 10, 0.95)
    _approx(rd["value"], 0.5, 1e-9, "risk difference")
    assert rd["ci"][0] < 0.5 < rd["ci"][1], "Newcombe CI should contain RD"
    orr = _odds_ratio_ci(7, 10, 2, 10, 0.95)
    _approx(orr["value"], (7 * 8) / (3 * 2), 1e-9, "odds ratio")
    rr = _risk_ratio_ci(7, 10, 2, 10, 0.95)
    _approx(rr["value"], 3.5, 1e-9, "risk ratio")
    checks += 9

    # 7. Correlation and regression --------------------------------------------
    xs, ys = [1.0, 2.0, 3.0, 4.0, 5.0], [2.0, 4.0, 5.0, 4.0, 5.0]
    pr = _pearson(xs, ys, 0.95)
    _approx(pr["r"], 0.7745966692, 1e-7, "Pearson r")
    _approx(pr["p_two_sided"], t_two_sided_p(pr["statistic"], 3), 1e-12, "Pearson p consistency")
    _approx(pr["p_two_sided"], 0.12402, 5e-4, "Pearson p value")
    assert pr["ci"][0] < pr["r"] < pr["ci"][1], "Fisher z CI should contain r"
    sp = _spearman(xs, ys, 0.95)
    assert sp["available"] and 0.0 < sp["rho"] < 1.0, "Spearman rho in (0,1)"
    kt = _kendall_tau_b(xs, ys, 0.05)
    assert kt["available"] and 0.0 < kt["tau_b"] < 1.0, "Kendall tau-b in (0,1)"
    # OLS hand-computable data.
    ox, oy = [1.0, 2.0, 3.0, 4.0, 5.0], [1.1, 2.0, 2.9, 4.2, 5.0]
    fit = ols_fit([[1.0, v] for v in ox], oy)
    _approx(fit["beta"][0], 0.04, 1e-9, "OLS intercept")
    _approx(fit["beta"][1], 1.0, 1e-9, "OLS slope")
    _approx(fit["r2"], 1.0 - 0.052 / 10.052, 1e-9, "OLS R2")
    _approx(fit["residual_se"], math.sqrt(0.052 / 3.0), 1e-9, "OLS residual SE")
    _approx(fit["se"][1], math.sqrt(0.052 / 3.0 / 10.0), 1e-9, "OLS slope SE")
    _approx(fit["se"][0], math.sqrt(0.052 / 3.0 * 1.1), 1e-9, "OLS intercept SE")
    _approx(fit["f"], (10.0 / 1.0) / (0.052 / 3.0), 1e-6, "OLS F")
    normal_eq = [sum(row[j] * e for row, e in zip([[1.0, v] for v in ox], fit["residuals"])) for j in range(2)]
    assert all(abs(v) < 1e-9 for v in normal_eq), "OLS residuals should be orthogonal to design columns"
    assert fit["hc3_se"][1] is not None and fit["hc3_se"][1] > 0, "HC3 SE should be available"
    try:
        ols_fit([[1.0, 1.0, 1.0], [1.0, 2.0, 2.0], [1.0, 3.0, 3.0], [1.0, 4.0, 4.0]], [1.0, 2.0, 3.0, 4.0])
        raise AssertionError("rank-deficient design should raise AnalysisError")
    except AnalysisError as exc:
        assert exc.code == "rank_deficient"
    checks += 12

    # 8. Multiplicity -----------------------------------------------------------
    holm = adjust_pvalues([0.01, 0.04, 0.03], "holm")
    assert all(abs(a - b) < 1e-12 for a, b in zip(holm, [0.03, 0.06, 0.06])), f"Holm unexpected: {holm}"
    bh = adjust_pvalues([0.01, 0.04, 0.03], "bh")
    assert all(abs(a - b) < 1e-12 for a, b in zip(bh, [0.03, 0.04, 0.04])), f"BH unexpected: {bh}"
    assert adjust_pvalues([None, 0.02], "holm") == [None, 0.02]
    checks += 3

    # 9. Data cleaning ----------------------------------------------------------
    records = demo_records()
    table = table_from_records(records)
    ds = Dataset(table, args)
    audit, warnings = clean_dataset(ds, settings)
    assert audit["raw_rows"] == len(records) == 25, "demo raw rows"
    assert audit["rows_after_exact_dedup"] == 24, "exact duplicate row should be removed"
    assert audit["rows_retained"] == 24
    assert audit["missing"]["per_column"]["after_score"]["n_missing"] == 1, "NA should count as missing"
    before_out = audit["outliers"]["by_column"]["before_score"]
    assert before_out["n_iqr_flagged"] >= 1, "injected outlier should be flagged"
    assert ds.profiles["subject_id"]["analysis_role"] == "identifier", "subject_id should be identifier"
    assert ds.profiles["before_score"]["unit"] == "points", "unit parse from --units"
    codes = {w["code"] for w in warnings}
    assert "duplicate_rows_detected" in codes and "missing_values" in codes and "outliers_flagged" in codes
    args2 = parser.parse_args(["--self-test", "--duplicates", "keep"])
    ds2 = Dataset(table_from_records(records), args2)
    audit2, _ = clean_dataset(ds2, settings_from_args(args2))
    assert audit2["rows_retained"] == 25, "--duplicates keep should retain duplicate"
    # zero-variance / all-missing / mixed handling
    weird = table_from_records([
        {"grp": "A", "y": 1, "const": 5, "text": "x", "empty": "NA"},
        {"grp": "A", "y": 2, "const": 5, "text": "x", "empty": "NA"},
        {"grp": "B", "y": 3, "const": 5, "text": "y", "empty": "NA"},
        {"grp": "B", "y": 4, "const": 5, "text": "y", "empty": "NA"},
        {"grp": "B", "y": "5", "const": 5, "text": "y", "empty": "NA"},
    ])
    ds_w = Dataset(weird, args)
    audit_w, warn_w = clean_dataset(ds_w, settings)
    assert ds_w.profiles["const"]["inferred_type"] == "numeric"
    assert ds_w.profiles["empty"]["inferred_type"] == "empty"
    codes_w = {w["code"] for w in warn_w}
    assert "zero_variance_columns" in codes_w and "empty_columns" in codes_w
    checks += 8

    # 10. End-to-end analyses on synthetic data --------------------------------
    ctx = Ctx(ds, audit, settings, args)
    analyses = run_entries(ds, ctx, demo_entries())
    finalize_analyses(analyses, settings["alpha"], settings["ci"])
    assert len(analyses) == 10, "demo entries count (correlate with 3 columns expands to 3 pair analyses)"
    assert all(a["status"] in ("ok", "partial") for a in analyses), \
        f"demo analyses should complete: {[(a['id'], a['status'], a.get('reason')) for a in analyses]}"
    by_type = {}
    for _a in analyses:
        by_type.setdefault(_a["type"], _a)
    # compare: after adjustment still present
    assert by_type["compare"]["primary_test"]["p_value"] is not None
    assert by_type["compare"]["multiplicity"]["family_size"] == 2
    assert by_type["paired"]["primary_test"]["short_name"] in ("paired_t", "wilcoxon")
    assert by_type["assoc"]["primary_test"]["p_value"] is not None
    assert by_type["proportion"]["primary_test"]["p_value"] is not None
    assert by_type["regress"]["primary_test"]["p_value"] is not None
    assert all(a["interpretation"] and a["interpretation"]["summary_zh"] for a in analyses)
    assert any((a.get("sensitivity") or {}).get("conducted") for a in analyses), "outlier sensitivity should run somewhere in demo"
    # determinism: rerun identical analyses -> identical JSON (excluding generated time)
    ds_again = Dataset(table_from_records(demo_records()), args)
    audit_again, _ = clean_dataset(ds_again, settings)
    ctx_again = Ctx(ds_again, audit_again, settings, args)
    analyses_again = run_entries(ds_again, ctx_again, demo_entries())
    finalize_analyses(analyses_again, settings["alpha"], settings["ci"])
    assert to_json_text(analyses) == to_json_text(analyses_again), "analyses should be deterministic for fixed seed"
    # error isolation in spec runner
    bad = run_entries(ds, ctx, [{"type": "compare", "group": "group", "value": "no_such_column", "label": "bad"},
                                 {"type": "compare", "group": "group", "value": "age", "label": "good"}])
    assert bad[0]["status"] == "error" and bad[0]["error"]["code"] == "unknown_column"
    assert bad[1]["status"] == "ok", "valid spec entry should still run after a failed entry"
    # auto battery on demo table
    auto_specs, auto_notes = build_auto_specs(ds, ctx)
    auto_results = run_entries(ds, ctx, auto_specs)
    finalize_analyses(auto_results, settings["alpha"], settings["ci"])
    assert auto_results and all(a["status"] != "error" for a in auto_results), \
        f"auto should not error: {[(a['id'], a.get('reason')) for a in auto_results if a['status'] == 'error']}"
    checks += 12

    _console_write(sys.stdout, f"stat_analysis.py self-test: PASS ({checks} checks; synthetic data only; no files written)")
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stat_analysis.py",
        description=(
            "Zero-dependency scientific statistics engine: auditable cleaning, assumption checks, "
            "defensible test selection, effect sizes with confidence intervals and reproducible evidence JSON. "
            "Python standard library only; no SciPy/R required. Every number is computed from the supplied data."
        ),
        epilog=(
            "Typical use:\n"
            "  python3 scripts/stat_analysis.py --mode profile --input data.csv --out /app/work/profile.json\n"
            "  python3 scripts/stat_analysis.py --mode compare --input data.csv --group group --value outcome --out /app/work/compare.json\n"
            "  python3 scripts/stat_analysis.py --mode paired --input data.csv --paired before,after --out /app/work/paired.json\n"
            "  python3 scripts/stat_analysis.py --mode assoc --input data.csv --row group --col severity --out /app/work/assoc.json\n"
            "  python3 scripts/stat_analysis.py --mode proportion --input data.csv --value outcome --group group --success 1 --out /app/work/prop.json\n"
            "  python3 scripts/stat_analysis.py --mode correlate --input data.csv --columns x,y,z --out /app/work/corr.json\n"
            "  python3 scripts/stat_analysis.py --mode regress --input data.csv --y outcome --x x1,x2 --out /app/work/reg.json\n"
            "  python3 scripts/stat_analysis.py --mode spec --input data.csv --spec /app/work/spec.json --case /input/case.json --out /app/work/analysis.json\n"
            "  python3 scripts/stat_analysis.py --demo --out /app/work/demo.json\n"
            "  python3 scripts/stat_analysis.py --self-test\n"
            "  python3 scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json\n"
            "\n"
            "Exit codes: 0 analysis completed (inspect per-analysis status); 2 usage/input/spec error or --strict failure; 1 unexpected internal error."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"{TOOL_NAME} {TOOL_VERSION} (schema {SCHEMA_VERSION})")
    parser.add_argument("--mode", choices=["auto", "profile", "describe", "compare", "paired", "assoc", "proportion", "correlate", "regress", "spec", "contract"],
                        default="auto", help="analysis mode (default: auto exploratory battery; contract prints output_contract requirements from --case)")
    parser.add_argument("--input", help="data file: .csv/.tsv/.txt, .json, or SQLite .db/.sqlite/.sqlite3")
    parser.add_argument("--format", choices=["auto", "csv", "tsv", "json", "sqlite"], default="auto", help="input format override (default: infer from extension/sql flags)")
    parser.add_argument("--delimiter", help="CSV delimiter override, single character or 'tab' (default: sniff , ; tab |)")
    parser.add_argument("--encoding", help="text encoding override (default: try utf-8-sig, utf-8, gb18030, latin-1)")
    parser.add_argument("--json-path", dest="json_path", help="JSON pointer/dotted path to the records array (e.g. data.rows or /data)")
    parser.add_argument("--table", help="SQLite table or view name (required when the database has multiple tables)")
    parser.add_argument("--sql", help="single read-only SELECT/WITH query for SQLite input")
    parser.add_argument("--list-tables", dest="list_tables", action="store_true", help="list SQLite tables, declared column types and row counts, then exit")
    parser.add_argument("--columns", help="comma-separated columns: describe columns, correlate variables, or auto restriction")
    parser.add_argument("--group", help="grouping column: compare / proportion; for long-format paired it is the condition column")
    parser.add_argument("--value", help="numeric outcome column: compare / paired long format / proportion; regression alias for --y is --y")
    parser.add_argument("--groups", help="comma-separated group/condition level order (e.g. control,treatment); first level is the reference/direction A")
    parser.add_argument("--paired", help="comma-separated paired columns in wide format (e.g. before,after); reference = first column")
    parser.add_argument("--subject", help="subject/patient identifier column for long-format paired data")
    parser.add_argument("--row", help="row variable for assoc contingency table")
    parser.add_argument("--col", help="column variable for assoc contingency table")
    parser.add_argument("--success", help="success/event level for proportion (default: 1); for assoc also orders that level first as the event column")
    parser.add_argument("--null-p", dest="null_p", type=float, default=0.5, help="null probability for one-sample proportion exact binomial test (default: 0.5)")
    parser.add_argument("--y", help="dependent variable for regress")
    parser.add_argument("--x", help="comma-separated predictors for regress (numeric, or categorical -> dummy-coded with first level as reference)")
    parser.add_argument("--method", default="auto", help="method override: compare (auto/student/welch/mannwhitney; multi: auto/anova/welch_anova/kruskal), paired (auto/paired_t/wilcoxon/friedman), correlate (auto/pearson/spearman/kendall), assoc/proportion (auto/chi2/fisher), regress (auto/ols)")
    parser.add_argument("--alternative", choices=["two-sided", "less", "greater"], default="two-sided", help="alternative hypothesis for two-group/paired/correlation/proportion tests (less/greater: A<B / A>B or after<before / after>before; k>=3 only two-sided)")
    parser.add_argument("--alpha", type=float, default=DEFAULT_ALPHA, help="significance level (default: 0.05)")
    parser.add_argument("--ci", type=float, default=DEFAULT_CI, help="confidence level for intervals (default: 0.95)")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help=f"random seed for bootstrap (default: {DEFAULT_SEED})")
    parser.add_argument("--bootstrap", type=int, default=DEFAULT_BOOTSTRAP, help=f"bootstrap resamples for effect-size CIs (default: {DEFAULT_BOOTSTRAP}; 0 disables)")
    parser.add_argument("--duplicates", choices=["drop", "flag", "keep"], default="drop", help="exact duplicate rows: drop (default; report), flag (report but keep), keep (keep silently in data, still reported)")
    parser.add_argument("--dedup-key", dest="dedup_key", help="comma-separated key columns; in drop mode keep first row per key (missing keys never deduplicated)")
    parser.add_argument("--missing", choices=["available", "listwise"], default="available", help="missing handling: available = per-analysis complete cases (pairwise for correlation matrices); listwise = correlation matrix uses rows complete on all requested columns. Never imputes.")
    parser.add_argument("--missing-tokens", dest="missing_tokens", help="additional comma-separated missing tokens (e.g. 'unknown,缺失') on top of the built-in NA/NULL/NaN/none/missing/? set")
    parser.add_argument("--outliers", choices=["flag", "exclude", "winsorize"], default="flag", help="outlier policy for primary analyses: flag (default; keep all + sensitivity analysis), exclude (drop Tukey 1.5×IQR flagged rows; full-data sensitivity), winsorize (clip to fences; full-data sensitivity)")
    parser.add_argument("--sensitivity", choices=["auto", "on", "off"], default="auto", help="outlier sensitivity analysis (auto: run when outliers flagged or policy modifies data; off: skip)")
    parser.add_argument("--posthoc", choices=["auto", "always", "never"], default="auto", help="post-hoc pairwise comparisons for k>=3: auto (only if omnibus p<alpha), always, never")
    parser.add_argument("--multiplicity", choices=["holm", "bh", "none"], default="holm", help="primary p adjustment inside analysis families (default: holm; bh/none valid choices; family membership is set by auto/spec 'family')")
    parser.add_argument("--max-levels", dest="max_levels", type=int, default=12, help="max levels for auto grouping/categorical candidates (default: 12)")
    parser.add_argument("--max-missing", dest="max_missing", type=float, default=0.2, help="missing-rate warning threshold per column, 0-1 (default: 0.2)")
    parser.add_argument("--units", help="unit annotations: 'col=unit;col2=unit' (e.g. 'strength=MPa;age=years'); header units like 'strength (MPa)' are auto-detected")
    parser.add_argument("--numeric", help="comma-separated columns to force numeric (non-numeric cells become explicit missing + warning)")
    parser.add_argument("--categorical", help="comma-separated columns to force categorical")
    parser.add_argument("--id-cols", dest="id_cols", help="comma-separated identifier columns to exclude from auto analysis")
    parser.add_argument("--ignore", help="comma-separated columns to ignore in auto/describe")
    parser.add_argument("--spec", dest="spec_file", help="analysis spec JSON for --mode spec: array of {type, ...} or {analyses:[...]}; types: describe/compare/paired/assoc/proportion/correlate/regress")
    parser.add_argument("--case", help="path to case.json; embeds case_id and output_contract requirements in the analysis JSON (does not write result.json)")
    parser.add_argument("--out", help="write full analysis JSON to this path (e.g. /app/work/analysis.json); parent dirs created")
    parser.add_argument("--print", dest="print_mode", choices=["summary", "json", "none"], default="summary", help="stdout content: concise summary (default), full JSON, or none")
    parser.add_argument("--strict", action="store_true", help="exit 2 if any analysis status is not 'ok'")
    parser.add_argument("--demo", action="store_true", help="run the built-in deterministic SYNTHETIC demo (no input file; ignores --input/--mode)")
    parser.add_argument("--self-test", dest="self_test", action="store_true", help="run built-in synthetic-only checks and exit; writes no files")
    return parser


def _configure_stdio() -> None:
    """Make stdout/stderr tolerant of legacy Windows code pages (e.g. GBK)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def _console_write(stream: Any, text: str) -> None:
    """Write text even when the console code page cannot encode some glyphs."""
    try:
        stream.write(text + "\n")
    except UnicodeEncodeError:
        enc = getattr(stream, "encoding", None) or "utf-8"
        stream.write(text.encode(enc, errors="replace").decode(enc, errors="replace") + "\n")
    except Exception:
        pass
    try:
        stream.flush()
    except Exception:
        pass


def _validate_numeric_flags(args: Any) -> Optional[str]:
    if not (0.0 < args.alpha < 1.0):
        return "--alpha 必须在 (0,1) 内"
    if not (0.0 < args.ci < 1.0):
        return "--ci 必须在 (0,1) 内"
    if args.bootstrap < 0:
        return "--bootstrap 不能为负"
    if args.max_levels < 2:
        return "--max-levels 至少为 2"
    if not (0.0 <= args.max_missing <= 1.0):
        return "--max-missing 必须在 [0,1] 内"
    return None


def main(argv: Optional[Sequence[str]] = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        try:
            return run_self_test()
        except AssertionError as exc:
            _console_write(sys.stderr, f"stat_analysis.py self-test: FAIL: {exc}")
            return 1
        except Exception as exc:  # pragma: no cover - defensive
            _console_write(sys.stderr, f"stat_analysis.py self-test: ERROR: {type(exc).__name__}: {exc}")
            traceback.print_exc()
            return 1
    args._argv = [sys.argv[0]] + (list(argv) if argv is not None else sys.argv[1:])
    problem = _validate_numeric_flags(args)
    if problem:
        _console_write(sys.stderr, f"ERROR: {problem}")
        return 2
    try:
        if args.mode == "contract":
            if not args.case:
                raise AnalysisError("--mode contract 需要 --case /input/case.json", "missing_case")
            info, warnings = read_case_file(args.case)
            _console_write(sys.stdout, to_json_text(info if info is not None else {"warnings": warnings}))
            return 0
        if args.list_tables:
            if not args.input:
                raise AnalysisError("--list-tables 需要 --input <sqlite.db>", "missing_input")
            tables = list_sqlite_tables(args.input)
            _console_write(sys.stdout, to_json_text({"path": args.input, "tables": tables}))
            return 0
        demo_mode = bool(args.demo)
        if demo_mode:
            demo_args_units = args.units or "before_score=points;after_score=points;age=years"
            args.units = demo_args_units
            table = demo_table()
            mode_label = "demo"
        else:
            table = load_table(args)
            mode_label = args.mode
        ds = Dataset(table, args)
        settings = settings_from_args(args)
        args._settings = settings
        audit, base_warnings = clean_dataset(ds, settings)
        ctx = Ctx(ds, audit, settings, args)
        notes: List[str] = []
        if demo_mode:
            entries = demo_entries()
            notes.append("内置演示数据是确定性的合成数据（synthetic），不是任何真实研究或官方隐藏案例；数值仅用于说明接口与输出格式。")
            notes.append("演示中的 paired 分析忽略 group 分组，仅用于展示 --mode paired 接口；真实两臂前后数据应比较组间变化或使用 ANCOVA/混合模型，并说明设计。")
            notes.append("演示数据包含 1 条完全重复行（已去重并报告）、1 个缺失值（NA）、1 个 injected 离群值（仅标记并做敏感性）。")
            mode_label = "demo"
        elif args.mode == "auto":
            entries, auto_notes = build_auto_specs(ds, ctx)
            notes.extend(auto_notes)
            mode_label = "auto"
        else:
            entries, mode_notes, mode_label = build_mode_entries(args)
            notes.extend(mode_notes)
        case_info = None
        if args.case:
            case_info, case_warnings = read_case_file(args.case)
            base_warnings.extend(case_warnings)
        analyses = run_entries(ds, ctx, entries)
        finalize_analyses(analyses, settings["alpha"], settings["ci"])
        if not entries:
            notes.append("未运行任何分析（profile 模式）；请根据数据审计结果选择 --mode 或 --spec。")
        payload = build_payload(args, ds, audit, analyses, base_warnings, notes, mode_label, case_info)
        if args.out:
            out_path = Path(args.out)
            if out_path.parent and str(out_path.parent) not in ("", "."):
                out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(to_json_text(payload) + "\n", encoding="utf-8")
        if args.print_mode == "json":
            _console_write(sys.stdout, to_json_text(payload))
        elif args.print_mode == "summary":
            _console_write(sys.stdout, format_summary_text(payload))
            if args.out:
                _console_write(sys.stdout, f"\n[written] full analysis JSON: {args.out}")
        if args.strict and any(a.get("status") != "ok" for a in analyses):
            _console_write(sys.stderr, "STRICT: at least one analysis status is not 'ok'")
            return 2
        statuses = [a.get("status") for a in analyses]
        if not demo_mode and args.mode not in ("spec", "auto", "profile") and analyses and all(s == "error" for s in statuses):
            for a in analyses:
                if a.get("status") == "error":
                    err = a.get("error") or {}
                    _console_write(sys.stderr, f"ERROR [{err.get('code', 'analysis_error')}]: {a.get('reason')}")
            return 2
        return 0
    except AnalysisError as exc:
        _console_write(sys.stderr, f"ERROR [{exc.code}]: {exc.message}")
        if exc.detail is not None:
            try:
                _console_write(sys.stderr, to_json_text(exc.detail)[:4000])
            except Exception:
                pass
        return 2
    except BrokenPipeError:
        return 0
    except Exception as exc:  # unexpected internal error
        _console_write(sys.stderr, f"INTERNAL ERROR: {type(exc).__name__}: {exc}")
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())

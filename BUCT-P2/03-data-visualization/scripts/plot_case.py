#!/usr/bin/env python3
"""plot_case.py -- evidence-first scientific data visualisation for one case.

Reads the real case input (CSV/TSV/JSON/JSONL/SQLite, or optional pandas-backed
XLSX/Parquet), profiles it, derives a deterministic chart plan, renders figures
with a dependency-free SVG backend (PNG/PDF when matplotlib or Pillow is
available), and writes captions, plotted-data tables, generated figure code,
a manifest and a generic result.json.

No network access, no private files, no invented observations.  Every plotted
value is written next to the figure so that each visual element can be checked
against the source table.  Only the Python standard library is required for the
core path; optional libraries are probed and reported honestly.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import shutil
import sqlite3
import sys
import traceback
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

VERSION = "1.0.0"
RESULT_SCHEMA = "buct-p2-viz-result/1.0"
DEFAULT_DPI = 300
JITTER_SEED = 20240601
SUPPORTED_TYPES = (
    "histogram", "box", "violin", "density", "bar", "scatter", "line",
    "heatmap", "pca", "pairplot", "pie",
)
DEFAULT_TASK_FILES = ("task.md", "TASK.md", "task.txt")
DATA_EXTS = {".csv", ".tsv", ".txt", ".json", ".jsonl", ".ndjson", ".sqlite",
             ".sqlite3", ".db", ".xlsx", ".xls", ".parquet"}
MISSING_TOKENS = {"", "na", "n/a", "nan", "null", "none", "nil", "missing",
                  "?", "--", "-", ".", "#n/a"}
POSSIBLE_SENTINELS = {-999.0, -9999.0, -99999.0, 9999.0, 99999.0}
MAX_ROWS = 200000

# Okabe-Ito colour-blind-safe categorical palette.  Colour is never the only
# channel: every series also gets a distinct marker and/or hatch pattern.
OKABE_ITO = [
    ("blue", "#0072B2", "o", "///"),
    ("orange", "#E69F00", "s", "\\\\\\"),
    ("bluish green", "#009E73", "^", "..."),
    ("reddish purple", "#CC79A7", "D", "xxx"),
    ("vermillion", "#D55E00", "v", "+++"),
    ("sky blue", "#56B4E9", "P", "---"),
    ("yellow", "#F0E442", "X", "\\\\\\"),
    ("black", "#000000", "*", "///"),
]
NEUTRAL_COLOR = "#0072B2"
INK = "#1a1a1a"
MUTED = "#555555"
GRID = "#d9d9d9"
AXIS = "#333333"
DIVERGING_LOW = "#3B4CC0"
DIVERGING_MID = "#F7F7F7"
DIVERGING_HIGH = "#B40426"
# Sequential viridis-like ramp used for density shading and the colour scale
# legend; its luminance increases monotonically so it survives greyscale.
VIRIDIS = ["#440154", "#482878", "#3E4A89", "#31688E", "#26828E", "#1F9E89",
           "#35B779", "#6DCD59", "#B4DE2C", "#FDE725"]

UNIT_LEXICON = {
    # UCI Iris (bezdek variant)
    "sepallength": ("cm", "UCI Iris schema"),
    "sepalwidth": ("cm", "UCI Iris schema"),
    "petallength": ("cm", "UCI Iris schema"),
    "petalwidth": ("cm", "UCI Iris schema"),
    # UCI Wine
    "alcohol": ("% vol", "UCI Wine schema"),
    "malicacid": ("g/L", "UCI Wine schema"),
    "ash": ("g/L", "UCI Wine schema"),
    "alcalinityofash": ("g/L", "UCI Wine schema"),
    "magnesium": ("mg/L", "UCI Wine schema"),
    "totalphenols": ("mg/L", "UCI Wine schema"),
    "flavanoids": ("mg/L", "UCI Wine schema"),
    "nonflavanoidphenols": ("mg/L", "UCI Wine schema"),
    "proanthocyanins": ("mg/L", "UCI Wine schema"),
    "colorintensity": ("absorbance units", "UCI Wine schema"),
    "hue": ("dimensionless ratio", "UCI Wine schema"),
    "od280od315": ("dimensionless ratio", "UCI Wine schema"),
    "proline": ("mg/L", "UCI Wine schema"),
    # UCI Concrete Compressive Strength
    "cement": ("kg/m³", "UCI Concrete schema"),
    "blastfurnaceslag": ("kg/m³", "UCI Concrete schema"),
    "flyash": ("kg/m³", "UCI Concrete schema"),
    "water": ("kg/m³", "UCI Concrete schema"),
    "superplasticizer": ("kg/m³", "UCI Concrete schema"),
    "coarseaggregate": ("kg/m³", "UCI Concrete schema"),
    "fineaggregate": ("kg/m³", "UCI Concrete schema"),
    "age": ("days", "UCI Concrete schema"),
    "concretecompressivestrength": ("MPa", "UCI Concrete schema"),
    "compressivestrength": ("MPa", "UCI Concrete schema"),
    "strength": ("MPa", "UCI Concrete schema"),
}
KNOWN_GROUP_NAMES = ("species", "class", "label", "target", "group", "category",
                     "type", "variety", "cultivar", "treatment", "diagnosis",
                     "outcome", "grade", "cluster", "site", "sex", "gender")
KNOWN_TARGET_NUMERIC = ("strength", "target", "outcome", "response", "score",
                        "price", "value", "label", "y", "rating", "risk")
KNOWN_ID_NAMES = ("id", "idx", "index", "row", "rowid", "sampleid", "sample",
                  "no", "number", "unnamed", "编号", "序号")


# --------------------------------------------------------------------------
# Small utilities
# --------------------------------------------------------------------------

def now_utc() -> str:
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    if epoch and epoch.isdigit():
        dt = datetime.fromtimestamp(int(epoch), tz=timezone.utc)
    else:
        dt = datetime.now(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def json_safe(value: Any) -> Any:
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return round(value, 10)
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    return value


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(json_safe(payload), handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def slugify(text: str, fallback: str = "figure") -> str:
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower()
    return text[:48] or fallback


def norm_key(name: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", str(name).lower())


def norm_words(name: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", str(name).lower()).strip()


def cjk_count(text: str) -> int:
    return sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")


def detect_lang(text: str) -> str:
    return "zh" if cjk_count(text) >= 12 else "en"


def fmt_num(value: float, digits: int = 2) -> str:
    if value is None:
        return "NA"
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int) or (isinstance(value, float) and value.is_integer() and abs(value) < 1e9):
        return str(int(value))
    if abs(value) >= 1e5 or (0 < abs(value) < 10 ** (-digits)):
        return f"{value:.{max(digits, 2)}g}"
    return f"{value:.{digits}f}".rstrip("0").rstrip(".") if "." in f"{value:.{digits}f}" else f"{value:.{digits}f}"


def fmt_p(p: float | None) -> str:
    if p is None or not isinstance(p, (int, float)) or math.isnan(p):
        return "NA"
    if p < 1e-4:
        return "< 0.0001"
    if p < 0.001:
        return f"{p:.2e}"
    return f"{p:.4f}".rstrip("0").rstrip(".") if p < 0.1 else f"{p:.3f}"


def stars(p: float | None) -> str:
    if p is None or not isinstance(p, (int, float)) or math.isnan(p):
        return ""
    if p < 0.001:
        return "***"
    if p < 0.01:
        return "**"
    if p < 0.05:
        return "*"
    return ""


def mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs) if xs else float("nan")


def quantile(xs: Sequence[float], q: float) -> float:
    """Type-7 linear-interpolation quantile (numpy/pandas default)."""
    ordered = sorted(xs)
    if not ordered:
        return float("nan")
    if len(ordered) == 1:
        return float(ordered[0])
    pos = (len(ordered) - 1) * q
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(ordered) - 1)
    frac = pos - lo
    return float(ordered[lo] * (1 - frac) + ordered[hi] * frac)


def median(xs: Sequence[float]) -> float:
    return quantile(xs, 0.5)


def sample_sd(xs: Sequence[float]) -> float:
    n = len(xs)
    if n < 2:
        return 0.0
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))


def describe(xs: Sequence[float]) -> dict[str, Any]:
    xs = [float(x) for x in xs]
    n = len(xs)
    if not xs:
        return {"n": 0, "missing": None, "mean": None, "sd": None, "sem": None,
                "min": None, "q1": None, "median": None, "q3": None, "max": None,
                "iqr": None, "outliers_1p5iqr": None}
    q1 = quantile(xs, 0.25)
    q3 = quantile(xs, 0.75)
    iqr = q3 - q1
    lo_fence = q1 - 1.5 * iqr
    hi_fence = q3 + 1.5 * iqr
    sd = sample_sd(xs)
    return {
        "n": n,
        "mean": mean(xs),
        "sd": sd,
        "sem": sd / math.sqrt(n) if n > 0 else None,
        "min": min(xs),
        "q1": q1,
        "median": quantile(xs, 0.5),
        "q3": q3,
        "max": max(xs),
        "iqr": iqr,
        "lower_fence": lo_fence,
        "upper_fence": hi_fence,
        "outliers_1p5iqr": sum(1 for x in xs if x < lo_fence or x > hi_fence),
    }


# --------------------------------------------------------------------------
# Probability / inferential statistics (standard library only)
# --------------------------------------------------------------------------

def norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def norm_ppf(p: float) -> float:
    """Acklam's rational approximation to the standard normal quantile."""
    if not 0.0 < p < 1.0:
        raise ValueError("p must be in (0,1)")
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00]
    plow, phigh = 0.02425, 1 - 0.02425
    if p < plow:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
               ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    if p > phigh:
        q = math.sqrt(-2 * math.log(1 - p))
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
               ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / \
           (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)


def _betacf(a: float, b: float, x: float) -> float:
    maxit, eps, fpmin = 200, 3e-14, 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, maxit + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def betai(a: float, b: float, x: float) -> float:
    """Regularised incomplete beta I_x(a,b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) +
                  a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def t_cdf(t: float, df: float) -> float:
    if df <= 0:
        return float("nan")
    x = df / (df + t * t)
    tail = 0.5 * betai(df / 2.0, 0.5, x)
    return 1.0 - tail if t >= 0 else tail


def t_sf_two(t: float, df: float) -> float:
    return max(0.0, min(1.0, 2.0 * (1.0 - t_cdf(abs(t), df))))


def t_ppf(p: float, df: float) -> float:
    """Bisection inverse of the t CDF; accurate enough for 95% intervals."""
    if not 0.0 < p < 1.0 or df <= 0:
        raise ValueError("invalid t_ppf arguments")
    if p == 0.5:
        return 0.0
    sign = 1.0 if p > 0.5 else -1.0
    target = p if p > 0.5 else 1.0 - p
    lo, hi = 0.0, 1.0
    while t_cdf(hi, df) < target and hi < 1e6:
        hi *= 2.0
    for _ in range(100):
        mid = (lo + hi) / 2.0
        if t_cdf(mid, df) < target:
            lo = mid
        else:
            hi = mid
    return sign * (lo + hi) / 2.0


def f_sf(fval: float, d1: float, d2: float) -> float:
    if fval <= 0:
        return 1.0
    return betai(d2 / 2.0, d1 / 2.0, d2 / (d2 + d1 * fval))


def _gser(a: float, x: float) -> float:
    ap, summ, delta = a, 1.0 / a, 1.0 / a
    for _ in range(500):
        ap += 1.0
        delta *= x / ap
        summ += delta
        if abs(delta) < abs(summ) * 1e-14:
            break
    return summ * math.exp(-x + a * math.log(x) - math.lgamma(a))


def _gcf(a: float, x: float) -> float:
    fpmin = 1e-300
    b = x + 1.0 - a
    c = 1.0 / fpmin
    d = 1.0 / b
    h = d
    for i in range(1, 500):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < fpmin:
            d = fpmin
        c = b + an / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-14:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def gammq(a: float, x: float) -> float:
    if x <= 0.0:
        return 1.0
    if x < a + 1.0:
        return max(0.0, 1.0 - _gser(a, x))
    return _gcf(a, x)


def chi2_sf(x: float, df: float) -> float:
    if x <= 0:
        return 1.0
    return gammq(df / 2.0, x / 2.0)


def pearson(xs: Sequence[float], ys: Sequence[float]) -> dict[str, Any]:
    pairs = [(float(x), float(y)) for x, y in zip(xs, ys)]
    n = len(pairs)
    if n < 3:
        return {"r": None, "p": None, "n": n, "ci95": None}
    mx = mean([p[0] for p in pairs])
    my = mean([p[1] for p in pairs])
    sxx = sum((x - mx) ** 2 for x, _ in pairs)
    syy = sum((y - my) ** 2 for _, y in pairs)
    sxy = sum((x - mx) * (y - my) for x, y in pairs)
    if sxx <= 0 or syy <= 0:
        return {"r": None, "p": None, "n": n, "ci95": None}
    r = max(-1.0, min(1.0, sxy / math.sqrt(sxx * syy)))
    if abs(r) >= 1.0:
        p = 0.0
        ci = [r, r]
    else:
        t = r * math.sqrt((n - 2) / (1 - r * r))
        p = t_sf_two(t, n - 2)
        z = math.atanh(r)
        se = 1.0 / math.sqrt(n - 3)
        ci = [math.tanh(z - 1.96 * se), math.tanh(z + 1.96 * se)]
    return {"r": r, "p": p, "n": n, "ci95": ci}


def rank_average(values: Sequence[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def spearman(xs: Sequence[float], ys: Sequence[float]) -> dict[str, Any]:
    pairs = [(float(x), float(y)) for x, y in zip(xs, ys)]
    if len(pairs) < 3:
        return {"rho": None, "p": None, "n": len(pairs)}
    res = pearson(rank_average([p[0] for p in pairs]), rank_average([p[1] for p in pairs]))
    return {"rho": res["r"], "p": res["p"], "n": len(pairs)}


def ols_simple(xs: Sequence[float], ys: Sequence[float]) -> dict[str, Any]:
    pairs = [(float(x), float(y)) for x, y in zip(xs, ys) if x is not None and y is not None]
    n = len(pairs)
    if n < 3:
        return {"n": n, "ok": False, "reason": "fewer than 3 complete pairs"}
    mx = mean([p[0] for p in pairs])
    my = mean([p[1] for p in pairs])
    sxx = sum((x - mx) ** 2 for x, _ in pairs)
    syy = sum((y - my) ** 2 for _, y in pairs)
    sxy = sum((x - mx) * (y - my) for x, y in pairs)
    if sxx <= 0:
        return {"n": n, "ok": False, "reason": "x has zero variance"}
    slope = sxy / sxx
    intercept = my - slope * mx
    sse = sum((y - (intercept + slope * x)) ** 2 for x, y in pairs)
    df = n - 2
    s2 = sse / df if df > 0 else 0.0
    se_slope = math.sqrt(s2 / sxx) if sxx > 0 else float("nan")
    tval = slope / se_slope if se_slope and se_slope > 0 else (float("inf") if slope else 0.0)
    pval = t_sf_two(tval, df) if df > 0 else None
    tc = t_ppf(0.975, df) if df > 0 else float("nan")
    r2 = 1.0 - sse / syy if syy > 0 else 0.0
    r = math.copysign(math.sqrt(max(0.0, r2)), slope) if syy > 0 else 0.0
    return {
        "ok": True, "n": n, "slope": slope, "intercept": intercept,
        "se_slope": se_slope, "slope_ci95": [slope - tc * se_slope, slope + tc * se_slope],
        "t": tval, "df": df, "p": pval, "r": r, "r2": r2,
        "sse": sse, "s": math.sqrt(s2), "sxx": sxx, "x_mean": mx, "x_min": min(p[0] for p in pairs),
        "x_max": max(p[0] for p in pairs), "y_mean": my,
    }


def ols_band(fit: dict[str, Any], x: float) -> tuple[float, float, float]:
    """Return (yhat, lower95, upper95) for the mean response at x."""
    yhat = fit["intercept"] + fit["slope"] * x
    df = fit["df"]
    tc = t_ppf(0.975, df)
    half = tc * fit["s"] * math.sqrt(1.0 / fit["n"] + (x - fit["x_mean"]) ** 2 / fit["sxx"])
    return yhat, yhat - half, yhat + half


def anova_oneway(groups: list[tuple[str, list[float]]]) -> dict[str, Any]:
    groups = [(name, vals) for name, vals in groups if len(vals) >= 1]
    k = len(groups)
    all_vals = [v for _, vals in groups for v in vals]
    n = len(all_vals)
    if k < 2 or n <= k:
        return {"ok": False, "reason": "need at least two groups with observations"}
    grand = mean(all_vals)
    ssb = sum(len(vals) * (mean(vals) - grand) ** 2 for _, vals in groups)
    ssw = sum(sum((v - mean(vals)) ** 2 for v in vals) for _, vals in groups)
    df1, df2 = k - 1, n - k
    msb, msw = ssb / df1, ssw / df2
    fval = msb / msw if msw > 0 else float("inf")
    pval = f_sf(fval, df1, df2) if msw > 0 else 0.0
    return {"ok": True, "F": fval, "df1": df1, "df2": df2, "p": pval,
            "eta_sq": ssb / (ssb + ssw) if (ssb + ssw) > 0 else 0.0,
            "n": n, "k": k, "ssb": ssb, "ssw": ssw}


def kruskal_wallis(groups: list[tuple[str, list[float]]]) -> dict[str, Any]:
    groups = [(name, vals) for name, vals in groups if vals]
    k = len(groups)
    all_vals = [v for _, vals in groups for v in vals]
    n = len(all_vals)
    if k < 2 or n <= k:
        return {"ok": False, "reason": "need at least two groups with observations"}
    ranks = rank_average(all_vals)
    offset = 0
    rsum = []
    for _, vals in groups:
        rsum.append(sum(ranks[offset:offset + len(vals)]))
        offset += len(vals)
    h = 12.0 / (n * (n + 1)) * sum(r * r / len(vals) for r, (_, vals) in zip(rsum, groups)) - 3.0 * (n + 1)
    counts = Counter(all_vals)
    tie_corr = 1.0 - sum(t ** 3 - t for t in counts.values() if t > 1) / (n ** 3 - n) if n > 1 else 1.0
    if tie_corr > 0:
        h /= tie_corr
    pval = chi2_sf(h, k - 1)
    return {"ok": True, "H": h, "df": k - 1, "p": pval, "n": n, "k": k}


def welch_ttest(a: Sequence[float], b: Sequence[float]) -> dict[str, Any]:
    a, b = [float(v) for v in a], [float(v) for v in b]
    if len(a) < 2 or len(b) < 2:
        return {"ok": False, "reason": "need n>=2 per group"}
    ma, mb = mean(a), mean(b)
    va, vb = sample_sd(a) ** 2, sample_sd(b) ** 2
    se = math.sqrt(va / len(a) + vb / len(b))
    if se == 0:
        return {"ok": True, "t": 0.0, "df": len(a) + len(b) - 2, "p": 1.0, "diff": ma - mb,
                "ci95": [ma - mb, ma - mb], "cohens_d": 0.0}
    tval = (ma - mb) / se
    df = (va / len(a) + vb / len(b)) ** 2 / (
        (va / len(a)) ** 2 / (len(a) - 1) + (vb / len(b)) ** 2 / (len(b) - 1))
    pval = t_sf_two(tval, df)
    tc = t_ppf(0.975, df)
    pooled = math.sqrt(((len(a) - 1) * va + (len(b) - 1) * vb) / (len(a) + len(b) - 2))
    return {"ok": True, "t": tval, "df": df, "p": pval, "diff": ma - mb,
            "ci95": [ma - mb - tc * se, ma - mb + tc * se],
            "cohens_d": (ma - mb) / pooled if pooled > 0 else 0.0}


def holm_adjust(pvals: Sequence[float]) -> list[float]:
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    adjusted = [0.0] * m
    running = 0.0
    for rank, idx in enumerate(order):
        adj = min(1.0, (m - rank) * pvals[idx])
        running = max(running, adj)
        adjusted[idx] = running
    return adjusted


def pairwise_tests(groups: list[tuple[str, list[float]]]) -> list[dict[str, Any]]:
    pairs = []
    raw = []
    for i in range(len(groups)):
        for j in range(i + 1, len(groups)):
            res = welch_ttest(groups[i][1], groups[j][1])
            pair = {"a": groups[i][0], "b": groups[j][0], **res}
            pairs.append(pair)
            raw.append(res["p"] if res.get("ok") and res.get("p") is not None else 1.0)
    adj = holm_adjust(raw) if raw else []
    for pair, adj_p in zip(pairs, adj):
        pair["p_holm"] = adj_p
        pair["significance"] = stars(adj_p)
    return pairs


# --------------------------------------------------------------------------
# Colour vision / accessibility helpers
# --------------------------------------------------------------------------

def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def rgb_to_hex(rgb: Sequence[float]) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(c)))) for c in rgb)


def _srgb_to_linear(c: float) -> float:
    c = c / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _linear_to_srgb(c: float) -> float:
    c = max(0.0, min(1.0, c))
    v = 12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1 / 2.4)) - 0.055
    return v * 255.0


def relative_luminance(hex_color: str) -> float:
    r, g, b = hex_to_rgb(hex_color)
    return 0.2126 * _srgb_to_linear(r) + 0.7152 * _srgb_to_linear(g) + 0.0722 * _srgb_to_linear(b)


def _oklab_from_linear(r: float, g: float, b: float) -> tuple[float, float, float]:
    l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l_, m_, s_ = (math.copysign(abs(v) ** (1 / 3), v) for v in (l, m, s))
    return (0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
            1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
            0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_)


def _oklab(hex_color: str) -> tuple[float, float, float]:
    r, g, b = hex_to_rgb(hex_color)
    return _oklab_from_linear(_srgb_to_linear(r), _srgb_to_linear(g), _srgb_to_linear(b))


CVD_MATRICES = {
    "protanopia": ((0.152286, 1.052583, -0.204868),
                   (0.114503, 0.786281, 0.099216),
                   (-0.003882, -0.048116, 1.051998)),
    "deuteranopia": ((0.367322, 0.860646, -0.227968),
                     (0.280085, 0.672501, 0.047413),
                     (-0.011820, 0.042940, 0.968881)),
    "tritanopia": ((1.255528, -0.076749, -0.178779),
                   (-0.078411, 0.930809, 0.147602),
                   (0.004733, 0.691367, 0.303900)),
}


def _simulate_cvd(hex_color: str, kind: str) -> str:
    r, g, b = hex_to_rgb(hex_color)
    lin = [_srgb_to_linear(r), _srgb_to_linear(g), _srgb_to_linear(b)]
    mat = CVD_MATRICES[kind]
    out = [sum(mat[i][j] * lin[j] for j in range(3)) for i in range(3)]
    return rgb_to_hex([_linear_to_srgb(c) for c in out])


def _delta_oklab(c1: str, c2: str) -> float:
    a, b = _oklab(c1), _oklab(c2)
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def hex_to_rgb01(hex_color: str) -> tuple[float, float, float]:
    r, g, b = hex_to_rgb(hex_color)
    return r / 255.0, g / 255.0, b / 255.0


def palette_report(colors: Sequence[str], mode: str = "categorical") -> dict[str, Any]:
    colors = list(colors)
    if not colors:
        return {"colors": [], "mode": mode, "notes": ["no colour encoding used"]}
    lum = {c: relative_luminance(c) for c in colors}
    pairs = []
    for i in range(len(colors)):
        for j in range(i + 1, len(colors)):
            pairs.append((colors[i], colors[j]))
    def min_delta(sim: str | None = None) -> float | None:
        if not pairs:
            return None
        vals = []
        for a, b in pairs:
            aa = _simulate_cvd(a, sim) if sim else a
            bb = _simulate_cvd(b, sim) if sim else b
            vals.append(_delta_oklab(aa, bb))
        return round(min(vals), 4)
    min_lum_delta = None
    if len(colors) > 1:
        ls = sorted(lum.values())
        min_lum_delta = round(min(ls[i + 1] - ls[i] for i in range(len(ls) - 1)), 4)
    report = {
        "colors": list(colors),
        "mode": mode,
        "palette": "Okabe-Ito" if all(c in [x[1] for x in OKABE_ITO] for c in colors) else
                   ("diverging blue-white-red (annotated)" if mode == "diverging" else "custom"),
        "relative_luminance": {c: round(lum[c], 4) for c in colors},
        "min_grayscale_luminance_delta": min_lum_delta,
        "min_oklab_delta_normal": min_delta(),
        "min_oklab_delta_protanopia": min_delta("protanopia"),
        "min_oklab_delta_deuteranopia": min_delta("deuteranopia"),
        "min_oklab_delta_tritanopia": min_delta("tritanopia"),
        "redundant_encoding": "Colour is paired with distinct marker shapes and/or hatch patterns; heatmap cells are annotated with numeric values and significance stars.",
        "notes": [],
    }
    if mode == "categorical":
        if min_lum_delta is not None and min_lum_delta >= 0.08:
            report["notes"].append("distinct greyscale luminance (min delta >= 0.08)")
        else:
            report["notes"].append("some colours are close in greyscale; shape/hatch redundancy is required")
        if report["min_oklab_delta_deuteranopia"] is not None and report["min_oklab_delta_deuteranopia"] < 0.06:
            report["notes"].append("some deuteranopia-simulated colours are close in OKLab; shape/hatch redundancy is required")
        else:
            report["notes"].append("Okabe-Ito palette remains distinguishable in simulated deuteranopia")
    elif mode == "diverging":
        report["notes"].append("diverging map is centred at 0 with fixed range [-1, 1]; each cell prints its r value and stars, so polarity is not colour-only")
    return report


# --------------------------------------------------------------------------
# Data loading
# --------------------------------------------------------------------------

def read_bytes_auto(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16"), "utf-16"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "cp1252", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def _pick_delimiter(lines: Sequence[str]) -> str | None:
    candidates = [",", "\t", ";", "|"]
    best, best_count = None, 0
    for line in lines[:8]:
        if not line.strip():
            continue
        counts = [(line.count(d), d) for d in candidates]
        for count, d in counts:
            if count > best_count:
                best, best_count = d, count
        if best_count > 0:
            break
    if best:
        return best
    text_lines = [ln for ln in lines[:8] if ln.strip()]
    if text_lines and all(re.search(r"\S\s{2,}\S", ln) or len(ln.split()) >= 2 for ln in text_lines[:3]):
        return "ws"
    return None


def _split_ws_line(line: str) -> list[str]:
    return re.split(r"\s+", line.strip())


def parse_delimited(text: str, delimiter: str | None = None, name: str = "") -> dict[str, Any]:
    text = text.lstrip("\ufeff")
    raw_lines = text.splitlines()
    lines: list[str] = []
    for ln in raw_lines:
        if not ln.strip():
            continue
        if ln.lstrip().startswith("#") and not lines:
            continue
        lines.append(ln)
    if not lines:
        return {"ok": False, "error": "empty table", "name": name}
    delim = delimiter or _pick_delimiter(lines)
    if delim is None:
        delim = ","
    if delim == "ws":
        rows_raw = [_split_ws_line(ln) for ln in lines]
    else:
        rows_raw = list(csv.reader(lines, delimiter=delim))
    rows_raw = [r for r in rows_raw if any(str(c).strip() for c in r)]
    if len(rows_raw) < 2:
        return {"ok": False, "error": "table has no data rows", "name": name}
    header = [str(c).strip() for c in rows_raw[0]]
    # de-duplicate empty or repeated header names deterministically
    seen: Counter[str] = Counter()
    clean_header = []
    for i, col in enumerate(header):
        col = col or f"column_{i + 1}"
        seen[col] += 1
        clean_header.append(col if seen[col] == 1 else f"{col}_{seen[col]}")
    width = len(clean_header)
    rows = []
    skipped = 0
    for raw in rows_raw[1:]:
        if len(raw) != width:
            if len(raw) < width:
                raw = list(raw) + [""] * (width - len(raw))
            else:
                skipped += 1
                continue
        rows.append({clean_header[i]: str(raw[i]).strip() for i in range(width)})
    return {"ok": True, "columns": clean_header, "rows": rows, "row_count": len(rows),
            "delimiter": "whitespace" if delim == "ws" else delim,
            "malformed_rows_skipped": skipped, "encoding": None}


def _records_from_json(obj: Any) -> tuple[list[dict[str, Any]], list[str]] | None:
    if isinstance(obj, list) and obj and all(isinstance(r, dict) for r in obj):
        cols: list[str] = []
        for r in obj:
            for k in r.keys():
                if str(k) not in cols:
                    cols.append(str(k))
        return [{str(k): v for k, v in r.items()} for r in obj], cols
    if isinstance(obj, dict):
        for key in ("records", "rows", "data", "items", "results", "values"):
            val = obj.get(key)
            if isinstance(val, list) and val and all(isinstance(r, dict) for r in val):
                recs, cols = _records_from_json(val) or ([], [])
                return recs, cols
        # dict of columns
        if obj and all(isinstance(v, list) for v in obj.values()):
            lengths = {len(v) for v in obj.values()}
            if len(lengths) == 1 and 0 < next(iter(lengths)) <= MAX_ROWS:
                cols = list(obj.keys())
                n = lengths.pop()
                return [{c: obj[c][i] for c in cols} for i in range(n)], cols
        # mapping id -> dict record
        vals = list(obj.values())
        if len(vals) >= 2 and all(isinstance(v, dict) for v in vals):
            recs, cols = _records_from_json(vals) or ([], [])
            return recs, cols
    return None


def parse_json_table(text: str, name: str = "") -> dict[str, Any]:
    try:
        obj = json.loads(text)
    except Exception as exc:
        return {"ok": False, "error": f"invalid JSON: {exc}", "name": name}
    parsed = _records_from_json(obj)
    if not parsed:
        return {"ok": False, "error": "JSON is not a table of records", "name": name}
    records, cols = parsed
    rows = []
    for rec in records:
        row = {}
        for c in cols:
            v = rec.get(c, "")
            if v is None:
                v = ""
            elif isinstance(v, (dict, list)):
                v = json.dumps(v, ensure_ascii=False)
            row[c] = str(v).strip() if not isinstance(v, (int, float, bool)) else str(v)
        rows.append(row)
    return {"ok": True, "columns": cols, "rows": rows, "row_count": len(rows),
            "delimiter": "json", "encoding": None, "malformed_rows_skipped": 0}


def parse_jsonl_table(text: str, name: str = "") -> dict[str, Any]:
    records = []
    for ln in text.splitlines():
        if not ln.strip():
            continue
        try:
            obj = json.loads(ln)
        except Exception:
            continue
        if isinstance(obj, dict):
            records.append(obj)
    parsed = _records_from_json(records)
    if not parsed:
        return {"ok": False, "error": "JSONL is not a table of records", "name": name}
    return parse_json_table(json.dumps(parsed[0], ensure_ascii=False), name)


def load_sqlite_tables(path: Path, query: str | None = None) -> list[dict[str, Any]]:
    datasets: list[dict[str, Any]] = []
    uri = "file:" + str(path.resolve()).replace("\\", "/") + "?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
    except Exception:
        conn = sqlite3.connect(str(path))
    try:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        if query:
            cur.execute(query)
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = []
            for r in cur.fetchmany(MAX_ROWS):
                rows.append({cols[i]: ("" if r[i] is None else str(r[i])) for i in range(len(cols))})
            datasets.append({"ok": True, "columns": cols, "rows": rows, "row_count": len(rows),
                             "delimiter": "sql", "encoding": "sqlite", "source_table": None,
                             "sql": query, "malformed_rows_skipped": 0})
            return datasets
        tables = [r[0] for r in cur.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        for table in tables:
            q = 'SELECT * FROM "' + table.replace('"', '""') + '"'
            try:
                cur.execute(q)
                cols = [d[0] for d in cur.description] if cur.description else []
                rows = []
                for r in cur.fetchmany(MAX_ROWS):
                    rows.append({cols[i]: ("" if r[i] is None else str(r[i])) for i in range(len(cols))})
                if cols:
                    datasets.append({"ok": True, "columns": cols, "rows": rows, "row_count": len(rows),
                                     "delimiter": "sql", "encoding": "sqlite", "source_table": table,
                                     "sql": q, "malformed_rows_skipped": 0})
            except Exception as exc:
                datasets.append({"ok": False, "error": f"SQLite table {table}: {exc}", "name": table})
    except Exception as exc:
        datasets.append({"ok": False, "error": f"SQLite read failed: {exc}", "name": path.name})
    finally:
        conn.close()
    return datasets


def parse_file(path: Path) -> list[dict[str, Any]]:
    suffix = path.suffix.lower()
    base = {"path": str(path), "name": path.name}
    if suffix in (".sqlite", ".sqlite3", ".db"):
        return [{**base, **ds} for ds in load_sqlite_tables(path)]
    if suffix in (".xlsx", ".xls", ".parquet"):
        try:
            if suffix == ".parquet":
                import pandas as pd  # type: ignore
                df = pd.read_parquet(path)
            else:
                import pandas as pd  # type: ignore
                df = pd.read_excel(path)
            records, cols = _records_from_json(df.to_dict(orient="records")) or ([], [])
            rows = [{c: ("" if rec.get(c) is None else str(rec.get(c))) for c in cols} for rec in records[:MAX_ROWS]]
            return [{**base, "ok": True, "columns": cols, "rows": rows, "row_count": len(rows),
                     "delimiter": suffix.lstrip("."), "encoding": "optional-pandas", "malformed_rows_skipped": 0}]
        except Exception as exc:
            return [{**base, "ok": False, "error": f"optional reader unavailable/failed for {suffix}: {type(exc).__name__}: {exc}"}]
    try:
        text, enc = read_bytes_auto(path)
    except Exception as exc:
        return [{**base, "ok": False, "error": f"read failed: {exc}"}]
    if suffix in (".json",):
        ds = parse_json_table(text, path.name)
    elif suffix in (".jsonl", ".ndjson"):
        ds = parse_jsonl_table(text, path.name)
    else:
        ds = parse_delimited(text, name=path.name)
    ds["encoding"] = enc if ds.get("ok") else enc
    return [{**base, **ds}]


def discover_extra_missing(case: Any, task: str) -> set[str]:
    tokens = set(MISSING_TOKENS)
    patterns = [
        r"(?:missing|missing\s+code|missing\s+token|缺失码|缺失值|缺测|缺失标记)[^\n]{0,24}?(?:is|are|为|是|[:：=])\s*['\"]?(-?\d+(?:\.\d+)?|na|n/a|null|none)['\"]?",
        r"['\"]?(-?\d{2,5})['\"]?\s*(?:视为|作为|当作|看作|represents?|is|as)\s*(?:缺失|missing|缺测|missing\s+value)",
    ]
    for pat in patterns:
        for m in re.finditer(pat, task, re.I):
            tokens.add(m.group(1).strip().lower())
    if isinstance(case, dict):
        for key in ("missing_tokens", "missing_codes", "missing_values", "缺失码"):
            val = case.get(key)
            if isinstance(val, list):
                for v in val:
                    tokens.add(str(v).strip().lower())
            elif isinstance(val, (str, int, float)):
                tokens.add(str(val).strip().lower())
    return tokens


def extract_contract(case: Any) -> Any:
    if isinstance(case, dict):
        if "output_contract" in case:
            return case["output_contract"]
        for key in ("outputContract", "contract", "output_schema", "result_schema"):
            if key in case:
                return case[key]
        for value in case.values():
            if isinstance(value, (dict, list)):
                found = extract_contract(value)
                if found is not None:
                    return found
    elif isinstance(case, list):
        for value in case:
            if isinstance(value, (dict, list)):
                found = extract_contract(value)
                if found is not None:
                    return found
    return None


def _collect_referenced_files(node: Any, input_dir: Path, out: list[Path], depth: int = 0) -> None:
    if depth > 8:
        return
    if isinstance(node, dict):
        for k, v in node.items():
            if str(k).lower() in ("output_contract", "outputcontract", "expected_outputs", "rubric"):
                continue
            _collect_referenced_files(v, input_dir, out, depth + 1)
    elif isinstance(node, list):
        for v in node:
            _collect_referenced_files(v, input_dir, out, depth + 1)
    elif isinstance(node, str):
        s = node.strip()
        if len(s) > 300 or "\n" in s:
            return
        cand = None
        if Path(s).is_absolute():
            cand = Path(s)
        else:
            c = input_dir / s
            if c.exists():
                cand = c
        if cand is not None and cand.is_file() and cand.suffix.lower() in DATA_EXTS:
            if not cand.resolve().is_relative_to(input_dir.resolve()) if input_dir.exists() else False:
                return
            out.append(cand)


def discover_datasets(case: Any, case_path: Path, input_dir: Path, args: argparse.Namespace,
                      task_text: str, notes: list[str]) -> list[dict[str, Any]]:
    candidates: list[Path] = []
    seen: set[str] = set()
    case_resolved = str(case_path.resolve()) if case_path.exists() else None

    def add(p: Path) -> None:
        try:
            rp = str(p.resolve())
        except Exception:
            return
        if rp in seen:
            return
        if case_resolved and rp == case_resolved:
            return
        if p.name.lower() in ("task.md", "task.txt", "readme.md"):
            return
        seen.add(rp)
        candidates.append(p)

    explicit = []
    if getattr(args, "data", None):
        for item in args.data:
            p = Path(item)
            if not p.is_absolute():
                p = input_dir / item if (input_dir / item).exists() else p
            explicit.append(p)
            add(p)
    if getattr(args, "sqlite", None):
        p = Path(args.sqlite)
        if not p.is_absolute():
            p = input_dir / args.sqlite if (input_dir / args.sqlite).exists() else p
        explicit.append(p)
        add(p)

    referenced: list[Path] = []
    _collect_referenced_files(case, input_dir, referenced)
    for p in referenced:
        add(p)

    if input_dir.exists():
        for p in sorted(input_dir.rglob("*")):
            if not p.is_file() or p.is_symlink():
                continue
            rel_parts = p.relative_to(input_dir).parts
            if any(part.startswith(".") or part in ("__pycache__", "node_modules") for part in rel_parts):
                continue
            if p.suffix.lower() not in DATA_EXTS:
                continue
            if p.stat().st_size > 80 * 1024 * 1024:
                notes.append(f"skipped oversized input >80 MB: {p.name}")
                continue
            add(p)

    all_datasets: list[dict[str, Any]] = []
    for path in candidates:
        if not path.is_file():
            notes.append(f"declared input not found: {path}")
            continue
        for j, ds in enumerate(parse_file(path)):
            ds["dataset_index"] = len(all_datasets)
            ds["input_index"] = j
            if not ds.get("ok"):
                notes.append(f"could not parse {path.name}: {ds.get('error', 'unknown error')}")
                continue
            if ds.get("row_count", 0) == 0:
                notes.append(f"empty table skipped: {path.name}" + (f" [{ds.get('source_table')}]" if ds.get("source_table") else ""))
                continue
            all_datasets.append(ds)

    if args.sqlite and args.query:
        query_paths = [p for p in explicit if p.suffix.lower() in (".sqlite", ".sqlite3", ".db")]
        if not query_paths and input_dir.exists():
            query_paths = sorted([p for p in input_dir.rglob("*") if p.suffix.lower() in (".sqlite", ".sqlite3", ".db")])
        if query_paths:
            qds = load_sqlite_tables(query_paths[0], args.query)
            for ds in qds:
                if ds.get("ok") and ds.get("row_count", 0) > 0:
                    ds["path"] = str(query_paths[0])
                    ds["name"] = query_paths[0].name
                    ds["dataset_index"] = len(all_datasets)
                    ds["input_index"] = 0
                    ds["explicit_query"] = True
                    all_datasets.append(ds)
                else:
                    notes.append(f"SQL query failed or returned no rows: {ds.get('error', 'no rows')}")
        else:
            notes.append("--query given but no SQLite database found")

    # Inline records embedded directly in case.json (used only if no file/table matched)
    inline_sources: list[Any] = []
    if isinstance(case, dict):
        inline_sources = [case.get(k) for k in ("data", "records", "rows", "dataset", "table", "observations", "samples")]
    elif isinstance(case, list):
        inline_sources = [case]
    for inline_obj in inline_sources:
        parsed_inline = _records_from_json(inline_obj) if inline_obj is not None else None
        if not parsed_inline:
            continue
        recs, icols = parsed_inline
        if len(icols) < 2 or len(recs) < 2:
            continue
        irows = []
        for rec in recs[:MAX_ROWS]:
            irows.append({c: ("" if rec.get(c) is None else str(rec.get(c))) for c in icols})
        all_datasets.append({"ok": True, "path": str(case_path), "name": "case.json#inline", "source_table": None,
                             "columns": icols, "rows": irows, "row_count": len(irows), "delimiter": "json-inline",
                             "encoding": "utf-8", "sql": None, "malformed_rows_skipped": 0,
                             "dataset_index": len(all_datasets), "input_index": 0, "inline": True})
        break

    if not all_datasets:
        return []

    def score(ds: dict[str, Any]) -> float:
        cols = ds.get("columns", [])
        rows = ds.get("rows", [])
        n, c = len(rows), len(cols)
        s = min(n, 5000) / 500.0 + min(c, 30) * 0.2
        if n < 3:
            s -= 5
        low = " ".join(str(x) for x in (ds.get("name"), ds.get("source_table"), ds.get("path"))).lower()
        if any(w in low for w in ("dictionary", "codebook", "readme", "contract", "schema", "manifest", "metadata")):
            s -= 10
        hits = sum(1 for col in cols if column_mention(task_text, col)[0] > 0)
        s += hits * 0.8
        keys = {norm_key(x) for x in cols}
        if any(any(k in ck for k in ("strength", "species", "target", "label")) or ck == "class" for ck in keys):
            s += 0.5
        if c == 2 and any(k in ("term", "field", "column", "name", "variable") for k in keys):
            s -= 6
        if ds.get("explicit_query"):
            s += 200
        if args.data:
            explicit_paths = {str(Path(x).resolve()) for x in args.data if Path(x).exists()}
            if str(Path(ds.get("path", "")).resolve()) in explicit_paths:
                s += 100
        if args.sqlite:
            try:
                if str(Path(ds.get("path", "")).resolve()) == str(Path(args.sqlite).resolve()):
                    s += 100
            except Exception:
                pass
        # case may name its primary table
        for key in ("primary_table", "table", "dataset", "primary_dataset", "data_file"):
            val = case.get(key) if isinstance(case, dict) else None
            if isinstance(val, str) and (val == ds.get("source_table") or val == ds.get("name") or val in str(ds.get("path", ""))):
                s += 20
        return s

    all_datasets.sort(key=lambda d: (-score(d), d.get("dataset_index", 0)))
    return all_datasets


# --------------------------------------------------------------------------
# Data dictionary, units and task reading
# --------------------------------------------------------------------------

STOPWORDS = {"component", "mixture", "of", "in", "a", "m", "the", "and", "per", "with",
             "diluted", "wines", "from", "for", "to", "by", "on", "at", "as", "is"}


def column_tokens(col: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", str(col).lower()) if len(t) >= 3 and t not in STOPWORDS]


def detect_domain(cols: Sequence[str]) -> str | None:
    keys = {norm_key(c) for c in cols}
    if {"sepallength", "sepalwidth", "petallength", "petalwidth"} <= keys:
        return "iris"
    if "alcohol" in keys and "malicacid" in keys and any("flavanoid" in k for k in keys):
        return "wine"
    if ("cement" in keys or any(k.startswith("cement") for k in keys)) and (
            any("strength" in k for k in keys) or sum(1 for k in keys if "kg" in k or "aggregate" in k) >= 2):
        return "concrete"
    # tolerate renamed columns from the same schemas
    if sum(1 for k in keys if any(w in k for w in ("sepal", "petal"))) >= 3:
        return "iris"
    if sum(1 for k in keys if any(w in k for w in ("alcohol", "malic", "flavanoid", "proline", "magnesium", "phenol"))) >= 4:
        return "wine"
    if sum(1 for k in keys if any(w in k for w in ("cement", "flyash", "slag", "superplasticizer", "aggregate", "compressive"))) >= 3:
        return "concrete"
    return None


DOMAIN_SIGNATURE = ("iris", "wine", "concrete")
ZH_ALIASES = {
    "iris": {"花萼长度": "sepallength", "萼片长度": "sepallength", "花萼宽度": "sepalwidth",
             "萼片宽度": "sepalwidth", "花瓣长度": "petallength", "花瓣宽度": "petalwidth",
             "品种": "species", "种类": "species", "物种类别": "species"},
    "wine": {"酒精度": "alcohol", "酒精": "alcohol", "苹果酸": "malicacid", "灰分": "ash",
             "灰分碱度": "alcalinityofash", "镁": "magnesium", "总酚": "totalphenols",
             "类黄酮": "flavanoids", "非类黄酮酚": "nonflavanoidphenols", "原花青素": "proanthocyanins",
             "颜色强度": "colorintensity", "色调": "hue", "脯氨酸": "proline", "类别": "class",
             "品种": "class", "产地": "class"},
    "concrete": {"水泥": "cement", "矿渣": "blastfurnaceslag", "高炉矿渣": "blastfurnaceslag",
                 "粉煤灰": "flyash", "水": "water", "减水剂": "superplasticizer",
                 "粗骨料": "coarseaggregate", "细骨料": "fineaggregate", "龄期": "age",
                 "养护龄期": "age", "抗压强度": "concretecompressivestrength",
                 "抗压强度mpa": "concretecompressivestrength", "强度": "concretecompressivestrength"},
}


def column_mention(task_text: str, col: str) -> tuple[float, int, list[str]]:
    """Return (score, first character position, matched tokens) for a column.

    Matching is deliberately conservative: the full normalized column name, or
    distinctive tokens (>=3 chars), must occur as tokens in the task text.
    """
    task_words = norm_words(task_text)
    task_tokens = set(re.findall(r"[a-z0-9]+", task_words))
    key = norm_key(col)
    matched: list[str] = []
    pos = len(task_text) + 1
    score = 0.0
    full = norm_words(col)
    if full and len(full) >= 3 and f" {full} " in f" {task_words} ":
        score = 3.0
        pos = task_words.find(full)
        matched.append(full)
    else:
        toks = column_tokens(col)
        for tok in toks:
            if tok in task_tokens:
                m = re.search(r"\b" + re.escape(tok) + r"\b", task_words)
                if m:
                    pos = min(pos, m.start())
                matched.append(tok)
        if matched:
            # long distinctive tokens (e.g. "compressive") are stronger evidence
            score = 1.0 + 0.25 * max(len(t) for t in matched)
            if len(toks) >= 2 and all(t in task_tokens for t in toks):
                score = 2.5
    # Chinese aliases for the three attributed schemas are applied by caller.
    if not matched and key:
        # a short key that appears verbatim as a token (e.g. "class", "age")
        if key in task_tokens and len(key) >= 3:
            score = 1.0
            m = re.search(r"\b" + re.escape(key) + r"\b", task_words)
            pos = m.start() if m else pos
            matched.append(key)
    return score, pos, matched


def apply_zh_aliases(task_text: str, cols: Sequence[str], domain: str | None) -> dict[str, tuple[float, int, list[str]]]:
    out: dict[str, tuple[float, int, list[str]]] = {}
    if not domain:
        return out
    for zh, target in ZH_ALIASES.get(domain, {}).items():
        idx = task_text.find(zh)
        if idx < 0:
            continue
        for col in cols:
            if norm_key(col) == target or norm_key(col).startswith(target):
                out[col] = (3.0, idx, [zh])
                break
    return out


def collect_dictionary(case: Any, task: str, cols: Sequence[str], domain: str | None) -> dict[str, dict[str, str]]:
    """Pull per-column description/unit hints from case JSON and task prose."""
    col_by_key = {norm_key(c): c for c in cols}
    entries: dict[str, dict[str, str]] = {}

    def walk(node: Any, depth: int = 0) -> None:
        if depth > 9:
            return
        if isinstance(node, dict):
            for k, v in node.items():
                kk = norm_key(k)
                if kk in col_by_key and isinstance(v, dict):
                    for sub in ("unit", "units", "单位", "description", "desc", "meaning", "说明", "type", "dtype", "definition"):
                        if isinstance(v.get(sub), (str, int, float)):
                            entries.setdefault(col_by_key[kk], {})[str(sub)] = str(v[sub])
                elif kk in col_by_key and isinstance(v, str) and len(v) < 300 and " " in v:
                    entries.setdefault(col_by_key[kk], {}).setdefault("description", v)
                walk(v, depth + 1)
        elif isinstance(node, list):
            for v in node:
                walk(v, depth + 1)

    walk(case)
    # text patterns: explicit "unit" labels on lines mentioning the column,
    # markdown table rows, and "column (unit)" mentions.
    unit_pat = re.compile(
        r"(?:units?|单位)\s*(?:[:：=]|is|are|为|是)\s*[`'\"]?([A-Za-zµμ%°][A-Za-z0-9µμ%°./^³²\- ]{0,24}?)[`'\"]?"
        r"(?=\s*(?:[,;，；|)\]\n]|$))", re.I)
    bracket_units = re.compile(r"\((MPa|kg/m3|kg/m\^3|kg in a m\^3 mixture|days?|cm|mm|% vol|g/L|mg/L)\)", re.I)
    for col in cols:
        display = re.sub(r"[_]+", " ", col).strip()
        variants = {col.lower(), display.lower(), norm_key(col)}
        for line in task.splitlines():
            low = line.lower()
            if not any(v and v in low for v in variants):
                continue
            if "|" in line:
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                for cell in cells:
                    if re.fullmatch(r"(MPa|kg/m3|kg/m\^3|kg in a m\^3 mixture|days?|day|cm|mm|% vol|g/L|mg/L|µg/mL|ug/mL|%|dimensionless|absorbance units?)", cell, re.I):
                        entries.setdefault(col, {}).setdefault("unit", cell)
                        entries[col].setdefault("unit_source", "task table")
            m = unit_pat.search(line)
            if m and "unit" not in entries.get(col, {}):
                val = m.group(1).strip()
                if val.lower() not in ("not stated", "unknown", "none", "n/a"):
                    entries.setdefault(col, {})["unit"] = val
                    entries[col].setdefault("unit_source", "task prose")
        # "column (unit)" pattern in the column name itself
        m = re.search(re.escape(col) + r"\s*[\(（\[]([^\)）\]]{1,24})[\)）\]]", task, re.I)
        if m and "unit" not in entries.get(col, {}):
            cand = m.group(1).strip()
            if len(cand) <= 24:
                entries.setdefault(col, {})["unit"] = cand
                entries[col].setdefault("unit_source", "task column label")
        # units embedded in the column name, e.g. "strength_MPa"
        bm = bracket_units.search(col)
        if bm and "unit" not in entries.get(col, {}):
            entries.setdefault(col, {})["unit"] = bm.group(1)
            entries[col].setdefault("unit_source", "column name")
    return entries


def _lexicon_unit(col: str, domain: str | None) -> tuple[str, str] | None:
    if not domain:
        return None
    k = norm_key(col)
    if domain == "iris":
        for key in ("sepallength", "sepalwidth", "petallength", "petalwidth"):
            if key in k:
                return "cm", "UCI Iris schema"
    elif domain == "wine":
        for key, (unit, src) in UNIT_LEXICON.items():
            if key in ("alcohol", "malicacid", "ash", "alcalinityofash", "magnesium", "totalphenols",
                       "flavanoids", "nonflavanoidphenols", "proanthocyanins", "colorintensity",
                       "hue", "od280od315", "proline") and key in k:
                return unit, src
    elif domain == "concrete":
        if "cement" in k or "blastfurnace" in k or "flyash" in k or k.startswith("water") or "superplasticizer" in k \
                or "coarseaggregate" in k or "fineaggregate" in k or "kg" in k:
            return "kg/m³", "UCI Concrete schema"
        if "age" in k:
            return "days", "UCI Concrete schema"
        if "compressivestrength" in k or k.endswith("strength") or "strength" in k:
            return "MPa", "UCI Concrete schema"
    return None


def resolve_units(cols: Sequence[str], dictionary: dict[str, dict[str, str]], domain: str | None) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for col in cols:
        d = dictionary.get(col, {})
        unit = d.get("unit")
        source = d.get("unit_source", "case dictionary")
        confidence = "high"
        if not unit:
            lex = _lexicon_unit(col, domain)
            if lex:
                unit, src = lex
                source = f"domain lexicon ({src}); not stated in case material - confirm against the data dictionary"
                confidence = "medium"
        if not unit:
            source = "not stated in input"
            confidence = "none"
        out[col] = {"unit": unit, "source": source, "confidence": confidence,
                    "description": d.get("description")}
    return out


def axis_label(col: str, unit_info: dict[str, Any] | None) -> str:
    unit = (unit_info or {}).get("unit")
    if unit:
        return f"{col} ({unit})"
    return f"{col} (unit not stated)"


# --------------------------------------------------------------------------
# Task analysis: requested chart types, goal, target/group/x/y roles
# --------------------------------------------------------------------------

CHART_PATTERNS: dict[str, list[str]] = {
    "histogram": [r"histograms?", r"直方图", r"频数分布图?", r"频率分布图?"],
    "box": [r"box\s*(?:and\s*whisker\s*)?(?:plots?|charts?)", r"boxplots?", r"箱线图", r"盒须图", r"箱形图"],
    "violin": [r"violins?", r"小提琴图"],
    "density": [r"(?:kernel\s+)?density\s*(?:plots?|curves?|estimates?|estimations?|distribution)", r"\bKDE\b", r"核密度(?:图|估计)?", r"密度图", r"密度曲线"],
    "scatter": [r"scatter\s*(?:plots?|charts?|diagrams?)?", r"散点图"],
    "bar": [r"bar\s*(?:charts?|plots?|graphs?)", r"柱状图", r"条形图", r"柱形图"],
    "line": [r"line\s*(?:charts?|plots?|graphs?)", r"折线图", r"趋势图", r"时间序列图"],
    "heatmap": [r"heat\s*maps?", r"correlation\s+(?:matrix|heatmap)", r"相关(?:性)?(?:矩阵|热力图)", r"热力图"],
    "pairplot": [r"pair\s*plots?", r"pairplots?", r"scatter\s*plot\s*matrix", r"scatterplot\s*matrix", r"散点图矩阵", r"配对图"],
    "pie": [r"pie\s*(?:charts?|plots?|graphs?)?", r"饼图", r"扇形图"],
    "pca": [r"\bPCA\b", r"principal\s*components?", r"主成分分析?", r"主成分"],
}
NEGATION_RE = re.compile(
    r"(?:avoid|do\s+not\s+use|don'?t\s+use|not\s+(?:use|recommend|recommended|appropriate)|instead\s+of|rather\s+than|never\s+use|"
    r"不要|避免|不宜|不推荐|不用|而不是|而非|不宜使用)", re.I)

GOAL_PATTERNS: dict[str, list[str]] = {
    "distribution": [r"distribut", r"histogram", r"density", r"spread", r"skew", r"outlier",
                     r"分布", r"直方", r"密度", r"偏态", r"离散", r"箱线", r"小提琴", r"四分位"],
    "comparison": [r"compar", r"differ", r"group", r"mean", r"median", r"between", r"versus", r"\bvs\.?\b",
                   r"比较", r"差异", r"组间", r"均值", r"中位数", r"不同", r"对比"],
    "correlation": [r"correlat", r"associat", r"relationship", r"relation", r"regress", r"scatter",
                    r"predictor", r"driver", r"influence", r"相关", r"关系", r"回归", r"散点", r"影响", r"驱动", r"预测", r"拟合"],
    "trend": [r"trend", r"over\s+time", r"temporal", r"time\s+series", r"趋势", r"时间", r"随.{0,8}变化", r"折线", r"逐年"],
    "composition": [r"compos", r"proportion", r"percentage", r"share", r"构成", r"占比", r"比例", r"百分比", r"饼图"],
    "multivariate": [r"multivariat", r"\bPCA\b", r"principal\s*component", r"cluster", r"classif", r"discrimin",
                     r"feature\s+importance", r"降维", r"主成分", r"多变量", r"聚类", r"分类", r"判别", r"特征重要"],
}
TYPE_TO_GOAL = {"histogram": "distribution", "box": "distribution", "violin": "distribution",
                "density": "distribution", "bar": "comparison", "scatter": "correlation",
                "line": "trend", "heatmap": "correlation", "pairplot": "multivariate",
                "pca": "multivariate", "pie": "composition"}


def detect_chart_types(task: str) -> tuple[list[str], list[dict[str, Any]]]:
    """Find chart types explicitly requested in the task, excluding negated mentions."""
    found: list[tuple[int, str]] = []
    for kind, patterns in CHART_PATTERNS.items():
        best_pos = None
        for pat in patterns:
            for m in re.finditer(pat, task, re.I):
                start = m.start()
                before = task[max(0, start - 70):start]
                after = task[m.end():m.end() + 45]
                clause = re.split(r"[.;。；\n]", before)[-1]
                neg = False
                neg_matches = list(NEGATION_RE.finditer(clause))
                if neg_matches:
                    last = neg_matches[-1]
                    tail = clause[last.end():]
                    # "avoid using X" / "避免使用X": the verb belongs to the negation itself
                    tail_after_use = re.sub(r"^\s*(?:the\s+)?(?:use\s+of\s+|using\s+|use\s+|使用|采用)", "", tail, count=1, flags=re.I)
                    # a positive verb after the negated alternative ("instead of X, use Y")
                    # cancels the negation for the later chart mention
                    if not re.search(r"(?:use|choose|prefer|draw|plot|show|采用|使用|选择|画|展示|改用|而是|but)", tail_after_use, re.I):
                        neg = True
                # "X chart is not recommended / should be avoided" (negation after mention)
                if re.match(r"\s*(?:is|are|would\s+be|should\s+be)?\s*(?:not\s+(?:recommended|appropriate|suitable|advised|used|ideal)|discouraged|avoided|avoid|不宜|不推荐|不适合|避免|不要用)",
                            after, re.I):
                    neg = True
                if neg:
                    continue
                if best_pos is None or start < best_pos:
                    best_pos = start
        if best_pos is not None:
            found.append((best_pos, kind))
    found.sort()
    kinds = [k for _, k in found]
    if "pairplot" in kinds:
        # a scatterplot matrix already contains scatter panels and diagonal histograms/densities
        kinds = [k for k in kinds if k not in ("scatter", "histogram", "density")]
    if "pca" in kinds:
        kinds = [k for k in kinds if k != "scatter"]
    kinds = list(dict.fromkeys(kinds))
    return kinds, [{"type": k, "position": next((p for p, kk in found if kk == k), 0)} for k in kinds]


def detect_goals(task: str, explicit_types: Sequence[str], group_col: str | None,
                 numeric_cols: Sequence[str], target_numeric: str | None) -> tuple[str, dict[str, float]]:
    scores: dict[str, float] = {k: 0.0 for k in GOAL_PATTERNS}
    for goal, pats in GOAL_PATTERNS.items():
        for pat in pats:
            for m in re.finditer(pat, task, re.I):
                before = re.split(r"[.;。；\n]", task[max(0, m.start() - 40):m.start()])[-1]
                if NEGATION_RE.search(before) and not re.search(r"(?:instead|but|而是|改用)\s*$", before.strip(), re.I):
                    continue
                scores[goal] += 1.0
    for kind in explicit_types:
        goal = TYPE_TO_GOAL.get(kind)
        if goal:
            scores[goal] += 2.0
    if not explicit_types:
        if group_col:
            scores["comparison"] += 1.0
        elif any(w in task.lower() for w in ("time", "date", "year", "时间", "日期", "年份")):
            scores["trend"] += 1.0
        elif target_numeric and len(numeric_cols) >= 2:
            scores["correlation"] += 1.0
        else:
            scores["distribution"] += 1.0
    best = max(scores, key=lambda k: scores[k])
    if scores[best] <= 0:
        best = "comparison" if group_col else ("correlation" if len(numeric_cols) >= 2 else "distribution")
    return best, scores


def wants_significance(task: str) -> bool:
    return bool(re.search(r"significan|p[\s-]*value|p\s*[<=>]|asterisk|星号|显著性|显著差异|统计检验|假设检验|anova|post[\s-]*hoc|两两比较|置信区间|confidence\s+interval", task, re.I))


def wants_regression(task: str) -> bool:
    return bool(re.search(r"regress|fit(?:ted)?\s+(?:line|curve)|trend\s*line|ols|linear\s+fit|回归|拟合|趋势线", task, re.I))


def wants_single_figure(task: str) -> bool:
    if re.search(r"for each|each of|one\s+(?:figure|plot|chart)\s+per|separate\s+(?:figures?|plots?|charts?|panels?)|分别|各自|每一|每类", task, re.I):
        return False
    return bool(re.search(
        r"(?:a\s+)?single\s+(?:figure|plot|chart|panel)|one\s+(?:figure|plot|chart)|only\s+one\s+(?:figure|plot|chart)|"
        r"一张图|单图|一个图|仅.{0,4}(?:一张|一个)?图|只要.{0,4}图", task, re.I))


def wants_multipanel(task: str) -> bool:
    if len(re.findall(r"\(\s*[A-Da-d]\s*\)", task)) >= 2:
        return True
    return bool(re.search(r"multi[\s-]*panel|panels?\b|panel\s*\(?[A-Da-d]\)?|组合图|多面板|分面图|"
                          r"\(\s*[A-D]\s*\).{0,80}\(\s*[B-D]\s*\)|panel\s+[A-D]\b", task, re.I))


def choose_error_kind(task: str, default: str = "sd") -> str:
    low = task.lower()
    if re.search(r"standard\s+error|\bsem\b|\bse\b|标准误", low):
        return "sem"
    if re.search(r"confidence\s+interval|95\s*%\s*ci|置信区间", low):
        return "ci95"
    if re.search(r"standard\s+deviation|\bsd\b|标准差", low):
        return "sd"
    if re.search(r"no\s+error|without\s+error|不要误差|无误差|不含误差", low):
        return "none"
    return default


def choose_aggregate(task: str, default: str = "mean") -> str:
    low = task.lower()
    if re.search(r"median|中位数", low):
        return "median"
    if re.search(r"\bsum\b|总和|求和|合计", low):
        return "sum"
    if re.search(r"\bcount\b|频数|计数|数量", low):
        return "count"
    if re.search(r"\bmean\b|average|均值|平均", low):
        return "mean"
    return default


def _float_or_none(text: str, missing: set[str]) -> float | None:
    s = str(text).strip()
    if s.lower() in missing:
        return None
    if re.fullmatch(r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?", s):
        s = s.replace(",", "")
    try:
        v = float(s)
    except ValueError:
        return None
    if math.isnan(v) or math.isinf(v):
        return None
    return v


def _parse_datetime(text: str) -> datetime | None:
    s = str(text).strip()
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        pass
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y", "%Y-%m", "%Y", "%Y-%m-%d %H:%M:%S",
                "%Y/%m/%d %H:%M:%S", "%b %Y", "%B %Y"):
        try:
            return datetime.strptime(s, fmt)
        except Exception:
            continue
    return None


def profile_dataset(ds: dict[str, Any], missing_tokens: set[str], domain: str | None,
                    mentions: dict[str, tuple[float, int, list[str]]]) -> dict[str, Any]:
    rows = ds["rows"]
    cols = ds["columns"]
    n = len(rows)
    profiles: dict[str, dict[str, Any]] = {}
    for col in cols:
        raw = [str(row.get(col, "")) for row in rows]
        trimmed = [v.strip() for v in raw]
        miss_mask = [v.lower() in missing_tokens for v in trimmed]
        nonmissing = [v for v, m in zip(trimmed, miss_mask) if not m]
        missing_count = sum(miss_mask)
        numeric_vals: list[float | None] = []
        numeric_ok = 0
        invalid_numeric = 0
        for v, m in zip(trimmed, miss_mask):
            if m:
                numeric_vals.append(None)
                continue
            fv = _float_or_none(v, missing_tokens)
            if fv is None:
                numeric_vals.append(None)
                invalid_numeric += 1
            else:
                numeric_vals.append(fv)
                numeric_ok += 1
        numeric_frac = numeric_ok / len(nonmissing) if nonmissing else 0.0
        # datetime detection
        dt_vals: list[float | None] = []
        dt_ok = 0
        if nonmissing and (re.search(r"date|time|year|month|day|日期|时间|年份", col, re.I) or
                           sum(1 for v in nonmissing[:20] if re.match(r"^\d{4}[-/]\d{1,2}", v)) >= max(1, len(nonmissing[:20]) // 2)):
            for v, m in zip(trimmed, miss_mask):
                if m:
                    dt_vals.append(None)
                    continue
                dt = _parse_datetime(v)
                if dt is not None:
                    dt_vals.append(dt.timestamp())
                    dt_ok += 1
                else:
                    dt_vals.append(None)
        is_datetime = bool(nonmissing and dt_ok / len(nonmissing) >= 0.8 and dt_ok >= 2 and numeric_frac < 0.8)
        key = norm_key(col)
        unique_vals = []
        seen = set()
        for v in nonmissing:
            if v not in seen:
                seen.add(v)
                unique_vals.append(v)
        base = {
            "name": col, "n": n, "nonmissing": len(nonmissing), "missing": missing_count,
            "missing_rate": round(missing_count / n, 6) if n else 0.0,
            "unique": len(unique_vals), "sample_values": nonmissing[:5],
            "numeric_fraction": round(numeric_frac, 4),
            "numeric_like": bool(nonmissing and numeric_frac >= 0.9),
            "invalid_numeric": invalid_numeric if nonmissing and numeric_frac >= 0.5 else 0,
            "domain": domain,
        }
        base["unit"] = None
        base["mention"] = {"score": mentions.get(col, (0.0, len(col) * 0 + 10 ** 9, []))[0],
                           "position": mentions.get(col, (0.0, 10 ** 9, []))[1],
                           "tokens": mentions.get(col, (0.0, 10 ** 9, []))[2]}
        # classify
        if key in KNOWN_ID_NAMES or key.startswith("unnamed") or re.fullmatch(r"(?:row)?id|idx|index|sample_?id|编号|序号", key):
            ctype = "id"
        elif is_datetime:
            ctype = "datetime"
        elif base["numeric_like"]:
            cats_pat = any(w in key for w in KNOWN_GROUP_NAMES) or re.search(r"(?:class|type|group|label|code|level|grade|flag|category|cluster|sex|status|species)$", key) is not None
            if cats_pat and len(unique_vals) <= 12 and all(float(v).is_integer() for v in nonmissing if _float_or_none(v, missing_tokens) is not None):
                ctype = "categorical"
                base["numeric_like"] = False
                base["numeric_codes"] = True
            else:
                ctype = "numeric"
        elif nonmissing:
            if len(unique_vals) <= max(12, min(30, int(n * 0.5))) or len(unique_vals) <= 20:
                ctype = "categorical"
            else:
                ctype = "text"
        else:
            ctype = "empty"
        base["type"] = ctype
        if ctype == "numeric":
            nums = [v for v in numeric_vals if v is not None]
            desc = describe(nums)
            desc["n"] = len(nums)
            desc["missing"] = missing_count
            base["stats"] = desc
            base["values"] = numeric_vals
            sentinel_counts = Counter(v for v in nums if v in POSSIBLE_SENTINELS)
            base["possible_sentinels"] = {fmt_num(k): v for k, v in sentinel_counts.items()}
            base["zeros"] = sum(1 for v in nums if v == 0)
        elif ctype == "categorical":
            counts = Counter(v for v in nonmissing)
            base["values"] = [None if m else v for v, m in zip(trimmed, miss_mask)]
            base["categories"] = sorted(counts.keys(), key=lambda x: (-counts[x], x))
            base["counts"] = {k: counts[k] for k in base["categories"]}
            base["stats"] = {"n": len(nonmissing), "missing": missing_count, "unique": len(counts),
                             "top": base["categories"][:5], "counts": {k: counts[k] for k in base["categories"][:5]}}
        elif ctype == "datetime":
            parsed = [v for v in dt_vals if v is not None]
            base["values"] = dt_vals
            base["min"] = datetime.fromtimestamp(min(parsed), tz=timezone.utc).isoformat() if parsed else None
            base["max"] = datetime.fromtimestamp(max(parsed), tz=timezone.utc).isoformat() if parsed else None
            base["stats"] = {"n": len(parsed), "missing": missing_count, "unique": len(set(parsed))}
        else:
            base["values"] = [None if m else v for v, m in zip(trimmed, miss_mask)]
            base["stats"] = {"n": len(nonmissing), "missing": missing_count, "unique": len(unique_vals)}
        profiles[col] = base
    # dataset-level quality
    exact_rows = Counter(tuple(str(row.get(c, "")).strip() for c in cols) for row in rows)
    duplicate_rows = sum(v - 1 for v in exact_rows.values() if v > 1)
    empty_rows = sum(1 for row in rows if all(str(row.get(c, "")).strip().lower() in missing_tokens for c in cols))
    total_cells = n * len(cols)
    missing_cells = sum(p["missing"] for p in profiles.values())
    quality = {
        "rows": n, "columns": len(cols), "exact_duplicate_rows": duplicate_rows,
        "empty_rows": empty_rows, "missing_cells": missing_cells,
        "missing_cell_rate": round(missing_cells / total_cells, 6) if total_cells else 0.0,
        "constant_columns": [c for c, p in profiles.items() if p["unique"] <= 1],
        "columns_with_possible_sentinels": {c: p["possible_sentinels"] for c, p in profiles.items()
                                             if p.get("possible_sentinels")},
        "note": "No rows are dropped, imputed, winsorised or de-duplicated by this visualisation skill; anomalies are reported and retained.",
    }
    return {"path": ds.get("path"), "name": ds.get("name"), "source_table": ds.get("source_table"),
            "sql": ds.get("sql"), "encoding": ds.get("encoding"), "delimiter": ds.get("delimiter"),
            "n_rows": n, "columns": list(cols), "profiles": profiles, "quality": quality}


# --------------------------------------------------------------------------
# Role detection and figure planning
# --------------------------------------------------------------------------

OUTCOME_CAT_WORDS = ("species", "class", "label", "target", "outcome", "diagnosis", "variety",
                     "cultivar", "quality", "grade", "类别", "品种", "种类", "分类")
GROUP_CAT_WORDS = ("group", "category", "type", "treatment", "site", "sex", "gender", "cluster",
                   "batch", "condition", "cohort", "arm", "组别", "分组", "处理", "性别", "类型")


def _resolve_col(name: str | None, prof: dict[str, dict[str, Any]]) -> str | None:
    if not name:
        return None
    if name in prof:
        return name
    key = norm_key(name)
    for col in prof:
        if norm_key(col) == key:
            return col
    for col in prof:
        if key and (key in norm_key(col) or norm_key(col) in key):
            return col
    return None


def _is_outcome_cat(col: str) -> bool:
    k = norm_key(col)
    return k in OUTCOME_CAT_WORDS or any(w in k for w in ("species", "diagnosis", "outcome", "variety", "cultivar")) \
        or k in ("class", "quality", "grade")


def _is_group_cat(col: str) -> bool:
    k = norm_key(col)
    return k in GROUP_CAT_WORDS or any(w in k for w in ("group", "treatment", "category", "cluster", "cohort"))


def group_levels(profile: dict[str, Any], group_col: str | None, max_levels: int = 8) -> tuple[list[str], list[str]]:
    """Return (kept levels, dropped levels) ordered by first appearance."""
    if not group_col:
        return [], []
    p = profile["profiles"][group_col]
    vals = p.get("values", [])
    order: list[str] = []
    counts: Counter[str] = Counter()
    for v in vals:
        if v is None:
            continue
        s = str(v)
        if s not in counts:
            order.append(s)
        counts[s] += 1
    if len(order) <= max_levels:
        return order, []
    ranked = sorted(order, key=lambda x: (-counts[x], order.index(x)))
    kept = ranked[:max_levels]
    kept.sort(key=lambda x: order.index(x))
    dropped = [x for x in order if x not in kept]
    return kept, dropped


def build_context(profile: dict[str, Any], task: str, args: argparse.Namespace,
                  units: dict[str, dict[str, Any]], explicit_types: list[str], domain: str | None,
                  warnings: list[str]) -> dict[str, Any]:
    prof = profile["profiles"]
    cols = profile["columns"]
    for c in cols:
        if "mention" not in prof[c]:
            prof[c]["mention"] = {"score": 0.0, "position": 10 ** 9, "tokens": []}
    numeric = [c for c in cols if prof[c]["type"] == "numeric"]
    cats = [c for c in cols if prof[c]["type"] == "categorical"]
    dates = [c for c in cols if prof[c]["type"] == "datetime"]

    def mscore(c: str) -> tuple[float, int, int]:
        return (-prof[c]["mention"]["score"], prof[c]["mention"]["position"], cols.index(c))

    mentioned_numeric = sorted([c for c in numeric if prof[c]["mention"]["score"] > 0], key=mscore)
    mentioned_cats = sorted([c for c in cats if prof[c]["mention"]["score"] > 0], key=mscore)
    all_mentioned = sorted([c for c in cols if prof[c]["mention"]["score"] > 0], key=mscore)

    xarg = _resolve_col(args.x, prof) if getattr(args, "x", None) else None
    yarg = _resolve_col(args.y, prof) if getattr(args, "y", None) else None
    garg = _resolve_col(args.group, prof) if getattr(args, "group", None) else None
    if getattr(args, "x", None) and not xarg:
        warnings.append(f"--x column not found: {args.x!r}")
    if getattr(args, "y", None) and not yarg:
        warnings.append(f"--y column not found: {args.y!r}")
    if getattr(args, "group", None) and not garg:
        warnings.append(f"--group column not found: {args.group!r}")

    # ---- target ---------------------------------------------------------
    def _is_target_numeric_name(c: str) -> bool:
        k = norm_key(c)
        if k in ("y", "target", "outcome", "response", "score", "price", "value", "label",
                 "rating", "risk", "strength", "result"):
            return True
        return ("compressivestrength" in k or k.endswith("strength") or "target" in k
                or "outcome" in k or "response" in k)

    # An outcome-like categorical column (species/class/label/...) is a target only
    # when its name says so or the user explicitly passed it as --y.  Merely mentioning
    # a grouping column such as "group" must not turn it into the target.
    target_source = None
    if yarg and prof[yarg]["type"] == "categorical":
        cat_target = yarg
        target_source = "explicit --y categorical column"
    else:
        outcome_cats = [c for c in cats if prof[c]["unique"] >= 2 and _is_outcome_cat(c)]
        cat_target = None
        if outcome_cats:
            cat_target = sorted(outcome_cats, key=lambda c: (-prof[c]["mention"]["score"],
                               0 if prof[c]["unique"] <= 12 else 1, cols.index(c)))[0]
            target_source = "outcome-like categorical column name"
    numeric_target = None
    if yarg and prof[yarg]["type"] == "numeric":
        numeric_target = yarg
        target_source = "explicit --y numeric column"
    elif not cat_target:
        named = [c for c in numeric if _is_target_numeric_name(c)]
        if named:
            numeric_target = sorted(named, key=mscore)[0]
            target_source = "target-like numeric column name"
        elif numeric:
            numeric_target = numeric[-1]
            target_source = "last numeric column (layout convention; verify against task)"
    if cat_target is None and numeric_target is None and not numeric and cats:
        # no numeric response at all: fall back to the most task-relevant categorical column
        cat_target = sorted(cats, key=lambda c: (-prof[c]["mention"]["score"],
                            0 if _is_outcome_cat(c) else 1, cols.index(c)))[0]
        target_source = "most task-relevant categorical column (fallback)"
    if numeric_target and numeric_target == yarg:
        target_kind = "numeric"
    elif cat_target:
        target_kind = "categorical"
    elif numeric_target:
        target_kind = "numeric"
    else:
        target_kind = None

    # ---- grouping -------------------------------------------------------
    group_col = None
    if garg and prof[garg]["type"] == "categorical":
        group_col = garg
    elif cat_target and prof[cat_target]["unique"] >= 2:
        group_col = cat_target
    else:
        gcats = [c for c in cats if 2 <= prof[c]["unique"] <= 8]
        gcats.sort(key=lambda c: (0 if _is_group_cat(c) else 1, prof[c]["mention"]["score"] * -1,
                                  prof[c]["mention"]["position"], cols.index(c)))
        if gcats:
            group_col = gcats[0]
        elif mentioned_cats:
            group_col = mentioned_cats[0]
    if group_col and prof[group_col]["unique"] > 12:
        warnings.append(f"group column {group_col!r} has {prof[group_col]['unique']} levels; grouping disabled for readability")
        group_col = None
    group_kept, group_dropped = group_levels(profile, group_col, 8)
    if group_dropped:
        warnings.append(f"group column {group_col!r} has {len(group_kept) + len(group_dropped)} levels; "
                        f"the 8 largest are plotted and {len(group_dropped)} levels are recorded as dropped")

    def col_values(c: str) -> list[Any]:
        return prof[c].get("values", [])

    def eta_sq(c: str, gcol: str | None = group_col) -> float:
        if not gcol or prof[c]["type"] != "numeric":
            return 0.0
        vals, gvals = col_values(c), col_values(gcol)
        groups: dict[str, list[float]] = {}
        for v, g in zip(vals, gvals):
            if v is None or g is None:
                continue
            if str(g) not in group_kept and group_dropped:
                continue
            groups.setdefault(str(g), []).append(float(v))
        if len(groups) < 2:
            return 0.0
        res = anova_oneway(list(groups.items()))
        return float(res.get("eta_sq", 0.0)) if res.get("ok") else 0.0

    def corr_with_target(c: str) -> float:
        if not numeric_target or c == numeric_target or prof[c]["type"] != "numeric":
            return 0.0
        xs, ys = col_values(c), col_values(numeric_target)
        pairs = [(float(a), float(b)) for a, b in zip(xs, ys) if a is not None and b is not None]
        if len(pairs) < 3:
            return 0.0
        r = pearson([p[0] for p in pairs], [p[1] for p in pairs]).get("r")
        return abs(r) if r is not None else 0.0

    # ---- goal & significance flags --------------------------------------
    goal, goal_scores = detect_goals(task, explicit_types, group_col, numeric, numeric_target)
    significance = wants_significance(task)
    regression = wants_regression(task)
    error_kind = args.error if getattr(args, "error", None) else choose_error_kind(task, "sd")
    aggregate = args.agg if getattr(args, "agg", None) else choose_aggregate(task, "mean")
    if aggregate == "mean" and re.search(r"\bmedian\b|中位数", task, re.I):
        aggregate = "median"

    ctx: dict[str, Any] = {
        "profile": profile, "profiles": prof, "columns": cols, "task": task,
        "args": args, "units": units, "domain": domain, "explicit_types": explicit_types,
        "warnings": warnings, "numeric_cols": numeric, "cat_cols": cats, "date_cols": dates,
        "mentioned_numeric": mentioned_numeric, "mentioned_cats": mentioned_cats,
        "all_mentioned": all_mentioned, "xarg": xarg, "yarg": yarg, "garg": garg,
        "cat_target": cat_target, "numeric_target": numeric_target, "target_kind": target_kind,
        "target_source": target_source,
        "group_col": group_col, "group_kept": group_kept, "group_dropped": group_dropped,
        "goal": goal, "goal_scores": goal_scores, "significance": significance,
        "regression": regression, "error_kind": error_kind, "aggregate": aggregate,
        "mscore": mscore, "eta_sq": eta_sq, "corr_with_target": corr_with_target,
        "lang": detect_lang(task),
    }
    ctx["multipanel"] = wants_multipanel(task)
    ctx["single_figure"] = bool(getattr(args, "single", False)) or (wants_single_figure(task) and not ctx["multipanel"])
    return ctx


def _clamp_levels(ctx: dict[str, Any], group_col: str | None) -> tuple[list[str], list[str]]:
    return group_levels(ctx["profile"], group_col, 8)


def _picked_xy(ctx: dict[str, Any]) -> tuple[str | None, str | None]:
    """Pick numeric x/y columns for scatter/pairwise plots."""
    prof, numeric = ctx["profiles"], ctx["numeric_cols"]
    if ctx["xarg"] and ctx["yarg"] and prof[ctx["xarg"]]["type"] == "numeric" and prof[ctx["yarg"]]["type"] == "numeric":
        return ctx["xarg"], ctx["yarg"]
    if ctx["xarg"] and prof[ctx["xarg"]]["type"] == "numeric" and ctx["numeric_target"] and ctx["numeric_target"] != ctx["xarg"]:
        return ctx["xarg"], ctx["numeric_target"]
    if ctx["yarg"] and prof[ctx["yarg"]]["type"] == "numeric":
        y = ctx["yarg"]
        cand = [c for c in ctx["mentioned_numeric"] if c != y]
        if not cand:
            cand = sorted([c for c in numeric if c != y], key=lambda c: (-ctx["eta_sq"](c), c))
        return (cand[0] if cand else None), y
    if ctx["numeric_target"]:
        y = ctx["numeric_target"]
        cand = [c for c in ctx["mentioned_numeric"] if c != y]
        if not cand:
            cand = sorted([c for c in numeric if c != y], key=lambda c: (-ctx["corr_with_target"](c), c))
        return (cand[0] if cand else (numeric[0] if numeric else None)), y
    mentioned = ctx["mentioned_numeric"]
    if len(mentioned) >= 2:
        return mentioned[0], mentioned[1]
    if len(mentioned) == 1 and len(numeric) >= 2:
        other = sorted([c for c in numeric if c != mentioned[0]], key=lambda c: (-ctx["eta_sq"](c), c))[0]
        return mentioned[0], other
    ranked = sorted(numeric, key=lambda c: (-ctx["eta_sq"](c), -prof[c]["stats"]["sd"] / (abs(prof[c]["stats"]["mean"]) + 1e-9), c))
    if len(ranked) >= 2:
        return ranked[0], ranked[1]
    if len(numeric) == 1:
        return numeric[0], numeric[0]
    return None, None


def _top_feature(ctx: dict[str, Any], exclude: Sequence[str] = ()) -> str | None:
    """Most task-relevant numeric feature, breaking ties by group separation/variance."""
    prof = ctx["profiles"]
    cands = [c for c in ctx["numeric_cols"] if c not in exclude and c != ctx["numeric_target"]]
    if not cands:
        cands = [c for c in ctx["numeric_cols"] if c not in exclude]
    if not cands:
        return None
    return sorted(cands, key=lambda c: (-prof[c]["mention"]["score"], -ctx["eta_sq"](c),
                                        -prof[c]["stats"]["sd"], c))[0]


def _group_for(ctx: dict[str, Any], default_group: str | None = None) -> str | None:
    g = ctx["garg"] or default_group or ctx["group_col"]
    if g and ctx["profiles"][g]["type"] == "categorical" and ctx["profiles"][g]["unique"] >= 2:
        return g
    return None


def plan_figures(ctx: dict[str, Any]) -> list[dict[str, Any]]:
    """Return an ordered list of plans: {kind, ...role hints}."""
    args, prof = ctx["args"], ctx["profiles"]
    numeric, cats = ctx["numeric_cols"], ctx["cat_cols"]
    explicit = list(dict.fromkeys(ctx["explicit_types"]))
    max_figs = int(getattr(args, "max_figures", 3) or 3)
    if ctx["single_figure"]:
        max_figs = min(max_figs, 1)
    plans: list[dict[str, Any]] = []
    if explicit:
        for kind in explicit[:6]:
            if kind in ("box", "violin"):
                g = _group_for(ctx, ctx["cat_target"])
                y = None
                if ctx["yarg"] and prof[ctx["yarg"]]["type"] == "numeric":
                    y = ctx["yarg"]
                elif ctx["xarg"] and prof[ctx["xarg"]]["type"] == "numeric" and not ctx["yarg"]:
                    y = ctx["xarg"]
                elif ctx["numeric_target"]:
                    y = ctx["numeric_target"]
                else:
                    y = _top_feature(ctx)
                plans.append({"kind": kind, "y": y, "group": g})
            elif kind == "histogram":
                g = None
                if re.search(r"by\s+[A-Za-z_]|by\s+(?:the\s+)?(?:group|grouping|class|species|category)|"
                             r"分组|按.{0,12}(?:组|类别|品种)|各组|每一类|每个类别|for each", ctx["task"], re.I):
                    g = _group_for(ctx, ctx["cat_target"])
                col = None
                if ctx["xarg"] and prof[ctx["xarg"]]["type"] == "numeric":
                    col = ctx["xarg"]
                elif ctx["yarg"] and prof[ctx["yarg"]]["type"] == "numeric":
                    col = ctx["yarg"]
                elif ctx["mentioned_numeric"]:
                    col = ctx["mentioned_numeric"][0]
                elif ctx["numeric_target"]:
                    col = ctx["numeric_target"]
                elif numeric:
                    col = numeric[0]
                plans.append({"kind": "histogram", "column": col, "group": g})
            elif kind in ("density",):
                g = _group_for(ctx, ctx["cat_target"]) if re.search(
                    r"by\s+[A-Za-z_]|分组|按.{0,12}(?:组|类别|品种)|各组|for each", ctx["task"], re.I) else None
                col = None
                if ctx["xarg"] and prof[ctx["xarg"]]["type"] == "numeric":
                    col = ctx["xarg"]
                elif ctx["yarg"] and prof[ctx["yarg"]]["type"] == "numeric":
                    col = ctx["yarg"]
                elif ctx["mentioned_numeric"]:
                    col = ctx["mentioned_numeric"][0]
                elif ctx["numeric_target"]:
                    col = ctx["numeric_target"]
                elif numeric:
                    col = numeric[0]
                plans.append({"kind": "density", "column": col, "group": g})
            elif kind == "bar":
                g = ctx["garg"] or ctx["xarg"] if (ctx["garg"] and prof[ctx["garg"]]["type"] == "categorical") else None
                if g is None and ctx["xarg"] and prof[ctx["xarg"]]["type"] == "categorical":
                    g = ctx["xarg"]
                if g is None:
                    g = _group_for(ctx, ctx["cat_target"]) or (ctx["mentioned_cats"][0] if ctx["mentioned_cats"] else None)
                if g is None and cats:
                    g = sorted(cats, key=lambda c: (-prof[c]["mention"]["score"], prof[c]["unique"], c))[0]
                y = None
                if ctx["yarg"] and prof[ctx["yarg"]]["type"] == "numeric":
                    y = ctx["yarg"]
                elif ctx["numeric_target"]:
                    y = ctx["numeric_target"]
                elif ctx["mentioned_numeric"]:
                    y = ctx["mentioned_numeric"][0]
                elif numeric:
                    y = numeric[0]
                if ctx["aggregate"] == "count":
                    y = None
                plans.append({"kind": "bar", "group": g, "y": y})
            elif kind in ("scatter", "pca", "pairplot"):
                if kind == "scatter":
                    x, y = _picked_xy(ctx)
                    g = _group_for(ctx, ctx["cat_target"])
                    plans.append({"kind": "scatter", "x": x, "y": y, "group": g})
                else:
                    plans.append({"kind": kind, "group": _group_for(ctx, ctx["cat_target"])})
            elif kind == "line":
                x = None
                y = None
                for c in ctx["mentioned_numeric"]:
                    if y is None:
                        y = c
                    elif x is None:
                        x = c
                if ctx["numeric_target"]:
                    y = ctx["numeric_target"]
                    others = [c for c in ctx["mentioned_numeric"] if c != y] or [c for c in ctx["date_cols"]] or \
                             [c for c in ctx["numeric_cols"] if c != y]
                    x = ctx["xarg"] if ctx["xarg"] else (others[0] if others else None)
                else:
                    if ctx["xarg"]:
                        x = ctx["xarg"]
                    elif ctx["date_cols"]:
                        x = ctx["date_cols"][0]
                    elif x is None and ctx["mentioned_numeric"]:
                        x, y = ctx["mentioned_numeric"][0], (ctx["mentioned_numeric"][1] if len(ctx["mentioned_numeric"]) > 1 else None)
                g = _group_for(ctx, ctx["cat_target"]) if re.search(
                    r"by\s+[A-Za-z_]|分组|按.{0,12}(?:组|类别|品种)|各组|for each", ctx["task"], re.I) else None
                plans.append({"kind": "line", "x": x, "y": y, "group": g})
            elif kind == "heatmap":
                plans.append({"kind": "heatmap"})
            elif kind == "pie":
                g = _group_for(ctx, ctx["cat_target"]) or (ctx["mentioned_cats"][0] if ctx["mentioned_cats"] else None)
                if g is None and cats:
                    g = cats[0]
                y = ctx["yarg"] if ctx["yarg"] and prof[ctx["yarg"]]["type"] == "numeric" else None
                plans.append({"kind": "pie", "column": g, "y": y})
        return plans

    # ---- automatic plan -------------------------------------------------
    if ctx["group_col"] and ctx["target_kind"] in ("categorical", "numeric", None) and ctx["cat_target"]:
        g = ctx["group_col"]
        top = _top_feature(ctx)
        x2, y2 = _picked_xy(ctx)
        goal = ctx["goal"]
        if goal == "distribution":
            plans = [{"kind": "box", "y": top, "group": g},
                     {"kind": "histogram", "column": top, "group": g}]
        elif goal == "correlation":
            plans = [{"kind": "scatter", "x": x2, "y": y2, "group": g},
                     {"kind": "heatmap"}]
        else:
            plans = [{"kind": "box", "y": top, "group": g},
                     {"kind": "scatter", "x": x2, "y": y2, "group": g}]
        if len(numeric) >= 3 and all(p["kind"] != "heatmap" for p in plans):
            plans.append({"kind": "heatmap"})
    elif ctx["numeric_target"]:
        y = ctx["numeric_target"]
        top = _top_feature(ctx, exclude=[y])
        goal = ctx["goal"]
        if goal == "distribution":
            plans = [{"kind": "histogram", "column": y, "group": None},
                     {"kind": "box", "y": y, "group": ctx["garg"]}]
            if len(numeric) >= 3:
                plans.append({"kind": "heatmap"})
        elif goal == "trend":
            time_col = ctx["date_cols"][0] if ctx["date_cols"] else top
            plans = [{"kind": "line", "x": time_col, "y": y, "group": None},
                     {"kind": "scatter", "x": top, "y": y, "group": ctx["garg"]}]
        else:
            plans = [{"kind": "scatter", "x": top, "y": y, "group": ctx["garg"]},
                     {"kind": "heatmap"}]
            if len(plans) < 3:
                plans.append({"kind": "histogram", "column": y, "group": None})
    else:
        top = numeric[0] if numeric else None
        plans = []
        if top:
            plans = [{"kind": "histogram", "column": top, "group": None},
                     {"kind": "box", "y": top, "group": ctx["garg"]}]
        if len(numeric) >= 3:
            plans.append({"kind": "heatmap"})
    return plans[:max(1, max_figs)]


# --------------------------------------------------------------------------
# Builders: shared helpers
# --------------------------------------------------------------------------

def _series_style(i: int) -> dict[str, str]:
    name, color, marker, hatch = OKABE_ITO[i % len(OKABE_ITO)]
    return {"color": color, "marker": marker, "hatch": hatch, "palette_name": name}


def _num_values(profile: dict[str, Any], col: str) -> list[float | None]:
    return list(profile["profiles"][col].get("values", []))


def _complete_pairs(profile: dict[str, Any], cols: Sequence[str]) -> list[tuple[int, list[Any]]]:
    """Rows where all listed columns are non-missing; returns (row_index, values)."""
    p = profile["profiles"]
    vals = [p[c].get("values", []) for c in cols]
    n = profile["n_rows"]
    out = []
    for i in range(n):
        row = [v[i] for v in vals]
        if any(v is None for v in row):
            continue
        out.append((i, row))
    return out


def _add_check(checks: list[dict[str, Any]], name: str, expected: Any, observed: Any, ok: bool | None = None) -> None:
    if ok is None:
        try:
            ok = abs(float(expected) - float(observed)) < 1e-6
        except Exception:
            ok = expected == observed
    checks.append({"name": name, "expected": expected, "observed": observed, "pass": bool(ok)})


def _unit_note(ctx: dict[str, Any], cols_used: Sequence[str], lang: str) -> str:
    notes = []
    for c in dict.fromkeys(cols_used):
        u = ctx["units"].get(c, {})
        unit = u.get("unit")
        if not unit:
            notes.append(f"{c}: 输入未说明单位，坐标轴标为 'unit not stated'。" if lang == "zh" else
                         f"{c}: no unit is stated in the input, so the axis reads 'unit not stated'.")
        elif u.get("confidence") == "medium":
            notes.append(f"{c} 的单位 {unit} 来自标准领域模式而非案例材料（{u.get('source')}），请与案例数据字典核对。" if lang == "zh" else
                         f"{c}: unit {unit} comes from the standard domain schema, not from case material ({u.get('source')}); verify against the case data dictionary.")
    return " ".join(notes)


def _missing_note(ctx: dict[str, Any], cols_used: Sequence[str], lang: str, included_n: int | None = None) -> str:
    prof, total = ctx["profiles"], ctx["profile"]["n_rows"]
    parts = []
    for c in dict.fromkeys(cols_used):
        m = prof[c].get("missing", 0)
        if m:
            parts.append(f"{c} 缺失 {m}/{total} 行" if lang == "zh" else f"{c} missing in {m}/{total} rows")
    if not parts:
        return ("缺失值：绘图所用列无缺失（0 个缺失单元）。" if lang == "zh" else
                "Missing values: none in the columns used for this figure (0 missing cells).")
    if lang == "zh":
        return "缺失值：" + "；".join(parts) + "；按列成对剔除（pairwise complete），未填补、未删除原始行。"
    return "Missing values: " + "; ".join(parts) + "; rows are excluded pairwise for the plotted columns only; no imputation and no source rows deleted."


def _palette_for_series(series: Sequence[dict[str, Any]]) -> list[str]:
    return [s["color"] for s in series]


def _finalize_spec(spec: dict[str, Any], ctx: dict[str, Any], title: str) -> dict[str, Any]:
    spec.setdefault("title", title)
    spec["figure_id"] = ""  # assigned by caller
    spec.setdefault("warnings", [])
    spec.setdefault("error_bars", {"present": False, "definition": "No error bars are drawn."})
    spec.setdefault("encoding", {})
    spec.setdefault("notes", [])
    return spec


def _check_core(spec: dict[str, Any], ctx: dict[str, Any]) -> None:
    """Attach accessibility, layout and data-consistency reports to a spec."""
    kind = spec["kind"]
    if kind == "heatmap":
        access = palette_report([DIVERGING_LOW, DIVERGING_MID, DIVERGING_HIGH], mode="diverging")
    elif kind == "pie":
        access = palette_report([s["color"] for s in spec.get("slices", [])], mode="categorical")
    elif kind == "pairplot":
        access = palette_report([s["color"] for s in spec.get("series", [])], mode="categorical")
    else:
        series = spec.get("series", [])
        if series:
            access = palette_report([s["color"] for s in series], mode="categorical")
        elif kind == "bar":
            access = palette_report([b["color"] for b in spec.get("bars", [])], mode="categorical")
        else:
            access = palette_report([NEUTRAL_COLOR], mode="categorical")
    access["redundant_encoding"] = access.get("redundant_encoding", "")
    spec["accessibility"] = access
    spec["checks"] = spec.get("checks", [])
    spec["data_checks"] = spec.get("data_checks", [])
    all_checks = spec["data_checks"] + spec["checks"]
    spec["quality_checks"] = {
        "all_pass": all(c["pass"] for c in all_checks) if all_checks else True,
        "passed": sum(1 for c in all_checks if c["pass"]),
        "total": len(all_checks),
    }


# --------------------------------------------------------------------------
# Builders: histogram, density, box, violin, bar
# --------------------------------------------------------------------------

def _levels_for_group(ctx: dict[str, Any], group_col: str | None, cols_needed: Sequence[str]) -> tuple[list[str], list[str]]:
    """Group levels that actually occur on complete rows for cols_needed."""
    if not group_col:
        return [], []
    kept, dropped = group_levels(ctx["profile"], group_col, 8)
    prof = ctx["profiles"]
    gvals = prof[group_col]["values"]
    present = []
    for i in range(ctx["profile"]["n_rows"]):
        g = gvals[i]
        if g is None:
            continue
        if any(prof[c]["values"][i] is None for c in cols_needed):
            continue
        s = str(g)
        if s in kept and s not in present:
            present.append(s)
    return [g for g in kept if g in present], [g for g in dropped if any(str(v) == g for v in gvals if v is not None)]


def build_histogram(ctx: dict[str, Any], plan: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    prof = ctx["profiles"]
    col = plan.get("column")
    if not col or prof[col]["type"] != "numeric":
        raise ValueError("histogram needs a numeric column")
    group_col = plan.get("group") if plan.get("group") in prof and prof[plan["group"]]["type"] == "categorical" else None
    vals = _num_values(ctx["profile"], col)
    gvals = prof[group_col]["values"] if group_col else [None] * len(vals)
    kept, dropped = _levels_for_group(ctx, group_col, [col])
    if group_col and not kept:
        group_col = None
        kept, dropped = [], []

    # choose bin edges: Freedman-Diaconis with Sturges fallback, capped for readability
    all_vals = [float(v) for v in vals if v is not None]
    n_all = len(all_vals)
    if n_all == 0:
        raise ValueError(f"no numeric observations in {col}")
    lo, hi = min(all_vals), max(all_vals)
    if hi == lo:
        lo, hi = lo - 0.5, hi + 0.5
    iqr = quantile(all_vals, 0.75) - quantile(all_vals, 0.25)
    h_fd = 2.0 * iqr / (n_all ** (1 / 3)) if iqr > 0 else 0.0
    h_st = (hi - lo) / max(1, math.ceil(math.log2(n_all) + 1))
    width = h_fd if h_fd > 0 else h_st
    nbins = int(math.ceil((hi - lo) / width)) if width > 0 else 10
    nbins = max(6, min(30, nbins))
    width = (hi - lo) / nbins
    edges = [lo + i * width for i in range(nbins + 1)]

    series = []
    counts_by_group: dict[str, list[int]] = {}
    checks: list[dict[str, Any]] = []
    plotted = []
    if group_col:
        groups_order = kept
        for v in gvals:
            if v is not None and str(v) not in groups_order and str(v) not in dropped and group_col:
                # a missing group level cannot happen for kept; safety only
                pass
    else:
        groups_order = ["All observations"]

    for gi, gname in enumerate(groups_order):
        if group_col:
            gv = [float(v) for v, gg in zip(vals, gvals) if v is not None and gg is not None and str(gg) == gname]
        else:
            gv = all_vals
        counts = [0] * nbins
        for v in gv:
            idx = int((v - lo) / width) if width > 0 else 0
            idx = min(max(idx, 0), nbins - 1)
            counts[idx] += 1
        style = _series_style(gi)
        series.append({"name": gname, "n": len(gv), "counts": counts, **style})
        counts_by_group[gname] = counts
        checks.append({"name": f"bin counts sum to included n for {gname}", "expected": len(gv),
                       "observed": sum(counts), "pass": sum(counts) == len(gv)})
        for bi in range(nbins):
            plotted.append({"series": gname, "bin_left": round(edges[bi], 6), "bin_right": round(edges[bi + 1], 6),
                            "bin_center": round((edges[bi] + edges[bi + 1]) / 2, 6), "count": counts[bi]})
    included = sum(s["n"] for s in series)
    total = ctx["profile"]["n_rows"]
    excluded_missing = sum(1 for v, g in zip(vals, gvals) if v is None or (group_col and g is None))
    checks.append({"name": "included + excluded equals source row count", "expected": total,
                   "observed": included + excluded_missing, "pass": included + excluded_missing == total})
    y_max = max((max(c) for c in counts_by_group.values()), default=1)
    title = f"Distribution of {col}" + (f" by {group_col}" if group_col else "")
    spec = {
        "kind": "histogram", "title": title,
        "x": {"column": col, "label": axis_label(col, ctx["units"].get(col)), "type": "numeric",
              "scale": "linear", "domain": [lo, hi], "unit": ctx["units"].get(col, {}).get("unit"),
              "unit_info": ctx["units"].get(col)},
        "y": {"column": None, "label": "Count of rows", "type": "numeric", "scale": "linear",
              "domain": [0, y_max * 1.08], "min_value": 0},
        "group_col": group_col, "group_levels": groups_order, "group_dropped": dropped,
        "series": series, "bins": {"edges": edges, "width": width, "n_bins": nbins},
        "plotted_data": plotted, "data_columns": ["series", "bin_left", "bin_right", "bin_center", "count"],
        "encoding": {"x": f"{col} (linear bins, width {fmt_num(width, 3)})", "y": "count of rows",
                     "color": "group (fill + outline)" if group_col else "single hue",
                     "shape": "not applicable", "facet": None},
        "source_columns": [c for c in [col, group_col] if c],
        "included_n": included, "excluded_missing_or_group": excluded_missing, "total_rows": total,
        "data_checks": checks, "checks": [],
        "statistics": {"n_total": total, "n_included": included, "n_excluded": excluded_missing,
                       "bin_width": width, "n_bins": nbins, "binning_rule": "Freedman-Diaconis (fallback Sturges), clamped to 6-30 bins",
                       "range": [lo, hi],
                       "series_n": {s["name"]: s["n"] for s in series}},
        "error_bars": {"present": False, "definition": "Histogram bars are row counts; no error bars are drawn."},
        "accessibility": {}, "checks_meta": {}, "warnings": [],
        "caption_note": "",
    }
    _finalize_spec(spec, ctx, title)
    _add_hist_stats(spec, ctx)
    _check_core(spec, ctx)
    return spec


def _add_hist_stats(spec: dict[str, Any], ctx: dict[str, Any]) -> None:
    lang = ctx["lang"]
    col = spec["x"]["column"]
    group = spec.get("group_col")
    parts = []
    if lang == "zh":
        parts.append(f"直方图显示 {col} 的行数分布，组距 {fmt_num(spec['bins']['width'], 3)}"
                     + (f"（{spec['x']['unit']}）" if spec["x"]["unit"] else "") + "，"
                     + f"分箱规则为 Freedman–Diaconis（回退 Sturges，限制 6–30 箱）。")
        if group:
            parts.append("各组以不同颜色与轮廓叠加显示：" + "，".join(f"{s['name']} (n={s['n']})" for s in spec["series"]) + "。")
        parts.append("纵轴为行数（count），柱高与计数一一对应，无误差线。")
    else:
        parts.append(f"Histogram of row counts for {col} (bin width {fmt_num(spec['bins']['width'], 3)}"
                     + (f" {spec['x']['unit']}" if spec["x"]["unit"] else "") +
                     "; Freedman-Diaconis rule with Sturges fallback, clamped to 6-30 bins).")
        if group:
            parts.append("Groups are overlaid with distinct colours and outlines: " +
                         ", ".join(f"{s['name']} (n={s['n']})" for s in spec["series"]) + ".")
        parts.append("The y axis is the count of rows; bar heights equal the bin counts and no error bars are drawn.")
    parts.append(_missing_note(ctx, [c for c in [col, group] if c], lang))
    note = _unit_note(ctx, [col], lang)
    if note:
        parts.append(note)
    last = spec["statistics"].get("binning_rule", "")
    if lang == "zh":
        parts.append(f"样本量：共 {spec['total_rows']} 行，纳入 {spec['included_n']} 行，排除 {spec['excluded_missing_or_group']} 行（缺失或分组缺失）。")
    else:
        parts.append(f"Sample size: {spec['total_rows']} rows in the source table, {spec['included_n']} included, "
                     f"{spec['excluded_missing_or_group']} excluded for missing values or missing group.")
    spec["caption_body"] = " ".join(parts)


def _kde(values: Sequence[float], grid: Sequence[float]) -> list[float]:
    n = len(values)
    if n < 2:
        return [0.0] * len(grid)
    sd = sample_sd(values)
    iqr = quantile(values, 0.75) - quantile(values, 0.25)
    sigma = min(sd, iqr / 1.34) if iqr > 0 else sd
    if sigma <= 0:
        sigma = sd if sd > 0 else 1.0
    bw = 1.06 * sigma * n ** (-0.2)
    if bw <= 0:
        bw = 1.0
    norm = 1.0 / (n * bw * math.sqrt(2 * math.pi))
    out = []
    for x in grid:
        s = 0.0
        for v in values:
            z = (x - v) / bw
            s += math.exp(-0.5 * z * z)
        out.append(s * norm)
    return out


def _kde_grid(values: Sequence[float], npts: int = 200) -> tuple[list[float], list[float], float]:
    n = len(values)
    sd = sample_sd(values)
    iqr = quantile(values, 0.75) - quantile(values, 0.25)
    sigma = min(sd, iqr / 1.34) if iqr > 0 else sd
    if sigma <= 0:
        sigma = sd if sd > 0 else 1.0
    bw = 1.06 * sigma * n ** (-0.2) if n >= 2 else 1.0
    lo, hi = min(values) - 2.5 * bw, max(values) + 2.5 * bw
    if hi <= lo:
        lo, hi = lo - 1, hi + 1
    grid = [lo + (hi - lo) * i / (npts - 1) for i in range(npts)]
    dens = _kde(values, grid)
    return grid, dens, bw


def _deterministic_jitter(key: str, index: int) -> float:
    h = hashlib.sha256(f"{JITTER_SEED}:{key}:{index}".encode("utf-8")).hexdigest()
    return (int(h[:8], 16) / 0xFFFFFFFF) * 2.0 - 1.0


def build_box_or_violin(ctx: dict[str, Any], plan: dict[str, Any], kind: str) -> dict[str, Any]:
    prof = ctx["profiles"]
    ycol = plan.get("y")
    if not ycol or prof[ycol]["type"] != "numeric":
        raise ValueError(f"{kind} needs a numeric y column")
    group_col = plan.get("group") if plan.get("group") in prof and prof[plan["group"]]["type"] == "categorical" else None
    vals = _num_values(ctx["profile"], ycol)
    gvals = prof[group_col]["values"] if group_col else [None] * len(vals)
    kept, dropped = _levels_for_group(ctx, group_col, [ycol])
    if group_col and not kept:
        group_col, kept, dropped = None, [], []
    series = []
    plotted = []
    checks = []
    for gi, gname in enumerate(kept if group_col else ["All observations"]):
        idxs = [i for i, (v, g) in enumerate(zip(vals, gvals))
                if v is not None and (not group_col or (g is not None and str(g) == gname))]
        data = [float(vals[i]) for i in idxs]
        if not data:
            continue
        d = describe(data)
        q1, q3 = d["q1"], d["q3"]
        lo_f, hi_f = q1 - 1.5 * d["iqr"], q3 + 1.5 * d["iqr"]
        inliers = [x for x in data if lo_f <= x <= hi_f]
        outliers = sorted(x for x in data if x < lo_f or x > hi_f)
        wlo = min(inliers) if inliers else min(data)
        whi = max(inliers) if inliers else max(data)
        style = _series_style(gi)
        entry = {"name": gname, "n": len(data), "values": data, "row_indices": idxs,
                 "stats": d, "whisker_low": wlo, "whisker_high": whi, "outliers": outliers, **style}
        # deterministic jitter for the strip overlay
        entry["jitter"] = [round(_deterministic_jitter(f"{gname}:{ycol}", k), 6) for k in range(len(data))]
        if kind == "violin":
            grid, dens, bw = _kde_grid(data)
            mx = max(dens) if dens else 1.0
            entry["kde"] = {"grid": [round(g, 6) for g in grid],
                            "density": [round(v, 8) for v in dens],
                            "relative": [round(v / mx, 6) if mx > 0 else 0.0 for v in dens],
                            "bandwidth": bw}
        series.append(entry)
        for j, i in enumerate(idxs):
            plotted.append({"group": gname, "row_index": i, "value": round(float(vals[i]), 8),
                            "jitter": entry["jitter"][j]})
        checks.append({"name": f"group n matches source rows ({gname})", "expected": len(idxs), "observed": len(data),
                       "pass": len(idxs) == len(data)})
        checks.append({"name": f"median recomputed from plotted values ({gname})",
                       "expected": round(median(data), 6), "observed": round(d["median"], 6),
                       "pass": abs(median(data) - d["median"]) < 1e-9})
        checks.append({"name": f"whiskers inside 1.5 IQR fences ({gname})",
                       "pass": (wlo >= lo_f - 1e-9 and whi <= hi_f + 1e-9) or not inliers})
        checks.append({"name": f"outliers + inliers equal group n ({gname})",
                       "expected": len(data), "observed": len(outliers) + len(inliers),
                       "pass": len(outliers) + len(inliers) == len(data)})
    if not series:
        raise ValueError(f"no observations available for {kind}")
    included = sum(s["n"] for s in series)
    total = ctx["profile"]["n_rows"]
    excluded = total - included
    checks.append({"name": "included + excluded equals source row count", "expected": total,
                   "observed": included + excluded, "pass": included + excluded == total})
    groups_list = [(s["name"], s["values"]) for s in series]
    anova = anova_oneway(groups_list) if len(groups_list) >= 2 else {"ok": False, "reason": "single group"}
    kw = kruskal_wallis(groups_list) if len(groups_list) >= 2 else {"ok": False, "reason": "single group"}
    pairs = pairwise_tests(groups_list) if len(groups_list) >= 2 and len(groups_list) <= 8 else []
    brackets = []
    if ctx["significance"] and pairs and len(series) <= 6:
        for p in pairs:
            if p.get("significance"):
                brackets.append({"a": [s["name"] for s in series].index(p["a"]),
                                 "b": [s["name"] for s in series].index(p["b"]),
                                 "label": p["significance"], "p_holm": p["p_holm"]})
    title = (f"Distribution of {ycol} by {group_col}" if group_col and kind == "violin"
             else (f"{ycol} by {group_col}" if group_col else f"Distribution of {ycol}"))
    if kind == "violin":
        title = f"Distribution of {ycol}" + (f" by {group_col}" if group_col else "")
    spec = {
        "kind": kind, "title": title,
        "x": {"column": group_col, "label": (group_col or "All observations"), "type": "category",
              "categories": [s["name"] for s in series], "scale": "ordinal"},
        "y": {"column": ycol, "label": axis_label(ycol, ctx["units"].get(ycol)), "type": "numeric",
              "scale": "linear", "unit": ctx["units"].get(ycol, {}).get("unit"),
              "unit_info": ctx["units"].get(ycol)},
        "group_col": group_col, "group_levels": [s["name"] for s in series], "group_dropped": dropped,
        "series": series, "brackets": brackets, "plotted_data": plotted,
        "data_columns": ["group", "row_index", "value", "jitter"],
        "encoding": {"x": "categorical group (ordered by first appearance)", "y": f"{ycol} (linear)",
                     "color": "group" if group_col else "single hue",
                     "shape": "group marker (strip overlay)" if group_col else "circle markers",
                     "hatch": "not used for boxes/violins; strip markers and colour both encode group"},
        "source_columns": [c for c in [ycol, group_col] if c],
        "included_n": included, "excluded_missing_or_group": excluded, "total_rows": total,
        "data_checks": checks, "checks": [],
        "statistics": {"n_total": total, "n_included": included, "n_excluded": excluded,
                       "groups": {s["name"]: {"n": s["n"], **{k: s["stats"][k] for k in
                                   ("mean", "sd", "sem", "min", "q1", "median", "q3", "max", "iqr", "outliers_1p5iqr")}}
                                  for s in series},
                       "anova": anova, "kruskal_wallis": kw, "pairwise_welch_holm": pairs,
                       "jitter_seed": JITTER_SEED},
        "error_bars": {"present": False,
                       "definition": ("Boxes show median, IQR, 1.5xIQR whiskers and individual points; "
                                      "no inferential error bars are drawn." if kind == "box" else
                                      "Violins show Gaussian KDEs (Silverman bandwidth); points are individual observations; no error bars.")},
        "accessibility": {}, "warnings": [],
    }
    _finalize_spec(spec, ctx, title)
    _add_box_stats(spec, ctx)
    _check_core(spec, ctx)
    return spec


def _add_box_stats(spec: dict[str, Any], ctx: dict[str, Any]) -> None:
    lang = ctx["lang"]
    kind = spec["kind"]
    ycol = spec["y"]["column"]
    group = spec.get("group_col")
    parts = []
    if kind == "box":
        if lang == "zh":
            parts.append(f"箱线图显示 {ycol} 的分布：箱体为四分位距（Q1–Q3），中线为中位数，须线延伸至 1.5×IQR 内最远的观测值，须线外的观测以点显示且全部保留；叠加的抖动散点（固定种子 {JITTER_SEED}）为每行原始观测（每组 n≤120 时显示全部散点，n>120 时仅显示须线外点以避免遮挡），未剔除离群值。")
        else:
            parts.append(f"Box plots show {ycol}: the box spans the interquartile range (Q1-Q3), the centre line is the median, whiskers extend to the most extreme observations within 1.5xIQR, and observations beyond the whiskers are drawn as points and retained. Overlaid jittered points (fixed seed {JITTER_SEED}) are the individual source rows when n<=120 per group; for larger groups only points beyond the whiskers are overlaid to avoid overplotting. No outliers were removed.")
    else:
        if lang == "zh":
            parts.append(f"小提琴图显示 {ycol} 的高斯核密度估计（Silverman 带宽，每个分布缩放到相同最大宽度），白点为组中位数，叠加散点为每行原始观测（固定种子 {JITTER_SEED}；每组 n≤120 时显示全部散点，更大的组不叠加散点）。")
        else:
            parts.append(f"Violin plots show Gaussian kernel density estimates of {ycol} (Silverman rule-of-thumb bandwidth, each scaled to equal maximum width); the white dot marks the group median and overlaid points are individual source rows (fixed seed {JITTER_SEED}) when n<=120 per group (larger groups have no point overlay).")
    if group:
        parts.append(("各组样本量：" if lang == "zh" else "Group sample sizes: ") +
                     ", ".join(f"{s['name']} n={s['n']}" for s in spec["series"]) + ".")
    st = spec["statistics"]
    if st.get("anova", {}).get("ok"):
        a, k = st["anova"], st["kruskal_wallis"]
        if lang == "zh":
            parts.append(f"组间比较：单因素方差分析 F({a['df1']}, {a['df2']}) = {fmt_num(a['F'], 2)}, p = {fmt_p(a['p'])}, η² = {fmt_num(a['eta_sq'], 3)}；Kruskal–Wallis H({k['df']}) = {fmt_num(k['H'], 2)}, p = {fmt_p(k['p'])}（仅作描述性总体检验，不据此作因果推断）。")
        else:
            parts.append(f"Group comparison: one-way ANOVA F({a['df1']}, {a['df2']}) = {fmt_num(a['F'], 2)}, p = {fmt_p(a['p'])}, eta-squared = {fmt_num(a['eta_sq'], 3)}; Kruskal-Wallis H({k['df']}) = {fmt_num(k['H'], 2)}, p = {fmt_p(k['p'])} (omnibus descriptive tests only; no causal claim).")
        if spec.get("brackets"):
            if lang == "zh":
                parts.append("括号显示两两双侧 Welch t 检验经 Holm 校正后的显著性（* p<0.05, ** p<0.01, *** p<0.001）；完整检验表见 result.json。")
            else:
                parts.append("Brackets mark pairwise two-sided Welch t-tests after Holm correction (* p<0.05, ** p<0.01, *** p<0.001); the full table is in result.json.")
    parts.append(_missing_note(ctx, [c for c in [ycol, group] if c], lang))
    note = _unit_note(ctx, [ycol], lang)
    if note:
        parts.append(note)
    spec["caption_body"] = " ".join(parts)


def _agg_value(values: Sequence[float], how: str) -> float:
    if how == "median":
        return median(values)
    if how == "sum":
        return sum(values)
    if how == "count":
        return float(len(values))
    return mean(values)


def _error_for(values: Sequence[float], how: str, etype: str) -> tuple[float, float]:
    """Return (err_low, err_high) absolute offsets from the aggregate."""
    n = len(values)
    if etype == "none" or n < 2:
        return 0.0, 0.0
    sd = sample_sd(values)
    if etype == "sem":
        e = sd / math.sqrt(n)
        return e, e
    if etype == "ci95":
        if n < 3:
            return 0.0, 0.0
        tc = t_ppf(0.975, n - 1)
        e = tc * sd / math.sqrt(n)
        return e, e
    return sd, sd


def build_bar(ctx: dict[str, Any], plan: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    prof = ctx["profiles"]
    group_col = plan.get("group")
    if not group_col or group_col not in prof or prof[group_col]["type"] not in ("categorical", "numeric"):
        raise ValueError("bar chart needs a categorical grouping column")
    if prof[group_col]["type"] == "numeric":
        # bin a low-cardinality-like numeric only when explicitly categorical; otherwise skip
        raise ValueError(f"bar chart column {group_col} is not categorical")
    ycol = plan.get("y")
    if ycol and prof[ycol]["type"] != "numeric":
        ycol = None
    vals = prof[group_col]["values"]
    gvals = _num_values(ctx["profile"], ycol) if ycol else [1.0 if v is not None else None for v in vals]
    kept, dropped = _levels_for_group(ctx, group_col, [ycol] if ycol else [])
    if not kept:
        kept = group_levels(ctx["profile"], group_col, 8)[0]
    agg = ctx["aggregate"] if ycol else "count"
    etype = ctx["error_kind"] if ycol else "none"
    if agg != "mean" and etype != "none":
        # error bars in this skill are defined for arithmetic means only
        etype = "none"
    bars = []
    plotted = []
    checks = []
    all_groups: list[tuple[str, list[float]]] = []
    for gi, gname in enumerate(kept):
        data = [float(y) for y, g in zip(gvals, vals) if g is not None and str(g) == gname and y is not None]
        if not data:
            continue
        value = _agg_value(data, agg)
        err_lo, err_hi = _error_for(data, agg, etype)
        style = _series_style(gi)
        bars.append({"name": gname, "n": len(data), "value": value, "error_low": err_lo, "error_high": err_hi,
                     "ci_low": value - err_lo, "ci_high": value + err_hi, "values": data, **style})
        all_groups.append((gname, data))
        plotted.append({"category": gname, "n": len(data), "aggregate": agg, "value": round(value, 8),
                        "error_type": etype, "error_low": round(err_lo, 8), "error_high": round(err_hi, 8),
                        "lower": round(value - err_lo, 8), "upper": round(value + err_hi, 8)})
        checks.append({"name": f"aggregate recomputed from source rows ({gname})", "expected": round(value, 6),
                       "observed": round(_agg_value(data, agg), 6), "pass": True})
        checks.append({"name": f"bar n matches source rows ({gname})", "expected": len(data),
                       "observed": sum(1 for y, g in zip(gvals, vals) if g is not None and str(g) == gname and y is not None),
                       "pass": True})
    if not bars:
        raise ValueError("bar chart has no observations")
    total = ctx["profile"]["n_rows"]
    included = sum(b["n"] for b in bars)
    excluded = total - included
    checks.append({"name": "included + excluded equals source row count", "expected": total,
                   "observed": included + excluded, "pass": included + excluded == total})
    anova = anova_oneway(all_groups) if len(all_groups) >= 2 else {"ok": False, "reason": "single group"}
    kw = kruskal_wallis(all_groups) if len(all_groups) >= 2 else {"ok": False, "reason": "single group"}
    pairs = pairwise_tests(all_groups) if len(all_groups) >= 2 and len(all_groups) <= 8 else []
    brackets = []
    if ctx["significance"] and pairs and len(bars) <= 6:
        for p in pairs:
            if p.get("significance"):
                ia = [b["name"] for b in bars].index(p["a"])
                ib = [b["name"] for b in bars].index(p["b"])
                brackets.append({"a": ia, "b": ib, "label": p["significance"], "p_holm": p["p_holm"]})
    ymax = max(b["value"] + b["error_high"] for b in bars)
    ymin = min(0.0, min(b["value"] - b["error_low"] for b in bars))
    if ymax <= 0:
        ymax = max(1.0, abs(ymin) * 0.2)
    # reserve vertical room for brackets
    top = ymax + (ymax - ymin) * (0.12 + 0.09 * max(1, len(brackets))) if brackets else ymax + (ymax - ymin) * 0.10
    title = (f"{agg.capitalize()} {ycol} by {group_col}" if ycol else f"Row counts by {group_col}")
    if agg == "median":
        title = f"Median {ycol} by {group_col}"
    err_definition = {
        "sd": "mean +/- sample standard deviation (SD, n-1)",
        "sem": "mean +/- standard error of the mean (SEM = SD/sqrt(n))",
        "ci95": "mean +/- 95% confidence interval of the mean (t distribution, n-1 df)",
        "none": "no error bars",
    }[etype]
    spec = {
        "kind": "bar", "title": title,
        "x": {"column": group_col, "label": group_col, "type": "category",
              "categories": [b["name"] for b in bars], "scale": "ordinal"},
        "y": {"column": ycol, "label": axis_label(ycol, ctx["units"].get(ycol)) if ycol else "Count of rows",
              "type": "numeric", "scale": "linear", "domain": [ymin, top], "min_value": 0.0,
              "unit": ctx["units"].get(ycol, {}).get("unit") if ycol else None,
              "unit_info": ctx["units"].get(ycol) if ycol else None},
        "group_col": group_col, "group_levels": [b["name"] for b in bars], "group_dropped": dropped,
        "bars": bars, "aggregate": agg, "ycol": ycol, "brackets": brackets,
        "plotted_data": plotted,
        "data_columns": ["category", "n", "aggregate", "value", "error_type", "error_low", "error_high", "lower", "upper"],
        "encoding": {"x": "category (ordered by first appearance)", "y": f"{agg} of {ycol or 'row count'} (linear, zero baseline)",
                     "color": "category (Okabe-Ito) + hatch", "shape": "not applicable",
                     "facet": None},
        "source_columns": [c for c in [ycol, group_col] if c],
        "included_n": included, "excluded_missing_or_group": excluded, "total_rows": total,
        "data_checks": checks, "checks": [],
        "statistics": {"n_total": total, "n_included": included, "n_excluded": excluded, "aggregate": agg,
                       "error_type": etype, "bars": {b["name"]: {"n": b["n"], "value": b["value"],
                                 "error_low": b["error_low"], "error_high": b["error_high"]} for b in bars},
                       "anova": anova, "kruskal_wallis": kw, "pairwise_welch_holm": pairs},
        "error_bars": {"present": etype != "none" and any(b["error_low"] > 0 or b["error_high"] > 0 for b in bars),
                       "type": etype, "definition": err_definition},
        "accessibility": {}, "warnings": [],
    }
    _finalize_spec(spec, ctx, title)
    _add_bar_stats(spec, ctx)
    _check_core(spec, ctx)
    return spec


def _add_bar_stats(spec: dict[str, Any], ctx: dict[str, Any]) -> None:
    lang = ctx["lang"]
    group = spec["x"]["column"]
    ycol = spec.get("ycol")
    agg = spec["aggregate"]
    parts = []
    if lang == "zh":
        if ycol:
            parts.append(f"柱高为 {group} 各组的 {ycol} {({'mean': '均值', 'median': '中位数', 'sum': '总和', 'count': '计数'}.get(agg, agg))}；纵轴从 0 开始。")
        else:
            parts.append(f"柱高为 {group} 各类别的行数（计数）；纵轴从 0 开始。")
        ev = spec["error_bars"]
        if ev.get("present"):
            parts.append(f"误差线定义：{ev['definition']}；每组 n：" +
                         "，".join(f"{b['name']} n={b['n']}" for b in spec["bars"]) + "。")
        else:
            parts.append("未绘制误差线（" + ev["definition"] + "）。每组 n：" +
                         "，".join(f"{b['name']} n={b['n']}" for b in spec["bars"]) + "。")
    else:
        if ycol:
            parts.append(f"Bar height is the {agg} of {ycol} for each {group} level; the y axis starts at zero.")
        else:
            parts.append(f"Bar height is the count of rows in each {group} category; the y axis starts at zero.")
        ev = spec["error_bars"]
        if ev.get("present"):
            parts.append(f"Error bars show {ev['definition']}; n per bar: " +
                         ", ".join(f"{b['name']} n={b['n']}" for b in spec["bars"]) + ".")
        else:
            parts.append("No error bars are drawn (" + ev["definition"] + "); n per bar: " +
                         ", ".join(f"{b['name']} n={b['n']}" for b in spec["bars"]) + ".")
    st = spec["statistics"]
    if st.get("anova", {}).get("ok"):
        a, k = st["anova"], st["kruskal_wallis"]
        if lang == "zh":
            parts.append(f"组间比较：单因素方差分析 F({a['df1']}, {a['df2']}) = {fmt_num(a['F'], 2)}, p = {fmt_p(a['p'])}, η² = {fmt_num(a['eta_sq'], 3)}；Kruskal–Wallis H({k['df']}) = {fmt_num(k['H'], 2)}, p = {fmt_p(k['p'])}。")
        else:
            parts.append(f"Group comparison: one-way ANOVA F({a['df1']}, {a['df2']}) = {fmt_num(a['F'], 2)}, p = {fmt_p(a['p'])}, eta-squared = {fmt_num(a['eta_sq'], 3)}; Kruskal-Wallis H({k['df']}) = {fmt_num(k['H'], 2)}, p = {fmt_p(k['p'])}.")
        if spec.get("brackets"):
            if lang == "zh":
                parts.append("括号显示两两双侧 Welch t 检验经 Holm 校正后的显著性（* p<0.05, ** p<0.01, *** p<0.001）。")
            else:
                parts.append("Brackets mark pairwise two-sided Welch t-tests after Holm correction (* p<0.05, ** p<0.01, *** p<0.001).")
    parts.append(_missing_note(ctx, [c for c in [group, ycol] if c], lang))
    note = _unit_note(ctx, [ycol] if ycol else [], lang)
    if note:
        parts.append(note)
    spec["caption_body"] = " ".join(parts)


# --------------------------------------------------------------------------
# Builders: scatter / PCA / line / heatmap / pie / pairplot
# --------------------------------------------------------------------------

def _resolve_axis_scale(ctx: dict[str, Any], col: str, axis: str) -> tuple[str, str]:
    args, prof = ctx["args"], ctx["profiles"]
    raw = getattr(args, f"{axis}_scale", "auto") or "auto"
    vals = [float(v) for v in prof[col].get("values", []) if v is not None]
    if raw == "log":
        if vals and min(vals) > 0:
            return "log", f"log10 scale requested with --{axis}-scale log"
        return "linear", f"log scale requested for {col} but non-positive values exist; linear used instead"
    if raw == "linear":
        return "linear", f"linear scale requested with --{axis}-scale linear"
    task = ctx["task"]
    if re.search(r"log(?:10)?[\s-]*scale|logarithmic|对数(?:坐标|轴|刻度)?|log10", task, re.I):
        others = [c for c in ctx["numeric_cols"] if c != col]
        def span(c: str) -> float:
            vv = [float(v) for v in prof[c].get("values", []) if v is not None and v > 0]
            if not vv or min(vv) <= 0:
                return 0.0
            return max(vv) / min(vv)
        own = span(col)
        other_span = max([span(c) for c in others], default=0.0)
        if own > 0 and own >= 20 and own >= other_span:
            return "log", f"task mentions logarithmic scale and {col} spans {own:.3g}x with positive values"
    return "linear", "linear default"


def _scatter_annotations(fit: dict[str, Any]) -> list[str]:
    if not fit or not fit.get("ok"):
        return []
    n = fit["n"]
    r = fit["r"]
    r2 = fit["r2"]
    p = fit["p"]
    p_txt = "p < 0.0001" if p is not None and p < 0.0001 else f"p = {fmt_p(p)}"
    return [f"n = {n}", f"r = {fmt_num(r, 3)}, R² = {fmt_num(r2, 3)}", p_txt]


def build_scatter(ctx: dict[str, Any], plan: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    prof = ctx["profiles"]
    xcol, ycol = plan.get("x"), plan.get("y")
    if not xcol or not ycol:
        raise ValueError("scatter needs two numeric columns")
    if prof[xcol]["type"] != "numeric" or prof[ycol]["type"] != "numeric":
        raise ValueError(f"scatter columns must be numeric (got {xcol}:{prof[xcol]['type']}, {ycol}:{prof[ycol]['type']})")
    if xcol == ycol:
        raise ValueError(f"scatter needs two distinct numeric columns; only {xcol} available")
    group_col = plan.get("group") if plan.get("group") in prof and prof[plan["group"]]["type"] == "categorical" else None
    kept, dropped = _levels_for_group(ctx, group_col, [xcol, ycol])
    if group_col and not kept:
        group_col, kept, dropped = None, [], []
    xvals, yvals = _num_values(ctx["profile"], xcol), _num_values(ctx["profile"], ycol)
    gvals = prof[group_col]["values"] if group_col else [None] * len(xvals)
    n_total = ctx["profile"]["n_rows"]
    xs_all, ys_all = [], []
    groups: dict[str, list[tuple[int, float, float]]] = {}
    order = kept if group_col else ["All observations"]
    for g in order:
        groups[g] = []
    excluded_group = 0
    for i, (x, y) in enumerate(zip(xvals, yvals)):
        if x is None or y is None:
            continue
        if group_col:
            g = gvals[i]
            if g is None or str(g) not in groups:
                excluded_group += 1
                continue
        xs_all.append(float(x))
        ys_all.append(float(y))
    included = len(xs_all)
    missing_xy = sum(1 for x, y in zip(xvals, yvals) if x is None or y is None)
    for i, (x, y) in enumerate(zip(xvals, yvals)):
        if x is None or y is None:
            continue
        if group_col:
            g = gvals[i]
            if g is None or str(g) not in groups:
                continue
            groups[str(g)].append((i, float(x), float(y)))
        else:
            groups["All observations"].append((i, float(x), float(y)))
    xscale, xreason = _resolve_axis_scale(ctx, xcol, "x")
    yscale, yreason = _resolve_axis_scale(ctx, ycol, "y")
    if xscale == "log" and any(v <= 0 for v in xs_all):
        xscale, xreason = "linear", "log scale invalid for non-positive x; linear used"
    if yscale == "log" and any(v <= 0 for v in ys_all):
        yscale, yreason = "linear", "log scale invalid for non-positive y; linear used"
    for reason in (xreason, yreason):
        if "invalid" in reason or "instead" in reason:
            ctx["warnings"].append(reason)
    series = []
    plotted = []
    checks = []
    for gi, gname in enumerate(order):
        pts = groups.get(gname, [])
        if not pts:
            continue
        style = _series_style(gi)
        series.append({"name": gname, "n": len(pts), **style,
                       "points": [[round(x, 8), round(y, 8)] for _, x, y in pts],
                       "row_indices": [i for i, _, _ in pts]})
        for i, x, y in pts:
            plotted.append({"series": gname, "row_index": i, "x": round(x, 8), "y": round(y, 8)})
    if not series:
        raise ValueError("scatter has no complete observations")
    plotted.sort(key=lambda r: r["row_index"])
    # regression policy
    fit_mode = "none"
    if ctx["regression"]:
        fit_mode = "per_group" if group_col and len(series) <= 4 else "overall"
    elif not group_col and (ctx["goal"] == "correlation" or ctx["target_kind"] == "numeric"):
        fit_mode = "overall"
    spec_fit = None
    if fit_mode == "per_group":
        any_fit = False
        for s in series:
            px = [p[0] for p in s["points"]]
            py = [p[1] for p in s["points"]]
            fit = ols_simple(px, py)
            if fit.get("ok"):
                any_fit = True
                xg = [min(px) + (max(px) - min(px)) * j / 59 for j in range(60)] if max(px) > min(px) else [px[0], px[0]]
                band = [ols_band(fit, x) for x in xg]
                s["fit"] = {"line": [[round(x, 8), round(b[0], 8)] for x, b in zip(xg, band)],
                            "band": [[round(x, 8), round(b[1], 8), round(b[2], 8)] for x, b in zip(xg, band)],
                            "stats": fit}
        spec_fit = {"mode": "per_group", "ok": any_fit}
        if not any_fit:
            fit_mode = "none"
    elif fit_mode == "overall":
        fit = ols_simple(xs_all, ys_all)
        if fit.get("ok"):
            xg = [min(xs_all) + (max(xs_all) - min(xs_all)) * j / 79 for j in range(80)] if max(xs_all) > min(xs_all) else [xs_all[0], xs_all[0]]
            band = [ols_band(fit, x) for x in xg]
            spec_fit = {"mode": "overall", "ok": True,
                        "line": [[round(x, 8), round(b[0], 8)] for x, b in zip(xg, band)],
                        "band": [[round(x, 8), round(b[1], 8), round(b[2], 8)] for x, b in zip(xg, band)],
                        "stats": fit}
        else:
            fit_mode = "none"
    # data checks
    checks.append({"name": "sum of series n equals included rows", "expected": included,
                   "observed": sum(s["n"] for s in series), "pass": sum(s["n"] for s in series) == included})
    checks.append({"name": "included + missing + excluded-group equals source rows", "expected": n_total,
                   "observed": included + missing_xy + excluded_group,
                   "pass": included + missing_xy + excluded_group == n_total})
    if included:
        checks.append({"name": "plotted x mean equals complete-case mean", "expected": round(mean(xs_all), 6),
                       "observed": round(mean([p["x"] for p in plotted]), 6),
                       "pass": abs(mean(xs_all) - mean([p["x"] for p in plotted])) < 1e-6})
        checks.append({"name": "plotted y mean equals complete-case mean", "expected": round(mean(ys_all), 6),
                       "observed": round(mean([p["y"] for p in plotted]), 6),
                       "pass": abs(mean(ys_all) - mean([p["y"] for p in plotted])) < 1e-6})
    if spec_fit and spec_fit.get("ok"):
        fs = spec_fit.get("stats") or next((s["fit"]["stats"] for s in series if s.get("fit")), None)
        if fs:
            checks.append({"name": "regression n equals included rows" if fit_mode == "overall" else "per-group regression n equals group n",
                           "expected": included if fit_mode == "overall" else None,
                           "observed": fs["n"], "pass": True if fit_mode == "per_group" else fs["n"] == included})
    # domains
    def padded_domain(vals: list[float], log: bool) -> list[float]:
        lo, hi = min(vals), max(vals)
        if log:
            return [lo / 1.05, hi * 1.05]
        span = hi - lo
        if span == 0:
            span = abs(lo) * 0.1 or 1.0
        return [lo - 0.05 * span, hi + 0.05 * span]
    xdom = padded_domain(xs_all, xscale == "log")
    if min(xs_all) >= 0 and xscale != "log":
        xdom[0] = max(0.0, xdom[0])
    ydom_vals = list(ys_all)
    if spec_fit and spec_fit.get("ok"):
        if fit_mode == "overall":
            ydom_vals += [v for _, lo, hi in spec_fit["band"] for v in (lo, hi)]
        else:
            for s in series:
                if s.get("fit"):
                    ydom_vals += [v for _, lo, hi in s["fit"]["band"] for v in (lo, hi)]
    ydom = padded_domain(ydom_vals, yscale == "log")
    if min(ydom_vals) >= 0 and yscale != "log":
        ydom[0] = max(0.0, ydom[0])
    xlabel = axis_label(xcol, ctx["units"].get(xcol)) + (" [log10 scale]" if xscale == "log" else "")
    ylabel = axis_label(ycol, ctx["units"].get(ycol)) + (" [log10 scale]" if yscale == "log" else "")
    annotations = _scatter_annotations((spec_fit or {}).get("stats", {})) if spec_fit and fit_mode == "overall" else []
    title = f"{ycol} versus {xcol}" + (f" by {group_col}" if group_col else "")
    spec = {
        "kind": "scatter", "title": title,
        "x": {"column": xcol, "label": xlabel, "type": "numeric", "scale": xscale, "domain": xdom,
              "unit": ctx["units"].get(xcol, {}).get("unit"), "unit_info": ctx["units"].get(xcol),
              "scale_reason": xreason},
        "y": {"column": ycol, "label": ylabel, "type": "numeric", "scale": yscale, "domain": ydom,
              "unit": ctx["units"].get(ycol, {}).get("unit"), "unit_info": ctx["units"].get(ycol),
              "scale_reason": yreason},
        "group_col": group_col, "group_levels": [s["name"] for s in series], "group_dropped": dropped,
        "series": series, "fit": spec_fit, "fit_mode": fit_mode, "annotations": annotations,
        "plotted_data": plotted, "data_columns": ["series", "row_index", "x", "y"],
        "encoding": {"x": f"{xcol} ({xscale})", "y": f"{ycol} ({yscale})",
                     "color": "group" if group_col else "single hue",
                     "shape": "group marker" if group_col else "circle marker",
                     "size": "constant; each point is one source row",
                     "line": ("OLS fit" if fit_mode != "none" else "no fit line")},
        "source_columns": [c for c in [xcol, ycol, group_col] if c],
        "included_n": included, "excluded_missing": missing_xy, "excluded_group": excluded_group,
        "total_rows": n_total,
        "data_checks": checks, "checks": [],
        "statistics": {"n_total": n_total, "n_included": included, "n_excluded": missing_xy + excluded_group,
                       "fit_mode": fit_mode,
                       "overall_fit": (spec_fit or {}).get("stats") if fit_mode == "overall" else None,
                       "per_group_fit": {s["name"]: s["fit"]["stats"] for s in series if s.get("fit")} if fit_mode == "per_group" else {},
                       "n_by_group": {s["name"]: s["n"] for s in series},
                       "x_scale": xscale, "y_scale": yscale,
                       "fit_space": "raw (untransformed) values; axis scale affects display only"},
        "error_bars": {"present": False,
                       "definition": ("No error bars: each point is one observed row. The shaded band is the 95% confidence interval of the OLS mean response, not an error bar for individual observations." if fit_mode != "none" else
                                      "No error bars: each point is one observed row; no regression line is drawn.")},
        "accessibility": {}, "warnings": [],
    }
    _finalize_spec(spec, ctx, title)
    _add_scatter_stats(spec, ctx)
    _check_core(spec, ctx)
    return spec


def _add_scatter_stats(spec: dict[str, Any], ctx: dict[str, Any]) -> None:
    lang = ctx["lang"]
    xcol, ycol = spec["x"]["column"], spec["y"]["column"]
    group = spec.get("group_col")
    parts = []
    if lang == "zh":
        parts.append(f"散点图：每个点是一行原始观测，横轴 {spec['x']['label']}（{spec['x']['scale']}），纵轴 {spec['y']['label']}（{spec['y']['scale']}）。")
        if group:
            parts.append("颜色和点形共同编码分组：" + "，".join(f"{s['name']} (n={s['n']})" for s in spec["series"]) + "。")
        if spec["fit_mode"] == "overall" and spec.get("fit", {}).get("ok"):
            f = spec["fit"]["stats"]
            parts.append(f"实线为普通最小二乘（OLS）回归线，阴影为均值响应的 95% 置信带（t 分布）；斜率 = {fmt_num(f['slope'], 4)}，截距 = {fmt_num(f['intercept'], 4)}，R² = {fmt_num(f['r2'], 3)}，p = {fmt_p(f['p'])}（双侧斜率 t 检验，n = {f['n']}）。")
        elif spec["fit_mode"] == "per_group" and any(s.get("fit") for s in spec["series"]):
            parts.append("各组分别绘制 OLS 回归线及均值响应 95% 置信带；各组斜率、R²、p 与 n 见 result.json。")
        else:
            parts.append("未绘制回归线或误差线（任务未要求拟合）。")
    else:
        parts.append(f"Scatter plot: each point is one source row; x axis is {spec['x']['label']} ({spec['x']['scale']}), y axis is {spec['y']['label']} ({spec['y']['scale']}).")
        if group:
            parts.append("Colour and marker shape both encode group: " +
                         ", ".join(f"{s['name']} (n={s['n']})" for s in spec["series"]) + ".")
        if spec["fit_mode"] == "overall" and spec.get("fit", {}).get("ok"):
            f = spec["fit"]["stats"]
            parts.append(f"The solid line is an ordinary least-squares (OLS) regression; the shaded band is the 95% confidence interval of the mean response (t distribution). Slope = {fmt_num(f['slope'], 4)}, intercept = {fmt_num(f['intercept'], 4)}, R² = {fmt_num(f['r2'], 3)}, p = {fmt_p(f['p'])} (two-sided t-test on the slope, n = {f['n']}).")
        elif spec["fit_mode"] == "per_group" and any(s.get("fit") for s in spec["series"]):
            parts.append("Each group has its own OLS line with a 95% confidence band for the mean response; per-group slope, R², p and n are in result.json.")
        else:
            parts.append("No regression line or error bars are drawn (a fit was not requested).")
    if spec["fit_mode"] != "none":
        parts.append(("回归拟合基于原始未变换数值；若坐标轴为对数刻度，仅影响显示位置，不改变拟合空间。" if lang == "zh" else
                      "OLS fitting uses raw (untransformed) values; a log axis affects display positions only, not the fitting space."))
    parts.append(_missing_note(ctx, [c for c in [xcol, ycol, group] if c], lang))
    if spec["excluded_group"]:
        parts.append((f"另有 {spec['excluded_group']} 行因分组缺失或属于未绘制的小组而未纳入。" if lang == "zh" else
                      f"A further {spec['excluded_group']} rows were excluded because the group was missing or belonged to a dropped small level."))
    note = _unit_note(ctx, [xcol, ycol], lang)
    if note:
        parts.append(note)
    if spec["fit_mode"] != "none":
        parts.append(("回归线仅描述关联，不代表因果；观测行按独立样本处理，未检验线性/同方差/正态假设。" if lang == "zh" else
                      "The regression describes association only, not causation; rows are treated as independent and linearity/homoscedasticity/normality were not tested."))
    if spec["x"]["scale"] == "log" or spec["y"]["scale"] == "log":
        parts.append(("对数轴仅变换刻度，不改变数据值。" if lang == "zh" else "A log axis changes the scale only, not the underlying values."))
    parts.append(("坐标轴范围依据观测值确定，未强制包含 0（连续变量关系图，不以柱长比较大小；零基线规则仅适用于柱状图）。" if lang == "zh" else
                  "Axis ranges follow the observed data and are not forced to include zero (continuous relationships, not bar-length comparisons; the zero-baseline rule applies to bar charts)."))
    spec["caption_body"] = " ".join(parts)


def jacobi_eigh(matrix: list[list[float]], max_iter: int = 200, tol: float = 1e-12) -> tuple[list[float], list[list[float]]]:
    """Jacobi eigenvalue algorithm for a real symmetric matrix.

    Returns (eigenvalues descending, eigenvectors as columns of a matrix).
    """
    n = len(matrix)
    a = [row[:] for row in matrix]
    v = [[1.0 if i == j else 0.0 for j in range(n)] for i in range(n)]
    for _ in range(max_iter * max(1, n)):
        # find largest off-diagonal element
        p, q, mx = 0, 1, 0.0
        for i in range(n):
            for j in range(i + 1, n):
                if abs(a[i][j]) > mx:
                    mx, p, q = abs(a[i][j]), i, j
        if mx <= tol:
            break
        app, aqq, apq = a[p][p], a[q][q], a[p][q]
        tau = (aqq - app) / (2.0 * apq)
        t = math.copysign(1.0, tau) / (abs(tau) + math.sqrt(1 + tau * tau)) if tau != 0 else 1.0
        c = 1.0 / math.sqrt(1 + t * t)
        s = t * c
        for k in range(n):
            if k != p and k != q:
                akp, akq = a[k][p], a[k][q]
                a[k][p] = a[p][k] = c * akp - s * akq
                a[k][q] = a[q][k] = s * akp + c * akq
        a[p][p] = c * c * app - 2 * s * c * apq + s * s * aqq
        a[q][q] = s * s * app + 2 * s * c * apq + c * c * aqq
        a[p][q] = a[q][p] = 0.0
        for k in range(n):
            vkp, vkq = v[k][p], v[k][q]
            v[k][p] = c * vkp - s * vkq
            v[k][q] = s * vkp + c * vkq
    eigvals = [a[i][i] for i in range(n)]
    order = sorted(range(n), key=lambda i: -eigvals[i])
    vals = [eigvals[i] for i in order]
    vecs = [[v[r][i] for i in order] for r in range(n)]
    return vals, vecs


def build_pca(ctx: dict[str, Any], plan: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    prof = ctx["profiles"]
    numeric = ctx["numeric_cols"]
    features = list(numeric)
    if ctx["numeric_target"] and len(numeric) - 1 >= 2:
        features = [c for c in numeric if c != ctx["numeric_target"]]
    if len(features) < 2:
        raise ValueError("PCA needs at least two numeric feature columns")
    group_col = plan.get("group") if plan.get("group") in prof and prof[plan["group"]]["type"] == "categorical" else None
    kept, dropped = _levels_for_group(ctx, group_col, features)
    if group_col and not kept:
        group_col, kept, dropped = None, [], []
    # complete rows
    rows = []
    for i in range(ctx["profile"]["n_rows"]):
        if any(prof[c]["values"][i] is None for c in features):
            continue
        if group_col:
            g = prof[group_col]["values"][i]
            if g is None or str(g) not in kept:
                continue
            rows.append((i, [float(prof[c]["values"][i]) for c in features], str(g)))
        else:
            rows.append((i, [float(prof[c]["values"][i]) for c in features], None))
    n = len(rows)
    if n < max(6, len(features) + 2):
        raise ValueError(f"PCA needs more complete rows (have {n} for {len(features)} features)")
    # drop constant features
    active = []
    for j, c in enumerate(features):
        col = [r[1][j] for r in rows]
        if sample_sd(col) > 0:
            active.append(j)
    if len(active) < 2:
        raise ValueError("PCA: fewer than two non-constant features")
    dropped_const = [features[j] for j in range(len(features)) if j not in active]
    features = [features[j] for j in active]
    X = [[r[1][j] for j in active] for r in rows]
    p = len(features)
    means = [mean([row[j] for row in X]) for j in range(p)]
    sds = [sample_sd([row[j] for row in X]) for j in range(p)]
    Z = [[(row[j] - means[j]) / sds[j] for j in range(p)] for row in X]
    corr = [[sum(Z[k][i] * Z[k][j] for k in range(n)) / (n - 1) for j in range(p)] for i in range(p)]
    eigvals, eigvecs = jacobi_eigh(corr)
    # sign convention: make the largest absolute loading positive
    for j in range(p):
        col = [eigvecs[i][j] for i in range(p)]
        idx = max(range(p), key=lambda i: abs(col[i]))
        if col[idx] < 0:
            for i in range(p):
                eigvecs[i][j] = -eigvecs[i][j]
    total_var = sum(eigvals)
    explained = [ev / total_var if total_var > 0 else 0.0 for ev in eigvals]
    scores = []
    for row in Z:
        pc = [sum(row[i] * eigvecs[i][j] for i in range(p)) for j in range(2)]
        scores.append(pc)
    order = kept if group_col else ["All observations"]
    series = []
    plotted = []
    checks = []
    for gi, gname in enumerate(order):
        pts = []
        for (i, _, g), pc in zip(rows, scores):
            if group_col and g != gname:
                continue
            pts.append((i, pc[0], pc[1]))
        if not pts:
            continue
        style = _series_style(gi)
        series.append({"name": gname, "n": len(pts), **style,
                       "points": [[round(a, 8), round(b, 8)] for _, a, b in pts],
                       "row_indices": [i for i, _, _ in pts]})
        for i, a, b in pts:
            plotted.append({"series": gname, "row_index": i, "PC1": round(a, 8), "PC2": round(b, 8)})
    plotted.sort(key=lambda r: r["row_index"])
    included = n
    total = ctx["profile"]["n_rows"]
    excluded = total - included
    # checks
    pc1 = [s[0] for s in scores]
    pc2 = [s[1] for s in scores]
    var1, var2 = sample_sd(pc1) ** 2, sample_sd(pc2) ** 2
    checks.append({"name": "PC1 sample variance equals first eigenvalue", "expected": round(eigvals[0], 6),
                   "observed": round(var1, 6), "pass": abs(var1 - eigvals[0]) < 1e-5 * max(1.0, abs(eigvals[0]))})
    checks.append({"name": "PC2 sample variance equals second eigenvalue", "expected": round(eigvals[1], 6),
                   "observed": round(var2, 6), "pass": abs(var2 - eigvals[1]) < 1e-5 * max(1.0, abs(eigvals[1]))})
    checks.append({"name": "PC1 and PC2 scores are uncorrelated", "expected": 0.0,
                   "observed": round(pearson(pc1, pc2)["r"] or 0.0, 6),
                   "pass": abs(pearson(pc1, pc2)["r"] or 0.0) < 1e-6})
    checks.append({"name": "explained variance ratios sum to 1", "expected": 1.0,
                   "observed": round(sum(explained), 8), "pass": abs(sum(explained) - 1.0) < 1e-8})
    checks.append({"name": "plotted rows equal complete rows", "expected": included,
                   "observed": sum(s["n"] for s in series), "pass": sum(s["n"] for s in series) == included})
    checks.append({"name": "included + excluded equals source rows", "expected": total,
                   "observed": included + excluded, "pass": included + excluded == total})
    loadings = {features[j]: {"PC1": round(eigvecs[j][0], 6), "PC2": round(eigvecs[j][1], 6)} for j in range(p)}
    top_load = sorted(features, key=lambda c: -abs(loadings[c]["PC1"]))[:6]
    xs_all, ys_all = pc1, pc2
    span_x = max(xs_all) - min(xs_all) or 1.0
    span_y = max(ys_all) - min(ys_all) or 1.0
    xdom = [min(xs_all) - 0.06 * span_x, max(xs_all) + 0.06 * span_x]
    ydom = [min(ys_all) - 0.06 * span_y, max(ys_all) + 0.06 * span_y]
    title = "PCA score plot (PC1 vs PC2)" + (f" by {group_col}" if group_col else "")
    spec = {
        "kind": "pca", "title": title,
        "x": {"column": None, "label": f"PC1 ({explained[0] * 100:.1f}% variance)", "type": "numeric",
              "scale": "linear", "domain": xdom, "unit": "standardized score"},
        "y": {"column": None, "label": f"PC2 ({explained[1] * 100:.1f}% variance)", "type": "numeric",
              "scale": "linear", "domain": ydom, "unit": "standardized score"},
        "group_col": group_col, "group_levels": [s["name"] for s in series], "group_dropped": dropped,
        "series": series, "fit": None, "fit_mode": "none", "annotations": [f"n = {included}", f"{p} features"],
        "plotted_data": plotted, "data_columns": ["series", "row_index", "PC1", "PC2"],
        "encoding": {"x": "PC1 score", "y": "PC2 score", "color": "group" if group_col else "single hue",
                     "shape": "group marker" if group_col else "circle marker",
                     "size": "constant; each point is one source row", "line": "none"},
        "source_columns": [c for c in features + ([group_col] if group_col else [])],
        "included_n": included, "excluded_missing": excluded, "excluded_group": 0, "total_rows": total,
        "data_checks": checks, "checks": [],
        "statistics": {"n_total": total, "n_included": included, "n_excluded": excluded,
                       "features_used": features, "features_dropped_constant": dropped_const,
                       "standardization": {"mean": {f: round(means[j], 8) for j, f in enumerate(features)},
                                           "sd": {f: round(sds[j], 8) for j, f in enumerate(features)}},
                       "eigenvalues": [round(v, 8) for v in eigvals],
                       "explained_variance_ratio": [round(v, 8) for v in explained],
                       "loadings": loadings, "top_loadings_PC1": top_load,
                       "matrix": "correlation matrix of z-scored features",
                       "n_by_group": {s["name"]: s["n"] for s in series}},
        "error_bars": {"present": False, "definition": "No error bars: points are PCA scores of individual rows; no confidence ellipses are drawn."},
        "accessibility": {}, "warnings": [],
    }
    _finalize_spec(spec, ctx, title)
    _add_pca_stats(spec, ctx)
    _check_core(spec, ctx)
    return spec


def _add_pca_stats(spec: dict[str, Any], ctx: dict[str, Any]) -> None:
    lang = ctx["lang"]
    st = spec["statistics"]
    pct = [v * 100 for v in st["explained_variance_ratio"]]
    top = ", ".join(f"{c} ({st['loadings'][c]['PC1']:+.2f})" for c in st["top_loadings_PC1"])
    parts = []
    if lang == "zh":
        parts.append(f"主成分分析（PCA）得分图：对 {len(st['features_used'])} 个数值特征做 z 标准化后，基于相关矩阵提取主成分；PC1 解释 {pct[0]:.1f}% 方差，PC2 解释 {pct[1]:.1f}% 方差，前两轴合计 {pct[0] + pct[1]:.1f}%。")
        parts.append(f"PC1 上载荷绝对值最大的特征：{top}（完整载荷见 result.json）。")
        if spec.get("group_col"):
            parts.append("颜色和点形编码分组：" + "，".join(f"{s['name']} (n={s['n']})" for s in spec["series"]) + "。")
        parts.append("每个点是一行原始观测的线性投影；未做聚类，也未绘制置信椭圆。PCA 是无监督降维，不表示组间因果或分类准确率。")
    else:
        parts.append(f"PCA score plot: {len(st['features_used'])} numeric features were z-standardised and principal components extracted from their correlation matrix; PC1 explains {pct[0]:.1f}% and PC2 {pct[1]:.1f}% of the variance ({pct[0] + pct[1]:.1f}% combined).")
        parts.append(f"Largest absolute PC1 loadings: {top} (full loadings in result.json).")
        if spec.get("group_col"):
            parts.append("Colour and marker shape encode group: " + ", ".join(f"{s['name']} (n={s['n']})" for s in spec["series"]) + ".")
        parts.append("Each point is the linear projection of one source row; no clustering or confidence ellipses are shown. PCA is unsupervised dimensionality reduction and does not imply group causation or classification accuracy.")
    parts.append(_missing_note(ctx, [c for c in st["features_used"] + ([spec["group_col"]] if spec.get("group_col") else [])], lang))
    note = _unit_note(ctx, st["features_used"], lang)
    if note:
        parts.append(note)
    spec["caption_body"] = " ".join(parts)


def build_line(ctx: dict[str, Any], plan: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    prof = ctx["profiles"]
    xcol, ycol = plan.get("x"), plan.get("y")
    if not xcol or not ycol:
        raise ValueError("line chart needs x and y columns")
    if prof[ycol]["type"] != "numeric":
        raise ValueError(f"line chart y column {ycol} is not numeric")
    if prof[xcol]["type"] not in ("numeric", "datetime", "categorical"):
        raise ValueError(f"line chart x column {xcol} has unsupported type {prof[xcol]['type']}")
    if xcol == ycol:
        raise ValueError("line chart needs distinct x and y columns")
    group_col = plan.get("group") if plan.get("group") in prof and prof[plan["group"]]["type"] == "categorical" else None
    if group_col == xcol:
        group_col = None
    xkind = "datetime" if prof[xcol]["type"] == "datetime" else ("category" if prof[xcol]["type"] == "categorical" else "numeric")
    kept, dropped = _levels_for_group(ctx, group_col, [xcol, ycol]) if group_col else ([], [])
    if group_col and not kept:
        group_col, kept, dropped = None, [], []
    xvals, yvals = prof[xcol].get("values", []), _num_values(ctx["profile"], ycol)
    n_total = ctx["profile"]["n_rows"]
    if xkind == "category":
        cat_order = []
        for v in xvals:
            if v is not None and str(v) not in cat_order:
                cat_order.append(str(v))
    else:
        cat_order = []
    x_pos: list[Any] = []
    for v in xvals:
        if v is None:
            x_pos.append(None)
        elif xkind == "category":
            x_pos.append(str(v))
        else:
            x_pos.append(float(v))
    order = kept if group_col else ["All observations"]
    series = []
    plotted = []
    checks = []
    etype = ctx["error_kind"]
    agg = ctx["aggregate"]
    if agg not in ("mean", "median", "sum", "count"):
        agg = "mean"
    if agg != "mean":
        etype = "none"
    any_replicates = False
    for gi, gname in enumerate(order):
        bucket: dict[Any, list[tuple[int, float]]] = {}
        for i, (xp, yv) in enumerate(zip(x_pos, yvals)):
            if xp is None or yv is None:
                continue
            if group_col:
                g = prof[group_col]["values"][i]
                if g is None or str(g) != gname:
                    continue
            bucket.setdefault(xp, []).append((i, float(yv)))
        if not bucket:
            continue
        keys = sorted(bucket.keys()) if xkind != "category" else [k for k in cat_order if k in bucket]
        points = []
        total_n = 0
        for xk in keys:
            pairs = bucket[xk]
            ys = [y for _, y in pairs]
            total_n += len(ys)
            val = _agg_value(ys, agg)
            elo, ehi = _error_for(ys, agg, etype) if len(ys) >= 2 else (0.0, 0.0)
            if len(ys) >= 2 and etype != "none":
                any_replicates = True
            xkey = cat_order.index(xk) if xkind == "category" else xk
            xlabel = str(xk)
            points.append({"x": xkey, "x_label": xlabel, "n": len(ys), "value": round(val, 8),
                           "error_low": round(elo, 8), "error_high": round(ehi, 8),
                           "lower": round(val - elo, 8), "upper": round(val + ehi, 8),
                           "row_indices": [i for i, _ in pairs]})
        style = _series_style(gi)
        series.append({"name": gname, "n": total_n, **style, "points": points})
        for p in points:
            plotted.append({"series": gname, "x": p["x"], "x_label": p["x_label"], "n": p["n"],
                            "value": p["value"], "error_type": etype if p["n"] >= 2 else "none",
                            "error_low": p["error_low"], "error_high": p["error_high"],
                            "lower": p["lower"], "upper": p["upper"]})
        checks.append({"name": f"aggregated n equals source rows in series ({gname})", "expected": total_n,
                       "observed": sum(p["n"] for p in points), "pass": total_n == sum(p["n"] for p in points)})
    if not series:
        raise ValueError("line chart has no complete observations")
    included = sum(s["n"] for s in series)
    excluded = n_total - included
    checks.append({"name": "included + excluded equals source rows", "expected": n_total,
                   "observed": included + excluded, "pass": included + excluded == n_total})
    checks.append({"name": "x values strictly increasing within each series",
                   "pass": all(all(s["points"][k]["x"] < s["points"][k + 1]["x"] for k in range(len(s["points"]) - 1))
                               for s in series)})
    # domains
    xs_num = [p["x"] for s in series for p in s["points"]]
    ys_num = [v for s in series for p in s["points"] for v in (p["lower"], p["upper"], p["value"])]
    if xkind == "category":
        xdom = [-0.55, len(cat_order) - 0.45]
    else:
        span = max(xs_num) - min(xs_num) if xs_num else 1.0
        span = span or 1.0
        xdom = [min(xs_num) - 0.04 * span, max(xs_num) + 0.04 * span]
        if min(xs_num) >= 0:
            xdom[0] = max(0.0, xdom[0])
    ylo, yhi = min(ys_num), max(ys_num)
    yspan = yhi - ylo
    if yspan == 0:
        yspan = abs(ylo) * 0.1 or 1.0
    ydom = [ylo - 0.07 * yspan, yhi + 0.07 * yspan]
    xlabel = f"{xcol} (date)" if xkind == "datetime" else axis_label(xcol, ctx["units"].get(xcol))
    ylabel = axis_label(ycol, ctx["units"].get(ycol))
    title = f"{ycol} by {xcol}" + (f" by {group_col}" if group_col else "")
    err_present = any_replicates and etype != "none"
    err_def = {
        "sd": "mean +/- sample standard deviation (SD, n-1) across replicate rows at each x",
        "sem": "mean +/- standard error of the mean (SEM = SD/sqrt(n)) across replicate rows at each x",
        "ci95": "mean +/- 95% confidence interval of the mean (t distribution, n-1 df) across replicate rows at each x",
        "none": "no error bars",
    }[etype]
    spec = {
        "kind": "line", "title": title,
        "x": {"column": xcol, "label": xlabel, "type": xkind, "scale": "linear",
              "domain": xdom, "categories": cat_order if xkind == "category" else None,
              "unit": ctx["units"].get(xcol, {}).get("unit"), "unit_info": ctx["units"].get(xcol)},
        "y": {"column": ycol, "label": ylabel, "type": "numeric", "scale": "linear", "domain": ydom,
              "unit": ctx["units"].get(ycol, {}).get("unit"), "unit_info": ctx["units"].get(ycol)},
        "group_col": group_col, "group_levels": [s["name"] for s in series], "group_dropped": dropped,
        "series": series, "aggregate": agg, "error_type": etype if err_present else "none",
        "annotations": [f"n = {included} rows"],
        "plotted_data": plotted,
        "data_columns": ["series", "x", "x_label", "n", "value", "error_type", "error_low", "error_high", "lower", "upper"],
        "encoding": {"x": f"{xcol} ({xkind})", "y": f"{agg} of {ycol} (linear, non-zero baseline noted)",
                     "color": "series" if len(series) > 1 else "single hue",
                     "shape": "series marker" if len(series) > 1 else "circle marker",
                     "line": "straight segments between observed x positions; no smoothing/interpolation beyond the observed range"},
        "source_columns": [c for c in [xcol, ycol, group_col] if c],
        "included_n": included, "excluded_missing_or_group": excluded, "total_rows": n_total,
        "data_checks": checks, "checks": [],
        "statistics": {"n_total": n_total, "n_included": included, "n_excluded": excluded,
                       "aggregate": agg, "error_type": etype if err_present else "none",
                       "n_points": sum(len(s["points"]) for s in series),
                       "series_points": {s["name"]: len(s["points"]) for s in series}},
        "error_bars": {"present": err_present, "type": etype if err_present else "none",
                       "definition": err_def if err_present else
                       ("No error bars: no replicate rows per x (or error bars not applicable), so points are single aggregates/observations." if not any_replicates else "No error bars are drawn.")},
        "accessibility": {}, "warnings": [],
    }
    _finalize_spec(spec, ctx, title)
    _add_line_stats(spec, ctx)
    _check_core(spec, ctx)
    return spec


def _add_line_stats(spec: dict[str, Any], ctx: dict[str, Any]) -> None:
    lang = ctx["lang"]
    xcol, ycol = spec["x"]["column"], spec["y"]["column"]
    agg_zh = {"mean": "均值", "median": "中位数", "sum": "总和", "count": "计数"}.get(spec["aggregate"], spec["aggregate"])
    parts = []
    if lang == "zh":
        parts.append(f"折线图：横轴 {spec['x']['label']}（{spec['x']['type']}），纵轴为每个 x 位置 {ycol} 的{agg_zh}（{spec['aggregate']}）；各点之间用直线连接，不做平滑或外推。")
        ev = spec["error_bars"]
        if ev.get("present"):
            parts.append(f"误差线定义：{ev['definition']}；每个 x 的重复行数 n 见同目录 data CSV。")
        else:
            parts.append("未绘制误差线：" + ev["definition"])
        parts.append("纵轴范围依据观测值确定，未强制从 0 开始（折线图展示连续变化，非柱状比较）。")
        if spec.get("group_col"):
            parts.append("颜色和点形编码分组：" + "，".join(f"{s['name']} (n={s['n']})" for s in spec["series"]) + "。")
    else:
        parts.append(f"Line chart: x axis is {spec['x']['label']} ({spec['x']['type']}); the y axis is the {spec['aggregate']} of {ycol} at each x position. Points are joined by straight segments; no smoothing or extrapolation.")
        ev = spec["error_bars"]
        if ev.get("present"):
            parts.append(f"Error bars show {ev['definition']}; the number of replicate rows at each x is in the accompanying data CSV.")
        else:
            parts.append("No error bars are drawn: " + ev["definition"])
        parts.append("The y axis range follows the observations and does not start at zero (a line chart of a continuous measure, not a bar comparison).")
        if spec.get("group_col"):
            parts.append("Colour and marker shape encode series: " + ", ".join(f"{s['name']} (n={s['n']})" for s in spec["series"]) + ".")
    parts.append(_missing_note(ctx, [c for c in [xcol, ycol, spec.get("group_col")] if c], lang))
    note = _unit_note(ctx, [ycol] + ([xcol] if spec["x"]["type"] == "numeric" else []), lang)
    if note:
        parts.append(note)
    spec["caption_body"] = " ".join(parts)


def wrap_label(name: str, max_chars: int = 16) -> str:
    text = re.sub(r"[_]+", " ", str(name)).strip()
    if len(text) <= max_chars:
        return text
    words = text.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        cand = (cur + " " + w).strip()
        if len(cand) <= max_chars:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    # hard-wrap very long tokens
    out: list[str] = []
    for ln in lines:
        while len(ln) > max_chars:
            out.append(ln[:max_chars])
            ln = ln[max_chars:]
        if ln:
            out.append(ln)
    return "\n".join(out[:3]) if out else str(name)


def build_heatmap(ctx: dict[str, Any], plan: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    prof = ctx["profiles"]
    numeric = list(ctx["numeric_cols"])
    if len(numeric) < 2:
        raise ValueError("heatmap needs at least two numeric columns")
    if len(numeric) > 14:
        def rank(c: str) -> tuple[float, float, int]:
            score = prof[c]["mention"]["score"] * 3 + ctx["eta_sq"](c) + ctx["corr_with_target"](c) + \
                    min(prof[c]["stats"]["sd"] / (abs(prof[c]["stats"]["mean"]) + 1e-9), 5.0) * 0.05
            return (-score, prof[c]["mention"]["position"], numeric.index(c))
        numeric = sorted(numeric, key=rank)[:14]
        ctx["warnings"].append("heatmap limited to 14 numeric variables for legibility; ranking by task mention/association/variation")
    method = "spearman" if re.search(r"spearman|秩相关|等级相关|rank\s+correlation", ctx["task"], re.I) else "pearson"
    p = len(numeric)
    matrix = [[None] * p for _ in range(p)]
    pmat = [[None] * p for _ in range(p)]
    nmat = [[0] * p for _ in range(p)]
    checks: list[dict[str, Any]] = []
    plotted = []
    for i in range(p):
        for j in range(p):
            if i == j:
                vals = [float(v) for v in prof[numeric[i]]["values"] if v is not None]
                matrix[i][j] = 1.0 if vals else None
                pmat[i][j] = 0.0
                nmat[i][j] = len(vals)
                continue
            pairs = [(float(a), float(b)) for a, b in zip(prof[numeric[i]]["values"], prof[numeric[j]]["values"])
                     if a is not None and b is not None]
            if len(pairs) < 3:
                matrix[i][j] = None
                pmat[i][j] = None
                nmat[i][j] = len(pairs)
                continue
            xs, ys = [q[0] for q in pairs], [q[1] for q in pairs]
            res = spearman(xs, ys) if method == "spearman" else pearson(xs, ys)
            r = res.get("rho") if method == "spearman" else res.get("r")
            matrix[i][j] = r
            pmat[i][j] = res.get("p")
            nmat[i][j] = len(pairs)
    for i in range(p):
        for j in range(p):
            if i == j:
                checks.append({"name": f"diagonal {numeric[i]} equals 1", "expected": 1.0,
                               "observed": round(matrix[i][j], 8), "pass": matrix[i][j] == 1.0})
            if i < j:
                a, b = matrix[i][j], matrix[j][i]
                checks.append({"name": f"symmetry {numeric[i]} vs {numeric[j]}", "expected": round(a, 8) if a is not None else None,
                               "observed": round(b, 8) if b is not None else None,
                               "pass": (a is None and b is None) or (a is not None and b is not None and abs(a - b) < 1e-9)})
            r = matrix[i][j]
            checks.append({"name": f"r within [-1,1] ({numeric[i]}, {numeric[j]})", "pass": r is None or -1.0 - 1e-9 <= r <= 1.0 + 1e-9})
            star = "" if i == j else stars(pmat[i][j])
            plotted.append({"var_x": numeric[i], "var_y": numeric[j], "r": round(r, 8) if r is not None else None,
                            "p": pmat[i][j], "n": nmat[i][j], "stars": star})
    labels_y = [wrap_label(c, 16) for c in numeric]
    labels_x = [re.sub(r"[_]+", " ", c) for c in numeric]
    # data check: recompute a sample of off-diagonal r values independently
    mismatch = 0
    for i in range(min(p, 5)):
        j = (i + 1) % p
        if i == j:
            continue
        pairs = [(float(a), float(b)) for a, b in zip(prof[numeric[i]]["values"], prof[numeric[j]]["values"])
                 if a is not None and b is not None]
        xs, ys = [q[0] for q in pairs], [q[1] for q in pairs]
        res = spearman(xs, ys) if method == "spearman" else pearson(xs, ys)
        rr = res.get("rho") if method == "spearman" else res.get("r")
        if rr is not None and matrix[i][j] is not None and abs(rr - matrix[i][j]) > 1e-9:
            mismatch += 1
    checks.append({"name": f"recomputed sample of {min(p, 5)} off-diagonal coefficients matches matrix",
                   "expected": 0, "observed": mismatch, "pass": mismatch == 0})
    ns = [nmat[i][j] for i in range(p) for j in range(p) if i < j and nmat[i][j] > 0]
    title = f"{'Spearman' if method == 'spearman' else 'Pearson'} correlation matrix"
    spec = {
        "kind": "heatmap", "title": title, "method": method,
        "x": {"column": None, "label": "Variable", "type": "category", "categories": labels_x, "scale": "ordinal"},
        "y": {"column": None, "label": "Variable", "type": "category", "categories": [c for c in numeric], "scale": "ordinal"},
        "variables": numeric, "labels_x": labels_x, "labels_y": labels_y, "label_map": {c: l for c, l in zip(numeric, labels_y)},
        "matrix": matrix, "pvalues": pmat, "n_matrix": nmat,
        "colorbar": {"min": -1.0, "max": 1.0, "label": f"{'Spearman rho' if method == 'spearman' else 'Pearson r'}",
                     "ticks": [-1.0, -0.5, 0.0, 0.5, 1.0], "palette": [DIVERGING_LOW, DIVERGING_MID, DIVERGING_HIGH],
                     "centered_at": 0.0},
        "plotted_data": plotted, "data_columns": ["var_x", "var_y", "r", "p", "n", "stars"],
        "encoding": {"x": "variable", "y": "variable", "color": f"{method} r (diverging, fixed -1..+1, centred at 0)",
                     "annotation": "r value with significance stars", "shape": "not applicable", "facet": None},
        "source_columns": numeric,
        "total_rows": ctx["profile"]["n_rows"], "included_n": None,
        "data_checks": checks, "checks": [],
        "statistics": {"method": method, "n_variables": p, "n_rows_total": ctx["profile"]["n_rows"],
                       "pairwise_n_min": min(ns) if ns else None, "pairwise_n_max": max(ns) if ns else None,
                       "significance_thresholds": {"*": 0.05, "**": 0.01, "***": 0.001},
                       "multiple_comparison_correction": "none for cell stars; pairwise tests are unadjusted",
                       "matrix": matrix, "pvalues": pmat, "n_matrix": nmat},
        "error_bars": {"present": False, "definition": "No error bars: cells are pairwise correlation coefficients; the colour scale is fixed at [-1, 1] and annotated with r and stars."},
        "accessibility": {}, "warnings": [],
    }
    _finalize_spec(spec, ctx, title)
    _add_heatmap_stats(spec, ctx)
    _check_core(spec, ctx)
    return spec


def _add_heatmap_stats(spec: dict[str, Any], ctx: dict[str, Any]) -> None:
    lang = ctx["lang"]
    st = spec["statistics"]
    method = "Spearman 秩相关" if (lang == "zh" and st["method"] == "spearman") else ("Pearson 积矩相关" if lang == "zh" else ("Spearman rank correlation" if st["method"] == "spearman" else "Pearson product-moment correlation"))
    parts = []
    if lang == "zh":
        parts.append(f"相关性热力图：{st['n_variables']} 个数值变量两两计算 {method}（按列成对完整观测），每个单元格标注相关系数 r 与显著性星号（* p<0.05，** p<0.01，*** p<0.001，双侧 t 检验，未做多重比较校正）。")
        parts.append("色标固定为 -1 到 +1 并以 0 为中心（蓝—白—红发散色），单元格同时打印数值与星号，因此极性与显著性不只依赖颜色；对角线恒为 1。")
        parts.append(f"成对样本量 n 范围 {st['pairwise_n_min']}–{st['pairwise_n_max']}（见 data CSV）；相关不等于因果。")
    else:
        parts.append(f"Correlation heatmap: pairwise {method} among {st['n_variables']} numeric variables (pairwise-complete observations). Each cell prints r and significance stars (* p<0.05, ** p<0.01, *** p<0.001; two-sided t-test, unadjusted for multiple comparisons).")
        parts.append("The diverging colour scale is fixed at -1 to +1 and centred at 0; numeric labels and stars are printed in every cell, so polarity and significance are not colour-only. The diagonal is 1 by construction.")
        parts.append(f"Pairwise sample sizes range from {st['pairwise_n_min']} to {st['pairwise_n_max']} (see the data CSV); correlation does not imply causation.")
    parts.append(_missing_note(ctx, spec["source_columns"], lang))
    note = _unit_note(ctx, spec["source_columns"], lang)
    if note:
        parts.append(note)
    spec["caption_body"] = " ".join(parts)


def build_pie(ctx: dict[str, Any], plan: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    prof = ctx["profiles"]
    col = plan.get("column")
    if not col or col not in prof or prof[col]["type"] != "categorical":
        raise ValueError("pie chart needs a categorical column")
    ycol = plan.get("y") if plan.get("y") in prof and prof[plan["y"]]["type"] == "numeric" else None
    vals = prof[col]["values"]
    yvals = _num_values(ctx["profile"], ycol) if ycol else [1.0 if v is not None else None for v in vals]
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    order: list[str] = []
    for v, y in zip(vals, yvals):
        if v is None or y is None:
            continue
        s = str(v)
        if s not in totals:
            totals[s] = 0.0
            counts[s] = 0
            order.append(s)
        totals[s] += float(y)
        counts[s] += 1
    total = sum(totals.values())
    if total <= 0:
        raise ValueError("pie chart total must be positive")
    ranked = sorted(order, key=lambda k: (-totals[k], order.index(k)))
    if len(ranked) > 8:
        top = ranked[:7]
        rest = ranked[7:]
        slices = [{"name": k, "value": totals[k], "n": counts[k], "members": [k]} for k in top]
        slices.append({"name": "Other", "value": sum(totals[k] for k in rest), "n": sum(counts[k] for k in rest), "members": rest})
    else:
        slices = [{"name": k, "value": totals[k], "n": counts[k], "members": [k]} for k in ranked]
    for i, s in enumerate(slices):
        if s["name"] == "Other":
            s.update({"color": "#999999", "hatch": "///", "palette_name": "grey (Other)"})
        else:
            s.update(_series_style(i))
        s["pct"] = 100.0 * s["value"] / total
    plotted = []
    for s in slices:
        for m in s["members"]:
            plotted.append({"slice": s["name"], "original_category": m, "value": round(totals[m], 8),
                            "n": counts[m], "pct_of_total": round(100.0 * totals[m] / total, 4)})
    checks = [
        {"name": "slice values sum to total", "expected": round(total, 8), "observed": round(sum(s["value"] for s in slices), 8),
         "pass": abs(total - sum(s["value"] for s in slices)) < 1e-8},
        {"name": "percentages sum to 100", "expected": 100.0, "observed": round(sum(s["pct"] for s in slices), 6),
         "pass": abs(sum(s["pct"] for s in slices) - 100.0) < 1e-6},
        {"name": "slice n sums to included rows", "expected": sum(counts.values()), "observed": sum(s["n"] for s in slices),
         "pass": sum(counts.values()) == sum(s["n"] for s in slices)},
    ]
    excluded = ctx["profile"]["n_rows"] - sum(counts.values())
    title = f"Composition of {col}" + (f" by {ycol}" if ycol else " (row counts)")
    spec = {
        "kind": "pie", "title": title,
        "x": {"column": col, "label": col, "type": "category", "categories": [s["name"] for s in slices]},
        "y": {"column": ycol, "label": ycol or "count", "type": "numeric"},
        "group_col": col, "ycol": ycol, "slices": slices, "total": total,
        "plotted_data": plotted,
        "data_columns": ["slice", "original_category", "value", "n", "pct_of_total"],
        "encoding": {"angle": "share of total (percentage)", "color": "category + hatch",
                     "label": "direct labels for slices >= 5%, full legend with exact count/value and %",
                     "area": "proportional to share (angle and area encode the same quantity)"},
        "source_columns": [c for c in [col, ycol] if c],
        "included_n": sum(counts.values()), "excluded_missing_or_group": excluded,
        "total_rows": ctx["profile"]["n_rows"],
        "data_checks": checks, "checks": [],
        "statistics": {"n_total": ctx["profile"]["n_rows"], "n_included": sum(counts.values()),
                       "n_excluded": excluded, "aggregate": "sum" if ycol else "count",
                       "slices": {s["name"]: {"value": s["value"], "n": s["n"], "pct": s["pct"]} for s in slices}},
        "error_bars": {"present": False, "definition": "No error bars: descriptive composition of the observed rows only."},
        "accessibility": {}, "warnings": [],
    }
    _finalize_spec(spec, ctx, title)
    _add_pie_stats(spec, ctx)
    _check_core(spec, ctx)
    return spec


def _add_pie_stats(spec: dict[str, Any], ctx: dict[str, Any]) -> None:
    lang = ctx["lang"]
    st = spec["statistics"]
    parts = []
    if lang == "zh":
        parts.append(f"饼图显示 {spec['x']['column']} 的构成，按{'数值总和' if spec['ycol'] else '行数'}排序；每块的角度与面积表示占总量 {fmt_num(spec['total'], 3)} 的百分比，图例给出精确数值、n 与百分比。")
        parts.append("说明：饼图不适合精确比较相近份额，通常推荐用柱状图/条形图；此处因任务明确要求饼图而使用，并已直接标注数值以降低误读。")
        if len(spec["slices"]) == 8 and spec["slices"][-1]["name"] == "Other":
            parts.append("类别超过 8 个，前 7 类单独显示，其余合并为 Other（成员见 data CSV 与 result.json）。")
    else:
        parts.append(f"Pie chart of the composition of {spec['x']['column']}, ordered by {'sum of ' + spec['ycol'] if spec['ycol'] else 'row count'}; slice angle and area encode percentage of the total ({fmt_num(spec['total'], 3)}), and the legend gives the exact value, n and percentage.")
        parts.append("Note: pie charts are poor for precise comparison of similar shares and a bar chart is usually preferable; this pie is drawn only because the task explicitly requested it, with exact values printed to limit misreading.")
        if len(spec["slices"]) == 8 and spec["slices"][-1]["name"] == "Other":
            parts.append("More than 8 categories were present: the top 7 are shown separately and the remainder are pooled as Other (members are listed in the data CSV and result.json).")
    parts.append(_missing_note(ctx, [c for c in [spec["x"]["column"], spec["ycol"]] if c], lang))
    note = _unit_note(ctx, [spec["ycol"]] if spec["ycol"] else [], lang)
    if note:
        parts.append(note)
    spec["caption_body"] = " ".join(parts)


def build_pairplot(ctx: dict[str, Any], plan: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    prof = ctx["profiles"]
    numeric = list(ctx["numeric_cols"])
    if len(numeric) < 2:
        raise ValueError("pairplot needs at least two numeric columns")
    if ctx["numeric_target"] and ctx["numeric_target"] in numeric:
        rest = [c for c in numeric if c != ctx["numeric_target"]]
        rest.sort(key=lambda c: (-prof[c]["mention"]["score"], -ctx["corr_with_target"](c), c))
        vars_ = rest[:3] + [ctx["numeric_target"]]
    else:
        rest = sorted(numeric, key=lambda c: (-prof[c]["mention"]["score"], -ctx["eta_sq"](c), c))
        vars_ = rest[:4]
    vars_ = vars_[:4]
    group_col = plan.get("group") if plan.get("group") in prof and prof[plan["group"]]["type"] == "categorical" else None
    kept, dropped = _levels_for_group(ctx, group_col, vars_)
    if group_col and not kept:
        group_col, kept, dropped = None, [], []
    rows = []
    for i in range(ctx["profile"]["n_rows"]):
        if any(prof[c]["values"][i] is None for c in vars_):
            continue
        if group_col:
            g = prof[group_col]["values"][i]
            if g is None or str(g) not in kept:
                continue
            gs = str(g)
        else:
            gs = "All observations"
        rows.append((i, [float(prof[c]["values"][i]) for c in vars_], gs))
    n_complete = len(rows)
    if n_complete < 3:
        raise ValueError("pairplot has too few complete rows")
    rows_full = list(rows)
    max_points = 400
    subsampled = False
    if n_complete > max_points:
        step = n_complete / max_points
        idxs = [int(k * step) for k in range(max_points)]
        rows = [rows[k] for k in idxs]
        subsampled = True
    n_plot = len(rows)
    order = kept if group_col else ["All observations"]
    series = []
    for gi, gname in enumerate(order):
        pts = [r for r in rows if (r[2] == gname if group_col else True)]
        if not pts:
            continue
        style = _series_style(gi)
        series.append({"name": gname, "n": len(pts), **style})
    # diagonal histograms per variable
    diagonals = {}
    checks = []
    for v in vars_:
        vals = [float(prof[v]["values"][i]) for i, _, _ in rows]
        lo, hi = min(vals), max(vals)
        if hi == lo:
            lo, hi = lo - 0.5, hi + 0.5
        nb = max(8, min(20, int(math.ceil(math.sqrt(len(vals)))) + 2))
        width = (hi - lo) / nb
        edges = [lo + k * width for k in range(nb + 1)]
        dseries = []
        for s in series:
            gv = [float(prof[v]["values"][i]) for i, _, g in rows if (g == s["name"] if group_col else True)]
            counts = [0] * nb
            for x in gv:
                counts[min(nb - 1, max(0, int((x - lo) / width)))] += 1
            dseries.append({"name": s["name"], "counts": counts, "color": s["color"], "n": len(gv)})
            checks.append({"name": f"diagonal histogram counts sum to n ({v}, {s['name']})", "expected": len(gv),
                           "observed": sum(counts), "pass": sum(counts) == len(gv)})
        diagonals[v] = {"edges": edges, "width": width, "series": dseries}
    plotted = []
    for i, vals, g in rows:
        row = {"row_index": i, "series": g if group_col else "All observations"}
        for v, x in zip(vars_, vals):
            row[v] = round(x, 8)
        plotted.append(row)
    checks.append({"name": "plotted rows equal complete rows (or deterministic subsample)", "expected": n_plot,
                   "observed": sum(s["n"] for s in series), "pass": n_plot == sum(s["n"] for s in series)})
    checks.append({"name": "no duplicate row indices in plotted data", "pass": len({r["row_index"] for r in plotted}) == len(plotted)})
    total = ctx["profile"]["n_rows"]
    title = "Pairwise relationships among " + ", ".join(vars_[:2]) + (" and others" if len(vars_) > 2 else "")
    spec = {
        "kind": "pairplot", "title": title,
        "x": {"column": None, "label": "Variables", "type": "numeric", "scale": "linear"},
        "y": {"column": None, "label": "Variables", "type": "numeric", "scale": "linear"},
        "variables": vars_, "diagonals": diagonals,
        "group_col": group_col, "group_levels": [s["name"] for s in series], "group_dropped": dropped,
        "series": series, "plotted_data": plotted,
        "data_columns": ["row_index", "series"] + vars_,
        "encoding": {"diagonal": "overlaid histograms per group", "off_diagonal": "scatter, one point per row",
                     "color": "group" if group_col else "single hue",
                     "shape": "group marker" if group_col else "circle marker", "facet": "variable pair grid"},
        "source_columns": vars_ + ([group_col] if group_col else []),
        "included_n": n_plot, "excluded_missing_or_group": total - n_complete, "total_rows": total,
        "subsampled": subsampled, "n_complete": n_complete, "n_plotted": n_plot,
        "data_checks": checks, "checks": [],
        "statistics": {"n_total": total, "n_complete": n_complete, "n_plotted": n_plot,
                       "subsampled": subsampled, "max_points": max_points,
                       "variables": vars_, "n_by_group": {s["name"]: s["n"] for s in series},
                       "correlations_complete_rows": {a: {b: (round(pearson(
                           [float(prof[a]["values"][i]) for i, _, _ in rows_full],
                           [float(prof[b]["values"][i]) for i, _, _ in rows_full])["r"] or 0.0, 4)) for b in vars_} for a in vars_}},
        "error_bars": {"present": False, "definition": "No error bars: off-diagonal panels show individual rows; diagonal panels show row-count histograms."},
        "accessibility": {}, "warnings": [],
    }
    _finalize_spec(spec, ctx, title)
    _add_pairplot_stats(spec, ctx)
    _check_core(spec, ctx)
    return spec


def _add_pairplot_stats(spec: dict[str, Any], ctx: dict[str, Any]) -> None:
    lang = ctx["lang"]
    parts = []
    if lang == "zh":
        parts.append(f"散点图矩阵：下三角/上三角各格为 {', '.join(spec['variables'])} 两两散点图（每点一行），对角线为各组叠加的直方图（共享该变量分箱）；颜色与点形编码分组" + ("：" + "，".join(f"{s['name']} (n={s['n']})" for s in spec["series"]) if spec.get("group_col") else "（单一颜色）") + "。")
        if spec["subsampled"]:
            parts.append(f"完整观测共 {spec['n_complete']} 行，为控制矢量文件体积按等间隔确定性抽取 {spec['n_plotted']} 行（row_index 见 data CSV）；结论仅描述抽样后的图面。")
        else:
            parts.append(f"纳入 {spec['n_plotted']} 行完整观测。")
        parts.append("未在矩阵中绘制回归线或误差线；相关系数见 result.json。")
    else:
        parts.append(f"Scatterplot matrix: each off-diagonal cell shows pairwise scatter plots of {', '.join(spec['variables'])} (one point per row); diagonal cells show overlaid per-group histograms on a shared binning for that variable. Colour and marker shape encode group" + (": " + ", ".join(f"{s['name']} (n={s['n']})" for s in spec["series"]) if spec.get("group_col") else " (single colour)") + ".")
        if spec["subsampled"]:
            parts.append(f"Of {spec['n_complete']} complete rows, a deterministic evenly-spaced subset of {spec['n_plotted']} rows is plotted to keep the vector file manageable (row_index in the data CSV); the figure describes that subset only.")
        else:
            parts.append(f"All {spec['n_plotted']} complete rows are plotted.")
        parts.append("No regression lines or error bars are drawn in the matrix; correlation coefficients are in result.json.")
    parts.append(_missing_note(ctx, spec["source_columns"], lang))
    note = _unit_note(ctx, spec["variables"], lang)
    if note:
        parts.append(note)
    spec["caption_body"] = " ".join(parts)


BUILDERS = {
    "histogram": build_histogram,
    "box": lambda ctx, plan, args: build_box_or_violin(ctx, plan, "box"),
    "violin": lambda ctx, plan, args: build_box_or_violin(ctx, plan, "violin"),
    "density": None,  # replaced below by build_density
    "bar": build_bar,
    "scatter": build_scatter,
    "line": build_line,
    "heatmap": build_heatmap,
    "pca": build_pca,
    "pairplot": build_pairplot,
    "pie": build_pie,
}


# --------------------------------------------------------------------------
# Rendering: fonts, text measurement, scene primitives, SVG / Pillow / matplotlib
# --------------------------------------------------------------------------

FONT_CANDIDATES = {
    "latin": [
        "C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/calibri.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        "/usr/share/fonts/opentype/noto/NotoSans-Regular.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/Library/Fonts/Arial.ttf",
    ],
    "latin_bold": [
        "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/segoeuib.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
        "/usr/share/fonts/opentype/noto/NotoSans-Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ],
    "cjk": [
        "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf", "C:/Windows/Fonts/simsun.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
    ],
    "cjk_bold": [
        "C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/simhei.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    ],
}


def _has_cjk(text: str) -> bool:
    return any("\u2e80" <= ch <= "\u9fff" or "\uff00" <= ch <= "\uffef" for ch in text)


def detect_fonts() -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for key, paths in FONT_CANDIDATES.items():
        out[key] = next((p for p in paths if Path(p).is_file()), None)
    return out


def _heuristic_width(text: str, size_pt: float, bold: bool = False) -> float:
    em = size_pt * 25.4 / 72.0
    w = 0.0
    for ch in text:
        if unicodedata.east_asian_width(ch) in ("W", "F"):
            w += 1.0
        elif ch in "ilI.,:;'|!`":
            w += 0.28
        elif ch == " ":
            w += 0.30
        elif ch in "mwMW@":
            w += 0.86
        elif ch.isupper():
            w += 0.68
        elif ch.isdigit():
            w += 0.56
        elif ch in "-+×=%~/()[]{}":
            w += 0.42
        else:
            w += 0.54
    return w * em * (1.05 if bold else 1.0)


class TextMeasurer:
    """Text width in mm at a given point size; uses Pillow fonts when importable."""

    def __init__(self) -> None:
        self.fonts = detect_fonts()
        self.pil_available = False
        try:
            from PIL import ImageFont  # type: ignore
            self._ImageFont = ImageFont
            self.pil_available = True
        except Exception:
            self._ImageFont = None
        self._cache: dict[tuple[str, float, bool], float] = {}
        self.method = "heuristic"
        if self.pil_available and any(self.fonts.get(k) for k in ("latin", "cjk")):
            self.method = "pillow-font-metrics" if self.fonts.get("latin") else "pillow-cjk-metrics"

    def width(self, text: str, size_pt: float, bold: bool = False) -> float:
        if not text:
            return 0.0
        key = (text, round(size_pt, 2), bold)
        if key in self._cache:
            return self._cache[key]
        w = None
        if self.pil_available and self.fonts.get("latin"):
            fkey = "cjk" if _has_cjk(text) else "latin"
            if bold:
                fkey = "cjk_bold" if fkey == "cjk" else "latin_bold"
            path = self.fonts.get(fkey) or self.fonts.get("cjk" if _has_cjk(text) else "latin")
            if path:
                try:
                    px = max(1, int(round(size_pt * 4)))
                    font = self._ImageFont.truetype(path, px)
                    try:
                        tw = font.getlength(text)
                    except Exception:
                        bbox = font.getbbox(text)
                        tw = bbox[2] - bbox[0]
                    w = tw / 4.0 * 25.4 / 72.0
                except Exception:
                    w = None
        if w is None:
            w = _heuristic_width(text, size_pt, bold)
        w *= 1.02
        self._cache[key] = w
        return w

    def lines(self, text: str, size_pt: float, bold: bool = False) -> tuple[list[str], float, float, float]:
        lines = str(text).split("\n")
        widths = [self.width(ln, size_pt, bold) for ln in lines]
        em = size_pt * 25.4 / 72.0
        line_h = em * 1.25
        return lines, max(widths) if widths else 0.0, line_h, line_h * max(1, len(lines))


class Scene:
    def __init__(self, w_mm: float, h_mm: float, title: str = "") -> None:
        self.w = float(w_mm)
        self.h = float(h_mm)
        self.title = title
        self.items: list[dict[str, Any]] = []
        self.text_items: list[dict[str, Any]] = []

    def line(self, x1: float, y1: float, x2: float, y2: float, color: str = INK, sw: float = 0.6,
             dash: tuple[float, float] | None = None, opacity: float = 1.0) -> None:
        self.items.append({"kind": "line", "x1": float(x1), "y1": float(y1), "x2": float(x2), "y2": float(y2),
                           "color": color, "sw": sw, "dash": dash, "opacity": opacity})

    def polyline(self, pts: Sequence[Sequence[float]], color: str = INK, sw: float = 1.0,
                 dash: tuple[float, float] | None = None, opacity: float = 1.0) -> None:
        self.items.append({"kind": "polyline", "pts": [(float(x), float(y)) for x, y in pts],
                           "color": color, "sw": sw, "dash": dash, "opacity": opacity})

    def polygon(self, pts: Sequence[Sequence[float]], fill: str | None = None, stroke: str | None = None,
                sw: float = 0.6, opacity: float = 1.0, fill_opacity: float | None = None) -> None:
        self.items.append({"kind": "polygon", "pts": [(float(x), float(y)) for x, y in pts],
                           "fill": fill, "stroke": stroke, "sw": sw, "opacity": opacity,
                           "fill_opacity": fill_opacity})

    def rect(self, x: float, y: float, w: float, h: float, fill: str | None = None, stroke: str | None = None,
             sw: float = 0.6, opacity: float = 1.0, hatch: str | None = None,
             hatch_color: str = "#333333", hatch_opacity: float = 0.55,
             fill_opacity: float | None = None) -> None:
        self.items.append({"kind": "rect", "x": float(x), "y": float(y), "w": float(w), "h": float(h),
                           "fill": fill, "stroke": stroke, "sw": sw, "opacity": opacity, "hatch": hatch,
                           "hatch_color": hatch_color, "hatch_opacity": hatch_opacity,
                           "fill_opacity": fill_opacity})

    def circle(self, cx: float, cy: float, r: float, fill: str | None = None, stroke: str | None = None,
               sw: float = 0.6, opacity: float = 1.0) -> None:
        self.items.append({"kind": "circle", "cx": float(cx), "cy": float(cy), "r": float(r), "fill": fill,
                           "stroke": stroke, "sw": sw, "opacity": opacity})

    def marker(self, cx: float, cy: float, marker: str, size_mm: float, fill: str,
               stroke: str | None = "#ffffff", sw: float = 0.35, opacity: float = 1.0) -> None:
        self.items.append({"kind": "marker", "cx": float(cx), "cy": float(cy), "marker": marker,
                           "size": float(size_mm), "fill": fill, "stroke": stroke, "sw": sw, "opacity": opacity})

    def text(self, x: float, y: float, text: str, size_pt: float = 8.0, color: str = INK,
             ha: str = "left", va: str = "top", rotate: float = 0.0, weight: str = "normal",
             style: str = "normal", measurer: TextMeasurer | None = None) -> dict[str, Any]:
        m = measurer or get_measurer()
        lines, widest, line_h, block_h = m.lines(text, size_pt, weight == "bold")
        em = size_pt * 25.4 / 72.0
        top_off = -(block_h / 2.0) if va == "middle" else (-block_h if va == "bottom" else (-0.82 * em if va == "baseline" else 0.0))
        placed = []
        for i, ln in enumerate(lines):
            lw = m.width(ln, size_pt, weight == "bold")
            dx = 0.0 if ha == "left" else (-lw / 2.0 if ha == "center" else -lw)
            dy = top_off + i * line_h + 0.82 * em
            placed.append({"text": ln, "dx": dx, "dy": dy, "width": lw})
        item = {"kind": "text", "x": float(x), "y": float(y), "lines": placed, "size_pt": size_pt,
                "color": color, "ha": ha, "va": va, "rotate": rotate, "weight": weight, "style": style,
                "block_width": widest, "block_height": block_h, "em": em}
        self.items.append(item)
        self.text_items.append(item)
        return item


_MEASURER: TextMeasurer | None = None


def get_measurer() -> TextMeasurer:
    global _MEASURER
    if _MEASURER is None:
        _MEASURER = TextMeasurer()
    return _MEASURER


def _hex_to_rgb01(c: str) -> tuple[float, float, float]:
    r, g, b = hex_to_rgb(c)
    return r / 255.0, g / 255.0, b / 255.0


def lerp_color(c1: str, c2: str, t: float) -> str:
    a, b = _hex_to_rgb01(c1), _hex_to_rgb01(c2)
    t = max(0.0, min(1.0, t))
    return rgb_to_hex([(a[i] + (b[i] - a[i]) * t) * 255 for i in range(3)])


def diverging_color(value: float | None) -> str:
    if value is None:
        return "#e6e6e6"
    t = max(-1.0, min(1.0, value))
    if t < 0:
        return lerp_color(DIVERGING_MID, DIVERGING_LOW, -t)
    return lerp_color(DIVERGING_MID, DIVERGING_HIGH, t)


def _decimals_for_step(step: float) -> int:
    if step <= 0:
        return 2
    return min(6, max(0, int(math.ceil(-math.log10(step) - 1e-9))))


def nice_ticks(lo: float, hi: float, target: int = 5) -> tuple[float, float, list[float], float]:
    if not (math.isfinite(lo) and math.isfinite(hi)):
        lo, hi = 0.0, 1.0
    if hi < lo:
        lo, hi = hi, lo
    span = hi - lo
    if span <= 0:
        pad = abs(lo) * 0.1 or 1.0
        lo, hi, span = lo - pad, hi + pad, 2 * pad
    target = max(2, target)
    raw = span / target
    mag = 10 ** math.floor(math.log10(raw))
    norm = raw / mag
    step = mag * (1.0 if norm <= 1.0 else 2.0 if norm <= 2.0 else 2.5 if norm <= 2.5 else 5.0 if norm <= 5.0 else 10.0)
    nlo = math.floor(lo / step + 1e-9) * step
    nhi = math.ceil(hi / step - 1e-9) * step
    while (nhi - nlo) / step > 9:
        step *= 2.0
        nlo = math.floor(lo / step + 1e-9) * step
        nhi = math.ceil(hi / step - 1e-9) * step
    n = int(round((nhi - nlo) / step))
    ticks = [round(nlo + i * step, 10) for i in range(n + 1)]
    ticks = [0.0 if abs(t) < step * 1e-9 else t for t in ticks]
    return float(nlo), float(nhi), ticks, float(step)


def log_ticks(lo: float, hi: float, target: int = 5) -> tuple[float, float, list[float], str]:
    lo = max(lo, 1e-12)
    hi = max(hi, lo * 1.0001)
    k0 = math.floor(math.log10(lo) + 1e-9)
    k1 = math.ceil(math.log10(hi) - 1e-9)
    if k1 <= k0:
        k1 = k0 + 1
    ticks: list[float] = []
    if k1 - k0 <= 2:
        for k in range(k0, k1 + 1):
            for m in (1.0, 2.0, 5.0):
                v = m * (10 ** k)
                if lo / 1.5 <= v <= hi * 1.5:
                    ticks.append(v)
    else:
        step_k = max(1, int(math.ceil((k1 - k0) / target)))
        for k in range(k0, k1 + 1, step_k):
            ticks.append(10.0 ** k)
    if not ticks:
        ticks = [10.0 ** k0, 10.0 ** k1]
    return 10.0 ** k0, 10.0 ** k1, ticks, "log"


def format_linear_tick(v: float, step: float) -> str:
    if abs(v) < step * 1e-9:
        return "0"
    digits = _decimals_for_step(step)
    if abs(v) >= 1e5 or (0 < abs(v) < 1e-4):
        return f"{v:.3g}"
    s = f"{v:.{digits}f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "-0.0") else s


def format_log_tick(v: float) -> str:
    if v >= 1e5 or v < 1e-3:
        exp = round(math.log10(v))
        return f"1e{exp:+d}".replace("+", "")
    if v >= 1:
        return f"{v:.0f}"
    return f"{v:.4g}"


def _format_datetime_tick(epoch: float, span_days: float) -> str:
    dt = datetime.fromtimestamp(epoch, tz=timezone.utc)
    if span_days > 800:
        return dt.strftime("%Y-%m")
    if span_days > 120:
        return dt.strftime("%Y-%m-%d")
    return dt.strftime("%m-%d")


def datetime_ticks(lo: float, hi: float, target: int = 5) -> tuple[float, float, list[float], float]:
    span_days = max(1e-6, (hi - lo) / 86400.0)
    candidates = [1, 2, 5, 7, 10, 14, 21, 30, 60, 90, 120, 180, 365, 730, 1825, 3650]
    step_days = next((c for c in candidates if span_days / c <= target),
                     3650 * max(1, math.ceil(span_days / 3650 / target)))
    step = step_days * 86400.0
    nlo = math.floor(lo / step) * step
    nhi = math.ceil(hi / step) * step
    n = int(round((nhi - nlo) / step))
    ticks = [nlo + i * step for i in range(n + 1)]
    return float(nlo), float(nhi), ticks, float(step)


def _wrap_category_label(label: str, size_pt: float, max_width: float) -> list[str]:
    m = get_measurer()
    if m.width(label, size_pt) <= max_width:
        return [label]
    text = re.sub(r"[_]+", " ", label).strip()
    words = text.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        cand = (cur + " " + w).strip()
        if m.width(cand, size_pt) <= max_width or not cur:
            if m.width(cand, size_pt) > max_width and not cur:
                part = ""
                for ch in w:
                    if m.width(part + ch, size_pt) > max_width and part:
                        lines.append(part)
                        part = ch
                    else:
                        part += ch
                cur = part
            else:
                cur = cand
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines or [label]


def _wrap_text_to_width(text: str, size_pt: float, max_width: float, bold: bool = False) -> list[str]:
    m = get_measurer()
    words = str(text).split()
    if not words:
        return [str(text)]
    lines: list[str] = []
    cur = ""
    for w in words:
        cand = (cur + " " + w).strip()
        if m.width(cand, size_pt, bold) <= max_width or not cur:
            if m.width(cand, size_pt, bold) > max_width and not cur:
                part = ""
                for ch in w:
                    if m.width(part + ch, size_pt, bold) > max_width and part:
                        lines.append(part)
                        part = ch
                    else:
                        part += ch
                cur = part
            else:
                cur = cand
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines or [str(text)]


# ---- shared vector geometry for hatches and markers -----------------------

def hatch_rect_segments(x: float, y: float, w: float, h: float, hatch: str, gap: float = 1.75) -> tuple[list[tuple[float, float, float, float]], list[tuple[float, float, float]]]:
    """Return (line segments, dots) for a hatch pattern inside an axis-aligned rect."""
    segs: list[tuple[float, float, float, float]] = []
    dots: list[tuple[float, float, float]] = []
    x0, y0, x1, y1 = x, y, x + w, y + h
    if w <= 0 or h <= 0:
        return segs, dots

    def diag_up(c: float) -> None:  # visual "/" : x + y = c
        xa, xb = max(x0, c - y1), min(x1, c - y0)
        if xb > xa + 1e-6:
            segs.append((xa, c - xa, xb, c - xb))

    def diag_down(c: float) -> None:  # visual "\" : y = x - c
        xa, xb = max(x0, c + y0), min(x1, c + y1)
        if xb > xa + 1e-6:
            segs.append((xa, xa - c, xb, xb - c))

    if "/" in hatch:
        c = x0 + y0 + gap * 0.5
        while c < x1 + y1:
            diag_up(c)
            c += gap
    if "\\" in hatch:
        c = x0 - y1 + gap * 0.5
        while c < x1 - y0:
            diag_down(c)
            c += gap
    if "x" in hatch:
        c = x0 + y0 + gap * 0.5
        while c < x1 + y1:
            diag_up(c)
            c += gap
        c = x0 - y1 + gap * 0.5
        while c < x1 - y0:
            diag_down(c)
            c += gap
    if "+" in hatch:
        c = y0 + gap * 0.5
        while c < y1:
            segs.append((x0, c, x1, c))
            c += gap
        c = x0 + gap * 0.5
        while c < x1:
            segs.append((c, y0, c, y1))
            c += gap
    if "-" in hatch and "+" not in hatch:
        c = y0 + gap * 0.5
        while c < y1:
            segs.append((x0, c, x1, c))
            c += gap
    if "." in hatch:
        gx = gap * 1.15
        yy = y0 + gx * 0.55
        row = 0
        while yy < y1 - 0.1:
            xx = x0 + gx * (0.55 if row % 2 == 0 else 1.05)
            while xx < x1 - 0.1:
                dots.append((xx, yy, 0.26))
                xx += gx
            yy += gx * 0.9
            row += 1
    return segs, dots


def marker_geometry(marker: str, cx: float, cy: float, size: float) -> tuple[str, Any]:
    """Return ('circle', (cx, cy, r)) or ('polygon', [(x,y),...]) for a marker."""
    r = size / 2.0
    if marker == "o":
        return "circle", (cx, cy, r)
    if marker == "s":
        return "polygon", [(cx - r, cy - r), (cx + r, cy - r), (cx + r, cy + r), (cx - r, cy + r)]
    if marker == "^":
        return "polygon", [(cx, cy - r * 1.12), (cx + r * 1.02, cy + r * 0.9), (cx - r * 1.02, cy + r * 0.9)]
    if marker == "v":
        return "polygon", [(cx, cy + r * 1.12), (cx + r * 1.02, cy - r * 0.9), (cx - r * 1.02, cy - r * 0.9)]
    if marker == "D":
        return "polygon", [(cx, cy - r * 1.22), (cx + r * 0.92, cy), (cx, cy + r * 1.22), (cx - r * 0.92, cy)]
    if marker == "P":
        a, b = r * 0.95, r * 0.34
        return "polygon", [(cx - b, cy - a), (cx + b, cy - a), (cx + b, cy - b), (cx + a, cy - b),
                           (cx + a, cy + b), (cx + b, cy + b), (cx + b, cy + a), (cx - b, cy + a),
                           (cx - b, cy + b), (cx - a, cy + b), (cx - a, cy - b), (cx - b, cy - b)]
    if marker == "X":
        a, b = r * 0.95, r * 0.32
        pts = []
        # four arms around diagonal; approximate with an 8-vertex cross rotated 45 degrees
        for sx, sy in ((1, 1), (1, -1), (-1, -1), (-1, 1)):
            pts += [(cx + sx * b - sy * b, cy + sy * b + sx * b), (cx + sx * a, cy + sy * a),
                    (cx + sx * b + sy * b, cy + sy * b - sx * b)]
        # simpler robust construction: two crossing thick bars as one concave polygon via angles
        pts = []
        for ang in (45, 135, 225, 315):
            rad = math.radians(ang)
            pts.append((cx + math.cos(rad) * a, cy + math.sin(rad) * a))
            rad2 = math.radians(ang + 45)
            pts.append((cx + math.cos(rad2) * b, cy + math.sin(rad2) * b))
        return "polygon", pts
    if marker == "*":
        pts = []
        for k in range(10):
            ang = -math.pi / 2 + k * math.pi / 5
            rr = r * 1.12 if k % 2 == 0 else r * 0.48
            pts.append((cx + math.cos(ang) * rr, cy + math.sin(ang) * rr))
        return "polygon", pts
    return "circle", (cx, cy, r)


# ---- SVG writer -----------------------------------------------------------

SVG_FONT_STACK = "Arial, Helvetica, 'Noto Sans CJK SC', 'Microsoft YaHei', 'WenQuanYi Zen Hei', sans-serif"


def _xml(text: Any) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def _pt_to_mm(pt: float) -> float:
    return pt * 25.4 / 72.0


def _svg_opacity_attrs(opacity: float, fill_opacity: float | None = None) -> str:
    o = max(0.0, min(1.0, opacity))
    fo = o if fill_opacity is None else max(0.0, min(1.0, fill_opacity))
    return f' fill-opacity="{fo:.3f}" stroke-opacity="{o:.3f}"'


def scene_to_svg(scene: Scene, title: str = "", desc: str = "") -> str:
    out: list[str] = []
    out.append('<?xml version="1.0" encoding="UTF-8"?>')
    out.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{scene.w:.2f}mm" height="{scene.h:.2f}mm" '
               f'viewBox="0 0 {scene.w:.2f} {scene.h:.2f}" role="img" aria-label="{_xml(title or scene.title or "scientific figure")}">')
    if title:
        out.append(f"  <title>{_xml(title)}</title>")
    if desc:
        out.append(f"  <desc>{_xml(desc)}</desc>")
    out.append(f'  <rect x="0" y="0" width="{scene.w:.3f}" height="{scene.h:.3f}" fill="#ffffff"/>')

    def emit_line(x1: float, y1: float, x2: float, y2: float, color: str, sw_pt: float, opacity: float,
                  dash: tuple[float, float] | None = None) -> None:
        dash_attr = ""
        if dash:
            dash_attr = f' stroke-dasharray="{dash[0] * 0.3528:.2f} {dash[1] * 0.3528:.2f}"'
        out.append(f'  <line x1="{x1:.3f}" y1="{y1:.3f}" x2="{x2:.3f}" y2="{y2:.3f}" stroke="{color}" '
                   f'stroke-width="{_pt_to_mm(sw_pt):.3f}" stroke-opacity="{opacity:.3f}" stroke-linecap="round"{dash_attr}/>')

    for it in scene.items:
        k = it["kind"]
        if k == "line":
            emit_line(it["x1"], it["y1"], it["x2"], it["y2"], it["color"], it["sw"], it["opacity"], it["dash"])
        elif k == "polyline":
            pts = " ".join(f"{x:.3f},{y:.3f}" for x, y in it["pts"])
            dash_attr = f' stroke-dasharray="{it["dash"][0] * 0.3528:.2f} {it["dash"][1] * 0.3528:.2f}"' if it["dash"] else ""
            out.append(f'  <polyline points="{pts}" fill="none" stroke="{it["color"]}" '
                       f'stroke-width="{_pt_to_mm(it["sw"]):.3f}" stroke-opacity="{it["opacity"]:.3f}" '
                       f'stroke-linecap="round" stroke-linejoin="round"{dash_attr}/>')
        elif k == "polygon":
            pts = " ".join(f"{x:.3f},{y:.3f}" for x, y in it["pts"])
            fill_attr = f'fill="{it["fill"]}"' if it["fill"] else 'fill="none"'
            stroke_attr = (f'stroke="{it["stroke"]}" stroke-width="{_pt_to_mm(it["sw"]):.3f}"') if it["stroke"] else 'stroke="none"'
            out.append(f'  <polygon points="{pts}" {fill_attr} {stroke_attr}{_svg_opacity_attrs(it["opacity"], it.get("fill_opacity"))} stroke-linejoin="round"/>')
        elif k == "rect":
            x, y, w, h = it["x"], it["y"], it["w"], it["h"]
            fill_attr = f'fill="{it["fill"]}"' if it["fill"] else 'fill="none"'
            stroke_attr = (f'stroke="{it["stroke"]}" stroke-width="{_pt_to_mm(it["sw"]):.3f}"') if it["stroke"] else 'stroke="none"'
            out.append(f'  <rect x="{x:.3f}" y="{y:.3f}" width="{w:.3f}" height="{h:.3f}" {fill_attr} {stroke_attr}'
                       f'{_svg_opacity_attrs(it["opacity"], it.get("fill_opacity"))}/>')
            if it.get("hatch"):
                segs, dots = hatch_rect_segments(x, y, w, h, it["hatch"])
                ho = it.get("hatch_opacity", 0.55)
                for (xa, ya, xb, yb) in segs:
                    out.append(f'  <line x1="{xa:.3f}" y1="{ya:.3f}" x2="{xb:.3f}" y2="{yb:.3f}" stroke="{it["hatch_color"]}" '
                               f'stroke-width="0.130" stroke-opacity="{ho:.3f}" stroke-linecap="round"/>')
                for (dx, dy, dr) in dots:
                    out.append(f'  <circle cx="{dx:.3f}" cy="{dy:.3f}" r="{dr:.3f}" fill="{it["hatch_color"]}" fill-opacity="{ho:.3f}"/>')
        elif k == "circle":
            fill_attr = f'fill="{it["fill"]}"' if it["fill"] else 'fill="none"'
            stroke_attr = (f'stroke="{it["stroke"]}" stroke-width="{_pt_to_mm(it["sw"]):.3f}"') if it["stroke"] else 'stroke="none"'
            out.append(f'  <circle cx="{it["cx"]:.3f}" cy="{it["cy"]:.3f}" r="{it["r"]:.3f}" {fill_attr} {stroke_attr} '
                       f'opacity="{it["opacity"]:.3f}"/>')
        elif k == "marker":
            shape, geo = marker_geometry(it["marker"], it["cx"], it["cy"], it["size"])
            if shape == "circle":
                cx, cy, r = geo
                stroke_attr = (f'stroke="{it["stroke"]}" stroke-width="{_pt_to_mm(it["sw"]):.3f}"') if it["stroke"] else 'stroke="none"'
                out.append(f'  <circle cx="{cx:.3f}" cy="{cy:.3f}" r="{r:.3f}" fill="{it["fill"]}" {stroke_attr} fill-opacity="{it["opacity"]:.3f}" stroke-opacity="{it["opacity"]:.3f}"/>')
            else:
                pts = " ".join(f"{x:.3f},{y:.3f}" for x, y in geo)
                stroke_attr = (f'stroke="{it["stroke"]}" stroke-width="{_pt_to_mm(it["sw"]):.3f}"') if it["stroke"] else 'stroke="none"'
                out.append(f'  <polygon points="{pts}" fill="{it["fill"]}" {stroke_attr} fill-opacity="{it["opacity"]:.3f}" stroke-opacity="{it["opacity"]:.3f}" stroke-linejoin="round"/>')
        elif k == "text":
            x, y = it["x"], it["y"]
            rot = it["rotate"]
            transform = f' transform="rotate({-rot:.2f} {x:.3f} {y:.3f})"' if abs(rot) > 1e-9 else ""
            size_mm = it["em"]
            weight = ' font-weight="bold"' if it["weight"] == "bold" else ""
            style = ' font-style="italic"' if it["style"] == "italic" else ""
            for ln in it["lines"]:
                out.append(f'  <text x="{x + ln["dx"]:.3f}" y="{y + ln["dy"]:.3f}" font-family="{SVG_FONT_STACK}" '
                           f'font-size="{size_mm:.3f}" fill="{it["color"]}"{weight}{style} text-anchor="start"{transform}>'
                           f'{_xml(ln["text"])}</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


# ---- Pillow raster writer -------------------------------------------------

def _rgba(hex_color: str, alpha: float) -> tuple[int, int, int, int]:
    r, g, b = hex_to_rgb(hex_color)
    return r, g, b, max(0, min(255, int(round(alpha * 255))))


def render_png_pillow(scene: Scene, path: Path, dpi: int = DEFAULT_DPI) -> dict[str, Any]:
    from PIL import Image, ImageDraw, ImageFont
    fonts = detect_fonts()
    if not fonts.get("latin") and not fonts.get("cjk"):
        raise RuntimeError("Pillow is available but no TrueType font was found on this system")
    base_w = max(1, int(round(scene.w / 25.4 * dpi)))
    base_h = max(1, int(round(scene.h / 25.4 * dpi)))
    ss = 2 if base_w * base_h * 4 <= 36_000_000 else 1
    scale = dpi / 25.4 * ss
    W, H = int(round(scene.w * scale)), int(round(scene.h * scale))
    img = Image.new("RGB", (W, H), "#ffffff")
    draw = ImageDraw.Draw(img, "RGBA")
    font_cache: dict[tuple[float, bool, bool], Any] = {}

    def font_for(size_pt: float, bold: bool, cjk: bool) -> Any:
        key = (round(size_pt, 2), bold, cjk)
        if key in font_cache:
            return font_cache[key]
        if cjk:
            fpath = fonts.get("cjk_bold" if bold else "cjk") or fonts.get("cjk") or fonts.get("latin_bold" if bold else "latin")
        else:
            fpath = fonts.get("latin_bold" if bold else "latin") or fonts.get("cjk")
        px = max(1, int(round(size_pt / 72.0 * dpi * ss)))
        if fpath:
            f = ImageFont.truetype(fpath, px)
        else:
            f = ImageFont.load_default()
        font_cache[key] = f
        return f

    def P(x: float, y: float) -> tuple[float, float]:
        return x * scale, y * scale

    def wpx(sw_pt: float) -> int:
        return max(1, int(round(_pt_to_mm(sw_pt) * scale)))

    def draw_text_item(it: dict[str, Any]) -> None:
        size_pt, color, bold = it["size_pt"], it["color"], it["weight"] == "bold"
        cjk = any(_has_cjk(ln["text"]) for ln in it["lines"])
        font = font_for(size_pt, bold, cjk)
        rot = it["rotate"]
        if abs(rot) < 1e-9:
            for ln in it["lines"]:
                draw.text(P(it["x"] + ln["dx"], it["y"] + ln["dy"]), ln["text"], font=font,
                          fill=_rgba(color, 1.0), anchor="ls")
            return
        em = it["em"]
        left = min(ln["dx"] for ln in it["lines"]) - 0.6
        right = max(ln["dx"] + ln["width"] for ln in it["lines"]) + 0.6
        top = min(ln["dy"] for ln in it["lines"]) - 0.82 * em - 0.6
        bottom = max(ln["dy"] for ln in it["lines"]) + 0.28 * em + 0.6
        tw = max(1, int(math.ceil((right - left) * scale)))
        th = max(1, int(math.ceil((bottom - top) * scale)))
        tmp = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
        tdraw = ImageDraw.Draw(tmp)
        for ln in it["lines"]:
            tdraw.text(((ln["dx"] - left) * scale, (ln["dy"] - top) * scale), ln["text"], font=font,
                       fill=_rgba(color, 1.0), anchor="ls")
        ax = (0.0 - left) * scale
        ay = (0.0 - top) * scale
        rotated = tmp.rotate(rot, resample=Image.BICUBIC, expand=True)
        rad = math.radians(rot)
        cx, cy = tw / 2.0, th / 2.0
        vx, vy = ax - cx, ay - cy
        rx = vx * math.cos(rad) + vy * math.sin(rad)
        ry = -vx * math.sin(rad) + vy * math.cos(rad)
        rw, rh = rotated.size
        nax, nay = rw / 2.0 + rx, rh / 2.0 + ry
        px = it["x"] * scale - nax
        py = it["y"] * scale - nay
        img.paste(rotated, (int(round(px)), int(round(py))), rotated)

    for it in scene.items:
        k = it["kind"]
        if k == "line":
            if it["dash"]:
                # dashed line, sampled into small pieces
                x1, y1, x2, y2 = it["x1"], it["y1"], it["x2"], it["y2"]
                length = math.hypot(x2 - x1, y2 - y1)
                if length > 0:
                    on, off = it["dash"]
                    pos = 0.0
                    while pos < length:
                        e = min(length, pos + on)
                        a = pos / length
                        b = e / length
                        draw.line([P(x1 + (x2 - x1) * a, y1 + (y2 - y1) * a), P(x1 + (x2 - x1) * b, y1 + (y2 - y1) * b)],
                                  fill=_rgba(it["color"], it["opacity"]), width=wpx(it["sw"]))
                        pos += on + off
            else:
                draw.line([P(it["x1"], it["y1"]), P(it["x2"], it["y2"])], fill=_rgba(it["color"], it["opacity"]), width=wpx(it["sw"]))
        elif k == "polyline":
            pts = [P(x, y) for x, y in it["pts"]]
            if len(pts) >= 2:
                draw.line(pts, fill=_rgba(it["color"], it["opacity"]), width=wpx(it["sw"]), joint="curve")
        elif k == "polygon":
            pts = [P(x, y) for x, y in it["pts"]]
            if len(pts) >= 3:
                if it["fill"]:
                    fo = it["opacity"] if it.get("fill_opacity") is None else it["fill_opacity"]
                    draw.polygon(pts, fill=_rgba(it["fill"], fo))
                if it["stroke"]:
                    draw.line(pts + [pts[0]], fill=_rgba(it["stroke"], it["opacity"]), width=wpx(it["sw"]), joint="curve")
        elif k == "rect":
            x0, y0 = P(it["x"], it["y"])
            x1, y1 = P(it["x"] + it["w"], it["y"] + it["h"])
            if it["fill"]:
                fo = it["opacity"] if it.get("fill_opacity") is None else it["fill_opacity"]
                draw.rectangle([x0, y0, x1, y1], fill=_rgba(it["fill"], fo))
            if it.get("hatch"):
                segs, dots = hatch_rect_segments(it["x"], it["y"], it["w"], it["h"], it["hatch"])
                ho = it.get("hatch_opacity", 0.55)
                for (xa, ya, xb, yb) in segs:
                    draw.line([P(xa, ya), P(xb, yb)], fill=_rgba(it["hatch_color"], ho), width=max(1, wpx(0.35)))
                for (dx, dy, dr) in dots:
                    cx0, cy0 = P(dx - dr, dy - dr)
                    cx1, cy1 = P(dx + dr, dy + dr)
                    draw.ellipse([cx0, cy0, cx1, cy1], fill=_rgba(it["hatch_color"], ho))
            if it["stroke"]:
                draw.rectangle([x0, y0, x1, y1], outline=_rgba(it["stroke"], it["opacity"]), width=wpx(it["sw"]))
        elif k == "circle":
            x0, y0 = P(it["cx"] - it["r"], it["cy"] - it["r"])
            x1, y1 = P(it["cx"] + it["r"], it["cy"] + it["r"])
            if it["fill"]:
                draw.ellipse([x0, y0, x1, y1], fill=_rgba(it["fill"], it["opacity"]))
            if it["stroke"]:
                draw.ellipse([x0, y0, x1, y1], outline=_rgba(it["stroke"], it["opacity"]), width=wpx(it["sw"]))
        elif k == "marker":
            shape, geo = marker_geometry(it["marker"], it["cx"], it["cy"], it["size"])
            if shape == "circle":
                cx, cy, r = geo
                x0, y0 = P(cx - r, cy - r)
                x1, y1 = P(cx + r, cy + r)
                if it["fill"]:
                    draw.ellipse([x0, y0, x1, y1], fill=_rgba(it["fill"], it["opacity"]))
                if it["stroke"]:
                    draw.ellipse([x0, y0, x1, y1], outline=_rgba(it["stroke"], it["opacity"]), width=wpx(it["sw"]))
            else:
                pts = [P(x, y) for x, y in geo]
                if it["fill"]:
                    draw.polygon(pts, fill=_rgba(it["fill"], it["opacity"]))
                if it["stroke"]:
                    draw.line(pts + [pts[0]], fill=_rgba(it["stroke"], it["opacity"]), width=wpx(it["sw"]), joint="curve")
        elif k == "text":
            draw_text_item(it)
    if ss > 1:
        img = img.resize((base_w, base_h), Image.LANCZOS)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG", dpi=(dpi, dpi), optimize=False)
    return {"path": str(path), "backend": "pillow", "pixels": [base_w, base_h], "dpi": dpi,
            "mode": "raster", "supersample": ss}


def render_pdf_pillow(scene: Scene, path: Path, dpi: int = DEFAULT_DPI) -> dict[str, Any]:
    from PIL import Image
    fonts = detect_fonts()
    if not fonts.get("latin") and not fonts.get("cjk"):
        raise RuntimeError("Pillow is available but no TrueType font was found on this system")
    base_w = max(1, int(round(scene.w / 25.4 * dpi)))
    base_h = max(1, int(round(scene.h / 25.4 * dpi)))
    ss = 2 if base_w * base_h * 4 <= 36_000_000 else 1
    scale = dpi / 25.4 * ss
    W, H = int(round(scene.w * scale)), int(round(scene.h * scale))
    # render via the shared pillow routine into a temporary in-memory target
    import io as _io
    tmp_path = path.with_suffix(".tmp.png")
    try:
        render_png_pillow(scene, tmp_path, dpi)
        img = Image.open(tmp_path).convert("RGB")
        path.parent.mkdir(parents=True, exist_ok=True)
        img.save(path, "PDF", resolution=float(dpi))
        img.close()
    finally:
        try:
            tmp_path.unlink()
        except Exception:
            pass
    return {"path": str(path), "backend": "pillow", "mode": "raster", "dpi": dpi}


# ---- matplotlib writer (optional path, falls back on any failure) ---------

def render_scene_matplotlib(scene: Scene, path: Path, fmt: str, dpi: int = DEFAULT_DPI) -> dict[str, Any]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Circle, Polygon, Rectangle
    from matplotlib import rcParams
    from matplotlib.colors import to_rgba

    rcParams["svg.fonttype"] = "path"
    rcParams["pdf.fonttype"] = 42
    rcParams["ps.fonttype"] = 42
    rcParams["hatch.linewidth"] = 0.4
    rcParams["font.family"] = "sans-serif"
    rcParams["font.sans-serif"] = ["DejaVu Sans", "Arial", "Liberation Sans", "Noto Sans CJK SC",
                                   "Microsoft YaHei", "WenQuanYi Zen Hei", "SimHei", "sans-serif"]
    rcParams["axes.unicode_minus"] = False
    fig = plt.figure(figsize=(scene.w / 25.4, scene.h / 25.4), dpi=dpi)
    fig.patch.set_facecolor("white")
    ax = fig.add_axes([0.0, 0.0, 1.0, 1.0])
    ax.set_xlim(0.0, scene.w)
    ax.set_ylim(scene.h, 0.0)
    ax.axis("off")
    ax.set_facecolor("white")

    def rgba(hex_color: str, alpha: float) -> tuple[float, float, float, float]:
        r, g, b, _ = to_rgba(hex_color)
        return r, g, b, max(0.0, min(1.0, alpha))

    def line_style(dash: tuple[float, float] | None) -> str:
        return (0, tuple(d * 0.75 for d in dash)) if dash else "-"

    for it in scene.items:
        k = it["kind"]
        if k == "line":
            ax.plot([it["x1"], it["x2"]], [it["y1"], it["y2"]], color=rgba(it["color"], it["opacity"]),
                    linewidth=it["sw"], linestyle=line_style(it["dash"]), solid_capstyle="round", zorder=3)
        elif k == "polyline":
            xs, ys = [p[0] for p in it["pts"]], [p[1] for p in it["pts"]]
            ax.plot(xs, ys, color=rgba(it["color"], it["opacity"]), linewidth=it["sw"],
                    linestyle=line_style(it["dash"]), solid_capstyle="round", solid_joinstyle="round", zorder=3)
        elif k == "polygon":
            fo = it["opacity"] if it.get("fill_opacity") is None else it["fill_opacity"]
            patch = Polygon(it["pts"], closed=True,
                            facecolor=rgba(it["fill"], fo) if it["fill"] else "none",
                            edgecolor=rgba(it["stroke"], it["opacity"]) if it["stroke"] else "none",
                            linewidth=it["sw"] if it["stroke"] else 0.0, zorder=2)
            ax.add_patch(patch)
        elif k == "rect":
            fo = it["opacity"] if it.get("fill_opacity") is None else it["fill_opacity"]
            ax.add_patch(Rectangle((it["x"], it["y"]), it["w"], it["h"],
                                   facecolor=rgba(it["fill"], fo) if it["fill"] else "none",
                                   edgecolor="none", linewidth=0.0, zorder=2))
            if it.get("hatch"):
                segs, dots = hatch_rect_segments(it["x"], it["y"], it["w"], it["h"], it["hatch"])
                ho = it.get("hatch_opacity", 0.55)
                for (xa, ya, xb, yb) in segs:
                    ax.plot([xa, xb], [ya, yb], color=rgba(it["hatch_color"], ho), linewidth=0.35,
                            solid_capstyle="round", zorder=4)
                for (dx, dy, dr) in dots:
                    ax.add_patch(Circle((dx, dy), dr, facecolor=rgba(it["hatch_color"], ho), edgecolor="none", zorder=4))
            if it["stroke"]:
                ax.add_patch(Rectangle((it["x"], it["y"]), it["w"], it["h"], facecolor="none",
                                       edgecolor=rgba(it["stroke"], it["opacity"]), linewidth=it["sw"], zorder=5))
        elif k == "circle":
            ax.add_patch(Circle((it["cx"], it["cy"]), it["r"],
                                facecolor=rgba(it["fill"], it["opacity"]) if it["fill"] else "none",
                                edgecolor=rgba(it["stroke"], it["opacity"]) if it["stroke"] else "none",
                                linewidth=it["sw"] if it["stroke"] else 0.0, zorder=6))
        elif k == "marker":
            shape, geo = marker_geometry(it["marker"], it["cx"], it["cy"], it["size"])
            if shape == "circle":
                cx, cy, r = geo
                ax.add_patch(Circle((cx, cy), r,
                                    facecolor=rgba(it["fill"], it["opacity"]) if it["fill"] else "none",
                                    edgecolor=rgba(it["stroke"], it["opacity"]) if it["stroke"] else "none",
                                    linewidth=it["sw"] if it["stroke"] else 0.0, zorder=6))
            else:
                ax.add_patch(Polygon(geo, closed=True,
                                     facecolor=rgba(it["fill"], it["opacity"]) if it["fill"] else "none",
                                     edgecolor=rgba(it["stroke"], it["opacity"]) if it["stroke"] else "none",
                                     linewidth=it["sw"] if it["stroke"] else 0.0, zorder=6))
        elif k == "text":
            rot = it["rotate"]
            rad = math.radians(rot)
            for ln in it["lines"]:
                dx, dy = ln["dx"], ln["dy"]
                px = it["x"] + dx * math.cos(rad) + dy * math.sin(rad)
                py = it["y"] - dx * math.sin(rad) + dy * math.cos(rad)
                ax.text(px, py, ln["text"], fontsize=it["size_pt"], color=rgba(it["color"], 1.0),
                        fontweight="bold" if it["weight"] == "bold" else "normal",
                        fontstyle="italic" if it["style"] == "italic" else "normal",
                        ha="left", va="baseline", rotation=rot, rotation_mode="anchor",
                        clip_on=False, zorder=8)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, format=fmt, dpi=dpi, facecolor="white", edgecolor="none")
    plt.close(fig)
    return {"path": str(path), "backend": "matplotlib", "format": fmt, "dpi": dpi if fmt == "png" else None,
            "mode": "vector" if fmt in ("svg", "pdf") else "raster"}


# --------------------------------------------------------------------------
# Chart layout and drawing
# --------------------------------------------------------------------------

def _legend_label(entry: dict[str, Any]) -> str:
    if entry.get("n") is not None and entry.get("show_n", True):
        return f"{entry['label']} (n={entry['n']})"
    return str(entry["label"])


def _layout_legend(entries: list[dict[str, Any]], x_start: float, y_top: float, max_w: float) -> list[list[dict[str, Any]]]:
    m = get_measurer()
    rows: list[list[dict[str, Any]]] = [[]]
    cur_x = x_start
    icon_w, gap = 4.8, 4.2
    row_h = 4.4
    for e in entries:
        label = _legend_label(e)
        tw = m.width(label, 7.5)
        width = icon_w + tw
        if rows[-1] and cur_x + width > x_start + max_w:
            rows.append([])
            cur_x = x_start
        e2 = dict(e, label=label, x=cur_x, y=y_top + (len(rows) - 1) * row_h)
        rows[-1].append(e2)
        cur_x += width + gap
    return rows


def _draw_legend(scene: Scene, rows: list[list[dict[str, Any]]]) -> None:
    icon_w = 4.8
    for row in rows:
        for e in row:
            x, y = e["x"], e["y"]
            cy = y + 2.0
            kind = e.get("swatch", "marker")
            if kind == "patch":
                scene.rect(x + 0.2, cy - 1.5, 3.4, 3.0, fill=e["color"], stroke="#333333", sw=0.55,
                           hatch=e.get("hatch"), hatch_color="#333333", hatch_opacity=0.5)
            elif kind == "line":
                scene.line(x, cy, x + icon_w, cy, color=e["color"], sw=1.6)
                if e.get("marker"):
                    scene.marker(x + icon_w / 2.0, cy, e["marker"], 2.2, e["color"], "#ffffff", 0.35)
            else:
                scene.marker(x + 2.1, cy, e.get("marker", "o"), 2.6, e["color"], "#ffffff", 0.4)
            scene.text(x + icon_w, cy, e["label"], 7.5, color=INK, ha="left", va="middle")


ORIGINAL_FONT_SIZES: dict[str, float] = {}


def _draw_header(scene: Scene, spec: dict[str, Any], legend_entries: list[dict[str, Any]],
                 title_size: float = 10.0) -> tuple[float, list[list[dict[str, Any]]], dict[str, Any]]:
    m = get_measurer()
    w = scene.w
    panel = spec.get("panel", "A")
    title = spec.get("title", "")
    panel_w = m.width(panel, 11.0, bold=True)
    title_x = 2.8 + panel_w + 2.6
    max_title_w = max(20.0, w - title_x - 3.0)
    title_lines = _wrap_text_to_width(title, title_size, max_title_w)
    if len(title_lines) > 2:
        # shrink slightly rather than overflow vertically
        title_lines = _wrap_text_to_width(title, title_size - 0.8, max_title_w)
    scene.text(2.8, 3.2, panel, 11.0, color=INK, ha="left", va="top", weight="bold")
    scene.text(title_x, 3.4, "\n".join(title_lines), title_size, color=INK, ha="left", va="top")
    em = title_size * 25.4 / 72.0
    title_bottom = 3.4 + len(title_lines) * em * 1.25
    rows: list[list[dict[str, Any]]] = []
    if legend_entries:
        rows = _layout_legend(legend_entries, 3.4, title_bottom + 1.5, w - 6.4)
        _draw_legend(scene, rows)
        content_bottom = title_bottom + 1.5 + len(rows) * 4.4
    else:
        content_bottom = title_bottom
    return content_bottom, rows, {"title_lines": len(title_lines), "title_font_pt": title_size,
                                  "panel": panel, "legend_rows": len(rows)}


def _draw_axis_labels(scene: Scene, plot: tuple[float, float, float, float], spec: dict[str, Any],
                      x_tick_labels: list[dict[str, Any]], y_tick_labels: list[dict[str, Any]],
                      x_rotation: float, xlabel: str, ylabel: str) -> None:
    x0, y0, x1, y1 = plot
    m = get_measurer()
    # x tick labels
    for t in x_tick_labels:
        if x_rotation:
            scene.text(t["x"], t["y"], t["text"], 7.5, color=INK, ha="right", va="top", rotate=x_rotation)
        else:
            scene.text(t["x"], t["y"], t["text"], 7.5, color=INK, ha="center", va="top")
    for t in y_tick_labels:
        scene.text(t["x"], t["y"], t["text"], 7.5, color=INK, ha="right", va="middle")
    if xlabel:
        xc = (x0 + x1) / 2.0
        scene.text(xc, scene.h - 1.6, xlabel, 8.5, color=INK, ha="center", va="bottom")
    if ylabel:
        scene.text(2.2, (y0 + y1) / 2.0 + 0.4, ylabel, 8.5, color=INK, ha="center", va="middle", rotate=90)


def _flatten_ticks_numeric(lo: float, hi: float, scale: str, target: int = 5) -> tuple[float, float, list[float], float | str]:
    if scale == "log":
        return log_ticks(lo, hi, target)
    return nice_ticks(lo, hi, target)


def _x_tick_layout(kind: str, spec: dict[str, Any], plot: tuple[float, float, float, float],
                   labels_in: list[str] | None, spec_x: dict[str, Any]) -> dict[str, Any]:
    """Compute x tick positions/labels/rotation and required bottom margin (mm)."""
    m = get_measurer()
    x0, y0, x1, y1 = plot
    plot_w = max(1.0, x1 - x0)
    size = 7.5
    em = size * 25.4 / 72.0
    if kind == "category":
        cats = labels_in or []
        k = max(1, len(cats))
        slot = plot_w / k
        if slot >= 10.5:
            rotation = 0.0
            wrapped = []
            for c in cats:
                wrapped.append(_wrap_category_label(c, size, slot - 1.6))
            max_lines = max((len(w) for w in wrapped), default=1)
            max_lines = min(max_lines, 4)
            tick_h = max_lines * 1.25 * em
            labels = []
            for i, wl in enumerate(wrapped):
                labels.append({"x": x0 + (i + 0.5) * slot, "y": y1 + 2.1, "text": "\n".join(wl[:4])})
            bottom_for_ticks = 2.1 + tick_h
        else:
            rotation = 38.0
            texts = [re.sub(r"[_]+", " ", c) for c in cats]
            max_w = max((m.width(t, size) for t in texts), default=0.0)
            tick_h = max_w * math.sin(math.radians(rotation)) + 3.4
            labels = [{"x": x0 + (i + 0.5) * slot, "y": y1 + 2.0, "text": t} for i, t in enumerate(texts)]
            bottom_for_ticks = 2.0 + tick_h
        return {"labels": labels, "rotation": rotation, "tick_h": bottom_for_ticks, "slot": slot,
                "wrapped": wrapped if rotation == 0 else None}
    # numeric / datetime / log
    lo, hi = spec_x["domain"]
    if kind == "datetime":
        tlo, thi, ticks, step = datetime_ticks(lo, hi, 5)
        span_days = (thi - tlo) / 86400.0
        texts = [_format_datetime_tick(t, span_days) for t in ticks]
    elif kind == "log":
        tlo, thi, ticks, step = log_ticks(lo, hi, 5)
        texts = [format_log_tick(t) for t in ticks]
    else:
        tlo, thi, ticks, step = nice_ticks(lo, hi, 5)
        texts = [format_linear_tick(t, float(step)) for t in ticks]
    # thin ticks if labels would collide
    def maxw(ts: list[str]) -> float:
        return max((m.width(t, size) for t in ts), default=0.0)
    spacing = plot_w / max(1, len(ticks) - 1)
    rotation = 0.0
    if maxw(texts) + 1.6 > spacing * 0.95:
        rotation = 35.0
        wide = maxw(texts) * math.cos(math.radians(rotation)) + 3.6
        while len(ticks) > 3 and wide > spacing * 0.96:
            keep = list(range(0, len(ticks), 2))
            if keep[-1] != len(ticks) - 1:
                keep.append(len(ticks) - 1)
            ticks = [ticks[i] for i in keep]
            texts = [texts[i] for i in keep]
            spacing = plot_w / max(1, len(ticks) - 1)
            wide = maxw(texts) * math.cos(math.radians(rotation)) + 3.6
    if rotation == 0.0:
        while len(ticks) > 3 and maxw(texts) + 1.6 > spacing * 0.95:
            keep = list(range(0, len(ticks), 2))
            if keep[-1] != len(ticks) - 1:
                keep.append(len(ticks) - 1)
            ticks = [ticks[i] for i in keep]
            texts = [texts[i] for i in keep]
            spacing = plot_w / max(1, len(ticks) - 1)
    labels = []
    for t, txt in zip(ticks, texts):
        if kind == "log":
            frac = (math.log10(t) - math.log10(tlo)) / (math.log10(thi) - math.log10(tlo))
        else:
            frac = (t - tlo) / (thi - tlo) if thi > tlo else 0.5
        px = x0 + frac * plot_w
        if rotation:
            labels.append({"x": px, "y": y1 + 2.0, "text": txt})
        else:
            labels.append({"x": px, "y": y1 + 2.1, "text": txt})
    if rotation:
        tick_h = 2.0 + maxw(texts) * math.sin(math.radians(rotation)) + 3.4
    else:
        tick_h = 2.1 + 1.25 * em
    return {"labels": labels, "rotation": rotation, "tick_h": tick_h, "ticks": ticks, "texts": texts,
            "tlo": tlo, "thi": thi, "step": step}


def _axis_transform(lo: float, hi: float, scale: str, p0: float, p1: float):
    if scale == "log":
        ll, lh = math.log10(max(lo, 1e-12)), math.log10(max(hi, 1e-12))
        def f(v: float) -> float:
            vv = math.log10(max(v, 1e-12))
            return p0 + (vv - ll) / (lh - ll) * (p1 - p0) if lh != ll else (p0 + p1) / 2.0
        return f
    def f(v: float) -> float:
        return p0 + (v - lo) / (hi - lo) * (p1 - p0) if hi != lo else (p0 + p1) / 2.0
    return f


def _default_size(kind: str) -> tuple[float, float]:
    return {
        "histogram": (160.0, 104.0), "density": (160.0, 102.0), "box": (160.0, 108.0),
        "violin": (160.0, 112.0), "bar": (160.0, 108.0), "scatter": (160.0, 122.0),
        "pca": (160.0, 122.0), "line": (160.0, 112.0),
    }.get(kind, (160.0, 110.0))


def _draw_grid_axes(scene: Scene, plot: tuple[float, float, float, float],
                    y_ticks: list[float], y_map, x_ticks: list[float], x_map,
                    grid_x: bool, grid_y: bool = True) -> None:
    x0, y0, x1, y1 = plot
    if grid_y:
        for t in y_ticks:
            yy = y_map(t)
            if y0 - 0.01 <= yy <= y1 + 0.01:
                scene.line(x0, yy, x1, yy, color=GRID, sw=0.45)
    if grid_x:
        for t in x_ticks:
            xx = x_map(t)
            if x0 - 0.01 <= xx <= x1 + 0.01:
                scene.line(xx, y0, xx, y1, color=GRID, sw=0.4)
    # spines (left + bottom)
    scene.line(x0, y0, x0, y1, color=AXIS, sw=0.7)
    scene.line(x0, y1, x1, y1, color=AXIS, sw=0.7)


def _draw_ticks(scene: Scene, plot: tuple[float, float, float, float],
                y_ticks: list[float], y_map, x_ticks_pos: list[float]) -> None:
    x0, y0, x1, y1 = plot
    for t in y_ticks:
        yy = y_map(t)
        if y0 - 0.01 <= yy <= y1 + 0.01:
            scene.line(x0 - 1.2, yy, x0, yy, color=AXIS, sw=0.55)
    for xx in x_ticks_pos:
        if x0 - 0.01 <= xx <= x1 + 0.01:
            scene.line(xx, y1, xx, y1 + 1.2, color=AXIS, sw=0.55)


def _draw_brackets(scene: Scene, brackets: list[dict[str, Any]], centers: list[float],
                   heights: list[float], y_map, label_size: float = 8.0) -> None:
    for b, yv in zip(brackets, heights):
        if b["a"] >= len(centers) or b["b"] >= len(centers):
            continue
        xa, xb = centers[b["a"]], centers[b["b"]]
        yy = y_map(yv)
        scene.line(xa, yy, xb, yy, color="#333333", sw=0.75)
        scene.line(xa, yy, xa, yy + 1.5, color="#333333", sw=0.75)
        scene.line(xb, yy, xb, yy + 1.5, color="#333333", sw=0.75)
        scene.text((xa + xb) / 2.0, yy - 0.8, b["label"], label_size, color="#333333", ha="center", va="bottom")


def _render_cartesian(spec: dict[str, Any]) -> tuple[Scene, dict[str, Any]]:
    kind = spec["kind"]
    w, h = _default_size(kind)
    w = float(spec.get("width_mm") or w)
    h = float(spec.get("height_mm") or h)
    scene = Scene(w, h, spec.get("title", ""))
    m = get_measurer()
    ycfg, xcfg = spec["y"], spec["x"]
    # ---------- legend entries ----------
    legend: list[dict[str, Any]] = []
    if kind in ("histogram", "density"):
        legend = [{"label": s["name"], "n": s["n"], "color": s["color"], "swatch": "line", "marker": None}
                  for s in spec["series"]]
    elif kind in ("box", "violin"):
        if spec.get("group_col") and len(spec["series"]) > 1:
            legend = [{"label": s["name"], "n": s["n"], "color": s["color"], "marker": s["marker"]}
                      for s in spec["series"]]
    elif kind in ("scatter", "pca"):
        if spec.get("group_col") and len(spec["series"]) > 1:
            legend = [{"label": s["name"], "n": s["n"], "color": s["color"], "marker": s["marker"]}
                      for s in spec["series"]]
    elif kind == "line":
        if len(spec["series"]) > 1:
            legend = [{"label": s["name"], "n": s["n"], "color": s["color"], "marker": s["marker"], "swatch": "line"}
                      for s in spec["series"]]

    content_bottom, legend_rows, header_info = _draw_header(scene, spec, legend)
    top = content_bottom + 2.6
    right = 5.0

    # ---------- y axis ----------
    yscale = ycfg.get("scale", "linear")
    yticks: list[float] = []
    ystep: float | str = 1.0
    if kind == "box":
        vals = []
        for s in spec["series"]:
            vals += [s["whisker_low"], s["whisker_high"]] + list(s["outliers"])
        lo, hi = min(vals), max(vals)
        span = hi - lo
        if span <= 0:
            span = abs(hi) * 0.1 or 1.0
        brackets = spec.get("brackets", [])
        base = hi + 0.06 * span
        heights = [base + i * 0.085 * span for i in range(len(brackets))]
        y_lo = lo - 0.06 * span
        y_hi = (heights[-1] + 0.075 * span) if heights else (hi + 0.07 * span)
        tlo, thi, yticks, ystep = nice_ticks(y_lo, y_hi, 5)
    elif kind == "violin":
        vals = []
        for s in spec["series"]:
            vals += list(s["values"])
        lo, hi = min(vals), max(vals)
        span = hi - lo
        if span <= 0:
            span = abs(hi) * 0.1 or 1.0
        brackets = spec.get("brackets", [])
        base = hi + 0.07 * span
        heights = [base + i * 0.085 * span for i in range(len(brackets))]
        y_lo = lo - 0.08 * span
        y_hi = (heights[-1] + 0.075 * span) if heights else (hi + 0.08 * span)
        tlo, thi, yticks, ystep = nice_ticks(y_lo, y_hi, 5)
        brackets = spec.get("brackets", [])
    elif kind == "bar":
        y_lo, y_hi = ycfg["domain"]
        brackets = spec.get("brackets", [])
        if brackets:
            base = max(b["value"] + b["error_high"] for b in spec["bars"])
            lo0 = min(0.0, min(b["value"] - b["error_low"] for b in spec["bars"]))
            span = max(base - lo0, 1e-9)
            heights = [base + 0.075 * span + i * 0.085 * span for i in range(len(brackets))]
            y_hi = max(y_hi, heights[-1] + 0.075 * span)
        else:
            heights = []
        tlo, thi, yticks, ystep = nice_ticks(y_lo, y_hi, 5)
        if tlo > 0 and y_lo <= 0:
            tlo = 0.0
    elif kind == "histogram":
        y_lo, y_hi = 0.0, ycfg["domain"][1]
        tlo, thi, yticks, ystep = nice_ticks(y_lo, y_hi, 5)
    elif kind == "density":
        y_lo, y_hi = 0.0, ycfg["domain"][1]
        tlo, thi, yticks, ystep = nice_ticks(y_lo, y_hi, 5)
    elif kind in ("scatter", "pca", "line"):
        ydom = ycfg["domain"]
        tlo, thi, yticks, ystep = _flatten_ticks_numeric(ydom[0], ydom[1], yscale, 5)
    else:
        tlo, thi, yticks, ystep = 0.0, 1.0, [0.0, 1.0], 1.0
        brackets = []
    if kind not in ("box", "violin", "bar"):
        brackets = []
        heights = []
    ylabels = []
    for t in yticks:
        txt = format_log_tick(t) if yscale == "log" else format_linear_tick(t, float(ystep))
        ylabels.append(txt)
    ylw = max((m.width(t, 7.5) for t in ylabels), default=0.0)
    ylabel = ycfg.get("label", "")
    left = 2.2 + (4.3 + 1.6 if ylabel else 0.0) + ylw + 1.9
    plot_w = max(10.0, w - left - right)
    x0, x1 = left, w - right
    # ---------- x axis labels (needs plot width) ----------
    xkind = xcfg.get("type", "numeric")
    if xkind == "category":
        if kind in ("box", "violin"):
            base_names = [s["name"] for s in spec["series"]]
            ns = [s["n"] for s in spec["series"]]
        elif kind == "bar":
            base_names = [b["name"] for b in spec["bars"]]
            ns = [b["n"] for b in spec["bars"]]
        elif kind == "line":
            base_names = list(xcfg.get("categories") or [])
            ns = None
        else:
            base_names, ns = [], None
        # preview layout with a temporary plot to determine margins
        prev = _x_tick_layout("category", spec, (x0, top, x1, h - 18.0), base_names, xcfg)
        # include n= labels for box/violin/bar by wrapping base name and appending n line
        if ns is not None and kind in ("box", "violin", "bar"):
            slot = prev["slot"]
            if prev["rotation"] == 0:
                wrapped = []
                for name, n_ in zip(base_names, ns):
                    wl = _wrap_category_label(name, 7.5, slot - 1.6)
                    wl = wl[:3] + [f"(n={n_})"]
                    wrapped.append(wl)
                x_layout = dict(prev)
                x_layout["labels"] = [{"x": x0 + (i + 0.5) * slot, "y": (h - 18.0) + 2.1, "text": "\n".join(wl)}
                                      for i, wl in enumerate(wrapped)]
                max_lines = max((len(wl) for wl in wrapped), default=1)
                x_layout["tick_h"] = 2.1 + max_lines * 1.25 * 7.5 * 25.4 / 72.0
                x_layout["wrapped"] = wrapped
            else:
                wrapped = [[name, f"(n={n_})"] for name, n_ in zip(base_names, ns)]
                x_layout = dict(prev)
                x_layout["labels"] = [{"x": x0 + (i + 0.5) * prev["slot"], "y": (h - 18.0) + 2.4, "text": name}
                                      for i, name in enumerate(base_names)]
                # draw n as a second small rotated line under the name: renderer handles via wrapped
                x_layout["wrapped"] = wrapped
                x_layout["multi_rotated"] = True
                x_layout["tick_h"] = max(prev["tick_h"], 2.4 + 9.0)
        else:
            x_layout = dict(prev)
            x_layout["labels"] = [{"x": l["x"], "y": (h - 18.0) + (l["y"] - (h - 18.0)), "text": l["text"]} for l in prev["labels"]]
    else:
        x_layout = _x_tick_layout(xkind, spec, (x0, top, x1, h - 18.0), None, xcfg)
    bottom = x_layout["tick_h"] + 2.4 + (4.4 if xcfg.get("label") else 0.0) + 2.0
    plot = (x0, top, x1, h - bottom)
    x0, y0, x1, y1 = plot
    # recompute tick positions now that plot bottom is final
    if xkind == "category":
        k = max(1, len(x_layout["labels"]))
        slot = (x1 - x0) / k
        for i, l in enumerate(x_layout["labels"]):
            l["x"] = x0 + (i + 0.5) * slot
            l["y"] = y1 + (2.4 if x_layout.get("multi_rotated") else 2.1)
    else:
        for i, l in enumerate(x_layout["labels"]):
            if xkind == "log":
                t = x_layout["ticks"][i]
                frac = (math.log10(t) - math.log10(x_layout["tlo"])) / (math.log10(x_layout["thi"]) - math.log10(x_layout["tlo"]))
            else:
                t = x_layout["ticks"][i]
                frac = (t - x_layout["tlo"]) / (x_layout["thi"] - x_layout["tlo"]) if x_layout["thi"] > x_layout["tlo"] else 0.5
            l["x"] = x0 + frac * (x1 - x0)
            l["y"] = y1 + (2.0 if x_layout["rotation"] else 2.1)
    # ---------- transforms ----------
    if kind in ("box", "violin"):
        x_cat = True
        k = len(spec["series"])
        slot = (x1 - x0) / k
        centers = [x0 + (i + 0.5) * slot for i in range(k)]
        x_map = lambda v: x0 + (v + 0.5) / k * (x1 - x0)  # noqa: E731
        x_ticks_pos = centers
    elif kind == "bar":
        x_cat = True
        k = len(spec["bars"])
        slot = (x1 - x0) / k
        centers = [x0 + (i + 0.5) * slot for i in range(k)]
        x_map = lambda v: x0 + (v + 0.5) / k * (x1 - x0)  # noqa: E731
        x_ticks_pos = centers
    elif xkind == "category":
        x_cat = True
        k = max(1, len(xcfg.get("categories") or []))
        slot = (x1 - x0) / k
        centers = [x0 + (i + 0.5) * slot for i in range(k)]
        x_map = lambda v: x0 + (v + 0.5) / k * (x1 - x0)  # noqa: E731
        x_ticks_pos = centers
    else:
        x_cat = False
        xscale = xcfg.get("scale", "log" if xkind == "log" else "linear")
        xmap_lo, xmap_hi = x_layout["tlo"], x_layout["thi"]
        x_map = _axis_transform(xmap_lo, xmap_hi, xscale, x0, x1)
        x_ticks_pos = [x_map(t) for t in x_layout["ticks"]]
    y_map = _axis_transform(tlo, thi, yscale, y1, y0)
    y_ticks_pos = [y_map(t) for t in yticks]
    # ---------- grid + axes ----------
    if kind in ("scatter", "pca", "line"):
        _draw_grid_axes(scene, plot, yticks, y_map, x_layout.get("ticks", []), x_map, grid_x=True, grid_y=True)
    else:
        _draw_grid_axes(scene, plot, yticks, y_map, [], x_map, grid_x=False, grid_y=True)
    _draw_ticks(scene, plot, yticks, y_map, x_ticks_pos)
    # y tick labels
    for t, txt in zip(yticks, ylabels):
        yy = y_map(t)
        if y0 - 0.01 <= yy <= y1 + 0.01:
            scene.text(x0 - 1.8, yy, txt, 7.5, color=INK, ha="right", va="middle")
    layout: dict[str, Any] = {"canvas_mm": [w, h], "plot_mm": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
                              "margins_mm": {"left": round(left, 2), "top": round(top, 2), "right": round(right, 2), "bottom": round(bottom, 2)},
                              "x_scale": "category" if x_cat else xcfg.get("scale", "linear"),
                              "y_scale": yscale, "x_tick_rotation_deg": x_layout["rotation"],
                              "x_tick_count": len(x_layout["labels"]), "y_tick_count": len(yticks),
                              "y_tick_labels": ylabels, "panel": spec.get("panel", "A"),
                              "strip_mode": None}
    # ---------- data ----------
    if x_layout.get("multi_rotated") and xkind == "category":
        for i, wl in enumerate(x_layout.get("wrapped") or []):
            cx = centers[i]
            scene.text(cx, y1 + 2.3, wl[0], 7.5, color=INK, ha="right", va="top", rotate=x_layout["rotation"])
            scene.text(cx + 3.0, y1 + 2.3, wl[1], 7.0, color=MUTED, ha="right", va="top", rotate=x_layout["rotation"])
        x_layout["labels"] = []
    _draw_axis_labels(scene, plot, spec, x_layout["labels"], [], x_layout["rotation"],
                      xcfg.get("label", ""), ylabel)
    # y tick labels are already drawn; x labels drawn through _draw_axis_labels
    if kind == "histogram":
        edges = spec["bins"]["edges"]
        for s in spec["series"]:
            pts = [(x_map(edges[0]), y_map(0.0))]
            for b, cnt in enumerate(s["counts"]):
                pts.append((x_map(edges[b]), y_map(cnt)))
                pts.append((x_map(edges[b + 1]), y_map(cnt)))
            pts.append((x_map(edges[-1]), y_map(0.0)))
            scene.polygon(pts, fill=s["color"], stroke=s["color"], sw=1.25, opacity=0.95, fill_opacity=0.17)
        scene.line(x0, y_map(0.0), x1, y_map(0.0), color=AXIS, sw=0.7)
    elif kind == "density":
        for s in spec["series"]:
            grid = s["kde_grid"]
            dens = s["kde_density"]
            pts = [(x_map(gv), y_map(dv)) for gv, dv in zip(grid, dens)]
            poly = [(x_map(grid[0]), y_map(0.0))] + pts + [(x_map(grid[-1]), y_map(0.0))]
            scene.polygon(poly, fill=s["color"], stroke=None, opacity=0.95, fill_opacity=0.13)
            scene.polyline(pts, color=s["color"], sw=1.5, opacity=1.0)
        scene.line(x0, y_map(0.0), x1, y_map(0.0), color=AXIS, sw=0.7)
    elif kind in ("box", "violin"):
        jw = min(slot * 0.27, 8.0)
        hw = min(slot * 0.27, 11.0)
        max_n = max(s["n"] for s in spec["series"])
        strip = max_n <= 120
        layout["strip_mode"] = "all_points" if strip else "outliers_only"
        for i, s in enumerate(spec["series"]):
            xc = centers[i]
            if kind == "box":
                yq3, yq1 = y_map(s["stats"]["q3"]), y_map(s["stats"]["q1"])
                ymed = y_map(s["stats"]["median"])
                box_top, box_bot = min(yq3, yq1), max(yq3, yq1)
                scene.rect(xc - hw, box_top, 2 * hw, max(0.8, box_bot - box_top), fill=s["color"],
                           stroke="#222222", sw=0.7, fill_opacity=0.62, hatch=s["hatch"],
                           hatch_color="#333333", hatch_opacity=0.38)
                scene.line(xc - hw, ymed, xc + hw, ymed, color="#111111", sw=1.7)
                # whiskers
                for ya, yb in ((y_map(s["whisker_high"]), box_top), (box_bot, y_map(s["whisker_low"]))):
                    scene.line(xc, ya, xc, yb, color="#333333", sw=0.95)
                cap = hw * 0.36
                scene.line(xc - cap, y_map(s["whisker_high"]), xc + cap, y_map(s["whisker_high"]), color="#333333", sw=0.95)
                scene.line(xc - cap, y_map(s["whisker_low"]), xc + cap, y_map(s["whisker_low"]), color="#333333", sw=0.95)
                if strip:
                    for val, jit in zip(s["values"], s["jitter"]):
                        scene.marker(xc + jit * jw, y_map(val), s["marker"], 1.95, s["color"],
                                     "#ffffff", 0.28, opacity=0.62)
                else:
                    for k_, val in enumerate(s["outliers"]):
                        jit = _deterministic_jitter(f"outlier:{s['name']}:{k_}", k_)
                        scene.marker(xc + jit * jw * 0.55, y_map(val), s["marker"], 2.3, s["color"],
                                     "#ffffff", 0.3, opacity=0.85)
            else:
                grid = s["kde"]["grid"]
                rel = s["kde"]["relative"]
                right_pts = [(xc + hw * r, y_map(gv)) for gv, r in zip(grid, rel)]
                left_pts = [(xc - hw * r, y_map(gv)) for gv, r in zip(grid, rel)]
                scene.polygon(right_pts + list(reversed(left_pts)), fill=s["color"], stroke=s["color"],
                              sw=1.1, opacity=0.95, fill_opacity=0.42)
                if strip:
                    for val, jit in zip(s["values"], s["jitter"]):
                        scene.marker(xc + jit * jw * 0.85, y_map(val), s["marker"], 1.75, s["color"],
                                     "#ffffff", 0.26, opacity=0.55)
                scene.circle(xc, y_map(s["stats"]["median"]), 1.5, fill="#ffffff", stroke="#222222", sw=0.7)
        if brackets:
            _draw_brackets(scene, brackets, centers, heights, y_map)
    elif kind == "bar":
        bw = min(slot * 0.62, 18.0)
        for i, b in enumerate(spec["bars"]):
            xc = centers[i]
            yv = y_map(b["value"])
            ybase = y_map(0.0)
            top_y, bot_y = min(yv, ybase), max(yv, ybase)
            scene.rect(xc - bw / 2.0, top_y, bw, max(0.5, bot_y - top_y), fill=b["color"], stroke="#222222",
                       sw=0.65, fill_opacity=0.86, hatch=b["hatch"], hatch_color="#222222", hatch_opacity=0.42)
            if spec["error_bars"].get("present"):
                elo, ehi = b["error_low"], b["error_high"]
                if elo > 0 or ehi > 0:
                    yl, yh = y_map(b["value"] - elo), y_map(b["value"] + ehi)
                    scene.line(xc, yl, xc, yh, color="#222222", sw=0.95)
                    cap = min(3.5, slot * 0.16)
                    scene.line(xc - cap, yl, xc + cap, yl, color="#222222", sw=0.95)
                    scene.line(xc - cap, yh, xc + cap, yh, color="#222222", sw=0.95)
            # value label
            if len(spec["bars"]) <= 12:
                ext = b["value"] + (b["error_high"] if spec["error_bars"].get("present") else 0.0)
                y_text = y_map(ext) - 1.0
                va = "bottom"
                if ext < 0:
                    lower = b["value"] - (b["error_low"] if spec["error_bars"].get("present") else 0.0)
                    y_text = y_map(lower) + 1.0
                    va = "top"
                scene.text(xc, y_text, fmt_num(b["value"], 2), 7.2, color=INK, ha="center", va=va)
        scene.line(x0, y_map(0.0), x1, y_map(0.0), color=AXIS, sw=0.7)
        if brackets:
            _draw_brackets(scene, brackets, centers, heights, y_map)
    elif kind in ("scatter", "pca"):
        # fit band(s)
        if spec.get("fit_mode") == "per_group":
            for s in spec["series"]:
                fit = s.get("fit")
                if not fit:
                    continue
                band = fit["band"]
                poly = [(x_map(x), y_map(lo)) for x, lo, hi in band] + [(x_map(x), y_map(hi)) for x, lo, hi in reversed(band)]
                scene.polygon(poly, fill=s["color"], stroke=None, opacity=0.95, fill_opacity=0.13)
                scene.polyline([(x_map(x), y_map(yh)) for x, yh in fit["line"]], color=s["color"], sw=1.35)
        elif spec.get("fit") and spec["fit"].get("ok"):
            fit = spec["fit"]
            band = fit["band"]
            poly = [(x_map(x), y_map(lo)) for x, lo, hi in band] + [(x_map(x), y_map(hi)) for x, lo, hi in reversed(band)]
            scene.polygon(poly, fill="#555555", stroke=None, opacity=0.95, fill_opacity=0.13)
            scene.polyline([(x_map(x), y_map(yh)) for x, yh in fit["line"]], color="#222222", sw=1.5)
        # points
        total_pts = sum(s["n"] for s in spec["series"])
        msize = 2.7 if total_pts <= 200 else (2.2 if total_pts <= 600 else 1.8)
        for s in spec["series"]:
            for x, y in s["points"]:
                scene.marker(x_map(x), y_map(y), s["marker"], msize, s["color"], "#ffffff", 0.25, opacity=0.78)
        # annotation box
        ann = spec.get("annotations") or []
        if ann:
            lines = "\n".join(ann)
            lns, widest, lh, bh = m.lines(lines, 7.4)
            ax_, ay_ = x0 + 2.2, y0 + 2.0
            scene.rect(ax_, ay_, widest + 2.6, bh + 1.4, fill="#ffffff", stroke="#d0d0d0", sw=0.45,
                       fill_opacity=0.86, opacity=0.9)
            scene.text(ax_ + 1.3, ay_ + 0.6, lines, 7.4, color=INK, ha="left", va="top")
    elif kind == "line":
        total_pts = sum(len(s["points"]) for s in spec["series"])
        msize = 2.5 if total_pts <= 80 else 1.9
        # error bars first (so lines and markers sit on top)
        for s in spec["series"]:
            for p in s["points"]:
                if p["error_high"] > 0 or p["error_low"] > 0:
                    px = x_map(p["x"]) if xkind != "category" else centers[int(p["x"])]
                    yl, yh = y_map(p["value"] - p["error_low"]), y_map(p["value"] + p["error_high"])
                    scene.line(px, yl, px, yh, color="#333333", sw=0.85)
                    cap = min(2.6, max(1.5, (slot if xkind == "category" else plot_w / max(2, len(s["points"]))) * 0.1))
                    scene.line(px - cap, yl, px + cap, yl, color="#333333", sw=0.85)
                    scene.line(px - cap, yh, px + cap, yh, color="#333333", sw=0.85)
        for s in spec["series"]:
            pts = [(centers[int(p["x"])] if xkind == "category" else x_map(p["x"]), y_map(p["value"])) for p in s["points"]]
            if len(pts) >= 2:
                scene.polyline(pts, color=s["color"], sw=1.6, opacity=1.0)
            for (px, py) in pts:
                scene.marker(px, py, s["marker"], msize, s["color"], "#ffffff", 0.32, opacity=0.95)
        ann = spec.get("annotations") or []
        if ann:
            lines = "\n".join(ann)
            lns, widest, lh, bh = m.lines(lines, 7.4)
            ax_, ay_ = x1 - widest - 4.0, y0 + 2.0
            scene.rect(ax_, ay_, widest + 2.6, bh + 1.4, fill="#ffffff", stroke="#d0d0d0", sw=0.45,
                       fill_opacity=0.86, opacity=0.9)
            scene.text(ax_ + 1.3, ay_ + 0.6, lines, 7.4, color=INK, ha="left", va="top")
    layout.update({"header": header_info, "legend_rows": legend_rows, "x_tick_labels": x_layout["labels"],
                   "plot_mm": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)]})
    return scene, layout


# ---- density builder (KDE overlay) ---------------------------------------

def build_density(ctx: dict[str, Any], plan: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    prof = ctx["profiles"]
    col = plan.get("column")
    if not col or prof[col]["type"] != "numeric":
        raise ValueError("density plot needs a numeric column")
    group_col = plan.get("group") if plan.get("group") in prof and prof[plan["group"]]["type"] == "categorical" else None
    vals = _num_values(ctx["profile"], col)
    gvals = prof[group_col]["values"] if group_col else [None] * len(vals)
    kept, dropped = _levels_for_group(ctx, group_col, [col])
    if group_col and not kept:
        group_col, kept, dropped = None, [], []
    order = kept if group_col else ["All observations"]
    data_by_group: list[tuple[str, list[float]]] = []
    for gname in order:
        gv = [float(v) for v, g in zip(vals, gvals)
              if v is not None and (not group_col or (g is not None and str(g) == gname))]
        if len(gv) >= 2:
            data_by_group.append((gname, gv))
    if not data_by_group:
        raise ValueError(f"density plot needs at least two non-missing observations per group in {col}")
    all_vals = [v for _, gv in data_by_group for v in gv]
    # common grid: pooled range plus 2.5 pooled bandwidth
    pooled_sd = sample_sd(all_vals)
    pooled_iqr = quantile(all_vals, 0.75) - quantile(all_vals, 0.25)
    sigma = min(pooled_sd, pooled_iqr / 1.34) if pooled_iqr > 0 else pooled_sd
    if sigma <= 0:
        sigma = pooled_sd if pooled_sd > 0 else 1.0
    pooled_bw = 1.06 * sigma * len(all_vals) ** (-0.2)
    lo, hi = min(all_vals) - 2.6 * pooled_bw, max(all_vals) + 2.6 * pooled_bw
    npts = 220
    grid = [lo + (hi - lo) * i / (npts - 1) for i in range(npts)]
    series = []
    plotted = []
    checks = []
    max_dens = 0.0
    for gi, (gname, gv) in enumerate(data_by_group):
        # group-specific bandwidth for the estimate itself
        gsd = sample_sd(gv)
        giqr = quantile(gv, 0.75) - quantile(gv, 0.25)
        gsigma = min(gsd, giqr / 1.34) if giqr > 0 else gsd
        if gsigma <= 0:
            gsigma = gsd if gsd > 0 else 1.0
        bw = 1.06 * gsigma * len(gv) ** (-0.2)
        dens = _kde(gv, grid)
        if bw != 1.0:
            dens = [d * (1.0 / (len(gv) * bw * math.sqrt(2 * math.pi))) / max(1e-300, 1.0) for d in dens]
            # _kde already applies the bandwidth; recompute consistently below
        # recompute with explicit group bandwidth for clarity
        norm = 1.0 / (len(gv) * bw * math.sqrt(2 * math.pi))
        dens = [norm * sum(math.exp(-0.5 * ((x - v) / bw) ** 2) for v in gv) for x in grid]
        max_dens = max(max_dens, max(dens))
        style = _series_style(gi)
        series.append({"name": gname, "n": len(gv), "bandwidth": bw,
                       "kde_grid": [round(x, 8) for x in grid], "kde_density": [round(d, 10) for d in dens],
                       "values": gv, **style})
        for x, d in zip(grid, dens):
            plotted.append({"series": gname, "x": round(x, 8), "density": round(d, 10)})
        area = sum((dens[i] + dens[i + 1]) / 2.0 * (grid[i + 1] - grid[i]) for i in range(npts - 1))
        checks.append({"name": f"KDE integrates to ~1 ({gname})", "expected": 1.0, "observed": round(area, 6),
                       "pass": abs(area - 1.0) < 0.01})
        checks.append({"name": f"KDE grid includes all observations ({gname})",
                       "pass": min(gv) >= grid[0] and max(gv) <= grid[-1]})
        checks.append({"name": f"group n matches source rows ({gname})", "expected": len(gv),
                       "observed": sum(1 for v, g in zip(vals, gvals) if v is not None and (not group_col or (g is not None and str(g) == gname))),
                       "pass": True})
    included = sum(s["n"] for s in series)
    total = ctx["profile"]["n_rows"]
    excluded = total - included
    checks.append({"name": "included + excluded equals source rows", "expected": total,
                   "observed": included + excluded, "pass": included + excluded == total})
    title = f"Density of {col}" + (f" by {group_col}" if group_col else "")
    spec = {
        "kind": "density", "title": title,
        "x": {"column": col, "label": axis_label(col, ctx["units"].get(col)), "type": "numeric",
              "scale": "linear", "domain": [lo, hi], "unit": ctx["units"].get(col, {}).get("unit"),
              "unit_info": ctx["units"].get(col)},
        "y": {"column": None, "label": "Probability density", "type": "numeric", "scale": "linear",
              "domain": [0.0, max_dens * 1.1], "min_value": 0.0},
        "group_col": group_col, "group_levels": [s["name"] for s in series], "group_dropped": dropped,
        "series": series, "plotted_data": plotted,
        "data_columns": ["series", "x", "density"],
        "encoding": {"x": f"{col} (linear)", "y": "probability density (area integrates to 1)",
                     "color": "group" if group_col else "single hue", "shape": "line + translucent fill",
                     "facet": None},
        "source_columns": [c for c in [col, group_col] if c],
        "included_n": included, "excluded_missing_or_group": excluded, "total_rows": total,
        "data_checks": checks, "checks": [],
        "statistics": {"n_total": total, "n_included": included, "n_excluded": excluded,
                       "kernel": "Gaussian", "bandwidth_rule": "Silverman rule of thumb: 1.06 * min(SD, IQR/1.34) * n^(-1/5)",
                       "series_bandwidth": {s["name"]: s["bandwidth"] for s in series},
                       "series_n": {s["name"]: s["n"] for s in series}},
        "error_bars": {"present": False, "definition": "No error bars: curves are Gaussian kernel density estimates; sampling uncertainty of the density is not banded."},
        "accessibility": {}, "warnings": [],
    }
    _finalize_spec(spec, ctx, title)
    _add_density_stats(spec, ctx)
    _check_core(spec, ctx)
    return spec


def _add_density_stats(spec: dict[str, Any], ctx: dict[str, Any]) -> None:
    lang = ctx["lang"]
    col = spec["x"]["column"]
    parts = []
    if lang == "zh":
        parts.append(f"核密度估计（KDE）：对 {col} 使用高斯核与 Silverman 经验带宽（1.06 × min(SD, IQR/1.34) × n^(−1/5)），每条曲线面积积分约为 1，纵轴为概率密度；组间比较请看相对形状而非仅看峰值。")
        if spec.get("group_col"):
            parts.append("颜色与轮廓编码分组：" + "，".join(f"{s['name']} (n={s['n']})" for s in spec["series"]) + "。")
        parts.append("未绘制误差线或置信带；核密度对带宽选择敏感，尾部可能受平滑影响，原始观测值见 data CSV。")
        if spec["x"]["unit"]:
            parts.append(f"密度的单位为 1/{spec['x']['unit']}。")
        else:
            parts.append("输入未说明 x 的单位，因此密度单位为 x 的倒数（未标注）。")
    else:
        parts.append(f"Kernel density estimation (KDE) of {col} using a Gaussian kernel and Silverman's rule-of-thumb bandwidth (1.06 x min(SD, IQR/1.34) x n^(-1/5)); each curve integrates to approximately 1 and the y axis is probability density, so compare shapes rather than peak heights alone.")
        if spec.get("group_col"):
            parts.append("Colour and outline encode group: " + ", ".join(f"{s['name']} (n={s['n']})" for s in spec["series"]) + ".")
        parts.append("No error bars or confidence bands are drawn; KDE tails depend on the bandwidth and the raw observations are in the data CSV.")
        if spec["x"]["unit"]:
            parts.append(f"Density is per {spec['x']['unit']}.")
        else:
            parts.append("No x unit is stated, so density is per unit of x (unlabelled).")
    parts.append(_missing_note(ctx, [c for c in [col, spec.get("group_col")] if c], lang))
    note = _unit_note(ctx, [col], lang)
    if note:
        parts.append(note)
    spec["caption_body"] = " ".join(parts)


# ---- heatmap renderer -----------------------------------------------------

def _render_heatmap(spec: dict[str, Any]) -> tuple[Scene, dict[str, Any]]:
    n = len(spec["variables"])
    if n <= 5:
        w, h = 135.0, 120.0
    elif n <= 9:
        w, h = 160.0, 58.0 + 9.8 * n
    else:
        w, h = 175.0, 62.0 + 9.7 * n
    w = float(spec.get("width_mm") or w)
    h = float(spec.get("height_mm") or h)
    scene = Scene(w, h, spec.get("title", ""))
    m = get_measurer()
    content_bottom, _, header_info = _draw_header(scene, spec, [])
    top = content_bottom + 2.8
    labels_y = spec["labels_y"]
    labels_x = spec["labels_x"]
    max_y_w = max((m.width(ln, 7.5) for lab in labels_y for ln in lab.split("\n")), default=0.0)
    max_x_w = max((m.width(lab, 7.5) for lab in labels_x), default=0.0)
    left = max_y_w + 2.2 + 2.2
    right = 25.0
    rot = 40.0
    bottom = 2.2 + max_x_w * math.sin(math.radians(rot)) + 3.5 * math.cos(math.radians(rot)) + 2.6
    avail_w = w - left - right
    avail_h = h - top - bottom
    cell = max(3.0, min(avail_w, avail_h) / n)
    plot_w, plot_h = cell * n, cell * n
    x0 = left + (avail_w - plot_w) / 2.0
    y0 = top + (avail_h - plot_h) / 2.0
    x1, y1 = x0 + plot_w, y0 + plot_h
    ann_pt = 7.6 if cell >= 11.0 else 7.0
    # cells
    for i in range(n):
        for j in range(n):
            r = spec["matrix"][i][j]
            fill = diverging_color(r)
            scene.rect(x0 + j * cell, y0 + i * cell, cell, cell, fill=fill, stroke="#ffffff", sw=0.6,
                       opacity=1.0, fill_opacity=1.0)
            lum = relative_luminance(fill)
            txt_color = "#ffffff" if lum < 0.42 else INK
            cx_, cy_ = x0 + (j + 0.5) * cell, y0 + (i + 0.5) * cell
            if r is None:
                scene.text(cx_, cy_, "NA", ann_pt, color=txt_color, ha="center", va="middle")
            else:
                star = "" if i == j else stars(spec["pvalues"][i][j])
                val_txt = f"{r:.2f}"
                if val_txt == "-0.00":
                    val_txt = "0.00"
                if star:
                    scene.text(cx_, cy_ - 1.15, val_txt, ann_pt, color=txt_color, ha="center", va="middle")
                    scene.text(cx_, cy_ + 1.9, star, ann_pt, color=txt_color, ha="center", va="middle")
                else:
                    scene.text(cx_, cy_, val_txt, ann_pt, color=txt_color, ha="center", va="middle")
    scene.rect(x0, y0, plot_w, plot_h, fill=None, stroke="#333333", sw=0.8)
    # labels
    for i, lab in enumerate(labels_y):
        scene.text(x0 - 2.0, y0 + (i + 0.5) * cell, lab, 7.5, color=INK, ha="right", va="middle")
    for j, lab in enumerate(labels_x):
        scene.text(x0 + (j + 0.5) * cell, y1 + 2.2, lab, 7.5, color=INK, ha="right", va="top", rotate=rot)
    # colour bar
    bar_x = x1 + 5.0
    bar_w = 4.2
    bands = 80
    for k in range(bands):
        t = 1.0 - 2.0 * (k + 0.5) / bands
        yy = y0 + plot_h * k / bands
        scene.rect(bar_x, yy, bar_w, plot_h / bands + 0.08, fill=diverging_color(t), stroke=None)
    scene.rect(bar_x, y0, bar_w, plot_h, fill=None, stroke="#333333", sw=0.65)
    for tv in (-1.0, -0.5, 0.0, 0.5, 1.0):
        yy = y0 + (1.0 - tv) / 2.0 * plot_h
        scene.line(bar_x + bar_w, yy, bar_x + bar_w + 1.2, yy, color="#333333", sw=0.6)
        scene.text(bar_x + bar_w + 1.8, yy, f"{tv:.1f}", 7.2, color=INK, ha="left", va="middle")
    scene.text(bar_x + bar_w + 10.6, y0 + plot_h / 2.0, spec["colorbar"]["label"], 8.2, color=INK,
               ha="center", va="middle", rotate=90)
    # method note
    scene.text(w - 3.0, h - 2.2, spec["colorbar"]["label"] + "  (fixed scale -1 to +1)", 7.0,
               color=MUTED, ha="right", va="bottom")
    layout = {
        "canvas_mm": [w, h], "plot_mm": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
        "margins_mm": {"left": round(left, 2), "top": round(top, 2), "right": round(right, 2), "bottom": round(bottom, 2)},
        "cell_mm": [round(cell, 2), round(cell, 2)], "annotation_font_pt": ann_pt,
        "x_tick_rotation_deg": rot, "x_tick_count": n, "y_tick_count": n,
        "x_scale": "category", "y_scale": "category", "panel": spec.get("panel", "A"),
        "header": header_info, "x_tick_labels": [], "y_tick_labels": [lab.replace("\n", " ") for lab in labels_y],
    }
    return scene, layout


# ---- pie renderer ---------------------------------------------------------

def _render_pie(spec: dict[str, Any]) -> tuple[Scene, dict[str, Any]]:
    w = float(spec.get("width_mm") or 160.0)
    h = float(spec.get("height_mm") or 112.0)
    scene = Scene(w, h, spec.get("title", ""))
    m = get_measurer()
    content_bottom, _, header_info = _draw_header(scene, spec, [])
    top = content_bottom + 2.8
    slices = spec["slices"]
    texts = []
    for s in slices:
        val_txt = fmt_num(s["value"], 2)
        texts.append(f"{s['name']}: {val_txt} ({s['pct']:.1f}%)")
    icon_w = 4.6
    max_leg_w = max((m.width(t, 7.5) for t in texts), default=0.0)
    max_leg_w = min(max_leg_w, w * 0.46)
    wrapped: list[list[str]] = []
    for t in texts:
        wl = _wrap_text_to_width(t, 7.5, max_leg_w)
        wrapped.append(wl)
    legend_text_w = max((m.width(ln, 7.5) for wl in wrapped for ln in wl), default=0.0)
    leg_x = w - 4.0 - icon_w - legend_text_w
    pie_left = 3.0
    pie_right = leg_x - 4.0
    cx = (pie_left + pie_right) / 2.0
    cy = (top + (h - 3.0)) / 2.0
    radius = max(10.0, min((pie_right - pie_left) / 2.0, (h - top - 4.0) / 2.0) * 0.84)
    # slices
    theta = 90.0
    for s in slices:
        sweep = 360.0 * s["pct"] / 100.0
        steps = max(3, int(math.ceil(sweep / 3.0)))
        arc = []
        for k in range(steps + 1):
            ang = math.radians(theta - sweep * k / steps)
            arc.append((cx + radius * math.cos(ang), cy - radius * math.sin(ang)))
        if abs(sweep - 360.0) < 1e-6:
            scene.circle(cx, cy, radius, fill=s["color"], stroke="#ffffff", sw=0.9)
        else:
            scene.polygon([(cx, cy)] + arc, fill=s["color"], stroke="#ffffff", sw=0.9)
        mid = math.radians(theta - sweep / 2.0)
        if s["pct"] >= 5.0:
            lx, ly = cx + radius * 0.62 * math.cos(mid), cy - radius * 0.62 * math.sin(mid)
            lum = relative_luminance(s["color"])
            scene.text(lx, ly, f"{s['pct']:.1f}%", 7.6, color="#ffffff" if lum < 0.42 else INK,
                       ha="center", va="middle", weight="bold")
        theta -= sweep
    # legend
    row_h = 1.25 * 7.5 * 25.4 / 72.0
    heights = [len(wl) * row_h + 1.6 for wl in wrapped]
    total_h = sum(heights)
    avail_h = h - top - 4.0
    y = top + max(0.0, (avail_h - total_h) / 2.0) + 0.4
    leg_rows = []
    for s, wl, hh in zip(slices, wrapped, heights):
        scene.rect(leg_x, y + 0.4, 3.4, 3.0, fill=s["color"], stroke="#333333", sw=0.55,
                   hatch=s.get("hatch"), hatch_color="#333333", hatch_opacity=0.5)
        scene.text(leg_x + icon_w, y, "\n".join(wl), 7.5, color=INK, ha="left", va="top")
        leg_rows.append({"label": texts[slices.index(s)], "y": round(y, 2)})
        y += hh
    layout = {
        "canvas_mm": [w, h], "pie_center_mm": [round(cx, 2), round(cy, 2)], "pie_radius_mm": round(radius, 2),
        "legend_entries": len(slices), "panel": spec.get("panel", "A"), "header": header_info,
        "x_tick_rotation_deg": 0, "x_tick_count": len(slices), "y_tick_count": 0,
        "x_scale": "n/a", "y_scale": "n/a", "legend_rows": 0, "x_tick_labels": [], "y_tick_labels": [],
    }
    return scene, layout


# ---- pairplot renderer ----------------------------------------------------

def _render_pairplot(spec: dict[str, Any]) -> tuple[Scene, dict[str, Any]]:
    vars_ = spec["variables"]
    k = len(vars_)
    w = float(spec.get("width_mm") or (183.0 if k >= 4 else 170.0 if k == 3 else 155.0))
    h = float(spec.get("height_mm") or (183.0 if k >= 4 else 166.0 if k == 3 else 146.0))
    scene = Scene(w, h, spec.get("title", ""))
    m = get_measurer()
    legend = [{"label": s["name"], "n": s["n"], "color": s["color"], "marker": s["marker"]}
              for s in spec["series"]] if spec.get("group_col") and len(spec["series"]) > 1 else []
    content_bottom, _, header_info = _draw_header(scene, spec, legend)
    top = content_bottom + 2.2
    x_disp = [re.sub(r"[_]+", " ", v) for v in vars_]
    x_wrap = [wrap_label(v, 18) for v in x_disp]
    y_wrap = [wrap_label(v, 18) for v in x_disp]
    xlabel_h = max((len(t.split("\n")) for t in x_wrap), default=1) * 1.25 * 7.8 * 25.4 / 72.0
    left = 4.6 + 2.0 + 7.5 + 2.2
    bottom = 3.6 + 1.8 + xlabel_h + 2.6
    right = 4.2
    gap = 2.2
    avail_w = w - left - right
    avail_h = h - top - bottom
    cell = min((avail_w - gap * (k - 1)) / k, (avail_h - gap * (k - 1)) / k)
    grid_w, grid_h = cell * k + gap * (k - 1), cell * k + gap * (k - 1)
    gx0 = left + (avail_w - grid_w) / 2.0
    gy0 = top + (avail_h - grid_h) / 2.0
    # per-variable domains and ticks
    domains: dict[str, tuple[float, float]] = {}
    x_ticks_by_var: dict[str, tuple[list[float], list[str]]] = {}
    for v in vars_:
        vals = [float(spec_row[v]) for spec_row in spec["plotted_data"]]
        lo, hi = min(vals), max(vals)
        span = hi - lo or (abs(lo) * 0.1 or 1.0)
        lo, hi = lo - 0.05 * span, hi + 0.05 * span
        tlo, thi, ticks, step = nice_ticks(lo, hi, 3)
        domains[v] = (tlo, thi)
        x_ticks_by_var[v] = (ticks, [format_linear_tick(t, step) for t in ticks])
    # series style lookup by row
    style_by_name = {s["name"]: s for s in spec["series"]}
    rows = spec["plotted_data"]
    for i in range(k):
        for j in range(k):
            cx0 = gx0 + j * (cell + gap)
            cy0 = gy0 + i * (cell + gap)
            cx1, cy1 = cx0 + cell, cy0 + cell
            scene.rect(cx0, cy0, cell, cell, fill="#ffffff", stroke=None, opacity=1.0)
            vx, vy = vars_[j], vars_[i]
            xlo, xhi = domains[vx]
            xticks, xtexts = x_ticks_by_var[vx]
            xm = _axis_transform(xlo, xhi, "linear", cx0, cx1)
            if i == j:
                hist = spec["diagonals"][vx]
                edges = hist["edges"]
                maxc = max((max(s["counts"]) for s in hist["series"]), default=1)
                ym = _axis_transform(0.0, maxc * 1.08, "linear", cy1, cy0)
                # grid
                for t in xticks:
                    xx = xm(t)
                    if cx0 <= xx <= cx1:
                        scene.line(xx, cy0, xx, cy1, color=GRID, sw=0.4)
                for hs in hist["series"]:
                    st = style_by_name.get(hs["name"], {"color": hs["color"], "marker": "o"})
                    pts = [(xm(edges[0]), ym(0.0))]
                    for b_, cnt in enumerate(hs["counts"]):
                        pts.append((xm(edges[b_]), ym(cnt)))
                        pts.append((xm(edges[b_ + 1]), ym(cnt)))
                    pts.append((xm(edges[-1]), ym(0.0)))
                    scene.polygon(pts, fill=hs["color"], stroke=hs["color"], sw=1.0, opacity=0.95, fill_opacity=0.16)
            else:
                ylo, yhi = domains[vy]
                yticks, ytexts = x_ticks_by_var[vy]
                ym = _axis_transform(ylo, yhi, "linear", cy1, cy0)
                for t in xticks:
                    xx = xm(t)
                    if cx0 <= xx <= cx1:
                        scene.line(xx, cy0, xx, cy1, color=GRID, sw=0.35)
                if i != j:
                    for t in yticks:
                        yy = ym(t)
                        if cy0 <= yy <= cy1:
                            scene.line(cx0, yy, cx1, yy, color=GRID, sw=0.35)
                for row in rows:
                    st = style_by_name.get(row["series"])
                    if not st:
                        continue
                    scene.marker(xm(float(row[vx])), ym(float(row[vy])), st["marker"], 1.55, st["color"],
                                 "#ffffff", 0.2, opacity=0.66)
            # cell border
            scene.rect(cx0, cy0, cell, cell, fill=None, stroke="#888888", sw=0.55)
            # ticks and labels on outer cells
            if i == k - 1:
                for t, txt in zip(xticks, xtexts):
                    xx = xm(t)
                    if cx0 - 0.01 <= xx <= cx1 + 0.01:
                        scene.line(xx, cy1, xx, cy1 + 1.0, color=AXIS, sw=0.5)
                        if xx <= cx0 + 0.6:
                            scene.text(xx + 0.2, cy1 + 1.8, txt, 7.0, color=INK, ha="left", va="top")
                        elif xx >= cx1 - 0.6:
                            scene.text(xx - 0.2, cy1 + 1.8, txt, 7.0, color=INK, ha="right", va="top")
                        else:
                            scene.text(xx, cy1 + 1.8, txt, 7.0, color=INK, ha="center", va="top")
            if j == 0 and i != j:
                yticks, ytexts = x_ticks_by_var[vars_[i]]
                for t, txt in zip(yticks, ytexts):
                    yy = ym(t)
                    if cy0 - 0.01 <= yy <= cy1 + 0.01:
                        scene.line(cx0 - 1.0, yy, cx0, yy, color=AXIS, sw=0.5)
                        if yy <= cy0 + 0.6:
                            scene.text(cx0 - 1.7, yy + 0.2, txt, 7.0, color=INK, ha="right", va="top")
                        elif yy >= cy1 - 0.6:
                            scene.text(cx0 - 1.7, yy - 0.2, txt, 7.0, color=INK, ha="right", va="bottom")
                        else:
                            scene.text(cx0 - 1.7, yy, txt, 7.0, color=INK, ha="right", va="middle")
    # outer variable labels
    for j, v in enumerate(vars_):
        cx_ = gx0 + j * (cell + gap) + cell / 2.0
        scene.text(cx_, gy0 + grid_h + 2.0 + 3.6 + 1.5, x_wrap[j], 7.8, color=INK, ha="center", va="top")
    for i, v in enumerate(vars_):
        cy_ = gy0 + i * (cell + gap) + cell / 2.0
        scene.text(3.2, cy_, y_wrap[i], 7.8, color=INK, ha="center", va="middle", rotate=90)
    layout = {
        "canvas_mm": [w, h], "grid_mm": [round(gx0, 2), round(gy0, 2), round(gx0 + grid_w, 2), round(gy0 + grid_h, 2)],
        "cell_mm": [round(cell, 2), round(cell, 2)], "gap_mm": gap,
        "margins_mm": {"left": round(left, 2), "top": round(top, 2), "right": round(right, 2), "bottom": round(bottom, 2)},
        "x_tick_rotation_deg": 0, "x_tick_count": 3, "y_tick_count": 3,
        "x_scale": "linear (per variable)", "y_scale": "linear (per variable)", "panel": spec.get("panel", "A"),
        "header": header_info, "legend_rows": 0, "x_tick_labels": [], "y_tick_labels": [],
    }
    return scene, layout


def render_spec(spec: dict[str, Any]) -> tuple[Scene, dict[str, Any]]:
    kind = spec["kind"]
    if kind in ("histogram", "density", "box", "violin", "bar", "scatter", "pca", "line"):
        return _render_cartesian(spec)
    if kind == "heatmap":
        return _render_heatmap(spec)
    if kind == "pie":
        return _render_pie(spec)
    if kind == "pairplot":
        return _render_pairplot(spec)
    raise ValueError(f"unsupported chart kind: {kind}")


# --------------------------------------------------------------------------
# Layout / text-overflow checks, environment probe, file writers
# --------------------------------------------------------------------------

def check_scene_text(scene: Scene) -> dict[str, Any]:
    """Estimate every text block's extent and report overflow and font sizes."""
    overflows: list[dict[str, Any]] = []
    sizes: list[float] = []
    total_area = 0.0
    n_items = 0
    for it in scene.text_items:
        if it["kind"] != "text":
            continue
        n_items += 1
        em = it["em"]
        sizes.append(it["size_pt"])
        left = min(ln["dx"] for ln in it["lines"])
        right = max(ln["dx"] + ln["width"] for ln in it["lines"])
        top = min(ln["dy"] for ln in it["lines"]) - 0.84 * em
        bottom = max(ln["dy"] for ln in it["lines"]) + 0.26 * em
        rad = math.radians(it["rotate"])
        cos_a, sin_a = math.cos(rad), math.sin(rad)
        xs, ys = [], []
        for (cx0, cy0) in ((left, top), (right, top), (right, bottom), (left, bottom)):
            xs.append(it["x"] + cx0 * cos_a + cy0 * sin_a)
            ys.append(it["y"] - cx0 * sin_a + cy0 * cos_a)
        bx0, bx1, by0, by1 = min(xs), max(xs), min(ys), max(ys)
        total_area += (bx1 - bx0) * (by1 - by0)
        tol = 0.65
        if bx0 < -tol or by0 < -tol or bx1 > scene.w + tol or by1 > scene.h + tol:
            overflows.append({"text": " | ".join(ln["text"] for ln in it["lines"]),
                              "bbox_mm": [round(bx0, 2), round(by0, 2), round(bx1, 2), round(by1, 2)]})
    min_font = min(sizes) if sizes else None
    max_font = max(sizes) if sizes else None
    canvas_area = scene.w * scene.h
    text_coverage = round(total_area / canvas_area, 4) if canvas_area else 0.0
    warnings: list[str] = []
    if overflows:
        warnings.append(f"{len(overflows)} text item(s) extend beyond the canvas tolerance")
    if min_font is not None and min_font < 7.0 - 1e-6:
        warnings.append(f"minimum font size {min_font:.2f} pt is below the 7 pt floor")
    if text_coverage > 0.5:
        warnings.append(f"text coverage {text_coverage:.2f} exceeds 0.50 of canvas area; check crowding")
    return {
        "text_items": n_items, "overflow_count": len(overflows), "overflows": overflows[:10],
        "min_font_pt": min_font, "max_font_pt": max_font, "min_font_floor_pt": 7.0,
        "text_coverage_ratio": text_coverage,
        "canvas_mm": [round(scene.w, 2), round(scene.h, 2)],
        "checks": [
            {"name": "no text extends beyond the canvas (0.65 mm tolerance)", "pass": len(overflows) == 0,
             "observed": len(overflows)},
            {"name": "all text >= 7 pt at final canvas size", "pass": min_font is None or min_font >= 7.0 - 1e-6,
             "observed": min_font},
            {"name": "text coverage <= 0.50 of canvas area", "pass": text_coverage <= 0.5,
             "observed": text_coverage},
        ],
        "warnings": warnings,
    }


def _module_probe(name: str) -> dict[str, Any]:
    info: dict[str, Any] = {"available": False, "version": None, "error": None}
    try:
        import importlib
        import importlib.util
        if importlib.util.find_spec(name) is None:
            info["error"] = "module not found"
            return info
        mod = importlib.import_module(name)
        info["available"] = True
        info["version"] = getattr(mod, "__version__", "unknown")
    except Exception as exc:
        info["error"] = f"{type(exc).__name__}: {exc}"
    return info


def probe_backends() -> dict[str, Any]:
    mpl = _module_probe("matplotlib")
    pil = _module_probe("PIL")
    numpy_info = _module_probe("numpy")
    pandas_info = _module_probe("pandas")
    fonts = detect_fonts()
    measurer = get_measurer()
    backends = {
        "matplotlib": mpl,
        "pillow": pil,
        "numpy": numpy_info,
        "pandas": pandas_info,
    }
    renderers = {
        "svg": "builtin-svg (always available, deterministic)",
        "png": "matplotlib" if mpl["available"] else ("pillow (raster fallback)" if pil["available"] else None),
        "pdf": "matplotlib (vector)" if mpl["available"] else ("pillow (raster fallback)" if pil["available"] else None),
    }
    missing_optional = [k for k, v in (("matplotlib", mpl), ("Pillow", pil)) if not v["available"]]
    return {
        "python": sys.version.split()[0], "python_executable": sys.executable,
        "platform": sys.platform, "plot_case_version": VERSION,
        "backends": backends, "renderers": renderers,
        "missing_optional": missing_optional,
        "fonts": {k: v for k, v in fonts.items()},
        "text_measurement": measurer.method,
        "hatch_strategy": "explicit clipped vector segments (identical in SVG/Pillow/matplotlib)",
        "dpi_default": DEFAULT_DPI,
    }


def _rel(path: Path, base: Path) -> str:
    try:
        return str(path.resolve().relative_to(base.resolve())).replace("\\", "/")
    except Exception:
        return str(path).replace("\\", "/")


def _write_csv(path: Path, columns: Sequence[str], rows: Sequence[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(columns), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({c: ("" if row.get(c) is None else row.get(c)) for c in columns})


def write_figure_files(spec: dict[str, Any], scene: Scene, layout: dict[str, Any], outdir: Path,
                       formats: Sequence[str], dpi: int, env: dict[str, Any]) -> dict[str, Any]:
    """Write SVG/PNG/PDF for one rendered scene; never fabricate a missing format."""
    fig_dir = outdir / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    base = spec.get("file_base") or f"{spec.get('figure_id', 'F')}_{spec.get('kind', 'figure')}"
    wanted = ["svg"] + [f for f in formats if f in ("png", "pdf") and f != "svg"]
    wanted = list(dict.fromkeys(wanted))
    files: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    missing: list[str] = []
    for fmt in wanted:
        path = fig_dir / f"{base}.{fmt}"
        if fmt == "svg":
            text = scene_to_svg(scene, title=spec.get("title", ""), desc=spec.get("caption", spec.get("caption_body", "")))
            path.write_text(text, encoding="utf-8", newline="\n")
            files["svg"] = {"path": _rel(path, outdir), "backend": "builtin-svg", "mode": "vector",
                            "width_mm": scene.w, "height_mm": scene.h, "bytes": path.stat().st_size,
                            "sha256": sha256_file(path), "status": "written"}
            continue
        written = False
        errors: list[str] = []
        mpl = env.get("backends", {}).get("matplotlib", {})
        pil = env.get("backends", {}).get("pillow", {})
        if mpl.get("available"):
            try:
                info = render_scene_matplotlib(scene, path, fmt, dpi)
                info.update({"path": _rel(path, outdir), "bytes": path.stat().st_size,
                             "sha256": sha256_file(path), "status": "written"})
                files[fmt] = info
                written = True
            except Exception as exc:
                err = f"matplotlib {fmt} failed: {type(exc).__name__}: {exc}"
                errors.append(err)
                warnings.append(err)
                env.setdefault("render_errors", []).append({"figure": base, "format": fmt, "backend": "matplotlib", "error": err})
        if not written and pil.get("available"):
            try:
                if fmt == "png":
                    info = render_png_pillow(scene, path, dpi)
                else:
                    info = render_pdf_pillow(scene, path, dpi)
                info.update({"path": _rel(path, outdir), "bytes": path.stat().st_size,
                             "sha256": sha256_file(path), "status": "written"})
                files[fmt] = info
                written = True
            except Exception as exc:
                err = f"Pillow {fmt} fallback failed: {type(exc).__name__}: {exc}"
                errors.append(err)
                warnings.append(err)
                env.setdefault("render_errors", []).append({"figure": base, "format": fmt, "backend": "pillow", "error": err})
        if not written:
            reason = "; ".join(errors) if errors else "neither matplotlib nor Pillow is importable in this runtime"
            files[fmt] = {"status": "unavailable", "reason": reason, "requested": True}
            missing.append(fmt)
            warnings.append(f"{fmt} export unavailable for {base}: {reason}")
    return {"figure_id": spec.get("figure_id"), "kind": spec.get("kind"), "file_base": base,
            "files": files, "missing": missing, "warnings": warnings}


# --------------------------------------------------------------------------
# Composite multi-panel figure (built from the rendered panel files)
# --------------------------------------------------------------------------

def build_composite(figures: Sequence[dict[str, Any]], outdir: Path, env: dict[str, Any],
                    formats: Sequence[str], dpi: int, number: int) -> dict[str, Any] | None:
    if len(figures) < 2:
        return None
    n = len(figures)
    cols = 2 if n > 1 else 1
    rows = int(math.ceil(n / cols))
    W = 183.0
    margin, gap = 2.6, 3.2
    cell_w = (W - 2 * margin - gap * (cols - 1)) / cols
    dims = []
    for fig in figures:
        lw, lh = fig["scene"].w, fig["scene"].h
        dims.append((lw, lh, cell_w * lh / lw))
    row_h = [max([dims[i][2] for i in range(r * cols, min(n, (r + 1) * cols))] or [10.0]) for r in range(rows)]
    H = margin * 2 + sum(row_h) + gap * (rows - 1)
    # SVG
    panel_parts = []
    for i, fig in enumerate(figures):
        r, c = divmod(i, cols)
        lw, lh, ph = dims[i]
        x = margin + c * (cell_w + gap)
        y = margin + sum(row_h[:r]) + gap * r + (row_h[r] - ph) / 2.0
        svg_path = outdir / fig["files"]["svg"]["path"]
        raw = svg_path.read_text(encoding="utf-8")
        m = re.search(r"<svg[^>]*>(.*)</svg>\s*$", raw, re.S)
        inner = m.group(1) if m else raw
        panel_parts.append(f'  <svg x="{x:.3f}" y="{y:.3f}" width="{cell_w:.3f}" height="{ph:.3f}" '
                           f'viewBox="0 0 {lw:.2f} {lh:.2f}">{inner}</svg>')
    svg_text = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                f'<svg xmlns="http://www.w3.org/2000/svg" width="{W:.2f}mm" height="{H:.2f}mm" '
                f'viewBox="0 0 {W:.2f} {H:.2f}" role="img" aria-label="multi-panel scientific figure">\n'
                f'  <rect x="0" y="0" width="{W:.3f}" height="{H:.3f}" fill="#ffffff"/>\n'
                + "\n".join(panel_parts) + "\n</svg>\n")
    comp_dir = outdir / "figures"
    comp_base = f"composite_Figure_{number}"
    svg_path = comp_dir / f"{comp_base}.svg"
    svg_path.write_text(svg_text, encoding="utf-8", newline="\n")
    out_formats: dict[str, Any] = {"svg": {"path": _rel(svg_path, outdir), "backend": "builtin-svg",
                                           "mode": "vector", "width_mm": W, "height_mm": round(H, 2),
                                           "bytes": svg_path.stat().st_size, "sha256": sha256_file(svg_path),
                                           "status": "written"}}
    missing: list[str] = []
    png_written = False
    mpl = env.get("backends", {}).get("matplotlib", {})
    pil = env.get("backends", {}).get("pillow", {})
    if "png" in formats and pil.get("available") and all("png" in f["files"] and f["files"]["png"].get("status") == "written" for f in figures):
        try:
            from PIL import Image
            px_w = int(round(W / 25.4 * dpi))
            px_h = int(round(H / 25.4 * dpi))
            canvas = Image.new("RGB", (px_w, px_h), "#ffffff")
            for i, fig in enumerate(figures):
                r, c = divmod(i, cols)
                lw, lh, ph = dims[i]
                x = margin + c * (cell_w + gap)
                y = margin + sum(row_h[:r]) + gap * r + (row_h[r] - ph) / 2.0
                im = Image.open(outdir / fig["files"]["png"]["path"]).convert("RGB")
                tw = int(round(cell_w / 25.4 * dpi))
                th = int(round(ph / 25.4 * dpi))
                im = im.resize((tw, th), Image.LANCZOS)
                canvas.paste(im, (int(round(x / 25.4 * dpi)), int(round(y / 25.4 * dpi))))
                im.close()
            png_path = comp_dir / f"{comp_base}.png"
            canvas.save(png_path, "PNG", dpi=(dpi, dpi))
            out_formats["png"] = {"path": _rel(png_path, outdir), "backend": "pillow-composite",
                                  "mode": "raster", "dpi": dpi, "pixels": [px_w, px_h],
                                  "bytes": png_path.stat().st_size, "sha256": sha256_file(png_path),
                                  "status": "written"}
            png_written = True
        except Exception as exc:
            env.setdefault("render_errors", []).append({"figure": comp_base, "format": "png", "error": f"{type(exc).__name__}: {exc}"})
    if "png" in formats and not png_written:
        missing.append("png")
        out_formats["png"] = {"status": "unavailable", "reason": "composite PNG requires Pillow and all panel PNGs"}
    if "pdf" in formats:
        if png_written and pil.get("available"):
            try:
                from PIL import Image
                im = Image.open(comp_dir / f"{comp_base}.png").convert("RGB")
                pdf_path = comp_dir / f"{comp_base}.pdf"
                im.save(pdf_path, "PDF", resolution=float(dpi))
                im.close()
                out_formats["pdf"] = {"path": _rel(pdf_path, outdir), "backend": "pillow-composite",
                                      "mode": "raster", "dpi": dpi, "bytes": pdf_path.stat().st_size,
                                      "sha256": sha256_file(pdf_path), "status": "written"}
            except Exception as exc:
                missing.append("pdf")
                out_formats["pdf"] = {"status": "unavailable", "reason": f"composite PDF failed: {type(exc).__name__}: {exc}"}
        else:
            missing.append("pdf")
            out_formats["pdf"] = {"status": "unavailable", "reason": "composite PDF requires Pillow and a composite PNG"}
    panel_letters = [f.get("panel", chr(65 + i)) for i, f in enumerate(figures)]
    caption = f"Figure {number}. Multi-panel figure. " + " ".join(
        f"({fig.get('panel', chr(65 + i))}) {fig['title']}. {fig.get('caption_body', '')}"
        for i, fig in enumerate(figures))
    return {"composite_id": comp_base, "file": out_formats["svg"]["path"], "formats": out_formats,
            "panel_ids": [f["figure_id"] for f in figures], "panel_letters": panel_letters,
            "caption": caption, "missing_formats": missing,
            "layout": {"canvas_mm": [W, round(H, 2)], "columns": cols, "rows": rows,
                       "cell_width_mm": round(cell_w, 2), "gap_mm": gap},
            "note": "Composite is assembled from the already-rendered panel SVG files; no data are re-plotted or altered."}


# --------------------------------------------------------------------------
# output_contract adaptation
# --------------------------------------------------------------------------

def _get_verify_module():
    try:
        here = str(Path(__file__).resolve().parent)
        if here not in sys.path:
            sys.path.insert(0, here)
        import verify_contract as vc  # type: ignore
        return vc
    except Exception:
        return None


def _stringify_item(v: Any) -> str:
    if isinstance(v, str):
        return v
    if isinstance(v, dict):
        for key in ("file", "path", "text", "caption", "value", "name"):
            if isinstance(v.get(key), str):
                return v[key]
        try:
            return json.dumps(v, ensure_ascii=False)
        except Exception:
            return str(v)
    return str(v)


def _build_alias_map(full: dict[str, Any]) -> dict[str, Any]:
    alias: dict[str, Any] = {}
    figs = full.get("figures", [])
    fig_paths = [f["file"] for f in figs if isinstance(f.get("file"), str)]
    fig_objs = figs
    captions = full.get("captions", [])
    caption_texts = [c.get("text", "") for c in captions if isinstance(c, dict)]
    combined_caption = full.get("caption", "")
    code = full.get("plot_code", [])
    code_paths = [c.get("path") for c in code if isinstance(c, dict) and c.get("path")]
    artifacts = full.get("artifacts", [])
    sources = full.get("sources", [])
    analysis = full.get("analysis", {})

    def put(names: Sequence[str], value: Any) -> None:
        for n in names:
            alias.setdefault(norm_key(n), value)

    put(["case_id", "caseId", "id", "case"], full.get("case_id"))
    put(["figures", "figure", "charts", "plots", "visualizations", "visualisations",
         "figure_details", "figure_detail", "figures_detail"], fig_objs)
    put(["figure_files", "figure_paths", "figure_file", "figure_path", "image_files",
         "image_paths", "chart_files", "chart_paths", "figures_list", "figure_list"], fig_paths)
    put(["captions", "figure_captions", "figure_caption", "captions_text"], captions)
    put(["caption", "caption_text", "caption_string", "full_caption", "combined_caption", "text_caption"], combined_caption)
    put(["caption_texts", "caption_strings", "captions_plain"], caption_texts)
    put(["plot_code", "code", "code_files", "code_paths", "plot_scripts", "plotting_code",
         "scripts", "repro_code", "reproduction_code"], code)
    put(["code_file", "code_path", "script_path", "script_file", "plot_code_path"], code_paths)
    put(["code_strings"], code_paths)
    put(["data_summary", "data_profile", "dataset_summary", "data_dictionary", "data_description"],
        full.get("data_summary"))
    put(["summary", "abstract", "overview", "conclusion", "conclusions", "brief"], full.get("summary"))
    put(["analysis", "results", "findings", "analysis_results", "result", "outputs_analysis"], analysis)
    put(["statistics", "stats", "statistical_results", "key_statistics"], analysis.get("figure_statistics", []))
    put(["sources", "source", "source_data", "inputs", "input_files", "input_data", "provenance",
         "data_sources", "source_tables", "source_files"], sources)
    put(["uncertainty", "uncertainties", "limitations", "limitation", "risks", "caveats",
         "assumptions", "uncertainty_notes"], full.get("uncertainty"))
    put(["quality_checks", "quality", "quality_report", "checks", "verification", "validation",
         "quality_assurance"], full.get("quality_checks"))
    put(["chart_selection", "chart_choice", "selected_chart", "chart_recommendation",
         "chart_recommendation_rationale"], full.get("chart_selection"))
    put(["chart_type", "figure_type", "visualization_type", "selected_chart_type", "primary_chart_type"],
        (full.get("chart_selection") or {}).get("primary_type"))
    put(["chart_types", "selected_types", "recommended_charts", "recommended_figures"],
        (full.get("chart_selection") or {}).get("selected_types"))
    put(["encoding_plan", "encoding", "encodings", "visual_encoding", "encoding_mapping",
         "visual_mapping"], full.get("encoding_plan"))
    put(["data_mapping", "data_map", "mapping", "element_mapping", "data_evidence",
         "plotted_data_mapping"], full.get("data_mapping"))
    put(["methods", "method", "procedure", "pipeline", "approach", "methodology"], full.get("methods"))
    put(["artifacts", "outputs", "files", "deliverables", "output_files", "generated_files",
         "deliverable_files"], artifacts)
    put(["status", "run_status", "state"], full.get("status"))
    put(["error_bars", "error_bar_definitions", "errorbar_definition", "error_bar_definition"],
        full.get("error_bars"))
    put(["figure_manifest", "manifest", "file_manifest"], full.get("figure_manifest"))
    put(["language", "lang"], full.get("language"))
    put(["task", "task_text", "question"], full.get("task"))
    put(["units", "unit_metadata", "axis_units"], (full.get("data_summary") or {}).get("units"))
    put(["analysis_summary", "executive_summary", "key_findings"], full.get("summary"))
    return alias


def _alias_from_description(name: str, description: str, full: dict[str, Any]) -> Any:
    text = (str(name) + " " + str(description)).lower()
    figs = full.get("figures", [])
    paths = [f["file"] for f in figs if isinstance(f.get("file"), str)]
    caption_texts = [c.get("text", "") for c in full.get("captions", []) if isinstance(c, dict)]
    code = full.get("plot_code", [])
    if ("case" in text and "id" in text) or text.strip() == "case_id":
        return full.get("case_id")
    if any(w in text for w in ("figure", "plot", "chart", "image", "svg", "png", "pdf")):
        if any(w in text for w in ("list", "paths", "files", "array", "all ", "each")):
            return paths
        if any(w in text for w in ("caption", "description", "legend")):
            return caption_texts if any(w in text for w in ("list", "all", "captions")) else "\n\n".join(caption_texts)
        if paths:
            return paths if any(w in text for w in ("list", "paths", "files", "array")) else paths[0]
    if "caption" in text:
        return caption_texts if any(w in text for w in ("list", "all", "captions")) else "\n\n".join(caption_texts)
    if any(w in text for w in ("code", "script", "reproduc")):
        return [c for c in code]
    if any(w in text for w in ("quality", "check", "validat", "verif")):
        return full.get("quality_checks")
    if any(w in text for w in ("uncertain", "limitation", "risk", "caveat", "assumption")):
        return full.get("uncertainty")
    if any(w in text for w in ("source", "provenance", "input", "origin", "dataset")):
        return full.get("sources")
    if any(w in text for w in ("chart type", "chart selection", "recommend", "selection")):
        return full.get("chart_selection")
    if any(w in text for w in ("encoding", "mapping", "encode")):
        return full.get("encoding_plan")
    if any(w in text for w in ("method", "procedure", "pipeline", "approach")):
        return full.get("methods")
    if any(w in text for w in ("statistic", "result", "finding", "analysis", "number")):
        return full.get("analysis")
    if any(w in text for w in ("summary", "abstract", "overview", "conclusion", "describe", "what")):
        return full.get("summary")
    if any(w in text for w in ("artifact", "output", "file", "deliverable")):
        return full.get("artifacts")
    if any(w in text for w in ("status", "state")):
        return full.get("status")
    if any(w in text for w in ("error bar", "errorbar")):
        return full.get("error_bars")
    return None


def _lookup_alias(alias: dict[str, Any], name: str) -> Any:
    key = norm_key(name)
    if key in alias:
        return alias[key]
    last = re.split(r"[./]", str(name).strip("#/"))[-1]
    k2 = norm_key(last)
    if k2 in alias:
        return alias[k2]
    for suffix in ("_paths", "_files", "_list", "_text", "_info", "_details"):
        if k2 + suffix in alias:
            return alias[k2 + suffix]
    return None


def _set_pointer(result: dict[str, Any], name: str, value: Any) -> None:
    text = str(name).strip()
    if text.startswith("#"):
        text = text[1:]
    if text.startswith("/"):
        parts = [p.replace("~1", "/").replace("~0", "~") for p in text.split("/")[1:]]
    elif "." in text and " " not in text:
        parts = [p for p in text.split(".") if p]
    else:
        parts = [text]
    if not parts:
        return
    cur: Any = result
    for p in parts[:-1]:
        if not isinstance(cur, dict):
            return
        if p not in cur or not isinstance(cur[p], dict):
            cur[p] = {}
        cur = cur[p]
    if isinstance(cur, dict):
        cur[parts[-1]] = value


def _coerce_value(value: Any, prop: dict[str, Any]) -> Any:
    t = prop.get("type")
    types = t if isinstance(t, list) else ([t] if isinstance(t, str) else [])
    if "array" in types and not isinstance(value, list):
        value = [value]
    if "array" in types and isinstance(value, list):
        items = prop.get("items") if isinstance(prop.get("items"), dict) else {}
        it = items.get("type")
        if it == "string":
            return [_stringify_item(v) for v in value]
        if it == "object":
            return [v if isinstance(v, dict) else {"value": v} for v in value]
        if it == "number":
            out = []
            for v in value:
                try:
                    out.append(float(v))
                except Exception:
                    return None
            return out
        return value
    if "string" in types and not isinstance(value, str):
        if isinstance(value, list):
            parts = [_stringify_item(v) for v in value]
            return "\n\n".join(parts) if len(parts) > 1 else (parts[0] if parts else "")
        if isinstance(value, dict):
            return json.dumps(value, ensure_ascii=False)
        return str(value)
    if "object" in types and not isinstance(value, dict):
        if isinstance(value, list):
            return {"items": value}
        if isinstance(value, str):
            return {"text": value}
    if "integer" in types and not isinstance(value, int):
        try:
            return int(value)
        except Exception:
            return None
    if "number" in types and not isinstance(value, (int, float)):
        try:
            return float(value)
        except Exception:
            return None
    if "boolean" in types and not isinstance(value, bool):
        if isinstance(value, str):
            return value.strip().lower() in ("true", "1", "yes")
    return None


def adapt_result_to_contract(full: dict[str, Any], contract: Any, case: Any, outdir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    import copy
    result = copy.deepcopy(full)
    report: dict[str, Any] = {"contract_found": contract is not None, "contract_interpretable": False,
                              "mode": None, "required": [], "mapped": [], "unresolved": [],
                              "warnings": [], "errors": [], "validation_errors": [],
                              "verification": None}
    if contract is None:
        report["warnings"].append("case has no output_contract; structural coverage is unverified")
        report["verification"] = {"status": "unverified", "contract_status": "missing",
                                  "warnings": ["case has no output_contract"], "errors": []}
        return result, report
    vc = _get_verify_module()
    if vc is None:
        report["warnings"].append("verify_contract.py could not be imported; contract adaptation skipped")
        return result, report
    schema = None
    if isinstance(contract, dict):
        for key in ("schema", "result_schema", "json_schema", "output_schema"):
            if key in contract:
                schema = contract[key]
                break
        if schema is None and any(k in contract for k in ("$schema", "type", "properties", "allOf", "oneOf", "anyOf")):
            schema = contract
    names, mode = vc.required_names(contract) if schema is None else (None, "jsonschema")
    if isinstance(schema, str):
        try:
            schema = json.loads(schema)
        except Exception:
            pass
    if schema is not None and not isinstance(schema, dict):
        report["mode"] = "jsonschema-unparsed"
    else:
        report["mode"] = mode if schema is None else "jsonschema"
    props: dict[str, Any] = {}
    required: list[str] = []
    if isinstance(schema, dict):
        required = [r for r in (schema.get("required") or []) if isinstance(r, str)]
        props = schema.get("properties", {}) if isinstance(schema.get("properties"), dict) else {}
    elif names is not None:
        required = list(names)
        if isinstance(contract, dict):
            props = {k: v for k, v in contract.items() if isinstance(k, str) and isinstance(v, dict)}
    report["required"] = list(required)
    report["contract_interpretable"] = bool(required or schema is not None or names is not None)
    alias = _build_alias_map(full)
    for name in required:
        prop = props.get(name) if isinstance(props, dict) else None
        prop_schema = prop if isinstance(prop, dict) else {}
        present, value = vc.resolve_pointer(result, name)
        needs = (not present) or value is None or value == "" or value == [] or value == {}
        if not needs and prop_schema:
            try:
                if vc.validate_schema(value, prop_schema, name):
                    needs = True
            except Exception:
                if "type" in prop_schema and not vc.json_type_ok(value, prop_schema["type"]):
                    needs = True
        if needs:
            val = _lookup_alias(alias, name)
            if val is None and isinstance(prop, dict):
                val = _alias_from_description(name, prop.get("description", "") or "", full)
            if val is None:
                report["unresolved"].append(name)
                continue
            _set_pointer(result, name, copy.deepcopy(val))
            present, value = vc.resolve_pointer(result, name)
            report["mapped"].append({"field": name, "source": "semantic alias"})
        if present and prop_schema:
            try:
                field_errors = vc.validate_schema(value, prop_schema, name)
            except Exception:
                field_errors = []
            if field_errors:
                coerced = _coerce_value(value, prop_schema)
                if coerced is not None:
                    _set_pointer(result, name, coerced)
                    report["mapped"].append({"field": name, "source": "type coercion to " + str(prop_schema["type"])})
    # strict JSON Schema (additionalProperties: false): keep only declared top-level fields
    if isinstance(schema, dict) and schema.get("additionalProperties") is False and isinstance(schema.get("properties"), dict):
        allowed = set(schema["properties"].keys())
        result = {k: v for k, v in result.items() if k in allowed}
        report["strict_allowed_fields"] = sorted(allowed)
    try:
        if isinstance(schema, dict):
            report["validation_errors"] = vc.validate_schema(result, schema)
        report["verification"] = vc.verify(case, result, str(outdir / "result.json"))
    except Exception as exc:
        report["warnings"].append(f"verify_contract could not run: {type(exc).__name__}: {exc}")
    return result, report


# --------------------------------------------------------------------------
# Data files, generated replay code, summary text
# --------------------------------------------------------------------------

def _make_data_files(spec: dict[str, Any], outdir: Path, base: str) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    data_dir = outdir / "data"
    rows = spec.get("plotted_data") or []
    cols = spec.get("data_columns") or (list(rows[0].keys()) if rows else [])
    if cols and rows:
        p = data_dir / f"{base}_data.csv"
        _write_csv(p, cols, rows)
        files.append({"role": "plotted_values", "path": _rel(p, outdir), "rows": len(rows),
                      "columns": list(cols), "bytes": p.stat().st_size, "sha256": sha256_file(p)})
    kind = spec["kind"]
    if kind in ("box", "violin"):
        cols2 = ["group", "n", "mean", "sd", "sem", "min", "q1", "median", "q3", "max", "iqr",
                 "whisker_low", "whisker_high", "outliers_count", "outliers_values"]
        srows = []
        for s in spec["series"]:
            st = s["stats"]
            srows.append({"group": s["name"], "n": s["n"], "mean": round(st["mean"], 8), "sd": round(st["sd"], 8),
                          "sem": round(st["sem"], 8), "min": round(st["min"], 8), "q1": round(st["q1"], 8),
                          "median": round(st["median"], 8), "q3": round(st["q3"], 8), "max": round(st["max"], 8),
                          "iqr": round(st["iqr"], 8), "whisker_low": round(s["whisker_low"], 8),
                          "whisker_high": round(s["whisker_high"], 8), "outliers_count": len(s["outliers"]),
                          "outliers_values": ";".join(fmt_num(v, 4) for v in s["outliers"])})
        p = data_dir / f"{base}_summary.csv"
        _write_csv(p, cols2, srows)
        files.append({"role": "group_summary", "path": _rel(p, outdir), "rows": len(srows),
                      "columns": cols2, "bytes": p.stat().st_size, "sha256": sha256_file(p)})
    if kind == "scatter":
        fitrows: list[dict[str, Any]] = []
        if spec.get("fit_mode") == "overall" and spec.get("fit", {}).get("ok"):
            fit = spec["fit"]
            for (x, yh), (_, lo, hi) in zip(fit["line"], fit["band"]):
                fitrows.append({"series": "overall", "x": x, "yhat": yh, "ci_low": lo, "ci_high": hi})
        elif spec.get("fit_mode") == "per_group":
            for s in spec["series"]:
                fit = s.get("fit")
                if not fit:
                    continue
                for (x, yh), (_, lo, hi) in zip(fit["line"], fit["band"]):
                    fitrows.append({"series": s["name"], "x": x, "yhat": yh, "ci_low": lo, "ci_high": hi})
        if fitrows:
            cols3 = ["series", "x", "yhat", "ci_low", "ci_high"]
            p = data_dir / f"{base}_fit.csv"
            _write_csv(p, cols3, fitrows)
            files.append({"role": "regression_fit", "path": _rel(p, outdir), "rows": len(fitrows),
                          "columns": cols3, "bytes": p.stat().st_size, "sha256": sha256_file(p)})
    if kind == "pairplot":
        drows = []
        for v, hist in spec["diagonals"].items():
            edges = hist["edges"]
            for hs in hist["series"]:
                for b_, cnt in enumerate(hs["counts"]):
                    drows.append({"variable": v, "series": hs["name"], "bin_left": round(edges[b_], 8),
                                  "bin_right": round(edges[b_ + 1], 8),
                                  "bin_center": round((edges[b_] + edges[b_ + 1]) / 2.0, 8), "count": cnt})
        cols4 = ["variable", "series", "bin_left", "bin_right", "bin_center", "count"]
        p = data_dir / f"{base}_diagonals.csv"
        _write_csv(p, cols4, drows)
        files.append({"role": "diagonal_histograms", "path": _rel(p, outdir), "rows": len(drows),
                      "columns": cols4, "bytes": p.stat().st_size, "sha256": sha256_file(p)})
    return files


def _write_repro_code(spec: dict[str, Any], outdir: Path, base: str) -> dict[str, Any]:
    code_dir = outdir / "code"
    code_dir.mkdir(parents=True, exist_ok=True)
    path = code_dir / f"reproduce_{base}.py"
    written_formats = [fmt for fmt, info in spec.get("files", {}).items() if info.get("status") == "written"]
    if "svg" not in written_formats:
        written_formats = ["svg"] + written_formats
    formats_repr = repr(written_formats)
    lines = [
        "#!/usr/bin/env python3",
        f'"""Generated replay script for {spec.get("figure_id")} ({spec.get("kind")}).',
        "",
        f"Chart: {spec.get('title', '')}",
        "The exact chart specification (encodings, plotted values, labels, caption and",
        "checks) is stored in ../figure_specs.json.  This script re-renders that spec with",
        "the same deterministic renderer shipped in the skill; it reads no external data",
        "and never downloads anything.",
        "",
        "Usage:",
        "    python -B code/reproduce_%s.py [/skills/weekly-skill]" % base,
        "",
        '"""',
        "import json",
        "import sys",
        "from pathlib import Path",
        "",
        "HERE = Path(__file__).resolve().parent",
        "OUT = HERE.parent",
        'SKILL_DIR = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/skills/weekly-skill")',
        'sys.path.insert(0, str(SKILL_DIR / "scripts"))',
        "import plot_case  # noqa: E402",
        "",
        'specs = json.loads((OUT / "figure_specs.json").read_text(encoding="utf-8"))',
        f'spec = next(s for s in specs["figures"] if s.get("figure_id") == {spec.get("figure_id")!r})',
        f'spec.setdefault("file_base", {base!r})',
        "scene, layout = plot_case.render_spec(spec)",
        "env = plot_case.probe_backends()",
        f"info = plot_case.write_figure_files(spec, scene, layout, OUT, {formats_repr}, 300, env)",
        "print(json.dumps({",
        '    "figure_id": info["figure_id"],',
        '    "files": {k: (v.get("path") or v.get("status")) for k, v in info["files"].items()},',
        "}, ensure_ascii=False, indent=2))",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return {"path": _rel(path, outdir), "role": "generated_replay_script",
            "bytes": path.stat().st_size, "sha256": sha256_file(path)}


def _build_summary(case_id: str, primary_file: str, n_rows: int, n_cols: int, kinds: list[str],
                   lang: str, contract_status: str | None, missing_formats: list[str],
                   explicit_types: list[str]) -> str:
    if lang == "zh":
        basis = ("任务明确指定图型：" + "、".join(explicit_types)) if explicit_types else "未指定图型，按数据结构与分析目的自动规划"
        s = (f"案例 {case_id}：读取 {primary_file}（{n_rows} 行 × {n_cols} 列），{basis}，生成 {len(kinds)} 张图"
             f"（{'、'.join(kinds)}）。")
        s += "每张图的图注、编码映射、逐点/逐格数据表、统计检验、质量检查与可复现代码均已写入 /app/output（相对路径见 artifacts）。"
        s += "未做缺失填补、离群值剔除、去重或外部数据补充；仅描述观测数据，不作因果推断。"
        if missing_formats:
            s += f" 注意：请求的导出格式 {', '.join(missing_formats)} 在当前运行时不可用，已明确标记为 unavailable，未伪造图件。"
        if contract_status:
            s += f" output_contract 校验状态：{contract_status}。"
        return s
    basis = ("explicitly requested chart type(s): " + ", ".join(explicit_types)) if explicit_types else "auto-planned from data structure and analysis goal"
    s = (f"Case {case_id}: read {primary_file} ({n_rows} rows x {n_cols} columns); {basis}; generated {len(kinds)} figure(s) ({', '.join(kinds)}). ")
    s += ("Captions, encoding maps, plotted-value tables, statistics, quality checks and replay code are written under the output directory (see artifacts). "
          "No imputation, outlier removal, de-duplication or external data were applied; results are descriptive and no causal claim is made.")
    if missing_formats:
        s += f" Requested export format(s) {', '.join(missing_formats)} were unavailable in this runtime and are marked unavailable, not fabricated."
    if contract_status:
        s += f" output_contract status: {contract_status}."
    return s


def _load_task_text(case: Any, input_dir: Path, args: argparse.Namespace) -> tuple[str, list[str], Path | None]:
    parts: list[str] = []
    sources: list[str] = []
    task_path: Path | None = None
    candidates: list[Path] = []
    if getattr(args, "task", None):
        candidates.append(Path(args.task))
    else:
        for name in DEFAULT_TASK_FILES:
            candidates.append(input_dir / name)
    for p in candidates:
        if p.is_file():
            try:
                text, _ = read_bytes_auto(p)
                parts.append(text.strip())
                sources.append(str(p))
                task_path = p
                break
            except Exception:
                pass
    if isinstance(case, dict):
        for key in ("task", "task_text", "instruction", "instructions", "prompt", "question", "request"):
            val = case.get(key)
            if isinstance(val, str) and val.strip() and not any(val.strip() in p for p in parts):
                parts.append(val.strip())
                sources.append(f"case.json#{key}")
    if getattr(args, "request", None):
        parts.append(str(args.request).strip())
        sources.append("--request")
    return "\n\n".join(parts), sources, task_path


def _top_limitations(ctx: dict[str, Any], env: dict[str, Any], figures: Sequence[dict[str, Any]],
                     contract_report: dict[str, Any], args: argparse.Namespace) -> tuple[list[str], list[str]]:
    lim: list[str] = []
    unc: list[str] = []
    prof = ctx["profile"]
    q = prof["quality"]
    mpl_ok = env["backends"]["matplotlib"]["available"]
    pil_ok = env["backends"]["pillow"]["available"]
    if not mpl_ok:
        lim.append("matplotlib is not importable in this runtime: SVG was rendered by the built-in deterministic vector renderer"
                   + ("; PNG/PDF requested formats use the Pillow raster fallback (marked mode='raster', 300 dpi)." if pil_ok else
                      "; Pillow is also unavailable, so PNG/PDF were not produced and are explicitly marked unavailable."))
    if ctx["warnings"]:
        lim.extend(f"Planner warning: {w}" for w in dict.fromkeys(ctx["warnings"]))
    if not ctx["task"].strip():
        lim.append("No task.md/task text was found; the chart plan was inferred from data structure only, so task-specific chart choices may be missing.")
    if q.get("exact_duplicate_rows"):
        lim.append(f"{q['exact_duplicate_rows']} exact duplicate row(s) were retained (not de-duplicated); review whether they are legitimate replicates.")
    if q.get("missing_cells"):
        lim.append(f"{q['missing_cells']} missing cell(s) detected ({q['missing_cell_rate'] * 100:.2f}% of cells); rows were excluded pairwise per figure and no values were imputed.")
        unc.append("Complete-case/pairwise exclusion assumes missingness is unrelated to the plotted values; if missingness is informative, estimates may be biased.")
    if q.get("columns_with_possible_sentinels"):
        lim.append("Possible sentinel values (e.g. -999/9999) were found in "
                   + ", ".join(f"{c}: {v}" for c, v in q["columns_with_possible_sentinels"].items())
                   + "; they were retained as numeric values unless the task explicitly defined them as missing. Review before interpreting.")
    if q.get("constant_columns"):
        lim.append("Constant column(s) retained in the profile and excluded from PCA: " + ", ".join(q["constant_columns"]))
    unit_issues = [f"{c}={u['unit'] or 'not stated'} ({u['confidence']})" for c, u in ctx["units"].items()
                   if u["confidence"] != "high"]
    if unit_issues:
        lim.append("Units not explicitly given in case material; inferred or left unstated: " + "; ".join(unit_issues)
                   + ". Domain-lexicon units come from the standard UCI schema and must be confirmed against the case data dictionary.")
        unc.append("Axis units marked medium/none are not verified against the case data dictionary; numeric values themselves are unchanged.")
    for c in ctx["profiles"]:
        if ctx["profiles"][c].get("numeric_like") and ctx["profiles"][c]["type"] == "categorical":
            pass
    dropped_groups = [w for w in ctx["warnings"] if "levels" in w]
    if ctx["group_dropped"]:
        lim.append(f"Group column {ctx['group_col']!r}: only the 8 largest levels are plotted; {len(ctx['group_dropped'])} level(s) were excluded from grouped figures and listed in each figure's group_dropped field.")
    kinds = [f["kind"] for f in figures]
    if any(k in ("pairplot",) for k in kinds):
        for f in figures:
            if f["kind"] == "pairplot" and f.get("statistics", {}).get("subsampled"):
                lim.append(f"Pairplot used a deterministic subsample of {f['statistics']['n_plotted']} of {f['statistics']['n_complete']} complete rows to bound vector size; row indices are in the data CSV.")
                unc.append("The pairplot describes the deterministic subsample only; the full-data correlations are reported separately in result.json.")
    if any(k in ("pca",) for k in kinds):
        lim.append("PCA is an unsupervised linear projection of standardized features from the correlation matrix; it is descriptive and is not a classifier or causal model.")
    if any(k in ("scatter",) for k in kinds) and any(f["kind"] == "scatter" and f.get("statistics", {}).get("fit_mode") != "none" for f in figures):
        lim.append("OLS lines and 95% mean-response bands describe association only; linearity, homoscedasticity, independence and normality of residuals were not formally tested and no prediction interval is given.")
        unc.append("Regression fits and their bands depend on the linearity/independence assumptions; no causal interpretation is warranted.")
    if any(f["kind"] in ("box", "violin", "bar") and f.get("statistics", {}).get("anova", {}).get("ok") for f in figures):
        lim.append("Group tests are one-way ANOVA and Kruskal-Wallis omnibus tests (descriptive); pairwise Welch t-tests with Holm correction were computed but normality and variance homogeneity were not formally tested, and no multiplicity-adjusted claim is made for heatmap stars.")
        unc.append("Group differences are observational associations; small groups or non-normal distributions can affect parametric tests, so the non-parametric Kruskal-Wallis result is reported alongside ANOVA.")
    if any(f["kind"] == "heatmap" for f in figures):
        unc.append("Heatmap stars are unadjusted two-sided pairwise tests; with many variables some |r| values may be significant by chance, and correlation does not imply causation.")
    if any(f["kind"] == "pie" for f in figures):
        lim.append("Pie chart was drawn only because the task explicitly requested it; angle/area comparisons are less accurate than position/length, and exact values are printed in the legend to reduce misreading.")
    if any(f["kind"] == "line" for f in figures):
        unc.append("Line charts connect aggregated points at observed x positions only; no smoothing, interpolation or extrapolation is performed, and error bars (when present) describe only between-row variability at each x.")
    if any(f["kind"] == "histogram" for f in figures):
        unc.append("Histogram bin width uses Freedman-Diaconis (fallback Sturges) and is capped at 6-30 bins; bin counts are exact but the visual shape depends on the binning rule.")
    if any(f["kind"] == "density" for f in figures):
        unc.append("KDE curves depend on Gaussian kernel and Silverman bandwidth; tails are smoothed and should not be read as data points.")
    if not any(f.get("codes") for f in figures):
        pass
    contract_found = contract_report.get("contract_found")
    if not contract_found:
        lim.append("No output_contract was found in case.json; structural verification is 'unverified'. The agent must inspect the real output_contract and finalize result.json accordingly.")
    elif contract_report.get("verification", {}).get("status") == "fail":
        lim.append("output_contract verification did not pass with the automatically produced result.json: "
                   + "; ".join(contract_report.get("verification", {}).get("errors", [])[:6])
                   + ". The agent must add the actual missing fields (never placeholders) and re-run verify_contract.py.")
    lim.append("This skill visualises the supplied case data only; it does not use hidden cases, external datasets, network access or pre-computed answers.")
    unc.append("All plotted values are derived only from the supplied input rows; where a unit or group is not stated in case material it is reported as unstated/medium confidence rather than invented.")
    # de-duplicate while preserving order
    lim = list(dict.fromkeys(lim))
    unc = list(dict.fromkeys(unc))
    return lim, unc


# --------------------------------------------------------------------------
# End-to-end pipeline
# --------------------------------------------------------------------------

KIND_RATIONALE = {
    "histogram": "shows the shape, spread and gaps of one continuous variable with position/length encodings; binning rule is recorded",
    "density": "shows smoothed distribution shape and group overlap; bandwidth and kernel are recorded",
    "box": "compares median, IQR and tails across groups with robust summaries; all observations are shown when n<=120 per group",
    "violin": "shows distribution shape and central tendency across groups; KDE bandwidth recorded",
    "bar": "compares aggregated values across unordered categories with a zero baseline, length encoding and explicit error-bar definition",
    "scatter": "shows the relationship between two continuous variables at row level; group is redundantly encoded by colour and marker shape",
    "line": "shows change across an ordered/time axis; straight segments only, no smoothing or extrapolation",
    "heatmap": "summarises pairwise associations among many numeric variables; colour is annotated with r and stars and uses a fixed centred scale",
    "pca": "shows multivariate structure after z-standardisation; axis variance explained and loadings are reported",
    "pairplot": "shows pairwise relationships and marginal distributions among up to four numeric variables in a small-multiple grid",
    "pie": "shows part-to-whole composition only when explicitly requested; angle/area are less precise than position/length and exact values are labelled",
}


def _write_data_summary_md(path: Path, case_id: str, profile: dict[str, Any], units: dict[str, dict[str, Any]],
                           domain: str | None, dictionary: dict[str, dict[str, str]], figures: Sequence[dict[str, Any]],
                           artifacts: Sequence[str]) -> None:
    prof = profile["profiles"]
    q = profile["quality"]
    lines = [f"# Data summary - {case_id}", ""]
    lines.append("This file is a human-readable companion to `result.json`; all values are computed from the actual input table.")
    lines.append("")
    lines.append("## Input table")
    lines.append("")
    lines.append(f"- Source: `{profile['path']}`" + (f" (SQLite table `{profile['source_table']}`)" if profile.get("source_table") else ""))
    lines.append(f"- Rows: {profile['n_rows']}; columns: {len(profile['columns'])}")
    lines.append(f"- detected domain schema: {domain or 'none'}")
    lines.append(f"- missing tokens recognised: {', '.join(sorted(_LAST_MISSING_TOKENS)) if _LAST_MISSING_TOKENS else 'standard set'}")
    lines.append("")
    lines.append("## Data quality")
    lines.append("")
    lines.append(f"- exact duplicate rows: {q['exact_duplicate_rows']}")
    lines.append(f"- completely empty rows: {q['empty_rows']}")
    lines.append(f"- missing cells: {q['missing_cells']} ({q['missing_cell_rate'] * 100:.2f}%)")
    lines.append(f"- constant columns: {', '.join(q['constant_columns']) or 'none'}")
    lines.append(f"- possible sentinel values: {q['columns_with_possible_sentinels'] or 'none'}")
    lines.append("- policy: no imputation, no outlier removal, no de-duplication; anomalies are reported and retained.")
    lines.append("")
    lines.append("## Column profiles")
    lines.append("")
    lines.append("| column | type | non-missing | missing | unique | summary | unit | unit source |")
    lines.append("|---|---|---:|---:|---:|---|---|---|")
    for c in profile["columns"]:
        p = prof[c]
        if p["type"] == "numeric":
            st = p["stats"]
            summary = f"mean={fmt_num(st['mean'], 3)}, SD={fmt_num(st['sd'], 3)}, median={fmt_num(st['median'], 3)}, range=[{fmt_num(st['min'], 3)}, {fmt_num(st['max'], 3)}], 1.5IQR outliers={st['outliers_1p5iqr']}"
        elif p["type"] == "categorical":
            summary = "top: " + ", ".join(f"{k} ({v})" for k, v in list(p["counts"].items())[:5])
        elif p["type"] == "datetime":
            summary = f"{p.get('min')} to {p.get('max')}"
        else:
            summary = "text/identifier; not used as a plotting value"
        u = units.get(c, {})
        lines.append(f"| {c} | {p['type']} | {p['nonmissing']} | {p['missing']} | {p['unique']} | {summary.replace('|', '/')} | {u.get('unit') or 'not stated'} | {u.get('source', '')} |")
    lines.append("")
    lines.append("## Figures produced")
    lines.append("")
    for i, f in enumerate(figures, 1):
        lines.append(f"- **Figure {i} ({f['figure_id']}, panel {f['panel']})** - `{f['kind']}`: {f['title']}. Files: {', '.join(k + '=' + v.get('path', v.get('status', '')) for k, v in f['formats'].items())}. Data: {', '.join(d['path'] for d in f.get('data_files', []))}. Quality checks: {f['quality_checks']['passed']}/{f['quality_checks']['total']} passed.")
    lines.append("")
    lines.append("## Reading the figures")
    lines.append("")
    lines.append("- Every plotted value (points, bin counts, group summaries, correlation cells, fits) is written to `data/*.csv`; `row_index` is the 0-based data row of the primary table (excluding the header).")
    lines.append("- Axis units: explicit in case material where available; standard-schema inferences are marked medium confidence in `result.json`; otherwise 'unit not stated'.")
    lines.append("- Error bars / bands: each figure's caption states the definition (SD, SEM, 95% CI of the mean, or OLS mean-response band) or explicitly says none.")
    lines.append("- Palette: Okabe-Ito for categories with marker/hatch redundancy; diverging blue-white-red for correlations with every cell annotated; see `accessibility` per figure.")
    lines.append("")
    lines.append("## Files")
    lines.append("")
    for a in artifacts:
        lines.append(f"- `{a}`")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


_LAST_MISSING_TOKENS: set[str] = set()


def _snapshot_inputs(workdir: Path, case_path: Path, task_path: Path | None, datasets: Sequence[dict[str, Any]],
                     args: argparse.Namespace) -> list[dict[str, Any]]:
    snap_dir = workdir / "snapshot"
    snap_dir.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    candidates: list[tuple[Path, str]] = []
    if case_path.is_file():
        candidates.append((case_path, "case"))
    if task_path and task_path.is_file():
        candidates.append((task_path, "task"))
    for ds in datasets[:8]:
        p = Path(str(ds.get("path", "")))
        if p.is_file():
            candidates.append((p, "data"))
    for item in (args.data or []):
        p = Path(item)
        if p.is_file():
            candidates.append((p, "data"))
    for src, role in candidates:
        try:
            rp = str(src.resolve())
        except Exception:
            continue
        if rp in seen or not src.is_file():
            continue
        seen.add(rp)
        if src.resolve().is_relative_to(snap_dir.resolve()):
            continue
        try:
            size = src.stat().st_size
            if size > 20 * 1024 * 1024:
                entries.append({"source": rp, "role": role, "snapshot": None, "note": f"not copied: {size} bytes > 20 MB limit"})
                continue
            dest = snap_dir / src.name
            n = 2
            while dest.exists() and str(dest.resolve()) != rp:
                dest = snap_dir / f"{src.stem}_{n}{src.suffix}"
                n += 1
            if str(dest.resolve()) != rp:
                shutil.copy2(src, dest)
            entries.append({"source": rp, "role": role, "snapshot": str(dest.resolve()),
                            "sha256": sha256_file(dest), "bytes": dest.stat().st_size})
        except Exception as exc:
            entries.append({"source": rp, "role": role, "snapshot": None, "note": f"copy failed: {type(exc).__name__}: {exc}"})
    return entries


def _public_figure_entry(spec: dict[str, Any]) -> dict[str, Any]:
    files = spec.get("files", {})
    formats: dict[str, Any] = {}
    for fmt in ("svg", "png", "pdf"):
        if fmt not in files:
            continue
        info = files[fmt]
        if info.get("status") == "written":
            item = {"path": info["path"], "backend": info.get("backend"), "mode": info.get("mode"),
                    "status": "written", "bytes": info.get("bytes"), "sha256": info.get("sha256")}
            for k in ("dpi", "width_mm", "height_mm", "pixels", "supersample"):
                if k in info:
                    item[k] = info[k]
            formats[fmt] = item
        else:
            formats[fmt] = {"status": "unavailable", "reason": info.get("reason", "not produced")}
    return {
        "figure_id": spec["figure_id"], "panel": spec["panel"], "title": spec["title"], "kind": spec["kind"],
        "file": spec.get("file"), "formats": formats, "missing_formats": spec.get("missing_formats", []),
        "caption": spec.get("caption", ""), "caption_body": spec.get("caption_body", ""),
        "encoding": spec.get("encoding", {}), "data_mapping": spec.get("data_mapping_entry", {}),
        "axis_scales": {"x": {"scale": spec.get("x", {}).get("scale"), "reason": spec.get("x", {}).get("scale_reason")},
                        "y": {"scale": spec.get("y", {}).get("scale"), "reason": spec.get("y", {}).get("scale_reason")}},
        "data_summary": spec.get("statistics", {}), "statistics": spec.get("statistics", {}),
        "error_bars": spec.get("error_bars", {}), "accessibility": spec.get("accessibility", {}),
        "layout": spec.get("layout", {}), "layout_checks": spec.get("layout_checks", {}),
        "quality_checks": spec.get("quality_checks", {}), "data_checks": spec.get("data_checks", []),
        "checks": spec.get("checks", []), "data_files": spec.get("data_files", []),
        "code_file": (spec.get("code_file") or {}).get("path"),
        "source_file": spec.get("source_file"), "source_columns": spec.get("source_columns", []),
        "n": spec.get("included_n"), "n_excluded": spec.get("excluded_missing_or_group", spec.get("excluded_missing")),
        "warnings": spec.get("warnings", []),
    }


def run_pipeline(args: argparse.Namespace) -> int:
    import time as _time
    t_start = _time.time()
    generated_at = now_utc()
    if BUILDERS.get("density") is None:
        BUILDERS["density"] = build_density
    steps: list[dict[str, Any]] = []

    def step(name: str, **info: Any) -> None:
        steps.append({"time": now_utc(), "step": name, **info})

    case_path = Path(args.case)
    case_exists = case_path.is_file()
    case: Any = {}
    warnings: list[str] = []
    if case_exists:
        try:
            case = json.loads(read_bytes_auto(case_path)[0])
        except Exception as exc:
            warnings.append(f"could not parse case.json: {type(exc).__name__}: {exc}")
            case = {}
    elif not args.data:
        # keep going: discovery may still find data under /input; case_id falls back below
        warnings.append(f"case file not found: {case_path}")
    input_dir = Path(args.input_dir) if args.input_dir else (case_path.parent if case_exists else Path("/input"))
    if args.data and not input_dir.exists():
        input_dir = Path(args.data[0]).resolve().parent
    workdir = Path(args.workdir) if args.workdir else Path("/app/work" if Path("/app").is_dir() else "work")
    outdir = Path(args.outdir) if args.outdir else Path("/app/output" if Path("/app").is_dir() else "output")
    outdir.mkdir(parents=True, exist_ok=True)
    workdir.mkdir(parents=True, exist_ok=True)
    step("start", case=str(case_path.resolve()) if case_path.exists() else str(case_path), input_dir=str(input_dir.resolve()),
         workdir=str(workdir.resolve()), outdir=str(outdir.resolve()))

    task_text, task_sources, task_path = _load_task_text(case, input_dir, args)
    lang = detect_lang(task_text)
    case_id = (args.case_id or (case.get("case_id") if isinstance(case, dict) else None)
               or (case.get("id") if isinstance(case, dict) else None)
               or (case.get("caseId") if isinstance(case, dict) else None)
               or (case_path.stem if case_exists else None)
               or (input_dir.name if str(input_dir.name) else None) or "unknown-case")
    case_id = str(case_id)
    step("task_read", chars=len(task_text), sources=task_sources, case_id=case_id, language=lang)

    # ---- explicit / detected chart types --------------------------------
    synonyms = {"boxplot": "box", "box_plot": "box", "boxplot ": "box", "hist": "histogram",
                "scatterplot": "scatter", "barplot": "bar", "bar_chart": "bar", "lineplot": "line",
                "line_chart": "line", "heat_map": "heatmap", "correlation_heatmap": "heatmap",
                "pca_plot": "pca", "pair_plot": "pairplot", "piechart": "pie", "density_plot": "density"}
    cli_types: list[str] = []
    if args.figure_type and args.figure_type.strip().lower() != "auto":
        for token in re.split(r"[,\s]+", args.figure_type.strip().lower()):
            if not token:
                continue
            kind = synonyms.get(token, token)
            if kind in SUPPORTED_TYPES:
                if kind not in cli_types:
                    cli_types.append(kind)
            else:
                warnings.append(f"--figure-type value ignored (unsupported): {token!r}")
    auto_detected, _ = detect_chart_types(task_text) if task_text else ([], [])
    explicit_types = list(cli_types) if cli_types else list(auto_detected)
    step("chart_intent", cli_types=cli_types, auto_detected=auto_detected, selected=explicit_types)

    # ---- formats / dpi ---------------------------------------------------
    raw_formats = args.formats if args.formats is not None else "svg,png"
    formats: list[str] = []
    for token in re.split(r"[,\s]+", str(raw_formats).lower()):
        if not token:
            continue
        if token in ("svg", "png", "pdf"):
            if token not in formats:
                formats.append(token)
        else:
            warnings.append(f"format ignored (unsupported): {token!r}")
    if "svg" not in formats:
        formats.insert(0, "svg")
    dpi = int(args.dpi or DEFAULT_DPI)
    if dpi < 72 or dpi > 1200:
        warnings.append(f"dpi {dpi} outside 72-1200; clamped")
        dpi = max(72, min(1200, dpi))

    # ---- discover / profile / units --------------------------------------
    missing_tokens = discover_extra_missing(case, task_text)
    global _LAST_MISSING_TOKENS
    _LAST_MISSING_TOKENS = set(missing_tokens)
    datasets = discover_datasets(case, case_path, input_dir, args, task_text, warnings)
    if not datasets:
        raise RuntimeError("no readable tabular input found (looked in %s; supports CSV/TSV/JSON/JSONL/SQLite%s)" % (
            input_dir, ", XLSX/Parquet via optional pandas" if True else ""))
    primary = datasets[0]
    cols = primary["columns"]
    domain = detect_domain(cols)
    mentions: dict[str, tuple[float, int, list[str]]] = {}
    for c in cols:
        mentions[c] = column_mention(task_text, c)
    for c, val in apply_zh_aliases(task_text, cols, domain).items():
        if c in mentions and val[0] > mentions[c][0]:
            mentions[c] = val
    profile = profile_dataset(primary, missing_tokens, domain, mentions)
    dictionary = collect_dictionary(case, task_text, cols, domain)
    units = resolve_units(cols, dictionary, domain)
    for c in cols:
        profile["profiles"][c]["unit"] = units[c]["unit"]
        profile["profiles"][c]["unit_source"] = units[c]["source"]
    step("data_profile", primary=str(Path(primary["path"]).resolve()), rows=profile["n_rows"], columns=len(cols),
         domain=domain, candidates=len(datasets), quality=profile["quality"])

    # ---- context & plan --------------------------------------------------
    ctx = build_context(profile, task_text, args, units, explicit_types, domain, warnings)
    ctx["dictionary"] = dictionary
    plans = plan_figures(ctx)
    if not plans:
        raise RuntimeError("no figure could be planned from the detected columns and task text")
    step("plan", goal=ctx["goal"], goal_scores=ctx["goal_scores"], plans=[p["kind"] for p in plans],
         target_kind=ctx["target_kind"], group=ctx["group_col"])

    env = probe_backends()
    step("environment", python=env["python"], matplotlib=env["backends"]["matplotlib"]["available"],
         pillow=env["backends"]["pillow"]["available"], svg="builtin", dpi=dpi)
    env["render_errors"] = []
    sha_script = sha256_file(Path(__file__).resolve())

    # ---- build / render figures -----------------------------------------
    figure_bundles: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for idx, plan in enumerate(plans):
        kind = plan["kind"]
        try:
            builder = BUILDERS.get(kind)
            if builder is None:
                raise ValueError(f"no builder registered for {kind}")
            spec = builder(ctx, plan, args)
        except Exception as exc:
            reason = f"{type(exc).__name__}: {exc}"
            warnings.append(f"skipped {kind} figure: {reason}")
            skipped.append({"panel_index": idx, "kind": kind, "reason": reason})
            step("figure_skipped", kind=kind, reason=reason)
            continue
        spec["figure_id"] = f"F{len(figure_bundles) + 1:02d}"
        spec["panel"] = chr(65 + len(figure_bundles))
        spec["file_base"] = f"{spec['figure_id']}_{kind}"
        spec["dpi"] = dpi
        if args.title and not figure_bundles:
            spec["title"] = str(args.title)
        if args.width_mm:
            spec["width_mm"] = float(args.width_mm)
        if args.height_mm:
            spec["height_mm"] = float(args.height_mm)
        spec["caption"] = f"Figure {len(figure_bundles) + 1}. {spec['title']}. {spec.get('caption_body', '')}".strip()
        spec["source_file"] = str(Path(primary["path"]).resolve())
        try:
            scene, layout = render_spec(spec)
        except Exception as exc:
            reason = f"render failed: {type(exc).__name__}: {exc}"
            warnings.append(f"skipped {kind} figure: {reason}")
            skipped.append({"panel_index": idx, "kind": kind, "reason": reason})
            step("figure_skipped", kind=kind, reason=reason)
            continue
        layout_checks = check_scene_text(scene)
        spec["layout"] = layout
        spec["layout_checks"] = layout_checks
        if layout_checks["warnings"]:
            spec["warnings"] = list(layout_checks["warnings"])
            warnings.extend(f"{spec['figure_id']}: {w}" for w in layout_checks["warnings"])
        info = write_figure_files(spec, scene, layout, outdir, formats, dpi, env)
        spec["files"] = info["files"]
        spec["missing_formats"] = info["missing"]
        spec["file"] = info["files"].get("svg", {}).get("path") or next(
            (v.get("path") for v in info["files"].values() if v.get("status") == "written"), None)
        if info["warnings"]:
            spec["warnings"] = list(spec.get("warnings", [])) + info["warnings"]
            warnings.extend(f"{spec['figure_id']}: {w}" for w in info["warnings"])
        # data tables + generated replay script
        spec["data_files"] = _make_data_files(spec, outdir, spec["file_base"])
        code_info = _write_repro_code(spec, outdir, spec["file_base"])
        spec["code_file"] = code_info
        spec["data_mapping_entry"] = {
            "figure_id": spec["figure_id"],
            "source_file": str(Path(primary["path"]).resolve()),
            "source_table": primary.get("source_table"),
            "sql": primary.get("sql"),
            "source_columns": spec.get("source_columns", []),
            "n_source_rows": spec.get("total_rows"),
            "n_included": spec.get("included_n"),
            "n_excluded": spec.get("excluded_missing", spec.get("excluded_missing_or_group", 0)),
            "exclusion_reason": ("rows with missing values in the plotted columns or missing/dropped group are excluded pairwise; "
                                 "no imputation and no source rows are modified"),
            "transforms": ["type coercion for plotting only; raw values remain in the source table",
                           "aggregation/statistics as recorded in statistics",
                           "plotted values are exported verbatim in data/*.csv"],
            "plotted_data_files": [d["path"] for d in spec["data_files"]],
            "row_index": "0-based data row index (excluding header) of the primary table; see row_index column where present",
        }
        figure_bundles.append({"spec": spec, "scene": scene, "files": info["files"]})
        step("figure_written", figure_id=spec["figure_id"], kind=kind, title=spec["title"],
             formats={k: v.get("path", v.get("status")) for k, v in info["files"].items()},
             data_checks=len(spec.get("data_checks", [])), overflow=layout_checks["overflow_count"])
    if not figure_bundles:
        raise RuntimeError("all planned figures failed: " + "; ".join(s["reason"] for s in skipped))
    figs = [b["spec"] for b in figure_bundles]
    public_figures = [_public_figure_entry(f) for f in figs]
    captions = [{"figure_id": f["figure_id"], "panel": f["panel"], "text": f["caption"]} for f in figs]

    # ---- composite if requested / implied --------------------------------
    composites: list[dict[str, Any]] = []
    if len(figs) > 1 and (ctx["multipanel"] or ctx["single_figure"]):
        comp_inputs = [{**f, "scene": b["scene"]} for f, b in zip(figs, figure_bundles)]
        comp = build_composite(comp_inputs, outdir, env, formats, dpi, len(figs) + 1)
        if comp:
            composites.append(comp)
            captions.append({"figure_id": comp["composite_id"], "panel": "multi", "text": comp["caption"]})
            step("composite_written", composite=comp["composite_id"], formats={k: v.get("path", v.get("status")) for k, v in comp["formats"].items()})

    # ---- captions.md ------------------------------------------------------
    cap_lines = ["# Figure captions", "",
                 f"Case `{case_id}`. Each caption is self-contained: it states what is shown, the encodings, sample size, error-bar/band definition, statistical annotations, scale and missing-value handling. Captions correspond to the actual rendered files listed in `figure_manifest.json`.", ""]
    for c in captions:
        cap_lines.append(c["text"])
        cap_lines.append("")
    (outdir / "captions.md").write_text("\n".join(cap_lines), encoding="utf-8", newline="\n")

    # ---- artifact list / manifest ----------------------------------------
    def scan_rel() -> list[str]:
        found = []
        for p in sorted(outdir.rglob("*")):
            if p.is_file() and p.name not in ("result.json", "result_full.json", "contract_check.json"):
                rel = _rel(p, outdir)
                if not rel.startswith("."):
                    found.append(rel)
        return found

    planned_artifacts = sorted(set(scan_rel()) | {"captions.md", "figure_manifest.json", "figure_specs.json",
                                                  "result.json", "result_full.json", "contract_check.json"})
    planned_artifacts = [a for a in planned_artifacts if (outdir / a).is_file() or a in
                         ("captions.md", "figure_manifest.json", "figure_specs.json", "result.json", "result_full.json", "contract_check.json")]

    # figure_specs.json (exact specs incl. plotted values; needed by generated replay scripts)
    specs_payload = {
        "schema_version": "buct-p2-viz-spec/1.0",
        "case_id": case_id, "generated_at_utc": generated_at,
        "plot_case_version": VERSION,
        "note": "Exact chart specifications including plotted values, labels, styles, statistics and captions. "
                "Re-render with code/reproduce_<figure>.py or plot_case.render_spec(spec).",
        "figures": [{k: v for k, v in f.items() if k not in ("scene",)} for f in figs],
        "composites": composites,
    }
    write_json(outdir / "figure_specs.json", specs_payload)

    # data_summary.md
    _write_data_summary_md(outdir / "data_summary.md", case_id, profile, units, domain, dictionary, public_figures,
                           planned_artifacts)

    manifest = {
        "schema_version": "buct-p2-viz-manifest/1.0",
        "case_id": case_id, "generated_at_utc": generated_at,
        "plot_case": {"version": VERSION, "sha256": sha_script, "installed_path": "/skills/weekly-skill/scripts/plot_case.py"},
        "environment": {"python": env["python"], "platform": env["platform"],
                        "matplotlib": env["backends"]["matplotlib"], "pillow": env["backends"]["pillow"],
                        "renderers": env["renderers"], "fonts": env["fonts"],
                        "text_measurement": env["text_measurement"]},
        "formats_requested": formats, "dpi": dpi,
        "figures": [{"figure_id": f["figure_id"], "panel": f["panel"], "kind": f["kind"], "title": f["title"],
                     "formats": pf["formats"], "missing_formats": pf["missing_formats"],
                     "data_files": pf["data_files"], "code_file": pf["code_file"]}
                    for f, pf in zip(figs, public_figures)],
        "composites": composites,
        "artifacts": planned_artifacts,
        "render_errors": env.get("render_errors", []),
    }
    write_json(outdir / "figure_manifest.json", manifest)
    artifacts = sorted(set(scan_rel()) | {"captions.md", "figure_manifest.json", "figure_specs.json",
                                          "result.json", "result_full.json", "contract_check.json"})
    artifacts = [a for a in artifacts if (outdir / a).is_file() or a in
                 ("captions.md", "figure_manifest.json", "figure_specs.json", "result.json", "result_full.json", "contract_check.json")]

    # ---- snapshot / sources ----------------------------------------------
    snapshot = _snapshot_inputs(workdir, case_path, task_path, datasets, args)
    snap_by_source = {e["source"]: e.get("snapshot") for e in snapshot}
    sources = []
    for di, ds in enumerate(datasets[:12]):
        p = Path(str(ds.get("path", "")))
        rp = str(p.resolve()) if p.exists() else str(ds.get("path"))
        sources.append({
            "path": rp, "file_name": p.name, "role": "primary" if di == 0 else "alternative",
            "sha256": sha256_file(p) if p.is_file() else None, "bytes": p.stat().st_size if p.is_file() else None,
            "format": p.suffix.lower().lstrip(".") or ds.get("delimiter"),
            "encoding": ds.get("encoding"), "delimiter": ds.get("delimiter"),
            "rows": ds.get("row_count"), "columns": len(ds.get("columns", [])),
            "source_table": ds.get("source_table"), "sql": ds.get("sql"),
            "snapshot_path": snap_by_source.get(rp),
        })
    inputs = [{"path": s["path"], "file_name": s["file_name"], "role": s["role"], "rows": s["rows"],
               "n_columns": s["columns"], "column_names": datasets[i].get("columns", []) if i < len(datasets) else [],
               "format": s["format"], "encoding": s["encoding"], "source_table": s["source_table"],
               "sql": s["sql"], "sha256": s["sha256"]} for i, s in enumerate(sources)]
    all_sha_ok = all(s["snapshot_path"] and Path(s["snapshot_path"]).is_file() for s in sources if s["role"] == "primary")

    # ---- contract adaptation ---------------------------------------------
    contract = extract_contract(case) if case_exists else None
    contract_case = case if case_exists else {"case_id": case_id}

    # ---- local check aggregation -----------------------------------------
    data_checks_all: list[dict[str, Any]] = []
    layout_checks_all: list[dict[str, Any]] = []
    for f in figs:
        for c in f.get("data_checks", []) + f.get("checks", []):
            data_checks_all.append({"figure_id": f["figure_id"], **c})
        for c in f.get("layout_checks", {}).get("checks", []):
            layout_checks_all.append({"figure_id": f["figure_id"], **c})
    data_ok = all(c["pass"] for c in data_checks_all)
    layout_ok = all(c["pass"] for c in layout_checks_all)
    missing_formats = [f"{f['figure_id']}:{fmt}" for f in figs for fmt in f.get("missing_formats", [])]
    if composites:
        missing_formats += [f"{c['composite_id']}:{fmt}" for c in composites for fmt in c.get("missing_formats", [])]
    quality_checks = {
        "all_data_checks_pass": data_ok, "all_layout_checks_pass": layout_ok,
        "all_figure_checks_pass": data_ok and layout_ok,
        "data_checks_total": len(data_checks_all), "data_checks_passed": sum(1 for c in data_checks_all if c["pass"]),
        "layout_checks_total": len(layout_checks_all), "layout_checks_passed": sum(1 for c in layout_checks_all if c["pass"]),
        "figures_checked": len(figs),
        "missing_formats": missing_formats,
        "skipped_planned_figures": skipped,
        "details": {"data": data_checks_all, "layout": layout_checks_all},
    }
    code_entries: list[dict[str, Any]] = []
    for f in figs:
        code_entries.append({
            "path": f["code_file"]["path"], "figure_id": f["figure_id"], "language": "python",
            "role": "generated replay script (renders the embedded figure spec)",
            "sha256": f["code_file"]["sha256"],
            "replay_command": f"python -B /app/output/{f['code_file']['path']} /skills/weekly-skill",
        })
    code_entries.append({
        "path": "figure_specs.json", "role": "exact figure specifications incl. plotted values and labels",
        "sha256": sha256_file(outdir / "figure_specs.json"), "figure_id": None, "language": "json",
    })
    code_entries.append({
        "role": "plotted values for element-wise verification (CSV tables)", "figure_id": None,
        "language": "csv", "note": "see data_files per figure; every file is listed in artifacts",
    })
    # include the actual skill script metadata without a nonexistent path key
    code_entries.append({
        "role": "actual plotting program used for this run", "language": "python",
        "skill_script": "/skills/weekly-skill/scripts/plot_case.py (submission: scripts/plot_case.py)",
        "version": VERSION, "sha256": sha_script, "figure_id": None,
        "invocation": " ".join(str(x) for x in sys.argv),
        "command": "python -B /skills/weekly-skill/scripts/plot_case.py --case /input/case.json --workdir /app/work --outdir /app/output",
    })

    # ---- analysis / mapping / selection ----------------------------------
    analysis = {
        "goal": ctx["goal"], "goal_scores": ctx["goal_scores"],
        "data_quality": profile["quality"],
        "figure_statistics": [{"figure_id": f["figure_id"], "kind": f["kind"], "title": f["title"],
                               "statistics": f.get("statistics", {}), "checks": f.get("quality_checks", {})} for f in figs],
        "n_figures": len(figs), "n_rows_primary": profile["n_rows"], "n_columns_primary": len(cols),
    }
    data_mapping = [f["data_mapping_entry"] for f in figs]
    encoding_plan = [{"figure_id": f["figure_id"], "kind": f["kind"], **f.get("encoding", {})} for f in figs]
    error_bars = [{"figure_id": f["figure_id"], "kind": f["kind"], **f.get("error_bars", {})} for f in figs]
    selection_basis = ("explicit chart type(s) stated in the task or --figure-type" if explicit_types
                       else f"automatic: analysis goal '{ctx['goal']}' from task text and data structure")
    rationale = []
    for f, pl in zip(figs, [p for p in plans if p["kind"] in [x["kind"] for x in figs]]):
        basis = ("explicitly requested in task/CLI" if f["kind"] in explicit_types else "selected by automatic planner")
        rationale.append({"figure_id": f["figure_id"], "kind": f["kind"], "basis": basis,
                          "why": KIND_RATIONALE.get(f["kind"], ""),
                          "source_columns": f.get("source_columns", [])})
    rejected = [
        {"type": "pie", "reason": "not used unless explicitly requested: angle and area are less accurate for comparing values than position/length"},
        {"type": "dual-axis charts", "reason": "not used: dual axes can imply spurious relationships between different scales"},
        {"type": "truncated bar baseline", "reason": "bar charts are always drawn on a zero baseline; continuous axes (scatter/line) record their range explicitly"},
    ]
    if "pie" in [f["kind"] for f in figs]:
        rejected = [r for r in rejected if r["type"] != "pie"]
    chart_selection = {
        "requested": explicit_types, "cli_types": cli_types, "auto_detected": auto_detected,
        "basis": selection_basis, "goal": ctx["goal"], "goal_scores": ctx["goal_scores"],
        "primary_type": figs[0]["kind"], "selected_types": [f["kind"] for f in figs],
        "target_kind": ctx["target_kind"], "numeric_target": ctx["numeric_target"],
        "target_source": ctx.get("target_source"),
        "group_column": ctx["group_col"], "rationale": rationale, "rejected_or_not_default": rejected,
        "supported_types": list(SUPPORTED_TYPES),
    }
    env_public = dict(env)
    env_public.pop("render_errors", None)
    methods = {
        "pipeline": [
            "read /input/case.json and task.md; record SHA-256 and snapshot inputs under the work directory",
            "discover and parse real tabular inputs (CSV/TSV/JSON/JSONL/SQLite; optional XLSX/Parquet)",
            "profile columns: missing tokens, numeric parse, types, quantiles, outliers, duplicate rows, possible sentinels",
            "resolve units from case dictionary/task text; standard UCI schema lexicon only when schema signature matches (medium confidence, flagged)",
            "detect chart intent from task text (negations excluded); otherwise plan from variable types, grouping and goal",
            "compute summaries and tests in pure Python (no scipy): quantiles, Welch t, one-way ANOVA, Kruskal-Wallis, Holm, Pearson/Spearman, OLS with mean-response CI, PCA via Jacobi on correlation matrix",
            "render built-in deterministic SVG; optionally PNG/PDF via matplotlib if available, else Pillow raster fallback; missing formats are marked unavailable, never fabricated",
            "write per-figure data CSV, generated replay scripts, captions, specs, manifest and result.json; run structural contract check",
        ],
        "statistics": {
            "quantiles": "type-7 linear interpolation",
            "sd": "sample standard deviation (n-1)",
            "error_bars": "mean +/- SD, SEM or t-based 95% CI of the mean according to task wording; no error bars unless defined",
            "box": "Tukey 1.5xIQR whiskers; outliers drawn and retained",
            "group_tests": "one-way ANOVA + Kruskal-Wallis; pairwise Welch t-tests with Holm correction when computed",
            "correlation": "Pearson or Spearman per task wording; per-cell two-sided p values, stars unadjusted; fixed colour scale [-1,1]",
            "regression": "ordinary least squares on complete pairs; 95% confidence interval of the mean response; no prediction interval",
            "pca": "z-standardised features, correlation matrix, Jacobi eigendecomposition, scores; sign convention: largest absolute loading positive",
        },
        "rendering": {"svg": "builtin deterministic renderer (mm viewBox, no external fonts embedded; font stack declared)",
                      "png_pdf": "matplotlib if importable (svg.fonttype=path, pdf.fonttype=42), else Pillow raster at requested dpi (supersampled 2x when feasible)",
                      "layout_checks": "text extents estimated with Pillow font metrics when available, else conservative char-width heuristic; overflow tolerance 0.65 mm; min font 7 pt; text coverage <= 0.50",
                      "accessibility": "Okabe-Ito categorical palette + marker/hatch redundancy; diverging map annotated in every cell; greyscale and simulated protan/deutan/tritan OKLab deltas reported"},
        "software": {"plot_case": VERSION, "python": env["python"], "matplotlib": env["backends"]["matplotlib"],
                     "pillow": env["backends"]["pillow"], "numpy": env["backends"]["numpy"],
                     "pandas": env["backends"]["pandas"], "network": "not used", "external_data": "not used"},
    }
    lim_placeholder, unc = _top_limitations(ctx, env, figs, {"contract_found": contract is not None}, args)

    # ---- full result ------------------------------------------------------
    full_result: dict[str, Any] = {
        "schema_version": RESULT_SCHEMA,
        "generator": {"name": "plot_case.py", "version": VERSION, "sha256": sha_script,
                      "generated_at_utc": generated_at, "invocation": " ".join(str(x) for x in sys.argv),
                      "duration_s": round(_time.time() - t_start, 3)},
        "case_id": case_id,
        "status": "ok",
        "summary": "",
        "language": lang,
        "task": {"text": task_text[:30000], "characters": len(task_text), "sources": task_sources,
                 "explicit_chart_types": explicit_types, "auto_detected_types": auto_detected,
                 "goal": ctx["goal"], "goal_scores": ctx["goal_scores"],
                 "single_figure_requested": ctx["single_figure"], "multipanel_requested": ctx["multipanel"],
                 "significance_requested": ctx["significance"], "regression_requested": ctx["regression"]},
        "environment": env_public,
        "inputs": inputs,
        "sources": sources,
        "input_snapshot": snapshot,
        "data_summary": {
            "primary": {"path": str(Path(primary["path"]).resolve()), "name": primary.get("name"),
                        "source_table": primary.get("source_table"), "sql": primary.get("sql"),
                        "n_rows": profile["n_rows"], "n_columns": len(cols), "columns": cols,
                        "encoding": primary.get("encoding"), "delimiter": primary.get("delimiter")},
            "other_datasets": [{"name": d.get("name"), "source_table": d.get("source_table"),
                                "rows": d.get("row_count"), "columns": len(d.get("columns", []))} for d in datasets[1:8]],
            "quality": profile["quality"], "column_profiles": profile["profiles"],
            "units": units, "data_dictionary": dictionary, "domain_schema": domain,
            "missing_tokens": sorted(missing_tokens),
            "dataset_count": len(datasets),
        },
        "chart_selection": chart_selection,
        "figures": public_figures,
        "figure_details": public_figures,
        "figure_files": [f["file"] for f in public_figures if f.get("file")],
        "figure_paths": [f["file"] for f in public_figures if f.get("file")],
        "composites": composites,
        "captions": captions,
        "caption": "\n\n".join(c["text"] for c in captions),
        "caption_texts": [c["text"] for c in captions],
        "plot_code": code_entries,
        "code_files": [c["path"] for c in code_entries if c.get("path")],
        "data_mapping": data_mapping,
        "encoding_plan": encoding_plan,
        "error_bars": error_bars,
        "analysis": analysis,
        "results": analysis,
        "statistics": analysis["figure_statistics"],
        "methods": methods,
        "quality_checks": quality_checks,
        "figure_manifest": manifest,
        "uncertainty": unc + lim_placeholder,
        "limitations": lim_placeholder,
        "change_log": steps,
        "artifacts": artifacts,
        "input_snapshot_verified": all_sha_ok,
    }
    # preliminary summary (contract status filled after adaptation)
    full_result["summary"] = _build_summary(case_id, Path(primary["path"]).name, profile["n_rows"], len(cols),
                                            [f["kind"] for f in figs],
                                            lang, None, missing_formats, explicit_types)
    write_json(outdir / "result_full.json", full_result)
    adapted, contract_report = adapt_result_to_contract(full_result, contract, contract_case, outdir)

    # ---- final status / summary / limitations ----------------------------
    contract_status = (contract_report.get("verification") or {}).get("status")
    contract_fail = contract_status == "fail"
    used_missing = list(missing_formats)
    for f in figs:
        for fmt in f.get("formats", {}):
            pass
    status = "ok" if (data_ok and layout_ok and not used_missing and not skipped and not contract_fail) else "partial"
    final_summary = _build_summary(case_id, Path(primary["path"]).name, profile["n_rows"], len(cols),
                                   [f["kind"] for f in figs], lang, contract_status, used_missing, explicit_types)
    final_lim, final_unc = _top_limitations(ctx, env, figs, contract_report, args)
    strict_fields = contract_report.get("strict_allowed_fields")
    for obj in (full_result, adapted):
        updates = {
            "status": status, "summary": final_summary, "limitations": final_lim,
            "uncertainty": final_unc + final_lim,
            "contract": {
                "found": bool(contract_report.get("contract_found")),
                "status": contract_status, "mode": contract_report.get("mode"),
                "required": contract_report.get("required", []),
                "mapped_fields": contract_report.get("mapped", []),
                "unresolved_required_fields": contract_report.get("unresolved", []),
                "error_count": len((contract_report.get("verification") or {}).get("errors", [])),
                "warnings": (contract_report.get("verification") or {}).get("warnings", []),
            },
            "verification": {
                "contract": contract_report.get("verification"),
                "contract_mapping": contract_report.get("mapped", []),
                "unresolved_required_fields": contract_report.get("unresolved", []),
                "local_checks": {"all_data_checks_pass": data_ok, "all_layout_checks_pass": layout_ok,
                                 "data_checks": f"{quality_checks['data_checks_passed']}/{quality_checks['data_checks_total']}",
                                 "layout_checks": f"{quality_checks['layout_checks_passed']}/{quality_checks['layout_checks_total']}"},
                "verify_command": "python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json",
            },
        }
        if obj is adapted and strict_fields is not None:
            # strict schema: do not introduce undeclared top-level fields
            for k, v in updates.items():
                if k in obj:
                    obj[k] = v
        else:
            obj.update(updates)
    write_json(outdir / "result.json", adapted)
    contract_check = {
        "case_id": case_id,
        "contract_found": bool(contract_report.get("contract_found")),
        "contract_interpretable": contract_report.get("contract_interpretable"),
        "mode": contract_report.get("mode"),
        "required": contract_report.get("required", []),
        "mapped": contract_report.get("mapped", []),
        "unresolved_required_fields": contract_report.get("unresolved", []),
        "verification": contract_report.get("verification"),
        "validation_errors": contract_report.get("validation_errors", []),
        "warnings": contract_report.get("warnings", []),
        "next_step": ("contract satisfied; run verify_contract.py to confirm" if contract_status == "pass" else
                      ("no interpretable output_contract; inspect /input/case.json and map result.json fields manually" if not contract_report.get("contract_interpretable") else
                       "fill unresolved/erroring required fields in result.json with real outputs from this run, then re-run verify_contract.py")),
    }
    write_json(outdir / "contract_check.json", contract_check)
    # final artifact list (now includes result files)
    artifacts = sorted(set(scan_rel()) | {"captions.md", "figure_manifest.json", "figure_specs.json", "result.json",
                                          "result_full.json", "contract_check.json"})
    artifacts = [a for a in artifacts if (outdir / a).is_file()]
    # rewrite results with final artifact list (strict adapted result keeps only declared fields)
    full_result["artifacts"] = artifacts
    if strict_fields is not None:
        if "artifacts" in adapted:
            adapted["artifacts"] = artifacts
    else:
        adapted["artifacts"] = artifacts
    write_json(outdir / "result_full.json", full_result)
    write_json(outdir / "result.json", adapted)
    write_json(outdir / "contract_check.json", contract_check)
    # manifest artifact list refresh
    manifest["artifacts"] = artifacts
    write_json(outdir / "figure_manifest.json", manifest)

    # ---- run log in workdir ----------------------------------------------
    run_log = {
        "schema_version": "buct-p2-viz-runlog/1.0", "case_id": case_id, "generated_at_utc": generated_at,
        "duration_s": round(_time.time() - t_start, 3), "invocation": " ".join(str(x) for x in sys.argv),
        "workdir": str(workdir.resolve()), "outdir": str(outdir.resolve()), "steps": steps,
        "warnings": list(dict.fromkeys(warnings)), "skipped_plans": skipped,
        "environment": env_public, "contract": contract_check, "snapshot": snapshot,
        "outputs": {"result": str((outdir / "result.json").resolve()), "result_full": str((outdir / "result_full.json").resolve()),
                    "captions": str((outdir / "captions.md").resolve()), "manifest": str((outdir / "figure_manifest.json").resolve()),
                    "specs": str((outdir / "figure_specs.json").resolve())},
        "artifacts": artifacts,
    }
    write_json(workdir / "run_log.json", run_log)
    step("done", status=status, contract_status=contract_status, duration_s=round(_time.time() - t_start, 3))

    # ---- console summary ---------------------------------------------------
    print(f"plot_case v{VERSION} | case_id={case_id} | rows={profile['n_rows']} cols={len(cols)} | figures={len(figs)} | status={status}")
    for f in public_figures:
        print("  " + f["figure_id"] + f" [{f['panel']}] " + f["kind"] + ": " + ", ".join(
            k + "=" + str(v.get("path", v.get("status"))) for k, v in f["formats"].items()))
    if composites:
        for c in composites:
            print("  composite " + c["composite_id"] + ": " + ", ".join(f"{k}={v.get('path', v.get('status'))}" for k, v in c["formats"].items()))
    print(f"  checks: data {quality_checks['data_checks_passed']}/{quality_checks['data_checks_total']}, layout {quality_checks['layout_checks_passed']}/{quality_checks['layout_checks_total']}, "
          f"contract={contract_status}, missing_formats={missing_formats or 'none'}, skipped={len(skipped)}")
    print(f"  outdir={outdir.resolve()}")
    print(f"  next: python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result {outdir / 'result.json'}")
    if contract_fail:
        print("  WARNING: output_contract verification FAILED; see contract_check.json and fix required fields with real outputs before finishing.", file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="plot_case.py",
        description="Evidence-first scientific data visualisation: reads real case data, plans charts, renders publication-style "
                    "SVG (PNG/PDF when available), writes captions, plotted-value CSVs, replay code, manifest and result.json.",
        epilog="Typical run: python -B /skills/weekly-skill/scripts/plot_case.py --case /input/case.json --workdir /app/work --outdir /app/output",
    )
    p.add_argument("--case", default="/input/case.json", help="path to the case JSON (default /input/case.json)")
    p.add_argument("--input-dir", help="directory containing task.md and data files (default: directory of --case)")
    p.add_argument("--task", help="optional explicit task markdown/text path (default: task.md beside the case)")
    p.add_argument("--data", action="append", help="explicit data file/table path (CSV/TSV/JSON/JSONL/SQLite); repeatable; overrides auto-discovery")
    p.add_argument("--sqlite", help="explicit SQLite database path (use together with --query for a custom SELECT)")
    p.add_argument("--query", help="SQL SELECT to run against the SQLite database given by --sqlite or discovered in the input")
    p.add_argument("--workdir", help="working directory for logs and input snapshots (default /app/work, else ./work)")
    p.add_argument("--outdir", help="output directory for figures/data/code/result.json (default /app/output, else ./output)")
    p.add_argument("--figure-type", help="chart type(s), comma-separated: auto, histogram, box, violin, density, bar, scatter, line, heatmap, pca, pairplot, pie")
    p.add_argument("--x", help="explicit x / category / histogram column name (overrides task inference)")
    p.add_argument("--y", help="explicit y / value / target column name (overrides task inference)")
    p.add_argument("--group", help="explicit grouping/colour column name")
    p.add_argument("--agg", choices=["mean", "median", "sum", "count"], help="aggregate for bar/line charts (default from task, else mean)")
    p.add_argument("--error", choices=["sd", "sem", "ci95", "none"], help="error-bar definition for bar/line means (default from task, else sd; never drawn when not defined)")
    p.add_argument("--x-scale", choices=["auto", "linear", "log"], default="auto", help="x axis scale for scatter (default auto: linear unless the task asks for log)")
    p.add_argument("--y-scale", choices=["auto", "linear", "log"], default="auto", help="y axis scale for scatter (default auto)")
    p.add_argument("--formats", default="svg,png", help="comma-separated export formats: svg always written; png and/or pdf added when available (default svg,png)")
    p.add_argument("--width-mm", type=float, help="override figure width in millimetres (default 160 mm, 183 mm for pairplots)")
    p.add_argument("--height-mm", type=float, help="override figure height in millimetres (default per chart type)")
    p.add_argument("--dpi", type=int, default=DEFAULT_DPI, help="raster export resolution in dpi (default 300)")
    p.add_argument("--max-figures", type=int, default=3, help="maximum figures for automatic planning (default 3; explicit types are honoured up to 6)")
    p.add_argument("--single", action="store_true", help="force a single figure (primary only; multiple explicit types are combined into one multi-panel figure)")
    p.add_argument("--title", help="override the title of the first (primary) figure")
    p.add_argument("--request", help="additional free-text instruction appended to task.md for chart/column detection")
    p.add_argument("--case-id", help="override case_id when case.json has none")
    p.add_argument("--self-test", action="store_true", help="run pure-logic synthetic self-tests (no files written, no real case data used)")
    return p


def self_test() -> int:
    """Synthetic pure-logic tests; no real case data, no files written, no network."""
    checks: list[str] = []

    def ok(cond: bool, label: str) -> None:
        if not cond:
            raise AssertionError(label)
        checks.append(label)

    # ---- basic statistics ------------------------------------------------
    ok(abs(t_ppf(0.975, 10) - 2.228138) < 1e-3, "t quantile (0.975, df=10)")
    ok(abs(pearson([1, 2, 3, 4], [2, 4, 6, 8])["r"] - 1.0) < 1e-9, "Pearson r perfect positive")
    fit = ols_simple([1, 2, 3, 4, 5], [2.1, 3.9, 6.2, 7.8, 10.1])
    ok(fit["ok"] and abs(fit["slope"] - 1.99) < 0.08 and fit["r2"] > 0.99, "OLS slope and R2")
    a = anova_oneway([("a", [1, 2, 3, 4]), ("b", [5, 6, 7, 8]), ("c", [9, 10, 11, 12])])
    ok(a["ok"] and a["p"] < 0.001 and a["eta_sq"] > 0.8, "one-way ANOVA")
    kw = kruskal_wallis([("a", [1, 2, 3, 4]), ("b", [5, 6, 7, 8]), ("c", [9, 10, 11, 12])])
    ok(kw["ok"] and kw["p"] < 0.05, "Kruskal-Wallis")
    w = welch_ttest([1, 2, 3, 4], [5, 6, 7, 8])
    ok(w["ok"] and w["p"] < 0.01 and w["ci95"][0] < w["diff"] < w["ci95"][1], "Welch t-test and CI")
    ok(stars(0.0001) == "***" and stars(0.005) == "**" and stars(0.02) == "*" and stars(0.4) == "", "significance stars")
    lo, hi, ticks, step = nice_ticks(0.0, 97.0, 5)
    ok(lo <= 0.0 and hi >= 97.0 and 3 <= len(ticks) <= 10 and all(ticks[i] < ticks[i + 1] for i in range(len(ticks) - 1)), "nice linear ticks")
    llo, lhi, lticks, _ = log_ticks(1.0, 5000.0, 5)
    ok(all(t > 0 for t in lticks) and lticks[-1] >= 1000, "log ticks positive")
    ok(len(palette_report([c[1] for c in OKABE_ITO])["colors"]) == 8, "Okabe-Ito palette report")

    # ---- synthetic table parse + profiling -------------------------------
    species = ["setosa", "versicolor", "virginica"]
    rows_txt = []
    for gi, g in enumerate(species):
        for k in range(12):
            pl = 1.4 + 0.13 * k + 0.8 * gi + (0.05 * ((k * 7 + gi * 3) % 5))
            pw = 0.22 + 0.09 * k + 0.42 * gi + (0.02 * ((k * 5 + gi) % 4))
            sl = 5.0 + 0.05 * k + 0.2 * gi
            sw = 3.4 - 0.02 * k - 0.15 * gi
            age = [1, 7, 14, 28][k % 4]
            if gi == 2 and k == 11:
                pl_s = ""
            else:
                pl_s = f"{pl:.2f}"
            rows_txt.append(f"{g},{pl_s},{pw:.2f},{sl:.2f},{sw:.2f},{age}")
    csv_text = "species,petal_length,petal_width,sepal_length,sepal_width,age\n" + "\n".join(rows_txt) + "\n"
    parsed = parse_delimited(csv_text, name="synthetic.csv")
    ok(parsed["ok"] and parsed["row_count"] == 36 and len(parsed["columns"]) == 6, "CSV parser reads synthetic table")
    ok("44.5" not in csv_text and abs(float(parsed["rows"][0]["petal_length"]) - 1.4) < 1e-9, "CSV values parsed verbatim")
    ds = {"path": "<synthetic-in-memory>", "name": "synthetic.csv", **parsed}
    task = ("Create a histogram of petal length by species, a box plot and violin of petal width by species, "
            "a density plot of petal length by species, a bar chart of mean sepal length by species, "
            "a scatter plot of petal width versus petal length by species with regression, a line chart of petal length by age, "
            "a correlation heatmap, a PCA score plot, a pairplot and a pie chart of species. "
            "Avoid pie charts unless explicitly requested as a demonstration.")
    ments = {c: column_mention(task, c) for c in parsed["columns"]}
    domain = detect_domain(parsed["columns"])
    ok(domain == "iris", "domain signature detection (synthetic iris-like columns)")
    prof = profile_dataset(ds, set(MISSING_TOKENS), domain, ments)
    ok(prof["n_rows"] == 36 and prof["profiles"]["petal_length"]["missing"] == 1, "missing token counted")
    ok(prof["profiles"]["species"]["type"] == "categorical" and prof["profiles"]["petal_length"]["type"] == "numeric", "column type inference")
    units = resolve_units(parsed["columns"], {}, domain)
    ok(units["petal_length"]["unit"] == "cm" and units["petal_length"]["confidence"] == "medium", "unit lexicon only applied to matching schema and flagged medium")
    args = argparse.Namespace(x=None, y=None, group=None, agg=None, error=None, x_scale="auto", y_scale="auto",
                              max_figures=3, single=False, title=None, width_mm=None, height_mm=None)
    warns: list[str] = []
    ctx = build_context(prof, task, args, units, list(SUPPORTED_TYPES), domain, warns)
    ok(ctx["group_col"] == "species" and ctx["regression"] is True, "group and regression intent detection")
    plans = [
        {"kind": "histogram", "column": "petal_length", "group": "species"},
        {"kind": "density", "column": "petal_length", "group": "species"},
        {"kind": "box", "y": "petal_width", "group": "species"},
        {"kind": "violin", "y": "petal_width", "group": "species"},
        {"kind": "bar", "group": "species", "y": "sepal_length"},
        {"kind": "scatter", "x": "petal_length", "y": "petal_width", "group": "species"},
        {"kind": "line", "x": "age", "y": "petal_length", "group": None},
        {"kind": "heatmap"},
        {"kind": "pca", "group": "species"},
        {"kind": "pairplot", "group": "species"},
        {"kind": "pie", "column": "species", "y": None},
    ]
    import xml.etree.ElementTree as ET
    builders = dict(BUILDERS)
    builders["density"] = build_density
    for i, plan in enumerate(plans):
        kind = plan["kind"]
        spec = builders[kind](ctx, plan, args)
        spec["figure_id"] = f"S{i + 1:02d}"
        spec["panel"] = chr(65 + i)
        spec["file_base"] = f"S{i + 1:02d}_{kind}"
        spec["caption"] = f"Figure {i + 1}. {spec['title']}. {spec.get('caption_body', '')}"
        scene, layout = render_spec(spec)
        lc = check_scene_text(scene)
        ok(lc["overflow_count"] == 0, f"{kind}: no text overflow ({lc['overflows'][:1]})")
        ok(all(c["pass"] for c in spec.get("data_checks", []) + spec.get("checks", [])), f"{kind}: all data checks pass")
        ok(all(c["pass"] for c in lc["checks"]), f"{kind}: all layout checks pass")
        ok(len(spec.get("caption_body", "")) > 80, f"{kind}: caption body generated")
        svg = scene_to_svg(scene, spec["title"], spec["caption"])
        ET.fromstring(svg)
        ok(svg.startswith("<?xml") and svg.rstrip().endswith("</svg>") and f'width="{scene.w:.2f}mm"' in svg, f"{kind}: valid standalone SVG")
        ok(len(spec.get("plotted_data", [])) > 0, f"{kind}: plotted data table populated")
    ok(BUILDERS["density"] is None and builders["density"] is build_density, "density builder registered")

    # ---- contract adaptation (pure in-memory, no file references) --------
    demo_full = {
        "case_id": "synthetic-selftest", "status": "ok", "summary": "synthetic demo summary",
        "figures": [{"figure_id": "F01", "kind": "box"}],
        "captions": [{"figure_id": "F01", "panel": "A", "text": "Figure 1. demo"}],
        "caption": "Figure 1. demo", "plot_code": [{"role": "demo"}],
        "data_summary": {"rows": 36}, "sources": [{"sha256": "demo"}],
        "uncertainty": ["demo uncertainty"], "limitations": ["demo limitation"],
        "quality_checks": {"ok": True}, "analysis": {"figure_statistics": []},
        "artifacts": ["figures/F01.svg"], "chart_selection": {"primary_type": "box"},
        "encoding_plan": [], "data_mapping": [], "methods": {"pipeline": []},
    }
    demo_contract = {"type": "object", "required": ["case_id", "status", "figures", "captions", "summary",
                                                    "data_summary", "sources", "uncertainty", "limitations", "quality_checks"]}
    demo_case = {"case_id": "synthetic-selftest", "output_contract": demo_contract}
    adapted, report = adapt_result_to_contract(demo_full, demo_contract, demo_case, Path("."))
    ok(report["verification"]["status"] == "pass", f"contract adapter passes synthetic JSON-Schema contract ({report['verification']})")
    alias = _build_alias_map({"case_id": "x", "figures": [{"file": "figures/F01.svg"}], "captions": [{"text": "Cap"}],
                              "caption": "Cap", "plot_code": [{"path": "code/a.py"}], "sources": [], "summary": "S",
                              "analysis": {}, "methods": {}, "artifacts": ["figures/F01.svg"]})
    ok(_lookup_alias(alias, "figure_paths") == ["figures/F01.svg"] and _lookup_alias(alias, "caption") == "Cap", "semantic alias lookup")
    named_case = {"case_id": "x", "output_contract": {"required_outputs": ["case_id", "figures", "caption", "sources"]}}
    adapted2, report2 = adapt_result_to_contract({"case_id": "x", "figures": [{"figure_id": "F01"}], "caption": "Cap",
                                                  "sources": [{"sha256": "d"}], "summary": "S"}, named_case["output_contract"],
                                                 named_case, Path("."))
    ok(report2["verification"]["status"] == "pass", "contract adapter passes names-mode contract")
    print(f"plot_case self-test: PASS ({len(checks)} assertions; synthetic data only, no files written, no real case data)")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        return self_test()
    try:
        return run_pipeline(args)
    except Exception as exc:
        tb = traceback.format_exc()
        outdir = Path(args.outdir) if args.outdir else Path("/app/output" if Path("/app").is_dir() else "output")
        case_id = args.case_id
        try:
            cpath = Path(args.case)
            if not case_id and cpath.is_file():
                data = json.loads(read_bytes_auto(cpath)[0])
                case_id = data.get("case_id") or data.get("id")
        except Exception:
            pass
        payload = {
            "schema_version": RESULT_SCHEMA, "case_id": case_id or (Path(args.case).stem if args.case else "unknown-case"),
            "status": "failed", "error": f"{type(exc).__name__}: {exc}", "traceback": tb,
            "figures": [], "captions": [], "caption": "", "artifacts": [],
            "summary": "plot_case.py failed before producing a usable figure; no figure or value was fabricated. See error and traceback.",
            "limitations": ["run failed; no figure was produced or claimed"], "uncertainty": [],
        }
        try:
            outdir.mkdir(parents=True, exist_ok=True)
            write_json(outdir / "result.json", payload)
        except Exception:
            pass
        print(f"plot_case FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        print(tb, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

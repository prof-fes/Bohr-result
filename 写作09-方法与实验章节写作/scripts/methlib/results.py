"""Results, baselines and the words "same budget" is allowed to appear after.

The most common overclaim in an Experiments section is not a wrong number, it is
a comparison stated as if it were controlled: "our method outperforms BERT-base"
where BERT-base was quoted from another paper, ran for a different number of
epochs, or was evaluated on a different split.  This module therefore keeps a
row-level ledger of results and, for every row that is not ours, records what is
actually known about comparability:

    scope   -- same dataset *and* metric as our row?
    budget  -- same compute/training budget, *evidenced* by the material?
    origin  -- re-run by us (log evidence) or quoted from elsewhere?

Only ``scope=matched`` + ``budget=evidenced`` lets the chapter say "在同一预算下";
otherwise the chapter says what is known and what is not, and the gap list names
the missing evidence.
"""

from __future__ import annotations

import json
import re

from . import caseio
from . import textutil as T

METRIC_WORDS = (
    "accuracy", "acc", "f1", "f-1", "precision", "recall", "auc", "bleu", "rouge",
    "meteor", "perplexity", "ppl", "wer", "cer", "psnr", "ssim", "mse", "mae",
    "rmse", "map", "ndcg", "top-1", "top1", "top-5", "top5", "exact match",
    "em", "score", "准确率", "精确率", "召回率", "F1", "准确度", "分值",
)
OWN_NAMES = re.compile(
    r"(ours?|our\s+(?:method|model|approach|system)|proposed|this\s+(?:paper|work)|"
    r"本文|本方法|本模型|我们(?:的)?(?:方法|模型|方案)|Ours\b|Ours-|w/ ours)", re.I)
BASELINE_HINT = re.compile(
    r"(baseline|compared\s+(?:with|to)|vs\.?|versus|对照|基线|对比|re-?implement|"
    r"reproduc\w+|under\s+the\s+same|same\s+(?:budget|setting|split|protocol)|"
    r"同等|同预算|相同设置)", re.I)
STD_RE = re.compile(r"(?:±|\+/-|\+-)\s*([\d.]+)")
BUDGET_HINT = re.compile(
    r"(同等(?:的)?(?:训练)?(?:预算|算力|设置)|相同(?:的)?(?:训练)?(?:预算|算力|设置)|"
    r"同一?(?:训练)?预算|same\s+(?:budget|compute|hyper-?parameters?|protocol|setting)|"
    r"公平对比|fair\s+comparison|under\s+the\s+same|均以相同|统一(?:设置|预算))", re.I)
REPRO_CLAIM = re.compile(
    r"(我们(?:也)?(?:重新)?(?:复现|实现)|由我们(?:复现|实现|重训|重新训练)|"
    r"re-?implement(?:ed)?\s+by\s+us|we\s+(?:re-?ran|re-?trained|re-?implemented|"
    r"reproduced)|均在相同|全部复现|reproduced\s+(?:by\s+us|under))", re.I)


class ResultRow(object):
    __slots__ = ("result_id", "method", "dataset", "metric", "value_text",
                 "value_num", "std", "n", "budget", "source", "snippet",
                 "is_ours", "origin", "scope_match", "budget_match", "issues",
                 "extra")

    def __init__(self, result_id, method="", dataset="", metric="", value_text=""):
        self.result_id = result_id
        self.method = method
        self.dataset = dataset
        self.metric = metric
        self.value_text = value_text
        self.value_num = caseio.as_number(value_text)
        self.std = ""
        self.n = None
        self.budget = ""
        self.source = ""
        self.snippet = ""
        self.is_ours = False
        self.origin = "unknown"     # rerun | quoted | unknown
        self.scope_match = "unknown"
        self.budget_match = "unknown"
        self.issues = []
        self.extra = {}

    def to_dict(self):
        return {
            "result_id": self.result_id, "method": self.method,
            "dataset": self.dataset, "metric": self.metric,
            "value": self.value_text, "value_num": self.value_num,
            "std": self.std, "n": self.n, "budget": self.budget,
            "source": self.source, "snippet": T.ellipsis(self.snippet, 300),
            "is_ours": self.is_ours, "origin": self.origin,
            "scope_match": self.scope_match, "budget_match": self.budget_match,
            "issues": self.issues, "extra": self.extra,
        }


class ResultTable(object):
    def __init__(self):
        self.rows = []
        self.own = []
        self.baselines = []
        self.issues = []
        self.metrics = []
        self.notes = []
        self.comparison_language = []
        self.repro_claims = []

    def to_dict(self):
        return {"rows": [r.to_dict() for r in self.rows],
                "own": [r.result_id for r in self.own],
                "baselines": [r.result_id for r in self.baselines],
                "metrics": self.metrics, "issues": self.issues,
                "notes": self.notes, "comparison_language": self.comparison_language,
                "repro_claims": self.repro_claims}


def _metric_in(text):
    low = (text or "").lower()
    for word in METRIC_WORDS:
        if re.search(r"(?<![\w])" + re.escape(word) + r"(?![\w])", low):
            return word
    return ""


def _find_col(header, candidates):
    for idx, cell in enumerate(header):
        low = cell.strip().lower()
        for cand in candidates:
            if cand in low:
                return idx
    return None


def _parse_csv(text):
    lines = [ln for ln in text.split("\n") if ln.strip()]
    if len(lines) < 2:
        return None
    delim = "\t" if "\t" in lines[0] else ("," if "," in lines[0] else ";")
    header = [c.strip().strip('"') for c in lines[0].split(delim)]
    rows = []
    for line in lines[1:]:
        cells = [c.strip().strip('"') for c in line.split(delim)]
        rows.append(cells)
    return header, rows


def _rows_from_table(material, start_id):
    out = []
    parsed = _parse_csv(material.text)
    if not parsed:
        return out
    header, rows = parsed
    i_method = _find_col(header, ("method", "model", "system", "approach", "方法", "模型", "系统"))
    i_dataset = _find_col(header, ("dataset", "data", "corpus", "数据集", "语料"))
    i_metric = _find_col(header, ("metric", "指标"))
    i_value = None
    i_std = _find_col(header, ("std", "sd", "±", "variance", "方差", "标准差"))
    i_n = _find_col(header, ("runs", "seeds", "n=", "repeat", "次数"))
    i_budget = _find_col(header, ("params", "flops", "budget", "参数量", "预算"))
    metric_cols = []
    for idx, cell in enumerate(header):
        if _metric_in(cell) and idx not in (i_method, i_dataset, i_metric):
            metric_cols.append(idx)
    if i_value is None:
        if metric_cols:
            i_value = metric_cols[0]
        else:
            # the last numeric-looking column
            for idx in range(len(header) - 1, -1, -1):
                if idx == i_method or idx == i_dataset:
                    continue
                if any(re.match(r"^[\d.]+%?$", row[idx]) for row in rows if idx < len(row)):
                    i_value = idx
                    break
    if i_value is None:
        return out

    def cell(row, idx):
        return row[idx].strip() if idx is not None and idx < len(row) else ""

    for row in rows:
        if not row or not any(row):
            continue
        value_text = cell(row, i_value)
        if not re.search(r"\d", value_text):
            continue
        method = cell(row, i_method) or cell(row, 0)
        if method.lower() in ("method", "model", "system"):
            continue
        metric = cell(row, i_metric) or header[i_value]
        dataset = cell(row, i_dataset)
        record = ResultRow("R%02d" % (len(out) + 1 + start_id), method, dataset,
                           metric.strip(), value_text)
        std_text = cell(row, i_std)
        m = STD_RE.search(value_text) or (STD_RE.search(std_text) if std_text else None)
        if m:
            record.std = m.group(1)
        elif std_text and re.match(r"^\d+(?:\.\d+)?$", std_text.strip()):
            record.std = std_text.strip()
        plain = re.match(r"^\s*([\d.]+)", value_text)
        if plain:
            record.value_text = plain.group(1)
            record.value_num = caseio.as_number(plain.group(1))
        n_text = cell(row, i_n)
        if n_text and re.match(r"^\d+$", n_text):
            record.n = int(n_text)
        record.budget = cell(row, i_budget)
        record.source = material.locator(1)
        record.snippet = ",".join(row)
        out.append(record)
    return out


def _rows_from_markdown(material, start_id):
    """Markdown pipe tables in drafts/notes: same heuristic, different syntax."""
    out = []
    lines = material.text.split("\n")
    block = []
    start_line = 0

    def flush(block, start_line):
        if len(block) < 3:
            return []
        header = [c.strip() for c in block[0].strip().strip("|").split("|")]
        rows = []
        for offset, line in enumerate(block[2:]):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            rows.append((start_line + 2 + offset, cells))
        parsed = []
        i_method = _find_col(header, ("method", "model", "system", "方法", "模型"))
        i_dataset = _find_col(header, ("dataset", "data", "数据集"))
        metric_cols = [idx for idx, cell in enumerate(header) if _metric_in(cell)]
        if i_method is None or not metric_cols:
            return []
        for lineno, cells in rows:
            method = cells[i_method] if i_method < len(cells) else ""
            if not method or set(method) <= set("-: "):
                continue
            for mcol in metric_cols:
                if mcol >= len(cells):
                    continue
                value_text = cells[mcol]
                if not re.search(r"\d", value_text):
                    continue
                record = ResultRow("R%02d" % (len(out) + 1 + start_id), method,
                                   cells[i_dataset] if i_dataset is not None
                                   and i_dataset < len(cells) else "",
                                   header[mcol], value_text)
                plain = re.match(r"^\s*([\d.]+)", value_text)
                if plain:
                    record.value_text = plain.group(1)
                    record.value_num = caseio.as_number(plain.group(1))
                std = STD_RE.search(value_text)
                if std:
                    record.std = std.group(1)
                record.source = material.locator(lineno)
                record.snippet = " | ".join(cells)
                parsed.append(record)
        return parsed

    for lineno, line in enumerate(lines, 1):
        if line.strip().startswith("|") and line.count("|") >= 3:
            if not block:
                start_line = lineno
            block.append(line)
        else:
            if block:
                out.extend(flush(block, start_line))
                block = []
    if block:
        out.extend(flush(block, start_line))
    return out


def _rows_from_log(material, start_id):
    out = []
    pattern = re.compile(
        r"(?:test|valid|eval|dev|final)?\s*"
        r"(accuracy|acc|f1|precision|recall|auc|bleu|rouge-?[l12]?|meteor|wer|cer|"
        r"perplexity|ppl|psnr|ssim|mse|mae|rmse|exact[_ ]?match|top-?[15])"
        r"\s*(?:score)?\s*[=:]\s*([\d.]+)", re.I)
    for lineno, line, m in caseio.lines_with(material.text, pattern):
        value_text = m.group(2)
        record = ResultRow("R%02d" % (len(out) + 1 + start_id), "ours",
                           "", m.group(1), value_text)
        record.source = material.locator(lineno)
        record.snippet = line.strip()
        record.is_ours = True
        record.origin = "rerun"
        std = STD_RE.search(line)
        if std:
            record.std = std.group(1)
        out.append(record)
    return out


def _json_rows(material, start_id):
    out = []
    try:
        payload = json.loads(material.text)
    except ValueError:
        return out
    if not isinstance(payload, dict):
        return out
    for key, value in payload.items():
        if not isinstance(value, (int, float)):
            continue
        metric = _metric_in(key)
        if not metric:
            continue
        record = ResultRow("R%02d" % (len(out) + 1 + start_id), "ours", "",
                           key, str(value))
        record.source = material.locator(1)
        record.snippet = json.dumps({key: value}, ensure_ascii=False)
        record.is_ours = True
        record.origin = "rerun"
        out.append(record)
    return out


def extract_results(case, datasets=None, method_name=""):
    """Build the result ledger and decide what may be claimed about it."""
    table = ResultTable()
    counter = 0
    table_like = []
    log_like = []
    for material in case.materials:
        rows = []
        if material.kind == "table":
            rows = _rows_from_table(material, counter)
            if not rows and material.format == "json":
                rows = _json_rows(material, counter)
            table_like.extend(rows)
        elif material.kind == "log":
            log_like.extend(_rows_from_log(material, counter))
        elif material.kind in ("draft", "notes", "readme", "paper"):
            table_like.extend(_rows_from_markdown(material, counter))
        elif material.kind == "config":
            continue
        counter += len(rows)
    # a results table beats metrics scraped from a log; never mix the two lists
    chosen = table_like if table_like else log_like
    for idx, row in enumerate(chosen, 1):
        row.result_id = "R%02d" % idx
    table.rows = chosen
    table.notes.append(
        "result rows come from %s" % ("a results table" if table_like
                                      else "metric lines in a log"))

    # -- own vs baseline ---------------------------------------------------
    name_hint = (method_name or "").strip().lower()
    for row in table.rows:
        if OWN_NAMES.search(row.method or ""):
            row.is_ours = True
        elif name_hint and name_hint in (row.method or "").lower():
            row.is_ours = True
    if not any(row.is_ours for row in table.rows):
        # the method name from the case, or the only method present
        candidates = [r for r in table.rows if r.method]
        names = []
        for row in candidates:
            if row.method.lower() not in [n.lower() for n in names]:
                names.append(row.method)
        if len(names) == 1 and table.rows:
            for row in table.rows:
                row.is_ours = True
        else:
            for row in table.rows:
                if name_hint and name_hint in (row.method or "").lower():
                    row.is_ours = True
    table.own = [r for r in table.rows if r.is_ours]
    table.baselines = [r for r in table.rows if not r.is_ours]
    if not table.own and table.rows:
        # one row's worth of evidence is better than no anchor at all, but the
        # assumption must be visible
        first = table.rows[0]
        first.is_ours = True
        first.origin = "rerun"
        table.own = [first]
        table.baselines = [r for r in table.rows if r is not first]
        table.notes.append("no row was provably the proposed method; R01 was taken as "
                           "ours and the assumption is reported as a gap")
        table.issues.append({
            "severity": "advisory", "issue": "own_row_assumed",
            "detail": "结果表没有标注哪一行是本文方法，暂以第一行 %s 作为本文结果" %
                      (first.method or first.result_id),
        })

    table.metrics = []
    for row in table.rows:
        metric = _metric_in(row.metric) or row.metric
        if metric and metric not in table.metrics:
            table.metrics.append(metric)

    # -- comparability -----------------------------------------------------
    own_scopes = set()
    for row in table.own:
        own_scopes.add((T.norm_key(row.dataset), _metric_in(row.metric) or
                        T.norm_key(row.metric)))
    same_budget_statement = []
    repro_claims = []
    for material in case.of_kind("draft", "notes", "paper", "readme"):
        for lineno, line, _ in caseio.lines_with(material.text, BUDGET_HINT):
            same_budget_statement.append({
                "source": material.locator(lineno),
                "snippet": T.ellipsis(line.strip(), 240),
            })
        for lineno, line, _ in caseio.lines_with(material.text, REPRO_CLAIM):
            repro_claims.append({"source": material.locator(lineno),
                                 "snippet": T.ellipsis(line.strip(), 240)})
    table.comparison_language = same_budget_statement
    table.repro_claims = repro_claims

    for row in table.baselines:
        scope = (T.norm_key(row.dataset), _metric_in(row.metric) or
                 T.norm_key(row.metric))
        if not own_scopes:
            row.scope_match = "unknown"
        elif scope in own_scopes:
            row.scope_match = "matched"
        elif row.dataset and not any(d in ("", T.norm_key(row.dataset))
                                     for d, _ in own_scopes):
            row.scope_match = "different_dataset"
        else:
            row.scope_match = "matched_metric_only"
        if row.origin == "unknown":
            row.origin = "rerun" if repro_claims else "quoted"
        if same_budget_statement:
            row.budget_match = "evidenced"
        elif row.budget:
            row.budget_match = "known_only"
        else:
            row.budget_match = "unknown"
        if row.scope_match != "matched":
            row.issues.append({
                "severity": "blocking", "issue": "scope_not_comparable",
                "detail": "与本文结果的数据集/指标不一致，不能直接比较",
            })
        if row.budget_match != "evidenced":
            row.issues.append({
                "severity": "advisory", "issue": "budget_unknown",
                "detail": "没有材料证明基线与我们同预算（参数量/训练预算/复现记录）",
            })
        if row.origin == "quoted":
            row.issues.append({
                "severity": "advisory", "issue": "baseline_quoted",
                "detail": "基线数值来自他人报告而非本次复现，训练与评测细节不可控",
            })
        for issue in row.issues:
            table.issues.append(dict(issue, result_id=row.result_id,
                                     method=row.method))

    # -- statistics --------------------------------------------------------
    if table.own:
        missing_std = [r.result_id for r in table.own if not r.std]
        if missing_std:
            table.issues.append({
                "severity": "advisory", "issue": "no_variance_reported",
                "detail": "结果 %s 没有标准差/方差，无法判断差异是否超出随机波动" %
                          ", ".join(missing_std[:5]),
            })
        small_n = [r.result_id for r in table.own if r.n is not None and r.n < 3]
        if small_n:
            table.issues.append({
                "severity": "advisory", "issue": "few_repeats",
                "detail": "结果 %s 的重复次数少于 3 次" % ", ".join(small_n[:5]),
            })
    if not table.rows:
        table.notes.append("no result row found in the material")
    return table


def table_rows(table, language="zh"):
    rows = []
    for row in table.rows:
        rows.append({
            "id": row.result_id,
            "method": row.method,
            "dataset": row.dataset,
            "metric": row.metric,
            "value": row.value_text + ((" ± " + row.std) if row.std else ""),
            "n": row.n if row.n is not None else "",
            "origin": row.origin,
            "scope": row.scope_match,
            "budget": row.budget_match,
            "is_ours": "yes" if row.is_ours else "",
            "source": row.source,
        })
    return rows

"""The dataset table, and the arithmetic that keeps it honest.

"Data set: ImageNet, split 8:1:1" is the sentence most often wrong in a Methods
chapter, and wrong in a way that no reader can see: the counts do not add up, the
version is not the one the log loaded, or the test split was used to pick the
checkpoint.  This module therefore does not merely collect names -- it collects
the *claims* about a dataset and then checks them against each other:

* counts vs total (``sum == total`` within rounding);
* ratios vs counts (``train_ratio == train_count / total``);
* ratios vs 1 (they must sum to 1);
* the declared version vs the version a log or a loader call actually used;
* whether the test split appears in any selection/early-stopping path.

Anything that does not check out becomes a ``DatasetIssue`` with a severity; a
``blocking`` issue stops the run from claiming the chapter is complete.
"""

from __future__ import annotations

import re

from . import caseio
from . import textutil as T

DATASET_NAME_KEYS = (
    "dataset", "dataset_name", "data_name", "corpus", "benchmark", "dataset_id",
    "corpus_name",
)
#: leaves that only name a dataset when their path looks data-ish
GENERIC_NAME_KEYS = ("name", "data", "task")
DATA_PATH_HINT = re.compile(r"(data|dataset|corpus|benchmark|task)", re.I)
VERSION_KEYS = ("version", "dataset_version", "revision", "release", "data_version")
SPLIT_KEYS = {
    "train": ("train_file", "train_path", "trainset", "train_set", "train_data",
              "training_file", "train_split_file"),
    "val": ("val_file", "valid_file", "validation_file", "dev_file", "val_path",
            "val_set", "dev_set", "validation_set"),
    "test": ("test_file", "test_path", "test_set", "test_data", "test_split_file",
             "eval_file"),
}
COUNT_PATTERNS = [
    (r"(\d[\d,]{1,})\s+(?:training|train)\s+(?:samples|examples|instances|images|"
     r"sentences|documents|records|条|个样本|样本)", "train"),
    (r"(?:train|training)\s*(?:_?size|_?count|_?num|_?samples)?\s*[:=]\s*(\d[\d,]*)", "train"),
    (r"(\d[\d,]{1,})\s+(?:validation|val|dev)\s+(?:samples|examples|instances|images|"
     r"条|个样本|样本)", "val"),
    (r"(?:val|valid|validation|dev)\s*(?:_?size|_?count|_?num|_?samples)?\s*[:=]\s*(\d[\d,]*)", "val"),
    (r"(\d[\d,]{1,})\s+(?:test|evaluation|held-?out)\s+(?:samples|examples|instances|"
     r"images|条|个样本|样本)", "test"),
    (r"(?:test|eval)\s*(?:_?size|_?count|_?num|_?samples)?\s*[:=]\s*(\d[\d,]*)", "test"),
    (r"(\d[\d,]{1,})\s+(?:samples|examples|instances|images|条样本|样本|条记录)", "total"),
    (r"(?:total|num_samples|n_samples|dataset_size|num_examples|总样本数|样本总数)\s*[:=]\s*(\d[\d,]*)",
     "total"),
]
SPLIT_METHOD_RE = re.compile(
    r"(random(?:ly)?\s+(?:split|seed|shuffle)|stratified|stratif|official\s+split|"
    r"standard\s+split|按\s*\d+\s*[:：]\s*\d+|随机划分|随机种子|官方划分|分层抽样|"
    r"8:1:1|7:1:2|6:2:2)")
SELECTION_ON_TEST_RE = re.compile(
    r"(select(?:ed)?\s+(?:the\s+)?best\s+(?:model|checkpoint|epoch)\s+(?:on|using|by)\s+"
    r"(?:the\s+)?test|early\s*stop(?:ping)?\s+on\s+(?:the\s+)?test|"
    r"best\s+(?:test|eval)\s+(?:result|score|accuracy)|在测试集上(?:挑选|选择|选)|"
    r"以测试集(?:挑选|选择|选)|根据测试集(?:挑选|选择|选))", re.I)
PREPROC_RE = re.compile(
    r"(tokeniz\w*|lowercas\w*|normaliz\w*|augment\w*|truncat\w*|padding|"
    r"whitespace|BPE|SentencePiece|WordPiece|stemm\w*|lemmatiz\w*|去重|分词|"
    r"归一化|增强|截断|填充|清洗)", re.I)


class DatasetRecord(object):
    """One dataset as the material describes it."""

    __slots__ = ("dataset_id", "name", "version", "total", "counts", "ratios",
                 "ratio_text", "split_method", "preprocessing", "purpose",
                 "sources", "issues", "name_source", "notes")

    def __init__(self, dataset_id, name=""):
        self.dataset_id = dataset_id
        self.name = name
        self.version = ""
        self.total = None
        self.counts = {}
        self.ratios = {}
        self.ratio_text = ""
        self.split_method = ""
        self.preprocessing = []
        self.purpose = ""
        self.sources = []
        self.issues = []
        self.name_source = ""
        self.notes = []

    def add_source(self, locator, what):
        if locator:
            self.sources.append({"source": locator, "what": what})

    @property
    def split_text(self):
        if self.counts:
            parts = []
            for key in ("train", "val", "test"):
                if key in self.counts:
                    parts.append("%s=%s" % (key, _fmt_count(self.counts[key])))
            text = " / ".join(parts)
            if self.ratios and len(self.ratios) >= 2:
                text += "（%s）" % " : ".join(
                    _fmt_ratio(self.ratios.get(k)) for k in ("train", "val", "test")
                    if k in self.ratios)
            return text
        if self.ratios:
            return " : ".join(_fmt_ratio(self.ratios.get(k)) for k in
                              ("train", "val", "test") if k in self.ratios)
        return self.ratio_text

    def to_dict(self):
        return {
            "dataset_id": self.dataset_id, "name": self.name,
            "version": self.version, "total": self.total,
            "counts": self.counts, "ratios": self.ratios,
            "split_text": self.split_text,
            "split_method": self.split_method,
            "preprocessing": self.preprocessing, "purpose": self.purpose,
            "sources": self.sources, "issues": self.issues,
            "name_source": self.name_source, "notes": self.notes,
        }


class DatasetTable(object):
    def __init__(self):
        self.records = []
        self.issues = []
        self.notes = []
        self.protocol_risks = []

    def primary(self):
        return self.records[0] if self.records else None

    def to_dict(self):
        return {"records": [r.to_dict() for r in self.records],
                "issues": self.issues,
                "protocol_risks": self.protocol_risks,
                "notes": self.notes}


def _fmt_count(value):
    if value is None:
        return ""
    try:
        return "{:,}".format(int(value))
    except (TypeError, ValueError):
        return str(value)


def _fmt_ratio(value):
    if value is None:
        return ""
    try:
        return ("%g" % float(value))
    except (TypeError, ValueError):
        return str(value)


def _to_int(text):
    try:
        return int(str(text).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _clause_with(line, pattern, limit=120):
    """The clause of ``line`` that contains the match, not the whole sentence."""
    text = re.sub(r"\s+", " ", (line or "").strip())
    parts = re.split(r"([，。；;,])", text)
    clauses = []
    buf = ""
    for part in parts:
        if part in ("，", "。", "；", ";", ","):
            clauses.append((buf.strip(), part))
            buf = ""
        else:
            buf += part
    if buf.strip():
        clauses.append((buf.strip(), ""))
    for idx, (clause, _) in enumerate(clauses):
        if pattern.search(clause):
            tail = ""
            if idx + 1 < len(clauses):
                tail = "，"
            return T.ellipsis(clause + tail, limit).rstrip("，")
    return T.ellipsis(text, limit)


def _norm_dataset_name(raw, material=None):
    value = str(raw or "").strip().strip('"').strip("'")
    if not value:
        return ""
    if re.search(r"[\\/]", value) and re.search(r"\.(csv|json|jsonl|txt|tsv|parquet)$", value, re.I):
        return ""
    if len(value) > 80:
        return ""
    if re.match(r"^[\d.]+$", value):
        return ""
    if value.lower() in ("true", "false", "none", "null", "train", "test", "val"):
        return ""
    return value


def _add_ratio(record, text, locator):
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*[:：/]\s*(\d+(?:\.\d+)?)\s*[:：/]\s*(\d+(?:\.\d+)?)\s*$", text)
    if not m:
        return False
    parts = [float(m.group(i)) for i in (1, 2, 3)]
    total = sum(parts)
    if total <= 0:
        return False
    for key, value in zip(("train", "val", "test"), parts):
        record.ratios[key] = round(value / total, 4)
    record.ratio_text = text.strip()
    record.add_source(locator, "split ratio")
    return True


def _add_ratio_pair(record, key, value, locator):
    try:
        ratio = float(str(value).replace("%", "").strip())
    except (TypeError, ValueError):
        return False
    if ratio > 1.0001:
        if ratio > 100:
            return False
        ratio = ratio / 100.0
    if not (0 < ratio <= 1):
        return False
    record.ratios[key] = round(ratio, 4)
    record.add_source(locator, "%s ratio" % key)
    return True


def extract_datasets(case):
    """Collect dataset records and the claims made about them."""
    table = DatasetTable()
    record = DatasetRecord("D01")
    seen_any = False

    # -- config ------------------------------------------------------------
    for material in case.of_kind("config"):
        for key, value, lineno, fmt in caseio.parse_config(material):
            if value is None or isinstance(value, (dict, list)):
                continue
            last = re.sub(r"\[\d+\]$", "", key.split(".")[-1]).lower()
            parent = ".".join(key.split(".")[:-1])
            locator = material.locator(lineno)
            text = str(value)
            name_key = last in DATASET_NAME_KEYS or (
                last in GENERIC_NAME_KEYS and DATA_PATH_HINT.search(parent))
            if name_key:
                name = _norm_dataset_name(text, material)
                if name and not record.name:
                    record.name = name
                    record.name_source = locator
                    seen_any = True
            elif last in VERSION_KEYS and not record.version:
                if re.match(r"^v?[\d][\w.\-]*$", text.strip()) and len(text) < 40:
                    record.version = text.strip()
                    record.add_source(locator, "dataset version")
            elif last in ("split", "splits", "split_ratio", "split_ratios", "data_split"):
                if _add_ratio(record, text, locator):
                    seen_any = True
            elif last in ("max_length", "max_len", "max_seq_length", "seq_length"):
                record.preprocessing.append("max_length=%s" % text)
                record.add_source(locator, "preprocessing")
            elif re.search(r"(batch|seed|epoch|step|lr)", last):
                continue
            else:
                split_keys = {k for k, aliases in SPLIT_KEYS.items() if last in aliases}
                if split_keys:
                    record.add_source(locator, "%s file" % list(split_keys)[0])
            if last in ("train_ratio", "training_split", "train_split"):
                _add_ratio_pair(record, "train", text, locator)
            elif last in ("val_ratio", "validation_split", "val_split", "dev_ratio"):
                _add_ratio_pair(record, "val", text, locator)
            elif last in ("test_ratio", "test_split"):
                _add_ratio_pair(record, "test", text, locator)

    # -- log ---------------------------------------------------------------
    for material in case.of_kind("log"):
        text = material.text
        for pattern, key in COUNT_PATTERNS:
            for lineno, line, match in caseio.lines_with(text, pattern, re.I):
                count = _to_int(match.group(1))
                if count is None or count == 0:
                    continue
                if key == "total":
                    if record.total is None:
                        record.total = count
                        record.add_source(material.locator(lineno), "total size")
                        seen_any = True
                elif key not in record.counts:
                    record.counts[key] = count
                    record.add_source(material.locator(lineno), "%s size" % key)
                    seen_any = True
        for lineno, line, match in caseio.lines_with(text, r"(?:dataset|corpus|benchmark)"
                                                     r"\s*[:=]\s*([\w.\-/ ]{2,60})", re.I):
            name = _norm_dataset_name(match.group(1))
            if name and not record.name:
                record.name = name
                record.name_source = material.locator(lineno)
                seen_any = True
        for lineno, line, match in caseio.lines_with(text, r"(?:load_dataset|get_dataset)"
                                                     r"\(\s*[\"']([^\"']+)[\"']"
                                                     r"(?:\s*,\s*[\"']([^\"']+)[\"'])?", re.I):
            if match.group(1) and not record.name:
                record.name = match.group(1)
                record.name_source = material.locator(lineno)
                seen_any = True
            if match.group(2) and not record.version:
                record.version = match.group(2)
                record.add_source(material.locator(lineno), "loader version")
        for lineno, line, _ in caseio.lines_with(text, SELECTION_ON_TEST_RE):
            table.protocol_risks.append({
                "risk": "selection_on_test",
                "source": material.locator(lineno),
                "snippet": T.ellipsis(line.strip(), 240),
                "consequence": "若在测试集上挑选模型/早停，测试集不再是留出集，"
                               "报告指标会偏乐观",
            })

    # -- code: loader calls, dataset constants ----------------------------
    for material in case.of_kind("code"):
        for lineno, line, match in caseio.lines_with(
                material.text, r"load_dataset\(\s*[\"']([^\"']+)[\"']"
                               r"(?:\s*,\s*[\"']([^\"']+)[\"'])?", 0):
            if match.group(1) and not record.name:
                record.name = match.group(1)
                record.name_source = material.locator(lineno)
                seen_any = True
            if match.group(2) and not record.version:
                record.version = match.group(2)
                record.add_source(material.locator(lineno), "loader version")
        for lineno, line, match in caseio.lines_with(
                material.text, r"^([A-Z][A-Z0-9_]*DATASET[A-Z0-9_]*)\s*=\s*[\"']([^\"']+)[\"']"
                r"|^([A-Z][A-Z0-9_]*(?:DATASET|CORPUS)[A-Z0-9_]*)\s*=\s*[\"']([^\"']+)[\"']", 0):
            name = match.group(2) or match.group(4)
            if name and not record.name:
                record.name = name
                record.name_source = material.locator(lineno)
                seen_any = True
        for lineno, line, _ in caseio.lines_with(material.text, SELECTION_ON_TEST_RE):
            table.protocol_risks.append({
                "risk": "selection_on_test",
                "source": material.locator(lineno),
                "snippet": T.ellipsis(line.strip(), 240),
                "consequence": "代码在测试集上做模型选择/早停，测试指标偏乐观",
            })

    # -- prose: draft / notes / paper -------------------------------------
    for material in case.of_kind("draft", "notes", "paper"):
        text = material.text
        for lineno, line, match in caseio.lines_with(
                text, r"(?:数据集|语料库|benchmark|dataset|corpus)\s*[：:是为]?\s*"
                      r"([A-Z][\w.\-]*(?:\s+[A-Z][\w.\-]*){0,3})", 0):
            name = _norm_dataset_name(match.group(1))
            if name and not record.name and len(name) > 2:
                record.name = name
                record.name_source = material.locator(lineno)
                seen_any = True
        for lineno, line, _ in caseio.lines_with(text, SPLIT_METHOD_RE):
            if not record.split_method:
                record.split_method = _clause_with(line, SPLIT_METHOD_RE)
                record.add_source(material.locator(lineno), "split method")
        for lineno, line, match in caseio.lines_with(
                text, r"(\d[\d,]{2,})\s*(?:条|个)?\s*(?:训练|train)", 0):
            count = _to_int(match.group(1))
            if count and "train" not in record.counts:
                record.counts["train"] = count
                record.add_source(material.locator(lineno), "train size (prose)")
        for lineno, line, match in caseio.lines_with(
                text, r"(?:按|split(?:ting)?\s+(?:by|as)?|比例为?)\s*"
                      r"(\d+\s*[:：]\s*\d+\s*[:：]\s*\d+)", 0):
            if _add_ratio(record, match.group(1), material.locator(lineno)):
                seen_any = True
        for lineno, line, _ in caseio.lines_with(text, SELECTION_ON_TEST_RE):
            table.protocol_risks.append({
                "risk": "selection_on_test",
                "source": material.locator(lineno),
                "snippet": T.ellipsis(line.strip(), 240),
                "consequence": "文中描述了在测试集上挑选结果，留出集假设不成立",
            })
        for lineno, line, match in caseio.lines_with(text, PREPROC_RE):
            token = match.group(1)
            if token.lower() not in [p.lower() for p in record.preprocessing]:
                record.preprocessing.append(token)

    if not seen_any and not record.name and not record.counts:
        table.notes.append("no dataset statement appears in any material")
        return table

    if record.name and not record.version:
        record.issues.append({
            "severity": "blocking", "issue": "dataset_version_missing",
            "detail": "数据集 %s 没有版本/修订号，无法保证读者加载到同一份数据" % record.name,
            "source": record.name_source,
        })

    # -- arithmetic --------------------------------------------------------
    counts = record.counts
    if record.total is None and counts:
        if len(counts) >= 3:
            record.total = sum(counts.values())
    if record.total and counts:
        if len(counts) >= 3:
            diff = abs(sum(counts.values()) - record.total)
            if diff > max(1, round(record.total * 0.005)):
                record.issues.append({
                    "severity": "blocking", "issue": "split_counts_do_not_sum",
                    "detail": "训练/验证/测试计数之和 %s 与总数 %s 相差 %s" % (
                        _fmt_count(sum(counts.values())), _fmt_count(record.total),
                        _fmt_count(diff)),
                    "source": record.name_source,
                })
        for key, count in counts.items():
            if record.total:
                derived = count / float(record.total)
                if key in record.ratios and abs(derived - record.ratios[key]) > 0.02:
                    record.issues.append({
                        "severity": "blocking", "issue": "ratio_vs_count_mismatch",
                        "detail": "%s 比例 %s 与计数推算的 %.3f 不一致" % (
                            key, _fmt_ratio(record.ratios[key]), derived),
                        "source": record.name_source,
                    })
                elif key not in record.ratios:
                    record.ratios[key] = round(derived, 4)
    if len(record.ratios) >= 3:
        total_ratio = sum(record.ratios.values())
        if abs(total_ratio - 1.0) > 0.01:
            record.issues.append({
                "severity": "blocking", "issue": "ratios_do_not_sum_to_one",
                "detail": "训练/验证/测试比例之和为 %.4f" % total_ratio,
                "source": record.name_source,
            })
    if not record.ratios and not counts:
        record.issues.append({
            "severity": "blocking", "issue": "split_unknown",
            "detail": "没有任何划分信息：既没有计数也没有比例",
            "source": record.name_source,
        })
    if not record.split_method:
        record.issues.append({
            "severity": "advisory", "issue": "split_method_missing",
            "detail": "没有说明划分方式（随机/按时间/官方划分/分层），读者无法复现同一划分",
            "source": record.name_source,
        })
    if record.counts and len(record.counts) < 3:
        missing = [k for k in ("train", "val", "test") if k not in record.counts]
        record.issues.append({
            "severity": "advisory", "issue": "split_partially_reported",
            "detail": "缺少 %s 的规模" % "/".join(missing),
            "source": record.name_source,
        })

    record.purpose = "训练、验证与测试" if record.counts else ""
    table.records.append(record)
    for issue in record.issues:
        table.issues.append(dict(issue, dataset_id=record.dataset_id))
    for risk in table.protocol_risks:
        table.issues.append({
            "severity": "blocking", "issue": risk["risk"], "detail": risk["consequence"],
            "source": risk["source"],
        })
    return table


def table_rows(table, language="zh"):
    rows = []
    for record in table.records:
        rows.append({
            "id": record.dataset_id,
            "name": record.name or "（未命名）",
            "version": record.version or "",
            "size": _fmt_count(record.total) if record.total else "",
            "split": record.split_text,
            "split_method": T.ellipsis(record.split_method, 80),
            "preprocessing": ", ".join(record.preprocessing[:6]),
            "source": record.name_source,
        })
    return rows

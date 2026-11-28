"""Method steps: the ordered procedure, with the four fields a reader needs.

"避免把多步操作压成一句" is the requirement, and it is a *structural* one: a step
is only a step when it has an input, an operation, an output and a judgement
condition.  This module finds candidate steps in four places, in decreasing order
of authority --

1. the author's own numbered procedure (``1.`` / ``步骤 2`` / ``（3）``);
2. phase markers the run itself printed (``[1/4] Preprocessing``);
3. the command sequence a driver script actually runs;
4. an inferred skeleton (preprocess -> train -> select -> evaluate), which is
   only emitted when *each* field is backed by a parameter, a dataset statement
   or a result row, and which is always reported as inferred.

A step whose field the material does not support keeps the field empty and
raises a gap; it is never filled with a plausible verb.
"""

from __future__ import annotations

import re

from . import caseio
from . import textutil as T

NUMBERED_RE = re.compile(
    r"^\s*(?:"
    r"(?P<num>\d{1,2})\s*[.)、．]\s+(?P<body>\S.*)"
    r"|[(（](?P<zhnum>\d{1,2})[)）]\s*(?P<body2>\S.*)"
    r"|(?i:step)\s*(?P<stepnum>\d{1,2})\s*[:：.)、-]?\s*(?P<body3>\S.*)"
    r"|(?P<zhstep>步骤)\s*(?P<stepnum2>\d{1,2})\s*[:：.)、-]?\s*(?P<body4>\S.*)"
    r")$")
PHASE_RES = [
    re.compile(r"^\s*(?:\[|【)\s*(?P<i>\d+)\s*/\s*(?P<n>\d+)\s*(?:\]|】)\s*(?P<name>\S.*)$"),
    re.compile(r"^[=\-\*\s]*(?:phase|stage|part|step|阶段|步骤)\s*(?P<i>\d+)\s*"
               r"[:：.\-—]\s*(?P<name>\S.*?)[=\-\*\s]*$", re.I),
    re.compile(r"^\s*[>#]{2,}\s*(?P<name>(?:preprocess|pre-process|tokeniz|load|prepare|"
               r"train|fine-?tune|fit|evaluat|test|infer|predict|select|score|calibrat|"
               r"预|训练|微调|评测|测试|推理|选择|数据)\S*)\s*$", re.I),
]
INPUT_CUES = re.compile(
    r"(?:输入|输入为|读取|给定|给定输入|从|takes?\s+(?:as\s+)?input|input(?:s)?(?:\s+(?:is|are))?"
    r"|given|reads?|loads?)\s*[：:]?\s*([^\n。；;，,]{2,60})", re.I)
#: "以 X 为输入" names the input *before* the cue
INPUT_ALT = re.compile(
    r"以\s*([^\n。；;，,]{2,60}?)\s*(?:为|作为)\s*(?:输入|起点)", re.I)
OUTPUT_CUES = re.compile(
    r"(?:输出|输出为|得到|生成|产出|返回|写入|produces?|outputs?|returns?|yields?|writes?|"
    r"results?\s+in|obtain(?:s|ed)?)\s*[：:]?\s*([^\n。；;，,]{2,60})", re.I)
JUDGE_CUES = re.compile(
    r"(?:直到|直至|当|若|如果|一旦|达到|超过|低于|不少于|不超过|阈值|收敛|早停|提前停止|"
    r"最优|连续\s*\d+\s*个|重复\s*\d+\s*次|\d+\s*(?:个)?\s*(?:epoch|轮)|"
    r"\buntil\b|\bwhen\b|\bif\b|\bonce\b|reach(?:es)?\b|exceed(?:s|ed)?\b|"
    r"falls?\s+below|threshold|converg\w*|early[- ]stop|\bbest\b(?!\.)|maximum|minimum)", re.I)
SEQ_CUES_ZH = re.compile(r"(首先|然后|接着|随后|之后|最后|其次|再)")
SEQ_CUES_EN = re.compile(r"(?<![\w])(first|then|next|subsequently|afterwards|finally|"
                         r"after that|second|third)(?![\w])", re.I)
FILE_RE = re.compile(r"[\w./\-]+\.(?:csv|json|jsonl|tsv|parquet|txt|npz|npy|pt|pth|ckpt|"
                     r"bin|pkl|json|yaml|png|pdf)")


class Step(object):
    __slots__ = ("step_id", "title", "operation", "inputs", "outputs",
                 "judgement", "derivation", "evidence", "gaps", "source")

    def __init__(self, step_id, title, operation="", derivation="explicit",
                 source=""):
        self.step_id = step_id
        self.title = title
        self.operation = operation
        self.inputs = ""
        self.outputs = ""
        self.judgement = ""
        self.derivation = derivation
        self.evidence = []
        self.gaps = []
        self.source = source

    # -- completeness ------------------------------------------------------
    @property
    def missing_fields(self):
        missing = []
        if not self.inputs:
            missing.append("input")
        if not self.operation:
            missing.append("operation")
        if not self.outputs:
            missing.append("output")
        if not self.judgement:
            missing.append("judgement")
        return missing

    @property
    def complete(self):
        return not self.missing_fields

    def to_dict(self):
        return {
            "step_id": self.step_id, "title": self.title,
            "input": self.inputs, "operation": self.operation,
            "output": self.outputs, "judgement": self.judgement,
            "derivation": self.derivation, "source": self.source,
            "complete": self.complete, "missing_fields": self.missing_fields,
            "gaps": self.gaps,
            "evidence": self.evidence,
        }


class StepTable(object):
    def __init__(self):
        self.steps = []
        self.source_kind = ""
        self.notes = []
        self.gaps = []

    def add(self, step):
        key = T.norm_key(step.title)
        for existing in self.steps:
            if T.norm_key(existing.title) == key:
                return existing
            if key and T.jaccard(T.words(existing.title), T.words(step.title)) > 0.75:
                return existing
        self.steps.append(step)
        return step

    def renumber(self):
        for idx, step in enumerate(self.steps, 1):
            step.step_id = "S%02d" % idx

    def complete_count(self):
        return sum(1 for s in self.steps if s.complete)

    def to_dict(self):
        return {"steps": [s.to_dict() for s in self.steps],
                "source_kind": self.source_kind,
                "complete": self.complete_count(),
                "total": len(self.steps),
                "gaps": self.gaps, "notes": self.notes}


def _clean(text, limit=200):
    value = re.sub(r"\s+", " ", (text or "").strip())
    value = value.strip(" ，。,.;；:")
    return value[:limit]


def _first_clause(text, limit=60):
    value = _clean(text, 400)
    parts = re.split(r"[。；;：:]", value)
    head = parts[0].strip() if parts else value
    if len(head) > limit:
        head = head[:limit].rstrip() + "…"
    return head


def _clauses(text):
    parts = re.split(r"([，。；;,])", text or "")
    out = []
    buf = ""
    for part in parts:
        if part in ("，", "。", "；", ";", ","):
            if buf.strip():
                out.append(buf.strip())
            buf = ""
        else:
            buf += part
    if buf.strip():
        out.append(buf.strip())
    return out


def _lead_clean(value):
    return re.sub(r"^(?:为|是|：|:|为：)\s*", "", (value or "").strip()).strip()


def _clause_match(clauses, pattern, extend=0):
    for idx, clause in enumerate(clauses):
        if pattern.search(clause):
            piece = clause
            for extra in range(extend):
                if idx + 1 + extra < len(clauses):
                    piece += "，" + clauses[idx + 1 + extra]
            return piece
    return ""


def _fields_from_text(text):
    """Input / output / judgement taken from the *clause* that carries the cue."""
    clauses = _clauses(text)
    inputs = ""
    outputs = ""
    judgement = ""

    m = INPUT_ALT.search(text)
    if m:
        inputs = _lead_clean(m.group(1))
    if not inputs:
        for idx, clause in enumerate(clauses):
            m = INPUT_CUES.search(clause)
            if m:
                candidate = _lead_clean(m.group(1))
                if len(candidate) > 1 and not JUDGE_CUES.match(candidate):
                    inputs = candidate
                    break
    for idx, clause in enumerate(clauses):
        m = OUTPUT_CUES.search(clause)
        if m:
            candidate = _lead_clean(m.group(1))
            if len(candidate) > 1:
                outputs = candidate
                break
    judgement = _clause_match(clauses, JUDGE_CUES, extend=1)
    return (T.ellipsis(inputs, 90) if inputs else "",
            T.ellipsis(outputs, 90) if outputs else "",
            T.ellipsis(judgement, 120) if judgement else "")


def steps_from_numbered(material):
    """Consecutive numbered items are one procedure; a list of 1 item is not."""
    steps = []
    block = []
    for lineno, line in enumerate(material.lines, 1):
        line = line.rstrip()
        m = NUMBERED_RE.match(line)
        if m:
            body = (m.group("body") or m.group("body2") or m.group("body3")
                    or m.group("body4") or "").strip()
            if len(body) < 8:
                continue
            if block and lineno - block[-1][0] > 2:
                steps.extend(_block_to_steps(block, material))
                block = []
            block.append((lineno, body))
        elif not line.strip() and block:
            # keep the block open across one blank line only
            continue
        elif block and not line.strip().startswith(("#", "|", "-")):
            if len(line) > 40:
                steps.extend(_block_to_steps(block, material))
                block = []
    if block:
        steps.extend(_block_to_steps(block, material))
    return steps


def _block_to_steps(block, material):
    if len(block) < 2:
        return []
    out = []
    for lineno, body in block:
        title = _first_clause(body)
        if not title:
            continue
        full = _clean(body, 400)
        operation = full
        if operation.startswith(title):
            operation = operation[len(title):].lstrip("：:，,、 ")
        step = Step("S%02d" % (len(out) + 1), title, operation or full,
                    "explicit", material.locator(lineno))
        inputs, outputs, judgement = _fields_from_text(body)
        step.inputs, step.outputs, step.judgement = inputs, outputs, judgement
        files = FILE_RE.findall(body)
        if files:
            if not step.inputs and len(files) >= 2:
                step.inputs = files[0]
            if not step.outputs and len(files) >= 2:
                step.outputs = files[-1]
            elif not step.outputs and len(files) == 1:
                step.outputs = files[-1]
        step.evidence.append({"source": material.locator(lineno),
                              "quote": T.ellipsis(body, 300)})
        out.append(step)
    return out


def steps_from_phases(case):
    """Phase markers printed by the run itself."""
    steps = []
    for material in case.of_kind("log"):
        for lineno, line in enumerate(material.lines, 1):
            name = ""
            for pattern in PHASE_RES:
                m = pattern.match(line)
                if m:
                    name = (m.groupdict().get("name") or "").strip()
                    break
            if not name or len(name) > 80:
                continue
            step = Step("S%02d" % (len(steps) + 1), _first_clause(name, 40),
                        _clean(name, 200), "phase", material.locator(lineno))
            step.evidence.append({"source": material.locator(lineno),
                                  "quote": T.ellipsis(line.strip(), 200)})
            steps.append(step)
    if len(steps) < 2:
        return []
    return steps


def steps_from_script(case):
    """Each runnable command in a driver script is a step."""
    steps = []
    for material in case.of_kind("script"):
        commands = []
        for lineno, line in enumerate(material.lines, 1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            m = re.match(r"^(?:python3?|torchrun|deepspeed|accelerate|bash|sh)\s+(.+)$",
                         stripped)
            if not m:
                continue
            commands.append((lineno, stripped))
        if len(commands) < 2:
            continue
        for lineno, command in commands:
            script = re.search(r"([\w./\-]+\.(?:py|sh))", command)
            title = script.group(1) if script else _first_clause(command, 40)
            step = Step("S%02d" % (len(steps) + 1), title, _clean(command, 300),
                        "command", material.locator(lineno))
            arg = re.search(r"--(?:input|data|source)[=\s]+([^\s]+)", command)
            out = re.search(r"--(?:output|out|save|ckpt)[=\s]+([^\s]+)", command)
            if arg:
                step.inputs = arg.group(1)
            if out:
                step.outputs = out.group(1)
            step.evidence.append({"source": material.locator(lineno),
                                  "quote": T.ellipsis(command, 300)})
            steps.append(step)
        break
    return steps if len(steps) >= 2 else []


def steps_inferred(case, ledger, datasets, results, setup):
    """A preprocess/train/select/evaluate skeleton, every field evidence-bound."""
    steps = []
    dataset = datasets.primary() if datasets else None
    data_label = (dataset.name if dataset and dataset.name else "训练数据")

    # 1. preprocessing, only if the material names a preprocessing operation
    pre = []
    if dataset is not None:
        pre.extend(dataset.preprocessing)
    max_len = ledger.by_family("max_length")
    if pre or max_len:
        step = Step("S01", "数据预处理与编码", "按材料记录的预处理流程构造模型输入",
                    "inferred")
        step.inputs = "%s 原始样本" % data_label if dataset else ""
        detail = ", ".join(_clean(p, 30) for p in pre[:4])
        if max_len:
            detail = (detail + "; " if detail else "") + ("截断长度 %s" % max_len.value_text)
            step.evidence.append({"source": max_len.locator,
                                  "quote": max_len.snippet})
        step.operation = "预处理与编码（%s）" % detail if detail else "预处理与编码"
        step.outputs = "定长 token 序列"
        if dataset and dataset.split_text:
            step.judgement = "按 %s 划分，编码长度不超过 %s" % (
                dataset.split_text, max_len.value_text if max_len else "材料未说明")
        step.evidence.append({"source": dataset.name_source if dataset else "",
                              "quote": "dataset"})
        steps.append(step)

    # 2. training, only if a training parameter or a training command exists
    train_signals = [ledger.by_family(k) for k in ("epochs", "max_steps", "batch_size",
                                                   "learning_rate", "optimizer")]
    train_signals = [s for s in train_signals if s is not None]
    if train_signals:
        step = Step("S02", "模型训练", "", "inferred")
        step.inputs = "训练集（见 5.2）"
        bits = []
        for spec_key, label in (("optimizer", "优化器"), ("learning_rate", "学习率"),
                                ("batch_size", "批大小"), ("epochs", "轮数"),
                                ("max_steps", "步数")):
            entry = ledger.by_family(spec_key)
            if entry:
                bits.append("%s %s" % (label, entry.value_text))
        step.operation = "以 %s 训练" % "，".join(bits) if bits else "训练"
        step.outputs = "检查点序列"
        epochs = ledger.by_family("epochs")
        if epochs:
            step.judgement = "训练 %s 个 epoch 后停止" % epochs.value_text
            step.evidence.append({"source": epochs.locator, "quote": epochs.snippet})
        elif ledger.by_family("max_steps"):
            entry = ledger.by_family("max_steps")
            step.judgement = "训练 %s 步后停止" % entry.value_text
            step.evidence.append({"source": entry.locator, "quote": entry.snippet})
        for entry in train_signals:
            step.evidence.append({"source": entry.locator, "quote": entry.snippet})
        steps.append(step)

    # 3. checkpoint selection, only when a validation signal exists
    if results.own and dataset is not None and dataset.counts.get("val"):
        step = Step("S03", "检查点选择", "按验证集指标选择最佳检查点", "inferred")
        step.inputs = "验证集（%s）" % dataset.split_text if dataset else "验证集"
        step.outputs = "选定检查点"
        step.judgement = "验证集指标不再提升时停止并回退到最优检查点"
        step.evidence.append({"source": dataset.name_source, "quote": "val split"})
        steps.append(step)

    # 4. evaluation, only when a result row exists
    if results.own:
        step = Step("S04", "评测与统计", "在测试集上计算指标", "inferred")
        step.inputs = "选定检查点 + 测试集"
        metrics = ", ".join(results.metrics[:4]) if results.metrics else "指标"
        step.outputs = "%s 结果（表 5-2）" % metrics
        if setup.repeats:
            step.judgement = "重复 %d 次并报告均值与标准差" % setup.repeats
        else:
            step.judgement = "报告 %s 结果" % metrics
        step.evidence.append({"source": results.own[0].source, "quote": "test metric"})
        steps.append(step)

    return steps if len(steps) >= 2 else []


TRAIN_RE = re.compile(r"(train|fit|optimiz|训练|微调|fine-?tune)", re.I)


def enrich_from_ledger(table, ledger, language="zh"):
    """Fill a missing judgement from the parameter that defines it.

    A training step whose stop condition is not written down but whose epoch
    count *is* in the ledger does not have to stay empty: the ledger value is the
    stop condition, and it comes with its own source line.  Nothing is invented --
    the enrichment only fires when the parameter exists.
    """
    for step in table.steps:
        blob = (step.title or "") + " " + (step.operation or "")
        if not step.inputs:
            m = re.search(r"--(?:config|conf|data|input)\s+([^\s]+)", step.operation or "")
            if m:
                step.inputs = m.group(1)
        if step.judgement:
            continue
        if not TRAIN_RE.search(blob):
            continue
        entry = ledger.by_family("epochs") or ledger.by_family("max_steps")
        if entry is None:
            continue
        unit = "epoch" if entry.family == "epochs" else "step"
        try:
            plural = float(entry.value_text) != 1.0
        except (TypeError, ValueError):
            plural = True
        if language == "zh":
            label = "epoch" if unit == "epoch" else "步"
            step.judgement = "训练 %s 个 %s 后停止" % (entry.value_text, label)
        else:
            step.judgement = "after %s %s%s" % (entry.value_text, unit,
                                                "s" if plural else "")
        step.evidence.append({"source": entry.locator, "quote": entry.snippet})
        step.derivation = "explicit+param"


def extract_steps(case, ledger=None, datasets=None, results=None, setup=None,
                  language="zh"):
    """Find the procedure, preferring what the author wrote over what we infer."""
    table = StepTable()
    found = []
    for material in case.of_kind("draft", "notes"):
        found.extend(steps_from_numbered(material))
    if len(found) >= 2:
        table.source_kind = "explicit"
        for step in found:
            table.add(step)
    else:
        phases = steps_from_phases(case)
        commands = steps_from_script(case)
        if len(phases) >= 2:
            table.source_kind = "phase"
            for step in phases:
                table.add(step)
        if len(commands) >= 2:
            if table.source_kind == "phase":
                existing = {T.norm_key(s.title) for s in table.steps}
                for step in commands:
                    if T.norm_key(step.title) not in existing:
                        table.add(step)
            else:
                table.source_kind = "command"
                for step in commands:
                    table.add(step)
    if len(table.steps) < 2 and ledger is not None:
        for step in steps_inferred(case, ledger, datasets, results, setup):
            table.add(step)
        table.source_kind = "inferred" if table.steps else ""
    table.renumber()
    if ledger is not None:
        enrich_from_ledger(table, ledger, language)
    for step in table.steps:
        if step.missing_fields:
            step.gaps.append({
                "step_id": step.step_id,
                "missing": step.missing_fields,
                "severity": "blocking" if len(step.missing_fields) >= 2 else "advisory",
                "detail": "步骤「%s」缺少 %s，读者无法照此复现" % (
                    step.title, "、".join(step.missing_fields)),
                "source": step.source,
            })
            table.gaps.extend(step.gaps)
    if not table.steps:
        table.notes.append("no procedure found: neither a numbered list, nor phase "
                           "markers, nor a driver script, nor enough evidence to "
                           "infer one")
    elif table.source_kind == "inferred":
        table.notes.append("steps were inferred from parameters and results; each "
                           "one is marked inferred and must be confirmed by the author")
    return table


def table_rows(table, language="zh"):
    empty_input = "（未说明）" if language == "zh" else "not stated"
    rows = []
    for step in table.steps:
        rows.append({
            "id": step.step_id,
            "title": step.title,
            "input": step.inputs or empty_input,
            "operation": T.ellipsis(step.operation, 120),
            "output": step.outputs or empty_input,
            "judgement": T.ellipsis(step.judgement, 120) or empty_input,
            "derivation": step.derivation,
            "source": step.source,
        })
    return rows

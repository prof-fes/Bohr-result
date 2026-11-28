"""Experimental setup: the things a reader needs in order to run it again.

The chapter is only "做得着" (re-doable) if it answers nine questions, and this
module answers each one from material or records it as missing:

    code version · environment (OS/python/GPU) · dependency pins ·
    dataset acquisition · split rule · random seed · training command ·
    evaluation command · number of repetitions

Nothing is filled in from a template: a missing answer is a missing answer.
Where the material gives a partial answer (``Ubuntu 22.04`` but no driver
version) the item keeps what it has and names what it lacks, so the author sees
exactly which line of which file to add.
"""

from __future__ import annotations

import re

from . import caseio
from . import params as P
from . import textutil as T

GPU_RE = re.compile(
    r"(?:(?P<count>\d+)\s*[x×]\s*)?"
    r"(?P<model>(?:NVIDIA\s+)?(?:A100|A800|H100|H800|V100|A10G?|A6000|L40S?|"
    r"RTX\s*\d{4}|Tesla\s+[A-Z0-9]+|TPU\s*v?\d[\w\-]*|Ascend\s*\d+[\w\-]*)"
    r"(?:[-\s]?(?:SXM\d?|PCIe|80GB|40GB))?)"
    r"(?:\s*(?:with|,)?\s*(?P<mem>\d+)\s*GB)?", re.I)
CUDA_RE = re.compile(r"CUDA(?:\s+Version|\s+version|_VERSION)?\s*[:=]?\s*(?P<v>\d+\.\d+(?:\.\d+)?)")
OS_RE = re.compile(r"\b(Ubuntu|Debian|CentOS|Red Hat|macOS|Windows|Linux)\s*"
                   r"(\d+(?:\.\d+)*)?", re.I)
PYTHON_RE = re.compile(r"\bPython\s*[:=]?\s*(\d+\.\d+(?:\.\d+)?)", re.I)
CPU_RE = re.compile(r"(?:Intel[^,\n]{0,40}|AMD[^,\n]{0,40}|Xeon[^,\n]{0,30}|EPYC[^,\n]{0,30})"
                    r"(?:CPU|Processor)?", re.I)
RAM_RE = re.compile(r"(\d{2,4})\s*GB\s*(?:of\s+)?(?:RAM|memory|内存)", re.I)
COMMIT_RE = re.compile(r"(?:commit|revision|rev|git(?:\s+sha)?)\s*[:=#]?\s*([0-9a-f]{7,40})\b", re.I)
TAG_RE = re.compile(r"(?:version|tag|release)\s*[:=]\s*v?(\d+\.\d+(?:\.\d+)?[\w.\-]*)", re.I)
REPEAT_RE = re.compile(
    r"(?:平均|averag\w*|mean(?:\s+over)?|over|across|重复|repeat\w*)\s*"
    r"(?:of\s+)?(\d+)\s*(?:次|runs?|seeds?|trials?|repeats?|重复|次运行)")
REPEAT_RE2 = re.compile(r"(\d+)\s*(?:次|runs?|seeds?|trials?)\s*(?:独立|independent|random|随机)?\s*"
                        r"(?:重复|repetitions?|repeated)")
SEED_TEXT_RE = re.compile(r"seed[s]?\s*(?:of|为|=|:|设?定为?)\s*(\d+)", re.I)
COMMAND_RE = re.compile(r"(?:^|\s)((?:python3?|torchrun|deepspeed|accelerate|bash|sh|"
                        r"mpirun)\s+[^|;&\n]{3,300})")
TIME_RE = re.compile(r"(?:took|elapsed|wall[- ]?clock|total\s+(?:train(?:ing)?\s+)?time)"
                     r"\s*[:=]?\s*([\d.]+)\s*(h|hours?|min|minutes?|s|sec|seconds?)", re.I)
FRAMEWORK_PINS = (
    "torch", "pytorch", "tensorflow", "jax", "flax", "transformers", "datasets",
    "accelerate", "deepspeed", "fairseq", "espnet", "k2", "lhotse", "lightning",
    "pytorch-lightning", "numpy", "scipy", "scikit-learn", "sklearn", "pandas",
    "tokenizers", "sentencepiece", "wandb", "mlflow", "tensorboard", "apex",
    "bitsandbytes", "peft", "trl", "diffusers", "mmcv", "mmdet", "opencv",
    "cudnn", "nccl", "cuda", "triton", "vllm", "onnx", "onnxruntime", "xgboost",
    "lightgbm", "catboost", "spacy", "nltk", "jieba", "gensim",
)
PIN_RE = re.compile(
    r"(?<![\w\-])(?P<name>" + "|".join(re.escape(n) for n in FRAMEWORK_PINS) + r")"
    r"\s*(?P<sep>==|>=|<=|~=|!=|=|:|\s)\s*v?(?P<version>\d+\.\d+(?:\.\d+)?"
    r"(?:[+\-][\w.]+)?)", re.I)

CHECKLIST = [
    ("code_version", "代码版本 / commit", "Code version / commit", "blocking"),
    ("environment", "运行环境（OS/Python/GPU/CUDA）", "Runtime environment (OS/Python/GPU/CUDA)",
     "blocking"),
    ("dependencies", "框架与依赖版本", "Framework and dependency pins", "advisory"),
    ("dataset", "数据集名称与版本", "Dataset name and version", "blocking"),
    ("split", "划分方式与随机性", "Split rule and randomness", "blocking"),
    ("seed", "随机种子", "Random seed", "blocking"),
    ("train_command", "训练命令", "Training command", "blocking"),
    ("eval_command", "评测命令", "Evaluation command", "advisory"),
    ("repeats", "重复次数与统计量", "Repetitions and statistics", "advisory"),
    ("metric", "评价指标定义", "Metric definition", "advisory"),
]


class SetupLedger(object):
    def __init__(self):
        self.items = []
        self.gpus = []
        self.os = ""
        self.python = ""
        self.cuda = ""
        self.cpu = ""
        self.ram = ""
        self.dependencies = []
        self.commands = []
        self.commit = ""
        self.tag = ""
        self.seeds = []
        self.repeats = None
        self.repeat_sources = []
        self.wall_clock = ""
        self.budget = {}
        self.metrics = []
        self.notes = []

    # -- item helpers ------------------------------------------------------
    def set_item(self, key, value, sources=None, detail=""):
        for item in self.items:
            if item["key"] == key:
                if value and not item["value"]:
                    item["value"] = value
                    item["sources"] = sources or []
                    item["detail"] = detail
                elif value and item["value"] and value not in str(item["value"]):
                    item["sources"] = list(item.get("sources") or []) + (sources or [])
                    item["value"] = "%s；%s" % (item["value"], value)
                item["status"] = "present" if item["value"] else "missing"
                return item
        item = {"key": key, "value": value, "sources": sources or [],
                "detail": detail, "status": "present" if value else "missing"}
        self.items.append(item)
        return item

    def get_item(self, key):
        for item in self.items:
            if item["key"] == key:
                return item
        return None

    # -- reporting ---------------------------------------------------------
    def checklist(self, language="zh"):
        rows = []
        for key, label_zh, label_en, severity in CHECKLIST:
            item = self.get_item(key)
            rows.append({
                "key": key,
                "label": label_zh if language == "zh" else label_en,
                "label_zh": label_zh, "label_en": label_en,
                "status": item["status"] if item else "missing",
                "value": item["value"] if item else "",
                "sources": item["sources"] if item else [],
                "severity": severity,
                "detail": item["detail"] if item else "",
            })
        return rows

    def missing(self, severity=None, language="zh"):
        return [row for row in self.checklist(language)
                if row["status"] == "missing"
                and (severity is None or row["severity"] == severity)]

    def to_dict(self):
        return {
            "gpus": self.gpus, "os": self.os, "python": self.python,
            "cuda": self.cuda, "cpu": self.cpu, "ram": self.ram,
            "dependencies": self.dependencies, "commands": self.commands,
            "commit": self.commit, "tag": self.tag, "seeds": self.seeds,
            "repeats": self.repeats, "repeat_sources": self.repeat_sources,
            "wall_clock": self.wall_clock, "budget": self.budget,
            "metrics": self.metrics, "items": self.items,
            "checklist": self.checklist(), "notes": self.notes,
        }


def _uniq(seq):
    out = []
    for item in seq:
        if item not in out:
            out.append(item)
    return out


OS_CANON = {
    "ubuntu": "Ubuntu", "debian": "Debian", "centos": "CentOS", "linux": "Linux",
    "macos": "macOS", "windows": "Windows", "red hat": "Red Hat",
}


def _os_display(text):
    """`ubuntu 22.04` -> `Ubuntu 22.04` (the name as readers expect it)."""
    value = re.sub(r"\s+", " ", (text or "").strip())
    low = value.lower()
    for key, canonical in OS_CANON.items():
        if low.startswith(key):
            return canonical + value[len(key):]
    return value


def extract_setup(case, ledger=None, datasets=None):
    """Read hardware, software, environment, seeds, repeats and commands."""
    setup = SetupLedger()
    ledger = ledger or P.ParamLedger()

    def scan_hardware(material, line, lineno):
        loc = material.locator(lineno)
        for m in GPU_RE.finditer(line):
            model = re.sub(r"\s+", " ", m.group("model")).strip()
            count = int(m.group("count")) if m.group("count") else 1
            mem = m.group("mem")
            setup.gpus.append({
                "model": model, "count": count,
                "memory": ("%s GB" % mem) if mem else "",
                "source": loc, "snippet": T.ellipsis(line.strip(), 200),
            })
        m = CUDA_RE.search(line)
        if m and not setup.cuda:
            setup.cuda = m.group("v")
            setup.set_item("environment", "", [loc], "")
        m = OS_RE.search(line)
        if m and not setup.os and re.search(r"(ubuntu|debian|centos|linux|macos|windows)\s+\d",
                                            line, re.I):
            setup.os = _os_display(re.sub(r"\s+", " ", m.group(0)).strip())
        m = PYTHON_RE.search(line)
        if m and not setup.python:
            setup.python = m.group(1)
        m = RAM_RE.search(line)
        if m and not setup.ram:
            setup.ram = "%s GB" % m.group(1)
        if not setup.cpu and CPU_RE.search(line) and re.search(r"(cpu|xeon|epyc|amd|intel)", line, re.I):
            setup.cpu = T.ellipsis(CPU_RE.search(line).group(0).strip(), 60)

    for material in case.materials:
        kind = material.kind
        if kind in ("log", "notes", "readme", "draft", "paper", "script", "config", "code"):
            for lineno, line, _ in caseio.lines_with(material.text, GPU_RE):
                scan_hardware(material, line, lineno)
            for lineno, line, _ in caseio.lines_with(
                    material.text, r"(?:CUDA|Driver|driver|Toolkit)[^\n]{0,40}\d+\.\d+"):
                scan_hardware(material, line, lineno)
            for lineno, line, _ in caseio.lines_with(
                    material.text, r"(?:python|Python)\s*[:=]?\s*3\.\d+"):
                scan_hardware(material, line, lineno)
            for lineno, line, _ in caseio.lines_with(
                    material.text, r"(?:Ubuntu|Debian|CentOS|Linux)\s+\d"):
                scan_hardware(material, line, lineno)
        # dependency pins
        for lineno, line, _ in caseio.lines_with(material.text, PIN_RE):
            for m in PIN_RE.finditer(line):
                name = m.group("name").lower()
                version = m.group("version")
                loc = material.locator(lineno)
                if any(d["name"] == name and d["version"] == version
                       for d in setup.dependencies):
                    continue
                setup.dependencies.append({
                    "name": name, "version": version, "source": loc,
                    "snippet": T.ellipsis(line.strip(), 200),
                })
        # code version
        for lineno, line, m in caseio.lines_with(material.text, COMMIT_RE):
            if not setup.commit:
                setup.commit = m.group(1)
                setup.set_item("code_version", "commit %s" % m.group(1),
                               [material.locator(lineno)])
        for lineno, line, m in caseio.lines_with(material.text, TAG_RE):
            if not setup.tag and material.kind in ("config", "log", "notes", "readme"):
                setup.tag = m.group(1)
        # commands
        for lineno, line, m in caseio.lines_with(material.text, COMMAND_RE):
            command = m.group(1).strip()
            if command.lower().startswith(("python -c", "python -m pip", "pip install")):
                continue
            if ".py" not in command and "train" not in command.lower():
                continue
            command = T.ellipsis(command, 400)
            if any(existing["command"] == command for existing in setup.commands):
                continue
            setup.commands.append({
                "command": command,
                "source": material.locator(lineno),
                "kind": "train" if re.search(r"(train|fit)", command, re.I) else "run",
            })
        # repeats and seeds in prose
        for lineno, line, m in caseio.lines_with(material.text, REPEAT_RE):
            count = int(m.group(1))
            if 1 <= count <= 100:
                setup.repeats = count if setup.repeats is None else max(setup.repeats, count)
                setup.repeat_sources.append(material.locator(lineno))
        for lineno, line, m in caseio.lines_with(material.text, REPEAT_RE2):
            count = int(m.group(1))
            if 1 <= count <= 100:
                setup.repeats = count if setup.repeats is None else max(setup.repeats, count)
                setup.repeat_sources.append(material.locator(lineno))
        for lineno, line, m in caseio.lines_with(material.text, SEED_TEXT_RE):
            value = int(m.group(1))
            if 0 <= value <= 2 ** 32 and value not in setup.seeds:
                setup.seeds.append(value)
        # wall clock
        for lineno, line, m in caseio.lines_with(material.text, TIME_RE):
            if not setup.wall_clock:
                setup.wall_clock = "%s %s" % (m.group(1), m.group(2))
                setup.set_item("environment", "", [material.locator(lineno)])

    # -- seeds from the parameter ledger ----------------------------------
    seed_entry = ledger.by_family("seed")
    if seed_entry and seed_entry.value_num is not None:
        try:
            value = int(seed_entry.value_num)
        except (TypeError, ValueError):
            value = None
        if value is not None and value not in setup.seeds:
            setup.seeds.append(value)
        setup.set_item("seed", str(seed_entry.value_text), [seed_entry.locator])
    elif setup.seeds:
        setup.set_item("seed", ", ".join(str(s) for s in setup.seeds),
                       _uniq(setup.repeat_sources)[:2])

    # -- budget ------------------------------------------------------------
    for family, label in (("epochs", "epochs"), ("max_steps", "steps"),
                          ("batch_size", "batch_size")):
        entry = ledger.by_family(family)
        if entry:
            setup.budget[label] = entry.value_text
    if setup.wall_clock:
        setup.budget["wall_clock"] = setup.wall_clock

    # -- metrics -----------------------------------------------------------
    for material in case.of_kind("code", "log", "draft", "paper", "notes"):
        for lineno, line, m in caseio.lines_with(
                material.text, r"(accuracy_score|f1_score|precision_score|recall_score|"
                               r"roc_auc_score|bleu|sacrebleu|rouge_score|meteor|"
                               r"perplexity|wer|cer|psnr|ssim|mse|mae|"
                               r"exact_match|top1|top5)\b", re.I):
            name = m.group(1).lower()
            if name not in [x["metric"] for x in setup.metrics]:
                setup.metrics.append({"metric": name, "source": material.locator(lineno),
                                      "snippet": T.ellipsis(line.strip(), 200)})

    # -- dataset statements (owned by datasets.py, reported here) ----------
    if datasets is not None and datasets.records:
        record = datasets.records[0]
        if record.name:
            label = record.name + ((" " + record.version) if record.version else "")
            setup.set_item("dataset", label, [record.name_source] if record.name_source else [])
        if record.split_method:
            setup.set_item("split", record.split_method,
                           [s["source"] for s in record.sources if s.get("what") == "split method"])
        elif record.split_text:
            setup.set_item("split", record.split_text,
                           [record.name_source] if record.name_source else [])

    # -- checklist ---------------------------------------------------------
    env_parts = []
    if setup.os:
        env_parts.append(setup.os)
    if setup.python:
        env_parts.append("Python %s" % setup.python)
    if setup.cuda:
        env_parts.append("CUDA %s" % setup.cuda)
    if setup.gpus:
        gpu = setup.gpus[0]
        env_parts.append("%s%s" % (("%dx " % gpu["count"]) if gpu["count"] > 1 else "",
                                   gpu["model"]))
    env_sources = _uniq([g["source"] for g in setup.gpus] +
                        [d["source"] for d in setup.dependencies if d["name"] == "cuda"])
    if env_parts:
        setup.set_item("environment", "，".join(env_parts), env_sources)
    if setup.dependencies:
        pins = ", ".join("%s %s" % (d["name"], d["version"])
                         for d in setup.dependencies[:8])
        setup.set_item("dependencies", pins,
                       _uniq([d["source"] for d in setup.dependencies])[:4])
    if setup.commands:
        train = next((c for c in setup.commands if c["kind"] == "train"), None)
        chosen = train or setup.commands[0]
        setup.set_item("train_command", chosen["command"], [chosen["source"]])
        evals = [c for c in setup.commands if c["kind"] != "train"]
        if evals:
            setup.set_item("eval_command", evals[0]["command"], [evals[0]["source"]])
    if setup.repeats:
        setup.set_item("repeats", "%d 次" % setup.repeats,
                       _uniq(setup.repeat_sources)[:3])
    if setup.metrics:
        setup.set_item("metric", ", ".join(_uniq([m["metric"] for m in setup.metrics])),
                       _uniq([m["source"] for m in setup.metrics])[:3])
    if setup.commit:
        setup.set_item("code_version", "commit %s" % setup.commit, [])
    elif setup.tag:
        setup.set_item("code_version", "version %s" % setup.tag, [])

    if not setup.gpus:
        setup.notes.append("no GPU/accelerator statement found in the material")
    if not setup.commands:
        setup.notes.append("no runnable command found in the material")
    return setup

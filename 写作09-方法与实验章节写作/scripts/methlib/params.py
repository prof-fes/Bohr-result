"""The parameter ledger: every value the chapter is allowed to print.

A Methods & Experiments chapter is judged on numbers, and numbers are where
drafts drift: ``lr: 3e-4`` in the config, ``learning_rate=0.0002`` in the log of
the run that produced the table, ``batch size 512`` in the draft because it was
copied from an earlier experiment.  This module builds the ledger that makes
those three visible instead of averaging them into prose.

For every parameter the ledger keeps

* the value **as written** in the source (``value_text``), so the chapter never
  re-renders a number into something the author did not write;
* a numeric form (``value_num``) for comparison only;
* the source: material, line, format and the verbatim line (``snippet``);
* a precedence, because "what ran" beats "what was configured" beats "what the
  default was" beats "what the earlier draft said";

and for every *family* it decides one canonical entry plus, when the sources
disagree, a **conflict** that the chapter must mention and the author must
confirm.  A parameter no source supports is never invented: it becomes a gap.

Nothing here reads the network or the model.  The extraction is lexical and
deterministic, which is what makes the locators checkable.
"""

from __future__ import annotations

import re

from . import caseio
from . import textutil as T

# --------------------------------------------------------------- families ----

#: family -> spec.  ``aliases`` are safe anywhere; ``weak`` only in structured
#: sources (a config key or a Namespace dump), never in prose, because "batch"
#: and "step" are ordinary English words.
FAMILY_SPECS = [
    dict(key="learning_rate", zh="学习率", en="learning rate", unit="",
         target="optimization", prec=1,
         aliases=["learning_rate", "learning rate", "lr", "init_lr", "base_lr",
                  "peak_lr", "max_lr", "学习率"],
         weak=["lrate", "eta"]),
    dict(key="batch_size", zh="批大小", en="batch size", unit="样本/步",
         target="optimization", prec=1,
         aliases=["batch_size", "batch size", "train_batch_size",
                  "per_device_train_batch_size", "micro_batch_size",
                  "batchsize", "批大小", "批尺寸"],
         weak=["bs", "batch"]),
    dict(key="grad_accum", zh="梯度累积步数", en="gradient accumulation steps",
         unit="步", target="optimization", prec=1,
         aliases=["gradient_accumulation_steps", "grad_accum", "accum_steps",
                  "gradient accumulation", "梯度累积"],
         weak=["accum"]),
    dict(key="epochs", zh="训练轮数", en="training epochs", unit="epoch",
         target="training", prec=1,
         aliases=["epochs", "epoch", "num_epochs", "num_train_epochs",
                  "n_epochs", "max_epochs", "训练轮数", "轮数", "迭代轮数"],
         weak=["nep"]),
    dict(key="max_steps", zh="训练步数", en="training steps", unit="step",
         target="training", prec=1,
         aliases=["max_steps", "train_steps", "num_steps", "total_steps",
                  "训练步数", "总步数"],
         weak=["steps"]),
    dict(key="warmup", zh="预热步数", en="warmup", unit="step", target="optimization",
         prec=1,
         aliases=["warmup_steps", "warmup", "lr_warmup_steps", "预热步数", "预热"],
         weak=[]),
    dict(key="warmup_ratio", zh="预热比例", en="warmup ratio", unit="", target="optimization",
         prec=1, aliases=["warmup_ratio", "warmup_proportion"], weak=[]),
    dict(key="weight_decay", zh="权重衰减", en="weight decay", unit="", target="optimization",
         prec=1, aliases=["weight_decay", "wd", "l2_penalty", "权重衰减"], weak=[]),
    dict(key="dropout", zh="丢弃率", en="dropout", unit="", target="model", prec=1,
         aliases=["dropout", "dropout_rate", "dropout_prob", "p_drop", "丢弃率"], weak=[]),
    dict(key="attention_dropout", zh="注意力丢弃率", en="attention dropout", unit="",
         target="model", prec=1, aliases=["attention_dropout", "attn_dropout",
                                          "attention_dropout_prob"], weak=[]),
    dict(key="optimizer", zh="优化器", en="optimizer", unit="", target="optimization",
         prec=1, aliases=["optimizer", "optim", "optimizer_type", "优化器"], weak=[]),
    dict(key="scheduler", zh="学习率调度", en="learning-rate schedule", unit="",
         target="optimization", prec=1,
         aliases=["lr_scheduler_type", "scheduler", "lr_scheduler", "schedule",
                  "lr_schedule", "调度器", "学习率调度"], weak=[]),
    dict(key="seed", zh="随机种子", en="random seed", unit="", target="environment",
         prec=1, aliases=["seed", "random_seed", "manual_seed", "torch_seed",
                          "training_seed", "随机种子", "种子"], weak=[]),
    dict(key="max_length", zh="最大长度", en="maximum sequence length", unit="token",
         target="data", prec=1,
         aliases=["max_length", "max_len", "max_seq_length", "seq_length",
                  "max_seq_len", "sequence_length", "最大长度", "截断长度"],
         weak=["seqlen"]),
    dict(key="hidden_size", zh="隐藏层维度", en="hidden size", unit="维", target="model",
         prec=1, aliases=["hidden_size", "d_model", "hidden_dim", "emb_size",
                          "n_embd", "隐藏层维度", "隐藏维度"], weak=[]),
    dict(key="num_layers", zh="层数", en="number of layers", unit="层", target="model",
         prec=1, aliases=["num_layers", "n_layers", "num_hidden_layers",
                          "n_layer", "encoder_layers", "decoder_layers", "层数"],
         weak=[]),
    dict(key="num_heads", zh="注意力头数", en="number of attention heads", unit="个",
         target="model", prec=1,
         aliases=["num_heads", "n_heads", "num_attention_heads", "n_head",
                  "attention_heads", "注意力头数", "头数"], weak=[]),
    dict(key="precision", zh="数值精度", en="numeric precision", unit="", target="environment",
         prec=1, aliases=["precision", "dtype", "fp16", "bf16", "mixed_precision",
                          "amp", "精度"], weak=["half"]),
    dict(key="grad_clip", zh="梯度裁剪阈值", en="gradient clipping", unit="", target="optimization",
         prec=1, aliases=["max_grad_norm", "grad_clip", "clip_grad_norm",
                          "gradient_clipping", "梯度裁剪"], weak=[]),
    dict(key="label_smoothing", zh="标签平滑", en="label smoothing", unit="", target="optimization",
         prec=1, aliases=["label_smoothing", "label_smoothing_factor",
                          "ls_factor", "标签平滑"], weak=[]),
    dict(key="beam_size", zh="束宽", en="beam size", unit="", target="evaluation",
         prec=1, aliases=["beam_size", "beam", "num_beams", "束宽", "beam width"],
         weak=[]),
    dict(key="train_ratio", zh="训练集比例", en="training split", unit="", target="data",
         prec=1, aliases=["train_ratio", "train_split", "train_frac",
                          "training_split", "训练集比例"], weak=[]),
    dict(key="val_ratio", zh="验证集比例", en="validation split", unit="", target="data",
         prec=1, aliases=["val_ratio", "valid_ratio", "validation_split",
                          "val_split", "dev_ratio", "验证集比例"], weak=[]),
    dict(key="test_ratio", zh="测试集比例", en="test split", unit="", target="data",
         prec=1, aliases=["test_ratio", "test_split", "test_frac", "测试集比例"],
         weak=[]),
    dict(key="num_gpus", zh="GPU 数量", en="number of GPUs", unit="卡", target="environment",
         prec=1, aliases=["num_gpus", "n_gpu", "gpu_count", "nproc_per_node",
                          "world_size", "GPU 数量", "显卡数量"], weak=["devices"]),
    dict(key="eval_metric", zh="主要评价指标", en="primary metric", unit="", target="evaluation",
         prec=1, aliases=["metric", "eval_metric", "metrics", "primary_metric",
                          "评价指标", "指标"], weak=[]),
]

FAMILY_BY_KEY = {spec["key"]: spec for spec in FAMILY_SPECS}

#: source kind -> precedence (lower wins)
PRECEDENCE = {"log": 1, "config": 2, "script": 3, "notes": 4, "draft": 5,
              "code": 6, "paper": 7}

#: unit hints that make a bare number checkable
UNIT_HINTS = {"token": "token", "tokens": "token", "epoch": "epoch", "epochs": "epoch",
              "step": "step", "steps": "step", "layer": "层", "layers": "层",
              "head": "个", "heads": "个", "gpu": "卡", "gpus": "卡",
              "%": "%", "gb": "GB", "g": "GB", "mb": "MB"}


def _alias_table():
    table = {}
    weak = {}
    for spec in FAMILY_SPECS:
        for alias in spec["aliases"]:
            table[_norm_name(alias)] = spec["key"]
        for alias in spec.get("weak") or []:
            weak[_norm_name(alias)] = spec["key"]
    return table, weak


def _norm_name(name):
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", str(name).lower())


ALIASES, WEAK_ALIASES = _alias_table()


def family_of(name, allow_weak=True):
    key = _norm_name(name)
    if not key:
        return None
    if key in ALIASES:
        return ALIASES[key]
    if allow_weak and key in WEAK_ALIASES:
        return WEAK_ALIASES[key]
    # suffix/prefix match on aliases (``model.learning_rate``, ``lr_main``)
    for alias, family in ALIASES.items():
        if len(alias) >= 4 and (key.endswith(alias) or key.startswith(alias)):
            return family
    return None


# ------------------------------------------------------------------ records ---

class ParamHit(object):
    """One appearance of a parameter value in one source."""

    __slots__ = ("family", "name", "value_text", "value_num", "value_raw",
                 "unit", "target", "source_kind", "material", "lineno",
                 "snippet", "format", "path", "notes")

    def __init__(self, family, name, value_text, source_kind, material=None,
                 lineno=None, snippet="", fmt="", path=""):
        self.family = family
        self.name = name
        self.value_text = (value_text or "").strip()
        self.value_num = caseio.as_number(self.value_text)
        self.value_raw = None
        self.unit = ""
        self.target = ""
        self.source_kind = source_kind
        self.material = material
        self.lineno = lineno
        self.snippet = snippet or ""
        self.format = fmt
        self.path = path
        self.notes = []

    # -- identity ----------------------------------------------------------
    @property
    def rel(self):
        return self.material.rel if self.material else ""

    @property
    def locator(self):
        if not self.material:
            return "case.json#%s" % self.path if self.path else ""
        return self.material.locator(self.lineno)

    @property
    def precedence(self):
        return PRECEDENCE.get(self.source_kind, 9)

    def comparable(self):
        """A key that says whether two hits mean the same value."""
        if self.value_num is not None:
            return ("num", _round_num(self.value_num))
        return ("str", _norm_name(self.value_text))

    def to_dict(self):
        return {
            "family": self.family, "name": self.name,
            "value_text": self.value_text, "value_num": self.value_num,
            "source_kind": self.source_kind, "source": self.locator,
            "format": self.format, "snippet": T.ellipsis(self.snippet, 300),
        }

    def __repr__(self):
        return "<Hit %s=%s %s>" % (self.name, self.value_text, self.locator)


def _round_num(value):
    try:
        return round(float(value), 12)
    except (TypeError, ValueError):
        return value


# ---------------------------------------------------------------- extraction ---

_VALUE_TOKEN = re.compile(r"^[+-]?(?:\d+(?:[.,]\d+)*|\.\d+)(?:[eE][+-]?\d+)?%?$")


def _value_from_line(line, key):
    """Pull the value text for ``key`` out of a ``key: value`` line."""
    pattern = re.escape(key)
    m = re.search(r"(?:^|[\s,{(\[])%s\s*[:=]\s*([^\s,;#}\])]+)" % pattern, line)
    if m:
        return m.group(1).strip().strip('"').strip("'").rstrip(",")
    m = re.search(r"--%s[=\s]+([^\s,;]+)" % pattern, line)
    if m:
        return m.group(1).strip()
    return ""


def hits_from_config(material):
    """Every leaf of a config file, whether or not it is a known family."""
    out = []
    for key, value, lineno, fmt in caseio.parse_config(material):
        if value is None:
            continue
        if isinstance(value, list):
            if len(value) > 6:
                continue
            text = ",".join(str(v) for v in value)
        else:
            text = str(value)
        name = key.split(".")[-1]
        name = re.sub(r"\[\d+\]$", "", name)
        family = family_of(name)
        line = material.line_text(lineno) if lineno else ""
        raw = _value_from_line(line, key.split(".")[-1]) if line else ""
        if raw:
            text = raw
        out.append(ParamHit(family or ("cfg:" + _norm_name(name)), name, text,
                            "config", material, lineno,
                            line or ("%s = %s" % (key, text)), fmt, key))
    return out


_NS_RE = re.compile(r"Namespace\(([^)]*)\)")
_KV_RE = re.compile(r"(?<![\w.])([A-Za-z_][\w.\-]*)\s*[=:]\s*"
                    r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?%?|true|false|"
                    r"True|False|None|null|[A-Za-z_][\w\-]+)")
_HYDRA_ROW = re.compile(r"[│|]\s*([\w.\-]+)\s*[│|]\s*([^│|]+?)\s*[│|]")


def hits_from_log(material):
    """Parameters written into a log: ``k=v``, argparse dumps, hydra tables."""
    out = []
    for lineno, line, _ in caseio.lines_with(material.text, _NS_RE):
        for group in _NS_RE.findall(line):
            for part in re.split(r",\s*", group):
                m = re.match(r"^([\w.\-]+)\s*=\s*(.+)$", part.strip())
                if not m:
                    continue
                name = m.group(1)
                family = family_of(name)
                if family is None:
                    continue
                out.append(ParamHit(family, name, m.group(2).strip(), "log",
                                    material, lineno, line, "namespace"))
    for lineno, line, match in caseio.lines_with(material.text, _HYDRA_ROW):
        name = match.group(1).strip()
        value = match.group(2).strip()
        family = family_of(name)
        if family and value and value not in ("None", "-"):
            out.append(ParamHit(family, name, value, "log", material, lineno,
                                line, "hydra"))
    for lineno, line, _ in caseio.lines_with(material.text, _KV_RE):
        low = line.lower()
        if any(bad in low for bad in ("traceback", "error:", "warning:", " http")):
            continue
        for m in _KV_RE.finditer(line):
            name = m.group(1)
            if name.lower() in ("http", "https", "ratio"):
                continue
            family = family_of(name)
            if family is None:
                continue
            value = m.group(2).strip()
            if value.lower() in ("none", "null"):
                continue
            out.append(ParamHit(family, name, value, "log", material, lineno,
                                line, "kv"))
    return out


_ARG_RE = re.compile(r"--([A-Za-z][\w\-]+)(?:[=\s]+)([^\s,;\"']+)")


def hits_from_script(material):
    """Flags of the command line a script actually runs."""
    out = []
    for lineno, line, _ in caseio.lines_with(material.text, _ARG_RE):
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        for m in _ARG_RE.finditer(line):
            name = m.group(1).replace("-", "_")
            family = family_of(name)
            if family is None:
                continue
            value = m.group(2).strip()
            if value.startswith("--"):
                continue
            out.append(ParamHit(family, name, value, "script", material, lineno,
                                line, "argv"))
    return out


_ADDARG_RE = re.compile(
    r"add_argument\(\s*[\"']--?([\w\-]+)[\"']([^)]*)\)", re.S)
_CONST_RE = re.compile(r"^([A-Z][A-Z0-9_]{2,})\s*(?::\s*[\w\[\], ]+)?=\s*(.+?)\s*(?:#.*)?$")


def hits_from_code(material):
    """``add_argument(... default=X)`` and module-level CONSTANTS."""
    out = []
    for match in _ADDARG_RE.finditer(material.text):
        name = match.group(1).replace("-", "_")
        body = match.group(2) or ""
        family = family_of(name)
        if family is None:
            continue
        line_no = material.text.count("\n", 0, match.start()) + 1
        default = re.search(r"default\s*=\s*([^,)]+)", body)
        if not default:
            continue
        value = default.group(1).strip().strip('"').strip("'")
        if value in ("None", "False", "True"):
            continue
        out.append(ParamHit(family, name, value, "code", material, line_no,
                            material.line_text(line_no), "argparse"))
    for lineno, line, _ in caseio.lines_with(material.text, _CONST_RE):
        m = _CONST_RE.match(line.strip())
        if not m:
            continue
        name = m.group(1)
        family = family_of(name)
        if family is None:
            continue
        value = m.group(2).strip().strip('"').strip("'")
        if value.startswith(("{", "[", "(")) or value in ("None", "True", "False"):
            continue
        out.append(ParamHit(family, name, value, "code", material, lineno, line,
                            "constant"))
    return out


_PROSE_PATTERNS = [
    r"{alias}(?:\s*(?:为|是|设为|设定为|取|使用|采用|=|:|＝))?\s*[=:]?\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?%?)",
    r"{alias}\s*(?:of|was|is|set to|equals)\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?%?)",
]

_PROSE_SEP = (r"(?:\s*(?:为|是|设为|设定为|取|使用|采用|取为|=|:|＝|of|was set to|"
              r"is set to|was|is|set to)\s*)?")


def hits_from_prose(material, kind=None):
    """Values a draft/notes/paper states in running text.

    Two directions are needed because both are ordinary English and Chinese:
    ``lr 3e-4`` / ``学习率 3e-4`` (cue then value) and ``50 epochs`` /
    ``32 个 token`` (value then cue).  Without the second one, the most common
    wrong number in a draft -- "trained for 50 epochs" against a config of 12 --
    is invisible.
    """
    out = []
    kind = kind or material.kind
    source_kind = {"draft": "draft", "notes": "notes", "paper": "paper"}.get(kind, "draft")
    text = material.text
    number = r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?%?)"
    for spec in FAMILY_SPECS:
        for alias in spec["aliases"]:
            if not alias:
                continue
            forward = re.compile(
                r"(?<![\w])" + re.escape(alias) + r"(?![\w])\s*"
                + _PROSE_SEP + r"\s*" + number, re.I)
            backward = re.compile(
                number + r"\s*(?:个|次|张|条)?\s*" + re.escape(alias) + r"(?![\w])",
                re.I)
            for pattern in (forward, backward):
                for m in pattern.finditer(text):
                    value = m.group(1)
                    if pattern is backward:
                        before = text[max(0, m.start() - 4):m.start()].lower()
                        if any(cue in before for cue in ("连续", "每", "前", "第",
                                                        "patience", "window", "within")):
                            continue
                    lineno = material.line_of(m.start())
                    out.append(ParamHit(spec["key"], alias, value, source_kind,
                                        material, lineno,
                                        material.line_text(lineno), "prose"))
    return out


def extract_hits(case):
    """Run every extractor over every material, in a deterministic order."""
    hits = []
    for material in case.materials:
        kind = material.kind
        if kind == "config":
            hits.extend(hits_from_config(material))
        elif kind == "log":
            hits.extend(hits_from_log(material))
        elif kind == "script":
            hits.extend(hits_from_script(material))
        elif kind == "code":
            hits.extend(hits_from_code(material))
        elif kind in ("draft", "notes", "paper"):
            hits.extend(hits_from_prose(material, kind))
            if kind == "draft":
                hits.extend(hits_from_config(material))
        elif kind == "table":
            continue
        elif kind == "readme":
            hits.extend(hits_from_script(material))
            hits.extend(hits_from_prose(material, "notes"))
    return hits


# -------------------------------------------------------------- plausibility ---

def unit_of(family, value_text):
    spec = FAMILY_BY_KEY.get(family)
    unit = spec["unit"] if spec else ""
    m = re.search(r"([A-Za-z%]+)\s*$", value_text or "")
    if m and m.group(1).lower() in UNIT_HINTS:
        unit = UNIT_HINTS[m.group(1).lower()]
    return unit


def check_value(family, value_text, num, ledger_values=None):
    """Lexical sanity checks.  Returns a list of reasons, empty when plausible."""
    reasons = []
    spec = FAMILY_BY_KEY.get(family)
    if spec is None:
        return reasons
    text = (value_text or "").strip()
    low = text.lower()
    numlike = num is not None

    def bad(msg):
        reasons.append(msg)

    if family in ("learning_rate", "weight_decay", "dropout", "attention_dropout",
                  "label_smoothing", "warmup_ratio", "train_ratio", "val_ratio",
                  "test_ratio") and numlike:
        if not (0.0 < num <= 1.0):
            bad("%s=%s 超出 (0, 1] 区间" % (spec["zh"], text))
    if family == "learning_rate" and numlike and num > 0.1:
        bad("学习率 %s 通常不高于 0.1" % text)
    if family == "batch_size" and numlike:
        if num <= 0 or num != int(num):
            bad("批大小 %s 不是正整数" % text)
    if family in ("epochs", "max_steps", "warmup", "num_layers", "num_heads",
                  "num_gpus", "grad_accum") and numlike:
        if num <= 0 or num != int(num):
            bad("%s=%s 不是正整数" % (spec["zh"], text))
    if family == "max_length" and numlike and (num < 8 or num > 1000000):
        bad("最大长度 %s 不像序列长度" % text)
    if family == "seed" and numlike and (num < 0 or num > 2 ** 32):
        bad("种子 %s 超出常见范围" % text)
    if family == "optimizer" and low in ("sgd", "adam", "adamw", "adafactor",
                                         "lamb", "rmsprop", "adagrad"):
        pass
    if family in ("num_heads", "hidden_size") and ledger_values:
        heads = ledger_values.get("num_heads")
        hidden = ledger_values.get("hidden_size")
        if family == "num_heads" and heads and hidden:
            try:
                if int(hidden) % int(heads) != 0:
                    bad("hidden_size %s 不能被 num_heads %s 整除" % (hidden, heads))
            except (TypeError, ValueError, ZeroDivisionError):
                pass
    return reasons


# ------------------------------------------------------------------- ledger ---

class ParamEntry(object):
    """The canonical entry for one family, plus every other appearance."""

    __slots__ = ("family", "param_id", "name", "value_text", "value_num", "unit",
                 "target", "source_kind", "material", "lineno", "snippet",
                 "hits", "conflicts", "implausible", "confidence", "variants")

    def __init__(self, param_id, family, hits):
        self.family = family
        self.param_id = param_id
        self.hits = hits
        self.conflicts = []
        self.implausible = []
        self.variants = []
        self.confidence = "high"
        winner = sorted(hits, key=lambda h: (h.precedence, h.lineno or 0))[0]
        self.name = winner.name
        self.value_text = winner.value_text
        self.value_num = winner.value_num
        self.source_kind = winner.source_kind
        self.material = winner.material
        self.lineno = winner.lineno
        self.snippet = winner.snippet
        spec = FAMILY_BY_KEY.get(family)
        self.unit = unit_of(family, self.value_text)
        self.target = spec["target"] if spec else "other"

    @property
    def label_zh(self):
        spec = FAMILY_BY_KEY.get(self.family)
        return spec["zh"] if spec else self.name

    @property
    def label_en(self):
        spec = FAMILY_BY_KEY.get(self.family)
        return spec["en"] if spec else self.name

    @property
    def locator(self):
        return self.material.locator(self.lineno) if self.material else ""

    @property
    def is_known(self):
        return self.family in FAMILY_BY_KEY

    def to_dict(self):
        return {
            "param_id": self.param_id, "family": self.family,
            "name": self.name, "label_zh": self.label_zh, "label_en": self.label_en,
            "value": self.value_text, "value_num": self.value_num,
            "unit": self.unit, "target": self.target,
            "source_kind": self.source_kind, "source": self.locator,
            "snippet": T.ellipsis(self.snippet, 300),
            "confidence": self.confidence,
            "implausible": self.implausible,
            "conflicts": self.conflicts,
            "variants": self.variants,
            "appearances": [h.to_dict() for h in self.hits],
        }


class ParamLedger(object):
    """All parameters of the case, deduplicated by family, with conflicts."""

    def __init__(self):
        self.entries = []
        self.unknown = []
        self.conflicts = []
        self.implausible = []
        self.notes = []

    def by_family(self, family):
        for entry in self.entries:
            if entry.family == family:
                return entry
        return None

    def value(self, family):
        entry = self.by_family(family)
        return entry.value_text if entry else None

    def known_families(self):
        return [e for e in self.entries if e.is_known]

    def to_dict(self):
        return {
            "entries": [e.to_dict() for e in self.entries],
            "unknown_config_keys": self.unknown,
            "conflicts": self.conflicts,
            "implausible": self.implausible,
            "notes": self.notes,
        }


def build_ledger(case, max_unknown=80):
    """Turn the raw hits into the ledger the chapter and the verifier share."""
    hits = extract_hits(case)
    groups = {}
    unknown = []
    for hit in hits:
        if hit.family not in FAMILY_BY_KEY:
            if hit.source_kind == "config":
                unknown.append(hit)
            continue
        groups.setdefault(hit.family, []).append(hit)

    ledger = ParamLedger()
    order = [spec["key"] for spec in FAMILY_SPECS]
    for family in sorted(groups, key=lambda f: (order.index(f) if f in order else 999, f)):
        family_hits = groups[family]
        entry = ParamEntry("P%02d" % (len(ledger.entries) + 1), family,
                           sorted(family_hits, key=lambda h: (h.precedence,
                                                              h.lineno or 0)))
        # variants inside one source kind (a sweep, or two runs)
        nums = {}
        for hit in family_hits:
            key = hit.comparable()
            nums.setdefault(key, []).append(hit)
        if len(nums) > 1:
            entry.variants = [
                {"value": key[1] if key[0] == "num" else key[1],
                 "sources": sorted({h.locator for h in group})}
                for key, group in nums.items()]
            if len(nums) > 2:
                entry.confidence = "low"
            elif len(nums) == 2:
                entry.confidence = "medium"
        # conflicts: the canonical value against every disagreeing appearance
        canonical = entry.hits[0]
        for hit in family_hits:
            if hit is canonical:
                continue
            if hit.comparable() == canonical.comparable():
                continue
            entry.conflicts.append({
                "winner": {"value": canonical.value_text,
                           "source": canonical.locator,
                           "kind": canonical.source_kind},
                "loser": {"value": hit.value_text, "source": hit.locator,
                          "kind": hit.source_kind},
                "why": _conflict_reason(canonical.source_kind, hit.source_kind),
            })
        for conflict in entry.conflicts:
            ledger.conflicts.append({
                "param_id": entry.param_id, "family": family,
                "label_zh": entry.label_zh, "label_en": entry.label_en,
                "winner_value": conflict["winner"]["value"],
                "winner_source": conflict["winner"]["source"],
                "loser_value": conflict["loser"]["value"],
                "loser_source": conflict["loser"]["source"],
                "why": conflict["why"],
            })
        values = {e.family: e.value_num for e in ledger.entries}
        values[family] = entry.value_num
        entry.implausible = check_value(family, entry.value_text, entry.value_num,
                                        values)
        if entry.implausible:
            ledger.implausible.append({
                "param_id": entry.param_id, "family": family,
                "value": entry.value_text, "source": entry.locator,
                "reasons": entry.implausible,
            })
        ledger.entries.append(entry)

    # unknown config keys are still useful to the chapter's table when few
    seen = set()
    for hit in unknown:
        if hit.name in seen or len(ledger.unknown) >= max_unknown:
            continue
        seen.add(hit.name)
        ledger.unknown.append({
            "name": hit.name, "value": hit.value_text, "path": hit.path,
            "source": hit.locator,
        })
    if not ledger.entries:
        ledger.notes.append("no recognised parameter appears in any material")
    return ledger


def _conflict_reason(winner_kind, loser_kind):
    pair = {winner_kind, loser_kind}
    if pair == {"log", "config"}:
        return "日志记录的运行值与配置文件不一致（以实际运行为准）"
    if pair == {"draft", "config"}:
        return "正文草稿的数值与配置文件不一致（以配置文件为准）"
    if pair == {"draft", "log"}:
        return "正文草稿的数值与运行日志不一致（以日志为准）"
    if pair == {"code", "config"}:
        return "代码默认值被配置覆盖（以配置为准）"
    return "两个来源给出不同数值（按 log > config > script > notes > draft > code > paper 取舍）"


# ------------------------------------------------------------------ helpers ---

def fmt_value(text, unit=""):
    """The value as written, with its unit only when the source did not carry it."""
    value = (text or "").strip()
    if unit and not re.search(r"[A-Za-z%\u4e00-\u9fff]", value):
        return "%s %s" % (value, unit)
    return value


UNIT_EN = {
    "样本/步": "samples/step", "维": "dim", "层": "layers", "个": "heads",
    "步": "steps", "卡": "GPUs", "epoch": "epoch", "token": "tokens",
    "GB": "GB", "MB": "MB", "%": "%",
}


def table_rows(ledger, language="zh", limit=None):
    """Rows for the parameter table: id, name, value, unit, target, source."""
    rows = []
    for entry in ledger.entries:
        unit = entry.unit
        if language != "zh":
            unit = UNIT_EN.get(unit, unit)
        rows.append({
            "id": entry.param_id,
            "name": entry.label_zh if language == "zh" else entry.label_en,
            "raw_name": entry.name,
            "value": entry.value_text,
            "unit": unit,
            "target": entry.target,
            "source": entry.locator,
            "confidence": entry.confidence,
        })
        if limit and len(rows) >= limit:
            break
    return rows

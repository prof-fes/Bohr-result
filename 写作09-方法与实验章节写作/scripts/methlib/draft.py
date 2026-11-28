"""Write the chapter: prose whose every number is a declared ledger entry.

The writer is deliberately not a template filler.  Each sentence is produced by a
builder that takes its value from the parameter/dataset/setup/result ledger and
*declares* the numbers it prints:

    w.say("method", "学习率 %s，批大小 %s。" % (lr, bs),
          evidence=[lr.locator, bs.locator],
          numbers=[(lr.value_text, lr.locator), (bs.value_text, bs.locator)])

Because the numbers are declared, ``verify`` can enforce the rule that makes the
chapter trustworthy from both directions: **every number printed is a number the
material contains, and every number in the ledger that the chapter claims is
actually printed.**  A later model rewrite that invents a value fails the check
on that sentence by id.

The prose is assembled from eight sections that map to the four questions the
task scores: steps (写得全), parameters/datasets/baselines (写得准), setup and
checklist (做得着), limitations and open questions (说得住).
"""

from __future__ import annotations

import re

from . import caseio
from . import textutil as T

def detect_method_name(case):
    """The name the material gives the proposed method: (name, locator)."""
    candidates = []
    for material in case.of_kind("draft", "notes"):
        for lineno, line, match in caseio.lines_with(
                material.text, r"(?:本文|我们)?(?:提出|设计|构建|开发|propose|present|"
                               r"introduce|develop)\s*(?:了)?\s*(?:一[个种套]|a|an|the)?\s*"
                               r"([A-Za-z][\w\-]{2,30}|[\u4e00-\u9fff]{2,12})", 0):
            candidates.append((match.group(1), material.locator(lineno)))
    for material in case.of_kind("config"):
        for key, value, lineno, fmt in caseio.parse_config(material):
            if re.search(r"(model|method|arch)\.?(name|type)$", key, re.I) and \
                    isinstance(value, str):
                if 2 <= len(value) <= 40:
                    candidates.append((value, material.locator(lineno)))
    return candidates[0] if candidates else ("", "")


SECTION_ORDER = [
    ("overview", "总体流程"),
    ("steps", "方法步骤"),
    ("params", "模型与训练参数"),
    ("environment", "硬件、软件与运行环境"),
    ("datasets", "数据集与划分"),
    ("baselines", "对照方法、指标与统计口径"),
    ("protocol", "训练与评测流程"),
    ("results", "主要结果"),
    ("checklist", "可复现性清单"),
    ("limitations", "限制与失效场景"),
    ("questions", "待作者确认的问题"),
]
SECTION_ORDER_EN = {
    "overview": "Overview",
    "steps": "Procedure",
    "params": "Model and training parameters",
    "environment": "Hardware, software and runtime",
    "datasets": "Datasets and splits",
    "baselines": "Baselines, metrics and statistics",
    "protocol": "Training and evaluation protocol",
    "results": "Main results",
    "checklist": "Reproducibility checklist",
    "limitations": "Limitations and failure scenarios",
    "questions": "Questions for the author",
}

#: phrasing that a limitations section must not fall back on
BOILERPLATE = (
    r"受限于?(?:时间|篇幅|条件|算力)",
    r"未来(?:的)?工作(?:将|会|可以)",
    r"有待(?:进一步)?(?:研究|探索|完善)",
    r"还存在(?:一些|一定的)?不足",
    r"(?:由于|鉴于)(?:时间|篇幅)(?:有限|关系)",
    r"limitations?\s+(?:exist|remain)",
    r"future\s+work\s+(?:will|should|could)",
    r"due\s+to\s+(?:time|space)\s+(?:constraints|limitations)",
    r"is\s+left\s+for\s+future",
)


class Claim(object):
    """One written sentence and what backs it."""

    __slots__ = ("claim_id", "section", "text", "evidence", "numbers",
                 "priority", "kind", "gap_refs", "bold")

    def __init__(self, claim_id, section, text, evidence, numbers, priority=1,
                 kind="composed", gap_refs=None, bold=""):
        self.claim_id = claim_id
        self.section = section
        self.text = text
        self.evidence = evidence or []
        self.numbers = numbers or []
        self.priority = priority
        self.kind = kind
        self.gap_refs = gap_refs or []
        self.bold = bold

    def to_dict(self):
        return {
            "claim_id": self.claim_id, "section": self.section,
            "text": self.text, "kind": self.kind, "bold": self.bold,
            "evidence": self.evidence,
            "numbers": [{"value": v, "source": s} for v, s in self.numbers],
            "gap_refs": self.gap_refs, "priority": self.priority,
        }


class Chapter(object):
    def __init__(self, language="zh", title=""):
        self.language = language
        self.title = title
        self.claims = []
        self.paragraphs = {}      # section -> [[Claim, ...], ...]
        self.tables = {}          # table_id -> {"caption", "header", "rows", "source"}
        self.lists = {}           # section -> [(bold, body)]
        self.notes = []           # section -> placeholder claims
        self._next = 0

    # -- writing -----------------------------------------------------------
    def say(self, section, text, evidence=None, numbers=None, priority=1,
            kind="composed", gap_refs=None):
        text = re.sub(r"[ \t]+", " ", (text or "").strip())
        if not text:
            return None
        self._next += 1
        claim = Claim("C%03d" % self._next, section, text, evidence, numbers,
                      priority, kind, gap_refs)
        self.claims.append(claim)
        self.paragraphs.setdefault(section, [[]])
        self.paragraphs[section][-1].append(claim)
        return claim

    def new_paragraph(self, section):
        if not self.paragraphs.get(section) or self.paragraphs[section][-1]:
            self.paragraphs.setdefault(section, []).append([])

    def table(self, table_id, caption, header, rows, source=""):
        self.tables[table_id] = {"caption": caption, "header": header,
                                 "rows": rows, "source": source}

    def bullet(self, section, bold, body, evidence=None, numbers=None,
               priority=2, gap_refs=None):
        claim = self.say(section, body, evidence=evidence, numbers=numbers,
                         priority=priority, kind="bullet", gap_refs=gap_refs)
        if claim is not None:
            claim.bold = bold
        return claim

    def bullets(self, section):
        return [c for c in self.claims if c.section == section and c.kind == "bullet"]

    def drop(self, claim):
        if claim in self.claims:
            self.claims.remove(claim)
        for paras in self.paragraphs.values():
            for para in paras:
                if claim in para:
                    para.remove(claim)

    # -- sizing ------------------------------------------------------------
    def word_count(self):
        return sum(caseio.count_words(c.text) for c in self.claims
                   if c.kind != "code")

    def char_count(self):
        """Prose characters only: tables and code blocks are supplementary."""
        total = 0
        for claim in self.claims:
            if claim.kind == "code":
                continue
            total += len(re.sub(r"\s+", "", claim.text))
        return total

    def trim_to(self, limit):
        """Drop low-priority sentences until the prose fits ``limit`` words."""
        dropped = []
        if not limit:
            return dropped
        for priority in (3, 2, 1):
            for claim in list(self.claims):
                if self.word_count() <= limit:
                    return dropped
                if claim.priority < priority:
                    continue
                if priority == 1 and claim.section in ("questions", "limitations"):
                    continue            # honesty sections survive the budget
                self.drop(claim)
                dropped.append(claim)
        return dropped

    def by_section(self, section):
        out = []
        for para in self.paragraphs.get(section, []):
            out.extend(para)
        return out

    def to_claims(self):
        return {
            "language": self.language,
            "title": self.title,
            "word_count": self.word_count(),
            "claims": [c.to_dict() for c in self.claims],
            "tables": {k: {"caption": v["caption"], "rows": len(v["rows"])}
                       for k, v in self.tables.items()},
        }


# --------------------------------------------------------------- utilities ---

def _zh(language):
    return language == "zh"


def _join(values, language="zh", empty="材料未说明"):
    values = [v for v in values if v]
    if not values:
        return empty
    if len(values) == 1:
        return values[0]
    if _zh(language):
        return "、".join(values[:-1]) + " 和 " + values[-1]
    if len(values) == 2:
        return values[0] + " and " + values[1]
    return ", ".join(values[:-1]) + ", and " + values[-1]


def _num_tokens(text):
    """Numbers as they appear in prose (kept in step with verify)."""
    return re.findall(r"(?<![\w.\-])[+-]?(?:\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)(?![\w])",
                      text or "")


SECTION_NUM_RE = re.compile(
    r"(?:表|图|附录|第|Table|Figure|Section|§|Tab\.)\s*[\dA-Za-z]+(?:[.\-–]\d+)*"
    r"|\b\d+(?:\.\d+)+\b")


def structural_numbers(text):
    """Numbers that are references to this chapter's own structure."""
    return SECTION_NUM_RE.findall(text or "")


def parse_task_brief(task_text):
    """What the instruction asks for: language, length budget, required parts."""
    brief = {"language": "", "limit": None, "limit_unit": "", "required": [],
             "target": "", "style": "", "notes": []}
    text = task_text or ""
    if not text.strip():
        return brief
    if T.cjk_ratio(text) > 0.08:
        brief["language"] = "zh"
    elif re.search(r"[A-Za-z]{20,}", text):
        brief["language"] = "en"
    m = re.search(r"(?:不超过|不多于|控制在|限制在|上限(?:为)?|no\s+more\s+than|"
                  r"at\s+most|within|under|≤|<=)\s*(\d{2,5})\s*"
                  r"(字|字符|词|words?|tokens?)", text, re.I)
    if m:
        brief["limit"] = int(m.group(1))
        unit = m.group(2).lower()
        brief["limit_unit"] = "char" if unit in ("字", "字符") else "word"
    m = re.search(r"(?:字数|word\s*count|length)\s*[:：]?\s*(\d{2,5})", text, re.I)
    if m and not brief["limit"]:
        brief["limit"] = int(m.group(1))
        brief["limit_unit"] = "char" if _zh(brief["language"]) else "word"
    for key, words in (
            ("steps", ("步骤", "流程", "procedure", "method steps", "pipeline")),
            ("params", ("参数", "超参", "parameter", "hyperparam")),
            ("datasets", ("数据集", "数据", "划分", "dataset", "split")),
            ("baselines", ("基线", "对照", "对比", "baseline", "comparison")),
            ("reproducibility", ("复现", "可复现", "复现性", "reproducib", "seed",
                                 "种子", "命令", "command")),
            ("limitations", ("限制", "局限", "失效", "limitation", "failure")),
            ("tables", ("表格", "参数表", "table")),
            ("citations", ("引用", "文献", "citation", "reference")),
    ):
        if any(word.lower() in text.lower() for word in words):
            brief["required"].append(key)
    m = re.search(r"(?:写成|改写为|面向|target(?:ing)?|for)\s*([^\n，。;；]{3,40})", text)
    if m:
        brief["target"] = m.group(1).strip()
    for style in ("GB/T 7714", "IEEE", "APA", "ACM", "Nature", "学位论文", "期刊",
                  "会议", "arXiv", "LaTeX", "Markdown", "Word", "docx"):
        if style.lower() in text.lower():
            brief["style"] = style
            break
    return brief


# ------------------------------------------------------------------ writer ---

class Writer(object):
    def __init__(self, case, ledger, datasets, setup, results, steps, gaps,
                 query=None, language=None, method_name=""):
        self.case = case
        self.ledger = ledger
        self.datasets = datasets
        self.setup = setup
        self.results = results
        self.steps = steps
        self.gaps = gaps
        self.query = query or {}
        self.language = language or case.primary_language
        self.method_name = method_name or ""
        if not self.method_name:
            self.method_name, self.method_source = detect_method_name(case)
        else:
            self.method_source = ""
        self.chapter = Chapter(self.language, self._title())
        self.reused = []

    # -- names -------------------------------------------------------------
    def _method_name(self):
        return detect_method_name(self.case)

    def _title(self):
        if _zh(self.language):
            return "方法与实验" if not self.method_name else \
                "方法与实验：%s" % self.method_name
        return "Method and Experiments" if not self.method_name else \
            "Method and Experiments: %s" % self.method_name

    # -- ledger helpers ----------------------------------------------------
    def param(self, family):
        return self.ledger.by_family(family)

    def pvalue(self, family):
        entry = self.param(family)
        return entry.value_text if entry else ""

    def ploc(self, family):
        entry = self.param(family)
        return entry.locator if entry else ""

    def _name(self, entry):
        return entry.label_zh if _zh(self.language) else entry.label_en

    def gap_ids(self, *kinds):
        return [g["gap_id"] for g in self.gaps.items if g["kind"] in kinds]

    def gap_say(self, section, text, gap_refs=None, priority=1):
        """A sentence about *missing* material: its support is the gap, not a line."""
        return self.chapter.say(section, text, evidence=[], numbers=[],
                                priority=priority, kind="gap_statement",
                                gap_refs=gap_refs or [])

    # -- build -------------------------------------------------------------
    def build(self):
        self.reuse_draft()
        self.write_overview()
        self.write_steps()
        self.write_params()
        self.write_environment()
        self.write_datasets()
        self.write_baselines()
        self.write_protocol()
        self.write_results()
        self.write_checklist()
        self.write_limitations()
        self.write_questions()
        limit = self.query.get("limit")
        dropped = []
        if limit:
            if self.query.get("limit_unit") == "char":
                dropped = self._trim_chars(limit)
            else:
                dropped = self.chapter.trim_to(limit)
            if dropped:
                self.chapter.notes.append({
                    "kind": "length_trim",
                    "dropped": [c.claim_id for c in dropped],
                    "limit": limit,
                })
        self.chapter.dropped = dropped
        return self.chapter

    # -- reuse the author's own draft -------------------------------------
    def _draft_conflict_index(self):
        """(family, loser value, aliases) for every draft value the ledger rejects."""
        index = []
        from . import params as params_mod
        for entry in self.ledger.entries:
            for conflict in entry.conflicts:
                if conflict["loser"]["kind"] not in ("draft", "notes"):
                    continue
                spec = params_mod.FAMILY_BY_KEY.get(entry.family) or {}
                aliases = list(spec.get("aliases") or []) + [entry.family]
                index.append((entry.family, conflict["loser"]["value"], aliases,
                              conflict["winner"]["value"]))
        return index

    def reuse_draft(self):
        """Carry over draft sentences unless the draft states a rejected value.

        A sentence is kept when nothing in it contradicts the ledger: a number the
        draft attaches to a parameter family whose ledger value differs is exactly
        the failure this skill exists to catch ("trained for 50 epochs" against a
        config of 12), so that sentence is reported instead of reused.
        """
        index = self._draft_conflict_index()
        for material in self.case.of_kind("draft", "notes"):
            for para in self._draft_paragraphs(material):
                spans = T.split_sentences(para["text"])
                if not spans:
                    continue
                for start, end in spans:
                    sentence = para["text"][start:end].strip()
                    if len(sentence) < 30:
                        continue
                    nums = _num_tokens(sentence)
                    rejected = []
                    for family, loser, aliases, winner in index:
                        if not any(alias.lower() in sentence.lower() for alias in aliases):
                            continue
                        if any(str(loser) == token for token in nums):
                            rejected.append({"family": family, "draft_value": loser,
                                             "ledger_value": winner})
                    section = self._section_of(sentence, para.get("heading", ""))
                    lineno = material.line_of(para["offset"] + start)
                    if rejected:
                        self.reused.append({
                            "text": T.ellipsis(sentence, 300),
                            "source": material.locator(lineno),
                            "section_guess": section,
                            "conflicts": rejected,
                            "unsupported_numbers": [r["draft_value"] for r in rejected],
                        })
                        continue
                    numbers = [(n, material.locator(lineno)) for n in nums]
                    self.chapter.say(section, sentence,
                                     evidence=[material.locator(lineno)],
                                     numbers=numbers, priority=3, kind="reused")

    def _draft_paragraphs(self, material):
        out = []
        heading = ""
        offset = 0
        for raw in material.text.split("\n\n"):
            text = raw.strip()
            start = material.text.find(text, offset) if text else -1
            if start >= 0:
                offset = start + len(text)
            else:
                start = offset
            if not text:
                continue
            first = text.split("\n")[0].strip()
            if re.match(r"^#{1,6}\s", first) or (len(first) < 40 and
                                                re.match(r"^(\d+(\.\d+)*|第[一二三四五六七八九十]+[章节])", first)):
                heading = first.lstrip("#").strip()
                rest = "\n".join(text.split("\n")[1:]).strip()
                if rest:
                    out.append({"text": rest, "heading": heading,
                                "lineno": material.line_of(start), "offset": start})
                continue
            out.append({"text": text, "heading": heading,
                        "lineno": material.line_of(start), "offset": start})
        return out

    def _section_of(self, sentence, heading):
        blob = (heading + " " + sentence).lower()
        if re.search(r"(限制|局限|不足|失效|limitation|failure|threat)", blob):
            return "limitations"
        if re.search(r"(指标|准确率|精度|结果|报告|accuracy|f1|bleu|rouge|result|metric|"
                     r"score|outperform)", blob):
            return "results"
        if re.search(r"(对照|基线|baseline|compared (?:with|to))", blob):
            return "baselines"
        if re.search(r"(实验设置|环境|硬件|超参|配置|setup|environment|hardware|"
                     r"hyperparameter)", blob):
            return "params"
        if re.search(r"(数据集|数据划分|划分|dataset|split|corpus)", blob):
            return "datasets"
        if re.search(r"(流程|步骤|首先|然后|procedure|pipeline|step)", blob):
            return "steps"
        return "overview"

    # -- overview ----------------------------------------------------------
    def write_overview(self):
        sec = "overview"
        ds = self.datasets.primary() if self.datasets else None
        model_bits = []
        for family in ("num_layers", "hidden_size", "num_heads"):
            entry = self.param(family)
            if entry:
                model_bits.append((entry, entry.value_text))
        numbers = []
        evidence = []

        if self.method_name:
            if _zh(self.language):
                text = "本章方法记作 %s。" % self.method_name
            else:
                text = "The method introduced in this chapter is referred to as %s." % self.method_name
            self.chapter.say(sec, text, evidence=[self.method_source],
                             priority=2)

        sentences = []
        if _zh(self.language):
            head = "本方法在"
            if ds is not None and ds.name:
                head += " %s " % ds.name
                evidence.append(ds.name_source)
            head += "数据上完成训练与评测"
            if model_bits:
                head += "，模型配置为" + "、".join(
                    "%s %s" % (self._name(e), v) for e, v in model_bits)
                evidence.extend([e.locator for e, _ in model_bits])
                numbers.extend([(v, e.locator) for e, v in model_bits])
            head += "。"
            sentences.append((head, list(numbers), list(evidence), 1))
        else:
            head = "The method is trained and evaluated on "
            head += ("%s" % ds.name) if (ds is not None and ds.name) else "the data described below"
            if model_bits:
                head += ", with a model configured as " + ", ".join(
                    "%s %s" % (self._name(e), v) for e, v in model_bits)
                evidence.extend([e.locator for e, _ in model_bits])
                numbers.extend([(v, e.locator) for e, v in model_bits])
            head += "."
            sentences.append((head, list(numbers), list(evidence), 1))

        if self.steps.steps:
            titles = [s.title for s in self.steps.steps]
            step_numbers = [(str(len(titles)),
                             "章节结构" if _zh(self.language) else "section structure")]
            if _zh(self.language):
                text = "整体流程分为 %d 个步骤（表 4-1）：%s。" % (
                    len(titles), "、".join(titles))
            else:
                text = "The pipeline has %d steps (Table 4-1): %s." % (
                    len(titles), ", ".join(titles))
            if self.steps.source_kind == "inferred":
                text += ("（步骤序列由参数与结果推断，见第 8 节）" if _zh(self.language)
                         else " (the sequence is inferred from parameters and results)")
            sentences.append((text, step_numbers, [], 2))

        for text, sentence_numbers, sentence_evidence, priority in sentences:
            self.chapter.say(sec, text, evidence=sentence_evidence,
                             numbers=sentence_numbers, priority=priority)

    # -- steps -------------------------------------------------------------
    def write_steps(self):
        sec = "steps"
        if not self.steps.steps:
            self.gap_say(sec, "材料中没有可以复原的方法步骤，本节暂缺。"
                         if _zh(self.language) else
                         "No procedure can be reconstructed from the material.",
                         self.gap_ids("steps_inferred", "no_steps"))
            return
        header = (["步骤", "标题", "输入", "操作", "输出", "判据", "来源"]
                  if _zh(self.language) else
                  ["Step", "Title", "Input", "Operation", "Output", "Judgement", "Source"])
        rows = []
        from . import steps as steps_mod
        empty_input = "（未说明）" if _zh(self.language) else "not stated"
        for row in steps_mod.table_rows(self.steps, self.language):
            rows.append([row["id"], row["title"], row["input"] or empty_input,
                         row["operation"], row["output"] or empty_input,
                         row["judgement"] or empty_input, row["source"]])
        caption = "表 4-1  方法步骤：输入、操作、输出与判断条件" if _zh(self.language) \
            else "Table 4-1  Procedure: input, operation, output, judgement"
        self.chapter.table("T4-1", caption, header, rows, "")
        for step in self.steps.steps:
            gap_ids = [g["gap_id"] for g in self.gaps.items
                       if g["kind"] == "step_field_missing" and g["subject"] == step.step_id]
            self.chapter.new_paragraph(sec)
            if _zh(self.language):
                bits = []
                op = T.ellipsis(step.operation, 120)
                if step.inputs and step.inputs[:16] not in op and "输入" not in op:
                    bits.append("输入 %s" % step.inputs)
                if op:
                    bits.append(op)
                if step.outputs and step.outputs[:16] not in op and "输出" not in op:
                    bits.append("输出 %s" % step.outputs)
                text = "%s（%s）：%s。" % (step.title, step.step_id, "；".join(bits))
                if step.judgement:
                    text += "判据为 %s。" % step.judgement
            else:
                bits = []
                op = T.ellipsis(step.operation, 120)
                if step.inputs and step.inputs[:16] not in op and "takes" not in op:
                    bits.append("takes %s" % step.inputs)
                if op:
                    bits.append(op)
                if step.outputs and step.outputs[:16] not in op and "produces" not in op:
                    bits.append("produces %s" % step.outputs)
                text = "%s (%s): %s." % (step.title, step.step_id, "; ".join(bits))
                if step.judgement:
                    text += " Stop condition: %s." % step.judgement
            if gap_ids:
                text = text.rstrip("。.") + ("（缺口 %s）" % "、".join(gap_ids) if
                                             _zh(self.language) else
                                             " (gap %s)") + "。"
            numbers = [(n, step.source) for n in _num_tokens(text)
                       if n in _num_tokens(step.operation) or n in _num_tokens(step.judgement)
                       or n in _num_tokens(step.inputs) or n in _num_tokens(step.outputs)]
            self.chapter.say(sec, text, evidence=[step.source], numbers=numbers,
                             priority=2, gap_refs=gap_ids)

    # -- parameters --------------------------------------------------------
    def write_params(self):
        sec = "params"
        entries = [e for e in self.ledger.entries if e.is_known]
        if not entries:
            self.gap_say(sec, "材料没有给出可核对的训练参数。"
                         if _zh(self.language) else
                         "The material contains no checkable training parameter.",
                         self.gap_ids("param_missing"))
            return
        header = (["编号", "参数", "取值", "单位", "作用对象", "来源"]
                  if _zh(self.language) else
                  ["ID", "Parameter", "Value", "Unit", "Target", "Source"])
        rows = []
        from . import params as params_mod
        for row in params_mod.table_rows(self.ledger, self.language):
            rows.append([row["id"], row["name"], row["value"], row["unit"],
                         row["target"], row["source"]])
        self.chapter.table("T4-2", "表 4-2  关键参数表（取值与来源）" if _zh(self.language)
                           else "Table 4-2  Key parameters and their sources",
                           header, rows, "")

        numbers = []
        evidence = []
        parts = []
        for family in ("optimizer", "learning_rate", "batch_size", "epochs",
                       "max_length"):
            entry = self.param(family)
            if entry is None:
                continue
            label_txt = entry.label_zh if _zh(self.language) else entry.label_en
            if _zh(self.language):
                parts.append("%s为 %s" % (label_txt, entry.value_text))
            else:
                parts.append("%s %s" % (label_txt, entry.value_text))
            numbers.append((entry.value_text, entry.locator))
            evidence.append(entry.locator)
        if parts:
            if _zh(self.language):
                text = "训练与模型设置方面，" + "，".join(parts) + "（表 4-2）。"
            else:
                text = "For training, " + ", ".join(parts) + " (Table 4-2)."
            self.chapter.say(sec, text, evidence=evidence, numbers=numbers, priority=1)

        for conflict in self.ledger.conflicts:
            q = next((g["gap_id"] for g in self.gaps.items
                      if g["kind"] == "param_conflict"
                      and conflict["family"] in T.norm_key(g["what"])), "")
            if _zh(self.language):
                text = ("%s 在不同来源中不一致：%s 记录为 %s，而 %s 记录为 %s；"
                        "本稿按 log > config > script > notes > draft > code 的顺序采用 %s，"
                        "并请作者确认（%s）。" % (
                            conflict["label_zh"], conflict["winner_source"],
                            conflict["winner_value"], conflict["loser_source"],
                            conflict["loser_value"], conflict["winner_value"],
                            q or "见第 8 节"))
            else:
                text = ("%s differs between sources: %s records %s while %s records %s; "
                        "this draft follows log > config > script > notes > draft > code "
                        "and uses %s, pending author confirmation (%s)." % (
                            conflict["label_en"][:1].upper() + conflict["label_en"][1:],
                            conflict["winner_source"], conflict["winner_value"],
                            conflict["loser_source"], conflict["loser_value"],
                            conflict["winner_value"], q or "see Section 8"))
            self.chapter.say(sec, text,
                             evidence=[conflict["winner_source"], conflict["loser_source"]],
                             numbers=[(conflict["winner_value"], conflict["winner_source"]),
                                      (conflict["loser_value"], conflict["loser_source"])],
                             priority=1, gap_refs=[q] if q else [])

        for item in self.ledger.implausible:
            if _zh(self.language):
                text = "%s 的取值 %s 与常见范围不符（%s），已列入待确认项。" % (
                    item["family"], item["value"], "；".join(item["reasons"]))
            else:
                text = "The value %s for %s is outside its plausible range (%s) and is listed as open." % (
                    item["value"], item["family"], "; ".join(item["reasons"]))
            self.chapter.say(sec, text, evidence=[item.get("source", "")],
                             numbers=[(item["value"], item.get("source", ""))],
                             priority=2)

    # -- environment -------------------------------------------------------
    def write_environment(self):
        sec = "environment"
        setup = self.setup
        bits_zh = []
        bits_en = []
        numbers = []
        evidence = []
        if setup.gpus:
            gpu = setup.gpus[0]
            count_zh = ("%d 张 " % gpu["count"]) if gpu["count"] > 1 else "单张 "
            count_en = ("%d × " % gpu["count"]) if gpu["count"] > 1 else ""
            label = gpu["model"]
            if gpu["memory"]:
                label += "（%s）" % gpu["memory"]
                for token in _num_tokens(gpu["memory"]):
                    numbers.append((token, gpu["source"]))
            bits_zh.append(count_zh + label)
            bits_en.append(count_en + gpu["model"] +
                           ((" (%s)" % gpu["memory"]) if gpu["memory"] else ""))
            numbers.append((str(gpu["count"]), gpu["source"]))
            evidence.append(gpu["source"])
        env_extra_zh = []
        env_extra_en = []
        if setup.os:
            env_extra_zh.append(setup.os)
            env_extra_en.append(setup.os)
        if setup.python:
            env_extra_zh.append("Python %s" % setup.python)
            env_extra_en.append("Python %s" % setup.python)
            numbers.append((setup.python, "环境记录"))
        if setup.cuda:
            env_extra_zh.append("CUDA %s" % setup.cuda)
            env_extra_en.append("CUDA %s" % setup.cuda)
            numbers.append((setup.cuda, "环境记录"))
        if setup.ram:
            env_extra_zh.append("内存 %s" % setup.ram)
            env_extra_en.append("memory %s" % setup.ram)
            numbers.append((re.sub(r"\D", "", setup.ram), "环境记录"))
        if _zh(self.language):
            if bits_zh:
                text = "实验在%s上完成" % "".join(bits_zh)
                if env_extra_zh:
                    text += "，运行环境为 %s" % "、".join(env_extra_zh)
                text += "。"
            elif env_extra_zh:
                text = "运行环境为 %s。" % "、".join(env_extra_zh)
            else:
                text = ""
        else:
            if bits_en:
                text = "Experiments were run on %s" % ", ".join(bits_en)
                if env_extra_en:
                    text += ", with %s" % ", ".join(env_extra_en)
                text += "."
            elif env_extra_en:
                text = "The runtime environment is %s." % ", ".join(env_extra_en)
            else:
                text = ""
        if text:
            self.chapter.say(sec, text, evidence=evidence, numbers=numbers, priority=1)

        if setup.dependencies:
            pins = ["%s %s" % (d["name"], d["version"]) for d in setup.dependencies[:8]]
            if _zh(self.language):
                text = "主要依赖版本为 %s；版本差异会改变默认行为，复现时需对齐。" % "、".join(pins)
            else:
                text = "The main dependency versions are %s; reproductions should pin them." % ", ".join(pins)
            numbers = [(d["version"], d["source"]) for d in setup.dependencies[:8]]
            self.chapter.say(sec, text,
                             evidence=[d["source"] for d in setup.dependencies[:8]],
                             numbers=numbers, priority=1)

        budget = setup.budget or {}
        if budget:
            bits = []
            if budget.get("epochs"):
                bits.append(("%s 个 epoch" if _zh(self.language) else "%s epochs")
                            % budget["epochs"])
            if budget.get("steps"):
                bits.append(("%s 步训练" if _zh(self.language) else "%s steps")
                            % budget["steps"])
            if budget.get("batch_size"):
                bits.append(("批大小 %s" if _zh(self.language) else "batch size %s")
                            % budget["batch_size"])
            if budget.get("wall_clock"):
                bits.append(("实际耗时 %s" if _zh(self.language) else "wall clock %s")
                            % budget["wall_clock"])
            if bits:
                if _zh(self.language):
                    text = "训练预算为 %s。" % "，".join(bits)
                else:
                    text = "The training budget was %s." % ", ".join(bits)
                numbers = [(token, "预算记录")
                           for value in budget.values() if value
                           for token in _num_tokens(str(value))]
                self.chapter.say(sec, text, numbers=numbers, priority=2)

    # -- datasets ----------------------------------------------------------
    def write_datasets(self):
        sec = "datasets"
        if not self.datasets.records:
            self.gap_say(sec, "材料没有说明所用数据集与划分。"
                         if _zh(self.language) else
                         "The material does not state the dataset or its splits.",
                         self.gap_ids("dataset_split_unknown", "dataset_dataset_version_missing"))
            return
        from . import datasets as ds_mod
        not_recorded = "（未记录）" if _zh(self.language) else "not recorded"
        not_stated = "（未说明）" if _zh(self.language) else "not stated"
        header = (["数据集", "版本", "规模", "划分", "划分方式", "预处理", "来源"]
                  if _zh(self.language) else
                  ["Dataset", "Version", "Size", "Split", "Split rule", "Preprocessing",
                   "Source"])
        rows = []
        for row in ds_mod.table_rows(self.datasets, self.language):
            rows.append([row["name"], row["version"] or not_recorded, row["size"],
                         row["split"], row["split_method"] or not_stated,
                         row["preprocessing"] or not_stated, row["source"]])
        self.chapter.table("T5-1", "表 5-1  数据集与划分" if _zh(self.language)
                           else "Table 5-1  Datasets and splits", header, rows, "")

        for record in self.datasets.records:
            numbers = []
            evidence = [record.name_source] if record.name_source else []
            if record.total:
                numbers.append(("{:,}".format(int(record.total)), record.name_source))
            for key, count in record.counts.items():
                numbers.append(("{:,}".format(int(count)), record.name_source))
            if _zh(self.language):
                text = "数据集为 %s" % (record.name or "（未命名）")
                if record.version:
                    text += "（版本 %s）" % record.version
                    numbers.append((record.version, record.name_source))
                if record.total:
                    text += "，共 %s 条样本" % "{:,}".format(int(record.total))
                if record.split_text:
                    text += "，划分情况为 %s" % record.split_text
                if record.split_method:
                    text += "，划分方式为「%s」" % T.ellipsis(record.split_method, 100)
                if record.preprocessing:
                    text += "，预处理包含 %s" % "、".join(record.preprocessing[:5])
                text += "（表 5-1）。"
            else:
                text = "The dataset is %s" % (record.name or "(unnamed)")
                if record.version:
                    text += " (version %s)" % record.version
                    numbers.append((record.version, record.name_source))
                if record.total:
                    text += " with %s samples" % "{:,}".format(int(record.total))
                if record.split_text:
                    text += ", split as %s" % record.split_text
                if record.split_method:
                    text += ", split by \"%s\"" % T.ellipsis(record.split_method, 100)
                if record.preprocessing:
                    text += ", preprocessed with %s" % ", ".join(record.preprocessing[:5])
                text += " (Table 5-1)."
            self.chapter.say(sec, text, evidence=evidence, numbers=numbers, priority=1)

            for issue in record.issues:
                if issue.get("severity") != "blocking":
                    continue
                gap = next((g["gap_id"] for g in self.gaps.items
                            if g["kind"].startswith("dataset_")
                            and issue.get("detail", "")[:20] in g["what"]), "")
                if _zh(self.language):
                    text = "数据集记录存在缺口：%s（%s）。" % (
                        issue.get("detail", ""), gap or "见第 8 节")
                else:
                    text = "The dataset record has a gap: %s (%s)." % (
                        issue.get("detail", ""), gap or "see Section 8")
                self.chapter.say(sec, text, evidence=[issue.get("source", "")],
                                 numbers=[(n, issue.get("source", ""))
                                          for n in _num_tokens(issue.get("detail", ""))],
                                 priority=1, gap_refs=[gap] if gap else [])

    # -- baselines ---------------------------------------------------------
    def write_baselines(self):
        sec = "baselines"
        table = self.results
        if not table.rows:
            self.gap_say(sec, "材料中没有结果表，本节只保留指标口径。" if _zh(self.language)
                         else "No result table exists in the material.",
                         self.gap_ids("no_results", "no_baseline"), priority=2)
        from . import results as res_mod
        if table.rows:
            header = (["编号", "方法", "数据集", "指标", "取值", "重复", "来源", "可比性"]
                      if _zh(self.language) else
                      ["ID", "Method", "Dataset", "Metric", "Value", "n", "Source",
                       "Comparability"])
            rows = []
            for row in res_mod.table_rows(table, self.language):
                if row["is_ours"]:
                    verdict = "本文方法" if _zh(self.language) else "ours"
                elif row["scope"] == "matched" and row["budget"] == "evidenced":
                    verdict = "同数据/同预算" if _zh(self.language) else "matched"
                elif row["scope"] == "matched":
                    verdict = "同数据/预算未证" if _zh(self.language) else "budget unknown"
                elif row["scope"] == "different_dataset":
                    verdict = "不同数据" if _zh(self.language) else "different data"
                else:
                    verdict = "不可比" if _zh(self.language) else "not comparable"
                rows.append([row["id"], row["method"], row["dataset"], row["metric"],
                             row["value"], row["n"], row["source"], verdict])
            self.chapter.table("T5-2",
                               "表 5-2  结果与对照的可比性" if _zh(self.language)
                               else "Table 5-2  Results and comparability",
                               header, rows, "")

        if table.rows and not table.baselines:
            self.gap_say(
                sec,
                "材料的结果表中只有本文方法，没有对照方法；缺少对照时本节的数值无法形成"
                "可比结论，只作为记录保留。" if _zh(self.language) else
                "The result table contains only our method and no baseline, so the numbers "
                "cannot support a comparative conclusion and are reported as a record only.",
                self.gap_ids("no_baseline"), priority=1)

        if table.baselines:
            names = []
            for row in table.baselines:
                if row.method and row.method not in names:
                    names.append(row.method)
            if _zh(self.language):
                text = "对照方法包括 %s。" % "、".join(names[:8])
            else:
                text = "Baselines are %s." % ", ".join(names[:8])
            self.chapter.say(sec, text, evidence=[r.source for r in table.baselines[:8]],
                             numbers=[], priority=1)
            matched = [r for r in table.baselines if r.scope_match == "matched"
                       and r.budget_match == "evidenced"]
            unmatched = [r for r in table.baselines if r not in matched]
            if matched:
                if _zh(self.language):
                    text = "其中 %s 在同一数据集、同一评价指标与可核对的同预算下取得，可以直接比较。" % \
                        _join([r.method for r in matched][:6], "zh")
                else:
                    text = "%s are comparable: same dataset, same metric, evidenced same budget." % \
                        _join([r.method for r in matched][:6], "en")
                self.chapter.say(sec, text, evidence=[r.source for r in matched],
                                 numbers=[], priority=1)
            if unmatched:
                reasons = []
                for row in unmatched[:6]:
                    if row.scope_match == "different_dataset":
                        reasons.append(row.method)
                if _zh(self.language):
                    text = ("其余对照（%s）缺少数值可比所需的条件：没有材料证明其与我们使用"
                            "同一数据划分与同一训练预算，因此本章不写「在同一预算下」这类结论，"
                            "只把它们作为文献参考值列出（表 5-2）。" % "、".join(reasons or
                                                                  [r.method for r in unmatched[:6]]))
                else:
                    text = ("The remaining baselines (%s) lack the evidence for a "
                            "controlled comparison -- no material shows they used the same "
                            "split and budget -- so this chapter does not claim a "
                            "same-budget comparison (Table 5-2)." % ", ".join(reasons or
                                                                              [r.method for r in unmatched[:6]]))
                gap_ids = [g["gap_id"] for g in self.gaps.items
                           if g["kind"].startswith("baseline_")]
                self.chapter.say(sec, text, evidence=[], numbers=[], priority=1,
                                 gap_refs=gap_ids[:4])

    # -- protocol ----------------------------------------------------------
    def write_protocol(self):
        sec = "protocol"
        setup = self.setup
        numbers = []
        evidence = []
        if setup.seeds:
            seeds = ", ".join(str(s) for s in setup.seeds[:6])
            if _zh(self.language):
                text = "随机种子固定为 %s；数据划分、参数初始化与批采样均按该种子生成。" % seeds
            else:
                text = "Random seeds are fixed to %s for splitting, initialisation and batching." % seeds
            numbers = [(str(s), (self.param("seed").locator if self.param("seed") else
                                 "种子记录")) for s in setup.seeds[:6]]
            item = setup.get_item("seed")
            evidence = (item or {}).get("sources") or []
            self.chapter.say(sec, text, evidence=evidence, numbers=numbers, priority=1)
        else:
            self.gap_say(sec, "材料没有记录随机种子，无法断言结果可复现。" if _zh(self.language)
                         else "No seed is recorded, so reproducibility cannot be claimed.",
                         self.gap_ids("reproducibility_missing", "param_missing"))

        if setup.repeats:
            if _zh(self.language):
                text = "每个设置重复 %d 次，报告均值与标准差。" % setup.repeats
            else:
                text = "Each setting is repeated %d times; mean and standard deviation are reported." % setup.repeats
            self.chapter.say(sec, text, evidence=setup.repeat_sources[:3],
                             numbers=[(str(setup.repeats), (setup.repeat_sources or [""])[0])],
                             priority=1)
        else:
            self.gap_say(sec, "材料没有说明重复次数，单次结果不能区分方法差异与随机波动。"
                         if _zh(self.language) else
                         "The number of repetitions is not stated.",
                         self.gap_ids("reproducibility_missing"))

        if setup.commands:
            cmds = setup.commands[:3]
            if _zh(self.language):
                text = "训练命令可直接照抄（逐字取自材料）："
            else:
                text = "The training command is reproduced verbatim from the material:"
            claim = self.chapter.say(sec, text, evidence=[c["source"] for c in cmds],
                                     numbers=[], priority=1)
            if claim is not None:
                claim.kind = "lead_in"
            for command in cmds:
                self.chapter.say(sec, "    " + command["command"],
                                 evidence=[command["source"]], numbers=[],
                                 priority=1, kind="code")

        if self.results.own:
            names = [r.metric for r in self.results.own if r.metric]
            if names:
                evidence = [r.source for r in self.results.own[:3]]
                if self.setup.metrics:
                    evidence.append(self.setup.metrics[0]["source"])
                if _zh(self.language):
                    text = "评测在测试集上执行，指标为 %s；指标实现与命令见第 6 节。" % \
                        _join(sorted(set(names))[:5], "zh")
                else:
                    text = "Evaluation runs on the test split with %s (see Section 6)." % \
                        _join(sorted(set(names))[:5], "en")
                self.chapter.say(sec, text, evidence=evidence, numbers=[], priority=2)

    # -- results -----------------------------------------------------------
    def write_results(self):
        sec = "results"
        own = self.results.own
        if not own:
            return
        numbers = []
        evidence = []
        for row in own[:3]:
            value = row.value_text
            text_bits = "%s = %s" % (row.metric or "metric", value)
            numbers.append((value, row.source))
            evidence.append(row.source)
            if row.std:
                text_bits += " ± %s" % row.std
                numbers.append((row.std, row.source))
            if row.n:
                text_bits += "（n = %d）" % row.n
                numbers.append((str(row.n), row.source))
            if _zh(self.language):
                sentence = "%s 在测试集上的 %s。" % (
                    self.method_name or "本文方法", text_bits)
            else:
                sentence = "On the test split, %s reports %s." % (
                    self.method_name or "our method", text_bits)
            self.chapter.say(sec, sentence, evidence=evidence, numbers=numbers,
                             priority=2)
            numbers = []
            evidence = []
        missing_std = [r for r in own if not r.std]
        if missing_std:
            if _zh(self.language):
                text = "上述结果没有报告标准差，因此数值差异不能直接解释为方法优劣。"
            else:
                text = "No standard deviation is reported, so differences cannot be read as method quality."
            self.chapter.say(sec, text, evidence=[], numbers=[], priority=2)

    # -- checklist ---------------------------------------------------------
    def write_checklist(self):
        sec = "checklist"
        rows_data = self.setup.checklist(self.language)
        present = [r for r in rows_data if r["status"] == "present"]
        missing = [r for r in rows_data if r["status"] != "present"]
        header = (["项目", "状态", "取值/说明", "来源"] if _zh(self.language)
                  else ["Item", "Status", "Value", "Source"])
        rows = []
        for row in rows_data:
            mark = ("具备" if row["status"] == "present" else "缺失") if _zh(self.language) \
                else ("present" if row["status"] == "present" else "missing")
            rows.append([row["label"], mark, T.ellipsis(row["value"], 120),
                         "；".join(row["sources"][:2])])
        self.chapter.table("T6-1", "表 6-1  可复现性清单" if _zh(self.language)
                           else "Table 6-1  Reproducibility checklist", header, rows, "")
        if _zh(self.language):
            text = "复现清单共 %d 项，其中 %d 项在材料中有明确出处，%d 项缺失。" % (
                len(rows_data), len(present), len(missing))
        else:
            text = "Of %d checklist items, %d are evidenced in the material and %d are missing." % (
                len(rows_data), len(present), len(missing))
        numbers = [(str(len(rows_data)), "章节结构"), (str(len(present)), "章节结构"),
                   (str(len(missing)), "章节结构")]
        gap_ids = [g["gap_id"] for g in self.gaps.items
                   if g["kind"] == "reproducibility_missing"]
        self.chapter.say(sec, text, evidence=[], numbers=numbers, priority=2,
                         gap_refs=gap_ids[:6])

    # -- limitations -------------------------------------------------------
    def limitations(self):
        """Concrete failure scenarios, each with a trigger and an affected claim."""
        items = []
        ds = self.datasets.primary() if self.datasets else None
        setup = self.setup
        own = self.results.own

        if not setup.repeats or (own and any(not r.std for r in own)):
            items.append((
                "重复次数与随机波动" if _zh(self.language) else "Repeats and variance",
                ("材料只给出单次运行结果（无标准差），当两组数值差距小于随机种子带来的波动时，"
                 "本章不能断言方法优劣；判定失效的场景：同一设置换种子重跑后排序发生翻转。" if _zh(self.language)
                 else "Only single-run results are given; when a gap is smaller than seed "
                      "variance the comparison fails, e.g. the ranking flips after re-running "
                      "with another seed.")))
        if ds is not None and not ds.version:
            items.append((
                "数据集版本" if _zh(self.language) else "Dataset version",
                ("材料没有记录数据集版本/修订号；当读者加载到不同版本的 %s 时，样本集合改变，"
                 "本节的划分与指标不再对应。" % (ds.name or "同名数据集") if _zh(self.language)
                 else "The dataset version is not recorded; loading a different revision of %s "
                      "changes the sample set and invalidates the split and metrics." % (ds.name or "the dataset"))))
        if ds is not None and len(self.datasets.records) == 1:
            items.append((
                "单一数据集" if _zh(self.language) else "Single dataset",
                ("结论只在 %s 上验证；当任务分布改变（领域、语言、长度分布）时性能与结论都需要重新验证。"
                 % (ds.name or "该数据集") if _zh(self.language)
                 else "The conclusion is verified on %s only; on a different distribution "
                      "(domain, language, length) both the numbers and the conclusion need re-checking."
                      % (ds.name or "this dataset"))))
        max_len = self.param("max_length")
        if max_len is not None:
            items.append((
                "输入截断" if _zh(self.language) else "Input truncation",
                ("输入按最大长度 %s 截断；当样本长度超过该阈值时尾部信息丢失，"
                 "长文档/长对话场景下的结果会系统性偏低。" % max_len.value_text
                 if _zh(self.language) else
                 "Inputs are truncated to %s; when a sample is longer, the tail is dropped and "
                 "results on long documents/conversations are systematically lower."
                 % max_len.value_text)))
        quoted = [r for r in self.results.baselines if r.origin == "quoted"]
        if quoted:
            items.append((
                "基线为文献报告值" if _zh(self.language) else "Baselines are literature values",
                ("%s 的数值取自他人报告；当对方使用不同实现、不同训练预算或不同评测脚本时，"
                 "与本文数值的差值不能归因于方法本身。" % "、".join(r.method for r in quoted[:4])
                 if _zh(self.language) else
                 "Values for %s come from other papers; with a different implementation, budget "
                 "or evaluation script the gap cannot be attributed to the method."
                 % ", ".join(r.method for r in quoted[:4]))))
        if any(r.budget_match != "evidenced" for r in self.results.baselines):
            items.append((
                "同预算对照未证实" if _zh(self.language) else "Same-budget comparison unproven",
                ("材料没有给出基线的参数量或训练预算；当下游读者按「同预算」理解本文对比时，"
                 "该理解可能是错的。本章因此不使用同预算表述。" if _zh(self.language)
                 else "No parameter count or training budget is given for the baselines, so a "
                      "reader assuming a same-budget comparison may be wrong; this chapter avoids "
                      "that claim.")))
        if self.datasets.protocol_risks:
            items.append((
                "测试集参与选择" if _zh(self.language) else "Test set used for selection",
                ("材料显示模型/检查点选择发生在测试集上；当报告值为该选择后的最优值时，"
                 "它不再是留出估计，会在小数据上明显偏乐观。" if _zh(self.language)
                 else "The material selects the checkpoint on the test set; the reported best value "
                      "is then not a held-out estimate and is optimistic on small data.")))
        if setup.gpus and setup.gpus[0]["count"] == 1:
            items.append((
                "单卡设置" if _zh(self.language) else "Single-device setup",
                ("训练在单卡上完成；当读者使用多卡或更大批大小时，学习率与批大小的对应关系改变，"
                 "结果不保证可迁移。" if _zh(self.language)
                 else "Training uses a single device; with multiple devices or a larger batch the "
                      "learning-rate/batch relationship changes and results need not transfer.")))
        if self.ledger.conflicts:
            items.append((
                "参数来源冲突" if _zh(self.language) else "Conflicting parameter sources",
                ("同一参数在配置与日志中不一致（%s）；当读者按配置复现时，实际训练条件可能与"
                 "本节描述不同。" % "、".join(c["label_zh"] for c in self.ledger.conflicts[:3])
                 if _zh(self.language) else
                 "Parameters differ between config and log (%s); a reader following the config "
                 "may train under conditions different from this description."
                 % ", ".join(c["label_en"] for c in self.ledger.conflicts[:3]))))
        if not self.ledger.by_family("optimizer"):
            items.append((
                "优化器未记录" if _zh(self.language) else "Optimizer not recorded",
                ("材料没有记录优化器与更新规则；当读者改用其他更新规则（例如用 SGD 代替 AdamW）时，"
                 "收敛行为与最终指标都会改变，本文的数值不保证可复现。" if _zh(self.language)
                 else "The optimizer is not recorded; when a reader substitutes another update "
                      "rule (e.g. SGD for AdamW) both convergence and final metrics change, so "
                      "the numbers are not guaranteed to reproduce.")))
        return items

    def limitation_evidence(self, title):
        """Locators behind one limitation, so the bullet is not unsourced prose."""
        ds = self.datasets.primary() if self.datasets else None
        ds_src = [ds.name_source] if (ds is not None and ds.name_source) else []
        keymap = [
            (("重复次数", "Repeats"), lambda: (list(self.setup.repeat_sources) +
                                              [r.source for r in self.results.own
                                               if not r.std])),
            (("数据集版本", "Dataset version"), lambda: ds_src),
            (("单一数据集", "Single dataset"), lambda: ds_src),
            (("输入截断", "Input truncation"),
             lambda: [self.param("max_length").locator]
             if self.param("max_length") else []),
            (("文献报告值", "literature values"),
             lambda: [r.source for r in self.results.baselines if r.origin == "quoted"]),
            (("同预算", "Same-budget"),
             lambda: [r.source for r in self.results.baselines
                      if r.budget_match != "evidenced"]),
            (("测试集", "Test set"),
             lambda: [r["source"] for r in self.datasets.protocol_risks]),
            (("单卡", "Single-device"),
             lambda: [self.setup.gpus[0]["source"]] if self.setup.gpus else []),
            (("参数来源冲突", "Conflicting"),
             lambda: ([c["winner_source"] for c in self.ledger.conflicts] +
                      [c["loser_source"] for c in self.ledger.conflicts])),
        ]
        for markers, getter in keymap:
            if any(marker in title for marker in markers):
                return [source for source in getter() if source]
        return []

    def write_limitations(self):
        sec = "limitations"
        items = self.limitations()
        if not items:
            self.gap_say(sec, "材料不足以给出具体的失效场景，本节按缺口清单处理。"
                         if _zh(self.language) else
                         "The material does not support a concrete failure scenario.",
                         self.gap_ids("no_readable_material"))
            return
        if _zh(self.language):
            text = "下列限制均由材料中的具体记录推出，每条都给出触发条件与受影响的结论，共 %d 条。" % len(items)
        else:
            text = "The following limitations each name a trigger and the claim it affects (%d items)." % len(items)
        self.chapter.say(sec, text, numbers=[(str(len(items)), "章节结构")], priority=1)
        for title, body in items:
            self.chapter.bullet(sec, title, body, priority=1,
                                evidence=self.limitation_evidence(title))

    # -- questions ---------------------------------------------------------
    def write_questions(self):
        sec = "questions"
        questions = self.gaps.open_questions()
        if not questions:
            self.chapter.say(sec, "材料中没有需要作者确认的缺口。" if _zh(self.language)
                             else "No author confirmation is required.", priority=1,
                             kind="gap_statement")
            return
        blocking = [q for q in questions if q["severity"] == "blocking"]
        if _zh(self.language):
            lead = "以下 %d 项缺口需要在定稿前由作者确认，其中 %d 项影响可复现性。" % (
                len(questions), len(blocking))
        else:
            lead = "%d items need author confirmation before submission; %d affect reproducibility." % (
                len(questions), len(blocking))
        self.chapter.say(sec, lead, numbers=[(str(len(questions)), "章节结构"),
                                             (str(len(blocking)), "章节结构")],
                         priority=1)
        for question in questions:
            priority = 1 if question["severity"] == "blocking" else 2
            self.chapter.bullet(sec, question["q_id"],
                                "%s（%s）" % (question["question"], question["gap_id"]),
                                priority=priority, gap_refs=[question["gap_id"]])

    # -- numbers -----------------------------------------------------------
    def allowed_numbers(self):
        """Every number the material can support, as a set of strings."""
        allowed = set()

        def add(value):
            if value is None:
                return
            text = str(value).strip()
            if not text:
                return
            allowed.add(text)
            try:
                number = float(text.replace(",", ""))
            except ValueError:
                return
            for fmt in ("%g", "%.6g", "%.10g", "%d"):
                try:
                    allowed.add(fmt % number)
                except (TypeError, ValueError):
                    continue
            allowed.add("{:,}".format(int(number)) if number == int(number) else text)

        for entry in self.ledger.entries:
            add(entry.value_text)
            if entry.value_num is not None:
                add(entry.value_num)
        for item in self.ledger.unknown:
            add(item.get("value"))
        for record in self.datasets.records:
            add(record.total)
            for count in record.counts.values():
                add(count)
            for ratio in record.ratios.values():
                add(ratio)
            add(record.version)
            if record.ratio_text:
                for token in _num_tokens(record.ratio_text):
                    add(token)
        for gpu in self.setup.gpus:
            add(gpu["count"])
            if gpu["memory"]:
                for token in _num_tokens(gpu["memory"]):
                    add(token)
        for key in ("python", "cuda", "ram"):
            value = getattr(self.setup, key, "")
            if value:
                for token in _num_tokens(value):
                    add(token)
        for dep in self.setup.dependencies:
            add(dep["version"])
            for token in _num_tokens(dep["version"]):
                add(token)
        for seed in self.setup.seeds:
            add(seed)
        if self.setup.repeats:
            add(self.setup.repeats)
        for value in (self.setup.budget or {}).values():
            add(value)
            for token in _num_tokens(value):
                add(token)
        for row in self.results.rows:
            add(row.value_text)
            if row.value_num is not None:
                add(row.value_num)
            add(row.std)
            add(row.n)
            add(row.budget)
        for material in self.case.materials:
            for match in re.finditer(r"\b(\d+\.\d+\.\d+)\b", material.text):
                add(match.group(1))
        return allowed

    def _supported(self, token, allowed):
        if token in allowed:
            return True
        try:
            number = float(token)
        except ValueError:
            return False
        for candidate in allowed:
            try:
                if float(candidate.replace(",", "")) == number:
                    return True
            except ValueError:
                continue
        return False

    def _trim_chars(self, limit):
        dropped = []
        for priority in (3, 2, 1):
            for claim in list(self.chapter.claims):
                if self.chapter.char_count() <= limit:
                    return dropped
                if claim.priority < priority or claim.kind == "code":
                    continue
                if priority == 1 and claim.section in ("questions", "limitations"):
                    continue
                self.chapter.drop(claim)
                dropped.append(claim)
        return dropped


# ------------------------------------------------------------------- render ---

#: chapter -> (title zh, title en, sections in order)
GROUPS = [
    ("4", "方法", "Method", ["overview", "steps", "params"]),
    ("5", "实验设置与结果", "Experimental setup and results",
     ["environment", "datasets", "baselines", "protocol", "results"]),
    ("6", "可复现性清单", "Reproducibility checklist", ["checklist"]),
    ("7", "限制与失效场景", "Limitations and failure scenarios", ["limitations"]),
    ("8", "待作者确认的问题", "Questions for the author", ["questions"]),
]
SUBNUMBER = {
    "overview": "4.1", "steps": "4.2", "params": "4.3",
    "environment": "5.1", "datasets": "5.2", "baselines": "5.3",
    "protocol": "5.4", "results": "5.5", "checklist": "6",
    "limitations": "7", "questions": "8",
}
TABLE_OF_SECTION = {"steps": "T4-1", "params": "T4-2", "datasets": "T5-1",
                    "baselines": "T5-2", "checklist": "T6-1"}
HEADINGS_ZH = {
    "overview": "总体流程", "steps": "方法步骤", "params": "模型与训练参数",
    "environment": "硬件、软件与运行环境", "datasets": "数据集与划分",
    "baselines": "对照方法、指标与统计口径", "protocol": "训练与评测流程",
    "results": "主要结果", "checklist": "可复现性清单",
    "limitations": "限制与失效场景", "questions": "待作者确认的问题",
}


def _emit_table(out, table):
    out.append("**%s**" % table["caption"])
    out.append("")
    out.append("| " + " | ".join(table["header"]) + " |")
    out.append("|" + "|".join(["---"] * len(table["header"])) + "|")
    for row in table["rows"]:
        cells = [str(c).replace("|", "\\|").replace("\n", " ") for c in row]
        out.append("| " + " | ".join(cells) + " |")
    out.append("")


def _emit_paragraphs(out, chapter, key, language):
    joiner = "" if language == "zh" else " "
    for para in [p for p in chapter.paragraphs.get(key, []) if p]:
        buffer = []
        blocks = []
        for claim in para:
            if claim.kind == "code":
                if buffer:
                    blocks.append(("text", joiner.join(buffer)))
                    buffer = []
                blocks.append(("code", claim.text.strip()))
            elif claim.kind == "bullet":
                if buffer:
                    blocks.append(("text", joiner.join(buffer)))
                    buffer = []
                blocks.append(("bullet", claim))
            else:
                buffer.append(claim.text)
        if buffer:
            blocks.append(("text", joiner.join(buffer)))
        for kind, content in blocks:
            if kind == "text":
                out.append(content)
                out.append("")
            elif kind == "bullet":
                if content.bold:
                    out.append("- **%s** %s" % (content.bold, content.text))
                else:
                    out.append("- %s" % content.text)
                out.append("")
            else:
                out.append("```bash")
                out.append(content)
                out.append("```")
                out.append("")


def render_markdown(chapter, language="zh", title=None, include_questions=True):
    """Render the chapter with a real two-level hierarchy; empty sections vanish."""
    out = ["# %s" % (title or chapter.title), ""]
    headings = HEADINGS_ZH if language == "zh" else SECTION_ORDER_EN
    for number, zh_title, en_title, sections in GROUPS:
        present = [key for key in sections
                   if key != "questions" or include_questions]
        present = [key for key in present
                   if chapter.by_section(key) or TABLE_OF_SECTION.get(key) in chapter.tables]
        if not present:
            continue
        group_title = zh_title if language == "zh" else en_title
        out.append("## %s  %s" % (number, group_title))
        out.append("")
        for key in present:
            if len(sections) > 1:
                out.append("### %s %s" % (SUBNUMBER.get(key, ""), headings.get(key, key)))
                out.append("")
            table_id = TABLE_OF_SECTION.get(key)
            if table_id in chapter.tables:
                _emit_table(out, chapter.tables[table_id])
            _emit_paragraphs(out, chapter, key, language)
    return "\n".join(out).rstrip() + "\n"


def render_tables_markdown(chapter, language="zh"):
    out = []
    for tid, table in chapter.tables.items():
        out.append("**%s**" % table["caption"])
        out.append("")
        out.append("| " + " | ".join(table["header"]) + " |")
        out.append("|" + "|".join(["---"] * len(table["header"])) + "|")
        for row in table["rows"]:
            cells = [str(c).replace("|", "\\|").replace("\n", " ") for c in row]
            out.append("| " + " | ".join(cells) + " |")
        out.append("")
    return "\n".join(out).rstrip() + "\n"

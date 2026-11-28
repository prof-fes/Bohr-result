"""Gaps and the questions that close them.

A gap is not a warning label.  It is a statement with four parts a co-author can
act on without reading the skill:

    what is missing -- the exact thing, not "materials were insufficient";
    where we looked -- file and line, so nobody searches twice;
    why it matters   -- the sentence in the chapter that becomes unsupportable;
    what to supply   -- the concrete value/artefact, i.e. the question to answer.

Severity is limited to two values on purpose.  ``blocking`` means a reader cannot
re-run the work from what is written; ``advisory`` means the chapter is runnable
but weaker than it looks.  Only ``blocking`` gaps stop the run from claiming
``ok``.
"""

from __future__ import annotations

from . import textutil as T


class GapList(object):
    def __init__(self):
        self.items = []
        self._seen = set()

    # -- construction ------------------------------------------------------
    def add(self, kind, what, why, question, sources=None, severity="blocking",
            needed="", subject=""):
        key = (T.norm_key(what)[:120], T.norm_key(question)[:120])
        if key in self._seen:
            return None
        self._seen.add(key)
        gap = {
            "gap_id": "G%02d" % (len(self.items) + 1),
            "kind": kind,
            "severity": severity,
            "subject": subject or what,
            "what": what,
            "why": why,
            "question": question,
            "needed": needed or question,
            "sources": [s for s in (sources or []) if s],
        }
        self.items.append(gap)
        return gap

    # -- views -------------------------------------------------------------
    @property
    def blocking(self):
        return [g for g in self.items if g["severity"] == "blocking"]

    @property
    def advisory(self):
        return [g for g in self.items if g["severity"] == "advisory"]

    def of_kind(self, kind):
        return [g for g in self.items if g["kind"] == kind]

    def open_questions(self):
        return [{"q_id": "Q%02d" % idx, "gap_id": gap["gap_id"],
                 "severity": gap["severity"], "kind": gap["kind"],
                 "question": gap["question"], "needed": gap["needed"],
                 "sources": gap["sources"]}
                for idx, gap in enumerate(self.items, 1)]

    def to_dict(self):
        return {"gaps": self.items,
                "blocking": len(self.blocking),
                "advisory": len(self.advisory),
                "open_questions": self.open_questions()}


CHECKLIST_QUESTIONS = {
    "code_version": ("补充代码版本（commit/tag）或仓库地址+提交号",
                     "读者无法确认拿到的是哪一份代码"),
    "environment": ("补充操作系统、Python、CUDA 与 GPU 型号/数量",
                    "读者无法判断环境差异是否影响结果"),
    "dependencies": ("补充关键框架版本（如 torch、transformers）",
                     "依赖版本不同会改变默认行为与数值"),
    "dataset": ("补充数据集名称与版本/修订号",
                "同名数据集的不同版本样本不同，指标不可比"),
    "split": ("补充划分方式（随机/官方/按时间）与随机方式",
              "划分不同会让指标不可比"),
    "seed": ("补充随机种子（训练/划分/初始化）",
             "无种子时结果无法复现，差异也无法归因"),
    "train_command": ("补充训练命令或驱动脚本",
                      "读者无法启动同一次训练"),
    "eval_command": ("补充评测命令与评测脚本",
                     "评测口径不一致会让指标不可比"),
    "repeats": ("补充重复次数与统计量（均值/标准差）",
                "单次结果无法区分方法与随机波动"),
    "metric": ("补充评价指标的定义与实现（脚本/公式）",
               "指标实现细节不同会导致数值差异"),
}


def collect(case, ledger, datasets, setup, results, steps, conflicts=None,
            budget=None, language="zh"):
    """Turn every ledger's problems into one author-facing list."""
    gaps = GapList()

    # -- material ----------------------------------------------------------
    for gap in case.gaps:
        kind = gap.get("kind")
        if kind == "declared_input_missing":
            gaps.add("declared_input_missing",
                     "声明的材料 %s 无法找到" % gap.get("declared"),
                     "该材料里的参数/设置无法进入章节，相关内容只能留空",
                     "把 %s 放回 case 目录，或给出正确路径" % gap.get("declared"),
                     [gap.get("declared")], "blocking")
        elif kind == "material_unreadable":
            gaps.add("material_unreadable",
                     "材料 %s 存在但没有可读文本（二进制/空文件/扫描件）" % gap.get("declared"),
                     "无法从中抽取任何设置",
                     "提供该材料的文本版（PDF 需带文字层）",
                     [gap.get("declared")], "blocking")
        elif kind == "no_readable_material":
            gaps.add("no_readable_material", "没有任何可读的科研材料",
                     "方法步骤、参数与数据全部无据可依",
                     "提供实验记录：配置文件、训练日志、代码或章节草稿",
                     [], "blocking")

    # -- parameters --------------------------------------------------------
    for conflict in getattr(ledger, "conflicts", []) or []:
        gaps.add("param_conflict",
                 "%s 在 %s 与 %s 中分别为 %s / %s" % (
                     conflict["label_zh"], conflict["winner_source"],
                     conflict["loser_source"], conflict["winner_value"],
                     conflict["loser_value"]),
                 conflict["why"],
                 "确认哪一次运行的取值是论文要报告的值（例如哪次实验产出了表 5-2）",
                 [conflict["winner_source"], conflict["loser_source"]],
                 "blocking",
                 needed="确认 %s 的最终取值" % conflict["label_zh"],
                 subject=conflict["label_zh"])
    for item in getattr(ledger, "implausible", []) or []:
        gaps.add("param_implausible",
                 "%s 的取值 %s 不像合理值：%s" % (
                     item["family"], item["value"], "；".join(item["reasons"])),
                 "写进章节会把一个可疑数值当作事实",
                 "确认该参数是否填写正确或单位是否不同",
                 [item.get("source")], "blocking",
                 subject=item.get("family", ""))

    for family, label, blocking in (
            ("learning_rate", "学习率", True),
            ("batch_size", "批大小", True),
            ("epochs", "训练轮数", False),
            ("optimizer", "优化器", False),
            ("seed", "随机种子", True)):
        if ledger.by_family(family) is None:
            gaps.add("param_missing", "材料中找不到%s（%s）" % (label, family),
                     "训练设置缺少关键参数，读者无法重跑",
                     "补充%s的取值与出处" % label, [], "blocking" if blocking else "advisory",
                     subject=label)

    # -- setup checklist ---------------------------------------------------
    for row in setup.checklist(language):
        if row["status"] != "missing":
            continue
        question, why = CHECKLIST_QUESTIONS.get(
            row["key"], ("补充%s" % row["label"], "复现所需信息缺失"))
        gaps.add("reproducibility_missing", "%s 未在材料中出现" % row["label"],
                 why, question, row["sources"],
                 row["severity"])

    # -- datasets ----------------------------------------------------------
    for issue in getattr(datasets, "issues", []) or []:
        severity = "blocking" if issue.get("severity") == "blocking" else "advisory"
        gaps.add("dataset_" + str(issue.get("issue")),
                 issue.get("detail", ""),
                 "数据集/划分的表述与材料不一致，章节里的数据描述会站不住",
                 "确认数据集版本、划分计数与划分方式，并给出可核对的来源",
                 [issue.get("source")], severity,
                 subject=issue.get("dataset_id", ""))

    # -- steps -------------------------------------------------------------
    for gap in getattr(steps, "gaps", []) or []:
        gaps.add("step_field_missing",
                 gap.get("detail", ""),
                 "步骤缺少输入/操作/输出/判据之一，读者照此无法执行",
                 "补全该步骤缺失的 %s" % "、".join(gap.get("missing") or []),
                 [gap.get("source")], gap.get("severity", "advisory"),
                 subject=gap.get("step_id", ""))
    if getattr(steps, "source_kind", "") == "inferred":
        gaps.add("steps_inferred",
                 "步骤序列是根据参数与结果推断的，材料中没有作者写出的流程",
                 "推断的步骤可能漏掉真实环节（例如数据清洗、后处理）",
                 "确认步骤顺序与每步的输入输出，或提供实验流程说明",
                 [], "blocking", subject="steps")

    # -- results / baselines ----------------------------------------------
    if not getattr(results, "rows", None):
        gaps.add("no_results", "材料中没有任何结果数值（结果表或日志指标）",
                 "「实验」一节没有可报告的结果，只有设置",
                 "提供结果表（方法 × 数据集 × 指标 × 重复次数）",
                 [], "blocking", subject="results")
    elif not getattr(results, "baselines", None):
        gaps.add("no_baseline", "结果表中只有本文方法，没有对照方法",
                 "缺少对照就无法把本文数值放进可比语境",
                 "提供至少一个基线（含版本/参数量/同预算说明）",
                 [], "blocking", subject="baselines")
    seen_results = set()
    for issue in getattr(results, "issues", []) or []:
        key = (issue.get("issue"), issue.get("result_id"))
        if key in seen_results:
            continue
        seen_results.add(key)
        severity = "blocking" if issue.get("severity") == "blocking" else "advisory"
        gaps.add("baseline_" + str(issue.get("issue")),
                 "%s（%s）" % (issue.get("detail", ""), issue.get("method", "")),
                 "对照结论会变成没有依据的断言",
                 "补充基线在同一数据/同一预算下的复现记录或参数",
                 [issue.get("source")], severity,
                 subject=issue.get("result_id", ""))

    # -- task budget -------------------------------------------------------
    if budget and budget.get("over"):
        gaps.add("length_over_budget",
                 "成稿长度 %d 字/词，超过任务要求的上限 %s" % (
                     budget.get("actual", 0), budget.get("limit")),
                 "超长稿件不符合提交格式要求",
                 "确认可删除的内容（当前已按优先级裁剪）",
                 [], "advisory", subject="length")
    return gaps

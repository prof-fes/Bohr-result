"""Cue lexicons for Introduction / Related-Work writing.

Everything a rule layer can *decide* has to be decided from the surface of the
text, so the surface patterns live here as data rather than inside the modules
that use them.  A domain expert can extend a lexicon without touching Python,
and `selftest` checks that no pattern is a bare `.*` that would match anything.

Design rules that hold for every list below:

* a cue is a *phrase* or a *bounded word pattern*, never a fuzzy stem, because a
  cue decides whether a sentence is reported as a limitation, a claim or a
  comparison -- and a false positive there is a false statement about the paper;
* Chinese and English are separate lists.  A Chinese pattern is never applied to
  an English sentence and vice versa; `match_cues` picks the right list from the
  sentence's own script;
* every cue carries its polarity implicitly (a *limitation* cue is a limitation
  in every context this skill uses it in), so the caller never has to score it.
"""

from __future__ import annotations

import re

# --------------------------------------------------------------- sections ---

#: Heading text -> canonical section role.  Longest alias wins, so
#: "related work and background" resolves to ``related`` rather than ``background``.
SECTION_ALIASES = [
    ("abstract", ["abstract", "summary of the paper", "摘要"]),
    ("introduction", ["introduction", "introductions", "引言", "前言", "绪论", "概述"]),
    ("related", ["related work", "related works", "related research", "prior work",
                 "previous work", "literature review", "background and related work",
                 "related work and background", "background", "preliminaries",
                 "研究现状", "相关工作", "相关研究", "文献综述", "国内外研究现状",
                 "相关工作与研究现状", "背景"]),
    ("method", ["method", "methods", "methodology", "approach", "proposed method",
                "proposed approach", "model", "model architecture", "architecture",
                "our approach", "our method", "the proposed model", "framework",
                "system", "方法", "方法介绍", "模型", "模型结构", "方法路线",
                "网络结构", "算法"]),
    ("experiments", ["experiments", "experiment", "experimental setup", "experimental results",
                     "evaluation", "evaluations", "implementation details", "实验",
                     "实验设置", "实验与分析", "评估", "实现细节"]),
    ("results", ["results", "result", "results and analysis", "results and discussion",
                 "analysis", "结果", "结果与分析", "实验结果", "分析"]),
    ("discussion", ["discussion", "discussions", "讨论", "讨论与分析"]),
    ("conclusion", ["conclusion", "conclusions", "concluding remarks", "summary",
                    "结论", "总结", "结论与展望", "结语"]),
    ("references", ["references", "reference", "bibliography", "works cited",
                    "literature cited", "参考文献", "引用文献"]),
    ("appendix", ["appendix", "appendices", "supplementary material", "supplementary",
                  "附录", "补充材料"]),
]

#: Roles that hold the paper's own argument (used to find claims and evidence).
OWN_SECTIONS = ("abstract", "introduction", "method", "experiments", "results",
                "discussion", "conclusion", "related")

# ------------------------------------------------------------ discourse cues ---

#: "why this is hard" -- a research background that contains none of these is
#: very likely the "X has attracted wide attention" kind of padding.
PROBLEM_CUES_EN = [
    r"\bchalleng", r"\bdifficult", r"\bhard\b", r"\bcostly", r"\bexpensive",
    r"\bbottleneck", r"\blimitation", r"\bproblem", r"\bissue", r"\bobstacle",
    r"\bprohibit", r"\binfeasible", r"\bimpractical", r"\bremains?\b", r"\bsuffer",
    r"\bdegrad", r"\bunreliable", r"\bscarc", r"\bdemanding", r"\bsensitive to",
    r"\brequires?\b", r"\brelies on", r"\bdependenc", r"\bquadratic", r"\bmemory",
    r"\blatency", r"\bthroughput", r"\bcannot\b", r"\bfail",
]
PROBLEM_CUES_ZH = [
    "挑战", "困难", "代价", "成本", "瓶颈", "局限", "问题", "障碍", "难以", "无法",
    "受限于", "依赖", "敏感", "效率低", "耗时", "昂贵", "不足", "仍有待", "尚不清楚",
    "难以兼顾", "相互制约", "存在冲突", "二次", "显存", "延迟",
]

#: what prior work *does* -- the verbs a related-work sentence uses.
APPROACH_CUES_EN = [
    r"\bpropose", r"\bpresent", r"\bintroduc", r"\bdevelop", r"\bdesign",
    r"\bemploy", r"\bappl(?:y|ies|ied)", r"(?<![\w\-])use[sd]?\b", r"\bbuild",
    r"(?<![\w\-])train", r"\bconstruct", r"\bformulat", r"\bframe",
    r"\bmodel(?:s|ed)?\b", r"\bextend", r"\bcombine", r"\bleverag", r"\badopt",
    r"\bimplement", r"\bexploit",
]
APPROACH_CUES_ZH = [
    "提出", "采用", "使用", "利用", "设计", "构建", "引入", "基于", "借鉴", "结合",
    "训练", "建模", "实现", "采用了一种", "通过",
]

#: what a work *reports* -- needed for the "报告结论" matrix column.
RESULT_CUES_EN = [
    r"\bachiev", r"\boutperform", r"\bimprov", r"\breach(?:es|ed)?\b", r"\bobtain",
    r"\byield", r"\bgain", r"\breduc", r"\bsurpass", r"\bboost", r"\braise",
    r"\bstate[- ]of[- ]the[- ]art", r"\bsota\b", r"\bbetter than", r"\bsignificant",
]
RESULT_CUES_ZH = [
    "达到", "提升", "提高", "优于", "超过", "降低", "减少", "取得", "改善", "领先",
    "显著", "最好", "最优",
]

#: a limitation signal -- the raw material of every gap this skill derives.
LIMIT_CUES_EN = [
    r"\bhowever\b", r"\bnevertheless", r"\bnonetheless", r"\bbut\b", r"\bthough\b",
    r"\bonly\b", r"\bmerely\b", r"\blimited to\b", r"\brestrict", r"\bassumes?\b",
    r"\bcannot\b", r"\bfail(?:s|ed)?\b", r"\bstruggl", r"\bdepend", r"\brelies on",
    r"\brequir(?:e|es|ing)\b", r"\bsensitive to\b", r"\bbrittle", r"\bunstable",
    r"\bcostly", r"\bexpensive", r"\bslow", r"\blow[- ]resource", r"\bbottleneck",
    r"\bnot (?:yet )?(?:been )?(?:explored|studied|considered)", r"\bunder-?explored",
    r"\bremain(?:s|ing)?\b", r"\bunclear", r"\bopen question", r"\bsuffer",
]
LIMIT_CUES_ZH = [
    "然而", "但是", "但", "仅", "只", "局限于", "受限于", "依赖", "需要", "无法",
    "难以", "容易", "敏感", "不稳定", "不足", "尚未", "有待", "仍", "存在", "局限",
    "成本高", "代价大", "低资源", "缺少", "缺乏", "无法处理", "难以处理",
]

#: comparison / contrast -- what turns a list of summaries into a comparison.
COMPARE_CUES_EN = [
    r"\bwhereas\b", r"\bin contrast\b", r"\bby contrast\b", r"\bunlike\b",
    r"\bcompared (?:with|to)\b", r"\bdiffer", r"\bconversely\b", r"\bhowever\b",
    r"\brelative to\b", r"\binstead\b", r"\bsimilar", r"\bboth\b", r"\bwhile\b",
    r"\btrades?\b", r"\bat the cost of\b", r"\bsacrific", r"\bbut\b",
    r"\bshare\b", r"\bnot directly comparable\b", r"\bcommon\b",
]
COMPARE_CUES_ZH = [
    "而", "相比之下", "相较", "不同于", "与…相比", "与", "相反", "区别", "差别",
    "相似", "同样", "虽然", "但", "代价", "牺牲", "换取", "侧重", "偏向", "因此",
    "各自不同", "相近", "共同", "不可比",
]

#: hedging / attribution -- a claim placed on other people's shoulders.
ATTRIBUTION_EN = [
    r"\b(?:has|have) been (?:shown|reported|observed|found)",
    r"\b(?:reported|shown|observed|argued|suggested|found|demonstrated)\b",
    r"\baccording to\b", r"\bas (?:shown|reported)\b", r"\bprior work\b",
]
ATTRIBUTION_ZH = ["已有研究表明", "已有研究", "文献", "研究表明", "相关工作表明",
                  "已有工作", "前人研究", "研究表明", "据", "报道"]

#: "we did it" -- the paper's own contribution verbs.
CONTRIBUTION_CUES_EN = [
    r"\bwe (?:propose|present|introduce|develop|design|build|contribute|show|demonstrate)",
    r"\bour (?:contribution|work|approach|method|model)",
    r"\bin this (?:paper|work)\b", r"\bthis paper (?:proposes|presents|introduces)",
    r"\bto the best of our knowledge\b", r"\bwe (?:first|further|also)\b",
]
CONTRIBUTION_CUES_ZH = [
    "本文提出", "我们提出", "本文的主要贡献", "本文的贡献", "主要贡献", "本文工作",
    "本工作", "我们设计", "我们构建", "我们证明", "本文首次", "本文研究", "本文关注",
]

#: cliche openers the skill refuses to ship (立得住 failure mode).
CLICHE_EN = [
    r"^in recent years[, ]",
    r"^with the (?:rapid|fast|continuous) (?:development|growth|advance)",
    r"\bhas (?:attracted|received|drawn) (?:increasing|widespread|considerable|much) attention\b",
    r"\bhas become a (?:hot|popular|active) (?:topic|research area|area)\b",
    r"\bplays? an (?:important|significant|key|vital) role\b",
    r"\bis of (?:great|significant|considerable) (?:importance|significance)\b",
    r"\bwidely used in (?:many|various) fields\b",
    r"\bmore and more (?:researchers|attention)\b",
]
CLICHE_ZH = [
    r"近年来[，,]?\s*随着",
    r"随着[^。]{0,30}(?:快速|迅猛|不断)发展",
    r"受到(?:了)?(?:广泛|越来越多的)(?:关注|重视)",
    r"引起(?:了)?(?:广泛|越来越多的)(?:关注|重视)",
    r"具有(?:重要|重大)(?:意义|价值)",
    r"扮演着?(?:重要|关键)(?:的)?角色",
    r"发挥(?:着)?(?:重要|关键)作用",
    r"已成为(?:研究)?热点",
    r"方兴未艾",
    r"日益(?:重要|受到重视)",
    r"越来越多的(?:研究者|学者)",
]

#: over-claiming surfaces: allowed only when the paper itself asserts them.
OVERCLAIM_EN = [r"\bfirst\b", r"\bstate[- ]of[- ]the[- ]art\b", r"\bsota\b",
                r"\bnovel\b", r"\bsignificantly better than all\b",
                r"\bfor the first time\b", r"\bunprecedented\b"]
OVERCLAIM_ZH = ["首次", "第一个", "首创", "最优", "最好", "显著优于所有", "前所未有",
                "填补了空白", "完全解决"]

#: "author judgement" markers.  A sentence that is neither traceable to a source
#: span nor explicitly marked as judgement may not be shipped.
JUDGEMENT_MARKERS_ZH = ["本文认为", "笔者判断", "我们认为", "作者判断", "（作者判断）", "(作者判断)"]
JUDGEMENT_MARKERS_EN = ["we argue", "we believe", "in our view", "the authors judge",
                        "(author judgement)", "(our judgement)"]

# ------------------------------------------------------- method families ---

#: Grouping axes.  A work is placed by the *method family* its citing sentence
#: names first, then by problem setting, then by data.  Order matters: the first
#: axis with >=2 members that covers the whole set wins, so a two-member cluster
#: never becomes the narrative.
METHOD_FAMILIES = [
    ("recurrent", ["recurrent", "rnn", "lstm", "gru", "sequence-to-sequence",
                   "seq2seq", "encoder-decoder", "循环", "长短时记忆", "序列到序列"]),
    ("convolutional", ["convolution", "cnn", "convnet", "kernel", "receptive field",
                       "卷积", "卷积神经网络", "感受野"]),
    ("attention", ["attention", "self-attention", "transformer", "attentional",
                   "注意力", "自注意力", "变换器"]),
    ("graph", ["graph neural", "gnn", "message passing", "graph convolution",
               "图神经", "图卷积", "消息传递"]),
    ("retrieval", ["retriev", "nearest neighbour", "nearest neighbor", "knn", "index",
                   "检索", "近邻", "倒排"]),
    ("generative", ["generative", "generation", "decoder", "language model",
                    "autoregressive", "生成", "生成式", "解码", "语言模型"]),
    ("contrastive", ["contrastive", "siamese", "triplet", "negative sampling",
                     "对比学习", "孪生", "三元组", "负采样"]),
    ("probabilistic", ["bayesian", "probabilistic", "variational", "gaussian process",
                       "贝叶斯", "概率", "变分", "高斯过程"]),
    ("reinforcement", ["reinforcement", "policy gradient", "reward", "actor-critic",
                       "强化学习", "策略梯度", "奖励"]),
    ("optimisation-based", ["optimis", "optimiz", "gradient descent", "lagrangian",
                            "convex", "优化", "梯度下降", "拉格朗日", "凸"]),
    ("rule-based", ["rule-based", "heuristic", "template", "hand-crafted", "handcrafted",
                    "规则", "启发式", "模板", "手工"]),
    ("classical-statistics", ["regression", "svm", "random forest", "feature engineering",
                              "回归", "支持向量", "随机森林", "特征工程"]),
    ("transfer", ["fine-tun", "pre-train", "pretrain", "transfer learning", "adapter",
                  "prompt", "迁移学习", "预训练", "微调", "适配器"]),
]

#: Problem-setting axis: what difficulty the work is aimed at.
PROBLEM_FAMILIES = [
    ("efficiency", ["efficien", "speed", "faster", "latency", "throughput", "memory",
                    "compute", "flops", "参数", "效率", "速度", "延迟", "显存", "计算量"]),
    ("long-context", ["long-range", "long sequence", "long document", "context length",
                      "长距离", "长序列", "长文本", "上下文长度"]),
    ("low-resource", ["low-resource", "few-shot", "zero-shot", "small sample", "scarce",
                      "低资源", "小样本", "少样本", "零样本", "数据稀缺"]),
    ("robustness", ["robust", "noise", "adversarial", "distribution shift", "domain shift",
                    "鲁棒", "噪声", "对抗", "分布偏移", "域偏移"]),
    ("interpretability", ["interpretab", "explainab", "attribution", "transparen",
                          "可解释", "归因", "透明"]),
    ("generalisation", ["generaliz", "generaliz", "unseen", "out-of-domain", "transfer",
                        "泛化", "未见", "跨域", "迁移"]),
    ("multimodal", ["multimodal", "multi-modal", "vision-language", "image-text",
                    "多模态", "图文", "视觉语言"]),
    ("structure", ["structural", "syntax", "tree", "grammar", "结构", "句法", "语法", "树"]),
    ("training-stability", ["stability", "convergence", "collapse", "instability",
                            "稳定性", "收敛", "崩塌", "不稳定"]),
]

#: Data / evaluation axis, for the "数据与评价" comparison column.
DATA_FAMILIES = [
    ("translation", ["wmt", "bleu", "translation", "翻译"]),
    ("language-understanding", ["glue", "superglue", "squad", "mnli", "自然语言理解",
                               "语言理解"]),
    ("image-classification", ["imagenet", "cifar", "mnist", "top-1", "图像分类"]),
    ("detection-segmentation", ["coco", "voc", "map", "detection", "segmentation",
                               "检测", "分割"]),
    ("retrieval-ranking", ["ms marco", "nq", "recall@", "mrr", "ndcg", "检索", "排序"]),
    ("question-answering", ["question answering", "问答"]),
    ("generation-quality", ["rouge", "perplexity", "ppl", "困惑度", "生成质量"]),
    ("parsing", ["parsing", "constituency", "依存", "句法分析"]),
]

# ------------------------------------------------------------- helpers ---

_CUE_CACHE = {}


def _compiled(pattern):
    rx = _CUE_CACHE.get(pattern)
    if rx is None:
        rx = re.compile(pattern, re.IGNORECASE)
        _CUE_CACHE[pattern] = rx
    return rx


def has_cjk(text):
    return bool(re.search(u"[\u3400-\u4dbf\u4e00-\u9fff]", text or ""))


def is_chinese(text):
    """True when the text is mostly Chinese (by character count)."""
    if not text:
        return False
    cjk = len(re.findall(u"[\u3400-\u4dbf\u4e00-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    return cjk > 0 and cjk >= latin * 0.6


def match_cues(text, cues, language="en"):
    """Return the cues from ``cues`` that fire on ``text`` (deduplicated, ordered)."""
    if not text:
        return []
    hits = []
    for cue in cues:
        if language == "zh":
            if cue in text:
                hits.append(cue)
        else:
            if _compiled(cue).search(text):
                hits.append(cue)
    return hits


def cue_map(text):
    """All discourse flags for one sentence or paragraph.

    Returns a dict of booleans plus the matched surfaces, so a report can show
    *which* phrase made a sentence count as a limitation rather than asserting it.
    """
    language = "zh" if is_chinese(text) else "en"
    out = {
        "language": language,
        "problem": match_cues(text, PROBLEM_CUES_ZH if language == "zh" else PROBLEM_CUES_EN, language),
        "approach": match_cues(text, APPROACH_CUES_ZH if language == "zh" else APPROACH_CUES_EN, language),
        "result": match_cues(text, RESULT_CUES_ZH if language == "zh" else RESULT_CUES_EN, language),
        "limitation": match_cues(text, LIMIT_CUES_ZH if language == "zh" else LIMIT_CUES_EN, language),
        "compare": match_cues(text, COMPARE_CUES_ZH if language == "zh" else COMPARE_CUES_EN, language),
        "contribution": match_cues(text, CONTRIBUTION_CUES_ZH if language == "zh" else CONTRIBUTION_CUES_EN, language),
        "attribution": match_cues(text, ATTRIBUTION_ZH if language == "zh" else ATTRIBUTION_EN, language),
        "cliche": match_cues(text, CLICHE_ZH if language == "zh" else CLICHE_EN, language),
        "overclaim": match_cues(text, OVERCLAIM_ZH if language == "zh" else OVERCLAIM_EN, language),
        "judgement": match_cues(text, JUDGEMENT_MARKERS_ZH if language == "zh" else JUDGEMENT_MARKERS_EN, language),
    }
    return out


def families_in(text, families):
    """Method/problem/data families named by ``text``, in declaration order."""
    out = []
    low = (text or "").lower()
    if not low:
        return out
    for name, needles in families:
        for needle in needles:
            if needle in low:
                out.append(name)
                break
    return out


def cliches_in(text):
    """Cliche openers present in a sentence/paragraph, as matched surfaces."""
    language = "zh" if is_chinese(text) else "en"
    return match_cues(text, CLICHE_ZH if language == "zh" else CLICHE_EN, language)


def section_role(title):
    """Canonical role for a heading text, or ``""`` when it is not a known section."""
    low = re.sub(r"^\s*(?:\d+(?:\.\d+)*|[一二三四五六七八九十]+[、.．]?|第[一二三四五六七八九十]+[章节部分])\s*[.、．]?\s*", "", title or "")
    low = low.strip().strip(":：.．").lower()
    if not low:
        return ""
    best = ""
    best_len = 0
    for role, aliases in SECTION_ALIASES:
        for alias in aliases:
            if low == alias or low.startswith(alias) or (alias in low and len(alias) >= 4):
                if len(alias) > best_len:
                    best, best_len = role, len(alias)
    return best

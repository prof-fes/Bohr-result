"""Vocabulary for the notes pipeline: normalisation, sentences, numbers, roles.

Everything here is pure: it takes text and returns text or numbers.  Nothing
reads a file, so this module can be unit-tested and reused by both the seed
stage and the verifier.

Two decisions are worth knowing about.

1. Matching is *normalised*, never fuzzy-by-default.  A quote counts as present
   in a block when `norm()` of both agree; `norm()` applies NFKC (full-width to
   half-width), collapses whitespace, and removes the soft hyphenation that a
   PDF line break leaves inside a word.  Nothing else -- no stemming, no case
   folding of the stored quote.  That keeps the check honest: the quote is still
   the text on the page.
2. Section roles and slot cues are bilingual (English + Chinese) because the
   fixed cases may be either.  A role is a *reading* claim, so every role carries
   its provenance: assigned from the heading text, inferred from the section
   body, or defaulted with a reason.
"""

from __future__ import annotations

import re
import unicodedata

SCHEMA_VERSION = "1.0"
SKILL_NAME = "paper-nanopubs"
SKILL_VERSION = "1.0.0"

# ---------------------------------------------------------------------------
# normalisation
# ---------------------------------------------------------------------------

_WS = re.compile(r"[ \t\u00a0\u2000-\u200a\u202f\u205f\u3000]+")
_SOFT_HYPHEN = re.compile(r"(\w)[\u00ad]\s*(?=\w)")
_LINE_HYPHEN = re.compile(r"(\w)-\s*\n\s*(\w)")

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


def has_cjk(text: str) -> bool:
    return bool(CJK_RE.search(text or ""))


def norm(text: str) -> str:
    """The single comparison form used by the verifier and by every lookup."""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", text)
    s = s.replace("\u2019", "'").replace("\u2018", "'")
    s = s.replace("\u201c", '"').replace("\u201d", '"')
    s = _LINE_HYPHEN.sub(r"\1\2", s)
    s = _SOFT_HYPHEN.sub(r"\1", s)
    s = _WS.sub(" ", s)
    return s.strip()


def norm_key(text: str) -> str:
    """A key for deduplication: NFKC, lowercase, punctuation squeezed out."""
    s = norm(text).lower()
    s = re.sub(r"[\s\u3000]+", " ", s)
    s = re.sub(r"[^\w\u3400-\u9fff]+", "", s)
    return s


def squash(text: str) -> str:
    """Whitespace-free form, for quotes that may wrap across lines."""
    return re.sub(r"\s+", "", norm(text))


ABBREV_GUARD = (
    "e.g.", "i.e.", "et al.", "vs.", "fig.", "figs.", "eq.", "eqs.", "sec.",
    "tab.", "ref.", "refs.", "no.", "nos.", "cf.", "resp.", "approx.", "al.",
    "dr.", "mr.", "ms.", "prof.", "inc.", "ltd.", "vol.", "pp.", "ch.", "app.",
)


def split_sentences(text: str):
    """Split a block into sentences while keeping character offsets.

    Returns [{start, end, text}].  Offsets index into the *original* text, so a
    quote taken from a sentence is a verbatim substring of the block -- which is
    exactly the property the verifier relies on.
    """
    text = text or ""
    if not text.strip():
        return []
    masked = text
    for ab in ABBREV_GUARD:
        masked = masked.replace(ab, ab.replace(".", "\u0001"))
    out = []
    start = 0
    i = 0
    n = len(masked)
    while i < n:
        ch = masked[i]
        if ch in "。！？；":
            j = i + 1
            while j < n and masked[j] in "”’」』）)】\"'":
                j += 1
            out.append((start, j))
            start = j
            i = j
            continue
        if ch in ".!?":
            nxt = masked[i + 1] if i + 1 < n else ""
            # A sentence ends at .!? followed by space and something that can
            # start one, or at the very end of the block.
            if nxt in " \n\t\u00a0" or nxt == "":
                j = i + 1
                while j < n and masked[j] in " \n\t\u00a0":
                    j += 1
                m = j
                while m < n and masked[m] in "”’」』）)】\"'":
                    m += 1
                tail = masked[m:m + 1]
                if tail == "" or tail.isupper() or tail.isdigit() or CJK_RE.match(tail) \
                        or tail in "•-–—*(":
                    out.append((start, m))
                    start = m
                    i = m
                    continue
        i += 1
    if start < n:
        out.append((start, n))
    sentences = []
    for s, e in out:
        piece = text[s:e].strip()
        if len(piece) < 2:
            continue
        # re-trim the offsets around the stripped piece
        lead = len(text[s:e]) - len(text[s:e].lstrip())
        trail = len(text[s:e]) - len(text[s:e].rstrip())
        sentences.append({"start": s + lead, "end": e - trail, "text": piece})
    return sentences


# ---------------------------------------------------------------------------
# numbers
# ---------------------------------------------------------------------------

_NUM = re.compile(
    r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)"
    r"(\s?(?:%|×|x(?=\s)|M\b|B\b|K\b|k\b|ms\b|s\b|h\b|GB\b|TB\b|GB/s\b))?")

_REF_CONTEXT = re.compile(
    r"(?i)(?:section|sec\.|§|figure|fig\.|table|tab\.|equation|eq\.|eqs\.|"
    r"appendix|algorithm|line|step|chapter|第|图|表|式|节|章)\s*$")


def numbers_in(text: str):
    """Numeric tokens that a reader would treat as a *result*, not a pointer.

    Section numbers, figure numbers and citation markers are excluded because
    they locate text rather than make a claim about it.  What is returned is the
    bare numeric core, which is what the verifier checks against the evidence.
    """
    out = []
    text = text or ""
    for m in _NUM.finditer(text):
        core = m.group(1).replace(",", "")
        prefix = text[max(0, m.start() - 24):m.start()]
        if _REF_CONTEXT.search(prefix):
            continue
        if re.search(r"\[\s*$", prefix):          # citation marker [13]
            continue
        if core.endswith(".") or core == "":
            continue
        # a bare small integer after "top-" / "k=" is a setting, still a claim
        out.append({"raw": m.group(0).strip(), "core": core,
                    "unit": (m.group(2) or "").strip(), "pos": m.start()})
    return out


def numbers_supported(claim_text: str, evidence_texts) -> dict:
    """Every number in the claim must appear in at least one cited evidence.

    Returns {ok, total, unsupported: [{raw, core}]}.  This is the cheap,
    mechanical half of "the numbers in the note are the numbers in the paper".
    """
    blob = squash(" ".join(evidence_texts or []))
    # a thousands separator is a typographic difference, not a different number
    blob_nc = blob.replace(",", "")
    nums = numbers_in(claim_text)
    unsupported = []
    for item in nums:
        core = item["core"]
        if core and (core in blob or core in blob_nc):
            continue
        # 0.5 vs 0.50, 3 vs 3.0 -- compare numerically when both parse
        try:
            val = float(core)
        except ValueError:
            val = None
        hit = False
        if val is not None:
            for m in re.finditer(r"\d+(?:\.\d+)?", blob_nc):
                try:
                    if abs(float(m.group(0)) - val) < 1e-9:
                        hit = True
                        break
                except ValueError:
                    continue
        if not hit:
            unsupported.append(item)
    return {"ok": not unsupported, "total": len(nums), "unsupported": unsupported}


# ---------------------------------------------------------------------------
# similarity
# ---------------------------------------------------------------------------

_WORD = re.compile(r"[A-Za-z][A-Za-z0-9\-]{1,}")


def tokens(text: str):
    """Latin words plus CJK bigrams: enough for Jaccard, no dependency."""
    text = norm(text).lower()
    toks = set(w for w in _WORD.findall(text) if len(w) > 2)
    cjk = "".join(CJK_RE.findall(text))
    for i in range(len(cjk) - 1):
        toks.add(cjk[i:i + 2])
    return toks


def jaccard(a, b):
    ta, tb = (a if isinstance(a, set) else tokens(a)), (b if isinstance(b, set) else tokens(b))
    if not ta or not tb:
        return 0.0
    inter = len(ta & tb)
    return inter / float(len(ta) + len(tb) - inter)


# ---------------------------------------------------------------------------
# headings and roles
# ---------------------------------------------------------------------------

_NUMBER_PREFIX = re.compile(
    r"^\s*(?:"
    r"(?P<num>(?:\d{1,2})(?:\.\d{1,2}){0,3})\.?\s+"
    r"|(?P<roman>[IVX]{1,5})\.\s+"
    r"|(?P<letter>[A-Z])\.\s+"
    r"|(?P<cn>[一二三四五六七八九十]{1,3})\s*[、.．]\s*"
    r")")


def split_heading_number(text: str):
    """'3.2 Training Details' -> ('3.2', 'Training Details')."""
    t = norm(text)
    m = _NUMBER_PREFIX.match(t)
    if not m:
        return "", t
    num = m.group("num") or m.group("roman") or m.group("letter") or m.group("cn") or ""
    return num.strip(), t[m.end():].strip()


ROLE_ORDER = [
    "front_matter", "abstract", "introduction", "related_work", "method",
    "experiments", "results", "discussion", "limitations", "conclusion",
    "appendix", "back_matter", "unknown",
]

CONTENT_ROLES = {"abstract", "introduction", "related_work", "method",
                 "experiments", "results", "discussion", "limitations",
                 "conclusion", "unknown"}

# (role, [patterns]); first match wins, so order is load-bearing.
ROLE_PATTERNS = [
    ("back_matter", [r"^references?\b", r"^bibliograph", r"^acknowledg",
                     r"参考文献", r"致谢", r"引用文献"]),
    ("appendix", [r"^appendix", r"^supplementary", r"^supplement\b",
                  r"^附录", r"^补充材料"]),
    ("abstract", [r"^abstract$", r"^摘\s*要$", r"^abstract\b"]),
    ("limitations", [r"limitation", r"局限", r"不足与展望", r"研究局限"]),
    ("conclusion", [r"^conclusions?\b", r"concluding remarks", r"^summary and",
                    r"conclusion and", r"^结论", r"^总结", r"^结语", r"展望"]),
    ("related_work", [r"related\s+work", r"prior\s+work", r"previous\s+work",
                      r"literature\s+review", r"^background\b", r"^preliminar",
                      r"相关工作", r"文献综述", r"研究现状", r"^背景", r"^预备知识"]),
    ("introduction", [r"introduction", r"^motivation\b",
                      r"^overview\b", r"引言", r"绪论", r"^概述"]),
    ("method", [r"method", r"approach", r"^models?$", r"framework",
                r"architecture", r"algorithm", r"formulation", r"^our\b",
                r"^design\b", r"^implementation", r"方法", r"模型", r"框架",
                r"算法", r"^设计", r"^实现"]),
    ("experiments", [r"experiment", r"^setup\b", r"^set-up\b", r"^data\b",
                     r"dataset", r"training", r"评估设置", r"实验设置",
                     r"实验", r"数据", r"训练"]),
    ("results", [r"result", r"evaluation", r"ablation", r"^analysis\b",
                 r"comparison", r"performance", r"variation", r"结果", r"评估",
                 r"分析", r"消融", r"对比", r"性能", r"变体"]),
    ("discussion", [r"discussion", r"^why\b", r"讨论", r"为什么"]),
]

_ROLE_RE = [(role, [re.compile(p, re.I) for p in pats]) for role, pats in ROLE_PATTERNS]

# body cues, used only when the heading says nothing
ROLE_BODY_CUES = {
    "method": [r"\bwe (?:propose|present|introduce|develop|design)\b",
               r"\bour (?:method|approach|model|framework)\b", r"我们提出", r"本文提出"],
    "experiments": [r"\bwe (?:train|fine-tune|evaluate|experiment)\b",
                    r"\b(?:learning rate|batch size|epochs?)\b", r"实验设置", r"超参"],
    "results": [r"\b(?:table|figure)\s+\d", r"\boutperform\b", r"\bimprov(?:e|es|ed|ement)\b",
                r"\b(?:achiev|obtain)(?:e|es|ed)?\s+(?:a|an|the)?\s*[\d.]+",
                r"提升", r"优于", r"结果"],
    "conclusion": [r"\bin conclusion\b", r"\bwe (?:conclude|have shown)\b", r"总结", r"综上"],
}


def classify_role(title: str, sample_text: str = ""):
    """Return (role, source, confidence).  Heading text is authoritative."""
    t = norm(title).lower()
    for role, pats in _ROLE_RE:
        for p in pats:
            if p.search(t):
                return role, "heading", 0.9
    if t in ("contents", "outline", "目录"):
        return "back_matter", "heading", 0.8
    # fall back to what the body actually does
    sample = (sample_text or "")[:2500]
    best, best_hits, second = None, 0, 0
    for role, cues in ROLE_BODY_CUES.items():
        hits = sum(len(re.findall(c, sample, re.I)) for c in cues)
        if hits > best_hits:
            best, second, best_hits = role, best_hits, hits
        elif hits > second:
            second = hits
    if best and best_hits >= 3 and best_hits >= second * 2:
        return best, "content", 0.5
    return "unknown", "default", 0.2


SLOTS = ["purpose", "method", "result", "conclusion"]

SLOT_LABEL = {
    "purpose": "研究目的 / 问题",
    "method": "方法 / 做法",
    "result": "结果 / 发现",
    "conclusion": "结论 / 判断",
    "conditions": "成立条件",
    "limitation": "局限",
    "future_work": "后续工作",
    "data": "数据 / 实验对象",
}

ROLE_SLOT_DEFAULTS = {
    "abstract": ["purpose", "method", "result", "conclusion"],
    "introduction": ["purpose", "method", "result", "conclusion"],
    "related_work": ["purpose", "method", "result", "conclusion"],
    "method": ["purpose", "method", "conditions", "result"],
    "experiments": ["purpose", "data", "method", "result"],
    "results": ["purpose", "result", "conclusion", "conditions"],
    "discussion": ["result", "conclusion", "conditions"],
    "limitations": ["limitation", "conditions", "future_work", "conclusion"],
    "conclusion": ["result", "conclusion", "future_work"],
    "unknown": ["purpose", "method", "result", "conclusion"],
    "front_matter": ["purpose"],
}

# Cue strength: a match contributes len(phrase)/12, capped, so long specific
# phrases beat short generic ones.  Patterns are searched with re.I.
CUES = {
    "purpose": [r"\bwe (?:aim|seek|address|study|investigate|examine|focus|ask|tackle|explore)",
                r"\bthis (?:paper|work|study)\b", r"\bour goal\b", r"\bthe goal\b",
                r"\bwe (?:consider|target)\b", r"\bthe (?:problem|task|question)\b",
                r"\bchalleng", r"\bdifficult", r"\bhowever\b", r"\byet\b",
                r"\bin this (?:paper|section|work)\b", r"\bmotivat",
                r"本文", r"我们", r"目的", r"旨在", r"研究问题", r"目标", r"挑战", r"难点"],
    "method": [r"\bwe (?:propose|present|introduce|develop|design|describe|use|employ|adopt|apply|build|construct|train|fine-tune)",
               r"\bour (?:method|approach|model|framework|algorithm|architecture|system)",
               r"\bconsists? of\b", r"\bcomposed of\b", r"\bwe first\b", r"\bwe then\b",
               r"\bimplement", r"\btrained? (?:on|with|using)\b",
               r"提出", r"采用", r"使用", r"方法", r"模型", r"构建", r"训练"],
    "result": [r"\b(?:outperform|improve|reduce|increase|achiev|obtain|gain|exceed)",
               r"\bresults? (?:show|indicate|suggest|demonstrate)",
               r"\bwe (?:find|found|observe|show|demonstrate)\b",
               r"\b(?:table|figure|fig\.|tab\.)\s*\d",
               r"\b(?:bleu|accuracy|f1|precision|recall|perplexity|auc|miou|psnr|wer|cer|map)\b",
               r"\bpercent\b", r"\bpoints?\b",
               r"结果", r"表明", r"提升", r"降低", r"达到", r"优于", r"显著"],
    "conclusion": [r"\bin conclusion\b", r"\bwe (?:conclude|have shown|demonstrate that)\b",
                   r"\bthis (?:suggests|implies|indicates)\b", r"\boverall\b",
                   r"\bthese results\b", r"\bwe believe\b",
                   r"综上", r"结论", r"因此", r"表明", r"我们认为"],
    "conditions": [r"\bunder (?:the )?(?:condition|assumption|setting)", r"\bassum",
                   r"\bprovided that\b", r"\brequires?\b", r"\bonly (?:if|when)\b",
                   r"\bdepend(?:s|ing)? on\b", r"\bwith (?:a |the )?(?:learning rate|batch size)",
                   r"\bwhen (?:the |trained|using|applied)", r"\bin our (?:setting|setup|experiments?)",
                   r"\bwe (?:assume|hypothesi[sz]e)\b",
                   r"前提", r"假设", r"条件", r"仅当", r"依赖于"],
    "limitation": [r"\blimitation", r"\bdrawback", r"\bshortcoming", r"\bweakness",
                   r"\bwe (?:do not|don't|cannot|can not|did not|leave)\b",
                   r"\bremains?\b", r"\bonly (?:a|one|two|single)\b",
                   r"\brestricted to\b", r"\bfail(?:s|ed)? to\b",
                   r"\bnot (?:addressed|considered|covered)\b",
                   r"局限", r"不足", r"无法", r"尚未", r"未能", r"仅限于", r"缺点"],
    "future_work": [r"\bfuture work\b", r"\bin the future\b", r"\bwe (?:plan|intend|hope)\b",
                    r"\bleft (?:for|to) future", r"\bnext step",
                    r"未来", r"后续", r"进一步研究", r"展望"],
    "data": [r"\bdataset", r"\bcorpus\b", r"\bbenchmark", r"\bdata ?set\b",
             r"\bwe (?:train|evaluate|test)\b", r"\btraining set\b", r"\btest set\b",
             r"\bsamples?\b", r"\bexamples?\b", r"数据集", r"语料", r"样本", r"测试集"],
}

CONTRIB_CUES = [r"\bour (?:main )?contributions?\b", r"\bwe (?:propose|introduce|present)\b",
                r"\bwe (?:show|demonstrate) that\b", r"\bto (?:the best of )?our knowledge\b",
                r"\bwe (?:make|provide)\b", r"贡献", r"创新", r"据我们所知"]

RQ_CUES = [r"\bwe (?:study|investigate|address|ask|examine|explore|focus on)\b",
           r"\bthis (?:paper|work|study) (?:studies|investigates|addresses|examines|asks)\b",
           r"\bthe (?:research |central )?question\b", r"\bwe seek to\b",
           r"\bhow (?:do|does|can|should)\b", r"\bwhether\b",
           r"研究问题", r"本文研究", r"旨在回答", r"我们研究"]

CONDITION_CUES = CUES["conditions"]
REPRO_CUES = [r"\bcode (?:is |will be )?(?:publicly )?available", r"\bgithub\b",
              r"\bwe (?:will )?release\b", r"\bopen[- ]source", r"\bappendix\b.{0,40}\bdetails\b",
              r"开源", r"代码(?:已)?公开"]

BASELINE_CUES = [r"\bbaselines?\b", r"\bcompared? (?:with|to|against)\b",
                 r"\bstate[- ]of[- ]the[- ]art\b", r"\bcompetitive\b", r"基线", r"对比模型"]

# ---------------------------------------------------------------------------
# entities
# ---------------------------------------------------------------------------

_MONTHS = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"

DATASET_RE = re.compile(
    r"\b(?:WMT[\s-]?\d{2,4}|IWSLT[\s-]?\d{2,4}|SST-?\d|IMDb|ImageNet|CIFAR-?10|CIFAR-?100|"
    r"MNIST|COCO|SQuAD(?:[\s-]?2\.0)?|GLUE|SuperGLUE|WikiText(?:-?\d+)?|Penn Treebank|PTB|"
    r"CoNLL(?:-\d{4})?|MS ?MARCO|Natural Questions|TriviaQA|BookCorpus|Common ?Crawl|C4|"
    r"OpenWebText|The Pile|LAION-?\w*|LibriSpeech|Switchboard|AMASS|Kinetics-?\d*|"
    r"Cityscapes|ADE20K|VQA(?:-?v?2)?|MMLU|GSM8K|HumanEval|HellaSwag|"
    r"WikiHop|HotpotQA|BEIR|MTEB|LAMBADA|Wiki-40B|CC-100|mC4|XNLI|XSUM|CNN/DailyMail)\b",
    re.I)
_GENERIC_DATASET_RE = re.compile(
    r"(?:(?:the|our|a)\s+)?([A-Z][\w\-]*(?:\s+[A-Z][\w\-]*){0,4})\s+"
    r"(?:dataset|corpus|benchmark|data ?set|task)\b")
_CN_DATASET_RE = re.compile(r"([\u4e00-\u9fffA-Za-z0-9\-]{2,20})(?:数据集|语料库|测试集|基准)")

METRIC_RE = re.compile(
    r"\b(?:BLEU(?:-[1-4])?|chrF(?:\+\+)?|ROUGE(?:-[1-9L])?|METEOR|TER|COMET|"
    r"perplexity|PPL|accuracy|precision|recall|F1(?:-score)?|micro-F1|macro-F1|"
    r"mAP|AP\d{2}|mIoU|IoU|PSNR|SSIM|AUC|ROC|WER|CER|"
    r"top-1|top-5|exact match|EM|bits per byte|BPC|BLEURT|BERTScore|"
    r"pass@\d+|Elo|win rate|准确率|精确率|召回率|F1值)\b", re.I)

HP_RE = re.compile(
    r"\b(?:learning rate|batch size|warmup|warm-up|dropout|Adam(?:W)?|weight decay|"
    r"beam size|beams?|epochs?|layers?|heads?|hidden (?:size|dimension)|"
    r"embedding (?:size|dimension)|d_model|d_ff|label smoothing|gradient clipping|"
    r"max(?:imum)? (?:length|tokens)|temperature|top-p|top-k)\b", re.I)

_ABBR_A = re.compile(
    r"([A-Z][A-Za-z0-9\-]+(?:\s+(?:[A-Z][A-Za-z0-9\-]+|[a-z]{2,4}|of|for|and|the)){1,6})"
    r"\s*\(([A-Z][A-Z0-9\-]{1,9})\)")
_ABBR_B = re.compile(
    r"\b([A-Z][A-Z0-9\-]{1,9})\s*\(([A-Za-z][A-Za-z0-9\-\s]{3,60})\)")
_ABBR_CN = re.compile(r"([\u4e00-\u9fffA-Za-z0-9\-]{2,20})\s*[（(]\s*([A-Z][A-Z0-9\-]{1,9})\s*[)）]")

_DEF_EN = [
    re.compile(r"\b(?:we|I)\s+(?:define|term|call|denote)\s+([A-Za-z][\w\-\s]{1,48}?)\s+as\s+(.{6,240}?)(?:[.;]|$)", re.I),
    re.compile(r"\b([A-Za-z][\w\-]{1,40}?)\s+(?:refers? to|is defined as|is denoted as|denotes|is called)\s+(.{6,240}?)(?:[.;]|$)", re.I),
    re.compile(r"\bwe\s+(?:refer to)\s+(.{3,80}?)\s+as\s+([A-Za-z][\w\-]{1,40})", re.I),
]
_DEF_CN = [
    re.compile(r"([\u4e00-\u9fffA-Za-z0-9\-]{2,24}?)\s*(?:是指|指的是|定义为|被称为|即为|称为)\s*(.{4,160}?)(?:[。；]|$)"),
]
_VAR_WHERE = re.compile(
    r"\bwhere\s+([A-Za-z][A-Za-z0-9_\\{}^]{0,20})\s+(?:is|are|denotes|represents|indicates)\s+(.{4,180}?)(?:[.;]|$)", re.I)


def cue_score(text: str, patterns) -> float:
    """Sum of capped phrase hits, so one long specific cue can win alone."""
    if not text:
        return 0.0
    score = 0.0
    low = text
    for p in patterns:
        for m in re.finditer(p, low, re.I):
            phrase = m.group(0)
            score += min(1.6, max(0.5, len(phrase) / 14.0))
            if score > 6.0:      # a sentence that is all cue words is a stub
                return 6.0
    return score


def sentence_kind(sentence: str) -> str:
    """A cheap label used to colour the worksheet and to filter key points."""
    if re.search(r"\d", sentence) and METRIC_RE.search(sentence):
        return "number"
    if CUES["limitation"] and cue_score(sentence, CUES["limitation"]) >= 1.0:
        return "limitation"
    if cue_score(sentence, CONTRIB_CUES) >= 1.0:
        return "contribution"
    if DATASET_RE.search(sentence) or _CN_DATASET_RE.search(sentence):
        return "data"
    if _DEF_EN[0].search(sentence) or _DEF_CN[0].search(sentence):
        return "definition"
    if cue_score(sentence, CUES["method"]) >= 1.2:
        return "method"
    return "claim"

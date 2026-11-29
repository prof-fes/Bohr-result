#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""polish_guard.py — 学术润色的守恒门（conservation gate）。

只依赖 Python 标准库（3.8+）。子命令：

  scan      --text FILE                     扫描受保护对象与限定强度分布
  compare   --original A --revised B        比对原文/改文，报告越界改动
            [--result result.json]          已声明的 hedge_changes 可豁免对应告警
            [--json-out FILE]
  check     --result result.json            校验交付契约（字段、逐句记录、契约覆盖）
            [--case case.json] [--json-out FILE]
  selftest  [--json-out FILE]               跑内置不变量（正例 + 反例）
  demo      [--out DIR]                     对 examples/minimal 跑 compare + check

退出码：0 = 通过 / 无硬违规；1 = 有硬违规或校验失败；2 = 用法错误。
"""

import argparse
import difflib
import json
import os
import re
import sys
from collections import Counter

VERSION = "1.1.0"

# --------------------------------------------------------------------------
# 1. 分句
# --------------------------------------------------------------------------

_ABBR_TAIL = re.compile(
    r"(?:\bet\s+al|\be\.g|\bi\.e|\bvs|\bFig|\bFigs|\bEq|\bEqs|\bNo|\bDr|\bProf"
    r"|\bapprox|\bcf|\bal|\bRef|\bRefs|\bTab)\.$",
    re.I,
)
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"“(\[])|(?<=[。！？；])(?=\S)")


def _strip_structure(text):
    """去掉标题行与表格行：它们属于结构，不参与逐句润色。"""
    keep = []
    for line in text.split("\n"):
        if re.match(r"^\s{0,3}#{1,6}\s", line):
            continue
        if re.match(r"^\s*\|", line):
            continue
        keep.append(line)
    return "\n".join(keep)


def split_sentences(text):
    """把文本切成句子。空行视为块边界；不切公式内部（粗略保护）。"""
    text = _strip_structure((text or "").replace("\r\n", "\n").replace("\r", "\n")).strip()
    text = re.sub(r"(?<=\d)\.\s+(?=\d)", ".", text)  # "0. 03" 不是句界
    if not text:
        return []
    out = []
    for block in re.split(r"\n\s*\n", text):
        block = block.strip()
        if not block:
            continue
        # 行内公式先替换成占位，避免 "$a. b$" 被切开
        holds = []

        def _hold(m):
            holds.append(m.group(0))
            return "\x00%d\x00" % (len(holds) - 1)

        masked = re.sub(r"\$\$.+?\$\$|\$[^$\n]+?\$", _hold, block, flags=re.S)
        for chunk in _SENT_SPLIT.split(masked):
            chunk = chunk.strip()
            if not chunk:
                continue
            if out and _ABBR_TAIL.search(out[-1]):
                out[-1] = out[-1] + " " + chunk
            else:
                out.append(chunk)
    restored = []
    for s in out:
        s = re.sub(r"\x00(\d+)\x00", lambda m: holds[int(m.group(1))], s)
        restored.append(s.strip())
    return [s for s in restored if s]


# --------------------------------------------------------------------------
# 2. 受保护对象（locked tokens）
# --------------------------------------------------------------------------

_NUM = re.compile(r"(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?(?:[eE][-+]?\d+)?(?:[%‰])?")
_UNIT = re.compile(
    r"(?:%|‰|°C|°|kg|mg|μg|µg|ng|pg|g|mL|ml|μL|µL|uL|L|mM|μM|µM|nM|M|nm|μm|µm|um"
    r"|mm|cm|km|m|ms|μs|µs|ns|s|min|h|Hz|kHz|MHz|GHz|Pa|kPa|MPa|GPa|eV|keV|MeV"
    r"|GeV|TeV|Da|kDa|bp|kb|Mb|Gb|rpm|rcf|mol|mmol|μmol|µmol|wt%|vol%|at%)"
)
_CITE_BRACKET = re.compile(r"\[\s*\d+(?:\s*[-,–]\s*\d+)*\s*\]")
_CITE_AUTHOR = re.compile(
    r"\(\s*[A-Z][A-Za-z\-\'’]+(?:\s+(?:et\s+al\.?|and\s+[A-Z][A-Za-z\-\'’]+))?"
    r"\s*,?\s*\d{4}[a-z]?\s*\)"
)
_CITE_DOI = re.compile(r"\b(?:doi|DOI)\s*:?\s*10\.\d{4,9}/\S+")
_CITE_ARXIV = re.compile(r"\barXiv\s*:\s*\d{4}\.\d{4,5}", re.I)
_REF = re.compile(
    r"\b(?:Fig(?:ure)?s?|Tables?|Eqs?\.?|Equations?|Sections?|Secs?\.?|Appendix"
    r"|Appendices|Supplementary(?:\s+(?:Fig(?:ure)?|Table))?)\s*[A-Z]?\.?\s*\d+[A-Za-z]?"
    r"(?:\s*\([a-z]\))?"
    r"|\b(?:图|表|式|附录|补充图|补充表)\s*\d+(?:\.\d+)*"
)
_FORMULA = [
    re.compile(r"\$\$.+?\$\$", re.S),
    re.compile(r"\$[^$\n]+?\$"),
    re.compile(r"\\\(.+?\\\)", re.S),
    re.compile(r"\\\[.+?\\\]", re.S),
    re.compile(r"\\begin\{([A-Za-z*]+)\}.*?\\end\{\1\}", re.S),
]
_ABBR = re.compile(r"\b[A-Z]{2,6}\b")

_NEG_EN = re.compile(
    r"\b(?:not|no|none|never|neither|nor|without|except|excluding|unless|cannot"
    r"|can't|don't|doesn't|didn't|isn't|aren't|wasn't|weren't|won't|wouldn't"
    r"|shouldn't|couldn't|fails?\s+to|lack(?:s|ed)?\s+of|absence\s+of)\b",
    re.I,
)
_NEG_ZH = re.compile(
    r"(?:不(?!仅|但|论|管)|未|无|非(?!常|但|仅|独)|没有|并未|并非|不能|无法|除了|除非|除外|缺乏)"
)
_QUANT = [
    (re.compile(r"\b(?:all|every|each|any)\b", re.I), "all"),
    (re.compile(r"\b(?:most|majority|the\s+majority)\b", re.I), "most"),
    (re.compile(r"\b(?:many|several)\b", re.I), "many"),
    (re.compile(r"\b(?:some|a\s+few|few|a\s+subset)\b", re.I), "some"),
    (re.compile(r"\b(?:none|no)\b", re.I), "none"),
    (re.compile(r"\bat\s+least\b", re.I), "at_least"),
    (re.compile(r"\bat\s+most\b|\bup\s+to\b", re.I), "at_most"),
    (re.compile(r"\b(?:more\s+than|less\s+than)\b", re.I), "comparative"),
    (re.compile(r"(?:所有|全部|每一个|任一)"), "all"),
    (re.compile(r"(?:大多数|多数|绝大部分)"), "most"),
    (re.compile(r"(?:一些|部分|若干)"), "some"),
    (re.compile(r"(?:少数|极少数)"), "few"),
    (re.compile(r"(?:至少)"), "at_least"),
    (re.compile(r"(?:至多|不超过|最多)"), "at_most"),
]

_HEDGE = [
    (5, re.compile(
        r"\b(?:prove[sd]?|proving|demonstrate[sd]?|establish(?:es|ed)?|necessarily"
        r"|always|impossible|cannot|confirms?|surely|certainly|undoubtedly"
        r"|definitely|clearly)\b", re.I)),
    (4, re.compile(
        r"\b(?:show(?:s|ed|n)?|indicate[sd]?|reveal(?:s|ed)?|significantly"
        r"|strongly\s+support(?:s|ed)?|consistently)\b", re.I)),
    (3, re.compile(
        r"\b(?:suggest(?:s|ed)?|support(?:s|ed)?|is\s+associated\s+with"
        r"|is\s+correlated\s+with|correlates?\s+with|tend(?:s|ed)?\s+to"
        r"|is\s+generally\s+(?:thought|believed))\b", re.I)),
    (2, re.compile(
        r"\b(?:may|might|could|appear(?:s|ed)?\s+to|seem(?:s|ed)?\s+to"
        r"|plausibly|possibly|potentially|is\s+likely\s+to)\b", re.I)),
    (1, re.compile(
        r"\b(?:remains?\s+unclear|warrants?\s+further\s+study|preliminary"
        r"|has\s+not\s+been\s+established|is\s+not\s+yet\s+known)\b", re.I)),
    (5, re.compile(r"(?:证明了|证实了|证实|必然|总是|恒为|不可能|一定能|一定会|必定)")),
    (4, re.compile(r"(?:表明|显示|说明|意味着|揭示了|显著|强烈支持|一致地)")),
    (3, re.compile(r"(?:提示|支持|与.{0,12}?相关|倾向于|一般认为)")),
    (2, re.compile(r"(?:可能|似乎|或许|大概|有望)")),
    (1, re.compile(r"(?:尚不清楚|有待研究|初步|尚无定论|需要进一步)")),
]

HEDGE_LABEL = {
    5: "strong claim（强断言）",
    4: "evidence-based claim（较强）",
    3: "tentative / associative（中等）",
    2: "possibility（较弱）",
    1: "open / unknown（最弱）",
}


def _norm_num(s):
    s = s.replace(",", "")
    s = s.rstrip(".")
    if s.startswith("+"):
        s = s[1:]
    return s


def locked_tokens(text):
    """返回受保护对象的规范化多重集。"""
    t = re.sub(r"(?<=\d)\.\s+(?=\d)", ".", text or "")
    nums = []
    for m in _NUM.finditer(t):
        val = _norm_num(m.group(0))
        rest = t[m.end():m.end() + 3]
        um = _UNIT.match(rest.lstrip()) if rest.strip() else None
        unit = um.group(0) if um else ""
        nums.append(val + (" " + unit if unit else ""))
    tokens = {
        "number": nums,
        "citation": [
            re.sub(r"\s+", "", m.group(0)).lower()
            for rx in (_CITE_BRACKET, _CITE_AUTHOR, _CITE_DOI, _CITE_ARXIV)
            for m in rx.finditer(t)
        ],
        "figure": [_canon_ref(m.group(0)) for m in _REF.finditer(t)],
        "formula": [
            re.sub(r"\s+", "", m.group(0))
            for rx in _FORMULA
            for m in rx.finditer(t)
        ],
        "abbreviation": sorted({m.group(0) for m in _ABBR.finditer(t)}),
    }
    return tokens


def _canon_ref(s):
    s = s.lower()
    s = re.sub(r"[\s.]+", "", s)
    s = s.replace("figure", "fig").replace("figs", "fig").replace("fig", "fig")
    s = s.replace("tables", "table").replace("tab", "table")
    s = s.replace("equations", "eq").replace("equation", "eq").replace("eqs", "eq")
    s = s.replace("sections", "section").replace("secs", "section").replace("sec", "section")
    s = s.replace("图", "fig").replace("表", "table").replace("式", "eq")
    return s


def hedge_level(text):
    """返回句子的主张强度 (level, markers)。无标记视为 0（未加限定的事实陈述）。"""
    best = 0
    marks = []
    for lv, rx in _HEDGE:
        for m in rx.finditer(text):
            marks.append(m.group(0))
            if lv > best:
                best = lv
    return best, marks


def negation_count(text):
    return len(_NEG_EN.findall(text)) + len(_NEG_ZH.findall(text))


def quantifier_cats(text):
    cats = set()
    for rx, name in _QUANT:
        if rx.search(text):
            cats.add(name)
    return cats


# --------------------------------------------------------------------------
# 3. 句对齐
# --------------------------------------------------------------------------

def _words(s):
    return tuple(re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff]", s.lower()))


def align_sentences(orig, rev):
    sm = difflib.SequenceMatcher(None, [_words(a) for a in orig], [_words(b) for b in rev], autojunk=False)
    pairs = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                pairs.append((i1 + k, j1 + k, "same"))
        elif tag == "replace":
            n = min(i2 - i1, j2 - j1)
            for k in range(n):
                pairs.append((i1 + k, j1 + k, "edit"))
            for k in range(n, i2 - i1):
                pairs.append((i1 + k, None, "removed"))
            for k in range(n, j2 - j1):
                pairs.append((None, j1 + k, "added"))
        elif tag == "delete":
            for k in range(i2 - i1):
                pairs.append((i1 + k, None, "removed"))
        else:
            for k in range(j2 - j1):
                pairs.append((None, j1 + k, "added"))
    return pairs


# --------------------------------------------------------------------------
# 4. compare
# --------------------------------------------------------------------------

def _multiset_diff(a, b):
    ca, cb = Counter(a), Counter(b)
    return list((ca - cb).elements()), list((cb - ca).elements())


def _declared_hedge_locations(result):
    locs = set()
    if not isinstance(result, dict):
        return locs
    for item in result.get("hedge_changes") or []:
        loc = str(item.get("location", "")).strip()
        for m in re.finditer(r"(?:^|[^A-Za-z])(?:S|s|sent\.?|句)\s*(\d+)", loc):
            locs.add(int(m.group(1)))
        m = re.fullmatch(r"(\d+)", loc)
        if m:
            locs.add(int(m.group(1)))
    return locs


def compare_texts(original, revised, result=None):
    o_sents = split_sentences(original)
    r_sents = split_sentences(revised)
    violations = []
    declared = _declared_hedge_locations(result)

    o_locked = locked_tokens(original)
    r_locked = locked_tokens(revised)
    kind_label = {
        "number": "数值或单位改变",
        "citation": "引用编号/文献指向改变",
        "figure": "图表/公式/章节指向改变",
        "formula": "公式内容改变",
    }
    for kind in ("number", "citation", "figure", "formula"):
        missing, added = _multiset_diff(o_locked[kind], r_locked[kind])
        for tok in missing[:12]:
            violations.append({
                "kind": kind + "_missing",
                "severity": "hard",
                "detail": "%s：原文有、改文没有 → %r" % (kind_label[kind], tok),
            })
        for tok in added[:12]:
            violations.append({
                "kind": kind + "_added",
                "severity": "hard",
                "detail": "%s：改文新增、原文没有 → %r" % (kind_label[kind], tok),
            })

    for i, j, tag in align_sentences(o_sents, r_sents):
        if tag == "removed":
            violations.append({
                "kind": "sentence_removed",
                "severity": "hard",
                "sentence": i + 1,
                "original": o_sents[i],
                "detail": "原句被删除，润色不应删句",
            })
            continue
        if tag == "added":
            violations.append({
                "kind": "sentence_added",
                "severity": "warn",
                "sentence": j + 1,
                "revised": r_sents[j],
                "detail": "改文新增句子；需确认不是新增材料外事实",
            })
            continue
        a, b = o_sents[i], r_sents[j]
        la, ma = hedge_level(a)
        lb, mb = hedge_level(b)
        if lb > la and la > 0:
            if (i + 1) not in declared:
                violations.append({
                    "kind": "hedge_up",
                    "severity": "hard",
                    "sentence": i + 1,
                    "original": a,
                    "revised": b,
                    "detail": "主张强度被加强：%s → %s（%r → %r）" % (
                        HEDGE_LABEL.get(la, la), HEDGE_LABEL.get(lb, lb), ma, mb),
                })
        elif lb < la:
            if (i + 1) not in declared:
                violations.append({
                    "kind": "hedge_down",
                    "severity": "hard",
                    "sentence": i + 1,
                    "original": a,
                    "revised": b,
                    "detail": "主张强度被削弱：%s → %s（%r → %r），需在 hedge_changes 声明" % (
                        HEDGE_LABEL.get(la, la), HEDGE_LABEL.get(lb, lb), ma, mb),
                })
        if negation_count(a) != negation_count(b):
            violations.append({
                "kind": "negation_changed",
                "severity": "hard",
                "sentence": i + 1,
                "original": a,
                "revised": b,
                "detail": "否定词数量改变：%d → %d" % (negation_count(a), negation_count(b)),
            })
        qa, qb = quantifier_cats(a), quantifier_cats(b)
        if qa != qb and (qa or qb):
            violations.append({
                "kind": "quantifier_changed",
                "severity": "hard",
                "sentence": i + 1,
                "original": a,
                "revised": b,
                "detail": "量词范围改变：%s → %s" % (sorted(qa), sorted(qb)),
            })

    hard = [v for v in violations if v["severity"] == "hard"]
    return {
        "status": "violations" if hard else "ok",
        "stats": {
            "sentences_original": len(o_sents),
            "sentences_revised": len(r_sents),
            "locked_original": {k: len(v) for k, v in o_locked.items()},
            "locked_revised": {k: len(v) for k, v in r_locked.items()},
            "changed_sentences": sum(1 for _, _, t in align_sentences(o_sents, r_sents) if t == "edit"),
            "declared_hedge_sentences": sorted(declared),
            "violations_hard": len(hard),
            "violations_warn": len(violations) - len(hard),
        },
        "violations": violations,
    }


# --------------------------------------------------------------------------
# 5. check（交付契约）
# --------------------------------------------------------------------------

EDIT_TYPES = {
    "grammar", "usage", "register", "terminology", "clarity", "format",
    "consistency", "no-change",
}
REQUIRED_FIELDS = ["case_id", "status", "polished_text", "edits", "uncertainties"]


def validate_schema(value, schema, path="$"):
    """极简 JSON Schema 校验：type / required / properties / items / enum / minLength / range。"""
    errors = []
    if not isinstance(schema, dict):
        return errors
    t = schema.get("type")
    if t == "object":
        if not isinstance(value, dict):
            return ["%s: 应为 object" % path]
        for req in schema.get("required", []):
            if req not in value:
                errors.append("%s: 缺少必填字段 %s" % (path, req))
        for key, sub in (schema.get("properties") or {}).items():
            if key in value:
                errors.extend(validate_schema(value[key], sub, "%s.%s" % (path, key)))
    elif t == "array":
        if not isinstance(value, list):
            return ["%s: 应为 array" % path]
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for i, item in enumerate(value):
                errors.extend(validate_schema(item, item_schema, "%s[%d]" % (path, i)))
    elif t == "string":
        if not isinstance(value, str):
            errors.append("%s: 应为 string" % path)
        else:
            if len(value) < int(schema.get("minLength", 0)):
                errors.append("%s: 长度小于 minLength" % path)
            if "enum" in schema and value not in schema["enum"]:
                errors.append("%s: %r 不在 enum 内" % (path, value))
    elif t == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            errors.append("%s: 应为 integer" % path)
        else:
            if "minimum" in schema and value < schema["minimum"]:
                errors.append("%s: 小于 minimum" % path)
            if "maximum" in schema and value > schema["maximum"]:
                errors.append("%s: 大于 maximum" % path)
    elif t == "boolean":
        if not isinstance(value, bool):
            errors.append("%s: 应为 boolean" % path)
    return errors


def check_result(result, case=None, schema=None):
    problems = []
    if not isinstance(result, dict):
        return {"status": "failed", "problems": ["result 不是 JSON 对象"]}

    for f in REQUIRED_FIELDS:
        if f not in result:
            problems.append("缺少必需字段：%s" % f)

    status = result.get("status")
    if status not in ("ok", "partial", "failed"):
        problems.append("status 必须是 ok / partial / failed，当前 %r" % status)
    if status in ("ok", "partial") and not str(result.get("polished_text") or "").strip():
        problems.append("status=%s 但 polished_text 为空" % status)
    if status in ("partial", "failed") and not str(result.get("status_reason") or "").strip():
        problems.append("status=%s 但未写 status_reason" % status)

    edits = result.get("edits")
    if not isinstance(edits, list):
        problems.append("edits 必须是数组")
        edits = []
    for n, e in enumerate(edits, 1):
        if not isinstance(e, dict):
            problems.append("edits[%d] 不是对象" % n)
            continue
        for f in ("location", "original", "revised", "type", "reason"):
            if f not in e or e[f] in (None, ""):
                problems.append("edits[%d] 缺少 %s" % (n, f))
        t = e.get("type")
        if t and t not in EDIT_TYPES:
            problems.append("edits[%d] 的 type=%r 不在允许集合内" % (n, t))
        if t == "no-change" and e.get("original") != e.get("revised"):
            problems.append("edits[%d] 标为 no-change 但 original != revised" % n)
        if t and t != "no-change" and e.get("original") == e.get("revised"):
            problems.append("edits[%d] 标为 %s 但原文与改文相同" % (n, t))

    if status == "ok":
        text = str(result.get("polished_text") or "")
        if edits and not any(e.get("type") != "no-change" for e in edits) and text.strip():
            # 全文无改动是可接受的（幂等），但必须在 uncertainties/说明里讲清楚
            pass

    if case and isinstance(case, dict):
        cid = case.get("case_id")
        if cid is not None and str(result.get("case_id")) != str(cid):
            problems.append("case_id 与 case.json 不一致：%r vs %r" % (result.get("case_id"), cid))
        contract = case.get("output_contract")
        if isinstance(contract, dict):
            for key in contract:
                if key not in result and key not in (result.get("contract") or {}):
                    problems.append("output_contract 声明的字段未交付：%s" % key)

    if not isinstance(result.get("uncertainties"), list):
        problems.append("uncertainties 必须是数组（无内容也要给空数组）")

    if isinstance(schema, dict):
        problems.extend(validate_schema(result, schema))

    return {"status": "ok" if not problems else "failed", "problems": problems}


# --------------------------------------------------------------------------
# 6. selftest
# --------------------------------------------------------------------------

SELFTEST_CASES = [
    # (名称, 原文, 改文, 期望状态, 期望命中的 kind)
    ("数字被改", "The error rate was 3.5%.", "The error rate was 3.8%.", "violations", "number_missing"),
    ("单位被改", "The sample weighed 12 mg.", "The sample weighed 12 g.", "violations", "number_missing"),
    ("引用被删", "This was shown before [12].", "This was shown before.", "violations", "citation_missing"),
    ("图表指向被改", "See Fig. 2 for details.", "See Fig. 3 for details.", "violations", "figure_missing"),
    ("公式被改", "We minimise $L = a + b$.", "We minimise $L = a - b$.", "violations", "formula_missing"),
    ("强度升级", "The data suggest a trend.", "The data demonstrate a trend.", "violations", "hedge_up"),
    ("强度降级", "The data show a trend.", "The data suggest a trend.", "violations", "hedge_down"),
    ("否定丢失", "The method is not suitable for large graphs.", "The method is suitable for large graphs.", "violations", "negation_changed"),
    ("量词放宽", "Some samples failed.", "All samples failed.", "violations", "quantifier_changed"),
    ("中文强度升级", "结果提示该模块可能有效。", "结果证明该模块必然有效。", "violations", "hedge_up"),
    ("中文数字被改", "准确率达到 92.4%。", "准确率达到 95.4%。", "violations", "number_missing"),
    ("纯语法修正", "The results suggests that the method are effective.",
     "The results suggest that the method is effective.", "ok", None),
    ("标点格式修正", "The error rate was 0. 03.", "The error rate was 0.03.", "ok", None),
    ("术语首现展开", "We trained with SGD. SGD converged quickly.",
     "We trained with stochastic gradient descent (SGD). SGD converged quickly.", "ok", None),
    ("原样不动（幂等）", "The data may indicate a trend.", "The data may indicate a trend.", "ok", None),
    ("引号内改写不误报", "We report a “state of the art” result.",
     "We report a “state-of-the-art” result.", "ok", None),
]


def run_selftest():
    results = []
    for name, a, b, want, kind in SELFTEST_CASES:
        rep = compare_texts(a, b)
        got = rep["status"]
        ok = got == want
        if ok and kind:
            ok = any(v["kind"] == kind for v in rep["violations"])
        results.append({
            "name": name, "expected": want, "got": got,
            "expected_kind": kind,
            "kinds": [v["kind"] for v in rep["violations"]],
            "pass": ok,
        })

    # 契约校验的正反例
    good = {
        "case_id": "demo", "status": "ok", "polished_text": "A b c.",
        "edits": [{"location": "S1", "original": "A b c.", "revised": "A b c.",
                   "type": "no-change", "reason": "无错误"}],
        "uncertainties": [],
    }
    cases = [
        ("契约完整", good, {"case_id": "demo"}, True),
        ("契约缺 case_id", {k: v for k, v in good.items() if k != "case_id"}, None, False),
        ("edit 缺 reason", {**good, "edits": [{k: v for k, v in good["edits"][0].items() if k != "reason"}]}, None, False),
        ("契约字段未交付", good, {"case_id": "demo", "output_contract": {"glossary": "x"}}, False),
        ("非法 status", {**good, "status": "success"}, None, False),
    ]
    for name, res, case, want_ok in cases:
        rep = check_result(res, case)
        ok = (rep["status"] == "ok") == want_ok
        results.append({"name": name, "expected": "ok" if want_ok else "failed",
                        "got": rep["status"], "pass": ok})

    passed = sum(1 for r in results if r["pass"])
    return {"status": "ok" if passed == len(results) else "failed",
            "passed": passed, "total": len(results), "cases": results}


# --------------------------------------------------------------------------
# 7. CLI
# --------------------------------------------------------------------------

def _read(path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return fh.read()


def _repo_root():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def cmd_scan(args):
    text = _read(args.text)
    sents = split_sentences(text)
    locked = locked_tokens(text)
    levels = Counter()
    for s in sents:
        lv, _ = hedge_level(s)
        levels[lv] += 1
    out = {
        "file": args.text,
        "sentences": len(sents),
        "locked": {k: len(v) for k, v in locked.items()},
        "hedge_levels": {str(k): v for k, v in sorted(levels.items())},
        "sentence_list": [{"id": "S%d" % (i + 1), "level": hedge_level(s)[0], "text": s}
                          for i, s in enumerate(sents)],
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_compare(args):
    result = None
    if args.result:
        result = json.loads(_read(args.result))
    rep = compare_texts(_read(args.original), _read(args.revised), result)
    rep["original"] = args.original
    rep["revised"] = args.revised
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    print(text)
    return 0 if rep["status"] == "ok" else 1


def cmd_check(args):
    result = json.loads(_read(args.result))
    case = json.loads(_read(args.case)) if args.case else None
    schema = json.loads(_read(args.schema)) if getattr(args, "schema", None) else None
    rep = check_result(result, case, schema)
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    print(text)
    return 0 if rep["status"] == "ok" else 1


def cmd_selftest(args):
    rep = run_selftest()
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    print(text)
    return 0 if rep["status"] == "ok" else 1


def cmd_demo(args):
    root = _repo_root()
    base = os.path.join(root, "examples", "minimal")
    out_dir = args.out or os.path.join(root, "results")
    os.makedirs(out_dir, exist_ok=True)
    orig = _read(os.path.join(base, "input.md"))
    rev = _read(os.path.join(base, "polished.md"))
    res = json.loads(_read(os.path.join(base, "result.json")))
    case = json.loads(_read(os.path.join(base, "case.json")))
    cmp_rep = compare_texts(orig, rev, res)
    chk_rep = check_result(res, case)
    payload = {
        "example": "examples/minimal（合成输入，非评测案例）",
        "compare": cmp_rep,
        "check": chk_rep,
        "status": "ok" if (cmp_rep["status"] == "ok" and chk_rep["status"] == "ok") else "failed",
    }
    path = os.path.join(out_dir, "validation.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    print(json.dumps({"status": payload["status"], "out": path}, ensure_ascii=False))
    return 0 if payload["status"] == "ok" else 1


def main(argv=None):
    p = argparse.ArgumentParser(prog="polish_guard", description="学术润色守恒门")
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("scan", help="扫描受保护对象")
    s.add_argument("--text", required=True)
    s.set_defaults(fn=cmd_scan)

    s = sub.add_parser("compare", help="比对原文与改文")
    s.add_argument("--original", required=True)
    s.add_argument("--revised", required=True)
    s.add_argument("--result")
    s.add_argument("--json-out")
    s.set_defaults(fn=cmd_compare)

    s = sub.add_parser("check", help="校验 result.json 契约")
    s.add_argument("--result", required=True)
    s.add_argument("--case")
    s.add_argument("--schema", help="JSON Schema 路径（可选）")
    s.add_argument("--json-out")
    s.set_defaults(fn=cmd_check)

    s = sub.add_parser("selftest", help="内置不变量")
    s.add_argument("--json-out")
    s.set_defaults(fn=cmd_selftest)

    s = sub.add_parser("demo", help="跑 examples/minimal")
    s.add_argument("--out")
    s.set_defaults(fn=cmd_demo)

    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())

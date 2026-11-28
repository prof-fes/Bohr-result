"""Self-test: generated fixtures, positive runs, and deliberate failures.

The point of this file is not coverage for its own sake.  Each fixture is a case
the skill should be able to tell apart from the others, and each *negative* check
tampers with a good run to prove the verifier would have caught it.  A skill that
cannot fail loudly on a broken deliverable is not a skill, it is a template.

Run: ``python3 scripts/introforge.py selftest --out /tmp/selftest``
"""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

from . import pipeline
from . import textutil as T
from . import verify as verify_mod

PAPER_EN = """# Sparse-Routed Mixture-of-Experts Transformers for Long-Document Summarisation

## Abstract

Long-document summarisation is limited by the quadratic cost of attention, which makes
sequence lengths beyond roughly eight thousand tokens impractical on a single device.
We present SparseRoute, a mixture-of-experts Transformer that routes each token to a
small subset of experts and therefore keeps the per-token compute roughly constant.

## 1 Introduction

Transformer summarisers attend to every pair of tokens, so the cost of encoding a
document grows quadratically with its length. This quadratic term is the reason
practical systems cap the input at a few thousand tokens, dropping the remainder of the
document before the model ever sees it. Retrieval-based pipelines take the opposite
route and keep the encoder short, at the price of a separate retriever whose recall
bounds the quality of the final summary. Both families therefore trade coverage of the
document against the cost of encoding it, and neither reports how much of the document
their summaries actually cover.

Our contributions are: (1) a sparse routing layer that keeps per-token compute constant
as document length grows; (2) an auxiliary balancing loss that prevents expert collapse
on long inputs; (3) an evaluation on three long-document summarisation benchmarks that
reports both summary quality and inference latency.

## 2 Related Work

### 2.1 Efficient attention

Efficient attention methods reduce the cost of the attention matrix, either by
restricting each token to a fixed window [1], by approximating the softmax with random
features [2], or by learning a low-rank projection of the key and value matrices [3].
These methods lower the cost of the encoder but leave the number of parameters fixed, so
the model still has to represent every domain with the same weights, which limits the
scope of application to a single dataset.

### 2.2 Retrieval-augmented summarisation

Retrieval-augmented systems select a small set of sentences with a dense retriever and
summarise only those sentences [4, 5]. Retrieve-then-summarise pipelines make the encoder
cost independent of document length, but the retriever is trained on a different
objective and its recall bounds the summary, so these pipelines report only partial
coverage of the document.

### 2.3 Mixture-of-experts models

Sparse mixture-of-experts layers increase model capacity without increasing per-token
compute [6, 7]. Both Switch Transformer [6] and GShard [7] report that routing collapses
without a balancing term, and both evaluate on translation rather than summarisation, so
their conclusions do not transfer to long documents.

## 3 Method

SparseRoute replaces the feed-forward block of every other layer with a mixture of eight
experts and routes each token to the two experts with the highest router score.

## 4 Experiments

SparseRoute reaches 42.1 ROUGE-L on GovReport, against 39.7 for the dense baseline.
Latency drops from 3.4 seconds to 1.1 seconds per document at sixteen thousand tokens.

## 5 Conclusion

Sparse routing removes the trade-off between document coverage and encoder cost.

## References

[1] Beltagy, I., Peters, M. E., and Cohan, A. Longformer: The long-document transformer. arXiv preprint arXiv:2004.05150, 2020.

[2] Wang, S., Li, B. Z., Khabsa, M., Fang, H., and Ma, H. Linformer: Self-attention with linear complexity. arXiv preprint arXiv:2006.04768, 2020.

[3] Kitaev, N., Kaiser, L., and Levskaya, A. Reformer: The efficient transformer. In International Conference on Learning Representations, 2020.

[4] Karpukhin, V., Oguz, B., Min, S., Lewis, P., Wu, L., Edunov, S., Chen, D., and Yih, W.-t. Dense passage retrieval for open-domain question answering. In Proceedings of EMNLP, pages 6769-6781, 2020.

[5] Lewis, P., Perez, E., Piktus, A., Petroni, F., Karpukhin, V., Goyal, N., Kuttler, H., Lewis, M., Yih, W.-t., Rocktaschel, T., Riedel, S., and Kiela, D. Retrieval-augmented generation for knowledge-intensive NLP tasks. In Advances in Neural Information Processing Systems, 2020.

[6] Fedus, W., Zoph, B., and Shazeer, N. Switch transformers: Scaling to trillion parameter models with simple and efficient sparsity. arXiv preprint arXiv:2101.03961, 2021.

[7] Lepikhin, D., Lee, H., Xu, Y., Chen, D., Firat, O., Huang, Y., Krikun, M., Shazeer, N., and Chen, Z. GShard: Scaling giant models with conditional computation and automatic sharding. In International Conference on Learning Representations, 2021.
"""

PAPER_ZH = """# 面向长文本摘要的稀疏路由专家混合模型

## 摘要

长文本摘要受限于注意力机制的二次复杂度，序列长度超过八千词时难以在单卡上训练。
本文提出稀疏路由方法，将每个词元路由到少量专家，使单词元计算量与输入长度基本无关。

## 1 引言

现有摘要系统通常截断文档或先检索少量句子再生成，两种策略都会丢弃后续摘要需要覆盖的信息。
截断策略把输入限制在数千词元以内，检索策略则受限于检索器的召回率，二者都在文档覆盖度与编码成本之间取舍。
已有工作都没有报告摘要实际覆盖了多少文档内容。

本文的主要贡献如下：（1）提出一种稀疏路由层，使单词元计算量随文档长度增长保持恒定；
（2）提出辅助均衡损失，避免长输入下的专家塌缩；（3）在三个长文本摘要数据集上同时报告摘要质量与推理延迟。

## 2 相关工作

### 2.1 高效注意力

高效注意力方法通过固定窗口[1]、随机特征近似[2]或低秩投影[3]降低注意力矩阵的开销。
这些方法只降低编码器成本，参数量并未改变，因此难以在多个领域上共享同一组权重，适用范围局限于单一数据集。

### 2.2 检索增强摘要

检索增强方法先用稠密检索器选出少量句子再摘要[4, 5]。
这类流程使编码成本与文档长度无关，但检索器与摘要模型的目标不一致，召回率成为摘要质量的上界，因此只能覆盖部分文档。

### 2.3 专家混合模型

稀疏专家混合通过条件计算提升模型容量[6, 7]。
已有工作报告了缺少均衡损失时的路由塌缩，但都在机器翻译任务上评估，结论难以迁移到长文档摘要。

## 3 方法

本文在每隔一层的���馈网络中放置八个专家，将每个词元路由到得分最高的两个专家。

## 4 实验

本文方法在 GovReport 上取得 42.1 的 ROUGE-L，稠密基线为 39.7；延迟从每文档 3.4 秒降至 1.1 秒。

## 5 结论

稀疏路由消除了文档覆盖度与编码成本之间的取舍。

## 参考文献

[1] Beltagy I, Peters M E, Cohan A. Longformer: The long-document transformer. arXiv preprint arXiv:2004.05150, 2020.

[2] Wang S, Li B Z, Khabsa M, et al. Linformer: Self-attention with linear complexity. arXiv preprint arXiv:2006.04768, 2020.

[3] Kitaev N, Kaiser L, Levskaya A. Reformer: The efficient transformer. In International Conference on Learning Representations, 2020.

[4] Karpukhin V, Oguz B, Min S, et al. Dense passage retrieval for open-domain question answering. In Proceedings of EMNLP, 2020: 6769-6781.

[5] Lewis P, Perez E, Piktus A, et al. Retrieval-augmented generation for knowledge-intensive NLP tasks. In Advances in Neural Information Processing Systems, 2020.

[6] Fedus W, Zoph B, Shazeer N. Switch transformers: Scaling to trillion parameter models with simple and efficient sparsity. arXiv preprint arXiv:2101.03961, 2021.

[7] Lepikhin D, Lee H, Xu Y, et al. GShard: Scaling giant models with conditional computation and automatic sharding. In International Conference on Learning Representations, 2021.
"""

CASE = {
    "case_id": "fixture-{name}",
    "paper": "paper.md",
    "citation_style": "IEEE",
    "task": "Write the introduction and related work for this paper.",
    "output_contract": {"fields": ["introduction", "related_work", "research_gap",
                                   "contributions", "references"]},
}


def _write(path, text):
    T.write_text(path, text)


def _make_fixtures(root):
    fixtures = {}

    def case_dir(name):
        path = Path(root) / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    en = case_dir("en_paper")
    _write(en / "paper.md", PAPER_EN)
    payload = dict(CASE)
    payload["case_id"] = "fixture-en"
    _write(en / "case.json", json.dumps(payload, ensure_ascii=False, indent=2))
    fixtures["en_paper"] = {"expect": "ok|partial"}

    zh = case_dir("zh_paper")
    _write(zh / "paper.md", PAPER_ZH)
    payload = dict(CASE)
    payload["case_id"] = "fixture-zh"
    payload["language"] = "zh"
    _write(zh / "case.json", json.dumps(payload, ensure_ascii=False, indent=2))
    fixtures["zh_paper"] = {"expect": "ok|partial"}

    norefs = case_dir("no_reference_list")
    _write(norefs / "paper.md", PAPER_EN.split("## References")[0])
    _write(norefs / "case.json", json.dumps(
        {"case_id": "fixture-norefs", "paper": "paper.md"}, ensure_ascii=False))
    fixtures["no_reference_list"] = {"expect": "partial|failed",
                                     "reason": "reference"}

    missing = case_dir("declared_missing")
    _write(missing / "case.json", json.dumps(
        {"case_id": "fixture-missing", "paper": "not_here.md"}, ensure_ascii=False))
    _write(missing / "notes.md", "# some other file\n\n" + PAPER_EN[:800])
    fixtures["declared_missing"] = {"expect": "failed", "reason": "not present"}

    taskonly = case_dir("task_only")
    _write(taskonly / "case.json", json.dumps(
        {"case_id": "fixture-taskonly", "task": "Write an introduction about " + "x " * 80},
        ensure_ascii=False))
    _write(taskonly / "task.md", "# Task\n\nWrite the introduction and related work.\n")
    fixtures["task_only"] = {"expect": "failed"}

    empty = case_dir("empty_material")
    _write(empty / "paper.md", "")
    _write(empty / "case.json", json.dumps({"case_id": "fixture-empty", "paper": "paper.md"}))
    fixtures["empty_material"] = {"expect": "failed|partial"}

    garbage = case_dir("garbage")
    with open(Path(garbage) / "paper.md", "wb") as handle:
        handle.write(bytes(range(0, 255)) * 40)
    _write(garbage / "case.json", json.dumps({"case_id": "fixture-garbage",
                                              "paper": "paper.md"}))
    fixtures["garbage"] = {"expect": "failed|partial"}

    return fixtures


def _check(condition, name, failures, detail=""):
    if condition:
        return True
    failures.append({"check": name, "detail": detail})
    return False


def run(out_dir, verbose=False):
    root = Path(out_dir)
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    fixtures = _make_fixtures(root)
    failures = []
    results = []
    checks = 0

    for name, spec in fixtures.items():
        case = root / name
        analysis = pipeline.analyze(case)
        expected = spec["expect"].split("|")
        checks += 1
        _check(analysis.status in expected, "%s: status" % name, failures,
               "got %s, expected one of %s (%s)" % (analysis.status, expected,
                                                    "; ".join(analysis.status_reasons)[:160]))
        results.append({"fixture": name, "status": analysis.status,
                        "reasons": analysis.status_reasons})
        if analysis.status == "failed":
            continue
        out = root / (name + "__out")
        result = pipeline.run(analysis, out)
        checks += 1
        verification = result.get("verification") or {}
        _check(verification.get("status") == "pass", "%s: verification" % name, failures,
               "failures: %s" % (verification.get("failures") or [])[:3])
        checks += 1
        _check((out / "result.json").is_file(), "%s: result.json" % name, failures)
        checks += 1
        _check((out / "introduction.md").is_file() and
               (out / "related_work.md").is_file(), "%s: deliverables" % name, failures)
        # the language of the prose must follow the material
        if name == "zh_paper":
            body = T.read_str(out / "introduction.md")
            checks += 1
            _check(len([ch for ch in body if u"\u4e00" <= ch <= u"\u9fff"]) > 200,
                   "zh_paper: chinese prose", failures, body[:80])
        if name == "en_paper":
            body = T.read_str(out / "introduction.md")
            checks += 1
            cjk = len([ch for ch in body if u"\u4e00" <= ch <= u"\u9fff"])
            _check(cjk == 0, "en_paper: no chinese in english prose", failures, str(cjk))
            checks += 1
            contributions = (result.get("counts") or {}).get("contributions") or 0
            _check(contributions >= 2, "en_paper: contributions bound", failures,
                   str(result.get("counts")))
        if name == "declared_missing":
            checks += 1
            _check(any("not present" in reason for reason in analysis.status_reasons),
                   "declared_missing: names the missing file", failures,
                   str(analysis.status_reasons))

        # -- idempotency ---------------------------------------------------
        out2 = root / (name + "__out2")
        pipeline.run(pipeline.analyze(case), out2)
        checks += 1
        same = T.read_str(out / "introduction.md") == T.read_str(out2 / "introduction.md")
        _check(same, "%s: idempotent" % name, failures,
               "two runs produced different introductions")

        # -- negative checks on a good run ---------------------------------
        if name == "en_paper":
            checks += sum(1 for _ in _negative_checks(out, root / "negatives", failures))

    return {
        "status": "pass" if not failures else "fail",
        "checks": checks,
        "failures": failures,
        "fixtures": results,
        "out": str(root),
    }


def _negative_checks(out, work, failures):
    """Tamper with a good run; the verifier must reject each tamper."""
    scenarios = []

    def copy(tag):
        target = work / tag
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(out, target)
        return target

    # 1. an invented number in the prose
    target = copy("invented_number")
    intro = T.read_str(target / "introduction.md")
    T.write_text(target / "introduction.md",
                 intro.replace("42.1", "57.9", 1) if "42.1" in intro
                 else intro + "\n\nThe method reaches 57.9 ROUGE-L.\n")
    scenarios.append(("invented_number", target, "V12"))

    # 2. a citation that points past the list
    target = copy("dangling_citation")
    related = T.read_str(target / "related_work.md")
    T.write_text(target / "related_work.md", related + "\n\nEarlier work [99] showed this.\n")
    scenarios.append(("dangling_citation", target, "V05"))

    # 3. a cliche opener
    target = copy("cliche")
    intro = T.read_str(target / "introduction.md")
    T.write_text(target / "introduction.md",
                 intro + "\n\nIn recent years, this topic has attracted increasing attention.\n")
    scenarios.append(("cliche", target, "V13"))

    # 4. a contribution that lost its evidence
    target = copy("unbound_contribution")
    payload = json.loads(T.read_str(target / "claims.json"))
    for item in payload.get("contributions") or []:
        item["evidence"] = []
    T.write_json(target / "claims.json", payload)
    scenarios.append(("unbound_contribution", target, "V07"))

    # 5. an internal id leaked into the paper-ready text
    target = copy("leaked_id")
    related = T.read_str(target / "related_work.md")
    T.write_text(target / "related_work.md", related + "\n\nSee W03 for details.\n")
    scenarios.append(("leaked_id", target, "V14"))

    for name, target, expected_check in scenarios:
        report = verify_mod.check_case(target, None)
        failed_checks = {failure["check"] for failure in report.get("failures") or []}
        ok = expected_check in failed_checks
        if not ok:
            failures.append({
                "check": "negative:%s" % name,
                "detail": "expected %s to fail, got %s" % (expected_check,
                                                           sorted(failed_checks)),
            })
        yield ok

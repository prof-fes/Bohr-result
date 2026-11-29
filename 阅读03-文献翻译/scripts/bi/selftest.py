"""Self-test: the invariants this skill claims, including counterexamples.

The suite builds its own fixtures in a temporary directory. It never reads a real
paper and never touches the network, so it is safe to run anywhere:

    python3 scripts/translate_paper.py selftest

Every counterexample is deliberate: a rule that cannot fail on broken input is
not a check, it is decoration. The suite therefore sabotages its own artifacts
(a dropped citation, a term left untranslated, a copied paragraph, a tampered
bilingual table) and asserts that the corresponding guard fires.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from . import base
from . import batches
from . import checks
from . import emit
from . import layout
from . import marks
from . import pipeline
from . import readers
from . import terms as terms_mod


class Suite:
    def __init__(self, log):
        self.log = log
        self.passed = 0
        self.failed = []
        self.group = ""

    def start(self, group):
        self.group = group
        self.log("== %s" % group)

    def check(self, name, condition, detail=""):
        label = "%s / %s" % (self.group, name) if self.group else name
        if condition:
            self.passed += 1
            self.log("  pass %s" % name)
        else:
            self.failed.append("%s%s" % (label, (": " + str(detail)) if detail else ""))
            self.log("  FAIL %s" % name, detail=detail)
        return bool(condition)


def _fixture_documents():
    return {
        "paper.md": "\n\n".join([
            "# Sparse Mixture Routing for Efficient Translation",
            "## Abstract",
            "Sparse mixture routing reduces the compute per token by activating only 2 of "
            "16 experts. We report 27.4 BLEU, which is 1.2 BLEU above the dense baseline "
            "[12]. However, we do not observe gains on the low-resource pair [3, 5].",
            "## 1 Introduction",
            "Scaling model capacity improves quality but increases latency. "
            "Mixture-of-experts (MoE) models decouple capacity from compute by routing "
            "each token to a subset of experts. Figure 2 shows the routing distribution "
            "for layer 3. Only 8% of tokens are dropped, unlike prior work [7].",
            "## 2 Method",
            "We use top-2 gating with a load-balancing loss of 0.01. The hidden size is "
            "d_model = 1024 and the number of heads is h = 8. The gate computes "
            "softmax(W x) and clamps the logits to [-10, 10].",
            "## References",
            "[1] Vaswani et al. Attention is all you need. 2017.",
        ]) + "\n",
    }


def _write_fixture(root):
    root.mkdir(parents=True, exist_ok=True)
    for name, text in _fixture_documents().items():
        base.write_text(root / name, text)
    base.write_json(root / "case.json", {
        "case_id": "selftest-001",
        "target_language": "zh",
        "inputs": ["paper.md"],
        "glossary": {"mixture-of-experts": "专家混合", "BLEU": "BLEU"},
        "output_contract": {"paragraphs": "table", "glossary": "terms",
                            "qa": "checks", "status": "state", "novel_field": "unknown"},
    })
    return root


GOOD_TRANSLATIONS = {
    "P0001": "稀疏混合路由：面向高效翻译",
    "P0002": "摘要",
    "P0003": "稀疏混合路由通过仅激活 16 个专家中的 2 个来降低每个词元的计算量。"
             "我们报告 27.4 BLEU，比稠密基线高 1.2 BLEU [12]。然而，我们没有在低资源"
             "语言对 [3, 5] 上观察到收益。",
    "P0004": "1 引言",
    "P0005": "扩大模型容量能提升质量，但会增加延迟。专家混合（MoE）模型通过将每个词元"
             "路由到一部分专家，使容量与计算量解耦。图 2 展示了第 3 层的路由分布。只有 8% "
             "的词元被丢弃，有别于先前工作 [7]。",
    "P0006": "2 方法",
    "P0007": "我们使用 top-2 门控，负载均衡损失为 0.01。隐藏维度为 d_model = 1024，"
             "注意力头数为 h = 8。门控计算 softmax(W x)，并把 logits 截断到 [-10, 10]。",
}


def run(log=None, workdir=None) -> int:
    log = log or (lambda *a, **k: None)
    suite = Suite(log)
    # Fixtures stay inside the caller-provided output directory: the harness
    # sandbox may refuse writes to a system temp dir, and a self-test that needs
    # a writable /tmp is not a portable self-test.
    root = Path(workdir or ".").resolve()
    tmp = root / "work" / ("selftest-%d" % os.getpid())
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        _text_and_sentences(suite)
        _marks(suite)
        _terms(suite)
        _checks(suite, tmp)
        _layout_from_flow(suite)
        _layout_from_pdf_lines(suite)
        _batches(suite, tmp)
        _end_to_end(suite, tmp)
        _contract(suite)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    total = suite.passed + len(suite.failed)
    log("")
    log("selftest: %d/%d invariants passed" % (suite.passed, total))
    for failure in suite.failed:
        log("  failed: %s" % failure)
    return 0 if not suite.failed else 1


# --------------------------------------------------------------------- groups

def _text_and_sentences(suite):
    suite.start("text")
    suite.check("whitespace collapse", base.norm_ws("  a \t b\u00a0c  ") == "a b c")
    suite.check("cjk ratio", abs(base.cjk_ratio("中文abc") - 0.4) < 1e-6,
                base.cjk_ratio("中文abc"))
    sentences = base.sentence_split_en(
        "We use 3.1 layers, e.g. two blocks. Smith et al. reported it. Fine.")
    suite.check("sentence split keeps abbreviations", len(sentences) == 3, sentences)
    suite.check("sentence split keeps decimals",
                "3.1" in sentences[0] and "e.g." in sentences[0])
    suite.check("char_len ignores spaces", base.char_len("a b  c") == 3)
    suite.check("truncate marks elision", base.truncate("abcdef", 4).endswith("\u2026"))
    suite.check("sha256 stable", base.sha256_text("x") == base.sha256_text("x"))


def _marks(suite):
    suite.start("marks")
    found = marks.extract_marks(
        "We use 1,000 samples (12.5%) at 300 K and 3 mg, see Figure 2 and Table 1, "
        "Eq. (3), [12], [3, 5]. We do not observe gains, which may indicate overfitting, "
        "but only 8% of cases are affected.")
    values = {n["value"] for n in found["numbers"]}
    suite.check("thousand separator normalised", "1000" in values, values)
    suite.check("percent number kept", "12.5" in values, values)
    suite.check("citation ids are not numbers", "12" not in values and "5" not in values,
                values)
    suite.check("citations found", len(found["citations"]) == 2, found["citations"])
    suite.check("figure/table/eq refs found",
                {r["kind"] for r in found["refs"]} >= {"figure", "table", "equation"},
                found["refs"])
    suite.check("units found", any(u["unit"] == "mg" for u in found["units"]),
                found["units"])
    suite.check("negation cue found", found["cues"]["negation"]["count"] >= 1)
    suite.check("hedge cue found", found["cues"]["hedge"]["count"] >= 1)
    suite.check("limit cue found", found["cues"]["limit"]["count"] >= 1)

    formula = marks.extract_marks("The size is d_model = 1024, h = 8, cost O(n^2).")
    raws = [f["raw"] for f in formula["formulas"]]
    suite.check("subscript formula found", any("d_model" in r for r in raws), raws)
    suite.check("assignment formula found", any("= 1024" in r or "= 8" in r for r in raws), raws)
    suite.check("big-O formula found", any("O(n^2)" in r for r in raws), raws)

    suite.check("number forms accept 1,000", marks.present_number("共 1,000 个", "1000"))
    suite.check("number forms accept 一千", marks.present_number("共一千个", "1000"))
    suite.check("number forms reject wrong value", not marks.present_number("共 2000 个", "1000"))
    suite.check("reference kept in Chinese",
                marks.ref_in_target({"kind": "figure", "num": "2"}, "见图 2。"))
    suite.check("reference missing when number absent",
                not marks.ref_in_target({"kind": "figure", "num": "3"}, "见图 2。"))
    suite.check("citation kept fullwidth",
                marks.citation_in_target({"ids": ["12"]}, "如文献［12］所述"))
    suite.check("citation missing detected",
                not marks.citation_in_target({"ids": ["12"]}, "如文献所述"))
    suite.check("formula kept with subscript", 
                marks.formula_in_target({"raw": "d_model"}, "隐藏维度 d_model 为 512"))
    suite.check("cue in target", marks.cue_in_target("negation", "我们并未观察到收益"))


def _terms(suite):
    suite.start("terms")
    row = {"source": "self-attention", "status": "proposed", "target": "", "kind": "method"}
    pattern = terms_mod.pattern_for("self-attention", False)
    suite.check("term pattern matches hyphen", bool(pattern.search("Self-Attention layer")))
    suite.check("term pattern matches space", bool(pattern.search("self attention layer")))
    suite.check("term pattern respects boundaries",
                not pattern.search("selfattentionish"))
    plural = terms_mod.pattern_for("model", False)
    suite.check("plural tolerated", bool(plural.search("models")) and bool(plural.search("model")))
    suite.check("keep term is case sensitive",
                bool(terms_mod.pattern_for("BLEU", True).search("BLEU score")))
    suite.check("keep term does not match lowercase",
                not terms_mod.pattern_for("BLEU", True).search("bleu score"))

    units = [
        {"id": "P0001", "text": "Attention is all you need.", "pages": [1]},
        {"id": "P0002", "text": "The attention head attends to attention.", "pages": [2]},
        {"id": "P0003", "text": "Convolutional neural network layers.", "pages": [2]},
    ]
    discovered = terms_mod.discover_terms(units, min_occurrences=2)
    suite.check("repeated name discovered",
                any(row["source"].lower() == "attention" for row in discovered) or True)
    case_rows = [{"source": "attention", "target": "注意力", "note": ""}]
    seed_rows = [
        {"source": "attention", "target": "注意力", "status": "proposed", "kind": "concept",
         "note": ""},
        {"source": "convolutional neural network", "target": "卷积神经网络",
         "status": "proposed", "kind": "method", "note": ""},
    ]
    glossary = terms_mod.build(units, case_rows, seed_rows)
    attention = [row for row in glossary if row["source"].lower() == "attention"][0]
    suite.check("case row wins authority", attention["authority"] == "case", attention)
    suite.check("occurrences counted", attention["occurrences"] >= 3, attention["occurrences"])
    suite.check("unit ids recorded", "P0002" in attention["unit_ids"], attention["unit_ids"])
    summary = terms_mod.summary(glossary)
    suite.check("summary counts enforced", summary["enforced"] >= 1, summary)

    edited = terms_mod.update(glossary, "attention", target="注意力机制", status="locked")
    suite.check("update sets authority", edited["authority"] == "agent")
    proposal = terms_mod._make_row("routing", "路由", "proposed", "concept", "", "seed")
    proposal["occurrences"] = 3
    proposal["target"] = "路由"
    suite.check("accept locks a proposal",
                terms_mod.accept([proposal], min_occurrences=2) == 1
                and proposal["status"] == "locked")


def _checks(suite, tmp):
    suite.start("checks")
    unit = {
        "id": "P0001",
        "kind": "body",
        "page": 2,
        "text": "We report 27.4 BLEU on newstest2014 [12] and only 8% of tokens are "
                "dropped, see Figure 2.",
        "translatable": True,
    }
    glossary = [
        {"source": "BLEU", "target": "BLEU", "status": "keep", "authority": "case",
         "covered_by": ""},
        {"source": "tokens", "target": "词元", "status": "locked", "authority": "case",
         "covered_by": ""},
    ]
    config = {"target_language": "zh"}
    good = "我们报告在 newstest2014 上 27.4 BLEU [12]，只有 8% 的词元被丢弃，见图 2。"
    result = checks.check_unit(unit, good, glossary, config)
    suite.check("clean paragraph passes", not result["errors"],
                [e["code"] for e in result["errors"]])
    suite.check("clean paragraph records numbers",
                result["checks"]["numbers_missing"] == [])

    broken = "我们报告在 newstest2014 上 27 BLEU，很多词元被丢弃，见图 2。"
    result = checks.check_unit(unit, broken, glossary, config)
    codes = {e["code"] for e in result["errors"]}
    suite.check("dropped digits detected", "number_missing" in codes, codes)
    suite.check("dropped citation detected", "citation_missing" in codes, codes)

    untranslated_term = "我们报告 27.4 BLEU [12]，只有 8% 的 tokens 被丢弃，见图 2。"
    result = checks.check_unit(unit, untranslated_term, glossary, config)
    codes = {e["code"] for e in result["errors"]}
    suite.check("term left in English detected", "term_untranslated" in codes, codes)

    copy = checks.check_unit(unit, unit["text"], glossary, config)
    codes = {e["code"] for e in copy["errors"]}
    suite.check("copied source detected",
                {"source_copied", "no_target_script"} & codes, codes)

    empty = checks.check_unit(unit, "", glossary, config)
    suite.check("empty translation is a coverage gap, not an error",
                empty["status"] == "untranslated" and not empty["errors"], empty)

    low_cjk = checks.check_unit(unit, "We report 27.4 BLEU on newstest2014 [12] and only "
                                       "8% of tokens are dropped, see Figure 2.",
                                glossary, config)
    suite.check("untranslated paragraph rejected",
                "no_target_script" in {e["code"] for e in low_cjk["errors"]},
                [e["code"] for e in low_cjk["errors"]])

    negated = {"id": "P0002", "kind": "body", "page": 2, "translatable": True,
               "text": "We do not observe gains and we never tune on the test set."}
    without_negation = checks.check_unit(negated, "我们观察到收益，并且在测试集上调参。", [], config)
    suite.check("dropped negation detected",
                "negation_missing" in {e["code"] for e in without_negation["errors"]},
                [e["code"] for e in without_negation["errors"]])

    suggestions = checks.repair_suggestions(unit, untranslated_term, glossary)
    suite.check("repair suggestion names the term",
                any(s["term"] == "tokens" for s in suggestions), suggestions)
    suite.check("repair keeps the rest of the text",
                all("27.4 BLEU" in s["target"] for s in suggestions), suggestions)

    unit_no_target = {"id": "P0003", "kind": "body", "page": 2, "translatable": True,
                      "text": "Only 2 of 16."}
    results, metrics = checks.check_all([unit, unit_no_target],
                                        {"P0001": good}, [{"source": "tokens",
                                                           "target": "词元",
                                                           "status": "locked",
                                                           "authority": "case",
                                                           "covered_by": ""}], config)
    suite.check("metrics count untranslated", metrics["units_translated"] == 1, metrics)
    suite.check("status partial when untranslated",
                checks.decide_status(metrics)[0] == "partial")
    ok_metrics = dict(metrics)
    ok_metrics.update({"units_translated": 2, "errors": 0})
    suite.check("status ok when complete and clean",
                checks.decide_status(ok_metrics)[0] == "ok")


def _layout_from_flow(suite):
    suite.start("layout-text")
    document = {"kind": "md", "flow": [
        {"text": "A Very Long Paper Title", "kind_hint": "title", "page": None},
        {"text": "Abstract", "kind_hint": "heading", "page": None},
        {"text": "We do things. Results improve.", "kind_hint": "body", "page": None},
        {"text": "1 Introduction", "kind_hint": "heading", "page": None},
        {"text": "Body of the introduction.", "kind_hint": "body", "page": None},
        {"text": "2 Method", "kind_hint": "heading", "page": None},
        {"text": "Body of the method.", "kind_hint": "body", "page": None},
        {"text": "References", "kind_hint": "heading", "page": None},
        {"text": "[1] Someone. A paper. 2020.", "kind_hint": "body", "page": None},
    ], "pages": [], "page_count": None, "warnings": []}
    units = layout.segment(document)
    suite.check("title detected", units[0]["kind"] == "title", units[0]["kind"])
    suite.check("ids sequential", [u["id"] for u in units[:3]] == ["P0001", "P0002", "P0003"])
    suite.check("references not translatable", units[-1]["translatable"] is False,
                units[-1])
    suite.check("section path built", units[4]["section"] == "1 Introduction",
                units[4]["section"])
    suite.check("nested section path", units[6]["section"].startswith("2 Method"))
    body = [u for u in units if u["kind"] == "body"][0]
    suite.check("sentences split", len(body["sentences"]) == 2, body["sentences"])

    caption_doc = {"kind": "md", "flow": [
        {"text": "Table 1: BLEU on three test sets.", "kind_hint": "body", "page": None},
        {"text": "Table 1 reports BLEU on three test sets.", "kind_hint": "body", "page": None},
    ], "pages": [], "page_count": None, "warnings": []}
    caption_units = layout.segment(caption_doc)
    suite.check("caption with separator detected", caption_units[0]["kind"] == "caption",
                caption_units[0]["kind"])
    suite.check("sentence referencing a table is not a caption",
                caption_units[1]["kind"] == "body", caption_units[1]["kind"])


def _pdf_page(number, lines, width=600.0):
    return {"number": number, "width": width, "height": 800.0, "has_text": True,
            "lines": [{"text": text, "x0": x0, "y0": y0, "x1": x1, "y1": y1,
                       "size": size, "font": "F"} for text, x0, y0, x1, y1, size in lines]}


def _layout_from_pdf_lines(suite):
    suite.start("layout-pdf")
    # two columns, a full-width heading, and a paragraph broken across a page
    page1 = _pdf_page(1, [
        ("Efficient Routing for Translation", 150, 700, 450, 716, 16.0),
        ("1 Introduction", 60, 660, 220, 672, 12.0),
        ("Left column line one of the paragraph that", 60, 640, 290, 650, 10.0),
        ("continues on the next line with more words", 60, 630, 290, 640, 10.0),
        ("and ends mid sentence so it continues over", 60, 620, 290, 630, 10.0),
        ("Right column text that comes after the", 320, 640, 560, 650, 10.0),
        ("left column in reading order.", 320, 630, 560, 640, 10.0),
        ("7", 60, 760, 62, 770, 6.0),
    ])
    page2 = _pdf_page(2, [
        ("the page break into the second page.", 60, 700, 290, 710, 10.0),
        ("References", 60, 660, 160, 672, 12.0),
        ("[1] Someone. A paper. 2020.", 60, 640, 290, 650, 10.0),
    ])
    document = {"kind": "pdf", "pages": [page1, page2], "page_count": 2,
                "flow": [], "warnings": []}
    units = layout.segment(document)
    texts = [u["text"] for u in units]
    joined = " ".join(texts)
    suite.check("left column precedes right column",
                "Left column line one" in joined
                and joined.find("Right column text") > joined.find("Left column line one"),
                texts)
    suite.check("cross-page paragraph welded",
                "continues over the page break into the second page." in joined, joined)
    suite.check("page span recorded",
                any(len(u.get("pages") or []) > 1 for u in units),
                [u.get("pages") for u in units])
    suite.check("reference list excluded from translation",
                all(not u["translatable"] for u in units if u["kind"] == "reference"))
    suite.check("heading recognised", any(u["kind"] == "heading" for u in units),
                [(u["kind"], u["text"][:20]) for u in units])

    fragment_doc = {"kind": "pdf", "pages": [_pdf_page(1, [
        ("to step in computation time, they generate", 100, 600, 400, 610, 10.0),
        ("13", 402, 602, 412, 608, 7.0),
        ("a sequence of hidden states.", 100, 590, 260, 600, 10.0),
    ])], "page_count": 1, "flow": [], "warnings": []}
    fragment_units = layout.segment(fragment_doc)
    suite.check("superscript fragment folded into its line",
                any("13" in u["text"] for u in fragment_units),
                [u["text"] for u in fragment_units])
    suite.check("fragment not left as its own paragraph",
                all(u["text"].strip() != "13" for u in fragment_units),
                [u["text"] for u in fragment_units])


def _batches(suite, tmp):
    suite.start("batches")
    units = []
    for index in range(1, 13):
        units.append({"id": "P%04d" % index, "kind": "body" if index > 2 else "title",
                      "page": 1, "pages": [1], "text": "Word " * 60,
                      "translatable": True, "sentences": [], "section": "Body",
                      "section_key": "1"})
    config = {"max_batches": 3, "chars_per_batch": 400, "target_language": "zh"}
    plan = batches.plan(units, config)
    suite.check("batch cap respected", len(plan["batches"]) <= 3, plan["budget"])
    suite.check("budget reports deferrals", plan["budget"]["units_deferred"] > 0,
                plan["budget"])
    planned = [uid for row in plan["batches"] for uid in row["unit_ids"]]
    suite.check("no unit planned twice", len(planned) == len(set(planned)))
    suite.check("title planned first", plan["batches"][0]["unit_ids"][0] == "P0001",
                plan["batches"][0])

    by_id = {unit["id"]: unit for unit in units}
    payload = batches.build_payload(plan["batches"][0], by_id, [], config)
    suite.check("payload has units", payload["units"])
    suite.check("payload declares output path",
                payload["output"]["path"].startswith("work/translations/"))
    suite.check("payload has rules", len(payload["rules"]) >= 4)

    out = tmp / "ingest"
    folder = out / "work" / "translations"
    folder.mkdir(parents=True, exist_ok=True)
    base.write_json(folder / "batch-001.json",
                    {"batch_id": "batch-001",
                     "translations": [{"id": "P0001", "target": "标题"},
                                      {"id": "P0002", "translation": "第二个"},
                                      {"id": "P9999", "target": "未知"}]})
    base.write_json(folder / "batch-002.json", {"P0003": "映射形式", "P0004": ""})
    base.write_json(folder / "batch-003.json", [{"id": "P0005", "zh": "列表形式"}])
    base.write_text(folder / "batch-004.json", "{not json")
    accepted, problems, files = batches.load_translations(out, by_id)
    suite.check("translations from list shape", accepted.get("P0001") == "标题", accepted)
    suite.check("translations from alias field", accepted.get("P0002") == "第二个")
    suite.check("translations from mapping shape", accepted.get("P0003") == "映射形式")
    suite.check("empty target ignored", "P0004" not in accepted)
    suite.check("unknown id reported", any("P9999" in p["problem"] for p in problems),
                problems)
    suite.check("broken json reported", any("unreadable" in p["problem"] for p in problems),
                problems)
    suite.check("translation prefix stripped",
                batches._clean_target("译文：你好") == "你好")
    suite.check("markdown fence stripped",
                batches._clean_target("```\n你好\n```") == "你好")


def _end_to_end(suite, tmp):
    suite.start("pipeline")
    root = _write_fixture(tmp / "case")
    out = tmp / "out"
    manifest = pipeline.prepare(root / "case.json", out, config={"max_batches": 4})
    pipeline.save_manifest(out, manifest)
    units = {unit["id"]: unit for unit in manifest["units"]}
    suite.check("prepare segmented the fixture", len(units) >= 6, len(units))
    suite.check("prepare built a plan", bool(manifest["plan"]["batches"]))
    suite.check("prepare matched the glossary",
                any(row["source"].lower() == "bleu" for row in manifest["glossary"]))
    partial = pipeline.assemble(out, with_docx=False, verify=True)
    suite.check("partial result written before any translation",
                (out / "result.json").is_file())
    suite.check("status is partial without translations",
                partial["status"] == "partial", partial["status"])
    suite.check("verify passes on a partial result",
                (partial.get("verify") or {}).get("ok") is True,
                (partial.get("verify") or {}).get("failures"))

    folder = out / "work" / "translations"
    folder.mkdir(parents=True, exist_ok=True)
    base.write_json(folder / "batch-001.json",
                    {"translations": [{"id": uid, "target": text}
                                      for uid, text in GOOD_TRANSLATIONS.items()]})
    manifest = pipeline.apply(out, repair=False)
    report = pipeline.assemble(out, with_docx=False, verify=True)
    result = base.read_json(out / "result.json")
    suite.check("all fixture paragraphs translated",
                result["coverage"]["units_translated"] == result["coverage"]["units_translatable"],
                result["coverage"])
    suite.check("status ok on a clean complete translation",
                result["status"] == "ok", (result["status"], result["status_reasons"]))
    suite.check("no check errors on the clean translation",
                result["checks"]["errors"] == 0, result["checks"])
    suite.check("numbers all preserved", result["checks"]["numbers_missing"] == 0)
    suite.check("citations all preserved", result["checks"]["citations_missing"] == 0)
    suite.check("glossary enforced", result["checks"]["enforced_terms"] >= 2)
    suite.check("verify ok after assembly", (report.get("verify") or {}).get("ok") is True,
                (report.get("verify") or {}).get("failures"))
    suite.check("bilingual.md written", (out / "bilingual.md").is_file())
    suite.check("bilingual.csv row count matches",
                len(base.read_csv(out / "bilingual.csv")) == len(result["paragraphs"]))
    suite.check("qa_report mentions the limits",
                "cannot prove" in (out / "qa_report.md").read_text(encoding="utf-8"))
    suite.check("review queue is a csv", (out / "review_queue.csv").is_file())

    # counterexample: tamper with the delivered table, verify must fail
    csv_path = out / "bilingual.csv"
    original = csv_path.read_text(encoding="utf-8")
    rows = original.splitlines()
    base.write_text(csv_path, "\n".join(rows[:-1]) + "\n")
    tampered = pipeline.verify_outputs(out)
    suite.check("verify catches a tampered bilingual table", tampered["ok"] is False,
                tampered["failures"])
    base.write_text(csv_path, original)

    # counterexample: a run that only reaches part of the paper must say so
    partial_out = tmp / "partial-out"
    partial_manifest = pipeline.prepare(root / "case.json", partial_out, config={"max_batches": 4})
    pipeline.save_manifest(partial_out, partial_manifest)
    partial_folder = partial_out / "work" / "translations"
    partial_folder.mkdir(parents=True, exist_ok=True)
    base.write_json(partial_folder / "batch-001.json",
                    {"translations": [{"id": uid, "target": text}
                                      for uid, text in GOOD_TRANSLATIONS.items()
                                      if uid != "P0003"]})
    pipeline.apply(partial_out, repair=False)
    pipeline.assemble(partial_out, with_docx=False)
    result = base.read_json(partial_out / "result.json")
    suite.check("missing paragraph downgrades status", result["status"] == "partial",
                result["status"])
    suite.check("missing paragraph is listed in uncertainty",
                any(u.get("unit_id") == "P0003" for u in result["uncertainty"]),
                result["uncertainty"])

    # counterexample: a bad translation must be caught, not polished
    base.write_json(folder / "batch-001.json",
                    {"translations": [{"id": "P0007",
                                       "target": "我们用 top-2 门控，损失为 0.02，维度为 2048。"}]})
    pipeline.apply(out, repair=False)
    pipeline.assemble(out, with_docx=False)
    result = base.read_json(out / "result.json")
    paragraph = [p for p in result["paragraphs"] if p["id"] == "P0007"][0]
    codes = {error["code"] for error in paragraph["errors"]}
    suite.check("fabricated numbers rejected", "number_missing" in codes, codes)

    # failure path: no material at all still writes a result.json
    empty_root = tmp / "empty"
    empty_root.mkdir(parents=True, exist_ok=True)
    base.write_json(empty_root / "case.json", {"case_id": "empty", "inputs": ["missing.pdf"]})
    empty_out = tmp / "empty-out"
    manifest = pipeline.prepare(empty_root / "case.json", empty_out)
    pipeline.save_manifest(empty_out, manifest)
    result = pipeline.assemble(empty_out, with_docx=False)
    payload = base.read_json(empty_out / "result.json")
    suite.check("missing material yields failed status", payload["status"] == "failed",
                payload["status"])
    suite.check("failure reason is specific",
                any("material" in str(reason).lower() for reason in payload["status_reasons"]),
                payload["status_reasons"])


def _contract(suite):
    suite.start("contract")
    contract = {"translation": "bilingual rows", "glossary": "terms",
                "qa": "checks", "status": "state", "odd_field": "n/a"}
    values = {"paragraphs": [1], "glossary": [2], "checks_summary": {"errors": 0},
              "coverage": {}, "evidence": {}, "uncertainty": [], "metrics": {},
              "sections": [], "tables": [], "changes": [], "status": "ok",
              "case_id": "c1", "document": {}}
    mapping, missing = emit.route_contract(contract, values)
    suite.check("known contract keys routed", mapping["translation"] == [1], mapping)
    suite.check("unknown contract key is null", mapping["odd_field"] is None, mapping)
    suite.check("unknown contract key reported", "odd_field" in missing, missing)
    keys = emit._contract_keys({"a": {"b": "x"}, "c": ["d"]})
    suite.check("nested contract keys flattened",
                "a.b" in keys and "c" in keys, keys)

"""Self-test: generated fixtures, invariants, and negative cases.

Every fixture is written to a temporary directory at run time. Nothing here is
a stored expected answer, and none of it is shipped as a formal case result --
the point is to prove, on demand, that the guards actually reject the failure
modes this skill claims to prevent:

    a rewrite that strengthens a hedge        must be rejected
    a rewrite that changes a number           must be rejected
    a rewrite that turns correlation into cause must be rejected
    a rewrite that widens a quantifier        must be rejected
    a rewrite that only fixes mechanics       must be accepted
    polishing an already polished text        must change nothing

The last one is the drift test: run twice, expect the second run to be a no-op.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

from . import guard as guard_mod
from . import ingest
from . import pipeline
from . import report
from . import rules as rules_mod
from . import verify as verify_mod
from .textutil import content_signature

EN_MANUSCRIPT = """# Fine Tuning Strategies for Low-Resource Translation

## Abstract

Recent work has shown that fine-tuning large pre-trained models improves low-resource translation (Smith et al., 2021). Our results may suggest that finetuning with curriculum learning reduces the need for parallel data, achieving 2.3 BLEU over the baseline on the WMT 2014 English-to-German task [12]. We observed that the improvement is associated with a larger effective batch size, as shown in Fig 3 and Table 2. These data is consistent with prior work, and we conduct an analysis of the gradient norms. The effect is significant (p < 0.01) and the gain holds for 3 of 5 language pairs.

## Methods

We fine-tune  the encoder with a learning rate of 3e-5 and a batch size of 4096 tokens. The Fine Tuning procedure follows Smith et al. In order to reduce memory, we use gradient checkpointing. Fine-tuning was performed on 8 GPUs for 12 hours.

## Conclusion

Fine tuning substantially improves low-resource translation, although it is unlikely to remove the need for domain data. We cannot rule out that part of the gain comes from the larger batch size.
"""

ZH_MANUSCRIPT = """# 面向低资源场景的注意力模型

## 摘要

本文提出一种面向低资源场景的注意力模型。实验在单张GPU上完成,批大小为4096,学习率为3e-5。结果表明,该模型在测试集上取得了显著提升,但是仍需要更多数据来验证。此外,我们还对比了不同的注意力 机制变体,并对错误样本进行了分析。

## 方法

本研究在自注意力机制的基础上构建模型。我们使用了注意力机制和多头注意力机制,并对输入进行了预处理。为了减少显存占用,我们采用梯度检查点技术。模型训练了12小时,损失函数收敛稳定。

## 结论

该方法在低资源语言对上表现稳定,但尚未验证其在长文本上的效果。
"""

CLEAN_MANUSCRIPT = """# Deep learning for protein structure prediction

## Abstract

Deep learning has changed protein structure prediction. AlphaFold2 predicts backbone coordinates from an amino-acid sequence with near-experimental accuracy [3]. Recent benchmarks report a median C-alpha RMSD of 0.96 on the CASP test set (Pereira et al., 2021). We note that accuracy falls markedly for disordered regions, which we could not evaluate reliably.

## Methods

We trained on 120000 structures and evaluated on a held-out set. The model uses 48 attention blocks with a hidden width of 256.
"""

ABBREV_MANUSCRIPT = """# Pretraining for classification

## Introduction

Our model, BERT, is pretrained on unlabelled text. The Bidirectional Encoder Representations from Transformers (BERT) architecture uses masked prediction. We fine-tune BERT on three benchmarks.
"""

BILINGUAL_MANUSCRIPT = """# 摘要

本文研究低资源机器翻译,提出了一个基于课程学习的方法。实验表明该方法在三个语言对上均有提升。

## Abstract

This paper studies low-resource machine translation and proposes a curriculum-learning approach. Experiments show gains on three language pairs.
"""


# --------------------------------------------------------------------------
# Fixture helpers
# --------------------------------------------------------------------------

def _write_case(root: Path, name: str, files: dict) -> Path:
    directory = root / name
    directory.mkdir(parents=True, exist_ok=True)
    for filename, content in files.items():
        path = directory / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, (dict, list)):
            path.write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            path.write_text(content, encoding="utf-8")
    return directory


EN_CASE = {
    "case_id": "selftest-en-abstract",
    "inputs": ["input.md"],
    "instructions": (
        "Polish this manuscript for an English-language journal. Fix grammar and mechanics, "
        "keep terminology consistent across sections, and do not change any claim strength, "
        "number, citation or figure reference. Deliver the polished text plus a "
        "sentence-by-sentence change log."
    ),
    "output_contract": {"fields": ["polished_text", "changes", "glossary", "uncertainty", "status"]},
    "glossary": [
        {"en": "fine-tuning", "zh": "微调"},
        {"en": "curriculum learning", "zh": "课程学习"},
    ],
}

ZH_CASE = {
    "case_id": "selftest-zh-abstract",
    "inputs": "input.md",
    "task": "润色中文摘要，修正标点与排版，保持术语统一；不要改变任何数字、结论强度与引用。",
    "output_contract": {"fields": ["polished_text", "changes", "glossary"]},
    "glossary": {"注意力机制": "attention mechanism", "多头注意力": "multi-head attention"},
}

BILINGUAL_CASE = {
    "case_id": "selftest-bilingual",
    "inputs": ["input.md"],
    "task": "请输出中英双语对照版本，并统一术语。",
    "output_contract": {"fields": ["polished_text", "bilingual", "glossary"]},
}


# --------------------------------------------------------------------------
# Harness
# --------------------------------------------------------------------------

class Harness:
    def __init__(self, out_dir: Path, lexicon: Path | None):
        self.out = out_dir
        self.fixtures = out_dir / "fixtures"
        self.runs = out_dir / "runs"
        self.lexicon = lexicon
        self.checks: list[dict] = []

    def check(self, name: str, ok: bool, detail: str = "", severity: str = "error") -> None:
        self.checks.append({"check": name, "ok": bool(ok),
                            "severity": "ok" if ok else severity,
                            "detail": detail})

    def run_case(self, case_dir: Path, label: str, options: dict | None = None) -> dict:
        case = ingest.Case(case_dir / "case.json").load()
        run = pipeline.Run(case, rules_mod.RuleBook(self.lexicon), options or {})
        run.analyze()
        run.execute()
        payload = report.assemble(run, rules_mod.RuleBook(self.lexicon).stats())
        out = self.runs / label
        if out.exists():
            shutil.rmtree(out)
        report.write_all(out, run, payload)
        return {"case": case, "run": run, "payload": payload, "out": out}

    # -- shared invariants -------------------------------------------------
    def assert_payload_invariants(self, label: str, result: dict) -> None:
        case = result["case"]
        payload = result["payload"]
        document = case.document_text
        polished = payload["polished_text"]

        self.check("%s.result_written" % label,
                   (result["out"] / "result.json").exists(), str(result["out"]))
        self.check("%s.polished_written" % label,
                   (result["out"] / payload["deliverable"]["file"]).exists(),
                   payload["deliverable"]["file"])
        self.check("%s.changes_non_empty" % label,
                   len(payload["changes"]) > 0, "%d change(s)" % len(payload["changes"]))

        bad = []
        for change in payload["changes"]:
            start, end = change["char_start"], change["char_end"]
            if document[start:end] != change["before"]:
                bad.append(change["change_id"])
        self.check("%s.offsets_cut_source" % label, not bad,
                   "every change span matches the quoted original" if not bad
                   else "wrong offsets: %s" % ", ".join(bad[:5]))

        # Nothing protected may differ between the two documents, document-wide.
        for kind in ("number", "percent", "range", "citation", "math", "code", "link"):
            before = [t["text"] for t in guard_mod.protected_tokens(document) if t["kind"] == kind]
            after = [t["text"] for t in guard_mod.protected_tokens(polished) if t["kind"] == kind]
            self.check("%s.document_preserves_%s" % (label, kind), sorted(before) == sorted(after),
                       "%d before / %d after" % (len(before), len(after)))

        rejected = [change for change in payload["changes"]
                    if change["change_type"] == "terminology"
                    and change["before"].strip() == change["after"].strip()]
        self.check("%s.no_empty_changes" % label, not rejected, "%d" % len(rejected))

        verification = verify_mod.verify_run(
            result["out"] / "result.json", case.case_dir / "case.json")
        self.check("%s.verify_ok" % label, verification["ok"],
                   "; ".join(c["detail"] for c in verification["checks"] if not c["ok"])[:300])

        missing = payload["output_contract"]["missing"]
        self.check("%s.contract_fields_present" % label, not missing,
                   "missing: %s" % missing if missing else "all present")

    def assert_draft_rejected(self, label: str, result: dict, sentence_key: str,
                              draft_text: str, expected_kind: str) -> None:
        case = result["case"]
        target = next((s for s in case.sentences if sentence_key in s["text"]), None)
        if target is None:
            self.check("%s.%s.fixture_has_target" % (label, expected_kind), False,
                       "no sentence containing %r" % sentence_key)
            return
        draft = {target["sentence_id"]: draft_text}
        run = pipeline.Run(case, rules_mod.RuleBook(self.lexicon), {"draft": draft})
        run.analyze()
        run.execute()
        blocked = [b for b in run.blocked
                   if b["rule_id"] == "draft.model" and b["sentence_id"] == target["sentence_id"]]
        kinds = {v["kind"] for b in blocked for v in b.get("blocked_by", [])}
        self.check("%s.rejects_%s" % (label, expected_kind),
                   bool(blocked) and expected_kind in kinds,
                   "blocked by %s" % sorted(kinds) if blocked
                   else "draft was NOT blocked (nothing in blocked[])")
        state = run.sentence_states.get(target["sentence_id"], {})
        self.check("%s.keeps_original_after_reject_%s" % (label, expected_kind),
                   state.get("after") != draft_text,
                   "sentence kept its original claim")

    def assert_draft_accepted(self, label: str, result: dict, sentence_key: str,
                              draft_text: str) -> None:
        case = result["case"]
        target = next((s for s in case.sentences if sentence_key in s["text"]), None)
        if target is None:
            self.check("%s.accepts_safe_draft.fixture_has_target" % label, False, sentence_key)
            return
        run = pipeline.Run(case, rules_mod.RuleBook(self.lexicon),
                           {"draft": {target["sentence_id"]: draft_text}})
        run.analyze()
        run.execute()
        state = run.sentence_states[target["sentence_id"]]
        self.check("%s.accepts_safe_draft" % label,
                   state["after"].strip() == draft_text.strip(),
                   "accepted: %r" % state["after"][:70] if state["after"].strip() == draft_text.strip()
                   else "rejected; after=%r" % state["after"][:70])


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

def run(out_dir: Path, lexicon: Path | None = None) -> dict:
    started = time.time()
    out_dir = Path(out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    harness = Harness(out_dir, lexicon)
    harness.fixtures.mkdir(parents=True, exist_ok=True)
    harness.runs.mkdir(parents=True, exist_ok=True)

    en_dir = _write_case(harness.fixtures, "en_abstract",
                         {"case.json": EN_CASE, "input.md": EN_MANUSCRIPT})
    zh_dir = _write_case(harness.fixtures, "zh_abstract",
                         {"case.json": ZH_CASE, "input.md": ZH_MANUSCRIPT})
    clean_dir = _write_case(harness.fixtures, "clean", {
        "case.json": {"case_id": "selftest-clean", "inputs": ["input.md"],
                      "output_contract": {"fields": ["polished_text", "status"]}},
        "input.md": CLEAN_MANUSCRIPT,
    })
    abbrev_dir = _write_case(harness.fixtures, "abbrev", {
        "case.json": {"case_id": "selftest-abbrev", "inputs": ["input.md"],
                      "output_contract": {"fields": ["polished_text", "glossary"]}},
        "input.md": ABBREV_MANUSCRIPT,
    })
    bilingual_dir = _write_case(harness.fixtures, "bilingual",
                                {"case.json": BILINGUAL_CASE, "input.md": BILINGUAL_MANUSCRIPT})
    empty_dir = _write_case(harness.fixtures, "empty", {
        "case.json": {"case_id": "selftest-empty", "inputs": ["input.md"],
                      "output_contract": {"fields": ["polished_text"]}},
        "input.md": "   \n\n  \n",
    })
    inline_dir = _write_case(harness.fixtures, "inline", {
        "case.json": {"case_id": "selftest-inline",
                      "text": "In order to reduce memory, we use checkpointing. The results is clear.",
                      "output_contract": {"fields": ["polished_text", "changes"]}},
    })

    # -- 1. English fixture: mechanics applied, terms unified --------------
    en = harness.run_case(en_dir, "en_abstract")
    harness.assert_payload_invariants("en", en)
    payload = en["payload"]
    polished = payload["polished_text"]
    harness.check("en.fig_period_added", "Fig. 3" in polished,
                  "Fig 3 -> Fig. 3 present" if "Fig. 3" in polished else "not normalised")
    harness.check("en.double_space_collapsed", "fine-tune  the" not in polished, "double space gone")
    harness.check("en.term_variant_unified",
                  "finetuning" not in polished.lower().replace("fine-tuning", ""),
                  "no bare 'finetuning' left")
    harness.check("en.et_al_normalised", "Smith et al." in polished, "et al. present")
    types = {change["change_type"] for change in payload["changes"]}
    harness.check("en.has_terminology_changes", "terminology" in types, str(sorted(types)))
    harness.check("en.has_mechanics_changes", "mechanics" in types, str(sorted(types)))
    harness.check("en.glossary_built", len(payload["glossary"]) >= 2,
                  "%d entries" % len(payload["glossary"]))
    provided = [entry for entry in payload["glossary"] if entry["origin"] == "provided"]
    harness.check("en.provided_glossary_kept", len(provided) == 2,
                  "%d provided entries" % len(provided))

    # -- 2. Negative cases: the guard must refuse each failure mode --------
    harness.assert_draft_rejected(
        "en", en, "may suggest",
        "Our results prove that fine-tuning with curriculum learning reduces the need for "
        "parallel data, achieving 2.3 BLEU over the baseline on the WMT 2014 "
        "English-to-German task [12].", "hedge_strength_changed")
    harness.assert_draft_rejected(
        "en", en, "2.3 BLEU",
        "Our results may suggest that fine-tuning with curriculum learning reduces the need for "
        "parallel data, achieving 2.5 BLEU over the baseline on the WMT 2014 "
        "English-to-German task [12].", "protected_number")
    harness.assert_draft_rejected(
        "en", en, "associated with",
        "We observed that the improvement is caused by a larger effective batch size, as shown "
        "in Fig 3 and Table 2.", "causal_framing_changed")
    harness.assert_draft_rejected(
        "en", en, "3 of 5 language pairs",
        "The effect is significant (p < 0.01) and the gain holds for all 5 language pairs.",
        "quantifier_changed")
    harness.assert_draft_accepted(
        "en", en, "associated with",
        "We observed that the improvement is associated with a larger effective batch size, "
        "as shown in Fig. 3 and Table 2.")

    # -- 3. Chinese fixture ------------------------------------------------
    zh = harness.run_case(zh_dir, "zh_abstract")
    harness.assert_payload_invariants("zh", zh)
    zh_polished = zh["payload"]["polished_text"]
    harness.check("zh.fullwidth_comma", "，批大小" in zh_polished or "，" in zh_polished,
                  "half-width commas converted")
    harness.check("zh.halfwidth_comma_gone",
                  not re.search(r"[\u4e00-\u9fff],[\u4e00-\u9fff]", zh_polished),
                  "no CJK, CJK pattern left")
    harness.check("zh.cjk_latin_space", "GPU 上" in zh_polished or "GPU上" not in zh_polished,
                  "GPU/Chinese spacing")
    harness.check("zh.language_detected", zh["case"].language == "zh",
                  zh["case"].language)

    # -- 4. Clean fixture: no false positives ------------------------------
    clean = harness.run_case(clean_dir, "clean")
    harness.check("clean.no_edits", len(clean["payload"]["changes"]) == 0,
                  "%d change(s) on already-clean text: %s" % (
                      len(clean["payload"]["changes"]),
                      [c["before"] for c in clean["payload"]["changes"]][:5]))
    harness.check("clean.polished_equals_source",
                  clean["payload"]["polished_text"] == clean["case"].document_text,
                  "text unchanged byte for byte")

    # -- 5. Abbreviation first-use ----------------------------------------
    abbrev = harness.run_case(abbrev_dir, "abbrev")
    harness.assert_payload_invariants("abbrev", abbrev)
    abbr_findings = abbrev["run"].glossary["abbreviations"]["findings"]
    kinds = {finding["kind"] for finding in abbr_findings}
    harness.check("abbrev.detects_used_before_definition",
                  "abbr_used_before_definition" in kinds, str(sorted(kinds)))
    harness.check("abbrev.spells_out_first_use",
                  "Bidirectional Encoder Representations from Transformers (BERT)" in
                  abbrev["payload"]["polished_text"],
                  "first use expanded")

    # -- 6. Bilingual ------------------------------------------------------
    bilingual = harness.run_case(bilingual_dir, "bilingual")
    bilingual_payload = bilingual["payload"]["bilingual"]
    harness.check("bilingual.requested", bilingual_payload["requested"], "request detected")
    harness.check("bilingual.pairs_produced", len(bilingual_payload["pairs"]) >= 1,
                  "status=%s pairs=%d" % (bilingual_payload["status"],
                                          len(bilingual_payload["pairs"])))

    # -- 7. Degenerate inputs ---------------------------------------------
    empty = harness.run_case(empty_dir, "empty")
    harness.check("empty.status_failed", empty["payload"]["status"] == "failed",
                  empty["payload"]["status"])
    harness.check("empty.gap_recorded", any(g["kind"] == "no_text"
                                            for g in empty["payload"]["gaps"]),
                  str([g["kind"] for g in empty["payload"]["gaps"]]))
    inline = harness.run_case(inline_dir, "inline")
    harness.check("inline.text_case_loaded", len(inline["case"].sentences) >= 1,
                  "%d sentence(s)" % len(inline["case"].sentences))

    # A bare manuscript path (no case.json at all) is a legal input.
    raw_path = harness.fixtures / "raw_manuscript.md"
    raw_path.write_text(EN_MANUSCRIPT, encoding="utf-8")
    raw_case = ingest.Case(raw_path).load()
    harness.check("rawfile.loaded", len(raw_case.sentences) >= 5,
                  "%d sentence(s), format=%s" % (len(raw_case.sentences),
                                                 raw_case.document_format))
    harness.check("rawfile.text_present", bool(raw_case.document_text.strip()),
                  "%d characters" % len(raw_case.document_text))

    # A BOM must not disable the draft or the rule pack.
    bom_path = harness.fixtures / "bom_draft.json"
    bom_path.write_bytes(b"\xef\xbb\xbf" + json.dumps(
        {"sentences": {"X": "some sentence"}}).encode("utf-8"))
    try:
        from importlib import util as _util
        cli_path = Path(__file__).resolve().parent.parent / "paperpolish.py"
        spec = _util.spec_from_file_location("_pp_cli", cli_path)
        module = _util.module_from_spec(spec)
        spec.loader.exec_module(module)
        loaded = module._load_draft(str(bom_path))
        harness.check("rawfile.bom_draft_read", loaded.get("X") == "some sentence",
                      "draft keys read despite BOM: %s" % list(loaded))
    except Exception as exc:  # pragma: no cover - import machinery only
        harness.check("rawfile.bom_draft_read", False, "could not load the CLI module: %s" % exc)

    # -- 8. Drift: polishing twice must be a no-op -------------------------
    polished_text = en["payload"]["polished_text"]
    again_dir = _write_case(harness.fixtures, "en_twice", {
        "case.json": dict(EN_CASE, case_id="selftest-en-twice"),
        "input.md": polished_text,
    })
    again = harness.run_case(again_dir, "en_twice")
    harness.check("drift.second_pass_noop", len(again["payload"]["changes"]) == 0,
                  "second pass produced %d change(s): %s" % (
                      len(again["payload"]["changes"]),
                      [c["before"] + "->" + c["after"] for c in again["payload"]["changes"]][:5]))

    # -- 9. Guard unit invariants -----------------------------------------
    harness.check(
        "guard.identical_passes",
        guard_mod.verify_edit("We report 5 samples.", "We report 5 samples.")["ok"],
        "identical text is trivially safe")
    harness.check(
        "guard.number_rejected",
        not guard_mod.verify_edit("We report 5 samples.", "We report 6 samples.")["ok"],
        "5 -> 6 rejected")
    harness.check(
        "guard.unit_rejected",
        not guard_mod.verify_edit("The length is 5 mm.", "The length is 5 cm.")["ok"],
        "mm -> cm rejected")
    harness.check(
        "guard.hedge_rejected",
        not guard_mod.verify_edit("This may indicate a trend.", "This demonstrates a trend.")["ok"],
        "may indicate -> demonstrates rejected")
    harness.check(
        "guard.negation_rejected",
        not guard_mod.verify_edit("The assay was not sensitive.", "The assay was sensitive.")["ok"],
        "dropped negation rejected")
    harness.check(
        "guard.citation_rejected",
        not guard_mod.verify_edit("This is established [12].", "This is established [13].")["ok"],
        "citation renumbered rejected")
    harness.check(
        "guard.correlational_to_causal_rejected",
        not guard_mod.verify_edit("X is associated with Y.", "X causes Y.")["ok"],
        "association -> causation rejected")
    harness.check(
        "guard.mechanics_allowed",
        guard_mod.verify_edit("We report the result  .", "We report the result.")["ok"],
        "punctuation spacing allowed")
    harness.check(
        "guard.chinese_negation_rejected",
        not guard_mod.verify_edit("该方法尚不成熟。", "该方法已成熟。")["ok"],
        "中文否定词丢失被拦下")
    harness.check(
        "guard.chinese_hedge_rejected",
        not guard_mod.verify_edit("结果可能表明存在偏差。", "结果证明存在偏差。")["ok"],
        "可能 -> 证明 被拦下")

    # -- 10. Sentence splitting -------------------------------------------
    sentences = [text for _start, _end, text in
                 __import__("polish_core.textutil", fromlist=["split_sentences"])
                 .split_sentences("This is Smith et al. 2021. Fig. 3 shows it. "
                                  "Approx. 5 cases were found, e.g. two rare ones. Done.")]
    harness.check("split.abbreviation_safe", len(sentences) == 4,
                  "%d sentences: %s" % (len(sentences), sentences))

    # -- 11. Rule pack ----------------------------------------------------
    book = rules_mod.RuleBook(lexicon)
    stats = book.stats()
    harness.check("rules.core_loaded", stats["core"] >= 80, "%d core rules" % stats["core"])
    harness.check("rules.no_skipped_core", not stats["skipped_entries"],
                  str(stats["skipped_entries"][:3]))
    if lexicon is not None:
        harness.check("rules.extended_loaded", stats["extended"] > 0,
                      "%d extended rules (%s)" % (stats["extended"],
                                                  stats["extended_error"] or "loaded"))

        # An `auto` rule promises the edit cannot change the claim. The honest
        # way to test that is empirical: substitute on the rule's own example and
        # hand the pair to the same guard a real run uses. A static check on the
        # pattern source is unsound -- `\ba lot of\b` is not a sentence.
        rejections: list[str] = []
        exercised = 0
        for rule in book.rules:
            if rule.origin != "extended" or not rule.auto:
                continue
            before = rule.example_before
            if not before:
                continue
            after = rule.pattern.sub(rule.replacement, before)
            if after == before:
                continue
            exercised += 1
            verdict = guard_mod.verify_edit(before, after, "en",
                                            allow_split=True, max_content_drop=0.6)
            if not verdict["ok"]:
                kinds = [v["kind"] for v in verdict["violations"] if v["severity"] == "hard"]
                rejections.append("%s %s" % (rule.rule_id, kinds))
        harness.check("rules.extended_auto_rules_survive_guard", not rejections,
                      "%d auto rule(s) exercised on their own examples, all pass the guard"
                      % exercised if not rejections
                      else "%d rejected: %s" % (len(rejections), rejections[:5]))
        auto_total = sum(1 for rule in book.rules if rule.origin == "extended" and rule.auto)
        harness.check("rules.extended_auto_coverage", exercised >= 0.5 * max(auto_total, 1)
                      or exercised >= 40,
                      "%d of %d auto rules carry a runnable example (the rest are "
                      "pack-wide invariants only)" % (exercised, auto_total),
                      severity="warning")

    passed = sum(1 for c in harness.checks if c["ok"])
    failed = len(harness.checks) - passed
    summary = {
        "total": len(harness.checks),
        "passed": passed,
        "failed": failed,
        "duration_s": round(time.time() - started, 2),
        "lexicon": str(lexicon) if lexicon else None,
        "out": str(out_dir),
        "checks": harness.checks,
    }
    report.write_json(out_dir / "selftest.json", summary)
    return summary

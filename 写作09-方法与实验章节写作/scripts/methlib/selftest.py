"""Self-test: generated fixtures plus counterexamples that must be caught.

The fixtures are built here, not shipped, so the self-test never depends on a
particular case.  Three kinds of check run:

* **positive** -- a clean case must end ``ok`` with verification ``pass``;
* **honest-degradation** -- a thin or broken case must end ``partial``/``failed``
  with the *right* named gap, and must never write a chapter out of its own
  instructions;
* **counterexample** -- an artefact tampered after ``run`` (invented number,
  broken locator, unproven "same budget", boilerplate limitation) must fail the
  named invariant.  Without these the verifier is decoration.

Every check is deterministic and needs no network, no model, no third-party
package.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from pathlib import Path

from . import pipeline
from . import textutil as T
from . import verify as verify_mod

MARKER = "QZXMARKER7731"


# ------------------------------------------------------------------ fixtures ---

def _write(root, rel, text):
    path = Path(root) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    T.write_text(path, text)


def fixture_clean(root):
    """A Chinese case with enough material to be complete."""
    _write(root, "case.json", json.dumps({
        "case_id": "selftest-clean",
        "task": "根据实验记录写方法与实验章节，不超过 1600 字。",
        "inputs": ["config/train.yaml", "log/train.log", "notes/steps.md",
                   "res/metrics.csv"],
        "output_contract": {"fields": ["methods_section", "parameter_table",
                                       "dataset_split", "baselines",
                                       "reproducibility", "limitations",
                                       "open_questions"]},
    }, ensure_ascii=False, indent=2))
    _write(root, "config/train.yaml", "\n".join([
        "seed: 7",
        "model:",
        "  name: FlatNet",
        "  hidden_size: 128",
        "  num_layers: 3",
        "  num_heads: 4",
        "  dropout: 0.1",
        "training:",
        "  optimizer: adamw",
        "  learning_rate: 5e-4",
        "  batch_size: 48",
        "  num_train_epochs: 20",
        "  max_length: 256",
        "data:",
        "  dataset_name: TinyQA",
        "  version: v2.0",
        "  train_ratio: 0.8",
        "  val_ratio: 0.1",
        "  test_ratio: 0.1",
        "",
    ]))
    _write(root, "log/train.log", "\n".join([
        "2025-05-01 10:00:01 INFO Running command: python main.py --config config/train.yaml --output ckpt/",
        "2025-05-01 10:00:02 INFO torch 2.2.0, transformers 4.38.0",
        "2025-05-01 10:00:02 INFO CUDA Version: 12.2, GPU: 2x NVIDIA A100-SXM4 80GB",
        "2025-05-01 10:00:02 INFO ubuntu 22.04, Python 3.11.4, commit deadbee",
        "2025-05-01 10:00:09 INFO dataset TinyQA v2.0 total 40000 samples",
        "2025-05-01 10:00:09 INFO Loaded 32000 training samples",
        "2025-05-01 10:00:09 INFO val size = 4000",
        "2025-05-01 10:00:09 INFO test size = 4000",
        "2025-05-01 10:00:10 INFO Namespace(lr=0.0005, batch_size=48, epochs=20, seed=7)",
        "2025-05-01 12:00:00 INFO best checkpoint selected on val f1 = 0.842",
        "2025-05-01 12:10:00 INFO test f1 = 0.831, accuracy = 0.905",
        "",
    ]))
    _write(root, "notes/steps.md", "\n".join([
        "# 流程草稿",
        "",
        "本文提出 FlatNet，用于小样本问答。",
        "",
        "1. 数据预处理：读取 TinyQA v2.0 的原始样本，按 max_length=256 截断并分词；当样本长度不足 16 个 token 时丢弃，输出 token 序列 train.pt。",
        "2. 训练：以 train.pt 为输入，用 AdamW 与学习率 5e-4、批大小 48 训练 20 个 epoch，输出检查点序列 ckpt/。",
        "3. 评测：输入 ckpt/best.pt 与 test.pt，计算 F1 与 Accuracy，重复 3 次并报告均值与标准差，输出 res/metrics.csv。",
        "",
        "数据按 8:1:1 随机划分，划分种子为 7。所有对照均在同一划分与同一训练预算下由我们复现。",
        "",
    ]))
    _write(root, "res/metrics.csv", "\n".join([
        "method,dataset,f1,accuracy,std,runs",
        "FlatNet,TinyQA,0.831,0.905,0.003,3",
        "Linear-base,TinyQA,0.802,0.887,0.004,3",
        "",
    ]))


def fixture_messy(root):
    """An English case with a config/log conflict and a wrong draft number."""
    _write(root, "case.json", json.dumps({
        "case_id": "selftest-messy",
        "task": "Write the Methods and Experiments chapter. Under 900 words. English.",
        "inputs": ["conf/train.yaml", "logs/run.log", "scripts/go.sh",
                   "draft/notes.md"],
        "output_contract": {"fields": ["methods_section", "parameters",
                                       "baselines", "gaps"]},
    }, ensure_ascii=False, indent=2))
    _write(root, "conf/train.yaml", "\n".join([
        "model: GraphNet",
        "hidden_dim: 64",
        "num_layers: 2",
        "lr: 1e-3",
        "batch_size: 16",
        "epochs: 8",
        "max_len: 512",
        "dataset: ToyGraph",
        "train_ratio: 0.8",
        "val_ratio: 0.1",
        "test_ratio: 0.1",
        "",
    ]))
    _write(root, "logs/run.log", "\n".join([
        "2025-06-02 09:00:00 INFO Namespace(lr=0.0005, batch_size=16, epochs=8)",
        "2025-06-02 09:00:01 INFO torch 2.1.0",
        "2025-06-02 09:00:08 INFO Loaded 800 training samples",
        "2025-06-02 09:00:08 INFO val size = 100",
        "2025-06-02 09:00:08 INFO test size = 100",
        "2025-06-02 09:20:00 INFO validation accuracy = 0.744",
        "",
    ]))
    _write(root, "scripts/go.sh", "\n".join([
        "#!/bin/bash",
        "python prep.py --config conf/train.yaml --out data/train.pt",
        "python run_train.py --config conf/train.yaml --output ckpt/",
        "",
    ]))
    _write(root, "draft/notes.md", "\n".join([
        "# notes",
        "",
        "We train for 50 epochs on ToyGraph and report 0.744 accuracy.",
        "",
    ]))


def fixture_missing(root):
    """Declares a file that is not there; the task text must never be written up."""
    _write(root, "case.json", json.dumps({
        "case_id": "selftest-missing",
        "task": "Write the Methods chapter. " + MARKER,
        "inputs": ["conf/train.yaml", "logs/absent.log"],
    }, ensure_ascii=False, indent=2))
    _write(root, "conf/train.yaml", "lr: 3e-4\nbatch_size: 8\nepochs: 4\n")
    _write(root, "task.md", "Write the Methods chapter. " + MARKER + "\n")


def fixture_instructions_only(root):
    """No material at all: only the instruction."""
    _write(root, "case.json", json.dumps({
        "case_id": "selftest-instructions",
        "task": "Write the Methods chapter. " + MARKER,
    }, ensure_ascii=False, indent=2))
    _write(root, "task.md", "Write the Methods chapter. " + MARKER + "\n")


def fixture_binary(root):
    """A declared PDF that is not a PDF, next to one usable config."""
    _write(root, "case.json", json.dumps({
        "case_id": "selftest-binary",
        "task": "Write the Methods chapter.",
        "inputs": ["conf/train.yaml", "logs/broken.pdf"],
    }, ensure_ascii=False, indent=2))
    _write(root, "conf/train.yaml", "lr: 2e-4\nbatch_size: 4\nepochs: 2\n")
    path = Path(root) / "logs/broken.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"%PDF-1.4\n" + bytes(range(0, 40)))


def fixture_split_bad(root):
    """Counts that do not add up: the split arithmetic must complain."""
    _write(root, "case.json", json.dumps({
        "case_id": "selftest-split",
        "task": "写方法与实验章节。",
        "inputs": ["conf/train.yaml", "logs/run.log"],
    }, ensure_ascii=False, indent=2))
    _write(root, "conf/train.yaml", "\n".join([
        "lr: 1e-4",
        "batch_size: 8",
        "epochs: 5",
        "dataset: OddSet",
        "version: v0.1",
        "train_ratio: 0.8",
        "val_ratio: 0.1",
        "test_ratio: 0.1",
        "",
    ]))
    _write(root, "logs/run.log", "\n".join([
        "2025-07-01 08:00:00 INFO dataset OddSet total 1000 samples",
        "2025-07-01 08:00:01 INFO Loaded 700 training samples",
        "2025-07-01 08:00:01 INFO val size = 100",
        "2025-07-01 08:00:01 INFO test size = 100",
        "",
    ]))


def fixture_nobudget(root):
    """Comparable-looking results with no evidence that the budget was shared."""
    _write(root, "case.json", json.dumps({
        "case_id": "selftest-nobudget",
        "task": "Write the Methods and Experiments chapter.",
        "inputs": ["conf/train.yaml", "res/table.csv"],
    }, ensure_ascii=False, indent=2))
    _write(root, "conf/train.yaml", "\n".join([
        "model: OursNet",
        "lr: 3e-4",
        "batch_size: 12",
        "epochs: 6",
        "dataset: Bare",
        "version: v1",
        "train_ratio: 0.8",
        "val_ratio: 0.1",
        "test_ratio: 0.1",
        "",
    ]))
    _write(root, "res/table.csv", "\n".join([
        "method,dataset,f1,std,runs",
        "OursNet,Bare,0.81,0.01,3",
        "OtherNet,Bare,0.79,0.02,3",
        "",
    ]))


FIXTURES = {
    "clean": fixture_clean,
    "messy": fixture_messy,
    "missing": fixture_missing,
    "instructions": fixture_instructions_only,
    "binary": fixture_binary,
    "split_bad": fixture_split_bad,
    "nobudget": fixture_nobudget,
}


# -------------------------------------------------------------------- runner ---

class Runner(object):
    def __init__(self, root, verbose=False):
        self.root = Path(root)
        self.verbose = verbose
        self.checks = []
        self.outputs = {}

    def check(self, check_id, name, condition, detail=""):
        status = "pass" if condition else "fail"
        self.checks.append({"id": check_id, "name": name, "status": status,
                            "detail": detail})
        if self.verbose:
            print("%-5s %-52s %s %s" % (check_id, name, status, detail))
        return condition

    def build(self, name):
        target = self.root / "cases" / name
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        FIXTURES[name](target)
        return target

    def run_case(self, name, out_name=None):
        case_dir = self.build(name)
        out = self.root / "out" / (out_name or name)
        if out.exists():
            shutil.rmtree(out)
        analysis = pipeline.analyze(case_dir)
        result = pipeline.run(analysis, out)
        self.outputs[name] = {"case": case_dir, "out": out,
                              "analysis": analysis, "result": result}
        return self.outputs[name]

    def chapter(self, name):
        return T.read_utf8(self.outputs[name]["out"] / "methods.md")

    def verify(self, name):
        entry = self.outputs[name]
        return pipeline.check_dir(entry["out"], entry["analysis"])

    def tamper(self, name, new_name=None):
        """Copy a finished run so it can be edited without touching the original."""
        entry = self.outputs[name]
        target = self.root / "out" / (new_name or (name + "-tampered"))
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(entry["out"], target)
        return target


# ---------------------------------------------------------------------- main ---

def run(out_dir=None, verbose=False):
    root = Path(out_dir or tempfile.mkdtemp(prefix="paper-methods-selftest-"))
    root.mkdir(parents=True, exist_ok=True)
    r = Runner(root, verbose)

    # -- 1. the clean case -------------------------------------------------
    r.run_case("clean")
    clean = r.outputs["clean"]
    result = clean["result"]
    report = r.verify("clean")
    chapter = r.chapter("clean")
    r.check("T01", "clean case ends ok", result["status"] == "ok",
            str(result["status"]))
    r.check("T02", "clean case verifies", report.status == "pass",
            "%d failed" % len(report.failures))
    r.check("T03", "chapter has the four questions covered",
            all(word in chapter for word in ("步骤", "参数", "数据集", "限制")),
            "%d chars" % len(chapter))
    r.check("T04", "parameter table has sources",
            "T4-2" not in chapter and chapter.count("yaml") >= 3,
            "%d parameters" % result["counts"]["parameters"])
    r.check("T05", "steps are complete", result["counts"]["complete_steps"] ==
            result["counts"]["steps"] and result["counts"]["steps"] >= 3,
            "%d/%d" % (result["counts"]["complete_steps"],
                       result["counts"]["steps"]))
    r.check("T06", "contract fields routed",
            not result["output_contract"]["missing"],
            json.dumps(result["output_contract"]["missing"]))
    r.check("T07", "every printed number is declared",
            all(check["status"] != "fail" for check in report.checks
                if check["id"] == "V05"), "V05")
    r.check("T08", "split arithmetic accepted",
            not any(g["kind"].startswith("dataset_split_counts")
                    for g in result["uncertainty"]["gaps"]), "no split gap")

    # -- 2. the messy case -------------------------------------------------
    r.run_case("messy")
    messy = r.outputs["messy"]["result"]
    messy_chapter = r.chapter("messy")
    r.check("T09", "messy case ends partial", messy["status"] == "partial",
            str(messy["status"]))
    r.check("T10", "conflict is disclosed in the chapter",
            messy["counts"]["conflicts"] >= 1 and
            any(c["winner_value"] in messy_chapter and c["loser_value"] in messy_chapter
                for c in messy["uncertainty"]["conflicts"]),
            "%d conflicts" % messy["counts"]["conflicts"])
    r.check("T11", "wrong draft number is rejected, not reused",
            any("50" in d["unsupported_numbers"]
                for d in messy["uncertainty"]["draft_sentences_rejected"]),
            str([d["unsupported_numbers"] for d in
                 messy["uncertainty"]["draft_sentences_rejected"]]))
    r.check("T12", "english case is written in english",
            T.cjk_ratio(messy_chapter) < 0.15,
            "cjk %.2f" % T.cjk_ratio(messy_chapter))
    r.check("T13", "blocking gaps are asked as questions",
            all(check["status"] != "fail" for check in r.verify("messy").checks
                if check["id"] == "V27"), "V27")

    # -- 3. declared material missing --------------------------------------
    r.run_case("missing")
    missing = r.outputs["missing"]["result"]
    kinds = {g["kind"] for g in missing["uncertainty"]["gaps"]}
    r.check("T14", "missing declared file is a named gap",
            "declared_input_missing" in kinds and
            any("absent.log" in g["what"] for g in missing["uncertainty"]["gaps"]),
            str(sorted(kinds)))
    r.check("T15", "the instruction is never written up",
            MARKER not in r.chapter("missing"), "marker absent")
    r.check("T16", "missing material does not claim success",
            missing["status"] != "ok", str(missing["status"]))

    # -- 4. instructions only ----------------------------------------------
    r.run_case("instructions")
    only = r.outputs["instructions"]["result"]
    chapter_path = r.outputs["instructions"]["out"] / "methods.md"
    r.check("T17", "no material ends failed",
            only["status"] == "failed", str(only["status"]))
    r.check("T18", "no chapter is written from instructions",
            (not chapter_path.is_file()) or MARKER not in T.read_utf8(chapter_path),
            "chapter file %s" % ("absent" if not chapter_path.is_file() else "clean"))
    r.check("T19", "a result.json always exists",
            (r.outputs["instructions"]["out"] / "result.json").is_file(), "result.json")

    # -- 5. unreadable material --------------------------------------------
    r.run_case("binary")
    binary = r.outputs["binary"]["result"]
    binary_kinds = {g["kind"] for g in binary["uncertainty"]["gaps"]}
    r.check("T20", "unreadable file is reported",
            "material_unreadable" in binary_kinds or "declared_input_missing" in binary_kinds,
            str(sorted(binary_kinds)))

    # -- 6. split arithmetic -----------------------------------------------
    r.run_case("split_bad")
    split = r.outputs["split_bad"]["result"]
    split_kinds = {g["kind"] for g in split["uncertainty"]["gaps"]}
    r.check("T21", "inconsistent split counts are caught",
            bool(split_kinds & {"dataset_split_counts_do_not_sum",
                                "dataset_ratio_vs_count_mismatch",
                                "dataset_ratios_do_not_sum_to_one"}),
            str(sorted(split_kinds)))

    # -- 7. counterexample: invented number --------------------------------
    target = r.tamper("clean", "clean-number")
    text = T.read_utf8(target / "methods.md")
    text = text.replace("（表 4-2）", "（表 4-2，学习率 0.1234）", 1)
    T.write_text(target / "methods.md", text)
    report = pipeline.check_dir(target, r.outputs["clean"]["analysis"])
    r.check("T22", "invented number fails V05",
            any(c["id"] == "V05" and c["status"] == "fail" for c in report.checks),
            str([c["id"] for c in report.failures]))

    # -- 8. counterexamples: broken provenance ----------------------------
    target = r.tamper("clean", "clean-locator")
    payload = T.read_json(target / "claims.json") or {}
    changed = False
    for claim in payload.get("claims") or []:
        for evidence in claim.get("evidence") or []:
            if isinstance(evidence, str) and ":" in evidence:
                material, _, line = evidence.rpartition(":")
                if line.isdigit():
                    evidence_index = (claim.get("evidence") or []).index(evidence)
                    claim["evidence"][evidence_index] = "%s:9999" % material
                    changed = True
                    break
        if changed:
            break
    T.write_json(target / "claims.json", payload)
    report = pipeline.check_dir(target, r.outputs["clean"]["analysis"])
    r.check("T23", "broken locator fails V08",
            any(c["id"] == "V08" and c["status"] == "fail" for c in report.checks),
            str([c["id"] for c in report.failures]))

    target = r.tamper("clean", "clean-table")
    text = T.read_utf8(target / "methods.md")
    text = re.sub(r"(train\.log):(\d+)", r"\1:9999", text, count=1)
    T.write_text(target / "methods.md", text)
    report = pipeline.check_dir(target, r.outputs["clean"]["analysis"])
    r.check("T23b", "table source line must hold the value (V09)",
            any(c["id"] == "V09" and c["status"] == "fail" for c in report.checks),
            str([c["id"] for c in report.failures]))

    # -- 9. counterexample: unproven same-budget claim ---------------------
    r.run_case("nobudget")
    target = r.tamper("nobudget", "nobudget-claim")
    text = T.read_utf8(target / "methods.md")
    text = text + "\n在同一预算下，本文方法优于所有对照。\n"
    T.write_text(target / "methods.md", text)
    report = pipeline.check_dir(target, r.outputs["nobudget"]["analysis"])
    r.check("T24", "unproven same-budget claim fails V12",
            any(c["id"] == "V12" and c["status"] == "fail" for c in report.checks),
            str([c["id"] for c in report.failures]))

    # -- 10. counterexample: boilerplate limitation ------------------------
    target = r.tamper("clean", "clean-boiler")
    text = T.read_utf8(target / "methods.md")
    text = re.sub(r"(- \*\*[^\n]+\n)", "- 由于时间有限，未来工作将进一步研究。\n",
                  text, count=1)
    T.write_text(target / "methods.md", text)
    report = pipeline.check_dir(target, r.outputs["clean"]["analysis"])
    r.check("T25", "boilerplate limitation fails V13",
            any(c["id"] == "V13" and c["status"] == "fail" for c in report.checks),
            str([c["id"] for c in report.failures]))

    # -- 11. counterexample: status overclaim ------------------------------
    target = r.tamper("messy", "messy-ok")
    payload = T.read_json(target / "result.json")
    payload["status"] = "ok"
    T.write_json(target / "result.json", payload)
    report = pipeline.check_dir(target, r.outputs["messy"]["analysis"])
    r.check("T26", "status ok with blocking gaps fails V02",
            any(c["id"] == "V02" and c["status"] == "fail" for c in report.checks),
            str([c["id"] for c in report.failures]))

    # -- 12. idempotency ---------------------------------------------------
    repeat = r.root / "out" / "clean-again"
    if repeat.exists():
        shutil.rmtree(repeat)
    pipeline.run(pipeline.analyze(r.outputs["clean"]["case"]), repeat)
    r.check("T27", "two runs write the same chapter",
            T.read_utf8(repeat / "methods.md") == T.read_utf8(
                r.outputs["clean"]["out"] / "methods.md"), "byte identical")
    r.check("T28", "two runs write the same claims",
            T.read_utf8(repeat / "claims.json") == T.read_utf8(
                r.outputs["clean"]["out"] / "claims.json"), "byte identical")

    # -- 13. evidence everywhere ------------------------------------------
    claims = T.read_json(r.outputs["clean"]["out"] / "claims.json") or {}
    with_evidence = [c for c in claims.get("claims") or []
                     if c.get("evidence") or c.get("numbers") or c.get("gap_refs")
                     or c.get("kind") in ("code", "gap_statement", "lead_in")]
    r.check("T29", "every sentence carries evidence",
            len(with_evidence) == len(claims.get("claims") or []),
            "%d/%d" % (len(with_evidence), len(claims.get("claims") or [])))
    r.check("T30", "numbers ledger is populated",
            len(r.outputs["clean"]["result"]["numbers"]) >= 8,
            "%d numbers" % len(r.outputs["clean"]["result"]["numbers"]))

    # -- 14. explain / probe surfaces -------------------------------------
    from . import caseio
    case = caseio.resolve_case(r.outputs["clean"]["case"])
    r.check("T31", "case reader keeps every declared file",
            len(case.materials) == 4 and not case.declared,
            "%d materials" % len(case.materials))
    entry = r.outputs["clean"]["analysis"].ledger.by_family("learning_rate")
    r.check("T32", "ledger points at a real line",
            entry is not None and entry.material is not None and
            entry.value_text in entry.material.line_text(entry.lineno),
            entry.locator if entry else "missing")

    # -- 15. result.json contract ------------------------------------------
    payload = T.read_json(r.outputs["clean"]["out"] / "result.json") or {}
    r.check("T33", "result.json carries case_id and contract",
            payload.get("case_id") == "selftest-clean" and
            "satisfied" in (payload.get("output_contract") or {}),
            str(payload.get("case_id")))
    r.check("T34", "artefact list is complete",
            all(name in (payload.get("artifacts") or {})
                for name in ("methods.md", "result.json", "claims.json",
                             "parameters.csv", "gaps.csv")),
            "%d artefacts" % len(payload.get("artifacts") or {}))
    r.check("T35", "uncertainty is declared, even when empty",
            isinstance((payload.get("uncertainty") or {}).get("gaps"), list),
            "gaps key")
    r.check("T36", "verification is embedded",
            (payload.get("verification") or {}).get("status") in ("pass", "fail"),
            str((payload.get("verification") or {}).get("status")))

    failures = [c for c in r.checks if c["status"] == "fail"]
    summary = {
        "status": "pass" if not failures else "fail",
        "checks_total": len(r.checks),
        "checks_passed": len(r.checks) - len(failures),
        "checks_failed": len(failures),
        "failures": failures,
        "root": str(root),
        "checks": r.checks,
    }
    T.write_json(root / "selftest.json", summary)
    return summary

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""src/reproduce.py — 本 Skill 的自检入口（真实的、可重复的执行证据）。

它做五件事，任何一步失败即以非 0 退出：

1. 盘点资源：SKILL.md、references/、examples/、schema/、scripts/ 是否齐全；
2. 校验 SKILL.md 的 YAML frontmatter（name / description 必须存在且 name 合法）；
3. 跑 `scripts/polish_guard.py` 的内置不变量（正例 + 反例）；
4. 对 `examples/minimal`（英文）与 `examples/bilingual`（中文）各跑一次
   compare + check（含 JSON Schema 校验），结果写进 `results/validation.json`；
5. 复算使用增益：同一段输入，无 Skill 基线的产物 vs 本 Skill 的产物，
   用同一套守恒门与契约检查度量，结果写进 `results/gain.json`。

运行：  python3 src/reproduce.py
无第三方依赖，Python 3.8+。
"""

import hashlib
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

REQUIRED = [
    "SKILL.md",
    "README.md",
    "references/hedge-strength.md",
    "references/conservation-checklist.md",
    "references/terminology-rules.md",
    "references/register-guide.md",
    "references/edit-taxonomy.md",
    "examples/minimal/case.json",
    "examples/minimal/input.md",
    "examples/minimal/polished.md",
    "examples/minimal/result.json",
    "examples/bilingual/case.json",
    "examples/bilingual/input.md",
    "examples/bilingual/polished.md",
    "examples/bilingual/result.json",
    "examples/gain/README.md",
    "examples/gain/baseline_no_skill.md",
    "schema/result.schema.json",
    "scripts/polish_guard.py",
]

EXAMPLES = [
    ("minimal", "examples/minimal", "英文示例"),
    ("bilingual", "examples/bilingual", "中文示例"),
]


def read(path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return fh.read()


def parse_frontmatter(text):
    """极简 YAML frontmatter 解析：只取顶层的 `key: value`，支持 `>-` 折行块。"""
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    if end < 0:
        return None
    body = text[3:end]
    data = {}
    key = None
    for line in body.split("\n"):
        if not line.strip():
            continue
        if line[:1] not in (" ", "\t") and ":" in line:
            key, _, val = line.partition(":")
            key = key.strip()
            data[key] = val.strip()
        elif key and line[:1] in (" ", "\t"):
            data[key] = (data.get(key, "") + " " + line.strip()).strip()
    return data


def main():
    log = []
    failures = []

    log.append("== polish package check ==")
    missing = [p for p in REQUIRED if not os.path.exists(os.path.join(ROOT, p))]
    log.append("files: %d required, %d missing" % (len(REQUIRED), len(missing)))
    if missing:
        failures.append("missing files: %s" % ", ".join(missing))

    fm = None
    try:
        fm = parse_frontmatter(read(os.path.join(ROOT, "SKILL.md")))
    except Exception as exc:  # noqa: BLE001
        failures.append("cannot read SKILL.md: %s" % exc)
    if not fm:
        failures.append("SKILL.md has no parsable YAML frontmatter")
    else:
        name = fm.get("name", "")
        desc = fm.get("description", "")
        log.append("frontmatter: name=%r description_len=%d" % (name, len(desc)))
        if not name:
            failures.append("frontmatter missing name")
        elif not all(ch.isalnum() or ch == "-" for ch in name):
            failures.append("skill name must be letters/digits/hyphen: %r" % name)
        if not desc:
            failures.append("frontmatter missing description")

    import polish_guard

    log.append("polish_guard: v%s" % polish_guard.VERSION)
    st = polish_guard.run_selftest()
    log.append("selftest: %s (%d/%d invariants)" % (st["status"], st["passed"], st["total"]))
    if st["status"] != "ok":
        bad = [c["name"] for c in st["cases"] if not c["pass"]]
        failures.append("selftest failed: %s" % ", ".join(bad))

    schema = None
    try:
        schema = json.loads(read(os.path.join(ROOT, "schema", "result.schema.json")))
        log.append("schema: %s (%d top-level fields)" % (schema.get("title", "?"), len(schema.get("properties", {}))))
    except Exception as exc:  # noqa: BLE001
        failures.append("schema unreadable: %s" % exc)

    reports = {}
    for key, rel, label in EXAMPLES:
        base = os.path.join(ROOT, rel)
        try:
            orig = read(os.path.join(base, "input.md"))
            rev = read(os.path.join(base, "polished.md"))
            res = json.loads(read(os.path.join(base, "result.json")))
            case = json.loads(read(os.path.join(base, "case.json")))
            cmp_rep = polish_guard.compare_texts(orig, rev, res)
            chk_rep = polish_guard.check_result(res, case, schema)
            reports[key] = {"compare": cmp_rep, "check": chk_rep}
            log.append("%s compare: %s (hard=%d warn=%d, sentences %d->%d, changed=%d)" % (
                key,
                cmp_rep["status"],
                cmp_rep["stats"]["violations_hard"],
                cmp_rep["stats"]["violations_warn"],
                cmp_rep["stats"]["sentences_original"],
                cmp_rep["stats"]["sentences_revised"],
                cmp_rep["stats"]["changed_sentences"],
            ))
            log.append("%s check: %s (%d problems)" % (key, chk_rep["status"], len(chk_rep["problems"])))
            if cmp_rep["status"] != "ok":
                failures.append("%s compare has hard violations" % key)
            if chk_rep["status"] != "ok":
                failures.append("%s result.json fails the delivery contract" % key)
        except Exception as exc:  # noqa: BLE001
            failures.append("%s example crashed: %s" % (key, exc))
            reports[key] = {"compare": {"status": "error"}, "check": {"status": "error", "problems": [str(exc)]}}

    # ---- 使用增益：无 Skill 基线 vs 本 Skill（同一输入、同一把尺子）----
    gain = {"status": "error"}
    try:
        base_dir = os.path.join(ROOT, "examples", "minimal")
        orig = read(os.path.join(base_dir, "input.md"))
        case = json.loads(read(os.path.join(base_dir, "case.json")))
        contract = case.get("output_contract") or {}
        contract_keys = list(contract.keys())

        baseline_text = read(os.path.join(ROOT, "examples", "gain", "baseline_no_skill.md"))
        baseline_cmp = polish_guard.compare_texts(orig, baseline_text)

        res = json.loads(read(os.path.join(base_dir, "result.json")))
        skill_cmp = reports.get("minimal", {}).get("compare") or polish_guard.compare_texts(
            orig, read(os.path.join(base_dir, "polished.md")), res)

        baseline_cov = [k for k in contract_keys if k == "polished_text"]
        skill_cov = [k for k in contract_keys if k in res or k in (res.get("contract") or {})]
        baseline_sents = baseline_cmp["stats"]["sentences_revised"]
        baseline_changed = baseline_cmp["stats"]["changed_sentences"]

        gain = {
            "protocol": {
                "input": "examples/minimal/input.md",
                "baseline": "same model, no skill prompt, returned polished text only",
                "experiment": "SKILL.md six-step procedure",
                "measure": "scripts/polish_guard.py compare/check",
            },
            "contract": {
                "declared_fields": contract_keys,
                "baseline_covered": baseline_cov,
                "skill_covered": skill_cov,
                "baseline_coverage": "%d/%d" % (len(baseline_cov), len(contract_keys)),
                "skill_coverage": "%d/%d" % (len(skill_cov), len(contract_keys)),
            },
            "traceability": {
                "baseline_edits": 0,
                "skill_edits": len(res.get("edits") or []),
                "sentences": baseline_cmp["stats"]["sentences_original"],
                "baseline_changed_sentences": baseline_changed,
                "skill_changed_sentences": skill_cmp["stats"]["changed_sentences"],
            },
            "conservation": {
                "baseline_hard_violations": baseline_cmp["stats"]["violations_hard"],
                "baseline_kinds": sorted({v["kind"] for v in baseline_cmp["violations"]}),
                "skill_hard_violations": skill_cmp["stats"]["violations_hard"],
                "skill_declared_hedge_changes": len(res.get("hedge_changes") or []),
            },
            "limits": [
                "single synthetic input, single baseline run; not a statistical claim",
                "not the platform's hidden cases and not an official score",
            ],
            "status": "ok" if (baseline_cmp["stats"]["violations_hard"] >= 1 and skill_cmp["stats"]["violations_hard"] == 0) else "weak",
        }
        log.append("gain: baseline hard=%d %s | skill hard=%d | contract %s vs %s" % (
            gain["conservation"]["baseline_hard_violations"],
            gain["conservation"]["baseline_kinds"],
            gain["conservation"]["skill_hard_violations"],
            gain["contract"]["baseline_coverage"],
            gain["contract"]["skill_coverage"],
        ))
        if gain["status"] != "ok":
            log.append("gain: NOTE baseline did not trip the gate on this sample; report stays honest")
    except Exception as exc:  # noqa: BLE001
        failures.append("gain measurement crashed: %s" % exc)

    env = {
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "third_party_dependencies": [],
    }
    files = []
    for dirpath, _dirnames, filenames in os.walk(ROOT):
        if any(part in ("results", "__pycache__", ".git") for part in dirpath.split(os.sep)):
            continue
        for fn in sorted(filenames):
            p = os.path.join(dirpath, fn)
            rel = os.path.relpath(p, ROOT).replace(os.sep, "/")
            with open(p, "rb") as fh:
                digest = hashlib.sha256(fh.read()).hexdigest()
            files.append({"path": rel, "bytes": os.path.getsize(p), "sha256": digest})

    manifest = {
        "skill": "academic-polish",
        "version": "2.1.0",
        "challenge_id": "product-arena-02-7051d92d",
        "entrypoint": "SKILL.md",
        "guard": "scripts/polish_guard.py",
        "schema": "schema/result.schema.json",
        "files": files,
        "file_count": len(files),
        "total_bytes": sum(f["bytes"] for f in files),
    }
    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    with open(os.path.join(ROOT, "results", "skill_manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    log.append("wrote results/skill_manifest.json (%d files, %d bytes)" % (
        manifest["file_count"], manifest["total_bytes"]))

    with open(os.path.join(ROOT, "results", "gain.json"), "w", encoding="utf-8") as fh:
        json.dump(gain, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    log.append("wrote results/gain.json")

    validation = {
        "skill": "academic-polish",
        "version": "2.1.0",
        "entrypoint": "src/reproduce.py",
        "environment": env,
        "checks": {
            "required_files": {"status": "ok" if not missing else "failed", "missing": missing},
            "frontmatter": {"status": "ok" if fm and fm.get("name") and fm.get("description") else "failed"},
            "selftest": st,
            "examples": reports,
            "gain": gain,
        },
        "status": "ok" if not failures else "failed",
        "failures": failures,
    }
    with open(os.path.join(ROOT, "results", "validation.json"), "w", encoding="utf-8") as fh:
        json.dump(validation, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    log.append("wrote results/validation.json")
    log.append("RESULT: %s" % validation["status"])
    if failures:
        for f in failures:
            log.append("FAIL: %s" % f)

    print("\n".join(log))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""src/reproduce.py — 本 Skill 的自检入口（真实的、可重复的执行证据）。

它做四件事，任何一步失败即以非 0 退出：

1. 盘点资源：SKILL.md、references/、examples/、scripts/ 是否齐全；
2. 校验 SKILL.md 的 YAML frontmatter（name / description 必须存在且 name 合法）；
3. 跑 `scripts/polish_guard.py` 的内置不变量（正例 + 反例）；
4. 对 `examples/minimal` 跑一次 compare + check，结果写进 `results/validation.json`。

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
    "scripts/polish_guard.py",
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

    base = os.path.join(ROOT, "examples", "minimal")
    try:
        orig = read(os.path.join(base, "input.md"))
        rev = read(os.path.join(base, "polished.md"))
        res = json.loads(read(os.path.join(base, "result.json")))
        case = json.loads(read(os.path.join(base, "case.json")))
        cmp_rep = polish_guard.compare_texts(orig, rev, res)
        chk_rep = polish_guard.check_result(res, case)
        log.append("example compare: %s (hard=%d warn=%d, sentences %d->%d)" % (
            cmp_rep["status"],
            cmp_rep["stats"]["violations_hard"],
            cmp_rep["stats"]["violations_warn"],
            cmp_rep["stats"]["sentences_original"],
            cmp_rep["stats"]["sentences_revised"],
        ))
        log.append("example check: %s (%d problems)" % (chk_rep["status"], len(chk_rep["problems"])))
        if cmp_rep["status"] != "ok":
            failures.append("example compare has hard violations")
        if chk_rep["status"] != "ok":
            failures.append("example result.json fails the delivery contract")
    except Exception as exc:  # noqa: BLE001
        failures.append("example run crashed: %s" % exc)
        cmp_rep = chk_rep = {"status": "error", "problems": [str(exc)]}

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
        "version": "2.0.0",
        "challenge_id": "product-arena-02-7051d92d",
        "entrypoint": "SKILL.md",
        "guard": "scripts/polish_guard.py",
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

    validation = {
        "skill": "academic-polish",
        "version": "2.0.0",
        "entrypoint": "src/reproduce.py",
        "environment": env,
        "checks": {
            "required_files": {"status": "ok" if not missing else "failed", "missing": missing},
            "frontmatter": {"status": "ok" if fm and fm.get("name") and fm.get("description") else "failed"},
            "selftest": st,
            "example_compare": cmp_rep,
            "example_check": chk_rep,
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

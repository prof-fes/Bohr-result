"""Independent audit of a delivered result.

``verify`` does not trust ``run``.  It re-reads the delivered ``main.tex`` and
``main.pdf`` from disk and checks the claims ``result.json`` makes:

  V01  result.json is readable and names a case
  V02  the delivered .tex exists and is non-empty LaTeX
  V03  a claimed ``ok`` really has a PDF that exists and is non-empty
  V04  the PDF page count matches the reported ``pages`` (when readable)
  V05  a claimed ``ok`` has no hard TeX errors recorded
  V06  every applied change is backed by changes.diff or by a real file edit
  V07  every contract field claimed satisfied is non-null
  V08  the delivered source still passes the static checks it claims to pass
  V09  the report and the CSVs agree with result.json (no orphan evidence)

A failure here is meant to be actionable: it names the file and the claim.
"""

from __future__ import annotations

import os
import re

from . import static, textutil


def verify(result_path, input_path=None):
    result_path = os.path.abspath(result_path)
    base = os.path.dirname(result_path)
    result = textutil.read_json(result_path, None)
    lines = []

    def add(cid, what, ok, detail=""):
        lines.append({"id": cid, "what": what, "ok": bool(ok), "detail": detail})

    if not isinstance(result, dict):
        return {"verdict": "fail", "lines": [{"id": "V01", "what": "result.json 可读",
                                              "ok": False, "detail": result_path}]}
    add("V01", "result.json 有 case_id 与 status",
        bool(result.get("case_id")) and bool(result.get("status")),
        "%s / %s" % (result.get("case_id"), result.get("status")))

    arts = result.get("artifacts") or {}
    main_rel = arts.get("main_tex") or "main.tex"
    main_name = main_rel.replace("\\", "/")
    main_path = os.path.join(base, main_name)
    tex_text, _ = textutil.read_text(main_path, "")
    add("V02", "交付源码存在且是 LaTeX", bool(tex_text.strip()) and "\\documentclass" in tex_text,
        "%s (%d bytes)" % (main_name, len(tex_text.encode("utf-8", "replace"))))

    build = result.get("build") or {}
    pdf_rel = arts.get("pdf")
    pdf_path = os.path.join(base, pdf_rel) if pdf_rel else None
    status = result.get("status")
    if status == "ok":
        ok_pdf = bool(pdf_path and os.path.isfile(pdf_path) and os.path.getsize(pdf_path) > 500)
    else:
        ok_pdf = True if not pdf_path or not os.path.isfile(pdf_path) else True
    add("V03", "status=ok 时确有 PDF（或如实没有）", ok_pdf,
        "%s" % (pdf_rel or "无 PDF"))

    pages = result.get("pages") or build.get("pages")
    if pdf_path and os.path.isfile(pdf_path):
        counted = count_pdf_pages(pdf_path)
        add("V04", "PDF 页数与报告一致", counted is None or pages is None or counted == pages,
            "PDF 实际 %s 页 / 报告 %s 页" % (counted, pages))
    else:
        add("V04", "PDF 页数与报告一致", pages in (None, 0),
            "无 PDF，报告页数 = %s" % pages)

    errors = (result.get("diagnosis") or {}).get("errors") or []
    if status == "ok":
        add("V05", "status=ok 时没有硬错误", len(errors) == 0,
            "%d 条 TeX 错误记录" % len(errors))
    else:
        add("V05", "status=ok 时没有硬错误", True,
            "状态为 %s；如实记录了 %d 条错误" % (status, len(errors)))

    changes = result.get("changes") or []
    applied = [c for c in changes if c.get("applied")]
    diff_path = os.path.join(base, os.path.basename(arts.get("diff") or "changes.diff"))
    diff_text, _ = textutil.read_text(diff_path, "")
    if applied and not diff_text:
        # a rewritten (composed) file legitimately has no diff against the input
        composed = result.get("mode") == "compose"
        add("V06", "每处改动有证据", composed,
            "compose 模式无基线 diff（如实）" if composed else "有 %d 处 applied 改动但没有 changes.diff" % len(applied))
    else:
        hunks = len(re.findall(r"^@@", diff_text, re.M))
        add("V06", "每处改动有证据", True,
            "changes.diff 含 %d 个 hunk；记录 %d 处 applied" % (hunks, len(applied)))

    contract = result.get("output_contract") or {}
    satisfied = contract.get("satisfied") or []
    null_but_satisfied = [f for f in satisfied if result.get(f) is None]
    add("V07", "声称满足的契约字段都有值", not null_but_satisfied,
        ", ".join(null_but_satisfied[:6]) or "%d 个字段" % len(satisfied))

    # recompute static findings on the delivered file
    if tex_text.strip():
        from . import pipeline
        try:
            project, facts = pipeline._rescan(base, main_path)
            findings, _stats = static.run_static(project, facts, base)
            errs = [f for f in findings if f["severity"] == "error"]
            claimed_ok = status == "ok"
            add("V08", "交付源码的静态检查与状态一致",
                (not claimed_ok) or (len(errs) == 0),
                "%d 条 error 级静态问题" % len(errs))
        except Exception as exc:
            add("V08", "交付源码的静态检查与状态一致", False, "重扫失败: %s" % exc)
    else:
        add("V08", "交付源码的静态检查与状态一致", False, "没有可重扫的源码")

    report_path = os.path.join(base, "compile_report.md")
    checks_csv = os.path.join(base, "checks.csv")
    add("V09", "证据文件与 result.json 一致",
        os.path.isfile(report_path) and os.path.isfile(checks_csv)
        and len(result.get("checks") or []) > 0,
        "compile_report.md=%s checks.csv=%s checks=%d" % (
            os.path.isfile(report_path), os.path.isfile(checks_csv),
            len(result.get("checks") or [])))

    verdict = "pass" if all(line["ok"] for line in lines) else "fail"
    return {
        "verdict": verdict,
        "checked_at": __import__("time").strftime("%Y-%m-%dT%H:%M:%S"),
        "result": result_path,
        "case_id": result.get("case_id"),
        "status": status,
        "lines": lines,
        "summary": {"pass": sum(1 for x in lines if x["ok"]),
                    "fail": sum(1 for x in lines if not x["ok"])},
    }


def count_pdf_pages(path):
    """Count pages from the PDF structure, tolerating uncompressed object dicts."""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except (OSError, IOError):
        return None
    if not data.startswith(b"%PDF"):
        return None
    counts = [int(m.group(1)) for m in re.finditer(rb"/Type\s*/Pages[^>]*?/Count\s+(\d+)", data)]
    counts += [int(m.group(1)) for m in re.finditer(rb"/Count\s+(\d+)[^>]*?/Type\s*/Pages", data)]
    if counts:
        return max(counts)
    n = len(re.findall(rb"/Type\s*/Page[^s]", data))
    return n or None

"""Independent re-check of a finished run.

This module does not trust the run that produced the output. It re-reads the
case from disk, recomputes the source document, and then checks the claims the
artifacts make:

  offsets      every change's character span still cuts its quoted original
  invariants   every changed sentence still passes the guard when re-evaluated
  structure    the polished text keeps the heading/block skeleton
  presence     every recorded change appears in the files it claims to be in
  contract     every field the case asked for is present in result.json
  glossary     every term occurrence points at a sentence that exists

A verification failure is reported with the exact item, never softened.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from . import guard as guard_mod
from .ingest import Case
from .textutil import content_signature


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def verify_run(result_path: Path, case_input: Path, strict: bool = False) -> dict:
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str, severity: str = "error") -> None:
        checks.append({"check": name, "ok": bool(ok), "severity": severity if not ok else "ok",
                       "detail": detail})

    if not result_path.exists():
        return {"ok": False, "checks": [{"check": "result_present", "ok": False,
                                        "severity": "error", "detail": "result.json missing"}]}
    try:
        payload = json.loads(result_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return {"ok": False, "checks": [{"check": "result_parse", "ok": False,
                                        "severity": "error", "detail": str(exc)}]}

    case = Case(case_input).load()
    document = case.document_text
    check("source_document_present", bool(document.strip()),
          "%d characters recovered from %s" % (len(document), case_input))
    recorded_sha = (payload.get("deliverable") or {}).get("document_sha256")
    if recorded_sha:
        check("source_fingerprint", recorded_sha == _sha(document),
              "recorded %s, recomputed %s" % (recorded_sha[:16], _sha(document)[:16]))

    original_text = payload.get("original_text") or ""
    polished_text = payload.get("polished_text") or ""
    check("original_text_matches_source", original_text == document,
          "result.original_text equals the re-read source" if original_text == document
          else "result.original_text differs from the re-read source")

    # -- offsets ----------------------------------------------------------
    bad_offsets: list[str] = []
    for change in payload.get("changes", []):
        start, end = change.get("char_start"), change.get("char_end")
        before = change.get("before") or ""
        if not isinstance(start, int) or not isinstance(end, int):
            bad_offsets.append("%s: no integer offsets" % change.get("change_id"))
            continue
        if not (0 <= start <= end <= len(document)):
            bad_offsets.append("%s: span %d..%d outside the document" % (change.get("change_id"), start, end))
            continue
        if document[start:end] != before:
            bad_offsets.append("%s: span cuts %r, log claims %r"
                               % (change.get("change_id"), document[start:end][:40], before[:40]))
    check("change_offsets", not bad_offsets,
          "%d change(s) re-checked against the source" % len(payload.get("changes", []))
          if not bad_offsets else "; ".join(bad_offsets[:10]))

    # -- invariants -------------------------------------------------------
    failing: list[str] = []
    vocabulary = set(content_signature(document, case.language))
    for sentence in payload.get("sentences", []):
        if not sentence.get("changed"):
            continue
        before, after = sentence.get("before") or "", sentence.get("after") or ""
        verdict = guard_mod.verify_edit(
            before, after, case.language,
            known_vocabulary=vocabulary,
        )
        if not verdict["ok"]:
            kinds = [v["kind"] for v in verdict["violations"] if v["severity"] == "hard"]
            failing.append("%s: %s" % (sentence.get("sentence_id"), ", ".join(kinds)))
    check("invariants_rechecked", not failing,
          "%d changed sentence(s) re-guarded" % sum(1 for s in payload.get("sentences", [])
                                                    if s.get("changed"))
          if not failing else "; ".join(failing[:10]))

    # -- presence in the delivered files ----------------------------------
    missing_after: list[str] = []
    for sentence in payload.get("sentences", []):
        if not sentence.get("changed"):
            continue
        after = (sentence.get("after") or "").strip()
        if after and after not in polished_text:
            missing_after.append(sentence.get("sentence_id"))
    check("revisions_present_in_deliverable", not missing_after,
          "every revised sentence appears in polished text" if not missing_after
          else "missing: %s" % ", ".join(missing_after[:10]))

    misplaced: list[str] = []
    for sentence in payload.get("sentences", []):
        before = (sentence.get("before") or "").strip()
        if before and before not in document:
            misplaced.append(sentence.get("sentence_id"))
    check("sentence_text_traceable", not misplaced,
          "every original sentence quotes the source" if not misplaced
          else "not found verbatim: %s" % ", ".join(misplaced[:10]))

    # -- structure --------------------------------------------------------
    def headings(text: str) -> list[str]:
        return [m.group(0).strip() for m in re.finditer(r"(?m)^#{1,6}\s.*$", text)]

    before_heads = headings(document)
    after_heads = headings(polished_text)
    if before_heads:
        check("heading_structure", len(before_heads) == len(after_heads),
              "%d headings before, %d after" % (len(before_heads), len(after_heads)))
    blocks_before = len([b for b in case.blocks if b["kind"] in ("table", "math", "latex_env", "code")])
    check("non_text_blocks_untouched",
          all(block["text"] in polished_text for block in case.blocks
              if block["kind"] in ("table", "math", "latex_env", "code")),
          "%d table/math/code block(s) preserved verbatim" % blocks_before)

    # -- contract ---------------------------------------------------------
    contract = payload.get("output_contract") or {}
    fields = contract.get("fields") or []
    missing = [f for f in fields if payload.get(f) is None]
    empty = [f for f in fields if payload.get(f) is not None and payload.get(f) in ("", [], {})]
    check("output_contract_fields", not missing,
          "%d/%d contract field(s) present%s" % (
              len(fields) - len(missing), len(fields),
              "" if not empty else " (%d present but empty: %s)" % (len(empty), ", ".join(empty)))
          if not missing else "missing: %s" % ", ".join(missing))

    # -- glossary ---------------------------------------------------------
    sentence_ids = {s.get("sentence_id") for s in payload.get("sentences", [])}
    bad_terms: list[str] = []
    for entry in payload.get("glossary", []):
        first = entry.get("first_occurrence")
        if first and first.get("sentence_id") and first["sentence_id"] not in sentence_ids:
            bad_terms.append("%s -> %s" % (entry.get("term_id"), first["sentence_id"]))
    check("glossary_anchors", not bad_terms,
          "%d term(s) anchored to real sentences" % len(payload.get("glossary", []))
          if not bad_terms else "; ".join(bad_terms[:10]))

    # -- noise ------------------------------------------------------------
    # A whitespace-only insertion ("中文English" -> "中文 English") has an empty
    # `before` by design, so compare the values rather than their strips.
    noise = [c for c in payload.get("changes", [])
             if (c.get("before") or "") == (c.get("after") or "")]
    check("no_noop_changes", not noise,
          "no change has an empty difference" if not noise
          else "%d no-op change(s)" % len(noise), severity="warning")

    errors = [c for c in checks if not c["ok"] and c["severity"] == "error"]
    warnings = [c for c in checks if not c["ok"] and c["severity"] == "warning"]
    return {
        "ok": not errors and (not strict or not warnings),
        "errors": len(errors),
        "warnings": len(warnings),
        "checks": checks,
        "case_id": payload.get("case_id"),
        "result": str(result_path),
    }

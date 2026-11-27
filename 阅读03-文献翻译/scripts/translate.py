#!/usr/bin/env python3
"""translate -- bilingual, glossary-locked translation of a scientific document.

    python3 scripts/translate.py prepare  --input /input/case.json --out /app/output
    python3 scripts/translate.py next     --out /app/output
    python3 scripts/translate.py ingest   --out /app/output
    python3 scripts/translate.py verify   --out /app/output
    python3 scripts/translate.py assemble --out /app/output

The skill does the parts a model is bad at (finding paragraph boundaries, keeping
ids stable, enforcing a glossary, checking numbers and citations) and lets the
agent do the part only a model can do: produce the translation itself.

Exit codes: 0 ok, 3 partial (units missing or checks failed), 2 nothing to
translate, 1 unexpected error.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from translator import assemble as assemble_mod  # noqa: E402
from translator import batches as batches_mod  # noqa: E402
from translator import checks as checks_mod  # noqa: E402
from translator import glossary as glossary_mod  # noqa: E402
from translator import ingest as ingest_mod  # noqa: E402
from translator import selftest as selftest_mod  # noqa: E402
from translator import units as units_mod  # noqa: E402
from translator import util  # noqa: E402

DEFAULT_INPUT = "/input/case.json"
DEFAULT_OUT = "/app/output"


# ---------------------------------------------------------------------------
# state
# ---------------------------------------------------------------------------


class State(object):
    """Everything the commands share: manifest + units + glossary + batches."""

    def __init__(self, out):
        self.out = os.path.abspath(out)
        self.work = os.path.join(self.out, "work")
        self.manifest = util.read_json(os.path.join(self.work, "manifest.json")) or {}
        self.units = [units_mod.Unit.from_dict(row)
                      for row in util.read_jsonl(os.path.join(self.work, "segments.jsonl"))]
        self.units_by_id = {u.id: u for u in self.units}
        self.glossary_path = os.path.join(self.out, "glossary.csv")
        self.terms = glossary_mod.load_glossary_csv(self.glossary_path)
        self.batches_meta = self.manifest.get("batches") or []
        self.scope_ids = set(self.manifest.get("scope", {}).get("unit_ids") or [])
        self.logfile = os.path.join(self.out, "run.log")

    def exists(self):
        return bool(self.manifest) and bool(self.units)

    def save_manifest(self):
        self.manifest["updated_at"] = util.now_iso()
        util.write_json(os.path.join(self.work, "manifest.json"), self.manifest)

    def save_glossary(self):
        glossary_mod.save_glossary_csv(self.glossary_path, self.terms)


def _rel(out, path):
    try:
        return os.path.relpath(path, out).replace("\\", "/")
    except Exception:
        return path


# ---------------------------------------------------------------------------
# prepare
# ---------------------------------------------------------------------------


def cmd_prepare(args):
    t0 = time.time()
    out = os.path.abspath(args.out)
    util.ensure_dir(out)
    util.ensure_dir(os.path.join(out, "work"))
    logfile = os.path.join(out, "run.log")
    state_manifest = os.path.join(out, "work", "manifest.json")

    if os.path.isfile(state_manifest) and not args.force:
        st = State(out)
        if st.exists():
            util.log("a run already exists in %s (%d units); use --force to rebuild"
                     % (out, len(st.units)), logfile)
            return _print_status(st)

    case_path = args.input
    if case_path and not os.path.isfile(case_path):
        util.log("input case not found at %s; scanning the input directory instead"
                 % case_path, logfile)
        case_path = None
    input_dir = args.input_dir or (os.path.dirname(os.path.abspath(case_path))
                                   if case_path else os.path.dirname(DEFAULT_INPUT))
    exclude = []
    if case_path:
        exclude.append(case_path)

    spec = ingest_mod.load_case(case_path, input_dir=input_dir,
                                explicit=args.doc, exclude=exclude)
    for note in spec["notes"]:
        util.log(note, logfile)
    if not spec["inputs"]:
        util.log("nothing to translate: no PDF/DOCX/PPTX/TXT/MD input was found "
                 "(looked at %s)" % (input_dir or "-"), logfile)
        return 2

    target = args.target or spec["target_language"] or "zh"
    case_id = args.case_id or spec["case_id"] or "case"

    docs = []
    sources = []
    all_units = []
    uncertainty = []
    for path in spec["inputs"]:
        util.log("reading %s" % os.path.basename(path), logfile)
        doc = ingest_mod.extract(path, logfile=logfile,
                                 ocr_dir=os.path.join(out, "work", "ocr"))
        docs.append(doc)
        sources.append(dict(doc.get("source") or {}, pages=doc.get("pages"),
                            kind=doc.get("kind")))
        for note in doc.get("notes") or []:
            util.log("  %s" % note, logfile)
            if "no text layer" in note or "unreadable" in note or "could not" in note:
                uncertainty.append({"scope": os.path.basename(path), "what": note,
                                    "why": "document extraction"})
        doc_units = units_mod.build_units(doc, {
            "translate_references": args.translate_references,
            "translate_formulas": False,
        })
        if len(spec["inputs"]) > 1:
            for u in doc_units:
                u.section = ("%s \u00b7 %s" % (os.path.basename(path), u.section or "")).strip()
        all_units.extend(doc_units)
        skipped_figs = doc.pop("_figure_labels_skipped", 0)
        if skipped_figs:
            util.log("  %d figure-label block(s) kept out of translation "
                     "(they belong to an image, not to the prose)" % skipped_figs, logfile)
        util.log("  %d unit(s), %s page(s)" % (len(doc_units), doc.get("pages") or "-"),
                 logfile)

    if not all_units:
        util.log("no text could be extracted from the input", logfile)
        return 2

    # stable renumbering across documents
    for i, u in enumerate(all_units, 1):
        u.id = "U%04d" % i

    scope = _resolve_scope(spec, all_units)
    if scope.get("unit_ids"):
        util.log("scope: %d of %d unit(s) selected (%s)"
                 % (len(scope["unit_ids"]), len(all_units), scope.get("how")), logfile)

    # glossary: case-supplied > local files > seed suggestions
    provided = list(spec["glossary"])
    for path in args.glossary or []:
        rows = ingest_mod.parse_glossary_file(path)
        provided.extend(rows)
        util.log("loaded %d term(s) from %s" % (len(rows), path), logfile)
    seed_rows = [] if args.no_seed else glossary_mod.load_seed(glossary_mod.seed_path())
    if seed_rows:
        util.log("seed glossary: %d suggested term(s)" % len(seed_rows), logfile)

    previous = glossary_mod.load_glossary_csv(os.path.join(out, "glossary.csv"))
    terms = glossary_mod.extract_candidates(all_units, provided=provided,
                                            seed_rows=seed_rows,
                                            max_terms=args.max_terms)
    if previous:
        terms = glossary_mod.merge_edits(terms, previous)
        util.log("kept %d earlier glossary decision(s)" % len(previous), logfile)

    if args.accept_terms:
        n = glossary_mod.accept_proposed(terms, min_occurrences=args.accept_min)
        util.log("locked %d proposed term(s) from the seed/document candidates" % n, logfile)

    # a term whose every occurrence sits inside a longer term must not be
    # enforced separately, or the constraint becomes unsatisfiable
    doc_text = "\n".join(u.text or "" for u in all_units)
    glossary_mod.resolve_overlaps(terms, doc_text)
    covered = [t for t in terms if (t.get("covered_by") or "").strip()]
    if covered:
        util.log("%d term(s) are covered by a longer term and are not enforced "
                 "separately (e.g. %r inside %r)"
                 % (len(covered), covered[0]["source"], covered[0]["covered_by"]), logfile)

    # write state
    util.write_jsonl(os.path.join(out, "work", "segments.jsonl"),
                     [u.to_dict() for u in all_units])
    glossary_mod.save_glossary_csv(os.path.join(out, "glossary.csv"), terms)

    batch_plan = batches_mod.plan(all_units, max_chars=args.max_chars,
                                  max_units=args.max_units,
                                  scope_ids=scope.get("unit_ids") or None)
    budget_note = None
    if len(batch_plan) > args.max_batches:
        # The harness budget is a fixed number of model requests. One batch is one
        # request, so a long paper must be packed harder rather than silently
        # blowing the budget halfway through.
        original = len(batch_plan)
        scale = original / float(args.max_batches)
        new_chars = min(9000, int(args.max_chars * scale) + 1)
        new_units = min(24, max(args.max_units, int(args.max_units * scale) + 1))
        batch_plan = batches_mod.plan(all_units, max_chars=new_chars,
                                      max_units=new_units,
                                      scope_ids=scope.get("unit_ids") or None)
        budget_note = ("%d batches exceeded the %d-request budget; repacked to %d "
                       "batch(es) at %d chars / %d units"
                       % (original, args.max_batches, len(batch_plan),
                          new_chars, new_units))
        util.log(budget_note, logfile)
        args.max_chars, args.max_units = new_chars, new_units
    units_by_id = {u.id: u for u in all_units}
    written = batches_mod.write_batches(out, batch_plan, units_by_id, terms,
                                        target, case_id)
    util.ensure_dir(os.path.join(out, "work", "translations"))

    lock = glossary_mod.lock(terms)
    manifest = {
        "skill": {"name": util.SKILL_NAME, "version": util.SKILL_VERSION,
                  "schema_version": util.SCHEMA_VERSION},
        "case_id": case_id,
        "target_language": target,
        "created_at": util.now_iso(),
        "updated_at": util.now_iso(),
        "prepare_seconds": round(time.time() - t0, 2),
        "inputs": spec["inputs"],
        "sources": sources,
        "source": sources[0] if sources else None,
        "page_count": max([d.get("pages") or 0 for d in docs] + [0]) or None,
        "doc_title": _doc_title(docs),
        "scope": scope,
        "output_contract": spec["output_contract"],
        "task_text": util.truncate(spec["task_text"] or "", 2000),
        "units": units_mod.summary(all_units),
        "glossary": {"count": len(terms), "summary": glossary_mod.score(terms),
                     "sha256": lock["sha256"]},
        "batches": written,
        "batch_plan": {"max_chars": args.max_chars, "max_units": args.max_units},
        "uncertainty": uncertainty,
        "notes": [],
        "change_log": [{"at": util.now_iso(),
                        "what": "prepared %d unit(s) in %d batch(es); %d glossary term(s)"
                                % (len(all_units), len(written), len(terms))}],
    }
    util.write_json(os.path.join(out, "work", "manifest.json"), manifest)
    util.log("wrote %d unit(s), %d batch(es), %d glossary term(s)"
             % (len(all_units), len(written), len(terms)), logfile)
    util.log("next: translate work/batches/*.json into work/translations/*.json, "
             "then run `ingest` and `assemble`", logfile)

    st = State(out)
    _print_status(st)
    util.log("prepare finished in %.1fs" % (time.time() - t0), logfile)
    return 0


def _doc_title(docs):
    for doc in docs:
        front = doc.get("front_matter") or {}
        if front.get("title"):
            return front["title"]
    return None


def _resolve_scope(spec, all_units):
    """Turn case scope hints into a concrete unit-id set."""
    scope = spec.get("scope") or {}
    record = {"how": None, "unit_ids": [], "raw": scope}
    if not scope:
        return record

    ids = None
    how = None

    pages = scope.get("pages")
    if pages is not None:
        wanted = _int_list(pages)
        if wanted:
            ids = [u.id for u in all_units if u.page in wanted]
            how = "pages %s" % wanted

    if ids is None:
        for key in ("paragraphs", "paragraph_range", "range", "units"):
            if scope.get(key):
                wanted = _unit_range(scope[key], all_units)
                if wanted:
                    ids = wanted
                    how = "%s %s" % (key, scope[key])
                    break

    if ids is None:
        sections = scope.get("sections") or scope.get("section") \
            or scope.get("target_sections")
        if sections:
            if isinstance(sections, str):
                sections = [sections]
            lowered = [str(s).lower() for s in sections]
            picked = []
            for u in all_units:
                label = "%s %s" % (u.section or "", u.kind or "")
                if any(s in label.lower() for s in lowered):
                    picked.append(u.id)
            if picked:
                ids = picked
                how = "sections %s" % lowered

    if ids:
        record["unit_ids"] = ids
        record["how"] = how
        record["count"] = len(ids)
    return record


def _int_list(value):
    if isinstance(value, int):
        return [value]
    if isinstance(value, str):
        value = [v.strip() for v in value.replace(";", ",").split(",") if v.strip()]
    out = []
    if isinstance(value, (list, tuple)):
        for item in value:
            try:
                out.append(int(item))
            except Exception:
                continue
    return out


def _unit_range(value, all_units):
    """Parse ``"U0010-U0030"``, ``"10-30"`` or a list of ids."""
    if isinstance(value, (list, tuple)):
        wanted = {str(v).strip() for v in value}
        return [u.id for u in all_units if u.id in wanted or str(u.page) in wanted]
    text = str(value)
    nums = [int(n) for n in text.replace("U", "").split("-") if n.strip().isdigit()]
    if not nums:
        return []
    if len(nums) >= 2:
        lo, hi = min(nums[0], nums[1]), max(nums[0], nums[1])
        return [u.id for u in all_units
                if lo <= int(u.id[1:]) <= hi]
    target = nums[0]
    return [u.id for u in all_units if int(u.id[1:]) == target
            or u.page == target]


# ---------------------------------------------------------------------------
# status / next / ingest
# ---------------------------------------------------------------------------


def _print_status(st):
    rows, merged = batches_mod.batch_progress(st.out, st.batches_meta, st.units_by_id)
    total = sum(r["units"] for r in rows)
    done = sum(r["done"] for r in rows)
    util.log("translation progress: %d/%d unit(s) in %d batch(es)"
             % (done, total, len(rows)), st.logfile)
    for row in rows:
        flag = "ok" if not row["missing"] else "%d missing" % len(row["missing"])
        util.log("  %-10s %2d/%2d  %s" % (row["batch_id"], row["done"], row["units"], flag),
                 st.logfile)
    out = {
        "status": "complete" if total and done == total else "in_progress",
        "units": total, "translated": done, "batches": len(rows),
        "next_batch": next((r["batch_id"] for r in rows if r["missing"]), None),
        "glossary": glossary_mod.score(st.terms),
        "out": st.out,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if (total and done == total) else 3


def cmd_status(args):
    st = State(args.out)
    if not st.exists():
        util.log("no prepared run in %s; run `prepare` first" % st.out)
        return 2
    return _print_status(st)


def cmd_next(args):
    st = State(args.out)
    if not st.exists():
        print(json.dumps({"error": "no prepared run; run `prepare` first"}))
        return 2
    rows, _ = batches_mod.batch_progress(st.out, st.batches_meta, st.units_by_id)
    todo = [r for r in rows if r["missing"]]
    if not todo:
        print(json.dumps({"status": "all_batches_translated",
                          "reminder": "run `ingest` then `assemble`"}))
        return 0
    target_row = todo[0] if not args.all else None
    if args.all:
        print(json.dumps({"remaining_batches": [r["batch_id"] for r in todo],
                          "count": len(todo)}, ensure_ascii=False, indent=2))
        return 0
    path = os.path.join(st.out, target_row["path"].replace("/", os.sep))
    payload = util.read_json(path)
    if args.path_only:
        print(path)
        return 0
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_ingest(args):
    st = State(args.out)
    if not st.exists():
        util.log("no prepared run in %s; run `prepare` first" % st.out)
        return 2
    merged, per_batch, problems = batches_mod.read_translations(st.out)
    known = set(st.units_by_id)
    unknown = sorted(set(merged) - known)
    rows, _ = batches_mod.batch_progress(st.out, st.batches_meta, st.units_by_id)
    total = sum(r["units"] for r in rows)
    done = sum(r["done"] for r in rows)

    util.write_jsonl(os.path.join(st.work, "translations.jsonl"),
                     [{"id": uid, "target": merged[uid]}
                      for uid in sorted(merged) if uid in known])
    report = {
        "units_in_plan": total,
        "translated": done,
        "missing": total - done,
        "unknown_ids": unknown[:20],
        "problems": problems[:20],
        "batches": rows,
    }
    util.log("ingested %d translation(s) from %d file(s); %d unit(s) still missing"
             % (len(merged), len(per_batch), total - done), st.logfile)
    for uid in (unknown[:5] if unknown else []):
        util.log("  unknown unit id in a translation file: %s" % uid, st.logfile)
    for problem in problems[:5]:
        util.log("  %s: %s" % (problem.get("file"), problem.get("problem")), st.logfile)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.strict and (total - done or unknown):
        return 3
    return 0 if total == done else 3


# ---------------------------------------------------------------------------
# terms
# ---------------------------------------------------------------------------


def cmd_terms(args):
    st = State(args.out)
    if not st.terms:
        util.log("no glossary in %s; run `prepare` first" % st.out)
        return 2
    changed = 0

    for spec in args.set or []:
        src, tgt = _split_pair(spec)
        term = _find_term(st.terms, src)
        if term is None:
            util.log("no such term: %s" % src)
            continue
        term["target"] = tgt
        term["status"] = glossary_mod.STATUS_LOCKED
        changed += 1

    for spec in args.add or []:
        src, tgt = _split_pair(spec)
        if _find_term(st.terms, src) is not None:
            continue
        st.terms.insert(0, {"term_id": None, "source": src, "target": tgt,
                            "status": glossary_mod.STATUS_LOCKED, "kind": None,
                            "occurrences": 0, "pages": [],
                            "note": "added by the agent"})
        changed += 1

    for src in args.keep or []:
        term = _find_term(st.terms, src)
        if term is None:
            continue
        term["status"] = glossary_mod.STATUS_KEEP
        term["target"] = ""
        changed += 1

    for src in args.reject or []:
        term = _find_term(st.terms, src)
        if term is None:
            continue
        term["status"] = glossary_mod.STATUS_REJECTED
        changed += 1

    for src in getattr(args, "unlock", None) or []:
        term = _find_term(st.terms, src)
        if term is None:
            continue
        term["status"] = glossary_mod.STATUS_PROPOSED
        changed += 1

    if args.accept:
        changed += glossary_mod.accept_proposed(st.terms, min_occurrences=args.accept_min)

    if changed:
        for i, term in enumerate(st.terms, 1):
            if not term.get("term_id"):
                term["term_id"] = "T%04d" % i
        st.save_glossary()
        lock = glossary_mod.lock(st.terms)
        st.manifest["glossary"] = {"count": len(st.terms),
                                   "summary": glossary_mod.score(st.terms),
                                   "sha256": lock["sha256"]}
        st.manifest.setdefault("change_log", []).append({
            "at": util.now_iso(),
            "what": "glossary updated: %d change(s); enforced=%d"
                    % (changed, lock["count"])})
        st.save_manifest()
        # re-inject the enforced terms into batch payloads that are not yet done
        _refresh_batch_glossaries(st)
        util.log("glossary updated (%d change(s), %d enforced term(s))"
                 % (changed, lock["count"]), st.logfile)

    filtered = st.terms
    if args.status:
        wanted = {s.lower() for s in args.status}
        filtered = [t for t in filtered if (t.get("status") or "").lower() in wanted]
    if args.query:
        q = args.query.lower()
        filtered = [t for t in filtered if q in (t.get("source") or "").lower()
                    or q in (t.get("target") or "")]
    if args.limit:
        filtered = filtered[: args.limit]

    print(json.dumps({
        "glossary": _rel(st.out, st.glossary_path),
        "summary": glossary_mod.score(st.terms),
        "terms": filtered,
    }, ensure_ascii=False, indent=2))
    return 0


def _split_pair(spec):
    for sep in ("=>", "=", "\t", "->"):
        if sep in spec:
            left, right = spec.split(sep, 1)
            return left.strip(), right.strip()
    return spec.strip(), ""


def _find_term(terms, source):
    key = util.norm_key(source)
    for term in terms:
        if util.norm_key(term.get("source")) == key:
            return term
    return None


def _refresh_batch_glossaries(st):
    """Keep batch payloads in step with the current glossary."""
    rows, merged = batches_mod.batch_progress(st.out, st.batches_meta, st.units_by_id)
    done = {r["batch_id"] for r in rows if not r["missing"]}
    for meta in st.batches_meta:
        if meta["batch_id"] in done:
            continue
        path = os.path.join(st.out, meta["path"].replace("/", os.sep))
        payload = util.read_json(path)
        if not payload:
            continue
        unit_objs = [st.units_by_id[uid] for uid in meta["units"] if uid in st.units_by_id]
        payload["glossary"] = glossary_mod.batch_terms(unit_objs, st.terms)
        util.write_json(path, payload)


# ---------------------------------------------------------------------------
# assemble / verify
# ---------------------------------------------------------------------------


def cmd_assemble(args):
    t0 = time.time()
    st = State(args.out)
    if not st.exists():
        util.log("no prepared run in %s; run `prepare` first" % st.out)
        return 2
    util.ensure_dir(st.work)
    logfile = st.logfile

    merged, per_batch, _ = batches_mod.read_translations(st.out)
    scope_ids = st.scope_ids
    scoped_units = [u for u in st.units if (not scope_ids or u.id in scope_ids)]
    translations = {k: v for k, v in merged.items() if k in st.units_by_id}

    # uncertainty the translator recorded while working on a batch
    translator_uncertainty = []
    for row in per_batch:
        for item in (row.get("uncertainty") or []):
            if isinstance(item, dict):
                entry = dict(item)
                entry.setdefault("why", entry.get("reason") or "recorded while translating")
                entry["scope"] = row.get("batch_id")
                translator_uncertainty.append(entry)
            elif isinstance(item, str) and item.strip():
                translator_uncertainty.append({"scope": row.get("batch_id"),
                                               "what": item.strip()})
    st.manifest["_translator_uncertainty"] = translator_uncertainty

    records, issues, tgt_map = assemble_mod.evaluate(
        scoped_units, translations, st.terms, st.manifest.get("target_language") or "zh")

    glossary_stats = glossary_mod.compliance(scoped_units, tgt_map, st.terms)
    coverage = assemble_mod.compute_coverage(scoped_units, records, translations, issues)
    if scope_ids:
        coverage["out_of_scope_units"] = len(st.units) - len(scoped_units)
    status, reasons = assemble_mod.status_from_coverage(coverage, issues)

    artifacts = {}
    meta = {
        "case_id": st.manifest.get("case_id"),
        "source_name": ((st.manifest.get("source") or {}).get("name")
                        or (st.manifest.get("source") or {}).get("path")),
        "page_count": st.manifest.get("page_count"),
        "target_language_name": batches_mod.lang_name(
            st.manifest.get("target_language") or "zh"),
        "units_total": coverage["units_total"],
        "translated": coverage["translated"],
        "verbatim": coverage["verbatim"],
        "status": status,
        "glossary_locked": glossary_mod.score(st.terms)["locked"],
        "glossary_proposed": glossary_mod.score(st.terms)["proposed"],
        "errors": coverage["errors"],
        "warnings": coverage["warnings"],
        "doc_title": st.manifest.get("doc_title"),
    }

    artifacts["bilingual_md"] = assemble_mod.write_bilingual_md(
        os.path.join(st.out, "bilingual.md"), records, meta)
    artifacts["bilingual_csv"] = assemble_mod.write_bilingual_csv(
        os.path.join(st.out, "bilingual.csv"), records)
    artifacts["glossary_csv"] = st.glossary_path
    queue_path, queue_rows = assemble_mod.write_review_queue(
        os.path.join(st.out, "review_queue.csv"), records, glossary_stats)
    artifacts["review_queue_csv"] = queue_path
    docx_path = None if args.no_docx else assemble_mod.write_docx(
        os.path.join(st.out, "bilingual.docx"), records, meta)
    if docx_path:
        artifacts["bilingual_docx"] = docx_path

    change_log = list(st.manifest.get("change_log") or [])
    change_log.append({"at": util.now_iso(),
                       "what": "assembled %d unit(s); status=%s; %d error(s), %d warning(s)"
                               % (len(records), status, coverage["errors"],
                                  coverage["warnings"])})

    ctx = {
        "case_id": st.manifest.get("case_id"),
        "target_language": st.manifest.get("target_language"),
        "source": st.manifest.get("source"),
        "inputs": st.manifest.get("inputs"),
        "scope": st.manifest.get("scope"),
        "sources": st.manifest.get("sources"),
        "status": status,
        "status_reasons": reasons,
        "uncertainty": _merge_uncertainty(st, records, glossary_stats, scoped_units),
        "review_queue": queue_rows[:200],
        "artifacts": {k: _rel(st.out, v) for k, v in artifacts.items()},
        "change_log": change_log,
        "glossary_sha256": st.manifest.get("glossary", {}).get("sha256"),
        "runtime": {},
    }
    result = assemble_mod.build_result(ctx, records, issues, glossary_stats,
                                       coverage, translations, st.terms)
    result["output_contract"] = assemble_mod.resolve_contract(
        result, (st.manifest.get("output_contract") or {}).get("declared") or [])
    result["mission"] = _mission(st)
    result["runtime"] = {
        "seconds_total": round((st.manifest.get("prepare_seconds") or 0)
                               + (time.time() - t0), 2),
        "seconds_prepare": st.manifest.get("prepare_seconds"),
        "seconds_this_assembly": round(time.time() - t0, 2),
        "python": "%d.%d" % sys.version_info[:2],
        "backend": "pdfkit-native" if (st.manifest.get("source") or {}).get("kind") == "pdf"
                   else "native",
        "units": len(scoped_units),
        "batches": len(st.batches_meta),
        "engine": util.SKILL_NAME + " " + util.SKILL_VERSION,
    }
    artifacts["qa_report_md"] = assemble_mod.write_qa_report(
        os.path.join(st.out, "qa_report.md"), ctx, records, issues, glossary_stats, coverage)
    util.write_json(os.path.join(st.out, "result.json"), result)

    st.manifest.setdefault("change_log", []).append(change_log[-1])
    st.manifest["artifacts"] = ctx["artifacts"]
    st.manifest["status"] = status
    st.save_manifest()

    util.log("status: %s" % status, logfile)
    for reason in reasons:
        util.log("  - %s" % reason, logfile)
    util.log("wrote result.json, bilingual.md/.csv%s, qa_report.md, review_queue.csv"
             % (", bilingual.docx" if docx_path else ""), logfile)
    print(json.dumps({
        "status": status,
        "reasons": reasons,
        "units": coverage["units_total"],
        "translated": coverage["translated"],
        "verbatim": coverage["verbatim"],
        "missing": coverage["missing"],
        "errors": coverage["errors"],
        "warnings": coverage["warnings"],
        "glossary_enforced": glossary_stats.get("enforced"),
        "glossary_violations": glossary_stats.get("violations"),
        "out": st.out,
        "result": os.path.join(st.out, "result.json"),
    }, ensure_ascii=False, indent=2))
    return 0 if status == "ok" else (3 if status == "partial" else 1)


def _merge_uncertainty(st, records, glossary_stats, scoped_units):
    items = list(st.manifest.get("uncertainty") or [])
    items.extend(st.manifest.get("_translator_uncertainty") or [])
    # untranslated / failed units
    for rec in records:
        if rec["status"] == "check_failed":
            items.append({"id": rec["id"], "page": rec.get("page"),
                          "what": "translation failed %d mechanical check(s)"
                                  % len(rec["errors"]),
                          "why": ", ".join(sorted({e["kind"] for e in rec["errors"]})[:4]),
                          "action": "see review_queue.csv"})
    # terms with violations
    for key, entry in (glossary_stats.get("terms") or {}).items():
        if entry["units"] and entry["units_ok"] < entry["units"]:
            items.append({"id": entry.get("term_id") or key, "scope": "glossary",
                          "what": "term %r is rendered as %r in only %d/%d unit(s)"
                                  % (entry["source"], entry["target"] or "\u2014",
                                     entry["units_ok"], entry["units"]),
                          "why": "locked glossary not followed everywhere",
                          "action": "fix the batch translation or change the locked target"})
    # unenforced glossary
    if not glossary_mod.enforced_terms(st.terms):
        items.append({"scope": "glossary",
                      "what": "no term was locked, so terminology consistency was not enforced",
                      "why": "prepare ran without --accept-terms and no term was edited",
                      "action": "lock the terms you want enforced in glossary.csv"})
    # duplicates reduced on purpose
    uniq = []
    seen = set()
    for item in items:
        key = (item.get("id"), item.get("what"))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(item)
    return uniq


def _mission(st):
    return {
        "task": "bilingual translation of a scientific document, glossary-locked, "
                "paragraph-aligned, evidence-anchored",
        "target_language": st.manifest.get("target_language"),
        "units": len(st.units),
        "batches": len(st.batches_meta),
        "scope": st.manifest.get("scope"),
        "what_this_result_contains": [
            "translation.segments: one record per source paragraph with page, bbox, "
            "verbatim source, target, applied terms and per-check status",
            "bilingual.md/.csv: the same table for human review",
            "glossary.csv: every term, its target, and whether it is enforced",
            "qa_report.md + review_queue.csv: what failed the checks and what a human "
            "should confirm",
        ],
        "what_this_result_does_not_contain": [
            "a claim that passing checks equal a correct translation",
            "translations of pages that had no text layer (they are listed in uncertainty)",
        ],
    }


def cmd_verify(args):
    return cmd_assemble(argparse.Namespace(out=args.out, no_docx=True))


# ---------------------------------------------------------------------------
# probe / selftest
# ---------------------------------------------------------------------------


def cmd_probe(args):
    info = {
        "skill": {"name": util.SKILL_NAME, "version": util.SKILL_VERSION},
        "python": sys.version.split()[0],
        "cwd": os.getcwd(),
        "backends": {},
        "seed_glossary": glossary_mod.seed_path(),
        "seed_glossary_exists": os.path.isfile(glossary_mod.seed_path()),
        "env": {"input": DEFAULT_INPUT, "out": DEFAULT_OUT},
    }
    try:
        import pdfkit
        from pdfkit.layout import analyze_document  # noqa: F401
        info["backends"]["pdf"] = {"available": True, "engine": "pdfkit-native",
                                   "version": getattr(pdfkit, "VERSION", None)}
    except Exception as exc:
        info["backends"]["pdf"] = {"available": False, "error": str(exc)}
    for name, module in (("docx", "docx"), ("pptx", "pptx"), ("xlsx", "openpyxl")):
        try:
            __import__(module)
            info["backends"][name] = {"available": True}
        except Exception:
            info["backends"][name] = {"available": False,
                                      "note": "stdlib fallback will be used"}
    try:
        from pdfkit import ocr as ocr_mod
        caps = ocr_mod.detect()
        info["backends"]["ocr"] = {"available": bool(getattr(caps, "available", False)),
                                   "notes": getattr(caps, "notes", [])}
    except Exception as exc:
        info["backends"]["ocr"] = {"available": False, "error": str(exc)}
    info["defaults"] = {"input": DEFAULT_INPUT, "out": DEFAULT_OUT,
                        "max_chars": batches_mod.DEFAULT_MAX_CHARS,
                        "max_units": batches_mod.DEFAULT_MAX_UNITS}
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


def cmd_selftest(args):
    return selftest_mod.run(args.out, verbose=not args.quiet)


# ---------------------------------------------------------------------------
# argument parsing
# ---------------------------------------------------------------------------


def build_parser():
    parser = argparse.ArgumentParser(
        prog="translate",
        description="Bilingual, glossary-locked translation of a scientific document.",
        epilog="Start with `prepare`, then translate every batch payload, then "
               "`ingest`, `verify`, `assemble`.")
    sub = parser.add_subparsers(dest="cmd")

    p = sub.add_parser("prepare", help="parse the input and plan the translation work")
    p.add_argument("--input", default=DEFAULT_INPUT, help="case.json path")
    p.add_argument("--input-dir", default=None, help="directory holding the documents")
    p.add_argument("--out", default=DEFAULT_OUT, help="output directory")
    p.add_argument("--doc", action="append", default=None, help="explicit document path (repeatable)")
    p.add_argument("--case-id", default=None)
    p.add_argument("--target", default=None, help="target language code (default zh)")
    p.add_argument("--glossary", action="append", default=None,
                   help="extra glossary file (.csv/.tsv/.json); repeatable")
    p.add_argument("--no-seed", action="store_true", help="do not use the bundled seed glossary")
    p.add_argument("--accept-terms", action="store_true",
                   help="lock the proposed terms that already have a target")
    p.add_argument("--accept-min", type=int, default=1,
                   help="minimum occurrences when accepting proposed terms (default 1)")
    p.add_argument("--max-terms", type=int, default=120)
    p.add_argument("--max-chars", type=int, default=batches_mod.DEFAULT_MAX_CHARS,
                   help="source characters per batch")
    p.add_argument("--max-units", type=int, default=batches_mod.DEFAULT_MAX_UNITS,
                   help="units per batch")
    p.add_argument("--max-batches", type=int, default=40,
                   help="repack if the plan needs more batches than this (one batch "
                        "is one model request; default 40)")
    p.add_argument("--translate-references", action="store_true",
                   help="also translate the reference list (default: keep verbatim)")
    p.add_argument("--force", action="store_true", help="rebuild an existing run")
    p.set_defaults(func=cmd_prepare)

    p = sub.add_parser("status", help="show translation progress")
    p.add_argument("--out", default=DEFAULT_OUT)
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("next", help="print the next batch that still needs translating")
    p.add_argument("--out", default=DEFAULT_OUT)
    p.add_argument("--all", action="store_true", help="list the remaining batch ids only")
    p.add_argument("--path-only", action="store_true", help="print only the payload path")
    p.set_defaults(func=cmd_next)

    p = sub.add_parser("ingest", help="read work/translations/*.json and validate coverage")
    p.add_argument("--out", default=DEFAULT_OUT)
    p.add_argument("--strict", action="store_true", help="exit 3 when anything is missing")
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("terms", help="review, lock and reject glossary terms")
    p.add_argument("--out", default=DEFAULT_OUT)
    p.add_argument("--list", action="store_true")
    p.add_argument("--status", action="append", default=None,
                   help="filter: locked/keep/proposed/rejected (repeatable)")
    p.add_argument("--query", default=None, help="substring filter on source or target")
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--set", action="append", default=None,
                   help="'source=target' and lock the term; repeatable")
    p.add_argument("--add", action="append", default=None,
                   help="'source=target' for a term not yet in the glossary; repeatable")
    p.add_argument("--keep", action="append", default=None,
                   help="keep this term in its source form; repeatable")
    p.add_argument("--reject", action="append", default=None,
                   help="stop treating this as a term; repeatable")
    p.add_argument("--accept", action="store_true",
                   help="lock every proposed term that already has a target")
    p.add_argument("--accept-min", type=int, default=2,
                   help="minimum occurrences when accepting proposed terms (default 2)")
    p.add_argument("--unlock", action="append", default=None,
                   help="demote a locked term back to proposed; repeatable")
    p.set_defaults(func=cmd_terms)

    for name, func, text in (("assemble", cmd_assemble, "build every deliverable"),
                             ("verify", cmd_verify, "run the checks and refresh the outputs")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--out", default=DEFAULT_OUT)
        if name == "assemble":
            p.add_argument("--no-docx", action="store_true", help="skip bilingual.docx")
        p.set_defaults(func=func)

    p = sub.add_parser("probe", help="report what this machine can do")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("selftest", help="run the built-in pipeline test")
    p.add_argument("--out", default=None, help="scratch directory (default: a temp dir)")
    p.add_argument("--quiet", action="store_true")
    p.set_defaults(func=cmd_selftest)
    return parser


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    args = build_parser().parse_args(argv)
    if not getattr(args, "func", None):
        build_parser().print_help()
        return 2
    try:
        return args.func(args) or 0
    except KeyboardInterrupt:
        util.log("interrupted")
        return 1
    except Exception as exc:
        import traceback
        util.log("unexpected error: %s: %s" % (type(exc).__name__, exc))
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""nanopub -- read a paper, decompose it into atomic claims, bind evidence,
emit one nanopublication per claim.

    python3 nanopub.py run      --input /input/case.json --out /app/output
    python3 nanopub.py contract --input /input/case.json
    python3 nanopub.py seed     --input /input/case.json --out /app/work/seed
    python3 nanopub.py verify   --result /app/output/result.json --input /input/case.json
    python3 nanopub.py export   --result /app/output/result.json --format trig --out /app/output
    python3 nanopub.py search   --result /app/output/result.json --query "BLEU"
    python3 nanopub.py probe
    python3 nanopub.py selftest --out /app/work/selftest

Exit codes: 0 ok, 3 partial, 2 nothing readable, 4 verification failed (--strict),
1 unexpected error (traceback goes to run.log).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from npub import SCHEMA_VERSION, SKILL_NAME, SKILL_VERSION, VOCAB_VERSION  # noqa: E402
from npub import answers as AN  # noqa: E402
from npub import checks as CK  # noqa: E402
from npub import doc as DOC  # noqa: E402
from npub import emit as E  # noqa: E402
from npub import evidence as EV  # noqa: E402
from npub import model as M  # noqa: E402
from npub import pipeline as P  # noqa: E402
from npub import rdf as RDF  # noqa: E402
from npub import relations as R  # noqa: E402


def _read_json(path):
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return json.load(fh)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        except OSError:
            return None
    return None


def _read_text(path):
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except (UnicodeDecodeError, LookupError):
            continue
        except OSError:
            return ""
    return ""


def _case_and_task(args):
    case = _read_json(args.input) if getattr(args, "input", None) else None
    task_text = ""
    task_path = getattr(args, "task", None)
    if not task_path and getattr(args, "input", None):
        base = os.path.dirname(os.path.abspath(args.input))
        for cand in ("task.md", "TASK.md", "task.txt"):
            for p in (os.path.join(base, cand), os.path.join(base, "..", cand)):
                if os.path.exists(p):
                    task_path = p
                    break
            if task_path:
                break
    if task_path and os.path.exists(task_path):
        task_text = _read_text(task_path)
    return case, task_text, task_path


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------

def cmd_probe(args):
    import parse_documents as PD  # noqa: F401
    caps = {"python": sys.version.split()[0], "stdlib_only": True}
    try:
        import PIL  # noqa: F401
        caps["pillow"] = getattr(PIL, "__version__", "present")
    except Exception:
        caps["pillow"] = None
    try:
        from pdfkit import ocr
        caps["ocr"] = ocr.detect().to_dict()
    except Exception as exc:
        caps["ocr"] = {"error": str(exc)}
    vocab = R.get()
    caps["relations"] = len(vocab.relations)
    caps["cues"] = len(vocab.cue_index())
    caps["skill"] = {"name": SKILL_NAME, "version": SKILL_VERSION,
                     "schema": SCHEMA_VERSION, "vocab": VOCAB_VERSION}
    caps["notes"] = []
    if not caps.get("pillow"):
        caps["notes"].append("Pillow missing: claims_map.png is skipped")
    if not (caps.get("ocr") or {}).get("available"):
        caps["notes"].append("no OCR engine: scanned pages cannot be read")
    print(json.dumps(caps, ensure_ascii=False, indent=2))
    return 0


def cmd_contract(args):
    case, task_text, _ = _case_and_task(args)
    import parse_documents as PD
    declared, raw = PD.contract_fields(case)
    questions = AN.extract_questions(case, task_text)
    out = {
        "case_id": (case or {}).get("case_id"),
        "declared_fields": declared,
        "raw_contract": raw,
        "questions": questions,
        "inputs_declared": (case or {}).get("inputs") if isinstance(case, dict) else None,
        "note": ("a declared field is filled only when a claim, answer or source value "
                 "exists; anything else is reported as missing"),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_run(args):
    started = time.time()
    os.makedirs(args.out, exist_ok=True)
    log = P.Log(os.path.join(args.out, "run.log"))
    errors = []
    try:
        case, task_text, task_path = _case_and_task(args)
        opts = {
            "inputs": args.pdf or [],
            "task_path": task_path,
            "max_claims": args.max_claims,
            "no_ocr": args.no_ocr,
            "no_reparse": args.no_reparse,
            "sections": args.section or [],
            "now": args.now,
            "relations": args.relations,
        }
        if args.agent:
            agent = _read_json(args.agent)
            if not isinstance(agent, dict):
                raise SystemExit(f"agent file is not a JSON object: {args.agent}")
            opts["agent"] = agent
        pack, status = P.run_case(case, task_text, args.input, args.out, log=log, opts=opts)
        # the TriG document is written after the nanopublications are built
        trig_text = RDF.write_trig(
            [np_ for np_ in pack.get("nanopublications") or []],
            R.get(args.relations).prefixes,
            header_lines=[f"{SKILL_NAME} {SKILL_VERSION}",
                          "local identifiers (urn:nanopub:local:...), not trusty URIs",
                          f"generated {pack.get('generated_at')}"])
        artifacts = E.export_all(pack, args.out, trig_text=trig_text)
        pack["artifacts"] = artifacts
        result = E.build_result(pack)
        E.write_json(os.path.join(args.out, "result.json"), result)
        if args.audit:
            try:
                E.write_json(os.path.join(args.out, "structure.json"), {
                    "stats": pack.get("document"),
                    "sections": (pack.get("document") or {}).get("sections_named"),
                })
            except Exception as exc:       # never let the audit break the run
                errors.append({"stage": "audit", "error": str(exc)})
        summary = {
            "ok": result.get("status") != "failed",
            "status": result.get("status"),
            "case_id": result.get("case_id"),
            "out": args.out,
            "claims": len(result.get("claims") or []),
            "nanopublications": len(result.get("nanopublications") or []),
            "evidence_spans": result.get("evidence_count"),
            "answers": [{a.get("question_id"): a.get("status")}
                        for a in result.get("answers") or []],
            "missing_contract_fields": (result.get("output_contract") or {}).get("missing"),
            "verification": (result.get("verification") or {}).get("status"),
            "atomic_rate": ((result.get("quality") or {}).get("summary") or {}).get("atomic_rate"),
            "seconds": round(time.time() - started, 2),
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        if args.strict and (result.get("verification") or {}).get("status") == "fail":
            return 4
        return 0 if result.get("status") == "ok" else 3
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        log("FAILED: " + traceback.format_exc()[-1800:])
        errors.append({"stage": "run", "error": traceback.format_exc()[-1800:]})
        stub = {"case_id": None, "status": "failed",
                "status_reasons": ["the run raised an exception"],
                "skill": {"name": SKILL_NAME, "version": SKILL_VERSION},
                "errors": errors, "claims": [], "nanopublications": []}
        E.write_json(os.path.join(args.out, "result.json"), stub)
        return 1
    finally:
        log.close()


def cmd_seed(args):
    """Write the worksheet the model layer reads, plus a template answer file."""
    case, task_text, task_path = _case_and_task(args)
    os.makedirs(args.out, exist_ok=True)
    paths = P.discover_inputs(case, args.input, args.pdf or [], args.out, task_path)
    if not paths:
        raise SystemExit("no input document discovered")
    log = P.Log(os.path.join(args.out, "seed.log"))
    try:
        parse = P.analyse(paths[0], None, log, no_ocr=True)
        doc = DOC.build_doc(parse)
        vocab = R.get(args.relations)
        source = P.source_metadata(parse, doc, case, paths[0])
        questions = AN.extract_questions(case, task_text)
        lines = [f"# Claim worksheet: {source.get('title') or paths[0]}", ""]
        lines.append("Quote **block ids**, not page numbers.  Every claim you write must "
                     "cite at least one block id from this sheet.")
        lines.append("")
        lines.append(f"- case: `{source.get('sha256')}`")
        lines.append(f"- pages: {doc['stats']['pages']}, blocks: {doc['stats']['units']}, "
                     f"sections: {doc['stats']['sections']}")
        lines.append(f"- relations: `config/relations.json` "
                     f"({len(vocab.relations)} relations, {len(vocab.cue_index())} cues)")
        lines.append("")
        if questions:
            lines.append("## Questions")
            lines.append("")
            for q in questions:
                lines.append(f"- `{q['question_id']}` ({q['source']}): {q['question']}")
            lines.append("")
        budget = args.blocks or 40
        lines.append(f"## Candidate passages (first {budget} claim-bearing blocks)")
        lines.append("")
        shown = 0
        datasets = sorted(R.DATASETS)
        metrics = sorted(R.METRICS)
        for u in DOC.eligible_units(doc):
            if shown >= budget:
                break
            hits = []
            for sent in u["sentences"][:3]:
                ds = P.DC.decompose_sentence(u, sent, vocab, datasets, metrics)
                for d in ds:
                    hits.append(f"  - cue `{d['predicate']['cue']}` "
                                f"({d['predicate']['relation_id']}): {d['render'][:180]}")
            lines.append(f"### {u['block_id']} \u00b7 p{u['page']} \u00b7 "
                         f"{u.get('section_title') or ''} ({u.get('role')})")
            lines.append("")
            lines.append("> " + u["text"][:900].replace("\n", " "))
            lines.append("")
            if hits:
                lines.extend(hits[:6])
                lines.append("")
            shown += 1
        E.write_text(os.path.join(args.out, "worksheet.md"), "\n".join(lines) + "\n")
        template = {
            "case_id": (case or {}).get("case_id"),
            "claims": [{
                "text": "one sentence, in your words, one predicate",
                "subject": "the thing the sentence is about",
                "relation": "one id from config/relations.json, e.g. outperforms",
                "object": "what it is compared with / what value it takes",
                "quotes": ["p1_b2", "p1_b3"],
            }],
            "answers": [{"question_id": (questions[0]["question_id"] if questions
                                         else "q1"),
                         "answer": "your answer",
                         "claims": ["urn:nanopub:local:..."]}],
        }
        E.write_json(os.path.join(args.out, "agent_template.json"), template)
        print(json.dumps({"worksheet": os.path.join(args.out, "worksheet.md"),
                          "template": os.path.join(args.out, "agent_template.json"),
                          "blocks": shown, "questions": len(questions)},
                         ensure_ascii=False, indent=2))
        return 0
    finally:
        log.close()


def cmd_verify(args):
    result = _read_json(args.result)
    if not isinstance(result, dict):
        raise SystemExit(f"not a result file: {args.result}")
    case, task_text, task_path = _case_and_task(args)
    source = result.get("source") or {}
    path = args.pdf or source.get("path")
    if isinstance(args.pdf, list):
        path = args.pdf[0] if args.pdf else path
    if not path or not os.path.exists(path):
        found = P.discover_inputs(case, args.input, None, None, task_path)
        path = found[0] if found else None
    if not path:
        raise SystemExit("cannot find the source document to verify against")
    out_dir = args.out or os.path.dirname(os.path.abspath(args.result))
    os.makedirs(out_dir, exist_ok=True)
    log = P.Log(os.path.join(out_dir, "verify.log"))
    try:
        parse = P.analyse(path, None, log, no_ocr=True)
        doc = DOC.build_doc(parse)
        claims = result.get("claims") or []
        report = EV.verify(claims, doc)
        trig_path = os.path.join(out_dir, "nanopubs.trig")
        if os.path.exists(trig_path):
            try:
                triples, prefixes = RDF.parse_trig(_read_text(trig_path))
                graphs = {}
                for g, s, p, o in triples:
                    graphs[g] = graphs.get(g, 0) + 1
                np_types = [t for t in triples
                            if t[2]["v"].endswith("22-rdf-syntax-ns#type")
                            and t[3].get("v", "").endswith("nschema#Nanopublication")]
                report["trig"] = {"parsed": True, "triples": len(triples),
                                  "graphs": len(graphs),
                                  "nanopublications": len(np_types),
                                  "prefixes": sorted(prefixes)}
            except RDF.TrigError as exc:
                report["trig"] = {"parsed": False, "error": str(exc)}
                report["status"] = "fail"
                report.setdefault("warnings", []).append(f"TriG does not re-read: {exc}")
        report["source_reparsed"] = {"path": path, "sha256": doc.get("sha256"),
                                     "text_revision": doc.get("sha256")}
        E.write_json(os.path.join(out_dir, "verification.json"), report)
        print(json.dumps({k: report.get(k) for k in
                          ("status", "checked", "ok", "relocated", "span_mismatch",
                           "page_mismatch", "block_missing", "quote_mismatch",
                           "numeric_mismatch", "precision", "warnings")},
                         ensure_ascii=False, indent=2))
        if report.get("trig"):
            print(json.dumps({"trig": report["trig"]}, ensure_ascii=False, indent=2))
        return 0 if report.get("status") != "fail" else 4
    finally:
        log.close()


def cmd_export(args):
    result = _read_json(args.result)
    if not isinstance(result, dict):
        raise SystemExit(f"not a result file: {args.result}")
    claims = result.get("claims") or []
    out_dir = args.out or os.path.dirname(os.path.abspath(args.result))
    os.makedirs(out_dir, exist_ok=True)
    if args.format == "jsonl":
        rows = E.claim_rows(claims)
        path = os.path.join(out_dir, args.name or "claims.jsonl")
        E.write_jsonl(path, rows)
        print(json.dumps({"written": path, "rows": len(rows)}, ensure_ascii=False))
        return 0
    if args.format == "csv":
        rows = E.claim_rows(claims)
        path = os.path.join(out_dir, args.name or "claims.csv")
        fields = list(rows[0].keys()) if rows else ["claim_id"]
        import csv
        with open(path, "w", encoding="utf-8", newline="") as fh:
            wr = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
            wr.writeheader()
            for r in rows:
                wr.writerow({k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list))
                                 else v) for k, v in r.items()})
        print(json.dumps({"written": path, "rows": len(rows)}, ensure_ascii=False))
        return 0
    # trig: rebuild from result.json, re-parsing the source for the selectors
    source = result.get("source") or {}
    path = args.pdf[0] if isinstance(args.pdf, list) and args.pdf else (args.pdf or
                                                                       source.get("path"))
    if not path or not os.path.exists(path):
        raise SystemExit("cannot find the source document to rebuild TriG")
    log = P.Log(os.path.join(out_dir, "export.log"))
    try:
        parse = P.analyse(path, None, log, no_ocr=True)
        doc = DOC.build_doc(parse)
        vocab = R.get(args.relations)
        created = args.now or result.get("generated_at") or ""
        nps = [RDF.build_nanopub(c, doc, vocab, created, source) for c in claims]
        trig = RDF.write_trig(nps, vocab.prefixes,
                              header_lines=[f"{SKILL_NAME} {SKILL_VERSION}",
                                            "local identifiers, not trusty URIs",
                                            f"generated {created}"])
        out_path = os.path.join(out_dir, args.name or "nanopubs.trig")
        E.write_text(out_path, trig)
        print(json.dumps({"written": out_path, "nanopublications": len(nps),
                          "triples": sum(n["triples"] for n in nps)},
                         ensure_ascii=False))
        return 0
    finally:
        log.close()


def cmd_search(args):
    result = _read_json(args.result)
    if not isinstance(result, dict):
        raise SystemExit(f"not a result file: {args.result}")
    claims = result.get("claims") or []
    q_tokens = M.tokens(args.query)
    idf = AN._idf(claims)
    hits = []
    for c in claims:
        score = AN._score(c, q_tokens, idf, args.kind or "general")
        if score <= 0:
            continue
        ev = (c.get("evidence") or [{}])[0]
        hits.append({"score": score, "claim_id": c.get("claim_id"),
                     "page": ev.get("page"), "block_id": ev.get("block_id"),
                     "quote": (ev.get("quote") or "")[:240],
                     "subject": (c.get("subject") or {}).get("label"),
                     "relation": (c.get("relation") or {}).get("id"),
                     "object": (c.get("object") or {}).get("label")})
    hits.sort(key=lambda h: -h["score"])
    print(json.dumps({"query": args.query, "hits": hits[:args.top]},
                     ensure_ascii=False, indent=2))
    return 0 if hits else 3


def cmd_selftest(args):
    import selftest_nanopub
    return selftest_nanopub.run(args.out)


def build_parser():
    p = argparse.ArgumentParser(description="atomic claims + evidence -> nanopublications")
    sub = p.add_subparsers(dest="cmd")

    def common(sp):
        sp.add_argument("--input", help="case.json (the harness input)")
        sp.add_argument("--task", help="task.md path (default: next to case.json)")
        sp.add_argument("--pdf", nargs="*", default=None, help="explicit document(s)")
        sp.add_argument("--out", default="./output", help="output directory")
        sp.add_argument("--relations", default=None, help="relation vocabulary JSON")

    sp = sub.add_parser("probe", help="what does this machine have?")
    sp.set_defaults(func=cmd_probe)

    sp = sub.add_parser("contract", help="what does this case ask for?")
    common(sp)
    sp.set_defaults(func=cmd_contract)

    sp = sub.add_parser("run", help="produce the deliverable")
    common(sp)
    sp.add_argument("--agent", help="model layer: JSON with claims/answers to merge")
    sp.add_argument("--max-claims", type=int, default=0,
                    help="cap the nanopublication set (0 = no cap)")
    sp.add_argument("--section", action="append", help="restrict to sections by title")
    sp.add_argument("--no-ocr", action="store_true", help="never try OCR")
    sp.add_argument("--no-reparse", action="store_true",
                    help="skip the second parse used for verification")
    sp.add_argument("--now", help="pin the timestamp (ISO) for reproducibility")
    sp.add_argument("--strict", action="store_true", help="exit 4 when verification fails")
    sp.add_argument("--audit", action="store_true", help="also write structure.json")
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("seed", help="worksheet for the model layer")
    common(sp)
    sp.add_argument("--blocks", type=int, default=40)
    sp.set_defaults(func=cmd_seed)

    sp = sub.add_parser("verify", help="re-check every evidence span against the source")
    common(sp)
    sp.add_argument("--result", required=True)
    sp.set_defaults(func=cmd_verify)

    sp = sub.add_parser("export", help="re-emit an artifact from result.json")
    common(sp)
    sp.add_argument("--result", required=True)
    sp.add_argument("--format", choices=["trig", "jsonl", "csv"], default="trig")
    sp.add_argument("--name", default=None)
    sp.add_argument("--now", default=None)
    sp.set_defaults(func=cmd_export)

    sp = sub.add_parser("search", help="find claims by query")
    common(sp)
    sp.add_argument("--result", required=True)
    sp.add_argument("--query", required=True)
    sp.add_argument("--top", type=int, default=8)
    sp.add_argument("--kind", default=None)
    sp.set_defaults(func=cmd_search)

    sp = sub.add_parser("selftest", help="run the invariant suite on a fixture paper")
    sp.add_argument("--out", default="./selftest")
    sp.set_defaults(func=cmd_selftest)
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    try:
        return args.func(args) or 0
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""paper-kg command line.

Commands
--------
probe         what this machine can do (python, config, optional PDF engine)
contract      what the case declares (fields, questions, material files)
run           build the graph and write the deliverable (rule layer, no model)
incremental   same as run, but reuses a previous graph's node ids and display ids
query         ask one question against an existing result.json
verify        re-read the input and re-check every stored span
export        re-emit one export format from an existing result.json
selftest      run the invariant suite on generated fixtures

Exit codes: 0 ok, 2 nothing readable, 3 partial, 4 strict verification failed, 1 bug.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from pkg import emit as emit_mod            # noqa: E402
from pkg import evidence as evidence_mod    # noqa: E402
from pkg import ingest, pipeline, query     # noqa: E402
from pkg.lexicon import vocab as load_vocab  # noqa: E402


def _print(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def _read_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def cmd_probe(args):
    vocab = load_vocab()
    report = {
        "skill": {"name": "paper-kg", "version": pipeline.VERSION, "schema": pipeline.SCHEMA},
        "python": sys.version.split()[0],
        "python_ok": sys.version_info >= (3, 8),
        "standard_library_only": True,
        "config": {
            "entity_types": len(vocab.types),
            "required_entity_types": vocab.required_types,
            "relation_types": len(vocab.relations),
            "gazetteer_terms": len(vocab.gazetteer),
            "notes": vocab.notes,
        },
        "optional": {},
    }
    try:
        import fitz  # noqa: F401
        report["optional"]["pdf_engine"] = "PyMuPDF"
    except Exception:
        try:
            import pymupdf  # noqa: F401
            report["optional"]["pdf_engine"] = "pymupdf"
        except Exception:
            report["optional"]["pdf_engine"] = None
            report["optional"]["pdf_note"] = (
                "no PDF text engine found; PDF inputs will be reported as pdf_unparsed "
                "instead of guessed")
    _print(report)
    return 0


def cmd_contract(args):
    data = ingest.ingest(args.input)
    case = data["case"] or {}
    questions = query.extract_questions(case, data["task"])
    declared = ((case.get("output_contract") or {}).get("fields")) or []
    payload = {
        "input": args.input,
        "case_id": case.get("case_id"),
        "declared_fields": declared,
        "declared_questions": questions,
        "files_read": data["files_read"],
        "problems": data["problems"],
        "sources": [{"source_id": s["source_id"], "doi": s.get("doi"),
                     "title": s.get("title"), "authors": s.get("authors"),
                     "license": s.get("license"),
                     "origin_files": s.get("origin_files"),
                     "paragraphs": s.get("paragraph_count", 0)} for s in data["sources"]],
        "paragraphs": len(data["paragraphs"]),
        "paragraphs_with_source_ids": len([p for p in data["paragraphs"]
                                           if p["paragraph_id_origin"] == "source"]),
        "task_chars": len(data["task"] or ""),
    }
    _print(payload)
    return 0 if data["sources"] else 2


def cmd_run(args):
    baseline = None
    if args.baseline:
        baseline = _load_baseline(args.baseline)
    logs = []
    result, code = pipeline.run(args.input, args.out, strict=args.strict,
                                baseline_graph=baseline, log_sink=logs,
                                max_paragraphs=args.max_paragraphs)
    summary = {
        "status": result["status"],
        "status_reasons": result["status_reasons"],
        "case_id": result["case_id"],
        "nodes": len(result["nodes"]),
        "edges": len(result["edges"]),
        "queries": len(result["queries"]),
        "merges": len(result["merges"]),
        "conflicts": len(result["conflicts"]),
        "verification_passed": result["verification"]["passed"],
        "output_contract": {k: result["output_contract"][k]
                            for k in ("declared_count", "satisfied_count")},
        "output_dir": os.path.abspath(args.out),
        "artifacts": result["artifacts"],
    }
    _print(summary)
    return code


def _load_baseline(path):
    data = _read_json(path)
    nodes = data.get("nodes") or data.get("raw_nodes") or []
    edges = data.get("edges") or data.get("raw_edges") or []
    return {
        "display_ids": {n["node_id"]: n.get("display_id") for n in nodes
                        if n.get("display_id")},
        "raw_nodes": nodes,
        "raw_edges": edges,
    }


def cmd_incremental(args):
    baseline = _load_baseline(args.baseline)
    logs = []
    result, code = pipeline.run(args.input, args.out, strict=args.strict,
                                baseline_graph=baseline, log_sink=logs)
    change = result["change_log"][0]
    payload = {
        "status": result["status"],
        "baseline": args.baseline,
        "change_log": change,
        "checks": {
            "preserved_node_ids": change.get("nodes_preserved"),
            "display_ids_reused": all(
                any(n["node_id"] in baseline["display_ids"]
                    and n.get("display_id") == baseline["display_ids"][n["node_id"]]
                    for n in result["nodes"] if n["node_id"] in baseline["display_ids"])
                for _ in [0]),
        },
        "nodes": len(result["nodes"]),
        "edges": len(result["edges"]),
        "output_dir": os.path.abspath(args.out),
    }
    _print(payload)
    return code


def cmd_query(args):
    data = _read_json(args.result)
    graph = {"nodes": data.get("nodes") or [], "edges": data.get("edges") or [],
             "conflicts": data.get("conflicts") or []}
    answer = query.answer_question(args.query, graph)
    answer["query"] = args.query
    _print(answer)
    return 0


def cmd_verify(args):
    data = _read_json(args.result)
    paragraphs = data.get("paragraphs")
    if not paragraphs:
        # rebuild the paragraph set from the input, then re-check the stored spans
        fresh = ingest.ingest(args.input)
        paragraphs = fresh["paragraphs"]
    report = evidence_mod.verify(lambda: ingest.ingest(args.input), paragraphs,
                                 data.get("nodes") or [], data.get("edges") or [])
    _print(report)
    return 0 if report["passed"] else 4


def cmd_export(args):
    data = _read_json(args.result)
    out = args.out or os.path.dirname(os.path.abspath(args.result))
    nodes = data.get("nodes") or []
    edges = data.get("edges") or []
    if args.format == "dot":
        path = os.path.join(out, "graph.dot")
        emit_mod.export_dot(path, nodes, edges)
    elif args.format == "mmd":
        path = os.path.join(out, "graph.mmd")
        emit_mod.write_text(path, emit_mod.export_mermaid("", nodes, edges))
    elif args.format == "ttl":
        path = os.path.join(out, "graph.ttl")
        emit_mod.export_ttl(path, nodes, edges, data.get("sources") or [])
    elif args.format == "jsonl":
        path = os.path.join(out, "graph.jsonl")
        emit_mod.export_jsonl(path, nodes, edges)
    else:
        raise SystemExit(f"unknown format {args.format}")
    _print({"exported": path, "nodes": len(nodes), "edges": len(edges)})
    return 0


def cmd_selftest(args):
    from selftest_paperkg import run_selftest
    return run_selftest(args.out)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="paperkg", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("probe")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("contract")
    p.add_argument("--input", default="/input/case.json")
    p.set_defaults(func=cmd_contract)

    p = sub.add_parser("run")
    p.add_argument("--input", default="/input/case.json")
    p.add_argument("--out", default="/app/output")
    p.add_argument("--strict", action="store_true")
    p.add_argument("--baseline", default=None)
    p.add_argument("--max-paragraphs", type=int, default=None)
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("incremental")
    p.add_argument("--input", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--baseline", required=True)
    p.add_argument("--strict", action="store_true")
    p.set_defaults(func=cmd_incremental)

    p = sub.add_parser("query")
    p.add_argument("--result", required=True)
    p.add_argument("--query", required=True)
    p.set_defaults(func=cmd_query)

    p = sub.add_parser("verify")
    p.add_argument("--result", required=True)
    p.add_argument("--input", default="/input/case.json")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("export")
    p.add_argument("--result", required=True)
    p.add_argument("--format", choices=["dot", "mmd", "ttl", "jsonl"], default="dot")
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("selftest")
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_selftest)

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 1
    try:
        return args.func(args)
    except BrokenPipeError:
        return 0
    except Exception as exc:  # a bug, not a data problem
        sys.stderr.write(f"paperkg: internal error: {exc}\n")
        import traceback
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())

"""The run: ingest -> mentions -> nodes -> alignment -> edges -> queries -> verify.

Order matters and is deliberate:

1. **ingest** groups paragraphs by scope (never by file), so an index file and a
   full-text file are one paper seen twice.
2. **mentions** are verbatim spans, typed by the vocabulary in ``config/``.
3. **noun-phrase fallbacks** found while resolving relation endpoints are added to
   the mention pool, so an endpoint that became an edge also becomes a node.
4. **nodes** are content-hash identities, then merged through declared acronym
   definitions only.
5. **edges** are built, deduplicated, and evidence is attached and graded.
6. **alignment** records each cross-paper merge and each refusal to merge.
7. **queries** are executed against the finished graph.
8. **verify** re-reads the input from disk and re-checks every span.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import sys

from . import emit, entities, evidence as evidence_mod, graph as graph_mod, ingest, query
from . import relations as relations_mod
from .lexicon import vocab as load_vocab

VERSION = "1.0.0"
SCHEMA = "1.0"


def _now():
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _log_line(log, message):
    log.append(f"[{_now()}] {message}")


# --------------------------------------------------------------------------- #
# conclusion nodes
# --------------------------------------------------------------------------- #

def add_conclusion_nodes(nodes, drafts, node_of_bucket):
    """Create one node per asserted proposition; attach it to its draft."""
    made = []
    for draft in drafts:
        conclusion = draft.get("conclusion")
        if not conclusion:
            continue
        proposition = conclusion["proposition"]
        key = graph_mod.alignment_key(proposition)
        if not key:
            continue
        bucket_key = ("conclusion", "concept", key)
        node = node_of_bucket.get(bucket_key)
        if node is None:
            node_id = f"N:C:{graph_mod._uid('conclusion', 'concept', key, n=10)}"
            node = {
                "node_id": node_id,
                "type": "conclusion",
                "label": proposition,
                "scope": "concept",
                "alignment_key": key,
                "aliases": [],
                "surfaces": [{"surface": proposition,
                              "sources": [draft["source_id"]]}],
                "mentions": [],
                "papers": [],
                "cross_paper": False,
                "paragraph_count": 0,
                "mention_count": 0,
                "evidence_kind": "paragraph",
                "polarity": conclusion["polarity"],
                "polarity_evidence": conclusion["polarity_evidence"],
            }
            nodes.append(node)
            node_of_bucket[bucket_key] = node
            made.append(node)
        if draft["source_id"] not in node["papers"]:
            node["papers"].append(draft["source_id"])
            node["papers"] = sorted(node["papers"])
        node["mentions"].append({
            "surface": proposition,
            "type": "conclusion",
            "source_id": draft["source_id"],
            "paragraph_id": draft["paragraph_id"],
            "char_start": conclusion["char_start"],
            "char_end": conclusion["char_end"],
            "section": draft.get("section"),
            "origin": "proposition",
            "type_confidence": "high",
            "type_evidence": ["assertion_cue", f"polarity:{conclusion['polarity']}"],
            "alignment_key": key,
        })
        node["paragraph_count"] = len({(m["source_id"], m["paragraph_id"])
                                       for m in node["mentions"] if m.get("paragraph_id")})
        node["mention_count"] = len(node["mentions"])
        node["cross_paper"] = len(node["papers"]) > 1
        draft["_object_node"] = node
    return made


# --------------------------------------------------------------------------- #
# coverage / quality
# --------------------------------------------------------------------------- #

CORE_TYPES = ("researcher", "material", "method", "task", "metric", "conclusion")


def coverage_report(vocab, nodes, edges):
    entity_counts = {}
    for type_id in vocab.type_order:
        members = [n for n in nodes if n["type"] == type_id]
        entity_counts[type_id] = {
            "nodes": len(members),
            "papers": len({p for n in members for p in n["papers"]}),
            "required": vocab.types[type_id]["required"],
            "label_zh": vocab.types[type_id]["label_zh"],
        }
    relation_counts = {}
    for rid in vocab.relation_order:
        members = [e for e in edges if e["relation"] == rid]
        relation_counts[rid] = {
            "edges": len(members),
            "grade_a": len([e for e in members if e["evidence_grade"] == "A"]),
            "cross_paper": len([e for e in members if e.get("cross_paper")]),
            "label_zh": vocab.relations[rid]["label_zh"],
        }
    missing_core = [t for t in CORE_TYPES
                    if entity_counts.get(t, {}).get("nodes", 0) == 0]
    used_relations = [r for r, info in relation_counts.items() if info["edges"]]
    return {
        "entity_types": entity_counts,
        "relation_types": relation_counts,
        "core_entity_types": list(CORE_TYPES),
        "missing_core_entity_types": missing_core,
        "core_types_present": len(CORE_TYPES) - len(missing_core),
        "relations_used": used_relations,
        "required_entity_types": vocab.required_types,
    }


def quality_report(nodes, edges, rejected, issues, stats):
    problems = []
    for edge in edges:
        if not edge["evidence"]:
            problems.append({"rule": "G1_no_evidence", "edge_id": edge["edge_id"]})
        if edge["evidence_grade"] == "B" and edge["subject"]["type"] == "conclusion":
            problems.append({"rule": "G5_conclusion_as_subject", "edge_id": edge["edge_id"]})
        if edge["values"] and len({v["value"] for v in edge["values"]}) > 1:
            problems.append({"rule": "G3_values_from_different_papers",
                             "edge_id": edge["edge_id"],
                             "values": [v["value"] for v in edge["values"]]})
        if edge["cross_paper"] and edge["relation"] == "reports" and not edge.get("value_note"):
            pass
    for node in nodes:
        if node["scope"] == "concept" and node.get("mention_count") == 0 \
                and node.get("evidence_kind") != "document_metadata":
            problems.append({"rule": "G2_node_without_mention", "node_id": node["node_id"]})
        if node["evidence_kind"] == "document_metadata":
            problems.append({"rule": "G7_metadata_only_anchor", "node_id": node["node_id"]})
    by_rule = {}
    for problem in problems:
        by_rule.setdefault(problem["rule"], 0)
        by_rule[problem["rule"]] += 1
    grade_counts = {"A": 0, "B": 0, "C": 0, "D": 0}
    for edge in edges:
        grade_counts[edge["evidence_grade"]] = grade_counts.get(edge["evidence_grade"], 0) + 1
    return {
        "issues": problems[:200],
        "issues_by_rule": by_rule,
        "edge_grades": grade_counts,
        "rejected_count": len(rejected),
        "skipped_cue_count": len(issues),
        "cross_paper_ratio": round(
            len([e for e in edges if e.get("cross_paper")]) / max(1, len(edges)), 3),
    }


# --------------------------------------------------------------------------- #
# the run
# --------------------------------------------------------------------------- #

def run(input_path, out_dir, *, strict=False, baseline_graph=None, log_sink=None,
        max_paragraphs=None):
    log = []
    _log_line(log, f"paper-kg {VERSION} (schema {SCHEMA}); python {sys.version.split()[0]}")
    vocab = load_vocab()
    for note in vocab.notes:
        _log_line(log, f"config: {note}")

    # 1. ingest ------------------------------------------------------------ #
    data = ingest.ingest(input_path, log=lambda m: _log_line(log, m))
    sources = data["sources"]
    paragraphs = data["paragraphs"]
    if max_paragraphs and len(paragraphs) > max_paragraphs:
        paragraphs = paragraphs[:max_paragraphs]
        _log_line(log, f"capped paragraphs at {max_paragraphs}")
    _log_line(log, f"sources={len(sources)} paragraphs={len(paragraphs)} "
                   f"problems={len(data['problems'])}")

    # 2. mentions ---------------------------------------------------------- #
    mention_index = entities.extract_document(
        paragraphs, vocab, log=lambda m: _log_line(log, m))
    all_mentions = []
    for key, entry in mention_index.items():
        all_mentions.extend(entry["mentions"])

    # 3. relation drafts (also mints noun-phrase endpoints) ----------------- #
    drafts, derived, issues = relations_mod.extract_document(
        paragraphs, mention_index, vocab, log=lambda m: _log_line(log, m))
    all_mentions.extend(derived)
    _log_line(log, f"mentions total={len(all_mentions)} derived={len(derived)}")

    # 4. nodes ------------------------------------------------------------- #
    nodes, mention_to_node, node_of_bucket = graph_mod.build_nodes(
        mention_index, all_mentions, sources)
    acronym_pairs = []
    for key, entry in mention_index.items():
        for pair in entry.get("acronym_pairs") or []:
            acronym_pairs.append({**pair, "source_id": key[0], "paragraph_id": key[1]})
    nodes, mention_to_node, acronym_records = graph_mod.apply_acronym_merges(
        nodes, mention_to_node, acronym_pairs, log=lambda m: _log_line(log, m))
    nodes, mention_to_node, head_records = graph_mod.merge_generic_variants(
        nodes, mention_to_node, log=lambda m: _log_line(log, m))
    acronym_records.extend(head_records)
    nodes, mention_to_node, more_records = graph_mod.apply_acronym_merges(
        nodes, mention_to_node, acronym_pairs, log=lambda m: _log_line(log, m))
    acronym_records.extend(more_records)
    node_of_bucket = {(n["type"], n["scope"], n["alignment_key"]): n for n in nodes}

    conclusions = add_conclusion_nodes(nodes, drafts, node_of_bucket)
    _log_line(log, f"nodes={len(nodes)} (conclusion nodes {len(conclusions)})")
    graph_mod.assign_display_ids(nodes, (baseline_graph or {}).get("display_ids"))

    # 5. edges ------------------------------------------------------------- #
    paragraphs_by_key = {(p["source_id"], p["paragraph_id"]): p for p in paragraphs}
    edges, rejected = graph_mod.assemble_edges(
        drafts, mention_to_node, vocab, paragraphs_by_key)
    node_by_id = {n["node_id"]: n for n in nodes}
    for edge in edges:
        edge["pivot_cross_paper"] = edge["cross_paper"] or any(
            (node_by_id.get(edge[role]["node_id"]) or {}).get("cross_paper")
            for role in ("subject", "object"))
    _log_line(log, f"edges={len(edges)} rejected={len(rejected)}")

    # 6. alignment + conflicts --------------------------------------------- #
    groups, merges, conflicts = graph_mod.align(nodes, sources, acronym_records)
    value_conflicts = graph_mod.find_value_conflicts(edges, sources)
    conflicts.extend(value_conflicts)
    _log_line(log, f"alignment groups={len(groups)} merges={len(merges)} "
                   f"conflicts={len(conflicts)}")

    # node best grade ------------------------------------------------------- #
    edge_grade_by_node = {}
    for edge in edges:
        for role in ("subject", "object"):
            node_id = edge[role]["node_id"]
            current = edge_grade_by_node.get(node_id)
            rank = {"A": 3, "B": 2, "C": 1, "D": 0}
            if current is None or rank.get(edge["evidence_grade"], 0) > rank.get(current, 0):
                edge_grade_by_node[node_id] = edge["evidence_grade"]
    for node in nodes:
        node["evidence_grade_best"] = edge_grade_by_node.get(
            node["node_id"], "M" if node["evidence_kind"] == "document_metadata" else "B")

    stats = {
        "paragraphs": len(paragraphs),
        "paragraphs_with_ids": len([p for p in paragraphs
                                    if p["paragraph_id_origin"] == "source"]),
        "paragraphs_synthesized_ids": len([p for p in paragraphs
                                           if p["paragraph_id_origin"] == "synthesized"]),
        "mentions": len([m for m in all_mentions if m.get("type")]),
        "mentions_untyped": sum(len(e["untyped"]) for e in mention_index.values()),
        "nodes": len(nodes),
        "edges": len(edges),
        "cross_paper_edges": len([e for e in edges if e.get("cross_paper")]),
        "cross_paper_nodes": len([n for n in nodes if n.get("cross_paper")]),
        "edges_grade_A": len([e for e in edges if e["evidence_grade"] == "A"]),
        "edges_grade_B": len([e for e in edges if e["evidence_grade"] == "B"]),
        "edges_grade_C": len([e for e in edges if e["evidence_grade"] == "C"]),
        "alignment_groups": len(groups),
        "merges": len(merges),
        "conflicts": len(conflicts),
        "skipped_cues": len(issues),
        "acronym_definitions": len(acronym_pairs),
    }

    # 7. queries ----------------------------------------------------------- #
    questions = query.extract_questions(data["case"], data["task"])
    _log_line(log, f"declared questions: {len(questions)}")
    provisional = {"nodes": nodes, "edges": edges, "conflicts": conflicts}
    query_results = query.run_all(provisional, questions)
    answered = [q for q in query_results if q.get("status") == "answered"]
    _log_line(log, f"queries executed: {len(query_results)} "
                   f"({len(answered)} answered, "
                   f"{len([q for q in query_results if q.get('status') == 'partial'])} partial)")

    # 8. verification ------------------------------------------------------ #
    def fresh():
        return ingest.ingest(input_path)

    verification = evidence_mod.verify(fresh, paragraphs, nodes, edges, tolerate=0)
    _log_line(log, f"verification passed={verification['passed']} "
                   f"relocated={len(verification['relocated'])} "
                   f"failures={verification['failures']}")

    # 9. honesty layers ---------------------------------------------------- #
    uncertainty = []
    if data["problems"]:
        for problem in data["problems"]:
            uncertainty.append({
                "kind": "input_problem",
                "detail": f"{problem.get('file')}: {problem.get('problem')} "
                          f"{problem.get('detail') or ''}".strip(),
            })
    if stats["paragraphs_synthesized_ids"]:
        uncertainty.append({
            "kind": "synthesized_paragraph_ids",
            "detail": (f"{stats['paragraphs_synthesized_ids']} paragraph(s) carried no publisher "
                       "id; a positional id was assigned and is labelled "
                       "paragraph_id_origin='synthesized'. It is not a JATS paragraph id and not "
                       "a PDF page number."),
        })
    if not sources:
        uncertainty.append({"kind": "no_source", "detail": "no readable material file was found"})
    metadata_nodes = [n for n in nodes if n["evidence_kind"] == "document_metadata"]
    if metadata_nodes:
        uncertainty.append({
            "kind": "metadata_anchored_nodes",
            "detail": (f"{len(metadata_nodes)} researcher node(s) come from the author list in the "
                       "document metadata, not from a paragraph span; they carry "
                       "evidence_kind='document_metadata' and grade 'M' and must not be cited "
                       "as a quoted finding."),
        })
    if any("pdf" in str(m) for p in paragraphs for m in (p.get("markup") or [])):
        uncertainty.append({
            "kind": "pdf_positions",
            "detail": ("paragraphs came from a PDF, so paragraph ids are synthetic "
                       "(page + block) and page numbers are real PDF pages, not JATS ids"),
        })
    if stats["mentions_untyped"]:
        uncertainty.append({
            "kind": "untyped_mentions",
            "detail": (f"{stats['mentions_untyped']} surface(s) looked like entities but matched no "
                       "type marker; they are listed in mentions[] with type null and were not "
                       "promoted to nodes"),
        })
    if issues:
        by_reason = {}
        for issue in issues:
            by_reason[issue["reason"]] = by_reason.get(issue["reason"], 0) + 1
        uncertainty.append({
            "kind": "skipped_cues",
            "detail": ("cues that did not yield a typed endpoint: "
                       + ", ".join(f"{k}={v}" for k, v in sorted(by_reason.items()))
                       + " (each is listed in skipped[] with its paragraph id)"),
        })
    if not questions:
        uncertainty.append({
            "kind": "no_declared_questions",
            "detail": ("the case declared no questions; five canonical queries were executed "
                       "instead and are marked origin='canonical'"),
        })
    gaps = []
    declared = ((data["case"].get("output_contract") or {}).get("fields")
                if isinstance(data["case"], dict) else None) or []
    coverage = coverage_report(vocab, nodes, edges)
    for type_id in coverage["missing_core_entity_types"]:
        gaps.append({
            "gap": f"entity_type:{type_id}",
            "detail": ("no surface in the material could be typed as this; the vocabulary was "
                       "not stretched to invent one. A paper outside this type's domain simply "
                       "has none, and the graph says so rather than filling it in."),
            "where_to_look": "the source paragraphs, searching the gazetteer in config/",
        })
    if not [q for q in query_results if q.get("origin") != "canonical"]:
        gaps.append({"gap": "declared_questions", "detail": "none declared by the case",
                     "where_to_look": "case.json questions / task.md"})

    status = "ok"
    status_reasons = []
    if not sources or not paragraphs:
        status = "failed"
        status_reasons.append("no readable material")
    else:
        if verification["failures"]:
            status = "partial"
            status_reasons.append(
                f"{verification['failures']} span(s) failed the independent re-check")
        if data["problems"]:
            if status == "ok":
                status = "partial"
            status_reasons.append(f"{len(data['problems'])} input problem(s); see uncertainty")
        if coverage["missing_core_entity_types"] and coverage["core_types_present"] <= 3:
            if status == "ok":
                status = "partial"
            status_reasons.append(
                "only " + str(coverage["core_types_present"]) + " of "
                + str(len(CORE_TYPES)) + " core entity types were found (missing: "
                + ", ".join(coverage["missing_core_entity_types"]) + ")")
        if not edges:
            status = "partial"
            status_reasons.append("no evidenced relation was extracted")

    # 10. change log against a baseline graph ------------------------------ #
    change_log = []
    if baseline_graph:
        prior_nodes = {n["node_id"]: n for n in baseline_graph.get("raw_nodes") or []}
        prior_edges = {e["edge_id"]: e for e in baseline_graph.get("raw_edges") or []}
        kept, added = [], []
        for node in nodes:
            if node["node_id"] in prior_nodes:
                kept.append({"node_id": node["node_id"],
                             "display_id": node.get("display_id"),
                             "prior_display_id": prior_nodes[node["node_id"]].get("display_id"),
                             "change": "unchanged_identity"})
            else:
                added.append({"node_id": node["node_id"], "label": node["label"],
                              "type": node["type"],
                              "display_id": node.get("display_id")})
        retyped = [{"node_id": n["node_id"], "from": prior_nodes[n["node_id"]]["type"],
                    "to": n["type"]}
                   for n in nodes
                   if n["node_id"] in prior_nodes
                   and prior_nodes[n["node_id"]]["type"] != n["type"]]
        new_edges = [e["edge_id"] for e in edges if e["edge_id"] not in prior_edges]
        change_log = [{
            "change": "incremental_update",
            "baseline_nodes": len(prior_nodes),
            "baseline_edges": len(prior_edges),
            "nodes_preserved": len(kept),
            "nodes_added": len(added),
            "edges_added": len(new_edges),
            "edges_removed": len([eid for eid in prior_edges
                                  if eid not in {e["edge_id"] for e in edges}]),
            "identity_policy": ("node_id is a content hash of (type, alignment_key), so a "
                                "preserved node keeps both its id and its display id"),
            "retyped": retyped,
            "added_nodes": added[:50],
        }]
    else:
        change_log = [{
            "change": "initial_build",
            "identity_policy": ("node_id = sha1(type|scope|alignment_key); display ids are "
                                "assigned once and reused when a baseline graph is supplied"),
            "nodes": len(nodes), "edges": len(edges),
        }]

    # 11. result ----------------------------------------------------------- #
    result = {
        "case_id": (data["case"] or {}).get("case_id")
                   or os.path.basename(os.path.dirname(os.path.abspath(input_path)))
                   or "case",
        "skill": {"name": "paper-kg", "version": VERSION, "schema": SCHEMA,
                  "rule_layer_only": True},
        "status": status,
        "status_reasons": status_reasons,
        "generated_at": _now(),
        "input": {
            "case_path": data.get("case_path"),
            "base_dir": data.get("base_dir"),
            "files_read": data.get("files_read"),
            "task_chars": len(data.get("task") or ""),
            "declared_fields": declared,
            "declared_questions": [q["question"] for q in questions],
        },
        "sources": [
            {**{k: v for k, v in source.items() if k != "extra"},
             "paragraphs": source.get("paragraph_count", 0)}
            for source in sources
        ],
        "graph_stats": stats,
        "coverage": coverage,
        "nodes": nodes,
        "edges": edges,
        "alignment_groups": groups,
        "merges": merges,
        "conflicts": conflicts,
        "queries": query_results,
        "mentions": [m for m in all_mentions if m.get("type")][:3000],
        "untyped_mentions": [
            m for entry in mention_index.values() for m in entry["untyped"]][:800],
        "skipped": issues[:400],
        "rejected": rejected[:400],
        "uncertainty": uncertainty,
        "gaps": gaps,
        "change_log": change_log,
        "verification": verification,
        "quality": quality_report(nodes, edges, rejected, issues, stats),
    }
    result["output_contract"] = emit.satisfy_contract(result, declared)
    if not declared:
        result["output_contract"]["note"] = (
            "the case declared no output_contract.fields; the graph contract is used "
            "(nodes, edges, evidence, queries, uncertainty)")

    run_log_text = "\n".join(log) + "\n"
    emit.export_all(out_dir, result, run_log_text=run_log_text)
    if log_sink:
        log_sink.append(run_log_text)

    if strict and (status != "ok" or not verification["passed"]):
        return result, 4
    if status == "failed":
        return result, 2
    if status == "partial":
        return result, 3
    return result, 0

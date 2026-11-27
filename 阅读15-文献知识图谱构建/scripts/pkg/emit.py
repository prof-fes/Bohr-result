"""Delivery: result.json plus the readable graph exports a reviewer can open.

Nothing here re-derives knowledge; it only serialises what the pipeline decided.
Every export is a projection of the same node/edge set, so a node id in
``graph.dot`` is the node id in ``result.json`` and in ``nodes.csv``.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os

CONTRACT_ALIASES = {
    "entities": "nodes", "entity": "nodes", "nodes": "nodes", "graph_nodes": "nodes",
    "relations": "edges", "relation": "edges", "edges": "edges", "triples": "edges",
    "triple": "edges", "relationships": "edges", "facts": "edges",
    "evidence": "evidence", "citations": "evidence", "quotes": "evidence",
    "provenance": "evidence", "sources": "sources", "source": "sources",
    "queries": "queries", "query": "queries", "questions": "queries",
    "answers": "queries", "qa": "queries",
    "conflicts": "conflicts", "merges": "merges", "alignment": "alignment_groups",
    "aliases": "merges", "graph": "nodes",
    "uncertainty": "uncertainty", "gaps": "gaps", "status": "status",
    "case_id": "case_id", "summary": "summary", "statistics": "summary",
    "stats": "summary", "metrics": "summary",
}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=False)
        fh.write("\n")


def write_text(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def _counts(result):
    return {
        "sources": len(result.get("sources") or []),
        "paragraphs": result.get("graph_stats", {}).get("paragraphs", 0),
        "nodes": len(result.get("nodes") or []),
        "edges": len(result.get("edges") or []),
        "evidence_rows": sum(len(e.get("evidence") or []) for e in result.get("edges") or []),
        "merges": len(result.get("merges") or []),
        "conflicts": len(result.get("conflicts") or []),
        "queries": len(result.get("queries") or []),
        "rejected": len(result.get("rejected") or []),
    }


def satisfy_contract(result, declared_fields):
    """Map declared output_contract fields onto what was actually produced."""
    satisfied, missing, mapping = [], [], {}
    counts = _counts(result)
    values = {
        "nodes": counts["nodes"], "edges": counts["edges"],
        "evidence": counts["evidence_rows"], "sources": counts["sources"],
        "queries": counts["queries"], "conflicts": counts["conflicts"],
        "merges": counts["merges"],
        "alignment_groups": len(result.get("alignment_groups") or []),
        "uncertainty": len(result.get("uncertainty") or []),
        "gaps": len(result.get("gaps") or []),
        "summary": 1 if counts["nodes"] or counts["edges"] else 0,
    }
    for field in declared_fields or []:
        key = str(field).strip()
        low = key.lower().replace("-", "_").replace(" ", "_")
        target = CONTRACT_ALIASES.get(low)
        if target is None:
            # a declared field we do not recognise is reported, not guessed
            missing.append({"field": key, "reason": "unknown_field"})
            continue
        mapping[key] = target
        if target == "status":
            satisfied.append({"field": key, "mapped_to": "status", "value": result.get("status")})
        elif target == "case_id":
            satisfied.append({"field": key, "mapped_to": "case_id",
                              "value": result.get("case_id")})
        elif values.get(target, 0) > 0:
            satisfied.append({"field": key, "mapped_to": target, "count": values[target]})
        else:
            missing.append({"field": key, "mapped_to": target, "reason": "empty_in_this_case"}
                           )
    return {"declared": list(declared_fields or []),
            "mapping": mapping,
            "satisfied": satisfied,
            "missing": missing,
            "satisfied_count": len(satisfied),
            "declared_count": len(declared_fields or [])}


# --------------------------------------------------------------------------- #
# exports
# --------------------------------------------------------------------------- #

def _dot_escape(text):
    return (text or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")[:80]


def export_dot(path, nodes, edges):
    colors = {"method": "#4e79a7", "material": "#59a14f", "metric": "#e15759",
              "task": "#f28e2b", "researcher": "#b07aa1", "conclusion": "#76b7b2",
              "dataset": "#9c755f"}
    lines = ["digraph paper_kg {", '  rankdir=LR;', '  node [shape=box, style="rounded,filled",'
             ' fontname="Helvetica", fontsize=9];',
             '  edge [fontname="Helvetica", fontsize=8];']
    for node in nodes:
        color = colors.get(node["type"], "#bab0ac")
        lines.append(
            f'  "{node["node_id"]}" [label="{_dot_escape(node.get("display_id", ""))} '
            f'{_dot_escape(node["label"])}\\n({node["type"]})", fillcolor="{color}"];')
    styles = {"uses": "solid", "evaluated_on": "dashed", "compares_with": "dotted",
              "outperforms": "bold", "supports": "solid", "contradicts": "bold",
              "reports": "dashed", "extends": "dotted", "cites": "dotted"}
    for edge in edges:
        style = styles.get(edge["relation"], "solid")
        color = "#c00000" if edge["relation"] == "contradicts" else "#333333"
        lines.append(
            f'  "{edge["subject"]["node_id"]}" -> "{edge["object"]["node_id"]}" '
            f'[label="{_dot_escape(edge["relation"])}", style={style}, color="{color}"];')
    lines.append("}")
    write_text(path, "\n".join(lines) + "\n")


def export_mermaid(path, nodes, edges, limit_nodes=40, limit_edges=60):
    alias = {}
    for idx, node in enumerate(nodes[:limit_nodes], 1):
        alias[node["node_id"]] = f"n{idx}"
    lines = ["```mermaid", "graph LR"]
    for node in nodes[:limit_nodes]:
        label = node["label"].replace('"', "'")
        lines.append(f'  {alias[node["node_id"]]}["{label}<br/><i>{node["type"]}</i>"]')
    used = 0
    for edge in edges:
        if edge["subject"]["node_id"] in alias and edge["object"]["node_id"] in alias:
            lines.append(f'  {alias[edge["subject"]["node_id"]]} -->|"{edge["relation"]}"| '
                         f'{alias[edge["object"]["node_id"]]}')
            used += 1
            if used >= limit_edges:
                break
    lines.append("```")
    return "\n".join(lines) + "\n"


TTL_PREFIX = """@prefix pkg: <https://example.org/paper-kg/> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix prov: <http://www.w3.org/ns/prov#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

"""


def _ttl_literal(text):
    return '"' + (text or "").replace("\\", "\\\\").replace('"', '\\"') \
        .replace("\n", "\\n") + '"'


def export_ttl(path, nodes, edges, sources):
    lines = [TTL_PREFIX]
    for source in sources:
        sid = source["source_id"]
        lines.append(f"pkg:{sid} a pkg:Paper ;")
        if source.get("doi"):
            lines.append(f"  pkg:doi {_ttl_literal(source['doi'])} ;")
        if source.get("title"):
            lines.append(f"  rdfs:label {_ttl_literal(source['title'][:200])} ;")
        if source.get("license"):
            lines.append(f"  pkg:license {_ttl_literal(source['license'][:120])} ;")
        lines.append(f"  pkg:paragraphs {int(source.get('paragraphs') or 0)} .\n")
    for node in nodes:
        lines.append(f"pkg:{node['node_id'].replace(':', '_')} a pkg:{node['type']} ;")
        lines.append(f"  rdfs:label {_ttl_literal(node['label'])} ;")
        lines.append(f"  pkg:scope {_ttl_literal(node['scope'])} ;")
        for source_id in node["papers"]:
            lines.append(f"  prov:wasAttributedTo pkg:{source_id} ;")
        for mention in node["mentions"][:12]:
            if mention.get("paragraph_id"):
                lines.append(
                    f"  pkg:mentionedIn pkg:{mention['source_id']}_{mention['paragraph_id']} ;")
        lines.append("  .\n")
    for edge in edges:
        eid = edge["edge_id"].replace(":", "_")
        lines.append(f"pkg:{eid} a pkg:Relation ;")
        lines.append(f"  pkg:relationType pkg:{edge['relation']} ;")
        lines.append(f"  pkg:subject pkg:{edge['subject']['node_id'].replace(':', '_')} ;")
        lines.append(f"  pkg:object pkg:{edge['object']['node_id'].replace(':', '_')} ;")
        if edge.get("values"):
            for value in edge["values"]:
                lines.append(f"  pkg:value {_ttl_literal(value['value'] + ' ' + (value.get('unit') or ''))} ;")
        for evidence in edge["evidence"][:6]:
            lines.append(
                f"  pkg:evidenceAt pkg:{evidence['source_id']}_{evidence['paragraph_id']} ;")
            lines.append(f"  pkg:quote {_ttl_literal(evidence['quote'][:400])} ;")
        lines.append("  .\n")
    write_text(path, "\n".join(lines))


def export_csv(out_dir, nodes, edges):
    node_path = os.path.join(out_dir, "nodes.csv")
    with open(node_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["display_id", "node_id", "type", "label", "scope", "papers",
                         "mention_count", "paragraph_count", "aliases",
                         "first_source", "first_paragraph", "evidence_grade"])
        for node in nodes:
            first = next((m for m in node["mentions"] if m.get("paragraph_id")), None)
            writer.writerow([
                node.get("display_id"), node["node_id"], node["type"], node["label"],
                node["scope"], ";".join(node["papers"]), node.get("mention_count", 0),
                node.get("paragraph_count", 0),
                " | ".join(a["surface"] for a in node.get("aliases", [])),
                first["source_id"] if first else "",
                first.get("paragraph_id") if first else "",
                node.get("evidence_grade_best", ""),
            ])
    edge_path = os.path.join(out_dir, "edges.csv")
    with open(edge_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["display_id", "edge_id", "relation", "subject", "subject_type",
                         "object", "object_type", "papers", "cross_paper", "evidence_grade",
                         "values", "datasets", "attribution", "source_id", "paragraph_id",
                         "quote"])
        for edge in edges:
            first = (edge.get("evidence") or [{}])[0]
            writer.writerow([
                edge.get("display_id"), edge["edge_id"], edge["relation"],
                edge["subject"]["label"], edge["subject"]["type"],
                edge["object"]["label"], edge["object"]["type"],
                ";".join(edge["papers"]), edge.get("cross_paper", False),
                edge.get("evidence_grade"),
                " | ".join(f"{v['value']}{(' ' + v['unit']) if v.get('unit') else ''}"
                           for v in edge.get("values") or []),
                " | ".join(edge.get("qualifiers", {}).get("dataset") or []),
                edge.get("attribution_kind"),
                first.get("source_id", ""), first.get("paragraph_id", ""),
                (first.get("quote") or "")[:400],
            ])
    return [node_path, edge_path]


def export_jsonl(path, nodes, edges):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for node in nodes:
            fh.write(json.dumps({"kind": "node", **node}, ensure_ascii=False) + "\n")
        for edge in edges:
            fh.write(json.dumps({"kind": "edge", **edge}, ensure_ascii=False) + "\n")


# --------------------------------------------------------------------------- #
# report
# --------------------------------------------------------------------------- #

def _short(text, limit=110):
    text = (text or "").replace("\n", " ")
    return text if len(text) <= limit else text[:limit - 1] + "\u2026"


def build_report(result, nodes, edges, queries):
    lines = []
    add = lines.append
    add(f"# Knowledge graph: {result.get('case_id')}")
    add("")
    add(f"Status **{result.get('status')}** \u00b7 {result.get('graph_stats', {}).get('paragraphs', 0)} "
        f"paragraphs \u00b7 {len(nodes)} nodes \u00b7 {len(edges)} edges \u00b7 "
        f"{len(result.get('queries') or [])} queries")
    if result.get("status_reasons"):
        for reason in result["status_reasons"]:
            add(f"- {reason}")
    add("")
    add("## Sources")
    add("")
    add("| # | source_id | DOI | title | licence | paragraphs | files |")
    add("|-|-|-|-|-|-|-|")
    for idx, source in enumerate(result.get("sources") or [], 1):
        add(f"| {idx} | `{source['source_id']}` | {source.get('doi') or '-'} | "
            f"{_short(source.get('title'), 70) or '-'} | {_short(source.get('license'), 40) or '-'} | "
            f"{source.get('paragraphs', 0)} | {', '.join(source.get('origin_files') or [])} |")
    add("")
    stats = result.get("graph_stats", {})
    add("## What was built")
    add("")
    add("| Measure | Value |")
    add("|-|-|")
    for key in ("paragraphs", "paragraphs_with_ids", "paragraphs_synthesized_ids",
                "mentions", "mentions_untyped", "nodes", "edges", "cross_paper_edges",
                "edges_grade_A", "edges_grade_B", "edges_grade_C",
                "alignment_groups", "merges", "conflicts", "skipped_cues"):
        if key in stats:
            add(f"| {key} | {stats[key]} |")
    add("")
    coverage = result.get("coverage") or {}
    add("## Entity and relation coverage")
    add("")
    add("| Entity type | nodes | papers | required |")
    add("|-|-|-|-|")
    for type_id, info in (coverage.get("entity_types") or {}).items():
        add(f"| {type_id} | {info['nodes']} | {info['papers']} | "
            f"{'yes' if info.get('required') else 'auxiliary'} |")
    add("")
    add("| Relation | edges | grade A | cross-paper |")
    add("|-|-|-|-|")
    for rel, info in (coverage.get("relation_types") or {}).items():
        add(f"| {rel} | {info['edges']} | {info['grade_a']} | {info['cross_paper']} |")
    add("")

    add("## Cross-paper alignment")
    add("")
    if result.get("merges"):
        add("| merge | decision | type | surfaces | papers | basis |")
        add("|-|-|-|-|-|-|")
        for merge in result["merges"][:30]:
            add(f"| {merge['merge_id']} | {merge['decision']} | {merge['type']} | "
                f"{' = '.join(merge['surfaces'])} | {', '.join(merge['papers'])} | "
                f"{', '.join(merge.get('basis') or [])} |")
    else:
        add("No concept was found in more than one paper under the same alignment key.")
    add("")
    if result.get("conflicts"):
        add("### Records kept apart on purpose")
        add("")
        add("| id | kind | topic | decision | detail |")
        add("|-|-|-|-|-|")
        for conflict in result["conflicts"][:30]:
            add(f"| {conflict['conflict_id']} | {conflict['kind']} | "
                f"{_short(conflict.get('topic') or conflict.get('metric', {}).get('label'), 40)} | "
                f"{conflict.get('decision')} | {_short(conflict.get('detail'), 90)} |")
        add("")

    add("## Nodes")
    add("")
    add("| id | type | label | scope | papers | mentions | aliases |")
    add("|-|-|-|-|-|-|-|")
    for node in sorted(nodes, key=lambda n: (n["type"], n.get("display_id") or ""))[:120]:
        add(f"| {node.get('display_id')} | {node['type']} | {_short(node['label'], 60)} | "
            f"{node['scope']} | {len(node['papers'])} | {node.get('mention_count', 0)} | "
            f"{_short(' / '.join(a['surface'] for a in node.get('aliases', [])), 40)} |")
    add("")
    add("## Edges")
    add("")
    add("| id | relation | subject | object | grade | papers | values | evidence |")
    add("|-|-|-|-|-|-|-|-|")
    for edge in edges[:150]:
        first = (edge.get("evidence") or [{}])[0]
        add(f"| {edge.get('display_id')} | {edge['relation']} | {_short(edge['subject']['label'], 40)} | "
            f"{_short(edge['object']['label'], 40)} | {edge.get('evidence_grade')} | "
            f"{', '.join(edge['papers'])} | "
            f"{_short(' | '.join(v['value'] + ' ' + (v.get('unit') or '') for v in edge.get('values') or []), 24)} | "
            f"`{first.get('source_id', '')}/{first.get('paragraph_id', '')}` |")
    add("")
    add("## Queries that were actually executed")
    add("")
    for entry in result.get("queries") or []:
        add(f"### {entry.get('query_id')} \u00b7 {entry.get('kind')} \u00b7 {entry.get('status')}")
        add("")
        add(f"> {entry.get('query')}")
        add("")
        if entry.get("answer"):
            add(f"**Answer.** {entry['answer']}")
        else:
            add("**Answer.** not answered from this graph.")
        add("")
        if entry.get("subgraph", {}).get("edges"):
            add(f"Subgraph: {len(entry['subgraph']['nodes'])} nodes / "
                f"{len(entry['subgraph']['edges'])} edges.")
            for edge in entry["subgraph"]["edges"][:8]:
                add(f"- {edge['subject']} --{edge['relation']}--> {edge['object']} "
                    f"({edge.get('evidence_grade')})")
            add("")
        if entry.get("evidence"):
            add("Evidence:")
            add("")
            for evidence in entry["evidence"][:5]:
                add(f"- `{evidence['source_id']}/{evidence['paragraph_id']}` "
                    f"[{evidence['grade']}] \u201c{_short(evidence['quote'], 200)}\u201d")
            add("")
        if entry.get("unresolved"):
            add("Not determined:")
            add("")
            for item in entry["unresolved"][:4]:
                add(f"- {item.get('reason')}: {_short(item.get('detail'), 140)}")
            add("")

    if result.get("alignment_groups"):
        add("## Readable graph")
        add("")
        add(export_mermaid("", nodes, edges))
        add("")

    add("## Verification")
    add("")
    verification = result.get("verification") or {}
    add(f"- re-read paragraphs: {verification.get('checked_paragraphs')}")
    add(f"- nodes re-checked: {verification.get('nodes_checked')}")
    add(f"- edges re-checked: {verification.get('edges_checked')}")
    add(f"- relocated spans: {len(verification.get('relocated') or [])}")
    add(f"- quote mismatches: {len(verification.get('quote_mismatch') or [])}")
    add(f"- missing paragraphs: {len(verification.get('paragraph_missing') or [])}")
    add(f"- passed: {verification.get('passed')}")
    add("")
    if result.get("uncertainty"):
        add("## Uncertainty and limits")
        add("")
        for item in result["uncertainty"]:
            add(f"- **{item.get('kind')}**: {item.get('detail')}")
        add("")
    if result.get("rejected"):
        add("## Rejected candidates")
        add("")
        add("| relation | subject | object | reason |")
        add("|-|-|-|-|")
        for item in result["rejected"][:40]:
            add(f"| {item.get('relation')} | {_short(item.get('subject'), 40)} | "
                f"{_short(item.get('object'), 40)} | {_short(item.get('reason'), 60)} |")
        add("")
    add("## Files")
    add("")
    for name in result.get("artifacts") or []:
        add(f"- `{name}`")
    add("")
    return "\n".join(lines)


def export_all(out_dir, result, *, run_log_text=""):
    nodes = result.get("nodes") or []
    edges = result.get("edges") or []
    os.makedirs(out_dir, exist_ok=True)
    artifacts = []

    write_json(os.path.join(out_dir, "graph.json"),
               {"case_id": result.get("case_id"), "nodes": nodes, "edges": edges,
                "merges": result.get("merges"), "conflicts": result.get("conflicts"),
                "alignment_groups": result.get("alignment_groups")})
    artifacts.append("graph.json")
    export_jsonl(os.path.join(out_dir, "graph.jsonl"), nodes, edges)
    artifacts.append("graph.jsonl")
    artifacts.extend(os.path.basename(p) for p in export_csv(out_dir, nodes, edges))
    export_dot(os.path.join(out_dir, "graph.dot"), nodes, edges)
    artifacts.append("graph.dot")
    export_ttl(os.path.join(out_dir, "graph.ttl"), nodes, edges, result.get("sources") or [])
    artifacts.append("graph.ttl")
    write_text(os.path.join(out_dir, "graph.mmd"), export_mermaid("", nodes, edges))
    artifacts.append("graph.mmd")

    write_json(os.path.join(out_dir, "queries.json"), result.get("queries") or [])
    artifacts.append("queries.json")
    write_json(os.path.join(out_dir, "sources.json"),
               {"sources": result.get("sources") or [],
                "declared_contract": result.get("output_contract"),
                "input_files": result.get("input", {}).get("files_read")})
    artifacts.append("sources.json")
    write_json(os.path.join(out_dir, "verification.json"), result.get("verification") or {})
    artifacts.append("verification.json")
    write_text(os.path.join(out_dir, "report.md"), build_report(result, nodes, edges,
                                                                result.get("queries") or []))
    artifacts.append("report.md")
    if run_log_text:
        write_text(os.path.join(out_dir, "run.log"), run_log_text)
        artifacts.append("run.log")

    result["artifacts"] = artifacts
    write_json(os.path.join(out_dir, "result.json"), result)
    artifacts.append("result.json")
    result["artifacts"] = artifacts
    write_json(os.path.join(out_dir, "result.json"), result)
    return result

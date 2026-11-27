"""Query engine.

A query is answered by traversing the graph, and the traversal is recorded: which
anchor nodes matched, which edges were walked, which evidence rows came out. A
query that finds nothing says so and names where a reader should look instead.
Nothing here paraphrases beyond the labels, relations and quotes it actually found.

Two entry points:

* ``answer_questions`` — answers the questions the case declares (case.json or
  task.md), which is what the task asks for;
* ``canonical_queries`` — five structurally different queries built from the graph
  itself, so the deliverable always contains executed queries even when the case
  declares none.
"""

from __future__ import annotations

import re

RELATION_KEYWORDS = {
    "uses": ["use", "uses", "used", "using", "employ", "based on", "使用", "采用"],
    "evaluated_on": ["evaluat", "test", "train", "benchmark", "评估", "测试", "训练"],
    "compares_with": ["compar", "versus", "vs", "比较", "对比"],
    "outperforms": ["outperform", "better", "surpass", "improve", "优于", "超过"],
    "supports": ["support", "show", "evidence", "支持", "证明"],
    "contradicts": ["contradict", "conflict", "inconsistent", "矛盾", "冲突"],
    "reports": ["report", "achiev", "value", "score", "bleu", "accuracy", "报告", "数值", "指标"],
    "extends": ["extend", "built on", "扩展"],
    "cites": ["cite", "cite", "reported by", "引用"],
}

QUESTION_RE = re.compile(
    r"^\s*(?:[-*#>]\s*)?(?:\d+[.)]\s*)?(?P<q>.+?[?？])\s*$")
CJK_STOP = {"的", "了", "是", "在", "和", "与", "有", "吗", "呢", "什么", "哪些", "哪个",
            "如何", "是否", "多少", "为什么", "请", "给", "出", "从", "到", "对", "把",
            "被", "这", "那", "以及", "或", "并", "也", "都", "会", "能", "可以"}
EN_STOP = {"the", "a", "an", "of", "and", "or", "in", "on", "for", "to", "is", "are",
           "was", "were", "what", "which", "who", "how", "many", "much", "does", "do",
           "did", "with", "by", "from", "that", "this", "these", "those", "it", "its",
           "be", "been", "has", "have", "had", "can", "could", "would", "should",
           "paper", "papers", "author", "authors", "any", "all", "between", "both"}


def _norm(text):
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def extract_questions(case, task_text):
    """Questions the case declares, from JSON first, then from task.md."""
    questions = []
    seen = set()

    def push(text, origin):
        text = re.sub(r"\s+", " ", str(text)).strip()
        if len(text) < 8 or len(text) > 500:
            return
        key = _norm(text)
        if key in seen:
            return
        seen.add(key)
        questions.append({"question_id": f"q{len(questions) + 1}", "question": text,
                          "origin": origin})

    def harvest(node, depth=0):
        if depth > 5:
            return
        if isinstance(node, dict):
            for key, val in node.items():
                low = str(key).lower()
                if low in ("questions", "queries", "ask", "qa", "question_list"):
                    for item in (val if isinstance(val, list) else [val]):
                        if isinstance(item, str):
                            push(item, f"case.json:{key}")
                        elif isinstance(item, dict):
                            for field in ("question", "q", "text", "prompt", "query"):
                                if isinstance(item.get(field), str):
                                    push(item[field], f"case.json:{key}")
                                    break
                elif isinstance(val, (list, dict)):
                    harvest(val, depth + 1)
        elif isinstance(node, list):
            for item in node:
                harvest(item, depth + 1)

    if isinstance(case, dict):
        harvest(case)

    if not questions and task_text:
        for line in task_text.splitlines():
            match = QUESTION_RE.match(line)
            if match:
                push(match.group("q"), "task.md")
        if not questions:
            for line in task_text.splitlines():
                stripped = line.strip()
                if stripped.endswith(("。", ".", ":", "：")):
                    continue
                if re.match(r"^(?:请|回答|给出|说明|列出|解释)", stripped) and len(stripped) > 12:
                    push(stripped, "task.md:instruction")
    return questions


# --------------------------------------------------------------------------- #
# anchor matching
# --------------------------------------------------------------------------- #

def _tokens(text):
    out = []
    for chunk in re.findall(r"[A-Za-z][A-Za-z0-9\-]{1,}|[\u4e00-\u9fff]{2,}", text or ""):
        low = chunk.lower()
        if low in EN_STOP or chunk in CJK_STOP:
            continue
        out.append(low)
    return out


def match_nodes(question, nodes, *, limit=4):
    """Longest-label containment matching over labels and aliases."""
    q = _norm(question)
    scored = []
    for node in nodes:
        candidates = [node["label"]] + [a["surface"] for a in node.get("aliases", [])]
        best = 0
        best_hit = None
        for surface in candidates:
            probe = _norm(surface)
            if len(probe) < 2:
                continue
            if probe in q:
                score = len(probe)
                if score > best:
                    best, best_hit = score, surface
        if best:
            scored.append((best, node, best_hit))
    scored.sort(key=lambda item: (-item[0], item[1]["label"]))
    picked, used = [], set()
    for score, node, hit in scored:
        if node["node_id"] in used:
            continue
        used.add(node["node_id"])
        picked.append({"node": node, "matched_surface": hit, "score": score})
        if len(picked) >= limit:
            break
    if picked:
        return picked
    # fall back to token overlap
    tokens = set(_tokens(question))
    for node in nodes:
        words = set(_tokens(node["label"] + " " + " ".join(
            a["surface"] for a in node.get("aliases", []))))
        overlap = tokens & words
        if overlap:
            scored.append((len(overlap), node, node["label"]))
    scored.sort(key=lambda item: -item[0])
    for score, node, hit in scored[:limit]:
        picked.append({"node": node, "matched_surface": hit, "score": score})
    return picked


def _relation_hints(question):
    """Relation cues the question mentions, most specific first.

    More than one hint is normal ("what does X use, and where was it evaluated"),
    so the caller tries each and keeps the first traversal that finds something.
    A hint is never allowed to turn an empty traversal into a confident answer.
    """
    q = _norm(question)
    hits = []
    for rel, words in RELATION_KEYWORDS.items():
        best = 0
        for word in words:
            if word in q and len(word) > best:
                best = len(word)
        if best:
            hits.append((best, rel))
    hits.sort(key=lambda item: -item[0])
    return [rel for _score, rel in hits]


def _relation_hint(question):
    hints = _relation_hints(question)
    return hints[0] if hints else None


AGREEMENT_RE = re.compile(
    r"(?i)\bagree|\bconsistent|\bcontradict|\bconflict|\bdisagree|是否一致|一致|矛盾|冲突|agree")
CONFLICT_WORDS = ("conflict", "contradict", "inconsisten", "矛盾", "冲突", "不一致")
CONCLUSION_WORDS = ("conclusion", "conclusions", "finding", "findings", "结论")


# --------------------------------------------------------------------------- #
# subgraph extraction
# --------------------------------------------------------------------------- #

def _node_brief(node):
    return {"node_id": node["node_id"], "display_id": node.get("display_id"),
            "type": node["type"], "label": node["label"], "scope": node["scope"],
            "papers": node["papers"]}


def _edge_brief(edge):
    return {"edge_id": edge["edge_id"], "display_id": edge.get("display_id"),
            "relation": edge["relation"], "subject": edge["subject"]["label"],
            "object": edge["object"]["label"], "papers": edge["papers"],
            "evidence_grade": edge["evidence_grade"],
            "values": edge.get("values") or []}


def subgraph(anchor_ids, edges, nodes_by_id, *, hops=1, relation=None):
    """BFS around the anchors, up to ``hops``, optionally filtered by relation."""
    node_ids = set(anchor_ids)
    picked = []
    frontier = set(anchor_ids)
    for _ in range(max(1, hops)):
        next_frontier = set()
        for edge in edges:
            sid = edge["subject"]["node_id"]
            oid = edge["object"]["node_id"]
            if relation and edge["relation"] != relation:
                continue
            if sid in frontier or oid in frontier:
                picked.append(edge)
                for endpoint in (sid, oid):
                    if endpoint not in node_ids:
                        node_ids.add(endpoint)
                        next_frontier.add(endpoint)
        frontier = next_frontier
        if not frontier:
            break
    seen, unique = set(), []
    for edge in picked:
        if edge["edge_id"] in seen:
            continue
        seen.add(edge["edge_id"])
        unique.append(edge)
    return {
        "nodes": [_node_brief(nodes_by_id[n]) for n in sorted(node_ids) if n in nodes_by_id],
        "edges": [_edge_brief(e) for e in sorted(unique, key=lambda e: e["edge_id"])],
    }


def _evidence_rows(edges_used, limit=24):
    rows = []
    for edge in edges_used:
        for evidence in edge.get("evidence", []):
            rows.append({
                "edge_id": edge["edge_id"], "relation": edge["relation"],
                "source_id": evidence["source_id"],
                "paragraph_id": evidence["paragraph_id"],
                "section": evidence.get("section"),
                "char_start": evidence["char_start"],
                "char_end": evidence["char_end"],
                "quote": evidence["quote"],
                "grade": evidence["grade"],
                "cue": evidence.get("cue"),
            })
            if len(rows) >= limit:
                return rows
    return rows


def _sentence(text):
    return (text or "").strip().rstrip(".") + "." if text else ""


def _answer_from(name, nodes_by_id, edges_used):
    """Grounded answer text: only labels, relations and values that were found."""
    pieces = []
    for edge in edges_used[:6]:
        subject = edge["subject"]["label"]
        obj = edge["object"]["label"]
        datasets = edge.get("qualifiers", {}).get("dataset") or []
        where = f" on {datasets[0]}" if datasets else ""
        values = edge.get("values") or []
        if edge["relation"] == "reports" and values:
            for value in values[:2]:
                rendered = value["value"] + (f" {value['unit']}" if value.get("unit") else "")
                metric = "" if obj.lower() in rendered.lower() else f" ({obj})"
                pieces.append(
                    f"{subject} reports {rendered}{metric}{where} "
                    f"[{value['source_id']}/{value['paragraph_id']}]")
        else:
            pieces.append(f"{subject} {edge['relation']} {obj}{where} "
                          f"[{edge['papers'][0]}]")
    return " ; ".join(pieces) if pieces else None


# --------------------------------------------------------------------------- #
# question answering
# --------------------------------------------------------------------------- #

def answer_question(question, graph, *, max_evidence=16):
    nodes = graph["nodes"]
    edges = graph["edges"]
    nodes_by_id = {n["node_id"]: n for n in nodes}
    matches = match_nodes(question, nodes)
    hints = _relation_hints(question)
    q_norm = _norm(question)

    result = {
        "query": question,
        "kind": "entity_lookup",
        "anchors": [{"node_id": m["node"]["node_id"], "label": m["node"]["label"],
                     "type": m["node"]["type"], "matched": m["matched_surface"]}
                    for m in matches],
        "relation_hints": hints,
        "subgraph": {"nodes": [], "edges": []},
        "evidence": [],
        "unresolved": [],
    }

    wants_conflict = any(word in q_norm for word in CONFLICT_WORDS) \
        or any(word in (question or "") for word in CONFLICT_WORDS)
    wants_conclusion = any(word in q_norm for word in CONCLUSION_WORDS) \
        or "结论" in (question or "")
    wants_agreement = bool(AGREEMENT_RE.search(question or ""))

    if not matches:
        # a conflict / conclusion question does not need an anchor: the answer is
        # the conflict list plus the contradicting edges, which are global
        if wants_conflict or wants_conclusion:
            contradicting = [e for e in edges if e["relation"] == "contradicts"]
            conclusions = [n for n in nodes if n["type"] == "conclusion"]
            answer = {
                "query": question,
                "kind": "conflict_lookup",
                "status": "answered" if (graph.get("conflicts") or contradicting) else "not_answered",
                "anchors": [{"node_id": n["node_id"], "label": n["label"],
                             "type": n["type"]} for n in conclusions[:4]],
                "relation_hints": hints,
                "subgraph": {
                    "nodes": [_node_brief(nodes_by_id[i]) for i in
                              sorted({e["subject"]["node_id"] for e in contradicting}
                                     | {e["object"]["node_id"] for e in contradicting})
                              if i in nodes_by_id],
                    "edges": [_edge_brief(e) for e in contradicting],
                },
                "evidence": _evidence_rows(contradicting, limit=max_evidence),
                "conflicts": graph.get("conflicts") or [],
                "unresolved": [],
            }
            if answer["status"] == "answered":
                bits = []
                if graph.get("conflicts"):
                    bits.append(f"{len(graph['conflicts'])} conflict record(s): "
                                + ", ".join(sorted({c["kind"] for c in graph["conflicts"]})))
                if contradicting:
                    bits.append("contradicts: "
                                + "; ".join(f"{e['subject']['label']} x {e['object']['label']}"
                                            for e in contradicting[:4]))
                answer["answer"] = " | ".join(bits)
            else:
                answer["answer"] = None
                answer["unresolved"].append({
                    "reason": "no_conflict_record",
                    "detail": "the graph holds no contradiction and no conflicting value",
                    "where_to_look": "graph.json edges[relation=contradicts] and conflicts[]",
                })
            return answer
        result["status"] = "not_answered"
        result["kind"] = "unmatched"
        result["answer"] = None
        result["unresolved"].append({
            "reason": "no_entity_matched",
            "detail": ("no node label or alias occurs in the question; the graph cannot be "
                       "traversed from an unknown anchor"),
            "where_to_look": "inspect graph.json nodes[].label and aliases, then re-ask with a "
                             "surface form that occurs in a paragraph",
        })
        return result

    anchor_ids = [m["node"]["node_id"] for m in matches]
    # try each relation hint, then no filter: a hint must not manufacture emptiness
    sg = {"nodes": [], "edges": []}
    used_relation = None
    for hint in hints + [None]:
        candidate = subgraph(anchor_ids, edges, nodes_by_id,
                             hops=2 if hint else 1, relation=hint)
        if candidate["edges"]:
            sg, used_relation = candidate, hint
            break
        if not sg["edges"]:
            sg = candidate
    result["subgraph"] = sg
    result["relation_used"] = used_relation
    edges_used = [e for e in edges if e["edge_id"] in {b["edge_id"] for b in sg["edges"]}]
    result["evidence"] = _evidence_rows(edges_used, limit=max_evidence)

    if wants_conflict:
        result["kind"] = "conflict_lookup"
    elif wants_conclusion:
        result["kind"] = "conclusion_lookup"
    elif used_relation == "reports" or "value" in q_norm or "数值" in q_norm:
        result["kind"] = "metric_value"
    elif len(anchor_ids) > 1:
        result["kind"] = "cross_entity"

    parts = []
    answer = _answer_from(question, nodes_by_id, edges_used)
    if answer:
        parts.append(answer)

    if wants_conflict or wants_conclusion or wants_agreement:
        related = [c for c in graph.get("conflicts", [])
                   if set(c.get("node_ids", [])) & set(anchor_ids)
                   or any(anchor["label"] in str(c.get("subject", ""))
                          or anchor["label"] in str(c.get("topic", ""))
                          or anchor["label"] in str(c.get("metric", ""))
                          for anchor in result["anchors"])]
        if related:
            result["conflicts"] = related
            parts.append(f"{len(related)} conflict record(s): "
                         + ", ".join(sorted({c["kind"] for c in related})))
        contradicting = [e for e in edges if e["relation"] == "contradicts"
                         and (e["subject"]["node_id"] in anchor_ids
                              or e["object"]["node_id"] in anchor_ids)]
        if contradicting:
            parts.append("explicit contradiction from "
                         + contradicting[0]["subject"]["label"] + " against "
                         + contradicting[0]["object"]["label"])
        if AGREEMENT_RE.search(question or "") and related:
            parts.append("the papers do not agree; the numbers are kept separately, "
                         "neither is preferred")

    if parts:
        result["status"] = "partial" if any(e["grade"] in ("C", "D")
                                           for e in result["evidence"]) else "answered"
        result["answer"] = " | ".join(parts)
    else:
        result["status"] = "not_answered"
        result["answer"] = None
        result["unresolved"].append({
            "reason": "no_edge_from_anchor",
            "detail": "the anchor exists but no evidenced relation was extracted from or to it",
            "where_to_look": "grep the paragraph ids of the anchor node in sources.json",
        })

    unanswered = [e for e in edges_used if e["evidence_grade"] in ("C", "D")]
    for edge in unanswered[:6]:
        result["unresolved"].append({
            "reason": "weak_evidence",
            "edge_id": edge["edge_id"],
            "detail": f"grade {edge['evidence_grade']} evidence",
            "where_to_look": f"{edge['evidence'][0]['source_id']}/"
                             f"{edge['evidence'][0]['paragraph_id']}",
        })
    return result


# --------------------------------------------------------------------------- #
# canonical queries (always executed)
# --------------------------------------------------------------------------- #

def canonical_queries(graph):
    """Five structurally different queries, derived from the graph, always run."""
    nodes = graph["nodes"]
    edges = graph["edges"]
    nodes_by_id = {n["node_id"]: n for n in nodes}
    out = []

    cross = [n for n in nodes if n.get("cross_paper")]
    if cross:
        top = sorted(cross, key=lambda n: (-n.get("mention_count", 0),
                                           -len(n["papers"]), n["label"]))[:1]
        anchor_ids = [n["node_id"] for n in top]
        sg = subgraph(anchor_ids, edges, nodes_by_id, hops=1)
        used = [e for e in edges if e["edge_id"] in {b["edge_id"] for b in sg["edges"]}]
        out.append({
            "query_id": "c1",
            "query": f"Which papers mention {top[0]['label']}, and what does each paper do with it?",
            "kind": "cross_paper_concept",
            "status": "answered" if used else "partial",
            "anchors": [{"node_id": top[0]["node_id"], "label": top[0]["label"],
                         "type": top[0]["type"]}],
            "answer": (f"{top[0]['label']} appears in {len(top[0]['papers'])} papers "
                       f"({', '.join(top[0]['papers'])}); {len(used)} relation(s) leave or enter it"),
            "subgraph": sg,
            "evidence": _evidence_rows(used, limit=12),
            "unresolved": [],
        })

    methods = [n for n in nodes if n["type"] == "method" and n.get("mention_count", 0) >= 2
               and n["scope"] != "instance"]
    if methods:
        top = sorted(methods, key=lambda n: (-n.get("mention_count", 0), n["label"]))[:1]
        anchor_ids = [n["node_id"] for n in top]
        sg = subgraph(anchor_ids, edges, nodes_by_id, hops=1)
        used = [e for e in edges if e["edge_id"] in {b["edge_id"] for b in sg["edges"]}]
        out.append({
            "query_id": "c2",
            "query": f"What uses, evaluation conditions and reported values attach to {top[0]['label']}?",
            "kind": "method_profile",
            "status": "answered" if used else "partial",
            "anchors": [{"node_id": top[0]["node_id"], "label": top[0]["label"],
                         "type": top[0]["type"]}],
            "answer": _answer_from(top[0]["label"], nodes_by_id, used),
            "subgraph": sg,
            "evidence": _evidence_rows(used, limit=12),
            "unresolved": [{"reason": "not_reported_by_other_paper",
                            "detail": "no relation from this method to the other paper's objects",
                            "where_to_look": "graph.json edges[] filtered by subject"}
                           ] if len(top[0]["papers"]) == 1 else [],
        })

    reported = [e for e in edges if e["relation"] == "reports" and e.get("values")]
    if reported:
        by_metric = {}
        for edge in reported:
            by_metric.setdefault(edge["object"]["node_id"], []).append(edge)
        metric_id, group = max(by_metric.items(), key=lambda kv: len(kv[1]))
        anchor_ids = list(dict.fromkeys([metric_id] + [e["subject"]["node_id"] for e in group]))
        values = [v for e in group for v in e["values"]]
        out.append({
            "query_id": "c3",
            "query": f"What values are reported for {group[0]['object']['label']}, and do they agree?",
            "kind": "metric_value",
            "status": "answered",
            "anchors": [_node_brief(nodes_by_id[i]) for i in anchor_ids if i in nodes_by_id],
            "answer": "; ".join(
                f"{v['source_id']} reports {v['value']}{(' ' + v['unit']) if v.get('unit') else ''}"
                for v in values) or None,
            "subgraph": subgraph(anchor_ids, edges, nodes_by_id, hops=1),
            "evidence": _evidence_rows(group, limit=12),
            "unresolved": [] if len({v["value"] for v in values}) <= 1 else [{
                "reason": "values_differ_across_papers",
                "detail": "values are kept per paper; see conflicts[] for the scoped record",
                "where_to_look": "graph.json conflicts[]"}],
        })

    if graph.get("conflicts"):
        out.append({
            "query_id": "c4",
            "query": "Which alignment or value records are in conflict, and which were deliberately not merged?",
            "kind": "conflict_lookup",
            "status": "answered",
            "anchors": [],
            "answer": (f"{len(graph['conflicts'])} record(s): "
                       + ", ".join(sorted({c['kind'] for c in graph['conflicts']}))),
            "subgraph": {"nodes": [], "edges": []},
            "evidence": [],
            "conflicts": graph["conflicts"][:12],
            "unresolved": [],
        })
    else:
        near = [n for n in nodes if len(n.get("aliases") or [])]
        out.append({
            "query_id": "c4",
            "query": "Which alias-like surface forms were seen but not merged, and why?",
            "kind": "alignment_audit",
            "status": "answered" if near else "not_answered",
            "anchors": [_node_brief(n) for n in near[:4]],
            "answer": (f"{len(near)} node(s) carry variants that were folded into one node by "
                       f"the alignment key") if near else
                      "no multi-surface node was created, so no alias merge was attempted",
            "subgraph": {"nodes": [], "edges": []},
            "evidence": [],
            "unresolved": [] if near else [{"reason": "no_alias",
                                            "detail": "no Full Name (ACR) definition was found",
                                            "where_to_look": "sources.json paragraph ids"}],
        })

    weak = [e for e in edges if e["evidence_grade"] in ("B", "C")]
    out.append({
        "query_id": "c5",
        "query": "Which relations rest on weaker evidence and must not be quoted as firm results?",
        "kind": "evidence_audit",
        "status": "answered",
        "anchors": [],
        "answer": (f"{len(weak)} edge(s) below grade A: "
                   + ", ".join(f"{e['display_id']}({e['evidence_grade']})" for e in weak[:6])
                   ) if weak else "every published edge carries a single-sentence grade-A quote",
        "subgraph": {"nodes": [], "edges": [_edge_brief(e) for e in weak[:8]]},
        "evidence": _evidence_rows(weak[:4], limit=8),
        "unresolved": [],
    })
    return out


def run_all(graph, questions):
    results = []
    for question in questions:
        answer = answer_question(question["question"], graph)
        answer["query_id"] = question["question_id"]
        answer["origin"] = question["origin"]
        results.append(answer)
    canonical = canonical_queries(graph)
    for entry in canonical:
        entry["origin"] = "canonical"
        results.append(entry)
    for idx, entry in enumerate(results, 1):
        entry.setdefault("query_id", f"q{idx}")
    return results

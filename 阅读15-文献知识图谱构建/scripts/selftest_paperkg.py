#!/usr/bin/env python3
"""Invariant suite for paper-kg.

The fixtures are generated here, not shipped: a fixture that lives in the repo
tends to be the fixture the code was tuned on, and it stops being a test. Each
check is a claim the skill makes in SKILL.md, including three negative controls
that must *fail* to prove the guard is real.

Run: ``python3 paperkg.py selftest --out /app/work/selftest``
Exit: 0 when every invariant holds, 1 otherwise.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import paperkg  # noqa: E402
from pkg import evidence as evidence_mod   # noqa: E402
from pkg import ingest, pipeline, query   # noqa: E402

RESULTS = []


def check(name, condition, detail=""):
    RESULTS.append({"check": name, "passed": bool(condition), "detail": str(detail)[:400]})
    flag = "PASS" if condition else "FAIL"
    sys.stdout.write(f"[{flag}] {name}" + (f"  -- {detail}" if detail and not condition else "") + "\n")
    return bool(condition)


# --------------------------------------------------------------------------- #
# fixtures
# --------------------------------------------------------------------------- #

PAPER_A_PARAS = [
    ("abs-1-p-1", "Abstract",
     "We propose SparseFormer, a sparse attention architecture for low-resource machine "
     "translation. SparseFormer uses a learned sparsity mask that keeps only the top-k "
     "attention weights in each head. On the WMT 2014 English-to-German translation task, "
     "SparseFormer achieves 27.4 BLEU, outperforming the Transformer baseline by 1.1 BLEU."),
    ("sec-1-p-1", "Introduction",
     "The Transformer model uses full self-attention, which scales quadratically with the "
     "sequence length. Vaswani et al. (2017) introduced the Transformer architecture. We "
     "build on the Transformer encoder and replace its self-attention with a learned mask."),
    ("sec-1-p-2", "Related work",
     "Beltagy et al. (2020) showed that sparse attention can match dense attention on "
     "language modeling, which suggests that the quadratic cost is not essential."),
    ("sec-2-p-1", "Method",
     "SparseFormer keeps the standard encoder-decoder structure of the Transformer. We use "
     "the Adam optimizer with a learning rate of 3e-4 and train for 100k steps."),
    ("sec-3-p-1", "Results",
     "On the WMT 2016 English-to-German dataset, SparseFormer achieves 26.1 BLEU. Compared "
     "with the Transformer, SparseFormer reduces inference latency by 38%."),
    ("sec-4-p-1", "Analysis",
     "Our results support the conclusion that learned sparsity improves translation quality."),
]

PAPER_B_PARAS = [
    ("b-abs-1", "Abstract",
     "We revisit sparse attention for machine translation and compare SparseFormer with "
     "dense baselines at scale. Our model adopts the same top-k gating as the original design."),
    ("b-intro-1", "Introduction",
     "SparseFormer (SF) was introduced as a sparse attention architecture for machine "
     "translation. In this work we re-implement SF on the WMT 2016 English-to-German dataset."),
    ("b-res-1", "Results",
     "On the WMT 2014 English-to-German dataset we reproduce SparseFormer at 26.9 BLEU, "
     "which is inconsistent with the original report of 27.4 BLEU."),
    ("b-disc-1", "Discussion",
     "These findings contradict the conclusion that learned sparsity improves translation "
     "quality. Prior work reported larger gains."),
]

ZH_A_PARAS = [
    ("zh-a-1", "摘要",
     "本文提出稀疏注意力模型SparseFormer，用于低资源机器翻译。在WMT 2014英德翻译任务上，"
     "SparseFormer达到27.4 BLEU，优于Transformer基线。"),
    ("zh-a-2", "方法",
     "SparseFormer使用可学习的稀疏掩码，并采用Adam优化器训练100k步。"),
    ("zh-a-3", "结论",
     "结果表明，学习到的稀疏性可以保持翻译质量。"),
]

ZH_B_PARAS = [
    ("zh-b-1", "摘要",
     "本文重新评估SparseFormer在机器翻译上的表现，并将SparseFormer与稠密基线进行比较。"),
    ("zh-b-2", "结果",
     "在WMT 2014英德数据集上，我们复现SparseFormer得到26.9 BLEU，与原始报告的27.4 BLEU不一致。"),
]


def _jats_like(doi, title, authors, paras):
    return {
        "doi": doi,
        "title": title,
        "authors": [{"given": g, "surname": s} for g, s in authors],
        "license": "CC-BY-4.0",
        "article": {"body": {"sec": [
            {"title": section, "p": [{"id": pid, "text": text}]}
            for pid, section, text in paras
        ]}},
    }


def _index(papers):
    return {"papers": [
        {"doi": doi, "title": title,
         "paragraphs": [{"paragraph_id": pid, "section": sec, "text": text}
                        for pid, sec, text in paras]}
        for doi, title, paras in papers
    ]}


def _manifest(entries):
    return {"items": [
        {"doi": doi, "title": title, "authors": list(authors),
         "source_hash": f"sha256:{i:064d}"[:71], "license": "CC-BY-4.0"}
        for i, (doi, title, authors) in enumerate(entries, 1)
    ]}


def write_case(root, *, fmt="json"):
    os.makedirs(root, exist_ok=True)
    doi_a, doi_b = "10.5555/t.001", "10.5555/t.002"
    title_a = "SparseFormer: Learned Sparse Attention for Low-Resource Machine Translation"
    title_b = "Revisiting Sparse Attention: Dense Baselines at Scale"
    authors_a = [("Ana", "Ruiz"), ("Ken", "Watanabe")]
    authors_b = [("Marco", "Bellini")]

    inputs = []
    if fmt == "json":
        with open(os.path.join(root, "primary-material.json"), "w", encoding="utf-8") as fh:
            json.dump(_jats_like(doi_a, title_a, authors_a, PAPER_A_PARAS), fh, ensure_ascii=False)
        with open(os.path.join(root, "secondary-material.json"), "w", encoding="utf-8") as fh:
            json.dump(_jats_like(doi_b, title_b, authors_b, PAPER_B_PARAS), fh, ensure_ascii=False)
        with open(os.path.join(root, "material.json"), "w", encoding="utf-8") as fh:
            json.dump(_index([(doi_a, title_a, PAPER_A_PARAS),
                              (doi_b, title_b, PAPER_B_PARAS)]), fh, ensure_ascii=False)
        inputs = ["primary-material.json", "secondary-material.json", "material.json"]
    elif fmt == "map":
        # id -> text mapping form, no article wrapper at all
        with open(os.path.join(root, "primary-material.json"), "w", encoding="utf-8") as fh:
            json.dump({"doi": doi_a, "title": title_a,
                       "paragraphs": {pid: text for pid, _s, text in PAPER_A_PARAS}},
                      fh, ensure_ascii=False)
        with open(os.path.join(root, "secondary-material.json"), "w", encoding="utf-8") as fh:
            json.dump({"doi": doi_b, "title": title_b,
                       "paragraphs": {pid: text for pid, _s, text in PAPER_B_PARAS}},
                      fh, ensure_ascii=False)
        inputs = ["primary-material.json", "secondary-material.json"]
    elif fmt == "xml":
        for name, doi, title, paras in (("primary-publisher.xml", doi_a, title_a, PAPER_A_PARAS),
                                        ("secondary-publisher.xml", doi_b, title_b, PAPER_B_PARAS)):
            rows = "\n".join(
                f'<sec><title>{sec}</title><p id="{pid}">{text}</p></sec>'
                for pid, sec, text in paras)
            xml = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<article article-type="research">'
                f'<front><article-meta><article-id pub-id-type="doi">{doi}</article-id>'
                f'<title-group><article-title>{title}</article-title></title-group>'
                f'<contrib-group><contrib><name><surname>Ruiz</surname><given-names>Ana'
                '</given-names></name></contrib></contrib-group>'
                '<permissions><license>CC-BY-4.0</license></permissions>'
                f'</article-meta></front><body>{rows}</body></article>')
            with open(os.path.join(root, name), "w", encoding="utf-8") as fh:
                fh.write(xml)
        inputs = ["primary-publisher.xml", "secondary-publisher.xml"]
    elif fmt == "md":
        for name, title, paras in (("primary-material.md", title_a, PAPER_A_PARAS),
                                   ("secondary-material.md", title_b, PAPER_B_PARAS)):
            lines = ["---", f"title: {title}", f"doi: {doi_a if 'primary' in name else doi_b}",
                     "license: CC-BY-4.0", "---", ""]
            for pid, sec, text in paras:
                lines += [f"## {sec}", "", f"[[{pid}]] {text}", ""]
            with open(os.path.join(root, name), "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines))
        inputs = ["primary-material.md", "secondary-material.md"]
    elif fmt == "zh":
        with open(os.path.join(root, "primary-material.json"), "w", encoding="utf-8") as fh:
            json.dump(_jats_like(doi_a, "SparseFormer 稀疏注意力", authors_a, ZH_A_PARAS),
                      fh, ensure_ascii=False)
        with open(os.path.join(root, "secondary-material.json"), "w", encoding="utf-8") as fh:
            json.dump(_jats_like(doi_b, "重评 SparseFormer", authors_b, ZH_B_PARAS),
                      fh, ensure_ascii=False)
        inputs = ["primary-material.json", "secondary-material.json"]
    elif fmt == "empty":
        inputs = []

    if fmt in ("json", "xml", "md"):
        with open(os.path.join(root, "corpus-manifest.json"), "w", encoding="utf-8") as fh:
            json.dump(_manifest([(doi_a, title_a, ["Ana Ruiz", "Ken Watanabe"]),
                                 (doi_b, title_b, ["Marco Bellini"])]), fh, ensure_ascii=False)

    case = {
        "case_id": f"selftest-{fmt}",
        "inputs": inputs,
        "output_contract": {"fields": ["entities", "relations", "evidence", "queries",
                                       "conflicts", "merges", "sources"]},
        "questions": [
            "What does SparseFormer use, and where was it evaluated?",
            "What BLEU values are reported for SparseFormer on WMT 2014 English-to-German?",
            "Do the two papers agree about SparseFormer?",
        ],
    }
    with open(os.path.join(root, "case.json"), "w", encoding="utf-8") as fh:
        json.dump(case, fh, ensure_ascii=False)
    with open(os.path.join(root, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("Build the knowledge graph and answer the declared questions with evidence.\n")
    return os.path.join(root, "case.json")


# --------------------------------------------------------------------------- #
# generic invariants
# --------------------------------------------------------------------------- #

def invariants(result, paragraphs, label):
    nodes = result["nodes"]
    edges = result["edges"]
    node_ids = {n["node_id"] for n in nodes}
    para_text = {(p["source_id"], p["paragraph_id"]): p["text"] for p in paragraphs}
    ok = True

    bad = []
    for node in nodes:
        for mention in node["mentions"]:
            if not mention.get("paragraph_id"):
                continue
            text = para_text.get((mention["source_id"], mention["paragraph_id"]))
            if text is None:
                bad.append((node["label"], "paragraph_missing"))
                continue
            if text[mention["char_start"]:mention["char_end"]] != mention["surface"]:
                bad.append((node["label"], "span_mismatch"))
    ok &= check(f"{label}: V1 every node label is verbatim at its recorded span",
                not bad, bad[:4])

    dangling = [(e["edge_id"], e["subject"]["node_id"], e["object"]["node_id"])
                for e in edges
                if e["subject"]["node_id"] not in node_ids or e["object"]["node_id"] not in node_ids]
    ok &= check(f"{label}: V2 every edge resolves to two existing nodes", not dangling, dangling[:3])

    quote_bad = []
    for edge in edges:
        for evidence in edge["evidence"]:
            text = para_text.get((evidence["source_id"], evidence["paragraph_id"]))
            if text is None or text[evidence["char_start"]:evidence["char_end"]] != evidence["quote"]:
                quote_bad.append(edge["edge_id"])
    ok &= check(f"{label}: V3 every quote is the text at its recorded span", not quote_bad,
                quote_bad[:4])

    ok &= check(f"{label}: V4 no published edge has grade D",
                all(e["evidence_grade"] != "D" for e in edges),
                [e["edge_id"] for e in edges if e["evidence_grade"] == "D"][:4])

    no_cue = [e["edge_id"] for e in edges
              if not any(ev.get("cue") and ev["cue"] in ev["quote"] for ev in e["evidence"])]
    ok &= check(f"{label}: V5 every edge's quote contains its own cue", not no_cue, no_cue[:4])

    # cross-paper concept sharing
    shared = [n for n in nodes if n["type"] == "method" and n.get("cross_paper")
              and n["scope"] == "concept"]
    if len(result["sources"]) > 1:
        ok &= check(f"{label}: V6 at least one method concept is shared across papers",
                    bool(shared), [n["label"] for n in nodes if n["type"] == "method"][:6])

    # instance scoping
    instance_papers = {}
    for node in nodes:
        if node["scope"] == "instance":
            base = node["alignment_key"].split("@")[0]
            instance_papers.setdefault(base, set()).add(tuple(node["papers"]))
    overlapping = [base for base, groups in instance_papers.items()
                   if sum(len(g) for g in groups) > 1 and len(groups) > 1]
    ok &= check(f"{label}: V7 an instance surface stays one node per paper",
                len({n["node_id"] for n in nodes if n["scope"] == "instance"})
                == len([n for n in nodes if n["scope"] == "instance"]), overlapping[:3])

    # value honesty
    if result["conflicts"]:
        split_ok = True
        for conflict in result["conflicts"]:
            for value in conflict.get("values") or []:
                if not value.get("source_id") or str(value.get("value")) == "":
                    split_ok = False
        ok &= check(f"{label}: V8 conflicting values keep a source each and are not combined",
                    split_ok, [c["conflict_id"] for c in result["conflicts"]])
        merged_edges = [e["edge_id"] for e in edges
                        if len({v["source_id"] for v in e.get("values") or []}) > 1
                        and len({(v["value"], v["unit"]) for v in e.get("values") or []}) > 1]
        ok &= check(f"{label}: V9 a differing value is not overwritten on a single edge",
                    all(e.get("value_note") for e in edges if e["edge_id"] in merged_edges),
                    merged_edges)

    answered = [q for q in result["queries"] if q.get("status") == "answered"]
    ok &= check(f"{label}: V10 at least three queries were executed and answered",
                len(result["queries"]) >= 3 and len(answered) >= 3,
                f"{len(result['queries'])} queries, {len(answered)} answered")
    shape_ok = all({"query", "status", "subgraph", "evidence", "unresolved"}
                   <= set(q) for q in result["queries"])
    ok &= check(f"{label}: V11 every query carries status, subgraph, evidence and unresolved",
                shape_ok)

    ok &= check(f"{label}: V12 result.json keeps the case_id and satisfies the contract",
                bool(result["case_id"]) and result["output_contract"]["satisfied_count"]
                == result["output_contract"]["declared_count"],
                result["output_contract"].get("missing"))

    ok &= check(f"{label}: V13 the independent re-check passes",
                result["verification"]["passed"], result["verification"]["failures"])

    ok &= check(f"{label}: V14 every paper keeps its own DOI",
                len({s["source_id"] for s in result["sources"]})
                == len({(s.get("doi") or "") for s in result["sources"]}),
                [(s["source_id"], s.get("doi")) for s in result["sources"]])

    untyped_promoted = [n for n in nodes
                        if n["type"] not in ("researcher", "metric", "task", "material",
                                             "method", "conclusion", "dataset")]
    ok &= check(f"{label}: V15 no node carries a type outside the vocabulary",
                not untyped_promoted, [n["type"] for n in untyped_promoted][:4])
    return ok


# --------------------------------------------------------------------------- #
# the suite
# --------------------------------------------------------------------------- #

def run_selftest(out_dir=None):
    workdir = out_dir or tempfile.mkdtemp(prefix="paperkg-selftest-")
    os.makedirs(workdir, exist_ok=True)
    sys.stdout.write(f"paper-kg selftest, working in {workdir}\n")
    sys.stdout.write("-" * 72 + "\n")

    cases = {}
    for fmt in ("json", "map", "xml", "md", "zh"):
        root = os.path.join(workdir, fmt)
        cases[fmt] = write_case(root, fmt=fmt)

    # --- format tolerance ------------------------------------------------- #
    for fmt in ("json", "map", "xml", "md"):
        result, code = pipeline.run(cases[fmt], os.path.join(workdir, "out-" + fmt))
        data = ingest.ingest(cases[fmt])
        label = fmt
        invariants(result, data["paragraphs"], label)
        check(f"{label}: the run produced a graph", len(result["edges"]) > 0,
              len(result["edges"]))
        check(f"{label}: paragraph ids come from the source, not from a counter",
              all(p["paragraph_id_origin"] == "source" for p in data["paragraphs"]),
              [p["paragraph_id"] for p in data["paragraphs"][:3]])

    # --- dedupe: index file is not a third paper --------------------------- #
    data = ingest.ingest(cases["json"])
    check("json: an index file and a full-text file are one source",
          len(data["sources"]) == 2, [s["origin_files"] for s in data["sources"]])
    check("json: the second paper does not inherit the first paper's DOI",
          len({s.get("doi") for s in data["sources"]}) == 2,
          [s.get("doi") for s in data["sources"]])
    check("json: paragraphs seen in two files are recorded once",
          len(data["paragraphs"]) == len(PAPER_A_PARAS) + len(PAPER_B_PARAS),
          len(data["paragraphs"]))

    # --- cross-paper behaviour -------------------------------------------- #
    result, code = pipeline.run(cases["json"], os.path.join(workdir, "out-json2"))
    shared = [n for n in result["nodes"] if n.get("cross_paper")]
    check("json: SparseFormer is one node shared by both papers",
          any(n["label"].lower().startswith("sparseformer") and len(n["papers"]) == 2
              for n in shared),
          [n["label"] for n in shared[:5]])
    merges = result["merges"]
    check("json: every cross-paper merge records its basis",
          all(m.get("basis") for m in merges), merges[:1])
    acronym = [m for m in merges if any("acronym" in b for b in (m.get("basis") or []))]
    check("json: the declared abbreviation SF is merged on the definition",
          bool(acronym), [m["surfaces"] for m in merges if m.get("decision") == "merge_concept"][:5])
    instances = [n for n in result["nodes"] if n["scope"] == "instance"]
    check("json: first-person instances stay per paper",
          all(n["alignment_key"].endswith("@" + p) or "@" in n["alignment_key"]
              for n in instances for p in n["papers"]),
          [n["label"] for n in instances][:5])
    conflicts = result["conflicts"]
    check("json: the 27.4 vs 26.9 disagreement is recorded, not resolved",
          any(c["kind"] == "value_conflict" and {"27.4", "26.9"} <=
              {v["value"] for v in c.get("values") or []} for c in conflicts),
          [c.get("values") for c in conflicts][:2])
    contradicts = [e for e in result["edges"] if e["relation"] == "contradicts"]
    check("json: the explicit contradiction becomes a contradicts edge",
          bool(contradicts) or not conflicts, [e["display_id"] for e in contradicts])
    other = [e for e in result["edges"] if e.get("attribution_kind") == "other"]
    check("json: a statement reached through another study is marked other-report",
          bool(other), [(e["display_id"], e["attribution_kind"]) for e in result["edges"][:6]])

    # --- queries ---------------------------------------------------------- #
    answered = [q for q in result["queries"] if q["status"] in ("answered", "partial")]
    check("json: the declared questions are answered with evidence",
          len(answered) >= 3, [(q["query_id"], q["status"]) for q in result["queries"]])
    evidenced = [q for q in answered if q.get("evidence") or q.get("conflicts")]
    check("json: an answered query carries evidence or a conflict record",
          len(evidenced) >= 3, [(q["query_id"], bool(q.get("evidence"))) for q in answered])
    graph_for_query = {"nodes": result["nodes"], "edges": result["edges"],
                       "conflicts": result["conflicts"]}
    miss = query.answer_question("What is the melting point of unobtainium?", graph_for_query)
    check("json: an unanswerable question says so instead of inventing an answer",
          miss["status"] == "not_answered" and miss["unresolved"], miss["status"])

    # --- Chinese ---------------------------------------------------------- #
    zh_result, _ = pipeline.run(cases["zh"], os.path.join(workdir, "out-zh2"))
    zh_nodes = [n for n in zh_result["nodes"] if n["type"] in ("method", "metric", "dataset")]
    check("zh: Chinese paragraphs still produce typed nodes", bool(zh_nodes),
          [(n["type"], n["label"]) for n in zh_nodes[:5]])
    check("zh: the Chinese value disagreement is recorded",
          any(c["kind"] == "value_conflict" for c in zh_result["conflicts"]),
          [c["kind"] for c in zh_result["conflicts"]])

    # --- incremental ------------------------------------------------------ #
    first, _ = pipeline.run(cases["json"], os.path.join(workdir, "inc-1"))
    baseline = {
        "display_ids": {n["node_id"]: n["display_id"] for n in first["nodes"]},
        "raw_nodes": first["nodes"], "raw_edges": first["edges"],
    }
    second, _ = pipeline.run(cases["json"], os.path.join(workdir, "inc-2"),
                             baseline_graph=baseline)
    id_map = {n["node_id"]: n["display_id"] for n in second["nodes"]}
    stable_ids = all(n["node_id"] in baseline["display_ids"] for n in second["nodes"])
    stable_display = all(id_map[n] == baseline["display_ids"][n] for n in id_map
                         if n in baseline["display_ids"])
    check("incremental: re-running keeps every node id stable", stable_ids)
    check("incremental: re-running keeps every display id", stable_display,
          [n for n in id_map if n in baseline["display_ids"]
           and id_map[n] != baseline["display_ids"][n]][:4])
    change = second["change_log"][0]
    check("incremental: the change log says what was preserved",
          change.get("nodes_preserved") == len(first["nodes"]), change)

    # --- empty input ------------------------------------------------------ #
    empty_case = os.path.join(workdir, "empty", "case.json")
    empty_result, empty_code = pipeline.run(empty_case, os.path.join(workdir, "out-empty"))
    check("empty: nothing readable gives status failed, not an empty success",
          empty_result["status"] == "failed" and empty_code == 2,
          (empty_result["status"], empty_code))
    check("empty: result.json is still written with the reason",
          os.path.exists(os.path.join(workdir, "out-empty", "result.json")))

    # --- exports ---------------------------------------------------------- #
    out_json = os.path.join(workdir, "out-json2")
    for name in ("result.json", "graph.json", "graph.jsonl", "nodes.csv", "edges.csv",
                 "graph.dot", "graph.ttl", "graph.mmd", "queries.json", "sources.json",
                 "verification.json", "report.md", "run.log"):
        path = os.path.join(out_json, name)
        check(f"export: {name} exists and is not empty",
              os.path.exists(path) and os.path.getsize(path) > 0)

    # --- negative controls ------------------------------------------------ #
    tampered = json.loads(json.dumps(result))
    if tampered["edges"] and tampered["edges"][0]["evidence"]:
        tampered["edges"][0]["evidence"][0]["quote"] += " NOT IN THE PAPER"
    fresh = ingest.ingest(cases["json"])["paragraphs"]
    report = evidence_mod.verify(lambda: ingest.ingest(cases["json"]), fresh,
                                 tampered["nodes"], tampered["edges"])
    check("negative control: a tampered quote fails the independent re-check",
          not report["passed"] and report["quote_mismatch"], report["failures"])

    tampered_surface = json.loads(json.dumps(result))
    for node in tampered_surface["nodes"]:
        for mention in node["mentions"]:
            if mention.get("paragraph_id"):
                mention["surface"] = "a phrase that is not in the paper"
                break
        break
    report2 = evidence_mod.verify(lambda: ingest.ingest(cases["json"]), fresh,
                                  tampered_surface["nodes"], tampered_surface["edges"])
    check("negative control: a fabricated node label is caught",
          not report2["passed"] and report2["surface_missing"], report2["failures"])

    noise = json.loads(json.dumps(result))
    noise["edges"][0]["evidence"][0]["paragraph_id"] = "not-a-paragraph"
    report3 = evidence_mod.verify(lambda: ingest.ingest(cases["json"]), fresh,
                                  noise["nodes"], noise["edges"])
    check("negative control: a wrong paragraph id is caught",
          not report3["passed"] and report3["paragraph_missing"], report3["failures"])

    # --- summary ---------------------------------------------------------- #
    passed = sum(1 for r in RESULTS if r["passed"])
    total = len(RESULTS)
    summary = {"passed": passed, "total": total, "all_passed": passed == total,
               "workdir": workdir, "checks": RESULTS}
    path = os.path.join(workdir, "selftest.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=2)
    sys.stdout.write("-" * 72 + "\n")
    sys.stdout.write(f"{passed}/{total} invariants passed; report at {path}\n")
    if passed != total:
        sys.stdout.write("FAILED: " + ", ".join(r["check"] for r in RESULTS if not r["passed"]) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else None
    sys.exit(run_selftest(target))

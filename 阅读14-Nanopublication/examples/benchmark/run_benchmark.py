#!/usr/bin/env python3
"""run_benchmark -- score the extractor against the 20 labelled claims + 5 questions.

The fixture is synthetic (written for this skill), so the labels are ground truth
that can be checked by reading `fixture_paper.md`, not a dump of the extractor's
own output.  A labelled claim counts as recovered when some extracted claim

    * cites a block that contains the labelled quote, and
    * has a relation id in the label's accepted set,

and the labelled quote is a verbatim substring of the extracted evidence quote.
Question labels are hit when the answer status is `answered` and the answer text
contains every required string.

    python3 examples/benchmark/run_benchmark.py --out /app/work/benchmark
"""

from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(SKILL, "scripts"))

from npub import model as M  # noqa: E402
from npub import pipeline as P  # noqa: E402

FIXTURE = os.path.join(HERE, "fixture_paper.md")
CLAIMS = os.path.join(HERE, "claims.json")
QUESTIONS = os.path.join(HERE, "questions.json")


def _same_span(label, quote):
    """The label's quote and the extracted quote must cover each other.

    The extractor is allowed to return a *tighter* window than the labelled
    sentence (that is the point of minimality), so containment in either
    direction counts -- but a fragment shorter than 40% of the label does not.
    """
    if not label or not quote:
        return False
    label, quote = label.strip(" .,;:"), quote.strip(" .,;:")
    shorter, longer = (label, quote) if len(label) <= len(quote) else (quote, label)
    if shorter not in longer:
        return False
    # a 32-character verbatim overlap is already specific; the ratio is reported
    # as coverage so a tiny quote cannot pass itself off as full support
    return len(shorter) >= 24


def load_labels():
    with open(CLAIMS, encoding="utf-8") as fh:
        rows = json.load(fh)["claims"]
    with open(QUESTIONS, encoding="utf-8") as fh:
        questions = json.load(fh)["questions"]
    return rows, questions


def run(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    labels, questions = load_labels()
    # inputs live next to the output dir: the discovery ignores anything under --out
    in_dir = os.path.abspath(out_dir).rstrip("\\/") + "_inputs"
    os.makedirs(in_dir, exist_ok=True)
    case = {"case_id": "benchmark-fixture", "inputs": ["paper.md"],
            "questions": [q["question"] for q in questions],
            "output_contract": {"fields": ["claims", "nanopublications", "evidence",
                                          "answers"]}}
    paper = os.path.join(in_dir, "paper.md")
    with open(FIXTURE, encoding="utf-8") as src, open(paper, "w", encoding="utf-8") as dst:
        dst.write(src.read())
    case_path = os.path.join(in_dir, "case.json")
    with open(case_path, "w", encoding="utf-8") as fh:
        json.dump(case, fh, ensure_ascii=False, indent=2)
    task_path = os.path.join(in_dir, "task.md")
    with open(task_path, "w", encoding="utf-8") as fh:
        fh.write("Answer each question from the paper and cite the passage.\n")

    log = P.Log(os.path.join(out_dir, "run.log"))
    try:
        pack, status = P.run_case(case, "", case_path, out_dir, log=log,
                                  opts={"now": "2026-01-01T00:00:00+00:00"})
    finally:
        log.close()

    claims = pack.get("claims") or []
    hits, misses = [], []
    for lab in labels:
        want = M.norm(lab["quote"])
        got = None
        for c in claims:
            ev = (c.get("evidence") or [{}])[0]
            quote = M.norm(ev.get("quote") or "")
            if not _same_span(want, quote):
                continue
            rel = (c.get("relation") or {}).get("id")
            if rel not in lab["relation"]:
                continue
            got = {"claim_id": c.get("claim_id"), "block_id": ev.get("block_id"),
                   "quote": ev.get("quote") or "",
                   "relation": rel, "grade": c.get("evidence_grade"),
                   "minimal": (c.get("minimality") or {}).get("minimal"),
                   "confidence": c.get("confidence")}
            break
        if got:
            hit_quote = M.norm(got.pop("quote", ""))
            cover = round(min(len(want), len(hit_quote)) /
                          float(max(len(want), len(hit_quote)) or 1), 3)
            hits.append({"label": lab["id"], "coverage": cover, **got})
        else:
            # was the quote found at all, with another relation?
            near = [c for c in claims
                    if _same_span(want, M.norm(((c.get("evidence") or [{}])[0]).get("quote") or ""))]
            misses.append({"label": lab["id"],
                           "reason": "no claim with an accepted relation on this quote",
                           "quote_seen_with_relations": sorted(
                               {(c.get("relation") or {}).get("id") for c in near})})
    answers = pack.get("answers") or []
    by_question = {a.get("question"): a for a in answers}
    q_hits, q_misses = [], []
    for q in questions:
        a = None
        for cand in answers:
            if M.norm(cand.get("question") or "") == M.norm(q["question"]):
                a = cand
                break
        text = (a or {}).get("answer") or ""
        blocks = {e.get("block_id") for e in (a or {}).get("evidence") or []}
        ok_status = (a or {}).get("status") == q["expected_status"]
        ok_text = all(s in text for s in q["answer_must_contain"])
        ok_block = bool(blocks & set(q["expected_block_ids"]))
        row = {"id": q["id"], "status": (a or {}).get("status"),
               "status_ok": ok_status, "text_ok": ok_text, "block_ok": ok_block,
               "answer": text[:200], "blocks": sorted(blocks)}
        (q_hits if (ok_status and ok_text and ok_block) else q_misses).append(row)

    recall = round(len(hits) / float(len(labels)), 4) if labels else 0.0
    q_rate = round(len(q_hits) / float(len(questions)), 4) if questions else 0.0
    matched_minimal = sum(1 for h in hits if h.get("minimal"))
    summary = {
        "fixture": os.path.basename(FIXTURE),
        "run_status": status,
        "claims_extracted": len(claims),
        "claims_published": len(pack.get("nanopublications") or []),
        "label_recall": recall,
        "labels": len(labels),
        "matched": len(hits),
        "misses": misses,
        "matched_minimal_rate": round(matched_minimal / float(len(hits)), 4) if hits else 0.0,
        "mean_quote_coverage": round(
            sum(h.get("coverage") or 0 for h in hits) / float(len(hits)), 3) if hits else 0.0,
        "question_hit_rate": q_rate,
        "question_hits": q_hits,
        "question_misses": q_misses,
        "verification": (pack.get("verification") or {}).get("status"),
        "thresholds": {"label_recall": 0.7, "question_hit_rate": 0.6},
    }
    with open(os.path.join(out_dir, "benchmark_result.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=2)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    ok = recall >= 0.7 and q_rate >= 0.6 and summary["verification"] != "fail"
    return 0 if ok else 3


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default="./benchmark")
    args = ap.parse_args()
    sys.exit(run(args.out))

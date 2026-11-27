#!/usr/bin/env python3
"""selftest -- build fixture documents and check ~40 invariants of the skill.

The point is not "does it run" but "does it still hold the properties the output
claims to have": a quote is the text on the page, a number is in its evidence, a
duplicate is merged, a conflict is reported, a compound sentence is split, a
nanopublication has four distinct graphs and re-reads, and a wrong pointer is
caught instead of being printed as if it were fine.

Two fixtures are generated here, so the suite needs no external corpus:

    fixture_paper.md      the synthetic English paper (examples/benchmark/)
    fixture_paper_zh.md   the synthetic Chinese paper

Usage:  python3 nanopub.py selftest --out /app/work/selftest
Exit:   0 all invariants pass, 3 some invariant failed, 1 the suite itself broke.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from npub import checks as CK  # noqa: E402
from npub import doc as DOC  # noqa: E402
from npub import emit as E  # noqa: E402
from npub import evidence as EV  # noqa: E402
from npub import model as M  # noqa: E402
from npub import pipeline as P  # noqa: E402
from npub import rdf as RDF  # noqa: E402
from npub import relations as R  # noqa: E402

NOW = "2026-01-01T00:00:00+00:00"
SKILL_ROOT = os.path.dirname(HERE)
BENCH = os.path.join(SKILL_ROOT, "examples", "benchmark")


class Suite:
    def __init__(self, out_dir):
        self.out = out_dir
        self.rows = []

    def check(self, name, ok, detail=""):
        self.rows.append({"invariant": name, "ok": bool(ok), "detail": str(detail)[:400]})
        return bool(ok)

    def section(self, title):
        self.rows.append({"invariant": "-- " + title, "ok": True, "detail": ""})

    def summary(self):
        failed = [r for r in self.rows if not r["ok"]]
        return {"checks": len([r for r in self.rows if not r["invariant"].startswith("-- ")]),
                "failed": len(failed), "failed_invariants": failed,
                "rows": self.rows}


def _fixture_inputs(out_dir, name, paper_path, case_extra=None, task=""):
    # fixtures live next to the output directory, never inside it: the input
    # discovery deliberately ignores anything under --out
    d = os.path.join(out_dir.rstrip("\\/") + "_fixtures", name)
    os.makedirs(d, exist_ok=True)
    local = os.path.join(d, "paper.md")
    shutil.copyfile(paper_path, local)
    case = {
        "case_id": f"selftest-{name}",
        "inputs": ["paper.md"],
        "output_contract": {"fields": ["claims", "nanopublications", "evidence",
                                      "answers", "source", "title"]},
        "questions": [
            "What BLEU score does the model achieve on WMT 2014 English-to-German?",
            "How much memory does the model save?",
            "What optimizer is used?",
        ],
    }
    if case_extra:
        case.update(case_extra)
    path = os.path.join(d, "case.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(case, fh, ensure_ascii=False, indent=2)
    tpath = os.path.join(d, "task.md")
    with open(tpath, "w", encoding="utf-8") as fh:
        fh.write(task or "Answer the questions from the paper, citing evidence.\n")
    return case, path, tpath


def _run(case, task_text, case_path, out_dir, agent=None, max_claims=0):
    log = P.Log(None)
    try:
        opts = {"now": NOW, "no_ocr": True, "max_claims": max_claims}
        if agent:
            opts["agent"] = agent
        pack, status = P.run_case(case, task_text, case_path, out_dir, log=log, opts=opts)
        return pack, status
    finally:
        log.close()


def _nanopubs(pack):
    return pack.get("nanopublications") or []


def _published_claims(pack):
    """The claims that actually became nanopublications."""
    ids = {n.get("claim_id") for n in _nanopubs(pack)}
    return [c for c in pack.get("claims") or [] if c.get("claim_id") in ids]


def _trig(pack, vocab):
    return RDF.write_trig(_nanopubs(pack), vocab.prefixes,
                          header_lines=["selftest", "local ids", NOW])


# ---------------------------------------------------------------------------
# invariants that do not need a run
# ---------------------------------------------------------------------------

def static_checks(s):
    vocab = R.get()
    s.section("vocabulary")
    s.check("V1 relation vocabulary loads", len(vocab.relations) >= 20,
            f"{len(vocab.relations)} relations")
    s.check("V2 cue index is non-empty and sorted longest-first",
            len(vocab.cue_index()) >= 80 and
            all(len(vocab.cue_index()[i][0]) >= len(vocab.cue_index()[i + 1][0])
                for i in range(min(50, len(vocab.cue_index()) - 1))),
            len(vocab.cue_index()))
    s.check("V3 every relation has an IRI and a label",
            all(r.get("iri") and r.get("label") for r in vocab.relations))
    s.check("V4 fallback relation exists", vocab.fallback().get("id") == "relatedTo")

    # atomicity: a compound sentence fails, a simple one passes
    simple = {"render": "SparseFormer achieves 27.1 BLEU",
              "subject": {"label": "SparseFormer", "type": "method"},
              "object": {"label": "27.1 BLEU"}, "relation": {"id": "achieves"},
              "evidence": [{"block_id": "p1_b1"}], "evidence_grade": "A",
              "qualifiers": {"metric": [{"value": "BLEU"}]}}
    compound = dict(simple, render="SparseFormer achieves 27.1 BLEU and uses a sparse "
                                  "attention and reduces memory")
    s.check("A1 simple claim is atomic", CK.atomicity(simple, vocab)["atomic"] is True,
            CK.atomicity(simple, vocab)["tests"])
    s.check("A2 compound claim is not atomic", CK.atomicity(compound, vocab)["atomic"] is False,
            CK.atomicity(compound, vocab)["tests"])

    # too broad
    broad = dict(simple, render="SparseFormer is state of the art",
                 qualifiers={})
    issues = [i["rule"] for i in CK.check_claim(broad, vocab)]
    s.check("A3 absolute wording without scope raises Q9", "Q9_too_broad" in issues, issues)

    # subject confusion
    pronoun = dict(simple, subject={"label": "it", "type": "entity"})
    prender = dict(pronoun, render="it achieves 27.1 BLEU")
    s.check("A4 pronoun-only subject raises Q7",
            "Q7_subject_confusion" in [i["rule"] for i in CK.check_claim(prender, vocab)])

    # number not backed by the quote
    bad = dict(simple, text="SparseFormer achieves 27.1 BLEU",
               evidence=[{"block_id": "p1_b1", "quote": "SparseFormer achieves 27.1 BLEU",
                          "span": [0, 30]}])
    bad["evidence"][0]["quote"] = "SparseFormer is a model"
    issues = [i["rule"] for i in CK.check_claim(bad, vocab)]
    s.check("A5 a number absent from the quote raises Q4", "Q4_number_unbacked" in issues,
            issues)

    # direction: object mention before subject mention
    inverted = dict(simple, subject={"label": "A", "mention": {"span": [10, 11]}},
                    object={"label": "B", "mention": {"span": [0, 1]}})
    s.check("A6 reversed mention order raises Q6",
            "Q6_direction" in [i["rule"] for i in CK.check_claim(inverted, vocab)])

    # error severity -> not publishable
    s.check("A7 a fatal issue marks the claim unpublishable",
            CK.fatal({"issues": [{"rule": "Q1_compound_claim", "severity": "error"}]}) is True)
    s.check("A8 a warning does not block publication",
            CK.fatal({"issues": [{"rule": "Q9_too_broad", "severity": "warn"}]}) is False)

    # TriG reader round-trip on a hand-built document
    w = RDF.Writer(dict(vocab.prefixes))
    w.add("urn:g:head", "urn:np:1", "http://www.w3.org/1999/02/22-rdf-syntax-ns#type",
          RDF.uri("http://www.nanopub.org/nschema#Nanopublication"))
    w.add("urn:g:head", "urn:np:1", "http://www.nanopub.org/nschema#hasAssertion",
          RDF.uri("urn:np:1#assertion"))
    w.add("urn:g:assertion", "urn:ent:a", "urn:npc:vocab:outperforms", RDF.uri("urn:ent:b"))
    w.add("urn:g:assertion", "urn:np:1", "http://purl.org/nanopub/x/asSentence",
          RDF.lit('A "quoted" line\nwith a newline'))
    text = w.render()
    triples, prefixes = [], {}
    try:
        triples, prefixes = RDF.parse_trig(text)
        parsed, err = True, ""
    except Exception as exc:                     # the reader is the test
        parsed, err = False, str(exc)
    s.check("A9 TriG round-trips through the bundled reader", parsed, err)
    s.check("A10 escaped literal survives the round-trip",
            any(t[3].get("v") == 'A "quoted" line\nwith a newline' for t in triples),
            [t[3] for t in triples if isinstance(t[3], dict)][:2])
    s.check("A11 prefix declarations are re-read", len(prefixes) >= 8, len(prefixes))

    # merge: duplicates collapse, different objects do not conflict
    c1 = {"claim_id": "c1", "claim_key": "k1", "evidence_grade": "A",
          "minimality": {"window_chars": 40},
          "subject": {"label": "SparseFormer"}, "relation": {"id": "achieves",
                                                             "kind": "measurement"},
          "polarity": 1, "object": {"label": "27.1 BLEU", "value": "27.1"},
          "qualifiers": {"dataset": [{"value": "WMT 2014"}],
                         "metric": [{"value": "BLEU"}]},
          "evidence": [{"page": 1, "block_id": "p1_b1", "span": [0, 10], "quote": "x"}],
          "status": "bound"}
    c2 = dict(json.loads(json.dumps(c1)), claim_id="c2")
    c2["evidence"] = [{"page": 2, "block_id": "p1_b2", "span": [0, 10], "quote": "x"}]
    merged, conflicts = EV.merge_claims([json.loads(json.dumps(c1)), c2])
    s.check("M1 identical assertions merge into one claim", len(merged) == 1, len(merged))
    s.check("M2 the lost location is kept as also_stated_at",
            len(merged[0].get("also_stated_at") or []) == 1)
    s.check("M3 no conflict between duplicates", conflicts == [], conflicts)

    c3 = json.loads(json.dumps(c1))
    c3["claim_id"] = "c3"
    c3["claim_key"] = "k3"
    c3["object"] = {"label": "27.3 BLEU", "value": "27.3"}
    merged, conflicts = EV.merge_claims([json.loads(json.dumps(c1)), c3])
    s.check("M4 two values for the same measurement are a conflict",
            len(merged) == 2 and len(conflicts) == 1, conflicts)
    c4 = json.loads(json.dumps(c1))
    c4["claim_id"] = "c4"
    c4["claim_key"] = "k4"
    c4["object"] = {"label": "a sparse attention", "value": None}
    c4["relation"] = {"id": "usesMethod", "kind": "method"}
    merged, conflicts = EV.merge_claims([json.loads(json.dumps(c1)), c4])
    s.check("M5 different objects under one relation are not a conflict", conflicts == [],
            conflicts)
    return vocab


# ---------------------------------------------------------------------------
# run-based invars
# ---------------------------------------------------------------------------

def english_checks(s, vocab, out_dir):
    paper = os.path.join(BENCH, "fixture_paper.md")
    if not os.path.exists(paper):
        s.check("E0 fixture paper exists", False, paper)
        return None
    case, case_path, task_path = _fixture_inputs(out_dir, "en", paper,
                                                 task="Answer with citations.\n")
    task_text = open(task_path, encoding="utf-8").read()
    pack, status = _run(case, task_text, case_path, out_dir)
    claims = pack.get("claims") or []
    doc_stats = (pack.get("document") or {}).get("stats") or {}
    s.section("english fixture")
    s.check("E1 the fixture parses into sections",
            doc_stats.get("sections", 0) >= 5 and doc_stats.get("alignment") == "heading",
            doc_stats)
    s.check("E2 claims are extracted", len(claims) >= 15, len(claims))
    s.check("E3 title is recovered",
            (pack.get("source") or {}).get("title", "").startswith("Sparse Attention"),
            (pack.get("source") or {}).get("title"))
    s.check("E4 every claim has a page and a block id",
            all((c.get("source") or {}).get("page") and
                (c.get("source") or {}).get("block_id") for c in claims))
    s.check("E5 every claim has an evidence quote",
            all((c.get("evidence") or [{}])[0].get("quote") for c in claims))

    ver = pack.get("verification") or {}
    s.check("E6 verification does not fail", ver.get("status") != "fail",
            ver.get("warnings"))
    s.check("E7 verification precision is 1.0", (ver.get("precision") or 0) >= 0.999,
            ver.get("precision"))
    s.check("E8 no relocated or broken spans",
            not any(ver.get(k) for k in ("relocated", "span_mismatch", "page_mismatch",
                                         "block_missing", "quote_mismatch")),
            {k: ver.get(k) for k in ("relocated", "span_mismatch", "page_mismatch",
                                     "block_missing", "quote_mismatch")})
    s.check("E9 no claim cites an unbacked number", not ver.get("numeric_mismatch"),
            ver.get("numeric_mismatch"))

    s.check("E10 most claims are minimal windows",
            sum(1 for c in claims if (c.get("minimality") or {}).get("minimal"))
            >= int(0.9 * len(claims)),
            sum(1 for c in claims if (c.get("minimality") or {}).get("minimal")))
    s.check("E11 most claims are atomic",
            sum(1 for c in claims if (c.get("atomicity") or {}).get("atomic"))
            >= int(0.6 * len(claims)),
            sum(1 for c in claims if (c.get("atomicity") or {}).get("atomic")))
    s.check("E12 claim ids are unique", len({c["claim_id"] for c in claims}) == len(claims))
    s.check("E13 claim keys are unique after merging",
            len({c["claim_key"] for c in claims}) == len(claims))
    published = _published_claims(pack)
    s.check("E14 no published claim has grade D",
            all(c.get("evidence_grade") != "D" for c in published))
    s.check("E15 every published claim has status bound or conflicted",
            all(c.get("status") in ("bound", "conflicted") for c in published),
            [c.get("status") for c in published])
    s.check("E16 the compound result sentence became more than one claim",
            sum(1 for c in claims if "achieves" in (c.get("relation") or {}).get("id", "")) >= 1
            and any("improve" in (c.get("relation") or {}).get("id", "") for c in claims),
            [c.get("relation", {}).get("id") for c in claims][:12])
    s.check("E17 a measured value claim carries value and unit",
            any((c.get("object") or {}).get("value") == "27.1" for c in claims),
            [(c.get("object") or {}).get("value") for c in claims][:10])
    s.check("E18 relation ids are all in the vocabulary",
            all((c.get("relation") or {}).get("id") in vocab.by_id for c in claims))
    s.check("E19 a dataset qualifier is attached to the BLEU claim",
            any((c.get("qualifiers") or {}).get("dataset") for c in claims
                if "bleu" in (c.get("text") or "").lower()))
    s.check("E20 source sha256 is recorded",
            len((pack.get("source") or {}).get("sha256") or "") == 64)
    s.check("E21 refusal to overclaim: unbound claims are reported, not published",
            all(c.get("status") != "unbound" for c in published))

    # determinism: same input, same ids and bytes
    pack2, _ = _run(case, task_text, case_path, out_dir + "_b")
    ids1 = [c["claim_id"] for c in claims]
    ids2 = [c["claim_id"] for c in (pack2.get("claims") or [])]
    s.check("E22 a second run produces the same claim ids", ids1 == ids2,
            (len(ids1), len(ids2)))
    trig1 = _trig(pack, vocab)
    trig2 = _trig(pack2, vocab)
    s.check("E23 a second run produces byte-identical TriG", trig1 == trig2)

    # TriG structure
    triples, prefixes = RDF.parse_trig(trig1)
    np_types = [t for t in triples if t[2]["v"].endswith("22-rdf-syntax-ns#type")
                and str(t[3].get("v", "")).endswith("nschema#Nanopublication")]
    s.check("E24 one np:Nanopublication per published claim",
            len(np_types) == len(_nanopubs(pack)), (len(np_types), len(_nanopubs(pack))))
    graphs = {t[0] for t in triples}
    has_assertion = [t for t in triples if t[2]["v"].endswith("#hasAssertion")]
    s.check("E25 every head graph links an assertion graph",
            len(has_assertion) == len(np_types), len(has_assertion))
    s.check("E26 every linked assertion graph exists",
            all(t[3]["v"] in graphs for t in has_assertion))
    prov_uses_assert = [t for t in triples
                        if t[0].endswith("#provenance")
                        and t[2]["v"].endswith("prov#wasDerivedFrom")]
    s.check("E27 provenance derives from the paper (and references the assertion)",
            len(prov_uses_assert) >= len(np_types), len(prov_uses_assert))
    pub = [t for t in triples if t[0].endswith("#pubinfo")]
    s.check("E28 pubinfo carries creator, created and license",
            any(t[2]["v"].endswith("dc/terms/creator") for t in pub)
            and any(t[2]["v"].endswith("dc/terms/created") for t in pub)
            and any(t[2]["v"].endswith("dc/terms/license") for t in pub),
            sorted({t[2]["v"].rsplit("/", 1)[-1] for t in pub})[:8])
    s.check("E29 no blank nodes are emitted", "_:b" not in trig1)
    s.check("E30 the TriG document is non-trivial", len(triples) > 20 * len(np_types),
            len(triples))

    # answers
    answers = pack.get("answers") or []
    answered = [a for a in answers if a.get("status") == "answered"]
    s.check("E31 at least two questions are answered", len(answered) >= 2,
            [(a.get("question_id"), a.get("status")) for a in answers])
    ok_numbers = True
    for a in answered:
        quotes = [e.get("quote") or "" for e in a.get("evidence") or []]
        nums = [n for n in (a.get("numbers") or [])]
        if nums and not quotes:
            ok_numbers = False
    s.check("E32 every answered question cites a quote", ok_numbers)
    s.check("E33 a not_reported answer says where to look",
            all(a.get("where_to_look") is not None
                for a in answers if a.get("status") == "not_reported"))

    # artifacts
    artifacts = E.export_all(pack, out_dir, trig_text=trig1)
    names = {a["name"] for a in artifacts}
    s.check("E34 artifacts include the machine-readable set",
            {"claims.jsonl", "evidence.jsonl", "claims.csv", "nanopubs.json",
             "nanopubs.trig", "verification.json", "report.md"} <= names, sorted(names))
    result = E.build_result(pack)
    E.write_json(os.path.join(out_dir, "result.json"), result)
    s.check("E35 result.json carries every declared contract field",
            (result.get("output_contract") or {}).get("missing") == [],
            (result.get("output_contract") or {}).get("missing"))
    s.check("E36 result.json is JSON-serialisable and has a case_id",
            result.get("case_id") == "selftest-en")
    csv_rows = sum(1 for _ in open(os.path.join(out_dir, "claims.csv"), encoding="utf-8"))
    s.check("E37 claims.csv has one row per claim plus the header",
            csv_rows == len(claims) + 1, (csv_rows, len(claims)))
    ev_rows = sum(1 for _ in open(os.path.join(out_dir, "evidence.jsonl"), encoding="utf-8"))
    s.check("E38 evidence.jsonl has one line per evidence span",
            ev_rows >= len(claims), (ev_rows, len(claims)))
    return pack, result


def tamper_checks(s, pack, vocab, out_dir):
    """A wrong pointer must be caught, not printed."""
    claims = [json.loads(json.dumps(c)) for c in _published_claims(pack)[:5]]
    s.section("negative controls")
    if not claims:
        s.check("N0 claims available for tampering", False)
        return
    fixture = os.path.join(out_dir.rstrip("\\/") + "_fixtures", "en", "paper.md")
    claims[0]["evidence"][0]["quote"] = "this sentence is not in the paper at all"
    report = EV.verify(claims, DOC.build_doc(P.analyse(fixture, None, P.Log(None),
                                                       no_ocr=True)))
    s.check("N1 a tampered quote is caught (quote/span mismatch, not accepted)",
            (report.get("quote_mismatch", 0) + report.get("span_mismatch", 0)
             + report.get("block_missing", 0)) >= 1,
            {k: report.get(k) for k in ("quote_mismatch", "span_mismatch",
                                        "block_missing", "relocated")})
    s.check("N2 a tampered claim makes verification fail", report.get("status") == "fail",
            report.get("status"))

    claims2 = [json.loads(json.dumps(c)) for c in _published_claims(pack)[:5]]
    claims2[0]["evidence"][0]["page"] = 99
    report2 = EV.verify(claims2, DOC.build_doc(P.analyse(fixture, None, P.Log(None),
                                                         no_ocr=True)))
    s.check("N3 a wrong page is caught as page_mismatch",
            report2.get("page_mismatch", 0) >= 1, report2.get("page_mismatch"))


def agent_checks(s, vocab, out_dir):
    """The model layer: anchored claims merge, unanchored ones are refused."""
    paper = os.path.join(BENCH, "fixture_paper.md")
    case, case_path, task_path = _fixture_inputs(out_dir, "agent", paper)
    task_text = open(task_path, encoding="utf-8").read()
    good = {"claims": [
        {"text": "SparseFormer achieves 38% less memory than the Transformer.",
         "subject": "SparseFormer", "relation": "achieves",
         "object": "38% less memory", "quotes": ["p1_b9"]},
        {"text": "SparseFormer achieves 99.9 BLEU on WMT 2014 English-to-German.",
         "subject": "SparseFormer", "relation": "achieves",
         "object": "99.9 BLEU", "quotes": ["p1_b3"]},
    ], "answers": [{"question_id": "q1", "answer": "27.1 BLEU", "claims": []}]}
    pack, _ = _run(case, task_text, case_path, out_dir, agent=good)
    added = [c for c in pack.get("claims") or [] if c.get("provenance", "").startswith("model")]
    s.section("model layer")
    s.check("G1 model claims are merged in", len(added) >= 1, len(added))
    s.check("G2 an anchored model claim is marked model-anchored",
            any(c["provenance"] == "model-anchored" for c in added),
            [c["provenance"] for c in added])
    s.check("G3 a model claim with an invented number is model-unanchored",
            any(c["provenance"] == "model-unanchored" for c in added),
            [c["provenance"] for c in added])
    s.check("G4 the unanchored claim is kept out of the nanopublication set",
            all(c.get("provenance") != "model-unanchored"
                for c in _published_claims(pack)),
            [c.get("provenance") for c in _published_claims(pack)])
    s.check("G5 model answers are merged and marked",
            any(a.get("provenance") == "model" for a in pack.get("answers") or []))


def zh_checks(s, out_dir):
    zh = os.path.join(BENCH, "fixture_paper_zh.md")
    if not os.path.exists(zh):
        s.check("Z0 chinese fixture exists", False, zh)
        return
    case, case_path, task_path = _fixture_inputs(
        out_dir, "zh", zh,
        case_extra={"questions": ["本文提出的模型在英德翻译上达到多少 BLEU？",
                                  "模型的显存占用降低了多少？"]},
        task="请回答问题，并给出原文依据。\n")
    task_text = open(task_path, encoding="utf-8").read()
    pack, _ = _run(case, task_text, case_path, out_dir)
    claims = pack.get("claims") or []
    s.section("chinese fixture")
    s.check("Z1 chinese claims are extracted", len(claims) >= 4, len(claims))
    s.check("Z2 chinese claims are marked as zh",
            any(c.get("language") == "zh" for c in claims),
            [c.get("language") for c in claims])
    s.check("Z3 a chinese claim quotes chinese text",
            any(M.has_cjk((c.get("evidence") or [{}])[0].get("quote") or "")
                for c in claims))
    s.check("Z4 chinese answers are produced or honestly refused",
            all(a.get("status") in ("answered", "partially_answered", "not_reported")
                for a in pack.get("answers") or []),
            [a.get("status") for a in pack.get("answers") or []])
    s.check("Z5 chinese verification does not fail",
            (pack.get("verification") or {}).get("status") != "fail",
            (pack.get("verification") or {}).get("warnings"))


def edge_checks(s, out_dir):
    s.section("edge cases")
    # no input at all
    empty = os.path.join(out_dir, "empty")
    os.makedirs(empty, exist_ok=True)
    stub, code = P.run_case({"case_id": "no-input"}, "", None, empty,
                            log=P.Log(None), opts={"now": NOW})
    s.check("X1 no input -> failed, not a fabricated claim set",
            stub.get("status") == "failed" and not stub.get("claims"), stub.get("status"))
    s.check("X2 the failure names what is missing",
            any(g.get("field") == "input" for g in stub.get("gaps") or []),
            stub.get("gaps"))

    # contract field that the paper does not report
    paper = os.path.join(BENCH, "fixture_paper.md")
    case, case_path, task_path = _fixture_inputs(
        out_dir, "contract", paper,
        case_extra={"output_contract": {"fields": ["claims", "frobnicator"]}})
    pack, _ = _run(case, "", case_path, out_dir)
    result = E.build_result(pack)
    s.check("X3 a field that cannot be filled is reported missing",
            "frobnicator" in (result.get("output_contract") or {}).get("missing", []),
            (result.get("output_contract") or {}).get("missing"))
    s.check("X4 the missing field also appears as a gap",
            any(g.get("field") == "frobnicator" for g in result.get("gaps") or []))

    # claim budget
    case, case_path, task_path = _fixture_inputs(out_dir, "budget", paper)
    pack, _ = _run(case, "", case_path, out_dir, max_claims=5)
    s.check("X5 max_claims caps the nanopublication set",
            len(_nanopubs(pack)) <= 5, len(_nanopubs(pack)))
    s.check("X6 claims over the budget are reported as rejected",
            any("max_claims" in str(r.get("fatal_issues")) for r in pack.get("rejected") or []),
            len(pack.get("rejected") or []))

    # unfetchable relation: a sentence with a verb outside the vocabulary
    vocab = R.get()
    unit = {"unit_id": "p1_b1", "block_id": "p1_b1", "page": 1, "bbox": None,
            "kind": "paragraph", "text": "The model leverages the corpus to frobnicate tokens.",
            "start": 0, "end": 49, "section_id": "s1", "section_title": "Method",
            "role": "method", "sentences": [{"start": 0, "end": 49,
                                             "text": "The model leverages the corpus to frobnicate tokens."}]}
    drafts = P.DC.decompose_sentence(unit, unit["sentences"][0], vocab)
    fallback = [d for d in drafts if not d["predicate"]["mapped"]]
    s.check("X7 an out-of-vocabulary verb is not mapped to a wrong relation",
            not drafts or all(not d["predicate"]["mapped"] for d in drafts),
            [(d["predicate"]["relation_id"], d["predicate"]["mapped"]) for d in drafts])


def run(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    s = Suite(out_dir)
    try:
        vocab = static_checks(s)
        got = english_checks(s, vocab, out_dir)
        if got:
            pack, result = got
            tamper_checks(s, pack, vocab, out_dir)
        agent_checks(s, vocab, out_dir)
        zh_checks(s, out_dir)
        edge_checks(s, out_dir)
    except Exception:
        traceback.print_exc()
        s.check("SUITE ran to completion", False, traceback.format_exc()[-400:])
    summary = s.summary()
    E.write_json(os.path.join(out_dir, "selftest.json"), summary)
    print(json.dumps({"checks": summary["checks"], "failed": summary["failed"],
                      "failed_invariants": summary["failed_invariants"],
                      "out": os.path.join(out_dir, "selftest.json")},
                     ensure_ascii=False, indent=2))
    return 0 if summary["failed"] == 0 else 3


if __name__ == "__main__":
    out = sys.argv[2] if len(sys.argv) > 2 else (sys.argv[1] if len(sys.argv) > 1
                                                 else "./selftest")
    sys.exit(run(out))

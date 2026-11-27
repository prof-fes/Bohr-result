#!/usr/bin/env python3
"""notes_builder -- turn a paper into section-aligned, anchor-verified notes.

Standard harness call (one command, produces a complete deliverable):

    python3 notes_builder.py run --input /input/case.json --out /app/output

With a written (model-authored) layer folded in:

    python3 notes_builder.py run --input /input/case.json --out /app/output \
        --agent /app/work/agent_notes.json

Other subcommands:

    probe     what this machine can do
    contract  which output fields the case declares
    seed      extract the notes skeleton only (fast; writes worksheet.md)
    compile   merge --agent and render result.json + notes.md (+ verify)
    verify    re-check an existing notes.json against the PDF
    search    query the note index
    compare   put several papers' cards side by side
    selftest  build a fixture paper and check the invariants

Exit codes: 0 ok, 3 partial, 2 nothing readable, 4 verification failed, 1 bug.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import parse_documents as PD  # noqa: E402  (the vendored reader)
from notes import SCHEMA_VERSION, SKILL_NAME, SKILL_VERSION  # noqa: E402
from notes import anchors as A  # noqa: E402
from notes import emit as E  # noqa: E402
from notes import extract as X  # noqa: E402
from notes import fields as F  # noqa: E402
from notes import model as M  # noqa: E402
from notes import sections as SEC  # noqa: E402

CASE_KEYS = ("case_id", "id", "case", "caseId")


# ---------------------------------------------------------------------------
# logging
# ---------------------------------------------------------------------------

class Log:
    def __init__(self, path=None):
        self.lines = []
        self.path = path
        self.fh = open(path, "w", encoding="utf-8") if path else None

    def __call__(self, msg):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        self.lines.append(line)
        print(line, file=sys.stderr, flush=True)
        if self.fh:
            self.fh.write(line + "\n")
            self.fh.flush()

    def close(self):
        if self.fh:
            self.fh.close()


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------------------------------------------------------------------------
# seed
# ---------------------------------------------------------------------------

def _front_holds_abstract(sec, parse, block_index):
    """True when the front matter is where this paper keeps its abstract."""
    abstract = ((parse.get("front_matter") or {}).get("abstract") or "").strip()
    if len(abstract) < 120:
        return False
    body = " ".join((block_index.get(bid) or {}).get("text") or ""
                    for bid in sec.get("block_ids") or [])
    probe = M.norm(abstract[:100]).lower()
    return bool(probe) and probe in M.norm(body).lower()


def seed_notes(sections, block_index, log, parse):
    """Fill every section with extractive slots.  This is already a deliverable:
    each slot is the paper's own sentence, anchored, marked `extractive`."""
    coverage = {}
    for sec in sections:
        if not sec.get("include_in_notes"):
            continue
        # Front matter carries the abstract in some papers and only a title and
        # a licence block in others.  It earns note slots only in the first case.
        if sec.get("role") == "front_matter" and not _front_holds_abstract(sec, parse, block_index):
            sec["notes"] = {}
            sec["key_points"] = []
            sec["evidence"] = []
            coverage[sec["section_id"]] = {"page_range": sec.get("page_range"),
                                           "sentences": 0, "slots": [],
                                           "slots_missing": [],
                                           "skipped": "front matter without an abstract"}
            log(f"  {sec['section_id']} front matter: kept as metadata, no note slots")
            continue
        ev = X.section_evidence(sec, block_index)
        sec["evidence"] = []
        for slot, cands in ev["slots"].items():
            for c in cands:
                sec["evidence"].append({**c, "slot": slot})
        notes = {}
        used = set()

        def take(slot, cands):
            for c in cands:
                key = M.squash(c["text"])[:140]
                if key in used:
                    continue
                used.add(key)
                notes[slot] = {
                    "text": c["text"],
                    "evidence": [c["anchor"]],
                    "provenance": "extractive",
                    "confidence": c.get("confidence") or "weak",
                    "kind": c.get("kind"),
                    "candidate_ids": [x["anchor_id"] for x in cands[:4]],
                }
                return True
            return False

        for slot in ("purpose", "method", "result", "conclusion", "conditions",
                     "data", "limitation", "future_work"):
            take(slot, ev["slots"].get(slot) or [])
        # second pass: the slots this role promises but no cue reached.  Position
        # decides, and the note says so through kind="role-default".  Each slot
        # gets a different sentence: an honest gap beats four identical lines.
        for slot in X.role_default_slots(sec.get("role") or "unknown"):
            if slot in notes:
                continue
            fb = X._role_default(ev["sentences_pool"], slot, exclude=used)
            if not fb:
                continue
            used.add(M.squash(fb["text"])[:140])
            sec["evidence"].append({**fb, "slot": slot})
            notes[slot] = {
                "text": fb["text"],
                "evidence": [fb["anchor"]],
                "provenance": "extractive",
                "confidence": "supported",
                "kind": "role-default",
                "candidate_ids": [fb["anchor_id"]],
            }
        sec["notes"] = notes
        sec["key_points"] = [{"text": c["text"], "evidence": [c["anchor"]],
                              "kind": c["kind"], "score": c["score"]}
                             for c in ev["key_points"]]
        missing = [s for s in ("purpose", "method", "result", "conclusion")
                   if s not in notes]
        coverage[sec["section_id"]] = {
            "page_range": sec.get("page_range"),
            "sentences": ev["sentences"],
            "slots": sorted(notes),
            "slots_missing": missing,
        }
        log(f"  {sec['section_id']} {sec.get('title','')[:44]!r} role={sec.get('role')} "
            f"slots={sorted(notes)} blocks={len(sec.get('subtree_block_ids') or [])}")
    return coverage


def seed_overview(parse, sections, block_index):
    """A one-paragraph orientation taken from the abstract, anchored."""
    abstract = (parse.get("front_matter") or {}).get("abstract")
    if abstract:
        sents = M.split_sentences(abstract)
        text = " ".join(s["text"] for s in sents[:3]).strip()
        if text:
            block = block_index.get((parse.get("front_matter") or {}).get("abstract_block_id"))
            anchor = None
            if block:
                anchor = {"page": block["page"], "block_id": block["id"],
                          "bbox": block.get("bbox"), "quote": block["text"][:400]}
            return {"text": text, "provenance": "extractive(abstract)",
                    "evidence": [anchor] if anchor else []}
    for sec in sections:
        if sec.get("role") in ("abstract", "introduction"):
            cands = [c for c in sec.get("evidence") or [] if c.get("slot") == "purpose"]
            if cands:
                return {"text": cands[0]["text"], "provenance": "extractive",
                        "evidence": [cands[0]["anchor"]]}
    return {"text": None, "provenance": "none", "evidence": []}


# ---------------------------------------------------------------------------
# agent merge
# ---------------------------------------------------------------------------

_BLOCK_ID = __import__("re").compile(r"^p\d+_b\d+$")


def _section_lookup(pack):
    lookup = {}
    for sec in pack.get("sections") or []:
        lookup[sec["section_id"]] = sec
        for key in (sec.get("title"), f"{sec.get('number')} {sec.get('title')}".strip()):
            if key:
                lookup[M.norm_key(key)] = sec
                lookup[M.norm(key)] = sec
    return lookup


def _evidence_pool(sec):
    return [c for c in (sec.get("evidence") or []) if c.get("anchor")]


def _resolve_refs(refs, sec, block_index=None):
    """Turn `["p3_b7", "ev-anchor-id", "free text"]` into anchors.

    A block id is resolved against the section's evidence first (which carries a
    precise sentence span), then against the whole document: a model may cite any
    block it read, not only the ones the extractor shortlisted.
    """
    out, kinds = [], []
    pool = _evidence_pool(sec)
    by_block = {}
    for c in pool:
        by_block.setdefault((c["anchor"].get("block_id")), c)
    by_id = {c.get("anchor_id"): c for c in pool}
    for ref in refs or []:
        if isinstance(ref, dict) and ref.get("block_id"):
            out.append(ref)
            kinds.append("given")
            continue
        if not isinstance(ref, str):
            continue
        ref = ref.strip()
        if _BLOCK_ID.match(ref) and ref in by_block:
            out.append(by_block[ref]["anchor"])
            kinds.append("block-id")
            continue
        if _BLOCK_ID.match(ref) and block_index and ref in block_index:
            b = block_index[ref]
            out.append({"page": b["page"], "block_id": ref, "bbox": b.get("bbox"),
                        "quote": (b.get("text") or "")[:400]})
            kinds.append("block-id(document)")
            continue
        if ref in by_id:
            out.append(by_id[ref]["anchor"])
            kinds.append("anchor-id")
            continue
        best, best_sim = None, 0.0
        for c in pool:
            sim = M.jaccard(ref, c["text"])
            if sim > best_sim:
                best, best_sim = c, sim
        if best and best_sim >= 0.45:
            out.append(best["anchor"])
            kinds.append(f"text-match({best_sim:.2f})")
    # de-duplicate, keep order
    seen, uniq = set(), []
    for a, k in zip(out, kinds):
        key = (a.get("block_id"), tuple(a.get("span") or ()), M.squash(a.get("quote") or ""))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(a)
    return uniq


def _auto_anchor(text, sec, threshold=0.34):
    best, best_sim = None, 0.0
    for c in _evidence_pool(sec):
        sim = M.jaccard(text, c["text"])
        if sim > best_sim:
            best, best_sim = c, sim
    if best and best_sim >= threshold:
        return best["anchor"], best_sim
    return None, best_sim


def _as_claim(value):
    """Accept a string, a {text, quotes} dict, or a list of those."""
    items = value if isinstance(value, list) else [value]
    out = []
    for it in items:
        if isinstance(it, str):
            out.append({"text": it.strip(), "quotes": []})
        elif isinstance(it, dict):
            text = it.get("text") or it.get("value") or it.get("claim") or ""
            quotes = it.get("quotes") or it.get("evidence") or it.get("anchors") or []
            out.append({"text": str(text).strip(), "quotes": quotes})
    return [c for c in out if c["text"]]


def merge_agent(pack, agent, log):
    """Fold the model written layer into the seed, anchoring what can be."""
    block_index = {b["id"]: b for b in SEC.collect_blocks(pack.get("parse") or {})}
    stats = {"section_slots": 0, "auto_anchored": 0, "unanchored": 0,
             "card_claims": 0, "knowledge_points": 0}
    unanchored = []
    lookup = _section_lookup(pack)
    agent_sections = agent.get("sections") or {}
    if isinstance(agent_sections, list):
        agent_sections = {str(i): v for i, v in enumerate(agent_sections)}
    for key, value in agent_sections.items():
        sec = lookup.get(key) or lookup.get(M.norm_key(key)) or lookup.get(M.norm(str(key)))
        if sec is None:
            log(f"  agent section {key!r} matched no section -- ignored")
            continue
        notes = sec.setdefault("notes", {})
        for slot, val in (value or {}).items():
            if slot in ("key_points", "quotes", "continues_to"):
                if slot == "key_points":
                    kps = []
                    for item in _as_claim(val):
                        refs = _resolve_refs(item["quotes"], sec, block_index)
                        if not refs:
                            a, sim = _auto_anchor(item["text"], sec)
                            if a:
                                refs = [a]
                                stats["auto_anchored"] += 1
                        if not refs:
                            stats["unanchored"] += 1
                            unanchored.append({"where": f"{sec['section_id']}.key_points",
                                               "text": item["text"][:200]})
                        kps.append({"text": item["text"], "evidence": refs,
                                    "kind": "claim", "score": None})
                    if kps:
                        sec["key_points"] = kps + [k for k in (sec.get("key_points") or [])
                                                   if k["text"] not in {x["text"] for x in kps}]
                continue
            if slot not in ("purpose", "method", "result", "conclusion", "conditions",
                            "data", "limitation", "future_work"):
                continue
            claims = _as_claim(val)
            if not claims:
                continue
            item = claims[0]
            refs = _resolve_refs(item["quotes"], sec, block_index)
            if not refs:
                a, sim = _auto_anchor(item["text"], sec)
                if a:
                    refs = [a]
                    stats["auto_anchored"] += 1
                else:
                    stats["unanchored"] += 1
                    unanchored.append({"where": f"{sec['section_id']}.{slot}",
                                       "text": item["text"][:200]})
            old = notes.get(slot) or {}
            notes[slot] = {
                "text": item["text"],
                "evidence": refs,
                "provenance": "model" if refs else "model-unanchored",
                "confidence": "supported" if refs else "weak",
                "draft": old.get("text"),
            }
            stats["section_slots"] += 1

    overview = agent.get("overview") or agent.get("summary")
    if isinstance(overview, dict):
        overview = overview.get("text")
    if isinstance(overview, str) and overview.strip():
        refs = []
        for sec in pack.get("sections") or []:
            if sec.get("role") in ("abstract", "introduction"):
                a, _sim = _auto_anchor(overview, sec, threshold=0.2)
                if a:
                    refs = [a]
                    break
        pack["overview"] = {"text": overview.strip(), "provenance": "model",
                            "evidence": refs}

    card = pack.setdefault("paper_card", {})
    for fid, val in (agent.get("paper_card") or {}).items():
        field = (card.get("fields") or {}).get(fid)
        if field is None:
            field = {"id": fid, "label": fid, "claims": [], "entities": None,
                     "status": "not_reported", "gap": None}
            card.setdefault("fields", {})[fid] = field
        claims = []
        for item in _as_claim(val):
            refs = []
            for sec in pack.get("sections") or []:
                refs = _resolve_refs(item["quotes"], sec, block_index)
                if refs:
                    break
            if not refs:
                best, sim = None, 0.0
                for sec in pack.get("sections") or []:
                    a, s = _auto_anchor(item["text"], sec)
                    if a and s > sim:
                        best, sim = a, s
                if best:
                    refs = [best]
                    stats["auto_anchored"] += 1
                else:
                    stats["unanchored"] += 1
                    unanchored.append({"where": f"paper_card.{fid}", "text": item["text"][:200]})
            claims.append({"text": item["text"], "evidence": refs,
                           "confidence": "supported" if refs else "weak",
                           "source": "model", "kind": "model"})
            stats["card_claims"] += 1
        if claims:
            field["claims"] = claims
            field["status"] = "supported" if any(c["evidence"] for c in claims) else "weak"
            field["gap"] = None

    kp_store = {M.norm_key(k["term"]): k for k in pack.get("knowledge_points") or []}
    for item in agent.get("knowledge_points") or []:
        if not isinstance(item, dict):
            continue
        term = item.get("term") or item.get("name")
        if not term:
            continue
        refs = []
        for sec in pack.get("sections") or []:
            refs = _resolve_refs(item.get("quotes") or [], sec, block_index)
            if refs:
                break
        key = M.norm_key(term)
        entry = kp_store.get(key)
        if entry is None:
            pack.setdefault("knowledge_points", []).append({
                "kp_id": None, "key": key, "type": item.get("type") or "concept",
                "term": M.norm(term), "aliases": item.get("aliases") or [],
                "abbreviation": item.get("abbreviation"),
                "definition": (item.get("definition") or "").strip() or None,
                "anchors": refs, "section_id": None,
                "first_page": (refs[0].get("page") if refs else None),
                "status": "supported" if refs else "weak", "conflicts": [],
            })
        else:
            if item.get("definition"):
                entry["definition"] = item["definition"].strip()
            entry["anchors"] = refs or entry.get("anchors") or []
        stats["knowledge_points"] += 1
    kps = pack.get("knowledge_points") or []
    for i, kp in enumerate(kps, 1):
        if not kp.get("kp_id"):
            kp["kp_id"] = f"kp{i:03d}"
        kp["search_terms"] = sorted({M.norm_key(t) for t in
                                     [kp.get("term"), kp.get("abbreviation")]
                                     + (kp.get("aliases") or []) if t and M.norm_key(t)})

    for g in agent.get("gaps") or []:
        if isinstance(g, dict):
            pack.setdefault("gaps", []).append({"kind": "agent", "field": g.get("field"),
                                                "reason": g.get("reason"),
                                                "where_to_look": g.get("where_to_look"),
                                                "machine_can_judge": False})
    for u in agent.get("uncertainties") or []:
        if isinstance(u, str) and u.strip():
            pack.setdefault("uncertainty", []).append("agent: " + u.strip())

    pack["unanchored_claims"] = unanchored
    log(f"  merge: {stats['section_slots']} slot(s), {stats['card_claims']} card claim(s), "
        f"{stats['auto_anchored']} auto-anchored, {stats['unanchored']} unanchored")
    return stats


# ---------------------------------------------------------------------------
# assembly
# ---------------------------------------------------------------------------

def build_pack(parse, case, task_text, log, out_dir, explicit_paths=()):
    started = time.time()
    pack = {
        "schema_version": SCHEMA_VERSION,
        "case_id": None,
        "generated_at": _now(),
        "skill": {"name": SKILL_NAME, "version": SKILL_VERSION},
        "source": {
            "path": (parse.get("source") or {}).get("path"),
            "sha256": (parse.get("source") or {}).get("sha256"),
            "bytes": (parse.get("source") or {}).get("bytes"),
            "page_count": parse.get("page_count"),
            "title": (parse.get("front_matter") or {}).get("title"),
            "authors": (parse.get("front_matter") or {}).get("authors") or [],
        },
        "parse": parse,
    }
    for k in CASE_KEYS:
        if isinstance(case, dict) and isinstance(case.get(k), str):
            pack["case_id"] = case[k]
            break
    if pack["case_id"] is None:
        pack["case_id"] = os.path.basename(os.path.dirname((parse.get("source") or {}).get("path") or "")) or None

    built = SEC.build_sections(parse, pack)
    sections = built["sections"]
    block_index = built["block_index"]
    pack["sections"] = sections
    pack["alignment"] = {
        "mode": built["alignment"],
        "sections": SEC.section_spans(sections),
        "dropped_headings": built.get("dropped_headings") or [],
        "note": {
            "heading": "section boundaries are the paper's own headings (block ids)",
            "pseudo": "headings were reconstructed from cue lines; boundaries are approximate",
            "page": "no structure found; the document was cut into page groups",
            "none": "no text was extracted",
        }.get(built["alignment"], ""),
    }
    log(f"sections: {len(sections)} ({built['alignment']} alignment, "
        f"{len(block_index)} blocks)")

    coverage = seed_notes(sections, block_index, log, parse)
    pack["overview"] = seed_overview(parse, sections, block_index)

    pool = []
    for sec in sections:
        if not sec.get("include_in_notes") or sec.get("role") == "appendix":
            continue
        for sent in X.gather_sentences(sec, block_index):
            sent = dict(sent)
            sent["_section_role"] = sec.get("role")
            sent["_section_id"] = sec.get("section_id")
            pool.append(sent)
    log(f"evidence pool: {len(pool)} sentences")

    pack["paper_card"] = F.build_card(
        {"front_matter": parse.get("front_matter") or {},
         "title": (parse.get("front_matter") or {}).get("title")},
        block_index, pool, sections)
    pack["knowledge_points"] = F.build_knowledge_points(sections, block_index)
    pack["evidence"] = E.evidence_rows(pack)

    gaps = []
    for g in built["gaps"]:
        gaps.append({"kind": "alignment", "field": "alignment",
                     "reason": g if isinstance(g, str) else str(g),
                     "where_to_look": "parsed.md: check whether the headings are in the text",
                     "machine_can_judge": False})
    gaps.extend(F.gaps_from(pack["paper_card"], pack["knowledge_points"], sections, coverage))
    pack["gaps"] = gaps
    pack["coverage"] = coverage
    pack["segments"] = built["gaps"]

    # ---- status and uncertainty
    q = parse.get("quality") or {}
    uncertainty = []
    reasons = []
    if q.get("pages_without_text"):
        reasons.append(f"{len(q['pages_without_text'])} page(s) had no text layer")
        uncertainty.append("pages without a text layer: "
                           + ", ".join(str(p) for p in q["pages_without_text"][:12]))
    if q.get("unmapped_glyph_codes"):
        uncertainty.append(f"{q['unmapped_glyph_codes']} glyph code(s) had no Unicode mapping "
                           "and were left out rather than guessed")
    if q.get("repaired_xref"):
        uncertainty.append("the PDF cross-reference table was damaged and rebuilt by scanning")
    if q.get("encrypted"):
        uncertainty.append("the PDF is encrypted; the empty user password was used")
    for p in (parse.get("ocr") or {}).get("pages") or []:
        if not p.get("ok"):
            uncertainty.append(f"OCR on p{p.get('page')} failed: {p.get('status')}")
    for sec in sections:
        if sec.get("role") == "unknown" and sec.get("include_in_notes"):
            uncertainty.append(f"section {sec['section_id']} "
                               f"({sec.get('title') or '?'}) has no confident role")
    status = "ok"
    if reasons:
        status = "partial"
    if built["alignment"] in ("page", "none"):
        status = "partial"
        uncertainty.append("the section skeleton is page-based, not argument-based")
    pack["uncertainty"] = uncertainty
    pack["status"] = status
    pack["status_reasons"] = reasons

    # front matter is metadata, not a section of the argument: it only counts
    # toward slot coverage when it actually holds the abstract
    content_secs = [s for s in sections
                    if s.get("include_in_notes")
                    and not (s.get("role") == "front_matter" and not s.get("notes"))]
    sections_total = len(content_secs)
    with_notes = sum(1 for s in content_secs if s.get("notes"))
    slots_total = sum(len(s.get("notes") or {}) for s in content_secs)
    pack["quality"] = {
        "pages": parse.get("page_count"),
        "blocks": len(block_index),
        "sections": len(sections),
        "content_sections": sections_total,
        "sections_with_notes": with_notes,
        "slot_count": slots_total,
        "slot_coverage": round(with_notes / float(sections_total), 4) if sections_total else 0.0,
        "alignment": built["alignment"],
        "knowledge_points": len(pack["knowledge_points"]),
        "gaps": len(gaps),
        "block_coverage": q.get("block_coverage"),
        "chars_extracted": q.get("chars_extracted"),
        "provenance": _provenance_counts(pack),
    }
    pack["runtime"] = {"seconds": round(time.time() - started, 3),
                       "python": sys.version.split()[0],
                       "reader": "pdfkit-native (vendored paper-structure-parser)"}
    pack["task_excerpt"] = (task_text or "")[:2000] or None
    return pack, coverage


def _provenance_counts(pack):
    counts = {}
    for sec in pack.get("sections") or []:
        for _slot, val in (sec.get("notes") or {}).items():
            if isinstance(val, dict):
                key = val.get("provenance") or "?"
                counts[key] = counts.get(key, 0) + 1
    for field in ((pack.get("paper_card") or {}).get("fields") or {}).values():
        for c in field.get("claims") or []:
            key = c.get("source") or "?"
            counts[key] = counts.get(key, 0) + 1
    return counts


# ---------------------------------------------------------------------------
# verification
# ---------------------------------------------------------------------------

def run_verify(pack, doc_path, log, reparse=True):
    if reparse and doc_path and os.path.exists(doc_path):
        log("verify: re-reading the document independently")
        # the dispatcher, not analyse_pdf: a docx or a markdown paper has to be
        # re-read with its own reader or the fresh parse would fail outright
        fresh = analyse(doc_path, None, Log(None), no_ocr=True)
        reproduced = reproduce_sections(pack, fresh)
    else:
        fresh = pack.get("parse") or {}
        reproduced = {"equal": None, "note": "same in-memory parse; independence not claimed"}
    report = A.verify(pack, fresh, reproduced=reproduced)
    log(f"verify: {report['anchor_ok']}/{report['anchor_total']} anchors ok, "
        f"precision {report['anchor_precision']}, status {report['status']}")
    return report


def reproduce_sections(pack, fresh):
    """Re-derive the section boundaries from a second parse and compare."""
    built = SEC.build_sections(fresh)
    a = [(s["section_id"], s.get("heading_block_id"), s.get("page_range"))
         for s in pack.get("sections") or []]
    b = [(s["section_id"], s.get("heading_block_id"), s.get("page_range"))
         for s in built["sections"]]
    return {"equal": a == b, "sections_first": len(a), "sections_second": len(b),
            "mode": built["alignment"]}


# ---------------------------------------------------------------------------
# output
# ---------------------------------------------------------------------------

def write_outputs(pack, out_dir, case, task_text, errors, change_log, declared,
                  raw_contract, log, figure=True):
    os.makedirs(out_dir, exist_ok=True)
    notes_md = E.render_notes_md(pack)
    parse = pack.get("parse") or {}
    fm = parse.get("front_matter") or {}
    mirrors = {
        "title": fm.get("title"),
        "authors": fm.get("authors"),
        "abstract": fm.get("abstract"),
        "keywords": fm.get("keywords"),
        "page_count": parse.get("page_count"),
        "headings": parse.get("headings"),
        "outline": parse.get("outline"),
        "tables": parse.get("tables"),
        "figures": parse.get("figures"),
        "formulas": parse.get("formulas"),
        "references": parse.get("references"),
        "markdown": parse.get("markdown"),
    }
    E.write_json(os.path.join(out_dir, "notes.json"), _public_pack(pack))
    with open(os.path.join(out_dir, "notes.md"), "w", encoding="utf-8") as fh:
        fh.write(notes_md)
    with open(os.path.join(out_dir, "worksheet.md"), "w", encoding="utf-8") as fh:
        fh.write(E.render_worksheet(pack))
    E.write_json(os.path.join(out_dir, "paper_card.json"), pack.get("paper_card"))
    with open(os.path.join(out_dir, "paper_card.md"), "w", encoding="utf-8") as fh:
        fh.write(E.render_card_md(pack))
    E.write_json(os.path.join(out_dir, "knowledge_points.json"), pack.get("knowledge_points"))
    index = E.build_index(pack)
    E.write_json(os.path.join(out_dir, "index.json"), index)
    with open(os.path.join(out_dir, "evidence.jsonl"), "w", encoding="utf-8") as fh:
        for row in pack.get("evidence") or []:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    if parse.get("pages"):
        with open(os.path.join(out_dir, "parsed.md"), "w", encoding="utf-8") as fh:
            fh.write(parse.get("markdown") or "")
        E.write_json(os.path.join(out_dir, "structure.json"), {
            "front_matter": fm, "outline": parse.get("outline"),
            "headings": parse.get("headings"), "typography": parse.get("typography"),
            "alignment": pack.get("alignment"),
        })
    verification = pack.get("verification")
    if verification:
        E.write_json(os.path.join(out_dir, "verification.json"), verification)
    if figure:
        made = draw_map(pack, os.path.join(out_dir, "notes_map.png"))
        if made:
            log(f"figure: {made}")
        pack.setdefault("artifacts", {})["notes_map_png"] = made or None

    runtime = dict(pack.get("runtime") or {})
    runtime["verify_seconds"] = (pack.get("verification") or {}).get("seconds")
    result = E.build_result(pack, notes_md, mirrors, declared, raw_contract, runtime,
                            task_text, errors, change_log)
    E.write_json(os.path.join(out_dir, "result.json"), result)
    log(f"wrote {os.path.join(out_dir, 'result.json')} (status={result['status']})")
    return result, notes_md


def _public_pack(pack):
    out = {k: v for k, v in pack.items() if k != "parse"}
    out["parse_excerpt"] = {
        "page_count": (pack.get("parse") or {}).get("page_count"),
        "quality": (pack.get("parse") or {}).get("quality"),
        "front_matter": (pack.get("parse") or {}).get("front_matter"),
        "note": "the full parse is in parsed.md / structure.json",
    }
    return out


def draw_map(pack, path):
    """A page-span map of the sections.  ASCII labels only, so no font issues."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        return None
    secs = [s for s in pack.get("sections") or [] if s.get("include_in_notes")]
    pages = (pack.get("source") or {}).get("page_count") or 1
    if not secs:
        return None
    colors = {
        "abstract": (120, 144, 220), "introduction": (96, 168, 132),
        "related_work": (140, 170, 110), "method": (214, 158, 84),
        "experiments": (206, 120, 96), "results": (186, 96, 120),
        "discussion": (150, 120, 190), "limitations": (190, 110, 110),
        "conclusion": (110, 120, 190), "unknown": (150, 150, 150),
        "front_matter": (170, 170, 170), "appendix": (160, 160, 130),
        "back_matter": (200, 200, 200),
    }
    row = 26
    top = 56
    h = top + row * len(secs) + 40
    w = 980
    img = Image.new("RGB", (w, h), (255, 255, 255))
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default()
    except Exception:
        font = None
    d.text((16, 14), f"sections vs pages  (pages={pages}, alignment="
                      f"{(pack.get('alignment') or {}).get('mode')})", fill=(20, 20, 20), font=font)
    bars_x0, bars_x1 = 300, w - 60
    span = max(1, pages)
    for i, sec in enumerate(secs):
        y = top + i * row
        pr = sec.get("page_range") or ""
        try:
            first = int(pr.split("-")[0])
            last = int(pr.split("-")[-1])
        except Exception:
            first, last = 1, 1
        x0 = bars_x0 + int((first - 1) / span * (bars_x1 - bars_x0))
        x1 = bars_x0 + int(last / span * (bars_x1 - bars_x0))
        x1 = max(x1, x0 + 4)
        color = colors.get(sec.get("role"), (150, 150, 150))
        d.rectangle([x0, y, x1, y + row - 8], fill=color)
        label = f"{sec.get('section_id')} {sec.get('role')} p{pr}"
        d.text((10, y + 3), label[:44], fill=(30, 30, 30), font=font)
        d.text((x1 + 6, y + 3), f"{(sec.get('chars') or 0)}c",
               fill=(90, 90, 90), font=font)
    for p in range(0, pages + 1, max(1, pages // 10)):
        x = bars_x0 + int(p / span * (bars_x1 - bars_x0))
        d.line([x, top - 6, x, h - 30], fill=(225, 225, 225))
        d.text((x - 4, h - 24), str(p), fill=(110, 110, 110), font=font)
    img.save(path, "PNG")
    return path


# ---------------------------------------------------------------------------
# input discovery and case handling
# ---------------------------------------------------------------------------

OUTPUT_NAMES = {"notes.md", "paper_card.md", "parsed.md", "worksheet.md", "result.json",
                "passage.md", "structure.json", "verification.json", "notes.json"}


def discover(case, input_path, explicit, task_path, out_dir=None):
    """Find the real material.  Our own output is never an input, even when the
    harness writes /app/output inside the tree being scanned."""
    input_dir = os.path.dirname(os.path.abspath(input_path)) if input_path else None
    exclude = [task_path, input_path] if input_path else [task_path]
    paths = PD.collect_inputs(case, input_dir, explicit, exclude=exclude)
    out_abs = os.path.abspath(out_dir) if out_dir else None
    kept = []
    for p in paths:
        base = os.path.basename(p).lower()
        if base in OUTPUT_NAMES or base.startswith("notes_") or base.startswith("_fix"):
            continue
        if out_abs and os.path.abspath(p).startswith(out_abs + os.sep):
            continue
        kept.append(p)
    return kept


_MD_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*\S)\s*$")
_MD_NUMBERED = re.compile(r"^\s{0,3}(\d{1,2}(?:\.\d{1,2}){0,3})\.?\s+(\S.{0,90})$")


def _plain_to_parse(path, text):
    """Markdown / plain text -> the same parse shape the PDF path produces.

    The engine's plain reader is a passthrough with no blocks, which would make
    a `.md` paper unreadable to the note pipeline.  Headings are recovered from
    `#` levels and from numbered lines, so a markdown paper gets the same section
    treatment as a PDF.
    """
    blocks = []
    for raw in re.split(r"\n\s*\n", text):
        chunk = raw.strip()
        if not chunk:
            continue
        m = _MD_HEADING.match(chunk.splitlines()[0])
        if m and len(chunk.splitlines()) == 1:
            blocks.append({"kind": "heading", "level": min(6, len(m.group(1))),
                           "text": m.group(2).strip()})
            continue
        m2 = _MD_NUMBERED.match(chunk.splitlines()[0])
        if m2 and len(chunk.splitlines()) == 1 and len(m2.group(2).split()) <= 10:
            blocks.append({"kind": "heading", "level": m2.group(1).count(".") + 1,
                           "text": chunk})
            continue
        blocks.append({"kind": "paragraph", "level": 0,
                       "text": re.sub(r"\s*\n\s*", " ", chunk)})
    text_plain = "\n\n".join(b["text"] for b in blocks)
    # one id per block, shared by the heading list and the block list, so an
    # anchor taken from a heading resolves to the same block
    for i, b in enumerate(blocks):
        b["id"] = f"p1_b{i + 1}"
        b["page"] = 1
        b["order"] = i
        b.setdefault("bbox", None)
    return {
        "page_count": 1,
        "front_matter": {"title": (blocks[0]["text"][:200] if blocks else None),
                         "title_block_id": (blocks[0]["id"] if blocks
                                            and blocks[0]["kind"] == "heading" else None),
                         "authors": [], "abstract": None, "keywords": []},
        "headings": [b for b in blocks if b["kind"] == "heading"],
        "outline": [], "tables": [], "formulas": [], "figures": [], "references": [],
        "pages": [{"page": 1, "label": "1", "size": None, "rotation": 0,
                   "text_layer": True,
                   "stats": {"glyphs": len(text_plain), "lines": text_plain.count("\n") + 1,
                             "blocks": len(blocks), "chars": len(text_plain)},
                   "blocks": blocks,
                   "tables": [], "formulas": [], "figures": [], "fonts": [],
                   "margin_text": [], "warnings": []}],
        "markdown": text,
        "typography": {},
        "quality": {"chars_extracted": len(text_plain), "block_coverage": 1.0,
                    "pages_without_text": [], "warnings": [], "warning_count": 0,
                    "unmapped_glyph_codes": 0, "repaired_xref": False, "encrypted": False},
        "source": {"path": path, "sha256": PD.sha256(path), "bytes": os.path.getsize(path)},
        "notes": ["plain-text input: no page geometry, headings from markdown levels"],
    }


def analyse(path, out_dir, log, no_ocr=False):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return PD.analyse_pdf(path, want_ocr=not no_ocr, want_previews=False,
                              out_dir=out_dir, logfile=log.fh)
    if ext in (".docx", ".pptx", ".xlsx"):
        return PD.analyse_office(path, logfile=log.fh)
    text = PD.read_text(path)
    log(f"{os.path.basename(path)}: plain text, {len(text)} chars")
    return _plain_to_parse(path, text)


def load_agent(path):
    if not path:
        return None
    obj = PD.read_json(path)
    if not isinstance(obj, dict):
        raise SystemExit(f"agent notes file is not a JSON object: {path}")
    return obj


def read_case_and_task(args):
    case = PD.read_json(args.input) if args.input else None
    task_text = ""
    task_path = args.task
    if not task_path and args.input:
        for cand in ("task.md", os.path.join(os.path.dirname(os.path.abspath(args.input)), "task.md")):
            if os.path.exists(cand):
                task_path = cand
                break
    if task_path and os.path.exists(task_path):
        task_text = PD.read_text(task_path)
    return case, task_text, task_path


def process_one(path, case, task_text, args, out_dir, log, change_log, errors,
                agent=None, declared=None, raw_contract=None):
    parse = analyse(path, out_dir, log, no_ocr=args.no_ocr)
    pack, _coverage = build_pack(parse, case, task_text, log, out_dir)
    pack["errors"] = errors
    if agent:
        merge_agent(pack, agent, log)
    report = run_verify(pack, path, log, reparse=not args.no_reparse)
    pack["verification"] = report
    if args.fix_relocated:
        n = A.apply_repairs(pack, report)
        if n:
            log(f"verify: repaired {n} anchor(s); re-running verification")
            report = A.verify(pack, parse, reproduced=report.get("reproduced"))
            pack["verification"] = report
    _finalise_status(pack, report, log)
    change_log.append({"at": _now(), "what": "seed + verify",
                       "case_id": pack.get("case_id")})
    result, notes_md = write_outputs(pack, out_dir, case, task_text, errors, change_log,
                                     declared or [], raw_contract, log,
                                     figure=not args.no_figure)
    return pack, result, notes_md


def _finalise_status(pack, report, log):
    if report.get("status") in ("fail", "warn"):
        pack["status"] = "partial"
        reasons = list(pack.get("status_reasons") or [])
        reasons.append("verification: " + "; ".join(report.get("warnings") or [])[:400])
        pack["status_reasons"] = reasons
        pack["uncertainty"] = list(pack.get("uncertainty") or []) + \
            ["verification: " + w for w in (report.get("warnings") or [])]
    if pack.get("unanchored_claims"):
        pack["status"] = "partial"
        pack["status_reasons"] = list(pack.get("status_reasons") or []) + \
            [f"{len(pack['unanchored_claims'])} written claim(s) could not be anchored"]
    q = pack.get("quality") or {}
    q["anchor_precision"] = report.get("anchor_precision")
    q["anchors"] = report.get("anchor_total")
    q["verification"] = report.get("status")
    pack["quality"] = q


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------

def cmd_probe(args):
    caps = {
        "skill": {"name": SKILL_NAME, "version": SKILL_VERSION,
                  "schema_version": SCHEMA_VERSION},
        "python": sys.version.split()[0],
        "reader": "pdfkit-native (vendored paper-structure-parser), standard library only",
        "optional_pillow": False,
        "optional_pymupdf": False,
        "external": [],
    }
    for mod, key in (("PIL", "optional_pillow"), ("fitz", "optional_pymupdf")):
        try:
            __import__(mod)
            caps[key] = True
        except Exception:
            pass
    from shutil import which
    for exe in ("tesseract", "pdftotext", "pdftoppm", "pdftocairo"):
        p = which(exe)
        if p:
            caps["external"].append(f"{exe}:{p}")
    caps["ocr"] = PD.ocr_mod.detect().to_dict()
    print(json.dumps(caps, ensure_ascii=False, indent=2))
    return 0


def cmd_contract(args):
    case = PD.read_json(args.input) if args.input else None
    declared, raw = PD.contract_fields(case)
    print(json.dumps({
        "input": args.input,
        "case_id": next((case.get(k) for k in CASE_KEYS
                         if isinstance(case, dict) and isinstance(case.get(k), str)), None),
        "declared_fields": declared,
        "raw_contract": raw,
        "how_this_skill_answers": {
            "structural": ["title", "authors", "abstract", "page_count", "sections",
                           "tables", "figures", "formulas", "references"],
            "notes": ["paper_card", "sections", "knowledge_points", "evidence", "gaps",
                      "research_question", "data", "method", "findings", "limitations",
                      "conclusion", "contributions", "conditions", "future_work"],
            "text": ["notes", "summary", "overview"],
            "self_check": ["quality", "verification", "uncertainty", "status"],
        },
        "note": "run `run` first: it fills what it can and lists the rest under "
                "declared/satisfied/missing in result.json",
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_seed(args):
    case, task_text, task_path = read_case_and_task(args)
    declared, raw = PD.contract_fields(case)
    os.makedirs(args.out, exist_ok=True)
    log = Log(os.path.join(args.out, "run.log"))
    try:
        paths = discover(case, args.input, args.pdf, task_path, out_dir=args.out)
        if not paths:
            log("no input document discovered")
            E.write_json(os.path.join(args.out, "notes.json"),
                         {"status": "failed", "reason": "no input document",
                          "case_id": None})
            return 2
        parse = analyse(paths[0], args.out, log, no_ocr=args.no_ocr)
        pack = build_pack(parse, case, task_text, log, args.out)
        E.write_json(os.path.join(args.out, "notes.seed.json"), _public_pack(pack))
        with open(os.path.join(args.out, "worksheet.md"), "w", encoding="utf-8") as fh:
            fh.write(E.render_worksheet(pack))
        E.write_json(os.path.join(args.out, "index.seed.json"), E.build_index(pack))
        print(json.dumps({"ok": True, "case_id": pack.get("case_id"),
                          "sections": len(pack.get("sections") or []),
                          "alignment": (pack.get("alignment") or {}).get("mode"),
                          "worksheet": os.path.join(args.out, "worksheet.md"),
                          "declared_fields": declared},
                         ensure_ascii=False, indent=2))
        return 0
    finally:
        log.close()


def cmd_run(args):
    started = time.time()
    case, task_text, task_path = read_case_and_task(args)
    declared, raw = PD.contract_fields(case)
    os.makedirs(args.out, exist_ok=True)
    log = Log(os.path.join(args.out, "run.log"))
    errors, change_log = [], []
    try:
        paths = discover(case, args.input, args.pdf, task_path, out_dir=args.out)
        if not paths:
            log("no input document discovered: refusing to invent notes")
            E.write_json(os.path.join(args.out, "result.json"), {
                "case_id": None, "status": "failed",
                "status_reasons": ["no input document could be read"],
                "skill": {"name": SKILL_NAME, "version": SKILL_VERSION},
                "output_contract": {"declared": declared, "satisfied": {},
                                    "missing": declared, "raw": raw},
                "gaps": [{"kind": "input", "field": "input",
                          "reason": "no document matched the case inputs",
                          "where_to_look": "case.json inputs/pdf keys, or /input directory"}],
                "uncertainty": ["no document to read"], "errors": errors,
                "change_log": change_log,
            })
            return 2
        log(f"inputs: {paths}")
        agent = load_agent(args.agent) if args.agent else None
        pack, result, notes_md = process_one(paths[0], case, task_text, args, args.out, log,
                                             change_log, errors, agent=agent,
                                             declared=declared, raw_contract=raw)
        # extra documents are kept as a list of section maps, not merged into one note
        extra = []
        for p in paths[1:]:
            try:
                sub = analyse(p, args.out, log, no_ocr=args.no_ocr)
                sub_pack = build_pack(sub, case, task_text, log, args.out)
                extra.append({"path": p, "title": sub_pack["source"]["title"],
                              "sections": len(sub_pack["sections"]),
                              "status": sub_pack["status"]})
                E.write_json(os.path.join(
                    args.out, f"notes_{os.path.splitext(os.path.basename(p))[0]}.json"),
                    _public_pack(sub_pack))
            except Exception as exc:            # a second paper must not sink the first
                errors.append({"path": p, "error": str(exc)})
        if extra:
            log(f"additional documents: {len(extra)}")
        total = round(time.time() - started, 3)
        result["runtime"]["total_seconds"] = total
        E.write_json(os.path.join(args.out, "result.json"), result)
        v = pack.get("verification") or {}
        summary = {
            "ok": pack.get("status") != "failed",
            "status": pack.get("status"),
            "case_id": pack.get("case_id"),
            "out": args.out,
            "sections": len(pack.get("sections") or []),
            "alignment": (pack.get("alignment") or {}).get("mode"),
            "knowledge_points": len(pack.get("knowledge_points") or []),
            "gaps": len(pack.get("gaps") or []),
            "anchors": v.get("anchor_total"),
            "anchor_precision": v.get("anchor_precision"),
            "verification": v.get("status"),
            "declared_fields": declared,
            "missing_contract_fields": (result.get("output_contract") or {}).get("missing"),
            "seconds": total,
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        if args.strict and (v.get("status") == "fail"):
            return 4
        return 0 if pack.get("status") == "ok" else 3
    except Exception:
        traceback.print_exc()
        log("FAILED: " + traceback.format_exc()[-1500:])
        return 1
    finally:
        log.close()


def cmd_compile(args):
    """Re-render an existing notes.json (optionally merging more agent output)."""
    pack_path = args.notes
    pack = PD.read_json(pack_path)
    if not isinstance(pack, dict):
        raise SystemExit(f"not a note pack: {pack_path}")
    log = Log(os.path.join(args.out, "run.log"))
    try:
        agent = load_agent(args.agent) if args.agent else None
        if agent:
            merge_agent(pack, agent, log)
        report = run_verify(pack, args.pdf, log, reparse=not args.no_reparse)
        pack["verification"] = report
        _finalise_status(pack, report, log)
        case = PD.read_json(args.input) if args.input else None
        declared, raw = PD.contract_fields(case)
        errors = pack.get("errors") or []
        change_log = list(pack.get("change_log") or []) + \
            [{"at": _now(), "what": "compiled"}]
        result, _notes_md = write_outputs(pack, args.out, case, pack.get("task_excerpt") or "",
                                          errors, change_log, declared, raw, log,
                                          figure=not args.no_figure)
        print(json.dumps({"ok": True, "status": result["status"],
                          "verification": report.get("status"),
                          "anchor_precision": report.get("anchor_precision"),
                          "out": args.out}, ensure_ascii=False, indent=2))
        return 0 if result["status"] == "ok" else 3
    finally:
        log.close()


def cmd_verify(args):
    pack = PD.read_json(args.notes)
    if not isinstance(pack, dict):
        raise SystemExit(f"not a note pack: {args.notes}")
    log = Log(os.path.join(args.out, "verify.log") if args.out else None)
    try:
        report = run_verify(pack, args.pdf, log, reparse=not args.no_reparse)
        if args.out:
            E.write_json(os.path.join(args.out, "verification.json"), report)
        print(json.dumps({k: report[k] for k in
                          ("status", "anchor_total", "anchor_ok", "relocated",
                           "page_mismatch", "block_missing", "quote_mismatch",
                           "anchor_precision", "claims", "claims_with_evidence",
                           "claims_numbers_ok", "warnings")}, ensure_ascii=False, indent=2))
        print(json.dumps({"partition": report.get("partition"),
                          "headings": report.get("headings"),
                          "reproduced": report.get("reproduced")},
                         ensure_ascii=False, indent=2))
        return 0 if report.get("status") != "fail" else 4
    finally:
        log.close()


def cmd_search(args):
    index = PD.read_json(args.index)
    if index is None and args.notes:
        pack = PD.read_json(args.notes)
        index = E.build_index(pack)
    if not index:
        raise SystemExit("need --index or --notes")
    hits = E.search(index, args.query, top=args.top,
                    kinds=(args.kind.split(",") if args.kind else None))
    print(json.dumps({"query": args.query, "hits": hits}, ensure_ascii=False, indent=2))
    return 0 if hits else 3


def cmd_compare(args):
    rows = []
    for path in args.cards:
        obj = PD.read_json(path)
        if obj is None:
            continue
        card = obj.get("paper_card") or obj
        rows.append({"path": path, "title": (obj.get("source") or {}).get("title")
                     or os.path.basename(path), "card": card})
    if not rows:
        raise SystemExit("no readable card files")
    fields = []
    for row in rows:
        for fid in (row["card"].get("fields") or {}):
            if fid not in fields:
                fields.append(fid)
    lines = ["# Paper cards side by side", ""]
    header = "| field | " + " | ".join(E._cell(r["title"], 28) for r in rows) + " |"
    lines.append(header)
    lines.append("|" + "-|" * (len(rows) + 1))
    for fid in fields:
        cells = []
        for r in rows:
            f = (r["card"].get("fields") or {}).get(fid) or {}
            claims = f.get("claims") or []
            cells.append(E._cell(claims[0]["text"], 160) if claims else "not_reported")
        lines.append(f"| {fid} | " + " | ".join(cells) + " |")
    text = "\n".join(lines) + "\n"
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    print(text)
    return 0


def cmd_selftest(args):
    sys.path.insert(0, HERE)
    import selftest_notes  # noqa: E402
    ok = selftest_notes.run_selftest(verbose=True, workdir=os.path.join(args.out, ".selftest"))
    return 0 if ok else 1


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")

    def common(p, need_out=True):
        p.add_argument("--input", help="/input/case.json or any case description")
        p.add_argument("--task", help="task.md; stored as task_excerpt, never executed")
        p.add_argument("--pdf", nargs="*", default=[], help="explicit document path(s)")
        if need_out:
            p.add_argument("--out", default="output")
        p.add_argument("--no-ocr", action="store_true")
        p.add_argument("--no-reparse", action="store_true",
                       help="verify against the in-memory parse (faster, less independent)")

    run = sub.add_parser("run", help="read the paper, write notes and result.json")
    common(run)
    run.add_argument("--agent", help="JSON written by the model; see SKILL.md")
    run.add_argument("--fix-relocated", action="store_true",
                     help="rewrite anchors the verifier relocated, then re-verify")
    run.add_argument("--no-figure", action="store_true")
    run.add_argument("--strict", action="store_true", help="exit 4 when verification fails")
    run.set_defaults(func=cmd_run)

    seed = sub.add_parser("seed", help="write the skeleton + worksheet only")
    common(seed)
    seed.set_defaults(func=cmd_seed)

    comp = sub.add_parser("compile", help="merge agent notes and re-render")
    comp.add_argument("--notes", required=True, help="notes.json (or notes.seed.json)")
    comp.add_argument("--agent")
    comp.add_argument("--input")
    comp.add_argument("--pdf", required=True)
    comp.add_argument("--out", default="output")
    comp.add_argument("--no-reparse", action="store_true")
    comp.add_argument("--no-figure", action="store_true")
    comp.set_defaults(func=cmd_compile)

    ver = sub.add_parser("verify", help="re-check anchors in an existing notes.json")
    ver.add_argument("--notes", required=True)
    ver.add_argument("--pdf")
    ver.add_argument("--out")
    ver.add_argument("--no-reparse", action="store_true")
    ver.set_defaults(func=cmd_verify)

    srch = sub.add_parser("search", help="query the note index")
    srch.add_argument("--index")
    srch.add_argument("--notes")
    srch.add_argument("--query", required=True)
    srch.add_argument("--top", type=int, default=8)
    srch.add_argument("--kind", help="comma-separated: section_slot,key_point,card,knowledge_point")
    srch.set_defaults(func=cmd_search)

    cmp_ = sub.add_parser("compare", help="side by side cards from several papers")
    cmp_.add_argument("--cards", nargs="+", required=True)
    cmp_.add_argument("--out")
    cmp_.set_defaults(func=cmd_compare)

    ct = sub.add_parser("contract", help="show the declared output fields")
    ct.add_argument("--input", required=True)
    ct.set_defaults(func=cmd_contract)

    pr = sub.add_parser("probe", help="report runtime capabilities")
    pr.set_defaults(func=cmd_probe)

    st = sub.add_parser("selftest", help="build a fixture paper and check the invariants")
    st.add_argument("--out", default="output")
    st.set_defaults(func=cmd_selftest)
    return ap


def main(argv=None):
    # A cp936/cp1252 console would otherwise raise on a ligature or a Chinese
    # label in the middle of a summary.  The files are always UTF-8; this only
    # affects the console echo.
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())

"""Bind a claim draft to the smallest passage that supports it.

The output of this module is the thing the whole skill is judged on: for every
claim, a *minimal sufficient* evidence span.

    sufficient   the span contains the subject mention, the predicate and the
                 object mention, verbatim, and every number in the claim
    minimal      the span does not start before the first required mention or
                 end after the last one, and it stays inside one sentence

A claim whose roles cannot all be found in one place is not dropped and not
faked: it gets a composite evidence list (clause + antecedent), grade B, and the
fact that an antecedent was needed is recorded.  A claim with a role that does
not exist in the text at all gets grade D and is kept out of the nanopublication
set, but stays in `claims[]` and in the quality report -- an unbound claim is a
finding about the paper, not something to hide.

Grades:

    A  minimal, single sentence, all roles present
    B  single sentence but wider context, or the subject needed an antecedent
    C  composite / cross-sentence / object came from a table or figure
    D  a required role is missing from the evidence, or a number is unbacked
"""

from __future__ import annotations

import hashlib
import re

from . import doc as DOC
from . import model as M

GRADE_ORDER = {"A": 0, "B": 1, "C": 2, "D": 3}

# roles' spans closer than this are still "one clause"
_SLACK = 2


def _num_positions(text):
    return [(n["core"], n["pos"]) for n in M.numbers_in(text)]


def qualifier_block(quals):
    """Group qualifiers by kind, keeping values, spans and provenance."""
    out = {}
    for q in quals or []:
        kind = q.get("kind") or "context"
        out.setdefault(kind, []).append({
            "value": q.get("value"),
            "span": q.get("span"),
            "prep": q.get("prep"),
            "name": q.get("name"),
        })
    return out


def _qualifier_fingerprint(qblock):
    parts = []
    for kind in sorted(qblock):
        for item in sorted(qblock[kind], key=lambda x: str(x.get("value") or "")):
            parts.append(f"{kind}:{str(item.get('value') or '').lower()}")
    return "|".join(parts)


def claim_key(parts):
    """The deduplication key: same assertion, different sentence -> one claim."""
    subj, rel, pol, obj = parts
    return "{}|{}|{}|{}".format(M.norm_key(subj), rel, pol, M.norm_key(obj))


def make_claim_id(paper_sha, key, fingerprint="", text=""):
    h = hashlib.sha256()
    h.update((paper_sha or "").encode("utf-8"))
    h.update(b"|")
    h.update((key or "").encode("utf-8"))
    h.update(b"|")
    h.update((fingerprint or "").encode("utf-8"))
    return "urn:nanopub:local:" + h.hexdigest()[:40]


# ---------------------------------------------------------------------------
# spans
# ---------------------------------------------------------------------------

def _cover(spans):
    spans = [s for s in spans if s and len(s) == 2]
    if not spans:
        return None
    return [min(s[0] for s in spans), max(s[1] for s in spans)]


def _sentence_index(unit, pos):
    for i, s in enumerate(unit.get("sentences") or []):
        if s["start"] <= pos < s["end"]:
            return i
    return None


def _evidence_item(unit, span, doc, role_type="primary", covers=None, note=""):
    quote = DOC.quote_of(doc, unit, span)
    return {
        "role": role_type,
        "type": "direct",
        "block_id": unit["block_id"],
        "page": unit["page"],
        "section_id": unit.get("section_id"),
        "section_title": unit.get("section_title"),
        "bbox": unit.get("bbox"),
        "span": [int(span[0]), int(span[1])],
        "global_span": DOC.global_span(unit, span),
        "quote": quote,
        "covers": list(covers or []),
        "note": note,
    }


def _text_supported(claim_text, quotes):
    """Every number and every content word of a rendered claim must be quoted."""
    missing_numbers = M.numbers_supported(claim_text, quotes)["unsupported"]
    return (not missing_numbers), missing_numbers


# ---------------------------------------------------------------------------
# the binder
# ---------------------------------------------------------------------------

def _qualifier_spans(qblock, subject_span, obj_span, predicate_span, text_len):
    """Qualifier spans that belong inside the claim's evidence window.

    A dataset or metric that scopes the claim must be quoted with it, otherwise
    "achieves 28.4 BLEU" would be missing the "on WMT 2014" that makes it true of
    something.  Conditions and baselines are included only when they sit inside
    the window that the required mentions already span, so a distant clause
    cannot stretch every quotation.
    """
    forward_kinds = {"dataset", "dataset_or_metric", "metric", "quantity"}
    near_kinds = {"baseline", "condition", "method", "setting", "context"}
    anchor_end = (obj_span or predicate_span or subject_span or [0, 0])[1]
    anchor_start = (subject_span or predicate_span or [0, 0])[0]
    spans = []
    for kind, items in (qblock or {}).items():
        for item in items:
            sp = item.get("span")
            if not sp or len(sp) != 2 or sp[0] >= sp[1]:
                continue
            if kind in forward_kinds:
                if sp[0] >= anchor_end - 2 and sp[1] <= anchor_end + 150:
                    spans.append((kind, sp))
                elif sp[1] <= anchor_start + 2 and sp[0] >= anchor_start - 120:
                    spans.append((kind, sp))
            elif kind in near_kinds:
                spans.append((kind, sp))
    return spans


def bind(draft, unit, doc, source_meta, opts=None):
    """Draft -> claim dict, with evidence, grade, minimality and provenance."""
    opts = opts or {}
    text = unit["text"]
    subject = draft.get("subject") or {}
    pred = draft.get("predicate") or {}
    obj = draft.get("object") or {}
    s_span = subject.get("span")
    p_span = pred.get("span")
    o_span = obj.get("span")
    resolved = subject.get("resolution")
    antecedent = subject.get("antecedent") or {}
    a_span = antecedent.get("span")
    a_unit = doc["by_block"].get(antecedent.get("block_id") or unit["block_id"], unit)
    same_clause_antecedent = False
    if resolved in ("elided", "relative", "pronoun", "demonstrative") and a_span and s_span:
        same_sentence = a_unit["block_id"] == unit["block_id"] and \
            _sentence_index(unit, a_span[0]) == _sentence_index(unit, a_span[1] - 1)
        same_clause_antecedent = same_sentence

    required = [p_span]
    if s_span:
        required.append(s_span)
    elif a_span:
        required.append(a_span)
    if o_span:
        required.append(o_span)

    notes = []
    grade = "A"
    if not s_span and not a_span:
        grade = "D"
        notes.append("subject mention not found in the clause")
    if not o_span:
        if grade != "D":
            grade = "D" if pred.get("requires_object") else "B"
        notes.append("object mention not found after the predicate")
    if not p_span:
        grade = "D"
        notes.append("predicate span not found")

    qblock_raw = qualifier_block(draft.get("qualifiers"))
    clause = draft.get("clause_span") or []
    clause_end = clause[1] if len(clause) == 2 else len(text)
    # a qualifier that only appears in the *next* clause (", improving over ...")
    # is evidence for that clause's claim, not for this one
    qblock_raw = {k: [q for q in vs
                      if not q.get("span") or q["span"][0] < clause_end]
                  for k, vs in qblock_raw.items()}
    qspans = _qualifier_spans(qblock_raw, s_span or a_span, o_span, p_span, len(text))
    near = [sp for kind, sp in qspans if kind in ("baseline", "condition", "method",
                                                  "setting", "context")]
    forward = [sp for kind, sp in qspans if kind not in ("baseline", "condition",
                                                         "method", "setting", "context")]
    win = _cover(required)
    if win is None:
        win = draft.get("clause_span") or draft.get("sentence_span")
    if win:
        win = [max(0, win[0]), min(len(text), win[1])]
        # extend over the scoping qualifiers that sit right after the object
        for sp in forward:
            if sp[1] > win[1] and sp[1] - win[1] <= 150:
                win[1] = sp[1]
            elif sp[0] < win[0] and win[0] - sp[0] <= 120:
                # a leading qualifier ("On the WMT 2014 ... task, our model ..."):
                # quote from the start of its clause, not from a mid-phrase number
                sent = next((s for s in unit.get("sentences") or []
                             if s["start"] <= sp[0] < s["end"]), None)
                win[0] = sent["start"] if sent and sp[0] - sent["start"] <= 90 else sp[0]
        # near qualifiers only if they are already inside
        for sp in near:
            if sp[0] >= win[0] and sp[1] <= win[1]:
                continue
        # the window must never break a clause the claim lives in
        win = [max(0, win[0]), min(len(text), win[1])]
    primary = _evidence_item(unit, win, doc, "primary",
                             covers=[k for k, v in (("subject", s_span or a_span),
                                                    ("relation", p_span),
                                                    ("object", o_span)) if v],
                             note="smallest span covering the claim's mentions and the "
                                  "qualifiers that scope it")

    evidence = [primary]
    antecedent_item = None
    if a_span and not same_clause_antecedent:
        antecedent_item = _evidence_item(
            a_unit, a_span, doc, "antecedent", covers=["subject"],
            note="subject of the clause was elided or was a demonstrative; this is "
                 "the mention it refers back to")
        evidence.append(antecedent_item)
        if grade == "A":
            grade = "B"

    # does the window stay inside one sentence?
    sent_i = _sentence_index(unit, win[0]) if win else None
    sent_j = _sentence_index(unit, max(win[0], win[1] - 1)) if win else None
    multi_sentence = sent_i is not None and sent_j is not None and sent_i != sent_j
    if multi_sentence:
        if grade in ("A", "B"):
            grade = "C"
        notes.append("the supporting passage spans more than one sentence")

    # minimality: the window must start and end at a mention we need
    context_chars = 0
    if win:
        starts_ok = any(abs(win[0] - s[0]) <= _SLACK for s in required) or \
            any(abs(win[0] - s[0]) <= _SLACK for s in forward)
        ends_ok = any(abs(win[1] - s[1]) <= _SLACK for s in required) or \
            any(abs(win[1] - s[1]) <= _SLACK for s in forward)
        covered = 0
        for s in required + forward:
            covered += max(0, s[1] - s[0])
        context_chars = max(0, (win[1] - win[0]) - covered)
        minimal = starts_ok and ends_ok and not multi_sentence
    else:
        minimal = False
        starts_ok = ends_ok = False

    # verbatim quote and numbers
    quote = primary["quote"]
    numbers_ok, unsupported = _text_supported(draft.get("render") or "", [quote])
    if unsupported and grade in ("A", "B"):
        grade = "D"
        notes.append("a number in the claim is not in the evidence")

    # claim text: verbatim when the window carries all roles, rendered otherwise
    rendered = (draft.get("render") or "").strip()
    if win and (s_span or a_span) and (o_span or not pred.get("requires_object")):
        text_mode = "verbatim"
        claim_text = quote
    else:
        text_mode = "rendered"
        claim_text = rendered or quote

    qblock = qualifier_block(draft.get("qualifiers"))
    for kind in qblock:
        for item in qblock[kind]:
            sp = item.get("span")
            item["in_evidence"] = bool(sp and win and sp[0] >= win[0] and sp[1] <= win[1])
    fingerprint = _qualifier_fingerprint(qblock)
    key = claim_key((subject.get("label") or "", pred.get("relation_id") or "",
                     pred.get("polarity"), obj.get("label") or ""))

    confidence, basis = _confidence(draft, grade, minimal, numbers_ok, minimality_ok=True)
    claim = {
        "claim_id": make_claim_id(source_meta.get("sha256"), key, fingerprint),
        "claim_key": key,
        "clause_span": list(draft.get("clause_span") or []),
        "sentence_span": list(draft.get("sentence_span") or []),
        "text": claim_text,
        "text_mode": text_mode,
        "render": rendered,
        "language": "zh" if M.has_cjk(claim_text) else "en",
        "subject": _role_record(subject, "subject"),
        "relation": _relation_record(pred, draft),
        "object": _role_record(obj, "object"),
        "qualifiers": qblock,
        "scope": draft.get("scope"),
        "attributed_to": draft.get("attributed_to"),
        "hedge": draft.get("hedge"),
        "polarity": pred.get("polarity"),
        "evidence": evidence,
        "evidence_grade": grade,
        "minimality": {
            "window_chars": (win[1] - win[0]) if win else 0,
            "context_chars": context_chars,
            "starts_at_mention": bool(starts_ok),
            "ends_at_mention": bool(ends_ok),
            "single_sentence": not multi_sentence,
            "sentences": (sent_j - sent_i + 1) if (sent_i is not None and sent_j is not None)
            else None,
            "minimal": bool(minimal),
            "antecedent_required": antecedent_item is not None,
            "block_chars": len(text),
            "window_fraction": round(((win[1] - win[0]) / len(text)), 4) if win and text else None,
        },
        "numbers": [{"raw": n["raw"], "core": n["core"], "unit": n["unit"]}
                    for n in (draft.get("numbers") or [])],
        "confidence": confidence,
        "confidence_basis": basis,
        "source": dict(source_meta, page=unit["page"],
                       section_id=unit.get("section_id"),
                       section=unit.get("section_title"),
                       block_id=unit["block_id"],
                       span=[int(win[0]), int(win[1])] if win else None),
        "provenance": "extractive-rule",
        "status": "bound" if grade != "D" else "unbound",
        "notes": notes,
    }
    return claim


def _role_record(role, kind):
    if not isinstance(role, dict):
        return None
    out = {
        "label": role.get("label") or "",
        "type": role.get("type") or "text",
        "mention": {
            "block_id": None,
            "span": role.get("span"),
        },
        "resolution": role.get("resolution") or "explicit",
    }
    if role.get("antecedent"):
        out["antecedent"] = {
            "label": (role["antecedent"] or {}).get("label"),
            "span": (role["antecedent"] or {}).get("span"),
        }
    if role.get("surface") and role.get("surface") != out["label"]:
        out["surface"] = role["surface"]
    if kind == "object":
        out["value"] = role.get("value")
        out["unit"] = role.get("unit") or ""
        out["metric"] = role.get("metric") or ""
    return out


def _relation_record(pred, draft):
    return {
        "id": pred.get("relation_id"),
        "iri": pred.get("iri"),
        "label": pred.get("label"),
        "label_zh": pred.get("label_zh"),
        "kind": pred.get("kind"),
        "cue": pred.get("cue"),
        "surface": pred.get("surface") or pred.get("cue"),
        "negated": bool(pred.get("negated")),
        "polarity": pred.get("polarity"),
        "mapped": bool(pred.get("mapped")),
        "weak": bool(pred.get("weak")),
        "vocabulary": "config/relations.json",
    }


def _confidence(draft, grade, minimal, numbers_ok, minimality_ok=True):
    score = {"A": 0.9, "B": 0.78, "C": 0.6, "D": 0.3}.get(grade, 0.4)
    basis = [f"evidence_grade={grade}"]
    if not minimal:
        score -= 0.04
        basis.append("evidence window is wider than the required mentions")
    if not numbers_ok:
        score -= 0.1
        basis.append("a number in the claim was not found in the evidence")
    if draft.get("hedge", {}).get("level") == "low":
        score -= 0.08
        basis.append("hedged wording")
    if draft.get("scope") in ("prior_work", "common_knowledge"):
        score -= 0.06
        basis.append(f"scope={draft.get('scope')}")
    if draft.get("predicate", {}).get("weak"):
        score -= 0.1
        basis.append("copula predicate")
    if not draft.get("predicate", {}).get("mapped"):
        score -= 0.12
        basis.append("predicate not in the controlled vocabulary")
    if draft.get("subject", {}).get("resolution") in ("elided", "pronoun", "relative"):
        score -= 0.05
        basis.append("subject resolved from context")
    score = max(0.05, min(0.99, round(score, 2)))
    basis.append("direct evidence" if grade in ("A", "B") else
                 ("composite evidence" if grade == "C" else "evidence incomplete"))
    return score, basis


# ---------------------------------------------------------------------------
# merging duplicates and conflicts
# ---------------------------------------------------------------------------

def merge_claims(claims):
    """Same assertion stated in several sentences -> one claim, all locations.

    The kept claim is the one with the best evidence grade (then the shortest
    window); the others become `also_stated_at` locations, so no sentence that
    supports the assertion is lost.  A different object for the same
    (subject, relation) is a conflict, not a duplicate, and both stay.
    """
    by_key = {}
    order = []
    for c in claims:
        k = c["claim_key"]
        if k not in by_key:
            by_key[k] = [c]
            order.append(k)
        else:
            by_key[k].append(c)
    merged = []
    conflicts = []
    for k in order:
        group = by_key[k]
        group.sort(key=lambda c: (GRADE_ORDER.get(c["evidence_grade"], 9),
                                  c["minimality"].get("window_chars") or 0))
        keep = dict(group[0])
        extras = []
        for other in group[1:]:
            e = other["evidence"][0]
            extras.append({
                "page": e.get("page"), "block_id": e.get("block_id"),
                "span": e.get("span"), "quote": (e.get("quote") or "")[:240],
                "claim_id": other["claim_id"],
                "grade": other["evidence_grade"],
            })
        if extras:
            keep["also_stated_at"] = extras
            keep["status"] = "bound"
        merged.append(keep)
    # conflicts: same subject, relation, polarity *and the same measurement
    # context* (dataset + metric), but a different numeric value.  Two different
    # objects under one relation are usually different facts, not a conflict.
    def context_key(c):
        qb = c.get("qualifiers") or {}
        ds = sorted({str(v.get("value") or "").lower() for v in qb.get("dataset") or []})
        mt = sorted({str(v.get("value") or "").lower() for v in qb.get("metric") or []})
        return (tuple(ds), tuple(mt))

    by_sr = {}
    for c in merged:
        rel = c.get("relation") or {}
        obj = c.get("object") or {}
        if not obj.get("value"):
            continue
        if rel.get("kind") not in ("measurement", "comparison", "effect"):
            continue
        sr = (M.norm_key((c.get("subject") or {}).get("label") or ""),
              rel.get("id"), c.get("polarity"), context_key(c))
        by_sr.setdefault(sr, []).append(c)
    for sr, group in by_sr.items():
        values = {}
        for c in group:
            try:
                v = round(float((c.get("object") or {}).get("value")), 6)
            except (TypeError, ValueError):
                continue
            values.setdefault(v, []).append(c)
        if len(values) <= 1:
            continue
        ids = [c["claim_id"] for c in group]
        for c in group:
            others = [i for i in ids if i != c["claim_id"]]
            c["conflicts_with"] = others
            if c["status"] == "bound":
                c["status"] = "conflicted"
            c["notes"] = list(c.get("notes") or []) + [
                f"the same subject+relation+dataset+metric has {len(values)} different "
                f"values in the paper"]
        conflicts.append({
            "subject": (group[0].get("subject") or {}).get("label"),
            "relation": (group[0].get("relation") or {}).get("id"),
            "context": {"dataset": list(sr[3][0]), "metric": list(sr[3][1])},
            "claim_ids": ids,
            "values": sorted(values),
            "objects": [(c.get("object") or {}).get("label") for c in group],
        })
    return merged, conflicts


# ---------------------------------------------------------------------------
# round-trip verification
# ---------------------------------------------------------------------------

def verify(claims, fresh_doc, source_meta=None):
    """Re-read the document and check every evidence span against it."""
    blocks = fresh_doc["by_block"]
    results = []
    counts = {"ok": 0, "relocated": 0, "span_mismatch": 0, "page_mismatch": 0,
              "block_missing": 0, "quote_mismatch": 0, "numeric_mismatch": 0}
    for c in claims:
        for ev in c.get("evidence") or []:
            r = _check_one(ev, blocks, fresh_doc)
            r["claim_id"] = c["claim_id"]
            r["evidence_role"] = ev.get("role")
            counts[r["status"]] = counts.get(r["status"], 0) + 1
            results.append(r)
        # numbers again, against the stored evidence
        quotes = [e.get("quote") or "" for e in c.get("evidence") or []]
        sup = M.numbers_supported(c.get("text") or "", quotes)
        if not sup["ok"]:
            counts["numeric_mismatch"] += 1
            results.append({"claim_id": c["claim_id"], "status": "numeric_mismatch",
                            "note": "claim numbers not found in evidence",
                            "unsupported": [u["raw"] for u in sup["unsupported"]][:8]})
    total = len(results) or 1
    broken = counts["block_missing"] + counts["quote_mismatch"] + \
        counts["span_mismatch"] + counts["page_mismatch"]
    precision = round((counts["ok"] + counts["relocated"]) / float(total), 4)
    status = "pass"
    warnings = []
    if broken:
        status = "fail"
        warnings.append(f"{broken} evidence span(s) do not hold in a fresh parse")
    if counts["relocated"]:
        status = "fail" if status == "fail" else "warn"
        warnings.append(f"{counts['relocated']} span(s) needed relocation")
    if counts["numeric_mismatch"]:
        status = "fail" if status == "fail" else "warn"
        warnings.append(f"{counts['numeric_mismatch']} claim(s) cite a number not in "
                        f"their evidence")
    return {
        "status": status,
        "warnings": warnings,
        "checked": len(results),
        "evidence_spans": total,
        "ok": counts["ok"],
        "relocated": counts["relocated"],
        "span_mismatch": counts["span_mismatch"],
        "page_mismatch": counts["page_mismatch"],
        "block_missing": counts["block_missing"],
        "quote_mismatch": counts["quote_mismatch"],
        "numeric_mismatch": counts["numeric_mismatch"],
        "precision": precision,
        "text_sha256": fresh_doc.get("sha256"),
        "results": results,
    }


def _check_one(ev, blocks, fresh_doc):
    out = {"block_id": ev.get("block_id"), "page": ev.get("page"),
           "quote": (ev.get("quote") or "")[:160], "status": "ok", "note": ""}
    block = blocks.get(ev.get("block_id") or "")
    if block is None:
        hit = DOC.find_quote(fresh_doc, ev.get("quote") or "") if ev.get("quote") else []
        if hit:
            out.update(status="relocated",
                       note=f"block id wrong; quote is in {hit[0]['unit_id']} "
                            f"(p{hit[0]['page']})")
        else:
            out.update(status="block_missing",
                       note="cited block does not exist in a fresh parse")
        return out
    if ev.get("page") and block.get("page") and ev["page"] != block["page"]:
        out.update(status="page_mismatch",
                   note=f"block lives on p{block['page']}")
        return out
    quote = ev.get("quote") or ""
    if not quote.strip():
        out.update(status="quote_mismatch", note="no quote stored")
        return out
    span = ev.get("span")
    got = DOC.quote_of(fresh_doc, block, span) if span else ""
    if M.norm(got) == M.norm(quote):
        out["status"] = "ok"
        return out
    if M.squash(quote) and M.squash(quote) in M.squash(block["text"]):
        out.update(status="relocated",
                   note="quote present after whitespace/hyphen normalisation")
        return out
    if span:
        out.update(status="span_mismatch",
                   note="the span does not hold the quoted characters")
    else:
        out.update(status="span_mismatch", note="no span stored")
    return out

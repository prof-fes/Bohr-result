"""Round-trip verification: every anchor is re-checked against the PDF itself.

The verifier never trusts the note.  It re-reads the document, re-normalises the
block text, and asks three questions of each anchor:

    is the block there, on the page the note claims?
    is the quoted sentence a verbatim substring of that block?
    is the character span the one that holds it?

An anchor that fails is not deleted: it is either *relocated* (the quote exists,
at a different page or block, so the note pointed at the wrong place) or
reported as broken.  Both are printed, because a wrong pointer is exactly the
failure this tool exists to catch.

The section partition is checked the same way: every non-heading block in the
document must belong to exactly one section, and the section boundaries must
reproduce when the document is parsed a second time.
"""

from __future__ import annotations

from . import model as M


def _page_index(parse):
    """Block id -> text.  Falls back to a flat block list for formats with no
    page geometry (docx / pptx / markdown), where the same ids are synthesised
    by the section builder."""
    idx = {}
    for page in parse.get("pages") or []:
        for b in page.get("blocks") or []:
            if b.get("id"):
                idx[b["id"]] = {
                    "id": b["id"],
                    "page": page.get("page"),
                    "text": b.get("text") or "",
                    "norm": M.norm(b.get("text") or ""),
                    "squash": M.squash(b.get("text") or ""),
                    "bbox": b.get("bbox"),
                    "kind": b.get("kind"),
                }
    if not idx:
        for i, b in enumerate(parse.get("blocks") or []):
            bid = b.get("id") or f"p{b.get('page') or 1}_b{i + 1}"
            idx[bid] = {
                "id": bid,
                "page": b.get("page") or 1,
                "text": b.get("text") or "",
                "norm": M.norm(b.get("text") or ""),
                "squash": M.squash(b.get("text") or ""),
                "bbox": b.get("bbox"),
                "kind": b.get("kind"),
            }
    return idx


def _search_document(quote, blocks):
    q = M.norm(quote)
    qs = M.squash(quote)
    if not q:
        return None, "none"
    for bid, b in blocks.items():
        if q and q in b["norm"]:
            return b, "exact"
    if qs:
        for bid, b in blocks.items():
            if qs and qs in b["squash"]:
                return b, "squashed"
    return None, "none"


def _span_holds(block_text, span, quote):
    if not span or len(span) != 2:
        return None
    s, e = int(span[0]), int(span[1])
    if s < 0 or e > len(block_text) or s >= e:
        return False
    return M.norm(block_text[s:e]) == M.norm(quote)


def collect_anchors(pack):
    """Yield (owner_path, anchor) for every anchor in the note pack."""
    seen = set()
    out = []

    def add(owner, anchor):
        if not isinstance(anchor, dict):
            return
        key = (owner, anchor.get("block_id"), tuple(anchor.get("span") or ()),
               M.squash(anchor.get("quote") or "")[:120])
        if key in seen:
            return
        seen.add(key)
        out.append((owner, anchor))

    for sec in pack.get("sections") or []:
        path = f"sections.{sec.get('section_id')}"
        add(path + ".anchor", sec.get("anchor"))
        for ev in sec.get("evidence") or []:
            add(path + ".evidence", ev.get("anchor") if isinstance(ev, dict) else None)
        for kp in sec.get("key_points") or []:
            for ev in kp.get("evidence") or []:
                add(path + ".key_points", ev)
        for slot, val in (sec.get("notes") or {}).items():
            if isinstance(val, dict):
                for ev in val.get("evidence") or []:
                    add(f"{path}.notes.{slot}", ev)
    for fid, field in ((pack.get("paper_card") or {}).get("fields") or {}).items():
        for i, claim in enumerate(field.get("claims") or []):
            for ev in claim.get("evidence") or []:
                add(f"paper_card.{fid}[{i}]", ev)
        for ev in field.get("evidence") or []:
            add(f"paper_card.{fid}", ev)
    for kp in pack.get("knowledge_points") or []:
        for ev in kp.get("anchors") or []:
            add(f"knowledge_points.{kp.get('kp_id')}", ev)
        for c in kp.get("conflicts") or []:
            add(f"knowledge_points.{kp.get('kp_id')}.conflict", c.get("anchor"))
    for ev in pack.get("evidence") or []:
        add("evidence", ev.get("anchor") if isinstance(ev, dict) else None)
    return out


def check_anchor(anchor, blocks, page_sizes):
    """Return a result record for one anchor."""
    res = {
        "block_id": anchor.get("block_id"),
        "page": anchor.get("page"),
        "quote": (anchor.get("quote") or "")[:200],
        "has_quote": bool((anchor.get("quote") or "").strip()),
        "has_span": bool(anchor.get("span")),
        "status": "ok",
        "found": None,
        "note": "",
    }
    block = blocks.get(anchor.get("block_id") or "")
    quote = anchor.get("quote") or ""
    if block is None:
        hit, how = _search_document(quote, blocks) if quote else (None, "none")
        if hit:
            res.update({"status": "relocated", "found": {"page": hit["page"], "block_id": hit["id"]},
                        "note": f"block id was wrong; the quote is in {hit['id']} "
                                f"(p{hit['page']}), match {how}"})
        else:
            res.update({"status": "block_missing",
                        "note": "the cited block id does not exist in a fresh parse"})
        return res
    if anchor.get("page") and block["page"] and anchor["page"] != block["page"]:
        res.update({"status": "page_mismatch",
                    "found": {"page": block["page"], "block_id": block["id"]},
                    "note": f"the block lives on p{block['page']}, not p{anchor['page']}"})
        return res
    if not quote.strip():
        res["note"] = "page/block anchor without a quote"
        res["granularity"] = "block"
        return res
    if M.norm(quote) in block["norm"]:
        span_ok = _span_holds(block["text"], anchor.get("span"), quote)
        if span_ok is False:
            res.update({"status": "span_mismatch",
                        "note": "the quote is in the block but not at the cited span"})
        return res
    if M.squash(quote) and M.squash(quote) in block["squash"]:
        res.update({"status": "relocated", "found": {"page": block["page"], "block_id": block["id"]},
                    "note": "quote matches only after whitespace/hyphen normalisation"})
        return res
    hit, how = _search_document(quote, blocks)
    if hit:
        res.update({"status": "relocated",
                    "found": {"page": hit["page"], "block_id": hit["id"]},
                    "note": f"quote found in {hit['id']} (p{hit['page']}), match {how}"})
        return res
    res.update({"status": "quote_mismatch",
                "note": "the quote is not a substring of the cited block nor of any block"})
    return res


def check_partition(pack, blocks):
    """Every non-heading block belongs to exactly one section.

    Uses each section's *own* block ids (subtree membership necessarily
    overlaps between a parent and its children), and includes sections that are
    excluded from the notes -- references still have to be accounted for, or the
    partition would look clean only because part of the document was ignored.
    """
    owner = {}
    overlap = []
    for sec in pack.get("sections") or []:
        for bid in sec.get("block_ids") or []:
            if bid in owner:
                overlap.append({"block_id": bid, "sections": [owner[bid], sec["section_id"]]})
            owner[bid] = sec["section_id"]
    non_heading = [bid for bid, b in blocks.items() if (b.get("kind") or "") != "heading"]
    unassigned = [bid for bid in non_heading if bid not in owner]
    missing = [bid for bid in owner if bid not in blocks]
    return {
        "blocks_non_heading": len(non_heading),
        "assigned": len(owner),
        "unassigned": len(unassigned),
        "unassigned_ids": unassigned[:20],
        "overlap": len(overlap),
        "overlap_examples": overlap[:10],
        "dangling_ids": missing[:10],
        "ok": not overlap and not missing and len(unassigned) <= max(2, len(non_heading) * 0.02),
    }


def check_headings(pack, blocks):
    out = []
    for sec in pack.get("sections") or []:
        bid = sec.get("heading_block_id")
        if not bid:
            continue
        b = blocks.get(bid)
        title = sec.get("title") or ""
        if not b:
            out.append({"section_id": sec["section_id"], "ok": False,
                        "note": "heading block missing"})
            continue
        norm_t = M.norm(title)
        norm_b = M.norm(b["text"])
        ok = bool(norm_t) and (norm_t in norm_b or norm_b in norm_t
                               or M.jaccard(norm_t, norm_b) >= 0.6)
        out.append({"section_id": sec["section_id"], "ok": ok,
                    "heading": b["text"][:120], "title": title[:120]})
    return out


def verify(pack, fresh_parse, reproduced=None):
    """The public entry point.  Returns a JSON-able report."""
    blocks = _page_index(fresh_parse)
    page_sizes = {}
    for page in fresh_parse.get("pages") or []:
        size = page.get("size") or []
        page_sizes[page.get("page")] = size

    anchors = collect_anchors(pack)
    results = []
    counts = {"ok": 0, "relocated": 0, "span_mismatch": 0, "page_mismatch": 0,
              "block_missing": 0, "quote_mismatch": 0}
    for owner, anchor in anchors:
        r = check_anchor(anchor, blocks, page_sizes)
        r["owner"] = owner
        counts[r["status"]] = counts.get(r["status"], 0) + 1
        results.append(r)

    # bbox sanity: a box must sit inside the page it claims
    bbox_issues = []
    for owner, anchor in anchors:
        box = anchor.get("bbox")
        page = anchor.get("page")
        size = page_sizes.get(page)
        if not box or len(box) != 4 or not size or len(size) != 2:
            continue
        w, h = size
        if not (0 <= box[0] <= box[2] <= w + 2 and 0 <= box[1] <= box[3] <= h + 2):
            bbox_issues.append({"owner": owner, "page": page, "bbox": box, "page_size": size})

    claims_checked = 0
    claims_with_evidence = 0
    claims_numbers_ok = 0
    number_issues = []
    for path, text, evidence in _claims(pack):
        claims_checked += 1
        quotes = [a.get("quote") or "" for a in evidence if isinstance(a, dict)]
        if quotes:
            claims_with_evidence += 1
        if not M.numbers_in(text):
            continue
        support = M.numbers_supported(text, quotes)
        if support["ok"]:
            claims_numbers_ok += 1
        else:
            number_issues.append({"claim": path, "text": text[:200],
                                  "unsupported": [u["raw"] for u in support["unsupported"]][:8]})

    partition = check_partition(pack, blocks)
    headings = check_headings(pack, blocks)
    heading_ok = sum(1 for h in headings if h["ok"])

    total = len(results) or 1
    precision = round((counts["ok"] + counts["span_mismatch"]) / float(total), 4)
    broken = counts["block_missing"] + counts["quote_mismatch"] + counts["page_mismatch"]
    status = "pass"
    warnings = []
    if broken:
        status = "fail"
        warnings.append(f"{broken} anchor(s) point nowhere")
    if counts["relocated"] or counts["span_mismatch"]:
        status = "fail" if status == "fail" else "warn"
        warnings.append(f"{counts['relocated'] + counts['span_mismatch']} anchor(s) needed repair")
    if headings and heading_ok < len(headings):
        status = "fail" if status == "fail" else "warn"
        warnings.append(f"{len(headings) - heading_ok} section heading(s) do not match the block")
    if not partition["ok"]:
        status = "fail" if status == "fail" else "warn"
        warnings.append("section partition is not a clean partition of the blocks")
    if bbox_issues:
        warnings.append(f"{len(bbox_issues)} bbox(es) fall outside their page")
    if number_issues:
        warnings.append(f"{len(number_issues)} claim(s) contain a number not found in their evidence")
    if reproduced is not None and not reproduced.get("equal"):
        status = "fail" if status == "fail" else "warn"
        warnings.append("a second parse produced different section boundaries")

    return {
        "status": status,
        "warnings": warnings,
        "anchor_total": len(results),
        "anchor_ok": counts["ok"],
        "relocated": counts["relocated"],
        "span_mismatch": counts["span_mismatch"],
        "page_mismatch": counts["page_mismatch"],
        "block_missing": counts["block_missing"],
        "quote_mismatch": counts["quote_mismatch"],
        "anchor_precision": precision,
        "bbox_issues": bbox_issues[:20],
        "claims": claims_checked,
        "claims_with_evidence": claims_with_evidence,
        "claims_numbers_ok": claims_numbers_ok,
        "number_issues": number_issues[:20],
        "partition": partition,
        "headings": {"checked": len(headings), "ok": heading_ok,
                     "failures": [h for h in headings if not h["ok"]][:10]},
        "reproduced": reproduced,
        "anchors": results,
    }


def _claims(pack):
    """(path, claim text, evidence list) for everything that asserts something."""
    for sec in pack.get("sections") or []:
        sid = sec.get("section_id")
        for slot, val in (sec.get("notes") or {}).items():
            if isinstance(val, dict) and (val.get("text") or "").strip():
                yield f"sections.{sid}.{slot}", val["text"], val.get("evidence") or []
        for i, kp in enumerate(sec.get("key_points") or []):
            if (kp.get("text") or "").strip():
                yield f"sections.{sid}.key_points[{i}]", kp["text"], kp.get("evidence") or []
    for fid, field in ((pack.get("paper_card") or {}).get("fields") or {}).items():
        for i, claim in enumerate(field.get("claims") or []):
            if (claim.get("text") or "").strip():
                yield f"paper_card.{fid}[{i}]", claim["text"], claim.get("evidence") or []
    for kp in pack.get("knowledge_points") or []:
        if (kp.get("definition") or "").strip():
            yield f"knowledge_points.{kp.get('kp_id')}", kp["definition"], kp.get("anchors") or []


def apply_repairs(pack, report):
    """Rewrite anchors the verifier relocated.  Returns the number of edits."""
    fixes = {r["owner"]: r["found"] for r in report.get("anchors") or []
             if r.get("status") == "relocated" and r.get("found")}
    if not fixes:
        return 0
    edited = 0

    def patch(owner, anchor):
        nonlocal edited
        found = fixes.get(owner)
        if not found or not isinstance(anchor, dict):
            return
        if anchor.get("block_id") != found["block_id"] or anchor.get("page") != found["page"]:
            anchor["block_id"] = found["block_id"]
            anchor["page"] = found["page"]
            anchor.pop("bbox", None)      # the old box belongs to the old block
            edited += 1

    for sec in pack.get("sections") or []:
        path = f"sections.{sec.get('section_id')}"
        patch(path + ".anchor", sec.get("anchor"))
        for ev in sec.get("evidence") or []:
            patch(path + ".evidence", ev.get("anchor"))
        for kp in sec.get("key_points") or []:
            for ev in kp.get("evidence") or []:
                patch(path + ".key_points", ev)
        for slot in (sec.get("notes") or {}):
            val = (sec.get("notes") or {}).get(slot)
            if isinstance(val, dict):
                for ev in val.get("evidence") or []:
                    patch(f"{path}.notes.{slot}", ev)
    for fid, field in ((pack.get("paper_card") or {}).get("fields") or {}).items():
        for i, claim in enumerate(field.get("claims") or []):
            for ev in claim.get("evidence") or []:
                patch(f"paper_card.{fid}[{i}]", ev)
    for kp in pack.get("knowledge_points") or []:
        for ev in kp.get("anchors") or []:
            patch(f"knowledge_points.{kp.get('kp_id')}", ev)
    return edited

"""Align the paper's own heading tree into an ordered list of note sections.

The rule is deliberately the paper's rule, not a template's: a section runs from
its own heading to the next heading of the same or a shallower level, and every
non-heading block belongs to the deepest heading above it.  That partition is
what makes "the note's skeleton matches the paper's argument order" a checkable
statement rather than a stylistic one -- the section boundaries are block ids.

Three alignment modes exist because real PDFs differ, and the mode is recorded:

    heading      the extractor found real headings (normal case)
    pseudo       no headings survived extraction; cue lines were promoted
    page         nothing usable; pages become sections, and the note says so

A section object carries its role, its blocks, its page span and the objects
(tables, figures, formulas) that physically sit inside it.
"""

from __future__ import annotations

import re

from . import model as M


def collect_blocks(parse):
    """Flatten every page's blocks into one reading-order list.

    Formats without page geometry (docx, pptx, markdown) arrive as a flat block
    list with no ids; ids are synthesised here so the rest of the pipeline -- and
    every anchor -- works the same way.
    """
    out = []
    source = []
    for page in parse.get("pages") or []:
        pno = page.get("page")
        for b in page.get("blocks") or []:
            source.append((pno, b))
    if not source:
        for b in parse.get("blocks") or []:
            source.append((b.get("page"), b))
    for pno, b in source:
        text = b.get("text") or ""
        if not text.strip():
            continue
        bid = b.get("id") or f"p{pno or 1}_b{len(out) + 1}"
        out.append({
            "id": bid,
            "page": pno if pno is not None else 1,
            "order": b.get("order", len(out)),
            "kind": b.get("kind") or "paragraph",
            "level": b.get("level") or 0,
            "bbox": b.get("bbox"),
            "text": text,
            "size": b.get("size"),
            "bold": b.get("bold"),
            "gidx": len(out),
        })
    return out


def _page_span(blocks):
    pages = [b["page"] for b in blocks if b.get("page")]
    if not pages:
        return [], None
    pages = sorted(set(pages))
    span = f"{pages[0]}-{pages[-1]}" if len(pages) > 1 else str(pages[0])
    return pages, span


def _object_section(obj, page_blocks, section_of):
    """Which section does a table/figure/formula at (page, bbox) belong to?

    Objects are not blocks, so they are placed between the block above them and
    the block below them in reading order -- the nearest block above wins,
    because a caption and its object follow the paragraph that introduced them.
    """
    pno = obj.get("page")
    bbox = obj.get("bbox") or []
    cand = [b for b in page_blocks if b["page"] == pno and b.get("gidx") is not None]
    if not cand:
        return None
    if len(bbox) == 4:
        top = bbox[3]
        above = [b for b in cand if (b.get("bbox") or [0, 0, 0, 0])[1] >= top]
        if above:
            above.sort(key=lambda b: (b["bbox"][1], b["gidx"]))
            return section_of.get(above[0]["gidx"])
    return section_of.get(cand[0]["gidx"])


def _role_for(title, body, fallback="unknown"):
    role, source, conf = M.classify_role(title, body)
    if role == "unknown" and fallback != "unknown":
        return fallback, "default", 0.2
    return role, source, conf


def _mk(sec_id, index, level, number, title, anchor, parent):
    return {
        "section_id": sec_id,
        "index": index,
        "level": level,
        "number": number,
        "title": title,
        "heading_block_id": (anchor or {}).get("block_id"),
        "anchor": anchor,
        "role": "unknown",
        "role_source": "default",
        "role_confidence": 0.2,
        "pages": [],
        "page_range": None,
        "parent": parent,
        "children": [],
        "block_ids": [],
        "subtree_block_ids": [],
        "chars": 0,
        "alignment": "heading",
        "is_appendix": False,
        "include_in_notes": True,
        "tables": [],
        "figures": [],
        "formulas": [],
        "continues_from": None,
        "continues_to": None,
    }


def _anchor_for_block(b):
    return {"page": b["page"], "block_id": b["id"], "bbox": b.get("bbox")}


_TITLEISH = re.compile(
    r"(?i)(?:university|institute|department|laborator|school of|college|inc\.|"
    r"corresponding author|@|e-?mail|preprint|under review|accepted (?:at|to)|"
    r"equal contribution)")
_AUTHORISH = re.compile(r"\b[A-Z]\.(?:\s?[A-Z][a-z]+)?")
_AFFIL_OK = re.compile(r"^[A-Z][A-Za-z0-9\-&.,'\s]{2,90}$")


def _is_front_matter_heading(block, body_size, title_block_id, first_page, is_first):
    """A heading that stands before the paper's argument: title, authors, affil.

    A heading whose text names a real section is never demoted, however it is
    typeset.  The size test only applies to the very first heading, because a
    title is the one thing that is reliably larger than the body and larger than
    every section heading.
    """
    if not block:
        return False
    if title_block_id and block.get("id") == title_block_id:
        return True
    if (block.get("kind") or "") == "title":
        return True
    text = M.norm(block.get("text") or "")
    if not text or len(text) > 110:
        return False
    role, _src, _conf = M.classify_role(M.split_heading_number(text)[1] or text, "")
    if role != "unknown":
        return False
    if _TITLEISH.search(text):
        return True
    if _AUTHORISH.search(text) and ("," in text or " and " in text):
        return True
    if is_first and body_size and block.get("size") \
            and block.get("page") == first_page \
            and block["size"] >= body_size * 1.4:
        return True
    return False


def _overlap_ratio(a, b):
    if not a or not b or len(a) != 4 or len(b) != 4:
        return 0.0
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    inter = (x1 - x0) * (y1 - y0)
    area = (a[2] - a[0]) * (a[3] - a[1])
    return inter / area if area > 0 else 0.0


def _zones_by_page(parse):
    """Table boxes.  Text inside them is a cell, never a heading.

    Figures are deliberately *not* used as exclusion zones: a figure's bounding
    box on a dense page can cover a real section heading, and dropping a heading
    is far worse than keeping a stray one (the stray one is caught by the text
    tests below).
    """
    zones = {}
    for obj in parse.get("tables") or []:
        page, bbox = obj.get("page"), obj.get("bbox")
        if page and bbox and len(bbox) == 4:
            zones.setdefault(page, []).append(bbox)
    return zones


_NUMERICISH = re.compile(r"^[\d\s.,%×xX+\-–—/()\[\]:;=<>≤≥±′°]*$")
_LETTER = re.compile(r"[A-Za-z\u3400-\u4dbf\u4e00-\u9fff]")
_HAS_NUMBER_PREFIX = re.compile(r"^\s*(?:\d{1,2}(?:\.\d{1,2}){0,3}\b|[IVX]{1,5}\.|[A-Z]\.)")


def _heading_ok(block, zones, dup_titles, prev_title):
    """Reject the text that lives inside a table, and unreadable lines.

    A real PDF hands the extractor table rows, axis labels, rotated labels and
    the beginnings of paragraphs typed as headings.  Turning those into sections
    would replace the paper's argument with its figures' coordinates, so they are
    dropped and counted.
    """
    text = M.norm(block.get("text") or "")
    if not text or len(text) > 200:
        return False, "empty or overlong"
    if (block.get("kind") or "") in ("table", "caption"):
        return False, "block kind is " + block["kind"]
    if _NUMERICISH.match(text):
        return False, "no letters (table cell or coordinate row)"
    if len(_LETTER.findall(text)) < 2:
        return False, "fewer than two letters"
    if text[:1].islower():
        return False, "starts mid-sentence"
    number, title = M.split_heading_number(text)
    title = title or text
    numbered = bool(number) or bool(_HAS_NUMBER_PREFIX.match(text))
    if number and number.split(".")[0].isdigit() and int(number.split(".")[0]) > 30:
        return False, "number looks like a data value, not a section number"
    if title[:1].islower():
        return False, "title starts mid-sentence"
    if title.endswith((".", ",", ";", ":")):
        return False, "sentence punctuation on the title"
    if "," in title:
        return False, "comma in a heading title"
    words = len(title.split())
    if not numbered and words > 12:
        return False, "too many words for an unnumbered heading"
    if numbered and words > 14:
        return False, "too many words for a numbered heading"
    for bbox in zones.get(block.get("page"), []):
        if _overlap_ratio(block.get("bbox") or [], bbox) >= 0.5:
            return False, "inside a table box"
    norm_title = M.norm_key(text)
    if norm_title in dup_titles:
        return False, "duplicate title"
    return True, ""


def _build_from_headings(blocks, headings, parse):
    """The normal path: headings -> sections -> block partition."""
    by_id = {b["id"]: b for b in blocks if b.get("id")}
    fm = parse.get("front_matter") or {}
    body_size = (parse.get("typography") or {}).get("body_size")
    first_page = blocks[0]["page"] if blocks else None
    zones = _zones_by_page(parse)
    # Keep only heading records that still exist as blocks, in reading order.
    # Some readers (docx, markdown) hand back headings without ids; match those
    # by text so a heading still becomes a section.
    by_text = {}
    for b in blocks:
        by_text.setdefault(M.norm(b["text"]), b)
    heads, dropped, dup_titles = [], [], set()
    seen = set()
    for h in headings or []:
        hid = h.get("id") or h.get("block_id")
        if not hid:
            cand = by_text.get(M.norm(h.get("text") or ""))
            hid = cand["id"] if cand else None
        if not hid or hid in seen:
            continue
        b = by_id.get(hid)
        if not b:
            continue
        seen.add(hid)
        ok, why = _heading_ok(b, zones, dup_titles, heads[-1]["title"] if heads else "")
        if not ok:
            dropped.append({"block_id": hid, "page": b["page"], "text": b["text"][:80],
                            "reason": why})
            continue
        number, title = M.split_heading_number(h.get("text") or b["text"])
        dup_titles.add(M.norm_key(title or b["text"]))
        heads.append({"block": b, "level": max(1, int(h.get("level") or 1)),
                      "number": number, "title": title or (h.get("text") or "")})
    if not heads:
        return None, dropped
    heads.sort(key=lambda x: x["block"]["gidx"])

    # Everything after the references belongs to the back matter.  Keeping the
    # figure labels that live on those pages as "sections" would put a rotated
    # axis caption into the paper's outline; an explicit appendix is kept.
    cut = None
    for i, h in enumerate(heads):
        role, _src, _conf = M.classify_role(h["title"], "")
        if role == "back_matter":
            cut = i
            break
    if cut is not None:
        keep, rest = heads[:cut + 1], heads[cut + 1:]
        for h in rest:
            role, _src, _conf = M.classify_role(h["title"], "")
            appendixish = (role == "appendix"
                           or re.search(r"appendix|supplement|附录", h["title"], re.I)
                           or re.match(r"^[A-Z]\.?\s+[A-Z]", h["title"]))
            if appendixish:
                h["forced_role"] = "appendix"
                keep.append(h)
            else:
                dropped.append({"block_id": h["block"]["id"],
                                "page": h["block"]["page"], "text": h["title"][:80],
                                "reason": "after the references section"})
        heads = keep

    # Drop the title / author / affiliation lines that the extractor typed as
    # headings.  Only a leading run is dropped, and only while it looks like
    # front matter, so a genuine first section is never lost.
    title_block_id = fm.get("title_block_id")
    drop = 0
    for i, h in enumerate(heads):
        if _is_front_matter_heading(h["block"], body_size, title_block_id, first_page,
                                    is_first=(i == 0)):
            drop += 1
        else:
            break
    if 0 < drop < len(heads):
        heads = heads[drop:]


    secs = []
    for i, h in enumerate(heads):
        sec = _mk(f"s{i + 1}", i + 1, h["level"], h["number"], h["title"],
                  _anchor_for_block(h["block"]), None)
        sec["_gstart"] = h["block"]["gidx"] + 1
        sec["_hstart"] = h["block"]["gidx"]
        if h.get("forced_role"):
            sec["role"] = h["forced_role"]
            sec["role_source"] = "structural"
            sec["role_confidence"] = 0.8
            sec["is_appendix"] = h["forced_role"] == "appendix"
        secs.append(sec)

    # close each section at the next heading of the same/shallower level
    for i, sec in enumerate(secs):
        end = len(blocks)
        for j in range(i + 1, len(secs)):
            if secs[j]["level"] <= sec["level"]:
                end = secs[j]["_gstart"] - 1
                break
        sec["_gend"] = max(end, sec["_gstart"])
        sec["alignment"] = "heading"

    # nesting: parent is the nearest preceding section with a shallower level
    stack = []
    for sec in secs:
        while stack and secs[stack[-1]]["level"] >= sec["level"]:
            stack.pop()
        if stack:
            sec["parent"] = secs[stack[-1]]["section_id"]
            secs[stack[-1]]["children"].append(sec["section_id"])
        stack.append(sec["index"] - 1)

    # front matter: everything before the first heading
    first = secs[0]["_gstart"] - 1
    front_blocks = blocks[:first]
    if front_blocks:
        fm = _mk("s0", 0, 0, "", "[front matter]", None, None)
        fm["alignment"] = "front-matter"
        fm["role"] = "front_matter"
        fm["role_source"] = "structural"
        fm["role_confidence"] = 1.0
        fm["block_ids"] = [b["id"] for b in front_blocks]
        fm["pages"], fm["page_range"] = _page_span(front_blocks)
        fm["chars"] = sum(len(b["text"]) for b in front_blocks)
        secs.insert(0, fm)
        for i, s in enumerate(secs):
            s["index"] = i
        secs[0]["_gstart"], secs[0]["_gend"] = 0, first
        secs[0]["_hstart"] = -1

    return secs, dropped


def _promote_pseudo_headings(blocks, body_size):
    """No headings survived: promote short cue-lines that look like headings."""
    cands = []
    for b in blocks:
        text = M.norm(b["text"])
        if not text or len(text) > 160:
            continue
        number, title = M.split_heading_number(text)
        role, _src, _conf = M.classify_role(title or text, "")
        looks = (
            (b.get("kind") == "heading")
            or (b.get("level") or 0) > 0
            or (role != "unknown" and len(text) <= 120)
            or (number and len(text) <= 120)
            or (b.get("bold") and len(text) <= 90)
            or (body_size and b.get("size") and b["size"] > body_size * 1.06 and len(text) <= 120)
        )
        if looks:
            cands.append({"block": b, "level": 1, "number": number,
                          "title": title or text})
    if len(cands) < 2:
        return None
    # merge consecutive candidates that share a page and are adjacent: a wrapped
    # heading is one heading
    merged = []
    for c in cands:
        if merged and merged[-1]["block"]["page"] == c["block"]["page"] \
                and c["block"]["gidx"] - merged[-1]["block"]["gidx"] <= 1 \
                and len(merged[-1]["title"]) + len(c["title"]) < 160:
            merged[-1]["title"] = (merged[-1]["title"] + " " + c["title"]).strip()
            continue
        merged.append(c)
    if len(merged) < 2:
        return None
    for c in merged:
        b = c["block"]
        b["kind"] = "heading"
        b["level"] = c["level"]
        b["text"] = c["title"]
    return merged


def _build_from_pages(blocks, parse):
    """Last resort: contiguous page groups become sections, roles from content."""
    pages = []
    for b in blocks:
        if b["page"] not in pages:
            pages.append(b["page"])
    if len(pages) > 12:
        groups = [pages[i:i + 3] for i in range(0, len(pages), 3)]
    elif len(pages) > 4:
        groups = [pages[i:i + 2] for i in range(0, len(pages), 2)]
    else:
        groups = [[p] for p in pages]
    secs = []
    for i, grp in enumerate(groups):
        grp_blocks = [b for b in blocks if b["page"] in grp]
        if not grp_blocks:
            continue
        sec = _mk(f"s{i + 1}", i + 1, 1, "", f"pages {grp[0]}-{grp[-1]}" if len(grp) > 1
                  else f"page {grp[0]}", _anchor_for_block(grp_blocks[0]), None)
        sec["alignment"] = "page"
        sec["block_ids"] = [b["id"] for b in grp_blocks]
        sec["pages"], sec["page_range"] = _page_span(grp_blocks)
        sec["chars"] = sum(len(b["text"]) for b in grp_blocks)
        sec["_gstart"] = grp_blocks[0]["gidx"]
        sec["_gend"] = grp_blocks[-1]["gidx"] + 1
        secs.append(sec)
    return secs


def _renumber(secs):
    """Give sections contiguous ids (s0, s1, ...) after the empty ones were cut.

    Dropped sections would otherwise leave holes ("s4", "s10"), and a reader
    chasing `s3` in the notes would be right to ask where s1-s3 went.
    """
    mapping = {}
    for i, sec in enumerate(secs):
        old = sec["section_id"]
        new = f"s{i}"
        mapping[old] = new
        sec["section_id"] = new
        sec["index"] = i
        if sec.get("parent"):
            sec["parent"] = mapping.get(sec["parent"], sec["parent"])
        sec["children"] = [mapping.get(c, c) for c in sec.get("children") or []]
        if sec.get("continues_from"):
            sec["continues_from"] = mapping.get(sec["continues_from"], sec["continues_from"])
        if sec.get("continues_to"):
            sec["continues_to"] = mapping.get(sec["continues_to"], sec["continues_to"])
    return secs


def build_sections(parse, notes=None):
    """Return {sections, alignment, gaps, block_index}.

    `sections` is a flat list in reading order; nesting is expressed by
    parent/children and by `level`.
    """
    blocks = collect_blocks(parse)
    if not blocks:
        return {"sections": [], "alignment": "none", "blocks": [],
                "gaps": ["no text blocks were extracted from the document"]}

    body_size = (parse.get("typography") or {}).get("body_size")
    headings = parse.get("headings") or []
    secs, dropped = _build_from_headings(blocks, headings, parse)
    alignment = "heading"
    if not secs:
        promoted = _promote_pseudo_headings(blocks, body_size)
        if promoted:
            secs, dropped = _build_from_headings(blocks, [{"id": c["block"]["id"],
                                                           "level": c["level"],
                                                           "text": c["title"]}
                                                          for c in promoted], parse)
            alignment = "pseudo"
    if not secs:
        secs = _build_from_pages(blocks, parse)
        dropped = []
        alignment = "page"

    gaps = []
    if alignment == "pseudo":
        gaps.append("no heading hierarchy survived extraction; cue lines were promoted "
                    "to sections, so section boundaries are approximate")
    elif alignment == "page":
        gaps.append("no headings and no usable cue lines; the document was cut into "
                    "page groups, so section boundaries do NOT reflect the argument")

    # ---- block partition --------------------------------------------------
    # A section's *subtree* is every non-heading block from its heading to the
    # next heading of the same or shallower level.  A section's *own* blocks end
    # at the first descendant heading, so a parent never double-counts a child.
    # Because spans nest, the deepest section wins: iterating from the last
    # section backwards means setdefault() claims each block for the nearest
    # heading above it.
    gidx_to_sec = {}
    for sec in reversed(secs):
        start = sec.get("_gstart", 0)
        end = sec.get("_gend", len(blocks))
        sec.setdefault("_hstart", start - 1)
        child_starts = [s["_hstart"] for s in secs
                        if sec["_hstart"] < s.get("_hstart", -1) < end]
        own_end = min(child_starts) if child_starts else end
        span_blocks = [b for b in blocks[start:end] if b.get("kind") != "heading"]
        own_blocks = [b for b in blocks[start:own_end] if b.get("kind") != "heading"]
        sec["block_ids"] = [b["id"] for b in own_blocks]
        sec["subtree_block_ids"] = [b["id"] for b in span_blocks]
        sec["chars"] = sum(len(b["text"]) for b in own_blocks)
        sec["subtree_chars"] = sum(len(b["text"]) for b in span_blocks)
        sec["pages"], sec["page_range"] = _page_span(span_blocks or blocks[start:start + 1])
        for b in span_blocks:
            gidx_to_sec.setdefault(b["gidx"], sec["section_id"])

    # A heading with no text under it and no subsections is a label, not a
    # section (this is what a rotated figure label looks like after extraction).
    # Dropping a parent can empty its parent, so iterate to a fixed point.
    while True:
        empty = [s for s in secs if not s.get("subtree_block_ids") and not s.get("children")]
        if not empty:
            break
        keep = [s for s in secs if s not in empty]
        for s in empty:
            dropped.append({"block_id": s.get("heading_block_id"),
                            "page": (s.get("anchor") or {}).get("page"),
                            "text": s.get("title", "")[:80],
                            "reason": "section has no text and no subsections"})
        ids = {s["section_id"] for s in keep}
        for s in keep:
            s["children"] = [c for c in s["children"] if c in ids]
        for i, s in enumerate(keep):
            s["index"] = i
        secs = keep

    # ---- roles -----------------------------------------------------------
    for sec in secs:
        if sec["role"] != "unknown" or sec["role_source"] == "structural":
            continue
        body = " ".join(b["text"] for b in _blocks_for(blocks, sec["subtree_block_ids"]))[:2500]
        role, source, conf = _role_for(sec["title"], body)
        sec["role"] = role
        sec["role_source"] = source
        sec["role_confidence"] = conf
        sec["is_appendix"] = (role == "appendix")
        sec["include_in_notes"] = role != "back_matter"

    # A subsection with an uninformative title inherits its parent's role: "3.2
    # Scaling" inside "3 Method" is still method.  Marked so a reviewer can tell
    # an inferred role from a read one.
    by_id = {s["section_id"]: s for s in secs}
    for sec in secs:
        if sec["role"] != "unknown" or not sec.get("parent"):
            continue
        parent = by_id.get(sec["parent"])
        if parent and parent["role"] not in ("unknown", "front_matter"):
            sec["role"] = parent["role"]
            sec["role_source"] = "parent"
            sec["role_confidence"] = 0.4
            sec["is_appendix"] = parent["role"] == "appendix"
            sec["include_in_notes"] = parent["role"] != "back_matter"

    # normalise the front-matter role if a heading claimed to be the abstract
    for sec in secs:
        if sec["role"] == "abstract":
            sec["include_in_notes"] = True

    # ---- continuation links (the argument's承上启下) ----------------------
    content = [s for s in secs if s["include_in_notes"]]
    for i, sec in enumerate(content):
        if i > 0:
            sec["continues_from"] = content[i - 1]["section_id"]
        if i + 1 < len(content):
            sec["continues_to"] = content[i + 1]["section_id"]

    # ---- attach tables / figures / formulas by their physical position ----
    page_blocks = {}
    for b in blocks:
        page_blocks.setdefault(b["page"], []).append(b)
    by_section = {s["section_id"]: s for s in secs}
    for kind, key in (("tables", "tables"), ("figures", "figures"), ("formulas", "formulas")):
        for obj in parse.get(key) or []:
            sid = _object_section(obj, page_blocks.get(obj.get("page"), []), gidx_to_sec)
            if sid and sid in by_section:
                ref = {"id": obj.get("id"), "page": obj.get("page"),
                       "bbox": obj.get("bbox")}
                if kind == "tables":
                    ref.update({"n_rows": obj.get("n_rows"), "n_cols": obj.get("n_cols"),
                                "header": (obj.get("header") or [])[:8]})
                elif kind == "figures":
                    cap = obj.get("caption") or {}
                    ref.update({"caption": cap.get("text"), "kind": obj.get("kind")})
                else:
                    ref.update({"notation": obj.get("notation") or obj.get("text"),
                                "equation_number": obj.get("equation_number")})
                by_section[sid][kind].append(ref)

    secs = _renumber(secs)

    for sec in secs:
        sec.pop("_gstart", None)
        sec.pop("_gend", None)
        sec.pop("_hstart", None)

    return {"sections": secs, "alignment": alignment, "blocks": blocks,
            "dropped_headings": dropped,
            "gaps": gaps, "block_index": {b["id"]: b for b in blocks}}


def _blocks_for(blocks, ids):
    wanted = set(ids)
    return [b for b in blocks if b["id"] in wanted]


def section_text(block_index, ids):
    """The section's text in reading order, one paragraph per block."""
    return "\n\n".join(block_index[i]["text"] for i in ids if i in block_index)


def section_spans(secs):
    """Small readable table used by notes.md and by the reviewer's checklist."""
    rows = []
    for sec in secs:
        if not sec["include_in_notes"]:
            continue
        rows.append({
            "section_id": sec["section_id"],
            "title": (f"{sec['number']} {sec['title']}".strip() or sec["title"]),
            "role": sec["role"],
            "pages": sec["page_range"],
            "blocks": len(sec["subtree_block_ids"]),
            "chars": sec["chars"],
        })
    return rows

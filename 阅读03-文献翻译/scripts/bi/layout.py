"""From positioned lines (or a text flow) to addressable paragraphs.

The output of this module is the unit list: one entry per paragraph, in reading
order, each with a stable id, its page span, its section path, its kind and the
verbatim source text. Ids never depend on extraction luck: they are assigned in
reading order after segmentation, and segmentation decisions are recorded in the
unit (`joins`) so a reviewer can see where two pages were welded together.

Deliberate policy: reference lists, author blocks, affiliations and display
formulas are segmented but NOT translated by default (`TRANSLATE_KINDS`). That
is a decision, not an omission, and `--translate-references` reverses it.
"""

from __future__ import annotations

import re
import statistics

from . import base

TRANSLATE_KINDS = {"title", "heading", "abstract", "body", "list", "caption", "table", "formula"}

_HEADING_NUMBER_RE = re.compile(
    r"^\s*(?:(?P<num>(?:\d{1,2}(?:\.\d{1,2}){0,3})\.?)|(?P<roman>[IVX]{1,5}\.))\s+(?P<rest>\S.*)$")
_KNOWN_HEADINGS = {
    "abstract", "introduction", "related work", "background", "method", "methods",
    "methodology", "approach", "experiments", "experimental setup", "results",
    "results and discussion", "discussion", "conclusion", "conclusions",
    "future work", "limitations", "references", "bibliography",
    "acknowledgements", "acknowledgments", "appendix", "supplementary material",
    "materials and methods", "analysis", "evaluation", "setup",
}
_ABSTRACT_RE = re.compile(r"^\s*(?:abstract|summary|摘\s*要)\b[.:\u2014\- ]*", re.IGNORECASE)
_REFERENCE_RE = re.compile(
    r"^\s*(?:\d{1,3}\.\s*)?(?:references|bibliography|参考文献|literature cited)\s*$",
    re.IGNORECASE)
_BULLET_RE = re.compile(r"^\s*(?:[\u2022\-\*\u00b7\u25cf\u25aa]|\(\d{1,2}\)|\d{1,2}[.)]|[a-z][.)])\s+")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PAGE_NUMBER_RE = re.compile(r"^\s*(?:page\s*)?\d{1,3}\s*(?:/\s*\d{1,3})?\s*$", re.IGNORECASE)
_TERMINAL = ".!?:;。！？：；"
# A line where letter case flips inside words far more often than real text does
# ("pightrconteBEnT") is a line the PDF reader could not reconstruct: two text
# fragments interleaved at the same baseline. Reported, never silently translated.
_CASE_FLIP = re.compile(r"[a-z][A-Z]")


# --------------------------------------------------------------------- helpers

def _median(values, default=0.0):
    values = [v for v in values if v]
    return statistics.median(values) if values else default


def _gap(a, b):
    """Vertical distance between two lines, whichever order they come in."""
    return max(a["y0"] - b["y1"], b["y0"] - a["y1"])


def _join_text(left, right):
    """Join two line texts, handling line-end hyphenation."""
    left = left.rstrip()
    right = right.lstrip()
    if left.endswith("-") and right and right[0].islower():
        return left[:-1] + right, True
    if left.endswith("-") and right and right[0].isupper():
        return left + right, False
    if base.cjk_ratio(left) > 0.4 or base.cjk_ratio(right) > 0.4:
        return left + right, False
    return left + " " + right, False


def _drop_running_lines(pages):
    """Remove page numbers and running headers/footers (they are not paragraphs).

    Only lines that sit in the top or bottom margin are candidates: a bare number
    in the middle of a page is a citation fragment or a numbered list item, not a
    page number, and dropping it silently deletes content.
    """
    edges = {}
    for page in pages:
        height = float(page.get("height") or 0.0)
        lines = page.get("lines") or []
        if not lines:
            continue
        if height:
            top_limit = height * 0.94
            bottom_limit = height * 0.06
            for line in lines:
                y0 = float(line.get("y0") or 0.0)
                y1 = float(line.get("y1") or 0.0)
                if y1 >= top_limit or y0 <= bottom_limit:
                    line["_edge"] = True
        elif len(lines) > 12:
            for line in lines[:2] + lines[-2:]:
                line["_edge"] = True
    header_counts = {}
    for page in pages:
        for line in page.get("lines") or []:
            if not line.get("_edge"):
                continue
            text = base.norm_ws(line.get("text") or "")
            if not text:
                continue
            if _PAGE_NUMBER_RE.match(text):
                line["_drop"] = True
            elif len(text) < 90:
                header_counts.setdefault(text.lower(), set()).add(page.get("number"))
    threshold = max(3, int(0.4 * max(1, len(pages))))
    repeated = {text for text, pageset in header_counts.items() if len(pageset) >= threshold}
    for page in pages:
        kept = []
        for line in page.get("lines") or []:
            text = base.norm_ws(line.get("text") or "")
            if line.get("_drop"):
                continue
            if line.get("_edge") and text.lower() in repeated and len(text) < 90:
                continue
            kept.append(line)
        page["lines"] = kept


def _gutter(lines, width):
    """Find a column gutter; returns x position or None."""
    if len(lines) < 6 or not width:
        return None
    best = None
    for frac in [i / 100.0 for i in range(35, 66, 1)]:
        x = width * frac
        left = [ln for ln in lines if ln["x1"] <= x - 2]
        right = [ln for ln in lines if ln["x0"] >= x + 2]
        span = [ln for ln in lines if ln["x0"] < x - 2 and ln["x1"] > x + 2]
        if len(left) < 3 or len(right) < 3:
            continue
        if len(span) > 0.30 * len(lines):
            continue
        score = min(len(left), len(right)) - 1.2 * len(span)
        if best is None or score > best[0]:
            best = (score, x)
    return best[1] if best else None


def _order_page(lines, width):
    """Reading order for one page: horizontal bands, left column before right."""
    if not lines:
        return []
    gutter = _gutter(lines, width)
    if gutter is None:
        return sorted(lines, key=lambda ln: (-ln["y0"], ln["x0"]))
    ordered = []
    band = []
    for line in sorted(lines, key=lambda ln: (-ln["y0"], ln["x0"])):
        spanning = line["x0"] < gutter - 2 and line["x1"] > gutter + 2
        if spanning:
            if band:
                ordered.extend(_order_band(band, gutter))
                band = []
            ordered.append(line)
        else:
            band.append(line)
    if band:
        ordered.extend(_order_band(band, gutter))
    return ordered


def _order_band(band, gutter):
    left = [ln for ln in band if ln["x1"] <= gutter]
    right = [ln for ln in band if ln["x0"] >= gutter]
    middle = [ln for ln in band if ln not in left and ln not in right]
    left.sort(key=lambda ln: (-ln["y0"], ln["x0"]))
    right.sort(key=lambda ln: (-ln["y0"], ln["x0"]))
    middle.sort(key=lambda ln: (-ln["y0"], ln["x0"]))
    return left + middle + right


# --------------------------------------------------------------------- blocks

def _line_records(page):
    out = []
    for line in page.get("lines") or []:
        text = base.norm_ws(line.get("text") or "")
        if not base.squeeze(text):
            continue
        x0 = float(line.get("x0") or 0.0)
        x1 = float(line.get("x1") or 0.0)
        y0 = float(line.get("y0") or 0.0)
        y1 = float(line.get("y1") or 0.0)
        if x1 - x0 < 1.5 and y1 - y0 > 3.0:
            continue  # rotated glyph (page stamp), not running text
        out.append({
            "text": text,
            "x0": x0,
            "y0": y0,
            "x1": x1,
            "y1": y1,
            "size": float(line.get("size") or 0.0),
            "font": line.get("font") or "",
            "page": page.get("number"),
            "interleave": len(_CASE_FLIP.findall(text)) if len(text) >= 40 else 0,
        })
    return out


def _attach_fragments(lines, body_size):
    """Fold raised/lowered fragments (superscripts, inline math) into their line.

    The PDF reader already merges runs by vertical band; this is the safety net
    for the cases it cannot: a fragment whose band does not match but whose
    vertical centre sits inside a line's band gets inserted at its x position.
    Without it, "[13]" comes back as "[" "]" plus a stray "13" line two lines up.
    """
    if not lines or not body_size:
        return lines
    hosts = []
    fragments = []
    for line in lines:
        height = line["y1"] - line["y0"]
        small = height < 0.62 * body_size
        if small and len(line["text"]) <= 14:
            fragments.append(line)
        else:
            hosts.append(line)
    if not fragments:
        return lines
    merged = 0
    for fragment in fragments:
        centre = (fragment["y0"] + fragment["y1"]) / 2.0
        best = None
        best_distance = None
        for host in hosts:
            host_centre = (host["y0"] + host["y1"]) / 2.0
            distance = abs(centre - host_centre)
            if distance > 0.75 * max(host["size"], fragment["size"], body_size):
                continue
            if fragment["x1"] < host["x0"] - 2 or fragment["x0"] > host["x1"] + 2:
                continue
            if best is None or distance < best_distance:
                best, best_distance = host, distance
        if best is None:
            continue
        width = max(1.0, best["x1"] - best["x0"])
        ratio = (fragment["x0"] - best["x0"]) / width
        text = best["text"]
        position = int(round(max(0.0, min(1.0, ratio)) * len(text)))
        joiner = "" if position and text[position - 1:position] in "[(" else " "
        best["text"] = (text[:position] + joiner + fragment["text"].strip()
                        + text[position:]).strip()
        fragment["_merged"] = True
        merged += 1
    if not merged:
        return lines
    return [line for line in lines if not line.get("_merged")]


def _page_blocks(page, ordered, body_size, stats):
    """Group one page's ordered lines into blocks."""
    blocks = []
    current = None
    for line in ordered:
        text = line["text"]
        if current is None:
            current = _start_block(line)
            continue
        new = _starts_new_block(current, line, body_size, stats)
        if new:
            blocks.append(current)
            current = _start_block(line)
            if current.get("continues_previous"):
                # the just-closed block continues on this one
                blocks[-1]["open"] = True
        else:
            joined, hyphen = _join_text(current["text"], text)
            current["text"] = joined
            if hyphen:
                current["joins"].append({"page": line["page"], "hyphen": True})
            current["bbox"][1] = min(current["bbox"][1], line["y1"])
            current["bbox"][3] = max(current["bbox"][3], line["y0"])
            current["line_count"] += 1
            current["_last_line"] = line
            if line["page"] not in current["pages"]:
                current["pages"].append(line["page"])
    if current is not None:
        blocks.append(current)
    return blocks


def _start_block(line, kind=None):
    return {
        "text": line["text"],
        "interleave": line.get("interleave") or 0,
        "size": line["size"],
        "font": line["font"],
        "bbox": [line["x0"], line["y1"], line["x1"], line["y0"]],
        "pages": [line["page"]],
        "page": line["page"],
        "line_count": 1,
        "joins": [],
        "kind": kind or "",
        "_start": line,
        "_last_line": line,
    }


def _starts_new_block(current, line, body_size, stats):
    last = current["_last_line"]
    prev_text = current["text"].rstrip()
    text = line["text"]
    if line["page"] != last["page"]:
        # cross-page continuation: same column-ish x, no terminal punctuation
        if prev_text and prev_text[-1] not in _TERMINAL and not base.is_caption(text):
            return False
        return True
    # geometry first: a jump up the page or a big horizontal jump means a new
    # column, a new sidebar or a new block - never a continuation.
    size = line["size"] or body_size or 10.0
    if line["y0"] > last["y0"] + 0.5 * size:
        return True
    if abs(line["x0"] - last["x0"]) > 3.0 * size:
        return True
    size_ratio = (line["size"] or body_size) / max(0.1, body_size or 1.0)
    prev_size_ratio = (current["size"] or body_size) / max(0.1, body_size or 1.0)
    if abs(size_ratio - prev_size_ratio) > 0.12:
        return True
    # Paragraph detection works on the line pitch, not on the white gap: leading
    # differs between journals, but a paragraph break is always a visibly larger
    # pitch than the line pitch of the block it ends.
    pitch = last["y0"] - line["y0"]
    typical_pitch = stats.get("pitch") or (size * 1.2)
    if pitch > 0 and typical_pitch and pitch > 1.32 * typical_pitch:
        return True
    gap = last["y0"] - line["y1"]
    typical = stats.get("line_gap") or 0.0
    if gap > max(0.95 * size, 2.2 * typical + 0.5):
        return True
    indent = line["x0"] - min(ln["x0"] for ln in (current["_start"], last))
    if indent > 0.9 * (line["size"] or body_size) and prev_text and prev_text[-1] in _TERMINAL:
        return True
    if base.is_caption(text) and not base.is_caption(prev_text):
        return True
    if _BULLET_RE.match(text) and not _BULLET_RE.match(prev_text):
        return True
    if prev_text.endswith("-"):
        return False
    if prev_text.endswith(_TERMINAL) and current["line_count"] == 1 and text[:1].isupper():
        # a one-line block that already ended a sentence, and the next line starts
        # a new sentence flush at the left margin of a short line
        if (last["x1"] - current["bbox"][0]) < 0.55 * max(1.0, last["x1"] - current["bbox"][0] + 60):
            return True
    return False


# --------------------------------------------------------------------- classification

def _heading_ok(text):
    """Reject table rows and formula fragments that look like numbered headings."""
    letters = len(re.findall(r"[A-Za-z\u4e00-\u9fff]", text))
    digits = len(re.findall(r"\d", text))
    words = len(re.findall(r"[A-Za-z]{2,}", text))
    if letters < 6:
        return False
    if digits and letters / float(letters + digits) < 0.55:
        return False
    return words >= 1 or base.cjk_ratio(text) > 0.3


def _detect_kind(block, body_size, in_references, number_density):
    text = block["text"]
    stripped = text.strip()
    size = block["size"] or body_size or 10.0
    if in_references:
        return "reference"
    if _REFERENCE_RE.match(stripped):
        return "reference_heading"
    if _EMAIL_RE.search(stripped) and len(stripped) < 200:
        return "author"
    if base.is_caption(stripped) and len(stripped) < 400:
        return "caption"
    if _HEADING_NUMBER_RE.match(stripped) and len(stripped) < 140 and _heading_ok(stripped):
        return "heading"
    low = base.norm_ws(stripped).lower().strip(".:")
    if low in _KNOWN_HEADINGS and len(stripped) < 80 and _heading_ok(stripped):
        return "heading"
    if _ABSTRACT_RE.match(stripped) and len(stripped) < 400:
        return "abstract"
    if size >= max(body_size * 1.35, body_size + 3.0) and len(stripped) < 250 and \
            not stripped.endswith("."):
        return "title"
    if size >= body_size * 1.15 and len(stripped) < 120 and not stripped.endswith(".") \
            and _heading_ok(stripped):
        return "heading"
    if number_density > 0.22 and len(stripped) > 40:
        return "table"
    if _BULLET_RE.match(stripped):
        return "list"
    return "body"


def _section_key(kind, text):
    if kind != "heading":
        return None
    match = _HEADING_NUMBER_RE.match(text.strip())
    if match and match.group("num"):
        return match.group("num").rstrip(".")
    if match and match.group("roman"):
        return match.group("roman").rstrip(".")
    return None


def _heading_label(text):
    text = base.norm_ws(text)
    text = re.sub(r"^[\dIVX]+\.?\s*", "", text)
    return text.strip(" .:")[:160]


# --------------------------------------------------------------------- public API

def segment(document, warn=None, translate_references=False):
    """Segment a loaded document into units (paragraphs) in reading order."""
    warn = warn or (lambda *a, **k: None)
    kind = document.get("kind")
    if kind == "pdf":
        raw_blocks = _blocks_from_pdf(document, warn)
    else:
        raw_blocks = _blocks_from_flow(document, warn)

    units = _assign_sections(raw_blocks, warn)
    units = _classify_units(units, document, translate_references, warn)
    for index, unit in enumerate(units, start=1):
        unit["id"] = "P%04d" % index
        unit["sentences"] = [
            {"id": "%s-S%d" % (unit["id"], i + 1), "text": sentence}
            for i, sentence in enumerate(base.sentence_split(unit["text"]))
        ]
        unit["source_sha256"] = base.sha256_text(unit["text"])
    return units


def _blocks_from_pdf(document, warn):
    pages = [dict(p) for p in document.get("pages") or []]
    _drop_running_lines(pages)
    all_lines = []
    for page in pages:
        all_lines.extend(_line_records(page))
    sizes = [ln["size"] for ln in all_lines if ln["size"] > 0]
    body_size = _median(sizes, 10.0)

    # Order each page FIRST, then measure line rhythm. Measuring on the raw line
    # list is wrong for a two-column paper: consecutive entries there are a left
    # and a right column line on the same baseline, so the median pitch collapses
    # to a few points and every line then looks like a new paragraph.
    prepared = []
    empty_pages = []
    for page in pages:
        lines = _line_records(page)
        if not lines:
            if page.get("has_text") is False:
                empty_pages.append(page.get("number"))
            continue
        lines = _attach_fragments(lines, body_size)
        ordered = _order_page(lines, page.get("width") or 0.0)
        prepared.append((page, ordered))
    gaps = []
    pitches = []
    for page, ordered in prepared:
        width = page.get("width") or 600.0
        for a, b in zip(ordered, ordered[1:]):
            if abs(a["x0"] - b["x0"]) > 0.25 * width:
                continue  # a column jump is not a line step
            pitch = a["y0"] - b["y0"]
            if 0 < pitch < 3.5 * (a["size"] or body_size):
                pitches.append(pitch)
            gap = a["y0"] - b["y1"]
            if 0 <= gap < 4 * (a["size"] or body_size):
                gaps.append(gap)
    stats = {"line_gap": _median(gaps, 2.0),
             "pitch": _median(pitches, body_size * 1.2)}
    blocks = []
    for page, ordered in prepared:
        for block in _page_blocks(page, ordered, body_size, stats):
            block["page_width"] = page.get("width")
            blocks.append(block)
    if empty_pages:
        warn("pages without extractable text", pages=",".join(str(p) for p in empty_pages[:12]))
    # weld blocks that continue across a page break
    welded = []
    for block in blocks:
        if welded:
            prev = welded[-1]
            same_tail = prev["text"].rstrip()
            continues = (not same_tail.endswith(tuple(_TERMINAL))
                         and block["page"] != prev["pages"][-1]
                         and abs((block["_start"]["x0"] or 0) - (prev["_start"]["x0"] or 0)) < 60
                         and not base.is_caption(block["text"]))
            if continues:
                joined, hyphen = _join_text(prev["text"], block["text"])
                prev["text"] = joined
                prev["pages"].extend(p for p in block["pages"] if p not in prev["pages"])
                prev["joins"].append({"page": block["page"], "hyphen": hyphen,
                                      "cross_page": True})
                prev["line_count"] += block["line_count"]
                prev["bbox"][1] = min(prev["bbox"][1], block["bbox"][1])
                prev["bbox"][3] = max(prev["bbox"][3], block["bbox"][3])
                continue
        welded.append(block)
    return _finish_blocks(welded, body_size)


def _blocks_from_flow(document, warn):
    flow = document.get("flow") or []
    blocks = []
    for item in flow:
        text = base.norm_ws(item.get("text") or "")
        if not base.squeeze(text):
            continue
        block = {
            "text": text,
            "size": item.get("size") or 11.0,
            "font": "",
            "bbox": [0, 0, 0, 0],
            "pages": [item.get("page")] if item.get("page") else [],
            "page": item.get("page"),
            "line_count": 1,
            "joins": [],
            "kind": item.get("kind_hint") or "",
            "rows": item.get("rows"),
        }
        blocks.append(block)
    return _finish_blocks(blocks, 11.0)


def _finish_blocks(blocks, body_size):
    out = []
    for block in blocks:
        block["text"] = base.norm_ws(block["text"])
        block["body_size"] = body_size
        block["interleave"] = max([block.get("interleave") or 0, len(_CASE_FLIP.findall(block["text"]))]) if len(block["text"]) >= 40 else 0
        if not block["text"]:
            continue
        numbers = len(re.findall(r"\d+(?:\.\d+)?", block["text"]))
        words = max(1, len(block["text"].split()))
        block["number_density"] = numbers / float(words)
        out.append(block)
    return out


def _assign_sections(blocks, warn):
    """Attach a section path to every block and split off reference material."""
    in_references = False
    stack = []  # [(level, key, label)]
    units = []
    for block in blocks:
        text = block["text"]
        kind = block.get("kind") or ""
        stripped = text.strip()
        if _REFERENCE_RE.match(stripped):
            in_references = True
            block["kind"] = "reference_heading"
            stack = [(0, "references", "References")]
            continue
        if in_references and block.get("kind") != "reference":
            block["kind"] = "reference"
        detected = _detect_kind(block, block.get("body_size") or block.get("size") or 11.0,
                                in_references if kind != "reference_heading" else False,
                                block.get("number_density") or 0.0)
        if block.get("kind") in ("title", "author", "caption", "table", "list", "abstract",
                                 "reference", "heading", "body") and not block.get("kind") == "":
            # keep an explicit kind only when it is more specific than "body"
            if block["kind"] == "body" and detected != "body":
                block["kind"] = detected
        else:
            block["kind"] = detected
        if block["kind"] == "heading":
            key = _section_key("heading", stripped)
            if key:
                level = key.count(".") + 1
                # numbered headings close every open section at their depth or
                # deeper, including unnumbered front-matter headings (Abstract)
                stack = [entry for entry in stack if 0 < entry[0] < level]
                stack.append((level, key, base.norm_ws(stripped)))
            else:
                stack = [(0, base.norm_ws(stripped)[:40], base.norm_ws(stripped))]
        section_path = " > ".join(entry[2] for entry in stack if entry[2]) or (
            "Front matter" if block["kind"] in ("title", "author", "abstract") else "Body")
        block["section"] = section_path
        block["section_key"] = stack[-1][1] if stack else "front"
        block["section_level"] = stack[-1][0] if stack else 0
        if block["kind"] == "reference_heading":
            continue
        units.append(block)
    return units


def _classify_units(blocks, document, translate_references, warn):
    units = []
    for block in blocks:
        kind = block.get("kind") or "body"
        if kind == "reference_heading":
            continue
        if block["text"].strip().lower().strip(".:") == "abstract" and len(block["text"]) < 12:
            kind = "heading"
        if kind == "reference" and not translate_references:
            block["translatable"] = False
        block["kind"] = kind
        block["translatable"] = bool(block.get("translatable", kind in TRANSLATE_KINDS))
        if (block.get("interleave") or 0) >= 4 and len(block["text"]) >= 40:
            block["suspect"] = True
            block["suspect_reason"] = ("the source line could not be reconstructed: the PDF "
                                       "draws two text fragments over the same baseline")
            block["translatable"] = False
        block.pop("_start", None)
        block.pop("_last_line", None)
        units.append(block)
    if not units:
        return units
    _front_matter_pass(units)
    # a document with no headings at all still needs one section label
    if all(unit.get("section") in ("Front matter", "Body") for unit in units):
        first = units[0]
        if first["kind"] == "title":
            for unit in units:
                unit["section"] = "Front matter > " + base.truncate(first["text"], 60)
    return units


_AFFILIATION_RE = re.compile(
    r"universit|institut|department|school|college|laborator|research|brain|"
    r"academy|centre|center|\binc\b|\bcorp|ltd|gmbh", re.IGNORECASE)
_PERSON_RE = re.compile(r"^[A-Z][A-Za-z'\u2019-]+(?:\s+[A-Z]\.?)?(?:\s+[A-Z][A-Za-z'\u2019-]+){1,3}"
                        r"[\s\u2217*\u2020\u2021\u00a7\u00b6]*$")


def _front_matter_pass(units):
    """Classify the author/affiliation block that sits before the abstract.

    Names and affiliations are not translated (they are proper nouns and postal
    addresses), so misclassifying them as body text quietly spends the whole
    translation budget on the title page.
    """
    for unit in units:
        if unit["kind"] in ("title", "heading", "abstract", "reference"):
            if unit["kind"] == "heading" and _ABSTRACT_RE.match(unit["text"]):
                break
            continue
        text = unit["text"].strip()
        if len(text) > 160:
            break
        if _AFFILIATION_RE.search(text) and len(text) < 120:
            unit["kind"] = "affiliation"
            unit["translatable"] = False
            unit["section"] = "Front matter"
        elif _PERSON_RE.match(text) and len(text) < 60:
            unit["kind"] = "author"
            unit["translatable"] = False
            unit["section"] = "Front matter"

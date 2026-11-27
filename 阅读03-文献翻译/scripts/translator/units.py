"""Translation units: the stable, page-anchored paragraphs the agent translates.

A unit is one paragraph-level piece of the source document plus everything a
reviewer needs to find it again (page, bounding box, section path, backend block
id). Unit ids are assigned once, in reading order, and never renumbered: that is
what makes "no paragraph lost, none duplicated, none shifted" checkable.
"""

from __future__ import annotations

import re

from . import util

# kinds that carry prose and therefore must be translated
PROSE_KINDS = ("title", "abstract", "heading", "paragraph", "caption", "keywords")
# kinds kept verbatim by policy, with the reason recorded on the unit
VERBATIM_KINDS = ("authors", "reference", "formula", "code")

POLICY_TRANSLATE = "translate"
POLICY_KEEP_NUMBERS = "translate_keep_numbers"
POLICY_VERBATIM = "verbatim"

_SENT_END = re.compile(r"[.!?:;][\"')\]]?$|\u3002$|\uff1a$|\uff1b$")
_LOWER_START = re.compile(r"^[a-z]")
_NUM_HEADING = re.compile(r"^\s*(\d+(?:\.\d+)*)\s+(\S.*)$")


class Unit(object):
    """One translatable paragraph-level piece of the source document."""

    __slots__ = (
        "id", "kind", "text", "page", "bbox", "level", "column", "section",
        "block_id", "policy", "continued_from", "continues_to", "meta",
        "src_lang", "n_words", "n_chars",
    )

    def __init__(self, **kw):
        for slot in self.__slots__:
            setattr(self, slot, kw.get(slot))
        if self.text is None:
            self.text = ""
        if self.meta is None:
            self.meta = {}
        if self.policy is None:
            self.policy = POLICY_TRANSLATE
        if self.n_chars is None:
            self.n_chars = len(self.text)
        if self.n_words is None:
            self.n_words = word_count(self.text)
        if self.src_lang is None:
            self.src_lang = util.detect_lang(self.text)

    # -- serialisation -----------------------------------------------------
    def to_dict(self, full=True):
        d = {
            "id": self.id,
            "kind": self.kind,
            "page": self.page,
            "section": self.section,
            "level": self.level,
            "policy": self.policy,
            "src_lang": self.src_lang,
            "n_words": self.n_words,
            "n_chars": self.n_chars,
            "text": self.text,
        }
        if full:
            d["bbox"] = self.bbox
            d["column"] = self.column
            d["block_id"] = self.block_id
            if self.continued_from or self.continues_to:
                d["continued_from"] = self.continued_from
                d["continues_to"] = self.continues_to
            if self.meta:
                d["meta"] = self.meta
        return d

    @classmethod
    def from_dict(cls, d):
        return cls(**{k: d.get(k) for k in cls.__slots__})

    def anchor(self):
        """Human-readable location string used in bilingual output."""
        if self.page:
            bits = ["p.%s" % self.page]
        elif self.id:
            # a format without pages (text/Markdown): point at the paragraph number
            number = self.id.lstrip("U").lstrip("0") or self.id
            bits = ["\u00b6" + number]
        else:
            bits = ["\u00b6"]
        if self.section:
            bits.append("\u00a7" + util.one_line(self.section)[:70])
        if self.bbox:
            try:
                bits.append("bbox[%.0f,%.0f]" % (self.bbox[0], self.bbox[1]))
            except Exception:
                pass
        return " \u00b7 ".join(bits)


def word_count(text):
    if not text:
        return 0
    return len(re.findall(r"\S+", text))


# ---------------------------------------------------------------------------
# building units from a normalised source document
# ---------------------------------------------------------------------------


def _section_walk(blocks, ignore_title_key=None):
    """Attach a section path to every block, in reading order."""
    stack = []  # [(level, title)]
    out = []
    for blk in blocks:
        kind = blk.get("kind")
        level = blk.get("level") or 0
        if kind == "heading":
            title = util.one_line(blk.get("text") or "")
            if ignore_title_key and util.norm_key(title) == ignore_title_key:
                # the document title is not a section; keeping it on the stack
                # would prefix every path with the title
                out.append(_strip_number_prefix(" > ".join(t for _, t in stack if t)))
                continue
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            section = None
        else:
            section = " > ".join(t for _, t in stack if t)
            section = _strip_number_prefix(section)
        out.append(section)
    return out


def _strip_number_prefix(section):
    # "3.1 Encoder and Decoder Stacks" already reads fine; keep as-is but trim
    # the path so anchors stay short.
    if not section:
        return ""
    parts = [p.strip() for p in section.split(">") if p.strip()]
    return " > ".join(parts[-2:])


def _heading_number(text):
    m = _NUM_HEADING.match(text or "")
    return m.group(1) if m else None


def _merge_line_blocks(blocks):
    """Rejoin line fragments into paragraphs when the layout engine did not.

    Some PDFs come back almost entirely as single-line blocks (justified text
    with an unusual leading is the usual cause). Translating line by line would
    produce a sentence fragment per unit and multiply the work, so the geometry
    is used to rejoin lines that clearly belong to one paragraph:

    * same page, same column, similar font size;
    * the vertical gap matches line spacing rather than a paragraph gap;
    * the previous line does not end a sentence on a short (ragged) line.

    Blocks that already contain several lines are left alone: the layout engine
    got those right, and merging them again could join two real paragraphs.
    """
    if not blocks:
        return blocks
    by_page = {}
    for blk in blocks:
        by_page.setdefault(blk.get("page"), []).append(blk)

    out = []
    for page in sorted(by_page, key=lambda p: (p is None, p or 0)):
        page_blocks = sorted(by_page[page], key=lambda b: b.get("order") or 0)
        widths = [(b["bbox"][2] - b["bbox"][0]) for b in page_blocks if b.get("bbox")]
        max_width = max(widths) if widths else 0.0
        merged = []
        for blk in page_blocks:
            prev = merged[-1] if merged else None
            if prev is not None and _lines_joinable(prev, blk, max_width):
                prev["text"] = _join_lines(prev.get("text") or "", blk.get("text") or "")
                prev["bbox"] = _union_bbox(prev.get("bbox"), blk.get("bbox"))
                prev["lines"] = (prev.get("lines") or 1) + (blk.get("lines") or 1)
                continue
            merged.append(dict(blk))
        out.extend(merged)
    out.sort(key=lambda b: (b.get("page") or 0, b.get("order") or 0))
    return out


_BULLET_RE = re.compile(r"^([\u2022\u00b7\u25aa\u25cf\u2013\-*]|\(\d+\)|\d+\.\d*\s)")


def _lines_joinable(a, b, max_width):
    if (a.get("kind") or "paragraph") != "paragraph":
        return False
    if (b.get("kind") or "paragraph") != "paragraph":
        return False
    ba, bb = a.get("bbox"), b.get("bbox")
    if not ba or not bb:
        return False
    size = max(a.get("size") or 0.0, b.get("size") or 0.0) or 10.0
    if abs((a.get("size") or 0.0) - (b.get("size") or 0.0)) > 1.2:
        return False
    at = (a.get("text") or "").rstrip()
    bt = (b.get("text") or "").lstrip()
    if not at or not bt:
        return False
    # Left edge: a new paragraph starts indented, i.e. its left edge moves
    # *right*. A first line that sits right of its own continuation lines is an
    # indented opening line, so the body lines after it still belong to it.
    if _BULLET_RE.match(at):
        if bb[0] < ba[0] - 2.0:
            return False
    elif bb[0] > ba[0] + 2.5:
        return False
    gap = bb[3] - ba[1]                   # next line top minus this line bottom
    if gap < -4 or gap > max(3.0, 0.5 * size):
        return False
    if max_width and (ba[2] - ba[0]) < 0.72 * max_width and at.endswith((".", "!", "?", ":")):
        return False                      # short line ending a sentence
    if _BULLET_RE.match(bt):
        return False
    return True


def _join_lines(a, b):
    a = a.rstrip()
    b = b.lstrip()
    if a.endswith("-") and b[:1].islower():
        return a + b
    return a + " " + b


def _union_bbox(a, b):
    if not a:
        return b
    if not b:
        return a
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def _drop_figure_labels(blocks, figures, page_sizes, max_area_ratio=0.35,
                        max_text=90):
    """Remove the words that belong to a figure, not to the prose.

    Labels inside a figure ("Pre-training", "System Dev Test") are part of an
    image; translating them produces fragments no reader can place. Two guards
    keep this from eating real text: the region must be a small part of the page
    (some engines report a whole-page box around a figure plus its caption), and
    the text must be short.

    The dropped count is reported, never silently swallowed.
    """
    if not figures:
        return blocks, 0
    by_page = {}
    for fig in figures:
        bbox = fig.get("bbox")
        page = fig.get("page")
        if not bbox or not page:
            continue
        size = (page_sizes or {}).get(page) or []
        page_area = (size[0] * size[1]) if len(size) >= 2 else 0.0
        area = max(0.0, (bbox[2] - bbox[0])) * max(0.0, (bbox[3] - bbox[1]))
        if page_area and area / page_area > max_area_ratio:
            continue  # too big to be an image region: could be a text column
        by_page.setdefault(page, []).append(bbox)

    kept = []
    dropped = 0
    for blk in blocks:
        bbox = blk.get("bbox")
        page = blk.get("page")
        regions = by_page.get(page) or []
        if not bbox or not regions or (blk.get("kind") or "") == "caption":
            kept.append(blk)
            continue
        text = util.clean_text(blk.get("text"))
        if len(text) > max_text:
            kept.append(blk)
            continue
        cx = (bbox[0] + bbox[2]) / 2.0
        cy = (bbox[1] + bbox[3]) / 2.0
        inside = any(r[0] <= cx <= r[2] and r[1] <= cy <= r[3] for r in regions)
        if inside:
            dropped += 1
            continue
        kept.append(blk)
    return kept, dropped


def build_units(doc, options=None):
    """Turn a normalised document into ordered, page-anchored units.

    ``doc`` is the dict produced by :mod:`translator.ingest`. Units are built in
    reading order: front matter, body blocks, tables (at their anchor position),
    then references.
    """
    options = options or {}
    include_refs = options.get("translate_references", False)
    include_formulas = options.get("translate_formulas", False)

    units = []
    front = doc.get("front_matter") or {}

    title = util.clean_text(front.get("title") or "")
    if title:
        units.append(Unit(
            id=None, kind="title", text=title, page=1,
            section="Front matter", policy=POLICY_KEEP_NUMBERS,
            bbox=(front.get("title_bbox") or None),
        ))

    authors = front.get("authors") or []
    if authors:
        units.append(Unit(
            id=None, kind="authors", text="; ".join(authors), page=1,
            section="Front matter", policy=POLICY_VERBATIM,
            meta={"note": "author names are kept verbatim; transliterate only if asked"},
        ))

    abstract = util.clean_text(front.get("abstract") or "")
    if abstract:
        units.append(Unit(
            id=None, kind="abstract", text=abstract,
            page=front.get("abstract_page") or 1, section="Abstract",
            policy=POLICY_KEEP_NUMBERS,
            meta={"block_id": front.get("abstract_block_id")},
        ))

    keywords = front.get("keywords") or []
    if keywords:
        units.append(Unit(
            id=None, kind="keywords", text="; ".join(keywords), page=1,
            section="Abstract", policy=POLICY_TRANSLATE,
        ))

    raw_blocks = [b for b in (doc.get("blocks") or []) if util.clean_text(b.get("text"))]

    # The document title often appears twice: once from the front-matter pass and
    # once as the first heading block. Keep the front-matter copy (it carries the
    # title role) and drop the duplicate heading so no paragraph is counted twice.
    title_key = util.norm_key(title) if title else None
    title_consumed = not bool(title_key)

    raw_blocks, fig_dropped = _drop_figure_labels(
        raw_blocks, doc.get("figures"), doc.get("page_sizes"),
        max_text=(options or {}).get("figure_label_max_chars", 90))
    if fig_dropped:
        doc["_figure_labels_skipped"] = fig_dropped
    blocks = _merge_line_blocks(raw_blocks)
    sections = _section_walk(blocks, ignore_title_key=title_key)

    # structured tables indexed by page for placement
    tables_by_page = {}
    for t in doc.get("tables") or []:
        tables_by_page.setdefault(t.get("page"), []).append(t)
    table_units_made = set()

    cur_section = "Body"
    for blk, section in zip(blocks, sections):
        kind = blk.get("kind") or "paragraph"
        text = util.clean_text(blk.get("text") or "")
        if not text:
            continue

        if kind == "heading":
            cur_section = _strip_number_prefix(text) or "Body"
            if not title_consumed and util.norm_key(text) == title_key:
                title_consumed = True
                cur_section = "Front matter"
                continue  # already emitted as the title unit
            units.append(Unit(
                id=None, kind="heading", text=text, page=blk.get("page"),
                level=blk.get("level") or 1, column=blk.get("column"),
                bbox=blk.get("bbox"), block_id=blk.get("id"),
                section=cur_section, policy=POLICY_KEEP_NUMBERS,
                meta={"heading_number": _heading_number(text)},
            ))
            continue

        if kind == "table":
            # replaced by the structured table unit(s) below
            continue

        if kind == "formula" and not include_formulas:
            policy = POLICY_VERBATIM
            meta = {"note": "display formula kept verbatim; surrounding prose is translated"}
        elif kind == "caption":
            policy = POLICY_KEEP_NUMBERS
            meta = {}
        else:
            policy = POLICY_KEEP_NUMBERS
            meta = {}

        if kind == "paragraph" and blk.get("meta", {}).get("caption"):
            meta = dict(meta)
            meta.update(blk["meta"])

        units.append(Unit(
            id=None, kind="caption" if kind == "caption" else kind,
            text=text, page=blk.get("page"), column=blk.get("column"),
            bbox=blk.get("bbox"), block_id=blk.get("id"),
            section=section or cur_section, policy=policy, meta=meta,
        ))

        # place structured tables that live on this page right after the block
        # whose bbox they overlap (or after the page's last block)
        for t in tables_by_page.get(blk.get("page"), []):
            tid = t.get("id")
            if tid in table_units_made:
                continue
            if not _bbox_overlap(blk.get("bbox"), t.get("bbox")) and not _is_last_on_page(blk, blocks):
                continue
            units.append(_table_unit(t, section or cur_section))
            table_units_made.add(tid)

    # tables never reached by placement
    for t in doc.get("tables") or []:
        if t.get("id") not in table_units_made:
            units.append(_table_unit(t, "Body"))
            table_units_made.add(t.get("id"))

    refs = doc.get("references") or []
    if refs:
        for r in refs:
            text = util.clean_text(r.get("text") or "")
            if not text:
                continue
            num = r.get("number") or ""
            units.append(Unit(
                id=None, kind="reference",
                text=("[%s] " % num if num else "") + text,
                page=r.get("page"), section="References",
                policy=POLICY_TRANSLATE if include_refs else POLICY_VERBATIM,
                meta={"number": num, "year": r.get("year")},
            ))

    # stable ids in reading order
    units = _dedupe_units(units)
    for i, u in enumerate(units, 1):
        u.id = "U%04d" % i

    _link_continuations(units)
    return units


def _dedupe_units(units):
    """Drop the same paragraph arriving twice, without losing a distinct one.

    Two duplications are real and routine: the abstract is detected both as front
    matter and as a body paragraph, and a title can arrive as front matter and as
    a heading. Keeping both would double-count the paragraph and make the
    alignment wrong, which is exactly the failure this skill exists to prevent.
    """
    out = []
    seen = {}
    for unit in units:
        text = util.norm_key(unit.text)
        if len(text) < 3:
            continue
        if len(text) > 40 and text in seen:
            continue
        seen[text] = unit
        out.append(unit)

    abstract = next((u for u in out if u.kind == "abstract"), None)
    if abstract is not None:
        head = util.norm_key(abstract.text)[:120]
        for unit in out:
            if unit is abstract or unit.kind != "paragraph":
                continue
            if head and head in util.norm_key(unit.text):
                out.remove(abstract)
                break
    return out


def _table_unit(t, section):
    header = [util.one_line(c) for c in (t.get("header") or [])]
    rows = t.get("rows") or []
    md = table_markdown(header, rows)
    return Unit(
        id=None, kind="table", text=md, page=t.get("page"),
        bbox=t.get("bbox"), block_id=t.get("id"), section=section,
        policy=POLICY_KEEP_NUMBERS,
        meta={
            "n_rows": t.get("n_rows"), "n_cols": t.get("n_cols"),
            "header": header, "rows": rows, "method": t.get("method"),
            "caption": t.get("caption"),
            "note": "translate header and prose cells; keep numeric cells and units verbatim",
        },
    )


def table_markdown(header, rows):
    """Render a table as GitHub-flavoured Markdown (also the shape we validate)."""
    header = [util.one_line(c) for c in (header or [])]
    n_cols = max([len(header)] + [len(r or []) for r in (rows or [])] + [1])
    header = header + [""] * (n_cols - len(header))
    lines = ["| " + " | ".join(c.replace("|", "\\|") for c in header) + " |"]
    lines.append("|" + "|".join([" --- "] * n_cols) + "|")
    for r in rows or []:
        cells = [util.one_line(c or "").replace("|", "\\|") for c in r]
        cells = cells + [""] * (n_cols - len(cells))
        lines.append("| " + " | ".join(cells[:n_cols]) + " |")
    return "\n".join(lines)


def parse_markdown_table(text):
    """Parse the Markdown table shape back out; ``None`` if it is not one."""
    if not text:
        return None
    rows = []
    for line in text.strip().splitlines():
        line = line.strip()
        if not line.startswith("|"):
            return None
        body = line.strip("|")
        cells = [c.strip().replace("\\|", "|") for c in body.split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c or "-") for c in cells) and cells:
            continue  # separator row
        rows.append(cells)
    if not rows:
        return None
    return rows


def _bbox_overlap(a, b):
    if not a or not b:
        return False
    try:
        return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])
    except Exception:
        return False


def _is_last_on_page(blk, blocks):
    page = blk.get("page")
    later = [b for b in blocks if b is not blk and b.get("page") == page
             and (b.get("order") or 0) > (blk.get("order") or 0)
             and (b.get("kind") or "paragraph") != "table"]
    return not later


def _link_continuations(units):
    """Mark units where a paragraph was split by a page or column break.

    The layout engine merges lines into paragraphs per page, so a paragraph that
    runs over a page break arrives as two units. Linking them lets the batch
    payload carry the open sentence to the translator instead of silently
    producing two half paragraphs.
    """
    for a, b in zip(units, units[1:]):
        if a.kind != "paragraph" or b.kind != "paragraph":
            continue
        same_block_flow = (a.page == b.page)
        opened = not _SENT_END.search(a.text.rstrip())
        continues = bool(_LOWER_START.match(b.text.lstrip())) or (opened and same_block_flow is False)
        if opened and continues:
            a.continues_to = b.id
            b.continued_from = a.id


# ---------------------------------------------------------------------------
# grouping helpers
# ---------------------------------------------------------------------------


def group_by_section(units):
    out = []
    cur = None
    for u in units:
        if cur is None or cur["section"] != (u.section or ""):
            cur = {"section": u.section or "", "units": []}
            out.append(cur)
        cur["units"].append(u)
    return out


def summary(units):
    by_kind = {}
    for u in units:
        by_kind[u.kind] = by_kind.get(u.kind, 0) + 1
    return {
        "units": len(units),
        "by_kind": by_kind,
        "words": sum(u.n_words for u in units),
        "chars": sum(u.n_chars for u in units),
        "pages": max([u.page or 0 for u in units] + [0]),
        "translatable": sum(1 for u in units if u.policy != POLICY_VERBATIM),
        "verbatim": sum(1 for u in units if u.policy == POLICY_VERBATIM),
        "continuations": sum(1 for u in units if u.continued_from),
    }

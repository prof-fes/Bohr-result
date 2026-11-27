"""Reading order via recursive XY-cut, then paragraph assembly.

The XY-cut is what makes a two-column page come out as
``left column top -> bottom, then right column`` instead of
``all lines of one baseline, twice``.  Vertical cuts win ties because a
gutter that runs the full height of a region is a stronger signal than a
paragraph break that happens to line up across columns.
"""

from __future__ import annotations

from .segments import Line, median, mode_float

__all__ = ["Region", "Block", "build_reading_order", "assemble_blocks"]


class Region:
    __slots__ = ("lines", "x0", "y0", "x1", "y1", "depth", "kind", "children", "order")

    def __init__(self, lines, depth=0):
        self.lines = list(lines)
        self.depth = depth
        self.children = []
        self.kind = "leaf"
        self.order = 0
        if self.lines:
            self.x0 = min(l.x0 for l in self.lines)
            self.x1 = max(l.x1 for l in self.lines)
            self.y0 = min(l.y0 for l in self.lines)
            self.y1 = max(l.y1 for l in self.lines)
        else:
            self.x0 = self.y0 = self.x1 = self.y1 = 0.0

    @property
    def height(self):
        return self.y1 - self.y0

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"<Region {len(self.lines)}L d={self.depth} {self.kind}>"


class Block:
    __slots__ = ("lines", "kind", "level", "text", "x0", "y0", "x1", "y1",
                 "page", "index", "column", "region", "meta", "size", "bold",
                 "italic", "order", "id")

    def __init__(self, lines, kind="paragraph"):
        self.lines = lines
        self.kind = kind
        self.level = 0
        self.x0 = min(l.x0 for l in lines)
        self.x1 = max(l.x1 for l in lines)
        self.y0 = min(l.y0 for l in lines)
        self.y1 = max(l.y1 for l in lines)
        self.page = None
        self.index = 0
        self.column = None
        self.region = None
        self.meta = {}
        self.size = mode_float([round(l.size, 1) for l in lines], default=10.0)
        self.bold = all(l.spans[0].bold for l in lines if l.spans) if any(l.spans for l in lines) else False
        self.italic = all(l.spans[0].italic for l in lines if l.spans) if any(l.spans for l in lines) else False
        self.text = ""
        self.order = 0
        self.id = ""

    def bbox(self):
        return [round(self.x0, 2), round(self.y0, 2), round(self.x1, 2), round(self.y1, 2)]

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"<Block {self.kind} {self.text[:32]!r}>"


def _merge_intervals(intervals, slack=0.0):
    if not intervals:
        return []
    items = sorted(intervals)
    out = [list(items[0])]
    for lo, hi in items[1:]:
        if lo - out[-1][1] <= slack:
            out[-1][1] = max(out[-1][1], hi)
        else:
            out.append([lo, hi])
    return [(a, b) for a, b in out]


def x_gaps(lines, slack=0.6):
    merged = _merge_intervals([(l.x0, l.x1) for l in lines], slack)
    return [(merged[i][1], merged[i + 1][0]) for i in range(len(merged) - 1)]


def y_gaps(lines, slack=0.6):
    merged = _merge_intervals([(l.y0, l.y1) for l in lines], slack)
    return [(merged[i][1], merged[i + 1][0]) for i in range(len(merged) - 1)]


def build_reading_order(lines, body_size=10.0, leading=12.0, page_rect=None):
    """Return ``(ordered_regions, rotated_notes)`` for one page."""
    if not lines:
        return [], []
    root = Region(lines, 0)
    leaves = []
    _cut(root, leaves, body_size, leading)
    ordered = []
    for i, leaf in enumerate(leaves):
        leaf.order = i
        ordered.extend(leaf.lines)
    return leaves, ordered


def _cut(region, leaves, body_size, leading, guard=0):
    lines = region.lines
    if len(lines) <= 2 or region.depth > 24 or guard > 4000:
        region.kind = "leaf"
        leaves.append(region)
        return
    vmin = max(6.0, 0.55 * body_size)
    cands_v = [g for g in x_gaps(lines) if (g[1] - g[0]) >= vmin]
    if region.height >= 4.0 * leading:
        cands_v = [g for g in cands_v if _split_balanced(lines, g, "x")]
    else:
        cands_v = []
    if cands_v:
        # widest gutter wins; ties resolve leftmost
        cands_v.sort(key=lambda g: (-(g[1] - g[0]), g[0]))
        g = cands_v[0]
        mid = 0.5 * (g[0] + g[1])
        left = [l for l in lines if l.x0 < mid]
        right = [l for l in lines if l.x0 >= mid]
        if len(left) >= 2 and len(right) >= 2:
            region.kind = "columns"
            for part in (left, right):
                child = Region(part, region.depth + 1)
                region.children.append(child)
                _cut(child, leaves, body_size, leading, guard + 1)
            return
    hmin = max(0.6 * leading, 3.0)
    cands_h = [g for g in y_gaps(lines) if (g[1] - g[0]) >= hmin]
    if cands_h:
        cands_h.sort(key=lambda g: (-(g[1] - g[0]), -g[0]))
        g = cands_h[0]
        mid = 0.5 * (g[0] + g[1])
        top = [l for l in lines if l.y0 >= mid]
        bottom = [l for l in lines if l.y0 < mid]
        if top and bottom:
            region.kind = "rows"
            for part in (top, bottom):
                child = Region(part, region.depth + 1)
                region.children.append(child)
                _cut(child, leaves, body_size, leading, guard + 1)
            return
    region.kind = "leaf"
    leaves.append(region)


def _split_balanced(lines, gap, axis):
    lo, hi = gap
    if axis == "x":
        n_left = sum(1 for l in lines if l.x1 <= lo + 0.5)
        n_right = sum(1 for l in lines if l.x0 >= hi - 0.5)
    else:
        n_left = sum(1 for l in lines if l.y0 >= hi - 0.5)
        n_right = sum(1 for l in lines if l.y1 <= lo + 0.5)
    return n_left >= 2 and n_right >= 2


def assemble_blocks(ordered_lines, body_size=10.0, leading=12.0):
    """Group ordered lines into paragraph blocks."""
    blocks = []
    cur = []
    prev = None
    for line in ordered_lines:
        if prev is None:
            cur = [line]
            prev = line
            continue
        if _same_paragraph(prev, line, body_size, leading):
            cur.append(line)
        else:
            blocks.append(Block(cur))
            cur = [line]
        prev = line
    if cur:
        blocks.append(Block(cur))

    # Heading-like blocks are split out of their paragraph: a one-line block
    # whose type is larger than the body or that matches a numbering pattern.
    refined = []
    for b in blocks:
        parts = _split_heading(b, body_size, leading)
        refined.extend(parts)
    apply_block_text(refined)
    return refined


def block_text(lines):
    """Assemble a block's text, re-joining words broken across lines.

    A trailing hyphen followed by a plain lowercase fragment is a line-break
    hyphenation ("infor-" + "mation"); the hyphen is dropped and the halves are
    glued.  But a compound that already carries a hyphen ("English-" +
    "to-German") or a capitalised second half ("Self-" + "Attention") was broken
    for reasons of line width, not spelling: there the hyphen is part of the
    word and is kept.  ``dehyphenated`` says how many joins happened either way.
    """
    out = ""
    joined = 0
    for line in lines:
        t = line.text.strip()
        if not t:
            continue
        if not out:
            out = t
            continue
        if out.endswith("-") and len(out) > 1 and out[-2].isalnum():
            head = t.split()[0] if t.split() else t
            stub = out.rsplit(" ", 1)[-1]          # the word being built
            # "pre-" + "existing", "left-to-" + "right", "Self-" + "Attention":
            # the stub already carries a hyphen, so the break is at a compound
            # boundary and the hyphen belongs to the word.
            compound = "-" in stub[:-1]
            plain_fragment = (bool(t[:1].islower()) and "-" not in head
                              and not t[:1].isdigit() and not compound)
            if plain_fragment:
                out = out[:-1] + t
            else:
                out = out + t
            joined += 1
        else:
            out = out + " " + t
    return out, joined


def apply_block_text(blocks):
    for b in blocks:
        text, joined = block_text(b.lines)
        b.text = text
        if joined:
            b.meta["dehyphenated_lines"] = joined
    return blocks


def _same_paragraph(prev, cur, body_size, leading):
    vgap = prev.y0 - cur.y1
    if vgap > max(0.55 * leading, 4.0):
        return False
    if vgap < -1.2 * prev.size:  # cur starts above prev: new column or out of order
        return False
    size_prev = prev.size
    size_cur = cur.size
    if abs(size_prev - size_cur) > max(0.6, 0.12 * max(size_prev, size_cur)):
        return False
    bold_prev = prev.spans[0].bold if prev.spans else False
    bold_cur = cur.spans[0].bold if cur.spans else False
    if bold_prev != bold_cur:
        return False
    # a big left-shift (indent or a new column start) opens a new block
    if abs(cur.x0 - prev.x0) > 2.2 * body_size and prev.x1 - prev.x0 > 6 * body_size:
        return False
    return True


_HEADING_NUM = None


def _split_heading(block, body_size, leading):
    import re

    global _HEADING_NUM
    if _HEADING_NUM is None:
        _HEADING_NUM = re.compile(
            r"^(?:\d{1,2}(?:\.\d{1,2}){0,4}\.?|[IVX]{1,4}\.|[A-Z]\.)\s+\S"
        )
    if len(block.lines) < 2:
        return [block]
    out = []
    cur = []
    for line in block.lines:
        is_headingish = _looks_like_heading(line, body_size, _HEADING_NUM)
        if is_headingish:
            if cur:
                out.append(Block(cur))
            out.append(Block([line], kind="heading"))
            cur = []
        else:
            cur.append(line)
    if cur:
        out.append(Block(cur))
    return out or [block]


_SECTION_WORDS = {
    "abstract", "introduction", "background", "related work", "method", "methods",
    "methodology", "approach", "experiments", "experiment", "experimental setup",
    "results", "discussion", "conclusion", "conclusions", "future work",
    "references", "bibliography", "acknowledgements", "acknowledgments",
    "appendix", "appendices", "supplementary material", "limitations",
    "evaluation", "analysis", "related works", "preliminaries", "materials and methods",
}


_STOP_TAIL = {
    "to", "the", "of", "and", "for", "with", "in", "on", "at", "by", "as", "a",
    "an", "is", "are", "was", "were", "be", "been", "that", "this", "these",
    "those", "from", "into", "than", "then", "which", "who", "it", "its", "we",
    "our", "their", "his", "her", "but", "or", "if", "when", "while", "such",
    "not", "no", "so", "also", "can", "may", "has", "have", "had", "do", "does",
    "did", "will", "would", "should", "could", "more", "most", "very", "there",
}


def _looks_like_heading(line, body_size, num_re):
    text = line.text.strip()
    if not text or len(text) > 120 or len(text) < 2:
        return False
    words = line.word_count()
    big = line.size > body_size * 1.09
    bold = bool(line.spans and line.spans[0].bold)
    numbered = bool(num_re.match(text))
    low = text.lower().strip(" :.")
    named = low in _SECTION_WORDS
    if text.endswith((",", ";", ":", "-")):
        return False
    if text.endswith(".") and not (numbered or named):
        return False
    # A line that starts lowercase or ends on a function word is the middle of a
    # sentence that the extractor failed to group, not a title.  Without this the
    # heading splitter turns every body line into a heading on pages where the
    # body size was underestimated.
    if text[:1].islower():
        return False
    tail = low.rsplit(" ", 1)[-1].strip(" :.,;")
    if tail in _STOP_TAIL:
        return False
    if numbered and (big or bold) and words <= 14:
        return True
    if numbered and words <= 10 and len(text) <= 90:
        return True
    if big and words <= 14 and not text.endswith("."):
        return True
    if named and (big or bold) and words <= 12:
        return True
    if named and words <= 4 and len(text) <= 40:
        return True
    return False

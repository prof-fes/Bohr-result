"""Table reconstruction: ruled grids first, whitespace alignment second.

Two different PDF idioms have to be supported, because real papers use both:

* ruled tables (Word, LibreOffice, html-to-pdf) draw the grid as stroked
  lines or as thin filled rectangles;
* LaTeX ``booktabs`` tables draw only a couple of horizontal rules and rely
  on whitespace alignment, so the column boundaries must be inferred.

A table that cannot be reconstructed is reported as ``unsupported`` with the
reason, never as a plausible-looking guess.
"""

from __future__ import annotations

from .segments import median

__all__ = ["extract_tables", "Table"]

MAX_RULES = 4000


class Table:
    __slots__ = ("page", "bbox", "method", "rows", "cells", "n_rows", "n_cols",
                 "x_edges", "y_edges", "lines", "note", "id")

    def __init__(self, page):
        self.page = page
        self.bbox = [0.0, 0.0, 0.0, 0.0]
        self.method = "ruled"
        self.rows = []
        self.cells = []
        self.n_rows = 0
        self.n_cols = 0
        self.x_edges = []
        self.y_edges = []
        self.lines = []
        self.note = ""
        self.id = ""

    def to_dict(self):
        header = self.rows[0] if self.rows else []
        return {
            "id": self.id,
            "page": self.page,
            "bbox": [round(v, 2) for v in self.bbox],
            "method": self.method,
            "n_rows": self.n_rows,
            "n_cols": self.n_cols,
            "header": header,
            "rows": self.rows,
            "cells": self.cells,
            "note": self.note,
        }

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"<Table p{self.page} {self.n_rows}x{self.n_cols} {self.method}>"


def _collect_rules(page_content, page_area):
    """Return (horizontals, verticals) as lists of (coord, lo, hi, weight)."""
    horiz = []
    vert = []
    if page_content is None:
        return horiz, vert
    for (x0, y0, x1, y1, lw, gray) in page_content.segments:
        if gray is not None and gray > 0.82:
            continue
        if abs(y1 - y0) <= 1.4 and abs(x1 - x0) >= 8:
            horiz.append((0.5 * (y0 + y1), min(x0, x1), max(x0, x1), lw))
        elif abs(x1 - x0) <= 1.4 and abs(y1 - y0) >= 8:
            vert.append((0.5 * (x0 + x1), min(y0, y1), max(y0, y1), lw))
    for (x0, y0, x1, y1, gray, filled) in page_content.rects:
        if gray is not None and gray > 0.82:
            continue
        w = x1 - x0
        h = y1 - y0
        if h <= 2.6 and w >= 8:
            horiz.append((0.5 * (y0 + y1), x0, x1, h))
        elif w <= 2.6 and h >= 8:
            vert.append((0.5 * (x0 + x1), y0, y1, w))
    if len(horiz) > MAX_RULES:
        horiz = horiz[:MAX_RULES]
    if len(vert) > MAX_RULES:
        vert = vert[:MAX_RULES]
    return horiz, vert


def _cluster_rules(rules, tol=2.0):
    """Merge collinear rules into (coord, lo, hi) bands."""
    if not rules:
        return []
    items = sorted(rules, key=lambda r: (r[0], r[1]))
    out = []
    cur = [items[0]]
    for r in items[1:]:
        if abs(r[0] - cur[0][0]) <= tol:
            cur.append(r)
        else:
            out.append(cur)
            cur = [r]
    out.append(cur)
    bands = []
    for group in out:
        coord = sum(r[0] for r in group) / len(group)
        lo = min(r[1] for r in group)
        hi = max(r[2] for r in group)
        bands.append((coord, lo, hi))
    return bands


def extract_tables(page_content, lines, body_size, page_number, page_area=None):
    """Detect tables on one page.  Returns a list of :class:`Table`."""
    tables = []
    if not lines:
        return tables
    horiz, vert = _collect_rules(page_content, page_area)
    hbands = _cluster_rules(horiz)
    vbands = _cluster_rules(vert)
    used_lines = set()

    # -- ruled tables ------------------------------------------------------
    if len(hbands) >= 2 and len(vbands) >= 2:
        for cand in _ruled_candidates(hbands, vbands, lines, body_size):
            table = _build_ruled(cand, lines, page_number)
            if table is not None:
                tables.append(table)
                used_lines.update(id(l) for l in table.lines)

    # -- alignment tables (booktabs and friends) ---------------------------
    for group in _alignment_groups(lines, body_size):
        if any(id(l) in used_lines for l in group):
            continue
        table = _build_aligned(group, page_number, body_size)
        if table is not None:
            tables.append(table)
            used_lines.update(id(l) for l in table.lines)

    tables.sort(key=lambda t: -t.bbox[3])
    kept = []
    for t in tables:
        ok, why = _validate(t)
        if ok:
            kept.append(t)
        else:
            t.note = (t.note + "; " if t.note else "") + "rejected: " + why
    for i, t in enumerate(kept, 1):
        t.id = f"table_{page_number}_{i}"
    return kept


def _validate(table):
    """A one-column, one-row or mostly-empty grid is a graphic, not a table."""
    if table.n_rows < 2:
        return False, "fewer than two rows"
    if table.n_cols < 2:
        return False, "fewer than two columns"
    cells = table.rows or []
    total = sum(len(r) for r in cells) or 1
    filled = sum(1 for r in cells for c in r if c and c.strip())
    if filled / total < 0.35:
        return False, f"{filled}/{total} cells carry text"
    rich_rows = sum(1 for r in cells if sum(1 for c in r if c and c.strip()) >= 2)
    if rich_rows < 2:
        return False, "no row has two populated cells"
    # Whitespace-derived tables need more evidence: prose is easy to mistake
    # for a grid, a drawn grid is not.
    if table.method == "alignment":
        if table.n_rows < 3:
            return False, "whitespace table with fewer than three rows"
        wide_rows = sum(1 for r in cells if sum(1 for c in r if c and c.strip()) >= 3)
        if wide_rows < 2:
            return False, "fewer than two rows with three populated cells"
    return True, ""


def _ruled_candidates(hbands, vbands, lines, body_size):
    """Group rules that overlap into rectangular clusters."""
    cands = []
    used_v = set()
    used_h = set()
    for hi, (y, hlo, hhi) in enumerate(hbands):
        span_v = [
            (vi, v) for vi, v in enumerate(vbands)
            if v[1] <= y <= v[2] and v[0] >= hlo - 1.5 and v[0] <= hhi + 1.5
        ]
        if len(span_v) >= 2 and hi not in used_h:
            cands.append((y, hlo, hhi, [v for _, v in span_v]))
            used_h.add(hi)
            for vi, _ in span_v:
                used_v.add(vi)
    if not cands:
        return []
    # merge candidates that share a vertical band into one table region
    merged = []
    for cand in cands:
        placed = False
        for m in merged:
            if m[3] and cand[3] and _shares_v(m[3], cand[3]):
                m[0] = min(m[0], cand[0])
                m[1] = min(m[1], cand[1])
                m[2] = max(m[2], cand[2])
                m[3] = m[3] + [v for v in cand[3] if v not in m[3]]
                placed = True
                break
        if not placed:
            merged.append([cand[0], cand[1], cand[2], list(cand[3])])
    out = []
    for m in merged:
        ys = [h[0] for h in hbands if m[1] - 1.5 <= h[1] and h[2] <= m[2] + 1.5]
        ys = [y for y in ys if abs(y - m[0]) < 400]
        out.append({"y_lo": m[0], "y_hi": m[0], "x_lo": m[1], "x_hi": m[2],
                    "v": sorted({round(v[0], 2) for v in m[3]})})
    return out


def _shares_v(a, b):
    ax = {round(v[0], 1) for v in a}
    bx = {round(v[0], 1) for v in b}
    return len(ax & bx) >= 1


def _build_ruled(cand, lines, page_number):
    x_edges = cand["v"]
    if len(x_edges) < 2:
        return None
    x_lo, x_hi = min(x_edges), max(x_edges)
    inside = [l for l in lines if l.x0 >= x_lo - 3 and l.x1 <= x_hi + 3]
    if not inside:
        return None
    table = Table(page_number)
    table.method = "ruled"
    table.x_edges = x_edges
    # rows are defined by the horizontal bands that actually cross this span
    ys = sorted({round(l.y0, 2) for l in inside})
    rows = _group_rows(inside)
    table.lines = inside
    table.rows = _rows_from_edges(rows, x_edges)
    table.n_rows = len(table.rows)
    table.n_cols = max(1, len(x_edges) - 1)
    y_lo = min(l.y0 for l in inside)
    y_hi = max(l.y1 for l in inside)
    table.bbox = [x_lo, y_lo, x_hi, y_hi]
    table.cells = _cells_bbox(rows, x_edges)
    table.note = "grid recovered from drawn rules"
    return table


def _group_rows(lines, tol_ratio=0.45):
    """Group lines of a table region into visual rows."""
    ordered = sorted(lines, key=lambda l: -l.baseline)
    rows = []
    cur = []
    last = None
    for line in ordered:
        if last is not None:
            tol = max(1.2, tol_ratio * max(line.size, last.size))
            if abs(line.baseline - last.baseline) > tol:
                rows.append(cur)
                cur = []
        cur.append(line)
        last = line
    if cur:
        rows.append(cur)
    out = []
    for r in rows:
        cells = []
        for line in sorted(r, key=lambda l: l.x0):
            cells.append(line)
        out.append(cells)
    return out


def _rows_from_edges(rows, x_edges):
    from .segments import text_of_glyphs

    grid = []
    for row in rows:
        cells = [""] * (len(x_edges) - 1)
        buckets = [[] for _ in range(len(x_edges) - 1)]
        for line in row:
            centre = 0.5 * (line.x0 + line.x1)
            idx = 0
            for i in range(len(x_edges) - 1):
                if x_edges[i] <= centre < x_edges[i + 1]:
                    idx = i
                    break
            else:
                idx = len(x_edges) - 2 if centre >= x_edges[-1] else 0
            buckets[idx].extend(line.glyphs)
        for i, gl in enumerate(buckets):
            cells[i] = text_of_glyphs(gl).strip()
        grid.append(cells)
    return grid


def _cells_bbox(rows, x_edges):
    cells = []
    for ri, row in enumerate(rows):
        for line in row:
            centre = 0.5 * (line.x0 + line.x1)
            ci = 0
            for i in range(len(x_edges) - 1):
                if x_edges[i] <= centre < x_edges[i + 1]:
                    ci = i
                    break
            else:
                ci = len(x_edges) - 2
            cells.append({
                "r": ri, "c": ci, "text": line.text,
                "bbox": [round(line.x0, 2), round(line.y0, 2),
                         round(line.x1, 2), round(line.y1, 2)],
            })
    return cells


# ---------------------------------------------------------------------------
# alignment-based tables
# ---------------------------------------------------------------------------

def _alignment_groups(lines, body_size):
    """Maximal runs of lines whose *adjacent* pairs share two or more gaps.

    Judging adjacency instead of the whole run keeps a distant paragraph from
    poisoning a table: one bad neighbour breaks the run locally and the table
    survives intact.
    """
    ordered = sorted(lines, key=lambda l: (-round(l.baseline, 1), l.x0))
    runs = []
    cur = []
    for i in range(len(ordered) - 1):
        a, b = ordered[i], ordered[i + 1]
        vgap = a.y0 - b.y1
        size = max(a.size, b.size)
        ok = -2.0 * size <= vgap <= 2.4 * size
        if ok and len(_common_gaps([a, b], body_size)) >= 2:
            if not cur:
                cur = [a]
            cur.append(b)
        else:
            if len(cur) >= 2:
                runs.append(cur)
            cur = []
    if len(cur) >= 2:
        runs.append(cur)
    return runs


def _common_gaps(group, body_size):
    """x positions where every line in the group has a wide gap.

    The minimum gap scales with the body size: a justified paragraph has small
    inter-word gaps everywhere, while a table column boundary is at least one
    em of white space running down several rows.  Without that floor, prose
    lines would happily form "tables".
    """
    if not group:
        return []
    floor = max(5.0, 0.85 * body_size)
    common = None
    for line in group:
        gaps = []
        glyphs = sorted(line.glyphs, key=lambda g: g.x0)
        for a, b in zip(glyphs, glyphs[1:]):
            gap = b.x0 - a.x1
            if gap >= floor:
                gaps.append((a.x1, b.x0))
        gaps = _merge(gaps)
        common = gaps if common is None else _intersect(common, gaps)
        if not common:
            return []
    return [0.5 * (a + b) for a, b in common]


def _merge(gaps, slack=0.5):
    if not gaps:
        return []
    items = sorted(gaps)
    out = [list(items[0])]
    for lo, hi in items[1:]:
        if lo <= out[-1][1] + slack:
            out[-1][1] = max(out[-1][1], hi)
        else:
            out.append([lo, hi])
    return [(a, b) for a, b in out]


def _intersect(a, b):
    out = []
    for lo1, hi1 in a:
        for lo2, hi2 in b:
            lo, hi = max(lo1, lo2), min(hi1, hi2)
            if hi - lo > 0:
                out.append((lo, hi))
    return _merge(out)


def _build_aligned(group, page_number, body_size):
    seps = _common_gaps(group, body_size)
    if len(seps) < 2:
        return None
    # cells are formed by splitting at the separator midpoints
    edges = [min(l.x0 for l in group)] + seps + [max(l.x1 for l in group)]
    rows = []
    cells = []
    for line in sorted(group, key=lambda l: -l.baseline):
        buckets = [""] * (len(edges) - 1)
        for chunk in _split_line(line, seps):
            centre = chunk[0]
            idx = 0
            for i in range(len(edges) - 1):
                if edges[i] <= centre < edges[i + 1]:
                    idx = i
                    break
            else:
                idx = len(edges) - 2
            buckets[idx] = (buckets[idx] + " " + chunk[1]).strip() if buckets[idx] else chunk[1]
        rows.append(buckets)
        for i, b in enumerate(buckets):
            if b:
                cells.append({"r": len(rows) - 1, "c": i, "text": b,
                              "bbox": None})
    non_empty = sum(1 for r in rows for c in r if c)
    if non_empty < 3 or len(rows) < 2:
        return None
    # a table needs at least one row where two or more cells carry content
    rich = sum(1 for r in rows if sum(1 for c in r if c) >= 2)
    if rich < 2:
        return None
    table = Table(page_number)
    table.method = "alignment"
    table.rows = rows
    table.cells = cells
    table.n_rows = len(rows)
    table.n_cols = max(len(r) for r in rows)
    table.x_edges = edges
    table.lines = sorted(group, key=lambda l: -l.baseline)
    table.bbox = [min(l.x0 for l in group), min(l.y0 for l in group),
                  max(l.x1 for l in group), max(l.y1 for l in group)]
    table.note = "columns inferred from shared whitespace; no ruled grid present"
    return table


def _split_line(line, seps):
    from .segments import text_of_glyphs

    glyphs = sorted(line.glyphs, key=lambda g: g.x0)
    if not glyphs:
        return []
    chunks = []
    cur = [glyphs[0]]
    for g in glyphs[1:]:
        crosses = any(cur[-1].x1 <= s - 0.1 and g.x0 >= s + 0.1 for s in seps)
        if crosses:
            chunks.append(cur)
            cur = [g]
        else:
            cur.append(g)
    chunks.append(cur)
    out = []
    for chunk in chunks:
        text = text_of_glyphs(chunk).strip()
        if text:
            out.append((0.5 * (chunk[0].x0 + chunk[-1].x1), text))
    return out

"""Glyph segmentation: lines, words and spaces with geometry preserved.

This is the layer that decides where a word ends.  Getting the space
threshold right matters more than any later step, because a wrong space
silently corrupts every downstream token.
"""

from __future__ import annotations

import math
from collections import Counter

__all__ = ["Line", "Span", "build_lines", "page_stats", "median", "cluster_1d",
           "page_gutters", "text_of_glyphs"]


def median(values, default=0.0):
    vals = [v for v in values if v is not None]
    if not vals:
        return default
    vals.sort()
    n = len(vals)
    mid = n // 2
    if n % 2:
        return vals[mid]
    return 0.5 * (vals[mid - 1] + vals[mid])


def mode_float(values, default=0.0, rel_tol=0.02):
    """Most common value, clustered loosely (used for body font size)."""
    if not values:
        return default
    vals = sorted(values)
    best = (0, default)
    i = 0
    n = len(vals)
    while i < n:
        j = i
        while j + 1 < n and vals[j + 1] - vals[i] <= max(0.2, rel_tol * max(vals[i], 1.0)):
            j += 1
        count = j - i + 1
        if count > best[0]:
            centre = vals[(i + j) // 2]
            best = (count, centre)
        i = j + 1
    return best[1]


class Span:
    """A run of glyphs sharing one font and one size."""

    __slots__ = ("glyphs", "text", "x0", "x1", "size", "font", "bold", "italic")

    def __init__(self, glyphs):
        self.glyphs = glyphs
        self.text = "".join(g.text for g in glyphs)
        self.x0 = min(g.x0 for g in glyphs)
        self.x1 = max(g.x1 for g in glyphs)
        sizes = [g.size for g in glyphs]
        self.size = median(sizes)
        self.font = glyphs[0].font
        self.bold = any(getattr(g.font, "is_bold", lambda: False)() for g in glyphs) \
            if glyphs[0].font is not None else False
        self.italic = any(getattr(g.font, "is_italic", lambda: False)() for g in glyphs) \
            if glyphs[0].font is not None else False

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"<Span {self.text[:24]!r} {self.x0:.1f}-{self.x1:.1f}>"


class Line:
    """A typographic line: glyphs on one baseline, ordered left to right."""

    __slots__ = ("glyphs", "text", "x0", "x1", "y0", "y1", "baseline", "size",
                 "spans", "angle", "region", "column", "order", "space_hint")

    def __init__(self, glyphs, angle=0.0):
        self.glyphs = glyphs
        self.angle = angle
        self.x0 = min(g.x0 for g in glyphs)
        self.x1 = max(g.x1 for g in glyphs)
        self.y0 = min(g.y0 for g in glyphs)
        self.y1 = max(g.y1 for g in glyphs)
        self.baseline = median([g.baseline for g in glyphs])
        self.size = mode_float([round(g.size, 2) for g in glyphs], default=10.0)
        self.spans = []
        self.text = ""
        self.region = None
        self.column = None
        self.order = 0
        self.space_hint = 0
        self._build_text()

    # -- text assembly -----------------------------------------------------
    def _build_text(self):
        """Insert spaces where the visual gap demands one."""
        out = []
        spans = []
        cur = [self.glyphs[0]]
        prev = self.glyphs[0]
        for g in self.glyphs[1:]:
            same_font = g.font is prev.font
            same_size = abs(g.size - prev.size) < max(0.35, 0.09 * max(prev.size, 1.0))
            gap = g.x0 - prev.x1
            # A new span starts when the font changes OR a wide gap appears,
            # because a gap is exactly where a space belongs.
            if not same_font or not same_size or gap > 0.55 * max(prev.size, g.size):
                spans.append(cur)
                cur = [g]
            else:
                cur.append(g)
            out.append(g)
            prev = g
        spans.append(cur)
        text_parts = []
        prev = self.glyphs[0]
        for g in self.glyphs[1:]:
            gap = g.x0 - prev.x1
            base = max(prev.size, g.size, 1.0)
            if self._needs_space(prev, g, gap, base):
                text_parts.append(" ")
            text_parts.append(g.text)
            prev = g
        self.text = self.glyphs[0].text + "".join(text_parts)
        self.spans = [Span(sp) for sp in spans if sp]

    @staticmethod
    def _needs_space(prev, cur, gap, base):
        if prev.text == " " or cur.text == " ":
            return False
        if gap <= 0:
            # Slight overlap happens with kerning pairs and italic correction.
            return False
        # Glyph boxes here span the *advance*, not the ink, so this gap is the
        # real inter-character spacing.  Word gaps sit at ~0.25 em and letter
        # pairs at 0-0.06 em, which leaves 0.16 em a safe dividing line.
        return gap > 0.16 * base

    def word_count(self):
        return len([w for w in self.text.split() if w])

    def avg_gap(self):
        gaps = []
        for a, b in zip(self.glyphs, self.glyphs[1:]):
            gaps.append(max(0.0, b.x0 - a.x1))
        return median(gaps)

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"<Line y={self.baseline:.1f} {self.text[:30]!r}>"


def text_of_glyphs(glyphs):
    """Join glyphs into text using the same space rule as :class:`Line`."""
    if not glyphs:
        return ""
    glyphs = sorted(glyphs, key=lambda g: (g.baseline, g.x0))
    parts = [glyphs[0].text]
    prev = glyphs[0]
    for g in glyphs[1:]:
        base = max(prev.size, g.size, 1.0)
        if Line._needs_space(prev, g, g.x0 - prev.x1, base):
            parts.append(" ")
        parts.append(g.text)
        prev = g
    return "".join(parts)


def cluster_1d(values, tol):
    idx = sorted(range(len(values)), key=lambda i: values[i])
    clusters = []
    cur = []
    cur_start = None
    for i in idx:
        v = values[i]
        if cur and v - cur_start > tol:
            clusters.append(cur)
            cur = []
        if not cur:
            cur_start = v
        cur.append(i)
    if cur:
        clusters.append(cur)
    return clusters


def _merge_iv(intervals, slack=0.0):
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


def page_gutters(glyphs, min_width=None, bin_size=1.0, max_ratio=0.22):
    """Find real column gutters from an ink profile that is normalised by itself.

    The profile is the vertical ink each x band carries, divided by the page's
    busiest band.  A gutter stays low even when a full-width title crosses it,
    because only the title's few lines reach it while every line fills the
    columns.  The profile is smoothed so a single sparse bin cannot cut a run in
    two, and a candidate must carry real ink on *both* sides occupying the same
    vertical range -- that is what rules out the ragged right margin.

    ``bin_size`` is accepted for backward compatibility and unused.
    """
    inks = [g for g in glyphs if g.text and g.text.strip()]
    if len(inks) < 20:
        return []
    if min_width is None:
        body = mode_float([round(g.size, 1) for g in inks], default=10.0)
        # Table cell gaps are narrow; a real gutter spans about one em.
        min_width = max(10.0, 0.9 * body)
    else:
        body = mode_float([round(g.size, 1) for g in inks], default=10.0)
    x_lo = min(g.x0 for g in inks)
    x_hi = max(g.x1 for g in inks)
    content_width = x_hi - x_lo
    if content_width < 80:
        return []
    step = max(0.5, content_width / 1200.0)
    nbins = int(content_width / step) + 2
    prof = [0.0] * nbins
    for g in inks:
        a = int((g.x0 - x_lo) / step)
        b = int((g.x1 - x_lo) / step)
        if b < a:
            b = a
        if b - a > 400:
            b = a + 400
        span = g.y1 - g.y0
        for i in range(max(0, a), min(nbins - 1, b) + 1):
            prof[i] += span
    peak = max(prof) or 1.0
    ratios = [p / peak for p in prof]
    # smooth: a band counts as blocked if either neighbour is blocked
    sm = list(ratios)
    for i in range(1, nbins - 1):
        if ratios[i - 1] > max_ratio or ratios[i + 1] > max_ratio:
            if ratios[i] < max_ratio * 0.5:
                sm[i] = max_ratio
    runs = []
    start = None
    for i, r in enumerate(sm):
        if r < max_ratio:
            if start is None:
                start = i
        else:
            if start is not None:
                runs.append((start, i - 1))
                start = None
    if start is not None:
        runs.append((start, nbins - 1))

    out = []
    for a, b in runs:
        lo = x_lo + a * step
        hi = x_lo + (b + 1) * step
        width = hi - lo
        if width < min_width or width > 0.45 * content_width:
            continue
        centre = 0.5 * (lo + hi)
        if not (x_lo + 4 < centre < x_hi - 4):
            continue
        left = [g for g in inks if g.x1 <= lo + 1.0]
        right = [g for g in inks if g.x0 >= hi - 1.0]
        if len(left) < 30 or len(right) < 30:
            continue
        ly0 = min(g.y0 for g in left)
        ly1 = max(g.y1 for g in left)
        ry0 = min(g.y0 for g in right)
        ry1 = max(g.y1 for g in right)
        smaller = min(ly1 - ly0, ry1 - ry0)
        overlap = min(ly1, ry1) - max(ly0, ry0)
        if smaller <= 0 or overlap < 0.5 * smaller:
            continue
        # A gutter has to run down a real column, not just past two rows: this
        # is what keeps a four-across author grid on a title page intact.
        text_height = max(g.y1 for g in inks) - min(g.y0 for g in inks)
        if smaller < max(6.0 * body, 0.18 * text_height):
            continue
        out.append((centre, width))
    return out


def build_lines(glyphs, stats=None):
    """Group glyphs into :class:`Line` objects, keeping the stream order.

    Horizontal text is clustered by baseline; rotated text is grouped
    separately because mixing the two scrambles every y comparison.
    """
    if not glyphs:
        return [], {}
    sizes = [g.size for g in glyphs if g.size > 0]
    base_size = mode_float([round(s, 1) for s in sizes], default=10.0)
    gutters = page_gutters(glyphs)
    # Split by writing direction first.
    buckets = {}
    for g in glyphs:
        ang = g.angle or 0.0
        key = round(ang / (math.pi / 2)) * 90
        buckets.setdefault(key, []).append(g)
    lines = []
    rotated = {}
    for angle, group in sorted(buckets.items(), key=lambda kv: -len(kv[1])):
        if angle != 0:
            rotated[angle] = group
            continue
        lines.extend(_build_horizontal(group, stats, base_size, gutters))
    return lines, rotated


def _rows_by_overlap(glyphs):
    """Group glyphs into rows by vertical overlap of their boxes.

    Baseline proximity alone cannot separate a superscript from the line above:
    a raised 0.42 em runs sits between the two baselines.  Box overlap can,
    because a superscript box still overlaps the body of its own line while two
    adjacent text lines of normal leading do not overlap at all.
    """
    ordered = sorted(glyphs, key=lambda g: -g.y1)
    rows = []
    for g in ordered:
        best = None
        best_ratio = 0.0
        for r in rows[-16:]:
            ov = min(r["y1"], g.y1) - max(r["y0"], g.y0)
            if ov <= 0:
                continue
            smaller = min(r["y1"] - r["y0"], g.y1 - g.y0)
            ratio = ov / smaller if smaller > 1e-6 else 0.0
            if ratio > best_ratio:
                best_ratio = ratio
                best = r
        if best is not None and best_ratio >= 0.5:
            best["glyphs"].append(g)
            if g.y0 < best["y0"]:
                best["y0"] = g.y0
            if g.y1 > best["y1"]:
                best["y1"] = g.y1
        else:
            rows.append({"y0": g.y0, "y1": g.y1, "glyphs": [g]})
    return [r["glyphs"] for r in rows]


def _build_horizontal(glyphs, stats=None, base_size=None, gutters=None):
    glyphs = sorted(glyphs, key=lambda g: (g.baseline, g.x0))
    if base_size is None:
        sizes = [g.size for g in glyphs if g.size > 0]
        base_size = mode_float([round(s, 1) for s in sizes], default=10.0)
    rows = _rows_by_overlap(glyphs)

    out = []
    for row in rows:
        row.sort(key=lambda g: g.x0)
        for group in _split_at_gutters(row, base_size, gutters or []):
            line = Line(group)
            if line.glyphs and line.text.strip():
                out.append(line)
    # Reading order within a single column is top-to-bottom: PDF y grows up.
    out.sort(key=lambda l: (-round(l.baseline, 1), l.x0))
    return out


_NUMERAL_ONLY = None


def _split_at_gutters(row, base_size, gutters):
    """Split one baseline row at real column gutters.

    Splitting on every wide gap would shred table rows into one line per cell,
    so only page-level gutters (and truly enormous gaps) are honoured here.
    """
    if len(row) < 2:
        return [row]
    size = max(base_size, median([g.size for g in row], default=base_size))
    gaps = [max(0.0, b.x0 - a.x1) for a, b in zip(row, row[1:])]
    med = median(gaps, default=0.0)
    # Only gutters are honoured, plus absurd gaps that cannot be a word space.
    # Splitting on every wide gap would cut table rows into one line per cell,
    # which destroys the table before the table detector ever sees it.
    hard = max(8.0 * size, 76.0)
    groups = []
    cur = [row[0]]
    for gap, a, b in zip(gaps, row, row[1:]):
        # A gutter splits a row only when the row's whitespace *contains* the
        # whole gutter band.  A full-width title merely crosses the gutter, and
        # cutting it there would split a word in half.
        at_gutter = any(
            a.x1 <= gc - gw * 0.5 + 0.5 and b.x0 >= gc + gw * 0.5 - 0.5
            for gc, gw in gutters
        )
        if at_gutter or gap > hard:
            groups.append(cur)
            cur = [b]
        else:
            cur.append(b)
    groups.append(cur)
    # A bare section number can be separated from its title by a wide skip;
    # keep the two together because they are one heading.
    global _NUMERAL_ONLY
    if _NUMERAL_ONLY is None:
        import re

        _NUMERAL_ONLY = re.compile(r"^(?:\d{1,2}(?:\.\d{1,2}){0,4}\.?|[IVX]{1,5}\.|[A-Z]\.)$")
    merged = []
    i = 0
    while i < len(groups):
        grp = groups[i]
        text = "".join(g.text for g in grp).strip()
        if len(grp) <= 2 and text and _NUMERAL_ONLY.match(text) and i + 1 < len(groups):
            groups[i + 1] = grp + groups[i + 1]
            i += 1
            continue
        if len(grp) <= 1:
            if merged:
                merged[-1].extend(grp)
            elif i + 1 < len(groups):
                groups[i + 1] = grp + groups[i + 1]
            i += 1
            continue
        merged.append(list(grp))
        i += 1
    return merged


def page_stats(glyphs, lines):
    sizes = [round(g.size, 2) for g in glyphs if g.size > 0.5]
    body = mode_float(sizes, default=10.0)
    leads = []
    for a, b in zip(lines, lines[1:]):
        d = a.baseline - b.baseline
        if 0 < d < 4 * body:
            leads.append(d)
    return {
        "body_size": body,
        "leading": median(leads, default=body * 1.2),
        "char_count": sum(len(g.text) for g in glyphs),
        "glyph_count": len(glyphs),
        "line_count": len(lines),
        "sizes": Counter(sizes).most_common(12),
    }

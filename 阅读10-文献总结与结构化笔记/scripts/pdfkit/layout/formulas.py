"""Formula and special-character handling.

The goal is *fidelity*, not LaTeX synthesis: every symbol that exists in the
PDF has to survive, and sub/superscript structure must stay visible so the
expression can still be read.  When a font supplies no Unicode mapping the
code point is emitted as ``U+FFFD`` plus its raw code and the run is flagged,
so a reader can tell a real symbol from a missing one.
"""

from __future__ import annotations

import unicodedata

from .segments import median

__all__ = ["detect_formulas", "linearise", "normalise_symbols"]

MATHISH = set(
    "=+-−±×÷·⋅∗<>≤≥≠≈≡∼≃≅∝∞∂∇∑∏∫∮√∈∉⊂⊃⊆⊇∪∩∧∨¬∀∃∅⊕⊗⊥∥→←↔⇒⇐⇔⟨⟩‖"
    "αβγδεζηθικλμνξπρστυφχψωΑΒΓΔΕΖΗΘΙΚΛΜΝΞΠΡΣΤΥΦΧΨΩℏℓ′″⁄"
)
SUPERSCRIPT_MAP = {
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5", "⁶": "6",
    "⁷": "7", "⁸": "8", "⁹": "9", "⁺": "+", "⁻": "-", "⁼": "=", "⁽": "(",
    "⁾": ")", "ⁿ": "n", "ⁱ": "i", "ᵃ": "a", "ᵇ": "b", "ᶜ": "c", "ᵈ": "d",
    "ᵉ": "e", "ᵏ": "k", "ᵐ": "m", "ᵒ": "o", "ᵖ": "p", "ʳ": "r", "ˢ": "s",
    "ᵗ": "t", "ᵘ": "u", "ᵛ": "v", "ʷ": "w", "ˣ": "x", "ʸ": "y", "ᶻ": "z",
}
SUBSCRIPT_MAP = {
    "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4", "₅": "5", "₆": "6",
    "₇": "7", "₈": "8", "₉": "9", "₊": "+", "₋": "-", "₌": "=", "₍": "(",
    "₎": ")", "ₐ": "a", "ₑ": "e", "ₒ": "o", "ₓ": "x", "ₕ": "h", "ₖ": "k",
    "ₗ": "l", "ₘ": "m", "ₙ": "n", "ₚ": "p", "ₛ": "s", "ₜ": "t",
}


def _classify_vertical(glyph, main_size, main_baseline):
    if main_size <= 0:
        return ""
    ratio = glyph.size / main_size
    offset = glyph.baseline - main_baseline
    if ratio < 0.92 and offset > 0.12 * main_size:
        return "sup"
    if ratio < 0.92 and offset < -0.12 * main_size:
        return "sub"
    return ""


def linearise(line, body_size=None):
    """Render one line as linear notation with ``^{}``/``_{}`` groups.

    Every glyph is emitted exactly once; nothing is dropped.
    """
    glyphs = [g for g in line.glyphs if g.text]
    if not glyphs:
        return "", {"sup": 0, "sub": 0}
    main_size = max(g.size for g in glyphs)
    weights = {}
    for g in glyphs:
        key = round(g.baseline, 1)
        weights[key] = weights.get(key, 0) + len(g.text)
    main_baseline = max(weights.items(), key=lambda kv: kv[1])[0]

    out = []
    buf = []
    state = {"cur": ""}
    counts = {"sup": 0, "sub": 0}

    def flush():
        if state["cur"] and buf:
            chunk = "".join(buf).strip()
            if chunk:
                out.append("^{" + chunk + "}" if state["cur"] == "sup" else "_{" + chunk + "}")
                counts[state["cur"]] += 1
        buf.clear()
        state["cur"] = ""

    def push(piece):
        target = buf if state["cur"] else out
        if piece == " " and target and target[-1].endswith(" "):
            return
        target.append(piece)

    prev = None
    for g in glyphs:
        kind = _classify_vertical(g, main_size, main_baseline)
        if kind != state["cur"]:
            flush()
            state["cur"] = kind
        if prev is not None:
            gap = g.x0 - prev.x1
            if gap > 0.16 * max(prev.size, g.size):
                push(" ")
        push(g.text)
        prev = g
    flush()
    return "".join(out), counts


def _symbol_ratio(glyphs):
    hits = 0
    for g in glyphs:
        t = g.text
        if len(t) == 1 and (t in MATHISH or unicodedata.category(t).startswith("Sm")):
            hits += 1
    return hits / max(1, len(glyphs))


def detect_formulas(lines, body_size, page_number, column_width=None):
    """Return formula records for one page (heuristic, clearly labelled)."""
    formulas = []
    if not lines:
        return formulas
    ordered = sorted(lines, key=lambda l: (-l.baseline, l.x0))
    groups = []
    cur = []
    for line in ordered:
        text = line.text.strip()
        glyphs = [g for g in line.glyphs if g.text.strip()]
        if not glyphs:
            continue
        math_font = sum(
            1 for g in glyphs
            if g.font is not None and getattr(g.font, "is_math", lambda: False)()
        )
        ratio = max(math_font / len(glyphs), _symbol_ratio(glyphs))
        has_relation = any(g.text in "=<>≤≥≠≈≡→⇒" for g in glyphs)
        looks_math = (
            (ratio >= 0.32 or (has_relation and ratio >= 0.10))
            and len(text) <= 160
            and not text.lower().startswith(("figure", "table", "algorithm"))
        )
        if looks_math:
            cur.append((line, ratio, has_relation))
        else:
            if cur:
                groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)

    for i, group in enumerate(groups, 1):
        lines_ = [g[0] for g in group]
        notations = []
        sup = sub = 0
        for l in lines_:
            text, counts = linearise(l, body_size)
            notations.append(text)
            sup += counts["sup"]
            sub += counts["sub"]
        notation = " ; ".join(notations)
        eqno = None
        for l in lines_:
            t = l.text.strip()
            if t.startswith("(") and t.endswith(")") and t[1:-1].strip().rstrip("ab").isdigit() \
                    and len(t) <= 8:
                eqno = t[1:-1].strip()
        max_ratio = max(g[1] for g in group)
        has_rel = any(g[2] for g in group)
        width = max(l.x1 for l in lines_) - min(l.x0 for l in lines_)
        display = bool(
            len(lines_) == 1 and has_rel and len(lines_[0].text.strip()) <= 110
            and (column_width is None or width < 0.9 * column_width)
        )
        formulas.append({
            "id": f"eq_{page_number}_{i}",
            "page": page_number,
            "bbox": [round(min(l.x0 for l in lines_), 2), round(min(l.y0 for l in lines_), 2),
                     round(max(l.x1 for l in lines_), 2), round(max(l.y1 for l in lines_), 2)],
            "text": " ".join(l.text for l in lines_).strip(),
            "notation": notation,
            "line_count": len(lines_),
            "math_ratio": round(max_ratio, 3),
            "has_relation": has_rel,
            "equation_number": eqno,
            "display_estimate": display,
            "script_groups": {"super": sup, "sub": sub},
            "fonts": sorted({getattr(g.font, "basefont", "") for l in lines_
                             for g in l.glyphs if g.font is not None})[:6],
        })
    return formulas


_LIGATURES = {
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi",
    "\ufb04": "ffl", "\ufb05": "st", "\ufb06": "st",
}


def normalise_symbols(text):
    """Fold explicit sub/superscript code points into notation, keep meanings.

    Typeset ligatures (fi, fl, ffi) are folded to their letters first: a note
    that quotes "speci\u201bc" is technically faithful but reads as mojibake to
    the person the note is for, and the folded form still normalises to the same
    string for verification.
    """
    out = []
    for ch in text:
        if ch in _LIGATURES:
            out.append(_LIGATURES[ch])
        elif ch in SUPERSCRIPT_MAP:
            out.append("^{" + SUPERSCRIPT_MAP[ch] + "}")
        elif ch in SUBSCRIPT_MAP:
            out.append("_{" + SUBSCRIPT_MAP[ch] + "}")
        else:
            out.append(ch)
    return unicodedata.normalize("NFC", "".join(out))

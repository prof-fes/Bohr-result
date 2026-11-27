"""Layout visualisation: draw what the parser decided, without a PDF renderer.

A page overlay is the cheapest way for a human to check a run: every block,
table grid and figure box is drawn in page coordinates, so a wrong reading
order or a mis-detected table is visible at a glance.  Pillow is optional; when
it is missing the caller is told instead of getting a blank file.
"""

from __future__ import annotations

import os

__all__ = ["draw_page_overlay", "available"]

_COLORS = {
    "heading": (200, 30, 30),
    "title": (150, 0, 120),
    "paragraph": (30, 90, 200),
    "caption": (200, 120, 0),
    "table": (0, 150, 90),
    "figure": (120, 60, 200),
    "meta": (140, 140, 140),
    "formula": (0, 140, 160),
}


def available():
    try:
        import PIL  # noqa: F401

        return True
    except Exception:
        return False


def draw_page_overlay(page_dict, out_path, scale=1.5, page_size=None):
    """Render one analysed page as a PNG with coloured block boxes."""
    try:
        from PIL import Image, ImageDraw
    except Exception:
        return False, "Pillow is not installed; overlay previews are unavailable"

    box = page_size or page_dict.get("crop_box") or [0, 0, 612, 792]
    x0, y0, x1, y1 = box
    w = max(1, int((x1 - x0) * scale))
    h = max(1, int((y1 - y0) * scale))
    img = Image.new("RGB", (w, h), (255, 255, 255))
    dr = ImageDraw.Draw(img)

    def tx(x):
        return int((x - x0) * scale)

    def ty(y):
        return int(h - (y - y0) * scale)

    for f in page_dict.get("figures", []):
        b = f.get("bbox") or [0, 0, 0, 0]
        dr.rectangle([tx(b[0]), ty(b[3]), tx(b[2]), ty(b[1])],
                     outline=_COLORS["figure"], width=2)

    for t in page_dict.get("tables", []):
        b = t.get("bbox") or [0, 0, 0, 0]
        dr.rectangle([tx(b[0]), ty(b[3]), tx(b[2]), ty(b[1])],
                     outline=_COLORS["table"], width=2)
        for xe in t.get("x_edges") or []:
            dr.line([tx(xe), ty(b[3]), tx(xe), ty(b[1])], fill=(0, 200, 120), width=1)

    for f in page_dict.get("formulas", []):
        b = f.get("bbox") or [0, 0, 0, 0]
        dr.rectangle([tx(b[0]), ty(b[3]), tx(b[2]), ty(b[1])],
                     outline=_COLORS["formula"], width=1)

    for b in page_dict.get("blocks", []):
        bb = b.get("bbox") or [0, 0, 0, 0]
        col = _COLORS.get(b.get("kind", "paragraph"), (60, 60, 60))
        dr.rectangle([tx(bb[0]), ty(bb[3]), tx(bb[2]), ty(bb[1])], outline=col, width=2)
        label = f"{b.get('order', 0)}"
        dr.text((tx(bb[0]) + 2, ty(bb[3]) + 1), label, fill=col)

    for m in page_dict.get("margin_text", []) or []:
        b = m.get("bbox") or [0, 0, 0, 0]
        dr.rectangle([tx(b[0]), ty(b[3]), tx(b[2]), ty(b[1])],
                     outline=(120, 120, 120), width=1)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    img.save(out_path)
    return True, out_path

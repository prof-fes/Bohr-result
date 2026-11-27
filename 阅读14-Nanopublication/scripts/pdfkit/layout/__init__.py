"""Page and document analysis: the public entry point of the layout engine."""

from __future__ import annotations

import hashlib
import re

from ..content import interpret_page
from .formulas import detect_formulas, normalise_symbols
from .ordering import assemble_blocks, build_reading_order
from .segments import build_lines, mode_float, page_stats
from .structure import (
    assign_headings,
    caption_info,
    detect_figures,
    document_profile,
    find_front_matter,
    split_references,
)
from .tables import extract_tables

__all__ = ["analyze_page", "analyze_document", "blocks_to_markdown"]

SCHEMA_VERSION = "1.0"


def analyze_page(doc, page, body_size=10.0, leading=12.0, fonts_cache=None,
                 tables_enabled=True):
    """Analyse one page and return a JSON-ready dictionary."""
    content = interpret_page(doc, page, fonts_cache)
    lines, rotated = build_lines(content.glyphs)
    stats = page_stats(content.glyphs, lines)
    box = page.cropbox or page.mediabox or (0.0, 0.0, 612.0, 792.0)
    page_size = [round(box[2] - box[0], 2), round(box[3] - box[1], 2)]

    regions, ordered = build_reading_order(lines, body_size, leading, box)
    blocks = assemble_blocks(ordered, body_size, leading)
    for i, b in enumerate(blocks):
        b.page = page.number
        b.index = i
        b.order = i
        b.id = f"p{page.number}_b{i + 1}"
        b.column = _column_of(b, regions)
        b.text = normalise_symbols(b.text).strip()
        info = caption_info(b.text)
        if info:
            b.kind = "caption"
            b.meta["caption"] = {"target": info[0], "number": info[1], "body": info[2]}

    tables = []
    table_line_ids = set()
    if tables_enabled:
        tables = extract_tables(content, lines, body_size, page.number, box)
        for t in tables:
            table_line_ids.update(id(l) for l in t.lines)
    for b in blocks:
        if not table_line_ids:
            break
        owned = sum(1 for l in b.lines if id(l) in table_line_ids)
        if b.lines and owned / len(b.lines) >= 0.6:
            b.kind = "table"
            b.meta["table_ids"] = [t.id for t in tables
                                   if _overlaps(t.bbox, b.bbox())]

    width = box[2] - box[0]
    formulas = detect_formulas(lines, body_size, page.number, width)
    figures = detect_figures(blocks, content, page.number, box, body_size)

    margin = _margin_text(rotated, box)
    unmapped = 0
    fonts_used = []
    seen_fonts = set()
    for g in content.glyphs:
        f = g.font
        if f is not None and id(f) not in seen_fonts:
            seen_fonts.add(id(f))
            fonts_used.append(f.describe())
            unmapped += len(getattr(f, "unmapped", ()))
    for f in fonts_used:
        pass

    page_dict = {
        "page": page.number,
        "label": page.label if page.label is not None else str(page.number),
        "size": page_size,
        "rotation": page.rotation,
        "media_box": [round(v, 2) for v in (page.mediabox or box)],
        "crop_box": [round(v, 2) for v in box],
        "stats": {
            "glyphs": len(content.glyphs),
            "lines": len(lines),
            "blocks": len(blocks),
            "chars": stats.get("char_count", 0),
            "body_size": round(stats.get("body_size", body_size), 2),
            "leading": round(stats.get("leading", leading), 2),
            "operators": content.ops_seen,
            "regions": len(regions),
        },
        "text_layer": bool(content.glyphs),
        "blocks": [block_dict(b) for b in blocks],
        "tables": [t.to_dict() for t in tables],
        "formulas": formulas,
        "figures": figures,
        "margin_text": margin,
        "fonts": fonts_used,
        "unmapped_glyph_codes": unmapped,
        "warnings": list(content.warnings),
    }
    return page_dict


def _overlaps(a, b):
    return not (a[2] < b[0] or a[0] > b[2] or a[3] < b[1] or a[1] > b[3])


def _column_of(block, regions):
    for reg in regions:
        if block.x0 >= reg.x0 - 2 and block.x1 <= reg.x1 + 2 \
                and block.y0 >= reg.y0 - 2 and block.y1 <= reg.y1 + 2:
            return reg.order
    best = None
    best_area = 0.0
    for reg in regions:
        ox = min(block.x1, reg.x1) - max(block.x0, reg.x0)
        oy = min(block.y1, reg.y1) - max(block.y0, reg.y0)
        if ox > 0 and oy > 0 and ox * oy > best_area:
            best, best_area = reg.order, ox * oy
    return best


def _margin_text(rotated, box):
    """Text set at 90/270 degrees -- stamps, marginalia, rotated table headers."""
    out = []
    for angle, glyphs in sorted(rotated.items(), key=lambda kv: -len(kv[1])):
        if not glyphs:
            continue
        ordered = sorted(glyphs, key=lambda g: (-g.x0 if angle in (90, -270) else g.x0,
                                                -g.baseline))
        text = "".join(g.text for g in ordered).strip()
        if not text:
            continue
        out.append({
            "angle": angle,
            "bbox": [round(min(g.x0 for g in glyphs), 2), round(min(g.y0 for g in glyphs), 2),
                     round(max(g.x1 for g in glyphs), 2), round(max(g.y1 for g in glyphs), 2)],
            "text": text[:400],
            "chars": len(glyphs),
        })
    return out


def block_dict(b):
    d = {
        "id": b.id,
        "page": b.page,
        "order": b.order,
        "kind": b.kind,
        "level": b.level,
        "column": b.column,
        "bbox": b.bbox(),
        "text": b.text,
        "size": round(b.size, 2),
        "bold": bool(b.bold),
        "italic": bool(b.italic),
        "lines": len(b.lines),
    }
    if b.meta:
        d["meta"] = b.meta
    return d


# ---------------------------------------------------------------------------
# document level
# ---------------------------------------------------------------------------

def analyze_document(doc, tables_enabled=True, ocr=None, progress=None):
    """Analyse every page, then derive document-level structure."""
    pages = doc.pages()
    labels = doc.page_labels()
    for pg in pages:
        pg.label = labels.get(pg.index)

    fonts_cache = {}
    # First pass: per-page typography, to learn the document body size.
    raw_pages = []
    stats_list = []
    for pg in pages:
        data = analyze_page(doc, pg, 10.0, 12.0, fonts_cache, tables_enabled=False)
        raw_pages.append(data)
        stats_list.append(data["stats"])
        if progress:
            progress(pg.number, len(pages))
    body_size, leading = document_profile(stats_list)

    # Second pass: only the pages whose typography differs need a rebuild.
    # The tolerance is relative, because a fixed 0.15 pt is smaller than the
    # rounding of the document estimate: a page left in the first pass keeps
    # body_size=10.0 from the defaults, and every 10.9 pt body line then looks
    # "bigger than the body" to the heading splitter, which shreds the
    # paragraph into one block per line.
    tol = max(0.15, 0.02 * body_size)
    pages_out = []
    for pg, pre in zip(pages, raw_pages):
        if abs(pre["stats"]["body_size"] - body_size) < tol and tables_enabled:
            data = analyze_page(doc, pg, body_size, leading, fonts_cache,
                                tables_enabled=tables_enabled)
        else:
            data = pre
            data["stats"]["body_size"] = round(body_size, 2)
            data["stats"]["leading"] = round(leading, 2)
        pages_out.append(data)

    all_blocks = _AllBlocks()
    for pdata in pages_out:
        for bd in pdata["blocks"]:
            blk = _Proxy(bd)
            all_blocks.append(blk)

    assign_headings(all_blocks.items, body_size, len(pages_out))
    for blk in all_blocks.items:
        blk.sync()
    front = find_front_matter(all_blocks.items, body_size, len(pages_out))
    _demote_front_matter(all_blocks.items, front)
    _drop_title_page_tables(pages_out, front)
    for blk in all_blocks.items:
        blk.refresh()
    references = split_references(all_blocks.items)
    for blk in all_blocks.items:
        blk.sync()
    abstract_block = _abstract_block(all_blocks.items)
    keywords = front.get("keywords") or []

    outline = []
    stack = []
    for blk in all_blocks.items:
        if blk.kind != "heading":
            continue
        node = {
            "id": blk.id,
            "level": blk.level,
            "title": blk.text.strip(),
            "page": blk.page,
            "bbox": blk.bbox(),
            "children": [],
        }
        while stack and stack[-1]["level"] >= node["level"]:
            stack.pop()
        if stack:
            stack[-1]["children"].append(node)
        else:
            outline.append(node)
        stack.append(node)

    tables = [t for p in pages_out for t in p["tables"]]
    formulas = [f for p in pages_out for f in p["formulas"]]
    figures = [f for p in pages_out for f in p["figures"]]

    quality = _quality(pages_out, doc)
    markdown = blocks_to_markdown(pages_out, front, references)

    return {
        "schema_version": SCHEMA_VERSION,
        "page_count": len(pages_out),
        "typography": {"body_size": body_size, "leading": leading},
        "front_matter": {
            "title": front.get("title"),
            "authors": front.get("authors") or [],
            "abstract": front.get("abstract"),
            "abstract_block_id": abstract_block.id if abstract_block else None,
            "keywords": keywords,
        },
        "outline": outline,
        "headings": [
            {"id": b.id, "level": b.level, "text": b.text.strip(), "page": b.page,
             "bbox": b.bbox()} for b in all_blocks.items if b.kind == "heading"
        ],
        "pages": pages_out,
        "tables": tables,
        "formulas": formulas,
        "figures": figures,
        "references": references,
        "markdown": markdown,
        "quality": quality,
    }


class _Proxy:
    """Mutable view over a block dictionary, so structure code stays simple."""

    __slots__ = ("d", "id", "page", "kind", "level", "text", "x0", "y0", "x1", "y1",
                 "size", "bold", "italic", "meta", "lines")

    def __init__(self, d):
        self.d = d
        self.id = d["id"]
        self.page = d.get("page")
        self.kind = d["kind"]
        self.level = d.get("level", 0)
        self.text = d.get("text", "")
        bb = d.get("bbox") or [0, 0, 0, 0]
        self.x0, self.y0, self.x1, self.y1 = bb
        self.size = d.get("size", 10.0)
        self.bold = d.get("bold", False)
        self.italic = d.get("italic", False)
        self.meta = d.get("meta", {})
        self.lines = []

    def bbox(self):
        return [self.x0, self.y0, self.x1, self.y1]

    def sync(self):
        self.d["kind"] = self.kind
        self.d["level"] = self.level
        if self.meta:
            self.d["meta"] = self.meta

    def refresh(self):
        """Re-read the dict after a later stage edited it directly."""
        self.kind = self.d["kind"]
        self.level = self.d.get("level", 0)
        self.meta = self.d.get("meta", {})


class _AllBlocks:
    def __init__(self):
        self.items = []

    def append(self, b):
        self.items.append(b)


def _iter_block_dicts(pages_out):
    for p in pages_out:
        for bd in p["blocks"]:
            yield bd


def _demote_front_matter(blocks, front):
    """Everything above the abstract is title-page furniture, not a section."""
    abstract_id = front.get("abstract_block_id")
    title_id = front.get("title_block_id")
    cutoff_y = None
    cutoff_page = 1
    for b in blocks:
        if b.id == abstract_id:
            cutoff_y = b.y0
            cutoff_page = b.page
            break
    for b in blocks:
        if b.kind != "heading":
            continue
        if b.id == title_id:
            b.kind = "title"
            b.level = 0
            continue
        if b.id == abstract_id or re.match(r"^\s*abstract\b", b.text or "", re.I):
            continue
        if cutoff_y is not None and b.page == cutoff_page and b.y0 >= cutoff_y:
            b.kind = "meta"
            b.level = 0


def _drop_title_page_tables(pages_out, front):
    """A multi-column author grid is not a table.

    Anything above the abstract on page one is title-page furniture; calling it
    a table is worse than missing a real table that happens to live there.
    """
    abstract_id = front.get("abstract_block_id")
    cutoff = None
    for p in pages_out:
        if p["page"] != 1:
            continue
        for b in p["blocks"]:
            if b["id"] == abstract_id:
                cutoff = b["bbox"][3]
                break
    if cutoff is None:
        return []
    kept_ids = set()
    dropped = []
    for p in pages_out:
        if p["page"] != 1:
            kept_ids.update(t["id"] for t in p["tables"])
            continue
        survivors = []
        for t in p["tables"]:
            bbox = t.get("bbox") or [0, 0, 0, 0]
            if bbox[3] > cutoff:
                dropped.append({"table_id": t["id"], "page": 1,
                                "reason": "title-page region above the abstract",
                                "bbox": bbox})
            else:
                survivors.append(t)
                kept_ids.add(t["id"])
        p["tables"] = survivors
    for p in pages_out:
        if p["page"] != 1:
            continue
        for b in p["blocks"]:
            md = b.get("meta") or {}
            ids = md.get("table_ids")
            if not ids:
                continue
            ids = [i for i in ids if i in kept_ids]
            if ids:
                md["table_ids"] = ids
            else:
                md.pop("table_ids", None)
                if b["kind"] == "table":
                    b["kind"] = "paragraph"
    return dropped


def _abstract_block(blocks):
    for b in blocks:
        low = (b.text or "").strip().lower()
        if low.startswith("abstract"):
            return b
    return None


def _quality(pages_out, doc):
    total_chars = sum(p["stats"]["chars"] for p in pages_out)
    empty_pages = [p["page"] for p in pages_out if not p.get("text_layer")]
    warnings = []
    for p in pages_out:
        for w in p.get("warnings") or []:
            warnings.append({"page": p["page"], "warning": w})
    unmapped = sum(p.get("unmapped_glyph_codes", 0) for p in pages_out)
    body = sum(p["stats"]["body_size"] for p in pages_out) or 1.0
    return {
        "chars_extracted": total_chars,
        "chars_per_page": round(total_chars / max(1, len(pages_out)), 1),
        "pages_without_text": empty_pages,
        "unmapped_glyph_codes": unmapped,
        "block_coverage": _coverage(pages_out),
        "warnings": warnings[:60],
        "warning_count": len(warnings),
        "repaired_xref": bool(doc.repaired),
        "encrypted": bool(doc.encrypted),
        "checks": [],
    }


def _coverage(pages_out):
    """Share of characters that landed inside an ordered block or table cell."""
    placed = 0
    total = 0
    for p in pages_out:
        total += p["stats"]["chars"]
        for b in p["blocks"]:
            placed += len(re.sub(r"\s+", "", b.get("text", "")))
        for t in p["tables"]:
            for row in t.get("rows", []):
                for cell in row:
                    placed += len(re.sub(r"\s+", "", cell or ""))
    if not total:
        return 0.0
    return round(min(1.0, placed / total), 4)


def blocks_to_markdown(pages_out, front, references):
    out = []
    title = front.get("title")
    if title:
        out.append("# " + title.strip())
    authors = front.get("authors") or []
    if authors:
        out.append("*" + ", ".join(authors) + "*")
    abstract = front.get("abstract")
    if abstract:
        out.append("## Abstract\n\n" + abstract.strip())
    table_done = set()
    for p in pages_out:
        out.append(f"\n<!-- page {p['page']} -->\n")
        for b in p["blocks"]:
            text = (b.get("text") or "").strip()
            if b["kind"] == "heading":
                level = min(6, max(2, b.get("level", 2)))
                out.append("#" * level + " " + text)
                continue
            if b["kind"] == "table":
                for tid in b.get("meta", {}).get("table_ids", []):
                    if tid in table_done:
                        continue
                    table_done.add(tid)
                    td = next((t for t in p["tables"] if t["id"] == tid), None)
                    if td is not None:
                        out.append(_table_markdown(td))
                continue
            if not text:
                continue
            if b["kind"] == "caption":
                out.append("*" + text + "*")
            else:
                out.append(text)
    refs = references
    if refs:
        out.append("\n## References\n")
        for r in refs:
            label = f"[{r['number']}] " if r["number"] else "- "
            out.append(label + r["text"])
    return "\n\n".join(out)


def _table_markdown(table):
    rows = table.get("rows") or []
    if not rows:
        return f"*table {table['id']} (empty)*"
    header = rows[0]
    ncol = max(len(r) for r in rows)
    lines = []
    lines.append("| " + " | ".join(_cell(header, i) for i in range(ncol)) + " |")
    lines.append("|" + "|".join(["---"] * ncol) + "|")
    for row in rows[1:]:
        lines.append("| " + " | ".join(_cell(row, i) for i in range(ncol)) + " |")
    cap = f"\n\n*Table {table['id']} — reconstructed by {table['method']}*"
    return "\n".join(lines) + cap


def _cell(row, i):
    if i < len(row):
        return (row[i] or "").replace("|", "\\|")
    return ""


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()

#!/usr/bin/env python3
"""Round-trip self test: build a known PDF, parse it, check the result.

The fixture is generated here with a 60-line PDF writer, so the expected
content is known exactly: two columns, two heading levels, a ruled-free
(booktabs style) table, a caption, a line with a superscript, and a
hyphenated word across a line break.  Running this after any change tells you
immediately whether layout, order, tables or formulas regressed.
"""

from __future__ import annotations

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def _now():
    import time

    return time.time()


# ---------------------------------------------------------------------------
# a very small PDF writer (base-14 fonts, no embedding needed)
# ---------------------------------------------------------------------------

def _esc(s):
    return s.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


class PdfWriter:
    def __init__(self, width=612, height=792):
        self.w = width
        self.h = height
        self.ops = []
        self.fonts = {
            "F1": "/Helvetica-Bold",
            "F2": "/Times-Roman",
            "F3": "/Times-Italic",
            "F4": "/Helvetica",
        }

    def text(self, x, y, size, font, s):
        self.ops.append(
            f"BT /{font} {size} Tf 1 0 0 1 {x:.2f} {y:.2f} Tm ({_esc(s)}) Tj ET")

    def text_script(self, x, y, size, font, base, script, up=True):
        """Base run plus a raised/lowered run, using Ts for the offset."""
        rise = round(size * 0.42, 2) if up else round(-size * 0.22, 2)
        ss = round(size * 0.7, 2)
        self.ops.append(
            f"BT /{font} {size:.2f} Tf 1 0 0 1 {x:.2f} {y:.2f} Tm ({_esc(base)}) Tj "
            f"{rise:.2f} Ts /{font} {ss:.2f} Tf ({_esc(script)}) Tj 0 Ts ET")

    def rule(self, x, y, w, thickness=0.6):
        self.ops.append(f"0.4 g {x:.2f} {y:.2f} {w:.2f} {thickness:.2f} re f 0 g")

    def build(self):
        content = "\n".join(self.ops).encode("latin-1", "replace")
        objs = []
        objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
        objs.append(b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
        objs.append(
            (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {self.w} {self.h}] "
             f"/Resources << /Font << " +
             " ".join(f"/{k} {5 + i} 0 R" for i, k in enumerate(sorted(self.fonts))) +
             " >> >> /Contents 4 0 R >>").encode("latin-1"))
        objs.append(b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n"
                    + content + b"\nendstream")
        for i, key in enumerate(sorted(self.fonts)):
            base = self.fonts[key]
            objs.append(
                (f"<< /Type /Font /Subtype /Type1 /BaseFont {base} "
                 f"/Encoding /WinAnsiEncoding >>").encode("latin-1"))
        out = bytearray(b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for i, body in enumerate(objs, 1):
            offsets.append(len(out))
            out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
        xref = len(out)
        out += f"xref\n0 {len(objs) + 1}\n".encode()
        out += b"0000000000 65535 f \n"
        for off in offsets:
            out += f"{off:010d} 00000 n \n".encode()
        out += (f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
                f"startxref\n{xref}\n%%EOF\n").encode()
        return bytes(out)


LEFT = 72
RIGHT = 540
GUTTER = 306
COL_W = GUTTER - LEFT - 12

LINES_LEFT = [
    "Recent work on document understanding",
    "shows that reading order matters more",
    "than raw character accuracy: a perfect",
    "transcription in the wrong order still",
    "breaks every downstream task. We",
    "therefore measure order, structure and",
    "anchoring together, and treat any",
    "paragraph whose words were assembled",
    "across a column bound-",
    "ary as a layout failure rather than a",
    "reader failure. Our contribution is a",
]
LINES_RIGHT = [
    "Tables are rebuilt twice: once from",
    "drawn rules when a grid exists, and",
    "once from shared whitespace when it",
    "does not, which is what LaTeX",
    "booktabs tables require. Every",
    "emitted unit keeps its page, its",
    "bounding box and a verbatim quote, so",
    "a reader can confirm a claim against",
    "the original page instead of trusting",
    "a summary that may have smoothed the",
    "disagreement away. The same anchoring",
]


def build_fixture(path):
    w = PdfWriter()
    # title and author block, spanning both columns
    w.text(LEFT, 742, 17, "F1", "Reading Order Is Structure")
    w.text(LEFT, 724, 10.5, "F2", "A. Author, B. Author and C. Author")
    w.text(LEFT, 708, 9, "F3", "Institute for Document Analysis")
    # section heading + abstract, full width
    w.text(LEFT, 686, 12, "F1", "Abstract")
    w.text(LEFT, 670, 9.5, "F2",
           "We describe a parser that recovers reading order, section level, tables and")
    w.text(LEFT, 658, 9.5, "F2",
           "formulas from scholarly PDFs, and that anchors every claim to a page box.")

    # level-1 heading spanning the page
    w.text(LEFT, 634, 12, "F1", "1 Introduction")

    # two full-height columns
    y = 614
    for line in LINES_LEFT:
        w.text(LEFT, y, 9.5, "F2", line)
        y -= 11.5
    y = 614
    for line in LINES_RIGHT:
        w.text(GUTTER + 12, y, 9.5, "F2", line)
        y -= 11.5

    # full-width level-2 heading, then a table spanning the measure
    w.text(LEFT, 470, 10.5, "F1", "2.1 Measurement")
    w.text(LEFT, 454, 9.5, "F2",
           "We report the share of characters that landed inside an ordered block, and")
    w.text(LEFT, 442, 9.5, "F2",
           "the share of headings whose level we recovered from numbering alone.")

    top = 412
    w.text(LEFT, top + 22, 9, "F2", "Table 1: Reading order accuracy on three layouts.")
    w.rule(LEFT, top + 14, 230)
    cols = [LEFT, LEFT + 78, LEFT + 148, LEFT + 196]
    header = ["Layout", "Order", "Blocks", "Time"]
    row1 = ["single", "1.000", "214", "0.4s"]
    row2 = ["two-column", "0.997", "388", "0.9s"]
    row3 = ["scanned", "0.961", "302", "12.1s"]
    rows = [header, row1, row2, row3]
    yy = top + 4
    for r in rows:
        for x, cell in zip(cols, r):
            w.text(x, yy, 9, "F2", cell)
        yy -= 12
    w.rule(LEFT, yy + 4, 230)

    # formula with a superscript, full width, below the table
    w.text_script(LEFT, 336, 10, "F3", "score = 1 - ", "k", up=True)
    w.text(LEFT + 300, 336, 9, "F2", "(1)")
    w.text(LEFT, 320, 9.5, "F2", "where k counts layout errors on the page.")

    # references heading and entries
    w.text(LEFT, 288, 12, "F1", "References")
    w.text(LEFT, 270, 8.5, "F2", "[1] A. Author. Reading order revisited. In Proc. DocEng, 2021.")
    w.text(LEFT, 258, 8.5, "F2", "[2] B. Author. Table recovery from whitespace. J. Parsing, 2022.")
    with open(path, "wb") as fh:
        fh.write(w.build())
    return path


# ---------------------------------------------------------------------------
# the test
# ---------------------------------------------------------------------------

def run_selftest(verbose=False, workdir=None):
    import pdfkit
    from pdfkit.layout import analyze_document

    checks = []

    def check(name, cond, detail=""):
        checks.append((name, bool(cond), detail))
        if verbose:
            mark = "PASS" if cond else "FAIL"
            print(f"  [{mark}] {name}" + (f" -- {detail}" if detail and not cond else ""))
        return bool(cond)

    base = workdir or os.environ.get("PDFKIT_SELFTEST_DIR") or os.path.join(
        os.getcwd(), ".pdfkit-selftest")
    os.makedirs(base, exist_ok=True)
    tmpdir = os.path.join(base, "run-" + str(os.getpid()) + "-" + str(int(_now() * 1000) % 100000))
    os.makedirs(tmpdir, exist_ok=True)
    path = os.path.join(tmpdir, "fixture.pdf")
    build_fixture(path)
    if verbose:
        print(f"fixture: {path} ({os.path.getsize(path)} bytes)")

    doc = pdfkit.load(path)
    pages = doc.pages()
    check("pages found", len(pages) == 1, f"got {len(pages)}")
    res = analyze_document(doc)

    fm = res["front_matter"]
    check("title", (fm.get("title") or "").startswith("Reading Order Is Structure"),
          repr(fm.get("title")))
    check("abstract present", bool(fm.get("abstract")),
          repr((fm.get("abstract") or "")[:40]))
    check("authors found", len(fm.get("authors") or []) >= 1, repr(fm.get("authors")))

    headings = res["headings"]
    titles = [h["text"] for h in headings]
    check("section 1 Introduction", any("1 Introduction" in t for t in titles), repr(titles[:6]))
    check("section 2.1 Measurement", any("2.1 Measurement" in t for t in titles), repr(titles[:8]))
    lvls = {h["text"]: h["level"] for h in headings}
    one = next((v for k, v in lvls.items() if k.startswith("1 Introduction")), None)
    two = next((v for k, v in lvls.items() if k.startswith("2.1 Measurement")), None)
    check("heading hierarchy 1 < 2.1", one is not None and two is not None and two > one,
          f"1->{one} 2.1->{two}")

    page = res["pages"][0]
    blocks = page["blocks"]
    check("blocks extracted", len(blocks) >= 8, f"{len(blocks)} blocks")

    # reading order: inside the two-column band, every left-column block must
    # precede every right-column block
    band = [b for b in blocks if b["bbox"][1] > 480 and b["bbox"][3] < 640]
    left_orders = [b["order"] for b in band if b["bbox"][2] < GUTTER - 4]
    right_orders = [b["order"] for b in band if b["bbox"][0] > GUTTER + 4]
    check("two-column order", left_orders and right_orders
          and max(left_orders) < min(right_orders),
          f"left {left_orders} vs right {right_orders}")

    # the hyphenated word must be re-joined
    joined = " ".join(b["text"] for b in blocks)
    check("hyphenation re-joined", "boundary" in joined, joined[:120])

    tables = res["tables"]
    check("table detected", len(tables) >= 1, f"{len(tables)} tables")
    if tables:
        t = tables[0]
        check("table has 4 rows", t["n_rows"] >= 4, f"{t['n_rows']} rows")
        check("table has 4 columns", t["n_cols"] == 4, f"{t['n_cols']} cols")
        flat = [c for row in t["rows"] for c in row]
        check("table cell text", any("two-column" in c for c in flat), repr(flat[:8]))
        check("table header", any("Layout" in c for c in flat), repr(t["rows"][0]))

    formulas = res["formulas"]
    check("formula detected", len(formulas) >= 1, f"{len(formulas)}")
    if formulas:
        nota = " ".join(f["notation"] for f in formulas)
        check("superscript preserved", "^{" in nota, nota[:120])

    check("references parsed", len(res["references"]) >= 2, f"{len(res['references'])}")
    check("page count", res["page_count"] == 1, str(res["page_count"]))
    check("block coverage", (res["quality"]["block_coverage"] or 0) > 0.85,
          str(res["quality"]["block_coverage"]))
    check("every block anchored",
          all(b.get("id") and b.get("bbox") and b["page"] == 1 for b in blocks))
    check("bbox inside page",
          all(0 <= b["bbox"][0] and b["bbox"][2] <= 612 and 0 <= b["bbox"][1]
              and b["bbox"][3] <= 792 for b in blocks))

    passed = sum(1 for _n, ok, _d in checks if ok)
    total = len(checks)
    if verbose:
        print(f"\n{passed}/{total} checks passed")
        for name, ok, detail in checks:
            if not ok:
                print(f"  FAILED: {name} ({detail})")
    return passed == total


if __name__ == "__main__":
    ok = run_selftest(verbose=True)
    sys.exit(0 if ok else 1)

"""Content-stream interpreter: glyphs with geometry, plus path/image records.

The interpreter is deliberately tolerant.  A malformed operator is skipped and
counted, because one broken page must not lose the rest of the document.
"""

from __future__ import annotations

import math
import os
import time

from .fonts import PDFFont
from .objects import (
    NULL,
    Keyword,
    Name,
    PdfDict,
    PdfString,
    Ref,
    Stream,
    parse_object_at,
    tokenize,
)

__all__ = ["Glyph", "PageContent", "interpret_page"]

MAX_OPS = 4_000_000
MAX_FORM_DEPTH = 12
MAX_GLYPHS_PER_PAGE = 400_000
DEFAULT_PAGE_SECONDS = 20.0

# Set PDFKIT_DEBUG=1 to get an operator-rate heartbeat on stderr.
_DEBUG = bool(os.environ.get("PDFKIT_DEBUG"))


class Glyph:
    __slots__ = (
        "text", "x0", "y0", "x1", "y1", "baseline", "size", "font", "advance",
        "seq", "gray", "render", "rise", "scale", "angle",
    )

    def __init__(self, text, x0, y0, x1, y1, baseline, size, font, advance, seq,
                 gray=0.0, render=0, rise=0.0, scale=1.0, angle=0.0):
        self.text = text
        self.x0 = x0
        self.y0 = y0
        self.x1 = x1
        self.y1 = y1
        self.baseline = baseline
        self.size = size
        self.font = font
        self.advance = advance
        self.seq = seq
        self.gray = gray
        self.render = render
        self.rise = rise
        self.scale = scale
        self.angle = angle

    @property
    def cx(self):
        return (self.x0 + self.x1) / 2.0

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"<{self.text!r}@{self.x0:.1f},{self.baseline:.1f} sz={self.size:.1f}>"


class PageContent:
    __slots__ = ("glyphs", "segments", "rects", "images", "warnings", "ops_seen", "clip")

    def __init__(self):
        self.glyphs = []
        self.segments = []   # (x0, y0, x1, y1, width, gray)
        self.rects = []      # (x0, y0, x1, y1, gray, filled)
        self.images = []     # (x0, y0, x1, y1, name, width_px, height_px)
        self.warnings = []
        self.ops_seen = 0
        self.clip = None

    def text(self):
        return "".join(g.text for g in self.glyphs)

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"<PageContent glyphs={len(self.glyphs)} segs={len(self.segments)}>"


IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

_WS = b"\x00\t\n\x0c\r "
_DELIM = b"()<>[]{}/%"


def strip_inline_images(data: bytes) -> bytes:
    """Remove ``BI ... ID <binary> EI`` blocks before tokenizing.

    Binary image data contains arbitrary bytes, including ``(``, ``<`` and
    ``%``; letting the tokenizer see it corrupts every following operator.
    """
    if b"BI" not in data:
        return data
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        j = data.find(b"BI", i)
        if j < 0:
            out.extend(data[i:])
            break
        # 'BI' must be a standalone token
        before_ok = j == 0 or data[j - 1] in _WS or data[j - 1] in _DELIM
        k = j + 2
        after_ok = k >= n or data[k] in _WS or data[k] in _DELIM
        if not (before_ok and after_ok):
            out.extend(data[i:j + 2])
            i = j + 2
            continue
        # find the ID operator that opens the binary payload
        id_pos = -1
        scan = k
        while True:
            p = data.find(b"ID", scan)
            if p < 0 or p > j + 4096:
                break
            if (p == 0 or data[p - 1] in _WS or data[p - 1] in _DELIM) and \
               (p + 2 >= n or data[p + 2] in _WS or data[p + 2] in _DELIM):
                id_pos = p
                break
            scan = p + 2
        if id_pos < 0:
            out.extend(data[i:j + 2])
            i = j + 2
            continue
        payload_start = id_pos + 2
        if payload_start < n and data[payload_start] in _WS:
            payload_start += 1
        ei = payload_start
        found = -1
        while True:
            p = data.find(b"EI", ei)
            if p < 0:
                break
            prev = data[p - 1] if p > 0 else 0x20
            nxt = data[p + 2] if p + 2 < n else 0x20
            if prev in _WS and (nxt in _WS or nxt in _DELIM):
                found = p
                break
            ei = p + 2
        out.extend(data[i:j])
        if found < 0:
            i = n
            break
        i = found + 2
    return bytes(out)


def mult(m, n):
    """Matrix product ``m x n`` for affine tuples ``(a,b,c,d,e,f)``."""
    a1, b1, c1, d1, e1, f1 = m
    a2, b2, c2, d2, e2, f2 = n
    return (
        a1 * a2 + b1 * c2,
        a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2,
        c1 * b2 + d1 * d2,
        e1 * a2 + f1 * c2 + e2,
        e1 * b2 + f1 * d2 + f2,
    )


def apply(m, x, y):
    a, b, c, d, e, f = m
    return a * x + c * y + e, b * x + d * y + f


def _num(v, default=0.0):
    if isinstance(v, bool):
        return default
    if isinstance(v, (int, float)):
        return float(v)
    return default


class _GState:
    __slots__ = ("ctm", "font", "fontname", "size", "tc", "tw", "th", "tl", "rise",
                 "render", "gray", "stroke_gray", "lw")

    def __init__(self):
        self.ctm = IDENTITY
        self.font = None
        self.fontname = None
        self.size = 0.0
        self.tc = 0.0
        self.tw = 0.0
        self.th = 1.0
        self.tl = 0.0
        self.rise = 0.0
        self.render = 0
        self.gray = 0.0
        self.stroke_gray = 0.0
        self.lw = 1.0

    def copy(self):
        g = _GState()
        for k in self.__slots__:
            setattr(g, k, getattr(self, k))
        return g


class _Interpreter:
    def __init__(self, doc, page, out: PageContent, fonts_cache):
        self.doc = doc
        self.page = page
        self.out = out
        self.fonts_cache = fonts_cache
        self.gs = _GState()
        self.stack = []
        self.tm = IDENTITY
        self.tlm = IDENTITY
        self.seq = 0
        self.path = []          # list of subpaths, each a list of (x, y) device points
        self.cur = None
        self.form_stack = []
        self.ops = 0
        self.total_ops = 0
        self._pending_rect = None
        self._t0 = time.perf_counter()
        self.deadline = self._t0 + float(
            os.environ.get("PDFKIT_PAGE_SECONDS", DEFAULT_PAGE_SECONDS))

    # -- resources ---------------------------------------------------------
    def _resources(self, res=None):
        r = res
        if r is None:
            r = self.page.resources
        return r if isinstance(r, PdfDict) else PdfDict()

    def _font(self, name, res):
        fonts = self.doc.rdict(self._resources(res).get("Font")) or PdfDict()
        key = (id(fonts), str(name))
        if key in self.fonts_cache:
            return self.fonts_cache[key]
        fd = self.doc.rdict(fonts.get(str(name)))
        font = PDFFont(self.doc, fd, str(name)) if fd is not None else None
        self.fonts_cache[key] = font
        return font

    # -- glyph emission ----------------------------------------------------
    def _emit(self, s: bytes):
        gs = self.gs
        font = gs.font
        if font is None or not isinstance(s, (bytes, bytearray)):
            return
        if len(self.out.glyphs) > MAX_GLYPHS_PER_PAGE:
            return
        size = gs.size
        th = gs.th
        for code, text, cid in font.decode(bytes(s)):
            w = font.width_of(code)
            adv_text = (w / 1000.0) * size
            if font.font_matrix and font.subtype == "Type3":
                adv_text = w / 1000.0 * size
            # device-space footprint
            T = mult(self.tm, gs.ctm)
            x0, y0 = apply(T, 0.0, gs.rise)
            x1, y1 = apply(T, adv_text * th, gs.rise)
            asc = getattr(font, "ascent", 750.0) or 750.0
            desc = getattr(font, "descent", -250.0)
            if desc > 0:
                desc = -250.0
            ty_lo = (desc / 1000.0) * size + gs.rise
            ty_hi = (asc / 1000.0) * size + gs.rise
            _, ya = apply(T, 0.0, ty_lo)
            _, yb = apply(T, 0.0, ty_hi)
            scale = math.hypot(T[2], T[3]) or 1.0
            try:
                angle = math.atan2(T[1], T[0])
            except Exception:
                angle = 0.0
            glyph = Glyph(
                text=text if text else "",
                x0=min(x0, x1), y0=min(ya, yb), x1=max(x0, x1), y1=max(ya, yb),
                baseline=y0, size=abs(size) * scale,
                font=font, advance=adv_text * th,
                seq=self.seq, gray=gs.gray, render=gs.render,
                rise=gs.rise, scale=scale, angle=angle,
            )
            self.seq += 1
            if text:
                self.out.glyphs.append(glyph)
            # advance the text matrix
            shift = adv_text + gs.tc
            if code == 32 or (font.wide and code == 0x20):
                shift += gs.tw
            self.tm = mult((1.0, 0.0, 0.0, 1.0, shift, 0.0), self.tm)

    def _adjust(self, amount):
        shift = -(amount / 1000.0) * self.gs.size * self.gs.th
        self.tm = mult((1.0, 0.0, 0.0, 1.0, shift, 0.0), self.tm)

    # -- path helpers ------------------------------------------------------
    def _flush_path(self, close=False):
        segs = self.out.segments
        gs = self.gs
        try:
            width = max(0.01, abs(gs.lw)) * (math.hypot(*gs.ctm[:2]) or 1.0)
        except Exception:
            width = 0.5
        for sub in self.path:
            if len(sub) >= 2:
                for i in range(len(sub) - 1):
                    xa, ya = sub[i]
                    xb, yb = sub[i + 1]
                    segs.append((xa, ya, xb, yb, width, gs.gray))
                if close and sub[0] != sub[-1]:
                    xa, ya = sub[-1]
                    xb, yb = sub[0]
                    segs.append((xa, ya, xb, yb, width, gs.gray))
            elif len(sub) == 1:
                xa, ya = sub[0]
                segs.append((xa, ya, xa, ya, width, gs.gray))
        self.path = []
        self.cur = None

    def _flush_rects(self, filled):
        """Turn axis-aligned 4-point subpaths into rect records."""
        keep = []
        for sub in self.path:
            done = False
            if len(sub) == 4:
                xs = sorted({round(p[0], 3) for p in sub})
                ys = sorted({round(p[1], 3) for p in sub})
                if len(xs) == 2 and len(ys) == 2:
                    x0, x1 = xs
                    y0, y1 = ys
                    if (x1 - x0) > 0.05 and (y1 - y0) > 0.05:
                        self.out.rects.append((x0, y0, x1, y1, self.gs.gray, filled))
                        done = True
            if not done:
                keep.append(sub)
        self.path = keep
        self.cur = None
        if keep:
            self._flush_path()

    # -- operators ---------------------------------------------------------
    def run(self, data: bytes, res=None, depth=0):
        if depth > MAX_FORM_DEPTH:
            return
        doc = self.doc
        self._res = res
        data = strip_inline_images(data)
        from .objects import _as_number

        operands = []
        arr_depth = 0
        seen_here = self.out.ops_seen
        for tok in tokenize(data):
            self.ops += 1
            self.total_ops += 1
            if _DEBUG and self.total_ops % 2000 == 0:
                import sys as _sys
                _sys.stderr.write(
                    f"[pdfkit] ops={self.total_ops} t={time.perf_counter() - self._t0:.2f}s "
                    f"d={depth} glyphs={len(self.out.glyphs)} path={len(self.path)}\n")
                _sys.stderr.flush()
            if (self.total_ops & 0x3FF) == 0 and time.perf_counter() > self.deadline:
                self.out.warnings.append(
                    "page abandoned after the per-page time budget; output is partial")
                break
            if self.total_ops > MAX_OPS:
                self.out.warnings.append("operator budget exhausted; page truncated")
                break
            kind = tok.kind
            if kind in ("string", "name"):
                operands.append(tok)
                continue
            if kind == "op":
                v = tok.value
                if v == "[":
                    arr_depth += 1
                    continue
                if v == "]":
                    if arr_depth:
                        arr_depth -= 1
                    continue
                if v in ("<<", ">>"):
                    continue
                continue
            # kind == "word": either a number/boolean operand or an operator
            raw = bytes(tok.value)
            if raw in (b"true", b"false", b"null") or _as_number(raw) is not None:
                operands.append(tok)
                if len(operands) > 20000:
                    del operands[:-4096]
                continue
            op = raw.decode("latin-1", "replace")
            if op in ("R",) and len(operands) >= 2:
                operands.append(tok)
                continue
            try:
                self._dispatch(op, operands, res, depth)
            except Exception as exc:  # never lose a whole page to one op
                self.out.warnings.append(f"operator {op!r} failed: {exc}")
                if len(self.out.warnings) > 200:
                    break
            operands = []
            arr_depth = 0
        self.out.ops_seen = self.total_ops
        return

    def _dispatch(self, op, operands, res, depth):
        doc = self.doc
        gs = self.gs
        if op in ("q",):
            if len(self.stack) < 256:
                self.stack.append(gs.copy())
            return
        if op in ("Q",):
            if self.stack:
                self.gs = self.stack.pop()
            return
        if op == "cm":
            if len(operands) >= 6:
                m = tuple(_tok_num(operands[-6 + i]) for i in range(6))
                gs.ctm = mult(m, gs.ctm)
            return
        if op == "BT":
            self.tm = IDENTITY
            self.tlm = IDENTITY
            return
        if op == "ET":
            return
        if op == "Tf":
            if len(operands) >= 2:
                name = operands[-2]
                size = _tok_num(operands[-1])
                nm = str(name.value) if name.kind == "name" else "F"
                gs.fontname = nm
                gs.size = size
                gs.font = self._font(nm, res)
            return
        if op == "Tc":
            gs.tc = _tok_num(operands[-1]) if operands else 0.0
            return
        if op == "Tw":
            gs.tw = _tok_num(operands[-1]) if operands else 0.0
            return
        if op == "Tz":
            v = _tok_num(operands[-1]) if operands else 100.0
            gs.th = v / 100.0 if v else 1.0
            return
        if op == "TL":
            gs.tl = _tok_num(operands[-1]) if operands else 0.0
            return
        if op == "Ts":
            gs.rise = _tok_num(operands[-1]) if operands else 0.0
            return
        if op == "Tr":
            gs.render = int(_tok_num(operands[-1]) if operands else 0)
            return
        if op == "Tm":
            if len(operands) >= 6:
                self.tm = tuple(_tok_num(operands[-6 + i]) for i in range(6))
                self.tlm = self.tm
            return
        if op in ("Td", "TD"):
            if len(operands) >= 2:
                tx = _tok_num(operands[-2])
                ty = _tok_num(operands[-1])
                if op == "TD":
                    gs.tl = -ty
                self.tlm = mult((1.0, 0.0, 0.0, 1.0, tx, ty), self.tlm)
                self.tm = self.tlm
            return
        if op == "T*":
            self.tlm = mult((1.0, 0.0, 0.0, 1.0, 0.0, -gs.tl), self.tlm)
            self.tm = self.tlm
            return
        if op == "Tj":
            if operands:
                self._emit(_string_of(operands[-1]))
            return
        if op == "TJ":
            # operands holds the flat token run of the array in stream order
            for tok in operands:
                if tok.kind == "string":
                    self._emit(bytes(tok.value))
                elif tok.kind == "word":
                    from .objects import _as_number

                    n = _as_number(bytes(tok.value))
                    if n is not None:
                        self._adjust(float(n))
            return
        if op == "'":
            self.tlm = mult((1.0, 0.0, 0.0, 1.0, 0.0, -gs.tl), self.tlm)
            self.tm = self.tlm
            if operands:
                self._emit(_string_of(operands[-1]))
            return
        if op == '"':
            if len(operands) >= 3:
                gs.tw = _tok_num(operands[-3])
                gs.tc = _tok_num(operands[-2])
                self.tlm = mult((1.0, 0.0, 0.0, 1.0, 0.0, -gs.tl), self.tlm)
                self.tm = self.tlm
                self._emit(_string_of(operands[-1]))
            return
        # -- colour ------------------------------------------------------
        if op in ("g", "G"):
            v = _tok_num(operands[-1]) if operands else 0.0
            if op == "g":
                gs.gray = v
            else:
                gs.stroke_gray = v
            return
        if op in ("rg", "RG"):
            if len(operands) >= 3:
                r, gg, b = (_tok_num(operands[-3 + i]) for i in range(3))
                v = 0.299 * r + 0.587 * gg + 0.114 * b
                if op == "rg":
                    gs.gray = v
                else:
                    gs.stroke_gray = v
            return
        if op in ("k", "K"):
            if len(operands) >= 4:
                c, m, y, k = (_tok_num(operands[-4 + i]) for i in range(4))
                v = (1 - c) * (1 - m) * (1 - y) * (1 - k)
                v = 1.0 - v
                if op == "k":
                    gs.gray = v
                else:
                    gs.stroke_gray = v
            return
        if op == "cs" or op == "CS" or op == "sc" or op == "SC" or op == "scn" or op == "SCN":
            if operands:
                vals = [_tok_num(o) for o in operands if o.kind == "word"]
                if len(vals) == 1:
                    if op in ("cs", "sc", "scn"):
                        gs.gray = vals[0]
                    else:
                        gs.stroke_gray = vals[0]
                elif len(vals) >= 3:
                    v = 0.299 * vals[0] + 0.587 * vals[1] + 0.114 * vals[2]
                    if op in ("sc", "scn"):
                        gs.gray = v
                    else:
                        gs.stroke_gray = v
            return
        if op == "w":
            gs.lw = _tok_num(operands[-1]) if operands else 1.0
            return
        # -- paths -------------------------------------------------------
        if op == "m":
            if len(operands) >= 2:
                x = _tok_num(operands[-2]); y = _tok_num(operands[-1])
                dx, dy = apply(gs.ctm, x, y)
                self.cur = [(dx, dy)]
                self.path.append(self.cur)
            return
        if op == "l":
            if len(operands) >= 2:
                x = _tok_num(operands[-2]); y = _tok_num(operands[-1])
                dx, dy = apply(gs.ctm, x, y)
                if self.cur is None:
                    self.cur = [(dx, dy)]
                    self.path.append(self.cur)
                else:
                    self.cur.append((dx, dy))
            return
        if op in ("c", "v", "y"):
            # record only the end point; table ruling lines are straight anyway
            if len(operands) >= 2:
                x = _tok_num(operands[-2]); y = _tok_num(operands[-1])
                dx, dy = apply(gs.ctm, x, y)
                if self.cur is None:
                    self.cur = [(dx, dy)]
                    self.path.append(self.cur)
                else:
                    self.cur.append((dx, dy))
            return
        if op == "re":
            if len(operands) >= 4:
                x = _tok_num(operands[-4]); y = _tok_num(operands[-3])
                w = _tok_num(operands[-2]); h = _tok_num(operands[-1])
                pts = [apply(gs.ctm, x, y), apply(gs.ctm, x + w, y),
                       apply(gs.ctm, x + w, y + h), apply(gs.ctm, x, y + h)]
                self.path.append(pts)
                self.cur = None
            return
        if op in ("S", "s", "B", "B*", "b", "b*"):
            if op in ("B", "B*", "b", "b*"):
                self._flush_rects(True)
            self._flush_path(close=op in ("s", "b", "b*"))
            return
        if op in ("f", "F", "f*"):
            self._flush_rects(True)
            return
        if op in ("n", "W", "W*"):
            self.path = []
            self.cur = None
            return
        if op == "Do":
            if operands and operands[-1].kind == "name":
                self._do_xobject(str(operands[-1].value), res, depth)
            return
        if op == "BI":
            self._skip_inline_image(operands)
            return
        if op == "sh":
            return
        # Unknown operator: ignore quietly, the warning is already implicit.

    def _run_tj_array(self, tok):
        # operands were collected as raw tokens; an array token is '[' ... ']'
        items = tok
        if isinstance(items, list):
            for it in items:
                if isinstance(it, (bytes, bytearray)):
                    self._emit(bytes(it))
                elif isinstance(it, (int, float)):
                    self._adjust(float(it))
            return

    def _do_xobject(self, name, res, depth):
        doc = self.doc
        xobjs = doc.rdict(self._resources(res).get("XObject")) or PdfDict()
        xo = doc.rstream(xobjs.get(name))
        if xo is None:
            return
        sub = xo.dict.name_of("Subtype")
        if sub == "Image":
            ctm = self.gs.ctm
            pts = [apply(ctm, 0, 0), apply(ctm, 1, 0), apply(ctm, 1, 1), apply(ctm, 0, 1)]
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            self.out.images.append(
                (min(xs), min(ys), max(xs), max(ys), name,
                 int(doc.rnum(xo.dict.get("Width"), 0)),
                 int(doc.rnum(xo.dict.get("Height"), 0)),
                 int(doc.rnum(xo.dict.get("BitsPerComponent"), 8)),
                 xo.dict.name_of("ColorSpace", ""))
            )
            return
        if sub != "Form":
            return
        # A Form that reaches itself multiplies the work geometrically; refuse
        # the second entry instead of trusting the depth limit.
        key = id(xo)
        if key in self.form_stack:
            self.out.warnings.append("recursive form XObject skipped")
            return
        if len(self.glyphs_appended()) > MAX_GLYPHS_PER_PAGE:
            self.form_stack.append(-1)
            self.form_stack.pop()
            return
        # form XObject: run its stream in its own resources and matrix
        saved = self.gs
        self.gs = saved.copy()
        m = doc.resolve(xo.dict.get("Matrix"))
        if isinstance(m, list) and len(m) == 6:
            try:
                mm = tuple(float(doc.rnum(v)) for v in m)
                self.gs.ctm = mult(mm, self.gs.ctm)
            except Exception:
                pass
        form_res = doc.rdict(xo.dict.get("Resources"))
        payload = xo.decoded()
        saved_ops = self.ops
        self.ops = 0
        self.form_stack.append(key)
        try:
            self.run(payload, form_res if form_res is not None else res, depth + 1)
        finally:
            self.form_stack.pop()
            self.ops = saved_ops
            self.gs = saved

    def glyphs_appended(self):
        return self.out.glyphs

    def _skip_inline_image(self, operands):
        return


def _tok_num(tok):
    if tok is None:
        return 0.0
    if tok.kind == "name":
        return 0.0
    if tok.kind == "string":
        return 0.0
    v = tok.value
    if not isinstance(v, (bytes, bytearray)):
        return _num(v)
    from .objects import _as_number

    n = _as_number(bytes(v))
    return float(n) if n is not None else 0.0


def _string_of(tok):
    if tok is None:
        return b""
    if tok.kind == "string":
        return bytes(tok.value)
    if tok.kind == "name":
        return str(tok.value).encode("latin-1", "ignore")
    return b""


def interpret_page(doc, page, fonts_cache=None):
    """Return a :class:`PageContent` for ``page``."""
    out = PageContent()
    cache = fonts_cache if fonts_cache is not None else {}
    data = page.contents_bytes()
    if not data:
        out.warnings.append("page has no content stream")
        return out
    interp = _Interpreter(doc, page, out, cache)
    interp.run(data)
    return out

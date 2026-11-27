"""Document layer: cross-reference handling, object streams, page tree.

Design goals, in order: never crash on a real-world file, never silently invent
content, and remember *why* a decision was taken so the caller can report it.
"""

from __future__ import annotations

import re

from .crypto import EncryptionError, SecurityHandler
from .filters import UnsupportedFilter
from .objects import (
    NULL,
    Keyword,
    Name,
    ObjectParser,
    PdfDict,
    PdfString,
    Ref,
    Stream,
    parse_object_at,
    tokenize,
)

__all__ = ["PDFDocument", "Page"]

_OBJ_RE = re.compile(rb"(?<![0-9])(\d{1,10})\s+(\d{1,5})\s+obj\b")


class Page:
    """A page with its inherited attributes resolved."""

    __slots__ = ("index", "dict", "doc", "number", "_text_dict", "label")

    def __init__(self, index, page_dict, doc, label=None):
        self.index = index
        self.dict = page_dict
        self.doc = doc
        self.number = index + 1
        self._text_dict = None
        self.label = label

    @property
    def mediabox(self):
        return self.doc.page_box(self.dict, "MediaBox")

    @property
    def cropbox(self):
        return self.doc.page_box(self.dict, "CropBox") or self.mediabox

    @property
    def rotation(self):
        return int(self.dict.get("Rotate", 0) or 0) % 360

    @property
    def resources(self):
        return self.doc.resolve(self.dict.get("Resources")) or PdfDict()

    def contents_bytes(self) -> bytes:
        raw = self.dict.get("Contents")
        raw = self.doc.resolve(raw)
        if raw is None or raw is NULL:
            return b""
        chunks = []
        if isinstance(raw, list):
            items = raw
        else:
            items = [raw]
        for item in items:
            item = self.doc.resolve(item)
            if isinstance(item, Stream):
                chunks.append(item.decoded())
        return b"\n".join(chunks)

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"<Page {self.number}>"


class PDFDocument:
    def __init__(self, data: bytes, path: str | None = None):
        self.path = path
        self.data = data
        self.notes = []            # human-readable diagnostics, shown in result.json
        self.repaired = False
        self.xref = {}             # num -> ("n", offset, gen) | ("c", stmnum, idx)
        self.trailer = PdfDict()
        self._cache = {}
        self._objstm_cache = {}
        self._resolving = set()
        self.security = None
        self.encrypted = False
        self._pages = None
        self.version = self._read_version()

        try:
            self._load_xref()
        except Exception as exc:
            self.notes.append(f"cross-reference unreadable ({exc}); switched to repair scan")
            self._rebuild_by_scan()
            self.repaired = True
        if not self.trailer.get("Root"):
            self._rebuild_by_scan()
            self.repaired = True
        self._setup_encryption()

    # -- header ------------------------------------------------------------
    def _read_version(self):
        head = self.data[:2048]
        m = re.search(rb"%PDF-(\d+\.\d+)", head)
        return m.group(1).decode("ascii") if m else "unknown"

    # -- xref --------------------------------------------------------------
    def _load_xref(self):
        idx = self.data.rfind(b"startxref")
        if idx < 0:
            raise ValueError("no startxref")
        m = re.match(rb"startxref\s+(\d+)", self.data[idx:idx + 64])
        if not m:
            raise ValueError("unparsable startxref")
        offset = int(m.group(1))
        seen = set()
        first = True
        pending = [offset]
        while pending:
            off = pending.pop(0)
            if off in seen or not (0 <= off < len(self.data)):
                continue
            seen.add(off)
            try:
                trailer = self._read_xref_section(off)
            except Exception:
                trailer = None
            if trailer is None:
                # Hybrid files: an /XRefStm hangs off the classic trailer
                continue
            if first:
                self.trailer.update(trailer)
                first = False
            else:
                for k, v in trailer.items():
                    self.trailer.setdefault(k, v)
            for key in ("XRefStm",):
                v = trailer.get(key)
                if isinstance(v, int):
                    pending.append(v)
            prev = trailer.get("Prev")
            if isinstance(prev, int):
                pending.append(prev)
        if not self.xref:
            raise ValueError("empty cross-reference")

    def _read_xref_section(self, off):
        data = self.data
        # classic table
        m = re.match(rb"\s*xref\s*", data[off:off + 32])
        if m:
            pos = off + m.end()
            while True:
                mm = re.match(rb"\s*(\d+)\s+(\d+)[ \t]*\r?\n?", data[pos:pos + 64])
                if not mm:
                    break
                start = int(mm.group(1))
                count = int(mm.group(2))
                pos += mm.end()
                for i in range(count):
                    row = data[pos:pos + 20]
                    pos += 20
                    r = row[:18]
                    if not r.strip():
                        continue
                    fields = r.split()
                    if len(fields) < 3:
                        continue
                    f0, f1, f2 = fields[0], fields[1], fields[2]
                    num = start + i
                    if num in self.xref:
                        continue
                    if f2.startswith(b"n"):
                        self.xref[num] = ("n", int(f0), int(f1))
                    else:
                        self.xref[num] = ("f", 0, 0)
            tm = re.search(rb"trailer\s*", data[pos:pos + 32])
            if not tm:
                return PdfDict()
            parser = ObjectParser(tokenize(data, pos + tm.end()))
            trailer = parser.parse()
            return trailer if isinstance(trailer, PdfDict) else PdfDict()
        # xref stream
        obj, endpos = parse_object_at(data, off)
        if isinstance(obj, Stream) and obj.dict.get("Type") == "XRef":
            self._read_xref_stream(obj)
            return obj.dict
        # offset points at an object whose stream is an xref stream
        m2 = re.match(rb"\s*(\d+)\s+(\d+)\s+obj", data[off:off + 32])
        if m2:
            obj, endpos = parse_object_at(data, off)
            if isinstance(obj, Stream) and obj.dict.get("Type") == "XRef":
                self._read_xref_stream(obj)
                return obj.dict
        return None

    def _read_xref_stream(self, stm: Stream):
        d = stm.dict
        w = self.resolve(d.get("W")) or []
        if not isinstance(w, list) or len(w) < 3:
            raise ValueError("bad /W in xref stream")
        w = [int(x) for x in w[:3]]
        size = int(d.get("Size", 0) or 0)
        index = self.resolve(d.get("Index"))
        if not isinstance(index, list) or len(index) < 2:
            index = [0, size]
        payload = stm.decoded()
        rec = sum(w)
        if rec <= 0:
            return
        pos = 0
        pairs = [(int(index[i]), int(index[i + 1])) for i in range(0, len(index) - 1, 2)]
        for start, count in pairs:
            for i in range(count):
                if pos + rec > len(payload):
                    return
                fields = []
                p = pos
                for width in w:
                    v = 0
                    for _ in range(width):
                        v = (v << 8) | payload[p]
                        p += 1
                    fields.append(v)
                pos += rec
                num = start + i
                if num in self.xref:
                    continue
                ftype = fields[0] if w[0] else 1
                if ftype == 1:
                    self.xref[num] = ("n", fields[1], fields[2])
                elif ftype == 2:
                    self.xref[num] = ("c", fields[1], fields[2])
                elif ftype == 0:
                    self.xref[num] = ("f", 0, 0)

    def _rebuild_by_scan(self):
        """Last-resort recovery: walk the file for ``N G obj`` headers."""
        self.xref = {}
        for m in _OBJ_RE.finditer(self.data):
            num = int(m.group(1))
            self.xref[num] = ("n", m.start(), int(m.group(2)))
        trailer = PdfDict()
        for m in re.finditer(rb"trailer", self.data):
            try:
                parser = ObjectParser(tokenize(self.data, m.end()))
                cand = parser.parse()
            except Exception:
                continue
            if isinstance(cand, PdfDict):
                for k, v in cand.items():
                    if k in ("Root", "Info", "Encrypt", "ID"):
                        trailer.setdefault(k, v)
        if not trailer.get("Root"):
            for num in list(self.xref):
                try:
                    obj = self.get_object(num)
                except Exception:
                    continue
                if isinstance(obj, PdfDict) and obj.get("Type") == "Catalog":
                    trailer["Root"] = Ref(num, 0)
                    break
        for k, v in trailer.items():
            self.trailer.setdefault(k, v)
        self.notes.append(f"recovered {len(self.xref)} objects by scanning the file")

    # -- encryption --------------------------------------------------------
    def _setup_encryption(self):
        enc = self.trailer.get("Encrypt")
        if enc is None:
            return
        self.encrypted = True
        encd = self.resolve(enc)
        if not isinstance(encd, PdfDict):
            self.notes.append("encryption dictionary unreadable")
            return
        ids = self.resolve(self.trailer.get("ID")) or []
        id0 = b""
        if isinstance(ids, list) and ids and isinstance(ids[0], bytes):
            id0 = bytes(ids[0])
        handler = SecurityHandler(encd, id0, resolve=self.resolve_shallow)
        self.security = handler
        if handler.authenticated:
            if handler.note:
                self.notes.append(handler.note)
        else:
            self.notes.append(
                "document is encrypted and no usable password was available: "
                + (handler.note or "unknown reason")
            )

    def resolve_shallow(self, obj):
        return self.resolve(obj)

    def decrypt_stream(self, stream, raw: bytes) -> bytes:
        if self.security is None or not self.security.authenticated:
            return self.security.raw_fallback(raw) if hasattr(self.security, "raw_fallback") else raw
        return self.security.decrypt_stream(stream, raw)

    # -- object access -----------------------------------------------------
    def get_object(self, num, gen=0):
        key = num
        if key in self._cache:
            return self._cache[key]
        if key in self._resolving:
            return NULL
        entry = self.xref.get(num)
        obj = NULL
        self._resolving.add(key)
        try:
            if entry is None:
                obj = NULL
            elif entry[0] == "n":
                obj = self._parse_indirect_at(entry[1], num)
            elif entry[0] == "c":
                obj = self._from_objstm(entry[1], entry[2], num)
        finally:
            self._resolving.discard(key)
        self._cache[key] = obj
        return obj

    def _parse_indirect_at(self, offset, expect_num):
        data = self.data
        # tolerate a small offset drift, which broken writers do produce
        for delta in (0, -1, 1, -2, 2, -8, 8, -32, 32):
            off = offset + delta
            if off < 0 or off >= len(data):
                continue
            m = re.match(rb"\s*(\d+)\s+(\d+)\s+obj", data[off:off + 48])
            if not m:
                continue
            if int(m.group(1)) != expect_num:
                continue
            obj, endpos = parse_object_at(data, off + m.end())
            sm = re.match(rb"\s*stream(\r\n|\r|\n)?", data[endpos:endpos + 16])
            if sm:
                start = endpos + sm.end()
                length = self.resolve(obj.get("Length")) if isinstance(obj, PdfDict) else None
                if not isinstance(length, int):
                    length = None
                if length is not None and 0 <= length <= len(data) - start:
                    tail = data[start + length:start + length + 24]
                    if b"endstream" not in tail:
                        length = None
                if length is None:
                    idx = data.find(b"endstream", start)
                    if idx < 0:
                        idx = len(data)
                    length = idx - start
                    while length > 0 and data[start + length - 1] in b"\r\n":
                        length -= 1
                raw = data[start:start + length]
                return Stream(obj, raw, self)
            return self._decrypt_object(obj)
        return NULL

    def _from_objstm(self, stmnum, index, num):
        cached = self._objstm_cache.get(stmnum)
        if cached is None:
            stm = self.get_object(stmnum)
            if not isinstance(stm, Stream):
                return NULL
            payload = stm.decoded()
            count = int(self.resolve(stm.dict.get("N", 0)) or 0)
            first = int(self.resolve(stm.dict.get("First", 0)) or 0)
            header = payload[:first]
            nums = []
            toks = header.split()
            for i in range(0, min(len(toks), count * 2) - 1, 2):
                try:
                    nums.append((int(toks[i]), int(toks[i + 1])))
                except ValueError:
                    continue
            cache = {}
            base = first
            for objnum, rel in nums:
                try:
                    obj, _ = parse_object_at(payload, base + rel)
                except Exception:
                    obj = NULL
                cache[objnum] = self._decrypt_object(obj)
            cached = cache
            self._objstm_cache[stmnum] = cached
        if num in cached:
            return cached[num]
        # index hint is a fallback for streams whose header we mis-parsed
        try:
            stm = self.get_object(stmnum)
            payload = stm.decoded()
            count = int(self.resolve(stm.dict.get("N", 0)) or 0)
            first = int(self.resolve(stm.dict.get("First", 0)) or 0)
            toks = payload[:first].split()
            if 0 <= index < count:
                rel = int(toks[index * 2 + 1])
                obj, _ = parse_object_at(payload, first + rel)
                return self._decrypt_object(obj)
        except Exception:
            pass
        return NULL

    def _decrypt_object(self, obj, depth=0):
        sec = self.security
        if sec is None or not sec.authenticated or depth > 32:
            return obj
        if isinstance(obj, PdfString):
            return PdfString(sec.decrypt_string(bytes(obj)))
        if isinstance(obj, Stream):
            return obj
        if isinstance(obj, PdfDict):
            if obj.get("Type") == "XRef":
                return obj
            for k, v in list(obj.items()):
                obj[k] = self._decrypt_object(v, depth + 1)
            return obj
        if isinstance(obj, list):
            for i, v in enumerate(obj):
                obj[i] = self._decrypt_object(v, depth + 1)
            return obj
        return obj

    def resolve(self, obj, depth=0):
        while isinstance(obj, Ref) and depth < 64:
            obj = self.get_object(obj[0], obj[1])
            depth += 1
        return obj

    def rdict(self, obj):
        v = self.resolve(obj)
        return v if isinstance(v, PdfDict) else None

    def rstream(self, obj):
        v = self.resolve(obj)
        return v if isinstance(v, Stream) else None

    def rarray(self, obj):
        v = self.resolve(obj)
        return v if isinstance(v, list) else []

    def rname(self, obj, default=None):
        v = self.resolve(obj)
        if isinstance(v, str):
            return str(v)
        return default

    def rnum(self, obj, default=0.0):
        v = self.resolve(obj)
        if isinstance(v, bool):
            return float(v)
        if isinstance(v, (int, float)):
            return float(v)
        return default

    # -- page tree ---------------------------------------------------------
    def page_box(self, page_dict, key):
        v = self._inherited(page_dict, key)
        if isinstance(v, list) and len(v) >= 4:
            try:
                vals = [self.rnum(x) for x in v[:4]]
            except Exception:
                return None
            x0, y0, x1, y1 = vals
            return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        return None

    def _inherited(self, node, key, depth=0):
        cur = node
        for _ in range(64):
            if not isinstance(cur, PdfDict):
                return None
            if key in cur:
                return self.resolve(cur.get(key))
            parent = self.resolve(cur.get("Parent"))
            if not isinstance(parent, PdfDict) or parent is cur:
                return None
            cur = parent
        return None

    def pages(self):
        if self._pages is not None:
            return self._pages
        out = []
        root = self.rdict(self.trailer.get("Root"))
        if root is None:
            self.notes.append("document catalogue missing; no pages could be read")
            self._pages = out
            return out
        tree = self.rdict(root.get("Pages"))
        if tree is None:
            self._pages = out
            return out
        seen = set()
        stack = [(tree, 0)]
        while stack:
            node, depth = stack.pop()
            if not isinstance(node, PdfDict):
                continue
            key = id(node)
            if key in seen or depth > 64:
                continue
            seen.add(key)
            ntype = node.get("Type")
            kids = self.rarray(node.get("Kids"))
            if ntype == "Pages" or (kids and ntype != "Page"):
                for kid in reversed(kids):
                    child = self.rdict(kid)
                    if child is not None:
                        stack.append((child, depth + 1))
            else:
                out.append(Page(len(out), node, self))
        self._pages = out
        return out

    def page_labels(self):
        """Best-effort page labels from /PageLabels (used for citation anchors)."""
        root = self.rdict(self.trailer.get("Root"))
        if not root:
            return {}
        nums = self.rarray(root.get("PageLabels"))
        if not nums:
            return {}
        labels = {}
        entries = []
        i = 0
        while i + 1 < len(nums):
            try:
                start = int(self.resolve(nums[i]))
            except Exception:
                i += 2
                continue
            spec = self.rdict(nums[i + 1]) or PdfDict()
            entries.append((start, spec))
            i += 2
        entries.sort()
        for pi in range(len(self.pages())):
            cur = None
            for start, spec in entries:
                if start <= pi:
                    cur = (start, spec)
                else:
                    break
            if cur is None:
                continue
            start, spec = cur
            style = self.rname(spec.get("S"), "")
            first = int(self.rnum(spec.get("St", 1)) or 1)
            prefix = self.resolve(spec.get("P")) or b""
            if isinstance(prefix, bytes):
                prefix = prefix.decode("latin-1")
            else:
                prefix = ""
            n = first + (pi - start)
            labels[pi] = prefix + _format_label(style, n)
        return labels

    # -- metadata ----------------------------------------------------------
    def metadata(self):
        info = self.rdict(self.trailer.get("Info")) or PdfDict()
        out = {}
        for key, name in (
            ("Title", "title"), ("Author", "author"), ("Subject", "subject"),
            ("Keywords", "keywords"), ("Creator", "creator"), ("Producer", "producer"),
            ("CreationDate", "creation_date"), ("ModDate", "modified_date"),
        ):
            v = self.resolve(info.get(key))
            if isinstance(v, bytes):
                out[name] = decode_text_string(v)
        xmp = self._xmp()
        if xmp:
            out.setdefault("xmp", xmp[:4000])
        out["pdf_version"] = self.version
        out["encrypted"] = self.encrypted
        if self.security is not None:
            out["encryption"] = (
                "opened with an empty password"
                if self.security.authenticated
                else "locked: password required"
            )
        return out

    def _xmp(self):
        root = self.rdict(self.trailer.get("Root"))
        if not root:
            return ""
        md = self.rstream(root.get("Metadata"))
        if md is None:
            return ""
        try:
            return md.decoded().decode("utf-8", "replace")
        except Exception:
            return ""


def _format_label(style, n):
    if not style:
        return str(n)
    if style == "D":
        return str(n)
    if style in ("R", "r"):
        s = _roman(n)
        return s.upper() if style == "R" else s.lower()
    if style in ("A", "a"):
        if n <= 0:
            return ""
        s = ""
        k = n
        while k > 0:
            k, rem = divmod(k - 1, 26)
            s = chr(ord("A") + rem) + s
        return s if style == "A" else s.lower()
    return str(n)


def _roman(n):
    if n <= 0:
        return ""
    vals = [(1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"),
            (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")]
    out = []
    for v, s in vals:
        while n >= v:
            out.append(s)
            n -= v
    return "".join(out)


_PDFDOC_HIGH = {
    0x18: "\u02d8", 0x19: "\u02c7", 0x1A: "\u02c6", 0x1B: "\u02d9", 0x1C: "\u02dd",
    0x1D: "\u02db", 0x1E: "\u02da", 0x1F: "\u02dc",
    0x80: "\u2022", 0x81: "\u2020", 0x82: "\u2021", 0x83: "\u2026", 0x84: "\u2014",
    0x85: "\u2013", 0x86: "\u0192", 0x87: "\u2044", 0x88: "\u2039", 0x89: "\u203a",
    0x8A: "\u2212", 0x8B: "\u2030", 0x8C: "\u201e", 0x8D: "\u201c", 0x8E: "\u201d",
    0x8F: "\u2018", 0x90: "\u2019", 0x91: "\u201a", 0x92: "\u2122", 0x93: "\ufb01",
    0x94: "\ufb02", 0x95: "\u0141", 0x96: "\u0152", 0x97: "\u0160", 0x98: "\u0178",
    0x99: "\u017d", 0x9A: "\u0131", 0x9B: "\u0142", 0x9C: "\u0153", 0x9D: "\u0161",
    0x9E: "\u017e", 0xA0: "\u20ac",
}


def decode_text_string(raw: bytes) -> str:
    """Decode a PDF text string: UTF-16BE with BOM, UTF-8 with BOM, else PDFDoc."""
    if not isinstance(raw, (bytes, bytearray)):
        return str(raw)
    raw = bytes(raw)
    if raw[:2] == b"\xfe\xff":
        return raw[2:].decode("utf-16-be", "replace")
    if raw[:2] == b"\xff\xfe":
        return raw[2:].decode("utf-16-le", "replace")
    if raw[:3] == b"\xef\xbb\xbf":
        return raw[3:].decode("utf-8", "replace")
    out = []
    for b in raw:
        out.append(_PDFDOC_HIGH.get(b, chr(b)))
    return "".join(out)

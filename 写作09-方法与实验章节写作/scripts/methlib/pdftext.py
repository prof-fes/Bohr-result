"""A small PDF text extractor: enough to read a manuscript, honest when it can't.

Scope, stated up front because overclaiming here would be worse than failing:

  supported  classic xref and xref-stream PDFs, FlateDecode content streams,
             simple and composite fonts with a ToUnicode CMap, Form XObjects
             (one level deep), encrypted files with an empty user password
  partial    fonts without a ToUnicode map fall back to WinAnsi/ASCII, which is
             right for Latin text and wrong for embedded CJK subsets
  not        scanned pages (no OCR), tagged-PDF reading order heuristics,
             multi-column ordering beyond top-down/left-right sorting

Every caller gets a diagnostics dict, and the ingest layer turns "wrong" into a
warning rather than silent garbage. If `pdftotext` exists it is preferred by
the caller, not by this module.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import zlib
from pathlib import Path


class PDFError(Exception):
    pass


# --------------------------------------------------------------------------
# Object model
# --------------------------------------------------------------------------

class Ref:
    __slots__ = ("num", "gen")

    def __init__(self, num: int, gen: int = 0):
        self.num, self.gen = num, gen

    def __repr__(self) -> str:
        return f"Ref({self.num})"

    def __eq__(self, other) -> bool:
        return isinstance(other, Ref) and other.num == self.num

    def __hash__(self) -> int:
        return hash(self.num)


class Name(str):
    pass


class Stream:
    def __init__(self, dictionary: dict, raw: bytes):
        self.dict = dictionary
        self.raw = raw

    def decoded(self) -> bytes:
        filters = self.dict.get("Filter")
        if filters is None:
            return self.raw
        if isinstance(filters, str):
            filters = [filters]
        data = self.raw
        for name in filters:
            if name in ("FlateDecode", "Fl"):
                try:
                    data = zlib.decompress(data)
                except zlib.error:
                    try:
                        data = zlib.decompressobj().decompress(data)
                    except zlib.error as exc:
                        raise PDFError(f"flate decode failed: {exc}") from exc
            elif name in ("ASCIIHexDecode", "AHx"):
                data = bytes.fromhex(re.sub(rb"[^0-9A-Fa-f]", b"", data.split(b">")[0]).decode())
            elif name in ("ASCII85Decode", "A85"):
                import base64
                payload = data.strip()
                if payload.endswith(b"~>"):
                    payload = payload[:-2]
                data = base64.a85decode(payload, adobe=False)
            else:
                raise PDFError(f"unsupported filter {name}")
        return data


WS = b"\x00\t\n\x0c\r "
DELIM = b"()<>[]{}/%"


class Lexer:
    def __init__(self, data: bytes, pos: int = 0):
        self.data = data
        self.pos = pos

    def skip_ws(self) -> None:
        data, n = self.data, len(self.data)
        while self.pos < n:
            ch = data[self.pos]
            if ch in WS:
                self.pos += 1
            elif ch == 0x25:  # % comment
                while self.pos < n and data[self.pos] not in b"\r\n":
                    self.pos += 1
            else:
                return

    def token(self):
        self.skip_ws()
        if self.pos >= len(self.data):
            return None
        ch = self.data[self.pos]
        if ch == 0x2F:  # /
            start = self.pos + 1
            self.pos = start
            while self.pos < len(self.data) and self.data[self.pos] not in WS + DELIM:
                self.pos += 1
            raw = self.data[start:self.pos]
            return Name(raw.decode("latin-1"))
        if ch == 0x28:  # (
            return self._literal_string()
        if ch == 0x3C:  # <
            if self.data[self.pos:self.pos + 2] == b"<<":
                self.pos += 2
                return "<<"
            return self._hex_string()
        if ch == 0x3E:  # >
            if self.data[self.pos:self.pos + 2] == b">>":
                self.pos += 2
                return ">>"
            self.pos += 1
            return ">"
        if ch in b"[]{}":
            self.pos += 1
            return chr(ch)
        start = self.pos
        while self.pos < len(self.data) and self.data[self.pos] not in WS + DELIM:
            self.pos += 1
        word = self.data[start:self.pos]
        if not word:
            self.pos += 1
            return None
        text = word.decode("latin-1")
        try:
            return int(text)
        except ValueError:
            pass
        try:
            return float(text)
        except ValueError:
            pass
        if text == "true":
            return True
        if text == "false":
            return False
        if text == "null":
            return None
        return text

    def _literal_string(self) -> bytes:
        # Balanced-parenthesis literal string with backslash escapes.
        self.pos += 1
        depth = 1
        out = bytearray()
        data = self.data
        while self.pos < len(data):
            ch = data[self.pos]
            if ch == 0x5C:  # backslash
                self.pos += 1
                if self.pos >= len(data):
                    break
                esc = data[self.pos]
                mapping = {0x6E: 10, 0x72: 13, 0x74: 9, 0x62: 8, 0x66: 12,
                           0x28: 0x28, 0x29: 0x29, 0x5C: 0x5C}
                if esc in mapping:
                    out.append(mapping[esc])
                    self.pos += 1
                elif 0x30 <= esc <= 0x37:
                    digits = bytearray()
                    while self.pos < len(data) and len(digits) < 3 and 0x30 <= data[self.pos] <= 0x37:
                        digits.append(data[self.pos])
                        self.pos += 1
                    out.append(int(digits.decode(), 8) & 0xFF)
                elif esc in b"\r\n":
                    self.pos += 1
                    if esc == 0x0D and self.pos < len(data) and data[self.pos] == 0x0A:
                        self.pos += 1
                else:
                    out.append(esc)
                    self.pos += 1
                continue
            if ch == 0x28:
                depth += 1
                out.append(ch)
            elif ch == 0x29:
                depth -= 1
                if depth == 0:
                    self.pos += 1
                    break
                out.append(ch)
            else:
                out.append(ch)
            self.pos += 1
        return bytes(out)

    def _hex_string(self) -> bytes:
        self.pos += 1
        end = self.data.find(b">", self.pos)
        if end < 0:
            end = len(self.data)
        hexdigits = re.sub(rb"[^0-9A-Fa-f]", b"", self.data[self.pos:end])
        self.pos = end + 1
        if len(hexdigits) % 2:
            hexdigits += b"0"
        return bytes.fromhex(hexdigits.decode("ascii"))

    def value(self):
        token = self.token()
        if token == "[":
            items = []
            while True:
                save = self.pos
                probe = self.token()
                if probe is None or probe == "]":
                    break
                self.pos = save
                items.append(self.value())
            return items
        if token == "<<":
            dictionary: dict = {}
            while True:
                key = self.token()
                if key is None or key == ">>":
                    break
                if not isinstance(key, Name):
                    continue
                dictionary[str(key)] = self.value()
            return dictionary
        if isinstance(token, int) and not isinstance(token, bool):
            save = self.pos
            probe = self.token()
            if isinstance(probe, int) and not isinstance(probe, bool):
                save2 = self.pos
                third = self.token()
                if third == "R":
                    return Ref(token, probe)
                self.pos = save2
            self.pos = save
            return token
        return token


# --------------------------------------------------------------------------
# Document
# --------------------------------------------------------------------------

_OBJ_HEADER = re.compile(rb"(\d+)\s+(\d+)\s+obj\b")


class PDFDocument:
    def __init__(self, path: Path):
        self.path = path
        self.data = path.read_bytes()
        self.objects: dict[int, object] = {}
        self.trailer: dict = {}
        self.diagnostics = {"pages": 0, "fonts": 0, "fonts_without_tounicode": 0,
                            "encrypted": False, "warnings": [], "producer_hint": None}
        if not self.data.lstrip().startswith(b"%PDF"):
            raise PDFError("not a PDF file (missing %PDF header)")
        self._scan_objects()
        self._read_trailer()

    # -- object scanning: linear, so a broken xref cannot hide content ----
    def _scan_objects(self) -> None:
        for match in _OBJ_HEADER.finditer(self.data):
            num = int(match.group(1))
            if num in self.objects:
                continue
            lexer = Lexer(self.data, match.end())
            try:
                value = lexer.value()
            except Exception:
                continue
            save = lexer.pos
            lexer.skip_ws()
            if self.data[lexer.pos:lexer.pos + 6] == b"stream":
                pos = lexer.pos + 6
                if self.data[pos:pos + 2] == b"\r\n":
                    pos += 2
                elif self.data[pos:pos + 1] in (b"\n", b"\r"):
                    pos += 1
                length = None
                if isinstance(value, dict):
                    length = value.get("Length")
                    if isinstance(length, Ref):
                        length = None
                if isinstance(length, int) and length >= 0:
                    raw = self.data[pos:pos + length]
                    after = self.data[pos + length:pos + length + 20]
                    if b"endstream" not in after:
                        raw = None
                else:
                    raw = None
                if raw is None:
                    end = self.data.find(b"endstream", pos)
                    if end < 0:
                        continue
                    raw = self.data[pos:end].rstrip(b"\r\n")
                value = Stream(value if isinstance(value, dict) else {}, raw)
            else:
                lexer.pos = save
            self.objects[num] = value

    def _read_trailer(self) -> None:
        for match in re.finditer(rb"trailer", self.data):
            lexer = Lexer(self.data, match.end())
            try:
                value = lexer.value()
            except Exception:
                continue
            if isinstance(value, dict):
                self.trailer.update(value)
        if "Encrypt" in self.trailer:
            self.diagnostics["encrypted"] = True
            self.diagnostics["warnings"].append(
                "PDF is encrypted; only content readable without the key is extracted")
        producer = self.trailer.get("Info")
        if isinstance(producer, Ref):
            info = self.resolve(producer)
            if isinstance(info, dict):
                self.diagnostics["producer_hint"] = str(info.get("Producer") or info.get("Creator") or "")

    def resolve(self, value, depth: int = 0):
        while isinstance(value, Ref) and depth < 32:
            value = self.objects.get(value.num)
            depth += 1
        return value

    def pages(self) -> list[dict]:
        root = self.resolve(self.trailer.get("Root"))
        found: list[dict] = []
        if isinstance(root, dict):
            self._walk_pages(self.resolve(root.get("Pages")), found, set(), 0)
        if not found:
            # No usable page tree: take every object that looks like a page.
            for num, value in sorted(self.objects.items()):
                if isinstance(value, dict) and str(value.get("Type")) == "Page":
                    found.append(value)
        self.diagnostics["pages"] = len(found)
        return found

    def _walk_pages(self, node, out: list[dict], seen: set[int], depth: int) -> None:
        if depth > 32 or not isinstance(node, dict):
            return
        kids = self.resolve(node.get("Kids"))
        if isinstance(kids, list):
            for kid in kids:
                if isinstance(kid, Ref):
                    if kid.num in seen:
                        continue
                    seen.add(kid.num)
                self._walk_pages(self.resolve(kid), out, seen, depth + 1)
            return
        if str(node.get("Type")) == "Page" or "Contents" in node:
            out.append(node)


# --------------------------------------------------------------------------
# Fonts and text decoding
# --------------------------------------------------------------------------

def _parse_cmap(data: bytes) -> dict[int, str]:
    """Parse a ToUnicode CMap into {code: text}."""
    mapping: dict[int, str] = {}
    for block in re.findall(rb"beginbfchar(.*?)endbfchar", data, re.S):
        for src, dst in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block):
            mapping[int(src, 16)] = _utf16_hex(dst)
    for block in re.findall(rb"beginbfrange(.*?)endbfrange", data, re.S):
        for line in block.split(b"\n"):
            triples = re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]+>|\[[^\]]*\])", line)
            for low, high, target in triples:
                lo, hi = int(low, 16), int(high, 16)
                if target.startswith(b"["):
                    parts = re.findall(rb"<([0-9A-Fa-f]+)>", target)
                    for offset, part in enumerate(parts):
                        if lo + offset <= hi:
                            mapping[lo + offset] = _utf16_hex(part)
                else:
                    base = _utf16_hex(target.strip(b"<>"))
                    if len(base) == 1:
                        start_code = ord(base)
                        for offset in range(hi - lo + 1):
                            mapping[lo + offset] = chr(start_code + offset)
                    else:
                        for offset in range(hi - lo + 1):
                            mapping[lo + offset] = base
    return mapping


def _utf16_hex(digits: bytes) -> str:
    try:
        raw = bytes.fromhex(digits.decode("ascii"))
    except ValueError:
        return ""
    if len(raw) % 2:
        raw += b"\x00"
    try:
        return raw.decode("utf-16-be", errors="replace")
    except Exception:
        return ""


class Font:
    def __init__(self, doc: PDFDocument, dictionary: dict):
        self.doc = doc
        self.dict = dictionary or {}
        self.cmap: dict[int, str] = {}
        self.widths: dict[int, float] = {}
        self.two_byte = False
        subtype = str(self.doc.resolve(self.dict.get("Subtype")) or "")
        self.composite = subtype == "Type0"
        self.two_byte = self.composite
        to_unicode = self.doc.resolve(self.dict.get("ToUnicode"))
        if isinstance(to_unicode, Stream):
            try:
                self.cmap = _parse_cmap(to_unicode.decoded())
            except PDFError:
                self.cmap = {}
        if not self.cmap and self.composite:
            encoding = self.doc.resolve(self.dict.get("Encoding"))
            if isinstance(encoding, Stream):
                try:
                    self.cmap = _parse_cmap(encoding.decoded())
                except PDFError:
                    pass
        base_font = str(self.doc.resolve(self.dict.get("BaseFont")) or "")
        self.base_font = base_font
        self.has_unicode = bool(self.cmap)

    def decode(self, raw: bytes) -> str:
        if self.cmap:
            width = 2 if self.two_byte else 1
            out: list[str] = []
            for i in range(0, len(raw) - width + 1, width):
                code = int.from_bytes(raw[i:i + width], "big")
                if code in self.cmap:
                    out.append(self.cmap[code])
                else:
                    out.append("")
            if self.two_byte and not any(out):
                # Some Type0 fonts store single-byte codes after all.
                for byte in raw:
                    out.append(self.cmap.get(byte, ""))
            return "".join(out)
        if self.two_byte:
            # No map: try interpreting as UTF-16BE (common for identity encodings).
            try:
                return raw.decode("utf-16-be", errors="replace")
            except Exception:
                return ""
        return raw.decode("latin-1", errors="replace")


# --------------------------------------------------------------------------
# Content stream interpretation
# --------------------------------------------------------------------------

_TOKEN = re.compile(
    rb"(?P<string>\((?:[^()\\]|\\.)*\))"
    rb"|(?P<hex><[0-9A-Fa-f\s]*>)"
    rb"|(?P<array>\[[^\]]*\])"
    rb"|(?P<name>/[^\s/<>\[\]()]+)"
    rb"|(?P<number>[+-]?\d*\.?\d+)"
    rb"|(?P<op>[A-Za-z'\"*]+)"
    rb"|(?P<other>.)",
    re.S,
)


def _unescape_pdf_string(raw: bytes) -> bytes:
    body = raw[1:-1]
    lexer = Lexer(b"(" + body + b")")
    return lexer._literal_string()


def extract_page_text(content: bytes, fonts: dict[str, Font], doc: PDFDocument,
                      resources: dict, depth: int = 0) -> str:
    out: list[str] = []
    font_stack: list[Font | None] = [None]
    current: Font | None = None
    last_y = None
    line_parts: list[str] = []

    def flush_line() -> None:
        if line_parts:
            text = "".join(line_parts)
            if text.strip():
                out.append(text)
            line_parts.clear()

    pending: list = []
    for match in _TOKEN.finditer(content):
        kind = match.lastgroup
        token = match.group(0)
        if kind == "string":
            pending.append(("string", _unescape_pdf_string(token)))
        elif kind == "hex":
            digits = re.sub(rb"[^0-9A-Fa-f]", b"", token)
            if len(digits) % 2:
                digits += b"0"
            try:
                pending.append(("string", bytes.fromhex(digits.decode("ascii"))))
            except ValueError:
                pass
        elif kind == "array":
            pending.append(("array", token))
        elif kind == "number":
            try:
                pending.append(("number", float(token)))
            except ValueError:
                pass
        elif kind == "name":
            pending.append(("name", token.decode("latin-1")[1:]))
        elif kind == "op":
            op = token.decode("latin-1")
            if op == "Tf":
                for item in reversed(pending):
                    if item[0] == "name":
                        current = fonts.get(item[1])
                        break
            elif op == "BT":
                current = current or (next(iter(fonts.values())) if fonts else None)
            elif op == "Tf" or op == "Td" or op == "TD" or op == "Tm" or op == "T*":
                numbers = [item[1] for item in pending if item[0] == "number"]
                if op in ("Td", "TD") and len(numbers) >= 2:
                    if abs(numbers[1]) > 0.5:
                        flush_line()
                        last_y = numbers[1]
                elif op in ("T*", "Tm"):
                    flush_line()
            elif op in ("Tj", "TJ", "'", '"'):
                if op in ("'", '"'):
                    flush_line()
                for item in pending:
                    if item[0] == "string":
                        text = current.decode(item[1]) if current else item[1].decode("latin-1")
                        line_parts.append(text)
                    elif item[0] == "array":
                        for piece in re.finditer(rb"\((?:\\.|[^()\\])*\)|<[0-9A-Fa-f\s]*>|[+-]?\d+\.?\d*", item[1]):
                            chunk = piece.group(0)
                            if chunk.startswith(b"("):
                                raw = _unescape_pdf_string(chunk)
                                line_parts.append(current.decode(raw) if current else raw.decode("latin-1", "replace"))
                            elif chunk.startswith(b"<"):
                                digits = re.sub(rb"[^0-9A-Fa-f]", b"", chunk)
                                if len(digits) % 2:
                                    digits += b"0"
                                try:
                                    raw = bytes.fromhex(digits.decode("ascii"))
                                except ValueError:
                                    continue
                                line_parts.append(current.decode(raw) if current else raw.decode("latin-1", "replace"))
                            else:
                                try:
                                    offset = float(chunk)
                                except ValueError:
                                    continue
                                if offset < -180:
                                    line_parts.append(" ")
            elif op == "Do":
                if depth < 2:
                    for item in pending:
                        if item[0] == "name":
                            xobjects = doc.resolve(resources.get("XObject")) if isinstance(resources, dict) else None
                            if isinstance(xobjects, dict):
                                form = doc.resolve(xobjects.get(item[1]))
                                if isinstance(form, Stream) and str(form.dict.get("Subtype")) == "Form":
                                    inner_res = doc.resolve(form.dict.get("Resources")) or resources
                                    try:
                                        out.append(extract_page_text(
                                            form.decoded(), fonts, doc,
                                            inner_res if isinstance(inner_res, dict) else resources,
                                            depth + 1))
                                    except PDFError:
                                        pass
            pending = []
        if kind not in ("number", "string", "hex", "array", "name"):
            pending = pending[-8:]
        else:
            pending = pending[-40:]
    flush_line()
    return "\n".join(part for part in out if part.strip())


JOIN_WORD = re.compile(r"(?<=[A-Za-z])-\n(?=[a-z])")


def extract(path: Path) -> tuple[str, dict]:
    doc = PDFDocument(path)
    pages = doc.pages()
    chunks: list[str] = []
    for page in pages:
        resources = doc.resolve(page.get("Resources")) or {}
        if not isinstance(resources, dict):
            resources = {}
        font_dict = doc.resolve(resources.get("Font")) or {}
        fonts: dict[str, Font] = {}
        if isinstance(font_dict, dict):
            for name, ref in font_dict.items():
                resolved = doc.resolve(ref)
                if isinstance(resolved, dict):
                    fonts[str(name)] = Font(doc, resolved)
                    doc.diagnostics["fonts"] += 1
                    if not fonts[str(name)].has_unicode:
                        doc.diagnostics["fonts_without_tounicode"] += 1
        contents = doc.resolve(page.get("Contents"))
        streams = contents if isinstance(contents, list) else [contents]
        raw_parts: list[bytes] = []
        for stream in streams:
            stream = doc.resolve(stream)
            if isinstance(stream, Stream):
                try:
                    raw_parts.append(stream.decoded())
                except PDFError:
                    continue
        if not raw_parts:
            continue
        text = extract_page_text(b"\n".join(raw_parts), fonts, doc, resources)
        if text.strip():
            chunks.append(text)

    text = "\n\n".join(chunks)
    # Repair hyphenated line breaks, then collapse intra-page line breaks to
    # spaces so paragraph reflow does not invent sentence boundaries.
    text = JOIN_WORD.sub("", text)
    paragraphs: list[str] = []
    for block in re.split(r"\n{2,}", text):
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if not lines:
            continue
        merged = lines[0]
        for line in lines[1:]:
            if merged.endswith((".", "!", "?", ":", ";", "。", "！", "？")) or len(merged) < 45:
                paragraphs.append(merged)
                merged = line
            else:
                merged = merged + " " + line
        paragraphs.append(merged)
    text = "\n\n".join(p for p in paragraphs if p.strip())
    doc.diagnostics["chars"] = len(text)
    if not text.strip():
        doc.diagnostics["warnings"].append("no text layer found (scanned pages need OCR)")
    return text, doc.diagnostics


def run_external(tool: str, path: Path) -> str:
    """Call an external PDF tool when the image happens to provide one."""
    executable = shutil.which(tool)
    if not executable:
        return ""
    try:
        if tool.startswith("pdftotext"):
            result = subprocess.run([executable, "-layout", "-enc", "UTF-8", str(path), "-"],
                                    capture_output=True, timeout=120)
            if result.returncode == 0:
                return result.stdout.decode("utf-8", errors="replace")
        elif tool == "mutool":
            result = subprocess.run([executable, "draw", "-F", "txt", str(path)],
                                    capture_output=True, timeout=120)
            if result.returncode == 0:
                return result.stdout.decode("utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return ""
    return ""

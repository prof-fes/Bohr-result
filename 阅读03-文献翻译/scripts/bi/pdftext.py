"""Dependency-free PDF text extraction.

``extract()`` walks a PDF's page tree, decodes its content streams and
returns one record per visual line of text together with its bounding box,
effective font size and base font name.  Only the Python standard library is
used: no network, no external binaries, no compiled extensions.

Public API
----------
``PdfTextError``
    Raised for unusable input.  ``str(exc)`` is ``"not a PDF"``,
    ``"encrypted"`` or ``"no pages"``.
``extract(source, max_pages=None)``
    Return a plain, JSON-serialisable ``dict`` describing the text.

Design notes
------------
* Cross-reference data is read from classic tables, cross-reference streams
  and object streams.  A broken ``/Prev`` chain, a missing ``startxref`` or
  garbage xref data falls back to a linear scan for ``N M obj`` headers.
* Filters: ``/FlateDecode`` (including PNG and TIFF predictors),
  ``/ASCIIHexDecode``, ``/ASCII85Decode``, ``/RunLengthDecode`` and
  ``/LZWDecode``, including chained ``/Filter [ ... ]`` arrays.  An unknown
  filter only costs the affected page a warning.
* Fonts: simple fonts (Type1/TrueType/Type3) with a named ``/Encoding`` or a
  ``/Differences`` array, composite fonts (Type0, Identity-H) read as two
  byte codes, and ``/ToUnicode`` CMaps (``bfchar``/``bfrange`` including the
  array form) for either kind.
* ``/Rotate`` is folded into the text matrix so extracted coordinates are
  upright; for a page rotated by 90 or 270 degrees the reported ``width`` and
  ``height`` are swapped.  Unrotated pages report plain PDF user space.
* ``size`` is the font size scaled by the text matrix and the CTM; it is
  rounded to two decimals, as are all coordinates.  Line boxes use a nominal
  ascent/descent of 0.8/0.2 em around the baseline.
* Line building is a two pass job per page.  Text runs are first grouped into
  horizontal bands by their vertical centre (``0.6 * max(size)``), so a raised
  superscript, a citation number or an inline formula joins the line it
  belongs to.  Each band is then chained left to right and the runs of a line
  are ordered by ``x0``, which is what reconstructs ``[13]`` from a ``[``, a
  raised ``13`` and a ``]``.  A band is cut where the gap is wider than two em
  or where it crosses a gutter (a strip of the page that almost no narrow
  line reaches), which keeps side-by-side columns in separate boxes.
* Text that is drawn sideways after the page rotation (margin stamps, rotated
  figure labels) is skipped and counted in the page warning, instead of being
  emitted as one-line-per-glyph junk.
* Encrypted documents are rejected with ``PdfTextError("encrypted")``: no
  decryption is attempted (see the accompanying report).
"""

import binascii
import math
import re
import zlib

__all__ = ["PdfTextError", "extract"]


# ---------------------------------------------------------------------------
# Errors, constants and PDF object primitives
# ---------------------------------------------------------------------------

class PdfTextError(Exception):
    """Raised for input that cannot be interpreted as a text PDF."""


class _Name(str):
    """A PDF name object (``/Foo``).  Behaves like a plain ``str``."""

    __slots__ = ()


class _Keyword(str):
    """A bare PDF keyword, used for content-stream operators."""

    __slots__ = ()


class _Ref(object):
    """An indirect reference (``12 0 R``)."""

    __slots__ = ("num", "gen")

    def __init__(self, num, gen):
        self.num = num
        self.gen = gen

    def __repr__(self):  # pragma: no cover - debugging aid
        return "%d %d R" % (self.num, self.gen)


class _Stream(object):
    """A stream object: its dictionary plus the still-encoded bytes."""

    __slots__ = ("dict", "raw")

    def __init__(self, dictionary, raw):
        self.dict = dictionary
        self.raw = raw


class _UnsupportedFilter(Exception):
    """Raised when a stream uses a filter this module does not implement."""

    def __init__(self, name):
        Exception.__init__(self, name)
        self.name = name


_IDENT = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

# A horizontal gap wider than this fraction of the font size is a word gap.
# pdfTeX encodes an inter-word space as a -250 TJ offset, i.e. exactly 0.25 em,
# so the threshold has to sit a little below that to be a strict comparison.
_WORD_GAP = 0.2
# A horizontal gap at least this wide always starts a new line entry.
_LINE_JUMP = 2.0
_LINE_JUMP_MIN = 14.0


_WHITESPACE = b"\x00\t\n\x0c\r "
_DELIMS = b"()<>[]{}/%"
_NUMBER_START = b"+-.0123456789"


def _mat_mul(m1, m2):
    """Return ``m1 x m2`` for PDF 2x3 matrices (row-vector convention)."""
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (a1 * a2 + b1 * c2, a1 * b2 + b1 * d2,
            c1 * a2 + d1 * c2, c1 * b2 + d1 * d2,
            e1 * a2 + f1 * c2 + e2, e1 * b2 + f1 * d2 + f2)


def _r2(value):
    """Round to two decimals, mapping non-finite values to ``0.0``."""
    try:
        out = round(float(value), 2)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(out):
        return 0.0
    return out


# ---------------------------------------------------------------------------
# Lexer / parser for PDF syntax
# ---------------------------------------------------------------------------

class _Lexer(object):
    """A tolerant lexer for PDF objects and content streams."""

    __slots__ = ("data", "pos", "end", "refs")

    def __init__(self, data, pos=0, end=None, refs=True):
        self.data = data
        self.pos = pos
        self.end = len(data) if end is None else end
        self.refs = refs

    # -- whitespace ---------------------------------------------------------
    def skip_ws(self):
        data = self.data
        n = self.end
        p = self.pos
        while p < n:
            c = data[p]
            if c in _WHITESPACE:
                p += 1
            elif c == 0x25:  # '%' comment runs to end of line
                p += 1
                while p < n and data[p] not in (10, 13):
                    p += 1
            else:
                break
        self.pos = p

    # -- scalars ------------------------------------------------------------
    def parse_number(self):
        self.skip_ws()
        data = self.data
        n = self.end
        start = self.pos
        p = start
        if p < n and data[p] in b"+-":
            p += 1
        is_float = False
        while p < n:
            c = data[p]
            if 48 <= c <= 57:
                p += 1
            elif c == 0x2E:
                is_float = True
                p += 1
            else:
                break
        if p == start:
            raise ValueError("number expected at offset %d" % start)
        self.pos = p
        raw = data[start:p]
        if is_float:
            return float(raw)
        return int(raw)

    def parse_name(self):
        self.pos += 1
        data = self.data
        n = self.end
        start = self.pos
        p = start
        while p < n and data[p] not in _WHITESPACE and data[p] not in _DELIMS:
            p += 1
        raw = data[start:p]
        self.pos = p
        if b"#" in raw:
            raw = _NAME_ESCAPE_RE.sub(lambda m: bytes([int(m.group(1), 16)]), raw)
        return _Name(raw.decode("latin-1"))

    def read_word(self):
        data = self.data
        n = self.end
        start = self.pos
        p = start
        while p < n and data[p] not in _WHITESPACE and data[p] not in _DELIMS:
            p += 1
        if p == start:
            # A lone delimiter: consume it so callers cannot loop forever.
            self.pos = min(p + 1, n)
            return ""
        self.pos = p
        return data[start:p].decode("latin-1")

    def parse_literal_string(self):
        data = self.data
        n = self.end
        p = self.pos + 1
        depth = 1
        out = bytearray()
        while p < n:
            c = data[p]
            if c == 0x5C:  # backslash
                p += 1
                if p >= n:
                    break
                e = data[p]
                if e == 0x6E:
                    out.append(10)
                    p += 1
                elif e == 0x72:
                    out.append(13)
                    p += 1
                elif e == 0x74:
                    out.append(9)
                    p += 1
                elif e == 0x62:
                    out.append(8)
                    p += 1
                elif e == 0x66:
                    out.append(12)
                    p += 1
                elif 48 <= e <= 55:
                    value = 0
                    digits = 0
                    while p < n and digits < 3 and 48 <= data[p] <= 55:
                        value = value * 8 + (data[p] - 48)
                        p += 1
                        digits += 1
                    out.append(value & 0xFF)
                elif e == 13:
                    p += 1
                    if p < n and data[p] == 10:
                        p += 1
                elif e == 10:
                    p += 1
                else:
                    out.append(e)
                    p += 1
            elif c == 0x28:
                depth += 1
                out.append(c)
                p += 1
            elif c == 0x29:
                depth -= 1
                if depth == 0:
                    p += 1
                    break
                out.append(c)
                p += 1
            else:
                out.append(c)
                p += 1
        self.pos = p
        return bytes(out)

    def parse_hex_string(self):
        data = self.data
        n = self.end
        p = self.pos + 1
        close = data.find(b">", p, n)
        if close < 0:
            close = n
        raw = data[p:close]
        self.pos = close + 1 if close < n else n
        raw = b"".join(raw.split())
        if len(raw) % 2:
            raw += b"0"
        try:
            return binascii.unhexlify(raw)
        except (binascii.Error, ValueError):
            return b""

    # -- containers ---------------------------------------------------------
    def parse_array(self, depth=0):
        self.pos += 1
        out = []
        while True:
            self.skip_ws()
            if self.pos >= self.end:
                raise ValueError("unterminated array")
            if self.data[self.pos] == 0x5D:
                self.pos += 1
                return out
            out.append(self.parse_object(depth + 1))

    def parse_dict(self, depth=0):
        self.pos += 2
        out = {}
        while True:
            self.skip_ws()
            if self.pos >= self.end:
                raise ValueError("unterminated dictionary")
            if self.data.startswith(b">>", self.pos):
                self.pos += 2
                return out
            key = self.parse_object(depth + 1)
            if not isinstance(key, str):
                raise ValueError("dictionary key is not a name")
            self.skip_ws()
            if self.data.startswith(b">>", self.pos):
                self.pos += 2
                out[str(key)] = None
                return out
            out[str(key)] = self.parse_object(depth + 1)

    def parse_object(self, depth=0):
        if depth > 64:
            raise ValueError("object nesting too deep")
        self.skip_ws()
        data = self.data
        p = self.pos
        if p >= self.end:
            raise ValueError("unexpected end of data")
        c = data[p]
        if c == 0x2F:
            return self.parse_name()
        if c == 0x28:
            return self.parse_literal_string()
        if c == 0x3C:
            if p + 1 < self.end and data[p + 1] == 0x3C:
                return self.parse_dict(depth)
            return self.parse_hex_string()
        if c == 0x5B:
            return self.parse_array(depth)
        if c in _NUMBER_START:
            num = self.parse_number()
            if self.refs and isinstance(num, int) and num >= 0:
                ref = self._try_ref(num)
                if ref is not None:
                    return ref
            return num
        word = self.read_word()
        if word == "true":
            return True
        if word == "false":
            return False
        if word == "null":
            return None
        return _Keyword(word)

    def _try_ref(self, num):
        save = self.pos
        self.skip_ws()
        try:
            gen = self.parse_number()
        except (ValueError, IndexError):
            self.pos = save
            return None
        if not isinstance(gen, int) or gen < 0:
            self.pos = save
            return None
        self.skip_ws()
        if self.data[self.pos:self.pos + 1] == b"R":
            after = self.pos + 1
            if (after >= self.end or self.data[after] in _WHITESPACE
                    or self.data[after] in _DELIMS):
                self.pos = after
                return _Ref(num, gen)
        self.pos = save
        return None


_NAME_ESCAPE_RE = re.compile(rb"#([0-9A-Fa-f]{2})")


def _decode_text_string(raw):
    """Decode a PDF text string (UTF-16BE/UTF-8 with BOM, else PDFDoc)."""
    if not isinstance(raw, bytes):
        return ""
    if raw[:2] == b"\xfe\xff":
        return raw[2:].decode("utf-16-be", "ignore")
    if raw[:2] == b"\xff\xfe":
        return raw[2:].decode("utf-16-le", "ignore")
    if raw[:3] == b"\xef\xbb\xbf":
        return raw[3:].decode("utf-8", "ignore")
    return raw.decode("latin-1")


# ---------------------------------------------------------------------------
# Stream filters
# ---------------------------------------------------------------------------

def _flate_decode(data):
    try:
        return zlib.decompress(data)
    except zlib.error:
        pass
    for wbits in (15, -15):
        try:
            obj = zlib.decompressobj(wbits)
            out = obj.decompress(data)
            out += obj.flush()
            if out:
                return out
        except zlib.error:
            continue
    return b""


def _ascii_hex_decode(data):
    end = data.find(b">")
    if end >= 0:
        data = data[:end]
    raw = b"".join(data.split())
    if len(raw) % 2:
        raw += b"0"
    try:
        return binascii.unhexlify(raw)
    except (binascii.Error, ValueError):
        return b""


def _ascii85_decode(data):
    out = bytearray()
    group = []
    for byte in data:
        if byte == 0x7E:  # '~' ends the data
            break
        if byte in _WHITESPACE:
            continue
        if byte == 0x7A:  # 'z' == four zero bytes
            if not group:
                out += b"\x00\x00\x00\x00"
            continue
        if byte < 33 or byte > 117:
            continue
        group.append(byte - 33)
        if len(group) == 5:
            value = 0
            for digit in group:
                value = value * 85 + digit
            out += (value & 0xFFFFFFFF).to_bytes(4, "big")
            group = []
    if group:
        width = len(group)
        group.extend([84] * (5 - width))
        value = 0
        for digit in group:
            value = value * 85 + digit
        out += (value & 0xFFFFFFFF).to_bytes(4, "big")[:width - 1]
    return bytes(out)


def _run_length_decode(data):
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        length = data[i]
        i += 1
        if length == 128:
            break
        if length < 128:
            out += data[i:i + length + 1]
            i += length + 1
        else:
            if i < n:
                out += bytes([data[i]]) * (257 - length)
                i += 1
    return bytes(out)


def _lzw_decode(data, early=1):
    out = bytearray()
    table = [bytes([i]) for i in range(256)] + [b"", b""]
    nbits = 9
    buf = 0
    avail = 0
    prev = None
    for byte in data:
        buf = (buf << 8) | byte
        avail += 8
        while avail >= nbits:
            avail -= nbits
            code = (buf >> avail) & ((1 << nbits) - 1)
            if code == 256:
                del table[258:]
                nbits = 9
                prev = None
                continue
            if code == 257:
                return bytes(out)
            if prev is None:
                if code >= len(table):
                    return bytes(out)
                entry = table[code]
            elif code < len(table):
                entry = table[code]
                table.append(prev + entry[:1])
            elif code == len(table):
                entry = prev + prev[:1]
                table.append(entry)
            else:
                return bytes(out)
            out += entry
            prev = entry
            if len(table) + early >= (1 << nbits) and nbits < 12:
                nbits += 1
    return bytes(out)


def _apply_predictor(data, parms):
    if not isinstance(parms, dict):
        return data
    try:
        predictor = int(parms.get("Predictor", 1))
    except (TypeError, ValueError):
        return data
    if predictor < 2:
        return data
    try:
        colors = int(parms.get("Colors", 1) or 1)
        bpc = int(parms.get("BitsPerComponent", 8) or 8)
        columns = int(parms.get("Columns", 1) or 1)
    except (TypeError, ValueError):
        return data
    if colors <= 0 or bpc <= 0 or columns <= 0:
        return data
    bpp = max(1, (colors * bpc + 7) // 8)
    rowlen = (colors * bpc * columns + 7) // 8
    if predictor == 2:  # TIFF horizontal differencing
        if bpc != 8:
            return data
        out = bytearray(data)
        for start in range(0, len(out), rowlen):
            stop = min(start + rowlen, len(out))
            for i in range(start + bpp, stop):
                out[i] = (out[i] + out[i - bpp]) & 0xFF
        return bytes(out)
    # PNG predictors (10 = None, 11 = Sub, 12 = Up, 13 = Average, 14 = Paeth,
    # 15 = optimum chosen per row and stored in the leading filter byte).
    out = bytearray()
    prev = bytearray(rowlen)
    i = 0
    n = len(data)
    while i < n:
        ftype = data[i]
        i += 1
        row = bytearray(data[i:i + rowlen])
        i += rowlen
        if len(row) < rowlen:
            row += b"\x00" * (rowlen - len(row))
        if ftype == 1:
            for j in range(bpp, rowlen):
                row[j] = (row[j] + row[j - bpp]) & 0xFF
        elif ftype == 2:
            for j in range(rowlen):
                row[j] = (row[j] + prev[j]) & 0xFF
        elif ftype == 3:
            for j in range(rowlen):
                left = row[j - bpp] if j >= bpp else 0
                row[j] = (row[j] + ((left + prev[j]) >> 1)) & 0xFF
        elif ftype == 4:
            for j in range(rowlen):
                left = row[j - bpp] if j >= bpp else 0
                upleft = prev[j - bpp] if j >= bpp else 0
                p = left + prev[j] - upleft
                pa = abs(p - left)
                pb = abs(p - prev[j])
                pc = abs(p - upleft)
                if pa <= pb and pa <= pc:
                    pred = left
                elif pb <= pc:
                    pred = prev[j]
                else:
                    pred = upleft
                row[j] = (row[j] + pred) & 0xFF
        out += row
        prev = row
    return bytes(out)


# ---------------------------------------------------------------------------
# Encodings (code -> unicode tables for the simple-font encodings)
# ---------------------------------------------------------------------------

_WINANSI = None
_MACROMAN = None
_STANDARD = None

_STANDARD_HIGH = {
    0xA1: "\u00a1", 0xA2: "\u00a2", 0xA3: "\u00a3", 0xA4: "\u2044",
    0xA5: "\u00a5", 0xA6: "\u0192", 0xA7: "\u00a7", 0xA8: "\u00a4",
    0xA9: "'", 0xAA: "\u201c", 0xAB: "\u00ab", 0xAC: "\u2039",
    0xAD: "\u203a", 0xAE: "fi", 0xAF: "fl", 0xB1: "\u2013",
    0xB2: "\u2020", 0xB3: "\u2021", 0xB4: "\u00b7", 0xB6: "\u00b6",
    0xB7: "\u2022", 0xB8: "\u201a", 0xB9: "\u201e", 0xBA: "\u201d",
    0xBB: "\u00bb", 0xBC: "\u2026", 0xBD: "\u2030", 0xBF: "\u00bf",
    0xC1: "`", 0xC2: "\u00b4", 0xC3: "\u02c6", 0xC4: "\u02dc",
    0xC5: "\u00af", 0xC6: "\u02d8", 0xC7: "\u02d9", 0xC8: "\u00a8",
    0xCA: "\u02da", 0xCB: "\u00b8", 0xCD: "\u02dd", 0xCE: "\u02db",
    0xCF: "\u02c7", 0xD0: "\u2014", 0xE1: "\u00c6", 0xE3: "\u00aa",
    0xE8: "\u0141", 0xE9: "\u00d8", 0xEA: "\u0152", 0xEB: "\u00ba",
    0xF1: "\u00e6", 0xF5: "\u0131", 0xF8: "\u0142", 0xF9: "\u00f8",
    0xFA: "\u0153", 0xFB: "\u00df",
}

# Glyph names that occur in /Differences arrays, for fonts without ToUnicode.
_GLYPH_UNI = {
    "space": " ", "exclam": "!", "quotedbl": '"', "numbersign": "#",
    "dollar": "$", "percent": "%", "ampersand": "&", "quotesingle": "'",
    "quoteright": "\u2019", "quoteleft": "\u2018", "parenleft": "(",
    "parenright": ")", "asterisk": "*", "plus": "+", "comma": ",",
    "hyphen": "-", "minus": "-", "period": ".", "slash": "/", "colon": ":",
    "semicolon": ";", "less": "<", "equal": "=", "greater": ">",
    "question": "?", "at": "@", "bracketleft": "[", "backslash": "\\",
    "bracketright": "]", "asciicircum": "^", "underscore": "_",
    "grave": "`", "braceleft": "{", "bar": "|", "braceright": "}",
    "asciitilde": "~", "zero": "0", "one": "1", "two": "2", "three": "3",
    "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8",
    "nine": "9", "exclamdown": "\u00a1", "cent": "\u00a2",
    "sterling": "\u00a3", "fraction": "\u2044", "yen": "\u00a5",
    "florin": "\u0192", "section": "\u00a7", "currency": "\u00a4",
    "quotedblleft": "\u201c", "quotedblright": "\u201d",
    "quotesinglbase": "\u201a", "quotedblbase": "\u201e",
    "guillemotleft": "\u00ab", "guillemotright": "\u00bb",
    "guilsinglleft": "\u2039", "guilsinglright": "\u203a", "fi": "fi",
    "fl": "fl", "ff": "ff", "ffi": "ffi", "ffl": "ffl",
    "endash": "\u2013", "emdash": "\u2014", "dagger": "\u2020",
    "daggerdbl": "\u2021", "periodcentered": "\u00b7", "paragraph": "\u00b6",
    "bullet": "\u2022", "ellipsis": "\u2026", "perthousand": "\u2030",
    "questiondown": "\u00bf", "acute": "\u00b4", "circumflex": "\u02c6",
    "tilde": "\u02dc", "macron": "\u00af", "breve": "\u02d8",
    "dotaccent": "\u02d9", "dieresis": "\u00a8", "ring": "\u02da",
    "cedilla": "\u00b8", "hungarumlaut": "\u02dd", "ogonek": "\u02db",
    "caron": "\u02c7", "AE": "\u00c6", "ae": "\u00e6", "OE": "\u0152",
    "oe": "\u0153", "Oslash": "\u00d8", "oslash": "\u00f8",
    "Lslash": "\u0141", "lslash": "\u0142", "germandbls": "\u00df",
    "dotlessi": "\u0131", "ordfeminine": "\u00aa", "ordmasculine": "\u00ba",
    "degree": "\u00b0", "plusminus": "\u00b1", "multiply": "\u00d7",
    "divide": "\u00f7", "mu": "\u00b5", "brokenbar": "\u00a6",
    "copyright": "\u00a9", "registered": "\u00ae", "trademark": "\u2122",
    "Euro": "\u20ac", "logicalnot": "\u00ac", "onehalf": "\u00bd",
    "onequarter": "\u00bc", "threequarters": "\u00be", "onefifth": "\u2155",
    "twosuperior": "\u00b2", "threesuperior": "\u00b3",
    "nbspace": " ", "nonbreakingspace": " ",
}


def _base_encoding_table(name):
    """Return a ``{code: text}`` table for a standard simple-font encoding."""
    global _WINANSI, _MACROMAN, _STANDARD
    name = str(name or "StandardEncoding")
    if name in ("WinAnsiEncoding", "WinAnsi"):
        if _WINANSI is None:
            table = {}
            for code in range(256):
                try:
                    table[code] = bytes([code]).decode("cp1252")
                except UnicodeDecodeError:
                    table[code] = None
            _WINANSI = table
        return _WINANSI
    if name == "MacRomanEncoding":
        if _MACROMAN is None:
            table = {}
            for code in range(256):
                try:
                    table[code] = bytes([code]).decode("mac_roman")
                except UnicodeDecodeError:
                    table[code] = None
            _MACROMAN = table
        return _MACROMAN
    if _STANDARD is None:
        table = {}
        for code in range(0x20, 0x7F):
            table[code] = chr(code)
        table[0x27] = "\u2019"
        table[0x60] = "\u2018"
        table.update(_STANDARD_HIGH)
        _STANDARD = table
    return _STANDARD


def _glyph_name_to_text(name):
    if name in _GLYPH_UNI:
        return _GLYPH_UNI[name]
    if len(name) == 1:
        return name
    base = name.split(".")[0]
    if base != name and base:
        return _glyph_name_to_text(base)
    return None


# ---------------------------------------------------------------------------
# ToUnicode CMaps
# ---------------------------------------------------------------------------

class _CMap(object):
    """Parsed ``/ToUnicode`` CMap: source code -> unicode text."""

    __slots__ = ("map", "lengths")

    def __init__(self):
        self.map = {}
        self.lengths = set()


    def __len__(self):
        return len(self.map)


def _utf16be_text(raw):
    if not raw:
        return ""
    if len(raw) % 2:
        raw = raw[:-1]
    if not raw:
        return ""
    return raw.decode("utf-16-be", "ignore")


def _parse_tounicode(data):
    cmap = _CMap()
    lexer = _Lexer(data, refs=False)
    tokens = []
    while True:
        lexer.skip_ws()
        if lexer.pos >= lexer.end:
            break
        try:
            tokens.append(lexer.parse_object())
        except (ValueError, IndexError):
            lexer.pos += 1
    i = 0
    total = len(tokens)
    while i < total:
        token = tokens[i]
        if token == "begincodespacerange":
            i += 1
            while i + 1 < total and tokens[i] != "endcodespacerange":
                low = tokens[i]
                if isinstance(low, bytes):
                    cmap.lengths.add(len(low))
                i += 2
            i += 1
        elif token == "beginbfchar":
            i += 1
            while i + 1 < total and tokens[i] != "endbfchar":
                src = tokens[i]
                dst = tokens[i + 1]
                if isinstance(src, bytes):
                    code = int.from_bytes(src, "big")
                    if isinstance(dst, bytes):
                        text = _utf16be_text(dst)
                    else:
                        text = ""
                    if text:
                        cmap.map[code] = text
                        cmap.lengths.add(len(src))
                i += 2
            i += 1
        elif token == "beginbfrange":
            i += 1
            while i + 2 < total and tokens[i] != "endbfrange":
                low = tokens[i]
                high = tokens[i + 1]
                dst = tokens[i + 2]
                if not isinstance(low, bytes) or not isinstance(high, bytes):
                    i += 3
                    continue
                lo = int.from_bytes(low, "big")
                hi = int.from_bytes(high, "big")
                width = len(low)
                cmap.lengths.add(width)
                span = hi - lo
                if span < 0 or span > 0xFFFF:
                    i += 3
                    continue
                if isinstance(dst, list):
                    for offset, item in enumerate(dst[:span + 1]):
                        if isinstance(item, bytes):
                            text = _utf16be_text(item)
                            if text:
                                cmap.map[lo + offset] = text
                elif isinstance(dst, bytes):
                    base = int.from_bytes(dst, "big")
                    size = len(dst)
                    for offset in range(span + 1):
                        value = (base + offset) & ((1 << (8 * size)) - 1)
                        text = _utf16be_text(value.to_bytes(size, "big"))
                        if text:
                            cmap.map[lo + offset] = text
                i += 3
            i += 1
        elif token in ("endcodespacerange", "endbfchar", "endbfrange"):
            i += 1
        else:
            i += 1
    return cmap


# ---------------------------------------------------------------------------
# Fonts
# ---------------------------------------------------------------------------

_SUBSET_PREFIX_RE = re.compile(r"^[A-Z]{6}\+")


def _clean_font_name(base):
    if isinstance(base, _Name):
        name = str(base)
    elif isinstance(base, str):
        name = base
    else:
        return ""
    return _SUBSET_PREFIX_RE.sub("", name)


class _Font(object):
    """Decodes byte codes into text and widths for one PDF font."""

    __slots__ = ("doc", "name", "composite", "cmap", "enc", "enc_fallback",
                 "widths", "first_char", "missing_width", "dw", "w_map",
                 "cache", "nbytes", "gscale", "warn", "warned")

    def __init__(self, doc, fdict, warn):
        self.doc = doc
        self.warn = warn
        self.warned = False
        self.cache = {}
        self.name = _clean_font_name(fdict.get("BaseFont"))
        subtype = fdict.get("Subtype")
        self.composite = (subtype == "Type0")
        self.nbytes = 2 if self.composite else 1
        self.gscale = 1.0
        self.widths = None
        self.first_char = 0
        # No /Widths: a nominal 0.5 em advance keeps word gaps usable.  It is
        # only a fallback; embedded text fonts almost always carry widths.
        self.missing_width = 500.0
        self.dw = 1000.0
        self.w_map = None
        self.cmap = None
        self.enc = None
        self.enc_fallback = False

        to_unicode = doc.resolve(fdict.get("ToUnicode"))
        if isinstance(to_unicode, _Stream):
            try:
                self.cmap = _parse_tounicode(doc.decode_stream(to_unicode))
            except _UnsupportedFilter as exc:
                warn("font /%s: /ToUnicode uses unsupported filter /%s"
                     % (self.name, exc.name))
            except Exception:
                warn("font /%s: /ToUnicode could not be parsed" % self.name)
        if self.cmap is not None and not len(self.cmap):
            self.cmap = None
        if self.cmap is not None and self.composite:
            if self.cmap.lengths and len(self.cmap.lengths) == 1:
                only = next(iter(self.cmap.lengths))
                if only in (1, 2):
                    self.nbytes = only

        if self.composite:
            self._init_composite(fdict)
        else:
            self._init_simple(fdict, subtype)
        if self.cmap is None and self.enc is None and not self.warned:
            self.warned = True
            warn("font /%s has no /ToUnicode and no usable encoding; "
                 "glyphs skipped" % self.name)

    # -- initialisation -----------------------------------------------------
    def _init_simple(self, fdict, subtype):
        doc = self.doc
        encoding = doc.resolve(fdict.get("Encoding"))
        base_name = "StandardEncoding"
        differences = None
        if isinstance(encoding, _Name):
            candidate = str(encoding)
            if candidate in ("WinAnsiEncoding", "MacRomanEncoding",
                             "StandardEncoding"):
                base_name = candidate
        elif isinstance(encoding, dict):
            base_encoding = doc.resolve(encoding.get("BaseEncoding"))
            if isinstance(base_encoding, _Name):
                candidate = str(base_encoding)
                if candidate in ("WinAnsiEncoding", "MacRomanEncoding",
                                 "StandardEncoding"):
                    base_name = candidate
            differences = doc.resolve(encoding.get("Differences"))
        table = dict(_base_encoding_table(base_name))
        if isinstance(differences, list):
            code = 0
            for item in differences:
                item = doc.resolve(item)
                if isinstance(item, (int, float)) and not isinstance(item, bool):
                    code = int(item)
                elif isinstance(item, str):
                    table[code] = _glyph_name_to_text(str(item))
                    code += 1
        self.enc = table
        self.enc_fallback = True

        first = doc.resolve(fdict.get("FirstChar"))
        widths = doc.resolve(fdict.get("Widths"))
        if isinstance(first, (int, float)):
            self.first_char = int(first)
        if isinstance(widths, list):
            cleaned = []
            for value in widths:
                value = doc.resolve(value)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    cleaned.append(float(value))
                else:
                    cleaned.append(0.0)
            self.widths = cleaned

        descriptor = doc.resolve(fdict.get("FontDescriptor"))
        if isinstance(descriptor, dict):
            missing = doc.resolve(descriptor.get("MissingWidth"))
            if isinstance(missing, (int, float)) and not isinstance(missing, bool):
                self.missing_width = float(missing)
        if subtype == "Type3":
            matrix = doc.resolve(fdict.get("FontMatrix"))
            if isinstance(matrix, list) and matrix:
                first_value = doc.resolve(matrix[0])
                if isinstance(first_value, (int, float)) and first_value:
                    self.gscale = float(first_value) * 1000.0

    def _init_composite(self, fdict):
        doc = self.doc
        descendants = doc.resolve(fdict.get("DescendantFonts"))
        descendant = {}
        if isinstance(descendants, list) and descendants:
            candidate = doc.resolve(descendants[0])
            if isinstance(candidate, dict):
                descendant = candidate
        width = doc.resolve(descendant.get("DW"))
        if isinstance(width, (int, float)) and not isinstance(width, bool):
            self.dw = float(width)
        w_array = doc.resolve(descendant.get("W"))
        mapping = {}
        if isinstance(w_array, list):
            i = 0
            total = len(w_array)
            while i < total:
                head = doc.resolve(w_array[i])
                if not isinstance(head, (int, float)):
                    i += 1
                    continue
                head = int(head)
                if i + 1 < total:
                    second = doc.resolve(w_array[i + 1])
                    if isinstance(second, list):
                        for offset, value in enumerate(second):
                            value = doc.resolve(value)
                            if isinstance(value, (int, float)):
                                mapping[head + offset] = float(value)
                        i += 2
                        continue
                    if i + 2 < total:
                        last = doc.resolve(w_array[i + 2])
                        if isinstance(second, (int, float)) and isinstance(
                                last, (int, float)):
                            span = int(second) - head
                            if 0 <= span <= 65535:
                                for cid in range(head, head + span + 1):
                                    mapping[cid] = float(last)
                            i += 3
                            continue
                i += 1
        self.w_map = mapping

    # -- decoding -----------------------------------------------------------
    def glyph(self, code):
        cached = self.cache.get(code)
        if cached is None:
            cached = self._make(code)
            self.cache[code] = cached
        return cached

    def _make(self, code):
        text = ""
        if self.cmap is not None:
            text = self.cmap.map.get(code, "")
            if not text and self.enc_fallback and self.enc is not None:
                text = self.enc.get(code) or ""
        elif self.enc is not None:
            text = self.enc.get(code) or ""
        width = self._width(code)
        return (text, width)

    def _width(self, code):
        """Return the glyph advance in em (1.0 == the font size)."""
        if self.composite:
            if self.w_map:
                return self.w_map.get(code, self.dw) * 0.001
            return self.dw * 0.001
        if self.widths is not None:
            index = code - self.first_char
            if 0 <= index < len(self.widths):
                return self.widths[index] * 0.001 * self.gscale
        return self.missing_width * 0.001

    def codes(self, data):
        """Split a shown string into character codes."""
        if self.nbytes == 1:
            return data
        out = []
        total = len(data) - 1
        for i in range(0, total, 2):
            out.append((data[i] << 8) | data[i + 1])
        return out


# ---------------------------------------------------------------------------
# Document: cross references, object streams, page tree
# ---------------------------------------------------------------------------

_OBJ_RE = re.compile(
    rb"(?<![0-9])(\d{1,10})[ \t\r\n\f\x00]+(\d{1,5})[ \t\r\n\f\x00]+obj\b")


class _Document(object):
    """Random access to the objects of one PDF file."""

    def __init__(self, data):
        self.data = data
        self.n = len(data)
        self.xref = {}
        self.cache = {}
        self.trailer = {}
        self.warnings = []
        self._scan = None
        self._objstm = {}
        self._fonts = {}
        self._load()

    # -- loading ------------------------------------------------------------
    def _load(self):
        try:
            self._load_xref_chain()
        except Exception:
            pass
        if not self.trailer.get("Root"):
            try:
                self._linear_scan()
            except Exception:
                pass
        if not self.trailer.get("Root"):
            try:
                root = self._find_catalog()
                if root is not None:
                    self.trailer["Root"] = _Ref(root, 0)
            except Exception:
                pass
        if not self.xref and self._scan is None:
            self.warnings.append("xref: no usable cross-reference data; "
                                 "objects located by linear scan")

    def _find_startxref(self):
        index = self.data.rfind(b"startxref")
        if index >= 0:
            lexer = _Lexer(self.data, index + 9, refs=False)
            try:
                return int(lexer.parse_number())
            except (ValueError, IndexError):
                pass
        return None

    def _load_xref_chain(self):
        offset = self._find_startxref()
        if offset is None:
            raise ValueError("no startxref")
        lexer = _Lexer(self.data)
        seen = set()
        while isinstance(offset, int) and 0 <= offset < self.n and offset not in seen:
            seen.add(offset)
            lexer.pos = offset
            lexer.skip_ws()
            if self.data.startswith(b"xref", lexer.pos):
                lexer.pos += 4
                entries, trailer = self._read_xref_table(lexer)
                self._merge_entries(entries)
                self._merge_trailer(trailer)
                hybrid = trailer.get("XRefStm")
                if isinstance(hybrid, int) and 0 <= hybrid < self.n:
                    try:
                        more, trailer2 = self._read_xref_stream(hybrid)
                        self._merge_entries(more)
                        self._merge_trailer(trailer2)
                    except Exception:
                        pass
                offset = trailer.get("Prev")
            else:
                entries, trailer = self._read_xref_stream(offset)
                self._merge_entries(entries)
                self._merge_trailer(trailer)
                offset = trailer.get("Prev")
        if not self.xref:
            raise ValueError("empty xref")

    def _merge_entries(self, entries):
        for num, entry in entries.items():
            if num not in self.xref:
                self.xref[num] = entry

    def _merge_trailer(self, trailer):
        if not isinstance(trailer, dict):
            return
        for key, value in trailer.items():
            if key not in self.trailer or self.trailer[key] is None:
                self.trailer[key] = value

    def _read_xref_table(self, lexer):
        entries = {}
        while True:
            lexer.skip_ws()
            if lexer.pos >= self.n:
                raise ValueError("truncated xref table")
            if self.data.startswith(b"trailer", lexer.pos):
                lexer.pos += 7
                trailer = lexer.parse_object()
                return entries, trailer if isinstance(trailer, dict) else {}
            first = int(lexer.parse_number())
            count = int(lexer.parse_number())
            if count < 0 or count > 10000000:
                raise ValueError("implausible xref subsection")
            for i in range(count):
                offset = int(lexer.parse_number())
                lexer.parse_number()  # generation
                lexer.skip_ws()
                kind = self.data[lexer.pos:lexer.pos + 1]
                lexer.pos += 1
                if kind == b"n" and offset > 0:
                    entries[first + i] = (1, offset)

    def _read_xref_stream(self, offset):
        lexer = _Lexer(self.data, offset)
        _, _, obj = self._parse_indirect(lexer)
        if not isinstance(obj, _Stream):
            raise ValueError("not a cross-reference stream")
        raw = self.decode_stream(obj)
        dictionary = obj.dict
        widths = self.resolve(dictionary.get("W"))
        if not isinstance(widths, list) or len(widths) < 3:
            raise ValueError("cross-reference stream without /W")
        widths = [int(self.resolve(w) or 0) for w in widths[:3]]
        size = int(self.resolve(dictionary.get("Size")) or 0)
        index = self.resolve(dictionary.get("Index"))
        if not isinstance(index, list) or len(index) < 2:
            index = [0, size]
        pairs = []
        for i in range(0, len(index) - 1, 2):
            pairs.append((int(self.resolve(index[i]) or 0),
                          int(self.resolve(index[i + 1]) or 0)))
        entries = {}
        rowlen = sum(widths)
        if rowlen <= 0:
            raise ValueError("cross-reference stream with zero row width")
        pos = 0
        for start, count in pairs:
            for i in range(count):
                if pos + rowlen > len(raw):
                    break
                fields = []
                cursor = pos
                for width in widths:
                    if width == 0:
                        fields.append(None)
                    else:
                        fields.append(int.from_bytes(raw[cursor:cursor + width],
                                                     "big"))
                        cursor += width
                pos += rowlen
                kind = fields[0] if fields[0] is not None else 1
                num = start + i
                if kind == 1 and fields[1]:
                    entries[num] = (1, fields[1])
                elif kind == 2 and fields[1] is not None:
                    entries[num] = (2, fields[1], fields[2] or 0)
        return entries, dictionary

    def _build_scan(self):
        if self._scan is not None:
            return self._scan
        scan = {}
        for match in _OBJ_RE.finditer(self.data):
            scan[int(match.group(1))] = match.start()
        self._scan = scan
        return scan

    def _linear_scan(self):
        self._build_scan()
        for match in re.finditer(rb"trailer", self.data):
            lexer = _Lexer(self.data, match.end())
            try:
                trailer = lexer.parse_object()
            except Exception:
                continue
            if isinstance(trailer, dict):
                self._merge_trailer(trailer)

    def _find_catalog(self):
        for match in re.finditer(rb"/Type\s*/Catalog\b", self.data):
            head = self.data.rfind(b"obj", 0, match.start())
            if head < 0:
                continue
            start = max(0, head - 40)
            numbers = re.findall(rb"(\d{1,10})[ \t\r\n\f\x00]+(\d{1,5})",
                                 self.data[start:head])
            if numbers:
                return int(numbers[-1][0])
        return None

    # -- object access ------------------------------------------------------
    def resolve(self, obj, depth=0):
        while isinstance(obj, _Ref) and depth < 40:
            obj = self.get_object(obj.num)
            depth += 1
        return obj

    def get_object(self, num):
        if num in self.cache:
            return self.cache[num]
        self.cache[num] = None  # recursion guard
        obj = None
        try:
            entry = self.xref.get(num)
            if entry is None:
                scan = self._build_scan()
                offset = scan.get(num)
                if offset is not None:
                    entry = (1, offset)
            if entry is not None:
                if entry[0] == 1:
                    lexer = _Lexer(self.data, entry[1])
                    found, _, obj = self._parse_indirect(lexer)
                    if found != num:
                        obj = None
                elif entry[0] == 2:
                    obj = self._object_from_stream(entry[1], entry[2], num)
        except Exception:
            obj = None
        self.cache[num] = obj
        return obj

    def _parse_indirect(self, lexer):
        num = int(lexer.parse_number())
        gen = int(lexer.parse_number())
        lexer.skip_ws()
        if lexer.read_word() != "obj":
            raise ValueError("expected an object header")
        lexer.skip_ws()
        obj = lexer.parse_object()
        lexer.skip_ws()
        if isinstance(obj, dict) and self.data.startswith(b"stream", lexer.pos):
            lexer.pos += 6
            if self.data[lexer.pos:lexer.pos + 2] == b"\r\n":
                lexer.pos += 2
            elif self.data[lexer.pos:lexer.pos + 1] in (b"\n", b"\r"):
                lexer.pos += 1
            raw = self._read_stream_data(lexer.pos, obj)
            obj = _Stream(obj, raw)
        return num, gen, obj

    def _read_stream_data(self, start, dictionary):
        length = dictionary.get("Length")
        if isinstance(length, _Ref):
            try:
                length = self.get_object(length.num)
            except Exception:
                length = None
        if isinstance(length, int) and 0 <= length <= self.n - start:
            end = start + length
            probe = _Lexer(self.data, end, refs=False)
            try:
                probe.skip_ws()
            except Exception:
                probe.pos = end
            if self.data.startswith(b"endstream", probe.pos):
                return self.data[start:end]
        index = self.data.find(b"endstream", start)
        if index < 0:
            index = self.n
        end = index
        if end > start and self.data[end - 1:end] == b"\n":
            end -= 1
        if end > start and self.data[end - 1:end] == b"\r":
            end -= 1
        return self.data[start:end]

    def _object_from_stream(self, stream_num, index, num):
        objects = self._objstm.get(stream_num)
        if objects is None:
            objects = {}
            stream = self.get_object(stream_num)
            if isinstance(stream, _Stream):
                data = self.decode_stream(stream)
                count = int(self.resolve(stream.dict.get("N")) or 0)
                first = int(self.resolve(stream.dict.get("First")) or 0)
                header = _Lexer(data, refs=False)
                pairs = []
                for _ in range(count):
                    try:
                        pairs.append((int(header.parse_number()),
                                      int(header.parse_number())))
                    except (ValueError, IndexError):
                        break
                for obj_num, rel in pairs:
                    try:
                        body = _Lexer(data, first + rel)
                        objects[obj_num] = body.parse_object()
                    except Exception:
                        objects[obj_num] = None
            self._objstm[stream_num] = objects
        if num in objects:
            return objects[num]
        keys = list(objects.keys())
        if 0 <= index < len(keys):
            return objects[keys[index]]
        return None

    # -- decoding -----------------------------------------------------------
    def decode_stream(self, stream, parms_override=None):
        raw = stream.raw
        filters = self.resolve(stream.dict.get("Filter"))
        parms = self.resolve(stream.dict.get("DecodeParms"))
        if filters is None:
            return raw
        if not isinstance(filters, list):
            filters = [filters]
        if not isinstance(parms, list):
            parms = [parms] * len(filters)
        data = raw
        for index, item in enumerate(filters):
            item = self.resolve(item)
            name = str(item)
            settings = parms[index] if index < len(parms) else None
            settings = self.resolve(settings)
            if isinstance(settings, _Stream):
                settings = settings.dict
            if not isinstance(settings, dict):
                settings = {}
            if name in ("FlateDecode", "Fl"):
                data = _apply_predictor(_flate_decode(data), settings)
            elif name in ("LZWDecode", "LZW"):
                early = settings.get("EarlyChange", 1)
                try:
                    early = int(early)
                except (TypeError, ValueError):
                    early = 1
                data = _apply_predictor(_lzw_decode(data, early), settings)
            elif name in ("ASCIIHexDecode", "AHx"):
                data = _ascii_hex_decode(data)
            elif name in ("ASCII85Decode", "A85"):
                data = _ascii85_decode(data)
            elif name in ("RunLengthDecode", "RL"):
                data = _run_length_decode(data)
            elif name == "Crypt":
                pass
            else:
                raise _UnsupportedFilter(name)
        return data

    # -- page tree ----------------------------------------------------------
    def page_list(self):
        pages = []
        root = self.resolve(self.trailer.get("Root"))
        node = self.resolve(root.get("Pages")) if isinstance(root, dict) else None
        if isinstance(node, dict):
            try:
                self._walk_pages(node, {}, 0, set(), pages)
            except Exception:
                pages = []
        if not pages:
            pages = self._scan_pages()
        return pages

    def _walk_pages(self, node, inherited, depth, seen, out):
        if depth > 64:
            return
        node_id = id(node)
        if node_id in seen:
            return
        seen.add(node_id)
        attrs = dict(inherited)
        for key in ("Resources", "MediaBox", "CropBox", "Rotate"):
            if key in node:
                attrs[key] = node[key]
        kids = self.resolve(node.get("Kids"))
        node_type = node.get("Type")
        if node_type == "Pages" or (isinstance(kids, list) and node_type != "Page"):
            if isinstance(kids, list):
                for kid in kids:
                    child = self.resolve(kid)
                    if isinstance(child, dict):
                        self._walk_pages(child, attrs, depth + 1, seen, out)
            return
        out.append((node, attrs))

    def _scan_pages(self):
        found = []
        try:
            scan = self._build_scan()
        except Exception:
            return found
        if len(scan) > 50000:
            return found
        for num in sorted(scan, key=lambda value: scan[value]):
            obj = self.get_object(num)
            if isinstance(obj, dict) and obj.get("Type") == "Page":
                attrs = {}
                for key in ("Resources", "MediaBox", "CropBox", "Rotate"):
                    if key in obj:
                        attrs[key] = obj[key]
                parent = self.resolve(obj.get("Parent"))
                if isinstance(parent, dict):
                    for key in ("Resources", "MediaBox", "CropBox", "Rotate"):
                        if key in parent and key not in attrs:
                            attrs[key] = parent[key]
                found.append((obj, attrs))
        return found

    def font_for(self, resources, name, warn):
        resources = self.resolve(resources)
        if not isinstance(resources, dict):
            return None
        fonts = self.resolve(resources.get("Font"))
        if not isinstance(fonts, dict):
            return None
        ref = fonts.get(name)
        font_dict = self.resolve(ref)
        if not isinstance(font_dict, dict):
            return None
        key = id(font_dict)
        font = self._fonts.get(key)
        if font is None:
            font = _Font(self, font_dict, warn)
            self._fonts[key] = font
        return font


# ---------------------------------------------------------------------------
# Content-stream interpretation
# ---------------------------------------------------------------------------

class _GState(object):
    """Graphics/text state that ``q`` and ``Q`` save and restore."""

    __slots__ = ("ctm", "tm", "tlm", "font", "fontsize", "charspace",
                 "wordspace", "hscale", "leading", "rise", "pen",
                 "matrix", "scale", "dirty")

    def __init__(self, ctm):
        self.ctm = ctm
        self.tm = _IDENT
        self.tlm = _IDENT
        self.font = None
        self.fontsize = 0.0
        self.charspace = 0.0
        self.wordspace = 0.0
        self.hscale = 1.0
        self.leading = 0.0
        self.rise = 0.0
        self.pen = 0.0
        self.matrix = ctm
        self.scale = 1.0
        self.dirty = True

    def clone(self):
        other = _GState(self.ctm)
        for slot in self.__slots__:
            setattr(other, slot, getattr(self, slot))
        return other

    def refresh(self):
        matrix = _mat_mul(self.tm, self.ctm)
        self.matrix = matrix
        det = matrix[0] * matrix[3] - matrix[1] * matrix[2]
        self.scale = math.sqrt(abs(det)) if det else 1.0
        self.dirty = False


def _line_jump(size):
    """Largest horizontal gap (in points) still treated as the same line."""
    two_em = _LINE_JUMP * size
    return two_em if two_em > _LINE_JUMP_MIN else _LINE_JUMP_MIN


def _band_width(band):
    """Widest contiguous stretch of one band, ignoring gaps wider than two em.

    A band that still holds two columns is measured as one column wide, so it
    counts towards the corridor statistics instead of being mistaken for a
    full-width title.
    """
    ordered = sorted(band, key=lambda run: run[1])
    best = 0.0
    start = ordered[0][1]
    end = ordered[0][2]
    for run in ordered[1:]:
        if run[1] - end >= _line_jump(run[4]):
            if end - start > best:
                best = end - start
            start = run[1]
            end = run[2]
        elif run[2] > end:
            end = run[2]
    if end - start > best:
        best = end - start
    return best


class _Cluster(object):
    """One visual line: the text runs that share a vertical band.

    ``center`` is the vertical centre of the first run; the band test uses
    ``0.6 * max(size)`` so raised superscripts, subscripts, citation numbers
    and inline formulas join the line they belong to.  Runs are kept as
    separate boxes and sorted by ``x0`` when the line is assembled, so a
    bracket, a raised number and the closing bracket keep their order.
    """

    __slots__ = ("center", "size", "font", "runs", "minx", "maxx",
                 "miny", "maxy")

    def __init__(self, run):
        center, x0, x1, y0, size, text, font = run
        self.center = center
        self.size = size
        self.font = font
        self.runs = [run]
        self.minx = x0
        self.maxx = max(x0, x1)
        self.miny = y0 - 0.2 * size
        self.maxy = y0 + 0.8 * size

    def add(self, run):
        center, x0, x1, y0, size, text, font = run
        self.runs.append(run)
        if x0 < self.minx:
            self.minx = x0
        if x1 > self.maxx:
            self.maxx = x1
        low = y0 - 0.2 * size
        high = y0 + 0.8 * size
        if low < self.miny:
            self.miny = low
        if high > self.maxy:
            self.maxy = high
        if size > self.size:
            self.size = size
            self.font = font

    def assemble(self):
        """Return the line text with word gaps inserted between the runs."""
        runs = self.runs
        runs.sort(key=lambda run: run[1])
        parts = []
        last_x = None
        for center, x0, x1, y0, size, text, font in runs:
            if last_x is not None:
                gap = x0 - last_x
                if gap > _WORD_GAP * size and parts and parts[-1][-1:] != " ":
                    parts.append(" ")
            parts.append(text)
            if last_x is None or x1 > last_x:
                last_x = x1
        return "".join(parts)


class _TextExtractor(object):
    """Runs content streams and collects text lines."""

    def __init__(self, doc, page_no, warnings, box, rotate):
        self.doc = doc
        self.page_no = page_no
        self.warnings = warnings
        self.runs = []
        self.coverage = []
        self.gutter_limit = 0
        self.raw_text_chars = 0
        self.sideways = 0
        self.degenerate = 0
        self.transform, self.width, self.height = _page_transform(box, rotate)

    def warn(self, message):
        self.warnings.append("page %d: %s" % (self.page_no, message))

    # -- line accumulation --------------------------------------------------
    def emit(self, text, x0, y0, x1, y1, size, font):
        """Record one text run; grouping into lines happens in ``finish``."""
        self.raw_text_chars += len(text.replace(" ", ""))
        self.runs.append((y0 + 0.3 * size, x0, x1, y0, size, text, font))

    def lines(self):
        """Cluster the runs of this page into visual lines.

        Runs are first grouped into horizontal bands by their vertical
        centre, then each band is chained left to right and cut wherever the
        horizontal gap is wider than two em (which is what keeps two columns
        in separate boxes).  Because the band is decided per page, a raised
        superscript that is drawn before the words around it still ends up
        inside the right line.
        """
        runs = self.runs
        runs.sort(key=lambda run: (-run[0], run[1]))
        bands = []
        anchor = 0.0
        band_size = 0.0
        for run in runs:
            center = run[0]
            size = run[4]
            # The anchor stays at the first (highest) run of the band: letting
            # it follow a larger run would let a chain of 6 pt steps weld
            # several baselines together.
            if bands and abs(center - anchor) <= 0.6 * max(size, band_size):
                bands[-1].append(run)
                if size > band_size:
                    band_size = size
                continue
            bands.append([run])
            anchor = center
            band_size = size
        out = []
        narrow = [band for band in bands if _band_width(band) < 0.7 * self.width]
        self._measure_coverage(narrow)
        for band in bands:
            self._layout_band(band, out)
        return out

    def _measure_coverage(self, bands):
        """Count, per point of width, how many lines cross that x.

        A column gutter is a strip that almost no line crosses, while a text
        column has a line on nearly every point.  This is what tells a two
        column layout apart from a wide word gap: the gutter of an ACL paper
        is only about four word gaps wide.  Full-width bands (titles, wide
        abstracts) are left out, so a page that mixes a wide header with two
        columns is still recognised.
        """
        width = int(self.width) + 3
        if width < 4:
            width = 4
        cover = [0] * width
        for band in bands:
            marks = set()
            for run in band:
                start = max(0, int(run[1]))
                stop = min(width, int(run[2]) + 1)
                if stop > start:
                    marks.update(range(start, stop))
            for x in marks:
                cover[x] += 1
        self.coverage = cover
        self.gutter_limit = max(2, int(0.2 * len(bands)))

    def _gutter_between(self, last_x, x0, size):
        """True when the space between two runs crosses an empty corridor."""
        start = int(last_x) + 1
        stop = int(x0)
        if stop - start < 5:
            return False
        cover = self.coverage
        limit = self.gutter_limit
        needed = max(4, int(0.35 * size))
        streak = 0
        for x in range(start, stop):
            if 0 <= x < len(cover) and cover[x] <= limit:
                streak += 1
                if streak >= needed:
                    return True
            else:
                streak = 0
        return False

    def _layout_band(self, band, out):
        band.sort(key=lambda run: run[1])
        cluster = _Cluster(band[0])
        last_x = max(band[0][1], band[0][2])
        for run in band[1:]:
            gap = run[1] - last_x
            if (gap >= _line_jump(run[4])
                    or (gap > 0.5 * run[4]
                        and self._gutter_between(last_x, run[1], run[4]))):
                self._append_line(cluster, out)
                cluster = _Cluster(run)
                last_x = max(run[1], run[2])
            else:
                cluster.add(run)
                if run[2] > last_x:
                    last_x = run[2]
        self._append_line(cluster, out)

    def _append_line(self, cluster, out):
        text = _sanitize(cluster.assemble())
        if not text:
            return
        if cluster.maxx - cluster.minx < 1.5 and len(text) <= 2:
            self.degenerate += 1
            return
        out.append({
            "text": text,
            "x0": _r2(cluster.minx),
            "y0": _r2(cluster.miny),
            "x1": _r2(cluster.maxx),
            "y1": _r2(cluster.maxy),
            "size": _r2(cluster.size),
            "font": cluster.font,
        })

    def finish(self):
        lines = self.lines()
        lines.sort(key=lambda line: (-line["y0"], line["x0"]))
        if self.sideways:
            self.warn("%d glyphs of rotated (sideways) text skipped, e.g. a "
                      "margin stamp" % self.sideways)
        if self.degenerate:
            self.warn("%d degenerate text runs dropped" % self.degenerate)
        final = sum(len(line["text"].replace(" ", "")) for line in lines)
        if self.raw_text_chars and abs(final - self.raw_text_chars) > 0.05 * self.raw_text_chars:
            self.warn("line assembly changed the character count from %d to %d"
                      % (self.raw_text_chars, final))
        return lines

    # -- operators ----------------------------------------------------------
    def run(self, data, resources, state, depth=0, seen=None):
        lexer = _Lexer(data, refs=False)
        operands = []
        stack = []
        doc = self.doc
        while True:
            lexer.skip_ws()
            if lexer.pos >= lexer.end:
                break
            first = data[lexer.pos]
            if (first == 0x2F or first in _NUMBER_START
                    or first in (0x28, 0x5B, 0x3C)):
                try:
                    operands.append(lexer.parse_object())
                except Exception:
                    lexer.pos += 1
                    operands = []
                continue
            op = lexer.read_word()
            if not op:
                continue
            count = len(operands)
            try:
                if op == "Tj":
                    if count:
                        self.show(state, operands[-1])
                elif op == "TJ":
                    if count and isinstance(operands[-1], list):
                        for item in operands[-1]:
                            if isinstance(item, bytes):
                                self.show(state, item)
                            elif isinstance(item, (int, float)) and not isinstance(item, bool):
                                state.pen -= (item / 1000.0) * state.fontsize * state.hscale
                elif op == "'":
                    self.newline(state)
                    if count:
                        self.show(state, operands[-1])
                elif op == '"':
                    if count >= 3:
                        word_space = operands[-3]
                        char_space = operands[-2]
                        if isinstance(word_space, (int, float)):
                            state.wordspace = float(word_space)
                        if isinstance(char_space, (int, float)):
                            state.charspace = float(char_space)
                    self.newline(state)
                    if count:
                        self.show(state, operands[-1])
                elif op == "Tf":
                    if count >= 2 and isinstance(operands[-2], str):
                        state.font = doc.font_for(resources, str(operands[-2]),
                                                  self.warn)
                        try:
                            state.fontsize = float(operands[-1])
                        except (TypeError, ValueError):
                            state.fontsize = 0.0
                elif op == "Td":
                    if count >= 2:
                        self.move_text(state, operands[-2], operands[-1])
                elif op == "TD":
                    if count >= 2:
                        try:
                            state.leading = -float(operands[-1])
                        except (TypeError, ValueError):
                            pass
                        self.move_text(state, operands[-2], operands[-1])
                elif op == "Tm":
                    if count >= 6:
                        values = []
                        ok = True
                        for item in operands[-6:]:
                            if isinstance(item, (int, float)) and not isinstance(item, bool):
                                values.append(float(item))
                            else:
                                ok = False
                                break
                        if ok:
                            state.tm = tuple(values)
                            state.tlm = state.tm
                            state.pen = 0.0
                            state.dirty = True
                elif op == "T*":
                    self.newline(state)
                elif op == "TL":
                    if count:
                        try:
                            state.leading = float(operands[-1])
                        except (TypeError, ValueError):
                            pass
                elif op == "Tc":
                    if count:
                        try:
                            state.charspace = float(operands[-1])
                        except (TypeError, ValueError):
                            pass
                elif op == "Tw":
                    if count:
                        try:
                            state.wordspace = float(operands[-1])
                        except (TypeError, ValueError):
                            pass
                elif op == "Tz":
                    if count:
                        try:
                            state.hscale = float(operands[-1]) / 100.0
                        except (TypeError, ValueError):
                            pass
                elif op == "Ts":
                    if count:
                        try:
                            state.rise = float(operands[-1])
                        except (TypeError, ValueError):
                            pass
                elif op == "Tr":
                    # Render mode is deliberately ignored: invisible (3) text
                    # is often the only text layer of a scanned document.
                    pass
                elif op == "cm":
                    if count >= 6:
                        values = []
                        ok = True
                        for item in operands[-6:]:
                            if isinstance(item, (int, float)) and not isinstance(item, bool):
                                values.append(float(item))
                            else:
                                ok = False
                                break
                        if ok:
                            state.ctm = _mat_mul(tuple(values), state.ctm)
                            state.dirty = True
                elif op == "q":
                    stack.append(state.clone())
                elif op == "Q":
                    if stack:
                        state = stack.pop()
                elif op == "BT":
                    state.tm = _IDENT
                    state.tlm = _IDENT
                    state.pen = 0.0
                    state.dirty = True
                elif op == "Do":
                    if count and isinstance(operands[-1], str):
                        state = self.do_xobject(state, resources, str(operands[-1]),
                                                depth, seen)
                elif op == "BI":
                    _skip_inline_image(lexer)
            except Exception:
                pass
            operands = []

    def do_xobject(self, state, resources, name, depth, seen):
        doc = self.doc
        resources = doc.resolve(resources)
        if not isinstance(resources, dict):
            return state
        xobjects = doc.resolve(resources.get("XObject"))
        if not isinstance(xobjects, dict):
            return state
        ref = xobjects.get(name)
        xobject = doc.resolve(ref)
        if not isinstance(xobject, _Stream):
            return state
        if xobject.dict.get("Subtype") != "Form":
            return state
        marker = ref.num if isinstance(ref, _Ref) else id(xobject)
        seen = seen or set()
        if depth >= 6 or marker in seen:
            self.warn("form XObject /%s nested too deeply or recursive; "
                      "its text was not extracted" % name)
            return state
        try:
            data = doc.decode_stream(xobject)
        except _UnsupportedFilter as exc:
            self.warn("form XObject /%s uses unsupported filter /%s"
                      % (name, exc.name))
            return state
        except Exception:
            self.warn("form XObject /%s could not be decoded" % name)
            return state
        matrix = doc.resolve(xobject.dict.get("Matrix"))
        if isinstance(matrix, list) and len(matrix) >= 6:
            values = []
            for item in matrix[:6]:
                item = doc.resolve(item)
                if isinstance(item, (int, float)) and not isinstance(item, bool):
                    values.append(float(item))
                else:
                    values = None
                    break
            if values:
                state.ctm = _mat_mul(tuple(values), state.ctm)
                state.dirty = True
        inner = doc.resolve(xobject.dict.get("Resources"))
        if not isinstance(inner, dict):
            inner = resources
        self.run(data, inner, state, depth + 1, seen | {marker})
        return state

    def move_text(self, state, tx, ty):
        try:
            tx = float(tx)
            ty = float(ty)
        except (TypeError, ValueError):
            return
        state.tlm = _mat_mul((1.0, 0.0, 0.0, 1.0, tx, ty), state.tlm)
        state.tm = state.tlm
        state.pen = 0.0
        state.dirty = True

    def newline(self, state):
        state.tlm = _mat_mul((1.0, 0.0, 0.0, 1.0, 0.0, -state.leading),
                            state.tlm)
        state.tm = state.tlm
        state.pen = 0.0
        state.dirty = True

    def show(self, state, data):
        font = state.font
        if font is None or not isinstance(data, bytes) or not data:
            return
        if state.dirty:
            state.refresh()
        a, b, c, d, e, f = state.matrix
        if abs(a) < abs(b):
            # The text runs more vertically than horizontally once the page
            # rotation is applied: a margin stamp or other sideways junk.
            self.sideways += len(data)
            return
        size = state.fontsize
        hscale = state.hscale
        rise = state.rise
        charspace = state.charspace
        wordspace = state.wordspace
        pen = state.pen
        scale = state.scale
        effective = size * scale
        fontname = font.name
        cache = font.cache
        for code in font.codes(data):
            glyph = cache.get(code)
            if glyph is None:
                glyph = font.glyph(code)
            text, width = glyph
            advance = (width * size + charspace) * hscale
            if code == 32 and font.nbytes == 1:
                advance += wordspace * hscale
            if text:
                x0 = a * pen + c * rise + e
                y0 = b * pen + d * rise + f
                pen_end = pen + width * size * hscale
                x1 = a * pen_end + c * rise + e
                y1 = b * pen_end + d * rise + f
                self.emit(text, x0, y0, x1, y1, effective, fontname)
            pen += advance
        state.pen = pen


def _skip_inline_image(lexer):
    """Advance ``lexer`` past ``BI <dict> ID <binary> EI``."""
    data = lexer.data
    n = lexer.end
    while lexer.pos < n:
        lexer.skip_ws()
        if lexer.pos >= n:
            return
        first = data[lexer.pos]
        if first == 0x2F or first in _NUMBER_START or first in (0x28, 0x5B, 0x3C):
            try:
                lexer.parse_object()
            except Exception:
                lexer.pos += 1
            continue
        word = lexer.read_word()
        if word == "ID":
            break
        if word == "EI":
            return
    if lexer.pos < n and data[lexer.pos] in _WHITESPACE:
        lexer.pos += 1
    start = lexer.pos
    while True:
        index = data.find(b"EI", start, n)
        if index < 0:
            lexer.pos = n
            return
        before_ok = index > 0 and (data[index - 1] in _WHITESPACE
                                   or data[index - 1] in _DELIMS)
        after_ok = (index + 2 >= n or data[index + 2] in _WHITESPACE
                    or data[index + 2] in _DELIMS)
        if before_ok and after_ok:
            lexer.pos = index + 2
            return
        start = index + 2


# ---------------------------------------------------------------------------
# Text normalisation
# ---------------------------------------------------------------------------

_LIGATURES = {
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi",
    "\ufb04": "ffl", "\ufb05": "st", "\ufb06": "st",
}
_SPACES = {
    "\u00a0": " ", "\u2000": " ", "\u2001": " ", "\u2002": " ", "\u2003": " ",
    "\u2004": " ", "\u2005": " ", "\u2006": " ", "\u2007": " ", "\u2008": " ",
    "\u2009": " ", "\u200a": " ", "\u202f": " ", "\u205f": " ", "\u3000": " ",
}
_DROP = {
    "\u00ad": "", "\u200b": "", "\u200c": "", "\u200d": "", "\ufeff": "",
    "\u00a0": " ",
}
_TRANSLATE = {}
for _key, _value in _LIGATURES.items():
    _TRANSLATE[ord(_key)] = _value
for _key, _value in _SPACES.items():
    _TRANSLATE[ord(_key)] = _value
for _key, _value in _DROP.items():
    _TRANSLATE[ord(_key)] = _value
_CONTROL_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufffd]")
_MULTISPACE_RE = re.compile(" {2,}")


def _sanitize(text):
    """Clean one extracted line: ligatures, soft hyphens, spaces, controls."""
    if not text:
        return ""
    text = text.translate(_TRANSLATE)
    text = _CONTROL_RE.sub("", text)
    text = _MULTISPACE_RE.sub(" ", text)
    return text.strip()


# ---------------------------------------------------------------------------
# Page geometry and page extraction
# ---------------------------------------------------------------------------

def _numbers(doc, value):
    value = doc.resolve(value)
    if not isinstance(value, list) or len(value) < 4:
        return None
    out = []
    for item in value[:4]:
        item = doc.resolve(item)
        if isinstance(item, (int, float)) and not isinstance(item, bool):
            out.append(float(item))
        else:
            return None
    return out


def _page_transform(box, rotate):
    """Return ``(matrix, width, height)`` mapping user space to upright space."""
    llx, lly, urx, ury = box
    if urx < llx:
        llx, urx = urx, llx
    if ury < lly:
        lly, ury = ury, lly
    width = urx - llx
    height = ury - lly
    turns = int(rotate) % 360 // 90
    if turns == 1:
        return ((0.0, -1.0, 1.0, 0.0, -lly, width + llx), height, width)
    if turns == 2:
        return ((-1.0, 0.0, 0.0, -1.0, width + llx, height + lly),
                width, height)
    if turns == 3:
        return ((0.0, 1.0, -1.0, 0.0, height + lly, -llx), height, width)
    return (_IDENT, width, height)


def _page_content(doc, page, extractor):
    contents = doc.resolve(page.get("Contents"))
    if isinstance(contents, _Stream):
        streams = [contents]
    elif isinstance(contents, list):
        streams = [doc.resolve(item) for item in contents]
    else:
        streams = []
    chunks = []
    for stream in streams:
        if not isinstance(stream, _Stream):
            continue
        try:
            chunks.append(doc.decode_stream(stream))
        except _UnsupportedFilter as exc:
            extractor.warn("unsupported filter /%s; part of the content "
                           "was skipped" % exc.name)
        except Exception:
            extractor.warn("a content stream could not be decoded")
    return b"\n".join(chunks)


def _extract_page(doc, page, inherited, page_no, warnings):
    box = _numbers(doc, inherited.get("CropBox"))
    if box is None:
        box = _numbers(doc, inherited.get("MediaBox"))
    if box is None:
        box = [0.0, 0.0, 612.0, 792.0]
    try:
        rotate = int(doc.resolve(inherited.get("Rotate")) or 0)
    except (TypeError, ValueError):
        rotate = 0
    extractor = _TextExtractor(doc, page_no, warnings, box, rotate)
    resources = doc.resolve(inherited.get("Resources"))
    if not isinstance(resources, dict):
        resources = {}
    data = _page_content(doc, page, extractor)
    if data:
        state = _GState(extractor.transform)
        try:
            extractor.run(data, resources, state)
        except Exception:
            extractor.warn("content stream could not be interpreted; "
                           "the page may be incomplete")
    lines = extractor.finish()
    if not lines:
        extractor.warn("no text layer")
    return {
        "number": page_no,
        "width": _r2(extractor.width),
        "height": _r2(extractor.height),
        "has_text": bool(lines),
        "lines": lines,
    }


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def _read_source(source):
    if isinstance(source, (bytes, bytearray)):
        return bytes(source)
    if hasattr(source, "read"):
        data = source.read()
        if isinstance(data, str):
            data = data.encode("latin-1", "ignore")
        return data
    try:
        with open(source, "rb") as handle:
            return handle.read()
    except (IOError, OSError) as exc:
        raise PdfTextError("cannot read file: %s" % exc)


def extract(source, max_pages=None):
    """Extract the text of a PDF document.

    ``source`` is a filesystem path; for convenience a ``bytes`` object or a
    binary file object is accepted as well.  ``max_pages`` limits how many
    pages are interpreted (``page_count`` still reports the real total).

    Returns a JSON-serialisable dict::

        {"page_count": int, "encrypted": bool, "pdf_version": str,
         "producer": str or None, "warnings": [str, ...],
         "pages": [{"number": int, "width": float, "height": float,
                    "has_text": bool,
                    "lines": [{"text": str, "x0": float, "y0": float,
                               "x1": float, "y1": float, "size": float,
                               "font": str}, ...]}]}

    Raises ``PdfTextError`` with ``"not a PDF"``, ``"encrypted"`` or
    ``"no pages"`` for input that cannot be interpreted at all.
    """
    data = _read_source(source)
    header = data.find(b"%PDF-", 0, 1024)
    if header < 0:
        raise PdfTextError("not a PDF")
    match = re.match(rb"%PDF-(\d+\.\d+)", data[header:header + 16])
    version = match.group(1).decode("ascii") if match else "unknown"

    try:
        doc = _Document(data)
    except Exception:
        raise PdfTextError("not a PDF")
    warnings = doc.warnings

    trailer = doc.trailer
    encrypted = isinstance(trailer.get("Encrypt"), (_Ref, dict))
    if not encrypted and not trailer:
        encrypted = re.search(rb"/Encrypt[ \t\r\n\f\x00]+\d+"
                              rb"[ \t\r\n\f\x00]+\d+[ \t\r\n\f\x00]+R",
                              data) is not None
    if encrypted:
        raise PdfTextError("encrypted")

    pages = []
    try:
        pages = doc.page_list()
    except Exception:
        pages = []
    if not pages:
        raise PdfTextError("no pages")

    producer = None
    info = doc.resolve(trailer.get("Info"))
    if isinstance(info, dict):
        raw_producer = doc.resolve(info.get("Producer"))
        if isinstance(raw_producer, bytes):
            producer = _sanitize(_decode_text_string(raw_producer)) or None

    limit = len(pages)
    if max_pages is not None:
        try:
            limit = max(0, min(limit, int(max_pages)))
        except (TypeError, ValueError):
            limit = len(pages)

    out_pages = []
    for index in range(limit):
        page, inherited = pages[index]
        page_no = index + 1
        try:
            out_pages.append(_extract_page(doc, page, inherited, page_no,
                                           warnings))
        except Exception:
            warnings.append("page %d: extraction failed" % page_no)
            out_pages.append({
                "number": page_no, "width": 0.0, "height": 0.0,
                "has_text": False, "lines": [],
            })

    return {
        "page_count": len(pages),
        "encrypted": False,
        "pdf_version": version,
        "producer": producer,
        "warnings": warnings,
        "pages": out_pages,
    }

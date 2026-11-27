"""PDF object model and a tolerant object parser (stdlib only)."""

from __future__ import annotations

__all__ = [
    "Name",
    "Ref",
    "PdfDict",
    "PdfString",
    "Stream",
    "Keyword",
    "NULL",
    "tokenize",
    "ObjectParser",
    "parse_object_at",
]

WHITESPACE = b"\x00\t\n\x0c\r "
DELIMS = b"()<>[]{}/%"


class Name(str):
    """A PDF name object (``/Type`` -> ``Name('Type')``).  Stored without '/'."""

    __slots__ = ()

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"/{str(self)}"


class Keyword(str):
    """A bare keyword such as ``obj``, ``stream`` or a content operator."""

    __slots__ = ()


class PdfString(bytes):
    """A PDF string object, kept as raw bytes until a text encoding is chosen."""

    __slots__ = ()


class Ref(tuple):
    """An indirect reference ``num gen R``."""

    __slots__ = ()

    def __new__(cls, num, gen=0):
        return tuple.__new__(cls, (int(num), int(gen)))

    @property
    def num(self):
        return self[0]

    @property
    def gen(self):
        return self[1]

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"{self[0]} {self[1]} R"


class PdfDict(dict):
    """A PDF dictionary.  Keys are plain ``str`` without the leading slash."""

    __slots__ = ()

    def get(self, key, default=None):
        return dict.get(self, key, default)

    def name_of(self, key, default=None):
        v = dict.get(self, key, None)
        if isinstance(v, str):
            return str(v)
        return default

    def array_of(self, key, default=()):
        v = dict.get(self, key, None)
        if isinstance(v, list):
            return v
        return list(default)

    def int_of(self, key, default=0):
        v = dict.get(self, key, None)
        if isinstance(v, bool):
            return int(v)
        if isinstance(v, (int, float)):
            return int(v)
        return default

    def num_of(self, key, default=0.0):
        v = dict.get(self, key, None)
        if isinstance(v, bool):
            return float(v)
        if isinstance(v, (int, float)):
            return float(v)
        return default


class Stream:
    """A stream object: the dictionary plus the still-encoded bytes."""

    __slots__ = ("dict", "raw", "_doc", "_decoded")

    def __init__(self, dct, raw, doc=None):
        self.dict = dct if isinstance(dct, PdfDict) else PdfDict(dct or {})
        self.raw = raw
        self._doc = doc
        self._decoded = None

    # -- convenience passthroughs -------------------------------------------
    def get(self, key, default=None):
        return self.dict.get(key, default)

    @property
    def subtype(self):
        return self.dict.name_of("Subtype")

    def decoded(self):
        """Decoded stream payload, memoised.  Never raises."""
        if self._decoded is not None:
            return self._decoded
        from .filters import UnsupportedFilter, decode_stream

        raw = self.raw
        if self._doc is not None:
            raw = self._doc.decrypt_stream(self, raw)
        filters = self.dict.get("Filter")
        parms = self.dict.get("DecodeParms")
        if filters is None:
            filters = self.dict.get("F")
            parms = self.dict.get("DP", parms)
        try:
            self._decoded = decode_stream(raw, filters, parms)
        except UnsupportedFilter:
            self._decoded = b""
        except Exception:
            self._decoded = b""
        return self._decoded

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"<Stream {self.dict.get('Subtype')} {len(self.raw)}b>"


class _NoneMarker:
    __slots__ = ()

    def __repr__(self):
        return "null"

    def __bool__(self):
        return False


NULL = _NoneMarker()


# ---------------------------------------------------------------------------
# tokenizer
# ---------------------------------------------------------------------------

class Token:
    __slots__ = ("kind", "value", "pos")

    def __init__(self, kind, value, pos):
        self.kind = kind
        self.value = value
        self.pos = pos

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"<{self.kind} {self.value!r}>"


_ESCAPES = {
    ord("n"): b"\n", ord("r"): b"\r", ord("t"): b"\t", ord("b"): b"\b",
    ord("f"): b"\f", ord("("): b"(", ord(")"): b")", ord("\\"): b"\\",
}


def _read_literal_string(data, i):
    """``i`` points just past the opening '('."""
    out = bytearray()
    depth = 1
    n = len(data)
    while i < n:
        c = data[i]
        if c == 0x5C:  # backslash
            i += 1
            if i >= n:
                break
            e = data[i]
            if e in _ESCAPES:
                out.extend(_ESCAPES[e])
                i += 1
            elif 0x30 <= e <= 0x37:
                oct_digits = bytearray()
                k = 0
                while k < 3 and i < n and 0x30 <= data[i] <= 0x37:
                    oct_digits.append(data[i])
                    i += 1
                    k += 1
                out.append(int(oct_digits, 8) & 0xFF)
            elif e == 0x0D:
                i += 1
                if i < n and data[i] == 0x0A:
                    i += 1
            elif e == 0x0A:
                i += 1
            else:
                out.append(e)
                i += 1
        elif c == 0x28:
            depth += 1
            out.append(c)
            i += 1
        elif c == 0x29:
            depth -= 1
            if depth == 0:
                return PdfString(bytes(out)), i + 1
            out.append(c)
            i += 1
        else:
            out.append(c)
            i += 1
    return PdfString(bytes(out)), i


def _read_hex_string(data, i):
    """``i`` points just past the opening '<'."""
    end = data.find(b">", i)
    if end < 0:
        end = len(data)
    body = b"".join(data[i:end].split())
    if len(body) % 2:
        body += b"0"
    try:
        return PdfString(bytes.fromhex(body.decode("latin-1"))), end + 1
    except ValueError:
        cleaned = bytearray()
        for ch in body:
            if chr(ch) in "0123456789abcdefABCDEF":
                cleaned.append(ch)
        if len(cleaned) % 2:
            cleaned.append(0x30)
        return PdfString(bytes.fromhex(cleaned.decode("latin-1"))), end + 1


def _read_name(data, i):
    """``i`` points just past the '/'."""
    n = len(data)
    start = i
    while i < n:
        c = data[i]
        if c in WHITESPACE or c in DELIMS:
            break
        i += 1
    raw = data[start:i]
    if b"#" in raw:
        out = bytearray()
        k = 0
        while k < len(raw):
            if raw[k] == 0x23 and k + 2 < len(raw) + 1:
                try:
                    out.append(int(raw[k + 1:k + 3], 16))
                    k += 3
                    continue
                except ValueError:
                    pass
            out.append(raw[k])
            k += 1
        raw = bytes(out)
    return Name(raw.decode("latin-1")), i


def tokenize(data, pos=0, end=None):
    """Yield :class:`Token` objects; tolerant of junk between objects."""
    n = len(data) if end is None else min(end, len(data))
    i = pos
    while i < n:
        c = data[i]
        if c in WHITESPACE:
            i += 1
            continue
        if c == 0x25:  # '%' comment
            while i < n and data[i] not in b"\r\n":
                i += 1
            continue
        if c == 0x28:  # '('
            tok, i = _read_literal_string(data, i + 1)
            yield Token("string", tok, i)
            continue
        if c == 0x3C:  # '<'
            if i + 1 < n and data[i + 1] == 0x3C:
                yield Token("op", Keyword("<<"), i + 2)
                i += 2
                continue
            tok, i = _read_hex_string(data, i + 1)
            yield Token("string", tok, i)
            continue
        if c == 0x3E:  # '>'
            if i + 1 < n and data[i + 1] == 0x3E:
                yield Token("op", Keyword(">>"), i + 2)
                i += 2
                continue
            i += 1
            continue
        if c == 0x5B:  # '['
            yield Token("op", Keyword("["), i + 1)
            i += 1
            continue
        if c == 0x5D:  # ']'
            yield Token("op", Keyword("]"), i + 1)
            i += 1
            continue
        if c == 0x7B or c == 0x7D:
            yield Token("op", Keyword(chr(c)), i + 1)
            i += 1
            continue
        if c == 0x2F:  # '/'
            nm, i = _read_name(data, i + 1)
            yield Token("name", nm, i)
            continue
        # number / keyword run
        start = i
        while i < n:
            ch = data[i]
            if ch in WHITESPACE or ch in DELIMS:
                break
            i += 1
        if i == start:  # stray delimiter we do not handle
            i += 1
            continue
        word = data[start:i]
        yield Token("word", word, i)
    return


_NUMCHARS = set(b"0123456789+-.")


def _as_number(word: bytes):
    if not word:
        return None
    if word[0] not in b"0123456789+-.":
        return None
    w = word
    # tolerate forms like '--5' or '0.0.0' seen in damaged files
    sign = 1
    while w and w[0:1] == b"-":
        sign = -sign
        w = w[1:]
    if not w:
        return None
    try:
        if b"." in w:
            parts = w.split(b".")
            if len(parts) > 2:
                w = parts[0] + b"." + b"".join(parts[1:])
            return sign * float(w)
        return sign * int(w)
    except ValueError:
        return None


class ObjectParser:
    """Recursive-descent parser over a *lazy* token stream.

    The stream must stay lazy.  Materialising it with ``list(...)`` costs a
    token list the size of the whole remaining file for every object, which
    turns a linear parse into a quadratic one on real documents.
    """

    __slots__ = ("_it", "_buf", "i", "last_pos")

    def __init__(self, tokens):
        self._it = iter(tokens)
        self._buf = []
        self.i = 0
        self.last_pos = 0

    def _fill(self, k):
        buf = self._buf
        while len(buf) <= k:
            try:
                buf.append(next(self._it))
            except StopIteration:
                return False
        return True

    def peek(self, k=0):
        self._fill(k)
        buf = self._buf
        return buf[k] if k < len(buf) else None

    def next(self):
        self._fill(0)
        if not self._buf:
            return None
        tok = self._buf.pop(0)
        self.i += 1
        self.last_pos = tok.pos
        return tok

    def parse(self):
        t = self.next()
        if t is None:
            return NULL
        return self._value(t)

    def _value(self, t):
        kind = t.kind
        if kind == "string":
            return t.value
        if kind == "name":
            return t.value
        if kind == "word":
            w = t.value
            if w == b"true":
                return True
            if w == b"false":
                return False
            if w == b"null":
                return NULL
            num = _as_number(w)
            if num is not None:
                # possible indirect reference: "num gen R"
                t1, t2 = self.peek(0), self.peek(1)
                if (
                    isinstance(num, int)
                    and t1 is not None and t1.kind == "word"
                    and t2 is not None and t2.kind == "word"
                    and t2.value == b"R"
                ):
                    gen = _as_number(t1.value)
                    if isinstance(gen, int):
                        self.next()
                        self.next()
                        return Ref(num, gen)
                return num
            return Keyword(w.decode("latin-1"))
        if kind == "op":
            v = t.value
            if v == "[":
                return self._array()
            if v == "<<":
                return self._dict()
            return NULL
        return NULL

    def _array(self):
        out = []
        guard = 0
        while True:
            t = self.peek()
            if t is None:
                return out
            if t.kind == "op" and t.value == "]":
                self.next()
                return out
            self.next()
            if t.kind == "op" and t.value == "[":
                out.append(self._array())
                continue
            if t.kind == "op" and t.value == "<<":
                out.append(self._dict())
                continue
            out.append(self._value(t))
            guard += 1
            if guard > 200000:  # pragma: no cover - paranoia
                return out

    def _dict(self):
        out = PdfDict()
        while True:
            t = self.peek()
            if t is None:
                return out
            if t.kind == "op" and t.value == ">>":
                self.next()
                return out
            if t.kind != "name":
                self.next()
                if t.kind == "op" and t.value in ("[", "<<"):
                    self._value(t)
                continue
            self.next()
            key = str(t.value)
            out[key] = self.parse()


def parse_object_at(data, pos, end=None):
    """Parse a single object starting at byte ``pos``.

    Returns ``(object, end_offset)``.  The parser stops as soon as the object
    is complete, so this stays cheap regardless of how large the file is.
    """
    parser = ObjectParser(tokenize(data, pos, end))
    obj = parser.parse()
    return obj, parser.last_pos

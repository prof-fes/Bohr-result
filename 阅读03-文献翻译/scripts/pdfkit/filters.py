"""Stream filters for the dependency-free PDF engine.

Only the standard library is used.  Every decoder takes ``(data, parms)`` and
returns ``bytes``; unknown filters raise :class:`UnsupportedFilter` so the
caller can degrade honestly instead of shipping garbage.
"""

from __future__ import annotations

import zlib

__all__ = [
    "UnsupportedFilter",
    "decode_stream",
    "flate_decode",
    "lzw_decode",
    "ascii85_decode",
    "asciihex_decode",
    "runlength_decode",
    "apply_predictor",
]


class UnsupportedFilter(Exception):
    """Raised when a stream uses a filter this engine cannot decode."""


def apply_predictor(data: bytes, parms) -> bytes:
    """Undo a PNG/TIFF predictor (``/Predictor`` in ``/DecodeParms``)."""
    if not parms:
        return data
    try:
        predictor = int(parms.get("Predictor", 1) or 1)
        colors = int(parms.get("Colors", 1) or 1)
        bpc = int(parms.get("BitsPerComponent", 8) or 8)
        columns = int(parms.get("Columns", 1) or 1)
    except (TypeError, ValueError):
        return data
    if predictor <= 1:
        return data
    bpp = max(1, (colors * bpc + 7) // 8)
    rowlen = (columns * colors * bpc + 7) // 8
    if predictor == 2:  # TIFF predictor, only the 8-bit case is worth decoding
        if bpc != 8:
            return data
        out = bytearray(data)
        for r in range(0, len(out) - len(out) % rowlen, rowlen):
            for i in range(bpp, rowlen):
                out[r + i] = (out[r + i] + out[r + i - bpp]) & 0xFF
        return bytes(out)
    # PNG predictors: each row is prefixed with a filter-type byte.
    out = bytearray()
    prev = bytearray(rowlen)
    pos = 0
    n = len(data)
    while pos < n:
        ftype = data[pos]
        pos += 1
        row = bytearray(data[pos:pos + rowlen])
        if len(row) < rowlen:
            row.extend(b"\x00" * (rowlen - len(row)))
        pos += rowlen
        if ftype == 1:  # Sub
            for i in range(bpp, rowlen):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif ftype == 2:  # Up
            for i in range(rowlen):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif ftype == 3:  # Average
            for i in range(rowlen):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:  # Paeth
            for i in range(rowlen):
                a = row[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                row[i] = (row[i] + pr) & 0xFF
        out.extend(row)
        prev = row
    return bytes(out)


def flate_decode(data: bytes, parms=None) -> bytes:
    try:
        raw = zlib.decompress(data)
    except zlib.error:
        # Truncated / damaged streams are common in the wild: salvage what we can.
        d = zlib.decompressobj()
        try:
            raw = d.decompress(data)
        except zlib.error:
            d = zlib.decompressobj(-15)
            raw = b""
            try:
                raw = d.decompress(data[:])
            except zlib.error:
                raise UnsupportedFilter("corrupt FlateDecode stream")
    return apply_predictor(raw, parms)


def lzw_decode(data: bytes, parms=None, early: int = 1) -> bytes:
    out = bytearray()
    table = [bytes([i]) for i in range(256)] + [b"", b""]
    bits = 9
    buf = 0
    nbits = 0
    prev = None
    for byte in data:
        buf = (buf << 8) | byte
        nbits += 8
        while nbits >= bits:
            code = (buf >> (nbits - bits)) & ((1 << bits) - 1)
            nbits -= bits
            if code == 256:
                table = [bytes([i]) for i in range(256)] + [b"", b""]
                bits = 9
                prev = None
                continue
            if code == 257:
                return apply_predictor(bytes(out), parms)
            if prev is None:
                entry = table[code]
            elif code < len(table):
                entry = table[code]
                table.append(prev + entry[:1])
            else:
                entry = prev + prev[:1]
                table.append(entry)
            out.extend(entry)
            prev = entry
            if len(table) + early >= (1 << bits) and bits < 12:
                bits += 1
    return apply_predictor(bytes(out), parms)


def ascii85_decode(data: bytes, parms=None) -> bytes:
    import base64

    s = bytes(data).strip()
    if s.startswith(b"<~"):
        s = s[2:]
    if s.endswith(b"~>"):
        s = s[:-2]
    s = b"".join(s.split())
    try:
        return base64.a85decode(s)
    except Exception:
        return base64.a85decode(s, adobe=True) if s else b""


def asciihex_decode(data: bytes, parms=None) -> bytes:
    s = bytes(data)
    end = s.find(b">")
    if end >= 0:
        s = s[:end]
    s = b"".join(s.split())
    if len(s) % 2:
        s += b"0"
    try:
        return bytes.fromhex(s.decode("ascii"))
    except ValueError:
        out = bytearray()
        for i in range(0, len(s) - 1, 2):
            try:
                out.append(int(s[i:i + 2], 16))
            except ValueError:
                continue
        return bytes(out)


def runlength_decode(data: bytes, parms=None) -> bytes:
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        L = data[i]
        i += 1
        if L == 128:
            break
        if L < 128:
            out.extend(data[i:i + L + 1])
            i += L + 1
        else:
            if i < n:
                out.extend(bytes([data[i]]) * (257 - L))
            i += 1
    return bytes(out)


_DECODERS = {
    "FlateDecode": flate_decode,
    "Fl": flate_decode,
    "LZWDecode": lzw_decode,
    "LZW": lzw_decode,
    "ASCII85Decode": ascii85_decode,
    "A85": ascii85_decode,
    "ASCIIHexDecode": asciihex_decode,
    "AHx": asciihex_decode,
    "RunLengthDecode": runlength_decode,
    "RL": runlength_decode,
}

# Image codecs are returned untouched: the text layer never needs their pixels.
_PASSTHROUGH = {"DCTDecode", "DCT", "JPXDecode", "CCITTFaxDecode", "CCF", "JBIG2Decode", "Crypt"}


def decode_stream(data: bytes, filters, parms_list) -> bytes:
    """Apply ``filters`` (name or list) with matching ``DecodeParms``."""
    if filters is None:
        return data
    if not isinstance(filters, (list, tuple)):
        filters = [filters]
        parms_list = [parms_list] if not isinstance(parms_list, (list, tuple)) else parms_list
    if not isinstance(parms_list, (list, tuple)):
        parms_list = [parms_list] * len(filters)
    out = data
    for i, f in enumerate(filters):
        name = getattr(f, "name", None) or str(f)
        if name in _PASSTHROUGH:
            return out
        fn = _DECODERS.get(name)
        if fn is None:
            raise UnsupportedFilter(f"filter {name!r} is not supported")
        parms = parms_list[i] if i < len(parms_list) else None
        if parms is not None and hasattr(parms, "get"):
            parms = parms
        else:
            parms = None
        if name in ("LZWDecode", "LZW"):
            early = 1
            if parms is not None:
                try:
                    early = int(parms.get("EarlyChange", 1) or 1)
                except (TypeError, ValueError):
                    early = 1
            out = lzw_decode(out, parms, early=early)
        else:
            out = fn(out, parms)
    return out

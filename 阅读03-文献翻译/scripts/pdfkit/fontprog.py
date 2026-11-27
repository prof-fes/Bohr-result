"""Read built-in encodings out of embedded font programs.

When a simple font declares no ``/ToUnicode``, no ``/Encoding`` and no
``/Differences``, the character code -> glyph mapping lives *only* inside the
embedded program.  Without reading it, every symbol in a TeX math font decodes
as the wrong byte (``WinAnsi``), which is exactly how formulas get destroyed.

Supported here, in order of how often real papers need them:

* Type 1 (``/FontFile``) -- the cleartext ``/Encoding`` array before ``eexec``;
* CFF / Type1C (``/FontFile3``) -- TopDICT charset + encoding;
* TrueType (``/FontFile2``) -- ``post`` glyph names plus a ``cmap`` subtable.

Each returns ``{code: glyph_name}`` or ``None`` when the mapping is the
font-agnostic default, so the caller keeps a sane fallback.
"""

from __future__ import annotations

import re

__all__ = ["type1_encoding", "cff_encoding", "truetype_encoding", "probe"]

_DUP_RE = re.compile(rb"dup\s+(\d{1,3})\s*/([^\s/\[\]{}()<>]+)\s+put")
_STD_ENC_RE = re.compile(rb"/Encoding\s+StandardEncoding\s+def")


def type1_encoding(data: bytes):
    """Parse a Type 1 font program's cleartext ``/Encoding``."""
    if not data:
        return None, "empty"
    head = data.split(b"eexec", 1)[0]
    idx = head.rfind(b"/Encoding")
    if idx < 0:
        return None, "type1: no /Encoding in the cleartext part"
    tail = head[idx:idx + 8192]
    if _STD_ENC_RE.search(tail[:120]):
        return None, "type1: StandardEncoding"
    out = {}
    for m in _DUP_RE.finditer(tail):
        try:
            code = int(m.group(1))
        except ValueError:
            continue
        if 0 <= code < 256:
            out[code] = m.group(2).decode("latin-1")
    if not out:
        return None, "type1: /Encoding present but unreadable"
    return out, f"type1 built-in encoding ({len(out)} codes)"


# ---------------------------------------------------------------------------
# CFF
# ---------------------------------------------------------------------------

_CFF_STD_STRINGS_HEAD = [
    ".notdef", "space", "exclam", "quotedbl", "numbersign", "dollar", "percent",
    "ampersand", "quoteright", "parenleft", "parenright", "asterisk", "plus",
    "comma", "hyphen", "period", "slash", "zero", "one", "two", "three", "four",
    "five", "six", "seven", "eight", "nine", "colon", "semicolon", "less",
    "equal", "greater", "question", "at", "A", "B", "C", "D", "E", "F", "G",
    "H", "I", "J", "K", "L", "M", "N", "O", "P", "Q", "R", "S", "T", "U", "V",
    "W", "X", "Y", "Z", "bracketleft", "backslash", "bracketright",
    "asciicircum", "underscore", "quoteleft", "a", "b", "c", "d", "e", "f", "g",
    "h", "i", "j", "k", "l", "m", "n", "o", "p", "q", "r", "s", "t", "u", "v",
    "w", "x", "y", "z", "braceleft", "bar", "braceright", "asciitilde",
    "exclamdown", "cent", "sterling", "fraction", "yen", "florin", "section",
    "currency", "quotesingle", "quotedblleft", "guillemotleft", "guilsinglleft",
    "guilsinglright", "fi", "fl", "endash", "dagger", "daggerdbl",
    "periodcentered", "paragraph", "bullet", "quotesinglbase", "quotedblbase",
    "quotedblright", "guillemotright", "ellipsis", "perthousand",
    "questiondown", "grave", "acute", "circumflex", "tilde", "macron", "breve",
    "dotaccent", "dieresis", "ring", "cedilla", "hungarumlaut", "ogonek",
    "caron", "emdash", "AE", "ordfeminine", "Lslash", "Oslash", "OE",
    "ordmasculine", "ae", "dotlessi", "lslash", "oslash", "oe", "germandbls",
    "onesuperior", "logicalnot", "mu", "trademark", "Eth", "onehalf",
    "plusminus", "Thorn", "onequarter", "divide", "brokenbar", "degree",
    "thorn", "threequarters", "twosuperior", "registered", "minus", "eth",
    "multiply", "threesuperior", "copyright", "Aacute", "Acircumflex",
    "Adieresis", "Agrave", "Aring", "Atilde", "Ccedilla", "Eacute",
    "Ecircumflex", "Edieresis", "Egrave", "Iacute", "Icircumflex", "Idieresis",
    "Igrave", "Ntilde", "Oacute", "Ocircumflex", "Odieresis", "Ograve",
    "Otilde", "Scaron", "Uacute", "Ucircumflex", "Udieresis", "Ugrave",
    "Yacute", "Ydieresis", "Zcaron", "aacute", "acircumflex", "adieresis",
    "agrave", "aring", "atilde", "ccedilla", "eacute", "ecircumflex",
    "edieresis", "egrave", "iacute", "icircumflex", "idieresis", "igrave",
    "ntilde", "oacute", "ocircumflex", "odieresis", "ograve", "otilde",
    "scaron", "uacute", "ucircumflex", "udieresis", "ugrave", "yacute",
    "ydieresis", "zcaron",
]
# SIDs at and beyond 391 are "expert" names that matter for TeX text fonts.
_CFF_EXPERT_TAIL = [
    "space", "exclam", "quotedbl", "numbersign", "dollar", "percent",
    "ampersand", "quoteright", "parenleft", "parenright", "asterisk", "plus",
    "comma", "hyphen", "period", "slash", "zero", "one", "two", "three",
    "four", "five", "six", "seven", "eight", "nine", "colon", "semicolon",
    "less", "equal", "greater", "question", "at", "A", "B", "C", "D", "E",
    "F", "G", "H", "I", "J", "K", "L", "M", "N", "O", "P", "Q", "R", "S",
    "T", "U", "V", "W", "X", "Y", "Z", "bracketleft", "backslash",
    "bracketright", "asciicircum", "underscore", "quoteleft", "a", "b", "c",
    "d", "e", "f", "g", "h", "i", "j", "k", "l", "m", "n", "o", "p", "q",
    "r", "s", "t", "u", "v", "w", "x", "y", "z", "braceleft", "bar",
    "braceright", "asciitilde", "exclamdown", "cent", "sterling", "fraction",
    "yen", "florin", "section", "currency", "quotesingle", "quotedblleft",
    "guillemotleft", "guilsinglleft", "guilsinglright", "fi", "fl", "endash",
    "dagger", "daggerdbl", "periodcentered", "paragraph", "bullet",
    "quotesinglbase", "quotedblbase", "quotedblright", "guillemotright",
    "ellipsis", "perthousand", "questiondown", "grave", "acute", "circumflex",
    "tilde", "macron", "breve", "dotaccent", "dieresis", "ring", "cedilla",
    "hungarumlaut", "ogonek", "caron", "emdash", "AE", "ordfeminine",
    "Lslash", "Oslash", "OE", "ordmasculine", "ae", "dotlessi", "lslash",
    "oslash", "oe", "germandbls", "onesuperior", "logicalnot", "mu",
    "trademark", "Eth", "onehalf", "plusminus", "Thorn", "onequarter",
    "divide", "brokenbar", "degree", "thorn", "threequarters", "twosuperior",
    "registered", "minus", "eth", "multiply", "threesuperior", "copyright",
    "Aacute", "Acircumflex", "Adieresis", "Agrave", "Aring", "Atilde",
    "Ccedilla", "Eacute", "Ecircumflex", "Edieresis", "Egrave", "Iacute",
    "Icircumflex", "Idieresis", "Igrave", "Ntilde", "Oacute", "Ocircumflex",
    "Odieresis", "Ograve", "Otilde", "Scaron", "Uacute", "Ucircumflex",
    "Udieresis", "Ugrave", "Yacute", "Ydieresis", "Zcaron", "aacute",
    "acircumflex", "adieresis", "agrave", "aring", "atilde", "ccedilla",
    "eacute", "ecircumflex", "edieresis", "egrave", "iacute", "icircumflex",
    "idieresis", "igrave", "ntilde", "oacute", "ocircumflex", "odieresis",
    "ograve", "otilde", "scaron", "uacute", "ucircumflex", "udieresis",
    "ugrave", "yacute", "ydieresis", "zcaron", "exclamsmall",
    "Hungarumlautsmall", "dollaroldstyle", "dollarsuperior", "ampersandsmall",
    "Acutesmall", "parenleftsuperior", "parenrightsuperior",
    "twodotenleader", "onedotenleader", "zerooldstyle", "oneoldstyle",
    "twooldstyle", "threeoldstyle", "fouroldstyle", "fiveoldstyle",
    "sixoldstyle", "sevenoldstyle", "eightoldstyle", "nineoldstyle",
    "commasuperior", "threequartersemdash", "periodsuperior",
    "questionsmall", "asuperior", "bsuperior", "centsuperior",
    "dsuperior", "esuperior", "isuperior", "lsuperior", "msuperior",
    "nsuperior", "osuperior", "rsuperior", "ssuperior", "tsuperior",
    "ff", "ffi", "ffl",
]


def _cff_index(data, pos):
    """Return (list_of_bytes, next_pos) for a CFF INDEX at ``pos``."""
    count = int.from_bytes(data[pos:pos + 2], "big")
    if count == 0:
        return [], pos + 2
    off_size = data[pos + 2]
    if off_size == 0 or off_size > 4:
        raise ValueError("bad CFF offset size")
    base = pos + 3
    offsets = []
    for i in range(count + 1):
        chunk = data[base + i * off_size: base + (i + 1) * off_size]
        offsets.append(int.from_bytes(chunk, "big"))
    data_start = base + (count + 1) * off_size - 1
    items = []
    for i in range(count):
        items.append(data[data_start + offsets[i]: data_start + offsets[i + 1]])
    return items, data_start + offsets[-1]


def _parse_cff_dict(data):
    out = {}
    i = 0
    n = len(data)
    operands = []
    while i < n:
        b = data[i]
        if b <= 21:
            op = b
            i += 1
            if b == 12 and i < n:
                op = 1200 + data[i]
                i += 1
            out[op] = operands
            operands = []
            continue
        if b == 28:
            operands.append(int.from_bytes(data[i + 1:i + 3], "big", signed=True))
            i += 3
        elif b == 29:
            operands.append(int.from_bytes(data[i + 1:i + 5], "big", signed=True))
            i += 5
        elif b == 30:
            # real number, packed BCD; value unused here but consumed correctly
            i += 1
            while i < n:
                hi = data[i] >> 4
                lo = data[i] & 0xF
                i += 1
                if hi == 0xF or lo == 0xF:
                    break
            operands.append(0)
        elif 32 <= b <= 246:
            operands.append(b - 139)
            i += 1
        elif 247 <= b <= 250:
            operands.append((b - 247) * 256 + data[i + 1] + 108)
            i += 2
        elif 251 <= b <= 254:
            operands.append(-(b - 251) * 256 - data[i + 1] - 108)
            i += 2
        else:
            i += 1
    return out


def cff_encoding(data: bytes):
    """Read the charstring encoding of a CFF/Type1C program."""
    if not data or len(data) < 8:
        return None, "cff: too short"
    try:
        hdr_size = data[2]
        _, pos = _cff_index(data, hdr_size)          # Name INDEX
        top_items, pos = _cff_index(data, pos)       # Top DICT INDEX
        strings, pos = _cff_index(data, pos)         # String INDEX
        top = _parse_cff_dict(top_items[0]) if top_items else {}
    except Exception as exc:
        return None, f"cff: parse failed ({exc})"
    charset_off = (top.get(15) or [0])[0]
    enc_off = (top.get(16) or [0])[0]
    if enc_off in (0, 1):
        return None, "cff: standard or expert encoding"
    try:
        sids = _cff_charset(data, charset_off)
    except Exception:
        sids = []
    names = {}
    for gid, sid in enumerate(sids):
        names[gid] = _cff_string(sid, strings)
    try:
        mapping = _cff_enc_table(data, enc_off, names)
    except Exception as exc:
        return None, f"cff: encoding table unreadable ({exc})"
    if not mapping:
        return None, "cff: empty encoding"
    return mapping, f"cff built-in encoding ({len(mapping)} codes)"


def _cff_string(sid, strings):
    if sid < len(_CFF_STD_STRINGS_HEAD):
        return _CFF_STD_STRINGS_HEAD[sid]
    idx = sid - 391
    if 0 <= idx < len(_CFF_EXPERT_TAIL):
        return _CFF_EXPERT_TAIL[idx]
    idx2 = sid - len(_CFF_STD_STRINGS_HEAD) - len(_CFF_EXPERT_TAIL)
    if 0 <= idx2 < len(strings):
        return strings[idx2].decode("latin-1", "replace")
    return f"sid{sid}"


def _cff_charset(data, offset):
    """Return a list of SIDs indexed by glyph id."""
    if offset in (0, 1, 2):
        return []
    fmt = data[offset]
    pos = offset + 1
    sids = [0]  # .notdef
    if fmt == 0:
        while pos + 1 < len(data) and len(sids) < 65536:
            sids.append(int.from_bytes(data[pos:pos + 2], "big"))
            pos += 2
    elif fmt in (1, 2):
        size = 3 if fmt == 1 else 4
        while pos + size - 1 < len(data) and len(sids) < 65536:
            first = int.from_bytes(data[pos:pos + 2], "big")
            left = data[pos + 2] if fmt == 1 else int.from_bytes(data[pos + 2:pos + 4], "big")
            pos += size
            for k in range(left + 1):
                sids.append(first + k)
    return sids


def _cff_enc_table(data, offset, gid_names):
    fmt = data[offset]
    pos = offset + 1
    mapping = {}
    if fmt & 0x7F == 0:
        ncodes = data[pos]
        pos += 1
        for i in range(ncodes):
            code = data[pos]
            pos += 1
            name = gid_names.get(i + 1)
            if name:
                mapping[code] = name
    elif fmt & 0x7F == 1:
        nranges = data[pos]
        pos += 1
        gid = 1
        for _ in range(nranges):
            first = data[pos]
            left = data[pos + 1]
            pos += 2
            for k in range(left + 1):
                name = gid_names.get(gid)
                if name:
                    mapping[(first + k) & 0xFF] = name
                gid += 1
    return mapping


# ---------------------------------------------------------------------------
# TrueType
# ---------------------------------------------------------------------------

def _tt_tables(data):
    if len(data) < 12:
        return {}
    num = int.from_bytes(data[4:6], "big")
    out = {}
    for i in range(num):
        rec = data[12 + 16 * i: 28 + 16 * i]
        if len(rec) < 16:
            break
        tag = rec[:4].decode("latin-1")
        off = int.from_bytes(rec[8:12], "big")
        length = int.from_bytes(rec[12:16], "big")
        out[tag] = (off, length)
    return out


def _tt_post_names(data, tables):
    if "post" not in tables:
        return []
    off, _ = tables["post"]
    if off + 32 > len(data):
        return []
    version = int.from_bytes(data[off:off + 4], "big")
    if version != 0x00020000:
        return []
    n = int.from_bytes(data[off + 32:off + 34], "big")
    idx = []
    pos = off + 34
    for _ in range(n):
        if pos + 2 > len(data):
            break
        idx.append(int.from_bytes(data[pos:pos + 2], "big"))
        pos += 2
    custom = []
    while pos < len(data):
        ln = data[pos]
        if ln == 0 or pos + 1 + ln > len(data):
            break
        custom.append(data[pos + 1:pos + 1 + ln].decode("latin-1"))
        pos += 1 + ln
    names = []
    for i in idx:
        if i < 258:
            names.append(_TT_MAC_NAMES[i] if i < len(_TT_MAC_NAMES) else f"gid{i}")
        else:
            j = i - 258
            names.append(custom[j] if 0 <= j < len(custom) else f"gid{i}")
    return names


_TT_MAC_NAMES = [
    ".notdef", ".null", "nonmarkingreturn", "space", "exclam", "quotedbl",
    "numbersign", "dollar", "percent", "ampersand", "quotesingle", "parenleft",
    "parenright", "asterisk", "plus", "comma", "hyphen", "period", "slash",
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight",
    "nine", "colon", "semicolon", "less", "equal", "greater", "question", "at",
    "A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M", "N", "O",
    "P", "Q", "R", "S", "T", "U", "V", "W", "X", "Y", "Z", "bracketleft",
    "backslash", "bracketright", "asciicircum", "underscore", "grave", "a", "b",
    "c", "d", "e", "f", "g", "h", "i", "j", "k", "l", "m", "n", "o", "p", "q",
    "r", "s", "t", "u", "v", "w", "x", "y", "z", "braceleft", "bar",
    "braceright", "asciitilde", "Adieresis", "Aring", "Ccedilla", "Eacute",
    "Ntilde", "Odieresis", "Udieresis", "aacute", "agrave", "acircumflex",
    "adieresis", "atilde", "aring", "ccedilla", "eacute", "egrave",
    "ecircumflex", "edieresis", "iacute", "igrave", "icircumflex", "idieresis",
    "ntilde", "oacute", "ograve", "ocircumflex", "odieresis", "otilde",
    "uacute", "ugrave", "ucircumflex", "udieresis", "dagger", "degree", "cent",
    "sterling", "section", "bullet", "paragraph", "germandbls", "registered",
    "copyright", "trademark", "acute", "dieresis", "notequal", "AE", "Oslash",
    "infinity", "plusminus", "lessequal", "greaterequal", "yen", "mu",
    "partialdiff", "summation", "product", "pi", "integral", "ordfeminine",
    "ordmasculine", "Omega", "ae", "oslash", "questiondown", "exclamdown",
    "logicalnot", "radical", "florin", "approxequal", "Delta", "guillemotleft",
    "guillemotright", "ellipsis", "nonbreakingspace", "Agrave", "Atilde",
    "Otilde", "OE", "oe", "endash", "emdash", "quotedblleft", "quotedblright",
    "quoteleft", "quoteright", "divide", "lozenge", "ydieresis", "Ydieresis",
    "fraction", "currency", "guilsinglleft", "guilsinglright", "fi", "fl",
    "daggerdbl", "periodcentered", "quotesinglbase", "quotedblbase",
    "perthousand", "Acircumflex", "Ecircumflex", "Aacute", "Edieresis",
    "Egrave", "Iacute", "Icircumflex", "Idieresis", "Igrave", "Oacute",
    "Ocircumflex", "apple", "Ograve", "Uacute", "Ucircumflex", "Ugrave",
    "dotlessi", "circumflex", "tilde", "macron", "breve", "dotaccent", "ring",
    "cedilla", "hungarumlaut", "ogonek", "caron", "Lslash", "lslash", "Scaron",
    "scaron", "Zcaron", "zcaron", "brokenbar", "Eth", "eth", "Yacute",
    "yacute", "Thorn", "thorn", "minus", "multiply", "onesuperior",
    "twosuperior", "threesuperior", "onehalf", "onequarter", "threequarters",
]


def _tt_cmap_lookup(data, tables):
    """Best-effort code -> glyph id from the first usable cmap subtable."""
    if "cmap" not in tables:
        return None
    off, _ = tables["cmap"]
    n = int.from_bytes(data[off + 2:off + 4], "big")
    best = None
    for i in range(n):
        rec = data[off + 4 + 8 * i: off + 12 + 8 * i]
        if len(rec) < 8:
            break
        plat = int.from_bytes(rec[0:2], "big")
        enc = int.from_bytes(rec[2:4], "big")
        sub = int.from_bytes(rec[4:8], "big")
        if (plat, enc) in ((3, 1), (3, 0), (1, 0), (0, 3), (0, 4), (0, 6)):
            best = off + sub
            if (plat, enc) in ((3, 1), (0, 3), (0, 4), (0, 6)):
                break
    if best is None:
        return None
    fmt = int.from_bytes(data[best:best + 2], "big")
    lookup = {}
    if fmt == 4:
        segx2 = int.from_bytes(data[best + 6:best + 8], "big")
        seg = segx2 // 2
        ends = best + 14
        starts = ends + segx2 + 2
        deltas = starts + segx2
        ranges = deltas + segx2
        for s in range(seg):
            end = int.from_bytes(data[ends + 2 * s: ends + 2 * s + 2], "big")
            start = int.from_bytes(data[starts + 2 * s: starts + 2 * s + 2], "big")
            delta = int.from_bytes(data[deltas + 2 * s: deltas + 2 * s + 2], "big", signed=True)
            ro = int.from_bytes(data[ranges + 2 * s: ranges + 2 * s + 2], "big")
            for code in range(start, min(end, 0xFFFF) + 1):
                if ro == 0:
                    gid = (code + delta) & 0xFFFF
                else:
                    gp = ranges + 2 * s + ro + 2 * (code - start)
                    if gp + 1 >= len(data):
                        continue
                    gid = int.from_bytes(data[gp:gp + 2], "big")
                    if gid:
                        gid = (gid + delta) & 0xFFFF
                if gid:
                    lookup[code] = gid
    elif fmt == 0:
        for code in range(256):
            gid = data[best + 6 + code]
            if gid:
                lookup[code] = gid
    elif fmt == 6:
        first = int.from_bytes(data[best + 6:best + 8], "big")
        count = int.from_bytes(data[best + 8:best + 10], "big")
        for k in range(count):
            gid = int.from_bytes(data[best + 10 + 2 * k: best + 12 + 2 * k], "big")
            if gid:
                lookup[first + k] = gid
    return lookup or None


def truetype_encoding(data: bytes):
    """Read ``post`` glyph names and map codes through ``cmap``."""
    if not data or data[:4] not in (b"\x00\x01\x00\x00", b"true", b"ttcf", b"OTTO"):
        return None, "truetype: not a sfnt program"
    try:
        tables = _tt_tables(data)
    except Exception as exc:
        return None, f"truetype: table directory unreadable ({exc})"
    if not tables:
        return None, "truetype: no tables"
    names = _tt_post_names(data, tables)
    lookup = _tt_cmap_lookup(data, tables)
    if lookup and names:
        mapping = {}
        for code, gid in lookup.items():
            if 0 <= gid < len(names):
                mapping[code] = names[gid]
        if mapping:
            return mapping, f"truetype post/cmap ({len(mapping)} codes)"
    if lookup:
        return {c: f"gid{g}" for c, g in lookup.items()}, "truetype cmap only"
    return None, "truetype: no usable cmap"


def probe(data):
    """Try every font program format; return ``(mapping, source)``."""
    if not data:
        return None, "no embedded program"
    if data[:4] in (b"\x00\x01\x00\x00", b"true", b"ttcf", b"OTTO"):
        return truetype_encoding(data)
    if data[:1] == b"\x01" or data[:4] == b"%!PS" or b"/Encoding" in data.split(b"eexec", 1)[0][:4096]:
        mapping, note = type1_encoding(data)
        if mapping:
            return mapping, note
    mapping, note = cff_encoding(data)
    if mapping:
        return mapping, note
    return None, note


def gid_to_unicode(data: bytes):
    """Invert a TrueType/OpenType ``cmap`` into ``{glyph id: unicode char}``.

    This rescues composite fonts that use ``Identity-H`` and ship no
    ``/ToUnicode``: the character code *is* the glyph id, so the font's own
    Unicode cmap is the only remaining ground truth.
    """
    if not data or data[:4] not in (b"\x00\x01\x00\x00", b"true", b"ttcf", b"OTTO"):
        return None, "not a sfnt program"
    try:
        tables = _tt_tables(data)
        lookup = _tt_cmap_lookup(data, tables)
    except Exception as exc:
        return None, f"sfnt parse failed ({exc})"
    if not lookup:
        return None, "no usable cmap subtable"
    out = {}
    for code, gid in lookup.items():
        if gid and gid not in out and 0 <= code <= 0x10FFFF:
            out[gid] = chr(code)
    if not out:
        return None, "cmap inversion produced nothing"
    return out, f"sfnt cmap inverted ({len(out)} glyphs)"

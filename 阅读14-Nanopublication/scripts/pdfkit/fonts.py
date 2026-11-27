"""Font handling: encodings, ToUnicode CMaps, glyph names, widths.

Text fidelity lives or dies here.  The order of preference is
``/ToUnicode`` > ``/Encoding`` + glyph names > base encoding > byte value,
and the chosen path is recorded per font so the report can state how each
character was derived.
"""

from __future__ import annotations

import re

from .objects import NULL, PdfDict, PdfString, Stream

__all__ = ["PDFFont", "glyph_to_unicode", "parse_tounicode"]


# ---------------------------------------------------------------------------
# glyph names -> unicode
# ---------------------------------------------------------------------------

_AGL_PAIRS = """
space 0020 exclam 0021 quotedbl 0022 numbersign 0023 dollar 0024 percent 0025
ampersand 0026 quotesingle 0027 parenleft 0028 parenright 0029 asterisk 002A
plus 002B comma 002C hyphen 002D period 002E slash 002F zero 0030 one 0031
two 0032 three 0033 four 0034 five 0035 six 0036 seven 0037 eight 0038 nine 0039
colon 003A semicolon 003B less 003C equal 003D greater 003E question 003F
at 0040 bracketleft 005B backslash 005C bracketright 005D asciicircum 005E
underscore 005F grave 0060 braceleft 007B bar 007C braceright 007D asciitilde 007E
nbspace 00A0 exclamdown 00A1 cent 00A2 sterling 00A3 currency 00A4 yen 00A5
brokenbar 00A6 section 00A7 dieresis 00A8 copyright 00A9 ordfeminine 00AA
guillemotleft 00AB logicalnot 00AC sfthyphen 00AD registered 00AE macron 00AF
degree 00B0 plusminus 00B1 twosuperior 00B2 threesuperior 00B3 acute 00B4
mu 00B5 paragraph 00B6 periodcentered 00B7 cedilla 00B8 onesuperior 00B9
ordmasculine 00BA guillemotright 00BB onequarter 00BC onehalf 00BD threequarters 00BE
questiondown 00BF AE 00C6 Eth 00D0 multiply 00D7 Oslash 00D8 Thorn 00DE
germandbls 00DF ae 00E6 eth 00F0 divide 00F7 oslash 00F8 thorn 00FE
dotlessi 0131 Lslash 0141 lslash 0142 OE 0152 oe 0153 florin 0192
circumflex 02C6 caron 02C7 breve 02D8 dotaccent 02D9 ring 02DA ogonek 02DB
tilde 02DC hungarumlaut 02DD endash 2013 emdash 2014 quotesinglbase 201A
quotedblleft 201C quotedblright 201D quotedblbase 201E dagger 2020 daggerdbl 2021
bullet 2022 ellipsis 2026 perthousand 2030 guilsinglleft 2039 guilsinglright 203A
fraction 2044 Euro 20AC trademark 2122 minus 2212 fi FB01 fl FB02
ff FB00 ffi FB03 ffl FB04 dotlessj 0237 cmb 0335
arrowleft 2190 arrowup 2191 arrowright 2192 arrowdown 2193 arrowboth 2194
arrowdblleft 21D0 arrowdblup 21D1 arrowdblright 21D2 arrowdbldown 21D3 arrowdblboth 21D4
universal 2200 partialdiff 2202 existential 2203 emptyset 2205 gradient 2207
element 2208 notelement 2209 suchthat 220B product 220F summation 2211
asteriskmath 2217 radical 221A proportional 221D infinity 221E angle 2220
logicaland 2227 logicalor 2228 intersection 2229 union 222A integral 222B
therefore 2234 similar 223C congruent 2245 approxequal 2248 notequal 2260
equivalence 2261 lessequal 2264 greaterequal 2265 propersubset 2282
propersuperset 2283 reflexsubset 2286 reflexsuperset 2287 circleplus 2295
circlemultiply 2297 perpendicular 22A5 dotmath 22C5 circlecopyrt 25CB
openbullet 25E6 filledbox 25A0 H22073 25A1 triagup 25B2 triagdn 25BC
club 2663 diamond 2666 heart 2665 spade 2660 lozenge 25CA
Alpha 0391 Beta 0392 Gamma 0393 Delta 0394 Epsilon 0395 Zeta 0396 Eta 0397
Theta 0398 Iota 0399 Kappa 039A Lambda 039B Mu 039C Nu 039D Xi 039E
Omicron 039F Pi 03A0 Rho 03A1 Sigma 03A3 Tau 03A4 Upsilon 03A5 Phi 03A6
Chi 03A7 Psi 03A8 Omega 03A9 alpha 03B1 beta 03B2 gamma 03B3 delta 03B4
epsilon 03B5 zeta 03B6 eta 03B7 theta 03B8 iota 03B9 kappa 03BA lambda 03BB
nu 03BD xi 03BE omicron 03BF pi 03C0 rho 03C1 sigma1 03C2 sigma 03C3
tau 03C4 upsilon 03C5 phi 03C6 chi 03C7 psi 03C8 omega 03C9
theta1 03D1 phi1 03D5 omega1 03D6 sigma1 03C2 Upsilon1 03D2
epsilon1 03F5 rho1 03F1
hbar 210F planck 210F angbracketleft 27E8 angbracketright 27E9
aleph 2135 Ifraktur 2111 Rfraktur 211C weierstrass 2118
minute 2032 second 2033 prime 2032 bprime 2035
suppress 0338 dotlessi 0131
"""

_GLYPH_MAP = {}
_toks = _AGL_PAIRS.split()
for _i in range(0, len(_toks) - 1, 2):
    _name, _hex = _toks[_i], _toks[_i + 1]
    try:
        _GLYPH_MAP[_name] = chr(int(_hex, 16))
    except ValueError:
        continue

# Accented Latin names are regular: <base><accent>.  Expand them eagerly.
_ACCENTS = {
    "acute": "\u0301", "grave": "\u0300", "circumflex": "\u0302", "dieresis": "\u0308",
    "tilde": "\u0303", "ring": "\u030A", "cedilla": "\u0327", "caron": "\u030C",
    "macron": "\u0304", "breve": "\u0306", "ogonek": "\u0328", "dotaccent": "\u0307",
    "hungarumlaut": "\u030B", "commaaccent": "\u0326",
}
_BASES = {
    "a": "a", "e": "e", "i": "i", "o": "o", "u": "u", "y": "y", "n": "n", "c": "c",
    "s": "s", "z": "z", "g": "g", "l": "l", "r": "r", "t": "t", "d": "d", "A": "A",
    "E": "E", "I": "I", "O": "O", "U": "U", "Y": "Y", "N": "N", "C": "C", "S": "S",
    "Z": "Z", "G": "G", "L": "L", "R": "R", "T": "T", "D": "D",
}
import unicodedata as _ud

for _b, _base in _BASES.items():
    for _an, _comb in _ACCENTS.items():
        _nm = _b + _an
        if _nm in _GLYPH_MAP:
            continue
        _GLYPH_MAP[_nm] = _ud.normalize("NFC", _base + _comb)
    _nm = _b + "slash"
    _GLYPH_MAP.setdefault(_nm, _base + "\u0338")


_UNI_RE = re.compile(r"^uni([0-9A-Fa-f]{4,6})$")
_U_RE = re.compile(r"^u([0-9A-Fa-f]{4,6})$")
_G_RE = re.compile(r"^g(\d{1,3})$")
_CID_RE = re.compile(r"^cid(\d+)$")


def _clean_name(name: str) -> str:
    # Strip ligature/positional/small-caps suffixes used by subset fonts.
    for sep in (".", "_"):
        if sep in name:
            head = name.split(sep, 1)[0]
            if head:
                name = head
    return name


def glyph_to_unicode(name: str):
    """Resolve a glyph name; returns ``None`` when it cannot be resolved."""
    if not name:
        return None
    if name in _GLYPH_MAP:
        return _GLYPH_MAP[name]
    base = _clean_name(name)
    if base != name and base in _GLYPH_MAP:
        return _GLYPH_MAP[base]
    m = _UNI_RE.match(base)
    if m:
        try:
            return chr(int(m.group(1), 16))
        except ValueError:
            return None
    m = _U_RE.match(base)
    if m:
        try:
            return chr(int(m.group(1), 16))
        except ValueError:
            return None
    if _G_RE.match(base) or _CID_RE.match(base):
        return None
    if len(base) == 1:
        return base
    return None


# ---------------------------------------------------------------------------
# widths of the 14 standard fonts (ASCII range), used when /Widths is absent
# ---------------------------------------------------------------------------

_TT = "250 333 408 500 500 833 778 180 333 333 500 564 250 333 250 278 500 500 500 500 " \
      "500 500 500 500 500 500 278 278 564 564 564 444 921 722 667 667 722 611 556 722 " \
      "722 333 389 722 611 889 722 722 556 722 667 556 611 722 722 944 722 722 611 333 " \
      "278 333 469 500 333 444 500 444 500 444 333 500 500 278 278 500 278 778 500 500 " \
      "500 500 333 389 278 500 500 722 500 500 444 480 200 480 541".split()
_HH = "278 278 355 556 556 889 667 191 333 333 389 584 278 333 278 278 556 556 556 556 " \
      "556 556 556 556 556 556 278 278 584 584 584 556 1015 667 667 722 722 667 611 778 " \
      "722 278 500 667 556 833 722 778 667 778 722 667 611 722 667 944 667 667 611 278 " \
      "278 278 469 556 333 556 556 500 556 556 278 556 556 222 222 500 222 833 556 556 " \
      "556 556 333 500 278 556 500 722 500 500 500 334 260 334 584".split()

_STANDARD_WIDTHS = {
    "times": [int(v) for v in _TT],
    "helvetica": [int(v) for v in _HH],
}


def standard14_widths(name: str):
    """Return ``{code: width_in_1000ths}`` for a standard-14 font name."""
    low = (name or "").lower()
    if "courier" in low or "mono" in low:
        return {c: 600 for c in range(32, 256)}
    if "symbol" in low or "dingbat" in low:
        return {c: 600 for c in range(32, 256)}
    table = None
    if "times" in low or "serif" in low and "sans" not in low:
        table = _STANDARD_WIDTHS["times"]
    elif any(k in low for k in ("helvetica", "arial", "sans")):
        table = _STANDARD_WIDTHS["helvetica"]
    if table is None:
        return {}
    out = {32 + i: w for i, w in enumerate(table)}
    for c in range(127, 256):
        out.setdefault(c, 556)
    # A few common accented letters reuse their base letter's width closely.
    for c in range(0, 32):
        out[c] = 0
    return out


# ---------------------------------------------------------------------------
# base encodings
# ---------------------------------------------------------------------------

_STANDARD_HIGH = {
    0xA1: "exclamdown", 0xA2: "cent", 0xA3: "sterling", 0xA4: "fraction",
    0xA5: "yen", 0xA6: "florin", 0xA7: "section", 0xA8: "currency",
    0xA9: "quotesingle", 0xAA: "quotedblleft", 0xAB: "guillemotleft",
    0xAC: "guilsinglleft", 0xAD: "guilsinglright", 0xAE: "fi", 0xAF: "fl",
    0xB1: "endash", 0xB2: "dagger", 0xB3: "daggerdbl", 0xB4: "periodcentered",
    0xB6: "paragraph", 0xB7: "bullet", 0xB8: "quotesinglbase",
    0xB9: "quotedblbase", 0xBA: "quotedblright", 0xBB: "guillemotright",
    0xBC: "ellipsis", 0xBD: "perthousand", 0xBF: "questiondown", 0xC1: "grave",
    0xC2: "acute", 0xC3: "circumflex", 0xC4: "tilde", 0xC5: "macron",
    0xC6: "breve", 0xC7: "dotaccent", 0xC8: "dieresis", 0xCA: "ring",
    0xCB: "cedilla", 0xCD: "hungarumlaut", 0xCE: "ogonek", 0xCF: "caron",
    0xD0: "emdash", 0xE1: "AE", 0xE3: "ordfeminine", 0xE8: "Lslash",
    0xE9: "Oslash", 0xEA: "OE", 0xEB: "ordmasculine", 0xF1: "ae",
    0xF5: "dotlessi", 0xF8: "lslash", 0xF9: "oslash", 0xFA: "oe",
    0xFB: "germandbls",
}


def base_encoding(name: str):
    """Return ``{code: unicode}`` for a base encoding name."""
    out = {}
    if name in ("WinAnsiEncoding", "WinAnsi"):
        for b in range(32, 256):
            try:
                out[b] = bytes([b]).decode("cp1252")
            except UnicodeDecodeError:
                continue
        out[0x7F] = "\u2022"
        out[0xA0] = " "
        out[0xAD] = "-"
        return out
    if name in ("MacRomanEncoding", "MacRoman"):
        for b in range(32, 256):
            try:
                out[b] = bytes([b]).decode("mac_roman")
            except UnicodeDecodeError:
                continue
        return out
    if name in ("PDFDocEncoding", "PDFDoc"):
        for b in range(32, 256):
            out[b] = chr(b)
        return out
    # StandardEncoding
    for b in range(32, 127):
        out[b] = chr(b)
    out[0x27] = "\u2019"
    out[0x60] = "\u2018"
    for code, gname in _STANDARD_HIGH.items():
        u = _GLYPH_MAP.get(gname)
        if u:
            out[code] = u
    return out


# ---------------------------------------------------------------------------
# ToUnicode CMap
# ---------------------------------------------------------------------------

_BFCHAR_RE = re.compile(rb"beginbfchar(.*?)endbfchar", re.S)
_BFRANGE_RE = re.compile(rb"beginbfrange(.*?)endbfrange", re.S)
_HEXTOK_RE = re.compile(rb"<([0-9A-Fa-f\s]*)>")
_CSR_RE = re.compile(rb"begincodespacerange(.*?)endcodespacerange", re.S)


def _utf16(b: bytes) -> str:
    if len(b) % 2:
        b = b + b"\x00"
    try:
        return b.decode("utf-16-be", "ignore")
    except Exception:
        return ""


def _hexbytes(tok: bytes) -> bytes:
    s = b"".join(tok.split())
    if len(s) % 2:
        s += b"0"
    try:
        return bytes.fromhex(s.decode("latin-1"))
    except ValueError:
        return b""


def parse_tounicode(data: bytes):
    """Parse a ToUnicode CMap.  Returns ``(mapping, codespace_lengths)``."""
    mapping = {}
    lengths = set()
    if not data:
        return mapping, lengths
    for block in _CSR_RE.findall(data):
        for tok in _HEXTOK_RE.findall(block):
            raw = _hexbytes(tok)
            if raw:
                lengths.add(len(raw))
    for block in _BFCHAR_RE.findall(data):
        toks = _HEXTOK_RE.findall(block)
        names = re.findall(rb"/([^\s/\[\]<>]+)", block)
        i = 0
        while i + 1 < len(toks) + (1 if names else 0):
            if i + 1 >= len(toks):
                break
            src = _hexbytes(toks[i])
            dst = _hexbytes(toks[i + 1])
            if src:
                mapping[int.from_bytes(src, "big")] = _utf16(dst)
                lengths.add(len(src))
            i += 2
    for block in _BFRANGE_RE.findall(data):
        # tokenise <lo> <hi> <dst> | <lo> <hi> [ <d1> <d2> ... ]
        parts = re.findall(rb"<([0-9A-Fa-f\s]*)>|\[|\]", block)
        tokens = re.findall(rb"<[0-9A-Fa-f\s]*>|\[|\]", block)
        i = 0
        n = len(tokens)
        while i + 2 < n:
            if not tokens[i].startswith(b"<") or not tokens[i + 1].startswith(b"<"):
                i += 1
                continue
            lo = int.from_bytes(_hexbytes(tokens[i][1:-1]), "big")
            hi = int.from_bytes(_hexbytes(tokens[i + 1][1:-1]), "big")
            lengths.add(len(_hexbytes(tokens[i][1:-1])))
            if hi < lo or hi - lo > 65535:
                i += 3
                continue
            if i + 2 < n and tokens[i + 2] == b"[":
                j = i + 3
                code = lo
                while j < n and tokens[j] != b"]":
                    if tokens[j].startswith(b"<"):
                        mapping[code] = _utf16(_hexbytes(tokens[j][1:-1]))
                        code += 1
                    j += 1
                i = j + 1
            elif i + 2 < n and tokens[i + 2].startswith(b"<"):
                dst = _hexbytes(tokens[i + 2][1:-1])
                if len(dst) >= 2:
                    base = int.from_bytes(dst[-2:], "big")
                    prefix = dst[:-2]
                    for k in range(hi - lo + 1):
                        mapping[lo + k] = _utf16(prefix + ((base + k) & 0xFFFF).to_bytes(2, "big"))
                else:
                    for k in range(hi - lo + 1):
                        mapping[lo + k] = _utf16(dst)
                i += 3
            else:
                i += 3
    return mapping, lengths


# ---------------------------------------------------------------------------
# font object
# ---------------------------------------------------------------------------

class PDFFont:
    """Decodes string operands into ``(code, text, cid)`` triples."""

    def __init__(self, doc, fontdict, name="F"):
        self.doc = doc
        self.name = name
        self.dict = fontdict if isinstance(fontdict, PdfDict) else PdfDict()
        d = self.dict
        self.subtype = doc.rname(d.get("Subtype"), "Type1") if doc else "Type1"
        self.basefont = ""
        bf = doc.resolve(d.get("BaseFont")) if doc else None
        if isinstance(bf, (bytes, str)):
            self.basefont = bf.decode("latin-1") if isinstance(bf, bytes) else str(bf)
        self.is_type0 = self.subtype == "Type0"
        self.composite = self.is_type0
        self.vertical = False
        self.tounicode = {}
        self.tounicode_lengths = set()
        self.encoding = {}
        self.differences = {}
        self.wide = self.is_type0
        self.widths = {}
        self.default_width = 1000.0 if not self.is_type0 else 1000.0
        self.missing_width = 0.0
        self.embedded = False
        self.descriptor = {}
        self.flags = 0
        self.font_matrix = None
        self._unicode_source = "none"
        self.unmapped = set()
        self._guess_bytes = False
        self.program_note = ""
        self._parse()

    # -- parsing -----------------------------------------------------------
    def _parse(self):
        doc = self.doc
        d = self.dict
        if doc is None:
            return
        enc = doc.resolve(d.get("Encoding"))
        if self.is_type0:
            enc_name = None
        else:
            enc_name = enc if isinstance(enc, str) else None
        # ToUnicode
        tu = doc.rstream(d.get("ToUnicode"))
        if tu is not None:
            try:
                self.tounicode, self.tounicode_lengths = parse_tounicode(tu.decoded())
                if self.tounicode:
                    self._unicode_source = "ToUnicode"
            except Exception:
                self.tounicode = {}
        # descendant font for composite fonts
        if self.is_type0:
            desc = doc.rarray(d.get("DescendantFonts"))
            cid = doc.rdict(desc[0]) if desc else None
            if cid is None:
                cid = PdfDict()
            self.cid_dict = cid
            self.default_width = doc.rnum(cid.get("DW"), 1000.0)
            self._parse_cid_widths(cid)
            fd = doc.rdict(cid.get("FontDescriptor"))
            self._parse_descriptor(fd)
            self.wide = True
            if enc_name == "Identity-V":
                self.vertical = True
            if not self.tounicode:
                self._resolve_composite_unicode(cid)
        else:
            self.cid_dict = PdfDict()
            self._parse_simple_encoding(enc, enc_name)
            self._parse_simple_widths()
            fd = doc.rdict(d.get("FontDescriptor"))
            self._parse_descriptor(fd)
            if self.subtype == "Type3":
                fm = doc.resolve(d.get("FontMatrix"))
                if isinstance(fm, list) and len(fm) == 6:
                    try:
                        self.font_matrix = [doc.rnum(x) for x in fm]
                    except Exception:
                        self.font_matrix = None
                self.default_width = 1000.0
            self.wide = False

    def _parse_descriptor(self, fd):
        doc = self.doc
        if not isinstance(fd, PdfDict) or doc is None:
            return
        self.descriptor = fd
        self.flags = int(doc.rnum(fd.get("Flags"), 0))
        self.missing_width = doc.rnum(fd.get("MissingWidth"), 0.0)
        for key in ("FontFile", "FontFile2", "FontFile3"):
            if fd.get(key) is not None:
                self.embedded = True
                break
        asc = doc.rnum(fd.get("Ascent"), 0.0)
        desc = doc.rnum(fd.get("Descent"), 0.0)
        self.ascent = asc if asc else 750.0
        self.descent = desc if desc else -250.0
        if not hasattr(self, "ascent"):
            self.ascent, self.descent = 750.0, -250.0

    def _parse_simple_encoding(self, enc, enc_name):
        doc = self.doc
        base = None
        explicit_name = None
        if isinstance(enc, PdfDict):
            base = doc.rname(enc.get("BaseEncoding"), None)
            diffs = doc.resolve(enc.get("Differences"))
            if isinstance(diffs, list):
                code = 0
                for item in diffs:
                    item = doc.resolve(item)
                    if isinstance(item, (int, float)) and not isinstance(item, bool):
                        code = int(item)
                    elif isinstance(item, str):
                        u = glyph_to_unicode(str(item))
                        self.differences[code] = u if u is not None else str(item)
                        code += 1
        elif isinstance(enc, str):
            explicit_name = enc
            base = enc
        elif enc_name:
            explicit_name = enc_name
        if base is None:
            base = explicit_name
        # The mapping may exist only inside the embedded font program.  Reading
        # it is what keeps TeX math fonts from decoding as Latin-1 mush.
        builtin = None
        if base is None and not self.tounicode:
            builtin = self._font_program_encoding()
        if base is None:
            if isinstance(self.flags, int) and (self.flags & 4):
                base = "WinAnsiEncoding" if builtin is None else None
            else:
                base = "StandardEncoding" if builtin is None else None
        if base is None and builtin is None:
            base = "StandardEncoding"
        table = base_encoding(base) if base else {}
        table = dict(table)
        if builtin:
            table.update(builtin)
            if not self.tounicode:
                self._unicode_source = "font-program"
        table.update(self.differences)
        self.encoding = table
        # When nothing declared a mapping we may treat unmapped bytes as
        # Latin-1; as soon as anything *did*, an unmapped code means "no
        # Unicode identity" and guessing would corrupt the text.
        self._guess_bytes = not (self.tounicode or builtin or self.differences)
        if not self.tounicode and self._unicode_source == "none":
            self._unicode_source = (
                f"encoding+{len(self.differences)} diffs" if self.differences
                else f"base:{base or 'none'}"
            )

    def _font_program_encoding(self):
        """Resolve a built-in encoding from the embedded font program."""
        doc = self.doc
        fd = self.descriptor if isinstance(self.descriptor, PdfDict) else None
        if fd is None:
            d_fd = doc.rdict(self.dict.get("FontDescriptor")) if doc else None
            fd = d_fd
            self.descriptor = fd if fd is not None else {}
        if not isinstance(fd, PdfDict):
            return None
        from .fontprog import probe

        for key in ("FontFile", "FontFile3", "FontFile2"):
            stm = doc.rstream(fd.get(key))
            if stm is None:
                continue
            data = stm.decoded()
            if not data:
                continue
            try:
                mapping, note = probe(data)
            except Exception as exc:
                self.program_note = f"{key}: probe failed ({exc})"
                continue
            self.program_note = note
            if mapping:
                resolved = {}
                for code, gname in mapping.items():
                    u = glyph_to_unicode(str(gname))
                    if u is not None:
                        resolved[code] = u
                if resolved:
                    return resolved
            return None
        return None

    def _resolve_composite_unicode(self, cid_dict):
        """Recover Unicode for an ``Identity-H`` font that has no /ToUnicode.

        The character code equals the glyph id, so the embedded font's own
        Unicode cmap is the only trustworthy source left.  If that is missing
        the glyphs stay unmapped and are reported as such.
        """
        doc = self.doc
        fd = self.descriptor if isinstance(self.descriptor, PdfDict) else None
        if not isinstance(fd, PdfDict):
            fd = doc.rdict(cid_dict.get("FontDescriptor")) or PdfDict()
        c2g = doc.resolve(cid_dict.get("CIDToGIDMap"))
        gid_map = None
        if isinstance(c2g, Stream):
            raw = c2g.decoded()
            gid_map = {}
            for i in range(0, len(raw) - 1, 2):
                gid_map[i // 2] = (raw[i] << 8) | raw[i + 1]
        for key in ("FontFile2", "FontFile3"):
            stm = doc.rstream(fd.get(key))
            if stm is None:
                continue
            data = stm.decoded()
            if not data:
                continue
            try:
                from .fontprog import gid_to_unicode

                table, note = gid_to_unicode(data)
            except Exception as exc:
                self.program_note = f"{key}: cmap inversion failed ({exc})"
                continue
            self.program_note = note
            if not table:
                return
            mapping = {}
            if gid_map is None:
                for cid, ch in table.items():
                    mapping[cid] = ch
            else:
                for cid, gid in gid_map.items():
                    ch = table.get(gid)
                    if ch is not None:
                        mapping[cid] = ch
            if mapping:
                self.tounicode = mapping
                self._unicode_source = "font-program cmap"
            return

    def _parse_simple_widths(self):
        doc = self.doc
        d = self.dict
        first = int(doc.rnum(d.get("FirstChar"), 0)) if doc else 0
        widths = doc.rarray(d.get("Widths")) if doc else []
        for i, w in enumerate(widths):
            try:
                self.widths[first + i] = float(doc.rnum(w))
            except Exception:
                continue
        if not widths:
            # No /Widths: standard-14 fonts still have known advances, and
            # using them is the difference between a usable line and mush.
            std = standard14_widths(self.basefont)
            if std:
                self.widths = dict(std)
                self.default_width = 556.0
            else:
                self.default_width = self.missing_width or 1000.0

    def _parse_cid_widths(self, cid):
        doc = self.doc
        w = doc.rarray(cid.get("W"))
        i = 0
        while i < len(w):
            try:
                first = int(doc.rnum(w[i]))
            except Exception:
                i += 1
                continue
            if i + 1 < len(w):
                nxt = doc.resolve(w[i + 1])
                if isinstance(nxt, list):
                    for k, val in enumerate(nxt):
                        try:
                            self.widths[first + k] = float(doc.rnum(val))
                        except Exception:
                            pass
                    i += 2
                    continue
                try:
                    last = int(doc.rnum(nxt))
                except Exception:
                    i += 2
                    continue
                if i + 2 < len(w):
                    try:
                        val = float(doc.rnum(w[i + 2]))
                    except Exception:
                        val = self.default_width
                    if 0 <= last - first <= 65535:
                        for code in range(first, last + 1):
                            self.widths[code] = val
                    i += 3
                    continue
            i += 1

    # -- decoding ----------------------------------------------------------
    def decode(self, s: bytes):
        """Yield ``(code, text, cid)`` for each character code in ``s``."""
        if not isinstance(s, (bytes, bytearray)):
            return
        s = bytes(s)
        if self.wide:
            for i in range(0, len(s) - 1, 2):
                code = (s[i] << 8) | s[i + 1]
                yield code, self._unicode_for(code, 2), code
            return
        for b in s:
            yield b, self._unicode_for(b, 1), b

    def _unicode_for(self, code, nbytes):
        if self.tounicode:
            u = self.tounicode.get(code)
            if u is not None:
                return u
        if not self.wide:
            u = self.encoding.get(code)
            if u is not None:
                return u
            if self._guess_bytes:
                if code < 32:
                    return ""
                return chr(code)
            # A mapped font that does not cover this code means the glyph has
            # no Unicode identity.  Record it instead of inventing a letter.
            self.unmapped.add(code)
            return ""
        self.unmapped.add(code)
        return ""

    def width_of(self, code):
        w = self.widths.get(code)
        if w is None or w <= 0:
            w = self.default_width or (self.missing_width or 600.0)
        if self.font_matrix:
            try:
                return abs(w * self.font_matrix[0] * 1000.0)
            except Exception:
                return w
        return w

    def is_bold(self):
        n = self.basefont.lower()
        if "bold" in n or "black" in n or "heavy" in n or "semibold" in n:
            return True
        return bool(self.flags & (1 << 18))  # ForceBold

    def is_italic(self):
        n = self.basefont.lower()
        if any(k in n for k in ("italic", "oblique", "slanted")):
            return True
        return bool(self.flags & (1 << 6))

    def is_symbolic(self):
        return bool(self.flags & 4)

    def is_math(self):
        """Heuristic: fonts that typically carry formulas."""
        n = self.basefont.lower()
        keys = ("cmmi", "cmsy", "cmex", "msam", "msbm", "stix", "math", "symbol",
                "euclid", "mtmi", "mtsy", "mtex", "lmroman", "latinmodern-math",
                "xits", "asana", "txsy", "pxsy", "wasy", "rsfs")
        return any(k in n for k in keys)

    def describe(self):
        return {
            "name": self.name,
            "base_font": self.basefont,
            "subtype": self.subtype,
            "composite": bool(self.wide),
            "embedded": bool(self.embedded),
            "unicode_source": self._unicode_source,
            "program_note": getattr(self, "program_note", ""),
            "bold": self.is_bold(),
            "italic": self.is_italic(),
        }

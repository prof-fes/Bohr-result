"""The manuscript model: blocks, sentences, citation markers, reference list.

The unit of work is a *character span in the original file*.  Every citation
marker, every reference entry and every rewritten number is expressed as
``(start, end)`` offsets into the untouched source text, so:

* a rewrite is a splice, not a re-serialisation -- nothing else in the document
  can move;
* every change is auditable with ``source[start:end]``;
* ``verify`` can re-read the file from disk and confirm the span still cuts what
  the change log says it cuts.

Markdown, LaTeX, plain text and DOCX/PDF (flattened to text with page markers)
are supported.  LaTeX keeps its commands: ``\\cite{a,b}`` is rewritten inside the
braces, ``thebibliography`` entries are rewritten in place.
"""
import io
import os
import re
import zipfile

from . import textutil as T

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
TEX_SECTION_RE = re.compile(r"^\s*\\(?:sub)*section\*?\{([^}]*)\}")
TEX_BIB_BEGIN = re.compile(r"\\begin\{thebibliography\}")
TEX_BIBITEM = re.compile(r"\\bibitem(?:\[[^\]]*\])?\{([^}]*)\}")

REF_HEADINGS = [
    "references", "reference", "bibliography", "reference list", "references and notes",
    "works cited", "literature cited", "citations", "参考文献", "引用文献",
    "主要参考文献", "references cited", "literature", "文献列表",
]

CAPTION_RE = re.compile(
    r"^\s*(?:"
    r"(?:fig(?:ure)?\.?|table|scheme|chart|exhibit|algorithm|listing|eq(?:uation)?\.?)\s*"
    r"(?:\d+|[IVXLC]+)[.:\s]"
    r"|\u56fe\s*\d+|\u8868\s*\d+|\u5f0f\s*\(?\d+|\u9644\u56fe\s*\d+|\u9644\u8868\s*\d+"
    r"|note[s]?\s*[:.]|\u6ce8\s*[:\uff1a]"
    r")", re.I)

BLOCK_SEPARATORS = re.compile(r"\n\s*\n")


class Block(object):
    __slots__ = ("bid", "kind", "text", "start", "end", "level", "section", "line",
                 "sent_spans", "markers", "is_ref_entry", "caption_of")

    def __init__(self, bid, kind, text, start, end, level=0, section="", line=0):
        self.bid = bid
        self.kind = kind          # heading | paragraph | list_item | caption | tex_bib | ref_entry | code | table
        self.text = text
        self.start = start
        self.end = end
        self.level = level
        self.section = section
        self.line = line
        self.sent_spans = []
        self.markers = []
        self.is_ref_entry = False
        self.caption_of = ""

    def to_dict(self):
        return {"block_id": self.bid, "kind": self.kind, "section": self.section,
                "start": self.start, "end": self.end, "line": self.line,
                "chars": len(self.text), "sentences": len(self.sent_spans),
                "markers": len(self.markers),
                "heading": self.text if self.kind == "heading" else None}

    def __repr__(self):
        return "Block(%s,%s,%r)" % (self.bid, self.kind, T.ellipsis(self.text, 40))


class Manuscript(object):
    def __init__(self, text, fmt="md", path="", notes=None, pages=0):
        self.text = text
        self.fmt = fmt
        self.path = path
        self.notes = notes or []
        self.pages = pages
        self.blocks = []
        self.markers = []
        self.ref_heading_block = None
        self.ref_blocks = []
        self.ref_line_style = ""
        self.title = ""

    # -- construction ------------------------------------------------------
    def build(self):
        self.blocks = _split_blocks(self.text, self.fmt)
        self._annotate_sections()
        self._detect_reference_list()
        self._split_multi_entry_ref_blocks()
        self._merge_fragmented_ref_blocks()
        self._segment_sentences()
        self._scan_markers()
        return self

    def _merge_fragmented_ref_blocks(self):
        """Reassemble reference entries that PDF extraction broke into fragments.

        A PDF text layer emits one block per layout run, so one reference can
        arrive as five blocks.  When the reference section looks fragmented, a
        new entry starts only at a name-like beginning *after* a year has been
        seen -- which is what the end of an entry looks like.
        """
        blocks = [b for b in self.blocks if b.is_ref_entry and b.kind != "tex_bib"]
        if len(blocks) < 6:
            return
        lens = sorted(len(b.text) for b in blocks)
        if lens[len(lens) // 2] >= 60:
            return
        merged = []
        cur = blocks[0]
        for b in blocks[1:]:
            text = b.text.strip()
            starts_new = (bool(re.match(r"^(?:[\u4e00-\u9fff]{2,4}[,\uff0c\u3001]?|[A-Z][A-Za-z'\u00c0-\u024f\-]+[,\s])",
                                        text))
                          and len(cur.text) > 40
                          and re.search(r"(?:19|20)\d{2}", cur.text))
            if starts_new:
                merged.append(cur)
                cur = b
            else:
                nb = Block(cur.bid, "ref_entry", self.text[cur.start:b.end], cur.start, b.end)
                nb.is_ref_entry = True
                nb.section = cur.section
                cur = nb
        merged.append(cur)
        if len(merged) == len(blocks):
            return
        drop = set(id(b) for b in blocks)
        out = []
        placed = False
        for b in self.blocks:
            if b.is_ref_entry and b.kind != "tex_bib":
                if not placed:
                    out.extend(merged)
                    placed = True
                continue
            out.append(b)
        self.blocks = out
        self.ref_blocks = [b for b in self.blocks if b.is_ref_entry]

    def _split_multi_entry_ref_blocks(self):
        """One block often holds a whole pasted list; give each entry its own block.

        Without this, a reference section typed as consecutive lines is a single
        paragraph, and replacing it would collapse four entries into one line.
        """
        out = []
        for b in self.blocks:
            if not b.is_ref_entry or b.kind == "tex_bib" or len(b.text.splitlines()) < 2:
                out.append(b)
                continue
            lines = b.text.split("\n")
            offs = []
            o = 0
            for ln in lines:
                offs.append(o)
                o += len(ln) + 1
            starts = [i for i, ln in enumerate(lines)
                      if re.match(r"^\s*(?:\[\d{1,3}\]|\d{1,3}[.)])\s+\S", ln)]
            if len(starts) < 2:
                out.append(b)
                continue
            if starts[0] != 0 and lines[0].strip():
                starts = [0] + starts
            for k, si in enumerate(starts):
                ei = starts[k + 1] if k + 1 < len(starts) else len(lines)
                s_local = offs[si] + (len(lines[si]) - len(lines[si].lstrip()))
                seg = "\n".join(lines[si:ei]).rstrip()
                if not seg.strip():
                    continue
                nb = Block("%s.%d" % (b.bid, k), "ref_entry", self.text[b.start + s_local:
                                                                     b.start + s_local + len(seg)],
                           b.start + s_local, b.start + s_local + len(seg), line=b.line)
                nb.is_ref_entry = True
                nb.section = b.section
                out.append(nb)
        self.blocks = out
        self.ref_blocks = [b for b in self.blocks if b.is_ref_entry]

    def _annotate_sections(self):
        stack = []
        for b in self.blocks:
            if b.kind == "heading":
                while stack and stack[-1][0] >= b.level:
                    stack.pop()
                stack.append((b.level, b.text.strip()))
                b.section = " > ".join(x[1] for x in stack[:-1]) or ""
                if not self.title and b.level == 1:
                    self.title = b.text.strip()
            else:
                b.section = " > ".join(x[1] for x in stack)

    def _detect_reference_list(self):
        # A heading is not always marked up: in PDF/txt text a bare line
        # 'References' is its own paragraph.  Promote such a line first.
        for b in self.blocks:
            if b.kind == "paragraph" and len(b.text.strip()) < 40:
                if _is_ref_heading(_clean_heading(b.text)):
                    b.kind = "heading"
                    b.level = 1
        for i, b in enumerate(self.blocks):
            name = _clean_heading(b.text)
            if b.kind == "heading" and _is_ref_heading(name):
                self.ref_heading_block = b
                j = i + 1
                while j < len(self.blocks):
                    nb = self.blocks[j]
                    if nb.kind == "heading" and nb.level <= b.level:
                        break
                    if CAPTION_RE.match((nb.text or "")[:80]):
                        break          # a figure caption after the list: the list ended
                    if re.fullmatch(r"\s*\d{1,3}\s*", nb.text or ""):
                        j += 1         # a page number from a PDF text layer
                        continue
                    if nb.kind in ("paragraph", "list_item", "ref_entry"):
                        nb.kind = "ref_entry"
                        nb.is_ref_entry = True
                        self.ref_blocks.append(nb)
                    j += 1
                break
            if b.kind in ("paragraph", "list_item") and _looks_like_ref_entry(b.text):
                # an unheaded list, e.g. a bare '[1] Author...' run
                nb = b
                nb.kind = "ref_entry"
                nb.is_ref_entry = True
                self.ref_blocks.append(nb)
                if self.ref_heading_block is None:
                    self._infer_ref_run(i)
        # tex bibliography
        for b in self.blocks:
            if b.kind == "tex_bib":
                b.is_ref_entry = True
                self.ref_blocks.append(b)
        if self.ref_blocks:
            self.ref_line_style = _guess_ref_number_style(self.ref_blocks[0].text)

    def _infer_ref_run(self, i):
        j = i + 1
        while j < len(self.blocks):
            nb = self.blocks[j]
            if nb.kind == "heading":
                break
            if _looks_like_ref_entry(nb.text):
                nb.kind = "ref_entry"
                nb.is_ref_entry = True
                self.ref_blocks.append(nb)
            j += 1

    def _segment_sentences(self):
        for b in self.blocks:
            if b.kind in ("heading", "code"):
                continue
            b.sent_spans = T.split_sentences(b.text)

    def _scan_markers(self):
        self.markers = []
        for b in self.blocks:
            if b.kind in ("heading", "code"):
                continue
            if b.is_ref_entry:
                continue
            b.markers = scan_markers(b.text, b.bid)
            for m in b.markers:
                m.sentence_id = T.sentence_of(b.sent_spans, m.start) if b.sent_spans else 0
                m.section = b.section
                m.abs_start = b.start + m.start
                m.abs_end = b.start + m.end
            self.markers.extend(b.markers)

    # -- queries -----------------------------------------------------------
    def block(self, bid):
        for b in self.blocks:
            if b.bid == bid:
                return b
        return None

    def sentence_text(self, marker):
        b = self.block(marker.block_id)
        if not b or not b.sent_spans:
            return b.text if b else ""
        i = min(marker.sentence_id, len(b.sent_spans) - 1)
        s, e = b.sent_spans[i]
        return b.text[s:e]

    def sentence_span(self, marker):
        b = self.block(marker.block_id)
        if not b or not b.sent_spans:
            return (b.start, b.end) if b else (0, 0)
        i = min(marker.sentence_id, len(b.sent_spans) - 1)
        s, e = b.sent_spans[i]
        return (b.start + s, b.start + e)

    def prose_blocks(self):
        return [b for b in self.blocks if b.kind not in ("heading", "code")]

    def apply(self, replacements):
        """Splice ``[(start, end, new_text)]`` into the source, right to left."""
        out = self.text
        for start, end, new in sorted(replacements, key=lambda r: -r[0]):
            out = out[:start] + new + out[end:]
        return out

    def stats(self):
        return {
            "format": self.fmt, "chars": len(self.text),
            "blocks": len(self.blocks), "headings": sum(1 for b in self.blocks if b.kind == "heading"),
            "paragraphs": sum(1 for b in self.blocks if b.kind == "paragraph"),
            "sentences": sum(len(b.sent_spans) for b in self.blocks),
            "markers": len(self.markers),
            "reference_entries": len(self.ref_blocks),
            "sections": sorted({b.section for b in self.blocks if b.section}),
            "pages": self.pages,
        }


# ---------------------------------------------------------------- blocks ------

def _split_blocks(text, fmt):
    if fmt == "tex":
        return _split_tex(text)
    return _split_lines(text)


def _split_lines(text):
    """Split into blocks whose ``text`` is an exact slice of the source.

    That equality is what makes the whole audit trail work: a marker offset
    inside ``block.text`` plus ``block.start`` *is* the offset in the file, so a
    splice cannot land in the wrong place.
    """
    blocks = []
    bid = 0
    pos = 0
    for chunk in re.split(r"(\n\s*\n)", text):
        if not chunk:
            continue
        if re.fullmatch(r"\n\s*\n", chunk):
            pos += len(chunk)
            continue
        chunk_start = pos
        pos += len(chunk)
        if not chunk.strip():
            continue
        lead = len(chunk) - len(chunk.lstrip())
        body = chunk.rstrip()
        start = chunk_start + lead
        end = chunk_start + len(body)
        if end <= start:
            continue
        raw = text[start:end]
        line_no = text.count("\n", 0, start) + 1
        m = HEADING_RE.match(raw)
        if m:
            bid += 1
            gstart = start + m.start(2)
            blocks.append(Block("b%03d" % bid, "heading", m.group(2).strip(),
                                start + m.start(2), start + m.start(2) + len(m.group(2).strip()),
                                level=len(m.group(1)), line=line_no))
            continue
        lines = raw.split("\n")
        if len(lines) > 1 and all(re.match(r"^\s*(?:[-*+\u2022]|\d+[.)])\s+", ln) for ln in lines if ln.strip()):
            off = start
            for ln in lines:
                if not ln.strip():
                    off += len(ln) + 1
                    continue
                mm = re.match(r"^(\s*(?:[-*+\u2022]|\d+[.)])\s+)(.*)$", ln)
                bid += 1
                kind = "caption" if CAPTION_RE.match(mm.group(2)) else "list_item"
                s2 = off + len(mm.group(1))
                e2 = off + len(ln.rstrip())
                blocks.append(Block("b%03d" % bid, kind, text[s2:e2], s2, max(s2, e2), line=line_no))
                off += len(ln) + 1
            continue
        kind = "caption" if CAPTION_RE.match(raw.strip()) else "paragraph"
        bid += 1
        blocks.append(Block("b%03d" % bid, kind, raw, start, end, line=line_no))
    return blocks


def _split_tex(text):
    """LaTeX: paragraphs, section headings and \\bibitem entries as blocks.

    Line-oriented on purpose.  A .tex manuscript often has no blank line between
    paragraphs, and the bibliography region must not swallow the prose in front of
    it -- both are the default in hand-written LaTeX.
    """
    blocks = []
    bid = 0
    lines = text.split("\n")
    offsets = []
    o = 0
    for ln in lines:
        offsets.append(o)
        o += len(ln) + 1

    def emit(kind, start, end, level=0, body=None):
        nonlocal bid
        if end <= start:
            return
        seg = text[start:end] if body is None else body
        if not seg.strip():
            return
        bid += 1
        blocks.append(Block("b%03d" % bid, kind, seg, start, end, level=level))

    in_bib = False
    cur = None   # dict(kind, start, end, level)

    def flush():
        nonlocal cur
        if cur is not None:
            emit(cur["kind"], cur["start"], cur["end"], cur.get("level", 0))
            cur = None

    for i, ln in enumerate(lines):
        s, e = offsets[i], offsets[i] + len(ln)
        stripped = ln.strip()
        if not stripped:
            flush()
            continue
        if stripped.startswith("\\begin{thebibliography}"):
            flush()
            in_bib = True
            continue
        if stripped.startswith("\\end{thebibliography}"):
            flush()
            in_bib = False
            continue
        if in_bib:
            if stripped.startswith("\\bibitem"):
                flush()
                cur = {"kind": "tex_bib", "start": s, "end": e}
            elif cur is not None:
                cur["end"] = e
            else:
                cur = {"kind": "tex_bib", "start": s, "end": e}
            continue
        sec = TEX_SECTION_RE.match(ln)
        if sec:
            flush()
            lvl = 1 + (1 if stripped.startswith("\\sub") else 0)
            emit("heading", s + sec.start(1), s + sec.start(1) + len(sec.group(1)), level=lvl,
                 body=sec.group(1).strip())
            continue
        if cur is not None and cur["kind"] != "heading":
            cur["end"] = e
        else:
            flush()
            cur = {"kind": "paragraph", "start": s, "end": e}
    flush()
    return blocks


def _clean_heading(s):
    s = (s or "").strip()
    s = re.sub(r"^[#\s]*", "", s)
    s = re.sub(r"^\d+(\.\d+)*[.)]?\s*", "", s)
    s = s.replace("\\", "").strip(" :：.。")
    return s.lower()


def _is_ref_heading(name):
    if not name:
        return False
    n = name.strip().lower()
    if n in REF_HEADINGS:
        return True
    return any(n == h or n.startswith(h + " ") for h in REF_HEADINGS)


def _looks_like_ref_entry(text):
    t = (text or "").strip()
    if not t:
        return False
    if re.match(r"^\[\d{1,3}\]\s*\S", t):
        return True
    if re.match(r"^\d{1,3}[.)]\s+[A-Z\u4e00-\u9fff]", t) and len(t) > 40:
        # '12. Smith J. Title...' -- a numbered entry, not a manuscript sentence
        return bool(re.search(r"(?:19|20)\d{2}", t)) and t.count(".") >= 2
    if re.match(r"^\\bibitem", t):
        return True
    return False


def _guess_ref_number_style(text):
    if re.match(r"^\s*\[\d+\]", text):
        return "bracket"
    if re.match(r"^\s*\d+[.)]", text):
        return "dot"
    return "none"


# --------------------------------------------------------------- markers -----

NUM_LIST = r"\d{1,4}(?:\s*[-\u2013\u2014,;\uff0c\uff1b]\s*\d{1,4})*"

PATTERNS = [
    ("cite_command", re.compile(
        r"\\(?:[A-Za-z]*cite[A-Za-z]*)\*?(?:\s*\[[^\]]*\]){0,2}\s*\{[^{}]*\}")),
    ("pandoc", re.compile(r"\[(?:-?@[\w:.+#/\-]+(?:,\s*[^\];]+)?)(?:;\s*-?@[^\]]+)*\]")),
    ("narrative_numeric", re.compile(r"(\u6587\u732e|\u89c1\u6587\u732e|\u53c2\u89c1)\s*[\[\uff3b](" + NUM_LIST + r")[\]\uff3d]")),
    ("numeric", re.compile(r"[\[\uff3b]\s*(" + NUM_LIST + r")\s*[\]\uff3d]")),
    ("superscript", re.compile(r"<sup[^>]*>\s*(" + NUM_LIST + r")\s*</sup>", re.I)),
    ("tex_super", re.compile(r"\^\{\s*(" + NUM_LIST + r")\s*\}")),
    ("unicode_super", re.compile(r"[\u00b9\u00b2\u00b3\u2070-\u2079]{1,4}")),
    ("author_year", re.compile(r"[\uff08(]\s*([^()\uff08\uff09]{2,160}?(?:(?:19|20)\d{2}[a-z]?)[^()\uff08\uff09]{0,40}?)\s*[\uff09)]")),
    ("narrative_author_year", re.compile(
        r"([A-Z][A-Za-z'\u00c0-\u024f\-]+(?:\s+(?:et\s+al\.?|and|&)\s+[A-Z][A-Za-z'\u00c0-\u024f\-]*)?)"
        r"\s*[\(\uff08]\s*((?:19|20)\d{2}[a-z]?)\s*[\)\uff09]")),
]

YEAR_RE = re.compile(r"(?:19|20)\d{2}[a-z]?")


class Marker(object):
    __slots__ = ("kind", "raw", "start", "end", "abs_start", "abs_end", "block_id",
                 "sentence_id", "section", "numbers", "keys", "names", "years",
                 "prefix", "label", "resolved", "new_text", "meta")

    def __init__(self, kind, raw, start, end, **kw):
        self.kind = kind
        self.raw = raw
        self.start = start          # offset inside the block's text
        self.end = end
        self.abs_start = start      # offset in the whole document
        self.abs_end = end
        self.block_id = kw.get("block_id", "")
        self.sentence_id = kw.get("sentence_id", 0)
        self.section = kw.get("section", "")
        self.numbers = kw.get("numbers", []) or []
        self.keys = kw.get("keys", []) or []
        self.names = kw.get("names", []) or []
        self.years = kw.get("years", []) or []
        self.prefix = kw.get("prefix", "")
        self.label = kw.get("label", "")
        self.resolved = kw.get("resolved", []) or []
        self.new_text = None
        self.meta = kw.get("meta", {})

    def to_dict(self):
        return {"kind": self.kind, "raw": self.raw, "start": self.abs_start,
                "end": self.abs_end, "local_start": self.start,
                "block_id": self.block_id, "sentence_id": self.sentence_id,
                "section": self.section, "numbers": self.numbers,
                "keys": self.keys, "names": self.names, "years": self.years,
                "prefix": self.prefix, "label": self.label,
                "resolved": self.resolved, "new_text": self.new_text}


def scan_markers(text, block_id=""):
    """Find every citation marker in a block, with spans, and classify it.

    Order matters: commands and pandoc markers are claimed first so that a
    ``\\cite{...}`` is never mistaken for two bracket citations, then numeric
    forms, then author-year forms on whatever is left.
    """
    found = []
    taken = []

    def free(s, e):
        for a, b in taken:
            if s < b and a < e:
                return False
        return True

    for kind, rx in PATTERNS:
        for m in rx.finditer(text):
            s, e = m.start(), m.end()
            if not free(s, e):
                continue
            mk = _classify(kind, m, text)
            if mk is None:
                continue
            taken.append((s, e))
            mk.block_id = block_id
            found.append(mk)
    found.sort(key=lambda x: x.start)
    return found


def _classify(kind, m, text):
    raw = m.group(0)
    if kind == "cite_command":
        keys = re.findall(r"\{([^{}]*)\}", raw)
        if not keys:
            return None
        keylist = [k.strip() for k in re.split(r"\s*,\s*", keys[0]) if k.strip()]
        return Marker(kind, raw, m.start(), m.end(), keys=keylist,
                      meta={"cmd": raw.split("{")[0]})
    if kind == "pandoc":
        keys = re.findall(r"@([\w:.+#/\-]+)", raw)
        return Marker(kind, raw, m.start(), m.end(), keys=keys)
    if kind in ("numeric", "narrative_numeric", "superscript", "tex_super"):
        body = m.group(2) if kind == "narrative_numeric" and m.lastindex and m.lastindex >= 2 else m.group(1)
        if body is None:
            body = _unicode_super_to_digits(raw) if kind == "unicode_super" else raw
        if kind == "unicode_super":
            body = _unicode_super_to_digits(raw)
        nums = parse_number_list(body)
        if not nums:
            return None
        if len(nums) > 60:
            return None
        # a numeric bracket must not be a GB/T type tag or a markdown link label
        if kind == "numeric":
            if re.fullmatch(r"\s*(?:[A-Za-z]{1,4}|[A-Za-z]/\w{1,3})\s*", body):
                return None
            after = text[m.end():m.end() + 1]
            if after == "(":
                return None
        return Marker(kind, raw, m.start(), m.end(), numbers=nums,
                      prefix=(m.group(1) if kind == "narrative_numeric" else ""),
                      meta={"body": body})
    if kind == "author_year":
        body = m.group(1)
        if not _looks_author_year(body):
            return None
        names, years = _parse_author_year(body)
        if not names or not years:
            return None
        return Marker(kind, raw, m.start(), m.end(), names=names, years=years,
                      meta={"body": body})
    if kind == "narrative_author_year":
        name, year = m.group(1), m.group(2)
        return Marker(kind, raw, m.start(), m.end(), names=[name], years=[year])
    return None


def _unicode_super_to_digits(raw):
    table = {"\u2070": "0", "\u00b9": "1", "\u00b2": "2", "\u00b3": "3", "\u2074": "4",
             "\u2075": "5", "\u2076": "6", "\u2077": "7", "\u2078": "8", "\u2079": "9"}
    return "".join(table.get(ch, ch) for ch in raw)


def parse_number_list(body):
    """'1-3, 5' -> [1,2,3,5]; '12' -> [12]; refuses absurd ranges."""
    nums = []
    for chunk in re.split(r"[,;\uff0c\uff1b]", body or ""):
        chunk = chunk.strip()
        if not chunk:
            continue
        m = re.fullmatch(r"(\d{1,4})\s*[-\u2013\u2014]\s*(\d{1,4})", chunk)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if b < a or b - a > 80:
                nums.append(a)
                continue
            nums.extend(range(a, b + 1))
            continue
        if re.fullmatch(r"\d{1,4}", chunk):
            nums.append(int(chunk))
    return sorted(set(nums))


def _looks_author_year(body):
    b = (body or "").strip()
    if not b:
        return False
    if len(b) > 170:
        return False
    if not YEAR_RE.search(b):
        return False
    if not re.search(r"[A-Za-z\u4e00-\u9fff]", b):
        return False
    # must not be a numeric list, a url, or an equation
    if re.fullmatch(r"[\d\s,\u2013\-;]+", b):
        return False
    if "http" in b.lower() or "doi.org" in b.lower():
        return False
    if re.search(r"[=<>+\u00d7\u03c0]", b):
        return False
    # a citation year is followed by nothing, or a locator, or the end of the group
    for seg in re.split(r";", b):
        ym = YEAR_RE.search(seg)
        if not ym:
            return False
        head = seg[:ym.start()]
        head = head.strip(" ,\u3001")
        if len(re.sub(r"[^A-Za-z\u4e00-\u9fff]", "", head)) < 2:
            return False
        if not _has_name_word(head):
            return False       # '(NIPS 2017)' is a venue, not an author
    return True


def _has_name_word(head):
    for tok in re.findall(u"[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f'\\-\\.]*|[\u4e00-\u9fff]{1,}", head):
        tok = tok.strip(".")
        if not tok:
            continue
        if T.has_cjk(tok):
            return True
        if tok.isupper() and len(tok) <= 6:
            continue           # an acronym: venue or method name
        if re.match(r"^[A-Z][a-z\u00c0-\u024f]", tok):
            return True
        if tok.lower() in ("et", "al", "and", "van", "von", "de", "der", "la", "le"):
            continue
    return False


def _parse_author_year(body):
    names, years = [], []
    for seg in re.split(r"[;\uff1b]", body):
        seg = seg.strip()
        ym = YEAR_RE.search(seg)
        if not ym:
            continue
        years.append(ym.group(0))
        head = seg[:ym.start()].strip(" ,\u3001")
        head = re.sub(r"(?:\u7b49|\u4eba)$", "", head).strip()
        head = re.sub(r",\s*$", "", head)
        head = re.sub(r"^(?:see|e\.g\.|cf\.|\u89c1)\s*", "", head, flags=re.I).strip()
        if head:
            names.append(head)
    return names, years


# ----------------------------------------------------------------- reading ---

def read_document(path):
    """Read a manuscript file.  Returns (text, fmt, notes, pages)."""
    ext = os.path.splitext(path)[1].lower()
    notes = []
    if ext == ".pdf":
        return _read_pdf(path, notes)
    if ext == ".docx":
        return _read_docx(path, notes)
    text, enc, note = T.read_text(path)
    if note:
        notes.append("encoding: " + note)
    fmt = {".md": "md", ".markdown": "md", ".tex": "tex", ".latex": "tex",
           ".rst": "rst", ".txt": "txt", ".csv": "txt", ".json": "txt"}.get(ext, "txt")
    return text, fmt, notes, 0


def _read_pdf(path, notes):
    try:
        from . import pdftext
    except Exception as exc:
        notes.append("pdf: bundled extractor unavailable (%s)" % exc)
        return "", "pdf", notes, 0
    try:
        import pathlib
        text, diag = pdftext.extract(pathlib.Path(path))
    except Exception as exc:
        notes.append("pdf: extraction failed (%s)" % exc)
        return "", "pdf", notes, 0
    if diag:
        for w in (diag.get("warnings") or [])[:5]:
            notes.append("pdf: %s" % w)
        if diag.get("fonts_without_tounicode"):
            notes.append("pdf: %d font(s) had no ToUnicode map; Latin text is still read, "
                         "embedded CJK subsets may be wrong" % int(diag["fonts_without_tounicode"]))
        if diag.get("encrypted"):
            notes.append("pdf: document is encrypted (empty user password)")
    fmt = "md"
    return text, fmt, notes, int(diag.get("pages", 0) or 0)


def _read_docx(path, notes):
    """Read a .docx by unzipping it: paragraphs, heading styles, tabs, breaks."""
    try:
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml").decode("utf-8", "replace")
    except Exception as exc:
        notes.append("docx: cannot read package (%s)" % exc)
        return "", "md", notes, 0
    paras = []
    for pm in re.finditer(r"<w:p\b[^>]*>(.*?)</w:p>", xml, re.S):
        body = pm.group(1)
        style = ""
        sm = re.search(r'<w:pStyle\s+w:val="([^"]+)"', body)
        if sm:
            style = sm.group(1)
        texts = []
        for tm in re.finditer(r"<w:t\b[^>]*>(.*?)</w:t>|<w:tab/>|<w:br/>", body, re.S):
            if tm.group(0).startswith("<w:tab"):
                texts.append("\t")
            elif tm.group(0).startswith("<w:br"):
                texts.append("\n")
            else:
                texts.append(_unescape_xml(tm.group(1)))
        line = "".join(texts).strip()
        if not line:
            continue
        if style.lower().startswith("heading") or re.match(r"^(?:\d+(?:\.\d+)*)\s+\S", line) and len(line) < 90:
            lvl = 1
            dm = re.search(r"(\d+)", style)
            if dm:
                lvl = max(1, min(6, int(dm.group(1))))
            paras.append("#" * lvl + " " + line)
        else:
            paras.append(line)
    text = "\n\n".join(paras)
    notes.append("docx: %d paragraphs read via zipfile/XML" % len(paras))
    return text, "md", notes, 0


def _unescape_xml(s):
    s = s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
    s = s.replace("&apos;", "'").replace("&amp;", "&")
    return s


# ------------------------------------------------------------------ captions --

def is_caption(block):
    return block.kind == "caption" or bool(CAPTION_RE.match((block.text or "")[:60]))

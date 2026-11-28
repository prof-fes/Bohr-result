"""Parse a *typed* reference list back into records.

Cases rarely hand over a clean .bib.  Often the only bibliography is the list at
the end of the manuscript: GB/T 7714 numbered entries, an APA list, an IEEE list,
a Vancouver list, or a CNKI export.  This module turns those strings back into
records so the same renumbering, deduplication and reformatting pipeline can work.

It is also the second half of a round-trip check: ``style.render`` writes an
entry, this parser reads it back, and ``verify`` compares the fields.  A format
conversion that loses the DOI or the page range therefore fails a real test
instead of looking plausible.

Fidelity is stated, not assumed: every record carries ``parse_quality``
(``full`` / ``partial`` / ``failed``) and the problems are returned.
"""
import re

from . import record as R
from . import textutil as T

# --------------------------------------------------------------- detection ---

GBT_TAG_RE = re.compile(r"\[(J|M|C|D|R|S|P|N|G|Z|A|DB|CP|EB|C/OL|M/OL|J/OL|DB/OL|EB/OL|CP/DK|D/OL|R/OL)\]")
NUMBER_PREFIX_RE = re.compile(r"^\s*(?:\[\s*(\d+)\s*\]|(\d+)\s*[.)])\s*")


def detect_style(entries):
    """Guess the style of a reference list from its own text."""
    joined = "\n".join(entries[:80])
    hits = {"gbt": 0, "ieee": 0, "vancouver": 0, "apa": 0}
    hits["gbt"] += len(GBT_TAG_RE.findall(joined))
    hits["ieee"] += len(re.findall(r"vol\.\s*\d+", joined)) + len(re.findall(r'[“"]', joined)) // 2
    hits["vancouver"] += len(re.findall(r"\d{4};\s*\d+\s*\(\s*\d+\s*\)\s*:", joined))
    hits["apa"] += len(re.findall(r"\(\s*\d{4}[a-z]?\s*\)\.", joined))
    hits["apa"] += len(re.findall(r"https?://doi\.org/", joined))
    best = max(hits.items(), key=lambda kv: kv[1])
    if best[1] == 0:
        return "unknown"
    return best[0]


def parse_entries(entries, source_file="", source_format="reference-list", style=None):
    """Parse a list of entry strings.  Returns (records, problems, style)."""
    style = style or detect_style(entries)
    records = []
    problems = []
    for i, raw in enumerate(entries, 1):
        if not raw or not raw.strip():
            continue
        text = re.sub(r"\s+", " ", raw.strip())
        parser = {
            "gbt": _parse_gbt, "ieee": _parse_ieee,
            "vancouver": _parse_vancouver, "apa": _parse_apa,
        }.get(style)
        rec = None
        if parser is not None:
            rec, probs = parser(text)
        else:
            rec, probs = _parse_generic(text)
        if rec is None:
            problems.append({"kind": "unparsed_entry", "index": i, "text": text[:160]})
            rec = R.Record(key="", type="other", title=text, notes=["unparsed"])
            rec.parse_quality = "failed"
        rec.source_file = source_file
        rec.source_format = source_format
        rec.source_index = i
        rec.raw = raw.strip()
        if not getattr(rec, "parse_quality", None):
            rec.parse_quality = "full" if (rec.title and rec.authors) else "partial"
        rec.uid = "%s:%d" % (source_format, i)
        if rec.parse_quality != "full":
            problems.append({"kind": "partial_parse", "index": i,
                             "missing": _missing_of(rec), "text": text[:120]})
        records.append(rec)
    return records, problems, style


def split_entries_from_text(text, line_fallback=True):
    """Split a pasted reference list into entries.

    Handles ``[1] ... [2] ...`` on one line, ``[1]`` at line starts, and -- when
    ``line_fallback`` is on -- un-numbered lists where each non-empty line is one
    entry.  Turn the fallback off when the caller already knows each block is one
    entry, or PDF line breaks will shred a single reference into five.
    """
    lines = [ln.rstrip() for ln in text.splitlines()]
    entries = []
    cur = []
    numbered = NUMBER_PREFIX_RE.match
    has_numbered = sum(1 for ln in lines if numbered(ln)) >= max(2, len(lines) // 4)
    for ln in lines:
        if not ln.strip():
            if cur:
                entries.append(" ".join(cur))
                cur = []
            continue
        if numbered(ln):
            if cur:
                entries.append(" ".join(cur))
            cur = [ln.strip()]
        else:
            if cur:
                cur.append(ln.strip())
            else:
                cur = [ln.strip()]
    if cur:
        entries.append(" ".join(cur))
    if not line_fallback and not has_numbered:
        entries = [" ".join(e for e in entries if e.strip())]
    if not has_numbered and len(entries) == 1 and len(text) > 400:
        # a single paragraph with several [n] markers
        parts = re.split(r"(?=(?:^|\s)\[\d{1,3}\])", " ".join(entries))
        entries = [p.strip() for p in parts if p.strip()]
    out = []
    for e in entries:
        m = NUMBER_PREFIX_RE.match(e)
        if m:
            e = e[m.end():]
        out.append(e.strip())
    return [e for e in out if e]


def _missing_of(rec):
    miss = []
    for f in ("title", "authors", "container", "year", "pages", "doi"):
        v = getattr(rec, f, None)
        if not v:
            miss.append(f)
    return miss


# ------------------------------------------------------------- author split ---

SEGMENT_RE = re.compile(r"(?<![A-Z])\.\s+")     # a full stop that is not an initial
ARXIV_LIKE_RE = re.compile(r"(?:arXiv[:\s]*|abs/|CoRR,?\s*abs/|arxiv\.org/abs/)(\d{4}\.\d{4,5})", re.I)


def _segments(text):
    """Split an un-formatted entry on sentence dots, keeping 'Yann N. Dauphin' whole."""
    return [s.strip() for s in SEGMENT_RE.split(text) if s.strip()]


LOOSE_SEGMENT_RE = re.compile(r"\.\s*(?=[A-Z\u4e00-\u9fff]|arXiv|CoRR|Proc|In\b|http)", re.I)


def _segments_loose(text):
    """Split on any dot that starts a new capitalised run ('learning.arXiv')."""
    return [s.strip() for s in LOOSE_SEGMENT_RE.split(text or "") if s.strip()]


VENUE_TAIL_RE = re.compile(
    r"[,;]?\s*(?P<year>(?:18|19|20)\d{2})"
    r"(?:\s*[,;]\s*(?P<vol>\d{1,5})\s*(?:\((?P<iss>[^)]{1,12})\))?)?"
    r"(?:\s*:\s*(?P<pages>[A-Za-z]?\d+\s*[-\u2013]\s*[A-Za-z]?\d+|[A-Za-z]?\d+))?"
    r"\s*\.?\s*$")


VENUE_TAIL_RE2 = re.compile(
    r"[,;]?\s*(?P<vol>\d{1,5})\s*(?:\((?P<iss>[^)]{1,12})\))?"
    r"\s*:\s*(?P<pages>[A-Za-z]?\d+\s*[-\u2013]\s*[A-Za-z]?\d+|[A-Za-z]?\d+)"
    r"\s*[,;]\s*(?P<year>(?:18|19|20)\d{2})\s*\.?\s*$")


def _strip_venue_tail(rec):
    """Move ', 1997, 9(8): 1735-1780' out of the container and into the fields."""
    cont = (rec.container or "").strip()
    if not cont:
        return
    m = VENUE_TAIL_RE.search(cont) or VENUE_TAIL_RE2.search(cont)
    if not m:
        return
    head = cont[:m.start()].strip().strip(",;. ")
    if not head:
        return
    if not rec.year and m.group("year"):
        rec.year = int(m.group("year"))
    if not rec.volume and m.group("vol"):
        rec.volume = m.group("vol")
    if not rec.issue and m.group("iss"):
        rec.issue = m.group("iss").strip()
    if not rec.pages and m.group("pages"):
        rec.pages = T.norm_pages(m.group("pages"))
    rec.container = head


def parse_authors_gbt(s):
    """Authors in GB/T order: ``VASWANI A, SHAZEER N, 张三, 等.``

    Also accepts the English list form ``A. Vaswani, N. Shazeer, and N. Parmar``
    that un-formatted PDF bibliographies produce.
    """
    if not s:
        return []
    s = s.strip().rstrip(".").strip()
    s = re.sub(r"[,，\s]*(?:等|et\s+al)\.?$", "", s, flags=re.I).strip()
    s = re.sub(r",\s+and\s+", ", ", s)
    s = re.sub(r"\s+and\s+", ", ", s)
    parts = _split_top_level(s, ",，;；")
    out = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        a = _author_gbt_one(p)
        if a is not None and (a.family or a.literal):
            out.append(a)
    return out


def authors_truncated(s):
    """Did the source admit its author list was cut ('et al.', '等')?

    A rendered entry that stops at three authors is usually a truncation, not a
    three-author paper.  Forgetting that turns a truncated list into an apparently
    complete one, which is exactly the kind of quiet metadata corruption this skill
    is supposed to prevent.
    """
    return bool(re.search(r"[,，\s]*(?:等|et\s+al)\.?", s or "", re.I))


def _author_gbt_one(p):
    if T.has_cjk(p):
        return R.Author.parse(p)
    if "," in p and p.count(",") == 1:
        left, right = [x.strip() for x in p.split(",", 1)]
        if re.fullmatch(r"[A-Z][A-Za-z.\- ]{0,12}", right) and not _is_surname_word(right):
            return R.Author(family=left, given=right)
    toks = p.split()
    # GB/T writes 'SURNAME I I' -- consume every trailing initial
    idx = len(toks)
    while idx > 1 and re.fullmatch(r"[A-Z]{1,3}\.?|(?:[A-Z]\.){1,3}", toks[idx - 1]):
        idx -= 1
    if idx < len(toks) and idx >= 1:
        family = " ".join(toks[:idx])
        given = " ".join(toks[idx:])
        if family:
            return R.Author(family=family, given=given)
    return R.Author.parse(p)


def _is_surname_word(s):
    return bool(re.fullmatch(r"[A-Z][a-z]{2,}", s or ""))


def parse_authors_apa(s):
    """``Devlin, J., Chang, M.-W., & Toutanova, K.``"""
    if not s:
        return []
    s = s.strip().rstrip(".").strip()
    s = re.sub(r"^&?\s*", "", s)
    parts = _split_top_level(s, ";")
    out = []
    for chunk in parts:
        chunk = chunk.strip()
        if not chunk:
            continue
        # each name: Surname, Initials[, Initials]
        for name in re.split(r"(?<=[A-Z]\.),\s(?![A-Z]\.)|,\s*&\s*|,\s*(?=[A-Z][^,]*,\s*[A-Z]\.)", chunk):
            name = name.strip().strip(",").strip()
            if not name:
                continue
            name = re.sub(r"^&\s*", "", name)
            a = _author_apa_one(name)
            if a is not None and (a.family or a.literal):
                out.append(a)
    return _dedupe_authors(out)


def _author_apa_one(name):
    if T.has_cjk(name):
        return R.Author.parse(name)
    m = re.match(r"^(?P<fam>[^,]+),\s*(?P<giv>(?:[A-Z]\.(?:\s*-\s*[A-Z]\.)?\s*,?\s*)+)$", name.strip())
    if m:
        return R.Author(family=m.group("fam").strip(), given=m.group("giv").strip().strip(","))
    if re.fullmatch(r"([A-Z][\w'\-]+)(\s+[A-Z][\w'\-]+)+", name.strip()):
        return R.Author.parse(name)
    return R.Author.parse(name)


def parse_authors_ieee(s):
    """``A. Vaswani, N. Shazeer, and N. Parmar``"""
    if not s:
        return []
    s = re.sub(r"\s+and\s+", ", ", s, flags=re.I)
    out = []
    for p in _split_top_level(s, ",;"):
        p = p.strip().strip(".")
        if not p:
            continue
        if T.has_cjk(p):
            out.append(R.Author.parse(p))
            continue
        m = re.match(r"^((?:[A-Z]\.\s*)+)([A-Z][\w'\-]*(?:\s+[A-Z][\w'\-]*)*)$", p)
        if m:
            out.append(R.Author(family=m.group(2).strip(), given=m.group(1).strip()))
        else:
            out.append(R.Author.parse(p))
    return _dedupe_authors(out)


def parse_authors_vancouver(s):
    """``Vaswani A, Shazeer N, Parmar N`` -- same surface as GB/T, no periods."""
    return parse_authors_gbt(s)


def _dedupe_authors(authors):
    seen = set()
    out = []
    for a in authors:
        k = (T.norm_key(a.family), T.norm_key(a.given), T.norm_key(a.literal))
        if k in seen:
            continue
        seen.add(k)
        out.append(a)
    return out


def _split_top_level(s, seps):
    """Split on separators that are not inside brackets."""
    out = []
    depth = 0
    cur = []
    for ch in s:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        if ch in seps and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return [x for x in out if x.strip()]


# ------------------------------------------------------------ GB/T 7714 -------

def _parse_gbt(text):
    rec = R.Record(key="", type="other")
    problems = []
    text = NUMBER_PREFIX_RE.sub("", text).strip()
    tags = list(GBT_TAG_RE.finditer(text))
    if not tags:
        return _parse_generic(text)
    tag = tags[0]
    marker = tag.group(1)
    rec.type = R.GBT_TYPES.get(marker, "other")
    head = text[:tag.start()].strip()
    tail = text[tag.end():].strip()
    authors, title = _split_authors_title_gbt(head)
    rec.authors = authors
    if authors_truncated(head):
        rec.extra['authors_truncated'] = True
    rec.title = T.latex_to_text(title).strip(" .")
    if not rec.title:
        rec.parse_quality = "failed"
    body = tail
    doi = T.clean_doi(body)
    if doi:
        rec.doi = doi
        body = re.sub(r"(?:DOI[:：]?\s*)?10\.\d{4,9}/\S+", "", body, flags=re.I)
    um = re.search(r"https?://\S+", body)
    if um:
        rec.url = um.group(0).rstrip(".")
        body = body.replace(um.group(0), "")
    body = body.strip()
    if body.startswith("//"):
        body = body[2:].strip()
    elif body.startswith("."):
        body = body[1:].strip()
    elif body.startswith(","):
        body = body[1:].strip()
    _gbt_publication(rec, body)
    rec.raw_fields = {"gbt": text}
    if not rec.year:
        m = re.search(r"[\(\uff08]\s*((?:19|20)\d{2})", body)
        if m:
            rec.year = int(m.group(1))
    if not (rec.authors and rec.title) and rec.parse_quality != "failed":
        rec.parse_quality = "partial"
    return rec, problems


def _gbt_publication(rec, body):
    """Split the part after the type tag into container / place / publisher / year / pages.

    GB/T puts the year after the container, and the year may also appear *inside*
    a conference name ("2016 IEEE CVPR"), so the publication year is taken to be
    the **last** year in the string -- that is the one followed by volume and
    pages.
    """
    years = [m for m in _year_matches(body) if not _is_page_number(body, m)]
    if not years:
        return
    ym = years[-1]
    before = body[:ym.start()]
    after = body[ym.end():]
    rec.year = int(ym.group(1))
    # pages: ': 770-778' or ', 770-778'
    pm = re.search(r"[:：]\s*([A-Za-z]?\d+\s*[-\u2013]\s*[A-Za-z]?\d+|[A-Za-z]?\d+)\s*\.?\s*$", after)
    if pm:
        rec.pages = T.norm_pages(pm.group(1))
        after_pages = after[:pm.start()]
    else:
        after_pages = after
    if rec.type in ("article", "magazine", "newspaper"):
        vm = re.match(r"^[\s,，]*(\d{1,5})\s*(?:[\(\uff08]\s*([^)\uff09]+)\s*[\)\uff09])?", after_pages)
        if vm:
            rec.volume = vm.group(1)
            rec.issue = (vm.group(2) or "").strip() or None
        if not rec.pages:
            pm2 = re.search(r"(\d+\s*[-\u2013]\s*\d+)", after_pages)
            if pm2:
                rec.pages = T.norm_pages(pm2.group(1))
        cont = before.strip().strip(",.;:：，。 ").strip()
        if cont:
            rec.container = T.latex_to_text(cont)
        return
    # books / theses / reports / conference papers: split off 'place: publisher'
    core = before.rstrip().rstrip(",.;:：，。 ").strip()
    loc = pub = ""
    m = re.search(r"([^.;:：]+?)\s*[:：]\s*([^.;:：]+)$", core)
    if m and rec.type in ("book", "thesis", "report", "standard", "chapter"):
        loc = m.group(1).strip()
        pub = m.group(2).strip()
        core = core[:m.start()].rstrip().rstrip(",.;:：，。 ").strip()
    elif rec.type in ("conference", "chapter"):
        parts = re.split(r"\.\s+", core)
        if len(parts) >= 2 and len(parts[-1]) <= 80 and "//" not in parts[-1]:
            tail = parts[-1]
            if re.search(r"[:：]", tail):
                l2, _, p2 = tail.partition(":")
                loc, pub = l2.strip(), p2.strip()
            else:
                pub = tail.strip()
            core = ". ".join(parts[:-1]).strip()
    if core:
        rec.container = T.latex_to_text(core)
    if loc:
        rec.place = T.latex_to_text(loc)
    if pub:
        p = T.latex_to_text(pub)
        if rec.type == "thesis":
            rec.school = p
        elif rec.type == "report":
            rec.institution = p
        else:
            rec.publisher = p
    if rec.type in ("book", "chapter", "thesis", "report") and not rec.pages:
        pm3 = re.search(r"[:：]\s*([A-Za-z]?\d+\s*[-\u2013]\s*[A-Za-z]?\d+|\d+)\s*\.?\s*$", body)
        if pm3:
            rec.pages = T.norm_pages(pm3.group(1))


def _is_page_number(body, m):
    """'1735-1780' must not be read as the year 1735."""
    nxt = body[m.end():m.end() + 1]
    prev = body[m.start() - 1:m.start()]
    if nxt in ("-", "\u2013", "\u2014"):
        return True
    if prev in (":", "\uff1a", "(", "\uff08", "-", "\u2013"):
        return True
    return False


def _best_author_split(head, must_end_before=None):
    """Find where a name list ends and the title begins, in either author order.

    ``Hochreiter S, Schmidhuber J. Long short-term memory`` and
    ``Yann N. Dauphin. Convolutional sequence to sequence learning`` both put a
    period inside the author block, and the difference between an initial
    (``J.``) and a surname (``Dauphin.``) is only resolvable from the title that
    follows.  So every period is tried, scored on how much of the left side looks
    like a name list, and penalised when the right side still starts with a
    single capitalised word + period -- which is a name, not a title.
    """
    head = (head or "").strip()
    if not head:
        return [], ""
    limit = len(head) if must_end_before is None else must_end_before
    cands = []
    for m in re.finditer(r"\.\s+", head[:limit]):
        left, right = head[:m.start()].strip(), head[m.end():].strip(" .")
        if not right:
            continue
        authors = parse_authors_gbt(left)
        if not authors:
            continue
        parts = [p.strip() for p in re.split(r"[,，;；]|\s+and\s+|\s+&\s+", left) if p.strip()]
        parts = [re.sub(r"[,，\s]*(?:等|et\s+al)\.?$", "", p, flags=re.I).strip() for p in parts]
        good = sum(1 for p in parts if p and (T.has_cjk(p) and 2 <= len(p.replace(" ", "")) <= 12
                                              or NAME_TOKEN_RE.match(p)))
        score = good / float(max(1, len(parts)))
        penalty = 0.0
        if re.match(r"^[A-Z][a-z\u00c0-\u024f]+\s*[.,]", right):
            penalty = 0.6      # right side still looks like 'Surname.'
        if re.match(r"^[a-z]", right):
            penalty += 0.6     # a title does not start lowercase
        cands.append({
            "authors": authors, "title": right, "score": round(score - penalty, 3),
            "parts": len(parts), "pos": m.start(),
        })
    if not cands:
        return [], head
    best = sorted(cands, key=lambda c: (-c["score"], -c["parts"], c["pos"]))[0]
    if best["score"] <= 0:
        return [], head
    return best["authors"], best["title"]


def _split_authors_title_gbt(head):
    """Find where the author list ends and the title begins (GB/T).

    GB/T puts a period between them, but titles contain periods too, so the split
    point is the best-scoring one whose left side parses as a name list.
    """
    head = head.strip()
    if not head:
        return [], ""
    return _best_author_split(head)


NAME_TOKEN_RE = re.compile(r"^[A-Z\u00c0-\u024f][\w'\-\u00c0-\u024f]*(?:\s+[A-Z\u00c0-\u024f][\w'\-.\u00c0-\u024f]*){0,4}$")


def _looks_like_author_list(left, authors):
    if not authors:
        return False
    parts = [p.strip() for p in re.split(r"[,，;；]|\s+and\s+|\s+&\s+", left) if p.strip()]
    parts = [re.sub(r"[,，\s]*(?:等|et\s+al)\.?$", "", p, flags=re.I).strip() for p in parts]
    ok = 0
    total = 0
    for p in parts:
        if not p:
            continue
        total += 1
        if T.has_cjk(p):
            core = p.replace(" ", "")
            if 2 <= len(core) <= 12:
                ok += 1
            continue
        if NAME_TOKEN_RE.match(p) and len(p.split()) <= 5:
            ok += 1
    return total > 0 and ok >= max(1, int(total * 0.8))


# ------------------------------------------------------------------ IEEE -----

def _parse_ieee(text):
    rec = R.Record(key="", type="other")
    problems = []
    t = NUMBER_PREFIX_RE.sub("", text).strip()
    m = re.search(r'[“"](.+?)[”"]', t)
    if m:
        rec.title = T.latex_to_text(m.group(1)).strip(" .,;:")
        auth = t[:m.start()].strip().strip(",")
        rec.authors = parse_authors_ieee(auth)
        if authors_truncated(auth):
            rec.extra['authors_truncated'] = True
        rest = t[m.end():].strip().strip(",").strip()
    else:
        rec, problems = _parse_generic(text)
        return rec, problems
    cont = rest
    cont = re.sub(r"\bvol\.\s*(\d+)", lambda mm: " vol " + mm.group(1), cont)
    vm = re.search(r"\bvol\.?\s*(\d+)", rest)
    if vm:
        rec.volume = vm.group(1)
    nm = re.search(r"\bno\.?\s*([\w\-]+)", rest)
    if nm:
        rec.issue = nm.group(1)
    pm = re.search(r"\bpp?\.?\s*([A-Za-z]?\d+\s*[-–]\s*[A-Za-z]?\d+)", rest)
    if pm:
        rec.pages = T.norm_pages(pm.group(1))
    ym = re.search(r"(1[6-9]\d{2}|20\d{2})", rest)
    if ym:
        rec.year = int(ym.group(1))
    dm = re.search(r"doi:\s*(10\.\d{4,9}/\S+)", rest, re.I)
    if dm:
        rec.doi = T.clean_doi(dm.group(1))
    # container: text between title and the first 'vol.'/'pp.'/'year'
    cend = len(cont)
    for pat in (r"\bvol\.", r"\bno\.", r"\bpp?\.", r"\b(1[6-9]\d{2}|20\d{2})\b"):
        mm2 = re.search(pat, cont)
        if mm2:
            cend = min(cend, mm2.start())
    container = cont[:cend].strip().strip(",").strip()
    container = re.sub(r"^in\s+", "", container, flags=re.I)
    if container:
        rec.container = T.latex_to_text(container)
    if rec.container and rec.container.lower().startswith(("proc", "proceedings", "conf")):
        rec.type = "conference"
    else:
        rec.type = "article"
    rec.parse_quality = "full" if (rec.authors and rec.year) else "partial"
    return rec, problems


# ------------------------------------------------------------- Vancouver -----

def _parse_vancouver(text):
    rec, problems = _parse_generic(text)
    rec.type = "article"
    m = re.search(r"\.?\s*(1[6-9]\d{2})\s*;\s*(\d+)\s*(?:\(\s*([^)]+)\s*\))?\s*:\s*([A-Za-z]?\d+\s*[-–]\s*[A-Za-z]?\d+|\d+)", text)
    if m:
        rec.year = int(m.group(1))
        rec.volume = m.group(2)
        rec.issue = (m.group(3) or "").strip() or None
        rec.pages = T.norm_pages(m.group(4))
        head = text[:m.start()].strip().rstrip(".")
        auth, title, container = _vancouver_head(head)
        if auth:
            rec.authors = auth
        if title:
            rec.title = T.latex_to_text(title)
        if container:
            rec.container = T.latex_to_text(container)
        rec.parse_quality = "full" if (rec.authors and rec.title) else "partial"
    return rec, problems


def _vancouver_head(head):
    head = NUMBER_PREFIX_RE.sub("", head).strip()
    m = re.search(r"\.\s+", head)
    if not m:
        return [], head, ""
    auth = parse_authors_vancouver(head[:m.start()])
    rest = head[m.end():]
    # title ends at the last '. ' before the journal; approximate with the first
    parts = [p.strip() for p in rest.split(". ") if p.strip()]
    if len(parts) >= 2:
        return auth, parts[0], parts[-1]
    return auth, rest.strip(" ."), ""


# ------------------------------------------------------------------- APA -----

APA_HEAD_RE = re.compile(r"^(?P<auth>.+?)\s*\((?P<year>\d{4})(?P<suffix>[a-z]?)\)\.\s*(?P<tail>.+)$", re.S)


def _parse_apa(text):
    rec = R.Record(key="", type="other")
    problems = []
    t = NUMBER_PREFIX_RE.sub("", text).strip()
    m = APA_HEAD_RE.match(t)
    if not m:
        return _parse_generic(text)
    rec.authors = parse_authors_apa(m.group("auth"))
    rec.year = int(m.group("year"))
    tail = m.group("tail").strip()
    doi = T.clean_doi(tail)
    if doi:
        rec.doi = doi
        tail = re.sub(r"https?://(?:dx\.)?doi\.org/\S+", "", tail).strip()
    um = re.search(r"https?://\S+", tail)
    if um and not rec.doi:
        rec.url = um.group(0)
        tail = tail.replace(um.group(0), "").strip()
    # 'Title. Container, 12(3), 45-67.' or 'Title. Publisher.' (book)
    vm = re.search(r",\s*(\d+)\s*(?:\(\s*([^)]+)\s*\))?\s*,\s*([A-Za-z]?\d+\s*[-–]\s*[A-Za-z]?\d+|\d+)\s*\.?\s*$", tail)
    if vm:
        rec.volume = vm.group(1)
        rec.issue = (vm.group(2) or "").strip() or None
        rec.pages = T.norm_pages(vm.group(3))
        head = tail[:vm.start()].rstrip(" .")
        parts = [p.strip() for p in head.split(". ") if p.strip()]
        if len(parts) >= 2:
            rec.title = T.latex_to_text(parts[0])
            rec.container = T.latex_to_text(parts[-1])
        else:
            rec.title = T.latex_to_text(head)
        rec.type = "article"
    else:
        parts = [p.strip() for p in tail.split(". ") if p.strip()]
        rec.title = T.latex_to_text(parts[0] if parts else tail)
        if len(parts) >= 2:
            rec.container = T.latex_to_text(parts[1])
        rec.type = "book" if not rec.container else "other"
    rec.parse_quality = "full" if (rec.title and rec.authors) else "partial"
    return rec, problems


# --------------------------------------------------------------- generic -----

YEAR_RE = re.compile(r"(?<!\d)(1[6-9]\d{2}|20\d{2})(?!\d)")


def _year_matches(text):
    """Year-looking four-digit numbers that are not part of an identifier.

    ``CoRR, abs/1703.03906`` and ``doi:10.1145/3292500`` carry four-digit runs that
    a naive pattern reads as a publication year -- and because the URL usually
    comes *after* the real year, "take the last year" then picks the identifier.
    A genuine year is neither preceded by an identifier separator nor followed by
    a dot and more digits.
    """
    out = []
    for m in re.finditer(r"(?<!\d)(1[5-9]\d{2}|20\d{2})(?!\d)", text or ""):
        before = text[m.start() - 1] if m.start() else ""
        after = text[m.end():m.end() + 1]
        if before in "/.-_:":
            continue
        if after == "." and (text[m.end() + 1:m.end() + 2] or "").isdigit():
            continue
        out.append(m)
    return out


def _parse_generic(text):
    """Last resort: pull what regexes can, never pretend the rest is known.

    Covers the un-tagged author-year lists that NeurIPS/ICLR PDFs produce:
    ``Authors. Title. In Proc. X, pages 770-778, 2016.``
    """
    problems = []
    t = NUMBER_PREFIX_RE.sub("", text).strip()
    rec = R.Record(key="", type="other")
    doi = T.clean_doi(t)
    if doi:
        rec.doi = doi
    um = re.search(r"https?://\S+", t)
    if um and not rec.doi:
        rec.url = um.group(0).rstrip(".")
    ax = ""
    lm = ARXIV_LIKE_RE.search(t)
    if lm:
        ax = lm.group(1)
        rec.arxiv = ax
    years = [m for m in _year_matches(t) if not _is_page_number(t, m)]
    if years:
        rec.year = int(years[-1].group(1))
    pm = re.search(r"pages?\s+(\d+\s*[-\u2013]\s*\d+)", t, re.I)
    if pm:
        rec.pages = T.norm_pages(pm.group(1))
    qm = re.search(r'[\u201c"](.+?)[\u201d"]', t)
    if qm:
        rec.title = T.latex_to_text(qm.group(1)).strip(" .,;:")
    body = re.sub(r"https?://\S+", "", t)
    segs = _segments(body)
    rest = []
    if not rec.title:
        first = segs[0] if segs else ""
        authors, title = _best_author_split(body)
        if authors and title and len(title) >= 8:
            rec.authors = authors
            if authors_truncated(first):
                rec.extra["authors_truncated"] = True
            loose = _segments_loose(title)
            rec.title = T.latex_to_text(loose[0] if loose else title).strip(" .,;:")
            rest = loose[1:]
        elif segs:
            rec.title = T.latex_to_text(segs[0]).strip(" .,;:")
            rest = segs[1:]
    else:
        rest = segs
    venue = ""
    for seg in rest:
        if re.match(r"^(?:In|in)\s", seg) or re.search(r"(?:Proc|Conference|Journal|arXiv|CoRR|"
                                                       r"Transactions|Advances)", seg, re.I):
            venue = seg
            break
    if not venue and rest:
        venue = rest[0]
    if venue:
        rec.container = T.latex_to_text(venue).strip(" .,;:")
        if rec.pages:
            # the page range often appears twice: 'pages 832-841' in the venue and
            # in the pages field.  Keep one.
            rec.container = re.sub(r"[,;]?\s*pages?\s+\d+\s*[-\u2013]\s*\d+\s*$", "",
                                   rec.container, flags=re.I).strip(" .,;:")
        _strip_venue_tail(rec)
    if rec.year:
        if re.search(r"arXiv|CoRR|abs/\d{4}\.\d{4,5}", t, re.I) or rec.arxiv:
            rec.type = "preprint"
        elif re.search(r"\bIn\s|\bInProc", t):
            rec.type = "conference"
        else:
            rec.type = "article"
    if rec.pages and rec.container and rec.type == "preprint" and "pages" not in t.lower():
        pass
    rec.parse_quality = "partial" if rec.title else "failed"
    return rec, problems

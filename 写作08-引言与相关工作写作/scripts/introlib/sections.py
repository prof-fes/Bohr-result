"""Turn a document into a section tree, a figure/table inventory and a number ledger.

Section detection is the load-bearing step for this skill: without it there is no
"Introduction" to write and no "Related Work" to reorganise.  Three signals are
used, in decreasing confidence:

1. markdown headings, which are explicit and therefore trusted;
2. numbered headings (``2.1 Unsupervised Feature-based Approaches``,
   ``第三章 方法``), accepted only when the title is word-like -- a table row such
   as ``6 512 2048 8 64 64`` or ``1 Ensemble - nlnet - - 86.0 91.7`` is not a
   heading, however much its shape resembles one;
3. a bare known title (``Abstract``, ``Related Work``, ``参考文献``) on its own
   line.

Two corrections are applied after the tree exists, because heading text alone
lies.  A subsection **inherits** its parent's role unless it names a role of its
own -- ``2.1 Unsupervised Feature-based Approaches`` sits under Related Work and
is therefore related work, even though "approach" is a method word.  And an
unrecognised section is reported as ``body`` (the paper's own text) rather than
as ``unknown``, because everything except references and appendices is material
the introduction may legitimately draw on.

When no heading fires at all the document is reported as *unstructured* instead
of being cut at guessed positions: a wrong Introduction boundary would silently
turn the method section into background prose.
"""

from __future__ import annotations

import re

from . import cues

# ------------------------------------------------------------------ numbers ---

METRIC_NAMES_EN = [
    "BLEU", "chrF", "F1", "F-1", "accuracy", "acc", "EM", "exact match",
    "perplexity", "PPL", "ROUGE-1", "ROUGE-2", "ROUGE-L", "METEOR", "CIDEr",
    "mAP", "AP50", "WER", "CER", "MRR", "nDCG", "NDCG", "AUC", "precision",
    "recall", "top-1 accuracy", "top-5 accuracy", "GLUE score", "Spearman",
    "Pearson", "IoU", "Dice", "PSNR", "SSIM", "pass@1", "pass@k", "reward",
]
METRIC_NAMES_ZH = [
    "准确率", "精确率", "召回率", "F1值", "F1", "BLEU", "困惑度", "覆盖率", "命中率",
    "精度", "mAP", "AUC", "错误率", "WER", "ROUGE", "相似度",
]

_NUM = r"[-+]?\d{1,3}(?:,\d{3})*(?:\.\d+)?%?"
_METRIC_ALT_EN = "|".join(re.escape(m) for m in sorted(METRIC_NAMES_EN, key=len, reverse=True))
_METRIC_ALT_ZH = "|".join(sorted(METRIC_NAMES_ZH, key=len, reverse=True))

METRIC_RE_EN = re.compile(
    r"\b(?P<metric>" + _METRIC_ALT_EN + r")\b\s*(?:score\s*)?"
    r"(?:of|=|:|is|are|was|were|reaches?|reached|achieves?|achieve|attains?|"
    r"improves?|improved|gains?|gained|by|to|up to|from)?\s*(?P<value>" + _NUM + r")", re.I)
METRIC_RE_EN_REV = re.compile(
    r"(?P<value>" + _NUM + r")\s*(?:points?|%)?\s*(?:of\s+)?(?P<metric>\b" +
    _METRIC_ALT_EN + r"\b)", re.I)
METRIC_RE_ZH = re.compile(
    r"(?P<metric>" + _METRIC_ALT_ZH + r")\s*(?:达到|为|是|约|提升了?|提高了?|至|=|:|：)?\s*"
    r"(?P<value>" + _NUM + r")")
METRIC_RE_ZH_REV = re.compile(
    r"(?P<value>" + _NUM + r")\s*(?:%|％)?\s*(?:的)?\s*(?P<metric>" + _METRIC_ALT_ZH + r")")
DATASET_RE = re.compile(
    r"\b(WMT[- ]?\d{2,4}(?:\s*(?:En|De|Fr|Zh|Ru|Cs)[- ](?:En|De|Fr|Zh|Ru|Cs))?|"
    r"IWSLT[- ]?\d{2,4}|GLUE|SuperGLUE|SQuAD(?: v?[12]\.0)?|ImageNet|CIFAR-?10(?:0)?|"
    r"MNIST|MS ?MARCO|CoQA|SWAG|MultiNLI|MNLI|SST-?2|CoNLL[- ]?\d{0,4}|Penn Treebank|"
    r"WikiText-?\\d*|PTB|LibriSpeech|COCO|VOC\d*|ADE20K|Cityscapes|"
    r"[\u4e00-\u9fff]{2,8}(?:数据集|语料库))", re.I)

FIGURE_RE = re.compile(r"^\s*(?:Figure|Fig\.?|FIGURE|图)\s*(\d{1,3})\s*[.:：:]?\s*(.*)$", re.S)
TABLE_RE = re.compile(r"^\s*(?:Table|TABLE|表)\s*(\d{1,3})\s*[.:：:]?\s*(.*)$", re.S)

_NUMERIC_TOKEN_RE = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])")


def _norm_metric(name):
    return re.sub(r"[\s\-]+", "", name or "").upper()


def _as_float(value):
    try:
        return float(str(value).replace("%", "").replace("％", ""))
    except (TypeError, ValueError):
        return None


def sentence_at(text, pos):
    """The sentence in ``text`` that contains ``pos`` (character offsets)."""
    if not text:
        return ""
    start = 0
    for match in re.finditer(r"(?<=[.!?。！？])\s+", text):
        if match.start() >= pos:
            return text[start:match.start()].strip()
        start = match.end()
    return text[start:].strip()


def find_metrics(text, block=None, doc_id=""):
    """Numeric results stated in ``text``: metric, value, dataset, evidence span."""
    out = []
    language = "zh" if cues.is_chinese(text) else "en"
    patterns = [(METRIC_RE_ZH, METRIC_RE_ZH_REV)] if language == "zh" else \
               [(METRIC_RE_EN, METRIC_RE_EN_REV)]
    seen = set()
    for pattern, _reverse in patterns:
        for match in pattern.finditer(text):
            metric = _norm_metric(match.group("metric"))
            value = match.group("value").replace(",", "")
            key = (metric, value, match.start())
            if key in seen:
                continue
            seen.add(key)
            dataset_match = DATASET_RE.search(text)
            out.append({
                "metric": match.group("metric").strip(),
                "metric_key": metric,
                "value": value,
                "value_float": _as_float(value),
                "unit": "%" if value.endswith(("%", "％")) else "",
                "dataset": dataset_match.group(1) if dataset_match else "",
                "span": [match.start(), match.end()],
                "sentence": sentence_at(text, match.start()),
                "block_id": block.id if block else "",
                "doc_id": doc_id or (block.doc_id if block else ""),
                "surface": re.sub(r"\s+", " ", match.group(0))[:120],
            })
    return out


def find_figures(text):
    m = FIGURE_RE.match(text or "")
    if m:
        return [{"label": "Figure %s" % m.group(1), "number": m.group(1),
                 "caption": re.sub(r"\s+", " ", m.group(2)).strip()}]
    return []


def find_tables(text):
    m = TABLE_RE.match(text or "")
    if m:
        return [{"label": "Table %s" % m.group(1), "number": m.group(1),
                 "caption": re.sub(r"\s+", " ", m.group(2)).strip()}]
    return []


# ----------------------------------------------------------------- sections ---

BACKMATTER_TITLES = [
    "acknowledgement", "acknowledgements", "acknowledgment", "acknowledgments",
    "author contributions", "contributions", "funding", "competing interests",
    "conflict of interest", "conflicts of interest", "ethics statement",
    "data availability", "code availability", "致谢", "作者贡献", "基金",
    "利益冲突", "数据可用性", "声明",
]


class Section(object):
    def __init__(self, sid, title, role, level, heading_block):
        self.sid = sid
        self.title = title
        self.role = role
        self.level = level
        self.heading_block = heading_block
        self.blocks = []
        self.parent = None
        self.child_roles = []

    @property
    def text(self):
        return "\n\n".join(b.text for b in self.blocks)

    def to_dict(self):
        return {
            "sid": self.sid, "title": self.title, "role": self.role,
            "level": self.level,
            "heading_block": self.heading_block.id if self.heading_block else None,
            "blocks": [b.id for b in self.blocks],
            "chars": len(self.text),
        }


class Structure(object):
    """Sections, captions and numbers, with the section roles the writer needs."""

    def __init__(self, doc):
        self.doc = doc
        self.sections = []
        self.figures = []
        self.tables = []
        self.metrics = []
        self.title = ""
        self.structured = False
        self.reference_entries = []
        self.notes = []

    def by_role(self, role):
        return [s for s in self.sections if s.role == role]

    def first(self, *roles):
        for role in roles:
            found = self.by_role(role)
            if found:
                return found[0]
        return None

    def blocks_of(self, *roles):
        out = []
        for role in roles:
            for section in self.by_role(role):
                out.extend(section.blocks)
        if not out and "abstract" in roles:
            # a PDF often glues the abstract to the title block, so it never gets a
            # heading of its own; the front matter is then the abstract's stand-in
            out = [block for block in (getattr(self.doc, "front_blocks", []) or [])
                   if block.kind in ("para", "list_item") and len(block.text) > 80]
        return out

    def own_blocks(self):
        """Every block that is the paper's own text (not references/appendix)."""
        out = [b for s in self.sections
               if s.role not in ("references", "appendix", "backmatter")
               for b in s.blocks]
        # the front matter is the paper's own text too: a PDF that merges title,
        # authors and abstract leaves it in no section at all
        front = [b for b in (getattr(self.doc, "front_blocks", []) or [])
                 if b.kind in ("para", "list_item") and len(b.text) >= 40]
        return front + out

    def heading_text(self, role):
        section = self.first(role)
        return section.title if section else ""

    def to_dict(self):
        return {
            "doc_id": self.doc.doc_id, "title": self.title,
            "structured": self.structured,
            "sections": [s.to_dict() for s in self.sections],
            "figures": self.figures, "tables": self.tables,
            "metrics": self.metrics[:60],
            "reference_entries": len(self.reference_entries),
            "notes": self.notes,
        }


HEADING_NUM_SPLIT = re.compile(
    r"^\s*(?P<num>(?:\d{1,2})(?:\.\d{1,2}){0,3})\.?\s+(?P<title>\S.*)$")
HEADING_ZH_SPLIT = re.compile(
    r"^\s*(?P<num>(?:第[一二三四五六七八九十]+[章节部分]|[一二三四五六七八九十]+[、.．]))\s*(?P<title>\S.*)$")


def _heading_parts(text):
    """(level, title_with_number, number) for a heading block."""
    text = re.sub(r"^#{1,6}\s*", "", (text or "").strip())
    match = HEADING_NUM_SPLIT.match(text)
    if match:
        num = match.group("num")
        level = len(num.split("."))
        title = match.group("title").strip()
        if _title_ok(title):
            return level, "%s %s" % (num, title), num
    match = HEADING_ZH_SPLIT.match(text)
    if match:
        return 1, "%s %s" % (match.group("num").strip(), match.group("title").strip()), ""
    return 1, text.strip(), ""


def _title_ok(title, body_follows=None):
    """A heading-shaped string: word-like, short, and not a data row."""
    title = (title or "").strip()
    if not title or len(title) > 90:
        return False
    if title.endswith((".", "。", "!", "！", "?", "？")) and len(title) > 25:
        return False
    digits = len(re.findall(r"\d", title))
    letters = len(re.findall(u"[A-Za-z\u4e00-\u9fff]", title))
    if letters < 3 and not cues.section_role(title):
        # "引言" and "BIBLIOGRAPHY" are short but are headings; a random two-letter
        # line is not
        return False
    if digits > letters * 0.6:
        return False
    numeric_tokens = _NUMERIC_TOKEN_RE.findall(title)
    if len(numeric_tokens) >= 2:
        # "1 Ensemble - nlnet - - 86.0 91.7" is a table row, not a heading
        return False
    if re.search(r"(?:\s[-–—]\s){2,}", title):
        return False
    words = re.findall(r"[A-Za-z\u4e00-\u9fff]+", title)
    if words and len(words) <= 1:
        # "3 BERT" is a heading; a bare single word is not
        if not cues.section_role(title) and not HEADING_NUM_SPLIT.match(
                re.sub(r"^#{1,6}\s*", "", (title or "").strip()) or ""):
            return False
    return True


def _looks_backmatter(title):
    low = re.sub(r"^\s*\d+(?:\.\d+)*\s*", "", (title or "")).strip().lower()
    for needle in BACKMATTER_TITLES:
        if low == needle or low.startswith(needle):
            return True
    return False


def build(doc):
    """Build a :class:`Structure` for one document."""
    structure = Structure(doc)
    blocks = doc.blocks
    heading_idx = []
    for idx, block in enumerate(blocks):
        if block.kind != "heading":
            continue
        if not _title_ok(re.sub(r"^#{1,6}\s*", "", block.text)):
            block.kind = "para"
            continue
        heading_idx.append(idx)

    if not heading_idx:
        for idx, block in enumerate(blocks):
            if block.kind not in ("para", "list_item"):
                continue
            stripped = block.text.strip().strip(":：")
            if len(stripped) <= 40 and cues.section_role(stripped):
                block.kind = "heading"
                heading_idx.append(idx)
        heading_idx.sort()

    if heading_idx:
        structure.structured = True
        for order, idx in enumerate(heading_idx):
            block = blocks[idx]
            level, title, _number = _heading_parts(block.text)
            block.kind = "heading"
            block.level = level
            block.section = title
            section = Section("s%02d" % (len(structure.sections) + 1), title,
                              "", level, block)
            end = heading_idx[order + 1] if order + 1 < len(heading_idx) else len(blocks)
            section.blocks = blocks[idx + 1:end]
            structure.sections.append(section)
        front = blocks[:heading_idx[0]]
        for inner in front:
            inner.section = "front"
            inner.section_role = ""
        doc.front_blocks = front
    else:
        structure.notes.append(
            "no section headings detected; the whole document is one block of prose")
        section = Section("s01", "body", "body", 1, None)
        section.blocks = list(blocks)
        structure.sections.append(section)
        doc.front_blocks = []

    _assign_roles(structure)
    for section in structure.sections:
        for block in section.blocks:
            block.section = section.title
            block.section_role = section.role

    for block in blocks:
        text = block.text.strip()
        for fig in find_figures(text):
            fig.update({"block_id": block.id, "doc_id": doc.doc_id})
            structure.figures.append(fig)
        for tab in find_tables(text):
            tab.update({"block_id": block.id, "doc_id": doc.doc_id})
            structure.tables.append(tab)
        if block.kind in ("para", "list_item") and len(text) >= 40:
            for metric in find_metrics(text, block, doc.doc_id):
                structure.metrics.append(metric)

    if not structure.title:
        structure.title = _guess_title(doc)
    structure.reference_entries = _reference_entries(structure, doc)
    return structure


def _assign_roles(structure):
    """Raw role from the heading, then inheritance from the parent section."""
    stack = []
    for section in structure.sections:
        raw = cues.section_role(section.title)
        if not raw:
            raw = "backmatter" if _looks_backmatter(section.title) else "body"
        while stack and stack[-1].level >= section.level:
            stack.pop()
        parent = stack[-1] if stack else None
        section.parent = parent
        if parent is not None:
            if parent.role in ("references", "appendix", "backmatter"):
                raw = parent.role
            elif parent.role == "related" and raw in ("method", "body", "experiments", "results"):
                raw = "related"
            elif parent.role in ("experiments", "results") and raw in ("body", "method"):
                raw = parent.role
            elif parent.role == "method" and raw == "body":
                raw = "method"
        section.role = raw
        if parent is not None:
            parent.child_roles.append(raw)
        stack.append(section)


def _guess_title(doc):
    """Best title-looking paragraph in the front matter.

    A PDF rarely gives the title its own block: it merges the title, the author
    line and the affiliation line into one paragraph.  The block is therefore
    scored as a title, truncated at a word boundary, and marked uncertain rather
    than being silently invented.
    """
    best, best_score, best_uncertain = "", -1.0, False
    candidates = list(getattr(doc, "front_blocks", []) or [])
    if not candidates:
        candidates = [b for b in doc.blocks[:10] if b.kind in ("para", "heading")]
    for order, block in enumerate(candidates[:10]):
        text = block.text.strip()
        words = re.findall(r"[A-Za-z\u4e00-\u9fff][\w'\-\u4e00-\u9fff]*", text)
        if not (2 <= len(words) <= 40) or len(text) < 8:
            continue
        if re.match(r"^(abstract|摘要|keywords|关键词)", text, re.I):
            continue
        if re.search(r"\b(we|our|this paper)\b", text, re.I):
            continue
        uncertain = False
        candidate = text
        if len(candidate) > 160 or len(words) > 22:
            cut = candidate[:170]
            candidate = cut.rsplit(" ", 1)[0].strip()
            uncertain = True
        score = 0.0
        if not candidate.endswith((".", "。", ",", "，")):
            score += 1.0
        candidate_words = re.findall(r"[A-Za-z\u4e00-\u9fff][\w'\-\u4e00-\u9fff]*", candidate)
        upper = sum(1 for w in candidate_words if w[:1].isupper())
        score += 1.2 * (upper / float(max(1, len(candidate_words))))
        if ":" in candidate:
            score += 0.4
        score -= 0.02 * len(candidate_words)
        if len(candidate_words) <= 2:
            score -= 1.0
        score -= 0.1 * order
        if score > best_score:
            best, best_score, best_uncertain = candidate, score, uncertain
    if best:
        doc.meta["title_guess"] = best
        doc.meta["title_uncertain"] = bool(best_uncertain)
        return best
    return doc.path.stem if doc.path else doc.doc_id


# ------------------------------------------------------------- references ---

_BARE_PAGE_RE = re.compile(r"^\s*(?:p+\.?\s*)?\d{1,4}\s*$")
_NUMBER_PREFIX_RE = re.compile(r"^\s*(?:\[\s*\d{1,3}\s*\]|\d{1,3}\s*[.)])\s+")

#: words that can open a *venue* line and therefore cannot open an author list.
#: PDF text extraction eats spaces ("InProceedings", "InInternational"), so the
#: venue test has to survive a missing space.
VENUE_WORDS = {
    "in", "inproceedings", "ininternational", "inadvances", "inarxiv",
    "proceedings", "proc", "journal", "transactions", "advances", "conference",
    "workshop", "learning", "research", "press", "university", "arxiv", "corr",
    "vol", "pp", "pages", "technical", "report", "available", "http", "https",
    "doi", "chapter", "lecture", "notes", "machine", "neural", "international",
    "computer", "science", "nature", "ieee", "acm", "springer", "mit", "edited",
    "editor", "eds", "accessed", "retrieved", "preprint", "e-print", "abstract",
}

_CONT_START_RE = re.compile(
    r"^\s*(?:arXiv|CoRR|In[A-Z]|In\b|Proc\.|Proceedings|pp\.|pages|vol\.|no\.|"
    r"http|doi|URL|Available|Technical|Report|Press|Springer|IEEE|ACM|"
    r"Advances|Journal|Transactions|Conference|Workshop|arXiv:|e-print|"
    r"Learning Research|MIT|Morgan|Chapman|Cambridge|Oxford|Wiley|"
    r"第|页|出版社|学报|会议|大学|20\d{2}|19\d{2})", re.I)
_YEAR_RE = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")


def _starts_entry(line):
    """True when ``line`` looks like the first line of a reference entry."""
    line = line.strip()
    if not line:
        return False
    if _NUMBER_PREFIX_RE.match(line) or re.match(r"^\s*\[\s*\d{1,3}\s*\]", line):
        return True
    if _CONT_START_RE.match(line):
        return False
    first = re.match(r"([A-Za-z\u00c0-\u024f'’\-]+|[\u4e00-\u9fff]{2,4})", line)
    if not first:
        return False
    word = first.group(1)
    if word.lower() in VENUE_WORDS:
        return False
    if re.match(u"^[\u4e00-\u9fff]{2,4}[,，.、]", line):
        return True
    # "Surname, X." / "First Last, ..." / "Surname et al." / "A & B"
    return bool(re.match(
        r"^[A-Z][A-Za-z\u00c0-\u024f'’\-]{1,}"
        r"(?:,(?:\s|(?=[A-Z]))|\s+[A-Z]|\s+(?:and|&)\s+[A-Z]|\s+et\s+al)", line))


def _junk_ahead(lines, i, window=12, threshold=0.6):
    """True when the next lines are figure-label debris (one token per line)."""
    chunk = [ln for ln in lines[i:i + window] if ln.strip()]
    if len(chunk) < 6:
        return False
    single = sum(1 for ln in chunk if len(ln.split()) == 1)
    return single / float(len(chunk)) > threshold


def split_reference_text(lines):
    """Split reference-section lines into entries, dropping trailing figure debris.

    An entry starts at a name-shaped line (``Bahdanau, D.``, ``Dzmitry Bahdanau``,
    ``Vinyals & Kaiser``, ``张三, 李四``) or an explicit ``[n]`` marker, and every
    other line continues the entry above it.  Lines that are one token wide are
    the appendix figure labels that follow a reference list in a PDF, so the list
    is cut where they dominate.  An entry that carries neither a year nor an
    identifier is folded into its predecessor instead of shipped as a broken
    reference.
    """
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in lines]
    lines = [ln for ln in lines if ln]
    entries = []
    for i, line in enumerate(lines):
        if _junk_ahead(lines, i):
            break
        if _BARE_PAGE_RE.match(line) and len(line) <= 4:
            continue
        if _starts_entry(line) or not entries:
            entries.append(line)
        else:
            entries[-1] = entries[-1] + " " + line
    out = []
    for entry in entries:
        entry = re.sub(r"\s+", " ", entry).strip()
        if len(entry) < 25:
            if out:
                out[-1] = out[-1] + " " + entry
            continue
        out.append(entry)
    merged = []
    for entry in out:
        if merged and not _YEAR_RE.search(entry) and not re.search(
                r"arXiv|doi|CoRR|abs/\d{4}", entry, re.I):
            merged[-1] = merged[-1] + " " + entry
        else:
            merged.append(entry)
    return merged


def _reference_entries(structure, doc):
    """Raw reference-entry strings, taken only from a References-like section."""
    entries = []
    for section in structure.by_role("references"):
        lines = []
        for block in section.blocks:
            text = block.text
            # a reference list written without blank lines arrives as one paragraph:
            # put the entry boundary back before splitting into lines
            if len(re.findall(r"\[\s*\d{1,3}\s*\]", text)) >= 2:
                text = re.sub(r"\s*(?=\[\s*\d{1,3}\s*\]\s*[A-Z\u4e00-\u9fff])",
                              "\n", text).strip()
            lines.extend(text.split("\n"))
        entries.extend(split_reference_text(lines))
    if entries:
        structure.notes.append("references: %d entries" % len(entries))
    return entries

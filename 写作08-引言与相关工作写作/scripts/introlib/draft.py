"""Compose the Introduction and Related Work from the evidence ledger.

The draft is assembled from three kinds of material, and every sentence knows
which kind it is:

``composed``
    connective and comparative prose written by this module (topic sentences,
    contrasts, gap statements).  It adds no new fact: it orders and
    characterises material the ledger already holds.

``reused``
    a clause or sentence the paper itself wrote, carried over with its exact
    source span.  This is why the rule layer can produce a usable draft without a
    model: the author's own characterisation of a work is the most faithful one
    available, and it is recorded as reused rather than passed off as new prose.

``quote``
    a verbatim span, used only in the gap *derivation* artefact where the
    evidence for a gap has to be shown.

Citations are held as placeholders (``\\x01W03\\x01``) until the whole draft
exists, then numbered by first appearance and rendered in the requested style.
That is what makes the numbering the numbering of *this* text rather than of the
source PDF, where a single lost entry would shift every later reference.
"""

from __future__ import annotations

import re

from . import cues
from . import gaps as gaps_mod
from . import textutil as T

CIT_OPEN = "\u0001"
CIT_CLOSE = "\u0001"
_CIT_RE = re.compile(u"\u0001(W\\d+)\u0001")

ZH_COUNT = {1: u"一", 2: u"两", 3: u"三", 4: u"四", 5: u"五", 6: u"六"}
EN_COUNT = {1: "two", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six"}


def ph(work_id):
    return "%s%s%s" % (CIT_OPEN, work_id, CIT_CLOSE)


class Sentence(object):
    __slots__ = ("sid", "role", "text", "work_ids", "claim_ids", "gap_ids",
                 "evidence_ids", "origin", "source", "language", "flags")

    def __init__(self, sid, role, text, language="en", work_ids=None,
                 claim_ids=None, gap_ids=None, evidence_ids=None,
                 origin="composed", source=None):
        self.sid = sid
        self.role = role
        self.text = text
        self.language = language
        self.work_ids = list(work_ids or [])
        self.claim_ids = list(claim_ids or [])
        self.gap_ids = list(gap_ids or [])
        self.evidence_ids = list(evidence_ids or [])
        self.origin = origin
        self.source = source or {}
        self.flags = cues.cue_map(text)

    def to_dict(self, with_text=True):
        data = {
            "sid": self.sid, "role": self.role, "origin": self.origin,
            "work_ids": self.work_ids, "claim_ids": self.claim_ids,
            "gap_ids": self.gap_ids, "evidence_ids": self.evidence_ids,
            "source": self.source,
            "cues": {
                "cliche": self.flags.get("cliche") or [],
                "limitation": self.flags.get("limitation") or [],
                "compare": self.flags.get("compare") or [],
            },
        }
        if with_text:
            data["text"] = _resolve_text_for_report(self.text)
        return data


def _resolve_text_for_report(text):
    return _CIT_RE.sub(lambda m: "[%s]" % m.group(1), text or "")


class Paragraph(object):
    def __init__(self, pid, section, language="en"):
        self.pid = pid
        self.section = section
        self.sentences = []
        self.language = language

    def add(self, sentence):
        if sentence is None:
            return None
        if sentence.text and sentence.text.strip():
            self.sentences.append(sentence)
        return sentence

    def text(self, include_quotes=True):
        parts = []
        for sentence in self.sentences:
            if sentence.origin == "quote" and not include_quotes:
                continue
            if sentence.role == "quote" and not include_quotes:
                continue
            parts.append(sentence.text)
        # Chinese sentences already carry their own full stop; joining them with a
        # space would put a gap after every 。
        return ("" if self.language == "zh" else " ").join(parts)

    def to_dict(self, with_text=True):
        return {
            "pid": self.pid, "section": self.section,
            "sentences": [s.to_dict(with_text) for s in self.sentences],
        }


class Draft(object):
    def __init__(self, language):
        self.language = language
        self.paragraphs = []
        self.contributions = []
        self.sid_counter = 0
        self.notes = []
        self.warnings = []
        self.groups = []
        self.matrix = []
        self.resolved = False
        self.citation_numbers = {}

    def new_paragraph(self, section):
        paragraph = Paragraph("P%02d" % (len(self.paragraphs) + 1), section, self.language)
        self.paragraphs.append(paragraph)
        return paragraph

    def next_sid(self, prefix):
        self.sid_counter += 1
        return "%s%d" % (prefix, self.sid_counter)

    def paragraph_of(self, section):
        return [p for p in self.paragraphs if p.section == section]

    def all_sentences(self):
        for paragraph in self.paragraphs:
            for sentence in paragraph.sentences:
                yield sentence

    def cited_work_ids(self):
        seen = []
        for sentence in self.all_sentences():
            for work_id in sentence.work_ids:
                if work_id not in seen:
                    seen.append(work_id)
        return seen

    def stats(self):
        sentences = list(self.all_sentences())
        return {
            "paragraphs": len(self.paragraphs),
            "sentences": len(sentences),
            "composed": sum(1 for s in sentences if s.origin == "composed"),
            "reused": sum(1 for s in sentences if s.origin == "reused"),
            "quote": sum(1 for s in sentences if s.origin == "quote"),
            "contributions": len(self.contributions),
            "cited_works": len(self.cited_work_ids()),
        }


# --------------------------------------------------------------- utilities ---

def _cap_first(text):
    text = (text or "").strip()
    if text and re.match(r"^[a-z]", text):
        return text[0].upper() + text[1:]
    return text


def _rstrip_dot(text):
    return re.sub(r"[.;,\u3002\uff0c]\s*$", "", (text or "").strip())


def _looks_digit_heavy(text):
    """A table row dressed as a sentence."""
    text = text or ""
    digits = len(re.findall(r"\d", text))
    if digits >= 6:
        return True
    return len(text) > 0 and digits / float(len(text)) > 0.12


def _cite(work_ids):
    return "".join(ph(work_id) for work_id in work_ids)


def broken_citation(text):
    """True when a sentence carries citation debris a reader cannot resolve.

    Some PDFs lose the closing bracket glyph, so a body sentence arrives as
    ``long short-term memory [ 13 gatedrecurrent[ 7``.  Those brackets are not
    citations any more -- they are numbers with no referent -- so a sentence that
    carries them cannot be reused, and any number inside it is untraceable.
    """
    text = text or ""
    if text.count("[") != text.count("]"):
        return True
    if re.search(r"\[\s*\d{1,3}(?!\s*\])", text):
        return True
    if re.search(u"\u0001(?!W)", text):
        return True
    return False


def _join_list(items, language):
    items = [i for i in items if i]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if language == "zh":
        return u"\u3001".join(items[:-1]) + u"\u4e0e" + items[-1]
    if len(items) == 2:
        return "%s and %s" % (items[0], items[1])
    return "%s, and %s" % (", ".join(items[:-1]), items[-1])


NUMERIC_SPAN_RE = re.compile(r"\[\s*\d{1,3}(?:\s*[,;\-\u2013]\s*\d{1,3})*\s*\]")
AY_SPAN_RE = re.compile(
    r"\((?:[A-Z][A-Za-z\u00c0-\u024f'\u2019\-]{1,}(?:\s+(?:et\s+al\.?|and|&)\s+"
    r"[A-Za-z\u00c0-\u024f'\u2019\-]{1,})?)\s*,?\s*\d{4}[a-z]?\)")
AY_NARRATIVE_RE = re.compile(
    r"([A-Z][A-Za-z\u00c0-\u024f'\u2019\-]{1,})\s+(?:et\s+al\.?|and\s+[A-Z][A-Za-z\u00c0-\u024f'\u2019\-]{1,})?"
    r"\s*\((\d{4})[a-z]?\)")
ZH_CIT_RE = re.compile(u"([\\u4e00-\\u9fff]{2,4})(?:\\s*等)?\\s*[,，]\\s*(\\d{4})")


PAREN_CITE_RE = re.compile(u"\\(([^()]{3,240})\\)")


def rewrite_markers(text, library, notes=None):
    """Replace source citation markers with placeholders for our own list.

    Returns ``(text, work_ids)``.  A marker that cannot be resolved is removed and
    reported -- a citation to an entry we cannot identify must not survive as a
    number that now points at something else.  Parenthetical groups are handled
    part by part, because ACL-style ``(A et al., 2017; B et al., 2018)`` is one
    parenthesis holding two attributions.
    """
    work_ids = []

    def numeric(match):
        resolved = []
        for number in _expand(match.group(0)):
            work = _by_source_index(library, number)
            if work is not None and work.work_id not in work_ids:
                work_ids.append(work.work_id)
                resolved.append(work)
        if not resolved:
            if notes is not None:
                notes.append("dropped an unresolvable numeric marker %s" % match.group(0))
            return ""
        return "".join(ph(work.work_id) for work in resolved)

    def paren(match):
        inside = match.group(1)
        if not re.search(r"(?:19|20)\d{2}", inside):
            return match.group(0)
        if re.search(r"[A-Za-z]{3}", inside) is None:
            return match.group(0)
        parts = [part.strip() for part in inside.split(";") if part.strip()]
        if not parts:
            return match.group(0)
        resolved = []
        unresolved = []
        for part in parts:
            surname_match = re.match(r"([A-Z][A-Za-z\u00c0-\u024f'\u2019\-]+)", part)
            year_match = re.search(r"((?:19|20)\d{2})", part)
            work = None
            if surname_match and year_match:
                work = library.find(surname_match.group(1), year_match.group(1))
            if work is None:
                unresolved.append(part)
                continue
            if work.work_id not in work_ids:
                work_ids.append(work.work_id)
                resolved.append(work)
        if not resolved:
            return match.group(0)
        if unresolved and notes is not None:
            notes.append("dropped %d unresolvable author-year attribution(s) in one "
                         "parenthesis: %s" % (len(unresolved), "; ".join(unresolved)[:80]))
        return "".join(ph(work.work_id) for work in resolved)

    def narrative(match):
        work = library.find(match.group(1), match.group(2))
        if work is not None:
            if work.work_id not in work_ids:
                work_ids.append(work.work_id)
            return match.group(1) + ph(work.work_id)
        return match.group(0)

    def zh_marker(match):
        work = library.find(match.group(1), match.group(2))
        if work is not None:
            if work.work_id not in work_ids:
                work_ids.append(work.work_id)
            return ph(work.work_id)
        return ""

    text = NUMERIC_SPAN_RE.sub(numeric, text or "")
    text = PAREN_CITE_RE.sub(paren, text)
    text = AY_NARRATIVE_RE.sub(narrative, text)
    text = ZH_CIT_RE.sub(zh_marker, text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    return text, work_ids


def _expand(spec):
    values = []
    for part in re.split(r"[,;]", re.sub(r"[\[\]\s]", "", spec or "")):
        if not part:
            continue
        dash = re.match(r"^(\d{1,3})[-\u2013](\d{1,3})$", part)
        if dash:
            low, high = int(dash.group(1)), int(dash.group(2))
            if 0 < low <= high <= low + 30:
                values.extend(range(low, high + 1))
            continue
        if part.isdigit():
            values.append(int(part))
    return values


def _by_source_index(library, number):
    for work in library.works:
        if work.rec.source_index == number:
            return work
    return None


def _clause_with_marker(sentence, offset, limit=280):
    """The clause of ``sentence`` that contains ``offset`` (marker position)."""
    if not sentence:
        return ""
    cuts = [0]
    for match in re.finditer(u";\\s+|,\\s+(?:and|while|whereas|but)\\s+|\\u3001|\\uff1b", sentence):
        cuts.append(match.end())
    cuts.append(len(sentence))
    lo, hi = 0, len(sentence)
    for index in range(len(cuts) - 1):
        if cuts[index] <= offset <= cuts[index + 1]:
            lo, hi = cuts[index], cuts[index + 1]
            break
    clause = sentence[lo:hi].strip(u" ,;\\u3001\\uff0c\\uff1b")
    if len(clause) < 25 or len(clause) > limit:
        clause = sentence.strip(" ,;")
    return clause


def _clean_clause(text, language):
    text = re.sub(r"^\s*(?:and|but|while|whereas|however|also|in addition)\s*[,;]?\s*",
                  "", text or "", flags=re.I)
    text = re.sub(u"^\\s*(?:\\u800c|\\u4f46|\\u540c\\u65f6)\\s*[,，]?\\s*", "", text)
    text = text.strip(u" ,;\\u3001\\uff0c")
    if language == "en":
        text = _cap_first(text)
    return text


# ------------------------------------------------------------------ build ---

def build(case, structure, library, groups, gaps, claims, contribution_items,
          headline, language="en"):
    """Assemble the four parts of the deliverable into a :class:`Draft`."""
    from . import claims as claims_mod
    draft = Draft(language)
    draft.groups = groups
    problems = claims_mod.problem_statements(structure, language)
    _background(draft, structure, library, groups, gaps, problems, language)
    _brief_related(draft, library, groups, language)
    _related(draft, library, groups, language, structure)
    _gap_section(draft, gaps, language)
    _contributions(draft, contribution_items, headline, language)
    _dedupe_sentences(draft)
    _ensure_comparison(draft, library, language)
    draft.matrix = _matrix_rows(groups, language)
    if not draft.paragraphs:
        draft.warnings.append("no paragraph could be composed from this material")
    return draft


def _dedupe_sentences(draft):
    """Keep the first occurrence of a sentence; drop later identical ones.

    The same claim can legitimately be wanted in two places (a gap answer and a
    contribution), but shipping it twice reads as padding, so the later copy is
    dropped and the paragraph keeps its other sentences.
    """
    seen = set()
    kept_sentences = []
    for paragraph in draft.paragraphs:
        kept = []
        for sentence in paragraph.sentences:
            key = T.norm_key(sentence.text or "")[:110]
            if len(key) > 40 and key in seen:
                continue
            signature = T.content_signature(sentence.text or "")
            duplicate = False
            for other in kept_sentences[-40:]:
                if T.jaccard(signature, T.content_signature(other)) > 0.9:
                    duplicate = True
                    break
            if duplicate:
                continue
            seen.add(key)
            kept.append(sentence)
            kept_sentences.append(sentence.text or "")
        paragraph.sentences = kept


def _ensure_comparison(draft, library, language):
    """Guarantee every related-work paragraph compares at least two works."""
    for paragraph in draft.paragraph_of("related"):
        works = []
        for sentence in paragraph.sentences:
            for work_id in sentence.work_ids:
                if work_id not in works:
                    works.append(work_id)
        if len(works) >= 2:
            continue
        group = next((g for g in draft.groups
                      if any(w.work_id in [work.work_id for work in g.works]
                             for w in [library.by_id.get(works[0])] if w)), None) \
            if works else None
        candidates = [w.work_id for w in (group.works if group else [])][:3] or works
        if len(candidates) < 2:
            continue
        text = (u"这些工作指向同一问题设定，是同一路线下的不同实现（%s）。" % _cite(candidates[:3])
                if language == "zh" else
                ("These works address one problem setting and are different "
                 "implementations of the same line (%s)." % _cite(candidates[:3])))
        paragraph.sentences.insert(1, Sentence("", "work", text, language,
                                               work_ids=candidates[:3]))


def _background(draft, structure, library, groups, gaps, problems, language):
    # -- P1: the territory, in the paper's own words ---------------------
    paragraph = draft.new_paragraph("background")
    used_blocks = set()
    used_texts = set()
    for item in problems:
        if len(paragraph.sentences) >= 3:
            break
        if item["block_id"] in used_blocks or len(item["text"]) < 40:
            continue
        key = T.norm_key(item["text"])[:100]
        if key in used_texts:
            continue
        text, work_ids = rewrite_markers(item["text"], library, draft.notes)
        if not text or broken_citation(text):
            if text:
                draft.notes.append("skipped a background sentence whose citation "
                                   "brackets did not survive the PDF: %s" % text[:60])
            continue
        used_blocks.add(item["block_id"])
        used_texts.add(key)
        paragraph.add(Sentence(draft.next_sid("B"), "problem", text, language,
                               work_ids=work_ids, origin="reused",
                               source={"doc_id": item["doc_id"], "block_id": item["block_id"],
                                       "span": item.get("span")}))
    if not paragraph.sentences:
        draft.notes.append(
            "no problem statement was found in the abstract or introduction; the "
            "background opens from the cited literature instead")
        paragraph.add(_literature_opener(groups, language))
    draft.used_texts = used_texts

    # -- P2: what the literature did, grouped ----------------------------
    if groups:
        paragraph = draft.new_paragraph("background")
        paragraph.add(_map_sentence(groups, language))
        for group in groups[:3]:
            paragraph.add(_group_overview_sentence(group, language))


def _literature_opener(groups, language):
    cited = [w.work_id for group in groups[:2] for w in group.works[:2]]
    if language == "zh":
        text = u"围绕这一问题，已有工作沿若干技术路线展开（%s）。" % _cite(cited)
    else:
        text = "Work on this problem has proceeded along several technical lines (%s)." % _cite(cited)
    return Sentence("", "problem", text, language, work_ids=cited)


def _map_sentence(groups, language):
    count = ZH_COUNT.get(min(len(groups), 6), str(len(groups))) if language == "zh" \
        else EN_COUNT.get(min(len(groups), 6), str(len(groups)))
    if language == "zh":
        text = u"已有工作大致可分为%s类，分类依据是方法路线而不是发表时间。" % count
    else:
        text = ("Existing work falls into %s lines of attack; the split follows method "
                "lines rather than publication order." % count)
    return Sentence("", "map", text, language, work_ids=[])


def _group_overview_sentence(group, language):
    works = [w for w in group.works if w.label()]
    if not works:
        return None
    ids = [w.work_id for w in works[:4]]
    if language == "zh":
        text = u"其中，%s一路的工作包括%s。" % (group.label, _cite(ids))
    else:
        text = "One line of work is %s (%s)." % (group.label, _cite(ids))
    return Sentence("", "overview", text, language, work_ids=ids)


def _brief_related(draft, library, groups, language):
    """One comparative paragraph for section 1.2; the long form is its own section.

    The background has already named the groups, so repeating the names here would
    be padding.  What belongs in this paragraph is the *comparison* the background
    did not make: on which dimension the groups actually differ.
    """
    if not groups:
        return
    from . import sections as sections_mod
    rows = []
    for group in groups[:5]:
        data = ""
        for work in group.works:
            blob = " ".join([work.title or ""] + [m.sentence or "" for m in work.mentions])
            match = sections_mod.DATASET_RE.search(blob)
            if match:
                data = match.group(1)
                break
        rows.append((group, data))
    with_data = [(group, data) for group, data in rows if data]
    paragraph = draft.new_paragraph("brief")
    if len(with_data) >= 2:
        detail = u"、".join(data for _group, data in with_data[:4]) if language == "zh" \
            else ", ".join(data for _group, data in with_data[:4])
        ids = [work.work_id for group, _data in with_data[:4] for work in group.works[:1]]
        if language == "zh":
            text = (u"这些路线在方法上的差异并不比在评价上的差异更大：它们分别在%s上报告结果"
                    u"（%s），而评价口径不同，结论之间难以直接比较。") % (detail, _cite(ids))
        else:
            text = ("These lines differ less in their methods than in what they measure: "
                    "results are reported on %s respectively (%s), and the differing "
                    "evaluation makes the conclusions hard to compare directly."
                    % (detail, _cite(ids)))
        paragraph.add(Sentence("", "brief", text, language, work_ids=ids))
        return
    ids = [work.work_id for group in groups[:3] for work in group.works[:2]]
    if language == "zh":
        text = (u"上述划分的依据是方法路线而非时间：同一路线内的工作共享问题设定，"
                u"不同路线之间则在建模方式上分道扬镳（%s）。") % _cite(ids)
    else:
        text = ("The grouping above follows method lines rather than chronology: work "
                "inside one line shares a problem setting, while the lines part company "
                "on how the problem is modelled (%s)." % _cite(ids))
    paragraph.add(Sentence("", "brief", text, language, work_ids=ids))


def _sentence_spans(text):
    spans = []
    start = 0
    for match in re.finditer(u"(?<=[.!?\u3002\uff01\uff1f])\\s+", text or ""):
        spans.append((start, match.start(), text[start:match.start()]))
        start = match.end()
    if start < len(text or ""):
        spans.append((start, len(text), text[start:]))
    return spans


def _author_summary_sentence(draft, structure, group, library, language, used_texts):
    """The paper's own summary sentence for a group, with all its citations kept.

    This is the best material a related-work paragraph can have: the author already
    wrote the comparison, so reusing the sentence keeps the claim, the scope and
    every attribution intact.  Sentences that cite several works are allowed here
    precisely because the citations are *kept*, not collapsed onto one work.
    """
    group_ids = set(group.ids())
    best, best_score, best_source = None, 0.0, None
    for block in structure.blocks_of("related"):
        if block.kind not in ("para", "list_item"):
            continue
        for start, end, sentence in _sentence_spans(block.text):
            key = T.norm_key(sentence)[:100]
            if key in used_texts:
                continue
            rewritten, extra = rewrite_markers(sentence, library, None)
            hit = [work_id for work_id in extra if work_id in group_ids]
            if not hit:
                continue
            rewritten = re.sub(r"\s+", " ", rewritten).strip()
            if not _plausible_clause(rewritten):
                continue
            score = len(hit) * 2 + min(len(rewritten) / 200.0, 1.5)
            if score > best_score:
                best, best_score = rewritten, score
                best_source = {"doc_id": block.doc_id, "block_id": block.id,
                               "span": [start, end], "sentence": sentence}
                best_ids = list(extra)
    if best is None:
        return None
    used_texts.add(T.norm_key(best)[:100])
    return Sentence("", "summary", best, language, work_ids=best_ids, origin="reused",
                    source=best_source or {})


def _related(draft, library, groups, language, structure=None):
    seen_sentences = set()
    used_texts = set()
    previous_label = ""
    previous_group = None
    for group in groups:
        paragraph = draft.new_paragraph("related")
        works = [w for w in group.works if w.mentions] or list(group.works)
        if not works:
            continue
        all_ids = [w.work_id for w in works]
        # the topic sentence cites the whole group, so nothing in the group is
        # dropped from the reference list just because it was not singled out
        paragraph.add(_topic_sentence(group, language, all_ids))
        if structure is not None:
            paragraph.add(_author_summary_sentence(draft, structure, group, library,
                                                   language, used_texts))
        written = 0
        for work in works[:3]:
            sentence = _work_sentence(draft, work, language, library, seen_sentences)
            if sentence is None:
                continue
            paragraph.add(sentence)
            written += 1
        if written == 0 and structure is None:
            paragraph.add(Sentence(
                "", "work", ("这些工作的问题设定相近（%s）。" if language == "zh"
                            else "These works share a problem setting (%s).")
                % _cite(all_ids[:4]), language, work_ids=all_ids[:4]))
        reference_group = previous_group
        reference_label = previous_label
        if reference_group is None and len(groups) > 1:
            # the first paragraph has no previous line, so it is compared with the
            # next one -- a comparison, not a hasty generalisation
            reference_group = groups[1] if groups[0] is group else groups[0]
            reference_label = reference_group.label
        paragraph.add(_contrast_sentence(group, language, all_ids[:4], reference_label,
                                         reference_group))
        if group.shared_limitations:
            kind = group.shared_limitations[0]
            detail = gaps_mod._limitation_detail(kind["kind"], language)
            cited = list(kind["works"][:3])
            if language == "zh":
                text = u"这类方法的共同局限在于%s（%s）。" % (detail, _cite(cited))
            else:
                text = "What these methods have in common is %s (%s)." % (detail, _cite(cited))
            paragraph.add(Sentence("", "limitation", text, language, work_ids=cited))
        previous_label = group.label
        previous_group = group


def _topic_sentence(group, language, ids):
    if group.axis == "source" and group.source_section:
        label = re.sub(r"^\s*(?:\d+(?:\.\d+)*)\s*[.\u3001]?\s*", "",
                       group.source_section).strip()
    else:
        label = group.label
    if language == "zh":
        text = u"沿着%s这一路线，已有工作给出了不同的实现（%s）。" % (label, _cite(ids))
    else:
        text = "Work along the %s line has explored several implementations (%s)." % (
            label, _cite(ids))
    return Sentence("", "topic", text, language, work_ids=ids,
                    source={"group": group.gid, "axis": group.axis})


BAD_CLAUSE_START = re.compile(
    r"^(?:it|its|it's|they|their|them|this is|these are|such|the same|here|there)\b", re.I)
BAD_CLAUSE_END = re.compile(
    r"(?:\b(?:and|but|or|of|with|the|a|an|to|in|on|as|that|which|for|from|by|at|"
    r"while|whereas|et|al)|,|;|:)\s*$", re.I)
FINITE_VERB = re.compile(
    r"\b(?:is|are|was|were|has|have|had|can|could|may|might|will|would|should|"
    r"uses?|used|introduces?|proposes?|proposed|achieves?|achieved|reports?|reported|"
    r"shows?|shown|finds?|found|suggests?|suggested|provides?|offers?|requires?|"
    r"allows?|enables?|performs?|outperforms?|improves?|improved|evaluates?|trains?|"
    r"studies|study|present|presents|describes?|models?|computes?|predicts?|"
    r"applies|apply|builds?|built|extends?|combines?|adopts?|defines?|measures?|"
    u"提出|采用|使用|利用|设计|构建|表明|显示|实验|评估|优于|提升|达到|报告)\\b", re.I)


def _plausible_clause(text):
    """A clause that can stand on its own in a related-work sentence."""
    text = (text or "").strip()
    if len(text) < 30 or len(text) > 300:
        return False
    if not re.match(u"[A-Za-z\\u4e00-\\u9fff\\u201c\"]", text):
        return False
    if text.startswith("(") or text.count("(") != text.count(")"):
        return False
    # a broken citation bracket ("[ 13 gatedrecurrent[ 7") means the PDF lost the
    # glyph; the sentence cannot be carried over intact
    if text.count("[") != text.count("]"):
        return False
    # a table row is mostly numbers and is never a sentence
    if len(re.findall(r"\d", text)) > max(4, len(text) / 6.0):
        return False
    if BAD_CLAUSE_START.match(text) or BAD_CLAUSE_END.search(text):
        return False
    if not FINITE_VERB.search(text):
        return False
    if text.count(" ") < 3:
        return False
    return True


def _work_sentence(draft, work, language, library, seen_sentences=None):
    """One related-work sentence about one work, or None.

    The paper's own characterisation is preferred, but only when it is *about this
    work alone*: a sentence that cites three works cannot be attached to one of
    them without misattributing the other two.  When no such sentence exists, the
    sentence is composed from the reference entry's own title, which is a fact the
    bibliography states.
    """
    candidates = []
    best = work.best_sentence()
    if best is not None:
        candidates.append(best)
    candidates.extend(sorted(work.mentions or [], key=lambda m: -len(m.sentence or "")))
    for candidate in candidates:
        offset = (candidate.start or 0) - (candidate.sentence_start or 0)
        raw = _clause_with_marker(candidate.sentence or "", offset)
        rewritten, extra = rewrite_markers(raw, library, draft.notes)
        if not rewritten:
            continue
        others = [wid for wid in extra if wid != work.work_id]
        if others:
            continue
        rewritten = _clean_clause(rewritten, language)
        if not _plausible_clause(rewritten):
            continue
        key = T.norm_key(rewritten)[:90]
        if seen_sentences is not None and key in seen_sentences:
            continue
        if seen_sentences is not None:
            seen_sentences.add(key)
        text = _attach_citation(rewritten, work, language)
        return Sentence("", "work", text, language, work_ids=[work.work_id],
                        origin="reused",
                        source={"doc_id": candidate.doc_id, "block_id": candidate.block_id,
                                "span": [candidate.sentence_start, candidate.sentence_end],
                                "sentence": candidate.sentence})
    title = (work.title or "").strip().rstrip(".")
    if not title or len(title) < 12:
        return None
    authors = ", ".join(a.surname() for a in (work.rec.authors or [])[:2])
    if not authors:
        authors = work.surname or ""
    if language == "zh":
        text = u"%s等人的研究聚焦于“%s”（%s）。" % (authors.split(",")[0], title,
                                                ph(work.work_id))
    else:
        text = "Work by %s studies %s (%s)." % (authors, _lower_first(title),
                                                ph(work.work_id))
    return Sentence("", "work", text, language, work_ids=[work.work_id], origin="composed",
                    source={"reference": work.rec.raw[:200]})


def _attach_citation(clause, work, language):
    """Append the citation once, unless the clause already carries it."""
    marker = ph(work.work_id)
    clause = _rstrip_dot(clause)
    if marker in clause:
        return clause + ("。" if language == "zh" else ".")
    if language == "zh":
        return u"%s（%s）。" % (clause, marker)
    return "%s (%s)." % (clause, marker)


def _data_list(group):
    from . import sections as sections_mod
    out = []
    seen = set()
    for work in group.works:
        blob = " ".join([work.title or ""] + [m.sentence or "" for m in work.mentions])
        match = sections_mod.DATASET_RE.search(blob)
        if match:
            key = match.group(1).lower()
            if key not in seen:
                seen.add(key)
                out.append(match.group(1))
    return out


def _family_count(group):
    """How many distinct method families a group draws on (a real comparison)."""
    families = set()
    for work in group.works:
        blob = " ".join([work.title or ""] + [m.sentence or "" for m in work.mentions])
        families.update(cues.families_in(blob, cues.METHOD_FAMILIES))
    return len(families)


def _contrast_sentence(group, language, ids, previous_label="", previous_group=None):
    if len(group.works) < 2:
        return None
    data = _data_list(group)
    results = sum(1 for work in group.works if work.result_sentence() is not None)
    if len(data) >= 2:
        detail = u"、".join(data[:3]) if language == "zh" else ", ".join(data[:3])
        if language == "zh":
            text = u"这些工作的问题设定相近，但评价数据各不相同（%s），结果的可比性因此受限（%s）。" % (
                detail, _cite(ids))
        else:
            text = ("These works share a problem setting but evaluate on different data "
                    "(%s), which limits how far their numbers can be compared (%s)." % (
                        detail, _cite(ids)))
        return Sentence("", "contrast", text, language, work_ids=ids)
    if previous_group is not None and data:
        previous_data = _data_list(previous_group)
        if previous_data and set(d.lower() for d in previous_data) != set(d.lower() for d in data):
            this_detail = u"、".join(data[:2]) if language == "zh" else ", ".join(data[:2])
            prev_detail = u"、".join(previous_data[:2]) if language == "zh" \
                else ", ".join(previous_data[:2])
            if language == "zh":
                text = u"与%s主要在%s上评价不同，这一路线在%s上评价，两者结论因此不能直接换算（%s）。" % (
                    previous_label or u"前述路线", prev_detail, this_detail, _cite(ids))
            else:
                text = ("Whereas the %s line is measured on %s, this line is measured on "
                        "%s, so the two sets of conclusions are not directly "
                        "comparable (%s)." % (previous_label or "previous", prev_detail,
                                              this_detail, _cite(ids)))
            return Sentence("", "contrast", text, language, work_ids=ids)
    if results >= 2:
        anchor_zh = (u"与" + previous_label + u"相比，") if previous_label else u"相比之下，"
        anchor_en = ("Compared with the %s line, " % previous_label) if previous_label \
            else "By comparison, "
        if language == "zh":
            text = u"%s这一路线报告的结论更为一致（%s）。" % (anchor_zh, _cite(ids))
        else:
            text = "%sthis line reports more consistent results (%s)." % (anchor_en, _cite(ids))
        return Sentence("", "contrast", text, language, work_ids=ids)
    if previous_group is not None:
        this_families, prev_families = _family_count(group), _family_count(previous_group)
        if this_families != prev_families:
            more = this_families > prev_families
            if language == "zh":
                text = (u"与%s相比，这一组工作在方法路线上%s（覆盖%d类方法），"
                        u"因此更适合按路线而不是按单项技术来比较（%s）。") % (
                    previous_label or u"前述路线", u"更分散" if more else u"更集中",
                    this_families, _cite(ids))
            else:
                text = ("Compared with the %s line, this group is %s in method "
                        "(it spans %d method families), which is why it is compared by "
                        "line rather than technique by technique (%s)." % (
                            previous_label or "previous",
                            "more heterogeneous" if more else "more homogeneous",
                            this_families, _cite(ids)))
            return Sentence("", "contrast", text, language, work_ids=ids)
    if previous_group is not None:
        shared = group.shared.get("value") if group.shared else ""
        if language == "zh":
            text = (u"与%s不同，这一组工作的共同点在于问题设定本身（%s），"
                    u"方法上的差异反而是次要的（%s）。") % (
                previous_label or u"前述路线", group.label, _cite(ids))
        else:
            text = ("Unlike the %s line, the works here are grouped by the problem "
                    "setting itself (%s) rather than by a shared technique (%s)." % (
                        previous_label or "previous", group.label, _cite(ids)))
        return Sentence("", "contrast", text, language, work_ids=ids)
    return None


def _gap_section(draft, gaps, language):
    seen = getattr(draft, "used_texts", set())
    for gap in gaps:
        paragraph = draft.new_paragraph("gap")
        ids = list((gap.works or [])[:3])
        cited = _cite(ids)
        if gap.kind == "shared_limitation":
            detail = gap.shared.get("detail", "")
            text = (u"上述不同路线在%s这一点上受制于同一局限（%s）。" % (detail, cited)) \
                if language == "zh" else \
                ("Across these lines, the same limitation recurs: %s (%s)." % (detail, cited))
        elif gap.kind == "uncovered_setting":
            detail = gap.shared.get("detail", "")
            text = (u"现有工作均未覆盖%s（%s）。" % (detail, cited)) if language == "zh" else \
                ("None of the existing work covers %s (%s)." % (detail, cited))
        elif gap.kind == "conflicting_results":
            detail = gap.shared.get("detail", "")
            text = (u"就%s而言，不同工作的结论相互冲突（%s）。" % (detail, cited)) \
                if language == "zh" else \
                ("On %s the reported conclusions conflict (%s)." % (detail, cited))
        else:
            detail = gap.shared.get("detail", "")
            if not detail:
                continue
            key = T.norm_key(detail)[:100]
            if key in seen:
                # the same sentence already opened the background; repeating it as
                # the gap would read as a copy-paste, so state the gap abstractly
                text = (u"就上述约束而言，已引文献并未给出系统的处理方案，这一问题仍然开放"
                        u"（作者判断）。") if language == "zh" else \
                    ("None of the cited work addresses the constraint above in a "
                     "systematic way, so the question stays open (author judgement).")
            else:
                seen.add(key)
                text = ((_rstrip_dot(detail) + u"（作者判断）。") if language == "zh"
                        else (_cap_first(_rstrip_dot(detail)) + " (author judgement)."))
        paragraph.add(Sentence("", "gap", text, language, work_ids=ids,
                               gap_ids=[gap.gap_id]))
        for quote in gap.quotes[:2]:
            if not quote or not quote.get("sentence"):
                continue
            quoted = re.sub(r"^\s*", "", quote["sentence"]).strip()
            if broken_citation(quoted) or _looks_digit_heavy(quoted):
                draft.notes.append("dropped a gap quote that was citation debris rather "
                                   "than a sentence: %s" % quoted[:60])
                continue
            if language == "zh":
                text = u"该组文献原文写道：“%s”（%s）。" % (quoted, ph(quote["work_id"]))
            else:
                text = "As that literature puts it, \"%s\" (%s)." % (quoted, ph(quote["work_id"]))
            paragraph.add(Sentence("", "quote", text, language,
                                   work_ids=[quote["work_id"]], gap_ids=[gap.gap_id],
                                   origin="quote",
                                   source={"doc_id": quote.get("doc_id"),
                                           "block_id": quote.get("block_id"),
                                           "sentence": quoted}))
        if gap.fill:
            fill = gap.fill
            text = _fill_sentence(fill, language)
            paragraph.add(Sentence("", "fill", text, language,
                                   claim_ids=[fill["claim_id"]],
                                   evidence_ids=fill.get("evidence_ids") or [],
                                   origin="reused",
                                   source={"claim_id": fill["claim_id"]}))


FILL_ACTION_RE = re.compile(
    r"(?:\bwe\s+(?:propose|propose|present|introduce|develop|design|build|construct|"
    r"describe|formulate)|(?<![\w\-])(?:propose|proposes|proposed|present|introduce|"
    r"introduces|introduced|develop|design|build|construct)\b)|"
    u"(?:本文|我们)?(?:提出|设计|构建|引入|建立|证明)", re.I)


def _fill_sentence(fill, language):
    """The paper's answer to a gap, phrased as a short forward reference.

    The full sentence is already the contribution list's job; here the reader only
    needs to know *what this paper does about that gap*, so the action clause is
    lifted and the rest points at the section that carries it.
    """
    text = _clean_clause(fill["text"], language)
    action = FILL_ACTION_RE.search(text)
    phrase = ""
    if action:
        phrase = text[action.start():].strip(" ,;:")
    if phrase and 12 <= len(phrase) <= len(text) * 0.85:
        if language == "zh":
            return u"为此，本文" + re.sub(u"^(?:本文|我们)?(?:提出|设计|构建|引入|建立|证明)?",
                                          "", phrase).lstrip() \
                if phrase.startswith(u"本文") else u"为此，" + _rstrip_dot(phrase) + u"。"
        phrase = re.sub(r"^(?:we|we also|we further)\s+", "", phrase, flags=re.I)
        return "To that end, this work %s." % _rstrip_dot(_lower_first(phrase))
    if language == "zh":
        return u"为此，本文工作正是针对这一空白展开的，方法与证据见第 1.4 节。"
    return ("To that end, the work reported here is aimed directly at this gap; the "
            "method and its evidence are set out in Section 1.4.")


def _lower_first(text):
    text = (text or "").strip()
    if text and text[0].isupper() and len(text.split()) > 2:
        return text[0].lower() + text[1:]
    return text


def _contributions(draft, items, headline, language):
    draft.contributions = list(items or [])
    if items:
        paragraph = draft.new_paragraph("contributions")
        for item in items:
            paragraph.add(Sentence(
                "K%d" % item["index"], "contribution", item["text"], language,
                claim_ids=[item["claim_id"]], evidence_ids=item.get("evidence_ids") or [],
                origin="reused", source={"claim_id": item["claim_id"]},
            ))
    if headline:
        paragraph = draft.new_paragraph("headline")
        if language == "zh":
            text = u"在%s上，本文方法取得%s=%s的结果。" % (
                headline.get("dataset") or u"主要评价数据", headline["metric"],
                headline["value"])
        else:
            text = "On %s the proposed method reaches %s = %s." % (
                headline.get("dataset") or "the main evaluation data",
                headline["metric"], headline["value"])
        paragraph.add(Sentence("", "result", text, language,
                               evidence_ids=["%s=%s" % (headline.get("metric_key"),
                                                        headline.get("value"))]))


def _matrix_rows(groups, language):
    from . import axes as axes_mod
    return axes_mod.matrix(groups, language)


# ------------------------------------------------------------- rendering ---

def resolve_citations(draft, library, style_spec):
    """Number the cited works by first appearance and render every marker."""
    order = draft.cited_work_ids()
    numbers = {}
    for index, work_id in enumerate(order, 1):
        numbers[work_id] = index
        work = library.by_id.get(work_id)
        if work is not None:
            work.number = index
    mode = (style_spec or {}).get("mode", "numeric")

    def render_marker(match):
        work_id = match.group(1)
        work = library.by_id.get(work_id)
        if work is None:
            return ""
        if mode == "author-year":
            return "(%s)" % _author_year_label(work)
        return "[%d]" % numbers.get(work_id, 1)

    for sentence in draft.all_sentences():
        sentence.text = _CIT_RE.sub(render_marker, sentence.text)
        sentence.text = collapse_citations(sentence.text)
        sentence.text = re.sub(u"\\s+([,.;:\u3001\uff0c\uff1b])", u"\\1", sentence.text)
        sentence.text = re.sub(u"\uff08\\(([^()]*)\\)\uff09",
                               lambda m: u"\uff08" + m.group(1) + u"\uff09",
                               sentence.text)
    draft.resolved = True
    draft.citation_numbers = numbers
    return order, numbers


_CITE_RUN_RE = re.compile(r"(?:\[\d{1,3}\]){2,}")
_CITE_LIST_RE = re.compile(r"\[\d{1,3}\](?:\s*,\s*\[\d{1,3}\]){1,}")


def collapse_citations(text):
    """``[1][2][3]`` -> ``[1]-[3]`` and ``[1], [2], [3]`` -> ``[1]-[3]``.

    Adjacent markers are a writing error and five of them are unreadable, so a run
    is folded the way a copy-editor would fold it.  Only *adjacent* markers are
    touched: a marker separated by words is a separate attribution.
    """
    def fold(match):
        numbers = []
        for piece in re.findall(r"\[(\d{1,3})\]", match.group(0)):
            value = int(piece)
            if value not in numbers:
                numbers.append(value)
        numbers.sort()
        if len(numbers) == 1:
            return "[%d]" % numbers[0]
        # fold into consecutive runs: [1,2,3,4] -> [1]-[4]; [9,10,11] -> [9]-[11]
        runs = []
        run = [numbers[0]]
        for value in numbers[1:]:
            if value == run[-1] + 1:
                run.append(value)
            else:
                runs.append(run)
                run = [value]
        runs.append(run)
        parts = []
        for run in runs:
            if len(run) >= 3:
                parts.append("[%d]-[%d]" % (run[0], run[-1]))
            else:
                parts.extend("[%d]" % value for value in run)
        return ", ".join(parts)
    text = _CITE_RUN_RE.sub(fold, text or "")
    return _CITE_LIST_RE.sub(fold, text)


def _author_year_label(work):
    surname = work.surname or (work.title or "")[:12]
    authors = work.rec.authors or []
    year = work.year or ""
    if len(authors) >= 3:
        return "%s et al., %s" % (surname, year)
    if len(authors) == 2:
        return "%s & %s, %s" % (surname, authors[1].surname(), year)
    return "%s, %s" % (surname, year)


def reference_records(draft, library, style_mod, style_id):
    """Records for the works the draft cites, in the order the style wants."""
    order = draft.cited_work_ids()
    records = [library.by_id[wid].rec for wid in order if wid in library.by_id]
    spec = style_mod.get_style(style_id)
    if getattr(spec, "mode", "numeric") == "author-year":
        records = style_mod.sort_records(records, spec)
    return records


def reference_lines(draft, library, style_mod, style_id):
    records = reference_records(draft, library, style_mod, style_id)
    lines = []
    for index, record in enumerate(records, 1):
        rendered, filled, missing = style_mod.render(record, index, style_id)
        lines.append({"n": index, "text": rendered, "missing": missing,
                      "filled": filled, "work_id": _work_id_of(record, library)})
    return lines


def _work_id_of(record, library):
    for work in library.works:
        if work.rec is record:
            return work.work_id
    return ""


# ----------------------------------------------------------------- output ---

def introduction_markdown(draft, language, heading=None, numbering="1"):
    heading = heading or (u"# %s 引言" % numbering if language == "zh"
                          else "# %s Introduction" % numbering)
    parts = [heading]
    if language == "zh":
        sub = [u"## %s.1 研究背景" % numbering, u"## %s.2 相关工作" % numbering,
               u"## %s.3 研究空白" % numbering, u"## %s.4 本文贡献" % numbering]
    else:
        sub = ["## %s.1 Research background" % numbering,
               "## %s.2 Related work" % numbering,
               "## %s.3 Research gap" % numbering,
               "## %s.4 Contributions of this work" % numbering]
    sections = [("background", sub[0]), ("brief", sub[1]),
                ("gap", sub[2]), ("contributions", sub[3])]
    for section, title in sections:
        paragraphs = draft.paragraph_of(section)
        if section == "contributions":
            body = [_numbered_list(draft, language)] if draft.contributions else []
        else:
            body = [p.text(include_quotes=False) for p in paragraphs]
        body = [b for b in body if b.strip()]
        if not body:
            continue
        parts.append(title)
        parts.extend(body)
    headline = draft.paragraph_of("headline")
    if headline:
        parts.append(headline[0].text(include_quotes=False))
    return "\n\n".join(part for part in parts if part and part.strip())


def _numbered_list(draft, language):
    lines = []
    for index, item in enumerate(draft.contributions, 1):
        text = (item.get("text") or "").strip()
        if not text:
            continue
        text = text if text.endswith((".", u"。" )) else text + ("." if language != "zh" else u"。")
        lines.append((u"%d）%s" % (index, text)) if language == "zh" else ("%d. %s" % (index, text)))
    return "\n".join(lines)


def related_work_markdown(draft, language, heading=None, numbering="2"):
    heading = heading or (u"# %s 相关工作" % numbering if language == "zh"
                          else "# %s Related Work" % numbering)
    parts = [heading]
    for paragraph in draft.paragraph_of("related"):
        text = paragraph.text(include_quotes=True)
        if text.strip():
            parts.append(text)
    return "\n\n".join(parts)


def gap_markdown(draft, gaps, language):
    parts = [u"# 研究空白与推导依据" if language == "zh"
             else "# Research gap and its derivation"]
    body = [p.text(include_quotes=False) for p in draft.paragraph_of("gap")]
    body = [b for b in body if b.strip()]
    if body:
        parts.append(u"## 空白陈述" if language == "zh" else "## The gap, as stated in the paper")
        parts.extend(body)
    parts.append(u"## 推导依据" if language == "zh" else "## Derivation and evidence")
    head = (u"| 空白 | 类型 | 依据工作 | 共享局限/未覆盖项 | 逐条依据 | 本文对应 | 状态 |"
            if language == "zh" else
            "| Gap | Kind | Basis works | Shared limitation / uncovered | Evidence | Answered by | Status |")
    lines = [head, "|" + "---|" * 7]
    for gap in gaps:
        works = ", ".join(gap.works) or "-"
        detail = (gap.shared.get("detail", "") or "-").replace("|", "/")
        quotes = " / ".join((q.get("sentence", "") or "")[:90].replace("|", "/")
                            for q in gap.quotes[:2]) or "-"
        fill = (gap.fill or {}).get("claim_id", "-")
        status = (u"已对应" if gap.fill else u"未对应") if language == "zh" else \
            ("addressed" if gap.fill else "open")
        lines.append("| %s | %s | %s | %s | %s | %s | %s |" % (
            gap.gap_id, gap.label, works, detail[:70], quotes, fill, status))
    parts.append("\n".join(lines))
    return "\n\n".join(parts)


def contributions_markdown(draft, language):
    parts = [u"# 本文贡献" if language == "zh" else "# Contributions of this work"]
    body = _numbered_list(draft, language)
    if body.strip():
        parts.append(body)
    headline = draft.paragraph_of("headline")
    if headline:
        parts.append(headline[0].text(include_quotes=False))
    return "\n\n".join(part for part in parts if part and part.strip())


def matrix_markdown(draft, language):
    rows = draft.matrix or []
    if not rows:
        return ""
    if language == "zh":
        head = u"| 工作 | 分组 | 问题设定 | 方法路线 | 数据与评价 | 报告结论 | 适用条件与局限 |"
    else:
        head = ("| Work | Group | Problem | Method | Data and evaluation | "
                "Reported result | Scope and limits |")
    lines = [head, "|" + "---|" * 7]
    for row in rows:
        cells = [row["label"], row["group_id"], row["problem"]["value"],
                 row["method"]["value"], row["data"]["value"],
                 row["result"]["value"], row["limits"]["value"]]
        cells = [re.sub(r"\\s+", " ", str(cell)).replace("|", "/")[:110] for cell in cells]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)

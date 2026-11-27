"""Turn a section's sentences into evidence candidates for the note slots.

This is the part that makes the note *about this paper*: every slot value in the
seed is one or more sentences that the paper itself uses for that move, chosen by
bilingual cue phrases and by what the section's role promises.  Nothing is
paraphrased and nothing is invented; a slot with no sentence above the cue
threshold stays empty and becomes a documented gap.

Each candidate carries a full anchor (page, block id, bbox, character span,
verbatim quote) so it can be verified later against the PDF, and so the model
that writes the final note can cite the exact sentence it read.
"""

from __future__ import annotations

import re

from . import model as M

MAX_SENTENCES_PER_SECTION = 500
SLOT_KEEP = 4             # candidates kept per slot (the worksheet shows all)
SLOT_STRONG = 1.5         # cue score for "supported"
SLOT_WEAK = 0.55          # cue score for "weak"

# Which slots a role is expected to carry strongly.  Used as a small bonus, not
# as a filter, because papers do not always follow their own headings.
ROLE_AFFINITY = {
    "purpose": {"abstract", "introduction", "related_work", "unknown"},
    "method": {"method", "experiments", "abstract", "introduction"},
    "result": {"results", "experiments", "abstract", "conclusion"},
    "conclusion": {"conclusion", "discussion", "results", "abstract"},
    "conditions": {"method", "results", "experiments", "limitations"},
    "limitation": {"limitations", "discussion", "conclusion"},
    "future_work": {"conclusion", "limitations", "discussion"},
    "data": {"experiments", "method", "results"},
}

_REFERENCE_LINE = re.compile(r"^\s*(?:\[\d+\]|\d+\.\s+[A-Z][a-z]+,|\u2022?\s*References?)")
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_URLISH = re.compile(r"https?://|www\.|@[\w.]+\.\w+")

# Page-one furniture: copyright, licence, arXiv stamps, author footnotes.  It is
# text from the paper, but it is not part of the argument, and letting it into a
# note slot produces a confident sentence about a licence instead of a paper.
_BOILERPLATE = re.compile(
    r"(?i)(?:copyright|\u00a9|all rights reserved|permission to (?:make|use|copy)|"
    r"hereby grants|provided proper attribution|reproduce the tables|"
    r"arxiv:\s?\d|preprint|under review|accepted (?:at|to)|"
    r"work (?:was )?(?:performed|done) while|equal contribution|"
    r"corresponding author|e-?mail|@[a-z0-9-]+\.(?:com|edu|org|cn)|"
    r"proceedings of the|conference on|license|licence|"
    r"https?://\S+\.(?:pdf|zip)|^\s*[*\u2217\u2020\u2021]\s*$)")


def _is_boilerplate(text, block):
    if (block or {}).get("kind") in ("meta",):
        return True
    if _BOILERPLATE.search(text or ""):
        return True
    # a block that is mostly names and star marks is an author/affiliation line
    letters = len(re.findall(r"[A-Za-z\u4e00-\u9fff]", text or ""))
    stars = len(re.findall(r"[*\u2217\u2020\u2021]", text or ""))
    if stars >= 2 and letters < 120:
        return True
    return False


def anchor_of(sentence, block):
    return {
        "page": block["page"],
        "block_id": block["id"],
        "bbox": block.get("bbox"),
        "span": [sentence["start"], sentence["end"]],
        "quote": sentence["text"],
    }


def anchor_id(anchor):
    return f"{anchor.get('block_id')}#{anchor.get('span', [0, 0])[0]}"


def _is_label_list(text):
    """Figure axis labels read as "NSP Mask LM Mask LM MNLI NER SQuAD".

    A run of capitalised tokens with no sentence structure is a label, not a
    claim; letting it into a slot produces a note that says nothing.
    """
    words = re.findall(r"[A-Za-z][A-Za-z\-]{0,}", text or "")
    if len(words) < 3:
        return False
    uppers = sum(1 for w in words if w[:1].isupper())
    return uppers / float(len(words)) > 0.6


def gather_sentences(section, block_index, limit=MAX_SENTENCES_PER_SECTION):
    """Sentences of a section in reading order, with block context attached."""
    out = []
    for bid in section.get("subtree_block_ids") or []:
        block = block_index.get(bid)
        if not block:
            continue
        kind = (block.get("kind") or "paragraph")
        if kind == "table":
            # the table's cells are already a structured object on the section;
            # its flattened text would read as a run-on sentence
            continue
        text = block.get("text") or ""
        if _REFERENCE_LINE.match(text):
            continue
        if len(text) < 200 and _URLISH.search(text) and \
                M.cue_score(text, M.REPRO_CUES) < 0.4:
            # a bare link is navigation, not prose -- but a code-availability
            # sentence that happens to contain a link is prose, and matters
            continue
        if _is_boilerplate(text, block):
            continue
        for s in M.split_sentences(text):
            if len(s["text"]) < 12:
                continue
            if _is_label_list(s["text"]):
                continue
            nums = M.numbers_in(s["text"])
            out.append({
                "text": s["text"],
                "start": s["start"],
                "end": s["end"],
                "block": block,
                "page": block["page"],
                "block_id": block["id"],
                "kind": M.sentence_kind(s["text"]),
                "numbers": nums,
                "has_number": bool(nums),
                "has_metric": bool(M.METRIC_RE.search(s["text"])),
                "has_dataset": bool(M.DATASET_RE.search(s["text"])),
                "is_caption": kind == "caption",
                "pos": len(out),
            })
            if len(out) >= limit:
                return out
    return out


def score_sentence(sent, slot, role):
    """Rank a sentence for a slot.  A bonus may never manufacture evidence:
    the sentence has to carry a cue for the move first, and only then do role,
    numbers and position make it a better choice than its neighbours."""
    text = sent["text"]
    if sent.get("is_caption") and slot in ("conclusion", "purpose", "conditions",
                                           "limitation", "future_work"):
        return -1.0          # a caption names a figure; it does not conclude
    cue = M.cue_score(text, M.CUES.get(slot, []))
    if slot == "result":
        if sent["has_metric"]:
            cue = max(cue, 1.3)
        elif sent["has_number"]:
            cue = max(cue, 1.0)
    if slot == "data" and sent["has_dataset"]:
        cue = max(cue, 1.2)
    if slot == "future_work" and M.cue_score(text, M.CUES["future_work"]) >= 0.5:
        cue = max(cue, M.cue_score(text, M.CUES["future_work"]))
    if cue < 0.45:
        return -1.0
    score = cue
    if role in ROLE_AFFINITY.get(slot, set()):
        score += 0.6
    if slot == "result" and sent["has_metric"]:
        score += 0.4
    if slot == "result" and M.cue_score(text, M.CUES["future_work"]) >= 0.5:
        score -= 1.2         # "future work will…" is not a finding
    if slot == "conditions" and not re.search(r"\d", text) \
            and M.cue_score(text, M.CUES["conditions"]) < 1.0:
        score -= 1.0
    # Length shaping: a 12-character fragment is not evidence, a 900-character
    # block-sized sentence is usually several sentences the splitter missed.
    n = len(text)
    if n < 25:
        score -= 1.4
    elif n > 700:
        score -= 0.6
    elif 45 <= n <= 420:
        score += 0.2
    # Lead sentences are where a section states what it is for.
    if sent["pos"] == 0:
        score += 0.5
    elif sent["pos"] <= 2:
        score += 0.2
    if sent.get("is_caption"):
        score -= 0.5        # a caption names a figure; it rarely states the claim
    if _YEAR.search(text) and not re.search(r"(?:19|20)\d{2}\s*(?:and|to)\s*(?:19|20)\d{2}", text):
        # a lone year is usually a citation, not a finding
        score -= 0.3
    return round(score, 3)


def _dedupe(cands, threshold=0.72):
    kept = []
    for c in cands:
        dup = False
        for k in kept:
            if M.jaccard(c["text"], k["text"]) >= threshold:
                dup = True
                break
            if M.squash(c["text"]) and M.squash(c["text"]) in M.squash(k["text"]):
                dup = True
                break
        if not dup:
            kept.append(c)
    return kept


def slot_candidates(sentences, slot, role, keep=SLOT_KEEP):
    scored = []
    for sent in sentences:
        s = score_sentence(sent, slot, role)
        if s < SLOT_WEAK:
            continue
        scored.append((s, sent))
    scored.sort(key=lambda x: (-x[0], x[1]["pos"]))
    out = []
    for s, sent in scored:
        anchor = anchor_of(sent, sent["block"])
        out.append({
            "anchor_id": anchor_id(anchor),
            "anchor": anchor,
            "text": sent["text"],
            "score": s,
            "kind": sent["kind"],
            "confidence": "supported" if s >= SLOT_STRONG else "weak",
            "numbers": [n["core"] for n in sent["numbers"]][:8],
        })
    return _dedupe(out)[:keep]


def key_point_candidates(sentences, role, limit=6):
    """Sentences worth keeping whole: numbers, definitions, contributions,
    limitations.  Ranked by how much they would be cited, not by cue volume."""
    weights = {"number": 2.2, "definition": 2.0, "contribution": 1.8,
               "limitation": 1.8, "data": 1.5, "method": 1.2, "claim": 0.8}
    scored = []
    for sent in sentences:
        text = sent["text"]
        base = weights.get(sent["kind"], 0.8)
        base += 0.4 if 40 <= len(text) <= 420 else -0.4
        if sent["has_number"] and sent["has_metric"]:
            base += 0.8
        if M.HP_RE.search(text):
            base += 0.4
        if M.cue_score(text, M.CONTRIB_CUES) >= 1.0:
            base += 0.5
        scored.append((round(base, 3), sent))
    scored.sort(key=lambda x: (-x[0], x[1]["pos"]))
    out = []
    for s, sent in scored:
        anchor = anchor_of(sent, sent["block"])
        out.append({"anchor_id": anchor_id(anchor), "anchor": anchor,
                    "text": sent["text"], "score": s, "kind": sent["kind"],
                    "confidence": "supported", "numbers": [n["core"] for n in sent["numbers"]][:8]})
    return _dedupe(out)[:limit]


_PAPER_SELF = re.compile(r"(?i)\b(?:our|we|us|this (?:paper|work|study|approach|method|model)|"
                         r"the proposed|the model|the method|the approach)\b")


def limitation_candidates(sentences, keep=6):
    """Limitations of *this* paper, not of the world.

    A sentence that discusses a restricted variant of the method is not a
    limitation of the paper, so a candidate has to talk about the work itself
    ("our", "we", "this paper") unless it uses the word limitation outright.
    """
    out = []
    for sent in sentences:
        text = sent["text"]
        lim = M.cue_score(text, M.CUES["limitation"])
        fut = M.cue_score(text, M.CUES["future_work"])
        if max(lim, fut) < 0.45:
            continue
        if not _PAPER_SELF.search(text) and not re.search(
                r"(?i)\b(?:limitation|drawback|shortcoming|weakness)\b|局限|不足", text):
            continue
        anchor = anchor_of(sent, sent["block"])
        out.append({"anchor_id": anchor_id(anchor), "anchor": anchor, "text": text,
                    "kind": "limitation" if lim >= fut else "future_work",
                    "score": round(max(lim, fut), 3), "confidence": "supported"})
    out.sort(key=lambda c: -c["score"])
    return _dedupe(out)[:keep]


def _role_default(sentences, slot, exclude=()):
    """A slot the section role promises but whose cues never fired.

    "7 Conclusion" often opens with the claim and never says "in conclusion".
    Rather than record the field as missing, the section's own sentence that best
    fits the slot positionally is offered, marked `role-default` in `kind`, so a
    reader knows it was chosen by position, not by wording.

    `exclude` carries the hashes of sentences another slot already used: four
    identical lines in four slots would look like a summary and be worth less
    than one line plus an honest gap.
    """
    pool = [s for s in sentences
            if not s.get("is_caption")
            and s["kind"] not in ("limitation", "future_work")
            and 40 <= len(s["text"]) <= 500]
    if not pool:
        pool = [s for s in sentences
                if not s.get("is_caption") and 25 <= len(s["text"]) <= 600]
    pool = [s for s in pool if M.squash(s["text"])[:140] not in set(exclude or ())]
    if not pool:
        return None
    pick = pool[0]
    if slot == "purpose":
        # the purpose of a section is what it introduces, so prefer the sentence
        # that says what was done over the one that says what was wrong before
        for test in (lambda s: M.cue_score(s["text"], M.CONTRIB_CUES) >= 0.6,
                     lambda s: M.cue_score(s["text"], M.CUES["method"]) >= 0.6,
                     lambda s: s["has_metric"]):
            hit = [s for s in pool if test(s)]
            if hit:
                pick = hit[0]
                break
    elif slot == "result":
        for test in (lambda s: s["has_metric"] and s["has_number"],
                     lambda s: s["has_number"]):
            hit = [s for s in pool if test(s)]
            if hit:
                pick = hit[0]
                break
    elif slot == "conclusion":
        # a conclusion closes with its claim, so the last qualifying sentence is
        # a better positional guess than the first
        for test in (lambda s: M.cue_score(s["text"], M.CUES["conclusion"]) >= 0.5,
                     lambda s: s["has_metric"] and s["has_number"],
                     lambda s: s["has_metric"]):
            hit = [s for s in pool if test(s)]
            if hit:
                pick = hit[-1]
                break
    elif slot == "method":
        hit = [s for s in pool if M.cue_score(s["text"], M.CUES["method"]) >= 1.0]
        if hit:
            pick = hit[0]
    anchor = anchor_of(pick, pick["block"])
    return {"anchor_id": anchor_id(anchor), "anchor": anchor, "text": pick["text"],
            "score": 0.0, "kind": "role-default", "confidence": "supported",
            "numbers": [n["core"] for n in pick["numbers"]][:8]}


def role_default_slots(role):
    return list(M.ROLE_SLOT_DEFAULTS.get(role, M.ROLE_SLOT_DEFAULTS["unknown"]))


def section_evidence(section, block_index):
    """Everything the seed and the worksheet need from one section.

    A section's own prose is searched before its subsections': "3 Model
    Architecture" should be summarised by its own opening paragraph, and the
    detail belongs to 3.1, 3.2, ...  When a slot has nothing in the own text, the
    subtree is used, which is what makes a heading-only parent still answerable.
    """
    own_sentences = gather_sentences(
        {"subtree_block_ids": section.get("block_ids") or []}, block_index)
    subtree_sentences = gather_sentences(section, block_index)
    if len(own_sentences) == len(subtree_sentences):
        subtree_sentences = []
    role = section.get("role") or "unknown"

    def pick(slot, fn):
        cands = fn(own_sentences)
        if not cands and subtree_sentences:
            cands = fn(subtree_sentences)
        return cands

    slots = {}
    for slot in ("purpose", "method", "result", "conclusion", "conditions", "data"):
        slots[slot] = pick(slot, lambda pool, s=slot: slot_candidates(pool, s, role))
    lim = pick("limitation", limitation_candidates)
    slots["limitation"] = [c for c in lim if c.get("kind") == "limitation"]
    slots["future_work"] = [c for c in lim if c.get("kind") == "future_work"]
    sentences = subtree_sentences or own_sentences
    return {
        "sentences": len(sentences),
        "slots": slots,
        "sentences_pool": sentences,
        "key_points": key_point_candidates(sentences, role),
        "numbers": [n for s in sentences for n in s["numbers"]][:120],
        "metrics": sorted({m.group(0) for s in sentences for m in M.METRIC_RE.finditer(s["text"])}),
        "datasets": sorted({(m.group(0) if m.lastindex is None else m.group(0))
                            for s in sentences for m in M.DATASET_RE.finditer(s["text"])}),
    }


def global_sentences(sections, block_index, include_appendix=False):
    out = []
    for sec in sections:
        if not sec.get("include_in_notes"):
            continue
        if sec.get("role") == "appendix" and not include_appendix:
            continue
        out.extend(gather_sentences(sec, block_index))
    return out


def best_in(sentences, slot, role=None, keep=3, roles=None):
    """Slot candidates over a free sentence pool (used by the paper card)."""
    if roles is not None:
        sentences = [s for s in sentences if s.get("_section_role") in roles]
    cands = slot_candidates(sentences, slot, role or "unknown", keep=keep)
    return cands

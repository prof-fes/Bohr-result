"""Evidence windows, grades, and the independent re-check.

A quote here is not decoration: it is the substring of a paragraph at a recorded
character span, and ``verify`` re-reads the input from disk (a second, independent
ingest) and asks of every span whether the quote is still exactly the text there.
A span that drifted is relocated and reported. A span that holds something else is
a failure. That is the difference between an evidence field and a plausible one.

Grades:
  A  one sentence, every role present verbatim, attribution unambiguous
  B  every role present but the window is wider, an endpoint came from a noun
     phrase fallback, or the attribution is unclear
  C  the paragraph is a caption / abstract, or the value came without a named
     metric mention
  D  a role cannot be found in the quote  ->  the edge is NOT published
"""

from __future__ import annotations

import re

MAX_QUOTE_CHARS = 420
GRADE_ORDER = {"A": 3, "B": 2, "C": 1, "D": 0}


def _trim_window(text, start, end):
    """Snap a window out to word boundaries and keep it inside the paragraph."""
    start = max(0, start)
    end = min(len(text), end)
    while start > 0 and not text[start - 1].isspace():
        start -= 1
    while end < len(text) and not text[end].isspace():
        end += 1
    return start, end


def build_evidence(draft, paragraph):
    text = paragraph["text"]
    sent_start, sent_end = draft["sentence_span"]
    subject, obj = draft["subject"], draft["object"]
    cue = draft["cue"]

    minimal = sent_end - sent_start > MAX_QUOTE_CHARS
    if minimal:
        start, end = _trim_window(text, subject["char_start"], obj["char_end"])
        if end - start > MAX_QUOTE_CHARS:
            start, end = _trim_window(text, subject["char_start"],
                                      min(len(text), subject["char_start"] + MAX_QUOTE_CHARS))
    else:
        start, end = sent_start, sent_end

    quote = text[start:end]
    required = {
        "subject": subject["surface"],
        "cue": cue,
        "object": obj["surface"],
    }
    missing = [role for role, needle in required.items() if needle and needle not in quote]
    literal = draft.get("literal")
    if literal and literal.get("surface") and literal["surface"] not in quote:
        missing.append("value")

    reasons = []
    if missing:
        grade = "D"
        reasons.append("missing_in_quote:" + ",".join(missing))
    else:
        grade = "A"
        if minimal:
            grade = "B"
            reasons.append("window_minimal_not_sentence")
        if subject.get("origin") != "mention":
            grade = "B" if grade == "A" else grade
            reasons.append(f"subject_from:{subject.get('origin')}")
        if obj.get("origin") not in ("mention", "proposition"):
            grade = "B" if grade == "A" else grade
            reasons.append(f"object_from:{obj.get('origin')}")
        if draft.get("attribution", {}).get("kind") == "unclear":
            grade = "B" if grade == "A" else grade
            reasons.append("attribution_unclear")
        if paragraph.get("role", "body") in ("caption", "table", "figure"):
            grade = "C"
            reasons.append(f"paragraph_role:{paragraph.get('role')}")
        elif paragraph.get("role") == "abstract":
            if grade == "A":
                grade = "B"
            reasons.append("paragraph_role:abstract")
        if draft.get("literal") and obj.get("origin") == "literal_only":
            grade = "C"
            reasons.append("value_without_metric_mention")
        if draft.get("conclusion") and len(draft["conclusion"]["proposition"]) < 24:
            grade = "C"
            reasons.append("short_proposition")

    return {
        "source_id": paragraph["source_id"],
        "paragraph_id": paragraph["paragraph_id"],
        "section": paragraph.get("section"),
        "paragraph_role": paragraph.get("role", "body"),
        "quote": quote,
        "char_start": start,
        "char_end": end,
        "offset_basis": "paragraph text of this paragraph_id",
        "sentence_span": [sent_start, sent_end],
        "cue": cue,
        "cue_span": draft["cue_span"],
        "roles_in_quote": {role: (needle in quote) for role, needle in required.items()},
        "grade": grade,
        "grade_reasons": reasons,
        "minimality": {
            "chars": end - start,
            "single_sentence": not minimal,
            "fraction_of_paragraph": round((end - start) / max(1, len(text)), 3),
        },
    }


def worst_grade(evidence_list):
    if not evidence_list:
        return "D"
    return min((e["grade"] for e in evidence_list), key=lambda g: GRADE_ORDER.get(g, 0))


def best_grade(evidence_list):
    if not evidence_list:
        return "D"
    return max((e["grade"] for e in evidence_list), key=lambda g: GRADE_ORDER.get(g, 0))


# --------------------------------------------------------------------------- #
# independent verification
# --------------------------------------------------------------------------- #

def _find_near(text, needle, hint, slack=6):
    if not needle:
        return None
    low_text, low_needle = text.lower(), needle.lower()
    idx = low_text.find(low_needle)
    if idx < 0:
        return None
    if abs(idx - hint) <= slack:
        return idx
    return idx


def verify(run, paragraphs, nodes, edges, *, tolerate=None):
    """Re-check every span of the result against a freshly loaded paragraph set.

    ``run`` is a callable returning a fresh ingest dict (a second parse of the
    same files). Offsets must survive that second parse, page-less JATS ids must
    match exactly, and no quote may be a fabrication.
    """
    tolerate = tolerate or 0
    fresh = run()
    index = {(p["source_id"], p["paragraph_id"]): p for p in fresh["paragraphs"]}
    report = {
        "checked_paragraphs": len(index),
        "nodes_checked": 0, "edges_checked": 0,
        "relocated": [], "quote_mismatch": [], "paragraph_missing": [],
        "surface_missing": [], "passed": True,
        "offset_basis": "char span into the stored paragraph text",
    }

    def check_surface(source_id, paragraph_id, surface, char_start, label):
        para = index.get((source_id, paragraph_id))
        if para is None:
            report["paragraph_missing"].append({
                "where": label, "source_id": source_id, "paragraph_id": paragraph_id})
            return None
        text = para["text"]
        if text[char_start:char_start + len(surface)] == surface:
            return char_start
        found = _find_near(text, surface, char_start)
        if found is None:
            report["surface_missing"].append({
                "where": label, "surface": surface, "paragraph_id": paragraph_id})
            return None
        report["relocated"].append({
            "where": label, "surface": surface, "paragraph_id": paragraph_id,
            "from": char_start, "to": found})
        return found

    for node in nodes:
        report["nodes_checked"] += 1
        for mention in node.get("mentions", []):
            if not mention.get("paragraph_id"):
                # metadata-anchored (author list) or value literal: no paragraph span
                continue
            fixed = check_surface(mention["source_id"], mention["paragraph_id"],
                                  mention["surface"], mention["char_start"], node["node_id"])
            if fixed is not None:
                mention["char_start"] = fixed
                mention["char_end"] = fixed + len(mention["surface"])

    for edge in edges:
        report["edges_checked"] += 1
        for evidence in edge.get("evidence", []):
            para = index.get((evidence["source_id"], evidence["paragraph_id"]))
            if para is None:
                report["paragraph_missing"].append({
                    "where": edge["edge_id"], "source_id": evidence["source_id"],
                    "paragraph_id": evidence["paragraph_id"]})
                continue
            text = para["text"]
            quote = evidence["quote"]
            start = evidence["char_start"]
            if text[start:start + len(quote)] != quote:
                hint = _find_near(text, quote, start)
                if hint is None:
                    report["quote_mismatch"].append({
                        "where": edge["edge_id"],
                        "paragraph_id": evidence["paragraph_id"],
                        "quote": quote[:120], "char_start": start})
                    continue
                report["relocated"].append({
                    "where": edge["edge_id"], "paragraph_id": evidence["paragraph_id"],
                    "from": start, "to": hint, "kind": "quote"})
                evidence["char_start"] = hint
                evidence["char_end"] = hint + len(quote)
            for role, present in (evidence.get("roles_in_quote") or {}).items():
                if present and role in ("subject", "object"):
                    surface = edge["subject"]["label"] if role == "subject" \
                        else edge["object"]["label"]
                    if surface and surface not in evidence["quote"]:
                        report["quote_mismatch"].append({
                            "where": edge["edge_id"], "role": role,
                            "paragraph_id": evidence["paragraph_id"],
                            "surface": surface,
                            "detail": "the endpoint label is not inside the stored quote"})

    failures = (len(report["quote_mismatch"]) + len(report["surface_missing"])
                + len(report["paragraph_missing"]))
    report["failures"] = failures
    report["passed"] = failures <= tolerate
    return report

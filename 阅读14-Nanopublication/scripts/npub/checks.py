"""Quality gates: the reasons a claim is not yet usable, stated mechanically.

Every issue has a stable rule id, a severity and a reproducible trigger, so a
reviewer can re-run the same check on the same claim and get the same verdict.
The six failures the task names are here by name:

    too broad          Q9_too_broad
    insufficient       Q3_insufficient_evidence
    wrong direction    Q6_direction
    subject confusion  Q7_subject_confusion
    missing source     Q8_missing_source
    duplicates         Q10_duplicate / Q11_conflict

`atomicity()` is the other half: it is the explicit, per-claim test of whether the
claim is *one* independently checkable assertion, rather than a paragraph that
was called a claim.
"""

from __future__ import annotations

import re

from . import model as M
from . import relations as R

SEVERITY = {"error": 2, "warn": 1, "info": 0}

_ARTIFACT_SUBJECT = re.compile(
    r"^(?:table|tab\.|figure|fig\.|algorithm|equation|eq\.)\s*\d+", re.I)
_PRONOUN_ONLY = re.compile(r"^(?:it|this|these|those|they|them|such|there|其|这|该)$", re.I)
_DEMONSTRATIVE_SUBJECT = re.compile(
    r"^(?:such|these|those|this|the same|both|it|they|its|their)\b", re.I)
_VERBISH = re.compile(
    r"\b\w+(?:ed|es|s)\b\s+\w+\s+and\s+(?!its\b|this\b|these\b|those\b|as\b|is\b|"
    r"was\b|has\b|his\b|hers\b|ours\b|yours\b|theirs\b|us\b|less\b|thus\b)"
    r"\w+(?:ed|es|s)\b")
_UNIVERSAL = re.compile(r"\b(?:all|every|always|never|none|no|any)\b|所有|全部|任何", re.I)
# only wording that actually overclaims if the scope is left out
_OVERCLAIM = re.compile(
    r"\b(?:state[- ]of[- ]the[- ]art|best|unprecedented|superior to all|"
    r"outperforms all|solves|proves|guarantees|first (?:to|model|work)|"
    r"significantly better)\b|最优|最佳|首次|第一个|证明了|解决了", re.I)
_SUPERLATIVE = _OVERCLAIM
_WEAK_COPULA = {"hasProperty", "isA", "definedAs"}


def _predicate_ids(text, vocab):
    """Distinct strong predicates expressed by the claim's own wording.

    A participle ("based on", "improving", "compared with") modifies a noun and
    does not make the claim compound; it only counts when it is the only
    predicate there is.
    """
    if not text or vocab is None:
        return []
    finite, participles = [], []
    taken = []                     # (start, end) of accepted cue matches
    for cue, rel, neg in vocab.cue_index():
        if rel.get("predicate") is False or rel.get("weak"):
            continue
        if rel.get("id") in _WEAK_COPULA:
            continue
        m = re.search(rf"(?<![A-Za-z]){re.escape(cue)}(?![A-Za-z])", text, re.I)
        if not m:
            continue
        start, end = m.start(), m.end()
        # a shorter cue inside a longer one ("trained" inside "trained on") is the
        # same verb phrase, not a second predicate
        if any(start >= s and end <= e for s, e in taken):
            continue
        taken.append((start, end))
        head = cue.split()[0].lower()
        if head.endswith(("ment", "tion", "sion", "ance", "ence", "ness", "ity")):
            continue            # a nominalisation ("improvement") is not a predicate
        target = participles if head.endswith(("ing", "ed", "en")) else finite
        target.append(rel.get("id"))
    ids = finite if len(set(finite)) >= 1 else participles
    return sorted(set(ids))


def atomicity(claim, vocab=None):
    """The six tests a claim has to pass to be called atomic.

    The tests look at the claim's *own* wording (`render`), not at whatever the
    evidence quote happens to contain: a quoted sentence may discuss two things
    while the claim states one.
    """
    text = (claim.get("render") or claim.get("text") or "").strip()
    subj = claim.get("subject") or {}
    obj = claim.get("object") or {}
    rel = claim.get("relation") or {}
    evidence = claim.get("evidence") or []
    qblock = claim.get("qualifiers") or {}

    tests = {}

    # 1. one predicate: no second verb in the subject+predicate region.  A verb
    # inside the object is a modifier ("a model that achieves ...") or a compound
    # that the `no_coordination` test below catches.
    surface = (rel.get("surface") or rel.get("cue") or "").strip()
    idx = text.find(surface) if surface else -1
    head = text[:idx + len(surface)] if idx >= 0 else text
    ids = _predicate_ids(head, vocab)
    if rel.get("id") and rel.get("id") not in ids:
        ids = ids + [rel.get("id")]
    tests["single_predicate"] = len(set(ids)) <= 1

    # 2. one subject, named
    slabel = (subj.get("label") or "").strip()
    tests["single_subject"] = bool(slabel) and not _PRONOUN_ONLY.match(slabel)

    # 3. one object (or an intransitive relation that does not need one)
    tests["single_object"] = bool((obj or {}).get("label")) or \
        not (rel.get("requires_object", True))

    # 4. no coordination of two predicates left inside the claim
    tests["no_coordination"] = not bool(_VERBISH.search(text)) and \
        ";" not in text and "；" not in text

    # 5. independently checkable: evidence is sufficient and locatable
    grade = claim.get("evidence_grade")
    tests["independent"] = bool(evidence) and grade in ("A", "B", "C") and \
        all(e.get("block_id") for e in evidence)

    # 6. scope stated when the wording is absolute
    absolute = bool(_UNIVERSAL.search(text) or _OVERCLAIM.search(text))
    scoped = any(k in qblock for k in ("dataset", "metric", "condition", "baseline"))
    tests["scoped"] = (not absolute) or scoped

    passed = sum(1 for v in tests.values() if v)
    return {
        "tests": tests,
        "passed": passed,
        "total": len(tests),
        "score": round(passed / float(len(tests)), 3),
        "atomic": passed == len(tests),
    }


def check_claim(claim, vocab=None, paper_meta=None):
    """All rule verdicts for one claim."""
    issues = []
    text = (claim.get("text") or "").strip()
    subj = claim.get("subject") or {}
    obj = claim.get("object") or {}
    rel = claim.get("relation") or {}
    ev = claim.get("evidence") or []
    primary = ev[0] if ev else {}
    quote = primary.get("quote") or ""
    grade = claim.get("evidence_grade")
    window = (claim.get("minimality") or {}).get("window_chars") or 0
    qblock = claim.get("qualifiers") or {}

    def add(rule, severity, message, fix=""):
        issues.append({"rule": rule, "severity": severity, "claim_id": claim.get("claim_id"),
                       "message": message, "fix_hint": fix})

    # Q1 -- the sentence was not really split
    if (claim.get("atomicity") or {}).get("tests", {}).get("single_predicate") is False:
        add("Q1_compound_claim", "error",
            "the claim carries more than one relation, so it is two assertions",
            "split at the coordinating clause and bind each half separately")
    if _VERBISH.search(claim.get("render") or ""):
        add("Q1_compound_claim", "error",
            "two finite verbs are coordinated inside one claim",
            "split into one predicate per claim")

    # Q2 -- a role is missing
    if not (subj.get("label") or "").strip():
        add("Q2_missing_role", "error", "no subject",
            "resolve the elided subject or drop the claim")
    if not (obj.get("label") or "").strip() and rel.get("requires_object", True):
        add("Q2_missing_role", "warn", "no object after the predicate",
            "the claim may be intransitive; state it as such")

    # Q3 -- evidence
    if grade == "D":
        add("Q3_insufficient_evidence", "error",
            "a required role is not inside the evidence span",
            "find a passage that contains subject, predicate and object together")
    if not quote:
        add("Q3_insufficient_evidence", "error", "the evidence has no quote",
            "bind the span to the block text")
    sup = M.numbers_supported(text, [quote])
    if not sup["ok"]:
        add("Q4_number_unbacked", "error",
            "numbers in the claim are absent from the evidence: " +
            ", ".join(u["raw"] for u in sup["unsupported"][:5]),
            "quote the sentence that contains the numbers, or drop them")

    # Q5 -- vocabulary coverage
    if rel.get("mapped") is False:
        add("Q5_relation_unmapped", "warn",
            f"predicate '{rel.get('cue')}' is not in the controlled vocabulary",
            "add a cue to config/relations.json or leave it as relatedTo")

    # Q6 -- direction
    s_span = ((subj.get("mention") or {}) or {}).get("span")
    o_span = ((obj.get("mention") or {}) or {}).get("span")
    if s_span and o_span and o_span[0] < s_span[0]:
        add("Q6_direction", "error",
            "the object mention precedes the subject mention; subject and object may "
            "be swapped",
            "check the passive construction and invert the triple")
    if "passive_inverted" in (claim.get("notes") or []) and rel.get("id") not in (
            "outperforms", "underperforms"):
        add("Q6_direction", "warn",
            "passive construction was normalised; verify the agent is the subject",
            "read the sentence once more")

    # Q7 -- subject confusion
    slabel = (subj.get("label") or "").strip()
    if _PRONOUN_ONLY.match(slabel):
        add("Q7_subject_confusion", "error",
            f"subject is the bare pronoun '{slabel}'",
            "resolve the antecedent before publishing")
    if subj.get("resolution") in ("pronoun", "elided", "relative") and \
            not (subj.get("antecedent") or {}).get("label"):
        add("Q7_subject_confusion", "warn",
            "subject was resolved from context without an antecedent",
            "keep the antecedent span on the claim")
    if _ARTIFACT_SUBJECT.match(slabel):
        add("Q7_subject_confusion", "warn",
            f"subject is the artifact '{slabel}', not the thing it talks about",
            "use the content of the table/figure as the subject and record the "
            "artifact as the evidence source")
    if _DEMONSTRATIVE_SUBJECT.match(slabel) and \
            not (subj.get("antecedent") or {}).get("label"):
        add("Q7_subject_confusion", "warn",
            f"subject starts with a demonstrative ('{slabel[:40]}') and no antecedent "
            f"was found",
            "resolve what it points at before publishing, or leave it unbound")
    if len(slabel.split()) > 14:
        # a long subject usually means the predicate was cut in two; only a
        # subject that contains a finite verb is a real confusion
        subject_has_verb = bool(_VERBISH.search(slabel)) or bool(
            re.search(r"\b(?:is|are|was|were|has|have|had|uses|used|shows?|showed)\b",
                      slabel))
        if subject_has_verb:
            add("Q7_subject_confusion", "warn",
                "the subject phrase contains a finite verb; it probably swallowed the "
                "predicate",
                "trim the subject to its head noun phrase")
        else:
            add("Q7_subject_confusion", "info",
                f"subject phrase is {len(slabel.split())} words long",
                "a shorter head noun phrase is easier to dereference")

    # Q8 -- source
    src = claim.get("source") or {}
    missing = [k for k in ("sha256", "page", "block_id") if not src.get(k)]
    if missing:
        add("Q8_missing_source", "error",
            "source metadata incomplete: " + ", ".join(missing),
            "record the document hash, page and block id on every claim")
    if not (src.get("title") or (paper_meta or {}).get("title")):
        add("Q8_missing_source", "warn", "the paper has no recovered title",
            "take the title from front matter or the first heading")

    # Q9 -- too broad
    wording = claim.get("render") or text
    absolutes = sorted(set(_UNIVERSAL.findall(wording)) | set(_OVERCLAIM.findall(wording)))
    if absolutes and not any(k in qblock for k in ("dataset", "metric", "condition",
                                                   "baseline")):
        add("Q9_too_broad", "warn",
            "absolute wording without a stated scope: " + ", ".join(absolutes[:5]),
            "attach the dataset/metric/condition the claim actually holds under")
    if (claim.get("scope") or "") == "unclear":
        add("Q14_scope_unclear", "info",
            "the claim's epistemic scope (this work / prior work) is not stated",
            "add an attribution or a section-role default")

    # Q10 / Q11 -- duplicates and conflicts
    if claim.get("also_stated_at"):
        add("Q10_duplicate", "info",
            f"the same assertion is stated in {len(claim['also_stated_at'])} other "
            f"place(s); they are kept as locations",
            "nothing to do: the merge already collapsed them")
    if claim.get("conflicts_with"):
        add("Q11_conflict", "warn",
            "the same subject+relation has a different object elsewhere in the paper",
            "report both and say which section each comes from; do not pick one")

    # Q12 -- the evidence is not minimal
    if window > 320:
        add("Q12_evidence_too_long", "warn",
            f"the evidence window is {window} characters",
            "quote the clause, not the paragraph")
    frac = (claim.get("minimality") or {}).get("window_fraction")
    if frac is not None and frac > 0.6 and window > 200:
        add("Q12_evidence_too_long", "warn",
            f"the evidence is {int(frac * 100)}% of the paragraph",
            "locate a tighter clause")

    if (claim.get("text_mode") or "") == "rendered":
        add("Q15_rendered_text", "info",
            "the claim text is a rendering of a clause with an elided subject",
            "the quote is still the evidence; keep both")

    return issues


def summarise(claims, issues):
    by_rule = {}
    by_sev = {"error": 0, "warn": 0, "info": 0}
    for i in issues:
        by_rule[i["rule"]] = by_rule.get(i["rule"], 0) + 1
        by_sev[i["severity"]] = by_sev.get(i["severity"], 0) + 1
    grades = {}
    for c in claims:
        g = c.get("evidence_grade")
        grades[g] = grades.get(g, 0) + 1
    atomic = sum(1 for c in claims if (c.get("atomicity") or {}).get("atomic"))
    clean = sum(1 for c in claims
                if not c.get("issues") or
                all(SEVERITY.get(i["severity"], 0) < 2 for i in c["issues"]))
    return {
        "claims": len(claims),
        "atomic_claims": atomic,
        "atomic_rate": round(atomic / float(len(claims)), 4) if claims else 0.0,
        "claims_without_fatal_issue": clean,
        "evidence_grades": grades,
        "issues_by_severity": by_sev,
        "issues_by_rule": dict(sorted(by_rule.items())),
        "bound": sum(1 for c in claims if c.get("status") == "bound"),
        "unbound": sum(1 for c in claims if c.get("status") == "unbound"),
        "conflicted": sum(1 for c in claims if c.get("status") == "conflicted"),
    }


def fatal(claim):
    return any(SEVERITY.get(i.get("severity"), 0) >= 2 for i in claim.get("issues") or [])

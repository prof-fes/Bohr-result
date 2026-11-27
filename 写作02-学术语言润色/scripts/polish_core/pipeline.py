"""The run: analyse a case, propose edits, guard every one, assemble results."""

from __future__ import annotations

import re
from pathlib import Path

from . import guard as guard_mod
from . import rules as rules_mod
from . import terms as terms_mod
from .textutil import (
    content_signature,
    has_cjk,
    jaccard,
    snippet,
    split_sentences,
    word_count,
)

EDITABLE_FULL = ("paragraph", "list_item", "caption")
EDITABLE_TERMS_ONLY = ("heading",)

# Which change types count as "style" work for the summary table.
TYPE_GROUPS = {
    "mechanics": "mechanics", "zh_mechanics": "mechanics", "spelling": "spelling",
    "grammar": "grammar", "style": "style", "colloquial": "register",
    "promotional": "register", "person": "register", "zh_style": "register",
    "terminology": "terminology", "draft": "model_draft",
}


class Run:
    """One polish run over one case."""

    def __init__(self, case, rulebook: rules_mod.RuleBook, options: dict | None = None):
        self.case = case
        self.rulebook = rulebook
        self.options = options or {}
        self.mode = self.options.get("mode", "polish")
        self.max_edits_per_sentence = int(self.options.get("max_edits_per_sentence", 12))
        self.allow_split = bool(self.options.get("allow_split", False))
        self.draft = self.options.get("draft") or {}
        self.sections = self.options.get("sections") or []

        self.glossary: dict = {"entries": [], "findings": [], "abbreviations": {"findings": [], "registry": {}}}
        self.known_vocabulary: set[str] = set()
        self.sentence_states: dict[str, dict] = {}
        self.changes: list[dict] = []
        self.proposals: list[dict] = []
        self._proposal_keys: set[tuple] = set()
        self.blocked: list[dict] = []
        self.uncertainty: list[dict] = []
        self.gaps: list[dict] = []
        self.findings: list[dict] = []
        self.notes: list[str] = []
        self.reverted = 0
        self.applied = 0

    # ------------------------------------------------------------------
    def analyze(self) -> None:
        case = self.case
        if not case.sentences:
            self.gaps.append({
                "kind": "no_text",
                "detail": "no readable prose was found in the case material",
                "action": "supply the manuscript as markdown, text, docx or a PDF with a text layer",
            })
            return
        self.glossary = terms_mod.build_glossary(case, case.sentences)
        self.known_vocabulary = set(content_signature(case.document_text, case.language))
        self.heading_blocks = {b["block_id"] for b in case.blocks if b["kind"] == "heading"}
        self.findings.extend(rules_mod.structural_findings(case.sentences, case.language))
        self.findings.extend(rules_mod.register_findings(case.sentences, case.language))
        for entry in self.glossary["entries"]:
            surfaces = [surface["surface"] for surface in entry["surfaces"]]
            case_only = [s for s in surfaces
                         if s != entry["canonical_surface"]
                         and s.lower() == entry["canonical_surface"].lower()]
            if case_only and not entry.get("case_autofix_allowed"):
                self.findings.append({
                    "kind": "term_case_variant",
                    "sentence_id": (entry.get("first_occurrence") or {}).get("sentence_id"),
                    "detail": "%s 同时写作 %s" % (entry["canonical_surface"], ", ".join(case_only)),
                    "severity": "low",
                    "suggestion": "大小写可能区分标题与正文；如需统一请改 glossary 指定写法",
                })
        if case.language == "mixed":
            self.uncertainty.append({
                "kind": "mixed_language",
                "detail": "the document mixes Chinese and Latin-script text; rules were chosen per sentence",
                "action": "confirm the target language for the polished version",
            })
        if case.language_detail.get("kana"):
            self.uncertainty.append({
                "kind": "third_language",
                "detail": "%d kana characters present; Japanese fragments are left untouched"
                          % case.language_detail["kana"],
                "action": "confirm whether the Japanese passages are quotations",
            })
        for entry in self.glossary["entries"]:
            if entry["origin"] == "provided" and not entry["occurrences"]:
                self.uncertainty.append({
                    "kind": "glossary_term_absent",
                    "detail": "provided term %r does not occur in the manuscript" % (
                        entry["en"] or entry["zh"]),
                    "action": "confirm the term is still needed, or check for a paraphrase in the text",
                })
        for finding in self.glossary["findings"]:
            if finding.get("severity") == "high":
                self.uncertainty.append({
                    "kind": finding["kind"],
                    "detail": finding["detail"],
                    "action": finding.get("action") or "needs an author decision",
                })
        for drift in terms_mod.cross_section_drift(self.glossary, case.sentences):
            self.findings.append({
                "kind": "terminology_drift",
                "sentence_id": None,
                "detail": "%s: %s" % (drift["term"], drift["detail"]),
                "severity": "medium",
                "suggestion": drift["action"],
            })

    # ------------------------------------------------------------------
    def _in_scope(self, sentence: dict) -> bool:
        if not self.sections:
            return True
        wanted = {s.strip().lower() for s in self.sections}
        haystack = (sentence.get("section_title") or "").lower()
        return any(w in haystack for w in wanted)

    def _block_kind(self, block_id: str) -> str:
        for block in self.case.blocks:
            if block["block_id"] == block_id:
                return block["kind"]
        return "paragraph"

    def _candidate_edits(self, sentence: dict) -> list[dict]:
        text = sentence["text"]
        protected = guard_mod.protected_tokens(text)
        kind = self._block_kind(sentence["block_id"])
        edits: list[dict] = []
        if kind in EDITABLE_FULL:
            rule_edits, proposals = self.rulebook.candidates(text, protected)
            edits.extend(rule_edits)
            for proposal in proposals:
                self._add_proposal(sentence, proposal)
            edits.extend(rules_mod.width_edits(text, protected))
        else:
            rule_edits, proposals = self.rulebook.candidates(text, protected)
            keep = {"mechanics", "zh_mechanics", "spelling", "terminology"}
            edits.extend(e for e in rule_edits if e["category"] in keep)
            for proposal in proposals:
                if proposal["category"] in keep:
                    self._add_proposal(sentence, proposal)
            edits.extend(rules_mod.width_edits(text, protected))

        if self.mode != "audit":
            term_edits = [
                e for e in terms_mod.consistency_edits(
                    self.glossary, [sentence], getattr(self, "heading_blocks", set()))
                if e["sentence_id"] == sentence["sentence_id"]
            ]
            edits.extend(e for e in term_edits if e["auto"])
            for proposal in term_edits:
                if not proposal["auto"]:
                    self._add_proposal(sentence, proposal)
            if kind in EDITABLE_FULL:
                abbrev = [
                    e for e in terms_mod.abbreviation_edits(self.glossary["abbreviations"], [sentence])
                    if e["sentence_id"] == sentence["sentence_id"]
                ]
                edits.extend(abbrev)
        if self.mode == "audit":
            edits = []
        return [e for e in edits if e.get("before", "") != e.get("after", "")]

    def _add_proposal(self, sentence: dict, proposal: dict) -> None:
        """Record a suggestion once per span.

        Two rule packs often propose different rewrites of the same phrase
        ("pretty" -> "reasonably" and -> "fairly"). Both are reasonable; showing
        both looks like indecision and doubles the review cost.
        """
        key = (sentence["sentence_id"], proposal["start"], proposal["end"])
        if key in self._proposal_keys:
            return
        self._proposal_keys.add(key)
        self.proposals.append(self._describe(sentence, proposal, applied=False))

    def _describe(self, sentence: dict, edit: dict, applied: bool) -> dict:
        return {
            "sentence_id": sentence["sentence_id"],
            "block_id": sentence["block_id"],
            "section_id": sentence["section_id"],
            "section": sentence["section_title"],
            "change_type": TYPE_GROUPS.get(edit["category"], edit["category"]),
            "category": edit["category"],
            "rule_id": edit["rule_id"],
            "before": edit["before"],
            "after": edit["after"],
            "reason": edit.get("note") or "",
            "risk": edit.get("risk", "medium"),
            "origin": edit.get("origin", "core"),
            "applied": applied,
            "char_start": sentence["char_start"] + edit["start"],
            "char_end": sentence["char_start"] + edit["end"],
            "term_id": edit.get("term_id"),
            "language": "zh" if has_cjk(edit["before"]) else "en",
        }

    # ------------------------------------------------------------------
    @staticmethod
    def _resolve_overlaps(edits: list[dict]) -> tuple[list[dict], list[dict]]:
        """Keep the earliest/longest edit per region; report the dropped ones."""
        ordered = sorted(edits, key=lambda e: (e["start"], -(e["end"] - e["start"])))
        kept: list[dict] = []
        dropped: list[dict] = []
        for edit in ordered:
            if any(edit["start"] < k["end"] and k["start"] < edit["end"] or
                   (edit["start"] == edit["end"] == k["start"] == k["end"])
                   for k in kept):
                dropped.append(edit)
            else:
                kept.append(edit)
        return kept, dropped

    def _apply_sentence(self, sentence: dict) -> dict:
        """Apply, guard and roll back one sentence at a time.

        A supplied draft owns its sentence: if it passes the guard it *is* the
        revision, and the rule layer is not applied on top of it (two edits of the
        same sentence cannot both be reported honestly). If it fails, the rule
        layer still runs, so the sentence keeps the safe mechanical fixes.
        """
        original = sentence["text"]
        text = original
        language = self.case.language
        applied: list[dict] = []
        draft_status = "not_supplied"

        draft_text = (self.draft.get(sentence["sentence_id"]) or "").strip() if self.draft else ""
        if draft_text and self.mode != "audit" and draft_text != original.strip():
            verdict = guard_mod.verify_edit(
                original, draft_text, language,
                allow_split=self.allow_split,
                known_vocabulary=self.known_vocabulary,
            )
            draft_record = {
                "start": 0, "end": len(original), "before": original, "after": draft_text,
                "category": "draft", "rule_id": "draft.model", "risk": "medium",
                "auto": True, "origin": "draft",
                "note": "model draft accepted after the invariant check",
            }
            if verdict["ok"]:
                text = draft_text
                applied.append(draft_record)
                draft_status = "accepted"
            else:
                hard = [v for v in verdict["violations"] if v["severity"] == "hard"]
                record = self._describe(sentence, draft_record, applied=False)
                record["blocked_by"] = hard
                self.blocked.append(record)
                draft_status = "rejected"

        if draft_status != "accepted":
            edits = self._candidate_edits(sentence)
            edits, dropped = self._resolve_overlaps(edits)
            for edit in dropped:
                self.notes.append(
                    "overlapping edit dropped at %s: %r -> %r (%s)"
                    % (sentence["sentence_id"], snippet(edit["before"], 40),
                       snippet(edit["after"], 40), edit["rule_id"])
                )
            # Right-to-left so earlier offsets stay valid while later ones change length.
            for edit in sorted(edits, key=lambda e: e["start"], reverse=True):
                if len(applied) >= self.max_edits_per_sentence:
                    self._add_proposal(sentence, edit)
                    continue
                candidate = text[:edit["start"]] + edit["after"] + text[edit["end"]:]
                verdict = guard_mod.verify_edit(
                    original, candidate, language,
                    allow_split=self.allow_split,
                    known_vocabulary=self.known_vocabulary,
                )
                if not verdict["ok"]:
                    hard = [v for v in verdict["violations"] if v["severity"] == "hard"]
                    record = self._describe(sentence, edit, applied=False)
                    record["blocked_by"] = hard
                    self.blocked.append(record)
                    continue
                text = candidate
                applied.append(edit)

        final = text
        verdict = guard_mod.verify_edit(
            original, final, language,
            allow_split=self.allow_split,
            known_vocabulary=self.known_vocabulary,
        ) if final != original else {"ok": True, "violations": [], "checks": {}}

        self.sentence_states[sentence["sentence_id"]] = {
            "sentence_id": sentence["sentence_id"],
            "block_id": sentence["block_id"],
            "section_id": sentence["section_id"],
            "section": sentence["section_title"],
            "char_start": sentence["char_start"],
            "char_end": sentence["char_end"],
            "before": original,
            "after": final,
            "changed": final != original,
            "draft": draft_status,
            "edits": [],
            "guard": {
                "ok": verdict["ok"],
                "violations": verdict["violations"],
                "hedge_before": verdict.get("checks", {}).get("hedge_before", {}).get("label"),
                "hedge_after": verdict.get("checks", {}).get("hedge_after", {}).get("label"),
            },
        }
        for edit in sorted(applied, key=lambda e: e["start"]):
            record = self._describe(sentence, edit, applied=True)
            record["invariants_ok"] = True
            self.changes.append(record)
            self.sentence_states[sentence["sentence_id"]]["edits"].append(len(self.changes) - 1)
        if applied:
            self.applied += len(applied)
        return self.sentence_states[sentence["sentence_id"]]

    # ------------------------------------------------------------------
    def execute(self) -> None:
        if self.mode == "audit":
            for sentence in self.case.sentences:
                self.sentence_states[sentence["sentence_id"]] = {
                    "sentence_id": sentence["sentence_id"],
                    "block_id": sentence["block_id"],
                    "section_id": sentence["section_id"],
                    "section": sentence["section_title"],
                    "char_start": sentence["char_start"],
                    "char_end": sentence["char_end"],
                    "before": sentence["text"],
                    "after": sentence["text"],
                    "changed": False,
                    "edits": [],
                    "guard": {"ok": True, "violations": []},
                }
            return
        for sentence in self.case.sentences:
            if not self._in_scope(sentence):
                continue
            self._apply_sentence(sentence)

    # ------------------------------------------------------------------
    def polished_document(self) -> tuple[str, list[dict]]:
        """Rebuild the whole document from blocks with each sentence replaced."""
        pieces: list[str] = []
        block_map: dict[str, dict] = {}
        for block in self.case.blocks:
            block_map[block["block_id"]] = block
        cursor = 0
        replaced_blocks: list[dict] = []
        for block in self.case.blocks:
            start, end = block["char_start"], block["char_end"]
            if start > cursor:
                pieces.append(self.case.document_text[cursor:start])
            block_text = block["text"]
            states = [s for s in self.sentence_states.values() if s["block_id"] == block["block_id"]]
            if states and any(s["changed"] for s in states):
                rebuilt = block_text
                deltas: list[dict] = []
                for state in sorted(states, key=lambda s: -s["char_start"]):
                    rel_start = state["char_start"] - block["char_start"]
                    rel_end = state["char_end"] - block["char_start"]
                    if rel_start < 0 or rel_end > len(block_text):
                        continue
                    if not state["changed"]:
                        continue
                    rebuilt = rebuilt[:rel_start] + state["after"] + rebuilt[rel_end:]
                    deltas.append(state)
                if deltas:
                    replaced_blocks.append({
                        "block_id": block["block_id"],
                        "kind": block["kind"],
                        "sentences_changed": len(deltas),
                    })
                block_text = rebuilt
            pieces.append(block_text)
            cursor = end
        if cursor < len(self.case.document_text):
            pieces.append(self.case.document_text[cursor:])
        return "".join(pieces), replaced_blocks

    # ------------------------------------------------------------------
    def bilingual_pairs(self) -> dict:
        """Pair Chinese and English paragraphs when both are present."""
        want = bool(re.search(r"双语|对照|bilingual|parallel|中英", self.case.full_instructions, re.I))
        payload = {"requested": want, "status": "not_produced", "pairs": [], "reason": None}
        if not want:
            payload["reason"] = "the task does not ask for a bilingual layout"
            return payload
        blocks = [b for b in self.case.blocks if b["kind"] in ("paragraph", "list_item")]
        zh_blocks, en_blocks = [], []
        for block in blocks:
            text = block["text"]
            cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
            latin_words = len(re.findall(r"[A-Za-z]{2,}", text))
            if cjk >= 8 and latin_words <= max(6, cjk // 4):
                zh_blocks.append(block)
            elif latin_words >= 8 and cjk <= max(4, latin_words // 6):
                en_blocks.append(block)
        pairs: list[dict] = []
        if zh_blocks and en_blocks:
            for index in range(min(len(zh_blocks), len(en_blocks))):
                zh = zh_blocks[index]["text"]
                en = en_blocks[index]["text"]
                pairs.append({
                    "pair_id": "P%02d" % (index + 1),
                    "zh_block": zh_blocks[index]["block_id"],
                    "en_block": en_blocks[index]["block_id"],
                    "zh": zh,
                    "en": en,
                    "alignment": "positional",
                    "zh_chars": len(zh),
                    "en_words": word_count(en),
                })
            payload.update({
                "status": "aligned_from_source",
                "pairs": pairs,
                "reason": "the source already contains both languages; pairs are positionally aligned",
                "caveat": "positional alignment is not a translation; verify paragraph correspondence",
            })
        else:
            payload["reason"] = (
                "a bilingual layout was requested but the source has only %d Chinese and %d English "
                "paragraphs; producing the other language would be translation, which this skill does "
                "not do without a model draft" % (len(zh_blocks), len(en_blocks))
            )
            self.uncertainty.append({
                "kind": "bilingual_not_produced",
                "detail": payload["reason"],
                "action": "supply the counterpart text, or run with --draft and the target language",
            })
        return payload

    # ------------------------------------------------------------------
    def invariant_summary(self) -> dict:
        checked = [s for s in self.sentence_states.values()]
        changed = [s for s in checked if s["changed"]]
        violations: list[dict] = []
        for sentence in changed:
            violations.extend(sentence["guard"]["violations"])
        return {
            "sentences_total": len(checked),
            "sentences_changed": len(changed),
            "sentences_unchanged": len(checked) - len(changed),
            "edits_applied": self.applied,
            "edits_proposed_not_applied": len(self.proposals),
            "edits_blocked_by_guard": len(self.blocked),
            "residual_soft_violations": sum(1 for v in violations if v["severity"] == "soft"),
            "dimensions": [
                "numbers, percentages, ranges, statistics",
                "units attached to numbers",
                "citation keys, bracket numbers, narrative citations, \\ref/\\label",
                "figure, table, equation, section and supplementary pointers",
                "inline and display mathematics, code spans, links",
                "abbreviations and markup markers",
                "claim strength (hedge grade, intensifiers, attenuators)",
                "negation count and scope",
                "quantifier level",
                "causal vs. correlational framing",
                "modality class",
                "content survival and novelty against the source document vocabulary",
                "length and sentence count",
            ],
            "residual_violations": violations,
        }

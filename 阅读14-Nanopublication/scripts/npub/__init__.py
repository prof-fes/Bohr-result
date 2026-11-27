"""paper-nanopubs -- atomic scientific claims, each bound to the smallest
passage that supports it, exported as nanopublications.

The package is split by responsibility:

    model       normalisation, sentences, numbers, roles, cues (vendored reader vocabulary)
    doc         parse -> ordered units with stable character offsets and sections
    relations   controlled relation vocabulary and cue -> relation mapping
    decompose   one sentence -> atomic claim drafts (subject / relation / object)
    evidence    minimal sufficient evidence window + round-trip verification
    checks      quality gates: too broad, insufficient, direction, subject, source
    rdf         TriG / RDF serialisation of one nanopublication per claim
    answers     task questions answered from claims, with citations
    emit        result.json, report.md, claims.jsonl/csv, evidence.jsonl, index
"""

from __future__ import annotations

from .model import SCHEMA_VERSION, SKILL_NAME, SKILL_VERSION  # noqa: F401

VOCAB_VERSION = "1.0"

__all__ = ["SCHEMA_VERSION", "SKILL_NAME", "SKILL_VERSION", "VOCAB_VERSION"]

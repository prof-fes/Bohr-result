"""paper-section-notes -- section-aligned, anchor-verified reading notes.

The package is split by responsibility:

    model     vocabulary: normalisation, sentence splitting, numbers, roles, cues
    sections  the paper's own heading tree -> ordered sections with roles
    extract   sentences -> evidence candidates for every note slot
    fields    paper card and knowledge points, with their evidence and gaps
    anchors   round-trip verification of every anchor against the PDF
    emit      notes.json / notes.md / card / knowledge points / index / result
"""

from __future__ import annotations

from .model import SCHEMA_VERSION, SKILL_NAME, SKILL_VERSION  # noqa: F401

__all__ = ["SCHEMA_VERSION", "SKILL_NAME", "SKILL_VERSION"]

"""Bilingual, glossary-locked translation of scientific documents.

Modules
-------
``ingest``    read the case and turn PDF/DOCX/PPTX/TXT into page-anchored blocks
``units``     cut the blocks into stable, page-anchored translation units
``glossary``  extract, lock and enforce terminology
``batches``   plan translation jobs that carry their glossary and context
``checks``    mechanical verification (numbers, citations, refs, negation, terms)
``assemble``  build result.json, the bilingual table, the QA report and the queue
``selftest``  prove the rules fire and the pipeline still runs

The division of labour is deliberate: the code owns structure and verification,
the agent owns the translation itself.
"""

from __future__ import annotations

from .util import SCHEMA_VERSION, SKILL_NAME, SKILL_VERSION

__all__ = ["SKILL_NAME", "SKILL_VERSION", "SCHEMA_VERSION"]

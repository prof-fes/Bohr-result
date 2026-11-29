"""paper-translate internals.

Modules:
    base       shared IO, hashes, text statistics, sentence splitting, logging
    pdftext    dependency-free PDF text extraction (pages -> positioned lines)
    readers    case.json parsing, document readers (PDF/DOCX/PPTX/MD/TXT), glossary loading
    layout     lines/flow -> addressable paragraphs with page + section anchors
    marks      numbers, units, citations, references, formulas, logical cues
    terms      the glossary: seed, discovery, overlap, enforcement status
    batches    budget-aware batch planning and tolerant translation ingest
    checks     per-paragraph verification and the aggregate metrics
    emit       result.json, bilingual.md/csv/docx, glossary.csv, qa_report.md, review_queue.csv
    pipeline   prepare / apply / assemble / verify orchestration
    selftest   the invariant suite (including deliberate counterexamples)
"""

from .base import SKILL_VERSION  # noqa: F401

__all__ = ["SKILL_VERSION"]

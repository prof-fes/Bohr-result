"""paper-polish: guarded academic language polishing.

Package layout, in the order a run touches it:

    ingest    find the case material, read any format, block and sentence split
    guard     the preservation contract: what a revision may not change
    terms     term table construction, typographic sweep, abbreviation audit
    rules     the edit rule book (core rules + optional extended pack)
    pipeline  one run: analyse, propose, guard, apply, roll back
    report    artifacts: manuscript, change log, term table, review memo
    verify    an independent re-read of what was written
    selftest  generated fixtures and negative cases
"""

from __future__ import annotations

__all__ = [
    "ingest", "guard", "terms", "rules", "pipeline", "report", "verify",
    "selftest", "textutil", "pdftext", "__version__",
]

__version__ = "1.0.0"

"""paper-methods: turn scattered experiment records into a Methods & Experiments
chapter whose every number carries the line it came from.

The package is pure Python 3.8+ standard library.  Modules:

    caseio     resolve a case into materials with line-level provenance
    values     what counts as a number, and when two spellings are the same one
    params     the parameter ledger (conflicts, plausibility, precedence)
    datasets   the dataset table and its arithmetic
    setup      hardware/software/seed/command checklist
    steps      the procedure, with input/operation/output/judgement
    results    results, baselines and comparability
    gaps       gaps turned into author-facing questions
    draft      the chapter writer (zh/en, budget aware)
    verify    28 invariants, re-read from disk
    pipeline   orchestration, artefacts, contract routing, status
    selftest   generated fixtures plus counterexamples
    textutil   encoding-tolerant IO, sentence splitting, similarity
    pdftext    a small PDF text-layer extractor (no third-party dependency)
"""

__version__ = "1.0.0"

__all__ = [
    "caseio", "values", "params", "datasets", "setup", "steps", "results",
    "gaps", "draft", "verify", "pipeline", "selftest", "textutil", "pdftext",
]

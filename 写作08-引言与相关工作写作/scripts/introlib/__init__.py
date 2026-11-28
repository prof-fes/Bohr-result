"""paper-intro: evidence-bound Introduction and Related Work writing.

The package is deliberately split so that reading, deciding and writing never
share a function:

``ingest``     case resolution, document loading, block model, material ledger
``sections``   section tree, figure/table inventory, number ledger, references
``refwork``    one reference entry -> a bibliographic record
``works``      cited works, the sentences that mention them, citation mapping
``axes``       grouping by comparison axis + the comparison matrix
``gaps``       gap derivation (shared limitation / uncovered setting / conflict)
``claims``     the paper's own claims, evidence binding, contribution list
``draft``      prose composition with a placeholder-based citation layer
``pipeline``   analyze / run, artefact writing, contract routing, report
``verify``     re-read the artefacts and check them against the ledger
``style``      citation rendering for GB/T 7714, APA, IEEE, Vancouver, Nature,
               Harvard, ACS (vendored, unchanged)
``refparse``   typed reference-list parsing (vendored, unchanged)
``record``     the bibliographic record type (vendored, unchanged)
``pdftext``    a stdlib PDF text extractor (vendored, unchanged)
``textutil``   encoding, sentence splitting, similarity (vendored, unchanged)
"""

__version__ = "1.0.0"
__all__ = [
    "ingest", "sections", "refwork", "works", "axes", "gaps", "claims",
    "draft", "pipeline", "verify", "cues", "style", "refparse", "record",
    "pdftext", "textutil",
]

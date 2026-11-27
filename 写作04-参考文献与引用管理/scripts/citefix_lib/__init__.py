"""citefix -- citation and reference management with an audit trail.

The package is split so each stage can be tested alone:

``textutil``    encoding, folding, similarity, sentence spans, CSV/JSON writers
``record``      the normalised bibliographic record and its provenance
``bibtex`` ``ris`` ``endnote`` ``tabular`` ``listparse``
                five input families -> one record model
``manuscript``  blocks, sentences, citation markers with character spans
``dedupe``      clustering with component scores and false-merge guards
``numbering``   the single mapping from records to numbers to rewritten markers
``style``       eight target styles, in-text forms and entry renderers
``placement``   claim-without-support and stranded-citation findings
``verify``      checks that re-read the artifacts from disk
``report``      result.json, the contract routing and the human report
``pipeline``    the run that ties it together
``selftest``    generated fixtures, invariants and counterexamples
"""
__version__ = "1.0.0"

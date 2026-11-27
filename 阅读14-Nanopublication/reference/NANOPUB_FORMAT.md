# Nanopublication format

Each published claim becomes one nanopublication: **four named graphs** in a
single TriG document (`nanopubs.trig`), plus the same record as JSON
(`nanopubs.json`). The writer is `npub/rdf.py` (`build_nanopub`, `write_trig`);
the reader used by `selftest`/`verify` is the same module's `parse_trig`, which
understands exactly the subset the writer emits.

## 1. The four graphs

| Graph | IRI | Holds | Must not hold |
|-|-|-|-|
| head | `<id>#head` | one `a np:Nanopublication`, one `np:hasAssertion`, one `np:hasProvenance`, one `np:hasPublicationInfo` | anything about the claim itself |
| assertion | `<id>#assertion` | the claim and its qualifiers | creator, time, licence, citation, derivation |
| provenance | `<id>#provenance` | the paper, the quote, the selectors, the extractor | the claim's truth |
| pubinfo | `<id>#pubinfo` | creator, created, licence, versions | the claim or its evidence |

Well-formedness rules this writer enforces (checked by `selftest` E24–E29):
five distinct IRIs (nanopublication, head, assertion, provenance, pubinfo); the
provenance graph references the assertion graph; the pubinfo graph references the
nanopublication; no blank nodes anywhere; deterministic triple order.

## 2. Predicates emitted

**Head** — `np:hasAssertion`, `np:hasProvenance`, `np:hasPublicationInfo`,
`rdf:type np:Nanopublication`.

**Assertion** — the reified claim
`npx:asSentence` (the claim text, language-tagged), `rdf:type npc:Claim`,
`npc:hasSubject`, `npc:hasRelation`, `npc:hasObject`, `npc:polarity`,
`npc:evidenceGrade`, `npc:confidence`, `npc:assertionScope`, `npc:negated`,
`npc:hasQualifier` → `npc:Qualifier` (`npc:qualifierKind`, `npc:qualifierValue`);
plus the **direct triple** `subject relation object` that a store can index
without knowing the local vocabulary.

**Provenance** — `prov:wasDerivedFrom` (assertion → paper),
`prov:wasAttributedTo` (the extractor), `prov:used`, `cito:citesAsEvidence`,
`npc:extractionMethod`; on the paper node `rdf:type npc:SourceDocument`,
`dct:title`, `dct:issued`, `dct:creator`, `npc:sha256`, `npc:doi`,
`npc:arxivId`; on each evidence node `rdf:type npc:EvidenceSpan`,
`npc:evidenceRole`, `npc:evidenceType`, `dct:source` (paper IRI + `#page=N`),
`npc:blockId`, `npc:section`, `npc:quote`, `npc:spanInBlock`, and the W3C Web
Annotation selectors `oa:hasSource` / `oa:hasSelector` →
`oa:TextQuoteSelector` (`oa:exact`, `oa:prefix`, `oa:suffix`) and
`oa:TextPositionSelector` (`oa:start`, `oa:end`, into the canonical text).

**Pubinfo** — `dct:creator`, `dct:created` (`xsd:dateTime`), `dct:license`,
`dct:description`, `npx:hasNanopubType npc:EmpiricalClaim`, `npc:claimId`,
`npc:skillName`, `npc:skillVersion`, `npc:vocabVersion`, `npc:extractor`.

## 3. Identifiers

```
urn:nanopub:local:<sha256(paper_sha256 | claim_key | qualifier_fingerprint)[:40]>
```

* It is a **content hash**: the same claim from the same paper gets the same id
  in every run (`selftest` E22/E23 assert this).
* It is **not a trusty URI**. A trusty URI (`https://w3id.org/np/RA<43 chars>`) is
  a claim that the document was canonicalised to the trustyuri specification *and*
  usually that it was signed; this skill can do neither offline (no signing key,
  no upstream `np` CLI to verify the canonicalisation). Lowercase hex can never
  be mistaken for a trusty artifact code (`FA`/`RA`/`RB` are uppercase), so a
  validator will not read it as a failed trusty URI.
* To obtain a real trusty URI when the user has nanopub-java:

  ```bash
  np mktrusty -o nanopubs.trusty.trig nanopubs.trig
  np check nanopubs.trusty.trig
  ```

  The document is standard TriG; `np` will replace the identifiers and keep the
  four graphs.
* No signature is emitted, and no fake `npx:hasSignature` triples either. The
  pubinfo `dct:description` says the identifier is local; that statement is
  inside the hash, so it cannot be stripped without changing the id.

## 4. Vocabulary policy

Standard, resolvable terms where they exist (CiTO for method/data/evidence,
`rdf:type`, `skos:definition`, PROV, DCTERMS, W3C Web Annotation) and
`urn:npc:vocab:` for the relations no standard predicate names
(`outperforms`, `improves`, `causes`, `achieves`, …). `reference/RELATION_VOCAB.md`
records the reason per term. `npx:asSentence` always carries the claim as a
sentence, so a consumer that does not know `urn:npc:` can still read it.

## 5. A real example

The first 60 lines of an emitted nanopublication (fixture paper, `--now
2026-01-01T00:00:00+00:00`). Abbreviated only in the file IRI (`…`); everything
else is verbatim output:

```trig
@prefix np: <http://www.nanopub.org/nschema#> .
@prefix npx: <http://purl.org/nanopub/x/> .
@prefix prov: <http://www.w3.org/ns/prov#> .
@prefix dct: <http://purl.org/dc/terms/> .
@prefix oa: <http://www.w3.org/ns/oa#> .
@prefix cito: <http://purl.org/spar/cito/> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix npc: <urn:npc:vocab:> .
@prefix ent: <urn:npc:entity:> .

<urn:nanopub:local:afb0…277b#head> {
  <urn:nanopub:local:afb0…277b>
      a np:Nanopublication ;
      np:hasAssertion <urn:nanopub:local:afb0…277b#assertion> ;
      np:hasProvenance <urn:nanopub:local:afb0…277b#provenance> ;
      np:hasPublicationInfo <urn:nanopub:local:afb0…277b#pubinfo> .
}

<urn:nanopub:local:afb0…277b#assertion> {
  <urn:nanopub:local:afb0…277b>
      a npc:Claim ;
      npx:asSentence "SparseFormer achieves 27.1 BLEU on the WMT 2014 English-to-German translation task"@en ;
      npc:hasSubject ent:sparseformer-b2193393 ;
      npc:hasRelation npc:achieves ;
      npc:hasObject "27.1"^^xsd:decimal ;
      npc:polarity "1"^^xsd:integer ;
      npc:evidenceGrade "A" ;
      npc:confidence "0.9"^^xsd:decimal ;
      npc:assertionScope "this_work" ;
      npc:hasQualifier <urn:nanopub:local:afb0…277b#q-metric-0> .
  <urn:nanopub:local:afb0…277b#q-metric-0>
      a npc:Qualifier ;
      npc:qualifierKind "metric" ;
      npc:qualifierValue "BLEU" .
  ent:sparseformer-b2193393 npc:achieves "27.1"^^xsd:decimal .
}

<urn:nanopub:local:afb0…277b#provenance> {
  <urn:nanopub:local:afb0…277b#assertion>
      prov:wasDerivedFrom <file:///…/paper.md> ;
      prov:wasAttributedTo <https://github.com/prof-fes/Bohr-result#paper-nanopubs> ;
      cito:citesAsEvidence <file:///…/paper.md> ;
      npc:extractionMethod "extractive-rule" ;
      npc:hasEvidence <urn:nanopub:local:afb0…277b#evidence-0> .
  <file:///…/paper.md>
      a npc:SourceDocument ;
      dct:title "Sparse Attention for Low-Resource Translation" ;
      npc:sha256 "173310b2…" .
  <urn:nanopub:local:afb0…277b#evidence-0>
      a npc:EvidenceSpan ;
      dct:source <file:///…/paper.md#page=1> ;
      oa:hasSelector <urn:nanopub:local:afb0…277b#selector-quote-0>,
                     <urn:nanopub:local:afb0…277b#selector-pos-0> ;
      npc:blockId "p1_b3" ;
      npc:section "Abstract" ;
      npc:quote "SparseFormer achieves 27.1 BLEU on the WMT 2014 English-to-German translation task" ;
      npc:spanInBlock "130-212" .
  <urn:nanopub:local:afb0…277b#selector-quote-0>
      a oa:TextQuoteSelector ;
      oa:exact "SparseFormer achieves 27.1 BLEU …" ;
      oa:prefix "ention with a learned sparse attention pattern. " ;
      oa:suffix ", improving over the Transformer baseline by 1.4" .
  <urn:nanopub:local:afb0…277b#selector-pos-0>
      a oa:TextPositionSelector ;
      oa:start "187"^^xsd:nonNegativeInteger ;
      oa:end "269"^^xsd:nonNegativeInteger .
}

<urn:nanopub:local:afb0…277b#pubinfo> {
  <urn:nanopub:local:afb0…277b>
      dct:creator <https://github.com/prof-fes/Bohr-result#paper-nanopubs> ;
      dct:created "2026-01-01T00:00:00+00:00"^^xsd:dateTime ;
      dct:license <https://creativecommons.org/licenses/by/4.0/> ;
      dct:description "Local content-addressed nanopublication (not a trusty URI). …"@en ;
      npx:hasNanopubType npc:EmpiricalClaim ;
      npc:claimId "urn:nanopub:local:afb0…277b" ;
      npc:skillName "paper-nanopubs" ;
      npc:skillVersion "1.0.0" .
}
```

The spans are worth reading once: `spanInBlock 130-212` is inside the block
`p1_b3`, and `oa:start/oa:end` (187–269) are the same characters in the canonical
document text. A browser can resolve the quote with the exact selector alone; the
position selector is the cheap check; the block id is what the human sees.

## 6. Serialisation rules

* Prefixes are emitted once, in a fixed order; IRIs that do not compact become
  `<…>`.
* Literals: `"…"`, `"…"@en`, `"…"^^xsd:decimal|integer|dateTime|nonNegativeInteger`.
  Backslash, quote, newline, carriage return and tab are escaped; nothing else.
* Each graph is written as `graph { … }`; subjects sorted, predicates sorted,
  objects de-duplicated and sorted as written. A second run of the same input with
  a pinned `--now` produces byte-identical output (`selftest` E23).
* Blank nodes are never emitted; qualifiers and evidence are skolemised nodes in
  the graph that owns them, so the document is diffable and re-readable.
* The reader (`parse_trig`) refuses constructs it does not understand rather than
  skipping them, which is why `verify` can treat "did not parse" as a failure.

# Design, and what to do when it misbehaves

## 1. Why a rule layer first

A paper-reading skill that depends on a model call has one failure mode nobody can
see: it produces a fluent answer whether or not the paper supports it. This skill
inverts that. The **rule layer** parses the document, splits the prose, binds the
evidence and exports the nanopublications with no model call at all; it works
offline, deterministically, in about 3 seconds for 15 pages. The **model layer** is
an *upgrade* (`seed` → `--agent`) and every claim it adds passes the same binding
and number checks as a rule-layer claim. If the model writes something the paper
does not support, the claim is kept but marked `model-unanchored`, `status:
unbound`, and kept out of the nanopublication set — the self-test asserts exactly
that (G3/G4).

The trade-off is honest coverage: the rule layer misses unusual phrasing, and
reports it (`skipped_sentences`, `gaps`, `uncertainty`) instead of inventing a
claim.

## 2. Why these four criteria

**Atomicity** is six named tests, not a vibe: one predicate, one named subject,
one object (or an intransitive relation), no coordinated finite verbs, independent
evidence, and a stated scope when the wording is absolute. A reviewer can disagree
with a specific test; they cannot argue with "it passed or it did not".

**Minimality** is "the window starts at the first required mention and ends at the
last, inside one sentence". That is checkable with offsets and it is what stops
the paragraph-as-evidence failure. Qualifiers that scope the claim (dataset,
metric, quantity) are part of the requirement — a claim about `27.1 BLEU` without
`WMT 2014` is not the claim the paper makes.

**Deduplication** is by claim key (normalised subject, relation, polarity,
object). The same assertion in five sentences becomes one claim with five
locations. Two *different* objects under one relation are not duplicates and not
conflicts; a conflict is the same subject+relation+dataset+metric with two numeric
values, and both are reported with no resolution.

**Traceability** is a chain, not a citation string: claim → evidence span (block,
page, character range, quote) → document (sha256) → paper (title, authors, DOI or
arXiv id when present) → nanopublication (content-addressed id, four graphs).

## 3. Determinism

Claim ids are `urn:nanopub:local:<sha256(paper sha | claim key | qualifier
fingerprint)[:40]>`; TriG is written with sorted subjects/predicates/objects; the
timestamp is pinned by `--now`. Two runs of the same input give byte-identical
TriG (`selftest` E23). This matters because a reader must be able to say "this is
the same claim" without diffing prose.

## 4. The model layer's contract

`--agent` merges a JSON file written from `seed`'s worksheet. A model claim is
`model-anchored` only when at least one quoted block exists *and* every number in
the claim text appears in those quotes; otherwise it is `model-unanchored` and
cannot be published. Model answers are appended with `provenance: "model"` and are
never used to fill a contract field that no claim supports.

## 5. Alternatives considered

* **LLM-only extraction.** Best prose, worst traceability: no stable span, no
  deterministic ids, and a claim with no quote is exactly the failure the task
  asks to avoid. Used here as an optional layer, never as the floor.
* **An off-the-shelf SRL/OpenIE parser.** Better predicates on clean text, but a
  dependency (spaCy/Stanza models) that the harness image may not have, and still
  no evidence spans. The cue vocabulary is a smaller version of the same idea with
  zero installation.
* **Ontology-first (SEPIO/ECO) modelling.** More principled evidence types, but
  the IRIs are opaque and easy to get wrong; a wrong ontology term is worse than
  an honest local term. Standard terms are used where verifiable, `urn:npc:` where
  not, and the reason is recorded per relation.

## 6. Limits

* No coreference model: pronouns resolve within the clause/sentence/block.
* No table-cell claims: a number that exists only in a table is not quoted.
* No cross-paper synthesis and no claim merging across documents.
* No entailment check: `verify` proves the quote is on the page and holds the
  numbers, not that the claim follows from it. That is what the grades and
  atomicity tests are for, and why the text stays verbatim when it can.
* Local identifiers, unsigned: a trusty URI and a signature are out of scope
  offline (`reference/NANOPUB_FORMAT.md` §3).
* The rule layer is tuned on English and Chinese scientific prose; a paper in
  another language will mostly produce `undergoes`/`relatedTo` claims, which the
  quality report will show.

## 7. Troubleshooting

Run these first; each is cheap and tells you which layer broke.

| Symptom | Likely cause | What to do |
|-|-|-|
| `run` exits 2, `status=failed` | no document found | `probe`; check `case.json`'s `inputs` and that `/input` holds the paper; pass `--pdf` explicitly |
| zero claims | scan without text layer, or no prose | read `document.quality.pages_without_text` and `skipped_sentences`; install an OCR engine or report the limitation |
| every claim is `relatedTo` | the vocabulary did not match the paper's verbs | `search --query` a few verbs; add cues to `config/relations.json`; re-run `selftest` |
| many `Q1_compound_claim` rejections | the splitter did not split a coordination | inspect `claims[].text`; add the connector to `_CONNECTORS` or accept the grade |
| many `Q7_subject_confusion` | the subject swallowed the predicate (long NP) | check whether the verb is in the vocabulary; an unknown verb leaves the object as subject |
| `verification` fails | a span does not hold its quote on a fresh parse | run `verify --result …`; `relocated` = wrong pointer, `quote_mismatch` = the quote is not on the page |
| `Q4_number_unbacked` | a number in the claim is not in the quote | usually a rendered claim whose number lives in the next clause; bind a wider window or drop the number |
| `status=partial`, contract field missing | the paper does not report it | read `gaps[]`; do **not** invent a value |
| model claim refused (`model-unanchored`) | its numbers are not in the cited quotes | cite the block that contains the numbers, or fix the text |
| TriG does not re-read | an unsupported Turtle construct got in | `parse_trig` refuses rather than skips; keep the writer's subset |
| wrong reading order (two columns) | gutter wider than the layout threshold | the order is in `document.stats.alignment`; report it as uncertainty for that case |
| very long paper, budget tight | too many model calls | `--max-claims N` caps the published set; the rest stay in `claims.jsonl` and `rejected[]` |
| CJK paper gives few claims | Chinese splitting needs punctuation | check for `，`/`；`; add Chinese verb cues if the domain is new |
| repeated run gives different ids | `--now` not pinned | pin it; ids do not depend on the clock, only the TriG timestamp does |

### Commands

```bash
S=/skills/weekly-skill/scripts/nanopub.py
python3 $S probe                                    # capabilities and vocabulary counts
python3 $S contract --input /input/case.json        # declared fields and questions
python3 $S run --input /input/case.json --out /app/output --strict
python3 $S verify --result /app/output/result.json --input /input/case.json
python3 $S search --result /app/output/result.json --query "learning rate"
python3 $S export --result /app/output/result.json --format trig
python3 $S selftest --out /app/work/selftest        # 78 invariants, 2 fixtures
python3 examples/benchmark/run_benchmark.py --out /app/work/bm
```

### Upgrading the reader

`scripts/pdfkit/` is vendored from `paper-structure-parser` 1.0.0 with three fixes
found by running it on real papers:

1. **Paragraph splitting when a page's body size differs from the document
   estimate** — a 0.18 pt difference skipped the second-pass analysis and turned
   every paragraph into one-line blocks.
2. **Hyphenation joins** — a line-broken compound was joined without its hyphen
   (`English-to-German` → `Englishto-German`); the join now keeps the hyphen when
   the second part is capitalised.
3. **Typeset ligatures** — `ﬁ`/`ﬂ` are folded during normalisation, so a quote
   matches the text a reader sees.

If a future reader is vendored in, keep those three behaviours and re-run
`selftest` plus the benchmark; the block ids are stable across edits, so a change
in the reader shows up as a drop in label recall.

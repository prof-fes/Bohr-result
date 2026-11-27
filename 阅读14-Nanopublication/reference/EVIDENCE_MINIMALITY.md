# Evidence minimality: what `evidence.bind` accepts

Every claim gets one **primary** evidence window and, when the subject was resolved
from context, one **antecedent** item. The primary window must be *sufficient* and
*minimal*:

- sufficient: it contains the subject, predicate and object mentions verbatim, and
  every number the claim's rendered sentence states;
- minimal: it starts and ends at a required mention (or at a qualifier that scopes
  the claim) and stays inside one sentence.

Two verdicts are recorded separately: `evidence_grade` (A/B/C/D) and
`minimality.minimal`. They are computed from different tests and can disagree; a
grade-A claim with `minimal: false` is legal and occurs when a leading qualifier
pulls the window back to a sentence start (SS5). `checks.check_claim` rule `Q12`
looks at window length, not at the `minimal` boolean.

Offsets are half-open `[start, end)` into the block text (`doc.quote_of` slices
`unit["text"][start:end]`); `global_span` is the same range in the canonical
document text.

## 1. Required mentions

`evidence.bind(draft, unit, doc, source_meta)` takes character spans from the
`decompose` draft:

| role | draft field | required |
|-|-|-|
| predicate | `predicate.span` | always |
| subject | `subject.span` | yes, unless only an `antecedent.span` is available |
| object | `object.span` | yes when `predicate.requires_object`; its absence caps the grade at B when the relation is intransitive |
| antecedent | `subject.antecedent.span` plus `antecedent.block_id` | no; used for `elided`, `relative`, `pronoun`, `demonstrative` subjects |

`required` is `[predicate, subject-or-antecedent, object]` (`evidence.bind`, lines
177-183). Only the antecedent may point into another block; it is looked up through
`doc["by_block"]`.

## 2. Qualifier spans inside the window

"27.1 BLEU" is not yet a claim; "27.1 BLEU on WMT 2014" is. Qualifiers are mined by
`decompose.mine_qualifiers` (dataset, metric, quantity, baseline, condition,
setting) and by the object's trailing prepositional phrases. `evidence.bind`
partitions them:

- **forward**: `dataset`, `dataset_or_metric`, `metric`, `quantity` — these scope
  the claim and may extend the window;
- **near**: `baseline`, `condition`, `method`, `setting`, `context` — these are
  recorded on the claim but never extend the window.

First the qualifier block is filtered: a qualifier whose span starts at or after
`draft.clause_span[1]` is dropped, because a qualifier mined from the next clause
(", improving over ...") supports that clause's claim, not this one.

Then `evidence._qualifier_spans` admits forward qualifiers against two anchors:

- `anchor_end = (object or predicate or subject).end`: admitted when
  `span.start >= anchor_end - 2` and `span.end <= anchor_end + 150`;
- `anchor_start = (subject or predicate).start`: admitted when
  `span.end <= anchor_start + 2` and `span.start >= anchor_start - 120`.

The window starts as the cover of the required mentions (`evidence._cover`), then:

- a forward qualifier ending after the window end extends it when the gap is at
  most **150** characters;
- a forward qualifier starting before the window start, at most **120** characters
  before, snaps the window start to the start of the qualifier's sentence when the
  qualifier begins within **90** characters of that sentence start; otherwise the
  window starts at the qualifier's own start. This is the "On the WMT 2014 ...
  task, our model ..." case: quote from "On", not from "WMT".

Near qualifiers never move the window, even when adjacent. Every qualifier then
gets `in_evidence = (span.start >= win[0] and span.end <= win[1])`. A condition or
baseline outside the window stays on the claim with `in_evidence: false`; it is not
silently quoted, and it is not silently dropped.

## 3. The window rule and `minimal`

- `win = [min(start), max(end)]` of the required mentions, clamped to the block; if
  there is no required span, the draft's `clause_span` or `sentence_span` is used.
- `single_sentence` is false when the sentence index of `win[0]` differs from the
  sentence index of `win[1] - 1` (`doc` sentences are character ranges from
  `model.split_sentences`). A multi-sentence window is allowed; it lowers the grade
  (SS4) and makes `minimal` false.
- With `_SLACK = 2`, `starts_at_mention` is true when `|win[0] - span[0]| <= 2` for
  a required span **or an admitted forward qualifier**; `ends_at_mention` is the
  same test on `win[1]` and `span[1]`.
- `minimal = starts_at_mention and ends_at_mention and single_sentence`.

Because a forward qualifier counts as a legitimate edge, a window may end on the
dataset phrase rather than on the object. That is still minimal in the sense used
here: every character of the window is either a required mention or a qualifier
that scopes the claim.

The record also carries `window_chars`, `block_chars`, `window_fraction`
(`window_chars / len(block)`), `sentences`, `antecedent_required`, and
`context_chars = max(0, window_chars - sum of required and forward span lengths)`.
Span lengths are summed without merging overlaps, so `context_chars: 0` means "no
uncovered characters by this accounting", not a proof of tightness.

## 4. Grades: exact conditions

`evidence.bind` starts at A and applies the tests in this order. Later tests still
run, so a claim can degrade more than once.

| # | condition in `evidence.bind` | effect |
|-|-|-|
| 1 | no `subject.span` and no `antecedent.span` | `D`, note "subject mention not found in the clause" |
| 2 | no `object.span` | `D` if `predicate.requires_object`, else `B`; note "object mention not found after the predicate" |
| 3 | no `predicate.span` | `D` |
| 4 | antecedent needed and **not** in the claim's sentence (different block, or different sentence index) | a second evidence item is appended; if the grade is A it becomes `B` |
| 5 | the window spans more than one sentence | if the grade is A or B it becomes `C`; note "the supporting passage spans more than one sentence" |
| 6 | `model.numbers_supported(draft.render, [primary quote])` finds an unsupported number | if the grade is A or B it becomes `D`; note "a number in the claim is not in the evidence" |

Resulting sets:

- **A**: all required spans found; no antecedent item; window inside one sentence;
  numbers in `render` backed by the quote. (The minimality boolean is not consulted;
  a wide but single-sentence window can still be A, with `confidence` 0.04 lower.)
- **B**: the subject needed an antecedent item (single sentence, numbers backed), or
  the object was missing for an intransitive relation and nothing worse fired.
- **C**: the window crosses a sentence boundary while the grade was A or B. In this
  implementation C is produced **only** by that test; "object came from a table or
  figure" from the module docstring cannot occur, because table cells are not
  blocks and are never mined as claims. A C claim is not re-tested for numbers
  (test 6 applies only to A/B); `checks.check_claim` still reports `Q4` and
  `evidence.verify` still reports `numeric_mismatch`.
- **D**: a required role has no span, or a number in the rendered claim is absent
  from the primary quote. `status` becomes `unbound`; `pipeline.select_for_nanopubs`
  keeps the claim out of the nanopublication set and records it in `rejected[]`.
  It stays in `claims[]`.

Confidence starts from `{A: 0.9, B: 0.78, C: 0.6, D: 0.3}` and loses 0.04 when the
window is not minimal, 0.1 for an unbacked number, 0.08 for low hedging, 0.06 for
prior-work/common-knowledge scope, 0.1 for a copula predicate, 0.12 for an unmapped
predicate and 0.05 for a context-resolved subject (`evidence._confidence`).

## 5. Composite evidence and demonstrative subjects

When the subject is a pronoun, an elided subject, a relative pronoun or a
demonstrative (`such X`, `this model`, `these layers`), `decompose` writes the
surface mention **and** an `antecedent` (`{label, span, block_id}`). If the
antecedent lies in the same sentence as the surface mention, `bind` treats it as one
clause: no second item, no grade cap. Otherwise the claim carries two evidence
items:

1. `role: "primary"` — the clause window with `covers: [subject, relation, object]`
   and the claim's normal grade rules;
2. `role: "antecedent"` — a direct quote at the antecedent's span in its own block,
   with `covers: ["subject"]`. Its presence sets `minimality.antecedent_required` and
   caps an otherwise-A claim at B.

Why a demonstrative needs one: its surface ("such attention mechanisms") is not an
identifier. The claim's subject label is still that surface, and every other reader
of the claim — and `rdf.build_nanopub`, which turns the label into an entity IRI —
needs the earlier mention to know what is being asserted. Quoting only the clause
would leave the claim checkable as a sentence but not as a fact about a named
thing, so the antecedent is quoted and its page/block/span is carried along.

## 6. What `verify` re-checks on a fresh parse

`evidence.verify(claims, fresh_doc)` is called on a second, independent parse
(`pipeline.reproduce` -> `parse_documents` + `doc.build_doc`). For every evidence
item, in order (`evidence._check_one`):

1. the cited `block_id` exists in the fresh document;
2. the stored page equals the block's page;
3. a quote is stored (non-empty after `strip()`);
4. the text at `[start, end)` in that block, compared under `model.norm` (NFKC,
   quote folding, whitespace collapse, soft-hyphen join), equals the stored quote;
5. if not equal, whether the quote appears anywhere in the block under
   `model.squash` (whitespace and hyphen insensitive).

Then, for every claim, every number in `claim.text` must occur in at least one
stored evidence quote (`model.numbers_supported`; `0.50` and `0.5` compare
numerically; units are not compared).

The report's `status` is `fail` if any span is `block_missing`, `quote_mismatch`,
`span_mismatch` or `page_mismatch`; otherwise `warn` if any span was `relocated` or
any claim has a `numeric_mismatch`; otherwise `pass`. `precision` is
`(ok + relocated) / len(results)` (the denominator includes numeric rows).
`text_sha256` is the hash of the fresh canonical text, so a reader can tell whether
the document, rather than the pointer, changed.

`verify` does not check semantic entailment, does not re-derive the roles, and does
not repair a pointer. Relocation is reported, never silently accepted.

## 7. Failure taxonomy

| status | trigger in `_check_one` / `verify` | what it means for the reader | effect |
|-|-|-|-|
| `ok` | normalised text at the span equals the quote | the pointer holds against a fresh parse | precision counts it |
| `relocated` | block id missing but `doc.find_quote` found the quote elsewhere; or the quote is in the cited block after whitespace/hyphen normalisation | the text is still in the document, but the pointer drifted (wrong block id, changed offsets, or a line-break difference); look at the note | `warn` (or `fail` if broken spans too); counted as found in `precision` |
| `span_mismatch` | block and page are right, quote is stored, but the text at the span differs and the squashed quote is not in the block | reading at the stored offsets shows different characters; the anchor is broken | `fail` |
| `page_mismatch` | stored page differs from the block's page in the fresh parse | the block moved pages, usually because the PDF was re-exported or a different file is being verified | `fail` |
| `block_missing` | block id absent and the quote is not found anywhere | the document has changed or the parser produced different block ids; nothing in the current text supports that pointer | `fail` |
| `quote_mismatch` | no quote stored on the evidence item | there is nothing to check; the record is incomplete | `fail` |
| `numeric_mismatch` | a number in `claim.text` is absent from the claim's evidence quotes | the quote may be verbatim while the number is not in it; the claim's quantity is unsupported | `warn` (not part of `broken`); `Q4_number_unbacked` |

`pipeline.run_case` also reports a `verification` status of `warn`/`fail` as a
reason for `status: "partial"`; `nanopub.py run --strict` exits 4 when it is
`fail`.

## 8. Worked example

Block `p3_b7`, page 3, section "3 Results". The block text is 63 characters:

```
SparseFormer achieves 27.1 BLEU on WMT 2014 in our experiments.
```

| element | span | text |
|-|-|-|
| subject | `[0, 12)` | `SparseFormer` |
| predicate | `[13, 21)` | `achieves` |
| object | `[22, 31)` | `27.1 BLEU` |
| qualifier `metric` | `[27, 31)` | `BLEU` |
| qualifier `dataset_or_metric` | `[31, 43)` | `on WMT 2014` |
| qualifier `dataset` | `[35, 43)` | `WMT 2014` |
| qualifier `context` | `[43, 63)` | `in our experiments.` |

`bind` computes `anchor_end = 31`, `anchor_start = 0`. The dataset and the
dataset-or-metric span are forward qualifiers that start at or after `29` and end
within `181`, so both are admitted; the metric span starts at 27 and ends at 31, so
it is not admitted as a *qualifier* even though the object already contains it. The
context phrase is near: it is recorded, never used to extend.

The window starts as `[0, 31)` (subject through object), then extends to `[0, 43)`
because the admitted dataset-or-metric phrase ends 12 characters later (<= 150).
The quote is:

```
SparseFormer achieves 27.1 BLEU on WMT 2014
```

Recorded values: `window_chars: 43`, `block_chars: 63`, `window_fraction: 0.6825`,
`starts_at_mention: true` (`0 == subject.start`), `ends_at_mention: true`
(`43 == dataset_or_metric.end`), `single_sentence: true`, `sentences: 1`,
`minimal: true`, `context_chars: 0`, `antecedent_required: false`,
`evidence_grade: "A"`, `status: "bound"`, `text_mode: "verbatim"`, and the quote is
the claim text. `covers` is `["subject", "relation", "object"]`. The qualifiers'
`in_evidence` flags are `true` for metric, dataset_or_metric and dataset, `false`
for context.

The claim key is `sparseformer|achieves|1|271bleu`; the identifier is
`urn:nanopub:local:` + 40 hex of `sha256(paper.sha256 | claim_key |
qualifier_fingerprint)`.

A leading-qualifier variant shows why grade and minimality are separate:
`On WMT 2014, SparseFormer achieves 27.1 BLEU in our experiments.` puts the dataset
at `[3, 11)` and the subject at `[13, 25)`. The leading forward qualifier snaps the
window start to the sentence start `0`, which is three characters before the
dataset mention, so `starts_at_mention` is false and `minimal` is false — while the
grade remains A, because all roles are present in one sentence and 27.1 is quoted.

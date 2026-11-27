# Design notes

Why the pipeline is shaped this way, and what was rejected.

## 1. The problem, stated honestly

A base agent asked to translate a paper fails in five specific ways, and only one
of them is about vocabulary:

| failure | what it looks like | why it happens |
|-|-|-|
| paragraph drift | a paragraph disappears at a page break; two paragraphs arrive merged | the agent reads a linearization, not the layout |
| term drift | "attention" is 注意力 in §1 and 关注 in §4 | a prompt-level glossary is a suggestion |
| fact drift | `N = 6` becomes `N`, `[13]` disappears, "cannot" becomes "can" | nothing checks |
| unverifiable output | "see section 3" with no page or box | the output shape has no anchor |
| invented completeness | a scanned page is summarized from context | no honest failure path |

The design follows from that: make the deterministic parts deterministic, give the
model a self-contained job, and make every remaining claim checkable.

## 2. Division of labour

```
code:  find paragraphs, keep ids stable, extract terms, plan batches,
       verify numbers/citations/terms, assemble evidence
model: produce the target language
```

The alternative — have the code call a translation API — is rejected because the
skill has to run with no network and no model of its own. The alternative of
letting the model do segmentation too is rejected because a model that also
chooses the paragraph boundaries can hide a lost paragraph inside a fluent output.

## 3. Unit identity

Units are `U0001…` in reading order, assigned once and never recomputed from
content. Consequences that matter:

* `coverage.missing` is a real count, not a guess: a paragraph either has a unit
  or the extraction never produced it (reported separately).
* Batch payloads never carry a renumber, so an interrupted run resumes.
* Evidence anchors (`page`, `bbox`, `section`) ride along, so `bilingual.md` can
  point at a box on a page.

Rejected: hashing paragraph text for ids. Stable under re-segmentation, but a
changed hyphen would produce a "new" paragraph and silently orphan the old
translation.

## 4. Segmentation

The bundled engine reconstructs reading order from glyph geometry: gutters split
columns, baselines group lines, font size and case mark headings and captions.
Measured on this machine (python 3.12, standard library only):

| document | pages | units | paragraphs | median paragraph |
|-|-|-|-|-|
| Attention Is All You Need (arXiv 1706.03762) | 15 | 221 | 145 | 184 chars |
| BERT (arXiv 1810.04805) | 16 | 497 | 438 | 54 chars |

BERT's PDF comes back mostly as single-line blocks — the engine's line grouping
does not hold on that layout. The skill repairs it with a geometry pass (left-edge
discipline, line-gap vs paragraph-gap, ragged-right sentence ends, bullet bodies),
which took it from 1113 to 497 units. That pass is deliberately conservative:

* a left edge moving **right** starts a new paragraph (an indent), so an indented
  opening line is not mistaken for a continuation;
* a gap wider than half the font size is a paragraph gap, not line spacing;
* a short line ending in `.` ends a paragraph even at small gaps;
* bullet-led lines keep the body lines that follow them.

Rejected: reflowing with PyMuPDF, which merges better on some PDFs. It is an
optional dependency that may be absent at evaluation time, and a second backend
would give two different paragraph sets for the same paper — the alignment
guarantee would then depend on which one ran.

Two duplications are removed on purpose: an abstract detected as both front matter
and body paragraph (which would otherwise be translated twice and counted twice),
and a title arriving as both front matter and first heading.

Figure labels (short strings inside a small image region) are kept out of the
translation: translating "Pre-training" or "System Dev Test" out of a diagram
produces fragments no reader can place. The region guard requires the box to cover
less than 35% of the page, because some engines report a whole-page box around a
figure plus its caption, and dropping that would delete real text.

## 5. Glossary as a constraint system

A term is a row with a status, and only `locked`/`keep` rows are enforced. Three
decisions make enforcement fair:

**Overlap resolution.** Enforcing `convolutional` → 卷积的 *and*
`convolutional neural network` → 卷积神经网络 is unsatisfiable: the second does not
contain the first. A term is therefore only enforced if it has an occurrence
outside a longer enforced term. Partial coverage keeps it (so a standalone
"convolutional layers" is still covered), full coverage marks it `covered_by` and
drops it from enforcement. This is computed per paragraph, not just globally,
because coverage differs between paragraphs.

**Debatable renderings are not auto-locked.** The seed glossary marks rows whose
note starts with `confirm` (e.g. whether *Transformer* stays in Latin script).
`--accept` skips them: they stay suggestions in the payload. A glossary that
silently locks a reviewer's least favourite rendering is worse than no glossary.

**`keep` is a first-class status.** Many terms must stay in Latin script (BLEU,
softmax, ReLU, model names). Encoding that as `target = ""` would look like a
missing translation; `keep` says "the source form must appear", and it is checked.

## 6. Batching against a fixed request budget

The harness budget is a fixed number of model requests, so one batch is one
request and the plan must fit. Defaults (`--max-chars 5000`, `--max-units 10`)
target that. `--max-batches 40` is a hard-ish cap: over it, the planner repacks at
a larger character size and logs the fact. A section change is a *soft* break — it
only splits a batch that is already reasonably full, because splitting on every
heading produced one request per heading (96 batches for a 15-page paper).

Context carried into each batch: the glossary subset that actually applies to its
units, plus the previous paragraph's source and target tails, so a continuation
across a page break reads continuously. Batch payloads are patched in place when
the glossary changes, so locking a term after batch 3 never requires redoing
batches that are already done.

## 7. What is checked, and why string tests

Each rule is a stated string test, not a model judgement, so a reviewer can audit
it: numbers as a multiset (so reordering is fine, dropping is not), citations by
their bracket contents, references by the localised marker plus the number
(`Figure 2` → 图 2), formula tokens verbatim, negation by cue counts, terms by the
locked target string.

The trade-off is explicit: a fluent mistranslation that keeps every number and
citation passes. That is why the report has a "what these checks cannot tell you"
section and why `review_queue.csv` exists. Claiming more than that would be
dishonest and would also make the checks useless — a reviewer who cannot tell what
a pass means cannot trust a failure either.

Severity was tuned on real text: `while` only counts as a contrast cue mid-sentence
(`work performed while at Google` is temporal), single-letter units (`m`, `s`, `g`)
were dropped from unit protection because `2 Method` is not a measurement, and
number extraction runs as a multiset so `1,000` and `1000` agree.

## 8. Verbatim policies

| kind | policy | why |
|-|-|-|
| author list | verbatim | transliterating names breaks citation search |
| reference list | verbatim by default | a translated reference cannot be resolved; `--translate-references` if asked |
| display formula | verbatim | the translation of a formula is the formula |
| table | translate header and prose cells, keep numeric cells | a translated number is a wrong number |

## 9. Honest failure

Every stage records instead of raising: unreadable pages, encrypted files, OCR
availability, repaired cross-references. `status` is `ok` / `partial` / `failed`
with `status_reasons`, and `partial` names the paragraphs at fault. A page with no
text layer is reported in `uncertainty` and left untranslated — it is never
reconstructed from context.

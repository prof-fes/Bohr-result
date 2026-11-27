# paper-section-notes

A skill that turns a paper into **section-aligned, evidence-anchored structured
notes**: the skeleton comes from the paper's own headings, every note line
carries a `[p3·p3_b7]` anchor, and a verifier re-checks every anchor against the
PDF afterwards.

Submitted for **阅读10｜文献总结与结构化笔记** (`product-arena-06-6d8cf72b`).

## The problem

A general-purpose agent asked to "read this paper and give me notes" produces a
fluent summary with three failures that are hard to see from the outside:

1. **The skeleton is a template.** "Introduction / Methods / Results / Discussion"
   is imposed even on a paper whose argument runs §1 problem → §2 prior art →
   §3 model → §4 why → §5 training → §6 results → §7 conclusion. The notes then
   claim a structure the paper does not have.
2. **The locators are vague.** "See Section 3" or no citation at all. A reader
   cannot check whether a claim is the paper's or the summarizer's.
3. **The gaps are silent.** A field the paper never reports is filled with a
   plausible sentence, because a complete-looking card looks better than an
   honest hole.

This skill attacks those three, and nothing else.

## What it does

| Layer | Produced by | Content | Checked by |
|-|-|-|-|
| skeleton + evidence | `scripts/notes_builder.py` | sections from the heading tree and block partition; roles; evidence candidates per slot; paper card; knowledge points; gaps | re-parse + anchor verification |
| prose | the reading model (`--agent`) | section purpose/method/result/conclusion, card values, definitions | every claim anchored; unanchored ones listed |

The machine layer alone is a complete, honest deliverable (each slot is the
paper's own sentence, marked `provenance: "extractive"`). The model layer turns
those sentences into notes. A run that stops early is still a valid result that
says what it is — that is deliberate, because the harness budget is finite.

## Quick use

```bash
python3 scripts/notes_builder.py run --input /input/case.json --out /app/output
```

writes `result.json`, `notes.md`, `notes.json`, `paper_card.{json,md}`,
`knowledge_points.json`, `evidence.jsonl`, `index.json`, `worksheet.md`,
`verification.json`, `notes_map.png`, `parsed.md`, `run.log`.

With the written layer:

```bash
python3 scripts/notes_builder.py run --input /input/case.json --out /app/output \
    --agent /app/work/agent_notes.json --fix-relocated
```

Verification of any note pack, using only the notes and the original PDF:

```bash
python3 scripts/notes_builder.py verify --notes /app/output/notes.json --pdf /input/paper.pdf
```

Full instructions: `SKILL.md`. Field-by-field: `reference/OUTPUT_SCHEMA.md`,
`reference/FIELD_DICTIONARY.md`, `reference/ANCHORS.md`. Why it is built this
way: `reference/DESIGN.md`. When it misbehaves: `reference/TROUBLESHOOTING.md`.

## What is verified, and what is not

Verified mechanically on every run:

* every anchor's page, block, quote, character span and box;
* that the section partition covers every non-heading block exactly once;
* that a second, independent parse reproduces the same section boundaries;
* that every section title matches its heading block;
* that every number in a claim appears in that claim's evidence;
* that every declared output field either has a value or is listed as missing.

**Not** verified: whether the prose is a good summary, whether the choice of the
most important finding is right, whether a limitation the authors did not state
is really absent. Those are the model's and the reader's job, and the note says
which lines came from which layer (`provenance`, `confidence`, `kind`).

## Local validation (real runs, not scores)

Run during development on this machine, on public arXiv papers, with the
standard library only:

| Paper | Pages | Sections (content) | Anchors | Precision | Verification | Gaps | Dropped headings |
|-|-|-|-|-|-|-|-|
| `1706.03762` Attention Is All You Need | 15 | 25 (24) | 470 | 1.0 | pass | 14 | 30 |
| `1810.04805` BERT | 16 | 24 (23, incl. 3 appendix) | 512 | 1.0 | pass | 18 | 13 |
| self-test fixture (2 pages, generated) | 2 | 8 (7) | 97 | 1.0 | pass | 8 | 0 |

"Dropped headings" are the candidate headings the extractor found that were not
sections — table rows, figure labels, author lines — each listed with its reason
in `alignment.dropped_headings`. On the attention paper that is mostly the two
large result tables; keeping them would have replaced the argument with the
tables' coordinates.

`selftest` = 38 invariants, all passing, including two negative controls (a note
with a broken block id and a note with an invented number are both caught). The
fixture is generated in the test, so the suite runs with no inputs and no
network.

Two reading-engine bugs and one typography bug were found by running on those
real papers and are fixed in the vendored copy — see `reference/DESIGN.md §7`.
One of them (BERT's paragraphs being shredded into one block per line) changed
every downstream number in the first row of this table, which is why the table
lists section counts rather than a single score.

## Honest limits

* Slot text is **extraction**, not comprehension: when no sentence carries the
  cue for a move, the slot is empty or a labelled `role-default` pick, not a
  guess. A model layer is what turns it into prose.
* Reading order can still be wrong on a page whose columns are closer than the
  gutter threshold; `quality.block_coverage` is where that shows.
* Formulas keep symbols and sub/superscripts but are linear, not LaTeX.
* Figures are boxes with captions; the note never describes a figure it has not
  seen.
* `compare` puts cards side by side; it does not judge which paper is better.

## Files

```
SKILL.md                      the skill: when to use it, how to call it, the model-layer format
README.md                     this file
GITHUB_URL.txt                public location of this work
scripts/notes_builder.py      CLI: run / seed / compile / verify / search / compare / probe / contract / selftest
scripts/notes/                model, sections, extract, fields, anchors, emit
scripts/selftest_notes.py     fixture paper + 38 invariants
scripts/parse_documents.py    the reading engine's CLI (vendored from paper-structure-parser 1.0.0)
scripts/pdfkit/               the reading engine
reference/                    schema, field dictionary, anchors, design, troubleshooting
examples/minimal/             one end-to-end invocation with a worked, labelled example
```

Dependencies: Python 3.8+, standard library only. Pillow is optional (one PNG).
An OCR engine is optional (scanned pages); its absence is reported, not assumed.

Version 1.0.0 · schema 1.0 · the reading engine is `paper-structure-parser`
1.0.0 with three fixes documented in `reference/DESIGN.md §7`.

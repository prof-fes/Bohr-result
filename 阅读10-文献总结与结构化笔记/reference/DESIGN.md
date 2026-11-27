# Design

Why the pipeline is shaped the way it is, and what it was chosen over.

## 1. The shape: machine evidence, model prose, checked anchors

Three ways to build a paper-notes tool, and why this one is neither of the first
two:

| Approach | What it gives | Where it fails on a real paper |
|-|-|-|
| **One long prompt** ("here is the paper, write notes") | fluent notes in one pass | the skeleton is a template, not the paper's; there is no way to tell which sentence each claim came from; nothing can be re-checked |
| **Extractive summary** (rank sentences, glue them) | every sentence is really in the paper | the result is a reading list, not a note: no purpose/method/result/conclusion structure, no card, no idea what the paper *does* |
| **This**: machine layer + model layer + anchor verification | the skeleton is the paper's, the prose is written, every claim is checkable | needs two actors and a file format between them — which is the point |

The split is what makes the deliverable robust: `run` alone produces a complete,
honest note pack (extractive, marked as such). `--agent` upgrades the prose. If
the model runs out of budget, is confused, or writes nothing, the result is
still a valid deliverable that says what it is — not an empty file.

The `provenance` field is the whole contract in one string: `extractive` (the
paper's sentence), `model` (written, anchored), `model-unanchored` (written,
nothing to anchor it to — reported, and the status drops to `partial`).

## 2. Section alignment: use the paper's own outline, then police it

The skeleton is derived from the heading tree and the block partition:

* a section runs from its heading to the next heading of the same or shallower
  level;
* each non-heading block belongs to the nearest heading above it;
* a parent's *own* blocks stop at the first child heading, so nothing is counted
  twice and the partition is checkable (`partition.ok`).

Alternatives considered:

| Alternative | Why not |
|-|-|
| Fixed IMRaD template | the failure the task is about: a note that claims "Methods" for a paper with three method chapters loses the argument |
| Fixed-size chunking | guarantees the section boundaries are wrong |
| LLM-inferred outline | cannot be verified, and cannot be reproduced |
| PDF bookmarks only | most arXiv PDFs have none or have stale ones |

The heading tree is not trusted blindly either. On a real paper the extractor
hands back table rows ("24.6 39.92 2.3 × 1019"), figure axis labels ("Input-Input
Layer5"), author lines, and paragraph fragments ("as of the date of writing.") as
headings. Every candidate is tested (letters, number plausibility, punctuation,
word count, whether it sits inside a table box) and rejects are counted in
`alignment.dropped_headings` with their reason. Dropping a real heading is worse
than keeping a stray one, so the tests are conservative: a heading is only
dropped when it *provably* is not one.

Two structural relations are kept because they are what "the argument" means:
`parent`/`children` (nesting) and `continues_from`/`continues_to` (reading order
across the tree). A note that lists §1–§7 with no nesting is a table of contents,
not an argument.

## 3. Roles: a reading claim with a provenance

A role is assigned from the heading text first (`method`, `experiments`, …,
bilingual, numbered or not), then from body cues, then inherited from the parent
("3.2 Scaling" inside "3 Method" is method), then `unknown`. `role_source` records
which, and `unknown` produces a gap rather than a guess.

The role does two jobs:

1. it says which slots a section is *expected* to answer (a conclusion is expected
   to state a conclusion even if it never says "in conclusion");
2. it makes the paper card's fields findable: `research_question` is looked for in
   the abstract first, then the introduction.

Alternatives: keyword-only roles (fail on "4 Why Self-Attention"), LLM-assigned
roles (unstable across runs), position-only roles (fail on papers that put related
work at the end). The layered rule is boring and mostly right, and when it is
wrong it says so.

## 4. Slots: cues, then position, and never a bonus without a cue

A slot candidate must carry a cue for its move before any bonus applies. This was
a real bug found by inspecting output: role affinity (+0.6), length (+0.2) and
position (+0.5) could push a sentence with no cue at all over the threshold, so
the "data" field of a paper about anchor notes was filled with a sentence about a
block identifier. The rule now is: cue first (`cue < 0.45` → reject), bonuses
only rank what already qualifies.

When no sentence qualifies, there is a second pass: `role-default` picks the
section's own sentence that best fits the slot positionally (for `purpose`: the
sentence that says what was done; for `result`: the first with a metric; for
`conclusion`: the last qualifying one). These are labelled `kind:
"role-default"`, and fields that must be *stated* rather than inferred
(`research_question`, `gap`, `limitations`, `conditions`) refuse them.

Deduplication is per section: a sentence may answer one slot. Four identical
lines in four slots look like a summary and are worth less than one line plus a
declared gap — an early version of this tool did exactly that, visible in
`work/` during development.

## 5. The paper card: present when absent

The card has fixed fields so two papers can be compared field by field. The
interesting design decision is that a field is never dropped: when nothing is
found it is `not_reported` with a gap saying what was searched and where a human
should look. A missing limitation is a real finding about a paper — silence would
be a hole.

`conditions` and `limitations` get a stricter treatment than the rest: they are
marked `weak` unless the cue stack is strong, because a "condition" taken from
the wrong sentence is worse than an admitted gap. Knowledge points follow the
same rule: a term defined twice, differently, keeps both definitions and is
reported as a conflict.

## 6. Verification: the only part that can be wrong

Everything else is judgement. Verification is mechanical: re-read the PDF, index
the blocks, and for each anchor check page, block, quote, span, and box. A quote
that exists elsewhere is *relocated*, not deleted, because a wrong pointer is the
most common real error and the most useful thing to fix automatically.

The two process-level checks matter most for the task's "can the split be
audited" question:

* **partition** — every non-heading block belongs to exactly one section, and no
  section cites a block that is not in the document;
* **reproduced** — a second, independent parse yields the same section
  boundaries.

Both are cheap, both can fail, and both are reported in `result.json`.

## 7. The reading engine, and the three fixes it needed

`scripts/pdfkit/` and `scripts/parse_documents.py` are the engine from
`paper-structure-parser` 1.0.0 (same author, same repository), vendored so this
skill is self-contained. Running it on this task's real papers found three bugs
that mattered for notes, and all three are fixed here:

1. **Paragraph shredding** (`pdfkit/layout/__init__.py`). The document pipeline
   analyses pages twice: once with default typography to estimate the body size,
   then again with the estimate. The second pass was skipped when a page's own
   body size differed from the document estimate by more than a *fixed* 0.15 pt.
   For a paper whose page body size differed by 0.18 pt (BERT, 10.91 vs 10.73),
   the page kept `body_size = 10.0`, so every 10.91 pt body line was "bigger than
   the body" and the heading splitter promoted it — turning every paragraph into
   one block per line. The tolerance is now relative (`max(0.15, 0.02·body)`) and
   the heading splitter has a second gate (no lowercase starts, no function-word
   tails).
2. **Hyphenation join** (`pdfkit/layout/ordering.py`). A line broken after a
   hyphen was always glued without it, so "English-" + "to-German" became
   "Englishto-German" — a mangled word inside a result claim. The join now keeps
   the hyphen when the second half is capitalised, starts with a digit, itself
   contains a hyphen, or when the stub already carries a hyphen (a compound
   boundary: "left-to-" + "right"). One residual case remains and is documented
   rather than hidden: a compound broken after its first hyphen whose tail is a
   plain lowercase word ("sentence-" + "level" → "sentencelevel") is
   indistinguishable from a real hyphenation ("informa-" + "tion") without a
   lexicon, so it is joined. The quote is still on the page; only the hyphen
   moved.
3. **Typeset ligatures** (`pdfkit/layout/formulas.py`). `ﬁ`/`ﬂ`/`ﬀ` were left as
   single glyphs, so notes read "speciﬁc" and "ﬁne-tuning". They are folded to
   letters at extraction; normalisation makes both forms compare equal, so
   verification is unaffected.

The fixes are in the vendored copy only; the 阅读01 submission is untouched.

## 8. What was rejected

* **Asking the model to produce the JSON directly.** The anchors would be
  invented. The model writes text and *cites*; the tool resolves the citation and
  refuses to invent one.
* **Embedding-based sentence ranking.** No model, no network at runtime, and the
  ranking would not be explainable. Cue phrases are inspectable and localisable —
  a wrong pick can be traced to the phrase that caused it.
* **A vector store for search.** The note pack is one paper; an inverted index
  over ~2 000 entries built in 50 ms is enough, and it stays a text file a human
  can read.
* **Auto-summarising with the abstract as the "overview".** The overview field is
  extractive when the model writes nothing, and says so.

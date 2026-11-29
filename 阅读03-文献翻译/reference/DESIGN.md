# Design notes

This file records the decisions behind `paper-translate` 2.0.0 and, where it
matters, the alternative that was rejected. It is written for the next person who
has to change the skill, not for marketing.

## 1. The skill translates nothing

**Decision.** The scripts never call a model. They segment, plan, ingest, check
and assemble; the target text always comes from the agent or a human.

**Why.** An MT call inside the skill would be invisible in the evidence: the
result would claim a translation but nobody could tell which paragraph came from
which request, and a failing batch would look like a successful run. Keeping the
model outside means every target string is traceable to one batch file and one
unit id, and the check layer can be honest about what it verified.

**Rejected.** Bundling a small local MT model (impossible in a 50-file, 2 MB text
bundle), or calling a translation API (non-reproducible, needs credentials).

## 2. A glossary row is a constraint with an authority

**Decision.** Every row has a `status` (`locked`, `keep`, `proposed`, `rejected`)
and an `authority` (`case`, `agent`, `seed`, `discovered`). A violation of a
`case`/`agent` row is an error; a violation of a `seed`/`discovered` row is a
warning.

**Why.** The task's own wording is "术语表能否被真正执行而不是写在提示里". A
check that only fires when a human locked the term is enforceable; a check that
fires on every machine guess produces noise, and noise is how term checks get
disabled. The authority column keeps both: the machine may suggest, the
declaration blocks.

**Rejected.** Enforcing every match of the seed glossary. The seed contains
debatable renderings (`dropout` → 随机失活 vs `Dropout`, `baseline` → 基线 vs
基准); enforcing them would turn a legitimate stylistic choice into a failure.

## 3. Overlap resolution instead of "longest match wins"

**Decision.** A term whose every occurrence sits inside a longer term's match is
marked `covered_by` and is not enforced separately.

**Why.** `convolutional` inside `convolutional neural network` is the normal case,
not a bug: requiring 卷积 *and* 卷积神经网络 in the same paragraph is a
contradiction (卷积神经网络 does not contain the standalone word 卷积). Only when a
shorter term also occurs *outside* the longer match is it enforced on its own.

## 4. Lines are grouped by vertical band, not by baseline

**Decision.** The PDF reader assigns a glyph run to the line whose vertical
centre is within a tolerance of the run's centre, and orders runs inside the line
by x.

**Why.** Baseline equality looks correct until the first superscript: `[13]`
comes back as `[` `]` plus a stray `13` two lines above, `N = 6` splits into `N`,
`= 6`, and `Sublayer(x)` becomes `Sublaye` + `r(x)`. That is not cosmetic - the
paragraph text is then wrong, and every downstream check compares against wrong
source text. The tolerance also folds inline math back into its sentence.

**Rejected.** "Sort all glyphs by y then x and concatenate" - it silently
interleaves two columns and mangles every formula.

## 5. Two-column reading order by bands

**Decision.** Detect a gutter in the middle 30% of the page; split the page into
horizontal bands at full-width lines (title, abstract, full-width figures);
inside a band read the left column before the right.

**Why.** A naive left-column-then-right-column page order breaks on the standard
scientific layout, where the abstract spans both columns and the body starts
below it. Band splitting handles both without a layout model.

## 6. Untranslated is a coverage gap, not a check error

**Decision.** A paragraph with no target text is reported as `untranslated`, is
counted in `coverage` and `uncertainty`, and does **not** increment the error
count.

**Why.** Conflating "not done yet" with "wrong" makes the summary useless: a
first `run` with zero translations would report 238 errors. The status machine
uses coverage for completeness and errors for quality, which is also how
`verify` can assert "status ok implies every paragraph translated and zero
errors".

## 7. The budget is planned up front, in priority order

**Decision.** `--max-batches` (default 10) × `--chars-per-batch` (default 2800)
is the whole budget. The planner packs title, abstract, headings and captions
first, then body paragraphs in reading order, and records the deferred ids.

**Why.** A skill that plans "one batch per page" and discovers the request cap
half-way through delivers nothing but a truncated paper. Spending the budget on
the parts that carry terminology and structure means a partial result is still
useful, and `plan.deferred_ids` makes the truncation auditable.

## 8. Text-only artifacts

**Decision.** Every submitted file is UTF-8 text; the PDF reader is bundled
source rather than a dependency; `bilingual.docx` is written only if
`python-docx` happens to be installed.

**Why.** The platform's Skill resource precheck accepts a narrow set of
extensions (`.md .py .json .sh .txt .csv .bib`) and rejects binaries, caches and
dot-files. A skill that needs `pip install` at evaluation time is a skill that
fails when the network does. The optional Word export is a convenience, never a
requirement.

## 9. Idempotency and resume

**Decision.** `prepare` writes a manifest; `apply` merges translation files into
it without ever deleting earlier work; `assemble` rebuilds every deliverable from
the manifest in under a second; `verify` re-reads from disk.

**Why.** The realistic failure mode is "the budget ran out in the middle". Merging
(never deleting) means re-running `prepare` on the same document resumes; a
changed document (different source hash) drops the stale translations explicitly
and says so in the log.

## 10. What was deliberately left out

* **OCR.** A scanned PDF is reported with its page numbers; guessing text from a
  bitmap and calling it a translation would be fabrication.
* **Sentence-level alignment of the target.** Translators legitimately merge and
  split sentences; the skill records source sentence ids and reports a
  sentence-count drift as a warning instead of pretending to align.
* **Table reconstruction.** Table rows are kept as `a | b | c` text and their
  numbers are checked; re-laying-out a table without its original geometry is a
  separate problem.
* **Automatic repair of a wrong Chinese rendering.** `--repair` only replaces a
  term that was left verbatim in the target. Replacing one Chinese rendering with
  another is a judgement call, so it goes to the review queue.

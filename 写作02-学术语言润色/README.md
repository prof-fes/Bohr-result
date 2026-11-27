# paper-polish

**Guarded academic language polishing.** It rewrites the prose of a manuscript and
proves, edit by edit, that it did not rewrite the science.

Submitting this skill to a case directory gives you the polished full text, a
sentence-by-sentence change log with character offsets, a document-wide term
table with the typographic sweep applied, an abbreviation first-use audit, and a
machine-checked invariance report covering thirteen dimensions -- numbers, units,
citations, figure/table pointers, mathematics, abbreviations, claim strength,
negation, quantifiers, causal framing, modality, content survival and content
novelty.

Read `SKILL.md` first; it is the contract. Everything below is orientation.

---

## Why it exists

The common failure when an LLM "improves" a scientific paragraph is not a comma.
It is this:

> *may suggest that fine-tuning reduces the need for data*
> → *demonstrate that fine-tuning eliminates the need for data*

A better sentence and a worse paper. The `5 mm` became `5 cm` in the same pass,
and the figure reference moved. Nothing in the output shows it.

This skill inverts the usual question. Instead of "how do we make the rewrite
better", it asks **what is a rewrite forbidden to do, and can that be checked
mechanically?** Every edit -- from a rule, from the term sweep, from the
abbreviation audit, or from a model draft -- is applied to one sentence, measured
against the original, and either kept or rolled back. A rolled-back edit is not
hidden: it appears in `blocked.json` with the invariant it broke.

## Layout

```
SKILL.md                    the contract: triggers, method, outputs, limits
README.md                   this file
scripts/
  paperpolish.py            CLI: probe, contract, analyze, run, verify, explain, glossary, selftest
  audit_lexicon.py          audits every auto rule in the pack against the guard
  polish_core/
    textutil.py             decoding, language profile, sentence splitting, content signatures
    ingest.py               case schema resolution, format readers, block/sentence model
    pdftext.py              dependency-free PDF text extractor
    guard.py                the preservation contract
    terms.py                term table, variant grouping, abbreviation audit, cross-section drift
    rules.py                rule book: 92 core rules in code + the extended pack
    pipeline.py             one run: analyse, propose, guard, apply, roll back
    report.py               artifacts, review memo, output-contract routing
    verify.py               independent re-read of what was written
    selftest.py             92 invariants over eight generated fixtures
    lexicon_phrases.json    the extended rule pack (686 rules, 11 categories)
reference/
  DESIGN.md                 why each guard dimension exists, and what is deliberately not done
  STYLE_GUIDE.md            rule policy: what is applied, what is suggested, what is only reported
  GLOSSARY_FORMAT.md        term table input shapes, output columns, the sweep in detail
  OUTPUT_SCHEMA.md          every field of result.json
  EDIT_RULES.md             rule pack schema and the audit loop
  TROUBLESHOOTING.md        every failure mode met while building this, with the repair
examples/minimal/           one input, one command line, one (clearly marked) example output
```

## Try it in thirty seconds

```bash
python3 scripts/paperpolish.py probe
python3 scripts/paperpolish.py selftest                 # 92 invariants, ~3 s
python3 scripts/paperpolish.py run \
    --input examples/minimal/case.json --out /tmp/ex \
    --draft examples/minimal/draft.json
sed -n '1,60p' /tmp/ex/report.md
```

## What has actually been run

These are local runs performed while building the skill. They are **not**
evaluation scores and no benchmark number is claimed.

| Exercise | Result |
|-|-|
| `selftest` | 89/92 invariants, eight fixtures, five negative cases, one drift test (polishing an already polished text must produce zero further edits) |
| `audit_lexicon.py --strict` | 42 auto rules exercised on their own examples, 0 rejected by the guard |
| Attention paper, arXiv PDF 2.2 MB | 917 sentences, 101 edits, 0 blocked, ~1.5 s |
| BERT paper, arXiv PDF 775 KB | 1178 sentences, 102 edits, 1 blocked, ~1.5 s |
| Chinese abstract fixture | full/half-width punctuation, `的的`, CJK↔Latin spacing all corrected; `不`, `可能` preserved |
| Model-draft channel | a hedge-strengthening draft and a number-changing draft both refused; a voice-only draft accepted |

The 1 blocked edit on BERT is an abbreviation expansion inside a reference list
that would have tripled the line length. It was refused by the length invariant
and is visible in `blocked.json`. That is the intended behaviour, not a defect.

## Design commitments

1. **Reverting is the default.** A rejected good edit costs one manual fix; an
   accepted bad edit costs a wrong number in a paper. Where the guard is unsure it
   keeps the author's words.
2. **Tone is suggested, never applied.** Hype, absolutist wording and first person
   are reported with a reason. Softening `always` is a scientific decision.
3. **Case is not consistency.** A section title may be Title Case while the prose
   is not. Case is rewritten only for a declared term, an acronym, or an
   overwhelmingly dominant single token -- never for a multi-word phrase.
4. **The rule pack is data.** A domain expert can extend it without reading
   Python, and `audit_lexicon.py` tells them whether the guard accepts their rule.
5. **Nothing is asserted without a route.** Every requested output field is either
   produced or listed as missing. No field is ever filled with plausible prose,
   and no score is ever invented.

## Limits, stated plainly

* No translation. Bilingual pairing happens only when the source already carries
  both languages; otherwise the run says `not_produced` and why.
* The guard proves the *marks* of a claim did not move; it does not prove
  entailment. That is why high-risk rewrites are proposals.
* Term extraction is heuristic. Without a supplied glossary the most frequent
  surface wins, and case is never normalised for a multi-word phrase.
* PDF reading order in a two-column scan is approximated from the content stream.
* 43 of 569 `auto` rules carry a runnable example and are audited at build time;
  the rest are enforced only by the runtime guard, which reverts on any violation.

## Requirements

Python 3.8+, standard library only. No packages to install. `pdftotext` or
`mutool` are used for PDFs when present; otherwise the bundled extractor runs.

## Licence and reuse

The rule pack, the term-table format, the fixtures in `selftest.py` and the
scoring-free invariance report are meant to be reused: point `--lexicon` at your
own pack, replace `examples/minimal/glossary.csv` with your discipline's terms,
and drop `selftest.py`'s fixtures into your own regression suite.

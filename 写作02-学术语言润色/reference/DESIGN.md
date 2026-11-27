# Design notes

Why this skill is built the way it is, and what it deliberately refuses to do.
Read this before changing a rule or a threshold: most of the odd-looking
constraints are there because the obvious version fails in a specific way.

---

## 1. The problem is not "make the English better"

A competent writer, and every LLM, can already improve a paragraph. What neither
can be trusted to do is **leave the science alone while doing so**. The failure
mode is not a comma; it is this:

> Original: *Our results may suggest that fine-tuning reduces the need for parallel data.*
> Polished: *Our results demonstrate that fine-tuning eliminates the need for parallel data.*

That is a strictly better sentence and a strictly worse paper. A hedged
correlation became a causal claim. The `5 mm` became `5 cm` in the same pass. The
`Fig. 3` reference now points at a figure that shows something else.

So the design question is inverted from the usual one. Instead of "how do we make
the rewrite better", it is: **what is a rewrite forbidden to do, and can that
forbidden set be checked mechanically?**

Everything else follows from that.

## 2. Two channels: propose, then audit

```
        ┌──────────────┐     ┌────────────────┐     ┌───────────────┐
source ─▶ rule layer   ├────▶│ guard.verify   ├────▶│ apply | revert│──▶ polished
        │ term sweep   │     │ (per sentence) │     └───────────────┘
        │ abbrev fix   │     └────────────────┘
        │ model draft  │              ▲
        └──────────────┘              │
                                original sentence
```

Every edit -- from a regex rule, from the terminology sweep, from the abbreviation
audit, or from a model draft supplied with `--draft` -- is a *proposal* against
one sentence. It is applied, re-measured, and either kept or rolled back. The
rewriting channel and the auditing channel share no code: the guard reads only the
original and the candidate string, so a bug in a rule cannot make a bad edit look
good, and a rewording cannot argue its way past the check.

This is also why the model layer is optional. With no `--draft`, the run is fully
deterministic and still produces a complete deliverable: polished text, change
log, term table, invariance report. The model only ever *adds* revisions that the
guard then accepts or refuses.

## 3. Why these thirteen dimensions and not "meaning"

"Preserve the meaning" is not checkable. Each dimension below is a *proxy* for a
meaning change that is (a) common in real polishing, (b) mechanically detectable,
and (c) damaging when missed. A dimension earns its place only if it passes all
three.

| Dimension | The real-world failure it catches | Why detection is sound |
|-|-|-|
| numbers | a digit is "cleaned up", transposed, or silently rounded | string comparison of the numeric token |
| units | `mm`→`cm`, `mg/kg`→`mg g⁻¹` with a different denominator | `(number, unit)` pairs from a closed unit list |
| citations | `[12]` renumbered, `\cite{a,b}` reordered, a narrative citation rewritten | the citation is a syntactic island, easy to extract verbatim |
| figure/table pointers | `Fig. 3` → `Table 2` while "improving" the sentence | pointer normalised to `fig3`; punctuation folded, digits not |
| math / code / links | an inline formula reformatted into words | verbatim spans |
| abbreviations | `BERT` → `Bert`, `BERT` spelled out twice | case-insensitive multiset |
| claim strength | hedge upgraded or dropped, `significantly` deleted | graded lexicon, 0-5, plus intensifier/attenuator surfaces |
| negation | `not` lost, `cannot rule out` → `cannot confirm`, Chinese 不 dropped | cue counts and Chinese negation characters |
| quantifiers | `3 of 5` → `all`, `most` → `many`, `only` lost | a 7-level lattice, compared as a level set |
| causal framing | `associated with` → `caused by`, `correlates` → `leads to` | four relation classes from a cue lexicon |
| modality | `must` → `can`, obligation softened into ability | three modality classes |
| content survival | a clause quietly deleted, a qualifier dropped | share of original content terms retained |
| content novelty | a fact, mechanism or number-word invented | share of revised content terms absent from the whole source document |

Content novelty is measured against the **document**, not the sentence, so
spelling an abbreviation out at first use is not scored as invention: the words
already existed two paragraphs later.

## 4. Hard versus soft, and why reverting is the right default

A **hard** violation reverts the edit and is logged in `blocked.json`. A **soft**
violation is kept and surfaced in the sentence's `guard.violations`.

Reverting is deliberately the default, because the two error costs are not
symmetric. A rejected good edit costs the author one manual improvement. An
accepted bad edit costs them a wrong number in a published paper. Where the guard
is unsure, it stays with the original.

This is also why the *rubric* of the pack is "auto only for strict equivalences".
`promotional`, `absolutist`, `person` and most `colloquial` entries are
`auto: false`: they are shown to the author with a reason, and never applied. A
suggestion can be wrong without being dangerous; an applied edit cannot.

## 5. The typographic shortcut

If two strings differ only in their separators -- spaces, hyphens, slashes --
then they contain the same characters in the same order. No digit changed, no
hedge word appeared or vanished, no negation was lost. The whole battery is
vacuous, and `verify_edit` returns early on `typographic_only`.

Without this, `state of the art` → `state-of-the-art` and `Fig 3` → `Fig. 3`
would be rejected because the sentence splitter sees a new boundary or the token
counter sees a new token. With it, they pass, and nothing else is loosened
because separator-only equality is a very strong condition.

Note what this shortcut cannot catch: `re-cover` → `recover` is separator-only and
would pass. No rule in the pack does that, and a model draft doing it would also
have to be semantically innocent everywhere else. It is a known, documented
boundary, not an oversight.

## 6. Why case is treated as a different kind of edit

`Multi-Head Attention` is the title of section 3.2 and `multi-head attention` is
how the prose refers to it. Those are not inconsistent; they are a convention.
A naive "unify terminology" pass that folds them together is *wrong*, and an
early version of this skill did exactly that on a real attention paper.

So the sweep classifies each variant:

* **separator** difference (`finetuning` / `fine tuning` / `fine-tuning`) -- the
  same words, applied whenever the term is safe at all;
* **case** difference (`Dot-product` / `Dot-Product`) -- applied only when a
  provided glossary declares the form, when the term is an acronym, or when a
  single-token term is overwhelmingly dominant (3:1). Never inside a heading.

Canonical spelling is chosen by frequency, not by first occurrence. The first
occurrence of a term is very often a sentence-initial or heading occurrence; using
it as the canonical form lowercases or capitalises the whole document by accident.

## 7. Thresholds, and why they are where they are

| Threshold | Value | Reasoning |
|-|-|-|
| content survival floor | 55 % | below this the edit is a rewrite, not a polish. 80 % would reject legitimate light-verb collapse. |
| content novelty ceiling | 40 % | a third of a sentence being new words is where invention starts. Measured after subtracting the document vocabulary, so defined terms do not count. |
| length ratio hard band | 0.55-1.75 | outside this the edit is a different sentence, not an edited one. |
| length ratio soft band | 0.75-1.35 | inside the hard band but worth surfacing. |
| dominant-case ratio | 3:1 | a one-off capitalisation is a slip; a 2:1 split is a convention. |
| max glossary entries | 60 | more than this and the table stops being read. |
| sentences below which content checks are skipped | 4 content terms | statistics on three words are noise. |

## 8. What is deliberately not done

* **No synonym substitution.** Replacing `important` with `crucial` is how claim
  strength drifts. The pack has no general thesaurus.
* **No passive voice rewriting.** Voice is a genre and discipline decision
  (methods sections use it on purpose). It is reported, never applied.
* **No softening of absolutes.** `always`, `never`, `proves` are flagged with an
  explanation; changing them is a scientific decision, not a language one.
* **No translation.** Bilingual output pairs what the source already contains;
  producing the other language is a translation task with its own failure modes.
* **No sentence merging.** Splitting can be enabled with `--allow-split`;
  merging is never done, because a merge hides which claim lost its hedge.
* **No "improvement score".** A number like "readability 73 → 81" is not
  evidence. The deliverable is the change log and the invariance report.

## 9. Layout and why the modules are cut this way

```
scripts/paperpolish.py          CLI: probe, contract, analyze, run, verify, explain, glossary, selftest
scripts/audit_lexicon.py        rule pack vs guard, standalone
scripts/polish_core/
  textutil.py   decoding, language, sentence splitting, content signatures
  ingest.py     case schema resolution, format readers, block and sentence model
  pdftext.py    PDF object parser and text extractor (no dependencies)
  guard.py      the preservation contract
  terms.py      term table, variant grouping, abbreviation audit, cross-section drift
  rules.py      rule book (core rules in code + extended pack from JSON)
  pipeline.py   one run: analyse, propose, guard, apply, roll back
  report.py     artifacts and contract routing
  verify.py     an independent re-read of what was written
  selftest.py   generated fixtures, negative cases, drift test
```

`guard.py` imports nothing from `rules.py` or `terms.py`, and that direction is
enforced by review: the guard must not be able to consult the intention behind an
edit, only its text.

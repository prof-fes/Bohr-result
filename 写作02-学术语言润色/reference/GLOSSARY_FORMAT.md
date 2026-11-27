# Term table format

The glossary is both an **input** (the author's decisions) and an **output** (what
the run found). This document defines both directions, so a team can keep one
term table in version control and feed it to the skill for every manuscript.

---

## 1. Input: what a case may supply

Any of these shapes is accepted. They can arrive in `case.json` under
`glossary` / `terminology` / `terms` / `termbase` / `lexicon` / `term_table`, or
as a sibling file named `glossary.csv`, `glossary.json`, `terms.csv`,
`terminology.csv` or `术语表.csv`.

### dict of translations (simplest)

```json
{ "attention mechanism": "注意力机制", "multi-head attention": "多头注意力" }
```

### list of records (richest)

```json
[
  {"en": "fine-tuning", "zh": "微调", "abbr": "FT",
   "aliases": ["finetuning", "fine tuning"],
   "note": "统一用连字符；不写作 finetuning。"},
  {"en": "curriculum learning", "zh": "课程学习"}
]
```

Accepted keys per record: `en`/`english`/`source`/`term`, `zh`/`chinese`/`target`,
`abbr`/`acronym`/`short`, `aliases`/`variants`, `note`/`definition`.

### CSV with a header

```csv
en,zh,abbr,aliases,note
fine-tuning,微调,,finetuning|fine tuning,统一用连字符
attention mechanism,注意力机制,,
```

`aliases` may be separated by `|`, `;` or `,`. A headerless two-column CSV is
read as `en,zh`. The delimiter is sniffed (`,` `;` tab).

### How an entry is used

1. Its `en` (or `zh` when there is no `en`) becomes the **canonical surface** and
   is never overruled by frequency counting.
2. Every `aliases` entry becomes an additional search pattern for the same term.
3. Provided terms are the only ones whose **case** the sweep may rewrite, because
   a declared spelling is an author decision rather than a guess (see
   `STYLE_GUIDE.md` §6 and `DESIGN.md` §6).
4. A provided term that never occurs in the manuscript is reported under
   `uncertainty` as `glossary_term_absent` -- it is not silently dropped.
5. Two provided entries that map one key to two different surfaces are reported
   as `glossary_internal_conflict` with severity `high` and are **not** applied.

## 2. Output: `glossary.csv` and `result.json#glossary`

| Column | Meaning |
|-|-|
| `term_id` | `T01`, stable within a run |
| `canonical` | the surface the sweep enforces |
| `en`, `zh` | the bilingual pair, either may be empty |
| `abbr` | the acronym, if the text defines one |
| `variants` | every other surface seen, `|` separated |
| `occurrences` | total matches of the term, including its abbreviation |
| `first_sentence` | `sentence_id` of the first occurrence |
| `first_section` | section id of the first occurrence |
| `sections` | comma-separated section ids the term appears in |
| `origin` | `provided`, `extraction_definition`, `extraction_frequency`, `extraction_capitalised` |
| `confidence` | `high` for provided and defined terms, `medium` for mined ones |
| `autofix` | whether a **separator** difference may be rewritten automatically |

`result.json#glossary` adds `case_autofix_allowed`, `findings[]` and `sections{}`
as objects rather than CSV strings.

### Origin, in precedence order

1. `provided` -- the case's own table. Highest confidence, sets canonical form.
2. `extraction_definition` -- an acronym expansion found in the text
   (`Bidirectional Encoder Representations from Transformers (BERT)`), accepted
   only when the initials actually match.
3. `extraction_capitalised` -- a capitalised multi-word phrase occurring twice or
   more.
4. `extraction_frequency` -- an English n-gram (2-4 words) or Chinese n-gram
   (2-6 characters) occurring three times or more, filtered by a stop list and a
   technical-suffix test, capped at 60 entries overall.

## 3. The variant sweep, precisely

For a canonical surface `C`, the search pattern is case-insensitive and allows
zero to two separator characters between words. A match `S` becomes an edit when
`S != C` and `term_key(S) == term_key(C)`, where `term_key` folds case, hyphens,
spaces, slashes and full-width punctuation -- and deliberately does **not** fold
plurality, because `algorithm` and `algorithms` are two grammatical forms of one
term, not two spellings of it.

The edit is classified by `case_map(S) != case_map(C)` -- an upper/lower
fingerprint with separators removed:

| Classification | Example | Applied when |
|-|-|-|
| separator | `finetuning` → `fine-tuning` | `autofix` is true for the term |
| case | `Dot-product` → `Dot-Product` | `case_autofix_allowed` and not inside a heading |

Everything else is reported, never applied. A term spelled one way in
Introduction and another in Methods is `terminology_drift` in `findings`: the
normalisation is offered, the decision is the author's.

## 4. Abbreviation audit

`glossary.json#abbreviations.definitions` lists every expansion found, with its
sentence and character span. `registry` is keyed by the upper-cased abbreviation
and records definition count, use count and every surface seen.

| Finding | Meaning | Action |
|-|-|-|
| `abbr_defined_twice` | the same acronym is expanded twice | suggestion: keep the first |
| `abbr_used_before_definition` | used before it is spelled out | **applied**: the first use is rewritten to `Full Name (ABBR)` |
| `abbr_never_defined` | used with no expansion anywhere | suggestion: spell it out, or confirm it is standard for the venue |
| `abbr_case_variant` | `BERT` and `Bert` both appear | suggestion: unify |

The first-use fix is applied because it is mechanical and checkable, and because
the words it introduces already exist in the document -- the guard's novelty
check subtracts the document vocabulary, so spelling out a term is not scored as
inventing content.

## 5. Keeping a table across manuscripts

A term table is most useful as a file in the repository, next to the manuscript:

```
paper/
  manuscript.md
  glossary.csv        <- the author's decisions, one row per term
  case.json           <- { "inputs": ["manuscript.md"], ... }
```

Then run with `--input paper/case.json`. The sibling `glossary.csv` is picked up
automatically. To reuse the same table for a second paper, copy it and delete the
rows whose terms do not belong to that discipline: an entry that never occurs is
harmless (`glossary_term_absent`) but it is noise in the report.

To bootstrap a table for a new discipline, run `analyze` on a good paper from
that field once, take the `extraction_frequency` rows that look right, and save
them as `provided`.

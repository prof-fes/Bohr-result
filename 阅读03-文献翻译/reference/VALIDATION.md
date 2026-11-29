# Validation record

What was actually run, on what, and what came out. Every number here was measured
locally with the shipped code; none of it is a platform score. The platform's
three fixed cases are not visible to a submitter, so nothing in this file claims
anything about them.

Environment: CPython 3.12.14, Windows, no network, no third-party packages
(`python-docx` present locally, only used for the optional `bilingual.docx`).
Measurements below come from `work/dev/validate.py` (workspace harness) and from
`python3 src/reproduce.py` inside the submission bundle.

## 1. Invariant suite

```
python3 scripts/translate_paper.py selftest --out OUT
selftest: 112/112 invariants passed
```

112 assertions in nine groups: text utilities, mark detection, glossary, checks,
text-flow layout, PDF-line layout, batching/ingest, the full pipeline, and the
output contract. Ten of them are **counterexamples** that must fail on broken
input:

| Counterexample | Must be caught by |
|-|-|
| a citation id dropped from the target | `citation_missing` |
| a digit changed (`27.4` → `27`) | `number_missing` |
| a locked term left in English | `term_untranslated` |
| the source copied through unchanged | `source_copied` / `no_target_script` |
| a negation dropped | `negation_missing` |
| a fabricated number added | `number_missing` in a later run |
| a tampered `bilingual.csv` | `verify` artifact/hash and row-count checks |
| a missing material | `status: failed` with a named reason |
| an empty translation | coverage gap, not a fake error |
| `status: ok` without justification | `verify` status justification check |

## 2. The bundled example

`examples/minimal` (8 units, 7 translatable, 3 declared terms):

| Measurement | Value |
|-|-|
| `prepare` wall time | 0.06 s |
| status after `apply --repair` | `ok` |
| paragraphs translated | 7 / 7 |
| enforced terms | 3 (`mixture-of-experts`, `load-balancing loss`, `BLEU`) |
| deterministic repairs | 1 (`Mixture-of-experts` → 专家混合, recorded in `result.json.changes`) |
| check errors / warnings | 0 / 0 |
| `verify` | `OK (17 checks; 18 when `python-docx` is installed and the Word edition is written)` |

## 3. Real papers

### attention.pdf — arXiv 1706.03762, 15 pages, single column, 2.2 MB

| Measurement | Value |
|-|-|
| `prepare` wall time | 0.87 s |
| extracted source characters | 32 286 |
| units (paragraphs) | 351 |
| units by kind | 243 body, 23 heading, 6 caption, 6 table, 3 list, 50 reference, 12 author, 7 affiliation, 1 title |
| translatable units | 281 (author/affiliation/reference excluded by policy) |
| glossary rows / enforced | 23 / 9 |
| plan | 10 batches × 2800 chars; 1 batch used for the scoped run below |
| unreconstructable lines | 1 (reported in `uncertainty`, excluded from the plan) |

### bert.pdf — arXiv 1810.04805, 16 pages, **two columns**, 780 KB

| Measurement | Value |
|-|-|
| `prepare` wall time | 0.96 s |
| units (paragraphs) | 752 |
| units by kind | 339 body, 17 heading, 8 table, 15 list, 7 caption, 362 reference |
| translatable units | 386 |
| glossary rows | 40 |
| unreconstructable lines | 3 (of 752; reported, not translated) |

The two-column case is the one that forced two design changes recorded in
`DESIGN.md`: line assembly must not merge runs across the gutter, and line rhythm
must be measured **after** column ordering (measuring it on the raw line list
collapsed the median pitch and split every line into its own paragraph).

### A genuinely translated section (attention.pdf, section 1)

Four Introduction paragraphs plus the section heading were translated by hand
into Chinese, then checked by the skill:

| Measurement | Value |
|-|-|
| paragraphs translated | 5 |
| status | `partial` (only the declared scope was translated - by design) |
| check errors | 0 |
| check warnings | 1 (`causal_missing`: the source uses "since" temporally) |
| citation markers checked / missing | 8 / 0 |
| numbers checked / missing | 2 / 0 |
| enforced-term occurrences checked / violated | 4 / 0 (consistency 1.000) |
| refs checked | 0 (no cross-references in these paragraphs) |

The single warning is a good illustration of the limit stated in `SKILL.md`:
"since" can be causal or temporal, the checker only sees the word, and the
paragraph lands in `review_queue.csv` instead of being silently accepted.

## 4. Budget behaviour

A deliberately impossible budget (`--max-batches 1 --chars-per-batch 600`) on
attention.pdf produced:

| Measurement | Value |
|-|-|
| batches planned | 1 |
| units planned / deferred | 2 / 3 |
| `plan.deferred_ids` | 3 ids |
| `status` after assembly | `partial`, with the deferral named in `status_reasons` |

The point is not the numbers: it is that the skill does not silently drop the
rest of the paper. The deferral is in `result.json`, in `qa_report.md`, and in
`uncertainty`.

## 5. Failure paths exercised

| Input | Result |
|-|-|
| missing material (`inputs: ["missing.pdf"]`, empty directory) | `status: failed`, reason names the material |
| empty translation file | nothing merged, reported as a translation-file problem |
| unknown unit id in a batch | reported, other batches kept |
| malformed JSON in a batch | reported, other batches kept |
| tampered `bilingual.csv` (one row removed) | `verify` fails on the row count |
| `python-docx` absent | `bilingual.docx` skipped, md/csv unaffected |

## 6. What was not verified

1. **The platform's three fixed cases.** Not visible to a submitter. The skill's
   behaviour on an unknown case is covered by the input-shape matrix (PDF, DOCX,
   PPTX, MD, TXT, inline text, missing material), not by the real cases.
2. **Translation quality beyond the lexical checks.** No human evaluation of the
   five translated paragraphs was performed; the checks prove the numbers,
   citations and terms survived, not that the Chinese reads well.
3. **OCR.** A scanned PDF is reported, never guessed; no OCR path was exercised
   except by the absence test above.
4. **Every layout in existence.** Two real papers are not a corpus. Journals with
   unusual layouts (rotated tables, marginal notes, three columns) may segment
   badly; the ids stay stable, so the damage is localised and visible.
5. **A full-length model-driven translation.** The 10-batch plan for a 15-page
   paper was never executed end to end by a model in this validation; only the
   plan, the payloads and the apply/verify loop were exercised (on 5 real
   paragraphs and on the synthetic example).

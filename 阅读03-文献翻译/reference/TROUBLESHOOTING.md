# Troubleshooting

Symptom → cause → fix, in the order the failures actually happen.

## Input

| Symptom | Cause | Fix |
|-|-|-|
| `status: failed`, `no readable material` | the case names a file that does not exist and the input directory holds no PDF/DOCX/MD/TXT | check `case.json` `inputs`; the skill logs the missing path |
| `status: failed`, `encrypted` | the PDF has `/Encrypt` and no empty user password | provide an unlocked copy; the skill never guesses |
| `pages without extractable text: 1,2,3` | the PDF is a scan | supply a text-layer PDF (run OCR yourself first); a partial result is honest, invented text is not |
| the wrong file was translated | the input directory held several documents and the case declared none | declare the material in `case.json`; instruction files (`task.md`, `README.md`) are skipped automatically |
| `DOCX unreadable` | the file is `.doc` with a .docx extension, or a broken zip | convert to a real `.docx` |

## Segmentation

| Symptom | Cause | Fix |
|-|-|-|
| a paragraph is split in the middle | a column change or a large horizontal jump inside the line block | spot-check `bilingual.md` against the PDF; ids stay stable, so the split is consistent downstream |
| two paragraphs merged | no terminal punctuation at the break and identical geometry | same as above; the merge is recorded in the unit's `joins` |
| superscripts appear misplaced | a PDF where the raised run is far from its line | the reader folds runs within ±0.6 em; beyond that it cannot tell |
| the abstract appears twice | running headers that were not repeated enough to be detected | report it; the second copy is visible in `bilingual.md` |

## Translation loop

| Symptom | Cause | Fix |
|-|-|-|
| `apply` says `unknown unit id P0042` | the batch file used an id that is not in the manifest (typically a stale file from another document) | delete the stale file, re-run `apply`; a changed source hash drops old translations and logs it |
| `unreadable JSON` in the problems list | a batch file is truncated or hand-edited | fix the file, re-run `apply`; every other batch is kept |
| a translation seems ignored | the target was an empty string or only whitespace | write a real string; empty values are rejected on purpose |
| status stays `partial` after all batches | one paragraph still has no target, or a check error remains | `status --out …` lists the missing ids; `verify` names the failing check |
| the same run produces different ids | the input document changed | ids are assigned per document; a different PDF is a different numbering |

## Checks

| Symptom | Cause | Fix |
|-|-|-|
| `number_missing` for a number that is clearly there | the target renders it as a Chinese numeral the skill does not know (above 9999, or with a unit inside) | write the digits, or accept the finding |
| `number_extra` on a number you produced | the translation added a quantity ("three" where the source has none) | check the sentence; this is exactly the hallucination signal |
| `term_target_missing` although you used the term | the locked target has a different form (`层归一化` vs `层规范化`) | `terms --set "layer normalization=层归一化"` and re-assemble, or accept the row's target |
| `term_untranslated` | the English term was left in the target | `assemble --repair` replaces it with the locked target and records the change |
| `no_target_script` | the paragraph is still English (or only symbols) | translate it; a formula-only paragraph is downgraded to a warning automatically |
| `citation_missing` for `[3, 5]` | the target merged the range into `[3-5]` | keep the original markers; the check compares ids |
| `verify` fails on an artifact hash | a deliverable was edited after assembly | re-run `assemble`; `verify` re-reads from disk on purpose |
| `verify` fails on `coverage's translated count` | `bilingual.csv` and `result.json` disagree | re-run `assemble` (the CSV is generated from the same data) |

## Budget and harness

| Symptom | Cause | Fix |
|-|-|-|
| only the first N batches arrive | `--max-batches` was smaller than the plan | raise it, or narrow `--scope`; `plan.deferred_ids` names what was skipped |
| `python-docx not installed` in `run.log` | the image has no python-docx | nothing breaks: `bilingual.md`/`bilingual.csv` are the deliverables, `bilingual.docx` is optional |
| `/app/output` is empty after a crash | the crash happened before `prepare` wrote anything | `run` wraps the pipeline and writes a `failed` result.json with the traceback tail; if the process was killed, check `run.log` |
| the same document is translated twice | the harness re-ran `prepare` | translations resume from `<out>/work/translations/`; nothing is lost or duplicated |

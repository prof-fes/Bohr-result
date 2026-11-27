# Troubleshooting

Symptom → cause → fix. Start with `python3 scripts/translate.py probe` and read
`run.log`: every decision the skill made is written there with a timestamp.

## Nothing to translate

| symptom | cause | fix |
|-|-|-|
| exit 2, "nothing to translate" | no PDF/DOCX/PPTX/TXT/MD found | pass `--doc path`, or put the document in the input directory |
| exit 2, "no text could be extracted" | every page is a scan | provide a text-layer PDF; a scanned page is reported in `uncertainty`, never guessed |
| `prepare` says a run already exists | it protects existing translations | `--force` rebuilds (translations survive, they are keyed by unit id) |

## Segmentation looks wrong

| symptom | cause | fix |
|-|-|-|
| hundreds of very short units | the engine returned single-line blocks | the geometry pass handles most cases; check `run.log` unit count. If still fragmented, `--max-units` will not help — report it, and translate the affected section with a scope |
| two paragraphs merged into one | paragraph gap smaller than half the font size | lower the gap test only if you are sure; merging is safer than splitting for translation quality |
| a paragraph is lost at a page break | it is not lost: the unit carries `continued_from`/`continues_to` | look at the neighbouring unit in `bilingual.md` |
| abstract appears twice | front matter duplicated a body paragraph | the skill deduplicates it; if a case still shows it, record the page in `uncertainty` |
| figure labels were translated | they were longer than 90 chars or outside the image region | acceptable: they are real page text. Figure labels inside small image regions are already excluded |

## A check fires and you think it is wrong

| check | usual cause | what to do |
|-|-|-|
| `number_extra` on a heading | `2 Method` → `2 方法` keeps the number, which is correct | ignore; it is a warning |
| `ref_missing` | the reference was translated as "上图" or "前面的表" | write 图 2 / 表 1 / 第 3.1 节 explicitly |
| `limitation_missing` | "however"/"only"/"except" was smoothed away | restore the contrast; it is a real signal |
| `negation_missing` | "cannot" became 可以 | fix: this is an error, not a style choice |
| `formula_token_missing` | `N = 6` written as 六个 | keep the token verbatim |
| `term_inconsistent` | the locked target changed after translating | fix the named paragraphs, or change the lock with `terms --unlock` |
| `source_hyphen_join` | the extractor welded `Englishto-German` | translate from context; the warning stays in the queue on purpose |
| `too_short` / `too_long` | a real omission or a verbose rendering | read the paragraph; the ratio is only a hint |

## Glossary problems

| symptom | cause | fix |
|-|-|-|
| a term is never enforced | status is `proposed` | `terms --set "term=译名"` or `terms --accept` |
| a term is skipped although locked | it has `covered_by` (every occurrence sits inside a longer term) | intended; enforce the longer term instead |
| everything violates one term | an unsatisfiable target (e.g. 卷积的 inside 卷积神经网络) | change the target, or `terms --unlock` and rely on the longer phrase |
| the seed locked a rendering you disagree with | `--accept` ran without review | `terms --unlock <term>` or `terms --set "term=your choice"`, then re-assemble |

## Translation files

| symptom | cause | fix |
|-|-|-|
| `ingest` reports "not valid JSON" | a batch file has prose around the JSON | strip to the object; the schema is in the payload |
| `ingest` reports unknown unit ids | ids were copied from an older run | re-read `work/batches/*.json`; ids never change inside a run |
| units still missing after ingest | the file is not under `work/translations/` or not `.json` | move it there |
| `assemble` still says partial | translations are missing or checks failed | `status_reasons` names the count; `review_queue.csv` names the paragraphs |

## Budget and time

| symptom | cause | fix |
|-|-|-|
| "exceeded the 40-request budget; repacked to N" | the plan needed more batches than `--max-batches` | expected on long papers. If N is still large, narrow the scope or raise `--max-batches` and `--max-chars` |
| a batch is too long for one response | `--max-chars` above 9000 | lower it; the repack never exceeds 9000 |
| the run is slow | PDF layout analysis dominates (about 1.5 s for 15 pages) | expected; it is CPU-only standard library code |

## Environment

| symptom | cause | fix |
|-|-|-|
| `ModuleNotFoundError: pdfkit` | running the script from outside the skill directory | run `python3 scripts/translate.py` from the skill root, or keep `scripts/` on `PYTHONPATH` |
| `bilingual.docx` missing | `python-docx` not installed | optional; the Markdown and CSV carry the same content, `--no-docx` makes it explicit |
| Chinese output looks like `????` on Windows | console code page | the skill writes UTF-8 files; view them in an editor, or set `PYTHONIOENCODING=utf-8` |
| `selftest` fails | the environment or the code was edited | the failing invariant is named; `work/` in the scratch directory holds the fixture |

## Re-running safely

`prepare` never overwrites an existing run unless `--force` is given.
`ingest`/`assemble`/`verify` are idempotent: they read `work/translations/*.json`,
rebuild the outputs, and never delete a translation. If a run is truly wedged,
delete the output directory — the input document is never modified.

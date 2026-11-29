# paper-translate

Turn a scientific paper into a **checkable bilingual edition**: page-anchored
paragraphs, a glossary that is enforced rather than suggested, and a mechanical
audit that numbers, units, citations, cross-references, formula tokens and
logical cues survived the translation.

The skill never translates anything itself. It does the deterministic work -
segmentation, terminology, batching under a request budget, verification - and
makes the text a model (or a human) produces auditable, consistent and
resumable.

## What you get

```
result.json        the contract: status, coverage, per-paragraph evidence and checks
bilingual.md       the readable 双语对照 edition
bilingual.csv      the same table for spreadsheets
bilingual.docx     the same table as an editable document (optional, needs python-docx)
glossary.csv       every term, its status/authority/occurrences/pages
qa_report.md       what passed, what failed, what the checks cannot prove
review_queue.csv   the paragraphs a human should confirm
```

## Requirements

* Python 3.8+ and nothing else. The bundled PDF reader is standard library only.
* `python-docx` is optional and only used for `bilingual.docx`.

## Quick start

```bash
SKILL=/skills/weekly-skill      # the directory that contains this README

# one call: read the case, plan the work, write an honest partial result
python3 "$SKILL/scripts/translate_paper.py" run --input /input/case.json --out /app/output

# the working loop: one model request per batch
python3 "$SKILL/scripts/translate_paper.py" prepare --input /input/case.json --out /app/output
python3 "$SKILL/scripts/translate_paper.py" next    --out /app/output   # payload
#   ... write /app/output/work/translations/batch-001.json ...
python3 "$SKILL/scripts/translate_paper.py" apply   --out /app/output
python3 "$SKILL/scripts/translate_paper.py" status  --out /app/output

# finish
python3 "$SKILL/scripts/translate_paper.py" assemble --out /app/output --repair
python3 "$SKILL/scripts/translate_paper.py" verify   --out /app/output
```

See `examples/minimal/` for a runnable fixture with the exact commands and an
example output, and `SKILL.md` for the full contract.

## Repository layout

| Path | What |
|-|-|
| `SKILL.md` | the skill contract: trigger, inputs, outputs, workflow, limits |
| `scripts/translate_paper.py` | the CLI |
| `scripts/bi/` | the engine: readers, layout, marks, terms, batches, checks, emit, pipeline, selftest |
| `reference/` | design notes, output schema, glossary format, troubleshooting, validation record |
| `examples/minimal/` | a runnable fixture, commands, and an illustrative output |

## Honesty notes

* `status` is derived from measured coverage and measured check results, never
  from "looks fine".
* An untranslated paragraph is a coverage gap, not an error; a check error is a
  quality finding, not a missing paragraph.
* Rates are `null` when nothing was checked, not `1.0`.
* `verify` re-reads every written file from disk and re-derives the numbers, so a
  hand-edited deliverable fails the check that names it.
* `selftest` includes counterexamples (dropped citation, dropped digit, term left
  in English, copied paragraph, fabricated number, tampered table, missing
  material) - a guard that cannot fail on broken input is not a guard.

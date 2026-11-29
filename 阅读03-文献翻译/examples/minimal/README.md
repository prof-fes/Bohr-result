# Minimal example (illustrative)

A runnable fixture: five paragraphs of an English method note, a three-term case
glossary, and the output the skill produces. **The output in `example_output/` is
an illustrative example of the format, not a formal case result and not a
benchmark score.**

## Files

| File | What |
|-|-|
| `case.json` | a case description in the shape the harness supplies |
| `paper.md` | the material to translate (Markdown keeps the example small and readable) |
| `glossary.csv` | three terms: two `locked` renderings and one `keep` acronym |
| `run.sh` | the exact commands, relative to this directory |
| `example_output/work/translations/batch-001.json` | the translations written by a translator, one entry per unit |
| `example_output/result.json` | the contract for the finished run |
| `example_output/bilingual.md` | the readable 双语对照 edition |
| `example_output/bilingual.csv` | the same table as a spreadsheet |
| `example_output/glossary.csv` | the enforced term table |
| `example_output/qa_report.md` | what was checked, what passed |
| `example_output/review_queue.csv` | paragraphs a human should confirm (here: header only) |

## Run it

```bash
bash run.sh /tmp/pt-example
```

or by hand:

```bash
SKILL=..                       # the directory that contains SKILL.md
OUT=/tmp/pt-example
python3 "$SKILL/scripts/translate_paper.py" prepare --input case.json --out "$OUT"
mkdir -p "$OUT/work/translations"
cp example_output/work/translations/batch-001.json "$OUT/work/translations/"
python3 "$SKILL/scripts/translate_paper.py" apply    --out "$OUT" --repair
python3 "$SKILL/scripts/translate_paper.py" verify   --out "$OUT"
```

## What the example demonstrates

1. **Segmentation and anchors.** Seven translatable paragraphs (`P0001`–`P0007`,
   title, headings and body) plus one reference block that is segmented but not
   translated.
2. **Glossary enforcement.** `mixture-of-experts`, `load-balancing loss` and
   `BLEU` are declared in the case glossary; the run enforces all three and
   reports them in `glossary.csv` with their occurrence counts and pages.
3. **A real repair.** The supplied translation left `Mixture-of-experts` in
   English. `--repair` replaced it with the locked target 专家混合 and recorded
   the change in `result.json.changes` - a deterministic edit, not a guess.
4. **Checks that can fail.** `qa_report.md` lists the fidelity rates that were
   measured (numbers, citations, cross-references, terms). Remove a `[12]` from
   the translation and `citation_missing` fires; drop a digit and
   `number_missing` fires; copy the English through and `no_target_script`
   fires.
5. **Coverage accounting.** Status is `ok` here because 7 of 7 translatable
   paragraphs have a translation and no check error remains. Delete
   `batch-001.json` and the same commands produce `partial` with the missing ids
   named - never a silent success.

## What it does not demonstrate

* PDF layout (columns, superscript folding, cross-page paragraphs). Use a real
  paper for that; `reference/VALIDATION.md` records the runs on real PDFs.
* A model translating. The skill never translates; the batch file in
  `example_output/work/translations/` stands in for the translator's output.
* `bilingual.docx`. It needs `python-docx`, and a binary file must not ship in a
  Skill bundle.

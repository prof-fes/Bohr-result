# Minimal example

One input, one command line, one output. Everything here is a **hand-written toy**
manuscript; no evaluation case is reproduced or answered.

```
examples/minimal/
  case.json            the input contract: material, instructions, output fields, glossary
  input.md             the manuscript, with problems planted on purpose
  glossary.csv         the author's term decisions (this is what makes the sweep safe)
  draft.json           an optional model-layer draft: one sentence accepted, one refused
  run.sh               the exact commands
  example_output/      what running them produces -- illustrative only
  README.md            this file
```

## Run it

```bash
SKILL=/skills/weekly-skill

python3 "$SKILL/scripts/paperpolish.py" probe
python3 "$SKILL/scripts/paperpolish.py" contract --input examples/minimal/case.json
python3 "$SKILL/scripts/paperpolish.py" run \
    --input  examples/minimal/case.json \
    --out    /tmp/example-out \
    --draft  examples/minimal/draft.json
python3 "$SKILL/scripts/paperpolish.py" verify \
    --result /tmp/example-out/result.json \
    --input  examples/minimal/case.json
cat /tmp/example-out/report.md
```

`run.sh` is the same thing as a script. Expected exit code: `0`.

## What the input contains, and what happens to each thing

| Planted in `input.md` | Category | Outcome |
|-|-|-|
| `(Chen et al, 2022)` | mechanics | **applied**: `et al.` — the narrative citation keeps its year |
| `Fig 2` | mechanics | **applied**: `Fig. 2`; the pointer still resolves to figure 2 |
| `both low resource collections` | terminology | **applied**: `low-resource`, from the glossary |
| `adaptor,  and` | mechanics | **applied**: double space collapsed |
| `top 5 % of` | mechanics | **applied**: `5%` |
| `These data is consistent` | grammar | **applied**: `These data are` |
| `sparse adapter reports` | terminology alias | **applied**: `sparse adaptor`, the declared spelling |
| `may suggest that ... reduces` | claim strength | **untouched**: the hedge is the author's position, not an error |
| `2.4 points`, `2e-5`, `3 epochs`, `[14]`, `Table 1` | protected | **untouched**, and verified untouched |
| `Sparse Adaptor Layer (SAL)` | abbreviation + proper name | **untouched**: a proper name is not "inconsistent" with lower-case prose |
| `a lot of work to tune` | register | **suggestion only**: countable-only mapping, so it is reported, not applied |
| `pretty clear` | register | **suggestion only** |
| `always improves ... never degrades` | absolutist | **finding only**: softening these would change the claim |
| draft `B07-S01` ("considerable effort ... results are clear") | model layer | **refused** by the guard: `quantifier_changed` + `content_lost`; the sentence keeps its original wording |
| draft `B03-S04` (passive voice) | model layer | **accepted**: same content, same hedge, same numbers |

## What the output looks like

`example_output/` holds the real artifacts of the command above. The three files
worth reading first:

* `changes.csv` — the seven applied edits, each with the original span, the
  revision, a type and a reason.
* `blocked.json` — the one refused draft and the invariants it broke.
* `report.md` — the review memo: summary, term table, per-sentence edits,
  suggestions, invariance summary, open questions.

`result.json` carries the same information plus everything the run knows:
detected language and genre, the material files it read, the sentence-level guard
verdicts, and the `output_contract` routing for the five field names the case
asked for.

## Adapting it to your own manuscript

1. Copy `case.json` and point `inputs` at your file (`.md`, `.txt`, `.tex`,
   `.docx`, `.pdf`, or a directory).
2. Replace `glossary.csv` with your own term decisions, or delete the `glossary`
   key to let the run mine one from the text.
3. Set `output_contract.fields` to the names your downstream reader expects. Any
   name is routed to what the run produced, or explicitly reported as missing;
   it is never filled with plausible prose.
4. Delete `--draft` if you are not using a model layer. The rule layer alone
   produces the same deliverable.

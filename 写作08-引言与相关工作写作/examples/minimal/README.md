# Minimal example

One paper, one case file, one command. The output in `example_output/` was produced by
running the command below on the files in this directory — it is a **worked example**,
not a benchmark result, and it is not a formal test case.

## Input

`case.json` points at `paper.md`, asks for five contract fields and an IEEE reference
list:

```json
{
  "case_id": "md-fixture-01",
  "paper": "paper.md",
  "language": "en",
  "citation_style": "IEEE",
  "output_contract": {
    "fields": ["introduction", "related_work", "research_gap", "contributions", "references"]
  }
}
```

`paper.md` is a 7-reference paper with the usual shape: abstract, introduction (with an
explicit `Our contributions are: (1)…(2)…(3)…` list), three Related Work subsections,
a method, an experiments section with two numbers, and a numbered reference list.

## Run

```bash
SKILL=/skills/weekly-skill
python3 "$SKILL/scripts/introforge.py" probe
python3 "$SKILL/scripts/introforge.py" contract --input examples/minimal/case.json
python3 "$SKILL/scripts/introforge.py" run      --input examples/minimal/case.json --out /tmp/ex
python3 "$SKILL/scripts/introforge.py" verify   --result /tmp/ex/result.json --input examples/minimal/case.json
```

or simply `bash examples/minimal/run.sh /tmp/ex`.

## What the run reports

```
status      ok
checks      25 / 25 passed
works       7        groups  3        gaps  3
claims      15       contributions 3  sentences 33
cited       7 of 7 works            style IEEE (from the case)
```

## How to read `example_output/`

| File | What to look at |
|-|-|
| `introduction.md` | the four parts in order; note §1.3 cites the works the gap was derived from, and §1.4 is the paper's own enumerated list |
| `related_work.md` | one paragraph per group; each has a comparative sentence, and the works are described by the sentence the paper itself used |
| `gap_analysis.md` | the derivation table: basis works, shared limitation, the verbatim sentence, and which claim answers it |
| `contributions.md` | three items, in the author's order, traceable in `result.json → counts` and `claims.json → contributions[].evidence` |
| `related_work_matrix.md` | the comparison in table form; `not reported` is a real value |
| `references.md` | IEEE, numbered by first appearance in this text |
| `result.json` | the contract: `case_id`, `status`, `output_contract.satisfied`, `numbers`, `uncertainty` |
| `verification.json` | the 25 invariants, all passing |
| `report.md` | the human-facing memo |

## Traceability check

Pick any sentence in `introduction.md`, find it in `claims.json → sentences[]`, and read
its `origin` and `source`:

* `origin: reused` + `source.block_id` — the paper's own wording, with the block it came
  from; `python3 "$SKILL/scripts/introforge.py" explain --result /tmp/ex/result.json --id W03`
  shows the work entry behind a citation;
* `origin: composed` — connective or comparative prose written by the skill;
* `origin: quote` — verbatim evidence, used only in the gap derivation.

# paper-nanopubs

**Read a paper once, in a form that can be checked afterwards.**

This is a skill for the Bohrium "阅读14｜Nanopublication" product-arena challenge.
It turns a research paper into atomic scientific claims, binds every claim to the
smallest passage that supports it, and exports one nanopublication per claim plus
a machine-readable `result.json`.

```
paper (PDF / docx / pptx / markdown)
  → sections → sentences → clauses
  → claims  (subject + relation + object, one predicate each)
  → evidence (minimal span: block id, page, character offsets, verbatim quote)
  → quality gates (compound, insufficient, direction, subject, source, breadth, duplicates, conflicts)
  → nanopublications (TriG, four named graphs) + claims.jsonl / evidence.jsonl / claims.csv
  → answers[ ] for the task questions, each `answered` / `partially_answered` / `not_reported`
```

## Quick start

```bash
python3 scripts/nanopub.py probe                                    # what this machine has
python3 scripts/nanopub.py contract --input /input/case.json        # declared fields + questions
python3 scripts/nanopub.py run      --input /input/case.json --out /app/output
python3 scripts/nanopub.py verify   --result /app/output/result.json --input /input/case.json
python3 scripts/nanopub.py selftest --out /app/work/selftest        # 78 invariants
```

The rule layer is a complete deliverable on its own: no model call, no network,
standard library only. An optional model layer (`seed` → `--agent`) upgrades the
prose of the claims and is anchored with the same verifier, so an unanchored model
claim is refused rather than published.

## Layout

| Path | What it is |
|-|-|
| `SKILL.md` | the skill contract: when it applies, how it is called, what it outputs, its limits |
| `scripts/nanopub.py` | the CLI (`probe`, `contract`, `run`, `seed`, `verify`, `export`, `search`, `selftest`) |
| `scripts/npub/` | the extractor: document model, vocabulary, decomposition, evidence, checks, TriG, answers, emit |
| `scripts/parse_documents.py`, `scripts/pdfkit/` | the reading engine, vendored from `paper-structure-parser` 1.0.0 |
| `config/relations.json` | the controlled relation vocabulary and its cues (data, editable without code) |
| `reference/` | output schema, field dictionary, relation vocabulary, decomposition rules, evidence minimality, TriG format, design + troubleshooting |
| `examples/minimal/` | one invocation: `case.json` + `run.sh` (the harness also passes a `task.md`) |
| `examples/benchmark/` | 20 labelled claims, 5 labelled questions, and a runner that scores them |

## What is verified, not asserted

* every evidence quote is a verbatim substring of the source, re-checked against a
  **second parse** of the file (`verification.json`);
* every number in a claim is present in its evidence (`Q4`);
* the same assertion in two sentences is merged, and the second location is kept;
* two different values for the same subject+relation+dataset+metric are reported
  as a conflict — both values, neither picked;
* a claim that cannot be bound is listed as `unbound` and kept out of the
  nanopublication set;
* the TriG document is re-read by a bundled reader, and a second run of the same
  input produces byte-identical TriG;
* a tampered quote and a wrong page are both caught by the self-test's negative
  controls (`selftest`, invariants N1–N3).

## Provenance and licence

`scripts/pdfkit/` and `scripts/parse_documents.py` come from
`paper-structure-parser` 1.0.0 (written for the earlier 阅读01 challenge); they are
vendored unchanged except for three fixes found by running the reader on real
papers. `reference/DESIGN_AND_TROUBLESHOOTING.md` records the diffs. The synthetic fixture papers in
`examples/benchmark/` were written for this skill and may be reused freely.

Version 1.0.0 · schema 1.0 · vocabulary 1.0 · Python 3.8+ · no third-party runtime
dependencies.

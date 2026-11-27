# Example output — NOT a formal case result

Everything in this directory is the output of running the skill on the toy
manuscript in `../input.md`. It is here so a reviewer can see the shape of the
deliverable without running anything.

**It is illustrative only.** It is not a prepared answer for any evaluation case,
it is not a measurement of quality, and it must not be read as one. The official
cases are supplied by the platform and this directory is not consulted for them.

Files, and what each one is for:

| File | Why it is worth looking at |
|-|-|
| `result.json` | the full contract: `polished_text`, `original_text`, `changes[]`, `sentences[]` with their guard verdicts, `glossary[]`, `output_contract`, `artifacts[]` |
| `polished.md` | the deliverable itself — compare it with `../input.md`: seven edits, and the hedge `may suggest`, the `2.4 points`, the `[14]`, the `Table 1` and the two absolutes `always`/`never` are all still there |
| `changes.csv` | one row per applied edit with the original span, the revision, the type and the reason |
| `glossary.csv` | the term table: `sparse adaptor` with its variant and its alias, `low-resource` unified, plus the two terms that never occur |
| `report.md` | what a reviewer reads: summary, term table, per-sentence edits, suggestions, the rejected draft, the invariance summary |
| `proposals.json` | the four suggestions that were **not** applied, each with its reason |
| `blocked.json` | the one model draft that was refused, and the two invariants it broke |

The two things to check first:

1. `changes.csv` row `C0001` adds the period to `et al`, and `C0005` closes the gap
   in `5 %`. Both are applied because they cannot change what the sentence claims.
2. `blocked.json` records that the draft for `B07-S01` was refused with
   `quantifier_changed` and `content_lost`: it had rewritten "is a lot of work to
   tune, but the results are pretty clear" into "takes considerable effort, but
   the results are clear", which deletes the author's own hedge. The sentence
   kept its original wording.

To regenerate it exactly:

```bash
cd <skill-root>
python3 scripts/paperpolish.py run \
    --input examples/minimal/case.json \
    --out /tmp/example-out \
    --draft examples/minimal/draft.json
python3 scripts/paperpolish.py verify --result /tmp/example-out/result.json \
    --input examples/minimal/case.json
```

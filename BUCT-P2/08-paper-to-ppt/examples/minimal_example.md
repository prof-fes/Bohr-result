# Minimal example (SYNTHETIC — not a real paper, case or result)

> **This is an interface illustration only.** The "paper", figure, numbers, names,
> venue and template below are invented for this example. They are **not** a real
> publication, not a hidden case and not a score. Do not cite them as evidence.
> The submission ships no binary artifacts; run the commands in `/app/work` and
> `/app/output` of a real runtime to produce real files.

## Inputs used in this example (all synthetic)

- `/input/task.md`: "Prepare exactly 3 slides for a 5-minute lab-meeting talk from the
  supplied paper. Use the provided template. Every number/unit on a slide must come
  from the paper; keep figure captions; write speaker notes that are not a copy of
  the slide text."
- `/input/paper.txt` (a real case would normally be a PDF):
  ```
  SYNTHETIC DEMO PAPER - NOT A REAL PUBLICATION
  Abstract: On three synthetic datasets, Method A reduced mean absolute error
  from 0.61 C to 0.42 C (a 31.1% reduction) while runtime stayed at 12 ms per sample.
  Figure 1. Synthetic calibration curve for Method A on the toy benchmark.
  Limitations: The fixture uses generated toy numbers only and supports no conclusion.
  ```
- `/input/fig1.png` — a synthetic PNG treated as the real supplied figure for the
  demo (the tool would accept `provided_material` provenance here; for a PDF paper,
  extract a real figure and use `embedded_image` / `page_render_crop`).
- `/input/template.pptx` — a real `.pptx` template (here, a synthetic template built
  with python-pptx's default layouts; the tool reads its real layout names).

## 1. Inspect (discover actual files, text, template layouts)

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py inspect --input /input --work /app/work
```

Illustrative output (paths/values depend on the real case):

```
inspect: input=/input
  case: case.json | task: task.md | case_id='example-synthetic-001'
  paper: paper.txt | pdf candidates=0
  template: template.pptx | python-pptx available=True | template inspected=True
    size=13.333x7.5 in; layouts=11; existing slides=0
  source: paper.txt | txt | pages=None | text=True | chars=...
  constraint candidates: slides=... | minutes=[5] (verify against task.md)
```

Read `/app/work/source_text.txt`, `/app/work/template_report.json`,
`/app/work/inspect_report.json` and the actual `/input/task.md`.

## 2. Author `plan.json` (sketch — only the first and last slides shown)

```json
{
  "schema_version": "1.0",
  "case_id": "example-synthetic-001",
  "source": {"paper": "paper.txt", "title": "Synthetic Demo Paper — NOT A REAL PUBLICATION",
             "authors": "Synthetic Example Author", "venue": "Not a real venue", "year": "2026"},
  "brief": {"audience": "synthetic lab meeting", "duration_min": 5,
            "slide_limit": 3, "slide_exact": 3, "template": "template.pptx",
            "template_mode": "template", "language": "en"},
  "mainline": {
    "problem": "Toy calibration measurements are noisy.",
    "approach": "Method A applies a smoothing step on three synthetic datasets.",
    "key_result": "Synthetic MAE drops from 0.61 C to 0.42 C (31.1%) at 12 ms per sample.",
    "limitation": "Generated toy numbers support no conclusion."
  },
  "slides": [
    {"id": "S1", "role": "title", "title": "Synthetic Demo Paper — NOT A REAL PUBLICATION",
     "claim": "A synthetic interface example only.", "bullets": [],
     "notes": "Say clearly that this is an invented example used to illustrate the interface; no real experiment is being reported."},
    {"id": "S2", "role": "result",
     "title": "Method A cuts synthetic MAE from 0.61 C to 0.42 C",
     "claim": "In the synthetic fixture, Method A reports a 31.1% lower MAE at 12 ms per sample.",
     "bullets": ["31.1% lower error than the synthetic baseline", "12 ms per sample in the toy fixture"],
     "notes": "Walk through the figure from axes to bars, note that these are fixture numbers, and leave the runtime question for Q&A.",
     "evidence": [
       {"id": "E2-1", "kind": "figure", "source": "paper.txt", "locator": "Fig. 1, p. 1", "page": 1,
        "quote": "Figure 1. Synthetic calibration curve for Method A on the toy benchmark.",
        "caption": "Figure 1. Synthetic calibration curve for Method A on the toy benchmark.",
        "image": "fig1.png",
        "image_provenance": {"file": "paper.txt", "page": 1, "extraction": "provided_material"}},
       {"id": "E2-2", "kind": "text", "source": "paper.txt", "locator": "Abstract, p. 1", "page": 1,
        "quote": "On three synthetic datasets, Method A reduced mean absolute error from 0.61 C to 0.42 C (a 31.1% reduction) while runtime stayed at 12 ms per sample."}
     ]},
    {"id": "S3", "role": "limitation",
     "title": "The fixture is synthetic and supports no conclusion",
     "claim": "Toy values exercise the evidence pipeline only.", "bullets": ["Generated numbers: no real experiment"],
     "notes": "Close by separating the interface demonstration from any scientific claim. Offer the evidence map as backup if asked how each item was checked.",
     "evidence": [{"id": "E3-1", "kind": "text", "source": "paper.txt", "locator": "Limitations, p. 1", "page": 1,
                   "quote": "Limitations: The fixture uses generated toy numbers only and supports no conclusion."}]}
  ],
  "uncertainty": ["Synthetic example: not a real paper and not a formal case."],
  "limitations": ["Illustration only; no scientific claim, no score."]
}
```

## 3. Validate plan, build, render, audit, finalize, verify

```sh
python -B /skills/weekly-skill/scripts/deck_tool.py plan --plan /app/work/plan.json --work /app/work --out /app/output
python -B /skills/weekly-skill/scripts/deck_tool.py build --plan /app/work/plan.json --work /app/work --out /app/output
python -B /skills/weekly-skill/scripts/deck_tool.py render --pptx /app/output/deck.pptx --out /app/output/previews --work /app/work
python -B /skills/weekly-skill/scripts/deck_tool.py audit --plan /app/work/plan.json --work /app/work --out /app/output
python -B /skills/weekly-skill/scripts/deck_tool.py finalize --case /input/case.json --plan /app/work/plan.json --work /app/work --out /app/output
python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json
```

Illustrative results (for this 3-slide synthetic example, when a real renderer is
available): `plan` → 0 errors, 3/3 quotes verified; `build` → `status=built`,
3 slides, 3 notes, 1 real image; `render` → `status=rendered`, `previews/deck.pdf`
+ `previews/slide-01.png`…`slide-03.png`; `audit` → 0 errors; `finalize` →
`status=success`, `preview.status=rendered`, contract mapping filled; `verify_contract`
→ `status: pass` (or `unverified` for a prose-only contract — in that case record it
honestly and do not claim a pass).

If `python-pptx` is absent, `build` prints `BUILD BLOCKED`, exits 3 and writes **no**
`.pptx`; `finalize` reports `blocked`; `outline.md`, `evidence_map.json` and
`speaker_notes.md` are still real outputs. If no renderer exists, `render` prints
`status=unavailable`, exits 3 and writes no preview; use the harness renderer or
report the missing preview honestly. This example is synthetic; real runs use the
actual `/input` paper, figures, template and `output_contract`.

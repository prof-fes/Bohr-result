# Minimal synthetic example (NOT a formal case, NOT a prepared answer)

Everything below is invented for illustration. No real paper, template, figure
or hidden case is included in this submission; the template and content are
always supplied by the actual run input. The values in the "illustrative
output" section show the shape of the result, not a benchmark score.

## Synthetic inputs

Suppose the input directory contains:

```text
/input/case.json               # case_id = "synthetic-demo-001", output_contract = { ... }
/input/task.md                 # "Audience: lab meeting. 10 minutes. Exactly 3 slides. Full-source coverage required."
/input/template.pptx           # real target template, 16:9, layouts incl. Title Slide, Title and Content, Content with Caption, Two Content
/input/source_deck.pptx        # (variant A) a starting deck to adapt
/input/outline.md              # (variant B) an explicit outline, as below
/input/figures/fig1.png        # a real figure referenced by the outline
```

The target template is a normal PowerPoint file with a master, layouts,
placeholders, theme fonts (for example Georgia + Microsoft YaHei) and theme
colours. The tool reads those facts from the file; it does not assume them.

### Explicit outline (`outline.md`, synthetic)

```markdown
---
title: Synthetic demo deck
audience: lab meeting
duration_minutes: 10
slide_count: 3
footer: Synthetic demo - not a real paper
---

## Synthetic demo deck
subtitle: An invented example for template adaptation
[source: invented outline section 1]

## Why template inheritance matters
- Layouts own the title, body, picture and table placeholders
- Text should inherit theme fonts and colours
- Figures should stay proportional
[source: invented outline section 2]

## A figure with a page claim
![Fig. 1. Invented error curve.](figures/fig1.png) {fit=contain, source=invented Fig. 1}
- The curve is illustrative only and is not a scientific result
[source: invented outline section 3, Fig. 1]
```

For the starting-deck variant, `source_deck.pptx` already contains these
claims, a figure and speaker notes; the tool extracts them verbatim (no outline
is needed) and records each source slide/shape as the page evidence anchor.

## Invocation

```sh
# 1) plan first: template audit + mapping/geometry, no pptx (also automatic when python-pptx is missing)
python -B /skills/weekly-skill/scripts/deck_tool.py --case /input/case.json --plan-only --work /app/work --out /app/output

# 2) full build; auto-discovers template + source deck or outline
python -B /skills/weekly-skill/scripts/deck_tool.py --case /input/case.json --work /app/work --out /app/output

# 3) after rendering the built pptx to a real PDF/PNG with the host office renderer
python -B /skills/weekly-skill/scripts/deck_tool.py --case /input/case.json --render-dir /app/output/render --work /app/work --out /app/output

# 4) final structural gate
python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json
```

## Illustrative output (示例输出，非正式结果)

With a readable template, a consistent outline/source deck, python-pptx
available and a real 3-page preview supplied, the run produces:

```text
/app/output/
  result.json              # case_id, status="success", summary, contract-mapped fields, verification
  adaptation_report.md     # human-readable report generated from the same result
  template_audit.json      # masters/layouts/placeholders/theme/fonts read from the real template
  adaptation_plan.json     # page -> layout/placeholder mapping, text-fit ladder trials, image geometry
  page_audit.json          # per-page planned geometry + saved-package inheritance/geometry audit
  adapted_deck.pptx        # editable, built on the target template (3 slides, real layout/placeholder links)
  render/preview.pdf       # real preview, page count 3 == slide count 3 -> render verified
```

What the illustrative mapping would look like (layout names are examples from
the synthetic template; real names come from `template_audit.json`):

| Page | Role | Chosen target layout (scored, not fixed index) | Content placement | Image strategy |
|---|---|---|---|---|
| 1 | title | Title Slide | title placeholder idx 0; subtitle placeholder idx 1 | — |
| 2 | bullets | Title and Content | title idx 0; body/object idx 1 (theme-inherited text, 5-level ladder) | — |
| 3 | figure_text | Content with Caption | title idx 0; bullet block in body idx 2; figure in content/object idx 1, linked `p:ph idx=1`; caption strip under the fitted figure | contain: equal-ratio, letterboxed, no stretch |

The `page_audit.json` for page 3 would record, for the actual build: the
slide→layout relationship target, layout/master/theme part SHA-256 equality
with the template, the linked placeholder indices `[0, 1, 2, 12]`, the picture's
source/rendered rectangles, `aspect_error` (≤ 0.02), `crop` (all zero for
contain), `within_container=true`, `within_slide=true`, and the evidence line
`invented outline section 3, Fig. 1` in the page's speaker notes. The report
lists the scored layout alternatives and why `Content with Caption` won.

## Variants that are honestly degraded (same synthetic setup)

- **python-pptx missing** → no `adapted_deck.pptx`; `status="partial"`,
  `degraded` includes `python_pptx_missing`; `template_audit`, plan, audit
  (planned-only), report and result are still written. No `.pptx` is faked.
- **No renderer / no preview supplied** → render `unverified`, no preview
  file, `status="partial"`; if the contract requires `preview_pdf`, verification
  fails and the process exits 2 until a real preview is rendered and passed via
  `--render-dir`.
- **Content overflows at the last readable ladder step** → error gap
  `text_overflow` with a split/trim/notes repair suggestion; with
  `--on-overflow gap-page` the page shows a visible GAP PAGE notice and the
  original text is preserved verbatim in the speaker notes.
- **Missing image** → error gap `missing_image`; the body shows
  `[figure missing] <path>`; no figure is fabricated.
- **Missing theme font** → warning gap `font_missing` with an installed
  fallback suggestion; the template's font declaration is preserved.
- **Slide count ≠ fixed constraint** → error gap `constraint_violation`; the
  tool does not drop or merge slides to hit the count.

The author's own local synthetic smoke tests used invented data and are
reported in `SUBMISSION.md`; they are not formal case results and are not
shipped in this package.

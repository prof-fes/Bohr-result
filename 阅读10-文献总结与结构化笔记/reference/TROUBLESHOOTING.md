# Troubleshooting

## First: what does the machine have?

```bash
python3 scripts/notes_builder.py probe
```

It reports the Python version, whether Pillow is importable (the section map),
whether PyMuPDF/poppler exist (rasterising), and whether tesseract exists (OCR).
Nothing else is needed; the reader is standard library only.

## The run says `partial`

`result.status_reasons` is a list and always says why. The usual entries:

| Reason | Meaning | What to do |
|-|-|-|
| `N page(s) had no text layer` | scanned pages | install an OCR engine, or accept that those pages are not in the notes (they are listed in `uncertainty`) |
| `verification: …` | anchors did not all resolve | see "an anchor failed" below |
| `N declared field(s) have no machine or model value` | the case asked for something the paper does not answer | write it in the model layer, or leave the gap |
| `N written claim(s) could not be anchored` | the model wrote prose with no evidence | add `quotes`, or drop the claim |
| `the section skeleton is page-based` | no headings and no cue lines were found | the note is honest but weak; check `parsed.md` for whether the text is there at all |

## The sections are wrong

1. Look at `alignment.dropped_headings` in `result.json` — each entry has the
   block, the page, the text and the reason it was not used. If a real heading is
   in there, the reason tells you which test rejected it.
2. Look at `alignment.mode`: `heading` (normal), `pseudo` (cue lines were
   promoted), `page` (page groups), `none`.
3. Look at `parsed.md`: if a heading is missing from the parse entirely, the
   reading engine missed it, not the section builder.
4. `partition.unassigned` above ~2% means text fell outside the structure.

A dropped heading can be re-admitted without editing the tool: `alignment.
dropped_headings` is a list of block ids, and the section builder only rejects on
those tests — a shorter path is to fix the PDF text (see "the text is mangled").

## The text is mangled

| Symptom | Cause | Fix |
|-|-|-|
| one block per line | paragraph assembly failed (check `typography.body_size` vs `pages[].stats.body_size`) | report it; the second-pass tolerance in `pdfkit/layout/__init__.py` is the knob |
| `Englishto-German` | a hyphen was treated as a line break | fixed in `pdfkit/layout/ordering.py:block_text` |
| `speciﬁc` | typeset ligature | fixed in `pdfkit/layout/formulas.py:normalise_symbols` |
| `??` instead of symbols | a font with no `/ToUnicode`; the unmapped codes are counted in `quality.unmapped_glyph_codes` | install nothing; the note reports the count rather than guessing |
| columns interleaved | gutter narrower than the detector's threshold | `quality.block_coverage` and the page preview show it |

## An anchor failed

```bash
python3 scripts/notes_builder.py verify --notes output/notes.json --pdf paper.pdf --out output
```

* `relocated` — the quote is at another page/block. `run --fix-relocated` (or
  `verify` then editing) rewrites the pointer.
* `span_mismatch` — the sentence is in the block but not at the cited range. Not
  auto-fixed: the citation is imprecise, not wrong.
* `quote_mismatch` / `block_missing` — the note and the page have diverged. This
  is the case to read by hand; the report gives both the claim and the block.
* `number_issues` — a claim contains a number that is not in its evidence. Either
  the number was paraphrased (fix: copy it) or the evidence is the wrong sentence.

## The model layer did not take effect

* `--agent` file must be a JSON object with the keys in `SKILL.md §4`.
* Section keys may be `section_id` ("s3"), the title, or the numbered title; an
  unknown key is logged as `matched no section` and ignored.
* `quotes` accept a block id ("p2_b6"), an anchor id ("p2_b6#120"), or free text
  (matched against the section's evidence at 0.45 Jaccard).
* If nothing matched, the claim is kept as `provenance: "model-unanchored"` and
  listed in `unanchored_claims` — check that list first.

## The case file is unusual

`contract_fields` accepts `output_contract` as a list of names, a dict with
`fields`/`required`/`items`/`properties`/`keys`, a dict of `{name: description}`,
or a comma-separated string. Run `contract --input case.json` to see what was
understood. A field the skill has no value for is reported under
`output_contract.missing`, never silently dropped.

## It is slower than expected

| Paper | Typical time |
|-|-|
| 15 pages, two columns | 4-5 s (parse ~2 s, verify ~2 s, render ~1 s) |
| 16 pages, dense | 8-10 s |
| 60+ pages | 30-60 s; `verify` re-reads the file, so it is the dominant cost |

`--no-reparse` halves the time and loses the independence of the verification
(it is then checking the in-memory parse against itself). `run.log` has the
per-stage numbers.

## A second document appeared in the inputs

`run` keeps the first document as primary and parses the rest into
`notes_<name>.json`. Its own output files are excluded from input discovery, so
pointing `--input` at a directory that also holds a previous run does not feed
the run back into itself.

## Nothing was found at all

`status: "failed"`, `status_reasons: ["no input document could be read"]`,
`gaps[0].kind: "input"`. `result.json` is still written. Check that `case.json`
names a file that exists, or pass `--pdf` explicitly.

## Re-running after an edit

The note pack is a file; `compile` re-renders from it, `verify` re-checks it.
Neither needs the original run. That is the point of `notes.json` being a
standalone artefact:

```bash
python3 scripts/notes_builder.py compile --notes output/notes.json \
    --pdf paper.pdf --agent more_notes.json --out output
```

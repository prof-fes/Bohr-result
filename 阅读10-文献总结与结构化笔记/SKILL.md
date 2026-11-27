---
name: paper-section-notes
description: Turn a research paper into section-aligned, evidence-anchored structured notes — a paper card with unified fields, one note block per section in the paper's own order, retrievable knowledge points, and a source anchor on every claim that can be re-checked against the PDF. Use when a task asks to read/summarise a paper, produce chapter summaries or reading notes, build a paper card for comparing papers, extract concepts/definitions/datasets/metrics, or answer questions about a paper with page-level citations (文献总结、结构化笔记、论文卡片、章节摘要、知识点提取、证据回链、论文精读).
---

# paper-section-notes

Every line this skill emits has a way back to the page it came from. The note is
not a summary you have to trust; it is a set of claims, each carrying a
`[p3·p3_b7]` anchor — page 3, block `p3_b7` — that `verify` re-checks against the
PDF afterwards. A wrong pointer is reported as a wrong pointer.

The work is split in two on purpose:

| Layer | Who | What it produces | How it is checked |
|-|-|-|-|
| **Machine** | `notes_builder.py` | section skeleton from the paper's own headings, evidence candidates per slot, paper card, knowledge points, gaps | re-parsed and verified, mechanically |
| **Reader** | the model | the prose: what each section *does*, the card values, definitions | every claim is anchored; unanchored claims are listed, not hidden |

The machine layer alone already produces a complete, honest deliverable (marked
`provenance: extractive`). The model layer upgrades it from quoted sentences to
written notes. If the run is cut short, the deliverable is still valid — it just
says what it is.

---

## 1. When to use it

Use it when the input is **a paper (PDF, or docx/pptx/markdown) and the output is
a reading artefact**:

| Task | This skill gives you |
|-|-|
| "Read this paper and give me structured notes" | `notes.md` + `notes.json`, one block per section, in the paper's order |
| "Summarise each chapter" | `sections[].notes.{purpose,method,result,conclusion}` with evidence |
| "What is the research question / data / method / findings / limitations" | `paper_card.fields.*`, each `supported` / `weak` / `not_reported` |
| "Compare these papers" | `compare --cards a.json b.json` → one table, same fields, same order |
| "Extract key concepts, datasets, metrics, symbols" | `knowledge_points.json` with definitions, aliases and anchors |
| "Answer with page citations" | `search --query` returns hits with `{page, block_id, bbox, quote}` |
| "Prove the notes match the paper" | `verify` → anchor precision, partition check, number check |

**Do not** use it for: images with no document wrapper, web pages (fetch the text
first and write it to `.md`), or as a general OCR pipeline — it reads documents.

## 2. Quick start

```bash
SKILL=/skills/weekly-skill          # where the evaluator installs it
PDF=/input/paper.pdf
OUT=/app/output

# 0. what does this machine have? (python, Pillow, OCR engine, rasteriser)
python3 "$SKILL/scripts/notes_builder.py" probe

# 1. which fields does this case ask for?
python3 "$SKILL/scripts/notes_builder.py" contract --input /input/case.json

# 2. produce the deliverable in one command
python3 "$SKILL/scripts/notes_builder.py" run --input /input/case.json --out "$OUT"

# 3. (optional, better) fold the model's written layer in and re-verify
python3 "$SKILL/scripts/notes_builder.py" run --input /input/case.json \
    --out "$OUT" --agent /app/work/agent_notes.json --fix-relocated

# 4. does it still work? (builds a fixture paper, checks 38 invariants)
python3 "$SKILL/scripts/notes_builder.py" selftest --out /app/work/selftest
```

Nothing needs installing: the reader is pure Python (3.8+, standard library only).
Pillow is used for the one optional figure; OCR is used only if the host has an
engine, and its absence is reported rather than assumed.

Exit codes: `0` ok · `3` partial (see `status_reasons`) · `2` nothing readable ·
`4` verification failed (`--strict`) · `1` bug (traceback in `run.log`).

## 3. What comes out

All under `--out` (default `./output`; the harness expects `/app/output`):

| File | Contents |
|-|-|
| `result.json` | **the contract**: `case_id`, `status`, `output_contract.satisfied/missing`, `paper_card`, `sections`, `knowledge_points`, `gaps`, `quality`, `verification`, `uncertainty`, `change_log` |
| `notes.md` | the reading artefact: overview, card, section-by-section notes, knowledge points, gaps, verification record |
| `notes.json` | the same content, machine-readable, one object per section |
| `paper_card.json` / `paper_card.md` | the comparable fields, plus `compare_row` |
| `knowledge_points.json` | concepts, abbreviations, datasets, metrics, variables, methods |
| `evidence.jsonl` | one anchor per line (`jq`-able): `{page, block_id, bbox, span, quote, slot, section_id}` |
| `index.json` | inverted index behind `search` |
| `worksheet.md` | what the model reads before writing (§4) |
| `verification.json` | every anchor, checked, with repairs and failures |
| `notes_map.png` | page-span map of the sections (needs Pillow) |
| `parsed.md`, `structure.json` | the reading engine's own output, for audit |
| `run.log` | timestamped decisions: sections kept and dropped, why |

`result.json` always carries `case_id` and every field the case declared. A field
is filled only when a value exists; anything else goes to
`output_contract.missing` **and** to `gaps[]` with where a human should look.
Nothing is invented to make a field look answered.

## 4. Writing the model layer

Read `worksheet.md` (it is short and ordered), then write **one** JSON file. Then
re-run with `--agent`. The merge anchors whatever it can and reports whatever it
cannot.

```json
{
  "case_id": "…",
  "overview": "One paragraph: what problem, what they did, what they found. <=120 words.",
  "sections": {
    "s3": {
      "purpose":  {"text": "Why this section exists, in your words.", "quotes": ["p2_b6"]},
      "method":   {"text": "…", "quotes": ["p2_b7", "p3_b2"]},
      "result":   {"text": "…", "quotes": ["p5_b11"]},
      "conclusion": {"text": "…", "quotes": ["p5_b12"]}
    },
    "s4": {"purpose": "A plain string also works, but gives the verifier nothing to check."}
  },
  "paper_card": {
    "research_question": {"text": "…", "quotes": ["p1_b4"]},
    "data":     {"text": "…", "quotes": ["p4_b7"]},
    "method":   {"text": "…", "quotes": ["p2_b9"]},
    "findings": [{"text": "… (keep the numbers exactly as printed)", "quotes": ["p6_b13"]}],
    "limitations": [{"text": "…", "quotes": ["p8_b4"]}],
    "conditions":  [{"text": "…", "quotes": ["p4_b10"]}]
  },
  "knowledge_points": [
    {"term": "masked language model", "type": "concept",
     "definition": "…", "aliases": ["MLM"], "quotes": ["p3_b5"]}
  ],
  "gaps": [{"field": "paper_card.reproducibility", "reason": "no artifact statement found",
            "where_to_look": "footnote on p1"}],
  "uncertainties": ["Table 2's last column is cut off in the PDF"]
}
```

Rules that matter more than the format:

1. **Quote identifiers, not page numbers.** `"quotes": ["p2_b6"]` is checked
   exactly; `"p2"` is not. Ids come from `worksheet.md`.
2. **Do not retype numbers.** Copy them. The verifier checks that every number in
   a claim appears in the cited evidence and reports the ones that do not.
3. **Say `not_reported` rather than guessing.** A gap with a reason scores better
   than a plausible sentence the paper never contains.
4. **One claim, one sentence.** A 60-word paragraph with three citations hides
   which citation supports which part.
5. **Keep the paper's words for technical conditions** ("3 epochs, learning rate
   5e-5"): a paraphrase that loses a condition loses the thing the note is for.

If a claim has no `quotes` and no close match in the section's evidence, it is
kept with `provenance: "model-unanchored"`, listed in `unanchored_claims`, and
`status` drops to `partial`. That is the honest outcome, and it is visible.

### Budget plan for a 64-request / 900 s harness run

| Step | Cost | Why |
|-|-|-|
| `probe` + `contract` | 2 requests | learn the machine and the required fields |
| `seed` | 1 | writes `worksheet.md`, no reading of prose needed yet |
| read worksheet | 1 | 30-60 KB; the only long read |
| write `agent_notes.json` | 2-4 | split by paper size: abstract+intro, method, results+conclusion, card |
| `run --agent` | 1 | merges, verifies, renders |
| fix from `verify` output | 0-2 | only if anchors failed to resolve |

A 15-page paper typically lands in 6-9 requests, leaving room for the second and
third case. Run `run` **without** `--agent` first if the budget is at risk: that
writes a complete deliverable immediately (the contract asks for a partial
deliverable early and improvement afterwards).

## 5. How sections are derived

The skeleton is the paper's, not a template's:

1. Every heading the reader found becomes a section; a section runs from its own
   heading to the next heading of the same or shallower level.
2. Every non-heading block belongs to exactly one section (the nearest heading
   above it). Parents keep their own prose; subsections own theirs.
3. Headings that are really table rows, figure axis labels, rotated text, author
   lines, `as of the date of writing.` and so on are dropped and listed in
   `alignment.dropped_headings` with the reason. A note that starts at
   "3 BERT" is worth more than one that starts at "24.6 39.92".
4. Each section gets a **role** (`abstract`, `introduction`, `related_work`,
   `method`, `experiments`, `results`, `discussion`, `limitations`,
   `conclusion`, `appendix`, `back_matter`) from its heading text, its body, or
   its parent — and `role_source` records which.
5. Continuation is explicit: `continues_from` / `continues_to` keep the order of
   the argument, so a reader can see that §4 answers §1.
6. Tables, figures and formulas are attached to the section whose text physically
   precedes them, so "the table behind this claim" is in the same object.

When no headings survive, sections are rebuilt from cue lines; when even that
fails, pages become sections and the note says `alignment.mode = "page"` and
adds an uncertainty line. It never pretends to a structure it did not find.

## 6. Anchors and what `verify` proves

An anchor is `{page, block_id, bbox, span:[start,end], quote}`. `verify` re-reads
the PDF from disk (a second, independent parse) and asks, for every anchor:

| Check | Fails when |
|-|-|
| block exists / page matches | the id is not in a fresh parse, or lives on another page |
| quote is in the block | the sentence is not a substring after normalisation |
| span holds the quote | a sentence anchor points at the wrong character range |
| bbox inside the page | the box falls outside the media box |
| section heading matches its block | the title was rewritten or the block moved |
| partition is clean | a block belongs to two sections, or to none |
| heading reconcile | a second parse produces different section boundaries |
| numbers supported | a claim's number does not appear in its evidence |

A quote that exists elsewhere is **relocated** and, with `--fix-relocated`,
rewritten, then re-verified — a wrong pointer is repaired rather than deleted.
`verification.status` is `pass` / `warn` / `fail`, and each of the counts above is
in `result.json` and `verification.json`.

This is not a promise that the notes are right; it is a promise that they are
checkable. The negative control is in the self-test: a note with a deliberately
broken block id and a note with an invented number are both caught (`selftest`,
invariants 30-31).

## 7. Failure modes

| Situation | Detection | What the skill does |
|-|-|-|
| Scanned PDF, no text layer | page has zero glyphs | OCR escalation if an engine exists; otherwise `uncertainty` names the missing binaries and `status=partial` |
| Encrypted PDF | `/Encrypt` present | empty user password is tried; a real password → pages unreadable, reported, never half-decoded |
| Two-column / gutter | ink profile per page | column-major reading order; a full-width figure interrupts correctly |
| No headings at all | heading list empty | cue-line sections, then page groups; `alignment.mode` says which |
| Headings misdetected | text tests, table boxes | dropped and counted in `alignment.dropped_headings` |
| Missing figures/formulas | object lists empty | the section still gets prose; the note does not claim a figure it cannot see |
| Very long paper | per-section sentence cap, 20 s per-page budget | sections still produced; the cap is logged |
| Non-Chinese / non-English paper | bilingual cues (EN + 中文) | roles from headings regardless of language; labels stay bilingual |
| docx / pptx / xlsx | extension dispatch | native readers; no page geometry, and the note says so |
| Nothing readable | no input discovered | `status=failed`, explicit reason, `result.json` still written with the gap |
| A second paper in the inputs | extra documents | parsed into `notes_<name>.json`; the first stays primary |

## 8. Self-check and command reference

```bash
S=/skills/weekly-skill/scripts/notes_builder.py
python3 $S probe                                   # capabilities
python3 $S contract --input /input/case.json       # declared fields
python3 $S run --input /input/case.json --out /app/output
python3 $S seed  --input /input/case.json --out /app/work/seed   # skeleton only
python3 $S compile --notes notes.json --pdf paper.pdf --agent a.json --out out
python3 $S verify --notes out/notes.json --pdf paper.pdf --out out
python3 $S search --notes out/notes.json --query "masked language model"
python3 $S compare --cards out1/paper_card.json out2/paper_card.json --out cards.md
python3 $S selftest --out /app/work/selftest
```

`verify --notes … --pdf …` is the audit trail: it needs only the notes and the
original PDF, so a reviewer can re-run it on a submitted result without the rest
of the pipeline.

## 9. Limits

Stated plainly, because a reader needs to know where to look harder:

* **Extraction is cue-based.** A slot is filled because a sentence carries the
  words that make that move in a paper. Unusual phrasing produces a gap, not a
  guess. `role-default` picks are positional and labelled as such.
* **The seed does not paraphrase.** Its slot text is the paper's own sentence,
  quoted. Only the model layer writes prose, and only anchored prose counts as
  `provenance: "model"`.
* **Reading order for a damaged PDF can still be wrong** on a page whose columns
  are separated by less than the gutter threshold; `quality.block_coverage` and
  the section map are where that shows up.
* **No LaTeX reconstruction.** Formulas keep symbols and sub/superscripts; a
  fraction comes out linear.
* **Figures are boxes with captions.** What a figure depicts requires a rendered
  preview; the note never describes a figure it has not seen.
* **`compare` compares fields, not quality.** It puts cards side by side; judging
  which paper is better is a reader's job.
* **No network access at runtime**, ever.

## 10. Files

```
SKILL.md                      this file
scripts/notes_builder.py      CLI: run / seed / compile / verify / search / compare / probe / contract / selftest
scripts/notes/model.py        normalisation, sentences, numbers, roles, cues (bilingual)
scripts/notes/sections.py     heading tree -> sections, roles, partition, continuation
scripts/notes/extract.py      sentences -> evidence candidates per slot
scripts/notes/fields.py       paper card + knowledge points + gaps
scripts/notes/anchors.py      anchor round-trip verification, repairs, partition check
scripts/notes/emit.py         notes.md/json, card, evidence, index, result.json
scripts/selftest_notes.py     fixture paper + 38 invariants
scripts/parse_documents.py    the reading engine's CLI (vendored, see below)
scripts/pdfkit/               the reading engine: xref, fonts, content, layout, tables, formulas
reference/OUTPUT_SCHEMA.md    field-by-field contract for result.json
reference/FIELD_DICTIONARY.md every card field and knowledge-point type, with examples
reference/ANCHORS.md          anchor format, normalisation, what each check means
reference/DESIGN.md           why these algorithms, and the alternatives they beat
reference/TROUBLESHOOTING.md  what to do when a case misbehaves
examples/minimal/             one invocation, start to finish, with a worked output
```

`scripts/pdfkit/` and `scripts/parse_documents.py` are the reading engine from
`paper-structure-parser` 1.0.0, vendored unchanged except for three fixes found by
running it on real papers in this task (a paragraph-splitting bug when a page's
body size differed from the document estimate, a hyphenation join that broke
compounds, and typeset ligatures). Provenance and the exact diffs are in
`reference/DESIGN.md §7`.

Version 1.0.0. Python 3.8+. Standard library only.

# Troubleshooting

Every entry here is a failure that actually happened while building or running
this skill, with the exact repair. Start with the command that shows the state:

```bash
python3 scripts/paperpolish.py probe          # engines + rule pack status
python3 scripts/paperpolish.py selftest       # 92 invariants, ~3 s
python3 scripts/audit_lexicon.py --strict     # every auto rule vs the guard
python3 scripts/paperpolish.py verify --result /app/output/result.json --input /input/case.json
```

---

## A. Nothing comes out

### `status: failed`, `gaps: [{"kind": "no_text"}]`

The material was found but produced no prose. In order:

1. `input.materials[].warnings` -- a scanned PDF says
   `no text layer found (scanned pages need OCR)`.
2. `input.notes` -- `declared input not found: X` means the path in `case.json`
   did not resolve. Check separators (`\` vs `/`) and `..` depth; the loader tries
   the case directory, its parent, `/input`, the working directory and `/app/work`,
   then falls back to a basename search four levels deep.
3. An empty `<input.md>` or a file of only whitespace.

Repair: give the skill a text-layer source. This skill does not OCR and will not
invent a manuscript.

### `status: failed` but the file clearly has text

`input.document.chars` will be small. Most often the file is a `.docx` whose text
lives in footnotes/text boxes, or a JSON whose prose sits under keys the flattener
did not judge as prose (`_looks_like_prose` needs 40+ characters and either 5+
spaces or 20+ CJK characters). Check `input.materials`; if the material is a
short caption or a table, the skill is the wrong tool.

## B. The output is empty of useful edits

### `changes_applied: 0`, `proposals: N`

Correct behaviour, and the most common outcome on a well-written manuscript. The
rule layer only applies strict equivalences; a clean paper has none of them. Read
`proposals.json` and `findings[]` -- that is where the value is on a clean text.

### `changes_applied` small, `blocked` large

The guard is refusing most edits. Read `blocked.json`: each entry names the
violated dimension.

| `blocked_by` | Diagnosis | Repair |
|-|-|-|
| `hedge_strength_changed` | a rule or draft changed a hedge grade | if the edit is a synonym swap between hedges, it belongs in `auto: false` |
| `content_lost` | the edit deleted a clause | the rule is too greedy; narrow the pattern |
| `content_added` | words appeared that are not in the document | a draft invented content, or an abbreviation expansion introduced new terms -- check `known_vocabulary` |
| `length_jump` | the "edit" is a rewrite | shorten the replacement, or the rule is mistyped |
| `protected_number` / `protected_citation` | the replacement text contains digits | almost always a replacement string that swallowed a group |
| `sentence_split` | a period appeared mid-sentence | add the abbreviation to `_ABBREVIATIONS` in `textutil.py` |

Run `audit_lexicon.py --strict` first: it finds the rules that can never apply, on
their own examples, without a real document.

## C. Wrong edits were applied

### A named thing was lowercased or a title sentence-cased

The terminology sweep is case-normalising a term it should not. Fix by declaring
the term in the case glossary (`case_autofix_allowed` then follows the author), or
lower the dominance threshold problem by adding the canonical form to
`glossary.csv`. A multi-word phrase should never be case-normalised
automatically -- if one was, the `case_map` classification is being bypassed;
see `DESIGN.md` §6.

### Chinese text gained spaces where it should not

Only CJK↔Latin **letters** are spaced. `12小时`, `第3章`, `50%` are excluded by
design. If a space appeared next to a digit, the pattern in
`rules.width_edits` was widened.

### `finetuning` was not unified to `fine-tuning`

The term never made it into the table. `analyze --out DIR` prints the table;
check `glossary.csv` for the row. If the term occurs fewer than three times it is
not mined -- supply it in the case glossary.

## D. Verification fails

### `change_offsets: C0042 span cuts 'X', log claims 'Y'`

The change log drifted from the manuscript. This should be impossible within one
run; it means the result was edited by hand after `run`, or a `--draft` changed
the sentence length while the offsets were recorded elsewhere. Re-run `run`; do
not hand-edit `result.json`.

### `output_contract_fields: missing: uncertainty`

A requested field has no route. `report._route_field` matches on name fragments;
an unusual name (say `revision_notes_v2`) will not match. Repair: extend
`FIELD_ROUTES` in `report.py`, or rename the field in `case.json`. A `null` is
deliberate -- the alternative is fabricating content for a name the run does not
understand.

### `invariants_rechecked: B07-S01 hedge_strength_changed`

`run` accepted a sentence that `verify` now rejects. The two use the same guard,
so this means the guard changed between the two runs (a rule pack or lexicon edit).
Re-run `run` after touching the guard.

## E. Environment

### `pdf_unparsed` or garbled PDF text

The bundled extractor reads classic and xref-stream PDFs with FlateDecode. It
warns when a font has no `ToUnicode` map (`fonts_without_tounicode`), which is
right for Latin text and wrong for embedded CJK subsets. Install `poppler-utils`
(`pdftotext`) or `mupdf-tools` (`mutool`) and the skill will use them instead --
`probe` shows which are visible.

### `UnicodeEncodeError` on Windows

The CLI reconfigures stdout to UTF-8; a bare `print()` outside the CLI does not.
Set `PYTHONIOENCODING=utf-8`, or use `sys.stdout.reconfigure`.

### `extended lexicon not found; running core rules only`

`probe` will say so. The skill still works: 92 core rules, the whole guard, the
whole term engine. The extended pack is an extension, never a dependency. If a
custom `--lexicon` path is wrong, the same message appears and the run continues.

### `extended lexicon unreadable (...); core rules only`

The JSON failed to parse. `python3 -c "import json;json.load(open('...'))"` will
show the position. A partially written file is the usual cause.

## F. Coverage gaps that are not bugs

| Symptom | Why | What to do |
|-|-|-|
| `bilingual.status: not_produced` | the source has only one language | supply the counterpart, or run with `--draft`; this skill does not translate |
| `abbr_never_defined` for a standard acronym | the venue treats it as known | ignore, or add it to the case glossary |
| `glossary_term_absent` | a provided term does not occur | confirm the term is still needed, or that it is not paraphrased |
| `terminology_drift` reported but not fixed | normalising across sections changes how the paper names its objects | decide, then declare the form in the case glossary |
| No edits inside tables, code or equations | `parse_blocks` marks them non-editable | correct: a table cell is data, not prose |
| A long sentence was not split | splitting needs `--allow-split`, and the split point needs an author | split by hand, or supply a draft |

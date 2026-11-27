# Output reference

Everything `run` writes under `--out`, field by field. The normative shape is
`result.json`; every other file is either a projection of it or the deliverable
itself.

---

## 1. `result.json`

### Top level

| Field | Type | Meaning |
|-|-|-|
| `case_id` | string | taken from `case.json` (`case_id`/`caseId`/`id`), else the directory name |
| `status` | `ok` \| `partial` \| `failed` | `partial` means a real result with identified limits; `failed` means nothing readable was found |
| `status_reasons` | list[str] | why the status is not plain `ok` |
| `skill` | object | `{name, version}` |
| `generated_at` | ISO-8601 UTC | |
| `task` | object | `genre` (with `evidence`, `alternatives`, `assumed`), `audience`, `style_hint`, `instructions_excerpt`, `mode`, `sections_in_scope` |
| `input` | object | `case_id`, `case_file`, `case_dir`, `language`, `language_detail`, `genre`, `document{path,format,chars,blocks,sentences,words}`, `materials[]`, `contract_fields`, `glossary_entries`, `glossary_problems`, `style_hint`, `audience_hint`, `notes` |
| `deliverable` | object | `polished_text`, `original_text`, `format`, `structure_preserved`, `blocks_changed[]`, `document_sha256`, `file` |
| `polished_text` | string | the full manuscript after guarded edits |
| `original_text` | string | the source, exactly as read |
| `changes` | list | one record per **applied** edit, see §2 |
| `change_summary` | object | `total_applied`, `sentences_changed`, `sentences_total`, `by_type`, `by_rule`, `by_risk`, `by_section`, `blocked`, `proposed_not_applied` |
| `sentences` | list | every sentence with `before`, `after`, `changed`, `guard`, `edits` -- see §3 |
| `glossary` | list | term table, see `GLOSSARY_FORMAT.md` |
| `bilingual` | object | `requested`, `status`, `pairs[]`, `reason`, `caveat` |
| `invariants` | object | see §4 |
| `findings` | list | `{kind, sentence_id, detail, severity, suggestion\|action}` |
| `proposals` | list | suggestions not applied, same shape as a change plus `applied: false` |
| `blocked` | list | edits the guard refused, plus `blocked_by[]` |
| `uncertainty` | list | `{kind, detail, action}` -- everything needing a human |
| `gaps` | list | `{kind, detail, action}` -- missing material or capability |
| `sources` | list | every material file with `path`, `format`, `encoding`, `chars`, `warnings` |
| `title`, `abstract`, `keywords`, `citations`, `sections` | | best-effort extraction from the source, marked as such |
| `rules` | object | rule-pack status: `rules`, `by_category`, `core`, `extended`, `extended_file`, `extended_error`, `skipped_entries` |
| `notes` | list[str] | every guess the loader made (`material inferred from directory`, `declared input not found: X`, ...) |
| `output_contract` | object | `fields`, `satisfied`, `missing`, `empty`, `values` (name → summarised type), `note` |
| `artifacts` | list | every file written: `path`, `bytes`, `sha256` |

### Contract fields are also top-level keys

If the case declares `output_contract.fields`, each requested name is written as a
**top-level key** of `result.json` as well. Routing is by name:

| Route target | Names that map to it |
|-|-|
| polished text | any name containing `polished`, `revised`, `final`, `rewritten`, `output_text`, `result_text`, `corrected`, `edited`, `new_text` |
| original text | `original`, `source_text`, `before`, `input_text`, `draft_text` |
| changes | `change`, `edit`, `revision`, `modification`, `sentence_edit`, `diff` |
| glossary | `glossar`, `terminolog`, `term_table`, `termbase`, `term_list`, `lexicon` |
| bilingual | `bilingual`, `pair`, `parallel`, `alignment`, `translation` |
| invariants | `invariant`, `preserv`, `consisten` |
| uncertainty | `uncertain`, `flag`, `issue`, `manual`, `needs_review`, `risk` |
| report | `report`, `memo`, `review`, `note` |
| others | `status`, `case_id`, `citations`/`reference`, `abstract`, `title`, `keywords`, `section`, `metric`/`score` |

A name with no route is written as `null` and listed in
`output_contract.missing`. It is never filled with plausible prose. An empty list
or string is **present** and listed in `output_contract.empty`: an empty
`uncertainty` is a real, correct answer.

`metrics`/`score` route to an empty list on purpose: this skill does not produce
scores, and inventing one would be the exact failure it is built to prevent.

## 2. `changes[]`

```json
{
  "change_id": "C0004",
  "sentence_id": "B05-S02",
  "block_id": "B05",
  "section_id": "S02",
  "section": "Methods",
  "change_type": "mechanics",
  "category": "mechanics",
  "rule_id": "core.016.mechanics",
  "before": "Fig",
  "after": "Fig.",
  "reason": "图/表/式引用缩写加点。",
  "risk": "low",
  "origin": "core",
  "applied": true,
  "char_start": 1841,
  "char_end": 1844,
  "term_id": null,
  "language": "en",
  "invariants_ok": true
}
```

`change_type` is one of `mechanics`, `spelling`, `grammar`, `style`, `register`,
`terminology`, `model_draft`. `origin` is `core`, `extended`, `terminology` or
`draft`. `char_start`/`char_end` are offsets into **`original_text`**, so
`original_text[char_start:char_end] == before` must hold; `verify` asserts exactly
that.

A zero-width insertion (the CJK↔Latin space) has `char_start == char_end` and
`before == ""`, which keeps the same identity true.

## 3. `sentences[]`

```json
{
  "sentence_id": "B05-S02",
  "section": "Methods",
  "before": "...",
  "after": "...",
  "changed": true,
  "edits": [3, 4],
  "guard": {"ok": true, "violations": [], "hedge_before": "moderate", "hedge_after": "moderate"}
}
```

`edits` indexes into `changes[]`. `guard.violations` keeps any **soft** finding
that survived -- a hard one would have reverted the edit, so an accepted sentence
never carries a hard violation.

## 4. `invariants`

```json
{
  "sentences_total": 214,
  "sentences_changed": 37,
  "sentences_unchanged": 177,
  "edits_applied": 44,
  "edits_proposed_not_applied": 12,
  "edits_blocked_by_guard": 2,
  "residual_soft_violations": 5,
  "dimensions": ["...13 lines..."],
  "residual_violations": []
}
```

`dimensions` is a plain-language list of what was compared. It is part of the
answer, not decoration: a reviewer should be able to see what this run did **not**
claim to protect.

## 5. Other files

| File | Shape |
|-|-|
| `polished.md` / `.txt` / `.tex` | the deliverable, same headings and block order as the source |
| `changes.jsonl` | one `changes[]` record per line |
| `changes.csv` | the same, sans nested fields, for spreadsheets |
| `glossary.csv` | see `GLOSSARY_FORMAT.md` §2 |
| `glossary.json` | `{entries[], findings[], abbreviations{definitions[],registry{},findings[]}, provided_entries, extracted_entries}` |
| `proposals.json` | `proposals[]` with `applied: false` |
| `blocked.json` | `blocked[]`, each with `blocked_by[]` naming the violated dimension |
| `uncertainty.json` | `{uncertainty[], gaps[], findings[], glossary_findings[]}` |
| `invariants.json` | the object in §4 |
| `bilingual.json` | `{requested, status, pairs[], reason, caveat}` |
| `diff.patch` | unified diff, paragraph level |
| `report.md` | the review memo: summary · term table · per-sentence edits · suggestions · blocked edits · invariance summary · open questions · structure findings · bilingual status · reproduction commands |
| `verification.json` | written by `verify`: `{ok, errors, warnings, checks[], case_id, result}` |

## 6. Exit codes and what to do

| Code | Meaning | Next step |
|-|-|-|
| 0 | ok, or `partial` with reasons | read `status_reasons`, then `report.md` |
| 2 | nothing readable | `input.notes` says what was tried; supply text or a text-layer PDF |
| 3 | partial | `gaps[]` and `uncertainty[]` say what is missing |
| 4 | verification failed | `verification.json` names the failing check; do not ship the output |
| 5 | bad usage | `--help` |
| 1 | internal error | a traceback; report it with the input that triggered it |

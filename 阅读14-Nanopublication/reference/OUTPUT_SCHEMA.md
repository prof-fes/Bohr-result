# Output schema: `result.json` and the run artifacts

`python3 scripts/nanopub.py run --input case.json --out DIR` writes into `DIR`, UTF-8 without BOM.
Spans are half-open `[start, end)`; `evidence[].span` indexes the block, `global_span` the canonical
text. `?` after a type means possibly `null`.

## 1. Artifacts

| file | written by | content |
|-|-|-|
| `result.json` | `emit.build_result`, last | the contract object, §2 |
| `claims.jsonl` | `emit.claim_rows` | one brief per line (`emit._claim_brief`): roles flattened to strings, qualifier values, `page`/`block_id`/`section`, `quote`, `evidence_grade`, `evidence_count`, `minimal`, `window_chars`, `confidence`, `status`, `atomicity`, `issues`, `source` |
| `evidence.jsonl` | `emit.evidence_rows` | one row per span, deduped on `(block_id, span, quote[:80])`: `claim_id, claim_status, evidence_role, page, block_id, section, span, global_span, bbox, quote, covers, grade` |
| `claims.csv` | `emit.export_all` | `claim_id, page, section, subject, relation, object, object_value, object_unit, evidence_grade, confidence, status, scope, block_id, quote` (quote <=500) |
| `nanopubs.json` | `emit.export_all` | §6 |
| `nanopubs.trig` | `rdf.write_trig` | `@prefix` block, then four graphs per claim |
| `verification.json`, `source.json` | `emit.export_all` | `result.verification`, `result.source` verbatim |
| `report.md` | `emit.render_report` | sections 1-10, some conditional |
| `claims_map.png` | `emit.draw_claim_map` | 980x380 RGB, claims per page by grade; skipped without Pillow or claims |

`artifacts[]` = `{name, bytes, format}`; `result.json` and `run.log` are excluded.

## 2. `result.json` top level

| field | type | meaning |
|-|-|-|
| `case_id` | str? | `case.json`'s `case_id` |
| `status`, `status_reasons` | str, [str] | `ok` / `partial` / `failed`, §8; `[]` when `ok` |
| `skill`, `generated_at` | obj, str | `{name, version, schema_version, vocab_version}`; ISO-8601, also the RDF timestamp |
| `task` | obj | `{excerpt (<=4000), questions: [{question_id, question, source}]}` |
| `inputs`, `source` | [obj], obj | the source object (§7); `inputs` is a one-element list |
| `output_contract` | obj | `{declared, raw, satisfied, missing, note}`, §8 |
| `claims`, `nanopublications` | [obj] | §3; one nanopublication per accepted claim, §6 |
| `answers` | [obj] | §5 |
| `evidence`, `evidence_count` | [obj], int | the `evidence.jsonl` rows; unique spans, not per claim |
| `quality`, `verification` | obj | §6 |
| `conflicts`, `rejected` | [obj] | `{subject, relation, context, claim_ids, values, objects}`; `{claim_id, text, grade, status, fatal_issues, reason}` |
| `document` | obj | `{stats, quality, alignment_gaps, dropped_headings, sections_named}`, §7 |
| `gaps`, `uncertainty` | [obj], [str] | `{field, reason, where_to_look}` for unresolved fields, incl. unanswered questions; free-text caveats |
| `change_log`, `artifacts` | [obj] | `{at, what, detail}`; `{name, bytes, format}`, §1 |
| `runtime`, `keys` | obj | `{seconds, python_stdlib_only}`; `{relation_vocabulary, vocab_version, claim_id_scheme, text_revision}` |

## 3. Claim object

From `evidence.bind`; `enrich_claims` adds `atomicity`/`issues`, `merge_claims` adds
`also_stated_at`/`conflicts_with`.

| field | type | meaning | example |
|-|-|-|-|
| `claim_id` | str | `urn:nanopub:local:` + 40 hex of `sha256(paper\|key\|quals)` | `"urn:nanopub:local:4f9c1d..."` |
| `claim_key` | str | `subject\|relation\|polarity\|object`, normalised | `"wmt2014\|outperforms\|1\|previousbest"` |
| `text` | str | quote when verbatim, else `render` | `"... 28.4 BLEU."` |
| `text_mode` | str | `verbatim` / `rendered` / `paraphrase` (FIELD_DICTIONARY §7) | `"verbatim"` |
| `render` | str | assembled subject + predicate + object | `"this work's model outperforms it"` |
| `language` | str | `en` / `zh` | `"en"` |
| `subject` | obj | role record, §4 | `{"label": "Transformer (big)"}` |
| `relation` | obj | `{id, iri, label, label_zh, kind, cue, surface, negated, polarity, mapped, weak, vocabulary}` | `{"id": "outperforms"}` |
| `object` | obj | role record + `value`, `unit`, `metric` | `{"label": "28.4 BLEU"}` |
| `qualifiers` | obj | `{kind: [{value, span, prep, name, in_evidence}]}` | `{"dataset": [{"value": "WMT 2014"}]}` |
| `scope` | str | `this_work` / `prior_work` / `common_knowledge` / `background` / `unclear` | `"this_work"` |
| `attributed_to` | str? | author or phrase behind a `prior_work` claim | `"Vaswani et al. (2017)"` |
| `hedge` | obj | `{level: asserted/low/medium/high, cues: [str]}` | `{"level": "asserted"}` |
| `polarity` | int | `1` or `-1` (negative cue or preceding negator) | `1` |
| `evidence` | [obj] | `[primary, antecedent?]`, §4 | `[{"role": "primary"}]` |
| `evidence_grade` | str | `A` / `B` / `C` / `D` (FIELD_DICTIONARY §8) | `"A"` |
| `minimality` | obj | `{window_chars, context_chars, sentences?, block_chars, window_fraction?, starts_at_mention, ends_at_mention, single_sentence, minimal, antecedent_required}` | `{"window_chars": 82}` |
| `numbers` | [obj] | `{raw, core, unit}`; commas stripped from `core` | `[{"raw": "28.4", "unit": "BLEU"}]` |
| `confidence` | float | 0.05-0.99: grade base 0.9/0.78/0.6/0.3 minus penalties | `0.86` |
| `confidence_basis` | [str] | penalties that fired, then the evidence class | `["evidence_grade=A"]` |
| `source` | obj | source object (§7) + `page`, `section_id`, `section`, `block_id`, `span` | `{"page": 7}` |
| `provenance` | str | `extractive-rule` / `model-anchored` / `model-unanchored` | `"extractive-rule"` |
| `status` | str | `bound` / `unbound` / `conflicted`, §8 | `"bound"` |
| `notes` | [str] | fixed diagnostics: passive flags, resolved demonstrative, missing role, bad number | `["passive_inverted"]` |
| `clause_span`, `sentence_span` | [int] | clause and sentence range in the block | `[214, 296]` |
| `also_stated_at` | [obj]? | folded duplicates `{page, block_id, span, quote, claim_id, grade}` | `[{"page": 9}]` |
| `conflicts_with` | [str]? | ids holding another value for the same subject+relation+dataset+metric | `["urn:nanopub:local:ab..."]` |
| `atomicity` | obj | `{tests, passed, total, score, atomic}` from `checks.atomicity` | `{"atomic": true}` |
| `issues` | [obj] | `{rule, severity, claim_id, message, fix_hint}`; `Q1`-`Q15`, no `Q13` | `[{"rule": "Q12_evidence_too_long"}]` |

## 4. Nested claim records

Role record (`evidence._role_record`): `label` (`""` when unresolved), `type` (`text` / `entity` /
`method` / `metric` / `dataset` / `quantity`), `mention {block_id: null, span: [int]?}` (the block
lives on `source.block_id`), `resolution` (FIELD_DICTIONARY §3), `antecedent {label, span}` for
`elided` / `pronoun` / `relative` / `demonstrative`, `surface` (only when it differs from `label`),
and on the object `value`, `unit`, `metric`.

Evidence item (`evidence._evidence_item`): `role`, `type` (`direct`), `block_id`, `page`,
`section_id?`, `section_title?`, `bbox?`, `span`, `global_span`, `quote`, `covers`, `note`.

## 5. Answer object

Rule answers (`answers.answer_question`).

| field | type | null | meaning |
|-|-|-|-|
| `question_id`, `question` | str | n | id from `case.json`, else `q<n>` from `task.md`; the question as asked |
| `kind` | str | n | `value` / `comparison` / `reason` / `definition` / `data` / `limitation` / `method` / `yes_no` / `general` |
| `status` | str | n | `answered` (grade A/B), `partially_answered` (C/D), `not_reported` (`refused` never emitted) |
| `answer`, `answer_language` | str | n | value restatement plus quote and locator, `""` when `not_reported`; `en` / `zh` |
| `claims` | [str] | n | claim ids used, best first, at most 2 |
| `evidence` | [obj] | y | `{claim_id, page, block_id, span, quote, role, section, locator}`; absent when `not_reported` |
| `numbers`, `citations` | [str] | y | `numbers[].raw` of cited claims; locators such as `[p7 - p7_b12]` |
| `where_to_look` | [obj] | y | `not_reported` only: `{claim_id, page, block_id, quote, locator, matched_terms}` |
| `confidence` | float | n | top claim's confidence; `0.0` when `not_reported` |
| `basis` | [str] | n | why this claim answered, or why none did |

Model answers (`pipeline.merge_agent`) are the model's dict plus `status`, `provenance: "model"`,
`answer_language`, `claims`, `evidence`, `basis`.

## 6. Quality, verification, nanopublication

`quality`: `summary {claims, atomic_claims, atomic_rate, claims_without_fatal_issue, evidence_grades
{A..D: n}, issues_by_severity {error, warn, info}, issues_by_rule {rule: n}, bound, unbound,
conflicted}`; `consistency` (per-claim counts of evidence, minimality, verbatim/rendered text, mapped
relation, scope); `relations {relation_id: n}`; `issues` (same objects as `claims[].issues`);
`rejected` (int).

`verification` (`evidence.verify`, second parse of the source):

| field | type | meaning |
|-|-|-|
| `status`, `warnings` | str, [str] | `fail` if any span is broken; else `warn` if any span was relocated or any number unbacked; else `pass`; one warning per cause |
| `checked`, `evidence_spans` | int | rows checked; `len(results) or 1`, the precision denominator |
| `ok`, `relocated`, `span_mismatch`, `page_mismatch`, `block_missing`, `quote_mismatch`, `numeric_mismatch` | int | counts by verdict |
| `precision`, `text_sha256` | float, str | `(ok + relocated) / evidence_spans`; hash of the fresh parse's canonical text |
| `results` | [obj] | `{claim_id, evidence_role, block_id, page, quote, status, note}`; numeric rows add `status: "numeric_mismatch"` and `unsupported` |

`nanopublications[]` (`rdf.build_nanopub`, `_writer` stripped): `{nanopub_id, claim_id, graphs
{head, assertion, provenance, pubinfo}, sentence, assertion {subject, relation, object, object_kind,
polarity}, canonical_hash, triples}`.

## 7. Source and document

`source` (`pipeline.source_metadata`), always set: `path` (absolute), `name`, `bytes`, `sha256` (file
hash), `language` (`en`/`zh`), `version` (`"1"` unless an arXiv suffix), `parser {name, version,
schema_version}`, `kind`, `text_sha256`. Nullable: `page_count`, `title`, `year`, `doi`, `arxiv_id`,
`venue`; `authors` may be `[]`.

`document`: `stats {blocks, units, sections, claim_eligible_sections, chars, pages, headings,
tables, figures, formulas, alignment, alignment_gaps}`, `quality` (the parser's text-layer stats:
`chars_extracted`, `block_coverage`, `pages_without_text`, `warnings`, `unmapped_glyph_codes`,
`encrypted`), `alignment_gaps`, `dropped_headings`, `sections_named [{section_id, title, role,
page_range, claim_eligible}]`. `document.quality` is not `result.quality`.

## 8. Status enum and the contract rule

`failed` only when no input document was discoverable (`run_case`: `no input document could be read`)
or the run raised (`cmd_run`: `the run raised an exception`). Otherwise the status starts `ok` and is
downgraded once, in this order; later triggers append reasons but never upgrade it:

1. `select_for_nanopubs` keeps nothing -> `partial`
2. `rejected[]` non-empty -> `partial`
3. `verification.status` is `fail`/`warn` -> `partial`
4. an answer is `not_reported` -> `partial`
5. a declared field is missing -> `partial` (`emit.build_result`); the exact machine text is in
   `status_reasons` and `gaps[]`

`output_contract` (`emit.resolve_contract`): `declared` comes from
`parse_documents.contract_fields(case)` — `output_contract` (or `outputContract`, `contract`,
`expected_output`, `expected_outputs`) as a name list, a comma/whitespace string, or a dict's
`fields`/`required`/`items`/`properties`. The name is normalised (`[^a-z0-9CJK]+` -> `_`, lowercase)
and looked up in `contract_values()`: an exact key with a non-empty value wins, else the first key of
length >= 4 that is a substring of the name or vice versa (`null`, `[]`, `{}` are empty; `""` is
not). `satisfied` is keyed by the declared spelling; the rest go to `missing`, each also appending a
`gaps[]` entry, and any missing name downgrades an `ok` run to `partial`.

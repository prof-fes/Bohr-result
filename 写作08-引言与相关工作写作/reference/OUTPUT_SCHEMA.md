# OUTPUT_SCHEMA — every field the run produces

## `result.json`

| Field | Type | Meaning |
|-|-|-|
| `case_id` | str | from the case, or derived from the paper's stem |
| `status` | `ok` / `partial` / `failed` | see the table below |
| `status_reasons` | list[str] | one line per reason the status is not `ok`; empty only when `ok` |
| `skill` | obj | `{name, version}` |
| `language` | `en` / `zh` | the language the deliverable was written in |
| `input` | obj | the resolved case: root, docs (path, role, format, chars, blocks, meta), declared-unresolved, material gaps |
| `style` | obj | `{id, source}` — the citation style and where it came from (task text / reference list / default) |
| `deliverable` | obj | absolute paths of the five paper-ready artefacts |
| `counts` | obj | works, groups, gaps, claims, contributions, cited_works, sentences |
| `numbers` | list | the number ledger: every metric value the run is allowed to print, with dataset, block id and the sentence it came from |
| `uncertainty` | obj | `{counts, items}` — see `uncertainty.json` |
| `sources` | list | one entry per document read: path, role, chars, sections, reference entries |
| `changes` | list | what the run did: composed / reused / quoted / renumbered, with counts |
| `run` | obj | wall-clock seconds and the run log lines |
| `output_contract` | obj | `{fields, satisfied, missing, empty}` |
| `<field>` | any | one top-level key per requested contract field (text for prose artefacts, object for claims/verification/uncertainty, `null` when unroutable) |
| `artifacts` | obj | name → `{path, chars}` for every file written |
| `verification` | obj | the report written by `verify` (present after `run`, unless `--no-verify`) |

Status is decided by `pipeline._decide_status`, never by optimism:

| Status | Condition |
|-|-|
| `failed` | the case declares material that is not present, or nothing readable |
| `partial` | any of: no reference list; citation mapping unverified; a part missing; no contribution bound; an unbound claim; incomplete reference metadata; no section structure |
| `ok` | none of the above |

## `claims.json`

| Field | Meaning |
|-|-|
| `case_id`, `language` | echo of the run |
| `citation_numbers` | work id → number in the deliverable |
| `sentences` | one entry per drafted sentence (see below) |
| `paragraphs` | `{pid, section, sentences:[sentence]}`, where `section` ∈ `background`, `brief`, `related`, `gap`, `contributions`, `headline` |
| `claims` | the paper's own claims: `claim_id`, `kind` (`contribution`/`approach`/`result`/`problem`), `text`, `explicit`, `source{doc_id, block_id, span, section_role, sentence}`, `evidence`, `bound` |
| `contributions` | the paper-ready list: `index`, `claim_id`, `text`, `evidence`, `evidence_ids` |
| `unbound_claims` | claim ids that carry no checkable evidence |
| `groups` | `{group_id, axis, label, works, consensus, contrast, shared_limitations, uncovered, notes}` |
| `gaps` | `{gap_id, kind, label, works, quotes, shared, strength, fill, addressed, notes}` |
| `works` | `{work_id, label, number, title, year, surnames, container, doi, arxiv, type, parse_quality, group_id, classes, mentions, metadata_missing, raw}` |
| `stats` | sentence counts by origin |

### `sentences[]`

| Field | Meaning |
|-|-|
| `sid` | stable sentence id (`B1`, `S2`, `K1` …) |
| `role` | `problem` / `map` / `overview` / `brief` / `topic` / `summary` / `work` / `contrast` / `limitation` / `gap` / `quote` / `fill` / `contribution` / `result` |
| `origin` | `composed` (written by the skill), `reused` (the paper's own wording), `quote` (verbatim evidence) |
| `work_ids` | the works this sentence cites |
| `claim_ids` | the claims it rests on |
| `gap_ids` | the gaps it states |
| `evidence_ids` | figure/table/metric/section ids behind it |
| `source` | `{doc_id, block_id, span, sentence}` for `reused`/`quote`; `{claim_id}` for `fill`; `{group}` for `topic` |
| `cues` | which cliché / limitation / comparison cues fired |
| `text` | the sentence as written, with citations rendered |

## `gaps`

* `kind` — `shared_limitation`, `uncovered_setting`, `conflicting_results`, `insufficient_basis`;
* `works` — the basis works (≥2 for `shared_limitation` and `uncovered_setting`);
* `quotes` — verbatim sentences, each with `work_id`, `block_id`, `span`;
* `shared` — `{kind, count, detail, stated_by_author?, families?}`;
* `fill` — `{claim_id, text, evidence, evidence_ids, section_role}` or `null`;
* `addressed` — `bool(fill)`; `open` gaps are reported, never presented as solved.

## `groups.json`

| Field | Meaning |
|-|-|
| `group_id` | `G1`, `G2`, … |
| `axis` | `source` (the paper's own subsection) / `method` / `problem` |
| `label` | the heading (number stripped) or the family's label in the run language |
| `source_section` | the heading text when `axis == source` |
| `works` / `work_labels` | members, in library order |
| `consensus` | `{kind: shared-method|shared-problem, value, count}` when ≥2 members share it |
| `contrast` | `data` when members evaluate on different data, else `result` |
| `shared_limitations` | `[{kind, works}]` — the raw material of a `shared_limitation` gap |
| `uncovered` | problem families the group does not cover |
| `notes` | folds, conflicts, and anything a reviewer should know |

## `citation_coverage.csv`

`work_id, label, year, classes, cited_in_draft, mentions, metadata_missing` — classes are
`key` (cited in the abstract/introduction), `representative` (one per group), `recent`
(within two years of the newest cited work), `recurring` (mentioned ≥2 times),
`metadata-incomplete`.

## `uncertainty.json`

`{counts, items}`, `items[].kind` ∈ `material`, `citation-mapping`, `no-bibliography`,
`metadata`, `unbound-claim`, `gap-unanswered`, `gap-basis`, `structure`, `work-note`,
`draft-note`. Every item names what is unknown and — where it applies — what the run did
instead.

## `verification.json`

`{status, checks_total, checks_passed, failures[], warnings[], checks[], language}`.
`checks[]` is `{id, description, ok, detail}`; the 25 ids are documented in
`reference/VALIDATION.md`.

## `references.json`

`{style: {id, label, mode, source}, entries: [{n, text, missing[], filled[], work_id}]}`.
`missing` lists fields the *style* would print and the entry does not carry (a conference
paper has no volume); `work.metadata_missing` is the stricter test used for the status.

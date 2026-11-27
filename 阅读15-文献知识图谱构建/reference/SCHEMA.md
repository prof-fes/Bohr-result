# paper-kg — field dictionary

Everything `result.json` can contain, what each field means, and how its value is
decided. A field is present only when a value exists; a field that could not be
decided is reported in `gaps[]` or `uncertainty[]` instead of being filled in.

## Top level

| Field | Type | Decided by |
|-|-|-|
| `case_id` | str | `case.json.case_id`, else the input directory name. Never invented from the content. |
| `skill` | obj | `{name, version, schema, rule_layer_only}` — `rule_layer_only: true` states no model wrote the graph. |
| `status` | `ok` \| `partial` \| `failed` | `failed` when nothing readable; `partial` when the re-check failed, an input problem exists, no edge was produced, or ≤3 of 6 core entity types were found. |
| `status_reasons` | str[] | One line per cause of a non-`ok` status, each naming the count or the type. |
| `generated_at` | ISO str | Local time with offset. |
| `input` | obj | `case_path`, `base_dir`, `files_read`, `task_chars`, `declared_fields`, `declared_questions`. |
| `sources` | obj[] | One record per *paper*, not per file. See below. |
| `graph_stats` | obj | Counts: `paragraphs`, `paragraphs_with_ids`, `paragraphs_synthesized_ids`, `mentions`, `mentions_untyped`, `nodes`, `edges`, `cross_paper_edges`, `cross_paper_nodes`, `edges_grade_A/B/C`, `alignment_groups`, `merges`, `conflicts`, `skipped_cues`, `acronym_definitions`. |
| `coverage` | obj | `entity_types` (nodes, papers, required), `relation_types` (edges, grade A, cross-paper), `core_entity_types`, `missing_core_entity_types`, `core_types_present`, `relations_used`. |
| `nodes` | node[] | See below. |
| `edges` | edge[] | See below. |
| `alignment_groups` | obj[] | One per `(type, alignment_key)`: `node_ids`, `labels`, `scopes`, `papers`, `cross_paper`, `merged`. |
| `merges` | obj[] | Every merge that happened, with `basis`. |
| `conflicts` | obj[] | Every record deliberately **not** merged or combined, with `decision` and `detail`. |
| `queries` | obj[] | Every executed query. |
| `mentions` | obj[] | Up to 3000 typed mentions with spans — the audit trail behind the nodes. |
| `untyped_mentions` | obj[] | Up to 800 surfaces that looked like entities but matched no type marker, with `reject_reason`. |
| `skipped` | obj[] | Up to 400 cues that produced no edge, each with `reason`, `paragraph_id` and `cue`. |
| `rejected` | obj[] | Up to 400 candidate edges dropped for grade D or an unresolved endpoint. |
| `uncertainty` | obj[] | `{kind, detail}` — input problems, synthesized ids, metadata-anchored nodes, untyped mentions, skipped cues, PDF positions. |
| `gaps` | obj[] | `{gap, detail, where_to_look}` — e.g. an entity type this material simply has none of. |
| `change_log` | obj[] | One entry: `initial_build` or `incremental_update` with counts and the identity policy. |
| `verification` | obj | The independent re-check (below). |
| `quality` | obj | `issues` (capped 200), `issues_by_rule`, `edge_grades`, `rejected_count`, `skipped_cue_count`, `cross_paper_ratio`. |
| `output_contract` | obj | `declared`, `mapping`, `satisfied[]`, `missing[]`, `satisfied_count`, `declared_count`. |
| `artifacts` | str[] | Files written next to `result.json`. |

## `sources[]`

| Field | Meaning |
|-|-|
| `source_id` | Stable paper identity. From the manifest when it supplies one, else `src-<sha1(doi|title)[:10]>`. Independent of file order and of the other papers. |
| `doi`, `title`, `authors`, `license`, `source_hash` | Copied from the corpus manifest first, then from the file's own metadata. Never inferred. A paper that has no DOI keeps `null`; the first paper's DOI is never applied to the second. |
| `origin_files` | Every file that carried this paper's paragraphs — an index file and a full-text file both appear, and the paper is still one source. |
| `paragraphs` | Number of distinct paragraphs after deduplication by `paragraph_id`. |
| `metadata_origin` | `manifest`, `file-metadata` or `file` — how the metadata was obtained. |

## `nodes[]`

| Field | Meaning |
|-|-|
| `node_id` | `N:<type-prefix>:<sha1(type|scope|alignment_key)[:10]>`. Content-derived, so a re-run on more material never renumbers it. |
| `display_id` | `N0007`-style, assigned once in `(type, alignment_key)` order, reused from a baseline graph on incremental runs. |
| `type` | One of `researcher`, `material`, `method`, `task`, `metric`, `conclusion`, `dataset`. No other value is ever assigned. |
| `label` | The surface used as the canonical name: the most frequent variant, preferring the longer form. Always a verbatim substring of a cited paragraph, except grade-M author nodes. |
| `scope` | `concept` when the surface names a shareable scientific object; `instance` when it names one paper's own model/sample/dataset (`our model`, `the sample`, `this work`). Instance keys carry `@<source_id>`, which is what makes cross-paper merging impossible. |
| `alignment_key` | Case/spacing/hyphen/plural-folded key used for grouping. Folds nothing else — no stemming, no synonyms. |
| `aliases` | Other surfaces that landed on this node, each with `kind` (`acronym`, `variant`, `head_variant`) and the `sources` that used it. |
| `surfaces` | All observed surfaces with the papers that used them. |
| `mentions` | Every occurrence: `surface`, `source_id`, `paragraph_id`, `char_start`, `char_end`, `section`, `origin`, `type_confidence`, `type_evidence`. `origin` ∈ `gazetteer`, `regex`, `citation`, `acronym_def`, `noun_phrase_fallback`, `first_person`, `proposition`, `cjk_boundary`, `metadata`. |
| `papers` | Papers in which the node occurs. More than one ⇒ `cross_paper: true`. |
| `paragraph_count`, `mention_count` | Distinct paragraphs; mention count excluding metadata mentions. |
| `evidence_kind` | `paragraph` when at least one mention is a real span, else `document_metadata`. |
| `evidence_grade_best` | Best grade among the edges touching the node; `M` for metadata-only nodes; `B` when the node has no edge yet. |
| `relationship` (researcher only) | `own_author` (author list), `cited_author` (named in the text as another study), `mentioned_in_text`. |
| `polarity`, `polarity_evidence` (conclusion only) | `positive` / `negative` / `unknown`, with the cue counts that decided it. An unknown polarity is stated, not guessed. |

## `edges[]`

| Field | Meaning |
|-|-|
| `edge_id` | `E:<sha1(subject|relation|object|dataset|task)[:10]>`. The condition signature is part of the identity: two datasets are two facts. |
| `display_id` | `E0001`-style, stable within the run. |
| `relation` | One of `uses`, `evaluated_on`, `compares_with`, `outperforms`, `supports`, `contradicts`, `reports`, `extends`, `cites`. |
| `subject` / `object` | `{node_id, label, type, display_id}`. Direction is as written in the sentence; a reversed cue is normalised and its original text kept on the evidence. |
| `papers` | Papers whose sentences produced this edge. More than one ⇒ `cross_paper: true` — the same relation restated in two papers is one edge with two evidence rows. |
| `pivot_cross_paper` | True when an endpoint is itself a cross-paper concept, even if all evidence came from one paper. |
| `qualifiers` | `dataset`, `task`, `delta`, `condition`, `value_literal` as found in the clause tail or the sentence preamble. Generic reporting nouns (`… task`, `… dataset`) are stripped; dataset names are never altered. |
| `values` | Per-paper reported numbers: `{source_id, paragraph_id, value, unit, surface}`. Values are **never** averaged, maximised or re-normalised. |
| `value_agreement` | `single`, `agree` or `differ`. `differ` always comes with `value_note`. |
| `attribution` | Per evidence row: `{source_id, paragraph_id, kind, note}`. |
| `attribution_kind` | `self` (all rows this paper's own work), `other` (all rows another study's statement), `mixed`. |
| `evidence` | One row per paragraph that asserted the edge: `source_id`, `paragraph_id`, `section`, `paragraph_role`, `quote`, `char_start`, `char_end`, `offset_basis`, `sentence_span`, `cue`, `cue_span`, `roles_in_quote`, `grade`, `grade_reasons`, `minimality`. |
| `evidence_grade` | Best grade across rows; `evidence_grade_min` is the worst. |
| `proposition` | For `supports`/`contradicts`: the conclusion node id, its text, polarity and polarity evidence. |

## `queries[]`

| Field | Meaning |
|-|-|
| `query_id`, `query`, `origin` | `origin` ∈ `case.json:questions`, `task.md`, `canonical`. |
| `kind` | `entity_lookup`, `metric_value`, `cross_entity`, `conflict_lookup`, `conclusion_lookup`, `cross_paper_concept`, `method_profile`, `evidence_audit`, `alignment_audit`, `unmatched`. |
| `status` | `answered`, `partial` (some evidence is grade C/D), `not_answered`. |
| `anchors` | Nodes the question matched: `node_id`, `label`, `type`, `matched` (the surface that matched). |
| `relation_hints` / `relation_used` | The relation cues the question mentioned, and the one whose filtered traversal actually found something (`null` when none did). |
| `subgraph` | `{nodes: [brief], edges: [brief]}` — the traversal result. |
| `evidence` | Up to 16 evidence rows with quote, span, grade and cue. |
| `conflicts` | Conflict records attached to this question, when it asked about agreement or conflict. |
| `answer` | Assembled only from labels, relations, values and conditions that were found, each with `[source_id/paragraph_id]`. `null` when nothing was found. |
| `unresolved` | `{reason, detail, where_to_look}` — weak evidence, missing relations, no anchor, no conflict record. |

## `verification`

| Field | Meaning |
|-|-|
| `checked_paragraphs` | Paragraphs in the second, independent ingest. |
| `nodes_checked`, `edges_checked` | Records re-examined. |
| `relocated` | Spans whose offset drifted but whose text was found elsewhere in the paragraph; the record is repaired and the drift reported. |
| `quote_mismatch` | Quotes that are not the text at their span, or endpoint labels missing from their own quote. |
| `paragraph_missing` | Records pointing at a paragraph id that no longer exists. |
| `surface_missing` | Node labels that no longer occur in their paragraph. |
| `failures`, `passed` | `failed = quote_mismatch + surface_missing + paragraph_missing`; `passed = failures <= tolerate`. |
| `offset_basis` | `char span into the stored paragraph text` — so nobody mistakes it for a PDF page. |

## Identity policy (the one rule to remember)

`node_id` depends on `(type, scope, alignment_key)` only. Nothing about file order,
run order or the presence of other papers enters it. That is why a graph can grow
by a paper and still have every old id and every old `display_id` valid.

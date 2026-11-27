# paper-kg — symptom, command, fix

Start with `python3 "$SKILL/scripts/paperkg.py" probe`. It prints the Python
version, whether the config loaded (and if not, which compiled-in default is in
use) and whether a PDF engine exists. Most "it produced nothing" reports end there.

## 1. Nothing was read

| Symptom | Check | Fix |
|-|-|-|
| `status: failed`, `status_reasons: ['no readable material']` | `contract --input …` prints `files_read` and `problems` | the input path is wrong, or every file hit a `problems` entry — read it |
| `problems: [{problem: "unsupported_format"}]` | the extension | convert to `.json`/`.jsonl`/`.xml`/`.md`/`.txt`/`.csv`; PDF needs an engine |
| `problems: [{problem: "no_paragraphs_found"}]` | open the file | the material has no paragraph records this walker recognises — see §2 |
| `problems: [{problem: "json_parse_failed"}]` | `python3 -m json.tool file` | invalid JSON; fix upstream, the skill will not guess |
| `problems: [{problem: "pdf_unparsed"}]` | `probe` → `pdf_engine` | install PyMuPDF for the run, or supply the text; the skill refuses to invent a text layer |

## 2. The JSON shape was not recognised

The walker accepts any of: id+text record pairs, `{id: text}` mappings, JATS-ish
`article > body > sec > p`, JSONL streams, CSV tables. If `files_read` is right but
`paragraphs` is 0 or is the whole article in one record:

1. Look for a text field whose value is an object or list — that is treated as a
   container, deliberately. Rename it (e.g. put the text under `text`) or split the
   records.
2. Look for the id: the walker reads `paragraph_id`, `para_id`, `id`, `@id`,
   `xml:id`, `_id`, `key`, `label`, `n`, `index`, … If the ids live in a parent
   key (`{"p1": {...}}`), they are picked up from the mapping form.
3. Confirm with:
   ```bash
   python3 "$SKILL/scripts/paperkg.py" contract --input /input/case.json
   ```
   `paragraphs_with_source_ids` should be > 0. If it is 0, every id is synthetic —
   the graph still works but `paragraph_id_origin` says `synthesized` and the run
   reports it in `uncertainty`.

## 3. Papers were counted twice, or not at all

| Symptom | Cause | Fix |
|-|-|-|
| `sources` has 3 entries for 2 papers | the index file's paragraphs had no scope hint | give each paragraph (or its enclosing object) a `doi`/`source_id`; the walker attaches paragraphs to the nearest enclosing article |
| the second paper carries the first paper's DOI | the bundle root's DOI was applied to everything | already prevented by scope grouping; if you see it, a paragraph really does sit under the wrong article — move it |
| one paper split into two | two files with different DOIs for one paper | make the manifest agree, or remove the DOI from the duplicate file |

## 4. Too few edges

`skipped[]` is the answer, not a guess. Each entry has `reason`, `paragraph_id`
and `cue`:

| `reason` | Meaning | What to do |
|-|-|-|
| `no_object_for_cue` | the cue fired but nothing typeable followed it | check the object surface against `config/entity_types.json`; a missing suffix (`baselines`, `模型`) is a one-line config fix |
| `no_subject_for_cue` | nothing typeable surrounds the cue | often a passive or a cross-sentence construction; rewrite the sentence or accept the skip |
| `value_without_metric` | a number follows a reporting cue but no metric name is near | add the metric to the gazetteer |
| `no_subject_for_value` | a value but no method/material in scope | the sentence reports a number without saying what produced it |
| `proposition_not_asserted` | what follows `supports`/`contradicts` is a noun phrase | correct behaviour — a noun phrase is not a claim |

Raise recall by adding cues to `config/relation_types.json`, then run `selftest`:
precision guards live in the invariants, so a cue that starts producing junk shows
up as a failing check, not as silent noise.

## 5. Wrong edges

| Symptom | Cause | Fix |
|-|-|-|
| the edge is reversed | `verb NP with NP` word order | `_reorder_cue` handles `with/to/against/on/over/for`; add a connector to `CONNECTOR_RE` if your text uses another |
| a co-occurrence became an edge | it should not be possible | check `verification` and the quote — if the cue is not in the quote the edge is rejected by construction; a real occurrence means a cue is too loose, narrow it |
| `our model` merged across papers | instance scope lost | the surface must keep its determiner; do not strip `our`/`the` from a fallback chunk |
| two nodes for one method | different keys (`Transformer` / `Transformer model`) | `generic_head_variant` should catch it; add the head word to `GENERIC_HEADS` in `graph.py` |
| an abbreviation did not merge | no definition in the text | the skill merges only on a stated definition; add a `Full Name (ACR)` sentence or accept two nodes plus a `conflicts` record |

## 6. Values

| Symptom | Meaning | Fix |
|-|-|-|
| `value_agreement: differ` with a `value_note` | two papers, or two sentences, report different numbers | correct: both are kept. Read `conflicts[]` |
| `conflicts[]` has `scoped_difference` | different datasets | correct: not comparable, not combined |
| a value has `dataset: null` | no condition found near it | add a preamble pattern for your phrasing (see `prefix_patterns` in `config/relation_types.json`) |
| no `value_conflict` where you expected one | the condition signatures differ, or only one paper reports it | read the `dataset` qualifier of each `reports` edge |

## 7. Queries

| Symptom | Check | Fix |
|-|-|-|
| `status: not_answered`, `reason: no_entity_matched` | `anchors` is empty | use a surface that occurs in a paragraph; inspect `nodes[].label` and `aliases` |
| `status: not_answered`, `reason: no_edge_from_anchor` | the node exists but has no edge | see §4; the anchor is fine, the relations are missing |
| an answer is shorter than expected | `relation_used` | a hint filtered the traversal; the skill already falls back to unfiltered, so a short answer means the graph really is sparse there |
| `unresolved` lists `weak_evidence` | grades B/C | quote the grade, not just the sentence |

## 8. Verification failed

`verification.json` names every failure. `failures = quote_mismatch +
surface_missing + paragraph_missing`; `relocated` is a repair, not a failure.

| Field | Meaning |
|-|-|
| `quote_mismatch` | the quote is not the text at its span, or an endpoint label is absent from its own quote |
| `surface_missing` | a node label no longer occurs in the paragraph it cites |
| `paragraph_missing` | a record points at a paragraph id that the second parse does not have |

A failure means the result and the source disagree. Do not "fix" `result.json`;
re-run from the input. If the input changed between runs, that is exactly what the
check exists to catch.

## 9. Selftest failures

```bash
python3 "$SKILL/scripts/paperkg.py" selftest --out /app/work/selftest
```

`104/104` expected. A failing `V…` invariant means a structural guarantee broke —
read the invariant name, not the fixture:

| Invariant | Guarantee that broke |
|-|-|
| `V1` | a node label is no longer verbatim at its span |
| `V2` | an edge points at a node that does not exist |
| `V3` | a quote is not the text at its span |
| `V4` | a grade-D edge was published |
| `V5` | an edge's quote does not contain its own cue |
| `V6` | no cross-paper concept was formed |
| `V7` | instance scoping collapsed |
| `V8`/`V9` | a value lost its source or was overwritten |
| `V12` | `case_id` or the contract fields are wrong |
| `V13` | the independent re-check failed |

The three `negative control` checks are the important ones: if they *pass* when they
should fail, the guard is decorative.

## 10. Budget

`run` on a few hundred paragraphs takes well under a second and makes **no** model
requests. If the 900 s budget is tight, run `contract` then `run` and stop: the
deliverable is complete and every field is honest without a single model call.
`query` and `verify` are extra rounds, not requirements.

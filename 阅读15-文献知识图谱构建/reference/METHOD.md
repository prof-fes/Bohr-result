# paper-kg — method, decisions, limits

Why the pipeline is shaped the way it is, what was rejected, and where it breaks.
Read this before trusting an edge.

## 1. The one design decision everything follows from

**Evidence first, everything else second.**

The usual pipeline is "extract entities, then link them, then find a quote for the
link". That order invites a graph of plausible concepts and a quote chosen to fit.
This skill runs it the other way round: a mention exists only as a character span,
an endpoint must be a typed span, a quote is the sentence those spans live in, and
the grade falls out of whether all three roles are inside it. If a role is missing,
the edge does not exist.

Consequence: recall is lower than an LLM-first extractor, and precision is
mechanically defensible. For a task whose scoring says *"实体是否真实出现在论文中、
关系类型与方向是否与原文一致"*, that trade is the right one.

## 2. Ingest: sources come from paragraph scope, not from files

Nothing in the contract fixes the material file layout, so `ingest.py` does not
parse "the" schema. It recognises paragraph records wherever they are:

* a mapping with an id-like key and a text-like key (`paragraph_id`, `para_id`,
  `id`, `@id`, `key`, … × `text`, `content`, `body`, `passage`, …);
* a mapping whose **keys** are ids and whose values are text;
* a JATS `<p id="…">` (or any XML element with an id and text);
* a blank-line-separated block of markdown/txt, honouring `[[p12]]`, `{#p12}`,
  `^p12` anchors when they are present;
* a JSONL stream, a CSV table, and a PDF text layer when an engine exists.

A container is not a paragraph: a value that still holds nested objects
(`{"body": {"sec": [...]}}`) is rejected as text, which is what stopped the whole
article from being read as one paragraph during development.

**Sources are grouped by scope, not by file.** Each paragraph carries the nearest
enclosing `doi`/`source_id`/`title` hint; paragraphs with the same scope are one
paper. This single decision solves three problems at once:

| Problem | What grouping by scope does |
|-|-|
| `material.json` is an index over *both* papers | its paragraphs attach to their own papers, so it is not a third paper |
| two files of one paper | one source, paragraphs deduplicated by `paragraph_id`, both files in `origin_files` |
| the first paper's DOI leaking onto the second | a paper's DOI comes from its own scope or its own file, never from the bundle root |

Metadata comes from the corpus manifest first (DOI, title, authors, licence, hash),
then from the file itself, and is labelled `metadata_origin`. Missing metadata
stays `null`.

## 3. Mentions: a span or nothing

`entities.py` never constructs a label. Gazetteers, regex markers, citation
patterns and acronym definitions all produce `(start, end)` into the paragraph
text, and `classify()` assigns the type from the vocabulary's markers.

Three details matter more than they look:

1. **Case sensitivity is explicit.** Patterns are compiled case-insensitively only
   when they say `(?i)`. A capitalisation-based entity marker compiled
   case-insensitively starts matching ordinary lowercase words — during
   development the chemical-formula regex tagged `uses`, `keeps` and `dense` as
   materials, which then became edge endpoints. That is the origin of the rule.
2. **Chinese boundaries.** Python's `\b` treats a CJK character as a word
   character, so `模型SparseFormer` never matches `\bSparseFormer\b`. A CJK pass
   recovers the Latin runs and the gazetteer treats a CJK neighbour as a boundary.
3. **Untyped mentions are kept, not promoted.** A surface that matches no marker
   is reported in `untyped_mentions[]` with its `reject_reason`. It is not a node,
   because a node with the wrong type is worse than a missing one.

## 4. Relations: cue + both endpoints, in one sentence

`relations.py` requires a cue and both endpoints inside the same sentence. Six
things were needed to make that usable rather than brittle:

* **Longest cue wins**, one cue per span, so `inconsistent with` beats `with` and
  `is outperformed by` is normalised to the written direction.
* **Word order.** `compare SparseFormer with dense baselines` puts the subject
  after the verb. A connector after the first noun lifts it into the subject and
  the object search resumes behind the connector. Without this rule the edge came
  out reversed, which is a *wrong* edge, not a missing one.
* **Noun-phrase fallback keeps the determiner.** `our model` is an instance;
  stripping to `model` turned two papers' own models into one shared concept.
* **Conditions from the preamble as well as the tail.** `On the WMT 2014 … task,
  SparseFormer achieves 27.4 BLEU` puts the dataset before the verb; reading only
  the tail detaches every value from its dataset.
* **Attribution.** `self`, `other`, `unclear` from cue-context markers. A
  statement reached through `Beltagy et al.` is `other`, and the researcher node
  records `cited_author`.
* **A conclusion must be a clause.** `the original report of 27.4 BLEU` is a noun
  phrase; publishing it as a conclusion node would invent a claim. `_looks_like_clause`
  rejects it (CJK propositions are accepted by length, since Chinese has no spaces).

Each rejected candidate is written to `skipped[]` with a reason, so a reviewer can
see what the rules declined and disagree with a specific one.

## 5. Identity, scope and alignment

**Identity.** `node_id = sha1(type|scope|alignment_key)`. Nothing about run order,
file order or the presence of other papers enters it, so adding material cannot
renumber anything. `display_id` is bookkeeping layered on top and carried across
incremental runs.

**Scope.** `alignment_key` folds case, spacing, hyphenation, unicode width and a
plural `s` — and nothing else. No stemming, no synonyms, no embeddings. The
`scope` then decides whether the key is shareable:

* `concept` — `Transformer`, `graphene oxide`, `BLEU`: two papers talking about it
  are talking about the same scientific object, so one node with two papers.
* `instance` — `our model`, `this work`, `the sample`: the same phrase in two
  papers names two different physical things, so the key is `…@<source_id>` and
  they can never coincide.

**Merge bases**, in decreasing strength:

| Basis | Evidence required |
|-|-|
| `acronym_definition` | the text itself defines it: `X (ABC)`, `ABC (X)`, or `SparseFormer (SF)` whose initials actually match |
| `generic_head_variant` | the shorter form exists as an established node of the same type: `Transformer model` → `Transformer` |
| `same_alignment_key` | the folded keys are equal and the types agree |

**Refusals** are first-class records (`conflicts[]`): `instance_conflict`,
`alias_conflict`, `definition_type_conflict`, `value_conflict`,
`scoped_difference`. A refusal is not an error — it is the correct outcome when the
evidence does not license the merge.

## 6. Numbers: kept apart on purpose

Two papers reporting BLEU for the same method is not one number.

* The **condition signature** (`dataset`, `task`) is part of the edge identity, so
  `27.4 BLEU on WMT 2014 English-to-German` and `41.2 BLEU on WMT 2014
  English-to-French` are different edges.
* `values[]` keeps one entry per paper with its `paragraph_id`. Values are never
  averaged, maximised or re-normalised.
* Same metric + same dataset + different values ⇒ `conflicts[]` `value_conflict`,
  `decision: keep_separate`, and a note that no value is preferred.
* Same metric + different datasets ⇒ `scoped_difference`: not comparable, so not
  combined and not a contradiction.
* A `contradicts` **edge** requires an explicit contrast cue. A disagreement that
  neither paper asserts is a conflict record, not an accusation.

## 7. Queries

Answers are assembled from found labels, relations, values and conditions, each
carrying `[source_id/paragraph_id]`. Three guard rails:

1. No anchor and no conflict keyword ⇒ `not_answered` with `where_to_look`.
2. A relation hint may not manufacture emptiness: hints are tried most specific
   first, then unfiltered, and `relation_used` records which worked.
3. `unresolved[]` travels with every answer: weak edges, missing relations, the
   conflict records behind it.

Five canonical queries always run, so a case that declares no questions still gets
executed, evidenced queries of five structurally different kinds.

## 8. Why not the alternatives

| Alternative | Why not here |
|-|-|
| LLM-first extraction | unverifiable labels; the task's first criterion is whether an entity really occurs in the paper |
| Co-occurrence edges | the task explicitly forbids treating co-occurrence as direct evidence |
| Embedding-based alias merging | cannot state a basis a reviewer can check, and silently merges `our model` across papers |
| Stemming/synonym normalisation in the key | merges `model`/`models`/`modelling` and other genuinely different objects; the key stays shallow on purpose |
| Trusting one parse | a span is only credible if a second, independent parse reproduces it — hence `verify` |
| Filling gaps with plausible values | the task requires unreported items to be stated as unreported |

## 9. Limits (the honest list)

* **Sentence-local.** A relation split across sentences is skipped, not guessed.
* **No table extraction.** A number that exists only inside a table is not read
  from pixels and does not become evidence.
* **No semantic entailment.** `verify` proves the quote is at the span and holds
  the roles; it does not prove the edge follows from the quote. The grade and the
  cue are the reader's handle on that.
* **Metadata-authored researchers.** Author-list nodes are grade `M`, flagged in
  `uncertainty`, and are not citable as a quoted finding.
* **Conservative recall.** Unusual phrasing produces `skipped[]` entries. A richer
  cue table in `config/relation_types.json` raises recall; the invariants keep
  precision honest when it does.
* **Local identifiers.** `N:`/`E:` are content hashes, not resolvable IRIs.
* **No network at runtime.** Ever.

## 10. Maintenance ritual

1. Edit `config/entity_types.json` or `config/relation_types.json` (data, not code).
2. `python3 scripts/paperkg.py selftest --out /tmp/kg-selftest` → must be
   104/104. A drop means the new marker broke a guarantee, not merely a count.
3. `python3 scripts/paperkg.py run --input examples/minimal/input/case.json --out /tmp/kg-demo`
   → `status: ok`, and read `skipped[]` to see what the new cue swallowed.
4. Bump `VERSION` in `scripts/pkg/pipeline.py` and the version line in `SKILL.md`.

Known development history, kept because it explains the code:

| Symptom | Cause | Fix now in the code |
|-|-|-|
| `uses`, `keeps`, `dense` typed as materials | capitalisation regex compiled with `IGNORECASE` | `(?i)` must be explicit |
| whole article read as one paragraph | `{"body": …}` accepted as a text field | a value with nested objects is a container, not text |
| `Transformer model` and `Transformer` as two nodes | generic head not handled | `merge_generic_variants` with a recorded basis |
| a reversed `compares_with` edge | subject after the verb | `_reorder_cue` |
| every value detached from its dataset | conditions read from the tail only | preamble prefix patterns |
| `27.4` and `26.9` collapsed into one edge | condition not part of edge identity | condition signature in `edge_id` |

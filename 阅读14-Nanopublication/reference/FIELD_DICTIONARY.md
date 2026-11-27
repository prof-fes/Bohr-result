# Semantic field dictionary

Every field below is produced by the rule layer, not by a model. "Decided by" names the function that
writes the value; a value means exactly what that function computes, nothing more. Paths are
`scripts/npub/*.py`. Type names (`text`, `entity`, …) are closed sets; free text is marked *str*.

## 1. The three roles

One claim is one clause with one subject, one relation and one object, each backed by a character
span in the paper (`decompose.decompose_sentence`).

| role | what it holds | filled by | may be empty |
|-|-|-|-|
| subject | the noun phrase before the predicate, after leading adverbials, frames, purpose and subordinate clauses are peeled into `conditions` | `decompose.extract_subject`, then elision/relative/demonstrative repair | yes — the draft is dropped unless an antecedent is found |
| relation | the vocabulary entry of the clause's leftmost cue, plus `id`, `iri`, `kind`, `cue`, `surface`, `negated`, `polarity`, `mapped`, `weak` | `relations.Vocabulary.match_relation`, then `decompose._extend_aux` | no — a clause without a cue is skipped |
| object | the text after the predicate, after trailing prepositional phrases are peeled into qualifiers | `decompose.extract_object` | yes, for `requires_object: false` relations |

Worked example — "Our model achieves 28.4 BLEU on WMT 2014, outperforming the previous best by 2.0
BLEU." `decompose.mask_asides` changes nothing; `decompose.split_clauses` splits at `, outperforming`
(a `result` connector, so the right side needs no predicate of its own) and produces two drafts:

| draft | subject | relation | object | qualifiers | scope |
|-|-|-|-|-|-|
| 1 | `this work's model` (`first-person`, surface `our model`) | `achieves` | `28.4 BLEU` (`quantity`, value `28.4`, unit `BLEU`) | `dataset_or_metric: WMT 2014` | `this_work` |
| 2 | `this work's model` (`elided`, antecedent = draft 1's subject) | `outperforms` (cue `outperforming`) | `the previous best` | `quantity: by 2.0 BLEU` | `this_work` (role default) |

## 2. Role `type`

| value | means | decided by |
|-|-|-|
| `text` | no better label was found | `relations.type_of` fallback |
| `entity` | capitalised name with no known token | `type_of`: `label[:1].isupper()` |
| `method` | a model/method word (`model`, `transformer`, `framework`, `方法`, …) or a name containing digits and letters | `type_of` via `METHOD_WORDS` |
| `metric` | a metric token (`BLEU`, `F1`, `perplexity`, …) | `type_of` via `METRICS` |
| `dataset` | a dataset token (`WMT`, `SQuAD`, `GLUE`, …) | `type_of` via `DATASETS` |
| `quantity` | a bare number, or the object was recognised as a measurement | `type_of`, then `extract_object` overrides |

`type` is a **hint for indexing, not an ontology assertion**: `method` does not mean the span is the
paper's method, and `entity` does not mean the mention was resolved to a canonical entity. The
relation's own `object_kind` (in `config/relations.json`) is documentation only — nothing in the code
reads it.

## 3. `subject.resolution` (and `object.resolution`)

`object.resolution` is always `explicit` unless the object is empty. The eight subject values:

| value | means | how it is reached | does **not** mean |
|-|-|-|-|
| `explicit` | the clause names its subject in place | `extract_subject` found a non-empty head that is not first-person and not a bare pronoun | that the name is canonical |
| `first-person` | the subject is the authors' own work | `_FIRST_PERSON` matches `we/our/us/i` | that the claim is novel; only that the sentence says "we" |
| `pronoun` | a bare pronoun (`it`, `they`, `this`, `such`) whose antecedent was attached from the previous mention | label matched `_PRONOUN_SUBJECT` with ≤5 words, and no demonstrative head was available; antecedent taken from `prev_subject` | that the antecedent is correct — only that a mention was found |
| `demonstrative` | a demonstrative with a head noun (`such attention mechanisms`) resolved to an earlier mention | `resolve_demonstrative` found a previous subject/object whose label contains the candidate's last two content tokens | that the heads are the same entity; the test is string containment |
| `elided` | the clause has no subject of its own and inherits the previous clause's subject | empty subject span and connector kind `result`, or a clause whose only antecedent is an object | that the writer intended the same subject, only that nothing else was available |
| `relative` | a relative/result clause whose only available antecedent is the previous *object* | `meta.kind` in `relative`/`relative_that`/`result` and no previous subject | that the relative pronoun was `which` — `that` clauses use it too |
| `embedded` | the subject came out of a reporting verb's complement (`experiments show X to be Y`) | `_reporting_embed` `to_be` branch; `type` is forced to `text` | that the sentence's grammatical subject is X — it is the reporting subject |
| `missing` | no subject text could be recovered | the trimmed span is empty | that the sentence has no subject; the splitter cut inside a phrase |

`pipeline.merge_agent` also writes `resolution: "model"` for model-supplied claims; it never appears
on a rule-extracted claim.

## 4. Qualifier kinds

A qualifier is a span the claim depends on but that is not one of the three roles. `evidence.bind`
copies `{value, span, prep, name, in_evidence}` per kind.

| kind | means | produced by | example |
|-|-|-|-|
| `dataset` | a named dataset or corpus | `mine_qualifiers` matching `relations.DATASETS` | `WMT 2014` |
| `metric` | a named metric | `mine_qualifiers` matching `relations.METRICS` | `BLEU` |
| `dataset_or_metric` | a trailing `on/over/for/across/among` phrase whose head was not typed | `extract_object` trailing-PP peel (`_DATASET_PREP`) | `on the test set` |
| `baseline` | the comparison target | trailing `than/compared to/relative to/versus/against/over`, or `_BASELINE_RX` | `the previous best` |
| `condition` | a stated condition, assumption or scope of validity | subordinate clauses, purpose clauses, leading PPs, `_CONDITION_RX` | `when trained from scratch` |
| `setting` | a hyper-parameter and its value | `_SETTING_RX`, or a `by/with` phrase containing a digit | `learning rate 0.0003` |
| `quantity` | a number with a unit | `_QUANTITY_RX`, or `by/with` plus a digit | `by 2.0 BLEU` |
| `method` | the means by which something was done | `using`/`via` phrase or lead preposition | `using BPE` |
| `context` | any other peeled phrase, including `in this paper` | `_TRAIL_PP` fallback, `_LEAD_FRAME` | `in this paper` |

Two rules matter when reading them. `dataset_or_metric` is deliberately undecided: the code knows the
phrase scopes the claim, not whether it names data or a measure. And a qualifier can be *outside* the
quoted evidence (`in_evidence: false`) when it sat too far from the roles — the claim then carries a
scope the quote does not show.

## 5. `scope`

| value | means | decided by |
|-|-|-|
| `this_work` | the sentence is about what this paper did or found | `_scope_of`: first-person subject, or `_attribution_scope` on a reporting subject (`we`, `this paper`, `experiments`, `results`, `table`) |
| `prior_work` | the sentence reports what another work did or found | `_ATTRIBUTION_START` (`Smith et al. (2020) show …`), `_PRIOR_WORK` (`previous work …`), or a citation marker at the clause start |
| `common_knowledge` | the sentence states something as generally known | `_COMMON_KNOWLEDGE` (`it is well known`, `typically`, `generally`) |
| `background` | a default applied because the claim sits in a Related Work / Background section | `pipeline.SCOPE_BY_ROLE` when `_scope_of` returned `unclear` |
| `unclear` | nothing decided it, including the section default | `_scope_of` plus `SCOPE_BY_ROLE` for introduction/unknown sections |

`prior_work` means the sentence attributes the claim elsewhere; it does **not** mean the paper
disagrees, and `conflicts_with` is a separate signal. `background` is a section default, not evidence
about the sentence — a Related Work sentence that says "we" still gets `this_work` from `_scope_of`,
because the role default is only applied when the scope is `unclear`. `unclear` means no rule matched.

## 6. `hedge.level`

`relations.hedge_level` tests the clause text against `_HEDGES` in list order and returns the first
match; `asserted` is the default. The order is low, medium, high, so a sentence containing both `may`
and `show` is reported as `low`.

| level | cues (examples) | does **not** mean |
|-|-|-|
| `low` | `may`, `might`, `could`, `possibly`, `perhaps`, `可能`, `也许` | a probability estimate |
| `medium` | `suggest(s)`, `indicate(s)`, `appear(s)`, `seem(s)`, `likely`, `we hypothesise` | that the authors are unsure of the result |
| `high` | `show(s)`, `demonstrate(s)`, `prove(s)`, `confirm(s)`, `significantly`, `we find`, `表明`, `显著` | that the evidence is strong; it only marks assertive wording |
| `asserted` | no listed cue | certainty — most unhedged sentences simply lack these words |

## 7. `text_mode`

| value | means | decided by |
|-|-|-|
| `verbatim` | `text` is the evidence quote, character for character | `evidence.bind`: a window exists, a subject (or antecedent) span exists, and an object span exists |
| `rendered` | `text` is the assembled `subject + predicate + object` string (`render`), because a role had no span | the same test failing |
| `paraphrase` | the sentence was written by the model layer, not extracted | `pipeline.merge_agent` |

The exact rule: `text_mode = "verbatim"` iff `win and (s_span or a_span) and (o_span or not
pred["requires_object"])`. The draft predicate never carries `requires_object`, so the third condition
reduces to "an object span exists". `verbatim` does not mean the claim is correct, only that the
published sentence is the quoted one; `rendered` does not mean unsupported — the quote is still the
evidence, and `checks.Q15_rendered_text` records the difference.

## 8. `evidence_grade`

`evidence.bind` starts at `A` and applies these tests in order; the first downgrade wins, and a later
test can downgrade further only from `A`/`B`.

| grade | exact condition | meaning |
|-|-|-|
| `A` | subject span (or an antecedent inside the same sentence), predicate span and object span all present; the window stays in one sentence; every number in `render` appears in the quote | minimal, single-sentence, all roles quoted |
| `B` | the object span is missing, **or** the subject needed an antecedent from another sentence or block (a second `antecedent` evidence item is added) | bound, but one role is outside the window or the subject is carried in |
| `C` | the evidence window spans more than one sentence | composite evidence; the claim crosses a sentence boundary |
| `D` | no subject span and no antecedent, no predicate span, or a number in the claim is absent from the quote | not publishable; `status` becomes `unbound` and the claim is kept out of the nanopublication set |

The no-object branch reads `pred.get("requires_object")`, which `decompose` never sets, so a missing
object yields `B`, not `D`. A grade is a statement about **the binding**, never about the science:
`A` does not mean true, `D` does not mean false — only that a required role or number is not in the
quoted span. Grades `A`–`C` enter the nanopublication set; `D` stays in `claims[]` and in
`quality.summary.unbound`.

## 9. `status`

| value | means | decided by |
|-|-|-|
| `bound` | the claim has evidence the verifier can re-read (grade ≠ `D`) | `evidence.bind` |
| `unbound` | a required role or number is missing from the evidence (grade `D`) | `evidence.bind` |
| `conflicted` | the same subject+relation+polarity+dataset+metric has another claim with a different numeric value in the same paper; both stay, `conflicts_with` lists the others | `evidence.merge_claims` |

`merge_claims` also forces `bound` on a kept claim that absorbed duplicates, and a conflict only ever
overwrites `bound`, never `unbound`. `conflicted` means the paper states two values for one
measurement context; it is not a verdict about which is right.

## 10. `provenance` and the remaining semantic flags

| field | values | means |
|-|-|-|
| `provenance` | `extractive-rule` | written by `evidence.bind` from a decomposed clause; the only value on a rule claim |
| | `model-anchored` | written by `merge_agent`; at least one resolvable quote and every number found in it; grade `B`, confidence `0.7` |
| | `model-unanchored` | `merge_agent` claim whose quotes did not resolve or whose numbers were unbacked; grade `D`, confidence `0.2` |
| `relation.negated` | bool | a `negative_cues` match, or a negator (`not`, `never`, `without`, `fails to`, `不`, `未`) in the 48 characters before the cue |
| `polarity` | `1` / `-1` | `-1` when negated, otherwise the relation's declared polarity (`refutes`, `failsOn` are `-1`) |
| `relation.mapped` | bool | whether a vocabulary entry matched; `false` only for the `fallback` entry (`relatedTo`), which `decompose` never matches, so rule claims are `true` |
| `relation.weak` | bool | the matched relation is `hasProperty` (a copula), which loses confidence and cannot carry `atomicity.single_predicate` alone |
| `attributed_to` | str or `null` | the author/work phrase behind a `prior_work` scope; `null` otherwise |
| `language` | `en` / `zh` | CJK characters present in the claim text (`model.has_cjk`) |
| `numbers[].core` | str | the numeric core with thousands separators removed; the form the verifier compares |

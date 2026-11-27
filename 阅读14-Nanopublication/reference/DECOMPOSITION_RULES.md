# Decomposition rules: from a sentence to N claims

`npub/decompose.py` owns this step. The contract is narrow on purpose: a draft is
only produced when a **predicate**, a **subject span** and an **object span** can
all be located in the clause; everything else is recorded as skipped and reported
in `skipped_sentences`. Nothing is inferred from world knowledge.

## 1. Mask first, keep every offset

`mask_asides(text)` replaces citation markers (`[12]`, `[3, 4]`) and
parentheticals (`(Wu et al., 2016)`) with spaces of the same length. Offsets do
not move, so a span taken from the masked text still indexes the original block,
and a quote taken from the original text still contains the citation. The asides
are kept: a citation immediately after the subject is evidence of *prior work*
scope, and a parenthetical may hold a number.

Citation masking is why a claim can look odd in `render` (`The fine-tuning
approach, such as the Generative Pre-trained Transformer , introduces …`) while
its `text` and `quote` are the untouched sentence.

## 2. Clause splitting

`split_clauses` recurses (depth ≤ 3) over this ordered list; the first connector
that passes the test splits the sentence, and both halves are split again.

| Connector | Kind | Right-hand side keeps the words? | Why |
|-|-|-|-|
| `;` | semicolon | no | two independent clauses by definition |
| `, and / but / while / whereas / yet / although / though / so / thus / therefore / hence` | conj | no | coordination; both sides need their own verb |
| `, which … / , who …` | relative | yes | `which` is the right clause's subject |
| ` that <verb> …` (is/are/include/contain/has/use/require/allow/consist/improve/reduce/increase/achieve/outperform/enable/cause/lead/provide/define/reach/obtain) | relative_that | yes | restrictive relative with its own predicate |
| `, resulting in / leading to / improving / reducing / increasing / achieving / gaining / lowering / boosting / surpassing / exceeding / cutting / saving / dispensing with / replacing / removing / enabling / allowing / making / using / requiring / needing / offering / suggesting / indicating / demonstrating / showing / implying` | result | yes | participial result clause: the gerund is its predicate |
| ` — `, ` – ` | emdash | no | apposition or aside |
| ` we performed / used / trained / evaluated / tested / finessed / ran / did / observe / find / show / compare …` | new-subject | yes | the author's own action starts a new clause |
| `；` `，+但/而/然而/同时/此外/因此/从而/并且/且/并/却/还/也/其中/这表明/这说明/比` | cj-conj | yes for 比 | Chinese has no spaces; these are the clause boundaries |

**The split test:** the left side must contain a predicate, and the right side
must contain one (except `result`, where the leading gerund *is* the predicate).
That single rule is what keeps "recurrent and convolutional models" as one
object instead of cutting every `and`.

## 3. Predicate selection

`relations.match_relation(text, start, end)` returns the **leftmost** cue in the
clause:

* longest cues first, so `trained on` beats `trained`;
* a hyphen is part of a word, so `trained` does not fire inside `pre-trained`;
* a Chinese cue followed by a noun suffix does not fire (`编码` inside `编码器`);
* a weak copula (`is`, `are`) immediately before a stronger cue is **absorbed**
  by it (`is better than` → `outperforms`); a copula that stands alone becomes
  `hasProperty` with `weak: true`;
* `hasSetting` / `hasCondition` are qualifier-only (`"predicate": false`) and are
  never chosen as a verb;
* a negation cue within 48 characters before the verb (`not`, `n't`, `never`,
  `fail to`, `不`, `未`, `没有`, `无法`) flips the polarity;
* a **passive whose participle is unknown** becomes `undergoes` with the
  participle as cue (`Sentences were encoded …`) rather than being mapped to a
  wrong relation.

### Reporting verbs

`reports`, `present`, `propose`, `show`, `demonstrate`, `find` are **scope
markers**, not the claim's predicate, when they have a complement:

* `we show that X improves Y` → the claim is `X improves Y`, and
  `claim.attribution = {verb: "show", reported_by: "this work"}`;
* `experiments show X to be superior` → subject `X`, predicate `be`, object
  `superior`;
* `Smith et al. (2020) show that X reduces Y` → the same decomposition, with
  `scope: prior_work` and `attributed_to: "Smith et al. (2020)"`.

## 4. Roles

**Subject** (`extract_subject`) — the text between the clause start and the
predicate, after peeling, in order:

1. leading adverbs (`However,`, `Moreover,`, `Interestingly,` …);
2. a leading coordinating conjunction (`and`, `but`, `while` …);
3. a frame phrase (`In this paper`, `In this work`, `In this section`);
4. a purpose clause (`To evaluate …`, `In order to …`) — no comma required;
5. a leading subordinate or prepositional phrase (`Although … ,`, `For
   English-French,`, `On the WMT 2014 … task,`).

Each peeled piece becomes a `condition` or `context` qualifier with its span.
What remains is the subject; a subject longer than 14 words is flagged
(`Q7_subject_confusion`) because it usually swallowed the predicate.

**First person** — `we`, `our`, `us`, `i`, `本文`, `我们`, `本研究`, `本工作`,
`本论文` → label `this work`; a possessive with a noun keeps the noun:
`our big model` → `this work's big model`, so base and big models stay distinct
subjects instead of merging into one and producing false conflicts.

**Pronouns and demonstratives** — `it/this/these/those/they/such/which/who/that`
resolve to the nearest previous subject, or — for a relative clause — to the
previous **object**; a demonstrative (`such attention mechanisms`, `these models`)
resolves only if its head tokens appear in the candidate. The resolution is
recorded as `subject.resolution` and the antecedent span is kept as a second
evidence item. If nothing can be resolved, the clause is **dropped**, not
published with a pronoun subject.

**Object** (`extract_object`) — the text after the predicate, with trailing
prepositional phrases peeled into qualifiers, right to left, up to four times:

| Preposition | Qualifier kind |
|-|-|
| `than`, `compared to/with`, `relative to`, `versus`, `vs`, `against`, `over` | `baseline` |
| `when`, `if`, `unless`, `only if`, `provided that`, `given`, `after`, `before`, `during`, `under` | `condition` |
| `on`, `over`, `for`, `across`, `among` | `dataset_or_metric` |
| `by`, `with` + a number | `quantity` |
| `by`, `with` without a number | `setting` |
| `using` | `method` |
| anything else | `context` |

Two guards: the peel stops when the remaining object would end in a preposition
or a dangling participle (`based`, `due`, `compared`, `rather`, `such`,
`solely`, …), and a leading preposition that belongs to the verb is stripped and
recorded (`improves over X` → object `X`, baseline `over`). A label that starts
with an auxiliary (`is caused`) is not an object: the object is empty and the
claim is graded down.

**Object typing** — a label that is a number plus a unit becomes `quantity` with
`value`/`unit`; a number next to a metric token (`a BLEU score of 41.8`) becomes
a quantity with that metric; otherwise `relations.type_of` classifies it as
`metric` / `dataset` / `method` / `entity` / `text`.

## 5. Qualifiers from the whole sentence

`mine_qualifiers` adds what the clause-level peel misses: known datasets and
metrics (`WMT 2014`, `BLEU`, `F1`, `准确率`), settings
(`learning rate 0.0007`, `batch size 256`), quantities (`by 1.4 BLEU`, `over 2
BLEU`), baselines (`than the Transformer baseline`), conditions
(`in the low-resource setting`). Subsumed values are dropped (`WMT` when
`WMT 2014` is present). Each qualifier keeps its span, and `in_evidence` says
whether the claim's evidence window covers it.

## 6. Scope

`_scope_of` decides whose claim it is, and the answer is recorded, never assumed:

| Evidence | Scope |
|-|-|
| first-person subject | `this_work` |
| `Author et al. (2020) show …` at the start | `prior_work`, with `attributed_to` |
| `Previous work`, `prior studies` | `prior_work` |
| a citation immediately after the clause start | `prior_work` |
| `It is well known`, `commonly`, `generally` | `common_knowledge` |
| nothing, but the section is results/method/abstract/conclusion | `this_work` (`scope_source: section-role`) |
| nothing in introduction/related work | `unclear` (`Q14_scope_unclear`) |

## 7. Verbatim or rendered

`evidence.bind` decides the claim text:

* **verbatim** — the window contains the subject mention (or its antecedent is
  inside it), the predicate and the object: `text` is the quote, `text_mode:
  "verbatim"`;
* **rendered** — the clause had an elided subject or a demonstrative: `text` is
  `subject + predicate surface + object`, `text_mode: "rendered"`, and the quote
  stays in `evidence[0].quote`.

Rendering is a convenience, not a source: a rendered claim still has to pass
`Q4_number_unbacked` against its quote. The renderer applies third-person
agreement for `this work` (`train` → `trains`, `trained` → `trains`) and never
double-negates.

## 8. Known failures

These shapes are real; each is handled by being *reported*, not by being fixed by
guessing:

1. **Mid-clause block split.** A PDF block that starts mid-sentence has no
   subject of its own; the antecedent is carried across blocks in the same
   section, and if there is none the clause is dropped.
2. **Long noun phrases with a relative clause.** `the model that achieves X on Y`
   may produce one claim with a nested relative; `Q1_compound_claim` flags it and
   the claim is kept out of the nanopublication set.
3. **A reporting verb without a complement marker.** `Experiments on two tasks
   show these models to be superior` is handled; `… show better results` is not,
   and becomes a `reports` claim with a long object.
4. **Tables and figures.** A number that only exists in a table cell is not
   quoted; `uncertainty` says so. `Table 2 shows …` becomes a claim whose subject
   is the artifact and is flagged `Q7_subject_confusion` (warn).
5. **Nested parentheses and footnotes.** Masking blanks them; a footnote marker
   glued to a word (`4To illustrate`, `• GPT`) is stripped, but a footnote whose
   text continues the sentence will produce a fragment.
6. **Chinese without punctuation.** Chinese relies on `，`/`；` and a verb list;
   a run-on sentence with neither produces one long clause.
7. **Nominalisations as predicates.** `improvement` is not a predicate (it is
   skipped in the atomicity test) but a clause whose only verb is nominalised
   (`there is an improvement in …`) falls back to `hasProperty`.
8. **Unknown verbs.** `leverages`, `frobnicates` produce no claim at all when no
   cue and no passive construction matches; the sentence appears in
   `skipped_sentences` with the reason.

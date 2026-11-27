# The controlled relation vocabulary

The predicate of every claim is one of the relation ids below. The table is data,
not code: it lives in `config/relations.json` and `scripts/npub/relations.py`
only loads it, indexes the cues and answers two questions — *which relation does
this verb phrase express* and *which IRI names it*.

## Design

1. **Data-driven.** Adding a relation or a phrase is an edit to
   `config/relations.json`; no Python changes. `probe` reports the counts
   (`relations`, `cues`).
2. **Longest cue first.** The index is sorted by cue length, so `trained on`
   beats `trained` and `is associated with` beats `is`.
3. **A hyphen is part of a word.** `trained` does not fire inside `pre-trained`,
   and a Chinese cue does not fire inside a noun compound (`编码` inside `编码器`).
4. **Leftmost predicate wins.** The main verb is the first cue in the clause, not
   the first entry in the file.
5. **Copula absorption.** A weak copula immediately before a stronger cue belongs
   to that cue: `is better than` → `outperforms`, `is composed of` → `consistsOf`.
   A weak copula that stands alone stays a `hasProperty` claim and is marked
   `weak: true` on the claim.
6. **Qualifier-only entries.** `hasSetting` and `hasCondition` carry
   `"predicate": false`: "learning rate" names a setup, it is not the verb of a
   sentence. They are mined as qualifiers and never chosen as a predicate.
7. **Two synthetic relations.** `undergoes` is minted for an English passive whose
   participle is outside the cue list (`Sentences were encoded …`), and
   `relatedTo` is the fallback when nothing matches. A `relatedTo` claim has
   `relation.mapped: false` and raises `Q5_relation_unmapped`; it is kept, because
   dropping it would hide a fact the paper states.
8. **Polarity.** The chosen relation carries a `polarity`; a negation cue within
   48 characters before the verb (`not`, `n't`, `never`, `fail to`, `不`, `未`,
   `没有`, `无法`) flips it. A `negative_cue` match ("worse than") picks the
   mirror relation and sets `polarity: -1`.

## IRI policy

| Tier | When | Example |
|-|-|-|
| standard ontology term | one exists and is verifiable | `cito:usesMethodIn`, `cito:usesDataFrom`, `cito:supports`, `cito:disputes`, `cito:extends`, `rdf:type`, `skos:definition` |
| minted local term | no standard predicate exists for the relation | `urn:npc:vocab:outperforms`, `…:improves`, `…:causes`, `…:achieves` |

The minted terms are honest: `urn:npc:vocab:` is this skill's own namespace,
documented here term by term. The alternative — bending an unrelated ontology
term such as `cito:cites` into "outperforms" — would produce a document that looks
standard and says something false. CiTO types the *citation*, not the finding;
`relation ontology` has no stable IRI for "A outperforms B on D" (its causal
module still says "add PURLs"). Every minted term is emitted together with
`npx:asSentence`, so a consumer that does not know `urn:npc:` can still read the
claim as a sentence.

## The relations

| id | IRI | kind | pol. | label (en / zh) | cues | negative cues |
|-|-|-|-|-|-|-|
| `outperforms` | `urn:npc:vocab:outperforms` | comparison | 1 | outperforms / 优于 | 23 | 8 |
| `improves` | `urn:npc:vocab:improves` | effect | 1 | improves / 提升 | 22 | 5 |
| `reduces` | `urn:npc:vocab:reduces` | effect | 1 | reduces / 降低 | 19 | 0 |
| `achieves` | `urn:npc:vocab:achieves` | measurement | 1 | achieves / 达到 | 29 | 0 |
| `hasValueOnMetric` | `urn:npc:vocab:hasValueOnMetric` | measurement | 1 | has value on metric / 在某指标上的取值 | 9 | 0 |
| `usesMethod` | `http://purl.org/spar/cito/usesMethodIn` | method | 1 | uses method / 采用方法 | 32 | 0 |
| `usesData` | `http://purl.org/spar/cito/usesDataFrom` | data | 1 | uses data / 使用数据 | 17 | 0 |
| `consistsOf` | `urn:npc:vocab:consistsOf` | composition | 1 | consists of / 由…组成 | 13 | 0 |
| `requires` | `urn:npc:vocab:requires` | constraint | 1 | requires / 需要 | 9 | 0 |
| `enables` | `urn:npc:vocab:enables` | capability | 1 | enables / 使能 | 13 | 0 |
| `causes` | `urn:npc:vocab:causes` | causal | 1 | causes / 导致 | 18 | 0 |
| `associatedWith` | `urn:npc:vocab:associatedWith` | association | 1 | is associated with / 与…相关 | 12 | 4 |
| `definedAs` | `http://www.w3.org/2004/02/skos/core#definition` | definition | 1 | is defined as / 定义为 | 13 | 0 |
| `isA` | `http://www.w3.org/1999/02/22-rdf-syntax-ns#type` | typing | 1 | is a / 是 | 9 | 2 |
| `hasProperty` | `urn:npc:vocab:hasProperty` | property | 1 | has property / 具有属性 | 16 | 3 |
| `reports` | `urn:npc:vocab:reports` | reporting | 1 | reports / 报告·表明 | 35 | 0 |
| `comparesTo` | `urn:npc:vocab:comparesTo` | comparison | 1 | is compared with / 与…比较 | 12 | 0 |
| `supports` | `http://purl.org/spar/cito/supports` | evidential | 1 | supports / 支持 | 11 | 0 |
| `refutes` | `http://purl.org/spar/cito/disputes` | evidential | -1 | disputes / 质疑 | 10 | 0 |
| `extends` | `http://purl.org/spar/cito/extends` | lineage | 1 | extends / 拓展 | 12 | 0 |
| `generalizesTo` | `urn:npc:vocab:generalizesTo` | transfer | 1 | generalizes to / 泛化到 | 11 | 3 |
| `failsOn` | `urn:npc:vocab:failsOn` | failure | -1 | fails on / 在…上失败 | 10 | 0 |
| `measuredWith` | `urn:npc:vocab:measuredWith` | measurement | 1 | is measured with / 以…度量 | 9 | 0 |
| `hasSetting` | `urn:npc:vocab:hasSetting` | setting | 1 | has setting / 超参数设置 | 19 | 0 |
| `hasCondition` | `urn:npc:vocab:hasCondition` | condition | 1 | holds under condition / 在条件下成立 | 12 | 0 |
| `performs` | `urn:npc:vocab:performs` | action | 1 | performs / 执行操作 | 37 | 0 |
| `costs` | `urn:npc:vocab:costs` | resource | 1 | costs / 耗费 | 9 | 0 |
| `undergoes` | `urn:npc:vocab:undergoes` | action | 1 | undergoes / 经历（被动动作） | 0 | 0 |
| `relatedTo` | `urn:npc:vocab:relatedTo` | generic | 1 | is related to / 与…有关 | 0 | 0 |

`hasSetting`, `hasCondition` and `relatedTo` never fire as a main predicate of a
claim except in the fallback case; `undergoes` only comes from a passive
construction.

## When each relation fires, in one line

* `outperforms` — `X surpasses/beats/exceeds Y`, `X is better than Y`, `X improves
  over Y`; the `negative_cues` (`worse than`, `underperforms`, `below`) produce a
  claim with `polarity: -1`.
* `improves` / `reduces` — a change in a metric or quantity (`improves BLEU`,
  `reduces training time`, `提升 1.4 BLEU`); the amount usually lands in the
  `quantity` qualifier, not in the object.
* `achieves` / `hasValueOnMetric` — a reported value (`achieves 27.1 BLEU`,
  `达到 27.1 BLEU`, `score of 41.8`), object typed `quantity` with value + unit.
* `usesMethod` / `usesData` — instrumentation and data (`uses the Adam optimizer`,
  `trained on WMT 2014`, `在 WMT 2014 上训练`).
* `consistsOf`, `requires`, `enables`, `causes`, `associatedWith` — composition,
  constraints, capability, causal and correlational statements.
* `definedAs`, `isA`, `hasProperty` — definitions, typing and copular properties;
  `hasProperty` is marked `weak` and costs confidence.
* `reports` — reporting and proposal verbs (`we show`, `we propose`, `reports`,
  表明, 提出). When the verb has a complement (`show that X …`, `show X to be Y`),
  the complement is decomposed instead and the reporting verb becomes the
  claim's `attribution`, not its predicate.
* `comparesTo`, `supports`, `refutes`, `extends`, `generalizesTo`, `failsOn` —
  comparison, evidence for/against, lineage, transfer and failure.
* `measuredWith` — the metric itself (`measured in BLEU`).
* `performs` — experimental actions (`splits`, `tokenizes`, `filters`, `encoded`).
* `costs` — resource cost (`costs 3.5 days`, `spent 12 hours`).

## Add a relation or a cue in four steps

1. Add an object to `relations[]` in `config/relations.json`:
   `{"id", "iri", "label", "label_zh", "kind", "polarity", "cues": [...],
   "negative_cues": [...], "requires_object": true}`. Use an existing standard IRI
   if one exists, otherwise mint `urn:npc:vocab:<id>`.
2. If the new term is a setup or a condition rather than a verb, add
   `"predicate": false, "qualifier_only": true`.
3. Run `python3 scripts/nanopub.py selftest --out /tmp/st` (78 invariants) and
   `python3 examples/benchmark/run_benchmark.py --out /tmp/bm`.
4. If a benchmark label changed relation id, check whether the label or the cue
   order is wrong — a deliberate re-mapping (like `improves over` → `outperforms`)
   belongs in the label's accepted set.

`probe` prints the current counts so a reviewer can see the vocabulary actually
loaded.

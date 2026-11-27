# Field dictionary

The vocabulary the notes are built from. Two things are fixed on purpose:

* **the card fields**, so two papers from the same field can be put side by side
  (`compare`) without a translation step;
* **the four section slots**, so every section answers the same questions
  (what is it for, how, what came out, what does it conclude), with three
  optional slots for the moves where they exist.

Everything else (`role`, `confidence`, `kind`) is a qualifier on a fixed field,
not a new field.

## 1. Paper card fields

| id | Label | What belongs there | Where it is looked for | Type |
|-|-|-|-|-|
| `research_question` | 研究问题 / 目标 | the question the paper answers, in the paper's own framing | abstract → introduction | one line |
| `gap` | 前人不足 / 动机 | what was missing, hard, or wrong before | introduction, related work | one line |
| `contributions` | 主要贡献 | what the paper claims to add | introduction, abstract, conclusion | up to 3 |
| `data` | 数据 / 实验对象 | datasets, corpora, languages, sizes, splits | experiments, method, results | up to 3 + entities |
| `method` | 方法 / 模型 | the approach and its components | method, abstract, introduction | one line |
| `conditions` | 成立条件 / 前提 | what has to hold for the findings to hold: assumptions, hyper-parameters, hardware, scope | method, experiments, results, limitations | up to 3 |
| `findings` | 主要发现 | the results, numbers kept verbatim | results, abstract, conclusion | up to 3 + entities |
| `conclusion` | 结论 | what the authors conclude | conclusion, discussion | one line |
| `limitations` | 局限 | limitations the authors state | limitations, discussion, conclusion | up to 3 |
| `future_work` | 后续工作 | planned work | conclusion, limitations | up to 3 |
| `baselines` | 对照 / 基线 | what it is compared against | experiments, results | up to 3 |
| `reproducibility` | 可复现性 | code/data availability, artifact links | experiments, appendix, conclusion | up to 3 |

Field semantics that are easy to get wrong:

* **`conditions` is not `data`.** "We trained for 3.5 days on 8 GPUs" is a
  condition of the BLEU number, not a dataset. So is "on English–German only".
* **`gap` is not `limitations`.** The gap is what the literature lacked before
  the paper; a limitation is what the paper itself does not do.
* **`contributions` is not `findings`.** "We propose X" is a contribution; "X
  reaches 28.4 BLEU" is a finding.

Status values:

| status | Meaning |
|-|-|
| `supported` | at least one claim with evidence whose cue stack was strong |
| `weak` | the evidence is positional (`role-default`) or a hedge field |
| `not_reported` | nothing found; `gap.where_to_look` says where a human should look |

## 2. Section slots

| slot | Question it answers | Label |
|-|-|-|
| `purpose` | why does this section exist / what problem does it take on | 研究目的 / 问题 |
| `method` | what was done here | 方法 / 做法 |
| `result` | what came out | 结果 / 发现 |
| `conclusion` | what the authors make of it | 结论 / 判断 |
| `conditions` | what has to hold | 成立条件 |
| `data` | on what material | 数据 / 实验对象 |
| `limitation` | what does not hold / is admitted | 局限 |
| `future_work` | what comes next | 后续工作 |

`confidence`:

| value | Meaning |
|-|-|
| `supported` | the sentence carries cues for this move (or the role implies it strongly) |
| `weak` | the sentence is a hedge, a caption, or was chosen by position |

`kind` (how the sentence was found):

| value | Meaning |
|-|-|
| `claim` | ordinary assertion |
| `number` | carries a metric and a number |
| `method`, `data`, `definition`, `contribution`, `limitation`, `future_work` | labelled by cue |
| `role-default` | no cue matched; chosen because the section's role promises the slot |
| `model` | written by the reading model |

## 3. Section roles

| role | Recognised from | Slots it is expected to answer |
|-|-|-|
| `front_matter` | title / authors / abstract before the first real heading | none (it is metadata) unless it holds the abstract |
| `abstract` | `Abstract`, `摘要` | purpose, method, result, conclusion |
| `introduction` | `Introduction`, `引言`, `绪论` | purpose, method, result, conclusion |
| `related_work` | `Related Work`, `Background`, `Preliminaries`, `相关工作` | purpose, method, result, conclusion |
| `method` | `Method`, `Approach`, `Model`, `Architecture`, `方法`, `模型` | purpose, method, conditions, result |
| `experiments` | `Experiment`, `Setup`, `Data`, `Training`, `实验设置` | purpose, data, method, result |
| `results` | `Results`, `Evaluation`, `Ablation`, `Analysis`, `结果`, `消融` | purpose, result, conclusion, conditions |
| `discussion` | `Discussion`, `Why …`, `讨论` | result, conclusion, conditions |
| `limitations` | `Limitations`, `局限` | limitation, conditions, future work |
| `conclusion` | `Conclusion`, `结论`, `总结` | result, conclusion, future work |
| `appendix` | `Appendix`, `Supplement`, or `A. …` after the references | any |
| `back_matter` | `References`, `Acknowledgements`, `参考文献` | none — excluded from the notes |

`role_source` says how the role was decided: `heading` (the title says it),
`content` (body cues), `parent` (inherited from the enclosing section — "3.2
Scaling" inside "3 Method" is still method), `structural` (front matter,
appendix), `default` (nothing matched; the gap is recorded).

## 4. Knowledge point types

| type | Example | How it is found |
|-|-|-|
| `abbreviation` | `MLM ← masked language model` | `Full Name (ABC)`, `ABC (Full Name)`, `（以下简称…）` |
| `concept` | `reading anchor = a page number + a block identifier` | `we define X as Y`, `X refers to Y`, `X 是指 Y` |
| `dataset` | `WMT 2014`, `SQuAD v2.0` | a curated list plus `X dataset/corpus/benchmark` |
| `metric` | `BLEU`, `F1`, `mIoU` | curated list |
| `method` | `Transformer`, `BERT` | `we propose/present/introduce X`, `called X` |
| `variable` | `pos`, `d_k` | `where x is …` after a formula |

Rules that keep the list usable:

* one entry per term after normalisation (case, punctuation, plural);
  `aliases` and `abbreviation` hold the variants, so a search for any of them
  finds the same entry;
* the first definition is kept; a second, different definition becomes
  `conflicts[]` and the entry's `status` becomes `conflict`;
* a term with no definition survives only if it is a dataset, a metric or an
  abbreviation — an undefined adjective is not a knowledge point.

## 5. Anchor identifiers

Two forms appear in the artefacts:

* **block id** — `p<page>_b<k>`, stable for a given PDF. Used in `quotes` when
  writing and in `[p3·p3_b7]` tags in `notes.md`.
* **anchor id** — `<block id>#<char start>`, e.g. `p3_b7#412`, identifying one
  sentence inside its block. Used as `candidate_ids` and in `evidence.jsonl`.

See `ANCHORS.md` for what is checked.

## 6. Gap kinds

| kind | Meaning |
|-|-|
| `card_field` | a card field has no evidence |
| `section_role` | a section's role could not be decided |
| `section_slot` | a section had no sentence for one of its expected slots |
| `knowledge_points` | nothing matched the definition/abbreviation/entity patterns |
| `conflict` | the same term is defined twice, differently |
| `input` | no document was found |
| `agent` | the reading model reported a gap itself |

`machine_can_judge` says whether a second run of the tool could resolve the gap
(`true`) or whether a human has to read the page (`false`).

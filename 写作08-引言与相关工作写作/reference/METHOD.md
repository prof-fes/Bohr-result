# METHOD — what makes a background, a group, a gap and a contribution acceptable

This file is the writing standard the code implements. If a sentence in the output
cannot be justified by one of the rules below, it should not be in the output.

## 1. 研究背景 / research background

**Acceptable:** a sentence that names a *constraint* and whose content comes from the
paper itself.

* the constraint is concrete: quadratic attention cost, memory per device, annotation
  volume, inference latency, domain shift, licence of the data, scope of a benchmark;
* the sentence carries a citation where it describes what *others* concluded, and no
  citation where it describes the paper's own premises;
* the last sentence of the background hands over to the gap: it names the specific
  unsolved problem, not "there is still room for improvement".

**Rejected by the verifier (`V13`):**

| Pattern | Why |
|-|-|
| "In recent years, X has attracted increasing attention" | says nothing about *what is hard* |
| "plays an important role", "is of great importance" | importance adjectives stand in for an argument |
| "随着……的快速发展", "受到广泛关注", "具有重要意义", "已成为研究热点" | the same, in Chinese |
| "近年来，随着深度学习的发展" | the field is named, the problem is not |

The background is allowed to be short. Two specific sentences with citations are worth
more than six that could open any paper in the field.

## 2. 相关工作 / related work

**Acceptable:** one paragraph per group; the paragraph says what the group *shares*,
what one or two members *differ on*, and what the group *cannot do*.

* every paragraph compares at least two works (`V15`) and contains a comparative move
  (`V16`): a difference in data, in method family, in what is reported, or in scope;
* works inside a paragraph are ordered by the argument, not by year;
* each claim about a work comes from the sentence in the source paper that cites it —
  the paper's own characterisation is the most faithful available, and it is reused
  with its span rather than paraphrased into something slightly stronger;
* a work that cannot be characterised (no surviving citation marker, no usable
  sentence) is described by its own title, and that is marked `origin: composed`.

**Rejected:** one paragraph per paper; three consecutive sentences of the form
"A proposed X. B proposed Y. C proposed Z."; a paragraph that summarises the title and
calls it a comparison; a claim that two works agree when the source never said so.

## 3. 研究空白 / research gap

**Acceptable:** derivable from the cited work, with the derivation recorded.

Three accepted derivations, strongest first:

1. **shared limitation** — the paper writes one sentence about at least two of its
   cited works that carries a limitation cue ("however", "only", "limited to",
   "requires", "cannot", "然而", "仅", "受限于"). That sentence is quoted as evidence.
2. **uncovered setting** — a problem setting the paper targets (efficiency,
   long context, low resource, robustness, generalisation …) that none of the cited
   works in a group covers.
3. **conflicting results** — two works reporting opposite directions on the same metric
   and dataset.

Each gap records `works`, `quotes`, `shared.detail` and — if one exists — the bound
claim that answers it. A gap with no answer stays in the output marked `open`; the
prose must not describe it as solved.

**Rejected:** "however, existing methods have limitations" without a citation; a gap
that only restates the paper's own abstract; a gap asserted against a strawman
("no one has studied X") unless the uncovered-setting derivation actually fires.

## 4. 贡献 / contributions

**Acceptable:** each item traceable to a figure, table, metric, experiment or section,
and no wider than the source.

* if the paper enumerates its own contributions, that list is used **verbatim**: the
  author already compressed it, so the skill compresses nothing. Only a leading
  discourse marker is stripped and the first letter is capitalised;
* otherwise, contribution sentences are selected by cue ("we propose / we introduce /
  we show / 本文提出 / 主要贡献") and compressed to at most 260 characters by cutting at
  a clause boundary — never by paraphrase;
* every item carries `evidence` in the ledger; an item without evidence is excluded
  from the list and reported in `uncertainty.json` as `unbound-claim`;
* an over-claim surface ("first", "state of the art", "首个", "最优") that the source
  sentence did not contain is removed, and the removal is logged in the claim's notes.

**Rejected:** a contribution that restates the abstract; three contributions that all
say "we propose a framework"; a contribution whose scope is wider than the experiment
that supports it.

## 5. What is never done

| Never | Because |
|-|-|
| invent a number, dataset or comparison | `V12`: every number in the prose must exist in the number ledger |
| cite an entry that is not in the reference list | `V05`: every marker must resolve |
| quote without the source being reachable | `V11`: quotations are re-found verbatim in the source text |
| attribute a sentence to a work the source did not cite there | `works._numeric_confidence`: unverified mappings drop to paragraph scope |
| print an internal id (`W03`, `GAP2`) in the paper-ready text | `V14` |
| let a claim stand without a citation where one is required | `V06` |
| repeat a sentence in two places | `V24` |

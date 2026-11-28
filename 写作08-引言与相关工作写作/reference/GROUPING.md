# GROUPING — the comparison axes, and how to extend them

"分组而不是罗列" is a claim a reviewer can check, so the grouping is data-driven and
reported: `groups.json` names the axis, the members, what they share, what they differ
on, and — when the source states one — the limitation they share.

## Where the axis comes from

The strongest signal is the **source's own taxonomy**:

1. **the paper's own Related Work subsections** (`2.1 Efficient attention`,
   `2.2 Retrieval-augmented summarisation`). These are the author's grouping, already
   accepted by the field, and reusing them keeps the rewrite faithful. Each subsection
   becomes a group with `axis: source`, and its heading (number stripped) becomes the
   group label.
2. **method family** named in the sentence that cites each work (`axis: method`). Used
   when there are fewer than two subsections or a subsection yields fewer than two
   works.
3. **problem setting**, only as the label for the residual group.

A cluster of one is not a group: one work cannot be compared. It is folded into the
nearest group (by method-family overlap and label words), and the fold is recorded in
that group's `notes`. What cannot be folded at all lands in a residual group whose
`notes` say so.

## The method families (`cues.METHOD_FAMILIES`)

| group label (en) | 中文标签 | trigger words (excerpt) |
|---|---|---|
| recurrent | 循环神经网络方法 | recurrent, RNN, LSTM, GRU, seq2seq, encoder-decoder, 循环, 序列到序列 |
| convolutional | 卷积方法 | convolution, CNN, kernel, receptive field, 卷积, 感受野 |
| attention | 注意力机制方法 | attention, self-attention, transformer, 注意力, 自注意力 |
| graph | 图神经网络方法 | graph neural, GNN, message passing, 图神经, 图卷积 |
| retrieval | 检索式方法 | retrieve, nearest neighbour, index, 检索, 近邻 |
| generative | 生成式方法 | generative, generation, decoder, language model, 生成, 解码 |
| contrastive | 对比学习方法 | contrastive, siamese, triplet, 对比学习, 三元组 |
| probabilistic | 概率建模方法 | bayesian, variational, gaussian process, 贝叶斯, 变分 |
| reinforcement | 强化学习方法 | reinforcement, policy gradient, reward, 强化学习 |
| optimisation-based | 优化方法 | optimis/optimiz, gradient descent, lagrangian, 优化, 拉格朗日 |
| rule-based | 规则与模板方法 | rule-based, heuristic, template, hand-crafted, 规则, 启发式 |
| classical-statistics | 统计学习方法 | regression, SVM, random forest, 回归, 随机森林 |
| transfer | 预训练与迁移方法 | fine-tune, pre-train, transfer learning, adapter, 预训练, 微调 |

Families are counted, not first-matched: a work joins the family its own text names
most often. This matters for titles like "Attention is all you need for recurrent
sequence labelling", where the count is a better read than the first hit.

## The other axes

**Problem families** (`cues.PROBLEM_FAMILIES`) — efficiency, long-context, low-resource,
robustness, interpretability, generalisation, multimodal, structure, training-stability.
Used for the `problem` column of the matrix and for the uncovered-setting derivation.

**Data families** (`cues.DATA_FAMILIES`) and `sections.DATASET_RE` — translation,
language-understanding, image-classification, detection-segmentation,
retrieval-ranking, question-answering, generation-quality, parsing; plus named datasets
(WMT, GLUE, SQuAD, ImageNet, GovReport, …). Used for the `data` column and for the
"these works are measured on different data" comparison.

**Limitation kinds** (`axes.LIMITATION_KINDS`) — data-scale, compute, latency,
generalisation, robustness, scope, interpretability, long-context. A limitation kind
shared by two or more works in a group is what produces a `shared_limitation` gap.

## Extending the lexicons

All of the above are data in `scripts/introlib/cues.py` (and the two tables in
`axes.py`). To add a family:

```python
# cues.py
METHOD_FAMILIES = [
    ...,
    ("state-space", ["state space", "s4", "mamba", "selective scan", "状态空间"]),
]
# and its label, so the prose can name it
GROUP_LABEL_EN["state-space"] = "state-space approaches"
GROUP_LABEL_ZH["state-space"] = "状态空间方法"
```

Rules that keep an extension honest:

* a trigger must be a **phrase or a bounded word**, never a fuzzy stem — a false
  positive here becomes a false statement about which line a paper belongs to;
* add the label to **both** languages, otherwise the group prints its internal key;
* Chinese patterns are matched by substring and English ones by regex, so a Chinese
  trigger needs no `\b`;
* after editing, run `selftest` and one real case: a new family that swallows an
  existing one shows up immediately as a group that lost its members.

## What the matrix is for

`related_work_matrix.md` / `.csv` is the same comparison the prose makes, in table form:
one row per work, columns `problem`, `method`, `data`, `result`, `limits`, and for each
cell the block id it came from. `未报告 / not reported` is a legitimate value — it is
the "取舍" a reader is looking for, and it is also the honest answer when the paper
never says.

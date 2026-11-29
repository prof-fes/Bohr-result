# Bilingual edition · 双语对照

- source: `paper.md` (md, ? page(s), 869 characters)
- target language: `zh`
- status: **ok**
- enforced glossary terms: 3 (full table in `glossary.csv`)

> Every paragraph keeps its id, page and section. `EN` is verbatim from the
> extracted source; `ZH` is the supplied translation. Untranslated paragraphs
> are marked **待译** on purpose - nothing is filled in silently.


## Front matter

### P0001 · title

**EN** Sparse Routing for Efficient Neural Machine Translation

**ZH** 稀疏路由：面向高效神经机器翻译


## Abstract

### P0002 · heading

**EN** Abstract

**ZH** 摘要

### P0003 · body

**EN** Sparse mixture routing reduces the compute per token by activating only 2 of 16 experts. On the WMT 2014 English-to-German task we report 27.4 BLEU, which is 1.2 BLEU above the dense baseline [12]. However, we do not observe gains on the low-resource pair [3, 5], where the router collapses to a single expert.

**ZH** 稀疏混合路由通过仅激活 16 个专家中的 2 个来降低每个词元的计算量。在 WMT 2014 英德翻译任务上，我们报告 27.4 BLEU，比稠密基线高 1.2 BLEU [12]。然而，我们没有在低资源语言对 [3, 5] 上观察到收益，此时路由器退化为单个专家。


## 1 Introduction

### P0004 · heading

**EN** 1 Introduction

**ZH** 1 引言

### P0005 · body

**EN** Scaling model capacity improves quality but increases latency. Mixture-of-experts (MoE) models decouple capacity from compute by routing each token to a subset of experts. Figure 2 shows the routing distribution for layer 3. Only 8% of tokens are dropped in our setup, unlike prior work [7] which dropped up to 25%.

**ZH** 扩大模型容量能提升质量，但会增加延迟。专家混合 模型通过将每个词元路由到一部分专家，使容量与计算量解耦。图 2 展示了第 3 层的路由分布。在我们的设置中只有 8% 的词元被丢弃，而有别于先前工作 [7] 最多丢弃 25%。


## 2 Method

### P0006 · heading

**EN** 2 Method

**ZH** 2 方法

### P0007 · body

**EN** We use top-2 gating with a load-balancing loss of 0.01. The hidden size is d_model = 1024 and the number of heads is h = 8. The gate computes softmax(W x), and we clamp the router logits to [-10, 10] to avoid overflow.

**ZH** 我们使用 top-2 门控，负载均衡损失为 0.01。隐藏维度为 d_model = 1024，注意力头数为 h = 8。门控计算 softmax(W x)，我们将路由 logits 截断到 [-10, 10] 以避免溢出。


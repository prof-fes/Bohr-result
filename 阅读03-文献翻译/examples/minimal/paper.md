# Sparse Routing for Efficient Neural Machine Translation

## Abstract

Sparse mixture routing reduces the compute per token by activating only 2 of 16
experts. On the WMT 2014 English-to-German task we report 27.4 BLEU, which is 1.2
BLEU above the dense baseline [12]. However, we do not observe gains on the
low-resource pair [3, 5], where the router collapses to a single expert.

## 1 Introduction

Scaling model capacity improves quality but increases latency. Mixture-of-experts
(MoE) models decouple capacity from compute by routing each token to a subset of
experts. Figure 2 shows the routing distribution for layer 3. Only 8% of tokens
are dropped in our setup, unlike prior work [7] which dropped up to 25%.

## 2 Method

We use top-2 gating with a load-balancing loss of 0.01. The hidden size is
d_model = 1024 and the number of heads is h = 8. The gate computes softmax(W x),
and we clamp the router logits to [-10, 10] to avoid overflow.

## References

[1] Vaswani et al. Attention is all you need. 2017.
[2] Shazeer et al. Outrageously large neural networks. 2017.

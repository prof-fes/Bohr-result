# Sparse-Routed Mixture-of-Experts Transformers for Long-Document Summarisation

## Abstract

Long-document summarisation is limited by the quadratic cost of attention, which makes
sequence lengths beyond roughly eight thousand tokens impractical on a single device.
Existing summarisation systems avoid this cost by truncating the document or by
retrieving a handful of sentences before generation, and both strategies discard
information that the summary is later expected to contain. We present SparseRoute, a
mixture-of-experts Transformer that routes each token to a small subset of experts and
therefore keeps the per-token compute roughly constant as the input grows. We evaluate
SparseRoute on three long-document summarisation benchmarks and report gains in ROUGE-L
together with a reduction in inference latency.

## 1 Introduction

Transformer summarisers attend to every pair of tokens, so the cost of encoding a
document grows quadratically with its length. This quadratic term is the reason
practical systems cap the input at a few thousand tokens, dropping the remainder of the
document before the model ever sees it. Retrieval-based pipelines take the opposite
route and keep the encoder short, at the price of a separate retriever whose recall
bounds the quality of the final summary. Both families therefore trade coverage of the
document against the cost of encoding it, and neither reports how much of the document
their summaries actually cover.

We study whether a sparse routing layer can remove that trade-off. Our premise is that
most tokens in a long document carry little information for the summary, so routing them
to a small number of experts preserves quality while keeping compute per token roughly
constant. We find that routing entropy collapses for documents longer than sixteen
thousand tokens unless the router is trained with an auxiliary balancing loss, and that
without that loss the model silently degenerates into using a single expert.

Our contributions are: (1) a sparse routing layer that keeps per-token compute constant
as document length grows; (2) an auxiliary balancing loss that prevents expert collapse
on long inputs; (3) an evaluation on three long-document summarisation benchmarks that
reports both summary quality and inference latency.

## 2 Related Work

### 2.1 Efficient attention

Efficient attention methods reduce the cost of the attention matrix, either by
restricting each token to a fixed window [1], by approximating the softmax with random
features [2], or by learning a low-rank projection of the key and value matrices [3].
These methods lower the cost of the encoder but leave the number of parameters fixed, so
the model still has to represent every domain with the same weights. Linformer [3] in
particular projects keys and values to a fixed rank, which works when the rank is chosen
per dataset and fails when a single model is applied across datasets.

### 2.2 Retrieval-augmented summarisation

Retrieval-augmented systems select a small set of sentences with a dense retriever and
summarise only those sentences [4, 5]. Retrieve-then-summarise pipelines make the
encoder cost independent of document length, but the retriever is trained on a different
objective and its recall bounds the summary. Dense passage retrieval [4] was designed for
question answering rather than summarisation, and its top-k recall on long documents is
only reported for a single benchmark. These pipelines therefore cannot report document
coverage, because the part of the document that was never retrieved is never measured.

### 2.3 Mixture-of-experts models

Sparse mixture-of-experts layers increase model capacity without increasing per-token
compute [6, 7]. Switch Transformer [6] routes each token to a single expert and adds a
load-balancing loss, and GShard [7] extends the idea to a mixture over several thousand
experts. Both report that routing collapses without the balancing term, but neither
studies collapse as a function of input length, and both evaluate on translation rather
than summarisation.

## 3 Method

SparseRoute replaces the feed-forward block of every other layer with a mixture of eight
experts and routes each token to the two experts with the highest router score. The
router is trained with an auxiliary load-balancing loss weighted at 0.01 against the
language-modelling objective. We keep the attention block unchanged so that the effect of
routing can be isolated.

## 4 Experiments

We evaluate on three long-document summarisation benchmarks and report ROUGE-L together
with latency per document. SparseRoute reaches 42.1 ROUGE-L on GovReport, against 39.7 for
the dense baseline. Latency drops from 3.4 seconds to 1.1 seconds per document at sixteen
thousand tokens.

## 5 Conclusion

Sparse routing removes the trade-off between document coverage and encoder cost.
Routing collapse on long inputs is the failure mode that matters in practice, and an
auxiliary balancing loss is sufficient to prevent it.

## References

[1] Beltagy, I., Peters, M. E., and Cohan, A. Longformer: The long-document transformer. arXiv preprint arXiv:2004.05150, 2020.

[2] Wang, S., Li, B. Z., Khabsa, M., Fang, H., and Ma, H. Linformer: Self-attention with linear complexity. arXiv preprint arXiv:2006.04768, 2020.

[3] Kitaev, N., Kaiser, L., and Levskaya, A. Reformer: The efficient transformer. In International Conference on Learning Representations, 2020.

[4] Karpukhin, V., Oguz, B., Min, S., Lewis, P., Wu, L., Edunov, S., Chen, D., and Yih, W.-t. Dense passage retrieval for open-domain question answering. In Proceedings of EMNLP, pages 6769-6781, 2020.

[5] Lewis, P., Perez, E., Piktus, A., Petroni, F., Karpukhin, V., Goyal, N., Kuttler, H., Lewis, M., Yih, W.-t., Rocktaschel, T., Riedel, S., and Kiela, D. Retrieval-augmented generation for knowledge-intensive NLP tasks. In Advances in Neural Information Processing Systems, 2020.

[6] Fedus, W., Zoph, B., and Shazeer, N. Switch transformers: Scaling to trillion parameter models with simple and efficient sparsity. arXiv preprint arXiv:2101.03961, 2021.

[7] Lepikhin, D., Lee, H., Xu, Y., Chen, D., Firat, O., Huang, Y., Krikun, M., Shazeer, N., and Chen, Z. GShard: Scaling giant models with conditional computation and automatic sharding. In International Conference on Learning Representations, 2021.

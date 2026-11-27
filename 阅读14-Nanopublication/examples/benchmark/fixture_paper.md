# Sparse Attention for Low-Resource Translation

## Abstract

We propose SparseFormer, a sequence-to-sequence model that replaces dense self-attention with a learned sparse attention pattern. SparseFormer achieves 27.1 BLEU on the WMT 2014 English-to-German translation task, improving over the Transformer baseline by 1.4 BLEU. The model uses 38% less memory than the Transformer at inference time. Experiments show that the learned sparse pattern transfers to English-to-French translation.

## 1 Introduction

Self-attention has become the standard building block of sequence models. Previous work has shown that attention weights can be pruned without large accuracy losses. Smith et al. (2020) show that sparse attention reduces training time by 20% on machine translation. In this paper we ask whether the sparsity pattern can be learned jointly with the translation objective.

## 2 Method

SparseFormer consists of six encoder layers and six decoder layers. Each layer uses a stride-2 sparse attention that attends to every second position and to a local window of 32 tokens. We train the model with the Adam optimizer and a learning rate of 0.0007. The model is trained on the WMT 2014 English-German dataset, which contains about 4.5 million sentence pairs. The sparse pattern is learned with a straight-through estimator.

## 3 Results

On the WMT 2014 English-to-German translation task, SparseFormer achieves 27.1 BLEU and the Transformer baseline achieves 25.7 BLEU. SparseFormer improves over the Transformer baseline by 1.4 BLEU on the same test set. The model achieves 24.9 BLEU on English-to-French translation, which is 0.6 BLEU below the dense baseline. Inference memory is reduced by 38% relative to the Transformer. Table 2 shows that removing the local window lowers BLEU by 2.3 points.

## 4 Discussion

The sparse pattern is learned within the first 5000 training steps. SparseFormer does not generalize to constituency parsing: the model fails to reach the baseline F1 score on the Penn Treebank. The memory reduction is caused by the smaller attention matrix.

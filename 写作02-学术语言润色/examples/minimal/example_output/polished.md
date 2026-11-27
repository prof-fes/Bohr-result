# Sparse Adaptation of Retrieval Models

## Abstract

Recent work has shown that sparse adaptation improves retrieval quality on low-resource collections (Chen et al., 2022). Our results may suggest that sparse adaptor tuning reduces the amount of labelled data needed, improving nDCG by 2.4 points over the dense baseline on the BEIR benchmark [14]. The gain is associated with a smaller adaptor rank, as shown in Fig. 2 and Table 1. The same pattern was observed on both low-resource collections we evaluated.

## Method

We adapt a dense retriever with a sparse adaptor, and train it for 3 epochs at a learning rate of 2e-5. The Sparse Adaptor Layer (SAL) is inserted after every second block. A sparse adaptor is a low-rank projection with a hard threshold. SAL keeps the top 5% of the activations. The Adapter Layer (SAL) is frozen during evaluation.

## Discussion

Sparse adaptation is a lot of work to tune, but the results are pretty clear. These data are consistent with earlier sparse adaptor reports. The approach always improves nDCG and never degrades latency.

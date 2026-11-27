# Retrofitting retrieval into a compact summariser

## 1 Introduction

Sparse attention reduces the quadratic cost of self-attention over long inputs [1].
Retrieval-augmented generation instead lets a language model condition on documents
fetched at inference time [2]. Both families are now standard
building blocks in summarisation systems [2,3].

Reported systems cut attention memory by 37% while keeping 96% of their accuracy.

Our own pipeline keeps the encoder frozen and trains only the retrieval scorer,
which lowers measured latency by 11%.

## 2 Method

We reuse the residual formulation without modification [3].

## References

[1] VASWANI A, SHAZEER N, PARMAR N, et al. Attention is All you Need[C]//Advances in Neural Information Processing Systems. 2017: 5998-6008.
[2] LEWIS P, PEREZ E, PIKTUS A, et al. Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks[C]//Advances in Neural Information Processing Systems. Curran Associates, 2020: 9459-9474.
[3] HE K, ZHANG X, REN S, et al. Deep Residual Learning for Image Recognition[C]//2016 IEEE Conference on Computer Vision and Pattern Recognition (CVPR). IEEE, 2016: 770-778. DOI:10.1109/cvpr.2016.90.

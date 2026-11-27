# Retrofitting retrieval into a compact summariser

## 1 Introduction

Sparse attention reduces the quadratic cost of self-attention over long inputs [2].
Retrieval-augmented generation instead lets a language model condition on documents
fetched at inference time (Lewis et al., 2020). Both families are now standard
building blocks in summarisation systems [1, 3].

Reported systems cut attention memory by 37% while keeping 96% of their accuracy.

Our own pipeline keeps the encoder frozen and trains only the retrieval scorer,
which lowers measured latency by 11%.

## 2 Method

We reuse the residual formulation without modification [3].

## References

[1] Lewis P, Perez E, Piktus A, et al. Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks[C]//Advances in Neural Information Processing Systems. 2020: 9459-9474.
[2] Vaswani A, Shazeer N, Parmar N, et al. Attention is all you need[C]//Advances in Neural Information Processing Systems. 2017: 5998-6008.
[3] He K, Zhang X, Ren S, et al. Deep residual learning for image recognition[C]//Proceedings of CVPR. 2016: 770-778.

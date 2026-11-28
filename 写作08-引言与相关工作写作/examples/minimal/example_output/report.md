# Introduction and related work: run report

| | |
|---|---|
| case | `md-fixture-01` |
| status | **ok** |
| language | en |
| citation style | ieee (from task text) |
| material | `paper.md` (text, 6317 chars) |
| sections | 11 (结构化) |
| reference entries | 7 |
| works / groups / gaps | 7 / 3 / 3 |
| drafted sentences | 33 (composed 20, reused 10, quoted 3) |
| contributions | 3 |

## How the four parts hang together
1. **Research background** -- taken from the paper's own statements of the constraint, each with its source block.
2. **Related work** -- 3 group(s) (Efficient attention, Retrieval-augmented summarisation, Mixture-of-experts models), compared on the same dimensions, each work described by the paper's own citing sentence.
3. **Research gap** -- derived from a repeated limitation, an uncovered setting or conflicting results, with the evidence quoted.
4. **Contributions** -- the paper's own contribution sentences, compressed and bound to a figure, table, metric or experiment.

## Contribution to evidence
| # | Contribution | Evidence | Kind | Source block |
|---|---|---|---|---|
| 1 | A sparse routing layer that keeps per-token compute constant as document length grows | 3 Method | section | d01:b0015 |
| 2 | An auxiliary balancing loss that prevents expert collapse on long inputs | 3 Method | section | d01:b0015 |
| 3 | An evaluation on three long-document summarisation benchmarks that reports both summary quality and inference  | 4 Experiments | section | d01:b0017 |

## Citation coverage
| Class | Works |
|---|---|
| recent | 7 |
| recurring | 4 |
| representative | 3 |

## References (7 entries, ieee)

- [1] I. Beltagy, M. E. Peters, Cohan, and A, "Longformer: The long-document transformer," arXiv preprint arXiv:2004.05150, 2020, 2020.
- [2] S. Wang, B. Z. Li, M. Khabsa, H. Fang, Ma, and H, "Linformer: Self-attention with linear complexity," arXiv preprint arXiv:2006.04768, 2020, 2020.
- [3] N. Kitaev, L. Kaiser, Levskaya, and A, "Reformer: The efficient transformer," In International Conference on Learning Representations, 2020, 2020.
- [4] V. Karpukhin et al., "Dense passage retrieval for open-domain question answering," in In Proceedings of EMNLP, , 2020, 2020, pp. 6769–6781.
- [5] P. Lewis et al., "Retrieval-augmented generation for knowledge-intensive NLP tasks," in In Advances in Neural Information Processing Systems, 2020, 2020.
- [6] W. Fedus, B. Zoph, Shazeer, and N, "Switch transformers: Scaling to trillion parameter models with simple and efficient sparsity," arXiv preprint arXiv:2101.03961, 2021, 2021.
- [7] D. Lepikhin et al., "GShard: Scaling giant models with conditional computation and automatic sharding," In International Conference on Learning Representations, 2021, 2021.

## Open questions for the author
- `draft-note` dropped a gap quote that was citation debris rather than a sentence: Retrieval-augmented systems select a small set of sentences 

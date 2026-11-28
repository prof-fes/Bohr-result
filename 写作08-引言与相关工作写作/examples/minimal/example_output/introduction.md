# 1 Introduction

## 1.1 Research background

Long-document summarisation is limited by the quadratic cost of attention, which makes sequence lengths beyond roughly eight thousand tokens impractical on a single device. Transformer summarisers attend to every pair of tokens, so the cost of encoding a document grows quadratically with its length.

Existing work falls into three lines of attack; the split follows method lines rather than publication order. One line of work is Efficient attention ([1]-[3]). One line of work is Retrieval-augmented summarisation ([4], [5]). One line of work is Mixture-of-experts models ([6], [7]).

## 1.2 Related work

The grouping above follows method lines rather than chronology: work inside one line shares a problem setting, while the lines part company on how the problem is modelled ([1], [2], [4]-[7]).

## 1.3 Research gap

Across these lines, the same limitation recurs: a restricted scope of application ([1]-[3]). To that end, the work reported here is aimed directly at this gap; the method and its evidence are set out in Section 1.4.

None of the existing work covers compute and memory efficiency, training stability ([4], [5]).

None of the existing work covers long-range dependency modelling, training stability ([6], [7]).

## 1.4 Contributions of this work

1. A sparse routing layer that keeps per-token compute constant as document length grows.
2. An auxiliary balancing loss that prevents expert collapse on long inputs.
3. An evaluation on three long-document summarisation benchmarks that reports both summary quality and inference latency.

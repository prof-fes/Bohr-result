# Research gap and its derivation

## The gap, as stated in the paper

Across these lines, the same limitation recurs: a restricted scope of application ([1]-[3]). To that end, the work reported here is aimed directly at this gap; the method and its evidence are set out in Section 1.4.

None of the existing work covers compute and memory efficiency, training stability ([4], [5]).

None of the existing work covers long-range dependency modelling, training stability ([6], [7]).

## Derivation and evidence

| Gap | Kind | Basis works | Shared limitation / uncovered | Evidence | Answered by | Status |
|---|---|---|---|---|---|---|
| GAP1 | shared limitation | W01, W02, W03 | a restricted scope of application | Efficient attention methods reduce the cost of the attention matrix, either by restricting / Efficient attention methods reduce the cost of the attention matrix, either by restricting | C009 | addressed |
| GAP2 | uncovered setting | W04, W05 | compute and memory efficiency, training stability | Dense passage retrieval [4] was designed for question answering rather than summarisation, / Retrieval-augmented systems select a small set of sentences with a dense retriever and sum | C005 | addressed |
| GAP3 | uncovered setting | W06, W07 | long-range dependency modelling, training stability | Switch Transformer [6] routes each token to a single expert and adds a load-balancing loss / Switch Transformer [6] routes each token to a single expert and adds a load-balancing loss | C009 | addressed |

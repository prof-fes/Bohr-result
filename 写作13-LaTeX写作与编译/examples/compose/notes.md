# Accuracy of the proposed reader

We compare the proposed reader with two baselines on the same held-out split
[@knuth1984]. The proposed model reaches 74.2 accuracy, 3.2 points above the
strongest baseline.

## Method

The reader is trained for ten epochs with a fixed seed.

- inputs are tokenised with the public vocabulary
- the encoder is frozen after epoch three
- all numbers are averaged over three seeds

## Results

| model | accuracy | delta |
|-------|----------|-------|
| majority | 61.4 | -12.8 |
| baseline | 71.0 | -3.2 |
| proposed | 74.2 | 0.0 |

The gain is consistent across seeds. A limitation is that the split is small,
so the confidence interval is wide.

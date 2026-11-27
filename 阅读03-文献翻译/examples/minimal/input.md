SYNTHETIC FIXTURE — generated for this example, not a scientific result.

# A Synthetic Document for the Translation Example

This file is written only so that the example can be run end to end. It is not a
paper, it reports no experiment, and nothing in it should be cited.

## 2 Method

The encoder maps each input sequence to a sequence of hidden states. We keep
N = 6 identical layers and report the same behaviour as prior work [12]; Figure 2
shows the layout that this description follows.

A decoder cannot attend to later positions, so the mask is applied before the
softmax. This restriction is what makes generation run from left to right.

## 3 Limits

We only test on this synthetic document, therefore the numbers above are
placeholders and must not be compared with any published benchmark.

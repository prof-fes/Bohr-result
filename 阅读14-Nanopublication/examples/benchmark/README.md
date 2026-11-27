# Benchmark: 20 claims + 5 questions on a synthetic paper

`fixture_paper.md` is a short paper written for this skill. It is synthetic on
purpose: every sentence is authored here, so the labels in `claims.jsonl` and
`questions.json` are ground truth that a reader can check by reading the source,
not a dump of the extractor's own output.

| File | Contents |
|-|-|
| `fixture_paper.md` | the English fixture (5 sections, ~350 words, 8 numbers) |
| `fixture_paper_zh.md` | the same paper in Chinese, for the CJK path |
| `claims.jsonl` | 20 atomic assertions: subject, accepted relation ids, object, qualifiers, the **verbatim quote**, the block id |
| `questions.json` | 5 task questions with the answer string, the acceptable block ids and the expected status |
| `run_benchmark.py` | runs the extractor on the fixture and scores it |

## Run it

```bash
python3 examples/benchmark/run_benchmark.py --out /app/work/benchmark
```

The runner writes `benchmark_result.json` and prints it. It exits 0 when label
recall ≥ 0.7, question hit rate ≥ 0.6 and verification did not fail.

## What is measured

* **label recall** — a label counts as recovered when an extracted claim cites a
  block containing the labelled quote, has one of the accepted relation ids, and
  the two quotes share at least 24 verbatim characters. Containment either way is
  accepted (the extractor is allowed a *tighter* window), and the reported
  `coverage` is the ratio of the shorter quote to the longer one, so a fragment
  cannot pass itself off as full support.
* **matched_minimal_rate** — of the recovered labels, how many came with a
  minimal evidence window.
* **question hit rate** — the answer status matches, every required string is in
  the answer, and the cited evidence hits one of the expected block ids.

## Reference result (this revision)

Measured on 2026-11-27 with `--now 2026-01-01T00:00:00+00:00`:

```
claims_extracted        23
claims_published        20
label_recall            1.0     (20/20)
matched_minimal_rate    0.9
mean_quote_coverage     0.62
question_hit_rate       1.0     (5/5)
verification            pass
```

This is a *local* measurement, not a platform score. The fixture is small, so
recall saturates at 1.0; the suite is useful as a regression gate (change a cue
or a split rule and the labels that depended on it drop out), not as a
generalisation benchmark. For a real paper use `nanopub.py run` and read
`quality.summary` — the labels below are what a careful reader should recover
from `fixture_paper.md`.

## Known hard labels

* `b08` (prior-work attribution, `Smith et al. (2020) show …`) — the reported
  quote starts after the citation, so the match relies on containment; a claim
  that keeps the citation inside the window would cover more of the label.
* `b14` and `b19` (`the sparse pattern is learned …`) — passive voice with an
  unknown participle; the extractor keeps the shortest window ("the sparse
  pattern is learned") and files the rest as qualifiers.

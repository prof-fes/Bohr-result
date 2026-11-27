# Minimal example

A three-reference case that exercises the paths that matter, and nothing else. Small
enough to check by eye.

## What is in here

| File | What it is |
|-|-|
| `case.json` | the case: one manuscript, one BibTeX library, target style GB/T 7714-2015, four contract fields |
| `manuscript.md` | the manuscript. Its citation numbers no longer agree with its list |
| `library.bib` | five records for three works: one work is present as a preprint *and* as a proceedings entry |
| `run.sh` | the exact command |
| `example_output/` | **generated output — an example, not a submission result.** Seven of the files a real run writes, kept here so the interface can be read without running anything: `manuscript.md`, `references.txt`, `references.md`, `citations.csv`, `duplicates.md`, `report.md`, `result.json`. A real run also writes `changes.jsonl`, `changes.csv`, `diff.patch`, `library_cleaned.bib`, `library_uncited.bib`, `duplicates.json`, `verification.json`, `uncertainty.json` and `blocked.json`; they are described in `../../reference/OUTPUT_SCHEMA.md`. |

## The three defects built into `manuscript.md`

1. The first `[1, 3]` group and the later `[3]` do not agree with the list order:
   the text cites the attention paper first, so it must become `[1]`, and the two
   other works shift.
2. `(Lewis et al., 2020)` is an author-year citation inside an otherwise numeric
   manuscript; it has to become a number.
3. `library.bib` holds the RAG paper twice (arXiv preprint and NeurIPS version), and
   each of the three list entries also duplicates a library record. Three clusters
   have to collapse to three entries.

There is also one deliberately unsupported claim (`Reported systems cut attention
memory by 37% …`) with no citation, which the placement audit should flag, and one
sentence reporting the paper's own result (`… lowers measured latency by 11%`), which
it should **not** flag.

## Run it

```bash
python3 scripts/citefix.py run --input examples/minimal --out /tmp/minimal
python3 scripts/citefix.py verify --result /tmp/minimal/result.json
```

From this directory:

```bash
bash run.sh
```

## Expected result (from `example_output/`)

```
status: ok
markers: 4  rewritten: 3  unresolved: 0
duplicate clusters: 3
entries in final list: 3
verification: spans ✓ conservation ✓ continuity ✓ residual_duplicates ✓
              roundtrip ✓ idempotence ✓ intext_style ✓
```

The marker changes, verbatim from `citations.csv` (columns `before`, `after`,
`records`):

| before | after | records |
|-|-|-|
| `[2]` | `[1]` | R003 (Attention) |
| `(Lewis et al., 2020)` | `[2]` | R001 (RAG, merged from three records) |
| `[1, 3]` | `[2,3]` | R001, R004 (ResNet) |

and the rebuilt list:

```
[1] VASWANI A, SHAZEER N, PARMAR N, et al. Attention is All you Need[C]//Advances in Neural Information Processing Systems. 2017: 5998-6008.
[2] LEWIS P, PEREZ E, PIKTUS A, et al. Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks[C]//Advances in Neural Information Processing Systems. Curran Associates, 2020: 9459-9474.
[3] HE K, ZHANG X, REN S, et al. Deep Residual Learning for Image Recognition[C]//2016 IEEE Conference on Computer Vision and Pattern Recognition (CVPR). IEEE, 2016: 770-778. DOI:10.1109/cvpr.2016.90.
```

The LSTM record in `library.bib` is cited nowhere: it is reported in
`uncertainty` (`kind: uncited_records`), kept in `library_cleaned.bib`, and left out
of the printed list.

## What to look at if you have one minute

1. `example_output/report.md` §2 — the old→new numbering table.
2. `example_output/duplicates.md` — why each merge happened, including the cluster
   that joined a preprint to its proceedings version.
3. `example_output/citations.csv` — one row per marker with `source_start` /
   `source_end`, so `manuscript.md[start:end]` is the original marker.
4. `example_output/result.json` → `verification` — the seven checks and the evidence
   for each.

## A note on provenance

The four works in `library.bib` are real papers. `Attention is All You Need`
(NeurIPS 2017, pp. 5998–6008), `Retrieval-Augmented Generation …` (NeurIPS 2020,
pp. 9459–9474), `Deep Residual Learning …` (CVPR 2016, pp. 770–778, DOI
10.1109/CVPR.2016.90) and `Long Short-Term Memory` (Neural Computation 9(8),
pp. 1735–1780, DOI 10.1162/neco.1997.9.8.1735) were checked against Crossref and
arXiv/DataCite records. The *manuscript* is written for this example; it is not an
excerpt from those papers.

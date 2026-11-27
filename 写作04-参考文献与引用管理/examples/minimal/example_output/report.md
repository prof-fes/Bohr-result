# Citation and reference report

Case: `example-minimal` · status: **ok** · target style: **gbt7714-2015** (numeric)

## 1. What was read

| item | value |
|-|-|
| manuscript | `manuscript.md` (md, 1094 chars, 11 blocks) |
| libraries | library.bib (bibtex, 5 records) |
| manuscript reference list | 3 entries, detected gbt |
| in-text markers | 4 |
| final records | 4 (cited 3) |

## 2. Numbering

Rewritten markers: **3** · unchanged: **0** · entries renumbered: **2** · added: **0** · removed: **0**

| marker | before | after | records |
|-|-|-|-|
| b003#0 | `[2]` | `[1]` | R003 |
| b003#1 | `(Lewis et al., 2020)` | `[2]` | R001 |
| b003#2 | `[1, 3]` | `[2,3]` | R001, R004 |

## 3. Reference list (gbt7714-2015)

```
[1] VASWANI A, SHAZEER N, PARMAR N, et al. Attention is All you Need[C]//Advances in Neural Information Processing Systems. 2017: 5998-6008.
[2] LEWIS P, PEREZ E, PIKTUS A, et al. Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks[C]//Advances in Neural Information Processing Systems. Curran Associates, 2020: 9459-9474.
[3] HE K, ZHANG X, REN S, et al. Deep Residual Learning for Image Recognition[C]//2016 IEEE Conference on Computer Vision and Pattern Recognition (CVPR). IEEE, 2016: 770-778. DOI:10.1109/cvpr.2016.90.
```

## 4. Duplicates

8 records → 5 candidate pairs → 4 merged pairs → 3 clusters; 0 near misses left separate.

- **C1** kept `R001` (Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks) — basis: title effectively identical (1.00); author overlap 1.00; same year; preprint/published version pair
  - merged away: `E001` Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks (DOI none)
  - merged away: `R002` Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks (DOI none)

- **C2** kept `R003` (Attention is All you Need) — basis: title effectively identical (1.00); author overlap 1.00; same year
  - merged away: `E002` Attention is all you need (DOI none)

- **C3** kept `R004` (Deep Residual Learning for Image Recognition) — basis: title effectively identical (1.00); author overlap 1.00; same year
  - merged away: `E003` Deep residual learning for image recognition (DOI none)

## 5. Placement findings

| severity | kind | evidence | suggestion |
|-|-|-|-|
| high | claim_without_support | Reported systems cut attention memory by 37% while keeping 96% of their accuracy. | attach a citation to this sentence (or state that the number is this work's own result) |

## 6. Verification

| check | result |
|-|-|
| spans | pass |
| conservation | pass |
| continuity | pass |
| residual_duplicates | pass |
| roundtrip | pass |
| idempotence | pass |
| intext_style | pass |

All checks passed on the files as written to disk.

## 7. What needs a human

- **placement_high_severity** — 1 sentence(s) make a quantitative or novelty claim with no citation attached

Notes (no action implied):
- uncited_records — 1 record(s) are in the library but cited nowhere; they are kept in library_cleaned.bib and excluded from the printed list
- doi_not_resolved — DOIs were validated by syntax only; existence was not resolved because this run had no network access (offline mode)

## 8. Artifacts

- `manuscript.md` (1178 bytes)
- `references.txt` (537 bytes)
- `references.md` (537 bytes)
- `library_cleaned.bib` (1526 bytes)
- `library_uncited.bib` (318 bytes)
- `diff.patch` (1668 bytes)
- `citations.csv` (1261 bytes)
- `changes.jsonl` (1770 bytes)
- `changes.csv` (793 bytes)
- `duplicates.json` (3450 bytes)
- `duplicates.md` (1634 bytes)
- `verification.json` (3804 bytes)

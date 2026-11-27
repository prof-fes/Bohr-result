# Deduplication rules

## Why this is the hard part

Finding "similar" references is easy; every string metric does it. The value is in
the cases where similarity is *not* identity:

| Situation | Similar looks like | Truth |
|-|-|-|
| preprint and its published version | identical title, different DOI, year δ 1 | one work, two records — merge |
| a review of a famous paper | title contains the famous title, same first author, year δ > 3 | two works — do not merge |
| two groups, same generic title | identical title, disjoint authors | two works — do not merge |
| same work exported from two databases | one DOI, one no DOI, abbreviated venue | one work — merge |
| a conference paper and its journal extension | similar title, same authors, year δ 2 | usually two works — do **not** auto-merge |

So the engine separates *evidence* from *decision*, and makes every decision
inspectable.

## 1. Blocking (candidate generation)

Pairs are proposed only from shared keys, so the comparison stays affordable on a
1,000-record library:

| Key | Built from |
|-|-|
| `doi:<doi>` | normalised DOI (lowercased, resolver prefix stripped) |
| `arxiv:<id>` | arXiv id from `eprint`, an arXiv DOI, or the URL |
| `t40:` / `t20:` / `tend:` | first 40 / first 20 / last 16 chars of the folded title key |
| `ay:<surname>:<year>` | first three authors × year |
| `a:<surname>` | any author surname (blocks larger than 12 are dropped) |

`norm_key` folds case, accents, punctuation and whitespace, strips a leading English
article, and keeps digits — so `BERT-base` ≠ `BERT-large`, and `Attention Is All You
Need` = `Attention is all you need.`

## 2. Component scores

| Component | Weight | How it is computed |
|-|-|-|
| title | 0.46 | geometric mean of token Dice and character-trigram Dice, over `title` and `title_en` (best of the four combinations) |
| authors | 0.20 | shared surnames ÷ the *smaller* author set — a truncated list still matches |
| year | 0.10 | 1.0 same / 0.75 δ1 / 0.45 δ2 / 0.15 δ3 / 0 beyond |
| venue | 0.10 | Jaccard over venue tokens, with an abbreviation-equality bonus |
| identifiers | 0.14 | 1.0 same DOI or same arXiv id; 0.45 when only one side has an identifier; 0.0 for conflicting DOIs |

`total = Σ weight × component`, and the per-pair record carries all five numbers plus
the identifier verdict (`doi_equal`, `arxiv_equal`, `one_missing`, `doi_conflict`).

## 3. Guards (refusal before the threshold)

These run first and are not negotiable:

| Guard | Condition | Why |
|-|-|-|
| different works | `title < 0.55` and not the same DOI | nothing to merge |
| DOI conflict | two different DOIs **and** `title < 0.80` | different works that share a template |
| same title, different people | `title ≥ 0.97` and `authors < 0.15` | "Editorial", "Introduction", generic titles |
| same people, different paper | `authors ≥ 0.90` and `title < 0.72` | a group's next paper |
| later work, same title | year δ ≥ 6 and `title < 0.99` | a survey citing the original |

## 4. Decisions

In order:

1. `title ≥ 0.95` **and** `authors ≥ 0.60` **and** year equal → merge
   (`title+authors+year`, the classic bibliographic identity test; this is what links
   a typed list entry without a DOI to its library record).
2. preprint/published pair: one side is a preprint (or has an arXiv id) and the other
   is published with a container, `title ≥ 0.90`, `authors ≥ 0.50`, year δ ≤ 3 →
   merge. Different DOIs are *expected* here.
3. `total ≥ 0.865` → merge.
4. `total ≥ 0.660` → **review**: reported as a near miss, not merged.
5. otherwise reject.

Both constants are data (`dedupe.AUTO`, `dedupe.REVIEW`; `--merge-threshold`
overrides `AUTO`).

## 5. Canonical choice

Which member carries the merged entry is a separate question from whether to merge:

```
publisher DOI (not 10.48550/arXiv)     +4.0
type article/conference/book/…         +2.0     preprint +1.2     web +0.3
container                              +1.4
volume and pages                       +1.2
issue / publisher                      +0.3 each
parse_quality full                     +0.6
source format is a real library        +0.5     rendered list entry −1.2
0.15 × number of authors (max 8)
completeness: +0.12 per present field, −0.10 per missing
year present                           +0.4
```

The `−1.2` for a rendered list entry is deliberate: a GB/T or APA entry has already
dropped the fourth author (`et al.`), so letting it win would lose information on
every subsequent run and break idempotence.

## 6. What a merge records

```json
{
  "cluster_id": "C1",
  "canonical": "R003",
  "confidence": 0.876,
  "merge_basis": ["title effectively identical (1.00)", "author overlap 1.00", "same year"],
  "members": [
    {"rid": "R003", "doi": "10.1109/cvpr.2016.90", "source_file": "library.bib"},
    {"rid": "E011", "doi": "", "source_file": "attention.pdf"}
  ],
  "conflicts": [{"field": "pages", "kept": "770-778", "other": "770–778", "resolution": "kept canonical"}]
}
```

`superseded` keeps the identifiers that did not survive (the arXiv id of a preprint
that was superseded by the published version), so the link is traceable even though
the entry prints only the canonical DOI.

## 7. Worked examples from the development session

**Merged — preprint + published version.** `Attention`'s library contained BERT twice:
arXiv `10.48550/arXiv.1810.04805` (2018, 3 authors, no container) and ACL
`10.18653/v1/N19-1423` (2019, 4 authors, pages 4171–4186). Title 1.00, authors
0.75, year δ 1, identifiers `one_missing` → base score 0.843, below `AUTO`, but rule
2 applies (preprint/published pair) → merged, canonical = the ACL record, arXiv id
kept in `superseded`.

**Merged — list entry + library record.** A typed GB/T entry
`HE K, ZHANG X, REN S, et al. Deep residual learning for image recognition[C]//Proceedings of CVPR. 2016: 770-778.`
against a Crossref record with the full author list and DOI. Title 1.00, authors 1.00,
year equal, venue tokens disagree (abbreviated vs full) → base score 0.84, rule 1
applies → merged, canonical = the Crossref record (DOI +4, richer authors).

**Not merged — same title, different people.** `Attention Is All You Need` by Vaswani
et al. against a 2017 record with the same title by an unrelated author. Guard 3
fires (`title ≥ 0.97`, `authors < 0.15`) → rejected, and the pair appears in
`duplicates.near_misses` with `reason: title_near_duplicate`.

**Not merged — same group, later paper.** Hochreiter 1997 (LSTM) against a 2015
"LSTM networks for opinion mining" by the same first author: `authors ≥ 0.90` and
`title < 0.72` → guard 4 fires.

## 8. Known limits

* Title similarity is lexical. Paraphrased titles ("On the difficulty of…" vs
  "Learning long-term dependencies…") are not linked without a shared DOI.
* Author matching uses surnames only; two different people with the same surname and
  a same-titled paper in the same year would merge (and be printed with the merge
  basis, so the reviewer can see it).
* Chinese and English versions of one paper are linked only through a DOI, an
  explicit `title_en` field, or identical container/volume/issue/first page.

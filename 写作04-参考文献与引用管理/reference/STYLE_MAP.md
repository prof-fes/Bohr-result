# Style map

Eight target styles, each rendered from the same `Record`. The examples below are
produced by `scripts/citefix.py` itself (record: Hochreiter & Schmidhuber 1997,
`Neural Computation` 9(8):1735–1780, DOI 10.1162/neco.1997.9.8.1735; and He et al.
2016, CVPR, pp. 770–778, DOI 10.1109/CVPR.2016.90).

## Field mapping

| `Record` field | GB/T 7714-2015 | APA 7 | IEEE | Vancouver | Nature | Harvard | ACS |
|-|-|-|-|-|-|-|-|
| `authors` | `SURNAME I,` ×N, `等`/`et al.` after 3 | `Surname, I. I.,` … `& last`, 20 then `…` | `I. I. Surname,` … `and last`, 6 then `et al.` | `Surname AB,` … 6 then `et al.` | `Surname, A. B.,` … `& last`, 5 then `et al.` | `Surname, I.` … `and last`, 3 then `et al.` | `Surname, I.;` ×10 |
| `title` | before the type tag | after `(year). ` | inside `"…,"` | after authors | after authors | inside `'…'` | after authors |
| `container` (article) | `刊名,` | `Journal,` | `Journal,` | `Journal.` | `Journal` | `Journal,` | `Journal` |
| `container` (conference) | `[C]//论文集名` | `Proceedings…,` | `in Proceedings…,` | `Proceedings….` | `Proceedings…` | `Proceedings…,` | `Proceedings…` |
| `volume` | `, 9` | `, 9` | `vol. 9,` | `;9` | `9,` | `, 9` | `9` |
| `issue` | `(8)` | `(8)` | `no. 8,` | `(8)` | — | `(8)` | `(8)` |
| `pages` | `: 1735-1780` (hyphen) | `, 1735–1780` (en dash, no `pp.` for articles) | `pp. 1735–1780,` | `:1735-1780` | `1735–1780` | `, pp. 1735–1780` | `, 1735–1780` |
| `year` | `, 1997` | `(1997)` | `1997,` | `1997;` | `(1997)` | `(1997)` | `1997,` |
| `doi` | `DOI:10.…` | `https://doi.org/10.…` | `doi: 10.…` | `doi:10.…` | `https://doi.org/10.…` | `doi: 10.…` | `DOI: 10.…` |
| `publisher` | `地: 出版者` | `Publisher.` | `City: Publisher,` | `City: Publisher;` | `(Publisher, year)` | `City: Publisher.` | — |
| type identifier | `[J] [M] [C] [D] [R] [S] [P] [EB/OL] [DB] [CP]` | — | — | — | — | — | — |

## Numeric in-text forms

| Style | Carrier | Example | Multi-citation |
|-|-|-|-|
| `gbt7714-2015` | `[n]` superscript optional | `[3]` | `[1-3,5]` ascending, runs collapsed |
| `ieee` | `[n]` | `[3]` | `[1]–[3], [5]` (rendered as `[1,2,3,5]` on rewrite) |
| `vancouver` | superscript or `[n]` | `[3]` | `[1,3]` |
| `nature` | superscript or `[n]` | `[3]` | `[1,3]` |
| `acs` | `(n)` | `(3)` | `(1,3)` |

An existing carrier is preserved: full-width `［3］` stays full-width, `<sup>3</sup>`
stays `<sup>`, `^{3}` stays a TeX superscript, `文献[3]` keeps the prefix.

## Author-date in-text forms

| Style | One author | Two | Three or more | Group |
|-|-|-|-|-|
| `gbt7714-2015-author` | `(Hochreiter, 1997)` | `(Hochreiter & Schmidhuber, 1997)` | `(He 等, 2016)` / `(He et al., 2016)` | `(Hochreiter, 1997; He, 2016)` |
| `apa7` | `(Hochreiter, 1997)` | `(Hochreiter & Schmidhuber, 1997)` | `(He et al., 2016)` | `(Hochreiter, 1997; He, 2016)` |
| `harvard` | `(Hochreiter, 1997)` | `(Hochreiter and Schmidhuber, 1997)` | `(He et al., 2016)` | `(Hochreiter, 1997; He, 2016)` |

Narrative citations are preserved as narrative: `Smith et al. (2019)` becomes
`Smith et al. [4]` when the target is numeric.

## Rendered examples

```
gbt7714-2015     [1] HOCHREITER S, SCHMIDHUBER J. Long Short-Term Memory[J]. Neural Computation, 1997, 9(8): 1735-1780. DOI:10.1162/neco.1997.9.8.1735.
                 [2] HE K, ZHANG X, REN S, et al. Deep Residual Learning for Image Recognition[C]//2016 IEEE Conference on Computer Vision and Pattern Recognition (CVPR). IEEE, 2016: 770-778. DOI:10.1109/cvpr.2016.90.

gbt7714-author   HOCHREITER S, SCHMIDHUBER J. Long Short-Term Memory[J]. Neural Computation, 1997, 9(8): 1735-1780. DOI:10.1162/neco.1997.9.8.1735.

apa7             Hochreiter, S., & Schmidhuber, J. (1997). Long Short-Term Memory. Neural Computation, 9(8), 1735–1780. https://doi.org/10.1162/neco.1997.9.8.1735
                 He, K., Zhang, X., Ren, S., & Sun, J. (2016). Deep Residual Learning for Image Recognition. 2016 IEEE Conference on Computer Vision and Pattern Recognition (CVPR), 770–778. https://doi.org/10.1109/cvpr.2016.90

ieee             [1] S. Hochreiter and J. Schmidhuber, "Long Short-Term Memory," Neural Computation, vol. 9, no. 8, pp. 1735–1780, 1997, doi: 10.1162/neco.1997.9.8.1735.
                 [2] K. He, X. Zhang, S. Ren, and J. Sun, "Deep Residual Learning for Image Recognition," in 2016 IEEE Conference on Computer Vision and Pattern Recognition (CVPR), 2016, pp. 770–778, doi: 10.1109/cvpr.2016.90.

vancouver        1. Hochreiter S, Schmidhuber J. Long Short-Term Memory. Neural Computation. 1997;9(8):1735-1780. doi:10.1162/neco.1997.9.8.1735.
                 2. He K, Zhang X, Ren S, Sun J. Deep Residual Learning for Image Recognition. 2016 IEEE Conference on Computer Vision and Pattern Recognition (CVPR). 2016:770-778. doi:10.1109/cvpr.2016.90.

nature           1. Hochreiter, S. & Schmidhuber, J. Long Short-Term Memory. Neural Computation 9, 1735–1780 (1997) https://doi.org/10.1162/neco.1997.9.8.1735
                 2. He, K., Zhang, X., Ren, S. & Sun, J. Deep Residual Learning for Image Recognition. 2016 IEEE Conference on Computer Vision and Pattern Recognition (CVPR) 770–778 (2016) https://doi.org/10.1109/cvpr.2016.90

harvard          Hochreiter, S. and Schmidhuber, J. (1997) 'Long Short-Term Memory', Neural Computation, 9(8), pp. 1735–1780. doi: 10.1162/neco.1997.9.8.1735.
                 He, K. et al. (2016) 'Deep Residual Learning for Image Recognition', 2016 IEEE Conference on Computer Vision and Pattern Recognition (CVPR), pp. 770–778. doi: 10.1109/cvpr.2016.90.

acs              (1) Hochreiter, S.; Schmidhuber, J. Long Short-Term Memory. Neural Computation 1997, 9 (8), 1735–1780. DOI: 10.1162/neco.1997.9.8.1735.
                 (2) He, K.; Zhang, X.; Ren, S.; Sun, J. Deep Residual Learning for Image Recognition. 2016 IEEE Conference on Computer Vision and Pattern Recognition (CVPR) 2016, 770–778. DOI: 10.1109/cvpr.2016.90.
```

## Type identifiers (GB/T 7714-2015)

| `Record.type` | Tag | Used for |
|-|-|-|
| `article`, `magazine`, `newspaper` | `[J]` / `[N]` | journal, magazine, newspaper |
| `book` | `[M]` | monograph |
| `chapter` | `[M]//` | chapter in an edited book |
| `conference` | `[C]//` | conference paper |
| `thesis` | `[D]` | dissertation |
| `report` | `[R]` | technical report |
| `standard` | `[S]` | standard |
| `patent` | `[P]` | patent |
| `dataset` | `[DB]` | dataset |
| `software` | `[CP]` | software |
| `preprint`, `web` | `[EB/OL]` + URL | preprint, web page |

## Where the renderers intentionally deviate

* **Italics** are a typographic property; in plain text they are dropped. With
  `--emphasis markdown` journal and book titles are wrapped in `*…*` for APA, IEEE,
  Vancouver, Nature and ACS.
* **Sentence case** for APA titles is not applied: lowercasing automatically breaks
  proper nouns (`BERT`, `LSTM`, `ImageNet`), and the result is worse than an
  unchanged title.
* **`pp.` for journal articles** is dropped in APA, which is correct per APA 7;
  `pp.` remains for chapters and newspapers.
* **Chinese punctuation** in GB/T entries is half-width, matching CNKI exports and
  most Chinese journal templates; `;`/`,`/`:` in Chinese prose stays full-width
  inside the manuscript.

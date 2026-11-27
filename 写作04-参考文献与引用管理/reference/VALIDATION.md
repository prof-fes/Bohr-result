# Validation log

Every number here came from a real run on this machine during development. The
commands are reproducible; none of them needs network access.

Environment: Windows, Python 3.13.5 (and 3.8-32 for the compatibility pass), no pip
packages, no network.

## 1. The invariant suite

```bash
python3 scripts/citefix.py selftest
```

```
125/125 invariants passed
```

The suite generates its fixtures at run time (no stored expectations). It covers:

| Group | What it asserts |
|-|-|
| textutil (10) | accent folding, article stripping that leaves Chinese alone, page normalisation, DOI syntax, sentence splitting over `et al.`/decimals/CJK, GB18030 decoding, title similarity |
| bibtex (10) | five entry types, accents, `--` page ranges, volume/issue/DOI, inproceedings→conference, 8 authors from a wrapped field, `\L{}` folding, `@string` macro, write→read round trip, a lost brace is recovered and reported |
| ris/endnote/csv/csl (7) | type codes, `SP`/`EP` → page range, `T2` container, missing `ER`, `%0` mapping, Chinese CSV headers, `issued.date-parts` |
| listparse (9) | GB/T / APA / IEEE / Vancouver detection, author-list boundary, `et al.`, volume(issue):pages, DOI extraction, CJK authors, a failed parse stays a record |
| manuscript (13) | reference heading, marker counts, `[2, 1]` expansion, author-year, entries not scanned as citations, `[C]` not a citation, `Fig. 2` not a citation, sentence id, LaTeX `\cite`, LaTeX bibliography, full-width brackets, `<sup>`, footnote markers |
| dedupe (9) | two-format merge, exact duplicate, preprint/published merge, same-title/different-author rejection, same-author/different-paper rejection, reasons recorded, component scores separable, canonical = published, superseded identifiers kept |
| numbering (11) | first-citation renumbering, `[2, 1]` → `[2,3]`, list rebuilt in citation order, prose unchanged, 1..N continuity, idempotence, dangling number after deletion reported and left byte-identical, APA conversion, alphabetical APA list |
| styles (16) | all 8 renderers on a conference entry; GB/T `[J]`/`[C]//`; no invented DOI; `et al.` truncation; APA 21+ ellipsis; IEEE truncation; number compression; render→parse round trip for GB/T, APA, IEEE, Vancouver, Nature, Harvard, ACS |
| placement (6) | unsupported quantitative claim flagged, own-result sentence not flagged, stranded marker flagged with an anchor, per-claim citations raise nothing, dangling citation reported |
| guards (6) | **counterexamples**: a doctored change log is rejected by the span check; a one-word prose edit fails conservation; a fabricated reference scores weak support; a malformed DOI is flagged; a numbering gap is caught |
| robustness (11) | four `case.json` shapes, declared-but-missing file → gap, empty manuscript → clean failure, DOCX via zipfile, GB18030 Chinese manuscript |
| idempotence (3) | a second run over the fixed manuscript rewrites nothing, the list is byte-identical, no record renumbers |

## 2. Minimal example (shipped)

```bash
python3 scripts/citefix.py run --input examples/minimal --out /tmp/minimal
python3 scripts/citefix.py verify --result /tmp/minimal/result.json
```

```
status: ok
markers: 4   rewritten: 3   unresolved: 0
duplicate clusters: 3   entries in final list: 3
checks: spans ok, conservation ok, continuity ok, residual_duplicates ok,
        roundtrip ok, idempotence ok, intext_style ok
```

`examples/minimal/example_output/` holds the generated files (labelled as an
example).

## 3. Chinese manuscript with a typed GB/T list

A 4-reference Chinese manuscript (`## 参考文献` with `[1]`…`[4]`, a `（张三 等,
2019）` narrative citation, a second library file in RIS):

```
status: ok   |  markers 5   rewritten 4   unresolved 0   |  7/7 checks
[3] → [1]   [2, 1] → [2,3]   [1] → [2]   （张三 等, 2019）→ [1]   [4] → [4]
```

The uncited record from the second library file was reported as `uncited_records`
and kept out of the printed list.

## 4. LaTeX manuscript

Hand-written `.tex` with no blank lines between paragraphs, `\citep{key}` ×2,
`\cite{key}`, and a `thebibliography` block:

```
status: ok   |  \citep{vaswani2017attention} → (Vaswani et al., 2017)
             |  \citep{lewis2020rag,hochreiter1997lstm} → (Lewis et al., 2020; Hochreiter & Schmidhuber, 1997)
             |  bibliography rendered in APA 7, keys resolved from \bibitem
             |  7/7 checks
```

## 5. DOCX manuscript

A `.docx` built from raw OOXML (headings + paragraphs + a GB/T list):

```
status: ok   |  2 markers rewritten   |  IEEE list   |  7/7 checks
```

The deliverable is markdown, and the run says so in `gaps` (rebuilding a DOCX that
keeps tables and inline formatting is out of scope).

## 6. A real paper (the honest case)

`attention.pdf` (15 pages, the actual NeurIPS camera-ready) plus a 12-record
library built from Crossref and DataCite metadata:

```
status: partial
reason: 2 citation marker(s) could not be resolved   (the PDF text layer lost its brackets)
records read: 52   entries recovered from the PDF list: 40   merged clusters: 2
markers: 2 → rewritten 1, unresolved 1 (left byte-identical)
checks: 7/7 pass
```

The two merged clusters are the interesting part:

* ResNet, from the PDF list (no DOI, abbreviated venue) and from the library
  (DOI `10.1109/CVPR.2016.90`, four authors) → merged, canonical = the library record;
* BERT, present as arXiv `10.48550/arXiv.1810.04805` (2018) and ACL
  `10.18653/v1/N19-1423` (2019) → merged as a preprint/published pair, the arXiv id
  kept in `superseded`.

`references.txt` then contains the 40 recovered entries in GB/T order, with the
DOI-bearing versions of the two merged works.

What this case proves: when the input loses information, the run says so and still
does the part it can. It does **not** invent the missing numbers.

## 7. Python compatibility

Both interpreters run the same suite and the same example:

```
Python 3.13.5   selftest 125/125   probe ok
Python 3.8.32   selftest 125/125   probe ok   examples/minimal → status ok
```

The skill uses no f-strings-with-`=`-specifiers, no `list[str]` annotations and no
`match` statements; `pathlib` is used only where the bundled PDF reader needs it.

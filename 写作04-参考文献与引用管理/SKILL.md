---
name: citefix
description: Citation and reference management with an audit trail — resolves every in-text marker to a real record, merges duplicate bibliography entries across BibTeX/RIS/EndNote/CNKI/CSV/JSON exports, renumbers in-text citations and the reference list from a single mapping, converts the list between GB/T 7714-2015, APA 7, IEEE, Vancouver, Nature, Harvard and ACS, and verifies on disk that prose, numbering, DOIs and page ranges survived. Use when a task asks to 参考文献 / 引文 / 引用管理 / 统一参考文献格式 / 去重 / 重编号 / 校对引用 / 引用与正文对应 / 稿件的参考文献列表与正文编号不一致, or when a manuscript's citation numbers and its reference list must be brought back into agreement and the result must be checkable by a third party. Reads markdown, LaTeX, DOCX, PDF and plain text manuscripts plus .bib/.ris/.enb/.nbib/.csv/.json/CNKI-style libraries. Do NOT use it to write new prose or to invent missing references; an unresolvable citation is left byte-identical and reported, never filled in.
---

# citefix

A reference list is a claim about the text: *every number appears where its work is
cited, exactly once*. Nothing in a normal writing workflow enforces that claim, so it
breaks quietly — a paragraph is inserted, a reference is deleted, an entry arrives in
two forms from two databases, and the list drifts out of agreement with the paper.

citefix is built around one invariant: **the reference list is a function of the
text**. Every marker is resolved to a record, records are ordered from the text,
numbers are assigned from that order, and the list is rendered from the same
mapping. Then the result is re-read from disk and tested.

| What usually goes wrong | What this skill does instead |
|-|-|
| the number is right, the entry is not | every marker is resolved to a record and the entry is rendered from that record; an unresolved marker is left untouched and reported |
| renumbering fixes the text but not the list | one mapping drives both; the list is rebuilt after the text, never independently |
| the same paper is listed twice (preprint + final, two databases) | clustering with component scores, explicit guards against false merges, and every rejected near-miss printed with its reason |
| "I converted it to APA" | render → parse → compare: DOI, volume, issue, pages and year must survive the round trip or the check fails |
| a citation sits at the end of a paragraph that makes four claims | a placement audit that names the claim sentence the marker most likely belongs to |
| nobody can check any of it | character spans into the original file, `before`/`after` for every change, and a verifier that re-reads the artifacts |

## 1. When to use it, and when not to

Use it when the work is *managing citations over an existing manuscript and
library*:

| Task shape | What you get |
|-|-|
| "the numbers in my text don't match the reference list" | renumbered text + rebuilt list + change log with old→new per marker |
| "unify the bibliography" | merged records, duplicates report with merge basis, cleaned `.bib` |
| "convert the list to GB/T 7714 / APA 7 / IEEE" | rendered list in the target style + field-level completeness report |
| "check the citations before submission" | `analyze` / audit: unresolved markers, missing fields, invalid DOIs, unsupported claims |
| "two exports of the same library" | cross-format dedupe (BibTeX + RIS + EndNote + CNKI + CSV + CSL-JSON) |
| "which of my citations are wrong?" | per-marker evidence: sentence, record, offsets, topical support score |

**Do not use it** — and say so — when:

* the task is to **write** prose, a review, or a summary. citefix changes citations,
  not sentences.
* the ask is to **produce references that do not exist**. There is no code path that
  invents an entry; a missing source becomes `unresolved` + `uncertainty`.
* the manuscript is a **scanned PDF without a text layer** (no OCR here) or a PDF
  whose bracket glyphs are drawn in a font that never reaches the text layer. The
  run will say `no citation markers found in the PDF text layer` instead of
  pretending to have worked.
* the only question is factual ("how many references does this paper have?"). Read
  it and answer; do not rewrite.

If the request is ambiguous ("look at my references"), run `contract` first: it
reports what the case contains and changes nothing.

## 2. Quick start

```bash
SKILL=/skills/weekly-skill                  # where the evaluator installs the skill
CASE=/input/case.json                       # harness input (file or directory)
OUT=/app/output                             # deliverables

# 0. is this install intact? (modules import, 125 invariants over generated fixtures)
python3 "$SKILL/scripts/citefix.py" probe

# 1. what does the case ask for? materials, target style, contract fields -- changes nothing
python3 "$SKILL/scripts/citefix.py" contract --input "$CASE"

# 2. dedupe + numbering plan, still changing nothing on disk
python3 "$SKILL/scripts/citefix.py" analyze --input "$CASE" --out /app/work/analyze

# 3. produce the deliverable
python3 "$SKILL/scripts/citefix.py" run --input "$CASE" --out "$OUT"

# 4. re-check the files that were actually written
python3 "$SKILL/scripts/citefix.py" verify --result "$OUT/result.json"

# 5. show one marker with its evidence
python3 "$SKILL/scripts/citefix.py" explain --result "$OUT/result.json" --id M0003

# 6. supported target styles
python3 "$SKILL/scripts/citefix.py" styles
```

Pure Python 3.8+ standard library: no pip install, no network. The PDF text layer
is read by a bundled extractor. `--online` optionally resolves DOIs through
Crossref/DataCite and is off by default; a network failure is reported as
`unavailable`, never as a failed run.

Exit codes: `0` ok · `3` partial (read `status_reasons`) · `2` nothing readable ·
`4` verification failed · `5` bad usage · `1` internal error.

## 3. What comes out

| File | Contents |
|-|-|
| `result.json` | **the contract**: `case_id`, `status`, `status_reasons`, `input`, `deliverable`, `manuscript_fixed`, `reference_list`, `citation_map`, `numbering`, `dedupe`, `placement`, `verification`, `changes`, `uncertainty`, `gaps`, `sources`, `output_contract`, `artifacts`, plus one top-level key per field the case asked for |
| `manuscript.<ext>` | the whole manuscript with only citation markers (and the list) rewritten; same format it arrived in for md/txt/tex |
| `references.txt` / `references.md` | the reference list in the target style, numbered from the text |
| `library_cleaned.bib` | every record after merging, in one format, importable |
| `library_uncited.bib` | records nothing cites (only when some are excluded from the printed list) |
| `citations.csv` | one row per marker: block, sentence, section, before, after, records, numbers, evidence sentence, source span |
| `changes.jsonl` / `changes.csv` | the change log: in-text markers and reference entries, `before`/`after`/`status` |
| `duplicates.json` / `duplicates.md` | merged clusters with basis and confidence, plus the near misses that were deliberately not merged |
| `verification.json` | the checks below, with the evidence each one used |
| `diff.patch` | unified diff, source vs fixed manuscript |
| `report.md` | human-facing memo: what was read, numbering table, list, duplicates, findings, verification, what needs a human |
| `uncertainty.json` / `blocked.json` | what could not be decided, and what was attempted and refused |

`status: partial` is a real result, not an error: it means something specific in
`status_reasons` (unresolved marker, unparsed entry, lost field) and the deliverable
is still there.

## 4. The method, in four questions

The case framing asks four things of citation management. Each maps to a mechanism
that runs without a model.

### 挂得对 — is the citation attached to the sentence that needs it?

`placement.py` scans prose blocks sentence by sentence and reports:

* **claim_without_support** — a sentence with a checkable claim (a number with a
  unit or percent, or a first/novel/state-of-the-art assertion) and no marker. A
  sentence reporting the paper's own results (`we propose`, `our method`, `本文`)
  is excluded, because flagging it would train the reader to ignore the audit.
* **paragraph_tail_citation** — one marker ends a paragraph that contains several
  claims; the finding names the claim sentence it most plausibly belongs to and
  says it is a suggestion. Moving a citation is an authorial decision, so it is
  never applied automatically.
* **caption_only_citation**, **multi_citation** (4+ works in one group),
  **citation_in_heading**, **dangling_citation**.

### 编得顺 — do the text and the list still agree after insert/delete/reorder?

One mapping, computed once, applied everywhere:

1. resolve every marker (numeric, `文献[3]`, `\cite{key}`, `[@key]`, superscript,
   `<sup>`, unicode superscripts, author-year, narrative author-year);
2. order the cited records by first appearance, or alphabetically for author-date
   styles;
3. assign numbers 1..N;
4. rewrite each marker **in its own carrier** — a full-width bracket stays
   full-width, a superscript stays a superscript, `文献[3]` keeps its prefix, a
   LaTeX `\cite` keeps its command and keys;
5. rebuild the list from the same order.

A marker whose number has no entry behind it is **left byte-identical** and
reported; it is never deleted, renumbered or guessed.

### 收得净 — is one work listed twice?

Blocking (DOI, arXiv id, title prefix, author-year signature) → component scores
(title, authors, year, venue, persistent identifiers) → guards that refuse the
classic false merges → canonical selection that prefers the published, most complete
record. Every cluster carries its basis; every near miss carries its reason. See
`reference/DEDUPE_RULES.md` for the worked cases.

### 对得上 — does the citation exist and does it support the sentence?

* `verification.spans` — each logged change still cuts exactly the text it quotes
  in the source file.
* `verification.conservation` — strip all markers from source and output: the prose
  must be byte-identical, so renumbering cannot silently edit a sentence.
* `verification.continuity` — numbers are 1..N with no gaps, the list has N
  entries, every marker points inside the range.
* `verification.residual_duplicates` — no two final entries are the same work.
* `verification.roundtrip` — render → parse → compare DOI/volume/issue/pages/year.
* `verification.doi` — DOI syntax (`10.NNNN/suffix`), plus optional online
  resolution with title/year comparison when `--online` is given.
* `verification.intext_style` — every rewritten marker is in the target style's form.
* `verification.idempotence` — the fixer run over its own output wants to change
  nothing.
* `verification.support` — content-word overlap between the citing sentence and the
  cited record, weakest links first. A low score is a flag for human review, not a
  proof that the claim is unsupported.

## 5. Input handling

`--input` accepts a directory, a `case.json`, or a bare manuscript.

* **Manuscripts**: `.md`, `.markdown`, `.tex` (keeps `\cite` and
  `thebibliography`), `.docx` (read through `zipfile` + XML), `.pdf` (bundled text
  layer reader), `.txt`, `.rst`.
* **Libraries**: `.bib` (nested braces, `@string`, `#` concatenation, TeX accents),
  `.ris`, `.enw`/`.nbib` (EndNote tagged), `.csv`/`.tsv` (English and Chinese
  headers), `.json`/`.csl` (CSL-JSON), and **typed reference lists** in GB/T 7714,
  IEEE, Vancouver and APA shapes — sometimes the only bibliography a case ships is
  the list at the end of the manuscript.
* **`case.json` shapes**: `inputs`/`input`/`files`/`materials`/`sources` as strings,
  lists, or objects with `path`/`name`; `manuscript`/`paper`/`draft`;
  `bibliography`/`references`/`library`; `style`/`citation_style`/`target_style`;
  `output_contract.fields`. A declared path that does not exist becomes a reported
  gap, never an empty substitute. Files are classified by content, not extension.
* **Target style** comes from the case field first, then from the task text, then
  defaults to GB/T 7714-2015. `style_source` in `result.json` says which.

`output_contract.fields` is honoured literally: each requested name is routed to
what the run actually produced, written as a top-level key, and listed in
`output_contract.satisfied` / `missing` / `empty`. A name with no real artifact
becomes `null` and appears in `missing`; it is never filled with plausible prose.

## 6. Options that matter

```bash
--style "GB/T 7714-2015"     # or APA 7, IEEE, Vancouver, Nature, Harvard, ACS,
                             #    著者-出版年 / author-date
--library extra.ris          # add a library file (repeatable)
--manuscript paper.docx      # override manuscript detection
--merge-threshold 0.90       # stricter auto-merge; near misses are always reported
--keep-uncited               # also print library records that nothing cites
--online                     # resolve DOIs over the network (off by default)
--emphasis markdown          # italicise journal/book titles with *...*
--no-verify                  # skip the on-disk verification (not recommended)
```

## 7. Honest limits

* **PDF citation markers can be unrecoverable.** Brackets drawn in a font without a
  ToUnicode map never enter the text layer; the run reports `no citation markers
  found in the PDF text layer` and leaves the text alone. No OCR is attempted.
* **PDF reference entries lose structure.** Layout fragments are reassembled
  heuristically; entries with "Given Family" author order and no type tag are
  parsed as `partial` and flagged per entry.
* **No transliteration.** A Chinese entry and its English version are linked only
  when a DOI, an explicit `title_en`, or an identical container/volume/pages/year
  bridges them; matching 张三 to "Zhang" is not attempted.
* **Author-year matching is surname + year.** Ambiguity (two works by the same first
  author in the same year) is reported, not resolved by guessing.
* **Topical support is lexical.** `verification.support` measures shared content
  words, not entailment. It ranks citations for human review; it cannot certify
  that a sentence is supported.
* **Style renderers approximate the manuals** (author truncation, et-al rules, type
  identifiers, DOI placement). Where a style's typography is not expressible in
  plain text (italicised titles), the text is left unitalicised unless
  `--emphasis markdown` is passed.
* **Dedup thresholds are calibrated on real records, not on every field.** A merge
  is explainable (component scores are printed) but not oracle-perfect; that is why
  every rejected near-miss is reported too.

## 8. Maintenance

```bash
python3 scripts/citefix.py probe       # modules + a fast invariant subset (~1 s)
python3 scripts/citefix.py selftest    # 125 invariants over generated fixtures (~3 s)
python3 scripts/citefix.py run --input examples/minimal --out /tmp/ex
```

`reference/DESIGN.md` explains why the pipeline is ordered the way it is;
`reference/STYLE_MAP.md` is the field-by-field mapping for each target style;
`reference/DEDUPE_RULES.md` documents the scoring, the guards and the canonical
choice with worked examples; `reference/OUTPUT_SCHEMA.md` documents every field of
`result.json`; and `reference/TROUBLESHOOTING.md` lists the failure modes with the
exact repair. The style specs and the rule constants are data, so a domain expert
can extend them without touching the algorithms.

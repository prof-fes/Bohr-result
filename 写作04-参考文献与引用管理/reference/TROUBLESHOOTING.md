# Troubleshooting

Every entry below is a failure that actually occurred while building or running this
skill, or a support limit that a user will hit. Symptom → cause → repair.

---

## The run says `no manuscript found`

**Symptom**: `status: failed`, `status_reasons: ["no manuscript found …"]`, exit 2.

**Cause**: the case directory has no file that classifies as a manuscript, or the
declared path does not exist.

**Repair**: check `contract --input <dir>` first; it prints `would_read` and `gaps`.
Point explicitly: `--manuscript paper.md`. Declared-but-missing files are listed in
`gaps` rather than silently replaced.

---

## `no citation markers found in the PDF text layer`

**Symptom**: `status: partial`, the manuscript was read (tens of thousands of
characters) but `markers` is 0 or 1–2.

**Cause**: the PDF draws `[` `]` in a font without a ToUnicode map, so the brackets
never become characters. `pdftext.extract` reports `fonts_without_tounicode > 0` for
exactly this file.

**Repair**: nothing inside citefix can recover them. Supply the manuscript as
`.md`, `.tex` or `.docx`, or accept the partial result (the reference list is still
rebuilt and the prose is untouched). Do **not** paper over it with OCR and do not
infer numbers from context.

---

## A marker is listed as `unresolved`

**Symptom**: `numbering.unresolved` is non-empty, the marker text in the output is
byte-identical to the input, and `status` is `partial`.

**Cause**: the marker points at a number that has no entry in the list
(`number_out_of_range`), a `\cite` key that is not in the library (`unknown_key`), or
a surname+year with no matching record (`unknown_author_year`).

**Repair**: add the missing record to the library, or fix the marker. citefix will
not invent an entry to satisfy a number, and it will not delete the marker.

---

## Numbering looks "wrong" but the checks pass

**Symptom**: `[3]` became `[1]` even though nothing seemed to change.

**Cause**: numeric styles number by **order of first appearance**. A work cited
first in the introduction takes number 1, whatever number it had before.

**Repair**: if the venue wants alphabetical order use an author-date style
(`--style "GB/T 7714-2015 著者-出版年"` or `APA 7`); citation-order numbering is what
GB/T 7714 顺序编码制, IEEE, Vancouver and Nature require.

---

## The reference list shrank

**Symptom**: the manuscript listed 40 entries, the rebuilt list has 25.

**Cause**: entries that nothing cites and that exist only in an external library are
excluded from the printed list (they stay in `library_cleaned.bib`, and
`uncertainty` says how many). Entries that came from the manuscript's own list are
**never** dropped.

**Repair**: `--keep-uncited` prints everything. Check
`uncertainty[kind=uncited_records]` for the count and the reason.

---

## A duplicate was not merged

**Symptom**: two entries for one paper, `dedupe.near_misses` shows the pair with
`decision: "review"`.

**Cause**: the evidence is not strong enough (typically: no DOI on either side, a
short title, or an abbreviated venue). The guards cannot be sure.

**Repair**: `--merge-threshold 0.80` lowers the auto-merge bar; or add the missing
DOI to one record; or merge by hand and re-run. The near-miss entry prints all five
component scores, so you can see which one is weak.

---

## Two **different** papers were merged

**Symptom**: a cluster whose `members` are not the same work.

**Cause**: identical title, overlapping authors and the same year — the one case the
guards cannot distinguish.

**Repair**: fix the metadata (a DOI on either record separates them: the `doi_conflict`
guard then fires), or split the entry in the library. The cluster is printed with its
basis, so the mistake is visible before submission.

---

## `roundtrip: … lost a field`

**Symptom**: verification fails with `roundtrip`, and `lost_fields` shows which field
and which rendered entry.

**Cause**: the renderer emitted something the parser reads back differently — a title
containing a period, a page range that looks like a year, a venue that eats the
volume. It is a real defect in that style's render/parse pair.

**Repair**: look at `lost_fields[].issues`; the pair is `(expected, parsed)`. Fix the
renderer or the parser and re-run `selftest`; the invariant suite checks this for
every style.

---

## `conservation: the non-citation text changed`

**Symptom**: verification fails with `conservation`, `first_difference` shows the
source and output around the change.

**Cause**: some edit reached outside a marker. Either a newline/heading was rewritten
or a marker span was mis-computed.

**Repair**: do not ship the output. `changes.jsonl` lists every edit with its span;
compare with the diff. This check has caught real offset bugs during development
(block offsets must be absolute: `block.start + marker.start`).

---

## `idempotence: false`

**Symptom**: running the fixer on its own output wants to change something again.

**Cause**: the second pass parses the *rendered* list, and the rendering lost
information the first pass had (typically: `et al.` truncation, or a style that drops
the fourth author).

**Repair**: the canonical-selection rule penalises a rendered-list record so the
library record wins; if it still happens, the style's truncation is losing a field
that the ordering depends on. Report it — an unstable numbering is worse than a wrong
number, because it changes on every run.

---

## `verify` refuses to run

**Symptom**: `verify --result ...` prints `no such result`.

**Cause**: a wrong path, or a relative path resolved from a different working
directory.

**Repair**: pass an absolute path. `verify` re-reads the *artifacts* listed in the
result, so it must run against the directory the run wrote.

---

## Chinese text looks like `??????`

**Symptom**: garbled output, `input.notes` mentions `decoded as gb18030` or
`fallback to latin-1`.

**Cause**: a GB18030/GBK file was decoded with the wrong codec, or a UTF-8 file was
re-decoded.

**Repair**: citefix tries UTF-8-sig → UTF-8 → GB18030 → Big5 → UTF-16 → Latin-1 and
records which one worked. If the note says `fallback to latin-1`, the file is really
in an encoding it could not identify: convert it to UTF-8 first. Never hand a
mojibake file to the tool and trust the result.

---

## `unknown_author_year` on a Chinese manuscript

**Symptom**: `（张三等，2019）` does not resolve.

**Cause**: author-year matching is surname + year. A Chinese citation gives 张三 and
the record may hold `张三` (matches) or `ZHANG San` (does not).

**Repair**: add the Chinese form to the record's `authors`, or use a numeric style.
Transliteration is deliberately not attempted (see `SKILL.md` §7).

---

## `library_uncited.bib` is empty but records are missing from the list

**Cause**: the records are not uncited — they are *unparsable* and were dropped
before clustering. Check `input.notes` and `uncertainty` for `library_problem` /
`partial_parse` entries.

**Repair**: fix the malformed entry in the source file. A malformed BibTeX entry
(`unterminated_entry`) is recovered by resuming at the next `@`, so one bad entry
does not swallow the file, but it is still reported.

---

## A docx manuscript comes back as markdown

**Cause**: by design. The DOCX reader extracts paragraphs (with heading styles) and
the deliverable is emitted as markdown/txt, because rebuilding a DOCX that preserves
tables, fields and inline formatting is a different job from citation management.

**Repair**: paste the markdown manuscripts back into the DOCX template, or convert to
`.md` before the run. The limitation is printed in `gaps`.

---

## Supported, but with limits

| Input | Limit |
|-|-|
| multi-column PDF | reading order is approximated; citations may swap columns |
| scanned PDF | refused (no OCR) |
| RIS/EndNote | type codes outside the common set fall back to `other` |
| CNKI text export | entries without a `[X]` type tag are parsed as `partial` |
| CSV | an unmapped header is reported, never guessed |
| LaTeX | `\cite` families and `thebibliography` are supported; `biblatex` `\autocite` is treated as a cite command, generated `.bbl` files are not read |
| 50-file / 2 MB skill limit | not an issue: 24 text files, ~0.6 MB |

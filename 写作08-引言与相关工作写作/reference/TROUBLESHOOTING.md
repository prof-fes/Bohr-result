# TROUBLESHOOTING — symptom, cause, exact repair

Everything below was hit while building this skill; the repair is the one that worked,
not the one that sounds reasonable.

## The run says `failed`

**`no readable material`** — the case declared nothing this skill can read.
Repair: check `contract --input CASE`; the `material` table lists what was found with
its role and format. If a `paper` field points at a file that exists but is empty,
`docs[].chars` is `0`.

**`the case names material that is not present: X`** — the declared path did not
resolve. The skill deliberately does **not** fall back to another file, so the repair is
to fix the case or the materials, not the skill. Relative paths are resolved against
the case directory first, then the input root; Windows separators and `..` are handled.

## The run says `partial`

**`no reference list could be read`** — the paper has no References section, or it has
one that could not be split into entries. Repair: supply the bibliography as a `.bib`
next to the case (a `bibliography` / `references` field in `case.json` is honoured) and
re-run; the records from the `.bib` are merged with whatever was parsed.

**`numeric citation markers could not be matched … attribution is paragraph-scoped`** —
the reference list is alphabetical with no `[n]` prefixes, or the PDF lost the bracket
glyph so `[13]` arrived as `[ 13`. Repair: give the reference list its numbers (a
numbered list parses as explicit numbering), or use a text/Markdown version of the
paper. With no usable markers the writer still cites works whose surname appears in the
sentence — it just cannot claim which sentence is *about* which work, and says so.

**`N reference entries have incomplete metadata`** — `reference.metadata_missing` reports
an entry without authors, year or source. Repair: fix that entry in the source list
(authors are usually lost when a line starts with a title), or add the missing field in
a `.bib`.

**`no contribution could be bound to evidence`** — the paper's contribution sentences
matched no figure, table, metric, experiments paragraph or section. Repair: nothing to
fix in the skill; add the paper's numbers to the material, or use the `contributions`
field of the contract to see exactly which claims were unbound
(`claims.json → unbound_claims`).

**`the document has no detectable section structure`** — no headings matched. The
Introduction is then read from the whole document, which is honest but weak. Repair:
provide a Markdown/text version, or add `# Introduction` style headings.

## The output reads badly

| Symptom | Cause | Repair |
|-|-|-|
| related work is mostly "Work by X studies <title>" | the paper's citing sentences were too fragmentary to reuse, or every sentence cited several works | use a cleaner text layer; check `claims.json → sentences[role=work].origin`, `composed` means the title fallback fired |
| a group has one work | the source's subsection yielded fewer than two members and the fold found no neighbour | extend `cues.METHOD_FAMILIES` (see `GROUPING.md`), or accept it: the group is reported with a note |
| the gap reads "a restricted scope of application" | the paper's own limitation sentence named no sharper kind | add trigger words to `axes.LIMITATION_KINDS`, or accept it: it is what the paper actually said |
| every paragraph ends with the same comparison | the groups differ on nothing measurable | check `related_work_matrix.csv`: if `data` and `result` are `not reported` everywhere, the source has no comparison dimension to offer |
| the background is one sentence | only one problem statement survived the cliché/structure filters | check `claims.json → claims[kind=problem]`; a paper whose introduction states no constraint cannot have a background written from it |
| Chinese punctuation has spaces after `。` | template joined sentences with a space | fixed in `Paragraph.text()`: zh joins with `""`; if it reappears, that method is the place |

## The verification fails

| Check | Usual cause | Repair |
|-|-|-|
| `V05` marker does not resolve | a draft was edited after `run` and a number added | re-run `run`, or fix the marker; the reference list is numbered by first appearance |
| `V07` contribution without evidence | `claims.json` was edited | re-run; the binding is regenerated from the paper |
| `V11` quotation not found | the quote has characters the source does not (ligatures, hyphenation) or the source path moved | keep the source path reachable; ligatures are repaired at read time (`ingest._clean_pdf_text`) |
| `V12` number not traceable | a model rewrite introduced a number, or a reused sentence carried citation debris | the offender is in the failure detail; drop it, or add the metric to the material |
| `V13` cliché | a rewrite opened with one | rewrite the opener: name the constraint instead |
| `V14` internal id leaked | a draft pasted `W03` / `GAP2` | remove; ids belong in the ledger, not the prose |
| `V19` status `ok` with failures | an artefact was edited after the run | re-run, or set the status honestly |
| `V22` metadata hidden | entries lack author/year/source but the run claimed `ok` | re-run after fixing the list |

## Practical notes

* **Exit codes** — `3` is not an error: `partial` means the deliverable exists and the
  reasons are named. Branch on the code, not on stderr.
* **Re-running is safe** — every artefact is overwritten, and `selftest` asserts
  byte-identical output across two runs on the same input.
* **`__pycache__`** — set `PYTHONDONTWRITEBYTECODE=1` when running inside a directory
  that gets submitted; the platform's precheck rejects cache directories.
* **Windows** — `python` may be the Store stub; call the interpreter explicitly. Console
  encoding: set `PYTHONUTF8=1` before running so the report prints Chinese.
* **A very large PDF** — extraction is linear in content-stream size; a 300-page
  appendix will still work but the appendix debris is filtered by
  `ingest._looks_like_debris`, so expect the reference list to be the bottleneck.

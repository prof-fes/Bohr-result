# DESIGN — why the skill is split this way

The deliverable is prose, so the first temptation is to write prose directly. That is
also how generated introductions end up with sentences nobody can trace. The design
below puts a **ledger** between the material and the prose, and never lets the writer
read the raw material after the ledger exists.

```
                 ┌──────────────┐
  case.json ───▶ │   ingest     │  documents, blocks, material ledger
  paper.pdf      └──────┬───────┘
                        ▼
                 ┌──────────────┐
                 │  sections    │  section tree, figures, tables, numbers, references
                 └──────┬───────┘
             ┌──────────┴───────────┐
             ▼                      ▼
      ┌─────────────┐        ┌─────────────┐
      │  refwork    │        │  claims     │  own claims + evidence binding
      │  (records)  │        └──────┬──────┘
      └──────┬──────┘               │
             ▼                      │
      ┌─────────────┐               │
      │   works     │  works, mentions, citation mapping (with confidence)
      └──────┬──────┘               │
             ▼                      │
      ┌─────────────┐               │
      │    axes     │  groups, comparison matrix
      └──────┬──────┘               │
             ▼                      ▼
      ┌──────────────────────────────────┐
      │              gaps                │  derivation + fill, each with quotes
      └──────────────┬───────────────────┘
                     ▼
      ┌──────────────────────────────────┐
      │              draft               │  prose, with citation placeholders
      └──────────────┬───────────────────┘
                     ▼
      ┌──────────────────────────────────┐
      │   pipeline (resolve citations)   │  numbering by first appearance, artifacts
      └──────────────┬───────────────────┘
                     ▼
      ┌──────────────────────────────────┐
      │              verify              │  re-reads files from disk, 25 invariants
      └──────────────────────────────────┘
```

## The four decisions that matter

### 1. Reading and deciding are separate functions

`ingest` and `sections` know nothing about writing; `analyze` knows nothing about
files in the output directory. That is what makes `contract` and `analyze` safe: they
cannot damage an output directory, and a reviewer can inspect the evidence before
reading a single drafted sentence.

### 2. A citation is bound before it is printed

Two identities are kept apart on purpose:

* the **record** — what the reference list says a work *is* (authors, year, title, venue);
* the **mention** — the sentence in the paper that says what the work *did*.

A mention is tied to a record through the paper's own citation markers, and the
mapping has to **prove itself** before it is used (`works._numeric_confidence`): the
reference list may be explicitly numbered, the numbers may first appear in ascending
order, or the citing sentence may share a surname or title word with the entry. If
none of the three holds, the mapping is marked unverified and the writer drops to
paragraph-scoped attribution. Misattributing one sentence to the wrong paper is the
worst failure this skill can produce, so the default is silence, not a guess.

### 3. Citations are numbered by *this* text, not by the source

`draft` writes markers as placeholders (`\x01W03\x01`) and only `resolve_citations`
turns them into `[3]` or `(Smith et al., 2017)`, after the whole draft exists, in order
of first appearance. This is why a reference-list entry lost by a PDF cannot shift
every number: the deliverable's numbering is a function of the deliverable.

### 4. The verifier does not trust the run

`verify` opens the files that were written, parses them, and compares them with
`claims.json`. It cannot see the objects `run` held in memory, so an artefact edited by
hand after the run — or a sentence that lost its citation during a model rewrite — fails
a named check. `V19` then refuses to let the run keep the status `ok`.

## Module map

| Module | Responsibility | Explicitly not responsible for |
|-|-|-|
| `ingest` | case resolution, encoding, block model, material ledger | interpreting the blocks |
| `sections` | heading/section tree, captions, metrics, reference-entry splitting | deciding what a section *means* |
| `refwork` | one reference entry → one `record.Record` | rendering, dedupe policy |
| `works` | works, mentions, citation mapping, coverage classes | grouping |
| `axes` | groups by axis, comparison matrix, limitation kinds | writing |
| `gaps` | gap derivation (3 kinds) + fill binding | phrasing |
| `claims` | own claims, evidence binding, contribution list | prose |
| `draft` | prose composition, cliché and plausibility gates, citation placeholders | reading files |
| `pipeline` | analyze/run, artefact writing, contract routing, report | correctness of the artefacts |
| `verify` | 25 invariants on the files as written | repairing anything |

Vendored, unchanged, and credited in `reference/VALIDATION.md`: `style` (citation
rendering for GB/T 7714, APA, IEEE, Vancouver, Nature, Harvard, ACS), `refparse`
(typed reference-list parsing), `record` (the bibliographic record), `pdftext` (a
stdlib PDF text extractor), `textutil` (encoding, sentence splitting, similarity) —
plus two documented additions to `textutil` (`content_signature`, `coverage_ratio`,
`read_utf8`, `read_json`).

## Two deliberate asymmetries

**Reuse over paraphrase.** The rule layer prefers the paper's own wording, marked
`origin: reused` with its span, over a rule-generated paraphrase. A paraphrase risks
moving the claim; a reused sentence cannot. The model layer exists to improve that
prose, and `check` exists so it cannot improve it *into* a fabrication.

**Silence over a guess.** Every fallback in this skill is a way of saying less, not a
way of saying something plausible: an unverified mapping drops to paragraph scope, an
unbound contribution is left out, a gap with no answer is marked open, a number not in
the ledger fails the run. The status field is the release valve: `partial` with a
reason is a success of the design, not a failure of the run.

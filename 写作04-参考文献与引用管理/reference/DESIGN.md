# Design: why the pipeline is ordered this way

## The one invariant

> The reference list is a function of the text.

Everything else is a consequence. A citation marker is not a decoration on a
sentence; it is a pointer into a table that has exactly one row per cited work. If
two places disagree about that table — the text says `[3]`, the list says the third
entry is a different paper — then at least one of them is wrong and the paper is not
submittable. So the design does not "fix the numbers"; it recomputes the table from
the text and re-derives every number from it.

That invariant forces the order in `pipeline.Run`:

```
read  →  dedupe  →  resolve  →  order  →  assign numbers  →  rewrite  →  audit  →  verify
```

* **dedupe before numbering**, because merging two records changes how many numbers
  exist. Numbering first would renumber into a table that is about to shrink.
* **resolve before order**, because the order is the order in which works are first
  *cited*, which requires knowing which work each marker points at.
* **rewrite after ordering**, because a marker's new text depends on the number and
  the carrier, and both are known only then.
* **verify last, from disk**, because a verifier that reads the in-memory objects
  only checks that the program is self-consistent — not that the file is right.

## The span model

Every block in the manuscript carries `start`/`end` offsets into the untouched source
text, and `block.text` **is exactly** `source[start:end]`. A marker's offset inside a
block plus the block's start is therefore its offset in the file, and a rewrite is a
splice, not a re-serialisation. Two consequences matter:

1. Nothing outside a marker can move. The `conservation` check turns this from a
   promise into a measurement: strip every marker from source and output, and the
   remaining prose must be byte-identical.
2. `verify` can re-open the source file and assert `source[start:end] == before` for
   every entry in the change log. A log that has drifted from the document fails.

This is why the block splitter is written to produce exact slices rather than tidy
strings: `_split_lines` computes the whitespace-trimmed bounds *first* and slices the
source, instead of stripping a copy.

## Five input families, one record model

BibTeX, RIS, EndNote tagged, CSV/TSV, CSL-JSON — plus *rendered* reference lists in
GB/T 7714, IEEE, Vancouver and APA shapes. All of them normalise into one
`Record` with the same field names and an explicit place for what did not fit:

* `raw_fields` — the source fields as they were written;
* `unmapped` — fields the model has no slot for, kept rather than dropped;
* `fields_from` — which source a value came from, after a merge;
* `parse_quality` — `full` / `partial` / `failed`, per record.

The rendered-list parsers exist for two reasons. A case may ship only the list at the
end of the manuscript (very common), and the round-trip check needs to read back what
the renderers wrote. The second use is the stronger one: it converts "the format
conversion kept the DOI" from a claim into a test.

## Deduplication: explainable, not clever

The temptation is a fuzzy matcher. The problem is that the interesting failures are
*false merges*: two different papers by the same group, a 2019 paper and a 2023
survey of it, two works that share a generic title. So the engine is built around
refusal:

* blocking keeps recall without quadratic noise;
* five component scores stay separate (title, authors, year, venue, identifiers) and
  are printed per pair, so a reviewer can see the evidence instead of a number;
* guards reject the classic false merges before the threshold is even consulted;
* **every rejected near-miss is reported with its reason**, because the negative
  decisions are the evidence that the rule is not "merge similar strings".

Details and worked examples: `DEDUPE_RULES.md`.

## Styles are data

Each target style is a `Style` spec (kind, sort order, author truncation, et-al
token, dash, case) plus a renderer that returns `(text, fields_used,
missing_fields)`. The missing list is part of the result: an entry rendered without a
volume is a defect the reviewer must see, and no value is invented to hide it.

`get_style` normalises the way people write style names (`APA 7`, `apa7`, `APA-7th`,
`GB/T 7714-2015`, `gbt7714`, `国标`), because the style in a case file arrives as
free text.

## Placement is a suggestion engine

The placement audit never edits. Moving a citation is an authorial decision, and an
agent that silently relocates citations is worse than one that lists the candidates.
So the module returns findings with the evidence a human needs: the sentence, the
marker, the claim type, the anchor it most plausibly belongs to.

One deliberate precision choice: sentences that report the paper's own results
(`we propose`, `our method`, `本文`, `本研究`) are **not** flagged as unsupported
claims. Without that filter the audit fires on every results paragraph, and an audit
that always fires is ignored.

## Failure is a status, not an exception

Every stage can degrade:

| Stage | Degradation | Where it shows |
|-|-|-|
| read | unreadable / empty manuscript | `status: failed`, exit 2 |
| read | PDF text layer lost the brackets | `status: partial` + reason |
| parse | entry could not be parsed | `parse_quality: partial/failed`, `uncertainty` |
| resolve | number or key has no record | marker left byte-identical, listed in `numbering.unresolved` |
| dedupe | ambiguous pair | `review` decision, reported, not merged |
| render | field missing | `missing_fields` per entry, `completeness` in verification |
| verify | a check fails | `status: partial`, the failure is named, exit 4 |

No stage invents data to avoid a `partial`. A partial run with an honest reason is a
usable result; a silent success that guessed is not.

## What was deliberately left out

* **OCR.** A scanned PDF is refused, not guessed.
* **Transliteration** between Chinese and Latin author names. Linking 张三 to "Zhang"
  needs a name authority file, and a wrong link merges two people.
* **Entailment.** `support` measures shared vocabulary, not whether the cited paper
  actually supports the sentence. It ranks, it does not certify.
* **Automatic citation insertion.** The audit says where a citation is missing; it
  does not pick one, because picking one is the author's job.
* **A GUI or a database.** The deliverable is files; the contract is `result.json`.

# Anchors: format, normalisation, and what each check proves

An anchor is the only part of a note that is mechanically true or false. This
file says exactly what an anchor is, how text is compared, and what a failure
means.

## 1. Format

```jsonc
{
  "page": 3,                       // physical page number, 1-based
  "block_id": "p3_b7",             // stable for this PDF: page 3, block 7
  "bbox": [72.0, 480.2, 497.0, 512.8],   // PDF user space, origin bottom-left
  "span": [412, 561],              // optional: character range inside the block
  "quote": "We propose a new simple network architecture, the Transformer, …"
}
```

* A **block anchor** has `page` + `block_id` (+ `bbox`) and no `span`. It says
  "this text is on this page, in this block".
* A **sentence anchor** also has `span` + `quote`. It says "these characters of
  that block are this sentence". Notes use sentence anchors; section headings
  and knowledge points use block anchors.

Only `block_id` is load-bearing. `page`, `bbox` and `span` are conveniences that
the verifier cross-checks; when they disagree with the block, the block wins and
the disagreement is reported.

## 2. Normalisation

One function (`notes.model.norm`) is used on both sides of every comparison:

1. NFKC — full-width punctuation and ligatures (`ﬁ` → `fi`) collapse;
2. curly quotes → straight;
3. a hyphen at a line break inside a word is removed, and whitespace around it
   dropped (`infor-\nmation` → `information`);
4. runs of whitespace collapse to one space; the ends are stripped.

Nothing else. No lowercasing, no stemming, no approximate matching by default.
So "the quote is in the block" means the sentence the note shows is the sentence
on the page, minus typographic noise. A case-only difference would fail — which is
correct, because a note that changes the case of a technical term has changed the
term.

When exact normalised matching fails, the verifier retries with all whitespace
removed (`squash`). That rescues a quote that was re-wrapped across a line break
without accepting a paraphrase: the characters still have to be identical.

## 3. What each check means

| Check | Passes when | A failure means |
|-|-|-|
| `page` | the block exists on the page the note claims | the pointer is off by a page — often a real extraction bug |
| `block` | `block_id` exists in a fresh parse | the id belongs to another file, or the note was edited by hand |
| `quote` | normalised quote is a substring of the block | the sentence is not on the page as written |
| `span` | `block_text[start:end]` normalises to the quote | the sentence is there but the range is wrong |
| `bbox` | the box is inside the page media box | geometry from another page, or a corrupted value |
| `heading` | the section title matches its heading block | the section was renamed or the heading moved |
| `partition` | every non-heading block belongs to exactly one section, and no section cites a block that is not in the document | the section split is not a partition — a block was lost or double-counted |
| `reproduced` | a second parse yields the same section boundaries | the split is not deterministic, or the file changed |
| `numbers` | every number in a claim appears in that claim's evidence | the note invented or drifted a number |

The `partition` and `reproduced` checks are what make "the section split can be
audited" true rather than aspirational: they are claims about the *process*, not
just about the text.

## 4. Outcomes and repairs

| `status` | Meaning | What `--fix-relocated` does |
|-|-|-|
| `ok` | everything checks out | — |
| `relocated` | the quote exists, at another page/block | rewrites `page`/`block_id` to the found location, drops the stale `bbox`, then re-verifies |
| `span_mismatch` | quote is in the block, at another range | not repaired automatically: the sentence is right, the citation is imprecise |
| `page_mismatch` | block exists, on another page | reported; a page-only error is not auto-fixed |
| `block_missing` | the block id is not in the document | reported; if the text is found elsewhere it is `relocated` instead |
| `quote_mismatch` | the quote is nowhere in the document | reported; this is the case a reviewer must look at |

Repair is deliberately narrow: it only fixes a pointer when the *text* proves
where the text is. Anything that needs judgement stays in the report.

## 5. Reading a verification report

```bash
python3 scripts/notes_builder.py verify --notes output/notes.json --pdf paper.pdf
```

```jsonc
{
  "status": "pass",
  "anchor_total": 470, "anchor_ok": 470, "anchor_precision": 1.0,
  "relocated": 0, "span_mismatch": 0, "page_mismatch": 0,
  "block_missing": 0, "quote_mismatch": 0,
  "claims": 96, "claims_with_evidence": 96, "claims_numbers_ok": 41,
  "partition": {"blocks_non_heading": 208, "assigned": 208, "unassigned": 0,
                "overlap": 0, "ok": true},
  "headings": {"checked": 25, "ok": 25},
  "reproduced": {"equal": true}
}
```

Two numbers to look at first on a new paper:

1. `anchor_precision` — below 1.0 means at least one pointer is wrong.
2. `partition.unassigned` — a value above ~2% means text fell out of the
   section structure (usually a heading the extractor missed).

`partition.ok: false` with `overlap > 0` means a block was claimed twice, which
is a bug in the splitter, not in the note.

## 6. Why anchors are cheap enough to use everywhere

An anchor costs one page number, one block id and one span. Verification is a
dictionary lookup and a substring test per anchor — 470 anchors verify in well
under a second on a 15-page paper. So there is no reason to have an unanchored
claim: the cost of a citation is negligible next to the cost of being wrong.

## 7. Anchors in `notes.md`

`[p3·p3_b7]` — page 3, block `p3_b7`. The block id alone would do; the page is
there so a human can turn to it without a lookup. Every claim line in
`notes.md` ends with one or more of these tags, and `evidence.jsonl` maps each
one to its quote and box.

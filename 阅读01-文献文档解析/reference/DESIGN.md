# Design notes: the algorithms, and what they replace

This file exists so the next person can argue with a decision instead of
re-deriving it. Each section names the failure it prevents.

---

## 1. Why a lazy object parser

A PDF parser reads an object by recording a byte offset and jumping there. The
naive implementation tokenises from that offset to the end of the file and keeps
the tokens in a list, then parses the first object out of it.

On a 2 MB paper that is roughly a million tokens **per object**, and a page
references hundreds of objects. Measured on a real file: one page took
**266 seconds**. Making the token stream lazy — pull only what the parser needs,
buffer at most three tokens for `num gen R` lookahead — took the same page to
**0.08 s**, a factor of 3000.

Nothing else in the engine mattered until that was fixed, which is why it is
listed first.

## 2. Why inline images are stripped before tokenising

`BI <dict> ID <binary> EI` embeds raw image bytes inside the content stream. That
binary contains `(`, `<`, `%` and `>>` by chance, all of which are meaningful to
a tokenizer. One inline image can turn the rest of the page into garbage.

The scrubber scans for `BI` as a *standalone token* (so the word `BIDIRECTIONAL`
inside a text string is not a match), then for a matching `ID`, then for an `EI`
that is followed by whitespace. Everything between is dropped.

## 3. Why the font program is the last resort for Unicode

The mapping chain is: `/ToUnicode` → `/Differences` → declared base encoding →
the embedded program → nothing.

The last two matter more than they look. pdfTeX subsets often declare **no**
`/ToUnicode` and **no** `/Encoding` on math fonts, and writer subsets ship a
Type 1 `/Encoding` array that lists only the glyphs actually used. Reading that
array is the difference between `d^{2}` and `d==`.

Two rules keep this honest:

* if a font *did* declare a mapping, a code missing from it means "no Unicode
  identity" — it is dropped and counted in `unmapped_glyph_codes`;
* only when nothing at all declared a mapping may a byte be read as Latin-1.

The difference is measurable: on a real BERT preprint the character-multiset
error went from **0.19 % to 0.00 %** once the font-program path was added, and
that 0.19 % was exactly the `∈`, `⟨`, `⟩`, `·`, `≥`, `∅` in the equations.

## 4. Why rows are grouped by box overlap, not baseline distance

Superscripts break baseline clustering. A raised 0.42 em run sits 4.2 pt above a
10 pt body baseline, which is more than the ~3.4 pt tolerance that keeps
adjacent text lines apart. Any threshold wide enough to catch the superscript
also merges the line above it.

Box overlap separates them cleanly: a superscript box still overlaps its own
line's body, while two text lines of normal leading share no vertical extent at
all. The rule is "join the row whose box this glyph overlaps by at least 50 %",
and it is what makes `score = 1 - ^{k}` come out as one line.

## 5. Why spaces are measured on the advance box, not the ink box

A glyph's ink box for `i` is narrow; its advance is not. Measuring the gap
between ink boxes makes `i` look far from `d`, which inserts a space inside
`Bidirectional` — a bug that is invisible in a word count and fatal in a search.

The interpreter therefore records `x0` and `x1 = x0 + advance`, so the gap
between two glyphs is the real inter-character spacing. Word spaces sit at
0.25 em, letter pairs at 0–0.06 em, and the divider is 0.16 em.

One consequence worth knowing: a row is split at a *gutter only*, never at
"any wide gap". Splitting on gaps shreds a table row into one line per cell,
which destroys the table before the table detector ever runs.

## 6. Why the gutter profile is normalised by its own peak

A gutter is a vertical band of white space. The obvious test — "no ink here" —
fails on every paper whose title spans both columns, and the obvious
workaround — "measure the ink per x band over the page height" — fails on every
page that is only partly filled, because then no band looks empty.

Normalising the profile by its own busiest bin fixes the scale problem: a full
column reads ~1.0, a gutter reads 0.15–0.2 even when a title crosses it. Three
additional conditions remove the remaining false positives:

* a gutter must be at least one em wide (table cell gaps are narrower);
* it must be flanked by real ink on both sides (this kills the ragged right
  margin of a single column);
* both sides must occupy the same vertical range, and that range must be at
  least six lines tall (this kills a four-across author grid on a title page).

Before these guards, a two-column paper merged its columns into single lines and
per-line text similarity sat at 0.67; after them it reaches 0.98–0.99.

## 7. Why the reading order is a recursive XY-cut with vertical cuts first

Column order is not a sort. A page is a tree: full-width title, then two
columns, then a full-width figure, then two columns again. Flattening it by
`(y, x)` interleaves the columns; flattening it by `(x, y)` puts the figure in
the middle of a paragraph.

The XY-cut splits the region with the widest empty band, recursing. Vertical
cuts win ties because a gutter that spans the region is a stronger signal than a
paragraph break that happens to line up across columns — cutting vertically
first is what makes a two-column page read "left column to the bottom, then
right column" instead of "both columns, line by line".

## 8. Why tables are detected twice

Two idioms dominate scientific PDFs and they need different algorithms:

* **ruled** — stroked lines or thin filled rectangles form a grid. Cluster the
  rules into x and y edges, bin the glyphs into cells. Cells keep a `bbox`.
* **booktabs** — two or three horizontal rules and nothing else. There is no
  vertical line to find, so column boundaries must be inferred from *shared
  whitespace*: a gap that every line in a run leaves open at the same x.

The whitespace detector judges **adjacent pairs** rather than whole runs. A run
is broken locally by one bad neighbour instead of poisoning the table, which
fixes the case where a caption above a table swallowed the first rows.

The gap floor scales with the body size (0.85 em). Without it, justified prose
has enough common gaps to look like a three-column table.

## 9. Why headings need two signals

Type size alone misses numbered headings that are set in body size; numbering
alone misses unnumbered headings like "Abstract". Combining them, with a
hierarchical fallback to size rank when there is no number, handles both.

The gate that matters is negative: a candidate ending on a function word
(`the`, `of`, `to`, …) is a wrapped sentence, and is rejected. Without it every
bold line that happened to break mid-sentence became a section.

## 10. What this design deliberately does not do

* No clip-path evaluation. Text hidden by a clip is still extracted. Wrong in
  theory, right in practice: papers use clips for figures, and missing text is a
  worse failure than extra text.
* No LaTeX synthesis. Recognising a fraction needs the operator's bounding box
  and the baseline of its numerator, which is a rendering problem, not a
  parsing one. `notation` keeps every symbol and the sub/superscript structure;
  it does not claim to be typesettable.
* No cross-page table stitching. The two halves keep their own ids and pages, so
  a caller can join them deliberately and see what was joined.
* No OCR de-skew or binarisation. Whatever the host engine produces is what is
  reported, with the engine named.

## 11. Measurements used while tuning

Reproducible with `selftest` (fixture) and against public arXiv preprints
(`selftest` needs no network; the preprint numbers below were taken locally):

| Check | Before | After |
|-|-|-|
| Single pathological page, 13 k operators | 266 s | 0.08 s |
| Character-multiset error, two-column preprint | 1.06 % | 0.00 % (rotated stamp excluded by design) |
| Per-line text similarity, two-column page | 0.67 | 0.98–0.99 |
| Block coverage, single-column preprint | 0.96 | 0.99 |
| Heading false positives, two-column preprint | 417 | 34 |
| Self-test invariants | — | 22/22 |

The rotated arXiv stamp on the left margin is **excluded from the main flow on
purpose**; it is reported under `margin_text` with its angle. It accounts for
essentially all of the residual "missing characters" in the table above.

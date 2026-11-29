# Error catalog

How texwright reads the messages TeX actually emits, what it believes the root
cause is, and whether it repairs the file or only reports.

`R` = repaired deterministically · `W` = reported with a location and a
suggestion · `S` = symptom, folded into the cause above it.

## Structure

| message | cause | action |
|---|---|---|
| `Runaway argument?` | a brace group or macro argument never closes; TeX reads to the end of the file | `R`: the scanner knows which `{` opened and on which line; one `}` is appended to that line, then the file is recompiled. If the author meant to delete a `}`, the diff shows it. |
| `! Missing } inserted.` | as above, but TeX recovered | `R`: same scan; only line-anchored, never end-of-file |
| `! Too many }'s.` | a `}` has no partner | `W`: removing a brace changes scope, so the author decides |
| `! Missing \begin{document}.` | text before `\begin{document}` | `R` when the content is clearly a preamble item, otherwise `W` |
| `! LaTeX Error: \begin{X} on input line N ended by \end{Y}.` | environment mismatch | `W` with both environments and both lines |
| `! Emergency stop.` | a previous error aborted the run | `S`: never a cause |
| `! Fatal error occurred, no output PDF file produced!` | as above | `S` |
| `! TeX capacity exceeded, sorry [...]` | recursion or a runaway loop | `W`: the message names the sub-system; no automatic fix |

## Mathematics

| message | cause | action |
|---|---|---|
| `! Missing $ inserted.` | `_`, `^`, `\alpha` etc. outside math mode | `R` only for a single, simple token (`x_1`, `y^2`) — the token is wrapped in `$...$`; complex expressions are `W` |
| `! Double subscript` | `x_a_b` | `W` |
| `! Missing number, treated as zero.` | a length or counter argument is empty | `W`; usually a cascade of a broken table |
| `! Extra }, or forgotten $.` | math ended inside a group | `S` of the missing-math error |
| `! LaTeX Error: \eqref{...} has no label` / `\ref` undefined | dangling reference | `W` with the label name and the line of the `\ref` |
| `! LaTeX Error: Command \tag invalid in math mode` | mis-scoped tag | `W` |
| `! Package amsmath Error: \begin{align} used outside math mode.` | alignment environment inside text | `W` |

## Tables and floats

| message | cause | action |
|---|---|---|
| `! Extra alignment tab has been changed to \cr.` | a row has more `&` than the preamble declares columns | `W` at the table line, quoting the row; the author must decide which cell to move or drop |
| `! LaTeX Error: \begin{tabular} on input line N ended by \end{document}.` | missing `\end{tabular}` | `W` with both lines |
| `! Misplaced \noalign.` | `\toprule`/`\hline` outside a table row | `W` |
| `! Package siunitx Error: ...` | invalid `S` column content | `W` |
| `Overfull \hbox (...pt too wide) in paragraph at lines N--M` | content wider than the text block | `W`: reported, never hidden with `\resizebox` |
| `Overfull \vbox` | a float pushed past the page | `W`, usually harmless |
| `LaTeX Warning: Float too large for page` | a float exceeds the text height | `W` |

## Packages, classes, fonts

| message | cause | action |
|---|---|---|
| `! LaTeX Error: File \`booktabs.sty' not found.` | package absent from the installation | `R` when the `.sty` exists elsewhere in the project (copied next to the main file); `R` when a maintained replacement is known (`subfigure`→`subcaption`, `epsfig`→`graphicx`); otherwise `W` with `tlmgr install <name>` |
| `! LaTeX Error: File \`journal.cls' not found.` | template class not installed / not copied | `R` when present in the project tree; otherwise `W` |
| `! LaTeX Error: Unknown option \`foo' for package \`bar'.` | option not defined by the installed version | `R`: the option is removed from that `\usepackage` line, the rest are kept |
| `! Undefined control sequence.` | command not defined by any loaded package | `R` when the provider is unambiguous (`\toprule`→booktabs, `\cref`→cleveref, `\citep`→natbib, `\includegraphics`→graphicx, `\mathbb`→amssymb, …); otherwise `W` |
| `! Package fontspec Error: The font "X" cannot be found.` | font not installed on this machine | `W` with the font name; suggests XeLaTeX/LuaLaTeX and a font package |
| `LaTeX Font Warning: Font shape ... undefined` | silent substitution | `W` |
| `! LaTeX Error: Command \foo already defined.` | package conflict / load order | `W` |
| `Package hyperref Warning: Token not allowed in a PDF string` | command in a section title | `W` |

## Encoding and engines

| message | cause | action |
|---|---|---|
| `! Package inputenc Error: Unicode character 中 (U+4E2D) not set up for use with LaTeX.` | CJK text under pdfLaTeX | `W`: the case needs XeLaTeX + `ctex`/`fontspec`, or the character must be replaced; the text is not mangled |
| `! Package fontspec Error: The font ... has no glyph` | missing glyph in the chosen font | `W` |
| `Missing character: There is no X in font` | silent drop of a glyph | `W` |
| `! I can't find file \`main.tex'.` | wrong working directory | `R`: the driver always runs in the directory of the main file |

## References and bibliography

| message | cause | action |
|---|---|---|
| `LaTeX Warning: Reference \`sec:x' on page N undefined.` | no matching `\label`, or the aux file is stale | `W` if the label truly does not exist; a rerun is scheduled when it does |
| `LaTeX Warning: Citation \`key' on page N undefined.` | key not in the `.bib`, or BibTeX/Biber did not run | `R` for the missing pass (the driver runs BibTeX/Biber and recompiles); `W` for a genuinely missing entry |
| `LaTeX Warning: Label \`x' multiply defined.` | duplicate `\label` | `W` with every defining line |
| `Package natbib Warning: Citation ... undefined` | as above | `W` |
| `I couldn't open database file refs.bib` (BibTeX log) | wrong `\bibliography` name or missing file | `W` with the path it tried |
| `Warning--I didn't find a database entry for "key"` (BibTeX log) | missing entry | `W` |
| `LaTeX Warning: There were undefined references.` | summary line | `S` |

## Template and layout

| message | cause | action |
|---|---|---|
| `\maketitle` with no `\title` / `\author` | required fields absent | `R` when the class is a known template class: an ASCII `TODO` placeholder is inserted and a gap is recorded |
| `! LaTeX Error: Environment X undefined.` | package not loaded or typo | `R` only when the provider is unambiguous; otherwise `W` |
| `! LaTeX Error: \caption outside float.` | `\caption` outside a float | `W` |
| `! Package caption Error: ...` | caption package conflict | `W` |
| `LaTeX Warning: No \author given.` | title page without author | `W` |

## What is deliberately not repaired

* a table row with the wrong number of cells (which cell belongs where is
  semantic);
* a duplicate label (which one should be renamed is semantic);
* a number or unit that contradicts the prose;
* an overfull box (shrinking is hiding);
* a missing figure (a labelled placeholder is shipped, never a fake chart);
* an undefined citation key (inventing a reference is fabrication).

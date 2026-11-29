# Example: compose a manuscript from materials

```bash
SKILL=/skills/weekly-skill bash run.sh
```

The case ships three materials and no `.tex`:

| material | used for |
|---|---|
| `notes.md` | title, sections, paragraph text, a pipe table, a bullet list and an `[@key]` citation |
| `results.csv` | a second booktabs table with numeric alignment |
| `refs.bib` | the bibliography, copied into the deliverable and compiled by BibTeX |

Expected: `mode: compose`, a `main.tex` where every block is preceded by
`% src: <file>:<line>`, a compiled PDF when an engine is present, and
`status: ok` or `partial` (a TODO author placeholder is a recorded gap, not a
silent omission).  The example output in `expected/result_summary.md` is
explicitly an example, not an official case result.

The composer does not invent prose: it structures what the author supplied.
If a section has no material, it is simply absent and listed as a gap.

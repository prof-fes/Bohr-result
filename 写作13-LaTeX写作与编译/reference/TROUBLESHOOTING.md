# Troubleshooting

Symptom → cause → what to do.  Everything here was hit while testing this
skill on Windows with TeX Live 2026; the same classes of problem appear on
Linux.

## The environment

### `probe` finds no engine

`texwright` looks for `latexmk`, `pdflatex`, `xelatex`, `lualatex`, `tectonic`
on `PATH` (and any `--tex-dir` given).  The evaluation image usually has a TeX
distribution; a bare container may not.

* If `pdflatex --version` works in a shell but `probe` does not see it, the
  `PATH` seen by the Python process differs.  Pass the directory explicitly:

  ```bash
  python3 "$SKILL/scripts/texwright.py" --tex-dir /usr/local/texlive/2026/bin/x86_64-linux probe
  ```

* Without an engine the run is still useful: static findings, the repair plan,
  the delivered `.tex` and the gap list are produced, and `status` is `partial`
  with the reason `no TeX engine on PATH`.  No PDF is fabricated.

### `I can't find the format file 'pdflatex.fmt'` or `texmf.cnf not found`

Seen on Windows when the TeX installation lives under a path with non-ASCII
characters (for example a Chinese working directory).  kpathsea cannot resolve
its own `texmf.cnf` and the engine cannot start, even though `pdflatex.exe`
exists.

Fixes, in order of preference:

1. install TeX under an ASCII path (`C:\texlive\2026`, `/usr/local/texlive`);
2. expose the same tree through an ASCII path (an NTFS junction or a symlink)
   and run the binaries through that path;
3. move the build tree to an ASCII path and keep only the sources in the
   non-ASCII directory.

The build tree this skill creates under `--work` is where the engine runs, so
option 3 is enough when the TeX installation itself is ASCII.

### `latexmk` fails but `pdflatex` works

`latexmk` is a Perl script on most distributions.  If Perl is missing or the
wrapper cannot find its script, drive the engine directly:

```bash
python3 "$SKILL/scripts/texwright.py" build --input /input/case.json \
  --out /app/output --no-latexmk
```

The fallback runs the engine pass by pass, calls BibTeX/Biber between passes and
stops when the log stops asking for a rerun.

## Missing packages and classes

`! LaTeX Error: File 'booktabs.sty' not found.` — three cases:

1. **The file exists in the project but not next to the main file.**  The skill
   copies it (`copy_local_package`).  If you are doing this by hand:
   `cp styles/journal.cls .` and rerun.
2. **A maintained replacement exists.**  The skill substitutes `subfigure` →
   `subcaption`, `epsfig` → `graphicx`, `times` → `mathptmx`, `caption2` →
   `caption`.  The substitution is recorded in `changes[]`.
3. **The package is genuinely not installed.**  Recorded as a gap with an
   install hint.  Install and rerun:

   ```bash
   tlmgr install booktabs caption siunitx   # TeX Live
   # or, without a working tlmgr, unpack the package archive into texmf-dist
   ```

   In an offline image, look for a local `texmf` tree or a `.sty` in the
   project before concluding the case is unsolvable.

`! LaTeX Error: Unknown option 'utf8x' for package 'inputenc'.` — the installed
version does not define the option; the skill removes just that option and keeps
the rest of the list.

## Compilation

### It keeps failing on the same error

The repair is applied once per signature.  If the second compile returns the
same error, the skill stops instead of looping and reports the error as
unresolved (status `partial`).  Two common reasons:

* the fix needs a semantic decision (which cell to drop, which label to rename);
* the error is a cascade reported at a line far from the cause — read
  `diagnosis.root_causes`, not the last log line.

### `Extra alignment tab has been changed to \cr`

A row has more `&` than the preamble declares columns.  This is not repaired:
which cell belongs elsewhere is an editorial decision.  The report quotes the
row and the declared column spec; fix it in `main.tex` and rerun.

### Overfull boxes

Reported, never hidden.  `\resizebox`, `\small` and negative `\hspace` make the
warning disappear while making the table unreadable.  Prefer `tabularx`,
`siunitx` `S` columns, or a deliberate `\multicolumn`.

### Compile timeout

Default 180 s per pass.  A pathological document (infinite macro recursion,
`\loop` without exit) hits the timeout; the partial log is kept and the status
says `timed out`.  Raise `--timeout` only when the document is known to be
slow, not to paper over a hang.

## Inputs and contracts

### The case has no `.tex` file

Compose mode.  Markdown headings become sections, pipe tables and CSV files
become booktabs tables, `.bib` becomes `\bibliography`.  Every block is
preceded by `% src: file:line`.  If the materials have no prose at all the
status is `partial` and the gap says so; a compilable skeleton is still
delivered.

### A declared material is missing

`input.missing_declared` lists it and a gap is recorded.  The run continues with
what is present — a missing file is not a reason to deliver nothing.

### `output_contract.missing` is not empty

The case asked for a field name the skill could not route to a real artefact.
Read `output_contract.routes` to see what was tried.  Add a route in
`evidence.route_contract` only when a real artefact exists; do not fill the
field with prose.

### `verify` fails

`verify` re-reads `result.json` and checks every artifact hash, the deliverable
hash, the PDF claim and the failing checks `C01/C02/C03/C14`.  A failure means
the directory was edited after the run or the run lied; re-run `build` rather
than editing the JSON.

## Invocation

### `can't open file .../texwright.py`

The skill is installed at `/skills/weekly-skill`; use the absolute path:

```bash
SKILL=/skills/weekly-skill
python3 "$SKILL/scripts/texwright.py" build --input /input/case.json --out /app/output
```

If the path differs, locate it:

```bash
SKILL=$(dirname "$(find /skills /app -maxdepth 4 -name SKILL.md 2>/dev/null | head -1)")
```

### Exit codes

`0` ok · `3` partial (read `status_reasons`) · `2` failed · `4` verification or
selftest failure · `5` usage · `1` internal bug.  An agent can branch on these
without parsing prose.

### The input is a directory or a single file

`--input` accepts `case.json`, a directory (with or without `case.json`) or one
`.tex` file.  Relative paths inside `case.json` are resolved against the case
directory.

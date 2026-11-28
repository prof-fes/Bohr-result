---
name: paper-intro
description: Evidence-bound academic writing for the two sections every reviewer reads first. Reads a paper (PDF, markdown, LaTeX, DOCX, plain text or a case.json that points at one) together with its reference list, reconstructs the literature the paper cites, groups those works by comparison axis instead of by year, derives the research gap from what the cited work actually admits, binds every contribution to a figure, table, metric or experiment, and writes the Introduction and Related Work with a citation on every claim that needs one. Every sentence in the output carries the source span it came from in claims.json, and a verifier re-reads the written files from disk and refuses to pass a citation that does not resolve, a number that no evidence supports, a quotation that is not verbatim, or a contribution whose evidence disappeared. Use when a task asks to write / draft / 撰写 / 补写 / 改写 an Introduction, Related Work, 引言, 相关工作, 研究背景, 研究空白, 贡献表述 or literature review from a paper and its bibliography, or when a generated introduction must be checked against the paper it describes. Do NOT use it to answer questions about a paper, to translate one, or to write an introduction without any source material.
---

# paper-intro

An introduction fails in four ways, and none of them looks like bad grammar:

| Failure | What it looks like | What this skill does |
|---|---|---|
| **立不住 — the background is padding** | "In recent years, X has attracted widespread attention" and then a summary of the abstract | the background is built from the paper's own statements of a *constraint*; a cliché opener is rejected by the verifier (`V13`) |
| **分得清 — related work is a list** | one paragraph per paper, ordered by year, each a one-line abstract | works are grouped by a comparison axis, and every paragraph must contain a comparative move (`V15`, `V16`) |
| **说得实 — the gap is asserted** | "however, existing methods have limitations" with no citation | a gap needs two cited works that share a limitation, an uncovered setting, or a conflict, plus the sentence that proves it (`V09`) |
| **对得上 — contributions float** | three bullets nobody can trace to a figure or a number | every contribution is bound to evidence, and an unbound one is reported instead of shipped (`V07`) |

The whole design follows one rule: **no sentence about someone else's work without
the span it came from, and no sentence about this paper without the evidence that
backs it.**

---

## 1. When to use it, and when not to

Use it when the job is *writing a section from material*:

| Task shape | What you get |
|-|-|
| "Write the introduction for this paper" | `introduction.md` with 研究背景 / 相关工作 / 研究空白 / 本文贡献 |
| "Rewrite the related work, it reads like a list" | `related_work.md` with grouped comparison + `related_work_matrix.md` |
| "What gap does this paper actually claim?" | `gap_analysis.md`: the gap, the works it came from, the sentence that proves it |
| "Make my contributions match my results" | `contributions.md` + `contributions` table with evidence ids |
| "Add citations to my introduction" | every claim is bound; `citation_coverage.csv` lists what is cited and what is not |
| "Check this introduction against the paper" | `check --dir OUT`: 25 invariants, no rewriting |

Do **not** use it, and say so, when:

* the user asks a **question** about a paper ("what BLEU did they report?") — answer
  it from the text, do not write a section;
* there is **no source material**, only an instruction to write something: this
  skill's value is provenance, and without material there is none;
* the task is **translation or polishing** of an existing section — that is
  `paper-polish` / `paper-bilingual-translator`;
* the PDF is a **scan with no text layer** — `contract` will say the material is
  unreadable; ask for a text version.

## 2. Quick start

```bash
SKILL=/skills/weekly-skill            # where the evaluator installs the skill
CASE=/input/case.json                 # the harness input (file or directory)
OUT=/app/output                       # where the deliverable goes

# 0. what can this machine read?
python3 "$SKILL/scripts/introforge.py" probe

# 1. what does the case ask for? (materials, contract fields, language, style)
python3 "$SKILL/scripts/introforge.py" contract --input "$CASE"

# 2. the ledger only -- works, groups, gaps, claims.  Writes no prose.
python3 "$SKILL/scripts/introforge.py" analyze --input "$CASE" --out /app/work/analysis

# 3. write the deliverable
python3 "$SKILL/scripts/introforge.py" run --input "$CASE" --out "$OUT"

# 4. re-check what run wrote, from disk, without trusting it
python3 "$SKILL/scripts/introforge.py" verify --result "$OUT/result.json" --input "$CASE"

# 5. show one entry of the ledger
python3 "$SKILL/scripts/introforge.py" explain --result "$OUT/result.json" --id W03

# 6. does the install still hold?  (31 checks over nine generated fixtures)
python3 "$SKILL/scripts/introforge.py" selftest --out /app/work/selftest
```

Nothing to install: the reader, the grouping engine, the citation renderer, the
writer and the verifier are pure Python 3.8+ standard library. A PDF text layer is
read by a bundled extractor, and upgraded to `pdftotext` / `mutool` when present.

Exit codes: `0` ok · `3` partial (read `status_reasons`) · `2` nothing readable ·
`4` verification failed · `5` bad usage · `1` internal error.

## 3. What comes out

| File | Contents |
|-|-|
| `result.json` | **the contract**: `case_id`, `status`, `status_reasons`, `input`, `deliverable`, `counts`, `numbers`, `uncertainty`, `sources`, `changes`, `output_contract`, `artifacts`, plus one top-level key per field the case asked for |
| `introduction.md` | the four-part introduction: 研究背景 / 相关工作 / 研究空白 / 本文贡献 |
| `related_work.md` | the expanded Related Work: one paragraph per group, each comparing ≥2 works |
| `gap_analysis.md` | the gap as stated, **plus** the derivation table: basis works, shared limitation, verbatim evidence, which claim answers it |
| `contributions.md` | the paper-ready contribution list |
| `related_work_matrix.md` / `.csv` | works × {problem, method, data+metric, result, limits}, with the source block of each cell |
| `references.md` / `references.json` | the reference list rendered in the requested style, entries numbered by first appearance in *this* text |
| `claims.json` | the ledger: every sentence with the works it cites, the claims it rests on, the gaps it states, and its source span |
| `citation_coverage.csv` | per work: classes (key / representative / recent / recurring), cited or not, mentions, missing metadata |
| `groups.json` | the grouping with its axis, consensus, contrast and shared limitation |
| `uncertainty.json` | material gaps, unverified mappings, unbound claims, unanswered gaps, author-judgement items |
| `report.md` | the human-facing memo: status, how the four parts connect, contribution↔evidence table, coverage, open questions |
| `verification.json` / `verification.md` | written by `verify`, not by `run` |

A partial run is still a real run: `status: partial` plus populated
`status_reasons`, never a silent success.

## 4. The method, in four questions

### 立得住 — is the background anchored in a real constraint?

The background is not written from adjectives. `claims.problem_statements` finds the
paper's own sentences that name a constraint (cost, latency, memory, data, scope,
robustness…) and ranks them, so the first paragraph says what is *hard* with a
citation on it. The verifier rejects the whole family of openers that mean nothing
(`V13`, `cues.CLICHE_EN` / `CLICHE_ZH`), including "In recent years …", "随着……
快速发展", "受到广泛关注".

### 分得清 — is the related work grouped and compared?

The axis comes from the source when the source has one: a paper's own Related Work
subsections *are* the author's taxonomy. Without subsections, works are clustered by
the method family named in the sentence that cites them, and a cluster of one is
folded into its nearest neighbour — one work cannot be "compared". Every paragraph
then carries a comparative move: a data-difference sentence, a heterogeneity
comparison against the neighbouring group, a stated limitation. `related_work_matrix.md`
is the same comparison in table form, and each cell names the block it came from.

### 说得实 — is the gap derived, and is the claim marked?

Three derivations, each requiring named works and a quote:

1. **shared limitation** — the paper itself writes one sentence about ≥2 of its cited
   works that carries a limitation cue; that sentence is the evidence;
2. **uncovered setting** — the problem settings the paper targets minus the settings
   its cited works cover;
3. **conflicting results** — two works reporting opposite directions on the same
   metric and dataset.

A gap that no bound claim answers is kept and marked `open`; it is never described as
something this paper solves. When none of the three derivations fires, the gap is
emitted as `insufficient_basis` and labelled 作者判断 / author judgement in the prose.

### 对得上 — do the contributions carry their evidence?

Four kinds of evidence are accepted: an explicit figure/table pointer in the sentence,
a numeric result in it, a matching method/experiments paragraph, or the section the
item belongs to. When the paper enumerates its own contributions ("Our contributions
are: (1)…(2)…", "本文的主要贡献如下：（1）…"), that list is used verbatim — it is already
compressed by the author, so the skill compresses nothing. A contribution with no
evidence is left out of the list and reported in `uncertainty.json`.

## 5. Input handling

`--input` accepts a directory, a `case.json`, or a bare paper file.

Material formats: `.pdf` (bundled extractor), `.md`, `.txt`, `.tex` (LaTeX macros and
`\cite` handled), `.rst`, `.docx` (via `zipfile` + XML), `.html`, `.json`
(prose fields only), and a bibliography in `.bib` / `.ris` / `.enw`.

`case.json` shapes resolved, in order: a declared `paper` / `manuscript` / `primary`
/ `primary_material`, or `inputs`/`files`/`materials`/`sources` (string, list, or list
of objects), a sibling `task.md`, a sibling bibliography. Only when the case declares
**no** material at all does the skill scan the directory, and even then `task.md`,
`case.json`, `README.md` and `instructions.md` are never treated as the paper.

A declared file that cannot be found is a **material gap**: the run ends `failed`,
the missing path is named in `status_reasons` and in `gaps` as
`declared_input_missing`, and nothing else is written in its place. Prose inside
`case.json` is used only from non-instruction fields, so a case whose paper is missing
fails honestly instead of writing an introduction to its own instructions.

`output_contract.fields` is honoured literally: each requested name is routed to what
the run actually produced, written as a top-level key of `result.json`, and listed in
`output_contract.satisfied` / `missing` / `empty`. A name with no route becomes `null`
and appears in `missing` — never prose that looks like an answer.

## 6. The model layer (optional)

The rule layer alone produces a complete deliverable. The prose it writes is of three
kinds, and `claims.json` marks which:

* `composed` — connective and comparative sentences written by the skill;
* `reused` — the paper's own wording, carried over with its source span (that is why
  a draft exists without a model: the author's own characterisation of a work is the
  most faithful one available);
* `quote` — verbatim evidence, used only in the gap derivation.

To rewrite the prose with a model, do it and then **check it**:

```bash
python3 "$SKILL/scripts/introforge.py" check --input "$CASE" --dir "$OUT"
```

`check` re-reads whatever is in `OUT` and re-runs the same 25 invariants: every
citation still resolves, every number is still traceable, every contribution still has
its evidence, no cliché was introduced, no internal id leaked. A rewrite that breaks
one of them fails a named check, so the model may improve the prose but cannot quietly
invent a fact.

## 7. Honest limits

* **Citation markers must survive the PDF.** Some PDFs lose the bracket glyph, so
  `[13]` arrives as `[ 13`. The skill detects this, refuses to attribute sentences per
  work, and falls back to paragraph-scoped attribution; the run says so in
  `status_reasons` and in `library.mapping_confidence`. It does not guess.
* **Grouping is method-family based when the paper has no subsections.** The families
  are a fixed lexicon (`cues.METHOD_FAMILIES`, extendable as data); an unusual field
  will land in the residual group, which is reported rather than hidden.
* **The gap is only as good as the literature.** A paper whose related work states no
  limitation, covers everything it targets and never contradicts itself yields
  `insufficient_basis`, and the prose says so in the sentence itself.
* **Numbers are never paraphrased.** The writer prints a metric only where the paper
  printed it; `V12` fails the run if a number in the prose is absent from the number
  ledger.
* **English and Chinese only.** Other languages are read (the extractor is
  encoding-tolerant) but the templates and cue lists are en/zh.
* **No figures are generated.** This is a text deliverable; the matrix and the
  derivation table are markdown, not plots.

## 8. Maintenance

```bash
python3 scripts/introforge.py selftest          # 31 checks, nine fixtures, ~4 s
python3 scripts/introforge.py styles            # the citation styles this build renders
python3 scripts/introforge.py run --input examples/minimal/case.json --out /tmp/ex
```

`reference/DESIGN.md` explains why each module exists and where the boundaries are;
`reference/METHOD.md` is the writing method (what makes a background / group / gap /
contribution acceptable); `reference/GROUPING.md` documents the axes and how to extend
the lexicons; `reference/OUTPUT_SCHEMA.md` documents every field of `result.json` and
`claims.json`; `reference/TROUBLESHOOTING.md` lists the failure modes with the exact
repair; `reference/VALIDATION.md` is the reproducible validation log (self-test plus the
real papers this build was run on).

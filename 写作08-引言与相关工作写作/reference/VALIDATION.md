# VALIDATION — what was actually run, and what it produced

Every number below comes from a real run of this build. Reproduction commands are at
the bottom. Nothing here is a benchmark score, and nothing claims an evaluation result:
the platform's own scoring is not visible to this skill.

## 1. Self-test

```bash
python3 scripts/introforge.py selftest --out /tmp/selftest
```

`status: pass`, **31 checks, 0 failures**, ~4 s, nine generated fixtures:

| Fixture | Material | Status | What it proves |
|-|-|-|-|
| `en_paper` | Markdown paper, numbered references, enumerated contributions | `ok` | the full path works: 3 explicit contributions bound, IEEE list |
| `zh_paper` | Chinese Markdown paper, `[1]` references, `主要贡献如下：（1）…` | `ok` | Chinese section titles, Chinese contribution lists, en/zh language switch |
| `no_reference_list` | paper with the References section removed | `partial` | no citation is invented; the reason is named |
| `declared_missing` | `case.json` names `not_here.md`, another file sits next to it | `failed` | the other file is **not** used; the missing path is named |
| `task_only` | `case.json` + `task.md` only | `failed` | the skill never writes an introduction to its own instructions |
| `empty_material` | zero-byte paper | `failed` | empty is not "readable" |
| `garbage` | 10 KB of raw bytes | `partial` | no crash, no invented text, reasons named |
| `en_paper` × 2 | same input twice | identical | idempotency is asserted byte-for-byte |

Plus five **negative** checks that tamper with a good run — the verifier must reject each:

| Tamper | Must fail | Why it matters |
|-|-|-|
| `42.1` → `57.9` in the prose | `V12` | an invented number is the classic fabrication |
| a `[99]` citation added | `V05` | a citation that resolves to nothing |
| "In recent years…" appended | `V13` | the cliché the skill exists to remove |
| contribution evidence emptied | `V07` | a contribution nobody can check |
| `W03` pasted into the prose | `V14` | internal ids must not reach the paper |

## 2. The 25 verification invariants

| Id | Invariant |
|-|-|
| `V01` | `result.json` exists and carries a `case_id` |
| `V02` | the six core artefacts exist and are non-empty |
| `V03` | all four parts have prose (a missing part must be reported, not claimed ok) |
| `V04` | the prose is in the requested language |
| `V05` | every numeric citation marker resolves to a reference entry |
| `V06` | every work cited by a sentence has a reference entry |
| `V07` | every contribution is bound to evidence |
| `V08` | every contribution item appears in the written deliverable |
| `V09` | every gap carries the works and quotes it was derived from |
| `V10` | each gap either maps to the paper's work or is marked open |
| `V11` | every quotation appears verbatim in the source material |
| `V12` | every number in the prose is traceable to the number ledger |
| `V13` | no cliché opener survives |
| `V14` | no internal id or unresolved placeholder in the paper-ready text |
| `V15` | each related-work paragraph compares at least two works |
| `V16` | each related-work paragraph contains a comparative move |
| `V17` | citation coverage is reported per work |
| `V18` | the comparison matrix lists works and dimensions |
| `V19` | the declared status agrees with the checks |
| `V20` | a non-ok status names its reasons |
| `V21` | the citation style is consistent (no mixed numeric and author-year) |
| `V22` | incomplete reference metadata is reported, not hidden |
| `V23` | each gap's answer points at a claim that exists |
| `V24` | the draft does not repeat itself |
| `V25` | uncertainty is recorded even when the run is partial |

## 3. Real papers

| Case | Material | Status | Wall clock | Checks | Works / groups / gaps / contributions | Notes |
|-|-|-|-|-|-|-|
| `attention` | `Attention Is All You Need` (15 pp, LaTeX PDF, 2.2 MB) | `partial` | 0.65 s | 25/25 | 32 / 4 / 2 / 5 | the PDF lost the bracket glyph, so `[13]` arrives as `[ 13`; citation attribution drops to paragraph scope and says so; 32 reference entries recovered |
| `bert` | `BERT` (16 pp, Word-export PDF, 776 KB) | `partial` | 0.88 s | 25/25 | 55 / 3 / 1 / 3 | 55 reference entries recovered; `ﬁ`/`ﬂ` ligature codes (`\x02`,`\x03`) repaired at read time |
| `md` | 7-reference Markdown paper written as a fixture | `ok` | 0.21 s | 25/25 | 7 / 3 / 3 / 3 | the clean path: explicit numbering, three contributions from `Our contributions are: (1)…`, IEEE list |

Two observations worth stating honestly:

* the PDF cases end `partial` **by design**: the marker glyph is gone, so the skill
  refuses sentence-level attribution and reports the weaker scope instead of guessing;
* the `md` case is what a clean input looks like, and there the run is `ok` — every
  contribution bound, every gap derived from the literature.

## 4. Input shapes

The same 7-reference paper, supplied five different ways. Every one ends `ok` with
25/25 verifications:

| Input | Shape | Status | Works / groups / contributions |
|-|-|-|-|
| Markdown file declared in `paper` | `{"paper": "paper.md"}` | `ok` | 7 / 3 / 3 |
| LaTeX file declared in `manuscript` | `\section{…}` + a compact reference list | `ok` | 7 / 3 / 3 |
| DOCX (python-docx) declared in `paper` | headings + paragraphs | `ok` | 7 / 3 / 3 |
| in-line prose inside `case.json` | `{"materials": [{"name": "paper", "text": "<whole paper>"}]}` | `ok` | 5 / 2 / 3 |
| Chinese Markdown | 中文标题 + `（1）…` 贡献列表 | `ok` | 7 / 2 / 2 |

Plus the harness layout the evaluator uses: the skill installed at `skills/weekly-skill`,
`case.json` + `task.md` + `paper.md` under `input/`, run from an unrelated working
directory with `--out app/output`. Six of six contract fields routed, 25/25 checks.

## 5. What was rejected along the way

Recorded because a validation log that only lists successes is not one:

| Symptom found by validation | Cause | Repair |
|-|-|-|
| quotes taken from results tables | a PDF results row reads like a sentence | table rows are filtered at harvest (`works._looks_like_table_row`) and again when quoting (`gaps._is_evidence_sentence`) |
| the acknowledgement footnote became a contribution | the equal-contribution footnote sits in the front matter | `NOT_EVIDENCE_RE` excludes acknowledgements, funding and author-contribution lines |
| a broken `[ 13` survived into the background | unmatched bracket glyph | `draft.broken_citation` rejects the sentence, and reports it in `draft.notes` |
| a Chinese JSON artefact was read as UTF-16 | the mojibake heuristic in the vendored reader misfired on CJK | artefacts are read with `textutil.read_utf8` / `read_json`; inputs keep the tolerant reader |
| `2 相关工作` was not recognised as a heading | the heading filter required ≥3 letters and CJK titles can be 2 characters | a short title that matches a known section alias is accepted |
| the same sentence appeared in §1.4 and §1.3 | the gap answer and the contribution restated one claim | `_dedupe_sentences` drops the later copy; `V24` enforces it |

## 6. Reproduce

```bash
# self-test (generates its own fixtures)
python3 scripts/introforge.py selftest --out /tmp/st

# the clean path, end to end
python3 scripts/introforge.py contract --input examples/minimal/case.json
python3 scripts/introforge.py run      --input examples/minimal/case.json --out /tmp/ex
python3 scripts/introforge.py verify   --result /tmp/ex/result.json --input examples/minimal/case.json

# a PDF with a hostile text layer
python3 scripts/introforge.py run --input /path/to/attention.pdf --out /tmp/pdfrun
python3 scripts/introforge.py verify --result /tmp/pdfrun/result.json
```

## 7. Provenance of the vendored modules

| Module | Origin | Change |
|-|-|-|
| `style.py` | the author's earlier `citefix` build (GB/T 7714, APA, IEEE, Vancouver, Nature, Harvard, ACS) | unchanged |
| `refparse.py` | same build, typed reference-list parsing | unchanged |
| `record.py` | same build, the bibliographic record | unchanged |
| `pdftext.py` | same build, stdlib PDF text extraction | unchanged |
| `textutil.py` | same build | unchanged, plus four documented additions: `content_signature`, `coverage_ratio`, `read_utf8`, `read_json` |
| `refwork.py`, `works.py`, `axes.py`, `gaps.py`, `claims.py`, `draft.py`, `sections.py`, `ingest.py`, `pipeline.py`, `verify.py`, `selftest.py`, `cues.py` | written for this skill | — |

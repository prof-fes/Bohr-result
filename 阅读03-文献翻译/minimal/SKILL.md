---
name: paper-bilingual-translation
description: Translate a scientific paper into a checkable Chinese-English bilingual edition, without any script. The agent segments the paper into page-anchored paragraphs, locks a terminology glossary, translates batch by batch, then mechanically verifies that numbers, units, citation markers, figure, table, equation and section references, formula tokens, negation, hedging and limiting cues and the locked terms all survived. Use when a task asks for 文献翻译, paper translation or 双语对照 of a paper or a section of one, or when a translation has to be defensible with page-level evidence.
---

# paper-bilingual-translation

A paper translation that cannot be checked is not a deliverable. This skill turns
"translate this paper" into a procedure with four guarantees, and it needs nothing
but the agent itself: no scripts, no packages, no network.

1. **Every paragraph is accounted for.** Paragraphs get stable ids (`P0001…`) in
   reading order with page and section. Nothing is dropped, duplicated or
   renumbered.
2. **Terminology is enforced, not suggested.** A glossary file carries a status
   per term; `locked` terms are re-checked in every paragraph of the finished
   translation.
3. **Hard facts survive.** Numbers, units, `[13]` markers, `Figure 2`, `Table 1`,
   `Eq. (3)`, `Section 3.1`, `d_model`, `h = 8`, `O(n^2)` and the logical cue
   words are extracted from the source and required in the target.
4. **The result says what it did not do.** Missing paragraphs, unreadable pages and
   uncertain renderings are listed, never smoothed over.

---

## 1. When to use it

| Situation | How to run this skill |
|-|-|
| "Translate this paper into Chinese" | full procedure, whole paper |
| "Translate section 3.1 only" | step 2 with a section range; the result declares the scope |
| "Keep the terminology consistent" | step 3 glossary with locked targets |
| "Give me the original and the translation side by side" | the `bilingual.md` table in step 6 |
| "Prove the numbers and citations survived" | the checklist in step 5 and `qa_report` in step 6 |

**Do not** use it for web pages, chat logs, or text where losing a `[13]` does not
matter; and never let it produce a translation from an unreadable source.

## 2. Step 1 - read the material, decide the scope

Inputs are `/input/case.json` and `task.md` plus the paper itself (PDF, DOCX,
MD or TXT).

1. Read `case.json` for `case_id`, `target_language`, the material path(s), a
   declared glossary, a declared `scope`, and the `output_contract` field names.
   `task.md` is the assignment: **never translate it**.
2. Read the paper from disk. For a PDF use the text layer (a `pdftotext`-style
   extraction is enough); for DOCX/MD/TXT read the paragraphs.
3. Decide the scope you will actually deliver: the case's declared scope if there
   is one, otherwise front matter through the end of the introduction, and say so
   in the result. A clearly declared paragraph range is a complete deliverable; a
   half-translated paper presented as complete is not.

Record what the input looked like: file name, page count, character count, and
whether any page had no text layer (a scan). A scanned page is reported, never
guessed.

## 3. Step 2 - segment into page-anchored paragraphs

Produce a list of paragraphs in reading order. Rules that matter:

* **Reading order first, geometry second.** In a two-column page, read the left
  column before the right column *inside the same horizontal band*; a full-width
  title or abstract splits the page into bands. Never interleave two columns.
* **Fold superscripts and inline math back into their line.** `[13]` must not
  become `[` `]` plus a stray `13`; `N = 6` must not split into three lines.
  These are usually raised/smaller runs on a nearby baseline - join them by
  position.
* **A new paragraph** starts at a visibly larger line pitch (roughly >1.3× the
  line pitch of the block), at an indent after a sentence end, at a font-size
  change, at a column change or at a caption/bullet. Not at every line break.
* **Join line-end hyphenation**: `Englishto` must never appear; a hyphen before a
  lowercase letter is removed, before a capital letter it is kept
  (`Self-Attention`).
* **Weld paragraphs that continue across a page break**: same left margin, no
  terminal punctuation, next page starts lowercase. Record the page span.
* **Do not translate** the reference list, the author block or affiliations by
  default; keep them in the output, untranslated, with their ids.

Give every paragraph: `id`, `kind` (title / heading / abstract / body / caption /
table / formula / list / reference), `page`, `section` path and the verbatim
source text. If a line could not be reconstructed (two text layers drawn on one
baseline produce strings like `lseuflt,atnhde`), mark that paragraph
`unreadable` and keep it out of the translation instead of inventing a reading.

## 4. Step 3 - build and lock the glossary

Extract candidate terms from the source: acronyms the paper defines
(`Full Name (ABC)`), repeated capitalised names, and multi-word technical terms
that occur two or more times. For each candidate write one row:

```
term_id,source,target,status,kind,note
G001,self-attention,自注意力,locked,method,locked after review
G002,BLEU,BLEU,keep,metric,metric name kept verbatim
G003,mixture-of-experts,专家混合,locked,concept,declared by the case
```

* `locked` - the target rendering is fixed; every paragraph containing the source
  must contain the target.
* `keep` - keep the source form verbatim (acronyms, model names, datasets).
* `proposed` - a suggestion, not enforced (use this for anything you are unsure
  about).
* Terms declared by the case are authoritative: mark them `locked` from the start.

Two rules that keep the glossary honest:

* **Longest match wins.** If every occurrence of `convolutional` sits inside
  `convolutional neural network`, enforce only the longer term; otherwise
  `卷积神经网络` can never also satisfy `卷积`.
* **Never invent a term.** If you do not know the standard Chinese rendering,
  leave it `keep` (with the English form) or `proposed` with an empty target, and
  say so in the uncertainty list. Do not transliterate your way out of it.

## 5. Step 4 - translate in self-contained batches

One batch is one model request. Each batch payload must be translatable without
re-reading the paper:

```json
{"batch_id": "batch-001",
 "target_language": "zh",
 "rules": ["keep numbers, units, [12], Figure 2, Eq. (3), d_model exactly",
           "use the glossary target verbatim", "preserve negation and limiting words"],
 "context": {"previous_unit_id": "P0007", "section": "3.2 Attention"},
 "glossary": [{"source": "self-attention", "target": "自注意力", "status": "locked"}],
 "units": [{"id": "P0008", "kind": "body", "page": 4,
            "section": "3.2 Attention", "text": "An attention function can be ..."}]}
```

Write the answer back as:

```json
{"batch_id": "batch-001",
 "translations": [{"id": "P0008", "target": "注意力函数可以描述为……"}],
 "uncertainty": [{"id": "P0009", "what": "logit 是否要译名", "why": "领域惯例"}]}
```

Batch discipline:

* 6-10 paragraphs or roughly 2,500-3,000 source characters per batch; keep the
  paragraph order inside a batch.
* Spend the budget in priority order: title, abstract, headings, captions, then
  body paragraphs. Stop when the budget is gone and record which ids were
  deferred.
* One target string per unit id. No commentary, no merged paragraphs, no added
  headings.
* If a sentence genuinely cannot be determined, translate it as best you can and
  add an `uncertainty` entry naming the id.

## 6. Step 5 - verify every paragraph before you deliver

For each translated paragraph compare source and target on these axes. This is a
checklist, not a suggestion; the result must carry the outcome.

| Check | Rule | Severity |
|-|-|-|
| numbers | every number in the source appears in the target (`1,000` = `1000` = 一千) | error |
| extra numbers | numbers in the target that the source does not have | warning |
| units | `300 K`, `8%`, `3 mg` keep their unit (or a Chinese unit word) | warning |
| citations | `[12]`, `[3, 5]` survive as markers | error |
| cross-references | `Figure 2` -> 图 2, `Table 1` -> 表 1, `Eq. (3)` -> 式 (3), `Section 3.1` -> 第 3.1 节 | warning |
| formula tokens | `d_model`, `h = 8`, `O(n^2)`, `softmax` carried over verbatim | error if >2 missing |
| negation | `not / never / without / neither` reflected (not / 未 / 无 / 没有) | error at >=2 cues |
| limiting words | `only / except / unless / at most / at least` reflected | error at >=2 cues |
| hedging | `may / might / suggest / indicate` reflected (可能 / 表明) | warning |
| causal and concessive links | `because / therefore / although / however` reflected | warning |
| glossary | a `locked` term uses its locked target; a `keep` term keeps the source form | error for case/agent terms |
| script | the target really is Chinese and is not a copy of the source | error |

Fix what the checklist finds before delivering. A rule that never fires on broken
input is not a check - when you test yourself, deliberately drop a `[13]` and
confirm the citation check catches it.

## 7. Step 6 - assemble the deliverables

Write, under the output directory:

| File | Contents |
|-|-|
| `result.json` | the contract: `case_id`, `status` (`ok` / `partial` / `failed`), `status_reasons`, `coverage`, per-paragraph `{id, kind, page, section, source, target, evidence, checks}`, the glossary, `uncertainty`, `changes`, and every field named in the case's `output_contract` |
| `bilingual.md` | per section and paragraph: the id, the page anchor, the verbatim source, the translation, and the findings; untranslated paragraphs marked **待译** |
| `bilingual.csv` | the same table, one row per paragraph |
| `glossary.csv` | the term table, including the rows that were not enforced |
| `qa_report.md` | the counts (coverage, fidelity rates, errors/warnings), the findings, and the limits of the checks |
| `review_queue.csv` | the paragraphs a human should confirm, with the reason |

`status` is derived from measured numbers only: `ok` requires every translatable
paragraph translated *and* zero check errors; `partial` names the missing ids and
the remaining errors; `failed` means no usable material, with the reason.

## 8. Step 7 - report honestly

The result must state, in its own words:

* what was translated (scope) and what was not, by id or by count;
* which pages had no text layer or could not be reconstructed;
* which terms are `proposed` and therefore not enforced;
* that the checks are **lexical**: they prove the facts survived, not that the
  sentences mean the same thing, and that `review_queue.csv` names what a human
  should read;
* nothing that was not measured. No invented benchmark numbers, no claimed
  coverage you did not produce.

## 9. Micro example (illustrative, not a case result)

Source (abstract paragraph, id `P0003`, page 1):

> Sparse mixture routing reduces the compute per token by activating only 2 of 16
> experts. We report 27.4 BLEU, which is 1.2 BLEU above the dense baseline [12].
> However, we do not observe gains on the low-resource pair [3, 5].

Target:

> 稀疏混合路由通过仅激活 16 个专家中的 2 个来降低每个词元的计算量。我们报告 27.4 BLEU，
> 比稠密基线高 1.2 BLEU [12]。然而，我们没有在低资源语言对 [3, 5] 上观察到收益。

What the checklist records: numbers 16/2/27.4/1.2/12/3/5 preserved; citations
`[12]` and `[3, 5]` preserved; negation (`do not observe` -> `没有…观察到`) and
concessive (`However` -> `然而`) preserved; glossary `BLEU` kept verbatim.

## 10. Failure handling

| Situation | What to do |
|-|-|
| scanned PDF, no text layer | report the page numbers, translate nothing from it; never invent text |
| encrypted / unreadable PDF | `status: failed`, `status_reasons` names the file and the reason |
| declared material missing | `status: failed`, name the missing path; if the input directory holds an obvious substitute, say you used it |
| budget exhausted mid-paper | `status: partial`, list the deferred ids in `status_reasons` and `uncertainty` |
| a term turns out to be a bad rendering | fix it in the glossary, re-translate the affected paragraphs, list the changed ids in `changes` |
| a source line cannot be reconstructed | mark the paragraph `unreadable`, exclude it, list it in `uncertainty` |

## 11. Limits (stated, not hidden)

1. **No machine translation engine.** The agent supplies the target text; this
   skill is the procedure and the audit around it.
2. **Layout is a heuristic.** A paragraph merged or split wrongly stays wrong
   downstream; ids are stable, so the damage is localised and visible.
3. **Term coverage is bounded** by the glossary you built. If a term matters, lock
   it.
4. **The checks are lexical.** A fluent mistranslation that keeps every number and
   citation passes; that is what `review_queue.csv` is for.
5. **No OCR, no table re-layout.** A scanned page is reported; table rows are kept
   as text (`a | b | c`) and only their numbers are checked.

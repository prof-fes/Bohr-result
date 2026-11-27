# Style guide and rule policy

This is the policy the rule pack implements, written so a human editor can check
it and a domain expert can extend it. The machine-readable half is
`scripts/polish_core/lexicon_phrases.json` (extended pack) and the `CORE_RULES`
table in `scripts/polish_core/rules.py`.

Three tiers. The tier is part of the contract, not an implementation detail:

| Tier | Applied? | Test it must pass |
|-|-|-|
| **apply** (`auto: true`) | yes | strict truth-conditional equivalent: the same words in the same relation, or only typography |
| **suggest** (`auto: false`) | no, shown with a reason | could be right, but a human must decide |
| **report** (findings only) | no | not an edit at all; a property of the text |

---

## 1. English: applied

### Mechanics

| Pattern | Replacement | Note |
|-|-|-|
| `  +` | ` ` | collapse runs of spaces |
| `\s+([,;:!?])` | `\1` | no space before punctuation |
| `,` / `;` / `:` between letters | `, ` etc. | missing space after |
| `([,;:])\1+` | `\1` | duplicated punctuation |
| `(?<!\.)\.\.(?!\.)` | `.` | stray double period |
| `\u00a0` | ` ` | non-breaking space |
| `50 %` | `50%` | percent binds to the number |
| `5mg` | `5 mg` | value/unit spacing, closed unit list |
| `et al` | `et al.` | the period is required |
| `e.g` / `i.e` | `e.g.,` / `i.e.,` | comma inside, period after |
| `Fig 3` | `Fig. 3` | numbered pointer abbreviations |
| `the the` and friends | one word | a closed list of undeniable duplications |

### Spelling and grammar (closed lists)

`alot`, `teh`, `recieved`, `seperate`, `occured`, `occurence`, `thier`,
`definately`; `comprised of` → `composed of`; `these data is` → `are`;
`a number of X is` → `are`; `each of the X are` → `is`; `due to the fact that` →
`because`; `in spite of the fact that` → `although`; `despite of` → `despite`;
`can be able to` → `can`; `more better` → `better`; `most optimal` → `optimal`;
`very unique` → `unique`.

Only constructions with exactly one grammatical reading are in this list. Anything
where a defensible alternative exists belongs in *suggest*.

### Padding removal

`it is worth noting that`, `it should be noted that`, `it is important to note
that` are deleted. They carry no proposition: removing them cannot change what is
claimed, only how long it takes to say it.

### Chinese mechanics

Half-width `, ; : ? !` inside Chinese runs become full-width; `...` becomes `……`;
full-width parentheses and quotes replace their half-width forms around Chinese
text; stray spaces inside full-width brackets are removed; full-width digits and
Latin letters become half-width; `的的` collapses.

**CJK↔Latin spacing**: one space is inserted between a Chinese character and a
Latin *letter*. Digits are deliberately excluded -- `12小时`, `第3章`, `50%` are
normal Chinese usage and inserting spaces there is noise a reviewer would reject.

## 2. English: suggestions only

| Group | Examples | Why not applied |
|-|-|-|
| register | `really`, `pretty`, `huge`, `big`, `kind of`, `sort of`, `a bit` | every mapping is an approximation of the author's intensity; `a bit` is not exactly `slightly` |
| hype | `revolutionary`, `groundbreaking`, `cutting-edge`, `game-changing`, `unprecedented`, `miraculous` | replacing one evaluative adjective with another is still an evaluation |
| person | `you can see`, `we all know`, `In our opinion` | voice is an authorial and venue decision |
| light verbs | `conduct an investigation of` → `investigate`, `perform an analysis of` → `analyse` | needed where the object phrase carries a modifier that would be lost |
| connectives | `last but not least` → `finally`, `for the reason that` → `because` | safe in most prose, but a connective can be load-bearing |
| Chinglish | `make a research`, `learn knowledge`, `there have`, `with the development of society` | correct replacement depends on the sentence's information structure |

## 3. Report only -- never an edit

These appear in `findings` and in `report.md`, with no proposal attached.

| Finding | Trigger | Why no edit |
|-|-|-|
| `absolutist_wording` | `always`, `never`, `proves`, `completely`, `obviously`, `clearly`, 绝对, 必然, 证明 | softening it changes the strength of the claim. That is the author's call, and the whole point of this skill is not to make it silently. |
| `person_usage` | `we`, `our`, `I`, `you` in English text | correct in most venues, wrong in some; depends on the target journal |
| `long_sentence` | > 45 English words or > 80 Chinese characters | the correct split point depends on where the qualifiers attach |
| `connective_overuse` | > 0.6 discourse connectives per sentence | deleting one may delete a real logical link |
| `terminology_drift` | dominant spelling of a term changes across sections | normalising across sections changes how the paper names its own objects |
| `term_case_variant` | `Multi-Head Attention` in a title, `multi-head attention` in prose | a convention, not an inconsistency |
| `abbr_defined_twice` / `abbr_used_before_definition` / `abbr_never_defined` | abbreviation audit | the first two have a fix (`term.abbrev_first_use`); `never_defined` needs a decision about whether the acronym is standard for the venue |

## 4. Genre sensitivity

`genre` is inferred from the task text and case hints, and it changes what counts
as a problem. The pack supports `journal`, `abstract`, `thesis`, `grant`,
`rebuttal`, `report`, `unknown` through an optional `genres` list on an entry.

| Genre | First person | Hedging | Tense | Notes |
|-|-|-|-|-|
| journal article | acceptable, common | expected for claims | past for methods, present for facts | the default assumption |
| abstract / structured abstract | usually avoided | compressed but never dropped | present | a hedge lost in an abstract is the classic base-agent failure |
| thesis | expected | heavy | past for own work | chapter signposting is a feature, not padding |
| grant proposal | expected, encouraged | claims of novelty are allowed to be strong | future for planned work | `preliminary data` hedges must not be removed |
| reviewer response | expected | needed for courtesy | mixed | quoted reviewer text is never edited |
| report | avoided | moderate | present | |

The genre is reported in `result.json` under `task.genre` with the cues that
produced it, so a reviewer can disagree with the classification.

## 5. Chinese-specific policy

| Issue | Tier | Note |
|-|-|-|
| half-width punctuation in Chinese runs | apply | pure typography |
| CJK↔Latin letter spacing | apply | GB/T 15834 house style |
| `的的` | apply | duplication |
| `然后`, `接下来`, `那么` | suggest | colloquial connectives; replacements vary by context |
| `特别`, `挺好` | suggest | intensity words |
| `进行+研究/分析/实验` | suggest, never applied | the light-verb construction is standard in Chinese academic prose; collapsing it is a style preference |
| `在…方面` framing | report | often redundant, sometimes structural |
| long attributive before 的 | report | restructuring it risks moving the modifier's scope |

Chinese content checks use character bigrams rather than word segmentation:
segmentation silently fails on OOV technical vocabulary, while bigrams degrade
gracefully and are stable under the surface edits a polish may make.

## 6. Adding a rule

1. Decide the tier first. If you cannot state the equivalence in one sentence,
   it is `auto: false`.
2. Add the entry to the right group in `lexicon_phrases.json`:
   ```json
   {
     "pattern": "\\bconduct(?:s|ed|ing)? an? (?:investigation|examination) of\\b",
     "replacement": "investigate",
     "flags": "i",
     "category": "nominalization",
     "note": "轻动词结构可还原为单个动词；不改变命题内容。",
     "risk": "low",
     "auto": true,
     "example_before": "We conducted an investigation of the failure mode.",
     "example_after": "We investigated the failure mode."
   }
   ```
3. Always write `example_before`. Without it the rule is unaudited.
4. Run the audit and the suite:
   ```bash
   python3 scripts/audit_lexicon.py --strict
   python3 scripts/paperpolish.py selftest
   ```
   `audit_lexicon.py` will tell you if the guard refuses your own example. If it
   does, the rule is either wrong or belongs in `auto: false`.
5. Run it over a real document and read `changes.csv`. A rule that fires ten
   times in one page is usually too broad.

## 7. Language and punctuation conventions assumed

* English: American or British spelling is not enforced (both are accepted); the
  only absolute is that one document should not mix them. That check is a
  finding, not an edit.
* Numbers: keep the document's own convention for thousands separators and
  decimal points. The guard forbids changing them.
* Citations: the guard preserves `[12]`, `\cite{...}`, `\ref{...}`,
  `(Smith et al., 2021)` verbatim. Punctuation inside an `xref` may be normalised;
  the digits may not.
* Quotation marks: `“...”` for Chinese, `"..."` preserved for English. Quote
  style is not converted in either direction.

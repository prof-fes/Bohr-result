# Rule pack format

The rule pack is data, not code, so a domain expert can extend it without reading
Python. This document is the schema, the substitution semantics, and the loop for
adding a rule safely. For *which* rules are acceptable, read `STYLE_GUIDE.md`
first -- the policy decides the tier, the schema only encodes it.

The pack lives at `scripts/polish_core/lexicon_phrases.json`. Core rules live in
`CORE_RULES` in `scripts/polish_core/rules.py`; the pack is loaded on top and
never replaces them.

---

## 1. Schema

```json
{
  "mechanics": [
    {
      "pattern": "\\b(Fig|Eq|Ref|Sec|Tab)(?=\\s?\\d)",
      "replacement": "\\1.",
      "flags": "i",
      "category": "mechanics",
      "note": "图/表/式引用缩写加点。",
      "risk": "low",
      "auto": true,
      "genres": ["journal", "abstract"],
      "example_before": "As shown in Fig 3, the effect is small.",
      "example_after": "As shown in Fig. 3, the effect is small."
    }
  ]
}
```

| Key | Required | Rule |
|-|-|-|
| `pattern` | yes | Python `re` syntax. `\b` boundaries, no named groups, no lookbehind longer than one character, no nested quantifiers that can backtrack catastrophically. |
| `replacement` | yes | `re.sub` replacement. `\1`, `\2` only if the pattern defines those groups. Empty string allowed only in `mechanics`. |
| `flags` | yes | `""` or `"i"`. Use `""` when the pattern must stay case-sensitive -- e.g. so the acronyms `EG` / `IE` are never rewritten by a typo rule. |
| `category` | yes | must equal the array key. |
| `note` | yes | one sentence, in Chinese, saying **why** the edit is safe. It is shown to the reviewer verbatim. |
| `risk` | yes | `low` \| `medium` \| `high`. |
| `auto` | yes | the safety switch, see §3. |
| `genres` | no | subset of `journal`, `abstract`, `thesis`, `grant`, `rebuttal`, `report`, `unknown`. Omit for all. |
| `example_before` | strongly recommended | a realistic academic sentence the pattern matches. Without it the rule cannot be audited. |
| `example_after` | no | what the substitution must produce; `audit_lexicon.py` compares under the engine's own case rule. |

Groups and keys that are not arrays are ignored, so a `meta` object may be added
freely.

## 2. Substitution semantics

For each sentence, for each rule, for each match:

1. skip if the match is zero-width (`start == end`) -- a zero-width rule can
   never fire;
2. skip if the match overlaps a protected span. Protected: numbers, units,
   citations, math, code, links, statistics. Figure/table pointers and narrative
   citations are **not** masked, because their punctuation is legitimately
   normalisable (`Fig 3` → `Fig. 3`, `et al,` → `et al.,`) and the guard compares
   them with punctuation folded;
3. expand the replacement with `match.expand`;
4. skip if the result equals the matched text;
5. carry the source's capitalisation onto the result: a lower-case replacement at
   the start of a capitalised match is capitalised, and the reverse;
6. classify as **apply** or **suggest** by `auto`;
7. edit spans are resolved left to right; overlaps keep the earlier, longer edit
   and drop the later one with a note in `notes`.

Applied edits are then tested by `guard.verify_edit` on the whole sentence and
reverted on any hard violation.

## 3. Choosing `auto`

`auto: true` is a promise. Take it only if you can complete this sentence:

> This replacement contains the same words in the same relation, so the sentence
> still claims exactly the same thing.

Fails the test -- use `auto: false`:

* the replacement is a synonym that differs in intensity (`huge` → `substantial`);
* the replacement collapses two words into one (`take into account` → `consider`)
  and a modifier could be lost;
* the replacement changes a connective (`last but not least` → `finally`);
* the replacement removes a clause (`it is true that`);
* the replacement swaps one intensifier for another (`greatly` →
  `substantially`) -- the guard compares intensifier surfaces literally, so this
  can never apply anyway;
* the replacement introduces a hedge word (`is indicative of` → `indicates` adds a
  grade-3 cue).

`auto: true` is fine for spelling, punctuation, whitespace, duplicated words,
closed-list grammar, light-verb collapse with no modifier, and removal of pure
padding.

## 4. The audit loop

```bash
# 1. does every auto rule survive the guard on its own example?
python3 scripts/audit_lexicon.py --strict

# 2. do the engine invariants still hold?
python3 scripts/paperpolish.py selftest

# 3. does the rule behave on a real document?
python3 scripts/paperpolish.py run --input paper/case.json --out /tmp/ex
column -s, -t < /tmp/ex/changes.csv | grep 'your-category'
```

`audit_lexicon.py` reports two things:

* **REJECTED** -- the guard refuses the edit on its own example. The rule can
  never fire, so it only adds noise to `blocked.json`. Either fix it or set
  `auto: false`.
* **unaudited** -- `auto: true` with no `example_before`. Not wrong, but it is
  enforced only at runtime. Adding an example is the cheapest way to make it
  checkable.

Two rules that produce the same match are harmless: the second sees
`result == matched` and is skipped. Two rules that produce the same span with
different replacements are not harmless -- one silently wins by list order.

## 5. Worked examples

### Good: light-verb collapse guarded against a modifier

```json
{
  "pattern": "\\bconduct(?:s|ed|ing)? an? (?:investigation|examination) of\\b",
  "replacement": "investigate",
  "flags": "i",
  "category": "nominalization",
  "note": "轻动词结构可还原为单个动词；形容词修饰语不会挤进模式，因此不丢限定词。",
  "risk": "low",
  "auto": true,
  "example_before": "We conducted an investigation of the failure mode.",
  "example_after": "We investigated the failure mode."
}
```

The determiner is required, the head noun is exact, and `of` is required. A
phrasing like `conduct a **detailed** analysis of` does not match, so no modifier
can disappear.

### Good: a rule that must stay case-sensitive

```json
{
  "pattern": "\\beg\\b\\.?",
  "replacement": "e.g.",
  "flags": "",
  "category": "spelling",
  "note": "小写 eg 是 e.g. 的漏点写法；大写 EG 是缩写，不动。",
  "risk": "low",
  "auto": true,
  "example_before": "Several rare cases were found, eg two in 2019.",
  "example_after": "Several rare cases were found, e.g. two in 2019."
}
```

`"flags": "i"` would rewrite the acronym `EG` in a chemistry paper.

### Bad: an invisible claim change

```json
{ "pattern": "\\bmay suggest\\b", "replacement": "suggests", "auto": true }
```

The hedge grade drops from 2 to 3. The guard refuses it, so it becomes dead
weight in `blocked.json` -- and if the guard were ever loosened, it would ship a
strengthened claim.

### Bad: a rule that cannot fire

```json
{ "pattern": "(?<=,)(?=[A-Za-z])", "replacement": ", ", "auto": true }
```

Zero-width match → skipped by the engine. Write `,(?=[A-Za-z])` and let the
replacement contain the comma.

## 6. Adding a whole new category

1. Add the array to `lexicon_phrases.json`. The loader accepts any key whose value
   is a list, so no code change is needed.
2. If the new category should appear with its own label in `change_type`, add the
   mapping to `TYPE_GROUPS` in `pipeline.py`. Without it the category name is
   passed through unchanged, which is also fine.
3. Document the policy in `STYLE_GUIDE.md` under the right tier. A category that
   is undocumented in the style guide will drift away from its own intent.

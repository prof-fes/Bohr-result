# Minimal example — runnable, illustrative

This example exists to show the interface end to end in one minute. Everything
below was produced by the commands shown, on the synthetic fixture in this
directory.

> **The fixture is synthetic.** `input.md` was written for this example. It is not
> a paper, it reports no experiment, and the translation below is an illustration
> of the file format — **not** an example of graded output quality and **not** a
> prepared answer for any case.

## Files

| File | What |
|-|-|
| `case.json` | the case: fixture input, target language, two supplied terms, scope = the `Method` section |
| `input.md` | the synthetic fixture (3 short paragraphs + headings) |
| `run.sh` | the exact commands |

## Run it

```bash
./run.sh ./out
# or by hand:
python3 ../../scripts/translate.py prepare --input case.json --out ./out --accept-terms
# translate every payload in ./out/work/batches/*.json into
#   ./out/work/translations/<same-file-name>.json
python3 ../../scripts/translate.py ingest   --out ./out
python3 ../../scripts/translate.py assemble --out ./out
```

`prepare` on this fixture gives **3 units in 1 batch** (the `Limits` section is out
of scope), with the two case-supplied terms locked:

```json
{"batch_id": "batch-001",
 "glossary": [{"source": "encoder", "target": "编码器", "status": "locked"},
              {"source": "sequence", "target": "序列", "status": "locked"}],
 "units": [{"id": "U0004", "kind": "heading", "page": null,
            "section": "2 Method", "text": "2 Method"},
           {"id": "U0005", "kind": "paragraph", "page": null, "section": "2 Method",
            "text": "The encoder maps each input sequence to a sequence of hidden states. We keep N = 6 identical layers and report the same behaviour as prior work [12]; Figure 2 shows the layout that this description follows."},
           {"id": "U0006", "kind": "paragraph", "page": null, "section": "2 Method",
            "text": "A decoder cannot attend to later positions, so the mask is applied before the softmax. This restriction is what makes generation run from left to right."}]}
```

The answer file written for that batch:

```json
{"batch_id": "batch-001",
 "translations": [
   {"id": "U0004", "target": "2 方法"},
   {"id": "U0005", "target": "编码器将每个输入序列映射为一个隐藏状态序列。我们保持 N = 6 个相同的层，并报告与先前工作相同的行为 [12]；图 2 展示了本描述所遵循的布局。"},
   {"id": "U0006", "target": "解码器不能关注更晚的位置，因此掩码在 softmax 之前应用。正是这一限制使得生成从左到右进行。"}]}
```

## Example output (illustrative)

`bilingual.md`, verbatim from this run:

```markdown
# A Synthetic Document for the Translation Example

| | |
|-|-|
| case | `example-synthetic-001` |
| source | `input.md` (no page map) |
| target language | Simplified Chinese (简体中文) |
| units | 3 (3 translated, 0 verbatim) |
| status | **ok** |
| glossary | 2 locked / 0 proposed |
| checks | 0 error(s), 0 warning(s) |

## 2 Method

**`U0004` · ¶4 · §2 Method**

> 2 Method

2 方法

**`U0005` · ¶5 · §2 Method**

> The encoder maps each input sequence to a sequence of hidden states. We keep N = 6 identical layers and report the same behaviour as prior work [12]; Figure 2 shows the layout that this description follows.

编码器将每个输入序列映射为一个隐藏状态序列。我们保持 N = 6 个相同的层，并报告与先前工作相同的行为 [12]；图 2 展示了本描述所遵循的布局。

`terms:` encoder → 编码器 · sequence → 序列

**`U0006` · ¶6 · §2 Method**

> A decoder cannot attend to later positions, so the mask is applied before the softmax. This restriction is what makes generation run from left to right.

解码器不能关注更晚的位置，因此掩码在 softmax 之前应用。正是这一限制使得生成从左到右进行。
```

And `assemble` reports:

```json
{"status": "ok", "units": 3, "translated": 3, "missing": 0,
 "errors": 0, "warnings": 0, "glossary_enforced": 2, "glossary_violations": 0}
```

What the checks verified on those three units, and what they did not:

* `N = 6` is in the target, `[12]` is in the target, `Figure 2` became 图 2 — checked;
* `encoder` → 编码器 and `sequence` → 序列 appear in every paragraph that needed
  them — checked against the locked glossary;
* "cannot" was rendered as 不能 rather than 可以 — checked by cue counts;
* whether the Chinese reads well — **not** checked; that is what a human reviewer
  is for (`review_queue.csv` is short here precisely because no rule fired).

## What to look at next

`../../reference/OUTPUT_SCHEMA.md` for every field of `result.json`, and
`../../reference/GLOSSARY_FORMAT.md` for how to lock or reject terms.

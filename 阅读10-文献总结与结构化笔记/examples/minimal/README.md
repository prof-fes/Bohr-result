# Minimal invocation example

**This is an example, not a formal case result.** The input is a two-page paper
built by `make_fixture.py` (the same fixture the self-test uses), so nothing here
is a prepared answer for a real case. The output excerpt below was produced by
running the skill on this input, then trimmed for length.

## Input

| File | What it is |
|-|-|
| `make_fixture.py` | writes `fixture.pdf`: a two-page paper, "Anchor Notes for Reading Papers", with an abstract, introduction, two method subsections, a results table and a conclusion that states a limitation |
| `case.json` | `case_id`, the input path, and the fields the harness wants back |
| `task.md` | the instruction text; stored as `task_excerpt`, never executed |
| `run.sh` | the whole call, in three lines of shell |

## Call

```bash
python3 examples/minimal/make_fixture.py         # writes fixture.pdf
python3 scripts/notes_builder.py run \
    --input examples/minimal/case.json \
    --task  examples/minimal/task.md \
    --out   examples/minimal/out
```

`run.sh` is the same thing with paths resolved relative to itself:

```bash
sh examples/minimal/run.sh
```

## Output — the run's own summary

```text
case_id      : example-fixture
status       : ok
sections     : 8
anchors      : 97 ok 97 precision 1.0
card status  : {'research_question': 'supported', 'gap': 'weak',
                'contributions': 'supported', 'data': 'supported',
                'method': 'supported', 'conditions': 'not_reported',
                'findings': 'supported', 'conclusion': 'supported',
                'limitations': 'supported', 'future_work': 'supported',
                'baselines': 'not_reported', 'reproducibility': 'not_reported'}
missing      : []
```

## Output — `out/notes.md`, first section

```markdown
# Anchor Notes for Reading Papers — 结构化笔记 / structured notes

**文件** `fixture.pdf` · sha256 `8cd495e60eb1ff56…` · 2 页 · **案例** `example-fixture` · **状态** `ok`

**核验** 锚点 97/97 通过（precision 1.0）；章节切分可复现；未报告字段 3 个。

## 0. 一页概览

| 字段 | 内容 | 锚点 |
|-|-|-|
| 研究问题 / 目标 | We study whether section-aligned notes can be verified against the page. | [p1·p1_b5] |
| 数据 / 实验对象 | We use WMT14 as the main dataset here. | [p2·p2_b9] |
| 方法 / 模型 | We propose a two-layer pipeline that keeps every claim tied to a block. | [p1·p1_b5] |
| 主要发现 | Experiments on three arXiv papers show that 98.4% of anchors resolve exactly. | [p1·p1_b5] |
| 结论 | In conclusion, section-aligned notes can be verified mechanically. | [p2·p2_b11] |
| 局限 | A limitation of our study is that only three papers were annotated. | [p2·p2_b11] |

## 2. 章节笔记（按论文原有顺序）

### 1 Introduction — `s2` · introduction · p1

*角色来源 `heading` · 本节 262 字 · 含 1 段 · 承接 `s1` · 下接 `s3`*

- **研究目的 / 问题**（extractive）：In this paper we ask how to keep the argument order of the paper. [p1·p1_b7]
- **方法 / 做法**（extractive）：Reading a paper is not the hard part; recording what it says is. [p1·p1_b7]
- **结果 / 发现**（extractive）：However, most note templates lose the section a sentence came from. [p1·p1_b7]
- **结论 / 判断**（extractive）：Our contributions are a section aligner and an anchor verifier. [p1·p1_b7]
```

`（extractive）` means the line is the paper's own sentence, not a paraphrase —
this run used no model layer. Re-running with `--agent a.json` replaces those
lines with written prose and keeps the anchors.

## Output — `out/result.json`, trimmed

```jsonc
{
  "case_id": "example-fixture",
  "status": "ok",
  "status_reasons": [],
  "skill": {"name": "paper-section-notes", "version": "1.0.0", "schema_version": "1.0"},
  "inputs": [{"path": "…/fixture.pdf", "sha256": "…", "bytes": 4717, "page_count": 2,
              "title": "Anchor Notes for Reading Papers"}],
  "output_contract": {
    "declared": ["paper_card", "research_question", "data", "method", "findings",
                 "limitations", "knowledge_points", "evidence"],
    "satisfied": {"paper_card": {"…": "…"}, "research_question": "We study whether …"},
    "missing": []
  },
  "paper_card": {"fields": {"research_question": {"status": "supported", "claims": [
      {"text": "We study whether section-aligned notes can be verified against the page.",
       "evidence": [{"page": 1, "block_id": "p1_b5", "bbox": […], "span": [0, 71],
                     "quote": "We study whether section-aligned notes can be verified against the page."}],
       "confidence": "supported", "source": "machine", "kind": "claim"}]}}},
  "sections": [
    {"section_id": "s2", "title": "Introduction", "role": "introduction",
     "role_source": "heading", "page_range": "1", "continues_from": "s1",
     "continues_to": "s3", "notes": {"purpose": {"text": "…", "provenance": "extractive"}}}
  ],
  "knowledge_points": [{"term": "reading anchor", "type": "concept", "first_page": 2},
                       {"term": "WMT14", "type": "dataset", "first_page": 2},
                       {"term": "precision", "type": "metric", "first_page": 2}],
  "quality": {"sections": 8, "content_sections": 7, "slot_coverage": 1.0,
              "anchor_precision": 1.0, "verification": "pass"},
  "verification": {"status": "pass", "anchor_total": 97, "anchor_ok": 97,
                   "anchor_precision": 1.0, "relocated": 0,
                   "claims": 63, "claims_with_evidence": 63, "claims_numbers_ok": 12,
                   "partition": {"blocks_non_heading": 9, "assigned": 9,
                                 "unassigned": 0, "overlap": 0, "ok": true}},
  "gaps": [{"kind": "card_field", "field": "paper_card.conditions",
            "reason": "no sentence in the searched sections carries this move",
            "where_to_look": "setup/hyper-parameter paragraphs and the assumptions stated before a claim"},
           {"kind": "card_field", "field": "paper_card.reproducibility"}],
  "uncertainty": [],
  "change_log": [{"at": "…", "what": "seed + verify"}]
}
```

## What this example demonstrates

| Requirement | Where it shows |
|-|-|
| input identified | `case_id`, `inputs[0].sha256` |
| the paper's own skeleton | 8 sections from 8 headings, `role_source: "heading"` |
| every slot anchored | `notes.*.evidence[0]` is a page + block + span + quote |
| the card records what is missing | `conditions`, `baselines`, `reproducibility` are `not_reported` **with a place to look** |
| verifiable | `verification.anchor_precision = 1.0`, `partition.ok = true` |
| reusable | `notes.json`, `paper_card.json`, `evidence.jsonl`, `index.json` all stand alone |

## The failure path

Point the same command at a case file naming a document that does not exist:

```bash
python3 scripts/notes_builder.py run --input /nonexistent/case.json --out /tmp/x
```

```json
{"ok": false, "status": "failed", "case_id": null,
 "status_reasons": ["no input document could be read"],
 "gaps": [{"kind": "input", "field": "input", "reason": "no document matched the case inputs",
           "where_to_look": "case.json inputs/pdf keys, or /input directory"}]}
```

Exit code `2`; `result.json` is still written, and nothing is invented.

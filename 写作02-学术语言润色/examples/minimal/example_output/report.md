# 润色报告 · paper-polish

> 本报告是运行产物，不是预制答案。每一处修改都可以按 `change_id` 回溯到原文区间、
> 修改类型、理由，以及守恒检查的结果。

## 1. 概要

| 项目 | 值 |
|-|-|
| 案例 | `example-minimal-sparse-adaptor` |
| 体裁 | journal |
| 语言 | en (latin) |
| 原稿 | input.md, 1073 字符, 7 段, 12 句 |
| 润色稿 | `polished.md` |
| 原稿指纹 | `d9d9aa892bbe119d` |
| 应用修改 | 7 处 / 6 句 |
| 未采纳建议 | 4 条 |
| 被守恒检查拦下 | 1 条 |
| 待人工确认 | 0 条 |
| 规则库 | 核心 92 条 + 扩展 686 条 |

修改类型分布：

| 修改类型 | 数量 |
|----|---|
| mechanics | 4 |
| model_draft | 1 |
| grammar | 1 |
| terminology | 1 |

## 2. 术语表

| ID | 规范写法 | 中文 | 缩写 | 其它写法 | 出现 | 来源 |
|---|----|---|---|----|---|---|
| T01 | sparse adaptor | 稀疏适配器 | - | Sparse Adaptor, sparse adapter | 5 @ B03-S02 | provided |
| T02 | low-resource | 低资源 | - | low resource | 2 @ B03-S01 | provided |
| T03 | dense retriever | 稠密检索器 | - | - | 1 @ B05-S01 | provided |
| T04 | hard threshold | 硬阈值 | - | - | 1 @ B05-S03 | provided |
| T05 | Sparse Adaptor Layer | - | SAL | SAL | 4 @ B05-S02 | extraction_definition |

### 缩写检查

| 问题 | 缩写 | 细节 | 建议 |
|---|---|---|---|
| abbr_never_defined | Adapter | used 1 time(s) with no expansion in the text | spell out ADAPTER at first use, or confirm it is standard for the venue |
| abbr_never_defined | Adaptor | used 1 time(s) with no expansion in the text | spell out ADAPTOR at first use, or confirm it is standard for the venue |
| abbr_never_defined | BEIR | used 1 time(s) with no expansion in the text | spell out BEIR at first use, or confirm it is standard for the venue |
| abbr_never_defined | Chen | used 1 time(s) with no expansion in the text | spell out CHEN at first use, or confirm it is standard for the venue |
| abbr_never_defined | Fig | used 1 time(s) with no expansion in the text | spell out FIG at first use, or confirm it is standard for the venue |
| abbr_never_defined | Layer | used 2 time(s) with no expansion in the text | spell out LAYER at first use, or confirm it is standard for the venue |
| abbr_never_defined | Our | used 1 time(s) with no expansion in the text | spell out OUR at first use, or confirm it is standard for the venue |
| abbr_never_defined | Recent | used 1 time(s) with no expansion in the text | spell out RECENT at first use, or confirm it is standard for the venue |
| abbr_never_defined | Sparse | used 2 time(s) with no expansion in the text | spell out SPARSE at first use, or confirm it is standard for the venue |
| abbr_never_defined | Table | used 1 time(s) with no expansion in the text | spell out TABLE at first use, or confirm it is standard for the venue |
| abbr_never_defined | The | used 4 time(s) with no expansion in the text | spell out THE at first use, or confirm it is standard for the venue |
| abbr_never_defined | These | used 1 time(s) with no expansion in the text | spell out THESE at first use, or confirm it is standard for the venue |
| abbr_never_defined | We | used 2 time(s) with no expansion in the text | spell out WE at first use, or confirm it is standard for the venue |

## 3. 逐句修改说明

只列出被改动的句子；未列出的句子逐字未改。

| 句子 | 修改 | 类型 | 原文 | 改文 | 理由 |
|---|---|---|---|---|---|
| B03-S01 | C0001 | mechanics | Recent work has shown that sparse adaptation improves retrieval quality on low-resource collections (Chen et al, 2022). | Recent work has shown that sparse adaptation improves retrieval quality on low-resource collections (Chen et al., 2022). | et al. 写法统一。 |
| B03-S03 | C0002 | mechanics | The gain is associated with a smaller adaptor rank, as shown in Fig 2 and Table 1. | The gain is associated with a smaller adaptor rank, as shown in Fig. 2 and Table 1. | 图号应写作 Fig. 3 形式。 |
| B03-S04 | C0003 | model_draft | We observed the same pattern on both low resource collections we evaluated. | The same pattern was observed on both low-resource collections we evaluated. | model draft accepted after the invariant check |
| B05-S01 | C0004 | mechanics | We adapt a dense retriever with a sparse adaptor, and train it for 3 epochs at a learning rate of 2e-5. | We adapt a dense retriever with a sparse adaptor, and train it for 3 epochs at a learning rate of 2e-5. | 合并连续空格。 |
| B05-S04 | C0005 | mechanics | SAL keeps the top 5 % of the activations. | SAL keeps the top 5% of the activations. | 百分号紧贴数字。 |
| B07-S02 | C0006, C0007 | grammar, terminology | These data is consistent with earlier sparse adapter reports. | These data are consistent with earlier sparse adaptor reports. | data 作复数时谓语用 are。；别名统一为规范写法 sparse adaptor |

## 4. 建议（未自动采纳）

这些建议会改变语气、主张强度或作者立场，因此只提示不执行。

| 句子 | 类型 | 原文片段 | 建议 | 理由 |
|---|---|----|---|---|
| B05-S02 | terminology | Sparse Adaptor | sparse adaptor | 统一术语大小写：全篇使用 sparse adaptor（需作者确认：可能是刻意的，如标题、专名或不同的构词） |
| B07-S01 | register | pretty | reasonably | 口语化程度副词。 |
| B07-S01 | register | a lot of | many | 口语化量词；可数性决定 many/much，需人工判断，仅作建议。 |
| B07-S03 | absolutist | always | invariably | 同义替换，绝对断言强度不变。 |

## 5. 被守恒检查拦下的修改

这些改动被建议过，但会破坏数字、限定强度、否定、量词、因果或内容完整性，
已回退原句。保留在此是为了让审阅人看到边界在哪里。

| 句子 | 类型 | 原文片段 | 拟改 | 违反的守恒项 |
|---|---|----|---|------|
| B07-S01 | model_draft | Sparse adaptation is a lot of work to tune, but the results are pretty clear. | Sparse adaptor tuning takes considerable effort, but the results are clear. | quantifier_changed; content_lost |

## 6. 守恒检查

| 项目 | 值 |
|-|-|
| sentences_total | 12 |
| sentences_changed | 6 |
| edits_applied | 7 |
| edits_proposed_not_applied | 4 |
| edits_blocked_by_guard | 1 |
| residual_soft_violations | 0 |

检查维度：

- numbers, percentages, ranges, statistics
- units attached to numbers
- citation keys, bracket numbers, narrative citations, \ref/\label
- figure, table, equation, section and supplementary pointers
- inline and display mathematics, code spans, links
- abbreviations and markup markers
- claim strength (hedge grade, intensifiers, attenuators)
- negation count and scope
- quantifier level
- causal vs. correlational framing
- modality class
- content survival and novelty against the source document vocabulary
- length and sentence count

## 8. 结构与语域观察（未改动文本）

| 类型 | 句子 | 说明 | 建议 |
|---|---|---|---|
| person_usage | B03-S02 |  | reported only: first person is correct in many venues and wrong in others |
| person_usage | B03-S04 |  | reported only: first person is correct in many venues and wrong in others |
| person_usage | B03-S04 |  | reported only: first person is correct in many venues and wrong in others |
| person_usage | B05-S01 |  | reported only: first person is correct in many venues and wrong in others |
| absolutist_wording | B07-S03 |  | reported only: softening this would change the strength of the claim |
| absolutist_wording | B07-S03 |  | reported only: softening this would change the strength of the claim |

## 10. 复现

```bash
python3 scripts/paperpolish.py run --input /input/case.json --out /app/output
python3 scripts/paperpolish.py verify --result /app/output/result.json --input /input/case.json
```

生成时间（UTC）：2026-11-27T12:16:51+00:00

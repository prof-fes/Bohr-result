# 输出 schema（OUTPUT_SCHEMA）

所有产物都在 `--out` 目录；`result.json` 是契约，其余是它的展开。字段名稳定，多出来的字段
只增不减（向后兼容）。

## 1. `result.json`

| 字段 | 类型 | 含义 |
|---|---|---|
| `case_id` | str | 来自 `case.json`，缺失时由首个材料名生成 |
| `status` | `ok`/`partial`/`failed` | 见 `SKILL.md §4`；只有 `ok` 声称完整 |
| `status_reasons` | list[str] | 状态原因（含每个 blocking 缺口的一句话） |
| `skill` / `version` / `generated_at` | str | 产物自述 |
| `input` | obj | `root`、`case_path`、`language`、`materials[]`、`declared_unresolved`、`task_excerpt` |
| `deliverable` | obj | `chapter`、`tables`、`open_questions`、`report`、`title`、`sections`、`word_count` |
| `counts` | obj | `materials/sentences/reused_sentences/parameters/conflicts/datasets/steps/complete_steps/results/baselines/gaps/blocking_gaps/words` |
| `numbers` | list | `{value, sources[], claims[]}`：正文里出现过的每个数字的反向索引 |
| `uncertainty` | obj | `gaps[]`、`conflicts[]`、`implausible[]`、`draft_sentences_rejected[]`、`notes[]` |
| `changes` | list | `{kind, ...}`：`generated`/`reused_sentence`/`rejected_draft_sentence`/`conflict_resolution`/`trimmed_to_budget`/`verification_failure` |
| `sources` | list | 每个材料：`source`、`kind`、`format`、`chars`、`lines` |
| `artifacts` | obj | 文件名 → `{bytes}` |
| `output_contract` | obj | `fields`、`satisfied`、`missing`、`empty`、`brief`、`routes`；字段名先查别名表，再用关键词兜底（含 `split` → 划分、`baseline`/`comparison` → 对照、`param` → 参数表、`step` → 步骤、`limitation`/`failure` → 限制、`method`/`chapter` → 正文），仍匹配不到才写 `null` |
| `verification` | obj | 同 `verification.json`（`status`、`checks_total`、`checks[]`） |
| `<field>` | 任意 | case 要求的每个字段各一个顶层键；路由不到为 `null` |

`output_contract.brief`：从 `task.md` 解析出的 `language`、`limit`、`limit_unit`、
`required[]`、`target`、`style`。

## 2. `claims.json`

```json
{
  "language": "zh", "title": "...", "word_count": 1050,
  "claims": [
    {"claim_id": "C007", "section": "params", "kind": "composed",
     "bold": "", "text": "训练与模型设置方面，优化器为 adamw，学习率为 0.0005……",
     "evidence": ["log/train.log:9", "config/train.yaml:9"],
     "numbers": [{"value": "0.0005", "source": "log/train.log:9"}],
     "gap_refs": [], "priority": 1}
  ],
  "tables": {"T4-2": {"caption": "…", "rows": 15}}
}
```

`kind`：`composed`（Skill 组织句）、`reused`（草稿原句）、`bullet`（条目）、
`code`（命令块）、`lead_in`（引出命令的句子）、`gap_statement`（陈述"材料没有…"，
其依据是缺口而不是原文）。

## 3. `parameters.csv` / `parameters.json`

CSV 列：`id, name, value, unit, target, source, confidence, severity …`
（实际列见文件头；`params.table_rows` 生成）。

`parameters.json`：

```json
{"entries": [{"param_id": "P01", "family": "learning_rate", "name": "lr",
              "label_zh": "学习率", "label_en": "learning rate",
              "value": "0.0005", "value_num": 0.0005, "unit": "", "target": "optimization",
              "source_kind": "log", "source": "log/train.log:9", "snippet": "…",
              "confidence": "high", "implausible": [], "conflicts": [...],
              "variants": [...], "appearances": [{...每次出现...}]}],
 "unknown_config_keys": [{"name": "...", "value": "...", "path": "data.shard", "source": "..."}],
 "conflicts": [{"param_id": "P01", "family": "learning_rate",
                "winner_value": "0.0005", "winner_source": "log/train.log:9",
                "loser_value": "1e-3", "loser_source": "conf/train.yaml:4", "why": "..."}],
 "implausible": [{"param_id": "P02", "value": "999", "reasons": ["…"]}],
 "notes": []}
```

## 4. `datasets.json`

```json
{"records": [{"dataset_id": "D01", "name": "TinyQA", "version": "v2.0", "total": 40000,
              "counts": {"train": 32000, "val": 4000, "test": 4000},
              "ratios": {"train": 0.8, "val": 0.1, "test": 0.1},
              "split_text": "train=32,000 / val=4,000 / test=4,000（0.8 : 0.1 : 0.1）",
              "split_method": "按 8:1:1 随机划分", "preprocessing": ["max_length=256"],
              "purpose": "训练、验证与测试", "sources": [...], "issues": [...],
              "name_source": "config/train.yaml:14", "notes": []}],
 "issues": [{"severity": "blocking", "issue": "split_counts_do_not_sum", "detail": "...",
             "source": "...", "dataset_id": "D01"}],
 "protocol_risks": [{"risk": "selection_on_test", "source": "...", "snippet": "..."}],
 "notes": []}
```

`issue` 取值：`dataset_version_missing`、`split_unknown`、`split_counts_do_not_sum`、
`ratio_vs_count_mismatch`、`ratios_do_not_sum_to_one`、`split_method_missing`（advisory）、
`split_partially_reported`（advisory）、`selection_on_test`。

## 5. `setup.json`

`gpus[]`（`model/count/memory/source/snippet`）、`os`、`python`、`cuda`、`cpu`、`ram`、
`dependencies[]`（`name/version/source/snippet`）、`commands[]`（`command/source/kind`）、
`commit`、`tag`、`seeds[]`、`repeats`、`repeat_sources[]`、`wall_clock`、`budget{}`、
`metrics[]`、`items[]`、`checklist[]`（`key/label/label_zh/label_en/status/value/sources/severity/detail`）、
`notes[]`。`status` ∈ `present`/`missing`。

## 6. `steps.json`

```json
{"steps": [{"step_id": "S01", "title": "数据预处理", "input": "…", "operation": "…",
            "output": "…", "judgement": "…", "derivation": "explicit",
            "source": "notes/steps.md:5", "complete": true, "missing_fields": [],
            "gaps": [], "evidence": [{"source": "...", "quote": "..."}]}],
 "source_kind": "explicit", "complete": 5, "total": 5, "gaps": [], "notes": []}
```

`derivation` ∈ `explicit`（作者编号流程）、`explicit+param`（判据由台账补）、
`phase`（日志阶段）、`command`（脚本命令）、`inferred`（推断骨架）。

## 7. `results.json` / `baselines.csv`

`results.json.rows[]`：`result_id/method/dataset/metric/value/value_num/std/n/budget/source/
snippet/is_ours/origin/scope_match/budget_match/issues/extra`；
另有 `own[]`、`baselines[]`（id 列表）、`metrics[]`、`issues[]`、`comparison_language[]`、
`repro_claims[]`。`scope_match` ∈ `matched`/`matched_metric_only`/`different_dataset`/`unknown`；
`budget_match` ∈ `evidenced`/`known_only`/`unknown`；`origin` ∈ `rerun`/`quoted`/`unknown`。

## 8. `gaps.json` / `gaps.csv` / `open_questions.md`

```json
{"gaps": [{"gap_id": "G01", "kind": "param_conflict", "severity": "blocking",
           "subject": "学习率", "what": "…", "why": "…", "question": "…",
           "needed": "…", "sources": ["log/train.log:9", "conf/train.yaml:4"]}],
 "blocking": 8, "advisory": 6,
 "open_questions": [{"q_id": "Q01", "gap_id": "G01", "severity": "blocking",
                     "question": "…", "needed": "…", "sources": [...]}]}
```

`kind` 常见值：`declared_input_missing`、`material_unreadable`、`no_readable_material`、
`param_conflict`、`param_implausible`、`param_missing`、`reproducibility_missing`、
`dataset_*`、`step_field_missing`、`steps_inferred`、`baseline_*`、`no_results`、
`no_baseline`、`length_over_budget`。

## 9. `verification.json`

```json
{"status": "pass", "checks_total": 29, "checks_passed": 25, "checks_failed": 0,
 "checks_skipped": 4,
 "checks": [{"id": "V05", "name": "no undeclared number in prose",
             "status": "pass", "detail": "31 numbers, all declared", "evidence": []}]}
```

检查项：V01 result.json 可解析、V01b case_id 匹配、V02 状态自洽、V03 章节非空、
V04 句子未被悄悄改、V05 无未声明数字、V06 声明确实打印、V07 句子有依据、
V08 证据定位可解析、V09 参数行可溯源、V10 冲突已披露、V11 划分算术、V12 无未证实同预算断言、
V13 限制具体、V14 复现清单、V15 缺口变追问、V16 无内部 id、V17 步骤完整、V18 参数够用、
V19 数据陈述、V20 结果入章、V21 字数、V22 表结构、V23 无占位符、V24 语言一致、
V25 不确定性已声明、V26 推断步骤已标注、V27 阻塞缺口被追问、V28 产物齐全。

## 10. 退出码

`0` ok · `3` partial · `2` failed / 无可读材料 · `4` 校验未通过 · `5` 用法错误 · `1` 内部错误。

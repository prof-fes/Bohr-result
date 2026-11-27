# paper-kg — 文献知识图谱构建 / evidence-bound literature knowledge graph

> 赛题：阅读15｜文献知识图谱构建（`product-arena-10-760d1a0b`）
> 作品：`paper-kg` 1.0.0 — 规则层直接产出完整交付物的文献知识图谱 Skill

## 一句话

把一批论文转成**带证据的节点与边**：每个节点是一次原文出现，每条边是一次
"线索 + 两个端点都在同一句里"，每个合并与每个拒绝合并都有记录，每个节点和每条边都能
回到 `source_id / paragraph_id / 字符区间 / 原文短引`，并能被第二次独立解析复核。

## 交付物

| 文件 | 内容 |
|-|-|
| `SKILL.md` | Skill 本体：用途、触发条件、调用方式、输入输出、异常处理、预算、限制 |
| `scripts/paperkg.py` | CLI：`probe` / `contract` / `run` / `incremental` / `query` / `verify` / `export` / `selftest` |
| `scripts/pkg/` | 9 个模块：ingest / lexicon / entities / relations / evidence / graph / query / emit / pipeline |
| `scripts/selftest_paperkg.py` | 自动生成 5 类 fixture，104 条不变量，含 3 条反例（必须失败） |
| `config/entity_types.json` | 7 类实体（6 类核心 + dataset 辅助）、标记、词表、停用词 |
| `config/relation_types.json` | 9 类关系、线索正则、类型约束、条件抽取、自述/转述标记、极性 |
| `reference/SCHEMA.md` | `result.json` 全部字段、取值与判定方式 |
| `reference/METHOD.md` | 算法、合并策略、被否掉的替代方案、已踩过的坑、限制 |
| `reference/TROUBLESHOOTING.md` | 现象 → 命令 → 修法，含维护流程 |
| `examples/minimal/` | 一组最小输入 + `run.sh` + `EXAMPLE_OUTPUT.md`（明确标注为示例） |

## 一行跑通

```bash
python3 scripts/paperkg.py run --input /input/case.json --out /app/output
```

无第三方依赖（Python 3.8+ 标准库）；PDF 文本层需要 PyMuPDF，缺失时如实报
`pdf_unparsed`，不猜、不 OCR 编造。

## 它守的四条线

| 要求 | 实现 | 可机械复核的点 |
|-|-|-|
| **抽得准** | 节点只能来自字符区间；`surface == text[start:end]` | `verify` 重新解析输入，任一处不符即 `surface_missing` |
| **连得对** | 线索 + 两个端点必须同句；无端点则进 `skipped[]`；反转语序（`compare X with Y`）单独处理 | 每条边的 quote 必须包含自己的 cue（不变量 V5） |
| **对得齐** | 合并只凭：定义式缩写 / 同名折叠 / 通用尾词；`our model`、`the sample` 强制 instance 化，跨篇永不合并 | `merges[].basis` 与 `conflicts[].decision` 全部可读 |
| **回得去** | 每条节点/边带 `source_id` + `paragraph_id` + 字符区间 + 原文短引 + 证据等级 A–D | 位置是 JATS 段落 ID；合成 ID 标 `synthesized`，绝不冒称 PDF 页码 |

## 数值冲突不"和稀泥"

同一指标、同一数据集、不同数值 → `conflicts[]` 的 `value_conflict`（`keep_separate`），
两个值各自带论文与段落存活，不取平均、不取最大、不排序。
不同数据集 → `scoped_difference`，明确写"不可比、不合并"。
只有当论文自己写了 `contradict / inconsistent with / 不一致`，才产生 `contradicts` **边**。

## 增量更新

```bash
python3 scripts/paperkg.py incremental --input new/case.json --out work/v2 --baseline work/v1/graph.json
```

`node_id = sha1(type|scope|alignment_key)`，加论文不会重编号；`display_id` 从基线继承；
`change_log[]` 写明保留/新增/合并/改类型。不变量里对"重跑 id 与编号完全一致"做了断言。

## 本地验证（真实运行，不是评测成绩）

```bash
python3 scripts/paperkg.py selftest --out /tmp/kg-selftest
# 104/104 invariants passed
```

覆盖的证据形态：嵌套 JSON（JATS 风格）、`{id: text}` 映射、JATS XML、带 `[[pid]]`
锚点的 markdown、中文材料、空目录（必须 `status: failed`）；每条都跑 15 条结构不变量，
外加 3 条反例：篡改引文、伪造节点标签、错段落 ID —— 三者都必须让复核失败。

## 许可与来源

* 代码与文档：本作品原创，随赛题提交。
* `examples/minimal/` 里的两篇"论文"是为示例虚构的材料，不是真实文献，
  也不是任何正式案例的答案。
* 运行期不联网，不读取作者本机的任何个人文件。

## 版本

`1.0.0` · schema `1.0` · vocabulary `1.0` · Python 3.8+ · 仅标准库。
维护：改 `config/*.json` → 跑 `selftest` → 跑 `examples/minimal` → 两处都绿再发布。

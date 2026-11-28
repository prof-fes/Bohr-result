# paper-intro

**引言与相关工作写作 —— 每一句都带回源。**

`paper-intro` 是一个可被 Agent 调用的学术写作 Skill：输入一篇论文（PDF / Markdown /
LaTeX / DOCX / 纯文本 / `case.json`）及其参考文献，输出**引言**与**相关工作**两部分，
并按「研究背景 → 相关工作 → 研究空白 → 本文贡献」四段推进。与常见的"让模型写引言"
不同，本 Skill 的每一条断言都绑定到来源：他人工作的转述来自本文自己的引用句，
本文工作的表述来自本文自己的贡献句，数字只出现在本文印过的地方，逐条可回溯。

```
读材料 → 建台账（工作/分组/空白/断言）→ 写四段 → 从磁盘重读产物 → 25 条不变量复核
```

## 它解决什么问题

引言与相关工作是最容易被评审直接判定的两节，也最容易出现四类硬伤：

| 硬伤 | 常见表现 | 本 Skill 的处置 |
|---|---|---|
| 立不住 | "近年来受到广泛关注"式铺垫 | 背景句取自本文对**具体约束**的陈述；空转句式由 `V13` 拒绝 |
| 分得清 | 按年份逐篇摘要拼接 | 按比较维度分组，每段必须有比较动作（`V15`/`V16`） |
| 说得实 | "然而现有方法存在局限"（无引用） | 空白须由 ≥2 篇已引工作的共同局限/未覆盖场景/冲突结论推出，并附原句（`V09`） |
| 对得上 | 贡献条目找不到对应图表或指标 | 每条贡献绑定证据，绑不上就不写进列表、只在 `uncertainty.json` 报告（`V07`） |

## 快速开始

```bash
SKILL=/skills/weekly-skill
CASE=/input/case.json
OUT=/app/output

python3 "$SKILL/scripts/introforge.py" probe
python3 "$SKILL/scripts/introforge.py" contract --input "$CASE"
python3 "$SKILL/scripts/introforge.py" analyze  --input "$CASE" --out /app/work/analysis
python3 "$SKILL/scripts/introforge.py" run      --input "$CASE" --out "$OUT"
python3 "$SKILL/scripts/introforge.py" verify   --result "$OUT/result.json" --input "$CASE"
python3 "$SKILL/scripts/introforge.py" selftest --out /app/work/selftest
```

纯 Python 3.8+ 标准库，无第三方依赖、无网络调用。PDF 文本层由内置解析器读取，
有 `pdftotext`/`mutool` 时自动升级。

## 产物

| 文件 | 内容 |
|---|---|
| `introduction.md` | 四段式引言（研究背景 / 相关工作 / 研究空白 / 本文贡献） |
| `related_work.md` | 相关工作正文：每组一段，段内比较 ≥2 篇工作 |
| `gap_analysis.md` | 空白的陈述 + 推导依据表（依据工作、共同局限、原文例句、对应断言） |
| `contributions.md` | 可直接进入论文的贡献列表 |
| `related_work_matrix.md` / `.csv` | 工作 × {问题设定, 方法路线, 数据与评价, 报告结论, 适用条件与局限} |
| `references.md` / `.json` | 按目标样式渲染的参考文献（按**本文**首次出现顺序编号） |
| `claims.json` | 台账：每句的引用工作、依据断言、所述空白、来源块与字符区间 |
| `citation_coverage.csv` | 每篇文献的类别（关键/代表/近期/多次引用）、是否被引用、元数据缺口 |
| `uncertainty.json` | 材料缺口、未验证映射、未绑定断言、未对应空白、作者判断项 |
| `report.md` | 人类可读报告：状态、四段如何承接、贡献↔证据表、覆盖情况、待确认项 |
| `verification.json` / `.md` | `verify` 写出的 25 条不变量结果 |
| `result.json` | 契约对象：`case_id`、`status`、`status_reasons`、`output_contract` 路由、数字台账、来源、变更记录 |

## 状态与退出码

`ok`：四段齐全、引用全部可解析、贡献全部绑定；`partial`：某一段缺失或偏薄，
`status_reasons` 逐条说明原因；`failed`：材料读不到，或案卷声明的文件不存在。

退出码：`0` ok · `3` partial · `2` 材料不可读 · `4` 复核失败 · `5` 用法错误 · `1` 内部错误。

## 目录

```
SKILL.md                  Skill 本体（触发条件、用法、方法、限制）
scripts/introforge.py     命令行入口（probe/contract/analyze/run/check/verify/explain/selftest/styles）
scripts/introlib/         引擎（ingest / sections / refwork / works / axes / gaps / claims / draft / verify / pipeline / selftest）
reference/DESIGN.md       模块划分与边界
reference/METHOD.md       写作方法：什么样的背景/分组/空白/贡献算合格
reference/GROUPING.md     分组维度与方法族词表，以及如何扩展
reference/OUTPUT_SCHEMA.md result.json / claims.json 字段字典
reference/TROUBLESHOOTING.md 失败模式与修法
reference/VALIDATION.md   可复现的验证记录
examples/minimal/         最小调用示例（含真实生成的示意输出）
```

## 已知限制

PDF 丢失方括号字形时，逐句归属退化为段级归属并在 `status_reasons` 说明；论文没有
子章节时按方法族聚类，词表外的方法会落到"其他"组并如实报告；空白推导依赖文献本身
是否承认局限，推不出时写成 `insufficient_basis` 并在句中标为作者判断；只输出文本产物，
不生成图。

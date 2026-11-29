---
name: academic-polish
description: >-
  Use when the user asks to polish, revise, proofread or improve the language of
  academic text in English or Chinese — journal manuscripts, theses, grant
  proposals, abstracts, referee responses, or Markdown and LaTeX drafts. Produces
  a minimal-edit revision of the complete text plus a sentence-level change log
  (original, revised, type, reason), a frozen terminology table and a conservation
  report proving that numbers, units, citations, figure references, formulas,
  negation, quantifiers and claim strength were not altered. Do not use for pure
  content questions, translation-only requests, wholesale rewriting, or generating
  new findings.
---

# 学术语言润色 · 守恒优先的最小编辑

一句话：**只改语言，不改结论；每一处改动都能被第三方复核。**

本 Skill 解决的是基础 Agent 最常见的四种失败：

| 基础 Agent 常见失败 | 本 Skill 的约束 |
|---|---|
| 整段重写，限定词消失（`may` 变 `demonstrate`） | 逐句最小编辑 + 限定强度守恒门 |
| 顺手改数字/单位/引用编号 | 六类受保护对象上锁，改动即硬违规 |
| 只给「润色后的文本」，没有逐句说明 | `edits` 必须逐句覆盖，含 `no-change` |
| 术语前后漂移、缩写首现不展开 | 术语表冻结 + 全篇回扫 |

---

## 0. 交付物（先看这个）

每个案例产出一份 `/app/output/result.json`。**最小可用版本**（先写这个，再逐步补全）：

```json
{
  "case_id": "<原样回填 case.json 的 case_id>",
  "status": "partial",
  "status_reason": "in progress",
  "polished_text": "",
  "edits": [],
  "uncertainties": []
}
```

随后按 §4 补全字段。`status` 只允许 `ok` / `partial` / `failed`，
非 `ok` 必须写 `status_reason`。

---

## 1. 何时用 / 何时不用

**用**：润色、改写、审校、校对、统一术语、调整学术语气；输入是一段/一章/一篇稿件；
目标是「改好的完整文本 + 可复核的修改记录」。

**不用**：
- 纯内容问答（「这篇论文的方法是什么」）——不要擅自改写；
- 只要翻译——先翻译，再决定是否润色（若两者都要，在 `edits` 里区分 `translate` 与语言修改，
  并在 `status_reason` 说明）；
- 从零生成研究内容、编造数据或结论。

---

## 2. 输入盘点（开工前 2 分钟）

1. 读 `/input/case.json`，记录：`case_id`、`register`（文体）、`language`、`materials`、`output_contract`。
2. 读 `/input/task.md`，确认本案例的**指定章节**与**处理项**（逐段？术语表？双语对照？修改清单？）。
3. 逐个打开材料文件（`.md` / `.txt` / `.tex` / `.docx` / `.pdf`）；**以实际文件为准**，不要凭文件名猜内容。
4. 立刻写 §0 的骨架 `result.json` 到 `/app/output/`——先有交付物，再迭代。

> 材料缺失、读不出、编码损坏：不要静默跳过。记进 `gaps`，`status` 至少为 `partial`，
> 并在 `status_reason` 写明缺什么。

---

## 3. 六步流程

### Step 1 · 分类（写进结果，不写进正文）

- `register`：`journal` / `thesis` / `grant` / `referee-response` / `abstract` / `conference` / `unknown`
- `language`：`en` / `zh` / `bilingual`
- 输入形态：纯文本 / Markdown / LaTeX；标出公式、引用、图表指向、参考文献块的位置

目标文体不明 → `register: "unknown"`，按期刊论文处理，并在 `uncertainties` 说明。

### Step 2 · 上锁（受保护对象）

六类对象**原样保留**（详见 `references/conservation-checklist.md`）：

| 类别 | 例子 |
|---|---|
| 数值 | `3.5`、`1,024`、`92.4%`、`p < 0.05`、`95% CI 1.2–2.4` |
| 单位 | `mg`、`mg/mL`、`mM`、`°C`、`kPa`、`kDa`、`rpm` |
| 引用 | `[12]`、`[3–5]`、`(Smith et al., 2021)`、`doi:10.…`、`arXiv:1706.03762` |
| 图表/章节 | `Fig. 2`、`Table 1`、`Eq. (3)`、`§3.2`、`图 3`、`表 1` |
| 公式 | `$...$`、`$$...$$`、`\(...\)`、`\[...\]`、`equation` 环境 |
| 缩写 | `SGD`、`BERT`、`DNA`（首现需展开，后续统一） |

有 Python 时先跑一遍扫描（`$SKILL` = 本 Skill 安装目录，通常是 `/skills/weekly-skill`）：

```bash
python3 "$SKILL/scripts/polish_guard.py" scan --text <材料文件>
```

输出里 `locked` 是六类计数，`sentence_list` 是逐句 id 与当前强度级别——后面的 `edits.location` 就用这些 `S1…Sn`。

### Step 3 · 术语冻结

建 `terminology` 表（格式见 `references/terminology-rules.md`）：

- 每个领域术语一条：`term` / `final` / `first_at` / `unified`；
- 同义混用按「作者声明 > 材料 glossary > 多数派（≥ 2/3）」定；
- 多数派不成立就**不改**，列入 `uncertainties`；
- 缩写首现展开：`stochastic gradient descent (SGD)`；中文：`随机梯度下降（SGD）`。

### Step 4 · 逐句最小编辑

**逐句**处理，不逐段重写。对每一句：

- 没有硬错误 → `no-change`，原文照抄；
- 有硬错误 → 只改错误处，保留句子其余措辞、信息结构与全部受保护对象；
- `type` 只能取：`grammar` / `usage` / `register` / `terminology` / `clarity` / `consistency` / `format` / `no-change`
  （判定标准与理由模板见 `references/edit-taxonomy.md`）；
- 每句都进 `edits`——**没改的也要有 `no-change` 条目**，否则无法证明「没改坏」。

禁止：为「更地道」整体重写；把被动改主动、名词化转动词等风格偏好当作错误；
在无作者确认时加强或削弱结论。

### Step 5 · 守恒复核（第二通道）

对改后全文做一次独立复核（不要边改边自我确认）：

```bash
# 比对原文与改文；带 --result 时，已声明的 hedge_changes 可豁免对应告警
python3 "$SKILL/scripts/polish_guard.py" compare \
  --original <原文文件> --revised <改后文件> --result /app/output/result.json
```

硬违规（`number_*` / `citation_*` / `figure_*` / `formula_*` / `hedge_up` / `hedge_down` /
`negation_changed` / `quantifier_changed` / `sentence_removed`）必须处理，三选一：

1. **回退**该处改动（首选）；
2. **改小**：保留意图，把受保护对象放回去；
3. **声明**：仅限强度变化——写进 `hedge_changes`（`location` / `from_level` / `to_level` / `note`）
   并列入 `uncertainties`；数值、引用、公式、图表指向**永远不能**用声明放行。

判定标准见 `references/hedge-strength.md`（0–5 级，冲突时按
数值 > 引用 > 公式 > 否定/量词 > 因果 > 强度 > 措辞 的优先级取舍）。

没有 Python：按 `references/conservation-checklist.md` 人工逐项核对，结论必须一致。

### Step 6 · 组装、自检、落盘

1. 组装完整 `result.json`（§4）；
2. 有脚本就跑一遍契约校验：
   ```bash
   python3 "$SKILL/scripts/polish_guard.py" check --result /app/output/result.json --case /input/case.json
   ```
3. 按 §7 的八问自检；
4. 写 `/app/output/result.json`，并把可编辑的改稿另存为 `/app/output/polished.md`（若案例要求）。

---

## 4. `result.json` 契约

```json
{
  "case_id": "case-001",
  "status": "ok",
  "status_reason": "12 句全部处理：5 句修改、7 句保留；1 处强度调整已声明。",
  "register": "journal",
  "language": "en",
  "source_files": ["draft.md"],
  "polished_text": "<润色后的完整文本，保留 Markdown/LaTeX 结构>",
  "edits": [
    {
      "location": "S3",
      "original": "<原文完整句>",
      "revised": "<改后完整句；no-change 时与 original 相同>",
      "type": "grammar",
      "reason": "主谓一致：复数主语 results 用 suggest；未改数值与引用。"
    }
  ],
  "terminology": [
    {"term": "SGD", "final": "SGD", "first_at": "S2", "unified": true, "variants": ["stochastic gradient descent"]}
  ],
  "hedge_changes": [
    {"location": "S7", "from_level": 5, "to_level": 2, "note": "原文 will surely 属绝对化断言，材料只支持 may；请作者确认。"}
  ],
  "locked_tokens": {"numbers": 9, "citations": 1, "figures": 1, "formulas": 0, "verified": true},
  "gaps": [],
  "uncertainties": ["S7 强度由 5 降到 2，需作者确认。"]
}
```

**硬性要求**

- `case_id` 必须与 `case.json` 一致；
- `edits` 覆盖全文每一句（含 `no-change`）；
- 每条 edit 给完整的 `original` / `revised`，不允许只写「已润色」；
- `uncertainties` / `hedge_changes` 没有内容也要给空数组；
- `status=ok` 表示「契约字段齐全且守恒检查通过」，材料不全或未核完就写 `partial`。

**契约字段路由**：`case.json` 的 `output_contract` 若声明了本契约之外的字段名（如 `glossary`、
`bilingual`、`change_summary`），**逐个补齐同名顶层字段**，不要改名、不要省略；
无法满足的写 `null` 并在 `uncertainties` 说明原因。双语任务的标准字段是
`bilingual: [{zh, en, para}]`，中英两侧的数字、引用编号、图表指向必须一一对应。
完整 Schema 见 `schema/result.schema.json`；有 Python 时可加 `--schema` 校验：

```bash
python3 "$SKILL/scripts/polish_guard.py" check --result /app/output/result.json \
  --case /input/case.json --schema "$SKILL/schema/result.schema.json"
```

---

## 5. 异常与降级矩阵

| 情况 | 处置 |
|---|---|
| 材料文件缺失 / 打不开 | `status=partial` 或 `failed`，`gaps` 写明缺失路径，绝不润色 `task.md` 或 `case.json` 充数 |
| 编码混乱 / 乱码 | 定位乱码区段，`status=failed` 或 `partial`，不猜测改写 |
| 公式与正文混排 | 公式原样保留，只改外围叙述 |
| 中英日混排 | 按段落判定主语言，非主语言段落原样保留并在 `uncertainties` 标注 |
| 术语表内部冲突 | 以材料声明为准；冲突项列入 `uncertainties`，不静默选边 |
| 目标文体不明 | `register=unknown`，按期刊论文处理，提示可切换 |
| 超长文本（> 15k 词） | 分段处理，`edits` 用 `§n ¶m` 定位；先交第一段，再补全文 |
| 改后与原文完全相同 | 合法（幂等），但 `status_reason` 要说明「逐句核对后无需改动」，并列出 `no-change` |
| 无 Python 环境 | 跳过脚本，按 `references/conservation-checklist.md` 人工核对，结论一致 |

---

## 6. 交付前八问

1. `polished_text` 是**完整文本**，不是摘要或片段？
2. 每一句都有 `edits` 条目（含 `no-change`）？
3. `case_id`、`output_contract` 的每个字段都在？
4. 数值、单位、引用、图表指向、公式，与原文逐字一致？
5. `hedge_changes` 里的每一条都同时出现在 `uncertainties`？
6. `status` 与实际完成度一致（没有把「只做了一半」写成 `ok`）？
7. 术语表里的 `final` 在正文里确实统一了？
8. 通读改后全文，是否还有「为了顺口而改变意思」的句子？

八问有任一为「否」，改完再交。

---

## 7. 设计要点（为什么这样能稳住）

1. **双通道**：改写通道与复核通道分离；复核看的是「原文 vs 改文」，不是「我以为改了什么」。
2. **守恒门**：六类受保护对象做多重集比对，强度做逐句级别比对；违规必须回退或声明。
3. **逐句留痕**：`edits` 是全量记录，不是变更摘要；评审可据此判断每处该不该改。
4. **契约驱动**：输出按 `output_contract` 路由，字段缺失即视为未交付。
5. **诚实降级**：材料不足、无 Python、超长文本都有明确降级路径，不静默成功。
6. **有对照证据**：`examples/gain/` 保存了同一段输入在「无 Skill 基线」与「本 Skill」下的产物，
   用同一把尺子量：契约覆盖 1/5 vs 5/5，守恒门硬违规 1 vs 0，逐句记录 0 vs 7/7。
   `python3 src/reproduce.py` 会把这三组数字重算进 `results/gain.json`（单样本，不外推）。

---

## 8. 文件地图

```
SKILL.md                              本文件（入口）
references/hedge-strength.md          0–5 级强度表与守恒规则
references/conservation-checklist.md  六类受保护对象与复核动作
references/terminology-rules.md       术语表格式、缩写、大小写与双语对齐
references/register-guide.md          五种文体的语气与语域
references/edit-taxonomy.md           8 种修改类型与理由模板
examples/minimal/                     英文合成输入 + 完整 result.json（示例，非评测案例）
examples/bilingual/                   中文合成输入 + 中英对照 result.json（示例）
examples/gain/                        使用增益对照：基线产物 + 协议 + 度量（可复算）
examples/before-after.md              7 组判定口径示例（含反例）
schema/result.schema.json             result.json 的 JSON Schema
scripts/polish_guard.py               守恒门（scan / compare / check / selftest / demo）
src/reproduce.py                      包自检入口（生成 results/validation.json、gain.json）
```

**限制**：本 Skill 只做语言层编辑，不判断研究内容是否正确；不做翻译主任务；
不生成新数据或新结论。脚本是加速器，不是唯一路径——没有 Python 时按 references 人工核对。

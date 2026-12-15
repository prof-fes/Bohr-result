---
name: research-stat-audit
description: 零依赖科研统计分析与可复核证据引擎。显式审计缺失、重复、离群值、混合类型与单位，先检查正态性/方差齐性等假设，再按设计选择并运行两组、多组、配对、列联、比例、相关与 OLS 回归，输出效应量、置信区间、多重校正、敏感性分析、可复现证据与被审计的解释；把实际结果按 output_contract 映射为 result.json 并用 verify_contract 终检。
---

# research-stat-audit：科研统计分析与结果解读 Skill

> 用途：把一份带缺失、重复、离群值、混合类型或单位不明的科研数据，处理成**可以统计、可以复算、可以读懂**的结果；既给出数字，也保留计算依据、假设检查、效应量、区间、限制与异常说明。
> 本 Skill 的核心是一个**纯 Python 标准库**脚本 `scripts/stat_analysis.py`（约 445 KB，单文件，无需安装任何包，不联网，不调用 R/SciPy，不伪造统计软件输出）。所有数字都由当前输入实时计算，**不硬编码任何数据集、UCI 数值或结论**。

---

## 0. 运行时契约（必须先读）

| 项目 | 约定 |
|---|---|
| Skill 安装位置 | `/skills/weekly-skill/`（`SKILL.md` 与 `scripts/` 在此目录下；若实际挂载路径不同，把下文命令中的 `/skills/weekly-skill` 换成 `SKILL.md` 所在目录） |
| 原始输入 | `/input/case.json` 与 `/input/task.md`；材料文件位于 `/input/`（可能是 CSV/TSV/JSON/SQLite，或题面提到的其他附件）。**先读实际文件，不凭文件名/领域标签/旧记忆猜内容**。 |
| 工作目录 | `/app/work/`（放分析计划 `spec.json`、中间 `analysis.json`、日志；运行产物可为二进制但最终 JSON 要保持合法） |
| 最终产物 | `/app/output/result.json`（必须含 `case_id` 与原题 `output_contract` 的全部必填字段）；证据/分析 JSON 可放 `/app/output/analysis.json` 等，确保被引用的文件真实存在 |
| 预算 | **64 次模型请求、900 秒、每次回复 16384 tokens（含推理）**。脚本一次运行通常 1–20 秒；不要反复跑大范围 `auto`。**尽早保存诚实的部分成果，再增量改进**。 |
| 工具边界 | 不联网、不读 token、不调用 Playground submit/GitHub、不安装依赖、不修改校验器；只用只读方式访问输入与 SQLite。 |
| 终检 | 每次写/改完 `result.json` 都运行：`python3 -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json` |
| 官方案例 | 固定 3 个正式案例不随本包提供；**本包不包含、不预测、不编造隐藏答案或白板结果**。`--demo` 是内置合成示例，`--self-test` 只用合成数据；它们都不是正式案例结果。 |

**最终必须同时满足三件事**：`case_id` 与 `case.json` 一致；`output_contract` 要求的字段全部存在、非空且类型正确；所有数值都能回溯到本次实际运行的 `analysis.json`。

---

## 1. 触发时机与适用边界

**适用**：科研/实验/临床/问卷/数据库导出的表格数据分析，需要描述统计、两组/多组比较、配对前后比较、分类关联、比例/风险、相关、OLS 回归、效应量、置信区间、假设检查、异常处理与结果解读。
**不适用（须明确说明，不要硬套）**：实验方案设计、样本量估算、论文写作；因果识别（IV/DID/RDD/中介）、生存分析、Logistic/泊松/非线性/混合效应/加权回归、复杂抽样（权重/聚类/分层）、参数重复测量 ANOVA/球形性检验、Tukey HSD/Games-Howell、r×c 稀疏表 Fisher-Freeman-Halton 精确检验、多重插补、时间序列预测、绘图渲染（脚本只给图表选择建议，不输出图片）。若 `task.md` 要求这些，说明未覆盖、给出可落地的替代分析/描述并写入 limitations；**不得把 OLS 结果冒充 Logistic，也不得伪造软件输出**。

---

## 2. 硬规则（任何一步都不得违反）

1. **真实计算**：每个数字来自本次 `stat_analysis.py` 输出；不凭记忆、不凭公开数据集名称填写；不编造 p 值、df、CI、software 版本、官方评分或白板结论。
2. **缺失**：不填 0、不静默插补、不默认整行删除而不报告。每个分析只使用该分析变量上的完整观测，报告 `n` 与排除数；高缺失（默认 >20%）必须写入限制。
3. **重复**：默认把**完全重复行**视为重复记录并去重（`--duplicates drop`），但一定报告原始/保留行数与重复组。若题面/数据字典说明是合法的重复测量（如重复化验、多中心同值），用 `--duplicates keep` 并说明理由；按键去重用 `--dedup-key`（会报告）。
4. **离群值**：默认只按 Tukey 1.5×IQR 标记并保留主分析，同时自动给出剔除/还原的敏感性分析；不默认删除。只有任务/数据字典有依据时才用 `--outliers exclude` 或 `--outliers winsorize`，且必须同时报告原数据敏感性结果并说明。
5. **异常不掩盖**：混合类型、无法解析为数值、零方差、样本不足、稀疏列联表、秩亏、SQLite 多表/查询失败等，要么脚本明确 status=`partial`/`not_applicable`/`insufficient_data`/`error`，要么返回 rc=2；**不得把它们写成“正常完成”**。
6. **先假设后检验**：不盲目套 t/ANOVA。`compare`/`paired`/`correlate`/`regress` 会自动检查正态性/方差齐性/残差/共线性/影响点，并把假设、选择规则与备选检验一并输出。`--method` 覆盖只能用于预先指定的主分析，不能“换方法凑显著”；覆盖导致假设偏离时要在结果中写明。
7. **效应量 + 区间**：每个主检验必须报告匹配的效应量、置信区间与方向；不能只报 p。均值差/配对差 CI 与检验一致；标准化效应量给出 CI 口径；相关给 Fisher z（近似）CI；比例给 Clopper-Pearson 精确 CI；回归给系数 CI 与 HC3 稳健 SE。
8. **多重比较**：同一族（同一分组列下多个结局、相关矩阵、明确写入同一 `family` 的多个检验）用 `p_holm`（FWER）作为主要校正结论；`p_bh` 仅作探索性参考；事后两两比较只在 omnibus 显著或明确 `--posthoc always` 时报告，且用 Holm。**不得把未校正的 raw p 当作族内显著结论。**
9. **区分统计显著与实际重要**：`p<α` 只说“有统计学意义/关联”，不说“证明有效/导致”；`p≥α` 只说“未发现统计学显著差异/证据不足”，**不说“无差异/等效”**，要引用 CI 与 MID 的不确定性。Cohen 惯例标签只是参照，不是实际重要性判定。
10. **因果与泛化**：观察性/非随机化数据只写关联或条件关联；因果结论需设计（随机化/对照/时序）与领域论证；不把样本结果外推到未抽样人群；相关≠因果，回归系数是控制模型变量后的条件关联。
11. **单位与字段**：单位只从表头括号（如 `biomarker (mg/L)`）或 `--units "列=单位"` 取得；未给出时明确写“单位未指定，按原始数值口径”，不猜测、不静默换算。SQLite 要报告表/查询、声明类型与推断类型（`cleaning.columns`、`input.meta.declared_types`）。
12. **不伪造复现证据**：`reproduce` 里只写真实执行过的 argv、输入 sha256、seed、bootstrap 次数与工具版本；`SUBMISSION.md`/文档只写实际做过的验证。bootstrap 固定 `seed`（默认 20240517），同输入同参数结果可复现。

---

## 3. 标准工作流（按预算执行，先保存再改进）

### Step 1｜勘察（约 2–4 次请求）
1. 列出 `/input` 实际文件与大小（只读）；读取 `/input/task.md` 全文；读取 `/input/case.json`（重点：`case_id`、`output_contract`、数据字典/字段说明、任何约束）。
2. 若 `case.json` 较大，用 Python 只打印关键字段与其结构，不要把整个 JSON 塞进上下文。
3. 打印契约要求（无需先读数据）：
   `python3 -B /skills/weekly-skill/scripts/stat_analysis.py --mode contract --case /input/case.json`
4. 若数据是 SQLite：先 `--list-tables` 看表名、列名、声明类型与行数，再决定 `--table`/`--sql`。

### Step 2｜数据画像（1–2 次请求）
- 常规表格（CSV/TSV/JSON）：
  `python3 -B /skills/weekly-skill/scripts/stat_analysis.py --mode profile --input /input/<data>.csv --case /input/case.json --out /app/work/profile.json`
- SQLite（多表必须显式指定）：
  `python3 -B /skills/weekly-skill/scripts/stat_analysis.py --mode profile --input /input/<data>.sqlite --table <表名> --case /input/case.json --out /app/work/profile.json`
- 读 `profile.json` 的 `cleaning.columns`（类型/角色/单位/缺失）、`cleaning.missing`、`cleaning.duplicates`、`cleaning.outliers`、`warnings`、`case.contract_requirements`。
- 根据题面确认：分析单位（行=一人/一样本？）、分组列及顺序、结局列、配对结构、单位、缺失/重复/离群值的业务含义、需要哪些分析、输出契约必填字段。
- **不要**仅凭列名猜语义；对照 `task.md` 的数据字典/字段说明。若字段口径冲突且无法从文件判定，在结果中标为“需人工确认”，不要硬算。

### Step 3｜写分析计划 `/app/work/spec.json`（1 次请求，集中完成）
优先用 **`--mode spec`** 把题面要求一次性映射成分析条目；不要用 `--mode auto` 的探索性结果直接当最终交付（auto 只适合不知道数据结构时摸底）。Spec 是数组或 `{"analyses":[...]}`；每个条目是一个分析（相关矩阵会按列对展开为 `A6.1, A6.2, ...`）。

**条目类型与字段**（`type` 必填；`label`、`family`、`alpha`、`ci`、`outliers` 可选；`family` 相同的检验会做族内 Holm/BH 校正）：

| type | 必填 | 可选（常用） | 用途 |
|---|---|---|---|
| `describe` | `columns`（数组；省略=全部非 ID 列） | `label` | 连续变量均值/SD/中位数/IQR/偏度/峰度/均值 CI/离群值；分类变量频数/百分比 |
| `compare` | `group`, `value` | `groups`（水平顺序，第一个为 A/参照）、`method`、`alternative`、`outliers` | 独立两组（auto: Student/Welch/Mann-Whitney）或 k≥3 组（auto: ANOVA/Welch ANOVA/Kruskal-Wallis + 事后比较） |
| `paired` | 宽表 `paired:[col1,col2,...]`；或长表 `subject`,`group`,`value` | `levels`（条件顺序）、`method`、`alternative`、`posthoc`、`outliers` | 2 条件配对 t/Wilcoxon；k≥3 条件 Friedman + Kendall's W + 事后 Wilcoxon/Holm |
| `assoc` | `row`, `col` | `event`（把某列水平放第一位作为事件）、`groups`（行水平顺序）、`method` | r×c 列联表：Pearson χ²、Yates（2×2）、Fisher 精确（2×2）、Cramér's V、OR/RR/RD（2×2） |
| `proportion` | `value`（二分类结局列） | `group`（省略=单样本）、`success`（成功水平，默认 `"1"`）、`groups`、`null_p`、`method` | 单样本比例（Clopper-Pearson+Wilson+精确二项）；两组风险差/RR/OR+Fisher/χ² |
| `correlate` | `columns`（≥2 列） | `method`（auto/pearson/spearman/kendall）、`missing`（available/listwise）、`outliers`、`alternative` | 成对相关：Pearson/Spearman（+ n≤300 或显式 kendall 时 Kendall τ-b）、Fisher z CI、离群值敏感性、族内校正 |
| `regress` | `y`, `x`（数组） | `method`（auto/ols）、`outliers` | OLS：数值预测变量原尺度；分类预测变量自动 k−1 哑变量（第一水平参照）；系数/CI/HC3/VIF/BP/残差/影响点/R²/adj R²/f² |

**常见问法 → 条目映射**：
- “两组均值/中位数有无差异、差异多大” → `compare`（k=2）；题目指定了组顺序时写 `groups:["control","treatment"]`（方向变成 control − treatment，解释要一致）。
- “三组/多组比较 + 两两差异” → `compare`（k≥3，一个条目即可；omnibus + 自动 posthoc；`posthoc:"always"` 仅在题目要求计划性比较时使用）。
- “前后/干预前后变化” → `paired`（宽表）或长表 `--subject --group --value`。
- “分类变量是否相关/列联表” → `assoc`；若 2×2 且关心事件风险，可另加 `proportion`（带 `group`）得到 RD/RR/OR 与精确检验。
- “比例/阳性率/不良事件率” → `proportion`（单组或两组）。
- “相关/相关矩阵/共变” → `correlate`；多个列时自动同族校正。
- “回归/预测/控制协变量后的关联/解释 R²” → `regress`；分类预测变量可直接写入 `x`。
- “描述统计/清洗报告/数据质量” → `describe` + 把 `cleaning` 内容写进结果；必要时另加 `--mode profile`。
- 多个相关问法放进同一 spec，给同一主题设置 `family`（例如所有主要组间比较同族，相关矩阵同族，探索性关联另族），避免把探索性检验和主检验混在一个族里。

**示例 spec（把列名/分组换成实际数据；数值仅示意）**：
```json
{
  "analyses": [
    {"type": "describe", "columns": ["score", "biomarker", "group", "severity"], "label": "描述统计与频数"},
    {"type": "compare", "group": "group", "value": "biomarker", "groups": ["control", "treatment"], "family": "primary", "label": "biomarker 组间比较"},
    {"type": "compare", "group": "group", "value": "score", "groups": ["control", "treatment"], "family": "primary", "label": "score 组间比较"},
    {"type": "proportion", "group": "group", "value": "responded", "success": "1", "groups": ["control", "treatment"], "family": "primary", "label": "响应率组间比较"},
    {"type": "assoc", "row": "group", "col": "severity", "event": "mild", "label": "group × severity 关联"},
    {"type": "paired", "paired": ["before", "after"], "label": "前后配对变化"},
    {"type": "correlate", "columns": ["biomarker", "score", "age"], "family": "secondary", "label": "相关矩阵"},
    {"type": "regress", "y": "score", "x": ["biomarker", "age", "group"], "family": "secondary", "label": "OLS: score ~ biomarker + age + group"}
  ]
}
```
> 注：`paired` 与 `compare` 同时出现在同一份两臂数据里通常不必要；按题面设计裁剪。若数据是两臂前后测，优先分析“组间变化”（如对 change 做 compare，或回归控制基线；本脚本不自动做 ANCOVA 交互项）。

### Step 4｜运行主分析并审读（1–2 次请求）
```bash
python3 -B /skills/weekly-skill/scripts/stat_analysis.py --mode spec --input /input/<data>.csv --spec /app/work/spec.json --case /input/case.json --out /app/work/analysis.json --print summary
```
- SQLite：把 `--input` 换成 db 路径，并加 `--table <表>` 或 `--sql "SELECT ..."`（只读单条 SELECT/WITH）。
- 若混入非数值/单位后缀/缺失标记：按数据字典决定 `--numeric <列>`（会把无法解析值显式计为缺失并警告）、`--missing-tokens "unknown,缺失"`、`--units "列=单位;列2=单位"`、`--categorical <列>`、`--id-cols <列>`、`--ignore <列>`。
- 若重复行是合法重复测量：加 `--duplicates keep`（或 `--duplicates flag`）。若题面明确要求剔除某类记录，用 `--dedup-key` 并说明。
- 读 `analysis.json` 时**按以下顺序核对**：
  1. `summary.status_counts` 与 `warnings`：有没有 `error` / `not_applicable` / `insufficient_data` / `partial`？原因是什么？能否通过正确参数修复（列名、单位、分组顺序、success 水平、缺失标记）？
  2. `cleaning`：原始/保留行数、重复、缺失、离群值、单位；把这些写进结果与限制。
  3. 每个 `analyses[]`：`n`、`assumptions`、`method_decision`、`primary_test`（`p_value`、`p_value_holm`、`df`、`statistic`）、`effect_sizes`/`estimate`（CI、方向、单位）、`sensitivity`（`conclusion_changed` 必须报告）、`posthoc`、`multiplicity`、`interpretation.summary_zh/caveats_zh`。
  4. `limitations` 与 `reproduce`。
- 若结果不合理（如效应量与描述统计不一致、CI 极宽、`sensitivity.conclusion_changed=true`、离群/缺失比例高）：在 result 里如实说明，必要时补做敏感性/描述分析；**不要修改数据或挑方法掩盖**。
- 确实需要覆盖默认方法时：`--method student|welch|mannwhitney`（两组）、`anova|welch_anova|kruskal`（多组）、`paired_t|wilcoxon`（配对）、`pearson|spearman|kendall`（相关）、`chi2|fisher`（列联/两组比例）。覆盖后原因与假设偏离由输出记录，报告必须写明“预先指定/按题面要求”。

### Step 5｜把实际结果映射为 `/app/output/result.json`（1–3 次请求）
1. 若还没看契约：重看 `case.json` 的 `output_contract`、`task.md` 的交付清单与 `case.contract_requirements`（`required_paths`、`mode`）。
2. 先复制证据文件，保证引用可解析：
   `cp /app/work/analysis.json /app/output/analysis.json`（result 中引用它时，`path` 类字段用相对 `result.json` 的 `analysis.json` 或绝对 `/app/output/analysis.json`）。
3. 用 Python 读取 `/app/work/analysis.json`，**只从实际字段取值**构造 `result.json`（不要手抄/心算/改写数字；可写一个小脚本做映射，再人工审读文本）。
4. 必填字段优先级：`case_id`（与 `case.json` 完全一致）→ `output_contract` 所有 required → `task.md` 明确要求的字段 → 其余（summary、findings/results、evidence、limitations、status、methods、warnings、reproduce）。
5. 若契约是 `additionalProperties:false`，只放 schema 允许的字段；若没有该限制，可附加 `analysis_file`、`reproduce`、`cleaning_summary` 等便于复核的字段，但不要用 `path`/`file`/`file_path`/`artifact_path`/`output_path`/`source_path` 这些键名放非文件字符串（`verify_contract.py` 会把它们当本地文件检查存在性）。
6. 字段映射参考（按题面契约实际字段名调整）：

| 题面/契约常见要求 | 从 `analysis.json` 取的实际字段 |
|---|---|
| 样本量/清洗后 n/分组 n | `cleaning.rows_retained`、`analyses[].n.analysed`、`analyses[].n.by_group` / `analyses[].n.analysed_subjects` |
| 数据清洗规则/日志 | `cleaning.cleaning_log`、`cleaning.duplicates`、`cleaning.missing`、`cleaning.outliers`、`cleaning.columns` |
| 缺失处理 | `cleaning.missing.per_column`、`analyses[].n.excluded_missing*`、`warnings`（`missing_values`/`high_missingness`） |
| 重复记录 | `cleaning.duplicates.exact_duplicate_groups`、`rows_after_exact_dedup`、`policy`、`key_duplicates` |
| 离群值 | `cleaning.outliers.by_column`、`analyses[].outliers`、`analyses[].sensitivity` |
| 假设检查 | `analyses[].assumptions`、`assumptions_met`、`method_decision`、`secondary_tests` |
| 检验统计量/df/p | `analyses[].primary_test`（`statistic`、`df`、`p_value`、`p_value_holm`、`p_value_bh`、`significant`、`alternative`、`name`） |
| 效应量/方向/大小 | `analyses[].effect_sizes`（每项 `name`/`role`/`value`/`ci`/`ci_method`/`magnitude`/`direction`） |
| 均值差/位置差/风险差及 CI | `analyses[].estimate`（`value`、`ci`、`ci_method`、`direction`、`unit`）；参数对照见 `secondary_estimates` |
| 多重比较/事后比较 | `analyses[].multiplicity`、`analyses[].posthoc.comparisons`（`p_holm`/`p_bh`） |
| 单位/字段口径 | `cleaning.columns[].unit`、`variables.unit*`、`cleaning.units`、`input.meta.declared_types`（SQLite） |
| 结果解释/限制/不确定性 | `analyses[].interpretation.summary_zh`、`caveats_zh`、`limitations`、`warnings`、`assumptions_met` |
| 图表选择建议 | `analyses[].charts`、`cleaning`；脚本不渲染图片；如契约要求图片文件，用环境可用工具生成后放进 `/app/output/` 并说明 |
| 复现/代码/环境 | `reproduce.argv/command/input_sha256/seed/bootstrap_reps/python_version/tool_version`、`command`、`input.sha256` |
| 状态/异常/人工确认 | `analyses[].status`、`reason`、`error`、`warnings`；`summary.status_counts` |

7. 建议 `result.json` 至少包含（**若契约未禁止附加字段**）：`case_id`、`status`（ok/partial/failed 与原因）、`summary`、`findings`/`results`（带数字与证据定位）、`cleaning`（或摘要）、`methods`、`evidence`（`analysis_file`、`input_sha256`、`reproduce`）、`limitations`、`warnings`、`manual_review`。文本里的每个数字都要与 `analysis.json` 一致（可附 `analysis_id` 与字段路径）。
8. **不要**把 `examples/minimal_example.md` 的合成数值或本说明中的示例数值写进正式 `result.json`；它们只是接口示意。

### Step 6｜契约终检与修复（1–3 次请求，务必留足）
```bash
python3 -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json
```
- `"status": "pass", "contract_status": "pass"` → 可交付；再自查 `task.md` 中非结构化要求、`case_id`、单位、解释措辞、文件存在性。
- `"status": "fail"` → 按 `errors` 逐项修复：缺必填字段/为空/类型不符/`case_id` 不一致/引用的 `path` 文件不存在；修完重跑，直到 pass。
- `"status": "unverified"` → 通常是契约是自然语言文本或无法解析（`contract_status` 不是 pass）；**不要伪造 pass**：按 `task.md` 人工逐项对齐字段，把 `verify_contract` 的 unverified 结果与理由写进证据/限制；可 `--allow-unverified` 仅用于命令成功退出，不可宣称已验证通过。
- 若 `verify_contract.py` 本身报错：只读检查 `--case`/`--result` 路径与 JSON 合法性；**不要修改校验器**。

### Step 7｜收尾（1 次请求）
- 确认 `/app/output/result.json` 与引用的分析文件在 `/app/output/` 中；确认 `status` 与实际相符（部分完成必须写明缺什么、为什么、下一步）；确认没有把未跑的分析写成完成。
- 最终回复/交付说明只写实际结果、文件、验证命令与限制；不写官方评分、不写“白板对比结论”、不写未做过的验证。

---

## 4. 常用 CLI 速查（全部 `python3 -B /skills/weekly-skill/scripts/stat_analysis.py ...`）

```bash
# 契约与自检/合成演示（合成数据，非正式案例）
python3 -B /skills/weekly-skill/scripts/stat_analysis.py --mode contract --case /input/case.json
python3 -B /skills/weekly-skill/scripts/stat_analysis.py --self-test
python3 -B /skills/weekly-skill/scripts/stat_analysis.py --demo --out /app/work/demo_analysis.json
# 数据画像 / 探索（auto 仅用于摸底；最终建议用 spec）
python3 -B /skills/weekly-skill/scripts/stat_analysis.py --mode profile --input /input/data.csv --out /app/work/profile.json
python3 -B /skills/weekly-skill/scripts/stat_analysis.py --mode auto --input /input/data.csv --out /app/work/auto.json --bootstrap 1000
# 单问法
python3 -B /skills/weekly-skill/scripts/stat_analysis.py --mode describe --input /input/data.csv --columns "score,biomarker,group" --out /app/work/describe.json
python3 -B /skills/weekly-skill/scripts/stat_analysis.py --mode compare --input /input/data.csv --group group --value score --groups control,treatment --out /app/work/compare.json
python3 -B /skills/weekly-skill/scripts/stat_analysis.py --mode paired --input /input/data.csv --paired before,after --out /app/work/paired.json
python3 -B /skills/weekly-skill/scripts/stat_analysis.py --mode assoc --input /input/data.csv --row group --col severity --out /app/work/assoc.json
python3 -B /skills/weekly-skill/scripts/stat_analysis.py --mode proportion --input /input/data.csv --value responded --group group --success 1 --out /app/work/proportion.json
python3 -B /skills/weekly-skill/scripts/stat_analysis.py --mode correlate --input /input/data.csv --columns "biomarker,score,age" --out /app/work/correlate.json
python3 -B /skills/weekly-skill/scripts/stat_analysis.py --mode regress --input /input/data.csv --y score --x "biomarker,age,group" --out /app/work/regress.json
# SQLite（只读；多表必须 --table 或 --sql）
python3 -B /skills/weekly-skill/scripts/stat_analysis.py --input /input/data.sqlite --list-tables
python3 -B /skills/weekly-skill/scripts/stat_analysis.py --mode profile --input /input/data.sqlite --table measurements --out /app/work/profile.json
python3 -B /skills/weekly-skill/scripts/stat_analysis.py --mode compare --input /input/data.sqlite --sql "SELECT arm, value FROM measurements WHERE value IS NOT NULL" --group arm --value value --out /app/work/compare.json
# 最终主分析（推荐）
python3 -B /skills/weekly-skill/scripts/stat_analysis.py --mode spec --input /input/data.csv --spec /app/work/spec.json --case /input/case.json --out /app/work/analysis.json --print summary
# 只读参数示例：--duplicates keep / --dedup-key patient_id / --outliers exclude / --outliers winsorize / --missing listwise / --missing-tokens "unknown,缺失" / --units "score=points;biomarker=mg/L" / --numeric value / --categorical sex / --method welch / --alternative greater / --posthoc always / --strict / --bootstrap 0
# 契约终检
python3 -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json
```
查看全部参数：`python3 -B /skills/weekly-skill/scripts/stat_analysis.py --help`（顶层 `--help` 列出所有选项；`verify_contract.py --help` 同理）。退出码：`0` 分析完成（逐条看 `status`）；`2` 用法/输入/规格错误或 `--strict` 未全 ok；`1` 未预期的内部错误。

---

## 5. 方法选择与输出字段速查

### 5.1 自动选择规则（输出 `method_decision` 完整记录）
- **两独立组**（`compare`，k=2）：每组 n≥3 且 Shapiro-Wilk p≥α（n>5000 用 D'Agostino-Pearson K²）视为正态；Brown-Forsythe Levene p≥α 视为方差齐。正态+方差齐→Student t；正态+方差不齐→Welch t；非正态且任一组 n<30 或 max|偏度|>1.5→Mann-Whitney U；非正态但两组 n≥30 且偏度≤1.5→Welch t（CLT），并同时报告 MWU。**三法始终都给出**（主检验 + secondary_tests + 效应量/CI）。
- **多组**（`compare`，k≥3）：正态+方差齐→经典 ANOVA；正态+方差不齐→Welch ANOVA（组内零方差时不可估计并明确报告/回退）；非正态且每组 n≥30、max|偏度|≤1.5→Welch ANOVA；否则 Kruskal-Wallis。三法都给出；omnibus 显著（或 `--posthoc always`）时给事后比较：参数族用 pairwise Welch t + Holm（附 Hedges' g、均值差 CI），非参数族用 Dunn + Holm（附 pairwise Mann-Whitney、rank-biserial、HL 位移作为 secondary）。
- **配对**：差值 d=第二列−第一列（k>2 为各条件−参照）。d 正态（或 n≥30 且 |偏度|≤1.5）→配对 t；否则 Wilcoxon 符号秩；同时报告另一种与符号检验。效应量：Cohen's dz（解析 SE + bootstrap CI）或 matched-pairs rank-biserial（bootstrap CI）+ HL 位移。k≥3 → Friedman + Kendall's W（bootstrap CI）+ 事后 Wilcoxon/Holm。**未实现参数重复测量 ANOVA/球形性检验**，输出中明确写出。
- **列联**：2×2 且 n<40 或任一期望频数<5/存在<1 → Fisher 精确（双侧）为主；否则 Pearson χ² 为主（Yates 与 Fisher 作为 secondary）。r×c → Pearson χ² 为主；若期望频数不满足 Cochran 规则（<1 或 >20% 格子<5）→ `status=partial` 且明确限制（未实现 r×c 精确检验）。
- **比例**：单样本 → 精确二项检验 + Clopper-Pearson 精确 CI（Wilson 为 secondary）；两组 → 2×2 Fisher/χ² 自动规则，RD（Newcombe CI）、RR（Katz）、OR（Woolf，零格 Haldane-Anscombe 0.5 校正并标注）。
- **相关**：两变量均正态（或 n≥30 且 max|偏度|≤1.5）→Pearson 为主；否则 Spearman 为主；始终同时报告 Pearson/Spearman（n≤300 或显式 `--method kendall` 时含 Kendall τ-b）。p 用 t 近似（df=n−2）或 Kendall 正态近似；CI 用 Fisher z（对 Spearman 为近似并标注）。
- **回归**：OLS + 截距；数值预测变量原尺度，分类预测变量 k−1 哑变量（第一水平参照）；完整观测；自动给出系数 β/SE/t/p/CI、标准化 β、partial/semipartial R²、VIF、HC3 稳健 SE/p、Breusch-Pagan、残差 Shapiro/K²、Cook's D/杠杆/标准化残差、Durbin-Watson（仅作参考）、R²/adj R²/Cohen f²/bootstrap R² CI（n≤400）。秩亏/常量预测变量/df≤0 明确报错，不硬算。

### 5.2 区间与效应量口径（写入报告时必须说明）
- 均值/均值差：t 区间（Student 或 Welch–Satterthwaite）；配对差：配对 t 区间；不显著时 CI 仍要报告（说明可能的有意义范围）。
- Hedges' g = Cohen's d × 小样本校正 J（精确 Gamma 比）；CI 用 Hedges & Olkin 大样本 SE（正态近似），另附 percentile bootstrap CI（固定 seed）。Cohen's d 同法。方向：`A − B` 或 `后 − 前` 为正表示前者更大（`estimate.direction` 有明确文字）。
- 非参数：Cliff's delta / rank-biserial r ∈ [−1,1]，bootstrap CI；HL 位移及分布无关 CI（两独立组）或 Walsh 平均 bootstrap CI（配对）。
- 多组：η²、ω²（bootstrap CI）、Kruskal-Wallis 的 ε²/η²_H、Kendall's W（bootstrap CI）。
- 列联：Cramér's V（bootstrap CI）、偏倚校正 V、Cohen's w、φ（2×2），OR/RR/RD 含 CI。
- 相关：Pearson r/Spearman ρ/Kendall τ-b + Fisher z 近似 CI（ρ 的 CI 为近似，须说明）。
- 回归：R²（bootstrap CI，n≤400）、adj R²、Cohen f²；系数 t CI 与 HC3。
- 所有区间为频率学置信区间：**不是个体取值范围，也不是“参数落在区间内的概率”**；解释为“重复抽样下该估计的 95% 区间会覆盖真值”的近似。

### 5.3 关键输出字段（`analysis.json`）
- 顶层：`schema`、`tool`、`generated_at_utc`、`command`、`case`（含 `case_id`/`contract_requirements`）、`input`（`sha256`、`rows_raw`、`meta`）、`settings`、`cleaning`、`summary`（`status_counts`、`key_findings_zh`、`cleaned_rows`）、`analyses[]`、`warnings[]`、`limitations[]`、`reproduce`。
- `cleaning`：`rows_after_exact_dedup`、`rows_retained`、`duplicates`、`missing`、`outliers`、`columns[]`（类型/角色/单位/缺失）、`coercion_errors`、`units`、`cleaning_log`。
- 每个 `analyses[]`：`id`、`type`、`label`、`family`、`status`（`ok`/`partial`/`not_applicable`/`insufficient_data`/`error`）、`reason`、`n`、`descriptive`、`assumptions`、`method_decision`、`primary_test`、`estimate`、`secondary_estimates`、`effect_sizes`、`secondary_tests`、`posthoc`、`sensitivity`、`multiplicity`、`interpretation`（`summary_zh`、`caveats_zh`、`statistical_significance`、`practical_significance`）、`charts`、`warnings`。回归另有 `coefficients`、`model_fit`；相关另有 `outliers`；多组另有 `posthoc`；列联另有 `contingency_table`/`proportions`。

---

## 6. 异常处理与人工确认（必须写进结果）

| 情形 | 脚本行为 | 你必须在结果/解释中怎么做 |
|---|---|---|
| 缺失值 | 不插补；每分析按变量完整观测，`n` 报告排除数；高缺失（>阈值）警告 | 报告每列缺失数与比例、分析 n 与排除数；讨论完整案例分析在非 MCAR 下可能偏倚；不得把缺失当 0 |
| 完全重复行 | 默认 `drop`：保留首行，报告组数/行号/原始行数；`keep` 仍报告 | 报告原始与保留 n、去重规则；若重复是合法重复测量，用 `keep` 并说明理由 |
| 离群值 | 默认 `flag`：保留 + 组内/变量级 IQR 标记 + 自动敏感性（flag→剔除；exclude/winsorize→还原全数据） | 报告标记数、方向、行号、敏感性是否改变结论；离群≠错误值；`conclusion_changed=true` 必须同时呈现两种结果 |
| 零方差/常量列或组 | 描述给出；检验报 `not_applicable` 或回退；Welch ANOVA 不可估计时说明 | 报告“不可估计”及原因，不要编造 p；若所有值相同，说明无变异，不能做相关/回归/检验 |
| 混合类型/数值解析失败 | 自动推断为 `mixed`（不自动当数值，除非 `--numeric`）；强制数值时 `coercion_errors` 计入缺失并警告 | 先查数据字典；确认可转数值才 `--numeric`；报告无法解析的值与个数；不要静默当 0 或删行 |
| 单位不明 | 不猜；`unit_unspecified` 警告；按原始数值计算 | 从 task.md/数据字典确认并写 `--units`；未确认时在限制中写“单位未指定”；不混用不同单位 |
| 小样本 (n<5/10/20) | 警告；检验可能仍计算，CI 很宽；小样本非正态→非参数主检验 | 明确写样本量小、功效低、假设检验不可靠、外推有限；不把不显著当等效 |
| 期望频数不足 | 2×2 自动 Fisher；r×c 标 `partial` + 警告 | 报告最小期望/规则是否满足；r×c 稀疏时说明未实现精确检验并建议合并类别/人工确认 |
| 回归秩亏/常量预测/df≤0 | `status=error` 或 `insufficient_data`，消息定位；不硬算 | 移除冗余/常量预测变量或减少参数；报告未完成原因；不要用其他软件结果冒充本脚本结果 |
| SQLite 多表/无表/非只读/多语句/0 行 | 多表要求 `--table`/`--sql`；非 SELECT 或多语句拒绝；错误列出可用表/原因 | 用 `--list-tables` 后显式指定；记录表名、查询、声明类型与行数；查询失败不得编造数据 |
| 契约是自然语言/无法解析 | `--mode contract` 给出 `mode=text/unparsed`；`verify_contract` 返回 `unverified` | 按 `task.md` 逐项人工对齐字段；在证据中如实写 `unverified` 原因；不要声称 pass |
| `verify_contract` fail/unverified | 输出 `errors`/`warnings`；不改校验器 | 按 errors 增补/修正必填字段（非空、类型、case_id、引用文件存在）；unverified 按上一条处理；重跑并记录 |
| 任务要求未覆盖方法（Logistic/生存/混合模型/Tukey/图片等） | 脚本不支持（显式报错或仅给图表建议） | 明说未覆盖；给出可落地的替代分析（如二分类用 proportion/assoc；多组用 ANOVA/Welch/KW + Holm 事后）并写限制；不伪造 |
| `--strict` 退出 2 | 有 `partial`/`not_applicable`/`insufficient_data`/`error` 时 | 不要把 strict 失败当分析完成；修参数或明确报部分结果与原因 |

**需要人工确认的典型点**：单位/检测限、重复记录的业务含义、离群/极端值是否录入错误、缺失机制、分组/配对映射、多个终点中哪些是预先指定的主要终点、分类预测变量的参照水平与编码、因果解释边界。把这些写入 `manual_review`/`limitations`，不要自行替用户做无依据的决定。

---

## 7. 解释措辞模板（避免误报与过度声称）

- 显著（且通过族校正）：`在 α=0.05 双侧检验下，A 与 B 的 <outcome> 差异有统计学意义（<test>：统计量=…，df=…，p_Holm=…）。A−B 的估计为 …（95% CI [ …, … ]），效应量 …（CI …）。这表示样本中存在可检测的差异；是否具有实际意义需结合最小重要差异与领域判断。`
- 不显著：`未发现统计学显著差异（p=…）；不能据此认定无差异或等效：95% CI 为 [ …, … ]，仍包含 … 的可能值；样本量与区间宽度提示证据不足以支持“有效/无效”的强结论。`
- 假设偏离：`正态性检验 p=…（小样本功效低；不显著≠正态）；Welch/非参数结果见 secondary_tests。主检验按预设规则选择为 …，偏离假设的影响与敏感性见 …。`
- 非参数：`主检验为 Mann-Whitney U（双侧 p=…）；Cliff's delta=…（bootstrap 95% CI …），Hodges-Lehmann 位移=…（CI …）。参数 Hedges' g=… 仅作对照。`
- 多组：`omnibus <ANOVA/Welch/KW> p=…；事后比较采用 Holm 校正（p_holm=…）；未校正 p 仅作参考。`
- 配对：`配对差值（后−前）均值=…（CI …），Cohen's dz=…；Wilcoxon 符号检验 p=… 作为稳健对照；不显著不等于无变化。`
- 列联/比例：`关联/风险差异有统计学意义（…）；OR=…（CI …），RR=…，RD=…；绝对风险差与基线风险共同决定实际意义。关联≠因果。`
- 相关：`Pearson r=…（Fisher z 95% CI …，p=…；经 Holm 校正 p=…）；Spearman ρ=… 作为稳健对照；相关不等于因果，r≈0 不代表无关系（可能非线性），需看散点图。`
- 回归：`OLS：R²=…，adj R²=…，整体 F(…)=…，p=…；控制模型中其他变量后，<term> 的斜率为 …（95% CI …，p=…；HC3 稳健 p=…）。这是条件关联，不是因果；共线性/VIF=…、BP p=…、影响点 …。多系数未校正，探索性结果需校正。`
- 限制：`本结果基于完整案例分析（排除 n=… 行缺失）；若缺失非随机可能偏倚。离群值仅标记并保留，敏感性分析见 …。未覆盖 …（如适用）。`

**禁止措辞**：`证明/证实有效`、`导致`（观察性）、`无差异/等效`（p≥α）、`正态性成立`（p≥α 时改“未发现偏离正态的证据”）、`p=0.04 所以很重要`、`不显著所以没用`、`相关说明因果`、`趋势显著`（未做趋势检验）、`接近显著`（p 在 0.05–0.10 不是显著）、把 CI 说成“个体范围”、把 bootstrap/贝叶斯区间说成频率学 CI。

---

## 8. 自检、示例与文件说明

- `scripts/stat_analysis.py`：唯一领域脚本（本 Skill 的全部计算、审计、解释与证据输出）。`--help` 列出全部选项；`--self-test` 只用合成数据做 84 项内部检查（不写文件、不联网）；`--demo` 用内置确定性合成数据展示全部模式（**合成示例，非真实研究/非官方案例**）。
- `scripts/verify_contract.py`：组织方共享的结构校验器原样副本（`--case`、`--result`、`--json`、`--allow-unverified`、`--self-test`）。只做结构/身份/引用文件检查，不判断科学措辞。
- `README.md`：用途、依赖/版本、安装与调用、输入输出、方法/公式口径、异常处理、限制、维护与验证摘要。
- `examples/minimal_example.md`：**醒目标注的合成示例**（数据、命令、实际输出节选、映射到 result.json 的流程、契约终检）。
- `SUBMISSION.md`：好任务/好作品/好效果（只写实际做过的验证与诚实限制）。
- `GITHUB_URL.txt`：两行，第一行作品目录链接，第二行 `SKILL.md`。
- 依赖：Python ≥ 3.8（标准库：`csv/json/sqlite3/math/statistics/random/pathlib/argparse` 等），无第三方包、无网络、无外部统计软件。已在 Windows 11 + Python 3.13.5 验证；Linux/macOS 标准库行为一致。若运行时环境只有 `python` 而无 `python3`，把命令中的 `python3` 换成 `python`。

**边界提醒**：本 Skill 是统计流程与证据工具，不是“自动写论文”或“自动给因果结论”的工具；对未覆盖方法与不可估计结果要明确说“不适用/需人工确认”，这比给出貌似完整的数字更符合科研规范。**最终交付前务必完成 Step 6 的 `verify_contract` 终检，并在 `result.json` 中保留 `case_id`、实际数字、证据定位、限制与人工确认项。**

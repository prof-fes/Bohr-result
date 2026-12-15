# research-stat-audit

**零依赖、可复核的科研统计分析与结果解读 Skill**（BUCT P2 题 02：统计分析与结果解读）。

它解决的不是“算一串数字”，而是：把带缺失、重复、离群值、混合类型、单位不明的表格数据，处理成**可以统计、可以复算、可以读懂**的结果——保留原始/清洗后 n、每条清洗规则、假设检查、方法选择理由、效应量、置信区间、多重校正、敏感性分析、异常说明与复现代码/环境记录；最后把实际计算结果映射进题目要求的 `output_contract`，用共享校验器 `verify_contract.py` 终检。

- **零强依赖**：纯 Python 标准库（`csv/json/sqlite3/math/statistics/random/pathlib/argparse`），不需要 numpy/scipy/pandas/R，不联网、不调用外部统计软件。
- **不硬编码**：不包含任何 UCI 数据、官方隐藏案例数值、预制答案或白板结论；所有数字都从当前输入实时计算。随包只有合成示例与合成自测。
- **可复核**：每次输出包含输入 SHA-256、实际 argv、seed、bootstrap 次数、Python 版本、清洗日志、逐分析证据与限制。
- **诚实**：不显著不写“等效”，显著不写“证明有效”，观察性数据不写因果；不可估计/未覆盖/需人工确认的地方明确标注。

---

## 1. 文件清单

| 文件 | 作用 |
|---|---|
| `SKILL.md` | 运行时操作协议（Agent 加载后按此执行）：路径/预算/工作流/spec 写法/映射指南/异常处理/措辞与契约终检 |
| `scripts/stat_analysis.py` | 唯一领域脚本：加载、清洗审计、假设检查、检验选择、效应量+CI、敏感性、解释、证据 JSON、`--self-test`、`--demo`、`--help` |
| `scripts/verify_contract.py` | 组织方共享结构校验器**原样副本**（sha256 与 `shared/verify_contract.py` 一致）；只检查必填字段/类型/`case_id`/引用文件，不判断科学措辞 |
| `README.md` | 本文件：用途、依赖、接口、方法口径、输出、限制、维护与验证摘要 |
| `examples/minimal_example.md` | **合成示例**（醒目标注）：数据、命令、真实输出节选、`result.json` 映射与 `verify_contract` 路径 |
| `SUBMISSION.md` | 提交说明：好任务 / 好作品 / 好效果（只写实际验证与诚实限制） |
| `GITHUB_URL.txt` | 两行：作品目录 URL 与 `SKILL.md` |

共 7 个 UTF-8 文本文件（`.md/.py/.txt`），无二进制、无缓存、无符号链接、无凭据。

---

## 2. 运行环境与安装

- **Python ≥ 3.8**（标准库；已在 Windows 11 + Python 3.13.5 验证）。无第三方包；不联网。
- 安装：把整个目录放到 `/skills/weekly-skill/`（只需可读；建议用 `python3 -B` 防写 `__pycache__`）。若运行时只有 `python`，替换命令中的 `python3`。
- 快速自检（不写文件、不读真实数据）：
  ```bash
  python3 -B /skills/weekly-skill/scripts/stat_analysis.py --self-test
  # 期望: stat_analysis.py self-test: PASS (84 checks; synthetic data only; no files written)
  ```
- 合成演示（内置确定性数据，**非真实研究/非官方案例**）：
  ```bash
  python3 -B /skills/weekly-skill/scripts/stat_analysis.py --demo --out /tmp/demo_analysis.json
  ```
- 开发机（Windows）可用 `py -B scripts/stat_analysis.py ...`；在提交目录下运行 `py -B scripts/stat_analysis.py --help` 可看全部参数（本 README 的命令示例不参与 `validate_all.py` 的 SKILL 命令扫描）。

---

## 3. 输入与接口

### 3.1 支持的数据输入
- **CSV/TSV/TXT**：自动嗅探 `, ; tab |` 分隔符；编码尝试 `utf-8-sig → utf-8 → gb18030 → latin-1`；空行跳过、短行补缺失、长行截断并报告；空/重复表头自动改名并报告。`--delimiter`/`--encoding` 可覆盖。
- **JSON**：记录数组（list of dict）、`{columns:[...], data:[[...]]}`、`{data/rows/records/...:[...]}`、等长列字典；`--json-path` 指定嵌套位置（如 `payload.rows`）。
- **SQLite**：只读 URI（`mode=ro`）+ `PRAGMA query_only=ON`；`--table <表>` 或 `--sql "<单条 SELECT/WITH>"`；多表且未指定 → rc=2 并列出表；非 SELECT 或多语句拒绝；`--list-tables` 列出表/列/声明类型/行数；结果记录表名、SQL、声明类型（`input.meta.declared_types`），并分别推断统计类型（如 TEXT 里存数字→可解析为数值，同时保留声明类型）。
- **不直接支持**：Excel/Parquet/PDF 表格抽取。若输入是这些格式，先用环境可用工具转成 CSV/TSV/JSON（并保留来源/转换记录）；不要假装读取了未读取的文件。

### 3.2 模式（`--mode`）
| 模式 | 用途 |
|---|---|
| `auto` | 探索性批量筛查：描述 + 每个候选分组列下各数值结局（二分类结局自动改用 proportion/assoc）+ 数值相关矩阵 + 二分类单样本比例。**探索用，不代替按题面写的 `spec`**；同族检验自动 Holm/BH。 |
| `profile` | 只做加载/清洗审计与数据画像（写 `cleaning`、`warnings`、`case.contract_requirements`），不跑检验。 |
| `describe` | 描述统计：连续变量（n/缺失/均值/SD/SE/中位数/Q1/Q3/IQR/极值/偏度/峰度/均值 t CI/10% 截尾均值/离群值）；分类变量频数/百分比/众数。 |
| `compare` | 独立组比较：2 组（Student/Welch/Mann-Whitney 三法+效应量/CI/敏感性）或 k≥3（ANOVA/Welch ANOVA/Kruskal-Wallis + 事后比较）。 |
| `paired` | 配对/重复测量：宽表（`--paired before,after[,followup]`）或长表（`--subject id --group condition --value score`）；2 条件配对 t/Wilcoxon/符号检验；k≥3 Friedman+Kendall's W+事后 Wilcoxon/Holm。 |
| `assoc` | 列联表：r×c Pearson χ²；2×2 Fisher 精确、Yates、Pearson、Cramér's V（+偏倚校正）、φ、OR/RR/RD（事件列=列第一水平，可用 `event` 指定）。 |
| `proportion` | 单样本比例：精确二项检验 + Clopper-Pearson/Wilson CI；两组比例：风险差（Newcombe）、RR（Katz）、OR（Woolf）、Fisher/χ²。 |
| `correlate` | 成对/矩阵相关：Pearson、Spearman（+ Kendall τ-b）；Fisher z CI；p 值与 t 近似；自动选择 + 稳健对照；族内校正；离群值敏感性。 |
| `regress` | OLS 线性回归（含分类预测变量哑变量编码）：系数/SE/t/p/CI、标准化 β、partial/semipartial R²、VIF、HC3 稳健 SE/p、Breusch-Pagan、残差正态性、Cook's D/杠杆/标准化残差、Durbin-Watson、R²/adj R²/Cohen f²/bootstrap R² CI、离群值敏感性。 |
| `spec` | 按 JSON 计划批量执行多个分析；单个条目失败不拖垮其他条目（`status=error` + `error.code/message`）；`--strict` 时任一非 `ok` 退出 2。 |
| `contract` | 读取 `--case` 并把 `output_contract` 解析为 `required_paths`/`mode`（`jsonschema`/`jsonschema-wrapper`/`names`/`field-map`/`text`/`unparsed`）打印出来，便于写 `result.json` 前确认结构与必填字段。 |

### 3.3 常用选项（完整见 `--help`；全部顶层选项）
- 数据/列：`--input`、`--format`、`--delimiter`、`--encoding`、`--json-path`、`--table`、`--sql`、`--list-tables`、`--columns`、`--group`、`--value`、`--groups`、`--paired`、`--subject`、`--row`、`--col`、`--success`、`--null-p`、`--y`、`--x`。
- 方法/统计：`--method`、`--alternative`、`--alpha`、`--ci`、`--seed`、`--bootstrap`、`--posthoc`、`--multiplicity`（holm/bh/none，族内主校正默认 holm）。
- 清洗/数据质量：`--duplicates {drop,flag,keep}`、`--dedup-key`、`--missing {available,listwise}`、`--missing-tokens`、`--outliers {flag,exclude,winsorize}`、`--sensitivity {auto,on,off}`、`--max-levels`、`--max-missing`、`--units`、`--numeric`、`--categorical`、`--id-cols`、`--ignore`。
- 计划/契约/输出：`--spec`、`--case`、`--out`、`--print {summary,json,none}`、`--strict`、`--demo`、`--self-test`、`--version`、`--help`。

### 3.4 退出码
- `0`：分析完成（逐条看 `analyses[].status`；`partial`/`not_applicable`/`insufficient_data` 也可能 rc=0）。
- `2`：用法/输入/规格错误；单个直接模式分析为 `error`；或 `--strict` 下存在非 `ok` 分析（若指定 `--out`，输出文件仍会写出，便于检查）。
- `1`：未预期内部错误（会打印 traceback；QA 测试中未出现）。

---

## 4. 清洗与审计口径（全部显式、可复算）

| 步骤 | 默认 | 说明 |
|---|---|---|
| 缺失标记 | 空串、`NA/N/A/n.a./NaN/null/None/missing/nil/?` 等（整格匹配、不区分大小写） | `--missing-tokens` 追加（如 `unknown,缺失,无`）；**不把 `0`、`-`、`None of the above` 当缺失**；`0` 永远是数值 0。 |
| 类型推断 | 非缺失值中 ≥98% 可解析为有限数值 → 数值；日期 → date；其余 → categorical；50%–98% 可解析 → `mixed`（不自动当数值，除非 `--numeric`） | 解析器不接受单位后缀、百分号、全角数字；千分位 `1,234` 可解析；`inf/nan` 视为缺失并报告。强制数值时无法解析的值计入 `coercion_errors` 并作为缺失排除（不填 0）。 |
| 标识列 | 名称匹配 `id/index/rowid/uuid/sample_id/subject_id/...` 或 `Unnamed: 0` → `identifier`（不参与 auto 数值分析）；`--id-cols` 可追加 | 原始列名 `id` 但实际是数值变量时，可显式指定 `--value id` 或 `--numeric` 强制。 |
| 单位 | 表头括号（`biomarker (mg/L)`）或 `--units "列=单位;..."`；否则标记 unspecified 并警告 | 不从数值大小猜单位、不自动换算；统计量按原始数值口径。 |
| 完全重复行 | `--duplicates drop`：保留每组首次出现，报告组数/组内行号/多余行数；`flag`：报告但保留；`keep`：保留且仍报告 | 原始行数 vs 去重后行数 vs 最终纳入行数都写入 `cleaning`；行号是输入数据行（1-based，不含表头）。 |
| 键重复 | `--dedup-key col1,col2`；仅在 `drop` 模式下删后续重复；缺失键不参与去重 | 报告键重复组与行号（`duplicates.key_duplicates`）。 |
| 缺失值处理 | 不插补；每个分析使用该分析变量上的完整观测（相关矩阵默认 pairwise complete；`--missing listwise` 时用全列完整行）；`n` 记录排除行数 | 高缺失（默认 >20%/列，`--max-missing`）警告；完整案例分析在非 MCAR 下可能偏倚，必须写限制。 |
| 离群值 | `flag`（默认）：保留全部 + Tukey 1.5×IQR 标记（组内/变量级），同时报告 MAD 修正 z（MAD>0，|0.6745(x−median)/MAD|>3.5）；`exclude`/`winsorize` 修改主分析数据，但自动做“还原全数据”的敏感性 | 离群≠错误；`sensitivity.conclusion_changed` 必须报告；小样本（n<4）不做 IQR 标记。 |
| 无效/空输入 | 空文件、仅表头、无法解码、JSON 结构不符、SQLite 失败等 → rc=2 + 可操作错误 | 不生成“假分析”。 |

**`cleaning` 字段**：`raw_rows`、`rows_after_exact_dedup`、`rows_after_key_dedup`、`rows_retained`、`rows_removed`、`duplicates`、`missing`（`per_column`、`rows_with_any_missing`、`patterns_top`、`missing_tokens_applied`）、`outliers`（`by_column`、`rows_flagged_any_iqr`、`policy`、`method`）、`columns[]`（类型/角色/单位/缺失/唯一值/极值/二分提示/分组候选）、`coercion_errors`、`units`、`cleaning_log`（中文步骤日志）。

---

## 5. 统计方法与公式口径

### 5.1 分布与检验（纯标准库实现）
- 正态：Shapiro-Wilk（Royston 1995 AS R94 近似；n=3 用精确零分布；3≤n≤5000）；D'Agostino-Pearson K²（n≥20；n>5000 时作为主检验）；两者都报告（可用时）。
- 方差齐性：Brown-Forsythe Levene（中位数中心，主）与经典 Levene（均值中心）；2 组与多组均可用；组内离散为 0 时报告不可估计。
- t 检验：Student（合并方差）、Welch–Satterthwaite；配对 t（差值）；t 分布 CDF/分位由正则化不完全 Beta 函数 + 二分法求得。
- 非参数：Mann-Whitney U（无并列且 n1,n2≤20 用精确 DP；否则正态近似 + 连续性 + 并列校正）；Wilcoxon 符号秩（无并列且非零 n≤22 用精确子集和 DP；否则正态近似 + 连续性 + 并列校正）；符号检验精确二项；Kruskal-Wallis（并列校正）；Friedman（区组秩 + 并列校正）；Dunn 事后。
- 方差分析：经典 one-way ANOVA；Welch ANOVA（权重 w_j=n_j/s_j²，Welch–Satterthwaite df2）；效应量 η²、ω²、Kruskal ε²/η²_H、Kendall's W。
- 列联/比例：Pearson χ²、Yates（2×2）、Fisher 精确（2×2，固定边际超几何双侧和）；Clopper-Pearson（Beta 分位）、Wilson score、Newcombe 风险差、Katz RR、Woolf OR（零格 Haldane-Anscombe 0.5 并标注）。
- 相关：Pearson r（t 检验 df=n−2，Fisher z CI）；Spearman ρ（平均秩 + Pearson，t 近似，Fisher z 近似 CI）；Kendall τ-b（一致/不一致对 + 并列校正正态近似，bootstrap CI）。
- 回归：Householder QR 分解 OLS（比正规方程稳定）；(X'X)⁻¹=R⁻¹R⁻ᵀ；经典 SE 与 HC3 稳健协方差；VIF（辅助回归）；Breusch-Pagan LM=n·R²_aux；Cook's D、杠杆、标准化残差；残差 Shapiro；Durbin-Watson；bootstrap R² CI（n≤400）。
- 多重比较：Holm（FWER，主）、Benjamini-Hochberg（FDR，参考）；族由 `family` 定义（auto 自动；spec 可显式写，未写则每个条目自成族；多列 `correlate` 未写 family 时同族；事后比较在分析内部独立校正）。`p_value` 保留未校正值，`p_value_holm`/`p_value_bh`/`significant_holm` 见 `primary_test` 与 `multiplicity`；解释默认按 Holm（族大小>1 时）。

### 5.2 效应量与区间
- 两独立组：Hedges' g（=Cohen's d×精确 J 校正；Hedges & Olkin 大样本 SE CI + percentile bootstrap CI）、Cohen's d（同法 CI）、Cliff's delta/rank-biserial（bootstrap CI）、Hodges-Lehmann 位移（分布无关 CI）；按主检验选择 primary 效应量（参数→g；MWU→Cliff's delta + HL）。
- 配对：Cohen's dz（SE≈sqrt(1/n+dz²/(2n)) CI + bootstrap CI）、Cohen's d_av（bootstrap CI）、matched-pairs rank-biserial（bootstrap CI）、HL 位移（Walsh 平均中位数 + bootstrap CI）、符号检验。
- 多组：η²（bootstrap CI）、ω²（bootstrap CI）、ε²/η²_H（KW）、Kendall's W（bootstrap CI）；事后每对：Welch t + Holm + 均值差 CI + Hedges' g（解析 CI）。
- 列联/比例：Cramér's V（bootstrap CI）、偏倚校正 V、Cohen's w、φ；OR/RR/RD 及 CI；比例 CP/Wilson CI。
- 相关：r/ρ/τ-b + CI；回归：R²（bootstrap CI，n≤400；否则说明跳过）、adj R²、Cohen f²、系数 t CI、HC3。
- **区间解释**：频率学置信区间描述估计的精度（重复抽样覆盖），不是个体取值范围、不是“参数落入区间的概率”。不显著时仍报告 CI；不要用“区间包含 0”推出等效。

### 5.3 自动决策与覆盖
- 决策规则完整写在 `method_decision.rule` 与 `rationale`；`--method` 覆盖时 `selected_by="override"`，若偏离假设会警告并在 `secondary_tests` 保留其他方法。
- 覆盖值：`compare` 两组 `student|welch|mannwhitney`；多组 `anova|welch_anova|kruskal`；`paired` `paired_t|wilcoxon|friedman`（k>2 只允许 friedman）；`correlate` `pearson|spearman|kendall`；`assoc`/`proportion` `chi2|fisher`（fisher 仅 2×2）；`regress` 仅 `ols`（其他 logistic 等明确报错）。
- 参数重复测量 ANOVA/球形性、Tukey HSD/Games-Howell、r×c 精确检验、Logistic/生存/混合模型等未实现——遇到时明确说明并给替代/限制，不伪装结果。

### 5.4 随机性与确定性
- bootstrap 默认 1000 次；RNG 由 `random.Random(f"{seed}:{analysis_id}:{purpose}")` 派生，**与运行顺序无关**；相同输入+参数+seed 结果一致（JSON 中浮点保留约 12 位有效数字）。
- 无随机性的检验结果完全确定；`--bootstrap 0` 可关闭 bootstrap（部分 CI 会显示 bootstrap unavailable，但解析 CI 仍在）。
- 运行时间：常规 100–2000 行数据 < 2 秒；`--demo` < 1 秒；`auto` 在 13 数值列×3 组、1000 次 bootstrap 下约数秒；`--self-test` < 0.5 秒。大样本（n>5000）自动跳过 Shapiro 改用 K²；n>300 默认跳过 Kendall τ-b（O(n²) 纯 Python，可显式 `--method kendall` 请求）；回归 bootstrap R² CI 在 n>400 时跳过并说明。

---

## 6. 输出：`analysis.json` 结构

```
{
  "schema": "scientific-stat-analysis/1.0",
  "tool": {name, version, python, platform, dependencies, external_statistics_software_used:false, ...},
  "generated_at_utc": "...",
  "command": {argv, mode, cwd},
  "case": {case_id, title, contract_present, output_contract, contract_requirements:{mode, required_paths, notes}} | null,
  "input": {path, format, rows_raw, columns_raw, sha256, bytes, meta},
  "settings": {alpha, ci, seed, bootstrap, missing, duplicates, dedup_key, outliers, sensitivity, multiplicity, ...},
  "cleaning": {raw_rows, rows_retained, duplicates, missing, outliers, columns, coercion_errors, units, cleaning_log, ...},
  "summary": {n_analyses, status_counts, cleaned_rows, raw_rows, key_findings_zh, warnings_total},
  "analyses": [ {id, type, label, family, status, reason, variables, n, descriptive,
                 assumptions, method_decision, primary_test, estimate, secondary_estimates,
                 effect_sizes, secondary_tests, posthoc, sensitivity, assumptions_met,
                 multiplicity, interpretation:{summary_zh, caveats_zh, statistical_significance,
                 practical_significance}, charts, warnings,
                 // regress: coefficients, model_fit
                 // assoc: contingency_table, proportions
                 // paired k>=3 / compare k>=3: posthoc
                 // correlate: outliers
                } ],
  "warnings": [{code, severity, message}],
  "limitations": [...],
  "reproduce": {argv, command, python_version, platform, tool_version, seed, bootstrap_reps,
                input_sha256, determinism, dependencies, notes}
}
```
每个 `analyses[]` 的 `status`：
- `ok`：主分析完成；`
- `partial`：已计算但存在限制（如 r×c 稀疏表期望频数不足、回归完美拟合/残差自由度<3）；
- `not_applicable`：设计/数据不支持该检验（如仅 1 组、零方差、常量结局、全并列）；
- `insufficient_data`：样本量不足（如配对<2、相关 n<3、回归 n≤p、无完整观测）；
- `error`：参数/数据问题导致未完成（含 `error.code`、`error.message`；`--strict` 下返回 rc=2）。

`--case` 只读取并嵌入契约信息、**不会自动写 `result.json`**；`result.json` 由 Agent 按实际 `output_contract` 从 `analysis.json` 映射（见 `SKILL.md` Step 5 与示例），再用 `verify_contract.py` 终检。

---

## 7. 复现与验证（本版本实际做过的）

> 正式隐藏案例未暴露；以下均为合成数据/公开参考值上的内部验证与 QA，不代表官方评分或白板对比结果。

1. **脚本自检**：`py -B scripts/stat_analysis.py --self-test` → `PASS (84 checks; synthetic data only; no files written)`（分布函数、Shapiro/D'Agostino 校准、t/Welch/配对/MWU/Wilcoxon/符号检验、ANOVA/KW/Levene、Fisher/χ²/比例 CI、相关、OLS 与 HC3、Holm/BH、清洗/重复/缺失/离群/零方差/混合、端到端 8 类分析、确定性、错误隔离、auto 批量）。记录：`work/task-02/logs/`（QA 工作区，不随提交）。
2. **外部已知值交叉核对**（QA 脚本 `work/task-02/tests/external_known_values.py`，47/47 通过）：
   - R `sleep` 数据：配对 t（t=4.0621, df=9, p=0.002833）、Welch t（−1.8608, df=17.776, p=0.07939）、Student t（−1.8608, df=18, p=0.07919）、Wilcoxon（V=45, p=0.00909，并列→正态近似；精确无并列 p=0.003906）、符号检验（p=0.003906）与 R 输出一致；
   - R `mtcars`：`lm(mpg ~ wt)` 截距 37.2851、斜率 −5.3445、SE 1.8776/0.5591、残差 SE 3.046、R² 0.7528、adj R² 0.7446、F 91.38（1,30）、p 1.294e-10，`cor(mpg,wt)`=−0.8676594 与 R 一致（wt 数据已对照 Rdatasets CSV 核对）；
   - Fisher 茶味试验 p=0.485714；2×2 χ²=4.0/Yates=3.24 及其 p；
   - Monte-Carlo 校准（合成正态）：Shapiro n=10/20/50 的 α=0.05 拒绝率 0.048/0.050/0.048，W 5% 分位 0.8487/0.9045/0.9545（对照表 0.842/0.905/0.947）；D'Agostino n=50 拒绝率 0.049；Brown-Forsythe Levene 等方差拒绝率 0.043；Student/Welch/配对 t 的 95% CI 覆盖率 0.948/0.948/0.948；t 检验 p<0.05 与 95% CI 是否排除 0 在 40 组合成样本上完全一致。
3. **端到端变体测试**（`work/task-02/tests/e2e_variants.py`，85/85 检查、59 条 CLI 命令通过）：CSV/TSV/JSON（记录/列字典/嵌套 pointer）/SQLite（表、SQL、声明类型、TEXT 数值、多表、非 SELECT、多语句、未知表）；`--duplicates keep`、`--dedup-key`、`--outliers exclude|winsorize`、`--missing-tokens`、`--numeric` 强转（coercion 显式缺失、不填 0）；3 组 ANOVA/Welch/KW 覆盖与事后比较、`--posthoc always`、单侧 `--alternative`；配对宽表/长表/k=3 Friedman；列联/比例错误路径；回归分类哑变量、常数/共线预测变量报错、不支持方法报错；spec 坏条目隔离与 `--strict`；契约四种形态（JSON Schema/names/field-map/prose）+ `verify_contract` 通过/失败/unverified；缺失输入/未知列/空文件退出码；确定性；提交目录无缓存/隐藏文件。
4. **校验器**：`py -B buct-p2-run/scripts/validate_all.py --only 02` → PASS（见 `qa/02.md` 摘要）。

**未做过的验证**：未运行任何官方隐藏案例；未与基础 Agent/白板做正式对照（本包只提交 Skill，不提交对照结果）；未在 Linux/macOS 实机运行（仅标准库与平台无关逻辑，Windows 已实测）；未用 SciPy/R 直接交叉验证（本机无 R/SciPy；外部参考值取自 R 文档/公开数据集输出并硬编码在 QA 脚本中，**不在 Skill 内**）。这些均如实写入 `SUBMISSION.md` 与 `qa/02.md`。

---

## 8. 适用边界与限制（摘要，完整列表见 `analysis.json.limitations` 与 `SKILL.md`）

- 不替代研究设计、样本量估算、随机化/因果识别、论文写作；不输出官方评分/白板结论。
- 默认完整案例分析，不做多重插补/加权；非 MCAR 缺失可能偏倚。
- 离群值仅按 Tukey IQR（+MAD 报告）标记；是否剔除须结合原始记录；默认保留 + 敏感性。
- 假设检验有自身局限（小样本功效低、大样本对微小偏离敏感）；“不显著≠假设成立”。
- 未覆盖：Logistic/泊松/生存/混合模型/加权回归/非线性/交互项自动搜索/因果识别/复杂抽样/多重插补/参数重复测量 ANOVA/球形性/Tukey HSD/Games-Howell/r×c 精确检验/图形渲染/时间序列。遇到应说明并给替代/人工确认。
- 事后比较：参数族用 Welch+Holm（未实现 studentized range）；非参数族 Dunn+Holm（附 pairwise MWU）。
- bootstrap 为 percentile，固定 seed；区间有 Monte Carlo 误差；`n>400` 回归 R² CI 与 `n>150` Kendall bootstrap 默认跳过（明确标注）。
- 单位未给出时不换算；不猜测字段语义；SQLite 只读单条查询。
- 仅支持 Python ≥ 3.8；不依赖任何第三方包；所有数值实时计算，无硬编码。

---

## 9. 维护与版本

- 版本：`stat_analysis.py 1.0.0`；输出 schema `scientific-stat-analysis/1.0`；`TOOL_VERSION`/`SCHEMA_VERSION` 在脚本顶部；`--version` 可查。
- 修改流程：改脚本 → 更新 `--self-test` 与外部 QA 脚本 → 重跑 `--self-test`、`--help`、`--demo`、`e2e_variants.py`、`validate_all.py --only 02` → 同步 `SKILL.md`/`README.md`（所有文档命令的 flag 必须与 `--help` 一致）→ 更新 `qa/02.md`。
- 维护原则：**宁可明确报告“不可估计/未覆盖/需人工确认”，也不静默清洗、换方法凑显著或编造数字**。新增数据格式/检验时必须同时增加失败路径、合成自测与文档口径。
- 反馈/问题定位：先运行 `--mode profile` 看 `cleaning.columns/warnings`；再检查 `analyses[].status/reason/error`；契约问题运行 `--mode contract` 与 `verify_contract.py --json`。

---

## 10. 与题面七类情形的对应

| 题面情形 | 本 Skill 的落地 |
|---|---|
| 缺失值 | 缺失标记表、逐列/逐分析 n、不插补不填 0、高缺失警告、完整案例偏倚说明（`cleaning.missing`、`n`、`limitations`） |
| 异常值 | Tukey IQR + MAD 标记、组内/变量级、默认保留、`exclude/winsorize` 显式覆盖、自动敏感性（`outliers`、`sensitivity`） |
| 重复记录 | 完全重复组/行号、默认 drop + 报告、`keep` 适用于合法重复、键去重（`duplicates`） |
| 统计假设 | 正态（Shapiro+DP）、方差齐（Brown-Forsythe/Levene）、残差正态/BP/VIF/影响点/线性说明；自动选择+备选对照（`assumptions`、`method_decision`、`secondary_tests`） |
| 图表选择 | 每个分析给 `charts.recommended/avoid/note`（如箱线+抖动+均值 CI、配对斜率图、列联堆叠条/马赛克、散点+拟合/残差诊断；避免 3D/饼图/仅均值柱）；不渲染图片，须由环境工具或人工出图 |
| 代码运行 | 单文件、零强依赖、`--self-test`、`--demo`、确定性种子、`reproduce`（argv/版本/sha256/seed）、退出码与错误消息 |
| 数据库字段 | SQLite 只读、`--list-tables`、`--table`/`--sql`、声明类型 vs 推断类型、单位/列名、查询失败/多表/非只读拒绝、结果行数上限（`input.meta`、`cleaning.columns`） |
| 结果解释 | `interpretation.summary_zh/caveats_zh`、效应量+CI+方向、显著/实际意义区分、多重校正、因果与泛化限制、人工确认项（`SKILL.md` §7 措辞模板） |

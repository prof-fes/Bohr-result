# SUBMISSION｜research-stat-audit（BUCT P2 题 02：统计分析与结果解读）

> 作品目录：`BUCT-P2/02-statistical-analysis`（GitHub：<https://github.com/prof-fes/Bohr-result/tree/main/BUCT-P2/02-statistical-analysis>；本包入口 `SKILL.md`）。
> 本包为 Skill 作品：**不包含预制答案、官方隐藏案例数值或白板结论**；所有正式结果由评测时加载本 Skill 的 Agent 读取 `/input/case.json`、`task.md` 与实际材料后实时计算。

---

## 好任务：这道题解决什么真实问题，为什么值得做

科研人员拿到的往往不是干净的表，而是一份带缺失、重复记录、离群值、混合类型、单位不明的实验/临床/问卷/数据库导出表。现有统计工具能在几秒内给出 p 值，但**真正让数字进入科研流程的，是数字之外的证据链**：缺失有没有被当成 0、重复记录有没有虚增 n、离群值有没有被静默删掉、三组数据有没有被塞进两样本 t、正态性/方差齐性有没有检查、p=0.04 有没有被写成“证明有效”、效应量与置信区间在不在、多重比较有没有校正、单位与字段口径有没有交代、换一台机器能否复算、异常有没有被掩盖。

本题要求围绕“统计分析与结果解读”做一个可被 Agent 调用、可复核的 Skill，覆盖描述统计、推断统计、效应量、置信区间、结果解释，以及缺失值、异常值、重复记录、统计假设、图表选择、代码运行、数据库字段等情形。它值得做，因为：

- 这是高频、可检查、能直接减少返工的任务：一次把清洗规则、假设检查、方法选择、效应量/CI、敏感性、解释与限制都留在结构化证据里，人和 Agent 都能逐项复核；
- 它训练的不是“多算几个检验”，而是**在数据不支持某个方法或解释时如实说明限制**的科研规范；
- 正式评测用固定 3 个案例并在相同条件下比较加载/不加载 Skill 的实际结果；一个零依赖、可复现、契约自检的 Skill 能把“统计正确性 + 假设规范 + 解释质量 + 异常处理”稳定下来，而不是靠临场手算。

## 好作品：方案或 Skill 怎么用，关键流程、输入输出和适用条件

**是什么**：`research-stat-audit` —— 一个纯 Python 标准库、零强依赖、可审计的科研统计分析与证据生成 Skill。核心是单文件 `scripts/stat_analysis.py`（约 445 KB），配套 `scripts/verify_contract.py`（共享结构校验器原样副本）、`SKILL.md`（运行时协议）、`README.md`（方法与口径）、`examples/minimal_example.md`（合成示例）、`GITHUB_URL.txt`。

**怎么用（Agent 运行时，详见 `SKILL.md`）**：
1. 读 `/input/task.md`、`/input/case.json`（`case_id`、`output_contract`、数据字典与约束），用 `--mode contract` 打印契约必填字段/类型。
2. 读实际数据：CSV/TSV/JSON/SQLite（只读；SQLite 先 `--list-tables`，多表用 `--table` 或单条只读 `--sql`）。
3. `--mode profile` 审计：列类型/角色/单位、缺失、完全重复与键重复、Tukey IQR 离群值、混合类型、coercion 错误、高缺失/小样本等警告。
4. 按题面写 `/app/work/spec.json`（`describe`/`compare`/`paired`/`assoc`/`proportion`/`correlate`/`regress`；`family` 定义多重比较族），用 `--mode spec --case /input/case.json --out /app/work/analysis.json` 一次运行；或单问法直接用对应 `--mode`。`--mode auto` 只作探索性摸底。
5. 脚本按固定规则自动检查假设、选择并运行主检验，同时保留其它方法作为敏感性/稳健性对照；输出效应量、置信区间、方向、多重校正（Holm 主 / BH 参考）、事后比较、离群值敏感性、解释与限制。
6. 把 `/app/work/analysis.json` 复制到 `/app/output/`，按**实际** `output_contract` 把必填字段映射为 `/app/output/result.json`（`case_id` 必须一致；数字只取自本次分析；证据/限制/人工确认项齐全）。
7. 用 `verify_contract.py --case /input/case.json --result /app/output/result.json --json` 终检；`fail` 按 errors 修，`unverified`（自然语言契约）按 `task.md` 人工对齐并如实记录，不伪造 pass。最后如实报告状态（`ok`/`partial`/`not_applicable`/`insufficient_data`/`error`）与限制。

**关键流程/口径**：
- 清洗：缺失标记表、`0` 不误当缺失、不插补不填 0；完全重复默认去重并报告（`--duplicates keep` 适用于合法重复测量；`--dedup-key` 键去重）；离群值默认仅标记并保留 + 自动敏感性（`--outliers exclude|winsorize` 才改主分析且仍回报全数据敏感性）；混合类型不自动当数值（`--numeric` 显式强转并记录 coercion 为缺失）。
- 推断：两独立组三法齐报（Student/Welch/Mann-Whitney；按正态性+Levene+样本量/偏度自动选主）；多组 ANOVA/Welch ANOVA/Kruskal-Wallis + Holm 事后（Welch 或 Dunn+MWU）；配对 t/Wilcoxon/符号检验 + dz/rank-biserial/HL 位移，k≥3 Friedman+Kendall's W；列联 Pearson χ²/Yates/Fisher + Cramér's V/φ/OR/RR/RD；比例精确二项/Clopper-Pearson/Wilson + 两组 RD/RR/OR；相关 Pearson/Spearman/Kendall + Fisher z CI；OLS + HC3/VIF/BP/残差/影响点/R²/f²。
- 解释：显著≠实际重要、不显著≠等效、相关≠因果、观察性≠因果、CI 不是个体范围；假设不满足只写“未发现偏离正态的证据”；敏感性改变结论必须并列报告；未覆盖方法（Logistic/生存/混合模型/Tukey/r×c 精确/参数重复测量 ANOVA/绘图等）明确说明并给替代/人工确认，不伪造。
- 输入/输出：见 `README.md` §3/§6；`analysis.json` 含 `case`（契约解析）、`input`（sha256/表/SQL/声明类型）、`cleaning`、`analyses[]`（`assumptions`/`method_decision`/`primary_test`/`effect_sizes`/`estimate`/`posthoc`/`sensitivity`/`multiplicity`/`interpretation`/`charts`/`warnings`）、`limitations`、`reproduce`。

**适用条件**：表格型科研数据（连续/分类/日期/ID；CSV/TSV/JSON/SQLite），Python ≥3.8、无需网络与第三方包。**不适用**：实验设计/样本量估算/论文写作、因果识别、生存/Logistic/混合模型/复杂抽样、Tukey HSD/Games-Howell、r×c 稀疏表精确检验、参数重复测量 ANOVA/球形性、多重插补、图形渲染（只给图表选择建议）。这些在脚本输出与文档中均明确标注。

## 好效果：有无对比、实际验证与诚实限制

**正式对照的边界（先说清楚）**：官方固定 3 个案例、基础 Agent/Skill Agent 对照、白板与评分结果均由平台提供/生成，**截至本包完成时公开案例未暴露，本包没有、也不会伪造任何正式对照或评分**。以下只列本次实际做过的验证（均可用 `work/task-02/tests/` 与 `work/task-02/logs/` 复跑；这些 QA 文件在提交目录之外）：

1. **脚本自检（合成数据，无文件写入）**：`py -B scripts/stat_analysis.py --self-test` → `PASS (84 checks)`。覆盖分布/分位函数、Shapiro/D'Agostino 校准、t/Welch/配对/MWU/Wilcoxon/符号检验、ANOVA/KW/Levene、Fisher/χ²/比例 CI、Pearson/Spearman/Kendall、OLS+HC3、Holm/BH、缺失/重复/离群/零方差/混合、8 类分析端到端、确定性、坏条目隔离与 auto 批量。
2. **外部已知值交叉核对（47/47 通过，`work/task-02/tests/external_known_values.py`，R 未安装故参考值取自公开 R 输出并只写在 QA 脚本里）**：
   - R `sleep`：配对 t（|t|=4.0621, df=9, p=0.002833, 均值差 1.58）、Welch t（−1.8608, df=17.776, p=0.07939, CI [−3.3655, 0.2055]）、Student t（−1.8608, df=18, p=0.07919）、Wilcoxon（V=45, p=0.00909，含并列→正态近似+连续性+并列校正；零差值丢弃）、符号检验 p=0.003906；
   - R `mtcars`：OLS `mpg ~ wt` 截距 37.2851、斜率 −5.3445、SE 1.8776/0.5591、残差 SE 3.046、R² 0.7528、adj R² 0.7446、F 91.38 (1,30)、p 1.294e-10、`cor(mpg,wt)` −0.8676594（wt 已对照 Rdatasets CSV 核对）；
   - Fisher 茶味试验 p=0.485714；2×2 χ²=4.0、Yates=3.24 及 p；
   - 合成 Monte-Carlo：Shapiro n=10/20/50 的 α=.05 拒绝率 0.048/0.050/0.048、W 5% 分位 0.8487/0.9045/0.9545（对照 0.842/0.905/0.947）；D'Agostino 0.049；Brown-Forsythe Levene 等方差 0.043；Student/Welch/配对 t 95% CI 覆盖率均 0.948；t 检验 p<.05 与 95% CI 排除 0 在 40 组合成样本一致。
3. **端到端变体测试（85/85 检查、59 条 CLI，`work/task-02/tests/e2e_variants.py`）**：CSV/TSV/JSON（记录/列字典/嵌套 pointer）/SQLite（表、SQL、声明类型、TEXT 数值、多表须指定、非 SELECT/多语句/未知表报错）；重复/缺失/离群策略；混合列拒绝与 `--numeric` 显式强转；三组 ANOVA/Welch/KW 覆盖、`--posthoc always`、单侧检验；配对宽/长表与 k=3 Friedman；列联/比例边界；回归分类哑变量、常量/共线/不支持方法报错；`spec` 坏条目隔离与 `--strict`；四种契约（JSON Schema / names / field-map / prose）下 `verify_contract` 的 pass/fail/unverified；错误退出码；确定性（两次 auto 结果逐字节一致）；提交目录无缓存/隐藏文件。
4. **合成契约映射实测**：用 `demo` 实际输出构造 `result.json`，`verify_contract.py` 返回 `status=pass, contract_status=pass, checked_files=1`；缺字段/错 `case_id` 返回 fail；自然语言契约返回 unverified（不伪造 pass）。完整过程见 `examples/minimal_example.md`。
5. **校验器**：`py -B buct-p2-run/scripts/validate_all.py --only 02` → PASS（自检/文档/契约/文件类型/大小/无密钥均通过；`qa/02.md` 有原始输出摘要）。

**相对“只给 p 值的朴素流程”，本作品实际展示的改进（合成/公开参考值上，不是正式白板分数）**：
- 在 25 行合成演示中：原始 25 行含 1 条完全重复、1 个 `NA`、1 个注入离群值 → 脚本保留 24 行并逐项报告；同一份数据上，“after_score by group”主分析不显著（p_Holm=0.5694），而“OLS after_score ~ before_score + group”剔除 1 个离群行后 R² 从 0.2606 变 0.9799，`sensitivity.conclusion_changed=true` 被自动标出——若只报主分析，会给出“离群点主导、低估关联”的误导性结论；脚本要求同时报告并核查。
- `A6 paired`：注入离群值使配对 t p=0.888，而 Wilcoxon p=0.00148、符号检验 6.6e-5；自动规则因差值非正态选 Wilcoxon，并保留配对 t 为 secondary，避免“参数检验被离群值拖垮→错误宣称无变化”。
- 清洗/解释/契约：`analysis.json` 中每个数字带方法、假设、CI、方向、n、排除数、多重校正与警告；`result.json` 映射后经共享校验器结构检查，减少漏字段/错 case_id/引用不存在文件。

**诚实限制**：
- 未运行任何官方隐藏案例，也没有基础 Agent/白板对照数据；不声称任何分数、排名或“白板增益”数值。
- 外部交叉核对通过公开参考值（R `sleep`/`mtcars`、Fisher、2×2）与 Monte-Carlo 校准完成；本机无 R/SciPy，未做逐位软件对拍；Kendall τ-b、Welch ANOVA、Dunn、HL 位移、bootstrap CI 等无外部已知值对拍，仅由合成自检/性质测试覆盖（如 p↔CI 一致性、覆盖率校准覆盖 t/配对/Welch，不覆盖全部）。
- 主要验证在 Windows 11 + Python 3.13.5；Linux/macOS 仅依赖标准库与平台无关逻辑，未实机运行。
- 未覆盖方法、参数重复测量 ANOVA/球形性、Tukey/Games-Howell、r×c 精确检验、Logistic/生存/混合模型、多重插补、绘图渲染等，已在脚本/README/SKILL 中列明；遇到时应明确限制并人工确认。
- 离群值规则（Tukey 1.5×IQR + MAD 报告）是筛查工具而非错误判定；缺失完整案例分析在非 MCAR 下可能偏倚；bootstrap CI 有 Monte Carlo 误差；`n>400` 回归 R² CI、`n>150` Kendall bootstrap 默认跳过并标注。

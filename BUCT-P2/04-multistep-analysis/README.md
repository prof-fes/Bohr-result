# traceable-multistep-analysis — 可追踪多步骤科研数据分析 Skill

> BUCT P2 题 04（`agent-6aefb2fd`）原创作品。把「原始表 + 一句分析需求」推进为一份**可复算、可复核、
> 不掩盖失败**的科研分析结果：字段核对 → 显式清洗 → 描述/组间统计（含相关）→ 可选图 → 报告，六阶段
> 逐段落账（输入/输出哈希、行数变化、规则、状态、失败原因），支持检查点恢复，报告数字全部由同一结果
> 对象回填并做双重自检，最后用未修改的共享 `verify_contract.py` 过契约门禁。

本作品是原创实现；**不包含任何正式案例数据或预制答案**。`--self-test` 与示例使用的全部是仓库内声明的
合成数据。题目固定案例由平台在运行时通过 `/input/case.json`、`task.md` 与 materials 提供。

## 交付文件（7 个文本文件）

| 文件 | 作用 |
|---|---|
| `SKILL.md` | Skill 本体：frontmatter、运行时路径、`case_id`/`output_contract` 适配、64/900 预算、调用流程、规则、状态与失败处理、最终 `verify_contract`。 |
| `scripts/run_pipeline.py` | 唯一领域脚本（纯标准库核心；matplotlib 仅用于可选 PNG）：六阶段编排、规则引擎、标准库统计、SVG/PNG 图件、报告渲染与自检、检查点/恢复、契约绑定、`--inspect`、`--self-test`。 |
| `scripts/verify_contract.py` | **原样复制**自 `shared/verify_contract.py`，未改一字节（SHA-256 `dcc7bd84…54de`）。 |
| `README.md` | 本文件：设计、方法、约定与真实验证记录。 |
| `examples/minimal_example.md` | 完整合成示例（数据、case、plan、命令、真实输出摘录、契约与恢复演示）；明确标注合成，不冒充正式案例。 |
| `SUBMISSION.md` | 提交说明三块：好任务 / 好作品 / 好效果（只写真实本地验证，不宣称未测得的分数或白板增益）。 |
| `GITHUB_URL.txt` | 两行：作品目录链接与 `SKILL.md`。 |

运行时依赖：Python ≥ 3.9 标准库（实际验证用 3.13.5）；`matplotlib` 可选，仅用于 `figure.format="png"`
或 `auto` 下的 PNG；不可用时 `auto` 回退到内置确定性 SVG，`png` 诚实标记 `unavailable` 且不写占位图。
无网络、无第三方统计库、无凭据需求。

## 快速使用

```sh
# 1) 自检（合成数据；不向 Skill 目录写任何文件）
python -B scripts/run_pipeline.py --self-test
# 2) 只读体检真实输入，并打印 case / output_contract 信息
python -B scripts/run_pipeline.py --inspect --case /input/case.json
# 3) 按 SKILL.md 写 /app/work/plan.json 后运行
python -B scripts/run_pipeline.py --case /input/case.json --plan /app/work/plan.json --out /app/output --work /app/work
# 4) 失败/契约修复后从检查点续跑（指纹与产物哈希仍匹配的阶段复用）
python -B scripts/run_pipeline.py --case /input/case.json --plan /app/work/plan.json --out /app/output --work /app/work --resume
# 5) 最终结构门禁（未修改的共享校验器）
python -B scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --allow-unverified
```

运行时安装位置为 `/skills/weekly-skill`，完整流程、计划模板、失败处置与最终答复要求见 `SKILL.md`；
完整可复跑示例见 `examples/minimal_example.md`。`--help` 列出全部 CLI 选项与退出码。

## 六阶段与状态语义

| # | 阶段 | 做什么 | 主要产物 |
|---|---|---|---|
| 0 | `import` | 字节级原始快照；按真实格式读取 CSV/TSV/JSON/SQLite；不在此处改值 | `00_source_snapshot.*`、`00_import_rows.json`、`00_import_profile.json` |
| 1 | `field_check` | 表头重命名映射；必需列（显式 + 规则引用）核对与近似匹配建议；数值/类别列与类型错误检查 | `01_field_check.json` |
| 2 | `clean` | 自动数值规范化（记录在案）；按**声明顺序**执行 duplicates / missing / impute / outliers 规则；逐步记录行数、阈值、行号、标志 | `02_cleaning_log.json`、`02_cleaned_rows.json`、`02_cleaned_table.csv`、`02_removed_rows.csv`、`02_flagged_rows.csv` |
| 3 | `analysis` | 描述统计（数值/类别）、组间比较（Welch/Student t、Mann-Whitney U、单因素/Welch ANOVA、Kruskal-Wallis）、Pearson/Spearman 相关；记录前提检查、方法选择理由与 `not_applicable` 原因 | `03_statistics.json` |
| 4 | `figure` | 可选：`box` / `bar_mean_sd` / `histogram` / `scatter`；同一套聚合同时供 SVG、PNG 与报告图表 | `04_figure_spec.json` + `04_figure.svg` 或 `.png` |
| 5 | `report` | 仅从结果对象按 JSON 指针取值渲染 `report.md`；数字声明自检 + 从清洗后 CSV 独立复算；写一致性证据 | `report.md`、`05_report_consistency.json` |

另写 `stage_ledger.json`（六阶段 ledger：`status`、`reason`、`fingerprint`、`inputs`/`outputs` 与
SHA-256、`rows_in/out/removed`、`rules`、`metrics`、`reused`、`error`）与 `result.json`（结构化结果，
含 `case_id`、`status`、`status_reason`、`summary`、`data`、`field_check`、`cleaning`、`cleaned_table`、
`statistics`、`figure`、`rules`、`changes`、`warnings`、`limitations`、`uncertainty`、`report`、
`stage_ledger`、`artifacts`、`evidence`、`sources`、`run`、`contract_check` 以及契约绑定字段）。

**阶段状态**：`ok`（完成无告警）/ `degraded`（完成但有记录在案的保留项：保留标志行、残余缺失、插补、
无效值置空、零方差不可检验等）/ `failed`（执行且失败，原因入账）/ `blocked`（上游失败或不可用，
**不执行**、无输出、无编造数字）/ `unavailable`（可选依赖缺失，如无 matplotlib 的 PNG）/
`skipped`（未请求可选阶段）。

**整体状态**：`failed` ⊃ 任一核心阶段失败/阻塞或报告自检失败；`partial` ⊃ 有 `degraded`/`unavailable`
/图件失败等保留项（结果可用但必须说明）；`success` ⊃ 全阶段 `ok`（或仅 `skipped`）且自检通过。
上游失败/阻塞时 `analysis`、`figure` 等依赖阶段一律 `blocked`；`report` 始终产出**如实的失败报告**
（明确说明没有统计数字），不会继续依赖失败上游。

**退出码**：`0` 成功或诚实 partial（契约 pass/unverified/skipped）；`1` 流水线失败（`result.json` 仍写出
证据）；`2` plan/用法错误（不写 result，列明问题）；`3` 流水线出结果但 `output_contract` 未满足
（按 `contract_check` 指引加 binding 后 `--resume`，不造字段）。

## 规则语言（显式、可审计）

- **字段**：`fields.rename`（原表头 → 规范名）、`fields.required`、`fields.numeric`、`fields.categorical`。
  `fields.numeric` 省略时从原始值推断；显式声明时非数值/非有限值会作为类型错误被记录。必需列集合 =
  显式 required ∪ 被 cleaning/analysis/figure 引用的所有列；缺列直接 `field_check=failed` 并阻断下游。
- **清洗**只执行 `cleaning.steps` 里声明的动作，顺序即语义：`duplicates`（`exact`/`keys`；`keep: first|last`；
  `action: flag|drop`）、`missing`（`columns`；`flag|drop`）、`impute`（`median|mean|constant`，仅显式声明时
  才填补，记入 `imputed_rows` 与标志）、`outliers`（IQR，`k` 默认 1.5，`flag|drop`，要求每列 ≥4 个观测；
  `IQR=0` 入账）。默认 `action=flag`（不删行）；只有显式 `drop` 才删行。任何规则若无法执行（如全缺失列
  做中位数插补、样本不足）则 `clean=failed` 并给出原因，不静默跳过。
- **数值规范化**（自动步骤 `coerce_numeric`，入账）：空串/缺失 token → null；数值列转有限浮点；非数值：
  `invalid_numeric="fail"`（默认，停止并列出示例）或 `"nullify"`（置空 + 标志 + 计数）。类别列保留文本
  （缺失 token 置空），分组/重复键用规范化文本键。
- **缺失与重复的诚实状态**：`duplicates_observed` 在显式步骤之前统计并始终报告（无 duplicate 规则时仅
  保留并提示）；`missing.before/after` 全列入账；分析用可用案例（逐分析 complete-case），报告
  `n_used` / `n_excluded_missing_*` / `imputed_measure_used`，不做隐式插补。零方差/常量/样本不足分别给出
  `not_applicable` / `constant` / `insufficient_data`，不硬算 p 值。
- **统计方法**（纯标准库实现，特殊函数用正则不完全 Beta/Gamma 与二分分位数）：
  - 描述：n、缺失、均值、样本 SD（n−1）、min/Q1/中位数/Q3/max（线性插值，R type 7）、IQR、零方差标志；
    类别频数（n、缺失、唯一值、Top 频数）。
  - `welch_t`：Welch–Satterthwaite df、双侧 p、均值差、SE、`1−alpha` CI、Cohen's d（合并 SD）；
    `student_t`：合并方差 t；`mann_whitney`：U、连续性+并列校正正态近似、rank-biserial、优势概率（小样本
    与并列会告警）。
  - `anova`：单因素方差分析（SS、F、eta²）；`welch_anova`：Welch F + Welch–Satterthwaite 分母 df
    （eta² 仅描述性）；`kruskal`：并列校正 H、卡方近似、epsilon² = H/(N−1)。
  - `auto`：两组 → Welch t；≥3 组 → 以 `alpha` 做 Brown-Forsythe Levene 检验，不拒绝等方差用经典 ANOVA，
    否则 Welch ANOVA；含零方差组时用经典 ANOVA 并在组内 SS 为 0 时判 `not_applicable`；全过程写入
    `selection` 与 `assumptions`。**正态性未检验**，每个 p 值都带此声明；多重比较不校正并标为探索性。
  - 相关：Pearson r 与 Spearman rho（平均秩）；t 近似 p、Fisher z 近似 CI；完全线性/单调时如实记录极限
    p=0 与“t 未定义”，零方差 → `not_applicable`。
- **图件**：`box`（Q1–Q3 盒、中位线、Tukey `k×IQR` 须、离群点）、`bar_mean_sd`（柱=均值，误差棒=±1 样本 SD，
  标 n；n<2 无误差棒）、`histogram`（Sturges 或指定箱数；零极差单柱）、`scatter`（无抖动/平滑，可按组着色）。
  `format`: `auto`（有可用 matplotlib → PNG，否则内置 SVG）、`svg`（确定性标准库矢量图）、`png`（仅
  matplotlib）。图件与统计共用同一清洗行；`figure_spec.json` 记录映射、聚合值、后端、渲染告警与哈希。
  缺 matplotlib 且显式要 PNG 时：`unavailable`、不写占位图、报告如实说明。
- **输入**：CSV/TSV（`--delimiter` 可显式指定，CSV 默认嗅探；编码可 `--encoding`，默认 utf-8-sig；对缺列/
  空表/非数值/编码错误/截断行给出明确失败）、JSON（对象列表、`{"records":[...]}`、`{"组名": {...}}` /
  `--table`、或 `{"columns":[...],"rows":[[...]]}`；多列表键无 `--table` 时拒绝猜测）、SQLite（只读 URI；
  `--table` 单表或 `--sql` 只读 SELECT/WITH；拒绝写语句与其他语句；多表未指定则列出可选表；BLOB 明确
  报错并建议 CAST）。
- **输出契约适配**：`result.json` 顶层始终有 `case_id`、`status`、`summary`、`cleaned_table`、`statistics`、
  `report`、`stage_ledger`、`evidence`、`artifacts`、`uncertainty`、`limitations`、`changes`、`sources`、
  `rules` 等规范字段；`verify_contract.py` 的 names/field-map/JSON-schema 子集语义均支持。常见别名自动
  绑定（如 `main_result`/`results`/`analysis` → `statistics`，`cleaned_data` → `cleaned_table`）；其它必需
  名在 plan 的 `output.contract_bindings` 中显式指向**已有**结果字段/JSON 指针（如
  `{"cleaning_steps": "cleaning.steps"}`），只复制真实计算内容，绝不造值。`--case` 提供时流水线内部也
  调用同一校验器并把结果写入 `contract_check`（含 `required_fields`、`missing_required`、`bindings`、
  `errors`、`checked_files`、`note`）；未提供或契约不可解释时 `skipped`/`unverified` 如实标注。

## 可追踪性、检查点与自检

1. **逐阶段哈希**：ledger 记录每个阶段输入/输出文件 SHA-256（`inputs`/`outputs` 与 `input_hashes`/
   `output_hashes`）；输出在写 ledger 前逐个复核存在且哈希一致；`result.artifacts`/`evidence` 亦带完整
   哈希与字节数。原始输入在解析前按字节复制为快照（可 `snapshot:false` 关闭但保留原始哈希）。
2. **指纹链与恢复**：`fingerprint` 逐级链接上游指纹 + 阶段配置 + 后端探测（图件）+ 版本。`--resume` 仅当
   指纹一致、状态可复用（`ok/degraded/skipped/unavailable`）且 ledger 所列**所有**输入/输出文件仍存在且
   哈希匹配时才复用；否则重跑该阶段及受影响下游。失败/阻塞阶段从不复用。已复用的阶段在 ledger 标
   `reused:true`，报告阶段表显示 `Reused: yes`。篡改清洗 CSV → `clean` 输出哈希失配 → 重跑并恢复原始
   字节；改输入/清洗规则 → 指纹链全变 → 全部重算；仅改报告标题 → 只重跑 `report`；失败后修复 → 失败
   检查点不复用、未被破坏的上游检查点可用。
3. **报告同源与自检**：
   - `report.md` 由 `render_report(result)` 生成，所有数字用 `r.num/r.integer/r.pval` 经 JSON 指针从结果
     对象取值并以统一格式器渲染，同时登记声明 `{pointer, value, rendered}`；模板内不做独立计算。
   - 声明复核：逐条重新解析结果指针、核对值未变、且渲染字符串逐字出现在报告中；不一致即
     `consistency_check.status="fail"`，报告阶段 `failed`，整体降级 `failed`，绝不静默发布。
   - 独立复算：从 `artifacts/02_cleaned_table.csv`（CSV 往返，而非已存的 `03_statistics.json`）重新计算
     全部描述统计、组间检验、相关与图件聚合，数值按相对 1e-9 比较；任何不一致同样判失败。
   - 证据：`artifacts/05_report_consistency.json` 保存 197/126 条声明、复算计数与不一致列表；
     `result.report.consistency_check.final_recheck` 在最终装配后的结果对象上再核一次。
4. **确定性**：不写入任何墙钟时间戳；同一输入字节、plan、库版本下，两次全新运行的全部输出文件
   （`result.json`、`report.md`、`stage_ledger.json`、图件、各证据、`run_manifest.json`）逐字节一致
   （自测中逐文件断言）。`--resume` 会如实改变 `reused` 标记与 ledger，但科学数值保持一致。

## 已知边界（不适用场景）

- 不实现回归/预测、配对或重复测量检验、生存分析、混合模型、多重比较校正（p 值不校正）、因果推断；若
  任务需要这些，应在 `report.notes` 与最终答复中说明未计算，不能硬套 t 检验或编造。
- 不推断抽样框、总体、单位换算或实验设计；这些只能由任务/数据字典提供并写入 `report.context`。
- 不解析 PDF/图片/Word 作为数据源；输入须为 CSV/TSV/JSON/SQLite 表格（可由任务给定的只读 SQL 预聚合）。
- 正态性未检验；小样本/偏态时 p 值仅为近似（报告与每个组间结果均有声明）。
- SQLite 无 `ORDER BY` 时行序不保证（有提示；行号按返回顺序）。
- 当前环境未安装 matplotlib：PNG 分支只在“真实 matplotlib 存在时”的自测分支中验证逻辑，本地实际未
  产出过 PNG；本地实际产出并校验的是 SVG 后端。详见下节。

## 本地真实验证记录

环境：Windows，`py` = Python 3.13.5；`matplotlib`/`scipy`/`pandas` **未安装**（`numpy` 有但未使用）。
全部命令与原始输出保存在工作区 `buct-p2-run/work/task-04/evidence/`（不随提交包发布）。下列为实际执行结果：

| 验证 | 命令 / 位置 | 实际结果 |
|---|---|---|
| 自检（合成） | `run_pipeline.py --self-test`（`evidence/…` 见 `qa/04.md`） | **PASS，257 项断言**：math=32、end-to-end=59、resume=29、contract=18、failures=33、cleaning-rules=17、formats+inspect=40、figure-backends=10、selfcheck+cli=19；约 7.4 s；仅用合成数据，scratch（`gettempdir()` 下手建 0755 目录，非 `mkdtemp` 0700）用后删除，不向 submission 写文件 |
| CLI 帮助 | `run_pipeline.py --help`；`verify_contract.py --help` | 均 rc=0；`run_pipeline` 列出全部 `--plan/--case/--input/--format/--table/--sql/--delimiter/--encoding/--out/--work/--resume/--inspect/--quiet/--self-test` 与退出码 |
| 共享校验器自测 | `verify_contract.py --self-test` | `PASS (4 cases)`，rc=0 |
| 合成示例 | `work/task-04/examples/`（18 行 CSV + 合成 case + plan） | rc=0；`status=partial`；`clean` 18→16（删除重复行 18、缺失行 17；保留并标记离群行 15=17.5）；`welch_t` t(8.86)=−4.1713、p=0.0025；`contract_check=pass`；外部 `verify_contract --json` → `pass`，`checked_files=73`；126 条数字声明自检 PASS，独立复算 133 个数值字段 0 不一致 |
| 三组合成队列 | `work/task-04/evidence/01_cohorts_fresh*`（29 行 → 27 行） | rc=0；`partial`；阶段 `ok/ok/degraded/degraded/ok/degraded`；`response_by_cohort` 自动选 `welch_anova`（Levene p=0.0295<0.05）F=86.996、p≈1.09e-8；`baseline_by_cohort` 自动选经典 ANOVA F=64.576、p≈2.19e-10；`dose_by_cohort` 因组内零方差 `not_applicable`（无统计量/p 值）；197 条声明 + 独立复算 0 不一致；两次全新运行逐字节一致 |
| 检查点/恢复 | `evidence/02…`、`03…` 与自测 resume 组 | 删报告产物与检查点后 `--resume`：前 5 阶段 `reused=true`、仅 `report` 重跑，统计/清洗对象不变，197 条声明通过；手工篡改清洗 CSV 后 `--resume`：仅 `clean` 重跑并恢复原始字节（逐字节相等），其余阶段复用（含报告，因为其输入哈希恢复后匹配），自检 PASS；追加一行输入 → 全阶段重跑（29→30 行，清洗 28 行/删 2）；只改报告标题 → 仅 `report` 重跑；坏 plan 失败后修复 `--resume`：失败检查点不复用、`import` 检查点复用、其余重算，结果与基线一致 |
| 列缺失失败 | `evidence/04_missing_column*` | 追加 `not_a_column` 规则：`field_check=failed`（列缺失 + 实际列提示），`clean/analysis/figure=blocked`（输出为空、无规则、无行数），`statistics.status=blocked`、描述/组间列表为空、无 `02_cleaned_table.csv`；`report` 仍写出失败说明，声明自检 PASS、独立复算 `skipped`；rc=1；修复 plan 后 `--resume` rc=0 并恢复全部统计 |
| 契约失败→绑定→恢复 | `evidence/06…`、`07…`、`08…` | 合成契约要求 `cleaning_steps` 未绑定时：rc=3、`contract_check=fail`、`missing_required=["cleaning_steps"]`，科学状态仍 `partial`、报告自检 PASS；在 plan 加 `{"cleaning_steps":"cleaning.steps"}` 后 `--resume`：6 阶段全部复用、`contract=pass`，外部 `verify_contract` rc=0 |
| 失败与诚实状态（自测覆盖） | `--self-test` 的 failures / cleaning-rules / figure-backends 组 | 空表（仅表头）→ `import=failed`（0 data rows）、下游 blocked；非数值在 `invalid_numeric=fail` 下 `clean=failed`（列出 `abc`、提示 nullify），`nullify` + 显式中位数插补 → 4 行、均值 2.0、SD 0.8165、标记含 `invalid_numeric:x=abc` 与 `imputed:x`；键重复/缺失标记/中位数插补/IQR 删离群（10→9 行，q1=11.25、q3=13.75、fences 7.5/17.5、删行 8，保留标志 3 行）与直方图 5 箱计数 `[2,1,3,1,2]` 全部核对；零方差组 → `not_applicable`、常量列 `constant`（SD=0）、单观测列 `insufficient_data`（SD=NA）；`format:"png"` 无 matplotlib → `unavailable`、不写占位图、报告说明、自检仍 PASS；`format:"auto"` 无 matplotlib → 真实 SVG（散点标题/轴/分组图例/聚合核对）；篡改报告文本、篡改结果值、篡改清洗 CSV 均被自检捕获 |
| 输入变体（自测覆盖） | formats 组 | TSV、JSON 列表、JSON `{"records":…}`、JSON `{"columns","rows"}`、SQLite `--table`、SQLite `--sql` 全部 rc=0、`success`、行数与统计一致（6 行；Welch t=−3.6742、p=0.0213）；SQLite 未知表/只读拒绝 DELETE/JSON 多列表键不猜测均诚实失败；`--inspect` 只读（含 case 目录单数据文件自动发现、类型推断、契约 required 信息），不写文件 |
| 计划校验（自测覆盖） | selfcheck+cli 组 | 未知键、`figure.format` 非法、空分析请求、numeric/categorical 重叠、outlier `k≤0`、plan 缺失、缺 `--plan` 均 rc=2 且不写 `result.json`；缺失输入文件为诚实 import 失败（rc=1、写 result） |
| 最终门禁 | `py -B buct-p2-run/scripts/validate_all.py --only 04` | **PASS 04 agent-6aefb2fd**（见 `qa/04.md` 与 `work/task-04/evidence/validate_all.log`） |

**未验证/不可声称的部分（如实声明）**：

- 组织方 3 个固定案例（Concrete 1030 / Iris 150 / Wine 178 等）与平台白板**未在本地提供**，本作品未在
  官方案例上运行，不能报告官方分数、相对基础 Agent 的对照或白板增益；平台评测由组织方执行。
- 本机无 matplotlib，PNG 真实图件未在本地生成；已验证的是 SVG 后端与“无 matplotlib 时诚实降级/回退”
  分支。若运行时 matplotlib 可用，`auto`/`png` 分支会真实生成 PNG（自测中对应分支会断言 PNG 魔数与
  非平凡大小）；该分支仅由代码路径与条件自测覆盖，本地未实际执行成功路径。
- 官方 `case.json` 的 `output_contract` 具体形态未知；本作品支持共享校验器可解释的 names / field-map /
  通用 JSON Schema 子集，未知契约会标 `unverified` 并如实说明。契约要求的非常规字段需通过
  `output.contract_bindings` 绑定到真实内容；无法诚实满足的结构冲突不会被编造填补。
- 未做真实跨平台测试（仅在 Windows + Python 3.13.5 实际运行）；代码仅用标准库与 `pathlib`，Linux
  `/app` 路径按运行时约定编写但未在本机容器中复跑。

## 来源、版本与维护

- 版本：`run_pipeline.py 1.0.0`；`plan schema_version 1.0`；`verify_contract.py` 同步自共享目录
  `dcc7bd84b2dfa5c487164d086bfcf38631b32e29bb5e407ea48c11d6a37154de`（未修改）。
- 原创声明：本 Skill 由本题实现者从零编写；未复制任何正式答案、未使用官方案例数据；示例与自测数据均为
  合成，并在产物与文档中标注。统计参考值由独立数值积分脚本（`work/task-04/dev/refs.py`，不随包发布）
  计算后硬编码进自测。
- 维护：修改规则/统计逻辑后请运行 `--self-test` 与 `validate_all.py --only 04`；保持示例文档中的命令与
  `--help` 一致；不要改动复制的 `verify_contract.py`。
- 公开位置：`https://github.com/prof-fes/Bohr-result/tree/main/BUCT-P2/04-multistep-analysis`（见
  `GITHUB_URL.txt`；链接可访问性由主流程在发布后匿名核验）。

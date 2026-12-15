# SUBMISSION — 可追踪多步骤科研数据分析 Skill（题 04）

作品：`traceable-multistep-analysis`（`agent-6aefb2fd`）。本提交只含 Skill 与文本资源，7 个文件：
`SKILL.md`、`scripts/run_pipeline.py`、`scripts/verify_contract.py`（原样复制）、`README.md`、
`examples/minimal_example.md`、`SUBMISSION.md`、`GITHUB_URL.txt`。不含正式案例数据、预制答案、
生成后的图件或二进制文档；`--self-test` 与示例全部使用合成数据。

## 好任务

科研人员拿到的往往是一批原始表加一句需求：缺失和重复怎么处理、几组之间有没有差异、该画什么图、
能不能给一份放进组会材料的说明。真实难点不在单点计算，而在**多步骤依赖链**：导入错一列、清洗悄悄
删了几行、统计口径与图不一致、报告里的数字与结果对象脱节，任何一处失配都会让最后一页图表看起来
很专业却不可复核。题目固定案例（UCI Concrete、Iris、Wine 及 SQLite 快照）正是这种原始表格加任务
约束的形态，要求保留原始值、规则、结果、图表与质量检查，并诚实说明缺失、异常、查询失败和无法解释
的结果。把这条链做成**每个阶段可核对、失败可定位、恢复不用重来、数字与证据同源**的可复用 Skill，
对真实科研数据流程有直接价值：报告能进入组会材料，也能被审稿人/同事按证据链复算。

## 好作品

`traceable-multistep-analysis` 是一个可被 Agent 直接调用、也适合人按说明运行的单脚本 Skill：

- **入口与流程**：`SKILL.md` 给出运行时路径（`/skills/weekly-skill`、`/input/case.json`、`task.md`、
  `/app/work`、`/app/output`）、64 请求 / 900 秒 / 16384 token 预算与五步流程：只读 `--inspect` 体检实际
  输入与契约 → 写显式 `plan.json` → 运行六阶段 → 按状态处置 → `verify_contract.py` 终检。
- **六阶段落账**：`import`（原始字节快照、真实 CSV/TSV/JSON/SQLite 读取）→ `field_check`（表头映射、
  必需列 + 近似匹配、类型检查）→ `clean`（数值规范化 + 显式且有序的 duplicates/missing/impute/outliers
  规则，逐步行数/阈值/行号/标志）→ `analysis`（描述统计、Welch/Student t、Mann-Whitney U、单因素/
  Welch ANOVA、Kruskal-Wallis、Pearson/Spearman；纯标准库特殊函数）→ 可选 `figure`（box/bar_mean_sd/
  histogram/scatter；SVG 内置后端，matplotlib 可选用于 PNG）→ `report`。每阶段写
  `stage_ledger.json`：输入/输出 SHA-256、行数变化、规则、状态、失败原因、指纹、`reused`。
- **诚实状态**：`ok/degraded/failed/blocked/skipped/unavailable` 与整体 `success/partial/failed`；
  缺列 `field_check=failed` 并阻断下游，零方差比较 `not_applicable`（不造 p 值），空表/编码错误/非法
  SQL/无效数值各有明确失败或经声明处置；`report` 即使在上游失败时也写出如实失败说明。
- **可恢复、可复算**：检查点存放在 `/app/work/checkpoints`；`--resume` 仅复用指纹与全部产物哈希仍匹配
  的阶段，失败/阻塞阶段永不复用，改输入或规则会级联重算。报告数字只经 JSON 指针从结果对象取值渲染，
  逐条声明复核 + 从清洗后 CSV 独立复算（相对 1e-9）；不写墙钟时间戳，同输入同规则两次全新运行逐字节一致。
- **契约适配**：自动别名常见必需名；其它必需名通过 `output.contract_bindings` 指向真实已有字段/指针；
  不造字段。`--case` 时流水线内部并用未修改的共享 `verify_contract.py`，最终答复前再单独跑一次。
- **适用边界**：适合表格型观测数据的清洗、描述、组间比较、相关与图表报告；不适用于回归/预测、配对或
  重复测量、生存分析、多重比较校正、因果推断或 PDF/图片抽取——这些会在报告与最终答复中明确说明未算。

## 好效果

**不宣称未测得的分数或白板增益。** 组织方固定的 3 个案例与平台白板未在本地提供，本作品没有在官方
案例上运行，也没有基础 Agent 对照数据；平台上的实际效果、质量/效率增益与分数由组织方评测产生。以下
只列真实执行过的本地验证（原始日志与产物在 `buct-p2-run/work/task-04/evidence/`，不随提交包发布）：

1. **自检**：`run_pipeline.py --self-test` 通过 **257 项断言**（math=32、end-to-end=59、resume=29、
   contract=18、failures=33、cleaning-rules=17、formats+inspect=40、figure-backends=10、
   selfcheck+cli=19，约 7.4 s），覆盖参考数值（独立数值积分对照）、四种输入格式、清洗规则、零方差、
   空表、缺列、非法数值、检查点/恢复、契约与自检篡改检测；仅用合成数据，scratch 用后删除。
2. **端到端合成示例**：18 行两组合成数据 → `status=partial`（离群行 15 保留并标记；重复行 18 与缺失行
   17 经显式规则删除，18→16 行）；Welch t(8.86)=−4.1713、p=0.0025；`contract_check=pass`，外部
   `verify_contract.py` → `pass`（`checked_files=73`）；报告 126 条数字声明全部通过结果指针复核与子串
   核对，独立复算 133 个数值字段 0 不一致；`format:"auto"` 在无 matplotlib 的本地环境产出真实 SVG。
3. **三组合成队列（29 行 → 27 行）**：自动方法选择按 Levene 结果分别给出 Welch ANOVA（F=86.996、
   p≈1.09e-8）与经典 ANOVA（F=64.576、p≈2.19e-10）；`dose_by_cohort` 因组内零方差诚实
   `not_applicable`；197 条声明 + 独立复算通过；两次全新运行全部输出逐字节一致。
4. **恢复/失败的真实行为**：删报告产物与检查点后 `--resume` 仅重跑 `report`（前 5 阶段复用，统计不变）；
   手工篡改清洗 CSV 后 `--resume` 仅重跑 `clean` 并恢复原始字节，自检仍 PASS；追加输入行 → 全部重跑；
   坏 plan 失败后修复 `--resume`：失败检查点不复用、`import` 复用、结果恢复到与基线一致；缺列时 rc=1、
   下游全部 `blocked`、无统计数字、报告如实说明；契约缺绑定 rc=3 → 加 binding 后 `--resume` 6 阶段全
   复用、`contract=pass`、外部校验 rc=0。
5. **门禁**：`py -B buct-p2-run/scripts/validate_all.py --only 04` → **PASS**（7 个文本文件，全部
   `--help`/`--self-test` rc=0，`GITHUB_URL.txt` 两行，文档命令与 `--help` 选项一致）。

**尚未验证/限制（如实声明）**：官方固定案例与白板未在本地运行，不能报告分数或相对增益；本机无
matplotlib，PNG 真实图件未在本地生成（已验证内置 SVG 路径及无 matplotlib 时 `auto` 回退/`png` 诚实
`unavailable` 且不写占位图；有 matplotlib 时的 PNG 分支仅有条件自测，未实际执行成功路径）；官方
`output_contract` 具体形态未知，未知契约会标 `unverified`；仅 Windows + Python 3.13.5 实际运行，Linux
`/app` 路径按运行时约定编写但未在容器中复跑。详见 `README.md` “本地真实验证记录”与 `qa/04.md`。

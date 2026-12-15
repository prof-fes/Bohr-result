# SUBMISSION — 科研数据可视化 Skill

作品链接：<https://github.com/prof-fes/Bohr-result/tree/main/BUCT-P2/03-data-visualization>（首选文件 `SKILL.md`，见 `GITHUB_URL.txt`）。

## 好任务

科研图件的问题很少是“画不出来”，而是图画完了却说不清计算依据：图型是否适合数据结构与分析目的；坐标轴、单位、图例、误差线和色标是否与源数据一一对应；缺失、离群值、重复记录和可疑编码是否被悄悄改掉；换一个人、换一台机器能否从原始表重跑出同一张图并逐元素核对。科研数据可视化题面向的正是这条从原始数据到可投稿图件的链条。

本作品把这条链条做成一个可被 Agent 直接调用的 Skill：读取真实输入表，先做数据画像与口径记录，再按任务指定或数据/目的自动选图，生成真实图件、自包含图注、逐点/逐格数据表、统计与误差定义、版面/可读性检查、可复现代码和受 `output_contract` 约束的 `result.json`。它不依赖预制答案，不联网、不读私有文件，也不把隐藏案例或平台分数写进提交物。

## 好作品

- **入口与运行方式**：`SKILL.md` 写明 `/skills/weekly-skill`、`/input/case.json`、`task.md`、`/app/work`、`/app/output/result.json`、`output_contract`、`case_id`、64/900 预算、降级策略与最终 `verify_contract` 门禁。主脚本 `scripts/plot_case.py` 仅依赖 Python 标准库；`matplotlib`、`Pillow` 运行时探测，可选用于 PNG/PDF。
- **真实读取与数据口径**：自动解析 CSV/TSV/JSON/JSONL/SQLite（只读）以及显式 `--data`、`--sqlite/--query`；按实际列名/任务文本识别变量、分组、数据字典和单位。缺失标记、非数值 token、重复行、常量列、疑似哨兵值（-999 等）和 1.5×IQR 离群值都被记录并保留；不做缺失填补、离群值剔除或去重。标准 UCI Iris/Wine/Concrete 单位词表仅在列签名匹配时启用，并标为 `medium` 置信度提醒核对。
- **选图与编码**：任务明确指定图型时按顺序遵从，并排除否定语境（如 “avoid pie charts”/“避免使用饼图”）；未指定时按数据结构与分析目的规划。支持 `histogram / density / box / violin / bar / scatter / line / heatmap / pca / pairplot / pie`。输出记录 `chart_selection`（依据、目标、理由、未默认采用的图型）和逐图 `encoding`/`data_mapping`。分类用 Okabe–Ito 配色并叠加点形/斜线纹理；相关热图固定 −1..1 发散色标并逐格标注 r 与显著性星号。
- **标注与统计定义**：图注说明图型、编码、n、误差线/置信带定义（SD / SEM / t 分布 95% CI / OLS 均值响应带 / 无）、检验统计量、坐标轴尺度、缺失处理和单位来源。箱线图用 Tukey 1.5×IQR；直方图用 Freedman–Diaconis（回退 Sturges，6–30 箱）；KDE 用高斯核 + Silverman 带宽；热图给出 Pearson/Spearman 选择、成对 n、星号阈值（未校正会明确写出）；分组比较同时给 ANOVA、Kruskal–Wallis 与 Welch t + Holm 两两检验（是否画括号有记录）。所有数字来自同一内存结果，图和 `result.json` 不会各说各话。
- **可读性与导出**：最小字号 7 pt、文字溢出检查（0.65 mm 容差）、文字覆盖面积 ≤0.50、刻度旋转/抽稀/换行；每图保存 `layout_checks` 与 `accessibility`（灰度亮度差、模拟 protan/deutan/tritan 的 OKLab 差、冗余编码说明）。SVG 由内置确定性矢量渲染器生成（mm viewBox，160/183 mm）；PNG 默认 300 dpi；PDF 在 matplotlib 可用时为矢量、否则为 Pillow 300 dpi 栅格 PDF，后端与 vector/raster 模式如实记录。
- **可核验与契约**：每图输出 `data/*_data.csv`（逐点/逐箱/逐组/逐格/拟合网格，含 `row_index`），以及 `_summary.csv`/`_fit.csv`/`_diagonals.csv`；`code/reproduce_*.py` + `figure_specs.json` 可重放精确规格；`captions.md`、`data_summary.md`、`figure_manifest.json`、`contract_check.json`、`run_log.json`、输入 SHA-256 快照齐全。`result_full.json` 保留完整结果，`result.json` 按真实 `output_contract` 自动做语义别名/类型映射（如 schema 要求字符串路径时把 `figures` 转为路径列表），最后由原样复制的 `scripts/verify_contract.py` 复核。
- **降级与不伪造**：matplotlib 不可用时仍由内置渲染器输出 SVG；PNG/PDF 优先 matplotlib、否则 Pillow 栅格；两者都不可用时对应格式标记 `unavailable` 并写明原因、不创建文件、状态降为 `partial`。无数据/无法成图时写出 `status: failed` 与原因（rc=2），不伪造图件；不可解释的 `output_contract` 只报 `unverified`，不冒充 `pass`。

## 好效果

**只列本地实际运行过的验证；没有运行平台白板对照，也没有任何隐藏案例结果或分数，因此不报告“相对基础 Agent 的提升百分比”。** 以下均为 `work/task-03/` 中合成数据的本地冒烟，输入与结果均未放入提交包，不构成正式案例答案：

1. `plot_case.py --help` 与 `--self-test` 退出码 0；自测 **87 条断言**（统计/刻度、CSV 解析与画像、11 种图型经渲染器全流程、SVG XML 合法、零文字溢出、数据一致性检查、契约适配），使用内存合成表，不写文件。`verify_contract.py --self-test` 通过（4 个用例），与 `shared/verify_contract.py` 逐字节一致（sha256 `dcc7bd84…`）。
2. 合成 Iris 型（90 行、3 组、2 个缺失、中文图注、四面板 A–D）：4 图 + 组合图，**数据检查 63/63、版面检查 12/12**，`status=ok`，`contract=pass`（checked_files=78），SVG+PNG+PDF 均由 Pillow 运行时实际写出；人工查看 PNG 核对文字、单位、图例、误差/回归带与热图数值可读。
3. 合成 Wine 型 SQLite（90 行、14 列、3 类、含 Spearman/显著性/括号、中文要求）：4 图（箱线、小提琴、散点、Spearman 热图），**数据检查 292/292、版面 12/12**；其 schema 要求 `figures` 为字符串数组，脚本自动映射/强转后 `contract=pass`；额外 `--sqlite … --query "SELECT … WHERE class IN (1,2)"` 查询得到 60 行 1 图并通过。
4. 合成 Concrete 型（90 行、自动规划）：3 图（散点 + OLS/95% 带、直方图、9×9 热图），**数据检查 134/134、版面 9/9**。同一输入在无 Pillow 的标准库解释器下：SVG 正常写出，PNG 被明确标为 `unavailable` 且不生成文件，`status=partial`，限制说明写明原因——降级路径真实生效。
5. 其他已实测：bar（SEM 误差线）、line（日期轴 + 3 组 + 中文标签）、density、PCA、pairplot、pie、`--single` 组合图、`--formats svg,pdf`、字段映射型契约、TSV/JSON/JSONL、重复/哨兵/ND 处理、非正数请求对数轴时回退线性并记录原因、无数据失败路径（`status=failed`，rc=2，0 图）、中文列名/日期数据；生成的重放脚本 `code/reproduce_F02_box.py` 重跑后 SVG **SHA-256 完全一致**。
6. 未验证/限制：未在真实隐藏案例上运行，未做平台 A/B 白板，也未声称分数或增益；本工作区无 matplotlib，故 matplotlib 分支未被真实执行，只实际跑过 Pillow 后备与内置 SVG 路径（matplotlib 失败会被捕获并回退 Pillow，`render_errors` 记录，不伪造）。这些限制同时写入 `README.md` 与 `qa/03.md`。

实际收益的机制（可由上述实测复核）：一次命令即可把真实表变成“图件 + 图注 + 逐元素数据表 + 统计/误差定义 + 版面/可读性检查 + 重放代码 + 契约校验”，减少人工写绘图代码、手抄统计量和对照图注的工作；但“比基础 Agent 好多少”必须由平台在白板对照中测量，本提交不预先声称。

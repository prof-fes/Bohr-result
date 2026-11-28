---
name: paper-methods
description: Evidence-bound writing of the Methods and Experiments chapter (方法与实验章节) from scattered experiment material. Reads whatever the case actually contains -- YAML/JSON/TOML/INI/env configs, training logs, Python/bash driver scripts, a partial draft, result tables, dataset cards, or a paper PDF -- and reconstructs the six things a Methods chapter is judged on: step sequence (each with input, operation, output and judgement), experimental setup (hardware, software, versions, seeds, repeats, commands), a parameter table whose every value carries the file and line it came from, dataset and split statements checked against their own arithmetic, baselines whose comparability is stated only when the material evidences it, and limitations with concrete failure scenarios. Every number printed in the chapter is a declared ledger entry, and a verifier re-reads the written files from disk and refuses a number no source supports, a parameter table row whose cited line does not contain the value, a same-budget comparison the material cannot back, a limitation written as boilerplate, or a gap hidden behind an "ok" status. Use when a task asks to write / draft / compose / 撰写 / 补写 / 改写 / 整理 a Methods, Materials and Methods, Experimental Setup, 实验设置, 方法与实验, 技术方案, 实验部分, or 第4章/第5章 from configs, logs, code or notes; when a draft chapter must be checked against the configuration, logs and code it describes; or when a parameter table / dataset split table / reproducibility checklist / baseline comparison has to be produced with sources. Do NOT use it to translate a chapter, to polish prose without material, to write an introduction or related work, or to analyse a paper's results as a standalone question.
---

# paper-methods

一篇"方法与实验"章节会以四种方式失败，而这四种都不像语法问题：

| 失败 | 看起来是什么 | 这个 Skill 做什么 |
|---|---|---|
| **写得全 — 只有主干** | "我们用 AdamW 训练，在数据集上评测"，步骤、设置、参数、划分、对照全缺 | 六个要素逐项落表；缺的写成带编号的缺口，而不是用通顺句子盖过去 |
| **写得准 — 数字凭印象** | 配置写 `lr: 3e-4`，日志实际 `lr=0.0002`，正文写了第三种 | 参数台账按 `log > config > script > notes > draft > code > paper` 取值，冲突必须写明 |
| **做得着 — 读者跑不起来** | 只说"训练 30 轮"，没有种子、版本、命令、划分方式 | 可复现性清单 10 项逐项查证；缺的进"待作者确认"清单 |
| **说得住 — 限制是套话** | "受限于时间与算力，未来工作将进一步研究" | 限制必须给出触发条件与受影响的结论；套话被校验器判失败 |

整个设计只守一条：**正文里的每个数字都能指回某一行；指不回去的数字不能写进正文。**

---

## 1. 什么时候用，什么时候不用

用在这些任务上：

| 任务形态 | 得到什么 |
|---|---|
| "根据这些配置、日志和代码写出第 4 章方法与实验" | `methods.md`：步骤表 + 参数表 + 数据集表 + 对照表 + 清单 + 限制 + 待确认 |
| "把实验记录整理成可复现的方法章节" | 同上，另加 `claims.json`（逐句证据）与 `numbers.json` 等价物（`result.json.numbers`） |
| "检查这一章和配置/日志对不对得上" | `check --dir OUT`：28 条不变量（29 项检查），不重写正文，只报告哪一条不成立 |
| "参数表/Dataset 表/复现清单要带来源" | `parameters.csv`、`datasets.csv`、`checklist.csv`，每行末列是 `文件:行号` |
| "哪些材料还缺？需要作者补什么？" | `open_questions.md` + `gaps.csv`：每条缺口都有一句可回答的追问 |

**不要**用在这些情况，并直接说明原因：

* 任务是**翻译或润色**已有章节 —— 用 `paper-bilingual-translator` / `paper-polish`；
* 任务是**引言、相关工作、贡献表述** —— 用 `paper-intro`；
* 用户问的是**事实性问题**（"他们报告的 BLEU 是多少"）—— 直接从材料回答，不要写章节；
* **没有任何材料**，只有一句写作指令 —— 本 Skill 的价值是溯源，没有材料就没有溯源，`run` 会如实返回 `failed` 而不产出章节。

## 2. 快速开始

```bash
SKILL=/skills/weekly-skill         # 评测方安装 Skill 的位置（$SKILL 必须指向它）
CASE=/input/case.json              # harness 的输入：case.json / 目录 / 单个文件
OUT=/app/output                    # 交付物目录

# 0. 这台机器能读什么
python3 "$SKILL/scripts/methforge.py" probe

# 1. 这个 case 要什么、材料能不能读（不写任何东西）
python3 "$SKILL/scripts/methforge.py" contract --input "$CASE"

# 2. 只建台账，不写正文（可先看参数、数据集、步骤抽取到了什么）
python3 "$SKILL/scripts/methforge.py" analyze --input "$CASE" --out /app/work/analysis

# 3. 写交付物
python3 "$SKILL/scripts/methforge.py" run --input "$CASE" --out "$OUT"

# 4. 从磁盘重读，不信 run 的自述
python3 "$SKILL/scripts/methforge.py" verify --result "$OUT/result.json" --input "$CASE"

# 5. 解释台账里的某一条（参数/步骤/数据集/结果/缺口/句子）
python3 "$SKILL/scripts/methforge.py" explain --result "$OUT/result.json" --id P03

# 6. 安装是否完好（37 条不变量，7 组自生成 fixture + 6 条反例）
python3 "$SKILL/scripts/methforge.py" selftest --out /app/work/selftest
```

无需安装：读材料、抽参数、查冲突、算划分、写章节、校验，全部是 Python 3.8+ 标准库。
PDF 文字层由内置提取器读取（不依赖第三方库）。

退出码（agent 可直接分支）：`0` ok · `3` partial（读 `status_reasons`）·
`2` 无可读材料或运行失败 · `4` 校验未通过 · `5` 参数错误 · `1` 内部错误。

## 3. 产出什么

| 文件 | 内容 |
|---|---|
| `result.json` | **契约**：`case_id`、`status`、`status_reasons`、`input`、`deliverable`、`counts`、`numbers`、`uncertainty`、`changes`、`sources`、`artifacts`、`output_contract`（含 satisfied/missing/empty），以及 case 要求的每个字段各一个顶层键 |
| `methods.md` | 章节本体：§4 方法（总体流程/步骤/参数）、§5 实验（环境/数据/对照/流程/结果）、§6 复现清单、§7 限制、§8 待确认 |
| `tables.md` | 五张表的独立版本，便于单独贴进 Word/LaTeX |
| `claims.json` | 逐句台账：句子 → 证据定位 → 打印的数字 → 缺口引用 |
| `parameters.csv` / `.json` | 参数表：编号、参数、取值、单位、作用对象、来源；json 里还有每次出现与冲突 |
| `datasets.csv` / `.json` | 数据集表：名称、版本、规模、划分、划分方式、预处理、来源；json 里还有划分算术检查 |
| `steps.csv` / `.json` | 步骤表：输入、操作、输出、判据、抽取方式（explicit/phase/command/inferred） |
| `baselines.csv` / `results.json` | 结果与对照：取值、重复次数、来源、可比性判定 |
| `setup.json` / `checklist.csv` | 环境、依赖、种子、命令、预算与 10 项复现清单 |
| `gaps.csv` / `gaps.json` / `open_questions.md` | 缺口与追问：what / where / why / 需要补什么 |
| `verification.json` / `.md` | `verify` 写入，不是 `run` 的自述 |
| `report.md` | 给人看的自查备忘录：状态、四个问题的当前答案、失败检查、材料来源 |

`partial` 也是真实交付：正文、表、清单、缺口全都写出来，只是状态与原因如实写 `partial`。

## 4. 方法：四个问题怎么落地

### 写得全 — 六类要素逐项落表

* **步骤**从四处按可信度依次找：作者自己写的编号流程 → 运行日志的阶段标记（`[1/4] Preprocessing`）→ 驱动脚本的命令序列 → 由参数与结果推断的骨架。每一步必须有输入、操作、输出、判据；缺哪项就记哪项，并在正文里标明缺口编号。推断出来的步骤一定标 `inferred` 并进入待确认清单。
* **设置**分成训练/验证/测试三条线写，硬件、OS、Python、CUDA、框架版本、种子、重复次数、命令逐项落 `setup.json`。
* **参数**只写台账里的取值；没进台账的数值不写。
* **数据**表里必须有名称、版本、规模、划分；划分计数与比例的算术会被复核。
* **对照**必须有名称、数据集、指标、重复次数；"同预算"只在材料能证实时才写。
* **限制**每条都要有触发条件（当…/when…）与受影响的结论。

### 写得准 — 参数台账与冲突

同一个参数在多个来源出现时，按 `log(1) > config(2) > script(3) > notes(4) > draft(5) > code(6) > paper(7)` 取值，并且：

* 若取值不同，冲突写入 `uncertainty.conflicts`，正文必须写出两个值和两个来源（`V10` 检查）；
* 若取值超出该参数的合理范围（学习率 > 0.1、dropout ∉ (0,1]、`hidden_size % num_heads != 0` 等），标 `implausible` 并追问；
* 草稿里的句子若把某个参数写成与台账不同的值（例如配置 12 轮、草稿写 50 轮），该句**不被复用**，进入 `uncertainty.draft_sentences_rejected`，同时作为冲突追问作者。

### 做得着 — 复现清单 10 项

代码版本、运行环境、依赖版本、数据集名称与版本、划分方式与随机性、随机种子、训练命令、评测命令、重复次数与统计量、评价指标定义。
每项要么给出 `文件:行号`，要么标 `missing` 并进 `open_questions.md`。`blocking` 项缺失时 `status` 不可能是 `ok`。

### 说得住 — 限制与缺口

限制只从材料里的具体事实推出（单数据集、单卡、最大长度截断、基线为文献值、同预算未证实、测试集参与选择、参数冲突、优化器未记录……），每条给"当……时"的触发条件。
缺口必须四件事齐全：缺什么、在哪找过、为什么重要、需要补什么。`blocking`（读者无法复跑）与 `advisory`（可跑但更弱）分开计。

## 5. 输入处理

`--input` 接受目录、`case.json`、或单个材料文件。

材料格式：`.yaml/.yml/.json/.toml/.ini/.cfg/.env`（配置）、`.log/.out/.err`（日志）、
`.py/.ipynb`（代码）、`.sh/.bash/.ps1`（驱动脚本）、`.csv/.tsv/.jsonl`（结果与数据表）、
`.md/.txt/.rst/.tex/.docx`（草稿与笔记）、`.pdf`（论文或报告）、`.xlsx`。

`case.json` 的字段解析：`case_id`、`output_contract.fields`、`language`、
材料字段（`inputs`/`materials`/`files`/`sources`/`records`/`configs`/`logs`/`code`/
`draft`/`paper`/`notes`…，值为字符串、列表或嵌套对象）、内联正文（非指令字段）。

两条硬规则：

1. **声明了但找不到的材料是具名缺口**：`status` 降级、缺口里写清路径，绝不用旁边的文件顶替；
2. **指令字段不是材料**：`task`/`instructions`/`prompt`/`output_contract` 一律不当作正文来源；
   `task.md`、`case.json` 在任何代码路径下都不被当作材料。只有 case 完全没有声明材料时才扫描目录，
   且仍然排除这些文件名。

`output_contract.fields` 逐字处理：每个字段名路由到真实产物并写成 `result.json` 顶层键；
路由不到就写 `null` 并进 `missing`，绝不用"看起来像答案的散文"填充。

## 6. 模型层（可选）

规则层单独就能产出完整交付物。模型（或作者）改写正文之后，必须再跑一次：

```bash
python3 "$SKILL/scripts/methforge.py" check --input "$CASE" --dir "$OUT"
```

`check` 从磁盘重读 `methods.md` 与 `claims.json`，跑同一套不变量。改写可以让句子更好读，
但不能悄悄改数字：任何未被声明的数字（`V05`）、任何与句子不符的声明（`V06`）、
任何对不上的来源行（`V08`/`V09`）都会让对应句子失败。

## 7. 诚实的边界

* **参数抽取是词法的**：只认家族词表里的参数名（学习率、批大小、轮数、dropout、hidden size…）。
  领域外的参数会进 `uncertainty`（`parameters.unknown_config_keys`）而不是被猜成某个家族。
* **步骤推断是骨架级的**：没有作者写的流程时，只能给"预处理→训练→选择→评测"的骨架，
  并且一定标 `inferred`；真实流程里的数据清洗、后处理等环节可能缺失。
* **划分算术只做算术**：计数之和、比例之和、比例与计数是否自洽；数据泄漏只检查材料里写明的
  选择/早停路径，检查不到的不猜。
* **"同预算"只在有证据时写**：材料里出现"同等预算/相同训练预算/由我们复现"或基线行自带预算证据，
  才允许写同预算比较，否则正文明确写"无法断言同预算"。
* **PDF 需要文字层**：扫描件读不出内容，会记为 `material_unreadable`。
* **只支持中英文**：其他语言能读（编码容错）但模板与词表是中/英。
* **不生成图片**：交付物是文字章节与表格；图由作者另行提供。

## 8. 维护

```bash
python3 scripts/methforge.py selftest           # 37 项，7 组 fixture + 6 条反例，约 6 秒
python3 scripts/methforge.py selftest --verbose # 逐条打印
python3 scripts/methforge.py run --input examples/minimal/case.json --out /tmp/ex
```

`reference/DESIGN.md` 说明每个模块为什么存在、边界在哪；`reference/METHOD.md` 是写作方法
（什么样的步骤/参数/数据/对照/限制才算合格）；`reference/OUTPUT_SCHEMA.md` 逐字段说明
`result.json`、`claims.json`、各 CSV；`reference/TROUBLESHOOTING.md` 列失败现象与修法；
`reference/VALIDATION.md` 是可复现的验证记录（自测 + 在真实材料上的运行）。

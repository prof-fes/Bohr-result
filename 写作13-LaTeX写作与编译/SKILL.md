---
name: texwright
description: Repair, write, compile and audit LaTeX manuscripts with file-and-line root causes and reproducible build evidence. Use when a task asks to fix a .tex project that fails to compile, to localise "Undefined control sequence" / "Runaway argument" / "Missing $ inserted" / "File .sty not found" to a file and line, to migrate a draft into a journal, conference or thesis template, to compose an editable main.tex from Markdown, CSV or .bib materials, to check equations, table widths, cross-references and bibliography numbering, or to deliver a compile report with change records and package, engine and pass information. The skill runs a static preflight before the engine starts, compiles for real, folds cascading errors into root causes, repairs only what it can prove, and writes result.json with case_id, status, evidence, gaps and reproduction commands. Do not use it to fabricate a PDF when no TeX engine exists, to invent figure content or author names, or to rewrite prose that has no LaTeX deliverable.
---

# texwright

LaTeX 交付失分的地方几乎从来不是"不会写 `\section`"，而是四种**看起来成功、实际不可交付**的结果：

| 失败 | 看起来是什么 | texwright 做什么 |
|---|---|---|
| **编译得通** —— 停在第一条错误 | 只报了第一个 `! LaTeX Error`，改完再跑又冒一条；十遍后还在原地 | 先做**静态预检**（不启动 TeX 就能算出的错误，带 `file:line` 一次列全），再解析**整份** `.log`，把 `Emergency stop`、`no output PDF` 这类级联症状折成**根因**，每个根因只改一次 |
| **改得对** —— 修好这里、改坏那里 | 为消掉 `Overfull \hbox` 把整张表 `\resizebox` 缩小；补错宏包；删掉 `\ref` 消警告 | 只做**机械可判定**的修复，每次改动记 before/after、风险与置信度；会掩盖问题的手法（缩放掩盖超宽、删引用、合并单元格）不做，改为报告 |
| **交得可用** —— 交的是 PDF 或片段 | 把编译出的 PDF、截图，或一段贴不回去的代码当成果 | 交付 `main.tex` + 子文件 + `.bib` + 模板文件；`C02` 比对**交付源码与被编译源码的 sha256**，改了没重编会被抓出来 |
| **复现得了** —— 换台机器就编不过 | 没说发行版、宏包版本、编译命令、遍数 | `result.json.build` 记录引擎、发行版、完整命令、每遍 rc/耗时/页数、日志里的宏包版本、PDF 哈希；`reproduce` 给出可直接复制的命令 |

整个设计只守一条：**声称"编译通过"就必须有被编译源码的哈希、真实 `.log` 与 PDF 页数三样对得上；对不上的部分写成缺口。**

---

## 1. 什么时候用，什么时候不用

用在这些任务上：

| 任务形态 | 调用 |
|---|---|
| "这份 `.tex` 编译不过，修好并交回可编译源码" | `build`（repair 模式）：预检 → 编译 → 根因 → 修复 → 重编 → 复核 |
| "把这篇稿子排进这个模板" | `build`：模板 `.cls/.sty` 在子目录里也能找到；缺的必填项插入 ASCII TODO 并列为待确认 |
| "把这些材料写成 LaTeX 论文/章节" | `build`（compose 模式）：Markdown/CSV/`.bib` → `main.tex`，每个块带 `% src: 文件:行` |
| "先告诉我哪里错了，别改" | `inspect`：只做静态预检，输出 `LFxxx` 条目 |
| "这个环境装没装 TeX / 能用哪个引擎" | `probe` |
| "编译过了，帮我复核交付物" | `verify`：从磁盘重读，逐条核对 `result.json` 的声称 |

**不要**用在这些情况，并直接说明原因：

* 环境里**没有 TeX 引擎**且任务要求"交出编译后的 PDF" —— 本 Skill 交付可编辑 `.tex` + 静态核验 + 缺口，把"没有 PDF"写进 `status_reasons`，**不会**用占位 PDF 冒充排版结果；
* 要**生成图片内容**（曲线、示意图）—— 缺图只做带标注的占位并记缺口，不编造数据；
* 只是问一个 LaTeX 用法问题（"`\caption` 放哪"）—— 直接回答，不必跑流水线；
* 只要求润色/翻译且**不要求 LaTeX 产物** —— 用对应的写作 Skill。

## 2. 快速开始

```bash
SKILL=/skills/weekly-skill        # 评测方安装 Skill 的位置（$SKILL 必须指向它）
CASE=/input/case.json             # 可能是 case.json、目录，或单个 .tex
OUT=/app/output                   # 交付物
WORK=/app/work                    # 编译副本，不污染输入

# 0. 这台机器能排版吗（引擎、工具、发行版）
python3 "$SKILL/scripts/texwright.py" probe

# 1. 这个 case 要什么、哪里错（不写任何文件）
python3 "$SKILL/scripts/texwright.py" inspect --input "$CASE"

# 2. 主线：修复或写作 → 编译 → 诊断 → 修复 → 复核 → 交付
python3 "$SKILL/scripts/texwright.py" build --input "$CASE" --out "$OUT" --work "$WORK"

# 3. 从磁盘重读并审计，不信 build 的自述
python3 "$SKILL/scripts/texwright.py" verify --result "$OUT/result.json"

# 4. 自测与基准（可选，用于确认这套代码在目标机器上仍成立）
python3 "$SKILL/scripts/texwright.py" selftest --out "$WORK/selftest"
python3 "$SKILL/scripts/texwright.py" bench    --out "$WORK/bench"
```

无需安装：读材料、静态预检、日志解析、修复、编译驱动、校验全部是 **Python 3.8+ 标准库**。
TeX 引擎是外部依赖，用 `probe` 探测；找不到时按第 7 节降级。

退出码（agent 可直接分支）：`0` ok · `3` partial（读 `status_reasons`）· `2` failed · `4` 校验/自测未通过 · `5` 用法错误 · `1` 内部错误。

## 3. 产出什么

| 文件 | 内容 |
|---|---|
| `result.json` | **契约**：`case_id`、`status`、`status_reasons`、`mode`、`deliverable`、`artifacts`、`build`、`diagnosis`、`changes`、`checks`、`sources`、`gaps`、`uncertainty`、`reproduce`、`output_contract`，以及 case 要求的每个字段各一个顶层键 |
| `main.tex`（或原主文件） | 交付源码：与输入同结构，子文件/`.bib`/`.cls/.sty` 一并带上 |
| `main.pdf` | 只在**真的编译成功**时存在 |
| `compile_report.md` | 给人看的报告：状态、构建、根因表、改动表、检查表、缺口、复现命令 |
| `errors.csv` | 三阶段证据：`static` / `tex`（失败轮）/ `tex-final` |
| `fixes.csv` | 每处改动：动作、位置、风险、置信度、原因、before/after |
| `checks.csv` | `C01–C14` 机器检查 |
| `gaps.csv` / `sources.csv` | 缺口与来源映射（compose 模式每块一行） |
| `changes_diff.txt` | 对源文件的实际改动（unified diff） |
| `build.log` / `build_stdout.txt` | 真实编译证据（产物，不是提交资源） |

`partial` 也是真实交付：源码、诊断、检查、缺口全部写出来，只是状态与原因如实写 `partial`。

## 4. 方法：四个问题怎么落地

### 编译得通 —— 先算，再编，再按根因改

1. **静态预检（不启动 TeX）**：花括号配平、环境配对、`$` 奇偶、文本模式 `_`/`^`、`tabular` 列数与单元格数、重复 `\label`、悬空 `\ref`、缺图/缺子文件、模板必填项、宏包加载顺序、CJK 字形、浮动体缺 `\caption`。每条带 `file:line`；`verbatim` 与 `\%` 不会误报。
2. **编译**：按工程特征选引擎（`fontspec`/`ctex`/`unicode-math` 走 XeLaTeX/LuaLaTeX，其余 pdfLaTeX），在 `work/build` 的**副本**上跑，`max_print_line=1000` 防日志折行，`-file-line-error` 拿 `file:line`；有 `latexmk` 时交给它处理 BibTeX 与重跑。
3. **解析整份日志**：错误、警告、Overfull、BibTeX、`.aux` 标签/引用、宏包版本；`file:line` 与经典 `! ... l.N` 两种格式都认，同一错误不重复计数。
4. **根因归并**：`Emergency stop` / `Fatal error` / `no output PDF` 永远不是原因，挂到触发它的错误上；同类别同文件折叠成一条，并列出级联条目 —— 这就是"不停在第一条错误上"。
5. **确定性修复**：缺文件先找（工程子目录里的 `.sty/.cls` 复制到主文件旁）、再换同义宏包（`subfigure`→`subcaption`…）、仍不行报"需要安装"并记缺口。花括号补在**真正没闭合的那一行**，不是文件尾（补在文件尾能过编译但会吞掉后面正文）。
6. **收敛**：同一签名只修一次（改错不会死循环），`rc=0` 且日志不再要求重跑才停。

### 改得对 —— 改动有据，风险分级

* 结构事实（花括号、环境、`\label` 重复）置信度 `high`，允许自动改；
* 猜测（未定义命令属于哪个宏包）只在能唯一确定提供者时补包，否则报告；
* 会掩盖问题的做法（`\resizebox` 缩表、`\small` 硬塞、删 `\ref`、合并单元格）**不做**，写进报告让作者决定；
* `C02` 要求交付 `.tex` 与被编译 `.tex` 哈希一致；`verify` 从磁盘复核，改完没重编会被抓出来。

### 交得可用 —— 源码而不是 PDF

交付物是 `main.tex` + 子文件 + `.bib` + 模板；`build/` 只放证据（`.log`、stdout）。`C01` 查交付的是完整文档，`C02` 查交付的是被编译的那份，`C14` 查 `result.json` 列的每个文件都在。

### 复现得了 —— 版本、命令、遍数

`build` 记引擎、引擎路径、完整命令、每遍 rc/耗时/页数/日志字节数、日志 `Package:` 行的宏包版本、发行版、PDF sha256；`reproduce` 记可复制的命令与关键环境变量（`max_print_line` 等）。`skipped` 的检查一定写原因，不伪装成 `pass`。

## 5. 输入从哪来、契约字段怎么填

* 读 `/input/case.json`（任意形状：`inputs`/`materials`/`files` 都认），相对路径按 case 目录解析；**声明了但不存在**的材料进 `gaps`，不静默跳过。
* 主文件判定：先找含 `\documentclass` 的文件，再按 `main.tex`/`paper.tex`… 优先，最后取最短者；多个候选时把理由写进 `gaps`。
* 没有 `.tex` 但有材料 → compose：Markdown 标题→`\section`，CSV→booktabs 表，`.bib`→`\bibliography`，每块前写 `% src: 文件:行`，并写 `sources.csv`。
* `output_contract.fields` 逐个按**别名表**路由到真实产物；路由不到的写 `null` 并列入 `output_contract.missing`，附一句为什么 —— 不用"像答案的散文"填。

## 6. 异常与降级（必须如实）

| 情况 | 行为 |
|---|---|
| 没有 TeX 引擎 | `status: partial`，`status_reasons` 明说"没有引擎，只做静态核验"，仍交付 `.tex` 与检查，**不生成假 PDF** |
| 缺宏包且换不了 | 记 `gaps`（含 `tlmgr install X` 建议），状态不为 `ok` |
| 缺文档类 | 先找工程内 `.cls`；仍不行报告并记缺口，不擅自换成 `article` 掩盖版式差异 |
| 缺字体 / `fontspec` 报错 | 记录字体名与失败行，建议 XeLaTeX/LuaLaTeX；不伪造字体 |
| 缺图片 | 生成**带标注的占位 PDF/PNG**（`missing figure: xxx`）并记缺口，绝不假装是原图 |
| 编译超时 | 每遍默认 180 s，超时记 `timeout`，保留已有日志与诊断 |
| 材料为空 / 只有 `case.json`+`task.md` | compose 只产出可编译骨架，把"没有可写材料"写成缺口，`status: partial` |
| 源文件只读 | 构建在副本上进行；输入目录只读也能跑 |
| 列数不匹配 / 语义错误 | 只报告，不自动删单元格或改数值 |

## 7. 自测与基准（本机真实运行）

```bash
python3 "$SKILL/scripts/texwright.py" selftest --out /tmp/tw-selftest   # 45 条不变量
python3 "$SKILL/scripts/texwright.py" bench    --out /tmp/tw-bench      # 10 个故障工程 + 朴素基线对照
```

`selftest` 覆盖扫描器（括号/环境/数学态/表格/标签/中文）、日志解析（两种格式/级联/Overfull/宏包版本/aux）、修复原语（补包/补括号/换包/字符映射/占位图）、端到端（可修复工程收敛、不可修复表格降级、干净工程零改动、材料写作、无引擎降级、契约路由、两次运行一致、verify 正反例）。

`bench` 的 10 个用例各代表一类真实故障；同一输入再跑"朴素基线"（只跑一遍引擎、读第一条错误就停）：

| | texwright | 朴素基线 |
|---|---|---|
| 成功编译（10 例） | **8** | 3 |
| 预期状态命中 | **10/10** | — |

失败的两例是**故意不可自动修**的（表格列数冲突需要作者决定、CJK 文本需要 Unicode 引擎），Skill 给 `partial` + 根因，而不是硬改。真实数字与命令见 `reference/VALIDATION.md`。

## 8. 限制（写清楚，别让下一个人踩）

* 只能修**机械可判定**的错误；语义错误（公式与正文不一致、数值与原文不符）只报告不改写。
* 花括号修复按"未闭合的左括号"补；若作者本意是删右括号，会改错方向 —— 补完必须重编复核，`changes_diff.txt` 里能看见。
* 表格宽度是**估计**，不是真实测量；估计超宽只报 `warn`。
* compose 不做学术写作推理：它把材料结构化成 LaTeX，不判断"这句话该不该写"。
* 宏包等价替换表只覆盖常见几项；不在表里的缺包一律报"需要安装"。
* 没有 TeX 引擎时编译路径不会被"假装跑过"；`selftest` 的端到端引擎用例在无引擎机器上明确 skip。
* PDF 页数优先读 PDF 结构，读不到时退回日志的 `Output written`；两处都拿不到就写 `null`，不猜。

## 9. 版本与来源

* 版本 **2.0.0**；纯标准库，无第三方依赖；Python 3.8+。
* 设计来源：本 Skill 的规则来自 TeX 日志与 `.aux` 的公开格式，以及本机 TeX Live 2026 上的真实故障复现；没有引用任何未公开的评分细则。
* 最近一次本机验证：TeX Live 2026（TinyTeX），`selftest 45/45`，`bench 10/10 预期命中`；平台评分是另一回事，本文件不声称任何平台分数。

---
name: latexforge
description: Write, repair and compile LaTeX manuscripts so the delivered .tex actually builds under the case's template and the reason for every change is on record. Runs in two modes - repair (a project with .tex files - preflight every predictable TeX error with file and line before the engine starts, then compile, parse the whole log, group cascading errors into root causes, apply deterministic repairs, recompile, and stop when the log converges) and compose (facts, Markdown, CSV or .bib - emit an editable main.tex with booktabs tables, real bibliography and a `% src` file-and-line comment on every block). Verifies afterwards from disk - cross-references resolve in the .aux, citation keys exist in the .bib, numbered equations and \eqref agree, tabular rows match their column spec, tables fit the text block, template required fields are present, and the delivered .tex is byte-identical to the one that was compiled. Records the engine, distribution, package and font versions, the exact command and the number of passes so the build can be repeated elsewhere; a missing package, missing class, missing font, missing figure or missing engine becomes a named gap instead of a silent success. Use when a task asks to write / draft / compose / compile / build / fix / 编译 / 修复 / 排版 / 改写 LaTeX, .tex, .bib, Beamer or template sources; to produce a manuscript that must compile under a journal, conference, thesis or arXiv template; to localise "! LaTeX Error", "Undefined control sequence", "Runaway argument", "Missing $ inserted", "File .sty not found" to file and line; to migrate an existing draft into a template; or to deliver a compile report with change records. Do NOT use it to typeset a PDF by hand, to fabricate a compiled artifact when no TeX engine exists, to invent figure content or author names, or to translate/polish prose without a LaTeX deliverable.
---

# latexforge

LaTeX 任务失分的地方几乎从来不是"不会写 `\section`"，而是四种看着像成功、实际不可交付的结果：

| 失败 | 看起来是什么 | 这个 Skill 做什么 |
|---|---|---|
| **编译得通 — 停在第一条错误** | 只报了第一个 `! LaTeX Error`，改完再跑又冒出一条；十遍之后还在原地 | 先静态预检（不启动 TeX 就能算出来的错误带 `file:line` 列全），再解析整份 `.log`，把级联错误折成**根因**，按根因改一次、重编一次 |
| **改得对 — 修好了但改坏了别处** | 为了消掉 `Overfull \hbox` 把整张表 `\resizebox` 缩小；补了宏包却打乱加载顺序 | 每处改动都有 before/after 与置信度；高风险改动（缩字掩盖溢出）不做，改为报告；改完从磁盘重读再复核 |
| **交得可用 — 交的是 PDF 或片段** | 把编译出来的 PDF 或一段贴不回去的代码当成果 | 交付 `main.tex` + 子文件 + `.bib`；`checks` 要求交付的 `.tex` 与被编译的 `.tex` 哈希一致 |
| **复现得了 — 换台机器就编不过** | 没说 TeX 发行版、宏包版本、编译命令、遍数 | 记录引擎/发行版/宏包版本/字体/命令/遍数；`\listfiles` 取真实版本号；无引擎时如实说，而不是伪造产物 |

整个设计只守一条：**声称"编译通过"就必须有被编译源码的哈希、真实 `.log` 与 PDF 页数三样对得上；对不上的部分写成缺口。**

---

## 1. 什么时候用，什么时候不用

用在这些任务上：

| 任务形态 | 得到什么 |
|---|---|
| "这份 `.tex` 编译不过，修好" | `run`：静态预检 → 编译 → 根因 → 修复 → 重编，交回可编译源码 + `compile_report.md` + `changes.diff` |
| "把这篇稿子排进这个模板" | `repair` 模式；模板 `.cls/.sty` 在子目录里也能找到（`locate_package`），缺的必填项插入 TODO 占位并列为待确认 |
| "把这些材料写成 LaTeX 论文/章节" | `compose` 模式：Markdown/CSV/`.bib` → `main.tex`，三线表、真文献表、每块带 `% src: 文件` 溯源 |
| "告诉我哪里错了，先别改" | `analyze`：只做静态预检，输出 `LF2xx` 条目（含行号与根因） |
| "这个包到底装没装 / 用哪个引擎" | `probe`：引擎、`kpsewhich`、发行版、Python 版本 |
| "编译通过了，帮我复核" | `verify`：从磁盘重读产物，逐条核对 `result.json` 的声称（V01–V09） |

**不要**用在这些情况，并直接说明原因：

* 任务只是**润色/翻译/写引言**且不要求 LaTeX 产物 —— 用 `paper-polish` / `paper-bilingual-translator` / `paper-intro`；
* 环境里**没有 TeX 引擎**且任务要求"交出编译后的 PDF" —— 本 Skill 会交付可编辑 `.tex` + 静态核验 + 缺口，把"没有 PDF"写进 `status_reasons`，**不会**用占位 PDF 冒充排版结果；
* 要**生成图片内容**（曲线、示意图）—— 缺图只做带标注的占位并记缺口，不编造数据绘图；
* 只是问一个 LaTeX 用法问题（"`\caption` 怎么放"）—— 直接回答，不必跑流水线。

## 2. 快速开始

```bash
SKILL=/skills/weekly-skill        # 评测方安装 Skill 的位置（$SKILL 必须指向它）
CASE=/input/case.json             # harness 的输入：case.json、目录或单个 .tex
OUT=/app/output                   # 交付物目录
WORK=/app/work                    # 编译副本，不污染输入

# 0. 这台机器能排版吗
python3 "$SKILL/scripts/latexforge.py" probe

# 1. 这个 case 要什么、材料够不够（不写任何文件）
python3 "$SKILL/scripts/latexforge.py" contract --input "$CASE"

# 2. 只做静态预检（不启动 TeX），看能提前算出多少错误
python3 "$SKILL/scripts/latexforge.py" analyze --input "$CASE" --out "$WORK/analysis"

# 3. 主线：修复 → 编译 → 诊断 → 修复 → 复核 → 交付
python3 "$SKILL/scripts/latexforge.py" run --input "$CASE" --out "$OUT" --work "$WORK"

# 4. 从磁盘重读并审计，不信 run 的自述
python3 "$SKILL/scripts/latexforge.py" verify --result "$OUT/result.json"

# 5. 解释某一条（LF2xx 静态条目 / LF1xx TeX 错误 / 第 n 处改动 / C0x 检查）
python3 "$SKILL/scripts/latexforge.py" explain --result "$OUT/result.json" --id LF201
```

无需安装：读材料、静态预检、日志解析、修复、编译驱动、校验全部是 **Python 3.8+ 标准库**。
TeX 引擎是外部依赖，用 `probe` 探测；找不到时按第 7 节降级。

退出码（agent 可直接分支）：`0` ok · `3` partial（读 `status_reasons`）·
`2` failed / 没有可编译源码 · `4` 校验或检查未通过 · `5` 参数错误 · `1` 内部错误。

## 3. 产出什么

| 文件 | 内容 |
|---|---|
| `result.json` | **契约**：`case_id`、`status`、`status_reasons`、`mode`、`deliverable`、`artifacts`、`build`、`diagnosis`、`changes`、`checks`、`sources`、`gaps`、`uncertainty`、`toolchain`、`reproduce`、`output_contract`（含 satisfied/missing），以及 case 要求的每个字段各一个顶层键 |
| `main.tex`（或原主文件） | 交付源码：与输入同结构，子文件/`.bib`/`.cls` 一并带上 |
| `main.pdf` | 只在**真的编译成功**时存在 |
| `compile_report.md` | 给人看的报告：状态、根因表、检查表、改动表、缺口、复现命令 |
| `errors.csv` | 三阶段证据：`static`（预检）/ `tex`（首轮真实日志）/ `tex-final`（最终日志） |
| `fixes.csv` | 每处改动：动作、位置、置信度、原因、before/after |
| `checks.csv` | C01–C10 机器检查结果 |
| `gaps.csv` / `sources.csv` | 缺口与追问；compose 模式下每个块的来源 |
| `changes.diff` | 对源文件的实际改动（unified diff） |
| `build_compile.log` / `build_stdout.txt` / `main.aux` | 真实编译证据 |

`partial` 也是真实交付：源码、诊断、检查、缺口全部写出来，只是状态与原因如实写 `partial`。

## 4. 方法：四个问题怎么落地

### 编译得通 — 先算，再编，再按根因改

1. **静态预检（不启动 TeX）**：花括号配平、环境配对、`$` 奇偶、文本模式 `_`/`^`、`tabular` 外的 `&`、
   重复 `\label`、悬空 `\ref`、缺图/缺子文件、表格列数与 `&` 数不符、模板必填项、宏包加载顺序、
   非 ASCII 字形、浮动体缺 `\caption` —— 每条给 `file:line` 与一句根因。`verbatim` 与 `\%` 不会被误报。
2. **编译**：`latexmk`/`pdflatex`/`xelatex`/`lualatex`/`tectonic` 按工程特征选（`fontspec`/`ctex` 走 Unicode 引擎），
   在 `work/build` 的**副本**上跑，`max_print_line=1000` 避免日志折行，`-file-line-error` 拿 `file:line`。
3. **解析整份日志**：错误、警告、Overfull、BibTeX、`.aux` 标签/引用、`\listfiles` 版本号。
   `file:line` 前缀与经典 `! ... l.N` 两种格式都认；同一错误不会被计两次。
4. **根因归并**：`Emergency stop` / `no output PDF` 永远不是原因，归到触发它的那条；
   同文件同类别、或相邻 3 行内的错误折叠成一条根因，并列出级联错误 —— 这就是"不停在第一条错误上"。
5. **确定性修复**：缺文件先找（工程子目录里的 `.sty`/`.cls` 复制到主目录）、再换同义宏包
   （`subfigure`→`subcaption`…）、仍不行就报"需要安装"并记缺口。花括号修在**它真正没闭合的那一行**，
   不是补在文件尾。字符映射只对 pdfLaTeX 做；模板必填项只插 ASCII 占位，绝不编造作者名。
6. **收敛**：每轮重新扫描被改过的树，同一签名只改一次（改错不会死循环），`rc=0` 且日志不再要求 rerun 就停。

### 改得对 — 改动有据，风险分级

* 结构事实（花括号、环境、`\label` 重复）置信度 `high`，允许自动改；
* 猜测（未定义命令属于哪个宏包）置信度 `medium`，只有能手算到提供者才改，否则报告；
* 会掩盖问题的做法（`\resizebox` 缩表、`\small` 硬塞、删掉 `\ref`）**不做**，写进报告让作者决定；
* `verify` 与 `C09` 要求交付 `.tex` 与被编译 `.tex` 哈希一致 —— 改了没重编会被抓出来。

### 交得可用 — 源码而不是 PDF

交付物是 `main.tex` + 子文件 + `.bib` + 模板文件；`build/` 只放证据（`.log`、stdout、`.aux`）。
`C01–C10` 里 `C09` 专门查"交付的是不是被编译的那份"，`C10` 查"每条结论有没有证据"。

### 复现得了 — 版本、命令、遍数

`result.json.build` 记引擎、引擎路径、完整命令、每遍返回码/耗时/页数/日志字节数、
日志里 `Package: <名> <日期> <版本>` 行得到的宏包版本、`.log` 里读到的发行版与 TeX 版本、PDF sha256；
`result.json.reproduce` 记可复制的命令与关键环境变量（`max_print_line` 等）。
`skipped` 的检查一定写原因，不会伪装成 `pass`。

## 5. 输入从哪来、契约字段怎么填

* 读 `/input/case.json`（任意形状：`inputs`/`materials`/`files` 都认），把相对路径解析到 case 目录；
  **声明了但不存在**的材料进 `gaps`，不静默跳过。
* 主文件判定：先找含 `\documentclass` 的文件，再按 `main.tex`/`paper.tex`… 优先，最后取最大者；
  多个候选时把判定理由写进 `gaps`。
* 没有 `.tex` 但有材料 → `compose`：Markdown 标题→`\section`，CSV→booktabs 表，`.bib`→`\bibliography`，
  每块前写 `% src: 文件`，并写 `sources.csv`。
* `output_contract.fields` 逐个按**别名表**路由到真实产物；路由不到的写 `null` 并列入
  `output_contract.missing`，附一句为什么 —— 不用"像答案的散文"填。

## 6. 异常与降级（必须如实）

| 情况 | 行为 |
|---|---|
| 没有 TeX 引擎 | `status: partial`，`status_reasons` 明说"没有引擎，只做了静态核验"，仍交付 `.tex` 与检查，**不生成假 PDF** |
| 缺宏包且换不了 | 记 `gaps`（含 `tlmgr install X` 建议），状态不为 `ok` |
| 缺文档类 | 先找工程内的 `.cls`；再不行降级 `article` 并把版式差异写成缺口 |
| 缺字体 / `fontspec` 报错 | 切换到 xelatex/lualatex；仍失败则记录字体名与失败行 |
| 缺图片 | 生成**带标注的占位 PDF/PNG**（`missing figure: xxx`）并记缺口，绝不假装是原图 |
| 编译超时 | 每遍默认 180 s，超时记 `timeout`，保留已有日志与诊断 |
| 材料为空 / 只有 `case.json`+`task.md` | `compose` 只产出可编译骨架并把"没有可写材料"写成缺口，`status: partial` |
| `.tex` 写保护 | 构建在副本上进行；输入目录只读也能跑 |

## 7. 限制（写清楚，别让下一个人踩）

* 只能修**机械可判定**的错误；语义错误（公式与正文不一致、数值与原文不符）只报告不改写。
* 花括号修复按"最后一个未闭合的左括号"补；如果作者本来是想删右括号，会改错方向 —— 所以补完后必须重编复核，`changes.diff` 里能看见。
* 表格宽度是**估计**（按列数与最长单元格估算，再用日志里的 `Overfull \hbox` 交叉验证），不是真实测量；估计超宽只报 `warn`。
* `compose` 不做学术写作推理：它把材料结构化成 LaTeX，不替你判断"这句话该不该写"。
* 宏包等价替换表只覆盖常见几项；不在表里的缺包一律报"需要安装"。
* 没有 TeX 引擎时，编译路径不会被"假装跑过"；`selftest` 里的编译闭环用的是协议替身（`mocktex.py`），它复刻日志格式但不排版。
* PDF 页数用结构解析（`/Type /Page`、`/Count`）核对，遇到对象流压缩的 PDF 会退化为"不核对"而不是猜。

## 8. 自测与基准

```bash
python3 "$SKILL/scripts/latexforge.py" selftest --out "$WORK/selftest"   # 34 条不变量
python3 "$SKILL/scripts/latexforge.py" bench    --out "$WORK/bench"      # 8 个坏工程，按失败类别
```

`selftest` 覆盖静态规则、日志解析（两种格式/级联/Overfull/BibTeX/aux）、修复原语（补宏包/找文件/换宏包/补括号/字符映射/占位 PDF/删选项）、
端到端（坏工程修复后编译、干净工程零改动、列数超限 → `C05` fail、缺包 → 缺口、材料 → compose、无引擎 → partial、契约路由、两次运行一致、verify 正反例）。
`bench` 的 8 个用例各代表一类真实故障，报告里给"应当出现什么"与"实际出现什么"。
真实的测量结果见 `reference/VALIDATION.md`（含"本机无 TeX，编译闭环用协议替身"的说明）。

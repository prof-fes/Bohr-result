# 方法说明：四个问题怎么变成可执行的判据

题面的四个问题（编译得通 / 改得对 / 交得可用 / 复现得了）在这里各对应一组机械判据，
以及一组"不满足时怎么记录"的约定。

## 1. 编译得通

| 判据 | 实现 | 失败时 |
|---|---|---|
| 能选到引擎 | `engine.probe/choose_engine`：`latexmk`→`pdflatex`→`xelatex`→`lualatex`→`tectonic`；`fontspec`/`ctex` 工程改走 Unicode 引擎 | `status: partial`，理由写明"没有引擎" |
| 编译命令正确 | 在 `work/build` 的副本里跑；`-interaction=nonstopmode -file-line-error -recorder`；`max_print_line=1000` 保证日志不被折行 | 命令写进 `build.command` 供复现 |
| 多遍收敛 | 每遍解析日志；`rc=0` 且无 `Rerun` 且无未解析引用即停；上限 `max_passes`（默认 4） | 把"仍有 rerun"写进 `C08`（`warn`） |
| 报错能定位到文件行号 | 解析 `file:line:` 前缀与经典 `l.N`；未标行号的错误按"当前文件"归属 | 无法定位的条目 `line: 0`，并在 `evidence` 里保留原日志片段 |
| 不停在第一条错误 | 静态预检全量列出；日志全量解析；`summarize_errors` 归并根因并保留级联 | 根因表 + 级联计数写进报告 |

**"不是停在第一条错误上"的具体含义**：一次运行至少给出三类信息 ——
静态预检的全部条目、TeX 日志的全部错误（含级联）、每条错误的根因分类与建议动作。

## 2. 改得对

四个子问题各有一条判据：

* **公式符号与编号**：`C04` 用 `.aux` 里的 `\newlabel` 核对 `\eqref` 目标；
  静态层统计编号公式环境数与 `\eqref` 数量，不匹配时给 `LF220` 级别的提示。
* **表格数值与列宽**：`C05` 核对每行 `&` 数与列格式声明；`C06` 估算表宽与版心
  （按 `\textwidth` 基准表：article 10/11/12pt = 345/360/390pt，IEEEtran 516pt 等），
  并用日志里的 `Overfull \hbox` 交叉验证 —— **估计超宽只报 warn，日志超宽才判 fail**。
* **交叉引用与参考文献**：`C02` 核对 `\ref`→`.aux` 标签；`C03` 核对 `\cite`→`.bib`/`.bbl` 键；
  `LF209/LF210/LF140` 在编译前就能发现一半。
* **版式与模板必填项**：`C07` 按文档类查必填项（article/report/ctexart/revtex/acmart/IEEEtran/elsarticle…），
  缺失时插 ASCII TODO 占位并记缺口，**不编造内容**。

改动本身的可核验性：

* 每处改动记 `action / file / line / confidence / reason / before / after / applied`；
* `changes.diff` 是 unified diff，可 `git apply` 反向回滚；
* `C09` 要求交付的 `.tex` 与被编译的 `.tex` 哈希一致 —— 改了没重编会被抓出来。

## 3. 交得可用

* 交付物是源码：`main.tex` + 子文件 + `.bib` + 模板文件，保持相对结构（`paper/main.tex` 仍是 `paper/main.tex`）。
* `build/` 只放证据（`.log`、stdout、`.aux`），不混进交付源码。
* `C10` 要求每条结论有证据：finding 带 `file:line`，fix 带 before/after。
* `verify` 会重扫交付源码，因此"改完之后的状态"是它检查的对象，而不是"运行过程中的状态"。

## 4. 复现得了

记录项（`result.json.build` / `.toolchain` / `.reproduce`）：

| 项 | 来源 |
|---|---|
| 引擎与路径 | `engine.probe()` |
| TeX 版本与发行版 | 日志首行 `This is pdfTeX, Version ... (TeX Live 2023)` |
| 宏包版本 | 从日志的 `Package: name date version` 行读取；`--listfiles` 可额外在**构建副本**插入 `\listfiles`（默认关闭，交付源码不被改动） |
| 字体 | 日志 `Font ... not loadable` / `Font shape ... undefined` 与 `.fls` 记录的文件清单 |
| 编译命令 | `build.command`（argv 数组，不是拼好的字符串） |
| 遍数 | `build.passes` 每遍的返回码、耗时、页数、日志字节数 |
| 环境变量 | `max_print_line=1000`、`SOURCE_DATE_EPOCH`、`TEXMFVAR` 指向可写缓存 |
| 产物指纹 | `build.pdf_sha256`、`C09` 的源码 sha256 |

`SOURCE_DATE_EPOCH` + `FORCE_SOURCE_DATE` 让 PDF 里的时间戳固定，便于比较两次构建是否一致。

## 5. 不做什么（边界）

| 不做 | 原因 |
|---|---|
| 自动包 `$...$` 修 `Missing $` | 数学边界无法机械判定，包错会把正文变成公式 |
| 自动合并/拆分表格单元格 | 会改变语义；只报告列数不匹配 |
| 删掉 `\ref`/`\cite` 消警告 | 让日志干净、内容变错 |
| `\resizebox`/`\small` 掩盖超宽 | 题目明确说"避免溢出裁切和靠缩放掩盖" |
| 编造作者/标题/摘要 | 占位 + 缺口，交作者确认 |
| 无引擎时生成 PDF | 会让人以为排版成功 |
| 改写学术论断 | 只搬运材料里的句子，并标 `% src:` |

## 6. 与基础 Agent 的差别在哪

基础 Agent 也能跑 `pdflatex` 然后读第一条错误。本 Skill 多出的是：

1. **编译前的错误清单**（LF2xx）—— 不跑 TeX 就有 file:line 与根因；
2. **根因归并** —— 30 条症状收敛成 1 条原因，避免 zig-zag 修复；
3. **修复分级** —— 只自动做可证明的改动，其余写成带证据的待确认项；
4. **闭合复核** —— 改完必须重编，`C09`/`verify` 抓住"改了没重编"和"报告与产物不一致"；
5. **缺口有名字** —— 缺包/缺字体/缺图/缺字段各有一条带处置建议的记录，而不是一句"编译失败"。

这五条都可以被独立复核：`selftest` 33 条不变量 + `bench` 8 个坏工程 + `verify` 的 V01–V09。

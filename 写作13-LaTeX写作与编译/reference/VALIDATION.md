# 验证记录（真实运行，非评测成绩）

本文件只记录**本机真实跑出来的数字**，以及哪一段是测试替身。
评测镜像里的运行结果由平台记录，本文件不代替它。

## 0. 环境

| 项 | 值 |
|---|---|
| OS | Windows 10/11（本机） |
| Python | 3.13.5 |
| TeX 引擎 | **无** —— `probe` 在 PATH 与 `C:\texlive\*\bin\windows`、MiKTeX 常见目录、`/usr/local/texlive/*/bin/*` 都没找到 |
| 因此 | 编译闭环用 `mocktex.py`（协议替身）验证；真实 TeX 路径在评测镜像中首次执行 |

**为什么可以接受**：`mocktex.py` 复刻的是 pdflatex 的**可观察协议**（命令行、`.log` 版式、
`file:line` 前缀、`l.N` 上下文、`.aux` 写入、返回码、多遍 rerun 请求），所以它验证的是
"日志解析 → 根因 → 修复 → 重编 → 复核"这条链路的正确性。它**不**验证 TeX 语义（排版、断行、字体），
这一点在 `SKILL.md` §7、`README.md` 和 `reference/DESIGN.md` §6 都写明了。

## 1. 不变量自测

```
python3 scripts/latexforge.py selftest --out work/selftest
selftest: 34/34 invariants passed
```

覆盖范围（每条都是可失败的断言，不是快照）：

| 组 | 条数 | 断言样例 |
|---|---|---|
| 静态预检 | 6 | 坏工程必须同时报出 `LF201/LF207/LF212/LF218`；干净工程 0 个 error；verbatim 与 `\%` 不得误报；文本模式 `x_1` 必须是 `LF205`；4 单元格 3 列必须是 `LF214`；片段不得被要求补 `\title` |
| 日志解析 | 7 | `-file-line-error` 拿到 `line=42` 与 `undefined_cs`；经典 `! … l.N` 拿 `LF101`；2 条错误（含 `Emergency stop`）归并成 1 条根因；`Overfull 14.5pt`；7 页与 2 个宏包版本；`.blg` 缺条目；`.aux` 标签/引用 |
| 修复原语 | 7 | 宏包插到 `\begin{document}` 之前；子目录 `.sty` 复制到主目录；`subfigure→subcaption`；括号补在该行；`µ→$\mu$`；占位 PDF 是合法单页 PDF；`drop_option` 只删目标选项 |
| 端到端 | 9 | 坏工程修复后编译且**输入目录哈希不变**；干净工程 0 改动；列数超限 → `C05` fail + `partial`；缺包 → 缺口而非假成功；材料 → `main.tex`（含 `\section`/`tabular`/`% src:`）；无引擎 → `partial` 且理由含"引擎"；契约路由 4 条 + 未知字段为 `null`；两次运行状态/改动数/检查完全一致；`verify` 正例过、删掉 PDF 必须失败 |
| 其它 | 5 | 8 个产物与 14 个 result 键齐全；真实引擎冒烟（本机跳过）；28 条错误签名都是合法正则；7 条真实 TeX 消息归到正确类别 |

## 2. 基准（8 个坏工程，每类一种故障）

```
python3 scripts/latexforge.py bench --out work/bench --mock-engine <mocktex.py>
7/8 cases compiled, 9/9 expectations met
```

| case | 故障类别 | 状态 | 编译 | 自动修复 | 失败检查 |
|---|---|---|---|---|---|
| 01 | 模板适配：`.sty` 在自己工程的 `styles/` 下 | ok | 是 | `locate_package` | — |
| 02 | 缺宏包（环境里没有，也无可替代） | partial | 否 | — | C01 |
| 03 | 花括号未闭合（`Runaway argument?`） | ok | 是 | `balance_braces` | — |
| 04 | 命令未定义（`\toprule` 但没加载 booktabs） | ok | 是 | `add_package` | — |
| 05 | 图片缺失 | ok | 是 | `placeholder_graphic` | — |
| 06 | 非 ASCII 字符在 pdfLaTeX 下无字形 | ok | 是 | `map_unicode` ×2 | — |
| 07 | 表格行 4 列、列格式 3 列 | partial | 是 | — | C05 |
| 08 | `\ref` 与 `\cite` 指向不存在的东西 | partial | 是 | — | C02, C03 |

**9/9 期望全部满足**（每个 case 声明"必须出现什么"，报告里逐条核对，不比对预存答案）。
02/07/08 是**故意**不判 `ok` 的三个：一个装不上宏包、两个只能报告不能自动改 ——
如果它们被判成 `ok`，那才是缺陷。

## 3. 最小示例的完整运行

```
python3 scripts/latexforge.py analyze --input examples/minimal --out work/ex_analysis
```

```
main:      main.tex     class: article     packages: 4
findings:  3 (error 2, warning 1)
  LF201 main.tex:16  花括号不配平：文件结束时深度为 +1
  LF218 main.tex:45  源文件含非 ASCII 字符 'µ'（U+00B5）
  LF212 main.tex:50  \includegraphics{figures/loss-curve.png} 的图片不存在
```

```
python3 scripts/latexforge.py run --input examples/minimal --out .../example_output
status: ok    mode: repair    engine: pdflatex   passes: 2   pages: 3
checks: {"pass": 10, "fail": 0, "warn": 0, "skip": 0}
fixes:  4 applied of 4 recorded
```

4 处改动（`example_output/fixes.csv`）：

| # | 动作 | 位置 | 改动 |
|---|---|---|---|
| 1 | `balance_braces` | `main.tex:16` | `\textbf{the result stable.` → `\textbf{the result stable.}`（补在该行，不是文件尾） |
| 2 | `map_unicode` | `main.tex:45` | `µ` → `$\mu$` |
| 3 | `placeholder_graphic` | `main.tex:50` | 缺图 → 生成带标注的占位图，同时记 gap |
| 4 | `locate_package` | `main.tex:6` | `styles/shortcuts.sty` → 复制到主目录（TeX 搜索路径找不到） |

编译前预检 3 条 + 首轮日志 1 条（`LF101 File 'shortcuts.sty' not found`）全部得到处置，
第 2 遍即收敛（`C08 pass`）。

```
python3 scripts/latexforge.py verify --result .../example_output/result.json
verdict: pass   (V01–V09 全过)
```

> 随包提交的 `examples/minimal/example_output/` 是这次运行的精简版：
> Skill 资源只收 UTF-8 文本文件，所以 `main.pdf`、`figures/loss-curve.png`（占位图）、
> `main.aux`、`run.log`、`verification.json` 被删除。因此**不要对随包目录跑 verify**
> （它要求声明的 PDF 真的存在）；请对自己的 `run` 输出跑。原因写在
> `examples/minimal/example_output/README.md`。

## 4. 诚实性证据

* 交付的 `main.tex`（1495 B）与被编译的副本 sha256 一致（`C09`）；
* `main.pdf` 3 页，`V04` 从 PDF 结构数出 3 页（不是读报告）；
* `changes.diff` 4 个 hunk，可反向回滚；
* `gaps.csv` 1 行：图片缺失 → "作者提供原图"；
* `toolchain.engines.pdflatex = "mocktex (test double)"` —— 用替身时**结果里写明**，不冒充真实引擎；
* 输入目录在运行前后按文件哈希比对完全一致（`e2e` 用例断言）。

## 5. 本机没验证到的部分（评测镜像里才会跑到）

| 项 | 为什么本机验证不了 | 落地时的保护 |
|---|---|---|
| 真实 pdflatex/xelatex 的日志格式细节 | 没有引擎 | 两种日志格式都解析、去重、`max_print_line=1000` 防折行；`probe` 先确认引擎存在 |
| 真实 `Overfull \hbox` 与表宽判断 | 同上 | `C06` 只在日志确实报 overfull 时判 fail，估算只给 warn |
| 字体缺失的处置 | 同上 | `Font ... not loadable` → 切 xelatex/lualatex，仍失败则记字体名与行号 |
| `latexmk`/`tectonic` 的行为 | 同上 | 参数只用文档化的最小集；`latexmk` 不传 `-halt-on-error`，BibTeX 交给它自己调度 |
| TeX Live 与 MiKTeX 的路径差异 | 同上 | `probe` 搜三类路径；找不到就如实降级 |

## 6. 复现方法

```bash
# 1) 不变量
python3 scripts/latexforge.py selftest --out /tmp/selftest

# 2) 基准（有 TeX 的机器上不带 --mock-engine，就是真实编译）
python3 scripts/latexforge.py bench --out /tmp/bench [--mock-engine scripts/latexlib/mocktex.py]

# 3) 最小示例
python3 scripts/latexforge.py analyze --input examples/minimal --out /tmp/analysis
python3 scripts/latexforge.py run --input examples/minimal --out /tmp/out --work /tmp/work
python3 scripts/latexforge.py verify --result /tmp/out/result.json
```

在装了 TeX 的机器上，第 2、3 步会走真实引擎；此时 `result.json.build.engine` 是
`pdflatex`/`xelatex`/`latexmk` 之一，`toolchain.mock_engine` 不存在。

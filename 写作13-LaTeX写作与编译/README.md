# latexforge

**让 Agent 交回来的 LaTeX 真的能编译，并且说得清每一处改动的理由。**

一个可以被 Agent 直接调用的 Skill：读 `/input/case.json` 与材料，写或修 LaTeX 源码，编译、诊断、修复、复核，把可编辑的 `.tex`、编译证据和一份可复核的 `result.json` 一起交到 `/app/output`。

## 为什么需要它

用 Agent 做 LaTeX 任务，失败几乎总是同几种：

1. 报错只看到第一条，改一条冒一条，十轮之后还在第一条附近；
2. 为了消掉 `Overfull \hbox` 把表缩小，问题被掩盖而不是解决；
3. 交付的是 PDF 或一段贴不回工程的片段；
4. 换台机器编不过 —— 没人记 TeX 发行版、宏包版本、编译命令和遍数。

本 Skill 对这四条各有一条机械判据（见 `SKILL.md` §4 与 `reference/METHOD.md`）。

## 安装与依赖

* Python **3.8+**，只用标准库；不需要 `pip install`。
* TeX 引擎是**外部依赖**，运行时探测：`latexmk` / `pdflatex` / `xelatex` / `lualatex` / `tectonic`，
  并会搜索 TeX Live 与 MiKTeX 的常见安装位置（`C:\texlive\*\bin\windows`、
  `/usr/local/texlive/*/bin/*` 等）。
* 可选：`bibtex` / `biber`（参考文献）、`kpsewhich`（宏包可用性）。
* 放置位置：评测方安装到 `/skills/weekly-skill`；本地可放在任意目录，用 `$SKILL` 指向它。

```bash
python3 "$SKILL/scripts/latexforge.py" probe     # 有没有引擎、版本、发行版
```

## 目录

```
SKILL.md                     # 触发条件、接口、方法、异常、限制
README.md                    # 本文件
scripts/
  latexforge.py              # CLI：probe/contract/analyze/run/build/check/verify/explain/selftest/bench
  latexlib/
    texscan.py               # 容错扫描器：注释、verbatim、括号深度、数学态、标签/引用/表格
    catalog.py               # 知识库：错误签名、宏包↔命令、加载顺序、Unicode 映射、模板必填项
    static.py                # 静态预检 LF2xx（不启动 TeX）
    logparse.py              # .log/.blg/.aux 解析 + 根因归并
    repair.py                # 修复计划与打补丁（含占位 PDF/PNG 生成器）
    engine.py                # 引擎探测与编译驱动（多遍、BibTeX、超时、收敛）
    checks.py                # C01–C10 机器检查
    compose.py               # 材料 → main.tex（Markdown/CSV/.bib）
    caseio.py                # case.json 归一化与材料发现
    report.py                # result.json + 报告 + CSV 证据
    pipeline.py              # 编排：预检 → 编译 → 根因 → 修复 → 复核
    verify.py                # 独立审计 V01–V09（重读磁盘，不信 run）
    selftest.py              # 34 条不变量
    bench.py                 # 8 个坏工程基准
    mocktex.py               # 测试替身：复刻 TeX 日志协议（selftest/bench 用，不参与生产）
reference/                   # 设计、方法、契约、错误目录、排错、验证、清单
examples/minimal/            # 最小调用示例（输入 + 调用方式 + 标明为示例的输出）
```

## 30 秒试用

```bash
SKILL=$PWD
SKILL="$SKILL" OUT=/tmp/out WORK=/tmp/work bash "$SKILL/examples/minimal/run.sh"
python3 "$SKILL/scripts/latexforge.py" verify --result /tmp/out/result.json
```

示例案例里放了四类真实缺陷（工程自带 `.sty` 在子目录、`\textbf{` 未闭合、`µ` 在 pdfLaTeX 下无字形、图片缺失），
`run` 会逐条定位并修复，`compile_report.md` 里能看到改动与理由。
示例的 `.tex` / `.sty` 由 `run.sh` 在运行时写成（原因见 `examples/minimal/README.md`）。

## 维护

* 新增一条错误签名：改 `latexlib/catalog.py` 的 `ERROR_CATALOG`，在 `reference/ERRORS.md` 补一行，
  在 `selftest.py` 的 `t_catalog_matches` 加一个样例 —— 三处一起改，`selftest` 会守住格式。
* 新增一种修复：在 `repair.py` 写 `_apply_one` 分支 + 计划生成，并把置信度写清楚；
  `selftest` 的修复原语用例必须覆盖"改完真的变好了"。
* 改动编译器选项：`engine.py` 的 `_command` 是唯一出口，保持 `max_print_line=1000` 与 `-file-line-error`，
  否则日志解析会退化。
* 版本记录：`scripts/latexlib/__init__.py` 的 `__version__` 与 `pipeline.SKILL_VERSION` 同步；
  本版 `1.0.0`。

## 限制

见 `SKILL.md` §7 与 `reference/TROUBLESHOOTING.md`。最短版本：
只修机械可判定的错误；表格宽度是估计值；`compose` 不做学术判断；
没有 TeX 引擎时**不会**生成假 PDF（`status: partial` 并说明原因）。

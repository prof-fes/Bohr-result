# 最小调用示例

一个"编译不过"的稿件 + 一份工程自带的宏包 + 一个 `.bib`，用来说明接口与完整流程。
输入是一个真实的案例目录：`case.json`、`task.md`、`refs.bib` 在本目录，
`main.tex` 与 `styles/shortcuts.sty` 由 `run.sh` 在运行时写到 `$WORK/demo-case/`。

> 为什么 `.tex` / `.sty` 不直接放在包里：平台的 Skill 资源预检拒绝白名单外的文件类型，
> 且**每轮只报一个**（2026-11 实测先拒 `.log`、再拒 `.diff`）。只保留
> `.md/.py/.json/.sh/.txt/.csv/.bib` 这些已实测通过的扩展名，LaTeX 源码在 `run.sh` 里以
> heredoc 形式给出——内容与直接放 `.tex` 完全一致。

## 这个案例里埋了四处真实缺陷

| # | 缺陷 | 论文里长什么样 | 工具应给出的判断 |
|---|---|---|---|
| 1 | 工程自带的 `.sty` 在 `styles/` 子目录 | `\usepackage{shortcuts}`，文件确实存在但 TeX 搜不到 | `LF101 File 'shortcuts.sty' not found` → `locate_package` 把文件复制到主目录 |
| 2 | `\textbf{` 没闭合 | `... we consider \textbf{the result stable.` | `LF201` 报第 16 行；修复补在**那一行**行尾，不是文件尾 |
| 3 | `µ` 在 pdfLaTeX 下无字形 | `The gap ... is 3.5 µm wide` | `LF218` / `LF131` → `map_unicode` 换成 `$\mu$` |
| 4 | 图片文件缺失 | `\includegraphics{figures/loss-curve.png}` | `LF212` → 生成带标注的占位图，同时记 gap（不假装是原图） |

前两处在静态预检（不启动 TeX）就能看到，第三处编译前也能看到，第四处编译时才报。
这正是"先算一遍、再编一遍"的意义：四次里三次不用等 TeX。

## 调用方式

```bash
SKILL=/skills/weekly-skill        # 评测方安装 Skill 的位置
OUT=/app/output
WORK=/app/work
bash run.sh
```

`run.sh` 依次执行 `probe → contract → analyze → run → verify`，并在 `$OUT` 写交付物。

## 示意输出

`example_output/` 是这条命令在**本机**跑出来的真实产物（精简版）：

* `compile_report.md` —— 状态 `ok`、2 遍收敛、`C01`–`C10` 全 pass、4 处改动、1 条缺口；
* `checks.csv` / `errors.csv` / `fixes.csv` / `gaps.csv` —— 机器可读证据；
* `changes_diff.txt` —— 4 个 hunk 的 unified diff（`.txt` 后缀是平台格式限制，内容就是 diff）；
* `main_tex.txt` —— 交付源码本身（同上，`.txt` 后缀）；
* `result.json` —— 契约：9 个 `output_contract.fields` 全部路由成功。

⚠️ 本机没有任何 TeX 引擎，那份输出是测试替身 `mocktex.py` 跑出来的，**不是排版结果**；
`example_output/README.md` 逐条说明了哪一段是替身、为什么 PDF 与日志不在包里。

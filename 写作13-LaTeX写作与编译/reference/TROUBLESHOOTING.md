# 排错手册

按症状查。每条给"看到什么 → 判断 → 动作"。

## A. 引擎与环境

| 症状 | 判断 | 动作 |
|---|---|---|
| `probe` 显示没有引擎 | 环境里确实没有 TeX | `status: partial` 是**正确结果**；把 `build_tex` 的路径或 `tlmgr`/`apt install texlive-latex-extra` 写进报告，不要伪造 PDF |
| `probe` 有 `pdflatex` 但找不到 `kpsewhich` | 只是宏包可用性查不了 | 不影响编译；`add_package` 会先试再复编 |
| `no_tex_engine` 但明明装了 | 装在非标准路径 | `latexforge run --engine /full/path/to/pdflatex`，或把目录加进 `--tex-dirs` 等价逻辑（`probe` 已搜 `C:\texlive\*\bin\windows`、`/usr/local/texlive/*/bin/*`） |
| `exec_failed: Permission denied` | 二进制不可执行 / 沙箱限制 | 换 `--engine`；或把工作目录换到可写位置 |
| 编译超时 | 大文档或宏包递归 | `--timeout 300 --max-passes 2`；日志里 `TeX capacity exceeded` 说明是递归而不是慢 |

## B. 编译错误

| 症状 | 判断 | 动作 |
|---|---|---|
| `File 'X.sty' not found` | 宏包没装，或工程自带但在子目录 | 本 Skill 先找工程里同名 `.sty` 复制到主目录，再试同义宏包（`subfigure`→`subcaption`）；都不行记缺口并给 `tlmgr install X` |
| `File 'X.cls' not found` | 模板类文件缺失 | 同上找 `.cls`；仍不行降级 `article`（记为缺口：版式会变） |
| `Undefined control sequence` 指向某个宏 | 提供它的宏包没加载 / 拼错 | `catalog.macro_provider` 命中则加载该宏包；`\R` 这类常见别名用 `\providecommand` 补；都不行报缺口 |
| `Runaway argument?` | 某个命令的参数没闭合，TeX 吞到文件尾 | 静态预检的 `LF201` 会给出**未闭合左括号的行号**；修复补在该行行尾（不是文件尾） |
| `Missing $ inserted` | 文本模式出现 `_`/`^`/数学符号 | `LF205` 在编译前就能列出位置；`\includegraphics{a_b.png}` 也是这种错，改成 `a\_b.png` 或换文件名 |
| `Extra alignment tab has been changed to \cr` | 某行 `&` 多于列格式声明 | `LF214`/`C05` 给出具体行；**不要**擅自删列，报告并让作者决定 |
| `Option clash for package X` | 同一宏包两套选项 | `merge_options` 合并成一次加载（取并集） |
| `Unknown option 'X'` | 文档类不认识该选项 | `drop_option` 只删这个选项，其它保留 |
| `! LaTeX Error: Environment X undefined` | 提供该环境的宏包没加载 | `ENV_PROVIDERS` 命中则加载（`tabularx`/`longtable`/`algorithm`…） |
| `Unicode character … not set up for use with LaTeX` | pdfLaTeX 无该字形 | `map_unicode` 换成等价 LaTeX（`µ`→`$\mu$`，`—`→`---`…）；CJK 文本则改用 xelatex + ctex |
| `Font … not loadable` | 字体缺失或引擎不支持 | 有 `fontspec`/`\setmainfont` 就切 xelatex/lualatex；否则报字体名与行号 |
| BibTeX: `I couldn't open database file` | `.bib` 路径错 | 检查 `\bibliography{...}` 与文件位置；本 Skill 在 `.aux` 有 `\bibdata` 时自动跑 bibtex/biber |
| 多遍之后仍有 `Rerun to get cross-references` | 引用未收敛 | `C08` 会报 `warn`；检查是否有 `\ref` 指向不存在的标签（`LF210`） |

## C. 结果与状态

| 症状 | 判断 | 动作 |
|---|---|---|
| `status: partial` 但 PDF 有 | 有检查失败或静态 error 未消 | 看 `check_summary.fail` 与 `checks.csv` 的 `fail` 行 |
| `status: ok` 但作者说"引用没解析" | 检查覆盖不到语义 | `C02` 只保证 `.aux` 里有该标签；内容对不对是作者的事 |
| `verify` 失败 | 报告与产物不一致 | 逐条看 `verification.json` 的 `lines`；`V04` 页数不符通常是 PDF 被替换，`V06` 是改了没留 diff |
| `C09` 失败 | 交付的 `.tex` 与被编译的不是同一份 | 不要手改 `out/main.tex`；改 `work/build` 里的再重跑 `run` |
| `gaps.csv` 里全是 TODO 占位 | 模板必填项材料里没有 | 正常：这本来就是作者要补的；不要把它们写得像真内容 |

## D. 输入形态

| 症状 | 判断 | 动作 |
|---|---|---|
| `mode: compose` 但本该是 repair | 材料里没有含 `\documentclass` 的 `.tex` | 确认 `.tex` 是否在子目录；`contract` 会列出发现的 `.tex` 与主文件判定理由 |
| 主文件判定错 | 多个文件都含 `\documentclass` | `gaps` 里有判定理由；用 `--input <具体文件>` 指定 |
| 声明的材料找不到 | `case.json` 写的路径相对了别的目录 | `gaps` 里有缺失路径；`contract` 会列 `missing_declared` |
| 中文文档报一堆 Unicode | 用了 pdfLaTeX | 用 `ctexart` 或 `\usepackage{ctex}`/`xeCJK`，本 Skill 会自动选 xelatex/lualatex |

## E. 测试与自测

| 症状 | 判断 | 动作 |
|---|---|---|
| `selftest` 某条 FAIL | 那条不变量被破坏 | 失败信息里有期望与实际；先看是不是刚改的模块 |
| `bench` 期望没满足 | 某类故障没被识别 | 看 `benchmark.md` 的 Expectations 表，对应 `catalog`/`static` 的规则 |
| `bench` 的 `engine` 是 `pdflatex` 但没装 TeX | 用了测试替身 | `--mock-engine` 的路径；这是预期行为，`toolchain.mock_engine` 会写出来 |
| 想用真实引擎跑 bench | 机器上装了 TeX | `latexforge bench --out DIR`（不要带 `--mock-engine`） |

## F. 已知陷阱（踩过的）

1. **补括号补在文件尾**：能过编译但吞内容。现在补在未闭合那一行，并避开行尾注释。
2. **占位文本带 `%`**：`\title{% TODO ...}` 会把右花括号注释掉，下一遍变成 `Runaway argument`。所有注入片段禁止 `%`。
3. **占位文本带中文**：pdfLaTeX 直接 `inputenc` 报错。所有注入片段只允许 ASCII。
4. **不要为了拿版本号去改作者的源码**：`\listfiles` 只作为 `--listfiles` 选项插入构建副本，默认不改；交付源码与作者文件一致，`C09` 的哈希比对才有意义。
5. **`TEXINPUTS` 递归搜索**：模板把 `.sty` 放在子目录时必需；否则 `File not found` 明明文件就在工程里。
6. **`pdflatex` 必须在主文件所在目录跑**：`paper/main.tex` 从 build 根跑会找不到文件，`\input` 也会错。
7. **日志折行**：不设 `max_print_line=1000`，错误信息会被 79 列切断，解析出来是半句。
8. **`-file-line-error` 与经典格式重复计数**：同一条错误会以 `file:line:` 和 `! ...` 出现两次，解析器必须去重。

# 错误目录（错误签名 → 根因 → 修复策略）

本文件是 `scripts/latexlib/catalog.py` 里 `ERROR_CATALOG` 的人读版本。改表时两边一起改，
`selftest` 会校验每条签名都是合法正则、且已知 TeX 消息归到正确类别。

## 1. TeX 日志错误（LF1xx）

来自真实 `.log`/`.blg`，用 `-file-line-error` 的 `file:line:` 前缀或经典 `! ... l.N` 两种格式识别。

| id | 类别 | 级别 | 根因 | 修复动作 |
|---|---|---|---|---|
| `LF101` | `missing_package` | error | 宏包未安装，或宏包名拼错（大小写敏感） | locate_package |
| `LF102` | `missing_class` | error | 文档类文件不在搜索路径；模板目录通常需要与本文件同级 | locate_package → fallback_class |
| `LF103` | `missing_file` | error | `\input`/`\include`/`\includegraphics` 引用的文件不存在或路径写错 | placeholder_or_drop |
| `LF110` | `undefined_cs` | error | 命令未定义：漏加载宏包、拼错命令名、或该命令只在数学模式可用 | add_package / provide_macro |
| `LF111` | `math_mode` | error | 文本模式用了数学符号（`_` `^` 或 `\alpha` 等），TeX 自动补 `$` 后位置错位 | 报告（不做危险的自动包 `$`） |
| `LF112` | `math_mode` | error | 上下标/分式的参数没有成组，或数学环境里少了花括号 | 报告 + 行号 |
| `LF113` | `brace` | error | 右花括号多余：常见于手写表格/公式后多写一个 `}` | 报告 + 行号 |
| `LF114` | `brace` | error | 某个命令的参数没有闭合，TeX 一路吞到文件尾 —— 真正的错误在报告行之前 | balance_braces（补在**未闭合那一行**） |
| `LF115` | `env` | error | 环境未定义：提供该环境的宏包没加载（如 `tabularx`/`longtable`/`algorithm`） | add_package |
| `LF116` | `env` | error | 环境不配对：`\begin` 与 `\end` 名字不一致，或内层环境漏闭合 | 报告 + 两个行号 |
| `LF117` | `package_option` | error | 同一宏包被用两套选项加载；后一次被拒 | merge_options |
| `LF118` | `package_option` | error | 文档类/宏包不认识该选项（常见于把 beamer 选项写进 article） | drop_option |
| `LF119` | `float` | error | 浮动体位置说明符不合法；`H` 需要 `float` 宏包 | add_package{float} |
| `LF120` | `tabular` | error | 某一行 `&` 的数量超过列格式声明的列数 | 报告 + 行号（不擅自合并单元格） |
| `LF121` | `tabular` | error | 在 `tabular` 之外用了 `&`，或表格行在错误的层级 | 报告 + 行号 |
| `LF130` | `font` | error | 字体缺失或该字号无字形；pdfLaTeX 无法用系统 TTF/OTF | 切引擎（xelatex/lualatex） |
| `LF131` | `unicode` | error | pdfLaTeX 的字体编码里没有这个字符 | map_unicode |
| `LF132` | `unicode` | error | `inputenc` 无法为该字符找到声明 | map_unicode |
| `LF140` | `citation` | warning | 正文引用了 `.bib` 里没有的键，或 bibtex 尚未跑 | 跑 BibTeX / 报缺口 |
| `LF141` | `reference` | warning | `\ref` 指向不存在的 `\label`，或需要再编译一遍 | 多跑一遍 / 报缺口 |
| `LF142` | `bibliography` | error | 参考文献数据库/样式缺失或路径错误 | 报告 + 缺口 |
| `LF143` | `bibliography` | warning | 交叉引用尚未收敛，需要再编译一遍 | 多跑一遍 |
| `LF150` | `capacity` | error | 宏递归、内存或输入缓冲溢出；常由递归定义或超长行引发 | 报告 |
| `LF151` | `emergency` | error | TeX 无法继续；真正的根因通常在它之前的第一条错误 | 归并（不是独立根因） |
| `LF152` | `permission` | error | 输出目录不可写（只读输入目录、或文件被占用） | 改输出目录 |
| `LF153` | `shell` | error | 宏包需要 `-shell-escape`（minted/pygments 等） | 加 `-shell-escape` |
| `LF160` | `class_option` | error | 文档类不认识该选项 | drop_option |
| `LF161` | `include` | error | 导言区命令写进了正文，或缺少 `\begin{document}` | move_to_preamble |

## 2. 静态预检条目（LF2xx）

不启动 TeX 就能算出来，所以能在**第一遍编译之前**报出，并且一定带 `file:line`。

| id | 检查 | 为什么值得单独做 |
|---|---|---|
| `LF201` | 花括号不配平（文件结束深度 ≠ 0） | `Runaway argument` 的真实位置；补在错误行而不是文件尾 |
| `LF202` | 缺 `\begin{document}` / `\end{document}` | 会让 TeX 读到文件尾 |
| `LF203` | `\begin`/`\end` 不配对、环境未闭合 | 报出两个行号，定位比 TeX 更准 |
| `LF204` | `$` 个数为奇数 | TeX 会把后文当数学读，错误信息离现场很远 |
| `LF205` | 文本模式出现 `_` / `^` | 经典 `Missing $ inserted`；`\includegraphics{a_b.png}` 也属于此类 |
| `LF206` | `&` 出现在 tabular/align 之外 | `Misplaced alignment tab character` |
| `LF207` | 未定义控制序列（预测） | 只在"内置表 + 本工程定义 + 已加载宏包"都查不到时报，置信度 medium |
| `LF208` | `\usepackage` 在 `\begin{document}` 之后 | 必错，且 TeX 报错位置指向正文 |
| `LF209` | `\label` 重复 | 所有 `\ref` 都会指向最后一次定义 |
| `LF210` | `\ref` 指向不存在的标签 | 多遍编译后仍是 `??` |
| `LF212` | `\includegraphics` 的图片不存在 | 编译在该行中断 |
| `LF213` | `\input`/`\include` 的子文件不存在 | 同上 |
| `LF214` | 表格某行单元格数 > 列格式声明 | `Extra alignment tab`；不擅自改表，只报告 |
| `LF215` | 模板必填项缺失（`\title`/`\author`/`\abstract`…） | 插入 ASCII TODO 占位 + 缺口，不编造内容 |
| `LF216` | 宏包加载顺序违反已知约束 | `hyperref`/`cleveref`/`xcolor`/`amsmath` 一类连锁问题 |
| `LF217` | 同一宏包被用不同选项重复加载 | 预判 `Option clash` |
| `LF218` | 非 ASCII 字符在无 Unicode 支撑时 | pdfLaTeX 缺字形；CJK + ctex/fontspec 不报，避免噪声 |
| `LF219` | 浮动体没有 `\caption` | 不进图表目录、不能被引用 |
| `LF220` | （保留）公式编号与 `\eqref` 对齐 | 由 `C04` 在编译后用 `.aux` 核对 |

## 3. 置信度与自动修复的边界

| 置信度 | 含义 | 允许自动改 |
|---|---|---|
| `high` | 结构事实，能证明（括号深度、标签重复、文件缺失） | 是 |
| `medium` | 有依据的推断（未定义命令属于哪个宏包、Unicode 映射） | 只有能手算到提供者/映射时才改 |
| `low` | 只能提示（`Runaway argument` 的确切位置、重复标签改名） | 否，写进报告 |

高风险动作**一律不做**：用 `\resizebox`/`\small` 掩盖超宽表、删除 `\ref` 让警告消失、
给不存在的图片编造图形、给缺作者填一个假名字。这些都会让"编译通过"变成假象。

## 4. 宏包等价替换表（`PACKAGE_SUBSTITUTES`）

只在"缺 `.sty` 且工程里没有该文件"时使用，替换是**改正文的 `\usepackage`** 且记为 `medium`：

| 缺失 | 替换为 | 说明 |
|---|---|---|
| `subfigure` | `subcaption` | 子图命令改由 subcaption 提供 |
| `subfig` | `subcaption` | subfig 已停止维护 |
| `epsfig` / `graphics` | `graphicx` | `\includegraphics` 覆盖其用法 |
| `times` | `mathptmx` | 已并入 psnfss |
| `ucs` | `inputenc` | utf8 输入用 inputenc 即可 |
| `fancyheadings` | `fancyhdr` | 旧包已由 fancyhdr 取代 |
| `a4` / `a4wide` | `geometry` | 页面尺寸用 geometry 设置 |
| `here` | `float` | `[H]` 需要 float |
| `caption2` | `caption` | caption2 是旧版 |

不在表里的缺包一律**报缺口**并给出 `tlmgr install X` / `mpm --install=X` 建议，不猜。

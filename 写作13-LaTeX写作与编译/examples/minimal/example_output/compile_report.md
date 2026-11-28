# Compile report — demo-broken-manuscript

| 项 | 值 |
|---|---|
| 状态 | `ok` |
| 模式 | `repair` |
| 主文件 | `main.tex` |
| 引擎 | `pdflatex` |
| 编译遍数 | 2 |
| 页数 | 3 |
| 硬错误 | 0 |
| 自动修复 | 4 |
| 检查 | pass 10 / warn 0 / fail 0 / skip 0 |

## 状态原因

* 编译通过，检查无失败项，证据齐全

## 机器检查

| id | 检查 | 结果 | 说明 |
|---|---|---|---|
| C01 | 编译通过 | ✅ pass | 引擎 pdflatex，2 遍，产出 3 页 |
| C02 | 交叉引用可解析 | ✅ pass | 2 个 \ref，2 个已解析，0 个源码里也没有标签 |
| C03 | 引用键可解析 | ✅ pass | 1 个引用键，1 个在文献库中，缺失 0 |
| C04 | 公式编号一致 | ✅ pass | 编号公式环境 2 个，\eqref 0 处，未解析 0 个 |
| C05 | 表格列数一致 | ✅ pass | 1 个表格，0 行超出列数 |
| C06 | 表格不超出版心 | ✅ pass | 文本宽约 345pt；0 个表格估计超宽，日志中 0 个 overfull hbox |
| C07 | 模板必填项 | ✅ pass | article 必填 2 项，缺 0 项（有 \maketitle） |
| C08 | 构建稳定（多遍收敛） | ✅ pass | 2 遍后收敛 |
| C09 | 交付源码 = 被编译源码 | ✅ pass | sha256 2c83b46dbf42 |
| C10 | 结论有证据 | ✅ pass | 每条 finding 带 file:line；每条 fix 带 patch 前后文本 |

## 改动记录

| # | 动作 | 位置 | 置信度 | 说明 |
|---|---|---|---|---|
| 1 | balance_braces | `main.tex:16` | high | 第 16 行有个花括号没闭合，已在行尾补上（不是补在文件尾） |
| 2 | map_unicode | `main.tex:45` | high | pdfLaTeX 字体编码无法排版这些字符，已换成等价 LaTeX 写法 |
| 3 | placeholder_graphic | `main.tex:50` | high | 图片缺失；生成带标注的占位图并记为 gap（不是原图） |
| 4 | locate_package | `main.tex:5` | high | 文件在工程子目录里，TeX 搜索路径找不到；已复制到主目录 |

## 材料缺口与待确认

* **图片缺失：figures/loss-curve.png** — 原文引用的图片不在材料里；已生成带标注的占位图（main.tex）

## 复现

```
D:\coding\玻尔挑战赛\challenges\product-arena-07-865de7e4\work\mocktex.cmd -interaction=nonstopmode -file-line-error -recorder -synctex=0 main.tex
```

环境：TeX Live 2023; pdflatex

> 本报告由 `latexforge` 自动生成；`checks.csv` 与 `errors.csv` 是机器可读的证据。

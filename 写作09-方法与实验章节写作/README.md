# paper-methods — 方法与实验章节写作 Skill

把散落的实验记录（配置、日志、驱动脚本、结果表、草稿）整理成一篇**每个数字都能指回某一行**的
"方法与实验"章节，并把材料缺口变成作者能直接回答的追问。

本仓库内容即平台提交材料（`/app/submission`）。评测方把 `SKILL.md` 所在目录安装到
`/skills/weekly-skill`，然后对每个固定案例运行官方 DeepSeek Harness；输入是 `/input/case.json`
与 `/input/task.md`，交付物写到 `/app/output`。

## 1. 目录

```
SKILL.md                     Skill 本体（frontmatter: name/description + 使用说明）
README.md                    本文件
GITHUB_URL.txt               公开仓库链接（对应本题目录）
scripts/methforge.py         命令行入口：probe/contract/analyze/run/check/verify/explain/selftest
scripts/methlib/             实现（纯标准库）
  caseio.py                  读 case、材料分类、行号定位
  values.py                  数字识别与"结构引用"判定
  params.py                  参数台账：抽取、优先级、冲突、合理性
  datasets.py                数据集表与划分算术
  setup.py                   硬件/软件/种子/命令/复现清单
  steps.py                   步骤：输入-操作-输出-判据
  results.py                 结果、基线、可比性、统计口径
  gaps.py                    缺口 → 作者追问
  draft.py                   章节写作（中/英、字数预算、草稿复用）
  verify.py                  28 条不变量（V01–V28），从磁盘复核
  pipeline.py                编排、产物、契约路由、状态判定
  selftest.py                37 项自测（7 组 fixture + 6 条反例）
  textutil.py, pdftext.py    编码容错 IO、句切分、PDF 文字层提取（vendored）
reference/                   设计、方法、输出 schema、排错、验证记录
examples/minimal/            最小调用示例（含标明为示例的输出）
```

## 2. 依赖与版本

* Python **3.8+**（3.13 上开发验证，3.8 语法兼容：无 walrus、无 `match`、无 `X | Y` 注解）
* **第三方依赖：无**。PDF/DOCX/XLSX 用标准库 `zipfile` + XML 与内置 PDF 提取器读取。
* 若机器上有 `pdftotext` / `mutool`，PDF 读取会自动升级使用（可选，不强制）。

## 3. 安装与调用

```bash
# 评测方安装位置
SKILL=/skills/weekly-skill
CASE=/input/case.json
OUT=/app/output

python3 "$SKILL/scripts/methforge.py" probe
python3 "$SKILL/scripts/methforge.py" contract --input "$CASE"
python3 "$SKILL/scripts/methforge.py" run --input "$CASE" --out "$OUT"
python3 "$SKILL/scripts/methforge.py" verify --result "$OUT/result.json" --input "$CASE"
python3 "$SKILL/scripts/methforge.py" selftest --out /app/work/selftest
```

命令全部用 `$SKILL` 绝对路径，评测时工作目录不是 Skill 目录也能跑。

## 4. 输入与输出

输入：`/input/case.json`（可含 `case_id`、`output_contract.fields`、`language`、材料声明、内联正文）
与 `/input/task.md`；材料可以是配置、日志、代码、脚本、结果表、草稿、PDF、DOCX、XLSX。

输出（`/app/output`）：`result.json` + `methods.md` + `tables.md` + `claims.json` +
`parameters.csv/json` + `datasets.csv/json` + `steps.csv/json` + `baselines.csv` +
`results.json` + `setup.json` + `checklist.csv` + `gaps.csv/json` + `open_questions.md` +
`report.md` + `verification.json/md`。

`result.json` 的 `status` 有三档：`ok`（无阻塞缺口）、`partial`（有阻塞缺口，内容仍完整写出）、
`failed`（没有可读材料或抽不出任何要素）。`result.json` 先写一份占位再写最终版，
所以即使中途异常也有结构化结果，绝不出现"崩溃且无输出"。

## 5. 最小示例

见 `examples/minimal/`：

```bash
python3 "$SKILL/scripts/methforge.py" run --input examples/minimal/case.json --out /tmp/ex
```

其中的 `example_output/` 是**示意输出**（由该玩具案例真实运行产生），不是任何正式案例的答案。

## 6. 版本与变更

* `1.0.0` — 首个完整版本：六类要素、参数台账与冲突、划分算术、可比性判定、28 条不变量、
  37 项自测。设计取舍见 `reference/DESIGN.md`，验证记录见 `reference/VALIDATION.md`。

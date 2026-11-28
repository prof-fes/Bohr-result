# 验证记录（VALIDATION）

本文件记录**真实运行**的结果，命令可逐条复现。这里没有"预计""应该"，
只有实际跑出来的数字；失败与局限照写。

环境：Windows 11 + Python 3.13.5（同时保持 3.8 语法兼容），纯标准库，无网络。
运行时间：整份自测约 6 秒；单案例（6 个材料）约 0.3 秒。

## 1. 自测

```bash
python3 "$SKILL/scripts/methforge.py" selftest --out /app/work/selftest
```

```
status: pass   37 / 37
```

覆盖 7 组自生成 fixture（clean / messy / missing / instructions-only / binary /
split-mismatch / no-budget）与 6 条反例：

| 检查 | 断言 |
|---|---|
| T01–T08 | clean 案例 `ok`、校验 `pass`、四类要素齐全、步骤全完整、契约字段全路由、无未声明数字、划分算术通过 |
| T09–T13 | messy 案例 `partial`、冲突写进正文、草稿里的错值（50 epochs vs 配置 12）被拒绝、英文案例用英文写、阻塞缺口都变成追问 |
| T14–T16 | 声明但缺失的文件成为具名缺口；指令文本**从未**被当作材料写进章节；不谎称成功 |
| T17–T19 | 只有指令时 `failed`，不写章节，但 `result.json` 一定存在 |
| T20–T21 | 不可读文件被报为缺口；划分计数不自洽被抓 |
| T22 | 正文插入 `0.1234` → `V05` 失败 |
| T23 | `claims.json` 里定位改成 `:9999` → `V08` 失败 |
| T23b | 参数表来源行改成 `:9999` → `V09` 失败 |
| T24 | 无预算证据却写"在同一预算下" → `V12` 失败 |
| T25 | 限制换成"由于时间有限，未来工作将……" → `V13` 失败 |
| T26 | 把 `partial` 改成 `ok` → `V02` 失败 |
| T27–T28 | 两次运行的 `methods.md` 与 `claims.json` 逐字节相同（确定性） |
| T29–T36 | 每句都有依据或缺口引用、数字索引非空、账本定位到真实行、`result.json` 契约/产物/不确定性/校验齐全 |

## 2. 三个中文/英文材料案例

| 案例 | 材料 | status | 校验 | 参数 | 步骤 | 数据集 | 结果 | 基线 | 缺口(阻塞) | 句数 | 复用 | 字数 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A `dev-a-hiformer` | yaml 配置 + 日志 + py + sh + 编号流程 + 结果表（6 文件） | **ok** | pass 28/29（1 skip：无推断步骤需标注） | 15 | 5/5 | 1 | 3 | 2 | 0 | 30 | 2 | 1050 |
| B `dev-b-messy` | yaml + 日志 + sh + 只有笔记（4 文件，无种子/无环境/无提交号） | **partial** | pass 28/29（1 skip） | 11 | 2/2 | 1 | 1 | 0 | 14 (8) | 45 | 2 | 821 |
| C `attention.pdf` | 单篇论文 PDF（arXiv 1706.03762，15 页，39,225 字符） | **partial** | pass 22/29（7 skip） | 2 | 0 | 0 | 0 | 0 | 14 (10) | 25 | 0 | 321 |

案例 B 的关键行为（真实输出）：

* 冲突 2 条并写进正文：学习率 `0.0002`（`logs/run_2025-04-11.log:1`）对 `3e-4`
  （`conf/train.yaml:7`）；训练轮数 `12` 对草稿 `50`（`draft/section3_notes.md:3`）；
* 草稿句 "We train for 50 epochs on ToyGraph and report 0.744 accuracy." 被拒绝复用，
  记进 `uncertainty.draft_sentences_rejected`（`conflicts: epochs, draft 50 vs ledger 12`）；
* 8 个 blocking 缺口：种子、代码版本、运行环境、数据集版本、优化器、评测命令、指标定义、对照方法；
  每条都出现在"待作者确认"里（`V27` pass）。

案例 C 的关键行为：单篇论文没有配置与日志，因此只抽到 2 个参数，`steps/datasets/results` 为空；
状态 `partial`，校验 `pass`（7 项 skip，因为薄材料下这些完整性检查已由缺口报告），
没有编造任何数字。

## 3. 最小示例

```bash
python3 "$SKILL/scripts/methforge.py" run --input examples/minimal/case.json --out /tmp/ex
```

`status: partial`（`no_baseline`），校验 `pass` 27/29（2 skip），12 参数 / 3 步骤 / 27 句 /
802 字；产物见 `examples/minimal/example_output/`（**示意输出**，玩具案例）。

## 4. 逐条契约核对（案例 A）

| 契约字段 | 路由到 | 结果 |
|---|---|---|
| `methods_section` | `methods.md` 全文 | ✅ |
| `parameter_table` | `parameters.csv`（15 行） | ✅ |
| `dataset_split` | `split_text`：`train=32,000 / val=4,000 / test=4,000（0.8 : 0.1 : 0.1）` | ✅ |
| `baselines` | 2 条（Longformer-base、BERT-base） | ✅ |
| `reproducibility` | `checklist.csv`（10 项，10 项有出处） | ✅ |
| `limitations` | 4 条，均带触发条件 | ✅ |
| `open_questions` | 0 条（材料完整） | ✅（空是真实结果） |

## 5. 已知未覆盖

* **真实评测平台上的成绩**：本记录只包含本地运行，不含评测分数；分数由平台给出。
* **扫描版 PDF**：无文字层时只报 `material_unreadable`，未做 OCR。
* **图片类结果**（曲线、散点）：不解析图内数值，只当附件。
* **多数据集/多任务案例**：目前只产出首个数据集的完整行，其余进 `notes`；
  这是已知限制（`datasets.extract_datasets` 只建一条记录）。
* **超参数搜索**：同族多值只记录 `variants` 与 `confidence=low`，不重建搜索空间。

## 6. 复现清单

```bash
# 1) 自测
python3 "$SKILL/scripts/methforge.py" selftest

# 2) 示例
python3 "$SKILL/scripts/methforge.py" run --input examples/minimal/case.json --out /tmp/ex
python3 "$SKILL/scripts/methforge.py" verify --result /tmp/ex/result.json \
                                    --input examples/minimal/case.json

# 3) 任何真实材料
python3 "$SKILL/scripts/methforge.py" contract --input /input/case.json
python3 "$SKILL/scripts/methforge.py" run --input /input/case.json --out /app/output
```

依赖：Python 3.8+，无第三方包。PDF 升级路径：`pdftotext` / `mutool`（可选）。

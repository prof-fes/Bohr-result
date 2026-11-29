# 最小调用示例（illustrative, not a case result）

这是一个**玩具案例**，用来演示完整的调用链与产物形态。它不代表任何正式案例，
`example_output/` 里的内容是由本目录的玩具输入真实运行产生的**示意输出**，
不是"标准答案"，也不应被当作评测案例的结果。

## 输入

```
case.json            声明材料与输出契约（methods_section / parameter_table / dataset_split /
                     reproducibility / limitations / open_questions）
configs/seg.json     JSON 配置：模型维度、优化器、批大小、轮数、数据名与比例
logs/train.txt       训练日志（纯文本）：命令、版本、GPU、commit、样本数、Namespace、test mIoU
notes/procedure.md   作者写的三步流程 + 划分方式
```

## 调用

```bash
SKILL=/skills/weekly-skill
python3 "$SKILL/scripts/methforge.py" run    --input examples/minimal/case.json --out /tmp/ex
python3 "$SKILL/scripts/methforge.py" verify --result /tmp/ex/result.json \
                                    --input examples/minimal/case.json
# 或者直接跑本目录的脚本
bash examples/minimal/run.sh /tmp/ex
```

## 输出（示例，取自本目录玩具输入的运行结果）

| 文件 | 这里能看到什么 |
|---|---|
| `methods.md` | §4 方法（3 步流程 + 12 个参数的参数表）、§5 实验、§6 清单、§7 限制、§8 待确认 |
| `result.json` | `status: partial`、6/6 契约字段已路由、`numbers` 反向索引、`uncertainty.gaps` |
| `claims.json` | 逐句证据；示例里 27 句，全部带证据或缺口引用 |
| `parameters.csv` | 每行末列是 `文件:行号`，例如 `configs/seg.json:3` |
| `gaps.csv` | 缺口四要素；示例里 4 条，其中 1 条 blocking（没有对照方法） |
| `report.md` | 自查备忘录：四个问题的当前答案、失败检查、材料来源 |

抽到的关键事实（示例）：`ToySeg`、`ToyMasks v0.3`、`1400` 条样本（`980/210/210`）、
学习率 `0.001`、批大小 `16`、`6` 个 epoch、种子 `123`、`test miou = 0.712`、
commit `c0ffee1`、`NVIDIA V100 32GB`、`torch 2.3.0`。

## 说明

* 示例里状态是 `partial` 而不是 `ok`：材料里没有对照方法，`no_baseline` 是 blocking 缺口。
  这正是本 Skill 想要的诚实结果——章节照写，缺口照报。
* `verify` 在这个示例上是 `pass`：没有编造数字、没有断掉的定位、没有未证实的同预算断言。

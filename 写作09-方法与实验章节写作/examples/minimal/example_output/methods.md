# 方法与实验：ToySeg

## 4  方法

### 4.1 总体流程

本章方法记作 ToySeg。本方法在 ToyMasks 数据上完成训练与评测，模型配置为层数 2、隐藏层维度 64、注意力头数 2。整体流程分为 3 个步骤（表 4-1）：数据预处理、训练、评测。

### 4.2 方法步骤

**表 4-1  方法步骤：输入、操作、输出与判断条件**

| 步骤 | 标题 | 输入 | 操作 | 输出 | 判据 | 来源 |
|---|---|---|---|---|---|---|
| S01 | 数据预处理 | ToyMasks v0.3 的图像与掩码 | 读取 ToyMasks v0.3 的图像与掩码，按 max_length=128 缩放并归一化；当掩码为空时丢弃该样本，输出 train.npz | train.npz | 当掩码为空时丢弃该样本，输出 train.npz | notes\procedure.md:5 |
| S02 | 训练 | train.npz | 以 train.npz 为输入，使用 AdamW 与学习率 1e-3、批大小 16 训练 6 个 epoch，输出检查点 ckpt/best.pt | 检查点 ckpt/best.pt | 使用 AdamW 与学习率 1e-3、批大小 16 训练 6 个 epoch，输出检查点 ckpt/best.pt | notes\procedure.md:6 |
| S03 | 评测 | ckpt/best.pt 与测试集 | 输入 ckpt/best.pt 与测试集，计算 mIoU 与 Dice，重复 3 次并报告均值，输出结果表 | 结果表 | 重复 3 次并报告均值，输出结果表 | notes\procedure.md:7 |

数据预处理（S01）：读取 ToyMasks v0.3 的图像与掩码，按 max_length=128 缩放并归一化；当掩码为空时丢弃该样本，输出 train.npz。判据为 当掩码为空时丢弃该样本，输出 train.npz。

训练（S02）：以 train.npz 为输入，使用 AdamW 与学习率 1e-3、批大小 16 训练 6 个 epoch，输出检查点 ckpt/best.pt。判据为 使用 AdamW 与学习率 1e-3、批大小 16 训练 6 个 epoch，输出检查点 ckpt/best.pt。

评测（S03）：输入 ckpt/best.pt 与测试集，计算 mIoU 与 Dice，重复 3 次并报告均值，输出结果表。判据为 重复 3 次并报告均值，输出结果表。

### 4.3 模型与训练参数

**表 4-2  关键参数表（取值与来源）**

| 编号 | 参数 | 取值 | 单位 | 作用对象 | 来源 |
|---|---|---|---|---|---|
| P01 | 学习率 | 0.001 |  | optimization | logs\train.log:9 |
| P02 | 批大小 | 16 | 样本/步 | optimization | logs\train.log:9 |
| P03 | 训练轮数 | 6 | epoch | training | logs\train.log:9 |
| P04 | 权重衰减 | 0.05 |  | optimization | configs\seg.json:4 |
| P05 | 随机种子 | 123 |  | environment | logs\train.log:9 |
| P06 | 最大长度 | 128 | token | data | configs\seg.json:5 |
| P07 | 隐藏层维度 | 64 | 维 | model | configs\seg.json:3 |
| P08 | 层数 | 2 | 层 | model | configs\seg.json:3 |
| P09 | 注意力头数 | 2 | 个 | model | configs\seg.json:3 |
| P10 | 训练集比例 | 0.7 |  | data | configs\seg.json:7 |
| P11 | 验证集比例 | 0.15 |  | data | configs\seg.json:7 |
| P12 | 测试集比例 | 0.15 |  | data | configs\seg.json:7 |

训练与模型设置方面，学习率为 0.001，批大小为 16，训练轮数为 6，最大长度为 128（表 4-2）。

## 5  实验设置与结果

### 5.1 硬件、软件与运行环境

实验在单张 NVIDIA V100（32 GB）上完成，运行环境为 Ubuntu 20.04、Python 3.10.14、CUDA 12.3。主要依赖版本为 torch 2.3.0、numpy 1.26.4；版本差异会改变默认行为，复现时需对齐。训练预算为 6 个 epoch，批大小 16。

### 5.2 数据集与划分

**表 5-1  数据集与划分**

| 数据集 | 版本 | 规模 | 划分 | 划分方式 | 预处理 | 来源 |
|---|---|---|---|---|---|---|
| ToyMasks | v0.3 | 1,400 | train=980 / val=210 / test=210（0.7 : 0.15 : 0.15） | 数据按 7:1.5:1.5 随机划分 | max_length=128, 归一化 | configs\seg.json:6 |

数据集为 ToyMasks（版本 v0.3），共 1,400 条样本，划分情况为 train=980 / val=210 / test=210（0.7 : 0.15 : 0.15），划分方式为「数据按 7:1.5:1.5 随机划分」，预处理包含 max_length=128、归一化（表 5-1）。

### 5.3 对照方法、指标与统计口径

材料中没有结果表，本节只保留指标口径。

### 5.4 训练与评测流程

随机种子固定为 123；数据划分、参数初始化与批采样均按该种子生成。每个设置重复 3 次，报告均值与标准差。训练命令可直接照抄（逐字取自材料）：

```bash
python train_seg.py --config configs/seg.json --output ckpt/
```

## 6  可复现性清单

**表 6-1  可复现性清单**

| 项目 | 状态 | 取值/说明 | 来源 |
|---|---|---|---|
| 代码版本 / commit | 具备 | commit c0ffee1 | logs\train.log:4 |
| 运行环境（OS/Python/GPU/CUDA） | 具备 | Ubuntu 20.04，Python 3.10.14，CUDA 12.3，NVIDIA V100 | logs\train.log:3 |
| 框架与依赖版本 | 具备 | torch 2.3.0, numpy 1.26.4 | logs\train.log:2 |
| 数据集名称与版本 | 具备 | ToyMasks v0.3 | configs\seg.json:6 |
| 划分方式与随机性 | 具备 | 数据按 7:1.5:1.5 随机划分 | notes\procedure.md:9 |
| 随机种子 | 具备 | 123 | logs\train.log:9 |
| 训练命令 | 具备 | python train_seg.py --config configs/seg.json --output ckpt/ | logs\train.log:1 |
| 评测命令 | 缺失 |  |  |
| 重复次数与统计量 | 具备 | 3 次 | notes\procedure.md:7 |
| 评价指标定义 | 缺失 |  |  |

复现清单共 10 项，其中 8 项在材料中有明确出处，2 项缺失。

## 7  限制与失效场景

下列限制均由材料中的具体记录推出，每条都给出触发条件与受影响的结论，共 4 条。

- **单一数据集** 结论只在 ToyMasks 上验证；当任务分布改变（领域、语言、长度分布）时性能与结论都需要重新验证。

- **输入截断** 输入按最大长度 128 截断；当样本长度超过该阈值时尾部信息丢失，长文档/长对话场景下的结果会系统性偏低。

- **单卡设置** 训练在单卡上完成；当读者使用多卡或更大批大小时，学习率与批大小的对应关系改变，结果不保证可迁移。

- **优化器未记录** 材料没有记录优化器与更新规则；当读者改用其他更新规则（例如用 SGD 代替 AdamW）时，收敛行为与最终指标都会改变，本文的数值不保证可复现。

## 8  待作者确认的问题

以下 4 项缺口需要在定稿前由作者确认，其中 1 项影响可复现性。

- **Q01** 补充优化器的取值与出处（G01）

- **Q02** 补充评测命令与评测脚本（G02）

- **Q03** 补充评价指标的定义与实现（脚本/公式）（G03）

- **Q04** 提供结果表（方法 × 数据集 × 指标 × 重复次数）（G04）

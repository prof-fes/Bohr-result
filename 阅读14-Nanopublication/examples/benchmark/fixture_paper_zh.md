# 稀疏注意力在低资源翻译中的效果

## 摘要

本文提出 SparseFormer，一种用可学习稀疏注意力替代稠密自注意力的序列到序列模型。SparseFormer 在 WMT 2014 英德翻译任务上达到 27.1 BLEU，比 Transformer 基线提升 1.4 BLEU。该模型在推理时比 Transformer 少用 38% 的显存。实验表明，稀疏模式可以迁移到英法翻译任务。

## 1 引言

自注意力已成为序列模型的标准构件。已有研究表明，注意力权重可以被剪枝而不会带来明显的精度损失。本文研究稀疏模式能否与翻译目标联合学习。

## 2 方法

SparseFormer 由六个编码器层和六个解码器层组成。我们使用 Adam 优化器训练模型，学习率为 0.0007。模型在 WMT 2014 英德数据集上训练，该数据集包含约 450 万句对。

## 3 结果

在 WMT 2014 英德翻译任务上，SparseFormer 达到 27.1 BLEU，Transformer 基线达到 25.7 BLEU。SparseFormer 在同一测试集上比 Transformer 基线提升 1.4 BLEU。推理显存相对 Transformer 降低 38%。

## 4 讨论

稀疏模式在前 5000 个训练步内学到。SparseFormer 不能泛化到句法分析任务：模型在 Penn Treebank 上未达到基线 F1。

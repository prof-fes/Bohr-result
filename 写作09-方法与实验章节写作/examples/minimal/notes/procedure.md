# 流程（草稿）

本文提出 ToySeg。

1. 数据预处理：读取 ToyMasks v0.3 的图像与掩码，按 max_length=128 缩放并归一化；当掩码为空时丢弃该样本，输出 train.npz。
2. 训练：以 train.npz 为输入，使用 AdamW 与学习率 1e-3、批大小 16 训练 6 个 epoch，输出检查点 ckpt/best.pt。
3. 评测：输入 ckpt/best.pt 与测试集，计算 mIoU 与 Dice，重复 3 次并报告均值，输出结果表。

数据按 7:1.5:1.5 随机划分，划分种子为 123。

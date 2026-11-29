# 方法与实验章节：自查报告

- case: `example-toyseg`
- status: **partial**
  - 1 blocking gap(s) prevent a complete chapter
  - G04: 材料中没有任何结果数值（结果表或日志指标）
- verification: **pass** (27/29)

## 写了什么
- steps: 3
- parameters: 12
- datasets: 1
- baselines: 0
- claims: 27
- gaps: 4

## 四个问题的当前答案
- **写得全**: 3 steps, 12 parameters, 1 dataset(s), 0 baseline(s)
- **写得准**: 22 number(s) trace to a source line; 0 conflict(s) disclosed
- **做得着**: 8/10 checklist items evidenced
- **说得住**: 4 gap(s), 1 blocking, all turned into questions

## 待作者确认
- **Q01** 补充优化器的取值与出处
- **Q02** 补充评测命令与评测脚本
- **Q03** 补充评价指标的定义与实现（脚本/公式）
- **Q04** 提供结果表（方法 × 数据集 × 指标 × 重复次数）

## 来源
- `configs\seg.json` (config, 9 lines)
- `logs\train.txt` (log, 12 lines)
- `notes\procedure.md` (notes, 10 lines)

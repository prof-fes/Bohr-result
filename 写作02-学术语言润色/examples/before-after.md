# 示例对照（示例，不是正式评测结果）

以下每组都是**合成**句子，只用于说明判定口径。真实案例请按 `SKILL.md` 流程处理。

## 1. 语法硬错误（grammar）

- 原文：`The results of the experiment suggests that the method are effective.`
- 改文：`The results of the experiment suggest that the method is effective.`
- 理由：主谓一致（results → suggest；method → is）；未改任何实义词与数值。

## 2. 限定强度守恒（no-change）

- 原文：`The data may indicate a trend toward improvement.`
- 改文：`The data may indicate a trend toward improvement.`
- 理由：`may` 为 2 级限定词；改成 `indicate` 会升到 4 级，属于改结论，故保留。

## 3. 允许的降级（register + hedge_changes）

- 原文：`We believe this is a really important finding and the method will surely generalize.`
- 改文：`This finding is important, and the method may generalize.`
- 理由：删口语化 `really`、第一人称 `We believe`；`surely/will`（5 级）降为 `may`（2 级）。
- 必须同时写：`hedge_changes: [{location: "S7", from_level: 5, to_level: 2, note: "..."}]`，
  并在 `uncertainties` 请作者确认。**没有这两项就是静默削弱结论。**

## 4. 数值保护（format）

- 原文：`The error rate was 0. 03.`
- 改文：`The error rate was 0.03.`
- 理由：仅删除多余空格，未改数值。

## 5. 术语首现展开（terminology）

- 原文：`The model was trained using stochastic gradient descent. The SGD optimizer converged quickly.`
- 改文：`The model was trained using stochastic gradient descent (SGD). The SGD optimizer converged quickly.`
- 术语表：`{term: "SGD", final: "SGD", first_at: "S2", unified: true}`

## 6. 相关 ≠ 因果（必须回退）

- 原文：`The improvement is associated with the attention module.`
- 错误改法：`The improvement is caused by the attention module.`
- 脚本判定：`hedge_up`（3 级 → 5 级），硬违规，必须回退。
- 正确改法：保持 `is associated with`，或在作者确认后改并在 `hedge_changes` 声明（仍需作者确认）。

## 7. 中文示例（grammar + 语域）

- 原文：`我们证明了该方法在所有数据集上都非常有效。`
- 错误改法：`我们证明了该方法在所有数据集上均有效。`（删了「非常」，但仍保留「证明了」这一 5 级断言）
- 推荐改法：`该方法在三个数据集上均优于基线（表 3），提示其有效性可能具有普适性。`
  并在 `hedge_changes` 记录 5 → 3，说明「原文 '证明了…所有' 超出材料支持范围，已交作者确认」。

## 8. 双语对照输出

中文润色 + 英文对照时，`result.json` 增加：

```json
"bilingual": [
  {"zh": "该方法在三个数据集上均优于基线。", "en": "The method outperformed the baselines on all three datasets.", "para": "§4 ¶1"}
]
```

要求：两侧的数字、引用编号、图表指向必须一一对应；不对应就写进 `uncertainties`。

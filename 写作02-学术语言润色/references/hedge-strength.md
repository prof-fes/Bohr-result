# 限定强度守恒（Hedge Strength Conservation）

「没改坏」的第一判定依据。润色只允许在**不移动主张强度**的前提下改语言；
任何强度变化都必须显式记入 `hedge_changes`，并列入 `uncertainties` 交作者确认。

## 1. 五级强度表

| 级别 | 含义 | 中文典型词 | English markers |
|---|---|---|---|
| 5 | 强断言 / 必然 | 证明了、证实了、必然、总是、恒为、不可能、一定 | prove, demonstrate, establish, necessarily, always, impossible, cannot, surely, certainly, undoubtedly, definitely, clearly |
| 4 | 有证据的较强主张 | 表明、显示、揭示了、显著、强烈支持、一致地 | show, indicate, reveal, significantly, strongly support, consistently |
| 3 | 谨慎 / 相关性 | 提示、支持、与……相关、倾向于、一般认为 | suggest, support, be associated/correlated with, tend to, be generally thought |
| 2 | 可能性 | 可能、似乎、或许、大概、有望 | may, might, could, appear to, seem to, plausibly, possibly, potentially, be likely to |
| 1 | 开放 / 未知 | 尚不清楚、有待研究、初步、尚无定论、需要进一步验证 | remains unclear, warrants further study, preliminary, has not been established, not yet known |
| 0 | 无标记的事实陈述 | —— | —— |

**判定规则**：一句话可能同时出现多个标记，取**最高级**作为该句的主张强度（它决定了作者实际断言了多强）。
例如 `may be caused by ... and demonstrates ...` 按 5 级处理。

## 2. 六条守恒规则

1. **相关 ≠ 因果**
   `associated with / correlated with / linked to` 不得改为 `causes / leads to / is responsible for / drives`；
   反向（因果 → 相关）同样需要声明。中文同理：`与……相关` 不得改为 `导致 / 引起 / 决定`。

2. **禁止升级**
   `suggest → demonstrate`、`may → will`、`possible → confirmed`、`提示 → 证明` 一律禁止。
   唯一例外：原文别处已有同级或更强的、指向同一结论的表述，且修改理由中引用了该处原文。

3. **降级也要声明**
   `demonstrate → suggest`、`will surely → may`、`证明 → 提示` 属于实质性改动：
   可以改（例如原文明显过度断言），但必须写进 `hedge_changes`（`from_level` / `to_level` / `note`），
   并在 `uncertainties` 请作者确认。**静默降级与静默升级同样违规。**

4. **否定范围不变**
   `not all / few / rarely / only if / unless / except / without` 的否定对象与范围必须等价保留。
   `A is not caused by B` 不得改成 `B does not cause A` 之外任何改变否定对象的说法；
   `not … because …` 的歧义结构如非必要不要动。

5. **量词量级不变**
   `all / most / many / some / few / none / every / each / any / at least / at most / up to / more than / less than`
   必须保持同一量级。`some → all`、`most → all`、`at least → exactly` 都是改结论。

6. **条件与限定不变**
   `under X / in vitro / in vivo / for n = 3 / at 25 °C / assuming Y / when Z` 等条件必须保留；
   把条件从句删掉、把 `only if` 改成 `if`、把适用范围扩大，都属于改结论。

## 3. 优先级（冲突时从高到低）

```
数值与单位 > 引用与图表指向 > 公式 > 否定与量词 > 因果方向 > 强度等级 > 措辞风格
```

任何「让句子更漂亮」的改动，一旦与左侧更高优先级的对象冲突，一律放弃该改动。

## 4. 与脚本的对应关系

`scripts/polish_guard.py compare` 会：

- 对每个对齐句对计算 `hedge_level()`（取最高级），
- 改文级别 **高于** 原文 → `hedge_up`（硬违规），
- 改文级别 **低于** 原文 → `hedge_down`（硬违规），
- 若该句号出现在 `result.json` 的 `hedge_changes[].location`（如 `S7`）里，则豁免这条告警。

因此：**先决定是否允许这次强度变化，再决定它是「违规」还是「已声明的实质性修改」。**

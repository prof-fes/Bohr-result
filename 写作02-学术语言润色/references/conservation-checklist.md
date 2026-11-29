# 守恒清单（Conservation Checklist）

润色前先「上锁」，润色后逐项复核。六类对象一旦被动过，就不再是润色，而是改稿/改结论。

## 1. 六类受保护对象

| 类别 | 例子 | 规则 |
|---|---|---|
| 数值 | `3.5`、`1,024`、`92.4%`、`p < 0.05`、`95% CI 1.2–2.4` | 一字不改；千分位、小数位、正负号、百分号都算数值的一部分 |
| 单位 | `mg`、`mg/mL`、`mM`、`°C`、`kPa`、`eV`、`kDa`、`bp`、`rpm` | 不得换算、不得省略；`12 mg` 不能变成 `12 g` |
| 引用 | `[12]`、`[3–5]`、`(Smith et al., 2021)`、`(Smith, 2021; Jones, 2022)`、`doi:10.…`、`arXiv:1706.03762` | 编号、作者、年份、DOI 全部原样；不得为了「读起来顺」删掉引用 |
| 图表/章节指向 | `Fig. 2`、`Figure 2A`、`Table 1`、`Eq. (3)`、`§3.2`、`图 3`、`表 1` | 指向对象不变；`Fig.` 与 `Figure` 的写法统一属于格式，但编号不能变 |
| 公式 | `$L = a + b$`、`$$...$$`、`\(...\)`、`\[...\]`、`\begin{equation}...\end{equation}` | 原样保留；只允许外围叙述文字改动 |
| 缩写 | `SGD`、`BERT`、`DNA`、`GPU` | 首次出现必须给出全称（`stochastic gradient descent (SGD)`）；后续统一用缩写 |

> 缩写由 `scan` 列出供核对，`compare` 不把它判为硬违规——因为「首现展开」本身是允许的改动。

## 2. 六个复核动作

1. **数值/单位多重集相等**：原文与改文的数值（含单位）集合必须完全一致。
2. **引用多重集相等**：方括号编号、作者-年份、DOI/arXiv 全部计数一致。
3. **图表指向多重集相等**：`Fig. 2` 等规范化后计数一致。
4. **公式多重集相等**：去空白后逐字一致。
5. **否定词数量一致**：每句否定标记数量不变。
6. **量词类别一致**：`all / most / many / some / none / at least / at most / comparative` 的集合不变。

另外两条结构性检查：

- **不删句**：改文句数少于原文 → `sentence_removed`（硬违规）。
- **不增句**：改文多出句子 → `sentence_added`（告警，需确认不是新增材料外事实）。

## 3. 发现违规时怎么办

按顺序三选一，**不允许第四种**（装作没看见）：

1. **回退**这处改动，恢复原文（首选，尤其数值/引用/公式）。
2. **改小**：保留改动意图但把受保护对象放回去（如只改语序）。
3. **声明**：仅限强度变化（`hedge_up` / `hedge_down`）——写进 `hedge_changes` 与 `uncertainties`，
   由作者决定是否接受。数值、引用、公式、图表指向**永远不能**用声明放行。

## 4. 命令

```bash
# 上锁：列出数值/引用/图表/公式/缩写与每句强度
python3 "$SKILL/scripts/polish_guard.py" scan --text draft.md

# 复核：比对原文与改文（带 --result 时，已声明的强度变化豁免）
python3 "$SKILL/scripts/polish_guard.py" compare \
  --original draft.md --revised polished.md --result result.json

# 交付前：校验 result.json 契约
python3 "$SKILL/scripts/polish_guard.py" check --result result.json --case case.json
```

没有 Python 时，按本清单人工逐项核对；**结论必须一致**，脚本只是加速器，不是唯一路径。

# 最小调用示例（示例，不是正式评测案例）

这里是一组**合成**输入，用来演示完整接口：读 `case.json` → 读 `input.md` → 产出 `result.json`，
并用 `scripts/polish_guard.py` 复核。它**不是**平台固定案例，也不冒充任何评测结果。

## 文件

| 文件 | 作用 |
|---|---|
| `case.json` | 输入：`case_id`、文体、材料清单、`output_contract` |
| `input.md` | 待润色的合成英文 Results 段落（含 6 类典型问题） |
| `polished.md` | 润色后的完整文本（最小编辑，保留全部数值/引用/图表指向） |
| `result.json` | 交付物：完整文本 + 逐句修改记录 + 术语表 + 强度变化 + 不确定项 |

## 运行

```bash
# 1) 看输入里有哪些受保护对象（数值、引用、图表指向、公式、缩写）
python3 "$SKILL/scripts/polish_guard.py" scan --text examples/minimal/input.md

# 2) 比对原文与改文；已声明的 hedge_changes 会豁免对应告警
python3 "$SKILL/scripts/polish_guard.py" compare \
  --original examples/minimal/input.md \
  --revised  examples/minimal/polished.md \
  --result   examples/minimal/result.json

# 3) 校验 result.json 是否符合交付契约（含 output_contract 覆盖）
python3 "$SKILL/scripts/polish_guard.py" check \
  --result examples/minimal/result.json \
  --case   examples/minimal/case.json
```

## 合成输入里埋的 6 类问题

1. 主谓一致：`method were` → `method was`；`results suggests` → `results suggest`；`method outperform` → `outperforms`
2. 不规则动词：`was splitted` → `was split`
3. 口语化 + 过度断言：`We believe ... really important ... will surely` → `This finding is important, ... may`
4. 数值与单位：`1,024`、`8:2`、`92.4%`、`3.1 percentage points` **原样保留**
5. 引用：`(Smith et al., 2021; [12])` **原样保留**
6. 图表指向：`(Fig. 2)` **原样保留**

第 3 类会改变主张强度（5 → 2），因此 `result.json` 的 `hedge_changes` 必须显式记录；
`compare --result` 会据此放行，而 `compare` 不带 `--result` 时应当报 `hedge_down`。

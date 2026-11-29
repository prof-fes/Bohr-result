# 中文示例（示例，不是正式评测案例）

合成中文 Discussion 段落，用于演示三件事：

1. 中文文本同样走「六类受保护对象 + 0–5 级强度守恒」流程；
2. 中文的过度断言（`证明了…都非常有效`、`说明…是关键原因`、`一定能`）允许降级，但**必须**写进
   `hedge_changes` 并列入 `uncertainties`；
3. 双语任务在 `result.json` 里增加 `bilingual` 字段，中英两侧的数字、图表指向必须一一对应。

## 文件

| 文件 | 作用 |
|---|---|
| `case.json` | 输入：中文、期刊文体、`output_contract` 含 `bilingual` |
| `input.md` | 待润色的合成中文段落（4 句） |
| `polished.md` | 润色后的完整中文文本 |
| `result.json` | 交付物：逐句记录 + 术语表 + 3 条强度变化 + 中英对照 |

## 运行

```bash
python3 "$SKILL/scripts/polish_guard.py" compare \
  --original examples/bilingual/input.md \
  --revised  examples/bilingual/polished.md \
  --result   examples/bilingual/result.json

python3 "$SKILL/scripts/polish_guard.py" check \
  --result examples/bilingual/result.json \
  --case   examples/bilingual/case.json
```

## 合成输入里埋的问题

1. 过度断言：`证明了…都非常有效`（5 级）→ 事实陈述；`说明…是关键原因`（4 级）→ `提示…可能…`
2. 口语化 + 第一人称：`我们认为这个发现非常重要` → `该发现具有意义`
3. 绝对化推广：`一定能推广`（5 级）→ `有望推广`（2 级）
4. 受保护对象：`12.5%`、`表 3` 原样保留
5. 术语：`注意力模块`、`特征对齐` 全篇统一

三处强度变化（S1 5→0、S2 4→3、S4 5→2）都已在 `hedge_changes` 声明——删除声明后
`compare` 会分别报 `hedge_down` 并以退出码 1 失败。

# 术语与全篇一致性（Terminology Governance）

「说得像」的一半是术语：同一概念在同一篇稿件里只能有一种写法。

## 1. 术语表格式

`result.json` 的 `terminology` 是数组，每条：

```json
{
  "term": "state-of-the-art",
  "final": "state-of-the-art",
  "first_at": "S2",
  "unified": true,
  "variants": ["state of the art", "SOTA"],
  "note": "正文统一用连字符形式；SOTA 首次出现时展开"
}
```

- `term`：概念名（可写中文或英文）
- `final`：全篇统一采用的写法
- `first_at`：首次出现的句号/段落定位
- `unified`：本次处理后是否已全篇一致
- `variants`：原文里出现过的其他写法（用于证明「我确实回扫过」）
- `note`：可选，写法依据

独立交付时也可导出 CSV：`term,final,first_at,unified,variants`。

## 2. 统一判据（按优先级）

1. **作者显式声明 > 术语表/风格指南 > 领域惯例**。材料里给了 glossary，就以它为准，冲突写进 `uncertainties`。
2. 没有声明时，取**原文多数派**：同一概念出现 3 次以上且某种写法占 ≥ 2/3，以该写法为准。
3. 多数派不成立（2:1、1:1）时**不改**，只登记并列入 `uncertainties`。
4. 专名、商品名、基因/蛋白符号、数学符号**不参与统一**（大小写与连字符是人家的正式写法）。

## 3. 缩写规则

- 首次出现：`全称 (缩写)`，如 `stochastic gradient descent (SGD)`；中文：`随机梯度下降（SGD）`。
- 后续出现：统一用缩写，不再重复全称。
- 摘要与正文视为**两个独立文本**：摘要里首次出现要展开，正文里首次出现也要展开。
- 标题里一般不用缩写（除非是领域通用缩写，如 DNA）。
- 原文未展开的缩写，属于「可改」项；但如果全称无法从材料确定，**不要猜**，列入 `uncertainties`。

## 4. 大小写与连字符

- 标题 Title Case 与正文 sentence case 的差异是排版惯例，**不是不一致**，不要互相改。
- 只有三种情况才统一大小写：① 术语表显式声明；② 全大写缩写；③ 同一写法在正文占压倒性多数（≥ 3:1）。
- 连字符统一（`state of the art` → `state-of-the-art`）属于格式修改，`type=format`，理由写「仅格式，未改术语含义」。

## 5. 同义混用

同一量在不同段落被叫作不同东西（`accuracy / performance / effectiveness`），先判断是不是同一概念：

- 是同一概念 → 统一，并在 `terminology.note` 说明依据（如「三处均指 test-set accuracy」）。
- 不是同一概念 → 保留差异，在 `uncertainties` 提示作者可能造成误读。

## 6. 中英双语术语对齐

双语稿件里，术语表增加两列：`final_zh` / `final_en`，并要求：

- 同一概念在中英文里指向同一实体；
- 中文首次出现给英文原词，英文首次出现给中文译名（择一，全文一致）；
- 缩写在中英文两侧都只展开一次。

## 7. 与脚本的关系

`scan` 会列出全文缩写（`abbreviation`），用于核对首现展开；术语统一本身是语义判断，脚本不替你做，
但 `check` 会要求 `terminology` 字段存在且每条有 `term` / `final`。

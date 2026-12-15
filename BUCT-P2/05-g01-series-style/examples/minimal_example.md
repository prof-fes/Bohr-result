# Synthetic minimal example（合成示例，不是正式案例答案）

> 本文件里的对象、素材、色板、文件名与图稿全部是为说明命令而虚构的合成数据，**不是**官方测试案例，也不代表任何已生成的生图效果。正式运行时以 `/input/case.json`、`task.md`、`/input` 与 `environment/resources.yaml` 为准。

## 1. 合成输入

`/input/case.json`（节选，示范脚本认识的字段；隐藏案例字段不同则用 `--spec` 补）：

```json
{
  "case_id": "synthetic-demo-g01",
  "objects": [
    {"id": "mitochondria", "name": "Mitochondria", "count": 3, "node_count": 3, "orientation": "left-to-right"},
    {"id": "nucleus", "name": "Nucleus", "count": 1, "node_count": 1, "orientation": "center"}
  ],
  "assets": [{"id": "mito", "path": "assets/mito.svg", "objects": ["mitochondria"]}],
  "style": {"font_family": "Arial", "palette": ["#1f4e79", "#c55a11", "#7f7f7f"], "stroke_width_px": 1.5},
  "figures": [{"id": "fig1", "source": "figures/fig1.svg", "outputs": ["fig1_unified.svg"], "objects": ["mitochondria", "nucleus"]}],
  "outputs": ["fig1_unified.svg"]
}
```

`/input/figures/fig1.svg`（节选，带对象/节点/方向标记，便于做结构证明）：

```xml
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 500">
  <rect id="panel" x="10" y="10" width="780" height="480" fill="#ffffff" stroke="#123456" stroke-width="4"/>
  <g data-object="mitochondria" data-orientation="left-to-right">
    <image x="60" y="80" width="80" height="60" href="../assets/mito_old.svg" data-object="mitochondria"/>
    <circle data-node="1" cx="80" cy="180" r="8" fill="#ff00ff" stroke="#000000" stroke-width="2"/>
    <circle data-node="1" cx="120" cy="180" r="8" fill="#ff00ff" stroke="#000000" stroke-width="2"/>
    <circle data-node="1" cx="160" cy="180" r="8" fill="#ff00ff" stroke="#000000" stroke-width="2"/>
  </g>
  <g data-object="nucleus" data-orientation="center">
    <circle data-node="1" cx="500" cy="220" r="40" fill="#0000ff"/>
  </g>
  <text id="label1" x="350" y="420" font-family="Times New Roman" fill="#111111">Mitochondria</text>
</svg>
```

`/input/environment/resources.yaml`：合成示例里可以写一个真实工具条目；若运行时文件没有图像工具，`plan` 会如实返回 `blocked_missing_image_tool` 而不是假设工具存在。

## 2. 调用顺序

```sh
python -B /skills/weekly-skill/scripts/figure_series.py plan --case /input/case.json --task /input/task.md --out /app/output
python -B /skills/weekly-skill/scripts/figure_series.py apply-svg --svg /input/figures/fig1.svg --out /app/output/fig1_unified.svg --style /app/output/style_config.json --asset-map /app/output/asset_map.json
python -B /skills/weekly-skill/scripts/figure_series.py audit --case /input/case.json --out /app/output --json
```

## 3. 合成示例的预期行为（说明规则，不是运行记录）

- `plan`：抽取 2 个对象、`mito` 素材、1 张图；`asset_map` 中 `mitochondria.asset_id = "mito"`；从源 SVG 推导 `color_aliases`（例如 `#ff00ff → #1f4e79`、`#0000ff → #c55a11`、`#123456 → #7f7f7f`），并把输入未声明的默认值写进 `style_config.assumptions`。
- `apply-svg`：字体改为统一 `Arial`（含回退）；`fill`/`stroke`/`stroke-width` 按 `style_config` 改写；`<image href="../assets/mito_old.svg">` 依据 `data-object` 重绑到 `assets/mito.svg`（文件被复制到 `/app/output/assets/mito.svg` 并校验 SHA-256）；`data-object` 元素加上 `data-asset`。修改前后结构不变量必须一致，否则不写输出并返回 2。
- `audit`：对合成 SVG 逐项核对字体/色板/描边、图标引用、对象/节点数/方向、与源 SVG 的非目标结构；若把 `rect` 的 `x` 从 10 改成 11 或把颜色改成 `#ff0000`，`audit` 会分别报结构差异或色板违规（`--self-test` 实际覆盖了这两条）。
- 位图输出：`plan` 只写 `image_plan.requests` 与提示词。必须由运行时真实工具生成后，`audit` 才可能找到文件；否则 `audit` 报必需输出缺失，并在 `missing_tools` 记录缺失工具。

## 4. 不包含什么

- 不包含任何真实生成图、正式案例答案、预测分数或生图模型效果截图。
- 不包含真实的 `result.json`；它由运行时 Agent 依据实际产物的 `series_audit.json` 与 `output_contract` 生成，再用 `verify_contract.py` 校验。

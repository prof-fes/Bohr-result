# Synthetic minimal example（合成示例，不是正式案例答案）

> 以下对象、标签、语言、色值、文件名与图稿均为说明命令而虚构的合成数据，**不是**官方测试案例，也不代表任何真实图片编辑结果。正式运行时以 `/input/case.json`、`task.md`、`/input` 与 `environment/resources.yaml` 为准。

## 1. 合成输入

`/input/case.json`（节选）：

```json
{
  "case_id": "synthetic-demo-g04",
  "target_language": "bilingual",
  "bilingual_order": "zh-en",
  "labels": [
    {"id": "lbl_mito", "old_text": "Mitochondira", "zh": "线粒体", "en": "Mitochondria", "target_ids": ["label-mito"]},
    {"id": "lbl_co2", "old_text": "CO2 production", "zh": "CO₂生成量", "en": "CO₂ production", "target_ids": ["label-co2"]},
    {"id": "lbl_ros", "old_text": "ROS level (a.u.)", "new_text": "ROS level (arbitrary units)", "language": "en", "target_ids": ["label-ros"], "max_width_px": 160, "box": [200, 120, 200, 70]}
  ],
  "figures": [{"id": "fig1", "source": "fig.svg", "outputs": ["fig_fixed.svg"]}],
  "outputs": ["fig_fixed.svg"],
  "fonts": {"font_family": "Arial"}
}
```

`/input/fig.svg`（节选）：

```xml
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 420" width="600" height="420">
  <rect id="shape1" x="20" y="20" width="200" height="100" fill="#1f4e79"/>
  <text id="label-mito" x="300" y="58" font-family="DejaVu Sans" font-size="16" text-anchor="middle">Mitochondira</text>
  <text id="label-ros" x="300" y="140" font-family="DejaVu Sans" font-size="16" text-anchor="middle">ROS level (a.u.)</text>
  <text id="label-co2" x="300" y="260" font-family="DejaVu Sans" font-size="16" text-anchor="middle">CO2 production</text>
  <text id="keep-1" x="40" y="360" font-family="DejaVu Sans" font-size="12">Figure 1. Synthetic control</text>
</svg>
```

`/input/task.md` 可含字体要求，如“标签字号不得小于 10 pt”；脚本会记录来源为 `task.md:line N`。

## 2. 调用顺序

```sh
python -B /skills/weekly-skill/scripts/fix_labels.py plan --case /input/case.json --task /input/task.md --out /app/output
python -B /skills/weekly-skill/scripts/fix_labels.py apply-svg --svg /input/fig.svg --out /app/output/fig_fixed.svg --plan /app/output/label_plan.json
python -B /skills/weekly-skill/scripts/fix_labels.py audit --case /input/case.json --out /app/output --json
```

## 3. 合成示例的预期行为（说明规则，不是运行记录）

- `plan`：`lbl_mito` → `线粒体\nMitochondria`；`lbl_co2` → `CO₂生成量\nCO₂ production`（下标 `₂` 为 U+2082，严格来自输入，不会把 `CO2` 自动“纠正”成下标）；`lbl_ros` 以 `language=en` 的字面 `new_text` 覆盖全局双语，期望为 `ROS level (arbitrary units)`。`expected_codepoints` 给出逐码位表（例如 `₂ → U+2082`）。
- `apply-svg`：只改三个目标 `<text>`，写入 `Arial`；`lbl_ros` 在 160 px 最大宽度下换行为多行（拉丁断行处空格移入 `joins`，`content_codepoint_exact=true`、`layout_breaks_only=true`）；`label-mito` 两行堆叠、`text-anchor="middle"` 保留；非目标 `<text id="keep-1">`、矩形、圆、连线、颜色与属性完全不变（`non_target_structure.match=true`）。若把 `rect x="20"` 改成 `21`，审计报非目标结构差异；把 `CO₂` 写成 `CO2` 或把 `Mitochondria` 写错，审计报逐码位差异并给出 `first_diff` 的 U+ 码位。
- 若某目标只给 `zh` 与 `en` 而未给顺序：`plan` 标 `bilingual_order_unstated`（退出 3），不会自己决定中文在前还是英文在前；只给英文而要求中文：`missing_language_text`，不会翻译。
- 位图原图：`plan` 后运行 `bitmap-plan`。若 `resources.yaml` 没有声明图像编辑工具，`request.status=blocked_missing_image_tool`、`tool=null`、不生成任何图片；提示仍给出精确的旧文本/新文本（JSON 转义）与排版权重。用真实工具生成并保存后运行 `check-bitmap`：没有 OCR 时 `ocr.status=unavailable`、`label_match=unverified`；即使 OCR 找到全部字符串也只标为辅助结果，状态仍为 `needs_review`，必须人工看图。

## 4. 不包含什么

不含真实生成/编辑图、正式案例答案、预测分数、真实 OCR 结果或图像工具调用记录。`result.json` 由运行时 Agent 按真实产物、`label_audit.json` 与 `output_contract` 生成并通过 `verify_contract.py`。

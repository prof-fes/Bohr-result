---
name: g04-bilingual-label-fixing
description: Fix scientific figure labels with codepoint-exact text and zh/en/bilingual typesetting from the input only; safely edit editable SVGs with bounded wrapping and non-target structure proofs, or plan and verify real raster image edits with OCR when available.
---

# G04 文字修正与中英双语排版

只用输入给定的准确文字、语言版本与中英顺序：能编辑的 SVG 做**逐码位**安全替换、换行/字号/边界估算与非目标结构证明；位图原图才用运行时**真实**图像编辑工具，按精确提示调用，输出后用 OCR（仅当真实工具存在）与人工看图核对。不自行翻译，不删限定语，不因提示词是中文就把英文图改成中文，不伪造工具或检查结果。

## 0. 运行时硬规则

- 先读 `/input/case.json`、`task.md`、`/input` 下文件；**先定位并读取 `environment/resources.yaml`**（`/input/environment/resources.yaml`、`/app/environment/resources.yaml`、`/environment/resources.yaml`、`/app/input/environment/resources.yaml` 等，`plan`/`bitmap-plan`/`audit` 会自动探测并记录）。只把其中真实声明的图像编辑/生成与 OCR 工具当作可用；脚本只探测声明与本地 OCR 命令，不调用任何生图/编辑工具。
- 输入：`/input/case.json` 与 `/input/task.md`；挂载 Skill：`/skills/weekly-skill`；工作目录 `/app/work`；结果目录 `/app/output`。最终必须写 `/app/output/result.json`，包含 `case_id` 并满足案例 `output_contract` 的全部字段。
- 参考预算：**64 次模型请求、900 秒、单次响应含推理不超过 16384 tokens**。先 `plan`，再按实际路线（SVG 或真实图像工具）执行；失败项如实记录，不要空转重试。
- 仅标准库 Python；不假设 Pillow/tesseract/cairosvg 等存在。

## 1. 文本来源规则（最重要）

1. **准确文字只来自输入**：`new_text`/`expected_text`/`zh`/`en`/`combined` 字段或 task.md 中明确给出的正确文本。脚本没有翻译表、不会查词典、不会调用翻译服务。
2. **语言版本只来自输入**：`case.json` 的 `target_language`/`output_language`/`language` 等或 task.md 中明确的“输出语言/语言版本/保持英文/中英双语”指令。**不根据用户提问语言推断输出语言**；没有语言指令时，只有给出字面 `new_text` 的目标可做，其余标为 unresolved。
3. **中英顺序只来自输入**：`order`/`bilingual_order`/`中英顺序` 或语言写法本身（`zh-en`、`en-zh`、`中英`、`英汉`）；只有 `zh`+`en` 文本但没有顺序时，**不猜顺序**，标为 `bilingual_order_unstated`。字面 `new_text` 已含两种语言时原样使用并提醒顺序未机器核实。
4. **不删限定语**：所有组装的期望文本严格等于输入字段按给定顺序/分隔符的拼接；换行只插入换行/在拉丁词边界移除并记录一个断行空格，**绝不删除或改写任何非空白码位**。`qualifiers` 字段只记录须保留项，不用于改写文本。
5. **不自行润色/纠正科学符号**：`CO2` 必须通过输入显式给出 `CO₂`（U+2082）才会写入；`µ`(U+00B5) 与 `μ`(U+03BC)、`−`(U+2212) 与 `-`、全角与半角标点均按码位区分，不做 Unicode 规范化。

## 2. 工作流

### 第 1 步：`plan`（只产计划，不改图）

```sh
python -B /skills/weekly-skill/scripts/fix_labels.py plan --case /input/case.json --task /input/task.md --out /app/output
```

读 `/app/output/label_plan.json`（stdout 也有摘要）：

| 字段 | 含义 |
|---|---|
| `language` / `language_candidates` | 采用与候选的语言指令、来源路径；`order`/`separator` 及来源 |
| `fonts` | 字体家族/回退、字号、最小字号、行高系数、来源（输入未给时 `origin=not_stated`，不编造） |
| `figures` | 图稿 id、源路径/是否存在/格式、输出路径列表（`source=proposed` 为脚本建议名）、归属目标 |
| `targets[]` | 每个目标：`old_text`、`zh`/`en`/`new_literal`、`target_ids`、`occurrences`、`box`/`position`/`max_width_px`/`min_font_size_px`、`language`、`order`、`separator`、`status`、`expected_text`、`expected_paragraphs`、`expected_codepoints`（逐码位表）、`old_codepoints`、`issues`、`locator` |
| `issues` | 未解决目标及原因（缺文本、缺语言、缺顺序、字面文本语言不全等） |
| `assumptions` / `uncertainties` | 估算方法、未声明默认值、未验证项 |

`status`：`ready` 全部目标已由输入确定；`needs_agent_input` 有目标 unresolved；`needs_agent_mapping` 没抽到任何目标。后两者退出码 3（退出 2 才是硬失败）。

**自动抽取不全时写 `/app/work/spec.json`**（只写输入原文明确的字段），再运行：

```sh
python -B /skills/weekly-skill/scripts/fix_labels.py plan --case /input/case.json --task /input/task.md --spec /app/work/spec.json --out /app/output
```

`spec` 顶层键：`case_id`、`language`、`order`、`separator`、`fonts`、`labels`、`figures`、`outputs`、`image_tool`、`canvas`。`labels`/`figures`/`outputs` 覆盖自动抽取；`language`/`order`/`separator` 覆盖默认值；`fonts` 做字段级覆盖。目标条目可写：

```json
{
  "case_id": "从 /input/case.json 原样抄写",
  "language": "bilingual",
  "order": "zh-en",
  "separator": "\n",
  "fonts": {"font_family": "Arial", "min_font_size_px": 12, "font_size_px": 14, "line_height_factor": 1.25},
  "labels": [
    {"id": "lbl_mito", "old_text": "Mitochondira", "zh": "线粒体", "en": "Mitochondria",
     "target_ids": ["label-mito"], "figure": "fig1"},
    {"id": "lbl_ros", "old_text": "ROS level (a.u.)", "new_text": "ROS level (arbitrary units)",
     "language": "en", "target_ids": ["label-ros"], "max_width_px": 160, "box": [200, 120, 200, 70]}
  ],
  "figures": [{"id": "fig1", "source": "fig.svg", "outputs": ["fig_fixed.svg"]}],
  "outputs": ["fig_fixed.svg"]
}
```

- 字面最终文本用 `new_text`（或 `expected_text`/`final_text`）；`zh`+`en` 只在有明确顺序时按 `separator`（默认换行）拼接；`combined`/`zh_en` 视为字面文本；`language` 可在目标级覆盖全局。
- 定位 SVG 目标：优先 `target_ids`（现有 `<text>` 的 `id`）；否则 `old_text` 必须在 SVG 中唯一匹配（或给 `occurrences` 精确数量）；**歧义/找不到就报 unresolved，不盲改**。
- 一个目标对应一个物理标签元素（或同一期望文本的 N 个 `target_ids`/`occurrences`）。若双语拆成两个独立 `<text>`，写两个目标分别给各自字面文本与 id；若双语堆叠在同一 `<text>` 内，就写成一个含 `zh`/`en`+`order` 的目标。
- 布局提示：`box:[x,y,w,h]`、`position:[x,y]`、`max_width_px`、`min_font_size_px`、`font_size_px`、`allow_shrink:false`、`max_lines`、`text_anchor` 均只从输入读；`qualifiers` 只记录不参与改写。

### 第 2 步：可编辑 SVG → `apply-svg`

```sh
python -B /skills/weekly-skill/scripts/fix_labels.py apply-svg --svg /input/fig.svg --out /app/output/fig_fixed.svg --plan /app/output/label_plan.json
```

（`--figure fig1` 可在多图计划中显式选图；不传时按源路径/id/唯一图匹配，歧义会报错。）

对每个目标：按 `target_ids`/`old_text` 定位源 `<text>`，核对旧文本后，只重写该目标标签子树（保留 `id`/`class`/`transform`/`text-anchor` 等；合并旧 tspan 的公共样式到 `<text>`）：

- **文本**：写入输入确定的 `expected_text`；显式换行 + 自动换行后的所有可见行，经 `joins` 可逐码位重建为期望文本（拉丁词边界只把断行空格移入 `joins`，CJK 边界 `joins=""`，不删任何非空白字符）。
- **换行与字号**：在 `max_width_px`（或 `box` 宽、或按锚点与画布边缘推得的可用宽）内贪心换行；优先保留原字号/输入字号，放不下时在 `[min_font_size_px 或内置 8 px 下限, 原字号]` 内以 0.5 px 步长缩小，绝不缩小到要求的最小字号以下；若输入给出最小字号而原字号更小则提高到最小字号。估算 `original/selected/required_min/estimated_min_fit` 字号。
- **边界/位置**：用启发式字符宽度估算每行宽与文本块 bbox（CJK 全角 1em、拉丁按字符类别、行高 `line_height_factor`），在 `box` 或画布内必要时整体平移（记录 `position_shift_px`）并在报告给出 `bbox_before/after_shift_estimate`、`within_bounds`、`overflow`。**这些是估算，不是真实字体度量**；有 `transform` 时 bbox 在局部坐标，报告会标不确定。
- **字体**：输入给出 `font_family` 时写入目标 `<text>` 的属性与内联 `font-family`；未给出则保留原字体，不擅自换字体。
- **安全证明**：记录所有非目标元素（标签子树之外）的标签、属性、文本及文档顺序；修改前、修改后、序列化重解析后必须完全一致才写输出，否则不写、返回 2。目标标签的 `content_codepoint_exact`、`visible_exact`、`layout_breaks_only`、`first_diff`、`joins` 逐项入报告。源文件永不被修改。

读 `/app/output/fig_fixed.svg.apply_report.json`：`status=pass` 需 `errors=[]`、全部 `applied[].content_codepoint_exact=true`、`non_target_structure.match=true`、无 `unresolved`、无布局硬告警。rc=3 表示有未解决目标或布局估算告警（需复核），rc=2 为失败。若报告 `unresolved`：回第 1 步补 `--spec`（target_ids/occurrences/正确文本），不要手改 SVG 绕过。

### 第 3 步：位图原图 → `bitmap-plan` → 真实工具 → `check-bitmap`

`bitmap-plan` 只为位图/非 SVG 源生成精确编辑提示与调用计划，**不生成图**：

```sh
python -B /skills/weekly-skill/scripts/fix_labels.py bitmap-plan --case /input/case.json --task /input/task.md --out /app/output
```

（只处理某一张原图时：`--image /input/orig.png --plan /app/output/label_plan.json`；多图用 `--figure` 选择。）读 `/app/output/bitmap_edit_plan.json`：`requests[]` 含 `status`、`tool`（仅当 `resources.yaml` 声明）、`source_image`/`source_exists`、`output`/`output_abs`、`labels[]`（`old_text`、`expected_text` 原文 JSON 转义、期望行、语言/顺序、box/位置/字号限制）、`prompt`、`negative_constraints`、`post_checks`、`check_command`。

- `status=ready_for_agent_edit`：现在用运行时真实工具（`tool.name`）按 `prompt` 与 `inputs` 调用，把返回的真实图片保存到 `output_abs`。只有真实调用成功并落盘后才在结果里写该产物；记录工具名与输出路径。
- `blocked_missing_image_tool` / `blocked_tool_not_declared`：没有声明的图像编辑工具（或指定的工具未声明）。**不得**调用不存在的工具、不得用文字稿/占位图冒充。把对应输出标为 blocked 并写明缺失；若原图同时提供可编辑 SVG，则走 SVG 路线。
- `blocked_unresolved_targets`：回第 1 步补全文本/顺序。

工具返回后运行（`check_command` 已给出同样命令）：

```sh
python -B /skills/weekly-skill/scripts/fix_labels.py check-bitmap --image /app/output/orig_fixed.png --source /input/orig.png --plan /app/output/bitmap_edit_plan.json --json
```

`check-bitmap` 做文件层与 OCR 辅助检查并写 `/app/output/bitmap_check_<stem>.json`：文件签名/大小/宽高与源图尺寸对比（changed→warning）；检测真实 OCR（本地 `tesseract` CLI；仅当存在才运行；`--no-ocr` 可关闭）——OCR 结果只做去空白后的子串辅助核对（`whitespace_insensitive_substring_in_ocr_text`），**不是逐码位证明**；没有 OCR 时 `ocr.status=unavailable/declared_not_invocable`、`label_match=unverified`，必须人工看图。**位图输出永不由脚本自动判 pass**：有效图片返回 rc=3（needs_review）；OCR 找不到某标签只作 warning（OCR 对上下标/中文常误读），仍要人工看图。若 `resources.yaml` 声明了 OCR 工具但本地无法调用，报告会记录工具名与 `declared_not_invocable`。

### 第 4 步：审计实际输出

```sh
python -B /skills/weekly-skill/scripts/fix_labels.py audit --case /input/case.json --out /app/output --json
```

`audit` 读 `/app/output/label_plan.json` 与 `--out` 中真实存在的图稿，写 `/app/output/label_audit.json`：

- 必需输出（`source` 非 `proposed`）必须存在且非空；`proposed` 文件名只是建议。
- SVG：每个目标按 `target_ids` 或期望文本定位，逐码位核对（`content_codepoint_exact`、`visible_exact`、`layout_breaks_only`、`first_diff` 含 expected/actual 码位），缺标签/错码位/少次数→ERROR；旧文本仍在非目标标签→warning；实测 `font-size` 低于输入最小字号→ERROR；按启发式估算超宽/越界/文本两两重叠→warning（需看图）；**非目标结构**（目标标签子树之外所有元素/属性/文本，按文档顺序）与源 SVG 必须完全一致，否则 ERROR。源不是可编辑 SVG 或未找到源标签时，结构项记 `match=null` + uncertainty，不假装已核对。
- 位图/PDF：调用与 `check-bitmap` 相同的文件层 + OCR 辅助检查；`visual_content=unverified_by_script`、`label_match` 在无 OCR 时为 `unverified`；有 OCR 时也只写辅助结果并保持 needs_review。
- `missing_tools`：有栅格输出但 `resources.yaml` 未声明图像工具→`image_generation_or_editing_tool`；无可用 OCR→`ocr_tool`；与 `bitmap_edit_plan.json` 的 blocked 请求合并记录。
- 退出码：`0` 全部确定项通过（仅纯 SVG 且无估算告警/不确定项时可达）；`3` 无硬错误但需人工/视觉/OCR/布局复核或工具缺失；`2` 硬错误。不要手改 `label_audit.json`。

### 第 5 步：写 `/app/output/result.json` 并通过契约

必须含 `case_id`（来自 `/input/case.json`）并满足 `output_contract`；字段名不同就按契约改名/增补，值只能来自真实产物与审计：

```json
{
  "case_id": "与 case.json 一致",
  "status": "completed | partial | blocked",
  "outputs": ["/app/output/fig_fixed.svg"],
  "label_plan": "/app/output/label_plan.json",
  "label_checks": "/app/output/label_audit.json",
  "bitmap_edit_plan": "/app/output/bitmap_edit_plan.json 或 null",
  "language": {"code": "bilingual", "order": "zh-en"},
  "fonts": {"family": "Arial", "min_size_px": 12},
  "tool_usage": {"image_tool": "真实调用的工具名或 null", "ocr": "实际 OCR 工具或 unavailable"},
  "omitted_outputs": [{"path": "...", "reason": "blocked_missing_image_tool"}],
  "uncertainties": ["从 label_audit.json 与 label_plan.json 抄录的实际未验证项"],
  "limitations": ["实际缺失的工具/未做的视觉检查/仅估算未实测的布局项"]
}
```

契约若要求标签核对结果字段（如 `label_check_results`/`text_checks`），把 `label_audit.json` 中每个目标的期望文本、实际文本、`content_codepoint_exact`、`first_diff`、语言/顺序与文件路径填进去；不要把未核对项写成通过。最后：

```sh
python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json
```

退出 0 结构通过；退出 3 契约不可解释（人工核对并记录）；退出 2 按报错补齐真实字段/产物。不要在结果或包内写账号、Token、API Key。

## 3. 复用（新图 / 新标签 / 新语言版本）

- 同系列新增或替换图稿：`plan` 抽取同一套 `fonts` 与语言/顺序规则；把新图加入 `--spec.figures`，把新标签按上述目标形状加入 `--spec.labels`，重跑 `plan`；SVG 走 `apply-svg`，位图走 `bitmap-plan`+真实工具+`check-bitmap`；最后 `audit` 全系列。
- 语言版本变化（如上一版英文、本版中英双语）：只改 `--spec.language/order/separator` 与输入给出的 `zh`/`en` 文本并重跑 `plan`；**不沿用上一版的翻译**，不把未给定的译文编出来；缺文本目标保持 unresolved。
- 同一套字体/最小字号/换行规则通过 `label_plan.json` 传递；如果字体要求在 `fonts` 里，所有目标沿用；目标级覆盖只用于输入明确写出的例外。

## 4. 边界与失败处理

- 不翻译、不改写科学内容、不删限定语；不做 Unicode 规范化来“看起来一样”；输入未给的语言文本/顺序/字号/位置一律不猜。
- 没有 `target_ids` 且 `old_text` 在 SVG 中重复/找不到时拒绝编辑并报错；不覆盖 `/input` 原图。
- 字符宽度/bbox/重叠/最小适配字号均为**启发式估算**，不是字体引擎实测；最终仍需在真实渲染/成图上目视确认（有渲染条件时由 Agent 做并记录）。
- 位图编辑的视觉保真（非目标图形是否被改、文字是否清晰不遮挡）脚本无法证明；必须实际看图。OCR 不存在、声明但不可调用、运行失败都分别如实记录，不写成已验证。
- 图像工具/OCR 工具缺失时不做替代性伪造；只交付确定完成的 SVG 产物，把其余输出列为 blocked/omitted 并解释。

## 5. 命令速查

```sh
python -B /skills/weekly-skill/scripts/fix_labels.py --help
python -B /skills/weekly-skill/scripts/fix_labels.py --self-test
python -B /skills/weekly-skill/scripts/fix_labels.py plan --case /input/case.json --task /input/task.md --out /app/output
python -B /skills/weekly-skill/scripts/fix_labels.py plan --case /input/case.json --task /input/task.md --spec /app/work/spec.json --out /app/output
python -B /skills/weekly-skill/scripts/fix_labels.py apply-svg --svg /input/fig.svg --out /app/output/fig_fixed.svg --plan /app/output/label_plan.json
python -B /skills/weekly-skill/scripts/fix_labels.py bitmap-plan --case /input/case.json --task /input/task.md --out /app/output
python -B /skills/weekly-skill/scripts/fix_labels.py check-bitmap --image /app/output/orig_fixed.png --source /input/orig.png --plan /app/output/bitmap_edit_plan.json --json
python -B /skills/weekly-skill/scripts/fix_labels.py audit --case /input/case.json --out /app/output --json
python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json
```

`--self-test` 只建合成夹具并在结束后清理；它验证码位差异（U+2082 vs U+0032、U+00B5 vs U+03BC）、换行重建、不翻译/不猜顺序、`plan→apply-svg→audit`、结构/标签篡改、缺产物、位图 blocked 与 OCR 不可用时的 unverified 路径，不代表任何正式案例结果或分数。

---
name: g01-series-figure-style
description: Unify a series of scientific figures: extract object-asset-style rules from the case, apply them deterministically to editable SVGs, and plan or audit real image-tool renders without fabricating tools, images or visual checks.
---

# G01 系列图的素材与风格统一

把「对象—素材—样式」从案例输入里抽成可复用的 `style_config.json` 与 `asset_map.json`，再用同一套规则处理系列中的每张图：可编辑 SVG 走确定的样式应用与结构校验；位图或重绘需求才调用运行时**真实**的图像工具，并按实际输出做审计。未生成的图不写结果，未声明的工具不假设存在，未做的视觉检查不写通过。

## 0. 运行时硬规则

- 先读 `/input/case.json`、`task.md` 及 `/input` 下文件；**同时先定位并读取 `environment/resources.yaml`**（常见位置 `/input/environment/resources.yaml`、`/app/environment/resources.yaml`、`/environment/resources.yaml`、`/app/input/environment/resources.yaml`；`plan` 会自动按这些路径探测并记录结果）。
- 只把 `resources.yaml` 中真实列出的工具当作可用图像工具；不能用它**推断**未写出的工具，也不能在 `resources.yaml` 缺失时声称有图生图/图像编辑/OCR 能力。脚本只做声明探测与本地命令存在性检查，不执行任何图像工具；真实调用必须由你用运行时接口完成，并保留输出文件与调用记录。
- 输入：`/input/case.json` 和 `/input/task.md`；挂载 Skill：`/skills/weekly-skill`；工作目录 `/app/work`；结果目录 `/app/output`。最终必须写 `/app/output/result.json`，其中包含 `case_id` 并满足案例 `output_contract` 的全部字段。
- 参考预算：**64 次模型请求、900 秒、单次响应含推理不超过 16384 tokens**。不要反复空转重试：先 `plan`，再按 `image_plan` 的请求逐个调用；把已确认可用的产物先落盘，失败项如实记录。
- 只使用标准库 Python；不依赖网络、Pillow、cairosvg、inkscape 等未声明库。缺工具就标记缺失，不用提示词或占位文件冒充图稿。

## 1. 工作流

### 第 1 步：读取输入与资源（只读）

```sh
python -B /skills/weekly-skill/scripts/figure_series.py plan --case /input/case.json --task /input/task.md --out /app/output
```

`plan` 会写四个文件到 `/app/output`：

| 文件 | 内容 |
|---|---|
| `style_config.json` | 可复用样式：字体家族/回退、色板、背景/文字/描边 token、描边宽度与线端、对象颜色、`color_aliases`、图标规则、画布、来源与假设 |
| `asset_map.json` | 对象 ↔ 素材绑定（`asset_id`/`asset_href`/来源 SHA-256）、每图对象列表与数量/方向/节点数、素材与参考图清单、原始输出声明 |
| `image_plan.json` | 路由结果（`editable_svg` / `rasterize_svg` / `image_tool` / `redraw_to_svg`）、受约束提示与调用计划、真实资源探测、缺失工具 |
| `plan_report.json` | 提取统计与来源路径、映射缺口、状态 `ready` / `needs_agent_mapping` / `blocked_missing_tool` / `blocked_missing_input`、假设、不确定项、下一步 |

先读 `plan_report.json` 的 `status`、`status_reasons`、`extraction`、`resources`、`routes`、`uncertainties`。`plan` 只读取与生成配置，**不生成任何图**。

### 第 2 步：提取不足时补 `--spec`（只写输入明说的内容）

自动化抽取兼容常见别名与自由结构，但隐藏案例字段可能不同。若 `status` 为 `needs_agent_mapping`，或你读 `case.json`/`task.md` 后发现对象、素材、图稿或样式值没有抽取全，就根据**原文**写 `/app/work/spec.json`，然后重跑：

```sh
python -B /skills/weekly-skill/scripts/figure_series.py plan --case /input/case.json --task /input/task.md --spec /app/work/spec.json --out /app/output
```

`spec` 的段落会覆盖对应的自动抽取段落（`style` 做字段级合并）；只填输入里明确给出的值：

```json
{
  "case_id": "从 /input/case.json 原样抄写",
  "objects": [
    {"id": "mitochondria", "name": "线粒体", "count": 3, "node_count": 4,
     "orientation": "left-to-right", "asset": "mito_icon", "description": "输入中的科学含义"}
  ],
  "assets": [
    {"id": "mito_icon", "path": "assets/mito.svg", "objects": ["mitochondria"]}
  ],
  "figures": [
    {"id": "fig1", "source": "figures/fig1.png", "outputs": ["fig1_unified.png"],
     "objects": ["mitochondria"]}
  ],
  "outputs": ["fig1_unified.png"],
  "style": {
    "font_family": "Arial",
    "font_fallbacks": ["Noto Sans", "sans-serif"],
    "palette": ["#1f4e79", "#c55a11", "#7f7f7f"],
    "stroke_width_px": 1.5,
    "stroke_color": "#333333",
    "background": "#ffffff",
    "text_color": "#1a1a1a",
    "object_colors": {"mitochondria": "#1f4e79"},
    "color_aliases": {"#ff00ff": "#1f4e79"},
    "icon_style": "line icons",
    "notes": ["task.md 中的样式要求原文"]
  },
  "image_tool": "只写 resources.yaml 中真实存在的工具名；不写则自动选第一个声明的图像工具",
  "recolor_policy": "alias_then_nearest"
}
```

规则：不编造对象、数量、方向、节点数、素材路径、参考图或颜色；`source` 路径相对于 `/input`；`outputs` 只写案例要求/允许的文件名，未给出时脚本会提议 `<stem>_unified.*` 并在 `uncertainties` 中标记。`--spec` 里无法识别的顶层键会列在 `plan_report.extraction.ignored_spec_keys`。

### 第 3 步：核对 `style_config.json` 与 `asset_map.json`

- 逐项看 `style_config.sources`、`assumptions`、`palette_origin`：`built_in_default` 表示输入没给该值，是脚本为统一风格采用的默认（Arial、Okabe-Ito 色板、1.5 px 描边、白底/深灰字）；若输入或 `task.md` 明确给了值，必须用 `--spec.style` 覆盖，不能拿默认值盖掉案例要求。
- 看 `asset_map.mapping_report`：`unmapped_objects`、`ambiguous`、`unreferenced_assets` 必须在交付说明/结果中如实体现；没有素材的图标不要假装已复用。`color_aliases` 只由输入显式映射、参考 SVG 或源 SVG 颜色推导而来，`color_alias_origins` 记录每种来源。
- 对象数量/方向/节点数只来自输入；`objects_inferred=true` 表示该图没有单列对象，使用的是系列清单，**不得**据此给源图里没有的对象强加数量。

### 第 4 步：可编辑 SVG 走确定路径

对 `image_plan.svg_actions` 中 `status=ready_apply_svg` 的项执行（命令也可直接从计划里取）：

```sh
python -B /skills/weekly-skill/scripts/figure_series.py apply-svg --svg /input/figures/fig1.svg --out /app/output/fig1_unified.svg --style /app/output/style_config.json --asset-map /app/output/asset_map.json
```

`apply-svg` 实际做的修改（只改样式/引用，不改科学结构）：

- 字体：对根 `<svg>`、所有 `<text>/<tspan>/<textPath>` 的属性、内联 `style`、`<style>` CSS 规则写入统一 `font-family`（含回退）；输入明确给出统一字号时同样写入 `font-size`。
- 配色：按 `color_aliases`（显式/推导）→ `object_colors` → 已合规色 → `recolor_policy` 最近色（`alias_only` 时不动）重写 `fill`/`stroke`/`stop-color`/`color` 与内联/CSS；无显式颜色的文本写入 `tokens.text`。
- 描边：凡是显式可见描边的元素，统一写入 `strokes.width_px`；`linecap`/`linejoin` 若给定也统一；`stroke.color` 给定则统一描边色。
- 图标引用：把对象映射到的素材复制到 `<out_dir>/assets/`（校验 SHA-256），重写 `<image>`/`<use>` 的 `href`/`xlink:href`，并在带 `data-object` 的元素上写 `data-asset`；按 basename 能匹配旧引用的也会重绑。素材缺失时记 ERROR，不写悬空引用。
- **结构证明**：`apply-svg` 在修改前、修改后、以及序列化重新解析后分别计算结构不变量（元素数与标签计数、全部几何/变换/数据属性、文本哈希、对象标记顺序、对象节点数、方向标记、路径/节点计数，忽略允许改写的样式与引用属性）。三者必须一致才写输出；否则 rc=2 且**不写**目标文件，`*.apply_report.json` 给出差异。原文件始终不改。

读 `*.apply_report.json`：`structure.match` 必须为 `true`，`errors` 为空；`warnings`/`uncertainties`（未解析颜色、最近色碰撞、无文本元素等）要逐条看。返回码：0 通过；3 需复核；2 失败。

### 第 5 步：需要真实图像工具时（位图 / 重绘 / 无 SVG 源）

`image_plan.requests` 每项给出：`tool`（仅当 `resources.yaml` 声明）、`inputs`（源图、素材、参考图）、`prompt`（对象清单+数量/方向/节点数、素材绑定、统一风格、保留约束、输出格式）、`negative_constraints`、`post_checks`、`status`。

- `status=ready_for_agent_call`：现在用运行时真实工具（`tool.name`）按 `prompt` 与 `inputs` 发起调用，把返回的真实文件保存到 `output_abs`。**只有真实调用成功并落盘后**，才在结果里写这个产物；记录所用工具名与输出路径。
- `status=blocked_missing_image_tool` / `blocked_tool_not_declared`：不得调用不存在的工具、不得用自写占位图或提示词冒充结果。保留可确定的 SVG 产物，在 `result.json` 里把对应输出标为缺失/blocked 并写明原因。
- `redraw_to_svg`：只有能输出**真实可编辑 SVG** 的工具才可用；返回位图壳不算完成，应如实标记。
- `rasterize_svg`：源是 SVG、目标是 PNG 等预览时，用 `image_plan.render_actions` 列出的真实渲染器（cairosvg / rsvg-convert / inkscape / resvg / magick / headless Chromium，或 `resources.yaml` 声明的渲染工具）把已套用样式的 SVG 栅格化；没有渲染器就标记缺失，**不要**用生图模型重画来冒充忠实预览。
- 工具调用后，对照源图逐项检查：对象/数量/方向/节点数、素材是否真的被复用、字体/色板/描边是否一致、文本与坐标轴是否被改动。把观察结果（通过/存疑/失败）写进 `result.json`；位图的自动审计只能验证文件类型与尺寸，视觉项必须由你实际看图确认。

### 第 6 步：审计实际输出

```sh
python -B /skills/weekly-skill/scripts/figure_series.py audit --case /input/case.json --out /app/output --json
```

`audit` 读 `style_config.json`/`asset_map.json`/`image_plan.json` 与 `--out` 中真实存在的图稿，写 `/app/output/series_audit.json`，逐文件报告：

- 必需输出是否真实存在且非空（显式声明的输出必须存在；`proposed` 文件名只是建议）；
- SVG：字体、色板/颜色、描边宽度是否合规；外部图标引用与交付素材是否存在；`data-object` 对象是否齐全、节点数与方向是否匹配；与源 SVG 的**非目标结构**（几何、文本、对象、节点、方向、元素计数）是否逐项一致；
- 位图/PDF：文件签名、宽高、与源图尺寸对比；**不声称**已验证视觉内容，明确写 `visual_content: unverified_by_script`，放 `uncertainties`；
- `missing_tools`：缺失的图像工具/渲染器（来自 `resources.yaml` 探测），以及哪些输出因此缺失；
- 退出码：`0` 全部确定项通过；`3` 无硬错误但需人工/视觉复核或工具缺失；`2` 有硬错误（缺产物、结构变化、颜色/字体违规、素材缺失等）。`audit` 只读图稿，不改图稿。

处理：rc=2 必须修到通过或如实降级；rc=3 要逐条在 `result.json` 的 `uncertainties`/`limitations` 里说明并做实际能做的人工检查。不要手改 `series_audit.json`。

### 第 7 步：写 `result.json` 并通过契约校验

`/app/output/result.json` 必须含 `case_id`（原样来自 `/input/case.json`）并满足 `output_contract`。若契约字段名与下列模板不同，按契约改名/增补，但值必须来自真实产物：

```json
{
  "case_id": "与 case.json 一致",
  "status": "completed | partial | blocked",
  "outputs": ["/app/output/fig1_unified.svg", "..."],
  "style_config": "/app/output/style_config.json",
  "asset_map": "/app/output/asset_map.json",
  "image_plan": "/app/output/image_plan.json",
  "audit_report": "/app/output/series_audit.json",
  "tool_usage": {"image_tool": "真实调用的工具名或 null", "renderer": "真实渲染器或 null", "declared_in_resources": true},
  "omitted_outputs": [{"path": "...", "reason": "blocked_missing_image_tool"}],
  "uncertainties": ["从 series_audit.json 与 plan_report.json 抄录的实际未验证项"],
  "limitations": ["实际缺失的工具/未做的视觉检查"]
}
```

只有真实生成且审计过的文件才能写进 `outputs`；`status` 必须与审计/实际完成度一致。最后运行：

```sh
python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json
```

退出 0 是结构通过；退出 3 表示契约不可解释（需人工核对契约并如实记录）；退出 2 按报错补齐真实字段/产物。不要在 `result.json` 中写账号、Token、API Key。

## 2. 复用：新增或替换一张图

`style_config.json`、`asset_map.json` 就是系列的持久规则；新图不重新发明样式：

1. 把新图（`source`）与它的对象清单/输出名加入案例或 `--spec`，保持 `style` 不变（若要更新规则，改 `--spec.style` 并重跑 `plan`，让新 `style_config.json` 成为系列的新版本）。
2. 重跑 `plan` → 新图获得与旧图相同的 `color_aliases`、字体、描边与素材绑定；若把已有 SVG 图替换为新图，旧配色会按同一 `color_aliases` 映射。
3. 新图源是 SVG 就 `apply-svg`；是位图或需要重绘就按新 `image_plan.requests` 调真实工具；最后 `audit` 全系列。`audit` 会检查每张 SVG 与各自源图的结构一致，并检查所有输出是否落在同一套 `allowed_colors` 与字体规则内。
4. 交付新的 `style_config.json`、`asset_map.json`、`image_plan.json`、`series_audit.json` 与图稿；`result.json` 中写清哪些图是本次新生成/替换的。

## 3. 边界与失败处理

- 不创造科学对象、数量、方向、节点数、素材或参考样式；输入没有的对象不因“系列统一”而增删。
- 不伪造工具存在、不伪造工具调用、不把自己写的 SVG/占位 PNG 说成生图模型输出；无工具时只交付确定可做的 SVG，并在结果里标记缺失项。
- 不改写图内文字（本 Skill 只做风格与素材统一；文字修正属于另一类任务）；不对输入文件做原地覆盖。
- 颜色无法解析（未知颜色名、渐变/`url(...)`）时保留原值并记入 `unparsed_colors`/`warnings`，不静默猜测。
- 源 SVG 含复杂 CSS（`@` 规则）、`<use>` 内部符号、混合 tspan 样式或外部字体时，脚本会保留不处理的部分并写入 warnings/uncertainties；需人工核对后如实记录。
- 图片工具生成的位图，脚本**不能**证明对象/数量/风格是否真的保留；必须实际看图核对（必要时用运行时声明的 OCR/视觉工具辅助），并如实写明核对了什么、哪些没核对。

## 4. 命令速查

```sh
python -B /skills/weekly-skill/scripts/figure_series.py --help
python -B /skills/weekly-skill/scripts/figure_series.py --self-test
python -B /skills/weekly-skill/scripts/figure_series.py plan --case /input/case.json --task /input/task.md --out /app/output
python -B /skills/weekly-skill/scripts/figure_series.py plan --case /input/case.json --task /input/task.md --spec /app/work/spec.json --out /app/output
python -B /skills/weekly-skill/scripts/figure_series.py apply-svg --svg /input/figures/fig1.svg --out /app/output/fig1_unified.svg --style /app/output/style_config.json --asset-map /app/output/asset_map.json
python -B /skills/weekly-skill/scripts/figure_series.py audit --case /input/case.json --out /app/output --json
python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json
```

`--self-test` 只在系统临时目录建合成夹具并清理，不读取正式案例、不产生提交答案；它验证了 `plan→apply-svg→audit`、结构篡改/色板篡改/缺产物/缺工具/`--spec` 覆盖六类路径，不构成任何真实生成效果或分数证明。

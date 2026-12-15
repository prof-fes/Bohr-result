# G01 系列图素材与风格统一 Skill

本包是一个可复用的 Harbor Skill（入口 `SKILL.md`），面向「系列科研图稿的素材复用与风格统一」：把案例输入中的对象、素材、参考样式与输出要求，转成可继续复用的 `style_config.json` 与 `asset_map.json`；对可编辑 SVG 做确定性的字体/配色/描边/图标引用应用并证明非目标结构未变；对必须由真实图像工具完成的位图/重绘输出生成受约束的调用计划，并在输出后审计实际文件、如实记录缺失工具与不确定项。

## 包内文件

| 文件 | 作用 |
|---|---|
| `SKILL.md` | 入口与运行流程（运行时先读 `environment/resources.yaml`、预算/路径/契约/复用/失败处理） |
| `scripts/figure_series.py` | 领域脚本：`plan` / `apply-svg` / `audit` / `--self-test`，仅标准库 |
| `scripts/verify_contract.py` | 从共享底座原样复制的 `result.json` 结构校验器（含 `--self-test`） |
| `README.md` | 本说明：命令、输入输出、spec 形状、限制 |
| `examples/minimal_example.md` | 合成示例（虚构数据，不是正式案例答案） |
| `SUBMISSION.md` | 提交说明（好任务 / 好作品 / 好效果） |
| `GITHUB_URL.txt` | 公开仓库目录链接 + `SKILL.md` |

包内只含 UTF-8 文本文件；不含生成的 SVG/PNG、正式答案、轨迹或凭证。运行时生成的图稿与配置写入 `/app/output`，不进入提交包。

## 命令

```sh
python -B /skills/weekly-skill/scripts/figure_series.py --help
python -B /skills/weekly-skill/scripts/figure_series.py --self-test
python -B /skills/weekly-skill/scripts/figure_series.py plan --case /input/case.json --task /input/task.md --out /app/output
python -B /skills/weekly-skill/scripts/figure_series.py plan --case /input/case.json --task /input/task.md --spec /app/work/spec.json --out /app/output
python -B /skills/weekly-skill/scripts/figure_series.py apply-svg --svg /input/figures/fig1.svg --out /app/output/fig1_unified.svg --style /app/output/style_config.json --asset-map /app/output/asset_map.json
python -B /skills/weekly-skill/scripts/figure_series.py audit --case /input/case.json --out /app/output --json
python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json
```

退出码：`0` 通过/就绪；`3` 需复核/需补映射/缺工具（配置或审计报告仍已写出）；`2` 硬失败。`plan` 与 `audit` 都接受 `--resources` 指定 `resources.yaml`、`--json` 打印完整机器可读结果；`apply-svg` 另接受 `--out-dir`、`--report`、`--skip-asset-copy`。

## 工作方式

### 1. `plan`：对象—素材—样式抽取与路由

- 读取 `/input/case.json`、`task.md`、`/input` 下文件与运行时 `environment/resources.yaml`。
- 以别名+递归匹配抽取 `objects`、`assets`、`references`、`figures`、`outputs` 与 `style`；并从输入目录发现未在 JSON 中逐项列出的素材/参考图/图源文件。
- 素材/参考图解析到真实路径，记录 SHA-256；图稿标记源格式与存在性；对象通过 `object.asset`、`asset.objects`、名称匹配建立映射，歧义不硬选。
- 字体、色板、描边等按结构化键和文本规则提取，记录每个值的来源路径；缺失值用带 `built_in_default` 标记的保守默认（Arial、Okabe-Ito 色板、1.5 px 描边、`#ffffff` 背景、`#1a1a1a` 文字），不冒充输入要求。
- 颜色映射：`color_aliases` = 输入显式映射 + 源 SVG 推导（彩色按使用频次一一分配色板，中性色映射到文字/描边/背景 token，避免把不同类别压成同色）；新遇到的颜色在 `apply-svg` 阶段按 `alias_then_nearest` 映射并记入报告；`alias_only` 可完全关闭最近色映射。
- 自动路由：SVG→SVG 走 `editable_svg`；SVG→PNG 走 `rasterize_svg`（真实渲染器）；位图/无源图→位图走 `image_tool`（需 `resources.yaml` 声明的工具）；位图→SVG 标为 `redraw_to_svg`（只有能输出真实 SVG 的工具才可用）。
- 工具探测：解析 `resources.yaml`（优先可选 PyYAML，否则内置小 YAML 子集解析器，再退化为行扫描），仅把声明的图像生成/编辑、OCR、渲染工具分类记录；对命令/模块做存在性探测，不执行。`image_plan.requests[].tool` 只可能是已声明工具或 `null`。
- 输出 `style_config.json`、`asset_map.json`、`image_plan.json`、`plan_report.json`。

### 2. `apply-svg`：确定应用 + 结构证明

- 对 SVG 根、`<text>`/`<tspan>`、内联 `style` 与 `<style>` CSS 写入统一 `font-family`（及明确的字号）；重写 `fill`/`stroke`/`stop-color`/`color`；对可见描边元素统一 `stroke-width`（及明确的 `linecap`/`linejoin`/描边色）；为文本补 `tokens.text` 填充。
- 图标引用：把映射素材复制到 `<out_dir>/assets/` 并校验 SHA-256；重写 `<image>`/`<use>` 的 `href`/`xlink:href`（保留 `#fragment`），为 `data-object` 元素写 `data-asset`。也可按旧 `href` basename 匹配素材。
- 结构不变量在修改前、修改后、序列化重解析后各算一次：元素数/标签计数、非样式属性（几何、变换、`data-*`、`id` 等）、非样式内联声明、可见文本与文本哈希、对象标记顺序、对象节点数、方向标记、路径/节点计数。全部一致才写输出；否则不写并返回 2。
- 报告 `*.apply_report.json`：`structure`、`changes`（每条含位置/属性/旧值/新值/依据）、`asset_copies`、`asset_bindings`、`color` 摘要、未解析颜色、warnings/uncertainties/errors。

### 3. `audit`：只审实际文件

- 必需输出（案例/`spec` 显式声明的图稿）必须存在且非空；`proposed` 文件名不当作硬要求。
- SVG：字体家族合规、所有显式颜色在 `allowed_colors`、描边宽度统一、外部图标引用可解析、映射素材已交付、`data-object` 对象/节点数/方向匹配（有标记时）、与源 SVG 的非目标结构一致。
- 位图：只验证文件签名、大小、宽高与源图尺寸关系；视觉内容标 `unverified_by_script`，并要求人为看图。
- 记录 `missing_tools`（需要但未声明/不可用的图像工具、渲染器）与 `uncertainties`。写 `series_audit.json`；退出 0/3/2。

## `--spec` 形状

`spec` 用于字段名不在脚本别名内的案例，或自动抽取不全时由 Agent 依据输入原文补充。顶层键：`case_id`、`objects`、`assets`、`references`、`figures`、`outputs`、`style`、`image_tool`、`recolor_policy`、`notes`。列表段落覆盖自动抽取，`style` 字段级覆盖。`figures[].outputs` 也可写对象 `{path, format, description}`；`assets[]` 可含 `id/path/objects/description`；`objects[]` 可含 `id/name/count/node_count/orientation/description/asset/figures/counts_by_figure`。`style` 支持 `font_family`、`font_fallbacks`、`font_size_px`、`min_font_size_px`、`palette`、`object_colors`、`color_aliases`、`stroke_width_px`、`stroke_color`、`linecap`、`linejoin`、`background`、`text_color`、`icon_style`、`canvas`、`notes`。完整例子见 `SKILL.md` §1 第 2 步与 `examples/minimal_example.md`。

## 限制（设计上诚实标注）

- **公开案例未暴露**：本包未见过 G01 的 4 个隐藏案例或任何真实生图结果；抽取器面向常见字段别名与文件布局，不能保证命中所有私有 schema，未命中的部分需 Agent 写 `--spec` 并如实说明。不存在“已跑过正式案例”的声明。
- **本地无图像工具/渲染器/图像库**：开发环境没有 `environment/resources.yaml`、没有 cairosvg/inkscape/Pillow 等；因此从未真实调用生图模型，也未生成 PNG 预览。`plan/apply/audit` 的确定性路径用合成夹具实测；位图分支只验证了“无工具→blocked、不伪造产物、缺失输出被审计报错”的降级路径。
- **不能机器判断位图视觉保真**：位图输出是否真的保留对象、数量、方向、节点数、字体与色板，需要 Agent 实际看图（或用运行时真实声明的 OCR/视觉工具）核对；本脚本只检查文件层。
- **SVG 覆盖边界**：支持 presentation attributes、内联 `style`、简单 `<style>` CSS 规则、`<image>`/`<use>` 外链、`data-object`/`data-node`/`data-orientation` 标记。含 `@` 规则 CSS、复杂嵌套 `<use>` 符号、混合 tspan 样式、外部字体或需重排标签的图稿只做保守处理/标记，需人工复核。没有 `data-object` 标记的 SVG 无法语义核对对象/节点/方向，会进入 `uncertainties`（`needs_review`）。
- **默认样式是显式假设**：输入未给字体/色板/线宽时使用内置默认并在 `style_config.assumptions` 标记；若隐藏案例在 task.md 中以自然语言给出了脚本未识别的样式约束，Agent 必须通过 `--spec.style` 补入，否则会偏离案例要求。
- **`--self-test` 是合成夹具**：测试 `parse_yaml_subset`、资源探测、`plan→apply-svg→audit`、几何/色板篡改检测、缺产物、缺工具、`--spec` 覆盖；不代表真实模型效果或平台评分。

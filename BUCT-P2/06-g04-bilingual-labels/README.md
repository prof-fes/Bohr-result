# G04 文字修正与中英双语排版 Skill

入口 `SKILL.md` 的可复用 Harbor Skill：只按输入给定的准确文字、语言版本与中英顺序修正图稿标签——可编辑 SVG 做逐码位安全替换、换行/最小字号/边界估算与非目标结构证明；位图原图用运行时**真实**图像编辑工具（按精确提示调用）并在输出后做 OCR（仅当真实 OCR 存在）与人工核对；缺工具、缺文本、缺顺序均如实标记，不翻译、不删限定语、不伪造结果。

## 包内文件

| 文件 | 作用 |
|---|---|
| `SKILL.md` | 入口：文本来源规则、运行时资源读取、完整流程、spec 形状、复用、失败处理、预算/路径/契约 |
| `scripts/fix_labels.py` | 领域脚本：`plan` / `apply-svg` / `bitmap-plan` / `check-bitmap` / `audit` / `--self-test`，仅标准库 |
| `scripts/verify_contract.py` | 从共享底座原样复制的 `result.json` 结构校验器（含 `--self-test`） |
| `README.md` | 本说明：命令、输入输出、限制 |
| `examples/minimal_example.md` | 合成示例（虚构数据，不是正式案例答案） |
| `SUBMISSION.md` | 提交说明（好任务 / 好作品 / 好效果） |
| `GITHUB_URL.txt` | 公开仓库目录链接 + `SKILL.md` |

仅 UTF-8 文本文件；不含生成的图、正式答案、真实 OCR 输出或凭证。运行时产物写 `/app/output`，不进提交包。

## 命令

```sh
python -B /skills/weekly-skill/scripts/fix_labels.py --help
python -B /skills/weekly-skill/scripts/fix_labels.py --self-test
python -B /skills/weekly-skill/scripts/fix_labels.py plan --case /input/case.json --task /input/task.md --out /app/output
python -B /skills/weekly-skill/scripts/fix_labels.py plan --case /input/case.json --task /input/task.md --spec /app/work/spec.json --out /app/output
python -B /skills/weekly-skill/scripts/fix_labels.py apply-svg --svg /input/fig.svg --out /app/output/fig_fixed.svg --plan /app/output/label_plan.json
python -B /skills/weekly-skill/scripts/fix_labels.py bitmap-plan --case /input/case.json --task /input/task.md --out /app/output
python -B /skills/weekly-skill/scripts/fix_labels.py bitmap-plan --image /input/orig.png --plan /app/output/label_plan.json --out /app/output
python -B /skills/weekly-skill/scripts/fix_labels.py check-bitmap --image /app/output/orig_fixed.png --source /input/orig.png --plan /app/output/bitmap_edit_plan.json --json
python -B /skills/weekly-skill/scripts/fix_labels.py audit --case /input/case.json --out /app/output --json
python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json
```

退出码：`0` 通过/就绪；`3` 需复核/补输入/缺工具（报告仍写出）；`2` 硬失败。`apply-svg` 另有 `--figure`、`--out-dir`、`--report`、`--json`；`bitmap-plan`/`check-bitmap` 支持 `--figure`、`--tool`、`--report`、`--json`，`check-bitmap`/`audit` 支持 `--no-ocr`；`--resources` 可显式指定 `resources.yaml`。

## 工作方式

### `plan`（不改图）

- 读 `case.json`/`task.md` + 可选 `--spec`，抽取图稿、输出、标签目标、语言/顺序/分隔符、字体/最小字号/行高、画布。
- 语言只采信显式字段/明确指令（含 `target_language`、`language_version`、task.md 的“输出语言/中英双语/保持英文”等）；**从不用提问语言推断输出语言**，也不从 `zh` 文本“翻译”出 `en`。
- 期望文本组装：字面 `new_text` 直接使用；`zh`+`en` 只有在输入给出顺序时按 `separator`（默认 `\n`）拼接；缺语言文本、缺顺序、双语字面文本只含一种语言→unresolved 并写明原因；`--spec` 可覆盖。
- 输出 `label_plan.json`：每个目标的 `expected_text`、`expected_paragraphs`、`expected_codepoints`（逐码位 U+ 表）、`old_codepoints`、`language`/`order`/`separator`、`status`、`issues`、定位方式（`target_ids`/`old_text`/`none`）、布局提示；以及 `figures`、`fonts`、`assumptions`、`uncertainties`、`next_steps`。

### `apply-svg`（确定编辑 + 结构证明）

- 只改目标 `<text>`：按 `target_ids` 或唯一 `old_text` 定位（多匹配/找不到/旧文本不符→不猜、记 unresolved）；写入期望文本：单行直接写，多行/换行写为带绝对 `x/y` 的 `<tspan>`，保留 `text-anchor`、`transform`、`id` 等，并把旧 tspan 的公共样式提升到 `<text>`；`font_family` 仅当输入给出时写入，不改非目标字体；目标字号按换行/边界需要缩小但不低于输入最小字号（或内置 8 px 估算下限）。
- 布局估算：逐字符 em 宽度（CJK 全角 1.0em，拉丁按类别，组合符 0；`text_width_px`）→ 贪心换行（拉丁按空格断行并把断行空格记入 `joins`，CJK 按字断行，不拆英文词/数字/科学符号）→ 文本块 bbox（ascent 0.8em、descent 0.25em、行高系数默认 1.25）→ 在 `box`/画布内平移并记录 `position_shift_px`。同时给出 `estimated_min_fit_font_size_px`、`within_bounds`、`overflow`、`line_widths_px`、`bbox_*_estimate`，明确标注 `heuristic_em_width_v1 (not real font metrics)`。
- 验证：`check_lines_against_expected` 用“插入的换行/断行空格”做逐码位重建（`visible_exact`、`content_codepoint_exact`、`layout_breaks_only`、`joins`、`first_diff` 的 expected/actual U+ 码位）；字符串比较**不做** Unicode 规范化。非目标结构：标签子树之外所有元素按文档顺序记录 `tag + 排序后的全部属性 + 文本`，修改前/后/序列化重解析后必须相同；否则不写输出并返回 2。源 SVG 不被修改。
- 写 `*.apply_report.json`：`applied[]` 逐目标、`unresolved[]`、`non_target_structure`、`warnings`/`uncertainties`/`errors`。

### `bitmap-plan` / `check-bitmap`（位图）

- `bitmap-plan` 只生成 `bitmap_edit_plan.json`：为每张位图原图生成 `requests[]`，含精确提示（旧文本/新文本 JSON 转义、期望行、语言与顺序、box/位置/最大宽/最小字号、禁止替换形近字符/翻译/删限定语/改非目标图形、输出同尺寸同格式）、`labels[]`、`negative_constraints`、`post_checks`。工具只可能来自 `resources.yaml` 声明的图像编辑/生成工具（优先 `image_edit`）；无声明→`blocked_missing_image_tool`、`tool=null`，不生成任何图。
- `check-bitmap`：文件签名/大小/宽高与源图尺寸；OCR 只在真实本地 `tesseract` 存在时运行（`--list-langs` 探测语言；中文/双语尽量 `chi_sim+eng`，失败回退 `eng`），按去空白子串辅助核对，**不是码位证明**；无 OCR→`ocr.status=unavailable`、`label_match=unverified`；`resources.yaml` 声明 OCR 但本地无法调用→`declared_not_invocable`。位图有效时永远 `needs_review`（rc=3），不自动判 pass。

### `audit`（只审实际产物）

- 必需输出必须存在且非空；SVG 逐目标核对码位、次数、最小字号（低于要求→ERROR）、旧文本残留（warning）、估算超宽/越界/文本重叠（warning）、与源 SVG 的非目标结构（不一致→ERROR；源非 SVG/目标定位失败→`match=null` + uncertainty）。
- 位图走 `check-bitmap` 同款检查；无工具/无 OCR 记录在 `missing_tools` 与 `uncertainties`。写 `label_audit.json`；退出 0/3/2。

## 限制（诚实标注）

- **公开案例未暴露**：未见过 G04 的 4 个隐藏案例或任何真实编辑结果；抽取器面向常见字段别名与文件布局，私有的标签表/双语结构可能需 Agent 依据输入写 `--spec`（不命中的字段不会凭空生成）。
- **本地无图像编辑工具、无 OCR、无图像库**：开发环境没有 `environment/resources.yaml`、没有 tesseract、没有 Pillow；因此从未真实调用图像编辑工具，也未对真实位图跑过 OCR。实测的是 SVG 确定性路径、码位/换行/结构/审计逻辑与位图 blocked、无 OCR unverified 的降级路径。
- **布局是估算**：字符宽度、bbox、最小适配字号、文本重叠均为启发式（`heuristic_em_width_v1`），不等于真实字体引擎结果；复杂字体/旋转/沿路径文本（`<textPath>`）需人工复核，报告会标 `has_transform` 不确定项。
- **位图保真无法自动证明**：非目标图形/标签是否被图像工具改坏、文字是否清晰不遮挡、双语顺序视觉是否正确，脚本无法验证；必须实际看图，OCR 仅辅助。无 OCR 时 `label_match=unverified`，不写成通过。
- **SVG 覆盖边界**：目标是 `<text>` 元素（可含直接 `<tspan>` 行）；同一标签拆成多个互不相关元素时需分别列为目标（或 `target_ids` 全给且期望相同）；含 `<textPath>`/混合 tspan 样式/外部 CSS 的复杂标签只做保守处理并记 warning；不做任意图形/路径编辑。源是位图却要求可编辑 SVG 时脚本不会“矢量重建”，需真实重绘工具或人工处理并如实标注。
- **未见到的语言/文本不补**：不翻译、不生成未给出的译文、不擅自选顺序；`--self-test` 的合成夹具不代表任何正式案例结果或分数。

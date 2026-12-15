# SUBMISSION

## 好任务

科研组把一份已有学术汇报稿迁到会议/期刊/答辩指定模板时，真正困难的是「内容还在，版式关系没了」：新模板的母版、版式、占位符、字号层级、主题字体和配色与旧稿不同；直接换配色或把文字粘进默认文本框，会让母版继承失效、标题和正文挤出边界、图片被拉伸、图表页错位，最后几页还停在旧模板。只看导出 PDF 很难发现这些问题，下一次修改又会把版式改坏。

本题值得做的地方在于把「模板适配」变成可检查的工程约束：每页用了目标模板的哪个真实版式、哪些真实占位符（slide → layout → master → theme 关系可复核）、文本在什么字号下如何装进版式容器、图片以什么比例/裁切策略进入容器、是否发生溢出/缺图/缺字体/无合适占位符，以及这些内容来自源稿的哪一页哪个形状（或大纲的哪条来源定位）。本 Skill 只做这一件事，并把不能诚实完成的部分显式记录为缺口和修复建议，而不是靠无限缩字或编造预览把结果“做得像”。

## 好作品

入口是 `SKILL.md`，唯一领域脚本是 `scripts/deck_tool.py`（纯标准库；`python-pptx`、Pillow、pypdf 均为运行时探测的可选依赖），最终门禁是复制的 `scripts/verify_contract.py`。输入是实际运行时的 `/input/case.json`、`task.md` 和目标模板、源 deck 或显式 outline（`/input` 下实际文件）；**提交包内没有任何模板、deck、图片、正式答案或隐藏案例结果**，`examples/minimal_example.md` 明确标注为合成示意。

关键流程：

1. **真实模板审计**：用 `zipfile` + `xml.etree` 直接读 OOXML 的 slide size、master、`p:txStyles`、layout 名称/类型/占位符（type、idx、几何、insets、`lstStyle`）、主题字体（latin/ea/cs 与 Hans/Hant 脚本回退）、主题配色；无显式 `a:xfrm` 的占位符按 layout → master 解析几何并记录来源。`.potx/.ppsx` 只在 `work/compat` 做内容类型重包装（记录在 `changes`），不动 master/layout/theme。
2. **内容提取与证据**：源 deck 用原始 OOXML 读取（无 python-pptx 也可），提取标题/副标题/正文层级、图片（落盘 `work/assets` 并保留 SHA-256）、原生表格、备注；按源 layout 解析后的真实几何做栏位/图注判定、两栏与图+文角色识别；每条证据是 `源deck#slide N / shape ...` 锚点。若给定显式 Markdown/JSON outline，则逐页 `[source: ...]` 成为证据；没有来源定位的页只报 `evidence_missing` 警告，不编造。图表/SmartArt/视频等不能无损迁移的源内容报 error gap 并给重绘/重建建议。
3. **内容→版式/占位符映射**：对目标模板每个真实 layout 做评分（角色/类型亲和、版式名提示、真实 title/subtitle/text/picture/table 槽位、容量、源 layout 提示、候选槽位的实际文本拟合检查）；不是固定 index。标题/副标题/正文/图注/图片/表格按槽位类型和栏位顺序分配；显式 `layout:` 请求优先并在不存在时告警回退。
4. **版式约束**：文字拟合使用显式字符宽度/行高估算和 4% 安全余量；字号阶梯最多 5 步 `[1.0, 0.92, 0.85, 0.78, 0.72]`，并受可读性下限约束（标题 24pt、正文 14pt 起、图注/表格 10pt、页脚 8pt；下限不超过模板自身基准）。到末级仍溢出时不再缩字：默认保留内容并报 `text_overflow` + 修复建议；`--on-overflow gap-page` 会输出可见的 GAP PAGE 并把原文逐字移入演讲者备注。标题永不截断、不无限缩小。图片只用等比 contain（默认，留白居中）或显式请求的等比居中 crop，`scale_x == scale_y`、distortion 0，并审计实际 XML 矩形/裁切/纵横比；表格是可编辑原生表，列宽/行高/字号按内容计算，溢出报 `table_overflow`；无正文占位符时用主题字体 token 的 fallback 文本框并在安全版心内，重叠则报缺口并把内容留在备注，不静默丢内容。
5. **真实继承构建与回读审计**：装得上 `python-pptx` 时，以目标模板新建 deck（仅删模板自带示例页），从目标 layout 添加每页，写入克隆的占位符；标题/正文保持模板字体与颜色继承，需要缩字/派生字号时才显式设字号；图片写入 picture 占位符或以 `p:ph idx` 链接到 content 占位符；表格为原生 graphicFrame 并链接 `p:ph`；页码克隆目标 layout 的 slide-number 占位符并写 `a:fld type="slidenum"` 域；页脚用模板 footer 占位符；备注页保存讲稿与 `[evidence/...]`。保存后重新打开包审计：slide→layout rel 目标、layout/master/theme 部件 SHA-256 与模板一致、计划中的 `p:ph` idx 全部存在且无多余占位符、文本/表格/图注逐字保留、备注一致、页码域正确、图片尺寸/比例/裁切/边界、全部元素在页内、模板示例文本未泄漏、标题位置按 layout 一致。
6. **渲染与契约**：探测本机 `soffice/libreoffice`；有则真实转 PDF 并比对页数，无则 `render=unverified` 且不生成任何预览。运行时可用宿主 office 转换工具把实际构建的 pptx 渲染成真实 PDF/PNG 放到 `/app/output/render`，再用 `--render-dir` 让工具复制并比对页数，只有页数一致才 `verified`。`result.json` 含输入标识、主结果、证据、来源、运行状态、不确定性、缺口、变更、渲染与审计；工具读取实际 `output_contract`（JSON Schema、包装 schema、required 列表或字段映射），保留原生字段、把真实值映射到常见别名，不能映射的留在 `contract.unresolved` 不编造；写完后实际运行 `verify_contract.verify` 并把结果写回 `verification`。`status=success` 仅在「deck 已构建 + 保存包审计 pass + render verified + 无 error gap + verify_contract pass」时成立；否则为 `partial` / `blocked` 并列出 `degraded` 原因；`render` 未验证时即使 deck 完整也不会写成 success。没有 `python-pptx` 或 `--plan-only` 时完整产出模板审计、映射计划、计划几何审计、报告和 result，状态 `partial`，不伪造 pptx。

适用条件：给定真实目标模板（`.pptx/.potx/.ppsx`）和源 deck 或显式 outline；需要学术页级主线/证据映射/可编辑输出/版式继承检查。不适用：从零生成论文内容或图表、声称隐藏案例结果、把图片当唯一可编辑内容、或要求自动改写/删减论文事实来凑页数的场景。无合适版式、溢出、缺图、缺字体、缺渲染器、无源内容、固定页数不符等均有明确缺口或修复建议，详见 `SKILL.md` 的失败处理表。

## 好效果

**未做平台对照，不声称任何分数或隐藏案例结果。** 本地只做了可复核的合成烟测（fixtures/输出都在 `work/task-10/`，不随提交包发布；全部为自造数据，非正式案例），并如实记录如下。

已实际验证（运行环境：运行时 Python 3.12.14 + python-pptx 1.0.2；`py` 3.13.5 无 python-pptx 用于降级验证；真实 PDF 由宿主 `document_convert` 渲染，本机无 LibreOffice，故脚本自身的本地渲染探测为 unavailable，真实验证走 `--render-dir`）：

| 合成场景 | 实际结果 |
|---|---|
| `--self-test`（纯标准库 `py`，无 python-pptx） | `PASS (101 checks)`；覆盖几何/换行/字号阶梯与下限、contain/crop 比例、表格、Markdown/JSON 大纲、主题解析、版式选择、溢出/gap-page、缺图、约束、字体审计、契约别名映射/不编造、路径键清理 |
| 8 页 Markdown outline → 16:9 自定义主题模板（11 个 layout，模板自带 2 个示例页，Georgia + Microsoft YaHei，accent1 `#1F4E79`） | `status=success`，`verify=pass`（JSON Schema 契约，`page_evidence` 由别名映射），`render=verified`（真实 PDF 8 页），0 error / 0 warning gap；保存包审计 pass：slide-layout 关系 8/8、theme/master/layout 字节未变、文本/备注逐字保留、图片 contain 实际纵横比误差 0.0、全部在页内、页码 8/8；每页 title/正文/图注字号记录在 `page_audit.json`（正文最小 14pt；标题按阶梯在 20–44pt）；8 页全部使用真实 layout/占位符；page 4/5 的图注条为明确记录的 fallback 文本框（非占位符） |
| 8 页源 deck（4:3、旧主题）→ 同一 16:9 模板 | `status=success`，`verify=pass`（required-names 契约），`render=verified`（真实 PDF 8 页），0 error / 0 warning gap；8 页全部由真实 placeholder 承载（`fallback_shape_pages=[]`），两栏、图+文、表格、图注、收尾页均按内容重映射；19 条源形状锚点证据保留；4:3→16:9 无拉伸（contain 误差 0.0） |
| 只读 `--plan-only` + 缺 `python-pptx`（`py` 3.13.5） | `status=partial`（`plan_only; python_pptx_missing; render_unverified`），`verify=pass`（契约不含预览字段）；写出模板审计、映射计划、计划几何审计、报告与 result；`pptx_path=null`，无 pptx 伪造 |
| `--on-overflow gap-page` 溢出 + 缺图场景（3 页） | `status=partial`（`error_gaps`），`render=verified`（真实 PDF 3 页），`verify=pass`；page 1 为可见 GAP PAGE，原文逐字在备注（`notes_match_plan=true`）；page 2 `[figure missing]` 提示 + 原文 bullet，无假图；gaps：`text_overflow(gap_page)`、`missing_image`，均有修复建议 |
| 显式 `--image-fit crop` | 保存包审计 pass；2 张图按等比居中 crop（crop 左右各 0.258/0.190，纵横比误差 2e-6，`scale_x=scale_y`），并各产生 `image_cropped` 警告提示核对坐标轴/图例；默认 `auto/contain` 仍为推荐 |
| 缺字体模板（主题 major 改为未安装字体） | `font_missing` 警告 + 建议已安装回退；主题声明未改写；本地已安装的 Calibri/Microsoft YaHei 判为 installed；未知可用性在自测中判 unknown 而非 missing |
| `.potx` 模板 | 记录 `template_package_rewrapped`（仅内容类型重包装）后构建；审计 pass、`verify=pass`；`--render none` 时如实 `render=unverified`、`partial` |
| 不可嵌入图 / 损坏图（合成两页） | SVG：`unsupported_image_format` error + 可见 `[figure not embedded: unsupported format .svg]`，不静默转格式，该页按纯文本版式处理；损坏 PNG：`image_embed_failed`，构建不崩溃，图位为可见提示框，其余内容/页码照常，保存包审计如实报该页 `picture count 0 != planned 1` 与缺失占位符并给 `output_audit_issue`；`verify=pass`、`partial` |
| 固定页数约束冲突（outline 8 页、显式要求 9 页） | `constraint_violation` error gap，`constraint_checks.slide_count={actual:8, expected:9, status:"fail"}`；不静默删并页；`plan-only` 下契约因缺预览失败、exit 2 |
| 缺源 / 缺模板 | `status=blocked`、exit 2；缺源仍产出模板审计 + 计划/审计 + 报告；缺模板产出报告/result 并明确 `template_missing`，不冒用默认模板 |

与「直接复制默认模板 + 粘贴文字」的朴素做法相比，本作品提供的确定性增益是**可复核的**而非自评分数：保存后的 PPTX 被重新打开核对 layout/master/theme 部件哈希与 `p:ph` 继承，文本逐字比对、图片比例/裁切/边界实测、溢出与缺口精确到页与数值，且渲染仅在有真实预览文件且页数一致时才算 verified。局限：文本拟合是带安全余量的估算而非字形测量，真实渲染是最终视觉依据；渲染验证比对文件与页数，不替代逐页人工目检；本地真实 PDF 由宿主转换器生成，不是脚本内置 LibreOffice 输出；未运行任何隐藏案例、平台白板或 A/B 对照，因而不报告增益分数；具体限制见 `result.json` 的 `uncertainty`/`limitations` 与 `SKILL.md`。

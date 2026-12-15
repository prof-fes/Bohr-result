# SUBMISSION

## 好任务

论文是连续的叙述，学术汇报却是页级的离散表达：一页一个主张，主张背后要挂着论文里的某张图、某张表或某段原句，还要在给定模板里排得下、讲得通、数字和单位经得起追问。真实科研流程里最常见的失败不是"生成不出幻灯片"，而是看起来像 PPT、却经不起核对：把摘要和正文按顺序贴进页面、讲第三页时引用了不存在的图、把示意图当成实验数据、数值或单位在搬运中被改写、长句溢出或字号被压到看不清、模板母版和页脚被覆盖、讲稿只是把页面文字再念一遍、导出后字体被替换。

这道题值得做，是因为它把"论文内容如何变成可讲、可核验、可编辑的学术 PPT"单独抽了出来：不负责替作者做科研结论，也不负责科研绘图美化，而是负责主线重写、页级证据定位、讲稿与页面分离、模板约束下的可编辑生成、真实渲染与可复核降级。本作品把这条链路做成一个可被 Agent 调用的 Skill：Agent 读真实论文和图、写页级计划，工具用确定性检查守住来源、数字、图注、单位、讲稿、页数与模板，不把编造的证据或伪造的产物写进结果。

## 好作品

入口是 `SKILL.md`，核心是一个领域脚本 `scripts/deck_tool.py`（子命令 `inspect` → `figures` → `plan` → `build` → `audit` → `render` → `finalize`，另有 `--self-test`），最后由任务提供的 `scripts/verify_contract.py` 检查真实 `result.json`。提交包只有 7 个文本文件，不含 pptx/pdf/png 等二进制，也不含预生成答案。

- **真实输入、真实来源**：`inspect` 自动发现 `/input` 中的 case/task/论文/模板，逐 PDF 页抽取文本（`pypdf`，回退 `pdftotext`），报告模板母版、版式、占位符几何与起始 deck 的既有页面；PDF 加密、无文本层、缺依赖都会如实记录，不靠标签猜内容。
- **逐页主张与证据**：Agent 从原文写 `plan.json`（主线 + 每页 role/title/claim/bullets/notes + evidence：定位、PDF 页、逐字 quote、图注、真实图片及来源）。`plan` 用 Unicode/空白/标点归一的逐字比对验证 quote/caption 是否在原文对应页（支持跨页），校验 `Fig. N`/`Table N`/`公式` 引用与证据标签、图注编号和文字是否一致。
- **数字、单位、示意图防错**：幻灯片上的数字必须能在证据 quote/caption、视觉读数声明、所引页或全文找到；只出现在别的页或全文都没有会报错；百分比符号不一致会告警。单位按物理单位表抽取并与证据核对（`℃/°C`、`µ/μ`、`%`/`percent` 等等价形式归一）；只在图里读到的数值/单位须显式写入 `evidence.numbers/units` 并标为"需人工看图确认"（`--strict` 下升级为错误）。示意图/方法图/背景若被标成 `result` 的唯一证据会被拒绝；图注出现 schematic/示意图 等字样会提示复核。
- **讲稿与页面分离**：每页必须有讲稿，写入真实 PPT 备注并回读比对；讲稿照抄标题/主张和多数要点、占位符文字、过短都会报错；讲稿里的可疑数字也会非阻断提醒。
- **真实模板与可编辑生成**：`python-pptx` 可用时，基于实际提供的模板/起始 deck 构建 `deck.pptx`：填充母版版式里的原生占位符（保留模板段落/字体样式作为基底），用原生文本框加来源行、页码、图注与回退文本，插入真实图片（等比 contain，不拉伸；图片占位符插入后清除裁剪矩形），写入备注；保留 master/layout/theme 部件并逐部件哈希核对；支持 `template`（清页按版式重建）和 `starting_deck`（按序复用、清掉旧占位符文字、原位替换图片占位符、保留装饰形状）两种模式。构建后做几何/文本溢出估计、重叠检测与 OOXML 回读。
- **真实渲染检测**：`render` 依次检测 LibreOffice/soffice、unoconv、自定义命令，真实转换 PDF 并栅格化 PNG，记录渲染器版本、命令、返回码、耗时、日志与文件哈希；没有渲染器时如实返回 `unavailable`、退出 3，不伪造预览。若宿主另有 office/PDF 渲染器，可把真实 PDF/PNG 放进 `/app/output/previews/`，`finalize` 会以 `present_external` 如实标注来源。
- **诚实的失败与契约映射**：缺 `python-pptx` 或指定模板缺失时 `build` 返回 `blocked`（退出 3）且不写假 pptx；已生成的 outline/evidence_map/speaker_notes 保留。`finalize` 从真实 `/input/case.json` 读取 `case_id` 与 `output_contract`，自动映射常见字段，未知/嵌套字段由 Agent 按真实契约在 `contract_map.json` 用 `$ref`/`$value` 映射，随后写出 `result.json` 并运行 `verify_contract.py`；状态如实区分 `success/partial/blocked/failed`。

适用范围：有真实论文/研究材料（PDF/文本）与真实 `.pptx` 模板或起始 deck 的学术汇报任务；支持中英文内容、16:9/4:3 模板和常见占位符版式。不适用于：把论文精读结论本身外包给工具、旧 `.ppt` 未转换、扫描件无 OCR 且无任何文本层、要求科学重分析或伪造数据/图片的场景。

## 好效果

**没有可报告的隐藏案例分数或白板对照成绩**：本作品没有运行隐藏案例，也没有做与基础 Agent/白板的正式对照；以下只列本次实际跑过、可复核的本地验证（全部基于明确标注的合成夹具，位于 `work/task-08/`，不在提交包内）。

- **系统默认 `py` 3.13.5（无 python-pptx）**：`py -B scripts/deck_tool.py --self-test` → rc=0。纯标准库覆盖 quote 归一化/页码、等价单位、编号剥离、计划与证据映射、11 个篡改用例（数字无依据、图引用无证据、讲稿照抄、缺证据、示意图当结果、超页数、单位不符、quote 编造/错页、图注编造、图片缺 provenance）均被对应错误码拦截；可选 python-pptx 冒烟明确打印 `SKIPPED`，不冒充已测。
- **自带运行时 `python.exe` 3.12.14（python-pptx 1.0.2、pypdf 6.21.4、Pillow 12.3.0）**：同一 `--self-test` → rc=0。真实生成并回读 4 页合成 `.pptx`（python-pptx build、slides=4、notes=4、media=1、stdlib 回读一致），`audit` rc=0、errors=0，并用自造 `output_contract` + `contract_map` 跑通 `finalize`（rc=0，契约 pass）。
- **合成端到端（2 页带内嵌 JPEG 的真实 PDF + 16:9 模板 + 5 页计划）**：`plan` rc=0（5/5 quote 页码验证、1/1 图注验证、8 个数字、2 个单位全部有据）；`build` rc=0（5 页、5 条备注、1 张真实抽取的内嵌图，13 个母版/版式/主题部件逐一哈希保持）；`audit` rc=0（0 error，仅 1 条"缺结论页"提醒）；本机没有 soffice/unoconv，`render` 如实返回 `unavailable`、rc=3 且未写任何假预览；随后用宿主真实 LibreOffice 渲染出 5 张 1920×1081 PNG 与 5 页 PDF，放入 `previews/` 后 `finalize` rc=0、`status=success`、`preview.status=present_external`；`verify_contract.py --json` → `status: pass`、`contract_status: pass`、`checked_files=20`，两个自定义契约字段（`deck_path`、`rendered_previews`、`slide_count`）经 `contract_map` 正确解析。实际渲染图已目检：5 页无溢出/裁切，第 4 页图、图注、来源行与页码完整。
- **起始 deck 适配（4 页旧 deck → 5 页计划）**：复用前 4 页并清掉旧标题/副标题/正文/讲稿，装饰文本框保留；无图计划页保留原图片占位符时给出 `existing_picture_kept` 告警而非静默；结果页用原生文本框补正文并放图；`audit` rc=0（0 error，2 条告警，均如实列出），旧占位符文字在成品中均不存在。
- **可复核的确定性增益（非分数）**：相同输入重复运行结果一致；干净计划通过而 11 类定向篡改计划被具体错误码稳定拦截；这些检查不依赖模型自述，可在 `work/task-08/` 的日志与产物中复跑。它们说明的是"证据/格式门禁覆盖"，不是对白板的性能优势证明，也不构成任何平台得分。

**限制**：quote/caption/数字核对基于 PDF 文本层（无文本层的扫描件只能标为未核验，需 OCR/目检）；图片内部数值只能由 `evidence.numbers` 声明并需人工确认；文本溢出/重叠是几何估计而非字体度量，仍需看真实预览；图片真实性靠来源+哈希而非语义识别；本机未检测到命令行 LibreOffice，故 `deck_tool render` 的真实调用路径未能在本机端到端执行，仅验证了"不可用时诚实降级"及外部真实预览的接入与标注；未做正式基础 Agent/白板对照，未运行隐藏案例，也不声称任何分数。

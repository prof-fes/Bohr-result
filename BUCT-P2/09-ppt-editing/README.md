# Academic Deck Editing Skill（学术 PPT 安全局部编辑与版本迭代）

面向“已有可编辑学术 PPTX + 论文/数据材料”的**事务式局部编辑** Skill：把一次修改写成显式
JSON 编辑计划，先在真实起始稿上验证前置语义，再只改指定文本 / 表格单元格 / 图片 / 备注；
任何未涉及的母版、版式、主题、其他页、共享媒体都必须保持语义不变；每次运行产出新版本、
逐形状 diff、前后快照、证据映射和可回退的版本账本，并对真实渲染器做探测，没有渲染器时
如实标注、绝不伪造预览。

本目录只含纯文本：`SKILL.md`、`README.md`、`SUBMISSION.md`、`GITHUB_URL.txt`、
`examples/minimal_example.md`、`scripts/deck_tool.py`、`scripts/verify_contract.py`。
运行时生成的 `.pptx`、PDF/PNG 预览、快照和版本记录只写入 `/app/output`，不进入提交包。

## 文件

| 文件 | 作用 |
|---|---|
| `SKILL.md` | Agent 入口：运行时路径、调用顺序、计划字段、失败处理、验收清单 |
| `scripts/deck_tool.py` | 唯一的领域脚本（约 5.2k 行；导入期仅标准库，`python-pptx` 延迟导入） |
| `scripts/verify_contract.py` | 从 `shared/verify_contract.py` 原样复制的结构校验器（最终契约检查） |
| `examples/minimal_example.md` | 合成最小示例（输入、计划、调用、示意输出；非正式案例答案） |
| `SUBMISSION.md` | 好任务 / 好作品 / 好效果三块 |
| `GITHUB_URL.txt` | 两行：目录链接 + `SKILL.md` |

## 依赖与安装

- 运行时把本目录安装到 `/skills/weekly-skill`；输入 `/input/case.json`、`/input/task.md` 与
  `/input` 下实际材料；工作目录 `/app/work`；交付 `/app/output`（含 `result.json`）。
- `deck_tool.py` 导入时不依赖第三方库；`--self-test` 为纯标准库。**真实读写 PPTX 需要
  `python-pptx` 1.0.2**（本机验证于 `C:\Users\16658\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe`；
  需用该运行时解释器，系统默认 `py` 不含该库）。Pillow（读非 PNG/JPEG/GIF 图片）、pypdf
  （PDF 证据文本与页数）为可选增强；缺失时相应检查降级为 `unverified`，不伪造结果。
- 渲染需要外部真实渲染器：探测 `LIBREOFFICE_PATH`/`SOFFICE_PATH`、PATH 中
  `soffice`/`libreoffice` 及常见安装位置；PDF→PNG 依次尝试 `pdftoppm`、`pdftocairo`、
  `mutool`、PyMuPDF、Ghostscript、ImageMagick。**不捆绑渲染器**；本机探测结果为不可用，
  因此本地验证只覆盖探测与诚实降级，未对真实 LibreOffice 转换做端到端验证（见“本地验证”）。
- 全部命令为 Python 标准库 `argparse`，`--help` 列出全部选项。

## 快速开始

```sh
# 1) 只读盘点：文件/候选稿/逐页形状/字体/契约/渲染器/依赖
python -B /skills/weekly-skill/scripts/deck_tool.py --mode inspect --case /input/case.json --task /input/task.md --input /input --work /app/work --out /app/output

# 2) 阅读 /app/work/inspect.json 与论文/图，写 /app/work/edit_plan.json（见下）

# 3) 事务式应用：前置校验→内存修改→回读→保持性证明→写新版本/diff/快照/账本→渲染探测
python -B /skills/weekly-skill/scripts/deck_tool.py --mode apply --case /input/case.json --task /input/task.md --input /input --work /app/work --out /app/output --plan /app/work/edit_plan.json --render auto

# 4) 查看版本账本与完整性
python -B /skills/weekly-skill/scripts/deck_tool.py --mode status --out /app/output

# 5) 契约映射有缺口时（contract.missing 非空或 unverified）：写 contract_map.json 后只重映射、不重改稿
python -B /skills/weekly-skill/scripts/deck_tool.py --mode finalize --case /input/case.json --out /app/output --contract-map /app/work/contract_map.json

# 6) 最终结构校验（退出码 0=pass，2=fail，3=unverified）
python -B /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json --json

# 回退：把旧版本字节恢复为新 head（历史不改写）
python -B /skills/weekly-skill/scripts/deck_tool.py --mode rollback --case /input/case.json --input /input --work /app/work --out /app/output --rollback-to v1 --label v3 --reason "revert to verified baseline" --render auto
```

## 编辑计划（`edit_plan.json`）

严格 JSON（未知键/重复 id/重复目标/缺失前置条件/非 1-based 索引都会在触稿前被拒绝）。完整字段与示例见
`SKILL.md`；要点：

- `base.sha256` 必填，必须等于实际起始 `.pptx` 的 SHA-256（来自 `inspect`）；`base.path` 可绝对，
  或相对 `--input`、case 目录、cwd、`--work`。
- `version.label` 可选（默认下一个 `vN`），`version.parent` 必须等于当前 head（首次运行 `v1`）。
- 操作：
  - `replace_text`：目标文本框；或表格形状 + `cell:{row,col}`（1-based，含表头行）。
    第 i 段沿用第 i 段首个 run 的字符格式；多出的段落克隆最后一段的格式；多余 run/换行符/字段被移除；
    文本保持完全可编辑；回读必须与请求逐字符一致。
  - `replace_image`：`image` 为真实图片（PNG/JPEG/GIF/Pillow 可读）；`expect.image_sha256` 必填以钉住旧图。
    `fit`：`cover`（默认，保持原画框，按画框纵横比居中裁切新图，不变形）、`contain`（保持中心，
    缩小画框容纳整图、清空裁切）、`stretch`（保持画框、清空裁切；纵横比不同则告警 `aspect_distortion`）。
    不继承旧裁切偏移；裁切策略由 `fit` 显式决定并记录前后 frame/crop/像素/媒体部件。
  - `set_notes`：`notes` 多段字符串；没有备注页时创建备注页（若全稿此前无 notesMaster，会同时新增
    notesMaster/其 rels/其 theme 与 presentation rels 关联——这是 python-pptx 的合法副作用，已在
    保持性白名单中显式放行并单测；既有 notesMaster/主题若被改动仍判违规）。
- `expect`：文本类需 `text_contains`/`text_equals`/`text_sha256` 至少一项；图片需
  `image_sha256`；备注需 `notes_absent`/`notes_contains`/`notes_sha256` 至少一项；都可加
  `slide_title_contains`（标题占位符或标题样形状）。全部预期与实测值进入回执。
- `shape`：名称字符串 / 1-based 顶层序号 / `{"name","index","path","id"}`；组内子形状按自身名称或
  `"Group 1 / Text 2"` 路径定位；重名歧义报 `ambiguous_target` 并列出候选。
- `evidence`：`source`（`/input` 下文件、URL 或短引用）、`locator`、可选 `quote`。`source` 能在
  `/input` 解析且可抽取时（txt/md/json/csv/tex/html/xml 等 stdlib；pdf→pypdf；docx/pptx/xlsx→stdlib XML），
  对 `quote` 做空白归一化的逐字匹配，并在 `quote+locator+全文` 中核对新文本里的数字 token。
  `evidence_policy`：`warn`（默认，问题记 warning）、`strict`（升级为前置错误、不写版本）、
  `off`（只记录映射不检查）。`quote` 不匹配只作 warning（PDF 抽取可能差异），不冒充“事实错误”。

## 事务、回读与保持性证明

`apply` 的写入顺序保证“全部检查通过才产生新版本”：

1. 计划 schema → base 文件与 SHA 钉住 → 账本/父版本/标签检查（fresh `--out` 需干净；head 完整性先验证；
   若 `base.sha256 != head.sha256` 报 `stale_base`，不拿旧稿覆盖新版本）。
2. 证据检查（即使缺 `python-pptx` 也保留审计）。
3. 读真实起始稿，构建完整 before 快照（逐页形状/几何/字体/字号/表格/图片哈希+像素+裁切/备注/主题/包内每个部件哈希），
   逐条解析目标并评估全部 `expect`（一次性收集全部编辑的错误）。
4. 在内存副本上应用修改 → 序列化 → **重新打开字节** → 再解析目标、回读；
   文本逐字符、图片 blob SHA/像素/裁切/画框、备注全文必须与请求一致。
5. 构建 after 快照、逐页逐形状 diff、`check_diff_scope`：diff 中任何 changed target 必须对应计划中的目标
   （防“顺手改了别的形状/页/备注”）。
6. 包级保持性：逐 ZIP 部件比较（XML 先 C14N 规范化、二进制按原始 SHA-256）。允许变化：目标 slide XML、
   其 `.rels`、目标 notes XML/rels、新建 notes 页及（仅当原先没有 notesMaster 时）新增 notesMaster/其 rels/
   新 theme 部件与 `presentation.xml.rels`、新增媒体、仅当无其他引用时被删除的旧媒体、有部件增删时的
   `[Content_Types].xml`。母版、版式、主题、其他 slide、其他 notes、共享媒体、文档属性若语义变化 → 违规，
   不写任何版本。
7. 写版本目录（deck、before/after 快照、shape_diff、edit_receipts、evidence_map、plan.used、audit）、
   渲染探测/预览、追加 `version_ledger.json`、写 `result.json` 与 `contract_report.json`。

失败/阻塞时：不写 `versions/`、不改账本；失败详情写 `out/runs/<run_id>/{result,audit,plan}.json`；若已有
成功/部分成功 `result.json` 则保留不回退；若还没有则把失败结果写到 `out/result.json` 供检查。

## 版本与回退

- `v1` 为起始稿**逐字节副本**（首次 apply 时建立，可回退）；每次 apply 追加不可变版本；`head` 即交付版。
- `rollback --rollback-to LABEL`：校验收起/当前 head 的 SHA 与文件完整性 → 复制目标版本字节为**新版本**
  （`parent=当前 head`，记录 `rollback_to`）→ SHA 必须等于目标账本条目；有 `python-pptx` 时生成前后快照与
  “被撤销的变更”diff，并校验恢复后的快照哈希与目标版本一致；证据映射恢复自目标版本（回退到无证据基线时
  写一条诚实的 rollback 证据记录）；渲染与结果照常输出。历史不改写、不删除。
- `--mode status` 逐版本重算 deck SHA 并打印 head；完整性损坏返回 2。

## 渲染探测与降级（诚实标注）

- `--render auto`（默认）：先探测。无 LibreOffice → `render.status=unavailable`、**不产生任何预览文件**、
  结果 `partial`、`uncertainty` 明说“预览、溢出、字体替换未经目视验证；可编辑稿本身已回读并通过保持性检查”。
- 有 LibreOffice：以隔离 profile 运行 `--headless --convert-to pdf`，校验 `%PDF-` 头；有栅格器则输出
  `preview.pdf` + `slide-NN.png`（`rendered`）；只有 PDF 则 `pdf_only`；转换失败保留命令/返回码/stderr 尾部，
  `failed`。`--render off` 不探测不渲染，记 `skipped`。
- 预览路径写入结果时均为**相对 `result.json` 所在 out 目录**的路径，`verify_contract` 的文件存在性检查可直接复核；
  `render/report.json` 记录探测过的位置、命令、耗时、页数、图片哈希/尺寸与说明。未生成的预览不会被声明或占位。
- 交付说明中的最高优先级提醒：本机无渲染器，`rendered`/`pdf_only` 分支**未在真实 LibreOffice 上实际执行**，
  仅验证了探测、`unavailable` 与 `skipped` 的诚实路径；在带 office-renderer 的评测机上应查看
  `render/report.json` 与预览确认真实渲染结果。

## 结果与契约映射

`result.json` 同时保留规范字段与按实际 `output_contract` 解析出的字段：

- 规范字段：`case_id`、`status`/`ok`、`summary`、`version`/`version_label`、`head`/`current_head`、
  `artifacts`（相对 out 的路径列表）、`outputs`（含 path/sha256/size/role）、`primary_output`、`deck_path`、
  `preview`/`preview_pdf`/`preview_images`、`render`/`render_report`/`render_status`、`font_report`、
  `slides`/`slide_count`/`slide_titles`、`evidence`（本次版本新增证据条目）、`evidence_map`（累计页级映射）、
  `sources`、`change_record`、`edit_receipts`、`diff`/`shape_diff`/`diff_path`、`before_snapshot_path`/
  `after_snapshot_path`、`preservation`、`validation`、`warnings`/`warning_details`、`uncertainty`、
  `limitations`、`errors`、`contract`、`audit`/`audit_path`、`version_ledger`/`version_ledger_path`、
  `evidence_policy`、`mode`、`reason`、`generated_at`、`tool_version` 等。
- 契约：`extract_contract` 按 `verify_contract.py` 同样的规则识别 names 列表 / `required*` /
  field-map / JSON Schema / schema 包装；`map_result_to_contract` 用直接字段与别名表解析 required 字段
  （如 `output_pptx`/`deck`/`pptx_path`→deck；`slide_evidence`/`page_evidence`→evidence_map；
  `version_history`/`version_log`→ledger；`shape_diff`/`diff`→diff；`render_report`→render report；
  `slide_plan`/`pages`→slides；`change_record`/`explain` 等），JSON Schema 的 nullable 字段允许 `null`。
  未知字段**不编造**：留空进 `contract.missing`，`contract.status=gaps`，整体转 `partial`；
  可用 `contract_map.json`（`field -> "dotted.path"` 或 `{"literal": ...}`）+ `--mode finalize` 补映射，
  不动 deck、不增版本。
- 缺失/不可解释契约 → `contract.status=unverified`，结果加 warning/uncertainty，并提示 `verify_contract`
  的退出码 3 含义；不会宣称 pass。

## 四问（本提交的固定回答）

1. **输入变体**：工具不写死任何案例内容；它从真实 `/input` 读取 case/task/材料。已覆盖并实测的变体：
   不同页数/母版/版式的 `.pptx`（含 1 页与 3 页合成稿、带/不带既有 notesMaster、带/不带既有备注）、
   文本/表格单元格/图片/备注四类目标、组内子形状、多段落文本与多段落备注清空、`cover`/`contain`/`stretch`
   三种换图策略、`warn`/`strict`/`off` 证据策略、`auto`/`off` 渲染、names/field-map/JSON Schema/带 nullable
   契约、未知字段缺口 + contract_map + finalize、模板生成/无模板生成、回退到基线/回退到编辑版、
   无 python-pptx 的 blocked、无渲染器的 partial。未能实测的变体：真实 LibreOffice 转换、真实 PDF 证据
   （本机无样例 PDF 与渲染器）、宏/图表/内嵌 OLE 对象的编辑（本工具不做，会在目标解析时报错）。
2. **反误报**：反误报依附于“先证明失败、再交付成功”：基稿 SHA 钉住；逐条 `expect` 对实际文本/哈希/像素/
   备注求值；序列化后重新打开回读；diff-scope 只允许计划目标变化；包级保持性拒绝任何未授权部件变化；
   失败不推进账本、不写版本、尽量保留上一份好结果；无渲染器绝不造预览、`unavailable` 如实进 uncertainty；
   证据 `quote` 不匹配只记 warning/`unverified`，不当作事实错误也不伪装通过。实测：错前置条件、错目标、
   错单元格、坏 base、strict 坏引文/缺证据均退出 2 且无 `versions/`；共享旧图被误删、母版/其他页被改
   在纯逻辑单测中判违规；旧计划重复 apply 报 `stale_base` 且保留好结果；本地联调还暴露出
   `verify_contract` 会把 result 中任意 `path`/`source_path` 键的值当作文件引用：evidence 里的
   形状路径（`Results summary` 等）、receipt 里的输入图片绝对路径、渲染器探测到的
   `soffice` 候选路径都曾被误报为“引用文件不存在”。已把形状路径改名 `shape_path`、输入图片键
   改名 `image_source`、渲染器探测键改名 `location`/`binary`，预览路径统一为 out 相对路径，最终
   `checked_files=16`、0 error、0 warning；该坑也写入 `SKILL.md` 的字段约定。
3. **白板增益**：**未做正式白板/平台对照，不声称任何分数或增益数值**（没有运行平台 3 案例×3 次对照）。
   可核验的机制性改善是：相对“直接改 PPT/整稿重写”的基线做法，本工具把每次编辑变成可前置校验、逐形状
   diff、包级保持性证明、证据映射、SHA 链版本与字节级回退的事务；本地合成烟测（70/70）、负路径（34/34）、
   边界（16/16）、纯标准库（86/86）与四种契约校验（verify_contract 全 pass）为这些机制提供可复跑证据。
   这些是工具正确性证据，不是“页面质量更高”的对照结论；是否带来真实增益需由平台固定案例对照判定。
4. **CLI 与契约一致**：`SKILL.md` 中所有带 `python` + `scripts/` 的命令行选项均在 `--help` 中（已由
   `validate_all.py --only 09` 检查）；`--self-test`/`--help` 在系统 `py`（无 python-pptx）与运行时 Python
   均 rc=0；`--smoke` 在运行时 Python 为 70/70（系统 `py` 打印 SKIPPED、rc=2，不冒充通过）；`verify_contract.py`
   对 names / field-map / JSON Schema 三种契约均 pass；`--mode finalize` 后 gap 契约也 pass；`result.json`
   引用的全部 out 相对文件存在（`checked_files=16`）。文档、帮助、退出码（0/2/3）、`result.status` 语义
   与本地实测一致。

## 本地验证（合成数据；不进入提交包）

在 `buct-p2-run/work/task-09/` 下可复跑（详见 `qa/09.md`）：

| 检查 | 运行解释器 | 结果 |
|---|---|---|
| `--help` | 系统 `py`（无 python-pptx） | rc=0，全部选项列出 |
| `--self-test` | 系统 `py` 与运行时 Python | PASS 86/86（纯标准库、无文件写入） |
| `--smoke --work ...` | 运行时 Python + python-pptx 1.0.2 | PASS 70/70（合成 3 页稿：文本/表格/图片 cover/既有备注/新建备注；旧计划重放失败且保留好结果；回退到 v1 字节一致；契约 pass） |
| 负路径 | 运行时 Python | PASS 34/34（前置失败/坏目标/坏单元格/坏 base/strict 坏引文/strict 缺证据/contain/stretch/off 等） |
| 边界 | 运行时 Python | PASS 16/16（多段落格式继承、清空文本、组内子形状、首次新建备注页的 notesMaster 副作用；曾暴露并修复一个保持性白名单真 bug） |
| 契约模式 | 运行时 Python + 系统 `py` 校验 | names / field-map / JSON Schema 全 pass；gap→finalize→pass；失败/阻塞结果如预期 |
| 无 python-pptx apply | 系统 `py` | rc=3 `blocked`；无 `.pptx`/`versions/`；plan/evidence/preflight 审计保留 |
| 渲染 `auto` | 运行时 Python | 本机无 LibreOffice/栅格器：`unavailable`、无预览文件、`partial`、uncertainty 明示；`--render off` 为 `skipped` |
| `verify_contract.py --self-test` | 系统 `py` | PASS（4 cases） |

**未验证/已知限制**：真实 LibreOffice→PDF/PNG 渲染路径未在本机执行；PDF 证据抽取未用真实 PDF 样例实测；
没有正式案例/平台对照/分数；`text_fit` 是启发式；组内形状几何边界不做 slide 坐标校验（按组局部坐标处理并标注）；
`--mode generate` 为槽位填充式生成，不保证版式设计质量。详见 `SKILL.md` 与 `qa/09.md`。

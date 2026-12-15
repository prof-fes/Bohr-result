# SUBMISSION — 学术 PPT 安全局部编辑与版本迭代（09，ppt-6ad93034）

## 好任务

学术汇报的 PPT 从来不是一次成稿：组会后要改第三页的结论数字、把占位图换成论文里真实的图 2B、把
“正文抄错”的表格单元改回来、给每页补讲稿，还要在改坏后能回到上一版并说清哪一版是交付版。真实
返工里最危险的不是“没改”，而是**改一页时顺手改坏母版/版式/后面所有页**、只凭印象改数字、把
可编辑文本框变成图片、或者多轮之后分不清版本、无法回退。这个任务把“已有模板与起始稿上的
可核验局部编辑”单独拎出来，要求同时交付可编辑文件、页级证据映射、逐形状 diff、前后快照、版本
记录和真实预览——它贴近科研人员真实、高频、可检查的修改场景，且不需要自带正式测试案例。

## 好作品

本作品是一个可被 Agent 调用的 Skill（`academic-deck-editing`）：入口 `SKILL.md`，唯一领域脚本
`scripts/deck_tool.py`，最终由原样复制的 `scripts/verify_contract.py` 做结构校验。核心不是“再生成
一份 PPT”，而是**事务式局部编辑**：

- **显式计划**：`edit_plan.json` 为每次修改声明页号、目标形状（名称/序号/路径/id，支持组内子形状）、
  操作（`replace_text` 含表格单元格、`replace_image`、`set_notes`）、**前置语义**（`expect`：文本子串/
  全等/SHA-256、旧图 SHA/像素、备注是否存在/内容、页标题）、原因与 `evidence`（source/locator/quote）。
- **先验后改、失败无副作用**：计划 schema → 基稿 SHA 钉住 → 账本/父版本 → 证据 → 逐条前置条件全部
  通过后，才在内存中修改；序列化后重新打开字节回读（文本逐字符、图片 blob/像素/裁切/画框、备注全文）；
  任何失败不推进版本账本、不写 `.pptx`，只把审计写入 `runs/<run_id>/`。
- **只改目标，并证明其余未动**：逐 ZIP 部件比较（XML 经 C14N、二进制按 SHA），只允许目标页 XML、
  目标页/备注页 rels、新建备注页及（首次建备注页时）notesMaster/其主题与 presentation rels 的新增、
  新图片媒体、无其他引用时被替换的旧媒体、以及相应的 `[Content_Types].xml`；母版、版式、主题、其他页、
  其他备注、共享媒体若变化即判违规。另有 diff-scope 检查：diff 中的变化必须对应计划目标。
- **证据与数字可核**：在 `/input` 内解析 `source` 并抽取文本（文本类 stdlib、PDF 走 pypdf、OOXML 走
  stdlib），对 `quote` 做空白归一化逐字匹配，并检查新文本中的数字 token 是否出现在 quote+locator+原文；
  `warn`/`strict`/`off` 三档；匹配只是启发式，不匹配如实记 `mismatch`/`unverified`，不冒充事实结论。
- **版本与回退**：`v1` 是起始稿逐字节副本；每次 apply 追加不可变版本；`rollback --rollback-to` 把旧版
  字节恢复为**新 head**（SHA 必须等于目标账本条目，历史不改写）；`--mode status` 重验每个版本哈希；
  `version_ledger.json`、`before/after_snapshot.json`、`shape_diff.json`、`edit_receipts.json`、
  `evidence_map.json` 齐全，清晰标出交付版。
- **真实渲染，诚实降级**：探测 LibreOffice/其他渲染器与 PDF→PNG 工具，有则输出真实 PDF/PNG 预览与
  命令/耗时/页数/哈希；无渲染器则 `render.status=unavailable`、**不产生也不声称预览**，整体 `partial`
  并在 uncertainty 明说溢出/字体替换未目视验证。系统 Python 无 `python-pptx` 时：`inspect` 只做
  受限 ZIP 文本盘点；`apply` 返回 `blocked`、绝不伪造 `.pptx`；`--self-test` 纯标准库；`--smoke`
  在无库解释器上打印 SKIPPED 并 rc=2。
- **契约适配**：按实际 `output_contract`（names / required* / field-map / JSON Schema / wrapper）映射，
  未知字段不编造也不静默留空——进入 `contract.missing` 并降级 `partial`，可用 `contract_map.json`
  与 `--mode finalize` 只重映射、不重改稿，最后跑 `verify_contract.py`。
- **可选生成路径**：仅当案例明确要求从 outline 成稿时，`--mode generate` 按显式 outline 与模板版式槽位
  填充（标题/副标题/要点/备注/图片/证据），并保护模板母版、版式、主题不变；它是槽位填充而非版式设计。

适用条件：已有可编辑起始稿（或明确要求 outline 生成）、修改可落到文本/表格单元格/图片/备注、材料中
能找到对应证据。不适用：重排整稿叙事、重画图表/从位图取数、改母版设计、把不存在的图或数据“生成”
出来——这些情形在 `SKILL.md` 中明确列为边界。

## 好效果

**已实测、可复跑的证据（全部为合成数据，非正式案例、非评分）**：

- `py -B scripts/deck_tool.py --self-test`：PASS **86/86**（纯标准库；计划/outline 校验、前置匹配、
  图片 cover/contain/stretch 数学、文本容量启发式、证据/数字核对、快照 diff、部件保持性允许/受保护
  变更、diff-scope、契约映射含 nullable 与缺口）。
- 运行时 Python（python-pptx 1.0.2）`--smoke`：PASS **70/70**。合成 3 页起始稿上完成 5 处编辑
  （改文本框并保留粗体/Arial/16pt、改表格单元格、把 16:9 旧图换成 9:16 新图并验证 cover 居中裁切
  0.3418、改既有备注、给无备注页新建备注页），逐项验证：基稿字节未变、仅 3 个形状 modified + 6 个
  unchanged、备注变化页为 [1,2]、slide3/母版/主题/presentation.xml 逐字节相同、保持性 pass、
  `checked_files=16` 的 `verify_contract` pass；随后用**同一旧计划重放**得到 rc=2 `stale_base`，上一份
  好结果与账本保持不变；再 `rollback` 到 v1，恢复字节与基稿逐字节相同、快照哈希与 v1 一致、契约 pass。
- 负路径 **34/34**：错前置条件/错目标/错单元格/坏 base、strict 下坏引文与缺证据均 rc=2 且 `versions/`
  不存在、warn 下坏引文只记 warning、`contain` 缩框居中且清裁切、`stretch` 告警并保框、`--evidence off`
  不误报、失败结果不被契约映射“洗白”为成功。
- 边界 **16/16**：多段落替换保留各段首个 run 的粗体/斜体/字号、额外段落继承末段样式、清空文本、
  组内子形状定位与格式保留、多段备注；其中**首次新建备注页**的测试暴露了真实 bug：python-pptx 会同时
  新增 notesMaster/其 rels/其 theme 与 presentation rels，初版保持性检查误报违规。已把这类“全稿首次
  建备注页”的合法新增纳入白名单并加单测，既有 notesMaster/主题被改仍判违规。
- 契约与降级：names / field-map / JSON Schema 三种 `output_contract` 经 `verify_contract.py` 均 pass；
  未知字段缺口 → `partial`+`missing`，写 `contract_map.json` 后 `--mode finalize` → pass；系统 `py`
  （无 python-pptx）`apply` 返回 rc=3 `blocked`，无 `.pptx`/`versions/`，计划与证据审计保留；无渲染器
  时 `render.status=unavailable`、无预览文件、`partial` 与 uncertainty 明示；`--smoke` 在无库解释器
  上打印 SKIPPED、rc=2。

**没有做什么 / 不声称什么**：本机无 LibreOffice 或栅格器，**`rendered`/`pdf_only` 真实渲染分支未做
端到端实测**，仅实测了探测与 `unavailable`/`skipped` 的诚实路径；未用真实 PDF 样例测试 pypdf 证据
抽取；**未运行平台 3 案例 × 3 次对照，没有白板、没有分数、没有“页面质量提升 X%”之类的结论**。
可核验的改善是机制性的：与“直接改稿/整稿重写”相比，每次编辑都有前置校验、逐形状 diff、包级保持性
证明、证据/数字核对、SHA 链版本与字节级回退；这些机制的正确性由上述合成测试支撑，真实案例上的
质量与效率增益须由平台固定案例与白板判定。文档、CLI 帮助、退出码与本地实测一致，`SKILL.md` 中所有
命令选项均通过 `--help` 一致性检查；`validate_all.py --only 09` 通过情况见 `qa/09.md`。

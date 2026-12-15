# SUBMISSION

## 好任务

面向「科研图稿的标签文字修正与中英双语排版」：输入是原图（可编辑 SVG 或位图）、需要修正的目标标签及其位置/对应元素、输入给定的准确替换文字或已确认的中英对照表、目标语言版本与字体要求；期望产出是实际更新后的图稿（只输出案例要求的语言版本）、逐标签核对结果与满足 `output_contract` 的 `result.json`。明确不处理：不自行翻译或补写未给出的译文，不为了缩短标签而删限定语/限定词，不因提问是中文就把要求英文的图改成中文，不猜中英顺序，不改非目标图形/文字，不在缺工具时伪造图像编辑或 OCR 结果。这个任务值得做，是因为科研图里一个下标、微符号、单位空格或限定语就是科学含义的一部分；换行/字号/双语的版面问题又必须在不破坏原图关系和可读性的前提下解决，靠“通用生图提示词”往往既改错符号又改坏图形。

## 好作品

- 入口 `SKILL.md` 规定：先读运行时 `environment/resources.yaml` 找真实图像编辑/OCR 工具；只按输入给定的文字、语言、顺序组装期望文本，绝不翻译、不猜顺序、不删限定语；完整流程 `plan →（按需 --spec）→ apply-svg / bitmap-plan + 真实工具 → check-bitmap / audit → result.json → verify_contract`，写明预算（64 次请求、900 秒、16384 tokens/响应）、Harbor 路径与复用方式。
- `scripts/fix_labels.py`（仅标准库）五模式：`plan` 抽取图稿/标签/语言/顺序/字体，产出逐目标 `expected_text`、`expected_codepoints`（U+ 码位表）、`status/issues` 的 `label_plan.json`；缺失文本/顺序/双语字面文本不全时保持 unresolved（退出 3），绝不自行翻译或排序。`apply-svg` 对可编辑 SVG 只改目标 `<text>`：按 `target_ids` 或唯一 `old_text` 定位（歧义/找不到不盲改），逐码位写入、按最大宽度/box/最小字号做换行-字号-位置估算（`heuristic_em_width_v1`，明确标为估算），并用“插入换行/断行空格”的逐码位重建核对，且对目标标签子树之外的所有元素/属性/文本做修改前/后/序列化后三重的非目标结构证明，不一致不写输出。`bitmap-plan` 为位图原图生成精确的替换提示与真实工具调用计划（只接受 `resources.yaml` 声明的工具，无工具则 blocked、`tool=null`）。`check-bitmap` 校验文件签名/尺寸，OCR 只在真实本地 tesseract 存在时运行且仅作去空白子串辅助核对；无 OCR 时 `label_match=unverified`；位图永不自动判 pass。`audit` 对实际输出逐标签核对码位/次数/字号下限/旧文本残留/估算超宽越界重叠/非目标结构，并把缺失工具、layout 估算与视觉未验证项写入 `label_audit.json`。
- 关键判断：文本准确性用码位级确定性检查（`₂` U+2082 vs `2`、`µ` U+00B5 vs `μ` U+03BC、全角/半角、`−`/`-` 都区分，不做 Unicode 规范化）；SVG 能给出严格结构与文本证明所以优先；位图编辑和 OCR 的不可靠性如实标注而不是包装成通过；`--spec` 让 Agent 在私有字段/复杂双语结构下只依据输入原文补映射。

## 好效果

实际做过且可复核的验证（均为合成夹具，不代表正式案例成绩）：

- `--self-test` 通过：码位单测确认 `CO₂` 对 `CO2` 的 `first_diff` 为索引 2、expected U+2082 / actual U+0032，`5 µm` 对 `5 μm` 判不等，`Mitochondria` 精确通过；换行单测确认 `ROS level (arbitrary units)` 在 160 px 下换行后去掉记录断行空格可精确重建、且不是简单 `"".join`；`resolve_target_text` 验证仅给 zh+en 未给顺序→`bilingual_order_unstated`、要求 zh 只给 en→`missing_language_text`（不翻译）。合成 SVG 案例（3 个目标：错字、`CO2→CO₂` 符号、长英文标签）实测 `plan` 正确产出 `线粒体\nMitochondria`、`CO₂生成量\nCO₂ production`、`ROS level (arbitrary units)` 及逐码位表；`apply-svg` 返回 pass，3 个目标全部 `content_codepoint_exact=true`、长标签自动换行且 `within_bounds_estimate=true`、非目标结构 `match=true`，源 SVG 不变、非目标文本/字体/图形属性不变；`audit` 返回 0/pass（无重叠、无旧文本残留）。把 `rect x="20"` 改为 `21` 后审计报非目标结构差异；把 `Mitochondria` 改成 `Mitochondira` 或把 `CO₂` 改成 `CO2` 后审计报非码位精确，并给出 U+2082 vs U+0032 的 `first_diff`；清空输出后审计报必需输出缺失（退出 2）。
- 位图分支实测：合成位图案例（无 `resources.yaml`）`plan` 通过、`bitmap-plan` 退出 3、`status=blocked_missing_tool`、`request.tool=null`、提示正确包含精确旧/新文本且 `blocked_missing_image_tool`，未写任何伪图；把 1×1 PNG 夹具放到输出位置后 `check-bitmap` 返回 3/needs_review，OCR 探测为 `unavailable` 且 `label_match=unverified`（未声称核对过标签）；`audit` 返回 3/needs_review 并记录 `image_generation_or_editing_tool` 与 `ocr_tool` 缺失。
- 未做过 / 限制：**公开测试案例未暴露**，没有在 G04 的 4 个正式案例上运行过，也没有任何真实图像工具编辑结果、真实 OCR 输出或正式分数；开发环境无图像编辑工具、无 tesseract、无图像库，位图分支只验证了规划与诚实的降级/未验证路径。字符宽度/bbox/重叠/最小适配字号为启发式估算，不是真实字体引擎；复杂 `<textPath>`/旋转/混合 tspan/外部 CSS 与位图视觉保真需人工复核；自然语言/私有 schema 的标签若未被抽取，需通过 `--spec` 按输入原文补入，脚本不会编造。`verify_contract.py` 只做结构校验，不判断文字科学正确性。

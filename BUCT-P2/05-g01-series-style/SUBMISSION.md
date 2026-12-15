# SUBMISSION

## 好任务

面向「同一系列多张科研图稿的素材复用与风格统一」：输入是案例给出的对象清单（数量、方向、节点数等）、可用素材/图标、参考样式（字体、色板、描边、图标规则）与待统一或待增补的图稿；期望产出是实际更新后的系列图稿、可继续复用的对象—素材对应与样式配置，以及符合 `output_contract` 的 `result.json`。新增/替换其中一张图时，同一套 `style_config.json`、`asset_map.json` 与颜色映射继续生效。明确不处理：不创造科学对象/数量/方向/节点数，不重画或替换输入给定的素材图标，不改写图内文字，不在缺工具时伪造生图或视觉检查结果。这个任务值得做，是因为系列图的一致性失败通常不是“画得不好”，而是每张图各选一套字体/配色/描边/图标，替换一张就要整套返工；把规则外置并可审计，才能低成本保持一致且不伤科学内容。

## 好作品

- 入口 `SKILL.md` 规定：先读运行时 `environment/resources.yaml` 找真实图像工具（不假设、不伪造），再走 `plan →（按需 --spec）→ apply-svg / 真实图像工具调用 → audit → result.json → verify_contract`；写明预算（64 次模型请求、900 秒、16384 tokens/响应）、Harbor 路径、`output_contract`/`case_id` 与复用流程。
- `scripts/figure_series.py`（仅标准库）分三种模式：`plan` 从 `case.json`/`task.md`/输入文件抽取并校验对象—素材—图稿—样式，产出可复用的 `style_config.json`、`asset_map.json`、带受约束提示与真实工具探测的 `image_plan.json`、`plan_report.json`；`apply-svg` 对可编辑 SVG 实际应用字体、配色、描边与图标引用（复制素材并校验哈希、重写 href、写 `data-asset`），并在修改前/后/序列化重解析后比对结构不变量，不一致就不写输出；`audit` 只检查真实存在的输出：样式合规、图标引用、对象/节点数/方向、与源 SVG 的非目标结构，位图只验证文件层并把视觉项标为未验证，同时记录缺失工具与不确定项。
- 素材与对象映射来自输入显式字段或名称匹配，歧义不硬选；颜色映射优先用输入的显式别名、参考 SVG 或源 SVG 推导的有序一一映射；输入未给的字体/色板/线宽使用带 `built_in_default` 标记的默认值并写入 `assumptions`，不冒充案例要求；抽取不全时由 Agent 依据输入原文写 `--spec`。
- 设计取舍：编辑 SVG 能给出确定性、可复核的科学结构保持证明，所以优先；只有位图/重绘/预览才需要真实工具，且调用计划与审计严格区分“计划/prompt”“真实工具输出”“脚本已验证”“需人工看图”。

## 好效果

实际做过且可复核的验证（均为合成夹具，不代表正式案例成绩）：

- `--self-test` 通过：合成案例含 2 个对象、1 个 SVG 素材、1 张 SVG 图与 1 个 `resources.yaml` 声明的合成工具条目。实测 `plan` 正确抽取对象/素材/样式、建立 `mitochondria→mito` 绑定并解析出设计工具；`apply-svg` 把字体从 Times New Roman/Comic Sans MS 统一为 Arial、把 6 种源色按推导别名映射到色板/文字 token、把描边统一为 1.5、把 `../assets/mito_old.svg` 重绑到 `assets/mito.svg` 并校验哈希，且结构不变量（元素数/文本/对象节点数 3 与 1/方向/几何）前后一致；`audit` 对该输出返回 pass（退出 0）。把 `rect` 的 `x` 从 10 改成 11 后审计报结构差异；把颜色改成 `#ff0000` 后审计报色板违规；删除输出后审计报必需输出缺失并退出 2。
- 缺工具路径实测：无 `resources.yaml` 的位图重绘案例中，`plan` 生成受约束提示与调用计划但把请求标为 `blocked_missing_image_tool`、`tool=null`、不写任何伪图，状态 `blocked_missing_tool`（退出 3）；`audit` 报必需输出缺失并记录 `image_generation_or_editing_tool` 缺失。
- `--spec` 覆盖路径实测：自动抽取缺对象/映射时 `plan` 返回 `needs_agent_mapping`；补入 `objects/figures/style.object_colors` 后转为 `ready` 并正确应用对象色。
- 未做过 / 限制：**公开测试案例未暴露**，没有在 G01 的 4 个正式案例上运行过，也没有任何真实生图模型输出或正式分数；开发环境无图像工具、无渲染器、无图像库，位图与 PNG 预览没有真实生成过，只验证了规划与缺工具降级。位图视觉保真（对象/数量/字体/配色）脚本无法自动确认，需运行时 Agent 实际看图；无 `data-object` 标记或含复杂 CSS/混合 tspan 的 SVG 会落入 `uncertainties` 需人工复核；自然语言样式若未被抽取，需通过 `--spec.style` 补入。`verify_contract.py` 只做结构校验，不判断科学内容。

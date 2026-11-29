# academic-polish · 学术语言润色（守恒优先的最小编辑）

面向真实学术文本的 Agent Skill。核心纪律：**只改语言，不改结论；每处改动都能被第三方复核。**

- 交付「润色后的完整文本 + 逐句修改说明」，不是写作建议、不是整段重写；
- 六类受保护对象（数值/单位/引用/图表指向/公式/缩写）上锁，改动即硬违规；
- 限定强度（0–5 级）逐句守恒，升级禁止、降级必须声明；
- 术语表冻结 + 全篇回扫，缩写首现展开、同义混用按多数派收敛；
- 材料不足、编码损坏、目标文体不明都有明确的降级路径，不静默成功。

## 1. 调用方式

平台把 Skill 安装到 `/skills/weekly-skill`；Agent 读取 `SKILL.md` 后按六步执行：

```
读 case.json（case_id / register / materials / output_contract）
→ 上锁（六类受保护对象）
→ 术语冻结
→ 逐句最小编辑
→ 守恒复核（原文 vs 改文）
→ 组装 result.json + 自检 + 落盘
```

有 Python 3.8+ 时可用守恒门加速（也可完全人工核对，结论一致）：

```bash
export SKILL=/skills/weekly-skill

python3 "$SKILL/scripts/polish_guard.py" scan    --text draft.md
python3 "$SKILL/scripts/polish_guard.py" compare --original draft.md --revised polished.md --result result.json
python3 "$SKILL/scripts/polish_guard.py" check   --result result.json --case case.json
python3 "$SKILL/scripts/polish_guard.py" selftest
```

无第三方依赖；`python3 src/reproduce.py` 会跑完整包自检并写出 `results/validation.json`。

## 2. 输出契约（`/app/output/result.json`）

| 字段 | 说明 |
|---|---|
| `case_id` | 与 `case.json` 一致 |
| `status` | `ok` / `partial` / `failed` |
| `status_reason` | 非 `ok` 必填 |
| `register` / `language` | 文体与语言方向 |
| `polished_text` | 润色后的**完整**文本，保留 Markdown/LaTeX 结构 |
| `edits[]` | 逐句记录：`location` / `original` / `revised` / `type` / `reason`，含 `no-change` |
| `terminology[]` | 术语表：`term` / `final` / `first_at` / `unified` |
| `hedge_changes[]` | 强度变化：`location` / `from_level` / `to_level` / `note` |
| `locked_tokens` | 六类受保护对象计数与核验结果 |
| `gaps[]` / `uncertainties[]` | 材料缺口与需人工确认项 |

`case.json` 的 `output_contract` 若声明其他字段名，按同名顶层字段补齐。

## 3. 文件结构

```
SKILL.md                              入口：六步流程 + 契约 + 异常矩阵
README.md                             本文件
references/hedge-strength.md          0–5 级强度表、六条守恒规则、优先级
references/conservation-checklist.md  六类受保护对象、六个复核动作、违规定性
references/terminology-rules.md       术语表格式、统一判据、缩写、双语对齐
references/register-guide.md          五种文体的语气与语域
references/edit-taxonomy.md           8 种修改类型与理由模板
examples/minimal/                     合成英文输入 + 完整 result.json（示例，非评测案例）
examples/bilingual/                   合成中文输入 + 中英对照 result.json（示例）
examples/gain/                        使用增益对照：基线输出 + 协议（可复算）
examples/before-after.md              7 组判定口径示例（含反例）
schema/result.schema.json             result.json 的 JSON Schema
scripts/polish_guard.py               守恒门：scan / compare / check / selftest / demo
src/reproduce.py                      包自检入口，生成 results/*
characterization.json                 能力边界、失败模式、敏感点
```

## 4. 本地验证（真实运行，非评测成绩）

`python3 src/reproduce.py` 对随包示例的实际输出：

- 内置不变量 **21/21** 通过；正例 5 条（纯语法、标点、术语展开、幂等、引号改写），
  反例 11 条（数值、单位、引用、图表、公式、强度升级/降级、否定、量词、中文强度、中文数值），
  契约校验 5 条（完整/缺字段/缺理由/契约未覆盖/非法状态）。
- 英文示例 `examples/minimal`：7 句 → 7 句，4 句修改、3 句保留；
  受保护对象 9 个数值、1 个引用、1 个图表指向，改动 0；
  唯一实质性改动（S7 强度 5 → 2）已由 `hedge_changes` 声明，`compare` 放行。
- 中文示例 `examples/bilingual`：4 句 → 4 句，全部修改；
  3 处强度调整（S1 5→0、S2 4→3、S4 5→2）全部声明后 0 违规；
  `12.5%`、`表 3` 原样保留；`bilingual` 字段给出 4 组中英对照。
- 两个示例的 `result.json` 都通过 `schema/result.schema.json` 的字段校验。
- 同一组输入若不声明 `hedge_changes`，`compare` 会报 `hedge_down` 并以退出码 1 失败——
  这正是「静默削弱结论」的拦截点。

> 以上是本地对合成示例的验证，不是平台固定案例的成绩，也不代表官方评分。

## 5. 使用增益（可复算对照）

同一段输入、同一个模型、同一把尺子（详见 `examples/gain/README.md`）：

| 指标 | 无 Skill 基线 | 本 Skill |
|---|---|---|
| 契约字段覆盖（5 项） | 1/5 | **5/5** |
| 逐句记录 | 0 条 | **7/7 句** |
| 守恒门硬违规 | **1**（末句 `surely` 5 级 → 0 级，静默削弱） | **0**（已声明） |
| 改写范围 | 7/7 句 | 4/7 句 |

基线输出原样保存在 `examples/gain/baseline_no_skill.md`；`python3 src/reproduce.py`
会把上述数字重算进 `results/gain.json`。基线在语法层面并不差，差的是**可复核性**与**强度守恒**。

## 6. 相对基础 Agent 的增益点

| 维度 | 基础 Agent | 本 Skill |
|---|---|---|
| 改动范围 | 常见整句/整段重写 | 逐句最小编辑，`no-change` 也留痕 |
| 限定强度 | 可能在「润色」中升级或削弱 | 0–5 级逐句比对，变化必须声明 |
| 数值/引用 | 可能顺手改格式或编号 | 六类对象多重集比对，硬违规即回退 |
| 术语 | 前后写法漂移 | 术语表冻结 + 多数派回扫 |
| 可复核性 | 只给改后文本 | 原文/改文/类型/理由逐句可查 |

## 7. 已知限制

- 只做语言层编辑，不判断研究内容是否正确，不生成新数据或结论；
- 术语「多数派」需要 3 次以上出现才可靠，出现次数少时只登记不改；
- 脚本的中文分句按 `。！？；` 切分，长复句可能被合并处理；
- PDF 输入的抽取质量取决于外部工具，抽取失败时按 `gaps` 降级，不猜测内容；
- 不做翻译主任务；中译英 + 润色的混合任务请在 `edits` 中区分两类操作。

## 8. 维护

- 规则集中在 `references/`，改规则不需要改脚本；
- 强度词表在 `scripts/polish_guard.py` 的 `_HEDGE`，扩展时同步更新 `references/hedge-strength.md`；
- 每次改规则后跑 `python3 src/reproduce.py`，必须仍为 `RESULT: ok`。

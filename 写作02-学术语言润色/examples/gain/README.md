# 使用增益证据（Usage-Gain Evidence）

这不是"跑分"，而是一组**可复算**的对照：同一段输入、同一个模型、同一把尺子。

## 1. 对照协议

| 项 | 设置 |
|---|---|
| 输入 | `examples/minimal/input.md`（7 句合成 Results 段落，含语法错、口语化、过度断言） |
| 基线 | **同一模型（deepseek-flash / DSH）在没有任何 Skill 提示下**完成"润色这篇学术文本"，只要求返回润色后的文本 |
| 实验组 | 按 `SKILL.md` 六步流程产出 `examples/minimal/result.json` + `polished.md` |
| 度量 | `scripts/polish_guard.py compare/check` 对两侧产物做同一套检查；契约覆盖按 `case.json` 的 `output_contract` 计 |
| 复算 | `python3 src/reproduce.py` 会重跑两侧并把数字写进 `results/gain.json` |

基线的完整 prompt（原文照录）：

```text
You are an academic language editor. Polish the following manuscript excerpt for a
machine-learning journal: fix grammar and style, and make it read like a published
paper. Return ONLY the polished text, with no explanation, no preamble, no change log.
```

基线输出见 `baseline_no_skill.md`（原样保存，未做任何编辑）。

## 2. 实测结果

| 指标 | 基线（无 Skill） | 本 Skill |
|---|---|---|
| 交付字段覆盖（`output_contract` 5 项） | 1/5（只有改后文本） | 5/5 |
| 逐句可回溯记录 | 0 条 | 7/7 句（4 改 + 3 保留） |
| 受保护对象改动 | 0（数值/引用/图表均保留） | 0 |
| 守恒门硬违规 | **1**（末句 `surely` 5 级 → 无标记 0 级，静默削弱结论） | 0（该变化已声明在 `hedge_changes` + `uncertainties`） |
| 改写范围 | 7/7 句全部重写 | 4/7 句修改，3/7 句原样保留 |
| 复核成本 | 需要人工逐句比对全文 | `edits` 逐句给出原文/改文/类型/理由 |

基线并非"差"，它在语法层面完成得不错；它缺的是**可复核性**与**强度守恒**：
末句把 `will surely` 的绝对化断言直接改成 `we expect ... to`，没有任何记录——
评审无法判断这是作者本意还是润色者擅自削弱。这正是本 Skill 的拦截点。

## 3. 诚实边界

- 这只证明"在同一段合成文本上，加 Skill 后交付契约完整、守恒门通过"，**不是**平台固定案例成绩；
- 基线只跑了一次（单样本），没有做多次采样或盲评，不能外推为统计显著的"质量提升"；
- 基线模型与评测模型同源，但评测时的模型版本、预算可能不同；
- 中文样例见 `../bilingual/`，其强度变化同样通过 `hedge_changes` 声明后才放行。

## 4. 复算方法

```bash
python3 "$SKILL/src/reproduce.py"          # 重跑并写 results/gain.json
python3 "$SKILL/scripts/polish_guard.py" compare \
  --original examples/minimal/input.md \
  --revised  examples/gain/baseline_no_skill.md        # 基线：应报 1 条 hedge_down
python3 "$SKILL/scripts/polish_guard.py" compare \
  --original examples/minimal/input.md \
  --revised  examples/minimal/polished.md \
  --result   examples/minimal/result.json              # 实验组：0 违规
```

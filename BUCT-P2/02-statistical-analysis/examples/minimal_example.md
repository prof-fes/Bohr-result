# 最小调用示例（⚠️ 合成示例 / SYNTHETIC EXAMPLE）

> **醒目标注：本文件中的全部数据、数字与“结果”都是 `scripts/stat_analysis.py --demo` 内置的确定性合成数据生成的，仅用于说明接口、输出结构与 `result.json` 映射流程。它不是真实研究数据，不是任何正式/隐藏案例的答案，也不是预制交付；不得把这里的数值写进正式案例结果。**
>
> 生成版本：`stat_analysis.py 1.0.0`；默认 `seed=20240517`、`bootstrap=1000`；重跑同一命令得到同一组数字（浮点末位可能随平台 libm 略异）。正式案例必须读取 `/input/case.json`、`task.md` 与 `/input/` 下的实际材料，按实际 `output_contract` 重新计算与映射。

---

## 1. 合成数据长什么样

`--demo` 在内存中构造 25 行 × 7 列的合成表（不写 CSV、不读任何外部文件）：

| 列 | 含义（合成） | 单位（示例） |
|---|---|---|
| `subject_id` | 受试者编号 1–24（被追加的一条重复行复制自 subject 3） | — |
| `group` | `control`（偶数）/ `treatment`（奇数），各 12 人 | — |
| `severity` | `mild` / `severe`（与 group 完全绑定，用于演示 2×2 Fisher/零格） | — |
| `before_score` | 基线分数；subject 20 被**故意注入**为 121.5（离群值） | points |
| `after_score` | 随访分数；subject 24 被**故意设为 `NA`**（缺失） | points |
| `outcome` | 0/1 二分类（按合成 delta>4 生成） | 0/1 指示变量（未标注单位） |
| `age` | 30–64 岁 | years |

故意埋入的“脏数据”：**1 条完全重复行**、**1 个 `NA`**、**1 个注入离群值**。它们分别用于演示去重、缺失不填 0、离群值仅标记 + 敏感性分析。

---

## 2. 调用命令

在作品目录（或 Skill 安装目录 `/skills/weekly-skill/`）下：

```bash
# 0) 不写文件、只用合成数据的内部自检（正式部署时也可先跑）
python3 -B scripts/stat_analysis.py --self-test
# → stat_analysis.py self-test: PASS (84 checks; synthetic data only; no files written)

# 1) 运行内置合成示例，写出完整证据 JSON（并打印可读摘要）
python3 -B scripts/stat_analysis.py --demo --out /app/work/demo_analysis.json

# 2) 查看全部参数（顶层 --help 列出所有选项）
python3 -B scripts/stat_analysis.py --help
```

开发机 Windows 上可用 `py -B scripts/stat_analysis.py ...`（`py` 启动器）替代 `python3`。正式案例不使用 `--demo`，而是：

```bash
python3 -B /skills/weekly-skill/scripts/stat_analysis.py --mode spec \
  --input /input/<实际数据文件> --spec /app/work/spec.json \
  --case /input/case.json --out /app/work/analysis.json --print summary
```

`--demo` 共运行 **10 个分析**（`describe` ×1、`compare` ×2、`proportion` ×1、`assoc` ×1、`paired` ×1、`correlate` ×3 对、`regress` ×1），全部 `status=ok`。其中 `paired` 演示“忽略 group”的总体前后变化，**仅用于展示接口**；真实两臂前后数据应比较组间变化（如对 change 做 compare，或回归控制基线/混合模型），不能照搬。

---

## 3. 实际输出节选（来自本次 `--demo` 运行，合成数据）

以下数字均摘自 `--demo --out demo_analysis.json` 的实际 JSON（未手改）。文本为中文解释模板原文。

### 3.1 清洗审计（`cleaning`）

```
raw_rows = 25        rows_after_exact_dedup = 24        rows_retained = 24
duplicates.exact_duplicate_extra_rows = 1   （1 组：追加的 subject 3 副本被去重，保留首行）
missing.per_column.after_score = 1（NA → 缺失，不填 0）
outliers.by_column.before_score.n_iqr_flagged = 1（subject 20 的 121.5，仅标记）
units：before_score=points、after_score=points、age=years（--demo 内置标注）；
       outcome=未指定（0/1 指示变量，按原始数值口径）
```

### 3.2 两独立组比较：`after_score by group`（`A3`）

```json
{
  "id": "A3", "type": "compare", "status": "ok",
  "primary_test": {
    "name": "Student's two-sample t-test (pooled variance)",
    "short_name": "student_t", "statistic": -1.09779923989, "df": 21,
    "p_value": 0.284720591507, "p_value_holm": 0.569441183013, "p_value_bh": 0.569441183013,
    "significant": false, "significant_holm": false, "alternative": "two-sided"
  },
  "estimate": {
    "name": "mean difference (control - treatment)", "value": -5.75378787879,
    "ci": [-16.6534647027, 5.14588894514], "unit": "points",
    "ci_method": "pooled-variance t interval, df=21, 95%",
    "direction": "control - treatment; positive means control > treatment"
  },
  "effect_sizes": [{
    "name": "Hedges' g", "role": "primary", "value": -0.441650577653,
    "ci": [-1.26968086395, 0.386379708647], "magnitude": "small (0.2-<0.5)",
    "ci_method": "Hedges & Olkin large-sample SE, normal approximation, 95%"
  }],
  "multiplicity": {"family": "demo:group_contrasts", "family_size": 2,
                   "method_primary": "holm", "p_raw": 0.284720591507,
                   "p_holm": 0.569441183013, "p_bh": 0.569441183013},
  "sensitivity": {"conducted": true, "policy": "exclude_iqr_outliers",
                  "n_by_group": {"control": 10, "treatment": 12},
                  "p_value": 0.121893331007, "conclusion_changed": false}
}
```

自动解释（`interpretation.summary_zh` 原文）：

> 在 α=0.05 双侧检验下，未发现 after_score 在 control 与 treatment 间有统计学显著差异（Student's two-sample t-test (pooled variance)：统计量=-1.098，df=21，p_Holm=0.5694（原始 p=0.2847；p_BH=0.5694））。mean difference (control - treatment)=-5.754（单位：points），95% CI [-16.65, 5.146]；Hedges' g=-0.4417（95% CI [-1.27, 0.3864]），按 Cohen 惯例属 small (0.2-<0.5)（仅参照，非实际重要性判定）。注意：不显著不等于无差异或等效，需结合区间与最小重要差异判断。

> 说明：`A2`（`before_score by group`）因对照组含注入离群值、Shapiro 未通过且 n<30，自动主检验为 **Mann-Whitney U**（U=79, p=0.7074；Cliff's delta=0.0972, 95% CI [−0.3892, 0.5417]；HL 位移=1.65 points, 95% CI [−11.4, 12.6]）；Hedges' g 只作为 secondary。`A2`/`A3` 同属 `demo:group_contrasts` 族，故 `A3` 报 `p_Holm`。

### 3.3 两组比例：`outcome=1 by group`（`A4`）

```
control:   1/12 = 0.08333      treatment: 11/12 = 0.9167
Fisher's exact two-sided p = 0.000107242333652
risk difference (control − treatment) = -0.83333, Newcombe 95% CI [-0.93016, -0.45072]
risk ratio (control / treatment) = 0.09091, Katz 95% CI [0.01381, 0.5983]
odds ratio (control vs treatment) = 0.008264, Woolf 95% CI [4.570e-04, 0.1495]
```

> 零格/小样本：`n=24<40`，自动选择 Fisher 精确检验；Cramér's V=1.0 来自完美分离的合成构造，CI [1,1] 与 OR 的 Haldane-Anscombe 0.5 校正均在 `effect_sizes` 中标注（`corrected: true` 在对应 CI 口径里说明）；`warnings` 明确提示 OR/RR 渐近区间不稳定、n 小、关联≠因果。

### 3.4 OLS 回归：`after_score ~ before_score + group`（`A8`）

```
n = 23（subject 24 缺 after_score 被排除；重复行已去重）
R² = 0.2606,  adj R² = 0.1867,  overall F(2, 20) = 3.525, p = 0.0488
before_score: β = 0.3594, 95% CI [0.04209, 0.6768], p = 0.0284, HC3 p = 0.5893
group=treatment (vs 'control'): β = 7.316, 95% CI [-2.685, 17.32], p = 0.1427, HC3 p = 0.1845
离群值敏感性（剔除 1 行 IQR 离群）：R² = 0.9799, F(2,19) = 463.05, p = 7.61e-17；before_score β 从 0.3594 → 1.0039
→ conclusion_changed = true；warnings 明确要求同时报告并核查原始记录（不能只报主分析）。
```

同时输出：VIF、Breusch-Pagan（主分析 p=0.0012，提示异方差 → HC3 优先）、残差 Shapiro（p<α）、Cook's D/杠杆/标准化残差标记（1 行）、bootstrap R² CI [0.0274, 0.9947]（n≤400，1000 次重抽样）、残差自由度 20、系数 partial/semipartial R²、标准化 β、Durbin-Watson 等。

### 3.5 其它分析（摘要）

- `A1 describe`：6 列描述/频数；`before_score` 均值 69.97（SD 15.75），中位数 67（IQR 19.42），均值 95% CI [63.32, 76.62]；`after_score` n=23（缺失 1），均值 70.36（SD 12.61）；`group` control=12/treatment=12。
- `A5 assoc group × severity`（2×2 完美绑定）：Fisher 双侧 p=7.40e-07，Cramér's V=1.0（bootstrap CI [1,1]）；零格 → OR/RR 用 Haldane-Anscombe 0.5 校正并警告。
- `A6 paired before_score → after_score`：差值 Shapiro p=3.30e-09 + 注入离群值使差值范围 [−71.0, 6.9] → 自动主检验 **Wilcoxon 符号秩**（p=0.00148；rank-biserial=0.7609, 95% CI [0.384, 1]；HL 位移=3.75 points, 95% CI [2.5, 4.825]）；配对 t p=0.888 作为 secondary 对照（参数均值被离群值拖到 0.47）；`conclusion_changed=false`（敏感性后 Wilcoxon 仍显著）。
- `A7.1–A7.3 correlate`：3 对相关同族（`demo:correlations`, m=3）；`before~after` 非正态→Spearman ρ=0.7581（CI [0.5031, 0.8917]），Holm p=8.34e-05；`before~age` ρ=0.2662（p_Holm=0.2087，不显著）；`after~age` ρ=0.4704（p_Holm=0.0470）；每对同时给 Pearson（及 n≤300 的 Kendall τ-b）与离群值敏感性。

### 3.6 顶层摘要字段

```
summary.status_counts = {"ok": 10}
summary.key_findings_zh = [ ... 每个分析的 interpretation.summary_zh ... ]
summary.warnings_total = 29（清洗级 + 逐分析警告；完整见 warnings[]）
tool.external_statistics_software_used = false
reproduce.seed = 20240517, reproduce.bootstrap_reps = 1000,
reproduce.input_sha256 = null（--demo 为内存合成表，无输入文件 sha256；文件输入时有 64 位 sha256）
```

---

## 4. 映射为 `result.json` 并用 `verify_contract` 终检（合成契约演示）

正式案例的 `output_contract` 未知且可能各不相同，**以实际 `case.json` 为准**。下面用一个合成契约演示映射流程（不是官方契约）：

`case.json`（合成）：
```json
{
  "case_id": "synthetic-demo-001",
  "output_contract": {
    "type": "object",
    "required": ["case_id", "status", "summary", "findings", "evidence", "limitations"],
    "properties": {
      "case_id": {"type": "string"},
      "status": {"type": "string"},
      "summary": {"type": "string"},
      "findings": {"type": "array", "minItems": 1, "items": {"type": "object", "required": ["claim", "evidence"]}},
      "evidence": {"type": "object", "required": ["analysis_file", "input_sha256"]},
      "limitations": {"type": "array", "minItems": 1, "items": {"type": "string"}}
    }
  }
}
```

先确认契约：`python3 -B scripts/stat_analysis.py --mode contract --case case.json` → 输出 `mode: "jsonschema"`、`required_paths: ["case_id","status","summary","findings","evidence","limitations"]`。

再把 `demo_analysis.json` 放到 `result.json` 同目录（或写绝对路径），并从**实际分析结果**取值构造（节选）：

```json
{
  "case_id": "synthetic-demo-001",
  "status": "ok",
  "summary": "合成演示（非真实研究）：清洗后 n=24；after_score 组间差异未达显著（Student t=-1.098, df=21, p_Holm=0.5694）；outcome=1 风险组间差异显著（Fisher p=0.000107）；OLS 整体 F(2,20)=3.525, p=0.0488，但对离群值敏感。",
  "findings": [
    {"claim": "after_score 在 control 与 treatment 间未发现统计学显著差异：均值差 -5.754 points（95% CI [-16.65, 5.146]），Hedges' g=-0.4417（95% CI [-1.27, 0.3864]）；不显著不等于等效。",
     "evidence": "demo_analysis.json#analyses[id=A3].primary_test / estimate / effect_sizes"},
    {"claim": "outcome=1 风险：control 1/12=0.0833，treatment 11/12=0.9167；RD=-0.8333（95% CI [-0.9302, -0.4507]），RR=0.0909，OR=0.00826，Fisher p=0.000107。",
     "evidence": "demo_analysis.json#analyses[id=A4].primary_test / estimate / effect_sizes / proportions"},
    {"claim": "OLS after_score ~ before_score + group：R²=0.2606，F(2,20)=3.525（p=0.0488）；before_score β=0.3594（95% CI [0.0421, 0.6768]，p=0.0284；HC3 p=0.5893）。剔除 1 个离群行后 R²=0.9799，结论对离群点高度敏感。",
     "evidence": "demo_analysis.json#analyses[id=A8].model_fit / coefficients / sensitivity"}
  ],
  "evidence": {
    "analysis_file": "demo_analysis.json",
    "input_sha256": "in-memory synthetic demo (no file sha256)",
    "reproduce": "python3 -B /skills/weekly-skill/scripts/stat_analysis.py --demo --out /app/work/demo_analysis.json"
  },
  "limitations": [
    "本示例全部为内置合成数据（25 行，含 1 条重复、1 个 NA、1 个注入离群值），不是真实研究、不是官方隐藏案例，不得作为正式答案。",
    "演示中的 paired 分析忽略 group 分组，仅展示接口；真实两臂前后数据应分析组间变化或使用 ANCOVA/混合模型。",
    "观察性/非随机化示例不支持因果结论；离群值仅标记并保留，回归结论对离群点敏感。"
  ]
}
```

终检命令与实际输出（本次 QA 中真实运行，合成契约）：

```bash
python3 -B scripts/verify_contract.py --case case.json --result result.json --json
```
```json
{
  "status": "pass",
  "case_id": "synthetic-demo-001",
  "contract_status": "pass",
  "checked_files": 1,
  "errors": [],
  "warnings": []
}
```
> `checked_files: 1` 是因为 `evidence` 中 `output_path: "demo_analysis.json"` 存在（`verify_contract.py` 会检查键名为 `path/file/file_path/artifact_path/output_path/source_path` 的本地引用）。正式结果里这些键只放真实存在的文件；不要把普通文本放进这些键。

**不要照抄本示例的字段名**：正式 `output_contract` 可能是 JSON Schema、`required`/`required_outputs` 名称列表、字段映射，或自然语言（此时 `verify_contract` 会返回 `unverified`）。无论哪种，都必须：(1) `case_id` 与 `/input/case.json` 一致；(2) 所有必填字段非空、类型正确；(3) 文本里的每个数字来自本次 `/app/work/analysis.json`，并附证据定位；(4) 用 `verify_contract.py --case /input/case.json --result /app/output/result.json --json` 终检并按 `errors` 修复。

---

## 5. 换成正式案例时（检查清单）

1. **读完** `/input/task.md`、`/input/case.json` 与数据字典/附件，列出题面每个问法 → 对应 spec 条目（`compare`/`paired`/`assoc`/`proportion`/`correlate`/`regress`/`describe`）；不要用 `--demo` 或本示例数值。
2. 用 `--mode contract` 或直接读 `case.contract_requirements` 确认 `output_contract` 的必填字段、类型与嵌套路径。
3. 用 `--mode profile` 核对：数据格式/表、行数、列类型、缺失、重复、离群值、单位、分组水平、成功水平（`--success`）、单位（`--units`）、重复/缺失/离群值策略（`--duplicates`、`--missing-tokens`、`--outliers`）、是否强制数值（`--numeric`）。
4. 用 `--mode spec` 一次运行主分析（含 `--case /input/case.json`）；逐条读 `status`、`assumptions`、`method_decision`、`primary_test`、`effect_sizes`/`estimate`、`sensitivity`、`posthoc`、`multiplicity`、`interpretation`、`warnings`。
5. 把 `/app/work/analysis.json` 复制到 `/app/output/analysis.json`（或契约要求的名字），按契约把实际结果映射进 `/app/output/result.json`；`limitations` 必须包含：缺失/重复/离群值处理、假设偏离、敏感性是否改变结论、未覆盖方法、需人工确认项。
6. 运行 `verify_contract.py --case /input/case.json --result /app/output/result.json --json`，修到 `pass`；若为自然语言契约返回 `unverified`，按 `task.md` 人工对齐并在证据/限制中如实记录，不伪造 pass。
7. 最终只报告实际做过的分析与验证、真实数字、证据文件与限制；不写官方评分、不写白板结论。

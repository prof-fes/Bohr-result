# 排错（TROUBLESHOOTING）

现象 → 原因 → 修法。每条都来自实际运行，不是设想。

## 1. 状态类

### `status: failed`，`status_reasons` 说 `no readable material`
* 原因：case 声明的文件都不存在/不可读，或目录里没有可识别格式的文件。
* 检查：`contract --input CASE` 看 `material` 与 `declared_unresolved`。
* 修法：把材料放回 case 目录，或在 `case.json` 里写对路径（支持 `/` 与 `\`、目录、绝对路径）。

### `status: partial`，缺口里都是 `reproducibility_missing`
* 这是**正常且诚实**的结果：材料确实没给种子/环境/命令。
* 修法：补齐材料，或直接采用 `open_questions.md` 里的追问发给作者。
* 不要为了变 `ok` 而把 `setup.py` 里的 `blocking` 降级——那会让读者以为能复现。

### `status` 原本 `ok`，跑完校验变成 `partial`
* 原因：校验发现不一致（`status_reasons` 里会列出 `Vxx 名称: 细节`）。
* 常见：`V05` 未声明数字、`V09` 参数行引用的行不含该值、`V12` 未证实的同预算表述。
* 修法：按提示改正文或改材料；改正文后用 `check --dir OUT` 复验。

## 2. 抽取类

### 参数表几乎是空的
* 原因一：材料是论文 PDF，本身没有配置与日志（只有方法描述）→ 属正常，参数只能来自正文提到的值。
* 原因二：配置用了家族词表外的命名（例如 `opt.step_size`）。
* 修法：在 `params.FAMILY_SPECS` 加 alias；或看 `parameters.json.unknown_config_keys`
  里有没有它（未识别的配置键都在那里，值也在）。

### `Pxx` 抓到了奇怪的取值（如 `epochs=3` 来自"连续 3 个 epoch"）
* 原因：`hits_from_prose` 的"数值在参数名之前"方向命中了耐性窗口。
* 现状：已对 `连续/每/前/第/patience/window/within` 做前置排除。
* 修法：在 `params.hits_from_prose` 的 exclusion 列表加词；或把该句写进 `draft` 之外的文件。

### 冲突一堆（同一参数好几个值）
* 原因：材料里有多个实验（sweep）或多个版本的日志。
* 现状：同一来源内部出现 >2 个不同取值时 `confidence=low`，正文只写优先级的那个，
  但**所有冲突都会列出来**。
* 修法：把最终那次运行的日志/配置单独声明为主材料；或接受 `partial` 并回答追问。

### 数据集名抓成了模型名
* 原因：`model.name` 这类通用键被当成数据集名。
* 现状：通用键（`name`/`data`/`task`）只有在路径像 data/dataset 时才采用。
* 修法：把配置改成 `data.dataset_name: X` 这种显式结构。

### 划分计数之和 ≠ 总数
* 检查：`datasets.json` 的 `issues`；`split_counts_do_not_sum` 是 blocking。
* 常见原因：训练集数字包含验证集（材料写法不同）、或某个 split 数漏写。
* 修法：材料里补一行 total；或让作者确认；不要手改正文里的数字。

## 3. 校验类

### `V05 no undeclared number in prose`
* 含义：正文出现了一个没被任何声明覆盖的数字。
* 定位：`result.json.numbers` 里没有它；或 `claims.json` 里该句 `numbers` 缺它。
* 修法：如果它来自材料，在写句子的 `say(..., numbers=[(值, 来源)])` 里声明；
  如果是编的，删掉。**不要**把 `V05` 关掉。

### `V09 parameter rows trace to their source`
* 含义：参数表的某行，引用的 `文件:行号` 里没有那个取值（或行号越界）。
* 常见原因：手改表格后行号漂移；或把来源写成文件级（没有行号）。
* 修法：`explain --id P03` 看 `appearances[]` 的原始行，把来源改回真实行。

### `V04 every claim is in the chapter`
* 含义：`claims.json` 里的句子在 `methods.md` 里找不到原文（被改写过但台账没更新）。
* 修法：改写后用 `run` 重新生成（会重写两边）；或同步更新 `claims.json` 的 `text`。

### `V12 no unproven same-budget claim`
* 含义：正文写了"同一预算/同预算下"，但材料没有证据。
* 修法：删掉该表述，改成"材料未证明同预算，仅作参考"（正文模板已支持）。

### `V13 limitations are specific`
* 含义：限制里有套话，或全部条目都没有触发条件。
* 修法：换成"当……时，……"的写法；`draft.limitations()` 已按材料事实生成，改它而不是改正文。

## 4. 环境类

### `ModuleNotFoundError: methlib`
* 原因：用了相对路径调用但 cwd 不在 `scripts/`。
* 修法：始终用 `python3 "$SKILL/scripts/methforge.py" ...`，脚本自己把 `scripts/` 加进 `sys.path`。

### PDF 读不出内容（`material_unreadable`）
* 原因：扫描件无文字层；或 PDF 用了不支持的加密/字体。
* 修法：提供文字版；或安装 `pdftotext`/`mutool`（存在时自动优先使用）。

### 中文乱码
* 输入用 `textutil.read_text`（多种编码 + mojibake 检测）；自己产物用 `read_utf8`。
* 修法：不要把产物当外部输入用 `read_text` 读（CJK 重的 JSON 会被误判成 UTF-16）。

### Python 3.7 报语法错误
* 本 Skill 要求 3.8+（`from __future__ import annotations` + 部分写法）。
* 修法：用 3.8+；不需要 `pip install` 任何东西。

## 5. 契约类

### `output_contract.missing` 里有字段
* 含义：字段名没能路由到任何产物（`pipeline.ROUTES` 没有匹配）。
* 修法：把字段名映射加到 `ROUTES`（例如 `"实验设置" -> ("setup", "text")`）；
  或在正文里生成对应小节。**不要**用散文填 `null`。

### `empty` 里有字段
* 含义：字段有路由，但产物为空（例如 `baselines` 而材料没有基线）。
* 这是诚实结果：同时应有 `no_baseline` 缺口。修法是补材料。

## 6. 自测失败时怎么办

```bash
python3 "$SKILL/scripts/methforge.py" selftest --verbose
```

* `T01` 失败：clean fixture 不再 `ok` → 看它新增了什么 blocking 缺口；
* `T11` 失败：草稿错值没被拒 → 检查 `params.hits_from_prose` 的"值在前"方向与
  `draft._draft_conflict_index` 的来源种类；
* `T22`/`T23`/`T23b` 失败：校验器被改松了（`V05`/`V08`/`V09`）；
* `T24` 失败：`V12` 的禁用措辞被绕过；
* `T25` 失败：套话词表被删；
* `T26` 失败：状态与缺口一致性检查失效——这条最重要，它保护"partial 不能自称 ok"。

**新增不变量必须同时加一条反例**，否则自测不能证明它有效。

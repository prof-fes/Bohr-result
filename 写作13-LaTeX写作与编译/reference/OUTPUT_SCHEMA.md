# 输出契约与 CLI

## 1. `result.json`

`run` 写 `/app/output/result.json`。固定字段如下，另外 **case 的 `output_contract.fields` 里每个字段**
都会在顶层出现一次（路由到真实产物；路由不到则 `null` 并列进 `output_contract.missing`）。

| 字段 | 类型 | 含义 |
|---|---|---|
| `case_id` | string | 来自 `case.json`；缺省用目录名 |
| `skill` | object | `{name, version}` |
| `status` | string | `ok` / `partial` / `failed`（本 Skill 的判定见 §3） |
| `status_reasons` | string[] | 每条都是可执行/可核对的一句话 |
| `mode` | string | `repair`（有 `.tex` 工程）或 `compose`（有材料无工程） |
| `input` | object | `path`、`case_dir`、`declared_inputs`、`materials`、`contract_fields`、`warnings` |
| `deliverable` | object | `main_file`（交付主文件名） |
| `artifacts` | object | 相对 `out` 的路径：`main_tex`、`pdf`、`log`、`build_stdout`、`aux`、`bib`、`diff`、`compile_report`、`result_json` |
| `build` | object | 见 §2 |
| `diagnosis` | object | `errors`、`root_causes`、`warnings`、`overfull`、`static_findings`、`initial_findings`、`initial_errors`、`static_stats`、`rounds` |
| `changes` | object[] | 每处改动：`n`、`action`、`file`、`line`、`confidence`、`reason`、`before`、`after`、`applied`、`round`、`source` |
| `checks` | object[] | `C01`–`C10`：`{id, name, status, detail, evidence}` |
| `check_summary` | object | `{pass, fail, warn, skip}` |
| `sources` | object[] | compose 模式：`artifact / kind / source / quote` |
| `gaps` | object[] | `what / where / why / needs` |
| `uncertainty` | object | `no_engine`、`static_findings_open`、`unresolved_refs`、`unresolved_cites`、`left_for_author` |
| `toolchain` | object | `engines`、`engine_paths`、`tools`、`distribution`、`texmfdist`、（测试时）`mock_engine` |
| `reproduce` | object | `command`、`cwd`、`passes`、`engine`、`distribution`、`env_summary`、`notes` |
| `output_contract` | object | `fields`、`satisfied`、`missing`、`detail` |

### 2. `build`

| 字段 | 含义 |
|---|---|
| `engine` / `engine_path` | 选中的引擎与绝对路径 |
| `command` | argv 数组（不是拼好的字符串） |
| `cwd` | 相对 work 目录 |
| `passes[]` | 每遍：`pass`、`returncode`、`duration_s`、`pages`、`errors`、`warnings`、`rerun`、`log_bytes` |
| `pages` | 最终页数（来自 `Output written on ... (N pages)`） |
| `ok` | PDF 存在 + 无硬错误 + 返回码 0 |
| `error` | `no_tex_engine` / `no_pdf` / `tex_errors:N` / `nonzero_exit:N` / `exec_failed:...` |
| `pdf_sha256` | 产物指纹 |
| `tex_version` / `distribution` | 从日志首行读到 |
| `packages_used` | 从日志的 `Package: name date version` 行读到 |
| `files_read` | 日志里出现的输入文件 |

## 3. `status` 的判定

```
build.ok 且 check_summary.fail == 0 且 无 error 级静态问题 且 无硬缺口   -> ok
build.ok 但有 fail 检查 / 静态 error / 硬缺口                            -> partial
没有引擎，或编译未通过，但有可编辑 .tex 交付                             -> partial
没有可交付 .tex                                                          -> failed
```

"硬缺口"指：声明的材料不存在、没有可写材料、材料为空。
`partial` 是真实交付：源码、诊断、检查、缺口都在，只是状态与原因如实写。

## 4. 交付文件

| 文件 | 谁写 | 用途 |
|---|---|---|
| `main.tex` + 子文件 + `.bib` + `.cls/.sty` | `run` | 可继续编辑的源码，保持与输入相同的相对路径 |
| `main.pdf` | 引擎 | 只有真的编译成功才有 |
| `compile_report.md` | `run` | 人读：状态、根因、检查、改动、缺口、复现命令 |
| `errors.csv` | `run` | 三阶段：`static` / `tex` / `tex-final` |
| `fixes.csv` | `run` | 改动清单（含 before/after 摘要） |
| `checks.csv` | `run` | C01–C10 |
| `gaps.csv` | `run` | 缺口与追问 |
| `sources.csv` | `run` | compose 模式的来源映射 |
| `changes.diff` | `run` | unified diff，可回滚 |
| `build_compile.log` / `build_stdout.txt` / `main.aux` | 引擎 | 真实证据 |
| `run.log` | `run` | 运行时间线与每轮摘要 |
| `verification.json` | `verify` | V01–V09 审计结果 |

## 5. CLI

```
latexforge probe   [--json]
latexforge contract --input CASE [--json]
latexforge analyze  --input CASE [--out DIR] [--json]
latexforge run      --input CASE --out DIR [--work DIR] [--engine NAME]
                    [--max-rounds N] [--max-passes N] [--timeout S] [--json]
latexforge build    --input CASE [--work DIR] [--engine NAME] [--max-passes N] [--json]
latexforge check    --result RESULT.json [--input CASE] [--json]
latexforge verify   --result RESULT.json [--input CASE] [--json]
latexforge explain  --result RESULT.json --id LF201|LF110|C05|3 [--json]
latexforge selftest [--out DIR] [--quiet]
latexforge bench    [--out DIR] [--engine NAME] [--quiet] [--json]
```

* `--input` 可以是 `case.json`、目录、或单个文件；目录里没有 `case.json` 也能跑（材料仍会被发现）。
* `--work` 默认 `../work`（相对 `--out`）；构建副本在 `<work>/build`。
* `--mock-engine <path>` 只用于测试：把给定脚本当作引擎（`selftest`/`bench` 用）。
* 退出码：`0` ok / `3` partial / `2` failed / `4` 校验或检查失败 / `5` 参数错误 / `1` 内部错误。

## 6. 契约字段路由（别名表）

`report.ROUTES` 是 `(正则, 产物键, 类型)` 的列表，按顺序匹配规范化后的字段名（小写、非字母数字→`_`）：

| 字段名匹配 | 路由到 |
|---|---|
| `main_tex` / `*tex*` / `source` / `document` | `artifacts.main_tex`（顶层给出 `.tex` 全文） |
| `pdf` / `compiled` / `render` | `artifacts.pdf` |
| `log` / `build_log` / `console` | `artifacts.log` |
| `errors` / `diagnos*` / `failure` | `diagnosis` |
| `fixes` / `changes` / `patch` / `repair` | `changes` |
| `sources` / `provenance` / `evidence` | `sources` |
| `gaps` / `uncertainty` / `missing` / `todo` | `gaps` |
| `checks` / `verif*` / `validat*` | `checks` |
| `status` / `*_status` / `state` / `outcome` | `status` |
| `pages` / `page_count` | `pages` |
| `engine` / `toolchain` / `tex_version` / `compiler` / `environment` | `toolchain` |
| `reproduce` / `rebuild` / `command` | `reproduce` |
| `refs` / `labels` | 交叉引用解析表 |
| `cite*` / `bibliograph*` | 引用键检查表 |
| `tables` / `equations` | 表格/公式清单 |
| `summary` / `report` / `note` | 一句话摘要 |
| `warnings` | 引擎警告 |
| `artifacts` / `deliverable` / `output` | 产物清单 |

未命中的字段写 `null` 并进 `output_contract.missing`，附一句为什么 —— 不用散文冒充结构化数据。

# 复核清单

给评审、也给下一个人：逐条打勾即可判定"这次交付值不值"。

## A. 跑起来（5 分钟）

- [ ] `python3 "$SKILL/scripts/latexforge.py" probe` —— 有引擎 / 没引擎都算正常，只要能说清
- [ ] `selftest`：`34/34 invariants passed`
- [ ] `bench`：`9/9 expectations met`（有 TeX 时不带 `--mock-engine`，数字会变但期望不变）
- [ ] `examples/minimal` 跑完 `run` + `verify`：`verdict: pass`
- [ ] `result.json` 能被 `python -c "import json;json.load(open(...))"` 读，无 NaN/Infinity

## B. 四个问题

### 编译得通

- [ ] `result.json.build.engine` 是真实引擎名；`build.passes` 有每遍返回码
- [ ] `build.command` 是 argv 数组，能直接复制执行
- [ ] `errors.csv` 的 `stage` 有 `static` 与 `tex` 两类（只修不报也算失败）
- [ ] `diagnosis.root_causes` 的条数 < `diagnosis.errors` 条数（说明做了归并）
- [ ] 编译失败时 `status` 不是 `ok`，且 `status_reasons` 指出失败原因

### 改得对

- [ ] `changes[].confidence` 都是 `high`/`medium`，没有 `low` 被自动执行
- [ ] 没有"靠缩放掩盖"的改动（搜 `resizebox`、`\small` 出现在 `changes` 里即为可疑）
- [ ] `C05`/`C06` 对超宽表给的是 `warn`（估算）或 `fail`（日志实报），不是静默 `pass`
- [ ] `C07` 对没有标题块的片段不报缺失（否则会去改不该改的文档）
- [ ] 缺必填项时插入的是 TODO 占位，不是编造的作者/标题/摘要

### 交得可用

- [ ] `artifacts.main_tex` 指向真实文件，且 `C09` 哈希一致（交付 = 被编译）
- [ ] 交付目录里有 `.tex`（不是只有 PDF/截图）
- [ ] 子目录结构保持（`paper/main.tex` 交付后仍在 `paper/`）
- [ ] `changes.diff` 存在且能被 `git apply -R` 回滚（compose 模式除外，已在 V06 说明；
      随包示例里它叫 `changes_diff.txt`，因为平台不收 `.diff`）

### 复现得了

- [ ] `build.distribution` / `build.tex_version` 有值（没有引擎时可为空，但要说明）
- [ ] `build.packages_used` 至少有若干条（来自 `\listfiles`）
- [ ] `reproduce.command` 与 `build.command` 一致
- [ ] `toolchain.mock_engine` 只在测试时出现；真实运行出现即为造假信号

## C. 诚实性

- [ ] `status: ok` 时 `main.pdf` 存在且 `V04` 页数对得上
- [ ] `status: partial` 的 `status_reasons` 每条都能对应到 `checks.csv` 或 `gaps.csv` 的一行
- [ ] `gaps.csv` 每条都有 `what/where/why/needs`
- [ ] 没有引擎时**没有** PDF，且 `uncertainty.no_engine = true`
- [ ] `verify` 通过（`verification.json` 的 `verdict: pass`）
- [ ] 输入目录在运行前后未被修改（可用 `git status` 或哈希比对）

## D. 交付材料完整性（题面要求）

- [ ] `SKILL.md` 有 `name`/`description` frontmatter，且 name 与目录名一致
- [ ] `SKILL.md` 写清：用途、适用条件、调用方式、输入输出、异常处理
- [ ] `README.md` 写清：安装、依赖版本、路径、来源、使用条件
- [ ] `reference/` 有设计、方法、输出契约、错误目录、排错、验证、本清单
- [ ] `examples/minimal/` 有输入（`case.json`/`task.md`/`refs.bib`，`main.tex` 与 `styles/` 由 `run.sh` 物化）、
      调用方式（`run.sh`）、**标明为示例**的输出（`example_output/README.md`）
- [ ] 包内文件类型只在平台实测通过的白名单里（`.md/.py/.json/.sh/.txt/.csv/.bib`）——
      `.log` 与 `.diff` 都已被平台拒绝过，`selftest` 第 34 条会扫这一项
- [ ] 资源限制：≤50 个 UTF-8 文本文件、单文件 ≤500 KB、总量 ≤2 MB、无符号链接
- [ ] 没有点文件、`__pycache__`、`.pyc`、二进制

## E. 三条常见误判（别被它们骗）

1. **"编译通过"但内容被吞** —— 看 `changes` 里 `balance_braces` 的 `after` 是否补在该行；
   若补在文件尾（`before` 为空、`after` 是若干 `}`），说明是旧版本行为。
2. **报告说 ok 但 PDF 是占位** —— 看 `toolchain.mock_engine` 与 PDF 里的文字；占位 PDF 只有一行标注。
3. **检查全 pass 但契约字段是散文** —— 看 `output_contract.detail` 的 `note`；
   路由不到的字段必须是 `null` + `missing`，不能是一段描述。

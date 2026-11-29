# 示例输出（不是正式案例结果）

本目录由下面这条命令**真实生成**，用来演示接口与完整流程：

```bash
bash examples/minimal/run.sh       # SKILL=... OUT=... WORK=... 可覆盖
```

## 读这份示例前必须知道的三件事

1. **生成它的机器上没有安装任何 TeX 引擎**（`probe` 结果为空）。
   因此编译闭环用的是测试替身 `scripts/latexlib/mocktex.py`，它按 pdflatex 的协议应答
   （`.log` 版式、`file:line` 前缀、`l.N` 上下文、`.aux`、返回码、多遍 rerun）。
   `result.json.toolchain.mock_engine` 里写着替身路径 —— 这是有意的标记，真实运行时它不存在。
2. **Skill 资源只收特定的 UTF-8 文本类型**，所以这里删掉了运行产物里的
   `main.pdf`（替身写出的 3 页占位文档）、`figures/loss-curve.png`（自动生成的缺图占位）、
   以及只对当次运行成立的 `main.aux`/`run.log`/`verification.json`。
   `build_compile.log` 也删掉了：平台预检明确拒绝 `.log` 作为 Skill 资源
   （`unsupported Skill resource: build_compile.log`）。也就是说：`result.json` 里
   `artifacts.pdf` / `artifacts.log` 指向的文件不在本目录 —— 这是平台格式限制，不是运行失败。
3. 因此**不要对这个目录跑 `verify`** —— 它要求声明的 PDF 真的存在。请对自己的 `run` 输出跑：

   ```bash
   python3 scripts/latexforge.py run    --input examples/minimal --out /tmp/out --work /tmp/work
   python3 scripts/latexforge.py verify --result /tmp/out/result.json
   ```

**这份示例证明的是流水线（预检 → 编译 → 诊断 → 修复 → 复核 → 交付）能闭合，
不是证明 TeX 排版正确。** 在装了 TeX 的机器上重跑同一条命令，`mock_engine` 会消失、
`main.pdf` 会是真正的排版产物。这一点也写在 `reference/VALIDATION.md` 与 `SKILL.md` §7。

## 这份输出说明了什么

| 文件 | 看什么 |
|---|---|
| `errors.csv` | `stage=static` 三行（`LF201`/`LF218`/`LF212`）+ `stage=tex` 一行（`LF101`）：预检与真实日志互补 |
| `fixes.csv` | 4 处改动，每处含 `confidence`、`reason`、before/after |
| `changes_diff.txt` | 4 个 hunk 的 unified diff，可 `git apply -R` 回滚（`.txt` 后缀见下方说明） |
| `checks.csv` | `C01`–`C10` 全 pass（10/10） |
| `gaps.csv` | 1 条：图片缺失，需要作者提供原图 |
| `compile_report.md` | 人读版本：状态、根因、检查、改动、缺口、复现命令 |
| `main_tex.txt` | 交付源码本身（运行时叫 `main.tex`）：作者的源文件 + 4 处改动，没有插 `\listfiles` |
| `result.json` | 契约：9 个 `output_contract.fields` 全部路由成功，`missing` 为空 |

`changes_diff.txt` / `main_tex.txt` 在真实运行里分别叫 `changes.diff` 与 `main.tex`。
改名只是因为平台拒绝白名单外的 Skill 资源扩展名（`.diff` 已被实测拒绝），
内容一字未改——`result.json.artifacts` 里记的仍是运行时的真实文件名。

示例输入只有 4 处缺陷，是刻意做小的：它演示**怎么判断**，不演示"覆盖所有错误类型"——
后者看 `scripts/latexforge.py bench` 的 8 个用例。

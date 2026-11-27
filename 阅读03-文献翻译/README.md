# 阅读03｜文献翻译 — paper-bilingual-translator

一个可被 Agent 调用的**文献双语对照翻译 Skill**：把一篇论文切成带页码锚点的稳定段落，
抽出并**锁定术语表**，把翻译工作拆成自包含的批次交给 Agent，最后逐段核查数字、单位、
引文标记、图表与公式引用、否定与限定关系、术语一致性，产出可回指原文的双语结果。

它不做机器翻译，也不自带答案：**代码负责结构与核验，模型负责译文本身**。
这个分工是刻意的 —— 模型擅长产出目标语言，不擅长"不丢那个 `[13]`"。

---

## 1. 交付内容

| 路径 | 内容 |
|-|-|
| `SKILL.md` | Skill 本体：触发条件、调用方式、批处理流程、检查规则、异常处理、限制 |
| `scripts/translate.py` | 命令行入口：`prepare / next / status / ingest / terms / verify / assemble / probe / selftest` |
| `scripts/translator/` | 实现：文档读入、段落单元、术语表、批次规划、核验规则、结果装配、自测 |
| `scripts/pdfkit/` | 无第三方依赖的 PDF 引擎（分栏、表格、公式、参考文献），仅用标准库 |
| `reference/glossary_seed_ml.csv` | 约 220 条 CS/ML 英中术语种子（仅作建议，`proposed` / `keep`） |
| `reference/DESIGN.md` | 每个设计取舍的理由，以及被否决的方案 |
| `reference/OUTPUT_SCHEMA.md` | `result.json` 全部字段说明 |
| `reference/GLOSSARY_FORMAT.md` | 术语表格式、状态语义、增删锁定配方 |
| `reference/TROUBLESHOOTING.md` | 现象 → 原因 → 处理 |
| `examples/minimal/` | 可运行的最小示例（含输入、命令、示意输出，**已标注为示例**） |

依赖：只需要 `python3` 3.8+，无第三方包。可选增强：`python-docx`（额外产出 `.docx`）。

## 2. 快速开始

```bash
python3 scripts/translate.py probe                                     # 环境自检
python3 scripts/translate.py prepare --input /input/case.json --out /app/output
python3 scripts/translate.py next    --out /app/output                 # 取下一批
#   把 work/batches/batch-NNN.json 译成 work/translations/batch-NNN.json
python3 scripts/translate.py ingest   --out /app/output                # 校验覆盖
python3 scripts/translate.py assemble --out /app/output                # 生成全部交付物
```

产出：`result.json`、`bilingual.md`、`bilingual.csv`、`bilingual.docx`、
`glossary.csv`、`qa_report.md`、`review_queue.csv`、`run.log`，
中间态在 `work/`（段落、批次、译文、manifest），重跑不丢已译内容。

## 3. 四个重点问题分别怎么落地

| 题目关注点 | 具体机制 | 能否被核验 |
|-|-|-|
| **术语稳** | `glossary.csv` 是有状态的表：`locked` / `keep` / `proposed` / `rejected`。只有 `locked`/`keep` 被强制；每段译文按该段实际出现的术语逐条检查，违反即报 `term_inconsistent` 并让 `status` 变 `partial` | 是：`qa_report.md` 给出每个术语的"出现段数 / 符合段数 / 一致率" |
| **段落全** | 段落单元 `U0001…` 按阅读顺序一次性编号，永不重排；跨页/跨栏断开的段落在相邻单元上记 `continued_from` / `continues_to`，并把上文原文与译文尾部带进下一批 | 是：`coverage.missing` 是真实缺段数，`bilingual.md` 每段都能回指页码与 bbox |
| **关系准** | 数字（多重集合比较）、单位、`[13]` 这类引文标记、`Figure 2`→图 2 / `Table 1`→表 1 / `Eq. (3)`→式 (3) / `Section 3.1`→第 3.1 节、`N = 6` 这类公式 token、否定词与限定词（not/only/except/however）逐段核对 | 是：每条规则是**可审计的字符串判定**，错误级别与理由写在 `checks` 和 `review_queue.csv` |
| **可核验** | 每个段落都带 `page`、`bbox`、`section`、逐字原文 `source`、译文 `target`、命中的锁定术语与逐项检查结果；`result.json` 内嵌整张双语表 | 是：评审无需信任译文，可回到 `bilingual.md` 指出的那一页那一框 |

## 4. 与基础 Agent 的对照（怎么比才公平）

同一篇文献、同一份术语表口径下，只替换"是否加载本 Skill"：

* **基础 Agent** 拿到的是线性化文本，术语只能写在提示里，没有强制，也没有逐段核验；
* **加载 Skill 后**，段落边界由版面引擎决定（不由模型决定），术语是文件里的硬约束，
  数字/引文/图表引用/否定词有机械核对，失败会在 `status` 和 `review_queue.csv` 里显性化。

可被复核的指标（都由 Skill 自己输出，不是文字自述）：

| 指标 | 来源 |
|-|-|
| 术语一致率 | `qa_report.md` 第 3 节，逐术语 `units` / `units_ok` |
| 长文完整率 | `coverage`：`units_total` / `translated` / `missing` / `duplicate_ids` / `out_of_order` |
| 事实准确率 | `qa.checks`：`number_missing` / `citation_missing` / `ref_missing` / `negation_missing` / `formula_token_missing` |
| 效率 | `runtime.seconds_total`，以及批次数（一批 = 一次模型请求） |

> 说明：这里**不写**任何平台评分或对照分数。模型、案例版本、运行预算与真实轨迹由平台记录；
> 本作品只提供能产生上述指标的可运行实现。

## 5. 本机实测记录（真实运行，非评测成绩）

在同一台机器、Python 3.12、纯标准库条件下：

| 运行 | 结果 |
|-|-|
| `selftest` | **46/46 条不变量通过**，含"每条检查规则在故意写坏的一对上必须触发" |
| 15 页论文（arXiv 1706.03762）全文 `prepare` | 2.1 s，221 单元 / 145 段落，33 批，88 条术语（64 锁定） |
| 同文 Abstract+Introduction 范围翻译（9 单元，人工译） | `status: ok`，0 错误 0 警告，67 条强制术语 0 违反 |
| 16 页论文（arXiv 1810.04805）全文 `prepare` | 2.0 s，497 单元，39 批 |
| 合成最小示例（3 单元） | `status: ok`，0 错误 0 警告 |

16 页那篇的 PDF 文字层几乎全是单行块，版面引擎的段落合并失效；Skill 用几何重建
（左边界不许右移、行距 vs 段距、短行句末、项目符号体）把它从 1113 单元修到 497 单元，
这个过程和数字都写在 `reference/DESIGN.md` 第 4 节。

## 6. 已知限制（写出来，而不是藏起来）

1. **不含模型**：Skill 不会自己翻译，它让译文可控、可查、可复现。
2. **版面是启发式**：引擎合错的段落会在下游一致地错；建议抽查一页。
3. **术语覆盖有限**：不在 case、种子表或发现规则里的术语不会被强制；`glossary.csv` 就是全部清单。
4. **检查是词法的**：一句"数字和引文都对"的流畅误译能通过检查 —— 所以有 `review_queue.csv`
   和 `qa_report.md` 里"这些检查不能告诉你什么"一节。
5. **预算**：一批一次模型请求；默认打包下 15 页约 33 批，16 页密排双栏约 39 批，
   超出 `--max-batches` 会自动重打包并记录。
6. **扫描件**：没有文字层的页面如实写进 `uncertainty`，不猜、不编。

## 7. 目录结构

```
submission/
  SKILL.md            README.md
  scripts/
    translate.py      translator/{ingest,units,glossary,batches,checks,assemble,selftest}.py
    pdfkit/           （仅标准库的 PDF 引擎）
  reference/
    DESIGN.md  OUTPUT_SCHEMA.md  GLOSSARY_FORMAT.md  TROUBLESHOOTING.md
    glossary_seed_ml.csv
  examples/minimal/
    case.json  input.md  run.sh  README.md
```

## 8. 作品链接

见同目录 `GITHUB_URL.txt`（第一行为作品所在 GitHub 目录，第二行为本提交目录内的入口文件）。

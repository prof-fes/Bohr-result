# Bohr-result

Bohrium / The Playground 比赛作品归档，按题目名称分类。

| 题目 | 目录 | 作品 |
|---|---|---|
| 阅读01｜文献文档解析 | [阅读01-文献文档解析](./阅读01-文献文档解析/) | `paper-structure-parser`：科研 PDF 结构化解析 Skill |
| 阅读03｜文献翻译 | [阅读03-文献翻译](./阅读03-文献翻译/) | `paper-bilingual-translator`：术语锁定 + 逐段核验的双语对照翻译 Skill |
| 阅读10｜文献总结与结构化笔记 | [阅读10-文献总结与结构化笔记](./阅读10-文献总结与结构化笔记/) | `paper-section-notes`：章节对齐 + 锚点回链 + 可复核的结构化笔记 Skill |
| 阅读14｜Nanopublication | [阅读14-Nanopublication](./阅读14-Nanopublication/) | `paper-nanopubs`：原子断言 + 最小充分证据 + nanopublication 导出 Skill |
| 阅读15｜文献知识图谱构建 | [阅读15-文献知识图谱构建](./阅读15-文献知识图谱构建/) | `paper-kg`：带证据的实体关系图谱、跨篇对齐、查询与增量更新 Skill |
| 写作02｜学术语言润色 | [写作02-学术语言润色](./写作02-学术语言润色/) | `academic-polish`：守恒门（六类受保护对象 + 0–5 级强度）+ 逐句留痕 + 术语冻结的学术润色 Skill |
| 写作04｜参考文献与引用管理 | [写作04-参考文献与引用管理](./写作04-参考文献与引用管理/) | `citefix`：单一映射同步正文与文献表、可解释去重、磁盘级校验的引用管理 Skill |

## 目录约定

- 每个题目一个目录，目录名使用「题目编号-题目名称」。
- 题目目录内放提交给平台的 Skill 资源：`SKILL.md`、`scripts/`、`reference/`、`examples/` 等。
- 平台提交时，`GITHUB_URL.txt` 第一行指向对应题目目录，第二行写 `SKILL.md`。
- 仓库根目录可以放 `README.md` 和 `.gitignore`；平台提交目录内不要放 `.gitignore`。
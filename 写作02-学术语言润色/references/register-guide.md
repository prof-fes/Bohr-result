# 文体与语域速查（Register Guide）

同一个意思，投期刊、写学位论文、写基金、回审稿意见，语气不一样。先定文体，再动笔。

## 1. 五种文体

### journal（期刊论文）

- 人称：尽量非人称；`we` 可用但不滥用。
- 时态：方法/结果用过去时（`was measured`），普遍事实用现在时（`X is known to`）。
- 语气：克制。断言按证据分级，不写 `very / really / extremely / obviously`。
- 避免：口语连接词（`so`、`basically`、`a lot of`）、宣传化形容词（`novel`、`powerful` 堆砌）。
- 中文期刊：少用「我们」，多用「本文 / 本研究」；避免「非常」「十分」「极其」。

### thesis（学位论文）

- 允许比期刊更完整的铺垫与过渡；章节间要有承接句。
- 第一人称单数可用（`I`），但同一章内保持一致。
- 定义、符号、缩写要在章首交代；跨章引用写清「见 2.3 节」。

### grant（基金申请书）

- 语气更有推动力，但仍需证据支撑；避免绝对化（`will certainly`）。
- 结构词优先：`Aim 1 / Approach / Expected outcome / Risk & mitigation`。
- 中文申请书：多用「拟」「将」「预期」，少用「一定」「必然」。

### referee-response（审稿回复）

- 先复述审稿人意见，再回答，再说明改动位置（`We thank the reviewer... We have revised §3.2...`）。
- 不辩解、不情绪化；不同意时给证据与边界，不硬顶。
- 每条意见单独成段，编号与意见一一对应。

### abstract（摘要 / 会议短文）

- 一句话背景、一句话问题、一句方法、两三句结果（带数值）、一句结论（带限定）。
- 不出现引用编号、不出现 `Fig.`、不出现未展开缩写。
- 结论句的强度不得超过正文结果支持的强度。

## 2. 通用禁改项

- 作者刻意使用的领域固定表达（`in vitro`、`ab initio`、`de novo`、`post hoc`）不改。
- 作者的声音（第一人称、主动/被动偏好）不改，除非造成语法错误或语域明显错位。
- 术语不改（见 `terminology-rules.md`）。

## 3. 口语化 → 学术化 对照

| 口语/宣传化 | 学术写法 |
|---|---|
| a lot of | many / a large number of |
| really important | important |
| we believe | we argue / the evidence suggests |
| will surely | is expected to / may |
| obviously / clearly | （删去，或改为 `as shown in Fig. 2`） |
| huge / massive | large / substantial |
| get better | improve |
| 非常显著 | 显著 |
| 我们都知道 | 已有研究表明 |
| 一定会 | 预期将 / 可能 |

## 4. 语域判断不确定时

在 `result.json` 里写 `"register": "unknown"`，并在 `uncertainties` 说明「目标文体不明，按期刊论文处理」，
不要凭猜测改人称与时态体系。

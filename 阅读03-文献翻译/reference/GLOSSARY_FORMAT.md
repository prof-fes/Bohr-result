# Glossary format and recipes

## File

`glossary.csv` at the output root. UTF-8, comma separated, one row per term:

```csv
term_id,source,target,status,kind,occurrences,pages,note,covered_by
T0001,attention,注意力,locked,phrase,204,1;2;3;4,supplied by the case,
T0002,BLEU,,keep,acronym,12,1;6,metric name,
T0003,transformer,变换器,proposed,word,57,1;2;3,confirm: rendering varies by venue,
T0004,convolutional,卷积,locked,word,9,2,seed glossary,convolutional neural network
```

| column | notes |
|-|-|
| `term_id` | stable id; assigned by `prepare`, kept across rebuilds |
| `source` | the source-language form. Matching is word-bounded, case-insensitive for ordinary words, case-sensitive for acronyms, and tolerant of a plural `s`/`es`/`ies` |
| `target` | the required rendering. Several accepted renderings may be separated by `/`, `|` or `;` — any one satisfies the check |
| `status` | `locked`, `keep`, `proposed`, `rejected` |
| `kind` | `acronym`, `phrase`, `word` (informational) |
| `occurrences` | how many times the term occurs in the document |
| `pages` | where it occurs, `;`-separated |
| `note` | provenance or a reviewer instruction; a note starting with `confirm` keeps the term out of `--accept` |
| `covered_by` | filled automatically when every occurrence sits inside a longer enforced term |

## Statuses

| status | enforced | effect |
|-|-|-|
| `locked` | yes | every paragraph containing the term must contain `target` |
| `keep` | yes | every paragraph containing the term must still contain the source form (BLEU, softmax, ReLU, model names) |
| `proposed` | no | injected into batch payloads as a suggestion, reported in the QA table |
| `rejected` | no | never proposed or reported again |

`proposed` is not a failure state: a document with no terminology requirement can
legitimately end with everything proposed. `qa_report.md` says so explicitly.

## Supplying a glossary with the case

`case.json` may carry terms directly, and they win over everything else:

```json
{"glossary": [{"source": "attention", "target": "注意力"}]}
```
```json
{"terms": {"attention": "注意力", "BLEU": null}}
```
```json
{"glossary_path": "terms.csv"}
```

Accepted shapes: a list of `[source, target]` pairs, a list of objects
(`source`/`src`/`term`/`en` plus `target`/`tgt`/`translation`/`zh`), or a mapping
of source → target. Extra files can be layered with `--glossary path.csv`
(repeatable); `--no-seed` disables the bundled seed glossary.

## Recipes

**Review what was proposed, most frequent first**

```bash
python3 scripts/translate.py terms --out /app/output --status proposed --limit 40
```

**Lock a term you know, add one the extractor missed**

```bash
python3 scripts/translate.py terms --out /app/output --set "attention=注意力"
python3 scripts/translate.py terms --out /app/output --add "masked language model=掩码语言模型"
```

**Keep a Latin-script name**

```bash
python3 scripts/translate.py terms --out /app/output --keep BLEU
```

**Drop a bad suggestion** (it will not be re-proposed unless the document changes)

```bash
python3 scripts/translate.py terms --out /app/output --reject "paper"
```

**Demote a lock that turned out wrong**

```bash
python3 scripts/translate.py terms --out /app/output --unlock transformer
```

**Lock everything with a target and at least three occurrences**

```bash
python3 scripts/translate.py terms --out /app/output --accept --accept-min 3
```

Every one of these patches the batch payloads that are not yet translated and
updates `lock_sha256`, so `result.json` always names the exact glossary that was
enforced.

## Seed glossary

`reference/glossary_seed_ml.csv` holds ~220 CS/ML terms. It is a *suggestion
source*, not authority:

* rows carry `proposed` or `keep`; nothing is enforced until you accept or edit it;
* rows whose note starts with `confirm` are deliberately never auto-locked
  (e.g. whether *Transformer* stays in Latin script, whether *token* is 词元 or 标记);
* `keep` rows are terms that Chinese ML papers conventionally leave in Latin script.

To add a discipline, copy the file, edit it, and pass it with `--glossary`. The
format is the same five columns the seed uses: `source,target,status,kind,note`.

## Editing rules

1. Do not edit `term_id` by hand; `prepare --force` reassigns ids but keeps your
   decisions by matching `source`.
2. Changing a `locked` target after some batches are translated will produce
   `term_inconsistent` errors — that is the point. `review_queue.csv` lists the
   affected paragraphs; fix them and re-assemble.
3. If two terms would fight (one inside the other), the shorter one gets
   `covered_by` and stops being enforced. Leave `covered_by` alone: it is computed
   per document, not a decision.

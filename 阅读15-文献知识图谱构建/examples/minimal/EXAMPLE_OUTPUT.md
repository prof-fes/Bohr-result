# Example output — **illustration only**

> **This is an example, not a formal case result.** It was produced by running this
> submission on `examples/minimal/case.json`, whose two "papers" are fictional
> material written for this example. The numbers, node names and quotes below are
> real output of the real code on that fictional input; they are **not** a
> benchmark score, not a hidden-test result, and not a prepared answer to any
> official case.

## Invocation

```bash
python3 scripts/paperkg.py run \
  --input examples/minimal/case.json \
  --out   examples/minimal/example-output
```

```json
{
  "status": "ok",
  "status_reasons": [],
  "case_id": "example-two-paragraph-papers",
  "nodes": 14,
  "edges": 5,
  "queries": 7,
  "merges": 5,
  "conflicts": 1
}
```

## What the graph contains (abridged)

Nodes (14 total; the interesting ones):

| display_id | type | label | papers |
|-|-|-|-|
| `N0003` | method | SparseFormer | 2 |
| `N0005` | method | Transformer | 1 |
| `D0001` | dataset | WMT 2014 | 2 |
| `M0001` | metric | BLEU | 2 |
| `T0001` | task | machine translation | 1 |
| `C0001` | conclusion | learned sparsity improves translation quality | **2** |
| `R0001` | researcher | Example Author | 1 |

Edges (5 total):

| id | relation | subject | object | grade | values |
|-|-|-|-|-|-|
| `E0001` | contradicts | These findings | learned sparsity improves translation quality | B | — |
| `E0002` | outperforms | SparseFormer | Transformer | B | — |
| `E0003` | reports | SparseFormer | BLEU | A | `27.4`, `26.9` |
| `E0004` | supports | Our results | learned sparsity improves translation quality | B | — |
| `E0005` | uses | SparseFormer | Transformer | B | — |

`E0003` is the interesting one: it carries two values from two papers for the same
metric and the same reported dataset, and it does **not** pick a winner.

```json
{
  "relation": "reports",
  "subject": {"label": "SparseFormer", "type": "method"},
  "object": {"label": "BLEU", "type": "metric"},
  "papers": ["src-56f3f6b460", "src-74c6ca38cc"],
  "cross_paper": true,
  "qualifiers": {"dataset": ["WMT 2014 English-to-German"]},
  "values": [
    {"source_id": "src-74c6ca38cc", "paragraph_id": "ex-a-p2", "value": "27.4", "unit": "BLEU"},
    {"source_id": "src-56f3f6b460", "paragraph_id": "ex-b-p1", "value": "26.9", "unit": "BLEU"}
  ],
  "value_agreement": "differ",
  "value_note": "values from different papers are kept separately; they are not averaged or merged",
  "evidence": [{
    "source_id": "src-74c6ca38cc",
    "paragraph_id": "ex-a-p2",
    "quote": "On the WMT 2014 English-to-German translation task, SparseFormer achieves 27.4 BLEU, outperforming the Transformer baseline by 1.1 BLEU.",
    "char_start": 0,
    "char_end": 136,
    "offset_basis": "paragraph text of this paragraph_id",
    "cue": "achieves",
    "grade": "A",
    "roles_in_quote": {"subject": true, "cue": true, "object": true}
  }],
  "evidence_grade": "A"
}
```

The disagreement is written down as a conflict record instead of being resolved:

```json
{
  "conflict_id": "CV0001",
  "kind": "value_conflict",
  "cross_paper": true,
  "dataset": ["WMT 2014 English-to-German"],
  "values": [
    {"source_id": "src-56f3f6b460", "value": "26.9", "unit": "BLEU", "paragraph_id": "ex-b-p1"},
    {"source_id": "src-74c6ca38cc", "value": "27.4", "unit": "BLEU", "paragraph_id": "ex-a-p2"}
  ],
  "decision": "keep_separate",
  "detail": "the same metric on the same reported dataset has different values in different papers; both are kept with their paragraph, and no value is preferred"
}
```

`C0001` is a **cross-paper concept node**: paper A asserts it (`E0004`, supports),
paper B contradicts it (`E0001`). Neither sentence is merged into the other.

## Queries (example output, 2 declared + 5 canonical)

| id | origin | status | answer |
|-|-|-|-|
| `q1` | `case.json:questions` | answered | `SparseFormer uses Transformer [src-74c6ca38cc]` |
| `q2` | `case.json:questions` | answered | `SparseFormer reports 27.4 BLEU on WMT 2014 English-to-German [src-74c6ca38cc/ex-a-p2] ; SparseFormer reports 26.9 BLEU … [src-56f3f6b460/ex-b-p1]` |
| `c1` | canonical | answered | `SparseFormer appears in 2 papers (src-56f3f6b460, src-74c6ca38cc); 3 relation(s) leave or enter it` |
| `c2` | canonical | answered | `SparseFormer outperforms Transformer on WMT 2014 English-to-German …` |
| `c3` | canonical | answered | `src-74c6ca38cc reports 27.4 BLEU; src-56f3f6b460 reports 26.9 BLEU` |
| `c4` | canonical | answered | `1 record(s): value_conflict` |
| `c5` | canonical | answered | `4 edge(s) below grade A: E0001(B), E0002(B), E0004(B), E0005(B)` |

A question the graph cannot answer returns the uncomfortable answer:

```json
{
  "query": "What is the melting point of unobtainium?",
  "kind": "unmatched",
  "status": "not_answered",
  "answer": null,
  "unresolved": [{
    "reason": "no_entity_matched",
    "detail": "no node label or alias occurs in the question; the graph cannot be traversed from an unknown anchor",
    "where_to_look": "inspect graph.json nodes[].label and aliases, then re-ask with a surface form that occurs in a paragraph"
  }]
}
```

## Files written

```
result.json  graph.json  graph.jsonl  nodes.csv  edges.csv
graph.dot    graph.ttl   graph.mmd    queries.json  sources.json
verification.json  report.md  run.log
```

`report.md` renders the same content for a human, including a Mermaid diagram.
`verification.json` for this run reports `passed: true` with zero relocations and
zero failures.

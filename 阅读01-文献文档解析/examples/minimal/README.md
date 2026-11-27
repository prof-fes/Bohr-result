# Minimal invocation example

**This is an example, not a formal case result.** It exists to show the exact
call shape and the shape of what comes back.

## Input

`examples/minimal/case.json`

```json
{
  "case_id": "example-001",
  "inputs": ["../../corpus/attention.pdf"],
  "output_contract": {
    "fields": ["title", "authors", "abstract", "page_count", "sections", "tables", "references"]
  }
}
```

`examples/minimal/task.md` — any instruction text. It is stored as
`task_excerpt` and never executed.

## Call

```bash
python3 scripts/parse_documents.py run \
    --input examples/minimal/case.json \
    --task  examples/minimal/task.md \
    --out   examples/minimal/out
```

`run.sh` in this directory is the same command with paths resolved relative to
itself.

## Output — excerpt of `out/result.json`

Trimmed to the fields that matter for reading the contract. The real file also
carries every page, block, font and quality number.

```jsonc
{
  "case_id": "example-001",
  "status": "ok",
  "status_reasons": [],
  "skill": {"name": "paper-structure-parser", "version": "1.0.0", "schema_version": "1.0"},
  "coordinate_system": "PDF user space: origin bottom-left, y increases upward",
  "inputs": [{"path": "…/attention.pdf", "sha256": "…", "bytes": 2215244}],
  "output_contract": {
    "declared": ["title", "authors", "abstract", "page_count", "sections", "tables", "references"],
    "satisfied": {
      "title": "Attention Is All You Need",
      "authors": ["Ashish Vaswani", "Noam Shazeer", "Niki Parmar", "Jakob Uszkoreit",
                  "Llion Jones", "Aidan N. Gomez", "Łukasz Kaiser", "Illia Polosukhin"],
      "abstract": "The dominant sequence transduction models are based on complex …",
      "page_count": 15,
      "sections": [{"id": "p2_b5", "level": 1, "text": "1 Introduction", "page": 2,
                    "bbox": [72.0, 700.1, 240.3, 712.4]}],
      "tables": [{"id": "table_9_1", "page": 9, "method": "alignment",
                  "n_rows": 4, "n_cols": 4, "header": ["Model", "BLEU", "…"]}],
      "references": [{"number": "1", "year": "2014", "page": 14, "text": "…"}]
    },
    "missing": []
  },
  "result": {
    "page_count": 15,
    "typography": {"body_size": 9.876, "leading": 10.91},
    "front_matter": {"title": "Attention Is All You Need", "…": "…"},
    "pages": [{"page": 1, "text_layer": true,
               "blocks": [{"id": "p1_b4", "page": 1, "order": 4, "kind": "paragraph",
                           "bbox": [72.0, 536.2, 497.0, 558.1],
                           "text": "Ashish Vaswani Noam Shazeer Niki Parmar …"}],
               "margin_text": [{"angle": 90, "text": "arXiv:1706.03762v7 [cs.CL] 2 May 2019"}]}],
    "quality": {"chars_extracted": 33497, "block_coverage": 0.9896,
                "pages_without_text": [], "unmapped_glyph_codes": 0,
                "warning_count": 0, "repaired_xref": false, "encrypted": false}
  },
  "uncertainty": [],
  "runtime": {"seconds": 2.05, "python": "3.12.14", "backend": "pdfkit-native"}
}
```

## Output — `out/parsed.md` (first lines)

```markdown
# Attention Is All You Need

*Ashish Vaswani, Noam Shazeer, Niki Parmar, Jakob Uszkoreit, Llion Jones, …*

## Abstract

The dominant sequence transduction models are based on complex recurrent or …

<!-- page 2 -->

# 1 Introduction

Recurrent neural networks, long short-term memory [13] and gated recurrent …
```

## What this example demonstrates

| Requirement | Where it shows |
|-|-|
| input identified | `case_id`, `inputs[].sha256` |
| main result | `output_contract.satisfied` and `result.front_matter` |
| evidence anchored | every block has `page` + `bbox`; `margin_text` keeps the rotated stamp |
| run status | `status: "ok"` with an empty `status_reasons` |
| uncertainty | `uncertainty: []` — here it is genuinely empty; on a scanned file it is not |
| self-check | `result.quality.block_coverage = 0.9896` |

## To see the failure path

Point the same command at a directory that does not exist:

```bash
python3 scripts/parse_documents.py run --input Z:/nonexistent/case.json --out /tmp/x
```

```json
{"ok": false, "status": "failed", "out": "/tmp/x/result.json",
 "pages": null, "chars": 0, "missing_contract_fields": []}
```

Exit code `2`, `status_reasons: ["no input document could be read"]`, and nothing
invented. Note that when `--input` names a *real* directory with no document in
it, the parser falls back to scanning that directory — that is the behaviour the
harness relies on, so the failure case needs a path whose directory is absent.

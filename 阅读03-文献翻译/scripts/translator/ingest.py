"""Read the case and turn the source document into page-anchored blocks.

Backends, in the order they are tried:

* PDF  -> the bundled ``pdfkit`` engine (standard library only, no install).
* DOCX -> ``python-docx`` when installed, otherwise a stdlib OOXML reader.
* PPTX -> ``python-pptx`` when installed, otherwise a stdlib OOXML reader.
* TXT / MD -> paragraph splitter.

Every backend returns the same normalised dict, so the rest of the skill never
has to know where the text came from. Nothing here invents text: if a page has
no usable text layer the page is reported, not guessed.
"""

from __future__ import annotations

import os
import re
import zipfile

from . import util

DOC_EXTS = (".pdf", ".docx", ".pptx", ".txt", ".md", ".markdown", ".rst", ".tex")

# keys a case file may use, in the order we trust them
CASE_INPUT_KEYS = ("inputs", "files", "documents", "materials", "sources",
                   "pdf", "document", "input", "path")
CASE_TARGET_KEYS = ("target_language", "target_lang", "target", "to_language",
                    "language", "lang")
CASE_GLOSSARY_KEYS = ("glossary", "terms", "terminology", "glossary_path",
                      "glossary_file")
CASE_ID_KEYS = ("case_id", "id", "name", "slug")


def load_case(case_path, input_dir=None, explicit=None, exclude=()):
    """Read ``case.json`` defensively and return a normalised case spec."""
    raw = util.read_json(case_path) or {}
    spec = {
        "case_id": None,
        "target_language": "zh",
        "glossary": [],
        "scope": {},
        "output_contract": {},
        "task_text": None,
        "raw": raw,
        "notes": [],
        "inputs": [],
    }
    if not isinstance(raw, dict):
        spec["notes"].append("case file is not a JSON object; using directory scan")
        raw = {}

    for key in CASE_ID_KEYS:
        if isinstance(raw.get(key), (str, int)) and str(raw.get(key)).strip():
            spec["case_id"] = str(raw[key]).strip()
            break

    for key in CASE_TARGET_KEYS:
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            spec["target_language"] = normalise_lang(val)
            break
        if isinstance(val, dict):
            for sub in ("code", "name", "lang"):
                if isinstance(val.get(sub), str) and val[sub].strip():
                    spec["target_language"] = normalise_lang(val[sub])
                    break
            break

    for key in CASE_GLOSSARY_KEYS:
        if key in raw and raw[key]:
            spec["glossary"] = parse_glossary_blob(raw[key])
            if spec["glossary"]:
                spec["notes"].append(
                    "case file supplied %d glossary term(s); they are locked first"
                    % len(spec["glossary"]))
            break

    # scope hints: which pages/paragraphs/sections the task actually asks for
    for key in ("scope", "range", "sections", "section", "pages", "paragraphs",
                "paragraph_range", "target_sections"):
        if key not in raw or not raw[key]:
            continue
        value = raw[key]
        if isinstance(value, dict):
            # {"scope": {"sections": [...]}} — flatten one level so the scope
            # parser sees the same keys as the flat form
            for sub_key, sub_value in value.items():
                if sub_value:
                    spec["scope"][sub_key] = sub_value
        else:
            spec["scope"][key] = value

    contract = raw.get("output_contract") or {}
    if isinstance(contract, dict):
        fields = contract.get("fields") or contract.get("required") or contract.get("output") or []
        spec["output_contract"] = {
            "declared": list(fields) if isinstance(fields, (list, tuple)) else [],
            "raw": contract,
        }
    elif isinstance(contract, (list, tuple)):
        spec["output_contract"] = {"declared": list(contract), "raw": contract}

    spec["task_text"] = _task_text(case_path, raw)
    spec["inputs"] = resolve_inputs(raw, case_path, input_dir, explicit, exclude)
    return spec


def _task_text(case_path, raw):
    for key in ("task", "task_text", "instruction", "instructions", "prompt"):
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            return util.clean_text(val)[:4000]
    # task.md normally sits next to case.json
    if case_path:
        for name in ("task.md", "TASK.md", "README.md"):
            cand = os.path.join(os.path.dirname(os.path.abspath(case_path)), name)
            if os.path.isfile(cand):
                try:
                    return util.clean_text(util.read_text(cand))[:4000]
                except Exception:
                    continue
    return None


def resolve_inputs(raw, case_path, input_dir=None, explicit=None, exclude=()):
    """Find the documents to translate: explicit, then case keys, then a scan."""
    found = []
    for path in explicit or []:
        found.append(os.path.abspath(path))
    if not found:
        found.extend(_paths_from_case(raw, case_path))
    if not found and input_dir and os.path.isdir(input_dir):
        found.extend(_scan_dir(input_dir))
    if not found and case_path:
        found.extend(_scan_dir(os.path.dirname(os.path.abspath(case_path))))
    out = []
    exclude = {os.path.abspath(p) for p in exclude}
    for path in found:
        path = os.path.abspath(path)
        if path in exclude or not os.path.isfile(path):
            continue
        if path.lower().endswith(DOC_EXTS) and path not in out:
            out.append(path)
    return out


def _paths_from_case(raw, case_path):
    out = []
    base = os.path.dirname(os.path.abspath(case_path)) if case_path else os.getcwd()

    def take(value):
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, (list, tuple)):
            if isinstance(value, dict):
                for k in ("path", "file", "uri", "href", "name"):
                    if isinstance(value.get(k), str):
                        take(value[k])
                        return
            return
        for item in value:
            if isinstance(item, str):
                cand = item if os.path.isabs(item) else os.path.join(base, item)
                if os.path.isfile(cand):
                    out.append(cand)
            elif isinstance(item, dict):
                take(item)

    for key in CASE_INPUT_KEYS:
        if key in raw and raw[key]:
            take(raw[key])
    return out


def _scan_dir(root, limit=40):
    out = []
    for name in sorted(os.listdir(root)):
        path = os.path.join(root, name)
        if os.path.isfile(path) and name.lower().endswith(DOC_EXTS):
            out.append(path)
        if len(out) >= limit:
            break
    return out


def normalise_lang(value):
    v = (value or "").strip().lower().replace("_", "-")
    if not v:
        return "zh"
    if v.startswith("zh") or v in ("chinese", "cn", "中文", "汉语", "简体中文", "繁體中文"):
        return "zh-Hant" if ("hant" in v or "繁" in v) else "zh"
    if v.startswith("en"):
        return "en"
    if v.startswith("ja") or v in ("japanese", "日语", "日文"):
        return "ja"
    if v.startswith("ko"):
        return "ko"
    return v


def parse_glossary_blob(blob):
    """Accept a list of pairs, a list of dicts, or a dict of source->target."""
    rows = []

    def add(src, tgt, note=""):
        src = util.clean_text(str(src or ""))
        tgt = util.clean_text(str(tgt or ""))
        if src and tgt:
            rows.append({"source": src, "target": tgt, "status": "locked",
                         "note": note or "supplied by case"})

    if isinstance(blob, str):
        path = blob
        if os.path.isfile(path):
            rows.extend(parse_glossary_file(path))
        return rows
    if isinstance(blob, dict):
        if any(k in blob for k in ("terms", "entries", "glossary", "items")):
            for key in ("terms", "entries", "glossary", "items"):
                if blob.get(key):
                    return parse_glossary_blob(blob[key])
        for src, tgt in blob.items():
            if isinstance(tgt, dict):
                add(src, tgt.get("target") or tgt.get("translation") or tgt.get("tgt"),
                    tgt.get("note") or "")
            else:
                add(src, tgt)
        return rows
    if isinstance(blob, (list, tuple)):
        for item in blob:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                add(item[0], item[1])
            elif isinstance(item, dict):
                add(item.get("source") or item.get("src") or item.get("term") or item.get("en"),
                    item.get("target") or item.get("tgt") or item.get("translation")
                    or item.get("zh"),
                    item.get("note") or "")
            elif isinstance(item, str) and ("\t" in item or "=>" in item or "," in item):
                sep = "\t" if "\t" in item else ("=>" if "=>" in item else ",")
                parts = [p.strip() for p in item.split(sep, 1)]
                if len(parts) == 2:
                    add(parts[0], parts[1])
    return rows


def parse_glossary_file(path):
    """Read a glossary from ``.csv``, ``.tsv`` or ``.json``."""
    rows = []
    if not path or not os.path.isfile(path):
        return rows
    lower = path.lower()
    if lower.endswith(".json"):
        return parse_glossary_blob(util.read_json(path))
    text = util.read_text(path)
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if not lines:
        return rows
    header = [h.strip().lower() for h in re.split(r"[,\t;]", lines[0])]
    has_header = any(h in ("source", "src", "term", "en", "原文", "source term")
                     for h in header)
    start = 1 if has_header else 0
    idx_src = 0
    idx_tgt = 1
    idx_status = None
    idx_note = None
    if has_header:
        for i, h in enumerate(header):
            if h in ("target", "tgt", "translation", "zh", "译文", "target term"):
                idx_tgt = i
            if h in ("status", "state"):
                idx_status = i
            if h in ("note", "notes", "comment", "备注"):
                idx_note = i
    for line in lines[start:]:
        parts = re.split(r"[,\t;]", line)
        if len(parts) <= max(idx_src, idx_tgt):
            continue
        src = parts[idx_src].strip().strip('"')
        tgt = parts[idx_tgt].strip().strip('"')
        if not src or not tgt:
            continue
        status = "locked"
        if idx_status is not None and parts[idx_status].strip():
            status = parts[idx_status].strip().lower()
        note = ""
        if idx_note is not None and idx_note < len(parts):
            note = parts[idx_note].strip()
        rows.append({"source": src, "target": tgt, "status": status, "note": note})
    return rows


# ---------------------------------------------------------------------------
# document backends
# ---------------------------------------------------------------------------


def extract(path, logfile=None, want_ocr=True, ocr_dir=None):
    """Extract one document into the normalised structure."""
    lower = path.lower()
    if lower.endswith(".pdf"):
        doc = extract_pdf(path, logfile=logfile, want_ocr=want_ocr, ocr_dir=ocr_dir)
    elif lower.endswith(".docx"):
        doc = extract_docx(path, logfile=logfile)
    elif lower.endswith(".pptx"):
        doc = extract_pptx(path, logfile=logfile)
    else:
        doc = extract_text_file(path, logfile=logfile)
    doc["source"] = {
        "path": path,
        "name": os.path.basename(path),
        "sha256": util.sha256_file(path),
        "bytes": _size(path),
        "kind": lower.rsplit(".", 1)[-1] if "." in lower else "text",
    }
    return doc


def _size(path):
    try:
        return os.path.getsize(path)
    except Exception:
        return None


def extract_pdf(path, logfile=None, want_ocr=True, ocr_dir=None):
    notes = []
    try:
        import pdfkit  # bundled, standard library only
        from pdfkit.layout import analyze_document
    except Exception as exc:  # pragma: no cover - the engine ships with the skill
        return _empty_doc(notes=["bundled pdf engine unavailable: %s" % exc])

    try:
        doc = pdfkit.load(path)
    except Exception as exc:
        return _empty_doc(notes=["could not open PDF: %s: %s" % (type(exc).__name__, exc)])

    for note in getattr(doc, "notes", []) or []:
        notes.append(note)
    try:
        struct = analyze_document(doc, tables_enabled=True)
    except Exception as exc:
        try:
            doc = pdfkit.load(path)
            struct = analyze_document(doc, tables_enabled=False)
            notes.append("layout analysis failed (%s); rebuilt without tables" % exc)
        except Exception as exc2:
            return _empty_doc(notes=notes + ["layout analysis failed: %s" % exc2])

    pages = struct.get("pages") or []
    blocks = []
    for pdata in pages:
        for blk in pdata.get("blocks") or []:
            blocks.append(blk)

    # pages with no usable text layer: report, and try OCR when it is present
    thin = [p.get("page") for p in pages
            if not (p.get("text_layer") and (p.get("stats") or {}).get("chars", 0) >= 40)]
    if thin:
        ocr_note = _try_ocr(path, thin, ocr_dir, notes)
        if ocr_note:
            notes.append(ocr_note)

    front = dict(struct.get("front_matter") or {})
    abs_id = front.get("abstract_block_id")
    if abs_id:
        for blk in blocks:
            if blk.get("id") == abs_id:
                front["abstract_page"] = blk.get("page")
                front["title_bbox"] = None
                break
    front["title"] = util.clean_text(front.get("title") or "") or None
    front["abstract"] = util.clean_text(front.get("abstract") or "") or None

    return {
        "kind": "pdf",
        "pages": struct.get("page_count") or len(pages),
        "page_sizes": {p.get("page"): p.get("size") for p in pages if p.get("page")},
        "front_matter": front,
        "blocks": blocks,
        "tables": struct.get("tables") or [],
        "formulas": struct.get("formulas") or [],
        "references": struct.get("references") or [],
        "quality": struct.get("quality") or {},
        "pages_without_text": thin,
        "notes": notes,
        "text": "\n\n".join(util.clean_text(b.get("text")) for b in blocks if b.get("text")),
    }


def _try_ocr(path, page_numbers, ocr_dir, notes):
    try:
        from pdfkit import ocr as ocr_mod
    except Exception:
        return "no text layer on page(s) %s; OCR module missing" % _short_pages(page_numbers)
    try:
        caps = ocr_mod.detect()
    except Exception as exc:
        return "OCR probe failed: %s" % exc
    if not getattr(caps, "available", False):
        detail = "; ".join(getattr(caps, "notes", []) or [])
        return ("no text layer on page(s) %s; OCR unavailable (%s). The page is "
                "reported as unreadable instead of guessed."
                % (_short_pages(page_numbers), detail or "no engine"))
    # OCR exists but needs a rasteriser; leave the record honest rather than
    # spending the case budget on a scan we cannot verify.
    return ("no text layer on page(s) %s; OCR engine %s present. Re-run with a "
            "rasteriser (PyMuPDF/poppler) to recover them; text quality would be "
            "recorded as uncertain."
            % (_short_pages(page_numbers), getattr(caps, "engine", "unknown")))


def _short_pages(nums, limit=12):
    nums = list(nums or [])
    head = ", ".join(str(n) for n in nums[:limit])
    return head + ("" if len(nums) <= limit else ", ...")


def _empty_doc(notes=None):
    return {
        "kind": "unknown", "pages": 0,
        "front_matter": {"title": None, "authors": [], "abstract": None, "keywords": []},
        "blocks": [], "tables": [], "formulas": [], "references": [],
        "quality": {}, "pages_without_text": [], "notes": list(notes or []), "text": "",
    }


def extract_docx(path, logfile=None):
    notes = []
    blocks = []
    tables_out = []
    try:
        import docx  # python-docx, optional
        document = docx.Document(path)
        for para in document.paragraphs:
            text = util.clean_text(para.text or "")
            if not text:
                continue
            style = (getattr(para.style, "name", "") or "").lower()
            kind = "heading" if ("heading" in style or "标题" in style or style.startswith("title")) else "paragraph"
            level = 1
            m = re.search(r"(\d+)", style)
            if m:
                level = util.clamp(int(m.group(1)), 1, 6)
            blocks.append({"id": "d%d" % (len(blocks) + 1), "page": None,
                           "order": len(blocks), "kind": kind, "level": level,
                           "text": text, "lines": 1, "bbox": None, "column": 0})
        for t_i, table in enumerate(document.tables, 1):
            rows = []
            for row in table.rows:
                rows.append([util.one_line(c.text or "") for c in row.cells])
            if not rows:
                continue
            tables_out.append({
                "id": "t%d" % t_i, "page": None, "bbox": None,
                "n_rows": len(rows) - 1, "n_cols": max(len(r) for r in rows),
                "header": rows[0], "rows": rows[1:], "method": "python-docx",
                "cells": rows,
            })
    except ImportError:
        notes.append("python-docx not installed; used the stdlib OOXML reader")
        blocks, tables_out = _docx_stdlib(path, notes)
    except Exception as exc:
        notes.append("python-docx failed (%s: %s); used the stdlib reader" % (type(exc).__name__, exc))
        blocks, tables_out = _docx_stdlib(path, notes)

    for i, b in enumerate(blocks):
        b["order"] = i
        b["id"] = "d%d" % (i + 1)
    return _from_blocks("docx", blocks, tables_out, notes)


def _docx_stdlib(path, notes):
    blocks = []
    tables = []
    try:
        with zipfile.ZipFile(path) as zf:
            xml = zf.read("word/document.xml").decode("utf-8", "replace")
    except Exception as exc:
        notes.append("cannot read word/document.xml: %s" % exc)
        return blocks, tables
    # paragraphs keep their order; tables are captured but not interleaved
    for m in re.finditer(r"<w:p\b.*?</w:p>|<w:tbl\b.*?</w:tbl>", xml, re.S):
        chunk = m.group(0)
        if chunk.startswith("<w:tbl"):
            rows = []
            for row_m in re.finditer(r"<w:tr\b.*?</w:tr>", chunk, re.S):
                cells = [util.one_line(_xml_text(c)) for c in
                         re.findall(r"<w:tc\b.*?</w:tc>", row_m.group(0), re.S)]
                if cells:
                    rows.append(cells)
            if rows:
                tables.append({"id": "t%d" % (len(tables) + 1), "page": None, "bbox": None,
                               "n_rows": len(rows) - 1, "n_cols": max(len(r) for r in rows),
                               "header": rows[0], "rows": rows[1:],
                               "method": "stdlib-ooxml", "cells": rows})
            continue
        text = util.one_line(_xml_text(chunk))
        if not text:
            continue
        style_m = re.search(r'<w:pStyle w:val="([^"]+)"', chunk)
        style = (style_m.group(1) if style_m else "").lower()
        kind = "heading" if ("heading" in style or "标题" in style) else "paragraph"
        level = 1
        m2 = re.search(r"(\d)", style)
        if m2:
            level = util.clamp(int(m2.group(1)), 1, 6)
        blocks.append({"id": "d%d" % (len(blocks) + 1), "page": None, "order": len(blocks),
                       "kind": kind, "level": level, "text": text, "lines": 1,
                       "bbox": None, "column": 0})
    return blocks, tables


def _xml_text(chunk):
    chunk = re.sub(r"<w:tab\b[^>]*/>", " ", chunk)
    chunk = re.sub(r"<w:br\b[^>]*/>", " ", chunk)
    parts = re.findall(r"<w:t\b[^>]*>(.*?)</w:t>", chunk, re.S)
    text = "".join(parts)
    text = (text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
                .replace("&quot;", '"').replace("&apos;", "'"))
    return text


def extract_pptx(path, logfile=None):
    notes = []
    blocks = []
    try:
        from pptx import Presentation
        prs = Presentation(path)
        for s_i, slide in enumerate(prs.slides, 1):
            for shape in slide.shapes:
                if not getattr(shape, "has_text_frame", False):
                    continue
                for para in shape.text_frame.paragraphs:
                    text = util.clean_text("".join(r.text for r in para.runs))
                    if not text:
                        continue
                    blocks.append({"id": "s%d_%d" % (s_i, len(blocks) + 1), "page": s_i,
                                   "order": len(blocks), "kind": "paragraph", "level": 0,
                                   "text": text, "lines": 1, "bbox": None, "column": 0})
    except ImportError:
        notes.append("python-pptx not installed; used the stdlib OOXML reader")
        blocks = _pptx_stdlib(path, notes)
    except Exception as exc:
        notes.append("python-pptx failed (%s: %s); used the stdlib reader" % (type(exc).__name__, exc))
        blocks = _pptx_stdlib(path, notes)
    return _from_blocks("pptx", blocks, [], notes)


def _pptx_stdlib(path, notes):
    blocks = []
    try:
        with zipfile.ZipFile(path) as zf:
            names = sorted(n for n in zf.namelist()
                           if re.match(r"ppt/slides/slide\d+\.xml$", n))
            for name in names:
                idx = int(re.search(r"(\d+)", os.path.basename(name)).group(1))
                xml = zf.read(name).decode("utf-8", "replace")
                for m in re.finditer(r"<a:p\b.*?</a:p>", xml, re.S):
                    text = util.clean_text(_xml_text(m.group(0)))
                    if text:
                        blocks.append({"id": "s%d_%d" % (idx, len(blocks) + 1), "page": idx,
                                       "order": len(blocks), "kind": "paragraph",
                                       "level": 0, "text": text, "lines": 1,
                                       "bbox": None, "column": 0})
    except Exception as exc:
        notes.append("cannot read pptx: %s" % exc)
    return blocks


def extract_text_file(path, logfile=None):
    notes = ["plain-text input: paragraph boundaries come from blank lines"]
    text = util.read_text(path)
    blocks = _paragraphs_from_text(text)
    doc = _from_blocks("text", blocks, [], notes)
    # a text file has no page map: report paragraph anchors instead of inventing pages
    return doc


def _paragraphs_from_text(text):
    blocks = []
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    buf = []
    in_code = False
    for line in lines:
        if line.strip().startswith("```"):
            in_code = not in_code
            buf.append(line)
            continue
        if in_code:
            buf.append(line)
            continue
        heading = re.match(r"^(#{1,6})\s+(.*)$", line)
        if heading:
            _flush(buf, blocks, "paragraph")
            blocks.append({"id": "t%d" % (len(blocks) + 1), "page": None,
                           "order": len(blocks), "kind": "heading",
                           "level": len(heading.group(1)),
                           "text": util.clean_text(heading.group(2)),
                           "lines": 1, "bbox": None, "column": 0})
            continue
        if not line.strip():
            _flush(buf, blocks, "paragraph")
            continue
        buf.append(line)
    _flush(buf, blocks, "paragraph")
    return blocks


def _flush(buf, blocks, kind):
    if not buf:
        return
    raw = "\n".join(buf)
    # In Markdown/plain text a paragraph is blank-line separated and its lines are
    # soft-wrapped, so they join with a space. Code fences keep their newlines.
    if not raw.lstrip().startswith("```"):
        raw = re.sub(r"[ \t]*\n[ \t]*", " ", raw)
    text = util.clean_text(raw)
    buf.clear()
    if text:
        blocks.append({"id": "t%d" % (len(blocks) + 1), "page": None,
                       "order": len(blocks), "kind": kind, "level": 0,
                       "text": text, "lines": text.count("\n") + 1,
                       "bbox": None, "column": 0})


def _from_blocks(kind, blocks, tables, notes):
    front = {"title": None, "authors": [], "abstract": None, "keywords": []}
    headings = [b for b in blocks if b.get("kind") == "heading"]
    if blocks:
        first = blocks[0]
        if first.get("kind") == "heading":
            front["title"] = util.clean_text(first["text"])
        elif kind == "text":
            # Markdown/plain text: the title is the H1, not whatever paragraph
            # happens to come first (a notice line is not a title).
            h1 = next((b for b in headings if (b.get("level") or 1) == 1), None)
            front["title"] = util.clean_text(h1["text"]) if h1 else None
        else:
            front["title"] = util.truncate(util.clean_text(first.get("text") or ""), 200) or None
    for h in headings:
        if re.match(r"^(abstract|摘要)\b", (h.get("text") or "").strip(), re.I):
            idx = blocks.index(h)
            for b in blocks[idx + 1:]:
                if b.get("kind") == "heading":
                    break
                front["abstract"] = ((front["abstract"] or "") + " " + util.clean_text(b["text"])).strip()
            break
    return {
        "kind": kind,
        "pages": max([b.get("page") or 0 for b in blocks] + [0]) or None,
        "front_matter": front,
        "blocks": blocks,
        "tables": tables,
        "formulas": [],
        "references": [],
        "quality": {},
        "pages_without_text": [],
        "notes": notes,
        "text": "\n\n".join(util.clean_text(b.get("text")) for b in blocks),
    }

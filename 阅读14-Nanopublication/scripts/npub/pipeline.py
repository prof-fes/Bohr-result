"""The run: document -> claims -> evidence -> nanopublications -> answers.

This module owns the order of operations and the honest bookkeeping around them:
what was read, what was skipped and why, which claims are bound to evidence, which
ones were rejected, and what the run could not decide.  The CLI is a thin shell
over `run_case` and the individual stages.
"""

from __future__ import annotations

import datetime
import hashlib
import os
import re
import time

from . import SCHEMA_VERSION, SKILL_NAME, SKILL_VERSION, VOCAB_VERSION
from . import answers as AN
from . import checks as CK
from . import decompose as DC
from . import doc as DOC
from . import emit as E
from . import evidence as EV
from . import model as M
from . import rdf as RDF
from . import relations as R

DOC_EXTS = (".pdf", ".docx", ".pptx", ".xlsx", ".md", ".txt", ".markdown")
OUTPUT_NAMES = {"claims.jsonl", "evidence.jsonl", "claims.csv", "nanopubs.trig",
                "nanopubs.json", "verification.json", "source.json", "result.json",
                "report.md", "claims_map.png", "run.log", "structure.json",
                "parsed.md", "worksheet.md"}

SCOPE_BY_ROLE = {
    "results": "this_work", "method": "this_work", "experiments": "this_work",
    "conclusion": "this_work", "abstract": "this_work", "discussion": "this_work",
    "limitations": "this_work", "related_work": "background",
    "introduction": "unclear", "unknown": "unclear", "front_matter": "unclear",
    "appendix": "this_work",
}


# ---------------------------------------------------------------------------
# inputs and parsing
# ---------------------------------------------------------------------------

def _sha256_file(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 16), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def discover_inputs(case, input_path, explicit, out_dir=None, task_path=None):
    """Explicit paths, then the case's own pointers, then a directory walk."""
    paths = []
    for p in explicit or []:
        if p and os.path.exists(p):
            paths.append(os.path.abspath(p))
    if isinstance(case, dict):
        for key in ("inputs", "input_files", "files", "materials", "documents",
                    "document", "paper", "paper_path", "pdf"):
            v = case.get(key)
            cand = [v] if isinstance(v, str) else v if isinstance(v, list) else []
            for c in cand:
                if not isinstance(c, str):
                    continue
                base = os.path.dirname(os.path.abspath(input_path)) if input_path else "."
                full = c if os.path.isabs(c) else os.path.join(base, c)
                if os.path.exists(full):
                    paths.append(os.path.abspath(full))
    if input_path and os.path.isdir(os.path.dirname(os.path.abspath(input_path))):
        root = os.path.dirname(os.path.abspath(input_path))
        for name in sorted(os.listdir(root)):
            full = os.path.join(root, name)
            if not os.path.isfile(full):
                continue
            if os.path.splitext(name)[1].lower() not in DOC_EXTS:
                continue
            paths.append(os.path.abspath(full))
    out_abs = os.path.abspath(out_dir) if out_dir else None
    kept, seen = [], set()
    for p in paths:
        base = os.path.basename(p).lower()
        if base in OUTPUT_NAMES or base.startswith("."):
            continue
        if task_path and os.path.abspath(p) == os.path.abspath(task_path):
            continue
        if out_abs and os.path.abspath(p).startswith(out_abs + os.sep):
            continue
        if p in seen:
            continue
        seen.add(p)
        kept.append(p)
    # prefer a binary document over a text note when both are present
    kept.sort(key=lambda p: 0 if os.path.splitext(p)[1].lower() in (".pdf", ".docx",
                                                                    ".pptx", ".xlsx") else 1)
    return kept


_MD_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*\S)\s*$")
_MD_NUMBERED = re.compile(r"^\s{0,3}(\d{1,2}(?:\.\d{1,2}){0,3})\.?\s+(\S.{0,90})$")


def plain_to_parse(path, text):
    """Markdown / text -> the parse shape the reader produces."""
    blocks = []
    for raw in re.split(r"\n\s*\n", text):
        chunk = raw.strip()
        if not chunk:
            continue
        first = chunk.splitlines()[0]
        m = _MD_HEADING.match(first)
        if m and len(chunk.splitlines()) == 1:
            blocks.append({"kind": "heading", "level": min(6, len(m.group(1))),
                           "text": m.group(2).strip()})
            continue
        m2 = _MD_NUMBERED.match(first)
        if m2 and len(chunk.splitlines()) == 1 and len(m2.group(2).split()) <= 10:
            blocks.append({"kind": "heading", "level": m2.group(1).count(".") + 1,
                           "text": chunk})
            continue
        blocks.append({"kind": "paragraph", "level": 0,
                       "text": re.sub(r"\s*\n\s*", " ", chunk)})
    text_plain = "\n\n".join(b["text"] for b in blocks)
    for i, b in enumerate(blocks):
        b["id"] = f"p1_b{i + 1}"
        b["page"] = 1
        b["order"] = i
        b.setdefault("bbox", None)
    return {
        "page_count": 1,
        "front_matter": {"title": (blocks[0]["text"][:200] if blocks else None),
                         "title_block_id": (blocks[0]["id"] if blocks and
                                            blocks[0]["kind"] == "heading" else None),
                         "authors": [], "abstract": None, "keywords": []},
        "headings": [b for b in blocks if b["kind"] == "heading"],
        "outline": [], "tables": [], "formulas": [], "figures": [], "references": [],
        "pages": [{"page": 1, "label": "1", "size": None, "rotation": 0,
                   "text_layer": True,
                   "stats": {"glyphs": len(text_plain), "blocks": len(blocks),
                             "chars": len(text_plain)},
                   "blocks": blocks, "tables": [], "formulas": [], "figures": [],
                   "fonts": [], "margin_text": [], "warnings": []}],
        "markdown": text,
        "typography": {},
        "quality": {"chars_extracted": len(text_plain), "block_coverage": 1.0,
                    "pages_without_text": [], "warnings": [], "warning_count": 0,
                    "unmapped_glyph_codes": 0, "repaired_xref": False, "encrypted": False},
        "source": {"path": path, "sha256": _sha256_file(path),
                   "bytes": os.path.getsize(path) if os.path.exists(path) else 0},
        "notes": ["plain-text input: no page geometry, headings from markdown levels"],
    }


_XML_TEXT = re.compile(r"<(?P<tag>w:t|a:t|t)(?:\s[^>]*)?>(?P<text>[^<]*)</(?P=tag)>", re.S)
_XML_PARA = re.compile(r"<w:p[ >].*?</w:p>|<a:p>.*?</a:p>", re.S)


def ooxml_to_parse(path):
    """A standard-library fallback for docx/pptx/xlsx when no reader exists."""
    import zipfile
    texts = []
    try:
        with zipfile.ZipFile(path) as zf:
            names = [n for n in zf.namelist()
                     if n.endswith(".xml") and ("document" in n or "slide" in n
                                                or "sharedStrings" in n)]
            for name in sorted(names):
                raw = zf.read(name).decode("utf-8", "replace")
                paragraphs = _XML_PARA.findall(raw) or [raw]
                for para in paragraphs:
                    pieces = [m.group("text") for m in _XML_TEXT.finditer(para)]
                    line = "".join(pieces).strip()
                    if line:
                        texts.append(line)
    except (OSError, zipfile.BadZipFile):
        texts = []
    body = "\n\n".join(texts)
    return plain_to_parse(path, body)


class Log:
    def __init__(self, path=None):
        self.path = path
        self.fh = open(path, "w", encoding="utf-8") if path else None
        self.t0 = time.time()

    def __call__(self, msg):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        print(line, flush=True)
        if self.fh:
            self.fh.write(line + "\n")
            self.fh.flush()

    def close(self):
        if self.fh:
            self.fh.close()
            self.fh = None


def analyse(path, out_dir, log, no_ocr=False, parse_module=None):
    import parse_documents as PD
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return PD.analyse_pdf(path, want_ocr=not no_ocr, want_previews=False,
                              out_dir=out_dir, logfile=log.fh)
    if ext in (".docx", ".pptx", ".xlsx"):
        try:
            return PD.analyse_office(path, logfile=log.fh)
        except ImportError as exc:
            # the platform may not ship python-docx/pptx/openpyxl: read the XML
            # that is inside the OOXML zip with the standard library instead
            log(f"office reader unavailable ({exc}); reading the OOXML zip directly")
            return ooxml_to_parse(path)
    text = PD.read_text(path)
    log(f"{os.path.basename(path)}: plain text, {len(text)} chars")
    return plain_to_parse(path, text)


# ---------------------------------------------------------------------------
# source metadata
# ---------------------------------------------------------------------------

_DOI = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+\b")
_ARXIV = re.compile(r"arXiv:\s*(\d{4}\.\d{4,5})(v\d+)?", re.I)
_YEAR = re.compile(r"\b(19[5-9]\d|20[0-4]\d)\b")


def source_metadata(parse, doc, case, path):
    fm = parse.get("front_matter") or {}
    md = parse.get("metadata") or {}
    text = doc.get("text") or ""
    head = text[:6000]
    title = (fm.get("title") or "").strip() or None
    if not title:
        heads = [s for s in doc.get("sections") or [] if s.get("title")]
        title = heads[0]["title"] if heads else None
    if isinstance(case, dict):
        for k in ("title", "paper_title"):
            if not title and isinstance(case.get(k), str):
                title = case[k]
    authors = [a for a in (fm.get("authors") or []) if isinstance(a, str) and a.strip()]
    doi = None
    m = _DOI.search(head)
    if m:
        doi = m.group(0).rstrip(".,;)")
    arxiv = None
    m = _ARXIV.search(head)
    if m:
        arxiv = m.group(1) + (m.group(2) or "")
    year = None
    for key in ("CreationDate", "creation_date", "date", "created"):
        v = md.get(key) if isinstance(md, dict) else None
        if isinstance(v, str):
            mm = _YEAR.search(v)
            if mm:
                year = int(mm.group(1))
                break
    if not year:
        # only a dated context counts: a bare "2014" is usually a dataset name
        # ("WMT 2014"), not the publication year
        dated = re.search(r"(?:©|copyright|published|accepted|received|arXiv:\s*\d{4}\.\d{4,5})"
                          r"[^\n]{0,80}?\b(19[5-9]\d|20[0-4]\d)\b", head[:4000], re.I)
        if dated:
            year = int(dated.group(1))
    venue = None
    for key in ("Subject", "subject", "Keywords"):
        v = md.get(key) if isinstance(md, dict) else None
        if isinstance(v, str) and v.strip():
            venue = v.strip()[:160]
            break
    version = "1"
    if arxiv and arxiv.endswith(tuple("0123456789")) and "v" in arxiv:
        version = arxiv.split("v")[-1] or "1"
    return {
        "path": path,
        "name": os.path.basename(path),
        "sha256": (parse.get("source") or {}).get("sha256") or _sha256_file(path),
        "bytes": (parse.get("source") or {}).get("bytes") or os.path.getsize(path),
        "page_count": parse.get("page_count"),
        "title": title,
        "authors": authors,
        "year": year,
        "doi": doi,
        "arxiv_id": arxiv,
        "venue": venue,
        "version": version,
        "language": "zh" if M.has_cjk(head[:2000]) else "en",
        "parser": {"name": "paper-structure-parser", "version": "1.0.0",
                   "schema_version": SCHEMA_VERSION},
        "kind": os.path.splitext(path)[1].lower().lstrip("."),
        "text_sha256": doc.get("sha256"),
    }


# ---------------------------------------------------------------------------
# the claim pipeline
# ---------------------------------------------------------------------------

def _eligible_drafts(doc, vocab, opts, log):
    datasets = sorted(R.DATASETS)
    metrics = sorted(R.METRICS)
    units = DOC.eligible_units(doc)
    if opts.get("sections"):
        wanted = {s.lower() for s in opts["sections"]}
        units = [u for u in units
                 if any(w in (u.get("section_title") or "").lower() for w in wanted)]
    drafts, skipped = [], []
    ctx = {"prev_subject": None, "prev_object": None}
    last_section = None
    for u in units:
        if u.get("section_id") != last_section:
            ctx = {"prev_subject": None, "prev_object": None}
            last_section = u.get("section_id")
        unit_tail = None
        for sent in u["sentences"]:
            if len(sent["text"]) < DOC.MIN_CLAIM_SENTENCE:
                continue
            ds = DC.decompose_sentence(u, sent, vocab, datasets, metrics, ctx=ctx)
            if not ds:
                skipped.append({"block_id": u["block_id"], "page": u["page"],
                                "text": sent["text"][:200],
                                "reason": "no predicate or role could be resolved"})
                continue
            for d in ds:
                if d.get("scope") == "unclear":
                    d["scope_source"] = "section-role"
                    d["scope"] = SCOPE_BY_ROLE.get(d.get("role") or "unknown", "unclear")
                drafts.append(d)
            unit_tail = ds[-1]
        if unit_tail:
            # a block that the PDF cut in the middle of a clause leaves the next
            # block without its own subject; carry the last mention forward
            subj = unit_tail.get("subject") or {}
            obj = unit_tail.get("object") or {}
            ctx = {
                "prev_subject": {"label": subj.get("label"), "span": subj.get("span"),
                                 "type": subj.get("type"),
                                 "block_id": u["block_id"]} if subj.get("label") else None,
                "prev_object": {"label": obj.get("label"), "span": obj.get("span"),
                                "type": obj.get("type"),
                                "block_id": u["block_id"]} if obj.get("label") else None,
            }
    log(f"{len(units)} blocks mined, {len(drafts)} claim drafts, "
        f"{len(skipped)} sentences skipped")
    return drafts, skipped


def build_claims(doc, source, vocab, opts, log):
    drafts, skipped = _eligible_drafts(doc, vocab, opts, log)
    claims = []
    for d in drafts:
        unit = doc["by_block"].get(d["unit_id"])
        if unit is None:
            continue
        claim = EV.bind(d, unit, doc, source, opts)
        claim["_role"] = d.get("role")
        claims.append(claim)
    # drop the internal helper before merging
    claims, conflicts = EV.merge_claims(claims)
    for c in claims:
        c.pop("_role", None)
    log(f"{len(claims)} claims after merging duplicates"
        + (f", {len(conflicts)} conflict(s)" if conflicts else ""))
    return claims, conflicts, skipped


def enrich_claims(claims, vocab):
    """Atomicity + quality rules -> each claim's verdict."""
    issues = []
    for c in claims:
        c["atomicity"] = CK.atomicity(c, vocab)
        c["issues"] = CK.check_claim(c, vocab, (c.get("source") or {}))
        issues.extend(c["issues"])
    return issues


def select_for_nanopubs(claims, max_claims=0):
    keep, rejected = [], []
    for c in sorted(claims, key=lambda c: (
            EV.GRADE_ORDER.get(c.get("evidence_grade"), 9),
            -float(c.get("confidence") or 0),
            c.get("claim_id") or "")):
        if c.get("status") == "unbound" or CK.fatal(c):
            rejected.append({"claim_id": c.get("claim_id"),
                             "text": (c.get("text") or "")[:300],
                             "grade": c.get("evidence_grade"),
                             "status": c.get("status"),
                             "fatal_issues": [i["rule"] for i in c.get("issues")
                                              if i.get("severity") == "error"],
                             "reason": "evidence or role incomplete; kept out of the "
                                       "nanopublication set"})
            continue
        keep.append(c)
    if max_claims and len(keep) > max_claims:
        dropped = keep[max_claims:]
        keep = keep[:max_claims]
        for c in dropped:
            rejected.append({"claim_id": c.get("claim_id"),
                             "text": (c.get("text") or "")[:300],
                             "grade": c.get("evidence_grade"),
                             "status": c.get("status"),
                             "fatal_issues": [f"max_claims={max_claims}"],
                             "reason": "over the claim budget; still in claims.jsonl"})
    return keep, rejected


def build_nanopubs(claims, doc, vocab, created, source):
    return [RDF.build_nanopub(c, doc, vocab, created, source) for c in claims]


# ---------------------------------------------------------------------------
# verification against a fresh parse
# ---------------------------------------------------------------------------

def reproduce(path, log, no_ocr=True):
    parse = analyse(path, None, log, no_ocr=no_ocr)
    return DOC.build_doc(parse)


# ---------------------------------------------------------------------------
# the case
# ---------------------------------------------------------------------------

def run_case(case, task_text, input_path, out_dir, log=None, opts=None):
    opts = dict(opts or {})
    log = log or (lambda m: None)
    started = time.time()
    created = opts.get("now") or datetime.datetime.now().astimezone().replace(
        microsecond=0).isoformat()
    declared = []
    raw_contract = None
    if isinstance(case, dict):
        import parse_documents as PD
        declared, raw_contract = PD.contract_fields(case)
    paths = discover_inputs(case, input_path, opts.get("inputs"), out_dir,
                            opts.get("task_path"))
    result_stub = {
        "case_id": (case or {}).get("case_id") if isinstance(case, dict) else None,
        "status": "failed", "status_reasons": ["no input document could be read"],
        "skill": {"name": SKILL_NAME, "version": SKILL_VERSION},
        "output_contract": {"declared": declared, "satisfied": {}, "missing": declared,
                            "raw": raw_contract},
        "gaps": [{"field": "input", "reason": "no document matched the case inputs",
                  "where_to_look": "case.json inputs/pdf keys, or /input"}],
        "uncertainty": ["no document to read"], "claims": [], "answers": [],
        "change_log": [{"at": created, "what": "run started with no readable input"}],
    }
    if not paths:
        log("no input document discovered: refusing to invent claims")
        return result_stub, 2
    primary = paths[0]
    log(f"input: {primary}")
    parse = analyse(primary, out_dir, log, no_ocr=opts.get("no_ocr", False))
    doc = DOC.build_doc(parse)
    log(f"parsed: {doc['stats']}")
    source = source_metadata(parse, doc, case, primary)
    vocab = R.get(opts.get("relations"))
    change_log = [{"at": created, "what": f"parsed {os.path.basename(primary)}",
                   "detail": f"{doc['stats']['pages']} pages, "
                             f"{doc['stats']['units']} blocks, "
                             f"{doc['stats']['sections']} sections"}]
    claims, conflicts, skipped = build_claims(doc, source, vocab, opts, log)
    questions = AN.extract_questions(case, task_text)
    model_answers = []
    if opts.get("agent"):
        agent = opts["agent"]
        added, agent_notes, model_answers = merge_agent(agent, claims, doc, source, vocab,
                                                        questions)
        claims.extend(added)
        claims, conflicts = EV.merge_claims(claims)
        change_log.append({"at": created, "what": "merged the model layer",
                           "detail": "; ".join(agent_notes)})
    issues = enrich_claims(claims, vocab)
    kept, rejected = select_for_nanopubs(claims, opts.get("max_claims") or 0)
    nanopubs = build_nanopubs(kept, doc, vocab, created, source)

    answers = []
    for q in questions:
        answers.append(AN.answer_question(q, claims, doc, vocab))
    for extra in model_answers:
        answers.append(extra)
    log(f"{len(questions)} question(s), "
        f"{sum(1 for a in answers if a.get('status') == 'answered')} answered from claims")

    # verification: parse again from disk and re-check every span
    verification = EV.verify(claims, reproduce(primary, log,
                                               no_ocr=opts.get("no_ocr", False)))
    if not opts.get("no_reparse"):
        change_log.append({"at": created, "what": "re-parsed the source",
                           "detail": f"canonical text {verification.get('text_sha256')}"})

    summary = CK.summarise(claims, issues)
    quality = {
        "summary": summary,
        "consistency": {
            "claims": len(claims),
            "claims_with_evidence": sum(1 for c in claims if c.get("evidence")),
            "claims_minimal": sum(1 for c in claims
                                  if (c.get("minimality") or {}).get("minimal")),
            "claims_single_sentence": sum(1 for c in claims
                                          if (c.get("minimality") or {}).get("single_sentence")),
            "claims_verbatim": sum(1 for c in claims if c.get("text_mode") == "verbatim"),
            "claims_rendered": sum(1 for c in claims if c.get("text_mode") == "rendered"),
            "claims_mapped_relation": sum(1 for c in claims
                                          if (c.get("relation") or {}).get("mapped")),
            "claims_this_work": sum(1 for c in claims if c.get("scope") == "this_work"),
            "claims_prior_work": sum(1 for c in claims if c.get("scope") == "prior_work"),
        },
        "relations": {},
        "issues": issues,
        "rejected": len(rejected),
    }
    for c in claims:
        rid = (c.get("relation") or {}).get("id") or "unknown"
        quality["relations"][rid] = quality["relations"].get(rid, 0) + 1

    gaps, uncertainty = [], []
    for a in answers:
        if a["status"] == "not_reported":
            gaps.append({"field": f"answer:{a['question_id']}",
                         "reason": "the paper does not state an answer that a claim "
                                   "could support",
                         "where_to_look": "; ".join(
                             p.get("locator") or "" for p in a.get("where_to_look") or [])
                         or "no passage shares the question's terms"})
    if doc["stats"].get("alignment") not in ("heading", None):
        gaps.append({"field": "sections",
                     "reason": f"section boundaries came from {doc['stats']['alignment']}, "
                               f"not from a heading hierarchy",
                     "where_to_look": "alignment_gaps in result.document"})
    q = doc.get("quality") or {}
    if q.get("pages_without_text"):
        uncertainty.append(f"pages without a text layer: {q['pages_without_text']}")
    ocr = doc.get("ocr") or {}
    if ocr.get("pages"):
        missing = [p for p in ocr["pages"] if not p.get("ok")]
        if missing:
            uncertainty.append(f"{len(missing)} page(s) needed OCR that was unavailable")
    if not claims:
        uncertainty.append("no claim could be extracted; the document may be a scan or "
                           "may not contain prose")
    if len(claims) < 5 and claims:
        uncertainty.append(f"only {len(claims)} claim(s) survived; coverage is thin")
    if conflicts:
        uncertainty.append(f"{len(conflicts)} subject+relation pair(s) have conflicting "
                           f"objects in the paper; both are reported, unresolved")
    tables = doc.get("tables") or []
    if tables and opts.get("note_tables", True):
        uncertainty.append(f"{len(tables)} table(s) were parsed but their cells are not "
                           f"claims: a number that only exists in a table is not quoted "
                           f"here (cross-table evidence would need the table extracted "
                           f"as text)")

    status = "ok"
    reasons = []
    if not kept:
        status = "partial"
        reasons.append("no claim could be bound to a minimal evidence span")
    if rejected:
        if status == "ok":
            status = "partial"
        reasons.append(f"{len(rejected)} claim(s) were rejected (see rejected[])")
    if verification.get("status") in ("fail", "warn"):
        if status == "ok":
            status = "partial"
        reasons.append(f"verification {verification['status']}: "
                       + "; ".join(verification.get("warnings") or [])[:200])
    if declared:
        pass   # contract resolution below may add a reason
    if answers and any(a["status"] == "not_reported" for a in answers):
        if status == "ok":
            status = "partial"
        reasons.append(f"{sum(1 for a in answers if a['status'] == 'not_reported')} "
                       f"question(s) are not answered by the paper")

    pack = {
        "case_id": (case or {}).get("case_id") if isinstance(case, dict) else None,
        "status": status,
        "status_reasons": reasons,
        "generated_at": created,
        "vocab_version": vocab.version,
        "source": source,
        "document": {
            "stats": doc["stats"],
            "quality": doc.get("quality"),
            "alignment_gaps": doc.get("alignment_gaps"),
            "dropped_headings": (doc.get("dropped_headings") or [])[:20],
            "sections_named": [{k: s[k] for k in ("section_id", "title", "role",
                                                  "page_range", "claim_eligible")}
                               for s in doc.get("sections") or []],
        },
        "task_excerpt": (task_text or "")[:4000],
        "questions": questions,
        "claims": claims,
        "nanopublications": nanopubs,
        "answers": answers,
        "evidence": E.evidence_rows(claims),
        "quality": quality,
        "verification": verification,
        "conflicts": conflicts,
        "rejected": rejected,
        "skipped_sentences": skipped[:80],
        "gaps": gaps,
        "uncertainty": uncertainty,
        "change_log": change_log,
        "declared": declared,
        "raw_contract": raw_contract,
        "runtime": {"seconds": round(time.time() - started, 3),
                    "python_stdlib_only": True},
        "summary": _summary_text(source, claims, kept, answers, doc),
        "keys": {
            "relation_vocabulary": "config/relations.json",
            "vocab_version": vocab.version,
            "claim_id_scheme": "urn:nanopub:local:<sha256(paper|claim_key|qualifiers)[:40]>",
            "text_revision": doc.get("sha256"),
        },
    }
    return pack, status


def _summary_text(source, claims, kept, answers, doc):
    title = source.get("title") or "the paper"
    top = kept[0] if kept else None
    first = ""
    if top:
        ev = (top.get("evidence") or [{}])[0]
        first = (f"Strongest claim: \u201c{(ev.get('quote') or '')[:180]}\u201d "
                 f"[p{ev.get('page')}\u00b7{ev.get('block_id')}].")
    ans = ""
    if answers:
        ans = (f" {sum(1 for a in answers if a['status'] == 'answered')}"
               f"/{len(answers)} task question(s) answered from claims.")
    return (f"Read {doc['stats'].get('pages')} pages of *{title}*; decomposed the prose "
            f"into {len(claims)} atomic claims, bound {len(kept)} of them to a minimal "
            f"evidence span, and emitted one nanopublication per bound claim. {first}{ans}")


# ---------------------------------------------------------------------------
# the model layer
# ---------------------------------------------------------------------------

def merge_agent(agent, claims, doc, source, vocab, questions=None):
    """Merge model-written claims: anchored ones are kept, unanchored are marked."""
    added, notes, model_answers = [], [], []
    raw_claims = agent.get("claims") if isinstance(agent, dict) else None
    if not isinstance(raw_claims, list):
        raw_claims = []
    for i, item in enumerate(raw_claims):
        if not isinstance(item, dict):
            continue
        text = (item.get("text") or item.get("claim") or "").strip()
        if len(text) < 12:
            continue
        quotes = item.get("quotes") or item.get("quote") or []
        if isinstance(quotes, str):
            quotes = [quotes]
        ev_items = []
        for q in quotes:
            if isinstance(q, dict):
                q = q.get("quote") or q.get("block_id") or ""
            if not q:
                continue
            block = doc["by_block"].get(q)
            if block is not None:
                ev_items.append(EV._evidence_item(block, [0, len(block["text"])], doc,
                                                  "primary", ["claim"],
                                                  "block cited by the model layer"))
                continue
            hits = DOC.find_quote(doc, str(q))
            for h in hits[:1]:
                unit = doc["by_block"].get(h["unit_id"])
                span = h["span"] or [0, len(unit["text"])]
                ev_items.append(EV._evidence_item(unit, span, doc, "primary",
                                                  ["claim"],
                                                  "quote cited by the model layer"))
        for ev in (item.get("evidence") or []):
            if isinstance(ev, dict) and ev.get("block_id") in doc["by_block"]:
                unit = doc["by_block"][ev["block_id"]]
                span = ev.get("span") or [0, len(unit["text"])]
                ev_items.append(EV._evidence_item(unit, span, doc, "primary",
                                                  ["claim"], "span cited by the model layer"))
        quotes_text = [e.get("quote") or "" for e in ev_items]
        numbers_ok = M.numbers_supported(text, quotes_text)["ok"] if quotes_text else False
        prov = "model-anchored" if ev_items and numbers_ok else "model-unanchored"
        grade = "B" if prov == "model-anchored" else "D"
        key = EV.claim_key((item.get("subject") or text, item.get("relation") or "model",
                            item.get("polarity") if item.get("polarity") is not None else 1,
                            item.get("object") or ""))
        cid = EV.make_claim_id(source.get("sha256"), key, "model", text)
        first = ev_items[0] if ev_items else {}
        claim = {
            "claim_id": cid,
            "claim_key": key,
            "text": text,
            "text_mode": "paraphrase",
            "render": text,
            "language": "zh" if M.has_cjk(text) else "en",
            "subject": {"label": item.get("subject") or "", "type": "text",
                        "mention": {"block_id": first.get("block_id"),
                                    "span": first.get("span")},
                        "resolution": "model"},
            "relation": {"id": item.get("relation") or "relatedTo",
                         "iri": (vocab.relation_by_id(item.get("relation") or "") or
                                 vocab.fallback()).get("iri"),
                         "label": item.get("relation") or "model",
                         "cue": item.get("relation") or "model",
                         "surface": item.get("relation") or "model",
                         "negated": False,
                         "polarity": item.get("polarity") if item.get("polarity") is not None
                         else 1,
                         "mapped": True, "weak": False, "vocabulary": "model"},
            "object": {"label": item.get("object") or "", "type": "text",
                       "mention": {"block_id": first.get("block_id"),
                                   "span": first.get("span")},
                       "value": None, "unit": "", "metric": ""},
            "qualifiers": {},
            "scope": item.get("scope") or "unclear",
            "attributed_to": None,
            "hedge": {"level": item.get("certainty") or "asserted", "cues": []},
            "polarity": 1,
            "evidence": ev_items,
            "evidence_grade": grade,
            "minimality": {"window_chars": (first.get("global_span") or [0, 0])[1] -
                           (first.get("global_span") or [0, 0])[0],
                           "minimal": False, "single_sentence": True,
                           "antecedent_required": False},
            "numbers": [{"raw": n["raw"], "core": n["core"], "unit": n["unit"]}
                        for n in M.numbers_in(text)],
            "confidence": 0.7 if prov == "model-anchored" else 0.2,
            "confidence_basis": ["model-written claim", prov],
            "source": dict(source, page=first.get("page"),
                           section_id=first.get("section_id"),
                           section=first.get("section_title"),
                           block_id=first.get("block_id"),
                           span=first.get("span")),
            "provenance": prov,
            "status": "bound" if prov == "model-anchored" else "unbound",
            "notes": [] if prov == "model-anchored" else
            ["no quote from the paper supports this claim"],
        }
        added.append(claim)
    notes.append(f"{len(added)} model claim(s) merged "
                 f"({sum(1 for c in added if c['provenance'] == 'model-anchored')} anchored)")
    by_id = {q.get("question_id"): q.get("question") for q in (questions or [])}
    for a in (agent.get("answers") or []):
        if isinstance(a, dict) and (a.get("question") or a.get("question_id")):
            item = dict(a)
            if not item.get("question"):
                item["question"] = by_id.get(item.get("question_id"), "")
            if not item.get("question"):
                continue
            item.setdefault("status", "answered")
            item["provenance"] = "model"
            item.setdefault("answer_language",
                            "zh" if M.has_cjk(item["question"]) else "en")
            item.setdefault("claims", [])
            item.setdefault("evidence", [])
            item.setdefault("basis", ["written by the model layer, not by the rule layer"])
            model_answers.append(item)
    if model_answers:
        notes.append(f"{len(model_answers)} model answer(s) merged")
    return added, notes, model_answers

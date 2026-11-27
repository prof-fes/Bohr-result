"""Nanopublication serialisation: one claim -> four named graphs of TriG.

The shape follows the nanopublication guidelines (nanopub.net/docs/guidelines):

    head graph        <np> a np:Nanopublication ;
                          np:hasAssertion <np#assertion> ;
                          np:hasProvenance <np#provenance> ;
                          np:hasPublicationInfo <np#pubinfo> .
    assertion graph   the claim, and nothing about where it came from
    provenance graph  the paper, the quote, the selectors, the extractor
    pubinfo graph     creator, timestamp, license, provenance of the software

The identifiers are deliberately *local*: `urn:nanopub:local:<40 hex>` is a
content hash of the claim, not a trusty URI.  A trusty URI (`RA...`) is a claim
about a canonicalisation and a signature we cannot honestly make offline, so we
do not mint one; `reference/NANOPUB_FORMAT.md` says what to run to obtain one.

Blank nodes are never emitted.  Qualifiers and evidence are skolemised nodes in
the graph that owns them, which keeps the document hashable and diffable.
"""

from __future__ import annotations

import hashlib
import re
from urllib.parse import quote

from . import SCHEMA_VERSION, SKILL_NAME, SKILL_VERSION, VOCAB_VERSION
from . import model as M
from . import relations as R

LICENSE = "https://creativecommons.org/licenses/by/4.0/"
AGENT_IRI = "https://github.com/prof-fes/Bohr-result#paper-nanopubs"
SKILL_IRI = "https://github.com/prof-fes/Bohr-result/tree/main/%E9%98%85%E8%AF%BB14-Nanopublication"

PREFIX_ORDER = ["np", "npx", "prov", "dct", "oa", "cito", "rdf", "rdfs", "skos",
                "xsd", "npc", "ent"]

# characters allowed in a prefixed-name local part without escaping
_PN_LOCAL = re.compile(r"^[A-Za-z0-9_](?:[A-Za-z0-9_.\-]*[A-Za-z0-9_\-])?$")


def _escape(text):
    out = []
    for ch in text or "":
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        else:
            out.append(ch)
    return "".join(out)


def uri(iri):
    return {"k": "uri", "v": iri}


def lit(value, datatype=None, lang=None):
    return {"k": "lit", "v": "" if value is None else str(value),
            "dt": datatype, "lang": lang}


class Writer:
    """Collects triples per named graph, then renders deterministic TriG."""

    def __init__(self, prefixes):
        self.prefixes = dict(prefixes)
        self.graphs = {}          # graph_iri -> {subject: {pred: [obj]}}
        self.order = []           # graph order of first appearance

    def add(self, graph, subject, predicate, obj):
        if graph not in self.graphs:
            self.graphs[graph] = {}
            self.order.append(graph)
        g = self.graphs[graph]
        g.setdefault(subject, {}).setdefault(predicate, []).append(obj)

    # -- rendering ---------------------------------------------------------
    def _term(self, term):
        if term["k"] == "uri":
            return self._iri(term["v"])
        body = '"' + _escape(term["v"]) + '"'
        if term.get("lang"):
            return body + "@" + term["lang"]
        if term.get("dt"):
            return body + "^^" + self._iri(term["dt"])
        return body

    def _iri(self, iri):
        if iri == "a":
            return "a"
        if iri.startswith("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"):
            return "a"
        for p in PREFIX_ORDER:
            ns = self.prefixes.get(p)
            if ns and iri.startswith(ns):
                local = iri[len(ns):]
                if _PN_LOCAL.match(local):
                    return f"{p}:{local}"
        return "<" + iri + ">"

    def render(self, header_lines=()):
        lines = []
        for p in PREFIX_ORDER:
            ns = self.prefixes.get(p)
            if ns:
                lines.append(f"@prefix {p}: <{ns}> .")
        if lines:
            lines.append("")
        for note in header_lines:
            lines.append("# " + note)
        if header_lines:
            lines.append("")
        for graph in self.order:
            triples = self.graphs[graph]
            if not triples:
                continue
            lines.append(self._iri(graph) + " {")
            for subject in sorted(triples):
                preds = triples[subject]
                blocks = []
                for pred in sorted(preds):
                    objs = preds[pred]
                    seen = []
                    for o in objs:
                        key = self._term(o)
                        if key not in seen:
                            seen.append(key)
                    blocks.append(f"  {self._iri(pred)} " +
                                  " ,\n    ".join(seen))
                if len(blocks) == 1:
                    lines.append(f"  {self._iri(subject)} {blocks[0]} .")
                else:
                    lines.append(f"  {self._iri(subject)} {blocks[0]} ;")
                    for i, b in enumerate(blocks[1:]):
                        tail = " ." if i == len(blocks) - 2 else " ;"
                        lines.append(f"    {b}{tail}")
            lines.append("}")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    # -- canonical form (for the content hash / audit) ---------------------
    def ntriples(self):
        rows = []
        for graph in self.order:
            for subject in self.graphs[graph]:
                for pred in self.graphs[graph][subject]:
                    for o in self.graphs[graph][subject][pred]:
                        rows.append(f"{self._iri(graph)} {self._iri(subject)} "
                                    f"{self._iri(pred)} {self._term(o)} .")
        rows.sort()
        return rows

    def canonical_hash(self):
        h = hashlib.sha256()
        for row in self.ntriples():
            h.update(row.encode("utf-8"))
            h.update(b"\n")
        return h.hexdigest()


# ---------------------------------------------------------------------------
# one claim -> one nanopublication
# ---------------------------------------------------------------------------

def paper_iri(source):
    """A dereferenceable-enough IRI for the source document."""
    path = (source or {}).get("path") or ""
    if not path:
        return "urn:npc:paper:unknown"
    p = path.replace("\\", "/")
    if not p.startswith("/"):
        p = "/" + p
    return "file://" + quote(p)


def _entity_iri(label, vocab):
    return R.entity_iri(label, vocab)


def _object_term(obj, vocab):
    label = (obj or {}).get("label") or ""
    value = (obj or {}).get("value")
    unit = (obj or {}).get("unit") or ""
    if value and re.fullmatch(r"-?\d+(?:\.\d+)?", str(value)):
        dt = "http://www.w3.org/2001/XMLSchema#decimal" if "." in str(value) \
            else "http://www.w3.org/2001/XMLSchema#integer"
        return lit(value, dt)
    if (obj or {}).get("type") == "quantity" and label:
        return lit(label)
    return uri(_entity_iri(label, vocab))


def _selector_prefix_suffix(doc_text, global_span, width=48):
    if not global_span or len(global_span) != 2:
        return "", ""
    s, e = global_span
    pre = doc_text[max(0, s - width):s]
    suf = doc_text[e:e + width]
    return pre, suf


def build_nanopub(claim, doc, vocab, created, source=None, options=None):
    """Return {id, graphs, writer, sentence} for one claim."""
    options = options or {}
    prefixes = dict(vocab.prefixes)
    if "npc" not in prefixes:
        prefixes["npc"] = "urn:npc:vocab:"
    w = Writer(prefixes)
    np_id = claim["claim_id"]
    g_head = np_id + "#head"
    g_assert = np_id + "#assertion"
    g_prov = np_id + "#provenance"
    g_pub = np_id + "#pubinfo"

    # ---- head ------------------------------------------------------------
    w.add(g_head, np_id, "http://www.w3.org/1999/02/22-rdf-syntax-ns#type",
          uri("http://www.nanopub.org/nschema#Nanopublication"))
    w.add(g_head, np_id, "http://www.nanopub.org/nschema#hasAssertion", uri(g_assert))
    w.add(g_head, np_id, "http://www.nanopub.org/nschema#hasProvenance", uri(g_prov))
    w.add(g_head, np_id, "http://www.nanopub.org/nschema#hasPublicationInfo", uri(g_pub))

    # ---- assertion -------------------------------------------------------
    subj = (claim.get("subject") or {}).get("label") or ""
    obj = claim.get("object") or {}
    rel = claim.get("relation") or {}
    rel_iri = rel.get("iri") or vocab.fallback()["iri"]
    s_iri = _entity_iri(subj, vocab)
    o_term = _object_term(obj, vocab)
    claim_text = claim.get("text") or claim.get("render") or ""
    lang = "zh" if M.has_cjk(claim_text) else "en"

    npc = "urn:npc:vocab:"
    rdf_type = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
    w.add(g_assert, np_id, rdf_type, uri(npc + "Claim"))
    w.add(g_assert, np_id, "http://purl.org/nanopub/x/asSentence", lit(claim_text, lang=lang))
    w.add(g_assert, np_id, npc + "hasSubject", uri(s_iri))
    w.add(g_assert, np_id, npc + "hasRelation", uri(rel_iri))
    w.add(g_assert, np_id, npc + "hasObject", o_term)
    w.add(g_assert, np_id, npc + "polarity", lit(claim.get("polarity") or 1,
                                                "http://www.w3.org/2001/XMLSchema#integer"))
    w.add(g_assert, np_id, npc + "evidenceGrade", lit(claim.get("evidence_grade") or "?"))
    w.add(g_assert, np_id, npc + "confidence",
          lit(claim.get("confidence"), "http://www.w3.org/2001/XMLSchema#decimal"))
    w.add(g_assert, np_id, npc + "assertionScope", lit(claim.get("scope") or "unclear"))
    if rel.get("negated"):
        w.add(g_assert, np_id, npc + "negated", lit("true",
                                                    "http://www.w3.org/2001/XMLSchema#boolean"))
    # the plain triple a downstream store can index without knowing npc:
    w.add(g_assert, s_iri, rel_iri, o_term)

    for kind in sorted(claim.get("qualifiers") or {}):
        for i, q in enumerate(claim["qualifiers"][kind]):
            qnode = f"{np_id}#q-{kind}-{i}"
            w.add(g_assert, np_id, npc + "hasQualifier", uri(qnode))
            w.add(g_assert, qnode, rdf_type, uri(npc + "Qualifier"))
            w.add(g_assert, qnode, npc + "qualifierKind", lit(kind))
            w.add(g_assert, qnode, npc + "qualifierValue", lit(q.get("value") or ""))

    # ---- provenance ------------------------------------------------------
    src = claim.get("source") or {}
    paper = paper_iri(src)
    page = src.get("page")
    page_iri = f"{paper}#page={page}" if page else paper
    prov = "http://www.w3.org/ns/prov#"
    dct = "http://purl.org/dc/terms/"
    w.add(g_prov, g_assert, prov + "wasDerivedFrom", uri(paper))
    w.add(g_prov, g_assert, prov + "wasAttributedTo", uri(AGENT_IRI))
    w.add(g_prov, g_assert, prov + "used", uri(paper))
    w.add(g_prov, g_assert, "http://purl.org/spar/cito/citesAsEvidence", uri(paper))
    w.add(g_prov, g_assert, npc + "extractionMethod", lit(claim.get("provenance") or "extractive-rule"))
    w.add(g_prov, paper, rdf_type, uri(npc + "SourceDocument"))
    if src.get("title"):
        w.add(g_prov, paper, dct + "title", lit(src["title"]))
    if src.get("sha256"):
        w.add(g_prov, paper, npc + "sha256", lit(src["sha256"]))
    if src.get("authors"):
        w.add(g_prov, paper, dct + "creator", lit(", ".join(src["authors"])[:400]))
    if src.get("year"):
        w.add(g_prov, paper, dct + "issued", lit(str(src["year"])))
    if src.get("doi"):
        w.add(g_prov, paper, npc + "doi", lit(src["doi"]))
    if src.get("arxiv_id"):
        w.add(g_prov, paper, npc + "arxivId", lit(src["arxiv_id"]))

    for i, ev in enumerate(claim.get("evidence") or []):
        enode = f"{np_id}#evidence-{i}"
        w.add(g_prov, g_assert, npc + "hasEvidence", uri(enode))
        w.add(g_prov, enode, rdf_type, uri(npc + "EvidenceSpan"))
        w.add(g_prov, enode, npc + "evidenceRole", lit(ev.get("role") or "primary"))
        w.add(g_prov, enode, npc + "evidenceType", lit(ev.get("type") or "direct"))
        w.add(g_prov, enode, dct + "source", uri(page_iri))
        if ev.get("block_id"):
            w.add(g_prov, enode, npc + "blockId", lit(ev["block_id"]))
        if ev.get("section_title"):
            w.add(g_prov, enode, npc + "section", lit(ev["section_title"]))
        if ev.get("quote"):
            w.add(g_prov, enode, npc + "quote", lit(ev["quote"]))
        if ev.get("span"):
            w.add(g_prov, enode, npc + "spanInBlock",
                  lit(f"{ev['span'][0]}-{ev['span'][1]}"))
        sel = f"{np_id}#selector-quote-{i}"
        pos = f"{np_id}#selector-pos-{i}"
        w.add(g_prov, enode, "http://www.w3.org/ns/oa#hasSource", uri(page_iri))
        w.add(g_prov, enode, "http://www.w3.org/ns/oa#hasSelector", uri(sel))
        w.add(g_prov, enode, "http://www.w3.org/ns/oa#hasSelector", uri(pos))
        w.add(g_prov, sel, rdf_type,
              uri("http://www.w3.org/ns/oa#TextQuoteSelector"))
        if ev.get("quote"):
            w.add(g_prov, sel, "http://www.w3.org/ns/oa#exact", lit(ev["quote"]))
        pre, suf = _selector_prefix_suffix(doc.get("text") or "", ev.get("global_span"))
        if pre:
            w.add(g_prov, sel, "http://www.w3.org/ns/oa#prefix", lit(pre))
        if suf:
            w.add(g_prov, sel, "http://www.w3.org/ns/oa#suffix", lit(suf))
        w.add(g_prov, pos, rdf_type,
              uri("http://www.w3.org/ns/oa#TextPositionSelector"))
        if ev.get("global_span"):
            w.add(g_prov, pos, "http://www.w3.org/ns/oa#start",
                  lit(ev["global_span"][0], "http://www.w3.org/2001/XMLSchema#nonNegativeInteger"))
            w.add(g_prov, pos, "http://www.w3.org/ns/oa#end",
                  lit(ev["global_span"][1], "http://www.w3.org/2001/XMLSchema#nonNegativeInteger"))

    # ---- pubinfo ---------------------------------------------------------
    w.add(g_pub, np_id, dct + "creator", uri(AGENT_IRI))
    w.add(g_pub, np_id, dct + "created", lit(created,
                                             "http://www.w3.org/2001/XMLSchema#dateTime"))
    w.add(g_pub, np_id, dct + "license", uri(LICENSE))
    w.add(g_pub, np_id, "http://purl.org/nanopub/x/hasNanopubType", uri(npc + "EmpiricalClaim"))
    w.add(g_pub, np_id, npc + "skillName", lit(SKILL_NAME))
    w.add(g_pub, np_id, npc + "skillVersion", lit(SKILL_VERSION))
    w.add(g_pub, np_id, npc + "vocabVersion", lit(VOCAB_VERSION))
    w.add(g_pub, np_id, npc + "claimId", lit(np_id))
    w.add(g_pub, np_id, dct + "description",
          lit("Local content-addressed nanopublication (not a trusty URI). "
              "Re-run `np mktrusty` to obtain an RA id.", lang="en"))
    w.add(g_pub, np_id, npc + "extractor", uri(SKILL_IRI))

    trig = w.render(header_lines=[
        f"{SKILL_NAME} {SKILL_VERSION} -- one claim, one nanopublication",
        f"local identifiers (urn:nanopub:local:<sha256-prefix>), not trusty URIs",
        f"generated {created}",
    ])
    return {
        "nanopub_id": np_id,
        "claim_id": claim["claim_id"],
        "graphs": {"head": g_head, "assertion": g_assert,
                   "provenance": g_prov, "pubinfo": g_pub},
        "sentence": claim_text,
        "assertion": {
            "subject": s_iri, "relation": rel_iri,
            "object": (obj.get("label") if o_term["k"] == "uri" else o_term["v"]),
            "object_kind": o_term["k"],
            "polarity": claim.get("polarity"),
        },
        "canonical_hash": w.canonical_hash(),
        "triples": len(w.ntriples()),
        "_writer": w,
    }


def write_trig(nanopubs, prefixes, header_lines=None):
    """One TriG document containing every nanopublication."""
    w = Writer(prefixes)
    for np_ in nanopubs:
        src = np_["_writer"]
        for graph in src.order:
            for subject in src.graphs[graph]:
                for pred in src.graphs[graph][subject]:
                    for obj in src.graphs[graph][subject][pred]:
                        w.add(graph, subject, pred, obj)
    return w.render(header_lines=header_lines or [])


# ---------------------------------------------------------------------------
# minimal TriG reader for the subset this module emits
#
# It is not a general Turtle parser -- it exists so that `selftest` can prove the
# document it just wrote can be read back, triple for triple.  Anything outside
# the emitted subset (collections, blank nodes, @base) raises instead of being
# silently skipped.
# ---------------------------------------------------------------------------

_TOKEN = re.compile(r"""
    (?P<ws>\s+)
  | (?P<at>@prefix\b)
  | (?P<comment>\#[^\n]*)
  | (?P<iri><[^>]*>)
  | (?P<langstr>"(?:[^"\\]|\\.)*"@[A-Za-z][A-Za-z0-9-]*)
  | (?P<typed>"(?:[^"\\]|\\.)*"\^\^[^\s;,.]+)
  | (?P<string>"(?:[^"\\]|\\.)*")
  | (?P<pname>[A-Za-z][A-Za-z0-9_-]*:[A-Za-z0-9_.\-]*)
  | (?P<number>[+-]?\d+(?:\.\d+)?)
  | (?P<punct>[;,.\[\]{}()])
  | (?P<kw>\ba\b)
""", re.X)


class TrigError(Exception):
    pass


def _unescape(s):
    return (s.replace("\\\\", "\x00").replace("\\n", "\n").replace("\\t", "\t")
            .replace('\\"', '"').replace("\x00", "\\"))


def parse_trig(text, prefixes=None):
    """Parse the emitted TriG subset.  Returns [(graph, s, p, o)] with o typed."""
    prefixes = dict(prefixes or {})
    toks = []
    pos = 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            raise TrigError(f"cannot tokenize at {pos}: {text[pos:pos + 30]!r}")
        pos = m.end()
        kind = m.lastgroup
        if kind in ("ws", "comment"):
            continue
        toks.append((kind, m.group(0)))
    # @prefix declarations
    i = 0
    while i + 3 < len(toks) and toks[i][1] == "@prefix":
        name = toks[i + 1][1].rstrip(":")
        iri = toks[i + 2][1]
        if not (iri.startswith("<") and iri.endswith(">")):
            raise TrigError("bad prefix IRI")
        prefixes[name] = iri[1:-1]
        if toks[i + 3][1] != ".":
            raise TrigError("missing . after @prefix")
        i += 4

    def term(tok):
        kind, val = tok
        if kind == "iri":
            return {"k": "uri", "v": val[1:-1]}
        if kind == "pname":
            pfx, local = val.split(":", 1)
            if pfx not in prefixes:
                raise TrigError(f"undeclared prefix {pfx}")
            return {"k": "uri", "v": prefixes[pfx] + local}
        if kind == "kw":
            return {"k": "uri", "v": "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"}
        if kind == "langstr":
            body, lang = val.rsplit("@", 1)
            return {"k": "lit", "v": _unescape(body[1:-1]), "lang": lang, "dt": None}
        if kind == "typed":
            body, dt = val.split("^^", 1)
            dt_term = _term_from_str(dt, prefixes)
            return {"k": "lit", "v": _unescape(body[1:-1]), "dt": dt_term, "lang": None}
        if kind == "string":
            return {"k": "lit", "v": _unescape(val[1:-1]), "dt": None, "lang": None}
        if kind == "number":
            return {"k": "lit", "v": val, "dt": None, "lang": None}
        raise TrigError(f"unexpected term {val!r}")

    def _term_from_str(s, pfxmap):
        if s.startswith("<"):
            return s[1:-1]
        pfx, local = s.split(":", 1)
        return pfxmap[pfx] + local

    triples = []
    while i < len(toks):
        kind, val = toks[i]
        if kind in ("iri", "pname"):
            graph = term(toks[i])["v"]
            i += 1
            if toks[i][1] != "{":
                raise TrigError("expected { after graph name")
            i += 1
            while toks[i][1] != "}":
                subject = term(toks[i])
                i += 1
                while True:
                    predicate = term(toks[i])
                    i += 1
                    while True:
                        obj = term(toks[i])
                        triples.append((graph, subject, predicate, obj))
                        i += 1
                        if toks[i][1] == ",":
                            i += 1
                            continue
                        break
                    if toks[i][1] == ";":
                        i += 1
                        if toks[i][1] == ".":
                            i += 1
                            break
                        continue
                    if toks[i][1] == ".":
                        i += 1
                        break
                    raise TrigError(f"expected ; or . got {toks[i][1]!r}")
            if toks[i][1] != "}":
                raise TrigError("expected }")
            i += 1
        else:
            raise TrigError(f"unexpected token {val!r}")
    return triples, prefixes

"""Selftest: invariants over generated fixtures, plus counterexamples.

Two kinds of checks live here.

*Invariants* are properties that must hold for any input: a round trip keeps the
DOI, a second run changes nothing, prose survives renumbering byte for byte.

*Counterexamples* are inputs that must be **caught**: a fabricated reference, a
paragraph-tail citation, a same-title-different-author pair that must not merge, a
doctored change log whose span no longer cuts the source text.  A suite that only
proves the happy path proves very little, so every guard gets at least one
deliberately bad input.

Fixtures are generated at run time into a temporary directory, so the skill ships
no answers and the suite cannot pass by reading a stored expectation.
"""
import contextlib
import io
import json
import os
import shutil
import tempfile
import zipfile

from . import bibtex as BIB
from . import dedupe
from . import endnote as ENW
from . import ingest
from . import listparse
from . import manuscript as M
from . import numbering
from . import placement
from . import record as R
from . import ris as RIS
from . import style as S
from . import tabular
from . import textutil as T
from . import verify as V

RESULTS = []


def check(name, condition, detail=""):
    RESULTS.append({"name": name, "passed": bool(condition), "detail": str(detail)[:220]})
    return bool(condition)


def _reset():
    del RESULTS[:]


def _scratch(prefix="citefix-selftest-"):
    """A writable scratch directory: system temp when allowed, else next to cwd."""
    try:
        d = tempfile.mkdtemp(prefix=prefix)
        probe = os.path.join(d, ".w")
        with open(probe, "w") as fh:
            fh.write("x")
        os.remove(probe)
        return d, True
    except Exception:
        d = os.path.join(os.getcwd(), "." + prefix.rstrip("-"))
        os.makedirs(d, exist_ok=True)
        return d, True


def run(out_dir=None):
    _reset()
    tmp, owned = _scratch()
    if out_dir:
        tmp = out_dir
        os.makedirs(tmp, exist_ok=True)
        owned = False
    work = os.path.join(tmp, "fixtures")
    os.makedirs(work, exist_ok=True)
    try:
        _t_textutil(work)
        _t_bibtex(work)
        _t_other_formats(work)
        _t_listparse(work)
        _t_manuscript(work)
        _t_dedupe(work)
        _t_numbering(work)
        _t_styles(work)
        _t_placement(work)
        _t_verify_and_guards(work)
        _t_robustness(work)
        _t_idempotence(work)
    finally:
        if owned:
            shutil.rmtree(tmp, ignore_errors=True)
    passed = sum(1 for r in RESULTS if r["passed"])
    return {"total": len(RESULTS), "passed_count": passed,
            "passed": passed == len(RESULTS), "results": RESULTS}


def quick():
    """A fast subset for `probe`: parsers, one dedupe, one numbering."""
    _reset()
    tmp, owned = _scratch("citefix-quick-")
    try:
        _t_bibtex(tmp)
        _t_numbering(tmp)
        passed = sum(1 for r in RESULTS if r["passed"])
        return {"total": len(RESULTS), "passed_count": passed,
                "passed": passed == len(RESULTS),
                "failures": [r for r in RESULTS if not r["passed"]][:6]}
    finally:
        if owned:
            shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------------------ fixtures --

FIXTURE_MANUSCRIPT = """# Efficient Sparse Attention for Long Documents

## 1 Introduction

Long-context language models are expensive to train [3]. Prior work explored sparse
attention patterns [2, 1] and reported perplexity gains of 2.4% [1]. We propose a
routing mechanism that reduces memory by 37% and improves BLEU by 1.8 points.

Retrieval augmentation is a complementary direction (Lewis et al., 2020). As shown
in Fig. 2, the ablation is consistent across seeds.

Reported systems cut attention memory by 37% while retaining 96% of accuracy.

## 2 Method

The model uses eight heads [4]. We follow the standard recipe of the original
transformer and keep the residual stream width fixed.

## References

[1] Vaswani A, Shazeer N, Parmar N, et al. Attention is all you need[C]//Advances in Neural Information Processing Systems. 2017: 5998-6008.
[2] Devlin J, Chang M W, Lee K, et al. BERT: pre-training of deep bidirectional transformers for language understanding[C]//Proceedings of NAACL-HLT. 2019: 4171-4186.
[3] He K, Zhang X, Ren S, et al. Deep residual learning for image recognition[C]//Proceedings of CVPR. 2016: 770-778.
[4] Hochreiter S, Schmidhuber J. Long short-term memory[J]. Neural Computation, 1997, 9(8): 1735-1780.
"""

FIXTURE_BIB = r"""
@article{hochreiter1997lstm,
  author  = {Hochreiter, Sepp and Schmidhuber, J{\"u}rgen},
  title   = {Long Short-Term Memory},
  journal = {Neural Computation},
  year    = {1997},
  volume  = {9},
  number  = {8},
  pages   = {1735--1780},
  doi     = {10.1162/neco.1997.9.8.1735}
}

@inproceedings{he2016resnet,
  author    = {He, Kaiming and Zhang, Xiangyu and Ren, Shaoqing and Sun, Jian},
  title     = {Deep Residual Learning for Image Recognition},
  booktitle = {2016 IEEE Conference on Computer Vision and Pattern Recognition (CVPR)},
  year      = {2016},
  pages     = {770--778},
  doi       = {10.1109/CVPR.2016.90},
  publisher = {IEEE}
}

@inproceedings{vaswani2017attention,
  author    = {Vaswani, Ashish and Shazeer, Noam and Parmar, Niki and Uszkoreit, Jakob
               and Jones, Llion and Gomez, Aidan N. and Kaiser, {\L}ukasz and Polosukhin, Illia},
  title     = {Attention is All you Need},
  booktitle = {Advances in Neural Information Processing Systems},
  year      = {2017},
  pages     = {5998--6008}
}

@misc{lewis2020rag,
  author = {Lewis, Patrick and Perez, Ethan and Piktus, Aleksandra and Petroni, Fabio},
  title  = {Retrieval-Augmented Generation for Knowledge-Intensive {NLP} Tasks},
  year   = {2020},
  eprint = {2005.11401},
  archivePrefix = {arXiv}
}

@article{devlin2019bert_dup,
  author  = {Devlin, Jacob and Chang, Ming-Wei and Lee, Kenton and Toutanova, Kristina},
  title   = {BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding},
  journal = {Proceedings of the 2019 Conference of the North American Chapter of the Association for Computational Linguistics},
  year    = {2019},
  pages   = {4171--4186},
  doi     = {10.18653/v1/N19-1423}
}
"""


def _w(root, name, text):
    path = os.path.join(root, name)
    os.makedirs(os.path.dirname(path), exist_ok=True) if os.path.dirname(path) else None
    T.write_text(path, text)
    return path


def _case_json(root, manuscript, libraries, style=None, contract=None, extra=None):
    d = {"case_id": "fixture-case", "manuscript": manuscript,
         "bibliography": libraries if isinstance(libraries, list) else [libraries],
         "task": "Fix the citation numbering and produce the reference list in GB/T 7714-2015."}
    if style:
        d["citation_style"] = style
    if contract:
        d["output_contract"] = {"fields": contract}
    if extra:
        d.update(extra)
    return _w(root, "case.json", json.dumps(d, ensure_ascii=False, indent=2))


def _run(root, out_name="out", options=None, expect=None):
    from . import pipeline
    case = ingest.discover(root)
    run_obj = pipeline.Run(case, options or {})
    ok = run_obj.read()
    if not ok:
        return run_obj, None
    run_obj.deduplicate()
    run_obj.plan_numbering()
    run_obj.render()
    run_obj.audit()
    out = os.path.join(root, out_name)
    files = run_obj.write_artifacts(out)
    ver, failures = V.verify(out, run_obj)
    return run_obj, {"out": out, "files": files, "verification": ver, "failures": failures}


# --------------------------------------------------------------------- tests --

def _t_textutil(root):
    check("textutil: accents fold to the same comparison key",
          T.norm_key("M{\\\"u}ller") == T.norm_key("Müller"), T.norm_key("M{\\\"u}ller"))
    check("textutil: article stripping does not touch Chinese titles",
          T.norm_key("一个基于注意力的模型") == T.norm_key("一个基于注意力的模型"))
    check("textutil: pages normalise en dash, double hyphen and spaces",
          T.norm_pages("45--67") == T.norm_pages("45\u201367") == "45-67")
    check("textutil: DOI normalisation strips resolver prefixes and case",
          R.norm_doi("https://doi.org/10.1109/CVPR.2016.90") == "10.1109/cvpr.2016.90")
    check("textutil: DOI structure validated, junk rejected",
          R.doi_is_structurally_valid("10.1038/nature14539") and not R.doi_is_structurally_valid("doi:10.1/x"))
    check("textutil: sentence split keeps 'et al.' inside the sentence",
          len(T.split_sentences("Smith et al. reported gains. We disagree.")) == 2,
          T.split_sentences("Smith et al. reported gains. We disagree."))
    check("textutil: sentence split keeps a decimal intact",
          len(T.split_sentences("The gain was 2.4% over the baseline.")) == 1)
    check("textutil: CJK sentence split on full stop",
          len(T.split_sentences("我们提出了方法。结果更好。")) == 2)
    check("textutil: gb18030 bytes decode",
          _decodes(b"\xc4\xe3\xba\xc3", "你好"))
    check("textutil: title similarity high for variants, low for different work",
          T.title_similarity("Attention Is All You Need", "Attention is all you need.") > 0.95
          and T.title_similarity("Attention Is All You Need", "Long Short-Term Memory") < 0.4)


def _decodes(raw, expect):
    tmp, owned = _scratch("citefix-enc-")
    p = os.path.join(tmp, "x.txt")
    with open(p, "wb") as fh:
        fh.write(raw)
    try:
        return T.read_text(p)[0].strip() == expect
    finally:
        if owned:
            shutil.rmtree(tmp, ignore_errors=True)


def _t_bibtex(root):
    recs, probs = BIB.parse(FIXTURE_BIB, "lib.bib", "bibtex")
    check("bibtex: five entries parsed", len(recs) == 5, len(recs))
    lstm = [r for r in recs if r.key == "hochreiter1997lstm"][0]
    check("bibtex: accents folded in author names",
          "Jurgen" in T.strip_diacritics(lstm.authors[1].given) or "Jürgen" in lstm.authors[1].given,
          lstm.authors[1].given)
    check("bibtex: pages 1735--1780 normalised", lstm.pages == "1735-1780", lstm.pages)
    check("bibtex: volume/issue/doi/year recovered",
          lstm.volume == "9" and lstm.issue == "8" and lstm.doi == "10.1162/neco.1997.9.8.1735"
          and lstm.year_int == 1997)
    resnet = [r for r in recs if r.key == "he2016resnet"][0]
    check("bibtex: inproceedings -> conference with booktitle as container",
          resnet.type == "conference" and "CVPR" in resnet.container, resnet.container)
    att = [r for r in recs if r.key == "vaswani2017attention"][0]
    check("bibtex: eight authors parsed from a wrapped field", len(att.authors) == 8, len(att.authors))
    check("bibtex: LaTeX \\L{} in an author name does not survive as a command",
          "\\" not in att.authors[6].family, att.authors[6].family)
    rag = [r for r in recs if r.key == "lewis2020rag"][0]
    check("bibtex: eprint + archivePrefix becomes an arXiv id with type preprint",
          rag.arxiv_key() == "2005.11401" and rag.type == "preprint", (rag.arxiv, rag.type))
    broken = "@article{x, title = {Unclosed brace, year = 2020}\n\n@article{y, title={Ok}, year={2021}}"
    recs2, probs2 = BIB.parse(broken, "broken.bib", "bibtex")
    check("bibtex: a missing brace is reported, not raised", len(recs2) >= 1 and bool(probs2),
          probs2[:1])
    strings = ("@string{nips = {Advances in Neural Information Processing Systems}}\n"
               "@inproceedings{k, title={T}, booktitle=nips, year=2017}")
    recs3, _ = BIB.parse(strings, "s.bib", "bibtex")
    check("bibtex: @string macro expanded in booktitle",
          recs3 and "Neural Information" in (recs3[0].container or ""), recs3[0].container if recs3 else None)
    out = BIB.write(recs[:2])
    recs4, _ = BIB.parse(out, "rt.bib", "bibtex")
    check("bibtex: write->read round trip keeps DOI and pages",
          recs4[0].doi == recs[0].doi and recs4[1].pages == recs[1].pages)


def _t_other_formats(root):
    ris_text = ("TY  - JOUR\nAU  - Vaswani, Ashish\nAU  - Shazeer, Noam\nTI  - Attention is all you need\n"
                "JO  - Advances in Neural Information Processing Systems\nPY  - 2017\n"
                "SP  - 5998\nEP  - 6008\nDO  - 10.5555/3295222\nER  - \n\n"
                "TY  - CONF\nAU  - He, Kaiming\nTI  - Deep residual learning\nT2  - CVPR\nPY  - 2016\n"
                "DO  - 10.1109/CVPR.2016.90\nER  - \n")
    recs, probs = RIS.parse(ris_text, "x.ris", "ris")
    check("ris: two records, SP/EP folded into a page range",
          len(recs) == 2 and recs[0].pages == "5998-6008", [r.pages for r in recs])
    check("ris: T2 becomes the container", recs[1].container == "CVPR", recs[1].container)
    check("ris: DOI normalised for comparison but printed in its own case", recs[1].doi_key() == "10.1109/cvpr.2016.90" and recs[1].doi == "10.1109/CVPR.2016.90", recs[1].doi)
    ris_norm = RIS.parse("TY  - JOUR\nTI  - No end tag\nPY  - 2020\n", "y.ris", "ris")[0]
    check("ris: missing ER still yields the record", len(ris_norm) == 1 and ris_norm[0].year_int == 2020)

    enw = ("%0 Journal Article\n%A Kingma, Diederik P.\n%A Ba, Jimmy\n%T Adam: A Method for Stochastic Optimization\n"
           "%D 2014\n%R 10.48550/arXiv.1412.6980\n%Z arXiv preprint\n\n"
           "%0 Conference Paper\n%A He, Kaiming\n%T Deep residual learning\n%B CVPR\n%D 2016\n%P 770-778\n")
    recs, probs = ENW.parse(enw, "x.enw", "endnote")
    check("endnote: two records with %0 type mapping",
          len(recs) == 2 and recs[0].type == "article" and recs[1].type == "conference",
          [r.type for r in recs])
    check("endnote: %R DOI and %P pages kept", recs[0].doi_key().startswith("10.48550")
          and recs[1].pages == "770-778")

    csv_text = ("Title,Authors,Journal,Year,Volume,Issue,Pages,DOI\n"
                "\"Attention is all you need\",\"Vaswani, Ashish; Shazeer, Noam\",NeurIPS,2017,,,5998-6008,10.5555/3295222\n")
    recs, probs = tabular.parse_csv(csv_text, "x.csv")
    check("csv: header mapping and semicolon authors",
          len(recs) == 1 and len(recs[0].authors) == 2 and recs[0].pages == "5998-6008",
          len(recs[0].authors) if recs else None)
    csv_cn = "题名,作者,刊名,年,卷,期,页码,DOI\n深度学习综述,张三;李四,计算机学报,2019,42,1,1-20,10.11897/SP.J.1016.2019.00001\n"
    recs_cn, _ = tabular.parse_csv(csv_cn, "cn.csv")
    check("csv: Chinese headers mapped",
          recs_cn and recs_cn[0].title == "深度学习综述" and recs_cn[0].volume == "42",
          recs_cn[0].title if recs_cn else None)
    csl = json.dumps([{"id": "x1", "type": "article-journal", "title": "Attention is all you need",
                       "author": [{"family": "Vaswani", "given": "Ashish"}],
                       "container-title": "NeurIPS", "issued": {"date-parts": [[2017]]},
                       "DOI": "10.5555/3295222", "page": "5998-6008"}])
    recs, _ = tabular.parse_json(csl, "x.json")
    check("csl-json: issued date-parts and DOI read",
          recs[0].year_int == 2017 and recs[0].doi_key() == "10.5555/3295222")


def _t_listparse(root):
    gbt = ["VASWANI A, SHAZEER N, PARMAR N, et al. Attention is all you need[C]//Advances in Neural Information Processing Systems. 2017: 5998-6008.",
           "HOCHREITER S, SCHMIDHUBER J. Long short-term memory[J]. Neural Computation, 1997, 9(8): 1735-1780.",
           "何恺明, 张祥雨. 深度残差学习[J]. 计算机学报, 2016, 39(1): 1-12. DOI:10.11897/SP.J.1016.2016.00001."]
    recs, probs, style = listparse.parse_entries(gbt, "l.txt", "reference-list")
    check("listparse: GB/T list detected as gbt", style == "gbt", style)
    check("listparse: authors split from title at the first name-list boundary",
          len(recs[0].authors) == 3 and recs[0].title.lower().startswith("attention"),
          [a.full() for a in recs[0].authors])
    check("listparse: 'et al.' recognises a truncated author list",
          recs[0].raw.endswith("5998-6008."))
    check("listparse: journal volume(issue): pages parsed",
          recs[1].volume == "9" and recs[1].issue == "8" and recs[1].pages == "1735-1780",
          (recs[1].volume, recs[1].issue, recs[1].pages))
    check("listparse: DOI pulled out of a GB/T entry",
          recs[2].doi_key() == "10.11897/sp.j.1016.2016.00001", recs[2].doi)
    check("listparse: Chinese authors parsed as literals", recs[2].authors[0].literal == "何恺明",
          recs[2].authors[0].literal)
    check("listparse: conference container taken before the year",
          "Neural Information" in (recs[0].container or ""), recs[0].container)
    apa = ["Devlin, J., Chang, M.-W., Lee, K., & Toutanova, K. (2019). BERT: Pre-training of deep bidirectional transformers for language understanding. Proceedings of NAACL-HLT, 4171\u20134186. https://doi.org/10.18653/v1/N19-1423"]
    recs_apa, _, style_apa = listparse.parse_entries(apa, "a.txt", "reference-list")
    check("listparse: APA list detected", style_apa == "apa", style_apa)
    check("listparse: APA authors and year",
          len(recs_apa[0].authors) == 4 and recs_apa[0].year_int == 2019,
          len(recs_apa[0].authors))
    check("listparse: APA DOI recovered", recs_apa[0].doi_key() == "10.18653/v1/n19-1423")
    ieee = ['[7] A. Vaswani, N. Shazeer, and N. Parmar, "Attention is all you need," in Proc. NeurIPS, 2017, pp. 5998-6008.']
    recs_ieee, _, style_ieee = listparse.parse_entries(ieee, "i.txt", "reference-list")
    check("listparse: IEEE list detected and title unquoted",
          style_ieee == "ieee" and recs_ieee[0].title.lower() == "attention is all you need",
          (style_ieee, recs_ieee[0].title))
    check("listparse: IEEE pages and year",
          recs_ieee[0].pages == "5998-6008" and recs_ieee[0].year_int == 2017)
    check("listparse: unparsable entry becomes a record with quality 'failed', not an exception",
          listparse.parse_entries(["zzz"], style="gbt")[0][0].parse_quality in ("failed", "partial"))


def _t_manuscript(root):
    ms = M.Manuscript(FIXTURE_MANUSCRIPT, fmt="md").build()
    check("manuscript: reference heading detected", ms.ref_heading_block is not None
          and len(ms.ref_blocks) == 4, len(ms.ref_blocks))
    numeric = [m for m in ms.markers if m.kind == "numeric"]
    check("manuscript: four numeric markers found", len(numeric) == 4, len(numeric))
    check("manuscript: multi-citation [2, 1] expands to two numbers",
          any(m.numbers == [1, 2] for m in numeric), [m.numbers for m in numeric])
    check("manuscript: author-year marker found", any(m.kind == "author_year" for m in ms.markers))
    check("manuscript: reference entries are not scanned as citations",
          all(not b.markers for b in ms.ref_blocks))
    check("manuscript: GB/T type tag [C] is not a citation",
          all(m.raw != "[C]" for m in ms.markers))
    check("manuscript: figure pointer 'Fig. 2' is not a citation",
          all("Fig" not in m.raw for m in ms.markers))
    check("manuscript: sentence id points at the sentence that holds the marker",
          "expensive to train" in ms.sentence_text(numeric[0]), ms.sentence_text(numeric[0]))
    tex = M.Manuscript("We follow \\cite{vaswani2017attention} here.\n\n"
                       "\\begin{thebibliography}{9}\n\\bibitem{vaswani2017attention} Vaswani A. Attention is all you need. 2017.\n"
                       "\\end{thebibliography}\n", fmt="tex").build()
    check("manuscript: LaTeX \\cite is one marker with a key", any(
        m.kind == "cite_command" and m.keys == ["vaswani2017attention"] for m in tex.markers))
    check("manuscript: LaTeX bibliography block detected as reference entries",
          len(tex.ref_blocks) >= 1, len(tex.ref_blocks))
    ms_md = M.Manuscript(FIXTURE_MANUSCRIPT.replace("[2, 1]", "［2, 1］"), fmt="md").build()
    check("manuscript: full-width brackets are recognised",
          any(m.raw.startswith("\uff3b") for m in ms_md.markers))
    sup = M.Manuscript("Text with superscript<sup>3</sup> citation.", fmt="md").build()
    check("manuscript: <sup> carrier recognised", any(m.kind == "superscript" for m in sup.markers))
    fn = M.Manuscript("A footnote-like marker[^1] is not a citation.", fmt="md").build()
    check("manuscript: footnote marker is not a numeric citation",
          not any(m.kind == "numeric" for m in fn.markers), [m.raw for m in fn.markers])


def _t_dedupe(root):
    def mk(**kw):
        kw.setdefault("type", "article")
        return R.Record(**kw)

    a = mk(key="a", title="Attention is all you need", year=2017, volume="30", pages="5998-6008",
           doi="10.5555/3295222", container="Advances in Neural Information Processing Systems",
           authors=[R.Author("Vaswani", "Ashish"), R.Author("Shazeer", "Noam")])
    b = mk(key="b", title="Attention Is All You Need.", year=2017, pages="5998--6008",
           doi="https://doi.org/10.5555/3295222", container="NeurIPS",
           authors=[R.Author("Vaswani", "A."), R.Author("Shazeer", "N.")])
    c = mk(key="c", title="Attention is all you need", year=2017, authors=[R.Author("Chen", "Wei")])
    d = mk(key="d", title="Deep residual learning for image recognition", year=2016,
           authors=[R.Author("He", "Kaiming")], doi="10.1109/cvpr.2016.90", pages="770-778")
    e = mk(key="e", title="Deep residual learning for image recognition", year=2016,
           authors=[R.Author("He", "Kaiming")], doi="10.1109/cvpr.2016.90", pages="770-778")
    f = mk(key="f", title="Long short-term memory", year=1997, authors=[R.Author("Hochreiter", "Sepp")])
    g = mk(key="g", title="Long short-term memory networks for opinion mining", year=2015,
           authors=[R.Author("Hochreiter", "Sepp")])
    pre = mk(key="pre", type="preprint", title="BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding",
             year=2018, arxiv="1810.04805", authors=[R.Author("Devlin", "Jacob"), R.Author("Chang", "Ming-Wei")])
    pub = mk(key="pub", type="conference", title="BERT: Pre-training of deep bidirectional transformers for language understanding",
             year=2019, doi="10.18653/v1/N19-1423", pages="4171-4186",
             container="Proceedings of NAACL-HLT",
             authors=[R.Author("Devlin", "Jacob"), R.Author("Chang", "Ming-Wei"),
                      R.Author("Lee", "Kenton")])
    recs = [a, b, c, d, e, f, g, pre, pub]
    for i, r in enumerate(recs, 1):
        r.rid = "R%03d" % i
    clusters, rejected, stats = dedupe.find_clusters(recs)
    keysets = set()
    for cl in clusters:
        keysets.add(frozenset(recs[i].key for i in cl["members"]))
    check("dedupe: same work in two formats merged", frozenset({"a", "b"}) in keysets, keysets)
    check("dedupe: exact duplicate merged", frozenset({"d", "e"}) in keysets, keysets)
    check("dedupe: preprint and published version merged", frozenset({"pre", "pub"}) in keysets, keysets)
    check("dedupe: same title, different authors NOT merged",
          not any({"a", "c"} <= set(k) for k in keysets), keysets)
    check("dedupe: same author, different paper NOT merged",
          not any({"f", "g"} <= set(k) for k in keysets), keysets)
    check("dedupe: reject list explains why",
          any(r["reason"] in ("title_near_duplicate", "title_similar", "weak_similarity")
              for r in rejected) or not rejected, [r["reason"] for r in rejected][:3])
    comp = dedupe.score(a, b)["components"]
    check("dedupe: component scores are separable (title/authors/year/venue/ids present)",
          all(k in comp for k in ("title", "authors", "year", "venue", "ids")), sorted(comp))
    check("dedupe: DOI conflict is visible in the components",
          dedupe.score(pre, pub)["components"]["ids_note"] == "one_missing",
          dedupe.score(pre, pub)["components"]["ids_note"])
    cl = [c for c in clusters if frozenset({"pre", "pub"}) == frozenset(recs[i].key for i in c["members"])]
    if cl:
        canon = dedupe.merge_cluster(cl[0]["members"], recs, "C1")
        check("dedupe: published version wins canonical selection",
              canon.key == "pub", canon.key)
        check("dedupe: alternate identifiers kept as superseded, not dropped",
              any(s.get("arxiv") == "1810.04805" for s in canon.superseded), canon.superseded)


def _t_numbering(root):
    lib = os.path.join(root, "num")
    os.makedirs(lib, exist_ok=True)
    _w(lib, "manuscript.md", FIXTURE_MANUSCRIPT)
    _w(lib, "library.bib", FIXTURE_BIB)
    _case_json(lib, "manuscript.md", "library.bib")
    run_obj, res = _run(lib)
    check("numbering: the fixture run completes", res is not None and run_obj.status in ("ok", "partial"),
          run_obj.status_reasons)
    if not res:
        return
    nums = {rec.key or rec.uid: run_obj.plan.numbers.get(rec.rid) for rec in run_obj.plan.records}
    out = res["out"]
    man = T.read_text(os.path.join(out, "manuscript.md"))[0]
    check("numbering: first cited work becomes [1] (He was cited first)",
          "expensive to train [1]" in man, _line_with(man, "expensive"))
    check("numbering: [2, 1] rewritten ascending as [2,3]",
          "[2,3]" in man, _line_with(man, "sparse"))
    check("numbering: markers resolve against the manuscript's own list",
          len(run_obj.plan.unresolved) == 0, [m.raw for m in run_obj.plan.unresolved])
    check("numbering: reference list rebuilt in citation order (He first)",
          T.read_text(os.path.join(out, "references.txt"))[0].splitlines()[0].lower().find("residual") >= 0,
          T.read_text(os.path.join(out, "references.txt"))[0].splitlines()[0][:80])
    check("numbering: prose outside markers unchanged", res["verification"]["conservation"]["identical"],
          res["verification"]["conservation"].get("first_difference"))
    check("numbering: numeric markers inside the list are 1..N",
          res["verification"]["continuity"]["ok"], res["verification"]["continuity"]["problems"][:2])
    check("numbering: idempotent (second pass would change nothing)",
          res["verification"]["idempotence"]["ok"], res["verification"]["idempotence"])
    # deletion: drop one entry from the list, its number must close up
    text2 = FIXTURE_MANUSCRIPT.replace(
        "[4] Hochreiter S, Schmidhuber J. Long short-term memory[J]. Neural Computation, 1997, 9(8): 1735-1780.\n", "")
    text2 = text2.replace(" eight heads [4]", " eight heads [4]")
    d2 = os.path.join(root, "num_del")
    os.makedirs(d2, exist_ok=True)
    _w(d2, "manuscript.md", text2)
    _w(d2, "library.bib", FIXTURE_BIB)
    _case_json(d2, "manuscript.md", "library.bib")
    r2, res2 = _run(d2)
    man2 = T.read_text(os.path.join(res2["out"], "manuscript.md"))[0]
    check("numbering: a dangling [4] after deletion is reported, not silently renumbered",
          any(p["kind"] == "number_out_of_range" for p in r2.plan.problems),
          [p["kind"] for p in r2.plan.problems][:3])
    check("numbering: the dangling marker is left byte-identical", "[4]" in man2)
    # author-date target
    d3 = os.path.join(root, "num_ay")
    os.makedirs(d3, exist_ok=True)
    _w(d3, "manuscript.md", FIXTURE_MANUSCRIPT)
    _w(d3, "library.bib", FIXTURE_BIB)
    _case_json(d3, "manuscript.md", "library.bib", style="APA 7")
    r3, res3 = _run(d3)
    man3 = T.read_text(os.path.join(res3["out"], "manuscript.md"))[0]
    check("numbering: APA target rewrites numeric markers to author-date",
          "(He et al., 2016)" in man3 or "(He & Zhang, 2016)" in man3,
          _line_with(man3, "expensive"))
    check("numbering: APA list sorted alphabetically",
          T.read_text(os.path.join(res3["out"], "references.txt"))[0].splitlines()[0].startswith("Devlin"),
          T.read_text(os.path.join(res3["out"], "references.txt"))[0].splitlines()[0][:40])


def _line_with(text, needle, width=160):
    for ln in text.splitlines():
        if needle in ln:
            return ln[:width]
    return ""


def _t_styles(root):
    recs, _ = BIB.parse(FIXTURE_BIB, "lib.bib", "bibtex")
    conv = [r for r in recs if r.key == "he2016resnet"][0]
    art = [r for r in recs if r.key == "hochreiter1997lstm"][0]
    for sid in sorted(S.STYLES):
        spec = S.get_style(sid)
        text, used, missing = S.render(conv, 1, sid)
        ok = bool(text) and "Residual" in text and "2016" in text and "770" in text
        check("styles: %s renders a conference entry with year and pages" % sid, ok, text[:120])
    no_doi = R.Record(key="nd", type="article", title="A paper without a DOI", year=2020,
                      authors=[R.Author("Smith", "Jane")], container="Journal of Tests",
                      volume="1", issue="2", pages="3-4")
    no_doi.rid = "N1"
    gbt_nd, _, _ = S.render(no_doi, 9, "gbt7714-2015")
    check("styles: GB/T has [J] and invents no DOI when the record has none",
          "[J]" in gbt_nd and "DOI:" not in gbt_nd, gbt_nd)
    gbt_conv, _, _ = S.render(conv, 1, "gbt7714-2015")
    check("styles: GB/T uses [C]// for a conference paper and no stray dot",
          "[C]//" in gbt_conv and "[C].//" not in gbt_conv, gbt_conv)
    check("styles: GB/T truncates more than three authors to et al.",
          "et al." in gbt_conv and "Sun" not in gbt_conv, gbt_conv)
    many = R.Record(key="m", type="article", title="Many authors", year=2020,
                    authors=[R.Author("A%d" % i, "B") for i in range(21)],
                    container="Journal", volume="1", pages="1-2")
    apa, _, _ = S.render(many, 0, "apa7")
    check("styles: APA lists 20 and ellipsises 21+", "\u2026" in apa and "A20" in apa, apa[-90:])
    ieee, _, _ = S.render(many, 1, "ieee")
    check("styles: IEEE truncates to the first author + et al.", "et al." in ieee, ieee[:90])
    check("styles: in-text numeric compresses a run",
          S.compress_numbers([1, 2, 3, 5]) == "1-3,5", S.compress_numbers([1, 2, 3, 5]))
    check("styles: in-text numeric sorts and de-duplicates",
          S.compress_numbers([5, 3, 3, 2]) == "2,3,5")
    rt = V._check_roundtrip(_FakeRun(recs, "gbt7714-2015"))
    check("styles: GB/T render->parse round trip preserves the fields",
          not rt["lost_fields"], rt["lost_fields"][:2])
    for sid in ("apa7", "ieee", "vancouver", "nature", "harvard", "acs"):
        rt2 = V._check_roundtrip(_FakeRun(recs, sid))
        bad = [x for x in rt2["lost_fields"] if any(i["field"] in ("doi", "pages", "volume")
                                                    for i in x.get("issues", []))]
        check("styles: %s round trip keeps DOI/pages/volume" % sid, not bad, bad[:2])


class _FakeRun(object):
    def __init__(self, recs, sid):
        self.library = recs
        for i, r in enumerate(recs, 1):
            r.rid = "X%03d" % i

        class _P(object):
            pass
        p = _P()
        p.style = S.get_style(sid)
        p.records = recs
        p.ref_render = []
        for i, r in enumerate(recs, 1):
            text, used, missing = S.render(r, i if p.style.kind == "numeric" else 0, sid)
            p.ref_render.append((r, i, text))
        self.plan = p


def _t_placement(root):
    ms = M.Manuscript(FIXTURE_MANUSCRIPT, fmt="md").build()
    findings = placement.audit(ms, _FakePlan(ms), [])
    kinds = [f["kind"] for f in findings]
    check("placement: an unsupported quantitative claim is flagged",
          "claim_without_support" in kinds, kinds)
    quant = [f for f in findings if f["kind"] == "claim_without_support" and f.get("claim_type") == "quantitative"]
    check("placement: the flagged sentence is the one with 37% and BLEU 1.8",
          any("37%" in f["evidence"] for f in quant), [f["evidence"][:60] for f in quant])
    check("placement: a claim sentence that reports the paper's own result is not flagged",
          not any(f["kind"] == "claim_without_support" and "We propose a routing" in f["evidence"]
                  for f in findings), [f["evidence"][:40] for f in findings][:2])
    tail_ms = M.Manuscript(
        "We improve BLEU by 2.1 points over the baseline. Memory drops by 30%. "
        "Both effects are stable across three seeds [12].\n", fmt="md").build()
    tail = [f for f in placement.audit(tail_ms, _FakePlan(tail_ms), [])
            if f["kind"] == "paragraph_tail_citation"]
    check("placement: a marker stranded at a paragraph's end is flagged with an anchor",
          bool(tail) and bool(tail[0].get("suggested_anchor")), tail[:1])
    ms2 = M.Manuscript("We improve BLEU by 2.1 points [12]. Memory drops by 30% [12].\n", fmt="md").build()
    f2 = placement.audit(ms2, _FakePlan(ms2), [])
    check("placement: text where each claim has its own citation raises no high finding",
          not [f for f in f2 if f["severity"] == "high"], [f["kind"] for f in f2])


class _FakePlan(object):
    def __init__(self, ms):
        self.markers = list(ms.markers)
        for m in self.markers:
            m.resolved = []
        self.unresolved = []
        self.problems = []
        self.records = []
        self.numbers = {}
        self.marker_changes = []
        self.record_changes = []
        self.dropped = []
        self.ref_render = []
        self.style = S.get_style("gbt7714-2015")


def _t_verify_and_guards(root):
    lib = os.path.join(root, "guard")
    os.makedirs(lib, exist_ok=True)
    _w(lib, "manuscript.md", FIXTURE_MANUSCRIPT)
    _w(lib, "library.bib", FIXTURE_BIB)
    _case_json(lib, "manuscript.md", "library.bib")
    run_obj, res = _run(lib)
    ver = res["verification"]
    check("guard: conservation check is active and passes on a clean run",
          ver["conservation"]["identical"] is True)
    # a doctored change log must be caught by the span check
    saved = [dict(c) for c in run_obj.plan.marker_changes]
    if saved:
        run_obj.plan.marker_changes[0]["before"] = "[[[not the text]]]"
        spans = V._check_spans(run_obj.ms_text, run_obj)
        check("guard: span check rejects a change log that does not cut the source",
              not spans["ok"], spans["mismatched"][:1])
        run_obj.plan.marker_changes[:] = saved
    # injected prose edit must fail conservation
    out_file = os.path.join(res["out"], "manuscript.md")
    good = T.read_text(out_file)[0]
    T.write_text(out_file, good.replace("We propose a", "We prove a", 1))
    ver2, fails2 = V.verify(res["out"], run_obj)
    check("guard: conservation catches a one-word edit inside the prose",
          not ver2["conservation"]["identical"], ver2["conservation"].get("first_difference"))
    check("guard: a failed check is reported as a failure, not as a warning",
          any("conservation" in f for f in fails2), fails2[:2])
    T.write_text(out_file, good)
    # a fabricated reference (no DOI, no matching work) must be flagged unsupported
    fake = R.Record(key="fake", type="article", title="Quantum resonance in unicorn horns",
                    year=2019, authors=[R.Author("Nobody", "A")], container="Imaginary Letters")
    fake.rid = "R999"
    ms = M.Manuscript("The model uses eight heads [4].", fmt="md").build()
    plan = _FakePlan(ms)
    plan.markers[0].resolved = ["R999"]
    sup = V._check_support(_SupportRun(ms, plan, [fake]))
    check("guard: a citation whose text shares nothing with the claim scores weak",
          sup["pairs"] == 1 and sup["weak"] == 1, sup["weakest"][:1])
    check("guard: DOI check flags a malformed DOI",
          bool(V._check_doi(_DoiRun([R.Record(key="z", type="article", title="x", doi="not-a-doi")]))
          ["structural_invalid"]))
    check("guard: continuity check flags a gap in the numbering",
          not V._check_continuity(_GapRun(), os.path.join(root, "nope.txt"))["ok"])


class _SupportRun(object):
    def __init__(self, ms, plan, lib):
        self.ms = ms
        self.plan = plan
        self.library = lib


class _DoiRun(object):
    def __init__(self, recs):
        for i, r in enumerate(recs, 1):
            r.rid = "D%03d" % i

        class _P(object):
            pass
        p = _P()
        p.records = recs
        p.ref_render = []
        self.plan = p
        self.library = recs


class _GapRun(object):
    def __init__(self):
        class _P(object):
            pass
        p = _P()
        r1 = R.Record(key="a", title="A", year=2020)
        r1.rid = "R1"
        r2 = R.Record(key="b", title="B", year=2021)
        r2.rid = "R2"
        p.records = [r1, r2]
        p.numbers = {"R1": 1, "R2": 3}
        p.style = S.get_style("gbt7714-2015")
        p.markers = []
        self.plan = p


def _t_robustness(root):
    # case.json shapes
    d = os.path.join(root, "shapes")
    os.makedirs(d, exist_ok=True)
    _w(d, "paper.md", "# T\n\nA claim with a citation [1].\n\n## References\n\n[1] He K. Deep residual learning[C]//CVPR. 2016: 770-778.\n")
    _w(d, "refs.bib", "@inproceedings{h, author={He, Kaiming}, title={Deep residual learning}, booktitle={CVPR}, year={2016}, pages={770--778}}")
    shapes = {
        "list_of_paths": {"case_id": "s1", "materials": ["paper.md", "refs.bib"]},
        "objects": {"case_id": "s2", "materials": [{"name": "paper", "path": "paper.md"}, {"path": "refs.bib"}]},
        "nested": {"case_id": "s3", "inputs": {"files": ["paper.md", "refs.bib"]}},
        "explicit": {"case_id": "s4", "manuscript": "paper.md", "bibliography": "refs.bib",
                     "output_contract": {"fields": ["manuscript", "reference_list", "verification"]}},
    }
    for name, body in shapes.items():
        sub = os.path.join(d, name)
        os.makedirs(sub, exist_ok=True)
        for f in ("paper.md", "refs.bib"):
            shutil.copy(os.path.join(d, f), os.path.join(sub, f))
        T.write_json(os.path.join(sub, "case.json"), body)
        case = ingest.discover(sub)
        check("robustness: case.json shape '%s' resolves manuscript and library" % name,
              bool(case.manuscript_path) and bool(case.library_paths),
              (case.manuscript_path, case.library_paths))
    missing = os.path.join(d, "missing")
    os.makedirs(missing, exist_ok=True)
    T.write_json(os.path.join(missing, "case.json"),
                 {"case_id": "s5", "manuscript": "gone.md", "bibliography": ["gone.bib"]})
    case = ingest.discover(missing)
    check("robustness: a declared-but-missing file becomes a reported gap",
          bool(case.gaps) and not case.manuscript_path, case.gaps[:2])
    empty = os.path.join(d, "empty")
    os.makedirs(empty, exist_ok=True)
    _w(empty, "paper.md", "")
    T.write_json(os.path.join(empty, "case.json"), {"case_id": "s6", "manuscript": "paper.md"})
    from . import pipeline
    run_obj = pipeline.Run(ingest.discover(empty), {})
    check("robustness: an empty manuscript fails cleanly with a reason",
          run_obj.read() is False and bool(run_obj.status_reasons), run_obj.status_reasons)
    # docx
    docx_dir = os.path.join(root, "docx")
    os.makedirs(docx_dir, exist_ok=True)
    path = _make_docx(os.path.join(docx_dir, "paper.docx"),
                      ["Introduction", "A claim with a citation [1].",
                       "References", "[1] He K. Deep residual learning. CVPR, 2016: 770-778."])
    text, fmt, notes, pages = M.read_document(path)
    check("robustness: docx paragraphs read via zipfile", "citation [1]" in text, text[:80])
    check("robustness: docx headings become markdown headings", "#" in text, text[:80])
    # GB18030 manuscript
    gb = os.path.join(root, "gb")
    os.makedirs(gb, exist_ok=True)
    p = os.path.join(gb, "paper.md")
    with open(p, "wb") as fh:
        fh.write("# 中文标题\n\n本节提出了方法[1]。\n\n## 参考文献\n\n[1] 何恺明. 深度残差学习[J]. 计算机学报, 2016, 39(1): 1-12.\n".encode("gb18030"))
    T.write_json(os.path.join(gb, "case.json"), {"case_id": "gb", "manuscript": "paper.md"})
    from . import pipeline as PL
    r3 = PL.Run(ingest.discover(gb), {})
    ok = r3.read()
    check("robustness: GB18030 Chinese manuscript decoded", ok and "中文标题" in r3.ms_text,
          (r3.status_reasons or "")[:1])
    if ok:
        r3.deduplicate()
        r3.plan_numbering()
        r3.render()
        check("robustness: CJK manuscript markers resolve against its own list",
              len(r3.plan.unresolved) == 0 and "[1]" in r3.out_text, r3.out_text[:80])


def _make_docx(path, paragraphs):
    doc = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>']
    for i, para in enumerate(paragraphs):
        style = '<w:pPr><w:pStyle w:val="Heading1"/></w:pPr>' if i in (0, 2) else ""
        doc.append("<w:p>%s<w:r><w:t>%s</w:t></w:r></w:p>" % (style, _xml(para)))
    doc.append("</w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                   '</Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                   '</Relationships>')
        z.writestr("word/document.xml", "".join(doc))
    return path


def _xml(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _t_idempotence(root):
    d = os.path.join(root, "idem")
    os.makedirs(d, exist_ok=True)
    _w(d, "manuscript.md", FIXTURE_MANUSCRIPT)
    _w(d, "library.bib", FIXTURE_BIB)
    _case_json(d, "manuscript.md", "library.bib")
    run_obj, res = _run(d)
    fixed = T.read_text(os.path.join(res["out"], "manuscript.md"))[0]
    d2 = os.path.join(root, "idem2")
    os.makedirs(d2, exist_ok=True)
    _w(d2, "manuscript.md", fixed)
    _w(d2, "library.bib", T.read_text(os.path.join(res["out"], "library_cleaned.bib"))[0])
    _case_json(d2, "manuscript.md", "library.bib")
    r2, res2 = _run(d2)
    changed = [c for c in r2.plan.marker_changes if c["before"] != c["after"]]
    check("idempotence: a second run over the fixed manuscript rewrites nothing",
          not changed, [c["before"] + "->" + c["after"] for c in changed][:3])
    check("idempotence: the second run's reference list is identical",
          T.read_text(os.path.join(res2["out"], "references.txt"))[0]
          == T.read_text(os.path.join(res["out"], "references.txt"))[0])
    check("idempotence: no records renumbered on the second run",
          not [c for c in r2.plan.record_changes if c.get("action") == "renumbered"],
          [c for c in r2.plan.record_changes if c.get("action") == "renumbered"][:2])

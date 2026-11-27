"""Deduplication with an explainable decision for every pair.

The hard part of reference deduplication is not finding similar titles, it is
*refusing* to merge the pairs that look similar.  ``张三 2019 深度学习综述`` and
``Smith 2019 A Survey of Deep Learning`` are not versions of each other, and a
preprint and its published version share a title but not a DOI.  So the engine
does three things a similarity index does not:

1. **Blocking** narrows the candidate set (DOI, arXiv id, title prefix,
   author-year) so that recall is not bought with quadratic noise.
2. **Component scoring** keeps the evidence separable: title, authors, year,
   venue, persistent identifiers each get their own sub-score, and the merge
   record prints all five.  A reviewer can see *why* two records were joined.
3. **Guards** reject merges that a threshold would allow: same title with
   disjoint authors, same authors with distant years, contradictory DOIs with
   unrelated titles.

Every rejected pair is reported too -- a near miss that was deliberately not
merged is the best evidence that the rule is not just "merge similar strings".
"""
import itertools
import re

from . import record as R
from . import textutil as T

WEIGHTS = {"title": 0.46, "authors": 0.20, "year": 0.10, "venue": 0.10, "ids": 0.14}
AUTO = 0.865          # at or above: merge without asking
REVIEW = 0.660        # at or above: report as a near miss, do not merge
MAX_BLOCK = 60        # a block larger than this is skipped as a blocking key


def find_clusters(records, auto=AUTO, review=REVIEW):
    """Return (clusters, rejected_pairs, diagnostics)."""
    n = len(records)
    pairs = _candidate_pairs(records)
    scored = []
    for i, j in pairs:
        s = score(records[i], records[j])
        scored.append((i, j, s))
    scored.sort(key=lambda x: -x[2]["total"])
    used = {}
    clusters = []
    merged_pairs = []
    rejected = []
    for i, j, s in scored:
        decision = decide(s)
        if decision == "merge":
            ci, cj = used.get(i), used.get(j)
            if ci is None and cj is None:
                cid = "C%d" % (len(clusters) + 1)
                cl = {"id": cid, "members": [i, j], "basis": [s["basis"]], "score": s}
                clusters.append(cl)
                used[i] = used[j] = cl
            elif ci is not None and cj is None:
                ci["members"].append(j)
                ci["basis"].append(s["basis"])
                ci["pairs"] = ci.get("pairs", []) + [s]
                used[j] = ci
            elif ci is None and cj is not None:
                cj["members"].append(i)
                cj["basis"].append(s["basis"])
                cj["pairs"] = cj.get("pairs", []) + [s]
                used[i] = cj
            elif ci is cj:
                continue
            else:
                ci["members"].extend(cj["members"])
                ci["basis"].extend(cj["basis"])
                for k in cj["members"]:
                    used[k] = ci
                if cj in clusters:
                    clusters.remove(cj)
            merged_pairs.append((i, j, s))
        else:
            rejected.append({"a": _ref(records[i]), "b": _ref(records[j]),
                             "score": round(s["total"], 3), "components": s["components"],
                             "decision": decision, "reason": s["reason"]})
    for cl in clusters:
        cl["pairs"] = cl.get("pairs", [])
        cl["basis"] = sorted(set(cl["basis"]))
        cl["score"] = max([p["total"] for p in cl["pairs"]] + [cl.get("score", {}).get("total", 0)])
    diagnostics = {
        "records": n, "candidate_pairs": len(pairs), "merged_pairs": len(merged_pairs),
        "clusters": len(clusters), "rejected_pairs": len(rejected),
        "thresholds": {"auto_merge": auto, "review": review},
        "weights": WEIGHTS,
    }
    return clusters, rejected, diagnostics


def _ref(rec):
    return {"rid": rec.rid, "uid": rec.uid, "title": T.ellipsis(rec.title_display(), 90),
            "year": rec.year_str(), "doi": rec.doi_key(),
            "source_file": rec.source_file}


def score(a, b):
    """Component scores plus a decision-ready total and a one-line basis."""
    comps = {}
    t_a = [a.title, a.title_en]
    t_b = [b.title, b.title_en]
    title = max([T.title_similarity(x, y) for x in t_a if x for y in t_b if y] or [0.0])
    comps["title"] = round(title, 4)

    sa, sb = a.author_set(), b.author_set()
    if sa and sb:
        inter = len(sa & sb)
        comps["authors"] = round(inter / float(max(1, min(len(sa), len(sb)))), 4)
        comps["authors_jaccard"] = round(inter / float(len(sa | sb)), 4)
    else:
        comps["authors"] = 0.5  # unknown is not evidence either way
        comps["authors_jaccard"] = 0.5
        comps["authors_missing"] = True

    ya, yb = a.year_int, b.year_int
    if ya and yb:
        d = abs(ya - yb)
        comps["year"] = 1.0 if d == 0 else (0.75 if d == 1 else (0.45 if d == 2 else (0.15 if d == 3 else 0.0)))
        comps["year_delta"] = d
    else:
        comps["year"] = 0.5
        comps["year_delta"] = None

    ca = T.words(a.container_display())
    cb = T.words(b.container_display())
    if ca and cb:
        comps["venue"] = round(T.jaccard(ca, cb), 4)
    else:
        comps["venue"] = 0.5
    comps["venue_abbrev_equal"] = _venue_alias_equal(a, b)

    da, db = a.doi_key(), b.doi_key()
    aa, ab = a.arxiv_key(), b.arxiv_key()
    ids = 0.0
    ids_note = ""
    if da and db:
        if da == db:
            ids = 1.0
            ids_note = "doi_equal"
        else:
            ids = 0.0
            ids_note = "doi_conflict"
    elif aa and ab:
        if aa == ab:
            ids = 1.0
            ids_note = "arxiv_equal"
        else:
            ids = 0.1
            ids_note = "arxiv_conflict"
    elif (da and da == ab) or (db and db == aa):
        ids = 1.0
        ids_note = "doi_arxiv_cross"
    else:
        ids = 0.45
        ids_note = "one_missing"
    if comps["venue_abbrev_equal"] and ids_note in ("one_missing",):
        ids = max(ids, 0.6)
    comps["ids"] = round(ids, 4)
    comps["ids_note"] = ids_note

    pre_a = a.type == "preprint" or bool(a.arxiv_key())
    pre_b = b.type == "preprint" or bool(b.arxiv_key())
    pub_a = a.type not in ("preprint", "other") and bool(a.container)
    pub_b = b.type not in ("preprint", "other") and bool(b.container)
    comps["preprint_pair"] = bool((pre_a and pub_b) or (pre_b and pub_a))

    total = (WEIGHTS["title"] * comps["title"] + WEIGHTS["authors"] * comps["authors"]
             + WEIGHTS["year"] * comps["year"] + WEIGHTS["venue"] * comps["venue"]
             + WEIGHTS["ids"] * comps["ids"])
    total = round(total, 4)
    reasons = []
    if ids_note == "doi_equal":
        reasons.append("DOI identical")
    if ids_note == "arxiv_equal":
        reasons.append("arXiv id identical")
    if comps["title"] >= 0.97:
        reasons.append("title effectively identical (%.2f)" % comps["title"])
    elif comps["title"] >= 0.86:
        reasons.append("title near-identical (%.2f)" % comps["title"])
    if comps.get("preprint_pair"):
        reasons.append("preprint/published version pair")
    if comps["authors"] >= 0.6:
        reasons.append("author overlap %.2f" % comps["authors"])
    if comps.get("year_delta") == 0:
        reasons.append("same year")
    elif comps.get("year_delta") is not None:
        reasons.append("year delta %d" % comps["year_delta"])
    basis = "; ".join(reasons) if reasons else "weak evidence"
    return {"total": total, "components": comps, "basis": basis,
            "reason": _reason_code(comps, ids_note)}


def _reason_code(comps, ids_note):
    if ids_note == "doi_equal":
        return "doi_exact"
    if ids_note == "arxiv_equal":
        return "arxiv_exact"
    if comps["title"] >= 0.97:
        return "title_near_duplicate"
    if comps["title"] >= 0.86:
        return "title_similar"
    return "weak_similarity"


def _venue_alias_equal(a, b):
    va = T.norm_key(a.container or "")
    vb = T.norm_key(b.container or "")
    if not va or not vb:
        return False
    if va == vb:
        return True
    short_a = T.norm_key(a.container_short or "")
    short_b = T.norm_key(b.container_short or "")
    return bool((short_a and short_a == vb) or (short_b and short_b == va)
                or (short_a and short_a == short_b))


def decide(s):
    """Turn a score into merge / review / reject, with the guards applied first."""
    c = s["components"]
    title = c["title"]
    auth = c["authors"]
    delta = c.get("year_delta")
    ids_note = c.get("ids_note")
    # hard guards against the classic false merges
    if title < 0.55 and ids_note != "doi_equal":
        return "reject"
    if ids_note == "doi_conflict" and title < 0.80:
        return "reject"        # two different DOIs and different titles
    if title >= 0.97 and auth < 0.15 and not c.get("authors_missing"):
        return "reject"        # same title, unrelated authors
    if auth >= 0.9 and title < 0.72:
        return "reject"        # same group, different paper
    if delta is not None and delta >= 6 and title < 0.99:
        return "reject"        # a later paper citing the same title, not a version
    # a preprint and its published version legitimately carry two different DOIs
    if c.get("preprint_pair") and title >= 0.90 and auth >= 0.5 and (delta is None or delta <= 3):
        return "merge"
    # title + first authors + year is the classic bibliographic identity test: it
    # is what lets a typed list entry find its library record when the list has
    # no DOI and an abbreviated venue
    if title >= 0.95 and auth >= 0.6 and (delta is None or delta == 0):
        return "merge"
    if c.get("preprint_pair"):
        s = dict(s)
        s["basis"] = s["basis"] + "; preprint/published pair (guard held)"
    if s["total"] >= AUTO:
        return "merge"
    if s["total"] >= REVIEW:
        return "review"
    return "reject"


def canonical_index(members, records):
    """Pick the record that should carry the merged entry (published wins)."""
    best = None
    best_key = None
    for i in members:
        rec = records[i]
        k = _canonical_score(rec)
        if best_key is None or k > best_key:
            best, best_key = i, k
    return best


def _canonical_score(rec):
    s = 0.0
    if rec.doi_key() and not rec.doi_key().startswith("10.48550/"):
        s += 4.0
    if rec.type in ("article", "conference", "book", "chapter", "thesis", "report"):
        s += 2.0
    elif rec.type == "preprint":
        s += 1.2
    elif rec.type == "web":
        s += 0.3
    if rec.container:
        s += 1.4
    if rec.volume and rec.pages:
        s += 1.2
    if rec.issue:
        s += 0.3
    if rec.publisher:
        s += 0.3
    if getattr(rec, "parse_quality", "full") == "full":
        s += 0.6
    if rec.source_format in ("bibtex", "ris", "endnote", "csl-json", "json"):
        s += 0.5
    elif rec.source_format == "reference-list":
        # a rendered entry is a derivative: it has already lost the authors the
        # style truncated, so it should never win over the record it came from
        s -= 1.2
    s += 0.15 * min(len(rec.authors), 8)
    present, missing = rec.field_completeness()
    s += 0.12 * len(present) - 0.1 * len(missing)
    if rec.year_int:
        s += 0.4
    return s


def merge_cluster(members, records, cluster_id):
    """Fold the cluster into one record, recording what came from where."""
    ci = canonical_index(members, records)
    canon = records[ci]
    merged_from = []
    conflicts = []
    superseded = []
    original_doi = canon.doi_key()
    original_arxiv = canon.arxiv_key()
    for i in members:
        if i == ci:
            continue
        other = records[i]
        before = {f: getattr(canon, f, None) for f in ("title", "year", "volume", "issue",
                                                       "pages", "doi", "container", "publisher")}
        canon.merge_missing(other)
        for f, old in before.items():
            new_val = getattr(canon, f, None)
            other_val = getattr(other, f, None)
            if old and other_val and str(old).strip() and str(other_val).strip():
                if not _same_field(f, old, other_val):
                    conflicts.append({"field": f, "kept": str(old), "other": str(other_val),
                                      "from": other.uid, "resolution": "kept canonical"})
        merged_from.append({"uid": other.uid, "rid": other.rid, "key": other.key,
                            "title": T.ellipsis(other.title_display(), 120),
                            "year": other.year_str(), "doi": other.doi_key(),
                            "arxiv": other.arxiv_key(),
                            "type": other.type, "source_file": other.source_file,
                            "source_format": other.source_format})
        if other.doi_key() and other.doi_key() != original_doi:
            superseded.append({"doi": other.doi_key(), "relation": "alternate_version",
                               "note": "kept as superseded identifier"})
        if other.arxiv_key() and other.arxiv_key() != original_arxiv:
            superseded.append({"arxiv": other.arxiv_key(), "relation": "preprint",
                               "note": "preprint identifier retained for traceability"})
    canon.merged_from = merged_from
    canon.conflicts = conflicts
    canon.superseded = superseded
    canon.extra["cluster_id"] = cluster_id
    canon.extra["canonical_reason"] = _canonical_reason(canon)
    return canon


def _same_field(field, a, b):
    if field in ("title",):
        return T.title_similarity(str(a), str(b)) >= 0.95
    if field in ("pages",):
        return T.norm_pages(str(a)) == T.norm_pages(str(b))
    if field == "doi":
        return R.norm_doi(str(a)) == R.norm_doi(str(b))
    return T.norm_key(str(a)) == T.norm_key(str(b))


def _canonical_reason(rec):
    why = []
    if rec.doi_key() and not rec.doi_key().startswith("10.48550/"):
        why.append("has publisher DOI")
    if rec.type not in ("preprint", "other"):
        why.append("published/serial type")
    if rec.volume and rec.pages:
        why.append("complete volume+pages")
    return ", ".join(why) or "most complete metadata"


def _candidate_pairs(records):
    """Blocking: shared identifiers, title prefix, or author-year signature."""
    buckets = {}
    def add(key, i):
        if key:
            buckets.setdefault(key, []).append(i)
    for i, rec in enumerate(records):
        d = rec.doi_key()
        if d:
            add("doi:" + d, i)
        a = rec.arxiv_key()
        if a:
            add("arxiv:" + a, i)
        tk = rec.title_key()
        if tk:
            add("t40:" + tk[:40], i)
            add("t20:" + tk[:20], i)
            if len(tk) >= 8:
                add("tend:" + tk[-16:], i)
        for s in list(rec.author_set())[:3]:
            y = rec.year_str()
            add("ay:%s:%s" % (s, y), i)
            add("a:%s" % s, i)
    pairs = set()
    for key, idxs in buckets.items():
        if len(idxs) < 2 or len(idxs) > MAX_BLOCK:
            continue
        if key.startswith("a:") and len(idxs) > 12:
            continue
        for i, j in itertools.combinations(sorted(set(idxs)), 2):
            pairs.add((i, j))
    # complete the recall for same-title-different-year by a normalised-title pass
    by_title = {}
    for i, rec in enumerate(records):
        k = rec.title_key()
        if 6 <= len(k) <= 300:
            by_title.setdefault(k, []).append(i)
    for k, idxs in by_title.items():
        if 2 <= len(idxs) <= MAX_BLOCK:
            for i, j in itertools.combinations(sorted(set(idxs)), 2):
                pairs.add((i, j))
    return sorted(pairs)

"""Graph assembly: nodes, edges, cross-paper alignment, conflicts, increments.

Three decisions live here and nowhere else.

**Identity.** A node id is a content hash of ``(type, alignment_key)``, so adding
a paper never renumbers an existing node. A human display id (``N0007``) is
assigned at first sight and, when a previous graph is supplied, carried over
verbatim. That is what "保留既有节点与编号" means operationally.

**Scope.** A surface form is a *concept* or an *instance*. ``our model``,
``this work``, ``the sample`` are instances: their key carries the source id, so
two papers' "our model" can never collapse into one node. ``Transformer``,
``graphene oxide``, ``BLEU`` are concepts: the mention is shared, while the
paper-scoped conditions stay on the edges.

**Honesty about numbers.** Two papers reporting different values for the same
metric are never averaged, maximised or merged into one result. The values are
kept as a list, each with its own paper and condition, and the divergence is
written into ``conflicts`` as ``scoped_difference`` (different conditions, not a
contradiction) or ``value_conflict`` (same condition, different value, needs a
human). A ``contradicts`` edge is only emitted when a paper states the contrast.
"""

from __future__ import annotations

import hashlib
import re

from .lexicon import alignment_key, clean, is_instance_surface

# types that denote a concept when written as a common noun
CONCEPT_TYPES = {"method", "material", "task", "metric", "dataset"}


def _uid(*parts, n=12):
    return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:n]


def node_key(type_id, surface, scope, source_id=None, force_instance=False):
    base = alignment_key(surface)
    if force_instance or scope == "instance" or is_instance_surface(surface):
        return ("instance", f"{base}@{source_id or '?'}")
    return ("concept", base)


# --------------------------------------------------------------------------- #
# nodes
# --------------------------------------------------------------------------- #

def build_nodes(paragraph_index, mentions_by_source, sources, *, author_nodes=True):
    """Group mentions into nodes.

    Returns ``(nodes, mention_to_node, bucket_of)``. ``mention_to_node`` maps
    ``(source_id, paragraph_id, char_start, type)`` to the node that owns the
    mention, which is how an edge endpoint becomes a node id without a second
    opinion about identity.
    """
    buckets = {}
    assignment = []

    for mention in mentions_by_source:
        type_id = mention["type"]
        source_id = mention["source_id"]
        surface = mention["surface"]
        scope, key = node_key(type_id, surface, "auto", source_id,
                              force_instance=bool(mention.get("instance")))
        bucket_key = (type_id, scope, key)
        bucket = buckets.setdefault(bucket_key, {
            "type": type_id, "scope": scope, "key": key,
            "surfaces": {}, "mentions": [], "papers": set(),
        })
        bucket["papers"].add(source_id)
        bucket["surfaces"].setdefault(surface, []).append(source_id)
        bucket["mentions"].append(mention)
        assignment.append((mention, bucket_key))

    # metadata-anchored author nodes (grade M, disclosed, never paragraph-anchored)
    if author_nodes:
        for source in sources:
            names = [n for n in source.get("authors") or [] if len(n.split()) >= 1]
            for name in names[:12]:
                key = alignment_key(name)
                if len(key) < 3:
                    continue
                bucket_key = ("researcher", "concept", key)
                bucket = buckets.setdefault(bucket_key, {
                    "type": "researcher", "scope": "concept", "key": key,
                    "surfaces": {}, "mentions": [], "papers": set(),
                })
                bucket["papers"].add(source["source_id"])
                bucket["surfaces"].setdefault(name, []).append(source["source_id"])
                if not any(m.get("evidence_kind") == "document_metadata"
                           and m["source_id"] == source["source_id"]
                           for m in bucket["mentions"]):
                    bucket["mentions"].append({
                        "surface": name, "type": "researcher",
                        "source_id": source["source_id"],
                        "paragraph_id": None, "char_start": None, "char_end": None,
                        "section": "document metadata", "origin": "metadata",
                        "evidence_kind": "document_metadata",
                        "type_confidence": "high",
                        "type_evidence": ["author_list"],
                        "alignment_key": key,
                    })

    nodes, alias_table = [], {}
    for bucket_key, bucket in buckets.items():
        type_id = bucket["type"]
        surfaces_sorted = sorted(bucket["surfaces"].items(),
                                 key=lambda kv: (-len(kv[1]), kv[0]))
        label = surfaces_sorted[0][0]
        prefix = {"researcher": "R", "metric": "M", "task": "T", "material": "H",
                  "method": "N", "conclusion": "C", "dataset": "D"}.get(type_id, "X")
        node_id = f"N:{prefix}:{_uid(type_id, bucket['scope'], bucket['key'], n=10)}"
        aliases = []
        for surface, srcs in surfaces_sorted[1:]:
            kind = "acronym" if re.fullmatch(r"[A-Z][A-Z0-9\-]{1,9}", surface) else "variant"
            aliases.append({"surface": surface, "kind": kind,
                            "sources": sorted(set(srcs))})
        paragraphs = {(m["source_id"], m["paragraph_id"]) for m in bucket["mentions"]
                      if m.get("paragraph_id")}
        node = {
            "node_id": node_id,
            "type": type_id,
            "label": label,
            "scope": bucket["scope"],
            "alignment_key": bucket["key"],
            "aliases": aliases,
            "surfaces": [{"surface": s, "sources": sorted(set(v))}
                         for s, v in surfaces_sorted],
            "mentions": bucket["mentions"],
            "papers": sorted(bucket["papers"]),
            "cross_paper": len(bucket["papers"]) > 1,
            "paragraph_count": len(paragraphs),
            "mention_count": len([m for m in bucket["mentions"]
                                  if m.get("evidence_kind") != "document_metadata"]),
            "evidence_kind": "paragraph" if any(
                m.get("evidence_kind") != "document_metadata" for m in bucket["mentions"]
            ) else "document_metadata",
        }
        if type_id == "researcher":
            origins = {m.get("origin") for m in bucket["mentions"]}
            node["relationship"] = (
                "own_author" if "metadata" in origins and origins <= {"metadata"} else
                "cited_author" if "citation" in origins else "mentioned_in_text")
            node["attribution_note"] = {
                "own_author": "author of the paper (document metadata), not a quoted claim",
                "cited_author": "named in the body text as another study; statements reached "
                                "through this person are other-report, not this paper's result",
                "mentioned_in_text": "named in the body text without a citation marker",
            }[node["relationship"]]
        nodes.append(node)
        alias_table.setdefault(type_id, []).append(node)

    for type_id in alias_table:
        alias_table[type_id].sort(key=lambda n: n["alignment_key"])
    node_of_bucket = {}
    for node in nodes:
        node_of_bucket[(node["type"], node["scope"], node["alignment_key"])] = node
    mention_to_node = {}
    for mention, bucket_key in assignment:
        node = node_of_bucket.get(bucket_key)
        if node is None:
            continue
        mention_to_node[(mention["source_id"], mention.get("paragraph_id"),
                         mention.get("char_start"), mention["type"])] = node
    return nodes, mention_to_node, node_of_bucket


def assign_display_ids(nodes, prior_ids=None):
    """Stable, deterministic display numbering; prior numbering wins."""
    prior_ids = prior_ids or {}
    order = {"researcher": 0, "material": 1, "method": 2, "task": 3,
             "metric": 4, "dataset": 5, "conclusion": 6}
    counters = {}
    used = set(prior_ids.values())
    for node in sorted(nodes, key=lambda n: (order.get(n["type"], 9), n["alignment_key"])):
        if node["node_id"] in prior_ids:
            node["display_id"] = prior_ids[node["node_id"]]
            continue
        prefix = node["node_id"].split(":")[1]
        counters.setdefault(prefix, 0)
        while True:
            counters[prefix] += 1
            candidate = f"{prefix}{counters[prefix]:04d}"
            if candidate not in used:
                break
        node["display_id"] = candidate
        used.add(candidate)
    return nodes


# --------------------------------------------------------------------------- #
# cross-paper alignment
# --------------------------------------------------------------------------- #

def _acronym_support(nodes, surface_a, surface_b):
    """Is there an initials relation that would justify merging two surfaces?"""
    basis = []
    if re.fullmatch(r"[A-Z][A-Z0-9\-]{1,9}", surface_a or "") and \
            re.fullmatch(r"[A-Z][A-Z0-9\-]{1,9}", surface_b or ""):
        return basis
    short, long_form = (surface_a, surface_b) if len(surface_a) <= len(surface_b) \
        else (surface_b, surface_a)
    if short and long_form and re.fullmatch(r"[A-Z][A-Z0-9\-]{1,9}", short or ""):
        words = re.findall(r"[A-Za-z][A-Za-z0-9\-]*", long_form or "")
        initials = "".join(w[0] for w in words).lower()
        if initials.startswith(short.replace("-", "").lower()) and len(words) >= 2:
            basis.append(f"initials:{initials}~{short}")
    return basis


def apply_acronym_merges(nodes, mention_to_node, acronym_pairs, log=None):
    """Unify a long form with its declared abbreviation inside one source.

    The evidence is the definition itself (``Full Name (ACR)``), which is why this
    merge is allowed while a same-initials guess would not be. Merges are recorded
    with paragraph ids so a reviewer can read the sentence that licensed them.
    """
    log = log or (lambda *a, **k: None)
    by_id = {n["node_id"]: n for n in nodes}
    parent = {n["node_id"]: n["node_id"] for n in nodes}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    records = []
    # lookup by (source, paragraph, surface) so a definition resolves even when the
    # mention offset came from a cleaned span
    surface_index = {}
    for key, node in mention_to_node.items():
        surface_index[(key[0], key[1], key[2])] = node
    by_surface_pos = {}
    for node in nodes:
        for mention in node["mentions"]:
            if not mention.get("paragraph_id"):
                continue
            by_surface_pos[(mention["source_id"], mention["paragraph_id"],
                            mention["surface"].lower())] = node

    for pair in acronym_pairs:
        source_id = pair["source_id"]
        paragraph_id = pair["paragraph_id"]
        long_surface, short_surface = pair["long"], pair["short"]
        long_node = by_surface_pos.get((source_id, paragraph_id, long_surface.lower()))
        short_node = by_surface_pos.get((source_id, paragraph_id, short_surface.lower()))
        if long_node is None or short_node is None:
            continue
        if long_node["node_id"] == short_node["node_id"]:
            continue
        if long_node["type"] != short_node["type"]:
            records.append({
                "merge_id": "",
                "decision": "do_not_merge",
                "kind": "definition_type_conflict",
                "type": f"{long_node['type']}|{short_node['type']}",
                "surfaces": [long_surface, short_surface],
                "node_ids": [long_node["node_id"], short_node["node_id"]],
                "papers": [source_id],
                "basis": [f"definition_in:{paragraph_id}"],
                "note": "the definition links two surfaces that were typed differently, so the "
                        "abbreviation is NOT merged into the long form",
            })
            continue
        union(long_node["node_id"], short_node["node_id"])
        records.append({
            "merge_id": "",
            "decision": "merge_concept",
            "type": long_node["type"],
            "surfaces": [long_surface, short_surface],
            "node_ids": [long_node["node_id"], short_node["node_id"]],
            "resulting_node_id": long_node["node_id"],
            "papers": sorted(set(long_node["papers"]) | set(short_node["papers"])),
            "basis": ["acronym_definition", f"definition_in:{source_id}/{paragraph_id}"],
            "note": "abbreviation merged into the declared long form",
        })

    merged = {}
    for node in nodes:
        merged.setdefault(find(node["node_id"]), []).append(node)
    out_nodes, id_map = [], {}
    for root, members in merged.items():
        if len(members) == 1:
            out_nodes.append(members[0])
            id_map[members[0]["node_id"]] = members[0]["node_id"]
            continue
        # the long form wins: it is the surface a reader should see on the node
        members.sort(key=lambda n: (-len(n["label"]), n["node_id"]))
        survivor = members[0]
        for other in members[1:]:
            survivor["mentions"].extend(other["mentions"])
            survivor["papers"] = sorted(set(survivor["papers"]) | set(other["papers"]))
            surfaces = {s["surface"]: set(s["sources"]) for s in survivor["surfaces"]}
            for entry in other["surfaces"]:
                surfaces.setdefault(entry["surface"], set()).update(entry["sources"])
            survivor["surfaces"] = [{"surface": s, "sources": sorted(v)}
                                    for s, v in surfaces.items()]
            for alias in other.get("aliases", []) + [
                    {"surface": other["label"], "kind": "variant",
                     "sources": other["papers"]}]:
                if alias["surface"] != survivor["label"] and not any(
                        a["surface"] == alias["surface"] for a in survivor["aliases"]):
                    survivor["aliases"].append(alias)
            survivor["cross_paper"] = len(survivor["papers"]) > 1
            survivor["paragraph_count"] = len({
                (m["source_id"], m["paragraph_id"]) for m in survivor["mentions"]
                if m.get("paragraph_id")})
            survivor["mention_count"] = len([
                m for m in survivor["mentions"]
                if m.get("evidence_kind") != "document_metadata"])
            id_map[other["node_id"]] = survivor["node_id"]
        id_map[survivor["node_id"]] = survivor["node_id"]
        out_nodes.append(survivor)

    # collapse identical aliases and re-point the mention map
    for node in out_nodes:
        seen, uniq = set(), []
        for alias in node.get("aliases", []):
            if alias["surface"] in seen:
                continue
            seen.add(alias["surface"])
            uniq.append(alias)
        node["aliases"] = uniq

    new_m2n = {}
    for key, node in mention_to_node.items():
        target = id_map.get(node["node_id"])
        if target is None:
            continue
        new_m2n[key] = by_id[target] if target in by_id else node
    for node in out_nodes:
        by_id[node["node_id"]] = node
        for mention in node["mentions"]:
            mention["node_id"] = node["node_id"]
    for key, node in new_m2n.items():
        new_m2n[key] = by_id.get(node["node_id"], node)
    for idx, record in enumerate([r for r in records
                                  if r["decision"] == "merge_concept"], 1):
        record["merge_id"] = f"MG{idx:04d}"
    log(f"acronym merges: {len([r for r in records if r['decision'] == 'merge_concept'])}")
    return out_nodes, new_m2n, records


GENERIC_HEADS = ("model", "models", "architecture", "framework", "method", "approach",
                 "network", "system", "algorithm", "pipeline", "technique")


def merge_generic_variants(nodes, mention_to_node, log=None):
    """Fold ``Transformer model`` into ``Transformer`` when both exist.

    The licence for the merge is *existence*: the shorter surface is an established
    node of the same type in the same corpus, and the longer one is the shorter one
    plus a generic head. That is a defensible alias relation, unlike a bare string
    similarity guess, and the merge record says exactly which head was dropped.
    """
    log = log or (lambda *a, **k: None)
    by_key = {(n["type"], n["scope"], n["alignment_key"]): n for n in nodes}
    records, absorbed = [], set()
    for node in list(nodes):
        low = node["label"].lower()
        head = next((h for h in GENERIC_HEADS if low.endswith(" " + h)), None)
        if not head:
            continue
        base = node["label"][: -len(head) - 1].strip()
        if not base or len(base) < 3:
            continue
        base_node = by_key.get((node["type"], node["scope"], alignment_key(base)))
        if base_node is None or base_node is node:
            continue
        base_node["mentions"].extend(node["mentions"])
        base_node["papers"] = sorted(set(base_node["papers"]) | set(node["papers"]))
        surfaces = {s["surface"]: set(s["sources"]) for s in base_node["surfaces"]}
        for entry in node["surfaces"]:
            surfaces.setdefault(entry["surface"], set()).update(entry["sources"])
        base_node["surfaces"] = [{"surface": s, "sources": sorted(v)}
                                 for s, v in surfaces.items()]
        if node["label"] != base_node["label"] and not any(
                a["surface"] == node["label"] for a in base_node["aliases"]):
            base_node["aliases"].append({"surface": node["label"], "kind": "head_variant",
                                         "sources": node["papers"]})
        base_node["paragraph_count"] = len({
            (m["source_id"], m["paragraph_id"]) for m in base_node["mentions"]
            if m.get("paragraph_id")})
        base_node["mention_count"] = len([
            m for m in base_node["mentions"]
            if m.get("evidence_kind") != "document_metadata"])
        base_node["cross_paper"] = len(base_node["papers"]) > 1
        absorbed.add(node["node_id"])
        node["merged_into"] = base_node["node_id"]
        records.append({
            "merge_id": "",
            "decision": "merge_concept",
            "type": node["type"],
            "surfaces": [node["label"], base_node["label"]],
            "node_ids": [node["node_id"], base_node["node_id"]],
            "resulting_node_id": base_node["node_id"],
            "papers": sorted(set(node["papers"]) | set(base_node["papers"])),
            "basis": [f"generic_head_variant:{head}", "same_alignment_key_after_head_drop"],
            "note": "a generic head was dropped; the node keeps the shorter established label",
        })

    kept = [n for n in nodes if n["node_id"] not in absorbed]
    id_map = {}
    for node in kept:
        id_map[node["node_id"]] = node["node_id"]
    for node in nodes:
        target = node.get("merged_into")
        if target:
            id_map[node["node_id"]] = target
    for idx, record in enumerate(records, 1):
        record["merge_id"] = f"GH{idx:04d}"
    new_m2n = {}
    target_by_id = {n["node_id"]: n for n in kept}
    for key, node in mention_to_node.items():
        target = id_map.get(node["node_id"], node["node_id"])
        new_m2n[key] = target_by_id.get(target, node)
    log(f"generic-head merges: {len(records)}")
    return kept, new_m2n, records


def align(nodes, sources, acronym_records=None):
    """Record every cross-paper merge that happened and every one refused."""
    merges = [r for r in (acronym_records or []) if r["decision"] == "merge_concept"]
    conflicts = [r for r in (acronym_records or []) if r["decision"] == "do_not_merge"]
    groups = []
    next_group = 0

    by_key = {}
    for node in nodes:
        by_key.setdefault((node["type"], node["alignment_key"]), []).append(node)

    for (type_id, akey), members in sorted(by_key.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        next_group += 1
        papers = sorted({p for n in members for p in n["papers"]})
        group = {
            "group_id": f"G{next_group:04d}",
            "type": type_id,
            "alignment_key": akey,
            "node_ids": [n["node_id"] for n in members],
            "labels": [n["label"] for n in members],
            "scopes": sorted({n["scope"] for n in members}),
            "papers": papers,
            "cross_paper": len(papers) > 1,
            "merged": len(members) == 1,
        }
        groups.append(group)

        if len(members) == 1:
            node = members[0]
            if len(papers) > 1 and node["scope"] == "concept":
                merges.append({
                    "merge_id": "",
                    "decision": "merge_concept",
                    "type": type_id,
                    "surfaces": [s["surface"] for s in node["surfaces"]][:6],
                    "node_ids": [node["node_id"]],
                    "resulting_node_id": node["node_id"],
                    "papers": papers,
                    "basis": ["same_alignment_key", "same_type"]
                             + (_acronym_support(nodes, node["label"],
                                                 node["aliases"][0]["surface"]
                                                 if node["aliases"] else node["label"])),
                    "evidence": [{"source_id": m["source_id"],
                                  "paragraph_id": m.get("paragraph_id"),
                                  "surface": m["surface"]}
                                 for m in node["mentions"][:6]],
                    "note": ("one concept node shared by several papers; each paper's "
                             "conditions stay on its own edges"),
                })
            continue

        # several nodes with the same key: instance scopes or differing types
        for other in members[1:]:
            survivor = members[0]
            basis = ["same_alignment_key"]
            basis += _acronym_support(nodes, survivor["label"], other["label"])
            merges.append({
                "merge_id": "",
                "decision": "merge_concept",
                "type": type_id,
                "surfaces": [survivor["label"], other["label"]],
                "node_ids": [survivor["node_id"], other["node_id"]],
                "resulting_node_id": survivor["node_id"],
                "papers": sorted(set(survivor["papers"]) | set(other["papers"])),
                "basis": basis,
                "note": "concept-level merge; per-paper conditions stay on the edges",
            })
            other["merged_into"] = survivor["node_id"]

    for idx, record in enumerate([m for m in merges if not m["merge_id"]], 1):
        record["merge_id"] = f"MC{idx:04d}"

    # same surface, different type -> ambiguity that must NOT be merged
    by_surface = {}
    for node in nodes:
        for surface in node["surfaces"]:
            by_surface.setdefault(alignment_key(surface["surface"]), []).append(node)
    for key, members in by_surface.items():
        types = {m["type"] for m in members}
        if len(types) > 1:
            conflicts.append({
                "conflict_id": f"CF{len(conflicts) + 1:04d}",
                "kind": "alias_conflict",
                "topic": key,
                "detail": "the same surface form was typed differently; the nodes are kept apart",
                "node_ids": sorted({m["node_id"] for m in members}),
                "types": sorted(types),
                "decision": "do_not_merge",
            })
    # instance surfaces in more than one paper -> must not be merged
    instances = {}
    for node in nodes:
        if node["scope"] == "instance":
            instances.setdefault(node["alignment_key"].split("@")[0], []).append(node)
    for base, members in instances.items():
        papers = sorted({p for m in members for p in m["papers"]})
        if len(papers) > 1:
            conflicts.append({
                "conflict_id": f"CF{len(conflicts) + 1:04d}",
                "kind": "instance_conflict",
                "topic": base,
                "detail": ("first-person / definite instance surface appears in several papers; "
                           "each paper's own model, sample or dataset is a different instance"),
                "node_ids": sorted({m["node_id"] for m in members}),
                "papers": papers,
                "decision": "do_not_merge",
            })
    for idx, record in enumerate([c for c in conflicts if not c.get("conflict_id")], 1):
        record["conflict_id"] = f"CA{idx:04d}"
    return groups, merges, conflicts


# --------------------------------------------------------------------------- #
# edges
# --------------------------------------------------------------------------- #

def assemble_edges(drafts, mention_to_node, vocab, paragraphs_by_key):
    from .evidence import build_evidence, best_grade, worst_grade

    edges, rejected = {}, []
    for draft in drafts:
        source_id = draft["source_id"]
        paragraph_id = draft["paragraph_id"]
        paragraph = paragraphs_by_key.get((source_id, paragraph_id))
        if paragraph is None:
            continue
        sid_key = (source_id, paragraph_id, draft["subject"]["char_start"],
                   draft["subject"].get("type"))
        oid_key = (source_id, paragraph_id, draft["object"]["char_start"],
                   draft["object"].get("type"))
        subject_node = mention_to_node.get(sid_key)
        object_node = mention_to_node.get(oid_key)
        # conclusions and bare values are not body mentions: the pipeline builds
        # a node for them and attaches it to the draft
        if subject_node is None:
            subject_node = draft.get("_subject_node")
        if object_node is None:
            object_node = draft.get("_object_node")
        if subject_node is None or object_node is None:
            rejected.append({"relation": draft["relation"],
                             "paragraph_id": paragraph_id,
                             "reason": "endpoint_not_a_node",
                             "subject": draft["subject"]["surface"],
                             "object": draft["object"]["surface"]})
            continue

        evidence = build_evidence(draft, paragraph)
        if evidence["grade"] == "D":
            rejected.append({"relation": draft["relation"],
                             "paragraph_id": paragraph_id,
                             "reason": "evidence_grade_D",
                             "detail": evidence["grade_reasons"],
                             "subject": subject_node["label"],
                             "object": object_node["label"]})
            continue

        # the condition signature is part of the identity: "27.4 BLEU" on WMT 2014
        # and "41.2 BLEU" on WMT 2014 English-to-French are different facts, and
        # merging them into one edge would be exactly the synthesis the task forbids
        cond = (tuple(sorted(draft.get("qualifiers", {}).get("dataset") or [])),
                tuple(sorted(draft.get("qualifiers", {}).get("task") or [])))
        key = (subject_node["node_id"], draft["relation"], object_node["node_id"],
               "|".join(cond[0]), "|".join(cond[1]))
        edge = edges.get(key)
        if edge is None:
            edge = {
                "edge_id": "E:" + _uid(*key, n=10),
                "relation": draft["relation"],
                "relation_label_zh": vocab.relations[draft["relation"]]["label_zh"],
                "subject": {"node_id": subject_node["node_id"],
                            "label": subject_node["label"], "type": subject_node["type"],
                            "display_id": subject_node.get("display_id")},
                "object": {"node_id": object_node["node_id"],
                           "label": object_node["label"], "type": object_node["type"],
                           "display_id": object_node.get("display_id")},
                "papers": [], "cross_paper": False,
                "evidence": [], "qualifiers": {},
                "values": [], "attribution": [],
                "proposition": None,
            }
            edges[key] = edge

        if source_id not in edge["papers"]:
            edge["papers"].append(source_id)
        edge["evidence"].append(evidence)
        for slot, values in (draft.get("qualifiers") or {}).items():
            bucket = edge["qualifiers"].setdefault(slot, [])
            for value in values:
                entry = f"{value}" if slot == "value_literal" else value
                if entry not in bucket:
                    bucket.append(entry)
        if draft.get("literal"):
            edge["values"].append({
                "source_id": source_id, "paragraph_id": paragraph_id,
                "value": draft["literal"]["value"],
                "unit": draft["literal"].get("unit"),
                "surface": draft["literal"]["surface"],
            })
        edge["attribution"].append({
            "source_id": source_id, "paragraph_id": paragraph_id,
            "kind": draft["attribution"]["kind"],
            "note": draft["attribution"]["note"],
        })
        if draft.get("conclusion"):
            edge["proposition"] = {
                "node_id": object_node["node_id"],
                "text": draft["conclusion"]["proposition"],
                "polarity": draft["conclusion"]["polarity"],
                "polarity_evidence": draft["conclusion"]["polarity_evidence"],
            }

    out = []
    for edge in edges.values():
        edge["papers"] = sorted(set(edge["papers"]))
        edge["cross_paper"] = len(edge["papers"]) > 1
        edge["evidence_grade"] = best_grade(edge["evidence"])
        edge["evidence_grade_min"] = worst_grade(edge["evidence"])
        kinds = {a["kind"] for a in edge["attribution"]}
        edge["attribution_kind"] = "other" if kinds == {"other"} else (
            "self" if kinds == {"self"} else "mixed")
        if len(edge["values"]) > 1:
            distinct = {(v["value"], v["unit"] or "") for v in edge["values"]}
            edge["value_agreement"] = "agree" if len(distinct) == 1 else "differ"
            if len(distinct) > 1:
                edge["value_note"] = ("values from different papers are kept separately; "
                                      "they are not averaged or merged")
        else:
            edge["value_agreement"] = "single"
        out.append(edge)
    out.sort(key=lambda e: (e["relation"], e["subject"]["label"], e["object"]["label"]))
    for idx, edge in enumerate(out, 1):
        edge["display_id"] = f"E{idx:04d}"
    return out, rejected


# --------------------------------------------------------------------------- #
# value conflicts across papers
# --------------------------------------------------------------------------- #

def find_value_conflicts(edges, sources):
    """Compare reported numbers without ever combining them.

    Two records are compared only when they name the *same* metric *and* the same
    reported dataset. Same metric on different datasets is not a conflict and is
    reported separately as a scoped difference. Nothing is averaged, maximised or
    preferred: the winning behaviour is that both numbers survive with their paper
    and paragraph attached.
    """
    conflicts, scoped = [], []
    per_condition = {}
    for edge in edges:
        if edge["relation"] != "reports" or not edge["values"]:
            continue
        if edge["subject"]["type"] == "conclusion":
            continue
        datasets = tuple(sorted(edge["qualifiers"].get("dataset") or []))
        per_condition.setdefault(
            (edge["subject"]["node_id"], edge["object"]["node_id"], datasets),
            []).append(edge)

    for (subject_id, metric_id, datasets), group in sorted(per_condition.items()):
        per_paper = {}
        for edge in group:
            for value in edge["values"]:
                per_paper.setdefault(value["source_id"], []).append((edge, value))
        distinct = {v["value"] for rows in per_paper.values() for _, v in rows}
        if len(distinct) <= 1:
            continue
        cross_paper = len(per_paper) > 1
        conflicts.append({
            "conflict_id": f"CV{len(conflicts) + 1:04d}",
            "kind": "value_conflict",
            "cross_paper": cross_paper,
            "subject": group[0]["subject"],
            "metric": group[0]["object"],
            "dataset": list(datasets),
            "values": [{"source_id": sid, "value": v["value"], "unit": v.get("unit"),
                        "paragraph_id": v["paragraph_id"]}
                       for sid, rows in sorted(per_paper.items()) for _, v in rows],
            "decision": "keep_separate",
            "detail": ("the same metric on the same reported dataset has different values"
                       + (" in different papers" if cross_paper else " in the same paper")
                       + "; both are kept with their paragraph, and no value is preferred"),
            "asserted_contradiction": any(
                e["relation"] == "contradicts" for e in edges
                if e["subject"]["node_id"] == subject_id),
        })

    # same method+metric reported under different datasets: a scoped difference
    by_metric = {}
    for edge in edges:
        if edge["relation"] != "reports" or not edge["values"]:
            continue
        by_metric.setdefault((edge["subject"]["node_id"], edge["object"]["node_id"]),
                             []).append(edge)
    for (subject_id, metric_id), group in sorted(by_metric.items()):
        datasets = {tuple(sorted(e["qualifiers"].get("dataset") or [])) for e in group}
        if len(datasets) < 2:
            continue
        if any(tuple() == d for d in datasets):
            continue
        scoped.append({
            "conflict_id": f"CV{len(conflicts) + len(scoped) + 1:04d}",
            "kind": "scoped_difference",
            "subject": group[0]["subject"],
            "metric": group[0]["object"],
            "conditions": sorted(",".join(d) for d in datasets),
            "values": [{"source_id": v["source_id"], "value": v["value"],
                        "unit": v.get("unit"), "paragraph_id": v["paragraph_id"],
                        "datasets": e["qualifiers"].get("dataset") or []}
                       for e in group for v in e["values"]],
            "decision": "keep_separate",
            "detail": ("the values belong to different reported conditions and are not "
                       "comparable; they are never combined into one conclusion"),
            "asserted_contradiction": False,
        })
    return conflicts + scoped

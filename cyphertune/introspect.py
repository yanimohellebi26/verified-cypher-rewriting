"""Schema of an existing Neo4j database, as needed by the verifier and the prompts.

Node kinds are the label combinations present in the data (named after their most specific label), with property
types; relationship kinds are the (type, source kinds, target kinds) seen in a sample of each type. Nothing else is
assumed: in particular no cardinality (a rewrite may not rely on "each person has exactly one city").
"""
from __future__ import annotations

import collections

from verifier.schema import Schema

TYPES = {"String": Schema.STR, "Long": Schema.INT, "Integer": Schema.INT, "DateTime": Schema.DT,
         "LocalDateTime": Schema.DT, "Date": Schema.DATE, "StringArray": Schema.STRLIST, "Double": Schema.FLOAT,
         "Float": Schema.FLOAT, "Boolean": Schema.BOOL}


def _ptype(types: list[str] | None) -> str | None:
    for t in types or []:
        if t in TYPES:
            return TYPES[t]
    return None


def introspect(session, sample: int = 20000, notes: str = "", index_text: str = "",
               unique_pairs: tuple = ()) -> Schema:
    combos: dict[tuple, dict] = collections.defaultdict(dict)
    for r in session.run("CALL db.schema.nodeTypeProperties() YIELD nodeLabels, propertyName, propertyTypes "
                         "RETURN nodeLabels, propertyName, propertyTypes"):
        key = tuple(sorted(r["nodeLabels"]))
        if not key:
            continue
        combos[key]
        t = _ptype(r["propertyTypes"])
        if r["propertyName"] and t:
            combos[key][r["propertyName"]] = t
    # kind name = the label of the combination that occurs in the fewest combinations
    freq = collections.Counter(l for c in combos for l in c)
    kind_of: dict[tuple, str] = {}
    node_kinds, kind_labels = {}, {}
    for combo, props in combos.items():
        name = min(combo, key=lambda l: (freq[l], l))
        if name in node_kinds:                 # e.g. {A} and {A, B} with B also elsewhere: name the second "A:B"
            name = ":".join(combo)
        kind_of[combo] = name
        node_kinds[name] = (tuple(l for l in combo if l != name), props)
        kind_labels[name] = list(combo)

    rel_props: dict[str, dict] = collections.defaultdict(dict)
    for r in session.run("CALL db.schema.relTypeProperties() YIELD relType, propertyName, propertyTypes "
                         "RETURN relType, propertyName, propertyTypes"):
        typ = r["relType"].strip(":`")
        t = _ptype(r["propertyTypes"])
        rel_props[typ]
        if r["propertyName"] and t:
            rel_props[typ][r["propertyName"]] = t
    rel_kinds = []
    for typ, props in rel_props.items():
        pairs = collections.defaultdict(set)
        for name, combo in kind_labels.items():
            label = name if name in combo else combo[0]
            # the count store answers (:Label)-[:TYPE]->() instantly
            n = session.run(f"MATCH (:`{label}`)-[r:`{typ}`]->() RETURN count(r) AS n").single()["n"]
            if not n:
                continue
            q = (f"MATCH (a:`{label}`)-[r:`{typ}`]->(b) WITH labels(a) AS la, labels(b) AS lb LIMIT $n "
                 "RETURN DISTINCT la, lb")
            for r in session.run(q, n=sample):
                sa, sb = kind_of.get(tuple(sorted(r["la"]))), kind_of.get(tuple(sorted(r["lb"])))
                if sa and sb:
                    pairs[sa].add(sb)
        # group sources that share the same target set, as in a hand-written schema
        by_targets = collections.defaultdict(list)
        for s, ts in pairs.items():
            by_targets[tuple(sorted(ts))].append(s)
        for ts, ss in by_targets.items():
            rel_kinds.append((typ, tuple(sorted(ss)), ts, props))

    schema = Schema(node_kinds, rel_kinds, describe(node_kinds, kind_labels, rel_kinds, index_text, notes, unique_pairs))
    schema.kind_labels = kind_labels
    schema.unique_pairs = set(unique_pairs)
    return schema


def describe(node_kinds, kind_labels, rel_kinds, index_text: str, notes: str, unique_pairs=()) -> str:
    lines = ["Graph schema (read from the database; only what is listed here may be assumed)", "",
             "Node kinds (label combinations present in the data) and property types"]
    for k, (extra, props) in sorted(node_kinds.items()):
        labels = ":".join(kind_labels.get(k, [k, *extra]))
        lines.append(f"- ({labels}): " + (", ".join(f"{p} ({t})" for p, t in sorted(props.items())) or "no properties"))
    lines += ["", "Relationship types in their stored direction, with property types"]
    for typ, ss, ts, props in rel_kinds:
        p = f" {{{', '.join(f'{k} ({t})' for k, t in sorted(props.items()))}}}" if props else ""
        lines.append(f"- ({'|'.join(ss)})-[:{typ}{p}]->({'|'.join(ts)})")
    lines += ["", "No cardinality is declared: a node may have any number of relationships of each type, including "
                  "zero, several, and parallel relationships to the same node."]
    if unique_pairs:
        lines.append("Declared constraint: at most one relationship of type " + ", ".join(sorted(unique_pairs)) +
                     " between two nodes (in either direction).")
    if index_text:
        lines += ["", "Indexes", index_text]
    if notes:
        lines += ["", "Notes from the database owner", notes.strip()]
    return "\n".join(lines)

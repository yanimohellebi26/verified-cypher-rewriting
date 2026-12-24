"""Integrity constraints that hold on the target database, mined from the data.

The declared schema of a property-graph database rarely states cardinalities or keys, but rewrites written by people
and by language models silently rely on them ("a comment replies to one message", "tag names are unique"). CypherTune
mines the candidates from the data and lets the user confirm them; verification then only explores graphs that satisfy
the confirmed constraints. A rewrite that is correct only under such a constraint is reported with that dependency.

Constraint kinds (all are "at most" constraints, so they only remove test graphs and never require extra data):
  out_one  (TYPE, kind)   every node of `kind` has at most one outgoing TYPE relationship
  in_one   (TYPE, kind)   every node of `kind` has at most one incoming TYPE relationship
  key      (kind, prop)   no two nodes of `kind` share a value of `prop`
  no_loop  TYPE           no TYPE relationship from a node to itself
  no_parallel TYPE        at most one TYPE relationship between two nodes in the same direction
"""
from __future__ import annotations

import dataclasses
import json


@dataclasses.dataclass
class Constraints:
    out_one: set = dataclasses.field(default_factory=set)
    in_one: set = dataclasses.field(default_factory=set)
    key: set = dataclasses.field(default_factory=set)
    no_loop: set = dataclasses.field(default_factory=set)
    no_parallel: set = dataclasses.field(default_factory=set)

    def describe(self) -> list[str]:
        out = []
        out += [f"- every {k} node has at most one outgoing :{t} relationship" for t, k in sorted(self.out_one)]
        out += [f"- every {k} node has at most one incoming :{t} relationship" for t, k in sorted(self.in_one)]
        out += [f"- {k}.{p} is unique among {k} nodes" for k, p in sorted(self.key)]
        if self.no_loop:
            out.append("- no relationship of type " + ", ".join(sorted(self.no_loop)) + " connects a node to itself")
        if self.no_parallel:
            out.append("- at most one relationship of type " + ", ".join(sorted(self.no_parallel))
                       + " from a node to another (no parallel relationships)")
        return out

    def to_json(self) -> str:
        return json.dumps({k: sorted(list(x) if isinstance(x, tuple) else x for x in v)
                           for k, v in dataclasses.asdict(self).items()}, indent=1)

    @classmethod
    def from_json(cls, text: str) -> "Constraints":
        d = json.loads(text)
        return cls(out_one={tuple(x) for x in d.get("out_one", [])}, in_one={tuple(x) for x in d.get("in_one", [])},
                   key={tuple(x) for x in d.get("key", [])}, no_loop=set(d.get("no_loop", [])),
                   no_parallel=set(d.get("no_parallel", [])))

    def union(self, other: "Constraints") -> "Constraints":
        return Constraints(*(getattr(self, f.name) | getattr(other, f.name) for f in dataclasses.fields(self)))


def apply(schema, c: "Constraints") -> None:
    """Use `c` for test-graph generation and state it in the schema text given to the language models."""
    schema.mined = c
    lines = c.describe()
    if lines:
        schema.text = schema.text + "\n\nConfirmed constraints (they hold on every database the query will run on)\n" + \
            "\n".join(lines)


def _label(schema, kind):
    labels = schema.labels_of(kind)
    return kind if kind in labels else labels[0]


def _only_kind(schema, kind) -> str:
    """WHERE clause that restricts a variable `a` to the exact label combination of `kind`."""
    labels = schema.labels_of(kind)
    cond = [f"a:`{l}`" for l in labels if l != _label(schema, kind)] + [f"size(labels(a)) = {len(labels)}"]
    return " WHERE " + " AND ".join(cond)


def mine(session, schema, timeout: float = 120.0, log=print) -> Constraints:
    from neo4j import Query
    c = Constraints()

    def one(q, **p):
        try:
            r = session.run(Query(q, timeout=timeout), p).single()
            return r[0] if r else None
        except Exception as e:  # too slow or unsupported: the constraint is simply not proposed
            log(f"  skipped ({type(e).__name__}): {q[:90]}")
            return None

    for typ, srcs, dsts, _ in schema.REL_KINDS:
        for k in srcs:
            if (typ, k) in c.out_one:
                continue
            lab = _label(schema, k)
            m = one(f"MATCH (a:`{lab}`){_only_kind(schema, k)} RETURN max(COUNT {{ (a)-[:`{typ}`]->() }})")
            if m is not None and m <= 1:
                c.out_one.add((typ, k))
        for k in dsts:
            if (typ, k) in c.in_one:
                continue
            lab = _label(schema, k)
            m = one(f"MATCH (a:`{lab}`){_only_kind(schema, k)} RETURN max(COUNT {{ (a)<-[:`{typ}`]-() }})")
            if m is not None and m <= 1:
                c.in_one.add((typ, k))
    for typ in sorted({r[0] for r in schema.REL_KINDS}):
        n = one(f"MATCH (a)-[r:`{typ}`]->(a) RETURN count(r)")
        if n == 0:
            c.no_loop.add(typ)
        n = one(f"MATCH (a)-[r:`{typ}`]->(b) WITH a, b, count(r) AS n WHERE n > 1 RETURN count(*)")
        if n == 0:
            c.no_parallel.add(typ)
    for k, (_, props) in schema.NODE_KINDS.items():
        lab = _label(schema, k)
        for p, t in props.items():
            if t not in ("str", "int"):
                continue
            r = None
            try:
                r = session.run(Query(f"MATCH (a:`{lab}`){_only_kind(schema, k)} AND a.`{p}` IS NOT NULL "
                                      f"RETURN count(*) AS n, count(DISTINCT a.`{p}`) AS d", timeout=timeout)).single()
            except Exception as e:
                log(f"  skipped key {k}.{p} ({type(e).__name__})")
            if r and r["n"] > 1 and r["n"] == r["d"]:
                c.key.add((k, p))
    return c

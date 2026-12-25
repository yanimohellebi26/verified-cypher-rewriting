"""Small property graphs: random schema-conforming generation (detector D3), hazard-aware mutations (D4),
loading into a scratch Neo4j database, and result comparison."""
from __future__ import annotations

import copy
import datetime as dt
import math
import random
import re
from dataclasses import dataclass, field

from .predicates import fitting, wanted_values
from .schema import ACTIVE as S

UTC = dt.timezone.utc


@dataclass
class Graph:
    nodes: list[dict] = field(default_factory=list)   # {"k": int, "kind": str, "props": {}}
    rels: list[dict] = field(default_factory=list)    # {"type": str, "src": int, "dst": int, "props": {}}

    def of(self, kind: str) -> list[dict]:
        return [n for n in self.nodes if n["kind"] == kind]

    def by_k(self) -> dict[int, dict]:
        return {n["k"]: n for n in self.nodes}

    def size(self) -> str:
        return f"{len(self.nodes)} nodes, {len(self.rels)} relationships"


# ---------------------------------------------------------------------------
# value pools derived from the query text and its parameters
def _durations(text: str) -> list[dt.timedelta]:
    out = [dt.timedelta(0)]
    for unit, n in re.findall(r"(days|hours|minutes|months)\s*:\s*(\d+)", text):
        n = int(n)
        out.append({"days": dt.timedelta(days=n), "hours": dt.timedelta(hours=n), "minutes": dt.timedelta(minutes=n),
                    "months": dt.timedelta(days=30 * n)}[unit])
    return out


@dataclass
class Pools:
    strings: list[str]
    datetimes: list[dt.datetime]
    ints: list[int]
    lists: list[list[str]]
    wanted: dict[str, list] = field(default_factory=dict)   # property -> values that the query compares it with

    @classmethod
    def from_query(cls, text: str, params: dict, rng: random.Random) -> "Pools":
        strings, dts, ints, lists = [], [], [], []
        for v in params.values():
            if isinstance(v, str):
                strings.append(v)
            elif isinstance(v, dt.datetime):
                dts.append(v)
            elif isinstance(v, dt.date):
                dts.append(dt.datetime(v.year, v.month, v.day, tzinfo=UTC))
            elif isinstance(v, bool):
                pass
            elif isinstance(v, int):
                ints.append(v)
            elif isinstance(v, list) and v and isinstance(v[0], str):
                lists.append(v)
                strings.extend(v)
        for q in re.findall(r"'([^']{1,40})'", text):
            strings.append(q)
        base = dts or [dt.datetime(2011, 6, 1, tzinfo=UTC)]
        boundary = []
        for d in base:
            for delta in _durations(text):
                for sign in (1, -1):
                    for eps in (dt.timedelta(0), dt.timedelta(milliseconds=1), dt.timedelta(days=1)):
                        boundary.append(d + sign * delta + eps)
                        boundary.append(d + sign * delta - eps)
        spread = [base[0] + dt.timedelta(days=rng.randint(-400, 400), seconds=rng.randint(0, 86399)) for _ in range(12)]
        return cls(strings or ["x"], sorted(set(boundary)) + spread, sorted(set(ints + [0, 1, 2, 10, 40, 80, 160])),
                   lists or [["en"]], wanted_values(text, params))


def _value(ptype: str, name: str, pools: Pools, rng: random.Random, boundary_bias: float):
    if name in pools.wanted and rng.random() < 0.5:
        exact = fitting(pools.wanted[name], ptype)
        if exact:
            return rng.choice(exact)
    if ptype == S.DT:
        if rng.random() < boundary_bias:
            return rng.choice(pools.datetimes[: max(1, len(pools.datetimes) - 12)])
        return rng.choice(pools.datetimes[-12:])
    if ptype == S.DATE:
        return rng.choice(pools.datetimes).date()
    if ptype == S.INT:
        if name == "length":
            return rng.choice([0, 10, 39, 40, 79, 80, 159, 160, 300] + pools.ints)
        return rng.choice(pools.ints)
    if ptype == S.STRLIST:
        return rng.choice(pools.lists)
    if ptype == S.FLOAT:
        return float(rng.choice(pools.ints)) + rng.choice([0.0, 0.5])
    if ptype == S.BOOL:
        return rng.random() < 0.5
    if name in ("content", "imageFile") and rng.random() < 0.3:
        return None
    return rng.choice(pools.strings + ["a", "b", "zz"])


# ---------------------------------------------------------------------------
def random_graph(pools: Pools, rng: random.Random, scale: float = 1.0, boundary_bias: float = 0.3) -> Graph:
    """D3: uniform random schema-conforming graph; every relationship kind gets 0-2 edges per source node."""
    g, k = Graph(), 0
    kinds = list(S.sizes)
    for kind, n in S.sizes.items():
        ids = fitting(pools.wanted.get("id", []), S.NODE_KINDS[kind][1].get("id", ""))   # each used at most once per kind
        rng.shuffle(ids)
        for i in range(max(1, round(n * scale))):
            props = {}
            for p, t in S.NODE_KINDS[kind][1].items():
                if p == "id" and t in (S.INT, S.STR):
                    v = 1000 * (kinds.index(kind) + 1) + i
                    props[p] = v if t == S.INT else f"id{v}"
                    if ids and rng.random() < 0.6:
                        props[p] = ids.pop()
                else:
                    v = _value(t, p, pools, rng, boundary_bias)
                    if v is not None:
                        props[p] = v
            g.nodes.append({"k": k, "kind": kind, "props": props})
            k += 1
    for typ, srcs, dsts, rprops in S.REL_KINDS:
        targets = [n for n in g.nodes if n["kind"] in dsts]
        if not targets:
            continue
        for s in (n for n in g.nodes if n["kind"] in srcs):
            for _ in range(rng.choice([0, 1, 1, 2])):
                t = rng.choice(targets)
                if t["k"] == s["k"]:
                    continue
                g.rels.append({"type": typ, "src": s["k"], "dst": t["k"],
                               "props": {p: _value(tt, p, pools, rng, boundary_bias) for p, tt in rprops.items()}})
    return g


# ---------------------------------------------------------------------------
# D4: hazard-aware mutations. Each returns a new graph or None when it does not apply.
def _rel_types(text: str) -> set[str]:
    return set(re.findall(r":\s*([A-Z][A-Z_]+)", text))


def _props(text: str) -> set[str]:
    return set(re.findall(r"\.([a-z][A-Za-z]+)", text))


def m_parallel(g, text, pools, rng):          # H8: duplicate a relationship of a type used by the query
    cand = [r for r in g.rels if r["type"] in _rel_types(text)]
    if not cand:
        return None
    g = copy.deepcopy(g)
    g.rels.append(copy.deepcopy(rng.choice(cand)))
    return g


def m_second_target(g, text, pools, rng):     # H7: break a to-one assumption (second relationship, other target)
    kinds = {(typ, s, d) for typ, ss, ds, _ in S.REL_KINDS for s in ss for d in ds if typ in _rel_types(text)}
    rng_list = list(kinds)
    rng.shuffle(rng_list)
    bk = g.by_k()
    for typ, s, d in rng_list:
        existing = [r for r in g.rels if r["type"] == typ and bk[r["src"]]["kind"] == s and bk[r["dst"]]["kind"] == d]
        if not existing:
            continue
        r = rng.choice(existing)
        others = [n for n in g.of(d) if n["k"] != r["dst"]]
        if not others:
            continue
        g = copy.deepcopy(g)
        g.rels.append({"type": typ, "src": r["src"], "dst": rng.choice(others)["k"], "props": copy.deepcopy(r["props"])})
        return g
    return None


def m_drop_rel(g, text, pools, rng):          # H3/H4: a node loses an (optional) relationship
    cand = [i for i, r in enumerate(g.rels) if r["type"] in _rel_types(text)]
    if not cand:
        return None
    g = copy.deepcopy(g)
    del g.rels[rng.choice(cand)]
    return g


def m_boundary(g, text, pools, rng):          # H6: a datetime equal to a parameter boundary
    used = _props(text)
    slots = [(n, p) for n in g.nodes for p, t in S.NODE_KINDS[n["kind"]][1].items() if t == S.DT and p in used]
    slots += [(r, "creationDate") for r in g.rels if "creationDate" in r["props"] and "creationDate" in used]
    if not slots:
        return None
    g2 = copy.deepcopy(g)
    obj, p = rng.choice(slots)
    target = next(x for x in (g2.nodes if "kind" in obj else g2.rels) if x == obj)
    target["props"][p] = rng.choice(pools.datetimes[: max(1, len(pools.datetimes) - 12)])
    return g2


def m_tie(g, text, pools, rng):               # H9/H12: copy a property value to another node of the same kind
    used = _props(text) - {"id"}
    kinds = [k for k in S.sizes if len(g.of(k)) > 1 and used & set(S.NODE_KINDS[k][1])]
    if not kinds:
        return None
    kind = rng.choice(kinds)
    p = rng.choice(sorted(used & set(S.NODE_KINDS[kind][1])))
    a, b = rng.sample(g.of(kind), 2)
    if p not in a["props"]:
        return None
    g = copy.deepcopy(g)
    next(n for n in g.nodes if n["k"] == b["k"])["props"][p] = copy.deepcopy(a["props"][p])
    return g


def m_null(g, text, pools, rng):              # H4: remove a property (null) or set it to the empty string
    used = _props(text) - {"id"}
    slots = [(n["k"], p) for n in g.nodes for p in n["props"] if p in used]
    if not slots:
        return None
    k, p = rng.choice(slots)
    g = copy.deepcopy(g)
    n = next(x for x in g.nodes if x["k"] == k)
    if rng.random() < 0.5 and isinstance(n["props"][p], str):
        n["props"][p] = ""
    else:
        del n["props"][p]
    return g


def m_chain(g, text, pools, rng):             # H10: a deep reply chain (variable-length patterns)
    if "*" not in text:
        return None
    g = copy.deepcopy(g)
    posts = g.of("Post")
    if not posts:
        return None
    parent = rng.choice(posts)
    k = max(n["k"] for n in g.nodes) + 1
    tmpl = rng.choice(g.of("Comment")) if g.of("Comment") else None
    for i in range(rng.choice([3, 25])):
        props = copy.deepcopy(tmpl["props"]) if tmpl else {}
        props["id"] = 900000 + k
        g.nodes.append({"k": k, "kind": "Comment", "props": props})
        g.rels.append({"type": "REPLY_OF", "src": k, "dst": parent["k"], "props": {"creationDate": props.get("creationDate")}})
        for r in [r for r in g.rels if r["src"] == (tmpl or {}).get("k") and r["type"] in ("HAS_TAG", "HAS_CREATOR")]:
            g.rels.append({"type": r["type"], "src": k, "dst": r["dst"], "props": copy.deepcopy(r["props"])})
        parent = {"k": k}
        k += 1
    return g


def m_cycle(g, text, pools, rng):             # H1/H5: reciprocal relationship (both directions) between two nodes
    cand = [r for r in g.rels if r["type"] in _rel_types(text)]
    bk = g.by_k()
    cand = [r for r in cand if any(r["type"] == t and bk[r["dst"]]["kind"] in ss and bk[r["src"]]["kind"] in ds
                                   for t, ss, ds, _ in S.REL_KINDS)]
    if not cand:
        return None
    r = rng.choice(cand)
    g = copy.deepcopy(g)
    g.rels.append({"type": r["type"], "src": r["dst"], "dst": r["src"], "props": copy.deepcopy(r["props"])})
    return g


MUTATIONS = {"parallel": m_parallel, "second_target": m_second_target, "drop_rel": m_drop_rel, "boundary": m_boundary,
             "tie": m_tie, "null": m_null, "chain": m_chain, "cycle": m_cycle}


def mutate(g: Graph, text: str, pools: Pools, rng: random.Random, steps: int) -> tuple[Graph, list[str]]:
    applied = []
    for _ in range(steps):
        names = list(MUTATIONS)
        rng.shuffle(names)
        for name in names:
            g2 = MUTATIONS[name](g, text, pools, rng)
            if g2 is not None:
                g, applied = g2, applied + [name]
                break
    return g, applied


# ---------------------------------------------------------------------------
def _neo_value(v):
    return v


def enforce_constraints(g: Graph) -> Graph:
    """Make a test graph satisfy the declared constraints: at most one relationship of a unique-pair type between two
    nodes (either direction); with `no_parallel`, at most one relationship of each type from a node to another; and the
    confirmed data constraints of `S.mined` (see cyphertune/constraints.py): no self-loops, no parallel relationships,
    at-most-one outgoing / incoming relationships, unique keys. Relationships that violate a constraint are dropped
    (first one kept); duplicate key values are made distinct. Applied to every test graph, whatever produced it."""
    unique = getattr(S, "unique_pairs", set())
    no_parallel = getattr(S, "no_parallel", False)
    mined = getattr(S, "mined", None)
    if not unique and not no_parallel and mined is None:
        return g
    kind = {n["k"]: n["kind"] for n in g.nodes}
    seen, kept = set(), []
    for r in g.rels:
        if mined is not None and r["type"] in mined.no_loop and r["src"] == r["dst"]:
            continue
        keys = []
        if r["type"] in unique:
            keys.append((r["type"], frozenset((r["src"], r["dst"]))))
        if no_parallel or (mined is not None and r["type"] in mined.no_parallel):
            keys.append((r["type"], r["src"], r["dst"]))
        if mined is not None:
            if (r["type"], kind.get(r["src"])) in mined.out_one:
                keys.append(("out", r["type"], r["src"]))
            if (r["type"], kind.get(r["dst"])) in mined.in_one:
                keys.append(("in", r["type"], r["dst"]))
        if any(k in seen for k in keys):
            continue
        seen.update(keys)
        kept.append(r)
    g.rels[:] = kept
    if mined is not None and mined.key:
        used: dict[tuple, set] = {}
        for n in g.nodes:
            for k2, p in mined.key:
                if n["kind"] != k2 or p not in n["props"] or n["props"][p] is None:
                    continue
                vals = used.setdefault((k2, p), set())
                v = n["props"][p]
                while v in vals:
                    v = v + 7919 if isinstance(v, int) and not isinstance(v, bool) else f"{v}~{len(vals)}"
                n["props"][p] = v
                vals.add(v)
    return g


def load(session, g: Graph) -> None:
    enforce_constraints(g)
    session.run("MATCH (n) DETACH DELETE n").consume()
    groups: dict[tuple, list] = {}
    for n in g.nodes:
        groups.setdefault(tuple(S.labels_of(n["kind"])), []).append({"k": n["k"], "props": n["props"]})
    for labels, rows in groups.items():
        session.run(f"UNWIND $rows AS row CREATE (n:{':'.join(f'`{l}`' for l in labels)}) SET n = row.props, n._k = row.k",
                    rows=rows).consume()
    by_type: dict[str, list] = {}
    for r in g.rels:
        by_type.setdefault(r["type"], []).append({"s": r["src"], "d": r["dst"],
                                                  "props": {k: v for k, v in r["props"].items() if v is not None}})
    for typ, rows in by_type.items():
        session.run(f"UNWIND $rows AS row MATCH (a {{_k: row.s}}), (b {{_k: row.d}}) CREATE (a)-[r:`{typ}`]->(b) "
                    f"SET r = row.props", rows=rows).consume()
    session.run("MATCH (n) REMOVE n._k").consume()


# ---------------------------------------------------------------------------
def has_order_by(text: str) -> bool:
    return re.search(r"\bORDER\s+BY\b", text.strip().split("RETURN")[-1], flags=re.I) is not None


def _cell_eq(a, b) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
            return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
        return False
    if isinstance(a, tuple) and isinstance(b, tuple):
        return len(a) == len(b) and all(_cell_eq(x, y) for x, y in zip(a, b))
    return type(a) == type(b) and a == b


def _rows_eq(a, b) -> bool:
    return len(a) == len(b) and all(len(r) == len(s) and all(_cell_eq(x, y) for x, y in zip(r, s)) for r, s in zip(a, b))


def _key(row):
    return tuple((type(c).__name__, round(c, 6) if isinstance(c, float) else c) if c is not None else ("0", 0) for c in row)


def same_result(a: list, b: list, ordered: bool) -> bool:
    if ordered:
        return _rows_eq(a, b)
    try:
        return _rows_eq(sorted(a, key=_key), sorted(b, key=_key))
    except TypeError:
        return _rows_eq(a, b)


def _bag_eq(a: list, b: list) -> bool:
    try:
        return _rows_eq(sorted(a, key=_key), sorted(b, key=_key))
    except TypeError:
        return _rows_eq(a, b)


def order_columns(text: str, keys: list[str]) -> list[int] | None:
    """Column indices of the final ORDER BY items, or None when an item is not a returned column."""
    m = re.search(r"ORDER\s+BY\s+(.*?)(?:\bSKIP\b|\bLIMIT\b|$)", text.strip().split("RETURN")[-1], flags=re.S | re.I)
    if not m:
        return None
    names = [k.strip("`") for k in keys]
    cols = []
    for item in m.group(1).split(","):
        item = re.sub(r"\s+(ASC|DESC|ASCENDING|DESCENDING)\s*$", "", item.strip(), flags=re.I).strip().strip("`")
        if item not in names:
            return None
        cols.append(names.index(item))
    return cols


def compare(a: list, b: list, keys: list[str], text: str) -> str:
    """'equal', 'equal_ties' (the results differ only by the order or the choice of rows tied under the ORDER BY of
    `text`, which that query leaves unspecified) or 'differ'."""
    if not has_order_by(text):
        return "equal" if _bag_eq(a, b) else "differ"
    if _rows_eq(a, b):
        return "equal"
    cols = order_columns(text, keys)
    if cols is None or len(a) != len(b):
        return "differ"
    ka = [tuple(r[i] for i in cols) for r in a]
    kb = [tuple(r[i] for i in cols) for r in b]
    if not all(_cell_eq(x, y) for x, y in zip(ka, kb)):
        return "differ"
    tail = text.strip().split("RETURN")[-1]
    lim = re.search(r"\bLIMIT\s+(\d+)", tail, flags=re.I)
    truncated = lim is not None and len(a) == int(lim.group(1))
    i = 0
    while i < len(a):
        j = i
        while j < len(a) and _cell_eq(ka[j], ka[i]):
            j += 1
        if not _bag_eq(a[i:j], b[i:j]):
            if truncated and j == len(a) and j - i >= 2:
                return "equal_ties"       # tie group cut by LIMIT: which tied rows are kept is unspecified
            return "differ"
        i = j
    return "equal_ties"                   # only the order of rows tied under ORDER BY differs (unspecified)

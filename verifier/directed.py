"""D5: query-directed small graphs for refuting Cypher rewrites.

The patterns of both queries (MATCH, OPTIONAL MATCH, EXISTS / COUNT subqueries, pattern comprehensions) are parsed with a
light regex parser, instantiated as nodes and relationships that satisfy the declared schema, with parameter values on
the anchors and property values on the boundaries derived from the parameters, then mutated at the pattern level:
parallel relationship, cloned neighbour (breaks to-one assumptions), merged nodes, reversed relationship, dropped
relationship, copied sort key. Variable-length segments are instantiated with several depths, including bound + 1.
"""
from __future__ import annotations

import copy
import datetime as dt
import random
import re
from dataclasses import dataclass, field

from .graphs import Graph, Pools
from .predicates import UNITS, boundary_values, equalities, evaluate, fit, fitting, map_entries, strip_comments
from .schema import ACTIVE as S

NODE_RE = r"\(\s*([A-Za-z_][A-Za-z0-9_]*)?\s*((?::\s*[A-Za-z_][A-Za-z0-9_]*\s*)*)(\{[^{}]*\})?\s*\)"
REL_RE = r"(<)?-\s*(?:\[\s*([A-Za-z_][A-Za-z0-9_]*)?\s*((?::\s*[A-Za-z_|:]+)?)\s*(\*\s*\d*\s*(?:\.\.\s*\d*)?)?\s*(\{[^{}]*\})?\s*\])?\s*-(>)?"


@dataclass
class PNode:
    var: str | None
    labels: list[str]
    props: dict          # property -> raw expression text


@dataclass
class PRel:
    types: list[str]
    left: int            # index into the chain's nodes
    right: int
    direction: str       # "->", "<-" or "-"
    vmin: int = 1
    vmax: int | None = 1  # None = unbounded
    var: str | None = None
    props: dict = field(default_factory=dict)   # property -> raw expression text


@dataclass
class Pattern:
    nodes: list[PNode] = field(default_factory=list)
    rels: list[PRel] = field(default_factory=list)
    context: str = "match"   # "match", "optional" (OPTIONAL MATCH) or "negated" (under NOT)
    query: int = 0           # 0 = original, 1 = rewrite


def parse_patterns(text: str) -> list[Pattern]:
    text = strip_comments(text)
    node_re, rel_re = re.compile(NODE_RE), re.compile(REL_RE)
    pats, pos = [], 0
    while True:
        m = node_re.search(text, pos)
        if not m:
            break
        pat = Pattern()
        before = text[max(0, m.start() - 60): m.start()]
        if re.search(r"\bNOT\s+(?:EXISTS\s*\{\s*(?:MATCH\s+)?)?$", before, flags=re.I):
            pat.context = "negated"
        elif re.search(r"\bOPTIONAL\s+MATCH\s+$", before, flags=re.I):
            pat.context = "optional"
        pat.nodes.append(PNode(m.group(1), re.findall(r"[A-Za-z_][A-Za-z0-9_]*", m.group(2) or ""), map_entries(m.group(3))))
        pos = m.end()
        while True:
            r = rel_re.match(text, pos)
            if not r or r.group(0).strip() in ("", "-"):
                break
            n = node_re.match(text, r.end())
            if not n:
                break
            types = [t for t in re.split(r"[|:]", (r.group(3) or "")) if t]
            vmin, vmax = 1, 1
            if r.group(4):
                rng = r.group(4).replace("*", "").replace(" ", "")
                if ".." in rng:
                    a, b = rng.split("..")
                    vmin, vmax = int(a or 1), (int(b) if b else None)
                elif rng:
                    vmin = vmax = int(rng)
                else:
                    vmin, vmax = 1, None
            direction = "<-" if r.group(1) else ("->" if r.group(6) else "-")
            pat.nodes.append(PNode(n.group(1), re.findall(r"[A-Za-z_][A-Za-z0-9_]*", n.group(2) or ""), map_entries(n.group(3))))
            pat.rels.append(PRel(types, len(pat.nodes) - 2, len(pat.nodes) - 1, direction, vmin, vmax,
                                 r.group(2), map_entries(r.group(5))))
            pos = n.end()
        if pat.rels or pat.nodes[0].labels:
            pats.append(pat)
    return pats


def used_properties(text: str) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for var, prop in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\b", text):
        out.setdefault(var, set()).add(prop)
    return out


def durations(text: str, params: dict) -> list[dt.timedelta]:
    """Durations written in the query (literal or parameter amounts), plus zero."""
    out = {dt.timedelta(0)}
    for unit, amount in re.findall(r"\b(days|hours|minutes|months|years)\s*:\s*(\$?[A-Za-z0-9_]+)", text):
        n = params.get(amount[1:]) if amount.startswith("$") else (int(amount) if amount.isdigit() else None)
        if isinstance(n, int) and not isinstance(n, bool):
            out.add(n * UNITS[unit])
    return sorted(out)


# ---------------------------------------------------------------------------
def with_id(props: dict, kind: str, n: int) -> dict:
    """Set a distinct `id` when the schema of `kind` declares one (integer or string)."""
    t = S.NODE_KINDS[kind][1].get("id")
    if t == S.INT:
        props["id"] = n
    elif t == S.STR:
        props["id"] = f"id{n}"
    else:
        props.pop("id", None)
    return props


def _kinds_for(labels: list[str]) -> list[str]:
    ks = None
    for l in labels:
        cand = S.kinds_with_label(l)
        ks = cand if ks is None else [k for k in ks if k in cand]
    return list(S.NODE_KINDS) if ks is None else ks


def _rel_options(types: list[str]) -> list[tuple]:
    return [rk for rk in S.REL_KINDS if not types or rk[0] in types]


class Builder:
    def __init__(self, base: str, rewrite: str, params: dict, rng: random.Random, pools: Pools):
        self.text = base + "\n" + rewrite
        self.params, self.rng, self.pools = params, rng, pools
        self.patterns = parse_patterns(base)
        for pat in parse_patterns(rewrite):
            pat.query = 1
            self.patterns.append(pat)
        self.used = used_properties(self.text)
        self.bounds = boundary_values(self.text, params)
        self.equal = equalities(self.text, params)
        self.anchor_ids: set[tuple] = set()      # (kind, id) taken from the queries, not generated
        self.durs = durations(self.text, params)
        self.ints = sorted({v + d for v in params.values() if isinstance(v, int) and not isinstance(v, bool)
                            for d in (-1, 0, 1)} | {0, 1, 5, 40, 80, 160})

    # -- values -------------------------------------------------------------------
    def value_of(self, expr: str, ptype: str, prop: str):
        v = evaluate(expr, self.params)
        if v is None:
            return self.random_value(ptype, prop)
        exact = fit(v, ptype)
        return v if exact is None else exact

    def compared_value(self, var: str | None, prop: str, ptype: str):
        """A value taken from the comparisons of `var.prop` in the queries, most of the time; else a random value."""
        exact = fitting(self.bounds.get((var, prop), []), ptype)
        return self.rng.choice(exact) if exact and self.rng.random() < 0.6 else self.random_value(ptype, prop)

    def random_value(self, ptype: str, prop: str):
        rng, pools = self.rng, self.pools
        if ptype == S.DT:
            return rng.choice(pools.datetimes)
        if ptype == S.DATE:
            return rng.choice(pools.datetimes).date()
        if ptype == S.INT:
            return rng.choice(self.ints)
        if ptype == S.STRLIST:
            return rng.choice(pools.lists)
        if ptype == S.FLOAT:
            return float(rng.choice(self.ints)) + rng.choice([0.0, 0.5])
        if ptype == S.BOOL:
            return rng.random() < 0.5
        return rng.choice(pools.strings + ["", "a", "zz"])

    # -- instantiation ----------------------------------------------------------------
    def instantiate(self, depth_choice: str) -> tuple[Graph, list[dict]]:
        """One instance of every pattern; nodes with the same variable, or with the same anchor property map, are shared.
        An equality of the WHERE clause (`p.id = $x`) is, most of the time, treated as if it were written in the map."""
        g = Graph()
        by_var: dict[str, int] = {}
        by_anchor: dict[tuple, tuple[int, int]] = {}
        kept = {(prop, term): self.rng.random() < 0.85 for (_, prop), term in sorted(self.equal.items())}
        pattern_rels: list[dict] = []

        def new_node(kinds: list[str], var: str | None, wanted: dict) -> int:
            kind = self.rng.choice(kinds)
            k = len(g.nodes)
            types = S.NODE_KINDS[kind][1]
            props = with_id({}, kind, 10_000 + k)
            for p, expr in wanted.items():
                if p in types:
                    props[p] = self.value_of(expr, types[p], p)
            if "id" in types and "id" not in wanted:
                ids = fitting(self.bounds.get((var, "id"), []), types["id"])
                ids = [v for v in ids if all(n["kind"] != kind or n["props"].get("id") != v for n in g.nodes)]
                if ids and self.rng.random() < 0.8:
                    props["id"] = self.rng.choice(ids)
            if props.get("id") not in (None, *with_id({}, kind, 10_000 + k).values()):
                self.anchor_ids.add((kind, str(props["id"])))
            for p in sorted(self.used.get(var or "", ())):
                if p in types and p not in props and self.rng.random() > 0.08:
                    props[p] = self.compared_value(var, p, types[p])
            g.nodes.append({"k": k, "kind": kind, "props": props})
            return k

        for pat in self.patterns:
            # negated patterns are mostly left out (they would filter everything); optional parts are present half the time
            if pat.context == "negated" and self.rng.random() < 0.75:
                continue
            if pat.context == "optional" and self.rng.random() < 0.4:
                continue
            # candidate kinds of each pattern node, narrowed by the adjacent relationship types
            cands = [_kinds_for(n.labels) for n in pat.nodes]
            for r in pat.rels:
                opts = _rel_options(r.types)
                if r.vmax == 1 or r.vmax is None or r.vmin >= 1:
                    left_ok, right_ok = set(), set()
                    for _, ss, ds, _ in opts:
                        if r.direction in ("->", "-"):
                            left_ok |= set(ss); right_ok |= set(ds)
                        if r.direction in ("<-", "-"):
                            left_ok |= set(ds); right_ok |= set(ss)
                    if r.vmin == 0:          # a zero-length segment: endpoints may also be the same node
                        left_ok |= set(cands[r.left]); right_ok |= set(cands[r.right])
                    cands[r.left] = [k for k in cands[r.left] if k in left_ok] or cands[r.left]
                    cands[r.right] = [k for k in cands[r.right] if k in right_ok] or cands[r.right]
            if not all(cands):        # a label that the schema does not have: no conforming graph contains this pattern
                continue
            ids = []
            for n, cand in zip(pat.nodes, cands):
                equal = {p: term for (var, p), term in self.equal.items() if var == n.var and kept[(p, term)]}
                wanted = {**equal, **n.props}
                anchor = tuple(sorted(wanted.items())) if wanted else None
                if n.var and n.var in by_var and g.nodes[by_var[n.var]]["kind"] in cand:
                    ids.append(by_var[n.var])
                    continue
                # two variables of the same query may be two nodes with equal values, unless the value is an id
                shared, query = by_anchor.get((tuple(n.labels), anchor), (None, None))
                if anchor and shared is not None and (n.props or "id" in wanted or query != pat.query):
                    ids.append(shared)
                    continue
                k = new_node(cand, n.var, wanted)
                if n.var:
                    by_var[n.var] = k
                if anchor:
                    by_anchor[(tuple(n.labels), anchor)] = (k, pat.query)
                ids.append(k)
            if depth_choice == "zero":       # a zero-length segment makes both endpoints the same node
                for r in pat.rels:
                    if r.vmin == 0 and g.nodes[ids[r.left]]["kind"] in cands[r.right]:
                        old = ids[r.right]
                        ids[r.right] = ids[r.left]
                        for v, kk in list(by_var.items()):
                            if kk == old:
                                by_var[v] = ids[r.left]
            for r in pat.rels:
                if ids[r.left] != ids[r.right] or r.vmin > 0:
                    self._connect(g, ids[r.left], ids[r.right], r, depth_choice, pattern_rels)
        return g, pattern_rels

    def _connect(self, g: Graph, a: int, b: int, r: PRel, depth_choice: str, out: list):
        if r.vmax == 1 and r.vmin == 1:
            length = 1
        else:
            bound = r.vmax
            choices = {"short": [max(r.vmin, 1), 2], "deep": [(bound + 1) if bound else 25, 25],
                       "zero": [r.vmin]}.get(depth_choice, [max(r.vmin, 1)])
            length = self.rng.choice(choices)
        if length == 0:
            return
        ka, kb = g.nodes[a]["kind"], g.nodes[b]["kind"]
        opts = _rel_options(r.types)
        mid_kinds = sorted({k for _, ss, ds, _ in opts for k in set(ss) & set(ds)}) or [kb]
        used_all = {p for ps in self.used.values() for p in ps}
        chain = [a]
        for i in range(length - 1):          # intermediate nodes of a variable-length segment
            k = len(g.nodes)
            kind = self.rng.choice(mid_kinds)
            types = S.NODE_KINDS[kind][1]
            props = with_id({p: self.random_value(t, p) for p, t in types.items() if p in used_all and p != "id"}, kind, 10_000 + k)
            g.nodes.append({"k": k, "kind": kind, "props": props})
            chain.append(k)
        chain.append(b)
        for x, y in zip(chain, chain[1:]):
            self._edge(g, x, y, r, out)

    def _edge(self, g: Graph, x: int, y: int, r: PRel, out: list):
        kx, ky = g.nodes[x]["kind"], g.nodes[y]["kind"]
        options = []
        for typ, ss, ds, rprops in _rel_options(r.types):
            if r.direction in ("->", "-") and kx in ss and ky in ds:
                options.append((typ, x, y, rprops))
            if r.direction in ("<-", "-") and ky in ss and kx in ds:
                options.append((typ, y, x, rprops))
        if not options:
            return
        typ, s, d, rprops = self.rng.choice(options)
        props = {p: self.value_of(r.props[p], t, p) if p in r.props else self.compared_value(r.var, p, t)
                 for p, t in rprops.items()}
        rel = {"type": typ, "src": s, "dst": d, "props": props}
        g.rels.append(rel)
        out.append(rel)

    # -- background ---------------------------------------------------------------------
    def background(self, g: Graph, n_rels: int):
        """A few extra schema-conforming relationships between existing nodes (noise around the pattern)."""
        for _ in range(n_rels if S.REL_KINDS else 0):
            typ, ss, ds, rprops = self.rng.choice(S.REL_KINDS)
            srcs = [n for n in g.nodes if n["kind"] in ss]
            dsts = [n for n in g.nodes if n["kind"] in ds]
            if srcs and dsts:
                s, d = self.rng.choice(srcs), self.rng.choice(dsts)
                if s["k"] != d["k"]:
                    g.rels.append({"type": typ, "src": s["k"], "dst": d["k"],
                                   "props": {p: self.random_value(t, p) for p, t in rprops.items()}})


# ---------------------------------------------------------------------------
# pattern-level mutations (each returns True when applied)
def _fresh_id(g: Graph) -> int:
    return 10_000 + len(g.nodes) + 500


def mut_parallel(g, prels, b, rng):
    if not prels:
        return False
    g.rels.append(copy.deepcopy(rng.choice(prels)))
    return True


def mut_clone_target(g, prels, b, rng):
    """Give the source of a pattern relationship a second target: a clone of the target with all its relationships."""
    if not prels:
        return False
    r = rng.choice(prels)
    end = rng.choice(["dst", "src"])
    old = r[end]
    k = len(g.nodes)
    props = with_id(copy.deepcopy(g.nodes[old]["props"]), g.nodes[old]["kind"], _fresh_id(g))
    g.nodes.append({"k": k, "kind": g.nodes[old]["kind"], "props": props})
    for x in list(g.rels):
        if x is r:
            continue
        if x["src"] == old:
            g.rels.append({**copy.deepcopy(x), "src": k})
        elif x["dst"] == old:
            g.rels.append({**copy.deepcopy(x), "dst": k})
    g.rels.append({**copy.deepcopy(r), end: k})
    return True


def mut_merge(g, prels, b, rng):
    """Merge two nodes of the same kind (the query may require them to differ, or assume they differ)."""
    kinds = {}
    for n in g.nodes:
        kinds.setdefault(n["kind"], []).append(n["k"])
    pairs = [v for v in kinds.values() if len(v) > 1]
    if not pairs:
        return False
    a, c = rng.sample(rng.choice(pairs), 2)
    for x in g.rels:
        if x["src"] == c:
            x["src"] = a
        if x["dst"] == c:
            x["dst"] = a
    g.rels[:] = [x for x in g.rels if x["src"] != x["dst"] or rng.random() < 0.5]
    return True


def mut_reverse(g, prels, b, rng):
    same = [r for r in prels if any(r["type"] == t and g.nodes[r["dst"]]["kind"] in ss and g.nodes[r["src"]]["kind"] in ds
                                    for t, ss, ds, _ in S.REL_KINDS)]
    if not same:
        return False
    r = rng.choice(same)
    if rng.random() < 0.5:
        r["src"], r["dst"] = r["dst"], r["src"]
    else:
        g.rels.append({**copy.deepcopy(r), "src": r["dst"], "dst": r["src"]})
    return True


def mut_drop(g, prels, b, rng):
    live = [r for r in prels if r in g.rels]
    if not live:
        return False
    g.rels.remove(rng.choice(live))
    return True


def mut_tie(g, prels, b, rng):
    props = sorted({p for ps in b.used.values() for p in ps} - {"id"})
    kinds = {}
    for n in g.nodes:
        kinds.setdefault(n["kind"], []).append(n)
    opts = [(ns, p) for ns in kinds.values() if len(ns) > 1 for p in props if any(p in n["props"] for n in ns)]
    if not opts:
        return False
    ns, p = rng.choice(opts)
    src = rng.choice([n for n in ns if p in n["props"]])
    dst = rng.choice([n for n in ns if n is not src])
    dst["props"][p] = copy.deepcopy(src["props"][p])
    return True


def mut_null(g, prels, b, rng):
    slots = [(n, p) for n in g.nodes for p in n["props"] if p != "id"]
    if not slots:
        return False
    n, p = rng.choice(slots)
    del n["props"][p]
    return True


def mut_offset_dates(g, prels, b, rng):
    """Put a datetime of one node exactly a query duration after another node's datetime (relative boundaries)."""
    slots = [(n, p) for n in g.nodes for p, v in n["props"].items() if isinstance(v, dt.datetime)]
    if len(slots) < 2:
        return False
    (n1, p1), (n2, p2) = rng.sample(slots, 2)
    d = rng.choice(b.durs)
    n2["props"][p2] = n1["props"][p1] + rng.choice([d, -d]) + rng.choice([dt.timedelta(0), dt.timedelta(milliseconds=1),
                                                                         -dt.timedelta(milliseconds=1)])
    return True


MUTATIONS = {"parallel": mut_parallel, "clone_target": mut_clone_target, "merge": mut_merge, "reverse": mut_reverse,
             "drop": mut_drop, "tie": mut_tie, "null": mut_null, "offset_dates": mut_offset_dates}


def generate(base: str, rewrite: str, params: dict, rng: random.Random) -> tuple[Graph, list[str]]:
    pools = Pools.from_query(base + "\n" + rewrite, params, rng)
    b = Builder(base, rewrite, params, rng, pools)
    depth = rng.choice(["short", "short", "deep", "zero"])
    g, prels = b.instantiate(depth)
    applied = [f"depth={depth}"]
    if rng.random() < 0.5:           # a second instance sharing the anchors (multiplicities, ties, grouping)
        g2, prels2 = b.instantiate(rng.choice(["short", "deep", "zero"]))
        off = len(g.nodes)
        anchors = {}
        for n in g2.nodes:
            key = (n["kind"], tuple(sorted((k, str(v)) for k, v in n["props"].items() if k != "id")))
            same = [m for m in g.nodes if m["kind"] == n["kind"] and
                    any(v == n["props"].get(k) for k, v in m["props"].items() if k in ("name",) and isinstance(v, str))]
            anchors[n["k"]] = same[0]["k"] if same and "name" in n["props"] and n["props"]["name"] in pools.strings else None
        remap = {}
        for n in g2.nodes:
            anchored = (n["kind"], str(n["props"].get("id"))) in b.anchor_ids
            twin = next((m["k"] for m in g.nodes if anchored and m["kind"] == n["kind"]
                         and m["props"].get("id") == n["props"]["id"]), None)
            if twin is not None:             # the same id: the same node
                remap[n["k"]] = twin
            elif anchored:
                remap[n["k"]] = len(g.nodes)
                g.nodes.append({**n, "k": len(g.nodes)})
            elif anchors[n["k"]] is not None:
                remap[n["k"]] = anchors[n["k"]]
            else:
                remap[n["k"]] = len(g.nodes)
                g.nodes.append({**n, "k": len(g.nodes), "props": with_id(dict(n["props"]), n["kind"], 100_000 + len(g.nodes))})
        for r in g2.rels:
            rel = {**r, "src": remap[r["src"]], "dst": remap[r["dst"]]}
            g.rels.append(rel)
            prels.append(rel)
        applied.append("second_instance")
    if rng.random() < 0.4:
        b.background(g, rng.randint(2, 8))
        applied.append("background")
    for _ in range(rng.choice([0, 1, 1, 2, 3])):
        names = list(MUTATIONS)
        rng.shuffle(names)
        for name in names:
            if MUTATIONS[name](g, prels, b, rng):
                applied.append(name)
                break
    return g, applied

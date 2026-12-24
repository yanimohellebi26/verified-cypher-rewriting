"""Verification of a rewrite against the original query on small graphs (no access to the user's data).

Three searches for a counterexample, cheapest first:
  random   small random graphs that conform to the schema;
  directed graphs built from the patterns of both queries, with values on the parameter boundaries, then mutated;
  llm      a language model proposes a graph; it counts only if executing both queries confirms a difference.
The result is 'counterexample' (with the graph and parameters) or 'tested' (no difference found within the budget).
"""
from __future__ import annotations

import random
import time

from verifier import directed, graphs, llm_cex

from . import db

MAX_SCRATCH_NODES = 5000


def ensure_scratch(session) -> None:
    n = session.run("MATCH (n) RETURN count(n) AS n").single()["n"]
    if n > MAX_SCRATCH_NODES:
        raise RuntimeError(f"the scratch database holds {n} nodes: it does not look like a scratch database "
                           f"(it is wiped before every test graph); use an empty database")


def run_pair(session, base: str, rw: str, params: dict, timeout: float, ordered=None) -> dict:
    """Interface expected by verifier.llm_cex.search."""
    a = db.run(session, base, params, timeout)
    b = db.run(session, rw, params, timeout)
    rec = {"base_rows": len(a.get("rows") or [])}
    if a["ok"] and b["ok"]:
        rec["verdict"] = db.same(a, b, base)
        rec["differ"] = rec["verdict"] == "differ"
    else:
        rec["differ"] = None
        rec["error"] = (a.get("error") or b.get("error") or "")[:200]
    return rec


def _describe(g: graphs.Graph) -> dict:
    return {"nodes": [{"k": n["k"], "labels": graphs.S.labels_of(n["kind"]), "props": {k: str(v) for k, v in n["props"].items()}}
                      for n in g.nodes],
            "rels": [{"type": r["type"], "from": r["src"], "to": r["dst"], "props": {k: str(v) for k, v in r["props"].items()}}
                     for r in g.rels]}


def minimize(session, base: str, rw: str, g: graphs.Graph, params: dict) -> graphs.Graph:
    """Smallest graph found by greedy deletion (relationships, then nodes with their relationships, then properties)
    on which the two queries still return different results."""
    def differs(h: graphs.Graph) -> bool:
        try:
            graphs.load(session, h)
        except Exception:
            return False
        return bool(run_pair(session, base, rw, params, 10).get("differ"))

    import copy
    g = copy.deepcopy(g)
    graphs.enforce_constraints(g)
    changed = True
    while changed:
        changed = False
        for i in range(len(g.rels) - 1, -1, -1):
            h = graphs.Graph(nodes=g.nodes, rels=g.rels[:i] + g.rels[i + 1:])
            if differs(h):
                g, changed = h, True
        for n in list(g.nodes):
            h = graphs.Graph(nodes=[m for m in g.nodes if m is not n],
                             rels=[r for r in g.rels if n["k"] not in (r["src"], r["dst"])])
            if differs(h):
                g, changed = h, True
    for n in g.nodes:
        for p in [p for p in n["props"] if p != "id"]:
            v = n["props"].pop(p)
            if not differs(g):
                n["props"][p] = v
    return g


def _found(session, base, rw, g, params, extra: dict) -> dict:
    m = minimize(session, base, rw, g, params)
    graphs.load(session, m)
    a = db.run(session, base, params, 10)
    b = db.run(session, rw, params, 10)
    return {"found": True, **extra, "graph": _describe(g), "minimal": _describe(m),
            "params": {k: str(v) for k, v in params.items()},
            "results_on_minimal": {"original": [list(r) for r in (a.get("rows") or [])[:5]],
                                   "rewrite": [list(r) for r in (b.get("rows") or [])[:5]]}}


def small_graphs(session, base: str, rw: str, bindings: list[dict], random_budget: int, directed_budget: int,
                 seed: str = "cyphertune") -> dict:
    ensure_scratch(session)
    t0 = time.time()
    tried = {"random": 0, "directed": 0, "nonempty": 0, "errors": 0}
    for method, budget in (("random", random_budget), ("directed", directed_budget)):
        rng = random.Random(f"{seed}-{method}")
        for i in range(budget):
            params = bindings[i % len(bindings)]
            if method == "random":
                g = graphs.random_graph(graphs.Pools.from_query(base + "\n" + rw, params, rng), rng)
                applied = []
            else:
                g, applied = directed.generate(base, rw, params, rng)
            try:
                graphs.load(session, g)
            except Exception:
                tried["errors"] += 1
                continue
            rec = run_pair(session, base, rw, params, 10)
            tried[method] += 1
            tried["nonempty"] += rec["base_rows"] > 0
            if rec["differ"] is None:
                tried["errors"] += 1
            if rec["differ"]:
                return _found(session, base, rw, g, params,
                              {"method": method, "iteration": i, "mutations": applied, "tried": tried,
                               "seconds": round(time.time() - t0, 1)})
    return {"found": False, "tried": tried, "seconds": round(time.time() - t0, 1)}


def llm_search(session, models: list[str], base: str, rw: str, binding: dict, attempts: int) -> dict:
    ensure_scratch(session)
    t0 = time.time()
    log = []
    for model in models:
        res = llm_cex.search(session, model, base, rw, binding, run_pair, attempts)
        log.append({"model": model, "attempts": res["attempts"],
                    "proposals": [{k: e.get(k) for k in ("graph", "differ", "reason", "parse_error", "error")} for e in res["log"]]})
        if res["found"]:
            return _found(session, base, rw, res["_graph"], res["_params"],
                          {"method": f"llm:{model}", "reason": res["log"][-1].get("reason"), "log": log,
                           "seconds": round(time.time() - t0, 1)})
    return {"found": False, "log": log, "seconds": round(time.time() - t0, 1)}

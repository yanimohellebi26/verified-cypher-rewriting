"""Verification of a rewrite against the original query on small graphs (no access to the user's data).

Three searches for a counterexample, cheapest first:
  random   small random graphs that conform to the schema;
  directed graphs built from the patterns of both queries, with values on the parameter boundaries, then mutated;
  llm      a language model proposes a graph; it counts only if executing both queries confirms a difference.
The result is 'counterexample' (with the graph and parameters), 'tested' (no difference found within the budget) or
'inconclusive' (the searches could not have found one: see `check`).

The scratch database is wiped before every test graph. `claim_scratch` decides which database may be used for that.
"""
from __future__ import annotations

import random
import time

import neo4j

from verifier import directed, graphs, llm_cex

from . import db
from .coverage import Coverage

MAX_SCRATCH_NODES = 5000
MARKER = "cyphertune_scratch"


class ScratchError(RuntimeError):
    """The database given as scratch may not be wiped. The message is meant for the user."""


def _database_id(session, role: str) -> str:
    try:
        return session.run("CALL db.info() YIELD id RETURN id").single()["id"]
    except neo4j.exceptions.ClientError as e:
        raise ScratchError(f"cannot read the identity of the {role} database with CALL db.info() ({db.short(e)}): "
                           "without it CypherTune cannot make sure that the scratch database is another one") from None


def _marked(session) -> bool:
    return session.run("SHOW INDEXES YIELD name WHERE name = $m RETURN count(*) AS n", m=MARKER).single()["n"] > 0


def distinct_databases(target_session, scratch_session) -> None:
    """Refuse two sessions on the same database, however their addresses are written."""
    if _database_id(target_session, "target") == _database_id(scratch_session, "scratch"):
        raise ScratchError("the scratch database is the target database, and it would be wiped: "
                           "give the address of another, empty Neo4j database")


def claim_scratch(target_session, scratch_session, wipe: bool = False) -> None:
    """Accept a scratch database that is not the target (when there is one) and that is empty, or already marked as a
    CypherTune scratch database, or that the user explicitly allows to `wipe`; then mark it. The mark is an index: it
    survives the wipes and no query sees it."""
    if target_session is not None:
        distinct_databases(target_session, scratch_session)
    if not _marked(scratch_session):
        n = scratch_session.run("MATCH (n) RETURN count(n) AS n").single()["n"]
        if n and not wipe:
            raise ScratchError(f"the scratch database holds {n} node(s) and CypherTune has never used it: nothing was "
                               "deleted. Give an empty database, or allow this one to be wiped with "
                               "`cyphertune verify ... --wipe-scratch`")
        _check_size(n)
        scratch_session.run(f"CREATE INDEX {MARKER} IF NOT EXISTS FOR (n:CypherTuneScratch) ON (n.id)").consume()
    ensure_scratch(scratch_session)


def _check_size(n: int) -> None:
    if n > MAX_SCRATCH_NODES:
        raise ScratchError(f"the scratch database holds {n} nodes: it does not look like a scratch database "
                           f"(it is wiped before every test graph); use an empty database")


def ensure_scratch(session) -> None:
    """Last check before a wipe: the database went through `claim_scratch` and is still small."""
    if not _marked(session):
        raise ScratchError("this database was not accepted as a scratch database: call verify.claim_scratch first")
    _check_size(session.run("MATCH (n) RETURN count(n) AS n").single()["n"])


def run_pair(session, base: str, rw: str, params: dict, timeout: float, ordered=None) -> dict:
    """Interface expected by verifier.llm_cex.search."""
    a = db.run(session, base, params, timeout)
    b = db.run(session, rw, params, timeout)
    rec = {"base_rows": len(a.get("rows") or []), "rows": a.get("rows")}
    if a["ok"] and b["ok"]:
        rec["verdict"] = db.same(a, b, base)
        rec["differ"] = rec["verdict"] == "differ"
    else:
        rec["differ"] = None
        rec["error"] = f"original: {a['error']}"[:250] if not a["ok"] else f"rewrite: {b['error']}"[:250]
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
                 seed: str = "cyphertune", deadline: float | None = None, coverage: Coverage | None = None) -> dict:
    """Random then directed graphs. In `tried`: graphs on which the queries were run, by method; `compared`, those on
    which both ran without error; `errors`, the others, with the first message in `error`."""
    ensure_scratch(session)
    t0 = time.time()
    tried = {"random": 0, "directed": 0, "compared": 0, "errors": 0}
    error, stopped = None, False
    for method, budget in (("random", random_budget), ("directed", directed_budget)):
        rng = random.Random(f"{seed}-{method}")
        for i in range(budget):
            if deadline is not None and time.monotonic() > deadline:
                stopped = True
                break
            params = bindings[i % len(bindings)]
            if method == "random":
                g = graphs.random_graph(graphs.Pools.from_query(base + "\n" + rw, params, rng), rng)
                applied = []
            else:
                g, applied = directed.generate(base, rw, params, rng)
            try:
                graphs.load(session, g)
            except Exception as e:
                tried["errors"] += 1
                error = error or f"loading a test graph: {db.short(e)}"
                continue
            rec = run_pair(session, base, rw, params, 10)
            tried[method] += 1
            if rec["differ"] is None:
                tried["errors"] += 1
                error = error or rec["error"]
            else:
                tried["compared"] += 1
                if coverage and not rec["differ"]:
                    coverage.observe(session, params, rec)
            if rec["differ"]:
                return _found(session, base, rw, g, params,
                              {"method": method, "iteration": i, "mutations": applied, "tried": tried,
                               "seconds": round(time.time() - t0, 1)})
    return {"found": False, "tried": tried, **({"error": error} if error else {}), **({"stopped": True} if stopped else {}),
            "seconds": round(time.time() - t0, 1)}


def llm_search(session, models: list[str], base: str, rw: str, binding: dict, attempts: int,
               deadline: float | None = None, coverage: Coverage | None = None) -> dict:
    ensure_scratch(session)
    t0 = time.time()
    log = []

    def observed_pair(session, base, rw, params, timeout):
        rec = run_pair(session, base, rw, params, timeout)
        if coverage and rec["differ"] is False:
            coverage.observe(session, params, rec)
        return rec

    for model in models:
        res = llm_cex.search(session, model, base, rw, binding, observed_pair, attempts, deadline)
        log.append({"model": model, "attempts": res["attempts"], "compared": res["compared"],
                    "proposals": [{k: e.get(k) for k in ("graph", "differ", "reason", "parse_error", "error")} for e in res["log"]]})
        if res["found"]:
            return _found(session, base, rw, res["_graph"], res["_params"],
                          {"method": f"llm:{model}", "reason": res["log"][-1].get("reason"), "log": log,
                           "seconds": round(time.time() - t0, 1)})
    return {"found": False, "log": log, "seconds": round(time.time() - t0, 1)}


def check(session, base: str, rw: str, bindings: list[dict], random_budget: int, directed_budget: int,
          models: list[str], attempts: int, seed: str = "cyphertune", deadline: float | None = None) -> dict:
    """All the searches, and what they allow to say in `status`:
      counterexample  a graph on which execution shows different results;
      tested          no difference, the queries were compared, their patterns did occur, and every search asked for ran;
      inconclusive    anything else, with the `reasons`."""
    for name, text in (("original", base), ("rewrite", rw)):
        qt, err = db.query_type(session, text)
        if err or qt != "r":
            return {"found": False, "status": "inconclusive",
                    "reasons": [f"the {name} query cannot be checked: {err or f'it is not read-only (query type {qt})'}"]}
    cov = Coverage(base, rw)
    sg = small_graphs(session, base, rw, bindings, random_budget, directed_budget, seed, deadline, cov)
    if sg["found"]:
        return {**sg, "status": "counterexample"}
    lm = {"found": False, "log": []}
    if attempts > 0:
        lm = llm_search(session, models, base, rw, bindings[0], attempts, deadline, cov)
        if lm["found"]:
            return {"small_graphs": sg, **lm, "status": "counterexample"}
    reasons = []
    if sg.get("stopped"):
        reasons.append("the time budget ran out before all the test graphs were tried")
    compared = sg["tried"]["compared"] + sum(x["compared"] for x in lm["log"])
    if not compared:
        reasons.append("the two queries were never compared: " + (sg.get("error") or "no test graph was tried"))
    else:
        reasons += cov.gaps()
    for x in lm["log"]:
        if not x["compared"]:
            why = next((p[k] for p in reversed(x["proposals"]) for k in ("error", "parse_error") if p.get(k)), "no usable answer")
            reasons.append(f"the search with {x['model']} compared nothing: {why}")
    return {"small_graphs": sg, **lm, "status": "inconclusive" if reasons else "tested", "reasons": reasons,
            "coverage": cov.report()}

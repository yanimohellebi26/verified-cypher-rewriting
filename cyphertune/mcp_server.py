"""MCP server: CypherTune as tools for agents.

    cyphertune-mcp            (stdio transport)

Configuration through environment variables: CYPHERTUNE_URI, CYPHERTUNE_USER, CYPHERTUNE_PASSWORD, CYPHERTUNE_DATABASE
(target database), CYPHERTUNE_SCRATCH_URI (+ _USER, _PASSWORD) for an EMPTY database used for test graphs, and
CYPHERTUNE_NOTES (a text file with facts about the data). An optimisation can take several minutes.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp.server.mcpserver import MCPServer  # noqa: E402
from neo4j import GraphDatabase  # noqa: E402

from verifier.schema import use  # noqa: E402

from . import introspect, optimize, verify  # noqa: E402
from .cli import parse_params  # noqa: E402
from .db import indexes  # noqa: E402

server = MCPServer("cyphertune", instructions=(
    "Find faster formulations of read-only Cypher queries that return the same results. Every rewrite is checked on "
    "the target database and on small counterexample graphs; the status 'tested' means no counterexample was found, "
    "not that equivalence is proved."))
_state: dict = {}


def _env(name, default=None):
    return os.environ.get(name, default)


def _connect():
    if "main" not in _state:
        auth = (_env("CYPHERTUNE_USER"), _env("CYPHERTUNE_PASSWORD")) if _env("CYPHERTUNE_USER") else None
        quiet = {"notifications_min_severity": "OFF"}
        _state["main"] = GraphDatabase.driver(_env("CYPHERTUNE_URI", "bolt://127.0.0.1:7687"), auth=auth, **quiet)
        scratch = _env("CYPHERTUNE_SCRATCH_URI")
        if not scratch or scratch == _env("CYPHERTUNE_URI"):
            raise RuntimeError("CYPHERTUNE_SCRATCH_URI must point to an empty database, distinct from the target")
        sauth = (_env("CYPHERTUNE_SCRATCH_USER"), _env("CYPHERTUNE_SCRATCH_PASSWORD")) if _env("CYPHERTUNE_SCRATCH_USER") else auth
        _state["scratch"] = GraphDatabase.driver(scratch, auth=sauth, **quiet)
    return _state["main"], _state["scratch"]


def _session(driver):
    db = _env("CYPHERTUNE_DATABASE")
    return driver.session(database=db) if db else driver.session()


def _schema(session):
    if "schema" not in _state:
        notes = pathlib.Path(_env("CYPHERTUNE_NOTES")).read_text(encoding="utf-8") if _env("CYPHERTUNE_NOTES") else ""
        pairs = tuple(x for x in _env("CYPHERTUNE_UNIQUE_PAIRS", "").split(",") if x)
        _state["schema"] = introspect.introspect(session, notes=notes, index_text=indexes(session), unique_pairs=pairs)
    use(_state["schema"])
    return _state["schema"]


@server.tool()
def get_schema() -> str:
    """The schema of the target database (node kinds, relationship kinds, property types, indexes) as seen by CypherTune."""
    main, _ = _connect()
    with _session(main) as s:
        return _schema(s).text


@server.tool()
def optimize_cypher(query: str, params: str = "{}", timeout_seconds: float = 300, candidates: int = 4) -> str:
    """Find a faster rewrite of a read-only Cypher query.

    params: JSON object (one parameter binding) or list of objects; ISO datetime strings become datetimes.
    Returns a Markdown report: status ('tested', 'no verified rewrite' or 'unsupported'), the rewrite, the measured
    speed-up per binding, the verification evidence and the number of executions after which the work pays off.
    """
    main, scratch = _connect()
    cfg = optimize.Config(timeout=timeout_seconds, k=candidates)
    with _session(main) as s, scratch.session() as ss:
        schema = _schema(s)
        report = optimize.optimize(s, ss, query.strip().rstrip(";"), parse_params(params), schema.text, cfg,
                                   log=lambda m: print(m, file=sys.stderr, flush=True))
    return optimize.markdown(report)


@server.tool()
def verify_rewrite(original: str, rewrite: str, params: str = "{}", llm_attempts: int = 3) -> str:
    """Look for a counterexample graph on which two Cypher queries return different results.

    Returns JSON: status 'counterexample' (with the graph and parameters) or 'tested' (none found within the budget).
    """
    main, scratch = _connect()
    bindings = parse_params(params)
    with _session(main) as s, scratch.session() as ss:
        _schema(s)
        res = verify.small_graphs(ss, original, rewrite, bindings, 40, 40)
        if not res["found"] and llm_attempts > 0:
            res = {"small_graphs": res, **verify.llm_search(ss, ["gemini-3.8-flash"], original, rewrite, bindings[0],
                                                            llm_attempts)}
    res["status"] = "counterexample" if res["found"] else "tested"
    return json.dumps(res, default=str)


def main():
    server.run("stdio")


if __name__ == "__main__":
    main()

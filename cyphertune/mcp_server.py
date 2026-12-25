"""MCP server: CypherTune as tools for agents.

    cyphertune-mcp            (stdio transport)

Configuration through environment variables: CYPHERTUNE_URI, CYPHERTUNE_USER, CYPHERTUNE_PASSWORD, CYPHERTUNE_DATABASE
(target database), CYPHERTUNE_SCRATCH_URI (+ _USER, _PASSWORD) for an EMPTY database used for test graphs, and
CYPHERTUNE_NOTES (a text file with facts about the data). An optimisation can take several minutes;
CYPHERTUNE_MCP_SECONDS bounds one tool call (900 by default).
"""
from __future__ import annotations

import functools
import json
import os
import pathlib
import sys
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from neo4j import GraphDatabase  # noqa: E402
from neo4j.exceptions import DriverError, Neo4jError  # noqa: E402

from verifier import llm_cex  # noqa: E402
from verifier.schema import use  # noqa: E402

from . import db, introspect, optimize, verify  # noqa: E402
from .cli import DEFAULT_URI, InputError, clean_query, parse_params  # noqa: E402

server = MCPServer("cyphertune", instructions=(
    "Find faster formulations of read-only Cypher queries that return the same results. Every rewrite is checked on "
    "the target database and on small counterexample graphs; the status 'tested' means no counterexample was found, "
    "not that equivalence is proved. The status 'inconclusive' means that the checks could not say anything: do not "
    "use the rewrite on that basis."))
_state: dict = {}
_lock = threading.Lock()      # the scratch database holds one test graph at a time


def _env(name, default=None):
    return os.environ.get(name, default)


def _tool(fn):
    """One call at a time; the errors that the user can act on keep their message."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with _lock:
            try:
                return fn(*args, **kwargs)
            except llm_cex.LLMUnavailable as e:
                raise ToolError(f"the language model is unavailable: {e}") from e
            except (InputError, verify.ScratchError, OSError) as e:
                raise ToolError(str(e)) from e
            except (DriverError, Neo4jError) as e:
                raise ToolError(f"Neo4j: {type(e).__name__}: {db.short(e)}") from e
    return server.tool()(wrapper)


def _driver(prefix: str):
    if prefix not in _state:
        user = _env(f"{prefix}_USER")
        auth = (user, _env(f"{prefix}_PASSWORD")) if user else None
        if prefix == "CYPHERTUNE_SCRATCH":
            uri = _env("CYPHERTUNE_SCRATCH_URI")
            if not uri:
                raise verify.ScratchError("CYPHERTUNE_SCRATCH_URI must point to an empty database, distinct from the target")
            if auth is None and _env("CYPHERTUNE_USER"):
                auth = (_env("CYPHERTUNE_USER"), _env("CYPHERTUNE_PASSWORD"))
        else:
            uri = _env("CYPHERTUNE_URI", DEFAULT_URI)
        _state[prefix] = GraphDatabase.driver(uri, auth=auth, notifications_min_severity="OFF")
    return _state[prefix]


def _target():
    db_name = _env("CYPHERTUNE_DATABASE")
    return _driver("CYPHERTUNE").session(**({"database": db_name} if db_name else {}))


def _scratch():
    return _driver("CYPHERTUNE_SCRATCH").session()


def _schema(session):
    if "schema" not in _state:
        notes = pathlib.Path(_env("CYPHERTUNE_NOTES")).read_text(encoding="utf-8") if _env("CYPHERTUNE_NOTES") else ""
        pairs = tuple(x for x in _env("CYPHERTUNE_UNIQUE_PAIRS", "").split(",") if x)
        _state["schema"] = introspect.introspect(session, notes=notes, index_text=db.indexes(session), unique_pairs=pairs)
    use(_state["schema"])
    return _state["schema"]


def _budget() -> float:
    return float(_env("CYPHERTUNE_MCP_SECONDS", "900"))


@_tool
def get_schema() -> str:
    """The schema of the target database (node kinds, relationship kinds, property types, indexes) as seen by CypherTune."""
    with _target() as s:
        return _schema(s).text


@_tool
def optimize_cypher(query: str, params: str = "{}", timeout_seconds: float = 300, candidates: int = 4) -> str:
    """Find a faster rewrite of a read-only Cypher query.

    params: JSON object (one parameter binding) or list of objects; ISO datetime strings become datetimes.
    Returns a Markdown report: status ('tested', 'inconclusive', 'no verified rewrite', 'out of time', 'llm unavailable'
    or 'unsupported'), the rewrite, the measured speed-up per binding, the verification evidence and the number of
    executions after which the work pays off.
    """
    bindings = parse_params(params)
    cfg = optimize.Config(timeout=timeout_seconds, k=candidates, max_seconds=_budget())
    llm_cex.ready([cfg.model, *cfg.cex_models])
    with _target() as s, _scratch() as ss:
        verify.claim_scratch(s, ss)
        report = optimize.optimize(s, ss, clean_query(query), bindings, _schema(s).text, cfg,
                                   log=lambda m: print(m, file=sys.stderr, flush=True))
    return optimize.markdown(report)


@_tool
def verify_rewrite(original: str, rewrite: str, params: str = "{}", llm_attempts: int = 3) -> str:
    """Look for a counterexample graph on which two Cypher queries return different results.

    Returns JSON: status 'counterexample' (with the graph and parameters), 'tested' (none found within the budget) or
    'inconclusive' (the queries could not be compared in a way that says something; see 'reasons').
    """
    bindings = parse_params(params)
    deadline = time.monotonic() + _budget()
    with _target() as s, _scratch() as ss:
        verify.claim_scratch(s, ss)
        _schema(s)
        res = verify.check(ss, clean_query(original), clean_query(rewrite), bindings, 40, 40, ["gemini-3.8-flash"],
                           llm_attempts, deadline=deadline)
    return json.dumps(res, default=str)


def main():
    server.run("stdio")


if __name__ == "__main__":
    main()

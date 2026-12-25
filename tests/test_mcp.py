"""The three tools, called the way an MCP client calls them."""
import asyncio
import json

import pytest

pytest.importorskip("mcp")

from cyphertune import mcp_server  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from verifier import llm_cex  # noqa: E402

from conftest import PEOPLE  # noqa: E402

COUNT = "MATCH (p:Person)-[:KNOWS]->(q:Person) WHERE p.id = $x RETURN count(q) AS n;"


@pytest.fixture
def call(uris, monkeypatch):
    monkeypatch.setenv("CYPHERTUNE_URI", uris[0])
    monkeypatch.setenv("CYPHERTUNE_SCRATCH_URI", uris[1])
    monkeypatch.setattr(mcp_server, "_state", {})

    def tool(name, **args):
        res = asyncio.run(mcp_server.server.call_tool(name, args))
        return res.content[0].text
    yield tool
    for driver in [v for k, v in mcp_server._state.items() if k != "schema"]:
        driver.close()


def test_tools_are_listed():
    tools = asyncio.run(mcp_server.server.list_tools())
    assert {t.name for t in tools} == {"get_schema", "optimize_cypher", "verify_rewrite"}
    assert "original" in next(t for t in tools if t.name == "verify_rewrite").model_dump_json()


def test_get_schema_needs_no_scratch_database(call, target, monkeypatch):
    monkeypatch.delenv("CYPHERTUNE_SCRATCH_URI")
    assert "KNOWS" in call("get_schema")


def test_verify_rewrite(call, target, scratch):
    args = {"original": COUNT, "params": '{"x": 7}', "llm_attempts": 0}
    assert json.loads(call("verify_rewrite", rewrite=COUNT, **args))["status"] == "tested"
    distinct = COUNT.replace("count(q)", "count(DISTINCT q)")
    assert json.loads(call("verify_rewrite", rewrite=distinct, **args))["status"] == "counterexample"


def test_verify_rewrite_without_a_model_is_inconclusive(call, target, scratch, monkeypatch):
    monkeypatch.setattr(llm_cex, "PROJECT", "")
    res = json.loads(call("verify_rewrite", original=COUNT, rewrite=COUNT, params='{"x": 7}'))
    assert res["status"] == "inconclusive"


def test_target_given_as_scratch_is_refused_even_when_the_target_is_the_default_one(call, uris, people, monkeypatch):
    monkeypatch.delenv("CYPHERTUNE_URI")
    monkeypatch.setattr(mcp_server, "DEFAULT_URI", uris[0])
    monkeypatch.setenv("CYPHERTUNE_SCRATCH_URI", uris[0])
    with pytest.raises(ToolError, match="is the target database"):
        call("verify_rewrite", original=COUNT, rewrite=COUNT, params='{"x": 7}', llm_attempts=0)
    assert people() == PEOPLE


def test_optimize_without_a_model_says_what_is_missing(call, target, scratch, monkeypatch):
    monkeypatch.setattr(llm_cex, "PROJECT", "")
    with pytest.raises(ToolError, match="CYPHERTUNE_GCP_PROJECT"):
        call("optimize_cypher", query=COUNT, params='{"x": 7}')


def test_the_time_budget_makes_the_check_inconclusive(call, target, scratch, monkeypatch):
    monkeypatch.setenv("CYPHERTUNE_MCP_SECONDS", "0.000001")
    res = json.loads(call("verify_rewrite", original=COUNT, rewrite=COUNT, params='{"x": 7}', llm_attempts=0))
    assert res["status"] == "inconclusive" and "time budget" in res["reasons"][0]


def test_bad_parameters_are_explained(call, target, scratch):
    with pytest.raises(ToolError, match="parameters"):
        call("verify_rewrite", original=COUNT, rewrite=COUNT, params="[]", llm_attempts=0)

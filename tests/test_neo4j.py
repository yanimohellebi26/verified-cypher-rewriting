"""End to end on two disposable Neo4j databases, through the command line, with a fake language model."""
import json

import pytest

from cyphertune import cli, optimize
from verifier import llm_cex

from conftest import PEOPLE

COUNT = "MATCH (p:Person)-[:KNOWS]->(q:Person) WHERE p.id = $x RETURN count(q) AS n"
COUNT_DISTINCT = COUNT.replace("count(q)", "count(DISTINCT q)")


@pytest.fixture
def run(uris, capsys):
    def call(*args, uri=uris[0], scratch_uri=uris[1]):
        code = cli.main([*args, "--uri", uri, "--scratch-uri", scratch_uri])
        out = capsys.readouterr()
        return code, out.out, out.err
    return call


def verify(run, original, rewrite, params='{"x": 7}', *more, **uris):
    more = more or ("--cex-attempts", "0")
    code, out, err = run("verify", original, rewrite, "--params", params, "--random-budget", "40", "--directed-budget", "40",
                         *more, **uris)
    return code, json.loads(out) if out else None, err


def answers(monkeypatch, *texts):
    """The language model gives these answers, then repeats the last one."""
    left = list(texts)

    def chat(model, messages, **kw):
        text = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(text, Exception):
            raise text
        return text, {"in": 1, "out": 1, "seconds": 0.0, "truncated": False}
    monkeypatch.setattr(llm_cex, "chat", chat)
    monkeypatch.setattr("cyphertune.rewrite.chat", chat)
    monkeypatch.setattr(llm_cex, "ready", lambda models: None)


GRAPH = json.dumps({"reason": "one friend", "params": {"x": 1}, "nodes": [{"id": "a", "label": "Person", "props": {"id": 1}},
                    {"id": "b", "label": "Person", "props": {"id": 2}}], "rels": [{"type": "KNOWS", "from": "a", "to": "b"}]})


# ---- the target database is never wiped

def other_spelling(uri):
    return uri.replace("127.0.0.1", "localhost") if "127.0.0.1" in uri else uri.replace("localhost", "127.0.0.1")


@pytest.mark.parametrize("more", [(), ("--wipe-scratch",)])
@pytest.mark.parametrize("spelling", [str, other_spelling, lambda u: u.upper().replace("BOLT", "bolt"), lambda u: u + "/",
                                      lambda u: u.replace("bolt://", "neo4j://")])
def test_target_given_as_scratch_is_refused(run, uris, people, spelling, more):
    before = people()
    code, res, err = verify(run, COUNT, COUNT, '{"x": 7}', "--cex-attempts", "0", *more, scratch_uri=spelling(uris[0]))
    assert people() == before == PEOPLE
    assert code == 2 and res is None


def test_an_empty_target_given_as_scratch_is_refused(run, uris, target):
    target.run("MATCH (n) DETACH DELETE n").consume()
    code, _, err = verify(run, COUNT, COUNT, scratch_uri=other_spelling(uris[0]))
    assert code == 2 and "is the target database" in err


def test_a_database_with_data_is_not_taken_as_scratch(run, target, scratch):
    scratch.run("CREATE (:Invoice {id: 1})").consume()
    code, _, err = verify(run, COUNT, COUNT)
    assert code == 2 and "nothing was deleted" in err
    assert scratch.run("MATCH (n:Invoice) RETURN count(n) AS n").single()["n"] == 1
    assert verify(run, COUNT, COUNT, '{"x": 7}', "--cex-attempts", "0", "--wipe-scratch")[0] == 0
    # from now on it is a scratch database, whatever graph the last run left in it
    scratch.run("CREATE (:Person {id: 1})").consume()
    assert verify(run, COUNT, COUNT)[0] == 0


def test_the_library_does_not_wipe_a_database_that_was_not_claimed(scratch):
    from cyphertune import verify as v
    scratch.run("CREATE (:Invoice {id: 1})").consume()
    with pytest.raises(v.ScratchError):
        v.small_graphs(scratch, COUNT, COUNT, [{"x": 7}], 1, 1)
    assert scratch.run("MATCH (n:Invoice) RETURN count(n) AS n").single()["n"] == 1


# ---- 'tested' only after real comparisons

def test_equivalent_queries_are_tested(run, target, scratch):
    code, res, _ = verify(run, COUNT, COUNT.replace("WHERE p.id = $x", "WHERE $x = p.id"))
    assert (code, res["status"]) == (0, "tested")
    assert res["coverage"]["graphs"] == res["small_graphs"]["tried"]["compared"] == 80
    assert all(c["matched"] > 20 for c in res["coverage"]["clauses"])


def test_counterexample(run, target, scratch):
    code, res, _ = verify(run, COUNT, COUNT_DISTINCT)
    assert (code, res["status"]) == (1, "counterexample")
    assert res["results_on_minimal"]["original"] != res["results_on_minimal"]["rewrite"]
    assert res["minimal"]["nodes"]


@pytest.mark.parametrize("original, rewrite, params, reason", [
    (COUNT, COUNT.replace("count(q)", "cnt(q)"), '{"x": 7}', "rewrite query cannot be checked"),
    (COUNT, "MATCH (p:Person) SET p.id = 1 RETURN count(p) AS n", '{"x": 7}', "not read-only"),
    (COUNT, COUNT, '{"y": 7}', "never compared: original: "),
    ("MATCH (p:Person) RETURN 1 / 0 AS n", "MATCH (p:Person) RETURN 1 / 0 AS n", "{}", "never compared: original: "),
])
def test_nothing_compared_is_inconclusive(run, target, scratch, original, rewrite, params, reason):
    code, res, err = verify(run, original, rewrite, params)
    assert (code, res["status"]) == (3, "inconclusive")
    assert reason in " ".join(res["reasons"]) and reason in err


def test_no_search_at_all_is_inconclusive(run, target, scratch):
    code, out, _ = run("verify", COUNT, COUNT, "--params", '{"x": 7}', "--random-budget", "0", "--directed-budget", "0",
                       "--cex-attempts", "0")
    assert (code, json.loads(out)["status"]) == (3, "inconclusive")


@pytest.mark.parametrize("answer", [llm_cex.LLMUnavailable("no project"), "not JSON"])
def test_model_that_did_not_answer_is_inconclusive(run, target, scratch, monkeypatch, answer):
    answers(monkeypatch, answer)
    code, res, _ = verify(run, COUNT, COUNT, '{"x": 7}', "--cex-attempts", "2")
    assert (code, res["status"]) == (3, "inconclusive")
    assert "compared nothing" in res["reasons"][0]
    assert res["log"][0]["compared"] == 0


def test_model_not_configured_is_inconclusive(run, target, scratch, monkeypatch):
    monkeypatch.setattr(llm_cex, "PROJECT", "")
    code, res, _ = verify(run, COUNT, COUNT, '{"x": 7}', "--cex-attempts", "3")
    assert (code, res["status"]) == (3, "inconclusive")
    assert res["log"][0]["attempts"] == 0 and "CYPHERTUNE_GCP_PROJECT" in res["reasons"][0]


def test_model_graph_is_confirmed_by_execution(run, target, scratch, monkeypatch):
    answers(monkeypatch, GRAPH)
    rewrite = COUNT.replace("count(q)", "count(q) + 1")
    code, out, _ = run("verify", COUNT, rewrite, "--params", '{"x": 7}', "--random-budget", "0", "--directed-budget", "0")
    res = json.loads(out)
    assert (code, res["status"], res["method"]) == (1, "counterexample", "llm:gemini-3.8-flash")


# ---- queries anchored in the WHERE clause

ANCHORED = "MATCH (p:Person)-[r:KNOWS]->(q:Person) WHERE {} RETURN count(q) AS n"


@pytest.mark.parametrize("where, params", [
    ("p.id = $x", '{"x": 7}'),
    ("$x = p.id", '{"x": 7}'),
    ("p.uid = 77", "{}"),
    ("p.uid IN $x", '{"x": [70, 71]}'),
    ("p.id IN [70, 71]", "{}"),
    ("p.name = 'p12'", "{}"),
    ("p.name STARTS WITH 'p12'", "{}"),
    ("p.score > 1000.5", "{}"),
    ("r.rate > 1000.5", "{}"),
    ("r.since = 1789", "{}"),
    ("p.born = $d", '{"d": {"$date": "1990-03-01"}}'),
    ("p.born >= date('2030-01-01')", "{}"),
])
def test_where_anchor_is_exercised(run, target, scratch, where, params):
    q = ANCHORED.format(where)
    code, res, _ = verify(run, q, q.replace("count(q)", "count(DISTINCT q)"), params)
    assert (code, res["status"]) == (1, "counterexample")
    code, res, _ = verify(run, q, q, params)
    assert (code, res["status"]) == (0, "tested")
    assert min(c["matched"] for c in res["coverage"]["clauses"]) >= 5


@pytest.mark.parametrize("query", [
    "MATCH (p:Person) WHERE elementId(p) = 'nowhere' RETURN count(p) AS n",
    "MATCH (p:Person) WHERE p.name =~ 'Zorg[0-9]+' RETURN count(p) AS n",
    "MATCH (p:Person) OPTIONAL MATCH (p)-[:KNOWS]->(q) WHERE q.name =~ 'Zorg[0-9]+' RETURN p.id AS id, count(q) AS n",
    "MATCH (p:Person) WITH count(p) AS c MATCH (q:Person) WHERE q.name =~ 'Zorg[0-9]+' RETURN count(q) AS n",
    "CALL { MATCH (p:Person) WHERE p.name =~ 'Zorg[0-9]+' RETURN count(p) AS n } RETURN n",
    "MATCH (p:Robot) RETURN count(p) AS n",
    "RETURN 1 AS n",
])
def test_pattern_that_never_occurs_is_inconclusive(run, target, scratch, query):
    code, res, _ = verify(run, query, query)
    assert (code, res["status"]) == (3, "inconclusive")
    assert "matched nothing" in res["reasons"][0] or "empty database" in res["reasons"][0]


def test_measuring_leaves_the_test_graph_in_place(target, scratch):
    from cyphertune.coverage import Coverage
    scratch.run("CREATE (:Person {id: 7})-[:KNOWS]->(:Person {id: 8})").consume()
    cov = Coverage(COUNT, COUNT)
    cov.observe(scratch, {"x": 7}, {"rows": [(1,)]})
    assert scratch.run("MATCH (n) RETURN count(n) AS n").single()["n"] == 2
    assert cov.report()["nonempty"] == 1 and cov.gaps() == []


# ---- formats of the README, and errors

def test_date_parameters_reach_the_model(run, target, scratch, monkeypatch):
    answers(monkeypatch, GRAPH.replace('"x": 1', '"d": "1990-03-01", "ds": ["1990-03-02"]'))
    q = "MATCH (p:Person)-[:KNOWS]->(q) WHERE p.born >= $d OR p.born IN $ds RETURN count(q) AS n"
    code, res, err = verify(run, q, q, '{"d": {"$date": "1990-02-01"}, "ds": [{"$date": "1990-02-01"}]}', "--cex-attempts", "1")
    assert res["log"][0]["compared"] == 1, err
    assert (code, res["status"]) == (0, "tested")


def test_query_and_parameter_files(run, target, scratch, tmp_path):
    (tmp_path / "a.cypher").write_text(COUNT + ";\n")
    (tmp_path / "p.json").write_text('[{"x": 7}, {"x": 8}]')
    long_query = COUNT + " // " + "x" * 5000
    code, res, _ = verify(run, str(tmp_path / "a.cypher"), long_query, str(tmp_path / "p.json"))
    assert (code, res["status"]) == (0, "tested")


def test_unreachable_database_is_a_short_error(run, uris, target):
    code, res, err = verify(run, COUNT, COUNT, scratch_uri="bolt://127.0.0.1:1")
    assert code == 2 and "Traceback" not in err and err.startswith("cyphertune: Neo4j")


# ---- optimize

FAST = "MATCH (p:Person)-[:KNOWS]->(q:Person) WHERE p.id = $x RETURN count(DISTINCT q) AS n"


def rewrites(*queries):
    return json.dumps({"candidates": [{"idea": "fewer rows", "query": q} for q in queries]})


def run_optimize(run, *more):
    return run("optimize", FAST, "--params", '{"x": 7}', "--k", "1", "--rounds", "1", *more)


def test_optimize_without_a_model_stops_before_any_query(run, target, scratch, monkeypatch):
    monkeypatch.setattr(llm_cex, "PROJECT", "")
    monkeypatch.setattr(optimize, "optimize", lambda *a, **k: pytest.fail("the optimisation started"))
    code, _, err = run_optimize(run)
    assert code == 3 and "CYPHERTUNE_GCP_PROJECT" in err


def test_optimize_reports_a_model_failure(run, target, scratch, monkeypatch):
    answers(monkeypatch, llm_cex.LLMUnavailable("blocked"))
    code, out, _ = run_optimize(run)
    assert code == 3 and "Status: **llm unavailable**" in out and "blocked" in out


def optimise_directly(target, scratch, query, cfg):
    from cyphertune import verify as v
    from cyphertune.introspect import introspect
    from verifier.schema import use
    schema = introspect(target)
    use(schema)
    v.claim_scratch(target, scratch)
    return optimize.optimize(target, scratch, query, [{"x": 7}], schema.text, cfg, log=lambda m: None)


def test_optimize_rejects_a_rewrite_that_is_right_on_the_target_only(target, scratch, monkeypatch):
    answers(monkeypatch, rewrites(FAST.replace("count(DISTINCT q)", "count(q)")))       # wrong with parallel relationships
    cfg = optimize.Config(min_speedup=0.0, k=1, rounds=1, repeats=1, cex_attempts=0)
    report = optimise_directly(target, scratch, FAST, cfg)
    assert report["candidates"][0]["target_verdict"] == "equal"
    assert (report["status"], report["candidates"][0]["status"]) == ("no verified rewrite", "counterexample")
    assert "counterexample" in optimize.markdown(report)


def test_optimize_counts_only_the_proposals_it_compared(target, scratch, monkeypatch):
    answers(monkeypatch, rewrites(FAST), GRAPH, "not JSON", GRAPH)
    cfg = optimize.Config(min_speedup=0.0, k=1, rounds=1, repeats=1, cex_attempts=3)
    report = optimise_directly(target, scratch, FAST, cfg)
    assert report["status"] == "tested", report
    assert report["verification"]["llm_proposals"] == 2
    assert "nor among 2 counterexamples" in optimize.markdown(report)


def test_optimize_does_not_propose_an_inconclusive_rewrite(target, scratch, monkeypatch):
    llm_down = llm_cex.LLMUnavailable("quota")
    answers(monkeypatch, rewrites(FAST), llm_down)
    cfg = optimize.Config(min_speedup=0.0, k=1, rounds=1, repeats=1)
    report = optimise_directly(target, scratch, FAST, cfg)
    assert report["status"] == "inconclusive" and "quota" in report["reason"]
    assert "rewrite" not in report and "inconclusive" in optimize.markdown(report)


def test_optimize_stops_at_the_time_limit(target, scratch, monkeypatch):
    answers(monkeypatch, rewrites(FAST))
    report = optimise_directly(target, scratch, FAST, optimize.Config(max_seconds=1e-9))
    assert report["status"] == "out of time" and "out of time" in optimize.markdown(report)

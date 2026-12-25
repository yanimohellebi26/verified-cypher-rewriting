"""The tests that need Neo4j use two databases that are wiped: set CYPHERTUNE_TEST_TARGET and CYPHERTUNE_TEST_SCRATCH to two
empty, disposable servers (see README). Without them these tests are skipped; the CI sets both."""
import os

import pytest

from neo4j import GraphDatabase

PEOPLE = 200


@pytest.fixture(scope="session")
def uris():
    target, scratch = os.environ.get("CYPHERTUNE_TEST_TARGET"), os.environ.get("CYPHERTUNE_TEST_SCRATCH")
    if not target or not scratch:
        pytest.skip("CYPHERTUNE_TEST_TARGET and CYPHERTUNE_TEST_SCRATCH are not set")
    return target, scratch


@pytest.fixture
def scratch(uris):
    with GraphDatabase.driver(uris[1], notifications_min_severity="OFF") as d, d.session() as s:
        assert s.run("MATCH (n) RETURN count(n) AS n").single()["n"] <= 1000, "not a disposable database"
        s.run("MATCH (n) DETACH DELETE n").consume()
        s.run("DROP INDEX cyphertune_scratch IF EXISTS").consume()
        yield s
        s.run("MATCH (n) DETACH DELETE n").consume()
        s.run("DROP INDEX cyphertune_scratch IF EXISTS").consume()


@pytest.fixture
def target(uris):
    """A small social network: PEOPLE persons in a ring of KNOWS relationships."""
    with GraphDatabase.driver(uris[0], notifications_min_severity="OFF") as d, d.session() as s:
        n = s.run("MATCH (n) WHERE NOT n:Person RETURN count(n) AS n").single()["n"]
        assert n == 0, "not a disposable database"
        s.run("MATCH (n) DETACH DELETE n").consume()
        s.run("DROP INDEX cyphertune_scratch IF EXISTS").consume()
        s.run("UNWIND range(1, $n) AS i CREATE (:Person {id: i, uid: i, name: 'p' + i, score: i / 2.0, "
              "born: date('1990-01-01') + duration({days: i})})", n=PEOPLE).consume()
        s.run("MATCH (a:Person), (b:Person) WHERE b.id = a.id % $n + 1 "
              "CREATE (a)-[:KNOWS {rate: a.id / 3.0, since: 2000 + a.id % 20}]->(b)", n=PEOPLE).consume()
        yield s
        s.run("MATCH (n) DETACH DELETE n").consume()


@pytest.fixture
def people(target):
    return lambda: target.run("MATCH (n) RETURN count(n) AS n").single()["n"]

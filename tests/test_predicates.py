import datetime as dt

from cyphertune.coverage import match_clauses
from verifier.predicates import boundary_values, comparisons, equalities, evaluate, fit
from verifier.schema import Schema

UTC = dt.timezone.utc


def test_literals_and_parameters():
    p = {"x": 3, "d": dt.date(2012, 1, 1)}
    assert [evaluate(t, p) for t in ("$x", "-4", "1000.5", "'a b'", "TRUE", "[1, 'b', $x]", "$d", "$missing", "q.id", "$x.y")] == [
        3, -4, 1000.5, "a b", True, [1, "b", 3], dt.date(2012, 1, 1), None, None, None]
    assert evaluate("date('2012-01-01')", {}) == dt.date(2012, 1, 1)
    assert evaluate("datetime('2012-01-01T00:00:00Z')", {}) == evaluate("datetime($d)", p) == dt.datetime(2012, 1, 1, tzinfo=UTC)


def test_values_take_the_type_of_the_property():
    assert fit(1000.5, Schema.INT) == 1000 and fit(3, Schema.FLOAT) == 3.0
    assert fit(dt.date(2012, 1, 1), Schema.DT) == dt.datetime(2012, 1, 1, tzinfo=UTC)
    assert fit("3", Schema.INT) is None and fit(True, Schema.INT) is None and fit(1e300, Schema.INT) is None


def test_comparisons_in_both_directions():
    text = "WHERE p.id = $x AND 5 <= q.age < 9 AND r.uid IN [1, 2] AND 'en' IN m.langs AND n.name STARTS WITH 'A' // z.id = 1"
    got = {(c.var, c.prop, c.op): c.values for c in comparisons(text, {"x": 7})}
    assert got == {("p", "id", "="): [7, 8, 6], ("q", "age", "<"): [9, 10, 8], ("q", "age", "<="): [5, 6, 4],
                   ("r", "uid", "IN"): [1, 2], ("m", "langs", "HAS"): [["en"]], ("n", "name", "STARTS WITH"): ["A"]}


def test_boundary_with_a_duration():
    d = dt.datetime(2012, 1, 1, tzinfo=UTC)
    vals = boundary_values("m.creationDate < $date + duration({days: $n})", {"date": d, "n": 2})[("m", "creationDate")]
    assert vals[0] == d + dt.timedelta(days=2)


def test_only_plain_equalities_become_anchors():
    text = "a.id = $x AND NOT b.id = $x AND (c.n = 1 OR c.n = 2) AND d.n = $x + 1 AND e.n <> 3 AND f.s =~ 'x'"
    assert equalities(text, {"x": 7}) == {("a", "id"): "$x"}


def test_match_clauses_are_cut_after_each_match():
    q = ("MATCH (a:A) WHERE a.s STARTS WITH 'MATCH (' AND EXISTS { MATCH (a)-->(z) RETURN z } // MATCH (c)\n"
         "OPTIONAL MATCH (a)-->(b)\nWITH a, count(b) AS n ORDER BY n LIMIT 3 MATCH (a)-->(c) RETURN a, c "
         "UNION MATCH (u:U) RETURN u AS a, 1 AS c")
    clauses = match_clauses(q)
    assert [c.split()[0] + " " + c.split()[1] for c, _ in clauses] == ["MATCH (a:A)", "OPTIONAL MATCH", "MATCH (a)-->(c)",
                                                                      "MATCH (u:U)"]
    assert clauses[1][1].endswith("MATCH (a)-->(b)\n\nRETURN 1 AS matched LIMIT 1") and "OPTIONAL" not in clauses[1][1]
    assert clauses[2][1].startswith("MATCH (a:A)") and clauses[3][1].lstrip().startswith("MATCH (u:U)")

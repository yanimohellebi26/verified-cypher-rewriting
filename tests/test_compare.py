from verifier.graphs import compare, has_order_by, order_columns

K = ["name", "n"]
Q = "MATCH (x) RETURN x.name AS name, x.n AS n ORDER BY n DESC LIMIT 3"
QT = "MATCH (x) RETURN x.name AS name, x.n AS n ORDER BY n DESC, name ASC LIMIT 3"
QB = "MATCH (x) RETURN x.name AS name, x.n AS n"


def test_identical_rows_are_equal():
    assert compare([("a", 2), ("b", 1)], [("a", 2), ("b", 1)], K, Q) == "equal"


def test_reordering_inside_a_tie_group_is_allowed():
    assert compare([("a", 1), ("b", 1)], [("b", 1), ("a", 1)], K, Q) == "equal_ties"


def test_choice_of_tied_rows_cut_by_limit_is_allowed():
    assert compare([("a", 3), ("b", 1), ("c", 1)], [("a", 3), ("b", 1), ("d", 1)], K, Q) == "equal_ties"


def test_single_row_difference_is_a_difference_when_not_truncated():
    assert compare([("a", 2)], [("b", 2)], K, Q) == "differ"


def test_last_row_difference_is_a_difference_when_its_tie_group_has_one_row():
    assert compare([("a", 3), ("b", 2), ("c", 1)], [("a", 3), ("b", 2), ("d", 1)], K, Q) == "differ"


def test_swapped_rows_differ_under_a_total_order():
    assert compare([("a", 1), ("b", 1)], [("b", 1), ("a", 1)], K, QT) == "differ"


def test_without_order_by_results_are_bags():
    assert compare([("a", 1), ("b", 2)], [("b", 2), ("a", 1)], K, QB) == "equal"
    assert compare([("a", 1), ("a", 1)], [("a", 1)], K, QB) == "differ"


def test_order_by_detection_uses_the_final_return():
    assert has_order_by("MATCH (x)\nWITH x ORDER BY x.n LIMIT 1\nRETURN x.n AS n") is False
    assert has_order_by("MATCH (x) RETURN x.n AS n ORDER BY n")


def test_order_items_must_be_returned_columns():
    assert order_columns("MATCH (x) RETURN x.name AS name, x.n AS n ORDER BY n DESC, name", K) == [1, 0]
    assert order_columns("MATCH (x) RETURN x.name AS name ORDER BY x.n", ["name"]) is None

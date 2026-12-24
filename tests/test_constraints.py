from verifier import graphs
from verifier.schema import ACTIVE, use
from verifier import schema_ldbc


def test_unique_pair_constraint_drops_duplicates_in_either_direction():
    use(schema_ldbc.SCHEMA)
    ACTIVE.unique_pairs = {"KNOWS"}
    try:
        g = graphs.Graph(nodes=[{"k": 0, "kind": "Person", "props": {}}, {"k": 1, "kind": "Person", "props": {}}],
                         rels=[{"type": "KNOWS", "src": 0, "dst": 1, "props": {}},
                               {"type": "KNOWS", "src": 1, "dst": 0, "props": {}},
                               {"type": "KNOWS", "src": 0, "dst": 1, "props": {}},
                               {"type": "LIKES", "src": 0, "dst": 1, "props": {}},
                               {"type": "LIKES", "src": 0, "dst": 1, "props": {}}])
        graphs.enforce_constraints(g)
        assert [r["type"] for r in g.rels] == ["KNOWS", "LIKES", "LIKES"]
        ACTIVE.no_parallel = True
        graphs.enforce_constraints(g)
        assert [r["type"] for r in g.rels] == ["KNOWS", "LIKES"]
    finally:
        ACTIVE.unique_pairs = set()
        ACTIVE.no_parallel = False


def test_mined_constraints_are_enforced():
    from cyphertune.constraints import Constraints
    use(schema_ldbc.SCHEMA)
    ACTIVE.mined = Constraints(out_one={("REPLY_OF", "Comment")}, key={("Tag", "name")}, no_loop={"KNOWS"})
    try:
        g = graphs.Graph(nodes=[{"k": 0, "kind": "Comment", "props": {}}, {"k": 1, "kind": "Post", "props": {}},
                                {"k": 2, "kind": "Comment", "props": {}}, {"k": 3, "kind": "Person", "props": {}},
                                {"k": 4, "kind": "Tag", "props": {"name": "T"}}, {"k": 5, "kind": "Tag", "props": {"name": "T"}}],
                         rels=[{"type": "REPLY_OF", "src": 0, "dst": 1, "props": {}},
                               {"type": "REPLY_OF", "src": 0, "dst": 2, "props": {}},
                               {"type": "REPLY_OF", "src": 2, "dst": 1, "props": {}},
                               {"type": "KNOWS", "src": 3, "dst": 3, "props": {}}])
        graphs.enforce_constraints(g)
        assert [(r["src"], r["dst"]) for r in g.rels] == [(0, 1), (2, 1)]
        assert g.nodes[4]["props"]["name"] == "T" and g.nodes[5]["props"]["name"] != "T"
    finally:
        ACTIVE.mined = None

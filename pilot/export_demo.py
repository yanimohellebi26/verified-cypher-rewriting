"""Replays the 24 held-out cases of pilot 3 on their small graphs and writes the data of the demo page.

    python pilot/export_demo.py            # writes demo/cases.json
    python pilot/export_demo.py --check    # replays and fails if a result differs from demo/cases.json (used in CI)

Needs an empty scratch Neo4j database at CYPHERTUNE_SCRATCH (default bolt://127.0.0.1:27688). It is wiped before each graph;
a database that holds data and that CypherTune has never used is refused.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

os.environ["CYPHERTUNE_CASES"] = "m"
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import verif_pilot as v  # noqa: E402
from cyphertune.verify import claim_scratch  # noqa: E402
from neo4j import GraphDatabase  # noqa: E402

DEMO = pathlib.Path(__file__).resolve().parents[1] / "demo" / "cases.json"
LABELS = {"d1": "Same result on the 3-million-node database", "d3": "60 random small graphs",
          "d5": "60 graphs built from the two queries", "d6": "Graphs proposed by a language model"}


def verdicts() -> dict:
    """What each detector found in the pilot, read from the raw results."""
    found: dict = {}
    for line in v.OUT.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r["stage"] in LABELS:
            hit = bool(r.get("differ") if r["stage"] == "d1" else r.get("found"))
            case = found.setdefault(r["id"], {})
            case[r["stage"]] = case.get(r["stage"], False) or hit
    return found


def plain(x):
    return json.loads(json.dumps(x, default=str))


def main() -> int:
    found, out = verdicts(), []
    driver = GraphDatabase.driver(v.SCRATCH, auth=None)
    with driver.session() as s:
        claim_scratch(None, s)
        for case in v.verif_cases.CASES:
            base, rewrite = v.resolve(case)
            entry = {"id": case["id"], "equivalent": case["kind"] == "pos", "note": case["note"], "base": base.strip(),
                     "rewrite": rewrite.strip(), "caught": found[case["id"]]}
            if case["kind"] == "neg":
                graph, params = v.witness_graph(case)
                v.G.load(s, graph)
                a, b = v.run_keys(s, base, params, 30), v.run_keys(s, rewrite, params, 30)
                verdict = v.G.compare(a["rows"], b["rows"], a["keys"], base)
                if verdict != "differ":
                    raise SystemExit(f"{case['id']}: the witness no longer separates the two queries ({verdict})")
                w = case["witness"]
                entry |= plain({"params": w["params"], "columns": a["keys"], "base_rows": a["rows"], "rewrite_rows": b["rows"],
                                "nodes": w["nodes"], "rels": w["rels"]})
            out.append(entry)
    driver.close()
    text = json.dumps({"detectors": LABELS, "cases": out}, indent=1, ensure_ascii=False) + "\n"
    if "--check" in sys.argv:
        same = DEMO.read_text(encoding="utf-8") == text
        print("demo/cases.json is up to date" if same else "demo/cases.json differs from what Neo4j returns")
        return 0 if same else 1
    DEMO.write_text(text, encoding="utf-8")
    print(f"{len(out)} cases, {sum(not c['equivalent'] for c in out)} separated by their graph")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

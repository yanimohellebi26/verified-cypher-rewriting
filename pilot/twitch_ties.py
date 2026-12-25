"""Pilot 4, analysis made after the results: are the rejected rewrites wrong, or did a LIMIT cut a tie?

    python pilot/twitch_ties.py        # no database needed

For each counterexample of pilot/twitch/results-*.json, computes in Python, on the recorded minimal graph, every row that
the original query could return with its sort key, then checks whether the recorded rows of the original and of the rewrite
are both a valid answer: at each position, a row whose key is the one that the ORDER BY requires there.
"""
from __future__ import annotations

import collections
import json
import pathlib

DIR = pathlib.Path(__file__).resolve().parent / "twitch"


def candidates(qid: str, graph: dict) -> list[tuple[tuple, int]]:
    """(row, sort key) for every row of the original query before its LIMIT."""
    props = {n["k"]: n["props"] for n in graph["nodes"]}
    out = collections.defaultdict(list)
    for r in graph["rels"]:
        out[r["type"]].append((r["from"], r["to"]))
    chat, name = out["CHATTER"], lambda k: props[k].get("name")
    by_user, by_stream = collections.defaultdict(list), collections.defaultdict(list)
    for u, s in chat:
        by_user[u].append(s)
        by_stream[s].append(u)
    if qid == "T01":
        games = {u: {g for s, g in out["PLAYS"] if s in ss} for u, ss in by_user.items()}
        return [((name(u),), len(g)) for u, g in games.items() if g]
    if qid == "T02":
        return [((name(u), len(set(ss))), len(set(ss))) for u, ss in by_user.items()]
    if qid in ("T06", "T07"):
        return [((name(u), len(ss)), len(ss)) for u, ss in by_user.items()]
    if qid == "T16":                                                  # LIMIT without ORDER BY: every row is tied
        return [((name(s), props[s].get("url")), 0) for u, s in chat if (u, s) in out["MODERATOR"]]
    if qid == "T24":
        return [((props[s].get("id"), len(set(us))), len(set(us))) for s, us in by_stream.items()]
    raise KeyError(qid)


def valid(rows: list, cands: list, limit: int) -> bool:
    keys = sorted((k for _, k in cands), reverse=True)[:limit]
    if len(rows) != len(keys):
        return False
    for key in set(keys):
        got = collections.Counter(tuple(r) for r, k in zip(rows, keys) if k == key)
        if got - collections.Counter(row for row, k in cands if k == key):
            return False
    return True


LIMITS = {"T01": 3, "T02": 3, "T06": 5, "T07": 3, "T16": 3, "T24": 1}

if __name__ == "__main__":
    for f in sorted(DIR.glob("results-*.json")):
        for r in json.loads(f.read_text(encoding="utf-8")):
            for c in r["candidates"] or []:
                check = c.get("check") or {}
                if not check.get("found"):
                    continue
                cands, res = candidates(r["id"], check["minimal"]), check["results_on_minimal"]
                ok = {side: valid(res[side], cands, LIMITS[r["id"]]) for side in ("original", "rewrite")}
                print(r["id"], c["id"], c["status"], "| rows before LIMIT:", len(cands), "| valid answer:", ok,
                      "| same rows:", res["original"] == res["rewrite"])

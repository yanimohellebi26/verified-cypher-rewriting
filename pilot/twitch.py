"""Pilot 4: the speed-up on a second dataset, the public Twitch graph of Neo4j (protocol: PREREGISTRATION_T.md).

    python pilot/twitch.py select --parquet data/train.parquet data/test.parquet    # writes pilot/twitch/workload.json
    python pilot/twitch.py run                                                      # writes pilot/twitch/results-1.json
    python pilot/twitch.py report

`run` sends the frozen rewrites of pilot/twitch/rewrites.json through the optimisation loop of CypherTune, in the place
of the answers of a language model. .github/workflows/pilot-twitch.yml runs both steps on a fresh machine.
Findings: FINDINGS_T.md.
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import re
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from neo4j import GraphDatabase  # noqa: E402

from cyphertune import db, introspect, optimize, verify  # noqa: E402
from verifier.schema import use  # noqa: E402

DIR = ROOT / "pilot" / "twitch"
ALIAS = "neo4jlabs_demo_db_twitch"
SCAN_TIMEOUT = 30.0
MIN_SECONDS = 1.0
MAX_ROWS = 10_000
MAX_QUERIES = 25


def shape(q: str) -> str:
    """The query without its literals and aliases: two queries of the same shape count once."""
    q = re.sub(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"", "?", q)
    q = re.sub(r"\b\d+(\.\d+)?\b", "?", q)
    q = re.sub(r"\bAS\s+\w+", "AS _", q, flags=re.I)
    return " ".join(q.split()).lower()


def read_schema(session):
    s = introspect.introspect(session, index_text=db.indexes(session))
    use(s)
    return s


def save(name: str, obj) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / name).write_text(json.dumps(obj, indent=1, default=str, ensure_ascii=False) + "\n", encoding="utf-8")


def load(name: str):
    return json.loads((DIR / name).read_text(encoding="utf-8"))


def cmd_select(a, session):
    import pandas as pd
    d = pd.concat([pd.read_parquet(p) for p in a.parquet])
    d = d[d["database_reference_alias"] == ALIAS].drop_duplicates("cypher")
    counts = {"queries": len(d), "not_read_only_or_invalid": 0, "failed": 0, "timeout": 0, "fast": 0, "too_many_rows": 0,
              "slow": 0}
    slow = []
    for i, (_, r) in enumerate(d.iterrows()):
        q = r["cypher"].strip().rstrip(";")
        qt, err = db.query_type(session, q)
        if err or qt != "r":
            counts["not_read_only_or_invalid"] += 1
            continue
        res = db.run(session, q, {}, SCAN_TIMEOUT)
        if res["ok"]:
            res = db.run(session, q, {}, SCAN_TIMEOUT)       # the warm run is the one that counts
        if not res["ok"]:
            counts["timeout" if res.get("timeout") else "failed"] += 1
        elif res["seconds"] < MIN_SECONDS:
            counts["fast"] += 1
        elif len(res["rows"]) > MAX_ROWS:
            counts["too_many_rows"] += 1
        else:
            counts["slow"] += 1
            slow.append({"instance_id": r["instance_id"], "question": r["question"], "cypher": q,
                         "scan_seconds": round(res["seconds"], 3), "rows": len(res["rows"])})
        if i % 100 == 0:
            print(i, counts, flush=True)
    work, seen = [], set()
    for w in sorted(slow, key=lambda w: -w["scan_seconds"]):
        if shape(w["cypher"]) not in seen:
            seen.add(shape(w["cypher"]))
            work.append(w)
    counts["slow_shapes"] = len(work)
    work = work[:MAX_QUERIES]
    for i, w in enumerate(work):
        w["id"] = f"T{i + 1:02d}"
        w["plan"] = db.plan(session, w["cypher"], {}, 120, profile=True).get("text")
    size = session.run("MATCH (n) WITH count(n) AS nodes MATCH ()-[r]->() RETURN nodes, count(r) AS relationships").single().data()
    save("workload.json", {"counts": counts, "database": size, "schema": read_schema(session).text, "queries": work})


def cmd_run(a, session):
    part, parts = map(int, a.part.split("/"))        # each part runs on its own machine; pairs are never split
    work, frozen = load("workload.json")["queries"][part - 1::parts], load("rewrites.json")
    schema = read_schema(session)
    out = []
    with GraphDatabase.driver(a.scratch_uri, auth=None, notifications_min_severity="OFF") as drv, drv.session() as scratch:
        verify.claim_scratch(session, scratch)
        for w in work:
            cands = frozen.get(w["id"], [])
            print(f"=== {w['id']} {w['cypher'][:110]}", flush=True)
            # the frozen rewrites take the place of the language model; everything after that is the normal loop
            optimize.rewrite.propose = lambda *_a, **_k: (cands, {"calls": 0, "seconds": 0.0, "in": 0, "out": 0})
            cfg = optimize.Config(model="frozen rewrites", k=len(cands), rounds=1, timeout=120, repeats=5, cex_attempts=0,
                                  verify_all=True)
            t0 = time.time()
            rep = optimize.optimize(session, scratch, w["cypher"], [{}], schema.text, cfg, log=lambda m: print(m, flush=True))
            print(f"=== {w['id']}: {rep['status']}, {rep.get('speedup')}, {time.time() - t0:.0f} s", flush=True)
            out.append({"id": w["id"], **{k: rep.get(k) for k in ("status", "reason", "chosen", "speedup", "timing", "original",
                                                                "verification", "candidates")}})
            save(f"results-{part}.json", out)


def cmd_report(a, session=None):
    work = {w["id"]: w for w in load("workload.json")["queries"]}
    res = sorted((r for f in DIR.glob("results-*.json") for r in load(f.name)), key=lambda r: r["id"])
    if [r["id"] for r in res] != sorted(work):
        print("incomplete: no result for " + ", ".join(sorted(set(work) - {r["id"] for r in res})) + "\n")
    print("| Query | Original | Rewrite | Speed-up | Outcome |\n|---|---:|---:|---:|---|")
    gains = []
    for r in res:
        ok = r["status"] == "tested"
        t = r["timing"][0] if ok else {}
        gains.append(r["speedup"] if ok else 1.0)
        cells = [f"{t['original_s']:.2f} s", f"{t['rewrite_s']:.3f} s", f"{r['speedup']:.1f}x"] if ok else [
            f"{(r.get('original') or {}).get('seconds', [None])[0] or 0:.2f} s", "", ""]
        states = ", ".join(f"{c['id']} {c['status']}" for c in r["candidates"] or [])
        print(f"| {r['id']} ({work[r['id']]['instance_id']}) | " + " | ".join(cells) + f" | {states or 'no rewrite'} |")
    n = len(res)
    kept = [g for g, r in zip(gains, res) if r["status"] == "tested"]
    gm = lambda xs: math.exp(sum(map(math.log, xs)) / len(xs)) if xs else float("nan")     # noqa: E731
    print(f"\nqueries: {n}; with a kept rewrite: {len(kept)}; at least 2x: {sum(g >= 2 for g in kept)}; "
          f"geometric mean over the kept rewrites: {gm(kept):.2f}x; over all queries (1x when nothing is kept): {gm(gains):.2f}x")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--uri", default="bolt://127.0.0.1:27687")
    ap.add_argument("--scratch-uri", default="bolt://127.0.0.1:27688")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("select")
    p.add_argument("--parquet", nargs="+", required=True)
    sub.add_parser("run").add_argument("--part", default="1/1", metavar="I/N", help="every N-th query, starting at the I-th")
    sub.add_parser("report")
    args = ap.parse_args()
    if args.cmd == "report":
        cmd_report(args)
    else:
        with GraphDatabase.driver(args.uri, auth=None, notifications_min_severity="OFF") as main_drv, main_drv.session() as s:
            {"select": cmd_select, "run": cmd_run}[args.cmd](args, s)

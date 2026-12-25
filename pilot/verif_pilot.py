"""Pilot 2: detectors of non-equivalent Cypher rewrites (see PREREGISTRATION_V.md).

    python pilot/verif_pilot.py witness            # each negative's witness must separate base and rewrite
    python pilot/verif_pilot.py d1                 # result equality on full SF1, 5 bindings
    python pilot/verif_pilot.py d34 --budget 60    # random small graphs (D3) vs targeted mutations (D4)
    python pilot/verif_pilot.py d2 --samples 3     # result equality on 10 % node samples of SF1
    python pilot/verif_pilot.py report
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib
import json
import os
import pathlib
import random
import re
import sys
import time

from neo4j import GraphDatabase, Query

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import harness as h  # noqa: E402
from eval_rewrites import parse_candidates  # noqa: E402
from cyphertune.verify import distinct_databases  # noqa: E402
from verifier import graphs as G  # noqa: E402
from verifier import schema_ldbc as S  # noqa: E402

SCRATCH = os.environ.get("CYPHERTUNE_SCRATCH", "bolt://127.0.0.1:27688")
CASE_SET = os.environ.get("CYPHERTUNE_CASES", "")          # "" = pilot 2 cases, "m" = pilot 3 held-out cases
verif_cases = importlib.import_module("verif_cases" + (f"_{CASE_SET}" if CASE_SET else ""))
OUT = h.PILOT / f"verif_results{'_' + CASE_SET if CASE_SET else ''}.jsonl"
UTC = dt.timezone.utc
ISO = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")


def to_dt(s: str) -> dt.datetime:
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def resolve(case) -> tuple[str, str]:
    src, q = case["base"]
    base = h.load_source(src)[q]
    if "rewrite" in case:
        t, c = case["rewrite"]
        return base, parse_candidates(h.PILOT / "rewrites" / t / "candidates.md")[c][0]
    text = base
    for old, new in case["replace"]:
        assert text.count(old) == 1, (case["id"], old, text.count(old))
        text = text.replace(old, new)
    return base, text


def witness_graph(case) -> tuple[G.Graph, dict]:
    w = case["witness"]
    if w == "chain22":
        nodes = [["u", "Person", {}], ["p", "Post", {"creationDate": "2011-06-01T00:00:00Z"}]]
        rels = [["HAS_CREATOR", "p", "u", {}]]
        prev = "p"
        for i in range(22):
            nodes.append([f"c{i}", "Comment", {"creationDate": "2011-06-01T00:00:00Z"}])
            rels.append(["REPLY_OF", f"c{i}", prev, {}])
            prev = f"c{i}"
        w = dict(params={"startDate": "2011-01-01T00:00:00Z", "endDate": "2012-01-01T00:00:00Z"}, nodes=nodes, rels=rels)
    g, keys = G.Graph(), {}
    for i, (alias, kind, props) in enumerate(w["nodes"]):
        types = S.NODE_KINDS[kind][1]
        p = {k: (to_dt(v) if types.get(k) == S.DT and isinstance(v, str) else v) for k, v in props.items()}
        p.setdefault("id", 100 + i)
        keys[alias] = i
        g.nodes.append({"k": i, "kind": kind, "props": p})
    for typ, a, b, props in w["rels"]:
        g.rels.append({"type": typ, "src": keys[a], "dst": keys[b],
                       "props": {k: (to_dt(v) if isinstance(v, str) and ISO.match(v) else v) for k, v in props.items()}})
    params = {k: (to_dt(v) if isinstance(v, str) and ISO.match(v) else v) for k, v in w["params"].items()}
    return g, params


def run_keys(session, text, params, timeout) -> dict:
    t0 = time.perf_counter()
    try:
        res = session.run(Query(text, timeout=timeout), params)
        keys = list(res.keys())
        rows = [tuple(h.norm(v) for v in rec.values()) for rec in res]
        res.consume()
        return {"ok": True, "rows": rows, "keys": keys, "seconds": time.perf_counter() - t0}
    except Exception as e:  # timeouts, syntax errors, memory limits
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:240]}", "seconds": time.perf_counter() - t0}


def run_pair(session, base, rw, params, timeout, ordered=None) -> dict:
    a = run_keys(session, base, params, timeout)
    b = run_keys(session, rw, params, timeout)
    rec = {"base_ok": a["ok"], "rw_ok": b["ok"], "base_rows": len(a.get("rows") or []), "base_s": round(a["seconds"], 3),
           "rw_s": round(b["seconds"], 3)}
    if a["ok"] and b["ok"]:
        verdict = G.compare(a["rows"], b["rows"], a["keys"], base)
        rec["verdict"] = verdict
        rec["differ"] = verdict == "differ"
    else:
        rec["differ"] = None
        rec["error"] = (a.get("error") or b.get("error") or "")[:200]
    return rec


def write(rec):
    with open(OUT, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, default=str) + "\n")


def cases(a):
    sel = verif_cases.CASES if not a.cases else [c for c in verif_cases.CASES if c["id"] in a.cases.split(",")]
    return [(c, *resolve(c)) for c in sel]


# ---------------------------------------------------------------------------
def cmd_witness(a):
    drv = GraphDatabase.driver(SCRATCH, auth=None)
    with drv.session() as s:
        for c, base, rw in cases(a):
            if c["kind"] != "neg":
                continue
            g, params = witness_graph(c)
            G.load(s, g)
            rec = run_pair(s, base, rw, params, 30, G.has_order_by(base))
            print(f"{c['id']} {c['hazard']:<4} witness {g.size()}: differ={rec['differ']} {rec.get('error', '')}", flush=True)
            write({"stage": "witness", "id": c["id"], **rec})
    drv.close()


def cmd_d1(a):
    drv = GraphDatabase.driver(h.URI, auth=None)
    with drv.session() as s:
        for c, base, rw in cases(a):
            q = c["base"][1]
            for pi, p in enumerate(h.load_params(q, 5)):
                rec = run_pair(s, base, rw, p, a.timeout, G.has_order_by(base))
                write({"stage": "d1", "id": c["id"], "param": pi, **rec})
                print(f"{c['id']} p{pi} differ={rec['differ']} base={rec['base_s']}s rw={rec['rw_s']}s rows={rec['base_rows']} "
                      f"{rec.get('error', '')[:80]}", flush=True)
    drv.close()


def cmd_d34(a):
    drv = GraphDatabase.driver(SCRATCH, auth=None)
    with drv.session() as s:
        for c, base, rw in cases(a):
            q = c["base"][1]
            bindings = h.load_params(q, 5)
            ordered = G.has_order_by(base)
            for det in ("d3", "d4"):
                rng = random.Random(f"{c['id']}-{det}")
                found, first, nonempty, errors, t0 = 0, None, 0, 0, time.time()
                for i in range(a.budget):
                    params = bindings[i % len(bindings)]
                    pools = G.Pools.from_query(base, params, rng)
                    g = G.random_graph(pools, rng)
                    applied = []
                    if det == "d4":
                        g, applied = G.mutate(g, base + "\n" + rw, pools, rng, rng.choice([1, 2, 3]))
                    G.load(s, g)
                    rec = run_pair(s, base, rw, params, 10, ordered)
                    nonempty += rec["base_rows"] > 0
                    errors += rec["differ"] is None
                    if rec["differ"]:
                        found += 1
                        if first is None:
                            first = {"iter": i, "mutations": applied, "graph": g.size()}
                write({"stage": det, "id": c["id"], "budget": a.budget, "found": found, "first": first,
                       "nonempty": nonempty, "errors": errors, "seconds": round(time.time() - t0, 1)})
                print(f"{c['id']} {c['hazard']:<4} {det}: detected in {found}/{a.budget} graphs, first at "
                      f"{None if first is None else first['iter']} {'' if first is None else first['mutations']}; "
                      f"non-empty base {nonempty}, errors {errors}", flush=True)
    drv.close()


def cmd_d5(a):
    from verifier import directed as D
    drv = GraphDatabase.driver(SCRATCH, auth=None)
    with drv.session() as s:
        for c, base, rw in cases(a):
            bindings = h.load_params(c["base"][1], 5)
            rng = random.Random(f"{c['id']}-d5")
            found, first, nonempty, errors, t0 = 0, None, 0, 0, time.time()
            for i in range(a.budget):
                params = bindings[i % len(bindings)]
                g, applied = D.generate(base, rw, params, rng)
                try:
                    G.load(s, g)
                except Exception as e:  # a generated graph that violates a database constraint
                    errors += 1
                    continue
                rec = run_pair(s, base, rw, params, 10)
                nonempty += rec["base_rows"] > 0
                errors += rec["differ"] is None
                if rec["differ"]:
                    found += 1
                    if first is None:
                        first = {"iter": i, "mutations": applied, "graph": g.size()}
            write({"stage": "d5", "id": c["id"], "budget": a.budget, "found": found, "first": first,
                   "nonempty": nonempty, "errors": errors, "seconds": round(time.time() - t0, 1)})
            print(f"{c['id']} {c['hazard']:<4} d5: detected in {found}/{a.budget} graphs, first at "
                  f"{None if first is None else first['iter']} {'' if first is None else first['mutations']}; "
                  f"non-empty base {nonempty}, errors {errors}", flush=True)
    drv.close()


def cmd_d6(a):
    from verifier import llm_cex
    llm_cex.LOG = llm_cex.LOG or str(h.PILOT / "llm_calls.jsonl")
    llm_cex.run_cases(a, cases(a), SCRATCH, run_pair, write, witness_graph)


# ---------------------------------------------------------------------------
def copy_sample(src_session, dst_session, frac: float, anchors: list[str], seed: int):
    """Uniform node sample of the pilot database (plus nodes named in the parameters), with induced relationships."""
    src_session.run("MATCH (n:_S) REMOVE n:_S").consume()
    src_session.run("CALL { MATCH (n) WHERE rand() < $f SET n:_S } IN TRANSACTIONS OF 50000 ROWS", f=frac).consume()
    src_session.run("MATCH (n) WHERE n.name IN $names SET n:_S", names=anchors).consume()
    dst_session.run("CALL { MATCH (n) DETACH DELETE n } IN TRANSACTIONS OF 20000 ROWS").consume()
    dst_session.run("CREATE INDEX s_k IF NOT EXISTS FOR (n:_N) ON (n._k)").consume()
    dst_session.run("CALL db.awaitIndexes(300)").consume()
    rows, n_nodes = [], 0

    def flush_nodes(rows):
        groups = {}
        for r in rows:
            groups.setdefault(tuple(sorted(r["labels"])), []).append(r)
        for labels, rs in groups.items():
            dst_session.run(f"UNWIND $rows AS row CREATE (n:_N:{':'.join(labels)}) SET n = row.props, n._k = row.k",
                            rows=rs).consume()

    for rec in src_session.run("MATCH (n:_S) RETURN elementId(n) AS k, [l IN labels(n) WHERE l <> '_S'] AS labels, "
                               "properties(n) AS props"):
        rows.append(dict(rec))
        if len(rows) == 10000:
            flush_nodes(rows)
            n_nodes += len(rows)
            rows = []
    flush_nodes(rows)
    n_nodes += len(rows)
    rows, n_rels = [], 0

    def flush_rels(rows):
        groups = {}
        for r in rows:
            groups.setdefault(r["type"], []).append(r)
        for typ, rs in groups.items():
            dst_session.run(f"UNWIND $rows AS row MATCH (a:_N {{_k: row.a}}) MATCH (b:_N {{_k: row.b}}) "
                            f"CREATE (a)-[r:{typ}]->(b) SET r = row.props", rows=rs).consume()

    for rec in src_session.run("MATCH (a:_S)-[r]->(b:_S) RETURN elementId(a) AS a, type(r) AS type, properties(r) AS props, "
                               "elementId(b) AS b"):
        rows.append(dict(rec))
        if len(rows) == 10000:
            flush_rels(rows)
            n_rels += len(rows)
            rows = []
    flush_rels(rows)
    n_rels += len(rows)
    dst_session.run("CALL { MATCH (n:_N) REMOVE n:_N, n._k } IN TRANSACTIONS OF 50000 ROWS").consume()
    src_session.run("CALL { MATCH (n:_S) REMOVE n:_S } IN TRANSACTIONS OF 50000 ROWS").consume()
    return n_nodes, n_rels


def cmd_d2(a):
    sel = cases(a)
    anchors = sorted({v for c, _, _ in sel for p in h.load_params(c["base"][1], 5) for v in p.values() if isinstance(v, str)})
    src = GraphDatabase.driver(h.URI, auth=None)
    dst = GraphDatabase.driver(SCRATCH, auth=None)
    ddl = (h.ROOT / "third_party" / "ldbc_snb_bi" / "neo4j" / "ddl" / "indices.cypher").read_text(encoding="utf-8")
    with src.session() as ss, dst.session() as ds:
        distinct_databases(ss, ds)
        for stmt in [x.strip() for x in ddl.split(";") if x.strip()]:
            try:
                ds.run(stmt).consume()
            except Exception as e:  # already created by an earlier run
                if "AlreadyExists" not in type(e).__name__ + str(e):
                    raise
        for k in range(a.samples):
            t0 = time.time()
            nn, nr = copy_sample(ss, ds, a.frac, anchors, k)
            ds.run("CALL db.awaitIndexes(600)").consume()
            print(f"sample {k}: {nn} nodes, {nr} relationships, {time.time() - t0:.0f} s", flush=True)
            for c, base, rw in sel:
                for pi, p in enumerate(h.load_params(c["base"][1], 5)):
                    rec = run_pair(ds, base, rw, p, a.timeout, G.has_order_by(base))
                    write({"stage": "d2", "id": c["id"], "sample": k, "param": pi, "frac": a.frac, **rec})
                print(f"  {c['id']} done", flush=True)
    src.close()
    dst.close()


# ---------------------------------------------------------------------------
def cmd_report(a):
    recs = [json.loads(l) for l in OUT.read_text(encoding="utf-8").splitlines()]
    by_case = {c["id"]: c for c in verif_cases.CASES}
    det = {}
    for r in recs:
        cid = r["id"]
        d = det.setdefault(cid, {})
        if r["stage"] == "witness":
            d["witness"] = r["differ"]
        elif r["stage"] in ("d1", "d2"):
            d.setdefault(r["stage"], []).append(r["differ"])
        elif r["stage"] in ("d3", "d4", "d5", "d6"):
            key = r["stage"] + (f":{r['model']}" if r.get("model") else "")
            d[key] = (r["found"], r["budget"], r["first"]["iter"] if r["first"] else None)
    cols = [("D1", "d1"), ("D2", "d2"), ("D3", "d3"), ("D4", "d4"), ("D5", "d5"),
             ("D6g", "d6:gemini-3.8-flash"), ("D6o", "d6:gpt-oss-120b")]
    print(f"{'case':<5} {'hazard':<6} {'wit':<5} " + " ".join(f"{n:<8}" for n, _ in cols) + " note")
    summary = {}
    for cid, c in by_case.items():
        d = det.get(cid, {})
        flags, cells = [], []
        for n, key in cols:
            v = d.get(key)
            if v is None:
                flags.append(None); cells.append("-")
            elif isinstance(v, list):
                flags.append(any(x for x in v)); cells.append(f"{sum(1 for x in v if x)}/{len(v)}" + ("" if all(x is not None for x in v) else "*"))
            else:
                flags.append(bool(v[0])); cells.append(f"{v[0]}/{v[1]}")
        summary[cid] = (c["kind"], c["hazard"], d.get("witness"), flags)
        print(f"{cid:<5} {c['hazard']:<6} {str(d.get('witness', '-'))[:5]:<5} " + " ".join(f"{x:<8}" for x in cells) + f" {c['note'][:50]}")
    unions = {"D3+D5": (2, 4), "D3+D5+D6g": (2, 4, 5), "D3+D5+D6o": (2, 4, 6), "D6g+D6o": (5, 6), "all small-graph": (2, 3, 4, 5, 6)}
    for kind in ("neg", "pos"):
        rows = [v for v in summary.values() if v[0] == kind and (kind == "pos" or v[2] is not False)]
        label = f"detected (negatives with a valid witness, n={len(rows)})" if kind == "neg" else f"FALSE REJECTIONS (positives, n={len(rows)})"
        parts = [f"{n} {sum(1 for v in rows if v[3][i])}/{sum(1 for v in rows if v[3][i] is not None)}" for i, (n, _) in enumerate(cols)]
        parts += [f"{u} {sum(1 for v in rows if any(v[3][i] for i in idx))}" for u, idx in unions.items()]
        print(f"\n{label}: " + ", ".join(parts))
    print("\n* = some runs failed (timeout or error) and count as not detected")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("witness", cmd_witness), ("d1", cmd_d1), ("d34", cmd_d34), ("d5", cmd_d5), ("d6", cmd_d6), ("d2", cmd_d2), ("report", cmd_report)):
        p = sub.add_parser(name)
        p.add_argument("--cases", default="")
        p.add_argument("--timeout", type=float, default=120)
        p.add_argument("--budget", type=int, default=60)
        p.add_argument("--samples", type=int, default=3)
        p.add_argument("--frac", type=float, default=0.1)
        p.add_argument("--models", default="gemini-3.8-flash,gpt-oss-120b")
        p.add_argument("--attempts", type=int, default=5)
        p.set_defaults(fn=fn)
    args = ap.parse_args()
    args.fn(args)

"""Pilot harness: run official and LLM-written LDBC SNB BI queries on Neo4j, compare results and cost.

    python pilot/harness.py run --sources official,light,strong --params 2 --timeout 120
    python pilot/harness.py report
"""
from __future__ import annotations

import argparse
import csv
import datetime
import json
import logging
import math
import os
import pathlib
import re
import time
from collections import Counter

import neo4j
from neo4j import GraphDatabase, Query

logging.getLogger("neo4j.notifications").setLevel(logging.ERROR)

ROOT = pathlib.Path(__file__).resolve().parents[1]
PILOT = ROOT / "pilot"
OFFICIAL = ROOT / "third_party" / "ldbc_snb_bi" / "neo4j" / "queries"
SF = os.environ.get("CYPHERTUNE_SF", "1")
PARAMS = ROOT / "data" / "bi-params" / "ldbc-snb-bi-parameters-sf1-to-sf30000" / f"parameters-sf{SF}"
URI = "bolt://127.0.0.1:27687"
QUERIES = (1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 16, 17, 18)
UTC = datetime.timezone.utc


# ---------------------------------------------------------------------------
def cast(value: str, typ: str):
    """Same conversions as the LDBC BI driver (neo4j/queries.py)."""
    if typ in ("ID[]", "INT[]", "INT32[]", "INT64[]"):
        return [int(x) for x in value.split(";")]
    if typ in ("ID", "INT", "INT32", "INT64"):
        return int(value)
    if typ == "STRING[]":
        return value.split(";")
    if typ == "STRING":
        return value
    if typ == "DATETIME":
        return datetime.datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%f+00:00").replace(tzinfo=UTC)
    if typ == "DATE":
        return datetime.datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=UTC)
    raise ValueError(typ)


def load_params(n: int, k: int) -> list[dict]:
    f = PARAMS / f"bi-{n}.csv"
    if not f.exists():
        f = PARAMS / f"bi-{n}a.csv"
    with open(f, encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter="|"))[:k]
    return [{key.split(":")[0]: cast(v, key.split(":")[1]) for key, v in r.items()} for r in rows]


def parse_md(path: pathlib.Path) -> dict[int, str]:
    text = path.read_text(encoding="utf-8")
    out = {}
    for m in re.finditer(r"###\s*Q(\d+)[^\n]*\n+```(?:cypher)?\n(.*?)```", text, flags=re.S):
        out[int(m.group(1))] = m.group(2).strip()
    return out


def load_source(name: str) -> dict[int, str]:
    if name == "official":
        return {n: (OFFICIAL / f"bi-{n}.cypher").read_text(encoding="utf-8") for n in QUERIES}
    return parse_md(PILOT / f"queries_{name}.md")


# ---------------------------------------------------------------------------
def norm(v):
    if isinstance(v, bool) or v is None or isinstance(v, (int, str)):
        return v
    if isinstance(v, float):
        return v
    if isinstance(v, (neo4j.time.DateTime, neo4j.time.Date, neo4j.time.Time, neo4j.time.Duration)):
        return ("t", v.iso_format())
    if isinstance(v, (list, tuple)):
        return tuple(norm(x) for x in v)
    if isinstance(v, dict):
        return tuple(sorted((k, norm(x)) for k, x in v.items()))
    if isinstance(v, neo4j.graph.Node):
        return ("node", v.element_id)
    if isinstance(v, neo4j.graph.Relationship):
        return ("rel", v.element_id)
    return ("other", repr(v))


def cell_eq(a, b) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
            return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
        return False
    if isinstance(a, tuple) and isinstance(b, tuple):
        return len(a) == len(b) and all(cell_eq(x, y) for x, y in zip(a, b))
    return type(a) == type(b) and a == b


def rows_eq(a, b) -> bool:
    return len(a) == len(b) and all(len(r) == len(s) and all(cell_eq(x, y) for x, y in zip(r, s)) for r, s in zip(a, b))


def sort_key(row):
    return tuple((type(c).__name__, round(c, 6) if isinstance(c, float) else c) if c is not None else ("0", 0) for c in row)


def compare(ref, got) -> str:
    """ordered: identical row sequence; bag: same multiset of rows; no: different."""
    if rows_eq(ref, got):
        return "ordered"
    try:
        if rows_eq(sorted(ref, key=sort_key), sorted(got, key=sort_key)):
            return "bag"
    except TypeError:
        pass
    return "no"


def profile_stats(plan) -> dict:
    hits, ops, rows = 0, Counter(), 0

    def walk(p):
        nonlocal hits, rows
        hits += int(p.get("dbHits", 0) or 0)
        rows = max(rows, int(p.get("rows", 0) or 0))
        ops[p.get("operatorType", "?").split("@")[0]] += 1
        for c in p.get("children", []) or []:
            walk(c)

    walk(plan)
    return {"db_hits": hits, "max_rows": rows, "operators": dict(ops)}


def run(session, text: str, params: dict, timeout: float, profile: bool = False) -> dict:
    t0 = time.perf_counter()
    try:
        res = session.run(Query(("PROFILE " if profile else "") + text, timeout=timeout), params)
        rows = [tuple(norm(v) for v in rec.values()) for rec in res]
        summary = res.consume()
        out = {"ok": True, "rows": rows, "seconds": time.perf_counter() - t0}
        if profile and summary.profile:
            out.update(profile_stats(summary.profile))
        return out
    except Exception as e:  # timeouts, syntax errors, memory limits
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:240]}", "seconds": time.perf_counter() - t0}


REPEATS = int(os.environ.get("CYPHERTUNE_REPEATS", "2"))
PROFILE = os.environ.get("CYPHERTUNE_PROFILE", "1") == "1"


def measure(session, text, params, timeout, repeats: int | None = None) -> dict:
    """First run (result + first time), `repeats` warm unprofiled runs, then one PROFILE run for db hits.
    CYPHERTUNE_REPEATS and CYPHERTUNE_PROFILE=0 shorten the protocol for large scale factors."""
    repeats = REPEATS if repeats is None else repeats
    first = run(session, text, params, timeout)
    rec = {"ok": first["ok"], "first_s": round(first["seconds"], 3)}
    if not first["ok"]:
        rec["error"] = first["error"]
        return rec
    rec["rows"] = first["rows"]
    warm = []
    for _ in range(repeats):
        r = run(session, text, params, timeout)
        if r["ok"]:
            warm.append(r["seconds"])
    rec["warm_s"] = round(sorted(warm)[len(warm) // 2], 3) if warm else None
    if not PROFILE:
        return rec
    p = run(session, text, params, timeout * 3, profile=True)
    if p["ok"]:
        rec.update({k: p[k] for k in ("db_hits", "max_rows", "operators") if k in p})
        rec["profile_s"] = round(p["seconds"], 3)
    else:
        rec["profile_error"] = p["error"]
    return rec


# ---------------------------------------------------------------------------
def detuple(x):
    return tuple(detuple(i) for i in x) if isinstance(x, list) else x


def cmd_run(a):
    sources = a.sources.split(",")
    queries = {s: load_source(s) for s in sources}
    for s in sources:
        print(f"{s}: {len(queries[s])} queries", flush=True)
    wanted = [int(x) for x in a.queries.split(",")] if a.queries else list(QUERIES)
    out_path = PILOT / a.out
    done, refs = set(), {}
    if out_path.exists() and not a.fresh:
        for line in out_path.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            done.add((r["q"], r["source"], r["param"]))
            if r["source"] == "official" and r.get("rows_json"):
                refs[(r["q"], r["param"])] = [detuple(row) for row in json.loads(r["rows_json"])]
    driver = GraphDatabase.driver(URI, auth=None)
    with driver.session() as session, open(out_path, "w" if a.fresh else "a", encoding="utf-8") as fh:
        for n in wanted:
            params = load_params(n, a.params)
            for pi, p in enumerate(params):
                for s in sources:
                    if n not in queries[s] or (n, s, pi) in done:
                        continue
                    rec = measure(session, queries[s][n], p, a.timeout)
                    rows = rec.pop("rows", None)
                    if s == "official" and rows is not None:
                        refs[(n, pi)] = rows
                    rec.update({"q": n, "source": s, "param": pi, "n_rows": None if rows is None else len(rows)})
                    if s != "official" and rows is not None and refs.get((n, pi)) is not None:
                        rec["match"] = compare(refs[(n, pi)], rows)
                    if rows is not None:
                        rec["rows_json"] = json.dumps(rows, default=str)
                    fh.write(json.dumps(rec, default=str) + "\n")
                    fh.flush()
                    print(f"Q{n:>2} {s:<9} p{pi} ok={rec['ok']} rows={rec['n_rows']} first={rec['first_s']}s "
                          f"warm={rec.get('warm_s')} hits={rec.get('db_hits')} match={rec.get('match', '')} "
                          f"{rec.get('error', '')[:110]}", flush=True)
    driver.close()


def cmd_report(a):
    recs = [json.loads(l) for l in (PILOT / a.out).read_text(encoding="utf-8").splitlines()]
    by = {(r["q"], r["source"], r["param"]): r for r in recs}
    sources = sorted({r["source"] for r in recs} - {"official"})
    print(f"{'Q':>3} {'p':>1} | {'official warm s':>15} {'hits':>13} | " + " | ".join(f"{s:^44}" for s in sources))
    for (q, s, p), r in sorted(by.items()):
        if s != "official":
            continue
        line = f"{q:>3} {p:>1} | {str(r.get('warm_s')):>15} {str(r.get('db_hits')):>13} | "
        cells = []
        for src in sources:
            x = by.get((q, src, p))
            if x is None:
                cells.append(f"{'-':^44}")
            elif not x["ok"]:
                cells.append(f"{'ERR ' + x.get('error', '')[:38]:<44}")
            else:
                tr = (x["warm_s"] / r["warm_s"]) if x.get("warm_s") and r.get("warm_s") else float("nan")
                hr = (x["db_hits"] / r["db_hits"]) if x.get("db_hits") and r.get("db_hits") else float("nan")
                cells.append(f"{x.get('match', '?'):<7} t={str(x.get('warm_s')):>8}s x{tr:>7.1f} hits x{hr:>8.1f}")
        print(line + " | ".join(cells))


def plan_text(plan, depth=0, out=None) -> list[str]:
    out = [] if out is None else out
    a = plan.get("args", {})
    det = str(a.get("Details", ""))[:150].replace("\n", " ")
    out.append(f"{'  ' * depth}{plan.get('operatorType', '?').split('@')[0]}  rows={a.get('Rows', plan.get('rows'))} "
               f"dbHits={a.get('DbHits', plan.get('dbHits'))} est={round(float(a.get('EstimatedRows', 0)), 1)}  {det}")
    for c in plan.get("children", []) or []:
        plan_text(c, depth + 1, out)
    return out


def cmd_plan(a):
    text = load_source(a.source)[a.q] if not a.file else pathlib.Path(a.file).read_text(encoding="utf-8")
    params = load_params(a.q, a.param + 1)[a.param]
    driver = GraphDatabase.driver(URI, auth=None)
    with driver.session() as session:
        res = session.run(Query(("EXPLAIN " if a.explain else "PROFILE ") + text, timeout=a.timeout), params)
        n = sum(1 for _ in res)
        summary = res.consume()
    driver.close()
    plan = summary.plan if a.explain else summary.profile
    if a.explain:
        print("EXPLAIN only (the query was not executed): estimated rows per operator")
    else:
        st = profile_stats(plan)
        print(f"rows returned: {n}; total db hits: {st['db_hits']}")
    print("\n".join(plan_text(plan)))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    pl = sub.add_parser("plan")
    pl.add_argument("--source", default="official")
    pl.add_argument("--q", type=int, required=True)
    pl.add_argument("--param", type=int, default=0)
    pl.add_argument("--file", default="")
    pl.add_argument("--timeout", type=float, default=300)
    pl.add_argument("--explain", action="store_true")
    pl.set_defaults(fn=cmd_plan)
    r = sub.add_parser("run")
    r.add_argument("--sources", default="official,light")
    r.add_argument("--params", type=int, default=2)
    r.add_argument("--timeout", type=float, default=120)
    r.add_argument("--queries", default="")
    r.add_argument("--out", default="results.jsonl")
    r.add_argument("--fresh", action="store_true")
    r.set_defaults(fn=cmd_run)
    p = sub.add_parser("report")
    p.add_argument("--out", default="results.jsonl")
    p.set_defaults(fn=cmd_report)
    args = ap.parse_args()
    args.fn(args)

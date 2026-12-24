"""Running queries: timed execution with result capture, query type, plan summaries, indexes."""
from __future__ import annotations

import datetime as dt
import math
import re
import time

import neo4j
from neo4j import Query

from verifier.graphs import compare


def norm(v):
    """Comparable, hashable form of a Neo4j value."""
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else str(v)
    if isinstance(v, (neo4j.time.DateTime, neo4j.time.Date, neo4j.time.Time, neo4j.time.Duration)):
        return ("t", v.iso_format())
    if isinstance(v, (dt.datetime, dt.date)):
        return ("t", v.isoformat())
    if isinstance(v, (list, tuple)):
        return tuple(norm(x) for x in v)
    if isinstance(v, dict):
        return tuple(sorted((k, norm(x)) for k, x in v.items()))
    if isinstance(v, neo4j.graph.Node):
        return ("node", v.element_id)
    if isinstance(v, neo4j.graph.Relationship):
        return ("rel", v.element_id)
    if isinstance(v, neo4j.graph.Path):
        return ("path", tuple(r.element_id for r in v.relationships), tuple(n.element_id for n in v.nodes))
    return repr(v)


def run(session, text: str, params: dict, timeout: float) -> dict:
    t0 = time.perf_counter()
    try:
        res = session.run(Query(text, timeout=timeout), params)
        keys = list(res.keys())
        rows = [tuple(norm(v) for v in rec.values()) for rec in res]
        res.consume()
        return {"ok": True, "rows": rows, "keys": keys, "seconds": time.perf_counter() - t0}
    except Exception as e:  # timeouts, syntax errors, memory limits
        return {"ok": False, "error": f"{type(e).__name__}: {_short(e)}", "seconds": time.perf_counter() - t0,
                "timeout": "TransactionTimedOut" in str(e) or "timed out" in str(e).lower()}


def _short(e: Exception) -> str:
    m = re.search(r"\{message: (.*?)\}", str(e), flags=re.S)
    return (m.group(1) if m else str(e))[:300]


def same(a: dict, b: dict, base_text: str) -> str:
    """'equal', 'equal_ties' or 'differ' for two successful runs."""
    if a["keys"] != b["keys"]:
        return "differ"
    return compare(a["rows"], b["rows"], a["keys"], base_text)


def query_type(session, text: str) -> tuple[str | None, str | None]:
    """('r' | 'rw' | 'w' | 's', None) from EXPLAIN, or (None, error)."""
    try:
        summary = session.run("EXPLAIN " + text).consume()
        return summary.query_type, None
    except Exception as e:
        return None, f"{type(e).__name__}: {_short(e)}"


def _walk(plan, depth=0, out=None):
    out = [] if out is None else out
    get = (lambda k: plan.get(k)) if isinstance(plan, dict) else (lambda k: getattr(plan, k, None))
    op = get("operatorType") or get("operator_type") or "?"
    args = get("args") or get("arguments") or {}
    details = str(args.get("Details", ""))[:160]
    bits = []
    for key, name in (("Rows", "rows"), ("DbHits", "db_hits"), ("EstimatedRows", "est_rows")):
        v = get(name) if get(name) is not None else args.get(key)
        if v is not None:
            bits.append(f"{name}={int(v) if isinstance(v, (int, float)) and float(v).is_integer() else round(float(v), 1)}")
    out.append(f"{'  ' * depth}{op.split('@')[0]} {details} [{' '.join(bits)}]")
    for child in get("children") or []:
        _walk(child, depth + 1, out)
    return out


def plan(session, text: str, params: dict, timeout: float, profile: bool) -> dict:
    """Plan summary: PROFILE (actual rows and db hits) or EXPLAIN (estimates only)."""
    t0 = time.perf_counter()
    try:
        res = session.run(Query(("PROFILE " if profile else "EXPLAIN ") + text, timeout=timeout), params)
        list(res)
        s = res.consume()
        p = s.profile if profile else s.plan
        lines = _walk(p)
        total = None
        if profile:
            total = sum(int(m) for x in lines for m in re.findall(r"db_hits=(\d+)", x))
        return {"ok": True, "kind": "PROFILE" if profile else "EXPLAIN", "text": "\n".join(lines[:80]),
                "db_hits": total, "seconds": time.perf_counter() - t0}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {_short(e)}", "seconds": time.perf_counter() - t0}


def indexes(session) -> str:
    try:
        rows = session.run("SHOW INDEXES YIELD name, type, entityType, labelsOrTypes, properties, state "
                           "WHERE type <> 'LOOKUP' RETURN type, entityType, labelsOrTypes, properties, state").data()
    except Exception:
        return ""
    return "\n".join(f"- {r['type']} index on {r['entityType'].lower()} {'|'.join(r['labelsOrTypes'] or [])}"
                     f"({', '.join(r['properties'] or [])}){'' if r['state'] == 'ONLINE' else ' [' + r['state'] + ']'}"
                     for r in rows)

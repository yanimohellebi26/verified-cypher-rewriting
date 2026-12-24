"""Pilot step 2: test rewritten queries proposed by the LLM rewriter.

    python pilot/eval_rewrites.py run --params 5 --timeout 120
    python pilot/eval_rewrites.py report
Reference result = official query on the same binding (the rewritten targets were verified equal to it).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import pathlib
import re
import statistics

from neo4j import GraphDatabase

import harness as h

RW = h.PILOT / "rewrites"   # archived copy; during the pilot the rewriter agents worked in a folder outside the project
SUFFIX = "" if h.SF == "1" else f"_sf{h.SF}"
OUT = h.PILOT / f"rewrites{SUFFIX}.jsonl"


def parse_candidates(path: pathlib.Path) -> dict[int, tuple[str, str]]:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    out = {}
    for m in re.finditer(r"###\s*C(\d+)(.*?)```(?:cypher)?\s*\n(.*?)```", text, flags=re.S):
        why = " ".join(m.group(2).split())[:300]
        out[int(m.group(1))] = (m.group(3).strip(), why)
    return out


def load_results() -> dict:
    recs = [json.loads(l) for l in (h.PILOT / f"results{SUFFIX}.jsonl").read_text(encoding="utf-8").splitlines()]
    return {(r["q"], r["source"], r["param"]): r for r in recs}


def cmd_run(a):
    alias = json.loads((h.PILOT / "targets" / "alias.json").read_text(encoding="utf-8"))
    by = load_results()
    done = set()
    if OUT.exists():
        for line in OUT.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            done.add((r["target"], r["cand"], r["param"]))
    driver = GraphDatabase.driver(h.URI, auth=None)
    with driver.session() as session, open(OUT, "a", encoding="utf-8") as fh:
        for t, name in alias.items():
            if a.targets and t not in a.targets.split(","):
                continue
            src, q = name.split("_q")
            q = int(q)
            cands = parse_candidates(RW / t / "candidates.md")
            print(f"{t} {name}: {len(cands)} candidates", flush=True)
            params = h.load_params(q, a.params)
            for ci, (text, why) in sorted(cands.items()):
                for pi, p in enumerate(params):
                    if (name, ci, pi) in done:
                        continue
                    rec = h.measure(session, text, p, a.timeout)
                    rows = rec.pop("rows", None)
                    ref = by.get((q, "official", pi))
                    base = by.get((q, src, pi))
                    ref_rows = [h.detuple(x) for x in json.loads(ref["rows_json"])] if ref and ref.get("rows_json") else None
                    rec.update({"target": name, "t": t, "cand": ci, "param": pi, "why": why,
                                "n_rows": None if rows is None else len(rows),
                                "match": h.compare(ref_rows, rows) if rows is not None and ref_rows is not None else None,
                                "ref_rows": None if ref_rows is None else len(ref_rows),
                                "base_ok": bool(base and base["ok"]), "base_warm_s": base.get("warm_s") if base else None,
                                "base_hits": base.get("db_hits") if base else None,
                                "base_match": base.get("match", "ref") if base else None,
                                "ref_warm_s": ref.get("warm_s") if ref else None})
                    fh.write(json.dumps(rec, default=str) + "\n")
                    fh.flush()
                    print(f"  C{ci} p{pi} ok={rec['ok']} match={rec['match']} warm={rec.get('warm_s')} base={rec['base_warm_s']} "
                          f"ref={rec['ref_warm_s']} hits={rec.get('db_hits')} {rec.get('error', '')[:100]}", flush=True)
    driver.close()


def gmean(xs):
    xs = [x for x in xs if x and x > 0]
    return math.exp(statistics.fmean(math.log(x) for x in xs)) if xs else float("nan")


def cmd_report(a):
    recs = [json.loads(l) for l in OUT.read_text(encoding="utf-8").splitlines()]
    groups = {}
    for r in recs:
        groups.setdefault((r["t"], r["target"], r["cand"]), []).append(r)
    print(f"{'target':<16} {'cand':<4} {'bindings':>8} {'equal':>6} {'errors':>6} {'base s':>9} {'cand s':>9} {'speedup':>9} {'vs ref':>8}  idea")
    for (t, name, ci), rs in sorted(groups.items()):
        rs.sort(key=lambda r: r["param"])
        n = len(rs)
        equal = sum(1 for r in rs if r["match"] in ("ordered", "bag"))
        errors = sum(1 for r in rs if not r["ok"])
        # base time: measured warm time, or the 120 s timeout when the target did not finish
        base = [r["base_warm_s"] if r["base_ok"] and r["base_warm_s"] else a.timeout for r in rs]
        cand = [r.get("warm_s") or a.timeout for r in rs]
        sp = gmean([b / c for b, c in zip(base, cand)])
        vs_ref = gmean([(r["ref_warm_s"] or float("nan")) / c for r, c in zip(rs, cand) if r["ref_warm_s"]])
        print(f"{name:<16} C{ci:<3} {n:>8} {equal:>6} {errors:>6} {gmean(base):>9.3f} {gmean(cand):>9.3f} {sp:>8.1f}x {vs_ref:>7.2f}x  "
              f"{rs[0]['why'][:90]}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--params", type=int, default=5)
    r.add_argument("--timeout", type=float, default=120)
    r.add_argument("--targets", default="")
    r.set_defaults(fn=cmd_run)
    p = sub.add_parser("report")
    p.add_argument("--timeout", type=float, default=120)
    p.set_defaults(fn=cmd_report)
    args = ap.parse_args()
    args.fn(args)

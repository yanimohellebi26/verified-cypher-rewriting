"""Pilot summary: correctness and cost of LLM-written queries against the reference (per template).

    python pilot/summary.py [--bindings 5]
"""
from __future__ import annotations

import argparse
import json
import math
import statistics

import harness as h

TIMEOUT = float(__import__("os").environ.get("CYPHERTUNE_TIMEOUT", "120"))


def gmean(xs):
    xs = [x for x in xs if x and x > 0]
    return math.exp(statistics.fmean(math.log(x) for x in xs)) if xs else float("nan")


def main(nb: int):
    recs = [json.loads(l) for l in (h.PILOT / ("results.jsonl" if h.SF == "1" else f"results_sf{h.SF}.jsonl")).read_text(encoding="utf-8").splitlines()]
    by = {(r["q"], r["source"], r["param"]): r for r in recs if r["param"] < nb}
    out = {}
    print(f"bindings per template: {nb}")
    print(f"{'Q':>3} {'ref rows':>12} {'ref s':>8} | " + " | ".join(f"{s:^40}" for s in ("strong", "light")))
    for q in h.QUERIES:
        refs = [by.get((q, "official", p)) for p in range(nb)]
        if any(r is None for r in refs):
            continue
        informative = sum(1 for r in refs if r["n_rows"])
        ref_t = gmean([r["warm_s"] for r in refs])
        cells = []
        for s in ("strong", "light"):
            xs = [by.get((q, s, p)) for p in range(nb)]
            if any(x is None for x in xs):
                cells.append(f"{'missing':^40}")
                continue
            errs = [x for x in xs if not x["ok"]]
            timeouts = sum(1 for x in errs if "TimedOut" in x.get("error", ""))
            syntax = sum(1 for x in errs if "Syntax" in x.get("error", ""))
            ok = [x for x in xs if x["ok"]]
            match = sum(1 for x in ok if x.get("match") in ("ordered", "bag"))
            # status
            if syntax:
                status = "error"
            elif match == len(ok) and ok and not (len(ok) < nb and timeouts == 0):
                status = "correct" if timeouts == 0 else "correct*"   # * = timed out on some bindings
            elif not ok:
                status = "timeout"
            else:
                status = "wrong"
            # paired ratios (timeouts count as the timeout value)
            tr = gmean([(x["warm_s"] if x["ok"] and x.get("warm_s") else TIMEOUT) / r["warm_s"] for x, r in zip(xs, refs)])
            hr = gmean([x["db_hits"] / r["db_hits"] for x, r in zip(xs, refs) if x["ok"] and x.get("db_hits")])
            out[(q, s)] = {"status": status, "time_ratio": tr, "hits_ratio": hr, "match": match, "ok": len(ok),
                           "timeouts": timeouts, "informative": informative}
            cells.append(f"{status:<9} {match}/{nb} t x{tr:>7.2f} hits x{hr:>7.2f}")
        print(f"{q:>3} {informative:>3}/{nb} nonempty {ref_t:>8.3f} | " + " | ".join(cells))

    for s in ("strong", "light"):
        st = [v for (q, src), v in out.items() if src == s]
        print(f"\n{s}: correct on all bindings {sum(v['status'] == 'correct' for v in st)}/{len(st)}; "
              f"correct with timeouts {sum(v['status'] == 'correct*' for v in st)}; wrong {sum(v['status'] == 'wrong' for v in st)}; "
              f"timeout {sum(v['status'] == 'timeout' for v in st)}; error {sum(v['status'] == 'error' for v in st)}")
    corr = {k: v for k, v in out.items() if v["status"] in ("correct", "correct*")}
    slow = {k: v for k, v in corr.items() if v["time_ratio"] >= 3}
    fast = {k: v for k, v in corr.items() if v["time_ratio"] <= 1 / 3}
    print(f"\nG1 (pooled): correct LLM-written queries = {len(corr)}; >= 3x slower than the reference = {len(slow)} "
          f"({100 * len(slow) / len(corr):.0f} %): {sorted(f'{s} Q{q} x{v['time_ratio']:.1f}' for (q, s), v in slow.items())}")
    print(f"reverse: >= 3x faster than the reference = {len(fast)} ({100 * len(fast) / len(corr):.0f} %): "
          f"{sorted(f'{s} Q{q} x{1 / v['time_ratio']:.0f}' for (q, s), v in fast.items())}")
    # spread between result-equivalent formulations, per template
    spread = {}
    for q in h.QUERIES:
        ts = [1.0] + [v["time_ratio"] for (qq, s), v in corr.items() if qq == q]
        spread[q] = max(ts) / min(ts)
    big = {q: round(v, 1) for q, v in spread.items() if v >= 3}
    print(f"templates where two result-equal formulations differ by >= 3x in time: {len(big)}/{len(spread)}: {big}")
    empty = [q for q in h.QUERIES if all((by.get((q, 'official', p)) or {}).get('n_rows') == 0 for p in range(nb))]
    print(f"templates whose reference result is empty on every binding (equality uninformative): {empty}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--bindings", type=int, default=5)
    main(ap.parse_args().bindings)

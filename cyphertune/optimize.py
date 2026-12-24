"""The optimisation loop: propose rewrites, filter them on the target database, verify, time, report."""
from __future__ import annotations

import dataclasses
import datetime as dt
import json
import math
import random
import statistics
import time

from . import db, rewrite, verify


@dataclasses.dataclass
class Config:
    model: str = "gemini-3.8-flash"               # rewriter
    k: int = 4                                    # candidates per round
    rounds: int = 2                               # a second round gets feedback on the failures of the first
    timeout: float = 300.0                        # per execution of the original query (seconds)
    min_speedup: float = 1.2                      # below this a rewrite is not worth proposing
    repeats: int = 3                              # paired timing rounds per binding for the final comparison
    random_budget: int = 40                       # small random graphs
    directed_budget: int = 40                     # query-directed graphs
    cex_models: tuple = ("gemini-3.8-flash",)     # counterexample proposers
    cex_attempts: int = 3
    max_verified: int = 3                         # candidates that go through small-graph verification
    profile_limit: float = 60.0                   # PROFILE the original only if it runs faster than this
    verify_all: bool = False                      # experiment mode: verify every candidate equal on the target database


def jsonable(params: dict) -> str:
    return json.dumps({k: (v.isoformat().replace("+00:00", "Z") if isinstance(v, (dt.datetime, dt.date)) else v)
                       for k, v in params.items()}, default=str)


def _fmt_s(x: float | None) -> str:
    return "n/a" if x is None else (f"{x * 1000:.0f} ms" if x < 1 else f"{x:.2f} s")


def _gmean(xs):
    xs = [x for x in xs if x and x > 0]
    return math.exp(sum(math.log(x) for x in xs) / len(xs)) if xs else None


def paired_timing(session, a: str, b: str, bindings: list[dict], repeats: int, timeout: float, seed: int = 0) -> list[dict]:
    """Warm, unprofiled, alternating executions in random order; median per binding."""
    rng = random.Random(seed)
    out = []
    for p in bindings:
        db.run(session, a, p, timeout)
        db.run(session, b, p, timeout)
        ta, tb = [], []
        for _ in range(repeats):
            order = [("a", a), ("b", b)]
            rng.shuffle(order)
            for name, text in order:
                r = db.run(session, text, p, timeout)
                (ta if name == "a" else tb).append(r["seconds"] if r["ok"] else float("nan"))
        ma, mb = statistics.median(ta), statistics.median(tb)
        out.append({"original_s": ma, "rewrite_s": mb, "speedup": ma / mb if mb > 0 else None})
    return out


def optimize(session, scratch_session, query: str, bindings: list[dict], schema_text: str, cfg: Config,
             log=print) -> dict:
    t_start = time.time()
    report = {"query": query, "bindings": [jsonable(b) for b in bindings], "config": dataclasses.asdict(cfg),
              "candidates": [], "llm": {"calls": 0, "seconds": 0.0, "in": 0, "out": 0}}

    qt, err = db.query_type(session, query)
    if err or qt != "r":
        report.update(status="unsupported", reason=err or f"not a read-only query (query type {qt})")
        return report

    # 1. the original on every binding (results are the reference on the target database)
    orig = []
    for i, p in enumerate(bindings):
        r = db.run(session, query, p, cfg.timeout)
        orig.append(r)
        log(f"original, binding {i}: " + (f"{_fmt_s(r['seconds'])}, {len(r['rows'])} rows" if r["ok"] else r["error"][:120]))
    if all(not r["ok"] and not r.get("timeout") for r in orig):
        report.update(status="unsupported", reason=orig[0]["error"])
        return report
    t0 = orig[0]["seconds"] if orig[0]["ok"] else cfg.timeout
    profile = orig[0]["ok"] and t0 < cfg.profile_limit
    pl = db.plan(session, query, bindings[0], cfg.timeout * 2, profile)
    report["original"] = {"seconds": [r["seconds"] if r["ok"] else None for r in orig],
                          "timeouts": [bool(r.get("timeout")) for r in orig], "rows": [len(r.get("rows") or []) for r in orig],
                          "plan_kind": pl.get("kind"), "db_hits": pl.get("db_hits")}
    timing = "; ".join(f"binding {i}: " + (f"{_fmt_s(r['seconds'])}, {len(r['rows'])} rows" if r["ok"] else
                                          f"did not finish within {cfg.timeout:.0f} s") for i, r in enumerate(orig))
    if pl.get("db_hits"):
        timing += f"; {pl['db_hits']:,} db hits (binding 0)"

    feedback, verified, n = "", [], 0
    for rnd in range(cfg.rounds):
        log(f"round {rnd + 1}: asking {cfg.model} for {cfg.k} rewrites")
        cands, usage = rewrite.propose(cfg.model, schema_text, query, jsonable(bindings[0]), timing,
                                       pl.get("kind", "EXPLAIN"), pl.get("text", pl.get("error", "")), cfg.k, feedback)
        log(f"  {len(cands)} candidate(s) received ({usage['calls']} call(s), {usage['seconds']:.0f} s)")
        for key in ("calls", "in", "out"):
            report["llm"][key] += usage[key]
        report["llm"]["seconds"] += usage["seconds"]
        outcomes = []
        for c in cands:
            n += 1
            cid = f"C{n}"
            rec = {"id": cid, "round": rnd + 1, "idea": c["idea"], "query": c["query"]}
            report["candidates"].append(rec)
            qt, err = db.query_type(session, c["query"])
            if err or qt != "r":
                rec.update(status="rejected", reason=err or f"not read-only ({qt})")
                outcomes.append((cid, c, f"rejected before execution: {rec['reason'][:200]}"))
                log(f"  {cid}: {rec['reason'][:100]}")
                continue
            # 2. the target database: same result on every binding, and faster
            times, verdict = [], "equal"
            unchecked = [i for i, o in enumerate(orig) if not o["ok"]]
            if unchecked:
                rec["unchecked_bindings"] = unchecked     # the original did not finish: no reference result there
            for i, p in enumerate(bindings):
                o = orig[i]
                cap = cfg.timeout if not o["ok"] else min(cfg.timeout, max(10.0, 3 * o["seconds"]))
                r = db.run(session, c["query"], p, cap)
                if not r["ok"]:
                    verdict = "timeout" if r.get("timeout") else "error"
                    rec["reason"] = r["error"]
                    break
                times.append(r["seconds"])
                if o["ok"]:
                    v = db.same(o, r, query)
                    if v == "differ":
                        verdict = "differ"
                        rec["reason"] = f"different result on binding {i}: {len(o['rows'])} rows vs {len(r['rows'])}"
                        break
                    if v == "equal_ties" and verdict == "equal":
                        verdict = "equal_ties"
            rec["target_verdict"] = verdict
            rec["seconds"] = times
            if verdict in ("differ", "timeout", "error"):
                rec["status"] = "rejected"
                outcomes.append((cid, c, f"rejected on the target database: {rec.get('reason', verdict)[:200]}"))
                log(f"  {cid}: rejected on target ({verdict})")
                continue
            ref = [o["seconds"] if o["ok"] else cfg.timeout for o in orig]
            rec["speedup_first_run"] = _gmean([a / b for a, b in zip(ref, times) if b > 0])
            if (rec["speedup_first_run"] or 0) < cfg.min_speedup:
                rec["status"] = "not faster"
                outcomes.append((cid, c, f"same result but not faster ({rec['speedup_first_run']:.2f}x)"))
                log(f"  {cid}: same result, {rec['speedup_first_run']:.2f}x (not faster)")
                continue
            rec["status"] = "candidate"
            log(f"  {cid}: same result on {len(bindings)} binding(s), {rec['speedup_first_run']:.1f}x faster (first runs)")

        # 3. small-graph verification of the fastest candidates (of every target-equal candidate in experiment mode)
        this_round = [r for r in report["candidates"] if r["round"] == rnd + 1]
        if cfg.verify_all:
            pending = [r for r in this_round if r.get("status") in ("candidate", "not faster")]
        else:
            pending = sorted([r for r in this_round if r.get("status") == "candidate"],
                             key=lambda r: -(r["speedup_first_run"] or 0))[:cfg.max_verified]
        for rec in pending:
            faster = rec["status"] == "candidate"
            sg = verify.small_graphs(scratch_session, query, rec["query"], bindings, cfg.random_budget, cfg.directed_budget,
                                     seed=rec["id"])
            rec["small_graphs"] = sg
            if sg["found"]:
                rec["verification"] = "counterexample"
                if faster:
                    rec["status"] = "counterexample"
                log(f"  {rec['id']}: COUNTEREXAMPLE ({sg['method']} graph, {len(sg['graph']['nodes'])} nodes)")
                outcomes.append((rec["id"], rec, "a counterexample was found on a small graph: "
                                 + json.dumps(sg["graph"])[:1200] + f" with parameters {sg['params']}"))
                continue
            lm = verify.llm_search(scratch_session, list(cfg.cex_models), query, rec["query"], bindings[0], cfg.cex_attempts)
            rec["llm_search"] = lm
            if lm["found"]:
                rec["verification"] = "counterexample"
                if faster:
                    rec["status"] = "counterexample"
                log(f"  {rec['id']}: COUNTEREXAMPLE proposed by {lm['method']} and confirmed by execution")
                outcomes.append((rec["id"], rec, f"a counterexample was found: {lm.get('reason')}; graph "
                                 + json.dumps(lm["graph"])[:1200]))
                continue
            rec["verification"] = "tested"
            if faster:
                rec["status"] = "tested"
                verified.append(rec)
            log(f"  {rec['id']}: no counterexample ({sg['tried']['random']} random + {sg['tried']['directed']} directed "
                f"graphs, {sum(x['attempts'] for x in lm['log'])} LLM proposals)")
        if verified:
            break
        feedback = "Your previous proposals and what happened to them:\n" + "\n".join(
            f"- {cid}: {why}\n  ```cypher\n  {c['query'] if isinstance(c, dict) else c}\n  ```" for cid, c, why in outcomes)
        feedback += "\nPropose new rewrites that avoid these problems."

    # 4. final timing and report
    if not verified:
        report.update(status="no verified rewrite", seconds=round(time.time() - t_start, 1))
        return report
    best = min(verified, key=lambda r: sum(r["seconds"]))
    log(f"timing {best['id']} against the original ({cfg.repeats} paired runs per binding)")
    pt = paired_timing(session, query, best["query"], bindings, cfg.repeats, cfg.timeout)
    speedups = [x["speedup"] for x in pt if x["speedup"] and not math.isnan(x["speedup"])]
    gain = statistics.mean([x["original_s"] - x["rewrite_s"] for x in pt if not math.isnan(x["original_s"])] or [0])
    elapsed = time.time() - t_start
    report.update(status="tested", chosen=best["id"], rewrite=best["query"], idea=best["idea"], timing=pt,
                  speedup=_gmean(speedups), seconds=round(elapsed, 1),
                  break_even_executions=(math.ceil(elapsed / gain) if gain > 0 else None),
                  verification={"target_bindings": len(bindings), "target_verdict": best["target_verdict"],
                                "small_graphs": best["small_graphs"]["tried"],
                                "llm_proposals": sum(x["attempts"] for x in best["llm_search"]["log"])})
    return report


def markdown(report: dict) -> str:
    lines = [f"# CypherTune report", "", f"Status: **{report['status']}**"]
    if report.get("reason"):
        lines.append(f"Reason: {report['reason']}")
    if report["status"] == "tested":
        v = report["verification"]
        lines += ["", f"Speed-up (geometric mean over {len(report['timing'])} binding(s), warm, paired): "
                      f"**{report['speedup']:.1f}x**",
                  f"Break-even: the optimisation took {report['seconds']:.0f} s; it pays off after "
                  f"{report['break_even_executions']} execution(s).", "",
                  "Verification: same result as the original on the target database for every binding "
                  f"({v['target_verdict']}); no counterexample on {v['small_graphs']['random']} random and "
                  f"{v['small_graphs']['directed']} query-directed small graphs, nor among {v['llm_proposals']} "
                  "counterexamples proposed by a language model. This is testing, not a proof.", "",
                  f"Idea: {report['idea']}", "", "```cypher", report["rewrite"], "```", "",
                  "| binding | original | rewrite | speed-up |", "|---|---|---|---|"]
        for i, t in enumerate(report["timing"]):
            lines.append(f"| {i} | {_fmt_s(t['original_s'])} | {_fmt_s(t['rewrite_s'])} | "
                         f"{t['speedup']:.1f}x |" if t["speedup"] else f"| {i} | {t['original_s']} | {t['rewrite_s']} | n/a |")
    lines += ["", "## Candidates", "", "| id | round | outcome | speed-up (first runs) | note |", "|---|---|---|---|---|"]
    for c in report["candidates"]:
        su = f"{c['speedup_first_run']:.1f}x" if c.get("speedup_first_run") else ""
        note = c.get("reason", "") or c["idea"]
        lines.append(f"| {c['id']} | {c['round']} | {c.get('status')} | {su} | {note[:120].replace('|', '/')} |")
    lines += ["", f"Language model: {report['llm']['calls']} call(s), {report['llm']['seconds']:.0f} s."]
    return "\n".join(lines)

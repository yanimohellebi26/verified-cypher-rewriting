"""The optimisation loop: propose rewrites, filter them on the target database, verify, time, report."""
from __future__ import annotations

import dataclasses
import json
import math
import random
import statistics
import time

from verifier.llm_cex import LLMUnavailable, jsonable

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
    max_seconds: float | None = None              # total time; None = no limit


def _fmt_s(x: float | None) -> str:
    return "n/a" if x is None else (f"{x * 1000:.0f} ms" if x < 1 else f"{x:.2f} s")


def _gmean(xs):
    xs = [x for x in xs if x and x > 0]
    return math.exp(sum(math.log(x) for x in xs) / len(xs)) if xs else None


class _OutOfTime(Exception):
    pass


def paired_timing(session, a: str, b: str, bindings: list[dict], repeats: int, timeout: float, seed: int = 0,
                  deadline: float | None = None) -> list[dict]:
    """Warm, unprofiled, alternating executions in random order; median per binding. Past `deadline`, one round only."""
    rng = random.Random(seed)
    out = []
    for p in bindings:
        db.run(session, a, p, timeout)
        db.run(session, b, p, timeout)
        ta, tb = [], []
        for i in range(repeats):
            if i and deadline is not None and time.monotonic() > deadline:
                break
            order = [("a", a), ("b", b)]
            rng.shuffle(order)
            for name, text in order:
                r = db.run(session, text, p, timeout)
                (ta if name == "a" else tb).append(r["seconds"] if r["ok"] else float("nan"))
        ma, mb = statistics.median(ta), statistics.median(tb)
        out.append({"original_s": ma, "rewrite_s": mb, "speedup": ma / mb if mb > 0 and not math.isnan(ma) else None})
    return out


def optimize(session, scratch_session, query: str, bindings: list[dict], schema_text: str, cfg: Config,
             log=print) -> dict:
    t_start = time.time()
    verify.claim_scratch(session, scratch_session)
    report = {"query": query, "bindings": [jsonable(b) for b in bindings], "config": dataclasses.asdict(cfg),
              "candidates": [], "llm": {"calls": 0, "seconds": 0.0, "in": 0, "out": 0}}
    try:
        return _optimize(session, scratch_session, query, bindings, schema_text, cfg, log, report, t_start)
    except LLMUnavailable as e:
        report.update(status="llm unavailable", reason=str(e))
    except _OutOfTime:
        report.update(status="out of time", reason=f"the limit of {cfg.max_seconds:.0f} s was reached before a rewrite was verified")
    report["seconds"] = round(time.time() - t_start, 1)
    return report


def _optimize(session, scratch_session, query, bindings, schema_text, cfg, log, report, t_start) -> dict:
    deadline = time.monotonic() + cfg.max_seconds if cfg.max_seconds else None

    def cap(seconds: float) -> float:
        """`seconds`, or what is left of the total time."""
        if deadline is None:
            return seconds
        left = deadline - time.monotonic()
        if left <= 0:
            raise _OutOfTime
        return min(seconds, left)

    qt, err = db.query_type(session, query)
    if err or qt != "r":
        report.update(status="unsupported", reason=err or f"not a read-only query (query type {qt})")
        return report

    # 1. the original on every binding (results are the reference on the target database)
    orig = []
    for i, p in enumerate(bindings):
        r = db.run(session, query, p, cap(cfg.timeout))
        orig.append(r)
        log(f"original, binding {i}: " + (f"{_fmt_s(r['seconds'])}, {len(r['rows'])} rows" if r["ok"] else r["error"][:120]))
    if all(not r["ok"] and not r.get("timeout") for r in orig):
        report.update(status="unsupported", reason=orig[0]["error"])
        return report
    t0 = orig[0]["seconds"] if orig[0]["ok"] else cfg.timeout
    profile = orig[0]["ok"] and t0 < cfg.profile_limit
    pl = db.plan(session, query, bindings[0], cap(cfg.timeout * 2), profile)
    report["original"] = {"seconds": [r["seconds"] if r["ok"] else None for r in orig],
                          "timeouts": [bool(r.get("timeout")) for r in orig], "rows": [len(r.get("rows") or []) for r in orig],
                          "plan_kind": pl.get("kind"), "db_hits": pl.get("db_hits")}
    timing = "; ".join(f"binding {i}: " + (f"{_fmt_s(r['seconds'])}, {len(r['rows'])} rows" if r["ok"] else
                                          f"did not finish within {cfg.timeout:.0f} s") for i, r in enumerate(orig))
    if pl.get("db_hits"):
        timing += f"; {pl['db_hits']:,} db hits (binding 0)"

    feedback, verified, n = "", [], 0
    for rnd in range(cfg.rounds):
        cap(1)
        log(f"round {rnd + 1}: asking {cfg.model} for {cfg.k} rewrites")
        cands, usage = rewrite.propose(cfg.model, schema_text, query, jsonable(bindings[0]), timing,
                                       pl.get("kind", "EXPLAIN"), pl.get("text", pl.get("error", "")), cfg.k, feedback, deadline)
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
                limit = cfg.timeout if not o["ok"] else min(cfg.timeout, max(10.0, 3 * o["seconds"]))
                r = db.run(session, c["query"], p, cap(limit))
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
            cap(1)
            res = verify.check(scratch_session, query, rec["query"], bindings, cfg.random_budget, cfg.directed_budget,
                               list(cfg.cex_models), cfg.cex_attempts, rec["id"], deadline)
            if res["status"] == "tested" and len(rec.get("unchecked_bindings", [])) == len(bindings):
                res.update(status="inconclusive", reasons=["the original query finished on no binding: the results were "
                                                           "never compared on the target database"])
            rec["check"] = res
            rec["verification"] = res["status"]
            if faster:
                rec["status"] = res["status"]
            if res["found"]:
                log(f"  {rec['id']}: COUNTEREXAMPLE ({res['method']} graph, {len(res['graph']['nodes'])} nodes)")
                outcomes.append((rec["id"], rec, f"a counterexample was found on a small graph: {res.get('reason', '')} "
                                 + json.dumps(res["graph"])[:1200] + f" with parameters {res['params']}"))
                continue
            if res["status"] == "inconclusive":
                rec["reason"] = "; ".join(res["reasons"])
                log(f"  {rec['id']}: inconclusive: {rec['reason'][:200]}")
                outcomes.append((rec["id"], rec, f"could not be verified: {rec['reason'][:400]}"))
                continue
            if faster:
                verified.append(rec)
            log(f"  {rec['id']}: no counterexample ({res['small_graphs']['tried']['random']} random + "
                f"{res['small_graphs']['tried']['directed']} directed graphs, "
                f"{sum(x['compared'] for x in res['log'])} LLM proposals)")
        if verified:
            break
        feedback = "Your previous proposals and what happened to them:\n" + "\n".join(
            f"- {cid}: {why}\n  ```cypher\n  {c['query'] if isinstance(c, dict) else c}\n  ```" for cid, c, why in outcomes)
        feedback += "\nPropose new rewrites that avoid these problems."

    # 4. final timing and report
    if not verified:
        report.update(status="no verified rewrite", seconds=round(time.time() - t_start, 1))
        unsure = [r for r in report["candidates"] if r.get("status") == "inconclusive"]
        if unsure:
            report.update(status="inconclusive", reason=f"{unsure[0]['id']} is faster, but {unsure[0]['reason']}")
        return report
    best = min(verified, key=lambda r: sum(r["seconds"]))
    log(f"timing {best['id']} against the original ({cfg.repeats} paired runs per binding)")
    pt = paired_timing(session, query, best["query"], bindings, cfg.repeats, cfg.timeout, deadline=deadline)
    speedups = [x["speedup"] for x in pt]
    gain = statistics.mean([x["original_s"] - x["rewrite_s"] for x in pt if not math.isnan(x["original_s"])] or [0])
    elapsed = time.time() - t_start
    report.update(status="tested", chosen=best["id"], rewrite=best["query"], idea=best["idea"], timing=pt,
                  speedup=_gmean(speedups), seconds=round(elapsed, 1),
                  break_even_executions=(math.ceil(elapsed / gain) if gain > 0 else None),
                  verification={"target_bindings": len(bindings) - len(best.get("unchecked_bindings", [])),
                                "target_verdict": best["target_verdict"],
                                "small_graphs": best["check"]["small_graphs"]["tried"],
                                "coverage": best["check"]["coverage"],
                                "llm_proposals": sum(x["compared"] for x in best["check"]["log"])})
    return report


def markdown(report: dict) -> str:
    lines = [f"# CypherTune report", "", f"Status: **{report['status']}**"]
    if report.get("reason"):
        lines.append(f"Reason: {report['reason']}")
    if report["status"] == "tested":
        v = report["verification"]
        timed = [t for t in report["timing"] if t["speedup"]]
        cov = v["coverage"]
        least = min((c["matched"] for c in cov["clauses"]), default=None)
        lines += ["", f"Speed-up (geometric mean over {len(timed)} binding(s), warm, paired): "
                      + (f"**{report['speedup']:.1f}x**" if timed else "not measured, the original did not finish"),
                  f"Break-even: the optimisation took {report['seconds']:.0f} s; " + (
                      f"it pays off after {report['break_even_executions']} execution(s)."
                      if report["break_even_executions"] else "the time saved per execution was not measured."), "",
                  f"Verification: same result as the original on the target database for {v['target_bindings']} of "
                  f"{len(report['timing'])} binding(s) ({v['target_verdict']}); no counterexample on "
                  f"{v['small_graphs']['compared']} small graphs ({v['small_graphs']['random']} random and "
                  f"{v['small_graphs']['directed']} query-directed tried), nor among {v['llm_proposals']} "
                  "counterexamples proposed by a language model. "
                  f"The queries returned rows that depend on the graph on {cov['nonempty']} of {cov['graphs']} graphs"
                  + (f"; the MATCH clause that matched least often did so on {least}" if least is not None else "")
                  + ". This is testing, not a proof.", "",
                  f"Idea: {report['idea']}", "", "```cypher", report["rewrite"], "```", "",
                  "| binding | original | rewrite | speed-up |", "|---|---|---|---|"]
        for i, t in enumerate(report["timing"]):
            lines.append(f"| {i} | {_fmt_s(t['original_s'])} | {_fmt_s(t['rewrite_s'])} | "
                         f"{t['speedup']:.1f}x |" if t["speedup"] else f"| {i} | n/a | {_fmt_s(t['rewrite_s'])} | n/a |")
    lines += ["", "## Candidates", "", "| id | round | outcome | speed-up (first runs) | note |", "|---|---|---|---|---|"]
    for c in report["candidates"]:
        su = f"{c['speedup_first_run']:.1f}x" if c.get("speedup_first_run") else ""
        note = c.get("reason", "") or c["idea"]
        lines.append(f"| {c['id']} | {c['round']} | {c.get('status')} | {su} | {note[:120].replace('|', '/')} |")
    lines += ["", f"Language model: {report['llm']['calls']} call(s), {report['llm']['seconds']:.0f} s."]
    return "\n".join(lines)

"""Command line.

    cyphertune optimize query.cypher --params params.json --uri bolt://... --scratch-uri bolt://...
    cyphertune verify original.cypher rewrite.cypher --params params.json --uri ... --scratch-uri ...
    cyphertune schema --uri bolt://...

Parameters: a JSON object (one binding) or a list of objects. Strings in ISO datetime form ("2012-01-01T00:00:00Z")
become datetimes; {"$date": "2012-01-01"} gives a date, {"$datetime": "2012-01-01"} a datetime at midnight UTC.
The scratch database must be an empty Neo4j database: it is wiped before every test graph.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from neo4j import GraphDatabase  # noqa: E402

from verifier.schema import use  # noqa: E402

from . import constraints, introspect, optimize, verify  # noqa: E402
from .db import indexes  # noqa: E402

ISO = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-]\d\d:\d\d)$")


def _value(v):
    if isinstance(v, dict) and len(v) == 1:
        (k, x), = v.items()
        if k == "$date":
            return dt.date.fromisoformat(x)
        if k == "$datetime":
            d = dt.datetime.fromisoformat(x.replace("Z", "+00:00"))
            return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    if isinstance(v, str) and ISO.match(v):
        return dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    if isinstance(v, list):
        return [_value(x) for x in v]
    return v


def parse_params(arg: str | None) -> list[dict]:
    if not arg:
        return [{}]
    p = pathlib.Path(arg)
    data = json.loads(p.read_text(encoding="utf-8") if p.exists() else arg)
    data = data if isinstance(data, list) else [data]
    return [{k: _value(v) for k, v in b.items()} for b in data]


def _read(arg: str) -> str:
    p = pathlib.Path(arg)
    return p.read_text(encoding="utf-8").strip().rstrip(";") if p.exists() else arg.strip().rstrip(";")


def _drivers(a):
    auth = (a.user, a.password) if a.user else None
    quiet = {"notifications_min_severity": "OFF"}
    main = GraphDatabase.driver(a.uri, auth=auth, **quiet)
    scratch = None
    if getattr(a, "scratch_uri", None):
        if a.scratch_uri == a.uri:
            sys.exit("the scratch database must not be the target database (it is wiped)")
        sauth = (a.scratch_user, a.scratch_password) if a.scratch_user else auth
        scratch = GraphDatabase.driver(a.scratch_uri, auth=sauth, **quiet)
    return main, scratch


def _schema(session, a):
    notes = pathlib.Path(a.notes).read_text(encoding="utf-8") if a.notes else ""
    s = introspect.introspect(session, notes=notes, index_text=indexes(session), unique_pairs=tuple(a.unique_pair))
    if a.constraints:
        constraints.apply(s, constraints.Constraints.from_json(pathlib.Path(a.constraints).read_text(encoding="utf-8")))
    use(s)
    return s


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cyphertune", description="Verified LLM rewriting of Cypher queries for speed")
    sub = ap.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--uri", default=os.environ.get("CYPHERTUNE_URI", "bolt://127.0.0.1:7687"))
    common.add_argument("--user", default=os.environ.get("CYPHERTUNE_USER"))
    common.add_argument("--password", default=os.environ.get("CYPHERTUNE_PASSWORD"))
    common.add_argument("--database", default=os.environ.get("CYPHERTUNE_DATABASE"))
    common.add_argument("--notes", help="text file with facts about the data that the schema does not show")
    common.add_argument("--unique-pair", action="append", default=[], metavar="TYPE",
                        help="declared constraint: at most one TYPE relationship between two nodes (repeatable)")
    common.add_argument("--constraints", help="JSON file of confirmed constraints (see `cyphertune constraints`)")
    work = argparse.ArgumentParser(add_help=False)
    work.add_argument("--params", help="JSON object or list of objects, or a file containing it")
    work.add_argument("--scratch-uri", default=os.environ.get("CYPHERTUNE_SCRATCH_URI"), required=False)
    work.add_argument("--scratch-user", default=os.environ.get("CYPHERTUNE_SCRATCH_USER"))
    work.add_argument("--scratch-password", default=os.environ.get("CYPHERTUNE_SCRATCH_PASSWORD"))
    work.add_argument("--out", help="write the JSON report here (and a Markdown report next to it)")
    d = optimize.Config()
    o = sub.add_parser("optimize", parents=[common, work], help="find a faster, tested rewrite of a query")
    o.add_argument("query", help="Cypher text or a file")
    o.add_argument("--model", default=d.model)
    o.add_argument("--k", type=int, default=d.k)
    o.add_argument("--rounds", type=int, default=d.rounds)
    o.add_argument("--timeout", type=float, default=d.timeout)
    o.add_argument("--repeats", type=int, default=d.repeats)
    o.add_argument("--random-budget", type=int, default=d.random_budget)
    o.add_argument("--directed-budget", type=int, default=d.directed_budget)
    o.add_argument("--cex-models", default=",".join(d.cex_models))
    o.add_argument("--cex-attempts", type=int, default=d.cex_attempts)
    v = sub.add_parser("verify", parents=[common, work], help="look for a counterexample to the equivalence of two queries")
    v.add_argument("original")
    v.add_argument("rewrite")
    v.add_argument("--random-budget", type=int, default=d.random_budget)
    v.add_argument("--directed-budget", type=int, default=d.directed_budget)
    v.add_argument("--cex-models", default=",".join(d.cex_models))
    v.add_argument("--cex-attempts", type=int, default=d.cex_attempts)
    sub.add_parser("schema", parents=[common], help="print the schema read from the database")
    sub.add_parser("constraints", parents=[common],
                   help="mine the integrity constraints that hold in the data; review the JSON and pass it with --constraints")
    a = ap.parse_args(argv)

    main_drv, scratch_drv = _drivers(a)
    kw = {"database": a.database} if a.database else {}
    with main_drv.session(**kw) as s:
        schema = _schema(s, a)
        if a.cmd == "schema":
            print(schema.text)
            return 0
        if a.cmd == "constraints":
            c = constraints.mine(s, schema, log=lambda m: print(m, file=sys.stderr))
            print("\n".join(c.describe()), file=sys.stderr)
            print(c.to_json())
            return 0
        if scratch_drv is None:
            sys.exit("--scratch-uri is required (an empty Neo4j database used for test graphs)")
        bindings = parse_params(a.params)
        with scratch_drv.session() as ss:
            if a.cmd == "verify":
                base, rw = _read(a.original), _read(a.rewrite)
                res = verify.small_graphs(ss, base, rw, bindings, a.random_budget, a.directed_budget)
                if not res["found"] and a.cex_attempts > 0:
                    res = {"small_graphs": res, **verify.llm_search(ss, a.cex_models.split(","), base, rw, bindings[0],
                                                                    a.cex_attempts)}
                res["status"] = "counterexample" if res["found"] else "tested"
                print(json.dumps(res, indent=1, default=str))
                _save(a.out, res, None)
                return 1 if res["found"] else 0
            cfg = optimize.Config(model=a.model, k=a.k, rounds=a.rounds, timeout=a.timeout, repeats=a.repeats,
                                  random_budget=a.random_budget, directed_budget=a.directed_budget,
                                  cex_models=tuple(a.cex_models.split(",")), cex_attempts=a.cex_attempts)
            report = optimize.optimize(s, ss, _read(a.query), bindings, schema.text, cfg,
                                       log=lambda m: print(m, file=sys.stderr, flush=True))
    md = optimize.markdown(report)
    print(md)
    _save(a.out, report, md)
    return 0 if report["status"] == "tested" else 2


def _save(out, obj, md):
    if not out:
        return
    p = pathlib.Path(out)
    p.write_text(json.dumps(obj, indent=1, default=str), encoding="utf-8")
    if md:
        p.with_suffix(".md").write_text(md, encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())

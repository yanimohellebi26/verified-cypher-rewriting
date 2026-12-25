"""Command line.

    cyphertune optimize query.cypher --params params.json --uri bolt://... --scratch-uri bolt://...
    cyphertune verify original.cypher rewrite.cypher --params params.json --uri ... --scratch-uri ...
    cyphertune schema --uri bolt://...

Parameters: a JSON object (one binding) or a list of objects. Strings in ISO datetime form ("2012-01-01T00:00:00Z")
become datetimes; {"$date": "2012-01-01"} gives a date, {"$datetime": "2012-01-01"} a datetime at midnight UTC.
The scratch database must be an empty Neo4j database, other than the target: it is wiped before every test graph.

Exit status: 0 tested, 1 counterexample, 2 error or no rewrite worth proposing, 3 nothing could be concluded.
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
from neo4j.exceptions import DriverError, Neo4jError  # noqa: E402

from verifier import llm_cex  # noqa: E402
from verifier.schema import use  # noqa: E402

from . import constraints, db, introspect, optimize, verify  # noqa: E402
from .db import indexes  # noqa: E402

DEFAULT_URI = "bolt://127.0.0.1:7687"
EXIT = {"tested": 0, "counterexample": 1, "inconclusive": 3, "llm unavailable": 3}     # any other status: 2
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


class InputError(ValueError):
    """An argument that cannot be read. The message is meant for the user."""


def _text(arg: str) -> str:
    """The content of the file named `arg`, or `arg` itself."""
    return pathlib.Path(arg).read_text(encoding="utf-8") if os.path.isfile(arg) else arg


def parse_params(arg: str | None) -> list[dict]:
    if not arg:
        return [{}]
    try:
        data = json.loads(_text(arg))
        data = data if isinstance(data, list) else [data]
        if data and all(isinstance(b, dict) for b in data):
            return [{k: _value(v) for k, v in b.items()} for b in data]
    except (ValueError, TypeError, AttributeError) as e:
        raise InputError(f"parameters: {e}") from None
    raise InputError("parameters: expected a JSON object, or a list of objects")


def read_query(arg: str) -> str:
    return clean_query(_text(arg))


def clean_query(text: str) -> str:
    return text.strip().rstrip(";").rstrip()


def _drivers(a):
    auth = (a.user, a.password) if a.user else None
    quiet = {"notifications_min_severity": "OFF"}
    main = GraphDatabase.driver(a.uri, auth=auth, **quiet)
    scratch = None
    if getattr(a, "scratch_uri", None):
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
    try:
        return _main(argv)
    except llm_cex.LLMUnavailable as e:
        print(f"cyphertune: the language model is unavailable: {e}", file=sys.stderr)
        return EXIT["llm unavailable"]
    except (InputError, verify.ScratchError, OSError) as e:
        print(f"cyphertune: {e}", file=sys.stderr)
    except (DriverError, Neo4jError) as e:
        print(f"cyphertune: Neo4j: {type(e).__name__}: {db.short(e)}", file=sys.stderr)
    return 2


def _main(argv=None):
    ap = argparse.ArgumentParser(prog="cyphertune", description="Verified LLM rewriting of Cypher queries for speed")
    sub = ap.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--uri", default=os.environ.get("CYPHERTUNE_URI", DEFAULT_URI))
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
    work.add_argument("--wipe-scratch", action="store_true",
                      help="allow a scratch database that is not empty and that CypherTune has never used: its content is lost")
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

    bindings = [{}]
    if a.cmd in ("optimize", "verify"):
        if not a.scratch_uri:
            ap.error("--scratch-uri is required (an empty Neo4j database used for test graphs)")
        bindings = parse_params(a.params)
        models = [m.strip() for m in a.cex_models.split(",") if m.strip()]
    if a.cmd == "optimize":        # before any query runs on the target database
        llm_cex.ready([a.model, *(models if a.cex_attempts > 0 else [])])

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
        with scratch_drv.session() as ss:
            verify.claim_scratch(s, ss, wipe=a.wipe_scratch)
            if a.cmd == "verify":
                res = verify.check(ss, read_query(a.original), read_query(a.rewrite), bindings, a.random_budget,
                                   a.directed_budget, models, a.cex_attempts)
                print(json.dumps(res, indent=1, default=str))
                _save(a.out, res, None)
                for reason in res.get("reasons", []):
                    print(f"inconclusive: {reason}", file=sys.stderr)
                return EXIT[res["status"]]
            cfg = optimize.Config(model=a.model, k=a.k, rounds=a.rounds, timeout=a.timeout, repeats=a.repeats,
                                  random_budget=a.random_budget, directed_budget=a.directed_budget,
                                  cex_models=tuple(models), cex_attempts=a.cex_attempts)
            report = optimize.optimize(s, ss, read_query(a.query), bindings, schema.text, cfg,
                                       log=lambda m: print(m, file=sys.stderr, flush=True))
    md = optimize.markdown(report)
    print(md)
    _save(a.out, report, md)
    return EXIT.get(report["status"], 2)


def _save(out, obj, md):
    if not out:
        return
    p = pathlib.Path(out)
    p.write_text(json.dumps(obj, indent=1, default=str), encoding="utf-8")
    if md:
        p.with_suffix(".md").write_text(md, encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())

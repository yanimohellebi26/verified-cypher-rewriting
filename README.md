# CypherTune

[![CI](https://github.com/yanimohellebi26/verified-cypher-rewriting/actions/workflows/ci.yml/badge.svg)](https://github.com/yanimohellebi26/verified-cypher-rewriting/actions/workflows/ci.yml)

Verified LLM rewriting of Cypher queries for speed (Neo4j 5).

**Live demo: <https://verified-cypher-rewriting.vercel.app>** (no account, no key)

CypherTune takes a read-only Cypher query, asks a language model for faster formulations, and keeps a rewrite only if:

1. it returns the same result as the original on the target database, for every parameter binding given;
2. no counterexample is found on small graphs that conform to the database schema. Three searches are used: random
   graphs, graphs built from the patterns of both queries, and graphs proposed by a language model. A proposed graph
   counts only if executing both queries on it confirms a difference;
3. it is faster, measured with warm, unprofiled, paired runs.

The report gives the rewrite, the speed-up per binding, the verification evidence, and the number of executions after
which the optimisation pays off. "Tested" means that no counterexample was found. It is not a proof of equivalence.

## Try it on 24 pairs of queries

The [demo](https://verified-cypher-rewriting.vercel.app) shows 24 pairs of Cypher queries, 18 of them wrong rewrites.
You say whether they always return the same rows, then you see the small graph that separates them and which checks
caught it. The page has no server (`python -m http.server -d demo` runs it locally): Neo4j produced its data (`pilot/export_demo.py`), and the CI replays all of it.

![A wrong rewrite, the five-node graph that separates it from the original, and the two results](docs/demo.png)

## Why check beyond the target database

In our pilots on LDBC SNB BI, comparing results on the target database (the acceptance test of current LLM query
rewriters) let through 44-55 % of rewrites that are wrong on other conforming databases. Typical cases are a person with
two cities, parallel relationships, a value exactly on a range boundary, or a reply chain deeper than a bound.
Counterexample graphs proposed by a language model and confirmed by execution caught all 18 held-out wrong rewrites,
with no false alarm. See `pilot/FINDINGS_V.md` and `pilot/FINDINGS_V3.md`.

Share of wrong rewrites caught, on the 18 of pilot 3 (written and frozen before the last two searches were run on them):

| Check | Wrong rewrites caught | Correct rewrites rejected (of 6) |
|---|---:|---:|
| Same result on the target database (LDBC SF1, 5 bindings) | 10 of 18 | 0 |
| 60 random graphs that conform to the schema | 10 of 18 | 0 |
| 60 graphs built from the query patterns | 12 of 18 | 0 |
| Random and pattern graphs together | 13 of 18 | 0 |
| Graphs proposed by a model, confirmed by execution | **18 of 18** | 0 |

Two models were tried for the last line, `gemini-3.8-flash` and `gpt-oss-120b`, with the same result. Every wrong
rewrite in this set is a small edit of the original query. A rewrite that changes more of the query may be harder to catch.

## Install

```
pip install -e .            # Python 3.10+, neo4j driver
pip install -e .[mcp]       # for the MCP server
```

Language models are called through Vertex AI. You need the Google Cloud CLI signed in, `CYPHERTUNE_GCP_PROJECT` set to
your project, and `CYPHERTUNE_GCLOUD` set to the path of `gcloud` if it is not the default. Models: `gemini-3.8-flash`
and `gpt-oss-120b` (see `verifier/llm_cex.py`).

You also need an **empty scratch Neo4j database**. It is wiped before every test graph, and CypherTune refuses to use a
database that holds more than 5,000 nodes.

```
docker run -d -p 127.0.0.1:7688:7687 -e NEO4J_AUTH=none neo4j:5.26
```

## Use

```
cyphertune schema   --uri bolt://localhost:7687
cyphertune optimize query.cypher --params params.json --uri bolt://localhost:7687 --scratch-uri bolt://localhost:7688 --out report.json
cyphertune verify   original.cypher rewrite.cypher --params params.json --uri ... --scratch-uri ...
```

- `--params` takes a JSON object or a list of objects. ISO datetime strings become datetimes; `{"$date": "2012-01-01"}`
  gives a date.
- `--notes` takes a text file with facts about the data that the schema does not show.
- Examples on LDBC SNB are in `examples/ldbc/`.

### MCP server

`cyphertune-mcp` (stdio) exposes `get_schema`, `optimize_cypher` and `verify_rewrite`. Configure it with
`CYPHERTUNE_URI`, `CYPHERTUNE_SCRATCH_URI`, `CYPHERTUNE_USER`, `CYPHERTUNE_PASSWORD` and `CYPHERTUNE_NOTES`.

## Layout

| Path | Content |
|---|---|
| `cyphertune/` | CLI, optimisation loop, schema introspection, MCP server |
| `verifier/` | small-graph generators (random, query-directed), LLM counterexample search, result comparison |
| `pilot/` | the first three pilots: pre-registrations, queries, raw results and findings |
| `demo/` | the demo page |
| `tests/` | unit tests (`pytest`) |

## Pilots

| Pilot | Question | Findings |
|---|---|---|
| 1 | How much does the wording of a Cypher query change its speed on LDBC SNB BI? | `pilot/FINDINGS.md` |
| 2 | How many wrong rewrites does each check let through? | `pilot/FINDINGS_V.md` |
| 3 | Do query-directed and model-proposed graphs do better on cases written beforehand? | `pilot/FINDINGS_V3.md` |

The 24 cases of pilot 3 were frozen before the detectors existed. `pilot/PREREGISTRATION_V3.sha256` holds their hash
(computed on Windows line endings: `sed 's/$/\r/' pilot/verif_cases_m.py | sha256sum`). The detectors have been improved
since, so their hashes no longer match.

To replay the counterexamples against an empty Neo4j:

```
docker run -d --rm -p 127.0.0.1:27688:7687 -e NEO4J_AUTH=none neo4j:5.26
python pilot/export_demo.py --check
```

A larger benchmark, on rewrites written by language models, is still running. Its results are not in this repository yet.

## Licence

Apache 2.0, see `LICENSE`. The LDBC queries and their specifications come from the LDBC Social Network Benchmark, see
`NOTICE`.

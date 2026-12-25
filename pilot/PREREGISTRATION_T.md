# Pilot 4 protocol: speed-up on a second dataset (25 Dec 2026)

Written and committed before any query of this pilot was run in this repository.

**Question.** Pilots 1 to 3 use LDBC SNB only, a synthetic benchmark. Does rewriting also make slow queries faster on
another graph, with queries that were not written for a benchmark of databases?

**Data.** The public Twitch graph of `neo4j-graph-examples/twitch` (`twitch-50.dump`, SHA-256
`bb0eed2e8901158db2472d2cbe3a9b5ffc6388b934496563cdadd44a82f26631`).

**Queries.** The queries of `neo4j/text2cypher-2024v1` (Apache 2.0, revision `d9f15541`) written for this graph, train and
test splits together. Kept: read-only, at least 1 s on the second run, no timeout at 30 s, at most 10,000 rows, one
query per shape (literals and aliases removed, the slowest of each shape), and the 25 slowest if there are more.

**Rewrites.** At most three per query, written by a coding assistant (Claude Opus 5.6) from what CypherTune gives a
model: the schema, the query and its PROFILE plan. They are frozen in `pilot/twitch/rewrites.json`, in a commit made
before any of them is run. No second attempt.

**Checks and timing.** The normal loop of `cyphertune optimize`: same result on the Twitch database, 40 random and 40
query-directed graphs, then five paired warm runs in random order. A rewrite is kept if it passes and is at least 1.2x
faster. The search for counterexamples by a language model is off.

**Reported.** Every selected query, including those without a kept rewrite, and:

1. the number of queries with a kept rewrite that is at least 2x faster. The expectation is the one of pilot 1: at least
   half of the queries;
2. the geometric mean of the speed-ups, over the kept rewrites and over all queries (1x when nothing is kept);
3. the number of rewrites rejected, by reason.

**Known limits.** The author of the rewrites had seen a list of slow Twitch queries, with their times, from an earlier
selection made with the same rule; no rewrite had been run. The rewrites do not come from the models that CypherTune
calls, so this measures what rewriting can gain and what the checks let through, not how good those models are. The
timings come from a shared GitHub Actions machine: only the ratios of paired runs are meaningful.

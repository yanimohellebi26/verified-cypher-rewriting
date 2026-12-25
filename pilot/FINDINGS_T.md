# Pilot 4 findings: speed-up on the Twitch graph (25 Dec 2026)

Protocol: `PREREGISTRATION_T.md`, committed before any query was run (999502d). The queries and the 30 rewrites were frozen
in 4be2c7c, then measured once, by [this GitHub Actions run](https://github.com/yanimohellebi26/verified-cypher-rewriting/actions/runs/51812296186),
with Neo4j 5.26. Raw results: `twitch/results-*.json`. The table below is printed by `python pilot/twitch.py report`.

## Material

The Twitch graph has 4.7M nodes and 10.1M relationships. Of the 1,686 queries written for it in `text2cypher-2024v1`, 1,640
take less than 1 s and 5 return too many rows. The other 41 have 34 different shapes; the 25 slowest are measured.

## Results

| | |
|---|---:|
| Queries | 25 |
| With a kept rewrite | 17 |
| With a kept rewrite at least 2x faster | **16 (64 %)** |
| Geometric mean of the speed-ups, 17 kept rewrites | 77.7x |
| Geometric mean over the 25 queries (1x when nothing is kept) | **19.3x** |

**Predeclared expectation, at least half of the queries 2x faster: met.**

| Query | Original | Rewrite | Speed-up | Outcome |
|---|---:|---:|---:|---|
| T01 (instance_id_25450) | 13.40 s |  |  | C1 counterexample, C2 not faster |
| T02 (instance_id_25757) | 10.57 s |  |  | C1 counterexample, C2 counterexample |
| T03 (instance_id_25521) | 9.72 s | 4.663 s | 2.1x | C1 inconclusive, C2 tested |
| T04 (instance_id_25788) | 9.46 s |  |  | C1 not faster, C2 not faster |
| T05 (instance_id_25753) | 8.63 s | 4.504 s | 1.9x | C1 inconclusive, C2 tested |
| T06 (instance_id_25466) | 7.90 s |  |  | C1 counterexample |
| T07 (instance_id_25552) | 7.06 s |  |  | C1 counterexample |
| T08 (instance_id_37384) | 3.25 s | 0.012 s | 278.1x | C1 tested |
| T09 (instance_id_42932) | 3.18 s | 0.008 s | 409.1x | C1 tested |
| T10 (instance_id_43649) | 3.20 s | 0.007 s | 478.9x | C1 tested |
| T11 (instance_id_33773) | 2.69 s | 0.181 s | 14.8x | C1 tested, C2 tested |
| T12 (instance_id_43423) | 3.09 s | 0.007 s | 454.4x | C1 tested |
| T13 (instance_id_43533) | 2.45 s | 0.025 s | 99.0x | C1 tested |
| T14 (instance_id_25556) | 2.43 s | 0.024 s | 99.5x | C1 tested |
| T15 (instance_id_25634) | 2.28 s | 0.023 s | 99.8x | C1 tested |
| T16 (instance_id_36703) | 2.73 s |  |  | C1 counterexample |
| T17 (instance_id_43628) | 2.47 s | 0.024 s | 101.8x | C1 tested |
| T18 (instance_id_36955) | 2.30 s | 0.025 s | 92.2x | C1 tested |
| T19 (instance_id_36948) | 2.39 s | 0.025 s | 97.1x | C1 tested |
| T20 (instance_id_24559) | 2.26 s | 0.024 s | 94.0x | C1 tested |
| T21 (instance_id_36665) | 2.28 s | 0.035 s | 65.2x | C1 tested |
| T22 (instance_id_43537) | 2.38 s | 0.024 s | 99.9x | C1 tested |
| T23 (instance_id_25534) | 2.16 s |  |  | no rewrite |
| T24 (instance_id_34151) | 2.36 s |  |  | C1 counterexample |
| T25 (instance_id_37114) | 2.37 s | 0.014 s | 169.8x | C1 tested |

Of the 30 rewrites, 18 passed (T11 has two) and 12 were rejected: 7 for a counterexample, 3 because they were not at least
1.2x faster, 2 as inconclusive. The two inconclusive ones (T03, T05) keep users with more than 3 streams, and none of
their test graphs had such a user. All 30 returned the same result as the original on the Twitch database.

## Where the speed-ups come from

Few ideas explain them, so 17 kept rewrites are not 17 independent observations:

- 9 queries count `MODERATOR` relationships per user. The rewrite starts from the few streams instead of the 4.7M nodes:
  65x to 102x.
- 5 queries count the chatters of each stream. The rewrite reads the degree of the stream instead of following
  every `CHATTER` relationship: 170x to 479x.
- T11 also starts from the streams: 15x.
- T03 and T05 use the degree as an upper bound before an exact count: about 2x.

The five slowest queries count distinct streams or games per user. Two of them have a kept rewrite, about 2x faster.

## The counterexamples come from ties (analysis made after the results)

`python pilot/twitch_ties.py` recomputes, without a database, the rows that the original query may return on the minimal
graph of each counterexample. In all 8 cases (the 7 above, and T01 C2, which was also too slow), a `LIMIT` cuts a group of
tied rows, and the rows of the original and of the rewrite are both a valid answer. For T16 (`LIMIT` without `ORDER BY`),
the two recorded results are even the same. These counterexamples do not show that a rewrite is wrong.

CypherTune accepts another choice of tied rows only when the `ORDER BY ... LIMIT` is in the final `RETURN` and sorts on
returned columns, with at least two tied rows inside the limit. Here it is in a `WITH` (T01, T02, T06, T07), missing (T16),
or keeps a single row (T24). The figures above count these rewrites as rejected, as the protocol says. Whether a rewrite
that breaks ties differently is acceptable depends on the user, but the report should name the reason. It does not yet.

## Limits

1. The rewrites were written by a coding assistant (Claude Opus 5.6), not by the models that CypherTune calls. That assistant
   had seen a list of slow Twitch queries before. This measures what rewriting can gain, not how good those models are.
2. The queries come from one graph and one text-to-Cypher dataset, and only the slow ones (41 of 1,686) were considered:
   the others take less than 1 s and were not studied.
3. Most rewrites rely on facts that the schema reader found in the data (every `MODERATOR` relationship ends at a
   `Stream`). Neo4j does not enforce them. A rewrite may become wrong if later data breaks them.
4. The kept rewrites of T03 and T05 were compared on 80 small graphs, but only 6 gave a non-empty result.
5. The search for counterexamples by a language model, the strongest check of pilot 3, was off.
6. Shared machines, warm cache, five pairs of runs per query. The ratios are meaningful, the absolute times are not.

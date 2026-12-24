# Pilot findings (7 Dec 2026)

Setting: LDBC SNB BI, scale factor 1 (3.0M nodes, 17.2M relationships), Neo4j 5.26.27 Community, reference indexes,
heap 8 GB, page cache 6 GB, one machine, sequential runs. 16 BI templates whose reference implementation is plain Cypher.
Criteria were written in `PREREGISTRATION.md` before any result. Reproduce with `harness.py`, `summary.py`, `eval_rewrites.py`.

## Stage 1: queries written by two LLMs from the natural-language specification (one attempt, 5 parameter bindings)

| Generator | Correct on all bindings | Wrong | Timeout | Syntax error |
|---|---|---|---|---|
| strong | 15 / 16 (+ Q14: correct on 4 bindings, timeout on 1) | 0 | 0 | 0 |
| light | 7 / 16 | 7 | 1 | 1 |

Time of correct LLM-written queries against the reference (geometric mean of paired warm-run ratios):

- At least 3x slower than the reference: 4 of 23 (17 %) on 5 bindings, 5 of 23 (22 %) on the 2 predeclared bindings:
  strong Q11 (13x), strong Q14 (42x, one timeout), strong Q17 (7x, 0.1 s), light Q11 (27x), light Q8 (3.0-3.1x).
- At least 3x faster than the reference: 3 of 23 (13 %): strong Q4 (21x), strong Q8 (169x), strong Q16 (72x, but the
  result is empty on every binding, so equality is uninformative).
- Templates where two result-equal formulations differ by at least 3x: 6 of 16 (Q4, Q8, Q11, Q14, Q16, Q17), up to 500x.

**G1 (predeclared: at least 25 % of correct LLM-written queries are 3x slower than the reference): not met (17-22 %).**
The gap exists in both directions: the reference implementation of the benchmark is itself 20-170x slower than an
LLM-written equivalent on two templates.

## Stage 2: rewriting slow queries from the query text and its PROFILE plan (5 bindings, results compared with the reference)

| Target | Rewriter | Best candidate | Speed-up | Against the reference | Results equal |
|---|---|---|---|---|---|
| strong Q11 (13x slower than the reference) | main assistant, blind | C1 | 11x | 0.9x | 5 / 5 |
| strong Q14 (42x slower, one timeout) | main assistant, blind | C2 | 53x | 1.3x faster | 5 / 5 |
| light Q11 (27x slower) | main assistant, blind | C1 | 37x | 1.4x faster | 5 / 5 |
| light Q8 (3x slower) | main assistant, not blind | C1 | 558x | 188x faster | 5 / 5 |
| light Q9 (never finished in 120 s) | main assistant, not blind | C2 | more than 86x | 0.9x | 5 / 5 (against the reference only) |
| reference Q8 | sub-agent, blind | C2 | 181x | 181x faster | 5 / 5 |
| control: strong Q5 (already fast) | sub-agent, blind | C2 | 1.3x | | 5 / 5 |
| control: strong Q7 (already fast) | sub-agent, blind | C2 | 1.3x | | 5 / 5 |

19 candidates in total; none changed a result and none failed. On the two controls the candidates need 1.2-2.9x fewer
db hits; their run times (10-30 ms) differ from the originals by less than the measurement noise.

**G2 (predeclared: at least half of the slow-correct queries get a rewrite that is 2x faster with equal results): met, 4 of 5**
(strong Q17 was not attempted).

## What limits these conclusions

1. Rewriter independence. 16 of 19 sub-agent rewriting runs were blocked by a content filter (cause not established; the
   outputs of a public benchmark's questions may resemble public code); five targets were rewritten
   by the main assistant, two of them after it had seen another formulation of the same question.
2. Memorisation. LDBC SNB is public. The strong generator added a filter (`content IS NOT NULL` in Q1) that is in the
   reference implementation but not in the specification text it was given. A benchmark for this project cannot rest on
   LDBC questions alone: it needs renamed schemas, new templates and other graphs.
3. Unnamed models. The generators and rewriters are assistant sub-agents, not versioned public models.
4. Equality was tested on one database and five bindings. This is not equivalence: two candidates are equal to their
   original only if every person has exactly one city, which holds in this database but is not stated in the schema.
5. One scale factor, Community edition (slotted runtime), warm cache, two repetitions.
6. Q16 has an empty reference result on all bindings, Q17 on three of five.
7. The original light Q9 never finished, so a rewrite of it cannot be compared with it at this scale: verification must
   run on a smaller database where the original terminates.

## Consequences for the project

- Reframe RQ1 from "agents write slow queries" to "performance depends heavily on the formulation, for experts and LLMs
  alike, and the planner does not close the gap"; measure the prevalence on held-out templates and at larger scale.
- The verification contract must carry declared cardinality constraints (finding 4) and a small-database stage (finding 7).
- Test the prediction that the gaps grow with scale (the slow plans enumerate pairs or triples of a country's persons):
  SF10 and SF30.

## Scale test on SF10 (7 Dec 2026, evening)

Same queries and rewrites on LDBC SNB BI SF10 (27.2M nodes, 170.3M relationships), Neo4j 5.26 Community, heap 8 GB,
page cache 16 GB, 2 bindings, timeout 600 s, one warm run (no PROFILE). Data: `results_sf10.jsonl`,
`rewrites_sf10.jsonl`.

Queries written from the specification:
- The largest gaps grow: strong Q16 is 988x faster than the reference (34x at SF1), strong Q8 305x (185x), the official Q4
  is 6.5x slower than strong Q4. Strong Q11 and light Q11 (triangles) no longer finish in 600 s while the reference takes
  15 s (more than 41x; 15x and 31x at SF1); light Q9 and light Q17 time out too.
- Not all gaps grow: light Q8 went from 3.1x slower to equal, strong Q17 from 10x slower to 1.7x faster. Growth with scale
  is a property of the slow plans that enumerate pairs or triples, not a general law.
- The predeclared G1 share falls to 5 % (1 of 21) only because the slowest queries now time out and are no longer counted
  as correct; counting queries correct at SF1 that are >= 3x slower or time out at SF10: strong Q11, strong Q14, light Q11
  (3 of 23, 13 %).

Rewrites chosen at SF1, run unchanged at SF10 (equal results on both bindings for every candidate that finished):
- 29x-365x faster than their originals (strong Q14 C2: 67x; light Q9 C2: 81x, 1.8x faster than the reference; reference
  Q8 C2: 366x).
- **The best candidate at SF1 is not the best at SF10.** For both triangle queries, C1 (collect the country's persons in a
  list, membership tests in memory) was the fastest at SF1 (11x and 37x) and now runs out of memory or times out, while
  C2 (semi-join on the location path) is 29x faster. Candidate selection must be done at the target scale, or rewrites
  must be checked for robustness to scale before they are pinned. (Light Q11 C1 is also the non-equivalent rewrite N12 of
  pilot 2.)

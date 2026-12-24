# Pilot 2 findings: verifying Cypher rewrites (7 Dec 2026)

Protocol and criteria: `PREREGISTRATION_V.md` (written before any detector ran). Cases: `verif_cases.py`.
Code: `verif_pilot.py`, `../verifier/graphs.py`, `../verifier/schema_ldbc.py`. Raw results: `verif_results.jsonl`
(first pass with a strict order comparator: `verif_results_v1_strict.jsonl`).

## Material
21 rewrites that are not equivalent on every database conforming to the declared schema (hazards H1-H12), each with a
hand-written witness graph; 7 rewrites equivalent by construction. Base queries: correct LDBC SNB BI queries of the
pilot (SF1). One negative (N15, H9: secondary sort key dropped) has no witness that separates the queries deterministically
(the engine happened to return tied rows in the expected order), so it is excluded as the protocol requires: 20 negatives.

## Results (20 negatives with a valid witness, 7 positives)

| Detector | Negatives detected | Positives rejected |
|---|---|---|
| D1 result equality on full SF1 (3M nodes), 5 official bindings | 9 (45 %) | 0 |
| D2 result equality on 3 random 10 % node samples of SF1 (+ parameter anchors), 5 bindings each | 7 (35 %) | 0 |
| D3 60 random schema-conforming graphs (about 40 nodes) | 17 (85 %) | 0 |
| D4 60 graphs = D3 + 1-3 hazard-aware mutations | 17 (85 %) | 0 |

Per hazard, D1 misses: H2 bag/set (2 of 2), H6 boundaries (3 of 3), H7 to-one (2 of 2), H8 parallel relationships (2 of 2),
H10 depth bound (1 of 2), H12 grouping key (2 of 2). D1 catches H1, H3 (partly), H4, H5, H11 and the excluded H9 case.
All detectors miss N12 (the pilot's own accepted rewrite of light Q11, wrong when a person has two cities in the
country), N17 (reply depth bounded to 20) and one or two boundary cases (N10 for D3, N11 for D4).

## Against the predeclared criteria
- **V1 met**: D1 misses 55 % of the negatives (bar: 25 %). The pilot's own stage-2 rewrite N12, accepted on 5 bindings, is
  one of them.
- **V2 not met**: D4 detects 85 % (bar: 90 %) and does not beat D3 (bar: +20 points). Generic hazard mutations added to a
  random graph do not help at this budget; small random graphs already find most differences.

## Additional observations
- Downsampling (D2) is worse than the full database: it loses relationships that the queries need (N16 and N03 are found
  on the full database but not on samples), and it cannot create what the data never contains (parallel relationships,
  two cities, duplicate names, boundary values).
- No detector rejected an equivalent rewrite once the comparison allowed rows tied under ORDER BY to be reordered or cut
  by LIMIT; with a strict order comparison, D4 rejected one positive (two tags with the same name tied in the sort).
  Ties must be handled explicitly; the H9 hazard (non-total ORDER BY) is better caught statically.
- In random graphs only 3-70 % of the 60 graphs give a non-empty base result, depending on the query: graph generation
  must be guided by the query's patterns and parameters (shared anchors, values at range boundaries, long chains, a node
  with two targets inside a cycle). This is what the three misses need.

## Consequences
1. Result equality on the target database (current practice of LLM rewriters) is not a safe gate for Cypher rewrites:
   claim confirmed, and it holds for a rewrite produced in our own pilot.
2. Plain small-graph testing (SQLWitness-style) already does most of the work: the verifier must include it, but it is not
   new as an idea. The open part is the hard residue: query-pattern-directed generation (instantiate the query's own
   patterns, then mutate) and LLM-proposed counterexamples confirmed by execution, both to be evaluated on new negatives
   written before those detectors exist.
3. Next test of the verifier: natural LLM rewrites (not hand-made mutants), with named models.

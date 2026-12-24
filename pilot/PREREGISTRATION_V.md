# Pilot 2: can result equality on the real database be trusted to verify Cypher rewrites?

Criteria fixed before any result (7 Dec 2026, 17:00).

## Question
A rewrite is accepted today by running both queries on the production database and comparing results (the practice of
LLM rewriters; ReSequel does the same on downsampled data). Many Cypher semantic differences only show on data that the
current database does not contain: a person with two cities, two parallel relationships, a value equal to a range
boundary, a missing optional relationship, ties under ORDER BY ... LIMIT. Such a rewrite passes today and silently
returns wrong results after the data changes.

## Material
Base queries: the pilot's correct LDBC SNB BI queries (official, strong, light) on SF1.
Negatives: rewrites that are NOT equivalent on every database that conforms to the declared schema, one per
(base query, hazard) where the hazard applies, each with a witness (a small graph where the results differ), written
before measuring detection. Hazard catalogue:
  H1 relationship uniqueness lost (one MATCH pattern split into two MATCH clauses);
  H2 bag versus set (DISTINCT added or removed before an aggregation; count(x) vs count(DISTINCT x));
  H3 OPTIONAL MATCH replaced by MATCH, or the reverse;
  H4 null semantics (count(*) vs count(x) after OPTIONAL MATCH; = null; property missing vs empty string);
  H5 relationship direction (undirected vs directed);
  H6 range boundaries (< vs <=, > vs >=);
  H7 to-one assumption (a relationship type used as if each node had exactly one, e.g. one city per person);
  H8 parallel relationships (counting relationships vs distinct neighbours);
  H9 ties under ORDER BY ... LIMIT (sort key dropped or shortened);
  H10 variable-length paths (*0.. vs *1.., path vs node reachability);
  H11 label assumptions (Message vs Post / Comment, multi-label nodes);
  H12 grouping key changed (group by node vs by a non-unique property).
Positives: rewrites that are equivalent by construction (the pilot's verified rewrites plus rule-based transformations
from the graph-database testing literature), to measure false rejections.

## Detectors compared
D1 result equality on the full SF1 database, 5 official parameter bindings (current practice).
D2 result equality on downsampled databases (random node sample keeping induced relationships, 3 samples, 10 % of nodes;
   ReSequel-style).
D3 random small graphs conforming to the schema (same budget as D4).
D4 targeted counterexample search: start from the neighbourhood of the parameter anchors and apply hazard-aware graph
   mutations (add a second relationship of a to-one type, duplicate a relationship, set a value to a parameter boundary,
   remove an optional relationship, duplicate a sort key, add cycles and multi-label nodes), then compare results.

## Criteria
V1 (the problem exists): D1 misses at least 25 % of the negatives.
V2 (targeted search helps): D4 detects at least 90 % of the negatives and at least 20 points more than the best of D2 and
   D3, with no false rejection of a positive.
GO for the verifier as the main contribution if V1 and V2 hold. If V1 fails (result equality on the real database already
catches almost everything), the contribution reduces to measurement + tool.
Report per hazard, with the number of negatives, so that a single hazard cannot carry the result.

## Known limits
Negatives are written by the experimenter (risk of choosing hazards that D1 misses): every hazard of the catalogue gets
negatives where it applies, chosen before running D1; the catalogue comes from Cypher semantics, not from D1 results.
Natural LLM errors may follow a different distribution: measured later on real LLM rewrites.

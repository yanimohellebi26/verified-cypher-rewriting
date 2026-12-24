# Pilot 3: query-directed and LLM-proposed counterexamples for Cypher rewrites

Written 7 Dec 2026, 22:15, before the two new detectors (D5, D6) exist. The held-out cases are in
`verif_cases_m.py`; its SHA-256 is recorded in `PREREGISTRATION_V3.sha256` before any D5/D6 code is written.

## Why
Pilot 2 (`FINDINGS_V.md`): result equality on the target database (D1) misses 55 % of non-equivalent rewrites; small
random schema-conforming graphs (D3) catch 85 %; generic hazard mutations (D4) do not add anything. The residue needs a
structure tied to the query: a value exactly on a range boundary computed from the parameters, a reply chain deeper than
a bound, a node with two targets inside the query's own pattern.

## Detectors
D5 query-directed generation (no LLM): parse the MATCH / OPTIONAL MATCH / EXISTS / COUNT patterns of both queries,
   instantiate each pattern as fresh nodes and relationships with parameter values on the anchors (names, tags,
   countries), put datetime properties on the boundaries derived from the parameters and the durations in the query text,
   then apply pattern-level mutations: duplicate a relationship of the pattern (parallel), give a pattern node a second
   target of the same type (to-one break), merge two pattern nodes of the same kind (uniqueness / cycles), extend a
   variable-length segment to depth 1, 2, bound+1 and 25, drop an optional part, copy a sort key between nodes (ties).
   Same budget as D3: 60 graphs per case.
D6 LLM-proposed counterexamples: a named model receives the declared schema, both queries and one parameter binding,
   and returns a small graph in JSON where it expects different results; the graph is loaded and both queries are
   executed; a proposal counts only if execution confirms the difference. Up to 5 proposals per case, the execution
   outcome of the previous proposal is fed back. No access to the witness.

## Held-out material
18 new negatives on base queries and hazards chosen to cover the catalogue, each with a witness that must separate base
and rewrite when executed (a case whose witness does not separate them is excluded before running any detector), and 6
new positives (equivalent on every conforming database). The pilot-2 residue (N10, N11, N12, N17) is reported
separately (it is not held-out: it motivated the design).

## Criteria (on the held-out negatives with a valid witness)
V3a D5 detects at least 90 % and at least 10 points more than D3 at the same budget, with no false rejection.
V3b The combined verifier (D3 + D5 + D6) detects at least 95 %, with no false rejection.
V1-replication D1 (result equality on SF1, 5 bindings) misses at least 25 %.
Report per case and per hazard. A false rejection is any detected difference on a positive (D6 proposals included).

## Known limits
The experimenter writes both the cases and D5 (mitigated by the freeze above, by covering every hazard class, and by
reporting D3 and D1 on the same cases). Natural LLM rewrite errors are not yet measured (next step).

# Pilot 3 findings: query-directed (D5) and LLM-proposed (D6) counterexamples (7-8 Dec 2026)

Protocol: `PREREGISTRATION_V3.md`. Held-out cases `verif_cases_m.py`, frozen before D5 and D6 existed; the SHA-256 of the
cases, of D5 (`verifier/directed.py`) and of D6 (`verifier/llm_cex.py`) are in `PREREGISTRATION_V3.sha256`, each recorded
before the detector ran on the held-out cases. D5 was tuned on the pilot-2 cases only. Raw results:
`verif_results_m.jsonl`; LLM call log `llm_calls.jsonl`.

## Held-out results (18 negatives, all with a separating witness; 6 positives)

| Detector | Negatives detected | Positives rejected |
|---|---|---|
| D1 result equality on full SF1, 5 bindings | 10 (56 %) | 0 |
| D3 60 random schema-conforming graphs | 10 (56 %) | 0 |
| D4 D3 + generic hazard mutations | 12 (67 %) | 0 |
| D5 60 query-directed graphs (frozen) | 12 (67 %) | 0 |
| D3 + D5 | 13 (72 %) | 0 |
| D6 Gemini 3.8 Flash (Vertex AI), up to 5 proposals | **18 (100 %)** | 0 |
| D6 gpt-oss-120b (Vertex AI MaaS), up to 5 proposals | **18 (100 %)** | 0 |

D6: Gemini found 17 of 18 on the first proposal (M03 on the second); gpt-oss-120b 15 of 18 on the first (M05, M18 on the
second, M03 on the third). On the positives, no proposal produced a difference (by construction a D6 rejection needs an
executed difference, so a false rejection can only come from a comparator error).

Not found by D5: boundaries relative to another value (M01, M10), `*0..` vs `*1..` on a post that is itself the message
(M11), depth bound 10 (M16), merged MATCH clauses (M05), the same discussion reached from two forums (M18).

## Against the predeclared criteria
- V3a (D5 >= 90 % and +10 points over D3): **not met** (67 %, +11 points).
- V3b (combined D3 + D5 + D6 >= 95 %, no false rejection): **met** (100 %, 0 of 6).
- V1 replication (D1 misses >= 25 %): **met** (D1 misses 44 %).

## Cost
111 calls in total: Gemini 3.8 Flash 54 calls (116k input, 27k output, 274k thinking tokens, 41 s per call),
gpt-oss-120b 57 calls (120k input, 143k output tokens, 11 s per call). Billed on Vertex AI (exact amount
to be read from the billing report).

## Interpretation and limits
1. A model asked to build a counterexample graph, with execution as the judge, is far stronger than any search we wrote:
   100 % against 67-72 %, with both a proprietary and an open-weights model. The execution check keeps it sound: a
   proposal never counts unless the database itself returns different results.
2. Limit, important: every negative is a small edit of the base query, so the textual difference points at the hazard.
   Natural LLM rewrites change much more of the query; detection may be harder there. The next experiment must use
   natural rewrites from named models (with ground truth from D1 on several scale factors + D3/D5/D6 + manual review).
3. Limit: absence of a counterexample is not a proof. The four-status contract stays: proved (when a prover covers the
   fragment), tested (D3/D5/D6 budget exhausted without a difference), counterexample, unsupported.
4. Graph-specific hazards found only by D6 in this set: relative boundaries, depth bounds, merged patterns (relationship
   uniqueness), multiplicity through two paths. These are the cases that a Cypher verifier must handle and that SQL
   refutation tools do not model.

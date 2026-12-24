# Pilot: criteria fixed before any result (7 Dec 2026, written during data import)

Setting: LDBC SNB BI, SF1, Neo4j 5.26 Community (slotted runtime), indexes of the LDBC reference implementation,
heap 8 GB, page cache 6 GB. No APOC / GDS.

Templates: all 16 BI read queries whose reference implementation uses plain Cypher (1-9, 11-14, 16-18). No selection.
Generators: two LLM sub-agents (a strong and a light model), one attempt each, same schema text, prompt silent on
performance, blind to the reference Cypher.
Parameters: first two bindings of the official SF1 parameter files.
Correct = same result as the reference on both bindings (ordered, or same multiset when ties allow reordering).
Time = median of two warm unprofiled runs; timeout 120 s. PROFILE only for db hits and operators.

G1 headroom. Among correct LLM-written queries (both generators pooled): share with time >= 3x the reference
    (or timeout where the reference finishes). GO needs >= 25 %. Also report the opposite (LLM >= 3x faster).
G2 fixability. For those slow-correct queries: an LLM rewriter that sees the PROFILE plan proposes at most 3 candidates;
    success = equal results on both bindings and >= 2x faster than the slow query. GO needs >= 50 % of them.
Controls. Same rewriter on queries already within 1.5x of the reference: count regressions and result changes.
Hazard. Number of proposed rewrites that change results on these two bindings.
Inconclusive if fewer than 8 correct LLM-written queries in total.

Known limits of this pilot: one scale factor, unnamed assistant models as generators and rewriter, equality checked on the
same database only, tiny sample. It tests whether the phenomenon exists, nothing more.

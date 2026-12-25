"""LLM rewriting: candidate faster formulations of a read-only Cypher query."""
from __future__ import annotations

import json
import re

from verifier.llm_cex import chat

SYSTEM = """You are an expert in Neo4j 5 Cypher performance and semantics.
Rewrite a read-only query so that it runs faster on the database described below, while returning EXACTLY the same
result on EVERY database that conforms to the schema, not only on this one:
- the same columns, with the same names, in the same order;
- the same rows with the same multiplicities (bag semantics) and the same values (including nulls and float results);
- the same row order wherever the original ORDER BY determines it, and the same LIMIT / SKIP.
Assume nothing the schema does not state. In particular a node may have zero, one or several relationships of any type,
parallel relationships may exist, property values may be missing (null), and names need not be unique.
Remember Cypher semantics: within one MATCH pattern a relationship is matched at most once, OPTIONAL MATCH keeps rows
with nulls, aggregation groups by the non-aggregated expressions, count(x) ignores nulls but count(*) does not.
Typical levers: start from the most selective indexed anchor; avoid enumerating pairs or triples when a set test or a
semi-join suffices; aggregate or deduplicate early when it provably does not change multiplicities; replace repeated
expansions with one expansion and a collected set; use EXISTS { } and COUNT { } subqueries; push filters into patterns;
avoid Cartesian products; avoid materialising variable-length paths when only reachability matters.
Use only Neo4j 5 Cypher features that the original query uses or that are built in (no APOC or GDS procedures unless the
original uses them). Do not write to the database."""

USER = """Database schema:
{schema}

Original query:
```cypher
{query}
```

Parameter binding used for the measurements below (JSON): {params}

Measured on this database: {timing}
{plan_kind} plan of the original query:
```
{plan}
```
{feedback}
Propose {k} different rewrites, each a complete query, ordered from the most to the least promising.
Answer with one JSON object only:
{{"candidates": [{{"idea": "<one or two sentences: what changes and why the result is identical>", "query": "<Cypher>"}}]}}"""


def _extract(text: str) -> list[dict]:
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, flags=re.S)
    s = m.group(1) if m else text[text.find("{"): text.rfind("}") + 1]
    obj = json.loads(s, strict=False)
    out = []
    for c in obj.get("candidates", []):
        q = str(c.get("query", "")).strip()
        q = re.sub(r"^```(?:cypher)?\s*|\s*```$", "", q).strip().rstrip(";")
        if q:
            out.append({"idea": str(c.get("idea", ""))[:600], "query": q})
    return out


def propose(model: str, schema_text: str, query: str, params_json: str, timing: str, plan_kind: str, plan_text: str,
            k: int = 4, feedback: str = "", deadline: float | None = None) -> tuple[list[dict], dict]:
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": USER.format(schema=schema_text, query=query, params=params_json,
                                                        timing=timing, plan_kind=plan_kind, plan=plan_text, k=k,
                                                        feedback=("\n" + feedback + "\n") if feedback else "")}]
    usage_all = {"calls": 0, "seconds": 0.0, "in": 0, "out": 0}
    for attempt in range(2):
        text, usage = chat(model, messages, max_tokens=16384, json_mode=True, deadline=deadline)
        usage_all["calls"] += 1
        usage_all["seconds"] += usage.get("seconds") or 0
        usage_all["in"] += usage.get("in") or 0
        usage_all["out"] += (usage.get("out") or 0) + (usage.get("thoughts") or 0)
        try:
            return _extract(text), usage_all
        except Exception as e:
            messages += [{"role": "assistant", "content": text[:6000]},
                         {"role": "user", "content": f"That was not valid JSON ({e}). Answer with the JSON object only."}]
    return [], usage_all

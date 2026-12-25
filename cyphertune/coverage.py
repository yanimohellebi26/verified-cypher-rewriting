"""Did the test graphs exercise the queries at all?

Two queries that find nothing agree trivially: `MATCH (p) WHERE p.id = 7 RETURN count(p)` returns 0 on every graph
without node 7, whatever the rewrite does. Two measures, on the graphs where the results were equal:
  clauses   for each MATCH and OPTIONAL MATCH outside subqueries, the graphs on which it matched something. The query is cut
            after the clause and run with RETURN 1 LIMIT 1;
  nonempty  the graphs on which the original query returned something else than on an empty database.
"""
from __future__ import annotations

import re

from . import db

CLAUSE = re.compile(r"(?<![\w.$:])(OPTIONAL\s+MATCH|MATCH|WITH|RETURN|UNWIND|CALL|UNION(?:\s+(?:ALL|DISTINCT))?|ORDER\s+BY|SKIP|"
                    r"OFFSET|LIMIT)\b", re.I)
SKIPPED = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`[^`]*`|//[^\n]*|/\*.*?\*/", re.S)


def _top_level(text: str) -> str:
    """The text with strings, comments and everything between brackets blanked out, at the same positions."""
    text = SKIPPED.sub(lambda m: " " * len(m.group(0)), text)
    out, depth = [], 0
    for ch in text:
        depth -= ch in ")]}"
        out.append(ch if depth <= 0 else " ")
        depth += ch in "([{"
    return "".join(out)


def match_clauses(text: str) -> list[tuple[str, str]]:
    """(clause, query that returns a row if the clause matches) for the MATCH clauses outside subqueries."""
    flat = _top_level(text)
    words = [m for m in CLAUSE.finditer(flat) if not (m.group(1).upper() == "WITH" and re.search(r"\b(STARTS|ENDS)\s+$",
                                                                                                flat[:m.start()], re.I))]
    out, start = [], 0
    for i, m in enumerate(words):
        word = m.group(1).upper()
        if word.startswith("UNION"):
            start = m.end()
        elif word.endswith("MATCH"):
            end = words[i + 1].start() if i + 1 < len(words) else len(text)
            out.append((" ".join(text[m.start():end].split()),
                        f"{text[start:m.start()]}MATCH{text[m.end():end]}\nRETURN 1 AS matched LIMIT 1"))
    return out


class Coverage:
    def __init__(self, base: str, rewrite: str):
        self.base = base
        self.graphs = self.nonempty = 0
        # probe -> (query, clause); a clause written identically in both queries is measured once
        self.probes = {probe: (name, clause) for name, text in (("rewrite", rewrite), ("original", base))
                       for clause, probe in match_clauses(text)}
        self.hits = dict.fromkeys(self.probes, 0)
        self._empty: dict[str, list | None] = {}

    def observe(self, session, params: dict, rec: dict) -> None:
        """Measure the graph that is loaded; `rec` is the result of verify.run_pair on it."""
        self.graphs += 1
        for probe in list(self.hits):
            r = db.run(session, probe, params, 10)
            if r["ok"]:
                self.hits[probe] += bool(r["rows"])
            else:                       # the cut query is not valid Cypher: this clause is not measured
                del self.hits[probe]
        self.nonempty += rec["rows"] != self._on_empty(session, params)

    def _on_empty(self, session, params: dict) -> list | None:
        """The result of the original query on an empty database; the loaded graph is left as it was."""
        key = repr(sorted(params.items()))
        if key not in self._empty:
            with session.begin_transaction(timeout=10) as tx:
                tx.run("MATCH (n) DETACH DELETE n").consume()
                try:
                    self._empty[key] = [tuple(db.norm(v) for v in r.values()) for r in tx.run(self.base, params)]
                except Exception:
                    self._empty[key] = []
                tx.rollback()
        return self._empty[key]

    def gaps(self) -> list[str]:
        """Reasons why equal results say nothing."""
        out = [f"in the {self.probes[p][0]} query, `{self.probes[p][1][:160]}` matched nothing on any of the {self.graphs} "
               "graphs compared" for p, n in self.hits.items() if n == 0]
        if not out and not self.nonempty:
            out.append(f"on all {self.graphs} graphs compared, the queries returned what they return on an empty database")
        return out

    def report(self) -> dict:
        return {"graphs": self.graphs, "nonempty": self.nonempty,
                "clauses": [{"query": self.probes[p][0], "clause": self.probes[p][1][:160], "matched": n}
                            for p, n in self.hits.items()]}

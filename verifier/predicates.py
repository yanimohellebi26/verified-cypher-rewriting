"""Comparisons written in a query (`p.id = $x`, `p.uid IN [1, 2]`, `r.rate > 1000.5`) and the property values that
satisfy them or sit on their boundary. Without these values the generated graphs would never contain the pattern that
such a query looks for, and comparing two queries on them would say nothing.

This is a light regex reading, not a Cypher parser: whatever it does not understand is left to random values, and
cyphertune.verify measures whether the MATCH clauses were satisfied.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from dataclasses import dataclass

from .schema import ACTIVE as S

UTC = dt.timezone.utc
UNITS = {"days": dt.timedelta(days=1), "hours": dt.timedelta(hours=1), "minutes": dt.timedelta(minutes=1),
         "months": dt.timedelta(days=30), "years": dt.timedelta(days=365)}
SCALAR = r"""\$[A-Za-z_]\w*|'[^']*'|"[^"]*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|\btrue\b|\bfalse\b"""
VALUE = rf"(?:date|datetime)\(\s*(?:{SCALAR})\s*\)|{SCALAR}|\[[^\[\]]*\]"
TERM = rf"({VALUE})(?![\w.\[])\s*(?:([+-])\s*duration\(\{{\s*(\w+)\s*:\s*(\$?\w+)\s*\}}\))?"
PROPERTY = r"(?<![\w.$])([A-Za-z_]\w*)\.([A-Za-z_]\w*)"
ORDER = r"<=|>=|<>|<|>|=(?!~)"
PROP_FIRST = re.compile(rf"{PROPERTY}\s*({ORDER}|\bIN\b|\bSTARTS\s+WITH\b|\bENDS\s+WITH\b|\bCONTAINS\b)\s*{TERM}", re.I)
TERM_FIRST = re.compile(rf"(?<![\w.$]){TERM}\s*({ORDER}|\bIN\b)\s*{PROPERTY}\b", re.I)


@dataclass
class Comparison:
    var: str
    prop: str
    op: str            # upper case; "HAS" stands for `value IN var.prop`
    term: str          # the compared expression, as written
    values: list       # values that satisfy the comparison or sit next to its boundary
    plain: bool        # neither negated nor part of a larger arithmetic expression


def strip_comments(text: str) -> str:
    return re.sub(r"//[^\n]*", "", text)


def evaluate(term: str, params: dict):
    """The value of a parameter or a literal, or None when the expression is anything else."""
    term = term.strip()
    m = re.fullmatch(rf"(date|datetime)\(\s*({SCALAR})\s*\)", term, flags=re.I)
    if m:
        v = evaluate(m.group(2), params)
        if isinstance(v, str):
            try:
                v = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
            except ValueError:
                return None
        return fit(v, S.DATE if m.group(1).lower() == "date" else S.DT)
    if term.startswith("["):
        return [evaluate(x, params) for x in re.findall(SCALAR, term, flags=re.I)]
    if not re.fullmatch(SCALAR, term, flags=re.I):
        return None
    if term[0] == "$":
        return params.get(term[1:])
    if term[0] in "'\"":
        return term[1:-1]
    if term.lower() in ("true", "false"):
        return term.lower() == "true"
    return int(term) if re.fullmatch(r"-?\d+", term) else float(term)


def fit(v, ptype: str):
    """`v` as a value of the property type `ptype`, or None when it cannot be one."""
    if ptype == S.BOOL:
        return v if isinstance(v, bool) else None
    if ptype in (S.INT, S.FLOAT):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or abs(v) >= 2 ** 63:
            return None
        return float(v) if ptype == S.FLOAT else math.floor(v)
    if ptype in (S.DT, S.DATE):
        if isinstance(v, dt.datetime):
            return (v if v.tzinfo else v.replace(tzinfo=UTC)) if ptype == S.DT else v.date()
        if isinstance(v, dt.date):
            return dt.datetime(v.year, v.month, v.day, tzinfo=UTC) if ptype == S.DT else v
        return None
    if ptype == S.STRLIST:
        return v if isinstance(v, list) and all(isinstance(x, str) for x in v) else None
    return v if isinstance(v, str) else None


def fitting(values: list, ptype: str) -> list:
    """The distinct values that fit `ptype`."""
    out = []
    for v in values:
        f = fit(v, ptype)
        if f is not None and f not in out:
            out.append(f)
    return out


def _around(v) -> list:
    if isinstance(v, dt.datetime):
        eps = dt.timedelta(milliseconds=1)
    elif isinstance(v, dt.date):
        eps = dt.timedelta(days=1)
    elif isinstance(v, (int, float)) and not isinstance(v, bool):
        eps = 1
    else:
        return [v]
    return [v, v + eps, v - eps]


def comparisons(text: str, params: dict) -> list[Comparison]:
    text = strip_comments(text)
    found = [(m, *m.groups()) for m in PROP_FIRST.finditer(text)]
    for m in TERM_FIRST.finditer(text):
        term, sign, unit, amount, op, var, prop = m.groups()
        found.append((m, var, prop, "HAS" if op.upper() == "IN" else op, term, sign, unit, amount))
    out = []
    for m, var, prop, op, term, sign, unit, amount in found:
        v = evaluate(term, params)
        if v is None:
            continue
        op = " ".join(op.upper().split())
        if unit and isinstance(v, dt.datetime) and unit in UNITS:
            n = evaluate(amount, params)
            if isinstance(n, int) and not isinstance(n, bool):
                v = v + (n * UNITS[unit] if sign == "+" else -n * UNITS[unit])
        if op == "IN":
            values = [x for x in v if x is not None] if isinstance(v, list) else []
        elif op == "HAS":
            values = [[v]]
        else:
            values = _around(v)
        before, after = text[:m.start()], text[m.end():]
        plain = not (unit or re.search(r"(?:[-+*/%^]|\bNOT\b[\s(]*)\s*$", before, flags=re.I)
                     or re.match(r"\s*[-+*/%^]", after))
        out.append(Comparison(var, prop, op, term, values, plain))
    return out


def boundary_values(text: str, params: dict) -> dict[tuple[str, str], list]:
    """(variable, property) -> values that sit exactly on a comparison in the query text, e.g.
    `m.creationDate < $date + duration({days: 1})` gives date + 1 day (and 1 ms either side)."""
    out: dict[tuple[str, str], list] = {}
    for c in comparisons(text, params):
        out.setdefault((c.var, c.prop), []).extend(c.values)
    return out


def equalities(text: str, params: dict) -> dict[tuple[str, str], str]:
    """(variable, property) -> expression, for `var.prop = expression` when the text gives only one."""
    found: dict[tuple[str, str], set] = {}
    for c in comparisons(text, params):
        if c.op == "=" and c.plain:
            found.setdefault((c.var, c.prop), set()).add(c.term)
    return {k: terms.pop() for k, terms in found.items() if len(terms) == 1}


def map_entries(text: str | None) -> dict[str, str]:
    """property -> raw expression text, for the `{...}` of a node or relationship pattern."""
    return {k: v.strip() for k, v in re.findall(r"([A-Za-z_][A-Za-z0-9_]*)\s*:\s*([^,}]+)", (text or "")[1:-1])}


def wanted_values(text: str, params: dict) -> dict[str, list]:
    """property -> values that the query compares it with, whatever the variable (pattern maps included)."""
    out: dict[str, list] = {}
    for c in comparisons(text, params):
        out.setdefault(c.prop, []).extend(c.values)
    for block in re.findall(r"\{[^{}]*\}", strip_comments(text)):
        for prop, term in map_entries(block).items():
            v = evaluate(term, params)
            if v is not None:
                out.setdefault(prop, []).append(v)
    return out

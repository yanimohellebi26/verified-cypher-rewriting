"""D6: counterexamples proposed by an LLM and confirmed by execution.

The model receives the declared schema, both queries and one parameter binding, and returns a small graph (JSON) on
which it expects the two queries to return different results. The graph is validated against the schema, loaded into a
scratch database, both queries are executed, and the proposal counts only if execution confirms a difference. The
execution outcome is fed back for the next attempt.
"""
from __future__ import annotations

import datetime as dt
import http.client
import json
import math
import os
import pathlib
import re
import subprocess
import time
import urllib.error
import urllib.request

from .schema import ACTIVE as S
from .graphs import Graph, load

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROJECT = os.environ.get("CYPHERTUNE_GCP_PROJECT", "")
GCLOUD = os.environ.get("CYPHERTUNE_GCLOUD", "gcloud")
MODELS = {
    "gemini-3.8-flash": ("gemini", "global", "gemini-3.8-flash"),
    "gpt-oss-120b": ("openai", "us-central1", "openai/gpt-oss-120b-maas"),
    "deepseek-v4.1-flash": ("openai", "global", "deepseek-ai/deepseek-v4.1-flash-maas"),
}
# JSON Lines file that receives one line per call (model, tokens, seconds); no log by default
LOG = os.environ.get("CYPHERTUNE_LLM_LOG", "")
# longest wait for one answer. In the pilots 99 of the 172 Gemini calls took more than 120 s and the longest took 514 s
# (pilot/llm_calls.jsonl)
CALL_SECONDS = float(os.environ.get("CYPHERTUNE_LLM_TIMEOUT", "600"))
# Gemini 3 models ignore a thinking token budget and count thinking against the output limit: set a thinking level and a
# large output limit so that the answer is never cut
THINKING_LEVEL = os.environ.get("CYPHERTUNE_THINKING_LEVEL", "medium")
_token = {"value": None, "t": 0.0}


class LLMUnavailable(RuntimeError):
    """The language model cannot be reached, or gave no answer. The message is meant for the user."""


def token(force: bool = False) -> str:
    if not PROJECT:
        raise LLMUnavailable("set CYPHERTUNE_GCP_PROJECT to your Google Cloud project")
    if force or time.time() - _token["t"] > 1500 or not _token["value"]:
        try:
            out = subprocess.run([GCLOUD, "auth", "print-access-token"], capture_output=True, text=True, shell=False, timeout=60)
        except subprocess.TimeoutExpired:
            raise LLMUnavailable("gcloud did not return an access token within 60 s") from None
        except OSError as e:
            raise LLMUnavailable(f"cannot run {GCLOUD} ({e.strerror}): set CYPHERTUNE_GCLOUD to the path of gcloud") from None
        tok = out.stdout.strip().splitlines()[-1] if out.stdout.strip() else ""
        if not tok.startswith("ya29."):
            raise LLMUnavailable("gcloud did not return an access token: "
                                 f"{(out.stderr or 'run `gcloud auth login`').strip()[:300]}")
        _token["value"], _token["t"] = tok, time.time()
    return _token["value"]


def ready(models) -> None:
    """Raise LLMUnavailable now rather than after the first queries have run."""
    for m in models:
        if m not in MODELS:
            raise LLMUnavailable(f"unknown model {m!r}; known models: {', '.join(MODELS)}")
    token()


def _post(url: str, body: dict, deadline: float | None = None) -> dict:
    """One answer, retries included, within CALL_SECONDS and before `deadline` (time.monotonic)."""
    data = json.dumps(body).encode()
    end = min(time.monotonic() + CALL_SECONDS, deadline or math.inf)
    last, refresh = "no answer in time", False
    for attempt in range(5):
        if time.monotonic() >= end:
            break
        req = urllib.request.Request(url, data=data, method="POST", headers={
            "Authorization": f"Bearer {token(force=refresh)}",
            "x-goog-user-project": PROJECT, "Content-Type": "application/json", "User-Agent": "cyphertune-research/0.1"})
        refresh = False
        try:
            with urllib.request.urlopen(req, timeout=max(1.0, end - time.monotonic())) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}: {e.read().decode(errors='replace')[:500]}"
            if e.code not in (401, 429, 500, 502, 503):
                break
            refresh = e.code == 401
            wait = 5 if refresh else 15 * (attempt + 1)
        except (OSError, http.client.HTTPException, ValueError) as e:     # network, timeout, answer that is not JSON
            last = f"{type(e).__name__}: {e}"
            wait = 10
        if time.monotonic() + wait >= end:
            break
        time.sleep(wait)
    raise LLMUnavailable(last)


def chat(model: str, messages: list[dict], max_tokens: int = 16384, json_mode: bool = False,
         deadline: float | None = None) -> tuple[str, dict]:
    kind, loc, name = MODELS[model]
    host = "aiplatform.googleapis.com" if loc == "global" else f"{loc}-aiplatform.googleapis.com"
    t0 = time.time()
    if kind == "gemini":
        contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                    for m in messages if m["role"] != "system"]
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        body = {"contents": contents, "generationConfig": {"maxOutputTokens": 65536, "temperature": 1.0,
                                                            "thinkingConfig": {"thinkingLevel": THINKING_LEVEL}}}
        # json_mode is ignored: with responseMimeType=application/json, Gemini 3.8 Flash sometimes writes until the
        # output limit (65k tokens, 8 minutes) on counterexample prompts
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        r = _post(f"https://{host}/v1/projects/{PROJECT}/locations/{loc}/publishers/google/models/{name}:generateContent", body, deadline)
        answer = (r.get("candidates") or [{}])[0]
        finish = answer.get("finishReason")
        text = "".join(p.get("text", "") for p in (answer.get("content") or {}).get("parts") or [])
        finish = finish or (r.get("promptFeedback") or {}).get("blockReason")
        u = r.get("usageMetadata", {})
        usage = {"in": u.get("promptTokenCount"), "out": u.get("candidatesTokenCount"), "thoughts": u.get("thoughtsTokenCount"),
                 "version": r.get("modelVersion"), "truncated": finish == "MAX_TOKENS"}
    else:
        r = _post(f"https://{host}/v1/projects/{PROJECT}/locations/{loc}/endpoints/openapi/chat/completions",
                  {"model": name, "messages": messages, "max_tokens": max_tokens, "temperature": 1.0}, deadline)
        # no response_format here: the JSON mode of gpt-oss on Vertex AI returns malformed text
        answer = (r.get("choices") or [{}])[0]
        finish = answer.get("finish_reason")
        text = (answer.get("message") or {}).get("content") or ""
        u = r.get("usage", {})
        usage = {"in": u.get("prompt_tokens"), "out": u.get("completion_tokens"), "version": r.get("model"),
                 "truncated": finish == "length"}
    usage["seconds"] = round(time.time() - t0, 1)
    if LOG:
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"t": dt.datetime.now().isoformat(timespec="seconds"), "model": model, **usage}) + "\n")
    if not text and finish not in ("STOP", "stop", "MAX_TOKENS", "length"):       # blocked, filtered, empty response
        raise LLMUnavailable(f"{model} returned no text (finish reason: {finish or 'none given'})")
    return text, usage


# ---------------------------------------------------------------------------
SYSTEM = """You are an expert in Cypher (Neo4j 5) semantics. You look for counterexamples to query equivalence.
Given two Cypher queries over the schema below and a parameter binding, construct a SMALL graph (usually under 25 nodes)
that conforms to the schema and on which the two queries return different results (different rows, different values,
different multiplicities, or a different order of rows that the ORDER BY of the first query fully determines).
Think about Cypher semantics: relationship uniqueness inside one MATCH pattern, bag versus set semantics, OPTIONAL MATCH
and nulls, relationship direction, range boundaries (< versus <=), nodes with several relationships of the same type,
parallel relationships, variable-length paths and their bounds, labels (Post versus Comment), grouping keys, ties.

Schema:
{schema}

Answer with one JSON object only, no prose around it:
{{"reason": "<one sentence: why the results differ>",
  "params": {{<the parameter binding, same keys; you may change the values>}},
  "nodes": [{{"id": "n1", "label": "Person", "props": {{"id": 1, "creationDate": "2011-06-01T00:00:00Z"}}}}, ...],
  "rels": [{{"type": "KNOWS", "from": "n1", "to": "n2", "props": {{"creationDate": "2011-06-01T00:00:00Z"}}}}, ...]}}
Rules: "label" is one of {kinds}{extra_note}. Relationships go in their stored direction.
Datetimes are ISO strings with Z; dates are YYYY-MM-DD."""

USER = """Query A:
```cypher
{a}
```

Query B:
```cypher
{b}
```

Parameter binding (JSON; datetimes in ISO format): {params}

Construct a graph on which A and B return different results."""


def system_prompt() -> str:
    extras = sorted(S.label_groups)
    note = f" (the labels {', '.join(extras)} are added automatically)" if extras else ""
    return SYSTEM.format(schema=S.text, kinds=", ".join(S.NODE_KINDS), extra_note=note)


def _json_block(text: str) -> dict:
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, flags=re.S)
    s = m.group(1) if m else text[text.find("{"): text.rfind("}") + 1]
    return json.loads(s, strict=False)          # strict=False: raw newlines inside strings are accepted


def _to_dt(v):
    if isinstance(v, str):
        try:
            if re.fullmatch(r"\d{4}-\d\d-\d\d", v):
                return dt.datetime.strptime(v, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc)
            return dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _conv(v, ptype):
    if ptype == S.DT:
        return _to_dt(v)
    if ptype == S.DATE:
        d = _to_dt(v)
        return d.date() if d else None
    if ptype == S.INT:
        return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    if ptype == S.STRLIST:
        return [str(x) for x in v] if isinstance(v, list) else None
    if ptype == S.FLOAT:
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    if ptype == S.BOOL:
        return v if isinstance(v, bool) else None
    return str(v) if v is not None else None


def to_graph(obj: dict) -> tuple[Graph, list[str]]:
    """Schema-validated graph from the model's JSON; returns the graph and the list of dropped items."""
    g, keys, notes, ids = Graph(), {}, [], set()
    for n in obj.get("nodes", []):
        kind = S.kind_of_label(str(n.get("label")))
        if kind is None:
            notes.append(f"node {n.get('id')}: unknown label {kind}")
            continue
        types = S.NODE_KINDS[kind][1]
        props = {}
        for p, v in (n.get("props") or {}).items():
            if p in types:
                cv = _conv(v, types[p])
                if cv is not None:
                    props[p] = cv
            else:
                notes.append(f"node {n.get('id')}: property {p} not in the schema of {kind}")
        if "id" in types and ("id" not in props or props["id"] in ids):
            props["id"] = 900_000 + len(g.nodes) if types["id"] == S.INT else f"id{900_000 + len(g.nodes)}"
        if "id" in props:
            ids.add(props["id"])
        keys[str(n.get("id"))] = len(g.nodes)
        g.nodes.append({"k": len(g.nodes), "kind": kind, "props": props})
    for r in obj.get("rels", []):
        a, b = keys.get(str(r.get("from"))), keys.get(str(r.get("to")))
        if a is None or b is None:
            notes.append(f"relationship {r}: unknown endpoint")
            continue
        ka, kb = g.nodes[a]["kind"], g.nodes[b]["kind"]
        ok = [rk for rk in S.REL_KINDS if rk[0] == r.get("type") and ka in rk[1] and kb in rk[2]]
        if not ok:
            notes.append(f"relationship ({ka})-[:{r.get('type')}]->({kb}) is not allowed by the schema")
            continue
        props = {p: _conv(v, ok[0][3][p]) for p, v in (r.get("props") or {}).items() if p in ok[0][3]}
        g.rels.append({"type": r["type"], "src": a, "dst": b, "props": {k: v for k, v in props.items() if v is not None}})
    return g, notes


def _cast_params(proposed: dict, binding: dict) -> dict:
    """`binding` with the values proposed by the model, converted to the types of `binding`."""
    return {k: _cast(proposed[k], ref) if k in (proposed or {}) else ref for k, ref in binding.items()}


def _cast(v, ref):
    """`v` with the type of `ref`; `ref` itself when `v` cannot have it."""
    if isinstance(ref, dt.date):                # a datetime is a date
        d = _to_dt(v)
        return ref if d is None else d if isinstance(ref, dt.datetime) else d.date()
    if isinstance(ref, (int, float)) and not isinstance(ref, bool):
        return type(ref)(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else ref
    if isinstance(ref, list) and isinstance(v, list):
        return [_cast(x, ref[0]) for x in v] if ref else v
    return v if isinstance(ref, str) and isinstance(v, str) else ref


def jsonable(params: dict) -> str:
    """The binding as JSON, with datetimes and dates in ISO format."""
    return json.dumps(params, default=lambda v: v.isoformat().replace("+00:00", "Z") if isinstance(v, dt.date) else str(v))


def _rows_preview(rows, n=5) -> str:
    return json.dumps([list(r) for r in rows[:n]], default=str)[:600]


def search(session, model: str, base: str, rw: str, binding: dict, run_pair, attempts: int = 5,
           deadline: float | None = None) -> dict:
    """`attempts` in the result counts the answers received; `compared` those on which both queries ran."""
    messages = [{"role": "system", "content": system_prompt()},
                {"role": "user", "content": USER.format(a=base, b=rw, params=jsonable(binding))}]
    log = []
    i, retries = 0, 0
    while i < attempts:
        try:
            text, usage = chat(model, messages, json_mode=True, deadline=deadline)
        except Exception as e:
            log.append({"attempt": i, "error": str(e)[:300]})
            break
        entry = {"attempt": i, **{k: usage.get(k) for k in ("in", "out", "thoughts", "seconds", "truncated")}}
        # an answer cut at the output limit (the model kept thinking) is not a proposal: ask again, up to 3 times
        if usage.get("truncated") and retries < 3:
            retries += 1
            entry["retry"] = "truncated"
            log.append(entry)
            continue
        i += 1
        try:
            obj = _json_block(text)
            g, notes = to_graph(obj)
            params = _cast_params(obj.get("params"), binding)
        except Exception as e:
            entry["parse_error"] = str(e)[:200]
            log.append(entry)
            messages += [{"role": "assistant", "content": text[:4000]},
                         {"role": "user", "content": f"Your answer could not be parsed as the requested JSON ({e}). "
                                                     "Answer with the JSON object only."}]
            continue
        entry.update({"graph": g.size(), "dropped": len(notes), "reason": str(obj.get("reason", ""))[:300]})
        try:
            load(session, g)
            rec = run_pair(session, base, rw, params, 20)
        except Exception as e:
            rec = {"differ": None, "error": str(e)[:200]}
        entry.update({"differ": rec.get("differ"), "verdict": rec.get("verdict"), "error": rec.get("error")})
        log.append(entry)
        if rec.get("differ"):
            return {"found": True, "attempts": i, "compared": _compared(log), "log": log,
                    "graph": {"nodes": [[n["kind"], {k: str(v) for k, v in n["props"].items()}] for n in g.nodes],
                              "rels": [[r["type"], r["src"], r["dst"]] for r in g.rels]},
                    "params": jsonable(params), "_graph": g, "_params": params}
        if rec.get("error") or rec.get("differ") is None:
            fb = f"Executing the queries on your graph failed: {rec.get('error')}."
        else:
            res_a = session.run(base, params).values()
            fb = (f"Both queries returned the same result on your graph ({rec.get('base_rows')} rows; first rows of A: "
                  f"{_rows_preview(res_a)}).")
        if notes:
            fb += " Items dropped because they do not conform to the schema: " + "; ".join(notes[:8]) + "."
        messages += [{"role": "assistant", "content": text[:4000]},
                     {"role": "user", "content": fb + " Construct a different graph (and parameters if useful) on which "
                                                      "the results differ. Answer with the JSON object only."}]
    return {"found": False, "attempts": i, "compared": _compared(log), "log": log}


def _compared(log: list[dict]) -> int:
    return sum(e.get("differ") is not None for e in log)


def run_cases(a, cases, scratch_uri, run_pair, write, witness_graph):
    import sys
    from neo4j import GraphDatabase
    sys.path.insert(0, str(ROOT / "pilot"))
    import harness as h
    drv = GraphDatabase.driver(scratch_uri, auth=None)
    models = a.models.split(",")
    with drv.session() as s:
        for c, base, rw in cases:
            binding = h.load_params(c["base"][1], 1)[0]
            for model in models:
                t0 = time.time()
                res = search(s, model, base, rw, binding, run_pair, a.attempts)
                write({"stage": "d6", "id": c["id"], "model": model, "budget": a.attempts, "found": int(res["found"]),
                       "first": {"iter": res["attempts"] - 1} if res["found"] else None, "seconds": round(time.time() - t0, 1),
                       "detail": res})
                print(f"{c['id']} {c['hazard']:<4} d6 {model}: {'FOUND' if res['found'] else 'not found'} after "
                      f"{res['attempts']} attempt(s); " + " | ".join(
                          f"{e.get('graph', '')} differ={e.get('differ')} {e.get('parse_error', '') or e.get('error', '') or ''}"[:90]
                          for e in res["log"]), flush=True)
    drv.close()

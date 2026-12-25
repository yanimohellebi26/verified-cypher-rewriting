"""Calls to the language model, with the network replaced by prepared answers."""
import datetime as dt
import io
import json
import urllib.error

import pytest

from verifier import llm_cex

ASK = [{"role": "user", "content": "?"}]


@pytest.fixture
def network(monkeypatch):
    """network(answer, …): each call gets the next answer (a dict or an exception), then the last one again."""
    monkeypatch.setattr(llm_cex, "PROJECT", "a-project")
    monkeypatch.setattr(llm_cex, "token", lambda force=False: "t")
    monkeypatch.setattr(llm_cex.time, "sleep", lambda s: None)
    calls = []

    def prepare(*answers):
        def urlopen(req, timeout):
            calls.append(timeout)
            a = answers[min(len(calls), len(answers)) - 1]
            if isinstance(a, Exception):
                raise a
            return io.BytesIO(json.dumps(a).encode())
        monkeypatch.setattr(llm_cex.urllib.request, "urlopen", urlopen)
        return calls
    return prepare


def gemini(text, finish="STOP"):
    return {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": finish}]}


def test_answer_leaves_no_file_by_default(network, tmp_path, monkeypatch):
    network(gemini("ok"))
    assert llm_cex.LOG == ""
    assert llm_cex.chat("gemini-3.8-flash", ASK)[0] == "ok"
    monkeypatch.setattr(llm_cex, "LOG", str(tmp_path / "calls.jsonl"))
    llm_cex.chat("gemini-3.8-flash", ASK)
    assert json.loads((tmp_path / "calls.jsonl").read_text())["model"] == "gemini-3.8-flash"


@pytest.mark.parametrize("model, answer, why", [
    ("gemini-3.8-flash", {"candidates": [{"finishReason": "SAFETY"}]}, "SAFETY"),
    ("gemini-3.8-flash", {"promptFeedback": {"blockReason": "OTHER"}}, "OTHER"),
    ("gpt-oss-120b", {"choices": []}, "none given"),
])
def test_blocked_answer(network, model, answer, why):
    network(answer)
    with pytest.raises(llm_cex.LLMUnavailable, match=why):
        llm_cex.chat(model, ASK)


def test_answer_without_text_cut_at_the_limit_is_truncated(network):
    network({"candidates": [{"finishReason": "MAX_TOKENS"}]})
    assert llm_cex.chat("gemini-3.8-flash", ASK)[1]["truncated"]


def test_retry_after_a_busy_server(network):
    calls = network(urllib.error.HTTPError("u", 503, "busy", {}, io.BytesIO(b"busy")), gemini("ok"))
    assert llm_cex.chat("gemini-3.8-flash", ASK)[0] == "ok"
    assert len(calls) == 2


def test_refusal_is_not_retried(network):
    calls = network(urllib.error.HTTPError("u", 403, "no", {}, io.BytesIO(b"denied")))
    with pytest.raises(llm_cex.LLMUnavailable, match="HTTP 403: denied"):
        llm_cex.chat("gemini-3.8-flash", ASK)
    assert len(calls) == 1


def test_waiting_is_bounded(network, monkeypatch):
    monkeypatch.setattr(llm_cex, "CALL_SECONDS", 5)
    calls = network(TimeoutError("timed out"))
    with pytest.raises(llm_cex.LLMUnavailable, match="timed out"):
        llm_cex.chat("gemini-3.8-flash", ASK)
    assert len(calls) == 1 and calls[0] <= 5


def test_ready_explains_what_is_missing(monkeypatch):
    monkeypatch.setattr(llm_cex, "PROJECT", "")
    with pytest.raises(llm_cex.LLMUnavailable, match="unknown model 'nope'"):
        llm_cex.ready(["nope"])
    with pytest.raises(llm_cex.LLMUnavailable, match="CYPHERTUNE_GCP_PROJECT"):
        llm_cex.ready(["gemini-3.8-flash"])
    monkeypatch.setattr(llm_cex, "PROJECT", "a-project")
    monkeypatch.setattr(llm_cex, "GCLOUD", "/no/such/gcloud")
    monkeypatch.setattr(llm_cex, "_token", {"value": None, "t": 0.0})
    with pytest.raises(llm_cex.LLMUnavailable, match="CYPHERTUNE_GCLOUD"):
        llm_cex.ready(["gemini-3.8-flash"])


def test_dates_go_to_the_model_and_come_back():
    day, noon = dt.date(2000, 1, 1), dt.datetime(2000, 1, 1, 12, tzinfo=dt.timezone.utc)
    binding = {"d": day, "t": noon, "ds": [day], "n": 1, "f": 1.5, "b": True, "s": "a"}
    text = llm_cex.jsonable(binding)
    assert json.loads(text) == {"d": "2000-01-01", "t": "2000-01-01T12:00:00Z", "ds": ["2000-01-01"], "n": 1, "f": 1.5,
                                "b": True, "s": "a"}
    assert llm_cex._cast_params(json.loads(text), binding) == binding
    changed = llm_cex._cast_params({"d": "2001-02-03", "n": "x", "f": 2, "other": 1}, binding)
    assert changed == {**binding, "d": dt.date(2001, 2, 3), "f": 2.0}

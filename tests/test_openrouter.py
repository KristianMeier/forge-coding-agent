"""The OpenRouter adapter, the .env loader and billed cost (no network, no key)."""

from __future__ import annotations

import json

import httpx
import openai
import pytest

from forge import env
from forge.agent.context import default_budget
from forge.bench.report import cost
from forge.bench.runner import Record
from forge.cli import _dir_name, main
from forge.providers import ProviderError, make_provider
from forge.providers.base import Message, TextBlock, ToolResultBlock, ToolSpec, Usage
from forge.providers.openrouter import OpenRouterProvider, merge_reasoning

TOOLS = [ToolSpec("read_file", "read", {"type": "object", "properties": {"path": {"type": "string"}}})]
USER = [Message("user", [TextBlock("hi")])]


def event(delta: dict | None = None, finish=None, **top) -> dict:
    return {"id": "gen-1", "object": "chat.completion.chunk", "created": 0, "model": "m",
            "choices": [{"index": 0, "delta": delta or {}, "finish_reason": finish}], **top}


def provider(events: list[dict] | httpx.Response, model="anthropic/claude-haiku-5.5", **kw):
    """The real SDK against a fake HTTP server, so parsing of OpenRouter's extra fields is tested too."""
    sent: list[dict] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        if isinstance(events, httpx.Response):
            return events
        body = ": OPENROUTER PROCESSING\n\n" + "".join(f"data: {json.dumps(e)}\n\n" for e in events)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body + "data: [DONE]\n\n")

    client = openai.OpenAI(base_url="https://openrouter.test/api/v1", api_key="test", max_retries=0,
                           http_client=httpx.Client(transport=httpx.MockTransport(handle)))
    return OpenRouterProvider(model, client=client, **kw), sent


USAGE = {"prompt_tokens": 1000, "completion_tokens": 50, "total_tokens": 1050, "cost": 0.00042,
         "prompt_tokens_details": {"cached_tokens": 700, "cache_write_tokens": 200}}
TOOL_TURN = [
    event({"role": "assistant", "content": "",
           "reasoning_details": [{"type": "reasoning.text", "text": "Read ", "index": 0, "format": "x"}]}),
    event({"reasoning_details": [{"type": "reasoning.text", "text": "it.", "index": 0}]}),
    event({"reasoning_details": [{"type": "reasoning.text", "signature": "sig", "index": 0}]}),
    event({"tool_calls": [{"index": 0, "id": "c1", "type": "function",
                           "function": {"name": "read_file", "arguments": '{"path": "a.py"}'}}]}),
    event({}, finish="tool_calls"),
    event({"role": "assistant", "content": ""}, finish="tool_calls", usage=USAGE),
]


def test_request_has_routing_reasoning_and_cache_fields():
    p, sent = provider(TOOL_TURN, effort="low")
    p.complete("SYS", USER, TOOLS)
    p.complete("SYS", USER, TOOLS)
    body = sent[0]
    assert body["reasoning"] == {"effort": "low"}
    assert body["provider"] == {"data_collection": "deny", "require_parameters": True}
    assert body["cache_control"] == {"type": "ephemeral"}
    assert body["session_id"] == sent[1]["session_id"]  # same host, warm cache


def test_only_claude_gets_cache_control_and_hosts_can_be_allowed():
    p, sent = provider(TOOL_TURN, model="z-ai/glm-5.3-flash", data_collection="allow")
    p.complete("SYS", USER, TOOLS)
    assert "cache_control" not in sent[0]
    assert sent[0]["provider"]["data_collection"] == "allow"


def test_usage_splits_the_cache_and_keeps_the_billed_cost():
    p, _ = provider(TOOL_TURN)
    u = p.complete("SYS", USER, TOOLS).usage
    assert (u.input_tokens, u.cache_read_input_tokens, u.cache_creation_input_tokens) == (100, 700, 200)
    assert u.output_tokens == 50 and u.cost == 0.00042


def test_reasoning_is_sent_back_unchanged_after_a_tool_call():
    p, sent = provider(TOOL_TURN)
    turn = p.complete("SYS", USER, TOOLS)
    assert turn.stop_reason == "tool_use"
    p.complete("SYS", [*USER, turn.message, Message("user", [ToolResultBlock("c1", "x = 1")])], TOOLS)
    assistant = sent[1]["messages"][2]
    assert assistant["reasoning_details"] == [
        {"type": "reasoning.text", "text": "Read it.", "index": 0, "format": "x", "signature": "sig"}]
    assert assistant["tool_calls"][0]["id"] == "c1"
    json.dumps(turn.message.raw)  # the session store saves it


def test_reasoning_from_another_provider_is_not_sent():
    p, sent = provider(TOOL_TURN)
    foreign = Message("assistant", [TextBlock("ok")], raw=[{"type": "thinking"}], raw_provider="anthropic")
    p.complete("SYS", [*USER, foreign, *USER], TOOLS)
    assert sent[0]["messages"][2] == {"role": "assistant", "content": "ok"}


def test_merge_keeps_separate_and_encrypted_blocks_apart():
    parts = [{"type": "reasoning.summary", "summary": "a", "index": 0},
             {"type": "reasoning.summary", "summary": "b", "index": 0},
             {"type": "reasoning.encrypted", "data": "X", "index": 0},
             {"type": "reasoning.encrypted", "data": "Y", "index": 1},
             {"type": "reasoning.summary", "summary": "c", "index": 2}]
    assert [b.get("summary") or b["data"] for b in merge_reasoning(parts)] == ["ab", "X", "Y", "c"]


def test_an_error_in_the_middle_of_the_stream_is_reported():
    p, _ = provider([event({"content": "Hel"}),
                     event({"content": ""}, finish="error", error={"code": 502, "message": "host went away"})])
    with pytest.raises(ProviderError, match="host went away"):
        p.complete("SYS", USER, TOOLS)


@pytest.mark.parametrize("status,hint", [(401, "OPENROUTER_API_KEY"), (402, "spending limit"), (404, "data rules"),
                                         (429, "low limit")])
def test_http_errors_say_what_to_do(status, hint):
    p, _ = provider(httpx.Response(status, json={"error": {"code": status, "message": "no"}}))
    with pytest.raises(ProviderError, match=hint):
        p.complete("SYS", USER, TOOLS)


def test_missing_key_gives_a_short_message(capsys):
    with pytest.raises(ValueError, match=r"\.env"):
        make_provider("openrouter")
    with pytest.raises(SystemExit):
        main(["bench", "run", "--provider", "openrouter", "--sandbox", "none", "--yes"])
    assert "no OpenRouter key" in capsys.readouterr().err


def test_claude_through_openrouter_keeps_its_budget():
    assert default_budget("anthropic/claude-haiku-5.5") == default_budget("claude-haiku-5-5") == 100_000
    assert default_budget("z-ai/glm-5.3-flash") == 128_000


def test_usage_adds_up_cost_only_when_known():
    total = Usage()
    total += Usage(input_tokens=1)
    assert total.cost is None
    total += Usage(cost=0.1)
    total += Usage(cost=0.2)
    assert total.cost == pytest.approx(0.3)


def test_report_uses_the_billed_cost():
    r = Record(label="x", solver="agent", task="t", category="c", attempt=1, resolved=True, status="done",
               model="claude-haiku-5-5", input_tokens=1_000_000, cost_usd=0.07)
    assert cost(r) == 0.07


def test_model_ids_become_valid_folder_names():
    assert _dir_name("meta/muse-ember-1.1:free-medium") == "meta_muse-ember-1.1_free-medium"


# -- .env -------------------------------------------------------------------------
def test_env_file_is_read_but_never_overrides(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text('# note\nexport OPENROUTER_API_KEY="from-file"\nOPENAI_API_KEY=\nOPENAI_BASE_URL=http://file\n'
                 "PATH=/evil\n", encoding="utf-8")
    monkeypatch.setattr(env, "env_files", lambda: [tmp_path / "missing", f])
    monkeypatch.setenv("OPENROUTER_API_KEY", "")  # registered, so the test cleans up after itself
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://already-set")
    monkeypatch.setenv("PATH", "unchanged")
    env.load_env()
    import os

    assert os.environ["OPENROUTER_API_KEY"] == "from-file"
    assert os.environ["OPENAI_API_KEY"] == ""
    assert os.environ["OPENAI_BASE_URL"] == "http://already-set"
    assert os.environ["PATH"] == "unchanged"


def test_the_repository_being_worked_on_is_not_a_source(tmp_path, monkeypatch):
    monkeypatch.undo()  # the real env_files, not the one from conftest
    monkeypatch.chdir(tmp_path)
    assert all(tmp_path not in p.parents for p in env.env_files())

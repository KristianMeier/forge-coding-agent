"""Provider adapters against stub SDK clients (no network)."""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest
from anthropic.types.beta import BetaMessage
from openai.types.chat import ChatCompletionChunk

from forge.providers.anthropic import FALLBACK_BETA, AnthropicProvider
from forge.providers.base import Message, TextBlock, ToolResultBlock, ToolSpec, ToolUseBlock
from forge.providers.openai_compat import OpenAICompatProvider

TOOLS = [ToolSpec("read_file", "read", {"type": "object", "properties": {"path": {"type": "string"}}})]


# -- Anthropic ----------------------------------------------------------------
class StubStream:
    def __init__(self, events, final):
        self.events, self.final = events, final

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        return iter(self.events)

    def get_final_message(self):
        return self.final


class StubAnthropic:
    def __init__(self, final, events=()):
        self.calls = []
        outer = self

        class _Messages:
            def stream(self, **kwargs):
                outer.calls.append(kwargs)
                return StubStream(list(events), final)

        self.beta = SimpleNamespace(messages=_Messages())


FINAL = BetaMessage.model_validate({
    "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
    "content": [
        {"type": "thinking", "thinking": "", "signature": "sig-abc"},
        {"type": "text", "text": "Let me look."},
        {"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {"path": "a.py"}},
    ],
    "stop_reason": "tool_use", "stop_sequence": None,
    "usage": {"input_tokens": 5, "output_tokens": 7, "cache_read_input_tokens": 100},
})


def test_anthropic_request_shape_and_turn():
    client = StubAnthropic(FINAL, events=[SimpleNamespace(type="text", text="Let me look.")])
    p = AnthropicProvider(client=client, effort="medium")
    seen = []
    turn = p.complete("SYS", [Message("user", [TextBlock("hi")])], TOOLS, on_event=seen.append)

    kw = client.calls[0]
    assert kw["model"] == "claude-sonnet-5-5"
    assert kw["system"] == "SYS"
    assert kw["tools"][0]["eager_input_streaming"] is True
    assert kw["output_config"] == {"effort": "medium"}
    assert kw["fallbacks"] == "default" and kw["betas"] == [FALLBACK_BETA]
    assert kw["cache_control"] == {"type": "ephemeral"}
    assert "tool_choice" not in kw  # forced tool choice is rejected on Sonnet 5.5

    assert turn.stop_reason == "tool_use"
    assert turn.message.text == "Let me look."
    assert turn.message.tool_uses[0].input == {"path": "a.py"}
    assert turn.usage.cache_read_input_tokens == 100
    assert seen[0].text == "Let me look."


def test_anthropic_replays_raw_assistant_content_unchanged():
    client = StubAnthropic(FINAL)
    p = AnthropicProvider(client=client)
    turn = p.complete("SYS", [Message("user", [TextBlock("hi")])], TOOLS)
    history = [
        Message("user", [TextBlock("hi")]),
        turn.message,
        Message("user", [ToolResultBlock("toolu_1", "contents", False)]),
    ]
    p.complete("SYS", history, TOOLS)
    wire = client.calls[1]["messages"]
    # The thinking block (with its signature) goes back exactly as received.
    assert wire[1]["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig-abc"}
    assert wire[2]["content"][0] == {"type": "tool_result", "tool_use_id": "toolu_1", "content": "contents",
                                     "is_error": False}


def test_anthropic_converts_foreign_assistant_messages():
    p = AnthropicProvider(client=StubAnthropic(FINAL))
    wire = p._to_wire([Message("assistant", [TextBlock("x"), ToolUseBlock("t1", "read_file", {"path": "a"})])])
    assert wire[0]["content"] == [
        {"type": "text", "text": "x"},
        {"type": "tool_use", "id": "t1", "name": "read_file", "input": {"path": "a"}},
    ]


def test_anthropic_options_can_be_turned_off():
    client = StubAnthropic(FINAL)
    AnthropicProvider(client=client, effort=None, fallbacks=False).complete("S", [Message("user", [TextBlock("x")])], [])
    assert "output_config" not in client.calls[0] and "fallbacks" not in client.calls[0]


# -- OpenAI-compatible -----------------------------------------------------------
def chunk(delta: dict, finish=None, usage=None) -> ChatCompletionChunk:
    return ChatCompletionChunk.model_validate({
        "id": "c1", "object": "chat.completion.chunk", "created": 0, "model": "m",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        "usage": usage,
    })


class StubOpenAI:
    def __init__(self, chunks):
        self.calls = []
        outer = self

        class _Completions:
            def create(self, **kwargs):
                outer.calls.append(kwargs)
                return iter(chunks)

        self.chat = SimpleNamespace(completions=_Completions())


def test_openai_streams_text_and_tool_calls():
    chunks = [
        chunk({"role": "assistant", "content": "Reading"}),
        chunk({"tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                               "function": {"name": "read_file", "arguments": '{"pa'}}]}),
        chunk({"tool_calls": [{"index": 0, "function": {"arguments": 'th": "a.py"}'}}]}),
        chunk({}, finish="tool_calls", usage={"prompt_tokens": 11, "completion_tokens": 4, "total_tokens": 15}),
    ]
    client = StubOpenAI(chunks)
    p = OpenAICompatProvider(model="qwen3-coder", client=client)
    turn = p.complete("SYS", [Message("user", [TextBlock("hi")])], TOOLS)
    assert turn.stop_reason == "tool_use"
    assert turn.message.text == "Reading"
    assert turn.message.tool_uses[0].id == "call_1"
    assert turn.message.tool_uses[0].input == {"path": "a.py"}
    assert turn.usage.input_tokens == 11
    kw = client.calls[0]
    assert kw["messages"][0] == {"role": "system", "content": "SYS"}
    assert kw["tools"][0]["function"]["name"] == "read_file"


def test_openai_invalid_json_arguments_are_flagged():
    chunks = [
        chunk({"tool_calls": [{"index": 0, "id": "c", "type": "function",
                               "function": {"name": "read_file", "arguments": "{oops"}}]}),
        chunk({}, finish="tool_calls"),
    ]
    turn = OpenAICompatProvider(model="m", client=StubOpenAI(chunks)).complete("S", [], TOOLS)
    assert turn.message.tool_uses[0].input == {"__invalid_json__": "{oops"}


def test_openai_history_conversion():
    p = OpenAICompatProvider(model="m", client=StubOpenAI([]))
    wire = p._to_wire("S", [
        Message("user", [TextBlock("task")]),
        Message("assistant", [TextBlock("ok"), ToolUseBlock("c1", "read_file", {"path": "a"})]),
        Message("user", [ToolResultBlock("c1", "boom", True)]),
    ])
    assert wire[2]["tool_calls"][0]["function"] == {"name": "read_file", "arguments": '{"path": "a"}'}
    assert wire[3] == {"role": "tool", "tool_call_id": "c1", "content": "ERROR: boom"}


# -- live (paid) ------------------------------------------------------------------
@pytest.mark.live
@pytest.mark.skipif(os.environ.get("FORGE_LIVE") != "1", reason="set FORGE_LIVE=1 to call the real API")
def test_live_anthropic_fixes_fixture(repo, ctx):
    from conftest import run_pytest

    from forge.agent import Agent, build_system_prompt
    from forge.tools import default_tools

    agent = Agent(AnthropicProvider(model=os.environ.get("FORGE_MODEL", "claude-sonnet-5-5")), default_tools(),
                  ctx, system=build_system_prompt(repo), max_turns=25)
    result = agent.run("The test suite fails. Find the bug and fix it. Run the tests to confirm.")
    assert result.status == "done", result.error
    assert run_pytest(repo).returncode == 0

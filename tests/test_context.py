"""Phase 3: token counts per message, compaction and file excerpts."""

from __future__ import annotations

from typing import Any

import pytest

from forge.agent import Agent, build_system_prompt
from forge.agent.context import (
    COMPACT_PROMPT,
    ContextManager,
    default_budget,
    estimate_message,
    estimate_tokens,
    excerpt,
    extract_summary,
    fallback_summary,
    prompt_tokens,
)
from forge.providers.base import Message, ProviderError, TextBlock, ToolResultBlock, Usage
from forge.providers.fake import FakeProvider, Step, call, say
from forge.tools import Tool, default_tools
from forge.tools.base import obj_schema
from forge.tools.files import MAX_READ_CHARS


def make_agent(provider, ctx, context=None, tools=None) -> Agent:
    return Agent(provider, tools or default_tools(), ctx, system=build_system_prompt(ctx.root), context=context)


def per_message(n: int, base: int = 1000):
    """A fake prompt size: a fixed overhead plus ``n`` tokens per message."""
    return lambda system, messages: base + n * len(messages)


# -- estimates ------------------------------------------------------------

def test_estimate_tokens_basics():
    assert estimate_tokens("") == 0
    assert estimate_tokens("a" * 35) == 10
    # Non-ASCII text costs more per character, so the estimate must rise.
    assert estimate_tokens("æøå" * 10) > estimate_tokens("abc" * 10)


def test_estimate_message_counts_every_block_kind():
    text = Message("user", [TextBlock("hello world")])
    result = Message("user", [ToolResultBlock("t1", "x" * 3500)])
    assert estimate_message(result) > estimate_message(text)
    assert estimate_message(result) >= 1000


def test_prompt_tokens_includes_cached_parts():
    u = Usage(input_tokens=5, output_tokens=1, cache_read_input_tokens=100, cache_creation_input_tokens=20)
    assert prompt_tokens(u) == 125


def test_default_budgets():
    assert default_budget("claude-sonnet-5-5") == 200_000
    assert default_budget("claude-haiku-5-5") == 100_000  # higher price tier above 100K
    assert default_budget("some-local-model") == 128_000  # unknown window: assume 128K


# -- per-message counts ----------------------------------------------------

def test_every_message_gets_a_count_and_growth_is_measured(ctx):
    fake = FakeProvider([call("list_dir"), call("list_dir"), say("done")], prompt_tokens=per_message(100))
    agent = make_agent(fake, ctx)
    result = agent.run("look around")
    assert result.status == "done"

    counts = agent.message_tokens()
    assert len(counts) == len(agent.messages) == 6
    assert all(tokens > 0 for _, tokens, _ in counts)
    # task (estimate), then two measured pairs (assistant + tool results), then the final answer (estimate)
    assert [measured for _, _, measured in counts] == [False, True, True, True, True, False]
    # each request grew the prompt by exactly 200 tokens; the pair adds up to that
    assert counts[1][1] + counts[2][1] == 200
    assert counts[3][1] + counts[4][1] == 200
    assert agent.context.overhead == 1100 - counts[0][1]
    assert result.peak_context == 1500


def test_counts_stay_estimates_when_provider_reports_no_usage(ctx):
    fake = FakeProvider([call("list_dir"), say("done")], prompt_tokens=lambda s, m: 0)
    agent = make_agent(fake, ctx)
    agent.run("look around")
    assert not any(measured for _, _, measured in agent.message_tokens())
    assert agent.context.peak == 0


# -- compaction -------------------------------------------------------------

def test_history_is_append_only_without_compaction(ctx):
    fake = FakeProvider([call("list_dir"), call("glob", pattern="*.py"), say("done")])
    make_agent(fake, ctx).run("look around")
    for earlier, later in zip(fake.requests, fake.requests[1:]):
        assert later[: len(earlier)] == earlier
        assert all(a is b for a, b in zip(earlier, later))


def test_compacts_when_budget_is_passed(ctx):
    summary_text = "<summary>Listed the repository twice. Nothing changed yet.</summary>"
    fake = FakeProvider(
        [call("list_dir"), call("list_dir"), say(summary_text), say("done")],
        prompt_tokens=per_message(400, base=0),
    )
    cm = ContextManager(budget=2000, compact_at=0.5)  # compacts above 1000 tokens
    agent = make_agent(fake, ctx, context=cm)
    result = agent.run("Explore the repo, then stop")

    assert result.status == "done"
    assert result.compactions == 1
    # request 3 is the summary request: the normal history plus the instruction,
    # appended after the tool results of the last round.
    summary_req = fake.requests[2]
    assert all(a is b for a, b in zip(fake.requests[1], summary_req[:3]))
    last = summary_req[-1].content
    assert isinstance(last[0], ToolResultBlock) and last[-1].text == COMPACT_PROMPT
    # request 4 starts over from one message: the task verbatim plus the summary
    resumed = fake.requests[3]
    assert len(resumed) == 1
    assert resumed[0].text.startswith("Explore the repo, then stop")
    assert "Listed the repository twice." in resumed[0].text
    # the summary call's usage is still billed
    assert result.usage.input_tokens == 400 + 1200 + 2000 + 400


def test_compaction_never_runs_on_first_request(ctx):
    fake = FakeProvider([say("done")], prompt_tokens=per_message(10_000))
    cm = ContextManager(budget=100, compact_at=0.5)
    result = make_agent(fake, ctx, context=cm).run("x" * 5000)
    assert result.status == "done" and result.compactions == 0


def test_compaction_falls_back_when_model_calls_a_tool(ctx):
    fake = FakeProvider(
        [call("list_dir"), call("read_file", path="stats.py"), call("list_dir"), say("done")],
        prompt_tokens=per_message(400, base=0),
    )
    agent = make_agent(fake, ctx, context=ContextManager(budget=2000, compact_at=0.5))
    result = agent.run("task")
    assert result.status == "done" and result.compactions == 1
    assert result.tool_calls == 2  # the tool call in the summary turn was never run
    resumed = fake.requests[3][0].text
    assert "automatic record" in resumed
    assert 'read_file {"path": "stats.py"} -> ok' in resumed


def test_compaction_falls_back_when_summary_request_fails(ctx):
    def boom(messages):
        raise ProviderError("overloaded")

    fake = FakeProvider([call("list_dir"), call("list_dir"), boom, say("done")],
                        prompt_tokens=per_message(400, base=0))
    agent = make_agent(fake, ctx, context=ContextManager(budget=2000, compact_at=0.5))
    result = agent.run("task")
    assert result.status == "done" and result.compactions == 1
    assert "list_dir" in fake.requests[3][0].text


def test_todo_list_survives_compaction(ctx):
    todos = [{"content": "Fix mean()", "status": "in_progress"}, {"content": "Run tests", "status": "pending"}]
    fake = FakeProvider(
        [call("todo_write", todos=todos), call("list_dir"), say("<summary>s</summary>"), say("done")],
        prompt_tokens=per_message(400, base=0),
    )
    make_agent(fake, ctx, context=ContextManager(budget=2000, compact_at=0.5)).run("task")
    resumed = fake.requests[3][0].text
    assert "[in_progress] Fix mean()" in resumed and "[pending] Run tests" in resumed


def test_compactions_are_capped(ctx):
    script: list[Any] = []
    for _ in range(3):
        script += [call("list_dir"), call("list_dir"), say("<summary>s</summary>")]
    script += [call("list_dir"), call("list_dir"), say("done")]
    fake = FakeProvider(script, prompt_tokens=per_message(400, base=0))
    cm = ContextManager(budget=2000, compact_at=0.5, max_compactions=3)
    result = make_agent(fake, ctx, context=cm).run("task")
    assert result.compactions == 3 and result.status == "done"


def test_extract_summary():
    assert extract_summary("blah <summary> kept </summary> tail") == "kept"
    assert extract_summary("<summary>cut off by max_tokens") == "cut off by max_tokens"
    assert extract_summary("no tags") is None
    assert extract_summary("<summary> </summary>") is None


def test_fallback_summary_marks_failures():
    msgs = [
        Message("user", [TextBlock("task")]),
        Message("assistant", [TextBlock("checking")]),
    ]
    from forge.providers.base import ToolUseBlock

    msgs[1].content.append(ToolUseBlock("t1", "bash", {"command": "pytest"}))
    msgs.append(Message("user", [ToolResultBlock("t1", "exit code 1\n2 failed", True)]))
    s = fallback_summary(msgs)
    assert 'bash {"command": "pytest"} -> FAILED: exit code 1' in s
    assert "checking" in s


# -- tool output and file excerpts ------------------------------------------

def test_fit_tool_result_caps_by_tokens():
    cm = ContextManager(budget=10_000, max_tool_result_tokens=100)
    assert cm.fit_tool_result("short") == "short"
    capped = cm.fit_tool_result("line\n" * 5000)
    assert "tokens omitted" in capped and estimate_tokens(capped) < 200
    wide = cm.fit_tool_result("ø" * 5000)  # one token per char: must shrink further
    assert estimate_tokens(wide) < 200


class Flood(Tool):
    name = "flood"
    description = "returns a lot of output"
    input_schema = obj_schema({}, [])

    def execute(self, args: dict[str, Any], ctx) -> str:
        return "data " * 50_000


def test_loop_caps_huge_tool_output(ctx):
    fake = FakeProvider([call("flood"), say("done")])
    cm = ContextManager(budget=200_000, max_tool_result_tokens=1000)
    make_agent(fake, ctx, context=cm, tools=[Flood()]).run("go")
    sent = fake.requests[1][-1].content[0]
    assert isinstance(sent, ToolResultBlock)
    assert estimate_tokens(sent.content) < 1100 and "tokens omitted" in sent.content


def test_read_file_returns_excerpt_for_huge_file(repo, ctx):
    lines = []
    for i in range(3000):
        lines += [f"def func_{i}(x):", f"    return x + {i}  # some padding to make the file large", ""]
    (repo / "big.py").write_text("\n".join(lines), encoding="utf-8")
    tool = next(t for t in default_tools() if t.name == "read_file")

    out = tool.execute({"path": "big.py"}, ctx)
    assert len(out) <= MAX_READ_CHARS
    assert "Outline" in out and "def func_2999" in out  # outline reaches the end of the file
    assert "[Excerpt: lines 1-" in out and "start_line/end_line" in out
    assert "   1|def func_0(x):" in out

    part = tool.execute({"path": "big.py", "start_line": 8998, "end_line": 9000}, ctx)
    assert "Outline" not in part and "func_2999" in part


def test_read_file_small_file_is_unchanged(ctx):
    tool = next(t for t in default_tools() if t.name == "read_file")
    out = tool.execute({"path": "stats.py"}, ctx)
    assert "Excerpt" not in out and "Outline" not in out


def test_excerpt_outline_is_bounded():
    lines = [f"def f{i}(): pass" for i in range(1000)]
    out = excerpt(lines, 5000, 4)
    outline_part = out.split("Outline (line: definition):\n")[1].split("\n\n")[0]
    assert len(outline_part.splitlines()) == 80
    assert outline_part.splitlines()[-1].endswith("def f999(): pass")
    assert len(out) <= 5000


@pytest.mark.parametrize("bad", [0, -0.1, 1.5])
def test_compact_at_is_validated(bad):
    with pytest.raises(ValueError):
        ContextManager(budget=1000, compact_at=bad)

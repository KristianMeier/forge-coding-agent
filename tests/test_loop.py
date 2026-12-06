"""The agent loop, driven by a scripted fake model."""

from __future__ import annotations

from typing import Any

from conftest import PY, run_pytest

from forge.agent import Agent, Decision, build_system_prompt
from forge.providers.base import MalformedToolInput, ToolResultBlock
from forge.providers.fake import FakeProvider, Step, call, calls, say
from forge.tools import Tool, default_tools
from forge.tools.base import obj_schema

PYTEST = f'"{PY}" -m pytest -q -p no:cacheprovider'


def make_agent(provider, ctx, **kw) -> Agent:
    return Agent(provider, default_tools(), ctx, system=build_system_prompt(ctx.root), **kw)


def last_results(provider: FakeProvider, request_index: int) -> list[ToolResultBlock]:
    """The tool results the loop sent with the given model request."""
    return [b for b in provider.requests[request_index][-1].content if isinstance(b, ToolResultBlock)]


def test_agent_fixes_failing_test_in_fixture_repo(repo, ctx):
    assert run_pytest(repo).returncode != 0, "fixture should start out broken"

    fake = FakeProvider([
        call("list_dir"),
        call("bash", command=PYTEST),
        call("read_file", path="stats.py"),
        call("edit_file", path="stats.py",
             old_string="return sum(values) / (len(values) + 1)",
             new_string="return sum(values) / len(values)"),
        call("bash", command=PYTEST),
        say("Fixed mean(): it divided by len+1. All tests pass."),
    ])
    result = make_agent(fake, ctx).run("Fix the failing test")

    assert result.status == "done"
    assert result.turns == 6 and result.tool_calls == 5
    assert "All tests pass" in result.final_text
    # The first test run failed and the model saw that as an error result.
    first_bash = last_results(fake, 2)[0]
    assert first_bash.is_error and "failed" in first_bash.content
    # The second one passed.
    assert not last_results(fake, 5)[0].is_error
    assert run_pytest(repo).returncode == 0
    assert "sum(values) / len(values)" in (repo / "stats.py").read_text()


def test_system_prompt_includes_agents_md(repo, ctx):
    fake = FakeProvider([say("ok")])
    make_agent(fake, ctx).run("hi")
    assert "python -m pytest -q" in fake.systems[0]
    assert 'file="AGENTS.md"' in fake.systems[0]


class Exploding(Tool):
    name = "explode"
    description = "always crashes"
    input_schema = obj_schema({}, [])

    def execute(self, args, ctx):
        raise RuntimeError("kaboom")


def test_tool_failures_become_results_not_crashes(ctx):
    fake = FakeProvider([
        call("no_such_tool"),
        call("read_file"),  # missing required "path"
        call("read_file", path="does_not_exist.py"),
        call("explode"),
        call("edit_file", path="stats.py", old_string="raise ValueError", new_string="raise TypeError"),
        say("gave up"),
    ])
    agent = Agent(fake, default_tools() + [Exploding()], ctx, system="s")
    result = agent.run("do things")

    assert result.status == "done"
    errors = [last_results(fake, i)[0] for i in range(1, 6)]
    assert all(r.is_error for r in errors)
    assert "unknown tool 'no_such_tool'" in errors[0].content
    assert "'path' is a required property" in errors[1].content
    assert "file not found" in errors[2].content
    assert "RuntimeError: kaboom" in errors[3].content
    assert "occurs 2 times" in errors[4].content  # edit_file refuses ambiguous text


def test_parallel_tool_calls_answered_in_one_message(ctx):
    fake = FakeProvider([
        calls(("read_file", {"path": "stats.py"}), ("glob", {"pattern": "*.py"}), ("read_file", {"path": "nope"})),
        say("done"),
    ])
    make_agent(fake, ctx).run("look around")
    assistant, results_msg = fake.requests[1][-2], fake.requests[1][-1]
    results = [b for b in results_msg.content if isinstance(b, ToolResultBlock)]
    assert [r.tool_use_id for r in results] == [u.id for u in assistant.tool_uses]
    assert [r.is_error for r in results] == [False, False, True]


def test_gate_denial_is_reported_to_model(repo, ctx):
    def deny_edits(tool: Tool, args: dict[str, Any]) -> Decision:
        return Decision(tool.name != "write_file", "user said no")

    fake = FakeProvider([call("write_file", path="x.txt", content="hi"), say("ok")])
    make_agent(fake, ctx, gate=deny_edits).run("write")
    r = last_results(fake, 1)[0]
    assert r.is_error and "user said no" in r.content
    assert not (repo / "x.txt").exists()


def test_max_turns_stops_the_loop(ctx):
    fake = FakeProvider([call("list_dir")] * 5)
    result = make_agent(fake, ctx, max_turns=3).run("loop forever")
    assert result.status == "max_turns" and result.turns == 3


def test_truncated_tool_input_is_not_executed(repo, ctx):
    fake = FakeProvider([
        Step(calls=[("write_file", {"path": "half.py", "content": "def f("})], stop_reason="max_tokens"),
        say("ok"),
    ])
    make_agent(fake, ctx).run("write")
    r = last_results(fake, 1)[0]
    assert r.is_error and "truncated" in r.content
    assert not (repo / "half.py").exists()


def test_refusal_ends_run(ctx):
    fake = FakeProvider([Step(text="", stop_reason="refusal")])
    assert make_agent(fake, ctx).run("x").status == "refused"


def test_malformed_tool_input_retries_the_turn(ctx):
    attempts = {"n": 0}

    def flaky(messages):
        attempts["n"] += 1
        raise MalformedToolInput("bad json")

    fake = FakeProvider([flaky, say("recovered")])
    result = make_agent(fake, ctx).run("x")
    assert result.status == "done" and result.final_text == "recovered"
    assert attempts["n"] == 1


def test_usage_is_accumulated(ctx):
    fake = FakeProvider([call("list_dir"), say("ok")])
    result = make_agent(fake, ctx).run("x")
    assert result.usage.input_tokens == 20 and result.usage.output_tokens == 10

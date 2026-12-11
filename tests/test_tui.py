"""Phase 5: the textual TUI (headless, with the fake model) and agent cancellation."""

from __future__ import annotations

import asyncio

from forge.agent import Agent, build_system_prompt
from forge.cli import Workspace
from forge.providers.base import ToolResultBlock
from forge.providers.fake import FakeProvider, call, say
from forge.sandbox.local import LocalExecutor
from forge.sandbox.policy import Mode, Policy
from forge.session import SessionStore
from forge.tools import ToolContext, default_tools
from forge.tui import ApproveScreen, ForgeApp

BUG = "return sum(values) / (len(values) + 1)"
FIX = "return sum(values) / len(values)"


def workspace(repo, script, mode=Mode.AUTO, sessions=True) -> Workspace:
    ex = LocalExecutor(repo)
    return Workspace(root=repo, provider=FakeProvider(script), policy=Policy(mode=mode), executor=ex,
                     ctx=ToolContext(root=repo, executor=ex), system=build_system_prompt(repo),
                     tools=default_tools(), budget=200_000, compact_at=0.8, max_turns=20,
                     store=SessionStore.for_repo(repo) if sessions else None)


def log_text(app: ForgeApp) -> str:
    return "\n".join(line.text for line in app.query_one("#log").lines)


async def send(app: ForgeApp, pilot, text: str) -> None:
    app.query_one("#prompt").value = text
    await pilot.press("enter")


async def wait_until(pilot, cond, timeout=10.0) -> None:
    for _ in range(int(timeout / 0.02)):
        await pilot.pause(0.02)
        if cond():
            return
    raise AssertionError("condition not reached in time")


def run_app(ws: Workspace, scenario) -> ForgeApp:
    app = ForgeApp(ws)

    async def main():
        async with app.run_test(size=(120, 40)) as pilot:
            await scenario(app, pilot)

    asyncio.run(main())
    return app


def test_task_runs_and_is_shown(repo):
    ws = workspace(repo, [call("read_file", path="stats.py"), say("The bug is in mean().")])

    async def scenario(app, pilot):
        await send(app, pilot, "find the bug")
        await wait_until(pilot, lambda: app.last_result is not None)
        await pilot.pause(0.05)
        text = log_text(app)
        assert "you> find the bug" in text and "> read_file" in text
        assert "The bug is in mean()." in text and "done" in text
        assert "context ~" in str(app.query_one("#context").render())

    app = run_app(ws, scenario)
    assert ws.store.info(app.session_id).status == "done"


def test_follow_up_continues_the_same_session(repo):
    ws = workspace(repo, [call("read_file", path="stats.py"), say("first"), say("second")])

    async def scenario(app, pilot):
        await send(app, pilot, "look at stats.py")
        await wait_until(pilot, lambda: app.last_result is not None and not app.busy)
        first_session = app.session_id
        app.last_result = None
        await send(app, pilot, "and now?")
        await wait_until(pilot, lambda: app.last_result is not None and not app.busy)
        assert app.session_id == first_session

    app = run_app(ws, scenario)
    last_request = ws.provider.requests[-1]
    assert last_request[0].text == "look at stats.py" and last_request[-1].text == "and now?"
    assert ws.store.info(app.session_id).runs == 2


def test_follow_up_without_sessions_keeps_history_in_memory(repo):
    ws = workspace(repo, [say("first"), say("second")], sessions=False)

    async def scenario(app, pilot):
        for text in ("one", "two"):
            app.last_result = None
            await send(app, pilot, text)
            await wait_until(pilot, lambda: app.last_result is not None and not app.busy)

    run_app(ws, scenario)
    assert [m.text for m in ws.provider.requests[-1]] == ["one", "first", "two"]
    assert not (repo / ".forge").exists()


def _edit_with_answer(repo, key: str):
    ws = workspace(repo, [call("edit_file", path="stats.py", old_string=BUG, new_string=FIX), say("ok")],
                   mode=Mode.ASK)

    async def scenario(app, pilot):
        await send(app, pilot, "fix it")
        await wait_until(pilot, lambda: isinstance(app.screen, ApproveScreen))
        assert "edit_file stats.py" in str(app.screen.query_one("#call").render())
        await pilot.press(key)
        await wait_until(pilot, lambda: app.last_result is not None and not app.busy)

    run_app(ws, scenario)
    return ws


def test_approval_dialog_allows(repo):
    _edit_with_answer(repo, "y")
    assert FIX in (repo / "stats.py").read_text()


def test_approval_dialog_denies(repo):
    ws = _edit_with_answer(repo, "n")
    assert BUG in (repo / "stats.py").read_text()
    result = [b for b in ws.provider.requests[1][-1].content if isinstance(b, ToolResultBlock)][0]
    assert result.is_error and "not allowed" in result.content


def test_slash_commands_undo_new_and_sessions(repo):
    original = (repo / "stats.py").read_text()
    ws = workspace(repo, [call("edit_file", path="stats.py", old_string=BUG, new_string=FIX), say("fixed"),
                          say("fresh start")])

    async def scenario(app, pilot):
        await send(app, pilot, "fix it")
        await wait_until(pilot, lambda: app.last_result is not None and not app.busy)
        assert FIX in (repo / "stats.py").read_text()
        await send(app, pilot, "/undo")
        await pilot.pause(0.05)
        assert (repo / "stats.py").read_text() == original
        assert "restored stats.py" in log_text(app)
        first = app.session_id
        await send(app, pilot, "/sessions")
        await pilot.pause(0.05)
        assert f"* {first}" in log_text(app)
        await send(app, pilot, "/new")
        app.last_result = None
        await send(app, pilot, "something else")
        await wait_until(pilot, lambda: app.last_result is not None and not app.busy)
        assert app.session_id != first

    app = run_app(ws, scenario)
    assert [m.text for m in ws.provider.requests[-1]] == ["something else"]


def test_cancel_stops_before_next_tool_call(ctx):
    agent_box = {}

    def step_that_cancels(messages):
        agent_box["agent"].cancel()  # e.g. the user pressed Esc while the model was answering
        return call("list_dir")

    fake = FakeProvider([step_that_cancels, say("never reached")])
    agent = Agent(fake, default_tools(), ctx, system="s")
    agent_box["agent"] = agent
    result = agent.run("go")
    assert result.status == "interrupted" and result.tool_calls == 0
    last = agent.messages[-1].content[0]
    assert isinstance(last, ToolResultBlock) and last.content == "cancelled by the user"
    # the next run starts clean again
    fake.script = [say("hi")]
    assert agent.run("again", history=agent.messages).status == "done"

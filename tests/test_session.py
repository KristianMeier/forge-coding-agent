"""Phase 4: SQLite sessions, resume and undo."""

from __future__ import annotations

from pathlib import Path

import pytest

from forge.agent import Agent, build_system_prompt
from forge.agent.context import ContextManager
from forge.cli import main
from forge.providers.base import Message, TextBlock, ToolResultBlock, ToolUseBlock
from forge.providers.fake import FakeProvider, call, say
from forge.sandbox.policy import Policy
from forge.session import SessionNotFound, SessionStore, begin_run, undo_run
from forge.tools import default_tools

BUG = "return sum(values) / (len(values) + 1)"
FIX = "return sum(values) / len(values)"


def run_session(repo, ctx, script, task="Fix the bug", resume=None, system=None, model="fake", **agent_kw):
    """One `forge run` against the repo's session store, like the CLI does it."""
    system = system or build_system_prompt(repo)
    fake = FakeProvider(script, model=model, **agent_kw.pop("fake_kw", {}))
    store = SessionStore.for_repo(repo)
    rec, history, stripped = begin_run(store, repo, task, fake.name, fake.model, system, resume=resume)
    ctx.before_write = rec.before_write
    agent = Agent(fake, default_tools(), ctx, system=system, on_message=rec.on_message,
                  on_compact=rec.on_compact, **agent_kw)
    result = agent.run(task, history=history or None)
    rec.sync_tokens(agent)
    store.finish_run(rec.session_id, result)
    return store, rec, agent, fake, result, stripped


# -- store ----------------------------------------------------------------

def test_messages_roundtrip_with_raw_blocks(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    sid = store.create("task", "anthropic", "claude-sonnet-5-5", "sys")
    raw = [{"type": "thinking", "thinking": "", "signature": "c2ln"}, {"type": "tool_use", "id": "t1",
                                                                       "name": "read_file", "input": {"path": "æ.py"}}]
    msgs = [
        Message("user", [TextBlock("Ret fejlen i æøå.py")]),
        Message("assistant", [ToolUseBlock("t1", "read_file", {"path": "æ.py"})], raw=raw, raw_provider="anthropic"),
        Message("user", [ToolResultBlock("t1", "boom", True)]),
    ]
    for m in msgs:
        store.append(sid, m, epoch=1, run=1)
    loaded = [s.message for s in store.messages(sid)]
    assert loaded == msgs


def test_resolve_last_prefix_and_errors(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    with pytest.raises(SessionNotFound):
        store.resolve("last")
    a = store.create("a", "fake", "fake", "s")
    store.db.execute("UPDATE sessions SET updated = 0 WHERE id = ?", (a,))
    b = store.create("b", "fake", "fake", "s")
    assert store.resolve("last") == b
    assert store.resolve(a[:5]) == a
    with pytest.raises(SessionNotFound):
        store.resolve("zzzz-not-there")
    with pytest.raises(SessionNotFound, match="ambiguous"):
        store.resolve("")


def test_store_ignores_itself_in_git(repo):
    SessionStore.for_repo(repo).close()
    assert (repo / ".forge" / ".gitignore").read_text().strip().endswith("*")


def test_agent_cannot_touch_the_session_store(repo):
    policy = Policy()
    assert policy.check_path(repo, ".forge/sessions.db").action == "deny"
    assert policy.check_path(repo, ".forge").action == "deny"


# -- recording --------------------------------------------------------------

def test_run_is_recorded_with_token_counts(repo, ctx):
    store, rec, agent, fake, result, _ = run_session(
        repo, ctx, [call("read_file", path="stats.py"), say("done")],
        fake_kw={"prompt_tokens": lambda s, m: 1000 + 100 * len(m)})
    stored = store.messages(rec.session_id)
    assert [s.message for s in stored] == agent.messages
    assert all(s.tokens and s.tokens > 0 for s in stored)
    assert [s.measured for s in stored] == [False, True, True, False]
    info = store.info(rec.session_id)
    assert (info.status, info.runs, info.turns, info.tool_calls) == ("done", 1, 2, 1)
    assert info.input_tokens == 1100 + 1300


def test_resume_continues_the_conversation(repo, ctx):
    store, rec, agent, _, _, _ = run_session(repo, ctx, [call("read_file", path="stats.py"), say("Found it.")])
    first = list(agent.messages)
    store2, rec2, agent2, fake2, result, stripped = run_session(
        repo, ctx, [say("Still here.")], task="What did you find?", resume="last")
    assert rec2.session_id == rec.session_id and rec2.run == 2 and not stripped
    sent = fake2.requests[0]
    assert sent[:-1] == first and sent[-1].text == "What did you find?"
    assert len(store2.messages(rec.session_id)) == len(first) + 2
    assert store2.info(rec.session_id).runs == 2


def test_resume_drops_raw_blocks_when_system_prompt_changes(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    sid = store.create("task", "anthropic", "claude-sonnet-5-5", "system v1")
    raw = [{"type": "thinking", "thinking": "", "signature": "c2ln"}, {"type": "text", "text": "hi"}]
    store.append(sid, Message("user", [TextBlock("task")]), 1, 1)
    store.append(sid, Message("assistant", [TextBlock("hi")], raw=raw, raw_provider="anthropic"), 1, 1)

    same, _, stripped = store.history(sid, "anthropic", "claude-sonnet-5-5", "system v1")
    assert not stripped and same[1].raw == raw
    changed, _, stripped = store.history(sid, "anthropic", "claude-sonnet-5-5", "system v2")
    assert stripped and changed[1].raw is None and changed[1].text == "hi"
    other_model, _, stripped = store.history(sid, "anthropic", "claude-haiku-5-5", "system v1")
    assert stripped and other_model[1].raw is None


def test_resume_after_unanswered_tool_results_merges_user_messages(repo, ctx):
    # max_turns=1: the run stops right after storing the tool results
    _, rec, agent, _, result, _ = run_session(repo, ctx, [call("read_file", path="stats.py")], max_turns=1)
    assert result.status == "max_turns" and agent.messages[-1].role == "user"
    _, _, _, fake2, result2, _ = run_session(repo, ctx, [say("ok")], task="go on", resume=rec.session_id)
    sent = fake2.requests[0]
    roles = [m.role for m in sent]
    assert all(a != b for a, b in zip(roles, roles[1:])), "no two user messages in a row"
    assert isinstance(sent[-1].content[0], ToolResultBlock) and sent[-1].content[-1].text == "go on"
    assert result2.status == "done"


def test_compaction_starts_a_new_epoch_and_resume_loads_only_it(repo, ctx):
    store, rec, agent, fake, result, _ = run_session(
        repo, ctx, [call("list_dir"), call("list_dir"), say("<summary>looked twice</summary>"), say("done")],
        task="Explore", context=ContextManager(budget=2000, compact_at=0.5),
        fake_kw={"prompt_tokens": lambda s, m: 400 * len(m)})
    assert result.compactions == 1
    epochs = [s.epoch for s in store.messages(rec.session_id)]
    assert epochs == [1, 1, 1, 1, 1, 2, 2]
    history, epoch, _ = store.history(rec.session_id, "fake", "fake", build_system_prompt(repo))
    assert epoch == 2 and len(history) == 2 and "looked twice" in history[0].text


# -- undo ----------------------------------------------------------------------

def test_undo_restores_edited_files_and_removes_created_ones(repo, ctx):
    original = (repo / "stats.py").read_bytes()
    store, rec, _, _, _, _ = run_session(repo, ctx, [
        call("read_file", path="stats.py"),
        call("edit_file", path="stats.py", old_string=BUG, new_string=FIX),
        call("edit_file", path="stats.py", old_string=FIX, new_string=FIX + "  # fixed"),
        call("write_file", path="notes/new.md", content="hello"),
        say("done"),
    ])
    assert (repo / "stats.py").read_bytes() != original and (repo / "notes/new.md").exists()
    snaps = list(store.snapshots(rec.session_id))
    assert len(snaps) == 2, "a file is snapshotted once per run, before its first change"

    r = undo_run(store, rec.session_id, repo)
    assert r.run == 1 and r.restored == ["stats.py"] and r.deleted == ["notes/new.md"]
    assert (repo / "stats.py").read_bytes() == original
    assert not (repo / "notes/new.md").exists()
    assert undo_run(store, rec.session_id, repo).run is None  # nothing left to undo


def test_undo_takes_the_latest_run_first(repo, ctx):
    original = (repo / "stats.py").read_text()
    run_session(repo, ctx, [call("edit_file", path="stats.py", old_string=BUG, new_string=FIX), say("1")])
    after_first = (repo / "stats.py").read_text()
    store, rec, _, _, _, _ = run_session(
        repo, ctx, [call("write_file", path="stats.py", content="# rewritten\n"), say("2")],
        task="rewrite", resume="last")
    assert undo_run(store, rec.session_id, repo).run == 2
    assert (repo / "stats.py").read_text() == after_first
    assert undo_run(store, rec.session_id, repo).run == 1
    assert (repo / "stats.py").read_text() == original


def test_undo_refuses_paths_outside_repo(repo, tmp_path):
    store = SessionStore.for_repo(repo)
    sid = store.create("t", "fake", "fake", "s")
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me")
    store.add_snapshot(sid, 1, "../victim.txt", False, None)
    r = undo_run(store, sid, repo)
    assert r.skipped == ["../victim.txt"] and victim.read_text() == "keep me"


# -- CLI --------------------------------------------------------------------------

def test_cli_sessions_show_and_undo(repo, ctx, capsys):
    original = (repo / "stats.py").read_text()
    _, rec, _, _, _, _ = run_session(repo, ctx, [
        call("edit_file", path="stats.py", old_string=BUG, new_string=FIX), say("Fixed it.")])
    capsys.readouterr()

    assert main(["sessions", "--repo", str(repo)]) == 0
    out = capsys.readouterr().out
    assert rec.session_id in out and "Fix the bug" in out

    assert main(["show", "--repo", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "> edit_file" in out and "Fixed it." in out and "tokens" in out

    assert main(["undo", rec.session_id[:4], "--repo", str(repo)]) == 0
    assert "restored stats.py" in capsys.readouterr().out
    assert (repo / "stats.py").read_text() == original


def test_cli_without_sessions_reports_it(tmp_path, capsys):
    assert main(["sessions", "--repo", str(tmp_path)]) == 1
    assert "no sessions" in capsys.readouterr().err
    assert not (tmp_path / ".forge").exists()


def test_cli_run_stores_session_and_resumes(repo, monkeypatch, capsys):
    scripts = [
        [call("edit_file", path="stats.py", old_string=BUG, new_string=FIX), say("Fixed.")],
        [say("I changed stats.py.")],
        [],  # the failed --resume never calls the model
    ]
    fakes: list[FakeProvider] = []

    def fake_provider(name, model, **kw):
        fakes.append(FakeProvider(scripts[len(fakes)]))
        return fakes[-1]

    monkeypatch.setattr("forge.cli.make_provider", fake_provider)
    monkeypatch.setenv("FORGE_CONFIG", str(repo / "no-such-config.toml"))
    base = ["--repo", str(repo), "--sandbox", "none", "--mode", "auto"]
    assert main(["run", "Fix the bug", *base]) == 0
    assert "continue with: forge run --resume" in capsys.readouterr().out
    assert main(["run", "What did you change?", "--resume", "last", *base]) == 0
    assert "resumed" in capsys.readouterr().out
    assert fakes[1].requests[0][0].text == "Fix the bug"  # the whole first run was replayed
    with SessionStore.for_repo(repo) as store:
        [info] = store.list()
        assert info.runs == 2 and info.tool_calls == 1

    assert main(["run", "x", "--resume", "nope", *base]) == 2
    assert "no session matches" in capsys.readouterr().err

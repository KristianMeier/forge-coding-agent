"""Each tool on its own."""

from __future__ import annotations

import pytest
from conftest import PY

from forge.tools.base import ToolContext, ToolError, cap_output
from forge.tools.files import EditFile, Glob, ListDir, ReadFile, WriteFile
from forge.tools.search import FindSymbol, Grep
from forge.tools.shell import Bash
from forge.tools.todo import TodoWrite


def run(tool, ctx, **args):
    tool.validate(args)
    return tool.execute(args, ctx)


# -- read_file --------------------------------------------------------------
def test_read_file_numbers_lines(ctx):
    out = run(ReadFile(), ctx, path="stats.py")
    assert out.startswith("stats.py (17 lines)")
    assert " 4|def mean(values):" in out


def test_read_file_line_range(ctx):
    out = run(ReadFile(), ctx, path="stats.py", start_line=4, end_line=5)
    assert "showing 4-5" in out
    assert out.splitlines()[1:] == ["4|def mean(values):", "5|    if not values:"]


def test_read_file_range_past_end(ctx):
    with pytest.raises(ToolError, match="past the end"):
        run(ReadFile(), ctx, path="stats.py", start_line=999)


def test_read_file_rejects_binary(ctx):
    (ctx.root / "blob.bin").write_bytes(b"\x00\x01\x02")
    with pytest.raises(ToolError, match="binary"):
        run(ReadFile(), ctx, path="blob.bin")


# -- write_file / edit_file ---------------------------------------------------
def test_write_file_creates_dirs(ctx):
    out = run(WriteFile(), ctx, path="pkg/new.py", content="x = 1\n")
    assert out.startswith("Created pkg/new.py")
    assert (ctx.root / "pkg" / "new.py").read_text() == "x = 1\n"


def test_edit_file_unique_replace(ctx):
    run(EditFile(), ctx, path="stats.py", old_string="(len(values) + 1)", new_string="len(values)")
    assert "/ len(values)\n" in (ctx.root / "stats.py").read_text()


def test_edit_file_fails_when_not_unique(ctx):
    before = (ctx.root / "stats.py").read_text()
    with pytest.raises(ToolError, match="occurs 2 times"):
        run(EditFile(), ctx, path="stats.py", old_string="if not values:", new_string="if values is None:")
    assert (ctx.root / "stats.py").read_text() == before


def test_edit_file_replace_all(ctx):
    run(EditFile(), ctx, path="stats.py", old_string="if not values:", new_string="if len(values) == 0:",
        replace_all=True)
    assert (ctx.root / "stats.py").read_text().count("if len(values) == 0:") == 2


def test_edit_file_fails_when_missing(ctx):
    with pytest.raises(ToolError, match="not found"):
        run(EditFile(), ctx, path="stats.py", old_string="nonexistent text", new_string="x")


def test_edit_file_preserves_crlf(ctx):
    p = ctx.root / "win.txt"
    p.write_bytes(b"one\r\ntwo\r\nthree\r\n")
    run(EditFile(), ctx, path="win.txt", old_string="one\ntwo", new_string="one\n2")
    assert p.read_bytes() == b"one\r\n2\r\nthree\r\n"


# -- list_dir / glob / grep / find_symbol --------------------------------------
def test_list_dir(ctx):
    (ctx.root / "sub").mkdir()
    out = run(ListDir(), ctx).splitlines()
    assert out[0] == "sub/" and "stats.py" in out


def test_glob(ctx):
    assert run(Glob(), ctx, pattern="*.py").splitlines() == ["stats.py", "test_stats.py"]


def test_glob_refuses_escape(ctx):
    with pytest.raises(ToolError):
        run(Glob(), ctx, pattern="../*")


def test_grep(ctx):
    out = run(Grep(), ctx, pattern=r"def m\w+", file_glob="*.py")
    assert "stats.py:4:def mean(values):" in out
    assert "stats.py:10:def median(values):" in out


def test_grep_no_match(ctx):
    assert run(Grep(), ctx, pattern="zzz_nothing") == "no matches"


def test_find_symbol(ctx):
    assert run(FindSymbol(), ctx, name="median").startswith("stats.py:10:")


# -- bash ---------------------------------------------------------------------
def test_bash_ok(ctx):
    assert run(Bash(), ctx, command="echo hello") == "hello"


def test_bash_nonzero_exit_is_error(ctx):
    with pytest.raises(ToolError, match="exit code 3"):
        run(Bash(), ctx, command="echo oops; exit 3")


def test_bash_timeout(ctx):
    with pytest.raises(ToolError, match="timed out after 1s"):
        run(Bash(), ctx, command=f'"{PY}" -c "import time; time.sleep(30)"', timeout=1)


def test_bash_output_is_capped(ctx):
    out = run(Bash(), ctx, command=f'"{PY}" -c "print(\'x\' * 100000)"')
    assert len(out) < 25_000 and "characters truncated" in out


def test_bash_does_not_leak_secrets(ctx, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    out = run(Bash(), ctx, command='echo "key=${ANTHROPIC_API_KEY:-unset}"')
    assert out == "key=unset"


def test_bash_without_executor(repo):
    with pytest.raises(ToolError, match="no sandbox"):
        run(Bash(), ToolContext(root=repo), command="echo hi")


# -- todo ---------------------------------------------------------------------
def test_todo_write(ctx):
    out = run(TodoWrite(), ctx, todos=[{"content": "a", "status": "done"}, {"content": "b", "status": "in_progress"}])
    assert out == "[x] a\n[~] b"
    assert len(ctx.todos) == 2


def test_todo_single_in_progress(ctx):
    with pytest.raises(ToolError):
        run(TodoWrite(), ctx, todos=[{"content": "a", "status": "in_progress"}, {"content": "b", "status": "in_progress"}])


def test_cap_output_keeps_head_and_tail():
    s = "A" * 100 + "B" * 100
    out = cap_output(s, 30)
    assert out.startswith("A" * 20) and out.endswith("B" * 10) and "170 characters truncated" in out

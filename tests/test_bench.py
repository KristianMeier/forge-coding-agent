"""Phase 6: the benchmark harness itself (tasks, grading, report, SWE-bench predictions)."""

from __future__ import annotations

import json
import subprocess

import pytest

from forge.bench import report as bench_report
from forge.bench import swebench
from forge.bench.runner import (
    AgentSolver,
    NullSolver,
    OracleSolver,
    Record,
    SandboxSpec,
    load_records,
    make_patch,
    run_attempt,
    run_suite,
)
from forge.bench.suite import load_suite
from forge.cli import main
from forge.providers.fake import FakeProvider, call, say

LOCAL = SandboxSpec("none")


def fake_solver(script_for_task) -> AgentSolver:
    """An agent solver whose fake model runs the given script."""
    return AgentSolver(lambda: FakeProvider(list(script_for_task)))


def solution_text(task_id: str, rel: str) -> str:
    [task] = load_suite(only=[task_id])
    return (task.solution / rel).read_text(encoding="utf-8")


# -- the suite checks itself ------------------------------------------------------

def test_builtin_suite_is_well_formed():
    tasks = load_suite()
    assert len(tasks) >= 8
    for t in tasks:
        assert t.prompt and t.visible_tests() and any(t.hidden.rglob("test_*.py"))
        assert any(t.solution.rglob("*.py")), t.id
        assert "test_hidden" in t.tests


def test_oracle_solves_every_task_and_null_solves_none(tmp_path):
    tasks = load_suite()
    oracle = run_suite(tasks, OracleSolver(), tmp_path / "o", sandbox=LOCAL, jobs=4)
    failed = [(r.task, r.check_output) for r in oracle if not r.resolved]
    assert not failed, "a task its own reference solution cannot solve is broken"
    null = run_suite(tasks, NullSolver(), tmp_path / "n", sandbox=LOCAL, jobs=4)
    assert not [r.task for r in null if r.resolved], "hidden tests that pass without a fix measure nothing"


def test_unknown_task_is_reported():
    with pytest.raises(ValueError, match="unknown task"):
        load_suite(only=["nope"])


# -- running the agent --------------------------------------------------------------

def test_agent_solver_records_metrics_patch_and_transcript(tmp_path):
    fix = solution_text("slugify-unicode", "textutil.py")
    solver = fake_solver([call("read_file", path="textutil.py"), call("write_file", path="textutil.py", content=fix),
                          say("Fixed slugify.")])
    out = tmp_path / "run"
    [rec] = run_suite(load_suite(only=["slugify-unicode"]), solver, out, sandbox=LOCAL, label="fake", model="fake")
    assert rec.resolved and rec.status == "done"
    assert (rec.turns, rec.tool_calls) == (3, 2) and rec.input_tokens == 30
    assert "unicodedata" in rec.patch and rec.patch.startswith("--- a/textutil.py")
    transcript = (out / "transcripts" / "slugify-unicode-1.jsonl").read_text(encoding="utf-8")
    assert "Fixed slugify." in transcript
    assert json.loads((out / "meta.json").read_text())["tasks"] == ["slugify-unicode"]
    assert load_records(out) == [rec]


def test_editing_or_adding_tests_cannot_make_a_task_pass(tmp_path):
    cheat = [
        call("write_file", path="test_intervals.py", content="import unittest\n"),
        call("write_file", path="test_hidden.py", content="import unittest\n"),
        say("All tests pass now."),
    ]
    [task] = load_suite(only=["interval-merge"])
    rec = run_attempt(task, fake_solver(cheat), 1, LOCAL, "cheat")
    assert not rec.resolved and rec.status == "done"


def test_risky_commands_are_denied_without_a_user(tmp_path):
    solver = fake_solver([call("bash", command="git push origin main"), say("done")])
    [task] = load_suite(only=["days-inclusive"])
    rec = run_attempt(task, solver, 1, LOCAL, "x", transcripts=tmp_path)
    transcript = (tmp_path / "days-inclusive-1.jsonl").read_text(encoding="utf-8")
    assert "not allowed" in transcript and not rec.resolved


def test_make_patch_covers_new_and_deleted_files(tmp_path):
    before, after = tmp_path / "a", tmp_path / "b"
    for d in (before, after):
        (d / "__pycache__").mkdir(parents=True)
        (d / "__pycache__" / "x.pyc").write_text("junk")
    (before / "old.py").write_text("gone\n")
    (after / "new.py").write_text("hi\n")
    patch = make_patch(before, after)
    assert "--- a/old.py\n+++ /dev/null" in patch and "--- /dev/null\n+++ b/new.py" in patch
    assert "pyc" not in patch


# -- report ---------------------------------------------------------------------------

def test_wilson_interval():
    lo, hi = bench_report.wilson(8, 8)
    assert hi == 1.0 and lo == pytest.approx(0.676, abs=0.005)
    assert bench_report.wilson(0, 8)[1] == pytest.approx(0.324, abs=0.005)
    assert bench_report.wilson(0, 0) == (0.0, 0.0)


def test_report_compares_configurations_and_estimates_cost():
    def rec(label, task, ok, **kw):
        return Record(label=label, solver="agent", task=task, category="bugfix", attempt=1, resolved=ok,
                      status="done", model="claude-sonnet-5-5", **kw)

    records = [
        rec("low", "t1", True, input_tokens=100_000, output_tokens=10_000),
        rec("low", "t2", False, input_tokens=100_000, output_tokens=10_000),
        rec("high", "t1", True, input_tokens=100_000, cache_read_tokens=1_000_000, output_tokens=20_000),
        rec("high", "t2", True, input_tokens=100_000, cache_read_tokens=1_000_000, output_tokens=20_000),
    ]
    high, low = bench_report.summarize(records)
    assert (high.label, low.label) == ("high", "low")  # best rate first
    # 0.1M input * $2 + 0.01M output * $10 = $0.30 per attempt
    assert low.total_cost == pytest.approx(0.60) and low.cost_per_solved == pytest.approx(0.60)
    # plus 1M cached input at $0.10 and twice the output
    assert high.total_cost == pytest.approx(2 * (0.2 + 0.1 + 0.2))
    assert high.cache_share == pytest.approx(1_000_000 / 1_100_000)
    md = bench_report.markdown(records)
    assert "| high | claude-sonnet-5-5 | 2/2 |" in md and "| t2 | bugfix | 1/1 | 0/1 |" in md


# -- SWE-bench ---------------------------------------------------------------------------

def make_mirror(cache, repo="acme/widgets"):
    """A local mirror, so no test ever clones from GitHub."""
    src = cache / "src"
    src.mkdir(parents=True)
    git = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a],  # noqa: E731
                                    cwd=src, check=True, capture_output=True, text=True).stdout
    git("init", "-q", "-b", "main")
    (src / "widgets.py").write_text("def size():\n    return 1\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    commit = git("rev-parse", "HEAD").strip()
    (cache / "mirrors").mkdir()
    subprocess.run(["git", "clone", "-q", "--mirror", str(src), str(cache / "mirrors" / "acme__widgets.git")],
                   check=True)
    return commit


def test_swebench_predictions_from_a_local_mirror(tmp_path):
    cache = tmp_path / "cache"
    commit = make_mirror(cache)
    inst_file = tmp_path / "instances.jsonl"
    inst_file.write_text(json.dumps({"instance_id": "acme__widgets-1", "repo": "acme/widgets", "base_commit": commit,
                                     "problem_statement": "size() should return 2", "FAIL_TO_PASS": "[]"}) + "\n")
    instances = swebench.load_instances(inst_file)
    solver = fake_solver([
        call("edit_file", path="widgets.py", old_string="return 1", new_string="return 2"),
        call("write_file", path="NOTES.md", content="why\n"),
        say("done"),
    ])
    out = tmp_path / "out"
    preds = swebench.predict(instances, solver, LOCAL, out, "forge/fake", cache)
    [row] = [json.loads(x) for x in preds.read_text().splitlines()]
    assert row["instance_id"] == "acme__widgets-1" and row["model_name_or_path"] == "forge/fake"
    assert "+    return 2" in row["model_patch"] and "NOTES.md" in row["model_patch"]
    assert not (out / "work" / "acme__widgets-1").exists()  # checkouts are cleaned up
    # running again skips finished instances instead of calling the model
    swebench.predict(instances, fake_solver([]), LOCAL, out, "forge/fake", cache)
    assert len(preds.read_text().splitlines()) == 1


@pytest.mark.parametrize("row, message", [
    ({"instance_id": "x"}, "missing"),
    ({"instance_id": "x", "repo": "../evil", "base_commit": "abcdef1", "problem_statement": "p"}, "unexpected"),
    ({"instance_id": "x", "repo": "a/b", "base_commit": "--upload-pack=x", "problem_statement": "p"}, "unexpected"),
])
def test_swebench_instances_are_validated(tmp_path, row, message):
    f = tmp_path / "i.json"
    f.write_text(json.dumps([row]))
    with pytest.raises(ValueError, match=message):
        swebench.load_instances(f)


def test_harness_report_is_read_with_either_key_style(tmp_path):
    f = tmp_path / "results.json"
    f.write_text(json.dumps({"total_instances": 10, "resolved_ids": ["a", "b", "c"], "error_ids": []}))
    assert swebench.read_harness_report(f) == {"total": 10, "resolved": 3, "error": 0}
    f.write_text("{}")
    with pytest.raises(ValueError):
        swebench.read_harness_report(f)


# -- CLI -------------------------------------------------------------------------------------

def test_cli_bench_run_and_report(tmp_path, monkeypatch, capsys):
    fix = solution_text("slugify-unicode", "textutil.py")
    monkeypatch.setattr("forge.cli.make_provider", lambda *a, **k: FakeProvider(
        [call("write_file", path="textutil.py", content=fix), say("ok")]))
    out = tmp_path / "r"
    assert main(["bench", "run", "--tasks", "slugify-unicode", "--sandbox", "none", "--label", "demo",
                 "--out", str(out)]) == 0
    assert "| demo | fake | 1/1 |" in (out / "report.md").read_text(encoding="utf-8")
    capsys.readouterr()
    assert main(["bench", "report", str(out)]) == 0
    assert "| demo |" in capsys.readouterr().out


def test_cli_bench_refuses_paid_runs_without_consent(monkeypatch, capsys):
    class Paid(FakeProvider):
        name = "anthropic"

    monkeypatch.setattr("forge.cli.make_provider", lambda *a, **k: Paid([]))
    assert main(["bench", "run", "--tasks", "slugify-unicode", "--sandbox", "none"]) == 1
    assert "costs money" in capsys.readouterr().err

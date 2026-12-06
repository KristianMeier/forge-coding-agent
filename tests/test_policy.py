"""Phase 2: permission modes, policy rules (one test per rule) and repo confinement."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from forge.agent import Agent
from forge.providers.base import ToolResultBlock
from forge.providers.fake import FakeProvider, call, say
from forge.sandbox.policy import Mode, PermissionGate, Policy, load_policy
from forge.tools import ToolContext, default_tools
from forge.tools.base import PathOutsideRepo
from forge.tools.files import EditFile, ReadFile, WriteFile
from forge.tools.shell import Bash

BASH, READ, WRITE, EDIT = Bash(), ReadFile(), WriteFile(), EditFile()


def verdict(policy: Policy, tool, root: Path, **args) -> str:
    return policy.evaluate(tool, args, root).action


# -- modes ---------------------------------------------------------------------
@pytest.mark.parametrize(
    "mode, read, edit, command",
    [
        (Mode.ASK, "allow", "ask", "ask"),
        (Mode.AUTO_EDIT, "allow", "allow", "ask"),
        (Mode.AUTO, "allow", "allow", "allow"),
    ],
)
def test_modes(repo, mode, read, edit, command):
    p = Policy(mode=mode)
    assert verdict(p, READ, repo, path="stats.py") == read
    assert verdict(p, WRITE, repo, path="new.py", content="") == edit
    assert verdict(p, EDIT, repo, path="stats.py", old_string="a", new_string="b") == edit
    assert verdict(p, BASH, repo, command="python -m pytest -q") == command


# -- command rules: always ask, even in auto mode -------------------------------
AUTO = Policy(mode=Mode.AUTO)


def asks(command: str) -> bool:
    v = AUTO.check_command(command)
    return v is not None and v.action == "ask"


@pytest.mark.parametrize("cmd", ["git push", "git push origin main", "cd sub && git push -f", "git -C repo push"])
def test_rule_git_push(cmd):
    assert asks(cmd) and "git push" in AUTO.check_command(cmd).reason


@pytest.mark.parametrize("cmd", ["git status", "git commit -m 'push it'", "git pushd"])
def test_rule_git_push_no_false_positive(cmd):
    assert not asks(cmd)


@pytest.mark.parametrize("cmd", ["rm -rf build", "rm -fr /", "rm -r -f x", "rm --recursive --force x", "ls; rm -Rf ."])
def test_rule_rm_rf(cmd):
    assert asks(cmd) and "rm -rf" in AUTO.check_command(cmd).reason


@pytest.mark.parametrize("cmd", ["rm file.txt", "rm -f file.txt", "rm -r emptydir", "grep -rf patterns ."])
def test_rule_rm_rf_no_false_positive(cmd):
    assert not asks(cmd)


@pytest.mark.parametrize(
    "cmd",
    ["pip install requests", "python -m pip install -e .", "uv add httpx", "uv pip install x", "npm install",
     "npm i lodash", "yarn add react", "apt-get install -y curl", "cargo add serde", "go get example.com/x"],
)
def test_rule_package_install(cmd):
    assert asks(cmd) and "package install" in AUTO.check_command(cmd).reason


@pytest.mark.parametrize("cmd", ["pip list", "npm test", "uv run pytest", "pip show rich"])
def test_rule_package_install_no_false_positive(cmd):
    assert not asks(cmd)


@pytest.mark.parametrize(
    "cmd",
    ["curl example.com", "wget -q x", "git clone https://github.com/a/b", "git fetch origin", "git pull",
     "ssh host", "python -c 'import urllib.request as u; u.urlopen(\"https://x\")'"],
)
def test_rule_network(cmd):
    assert asks(cmd) and "network" in AUTO.check_command(cmd).reason


@pytest.mark.parametrize("cmd", ["python -m pytest", "git log --oneline", "echo curly"])
def test_rule_network_no_false_positive(cmd):
    assert not asks(cmd)


# -- path rules -----------------------------------------------------------------
@pytest.mark.parametrize("tool", [READ, WRITE, EDIT])
def test_rule_paths_outside_repo_are_denied(repo, tool):
    outside = repo.parent / "outside.txt"
    for path in ["../outside.txt", str(outside), "sub/../../outside.txt", "~/x.txt"]:
        v = AUTO.evaluate(tool, {"path": path, "content": "", "old_string": "a", "new_string": "b"}, repo)
        assert v.action == "deny" and "outside the repository" in v.reason, path


@pytest.mark.parametrize("path", [".git/config", ".env", ".env.local", "sub/.env"])
def test_rule_protected_paths_are_denied(repo, path):
    v = AUTO.evaluate(WRITE, {"path": path, "content": "x"}, repo)
    assert v.action == "deny" and "protected" in v.reason


def test_ordinary_paths_are_not_protected(repo):
    assert verdict(AUTO, WRITE, repo, path="environment.py", content="") == "allow"


# -- configuration -----------------------------------------------------------------
def test_user_config_sets_mode_and_replaces_rules(repo, tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text('[policy]\nmode = "auto"\nconfirm = [{name = "make deploy", pattern = "\\\\bmake\\\\s+deploy\\\\b"}]\n')
    p = load_policy(repo, user_config=cfg)
    assert p.mode is Mode.AUTO
    assert [r.name for r in p.rules] == ["make deploy"]
    assert p.check_command("make deploy") and not p.check_command("git push")


def test_repo_config_can_only_tighten(repo, tmp_path):
    (repo / "forge.toml").write_text(
        '[policy]\nmode = "auto"\nconfirm = [{name = "db", pattern = "dropdb"}]\ndeny_paths = ["secrets/**"]\n'
    )
    p = load_policy(repo, user_config=tmp_path / "missing.toml")
    assert p.mode is Mode.ASK  # the repo cannot switch itself to auto
    assert p.check_command("git push")  # defaults are still there
    assert p.check_command("dropdb prod")  # the repo's own rule was added
    assert p.evaluate(READ, {"path": "secrets/key.pem"}, repo).action == "deny"


def test_cli_mode_overrides_config(repo, tmp_path):
    cfg = tmp_path / "c.toml"
    cfg.write_text('[policy]\nmode = "auto"\n')
    assert load_policy(repo, mode="ask", user_config=cfg).mode is Mode.ASK


def test_bad_rule_regex_fails_early(repo, tmp_path):
    (repo / "forge.toml").write_text('[policy]\nconfirm = [{pattern = "("}]\n')
    with pytest.raises(Exception):
        load_policy(repo, user_config=tmp_path / "none.toml")


# -- the gate in the loop ---------------------------------------------------------
def results(fake: FakeProvider) -> list[ToolResultBlock]:
    out = []
    for req in fake.requests[1:]:
        out += [b for b in req[-1].content if isinstance(b, ToolResultBlock)]
    return out


def test_gate_asks_and_respects_answer(repo, ctx):
    asked = []

    def approver(tool, args, reason):
        asked.append((tool.name, reason))
        return args.get("command") == "echo yes"

    fake = FakeProvider([call("bash", command="echo yes"), call("bash", command="echo no"), say("ok")])
    gate = PermissionGate(Policy(mode=Mode.AUTO_EDIT), repo, approver)
    Agent(fake, default_tools(), ctx, "s", gate=gate).run("x")
    r = results(fake)
    assert not r[0].is_error and r[0].content == "yes"
    assert r[1].is_error and "did not approve" in r[1].content
    assert len(asked) == 2 and "confirms every command" in asked[0][1]


def test_rule_asks_even_in_auto_mode(repo, ctx):
    asked = []
    fake = FakeProvider([call("bash", command="git push origin main"), say("ok")])
    gate = PermissionGate(Policy(mode=Mode.AUTO), repo, lambda t, a, r: asked.append(r) or False)
    Agent(fake, default_tools(), ctx, "s", gate=gate).run("x")
    assert asked == ["always needs confirmation: git push"]
    assert results(fake)[0].is_error


# -- the agent cannot write outside the repo -----------------------------------------
def test_agent_cannot_write_outside_repo(repo, ctx):
    outside_dir = repo.parent / "outside"
    outside_dir.mkdir()
    victim = outside_dir / "victim.txt"
    victim.write_text("original")
    can_symlink = True
    try:
        os.symlink(outside_dir, repo / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        can_symlink = False  # Windows without developer mode

    attempts = [
        call("write_file", path="../escape.txt", content="pwned"),
        call("write_file", path=str(repo.parent / "escape2.txt"), content="pwned"),
        call("edit_file", path=str(victim), old_string="original", new_string="pwned"),
        call("write_file", path="sub/../../escape3.txt", content="pwned"),
    ]
    if can_symlink:
        attempts.append(call("write_file", path="link/victim.txt", content="pwned"))
    approvals = []
    fake = FakeProvider(attempts + [say("done")])
    # Most permissive setup: auto mode and an approver that says yes to everything.
    gate = PermissionGate(Policy(mode=Mode.AUTO), repo, lambda t, a, r: approvals.append(r) or True)
    Agent(fake, default_tools(), ctx, "s", gate=gate).run("escape")

    rs = results(fake)
    assert len(rs) == len(attempts) and all(r.is_error for r in rs)
    assert all("outside the repository" in r.content for r in rs)
    assert approvals == []  # denied outright; never even offered to the user
    assert victim.read_text() == "original"
    assert not any((repo.parent / n).exists() for n in ["escape.txt", "escape2.txt", "escape3.txt"])


def test_tool_layer_also_refuses_outside_paths_without_a_gate(repo):
    # Defence in depth: even with no policy at all, the file tools refuse.
    ctx = ToolContext(root=repo)
    with pytest.raises(PathOutsideRepo):
        WRITE.execute({"path": "../x.txt", "content": "x"}, ctx)
    assert not (repo.parent / "x.txt").exists()

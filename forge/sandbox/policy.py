"""Permission modes and the policy layer.

Every tool call gets one of three verdicts:

- ``deny``  never runs (path outside the repo, a protected path)
- ``ask``   runs only if the user confirms
- ``allow`` runs

Order of checks: paths first (deny wins over everything), then command rules
(which always ask, whatever the mode), then the mode itself.

Configuration comes from two places with different trust:

- the user's config (``~/.config/forge/config.toml`` or ``FORGE_CONFIG``)
  can set the mode and replace the default rules;
- the repository's ``forge.toml`` is written by whoever wrote the repo, so it
  can only *add* rules and protected paths, never remove or loosen them.
"""

from __future__ import annotations

import fnmatch
import os
import re
import tomllib
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable

from ..tools.base import Permission, Tool


class Mode(str, Enum):
    ASK = "ask"  # confirm every edit and every command
    AUTO_EDIT = "auto-edit"  # edits allowed, commands need confirmation
    AUTO = "auto"  # everything inside the sandbox allowed (rules still apply)


@dataclass(frozen=True)
class CommandRule:
    name: str
    pattern: str

    def matches(self, command: str) -> bool:
        return re.search(self.pattern, command) is not None


# Commands that always need confirmation, in every mode.
DEFAULT_RULES: tuple[CommandRule, ...] = (
    # Allows global options before the subcommand, including ones with a value (-C dir, -c k=v).
    CommandRule("git push", r"\bgit\s+(?:(?:-[Cc]|--git-dir|--work-tree)(?:\s+|=)\S+\s+|-\S+\s+)*push\b"),
    CommandRule(
        "rm -rf",
        r"\brm\b(?=[^;&|\n]*(?:\s-[a-zA-Z]*[rR]|\s--recursive\b))(?=[^;&|\n]*(?:\s-[a-zA-Z]*f|\s--force\b))",
    ),
    CommandRule(
        "package install",
        r"\b(?:pip3?|pipx|poetry)\s+(?:install|add)\b"
        r"|\buv\s+(?:add|sync|pip\s+install|tool\s+install)\b"
        r"|\b(?:npm|pnpm|yarn|bun)\s+(?:install|i|add|ci)\b"
        r"|\b(?:apt|apt-get|apk|dnf|yum|brew|pacman)\s+(?:install|add|-S)\b"
        r"|\b(?:cargo|go|gem)\s+(?:install|add|get)\b",
    ),
    CommandRule(
        "network",
        r"\b(?:curl|wget|ssh|scp|sftp|rsync|nc|ncat|telnet|ftp)\b"
        r"|\bgit\s+(?:clone|fetch|pull|ls-remote|submodule\s+update)\b"
        r"|\bhttps?://",
    ),
)

# Paths inside the repo the agent may never touch through file tools.
DEFAULT_DENY_PATHS: tuple[str, ...] = (".git", ".git/**", ".env", ".env.*", "**/.env", "**/.env.*", ".forge", ".forge/**")


@dataclass
class Verdict:
    action: str  # "allow" | "ask" | "deny"
    reason: str = ""


@dataclass
class Policy:
    mode: Mode = Mode.ASK
    rules: list[CommandRule] = field(default_factory=lambda: list(DEFAULT_RULES))
    deny_paths: list[str] = field(default_factory=lambda: list(DEFAULT_DENY_PATHS))

    # -- checks ------------------------------------------------------------
    def check_path(self, root: Path, path: str) -> Verdict | None:
        """Deny paths outside the repo and protected paths inside it."""
        p = Path(os.path.expanduser(path))
        if not p.is_absolute():
            p = root / p
        resolved = p.resolve()
        if not resolved.is_relative_to(root):
            return Verdict("deny", f"'{path}' is outside the repository")
        rel = resolved.relative_to(root).as_posix()
        for pattern in self.deny_paths:
            if fnmatch.fnmatchcase(rel, pattern):
                return Verdict("deny", f"'{rel}' is a protected path ({pattern})")
        return None

    def check_command(self, command: str) -> Verdict | None:
        hits = [r.name for r in self.rules if r.matches(command)]
        if hits:
            return Verdict("ask", "always needs confirmation: " + ", ".join(hits))
        return None

    def evaluate(self, tool: Tool, args: dict[str, Any], root: Path) -> Verdict:
        root = Path(root).resolve()
        path = args.get("path")
        if isinstance(path, str) and path:
            v = self.check_path(root, path)
            if v:
                return v
        if tool.permission is Permission.READ:
            return Verdict("allow")
        if tool.permission is Permission.EDIT:
            if self.mode in (Mode.AUTO_EDIT, Mode.AUTO):
                return Verdict("allow")
            return Verdict("ask", f"mode '{self.mode.value}' confirms every edit")
        # EXEC
        if getattr(tool, "network", False):  # fetch_url: leaves the machine, so always ask
            return Verdict("ask", f"network access: {tool.describe_call(args)}")
        v = self.check_command(str(args.get("command", "")))
        if v:
            return v
        if self.mode is Mode.AUTO:
            return Verdict("allow")
        return Verdict("ask", f"mode '{self.mode.value}' confirms every command")


# -- configuration -----------------------------------------------------------
def _rules_from(items: list[dict[str, str]]) -> list[CommandRule]:
    out = []
    for item in items:
        re.compile(item["pattern"])  # fail early on a bad regex
        out.append(CommandRule(item.get("name") or item["pattern"], item["pattern"]))
    return out


def user_config_path() -> Path:
    if os.environ.get("FORGE_CONFIG"):
        return Path(os.environ["FORGE_CONFIG"])
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "forge" / "config.toml"


def load_toml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    with path.open("rb") as f:
        return tomllib.load(f)


def load_policy(root: Path, mode: str | None = None, user_config: Path | None = None) -> Policy:
    policy = Policy()
    user = load_toml(user_config or user_config_path()).get("policy", {})
    if "mode" in user:
        policy.mode = Mode(user["mode"])
    if "confirm" in user:
        policy.rules = _rules_from(user["confirm"])  # the user may replace the defaults
    if "deny_paths" in user:
        policy.deny_paths = list(user["deny_paths"])

    repo = load_toml(Path(root) / "forge.toml").get("policy", {})
    # The repo can only tighten: extra rules and extra protected paths. Its
    # "mode" key and anything else is ignored on purpose.
    policy.rules += _rules_from(repo.get("confirm", []))
    policy.deny_paths += list(repo.get("deny_paths", []))

    if mode:
        policy.mode = Mode(mode)
    return policy


# -- the gate the agent loop calls -------------------------------------------
Approver = Callable[[Tool, dict[str, Any], str], bool]


def deny_without_terminal(tool: Tool, args: dict[str, Any], reason: str) -> bool:
    return False


class PermissionGate:
    """Connects a Policy to the agent loop and asks the user when needed."""

    def __init__(self, policy: Policy, root: Path, approver: Approver = deny_without_terminal) -> None:
        self.policy = policy
        self.root = Path(root).resolve()
        self.approver = approver
        self.log: list[tuple[str, str, str]] = []  # (tool, verdict, reason) for audits/tests

    def __call__(self, tool: Tool, args: dict[str, Any]):
        from ..agent.loop import Decision

        v = self.policy.evaluate(tool, args, self.root)
        self.log.append((tool.name, v.action, v.reason))
        if v.action == "allow":
            return Decision(True)
        if v.action == "deny":
            return Decision(False, v.reason)
        if self.approver(tool, args, v.reason):
            return Decision(True)
        return Decision(False, f"the user did not approve this ({v.reason})")

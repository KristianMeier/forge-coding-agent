"""Benchmark tasks: the built-in suite, or any directory laid out the same way.

    <suite>/<task-id>/
        task.toml     id, category, prompt, tests (unittest modules that must pass)
        repo/         what the agent starts from (visible tests included)
        hidden/       tests copied in only after the agent is done
        solution/     reference files (used by the oracle solver to check the task itself)

Grading follows SWE-bench's idea: the visible tests are restored to their
original content (so editing a test cannot make it pass), the hidden tests are
added, and the task is solved when every listed test module passes.
"""

from __future__ import annotations

import shutil
import tomllib
from dataclasses import dataclass
from pathlib import Path

BUILTIN = Path(__file__).parent / "tasks"


@dataclass
class Task:
    id: str
    category: str
    prompt: str
    tests: list[str]
    path: Path

    @property
    def repo(self) -> Path:
        return self.path / "repo"

    @property
    def hidden(self) -> Path:
        return self.path / "hidden"

    @property
    def solution(self) -> Path:
        return self.path / "solution"

    def visible_tests(self) -> list[Path]:
        return sorted(p for p in self.repo.rglob("test_*.py"))

    def copy_repo(self, dst: Path) -> Path:
        shutil.copytree(self.repo, dst)
        return dst

    def prepare_grading(self, workdir: Path) -> None:
        """Restore visible tests and add the hidden ones."""
        for src in self.visible_tests():
            target = workdir / src.relative_to(self.repo)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)
        for src in self.hidden.rglob("*.py"):
            target = workdir / src.relative_to(self.hidden)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)

    def check_command(self, python: str = "python") -> str:
        return f"{python} -m unittest -q " + " ".join(self.tests)


def load_task(path: Path) -> Task:
    with open(path / "task.toml", "rb") as f:
        data = tomllib.load(f)
    for key in ("id", "prompt", "tests"):
        if key not in data:
            raise ValueError(f"{path / 'task.toml'}: missing '{key}'")
    return Task(data["id"], data.get("category", "other"), data["prompt"], list(data["tests"]), path)


def load_suite(path: Path | None = None, only: list[str] | None = None) -> list[Task]:
    root = Path(path) if path else BUILTIN
    tasks = [load_task(p) for p in sorted(root.iterdir()) if (p / "task.toml").is_file()]
    if only:
        known = {t.id for t in tasks}
        missing = [t for t in only if t not in known]
        if missing:
            raise ValueError(f"unknown task(s): {', '.join(missing)}")
        tasks = [t for t in tasks if t.id in only]
    if not tasks:
        raise ValueError(f"no tasks found in {root}")
    return tasks

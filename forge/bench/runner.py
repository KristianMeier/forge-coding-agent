"""Run a solver over benchmark tasks and record one result line per attempt.

Each attempt gets a fresh copy of the task repo in a temporary directory and
its own sandbox. After the solver is done, the change is saved as a patch, the
visible tests are restored, the hidden tests are added, and the listed tests
run in the same kind of sandbox the agent used.

Solvers:
    agent   forge itself, with a real (or fake) model
    oracle  copies the reference solution: every task must pass (checks the tasks)
    null    changes nothing: every task must fail (checks the hidden tests bite)
"""

from __future__ import annotations

import difflib
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Protocol

from ..agent.context import ContextManager, default_budget
from ..agent.loop import Agent, RunResult
from ..agent.prompts import build_system_prompt
from ..providers.base import Provider, ProviderError
from ..sandbox.base import Executor
from ..sandbox.docker import DockerExecutor
from ..sandbox.local import LocalExecutor
from ..sandbox.policy import Mode, PermissionGate, Policy, deny_without_terminal
from ..session.store import dump_blocks
from ..tools import ToolContext, default_tools
from .suite import Task

CHECK_TIMEOUT = 120
SKIP_DIRS = {"__pycache__", ".forge", ".pytest_cache", ".git"}


@dataclass
class Record:
    label: str
    solver: str
    task: str
    category: str
    attempt: int
    resolved: bool
    status: str  # done / max_turns / error / refused / interrupted (solver status)
    model: str = ""
    effort: str = ""
    sandbox: str = ""
    error: str = ""
    turns: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float | None = None  # what the provider billed, when it says so
    peak_context: int = 0
    compactions: int = 0
    seconds: float = 0.0
    check_seconds: float = 0.0
    check_output: str = ""
    patch: str = ""
    started: float = field(default_factory=time.time)
    forge_commit: str = ""


# -- sandboxes -------------------------------------------------------------------

@dataclass
class SandboxSpec:
    kind: str = "docker"  # docker | none
    image: str | None = None

    def make(self, root: Path) -> tuple[Executor, str]:
        """An executor for ``root`` and the python command to use inside it."""
        if self.kind == "none":
            return LocalExecutor(root), f'"{Path(sys.executable).as_posix()}"'
        kw = {"image": self.image} if self.image else {}
        return DockerExecutor(root, **kw), "python"


# -- solvers ---------------------------------------------------------------------

class Solver(Protocol):
    name: str

    def solve(self, task: Task, workdir: Path, executor: Executor, transcript: Path | None) -> RunResult | None:
        ...


class NullSolver:
    name = "null"

    def solve(self, task, workdir, executor, transcript):
        return None


class OracleSolver:
    name = "oracle"

    def solve(self, task, workdir, executor, transcript):
        for src in task.solution.rglob("*"):
            if src.is_file():
                target = workdir / src.relative_to(task.solution)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, target)
        return None


@dataclass
class AgentSolver:
    """forge with a model. ``provider_factory`` is called once per attempt, so
    attempts can run in parallel threads."""

    provider_factory: Callable[[], Provider]
    effort: str = ""
    max_turns: int = 40
    budget: int | None = None
    compact_at: float = 0.8
    web: bool = False
    name: str = "agent"

    def solve(self, task, workdir, executor, transcript):
        provider = self.provider_factory()
        ctx = ToolContext(root=workdir, executor=executor)
        # Nobody is there to answer: auto mode, and whatever the policy would
        # ask about (git push, rm -rf, installs, network) is denied.
        gate = PermissionGate(Policy(mode=Mode.AUTO), workdir, deny_without_terminal)
        agent = Agent(
            provider,
            default_tools(web=self.web),
            ctx,
            system=build_system_prompt(workdir, sandbox=executor.name, network=executor.network),
            gate=gate,
            max_turns=self.max_turns,
            context=ContextManager(self.budget or default_budget(provider.model), compact_at=self.compact_at),
        )
        try:
            result = agent.run(task.prompt)
        finally:
            if transcript is not None:
                with open(transcript, "w", encoding="utf-8") as f:
                    for m in agent.messages:
                        f.write(json.dumps({"role": m.role, "content": json.loads(dump_blocks(m.content))},
                                           ensure_ascii=False) + "\n")
        return result


# -- one attempt -------------------------------------------------------------------

def _files(root: Path) -> dict[str, Path]:
    out = {}
    for p in root.rglob("*"):
        if p.is_file() and not (set(p.relative_to(root).parts) & SKIP_DIRS):
            out[p.relative_to(root).as_posix()] = p
    return out


def make_patch(before: Path, after: Path) -> str:
    a, b = _files(before), _files(after)
    chunks = []
    for rel in sorted(set(a) | set(b)):
        old = a[rel].read_text(encoding="utf-8", errors="replace").splitlines(keepends=True) if rel in a else []
        new = b[rel].read_text(encoding="utf-8", errors="replace").splitlines(keepends=True) if rel in b else []
        if old != new:
            chunks.extend(difflib.unified_diff(old, new, f"a/{rel}" if rel in a else "/dev/null",
                                               f"b/{rel}" if rel in b else "/dev/null"))
    return "".join(chunks)


def forge_commit() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=Path(__file__).parent,
                             capture_output=True, text=True, timeout=5)
        return out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def run_attempt(task: Task, solver: Solver, attempt: int, sandbox: SandboxSpec, label: str,
                model: str = "", effort: str = "", transcripts: Path | None = None) -> Record:
    rec = Record(label=label, solver=solver.name, task=task.id, category=task.category, attempt=attempt,
                 resolved=False, status="done", model=model, effort=effort, sandbox=sandbox.kind,
                 forge_commit=forge_commit())
    tmp = Path(tempfile.mkdtemp(prefix=f"forge-bench-{task.id}-"))
    workdir = task.copy_repo(tmp / "repo")
    try:
        executor, python = sandbox.make(workdir)
        try:
            start = time.monotonic()
            transcript = transcripts / f"{task.id}-{attempt}.jsonl" if transcripts else None
            try:
                result = solver.solve(task, workdir, executor, transcript)
            except ProviderError as e:
                result = None
                rec.status, rec.error = "error", str(e)
            rec.seconds = round(time.monotonic() - start, 2)
            if result is not None:
                u = result.usage
                rec.status, rec.error = result.status, result.error
                rec.turns, rec.tool_calls = result.turns, result.tool_calls
                rec.input_tokens, rec.output_tokens = u.input_tokens, u.output_tokens
                rec.cache_read_tokens, rec.cache_write_tokens = u.cache_read_input_tokens, u.cache_creation_input_tokens
                rec.cost_usd = u.cost
                rec.peak_context, rec.compactions = result.peak_context, result.compactions
            rec.patch = make_patch(task.repo, workdir)

            task.prepare_grading(workdir)
            start = time.monotonic()
            check = executor.run(task.check_command(python), timeout=CHECK_TIMEOUT)
            rec.check_seconds = round(time.monotonic() - start, 2)
            rec.resolved = check.exit_code == 0 and not check.timed_out
            out = (check.output or "").strip().splitlines()
            rec.check_output = "\n".join(out[-15:])
        finally:
            executor.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return rec


# -- the whole suite ------------------------------------------------------------------

def run_suite(tasks: list[Task], solver: Solver, out_dir: Path, *, attempts: int = 1,
              sandbox: SandboxSpec | None = None, label: str = "", model: str = "", effort: str = "",
              jobs: int = 1, meta: dict | None = None,
              on_record: Callable[[Record], None] | None = None) -> list[Record]:
    sandbox = sandbox or SandboxSpec()
    out_dir.mkdir(parents=True, exist_ok=True)
    transcripts = out_dir / "transcripts"
    transcripts.mkdir(exist_ok=True)
    (out_dir / "meta.json").write_text(json.dumps({
        "label": label, "solver": solver.name, "model": model, "effort": effort, "sandbox": sandbox.kind,
        "attempts": attempts, "tasks": [t.id for t in tasks], "started": time.time(),
        "forge_commit": forge_commit(), **(meta or {}),
    }, indent=2), encoding="utf-8")
    results_path = out_dir / "results.jsonl"
    lock = threading.Lock()
    records: list[Record] = []

    def one(job: tuple[Task, int]) -> Record:
        task, attempt = job
        rec = run_attempt(task, solver, attempt, sandbox, label, model, effort,
                          transcripts if solver.name == "agent" else None)
        with lock:
            records.append(rec)
            with open(results_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(asdict(rec), ensure_ascii=False) + "\n")
            if on_record:
                on_record(rec)
        return rec

    plan = [(t, a) for a in range(1, attempts + 1) for t in tasks]
    if jobs <= 1:
        for job in plan:
            one(job)
    else:
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            list(pool.map(one, plan))
    return sorted(records, key=lambda r: (r.task, r.attempt))


def load_records(path: Path) -> list[Record]:
    """Read results.jsonl (or a run directory containing it)."""
    path = Path(path)
    if path.is_dir():
        path = path / "results.jsonl"
    fields = Record.__dataclass_fields__
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            data = json.loads(line)
            out.append(Record(**{k: v for k, v in data.items() if k in fields}))
    return out

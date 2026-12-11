"""SWE-bench: produce predictions with forge, grade them with the official harness.

forge does not re-implement SWE-bench grading. Each instance's repository is
checked out at its base commit, the agent works on the problem statement, and
the resulting diff becomes one line of a predictions file:

    {"instance_id": "...", "model_name_or_path": "forge/<model>", "model_patch": "diff --git ..."}

Grade it with the SWE-bench harness (``pip install swebench``; needs Docker,
x86_64 and plenty of disk), e.g.::

    swebench eval SWE-bench/SWE-bench_Lite -p predictions.jsonl --run-id forge-1
    # older form: python -m swebench.harness.run_evaluation \
    #     --dataset_name SWE-bench/SWE-bench_Lite --predictions_path predictions.jsonl --run_id forge-1

The instances file is a local JSON/JSONL export of the dataset (instance_id,
repo, base_commit, problem_statement); forge downloads nothing but the git
repositories it is asked to check out.

Limit: the default sandbox image has no project dependencies and no network,
so the agent can read and edit but usually cannot run the project's tests.
Pass ``--image`` with an environment image to change that.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import time
from dataclasses import dataclass
from types import SimpleNamespace
from pathlib import Path

from .runner import AgentSolver, SandboxSpec

_NAME = re.compile(r"[A-Za-z0-9_][\w.-]*")
REQUIRED = ("instance_id", "repo", "base_commit", "problem_statement")
PROMPT = (
    "Resolve this issue in the repository. Change the source code so the problem is fixed; do not modify or add "
    "tests, they will be replaced when the fix is graded.\n\n<issue>\n{problem}\n</issue>"
)


@dataclass
class Instance:
    instance_id: str
    repo: str
    base_commit: str
    problem_statement: str


def load_instances(path: Path, ids: list[str] | None = None, limit: int | None = None) -> list[Instance]:
    text = Path(path).read_text(encoding="utf-8")
    rows = json.loads(text) if text.lstrip().startswith("[") else [json.loads(x) for x in text.splitlines() if x.strip()]
    out = []
    for row in rows:
        missing = [k for k in REQUIRED if k not in row]
        if missing:
            raise ValueError(f"instance {row.get('instance_id', '?')} is missing {', '.join(missing)}")
        # These become paths and git arguments: no "..", no leading "-" or ".".
        if (not _NAME.fullmatch(row["instance_id"]) or not re.fullmatch(rf"{_NAME.pattern}/{_NAME.pattern}", row["repo"])
                or not re.fullmatch(r"[0-9a-f]{7,40}", row["base_commit"])):
            raise ValueError(f"instance {row['instance_id']!r}: unexpected instance_id, repo or base_commit format")
        out.append(Instance(*(row[k] for k in REQUIRED)))
    if ids:
        out = [i for i in out if i.instance_id in set(ids)]
    return out[:limit] if limit else out


def _git(*args: str, cwd: Path | None = None, timeout: int = 900) -> str:
    res = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {res.stderr.strip()[-500:]}")
    return res.stdout


def _rmtree(path: Path) -> None:
    """rmtree that also removes git's read-only object files on Windows."""
    def make_writable(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)

    shutil.rmtree(path, onexc=make_writable)


def checkout(inst: Instance, cache: Path, work: Path) -> Path:
    """A clean checkout at base_commit, sharing objects with a cached mirror."""
    mirror = cache / "mirrors" / (inst.repo.replace("/", "__") + ".git")
    if not mirror.exists():
        mirror.parent.mkdir(parents=True, exist_ok=True)
        _git("clone", "--mirror", "--quiet", f"https://github.com/{inst.repo}.git", str(mirror))
    target = work / inst.instance_id
    if target.exists():
        _rmtree(target)
    _git("clone", "--shared", "--quiet", "--no-checkout", str(mirror), str(target))
    _git("checkout", "--quiet", inst.base_commit, cwd=target)
    return target


def diff(workdir: Path, base_commit: str) -> str:
    """Everything the agent changed, new files included, forge's own data excluded."""
    _git("add", "-A", "--", ".", ":(exclude).forge", cwd=workdir)
    return _git("diff", "--cached", "--binary", base_commit, cwd=workdir)


@dataclass
class Prediction:
    instance_id: str
    model_name_or_path: str
    model_patch: str
    status: str = ""
    turns: int = 0
    seconds: float = 0.0
    error: str = ""


def predict(instances: list[Instance], solver: AgentSolver, sandbox: SandboxSpec, out_dir: Path,
            model_name: str, cache: Path, on_done=None) -> Path:
    """Run forge on every instance and append to out_dir/predictions.jsonl
    (instances already in the file are skipped, so an interrupted run resumes)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    preds_path = out_dir / "predictions.jsonl"
    done = set()
    if preds_path.exists():
        done = {json.loads(x)["instance_id"] for x in preds_path.read_text(encoding="utf-8").splitlines() if x}
    work = out_dir / "work"
    (out_dir / "transcripts").mkdir(exist_ok=True)
    for inst in instances:
        if inst.instance_id in done:
            continue
        pred = Prediction(inst.instance_id, model_name, "")
        start = time.monotonic()
        workdir = None
        try:
            workdir = checkout(inst, cache, work)
            executor, _ = sandbox.make(workdir)
            try:
                task = SimpleNamespace(prompt=PROMPT.format(problem=inst.problem_statement))
                result = solver.solve(task, workdir, executor, out_dir / "transcripts" / f"{inst.instance_id}.jsonl")
            finally:
                executor.close()
            pred.status, pred.turns, pred.error = result.status, result.turns, result.error
            pred.model_patch = diff(workdir, inst.base_commit)
        except Exception as e:  # noqa: BLE001 - one broken instance must not stop the run
            pred.status, pred.error = "error", f"{type(e).__name__}: {e}"
        finally:
            pred.seconds = round(time.monotonic() - start, 1)
            if workdir is not None:
                try:
                    _rmtree(workdir)
                except OSError as e:  # leftover files are a nuisance, not a failed instance
                    pred.error = pred.error or f"could not remove checkout: {e}"
        with open(preds_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(pred.__dict__, ensure_ascii=False) + "\n")
        if on_done:
            on_done(pred)
    return preds_path


def eval_command(preds: Path, dataset: str = "SWE-bench/SWE-bench_Lite", run_id: str = "forge") -> str:
    return f"swebench eval {dataset} -p {preds.as_posix()} --run-id {run_id}"


def read_harness_report(path: Path) -> dict[str, int]:
    """Counts from the harness's results.json. The key names are read
    defensively: the published docs do not pin them down."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    out: dict[str, int] = {}
    for name in ("total", "submitted", "completed", "resolved", "unresolved", "empty_patch", "error"):
        for key in (f"{name}_instances", f"{name}_ids", name):
            if key in data:
                value = data[key]
                out[name] = len(value) if isinstance(value, list) else int(value)
                break
    if "resolved" not in out:
        raise ValueError(f"{path}: no resolved count found (keys: {', '.join(sorted(data))})")
    return out

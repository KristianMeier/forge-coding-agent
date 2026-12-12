import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from forge.sandbox.local import LocalExecutor
from forge.tools import ToolContext

FIXTURES = Path(__file__).parent / "fixtures"
# The interpreter running the tests, in a form Git Bash and POSIX shells accept.
PY = Path(sys.executable).as_posix()


@pytest.fixture(autouse=True)
def no_real_keys(monkeypatch):
    """The developer's own .env must never reach a test: a key in it would cost money."""
    monkeypatch.setattr("forge.env.env_files", lambda: [])
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A fresh copy of the buggy fixture repo."""
    dst = tmp_path / "repo"
    shutil.copytree(FIXTURES / "buggy_calc", dst)
    return dst


@pytest.fixture
def ctx(repo: Path) -> ToolContext:
    return ToolContext(root=repo, executor=LocalExecutor(repo))


def run_pytest(repo: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=repo,
                          capture_output=True, text=True)

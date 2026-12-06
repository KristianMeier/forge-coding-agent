"""Docker sandbox. Command-line shape is tested always; real containers only with a running daemon."""

from __future__ import annotations

import pytest

from forge.sandbox.docker import WORKDIR, DockerExecutor, docker_available


def test_run_args_isolate_by_default(repo):
    args = DockerExecutor(repo).run_args()
    assert args[args.index("--network") + 1] == "none"
    mounts = [args[i + 1] for i, a in enumerate(args) if a in ("--mount", "-v", "--volume")]
    assert mounts == [f"type=bind,source={repo.resolve()},target={WORKDIR}"]  # the repo and nothing else
    assert "no-new-privileges" in args and "--pids-limit" in args and "--memory" in args
    assert "--privileged" not in args


def test_network_can_be_enabled(repo):
    args = DockerExecutor(repo, network=True).run_args()
    assert args[args.index("--network") + 1] == "bridge"


def test_exec_kills_inside_container_on_timeout(repo):
    ex = DockerExecutor(repo)
    args = ex.exec_args("sleep 100", timeout=5)
    assert args[:4] == ["docker", "exec", "-i", ex.container]
    assert "timeout --signal=KILL 5s bash -c 'sleep 100'" in args[-1]


# -- real containers --------------------------------------------------------------
needs_docker = pytest.mark.skipif(not docker_available(), reason="Docker daemon is not running")


@pytest.fixture
def sandbox(repo):
    ex = DockerExecutor(repo)
    yield ex
    ex.close()


@pytest.mark.docker
@needs_docker
def test_commands_run_in_container_with_repo_mounted(sandbox, repo):
    r = sandbox.run("pwd && ls && echo made > from_container.txt", timeout=60)
    assert r.exit_code == 0, r.output
    assert r.output.splitlines()[0] == WORKDIR and "stats.py" in r.output
    assert (repo / "from_container.txt").read_text().strip() == "made"


@pytest.mark.docker
@needs_docker
def test_container_cannot_write_to_host_outside_repo(sandbox, repo):
    # Inside the container ".." from /workspace is the container's own root, not the host.
    r = sandbox.run("echo pwned > ../escape.txt && echo pwned > /tmp/escape.txt && echo ok", timeout=60)
    assert r.exit_code == 0, r.output
    assert not (repo.parent / "escape.txt").exists()
    # The only host directory visible in the container is the repo.
    mounts = sandbox.run("cat /proc/mounts", timeout=60).output
    assert WORKDIR in mounts and str(repo.parent) not in mounts


@pytest.mark.docker
@needs_docker
def test_network_is_off_by_default(sandbox):
    r = sandbox.run("python -c \"import socket; socket.create_connection(('1.1.1.1', 53), timeout=3)\"", timeout=60)
    assert r.exit_code != 0


@pytest.mark.docker
@needs_docker
def test_timeout_kills_command(sandbox):
    r = sandbox.run("sleep 30", timeout=2)
    assert r.timed_out

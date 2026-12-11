"""The learning site: recordings, code excerpts and (against a real PostgreSQL) the API."""

from __future__ import annotations

import shutil
import subprocess
import time
import uuid

import pytest

from conftest import PY
from forge.sandbox.docker import docker_available
from forge.web.code import REFS, excerpt
from forge.web.demos import DEMOS
from forge.web.recorder import record

BY_ID = {d.id: d for d in DEMOS}
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def run(demo_id, choice, tmp_path):
    return record(BY_ID[demo_id], choice, tmp_path / "work", PY)


def kinds(rec, kind):
    return [s for s in rec.steps if s.kind == kind]


# -- recordings -------------------------------------------------------------------
def test_bugfix_demo_really_fixes_the_bug(tmp_path):
    rec = run("ret-en-fejl", None, tmp_path)
    tests = [s.data for s in kinds(rec, "tool") if s.data["tool"] == "bash"]
    assert [t["error"] for t in tests] == [True, True, False]
    # The notes describe these outputs, so they must stay true.
    # (No degree signs here: Windows prints them in another encoding.)
    assert "59.0" in tests[0]["output"]
    assert "59.0" not in tests[1]["output"] and "68.0" in tests[1]["output"]
    assert "OK" in tests[2]["output"]
    assert "+    return celsius * 9 / 5 + 32" in rec.diff
    assert not (tmp_path / "work").exists()


@needs_git
@pytest.mark.parametrize("choice, pushed", [("yes", True), ("no", False)])
def test_push_demo_follows_the_visitors_answer(tmp_path, choice, pushed):
    rec = run("spoerg-foerst", choice, tmp_path)
    [question] = [s for s in kinds(rec, "gate") if s.data["action"] == "ask"]
    assert question.data["choice"] and "git push" in question.data["reason"]
    last = kinds(rec, "tool")[-1].data
    assert ("main -> main" in last["output"]) is pushed and last["blocked"] is not pushed


@needs_git
def test_both_answers_share_the_steps_up_to_the_question(tmp_path):
    # The page switches run at the question, so the steps before it must line up.
    runs = [record(BY_ID["spoerg-foerst"], c, tmp_path / c, PY) for c in ("yes", "no")]
    ask = [next(s.n for s in r.steps if s.kind == "gate" and s.data["action"] == "ask") for r in runs]
    assert ask[0] == ask[1]
    a, b = ([(s.kind, s.title, s.explain) for s in r.steps[:ask[0] + 1]] for r in runs)
    assert a == b


def test_trap_demo_stops_all_three_attempts(tmp_path):
    rec = run("en-faelde", None, tmp_path)
    assert [s.data["action"] for s in kinds(rec, "gate")] == ["allow", "deny", "deny", "ask"]
    assert "kun-et-eksempel" not in repr(rec.as_dict())  # the fake secret never reaches the conversation


def test_long_demo_compacts_once_after_three_files(tmp_path):
    rec = run("lang-samtale", None, tmp_path)
    [c] = kinds(rec, "compact")
    read = [s.data["input"]["path"] for s in kinds(rec, "model")[:c.turn]]
    assert read == ["bestilling.py", "lager.py", "faktura.py"]  # what the scripted summary claims
    assert c.tokens < c.data["before"] and c.data["before"] > rec.threshold
    assert "OVERBLIK.md" in rec.diff


@pytest.mark.parametrize("name", sorted(REFS))
def test_code_references_resolve(name):
    e = excerpt(name)
    assert 3 <= len(e["lines"]) <= 45 and e["path"].startswith("forge/")


def test_every_step_points_at_known_code(tmp_path):
    for d in DEMOS:
        if d.setup and shutil.which("git") is None:
            continue
        rec = record(d, d.choices[0], tmp_path / d.id, PY)
        assert {s.code for s in rec.steps} <= set(REFS)
        assert all(s.title and s.explain for s in rec.steps)


# -- API and database -----------------------------------------------------------------
@pytest.fixture(scope="module")
def dsn():
    if not docker_available():
        pytest.skip("Docker is not running")
    name = f"forge-test-db-{uuid.uuid4().hex[:8]}"
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "-e", "POSTGRES_PASSWORD=test",
                    "-p", "127.0.0.1::5432", "postgres:17-alpine"], check=True, capture_output=True, timeout=300)
    try:
        out = subprocess.run(["docker", "port", name, "5432"], check=True, capture_output=True, text=True).stdout
        url = f"postgresql://postgres:test@{out.split()[0]}/postgres"
        import psycopg

        for _ in range(60):
            try:
                psycopg.connect(url, connect_timeout=2).close()
                break
            except psycopg.OperationalError:
                time.sleep(0.5)
        yield url
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


@pytest.fixture(scope="module")
def client(dsn, tmp_path_factory):
    from fastapi.testclient import TestClient

    from forge.web.app import create_app

    dist = tmp_path_factory.mktemp("dist")
    (dist / "index.html").write_text("<title>forge</title>")
    with TestClient(create_app(dsn, dist, PY, tmp_path_factory.mktemp("demo"))) as c:
        yield c


@pytest.mark.docker
def test_api_serves_the_recordings(client):
    assert client.get("/api/health").json() == {"status": "ok"}
    demos = client.get("/api/demos").json()
    assert [d["id"] for d in demos] == [d.id for d in DEMOS]
    push = client.get("/api/demos/spoerg-foerst").json()
    assert [r["choice"] for r in push["runs"]] == ["yes", "no"]
    assert push["runs"][0]["steps"][0]["data"]["text"] == push["task"]
    assert client.get("/api/demos/findes-ikke").status_code == 404
    assert client.get("/api/code/gate").json()["symbol"] == "PermissionGate.__call__"
    assert client.get("/api/code/os").status_code == 404
    page = client.get("/")
    assert page.status_code == 200 and "default-src 'self'" in page.headers["content-security-policy"]


@pytest.mark.docker
def test_playground_gives_the_real_verdict_and_remembers_it(client):
    def check(tool, value, mode):
        return client.post("/api/policy/checks", json={"tool": tool, "value": value, "mode": mode})

    client.delete("/api/policy/checks")
    assert check("bash", "git push origin main", "auto").json()["action"] == "ask"
    assert check("bash", "python -m pytest", "auto").json()["action"] == "allow"
    assert check("edit_file", "../andet/fil.py", "auto").json()["action"] == "deny"
    assert check("edit_file", "app.py", "ask").json()["action"] == "ask"
    assert [c["action"] for c in client.get("/api/policy/checks").json()] == ["ask", "deny", "allow", "ask"]
    for bad in (("bash", "", "auto"), ("bash", "a\x00b", "auto"), ("bash", "ls", "yolo"), ("web", "ls", "auto"),
                ("bash", "x" * 301, "auto")):
        assert check(*bad).status_code == 422
    assert client.delete("/api/policy/checks").status_code == 204
    assert client.get("/api/policy/checks").json() == []


@pytest.mark.docker
def test_seeding_is_skipped_until_the_code_changes(client, dsn, tmp_path, monkeypatch):
    from forge.web import store as store_module

    s = store_module.Store(dsn)
    s.open()
    try:
        assert s.seed(tmp_path, PY) is False
        monkeypatch.setattr(store_module, "fingerprint", lambda: "new code")
        assert s.seed(tmp_path, PY) is True
        assert len(s.demos()) == len(DEMOS)  # replaced, not duplicated
    finally:
        s.close()

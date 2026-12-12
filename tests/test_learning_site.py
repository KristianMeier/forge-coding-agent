"""The learning site: recordings, code excerpts, the database and the API."""

from __future__ import annotations

import shutil

import pytest

from conftest import PY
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
def database(tmp_path_factory):
    return tmp_path_factory.mktemp("data") / "new-folder" / "forge.db"


@pytest.fixture(scope="module")
def client(database, tmp_path_factory):
    from fastapi.testclient import TestClient

    from forge.web.app import create_app

    dist = tmp_path_factory.mktemp("dist")
    (dist / "index.html").write_text("<title>forge</title>")
    with TestClient(create_app(database, dist, PY, tmp_path_factory.mktemp("demo"))) as c:
        yield c


@needs_git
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


@needs_git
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


@needs_git
def test_seeding_is_skipped_until_the_code_changes(client, database, tmp_path, monkeypatch):
    from forge.web import store as store_module

    s = store_module.Store(database)
    s.open()
    client.post("/api/policy/checks", json={"tool": "bash", "value": "ls", "mode": "auto"})
    assert s.seed(tmp_path, PY) is False
    monkeypatch.setattr(store_module, "fingerprint", lambda: "new code")
    assert s.seed(tmp_path, PY) is True
    assert len(s.demos()) == len(DEMOS)  # replaced, not duplicated
    assert [c["value"] for c in s.checks()] == ["ls"]  # the visitor's own data stays
    with s._db() as db:  # and no steps are left behind from the old recordings
        assert db.execute("SELECT count(*) AS n FROM steps WHERE run_id NOT IN (SELECT id FROM runs)").fetchone()["n"] == 0


@needs_git
def test_the_database_is_one_file_that_can_be_committed(client, database):
    client.post("/api/policy/checks", json={"tool": "bash", "value": "ls", "mode": "auto"})
    assert [p.name for p in database.parent.iterdir()] == ["forge.db"]


@needs_git
def test_cleared_attempts_are_gone_from_the_file(client, database):
    client.post("/api/policy/checks", json={"tool": "bash", "value": "echo noget-privat", "mode": "auto"})
    assert b"noget-privat" in database.read_bytes()
    client.delete("/api/policy/checks")
    assert b"noget-privat" not in database.read_bytes()


def test_fingerprint_ignores_windows_line_endings(tmp_path, monkeypatch):
    from forge.web import store as store_module

    monkeypatch.setattr(store_module, "PACKAGE", tmp_path)
    (tmp_path / "a.py").write_bytes(b"x = 1\n")
    unix = store_module.fingerprint()
    (tmp_path / "a.py").write_bytes(b"x = 1\r\n")
    assert store_module.fingerprint() == unix

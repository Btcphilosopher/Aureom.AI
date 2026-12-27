"""The HTTP interface: who may use it, and that it never loses or overwrites anybody's work."""

import json
import time

import pytest
from conftest import NETWORK
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from genii_code.api.app import create_app, token_for
from genii_code.project.project import Project


@pytest.fixture
def client(settings, engine):
    with TestClient(create_app(settings, engine), headers={"Authorization": f"Bearer {token_for(settings)}"}) as made:
        yield made


@pytest.fixture
def plain(engine, settings):
    """A project without a build, for everything that only concerns files."""
    project = Project.create("notes", settings)
    engine.store.add_project("notes", "Notes")
    (project.repo / "a.py").write_text("def first():\n    return 1\n")
    (project.repo / "b.py").write_text("from a import first\n")
    return project


def finish(client, job_id, *, answer=None):
    for _ in range(600):
        job = client.get(f"/api/jobs/{job_id}").json()
        for approval in job["approvals"]:
            if approval["status"] == "pending" and answer is not None:
                client.post(f"/api/approvals/{approval['id']}", json={"approved": answer})
        if job["status"] not in ("queued", "running", "waiting"):
            return job
        time.sleep(0.1)
    raise AssertionError("The job did not finish.")


# --------------------------------------------------------------------------- access


def test_only_the_owner_of_the_token_gets_in(client):
    assert client.get("/api/state").status_code == 200
    for headers in ({"Authorization": "Bearer wrong"}, {"Authorization": ""}, {"Authorization": "Bearer "}):
        assert client.get("/api/state", headers=headers).status_code == 401
    token = client.headers["authorization"]
    assert client.get("/api/state", headers={"Authorization": token, "Host": "evil.example"}).status_code == 403  # DNS rebinding
    assert client.get("/api/state", headers={"Authorization": token, "Origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/state", headers={"Authorization": token, "Origin": "http://testserver"}).status_code == 200
    assert "default-src" in client.get("/api/state").headers["content-security-policy"]


def test_the_token_is_private(settings):
    token = token_for(settings)
    assert len(token) >= 32 and token_for(settings) == token
    kept = [p for p in settings.home.rglob("*") if p.is_file() and p.stat().st_size < 1000 and token.encode() in p.read_bytes()]
    assert kept and all(p.stat().st_mode & 0o077 == 0 for p in kept)


def test_websockets_need_the_token(client, settings, plain):
    for path in ("/api/events", "/api/projects/notes/terminal"):
        for protocols in (None, ["genii"], ["genii", "wrong"]):
            with pytest.raises(WebSocketDisconnect), client.websocket_connect(path, subprotocols=protocols) as socket:
                socket.receive()
        with pytest.raises(WebSocketDisconnect), client.websocket_connect(path, subprotocols=["genii", token_for(settings)], headers={"origin": "https://evil.example"}) as socket:
            socket.receive()


# --------------------------------------------------------------------------- files


def test_an_edit_never_overwrites_a_newer_version(client, plain):
    opened = client.get("/api/projects/notes/file", params={"path": "a.py"}).json()
    assert opened["symbols"][0]["name"] == "first"
    (plain.repo / "a.py").write_text("# changed by somebody else\n")
    save = {"files": [{"path": "a.py", "content": "mine\n", "base_sha": opened["sha"]}, {"path": "b.py", "content": "mine too\n", "base_sha": client.get("/api/projects/notes/file", params={"path": "b.py"}).json()["sha"]}]}
    assert client.put("/api/projects/notes/files", json=save).status_code == 409
    assert (plain.repo / "a.py").read_text() == "# changed by somebody else\n" and (plain.repo / "b.py").read_text() == "from a import first\n"  # all or nothing
    save["files"][0]["base_sha"] = client.get("/api/projects/notes/file", params={"path": "a.py"}).json()["sha"]
    assert client.put("/api/projects/notes/files", json=save).status_code == 200 and (plain.repo / "a.py").read_text() == "mine\n"
    # Creating a file that is already there is a conflict as well.
    assert client.put("/api/projects/notes/files", json={"files": [{"path": "a.py", "content": "x"}]}).status_code == 409


@pytest.mark.parametrize("path", ["../x", "/etc/passwd", ".git/config", "a/../../x", ""])
def test_paths_stay_inside_the_project(client, plain, path):
    assert client.get("/api/projects/notes/file", params={"path": path}).status_code == 422
    assert client.put("/api/projects/notes/files", json={"files": [{"path": path, "content": "x"}]}).status_code == 422
    assert client.get("/api/projects/notes/preview", params={"path": path}).status_code in (404, 422)
    assert client.get("/api/projects/notes/git/file", params={"path": path}).status_code == 422
    assert client.request("DELETE", "/api/projects/notes/files", json={"path": path, "base_sha": "0"}).status_code in (409, 422)


def test_unknown_projects_and_names(client):
    for slug in ("none", "..", "%2e%2e", "a%2fb"):
        assert client.get(f"/api/projects/{slug}/files").status_code in (404, 422)


def test_deleting_can_be_undone(client, plain):
    sha = client.get("/api/projects/notes/file", params={"path": "a.py"}).json()["sha"]
    assert client.request("DELETE", "/api/projects/notes/files", json={"path": "a.py", "base_sha": "0" * 40}).status_code == 409
    assert client.request("DELETE", "/api/projects/notes/files", json={"path": "a.py", "base_sha": sha}).status_code == 200 and not (plain.repo / "a.py").exists()
    checkpoint = client.get("/api/projects/notes").json()["checkpoints"][0]
    assert client.post("/api/projects/notes/git/restore", json={"checkpoint": checkpoint["id"]}).json()["restored"] == ["a.py"]
    assert (plain.repo / "a.py").exists()
    assert client.post("/api/projects/notes/git/restore", json={"checkpoint": "0" * 40}).status_code == 404


def test_search_symbols_and_version_control(client, plain):
    assert [(h["path"], h["line"]) for h in client.post("/api/projects/notes/search", json={"query": "FIRST"}).json()] == [("a.py", 1), ("b.py", 1)]
    assert client.post("/api/projects/notes/search", json={"query": "FIRST", "case": True}).json() == []
    assert len(client.post("/api/projects/notes/search", json={"query": r"def \w+", "regex": True, "glob": "*.py"}).json()) == 1
    assert client.post("/api/projects/notes/search", json={"query": "(", "regex": True}).status_code == 422
    assert client.get("/api/projects/notes/symbols", params={"query": "fir"}).json()[0]["name"] == "first"
    assert client.post("/api/projects/notes/git/branch", json={"name": "x", "create": True}).status_code == 422  # nothing to branch from yet
    commit = client.post("/api/projects/notes/git/commit", json={"message": "Start"}).json()["id"]
    state = client.get("/api/projects/notes/git").json()
    assert state["log"][0]["id"] == commit and client.get(f"/api/projects/notes/git/commits/{commit}").status_code == 200
    assert client.get("/api/projects/notes/git/commits/--help").status_code == 422
    (plain.repo / "a.py").write_text("changed\n")
    assert client.get("/api/projects/notes/git/file", params={"path": "a.py"}).json()["content"].startswith("def first")
    assert client.post("/api/projects/notes/git/branch", json={"name": "topic", "create": True}).json() == {"branch": "topic"}


def test_policies(client, plain):
    put = lambda body: client.put("/api/projects/notes/policy", json=body).status_code  # noqa: E731
    assert put({"apply_changes": "ask"}) == 200 and put({"commit": "deny"}) == 200
    assert put({"commit": "allow"}) == 422 and put({"deploy": "ask"}) == 422 and put({"commit": "maybe"}) == 422


def test_a_project_is_deleted_only_by_name(client, plain, settings):
    assert client.delete("/api/projects/notes").status_code == 422 and plain.repo.exists()
    assert client.delete("/api/projects/notes", params={"confirm": "notes"}).status_code == 200
    assert not (settings.projects_dir / "notes").exists() and client.get("/api/projects").json() == []


# --------------------------------------------------------------------------- jobs, live


@pytest.mark.toolchain("gcc", "cmake", "ninja")
def test_a_job_over_http(client, settings, engine):
    with client.websocket_connect("/api/events", subprotocols=["genii", token_for(settings)]) as socket:
        assert socket.receive_json()["type"] == "hello"
        job = client.post("/api/jobs", json={"instruction": NETWORK}).json()
        types = []
        while "job.finished" not in types:
            event = socket.receive_json()
            types.append(event["type"])
            if event["type"] == "approval.requested":
                pending = client.get("/api/approvals").json()
                assert [a["id"] for a in pending] == [event["data"]["approval"]["id"]]
                assert client.post(f"/api/approvals/{pending[0]['id']}", json={"approved": True}).status_code == 200
                assert client.post(f"/api/approvals/{pending[0]['id']}", json={"approved": False}).status_code == 409  # answered once
        assert {"step.started", "exec.started", "exec.output", "exec.finished", "tests.finished", "project.created"} <= set(types)
    done = finish(client, job["id"])
    slug = done["project"]
    assert done["status"] == "completed"
    assert {e["type"] for e in client.get(f"/api/jobs/{job['id']}/events").json()} >= {"step.finished", "job.finished"}
    base = f"/api/projects/{slug}"
    assert client.get(base).json()["evidence"][0]["levels"]["tested"]["state"] == "proven"
    origins = {f["path"]: f["origin"] for f in client.get(f"{base}/files").json()}
    assert origins["c/src/random.c"] == "generated" and origins["genii.json"] == "maintained"
    report = client.get(f"{base}/tests").json()[0]
    assert report["passed"] >= 4 and report["failed"] == 0
    execution = next(e for e in client.get(f"{base}/executions").json() if "ctest" in e["command"])
    assert "output" not in execution and "tests passed" in client.get(f"/api/executions/{execution['id']}").json()["output"]
    graph = client.get(f"{base}/graph").json()
    assert any(e["kind"] == "imports" or e["kind"] == "references" for e in graph["edges"]) and graph["mermaid"]["files"]
    assert client.get(f"{base}/sbom").json()["bomFormat"] == "CycloneDX"
    assert client.get(f"{base}/export").status_code == 404
    # The state before the project existed is no place to return to.
    assert all(c["instruction"] for c in client.get(base).json()["checkpoints"])
    exported = finish(client, client.post("/api/jobs", json={"instruction": "Export the complete source repository.", "project": slug}).json()["id"], answer=True)
    archive = client.get(f"{base}/export")
    assert exported["status"] == "completed" and archive.content[:2] == b"PK"
    # While a job holds the project, direct changes are refused.
    lock = engine.lock(slug)
    with lock:
        assert client.put(f"{base}/files", json={"files": [{"path": "n.txt", "content": "x"}]}).status_code == 409
    assert client.put(f"{base}/files", json={"files": [{"path": "n.txt", "content": "x"}]}).status_code == 200


def test_bad_jobs(client):
    assert client.post("/api/jobs", json={"instruction": ""}).status_code == 422
    assert client.post("/api/jobs", json={"instruction": "x", "project": "none"}).status_code in (404, 422)
    assert client.get("/api/jobs/none").status_code == 404 and client.post("/api/jobs/none/cancel").status_code == 409
    assert client.post("/api/approvals/none", json={"approved": True}).status_code == 404 and client.get("/api/executions/none").status_code == 404


@pytest.mark.toolchain()
def test_the_terminal_is_a_real_shell_in_the_sandbox(client, settings, plain):
    with client.websocket_connect("/api/projects/notes/terminal", subprotocols=["genii", token_for(settings)]) as socket:
        socket.send_text(json.dumps({"columns": 100, "rows": 30}))
        socket.send_bytes(b"echo $((6*7)); ls; touch .git/x; (exec 3<>/dev/tcp/1.1.1.1/53) 2>&1; stty size; exit\n")
        output = b""
        while True:
            message = socket.receive()
            if message.get("text"):
                assert "exit" in json.loads(message["text"])
                break
            output += message.get("bytes") or b""
    text = output.decode()
    assert "42" in text and "a.py" in text and "30 100" in text and "Read-only" in text and "unreachable" in text.lower()
    assert not (plain.repo / ".git/x").exists()

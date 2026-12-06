from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from backend import platform_core as core, projects


def auth(name, key=None):
    headers = {"Authorization": f"Bearer dev-{name}"}
    if key:
        headers["Idempotency-Key"] = key
    return headers


def test_projects_are_workspace_scoped_and_claim_is_atomic(tmp_path, monkeypatch):
    engine = core.make_engine(f"sqlite:///{tmp_path}/projects.db")
    core.Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setenv("AGENTOS_DEMO", "1")
    app = FastAPI()
    app.include_router(projects.router, prefix="/api")

    def db():
        with sessions() as session:
            yield session

    app.dependency_overrides[core.db] = db
    with TestClient(app) as client:
        url = "/api/projects"
        request = {"headers": auth("alice", "project-key"), "json": {"name": "共享项目"}}
        project = client.post(url, **request)
        assert project.status_code == 201
        assert client.post(url, **request).json()["id"] == project.json()["id"]
        assert client.post(url, headers=request["headers"], json={"name": "其他内容"}).status_code == 409
        path = url + "/" + project.json()["id"]
        assert client.get(path, headers=auth("bob")).status_code == 404
        assert (
            client.post(path + "/tasks", headers=auth("bob"), json={"title": "越权"}).status_code == 404
        )
        task = client.post(path + "/tasks", headers=auth("alice"), json={"title": "核对"}).json()
        item = path + "/tasks/" + task["id"]
        change = {"assignment": "claim", "revision": 1}

        def claim(name):
            return client.patch(item, headers=auth(name), json=change)

        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = list(pool.map(claim, ["alice", "reviewer"]))
        assert sorted(response.status_code for response in attempts) == [200, 409]
        saved = next(response.json() for response in attempts if response.status_code == 200)
        other = "reviewer" if saved["assignee_id"] == "alice" else "alice"
        update = {"status": "done", "revision": saved["revision"]}
        assert client.patch(item, headers=auth(other), json=update).status_code == 403
        assert client.patch(item, headers=auth("bob"), json=update).status_code == 404
        assert (
            client.patch(item, headers=auth(saved["assignee_id"]), json=update).json()["status"]
            == "done"
        )
        assert client.get(path, headers=auth(other)).json()["tasks"][0]["status"] == "done"

    with sessions() as session:
        actions = list(session.scalars(select(core.AuditEntry.action)))
        assert sorted(actions) == ["project.create", "task.claim", "task.create", "task.status"]
    engine.dispose()

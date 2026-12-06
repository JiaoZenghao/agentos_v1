import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from backend import platform_core as core
from backend import workflows as flow
from backend.knowledge import Chunk, Document, Version

GRAPH = {
    "nodes": [
        {"id": t, "type": t} for t in ["input", "retrieval", "condition", "agent", "human", "output"]
    ],
    "edges": [
        {"source": "input", "target": "retrieval"},
        {"source": "retrieval", "target": "condition"},
        {"source": "condition", "target": "agent", "when": "true"},
        {"source": "condition", "target": "output", "when": "false"},
        {"source": "agent", "target": "human"},
        {"source": "human", "target": "output"},
    ],
}


def auth(user, key=None):
    headers = {"Authorization": f"Bearer dev-{user}"}
    if key:
        headers["Idempotency-Key"] = key
    return headers


@pytest.fixture
def canvas(tmp_path, monkeypatch):
    engine = core.make_engine(f"sqlite:///{tmp_path}/flow.db")
    sessions = sessionmaker(engine, expire_on_commit=False)
    core.Base.metadata.create_all(engine)
    monkeypatch.setenv("AGENTOS_DEMO", "1")
    app = FastAPI()
    app.include_router(flow.router, prefix="/api")

    def db():
        with sessions() as session:
            yield session

    app.dependency_overrides[core.db] = db
    client = TestClient(app)
    with client:
        yield client, sessions
    engine.dispose()


def publish(client, graph=GRAPH):
    res = client.post("/api/workflows", headers=auth("admin"), json={"name": "材料复核", "graph": graph})
    assert res.status_code == 201, res.text
    return res.json()["id"]


def insert_evidence(session, visibility):
    scope = {"tenant_id": "acme", "workspace_id": "finance"}
    doc = Document(
        id="doc", **scope, title="policy.txt", owner_id="alice", active_version=1, visibility=visibility
    )
    version = Version(
        id="v1",
        **scope,
        document_id="doc",
        owner_id="alice",
        number=1,
        filename="policy.txt",
        digest="0" * 64,
        storage_key="key",
        status="completed",
    )
    chunk = Chunk(
        id="chunk", **scope, version_id="v1", ordinal=1, location="第 1 段", text="差旅报销需要审批"
    )
    session.add_all([doc, version, chunk])


def test_graph_validation(canvas):
    client, _ = canvas

    def status(graph):
        return client.post(
            "/api/workflows", headers=auth("admin"), json={"name": "test", "graph": graph}
        ).status_code

    assert status({**GRAPH, "edges": GRAPH["edges"][:-1]}) == 422
    assert (
        status({**GRAPH, "edges": [*GRAPH["edges"][:-1], {"source": "human", "target": "agent"}]}) == 422
    )
    assert status({**GRAPH, "nodes": [*GRAPH["nodes"], {"id": "code", "type": "exec"}]}) == 422
    assert (
        client.post(
            "/api/workflows", headers=auth("alice"), json={"name": "noversion", "graph": GRAPH}
        ).status_code
        == 403
    )
    publish(client)
    assert len(client.get("/api/workflows", headers=auth("alice")).json()) == 1
    assert client.get("/api/workflows", headers=auth("bob")).json() == []


@pytest.mark.parametrize("visibility", ["workspace", "private"])
def test_native_agno_graph_scoped_review(canvas, monkeypatch, visibility):
    client, sessions = canvas
    with sessions.begin() as session:
        insert_evidence(session, visibility)
    calls = []

    def answer(question, evidence, **ctx):
        calls.append(ctx["user_id"])
        return evidence[0]["text"], {"input_tokens": 5, "output_tokens": 3}

    monkeypatch.setattr(flow, "answer_question", answer)
    version = publish(client)
    start = lambda: client.post(
        f"/api/workflows/{version}/runs", json={"input": "差旅"}, headers=auth("alice", "once")
    )
    item = start().json()
    assert item["status"] == "waiting" and item["node_id"] == "human", item
    assert item["output"] == "差旅报销需要审批" and calls == ["alice"]
    assert start().json()["id"] == item["id"] and calls == ["alice"]
    path = "/api/workflow-runs/" + item["id"]
    assert client.get(path, headers=auth("bob")).status_code == 404
    assert client.get("/api/workflow-runs", headers=auth("reviewer")).json()[0]["id"] == item["id"]
    assert (
        client.post(
            path + "/review", headers=auth("alice"), json={"approve": True, "node_id": "human"}
        ).status_code
        == 403
    )
    reviewed = client.get(path, headers=auth("reviewer")).json()
    approval = client.post(
        path + "/review", headers=auth("reviewer"), json={"approve": True, "node_id": "human"}
    )
    if visibility == "private":
        assert reviewed["redacted"] and not reviewed["output"] and not reviewed["evidence"]
        assert approval.status_code == 403
        rejected = client.post(
            path + "/review", headers=auth("reviewer"), json={"approve": False, "node_id": "human"}
        )
        assert rejected.json()["status"] == "rejected"
    else:
        assert approval.json()["status"] == "completed"
        assert approval.json()["output"] == "差旅报销需要审批"
        with sessions() as session:
            assert session.scalar(select(func.count()).select_from(core.PlatformRun)) == 1
            run = session.get(core.PlatformRun, item["id"])
            assert (run.release_id, run.output_tokens) == ("builtin-v1", 3)


def test_false_branch_skips_agent_and_review(canvas):
    client, _ = canvas
    version = publish(client)
    res = client.post(
        f"/api/workflows/{version}/runs", headers=auth("alice", "none"), json={"input": "无语料"}
    )
    item = res.json()
    assert item["status"] == "completed", item
    assert "没有足够证据" in item["output"]
    assert [step["type"] for step in item["trace"]] == ["input", "retrieval", "condition", "output"]

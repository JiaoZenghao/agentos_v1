import json
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from backend import indexing, knowledge as kb, platform_core as core, runtime_client


def auth(user):
    return {"Authorization": f"Bearer dev-{user}"}


@pytest.fixture
def desk(tmp_path, monkeypatch):
    engine = core.make_engine(f"sqlite:///{tmp_path}/test.db")
    core.Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(core, "SessionLocal", sessions)
    monkeypatch.setattr(core, "WorkerSessionLocal", sessions)
    monkeypatch.setenv("AGENTOS_DEMO", "1")
    monkeypatch.setenv("OBJECT_STORE", "local")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("EMBEDDING_BASE_URL", raising=False)
    monkeypatch.delenv("RERANK_URL", raising=False)

    def answer(question, evidence, **ctx):
        yield evidence[0]["text"]
        yield " [1]"
        yield {"input_tokens": 17, "output_tokens": 8}

    monkeypatch.setattr(runtime_client, "stream_answer", answer)
    app = FastAPI()
    app.include_router(kb.router, prefix="/api")
    with TestClient(app) as client:
        yield client, sessions
    engine.dispose()


def upload(client, text, **data):
    response = client.post(
        "/api/documents", headers=auth("alice"), files={"file": ("费用.txt", text.encode())}, data=data
    )
    assert response.status_code == 201, response.text
    return response.json()


def ask(client, question, user="alice", **opts):
    r = client.post("/api/questions", headers=auth(user), json={"question": question, **opts})
    assert r.status_code == 202, r.text
    return "/api/questions/" + r.json()["id"]


def poll():
    assert indexing.process_next_index()


def test_document_visibility_indexing_citations_and_replay(desk):
    client, sessions = desk
    public = upload(client, "一般条款\n报销标准为500元。")
    private = upload(client, "保密金额为888元。", visibility="private")
    poll()
    poll()
    assert client.get("/api/documents", headers=auth("bob")).json() == []
    assert [d["id"] for d in client.get("/api/documents", headers=auth("reviewer")).json()] == [
        public["id"]
    ]
    hidden_url = f"/api/documents/{private['id']}/versions/1/download"
    assert client.get(hidden_url, headers=auth("reviewer")).status_code == 404

    path = ask(client, "报销标准")
    poll()
    doc = client.get(path, headers=auth("alice")).json()
    assert doc["status"] == "completed" and "500元" in doc["answer"]
    evidence = doc["citations"][0]
    assert (evidence["version"], evidence["location"]) == (1, "第 2 段")
    assert "500元" in client.get(evidence["url"], headers=auth("alice")).content.decode()
    assert client.get(evidence["url"], headers=auth("bob")).status_code == 404
    assert client.get(path + "/events", headers=auth("reviewer")).status_code == 404
    response = client.get(path + "/events", headers={**auth("alice"), "Last-Event-ID": "1"})
    assert response.status_code == 200
    frames = response.text.strip().split("\n\n")
    assert [f.splitlines()[1] for f in frames] == ["event: token", "event: token", "event: done"]
    assert json.loads(frames[-1].split("data: ")[1])["answer"] == doc["answer"]
    with sessions() as s:
        run = s.get(core.PlatformRun, doc["id"])
        assert (run.input_tokens, run.output_tokens, run.status) == (17, 8, "completed")
    no_match = ask(client, "保密金额", user="reviewer")
    poll()
    assert client.get(no_match, headers=auth("reviewer")).json()["citations"] == []


def test_atomic_version_switch_and_immutable_source(desk):
    client, _ = desk
    doc = upload(client, "额度是10元。")
    poll()
    new = upload(client, "额度是20元。", document_id=doc["id"])
    assert (new["version"], new["latest_version"], new["status"]) == (1, 2, "pending")
    assert upload(client, "额度是20元。", document_id=doc["id"])["latest_version"] == 2
    poll()
    url = f"/api/documents/{doc['id']}/versions"
    assert "10元" in client.get(url + "/1/download", headers=auth("alice")).content.decode()
    upload(client, "   ", document_id=doc["id"])
    poll()
    [entry] = client.get("/api/documents", headers=auth("alice")).json()
    assert (entry["version"], entry["latest_version"], entry["status"]) == (2, 3, "failed")
    path = ask(client, "额度")
    poll()
    assert client.get(path, headers=auth("alice")).json()["citations"][0]["version"] == 2


def test_private_library_filters_document_and_question(desk):
    client, _ = desk
    library = client.post(
        "/api/libraries", headers=auth("alice"), json={"title": "合同", "visibility": "private"}
    ).json()
    doc = upload(client, "合同金额45元", knowledge_id=library["id"])
    poll()
    assert client.get("/api/documents", headers=auth("reviewer")).json() == []
    assert (
        client.get(
            f"/api/documents/{doc['id']}/versions/1/download", headers=auth("reviewer")
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/questions",
            headers=auth("reviewer"),
            json={"question": "合同", "knowledge_id": library["id"]},
        ).status_code
        == 404
    )
    path = ask(client, "合同", "reviewer")
    poll()
    assert client.get(path, headers=auth("reviewer")).json()["citations"] == []


def test_worker_recovery_cancel_and_release_filter(desk):
    client, sessions = desk
    upload(client, "只有这里有特殊条款。")
    poll()
    path = ask(client, "特殊条款")
    qid = path.rsplit("/", 1)[1]
    abandoned = indexing.claim(kb.Question)
    with sessions.begin() as s:
        s.get(kb.Question, qid).lease_until = kb.utcnow() - timedelta(seconds=1)
        s.get(core.PlatformRun, qid).knowledge_ids = ["other-library"]
    poll()
    with pytest.raises(indexing.LostLease):
        indexing.write_event(abandoned, "token", {"text": "stale"})
    data = client.get(path, headers=auth("alice")).json()
    assert data["status"] == "completed" and not data["citations"] and "stale" not in data["answer"]
    path = ask(client, "特殊条款")
    assert client.post(path + "/cancel", headers=auth("bob")).status_code == 404
    assert client.post(path + "/cancel", headers=auth("alice")).json()["status"] == "cancelled"
    assert not indexing.process_next_index()
    assert "cancelled" in client.get(path + "/events", headers=auth("alice")).text


def test_cancellation_during_native_start_fences_output(desk, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    client, _ = desk
    upload(client, "合同金额是123元。")
    poll()
    path = ask(client, "合同金额")
    started, resume = Event(), Event()
    cancelled = []

    def stream(question, evidence, *, on_start, **context):
        started.set()
        assert resume.wait(5)
        on_start("native-test-run")
        yield "stale answer"

    def cancel_native(native_id, **context):
        cancelled.append((native_id, context["user_id"], context["run_id"]))

    monkeypatch.setattr(runtime_client, "stream_answer", stream)
    monkeypatch.setattr(runtime_client, "cancel_run", cancel_native)
    with ThreadPoolExecutor(max_workers=1) as thread:
        future = thread.submit(indexing.process_next_index)
        try:
            assert started.wait(5)
            response = client.post(path + "/cancel", headers=auth("alice"))
            assert response.json()["status"] == "cancelled"
        finally:
            resume.set()
        assert future.result(timeout=5)
    assert cancelled == [("native-test-run", "alice", path.rsplit("/", 1)[1])]
    assert not client.get(path, headers=auth("alice")).json()["answer"]


@pytest.mark.parametrize("revoke", [False, True])
def test_retry_keeps_original_evidence_or_revokes_it(desk, monkeypatch, revoke):
    client, sessions = desk
    doc = upload(client, "报销上限为500元。")
    poll()
    path = ask(client, "报销上限", user="reviewer")
    qid = path.rsplit("/", 1)[1]
    calls = []

    def stream(question, evidence, **context):
        calls.append(evidence)
        yield evidence[0]["text"]
        if len(calls) == 1:
            raise ConnectionError("interrupted after model accepted original evidence")
        yield {"input_tokens": 5, "output_tokens": 4}

    monkeypatch.setattr(runtime_client, "stream_answer", stream)
    job = indexing.claim(kb.Question)
    with pytest.raises(ConnectionError):
        indexing.answer_question(job)
    upload(client, "报销上限为900元。", document_id=doc["id"])
    with sessions.begin() as s:
        if revoke:
            s.get(kb.Document, doc["id"]).visibility = "private"
        s.get(kb.Question, qid).lease_until = kb.utcnow() - timedelta(seconds=1)
    poll()
    snapshot = client.get(path, headers=auth("reviewer")).json()
    events = client.get(path + "/events?after=2", headers=auth("reviewer")).text
    assert "id: 3\nevent: reset" in events
    if revoke:
        assert len(calls) == 1
        assert (snapshot["status"], snapshot["answer"], snapshot["citations"]) == ("failed", "", [])
        all_events = client.get(path + "/events", headers=auth("reviewer")).text
        assert "500元" not in all_events and "event: done" in all_events
    else:
        assert calls[1] == calls[0]
        assert snapshot["citations"][0]["version"] == 1
        assert snapshot["answer"] == "报销上限为500元。"
        assert "900元" not in events and "event: done" in events


def test_retry_of_empty_evidence_stays_empty_after_new_upload(desk, monkeypatch):
    client, sessions = desk
    path = ask(client, "合同条款")
    qid = path.rsplit("/", 1)[1]
    job = indexing.claim(kb.Question)
    with monkeypatch.context() as patch:

        def interrupted_before_token(*args):
            raise indexing.LostLease()

        patch.setattr(indexing, "write_event", interrupted_before_token)
        with pytest.raises(indexing.LostLease):
            indexing.answer_question(job)
    upload(client, "合同条款是保修两年。")
    with sessions.begin() as s:
        s.get(kb.Question, qid).lease_until = kb.utcnow() - timedelta(seconds=1)
    poll()
    snapshot = client.get(path, headers=auth("alice")).json()
    assert snapshot["status"] == "completed" and snapshot["citations"] == []
    assert "没有找到足够的证据" in snapshot["answer"]

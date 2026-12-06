import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from backend import indexing, knowledge, notebooks, platform_core as core, runtime_client


def auth(user):
    return {"Authorization": "Bearer dev-" + user}


@pytest.fixture
def desk(tmp_path, monkeypatch):
    engine = core.make_engine(f"sqlite:///{tmp_path}/books.sqlite")
    core.Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(core, "SessionLocal", sessions)
    monkeypatch.setattr(core, "WorkerSessionLocal", sessions)
    monkeypatch.setenv("AGENTOS_DEMO", "1")
    monkeypatch.setenv("OBJECT_STORE", "local")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    for key in ("RERANK_URL", "EMBEDDING_BASE_URL", "AGENTOS_MODEL_CATALOG"):
        monkeypatch.delenv(key, raising=False)

    def answer(question, evidence, **ctx):
        assert "撰写简报" in ctx["prompt"]
        yield "、".join(f"{e['text']} [{i}]" for i, e in enumerate(evidence, 1))
        yield {"input_tokens": 90, "output_tokens": 12}

    monkeypatch.setattr(runtime_client, "stream_answer", answer)
    api = FastAPI()
    api.include_router(notebooks.router, prefix="/api")
    api.include_router(knowledge.router, prefix="/api")
    with TestClient(api) as client:
        yield client, sessions
    engine.dispose()


def post(c, path, user="alice", **body):
    return c.post("/api/" + path, headers=auth(user), json=body)


def employee(c, name="编辑"):
    response = post(
        c, "employees", "admin", name=name, instructions="撰写简报", knowledge_ids=["default"]
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_private_writing_sources_and_revisions(desk):
    c, sessions = desk
    profile = employee(c)
    book = post(c, "notebooks", title="项目工作本").json()
    path = "notebooks/" + book["id"]
    entry = post(c, path + "/notes", title="会谈", text="供应商已承诺下周发货").json()
    assert post(c, path + "/notes", "reviewer", title="非法", text="x").status_code == 404
    assert c.get("/api/notebooks", headers=auth("reviewer")).json() == []
    response = c.post(
        "/api/documents",
        headers=auth("alice"),
        files={"file": ("policy.txt", "发货验收标准是两天内签收。".encode())},
    )
    assert response.status_code == 201 and indexing.process_next_index()
    data = dict(
        title="供应简报",
        brief="发货验收标准",
        source_note_ids=[entry["id"]],
        employee_id=profile["id"],
        request_key="once",
    )
    draft = post(c, path + "/drafts", **data)
    assert draft.status_code == 202, draft.text
    eid = draft.json()["id"]
    assert post(c, path + "/drafts", **data).json()["id"] == eid
    assert post(c, path + "/drafts", **dict(data, title="冲突")).status_code == 409

    note_path = "/api/" + path + "/entries/" + entry["id"]
    edit = dict(title="会谈新版", text="下个月发货", revision=1)
    assert c.put(note_path, headers=auth("alice"), json=edit).json()["revision"] == 2
    assert c.put(note_path, headers=auth("alice"), json=edit).status_code == 409
    assert indexing.process_next_index()
    item = next(
        e for e in c.get("/api/" + path, headers=auth("alice")).json()["entries"] if e["id"] == eid
    )
    assert item["status"] == "completed" and "两天" in item["text"] and "下周发货" in item["text"]
    assert item["release_id"] == "builtin-v1" and item["employee_id"] == profile["id"]
    source = next(cite["url"] for cite in item["citations"] if cite["location"] == "私人笔记")
    assert c.get(source, headers=auth("alice")).text == "供应商已承诺下周发货"
    for other in ("bob", "reviewer", "admin"):
        assert c.get(source, headers=auth(other)).status_code == 404
        assert c.get("/api/" + path, headers=auth(other)).status_code == 404
    draft_path = "/api/" + path + "/entries/" + eid
    change = dict(title="定稿", text="经人工复核后发出 [1]。", revision=1)
    assert c.put(draft_path, headers=auth("alice"), json=change).status_code == 200
    output = c.get(draft_path + "/export", headers=auth("alice"))
    assert "# 定稿" in output.text and "经人工复核" in output.text and "policy.txt" in output.text
    assert c.get(draft_path + "/export", headers=auth("admin")).status_code == 404
    with sessions() as s:
        run = s.scalar(select(core.PlatformRun).where(core.PlatformRun.kind == "notebook.draft"))
        assert run.status == "completed" and run.input_tokens == 90
        assert s.scalar(select(func.sum(core.MonthlyUsage.runs))) == 1
        actions = set(s.scalars(select(core.AuditEntry.action)))
        assert {
            "employee.publish",
            "notebook.draft.submit",
            "notebook.entry.edit",
            "notebook.entry.export",
        } <= actions


def test_employee_publication_and_scope_intersection(desk):
    c, sessions = desk
    cfg = dict(name="助手", instructions="撰写简报", knowledge_ids=["default"])
    assert post(c, "employees", **cfg).status_code == 403
    assert post(c, "employees", "admin", **dict(cfg, knowledge_ids=["unknown"])).status_code == 404
    a, b = employee(c), employee(c)
    assert b["version"] == a["version"] + 1 and a["id"] != b["id"]
    assert c.get("/api/employees", headers=auth("bob")).json() == []
    book = post(c, "notebooks", title="日记").json()["id"]
    with sessions.begin() as s:
        rel = core.Release(
            tenant_id="acme",
            workspace_id="finance",
            prompt="test",
            model_alias="default",
            tools=["knowledge.search"],
            knowledge_ids=["elsewhere"],
        )
        s.add(rel)
        s.flush()
        s.add(core.WorkspacePolicy(tenant_id="acme", workspace_id="finance", active_id=rel.id))
    response = post(
        c,
        f"notebooks/{book}/drafts",
        title="草稿",
        brief="写一份简报",
        employee_id=a["id"],
        request_key="no-access",
    )
    assert response.status_code == 403
    with sessions() as s:
        assert not s.scalar(select(func.count()).select_from(core.PlatformRun))

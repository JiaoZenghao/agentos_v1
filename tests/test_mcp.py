import asyncio

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from backend import admin, indexing, knowledge, mcp_service, projects, platform_core as core


@pytest.fixture
def platform(tmp_path, monkeypatch):
    engine = core.make_engine(f"sqlite:///{tmp_path}/test.db")
    core.Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(core, "SessionLocal", sessions)
    monkeypatch.setattr(core, "WorkerSessionLocal", sessions)
    monkeypatch.setenv("AGENTOS_DEMO", "1")
    monkeypatch.setenv("OBJECT_STORE", "local")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", "testserver")
    for key in ("EMBEDDING_BASE_URL", "RERANK_URL", "MODEL_CATALOG_JSON", "WORKSPACE_MODEL_POLICY_JSON"):
        monkeypatch.delenv(key, raising=False)
    app = FastAPI()
    for router in [admin.router, knowledge.router, mcp_service.router, projects.router]:
        app.include_router(router, prefix="/api")
    yield app, sessions
    engine.dispose()


def bearer(identity):
    return {"Authorization": f"Bearer dev-{identity}"}


async def use_tool(app, who, name="knowledge.search", arguments=None):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), headers=bearer(who)) as http:
        async with streamable_http_client("http://testserver/api/mcp", http_client=http) as (rx, tx, _):
            async with ClientSession(rx, tx) as client:
                initialized = await client.initialize()
                assert initialized.serverInfo.name == "enterprise-agentos"
                tools = await client.list_tools()
                result = await client.call_tool(name, {"query": "报销标准"} if arguments is None else arguments)
                return [tool.name for tool in tools.tools], result


def test_sdk_search_enforces_identity_release_quota_and_audit(platform):
    app, sessions = platform
    with TestClient(app) as http:
        result = http.post(
            "/api/documents",
            headers=bearer("alice"),
            files={"file": ("制度.txt", "报销标准为七百元。".encode())},
            data={"visibility": "private"},
        )
        assert result.status_code == 201 and indexing.process_next_index()
        names, answer = asyncio.run(use_tool(app, "alice"))
        assert names == ["knowledge.search"] and not answer.isError
        evidence = answer.structuredContent["citations"]
        assert len(evidence) == 1 and "七百元" in evidence[0]["text"] and evidence[0]["version"] == 1
        for who in ("reviewer", "bob"):
            _, hidden = asyncio.run(use_tool(app, who))
            assert not hidden.isError and hidden.structuredContent["citations"] == []
        with sessions() as session:
            run = session.get(core.PlatformRun, answer.structuredContent["run_id"])
            audit = session.scalars(
                select(core.AuditEntry.action).where(core.AuditEntry.resource == run.id)
            ).all()
            assert run.kind == "mcp" and run.status == "completed" and "mcp.search.completed" in audit

        assert http.put("/api/admin/quota", headers=bearer("admin"), json={"limit": 2}).is_success
        _, capped = asyncio.run(use_tool(app, "alice"))
        assert capped.isError and "429" in capped.content[0].text
        assert http.put("/api/admin/quota", headers=bearer("admin"), json={"limit": 100}).is_success
        assert http.post(
            "/api/admin/releases",
            headers=bearer("admin"),
            json={"model_alias": "default", "prompt": "复核", "tools": ["voucher.extract"]},
        ).is_success
        names, denied = asyncio.run(use_tool(app, "alice"))
        assert not names and denied.isError and "403" in denied.content[0].text


def test_no_session_and_origin_bypass(platform):
    app, _ = platform
    with TestClient(app) as http:
        req = dict(json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        assert http.post("/api/mcp", **req).status_code == 401
        assert (
            http.post(
                "/api/mcp", headers=bearer("alice") | {"X-Workspace-Id": "other"}, **req
            ).status_code
            == 403
        )
        assert (
            http.post(
                "/api/mcp", headers=bearer("alice") | {"Origin": "https://wrong.invalid"}, **req
            ).status_code
            == 403
        )


def test_managed_project_tools_release_paging_and_scope(platform):
    app, sessions = platform
    with TestClient(app) as http:
        mine = http.post("/api/projects", headers=bearer("alice"), json={"name": "共享"}).json()["id"]
        http.post(f"/api/projects/{mine}/tasks", headers=bearer("alice"), json={"title": "审阅"}).raise_for_status()
        other = http.post("/api/projects", headers=bearer("bob"), json={"name": "隔离"}).json()["id"]
        tools = ["projects.list", "projects.tasks"]
        release = {"model_alias": "default", "prompt": "协作", "tools": tools}
        http.post("/api/admin/releases", headers=bearer("admin"), json=release).raise_for_status()
        names, listed = asyncio.run(use_tool(app, "reviewer", tools[0], {"limit": 1}))
        assert names == tools
        assert [row["id"] for row in listed.structuredContent["items"]] == [mine]
        _, empty = asyncio.run(use_tool(app, "alice", tools[0], {"offset": 1}))
        assert empty.structuredContent["items"] == []
        _, tasks = asyncio.run(use_tool(app, "alice", tools[1], {"project_id": mine}))
        assert [row["title"] for row in tasks.structuredContent["items"]] == ["审阅"]
        _, hidden = asyncio.run(use_tool(app, "alice", tools[1], {"project_id": other}))
        assert hidden.isError and "404" in hidden.content[0].text
        http.post("/api/admin/releases", headers=bearer("admin"), json={**release, "tools": []}).raise_for_status()
        names, rejected = asyncio.run(use_tool(app, "alice", tools[1], {"project_id": mine}))
        assert names == [] and rejected.isError and "403" in rejected.content[0].text
        with sessions() as session:
            actions = session.scalars(
                select(core.AuditEntry.action).where(core.AuditEntry.resource == tasks.structuredContent["run_id"])
            ).all()
            assert "mcp.projects.tasks.completed" in actions

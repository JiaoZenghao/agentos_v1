from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from backend import marketplace, platform_core as core


def auth(name):
    return {"Authorization": f"Bearer dev-{name}"}


@pytest.fixture
def market(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTOS_DEMO", "1")
    monkeypatch.setenv("OBJECT_STORE", "local")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    for user, tenant, workspace in [("eve", "acme", "ops"), ("dan", "other", "finance")]:
        monkeypatch.setitem(
            core._demo_members, f"dev-{user}",
            core.Context(tenant_id=tenant, workspace_id=workspace, user_id=user, role="admin"),
        )
    engine = core.make_engine(f"sqlite:///{tmp_path}/market.db")
    core.Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    app.include_router(marketplace.router, prefix="/api")

    def db():
        with sessions() as session:
            yield session

    app.dependency_overrides[core.db] = db
    try:
        with TestClient(app) as client:
            yield client, sessions
    finally:
        engine.dispose()


def publish(client, user="admin", version="1.0", data=b"hello", filename="样本.txt"):
    return client.post(
        "/api/marketplace", headers=auth(user),
        data={"name": "数据说明", "version": version},
        files={"file": (filename, data, "application/octet-stream")},
    )


def test_marketplace_versions_retries_and_isolation(market):
    client, sessions = market
    assert client.get("/api/marketplace").status_code == 401
    assert publish(client, user="alice").status_code == 403
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, retry = list(pool.map(lambda _: publish(client), range(2)))
    assert sorted([first.status_code, retry.status_code]) == [200, 201]
    release = first.json()
    assert release == retry.json()
    assert release["filename"] == "样本.txt" and release["published_by"] == "admin"
    assert publish(client, data=b"replacement").status_code == 409
    assert publish(client, version="1.1", data=b"second edition").status_code == 201
    path = "/api/marketplace/" + release["id"] + "/download"
    for other in ["eve", "dan"]:
        assert client.get("/api/marketplace", headers=auth(other)).json() == []
        assert client.get(path, headers=auth(other)).status_code == 404
        assert publish(client, user=other).status_code == 201
    versions = client.get("/api/marketplace", headers=auth("alice")).json()
    assert [item["version"] for item in versions] == ["1.1", "1.0"]
    original = client.get(path, headers=auth("alice"))
    assert original.status_code == 200 and original.content == b"hello"
    assert original.headers["content-disposition"].startswith("attachment; filename*=UTF-8''")
    with sessions() as session:
        actions = list(session.scalars(
            select(core.AuditEntry.action).where(core.AuditEntry.resource == release["id"])
        ))
        assert sorted(actions) == ["marketplace.download", "marketplace.publish"]


def test_marketplace_rejects_invalid_or_incomplete_publications(market, monkeypatch):
    client, _ = market
    monkeypatch.setenv("MAX_UPLOAD_BYTES", "8")
    assert publish(client, version="1/2").status_code == 422
    assert publish(client, data=b"").status_code == 422
    assert publish(client, filename="../bad.txt").status_code == 422
    assert publish(client, data=b"x" * 9).status_code == 413

    def unavailable(*_):
        raise OSError("object store unavailable")

    with monkeypatch.context() as context:
        context.setattr(marketplace, "put_object", unavailable)
        assert publish(client).status_code == 503
    assert client.get("/api/marketplace", headers=auth("alice")).json() == []
    assert publish(client).status_code == 201

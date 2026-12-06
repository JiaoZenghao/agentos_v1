import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import jwt
import pytest
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from backend import app as api, auth, platform_core as core

ALICE = {"Authorization": "Bearer dev-alice"}
ADMIN = {"Authorization": "Bearer dev-admin"}
BOB = {"Authorization": "Bearer dev-bob"}


@pytest.fixture
def platform(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path}/platform.db"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("AGENTOS_DEMO", "1")
    monkeypatch.setenv("MODEL_ALIAS", "default")
    command.upgrade(Config("alembic.ini"), "head")
    engine = core.make_engine(url)
    sessions = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(core, "SessionLocal", sessions)
    monkeypatch.setattr(api, "SessionLocal", sessions)
    with TestClient(api.app) as client:
        yield client, sessions
    engine.dispose()


def test_releases_quota_and_isolated_runs(platform):
    client, _ = platform
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/me", headers={**ALICE, "X-Workspace-Id": "operations"}).status_code == 403
    assert client.get("/api/admin/releases", headers=ALICE).status_code == 403
    assert (
        client.post(
            "/api/admin/releases",
            headers=ADMIN,
            json={"prompt": "example", "model_alias": "unregistered"},
        ).status_code
        == 403
    )
    release = client.post(
        "/api/admin/releases",
        headers=ADMIN,
        json={
            "prompt": "带引用回答",
            "model_alias": "default",
        },
    )
    assert release.status_code == 201, release.text
    assert client.put("/api/admin/quota", headers=ADMIN, json={"limit": 1}).is_success

    def submit():
        return client.post(
            "/api/questions", headers=ALICE, json={"question": "查询报销政策"}
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: submit(), range(2))) == [202, 429]

    assert client.post("/api/admin/releases/builtin-v1/activate", headers=ADMIN).is_success
    runs = client.get("/api/runs", headers=ALICE).json()
    assert len(runs) == 1 and runs[0]["release_id"] == release.json()["id"]
    assert client.get("/api/admin/releases", headers=ADMIN).json()["active_id"] == "builtin-v1"
    assert client.get("/api/admin/usage", headers=ADMIN).json()["runs"] == 1
    assert client.get("/api/runs", headers=BOB).json() == []
    assert client.get("/api/admin/audit", headers=ADMIN).json()[0]["action"] == "release.activate"


def test_verified_oidc_subject_requires_membership(platform, monkeypatch):
    client, sessions = platform
    monkeypatch.delenv("AGENTOS_DEMO")
    monkeypatch.setenv("OIDC_ISSUER", "https://issuer.example")
    monkeypatch.setenv("OIDC_AUDIENCE", "workbench")
    monkeypatch.setenv("OIDC_JWKS_URL", "https://issuer.example/keys")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(
        auth,
        "_jwks",
        lambda url: SimpleNamespace(
            get_signing_key_from_jwt=lambda token: SimpleNamespace(key=key.public_key())
        ),
    )
    claims = {
        "sub": "subject",
        "exp": int(time.time()) + 3600,
        "iss": "https://issuer.example",
        "aud": "workbench",
        "role": "admin",
        "tenant_id": "untrusted",
    }

    def headers(**overrides):
        token = jwt.encode({**claims, **overrides}, key, algorithm="RS256")
        return {"Authorization": "Bearer " + token}

    assert client.get("/api/me", headers=ALICE).status_code == 401
    assert client.get("/api/me", headers=headers()).status_code == 403
    with sessions.begin() as session:
        session.add(
            core.Membership(subject="subject", workspace_id="finance", tenant_id="acme", role="member")
        )
    assert client.get("/api/me", headers=headers()).json() == {
        "tenant_id": "acme",
        "workspace_id": "finance",
        "user_id": "subject",
        "role": "member",
    }
    with sessions.begin() as session:
        session.add(
            core.Membership(
                subject="subject", workspace_id="research", tenant_id="acme", role="reviewer"
            )
        )
        session.add(
            core.Membership(subject="other", workspace_id="private", tenant_id="acme", role="admin")
        )
    assert [m["workspace_id"] for m in client.get("/api/workspaces", headers=headers()).json()] == [
        "finance",
        "research",
    ]
    assert (
        client.get("/api/me", headers={**headers(), "X-Workspace-ID": "research"}).json()["role"]
        == "reviewer"
    )
    assert client.get("/api/me", headers={**headers(), "X-Workspace-ID": "private"}).status_code == 403
    assert client.get("/api/me", headers=headers(aud="other")).status_code == 401
    assert client.get("/api/me", headers=headers(exp=1)).status_code == 401


def test_workspace_model_policy_price_snapshot_and_cap(platform, monkeypatch):
    import json
    from decimal import Decimal

    client, sessions = platform
    routes = [
        {
            "alias": "local",
            "provider": "corp",
            "model": "cn-llm",
            "data_class": "internal",
            "price_version": "v1",
            "input_per_million": "2.30",
            "output_per_million": "6",
            "monthly_run_limit": 1,
        },
        {"alias": "external", "provider": "vendor", "model": "partner", "data_class": "standard"},
    ]
    monkeypatch.setenv("MODEL_CATALOG_JSON", json.dumps(routes))
    monkeypatch.setenv(
        "WORKSPACE_MODEL_POLICY_JSON",
        json.dumps(
            [
                {
                    "tenant_id": "acme",
                    "workspace_id": "finance",
                    "aliases": ["external", "local"],
                    "data_class": "internal",
                }
            ]
        ),
    )
    assert [r["alias"] for r in client.get("/api/admin/models", headers=ADMIN).json()] == ["local"]
    publish = lambda alias: client.post(
        "/api/admin/releases", headers=ADMIN, json={"model_alias": alias, "prompt": "test"}
    )
    ask = lambda who: client.post("/api/questions", headers=who, json={"question": "test"})
    assert publish("external").status_code == 403
    assert ask(BOB).status_code == ask(ALICE).status_code == 403
    released = publish("local")
    assert released.status_code == 201
    first = ask(ALICE)
    assert first.status_code == 202
    assert ask(ALICE).status_code == 429
    routes[0]["input_per_million"] = "200"
    monkeypatch.setenv("MODEL_CATALOG_JSON", json.dumps(routes))
    with sessions.begin() as session:
        r = session.get(core.PlatformRun, first.json()["id"])
        core.finish_run(session, r, "completed", input_tokens=100000, output_tokens=500000)
    entry = client.get("/api/runs", headers=ALICE).json()[0]
    assert Decimal(entry["cost_cny"]) == Decimal("3.23")
    assert entry["model_snapshot"]["model"] == "cn-llm"
    usage = client.get("/api/admin/usage", headers=ADMIN).json()
    assert usage["runs"] == usage["priced_runs"] == 1
    assert Decimal(str(usage["metered_cost_cny"])) == Decimal("3.23")
    monkeypatch.setenv("WORKSPACE_MODEL_POLICY_JSON", "[]")
    assert ask(ALICE).status_code == 403
    assert (
        client.post(f"/api/admin/releases/{released.json()['id']}/activate", headers=ADMIN).status_code
        == 403
    )

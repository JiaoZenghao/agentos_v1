from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from backend import worker
from backend.platform_core import (
    AuditEntry,
    Base,
    MonthlyUsage,
    PlatformRun,
    Release,
    WorkspacePolicy,
    db,
    make_engine,
)
from backend.vouchers import Voucher, VoucherExport, router

ALICE = {"Authorization": "Bearer dev-alice"}
REVIEWER = {"Authorization": "Bearer dev-reviewer"}
BOB = {"Authorization": "Bearer dev-bob"}
FIELDS = {
    "number": "INV-123",
    "supplier": "云桥",
    "date": "2026-06-01",
    "amount": "12.00",
    "currency": "CNY",
}


@pytest.fixture()
def desk(tmp_path, monkeypatch):
    engine = make_engine(f"sqlite:///{tmp_path}/test.db")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setenv("AGENTOS_DEMO", "1")
    monkeypatch.setenv("OBJECT_STORE", "local")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(worker, "WorkerSessionLocal", sessions)
    monkeypatch.setattr(worker, "extract_voucher", lambda text, **_: (dict(FIELDS, amount=""), {}))
    app = FastAPI()
    app.include_router(router, prefix="/api")

    def test_db():
        with sessions() as session:
            yield session

    app.dependency_overrides[db] = test_db
    with TestClient(app) as client:
        yield client, sessions
    engine.dispose()


def upload(client, key="test-upload", content=b"number: INV-123"):
    return client.post(
        "/api/vouchers",
        headers={**ALICE, "Idempotency-Key": key},
        files={"file": ("invoice.txt", content, "text/plain")},
    )


def test_department_review_and_immutable_export(desk):
    client, sessions = desk
    first = upload(client)
    assert first.status_code == 202, first.text
    record = first.json()
    path = f"/api/vouchers/{record['id']}"
    assert upload(client).json()["id"] == record["id"]
    assert upload(client, content=b"different").status_code == 409
    assert client.get(path, headers=BOB).status_code == 404
    assert client.get(path + "/file", headers=BOB).status_code == 404
    assert client.get(path + "/file", headers=ALICE).content == b"number: INV-123"
    assert client.get(path + "/export", headers=ALICE).status_code == 409
    assert worker.process_next_voucher()
    pending = client.get(path, headers=REVIEWER).json()
    assert pending["status"] == "review" and pending["issues"]
    assert client.post(path + "/approve", headers=ALICE, json={"fields": FIELDS}).status_code == 403
    assert (
        client.post(path + "/approve", headers=REVIEWER, json={"fields": pending["fields"]}).status_code
        == 422
    )

    def approve():
        return client.post(path + "/approve", headers=REVIEWER, json={"fields": FIELDS})

    with ThreadPoolExecutor(max_workers=2) as pool:
        approvals = list(pool.map(lambda _: approve(), range(2)))
    assert [r.status_code for r in approvals] == [200, 200]
    assert approvals[0].json()["status"] == "approved"
    assert approvals[0].json()["extracted_fields"]["amount"] == ""
    assert (
        client.post(
            path + "/approve", headers=REVIEWER, json={"fields": dict(FIELDS, amount="15.10")}
        ).status_code
        == 409
    )
    receipt = client.get(path + "/export", headers=REVIEWER).json()
    assert receipt["fields"] == FIELDS and receipt["reviewed_by"] == "reviewer"
    assert client.get(path + "/export", headers=BOB).status_code == 404
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(VoucherExport)) == 1
        assert session.scalar(select(func.count()).where(AuditEntry.action == "voucher.approve")) == 1
        assert session.scalar(select(func.count()).select_from(PlatformRun)) == 1


def test_recover_expired_lease_and_fence_stale_worker(desk):
    client, sessions = desk
    voucher_id = upload(client).json()["id"]
    stale, _ = worker._claim(10)
    with sessions.begin() as session:
        item = session.get(Voucher, voucher_id)
        assert item.status == "processing"
        item.available_at = 0
    assert worker.process_next_voucher()
    worker._retry(stale, "stale result", permanent=True)
    with sessions() as session:
        item = session.get(Voucher, voucher_id)
        assert (item.status, item.attempts, item.error) == ("review", 2, None)


def test_expired_final_attempt_has_terminal_state(desk):
    client, sessions = desk
    voucher_id = upload(client).json()["id"]
    with sessions.begin() as session:
        item = session.get(Voucher, voucher_id)
        item.status, item.attempts, item.available_at = "processing", worker.MAX_ATTEMPTS, 0
    assert worker.process_next_voucher()
    assert not worker.process_next_voucher()
    with sessions() as session:
        assert session.get(Voucher, voucher_id).status == "failed"
        assert session.get(PlatformRun, voucher_id).status == "failed"


def test_published_tool_policy_rejects_before_storing_or_charging(desk, tmp_path):
    client, sessions = desk
    with sessions.begin() as session:
        release = Release(
            tenant_id="acme",
            workspace_id="finance",
            model_alias="default",
            prompt="",
            tools=["knowledge.search"],
            knowledge_ids=[],
        )
        session.add(release)
        session.flush()
        session.add(WorkspacePolicy(tenant_id="acme", workspace_id="finance", active_id=release.id))
    assert upload(client).status_code == 403
    with sessions() as session:
        for model in (Voucher, PlatformRun, MonthlyUsage):
            assert session.scalar(select(func.count()).select_from(model)) == 0
    assert not (tmp_path / "objects").exists()


@pytest.mark.parametrize("base", ["https://[erp", "https://erp.example:bad", "https://erp.example:65536"])
def test_invalid_erp_destination_leaves_approval_exportable(desk, monkeypatch, base):
    from backend import erp

    client, _ = desk
    monkeypatch.setenv("ERP_TENANT_ID", "acme")
    monkeypatch.setenv("ERP_WORKSPACE_ID", "finance")
    monkeypatch.setenv("ERP_BASE_URL", base)
    with monkeypatch.context() as production:
        production.setenv("AGENTOS_DEMO", "0")
        assert erp.destination("acme", "finance") is None
    path = "/api/vouchers/" + upload(client).json()["id"]
    assert worker.process_next_voucher()
    assert client.post(path + "/approve", headers=REVIEWER, json={"fields": FIELDS}).is_success
    assert client.get(path + "/export", headers=REVIEWER).json()["fields"] == FIELDS
    assert client.get(path + "/erp", headers=REVIEWER).json()["status"] == "idle"


def test_external_erp_requires_production_mode(monkeypatch):
    from backend import erp

    monkeypatch.setenv("ERP_TENANT_ID", "acme")
    monkeypatch.setenv("ERP_WORKSPACE_ID", "finance")
    monkeypatch.setenv("ERP_BASE_URL", "https://erp.example/api")
    monkeypatch.setenv("AGENTOS_DEMO", "1")
    assert erp.destination("acme", "finance") is None
    monkeypatch.setenv("AGENTOS_DEMO", "0")
    assert erp.destination("acme", "finance") == "https://erp.example/api"


def test_erp_reconciles_lost_ack_without_reposting(desk, monkeypatch):
    import json
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    from backend import vouchers

    client, sessions = desk
    monkeypatch.setattr(vouchers, "WorkerSessionLocal", sessions)
    ledger = {}
    writes = []
    class Gateway(BaseHTTPRequestHandler):
        def do_PUT(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert self.headers["Idempotency-Key"] == payload["voucher_id"]
            assert "Authorization" not in self.headers
            assert self.path == "/vouchers/" + payload["voucher_id"]
            ledger[self.path] = {**payload, "reference": "ERP-0001".ljust(300)}
            writes.append(self.path)
            self.send_error(503)  # Recorded remotely but the acknowledgement was lost.

        def do_GET(self):
            if self.path not in ledger:
                self.send_error(404)
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(ledger[self.path]).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Gateway) as gateway:
        thread = Thread(target=gateway.serve_forever, daemon=True)
        thread.start()
        try:
            monkeypatch.setenv("ERP_BASE_URL", f"http://127.0.0.1:{gateway.server_port}")
            monkeypatch.setenv("ERP_WORKSPACE_ID", "finance")
            monkeypatch.setenv("ERP_TENANT_ID", "acme")
            monkeypatch.setenv("ERP_TOKEN", "unused-in-demo")
            voucher_id = upload(client).json()["id"]
            path = "/api/vouchers/" + voucher_id
            erp = path + "/erp"
            assert client.post(erp + "/send", headers=REVIEWER).status_code == 409
            assert worker.process_next_voucher()
            assert client.post(path + "/approve", headers=REVIEWER, json={"fields": FIELDS}).is_success
            assert client.get(erp, headers=REVIEWER).json()["status"] == "queued"
            assert client.get(erp, headers=BOB).status_code == 404
            assert client.post(erp + "/send", headers=ALICE).status_code == 403
            assert vouchers.process_next_erp()
            assert client.get(erp, headers=REVIEWER).json()["status"] == "unknown"
            assert client.post(erp + "/send", headers=REVIEWER).status_code == 409
            assert client.post(erp + "/reconcile", headers=REVIEWER).status_code == 202
            assert vouchers.process_next_erp()
            assert client.get(erp, headers=ALICE).json() == {
                "status": "delivered",
                "reference": "ERP-0001",
                "configured": True,
            }
            assert not vouchers.process_next_erp()
            assert writes == ["/vouchers/" + voucher_id]
        finally:
            gateway.shutdown()
            thread.join()


def test_erp_requires_definitive_absence_before_retry_and_honors_workspace(desk, monkeypatch):
    from backend import erp, vouchers

    client, sessions = desk
    monkeypatch.setattr(vouchers, "WorkerSessionLocal", sessions)
    monkeypatch.setenv("ERP_BASE_URL", "http://127.0.0.1:8080")
    monkeypatch.setenv("ERP_WORKSPACE_ID", "finance")
    monkeypatch.setenv("ERP_TENANT_ID", "other-tenant")
    voucher_id = upload(client).json()["id"]
    path = "/api/vouchers/" + voucher_id
    route = path + "/erp"
    assert worker.process_next_voucher()
    assert client.post(path + "/approve", headers=REVIEWER, json={"fields": FIELDS}).is_success
    assert client.get(route, headers=REVIEWER).json() == {
        "configured": False,
        "reference": None,
        "status": "idle",
    }
    assert client.post(route + "/send", headers=REVIEWER).status_code == 409
    assert not vouchers.process_next_erp()

    monkeypatch.setenv("ERP_TENANT_ID", "acme")
    results = iter([(False, "unknown"), (True, "mismatch"), (True, "absent"), (False, "delivered")])

    def exchange(base, payload, reconcile):
        expected, result = next(results)
        assert expected == reconcile
        assert payload["voucher_id"] == voucher_id
        # Other clients cannot start reconciliation while the worker is waiting for ERP.
        assert client.post(route + "/reconcile", headers=REVIEWER).status_code == 409
        return result, "100" if result == "delivered" else None

    monkeypatch.setattr(erp, "exchange", exchange)
    for action, result in (
        ("send", "unknown"),
        ("reconcile", "mismatch"),
        ("reconcile", "absent"),
        ("send", "delivered"),
    ):
        assert client.post(route + "/" + action, headers=REVIEWER).status_code == 202
        assert vouchers.process_next_erp()
        assert client.get(route, headers=REVIEWER).json()["status"] == result
        if result == "mismatch":
            assert client.post(route + "/send", headers=REVIEWER).status_code == 409
    assert not vouchers.process_next_erp()

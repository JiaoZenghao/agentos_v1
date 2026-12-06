import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from backend import platform_core as core
from backend import schedules, workflows


def test_recurring_slot_idempotency_and_membership_revocation(tmp_path, monkeypatch):
    engine = core.make_engine(f"sqlite:///{tmp_path}/schedule.db")
    factory = sessionmaker(engine, expire_on_commit=False)
    core.Base.metadata.create_all(engine)
    monkeypatch.setattr(core, "SessionLocal", factory)
    monkeypatch.setattr(core, "WorkerSessionLocal", factory)
    monkeypatch.setenv("AGENTOS_DEMO", "1")
    app = FastAPI()
    app.include_router(workflows.router)
    app.include_router(schedules.router)
    admin = {"Authorization": "Bearer dev-admin"}
    alice = {"Authorization": "Bearer dev-alice"}
    bob = {"Authorization": "Bearer dev-bob"}
    graph = {
        "nodes": [{"id": "in", "type": "input"}, {"id": "out", "type": "output"}],
        "edges": [{"source": "in", "target": "out"}],
    }
    with TestClient(app) as client:
        version = client.post("/workflows", headers=admin, json={"name": "值班", "graph": graph}).json()[
            "id"
        ]
        res = client.post(
            "/schedules",
            headers=alice,
            json={"workflow_id": version, "input": "交接", "interval_minutes": 1},
        )
        assert res.status_code == 201, res.text
        sid = res.json()["id"]
        cron = {"workflow_id": version, "input": "日报", "cron_expression": "0 9 * * 1-5", "timezone": "Asia/Shanghai"}
        for invalid in ({"interval_minutes": 5}, {"timezone": "Mars/Base"}, {"cron_expression": "0 0 31 2 *"}):
            assert client.post("/schedules", headers=alice, json={**cron, **invalid}).status_code == 422
        created = client.post("/schedules", headers=alice, json=cron)
        assert created.status_code == 201 and created.json()["interval_minutes"] is None
        cron_id = created.json()["id"]
        with factory.begin() as session:
            assert session.get(schedules.Schedule, cron_id) is None
            session.get(schedules.CronSchedule, cron_id).next_at = int(time.time()) - 1
        assert schedules.process_next_schedule()
        with factory.begin() as session:
            scheduled = session.get(schedules.CronSchedule, cron_id)
            assert scheduled.last_run_id and scheduled.next_at > time.time()
        client.patch("/schedules/" + cron_id, headers=alice, json={"enabled": False}).raise_for_status()
        resumed = client.patch("/schedules/" + cron_id, headers=alice, json={"enabled": True})
        assert resumed.json()["timezone"] == cron["timezone"]

        assert client.get("/schedules", headers=bob).json() == []
        assert client.patch("/schedules/" + sid, headers=bob, json={"enabled": False}).status_code == 404
        assert not schedules.process_next_schedule()
        due = int(time.time()) - 2
        with factory.begin() as session:
            session.get(schedules.Schedule, sid).next_at = due
        assert schedules.process_next_schedule()
        item = next(row for row in client.get("/schedules", headers=alice).json() if row["id"] == sid)
        assert item["last_run_id"] and not item["last_error"]
        assert (
            client.get("/workflow-runs/" + item["last_run_id"], headers=alice).json()["status"]
            == "completed"
        )
        with factory.begin() as session:
            session.get(schedules.Schedule, sid).next_at = due
        assert schedules.process_next_schedule()
        with factory.begin() as session:
            assert session.scalar(select(func.count()).select_from(core.PlatformRun)) == 2
            session.get(schedules.Schedule, sid).next_at = due + 1
        assert not client.patch("/schedules/" + sid, headers=alice, json={"enabled": False}).json()[
            "enabled"
        ]
        assert not schedules.process_next_schedule()
        client.patch("/schedules/" + sid, headers=alice, json={"enabled": True}).raise_for_status()
        with factory.begin() as session:
            session.get(schedules.Schedule, sid).next_at = due + 1
        monkeypatch.delenv("AGENTOS_DEMO")
        assert schedules.process_next_schedule()
        with factory() as session:
            row = session.get(schedules.Schedule, sid)
            assert not row.enabled and "成员资格" in row.last_error
            assert session.scalar(select(func.count()).select_from(core.PlatformRun)) == 2


def test_cron_weekdays_timezone_and_dst():
    from datetime import datetime

    def epoch(value):
        return int(datetime.fromisoformat(value).timestamp())

    # US daylight saving starts on the Sunday between these two weekdays.
    assert schedules.next_due(None, "0 9 * * 1-5", "America/New_York", epoch("2026-03-06T14:00:00Z")) == epoch(
        "2026-03-09T13:00:00Z"
    )
    assert schedules.next_due(None, "0 9 * * 1-5", "Asia/Shanghai", epoch("2026-03-06T01:00:00Z")) == epoch(
        "2026-03-09T01:00:00Z"
    )


def test_cron_queue_migration_preserves_jobs_across_an_application_rollback(tmp_path, monkeypatch):
    import sqlite3

    from alembic import command
    from alembic.config import Config

    path = tmp_path / "rollback.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{path}")
    config = Config("alembic.ini")
    command.upgrade(config, "0009_market")
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO workflow_versions (id,tenant_id,workspace_id,name,graph,evaluation,created_at) "
            "VALUES ('version','tenant','workspace','test','{}','ok',CURRENT_TIMESTAMP)"
        )
        db.executemany(
            """INSERT INTO workflow_schedules
            (id, workflow_id, tenant_id, workspace_id, owner_id, input, interval_minutes, cron_expression,
             timezone, next_at, enabled, lease, lease_until, attempts, last_run_id, last_error)
            VALUES (?, 'version', 'tenant', 'workspace', 'owner', 'submit', ?, ?, ?, ?, 1, NULL, 0, 2, 'run', 'retry')""",
            [("cron", None, "0 9 * * *", "Asia/Shanghai", 1), ("interval", 5, None, None, 2)],
        )
    command.upgrade(config, "0010_cron_queue")
    with sqlite3.connect(path) as db:
        # The interval-only worker claims the oldest enabled row in this table.
        due = db.execute(
            "SELECT id, interval_minutes FROM workflow_schedules "
            "WHERE enabled AND next_at <= 2 AND lease_until <= 2 ORDER BY next_at, id LIMIT 1"
        ).fetchone()
        assert due == ("interval", 5)
        state = db.execute(
            "SELECT id, cron_expression, timezone, next_at, enabled, attempts, last_run_id, last_error "
            "FROM workflow_cron_schedules"
        ).fetchone()
        assert state == ("cron", "0 9 * * *", "Asia/Shanghai", 1, 1, 2, "run", "retry")
    command.downgrade(config, "0009_market")
    with sqlite3.connect(path) as db:
        assert db.execute(
            "SELECT id, cron_expression, timezone, next_at, enabled, attempts, last_run_id, last_error "
            "FROM workflow_schedules WHERE interval_minutes IS NULL"
        ).fetchone() == state

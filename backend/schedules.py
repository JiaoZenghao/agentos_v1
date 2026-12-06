"""Workspace timers submit pinned workflow versions under the owner's current membership."""

import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from pydantic import Field
from sqlalchemy import BigInteger, ForeignKey, String, select, update
from sqlalchemy.orm import Mapped, mapped_column

from . import platform_core as core
from . import workflows as flow

router = APIRouter(prefix="/schedules", tags=["schedules"])


class Schedule(core.Base):
    __tablename__ = "workflow_schedules"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=core.uid)
    tenant_id: Mapped[str] = mapped_column(String(128))
    workspace_id: Mapped[str] = mapped_column(String(128))
    owner_id: Mapped[str] = mapped_column(String(255))
    workflow_id: Mapped[str] = mapped_column(ForeignKey("workflow_versions.id"))
    input: Mapped[str]
    interval_minutes: Mapped[int]
    next_at: Mapped[int] = mapped_column(BigInteger, index=True)
    enabled: Mapped[bool] = mapped_column(default=True)
    lease: Mapped[str | None] = mapped_column(String(36))
    lease_until: Mapped[int] = mapped_column(BigInteger, default=0)
    attempts: Mapped[int] = mapped_column(default=0)
    last_run_id: Mapped[str | None] = mapped_column(String(36))
    last_error: Mapped[str | None] = mapped_column(String(200))


class NewSchedule(flow.Strict):
    workflow_id: str = Field(min_length=1, max_length=36)
    input: str = Field(min_length=1, max_length=4000)
    interval_minutes: int = Field(ge=1, le=43200)


class SetEnabled(flow.Strict):
    enabled: bool


def _view(row):
    return dict(
        id=row.id,
        workflow_id=row.workflow_id,
        input=row.input,
        interval_minutes=row.interval_minutes,
        next_at=datetime.fromtimestamp(row.next_at, timezone.utc),
        enabled=row.enabled,
        last_run_id=row.last_run_id,
        last_error=row.last_error,
    )


def _owned(ctx):
    return select(Schedule).where(*core.scope(Schedule, ctx), Schedule.owner_id == ctx.user_id)


@router.get("")
def schedules(ctx: flow.Identity, session: flow.Database):
    return [_view(row) for row in session.scalars(_owned(ctx).order_by(Schedule.next_at).limit(200))]


@router.post("", status_code=201)
def create(body: NewSchedule, ctx: flow.Identity, session: flow.Database):
    flow._version(session, ctx, body.workflow_id)
    row = Schedule(
        **body.model_dump(),
        tenant_id=ctx.tenant_id,
        workspace_id=ctx.workspace_id,
        owner_id=ctx.user_id,
        next_at=int(time.time()) + body.interval_minutes * 60,
    )
    session.add(row)
    session.flush()
    core.audit(session, ctx, "schedule.create", row.id)
    session.commit()
    return _view(row)


@router.patch("/{schedule_id}")
def toggle(schedule_id: str, body: SetEnabled, ctx: flow.Identity, session: flow.Database):
    row = session.scalar(_owned(ctx).where(Schedule.id == schedule_id).with_for_update())
    if not row:
        raise HTTPException(404, "未找到计划")
    if row.enabled != body.enabled:
        row.enabled, row.lease, row.lease_until, row.attempts = body.enabled, None, 0, 0
        if body.enabled:
            row.next_at = int(time.time()) + row.interval_minutes * 60
        core.audit(session, ctx, "schedule.resume" if body.enabled else "schedule.pause", row.id)
        session.commit()
    return _view(row)


@dataclass(frozen=True)
class Slot:
    id: str
    token: str
    due: int
    interval: int
    attempt: int
    tenant: str
    workspace: str
    owner: str
    version: str
    question: str


def _claim():
    now = int(time.time())
    available = (Schedule.enabled.is_(True), Schedule.next_at <= now, Schedule.lease_until <= now)
    with core.WorkerSessionLocal.begin() as session:
        row = session.scalar(
            select(Schedule)
            .where(*available)
            .order_by(Schedule.next_at, Schedule.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if not row:
            return None
        token = core.uid()
        count = row.attempts + 1
        result = session.execute(
            update(Schedule)
            .where(Schedule.id == row.id, *available)
            .values(lease=token, lease_until=now + 360, attempts=count)
        )
        if not result.rowcount:
            return None
        return Slot(
            row.id,
            token,
            row.next_at,
            row.interval_minutes * 60,
            count,
            row.tenant_id,
            row.workspace_id,
            row.owner_id,
            row.workflow_id,
            row.input,
        )


def _identity(slot):
    if os.getenv("AGENTOS_DEMO") == "1":
        for ctx in core._demo_members.values():
            if (ctx.tenant_id, ctx.workspace_id, ctx.user_id) == (
                slot.tenant,
                slot.workspace,
                slot.owner,
            ):
                return ctx
    with core.SessionLocal() as session:
        session.info["rls"] = {"user_id": slot.owner}
        membership = session.scalar(
            select(core.Membership).where(
                core.Membership.subject == slot.owner,
                core.Membership.tenant_id == slot.tenant,
                core.Membership.workspace_id == slot.workspace,
            )
        )
        if membership:
            return core.Context(
                tenant_id=slot.tenant,
                workspace_id=slot.workspace,
                user_id=slot.owner,
                role=membership.role,
            )
    return None


def process_next_schedule():
    slot = _claim()
    if slot is None:
        return False
    now = int(time.time())
    done = dict(lease=None, lease_until=0, attempts=0)
    try:
        ctx = _identity(slot)
        if ctx is None:
            done.update(enabled=False, last_error="成员资格已失效，计划暂停")
        elif slot.attempt > 3:
            with core.SessionLocal() as session:
                core.scope_session(session, ctx)
                prior = session.scalar(
                    select(flow.CanvasRun).where(
                        *core.scope(flow.CanvasRun, ctx),
                        flow.CanvasRun.owner_id == slot.owner,
                        flow.CanvasRun.request_key == f"schedule/{slot.id}/{slot.due}",
                    )
                )
                done.update(
                    last_run_id=prior.id if prior else None, last_error="该时段多次中断，请核对运行记录"
                )
        else:
            with core.SessionLocal() as session:
                core.scope_session(session, ctx)
                result = flow.start(
                    slot.version,
                    flow.Start(input=slot.question),
                    ctx,
                    session,
                    f"schedule/{slot.id}/{slot.due}",
                )
                done.update(last_run_id=result["id"], last_error=result.get("error"))
    except HTTPException as exc:
        done["last_error"] = f"运行未获准（HTTP {exc.status_code}）"
    except Exception:
        if slot.attempt < 3:
            done = dict(lease=None, lease_until=now + 30, last_error="提交失败，等待重试")
        else:
            done["last_error"] = "该时段连续提交失败"
    if not done["lease_until"]:
        elapsed = max(0, int(time.time()) - slot.due)
        done["next_at"] = slot.due + (elapsed // slot.interval + 1) * slot.interval
    with core.WorkerSessionLocal.begin() as session:
        session.execute(
            update(Schedule)
            .where(Schedule.id == slot.id, Schedule.lease == slot.token, Schedule.enabled.is_(True))
            .values(**done)
        )
    return True

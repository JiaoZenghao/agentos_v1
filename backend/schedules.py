"""Workspace timers submit pinned workflow versions under the owner's current membership."""

import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from croniter import croniter
from fastapi import APIRouter, HTTPException
from pydantic import Field, model_validator
from sqlalchemy import BigInteger, ForeignKey, String, select, update
from sqlalchemy.orm import Mapped, mapped_column

from . import platform_core as core
from . import workflows as flow

router = APIRouter(prefix="/schedules", tags=["schedules"])


class ScheduleFields:
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=core.uid)
    tenant_id: Mapped[str] = mapped_column(String(128))
    workspace_id: Mapped[str] = mapped_column(String(128))
    owner_id: Mapped[str] = mapped_column(String(255))
    workflow_id: Mapped[str] = mapped_column(ForeignKey("workflow_versions.id"))
    input: Mapped[str]
    next_at: Mapped[int] = mapped_column(BigInteger, index=True)
    enabled: Mapped[bool] = mapped_column(default=True)
    lease: Mapped[str | None] = mapped_column(String(36))
    lease_until: Mapped[int] = mapped_column(BigInteger, default=0)
    attempts: Mapped[int] = mapped_column(default=0)
    last_run_id: Mapped[str | None] = mapped_column(String(36))
    last_error: Mapped[str | None] = mapped_column(String(200))


class Schedule(ScheduleFields, core.Base):
    __tablename__ = "workflow_schedules"
    interval_minutes: Mapped[int]
    cron_expression = timezone = None


class CronSchedule(ScheduleFields, core.Base):
    # Older workers only poll workflow_schedules and cannot interpret cron timing.
    __tablename__ = "workflow_cron_schedules"
    cron_expression: Mapped[str] = mapped_column(String(120))
    timezone: Mapped[str] = mapped_column(String(100))
    interval_minutes = None


class NewSchedule(flow.Strict):
    workflow_id: str = Field(min_length=1, max_length=36)
    input: str = Field(min_length=1, max_length=4000)
    interval_minutes: int | None = Field(default=None, ge=1, le=43200)
    cron_expression: str | None = Field(default=None, min_length=1, max_length=120)
    timezone: str | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_timing(self):
        if self.cron_expression is None:
            if self.interval_minutes is None or self.timezone is not None:
                raise ValueError("请设置间隔，或同时指定 Cron 和时区")
        else:
            if self.interval_minutes is not None or not self.timezone:
                raise ValueError("Cron 计划需要时区，且不能同时指定间隔")
            if len(self.cron_expression.split()) != 5 or not re.fullmatch(r"[0-9*/ ,\-]+", self.cron_expression):
                raise ValueError("请输入五段数字 Cron 表达式")
            try:
                next_cron(self.cron_expression, self.timezone, int(time.time()))
            except (ValueError, KeyError) as exc:
                raise ValueError("无效的 Cron 表达式或 IANA 时区") from exc
        return self


def next_cron(expression, zone, after):
    local_time = datetime.fromtimestamp(after, ZoneInfo(zone))
    return int(croniter(expression, local_time, max_years_between_matches=8).get_next())


def next_due(interval_minutes, expression, zone, now, previous=None):
    if expression is not None:
        return next_cron(expression, zone, now)
    period = interval_minutes * 60
    if previous is None:
        return now + period
    return previous + (max(0, now - previous) // period + 1) * period


class SetEnabled(flow.Strict):
    enabled: bool


def _view(row):
    return dict(
        id=row.id,
        workflow_id=row.workflow_id,
        input=row.input,
        interval_minutes=row.interval_minutes,
        cron_expression=row.cron_expression,
        timezone=row.timezone,
        next_at=datetime.fromtimestamp(row.next_at, timezone.utc),
        enabled=row.enabled,
        last_run_id=row.last_run_id,
        last_error=row.last_error,
    )


def _owned(model, ctx):
    return select(model).where(*core.scope(model, ctx), model.owner_id == ctx.user_id)


@router.get("")
def schedules(ctx: flow.Identity, session: flow.Database):
    rows = []
    for model in (Schedule, CronSchedule):
        rows.extend(session.scalars(_owned(model, ctx).order_by(model.next_at, model.id).limit(200)))
    rows.sort(key=lambda row: (row.next_at, row.id))
    return [_view(row) for row in rows[:200]]


@router.post("", status_code=201)
def create(body: NewSchedule, ctx: flow.Identity, session: flow.Database):
    flow._version(session, ctx, body.workflow_id)
    model = CronSchedule if body.cron_expression else Schedule
    row = model(
        **body.model_dump(exclude_none=True),
        tenant_id=ctx.tenant_id,
        workspace_id=ctx.workspace_id,
        owner_id=ctx.user_id,
        next_at=next_due(body.interval_minutes, body.cron_expression, body.timezone, int(time.time())),
    )
    session.add(row)
    session.flush()
    core.audit(session, ctx, "schedule.create", row.id)
    session.commit()
    return _view(row)


@router.patch("/{schedule_id}")
def toggle(schedule_id: str, body: SetEnabled, ctx: flow.Identity, session: flow.Database):
    for model in (Schedule, CronSchedule):
        row = session.scalar(_owned(model, ctx).where(model.id == schedule_id).with_for_update())
        if row is not None:
            break
    if not row:
        raise HTTPException(404, "未找到计划")
    if row.enabled != body.enabled:
        row.enabled, row.lease, row.lease_until, row.attempts = body.enabled, None, 0, 0
        if body.enabled:
            row.next_at = next_due(row.interval_minutes, row.cron_expression, row.timezone, int(time.time()))
        core.audit(session, ctx, "schedule.resume" if body.enabled else "schedule.pause", row.id)
        session.commit()
    return _view(row)


@dataclass(frozen=True)
class Slot:
    id: str
    token: str
    due: int
    interval_minutes: int | None
    cron_expression: str | None
    timezone: str | None
    attempt: int
    tenant: str
    workspace: str
    owner: str
    version: str
    question: str


def _claim():
    now = int(time.time())
    with core.WorkerSessionLocal.begin() as session:
        candidates = []
        for model in (Schedule, CronSchedule):
            available = (model.enabled.is_(True), model.next_at <= now, model.lease_until <= now)
            row = session.scalar(
                select(model).where(*available).order_by(model.next_at, model.id)
                .limit(1).with_for_update(skip_locked=True)
            )
            if row is not None:
                candidates.append((row, available))
        if not candidates:
            return None
        row, available = min(candidates, key=lambda item: (item[0].next_at, item[0].id))
        model = type(row)
        token = core.uid()
        count = row.attempts + 1
        result = session.execute(
            update(model)
            .where(model.id == row.id, *available)
            .values(lease=token, lease_until=now + 360, attempts=count)
        )
        if not result.rowcount:
            return None
        return Slot(
            row.id,
            token,
            row.next_at,
            row.interval_minutes,
            row.cron_expression,
            row.timezone,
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
        done["next_at"] = next_due(
            slot.interval_minutes, slot.cron_expression, slot.timezone, int(time.time()), slot.due
        )
    model = CronSchedule if slot.cron_expression else Schedule
    with core.WorkerSessionLocal.begin() as session:
        session.execute(
            update(model)
            .where(model.id == slot.id, model.lease == slot.token, model.enabled.is_(True))
            .values(**done)
        )
    return True

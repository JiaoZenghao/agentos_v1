"""Platform data and transaction boundaries shared by the API and workers."""

import os
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal
from uuid import uuid4

from fastapi import Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict
from sqlalchemy import (
    DateTime,
    Integer,
    JSON,
    Numeric,
    String,
    create_engine,
    event,
    func,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from .auth import subject_from_token
from .model_catalog import ModelDenied, cost_cny, require_model
from .telemetry import current_traceparent


def now() -> datetime:
    return datetime.now(UTC)


def uid() -> str:
    return str(uuid4())


def make_engine(url):
    options = {"check_same_thread": False, "timeout": 30} if url.startswith("sqlite") else {}
    engine = create_engine(url, connect_args=options, pool_pre_ping=True)
    if engine.dialect.name == "sqlite":

        @event.listens_for(engine, "connect")
        def foreign_keys(connection, _record):
            connection.execute("PRAGMA foreign_keys=ON")

    return engine


database_url = os.getenv("DATABASE_URL", "sqlite:///./agentos.db")
engine = make_engine(database_url)
worker_url = os.getenv("WORKER_DATABASE_URL")
worker_engine = make_engine(worker_url) if worker_url and worker_url != database_url else engine
SessionLocal = sessionmaker(engine, expire_on_commit=False)
WorkerSessionLocal = sessionmaker(worker_engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Context(BaseModel):
    model_config = ConfigDict(frozen=True)
    tenant_id: str
    workspace_id: str
    user_id: str
    role: Literal["member", "reviewer", "admin"]


class Membership(Base):
    __tablename__ = "memberships"
    subject: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(16))


class WorkspacePolicy(Base):
    __tablename__ = "workspace_policies"
    tenant_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    active_id: Mapped[str] = mapped_column(String(64), default="builtin-v1")
    monthly_limit: Mapped[int] = mapped_column(Integer, default=1000)


class Release(Base):
    __tablename__ = "platform_releases"
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=uid)
    tenant_id: Mapped[str] = mapped_column(String(128), index=True)
    workspace_id: Mapped[str] = mapped_column(String(128), index=True)
    prompt: Mapped[str]
    model_alias: Mapped[str] = mapped_column(String(128))
    tools: Mapped[list] = mapped_column(JSON)
    knowledge_ids: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class MonthlyUsage(Base):
    __tablename__ = "monthly_usage"
    tenant_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    period: Mapped[str] = mapped_column(String(7), primary_key=True)
    runs: Mapped[int] = mapped_column(Integer, default=0)


class PlatformRun(Base):
    __tablename__ = "platform_runs"
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=uid)
    tenant_id: Mapped[str] = mapped_column(String(128), index=True)
    workspace_id: Mapped[str] = mapped_column(String(128), index=True)
    user_id: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(64), default="queued")
    release_id: Mapped[str] = mapped_column(String(64))
    model_alias: Mapped[str] = mapped_column(String(128))
    prompt: Mapped[str]
    tools: Mapped[list] = mapped_column(JSON)
    knowledge_ids: Mapped[list] = mapped_column(JSON)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    traceparent: Mapped[str | None] = mapped_column(String(128))
    model_snapshot: Mapped[dict | None] = mapped_column(JSON)
    cost_cny: Mapped[Decimal | None] = mapped_column(Numeric(32, 12))
    price_version: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AuditEntry(Base):
    __tablename__ = "audit_entries"
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=uid)
    tenant_id: Mapped[str] = mapped_column(String(128), index=True)
    workspace_id: Mapped[str] = mapped_column(String(128), index=True)
    user_id: Mapped[str] = mapped_column(String(255))
    action: Mapped[str] = mapped_column(String(128))
    resource: Mapped[str] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


@event.listens_for(Session, "after_begin")
def _rls_context(session, transaction, connection):
    if connection.dialect.name != "postgresql" or transaction.nested:
        return
    values = session.info.get("rls", {})
    for name, value in values.items():
        connection.execute(
            text("SELECT set_config(:name, :value, true)"), {"name": f"app.{name}", "value": value}
        )


def scope_session(session: Session, ctx: Context) -> None:
    if session.in_transaction():
        raise RuntimeError("Scope a session before its first query")
    session.info["rls"] = {
        "tenant_id": ctx.tenant_id,
        "workspace_id": ctx.workspace_id,
        "user_id": ctx.user_id,
    }


_bearer = HTTPBearer(auto_error=False)
_demo_members = {
    "dev-alice": Context(tenant_id="acme", workspace_id="finance", user_id="alice", role="member"),
    "dev-reviewer": Context(
        tenant_id="acme", workspace_id="finance", user_id="reviewer", role="reviewer"
    ),
    "dev-admin": Context(tenant_id="acme", workspace_id="finance", user_id="admin", role="admin"),
    "dev-bob": Context(tenant_id="contoso", workspace_id="operations", user_id="bob", role="member"),
}


def context(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    x_workspace_id: str | None = Header(default=None),
) -> Context:
    if credentials is None:
        raise HTTPException(401, "Bearer token required", headers={"WWW-Authenticate": "Bearer"})
    token = credentials.credentials
    if os.getenv("AGENTOS_DEMO") == "1" and token in _demo_members:
        ctx = _demo_members[token]
        if x_workspace_id and x_workspace_id != ctx.workspace_id:
            raise HTTPException(403, "No workspace membership")
        return ctx
    members = memberships(subject_from_token(token), x_workspace_id)
    if not members:
        raise HTTPException(403, "No workspace membership")
    return members[0]


def memberships(subject: str, workspace_id: str | None = None) -> list[Context]:
    with SessionLocal() as session:
        session.info["rls"] = {"user_id": subject}
        query = select(Membership).where(Membership.subject == subject)
        if workspace_id is not None:
            query = query.where(Membership.workspace_id == workspace_id)
        return [
            Context(
                tenant_id=member.tenant_id,
                workspace_id=member.workspace_id,
                user_id=subject,
                role=member.role,
            )
            for member in session.scalars(query.order_by(Membership.workspace_id))
        ]


def account_workspaces(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> list[Context]:
    if credentials is None:
        raise HTTPException(401, "Bearer token required", headers={"WWW-Authenticate": "Bearer"})
    if os.getenv("AGENTOS_DEMO") == "1" and credentials.credentials in _demo_members:
        return [_demo_members[credentials.credentials]]
    return memberships(subject_from_token(credentials.credentials))


def db(ctx: Context = Depends(context)) -> Iterator[Session]:
    with SessionLocal() as session:
        scope_session(session, ctx)
        yield session


def admin(ctx: Context = Depends(context)) -> Context:
    if ctx.role != "admin":
        raise HTTPException(403, "Workspace administrator required")
    return ctx


def scope(model, ctx: Context):
    return (model.tenant_id == ctx.tenant_id, model.workspace_id == ctx.workspace_id)


def audit(session: Session, ctx: Context, action: str, resource: str) -> None:
    session.add(
        AuditEntry(
            tenant_id=ctx.tenant_id,
            workspace_id=ctx.workspace_id,
            user_id=ctx.user_id,
            action=action,
            resource=str(resource),
        )
    )


def _ensure(session, table, values):
    dialect = session.get_bind().dialect.name
    insert = {"postgresql": pg_insert, "sqlite": sqlite_insert}[dialect]
    session.execute(insert(table).values(**values).on_conflict_do_nothing())


def policy_for_update(session: Session, ctx: Context) -> WorkspacePolicy:
    _ensure(session, WorkspacePolicy, {"tenant_id": ctx.tenant_id, "workspace_id": ctx.workspace_id})
    return session.scalars(
        select(WorkspacePolicy).where(*scope(WorkspacePolicy, ctx)).with_for_update()
    ).one()


def builtin_release():
    return {
        "id": "builtin-v1",
        "model_alias": os.getenv("MODEL_ALIAS", "default"),
        "prompt": "依据已授权的材料完成任务。证据不足时明确说明。",
        "tools": ["knowledge.search", "voucher.extract"],
        "knowledge_ids": [],
        "created_at": None,
    }


def authorized_route(ctx: Context, alias: str):
    try:
        return require_model(ctx.tenant_id, ctx.workspace_id, alias)
    except ModelDenied as error:
        raise HTTPException(403, str(error)) from None


def begin_run(session: Session, ctx: Context, kind: str, run_id: str | None = None) -> PlatformRun:
    """Reserve one accepted run in the caller's transaction, pinning its release."""
    policy = policy_for_update(session, ctx)
    accepted_at = now()
    period = accepted_at.strftime("%Y-%m")
    release = builtin_release()
    if policy.active_id != release["id"]:
        published = session.scalars(
            select(Release).where(*scope(Release, ctx), Release.id == policy.active_id)
        ).one()
        release = {name: getattr(published, name) for name in release}
    route = authorized_route(ctx, release["model_alias"])
    if route.monthly_run_limit is not None:
        first = accepted_at.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        used = session.scalar(
            select(func.count())
            .select_from(PlatformRun)
            .where(
                *scope(PlatformRun, ctx),
                PlatformRun.model_alias == route.alias,
                PlatformRun.created_at >= first,
            )
        )
        if used >= route.monthly_run_limit:
            raise HTTPException(429, "Monthly workspace model limit reached")
    _ensure(
        session,
        MonthlyUsage,
        {"tenant_id": ctx.tenant_id, "workspace_id": ctx.workspace_id, "period": period},
    )
    reserved = session.execute(
        update(MonthlyUsage)
        .where(
            *scope(MonthlyUsage, ctx),
            MonthlyUsage.period == period,
            MonthlyUsage.runs < policy.monthly_limit,
        )
        .values(runs=MonthlyUsage.runs + 1)
    )
    if reserved.rowcount != 1:
        raise HTTPException(429, "Monthly workspace run limit reached")
    run = PlatformRun(
        id=run_id or uid(),
        tenant_id=ctx.tenant_id,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        kind=kind,
        release_id=release["id"],
        prompt=release["prompt"],
        model_alias=release["model_alias"],
        tools=release["tools"],
        knowledge_ids=release["knowledge_ids"],
        price_version=route.price_version,
        model_snapshot=route.model_dump(mode="json"),
        created_at=accepted_at,
        traceparent=current_traceparent(),
    )
    session.add(run)
    session.flush()
    audit(session, ctx, "run.accepted", run.id)
    return run


def finish_run(
    session: Session, run: PlatformRun, status: str, input_tokens: int = 0, output_tokens: int = 0
):
    run.status = status
    run.input_tokens = input_tokens
    run.output_tokens = output_tokens
    run.cost_cny = cost_cny(run.model_snapshot, input_tokens, output_tokens)

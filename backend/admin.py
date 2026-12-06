from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .platform_core import (
    AuditEntry,
    Context,
    MonthlyUsage,
    PlatformRun,
    Release,
    WorkspacePolicy,
    admin,
    audit,
    authorized_route,
    builtin_release,
    context,
    db,
    now,
    policy_for_update,
    scope,
)

from .model_catalog import allowed_models

router = APIRouter()
Database = Annotated[Session, Depends(db)]
Admin = Annotated[Context, Depends(admin)]
Identity = Annotated[Context, Depends(context)]


class ReleaseInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    prompt: str = Field(min_length=1, max_length=16000)
    model_alias: str = Field(min_length=1, max_length=128)
    tools: list[str] = Field(
        default_factory=lambda: ["knowledge.search", "voucher.extract"], max_length=4
    )
    knowledge_ids: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(
        default_factory=list, max_length=256
    )


class QuotaInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(ge=0, le=10_000_000)


def release_view(row: Release) -> dict:
    return {
        name: getattr(row, name)
        for name in ("id", "model_alias", "prompt", "tools", "knowledge_ids", "created_at")
    }


@router.get("/admin/models")
def list_models(ctx: Admin):
    return allowed_models(ctx.tenant_id, ctx.workspace_id)


@router.get("/admin/releases")
def list_releases(ctx: Admin, session: Database):
    policy = session.get(WorkspacePolicy, (ctx.tenant_id, ctx.workspace_id))
    query = select(Release).where(*scope(Release, ctx)).order_by(Release.created_at.desc())
    return {
        "active_id": policy.active_id if policy else "builtin-v1",
        "releases": [release_view(r) for r in session.scalars(query)] + [builtin_release()],
    }


@router.post("/admin/releases", status_code=201)
def publish(body: ReleaseInput, ctx: Admin, session: Database):
    registered = {*builtin_release()["tools"], "projects.list", "projects.tasks"}
    authorized_route(ctx, body.model_alias)
    if set(body.tools) - registered or len(body.tools) != len(set(body.tools)):
        raise HTTPException(422, "Tools must be unique and registered")
    from .knowledge import check_library

    for knowledge_id in body.knowledge_ids:
        check_library(session, ctx, knowledge_id)
    policy = policy_for_update(session, ctx)
    release = Release(tenant_id=ctx.tenant_id, workspace_id=ctx.workspace_id, **body.model_dump())
    session.add(release)
    session.flush()
    policy.active_id = release.id
    audit(session, ctx, "release.publish", release.id)
    session.commit()
    return release_view(release)


@router.post("/admin/releases/{release_id}/activate")
def activate(release_id: str, ctx: Admin, session: Database):
    policy = policy_for_update(session, ctx)
    alias = builtin_release()["model_alias"]
    if release_id != "builtin-v1":
        alias = session.scalar(
            select(Release.model_alias).where(*scope(Release, ctx), Release.id == release_id)
        )
        if alias is None:
            raise HTTPException(404, "Release not found")
    authorized_route(ctx, alias)
    policy.active_id = release_id
    audit(session, ctx, "release.activate", release_id)
    session.commit()
    return {"active_id": release_id}


@router.get("/admin/quota")
def read_quota(ctx: Admin, session: Database):
    policy = session.get(WorkspacePolicy, (ctx.tenant_id, ctx.workspace_id))
    return {"limit": policy.monthly_limit if policy else 1000}


@router.put("/admin/quota")
def set_quota(body: QuotaInput, ctx: Admin, session: Database):
    policy = policy_for_update(session, ctx)
    policy.monthly_limit = body.limit
    audit(session, ctx, "quota.update", str(body.limit))
    session.commit()
    return {"limit": body.limit}


@router.get("/admin/usage")
def usage(ctx: Admin, session: Database):
    first = now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    period = first.strftime("%Y-%m")
    item = session.get(MonthlyUsage, (ctx.tenant_id, ctx.workspace_id, period))
    tokens = session.execute(
        select(
            func.sum(PlatformRun.input_tokens),
            func.sum(PlatformRun.output_tokens),
            func.sum(PlatformRun.cost_cny),
            func.count(PlatformRun.cost_cny),
        ).where(
            *scope(PlatformRun, ctx),
            PlatformRun.created_at >= first,
        )
    ).one()
    return {
        "period": period,
        "runs": item.runs if item else 0,
        **read_quota(ctx, session),
        "input_tokens": tokens[0] or 0,
        "output_tokens": tokens[1] or 0,
        "metered_cost_cny": format(tokens[2], "f") if tokens[2] is not None else None,
        "priced_runs": tokens[3],
    }


@router.get("/admin/audit")
def audit_log(ctx: Admin, session: Database):
    query = (
        select(AuditEntry)
        .where(*scope(AuditEntry, ctx))
        .order_by(AuditEntry.created_at.desc(), AuditEntry.id.desc())
        .limit(200)
    )
    return [
        {name: getattr(r, name) for name in ("id", "action", "resource", "user_id", "created_at")}
        for r in session.scalars(query)
    ]


@router.get("/runs")
def list_runs(ctx: Identity, session: Database):
    query = select(PlatformRun).where(*scope(PlatformRun, ctx))
    if ctx.role != "admin":
        query = query.where(PlatformRun.user_id == ctx.user_id)
    query = query.order_by(PlatformRun.created_at.desc(), PlatformRun.id.desc()).limit(100)
    fields = (
        "id",
        "kind",
        "status",
        "release_id",
        "model_alias",
        "price_version",
        "model_snapshot",
        "input_tokens",
        "output_tokens",
        "created_at",
    )
    return [
        {
            **{name: getattr(r, name) for name in fields},
            "cost_cny": format(r.cost_cny, "f") if r.cost_cny is not None else None,
        }
        for r in session.scalars(query)
    ]

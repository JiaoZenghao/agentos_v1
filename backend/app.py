from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

from . import admin, experiments, knowledge, marketplace, mcp_service, notebooks, projects, schedules, storyboards, vouchers, workflows
from .telemetry import configure_api
from .platform_core import Context, PlatformRun, SessionLocal, account_workspaces, context

app = FastAPI(title="企业 AgentOS", version="1.0")
for router in (
    admin.router,
    experiments.router,
    marketplace.router,
    storyboards.router,
    knowledge.router,
    mcp_service.router,
    notebooks.router,
    projects.router,
    schedules.router,
    vouchers.router,
    workflows.router,
):
    app.include_router(router, prefix="/api")


@app.get("/health")
def health():
    try:
        with SessionLocal() as session:
            session.execute(select(PlatformRun.id).limit(1))
            if session.get_bind().dialect.name == "postgresql" and not session.scalar(
                text("SELECT row_security_active('platform_runs'::regclass)")
            ):
                raise HTTPException(503, "API database role must enforce row-level security")
    except SQLAlchemyError:
        raise HTTPException(503, "Platform database unavailable or migration pending") from None
    return {"status": "ok"}


@app.get("/api/me")
def me(ctx: Context = Depends(context)):
    return ctx


@app.get("/api/workspaces")
def workspaces(items: list[Context] = Depends(account_workspaces)):
    return [item.model_dump(exclude={"user_id"}) for item in items]


configure_api(app, platform=True)

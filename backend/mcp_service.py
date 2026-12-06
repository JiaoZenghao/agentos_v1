"""Read-only Streamable HTTP MCP surface for the signed-in workspace."""

import json
import os

from fastapi import APIRouter, Depends, HTTPException, Response
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from . import platform_core as core
from . import projects
from .knowledge import check_library
from .retrieval import retrieve

router = APIRouter()
TOOL_NAME = "knowledge.search"


class SearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=2000)
    knowledge_id: str | None = Field(default=None, min_length=1, max_length=128)


SEARCH = types.Tool(
    name=TOOL_NAME,
    description="检索当前工作区允许访问的知识库，返回文档版本、引用位置与摘录。",
    input_schema=SearchArgs.model_json_schema(),
    annotations=types.ToolAnnotations(read_only_hint=True, open_world_hint=False),
)


class ProjectPage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=1_000_000)


class ProjectTasks(ProjectPage):
    project_id: str = Field(min_length=1, max_length=36)


PROJECTS = types.Tool(
    name="projects.list",
    description="分页列出当前工作区的共享项目。",
    input_schema=ProjectPage.model_json_schema(),
    annotations=types.ToolAnnotations(read_only_hint=True, open_world_hint=False),
)
TASKS = types.Tool(
    name="projects.tasks",
    description="分页列出当前工作区指定项目中的任务及其进度。",
    input_schema=ProjectTasks.model_json_schema(),
    annotations=types.ToolAnnotations(read_only_hint=True, open_world_hint=False),
)
MANAGED = (SEARCH, PROJECTS, TASKS)


def listed(ctx):
    with core.SessionLocal() as session:
        core.scope_session(session, ctx)
        policy = session.get(core.WorkspacePolicy, (ctx.tenant_id, ctx.workspace_id))
        if not policy or policy.active_id == "builtin-v1":
            return [SEARCH]
        release = session.get(core.Release, policy.active_id)
        if release and release.workspace_id == ctx.workspace_id and release.tenant_id == ctx.tenant_id:
            return [tool for tool in MANAGED if tool.name in release.tools]
        return []


def search(ctx, args):
    with core.SessionLocal() as session:
        core.scope_session(session, ctx)
        run = core.begin_run(session, ctx, "mcp")
        if TOOL_NAME not in run.tools:
            raise HTTPException(403, "当前发布版本未允许此工具")
        if args.knowledge_id:
            if run.knowledge_ids and args.knowledge_id not in run.knowledge_ids:
                raise HTTPException(403, "当前发布版本未允许此知识库")
            check_library(session, ctx, args.knowledge_id)
        # Retain a failure record when an external embedding/reranking service is unavailable.
        try:
            with session.begin_nested():
                citations = retrieve(session, ctx, args.query, args.knowledge_id, run.knowledge_ids)
        except Exception:
            core.finish_run(session, run, "failed")
            core.audit(session, ctx, "mcp.search.failed", run.id)
            session.commit()
            raise RuntimeError("知识库检索暂时不可用") from None
        core.finish_run(session, run, "completed")
        core.audit(session, ctx, "mcp.search.completed", run.id)
        session.commit()
        return {"run_id": run.id, "citations": citations}


def read_projects(ctx, name, args):
    with core.SessionLocal() as session:
        core.scope_session(session, ctx)
        run = core.begin_run(session, ctx, "mcp")
        if name not in run.tools:
            raise HTTPException(403, "当前发布版本未允许此工具")
        if name == TASKS.name:
            projects.get_project(session, ctx, args.project_id)
            model, view = projects.Task, projects.TaskView
            query = select(model).where(model.project_id == args.project_id)
        else:
            model, view = projects.Project, projects.ProjectView
            query = select(model)
        rows = session.scalars(
            query.where(*core.scope(model, ctx)).order_by(model.created_at.desc(), model.id)
            .offset(args.offset).limit(args.limit)
        )
        items = [view.model_validate(row).model_dump(mode="json") for row in rows]
        core.finish_run(session, run, "completed")
        core.audit(session, ctx, f"mcp.{name}.completed", run.id)
        session.commit()
        return {"run_id": run.id, "items": items}


class MCPResponse(Response):
    """The SDK owns the wire response, including request size and protocol checks."""

    def __init__(self, ctx: core.Context):
        super().__init__()
        self.ctx = ctx

    async def __call__(self, scope, receive, send):
        async def list_tools(_context, _params):
            return types.ListToolsResult(tools=await run_in_threadpool(listed, self.ctx))

        async def call_tool(_context, params):
            name = params.name
            arguments = params.arguments or {}
            try:
                if name == TOOL_NAME:
                    result = await run_in_threadpool(search, self.ctx, SearchArgs.model_validate(arguments))
                elif name in (PROJECTS.name, TASKS.name):
                    schema = ProjectTasks if name == TASKS.name else ProjectPage
                    result = await run_in_threadpool(read_projects, self.ctx, name, schema.model_validate(arguments))
                else:
                    return types.CallToolResult(
                        is_error=True, content=[types.TextContent(type="text", text="该工具未注册")]
                    )
            except HTTPException as error:
                message = f"{error.status_code} · {error.detail}"
            except Exception:
                message = "工具调用暂时不可用"
            else:
                return types.CallToolResult(
                    structured_content=result,
                    content=[types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))],
                )
            return types.CallToolResult(is_error=True, content=[types.TextContent(type="text", text=message)])

        server = Server("enterprise-agentos", version="1.0", on_list_tools=list_tools, on_call_tool=call_tool)

        hosts = os.getenv("MCP_ALLOWED_HOSTS", "127.0.0.1,127.0.0.1:*,localhost,localhost:*,api:8100")
        origins = os.getenv("MCP_ALLOWED_ORIGINS", "")
        security = TransportSecuritySettings(
            allowed_hosts=[h.strip() for h in hosts.split(",") if h.strip()],
            allowed_origins=[o.strip() for o in origins.split(",") if o.strip()],
        )
        manager = StreamableHTTPSessionManager(
            server,
            json_response=True,
            stateless=True,
            security_settings=security,
            max_request_body_size=65536,
        )
        async with manager.run():
            await manager.handle_request(scope, receive, send)


@router.post("/mcp", include_in_schema=False)
async def mcp_endpoint(ctx: core.Context = Depends(core.context)):
    return MCPResponse(ctx)

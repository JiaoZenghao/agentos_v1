"""Versioned canvas definitions and permission-scoped, checkpointed Agno test runs."""

import logging
import time
from datetime import datetime
from graphlib import CycleError, TopologicalSorter
from typing import Annotated, Literal

from agno.workflow import Condition, Step, Workflow
from agno.workflow.types import StepInput, StepOutput
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, UniqueConstraint, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from . import platform_core as core
from .knowledge import visible_documents
from .retrieval import retrieve
from .runtime_client import answer_question
from .telemetry import job_span

router = APIRouter(tags=["workflows"])
Identity = Annotated[core.Context, Depends(core.context)]
Database = Annotated[Session, Depends(core.db)]
NodeType = Literal["input", "retrieval", "agent", "condition", "human", "output"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Node(Strict):
    id: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,59}$")
    type: NodeType
    label: str = Field("", max_length=100)
    x: float | None = None
    y: float | None = None


class Edge(Strict):
    source: str
    target: str
    when: Literal["true", "false"] | None = None


class Graph(Strict):
    nodes: list[Node] = Field(min_length=2, max_length=40)
    edges: list[Edge] = Field(min_length=1, max_length=80)

    def order(self):
        predecessors = {node.id: [] for node in self.nodes}
        for edge in self.edges:
            predecessors[edge.target].append(edge.source)
        return list(TopologicalSorter(predecessors).static_order())

    @model_validator(mode="after")
    def valid(self):
        by_id = {node.id: node for node in self.nodes}
        entries = [node.id for node in self.nodes if node.type == "input"]
        if len(by_id) != len(self.nodes) or len(entries) != 1:
            raise ValueError("节点 ID 必须唯一，流程须有一个输入节点")
        incoming = set()
        outgoing = {key: [] for key in by_id}
        for edge in self.edges:
            if edge.source not in by_id or edge.target not in by_id:
                raise ValueError("连线指向不存在的节点")
            outgoing[edge.source].append(edge)
            incoming.add(edge.target)
        if set(by_id) - incoming != set(entries) or entries[0] in incoming:
            raise ValueError("全部节点须从输入节点可达")
        try:
            self.order()
        except CycleError:
            raise ValueError("流程不能包含环") from None
        for node in self.nodes:
            edges = outgoing[node.id]
            if node.type == "condition":
                if len(edges) != 2 or {edge.when for edge in edges} != {"true", "false"}:
                    raise ValueError("条件须有 true 与 false 两条分支")
            elif node.type == "output":
                if edges:
                    raise ValueError("输出节点不能有后继")
            elif len(edges) != 1 or edges[0].when:
                raise ValueError("普通节点应有一条无条件出线")
        return self

    def successor(self, node_id, branch=None):
        return next(
            (edge.target for edge in self.edges if edge.source == node_id and edge.when == branch), None
        )


class Publish(Strict):
    name: str = Field(min_length=1, max_length=120)
    graph: Graph
    evaluation: str = Field(default="", max_length=1600)


class Start(Strict):
    input: str = Field(min_length=1, max_length=4000)


class Review(Strict):
    approve: bool
    node_id: str = Field(min_length=1, max_length=60)


class WorkflowVersion(core.Base):
    __tablename__ = "workflow_versions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=core.uid)
    tenant_id: Mapped[str] = mapped_column(String(128))
    workspace_id: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(120))
    graph: Mapped[dict] = mapped_column(JSON)
    evaluation: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=core.now)


class CanvasRun(core.Base):
    __tablename__ = "workflow_tests"
    __table_args__ = (UniqueConstraint("tenant_id", "workspace_id", "owner_id", "request_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workflow_id: Mapped[str] = mapped_column(ForeignKey("workflow_versions.id"))
    tenant_id: Mapped[str] = mapped_column(String(128))
    workspace_id: Mapped[str] = mapped_column(String(128))
    owner_id: Mapped[str] = mapped_column(String(255))
    request_key: Mapped[str] = mapped_column(String(160))
    input: Mapped[str]
    status: Mapped[str] = mapped_column(String(20))
    node_id: Mapped[str] = mapped_column(String(60))
    output: Mapped[str] = mapped_column(default="")
    evidence: Mapped[list] = mapped_column(JSON, default=list)
    sources: Mapped[list] = mapped_column(JSON, default=list)
    trace: Mapped[list] = mapped_column(JSON, default=list)
    error: Mapped[str | None]
    lease: Mapped[str | None] = mapped_column(String(36))
    lease_until: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=core.now)


def _version(session, ctx, version_id):
    row = session.scalar(
        select(WorkflowVersion).where(
            *core.scope(WorkflowVersion, ctx), WorkflowVersion.id == version_id
        )
    )
    if row is None:
        raise HTTPException(404, "未找到流程版本")
    return row


def _version_info(row):
    return {name: getattr(row, name) for name in ("id", "name", "graph", "evaluation", "created_at")}


@router.get("/workflows")
def versions(ctx: Identity, session: Database):
    rows = session.scalars(
        select(WorkflowVersion)
        .where(*core.scope(WorkflowVersion, ctx))
        .order_by(WorkflowVersion.created_at.desc())
        .limit(200)
    )
    return [_version_info(row) for row in rows]


@router.post("/workflows", status_code=201)
def publish(body: Publish, ctx: Annotated[core.Context, Depends(core.admin)], session: Database):
    row = WorkflowVersion(
        tenant_id=ctx.tenant_id,
        workspace_id=ctx.workspace_id,
        name=body.name,
        graph=body.graph.model_dump(),
        evaluation=body.evaluation or "通过图结构与节点白名单校验",
    )
    session.add(row)
    session.flush()
    core.audit(session, ctx, "workflow.publish", row.id)
    session.commit()
    return _version_info(row)


def _visible_runs(ctx):
    owner = CanvasRun.owner_id == ctx.user_id
    include = or_(owner, CanvasRun.status == "waiting") if ctx.role in {"reviewer", "admin"} else owner
    return select(CanvasRun).where(*core.scope(CanvasRun, ctx), include)


def _run(session, ctx, run_id):
    row = session.scalar(_visible_runs(ctx).where(CanvasRun.id == run_id))
    if row is None:
        raise HTTPException(404, "未找到流程试运行")
    return row


def _can_read(session, ctx, row):
    if not row.sources:
        return True
    from .knowledge import Document

    visible = visible_documents(ctx).with_only_columns(Document.id).where(Document.id.in_(row.sources))
    return set(session.scalars(visible)) == set(row.sources)


def _info(session, ctx, row, detail=True):
    fields = ("id", "workflow_id", "status", "node_id", "created_at")
    view = {key: getattr(row, key) for key in fields}
    if detail:
        readable = _can_read(session, ctx, row)
        view.update(
            trace=row.trace,
            error=row.error,
            output=row.output if readable else "",
            evidence=row.evidence if readable else [],
            redacted=not readable,
        )
    return view


@router.get("/workflow-runs")
def history(ctx: Identity, session: Database):
    return [
        _info(session, ctx, row, detail=False)
        for row in session.scalars(_visible_runs(ctx).order_by(CanvasRun.created_at.desc()).limit(200))
    ]


@router.get("/workflow-runs/{run_id}")
def snapshot(run_id: str, ctx: Identity, session: Database):
    return _info(session, ctx, _run(session, ctx, run_id))


def _drive(session, owner, row, graph):
    """Each native Step commits a cursor before the next Step enters user code."""
    token = core.uid()
    now = int(time.time())
    claim = session.execute(
        update(CanvasRun)
        .where(CanvasRun.id == row.id, CanvasRun.status == "running", CanvasRun.lease_until <= now)
        .values(lease=token, lease_until=now + 300)
    )
    session.commit()
    if claim.rowcount != 1:
        session.refresh(row)
        return
    by_id = {node.id: node for node in graph.nodes}
    platform = session.get(core.PlatformRun, row.id)

    def make_step(node):
        def selected(step_input: StepInput):
            return row.status == "running" and row.node_id == node.id

        def execute(step_input: StepInput):
            next_id = graph.successor(node.id)
            values = {}
            usage = {}
            if not _can_read(session, owner, row):
                raise PermissionError("source permission changed")
            if node.type == "retrieval":
                evidence = retrieve(session, owner, row.input, None, platform.knowledge_ids)
                values["evidence"] = evidence
                values["sources"] = sorted(set(row.sources) | {item["document_id"] for item in evidence})
                if not evidence:
                    values["output"] = "可见资料中没有足够证据回答这个问题。"
            elif node.type == "agent":
                with job_span("workflow.agent", platform.traceparent, row.id):
                    answer, usage = answer_question(
                        row.input,
                        row.evidence,
                        model_alias=platform.model_alias,
                        expected_model=platform.model_snapshot,
                        prompt=platform.prompt,
                        tenant_id=owner.tenant_id,
                        workspace_id=owner.workspace_id,
                        user_id=owner.user_id,
                        run_id=f"{row.id}:{node.id}",
                    )
                values["output"] = answer
            elif node.type == "condition":
                next_id = graph.successor(node.id, "true" if row.evidence else "false")
            elif node.type == "human":
                values["status"] = "waiting"
                next_id = None
            elif node.type == "input":
                values["output"] = row.input
            elif node.type == "output":
                values["status"] = "completed"
            status = values.get("status", "running")
            values.update(
                node_id=next_id or node.id,
                lease_until=int(time.time()) + 300 if status == "running" else 0,
                lease=token if status == "running" else None,
                trace=[*row.trace, {"node_id": node.id, "type": node.type, "status": status}],
            )
            changed = session.execute(
                update(CanvasRun)
                .where(CanvasRun.id == row.id, CanvasRun.lease == token)
                .values(**values)
            )
            if changed.rowcount != 1:
                session.rollback()
                raise RuntimeError("flow ownership changed")
            core.finish_run(
                session,
                platform,
                status,
                input_tokens=platform.input_tokens + usage.get("input_tokens", 0),
                output_tokens=platform.output_tokens + usage.get("output_tokens", 0),
            )
            core.audit(session, owner, "workflow.step." + node.type, row.id)
            session.commit()
            session.refresh(row)
            return StepOutput(content=node.id)

        return Condition(
            name="visit-" + node.id,
            evaluator=selected,
            steps=[Step(name=node.id, executor=execute, max_retries=0)],
        )

    try:
        result = Workflow(
            id=row.workflow_id,
            name="canvas-test",
            telemetry=False,
            steps=[make_step(by_id[key]) for key in graph.order()],
        ).run(row.id)
        if row.status == "running" or getattr(result.status, "value", "") == "ERROR":
            raise RuntimeError("flow did not reach a checkpoint")
    except Exception:
        logging.getLogger(__name__).exception("Workflow test %s interrupted", row.id)
        session.rollback()
        changed = session.execute(
            update(CanvasRun)
            .where(CanvasRun.id == row.id, CanvasRun.lease == token)
            .values(
                status="failed", error="试运行中断，请检查知识权限或模型服务", lease=None, lease_until=0
            )
        )
        if changed.rowcount:
            platform.status = "failed"
            core.audit(session, owner, "workflow.failed", row.id)
        session.commit()
        session.refresh(row)


@router.post("/workflows/{version_id}/runs", status_code=201)
def start(
    version_id: str,
    body: Start,
    ctx: Identity,
    session: Database,
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=160)],
):
    version = _version(session, ctx, version_id)
    graph = Graph.model_validate(version.graph)
    existing = select(CanvasRun).where(
        *core.scope(CanvasRun, ctx), CanvasRun.owner_id == ctx.user_id, CanvasRun.request_key == key
    )
    row = session.scalar(existing)
    if not row:
        row = CanvasRun(
            id=core.uid(),
            tenant_id=ctx.tenant_id,
            workspace_id=ctx.workspace_id,
            owner_id=ctx.user_id,
            workflow_id=version_id,
            request_key=key,
            input=body.input,
            status="running",
            node_id=next(node.id for node in graph.nodes if node.type == "input"),
        )
        try:
            session.add(row)
            session.flush()
            platform = core.begin_run(session, ctx, "workflow.test", run_id=row.id)
            if (
                any(n.type in ("retrieval", "agent") for n in graph.nodes)
                and "knowledge.search" not in platform.tools
            ):
                raise HTTPException(403, "当前发布版本未启用知识问答")
            core.audit(session, ctx, "workflow.test", row.id)
            session.commit()
        except IntegrityError:
            session.rollback()
            row = session.scalar(existing)
            if not row:
                raise
    if row.workflow_id != version_id or row.input != body.input:
        raise HTTPException(409, "幂等键已用于另一试运行")
    if row.status == "running":
        _drive(session, ctx, row, graph)
    return _info(session, ctx, row)


@router.post("/workflow-runs/{run_id}/advance")
def advance(run_id: str, ctx: Identity, session: Database):
    row = _run(session, ctx, run_id)
    if row.owner_id != ctx.user_id:
        raise HTTPException(403, "仅发起人可继续试运行")
    if row.status == "running":
        _drive(session, ctx, row, Graph.model_validate(_version(session, ctx, row.workflow_id).graph))
    return _info(session, ctx, row)


@router.post("/workflow-runs/{run_id}/review")
def review(run_id: str, body: Review, ctx: Identity, session: Database):
    if ctx.role not in {"admin", "reviewer"}:
        raise HTTPException(403, "需要复核权限")
    row = _run(session, ctx, run_id)
    if row.status != "waiting" or body.node_id != row.node_id:
        raise HTTPException(409, "待复核节点已变更")
    if body.approve and not _can_read(session, ctx, row):
        raise HTTPException(403, "无权复核包含私有证据的结果")
    graph = Graph.model_validate(_version(session, ctx, row.workflow_id).graph)
    status = "running" if body.approve else "rejected"
    decision = "approved" if body.approve else "rejected"
    changed = session.execute(
        update(CanvasRun)
        .where(CanvasRun.id == row.id, CanvasRun.status == "waiting", CanvasRun.node_id == row.node_id)
        .values(
            status=status,
            node_id=graph.successor(row.node_id) if body.approve else row.node_id,
            trace=[*row.trace, {"node_id": row.node_id, "type": "human", "status": decision}],
        )
    )
    if not changed.rowcount:
        raise HTTPException(409, "复核已处理")
    session.get(core.PlatformRun, row.id).status = status
    core.audit(session, ctx, "workflow.review." + decision, row.id)
    session.commit()
    session.refresh(row)
    if body.approve and (
        row.owner_id == ctx.user_id
        or any(n.id == row.node_id and n.type == "output" for n in graph.nodes)
    ):
        _drive(session, ctx, row, graph)
    return _info(session, ctx, row)

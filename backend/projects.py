"""Projects and task ownership within an authenticated workspace."""

import json
from datetime import datetime
from uuid import NAMESPACE_URL, uuid5
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import DateTime, ForeignKeyConstraint, String, Text, UniqueConstraint, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Mapped, Session, mapped_column

from . import platform_core as core

router = APIRouter(prefix="/projects", tags=["projects"])
Identity = Annotated[core.Context, Depends(core.context)]
Database = Annotated[Session, Depends(core.db)]
Title = Annotated[str, Field(min_length=1, max_length=120)]
RequestKey = Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=160)]
TaskStatus = Literal["todo", "in_progress", "done"]


class Project(core.Base):
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("tenant_id", "workspace_id", "id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=core.uid)
    tenant_id: Mapped[str] = mapped_column(String(128))
    workspace_id: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=core.now)


class Task(core.Base):
    __tablename__ = "project_tasks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "workspace_id", "project_id"],
            ["projects.tenant_id", "projects.workspace_id", "projects.id"],
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=core.uid)
    tenant_id: Mapped[str] = mapped_column(String(128))
    workspace_id: Mapped[str] = mapped_column(String(128))
    project_id: Mapped[str] = mapped_column(String(36), index=True)
    title: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="todo")
    assignee_id: Mapped[str | None] = mapped_column(String(255))
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=core.now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=core.now)
    revision: Mapped[int] = mapped_column(default=1)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NewProject(Input):
    name: Title
    description: str = Field("", max_length=4000)


class NewTask(Input):
    title: Title
    description: str = Field("", max_length=4000)


class ChangeTask(Input):
    revision: int = Field(ge=1)
    status: TaskStatus | None = None
    assignment: Literal["claim", "release"] | None = None

    @model_validator(mode="after")
    def validate_change(self):
        if self.status is None and self.assignment is None:
            raise ValueError("请选择任务操作")
        return self


class ProjectView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    description: str
    created_by: str
    created_at: datetime


class TaskView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    title: str
    description: str
    status: TaskStatus
    assignee_id: str | None
    created_by: str
    created_at: datetime
    updated_at: datetime
    revision: int


class ProjectDetail(ProjectView):
    tasks: list[TaskView]


def get_project(session: Session, ctx: core.Context, project_id: str) -> Project:
    project = session.scalar(select(Project).where(*core.scope(Project, ctx), Project.id == project_id))
    if project is None:
        raise HTTPException(404, "找不到项目")
    return project


def create_record(session, ctx, model, key, fields, action):
    values = {
        "tenant_id": ctx.tenant_id,
        "workspace_id": ctx.workspace_id,
        "created_by": ctx.user_id,
        **fields,
    }
    if key is None:
        record = model(**values)
        session.add(record)
        session.flush()
    else:
        identity = json.dumps(
            [action, ctx.tenant_id, ctx.workspace_id, ctx.user_id, fields.get("project_id"), key]
        )
        record_id = str(uuid5(NAMESPACE_URL, identity))
        insert = {"postgresql": pg_insert, "sqlite": sqlite_insert}[session.get_bind().dialect.name]
        result = session.execute(
            insert(model).values(id=record_id, **values).on_conflict_do_nothing(index_elements=["id"])
        )
        record = session.get(model, record_id)
        if not result.rowcount:
            if record is None or any(getattr(record, name) != value for name, value in values.items()):
                raise HTTPException(409, "该请求标识已用于其他内容")
            return record
    core.audit(session, ctx, action, record.id)
    session.commit()
    return record


@router.get("", response_model=list[ProjectView])
def list_projects(ctx: Identity, session: Database):
    return list(
        session.scalars(
            select(Project)
            .where(*core.scope(Project, ctx))
            .order_by(Project.created_at.desc(), Project.id)
        )
    )


@router.post("", response_model=ProjectView, status_code=201)
def create_project(body: NewProject, ctx: Identity, session: Database, key: RequestKey = None):
    return create_record(session, ctx, Project, key, body.model_dump(), "project.create")


@router.get("/{project_id}", response_model=ProjectDetail)
def project_detail(project_id: str, ctx: Identity, session: Database):
    project = get_project(session, ctx, project_id)
    tasks = session.scalars(
        select(Task)
        .where(*core.scope(Task, ctx), Task.project_id == project.id)
        .order_by(Task.created_at.desc(), Task.id)
    )
    return {**ProjectView.model_validate(project).model_dump(), "tasks": list(tasks)}


@router.post("/{project_id}/tasks", response_model=TaskView, status_code=201)
def create_task(
    project_id: str, body: NewTask, ctx: Identity, session: Database, key: RequestKey = None
):
    project = get_project(session, ctx, project_id)
    return create_record(
        session, ctx, Task, key, {"project_id": project.id, **body.model_dump()}, "task.create"
    )


@router.patch("/{project_id}/tasks/{task_id}", response_model=TaskView)
def change_task(project_id: str, task_id: str, body: ChangeTask, ctx: Identity, session: Database):
    scope = (*core.scope(Task, ctx), Task.project_id == project_id, Task.id == task_id)
    task = session.scalar(select(Task).where(*scope))
    if task is None:
        raise HTTPException(404, "找不到任务")
    if task.revision != body.revision:
        raise HTTPException(409, "任务已有更新，请刷新后重试")

    assignee = task.assignee_id
    can_update = assignee == ctx.user_id or ctx.role == "admin"
    if body.assignment == "claim":
        if assignee is not None and assignee != ctx.user_id:
            raise HTTPException(409, "任务已由其他成员认领")
        assignee = ctx.user_id
        can_update = True
    elif body.assignment == "release":
        if assignee is not None and not can_update:
            raise HTTPException(403, "仅负责人或管理员可以释放任务")
        assignee = None
    if body.status is not None and not can_update:
        raise HTTPException(403, "请先认领任务再更新状态")

    status = body.status or task.status
    if (assignee, status) == (task.assignee_id, task.status):
        return task
    result = session.execute(
        update(Task)
        .where(*scope, Task.revision == body.revision)
        .values(assignee_id=assignee, status=status, revision=body.revision + 1, updated_at=core.now())
    )
    if not result.rowcount:
        raise HTTPException(409, "任务已有更新，请刷新后重试")
    core.audit(session, ctx, f"task.{body.assignment or 'status'}", task.id)
    session.commit()
    return task

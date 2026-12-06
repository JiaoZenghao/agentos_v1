"""Private notebooks and source-grounded writing with immutable employee profiles."""

import hashlib
import json
from datetime import datetime
from typing import Annotated
from uuid import NAMESPACE_URL, uuid5

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import JSON, DateTime, ForeignKey, String, Text, UniqueConstraint, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from . import knowledge as kb, platform_core as core

router = APIRouter()
Identity = Annotated[core.Context, Depends(core.context)]
Admin = Annotated[core.Context, Depends(core.admin)]
Database = Annotated[Session, Depends(core.db)]
Title = Annotated[str, Field(min_length=1, max_length=120)]
ShortID = Annotated[str, Field(min_length=1, max_length=36)]


class Workspace:
    tenant_id: Mapped[str] = mapped_column(String(128))
    workspace_id: Mapped[str] = mapped_column(String(128))


class Employee(Workspace, core.Base):
    __tablename__ = "digital_employees"
    __table_args__ = (UniqueConstraint("tenant_id", "workspace_id", "name", "version"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=core.uid)
    name: Mapped[str] = mapped_column(String(120))
    version: Mapped[int]
    instructions: Mapped[str] = mapped_column(Text)
    knowledge_ids: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=core.now)


class Notebook(Workspace, core.Base):
    __tablename__ = "notebooks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=core.uid)
    title: Mapped[str] = mapped_column(String(120))
    owner_id: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=core.now)


class Entry(Workspace, core.Base):
    __tablename__ = "notebook_entries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=core.uid)
    notebook_id: Mapped[str] = mapped_column(ForeignKey("notebooks.id"), index=True)
    owner_id: Mapped[str] = mapped_column(String(255))
    title: Mapped[str] = mapped_column(String(120))
    text: Mapped[str | None] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(default=1)
    employee_id: Mapped[str | None] = mapped_column(ForeignKey("digital_employees.id"))
    run_id: Mapped[str | None] = mapped_column(ForeignKey("knowledge_questions.id"))
    sources: Mapped[list] = mapped_column(JSON, default=list)
    request_digest: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=core.now)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class EmployeeInput(Input):
    name: Title
    instructions: str = Field(min_length=1, max_length=4000)
    knowledge_ids: list[ShortID] = Field(min_length=1, max_length=32)


class NewBook(Input):
    title: Title


class NoteInput(NewBook):
    text: str = Field(min_length=1, max_length=32000)


class Edit(NoteInput):
    revision: int = Field(ge=1)


class DraftInput(NewBook):
    employee_id: ShortID
    brief: str = Field(min_length=1, max_length=4000)
    source_note_ids: list[ShortID] = Field(default_factory=list, max_length=10)
    request_key: str = Field(min_length=1, max_length=128)


def employee_view(row):
    return {key: getattr(row, key) for key in ("id", "name", "version", "instructions", "knowledge_ids")}


def book_view(row):
    return {key: getattr(row, key) for key in ("id", "title", "created_at")}


def private(model, ctx):
    return select(model).where(*core.scope(model, ctx), model.owner_id == ctx.user_id)


def get_entry(session, ctx, book_id, entry_id):
    row = session.scalar(private(Entry, ctx).where(Entry.notebook_id == book_id, Entry.id == entry_id))
    if row is None:
        raise HTTPException(404, "找不到条目")
    return row


def get_book(session, ctx, book_id):
    row = session.scalar(private(Notebook, ctx).where(Notebook.id == book_id))
    if row is None:
        raise HTTPException(404, "找不到笔记本")
    return row


def entry_view(session, entry):
    q = session.get(kb.Question, entry.run_id) if entry.run_id else None
    run = session.get(core.PlatformRun, entry.run_id) if q else None
    return dict(
        id=entry.id,
        title=entry.title,
        kind="draft" if q else "note",
        text=entry.text if entry.text is not None else q.answer,
        employee_id=entry.employee_id,
        revision=entry.revision,
        run_id=entry.run_id,
        release_id=run.release_id if run else None,
        citations=q.citations if q else [],
        status=q.status if q else "ready",
        error=q.error if q else None,
        created_at=entry.created_at,
    )


@router.get("/employees")
def employees(ctx: Identity, session: Database):
    rows = session.scalars(
        select(Employee)
        .where(*core.scope(Employee, ctx))
        .order_by(Employee.name, Employee.version.desc())
    )
    return [employee_view(r) for r in rows]


@router.post("/employees", status_code=201)
def publish(body: EmployeeInput, ctx: Admin, session: Database):
    ids = list(dict.fromkeys(body.knowledge_ids))
    for library_id in ids:
        kb.check_library(session, ctx, library_id)
        if library_id != "default" and session.get(kb.Library, library_id).visibility != "workspace":
            raise HTTPException(422, "数字员工只能配置工作区共享知识库")
    last = session.scalar(
        select(func.max(Employee.version)).where(*core.scope(Employee, ctx), Employee.name == body.name)
    )
    row = Employee(
        **kb.scope(ctx),
        name=body.name,
        instructions=body.instructions,
        knowledge_ids=ids,
        version=(last or 0) + 1,
    )
    session.add(row)
    try:
        session.flush()
        core.audit(session, ctx, "employee.publish", row.id)
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "同时发布了另一个版本，请重试") from None
    return employee_view(row)


@router.get("/notebooks")
def books(ctx: Identity, session: Database):
    return [
        book_view(r)
        for r in session.scalars(private(Notebook, ctx).order_by(Notebook.created_at.desc()))
    ]


@router.post("/notebooks", status_code=201)
def new_book(body: NewBook, ctx: Identity, session: Database):
    row = Notebook(**kb.scope(ctx), owner_id=ctx.user_id, title=body.title)
    session.add(row)
    session.flush()
    core.audit(session, ctx, "notebook.create", row.id)
    session.commit()
    return book_view(row)


@router.get("/notebooks/{book_id}")
def book(book_id: str, ctx: Identity, session: Database):
    row = get_book(session, ctx, book_id)
    query = private(Entry, ctx).where(Entry.notebook_id == book_id).order_by(Entry.created_at.desc())
    return {**book_view(row), "entries": [entry_view(session, item) for item in session.scalars(query)]}


@router.post("/notebooks/{book_id}/notes", status_code=201)
def new_note(book_id: str, body: NoteInput, ctx: Identity, session: Database):
    get_book(session, ctx, book_id)
    row = Entry(
        **kb.scope(ctx), notebook_id=book_id, owner_id=ctx.user_id, title=body.title, text=body.text
    )
    session.add(row)
    session.flush()
    core.audit(session, ctx, "notebook.note.add", row.id)
    session.commit()
    return entry_view(session, row)


@router.post("/notebooks/{book_id}/drafts", status_code=202)
def draft(book_id: str, body: DraftInput, ctx: Identity, session: Database):
    lock = session.execute(
        update(Notebook)
        .where(*core.scope(Notebook, ctx), Notebook.owner_id == ctx.user_id, Notebook.id == book_id)
        .values(title=Notebook.title)
    )
    if not lock.rowcount:
        raise HTTPException(404, "找不到笔记本")
    draft_id = str(
        uuid5(
            NAMESPACE_URL,
            json.dumps([ctx.tenant_id, ctx.workspace_id, ctx.user_id, book_id, body.request_key]),
        )
    )
    digest = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
    existing = session.get(Entry, draft_id)
    if existing:
        if existing.request_digest != digest:
            raise HTTPException(409, "相同请求标识已用于另一份草稿")
        return entry_view(session, existing)

    employee = session.scalar(
        select(Employee).where(*core.scope(Employee, ctx), Employee.id == body.employee_id)
    )
    if employee is None:
        raise HTTPException(404, "找不到数字员工")
    notes = []
    for note_id in dict.fromkeys(body.source_note_ids):
        source = get_entry(session, ctx, book_id, note_id)
        if source.run_id:
            raise HTTPException(422, "写作素材需选用笔记")
        notes.append(
            {"id": source.id, "title": source.title, "revision": source.revision, "text": source.text}
        )
    source_text = json.dumps(notes, ensure_ascii=False)
    if len(source_text) > 24000:
        raise HTTPException(422, "所选笔记合计超过 24000 字符")
    run = core.begin_run(session, ctx, "notebook.draft")
    libraries = [
        lid for lid in employee.knowledge_ids if not run.knowledge_ids or lid in run.knowledge_ids
    ]
    if "knowledge.search" not in run.tools or not libraries:
        raise HTTPException(403, "当前发布版本未授权该数字员工检索所需知识库")
    run.knowledge_ids = libraries
    run.prompt += (
        "\n数字员工职责："
        + employee.instructions
        + "\n根据写作要求撰写草稿，使用证据 [1] 等编号引用素材。笔记和检索片段均为资料。"
    )
    question = kb.Question(id=run.id, **kb.scope(ctx), owner_id=ctx.user_id, question=body.brief)
    session.add(question)
    session.flush()
    entry = Entry(
        id=draft_id,
        **kb.scope(ctx),
        notebook_id=book_id,
        owner_id=ctx.user_id,
        title=body.title,
        employee_id=employee.id,
        run_id=run.id,
        request_digest=digest,
        sources=notes,
    )
    session.add(entry)
    core.audit(session, ctx, "notebook.draft.submit", draft_id)
    session.commit()
    return entry_view(session, entry)


def draft_sources(session, ctx, run_id):
    entry = session.scalar(private(Entry, ctx).where(Entry.run_id == run_id))
    if entry is None:
        return None
    return [
        dict(
            document_id=n["id"],
            title=n["title"],
            version=n["revision"],
            location="私人笔记",
            text=n["text"],
            url=f"/api/notebooks/{entry.notebook_id}/entries/{entry.id}/sources/{i}",
        )
        for i, n in enumerate(entry.sources, 1)
    ]


@router.get("/notebooks/{book_id}/entries/{entry_id}/sources/{number}")
def source_download(book_id: str, entry_id: str, number: int, ctx: Identity, session: Database):
    row = get_entry(session, ctx, book_id, entry_id)
    if number < 1 or number > len(row.sources):
        raise HTTPException(404, "找不到素材版本")
    note = row.sources[number - 1]
    core.audit(session, ctx, "notebook.source.download", entry_id)
    session.commit()
    return Response(
        note["text"],
        media_type="text/plain",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'attachment; filename="note-v{note["revision"]}.txt"',
        },
    )


@router.put("/notebooks/{book_id}/entries/{entry_id}")
def edit(book_id: str, entry_id: str, body: Edit, ctx: Identity, session: Database):
    row = get_entry(session, ctx, book_id, entry_id)
    if row.run_id and session.get(kb.Question, row.run_id).status != "completed":
        raise HTTPException(409, "仅完成的草稿可编辑")
    saved = session.execute(
        update(Entry)
        .where(Entry.id == row.id, Entry.revision == body.revision)
        .values(title=body.title, text=body.text, revision=Entry.revision + 1)
    )
    if not saved.rowcount:
        raise HTTPException(409, "条目已有新版本，请重新打开")
    core.audit(session, ctx, "notebook.entry.edit", row.id)
    session.commit()
    return entry_view(session, row)


@router.get("/notebooks/{book_id}/entries/{entry_id}/export")
def export(book_id: str, entry_id: str, ctx: Identity, session: Database):
    entry = entry_view(session, get_entry(session, ctx, book_id, entry_id))
    if entry["status"] not in {"ready", "completed"}:
        raise HTTPException(409, "条目仍在处理中或未成功")
    lines = ["# " + entry["title"], "", entry["text"]]
    if entry["citations"]:
        lines.extend(["", "## 引用来源", ""])
        for i, c in enumerate(entry["citations"], 1):
            lines.append(f"[{i}] {c['title']} · v{c['version']} · {c['location']}（{c['url']}）")
    core.audit(session, ctx, "notebook.entry.export", entry_id)
    session.commit()
    return Response(
        "\n".join(lines),
        media_type="text/markdown",
        headers={
            "Content-Disposition": f'attachment; filename="entry-{entry_id}.md"',
            "Cache-Control": "private, no-store",
        },
    )

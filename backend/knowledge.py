"""Workspace knowledge libraries, versioned documents and resumable Q&A."""

import asyncio
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Response, UploadFile
from fastapi.responses import StreamingResponse
from pgvector.sqlalchemy import Vector
from pydantic import BaseModel, Field
from sqlalchemy import JSON, DateTime, Integer, String, Text, UniqueConstraint, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from . import platform_core as core
from .parsing import EXTENSIONS
from .storage import object_key, put_object, read_object, read_upload

router = APIRouter()
Visibility = Literal["workspace", "private"]


def uid():
    return str(uuid4())


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Scoped:
    tenant_id: Mapped[str] = mapped_column(String(200), index=True)
    workspace_id: Mapped[str] = mapped_column(String(200), index=True)


class Library(Scoped, core.Base):
    __tablename__ = "knowledge_libraries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    title: Mapped[str] = mapped_column(String(180))
    owner_id: Mapped[str] = mapped_column(String(255))
    visibility: Mapped[str] = mapped_column(String(16))


class Document(Scoped, core.Base):
    __tablename__ = "knowledge_documents"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    title: Mapped[str] = mapped_column(String(240))
    knowledge_id: Mapped[str] = mapped_column(String(36), index=True, default="default")
    owner_id: Mapped[str] = mapped_column(String(255))
    visibility: Mapped[str] = mapped_column(String(16))
    active_version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Leased:
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(default=0)
    lease: Mapped[str | None] = mapped_column(String(36))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Version(Scoped, Leased, core.Base):
    __tablename__ = "knowledge_versions"
    __table_args__ = (UniqueConstraint("document_id", "number"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    document_id: Mapped[str] = mapped_column(String(36), index=True)
    number: Mapped[int] = mapped_column(Integer)
    filename: Mapped[str] = mapped_column(String(240))
    digest: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(600))
    owner_id: Mapped[str] = mapped_column(String(255))


class Chunk(Scoped, core.Base):
    __tablename__ = "knowledge_chunks"
    __table_args__ = (UniqueConstraint("version_id", "ordinal"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    version_id: Mapped[str] = mapped_column(String(36), index=True)
    ordinal: Mapped[int]
    location: Mapped[str] = mapped_column(String(260))
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list | None] = mapped_column(
        JSON().with_variant(Vector(1024), "postgresql"), nullable=True
    )
    embedding_model: Mapped[str | None] = mapped_column(String(120))


class Question(Scoped, Leased, core.Base):
    __tablename__ = "knowledge_questions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(255), index=True)
    question: Mapped[str] = mapped_column(Text)
    native_id: Mapped[str | None] = mapped_column(String(100))
    answer: Mapped[str] = mapped_column(Text, default="")
    citations: Mapped[list] = mapped_column(JSON, default=list)
    knowledge_id: Mapped[str | None] = mapped_column(String(36))


class Event(Scoped, core.Base):
    __tablename__ = "knowledge_events"
    __table_args__ = (UniqueConstraint("question_id", "sequence"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    question_id: Mapped[str] = mapped_column(String(36), index=True)
    sequence: Mapped[int]
    kind: Mapped[str] = mapped_column(String(24))
    payload: Mapped[dict] = mapped_column(JSON)


def scope(ctx):
    return {"tenant_id": ctx.tenant_id, "workspace_id": ctx.workspace_id}


def visible_libraries(ctx):
    return (
        select(Library.id)
        .filter_by(**scope(ctx))
        .where(or_(Library.owner_id == ctx.user_id, Library.visibility == "workspace"))
    )


def visible_documents(ctx):
    return (
        select(Document)
        .filter_by(**scope(ctx))
        .where(
            or_(Document.owner_id == ctx.user_id, Document.visibility == "workspace"),
            or_(Document.knowledge_id == "default", Document.knowledge_id.in_(visible_libraries(ctx))),
        )
    )


def get_document(session, ctx, document_id, *, lock=False):
    stmt = visible_documents(ctx).where(Document.id == document_id)
    doc = session.scalar(stmt.with_for_update() if lock else stmt)
    if doc is None:
        raise HTTPException(404, "找不到文档")
    return doc


def check_library(session, ctx, knowledge_id):
    if knowledge_id == "default":
        return
    if not session.scalar(visible_libraries(ctx).where(Library.id == knowledge_id)):
        raise HTTPException(404, "找不到知识库")


def doc_info(session, doc):
    latest = session.scalar(
        select(Version).where(Version.document_id == doc.id).order_by(Version.number.desc()).limit(1)
    )
    return dict(
        id=doc.id,
        title=doc.title,
        knowledge_id=doc.knowledge_id,
        version=doc.active_version,
        latest_version=latest.number,
        visibility=doc.visibility,
        owner_id=doc.owner_id,
        created_at=doc.created_at.replace(tzinfo=timezone.utc),
        status=latest.status,
        error=latest.error,
    )


class NewLibrary(BaseModel):
    title: str = Field(min_length=1, max_length=180)
    visibility: Visibility = "workspace"


@router.get("/libraries")
def libraries(session: Session = Depends(core.db), ctx=Depends(core.context)):
    records = session.scalars(
        select(Library).where(Library.id.in_(visible_libraries(ctx))).order_by(Library.title)
    )
    return [
        dict(id="default", title="工作区知识库", visibility="workspace"),
        *(dict(id=row.id, title=row.title, visibility=row.visibility) for row in records),
    ]


@router.post("/libraries", status_code=201)
def new_library(body: NewLibrary, session: Session = Depends(core.db), ctx=Depends(core.context)):
    if not body.title.strip():
        raise HTTPException(422, "请输入知识库名称")
    row = Library(
        **scope(ctx), title=body.title.strip(), owner_id=ctx.user_id, visibility=body.visibility
    )
    session.add(row)
    session.flush()
    core.audit(session, ctx, "knowledge.library.create", row.id)
    session.commit()
    return dict(id=row.id, title=row.title, visibility=row.visibility)


@router.get("/documents")
def documents(
    knowledge_id: str | None = None, session: Session = Depends(core.db), ctx=Depends(core.context)
):
    stmt = visible_documents(ctx)
    if knowledge_id:
        check_library(session, ctx, knowledge_id)
        stmt = stmt.where(Document.knowledge_id == knowledge_id)
    return [doc_info(session, row) for row in session.scalars(stmt.order_by(Document.created_at.desc()))]


@router.post("/documents", status_code=201)
def upload(
    file: UploadFile = File(...),
    visibility: Visibility = Form("workspace"),
    document_id: str | None = Form(None),
    knowledge_id: str = Form("default"),
    session: Session = Depends(core.db),
    ctx=Depends(core.context),
):
    filename = Path((file.filename or "").replace("\\", "/")).name
    if len(filename) > 240 or Path(filename).suffix.lower() not in EXTENSIONS:
        raise HTTPException(422, "不支持的文件名或格式")
    check_library(session, ctx, knowledge_id)
    if document_id:
        doc = get_document(session, ctx, document_id, lock=True)
        if doc.owner_id != ctx.user_id:
            raise HTTPException(403, "只有上传者可以替换文档")
    else:
        doc = Document(
            id=uid(),
            **scope(ctx),
            title=filename,
            knowledge_id=knowledge_id,
            visibility=visibility,
            owner_id=ctx.user_id,
        )
        session.add(doc)
    data = read_upload(file)
    digest = hashlib.sha256(data).hexdigest()
    latest = session.scalar(
        select(Version).where(Version.document_id == doc.id).order_by(Version.number.desc()).limit(1)
    )
    if latest and latest.digest == digest and latest.filename == filename and latest.status != "failed":
        return doc_info(session, doc)
    key = object_key(ctx.tenant_id, ctx.workspace_id, data)
    put_object(key, data)
    session.add(
        Version(
            **scope(ctx),
            document_id=doc.id,
            number=(latest.number + 1 if latest else 1),
            filename=filename,
            storage_key=key,
            digest=digest,
            owner_id=ctx.user_id,
        )
    )
    core.audit(session, ctx, "knowledge.document.upload", doc.id)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "同时提交了另一个版本，请重试") from None
    return doc_info(session, doc)


@router.get("/documents/{document_id}/versions/{number}/download")
def download(
    document_id: str, number: int, session: Session = Depends(core.db), ctx=Depends(core.context)
):
    get_document(session, ctx, document_id)
    version = session.scalar(
        select(Version).filter_by(**scope(ctx), document_id=document_id, number=number)
    )
    if not version:
        raise HTTPException(404, "找不到文档版本")
    data = read_object(version.storage_key)
    core.audit(session, ctx, "knowledge.document.download", version.id)
    session.commit()
    return Response(
        data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(version.filename, safe=""),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


def question_info(q):
    return dict(
        id=q.id,
        question=q.question,
        answer=q.answer,
        citations=q.citations,
        status=q.status,
        created_at=q.created_at.replace(tzinfo=timezone.utc),
        error=q.error,
    )


def owned_question(session, ctx, question_id):
    row = session.scalar(select(Question).filter_by(**scope(ctx), id=question_id, owner_id=ctx.user_id))
    if row is None:
        raise HTTPException(404, "找不到问答记录")
    return row


def add_event(session, row, kind, payload):
    last = session.scalar(select(func.max(Event.sequence)).where(Event.question_id == row.id)) or 0
    session.add(
        Event(
            tenant_id=row.tenant_id,
            workspace_id=row.workspace_id,
            question_id=row.id,
            sequence=last + 1,
            kind=kind,
            payload=payload,
        )
    )


class Ask(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    knowledge_id: str | None = Field(None, max_length=36)


@router.post("/questions", status_code=202)
def ask(body: Ask, session: Session = Depends(core.db), ctx=Depends(core.context)):
    if not body.question.strip():
        raise HTTPException(422, "请输入问题")
    if body.knowledge_id:
        check_library(session, ctx, body.knowledge_id)
    run = core.begin_run(session, ctx, "question")
    if "knowledge.search" not in run.tools:
        raise HTTPException(403, "当前发布版本未启用知识检索")
    row = Question(
        id=run.id,
        **scope(ctx),
        owner_id=ctx.user_id,
        question=body.question.strip(),
        knowledge_id=body.knowledge_id,
    )
    session.add(row)
    core.audit(session, ctx, "knowledge.question.submit", row.id)
    session.commit()
    return question_info(row)


@router.get("/questions")
def history(session: Session = Depends(core.db), ctx=Depends(core.context)):
    stmt = (
        select(Question)
        .filter_by(**scope(ctx), owner_id=ctx.user_id)
        .order_by(Question.created_at.desc())
        .limit(100)
    )
    return [question_info(q) for q in session.scalars(stmt)]


@router.get("/questions/{question_id}")
def snapshot(question_id: str, session: Session = Depends(core.db), ctx=Depends(core.context)):
    return question_info(owned_question(session, ctx, question_id))


@router.post("/questions/{question_id}/cancel")
def cancel(question_id: str, session: Session = Depends(core.db), ctx=Depends(core.context)):
    owned_question(session, ctx, question_id)
    result = session.execute(
        update(Question)
        .where(Question.id == question_id, Question.status.in_(["pending", "processing"]))
        .values(status="cancelled", lease=None)
    )
    row = owned_question(session, ctx, question_id)
    run = session.get(core.PlatformRun, row.id)
    if result.rowcount:
        add_event(
            session,
            row,
            "done",
            {"status": row.status, "answer": row.answer, "citations": row.citations},
        )
        core.finish_run(session, run, "cancelled")
        core.audit(session, ctx, "knowledge.question.cancel", row.id)
        session.commit()
    native_cancel = "pending" if row.status == "cancelled" else None
    if row.status == "cancelled" and row.native_id:
        import httpx
        from .runtime_client import cancel_run

        try:
            cancel_run(
                row.native_id,
                model_alias=run.model_alias,
                expected_model=run.model_snapshot,
                prompt=run.prompt,
                **scope(ctx),
                user_id=ctx.user_id,
                run_id=row.id,
            )
            native_cancel = "requested"
        except httpx.HTTPError:
            native_cancel = "unavailable"
    return {**question_info(row), "native_cancel": native_cancel}


@router.get("/questions/{question_id}/events")
def events(
    question_id: str,
    after: int = Query(0, ge=0),
    last: int = Header(0, alias="Last-Event-ID", ge=0),
    session: Session = Depends(core.db),
    ctx=Depends(core.context),
):
    owned_question(session, ctx, question_id)
    session.rollback()

    def batch(cursor):
        with core.SessionLocal() as reader:
            core.scope_session(reader, ctx)
            q = owned_question(reader, ctx, question_id)
            rows = reader.scalars(
                select(Event)
                .where(Event.question_id == q.id, Event.sequence > cursor)
                .order_by(Event.sequence)
                .limit(128)
            )
            return [(r.sequence, r.kind, r.payload) for r in rows], q.status

    async def stream():
        cursor = max(after, last)
        idle = 0
        while True:
            rows, status = await asyncio.to_thread(batch, cursor)
            for cursor, kind, payload in rows:
                yield f"id: {cursor}\nevent: {kind}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
            if status in {"completed", "failed", "cancelled"} and len(rows) < 128:
                return
            if not rows:
                idle += 1
                if idle % 40 == 0:
                    yield ": heartbeat\n\n"
                await asyncio.sleep(0.25)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

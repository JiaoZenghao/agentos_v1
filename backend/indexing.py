"""Leased indexing and answer generation. Events and answer snapshots commit together."""

import logging
import os
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from threading import Event as Stop, Thread

from sqlalchemy import delete, func, or_, select, tuple_, update

from . import platform_core as core
from .knowledge import (
    Chunk,
    Document,
    Event,
    Question,
    Version,
    add_event,
    scope,
    uid,
    utcnow,
    visible_documents,
)
from .parsing import parse_document
from .retrieval import embeddings, retrieve
from .storage import read_object

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3


class LostLease(Exception):
    pass


@dataclass(frozen=True)
class Job:
    table: type
    id: str
    token: str
    ctx: core.Context
    attempts: int
    seconds: int


def claim(table):
    now = utcnow()
    available = or_(table.lease_until.is_(None), table.lease_until <= now)
    due = table.status.in_(["pending", "processing"]) & available
    with core.WorkerSessionLocal.begin() as s:
        row = s.scalar(
            select(table)
            .where(due)
            .order_by(table.created_at, table.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if not row:
            return None
        seconds = max(3, int(os.getenv("KNOWLEDGE_LEASE_SECONDS", "120")))
        job = Job(
            table,
            row.id,
            uid(),
            core.Context(
                tenant_id=row.tenant_id,
                workspace_id=row.workspace_id,
                user_id=row.owner_id,
                role="member",
            ),
            row.attempts + 1,
            seconds,
        )
        result = s.execute(
            update(table)
            .where(table.id == row.id, due)
            .values(
                status="processing",
                lease=job.token,
                lease_until=now + timedelta(seconds=seconds),
                attempts=job.attempts,
            )
        )
        return job if result.rowcount else None


@contextmanager
def scoped(job):
    with core.SessionLocal() as session:
        core.scope_session(session, job.ctx)
        with session.begin():
            yield session


def owned(session, job):
    found = session.execute(
        update(job.table)
        .where(job.table.id == job.id, job.table.lease == job.token, job.table.status == "processing")
        .values(lease_until=utcnow() + timedelta(seconds=job.seconds))
    )
    if not found.rowcount:
        raise LostLease
    return session.get(job.table, job.id)


def renew(job, stop):
    while not stop.wait(job.seconds / 3):
        try:
            with scoped(job) as session:
                owned(session, job)
        except LostLease:
            return
        except Exception:
            log.exception("Could not renew lease for %s", job.id)
            return


def index_document(job):
    with scoped(job) as session:
        row = owned(session, job)
        filename, key = row.filename, row.storage_key
    pages = parse_document(read_object(key), filename)
    pieces = [
        (location, text[start : start + 800])
        for location, text in pages
        for start in range(0, len(text), 800)
    ]
    vectors = embeddings([text for _, text in pieces])
    with scoped(job) as session:
        row = owned(session, job)
        for n, ((location, text), embedding) in enumerate(zip(pieces, vectors)):
            session.add(
                Chunk(
                    **scope(job.ctx),
                    version_id=job.id,
                    ordinal=n,
                    location=location,
                    text=text,
                    embedding=embedding,
                    embedding_model=os.getenv("EMBEDDING_MODEL", "bge-m3") if embedding else None,
                )
            )
        session.execute(
            update(Document)
            .where(Document.id == row.document_id, Document.active_version < row.number)
            .values(active_version=row.number)
        )
        row.status, row.lease, row.error = "ready", None, None
        core.audit(session, job.ctx, "knowledge.document.indexed", job.id)


def write_event(job, kind, payload):
    with scoped(job) as session:
        row = owned(session, job)
        if kind == "token":
            row.answer += payload["text"]
        add_event(session, row, kind, payload)


def can_retrieve(session, ctx, run):
    if "knowledge.search" not in run.tools:
        return False
    if os.getenv("AGENTOS_DEMO") == "1" and any(
        (m.tenant_id, m.workspace_id, m.user_id) == (ctx.tenant_id, ctx.workspace_id, ctx.user_id)
        for m in core._demo_members.values()
    ):
        return True
    member = session.get(core.Membership, (ctx.user_id, ctx.workspace_id))
    return member is not None and member.tenant_id == ctx.tenant_id


def original_selection(session, question_id):
    query = select(Event.payload).where(Event.question_id == question_id, Event.kind == "citations")
    return session.scalar(query.order_by(Event.sequence).limit(1))


def sources_visible(session, ctx, row, run, citations):
    notes = [c for c in citations if c["url"].startswith("/api/notebooks/")]
    if run.kind == "notebook.draft":
        from .notebooks import draft_sources

        if notes != draft_sources(session, ctx, run.id):
            return False
    elif notes:
        return False
    expected = {(c["document_id"], c["version"]) for c in citations if not c["url"].startswith("/api/notebooks/")}
    if not expected:
        return True
    docs = visible_documents(ctx).with_only_columns(Document.id)
    if row.knowledge_id:
        docs = docs.where(Document.knowledge_id == row.knowledge_id)
    if run.knowledge_ids:
        docs = docs.where(Document.knowledge_id.in_(run.knowledge_ids))
    allowed = select(Version.document_id, Version.number).where(
        Version.document_id.in_(docs), tuple_(Version.document_id, Version.number).in_(expected)
    )
    return expected == set(session.execute(allowed))


def close_revoked(session, row, run, ctx):
    last = session.scalar(select(func.max(Event.sequence)).where(Event.question_id == row.id)) or 0
    session.execute(delete(Event).where(Event.question_id == row.id))
    row.status, row.lease, row.error = "failed", None, "知识素材访问权限已变更，请重新提交。"
    row.answer, row.citations = "", []
    session.add(
        Event(
            **scope(ctx),
            question_id=row.id,
            sequence=last + 1,
            kind="reset",
            payload={"answer": "", "citations": []},
        )
    )
    add_event(
        session, row, "done", {"status": row.status, "answer": "", "citations": [], "error": row.error}
    )
    core.finish_run(session, run, "failed")
    core.audit(session, ctx, "knowledge.source.revoked", row.id)


def answer_question(job):
    from .runtime_client import stream_answer
    from .telemetry import job_span

    with scoped(job) as session:
        row = session.get(Question, job.id)
        run = session.get(core.PlatformRun, job.id)
        question, model_alias, prompt = row.question, run.model_alias, run.prompt
        traceparent, expected_model = run.traceparent, run.model_snapshot
        selected = original_selection(session, row.id)
        if selected is not None:
            citations = selected["citations"]
        elif can_retrieve(session, job.ctx, run):
            with job_span("knowledge.retrieve", traceparent, job.id):
                citations = retrieve(session, job.ctx, question, row.knowledge_id, run.knowledge_ids)
                if run.kind == "notebook.draft":
                    from .notebooks import draft_sources

                    citations += draft_sources(session, job.ctx, run.id) or []
        else:
            citations = []

    with scoped(job) as session:
        row = owned(session, job)
        run = session.get(core.PlatformRun, job.id)
        if not can_retrieve(session, job.ctx, run) or not sources_visible(
            session, job.ctx, row, run, citations
        ):
            close_revoked(session, row, run, job.ctx)
            return
        if job.attempts > 1:
            row.answer = ""
            add_event(session, row, "reset", {"answer": "", "citations": []})
        row.citations = citations
        add_event(session, row, "citations", {"citations": citations})
    usage = {}
    if citations:
        with job_span("knowledge.answer", traceparent, job.id):
            run_context = dict(
                model_alias=model_alias,
                prompt=prompt,
                expected_model=expected_model,
                **scope(job.ctx),
                user_id=job.ctx.user_id,
                run_id=job.id,
            )

            def on_start(native_id):
                with scoped(job) as session:
                    accepted = session.execute(
                        update(Question)
                        .where(
                            Question.id == job.id,
                            Question.lease == job.token,
                            Question.status == "processing",
                        )
                        .values(native_id=native_id)
                    )
                    if accepted.rowcount:
                        return
                    cancelled = (
                        session.scalar(select(Question.status).where(Question.id == job.id))
                        == "cancelled"
                    )
                    if cancelled:
                        session.execute(
                            update(Question).where(Question.id == job.id).values(native_id=native_id)
                        )
                if cancelled:
                    from .runtime_client import cancel_run

                    cancel_run(native_id, **run_context)
                raise LostLease

            stream = stream_answer(question, citations, on_start=on_start, **run_context)
            try:
                for item in stream:
                    if isinstance(item, str) and item:
                        write_event(job, "token", {"text": item})
                    elif isinstance(item, dict):
                        usage = item
            finally:
                stream.close()
    else:
        write_event(
            job, "token", {"text": "已授权的知识库中没有找到足够的证据，请补充材料或换一种问法。"}
        )
    with scoped(job) as session:
        row = owned(session, job)
        row.status, row.lease, row.error = "completed", None, None
        add_event(
            session,
            row,
            "done",
            {"status": row.status, "answer": row.answer, "citations": row.citations},
        )
        core.finish_run(
            session,
            session.get(core.PlatformRun, job.id),
            "completed",
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
        )
        core.audit(session, job.ctx, "knowledge.question.completed", job.id)


def fail(job, permanent):
    with scoped(job) as session:
        row = owned(session, job)
        if job.table == Question:
            run = session.get(core.PlatformRun, row.id)
            published = original_selection(session, row.id)
            if not can_retrieve(session, job.ctx, run) or (
                published is not None and not sources_visible(session, job.ctx, row, run, published["citations"])
            ):
                close_revoked(session, row, run, job.ctx)
                return
        row.lease = None
        if not permanent and job.attempts < MAX_ATTEMPTS:
            row.status = "pending"
            row.lease_until = utcnow() + timedelta(seconds=2**job.attempts)
            return
        row.status = "failed"
        row.error = "处理失败，请检查源文件、OCR 语言包及模型服务。"
        if job.table == Question:
            add_event(
                session,
                row,
                "done",
                {
                    "status": row.status,
                    "answer": row.answer,
                    "citations": row.citations,
                    "error": row.error,
                },
            )
            core.finish_run(session, session.get(core.PlatformRun, job.id), "failed")
        core.audit(session, job.ctx, "knowledge.failed", job.id)


def process_next_index():
    active = False
    for table, process in ((Version, index_document), (Question, answer_question)):
        job = claim(table)
        if not job:
            continue
        active = True
        stop = Stop()
        thread = Thread(target=renew, args=(job, stop), daemon=True)
        thread.start()
        try:
            if job.attempts > MAX_ATTEMPTS:
                fail(job, True)
            else:
                process(job)
        except LostLease:
            pass
        except Exception as exc:
            log.warning(
                "Knowledge worker %s failed on attempt %s (%s)", job.id, job.attempts, type(exc).__name__
            )
            try:
                fail(job, isinstance(exc, (ValueError, UnicodeError)))
            except LostLease:
                pass
        finally:
            stop.set()
            thread.join(timeout=1)
    return active

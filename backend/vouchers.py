"""Department voucher intake, human review, and immutable export receipts."""

import json
import os
import re
import time
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Header, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import BigInteger, Integer, JSON, String, UniqueConstraint, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from backend import erp
from backend.parsing import EXTENSIONS
from backend.platform_core import Base, Context, WorkerSessionLocal, audit, begin_run, context, db, scope
from backend.storage import object_key, put_object, read_object, read_upload

router = APIRouter(prefix="/vouchers", tags=["vouchers"])
Identity = Annotated[Context, Depends(context)]
Database = Annotated[Session, Depends(db)]


class Voucher(Base):
    __tablename__ = "vouchers"
    __table_args__ = (UniqueConstraint("tenant_id", "workspace_id", "user_id", "request_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(128), index=True)
    workspace_id: Mapped[str] = mapped_column(String(128), index=True)
    user_id: Mapped[str] = mapped_column(String(255))
    request_key: Mapped[str] = mapped_column(String(160))
    filename: Mapped[str] = mapped_column(String(255))
    object_key: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    available_at: Mapped[int] = mapped_column(BigInteger, default=0)
    lease_token: Mapped[str | None] = mapped_column(String(36))
    extracted_fields: Mapped[dict] = mapped_column(JSON, default=dict)
    fields: Mapped[dict] = mapped_column(JSON, default=dict)
    issues: Mapped[list] = mapped_column(JSON, default=list)
    error: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[int] = mapped_column(BigInteger)
    reviewed_by: Mapped[str | None] = mapped_column(String(255))


class VoucherExport(Base):
    __tablename__ = "voucher_exports"
    voucher_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(128))
    workspace_id: Mapped[str] = mapped_column(String(128))
    payload: Mapped[dict] = mapped_column(JSON)
    erp_status: Mapped[str] = mapped_column(String(16), server_default="idle", index=True)
    erp_destination: Mapped[str | None] = mapped_column(String(2000))
    erp_reference: Mapped[str | None] = mapped_column(String(255))
    erp_token: Mapped[str | None] = mapped_column(String(36))
    erp_busy_until: Mapped[int] = mapped_column(BigInteger, server_default="0")


class VoucherFields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    number: str = Field(max_length=200)
    supplier: str = Field(max_length=300)
    date: str = Field(max_length=32)
    amount: str = Field(max_length=64)
    currency: str = Field(max_length=8)


class Review(BaseModel):
    fields: VoucherFields


def validation_issues(fields: dict) -> list[str]:
    issues = []
    if not fields.get("number"):
        issues.append("请核对单据编号")
    if not fields.get("supplier"):
        issues.append("请核对供应商")
    try:
        if date.fromisoformat(fields.get("date", "")).isoformat() != fields["date"]:
            raise ValueError
    except (TypeError, ValueError):
        issues.append("日期应为 YYYY-MM-DD")
    try:
        value = Decimal(fields.get("amount", ""))
        if not value.is_finite() or value <= 0:
            raise ValueError
    except (InvalidOperation, ValueError, TypeError):
        issues.append("金额应为正数")
    if not re.fullmatch("[A-Z]{3}", fields.get("currency") or ""):
        issues.append("币种应为三位大写代码")
    return issues


def _workspace(ctx: Context):
    return select(Voucher).where(
        Voucher.tenant_id == ctx.tenant_id, Voucher.workspace_id == ctx.workspace_id
    )


def _get(session: Session, ctx: Context, voucher_id: str) -> Voucher:
    item = session.scalar(_workspace(ctx).where(Voucher.id == voucher_id))
    if item is None:
        raise HTTPException(404, "未找到单证")
    return item


def _view(item: Voucher) -> dict:
    return {
        "id": item.id,
        "filename": item.filename,
        "status": item.status,
        "extracted_fields": item.extracted_fields,
        "fields": item.fields,
        "issues": item.issues,
        "error": item.error,
        "created_at": datetime.fromtimestamp(item.created_at, tz=timezone.utc).isoformat(),
        "attempts": item.attempts,
        "reviewed_by": item.reviewed_by,
    }


@router.get("")
def list_vouchers(ctx: Identity, session: Database):
    query = _workspace(ctx).order_by(Voucher.created_at.desc(), Voucher.id.desc()).limit(200)
    return [_view(item) for item in session.scalars(query)]


@router.post("", status_code=202)
def submit(
    ctx: Identity,
    session: Database,
    file: Annotated[UploadFile, File()],
    request_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=160)],
):
    filename = Path((file.filename or "").replace("\\", "/")).name.strip()
    if not filename or len(filename) > 255 or Path(filename).suffix.lower() not in EXTENSIONS:
        raise HTTPException(415, "文件类型或名称不受支持")
    data = read_upload(file)
    key = object_key(ctx.tenant_id, ctx.workspace_id, data)
    prior = _workspace(ctx).where(Voucher.user_id == ctx.user_id, Voucher.request_key == request_key)

    def replay(existing: Voucher) -> dict:
        if existing.object_key != key or existing.filename != filename:
            raise HTTPException(409, "同一幂等键已用于其他文件")
        return _view(existing)

    existing = session.scalar(prior)
    if existing:
        return replay(existing)
    voucher_id = str(uuid4())
    item = Voucher(
        id=voucher_id,
        tenant_id=ctx.tenant_id,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        request_key=request_key,
        filename=filename,
        object_key=key,
        status="queued",
        created_at=int(time.time()),
    )
    try:
        session.add(item)
        session.flush()
        run = begin_run(session, ctx, "voucher", run_id=voucher_id)
        if "voucher.extract" not in run.tools:
            raise HTTPException(403, "当前发布版本未启用单证抽取")
        put_object(key, data)
        audit(session, ctx, "voucher.submit", voucher_id)
        session.commit()
    except IntegrityError:
        session.rollback()
        existing = session.scalar(prior)
        if existing:
            return replay(existing)
        raise
    return _view(item)


@router.get("/{voucher_id}")
def detail(voucher_id: str, ctx: Identity, session: Database):
    return _view(_get(session, ctx, voucher_id))


@router.get("/{voucher_id}/file")
def original(voucher_id: str, ctx: Identity, session: Database):
    item = _get(session, ctx, voucher_id)
    data = read_object(item.object_key)
    audit(session, ctx, "voucher.download", voucher_id)
    session.commit()
    return Response(
        data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(item.filename, safe=""),
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/{voucher_id}/approve")
def approve(voucher_id: str, review: Review, ctx: Identity, session: Database):
    if ctx.role not in {"admin", "reviewer"}:
        raise HTTPException(403, "需要复核权限")
    item = _get(session, ctx, voucher_id)
    fields = review.fields.model_dump()
    issues = validation_issues(fields)
    if issues:
        raise HTTPException(422, issues)
    result = session.execute(
        update(Voucher)
        .where(
            Voucher.id == item.id,
            Voucher.tenant_id == ctx.tenant_id,
            Voucher.workspace_id == ctx.workspace_id,
            Voucher.status == "review",
        )
        .values(status="approved", fields=fields, issues=[], reviewed_by=ctx.user_id)
    )
    if not result.rowcount:
        session.refresh(item)
        if item.status == "approved" and item.fields == fields:
            return _view(item)
        raise HTTPException(409, "单证状态或已确认字段发生变化")
    target = erp.destination(ctx.tenant_id, ctx.workspace_id)
    session.add(
        VoucherExport(
            erp_destination=target,
            erp_status="queued" if target else "idle",
            voucher_id=item.id,
            tenant_id=ctx.tenant_id,
            workspace_id=ctx.workspace_id,
            payload={
                "voucher_id": item.id,
                "filename": item.filename,
                "fields": fields,
                "reviewed_by": ctx.user_id,
            },
        )
    )
    audit(session, ctx, "voucher.approve", item.id)
    session.commit()
    return _view(item)


@router.get("/{voucher_id}/export")
def export(voucher_id: str, ctx: Identity, session: Database):
    item = _get(session, ctx, voucher_id)
    receipt = session.scalar(
        select(VoucherExport).where(
            VoucherExport.voucher_id == item.id,
            VoucherExport.tenant_id == ctx.tenant_id,
            VoucherExport.workspace_id == ctx.workspace_id,
        )
    )
    if receipt is None:
        raise HTTPException(409, "复核通过后可以导出")
    audit(session, ctx, "voucher.export", item.id)
    session.commit()
    return Response(
        json.dumps(receipt.payload, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{item.id}.json"'},
    )


def _erp_receipt(session: Session, ctx: Context, voucher_id: str) -> VoucherExport:
    receipt = session.scalar(
        select(VoucherExport).where(*scope(VoucherExport, ctx), VoucherExport.voucher_id == voucher_id)
    )
    if receipt is None:
        _get(session, ctx, voucher_id)
        raise HTTPException(409, "请先确认复核")
    return receipt


def _erp_view(receipt: VoucherExport, ctx: Context) -> dict:
    target = erp.destination(ctx.tenant_id, ctx.workspace_id)
    return {
        "status": "processing" if receipt.erp_busy_until > int(time.time()) else receipt.erp_status,
        "reference": receipt.erp_reference,
        "configured": bool(target and receipt.erp_destination in (None, target)),
    }


@router.get("/{voucher_id}/erp")
def erp_status(voucher_id: str, ctx: Identity, session: Database):
    return _erp_view(_erp_receipt(session, ctx, voucher_id), ctx)


@router.post("/{voucher_id}/erp/{action}", status_code=202)
def request_erp(voucher_id: str, action: str, ctx: Identity, session: Database):
    if ctx.role not in {"admin", "reviewer"}:
        raise HTTPException(403, "需要复核权限")
    receipt = _erp_receipt(session, ctx, voucher_id)
    if not _erp_view(receipt, ctx)["configured"]:
        raise HTTPException(409, "请检查此工作区的 ERP 连接配置")
    if action not in ("send", "reconcile"):
        raise HTTPException(404)
    allowed = ("idle", "absent") if action == "send" else ("unknown", "mismatch")
    status = "queued" if action == "send" else "checking"
    changed = session.execute(
        update(VoucherExport)
        .where(
            *scope(VoucherExport, ctx),
            VoucherExport.voucher_id == voucher_id,
            VoucherExport.erp_status.in_(allowed),
            VoucherExport.erp_busy_until <= int(time.time()),
        )
        .values(erp_status=status, erp_destination=erp.destination(ctx.tenant_id, ctx.workspace_id))
    )
    if changed.rowcount:
        audit(session, ctx, "erp." + action, voucher_id)
    session.commit()
    session.refresh(receipt)
    if not changed.rowcount and receipt.erp_status not in (status, "delivered"):
        raise HTTPException(409, "回写状态已变化，请刷新后重试")
    return _erp_view(receipt, ctx)


def process_next_erp() -> bool:
    """Commit uncertainty before I/O so a worker crash always permits reconciliation."""
    tenant, workspace = os.getenv("ERP_TENANT_ID"), os.getenv("ERP_WORKSPACE_ID")
    target = erp.destination(tenant, workspace) if tenant and workspace else None
    if target is None:
        return False
    token = str(uuid4())
    with WorkerSessionLocal.begin() as session:
        receipt = session.scalar(
            select(VoucherExport)
            .where(
                VoucherExport.tenant_id == tenant,
                VoucherExport.workspace_id == workspace,
                VoucherExport.erp_destination == target,
                VoucherExport.erp_status.in_(("queued", "checking")),
            )
            .order_by(VoucherExport.voucher_id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if receipt is None:
            return False
        voucher_id, status = receipt.voucher_id, receipt.erp_status
        payload = receipt.payload
        ctx = Context(
            tenant_id=receipt.tenant_id,
            workspace_id=receipt.workspace_id,
            user_id="erp-worker",
            role="member",
        )
        claim = session.execute(
            update(VoucherExport)
            .where(
                VoucherExport.voucher_id == voucher_id,
                VoucherExport.erp_status == status,
            )
            .values(erp_status="unknown", erp_token=token, erp_busy_until=int(time.time()) + 60)
        )
        if not claim.rowcount:
            return False
    result, reference = erp.exchange(target, payload, reconcile=status == "checking")
    with WorkerSessionLocal.begin() as session:
        changed = session.execute(
            update(VoucherExport)
            .where(
                VoucherExport.voucher_id == voucher_id,
                VoucherExport.erp_status == "unknown",
                VoucherExport.erp_token == token,
            )
            .values(erp_status=result, erp_token=None, erp_reference=reference, erp_busy_until=0)
        )
        if changed.rowcount:
            audit(session, ctx, "erp." + result, voucher_id)
    return True

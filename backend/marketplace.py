"""Immutable file releases shared within the publishing workspace."""

from datetime import datetime
from typing import Annotated
from urllib.parse import quote

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, ConfigDict
from sqlalchemy import DateTime, String, Text, UniqueConstraint, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Mapped, Session, mapped_column

from . import platform_core as core
from .storage import object_key, put_object, read_object, read_upload

router = APIRouter(prefix="/marketplace", tags=["marketplace"])
Database = Annotated[Session, Depends(core.db)]
Identity = Annotated[core.Context, Depends(core.context)]


class ArtifactRelease(core.Base):
    __tablename__ = "marketplace_releases"
    __table_args__ = (UniqueConstraint("tenant_id", "workspace_id", "name", "version"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=core.uid)
    tenant_id: Mapped[str] = mapped_column(String(128))
    workspace_id: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(120))
    version: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(Text)
    filename: Mapped[str] = mapped_column(String(240))
    storage_key: Mapped[str] = mapped_column(String(194))
    size: Mapped[int]
    published_by: Mapped[str] = mapped_column(String(255))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=core.now)


class ReleaseView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    version: str
    description: str
    filename: str
    size: int
    published_by: str
    published_at: datetime


@router.get("", response_model=list[ReleaseView])
def list_releases(ctx: Identity, session: Database):
    query = (
        select(ArtifactRelease)
        .where(*core.scope(ArtifactRelease, ctx))
        .order_by(ArtifactRelease.published_at.desc(), ArtifactRelease.id)
    )
    return list(session.scalars(query))


@router.post("", status_code=201, response_model=ReleaseView)
def publish(
    ctx: Annotated[core.Context, Depends(core.admin)],
    session: Database,
    response: Response,
    file: UploadFile,
    name: Annotated[str, Form(min_length=1, max_length=120)],
    version: Annotated[str, Form(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._+-]{0,63}$")],
    description: Annotated[str, Form(max_length=4000)] = "",
):
    name = name.strip()
    filename = (file.filename or "").strip()
    if not name or not name.isprintable():
        raise HTTPException(422, "请输入有效的资源名称")
    if (
        not filename.isprintable()
        or filename in {"", ".", ".."}
        or len(filename) > 240
        or "/" in filename
        or "\\" in filename
    ):
        raise HTTPException(422, "无效的资源文件名")
    data = read_upload(file)
    key = object_key(ctx.tenant_id, ctx.workspace_id, data)
    identity = {
        "tenant_id": ctx.tenant_id,
        "workspace_id": ctx.workspace_id,
        "name": name,
        "version": version,
    }
    description = description.strip()
    insert = {"postgresql": pg_insert, "sqlite": sqlite_insert}[session.get_bind().dialect.name]
    inserted_id = session.scalar(
        insert(ArtifactRelease)
        .values(
            **identity,
            description=description,
            filename=filename,
            size=len(data),
            storage_key=key,
            published_by=ctx.user_id,
        )
        .on_conflict_do_nothing(index_elements=list(identity))
        .returning(ArtifactRelease.id)
    )
    release = session.scalars(select(ArtifactRelease).filter_by(**identity)).one()
    if inserted_id is None:
        if (release.storage_key, release.filename, release.description) != (key, filename, description):
            raise HTTPException(409, "此版本已发布，请使用新的版本号")
        response.status_code = 200
        return release
    try:
        put_object(key, data)
    except (OSError, BotoCoreError, ClientError) as exc:
        raise HTTPException(503, "暂时无法保存资源文件，请重试") from exc
    core.audit(session, ctx, "marketplace.publish", release.id)
    session.commit()
    return release


@router.get("/{release_id}/download")
def download(release_id: str, ctx: Identity, session: Database):
    release = session.scalar(
        select(ArtifactRelease).where(*core.scope(ArtifactRelease, ctx), ArtifactRelease.id == release_id)
    )
    if release is None:
        raise HTTPException(404, "找不到资源版本")
    try:
        data = read_object(release.storage_key)
    except (OSError, BotoCoreError, ClientError) as exc:
        raise HTTPException(503, "暂时无法读取资源文件，请重试") from exc
    core.audit(session, ctx, "marketplace.download", release.id)
    session.commit()
    return Response(
        data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(release.filename, safe=""),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )

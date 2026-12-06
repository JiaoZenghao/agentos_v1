"""Content-addressed originals shared by the API and workers."""

import hashlib
import os
import re
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile

from fastapi import HTTPException, UploadFile


def object_key(tenant_id: str, workspace_id: str, data: bytes) -> str:
    def digest(value: bytes) -> str:
        return hashlib.sha256(value).hexdigest()

    return "/".join((digest(tenant_id.encode()), digest(workspace_id.encode()), digest(data)))


@lru_cache
def _s3_client():
    import boto3

    return boto3.client("s3", endpoint_url=os.environ.get("S3_ENDPOINT_URL"))


def _store(key: str) -> str:
    if not re.fullmatch(r"[a-f0-9]{64}/[a-f0-9]{64}/[a-f0-9]{64}", key):
        raise ValueError("Invalid object key")
    mode = os.getenv("OBJECT_STORE", "local")
    if mode not in {"s3", "local"}:
        raise ValueError("OBJECT_STORE must be s3 or local")
    return mode


def put_object(key: str, data: bytes) -> None:
    if _store(key) == "s3":
        _s3_client().put_object(Bucket=os.environ["S3_BUCKET"], Key=key, Body=data)
        return
    target = Path(os.getenv("DATA_DIR", ".data")) / "objects" / key
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        return
    with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, target)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def read_object(key: str) -> bytes:
    if _store(key) == "s3":
        response = _s3_client().get_object(Bucket=os.environ["S3_BUCKET"], Key=key)
        with response["Body"] as body:
            return body.read()
    return (Path(os.getenv("DATA_DIR", ".data")) / "objects" / key).read_bytes()


def read_upload(file: UploadFile) -> bytes:
    limit = int(os.getenv("MAX_UPLOAD_BYTES", "16777216"))
    data = file.file.read(limit + 1)
    if not data:
        raise HTTPException(422, "文件为空")
    if len(data) > limit:
        raise HTTPException(413, "文件大小超过限制")
    return data

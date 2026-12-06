"""Claim a voucher with a renewable lease and fence writes with its lease token."""

import argparse
import logging
import os
import threading
import time
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import select, update

from backend.parsing import parse_document
from backend.platform_core import Context, PlatformRun, WorkerSessionLocal, audit, finish_run
from backend.runtime_client import extract_voucher
from backend.storage import read_object
from backend.telemetry import job_span, start_worker_metrics
from backend.vouchers import Voucher, VoucherFields, process_next_erp, validation_issues

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class Job:
    id: str
    token: str
    filename: str
    object_key: str
    model_alias: str
    model_snapshot: dict | None
    prompt: str
    traceparent: str | None
    ctx: Context


def _claim(lease: int) -> tuple[Job | None, bool]:
    now = int(time.time())
    due = (Voucher.status.in_(("queued", "processing")), Voucher.available_at <= now)
    with WorkerSessionLocal.begin() as session:
        candidate = session.scalar(
            select(Voucher)
            .where(*due)
            .order_by(Voucher.created_at, Voucher.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if candidate is None:
            return None, False
        run = session.get(PlatformRun, candidate.id)
        if candidate.attempts >= MAX_ATTEMPTS:
            failed = session.execute(
                update(Voucher)
                .where(Voucher.id == candidate.id, *due)
                .values(status="failed", error="连续处理超时，请核对原件", lease_token=None)
            )
            if failed.rowcount:
                finish_run(session, run, "failed")
            return None, True
        token = str(uuid4())
        claim = session.execute(
            update(Voucher)
            .where(Voucher.id == candidate.id, *due)
            .values(
                status="processing",
                attempts=Voucher.attempts + 1,
                available_at=now + lease,
                lease_token=token,
                error=None,
            )
        )
        if not claim.rowcount:
            return None, True
        run.status = "processing"
        ctx = Context(
            tenant_id=candidate.tenant_id,
            workspace_id=candidate.workspace_id,
            user_id=candidate.user_id,
            role="member",
        )
        return Job(
            id=candidate.id,
            token=token,
            filename=candidate.filename,
            object_key=candidate.object_key,
            model_alias=run.model_alias,
            model_snapshot=run.model_snapshot,
            prompt=run.prompt,
            traceparent=run.traceparent,
            ctx=ctx,
        ), True


def _ownership(job: Job):
    return (Voucher.id == job.id, Voucher.status == "processing", Voucher.lease_token == job.token)


def _renew(job: Job, lease: int, stop: threading.Event):
    while not stop.wait(max(1, lease / 3)):
        try:
            with WorkerSessionLocal.begin() as session:
                result = session.execute(
                    update(Voucher).where(*_ownership(job)).values(available_at=int(time.time()) + lease)
                )
                if not result.rowcount:
                    return
        except Exception:
            log.exception("Voucher lease renewal failed for %s", job.id)
            return


def _retry(job: Job, message: str, permanent: bool):
    with WorkerSessionLocal.begin() as session:
        candidate = session.scalar(select(Voucher).where(*_ownership(job)).with_for_update())
        if candidate is None:
            return
        status = "failed" if permanent or candidate.attempts >= MAX_ATTEMPTS else "queued"
        changed = session.execute(
            update(Voucher)
            .where(*_ownership(job))
            .values(
                status=status,
                error=message,
                available_at=int(time.time()) + 2**candidate.attempts,
                lease_token=None,
            )
        )
        if changed.rowcount:
            finish_run(session, session.get(PlatformRun, job.id), status)
            if status == "failed":
                audit(session, job.ctx, "voucher.failed", job.id)


def process_next_voucher() -> bool:
    lease = max(3, int(os.getenv("VOUCHER_LEASE_SECONDS", "300")))
    job, claimed = _claim(lease)
    if job is None:
        return claimed
    stop = threading.Event()
    renewal = threading.Thread(target=_renew, args=(job, lease, stop), daemon=True)
    renewal.start()
    try:
        data = read_object(job.object_key)
        try:
            pages = parse_document(data, job.filename)
        except (ValueError, OSError) as exc:
            log.warning("Unreadable voucher %s (%s)", job.id, type(exc).__name__)
            _retry(job, "无法解析原件，请检查文件格式和 OCR 语言包", permanent=True)
            return True
        with job_span("voucher.extract", job.traceparent, job.id):
            text = "\n".join(text for _, text in pages)
            fields, usage = extract_voucher(
                text,
                model_alias=job.model_alias,
                expected_model=job.model_snapshot,
                prompt=job.prompt,
                tenant_id=job.ctx.tenant_id,
                workspace_id=job.ctx.workspace_id,
                user_id=job.ctx.user_id,
                run_id=job.id,
            )
        fields = {name: str(fields.get(name) or "").strip() for name in VoucherFields.model_fields}
        with WorkerSessionLocal.begin() as session:
            result = session.execute(
                update(Voucher)
                .where(*_ownership(job))
                .values(
                    fields=fields,
                    extracted_fields=fields,
                    issues=validation_issues(fields),
                    status="review",
                    error=None,
                    lease_token=None,
                )
            )
            if result.rowcount:
                finish_run(
                    session,
                    session.get(PlatformRun, job.id),
                    "completed",
                    input_tokens=usage.get("input_tokens", 0),
                    output_tokens=usage.get("output_tokens", 0),
                )
                audit(session, job.ctx, "voucher.extracted", job.id)
    except Exception as exc:
        log.warning("Voucher processing failed for %s (%s)", job.id, type(exc).__name__)
        _retry(job, "处理失败，请查看运行记录及模型、存储服务状态", permanent=False)
    finally:
        stop.set()
        renewal.join(timeout=1)
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true", help="Poll each queue once and exit")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    from backend.indexing import process_next_index
    from backend.schedules import process_next_schedule

    start_worker_metrics()

    while True:
        active = False
        for poll in (process_next_voucher, process_next_index, process_next_schedule, process_next_erp):
            try:
                active |= poll()
            except Exception:
                log.exception("Queue poll failed for %s", poll.__name__)
                if args.once:
                    raise
        if args.once:
            return
        if not active:
            time.sleep(float(os.getenv("WORKER_POLL_SECONDS", "1")))


if __name__ == "__main__":
    main()

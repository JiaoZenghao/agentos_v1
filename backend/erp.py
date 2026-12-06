"""Idempotent voucher PUT and read-only reconciliation against a configured ERP."""

import os
from urllib.parse import urlsplit

import httpx


def destination(tenant: str, workspace: str) -> str | None:
    if (tenant, workspace) != (os.getenv("ERP_TENANT_ID"), os.getenv("ERP_WORKSPACE_ID")):
        return None
    base = os.getenv("ERP_BASE_URL", "").rstrip("/")
    url = urlsplit(base)
    local = url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}
    if not (local or url.scheme == "https") or not url.hostname or url.username is not None:
        return None
    if url.query or url.fragment or len(base) > 2000:
        return None
    return base


def exchange(base: str, payload: dict, reconcile: bool) -> tuple[str, str | None]:
    voucher_id = payload["voucher_id"]
    headers = {"Idempotency-Key": voucher_id}
    if token := os.getenv("ERP_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    url = f"{base}/vouchers/{voucher_id}"
    try:
        with httpx.Client(headers=headers, timeout=10) as client:
            response = client.get(url) if reconcile else client.put(url, json=payload)
        if reconcile and response.status_code == 404:
            return "absent", None
        if response.status_code not in (200, 201):
            return "unknown", None
        data = response.json()
        if not isinstance(data, dict):
            return "unknown", None
        if data.get("voucher_id") != voucher_id or data.get("fields") != payload["fields"]:
            return "mismatch", None
        reference = data.get("reference")
        if not isinstance(reference, str) or not 0 < len(reference.strip()) <= 255:
            return "unknown", None
        return "delivered", reference
    except (httpx.HTTPError, ValueError):
        return "unknown", None

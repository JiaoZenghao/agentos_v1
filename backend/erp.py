"""Idempotent voucher PUT and read-only reconciliation against a configured ERP."""

import os
from urllib.parse import urlsplit

import httpx

from .runtime_config import demo_mode


def destination(tenant: str, workspace: str) -> str | None:
    if (tenant, workspace) != (os.getenv("ERP_TENANT_ID"), os.getenv("ERP_WORKSPACE_ID")):
        return None
    base = os.getenv("ERP_BASE_URL", "").rstrip("/")
    if not base or len(base) > 2000 or any(c.isspace() or not c.isprintable() or c in "\\?#" for c in base):
        return None
    try:
        url = urlsplit(base)
        parsed = httpx.URL(base)
        if not parsed.host or url.username is not None or url.port == 0:
            return None
    except (ValueError, httpx.InvalidURL):
        return None
    if demo_mode():
        if parsed.scheme not in {"http", "https"} or parsed.host not in {"localhost", "127.0.0.1", "::1"}:
            return None
    elif parsed.scheme != "https":
        return None
    return base


def exchange(base: str, payload: dict, reconcile: bool) -> tuple[str, str | None]:
    voucher_id = payload["voucher_id"]
    headers = {"Idempotency-Key": voucher_id}
    demo = demo_mode()
    if not demo and (token := os.getenv("ERP_TOKEN")):
        headers["Authorization"] = f"Bearer {token}"
    url = f"{base}/vouchers/{voucher_id}"
    try:
        with httpx.Client(headers=headers, timeout=10, trust_env=not demo) as client:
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
        if not isinstance(reference, str):
            return "unknown", None
        reference = reference.strip()
        if not 0 < len(reference) <= 255 or "\x00" in reference:
            return "unknown", None
        return "delivered", reference
    except (httpx.HTTPError, ValueError):
        return "unknown", None

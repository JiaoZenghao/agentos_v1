"""Scoped HTTP client for the private Agno runtime. No model keys reach the UI."""

import hashlib
import json
import os
import time
from collections.abc import Iterator

import httpx
import jwt
from pydantic import BaseModel, ConfigDict

from backend.model_catalog import ModelDenied, require_model
from backend.runtime_config import (
    AUDIENCE,
    ISSUER,
    KNOWLEDGE_AGENT,
    VOUCHER_AGENT,
    component_id,
    durable,
    signing_key,
)


def _digest(parts: list[str]) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def _request(
    agent: str,
    payload: dict,
    *,
    model_alias: str,
    prompt: str,
    tenant_id: str,
    workspace_id: str,
    user_id: str,
    run_id: str,
    stream: bool,
    cancelling: bool = False,
    expected_model: dict | None = None,
):
    if cancelling and expected_model:
        route = expected_model
    else:
        route = require_model(tenant_id, workspace_id, model_alias).model_dump()
        if expected_model and any(
            expected_model.get(k) != route[k] for k in ("alias", "provider", "model", "data_class")
        ):
            raise ModelDenied("模型路由已发生变化，请按当前发布版本重新提交")
    agent = component_id(agent, model_alias, route)
    subject = _digest([tenant_id, workspace_id, user_id])
    session_id = _digest([subject, agent, run_id])
    now = int(time.time())
    token = jwt.encode(
        {
            "sub": subject,
            "iss": ISSUER,
            "aud": AUDIENCE,
            "iat": now,
            "exp": now + 600,
            "scopes": [f"agents:{agent}:read", f"agents:{agent}:run"],
        },
        signing_key(),
        algorithm="HS256",
    )
    data = {
        "message": json.dumps(
            {**payload, "workspace_instructions": prompt}, ensure_ascii=False, sort_keys=True
        ),
        "stream": str(stream).lower(),
        "background": str(durable()).lower(),
        "session_id": session_id,
    }
    # Re-indexing or permission changes may give a retried question different authorized excerpts.
    # An earlier answer is reusable only when the evidence and release instructions also match.
    key = _digest([session_id, data["message"]])
    headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": key}
    base = os.getenv("RUNTIME_URL", "http://127.0.0.1:8200").rstrip("/")
    return f"{base}/agents/{agent}/runs", data, headers


def _usage(event: dict) -> dict[str, int]:
    metrics = event.get("metrics") or {}
    return {name: int(metrics.get(name) or 0) for name in ("input_tokens", "output_tokens")}


def _poll(client: httpx.Client, url: str, native_id: str, session_id: str) -> dict:
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        response = client.get(f"{url}/{native_id}", params={"session_id": session_id})
        response.raise_for_status()
        result = response.json()
        if result.get("status") not in {"PENDING", "RUNNING"}:
            if result.get("status") != "COMPLETED":
                raise RuntimeError("Agno 运行未成功完成")
            return result
        time.sleep(0.5)
    raise TimeoutError("Agno 运行超时")


def cancel_run(native_id: str, **context) -> None:
    url, data, headers = _request(KNOWLEDGE_AGENT, {}, stream=False, cancelling=True, **context)
    response = httpx.post(
        f"{url}/{native_id}/cancel",
        params={"session_id": data["session_id"]},
        headers=headers,
        timeout=10,
    )
    response.raise_for_status()


def stream_answer(
    question: str, evidence: list[dict], *, on_start=None, **context
) -> Iterator[str | dict[str, int]]:
    url, data, headers = _request(
        KNOWLEDGE_AGENT, {"question": question, "evidence": evidence}, stream=True, **context
    )
    with httpx.Client(headers=headers, timeout=150) as client:
        native_id = None
        parts = []
        try:
            with client.stream("POST", url, data=data) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    event = json.loads(line.split(":", 1)[1])
                    if native_id is None and event.get("run_id"):
                        native_id = event["run_id"]
                        if on_start:
                            on_start(native_id)
                    name = event.get("event")
                    if (
                        name == "RunContent"
                        and isinstance(event.get("content"), str)
                        and event["content"]
                    ):
                        parts.append(event["content"])
                        yield event["content"]
                    elif name == "RunCompleted":
                        content = event.get("content")
                        if isinstance(content, str):
                            suffix = _remaining(content, parts)
                            if suffix:
                                yield suffix
                        yield _usage(event)
                        return
                    elif name in {"RunError", "RunCancelled"}:
                        raise RuntimeError("Agno 问答运行失败或已取消")
        except httpx.TransportError:
            if not native_id or not durable():
                raise
        if not native_id or not durable():
            raise RuntimeError("Agno 问答事件流在完成前断开")
        result = _poll(client, url, native_id, data["session_id"])
        suffix = _remaining(result["content"], parts)
        if suffix:
            yield suffix
        yield _usage(result)


def _remaining(content: str, parts: list[str]) -> str:
    prefix = "".join(parts)
    if not isinstance(content, str) or not content.startswith(prefix):
        raise RuntimeError("Agno 持久结果与已发送内容不一致")
    return content[len(prefix) :]


def answer_question(question: str, evidence: list[dict], **context) -> tuple[str, dict[str, int]]:
    parts = []
    usage = {}
    for item in stream_answer(question, evidence, **context):
        if isinstance(item, str):
            parts.append(item)
        else:
            usage = item
    return "".join(parts), usage


class VoucherFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    number: str
    supplier: str
    date: str
    amount: str
    currency: str


def extract_voucher(text: str, **context) -> tuple[dict[str, str], dict[str, int]]:
    url, data, headers = _request(VOUCHER_AGENT, {"text": text}, stream=False, **context)
    with httpx.Client(headers=headers, timeout=150) as client:
        response = client.post(url, data=data)
        response.raise_for_status()
        result = response.json()
        if response.status_code == 202:
            result = _poll(client, url, result["run_id"], result["session_id"])
    if result.get("status") != "COMPLETED":
        raise RuntimeError("Agno 单证抽取未完成")
    content = result["content"]
    if isinstance(content, str):
        content = json.loads(content.strip().removeprefix("```json").removesuffix("```").strip())
    return VoucherFields.model_validate(content).model_dump(), _usage(result)

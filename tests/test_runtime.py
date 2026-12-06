"""Contracts exercised against a real Agno service with its offline model."""

import json
import os
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from backend.model_catalog import ModelDenied
from backend.runtime_client import _request, answer_question, extract_voucher
from backend.runtime_config import KNOWLEDGE_AGENT, VOUCHER_AGENT


@pytest.fixture
def runtime(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("agno")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    root = Path(__file__).resolve().parents[1]
    with pytest.MonkeyPatch.context() as env:
        for name in ("AGNO_DATABASE_URL", "REDIS_URL", "REDIS_SENTINELS", "OTEL_EXPORTER_OTLP_ENDPOINT"):
            env.delenv(name, raising=False)
        env.setenv("AGENTOS_DEMO", "1")
        env.setenv("MODEL_ALIAS", "default")
        env.setenv(
            "MODEL_CATALOG_JSON",
            json.dumps(
                [
                    dict(alias="default", provider="gateway", data_class="internal", model="default"),
                    dict(
                        alias="finance", provider="corp", data_class="internal", model="corp/finance-v2"
                    ),
                ]
            ),
        )
        env.setenv(
            "WORKSPACE_MODEL_POLICY_JSON",
            json.dumps(
                [
                    dict(
                        tenant_id="east",
                        workspace_id="sales",
                        data_class="internal",
                        aliases=["default", "finance"],
                    )
                ]
            ),
        )
        env.setenv("AGNO_DURABLE", "0")
        env.setenv("AGNO_SQLITE_PATH", str(tmp / "runtime.db"))
        env.setenv("RUNTIME_JWT_SECRET", secrets.token_hex(32))
        url = f"http://127.0.0.1:{port}"
        env.setenv("RUNTIME_URL", url)
        with (tmp / "server.log").open("w") as log:
            proc = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "backend.runtime:app", "--port", str(port)],
                cwd=root,
                stdout=log,
                stderr=log,
            )
            try:
                for _ in range(200):
                    if proc.poll() is not None:
                        pytest.fail((tmp / "server.log").read_text())
                    try:
                        if httpx.get(f"{url}/health", timeout=1).status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.1)
                else:
                    pytest.fail("Agno startup timed out")
                yield url
            finally:
                proc.terminate()
                proc.wait(timeout=15)


def scope():
    return dict(
        model_alias="default",
        prompt="",
        tenant_id="east",
        workspace_id="sales",
        user_id="reader",
        run_id=str(uuid4()),
    )


def test_real_agno_stream_and_extraction(runtime):
    ctx = scope()
    native_ids = []
    answer, usage = answer_question(
        "报销期限？", [{"text": "报销应在三十天内完成。"}], on_start=native_ids.append, **ctx
    )
    assert len(native_ids) == 1
    assert "三十天" in answer and "[1]" in answer
    assert usage == {"input_tokens": 0, "output_tokens": 0}
    fields, _ = extract_voucher(
        "发票编号：INV-245\n供应商：北海\n日期：2026-03-14\n金额：￥124.50", **ctx
    )
    assert fields == dict(
        number="INV-245", supplier="北海", date="2026-03-14", amount="124.50", currency="CNY"
    )


def test_runtime_scope_and_tenant_session_ownership(runtime):
    ctx = scope()
    url, data, auth = _request(KNOWLEDGE_AGENT, {"question": "q", "evidence": []}, stream=False, **ctx)
    assert httpx.post(url, data=data).status_code == 401
    voucher_auth = _request(VOUCHER_AGENT, {}, stream=False, **ctx)[2]
    assert httpx.post(url, data=data, headers=voucher_auth).status_code == 403
    run = httpx.post(url, data=data, headers=auth).json()
    assert "没有足够证据" in run["content"]
    status_url = f"{url}/{run['run_id']}"
    params = {"session_id": data["session_id"]}
    assert httpx.get(status_url, params=params, headers=auth).status_code == 200
    other = _request(KNOWLEDGE_AGENT, {}, stream=False, **(ctx | {"tenant_id": "west"}))[2]
    assert httpx.get(status_url, params=params, headers=other).status_code == 404


def test_custom_model_route_is_registered_and_scoped(runtime):
    ctx = scope() | {"model_alias": "finance"}
    url, data, headers = _request(VOUCHER_AGENT, {"text": "金额：50.00"}, stream=False, **ctx)
    assert "/voucher-v1-" in url
    result = httpx.post(url, data=data, headers=headers)
    assert result.is_success and json.loads(result.json()["content"])["amount"] == "50.00"
    with pytest.raises(ModelDenied):
        _request(VOUCHER_AGENT, {}, stream=False, **(ctx | {"tenant_id": "unauthorized"}))
    with pytest.raises(ModelDenied):
        _request(
            VOUCHER_AGENT,
            {},
            stream=False,
            **ctx,
            expected_model={
                "alias": "finance",
                "model": "old-route",
                "provider": "corp",
                "data_class": "internal",
            },
        )


def test_retried_input_cannot_replay_previously_authorized_evidence(monkeypatch):
    monkeypatch.setenv("RUNTIME_JWT_SECRET", secrets.token_hex(32))
    for key in ("MODEL_CATALOG_JSON", "WORKSPACE_MODEL_POLICY_JSON", "MODEL_ALIAS"):
        monkeypatch.delenv(key, raising=False)
    ctx = scope()

    def idem(evidence):
        _, _, headers = _request(
            KNOWLEDGE_AGENT, {"question": "q", "evidence": evidence}, stream=True, **ctx
        )
        return headers["Idempotency-Key"]

    assert idem([{"text": "公开", "title": "指南"}]) == idem([{"title": "指南", "text": "公开"}])
    assert idem(["public", "private"]) != idem(["public"])


@pytest.mark.skipif(
    not os.getenv("RUNTIME_HA_PEER"), reason="requires two Agno replicas sharing PostgreSQL and Redis"
)
def test_durable_replay_across_replicas():
    """Set RUNTIME_URL, RUNTIME_HA_PEER, AGNO_DURABLE=1 and the same runtime signing credential."""
    assert os.environ["AGNO_DURABLE"] == "1"
    ctx = scope() | {"model_alias": os.getenv("MODEL_ALIAS", "default")}
    url, data, auth = _request(
        KNOWLEDGE_AGENT,
        {"question": "交付？", "evidence": [{"text": "试点十日内交付。"}]},
        stream=True,
        **ctx,
    )

    def events(response):
        response.raise_for_status()
        return [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")]

    original = events(httpx.post(url, data=data, headers=auth, timeout=120))
    end = next(event for event in original if event.get("event") == "RunCompleted")
    peer = os.environ["RUNTIME_HA_PEER"].rstrip("/") + httpx.URL(url).path
    resumed = events(
        httpx.post(
            f"{peer}/{end['run_id']}/resume",
            data={"session_id": data["session_id"], "last_event_index": 0},
            headers=auth,
        )
    )
    assert any(e.get("event") == "RunContent" and e.get("event_index", 0) > 0 for e in resumed)
    assert next(e["content"] for e in resumed if e.get("event") == "RunCompleted") == end["content"]
    duplicate = events(httpx.post(peer, data=data, headers=auth, timeout=120))
    assert next(e["run_id"] for e in duplicate if e.get("event") == "RunCompleted") == end["run_id"]

"""Fault drill against a disposable, dedicated runtime PostgreSQL DB and Redis."""

import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

import httpx
import pytest

from backend.runtime_client import _request
from backend.runtime_config import VOUCHER_AGENT


@pytest.mark.skipif(
    not os.getenv("AGNO_RECOVERY_DB") or not os.getenv("AGNO_RECOVERY_REDIS"),
    reason="requires an isolated PostgreSQL database and Redis",
)
def test_executor_loss_and_cross_replica_cancel(monkeypatch, tmp_path):
    """Do not share this database with a running AgentOS worker. The drill kills only its child process."""
    entered = threading.Event()
    release = threading.Event()
    fields = {"number": "INV-1", "supplier": "", "date": "", "amount": "520.00", "currency": "CNY"}

    received_models = []

    class Gateway(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received_models.append(body["model"])
            entered.set()
            release.wait(90)
            body = json.dumps(
                {
                    "id": "fixture",
                    "object": "chat.completion",
                    "created": int(time.time()),
                    "model": "default",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "stop",
                            "message": {"role": "assistant", "content": json.dumps(fields)},
                        }
                    ],
                    "usage": {"prompt_tokens": 7, "completion_tokens": 8, "total_tokens": 15},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *_args):
            pass

    def replica(stack):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        log = stack.enter_context((tmp_path / f"{port}.log").open("w"))
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "backend.runtime:app", "--port", str(port)],
            stdout=log,
            stderr=log,
        )

        def stop():
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=40)

        stack.callback(stop)
        base = f"http://127.0.0.1:{port}"
        for _ in range(150):
            if proc.poll() is not None:
                pytest.fail((tmp_path / f"{port}.log").read_text())
            try:
                if httpx.get(f"{base}/health", timeout=1).status_code == 200:
                    return proc, base
            except httpx.TransportError:
                pass
            time.sleep(0.1)
        pytest.fail("runtime startup timed out")

    def submit(base):
        monkeypatch.setenv("RUNTIME_URL", base)
        url, data, headers = _request(
            VOUCHER_AGENT,
            {"text": "金额：520.00"},
            model_alias="default",
            prompt="",
            tenant_id="drill",
            workspace_id="recovery",
            user_id="tester",
            run_id=str(uuid4()),
            stream=False,
        )
        response = httpx.post(url, data=data, headers=headers)
        assert response.status_code == 202
        assert entered.wait(12), "the first executor did not reach model inference"
        return response.json(), data, headers, url[len(base) :]

    def wait_status(base, path, run, headers, wanted):
        url = f"{base}{path}/{run['run_id']}"
        deadline = time.monotonic() + 145
        while time.monotonic() < deadline:
            response = httpx.get(url, params={"session_id": run["session_id"]}, headers=headers)
            response.raise_for_status()
            result = response.json()
            if result["status"] not in {"RUNNING", "PENDING"}:
                assert result["status"] == wanted
                return result
            time.sleep(0.5)
        pytest.fail(f"run never reached {wanted}")

    with ExitStack() as stack:
        gateway = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Gateway))
        thread = threading.Thread(target=gateway.serve_forever, daemon=True)
        thread.start()
        stack.callback(gateway.shutdown)
        for key, val in {
            "MODEL_BASE_URL": f"http://127.0.0.1:{gateway.server_port}/v1",
            "MODEL_ALIAS": "default",
            "MODEL_CATALOG_JSON": json.dumps(
                [
                    dict(
                        alias="default",
                        model="corp/voucher-v2",
                        provider="enterprise",
                        data_class="internal",
                    )
                ]
            ),
            "MODEL_API_KEY": secrets.token_hex(16),
            "AGENTOS_DEMO": "0",
            "AGNO_DURABLE": "1",
            "RUNTIME_JWT_SECRET": secrets.token_hex(32),
            "AGNO_DATABASE_URL": os.environ["AGNO_RECOVERY_DB"],
            "REDIS_URL": os.environ["AGNO_RECOVERY_REDIS"],
        }.items():
            monkeypatch.setenv(key, val)
        for key in ("REDIS_SENTINELS", "OTEL_EXPORTER_OTLP_ENDPOINT", "WORKSPACE_MODEL_POLICY_JSON"):
            monkeypatch.delenv(key, raising=False)
        subprocess.run([sys.executable, "-m", "backend.runtime_migrate"], check=True)
        failed, primary = replica(stack)
        run, data, headers, path = submit(primary)
        failed.kill()
        failed.wait(timeout=10)
        release.set()
        _, peer = replica(stack)
        final = wait_status(peer, path, run, headers, "COMPLETED")
        assert json.loads(final["content"]) == fields
        assert final["metrics"]["output_tokens"] == 8
        endpoint = peer + path
        duplicate = httpx.post(endpoint, data=data, headers=headers)
        assert duplicate.status_code == 202 and duplicate.json()["run_id"] == run["run_id"]

        entered.clear()
        release.clear()
        cancelling, _, headers, path = submit(peer)
        try:
            _, third = replica(stack)
            endpoint = f"{third}{path}/{cancelling['run_id']}/cancel"
            cancelled = httpx.post(
                endpoint, params={"session_id": cancelling["session_id"]}, headers=headers
            )
            cancelled.raise_for_status()
        finally:
            release.set()
        wait_status(third, path, cancelling, headers, "CANCELLED")
        assert set(received_models) == {"corp/voucher-v2"}

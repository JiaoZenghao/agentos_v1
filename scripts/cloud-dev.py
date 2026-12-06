#!/usr/bin/env python3
"""Start the loopback-only demo, stop all four processes together on exit."""

import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / ".data"
PYTHON = sys.executable if sys.prefix != sys.base_prefix else ROOT / ".venv/bin/python"


def main():
    os.chdir(ROOT)
    DATA.mkdir(exist_ok=True)
    for port in (3000, 8100, 8200):
        with socket.socket() as check:
            check.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                check.bind(("127.0.0.1", port))
            except OSError:
                sys.exit(f"Port {port} is in use.")
    env = {
        **os.environ,
        "AGENTOS_DEMO": "1",
        "AGNO_TELEMETRY": "false",
        "AGNO_DURABLE": "0",
        "AGNO_SQLITE_PATH": str(DATA / "agentos-runtime.db"),
        "MODEL_ALIAS": "default",
        "NEXT_TELEMETRY_DISABLED": "1",
        "OBJECT_STORE": "local",
        "DATA_DIR": str(DATA),
        "DATABASE_URL": f"sqlite:///{DATA}/platform.db",
        "RUNTIME_URL": "http://127.0.0.1:8200",
        "PLATFORM_API_URL": "http://127.0.0.1:8100",
        "RUNTIME_JWT_SECRET": secrets.token_urlsafe(48),
        "OCR_LANG": "chi_sim+eng",
        "TESSDATA_PREFIX": str(DATA / "tessdata"),
    }
    for key in (
        "WORKER_DATABASE_URL",
        "AGNO_DATABASE_URL",
        "MODEL_CATALOG_JSON",
        "WORKSPACE_MODEL_POLICY_JSON",
        "EMBEDDING_BASE_URL",
        "RERANK_URL",
        "REDIS_URL",
        "REDIS_SENTINELS",
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "OIDC_ISSUER",
        "OIDC_CLIENT_ID",
        "WORKER_METRICS_PORT",
    ):
        env.pop(key, None)
    subprocess.run([PYTHON, "-m", "alembic", "upgrade", "head"], env=env, check=True)
    services = [
        (
            ROOT,
            [PYTHON, "-m", "uvicorn", "backend.runtime:app", "--host", "127.0.0.1", "--port", "8200"],
        ),
        (ROOT, [PYTHON, "-m", "uvicorn", "backend.app:app", "--host", "127.0.0.1", "--port", "8100"]),
        (ROOT, [PYTHON, "-m", "backend.worker"]),
        (ROOT / "web", ["npm", "run", "dev", "--", "--hostname", "127.0.0.1", "--port", "3000"]),
    ]
    children = []
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        for directory, command in services:
            children.append(subprocess.Popen(command, cwd=directory, env=env, start_new_session=True))
        while all(child.poll() is None for child in children):
            time.sleep(0.5)
        sys.exit("A service exited. See its startup output above.")
    finally:
        for child in children:
            try:
                os.killpg(child.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        for child in children:
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()


if __name__ == "__main__":
    main()

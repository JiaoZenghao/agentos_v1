"""Shared configuration for the platform's private AgentOS connection."""

import hashlib
import json
import os
import secrets
import tempfile
from pathlib import Path

AUDIENCE = "enterprise-agentos-runtime"
ISSUER = "enterprise-agentos-platform"
KNOWLEDGE_AGENT = "knowledge-v1"
VOUCHER_AGENT = "voucher-v1"


def component_id(base: str, alias: str, route: dict) -> str:
    routing = [alias, route["provider"], route["model"], route["data_class"]]
    if routing == ["default", "gateway", "default", "internal"]:
        return base
    signature = hashlib.sha256(json.dumps(routing).encode()).hexdigest()[:24]
    return f"{base}-{signature}"


def demo_mode() -> bool:
    return os.getenv("AGENTOS_DEMO") == "1"


def durable() -> bool:
    return os.getenv("AGNO_DURABLE", "1" if os.getenv("AGNO_DATABASE_URL") else "0") == "1"


def signing_key() -> str:
    key = os.getenv("RUNTIME_JWT_SECRET")
    if key:
        if len(key.encode()) < 32:
            raise ValueError("RUNTIME_JWT_SECRET must contain at least 32 bytes")
        return key
    if not demo_mode():
        raise ValueError("RUNTIME_JWT_SECRET is required")
    # All local demo processes share one random key. Atomic link publishes only a complete file.
    directory = Path(".data")
    directory.mkdir(exist_ok=True)
    path = directory / "runtime-demo.key"
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=directory, mode="w") as tmp:
            tmp.write(secrets.token_urlsafe(48))
            tmp.flush()
            try:
                os.link(tmp.name, path)
            except FileExistsError:
                pass
    return path.read_text()


def runtime_db():
    if url := os.getenv("AGNO_DATABASE_URL"):
        from agno.db.postgres import PostgresDb

        return PostgresDb(db_url=url, db_schema="agno", id="runtime")
    if not demo_mode():
        raise ValueError("AGNO_DATABASE_URL is required")
    from agno.db.sqlite import SqliteDb

    path = Path(os.getenv("AGNO_SQLITE_PATH", ".data/agentos-runtime.db"))
    path.parent.mkdir(parents=True, exist_ok=True)
    return SqliteDb(db_file=str(path), id="runtime")

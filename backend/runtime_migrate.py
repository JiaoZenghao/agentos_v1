"""Provision the pinned Agno schema once per release, before starting replicas."""

import asyncio

from agno.db.migrations.manager import MigrationManager

from backend.runtime_config import runtime_db


def main() -> None:
    db = runtime_db()
    # This is the schema provisioning routine used by AgentOS 3.3.0 on startup.
    db._create_all_tables()
    asyncio.run(MigrationManager(db).up(target_version="3.3.0"))
    if hasattr(db, "ensure_jobs_table"):
        db.ensure_jobs_table()


if __name__ == "__main__":
    main()

import os
from importlib import import_module

from alembic import context
from sqlalchemy import create_engine, pool

from backend.platform_core import Base

# Load model declarations before Alembic compares the live schema with metadata.
for component in ("knowledge", "marketplace", "notebooks", "projects", "schedules", "vouchers", "workflows"):
    import_module(f"backend.{component}")

url = os.environ.get("DATABASE_URL", "sqlite:///./agentos.db")
options = {"target_metadata": Base.metadata}
if context.is_offline_mode():
    context.configure(url=url, literal_binds=True, **options)
    with context.begin_transaction():
        context.run_migrations()
else:
    with create_engine(url, poolclass=pool.NullPool).connect() as connection:
        context.configure(connection=connection, **options)
        with context.begin_transaction():
            context.run_migrations()

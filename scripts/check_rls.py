"""Exercise the deployed API role's PostgreSQL isolation; all probe rows roll back.

Run as python -m scripts.check_rls with the API's PostgreSQL DATABASE_URL.
"""

from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from backend.platform_core import AuditEntry, Context, SessionLocal, audit, scope_session


def main():
    ctx = Context(tenant_id=str(uuid4()), workspace_id=str(uuid4()), user_id="rls-check", role="member")
    marker = str(uuid4())
    with SessionLocal() as session:
        scope_session(session, ctx)
        if session.get_bind().dialect.name != "postgresql":
            raise RuntimeError("Run this check with the PostgreSQL API role")
        if not session.scalar(text("SELECT row_security_active('audit_entries'::regclass)")):
            raise RuntimeError("RLS is bypassed by this database connection")
        audit(session, ctx, "rls.check", marker)
        session.flush()
        probe = select(AuditEntry.id).where(AuditEntry.resource == marker)
        assert session.scalar(probe), "own workspace cannot read its row"
        for name, value in (("tenant_id", ctx.tenant_id), ("workspace_id", ctx.workspace_id)):
            session.execute(
                text("SELECT set_config(:key, :value, true)"),
                {"key": "app." + name, "value": str(uuid4())},
            )
            assert session.scalar(probe) is None, f"row is visible across {name}"
            try:
                with session.begin_nested():
                    audit(session, ctx, "rls.check", marker)
                    session.flush()
            except DBAPIError as err:
                if getattr(err.orig, "sqlstate", None) != "42501":
                    raise
            else:
                raise AssertionError(f"insert crossed {name}")
            session.execute(
                text("SELECT set_config(:key, :value, true)"), {"key": "app." + name, "value": value}
            )
        assert not session.scalar(
            text("SELECT has_table_privilege(current_user, 'memberships', 'UPDATE')")
        )
        assert not session.scalar(
            text("SELECT has_table_privilege(current_user, 'platform_releases', 'UPDATE')")
        )
    print("Verified PostgreSQL workspace reads, writes, membership and release grants.")


if __name__ == "__main__":
    main()

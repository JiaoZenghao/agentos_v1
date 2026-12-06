"""Leased recurring workflow slots."""

from alembic import op
import sqlalchemy as sa

revision = "0005_schedules"
down_revision = "0004_notebooks"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "workflow_schedules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("workspace_id", sa.String(128), nullable=False),
        sa.Column("owner_id", sa.String(255), nullable=False),
        sa.Column("workflow_id", sa.String(36), sa.ForeignKey("workflow_versions.id"), nullable=False),
        sa.Column("input", sa.String, nullable=False),
        sa.Column("interval_minutes", sa.Integer, nullable=False),
        sa.Column("next_at", sa.BigInteger, nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("lease", sa.String(36)),
        sa.Column("lease_until", sa.BigInteger, nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("last_run_id", sa.String(36)),
        sa.Column("last_error", sa.String(200)),
    )
    op.create_index("ix_workflow_schedules_next_at", "workflow_schedules", ["next_at"])
    if op.get_context().dialect.name == "postgresql":
        scope = (
            "tenant_id=current_setting('app.tenant_id',true) AND workspace_id=current_setting('app.workspace_id',true) "
            "AND owner_id=current_setting('app.user_id',true)"
        )
        op.execute("ALTER TABLE workflow_schedules ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY own_schedule ON workflow_schedules TO agentos_api USING ({scope}) WITH CHECK ({scope})"
        )
        op.execute("GRANT SELECT, INSERT, UPDATE ON workflow_schedules TO agentos_api")
        op.execute(
            "CREATE POLICY schedule_poll ON workflow_schedules TO agentos_worker USING (true) WITH CHECK (true)"
        )
        op.execute("GRANT SELECT, UPDATE ON workflow_schedules TO agentos_worker")


def downgrade():
    op.drop_table("workflow_schedules")

"""Keep cron jobs outside the queue understood by interval-only releases."""

from alembic import op
import sqlalchemy as sa

revision = "0010_cron_queue"
down_revision = "0009_market"
branch_labels = None
depends_on = None

# Keep identifiers, leases, retries and execution history when moving a job.
cron_columns = (
    "id, tenant_id, workspace_id, owner_id, workflow_id, input, cron_expression, timezone, "
    "next_at, enabled, lease, lease_until, attempts, last_run_id, last_error"
)


def upgrade():
    postgres = op.get_context().dialect.name == "postgresql"
    if postgres:
        op.execute("LOCK TABLE workflow_schedules IN ACCESS EXCLUSIVE MODE")
    op.create_table(
        "workflow_cron_schedules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("workspace_id", sa.String(128), nullable=False),
        sa.Column("owner_id", sa.String(255), nullable=False),
        sa.Column("workflow_id", sa.String(36), sa.ForeignKey("workflow_versions.id"), nullable=False),
        sa.Column("input", sa.String, nullable=False),
        sa.Column("cron_expression", sa.String(120), nullable=False),
        sa.Column("timezone", sa.String(100), nullable=False),
        sa.Column("next_at", sa.BigInteger, nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("lease", sa.String(36)),
        sa.Column("lease_until", sa.BigInteger, nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("last_run_id", sa.String(36)),
        sa.Column("last_error", sa.String(200)),
    )
    op.create_index("ix_workflow_cron_schedules_next_at", "workflow_cron_schedules", ["next_at"])
    op.execute(
        f"INSERT INTO workflow_cron_schedules ({cron_columns}) "
        f"SELECT {cron_columns} FROM workflow_schedules WHERE interval_minutes IS NULL"
    )
    op.execute("DELETE FROM workflow_schedules WHERE interval_minutes IS NULL")
    with op.batch_alter_table("workflow_schedules") as batch:
        batch.drop_column("cron_expression")
        batch.drop_column("timezone")
        batch.alter_column("interval_minutes", existing_type=sa.Integer(), nullable=False)
    if postgres:
        scope = (
            "tenant_id=current_setting('app.tenant_id',true) AND workspace_id=current_setting('app.workspace_id',true) "
            "AND owner_id=current_setting('app.user_id',true)"
        )
        op.execute("ALTER TABLE workflow_cron_schedules ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY own_schedule ON workflow_cron_schedules TO agentos_api USING ({scope}) WITH CHECK ({scope})"
        )
        op.execute("GRANT SELECT, INSERT, UPDATE ON workflow_cron_schedules TO agentos_api")
        op.execute(
            "CREATE POLICY schedule_poll ON workflow_cron_schedules TO agentos_worker USING (true) WITH CHECK (true)"
        )
        op.execute("GRANT SELECT, UPDATE ON workflow_cron_schedules TO agentos_worker")


def downgrade():
    if op.get_context().dialect.name == "postgresql":
        op.execute("LOCK TABLE workflow_schedules, workflow_cron_schedules IN ACCESS EXCLUSIVE MODE")
    with op.batch_alter_table("workflow_schedules") as batch:
        batch.alter_column("interval_minutes", existing_type=sa.Integer(), nullable=True)
        batch.add_column(sa.Column("cron_expression", sa.String(120)))
        batch.add_column(sa.Column("timezone", sa.String(100)))
    op.execute(
        f"INSERT INTO workflow_schedules ({cron_columns}) SELECT {cron_columns} FROM workflow_cron_schedules"
    )
    op.drop_table("workflow_cron_schedules")

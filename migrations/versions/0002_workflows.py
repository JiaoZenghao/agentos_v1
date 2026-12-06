"""Immutable workflow definitions and scoped test checkpoints."""

from alembic import op
import sqlalchemy as sa

revision = "0002_workflows"
down_revision = "0001_platform"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "workflow_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("workspace_id", sa.String(128), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("graph", sa.JSON, nullable=False),
        sa.Column("evaluation", sa.String, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "workflow_tests",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workflow_id", sa.String(36), sa.ForeignKey("workflow_versions.id"), nullable=False),
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("workspace_id", sa.String(128), nullable=False),
        sa.Column("owner_id", sa.String(255), nullable=False),
        sa.Column("request_key", sa.String(160), nullable=False),
        sa.Column("input", sa.String, nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("node_id", sa.String(60), nullable=False),
        sa.Column("output", sa.String, nullable=False),
        sa.Column("evidence", sa.JSON, nullable=False),
        sa.Column("sources", sa.JSON, nullable=False),
        sa.Column("trace", sa.JSON, nullable=False),
        sa.Column("error", sa.String),
        sa.Column("lease", sa.String(36)),
        sa.Column("lease_until", sa.Integer, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "workspace_id", "owner_id", "request_key"),
    )
    if op.get_context().dialect.name == "postgresql":
        scope = "tenant_id=current_setting('app.tenant_id',true) AND workspace_id=current_setting('app.workspace_id',true)"
        for table, permissions in (
            ("workflow_versions", "SELECT, INSERT"),
            ("workflow_tests", "SELECT, INSERT, UPDATE"),
        ):
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            op.execute(
                f"CREATE POLICY workspace_scope ON {table} TO agentos_api USING ({scope}) WITH CHECK ({scope})"
            )
            op.execute(f"GRANT {permissions} ON {table} TO agentos_api")


def downgrade():
    op.drop_table("workflow_tests")
    op.drop_table("workflow_versions")

"""Workspace-scoped immutable marketplace releases."""

import sqlalchemy as sa
from alembic import op

revision = "0009_market"
down_revision = "0008_schedule_cron"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "marketplace_releases",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("workspace_id", sa.String(128), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("version", sa.String(64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("filename", sa.String(240), nullable=False),
        sa.Column("storage_key", sa.String(194), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("published_by", sa.String(255), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "workspace_id", "name", "version"),
    )
    if op.get_context().dialect.name == "postgresql":
        scope = (
            "tenant_id=current_setting('app.tenant_id',true) AND "
            "workspace_id=current_setting('app.workspace_id',true)"
        )
        op.execute("ALTER TABLE marketplace_releases ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY workspace_scope ON marketplace_releases TO agentos_api "
            f"USING ({scope}) WITH CHECK ({scope})"
        )
        op.execute("GRANT SELECT, INSERT ON marketplace_releases TO agentos_api")


def downgrade():
    op.drop_table("marketplace_releases")

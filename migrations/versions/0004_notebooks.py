"""Scoped employee publications, private notebooks, and revisioned notes/drafts."""

import sqlalchemy as sa
from alembic import op

revision = "0004_notebooks"
down_revision = "0003_model_routes"
branch_labels = None
depends_on = None


def scoped():
    return [
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("workspace_id", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    ]


def upgrade():
    op.create_table(
        "digital_employees",
        *scoped(),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("instructions", sa.Text(), nullable=False),
        sa.Column("knowledge_ids", sa.JSON(), nullable=False),
        sa.UniqueConstraint("tenant_id", "workspace_id", "name", "version"),
    )
    op.create_table(
        "notebooks",
        *scoped(),
        sa.Column("owner_id", sa.String(255), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
    )
    op.create_table(
        "notebook_entries",
        *scoped(),
        sa.Column("notebook_id", sa.String(36), sa.ForeignKey("notebooks.id"), nullable=False),
        sa.Column("owner_id", sa.String(255), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("text", sa.Text()),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("employee_id", sa.String(36), sa.ForeignKey("digital_employees.id")),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("knowledge_questions.id")),
        sa.Column("sources", sa.JSON(), nullable=False),
        sa.Column("request_digest", sa.String(64)),
    )
    op.create_index("ix_notebook_entries_notebook_id", "notebook_entries", ["notebook_id"])
    if op.get_context().dialect.name == "postgresql":
        workspace = "tenant_id=current_setting('app.tenant_id',true) AND workspace_id=current_setting('app.workspace_id',true)"
        private = workspace + " AND owner_id=current_setting('app.user_id',true)"
        for table, predicate, grants in (
            ("digital_employees", workspace, "SELECT, INSERT"),
            ("notebooks", private, "SELECT, INSERT, UPDATE"),
            ("notebook_entries", private, "SELECT, INSERT, UPDATE"),
        ):
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            op.execute(
                f"CREATE POLICY notebook_scope ON {table} TO agentos_api USING ({predicate}) WITH CHECK ({predicate})"
            )
            op.execute(f"GRANT {grants} ON {table} TO agentos_api")


def downgrade():
    op.drop_table("notebook_entries")
    op.drop_table("notebooks")
    op.drop_table("digital_employees")

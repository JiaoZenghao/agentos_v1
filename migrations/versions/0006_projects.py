"""Workspace projects and task ownership."""

from alembic import op
import sqlalchemy as sa

revision = "0006_projects"
down_revision = "0005_schedules"
branch_labels = None
depends_on = None


def workspace_columns():
    return [
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("workspace_id", sa.String(128), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("created_by", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    ]


def upgrade():
    op.create_table(
        "projects",
        *workspace_columns(),
        sa.Column("name", sa.String(120), nullable=False),
        sa.UniqueConstraint("tenant_id", "workspace_id", "id"),
    )
    op.create_table(
        "project_tasks",
        *workspace_columns(),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("assignee_id", sa.String(255)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "workspace_id", "project_id"],
            ["projects.tenant_id", "projects.workspace_id", "projects.id"],
        ),
    )
    op.create_index("ix_project_tasks_project_id", "project_tasks", ["project_id"])
    if op.get_context().dialect.name == "postgresql":
        scope = (
            "tenant_id=current_setting('app.tenant_id',true) AND "
            "workspace_id=current_setting('app.workspace_id',true)"
        )
        for table in ("projects", "project_tasks"):
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            op.execute(
                f"CREATE POLICY workspace_scope ON {table} TO agentos_api USING ({scope}) WITH CHECK ({scope})"
            )
        op.execute("GRANT SELECT, INSERT ON projects TO agentos_api")
        op.execute("GRANT SELECT, INSERT, UPDATE ON project_tasks TO agentos_api")


def downgrade():
    op.drop_table("project_tasks")
    op.drop_table("projects")

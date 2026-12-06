"""Create versioned knowledge, voucher and workspace platform tables."""

from alembic import op
from pgvector.sqlalchemy import Vector
import sqlalchemy as sa

revision = "0001_platform"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    if op.get_context().dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "audit_entries",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=128), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("user_id", sa.String(length=255), nullable=False),
        sa.Column("action", sa.String(length=128), nullable=False),
        sa.Column("resource", sa.String(length=512), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_audit_entries_tenant_id"), "audit_entries", ["tenant_id"], unique=False)
    op.create_index(
        op.f("ix_audit_entries_workspace_id"), "audit_entries", ["workspace_id"], unique=False
    )
    op.create_table(
        "knowledge_chunks",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("version_id", sa.String(length=36), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("location", sa.String(length=260), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("embedding", sa.JSON().with_variant(Vector(1024), "postgresql"), nullable=True),
        sa.Column("embedding_model", sa.String(length=120), nullable=True),
        sa.Column("tenant_id", sa.String(length=200), nullable=False),
        sa.Column("workspace_id", sa.String(length=200), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("version_id", "ordinal"),
    )
    op.create_index(
        op.f("ix_knowledge_chunks_tenant_id"), "knowledge_chunks", ["tenant_id"], unique=False
    )
    op.create_index(
        op.f("ix_knowledge_chunks_version_id"), "knowledge_chunks", ["version_id"], unique=False
    )
    op.create_index(
        op.f("ix_knowledge_chunks_workspace_id"), "knowledge_chunks", ["workspace_id"], unique=False
    )
    op.create_table(
        "knowledge_documents",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("knowledge_id", sa.String(length=36), nullable=False),
        sa.Column("owner_id", sa.String(length=255), nullable=False),
        sa.Column("visibility", sa.String(length=16), nullable=False),
        sa.Column("active_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("tenant_id", sa.String(length=200), nullable=False),
        sa.Column("workspace_id", sa.String(length=200), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_knowledge_documents_knowledge_id"),
        "knowledge_documents",
        ["knowledge_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_knowledge_documents_tenant_id"), "knowledge_documents", ["tenant_id"], unique=False
    )
    op.create_index(
        op.f("ix_knowledge_documents_workspace_id"),
        "knowledge_documents",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "knowledge_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("question_id", sa.String(length=36), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("tenant_id", sa.String(length=200), nullable=False),
        sa.Column("workspace_id", sa.String(length=200), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("question_id", "sequence"),
    )
    op.create_index(
        op.f("ix_knowledge_events_question_id"), "knowledge_events", ["question_id"], unique=False
    )
    op.create_index(
        op.f("ix_knowledge_events_tenant_id"), "knowledge_events", ["tenant_id"], unique=False
    )
    op.create_index(
        op.f("ix_knowledge_events_workspace_id"), "knowledge_events", ["workspace_id"], unique=False
    )
    op.create_table(
        "knowledge_libraries",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=180), nullable=False),
        sa.Column("owner_id", sa.String(length=255), nullable=False),
        sa.Column("visibility", sa.String(length=16), nullable=False),
        sa.Column("tenant_id", sa.String(length=200), nullable=False),
        sa.Column("workspace_id", sa.String(length=200), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_knowledge_libraries_tenant_id"), "knowledge_libraries", ["tenant_id"], unique=False
    )
    op.create_index(
        op.f("ix_knowledge_libraries_workspace_id"),
        "knowledge_libraries",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "knowledge_questions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_id", sa.String(length=255), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("native_id", sa.String(length=100), nullable=True),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("citations", sa.JSON(), nullable=False),
        sa.Column("knowledge_id", sa.String(length=36), nullable=True),
        sa.Column("tenant_id", sa.String(length=200), nullable=False),
        sa.Column("workspace_id", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("lease", sa.String(length=36), nullable=True),
        sa.Column("lease_until", sa.DateTime(), nullable=True),
        sa.Column("error", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_knowledge_questions_lease_until"), "knowledge_questions", ["lease_until"], unique=False
    )
    op.create_index(
        op.f("ix_knowledge_questions_owner_id"), "knowledge_questions", ["owner_id"], unique=False
    )
    op.create_index(
        op.f("ix_knowledge_questions_status"), "knowledge_questions", ["status"], unique=False
    )
    op.create_index(
        op.f("ix_knowledge_questions_tenant_id"), "knowledge_questions", ["tenant_id"], unique=False
    )
    op.create_index(
        op.f("ix_knowledge_questions_workspace_id"),
        "knowledge_questions",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "knowledge_versions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("document_id", sa.String(length=36), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("filename", sa.String(length=240), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("storage_key", sa.String(length=600), nullable=False),
        sa.Column("owner_id", sa.String(length=255), nullable=False),
        sa.Column("tenant_id", sa.String(length=200), nullable=False),
        sa.Column("workspace_id", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("lease", sa.String(length=36), nullable=True),
        sa.Column("lease_until", sa.DateTime(), nullable=True),
        sa.Column("error", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("document_id", "number"),
    )
    op.create_index(
        op.f("ix_knowledge_versions_document_id"), "knowledge_versions", ["document_id"], unique=False
    )
    op.create_index(
        op.f("ix_knowledge_versions_lease_until"), "knowledge_versions", ["lease_until"], unique=False
    )
    op.create_index(op.f("ix_knowledge_versions_status"), "knowledge_versions", ["status"], unique=False)
    op.create_index(
        op.f("ix_knowledge_versions_tenant_id"), "knowledge_versions", ["tenant_id"], unique=False
    )
    op.create_index(
        op.f("ix_knowledge_versions_workspace_id"), "knowledge_versions", ["workspace_id"], unique=False
    )
    op.create_table(
        "memberships",
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("tenant_id", sa.String(length=128), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.PrimaryKeyConstraint("subject", "workspace_id"),
    )
    op.create_table(
        "monthly_usage",
        sa.Column("tenant_id", sa.String(length=128), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("period", sa.String(length=7), nullable=False),
        sa.Column("runs", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "workspace_id", "period"),
    )
    op.create_table(
        "platform_releases",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=128), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("prompt", sa.String(), nullable=False),
        sa.Column("model_alias", sa.String(length=128), nullable=False),
        sa.Column("tools", sa.JSON(), nullable=False),
        sa.Column("knowledge_ids", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_platform_releases_tenant_id"), "platform_releases", ["tenant_id"], unique=False
    )
    op.create_index(
        op.f("ix_platform_releases_workspace_id"), "platform_releases", ["workspace_id"], unique=False
    )
    op.create_table(
        "platform_runs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=128), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("user_id", sa.String(length=255), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=64), nullable=False),
        sa.Column("release_id", sa.String(length=64), nullable=False),
        sa.Column("model_alias", sa.String(length=128), nullable=False),
        sa.Column("prompt", sa.String(), nullable=False),
        sa.Column("tools", sa.JSON(), nullable=False),
        sa.Column("knowledge_ids", sa.JSON(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("traceparent", sa.String(length=128), nullable=True),
        sa.Column("price_version", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_platform_runs_tenant_id"), "platform_runs", ["tenant_id"], unique=False)
    op.create_index(
        op.f("ix_platform_runs_workspace_id"), "platform_runs", ["workspace_id"], unique=False
    )
    op.create_table(
        "voucher_exports",
        sa.Column("voucher_id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=128), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("voucher_id"),
    )
    op.create_table(
        "vouchers",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=128), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("user_id", sa.String(length=255), nullable=False),
        sa.Column("request_key", sa.String(length=160), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("object_key", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("available_at", sa.BigInteger(), nullable=False),
        sa.Column("lease_token", sa.String(length=36), nullable=True),
        sa.Column("fields", sa.JSON(), nullable=False),
        sa.Column("extracted_fields", sa.JSON(), nullable=False),
        sa.Column("issues", sa.JSON(), nullable=False),
        sa.Column("error", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("reviewed_by", sa.String(length=255), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "workspace_id", "user_id", "request_key"),
    )
    op.create_index(op.f("ix_vouchers_status"), "vouchers", ["status"], unique=False)
    op.create_index(op.f("ix_vouchers_tenant_id"), "vouchers", ["tenant_id"], unique=False)
    op.create_index(op.f("ix_vouchers_workspace_id"), "vouchers", ["workspace_id"], unique=False)
    op.create_table(
        "workspace_policies",
        sa.Column("tenant_id", sa.String(length=128), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("active_id", sa.String(length=64), nullable=False),
        sa.Column("monthly_limit", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "workspace_id"),
    )
    if op.get_context().dialect.name == "postgresql":
        _grant_access()


# Application roles never own tables. Only the migration owner provisions membership.
API_GRANTS = {
    "memberships": "SELECT",
    "monthly_usage": "SELECT, INSERT, UPDATE",
    "workspace_policies": "SELECT, INSERT, UPDATE",
    "platform_releases": "SELECT, INSERT",
    "platform_runs": "SELECT, INSERT, UPDATE",
    "audit_entries": "SELECT, INSERT",
    "knowledge_libraries": "SELECT, INSERT",
    "knowledge_documents": "SELECT, INSERT, UPDATE",
    "knowledge_versions": "SELECT, INSERT, UPDATE",
    "knowledge_chunks": "SELECT, INSERT, DELETE",
    "knowledge_questions": "SELECT, INSERT, UPDATE",
    "knowledge_events": "SELECT, INSERT, DELETE",
    "vouchers": "SELECT, INSERT, UPDATE",
    "voucher_exports": "SELECT, INSERT",
}
WORKER_GRANTS = {
    "knowledge_versions": "SELECT, UPDATE",
    "knowledge_questions": "SELECT, UPDATE",
    "vouchers": "SELECT, UPDATE",
    "platform_runs": "SELECT, UPDATE",
    "audit_entries": "INSERT",
}


def _grant_access():
    scope = (
        "tenant_id = current_setting('app.tenant_id', true) AND "
        "workspace_id = current_setting('app.workspace_id', true)"
    )
    op.execute("GRANT USAGE ON SCHEMA public TO agentos_api, agentos_worker")
    for table, grants in API_GRANTS.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        predicate = "subject = current_setting('app.user_id', true)" if table == "memberships" else scope
        op.execute(
            f"CREATE POLICY workspace_scope ON {table} TO agentos_api USING ({predicate}) WITH CHECK ({predicate})"
        )
        op.execute(f"GRANT {grants} ON {table} TO agentos_api")
    for table, grants in WORKER_GRANTS.items():
        op.execute(
            f"CREATE POLICY process_queue ON {table} TO agentos_worker USING (true) WITH CHECK (true)"
        )
        op.execute(f"GRANT {grants} ON {table} TO agentos_worker")


def downgrade():
    for table in reversed(API_GRANTS):
        op.drop_table(table)

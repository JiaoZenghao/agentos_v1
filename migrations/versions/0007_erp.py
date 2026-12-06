"""Keep ERP delivery state with the immutable approved voucher export."""

from alembic import op
import sqlalchemy as sa

revision = "0007_erp"
down_revision = "0006_projects"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "voucher_exports", sa.Column("erp_status", sa.String(16), nullable=False, server_default="idle")
    )
    op.add_column("voucher_exports", sa.Column("erp_destination", sa.String(2000)))
    op.add_column("voucher_exports", sa.Column("erp_reference", sa.String(255)))
    op.add_column("voucher_exports", sa.Column("erp_token", sa.String(36)))
    op.add_column(
        "voucher_exports",
        sa.Column("erp_busy_until", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.create_index("ix_voucher_exports_erp_status", "voucher_exports", ["erp_status"])
    if op.get_context().dialect.name == "postgresql":
        op.execute("GRANT UPDATE (erp_status, erp_destination) ON voucher_exports TO agentos_api")
        op.execute(
            "CREATE POLICY process_queue ON voucher_exports TO agentos_worker USING (true) WITH CHECK (true)"
        )
        op.execute(
            "GRANT SELECT, UPDATE (erp_status, erp_reference, erp_token, erp_busy_until) ON voucher_exports TO agentos_worker"
        )


def downgrade():
    if op.get_context().dialect.name == "postgresql":
        op.execute("DROP POLICY process_queue ON voucher_exports")
        op.execute("REVOKE SELECT ON voucher_exports FROM agentos_worker")
    op.drop_index("ix_voucher_exports_erp_status", table_name="voucher_exports")
    for name in ("erp_busy_until", "erp_token", "erp_reference", "erp_destination", "erp_status"):
        op.drop_column("voucher_exports", name)

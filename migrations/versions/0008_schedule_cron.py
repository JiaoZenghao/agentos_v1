"""Allow cron schedules with an IANA timezone alongside interval schedules."""

from alembic import op
import sqlalchemy as sa

revision = "0008_schedule_cron"
down_revision = "0007_erp"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("workflow_schedules") as batch:
        batch.alter_column("interval_minutes", existing_type=sa.Integer(), nullable=True)
        batch.add_column(sa.Column("cron_expression", sa.String(120)))
        batch.add_column(sa.Column("timezone", sa.String(100)))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM workflow_schedules WHERE interval_minutes IS NULL")):
        raise RuntimeError("Convert cron schedules to interval schedules before downgrading.")
    with op.batch_alter_table("workflow_schedules") as batch:
        batch.drop_column("cron_expression")
        batch.drop_column("timezone")
        batch.alter_column("interval_minutes", existing_type=sa.Integer(), nullable=False)

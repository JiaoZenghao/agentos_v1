"""Keep the actual model route and recorded price for each accepted run."""

from alembic import op
import sqlalchemy as sa

revision = "0003_model_routes"
down_revision = "0002_workflows"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("platform_runs", sa.Column("model_snapshot", sa.JSON(), nullable=True))
    op.add_column("platform_runs", sa.Column("cost_cny", sa.Numeric(32, 12), nullable=True))


def downgrade():
    op.drop_column("platform_runs", "cost_cny")
    op.drop_column("platform_runs", "model_snapshot")

"""Store experiment input, triplet and final result."""

from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "experiment_groups",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("request_key", sa.String(200), nullable=False),
        sa.Column("inputs", sa.JSON(), nullable=False),
        sa.Column("run_ids", sa.JSON(), nullable=False),
        sa.Column("comparison", sa.JSON(), nullable=True),
        sa.UniqueConstraint("request_key"),
    )


def downgrade() -> None:
    op.drop_table("experiment_groups")

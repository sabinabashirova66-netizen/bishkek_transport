"""Index the run catalog and link previously scheduled experiment runs."""

from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("experiment_group_id", sa.String(80), nullable=True))
    op.add_column("runs", sa.Column("demand_estimates", sa.JSON(), nullable=True))
    groups = sa.table("experiment_groups", sa.column("id"), sa.column("run_ids", sa.JSON()))
    runs = sa.table("runs", sa.column("id"), sa.column("experiment_group_id"))
    db = op.get_bind()
    for group_id, ids in db.execute(sa.select(groups.c.id, groups.c.run_ids)).all():
        db.execute(runs.update().where(runs.c.id.in_(ids)).values(experiment_group_id=group_id))
    op.create_index("ix_runs_experiment_group_id", "runs", ["experiment_group_id"])
    op.create_index("ix_runs_catalog_order", "runs", ["created_at", "id"])


def downgrade() -> None:
    op.drop_index("ix_runs_catalog_order", table_name="runs")
    op.drop_index("ix_runs_experiment_group_id", table_name="runs")
    op.drop_column("runs", "demand_estimates")
    op.drop_column("runs", "experiment_group_id")

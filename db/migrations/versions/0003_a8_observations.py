"""Preserve previous manual runs and their original replay parameters."""

from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("run_mode", sa.String(16), nullable=False, server_default="manual"))
    op.add_column("runs", sa.Column("executed_policy", sa.String(32), nullable=True))
    scenarios = sa.table("scenarios", sa.column("id", sa.String), sa.column("config", sa.JSON))
    db = op.get_bind()
    key = scenarios.c.id == "a7-sensor-failure"
    config = db.scalar(sa.select(scenarios.c.config).where(key))
    if config and "observation_mode" not in config and config.get("door_counter_failure"):
        db.execute(scenarios.update().where(key).values(config={**config, "observation_mode": "sensor_failure"}))


def downgrade() -> None:
    scenarios = sa.table("scenarios", sa.column("id", sa.String), sa.column("config", sa.JSON))
    db = op.get_bind()
    for key, config in db.execute(sa.select(scenarios.c.id, scenarios.c.config)).all():
        if "observation_mode" in config or "fare_miss_rate" in config:
            config.pop("observation_mode", None)
            config.pop("fare_miss_rate", None)
            db.execute(scenarios.update().where(scenarios.c.id == key).values(config=config))
    op.drop_column("runs", "executed_policy")
    op.drop_column("runs", "run_mode")

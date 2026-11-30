"""batch_alter_table() runs its operations when the block exits; lines still point at each one."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    with op.batch_alter_table("prices") as batch:
        batch.add_column(sa.Column("source", sa.Text))  # migrationguard:ignore MG010 reason="tiny"
        batch.create_unique_constraint("uq_prices_source", ["source"])

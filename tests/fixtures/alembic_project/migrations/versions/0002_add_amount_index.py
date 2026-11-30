"""Index an existing table the blocking way (MG001) and add a column (MG010)."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.add_column("prices", sa.Column("amount", sa.Integer))
    op.create_index("idx_prices_amount", "prices", ["amount"])

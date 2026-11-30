"""Python-comment suppressions point at the op.* call that generates the SQL."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    # migrationguard:ignore MG001 reason="prices is tiny in every environment"
    op.create_index("idx_prices_amount_product", "prices", ["amount", "product_id"])
    op.alter_column(
        "prices",
        "amount",  # migrationguard:ignore MG013 reason="no reader uses amount yet"
        new_column_name="amount_cents",
    )
    # migrationguard:ignore MG012 reason="stale: nothing is dropped here"
    op.add_column("prices", sa.Column("currency", sa.Text))
    op.create_index("idx_prices_currency", "prices", ["currency"])

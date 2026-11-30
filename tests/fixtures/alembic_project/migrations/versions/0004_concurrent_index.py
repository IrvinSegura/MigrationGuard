"""A concurrent index inside autocommit_block(): no MG001 and no MG002."""

from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            "idx_prices_product_amount",
            "prices",
            ["product_id", "amount"],
            postgresql_concurrently=True,
        )

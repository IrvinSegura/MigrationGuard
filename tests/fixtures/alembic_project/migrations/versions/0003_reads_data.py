"""Reads data in upgrade(), which cannot run offline (MG997)."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    count = op.get_bind().execute(sa.text("SELECT count(*) FROM prices")).scalar()
    if count:
        op.add_column("prices", sa.Column("note", sa.Text))

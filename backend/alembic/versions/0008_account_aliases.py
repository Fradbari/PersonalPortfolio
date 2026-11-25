"""account_aliases (data-ops, ADR-0039)

Tabella degli alias dei conti uniti: ogni riga ricorda un nome raw (`alias`) che oggi
risolve a un conto canonico (`account_id`). Serve a far risolvere ai prossimi import il
nome vecchio sul conto unito, senza ricreare quello assorbito dal merge.

Solo create_table: nessun batch_alter_table, nessun tocco a `transactions` (un ALTER via
batch droppa i trigger FTS di 0005, vedi docstring di 0005).

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-25
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: Union[str, None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "account_aliases",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("alias", sa.String(), nullable=False, unique=True),
        sa.Column(
            "account_id",
            sa.Integer(),
            sa.ForeignKey("accounts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("account_aliases")

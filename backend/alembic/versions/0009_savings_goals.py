"""savings_goals (finanza-obiettivi)

Tabella degli obiettivi di risparmio: titolo, importo target, data di inizio e scadenza
opzionale. Nessuna FK, nessun trigger. `sqlite_autoincrement=True` evita il riuso degli id
dopo una cancellazione (stesso criterio di `chat_sessions`, revision 0007).

Nessun batch_alter_table: una batch su tabelle con trigger FTS (0005) li droppa. Qui si
crea solo una tabella nuova, quindi non serve.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-13
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: Union[str, None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "savings_goals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("target_amount", sa.Float(), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("length(trim(title)) > 0", name="ck_savings_goals_title_not_blank"),
        sa.CheckConstraint("target_amount > 0", name="ck_savings_goals_target_positive"),
        sa.CheckConstraint(
            "due_date IS NULL OR due_date >= start_date", name="ck_savings_goals_due_after_start"
        ),
        sqlite_autoincrement=True,
    )


def downgrade() -> None:
    op.drop_table("savings_goals")

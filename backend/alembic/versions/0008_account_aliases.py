"""account_aliases + trigger di esclusione reciproca (data-ops, ADR-0039)

Tabella degli alias dei conti uniti: ogni riga ricorda un nome raw (`alias`) che oggi
risolve a un conto canonico (`account_id`). Serve a far risolvere ai prossimi import il
nome vecchio sul conto unito, senza ricreare quello assorbito dal merge.

Quattro trigger tengono l'invariante "un alias non e' mai il nome di un conto" (ADR-0039
p.2) anche quando una lettura precedente e' scaduta: BEFORE INSERT e BEFORE UPDATE OF alias
su `account_aliases`, BEFORE INSERT e BEFORE UPDATE OF name su `accounts`. Il confronto e'
quello di default di SQLite (BINARY, `=` senza COLLATE): `principale` e `Principale` sono
due nomi diversi, come per `accounts.name`. Il messaggio contiene il marcatore
"ADR-0039 p.2": il codice applicativo riconosce cosi' questo IntegrityError e non lo
confonde con la UNIQUE di `hash_dedup`.

Nessun batch_alter_table, nessun tocco a `transactions` (un ALTER via batch droppa i
trigger FTS di 0005, vedi docstring di 0005). Per la stessa ragione una futura batch su
`accounts` o `account_aliases` droppa questi trigger: va ricreata nella stessa revision
(canary in tests/test_account_aliases_schema.py).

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

_CLASH_MESSAGE = "Nome di conto e alias non possono coincidere (ADR-0039 p.2)"

_TRIGGER_NAMES = (
    "trg_account_aliases_insert_name_clash",
    "trg_account_aliases_update_name_clash",
    "trg_accounts_insert_alias_clash",
    "trg_accounts_update_alias_clash",
)

_CREATE_TRIGGERS = (
    f"""
CREATE TRIGGER trg_account_aliases_insert_name_clash BEFORE INSERT ON account_aliases
WHEN EXISTS (SELECT 1 FROM accounts WHERE name = NEW.alias)
BEGIN
    SELECT RAISE(ABORT, '{_CLASH_MESSAGE}');
END
""",
    f"""
CREATE TRIGGER trg_account_aliases_update_name_clash BEFORE UPDATE OF alias ON account_aliases
WHEN EXISTS (SELECT 1 FROM accounts WHERE name = NEW.alias)
BEGIN
    SELECT RAISE(ABORT, '{_CLASH_MESSAGE}');
END
""",
    f"""
CREATE TRIGGER trg_accounts_insert_alias_clash BEFORE INSERT ON accounts
WHEN EXISTS (SELECT 1 FROM account_aliases WHERE alias = NEW.name)
BEGIN
    SELECT RAISE(ABORT, '{_CLASH_MESSAGE}');
END
""",
    f"""
CREATE TRIGGER trg_accounts_update_alias_clash BEFORE UPDATE OF name ON accounts
WHEN EXISTS (SELECT 1 FROM account_aliases WHERE alias = NEW.name)
BEGIN
    SELECT RAISE(ABORT, '{_CLASH_MESSAGE}');
END
""",
)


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
    for statement in _CREATE_TRIGGERS:
        op.execute(statement)


def downgrade() -> None:
    # Prima i trigger (quelli su `accounts` leggono `account_aliases`), poi la tabella.
    for name in reversed(_TRIGGER_NAMES):
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    op.drop_table("account_aliases")

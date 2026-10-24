"""chat_sessions con AUTOINCREMENT: nessun riuso di id (debt-sweep T5, ADR-0037)

Senza AUTOINCREMENT SQLite riassegna il rowid piu' alto appena liberato: una sessione
cancellata da un tab e ricreata da un altro riprende lo stesso id, e un follow-up dal
primo tab si accoda alla chat sbagliata invece di ricevere il 404 (ADR-0037, contesto).
AUTOINCREMENT su SQLite non si aggiunge con un ALTER: la tabella va ricreata.

DEROGA ESPLICITA E CIRCOSCRITTA alla regola "nessun batch_alter_table" di 0005/0006
(ADR-0037 p.2). Quella regola protegge `transactions`: una batch su quella tabella la
ricrea e droppa i 3 trigger FTS di 0005 (canary in `test_fts_triggers.py`, da non
invertire). Qui la batch ricrea SOLO `chat_sessions`, che non ha trigger ne' indici
propri e non alimenta alcun indice FTS. `chat_messages` non viene toccata: la sua
REFERENCES punta a `chat_sessions` per nome e torna valida appena la tabella temporanea
viene rinominata. La deroga vale per questa revision e questa tabella; non si estende.

Copiando le righe con i loro id nella tabella nuova, SQLite semina `sqlite_sequence` a
MAX(id) da se'. Limite dichiarato (ADR-0037 p.5): un id cancellato PRIMA dell'upgrade non
lascia traccia e puo' essere riassegnato una volta sola.

Foreign key: con `PRAGMA foreign_keys=ON` il DROP TABLE interno alla batch esegue un
DELETE implicito sulla tabella padre e l'ON DELETE CASCADE porta via tutti i
`chat_messages`. Le spegne `alembic/env.py` prima della transazione (ADR-0037 p.3), non
questa migration: niente `autocommit_block()`, che spezzerebbe la transazione a meta'
della ricreazione e potrebbe lasciare `_alembic_tmp_chat_sessions` senza `chat_sessions`.

Revision ID: 0007
Revises: 0006
Create Date: 2026-10-24
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Nessuna operazione dentro la batch: `recreate="always"` basta a far ricreare la
    # tabella (create tmp -> copy -> drop -> rename) con le opzioni di `table_kwargs`.
    with op.batch_alter_table(
        "chat_sessions", recreate="always", table_kwargs={"sqlite_autoincrement": True}
    ):
        pass


def downgrade() -> None:
    # Stessa ricreazione senza il kwarg: la reflection SQLite non riporta AUTOINCREMENT
    # fra le opzioni della tabella, quindi la tabella torna INTEGER PRIMARY KEY semplice.
    # Il DROP della tabella con AUTOINCREMENT rimuove anche la sua riga in sqlite_sequence.
    with op.batch_alter_table("chat_sessions", recreate="always"):
        pass

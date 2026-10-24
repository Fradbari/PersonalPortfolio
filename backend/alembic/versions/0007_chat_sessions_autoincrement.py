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

Tabella temporanea orfana (ADR-0037 p.3): SQLite in Alembic ha `transactional_ddl = False`
e pysqlite (modalita' legacy) apre il BEGIN solo prima del primo DML. Il `CREATE TABLE
_alembic_tmp_chat_sessions` della batch precede la copia, quindi gira in autocommit e resta
committato anche se il resto (INSERT...SELECT, DROP, RENAME, versione) viene annullato. Un
fallimento a meta' lascia `chat_sessions` intatta piu' una tmp vuota, e il rerun fallirebbe
su "already exists" (all'avvio del container: loop `alembic upgrade head && uvicorn`). Da
qui il preambolo `_clear_orphan_tmp_table()` in testa a upgrade e downgrade: tmp vuota ->
DROP; tmp con righe -> errore esplicito, nessun DROP.

Revision ID: 0007
Revises: 0006
Create Date: 2026-10-24
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Nome che la batch di Alembic da' alla tabella temporanea (`_alembic_tmp_<tabella>`).
_TMP_TABLE = "_alembic_tmp_chat_sessions"


def _clear_orphan_tmp_table() -> None:
    """Rimuove la tabella temporanea lasciata da un'esecuzione precedente fallita a meta'.

    Perche' puo' esistere: il CREATE della tmp gira in autocommit (vedi docstring del
    modulo, ADR-0037 p.3) e sopravvive al rollback del resto della ricreazione. In quel
    caso e' sempre VUOTA: la copia delle righe e' DML, sta nella transazione e viene
    annullata con il resto. Vuota -> DROP, e la batch riparte pulita.

    Con righe NON si droppa: non e' lo stato lasciato da quel fallimento, e la tmp potrebbe
    contenere le uniche copie delle sessioni (es. `chat_sessions` gia' droppata). Si
    solleva prima di qualunque scrittura: la transazione per-migration viene annullata
    (vuota) e `alembic_version` resta dov'era.

    Transazioni: a inizio migration Alembic ha appena aperto la transazione per-migration
    lato SQLAlchemy, ma il BEGIN SQLite non e' ancora partito (nessun DML finora; la
    versione si aggiorna a fine step). Le due letture e il DROP (DDL) girano quindi in
    autocommit: il DROP e' committato subito, che e' cio' che serve (se poi la batch
    fallisce, il rerun trova al massimo la nuova tmp vuota e la ripulisce di nuovo). Con
    una connessione esterna gia' in transazione il DROP finisce dentro quella transazione
    ed e' annullato con essa: nessuno stato peggiore. Foreign key: la tmp e' una copia di
    `chat_sessions`, che non ha FK proprie, e `chat_messages` punta a `chat_sessions` per
    nome, non alla tmp; con le FK spente da `env.py` (o accese) il DROP non tocca altro.
    """
    bind = op.get_bind()
    if not sa.inspect(bind).has_table(_TMP_TABLE):
        return
    # Nome tra virgolette: e' la costante di modulo qui sopra, non input utente.
    rows = bind.execute(sa.text(f'SELECT COUNT(*) FROM "{_TMP_TABLE}"')).scalar_one()
    if rows:
        raise RuntimeError(
            f"0007: la tabella temporanea residua {_TMP_TABLE} non e' vuota ({rows} righe). "
            "Potrebbe contenere le uniche copie delle sessioni chat: nessun DROP eseguito, "
            "ricreazione di chat_sessions NON avviata. Serve un intervento manuale: "
            "verificare il contenuto rispetto a chat_sessions, ripristinare le righe "
            "mancanti e rimuovere la tabella temporanea prima di rilanciare la migration "
            "(ADR-0037)."
        )
    op.execute(sa.text(f'DROP TABLE "{_TMP_TABLE}"'))


def upgrade() -> None:
    _clear_orphan_tmp_table()
    # Nessuna operazione dentro la batch: `recreate="always"` basta a far ricreare la
    # tabella (create tmp -> copy -> drop -> rename) con le opzioni di `table_kwargs`.
    with op.batch_alter_table(
        "chat_sessions", recreate="always", table_kwargs={"sqlite_autoincrement": True}
    ):
        pass


def downgrade() -> None:
    _clear_orphan_tmp_table()  # stesso rischio: la batch del downgrade crea la stessa tmp
    # Stessa ricreazione senza il kwarg: la reflection SQLite non riporta AUTOINCREMENT
    # fra le opzioni della tabella, quindi la tabella torna INTEGER PRIMARY KEY semplice.
    # Il DROP della tabella con AUTOINCREMENT rimuove anche la sua riga in sqlite_sequence.
    with op.batch_alter_table("chat_sessions", recreate="always"):
        pass

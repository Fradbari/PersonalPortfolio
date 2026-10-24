"""Alembic environment — usa i modelli SQLAlchemy e l'URL da settings (.env).

Foreign key governate qui, per TUTTE le migration (ADR-0037 p.3). Su SQLite, prima di
`context.begin_transaction()`: (1) legge `PRAGMA foreign_keys`; (2) lo porta a OFF e lo
RILEGGE, errore esplicito se non e' 0 (dentro una transazione SQLite aperta il PRAGMA e'
un no-op silenzioso); (3) SOLO se questo run ha applicato migration (revision del DB
letta prima e dopo `run_migrations()`, diversa) `PRAGMA foreign_key_check` deve tornare
vuoto; (4) ripristina lo stato letto in (1), senza forzare ON. Motivo: con FK accese il
DROP TABLE interno a una batch che ricrea una tabella padre esegue un DELETE implicito e
scatena gli `ON DELETE CASCADE` (0007: `chat_sessions` -> tutti i `chat_messages`).

Perche' (3) e' condizionato (debito 16): env.py gira a OGNI `alembic upgrade head`, anche
senza nulla da applicare (CMD del container `alembic upgrade head && uvicorn`, restore
ADR-0034). Un check incondizionato su tutto il DB farebbe fallire quei run per un
riferimento pendente PREESISTENTE, non creato da alcuna migration: container in loop con
`restart: unless-stopped`, 500 al restore. Nessuna migration applicata -> nessun check.
Quando invece il run applica migration il check guarda comunque TUTTO il DB, quindi un
pendente preesistente fa fallire anche quel run: e' voluto, la revision e' appena cambiata
e il DB va verificato. Il check gira dopo il commit degli step (su SQLite una transazione
per step; con una connessione esterna gia' in transazione decide il chiamante): il
fallimento non annulla le migration, e il run successivo, senza nulla da
applicare, non lo ripete. Il segnale arriva una volta sola, nel log del run che ha
migrato. Il messaggio d'errore riporta solo tabella, tabella padre e numero
di righe: mai rowid ne' valori delle righe (CLAUDE.md regola 7, niente dati nei messaggi).

Connessione esterna (ricetta standard Alembic): `config.attributes["connection"]`, usata
dai test per passare una connessione con le FK gia' accese. Se manca, ramo originale:
engine proprio `NullPool` sull'URL di `settings.db_url` (restore ADR-0034, CLI, avvio).
"""
import logging
from collections import Counter
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool
from sqlalchemy.engine import Connection

from app.config import settings
from app.db import Base
import app.models  # noqa: F401  (registra i modelli nella metadata)

config = context.config
config.set_main_option("sqlalchemy.url", settings.db_url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata
logger = logging.getLogger("alembic.env")


def run_migrations_offline() -> None:
    context.configure(
        url=settings.db_url,
        target_metadata=target_metadata,
        literal_binds=True,
        render_as_batch=True,  # SQLite: ALTER via batch
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def _pragma(connection: Connection, statement: str) -> list:
    """PRAGMA sul cursore DBAPI grezzo, non via `connection.exec_driver_sql`.

    In SQLAlchemy 2.0 ogni `execute` fa autobegin lato SQLAlchemy (pysqlite in modalita'
    legacy non emette BEGIN per un PRAGMA, quindi il PRAGMA avrebbe comunque effetto). Il
    rischio reale sarebbe un `execute` PRIMA di `context.configure()`: il `MigrationContext`
    fisserebbe `_in_external_transaction=True` (letto in `__init__`, dentro `configure()`) e
    tratterebbe la transazione come del chiamante, quindi le migration non verrebbero
    committate (nel ramo con engine proprio, il `with connectable.connect()` le annullerebbe
    alla chiusura). In `_run_migrations` `configure()` gira prima di ogni PRAGMA e lettura,
    quindi dopo di essa l'autobegin e' innocuo (vedi `_db_revision`). Il cursore grezzo
    evita comunque di toccare lo stato transazionale di SQLAlchemy e fa si' che il PRAGMA
    non sia mai dentro una transazione SQLite, in entrambi i rami."""
    cursor = connection.connection.cursor()
    try:
        cursor.execute(statement)
        return cursor.fetchall()
    finally:
        cursor.close()


def _foreign_keys(connection: Connection) -> int:
    return _pragma(connection, "PRAGMA foreign_keys")[0][0]


def _set_foreign_keys(connection: Connection, enabled: int) -> None:
    _pragma(connection, f"PRAGMA foreign_keys={'ON' if enabled else 'OFF'}")


def _restore_foreign_keys_after_error(connection: Connection, fk_before: int) -> None:
    """Ripristino (4) sul percorso d'errore: best-effort, mai un'eccezione propria che
    sostituirebbe quella originale della migration."""
    try:
        _set_foreign_keys(connection, fk_before)
        if _foreign_keys(connection) != fk_before:
            logger.warning(
                "PRAGMA foreign_keys non ripristinato a %s dopo l'errore: transazione "
                "SQLite ancora aperta sulla connessione",
                fk_before,
            )
    except Exception:  # best-effort: l'errore che conta e' quello in propagazione
        logger.warning("Ripristino di PRAGMA foreign_keys fallito dopo l'errore", exc_info=True)


def _db_revision() -> tuple:
    """Revision corrente del DB secondo il MigrationContext di questo run.

    Verificato sul sorgente di Alembic 1.14 (`runtime/migration.py`): `get_current_revision()`
    e' `get_current_heads()` piu' un controllo di unicita', e `get_current_heads()` a ogni
    chiamata rifa' `has_table(alembic_version)` e una SELECT di `version_num` sulla
    connessione, senza cache (tabella assente -> `()`). Si usa `get_current_heads()` invece di
    `get_current_revision()`: stesso valore sulla catena lineare del progetto, ma nessuna
    `CommandError` nuova qui se un DB avesse piu' righe in `alembic_version`. Ordinata perche'
    la SELECT non ha ORDER BY.

    Transazioni: la SELECT passa da `connection.execute` e fa autobegin lato SQLAlchemy, a
    differenza dei PRAGMA (cursore grezzo, vedi `_pragma`). Innocuo perche' gira DOPO
    `context.configure()`: il `MigrationContext` ha gia' fissato `_in_external_transaction`
    (letto in `__init__`), quindi l'autobegin non lo trasforma in "transazione del
    chiamante" (il rischio che ha portato i PRAGMA sul cursore grezzo). E' la stessa lettura che
    `MigrationContext.run_migrations()` fa per prima cosa, prima di aprire la transazione
    per-migration: su SQLite (`transactional_ddl = False`) `begin_transaction()` esterno e'
    un nullcontext e quello per-migration riusa la transazione gia' aperta
    (`_safe_begin_connection_transaction`) e la committa a fine step. Lato SQLite una SELECT
    non apre BEGIN (pysqlite legacy), quindi i PRAGMA successivi restano efficaci.

    Dopo una migration riuscita la connessione esterna del chiamante resta "in transazione"
    lato SQLAlchemy (un `conn.begin()` successivo del chiamante solleverebbe); oggi nessun
    chiamante lo fa."""
    return tuple(sorted(context.get_context().get_current_heads()))


def _dangling_summary(rows: list) -> str:
    """Riepilogo di `PRAGMA foreign_key_check` (righe `(tabella, rowid, padre, fkid)`)
    raggruppato per tabella e tabella padre, con il numero di righe pendenti. Rowid e
    valori NON entrano mai nel messaggio (CLAUDE.md regola 7): per il dettaglio si rilancia
    il PRAGMA sul file."""
    counts = Counter((row[0], row[2]) for row in rows)
    return "; ".join(
        f"{table} -> {parent}: {n} {'riga pendente' if n == 1 else 'righe pendenti'}"
        for (table, parent), n in sorted(counts.items())
    )


def _run_sqlite_migrations_fk_off(connection: Connection) -> None:
    """Passi (1)-(4) della docstring del modulo attorno a `begin_transaction()`."""
    fk_before = _foreign_keys(connection)  # (1)
    try:
        _set_foreign_keys(connection, 0)  # (2)
        if _foreign_keys(connection) != 0:
            raise RuntimeError(
                "alembic/env.py: PRAGMA foreign_keys=OFF non ha avuto effetto (la "
                "connessione ha una transazione SQLite aperta, dove il PRAGMA e' un no-op "
                "silenzioso). Migration NON avviata: con le foreign key accese una batch che "
                "ricrea una tabella padre attiverebbe gli ON DELETE CASCADE (ADR-0037 p.3). "
                "Passare una connessione senza transazione aperta."
            )
        revision_before = _db_revision()
        with context.begin_transaction():
            context.run_migrations()
        # (3) solo se questo run ha applicato migration: DB nuovo () -> head, oppure
        # 0006 -> 0007, oppure un downgrade. Nulla da applicare -> nessun check (debito 16).
        if _db_revision() != revision_before:
            dangling = _pragma(connection, "PRAGMA foreign_key_check")
            if dangling:
                raise RuntimeError(
                    "alembic/env.py: PRAGMA foreign_key_check non vuoto dopo le migration: "
                    f"{_dangling_summary(dangling)}. Dettaglio con PRAGMA foreign_key_check "
                    "sul file del DB."
                )
    except BaseException:
        _restore_foreign_keys_after_error(connection, fk_before)
        raise
    _set_foreign_keys(connection, fk_before)  # (4) lo stato del chiamante, non ON forzato
    if _foreign_keys(connection) != fk_before:
        # Solo con una connessione esterna gia' in transazione SQLAlchemy: Alembic non
        # committa la transazione del chiamante, la DML delle migration la tiene aperta
        # lato SQLite e il PRAGMA di ripristino e' un no-op. Meglio rumoroso che FK spente.
        raise RuntimeError(
            f"alembic/env.py: impossibile ripristinare PRAGMA foreign_keys={fk_before} "
            "dopo le migration: la connessione ha ancora una transazione SQLite aperta."
        )


def _run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=True,  # SQLite: ALTER via batch
    )
    if connection.dialect.name == "sqlite":
        _run_sqlite_migrations_fk_off(connection)
    else:
        with context.begin_transaction():
            context.run_migrations()


def run_migrations_online() -> None:
    connectable = config.attributes.get("connection", None)
    if connectable is None:
        connectable = engine_from_config(
            config.get_section(config.config_ini_section, {}),
            prefix="sqlalchemy.",
            poolclass=pool.NullPool,
        )
        with connectable.connect() as connection:
            _run_migrations(connection)
    else:
        _run_migrations(connectable)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

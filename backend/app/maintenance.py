"""Infrastruttura comune delle operazioni di scrittura e manutenzione sui dati (ADR-0038 p.5-8).

Pezzi, condivisi da import, `POST /transactions`, risoluzione delle categorie pending, turni di
chat AI, restore, azzeramento, cancellazione di un mese, merge ed eliminazione conti
(ADR-0038 p.6, ADR-0039):

- `writer(session)`: la SEZIONE DI SCRITTURA serializzata. Lock di processo con timeout, poi
  `BEGIN IMMEDIATE`, quindi letture decisionali e scritture sotto lo stesso lock, commit,
  replica, rilascio. E' l'unico modo di scrivere sul DB per gli endpoint non-GET che leggono
  per decidere (ADR-0038 p.6: tabella di tutti gli endpoint dentro/fuori);
- `exclusive()`: lo stesso lock e lo stesso 503, SENZA transazione sul DB. Per il restore, che
  sostituisce il file: una transazione aperta sul DB da sostituire non ha senso;
- `begin_write(session)`: riarma la serializzazione dopo un `rollback()` dentro la sezione;
- `pre_operation_backup`: backup locale preventivo, senza Drive ne' retention (p.5);
- `refresh_replica_best_effort`: rigenerazione della replica dopo il commit (p.7, ADR-0004).

Il lock e' tenuto SOLO da questo modulo: nessun altro modulo lo prende ne' lo importa (c'e' un
test che lo vieta). Ordine d'acquisizione fisso: prima il lock di processo, poi il lock di
scrittura di SQLite; nessun helper prende il lock; il parsing dei file e la chiamata al provider
AI stanno FUORI dalla sezione. Il processo e' uno solo (il `Dockerfile` non ha `--workers`).

`BEGIN IMMEDIATE` e' emesso solo qui, solo sulla sessione della sezione, con SQL esplicito. Nessun
evento di engine e nessun cambio di `isolation_level`: `alembic/env.py` dipende dal modo legacy di
pysqlite (nessun BEGIN prima di PRAGMA e SELECT), e `refresh_read_only_replica` fa il
`wal_checkpoint` fuori da una transazione.

Il lock si legge come attributo del modulo, `create_backup` e' importata per nome e
`db.refresh_read_only_replica` e' letta come attributo di `app.db`: i test sostituiscono il simbolo
qui, non nel modulo d'origine.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
from contextlib import contextmanager
from typing import Iterator

from fastapi import HTTPException
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from app import db
from app.backup import create_backup
from app.config import settings

logger = logging.getLogger(__name__)

# Serializza restore, scritture che leggono per decidere e operazioni distruttive (ADR-0038 p.6).
# Non rientrante: il corpo di una sezione non puo' aprirne un'altra.
lock = threading.Lock()

# Attesa massima del lock di processo. Una scrittura normale dura decine di millisecondi, un merge o
# un reset con backup preventivo qualche secondo: 30 s copre la coda di un'operazione lunga senza
# lasciare una richiesta appesa a tempo indeterminato. Oltre, 503 con messaggio fisso (il client
# riprova). Letta a chiamata, cosi' un test la accorcia senza `sleep`.
WRITER_LOCK_TIMEOUT_S = 30

# Attesa massima del lock di scrittura di SQLite (`PRAGMA busy_timeout`). Col lock di processo preso
# l'unico altro scrittore e' un processo esterno (il restore di un altro utente, uno script): 5 s
# sono il default di pysqlite, qui esplicitati per non dipendere dal default del driver. Oltre,
# 503 con lo stesso messaggio. Letta a chiamata.
WRITER_BUSY_TIMEOUT_MS = 5000

# Messaggio fisso del 503 (ADR-0038 p.6): niente testo di eccezione ne' path nella risposta.
_BUSY_DETAIL = "Operazione in corso: riprova fra qualche istante."

# Messaggio fisso (ADR-0038 p.5 e p.8): niente path ne' testo di eccezione nella risposta.
_PRE_BACKUP_FAILURE_DETAIL = "Backup preventivo non riuscito: operazione annullata."


def _busy() -> HTTPException:
    return HTTPException(status_code=503, detail=_BUSY_DETAIL)


def _acquire():
    """Prende il lock di processo con timeout; ritorna l'oggetto lock preso (da rilasciare)."""
    held = lock
    if not held.acquire(timeout=WRITER_LOCK_TIMEOUT_S):
        raise _busy()
    return held


def begin_write(session: Session) -> None:
    """Apre la transazione di scrittura (`BEGIN IMMEDIATE`) sulla connessione della sessione.

    Da chiamare di nuovo dopo ogni `session.rollback()` dentro la sezione: il rollback chiude la
    transazione e con lei il lock di scrittura. Non fa nulla se la connessione ha gia' una
    transazione aperta (un engine di test con `StaticPool` condivide una sola connessione, che puo'
    essere gia' in transazione: un secondo BEGIN darebbe "cannot start a transaction within a
    transaction"). Lock di SQLite occupato oltre `WRITER_BUSY_TIMEOUT_MS` -> 503."""
    conn = session.connection()
    if conn.connection.driver_connection.in_transaction:
        return
    conn.exec_driver_sql(f"PRAGMA busy_timeout = {int(WRITER_BUSY_TIMEOUT_MS)}")
    try:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
    except OperationalError as exc:
        if "locked" in str(exc).lower() or "busy" in str(exc).lower():
            logger.warning("BEGIN IMMEDIATE: lock di scrittura di SQLite occupato: %s", exc)
            raise _busy() from exc
        raise


def _release_read_connection(session: Session) -> None:
    """Restituisce al pool la connessione tenuta da sole letture prima della sezione.

    Se la sessione ha modifiche pendenti o la connessione e' gia' in una transazione di scrittura
    (pysqlite apre il BEGIN da solo al primo DML, non alla SELECT), non tocca nulla."""
    if not session.in_transaction() or session.new or session.dirty or session.deleted:
        return
    if session.connection().connection.driver_connection.in_transaction:
        return
    session.rollback()


def _close_transaction(session: Session) -> None:
    """Annulla una transazione rimasta aperta: la sezione non lascia mai un lock di SQLite."""
    try:
        if session.in_transaction():
            session.rollback()
    except Exception:  # noqa: BLE001 — non deve mascherare l'eccezione del corpo ne' trattenere il lock
        logger.exception("Rollback di chiusura della sezione di scrittura non riuscito")


@contextmanager
def writer(session: Session) -> Iterator[None]:
    """Sezione di scrittura serializzata (ADR-0038 p.6).

    Ordine: (1) lock di processo con timeout, altrimenti 503; (2) `BEGIN IMMEDIATE` sulla
    sessione, altrimenti 503; (3) il corpo: letture decisionali, scrittura, commit; la replica si
    rigenera dal chiamante, dentro il `with`; (4) in uscita, anche per eccezione, una transazione
    ancora aperta si annulla e il lock di processo si rilascia.

    Una lettura fatta dalla sessione PRIMA della sezione (es. `session.get`) tiene una connessione
    gia' estratta dal pool, aperta sul file di prima: se nel frattempo un restore (`exclusive`)
    ha sostituito il file, quella connessione scriverebbe sull'inode vecchio. Per questo, ottenuto
    il lock, la transazione di lettura si chiude (`rollback`) e la connessione torna al pool;
    `begin_write` ne prende una nuova dopo l'eventuale `dispose()` del restore. Non si fa se la
    sessione ha modifiche pendenti o gia' scritte nella transazione (DML su sqlite3): andrebbero
    perse."""
    held = _acquire()
    try:
        try:
            _release_read_connection(session)
            begin_write(session)
            yield
        finally:
            _close_transaction(session)
    finally:
        held.release()


@contextmanager
def exclusive() -> Iterator[None]:
    """Stesso lock e stesso 503 di `writer`, SENZA transazione sul DB (ADR-0038 p.6).

    Per il restore: sostituisce il file del DB, quindi non deve avere una transazione aperta su
    quello che sta per essere sostituito."""
    held = _acquire()
    try:
        yield
    finally:
        held.release()


def pre_operation_backup(session: Session) -> str:
    """Backup locale preventivo prima di un'operazione distruttiva (ADR-0038 p.5).

    Dump `.db` + export `.xlsx` in `settings.backup_dir`. NON carica su Drive, NON applica la
    retention, NON aggiorna `GET /backup/last`: quelle cose sono del backup manuale
    (`routers/backup.py:run_backup`). Ritorna il `timestamp` della coppia, lo stesso
    identificativo che restituisce `GET /backup`.

    Dentro la sezione di scrittura il backup legge lo stato PRECEDENTE alla transazione in corso:
    il dump e' una lettura su un'altra connessione, il lock di scrittura di SQLite in WAL non
    blocca i lettori.

    Qualunque eccezione -> `HTTPException(500)` con messaggio fisso: l'operazione non deve
    partire senza rete di sicurezza. Il dettaglio (path compresi) resta nel log (ADR-0036)."""
    try:
        result = create_backup(session.get_bind(), settings.db_path, settings.backup_dir)
    except Exception as exc:
        logger.exception("Backup preventivo fallito: operazione annullata")
        raise HTTPException(status_code=500, detail=_PRE_BACKUP_FAILURE_DETAIL) from exc
    return result.timestamp


def refresh_replica_best_effort() -> None:
    """Rigenera la replica read-only dopo il commit di un'operazione (ADR-0038 p.7).

    Best-effort (ADR-0004): un guasto di I/O finisce solo nel log, mai in una risposta ne' in
    un'eccezione, perche' il commit e' gia' avvenuto (ADR-0038 p.7). Chiama
    `db.refresh_read_only_replica()` come attributo del modulo, cosi' la fixture autouse di
    `conftest.py` la sostituisce.

    L'`except` include `SQLAlchemyError` oltre a `(OSError, sqlite3.Error)`: la funzione di `app.db`
    apre `engine.connect()` ed esegue il PRAGMA `wal_checkpoint` via SQLAlchemy, quindi un errore
    SQLite li' (database locked, disk I/O) emerge come `sqlalchemy.exc.OperationalError`
    (`DBAPIError`), che NON e' sottoclasse di `sqlite3.Error`. Senza, il chiamante riceverebbe un
    500 su un'operazione gia' committata. Volutamente non `Exception`: un bug di programmazione
    deve restare visibile."""
    try:
        db.refresh_read_only_replica()
    except (OSError, sqlite3.Error, SQLAlchemyError) as exc:
        logger.warning("Replica read-only non aggiornata (ADR-0004, non bloccante): %s", exc)

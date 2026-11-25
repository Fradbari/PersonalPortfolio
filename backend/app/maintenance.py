"""Infrastruttura comune delle operazioni di manutenzione sui dati (ADR-0038 p.5-8).

Tre pezzi, condivisi da restore, azzeramento, cancellazione di un mese, merge ed eliminazione
conti (ADR-0038, ADR-0039):

- `lock`: l'unico lock di manutenzione (ADR-0038 p.6, specializza ADR-0034 p.6);
- `pre_operation_backup`: backup locale preventivo, senza Drive ne' retention (p.5);
- `refresh_replica_best_effort`: rigenerazione della replica dopo il commit (p.7, ADR-0004).

I chiamanti accedono al lock come attributo del modulo (`maintenance.lock`), mai con
`from app.maintenance import lock`: cosi' un test puo' sostituirlo con uno spy.
`create_backup` e' importata per nome in questo modulo (e `db.refresh_read_only_replica`
e' letta come attributo di `app.db`) per lo stesso motivo: i test sostituiscono il simbolo
qui, non nel modulo d'origine.
"""
from __future__ import annotations

import logging
import sqlite3
import threading

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app import db
from app.backup import create_backup
from app.config import settings

logger = logging.getLogger(__name__)

# Serializza restore e operazioni distruttive sui dati (ADR-0038 p.6). Bloccante, come il lock
# del restore prima di questo modulo. Va tenuto per tutta l'operazione, backup preventivo
# compreso. Import e `POST /transactions` restano fuori (single-user, ADR-0038 p.6).
lock = threading.Lock()

# Messaggio fisso (ADR-0038 p.5 e p.8): niente path ne' testo di eccezione nella risposta.
_PRE_BACKUP_FAILURE_DETAIL = "Backup preventivo non riuscito: operazione annullata."


def pre_operation_backup(session: Session) -> str:
    """Backup locale preventivo prima di un'operazione distruttiva (ADR-0038 p.5).

    Dump `.db` + export `.xlsx` in `settings.backup_dir`. NON carica su Drive, NON applica la
    retention, NON aggiorna `GET /backup/last`: quelle cose sono del backup manuale
    (`routers/backup.py:run_backup`). Ritorna il `timestamp` della coppia, lo stesso
    identificativo che restituisce `GET /backup`.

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

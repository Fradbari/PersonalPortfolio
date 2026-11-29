"""Test di `app/maintenance.py` e della guardia sullo stesso secondo in `app/backup.py`
(data-ops T1, ADR-0038 p.5-8)."""
import logging
import os
import sqlite3
from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError as SQLAlchemyOperationalError
from sqlalchemy.orm import sessionmaker

from app import backup, db, maintenance
from app.backup import BACKUP_PREFIX, TIMESTAMP_FMT, create_backup
from app.config import settings
from app.models import Transaction
from app.routers import backup as backup_router
from conftest import FAKE_BACKUP_TIMESTAMP, run_alembic_upgrade

T = datetime(2026, 11, 25, 12, 0, 0)


class _Clock:
    """Sostituto di `datetime` in `app.backup`: `utcnow()` restituisce in ordine i valori dati
    (e fallisce, non cicla, se se ne chiedono di piu')."""

    def __init__(self, *times):
        self._times = iter(times)

    def utcnow(self):
        return next(self._times)


def _ts(moment: datetime) -> str:
    return moment.strftime(TIMESTAMP_FMT)


def _pair(dest_dir, ts):
    return (
        os.path.join(dest_dir, f"{BACKUP_PREFIX}{ts}.db"),
        os.path.join(dest_dir, f"{BACKUP_PREFIX}{ts}.xlsx"),
    )


@pytest.fixture
def live(tmp_path, monkeypatch):
    """DB file su `tmp_path` con una transazione, `settings.db_path`/`backup_dir` puntati a
    `tmp_path` (patch sull'istanza, ripristinata da monkeypatch). Ritorna (session, backup_dir)."""
    db_path = str(tmp_path / "live.db")
    backup_dir = str(tmp_path / "backups")
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False}, future=True)
    db.Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, future=True)
    session = Session()
    session.add(
        Transaction(
            date=datetime(2026, 1, 5), amount=10.0, currency="EUR", type="expense",
            category_raw="Test", account="principale", source="my_finance", hash_dedup="h1",
        )
    )
    session.commit()
    monkeypatch.setattr(settings, "db_path", db_path)
    monkeypatch.setattr(settings, "backup_dir", backup_dir)
    try:
        yield session, backup_dir
    finally:
        session.close()
        engine.dispose()


# --- lock ------------------------------------------------------------------------------------


def test_lock_is_a_single_non_reentrant_lock():
    assert maintenance.lock.acquire(blocking=False) is True
    try:
        assert maintenance.lock.acquire(blocking=False) is False
    finally:
        maintenance.lock.release()


def test_router_no_longer_owns_a_restore_lock():
    assert not hasattr(backup_router, "_restore_lock")


# --- backup preventivo -----------------------------------------------------------------------


def test_pre_operation_backup_writes_real_pair_and_returns_timestamp(live):
    session, backup_dir = live

    ts = maintenance.pre_operation_backup(session)

    db_path, xlsx_path = _pair(backup_dir, ts)
    assert os.path.exists(db_path)
    assert os.path.exists(xlsx_path)
    # Il backup e' un DB SQLite leggibile con la transazione dentro.
    conn = sqlite3.connect(db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 1
    finally:
        conn.close()


def test_pre_operation_backup_skips_retention_and_last_backup_state(live, monkeypatch):
    session, backup_dir = live
    monkeypatch.setattr(settings, "backup_retention", 1)
    os.makedirs(backup_dir)
    old = ["20250101_000000", "20250102_000000", "20250103_000000"]
    for ts in old:
        for path in _pair(backup_dir, ts):
            with open(path, "w") as fh:
                fh.write("x")
    last_before = backup_router._last_backup

    maintenance.pre_operation_backup(session)

    # Nessuna retention: le tre coppie vecchie sono ancora tutte li' (piu' quella nuova).
    for ts in old:
        for path in _pair(backup_dir, ts):
            assert os.path.exists(path)
    # Nessun aggiornamento di `GET /backup/last`.
    assert backup_router._last_backup is last_before


def test_pre_operation_backup_failure_is_500_with_fixed_message_and_no_path(live, monkeypatch, caplog):
    session, _backup_dir = live
    secret_path = "/srv/segreto/portfolio.db"

    def _boom(*_args, **_kwargs):
        raise OSError(f"disco pieno su {secret_path}")

    monkeypatch.setattr(maintenance, "create_backup", _boom)

    with caplog.at_level(logging.ERROR, logger="app.maintenance"):
        with pytest.raises(HTTPException) as excinfo:
            maintenance.pre_operation_backup(session)

    assert excinfo.value.status_code == 500
    assert excinfo.value.detail == "Backup preventivo non riuscito: operazione annullata."
    assert secret_path not in excinfo.value.detail
    # Il path resta nel log (perimetro ADR-0036), non nella risposta.
    assert secret_path in caplog.text


def test_pre_operation_backup_uses_session_bind_and_settings(monkeypatch, fake_backup):
    engine = create_engine("sqlite://", future=True)
    monkeypatch.setattr(settings, "db_path", "/qualunque/live.db")
    monkeypatch.setattr(settings, "backup_dir", "/qualunque/backups")
    with sessionmaker(bind=engine, future=True)() as session:
        ts = maintenance.pre_operation_backup(session)

    assert ts == FAKE_BACKUP_TIMESTAMP
    assert fake_backup.calls == [(engine, "/qualunque/live.db", "/qualunque/backups")]


# --- guardia sullo stesso secondo ------------------------------------------------------------


def test_same_second_guard_waits_for_next_second_and_leaves_existing_pair_intact(live, monkeypatch):
    session, backup_dir = live
    os.makedirs(backup_dir)
    existing_db, existing_xlsx = _pair(backup_dir, _ts(T))
    for path, payload in ((existing_db, b"coppia gia' presente (db)"), (existing_xlsx, b"coppia gia' presente (xlsx)")):
        with open(path, "wb") as fh:
            fh.write(payload)
    before = {p: (os.stat(p).st_size, os.stat(p).st_mtime_ns) for p in (existing_db, existing_xlsx)}

    sleeps = []
    monkeypatch.setattr(backup, "datetime", _Clock(T, T, T + timedelta(seconds=1)))
    monkeypatch.setattr(backup.time, "sleep", sleeps.append)  # solo `sleep`, non tutto `backup.time`

    ts = maintenance.pre_operation_backup(session)

    assert ts == _ts(T + timedelta(seconds=1))
    # Due collisioni, due attese da un secondo; nessuna attesa dopo il tentativo riuscito.
    assert sleeps == [1, 1]
    # La coppia T non e' stata toccata: stessa dimensione e stesso mtime.
    for path, stat in before.items():
        assert (os.stat(path).st_size, os.stat(path).st_mtime_ns) == stat
    new_db, new_xlsx = _pair(backup_dir, ts)
    assert os.path.exists(new_db)
    assert os.path.exists(new_xlsx)


def test_same_second_guard_does_not_wait_when_timestamp_is_free(tmp_path, monkeypatch):
    sleeps = []
    monkeypatch.setattr(backup, "datetime", _Clock(T))
    monkeypatch.setattr(backup.time, "sleep", sleeps.append)

    db_path, xlsx_path, ts = backup._timestamped_paths(str(tmp_path))

    assert ts == _ts(T)
    assert (db_path, xlsx_path) == _pair(str(tmp_path), ts)
    assert sleeps == []


def test_same_second_guard_treats_a_lone_file_as_taken(tmp_path, monkeypatch):
    """Anche un solo file orfano (backup precedente interrotto dopo il dump) non si sovrascrive."""
    orphan_db, _orphan_xlsx = _pair(str(tmp_path), _ts(T))
    with open(orphan_db, "wb") as fh:
        fh.write(b"orfano")
    sleeps = []
    monkeypatch.setattr(backup, "datetime", _Clock(T, T + timedelta(seconds=1)))
    monkeypatch.setattr(backup.time, "sleep", sleeps.append)

    _db_path, _xlsx_path, ts = backup._timestamped_paths(str(tmp_path))

    assert ts == _ts(T + timedelta(seconds=1))
    assert sleeps == [1]
    with open(orphan_db, "rb") as fh:
        assert fh.read() == b"orfano"


def test_same_second_guard_gives_up_after_three_attempts(live, monkeypatch):
    session, backup_dir = live
    os.makedirs(backup_dir)
    existing = _pair(backup_dir, _ts(T))
    for path in existing:
        with open(path, "wb") as fh:
            fh.write(b"x")
    sleeps = []
    monkeypatch.setattr(backup, "datetime", _Clock(T, T, T))
    monkeypatch.setattr(backup.time, "sleep", sleeps.append)

    with pytest.raises(RuntimeError):
        backup._timestamped_paths(backup_dir)
    assert sleeps == [1, 1]

    # Via backup preventivo: 500 con messaggio fisso, coppia esistente intatta.
    monkeypatch.setattr(backup, "datetime", _Clock(T, T, T))
    with pytest.raises(HTTPException) as excinfo:
        maintenance.pre_operation_backup(session)
    assert excinfo.value.status_code == 500
    assert excinfo.value.detail == "Backup preventivo non riuscito: operazione annullata."
    for path in existing:
        with open(path, "rb") as fh:
            assert fh.read() == b"x"


# --- replica ---------------------------------------------------------------------------------


def test_refresh_replica_best_effort_calls_function_of_app_db(monkeypatch):
    calls = []
    monkeypatch.setattr(db, "refresh_read_only_replica", lambda: calls.append("refresh"))

    maintenance.refresh_replica_best_effort()

    assert calls == ["refresh"]


@pytest.mark.parametrize(
    "error",
    [
        OSError("replica non scrivibile"),
        sqlite3.OperationalError("database is locked"),
        # L'errore che `db.refresh_read_only_replica()` solleva davvero sul PRAGMA wal_checkpoint
        # (via `engine.connect()` / `exec_driver_sql`): SQLAlchemy avvolge l'errore SQLite in
        # `DBAPIError`, che NON e' sottoclasse di `sqlite3.Error` (fix review T1).
        SQLAlchemyOperationalError("PRAGMA wal_checkpoint(TRUNCATE);", {}, sqlite3.OperationalError("database is locked")),
    ],
    ids=["oserror", "sqlite3-error", "sqlalchemy-operational-error"],
)
def test_refresh_replica_best_effort_swallows_io_errors_and_warns(monkeypatch, caplog, error):
    def _boom():
        raise error

    monkeypatch.setattr(db, "refresh_read_only_replica", _boom)

    with caplog.at_level(logging.WARNING, logger="app.maintenance"):
        maintenance.refresh_replica_best_effort()  # nessuna eccezione

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and r.name == "app.maintenance"]
    assert len(warnings) == 1
    assert "Replica read-only non aggiornata" in warnings[0].getMessage()
    assert str(error) in warnings[0].getMessage()


def test_conftest_autouse_makes_replica_refresh_a_noop():
    """Senza patch esplicite la funzione di `app.db` e' gia' un no-op: non copia mai il DB reale.

    Discrimina (R-01): `app.routers.backup` la importa PER NOME, quindi il suo riferimento e'
    la funzione originale e non cambia con l'autouse; quella di `app.db` deve essere un'altra."""
    original = backup_router.refresh_read_only_replica
    assert original.__module__ == "app.db"
    assert original.__name__ == "refresh_read_only_replica"
    assert db.refresh_read_only_replica is not original
    assert db.refresh_read_only_replica() is None
    maintenance.refresh_replica_best_effort()  # nessuna eccezione, nessun I/O


# --- restore usa il lock di manutenzione -----------------------------------------------------


class _SpyLock:
    def __init__(self):
        self.events = []

    # `maintenance.exclusive()` prende il lock con `acquire(timeout=...)` e lo rilascia con
    # `release()` (adattato in T4b, ADR-0038 p.6): gli eventi restano "enter"/"exit".
    def acquire(self, blocking=True, timeout=-1):
        self.events.append("enter")
        return True

    def release(self):
        self.events.append("exit")


def test_restore_takes_the_maintenance_lock(tmp_path, monkeypatch):
    db_path = tmp_path / "live.db"
    backup_dir = tmp_path / "backups"
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False}, future=True)
    with engine.connect() as connection:
        run_alembic_upgrade(connection)  # a head: il restore -> upgrade e' un no-op
    monkeypatch.setattr(backup_router, "engine", engine)
    monkeypatch.setattr(settings, "db_path", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(backup_dir))
    monkeypatch.setattr(backup_router, "refresh_read_only_replica", lambda: None)

    result = create_backup(engine, str(db_path), str(backup_dir))
    spy = _SpyLock()
    monkeypatch.setattr(maintenance, "lock", spy)

    app = FastAPI()
    app.include_router(backup_router.router)
    resp = TestClient(app).post(
        "/backup/restore", json={"filename": os.path.basename(result.db_path), "confirm": True}
    )

    assert resp.status_code == 200
    assert spy.events == ["enter", "exit"]
    engine.dispose()

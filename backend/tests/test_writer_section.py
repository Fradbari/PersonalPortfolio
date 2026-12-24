"""T4b (data-ops, ADR-0038 p.6, ADR-0039 p.2): sezione di scrittura serializzata.

`maintenance.writer(session)` e `maintenance.exclusive()` sono l'unico punto d'ingresso del lock di
manutenzione. Qui si prova: il meccanismo (lock Python con timeout, poi `BEGIN IMMEDIATE`, rilascio in
ogni uscita), il suo perimetro (solo dentro la sezione, nessun evento di engine), il 503, la
classificazione di tutte le route non-GET, il `Dockerfile` a un solo processo e l'interleaving
import/merge che ha motivato tutto (review congiunta T3+T4, M1).

Nessuna `sleep`: l'attesa del lock e' un `acquire(timeout=...)` della libreria, i punti di sincronia
dell'interleaving sono `threading.Event`.
"""
from __future__ import annotations

import inspect
import re
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 — registra i modelli in Base.metadata
from app import db, maintenance
from app.db import Base, get_session
from app.models import Account, AccountAlias, Category, Transaction
from app.routers import accounts as accounts_router
from app.routers import imports as imports_router
from app.routers import transactions as transactions_router
from conftest import BACKEND_DIR

BUSY_DETAIL = "Operazione in corso: riprova fra qualche istante."
XLSX_UPLOAD = (
    "export.xlsx",
    b"contenuto-irrilevante-i-parser-sono-sostituiti",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
)


# --------------------------------------------------------------------------------------
# Infrastruttura
# --------------------------------------------------------------------------------------


@pytest.fixture
def wal(tmp_path):
    """DB su file in WAL (come produzione), schema da `create_all`, pool di default: ogni
    sessione ha la sua connessione sqlite3, quindi le altre vedono davvero il lock di scrittura."""
    path = str(tmp_path / "writer.db")
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False}, future=True)

    @event.listens_for(engine, "connect")
    def _wal(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.close()

    Base.metadata.create_all(engine)
    try:
        # Stessa configurazione di `app.db.SessionLocal`: autoflush spento, oggetti non scaduti al commit.
        session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
        yield SimpleNamespace(engine=engine, path=path, Session=session_factory)
    finally:
        engine.dispose()


def write_lock_is_held(path: str) -> bool:
    """True se un'altra connessione non riesce a prendere il lock di scrittura di SQLite."""
    other = sqlite3.connect(path, timeout=0)
    try:
        other.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError:
        return True
    else:
        other.execute("ROLLBACK")
        return False
    finally:
        other.close()


def record_statements(engine) -> list[str]:
    statements: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _record(_conn, _cursor, statement, _params, _context, _executemany):
        statements.append(statement)

    return statements


def begin_immediates(statements: list[str]) -> int:
    return sum(1 for s in statements if s.strip().upper() == "BEGIN IMMEDIATE")


def make_transaction(hash_dedup: str, account: str = "principale") -> Transaction:
    return Transaction(
        date=datetime(2026, 1, 5), amount=10.0, currency="EUR", type="expense",
        category_raw="Test", account=account, source="my_finance", hash_dedup=hash_dedup,
    )


# --------------------------------------------------------------------------------------
# Interfaccia e costanti
# --------------------------------------------------------------------------------------


def test_maintenance_exposes_the_writer_api_and_constants():
    assert callable(maintenance.writer)
    assert callable(maintenance.exclusive)
    assert callable(maintenance.begin_write)
    assert maintenance.WRITER_LOCK_TIMEOUT_S == 30
    assert maintenance.WRITER_BUSY_TIMEOUT_MS == 5000


# --------------------------------------------------------------------------------------
# Meccanismo
# --------------------------------------------------------------------------------------


def test_writer_holds_both_locks_for_the_whole_section_and_releases_them(wal):
    with wal.Session() as session:
        with maintenance.writer(session):
            assert maintenance.lock.locked()
            assert write_lock_is_held(wal.path)
        assert not maintenance.lock.locked()
        assert not write_lock_is_held(wal.path)


def test_writer_releases_everything_when_the_body_raises(wal):
    with wal.Session() as session:
        with pytest.raises(RuntimeError):
            with maintenance.writer(session):
                session.add(make_transaction("h-eccezione"))
                session.flush()
                raise RuntimeError("errore nel corpo")
        assert not maintenance.lock.locked()
        assert not write_lock_is_held(wal.path)
        assert session.scalar(select(Transaction.id).where(Transaction.hash_dedup == "h-eccezione")) is None


def test_writer_releases_everything_when_the_body_raises_http_exception(wal):
    with wal.Session() as session:
        with pytest.raises(HTTPException):
            with maintenance.writer(session):
                session.add(make_transaction("h-http"))
                session.flush()
                raise HTTPException(status_code=409, detail="x")
        assert not maintenance.lock.locked()
        assert not write_lock_is_held(wal.path)


def test_writer_discards_an_uncommitted_transaction_on_normal_exit(wal):
    """Il corpo dimentica il commit: all'uscita la transazione si annulla, non resta aperta."""
    with wal.Session() as session:
        with maintenance.writer(session):
            session.add(make_transaction("h-senza-commit"))
            session.flush()
        assert not write_lock_is_held(wal.path)
    with wal.Session() as session:
        assert session.scalar(select(Transaction.id).where(Transaction.hash_dedup == "h-senza-commit")) is None


def test_begin_write_rearms_after_a_rollback_inside_the_section(wal):
    with wal.Session() as session:
        with maintenance.writer(session):
            session.add(make_transaction("h-1"))
            session.flush()
            session.rollback()
            assert not write_lock_is_held(wal.path)  # dopo il rollback la serializzazione e' caduta
            maintenance.begin_write(session)
            assert write_lock_is_held(wal.path)  # ...e begin_write la ripristina
            session.add(make_transaction("h-2"))
            session.commit()
        assert not write_lock_is_held(wal.path)
    with wal.Session() as session:
        assert set(session.scalars(select(Transaction.hash_dedup))) == {"h-2"}


def test_begin_write_is_a_noop_when_the_connection_is_already_in_a_transaction(wal):
    with wal.Session() as session:
        session.add(make_transaction("h-aperta"))
        session.flush()  # pysqlite apre da solo la transazione sul primo DML
        statements = record_statements(wal.engine)
        maintenance.begin_write(session)  # niente "cannot start a transaction within a transaction"
        assert begin_immediates(statements) == 0
        session.rollback()


def test_writer_does_not_keep_a_connection_taken_by_a_read_before_the_section(wal):
    """Review P3 (Important): una lettura prima della sezione (`session.get`) tiene una connessione
    gia' estratta. Se un restore sostituisce il file e fa `engine.dispose()` (che non chiude le
    connessioni estratte), la scrittura finirebbe sul file vecchio. La sezione la restituisce e ne
    prende una nuova."""
    with wal.Session() as session:
        session.scalars(select(Transaction.id)).all()  # lettura prima della sezione
        before = session.connection().connection.driver_connection
        wal.engine.dispose()  # come restore_from_backup
        with maintenance.writer(session):
            inside = session.connection().connection.driver_connection
            assert inside is not before
            session.add(make_transaction("h-dopo-restore"))
            session.commit()
    check = sqlite3.connect(wal.path)
    try:
        assert check.execute("SELECT COUNT(*) FROM transactions WHERE hash_dedup = 'h-dopo-restore'").fetchone()[0] == 1
    finally:
        check.close()


def test_writer_keeps_a_write_already_flushed_by_the_session(wal):
    """Il rilascio della connessione di lettura non deve buttare un DML gia' fatto nella transazione."""
    with wal.Session() as session:
        session.add(make_transaction("h-gia-scritta"))
        session.flush()  # DML: pysqlite ha gia' aperto la transazione
        with maintenance.writer(session):
            session.commit()
    with wal.Session() as session:
        assert session.scalar(select(Transaction.id).where(Transaction.hash_dedup == "h-gia-scritta")) is not None


def test_exclusive_holds_the_lock_but_no_db_transaction(wal):
    with maintenance.exclusive():
        assert maintenance.lock.locked()
        assert not write_lock_is_held(wal.path)  # il restore sostituisce il file: nessun lock sul DB
    assert not maintenance.lock.locked()


def test_exclusive_releases_the_lock_when_the_body_raises():
    with pytest.raises(RuntimeError):
        with maintenance.exclusive():
            raise RuntimeError("restore fallito")
    assert not maintenance.lock.locked()


# --------------------------------------------------------------------------------------
# Perimetro: BEGIN IMMEDIATE solo dentro la sezione, nessun evento di engine
# --------------------------------------------------------------------------------------


def test_begin_immediate_is_emitted_only_inside_the_section(wal):
    statements = record_statements(wal.engine)
    with wal.Session() as session:  # sessione "normale": letture e una scrittura con commit
        session.scalars(select(Account)).all()
        session.add(Account(name="fuori"))
        session.commit()
    assert begin_immediates(statements) == 0

    with wal.Session() as session:
        with maintenance.writer(session):
            session.add(Account(name="dentro"))
            session.commit()
    assert begin_immediates(statements) == 1


def test_connections_keep_pysqlite_legacy_mode_inside_and_outside(wal):
    """`alembic/env.py` dipende dal modo legacy (nessun BEGIN prima di PRAGMA e SELECT): la
    sezione non cambia `isolation_level` e non installa nessun evento sull'engine."""
    assert len(db.engine.dispatch.begin) == 0
    assert len(wal.engine.dispatch.begin) == 0
    with wal.Session() as session:
        raw = session.connection().connection.driver_connection
        assert raw.isolation_level == ""
        assert raw.in_transaction is False  # un SELECT non apre nessuna transazione
        with maintenance.writer(session):
            assert raw.isolation_level == ""
            assert raw.in_transaction is True
        assert raw.in_transaction is False
    assert len(wal.engine.dispatch.begin) == 0


def test_same_mechanism_on_the_in_memory_static_pool_engine():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
    )
    Base.metadata.create_all(engine)
    statements = record_statements(engine)
    Session = sessionmaker(bind=engine, future=True)
    try:
        with Session() as session:
            with maintenance.writer(session):
                session.add(Account(name="memoria"))
                session.commit()
        assert begin_immediates(statements) == 1
        assert not maintenance.lock.locked()
        with Session() as session:
            assert session.scalar(select(Account.name)) == "memoria"
    finally:
        engine.dispose()


def test_pre_backup_inside_the_section_sees_the_previous_state_on_wal(wal, monkeypatch, tmp_path):
    from app.config import settings

    with wal.Session() as session:
        session.add(make_transaction("h-prima"))
        session.commit()
    backup_dir = str(tmp_path / "backups")
    monkeypatch.setattr(settings, "db_path", wal.path)
    monkeypatch.setattr(settings, "backup_dir", backup_dir)

    with wal.Session() as session:
        with maintenance.writer(session):
            session.add(make_transaction("h-dopo"))
            session.flush()  # scrittura in corso, non committata
            timestamp = maintenance.pre_operation_backup(session)
            session.commit()

    backup_path = Path(backup_dir) / f"portfolio_backup_{timestamp}.db"
    assert backup_path.exists()
    conn = sqlite3.connect(str(backup_path))
    try:
        hashes = {row[0] for row in conn.execute("SELECT hash_dedup FROM transactions")}
    finally:
        conn.close()
    assert hashes == {"h-prima"}  # lo stato precedente, senza la riga della sezione


# --------------------------------------------------------------------------------------
# 503: lock Python e lock di SQLite
# --------------------------------------------------------------------------------------


def test_writer_answers_503_when_the_python_lock_stays_busy(wal, monkeypatch):
    monkeypatch.setattr(maintenance, "WRITER_LOCK_TIMEOUT_S", 0.05)
    assert maintenance.lock.acquire(blocking=False)  # tenuto dal test, come un'altra richiesta
    try:
        with wal.Session() as session:
            with pytest.raises(HTTPException) as excinfo:
                with maintenance.writer(session):
                    pytest.fail("la sezione non deve partire")
        assert excinfo.value.status_code == 503
        assert excinfo.value.detail == BUSY_DETAIL
        assert not write_lock_is_held(wal.path)  # a 503 non si e' toccato il DB
    finally:
        maintenance.lock.release()
    assert not maintenance.lock.locked()


def test_exclusive_answers_503_when_the_python_lock_stays_busy(monkeypatch):
    monkeypatch.setattr(maintenance, "WRITER_LOCK_TIMEOUT_S", 0.05)
    assert maintenance.lock.acquire(blocking=False)
    try:
        with pytest.raises(HTTPException) as excinfo:
            with maintenance.exclusive():
                pytest.fail("la sezione non deve partire")
        assert excinfo.value.status_code == 503
        assert excinfo.value.detail == BUSY_DETAIL
    finally:
        maintenance.lock.release()


def test_writer_answers_503_when_sqlite_is_locked_by_another_connection(wal, monkeypatch):
    monkeypatch.setattr(maintenance, "WRITER_BUSY_TIMEOUT_MS", 1)
    other = sqlite3.connect(wal.path, timeout=0)
    other.execute("BEGIN IMMEDIATE")  # un altro processo tiene il lock di scrittura
    try:
        with wal.Session() as session:
            with pytest.raises(HTTPException) as excinfo:
                with maintenance.writer(session):
                    pytest.fail("la sezione non deve partire")
        assert excinfo.value.status_code == 503
        assert excinfo.value.detail == BUSY_DETAIL
        assert "locked" not in str(excinfo.value.detail)
        assert not maintenance.lock.locked()  # il lock Python torna libero anche in questo caso
    finally:
        other.execute("ROLLBACK")
        other.close()
    with wal.Session() as session:  # liberato l'altro, la sezione riparte
        with maintenance.writer(session):
            pass


# --------------------------------------------------------------------------------------
# Unico punto d'ingresso e classificazione delle route non-GET (ADR-0038 p.6)
# --------------------------------------------------------------------------------------

INSIDE_WRITER = {
    ("POST", "/import/my-finance"),
    ("POST", "/import/historical/commit"),
    ("POST", "/transactions"),
    ("POST", "/categories/pending/{pending_id}/resolve"),
    ("POST", "/accounts/{account_id}/merge"),
    ("DELETE", "/accounts/{account_id}"),
    ("POST", "/ai/query"),
    # T5, T6: oggi non registrate; quando nascono restano classificate qui.
    ("POST", "/data/reset"),
    ("DELETE", "/data/months/{ym}"),
    # finanza-obiettivi T7: scritture degli obiettivi di risparmio.
    ("POST", "/finance/goals"),
    ("PATCH", "/finance/goals/{goal_id}"),
    ("DELETE", "/finance/goals/{goal_id}"),
}
INSIDE_EXCLUSIVE = {("POST", "/backup/restore")}
OUTSIDE = {
    ("POST", "/import/historical/dry-run"),
    # ux-import-dashboard T2 (ADR-0042): legge il DB vivo in sola lettura, non scrive: niente sezione scrittore.
    ("POST", "/import/my-finance/dry-run"),
    ("PUT", "/transactions/{transaction_id}"),
    ("DELETE", "/transactions/{transaction_id}"),
    ("PATCH", "/accounts/{account_id}"),
    ("PUT", "/settings"),
    ("DELETE", "/ai/sessions/{session_id}"),
    ("DELETE", "/ai/sessions"),
    ("POST", "/backup"),
    ("POST", "/backup/gdrive-test"),
    # T8f (ADR-0040 p.13): sonda i modelli di Google e scrive SOLO il piccolo file delle verifiche
    # accanto al DB (scrittura atomica): non tocca il DB, quindi fuori dalla sezione scrittore.
    ("POST", "/ai/models/verify"),
    # finanza-obiettivi T8: commento AI, sola lettura (payload in memoria, nessuna persistenza).
    ("POST", "/finance/advice"),
}


def _non_get_routes() -> dict[tuple[str, str], APIRoute]:
    from app.main import app as main_app

    found: dict[tuple[str, str], APIRoute] = {}
    for route in main_app.routes:
        if isinstance(route, APIRoute):
            for method in route.methods - {"GET", "HEAD", "OPTIONS"}:
                found[(method, route.path)] = route
    return found


def test_every_non_get_route_is_classified_inside_or_outside_the_section():
    registered = _non_get_routes()
    classified = INSIDE_WRITER | INSIDE_EXCLUSIVE | OUTSIDE
    unclassified = sorted(set(registered) - classified)
    assert not unclassified, f"route non-GET non classificate in ADR-0038 p.6: {unclassified}"
    assert not (INSIDE_WRITER & INSIDE_EXCLUSIVE) and not (INSIDE_WRITER & OUTSIDE) and not (INSIDE_EXCLUSIVE & OUTSIDE)


def test_classification_matches_what_each_endpoint_really_does():
    for key, route in _non_get_routes().items():
        source = inspect.getsource(route.endpoint)
        uses_writer = "maintenance.writer(" in source
        uses_exclusive = "maintenance.exclusive(" in source
        if key in INSIDE_WRITER:
            assert uses_writer and not uses_exclusive, key
        elif key in INSIDE_EXCLUSIVE:
            assert uses_exclusive and not uses_writer, key
        else:
            assert not uses_writer and not uses_exclusive, key


def test_only_maintenance_module_touches_the_lock():
    """`git grep -n "maintenance\\.lock" -- backend/app` -> solo maintenance.py (ADR-0038 p.6)."""
    offenders = []
    for path in (BACKEND_DIR / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if path.name != "maintenance.py" and (
            "maintenance.lock" in text or re.search(r"from app\.maintenance import [^\n]*\block\b", text)
        ):
            offenders.append(str(path.relative_to(BACKEND_DIR)))
    assert offenders == []


def test_dockerfile_runs_a_single_process():
    """Il lock Python non protegge fra processi (ADR-0038 p.6, R-24): niente `--workers`."""
    dockerfile = (BACKEND_DIR / "Dockerfile").read_text(encoding="utf-8")
    assert "uvicorn" in dockerfile
    assert "--workers" not in dockerfile
    assert "gunicorn" not in dockerfile


# --------------------------------------------------------------------------------------
# Interleaving import / merge (review congiunta T3+T4, M1)
# --------------------------------------------------------------------------------------


class ContendedLock:
    """Lock vero con un segnale: `settled` scatta appena un secondo richiedente trova il lock
    occupato. Espone sia `acquire/release` (la sezione) sia `with` (il codice pre-sezione)."""

    def __init__(self, settled: threading.Event) -> None:
        self._lock = threading.Lock()
        self._settled = settled

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if self._lock.acquire(blocking=False):
            return True
        self._settled.set()
        return self._lock.acquire(blocking, timeout)

    def release(self) -> None:
        self._lock.release()

    def locked(self) -> bool:
        return self._lock.locked()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc_info) -> None:
        self.release()


@pytest.mark.parametrize("importer", ["my_finance", "master_sheet"])
def test_merge_cannot_slip_between_the_import_reads_and_its_writes(
    wal, fake_backup, fake_master_workbook, monkeypatch, importer
):
    """L'import legge nome e famiglia di hash, il merge si completa, l'import scrive: senza
    sezione nascono un conto e un alias con lo stesso nome. Con la sezione il merge aspetta
    l'import (o viceversa) e lo stato finale e' coerente. Deterministico, senza `sleep`."""
    with wal.Session() as session:
        session.add_all([Category(name="Alimentari"), Account(name="Finance"), Account(name="principale")])
        session.add(make_transaction("h-esistente", account="principale"))
        session.commit()
        finance_id, principale_id = (
            session.scalar(select(Account.id).where(Account.name == name)) for name in ("Finance", "principale")
        )

    rows = [
        {
            "date": datetime(2026, 2, 1 + i), "amount": 20.0 + i, "currency": "EUR", "type": "expense",
            "category_raw": "Alimentari", "account_raw": "principale", "comment": None, "tag": None,
        }
        for i in range(3)
    ]
    monkeypatch.setattr(imports_router, "parse_my_finance_xlsx", lambda _f: (list(rows), 0))
    monkeypatch.setattr(imports_router, "validate_my_finance_xlsx", lambda _f: [])  # parser finto: i byte non sono un xlsx
    # EXEC 1 (ADR-0043): la fixture `fake_master_workbook` serve perche' il commit storico ora legge i fogli-anno
    # (multi-foglio) e i byte caricati non sono un .xlsx: il workbook finto espone il solo foglio `2026`.
    monkeypatch.setattr(
        imports_router,
        "parse_master_sheet_xlsx",
        lambda _f, **_kw: {
            "rows": [{k: v for k, v in r.items() if k != "tag"} for r in rows],
            "skipped": [],
            "monthly_reference": [],
        },
    )
    monkeypatch.setattr(imports_router, "get_effective", lambda key, session=None: (2026, "env"))

    settled = threading.Event()  # "il merge e' finito" oppure "il merge ha trovato il lock occupato"
    read_done = threading.Event()
    proceed = threading.Event()
    monkeypatch.setattr(maintenance, "lock", ContendedLock(settled))

    real_prepare = imports_router._prepare_dedup

    def prepare_then_pause(session, import_rows):
        result = real_prepare(session, import_rows)  # le letture dell'import sono fatte...
        read_done.set()
        assert proceed.wait(30)  # ...e l'import aspetta, finche' il test non lo rilascia
        return result

    monkeypatch.setattr(imports_router, "_prepare_dedup", prepare_then_pause)

    def build_client() -> TestClient:
        def override_get_session():
            session = wal.Session()
            try:
                yield session
            finally:
                session.close()

        app = FastAPI()
        app.include_router(imports_router.router)
        app.include_router(accounts_router.router)
        app.dependency_overrides[get_session] = override_get_session
        return TestClient(app)

    results: dict[str, object] = {}

    def do_import() -> None:
        path = "/import/my-finance" if importer == "my_finance" else "/import/historical/commit"
        results["import"] = build_client().post(path, files={"file": XLSX_UPLOAD})

    def do_merge() -> None:
        try:
            results["merge"] = build_client().post(
                f"/accounts/{principale_id}/merge", json={"target_id": finance_id, "confirm": True}
            )
        finally:
            settled.set()

    import_thread = threading.Thread(target=do_import)
    merge_thread = threading.Thread(target=do_merge)
    import_thread.start()
    assert read_done.wait(30)
    merge_thread.start()
    assert settled.wait(30)  # rosso: il merge e' passato; verde: il merge ha trovato il lock occupato
    proceed.set()
    import_thread.join(60)
    merge_thread.join(60)
    assert not import_thread.is_alive() and not merge_thread.is_alive()

    assert results["import"].status_code == 200, results["import"].text
    assert results["merge"].status_code == 200, results["merge"].text
    with wal.Session() as session:
        names = set(session.scalars(select(Account.name)))
        aliases = set(session.scalars(select(AccountAlias.alias)))
        accounts_of_transactions = set(session.scalars(select(Transaction.account)))
        total = len(session.scalars(select(Transaction.id)).all())
    assert names & aliases == set()  # invariante ADR-0039 p.2: un alias non e' mai un nome di conto
    assert names == {"Finance"}
    assert aliases == {"principale"}
    assert accounts_of_transactions == {"Finance"}
    assert total == 4  # la riga di partenza e le 3 dell'import, tutte sul conto che sopravvive
    assert not maintenance.lock.locked()

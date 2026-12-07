"""Test T5 (data-ops, ADR-0038 p.1, 3-8): anteprima e cancellazione di un mese (`/data/months/{ym}`).

Due tipi di engine, scelti per cio' che ciascun test deve poter vedere:

- `env`: SQLite in-memory con `create_all()` (StaticPool), il default della suite. Non ha i trigger
  FTS: va bene per forma delle risposte, guardie, errori, spy, re-import.
- `fts_env`: file su `tmp_path` migrato a head (`fts_engine`, conftest). Serve ai test sull'indice
  FTS (trigger di `0005`), al backup che deve vedere lo stato PRECEDENTE e alla verifica che la
  replica parta dopo il commit (lettura da una seconda connessione).

Il backup preventivo e' sempre finto (`fake_backup`, conftest): nessun `.db`/`.xlsx` su disco. Lock e
refresh replica sono sostituiti da spy (`maintenance.lock`, `maintenance.refresh_replica_best_effort`).
L'interleaving con l'import usa l'harness di `test_writer_section.py` (`ContendedLock`, eventi,
nessuna `sleep`).
"""
from __future__ import annotations

import threading
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 — registra i modelli in Base.metadata
from app import maintenance
from app.config import settings
from app.db import Base, get_session
from app.ingestion.reconciliation import compute_hash_dedup
from app.models import Account, Category, ImportBatch, Transaction
from app.routers import data as data_router
from app.routers import imports as imports_router
from conftest import FAKE_BACKUP_TIMESTAMP
from test_writer_section import XLSX_UPLOAD, ContendedLock, wal  # noqa: F401 — `wal` e' una fixture

MARCH = "2026-03"

# Mese di marzo 2026: 7 righe, di ogni tipo e origine, con le due righe di confine DENTRO il mese
# (primo istante e ultimo secondo del 31).
MARCH_ROWS = [
    (datetime(2026, 3, 1, 0, 0, 0), "expense", "my_finance"),
    (datetime(2026, 3, 10, 12, 0, 0), "expense", "my_finance"),
    (datetime(2026, 3, 15, 9, 30, 0), "income", "my_finance"),
    (datetime(2026, 3, 20, 8, 0, 0), "expense", "master_sheet"),
    (datetime(2026, 3, 25, 18, 0, 0), "income", "master_sheet"),
    (datetime(2026, 3, 31, 23, 59, 59), "expense", "manual"),
    (datetime(2026, 3, 12, 10, 0, 0), "income", "manual"),
]
# Righe FUORI da marzo 2026: l'ultimo istante di febbraio, il primo di aprile, un altro mese e lo
# stesso mese di un altro anno.
OTHER_ROWS = [
    (datetime(2026, 2, 28, 23, 59, 59), "expense", "my_finance"),
    (datetime(2026, 4, 1, 0, 0, 0), "expense", "manual"),
    (datetime(2026, 4, 15, 11, 0, 0), "income", "master_sheet"),
    (datetime(2025, 3, 10, 12, 0, 0), "expense", "my_finance"),
]


# --------------------------------------------------------------------------------------
# Infrastruttura
# --------------------------------------------------------------------------------------


class SpyLock:
    """Avvolge un lock vero: conta gli ingressi e permette di verificare che sia rilasciato."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.entered = 0

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        acquired = self._lock.acquire(blocking, timeout)
        if acquired:
            self.entered += 1
        return acquired

    def release(self) -> None:
        self._lock.release()

    def locked(self) -> bool:
        return self._lock.locked()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc_info) -> None:
        self.release()


@pytest.fixture
def spies(monkeypatch):
    lock = SpyLock()
    refresh_calls: list[int] = []
    monkeypatch.setattr(maintenance, "lock", lock)
    monkeypatch.setattr(maintenance, "refresh_replica_best_effort", lambda: refresh_calls.append(1))
    return SimpleNamespace(lock=lock, refresh_calls=refresh_calls)


def build_app() -> FastAPI:
    app = FastAPI()
    app.include_router(data_router.router)
    app.include_router(imports_router.router)
    return app


def build_env(engine, fake_backup, spies) -> SimpleNamespace:
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)  # come SessionLocal

    def override_get_session():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    app = build_app()
    app.dependency_overrides[get_session] = override_get_session
    return SimpleNamespace(
        client=TestClient(app), Session=Session, engine=engine, backup=fake_backup, spies=spies
    )


@pytest.fixture
def env(fake_backup, spies):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
    )
    Base.metadata.create_all(engine)
    try:
        yield build_env(engine, fake_backup, spies)
    finally:
        engine.dispose()


@pytest.fixture
def fts_env(fts_engine, fake_backup, spies):
    return build_env(fts_engine, fake_backup, spies)


def assert_no_internal_path(resp) -> None:
    """Regola 7 estesa (ADR-0038 p.9): nessun path del filesystem in nessuna risposta."""
    assert ".db" not in resp.text
    for configured in (settings.db_path, settings.backup_dir):
        if len(configured) > 3:
            assert configured not in resp.text
    if resp.status_code != 422:
        # Il 422 di validazione riporta il pattern di `ym` (`^\d{4}...`), che in JSON ha dei
        # backslash: non e' un path. Per tutte le altre risposte il controllo e' pieno.
        assert "\\" not in resp.text


def get_preview(env, ym: str):
    resp = env.client.get(f"/data/months/{ym}")
    assert_no_internal_path(resp)
    return resp


def delete_month(env, ym: str, body: dict | None):
    # `client.delete()` non accetta `json=`: il body di un DELETE passa da `request`.
    if body is None:
        resp = env.client.request("DELETE", f"/data/months/{ym}")
    else:
        resp = env.client.request("DELETE", f"/data/months/{ym}", json=body)
    assert_no_internal_path(resp)
    return resp


def confirmed_delete(env, ym: str, expected_count: int):
    return delete_month(env, ym, {"confirm": True, "expected_count": expected_count})


def seed(env, rows, *, tag: str = "", comment_for=None) -> None:
    """Una transazione per riga `(date, type, source)`; hash distinti e finti."""
    with env.Session() as session:
        for i, (date, type_, source) in enumerate(rows):
            session.add(
                Transaction(
                    date=date, amount=10.0 + i, currency="EUR", type=type_,
                    category_raw="Alimentari", account="principale",
                    comment=comment_for(date) if comment_for else None, tag=None,
                    source=source, import_batch_id=None,
                    hash_dedup=f"seed-{tag}-{date.isoformat()}-{i}",
                )
            )
        session.commit()


def seed_standard(env) -> None:
    seed(env, MARCH_ROWS, tag="m")
    seed(env, OTHER_ROWS, tag="o")


def snapshot(env) -> list[tuple]:
    with env.Session() as session:
        return [
            (t.id, t.date, t.type, t.source, t.hash_dedup)
            for t in session.execute(select(Transaction).order_by(Transaction.id)).scalars()
        ]


def march_count(env) -> int:
    with env.Session() as session:
        return session.scalar(
            select(func.count()).select_from(Transaction).where(func.strftime("%Y-%m", Transaction.date) == MARCH)
        )


def assert_nothing_happened(env, before: list[tuple]) -> None:
    assert snapshot(env) == before
    assert env.backup.calls == []
    assert env.spies.refresh_calls == []
    assert not env.spies.lock.locked()


# --------------------------------------------------------------------------------------
# GET /data/months/{ym}
# --------------------------------------------------------------------------------------


def test_preview_counts_by_type_and_by_source_with_boundary_rows(env):
    seed_standard(env)

    resp = get_preview(env, MARCH)

    assert resp.status_code == 200
    assert resp.json() == {
        "year_month": MARCH,
        "total": 7,
        "by_type": {"expense": 4, "income": 3},
        "by_source": {"manual": 2, "master_sheet": 2, "my_finance": 3},
    }
    # I confini: l'ultimo secondo di febbraio e il primo istante di aprile non sono di marzo,
    # l'ultimo secondo del 31 marzo e il primo istante del 1 si'.
    assert get_preview(env, "2026-02").json()["total"] == 1
    assert get_preview(env, "2026-04").json()["total"] == 2
    assert get_preview(env, "2025-03").json()["total"] == 1


def test_preview_is_read_only_and_takes_no_lock_and_no_backup(env):
    seed_standard(env)
    before = snapshot(env)

    assert get_preview(env, MARCH).status_code == 200

    assert env.spies.lock.entered == 0
    assert_nothing_happened(env, before)


def test_preview_of_an_empty_month_is_200_with_zero_total(env):
    seed_standard(env)

    resp = get_preview(env, "2026-09")

    assert resp.status_code == 200
    assert resp.json() == {"year_month": "2026-09", "total": 0, "by_type": {}, "by_source": {}}


# --------------------------------------------------------------------------------------
# Validazione di `ym` (422) e conferma (400)
# --------------------------------------------------------------------------------------

INVALID_MONTHS = ["2026-13", "2026-1", "abcd-ef", "2026-00", "2026-03-01", "26-03", "2026_03"]


@pytest.mark.parametrize("ym", INVALID_MONTHS)
def test_preview_rejects_an_invalid_month_with_422(env, ym):
    seed_standard(env)

    assert get_preview(env, ym).status_code == 422


@pytest.mark.parametrize("ym", INVALID_MONTHS)
def test_delete_rejects_an_invalid_month_with_422_even_with_a_valid_body(env, ym):
    seed_standard(env)
    before = snapshot(env)

    resp = confirmed_delete(env, ym, 7)

    assert resp.status_code == 422
    assert env.spies.lock.entered == 0
    assert_nothing_happened(env, before)


@pytest.mark.parametrize(
    "body",
    [
        None,
        {},
        {"confirm": False, "expected_count": 7},
        {"expected_count": 7},
        {"confirm": True},  # senza `expected_count`: la conferma da sola non basta
        {"confirm": True, "expected_count": None},
    ],
)
def test_delete_without_confirmation_or_expected_count_is_400_and_changes_nothing(env, body):
    seed_standard(env)
    before = snapshot(env)

    resp = delete_month(env, MARCH, body)

    assert resp.status_code == 400
    assert env.spies.lock.entered == 0  # i controlli sulla richiesta stanno prima della sezione
    assert_nothing_happened(env, before)


# --------------------------------------------------------------------------------------
# DELETE: 404 e 409, sempre senza backup
# --------------------------------------------------------------------------------------


def test_delete_of_an_empty_month_is_404_without_backup(env):
    seed_standard(env)
    before = snapshot(env)

    resp = confirmed_delete(env, "2026-09", 0)

    assert resp.status_code == 404
    assert env.spies.lock.entered == 1
    assert_nothing_happened(env, before)


@pytest.mark.parametrize("expected", [8, 100, 6, 0])
def test_delete_with_a_stale_expected_count_is_409_with_the_fresh_preview_and_no_backup(env, expected):
    """Il conteggio che l'utente ha visto non e' piu' quello vero (un import, un inserimento): si
    rifiuta, si mostra l'anteprima aggiornata, non si fa nemmeno il backup. Vale sia per un
    conteggio superato (piu' alto) sia per uno inferiore."""
    seed_standard(env)
    before = snapshot(env)
    fresh = get_preview(env, MARCH).json()

    resp = confirmed_delete(env, MARCH, expected)

    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert {k: v for k, v in detail.items() if k != "message"} == fresh  # stesso shape del GET
    assert detail["message"]
    assert env.spies.lock.entered == 1
    assert_nothing_happened(env, before)


# --------------------------------------------------------------------------------------
# DELETE: percorso felice
# --------------------------------------------------------------------------------------


def test_delete_removes_only_the_month_and_answers_deleted_and_backup_timestamp(env):
    seed_standard(env)
    others_before = [row for row in snapshot(env) if row[1].strftime("%Y-%m") != MARCH]
    assert len(others_before) == 4

    resp = confirmed_delete(env, MARCH, 7)

    assert resp.status_code == 200
    assert resp.json() == {"deleted": 7, "backup_timestamp": FAKE_BACKUP_TIMESTAMP}  # nient'altro nel body
    assert snapshot(env) == others_before  # le righe degli altri mesi, id e hash compresi, intatte
    assert march_count(env) == 0
    assert len(env.backup.calls) == 1
    assert env.spies.refresh_calls == [1]
    assert env.spies.lock.entered == 1
    assert not env.spies.lock.locked()
    assert get_preview(env, MARCH).json()["total"] == 0


def test_delete_leaves_batches_categories_and_accounts_alone(env):
    with env.Session() as session:
        session.add_all([Account(name="principale", display_name="Corrente"), Category(name="Alimentari")])
        batch = ImportBatch(source="my_finance", filename="export.xlsx", row_count=7)
        session.add(batch)
        session.commit()
    seed_standard(env)

    assert confirmed_delete(env, MARCH, 7).status_code == 200

    with env.Session() as session:
        assert [(a.name, a.display_name) for a in session.scalars(select(Account))] == [("principale", "Corrente")]
        assert [c.name for c in session.scalars(select(Category))] == ["Alimentari"]
        # il `row_count` del batch resta come audit storico (ADR-0038 p.3)
        assert [(b.filename, b.row_count) for b in session.scalars(select(ImportBatch))] == [("export.xlsx", 7)]


def test_delete_takes_the_backup_of_the_state_before_the_deletion(fts_env, monkeypatch):
    """Il backup parte PRIMA dello statement DELETE (non solo prima del commit): lo si prova con una
    lista d'ordine condivisa fra il backup finto e un listener sugli statement dell'engine."""
    seed_standard(fts_env)
    seen: list[int] = []
    order: list[str] = []

    @event.listens_for(fts_env.engine, "before_cursor_execute")
    def _record_delete(_conn, _cursor, statement, _params, _context, _executemany):
        if statement.lstrip().upper().startswith("DELETE FROM TRANSACTIONS"):
            order.append("delete")

    def _create_backup(engine, source_db_path, dest_dir):
        order.append("backup")
        with engine.connect() as conn:
            seen.append(conn.execute(text("SELECT COUNT(*) FROM transactions")).scalar_one())
        return SimpleNamespace(timestamp=FAKE_BACKUP_TIMESTAMP)

    monkeypatch.setattr(maintenance, "create_backup", _create_backup)

    assert confirmed_delete(fts_env, MARCH, 7).status_code == 200

    assert order == ["backup", "delete"]  # il backup precede lo statement di cancellazione
    assert seen == [11]  # tutte le righe, quelle di marzo comprese


def test_delete_refreshes_replica_only_after_the_commit(fts_env, monkeypatch):
    """Il refresh parte a commit avvenuto: lo si verifica leggendo da una SECONDA connessione nel
    momento in cui il refresh viene chiamato (un commit mancante lascerebbe le righe di marzo)."""
    seed_standard(fts_env)
    seen: list[int] = []

    def _refresh():
        with fts_env.engine.connect() as conn:
            seen.append(
                conn.execute(
                    text("SELECT COUNT(*) FROM transactions WHERE strftime('%Y-%m', date) = '2026-03'")
                ).scalar_one()
            )

    monkeypatch.setattr(maintenance, "refresh_replica_best_effort", _refresh)

    assert confirmed_delete(fts_env, MARCH, 7).status_code == 200

    assert seen == [0]


# --------------------------------------------------------------------------------------
# Backup fallito: nulla cancellato
# --------------------------------------------------------------------------------------


def test_delete_with_failing_backup_returns_500_and_deletes_nothing(env, monkeypatch):
    seed_standard(env)
    before = snapshot(env)

    def _boom(engine, source_db_path, dest_dir):
        raise OSError(f"disco pieno: {dest_dir}\\portfolio_backup_x.db")

    monkeypatch.setattr(maintenance, "create_backup", _boom)

    resp = confirmed_delete(env, MARCH, 7)

    assert resp.status_code == 500
    assert "disco pieno" not in resp.text  # ne' il testo dell'eccezione ne' il path
    assert snapshot(env) == before
    assert env.spies.refresh_calls == []
    assert env.spies.lock.entered == 1
    assert not env.spies.lock.locked()


def test_delete_is_atomic_when_the_statement_fails(env):
    """Se il DELETE stesso fallisce, nessuna riga sparisce, nessuna replica, 500 a messaggio fisso."""
    seed_standard(env)
    with env.engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TRIGGER block_tx_delete BEFORE DELETE ON transactions "
            "BEGIN SELECT RAISE(ABORT, 'boom-interno'); END"
        )
    before = snapshot(env)

    resp = confirmed_delete(env, MARCH, 7)

    assert resp.status_code == 500
    assert "boom-interno" not in resp.text
    assert snapshot(env) == before
    assert env.spies.refresh_calls == []
    assert not env.spies.lock.locked()


# --------------------------------------------------------------------------------------
# Indice FTS
# --------------------------------------------------------------------------------------


def _fts_match_count(env, term: str) -> int:
    with env.engine.connect() as conn:
        return conn.execute(
            text("SELECT COUNT(*) FROM transactions_fts WHERE transactions_fts MATCH :term"), {"term": term}
        ).scalar_one()


def test_delete_keeps_fts_index_aligned_march_rows_are_not_found_anymore(fts_env):
    comment_for = lambda date: "marzoalfa" if date.strftime("%Y-%m") == MARCH else "altromese"  # noqa: E731
    seed(fts_env, MARCH_ROWS, tag="m", comment_for=comment_for)
    seed(fts_env, OTHER_ROWS, tag="o", comment_for=comment_for)
    assert _fts_match_count(fts_env, "marzoalfa") == 7
    assert _fts_match_count(fts_env, "altromese") == 4

    assert confirmed_delete(fts_env, MARCH, 7).status_code == 200

    assert _fts_match_count(fts_env, "marzoalfa") == 0
    assert _fts_match_count(fts_env, "altromese") == 4  # gli altri mesi si trovano ancora
    with fts_env.engine.begin() as conn:  # confronta l'indice con la content table
        conn.execute(text("INSERT INTO transactions_fts(transactions_fts, rank) VALUES ('integrity-check', 1)"))


# --------------------------------------------------------------------------------------
# Re-import dopo la cancellazione
# --------------------------------------------------------------------------------------


def _import_rows() -> list[dict]:
    """3 righe di marzo e 1 di aprile, come le restituirebbe il parser di My Finance."""
    return [
        {
            "date": date, "amount": amount, "currency": "EUR", "type": "expense",
            "category_raw": "Alimentari", "account_raw": "principale", "comment": None, "tag": None,
        }
        for date, amount in [
            (datetime(2026, 3, 1, 0, 0, 0), 11.0),
            (datetime(2026, 3, 15, 12, 0, 0), 12.0),
            (datetime(2026, 3, 31, 23, 59, 59), 13.0),
            (datetime(2026, 4, 1, 0, 0, 0), 14.0),
        ]
    ]


def test_reimport_of_the_same_rows_after_the_deletion_imports_them_again(env, monkeypatch):
    """Cancellare un mese non lascia hash orfani: lo stesso file, ricaricato, reinserisce le righe
    del mese (e salta solo quelle degli altri mesi, che ci sono ancora)."""
    rows = _import_rows()
    monkeypatch.setattr(imports_router, "parse_my_finance_xlsx", lambda _f: (list(rows), 0))
    monkeypatch.setattr(imports_router, "validate_my_finance_xlsx", lambda _f: [])  # parser finto: i byte non sono un xlsx
    first = env.client.post("/import/my-finance", files={"file": XLSX_UPLOAD})
    assert first.status_code == 200
    assert first.json()["imported"] == 4
    april_before = [row for row in snapshot(env) if row[1].strftime("%Y-%m") == "2026-04"]
    env.backup.calls.clear()

    assert confirmed_delete(env, MARCH, 3).status_code == 200
    assert march_count(env) == 0

    again = env.client.post("/import/my-finance", files={"file": XLSX_UPLOAD})
    assert again.status_code == 200
    assert again.json()["imported"] == 3
    assert again.json()["skipped_duplicates"] == 1  # aprile non era stato cancellato
    assert march_count(env) == 3
    assert [row for row in snapshot(env) if row[1].strftime("%Y-%m") == "2026-04"] == april_before
    with env.Session() as session:
        # il batch del primo import resta com'era (audit storico), quello del re-import si aggiunge
        assert [b.row_count for b in session.scalars(select(ImportBatch).order_by(ImportBatch.id))] == [4, 3]
        # gli hash sono quelli veri, calcolati sul nome raw: nessuno e' stato toccato dalla cancellazione
        expected = {
            compute_hash_dedup(r["date"], r["amount"], r["category_raw"], r["account_raw"], r["type"])
            for r in rows
        }
        assert set(session.scalars(select(Transaction.hash_dedup))) == expected


# --------------------------------------------------------------------------------------
# Interleaving con l'import (R2): la cancellazione non si infila fra le letture e le scritture
# --------------------------------------------------------------------------------------


def test_month_delete_cannot_slip_between_the_import_reads_and_its_writes(wal, fake_backup, monkeypatch):
    """L'import legge gli hash gia' presenti, la cancellazione del mese (con `expected_count` = 2, il
    conteggio dell'anteprima) parte nel frattempo, l'import scrive 3 righe nuove di marzo.

    Con la sezione la cancellazione aspetta l'import, trova 5 righe e risponde 409 senza toccare
    nulla. Senza sezione (rosso) la cancellazione non aspetta il lock di processo: l'import tiene gia'
    il lock di scrittura di SQLite (`BEGIN IMMEDIATE`) ed e' in pausa, quindi il DELETE vi sbatte e,
    dopo il timeout di SQLite (~5 s), risponde 500: il test fissa l'esclusione (la cancellazione non
    ha risposta finche' l'import non e' finito), non lo scenario di lettura stantia.
    Deterministico, senza `sleep`."""
    with wal.Session() as session:
        session.add_all([Category(name="Alimentari"), Account(name="principale")])
        for i, day in enumerate((2, 3)):
            date = datetime(2026, 3, day)
            session.add(
                Transaction(
                    date=date, amount=100.0 + i, currency="EUR", type="expense", category_raw="Alimentari",
                    account="principale", source="my_finance",
                    hash_dedup=compute_hash_dedup(date, 100.0 + i, "Alimentari", "principale", "expense"),
                )
            )
        session.commit()

    rows = [
        {
            "date": datetime(2026, 3, 10 + i), "amount": 20.0 + i, "currency": "EUR", "type": "expense",
            "category_raw": "Alimentari", "account_raw": "principale", "comment": None, "tag": None,
        }
        for i in range(3)
    ]
    monkeypatch.setattr(imports_router, "parse_my_finance_xlsx", lambda _f: (list(rows), 0))
    monkeypatch.setattr(imports_router, "validate_my_finance_xlsx", lambda _f: [])  # parser finto: i byte non sono un xlsx

    settled = threading.Event()  # "la cancellazione e' finita" oppure "ha trovato il lock occupato"
    read_done = threading.Event()
    proceed = threading.Event()
    refresh_calls: list[int] = []
    monkeypatch.setattr(maintenance, "lock", ContendedLock(settled))
    monkeypatch.setattr(maintenance, "refresh_replica_best_effort", lambda: refresh_calls.append(1))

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

        app = build_app()
        app.dependency_overrides[get_session] = override_get_session
        return TestClient(app)

    results: dict[str, object] = {}

    def do_import() -> None:
        results["import"] = build_client().post("/import/my-finance", files={"file": XLSX_UPLOAD})

    def do_delete() -> None:
        try:
            results["delete"] = build_client().request(
                "DELETE", f"/data/months/{MARCH}", json={"confirm": True, "expected_count": 2}
            )
        finally:
            settled.set()

    import_thread = threading.Thread(target=do_import)
    delete_thread = threading.Thread(target=do_delete)
    import_thread.start()
    assert read_done.wait(30)
    delete_thread.start()
    assert settled.wait(30)
    # rosso: la cancellazione e' gia' passata (ha una risposta); verde: ha trovato il lock occupato e
    # aspetta l'import, ferma nell'acquisizione.
    assert "delete" not in results
    proceed.set()
    import_thread.join(60)
    delete_thread.join(60)
    assert not import_thread.is_alive() and not delete_thread.is_alive()

    assert results["import"].status_code == 200, results["import"].text
    assert results["import"].json()["imported"] == 3
    assert results["delete"].status_code == 409, results["delete"].text
    detail = results["delete"].json()["detail"]
    assert detail["total"] == 5  # l'anteprima aggiornata vede anche le righe appena importate
    assert fake_backup.calls == []  # un 409 non costa un backup
    assert refresh_calls == [1]  # solo quello dell'import
    with wal.Session() as session:
        assert session.scalar(select(func.count()).select_from(Transaction)) == 5
    assert not maintenance.lock.locked()

"""Test T4 (data-ops, ADR-0039 p.6-10 + ADR-0038 p.5-8): overview, merge ed eliminazione conti.

Tre tipi di engine, scelti per cio' che ciascun test deve poter vedere:

- `env`: SQLite in-memory con `create_all()` (StaticPool), il default della suite. Non ha i trigger
  FTS ne' `PRAGMA foreign_keys`: va bene per forma delle risposte, guardie, errori, spy.
- `fts_env`: file su `tmp_path` migrato a head (`fts_engine`, conftest), FK spente. Serve ai test
  sull'indice FTS (trigger di `0005`) e a verificare che la replica parta dopo il commit, leggendo
  da una seconda connessione.
- `fk_env`: lo stesso file con un listener che accende `PRAGMA foreign_keys=ON` a ogni connect, come
  `app/db.py` in produzione. Serve al test sull'ordine dei passi del merge: con le FK accese,
  cancellare la sorgente PRIMA di spostarne gli alias farebbe scattare `ON DELETE CASCADE`.

Il backup preventivo e' sempre finto (`fake_backup`, conftest): nessun `.db`/`.xlsx` su disco. Lock e
refresh replica sono sostituiti da spy (`maintenance.lock`, `maintenance.refresh_replica_best_effort`):
il router li legge come attributi di `app.maintenance`, quindi il patch li raggiunge.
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

from app import maintenance
from app.config import settings
from app.db import Base, get_session
from app.ingestion.reconciliation import ACCOUNT_ALIAS_CONFLICT_DETAIL, compute_hash_dedup
from app.models import Account, AccountAlias, Transaction
from app.routers import accounts as accounts_router
from conftest import FAKE_BACKUP_TIMESTAMP


# --------------------------------------------------------------------------------------
# Infrastruttura
# --------------------------------------------------------------------------------------


class SpyLock:
    """Avvolge un lock vero: conta gli ingressi e permette di verificare che sia rilasciato."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.entered = 0

    # La sezione di scrittura (`maintenance.writer`) usa `acquire(timeout=...)`/`release()`, non il
    # context manager del lock: lo spy espone entrambe le interfacce (adattato in T4b, ADR-0038 p.6).
    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        acquired = self._lock.acquire(blocking, timeout)
        if acquired:
            self.entered += 1
        return acquired

    def release(self) -> None:
        self._lock.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc_info) -> None:
        self.release()

    def locked(self) -> bool:
        return self._lock.locked()


@pytest.fixture
def spies(monkeypatch):
    lock = SpyLock()
    refresh_calls: list[int] = []
    monkeypatch.setattr(maintenance, "lock", lock)
    monkeypatch.setattr(maintenance, "refresh_replica_best_effort", lambda: refresh_calls.append(1))
    return SimpleNamespace(lock=lock, refresh_calls=refresh_calls)


def build_env(engine, fake_backup, spies) -> SimpleNamespace:
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)  # come SessionLocal

    def override_get_session():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    app = FastAPI()
    app.include_router(accounts_router.router)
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


@pytest.fixture
def fk_env(fts_engine, fake_backup, spies):
    engine = create_engine(fts_engine.url, connect_args={"check_same_thread": False}, future=True)

    @event.listens_for(engine, "connect")
    def _set_fk(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    try:
        yield build_env(engine, fake_backup, spies)
    finally:
        engine.dispose()


def assert_no_internal_path(resp) -> None:
    """Regola 7 estesa (ADR-0038 p.9): nessun path del filesystem in nessuna risposta, di
    successo o di errore. Passa da qui OGNI chiamata dei test, tramite gli helper sotto."""
    assert "\\" not in resp.text
    assert ".db" not in resp.text
    for configured in (settings.db_path, settings.backup_dir):
        if len(configured) > 3:  # un valore di configurazione vuoto o banale non dimostrerebbe nulla
            assert configured not in resp.text


def get_overview(env):
    resp = env.client.get("/accounts/overview")
    assert_no_internal_path(resp)
    return resp


def post_merge(env, source_id: int, body: dict | None):
    resp = env.client.post(f"/accounts/{source_id}/merge", json=body)
    assert_no_internal_path(resp)
    return resp


def merge(env, source_id: int, target_id: int):
    return post_merge(env, source_id, {"target_id": target_id, "confirm": True})


def delete_account(env, account_id: int, body: dict | None = None):
    # `client.delete()` non accetta `json=`: il body di un DELETE passa da `request`.
    if body is None:
        resp = env.client.request("DELETE", f"/accounts/{account_id}")
    else:
        resp = env.client.request("DELETE", f"/accounts/{account_id}", json=body)
    assert_no_internal_path(resp)
    return resp


def confirmed_delete(env, account_id: int):
    return delete_account(env, account_id, {"confirm": True})


def seed_account(env, name: str, display_name: str | None = None) -> int:
    with env.Session() as session:
        account = Account(name=name, display_name=display_name)
        session.add(account)
        session.commit()
        return account.id


def seed_alias(env, alias: str, account_id: int) -> int:
    with env.Session() as session:
        row = AccountAlias(alias=alias, account_id=account_id)
        session.add(row)
        session.commit()
        return row.id


def seed_transactions(env, account: str, count: int, *, first_amount: float = 10.0, month: int = 1) -> None:
    """`count` transazioni sul conto `account`, con hash calcolato sul nome (date e importi
    distinti, quindi hash distinti)."""
    with env.Session() as session:
        for i in range(count):
            date = datetime(2026, month, 1 + i)
            amount = first_amount + i
            session.add(
                Transaction(
                    date=date, amount=amount, currency="EUR", type="expense",
                    category_raw="Alimentari", account=account, comment=None, tag=None,
                    source="my_finance", import_batch_id=None,
                    hash_dedup=compute_hash_dedup(date, amount, "Alimentari", account, "expense"),
                )
            )
        session.commit()


def snapshot(env) -> dict:
    """Stato completo di conti, alias e transazioni: confronto prima/dopo."""
    with env.Session() as session:
        return {
            "accounts": [
                (a.id, a.name, a.display_name)
                for a in session.execute(select(Account).order_by(Account.id)).scalars()
            ],
            "aliases": [
                (a.id, a.alias, a.account_id)
                for a in session.execute(select(AccountAlias).order_by(AccountAlias.id)).scalars()
            ],
            "transactions": [
                (t.id, t.account, t.hash_dedup)
                for t in session.execute(select(Transaction).order_by(Transaction.id)).scalars()
            ],
        }


def all_hashes(env) -> set[str]:
    with env.Session() as session:
        return set(session.execute(select(Transaction.hash_dedup)).scalars())


def aliases_of(env, account_id: int) -> list[str]:
    with env.Session() as session:
        return list(
            session.execute(
                select(AccountAlias.alias).where(AccountAlias.account_id == account_id).order_by(AccountAlias.id)
            ).scalars()
        )


def orphan_alias_count(env) -> int:
    with env.Session() as session:
        return session.scalar(
            select(func.count())
            .select_from(AccountAlias)
            .where(AccountAlias.account_id.not_in(select(Account.id)))
        )


def assert_nothing_happened(env, before: dict) -> None:
    assert snapshot(env) == before
    assert env.backup.calls == []
    assert env.spies.refresh_calls == []
    assert not env.spies.lock.locked()


# --------------------------------------------------------------------------------------
# GET /accounts/overview
# --------------------------------------------------------------------------------------


def test_overview_empty_db_returns_empty_list(env):
    resp = get_overview(env)

    assert resp.status_code == 200
    assert resp.json() == []


def test_overview_shape_order_counts_and_aliases(env):
    # Id volutamente non in ordine alfabetico di nome: l'ordine deve essere per `id`.
    zeta_id = seed_account(env, "zeta", display_name="Conto Zeta")
    alfa_id = seed_account(env, "alfa")
    vuoto_id = seed_account(env, "vuoto")
    seed_transactions(env, "zeta", 3)
    seed_transactions(env, "alfa", 2)
    seed_transactions(env, "nome-senza-conto", 4)  # nessun conto lo porta: non conta per nessuno
    # Alias inseriti in ordine non alfabetico: l'elenco segue `AccountAlias.id`, non l'alfabeto.
    seed_alias(env, "z-alias", alfa_id)
    seed_alias(env, "altro-conto", zeta_id)
    seed_alias(env, "a-alias", alfa_id)

    resp = get_overview(env)

    assert resp.status_code == 200
    assert resp.json() == [
        {"id": zeta_id, "name": "zeta", "display_name": "Conto Zeta", "transaction_count": 3, "aliases": ["altro-conto"]},
        {"id": alfa_id, "name": "alfa", "display_name": None, "transaction_count": 2, "aliases": ["z-alias", "a-alias"]},
        {"id": vuoto_id, "name": "vuoto", "display_name": None, "transaction_count": 0, "aliases": []},
    ]


def test_overview_counts_with_exact_case_sensitive_name(env):
    low_id = seed_account(env, "principale")
    up_id = seed_account(env, "Principale")
    seed_transactions(env, "principale", 2)
    seed_transactions(env, "Principale", 5)

    body = get_overview(env).json()

    assert {row["id"]: row["transaction_count"] for row in body} == {low_id: 2, up_id: 5}


def test_overview_uses_one_grouped_query_per_table_not_one_per_account(env):
    for i in range(5):
        account_id = seed_account(env, f"conto-{i}")
        seed_transactions(env, f"conto-{i}", 2)
        seed_alias(env, f"alias-{i}", account_id)
    statements: list[str] = []

    @event.listens_for(env.engine, "before_cursor_execute")
    def _record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    resp = get_overview(env)

    assert resp.status_code == 200
    assert len(resp.json()) == 5
    assert sum("transactions" in s for s in statements) == 1  # niente N+1 sui conteggi
    assert sum("account_aliases" in s for s in statements) == 1


def test_get_accounts_stays_with_the_original_three_keys(env):
    seed_account(env, "principale", display_name="Corrente")
    seed_transactions(env, "principale", 2)

    resp = env.client.get("/accounts")

    assert resp.status_code == 200
    assert resp.json() == [{"id": 1, "name": "principale", "display_name": "Corrente"}]


# --------------------------------------------------------------------------------------
# POST /accounts/{id}/merge: percorso felice
# --------------------------------------------------------------------------------------


def test_merge_moves_transactions_registers_alias_and_drops_source(env):
    source_id = seed_account(env, "Vecchio", display_name="Display della sorgente")
    target_id = seed_account(env, "Nuovo", display_name="Display del target")
    other_id = seed_account(env, "Altro")
    seed_transactions(env, "Vecchio", 3)
    seed_transactions(env, "Nuovo", 2, first_amount=100.0)
    seed_transactions(env, "Altro", 4, first_amount=200.0)
    hashes_before = all_hashes(env)

    resp = merge(env, source_id, target_id)

    assert resp.status_code == 200
    assert resp.json() == {
        "target_id": target_id,
        "transactions_moved": 3,
        "aliases_moved": 0,
        "alias_added": "Vecchio",
        "backup_timestamp": FAKE_BACKUP_TIMESTAMP,
    }
    after = snapshot(env)
    # Sorgente sparita; il display_name del target resta, quello della sorgente si perde.
    assert after["accounts"] == [(target_id, "Nuovo", "Display del target"), (other_id, "Altro", None)]
    # Il nome della sorgente e' ora un alias del target.
    assert aliases_of(env, target_id) == ["Vecchio"]
    assert orphan_alias_count(env) == 0
    # Le righe della sorgente portano il nome del target; quelle degli altri conti non si toccano.
    by_account: dict[str, int] = {}
    for _id, account, _hash in after["transactions"]:
        by_account[account] = by_account.get(account, 0) + 1
    assert by_account == {"Nuovo": 5, "Altro": 4}
    # L'hash non si tocca mai: insieme identico prima e dopo (ADR-0039 p.6).
    assert all_hashes(env) == hashes_before
    # Un solo backup preventivo, un solo refresh, un solo ingresso nel lock.
    assert len(env.backup.calls) == 1
    assert env.spies.refresh_calls == [1]
    assert env.spies.lock.entered == 1
    assert not env.spies.lock.locked()


def test_merge_keeps_display_name_of_target_even_when_none(env):
    source_id = seed_account(env, "Vecchio", display_name="Solo la sorgente ce l'ha")
    target_id = seed_account(env, "Nuovo")

    assert merge(env, source_id, target_id).status_code == 200

    assert snapshot(env)["accounts"] == [(target_id, "Nuovo", None)]


def test_merge_moves_aliases_of_the_source_to_the_target(env):
    source_id = seed_account(env, "A")
    target_id = seed_account(env, "B")
    seed_alias(env, "a1", source_id)
    seed_alias(env, "b1", target_id)
    seed_alias(env, "a2", source_id)

    resp = merge(env, source_id, target_id)

    assert resp.status_code == 200
    # Body intero con `==`: fissa anche il tipo di `alias_added` (il nome della sorgente, una
    # stringa: ADR-0039 p.6). Nessun endpoint usa `response_model`, quindi è il test a fissarlo.
    assert resp.json() == {
        "target_id": target_id,
        "transactions_moved": 0,
        "aliases_moved": 2,
        "alias_added": "A",
        "backup_timestamp": FAKE_BACKUP_TIMESTAMP,
    }
    assert sorted(aliases_of(env, target_id)) == ["A", "a1", "a2", "b1"]
    assert orphan_alias_count(env) == 0


def test_merge_chain_a_into_b_into_c_leaves_aliases_a_and_b_on_c(env):
    a_id = seed_account(env, "A")
    b_id = seed_account(env, "B")
    c_id = seed_account(env, "C")
    seed_transactions(env, "A", 2)
    seed_transactions(env, "B", 2, first_amount=100.0)
    seed_transactions(env, "C", 2, first_amount=200.0)
    hashes_before = all_hashes(env)

    first = merge(env, a_id, b_id)
    second = merge(env, b_id, c_id)

    assert first.json() == {
        "target_id": b_id,
        "transactions_moved": 2,
        "aliases_moved": 0,
        "alias_added": "A",
        "backup_timestamp": FAKE_BACKUP_TIMESTAMP,
    }
    # Al secondo merge la sorgente B porta con se' l'alias A.
    assert second.json() == {
        "target_id": c_id,
        "transactions_moved": 4,
        "aliases_moved": 1,
        "alias_added": "B",
        "backup_timestamp": FAKE_BACKUP_TIMESTAMP,
    }
    after = snapshot(env)
    assert [a[1] for a in after["accounts"]] == ["C"]
    assert sorted(aliases_of(env, c_id)) == ["A", "B"]
    assert orphan_alias_count(env) == 0
    assert {t[1] for t in after["transactions"]} == {"C"}
    assert all_hashes(env) == hashes_before


def test_merge_of_account_without_transactions_still_works(env):
    source_id = seed_account(env, "Vuoto")
    target_id = seed_account(env, "Pieno")
    seed_transactions(env, "Pieno", 1)

    resp = merge(env, source_id, target_id)

    assert resp.status_code == 200
    assert resp.json()["transactions_moved"] == 0
    assert aliases_of(env, target_id) == ["Vuoto"]


# --------------------------------------------------------------------------------------
# POST /accounts/{id}/merge: indice FTS, ordine dei passi con FK accese, atomicita'
# --------------------------------------------------------------------------------------


def _fts_match_count(env, term: str) -> int:
    with env.engine.connect() as conn:
        return conn.execute(
            text("SELECT COUNT(*) FROM transactions_fts WHERE transactions_fts MATCH :term"), {"term": term}
        ).scalar_one()


def _fts_integrity_check(env) -> None:
    """Forma con `rank=1`: confronta l'indice con la content table (vedi test_fts_triggers.py)."""
    with env.engine.begin() as conn:
        conn.execute(text("INSERT INTO transactions_fts(transactions_fts, rank) VALUES ('integrity-check', 1)"))


def test_merge_keeps_fts_index_aligned_so_search_finds_the_new_name(fts_env):
    source_id = seed_account(fts_env, "Conto Vecchio")
    target_id = seed_account(fts_env, "Banca Nuova")
    seed_transactions(fts_env, "Conto Vecchio", 3)
    seed_transactions(fts_env, "Banca Nuova", 1, first_amount=100.0)
    assert _fts_match_count(fts_env, "Vecchio") == 3
    assert _fts_match_count(fts_env, "Nuova") == 1

    resp = merge(fts_env, source_id, target_id)

    assert resp.status_code == 200
    assert resp.json()["transactions_moved"] == 3  # R-20: solo le righe della sorgente, non quella del target
    assert _fts_match_count(fts_env, "Nuova") == 4  # le 3 righe spostate + quella gia' del target
    assert _fts_match_count(fts_env, "Vecchio") == 0
    _fts_integrity_check(fts_env)


def test_merge_with_foreign_keys_on_keeps_moved_aliases_and_the_new_one(fk_env):
    """Ordine dei passi (ADR-0039 p.6): gli alias della sorgente passano al target PRIMA che la
    sorgente si cancelli. Con le FK accese, a parti invertite `ON DELETE CASCADE` li
    cancellerebbe insieme alla sorgente."""
    source_id = seed_account(fk_env, "A")
    target_id = seed_account(fk_env, "B")
    seed_alias(fk_env, "a1", source_id)
    seed_alias(fk_env, "a2", source_id)
    seed_alias(fk_env, "b1", target_id)
    seed_transactions(fk_env, "A", 2)
    with fk_env.engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1  # FK davvero accese

    resp = merge(fk_env, source_id, target_id)

    assert resp.status_code == 200
    assert resp.json()["aliases_moved"] == 2
    assert sorted(aliases_of(fk_env, target_id)) == ["A", "a1", "a2", "b1"]
    assert orphan_alias_count(fk_env) == 0
    with fk_env.engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
    assert [a[1] for a in snapshot(fk_env)["accounts"]] == ["B"]


def test_merge_chain_with_foreign_keys_on_leaves_no_orphan_alias(fk_env):
    a_id = seed_account(fk_env, "A")
    b_id = seed_account(fk_env, "B")
    c_id = seed_account(fk_env, "C")

    assert merge(fk_env, a_id, b_id).status_code == 200
    assert merge(fk_env, b_id, c_id).status_code == 200

    assert sorted(aliases_of(fk_env, c_id)) == ["A", "B"]
    assert orphan_alias_count(fk_env) == 0


def test_merge_refreshes_replica_only_after_the_commit(fts_env, monkeypatch):
    """Il refresh parte a commit avvenuto: lo si verifica leggendo da una SECONDA connessione
    nel momento in cui il refresh viene chiamato (un commit mancante lascerebbe la sorgente)."""
    source_id = seed_account(fts_env, "Vecchio")
    target_id = seed_account(fts_env, "Nuovo")
    seen: list[tuple[int, int]] = []

    def _refresh():
        with fts_env.engine.connect() as conn:
            source_rows = conn.execute(text("SELECT COUNT(*) FROM accounts WHERE id = :i"), {"i": source_id}).scalar_one()
            alias_rows = conn.execute(text("SELECT COUNT(*) FROM account_aliases WHERE alias = 'Vecchio'")).scalar_one()
        seen.append((source_rows, alias_rows))

    monkeypatch.setattr(maintenance, "refresh_replica_best_effort", _refresh)

    assert merge(fts_env, source_id, target_id).status_code == 200

    assert seen == [(0, 1)]


def test_merge_trigger_conflict_returns_the_fixed_409_and_changes_nothing(env):
    """Cintura (ADR-0039 p.2): se un trigger di esclusione nome/alias scatta nonostante le guardie,
    il merge risponde 409 a messaggio fisso con `reason`, e annulla tutto (passi a, b, d inclusi)."""
    source_id = seed_account(env, "A")
    target_id = seed_account(env, "B")
    seed_alias(env, "a1", source_id)
    seed_transactions(env, "A", 2)
    before = snapshot(env)
    with env.engine.begin() as conn:
        # Scatta al passo (c), l'ultimo: dopo che (a), (b) e (d) hanno gia' scritto.
        conn.exec_driver_sql(
            "CREATE TRIGGER clash_on_alias_insert BEFORE INSERT ON account_aliases "
            "BEGIN SELECT RAISE(ABORT, 'testo-interno del trigger (ADR-0039 p.2)'); END"
        )

    resp = merge(env, source_id, target_id)

    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail == {"message": ACCOUNT_ALIAS_CONFLICT_DETAIL, "reason": "account_alias_conflict"}
    assert "testo-interno" not in resp.text  # testo dell'eccezione mai nella risposta
    assert snapshot(env) == before
    assert env.spies.refresh_calls == []
    assert not env.spies.lock.locked()


def test_merge_is_atomic_when_the_last_step_fails(env):
    """Una sola transazione, tutto o niente: se la cancellazione della sorgente (ultimo passo)
    fallisce, lo spostamento delle transazioni e degli alias e il nuovo alias si annullano."""
    source_id = seed_account(env, "A")
    target_id = seed_account(env, "B")
    seed_alias(env, "a1", source_id)
    seed_transactions(env, "A", 2)
    with env.engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TRIGGER block_account_delete BEFORE DELETE ON accounts "
            "BEGIN SELECT RAISE(ABORT, 'boom-interno'); END"
        )
    before = snapshot(env)

    resp = merge(env, source_id, target_id)

    assert resp.status_code == 500
    assert "boom-interno" not in resp.text  # testo dell'eccezione mai nella risposta
    assert snapshot(env) == before
    assert env.spies.refresh_calls == []
    assert not env.spies.lock.locked()


# --------------------------------------------------------------------------------------
# POST /accounts/{id}/merge: richieste rifiutate
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({"target_id": 2}, id="confirm-assente"),
        pytest.param({"target_id": 2, "confirm": False}, id="confirm-false"),
    ],
)
def test_merge_without_confirm_returns_400_before_taking_the_lock(env, body):
    source_id = seed_account(env, "A")
    seed_account(env, "B")
    seed_transactions(env, "A", 2)
    before = snapshot(env)

    resp = post_merge(env, source_id, body)

    assert resp.status_code == 400
    assert "confirm" in resp.json()["detail"]
    assert env.spies.lock.entered == 0
    assert_nothing_happened(env, before)


def test_merge_into_itself_returns_400_before_taking_the_lock(env):
    account_id = seed_account(env, "A")
    seed_transactions(env, "A", 2)
    before = snapshot(env)

    resp = merge(env, account_id, account_id)

    assert resp.status_code == 400
    assert env.spies.lock.entered == 0
    assert_nothing_happened(env, before)


def test_merge_400_checks_come_before_the_404_checks(env):
    """Self-merge e confirm mancante rispondono 400 anche su id che non esistono: i controlli
    sulla richiesta stanno prima del lock e della lettura dei conti."""
    assert merge(env, 999, 999).status_code == 400
    assert post_merge(env, 999, {"target_id": 998}).status_code == 400
    assert env.spies.lock.entered == 0


def test_merge_with_missing_target_id_is_a_validation_error(env):
    source_id = seed_account(env, "A")

    resp = post_merge(env, source_id, {"confirm": True})

    assert resp.status_code == 422
    assert env.spies.lock.entered == 0


@pytest.mark.parametrize("missing", ["source", "target"])
def test_merge_with_missing_account_returns_404(env, missing):
    existing_id = seed_account(env, "A")
    seed_transactions(env, "A", 2)
    before = snapshot(env)

    resp = merge(env, 999, existing_id) if missing == "source" else merge(env, existing_id, 999)

    assert resp.status_code == 404
    assert env.spies.lock.entered == 1  # il 404 si decide sotto il lock
    assert_nothing_happened(env, before)


@pytest.mark.parametrize(
    "guard",
    [
        pytest.param("source-name-is-alias-of-another-account", id="nome-sorgente-gia-alias"),
        pytest.param("source-name-is-alias-of-the-source", id="nome-sorgente-alias-di-se-stessa"),
        pytest.param("source-alias-equals-target-name", id="alias-della-sorgente-uguale-al-nome-del-target"),
        # R-19 (T4b): terza guardia, un alias della sorgente uguale al nome di un TERZO conto.
        pytest.param("source-alias-equals-third-account-name", id="alias-della-sorgente-uguale-al-nome-di-un-terzo-conto"),
    ],
)
def test_merge_guard_409_when_an_alias_would_break_the_invariant(env, guard):
    """Alias inseriti a mano che violano l'invariante "un alias non coincide con un nome di
    conto" (ADR-0039 p.2): il merge li rifiuta prima di toccare qualunque cosa."""
    source_id = seed_account(env, "A")
    target_id = seed_account(env, "B")
    other_id = seed_account(env, "C")
    seed_transactions(env, "A", 2)
    seed_transactions(env, "B", 1, first_amount=100.0)
    if guard == "source-name-is-alias-of-another-account":
        seed_alias(env, "A", other_id)
    elif guard == "source-name-is-alias-of-the-source":
        seed_alias(env, "A", source_id)
    elif guard == "source-alias-equals-third-account-name":
        seed_alias(env, "C", source_id)  # "C" e' il nome del terzo conto
    else:
        seed_alias(env, "B", source_id)
    before = snapshot(env)

    resp = merge(env, source_id, target_id)

    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert isinstance(detail["message"], str) and detail["message"]
    assert env.spies.lock.entered == 1
    assert_nothing_happened(env, before)  # incluso: nessun backup preventivo, nessun refresh


def test_merge_with_failing_backup_returns_500_and_changes_nothing(env, monkeypatch):
    source_id = seed_account(env, "A")
    target_id = seed_account(env, "B")
    seed_alias(env, "a1", source_id)
    seed_transactions(env, "A", 2)
    before = snapshot(env)

    def _boom(engine, source_db_path, dest_dir):
        raise OSError(f"disco pieno: {dest_dir}\\portfolio_backup_x.db")

    monkeypatch.setattr(maintenance, "create_backup", _boom)

    resp = merge(env, source_id, target_id)

    assert resp.status_code == 500
    assert "disco pieno" not in resp.text  # ne' il testo dell'eccezione ne' il path
    assert snapshot(env) == before
    assert env.spies.refresh_calls == []
    assert env.spies.lock.entered == 1
    assert not env.spies.lock.locked()


# --------------------------------------------------------------------------------------
# DELETE /accounts/{id}
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(None, id="senza-body"),
        pytest.param({}, id="body-vuoto"),
        pytest.param({"confirm": False}, id="confirm-false"),
    ],
)
def test_delete_without_confirm_returns_400_before_taking_the_lock(env, body):
    account_id = seed_account(env, "A")
    seed_alias(env, "a1", account_id)
    before = snapshot(env)

    resp = delete_account(env, account_id, body)

    assert resp.status_code == 400
    assert "confirm" in resp.json()["detail"]
    assert env.spies.lock.entered == 0
    assert_nothing_happened(env, before)


def test_delete_400_check_comes_before_the_404_check(env):
    assert delete_account(env, 999, None).status_code == 400
    assert env.spies.lock.entered == 0


def test_delete_missing_account_returns_404(env):
    seed_account(env, "A")
    before = snapshot(env)

    resp = confirmed_delete(env, 999)

    assert resp.status_code == 404
    assert env.spies.lock.entered == 1
    assert_nothing_happened(env, before)


def test_delete_account_with_transactions_returns_409_with_the_count(env):
    account_id = seed_account(env, "Principale")
    seed_alias(env, "alias-uno", account_id)
    seed_transactions(env, "Principale", 3)
    before = snapshot(env)

    resp = confirmed_delete(env, account_id)

    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert set(detail) == {"message", "transaction_count"}
    assert detail["transaction_count"] == 3
    assert isinstance(detail["message"], str) and detail["message"]
    assert env.spies.lock.entered == 1
    assert_nothing_happened(env, before)  # nessun backup, nessun refresh, alias intatti


def test_delete_empty_account_removes_its_aliases_and_only_those(env):
    empty_id = seed_account(env, "Vuoto", display_name="Conto vuoto")
    other_id = seed_account(env, "Altro")
    seed_alias(env, "v1", empty_id)
    seed_alias(env, "o1", other_id)
    seed_alias(env, "v2", empty_id)
    seed_transactions(env, "Altro", 2)

    resp = confirmed_delete(env, empty_id)

    assert resp.status_code == 200
    assert resp.json() == {"deleted_aliases": 2, "backup_timestamp": FAKE_BACKUP_TIMESTAMP}
    after = snapshot(env)
    assert after["accounts"] == [(other_id, "Altro", None)]
    assert [a[1] for a in after["aliases"]] == ["o1"]
    assert len(after["transactions"]) == 2
    assert len(env.backup.calls) == 1
    assert env.spies.refresh_calls == [1]
    assert env.spies.lock.entered == 1
    assert not env.spies.lock.locked()


def test_delete_empty_account_without_aliases_reports_zero(env):
    account_id = seed_account(env, "Vuoto")

    resp = confirmed_delete(env, account_id)

    assert resp.status_code == 200
    assert resp.json() == {"deleted_aliases": 0, "backup_timestamp": FAKE_BACKUP_TIMESTAMP}
    assert snapshot(env)["accounts"] == []


def test_delete_counts_only_transactions_carrying_the_exact_name(env):
    """Il conto `principale` e' vuoto anche se esistono righe di `Principale`: il confronto
    e' esatto e sensibile alle maiuscole, come l'unicita' di `accounts.name`."""
    account_id = seed_account(env, "principale")
    seed_transactions(env, "Principale", 2)

    resp = confirmed_delete(env, account_id)

    assert resp.status_code == 200
    assert len(snapshot(env)["transactions"]) == 2


def test_delete_removes_aliases_explicitly_without_relying_on_cascade(env):
    """L'engine in-memory non ha `PRAGMA foreign_keys`: se il router contasse sul `CASCADE`,
    qui resterebbero alias orfani."""
    account_id = seed_account(env, "Vuoto")
    seed_alias(env, "v1", account_id)

    assert confirmed_delete(env, account_id).status_code == 200

    assert snapshot(env)["aliases"] == []
    assert orphan_alias_count(env) == 0


def test_delete_with_foreign_keys_on_works_and_leaves_no_orphan(fk_env):
    empty_id = seed_account(fk_env, "Vuoto")
    other_id = seed_account(fk_env, "Altro")
    seed_alias(fk_env, "v1", empty_id)
    seed_alias(fk_env, "o1", other_id)

    resp = confirmed_delete(fk_env, empty_id)

    assert resp.status_code == 200
    assert resp.json()["deleted_aliases"] == 1
    assert aliases_of(fk_env, other_id) == ["o1"]
    assert orphan_alias_count(fk_env) == 0
    with fk_env.engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []


def test_delete_with_failing_backup_returns_500_and_changes_nothing(env, monkeypatch):
    account_id = seed_account(env, "Vuoto")
    seed_alias(env, "v1", account_id)
    before = snapshot(env)

    def _boom(engine, source_db_path, dest_dir):
        raise OSError(f"permesso negato: {dest_dir}\\portfolio_backup_x.db")

    monkeypatch.setattr(maintenance, "create_backup", _boom)

    resp = confirmed_delete(env, account_id)

    assert resp.status_code == 500
    assert "permesso negato" not in resp.text
    assert snapshot(env) == before
    assert env.spies.refresh_calls == []
    assert not env.spies.lock.locked()


def test_delete_is_atomic_when_the_account_delete_fails(env):
    """Alias e conto in una sola transazione: se la cancellazione del conto fallisce, gli alias
    gia' cancellati tornano al loro posto."""
    account_id = seed_account(env, "Vuoto")
    seed_alias(env, "v1", account_id)
    seed_alias(env, "v2", account_id)
    with env.engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TRIGGER block_account_delete BEFORE DELETE ON accounts "
            "BEGIN SELECT RAISE(ABORT, 'boom-interno'); END"
        )
    before = snapshot(env)

    resp = confirmed_delete(env, account_id)

    assert resp.status_code == 500
    assert "boom-interno" not in resp.text
    assert snapshot(env) == before
    assert env.spies.refresh_calls == []
    assert not env.spies.lock.locked()

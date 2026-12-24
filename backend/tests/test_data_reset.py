"""Test T6 (data-ops, ADR-0038 p.2, 4-8): azzeramento dei dati (`POST /data/reset`).

L'infrastruttura (spy sul lock e sul refresh, `build_env`, fixture `env`/`fts_env`, controllo
"nessun path nelle risposte") e' quella di `test_data_months.py`: qui si importa, non si ricopia.
Stessi due tipi di engine:

- `env`: SQLite in-memory con `create_all()`, senza trigger FTS ne' FK. Forma delle risposte, guardie,
  errori, spy, re-import con alias.
- `fts_env`: file su `tmp_path` migrato a head (`fts_engine`, conftest). Indice FTS, `sqlite_sequence`,
  `alembic_version`, ordine degli statement, replica dopo il commit.

Per l'ordine delle FK serve un engine con `PRAGMA foreign_keys=ON` (`fk_env`): ne' `env` ne'
`fts_engine` lo accendono. Backup sempre finto (`fake_backup`), mai file veri su disco. L'interleaving
con l'import usa l'harness di `test_writer_section.py` (nessuna `sleep`).
"""
from __future__ import annotations

import re
import threading
from datetime import date as date_type, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.exc import IntegrityError

import app.models  # noqa: F401 — registra i modelli in Base.metadata
from app import maintenance
from app.db import Base, get_session
from app.ingestion.reconciliation import compute_hash_dedup
from app.models import (
    Account,
    AccountAlias,
    Category,
    CategoryMap,
    CategoryPending,
    ChatMessage,
    ChatSession,
    ImportBatch,
    SavingsGoal,
    Settings,
    Transaction,
)
from app.routers import imports as imports_router
from conftest import FAKE_BACKUP_TIMESTAMP
from test_data_months import (  # noqa: F401 — `env`, `fts_env`, `spies` sono fixture
    assert_no_internal_path,
    build_app,
    build_env,
    env,
    fts_env,
    spies,
)
from test_writer_section import XLSX_UPLOAD, ContendedLock, wal  # noqa: F401 — `wal` e' una fixture

RESET_TABLE_ORDER = ["transactions", "import_batches", "category_map", "category_pending", "categories"]
RESET_MODELS = {
    "transactions": Transaction,
    "import_batches": ImportBatch,
    "category_map": CategoryMap,
    "category_pending": CategoryPending,
    "categories": Category,
}


# --------------------------------------------------------------------------------------
# Infrastruttura
# --------------------------------------------------------------------------------------


@pytest.fixture
def fk_env(tmp_path, fake_backup, spies):
    """File su `tmp_path` con `create_all()` e `PRAGMA foreign_keys=ON` su OGNI connessione."""
    engine = create_engine(
        f"sqlite:///{tmp_path / 'fk.db'}", connect_args={"check_same_thread": False}, future=True
    )

    @event.listens_for(engine, "connect")
    def _foreign_keys_on(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    try:
        yield build_env(engine, fake_backup, spies)
    finally:
        engine.dispose()


def reset(env, body: dict | None):
    if body is None:
        resp = env.client.post("/data/reset")
    else:
        resp = env.client.post("/data/reset", json=body)
    assert_no_internal_path(resp)
    return resp


def confirmed_reset(env):
    return reset(env, {"confirm": True, "confirm_text": "AZZERA"})


def seed_data(env, *, with_comments: bool = False) -> None:
    """Un archivio completo: conti con alias, impostazioni, chat, e le cinque tabelle da azzerare
    popolate e legate fra loro (transazioni -> batch e categorie, mappa -> categorie)."""
    with env.Session() as session:
        principale = Account(name="principale", display_name="Corrente")
        risparmio = Account(name="Risparmio", display_name=None)
        session.add_all([principale, risparmio])
        session.flush()
        session.add_all(
            [
                AccountAlias(alias="Vecchio conto", account_id=risparmio.id),
                AccountAlias(alias="Altro nome", account_id=risparmio.id),
                Settings(key="theme", value="dark"),
                Settings(key="locale", value="it"),
            ]
        )
        session.add(
            SavingsGoal(title="Obiettivo di prova", target_amount=1000.0, start_date=date_type(2026, 1, 1))
        )
        chat = ChatSession(title="Spese di marzo")
        session.add(chat)
        session.flush()
        session.add_all(
            [
                ChatMessage(session_id=chat.id, role="user", content="Quanto ho speso?"),
                ChatMessage(session_id=chat.id, role="assistant", content="Cento euro."),
            ]
        )
        alimentari, trasporti = Category(name="Alimentari"), Category(name="Trasporti")
        batch = ImportBatch(source="my_finance", filename="export.xlsx", row_count=3)
        session.add_all([alimentari, trasporti, batch])
        session.flush()
        session.add_all(
            [
                CategoryMap(source="my_finance", source_name="Cibo", category_id=alimentari.id),
                CategoryMap(source="my_finance", source_name="Auto", category_id=trasporti.id),
                CategoryPending(source="my_finance", source_name="Sconosciuta"),
            ]
        )
        for i in range(3):
            date = datetime(2026, 3, 10 + i)
            session.add(
                Transaction(
                    date=date, amount=10.0 + i, currency="EUR", type="expense",
                    category_id=alimentari.id if i < 2 else trasporti.id,
                    category_raw="Alimentari", account="principale" if i < 2 else "Risparmio",
                    comment="reset-alfa" if with_comments else None, tag=None,
                    source="my_finance", import_batch_id=batch.id,
                    hash_dedup=f"reset-{i}",
                )
            )
        session.commit()


def table_counts(env) -> dict[str, int]:
    with env.Session() as session:
        return {
            name: session.scalar(select(func.count()).select_from(model))
            for name, model in RESET_MODELS.items()
        }


def reset_tables_state(env) -> dict[str, list[tuple]]:
    """Il contenuto delle cinque tabelle da azzerare, per dire 'nulla e' cambiato'."""
    with env.Session() as session:
        return {
            "transactions": [(t.id, t.hash_dedup, t.category_id) for t in session.scalars(select(Transaction))],
            "import_batches": [(b.id, b.filename) for b in session.scalars(select(ImportBatch))],
            "category_map": [(m.id, m.source_name) for m in session.scalars(select(CategoryMap))],
            "category_pending": [(p.id, p.source_name) for p in session.scalars(select(CategoryPending))],
            "categories": [(c.id, c.name) for c in session.scalars(select(Category))],
        }


def kept_state(env) -> dict[str, list[tuple]]:
    """Cio' che l'azzeramento NON deve toccare: conti, alias, impostazioni, chat."""
    with env.Session() as session:
        return {
            "accounts": [
                (a.id, a.name, a.display_name) for a in session.scalars(select(Account).order_by(Account.id))
            ],
            "account_aliases": [
                (a.id, a.alias, a.account_id, a.created_at)
                for a in session.scalars(select(AccountAlias).order_by(AccountAlias.id))
            ],
            "settings": [(s.key, s.value) for s in session.scalars(select(Settings).order_by(Settings.key))],
            "chat_sessions": [
                (c.id, c.title, c.created_at, c.updated_at)
                for c in session.scalars(select(ChatSession).order_by(ChatSession.id))
            ],
            "chat_messages": [
                (m.id, m.session_id, m.role, m.content)
                for m in session.scalars(select(ChatMessage).order_by(ChatMessage.id))
            ],
            "savings_goals": [
                (g.id, g.title, g.target_amount, g.start_date, g.due_date)
                for g in session.scalars(select(SavingsGoal).order_by(SavingsGoal.id))
            ],
        }


def assert_nothing_happened(env, before: dict, kept_before: dict) -> None:
    assert reset_tables_state(env) == before
    assert kept_state(env) == kept_before
    assert env.backup.calls == []
    assert env.spies.refresh_calls == []
    assert not env.spies.lock.locked()


# --------------------------------------------------------------------------------------
# Conferma (400): sempre prima del lock, mai un backup
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        None,
        {},
        {"confirm": True},  # senza testo
        {"confirm": True, "confirm_text": None},
        {"confirm": True, "confirm_text": ""},
        {"confirm_text": "AZZERA"},  # senza `confirm`
        {"confirm": False, "confirm_text": "AZZERA"},
        {"confirm": True, "confirm_text": "azzera"},
        {"confirm": True, "confirm_text": "Azzera"},
        {"confirm": True, "confirm_text": " AZZERA"},
        {"confirm": True, "confirm_text": "AZZERA "},
        {"confirm": True, "confirm_text": "AZZERA\n"},
        {"confirm": True, "confirm_text": "AZZERAA"},
        {"confirm": True, "confirm_text": "ZERA"},
    ],
)
def test_reset_without_exact_confirmation_is_400_and_changes_nothing(env, body):
    seed_data(env)
    before, kept_before = reset_tables_state(env), kept_state(env)

    resp = reset(env, body)

    assert resp.status_code == 400
    assert env.spies.lock.entered == 0  # i controlli sulla richiesta stanno prima della sezione
    assert_nothing_happened(env, before, kept_before)


# --------------------------------------------------------------------------------------
# Percorso felice
# --------------------------------------------------------------------------------------


def test_reset_empties_the_five_tables_and_answers_counts_and_backup_timestamp(env):
    seed_data(env)
    assert all(count > 0 for count in table_counts(env).values())

    resp = confirmed_reset(env)

    assert resp.status_code == 200
    assert resp.json() == {  # nient'altro nel body
        "deleted": {
            "transactions": 3,
            "import_batches": 1,
            "category_map": 2,
            "category_pending": 1,
            "categories": 2,
        },
        "backup_timestamp": FAKE_BACKUP_TIMESTAMP,
    }
    assert list(resp.json()["deleted"]) == RESET_TABLE_ORDER
    assert table_counts(env) == {name: 0 for name in RESET_TABLE_ORDER}
    assert len(env.backup.calls) == 1
    assert env.spies.refresh_calls == [1]
    assert env.spies.lock.entered == 1
    assert not env.spies.lock.locked()


def test_reset_on_an_empty_database_is_200_with_zero_counts(env):
    resp = confirmed_reset(env)

    assert resp.status_code == 200
    assert resp.json() == {
        "deleted": {name: 0 for name in RESET_TABLE_ORDER},
        "backup_timestamp": FAKE_BACKUP_TIMESTAMP,
    }
    assert len(env.backup.calls) == 1


def test_reset_keeps_accounts_aliases_settings_and_chat(env):
    seed_data(env)
    kept_before = kept_state(env)
    assert all(kept_before.values())  # il seme ha davvero righe in ognuna delle cinque tabelle conservate

    assert confirmed_reset(env).status_code == 200

    assert kept_state(env) == kept_before  # id, nomi, `display_name`, `created_at`: tutto com'era
    assert [name for _id, name, _display in kept_state(env)["accounts"]] == ["principale", "Risparmio"]
    assert [display for _id, _name, display in kept_state(env)["accounts"]] == ["Corrente", None]


def test_reset_keeps_savings_goals(env):
    seed_data(env)
    with env.Session() as session:
        assert session.scalar(select(func.count()).select_from(SavingsGoal)) == 1

    assert confirmed_reset(env).status_code == 200

    with env.Session() as session:
        assert session.scalar(select(func.count()).select_from(SavingsGoal)) == 1
        assert session.scalars(select(SavingsGoal.title)).one() == "Obiettivo di prova"


def test_reset_response_never_carries_paths_or_exception_text(env):
    seed_data(env)

    resp = confirmed_reset(env)

    assert resp.status_code == 200
    assert set(resp.json()) == {"deleted", "backup_timestamp"}


# --------------------------------------------------------------------------------------
# Indice FTS, `sqlite_sequence`, `alembic_version` (schema migrato a head)
# --------------------------------------------------------------------------------------


def _fetch(env, sql: str) -> list[tuple]:
    with env.engine.connect() as conn:
        return [tuple(row) for row in conn.execute(text(sql)).all()]


def test_reset_leaves_sqlite_sequence_and_alembic_version_untouched(fts_env):
    seed_data(fts_env)
    sequences_before = _fetch(fts_env, "SELECT name, seq FROM sqlite_sequence ORDER BY name")
    version_before = _fetch(fts_env, "SELECT version_num FROM alembic_version")
    assert sequences_before  # `chat_sessions` e' AUTOINCREMENT e ha una riga: il confronto non e' vuoto
    assert len(version_before) == 1

    assert confirmed_reset(fts_env).status_code == 200

    assert _fetch(fts_env, "SELECT name, seq FROM sqlite_sequence ORDER BY name") == sequences_before
    assert _fetch(fts_env, "SELECT version_num FROM alembic_version") == version_before


def test_reset_keeps_the_fts_index_aligned_nothing_matches_and_integrity_check_passes(fts_env):
    seed_data(fts_env, with_comments=True)
    assert _fetch(fts_env, "SELECT COUNT(*) FROM transactions_fts WHERE transactions_fts MATCH 'reset'")[0][0] == 3

    assert confirmed_reset(fts_env).status_code == 200

    assert _fetch(fts_env, "SELECT COUNT(*) FROM transactions_fts WHERE transactions_fts MATCH 'reset'")[0][0] == 0
    with fts_env.engine.begin() as conn:
        conn.execute(text("INSERT INTO transactions_fts(transactions_fts) VALUES ('integrity-check')"))
        # con `rank = 1` confronta anche l'indice con la content table
        conn.execute(text("INSERT INTO transactions_fts(transactions_fts, rank) VALUES ('integrity-check', 1)"))


def test_reset_refreshes_replica_only_after_the_commit(fts_env, monkeypatch):
    """Il refresh parte a commit avvenuto: lo si verifica leggendo da una SECONDA connessione nel
    momento in cui viene chiamato (un commit mancante lascerebbe le righe)."""
    seed_data(fts_env)
    seen: list[dict[str, int]] = []

    def _refresh():
        with fts_env.engine.connect() as conn:
            seen.append(
                {
                    name: conn.execute(text(f"SELECT COUNT(*) FROM {name}")).scalar_one()
                    for name in RESET_TABLE_ORDER
                }
            )

    monkeypatch.setattr(maintenance, "refresh_replica_best_effort", _refresh)

    assert confirmed_reset(fts_env).status_code == 200

    assert seen == [{name: 0 for name in RESET_TABLE_ORDER}]


# --------------------------------------------------------------------------------------
# Backup preventivo e ordine degli statement
# --------------------------------------------------------------------------------------


def test_reset_takes_the_backup_before_any_delete_and_deletes_children_before_parents(fts_env, monkeypatch):
    """Una lista d'ordine condivisa fra il backup finto e un listener sugli statement dell'engine:
    prima il backup, poi un DELETE per tabella, figli prima dei padri."""
    seed_data(fts_env)
    order: list[str] = []
    seen: list[dict[str, int]] = []

    @event.listens_for(fts_env.engine, "before_cursor_execute")
    def _record(_conn, _cursor, statement, _params, _context, _executemany):
        found = re.match(r"\s*DELETE FROM (\w+)", statement, re.IGNORECASE)
        if found:
            order.append(f"delete:{found.group(1)}")

    def _create_backup(engine, source_db_path, dest_dir):
        order.append("backup")
        with engine.connect() as conn:  # stato PRECEDENTE: nulla e' ancora stato cancellato
            seen.append(
                {
                    name: conn.execute(text(f"SELECT COUNT(*) FROM {name}")).scalar_one()
                    for name in RESET_TABLE_ORDER
                }
            )
        return SimpleNamespace(timestamp=FAKE_BACKUP_TIMESTAMP)

    monkeypatch.setattr(maintenance, "create_backup", _create_backup)

    assert confirmed_reset(fts_env).status_code == 200

    assert order == ["backup"] + [f"delete:{name}" for name in RESET_TABLE_ORDER]
    assert seen == [
        {"transactions": 3, "import_batches": 1, "category_map": 2, "category_pending": 1, "categories": 2}
    ]


def test_reset_with_failing_backup_returns_500_and_deletes_nothing(env, monkeypatch):
    seed_data(env)
    before, kept_before = reset_tables_state(env), kept_state(env)

    def _boom(engine, source_db_path, dest_dir):
        raise OSError(f"disco pieno: {dest_dir}\\portfolio_backup_x.db")

    monkeypatch.setattr(maintenance, "create_backup", _boom)

    resp = confirmed_reset(env)

    assert resp.status_code == 500
    assert "disco pieno" not in resp.text  # ne' il testo dell'eccezione ne' il path
    assert reset_tables_state(env) == before
    assert kept_state(env) == kept_before
    assert env.spies.refresh_calls == []
    assert env.spies.lock.entered == 1
    assert not env.spies.lock.locked()


def test_reset_is_atomic_when_a_statement_fails(env):
    """L'ultimo DELETE (`categories`) fallisce: le righe gia' cancellate (transazioni, batch, mappa,
    pending) tornano tutte, nessuna replica, 500 a messaggio fisso. E' la prova della UNICA
    transazione."""
    seed_data(env)
    with env.engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TRIGGER block_category_delete BEFORE DELETE ON categories "
            "BEGIN SELECT RAISE(ABORT, 'boom-interno'); END"
        )
    before, kept_before = reset_tables_state(env), kept_state(env)

    resp = confirmed_reset(env)

    assert resp.status_code == 500
    assert "boom-interno" not in resp.text
    assert reset_tables_state(env) == before
    assert kept_state(env) == kept_before
    assert env.spies.refresh_calls == []
    assert not env.spies.lock.locked()


# --------------------------------------------------------------------------------------
# Chiavi esterne attive
# --------------------------------------------------------------------------------------


def test_reset_respects_foreign_keys_children_first_and_leaves_no_violation(fk_env):
    with fk_env.engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar_one() == 1  # il motore le fa rispettare
    seed_data(fk_env)
    # Le FK sono davvero attive: cancellare un padre con figli vivi e' un errore, non un no-op.
    with pytest.raises(IntegrityError):
        with fk_env.engine.begin() as conn:
            conn.execute(text("DELETE FROM categories"))
    assert table_counts(fk_env)["categories"] == 2
    kept_before = kept_state(fk_env)

    resp = confirmed_reset(fk_env)

    assert resp.status_code == 200, resp.text
    assert table_counts(fk_env) == {name: 0 for name in RESET_TABLE_ORDER}
    with fk_env.engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_key_check")).all() == []
    assert kept_state(fk_env) == kept_before  # `account_aliases` -> `accounts` e chat intatte


# --------------------------------------------------------------------------------------
# Dopo l'azzeramento gli alias servono ancora
# --------------------------------------------------------------------------------------


def test_import_after_reset_with_an_alias_name_lands_on_the_canonical_account(env, monkeypatch):
    seed_data(env)
    assert confirmed_reset(env).status_code == 200
    assert table_counts(env)["transactions"] == 0
    rows = [
        {
            "date": datetime(2026, 4, 2), "amount": 42.0, "currency": "EUR", "type": "expense",
            "category_raw": "Alimentari", "account_raw": "Vecchio conto", "comment": None, "tag": None,
        }
    ]
    monkeypatch.setattr(imports_router, "parse_my_finance_xlsx", lambda _f: (list(rows), 0))
    monkeypatch.setattr(imports_router, "validate_my_finance_xlsx", lambda _f: [])  # parser finto: i byte non sono un xlsx

    resp = env.client.post("/import/my-finance", files={"file": XLSX_UPLOAD})

    assert resp.status_code == 200, resp.text
    assert resp.json()["imported"] == 1
    with env.Session() as session:
        transaction = session.scalars(select(Transaction)).one()
        assert transaction.account == "Risparmio"  # il canonico, non il nome vecchio
        # l'hash e' quello del nome RAW del file (ADR-0039 p.3-4)
        assert transaction.hash_dedup == compute_hash_dedup(
            datetime(2026, 4, 2), 42.0, "Alimentari", "Vecchio conto", "expense"
        )
        # nessun conto "Vecchio conto" ricreato: gli alias hanno risolto, i conti sono ancora due
        assert sorted(session.scalars(select(Account.name))) == ["Risparmio", "principale"]
        assert sorted(session.scalars(select(AccountAlias.alias))) == ["Altro nome", "Vecchio conto"]


# --------------------------------------------------------------------------------------
# Interleaving con l'import (R1): l'azzeramento non si infila fra le letture e le scritture
# --------------------------------------------------------------------------------------


def test_reset_cannot_slip_between_the_import_reads_and_its_writes(wal, fake_backup, monkeypatch):
    """L'import legge gli hash gia' presenti, l'azzeramento parte nel frattempo, l'import scrive 3
    righe nuove.

    Con la sezione l'azzeramento trova il lock di processo occupato e aspetta l'import: poi cancella
    tutto, righe appena importate comprese (`deleted.transactions == 5`, non 2). Senza sezione (rosso)
    l'azzeramento non aspetta il lock di processo: l'import tiene gia' il lock di scrittura di SQLite
    (`BEGIN IMMEDIATE`) ed e' in pausa, quindi il DELETE vi sbatte e, dopo il timeout di SQLite
    (~5 s), risponde 500: il test fissa l'esclusione (l'azzeramento non ha risposta finche' l'import
    non e' finito). Deterministico, senza `sleep`."""
    with wal.Session() as session:
        session.add_all(
            [
                Category(name="Alimentari"),
                Account(name="principale"),
                ImportBatch(source="my_finance", filename="vecchio.xlsx", row_count=2),
            ]
        )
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

    settled = threading.Event()  # "l'azzeramento e' finito" oppure "ha trovato il lock occupato"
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

    def do_reset() -> None:
        try:
            results["reset"] = build_client().post(
                "/data/reset", json={"confirm": True, "confirm_text": "AZZERA"}
            )
        finally:
            settled.set()

    import_thread = threading.Thread(target=do_import)
    reset_thread = threading.Thread(target=do_reset)
    import_thread.start()
    assert read_done.wait(30)
    reset_thread.start()
    assert settled.wait(30)
    # rosso: l'azzeramento ha gia' una risposta; verde: ha trovato il lock occupato e aspetta
    # l'import, fermo nell'acquisizione.
    assert "reset" not in results
    proceed.set()
    import_thread.join(60)
    reset_thread.join(60)
    assert not import_thread.is_alive() and not reset_thread.is_alive()

    assert results["import"].status_code == 200, results["import"].text
    assert results["import"].json()["imported"] == 3
    assert results["reset"].status_code == 200, results["reset"].text
    deleted = results["reset"].json()["deleted"]
    assert deleted["transactions"] == 5  # anche le 3 righe appena importate
    assert deleted["import_batches"] == 2  # quello vecchio e quello dell'import
    assert len(fake_backup.calls) == 1
    assert refresh_calls == [1, 1]  # quello dell'import e quello dell'azzeramento
    with wal.Session() as session:
        for model in RESET_MODELS.values():
            assert session.scalar(select(func.count()).select_from(model)) == 0
        assert session.scalars(select(Account.name)).all() == ["principale"]
    assert not maintenance.lock.locked()

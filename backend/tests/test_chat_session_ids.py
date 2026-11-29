"""`chat_sessions` con AUTOINCREMENT (revision 0007, ADR-0037) e FK governate in `env.py`.

Cinque gruppi, tutti su DB di scratch in `tmp_path` (mai `data/portfolio.db` per scrivere):
- rosso->verde (falliscono senza 0007): id non riusato, upgrade da 0006 con dati, downgrade;
- non-regressione / caratterizzazione (verdi anche a 0006): schema di `chat_sessions`
  invariato salvo AUTOINCREMENT, canary dei trigger FTS, limite dichiarato di ADR-0037 p.5;
- percorso reale delle FK (ADR-0037 p.3): restore via `upgrade_schema_to_head()`, upgrade su
  una connessione con FK accese, stato del chiamante invariato, connessione gia' in
  transazione -> errore esplicito;
- tabella temporanea orfana (ADR-0037 p.3): il CREATE della tmp della batch gira in
  autocommit e sopravvive a un fallimento a meta'; vuota -> rimossa e la migration riesce
  (upgrade e downgrade), con righe -> errore esplicito e nulla toccato;
- `foreign_key_check` condizionato (debito 16): gira solo se il run ha applicato migration.
  DB gia' a head con un riferimento pendente preesistente -> upgrade riuscito e DB intatto;
  migration applicata su un DB con pendenti -> errore con tabella e conteggio, senza valori;
  stato FK del chiamante invariato in entrambi i casi.

Le migration dei gruppi 1, 2 e 4 passano per `run_alembic_upgrade` di `conftest.py`
(EnvironmentContext proprio, FK spente perche' `create_engine` nudo); quelle del terzo per
`alembic/env.py`, l'unico punto in cui le FK sono governate. Il quinto prepara i DB con
`run_alembic_upgrade` e mette alla prova solo l'upgrade successivo, via `alembic/env.py`:
`run_alembic_upgrade` non esegue `env.py` e quindi non vedrebbe mai il check.
"""
import re
import sqlite3
from pathlib import Path

import pytest
import sqlalchemy
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event, text

from app.backup import _alembic_config, upgrade_schema_to_head
from app.config import settings
from conftest import BACKEND_DIR, run_alembic_downgrade, run_alembic_upgrade

TRIGGER_NAMES = [
    "trg_transactions_fts_delete",
    "trg_transactions_fts_insert",
    "trg_transactions_fts_update",
]
_REAL_DB_PATH = BACKEND_DIR.parent / "data" / "portfolio.db"


# --- helper -----------------------------------------------------------------------------


def _url(db_path) -> str:
    return f"sqlite:///{db_path}"


def _raw_pragma(conn, statement: str) -> list:
    """PRAGMA sul cursore DBAPI grezzo: non fa autobegin lato SQLAlchemy. Una lettura via
    `conn.execute` lascerebbe la connessione "in transazione" e Alembic, ricevendola, non
    committerebbe le migration (le tratterebbe come transazione del chiamante)."""
    cursor = conn.connection.cursor()
    try:
        cursor.execute(statement)
        return cursor.fetchall()
    finally:
        cursor.close()


def _foreign_keys(conn) -> int:
    return _raw_pragma(conn, "PRAGMA foreign_keys")[0][0]


def _engine_with_fk(db_path, *, on: bool):
    """Engine con `PRAGMA foreign_keys` impostato a ogni connect, stesso schema di
    `app/db.py` (listener sull'istanza)."""
    engine = create_engine(_url(db_path), future=True)
    value = "ON" if on else "OFF"

    @event.listens_for(engine, "connect")
    def _set_fk(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute(f"PRAGMA foreign_keys={value}")
        cursor.close()

    return engine


def _new_session(conn, title: str) -> int:
    conn.execute(
        text(
            "INSERT INTO chat_sessions (title, created_at, updated_at) "
            "VALUES (:t, '2026-01-01 10:00:00', '2026-01-01 10:00:00')"
        ),
        {"t": title},
    )
    return conn.execute(text("SELECT id FROM chat_sessions WHERE title = :t"), {"t": title}).scalar_one()


def _seed_chat(conn, sessions: int = 3, messages_per_session: int = 2) -> None:
    for n in range(1, sessions + 1):
        session_id = _new_session(conn, f"sessione {n}")
        for m in range(messages_per_session):
            conn.execute(
                text(
                    "INSERT INTO chat_messages (session_id, role, content, created_at) "
                    "VALUES (:sid, :role, :content, '2026-01-01 10:00:00')"
                ),
                {"sid": session_id, "role": "user" if m % 2 == 0 else "assistant", "content": f"messaggio {n}.{m}"},
            )


def _delete_session(conn, session_id: int) -> None:
    """Come il router: messaggi cancellati esplicitamente, non affidati alla cascata."""
    conn.execute(text("DELETE FROM chat_messages WHERE session_id = :sid"), {"sid": session_id})
    conn.execute(text("DELETE FROM chat_sessions WHERE id = :sid"), {"sid": session_id})


def _sessions(conn) -> list:
    return [tuple(r) for r in conn.execute(text("SELECT id, title FROM chat_sessions ORDER BY id"))]


def _messages(conn) -> list:
    rows = conn.execute(text("SELECT id, session_id, role, content FROM chat_messages ORDER BY id"))
    return [tuple(r) for r in rows]


def _sequence(conn):
    return conn.execute(text("SELECT seq FROM sqlite_sequence WHERE name = 'chat_sessions'")).scalar_one_or_none()


def _version(conn) -> str:
    return conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


def _table_sql(conn) -> str:
    return conn.execute(
        text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'chat_sessions'")
    ).scalar_one()


def _scratch_db_at_0006(tmp_path: Path, name: str = "scratch.db", **seed) -> Path:
    """File SQLite in `tmp_path` migrato a 0006 con sessioni e messaggi gia' committati."""
    db_path = tmp_path / name
    engine = create_engine(_url(db_path), future=True)
    try:
        with engine.connect() as conn:
            run_alembic_upgrade(conn, "0006")
            conn.commit()
        with engine.begin() as conn:
            _seed_chat(conn, **seed)
    finally:
        engine.dispose()
    return db_path


def _snapshot(db_path) -> tuple[list, list]:
    engine = create_engine(_url(db_path), future=True)
    try:
        with engine.connect() as conn:
            return _sessions(conn), _messages(conn)
    finally:
        engine.dispose()


def _forbid_own_engine(monkeypatch, tmp_path) -> list:
    """Per i test a connessione esterna: `settings.db_path` punta a un file esca in
    `tmp_path` e `engine_from_config` registra la chiamata e solleva. Se `env.py` ignorasse
    `config.attributes["connection"]` e costruisse il proprio engine (con FK spente), il
    test fallirebbe qui invece di passare per il motivo sbagliato."""
    monkeypatch.setattr(settings, "db_path", str(tmp_path / "esca_non_usare.db"))
    calls: list = []

    def _spy(configuration, *args, **kwargs):
        calls.append(configuration.get("sqlalchemy.url"))
        raise AssertionError("env.py ha ignorato la connessione esterna e ha creato un engine proprio")

    monkeypatch.setattr(sqlalchemy, "engine_from_config", _spy)
    return calls


def _upgrade_on(conn) -> None:
    """`alembic upgrade head` via `alembic/env.py` sulla connessione data
    (`config.attributes["connection"]`). Config senza `alembic.ini`, come il restore."""
    cfg = _alembic_config()
    cfg.attributes["connection"] = conn
    command.upgrade(cfg, "head")


# --- rosso -> verde ---------------------------------------------------------------------


def test_deleted_session_id_is_not_reused(fts_engine):
    """R->V 1: tre sessioni, cancellata la terza, la nuova prende 4 e non 3."""
    with fts_engine.begin() as conn:
        assert [_new_session(conn, f"s{n}") for n in (1, 2, 3)] == [1, 2, 3]
        _delete_session(conn, 3)
        assert _new_session(conn, "nuova") == 4


def test_upgrade_from_0006_keeps_messages_and_seeds_sequence(tmp_path):
    """R->V 2: DB a 0006 con sessioni e messaggi, poi upgrade head (lo stesso che riceve
    un backup 0006 restaurato, ADR-0037 p.4)."""
    db_path = _scratch_db_at_0006(tmp_path)
    sessions_before, messages_before = _snapshot(db_path)
    assert len(messages_before) == 6

    engine = create_engine(_url(db_path), future=True)
    try:
        with engine.connect() as conn:
            run_alembic_upgrade(conn)
            conn.commit()

        with engine.connect() as conn:
            assert _sessions(conn) == sessions_before
            assert _messages(conn) == messages_before
            fks = conn.exec_driver_sql("PRAGMA foreign_key_list(chat_messages)").all()
            # (table, from, to, on_delete)
            assert [(fk[2], fk[3], fk[4], fk[6]) for fk in fks] == [("chat_sessions", "session_id", "id", "CASCADE")]
            assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
            assert conn.exec_driver_sql("PRAGMA integrity_check").scalar() == "ok"
            max_id = conn.execute(text("SELECT MAX(id) FROM chat_sessions")).scalar_one()
            assert max_id == 3
            assert _sequence(conn) == max_id

            # una sessione cancellata DOPO l'upgrade non viene riusata
            _delete_session(conn, 3)
            assert _new_session(conn, "dopo l'upgrade") == 4
            conn.commit()
    finally:
        engine.dispose()


def test_downgrade_to_0006_drops_autoincrement_and_keeps_rows(tmp_path):
    """R->V 3: 0007 -> 0006 su DB scratch. Upgrade esplicito a "0007" (non "head"): prima
    che 0007 esista fallisce per il motivo giusto, e resta corretto se la head avanza."""
    db_path = tmp_path / "downgrade.db"
    engine = create_engine(_url(db_path), future=True)
    try:
        with engine.connect() as conn:
            run_alembic_upgrade(conn, "0007")
            conn.commit()
        with engine.begin() as conn:
            _seed_chat(conn)
        with engine.connect() as conn:
            assert "AUTOINCREMENT" in _table_sql(conn).upper()  # precondizione
            sessions_before, messages_before = _sessions(conn), _messages(conn)

        with engine.connect() as conn:
            run_alembic_downgrade(conn, "0006")
            conn.commit()

        with engine.connect() as conn:
            assert _version(conn) == "0006"
            assert "AUTOINCREMENT" not in _table_sql(conn).upper()
            # sqlite_sequence sopravvive (tabella interna, non si droppa) ma senza la riga
            assert _sequence(conn) is None
            assert _sessions(conn) == sessions_before
            assert _messages(conn) == messages_before
            assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
    finally:
        engine.dispose()


# --- non-regressione / caratterizzazione ------------------------------------------------


def _chat_sessions_shape(conn) -> tuple[list, list]:
    xinfo = [tuple(r) for r in conn.exec_driver_sql("PRAGMA table_xinfo(chat_sessions)").all()]
    triggers_and_indexes = [
        tuple(r)
        for r in conn.execute(
            text(
                "SELECT type, name, sql FROM sqlite_master "
                "WHERE tbl_name = 'chat_sessions' AND type IN ('index', 'trigger') ORDER BY type, name"
            )
        )
    ]
    return xinfo, triggers_and_indexes


def test_chat_sessions_shape_unchanged_except_autoincrement(tmp_path):
    """NR 1: colonne (nome, tipo, notnull, default, posizione nella PK, hidden) e insieme
    di trigger/indici di `chat_sessions` identici prima e dopo l'upgrade.

    Il `sql` della tabella in `sqlite_master` NON si confronta per uguaglianza testuale
    meno la parola chiave: SQLAlchemy con `sqlite_autoincrement` sposta la PK inline
    (`id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT` invece di `PRIMARY KEY (id)` in coda)
    e il RENAME della batch riscrive il nome quotato. Lo schema effettivo lo porta
    `table_xinfo`; sul `sql` si verifica solo la parola chiave, assente prima e presente
    dopo."""
    db_path = _scratch_db_at_0006(tmp_path)
    engine = create_engine(_url(db_path), future=True)
    try:
        with engine.connect() as conn:
            xinfo_before, objects_before = _chat_sessions_shape(conn)
            assert "AUTOINCREMENT" not in _table_sql(conn).upper()
        with engine.connect() as conn:
            run_alembic_upgrade(conn)
            conn.commit()
        with engine.connect() as conn:
            xinfo_after, objects_after = _chat_sessions_shape(conn)
            assert "AUTOINCREMENT" in _table_sql(conn).upper()
    finally:
        engine.dispose()

    assert [row[1] for row in xinfo_before] == ["id", "title", "created_at", "updated_at"]  # non vuoto per sbaglio
    assert xinfo_after == xinfo_before
    assert objects_after == objects_before


def _match_count(conn, term: str) -> int:
    return conn.execute(
        text("SELECT COUNT(*) FROM transactions_fts WHERE transactions_fts MATCH :term"), {"term": term}
    ).scalar_one()


def test_fts_triggers_survive_upgrade_to_head(tmp_path):
    """NR 2: canary FTS (stesso criterio di `test_fts_triggers.py`, che resta intatto):
    la batch di 0007 tocca solo `chat_sessions`, i 3 trigger su `transactions` restano e
    INSERT/UPDATE/DELETE si riflettono in `transactions_fts`."""
    db_path = _scratch_db_at_0006(tmp_path)
    engine = create_engine(_url(db_path), future=True)
    try:
        with engine.connect() as conn:
            run_alembic_upgrade(conn)
            conn.commit()
        with engine.begin() as conn:
            names = conn.execute(
                text(
                    "SELECT name FROM sqlite_master WHERE type = 'trigger' "
                    "AND name LIKE 'trg_transactions_fts%' ORDER BY name"
                )
            ).scalars().all()
            assert names == TRIGGER_NAMES

            conn.execute(
                text(
                    "INSERT INTO transactions (date, amount, currency, type, category_raw, account, comment, source, hash_dedup) "
                    "VALUES ('2026-02-01', 5.0, 'EUR', 'expense', 'Spesa', 'principale', 'zafferano', 'manual', 'h-canary')"
                )
            )
            assert _match_count(conn, "zafferano") == 1
            conn.execute(text("UPDATE transactions SET comment = 'cardamomo' WHERE hash_dedup = 'h-canary'"))
            assert _match_count(conn, "zafferano") == 0
            assert _match_count(conn, "cardamomo") == 1
            conn.execute(text("DELETE FROM transactions WHERE hash_dedup = 'h-canary'"))
            assert _match_count(conn, "cardamomo") == 0
            conn.execute(text("INSERT INTO transactions_fts(transactions_fts, rank) VALUES ('integrity-check', 1)"))
    finally:
        engine.dispose()


def test_id_deleted_before_upgrade_is_reassigned_once(tmp_path):
    """NR 3 — limite dichiarato (ADR-0037 p.5): con la sessione 3 cancellata PRIMA
    dell'upgrade, `sqlite_sequence` nasce da MAX(id) presente (2) e la prima sessione
    nuova riprende l'id 3. Asserisce solo la ripresa singola: la chiusura della finestra
    la dimostrano gli altri test. Verde anche a 0006, dove il riuso e' la norma."""
    db_path = _scratch_db_at_0006(tmp_path)
    engine = create_engine(_url(db_path), future=True)
    try:
        with engine.begin() as conn:
            _delete_session(conn, 3)
        with engine.connect() as conn:
            run_alembic_upgrade(conn)
            conn.commit()
        with engine.begin() as conn:
            assert _new_session(conn, "prima dopo l'upgrade") == 3
    finally:
        engine.dispose()


# --- percorso reale delle FK (alembic/env.py) -------------------------------------------


def test_restore_path_upgrade_schema_to_head_on_scratch_db(tmp_path, monkeypatch):
    """FK (a): `upgrade_schema_to_head()` (ADR-0034, cio' che gira dopo
    `POST /backup/restore`) passa per `alembic/env.py`, che ricava l'URL da
    `settings.db_path` a ogni esecuzione: lo si punta al file di scratch.

    Gira sempre. Solo l'asserzione su mtime/size di `data/portfolio.db` dipende dalla
    presenza del file (CI, clone pulito: senza il file non ha oggetto). Lo spy su
    `engine_from_config` prova che l'URL risolto e' quello di scratch: mtime/size dicono
    che il DB vivo non e' cambiato, non che la migration sia finita dove doveva."""
    real_before = _REAL_DB_PATH.stat() if _REAL_DB_PATH.exists() else None

    db_path = _scratch_db_at_0006(tmp_path)
    sessions_before, messages_before = _snapshot(db_path)
    monkeypatch.setattr(settings, "db_path", str(db_path))

    urls: list = []
    original_engine_from_config = sqlalchemy.engine_from_config

    def _spy(configuration, *args, **kwargs):
        urls.append(configuration.get("sqlalchemy.url"))
        return original_engine_from_config(configuration, *args, **kwargs)

    # env.py esegue `from sqlalchemy import engine_from_config` a ogni esecuzione
    monkeypatch.setattr(sqlalchemy, "engine_from_config", _spy)

    assert upgrade_schema_to_head() == 2

    assert urls == [_url(db_path)]
    conn = sqlite3.connect(db_path)
    try:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone()[0] == _head_revision()
        assert [tuple(r) for r in conn.execute("SELECT id, title FROM chat_sessions ORDER BY id")] == sessions_before
        rows = conn.execute("SELECT id, session_id, role, content FROM chat_messages ORDER BY id").fetchall()
        assert [tuple(r) for r in rows] == messages_before
        max_id = conn.execute("SELECT MAX(id) FROM chat_sessions").fetchone()[0]
        seq = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'chat_sessions'").fetchone()[0]
        assert seq == max_id == 3
    finally:
        conn.close()

    if real_before is not None:
        real_after = _REAL_DB_PATH.stat()
        assert (real_after.st_size, real_after.st_mtime) == (real_before.st_size, real_before.st_mtime)


def test_upgrade_with_foreign_keys_on_keeps_messages(tmp_path, monkeypatch):
    """FK (b): connessione con `PRAGMA foreign_keys=ON` gia' attivo passata a `env.py`.
    Senza il rimedio, il DROP TABLE della batch di 0007 attiverebbe l'ON DELETE CASCADE e
    porterebbe via tutti i `chat_messages`."""
    db_path = _scratch_db_at_0006(tmp_path)
    sessions_before, messages_before = _snapshot(db_path)
    own_engine_calls = _forbid_own_engine(monkeypatch, tmp_path)

    engine = _engine_with_fk(db_path, on=True)
    try:
        with engine.connect() as conn:
            assert _foreign_keys(conn) == 1  # le FK sono davvero accese sulla connessione passata
            _upgrade_on(conn)
        with engine.connect() as conn:
            assert _version(conn) == _head_revision()
            assert "AUTOINCREMENT" in _table_sql(conn).upper()
            assert _sessions(conn) == sessions_before
            assert _messages(conn) == messages_before
            assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
    finally:
        engine.dispose()

    assert own_engine_calls == []  # la connessione passata e' stata usata davvero
    assert not (tmp_path / "esca_non_usare.db").exists()


@pytest.mark.parametrize("fk_on", [True, False], ids=["on-resta-on", "off-resta-off"])
def test_caller_foreign_keys_state_is_restored(tmp_path, monkeypatch, fk_on):
    """FK (c): dopo l'upgrade `PRAGMA foreign_keys` sulla connessione passata vale
    esattamente quello di prima. `env.py` ripristina lo stato letto, non forza ON."""
    db_path = _scratch_db_at_0006(tmp_path)
    own_engine_calls = _forbid_own_engine(monkeypatch, tmp_path)
    expected = 1 if fk_on else 0

    engine = _engine_with_fk(db_path, on=fk_on)
    try:
        with engine.connect() as conn:
            assert _foreign_keys(conn) == expected
            _upgrade_on(conn)
            assert _foreign_keys(conn) == expected
            assert _version(conn) == _head_revision()  # la migration e' girata davvero su questa connessione
    finally:
        engine.dispose()

    assert own_engine_calls == []


def test_connection_in_open_transaction_raises_before_migrating(tmp_path, monkeypatch):
    """FK (d): connessione esterna con FK accese e una transazione SQLite gia' aperta (DML
    non committata): `PRAGMA foreign_keys=OFF` e' un no-op, `env.py` lo rileva rileggendo
    il valore e solleva prima di avviare qualunque migration.

    La DML e' indispensabile: pysqlite (modalita' legacy) apre il BEGIN solo prima di
    INSERT/UPDATE/DELETE, quindi senza di essa il PRAGMA avrebbe effetto e il test sarebbe
    verde per il motivo sbagliato. Le asserzioni sui dati si fanno DENTRO la transazione,
    prima del rollback: dopo il rollback anche una cascata avvenuta sparirebbe."""
    db_path = _scratch_db_at_0006(tmp_path)
    setup_engine = create_engine(_url(db_path), future=True)
    try:
        with setup_engine.begin() as conn:
            conn.execute(text("CREATE TABLE _fk_probe (x INTEGER)"))
    finally:
        setup_engine.dispose()
    sessions_before, messages_before = _snapshot(db_path)
    own_engine_calls = _forbid_own_engine(monkeypatch, tmp_path)

    engine = _engine_with_fk(db_path, on=True)
    try:
        with engine.connect() as conn:
            conn.execute(text("INSERT INTO _fk_probe (x) VALUES (1)"))
            assert conn.connection.dbapi_connection.in_transaction  # BEGIN SQLite davvero aperto
            assert _foreign_keys(conn) == 1

            with pytest.raises(RuntimeError, match="foreign_keys=OFF non ha avuto effetto"):
                _upgrade_on(conn)

            assert _foreign_keys(conn) == 1
            assert _version(conn) == "0006"  # nessuna migration partita
            assert "AUTOINCREMENT" not in _table_sql(conn).upper()
            assert _sessions(conn) == sessions_before
            assert _messages(conn) == messages_before
            conn.rollback()

        with engine.connect() as conn:
            assert _messages(conn) == messages_before
            assert conn.execute(text("SELECT COUNT(*) FROM _fk_probe")).scalar_one() == 0
    finally:
        engine.dispose()

    assert own_engine_calls == []


# --- tabella temporanea orfana (preambolo di 0007) --------------------------------------

_TMP_TABLE = "_alembic_tmp_chat_sessions"


def _create_orphan_tmp(conn, *, autoincrement: bool, rows: tuple = ()) -> None:
    """Simula il residuo di un'esecuzione fallita a meta': la tmp con lo schema che le da'
    la batch (con AUTOINCREMENT in upgrade, senza in downgrade), committata da sola."""
    if autoincrement:
        columns = "id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT, "
        pk = ""
    else:
        columns = "id INTEGER NOT NULL, "
        pk = ", PRIMARY KEY (id)"
    conn.exec_driver_sql(
        f'CREATE TABLE "{_TMP_TABLE}" ({columns}title VARCHAR NOT NULL, '
        f"created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL{pk})"
    )
    for row_id, title in rows:
        conn.execute(
            text(
                f'INSERT INTO "{_TMP_TABLE}" (id, title, created_at, updated_at) '
                "VALUES (:id, :t, '2026-01-01 10:00:00', '2026-01-01 10:00:00')"
            ),
            {"id": row_id, "t": title},
        )


def _has_tmp(conn) -> bool:
    return bool(
        conn.execute(
            text("SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = :n"), {"n": _TMP_TABLE}
        ).scalar_one()
    )


def _tmp_rows(conn) -> list:
    return [tuple(r) for r in conn.execute(text(f'SELECT id, title FROM "{_TMP_TABLE}" ORDER BY id'))]


def test_upgrade_drops_empty_orphan_tmp_table(tmp_path):
    """Orfana (a): DB a 0006 con sessioni e messaggi piu' una tmp vuota rimasta da un
    tentativo fallito. Senza il preambolo la batch fallisce su "already exists" (e il
    container va in loop); con il preambolo la tmp sparisce e l'upgrade riesce."""
    db_path = _scratch_db_at_0006(tmp_path)
    engine = create_engine(_url(db_path), future=True)
    try:
        with engine.begin() as conn:
            _create_orphan_tmp(conn, autoincrement=True)
        with engine.connect() as conn:
            assert _has_tmp(conn) and _tmp_rows(conn) == []  # precondizione
            sessions_before, messages_before = _sessions(conn), _messages(conn)
        assert len(messages_before) == 6

        with engine.connect() as conn:
            run_alembic_upgrade(conn)
            conn.commit()

        with engine.connect() as conn:
            assert not _has_tmp(conn)
            assert "AUTOINCREMENT" in _table_sql(conn).upper()
            assert _sessions(conn) == sessions_before
            assert _messages(conn) == messages_before
            assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
            assert conn.exec_driver_sql("PRAGMA integrity_check").scalar() == "ok"
            assert _sequence(conn) == 3
    finally:
        engine.dispose()


def test_upgrade_refuses_non_empty_orphan_tmp_table(tmp_path):
    """Orfana (b): una tmp CON righe non e' il residuo vuoto del CREATE in autocommit e
    potrebbe contenere le uniche copie delle sessioni: niente DROP, errore esplicito.
    Si asserisce il messaggio della RuntimeError del preambolo: senza di esso l'errore
    sarebbe l'OperationalError "already exists" della batch e il test resterebbe rosso."""
    db_path = _scratch_db_at_0006(tmp_path)
    engine = create_engine(_url(db_path), future=True)
    try:
        with engine.begin() as conn:
            _create_orphan_tmp(conn, autoincrement=True, rows=((7, "copia unica"), (8, "altra copia")))
        with engine.connect() as conn:
            tmp_before = _tmp_rows(conn)
            sessions_before, messages_before = _sessions(conn), _messages(conn)
        assert tmp_before == [(7, "copia unica"), (8, "altra copia")]  # precondizione

        with engine.connect() as conn:
            with pytest.raises(
                RuntimeError, match=r"tabella temporanea residua _alembic_tmp_chat_sessions non e' vuota \(2 righe\)"
            ) as excinfo:
                run_alembic_upgrade(conn)
        assert "nessun DROP eseguito" in str(excinfo.value)
        assert "intervento manuale" in str(excinfo.value)

        with engine.connect() as conn:
            assert _tmp_rows(conn) == tmp_before
            assert _version(conn) == "0006"
            assert "AUTOINCREMENT" not in _table_sql(conn).upper()
            assert _sessions(conn) == sessions_before
            assert _messages(conn) == messages_before
    finally:
        engine.dispose()


def test_downgrade_drops_empty_orphan_tmp_table(tmp_path):
    """Orfana (c): stesso preambolo sul downgrade. DB a 0007 con dati e una tmp vuota
    senza AUTOINCREMENT (lo schema che le darebbe la batch del downgrade)."""
    db_path = tmp_path / "downgrade_orphan.db"
    engine = create_engine(_url(db_path), future=True)
    try:
        with engine.connect() as conn:
            run_alembic_upgrade(conn, "0007")
            conn.commit()
        with engine.begin() as conn:
            _seed_chat(conn)
            _create_orphan_tmp(conn, autoincrement=False)
        with engine.connect() as conn:
            assert _has_tmp(conn) and _tmp_rows(conn) == []  # precondizione
            sessions_before, messages_before = _sessions(conn), _messages(conn)

        with engine.connect() as conn:
            run_alembic_downgrade(conn, "0006")
            conn.commit()

        with engine.connect() as conn:
            assert not _has_tmp(conn)
            assert _version(conn) == "0006"
            assert "AUTOINCREMENT" not in _table_sql(conn).upper()
            assert _sessions(conn) == sessions_before
            assert _messages(conn) == messages_before
            assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
    finally:
        engine.dispose()


# --- foreign_key_check condizionato (debito 16) ----------------------------------------

# Valori distintivi delle righe pendenti: nessuno deve comparire nel messaggio d'errore.
_ORPHAN_MESSAGES = ((4242, 98765), (4243, 98766))  # (id in chat_messages, session_id inesistente)
_ORPHAN_MAP = (3131, 55555)  # (id in category_map, category_id inesistente)
_ORPHAN_CONTENT = "contenuto-orfano"
_ORPHAN_SOURCE_NAME = "nome-orfano"
_ORPHAN_CREATED_AT = "2025-12-31 23:59:58"


def _head_revision() -> str:
    """Head della catena (oggi 0008): i test restano validi quando la head avanza."""
    return ScriptDirectory.from_config(_alembic_config()).get_current_head()


def _scratch_db_at_head(tmp_path: Path, name: str = "head.db") -> Path:
    """Come `_scratch_db_at_0006`, ma migrato a head prima del seed."""
    db_path = tmp_path / name
    engine = create_engine(_url(db_path), future=True)
    try:
        with engine.connect() as conn:
            run_alembic_upgrade(conn)
            conn.commit()
        with engine.begin() as conn:
            _seed_chat(conn)
    finally:
        engine.dispose()
    return db_path


def _insert_dangling(db_path: Path, *, category_map: bool = False) -> None:
    """Riferimenti pendenti PREESISTENTI, non creati da alcuna migration: scritti con
    `sqlite3` grezzo, dove una connessione nuova ha `PRAGMA foreign_keys` = 0, quindi gli
    INSERT passano senza riga padre. Due `chat_messages` verso sessioni inesistenti e,
    a richiesta, una `category_map` verso una categoria inesistente."""
    conn = sqlite3.connect(db_path)
    try:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 0
        for message_id, session_id in _ORPHAN_MESSAGES:
            conn.execute(
                "INSERT INTO chat_messages (id, session_id, role, content, created_at) "
                "VALUES (?, ?, 'user', ?, ?)",
                (message_id, session_id, _ORPHAN_CONTENT, _ORPHAN_CREATED_AT),
            )
        if category_map:
            conn.execute(
                "INSERT INTO category_map (id, source, source_name, category_id) "
                "VALUES (?, 'my_finance', ?, ?)",
                (_ORPHAN_MAP[0], _ORPHAN_SOURCE_NAME, _ORPHAN_MAP[1]),
            )
        conn.commit()
        dangling = conn.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        conn.close()
    assert len(dangling) == len(_ORPHAN_MESSAGES) + (1 if category_map else 0)  # precondizione


def _file_state(db_path: Path) -> dict:
    """Fotografia logica del file via `sqlite3` grezzo (nessuna connessione SQLAlchemy
    resta aperta): versione, schema completo, righe delle tabelle con i pendenti,
    `sqlite_sequence` se esiste, esito di `foreign_key_check`."""
    queries = {
        "version": "SELECT version_num FROM alembic_version",
        "schema": "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name",
        "sessions": "SELECT * FROM chat_sessions ORDER BY id",
        "messages": "SELECT * FROM chat_messages ORDER BY id",
        "category_map": "SELECT * FROM category_map ORDER BY id",
        "dangling": "PRAGMA foreign_key_check",
    }
    conn = sqlite3.connect(db_path)
    try:
        state = {name: conn.execute(sql).fetchall() for name, sql in queries.items()}
        has_sequence = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_sequence'"
        ).fetchone()[0]
        state["sequence"] = (
            conn.execute("SELECT name, seq FROM sqlite_sequence ORDER BY name").fetchall() if has_sequence else None
        )
        return state
    finally:
        conn.close()


def _point_env_to(monkeypatch, db_path: Path) -> list:
    """Come in FK (a): `settings.db_path` sul file di scratch (env.py ne ricava l'URL a ogni
    esecuzione) e spy su `engine_from_config` che registra l'URL risolto e poi crea
    l'engine davvero. L'URL registrato prova che `env.py` e' girato, e sul file giusto."""
    monkeypatch.setattr(settings, "db_path", str(db_path))
    urls: list = []
    original_engine_from_config = sqlalchemy.engine_from_config

    def _spy(configuration, *args, **kwargs):
        urls.append(configuration.get("sqlalchemy.url"))
        return original_engine_from_config(configuration, *args, **kwargs)

    monkeypatch.setattr(sqlalchemy, "engine_from_config", _spy)
    return urls


def test_preexisting_dangling_reference_at_head_does_not_block_upgrade(tmp_path, monkeypatch):
    """Debito 16 (a), R->V: DB gia' a head con riferimenti pendenti preesistenti.
    `upgrade_schema_to_head()` e' lo stesso `alembic upgrade head` del CMD del container e
    del restore (ADR-0034): non c'e' nulla da applicare, quindi niente check, nessuna
    eccezione e DB identico (versione, schema, righe, `sqlite_sequence`, pendenti compresi:
    il check non li "ripara" ne' li tocca).

    Rosso sul codice precedente: il check girava a ogni esecuzione di `env.py` e sollevava
    RuntimeError (container in loop con `restart: unless-stopped`, 500 al restore)."""
    db_path = _scratch_db_at_head(tmp_path)
    _insert_dangling(db_path, category_map=True)
    before = _file_state(db_path)
    assert before["version"] == [(_head_revision(),)]  # precondizione: nulla da applicare
    urls = _point_env_to(monkeypatch, db_path)

    assert upgrade_schema_to_head() == 0

    assert urls == [_url(db_path)]  # env.py e' girato davvero, sul file di scratch
    assert _file_state(db_path) == before


def test_dangling_reference_after_applied_migration_fails_without_row_values(tmp_path, monkeypatch):
    """Debito 16 (b), R->V: DB a 0006 con riferimenti pendenti (due `chat_messages` verso
    sessioni inesistenti, una `category_map` verso una categoria inesistente). L'upgrade
    applica 0007, quindi il check gira e fallisce. Il messaggio nomina tabella, tabella
    padre e numero di righe per gruppo, MAI rowid ne' valori delle righe (CLAUDE.md
    regola 7).

    Rosso sul codice precedente: il messaggio riportava le tuple grezze di
    `foreign_key_check` (rowid compresi) e nessun conteggio per tabella."""
    db_path = _scratch_db_at_0006(tmp_path)
    _insert_dangling(db_path, category_map=True)
    sessions_before, messages_before = _snapshot(db_path)
    urls = _point_env_to(monkeypatch, db_path)

    with pytest.raises(RuntimeError, match="foreign_key_check non vuoto dopo le migration") as excinfo:
        upgrade_schema_to_head()

    message = str(excinfo.value)
    assert "chat_messages -> chat_sessions: 2 righe pendenti" in message
    assert "category_map -> categories: 1 riga pendente" in message
    forbidden = [str(value) for pair in (*_ORPHAN_MESSAGES, _ORPHAN_MAP) for value in pair]
    forbidden += [_ORPHAN_CONTENT, _ORPHAN_SOURCE_NAME, _ORPHAN_CREATED_AT, "my_finance"]
    for value in forbidden:
        assert value not in message, f"valore di una riga nel messaggio d'errore: {value!r}"
    # Gli unici numeri ammessi sono i conteggi: un rowid o un id di riga ne aggiungerebbe altri.
    assert sorted(re.findall(r"\d+", message)) == ["1", "2"]
    assert urls == [_url(db_path)]

    # Stato dopo il fallimento, ricavato dal sorgente (il main lo conferma eseguendo il test):
    # il check gira DOPO `run_migrations()` e su SQLite ogni step ha la propria transazione
    # (`transactional_ddl = False`), committata a fine step. Quindi la migration resta
    # applicata e la RuntimeError segnala i pendenti senza annullarla; i dati non cambiano.
    after = _file_state(db_path)
    assert after["version"] == [(_head_revision(),)]
    assert "AUTOINCREMENT" in next(row[3] for row in after["schema"] if row[1] == "chat_sessions").upper()
    assert len(after["dangling"]) == 3
    assert _snapshot(db_path) == (sessions_before, messages_before)

    # Conseguenza da conoscere: il segnale e' uno solo. Il rerun (riavvio del container,
    # senza migration da applicare) non ripete il check. Vale per il riavvio: un nuovo
    # restore dello stesso backup a 0006 ricopia il file e fallisce di nuovo ogni volta.
    assert upgrade_schema_to_head() == 0
    assert _file_state(db_path) == after


@pytest.mark.parametrize("fk_on", [True, False], ids=["on-resta-on", "off-resta-off"])
@pytest.mark.parametrize("scenario", ["head", "0006"], ids=["a-gia-a-head", "b-migration-applicata"])
def test_caller_foreign_keys_state_restored_with_dangling_reference(tmp_path, monkeypatch, scenario, fk_on):
    """Debito 16 (c): stato FK del chiamante invariato con riferimenti pendenti, sia quando
    il check non gira (DB gia' a head: upgrade riuscito) sia quando gira e solleva (DB a
    0006: il ripristino passa dal percorso d'errore). Stesso schema di FK (c): connessione
    esterna via `config.attributes["connection"]`, nessuna transazione aperta (la versione
    di partenza si legge dal file PRIMA di aprire la connessione: una `conn.execute` farebbe
    autobegin e Alembic tratterebbe la connessione come gia' in transazione)."""
    db_path = _scratch_db_at_head(tmp_path) if scenario == "head" else _scratch_db_at_0006(tmp_path)
    _insert_dangling(db_path)
    version_before = _file_state(db_path)["version"]
    own_engine_calls = _forbid_own_engine(monkeypatch, tmp_path)
    expected = 1 if fk_on else 0

    engine = _engine_with_fk(db_path, on=fk_on)
    try:
        with engine.connect() as conn:
            assert _foreign_keys(conn) == expected
            if scenario == "head":
                _upgrade_on(conn)  # nessuna migration da applicare -> nessun check
                assert _foreign_keys(conn) == expected
                assert [(_version(conn),)] == version_before
            else:
                with pytest.raises(RuntimeError, match="chat_messages -> chat_sessions: 2 righe pendenti"):
                    _upgrade_on(conn)
                assert _foreign_keys(conn) == expected
                assert _version(conn) == _head_revision()  # la migration e' girata su questa connessione
    finally:
        engine.dispose()

    assert own_engine_calls == []

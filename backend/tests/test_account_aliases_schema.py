"""Schema `account_aliases` (revision 0008, data-ops, ADR-0039 p.1-2).

Gira SEMPRE su un DB migrato per davvero con Alembic (fixture `fts_engine`, file su `tmp_path`):
un engine in-memory con `create_all()` non ha i trigger FTS ne' `PRAGMA foreign_keys`, quindi
non proverebbe la catena delle revision ne' la cintura `ON DELETE CASCADE`.
"""
import os
from datetime import datetime

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.models import AccountAlias
from conftest import BACKEND_DIR, run_alembic_downgrade, run_alembic_upgrade

FTS_TRIGGERS = [
    "trg_transactions_fts_delete",
    "trg_transactions_fts_insert",
    "trg_transactions_fts_update",
]


def _tables(conn) -> set[str]:
    rows = conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).all()
    return {r[0] for r in rows}


def _fts_triggers(conn) -> list[str]:
    rows = conn.execute(
        text("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'trg_transactions_fts_%' ORDER BY name")
    ).all()
    return [r[0] for r in rows]


def _version(conn) -> str:
    return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()


def _check_state(conn, aliases_present: bool) -> None:
    assert ("account_aliases" in _tables(conn)) is aliases_present
    assert _fts_triggers(conn) == FTS_TRIGGERS
    conn.execute(text("INSERT INTO transactions_fts(transactions_fts, rank) VALUES ('integrity-check', 1)"))


def _insert_account(conn, name: str) -> int:
    conn.execute(text("INSERT INTO accounts (name) VALUES (:n)"), {"n": name})
    return conn.execute(text("SELECT id FROM accounts WHERE name = :n"), {"n": name}).scalar()


def _insert_alias(conn, alias: str, account_id: int) -> None:
    conn.execute(
        text("INSERT INTO account_aliases (alias, account_id, created_at) VALUES (:a, :i, '2026-01-01 10:00:00')"),
        {"a": alias, "i": account_id},
    )


def _engine_with_fk(fts_engine):
    """Secondo engine sullo stesso file, con `PRAGMA foreign_keys=ON` acceso da listener a ogni
    connect (stesso schema di `app/db.py`): `fts_engine` da solo ha le FK spente."""
    engine = create_engine(fts_engine.url, future=True)

    @event.listens_for(engine, "connect")
    def _set_fk(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


def _script() -> ScriptDirectory:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return ScriptDirectory.from_config(cfg)


def test_alembic_chain_has_a_single_head():
    """Catena lineare: una sola head (`alembic heads` = una riga). Il numero della revision e il
    suo `down_revision` si fissano al merge, quindi qui non si confrontano con valori scritti."""
    heads = _script().get_heads()
    assert len(heads) == 1


def _base_revision() -> str:
    """Target del downgrade: `down_revision` della revision 0008 (account_aliases), letto dallo
    script. Non più la head: dalla 0009 in poi la head è successiva ad account_aliases."""
    script = _script()
    base = script.get_revision("0008").down_revision
    assert isinstance(base, str)  # catena lineare: un solo genitore
    return base


def test_round_trip_keeps_fts_triggers(fts_engine):
    head = _script().get_current_head()
    base = _base_revision()
    with fts_engine.connect() as conn:
        _check_state(conn, aliases_present=True)
        assert _version(conn) == head
        run_alembic_downgrade(conn, base)
        conn.commit()
        _check_state(conn, aliases_present=False)
        assert _version(conn) == base
        run_alembic_upgrade(conn)
        conn.commit()
        _check_state(conn, aliases_present=True)
        assert _version(conn) == head


def test_table_shape_matches_adr_0039(fts_engine):
    insp = inspect(fts_engine)
    columns = {c["name"]: c for c in insp.get_columns("account_aliases")}
    assert list(columns) == ["id", "alias", "account_id", "created_at"]
    assert columns["alias"]["nullable"] is False
    assert columns["account_id"]["nullable"] is False
    assert columns["created_at"]["nullable"] is False
    assert insp.get_pk_constraint("account_aliases")["constrained_columns"] == ["id"]
    uniques = [u["column_names"] for u in insp.get_unique_constraints("account_aliases")]
    assert ["alias"] in uniques
    (fk,) = insp.get_foreign_keys("account_aliases")
    assert fk["referred_table"] == "accounts"
    assert fk["constrained_columns"] == ["account_id"]
    assert fk["referred_columns"] == ["id"]
    assert fk["options"].get("ondelete") == "CASCADE"


def test_duplicate_alias_raises_integrity_error(fts_engine):
    with fts_engine.connect() as conn:
        account_id = _insert_account(conn, "principale")
        _insert_alias(conn, "Principale", account_id)
        with pytest.raises(IntegrityError, match=r"UNIQUE constraint failed: account_aliases\.alias"):
            _insert_alias(conn, "Principale", account_id)


def test_alias_is_case_sensitive(fts_engine):
    """Come `accounts.name`: `principale` e `Principale` sono due nomi diversi (il caso reale)."""
    with fts_engine.connect() as conn:
        account_id = _insert_account(conn, "Finance")
        _insert_alias(conn, "Principale", account_id)
        _insert_alias(conn, "principale", account_id)
        assert conn.execute(text("SELECT COUNT(*) FROM account_aliases")).scalar() == 2


def test_not_null_columns_reject_null(fts_engine):
    with fts_engine.connect() as conn:
        account_id = _insert_account(conn, "principale")
        with pytest.raises(IntegrityError, match=r"NOT NULL constraint failed: account_aliases\.alias"):
            conn.execute(
                text("INSERT INTO account_aliases (alias, account_id, created_at) VALUES (NULL, :i, '2026-01-01')"),
                {"i": account_id},
            )
    with fts_engine.connect() as conn:
        with pytest.raises(IntegrityError, match=r"NOT NULL constraint failed: account_aliases\.account_id"):
            conn.execute(text("INSERT INTO account_aliases (alias, account_id, created_at) VALUES ('x', NULL, '2026-01-01')"))
    with fts_engine.connect() as conn:
        account_id = _insert_account(conn, "principale")
        with pytest.raises(IntegrityError, match=r"NOT NULL constraint failed: account_aliases\.created_at"):
            conn.execute(
                text("INSERT INTO account_aliases (alias, account_id, created_at) VALUES ('x', :i, NULL)"),
                {"i": account_id},
            )


def test_model_fills_created_at(fts_engine):
    """Il default di `created_at` e' lato ORM (`datetime.utcnow`), come `chat_sessions` in 0006."""
    Session = sessionmaker(bind=fts_engine, future=True)
    with Session() as session:
        with fts_engine.connect() as conn:
            account_id = _insert_account(conn, "principale")
            conn.commit()
        before = datetime.utcnow()
        alias = AccountAlias(alias="Principale", account_id=account_id)
        session.add(alias)
        session.commit()
        after = datetime.utcnow()
        assert alias.id is not None
        assert isinstance(alias.created_at, datetime)
        assert before <= alias.created_at <= after


def test_deleting_account_cascades_to_aliases_with_fk_on(fts_engine):
    """Cintura `ON DELETE CASCADE` (ADR-0039 p.1): con le FK accese, cancellare il conto cancella
    i suoi alias e solo i suoi."""
    engine = _engine_with_fk(fts_engine)
    try:
        with engine.begin() as conn:
            assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1  # FK davvero accese
            gone = _insert_account(conn, "Principale")
            kept = _insert_account(conn, "Finance")
            _insert_alias(conn, "vecchio-1", gone)
            _insert_alias(conn, "vecchio-2", gone)
            _insert_alias(conn, "altro", kept)
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM accounts WHERE id = :i"), {"i": gone})
        with engine.connect() as conn:
            rows = conn.execute(text("SELECT alias, account_id FROM account_aliases ORDER BY alias")).all()
            assert [tuple(r) for r in rows] == [("altro", kept)]
            assert conn.execute(text("PRAGMA foreign_key_check")).all() == []
    finally:
        engine.dispose()


def test_alias_on_missing_account_rejected_with_fk_on(fts_engine):
    engine = _engine_with_fk(fts_engine)
    try:
        with engine.connect() as conn:
            with pytest.raises(IntegrityError, match="FOREIGN KEY constraint failed"):
                _insert_alias(conn, "orfano", 99999)
    finally:
        engine.dispose()


# --------------------------------------------------------------------------------------
# Trigger di esclusione reciproca nome-conto / alias (ADR-0039 p.2, M1)
# --------------------------------------------------------------------------------------

ALIAS_TRIGGERS = [
    "trg_account_aliases_insert_name_clash",
    "trg_account_aliases_update_name_clash",
    "trg_accounts_insert_alias_clash",
    "trg_accounts_update_alias_clash",
]
CLASH_MARKER = "ADR-0039 p.2"


def _clash_triggers(conn) -> list[str]:
    rows = conn.execute(
        text(
            "SELECT name FROM sqlite_master WHERE type='trigger' "
            "AND (name LIKE 'trg_account_aliases_%' OR name LIKE 'trg_accounts_%') ORDER BY name"
        )
    ).all()
    return [r[0] for r in rows]


def test_clash_triggers_canary_present_after_upgrade_absent_after_downgrade(fts_engine):
    """Come `test_fts_triggers.py`: se una `batch_alter_table` futura ricrea `accounts` o
    `account_aliases`, SQLite butta i trigger (R-26) e questo test diventa rosso."""
    with fts_engine.connect() as conn:
        assert _clash_triggers(conn) == ALIAS_TRIGGERS
        run_alembic_downgrade(conn, _base_revision())
        conn.commit()
        assert _clash_triggers(conn) == []
        run_alembic_upgrade(conn)
        conn.commit()
        assert _clash_triggers(conn) == ALIAS_TRIGGERS


def test_insert_alias_equal_to_an_account_name_is_rejected(fts_engine):
    with fts_engine.connect() as conn:
        _insert_account(conn, "Finance")
        other = _insert_account(conn, "principale")
        with pytest.raises(IntegrityError) as excinfo:
            _insert_alias(conn, "Finance", other)
        assert CLASH_MARKER in str(excinfo.value)


def test_update_alias_to_an_account_name_is_rejected(fts_engine):
    with fts_engine.connect() as conn:
        account = _insert_account(conn, "Finance")
        _insert_account(conn, "principale")
        _insert_alias(conn, "vecchio", account)
        with pytest.raises(IntegrityError) as excinfo:
            conn.execute(text("UPDATE account_aliases SET alias = 'principale' WHERE alias = 'vecchio'"))
        assert CLASH_MARKER in str(excinfo.value)


def test_insert_account_named_like_an_alias_is_rejected(fts_engine):
    with fts_engine.connect() as conn:
        account = _insert_account(conn, "Finance")
        _insert_alias(conn, "vecchio", account)
        with pytest.raises(IntegrityError) as excinfo:
            _insert_account(conn, "vecchio")
        assert CLASH_MARKER in str(excinfo.value)


def test_rename_account_to_an_alias_is_rejected(fts_engine):
    with fts_engine.connect() as conn:
        account = _insert_account(conn, "Finance")
        _insert_account(conn, "Conto")
        _insert_alias(conn, "vecchio", account)
        with pytest.raises(IntegrityError) as excinfo:
            conn.execute(text("UPDATE accounts SET name = 'vecchio' WHERE name = 'Conto'"))
        assert CLASH_MARKER in str(excinfo.value)


def test_clash_comparison_is_exact_and_case_sensitive(fts_engine):
    """`principale` e `Principale` restano due nomi (il caso reale): niente COLLATE NOCASE."""
    with fts_engine.connect() as conn:
        account = _insert_account(conn, "Finance")
        _insert_account(conn, "Principale")
        _insert_alias(conn, "principale", account)  # nome conto "Principale" != alias "principale"
        _insert_alias(conn, "PRINCIPALE", account)
        _insert_account(conn, "principale ")  # lo spazio finale e' un altro nome
        assert conn.execute(text("SELECT COUNT(*) FROM account_aliases")).scalar() == 2


def _migration_0008():
    import importlib.util

    path = os.path.join(BACKEND_DIR, "alembic", "versions", "0008_account_aliases.py")
    spec = importlib.util.spec_from_file_location("migration_0008_for_tests", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_update_of_other_columns_passes_even_on_a_row_that_already_clashes(fts_engine):
    """Review P3 (Minor): `BEFORE UPDATE OF alias` / `OF name` sono limitati alla colonna. Si crea
    un clash a trigger assenti (dati pre-0008), si rimettono i trigger e si aggiornano colonne
    non pertinenti: se il `OF` mancasse, il WHEN vedrebbe il clash e rifiuterebbe l'UPDATE."""
    with fts_engine.connect() as conn:
        for name in reversed(ALIAS_TRIGGERS):
            conn.execute(text(f"DROP TRIGGER {name}"))
        account = _insert_account(conn, "Finance")
        other = _insert_account(conn, "principale")
        _insert_alias(conn, "principale", account)  # alias == nome di un conto: clash
        conn.commit()
        for statement in _migration_0008()._CREATE_TRIGGERS:  # i trigger tornano, il clash resta
            conn.execute(text(statement))
        conn.commit()
        assert _clash_triggers(conn) == ALIAS_TRIGGERS
        conn.execute(text("UPDATE accounts SET display_name = 'Conto principale' WHERE name = 'principale'"))
        conn.execute(text("UPDATE account_aliases SET created_at = '2026-02-02 10:00:00' WHERE alias = 'principale'"))
        conn.execute(text("UPDATE account_aliases SET account_id = :a WHERE alias = 'principale'"), {"a": other})
        assert conn.execute(text("SELECT account_id FROM account_aliases WHERE alias = 'principale'")).scalar() == other


def test_unrelated_updates_do_not_trip_the_triggers(fts_engine):
    """Gli UPDATE su altre colonne (e il rinomino verso un nome libero) passano."""
    with fts_engine.connect() as conn:
        account = _insert_account(conn, "Finance")
        _insert_alias(conn, "vecchio", account)
        conn.execute(text("UPDATE account_aliases SET created_at = '2026-02-02 10:00:00' WHERE alias = 'vecchio'"))
        conn.execute(text("UPDATE accounts SET name = 'Finance2' WHERE name = 'Finance'"))
        conn.execute(text("UPDATE account_aliases SET alias = 'ancora-vecchio' WHERE alias = 'vecchio'"))
        assert conn.execute(text("SELECT COUNT(*) FROM account_aliases")).scalar() == 1

"""Schema finanza-obiettivi (revision 0009): tabella savings_goals, CHECK, AUTOINCREMENT."""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from conftest import run_alembic_downgrade

_INSERT = (
    "INSERT INTO savings_goals (title, target_amount, start_date, due_date, created_at, updated_at) "
    "VALUES (:title, :target, :start, :due, '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
)


def _tables(conn) -> set[str]:
    return {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).all()}


def _insert(conn, title="Obiettivo di prova", target=1000.0, start="2026-01-01", due=None):
    conn.execute(text(_INSERT), {"title": title, "target": target, "start": start, "due": due})


def test_upgrade_creates_table(fts_engine):
    with fts_engine.connect() as conn:
        assert "savings_goals" in _tables(conn)


def test_downgrade_drops_table(fts_engine):
    with fts_engine.connect() as conn:
        run_alembic_downgrade(conn, "0008")
        conn.commit()
        assert "savings_goals" not in _tables(conn)


def test_title_blank_rejected(fts_engine):
    with fts_engine.connect() as conn:
        with pytest.raises(IntegrityError):
            _insert(conn, title="  ")


def test_target_not_positive_rejected(fts_engine):
    with fts_engine.connect() as conn:
        with pytest.raises(IntegrityError):
            _insert(conn, target=0)


def test_due_before_start_rejected(fts_engine):
    with fts_engine.connect() as conn:
        with pytest.raises(IntegrityError):
            _insert(conn, start="2026-05-01", due="2026-04-30")


def test_valid_insert(fts_engine):
    with fts_engine.connect() as conn:
        _insert(conn)
        assert conn.execute(text("SELECT count(*) FROM savings_goals")).scalar() == 1


def test_ids_not_reused(fts_engine):
    with fts_engine.connect() as conn:
        _insert(conn)
        conn.execute(text("DELETE FROM savings_goals WHERE id = 1"))
        _insert(conn)
        assert conn.execute(text("SELECT id FROM savings_goals")).scalar() == 2

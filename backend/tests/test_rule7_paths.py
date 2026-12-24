"""T8 (data-ops, debito 15, ADR-0038 p.9): nessun path interno nelle risposte HTTP.

`settings.db_path`, `backup_dir` e `replica_path` puntano a directory di `tmp_path` il cui nome
contiene un marcatore riconoscibile (`MARKER`). Se un path (DB, backup, replica) trapela in una
risposta, nel body di successo o nel `detail` di un errore, il marcatore compare nel JSON serializzato.
E' piu' robusto di un controllo su `/` e `\\`, che darebbe falsi positivi sui nomi dei conti.

Le operazioni girano sul codice vero: engine su file migrato a head (alembic) dentro la directory
marcata, backup preventivo vero (scrive davvero `.db`/`.xlsx` nella directory marcata). L'app e'
`app.main.app`, senza lifespan (il `TestClient` non e' usato come context manager).
"""
from __future__ import annotations

import logging
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import main as main_module
from app import maintenance
from app.config import settings
from app.db import get_session
from app.models import Account, Transaction
from app.routers import backup as backup_router
from app.services import settings as settings_service
from conftest import run_alembic_upgrade

MARKER = "PATHMARKER_R7_ZZZ"


@pytest.fixture
def env(tmp_path, monkeypatch):
    base = tmp_path / MARKER
    (base / "backups").mkdir(parents=True)
    (base / "replica").mkdir()
    db_path = base / "live.db"

    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False}, future=True)
    with engine.connect() as connection:
        run_alembic_upgrade(connection)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)

    with Session() as session:
        session.add_all([Account(name="conto_a"), Account(name="conto_b"), Account(name="conto_vuoto")])
        session.add_all(
            Transaction(
                date=datetime(2026, 3, day), amount=10.0, currency="EUR", type="expense",
                category_raw="Test", account="conto_a", source="my_finance", hash_dedup=f"h{day}",
            )
            for day in (5, 6)
        )
        session.commit()
        ids = {a.name: a.id for a in session.query(Account).all()}

    monkeypatch.setattr(settings, "db_path", str(db_path))
    monkeypatch.setattr(settings, "backup_dir", str(base / "backups"))
    monkeypatch.setattr(settings, "replica_path", str(base / "replica" / "replica.db"))
    monkeypatch.setattr(settings, "google_oauth_token_path", str(base / "missing_token.json"))
    monkeypatch.setattr(settings, "backup_retention", 12)
    monkeypatch.setattr(backup_router, "engine", engine)
    monkeypatch.setattr(backup_router, "refresh_read_only_replica", lambda: None)
    monkeypatch.setattr(settings_service, "SessionLocal", Session)

    def override_get_session():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    main_module.app.dependency_overrides[get_session] = override_get_session
    try:
        yield {"client": TestClient(main_module.app), "ids": ids, "base": base}
    finally:
        main_module.app.dependency_overrides.pop(get_session, None)
        engine.dispose()


def _walk_keys(value):
    if isinstance(value, dict):
        for key, inner in value.items():
            yield key
            yield from _walk_keys(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _walk_keys(inner)


def assert_clean(resp) -> None:
    """Niente marcatore nel JSON serializzato, niente chiavi `*_path` (a nessuna profondita')."""
    assert MARKER not in resp.text
    assert MARKER.lower() not in resp.text.lower()
    for key in _walk_keys(resp.json()):
        assert not str(key).endswith("_path"), key


def test_marker_is_wired_into_the_configured_paths(env):
    # Guardia sul test stesso: se il marcatore non fosse nei path configurati, tutti gli altri
    # test passerebbero per il motivo sbagliato.
    for configured in (settings.db_path, settings.backup_dir, settings.replica_path):
        assert MARKER in configured


def test_post_backup_returns_timestamp_not_paths(env):
    resp = env["client"].post("/backup")

    assert resp.status_code == 200
    body = resp.json()
    assert "db_path" not in body and "xlsx_path" not in body
    assert body["timestamp"]
    assert_clean(resp)
    # Il backup e' stato scritto davvero nella directory marcata: il controllo non e' vacuo.
    assert (env["base"] / "backups" / f"portfolio_backup_{body['timestamp']}.db").exists()


def test_get_backup_list_is_clean(env):
    env["client"].post("/backup")
    resp = env["client"].get("/backup")

    assert resp.status_code == 200
    assert_clean(resp)


def test_health_exposes_only_status_and_phase(env):
    resp = env["client"].get("/health")

    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "phase": "14"}
    assert_clean(resp)


def test_restore_404_has_fixed_detail_and_logs_timestamp(env, caplog):
    caplog.set_level(logging.WARNING)
    filename = "portfolio_backup_00000000_000000.db"

    resp = env["client"].post("/backup/restore", json={"filename": filename, "confirm": True})

    assert resp.status_code == 404
    assert resp.json() == {"detail": "Backup non trovato."}
    assert_clean(resp)
    assert "00000000_000000" in caplog.text


def test_finance_endpoints_are_clean(env):
    client = env["client"]

    created = client.post("/finance/goals", json={"title": "Obiettivo di prova", "target_amount": 100.0})
    assert created.status_code == 201
    assert_clean(created)

    goal_url = f"/finance/goals/{created.json()['id']}"
    for resp in (
        client.get("/finance/summary"),
        client.get("/finance/goals"),
        client.patch(goal_url, json={"target_amount": 200.0}),
        client.get("/finance/pac-simulation", params={"monthly": "100", "years": "1"}),
    ):
        assert resp.status_code == 200
        assert_clean(resp)

    assert client.delete(goal_url).status_code == 204


def test_data_reset_is_clean(env):
    resp = env["client"].post("/data/reset", json={"confirm": True, "confirm_text": "AZZERA"})

    assert resp.status_code == 200
    assert resp.json()["backup_timestamp"]
    assert_clean(resp)


def test_month_preview_and_delete_are_clean(env):
    client = env["client"]

    preview = client.get("/data/months/2026-03")
    assert preview.status_code == 200
    assert preview.json()["total"] == 2
    assert_clean(preview)

    deleted = client.request("DELETE", "/data/months/2026-03", json={"confirm": True, "expected_count": 2})
    assert deleted.status_code == 200
    assert_clean(deleted)

    # Anche l'errore (mese ormai vuoto, 404) e il 409 con anteprima non portano path.
    empty = client.request("DELETE", "/data/months/2026-03", json={"confirm": True, "expected_count": 2})
    assert empty.status_code == 404
    assert_clean(empty)


def test_account_merge_and_delete_are_clean(env):
    client, ids = env["client"], env["ids"]

    merged = client.post(
        f"/accounts/{ids['conto_a']}/merge", json={"target_id": ids["conto_b"], "confirm": True}
    )
    assert merged.status_code == 200
    assert merged.json()["backup_timestamp"]
    assert_clean(merged)

    refused = client.request("DELETE", f"/accounts/{ids['conto_b']}", json={"confirm": True})
    assert refused.status_code == 409  # ha le transazioni del conto unito
    assert_clean(refused)

    removed = client.request("DELETE", f"/accounts/{ids['conto_vuoto']}", json={"confirm": True})
    assert removed.status_code == 200
    assert_clean(removed)


def test_pre_operation_backup_500_hides_path_but_logs_it(env, monkeypatch, caplog):
    caplog.set_level(logging.ERROR)

    def _boom(engine, source_db_path, dest_dir):
        raise OSError(f"disco pieno su {dest_dir}")

    monkeypatch.setattr(maintenance, "create_backup", _boom)

    resp = env["client"].post("/data/reset", json={"confirm": True, "confirm_text": "AZZERA"})

    assert resp.status_code == 500
    assert_clean(resp)
    # Il path puo' stare nel log (ADR-0038 p.9): qui c'e', quindi la risposta lo nasconde davvero.
    assert MARKER in caplog.text

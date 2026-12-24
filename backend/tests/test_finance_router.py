"""Router `/finance` (14.7, T7): contratto HTTP di summary, goals, scenario e simulatore PAC.

Orologio congelato alle 2026-11-15 10:00 Europe/Rome. App vera (`app.main.app`, senza lifespan) su un
DB in-memory. Solo fixture inventate (regola 9).
"""
from __future__ import annotations

import itertools
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main as main_module
from app.config import settings
from app.db import Base, get_session
from app.models import Category, SavingsGoal, Transaction
from app.routers import finance as finance_router
from app.services import clock, finance
from app.services.settings import FINANCE_EXPENSE_KEY, FINANCE_INCOME_KEY, set_values

_NOW_UTC = datetime(2026, 11, 15, 9, 0, 0, tzinfo=timezone.utc)
TITLE = "Obiettivo di prova"

_counter = itertools.count(1)


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(clock, "_utcnow", lambda: _NOW_UTC)
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
    )
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)

    def override_get_session():
        session = maker()
        try:
            yield session
        finally:
            session.close()

    main_module.app.dependency_overrides[get_session] = override_get_session
    try:
        yield TestClient(main_module.app), maker
    finally:
        main_module.app.dependency_overrides.pop(get_session, None)
        engine.dispose()


def _seed(maker):
    """Perimetro configurato; 3 mesi chiusi (ago-ott 2026) con 100 di Finance - e 30 di spesa."""
    with maker() as session:
        set_values(session, {FINANCE_INCOME_KEY: ["CategoriaFinB"], FINANCE_EXPENSE_KEY: ["CategoriaFinA"]})
        fin = Category(name="CategoriaFinA")
        spesa = Category(name="CategoriaSpesaX")
        session.add_all([fin, spesa, Category(name="CategoriaFinB")])
        session.flush()
        for month in (8, 9, 10):
            for category, amount in ((fin, 100.0), (spesa, 30.0)):
                session.add(
                    Transaction(
                        date=datetime(2026, month, 10, 12),
                        amount=amount,
                        type="expense",
                        category_id=category.id,
                        category_raw=category.name,
                        account="ContoFinA",
                        source="my_finance",
                        hash_dedup=f"fin-router-{next(_counter)}",
                    )
                )
        session.commit()


def _create(client, **fields):
    body = {"title": TITLE, "target_amount": 1000.0, "start_date": "2026-01-01", **fields}
    resp = client.post("/finance/goals", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


# --- summary ----------------------------------------------------------------------


def test_summary_unconfigured(env):
    client, _maker = env

    resp = client.get("/finance/summary")

    assert resp.status_code == 200
    body = resp.json()
    assert body["configured"] is False
    assert body["rate"] is None


def test_summary_configured(env):
    client, maker = env
    _seed(maker)

    body = client.get("/finance/summary").json()

    assert body["configured"] is True
    assert len(body["monthly"]) == 12
    assert set(body["stats"]) == {
        "quota_investita",
        "costanza_pac",
        "versamento_medio",
        "versamento_mediano",
        "capacita_di_risparmio",
        "pac_sostenibile",
    }
    assert body["rate"] == 100.0


# --- goals ------------------------------------------------------------------------


def test_create_goal_default_start(env):
    client, _maker = env

    resp = client.post("/finance/goals", json={"title": TITLE, "target_amount": 500.0, "start_date": None})

    assert resp.status_code == 201
    body = resp.json()
    assert body["start_date"] == "2026-11-15"
    assert body["due_date"] is None
    assert body["status"] == "insufficient_data"
    assert body["on_track"] is None


def test_create_goal_blank_title_422(env):
    client, maker = env

    resp = client.post("/finance/goals", json={"title": "   ", "target_amount": 500.0})

    assert resp.status_code == 422
    with maker() as session:
        assert session.execute(select(SavingsGoal)).first() is None


def test_create_goal_due_before_start_422(env):
    client, maker = env

    resp = client.post(
        "/finance/goals",
        json={"title": TITLE, "target_amount": 500.0, "start_date": "2026-06-01", "due_date": "2026-05-31"},
    )

    assert resp.status_code == 422
    assert resp.json() == {"detail": "La scadenza non può precedere la data di inizio."}
    with maker() as session:
        assert session.execute(select(SavingsGoal)).first() is None


def test_patch_goal(env):
    client, maker = env
    goal_id = _create(client, due_date="2027-06-30")["id"]
    # `updated_at` retrodatato: su Windows l'orologio puo' dare a POST e PATCH lo stesso istante.
    before = datetime(2000, 1, 1)
    with maker() as session:
        session.get(SavingsGoal, goal_id).updated_at = before
        session.commit()

    resp = client.patch(f"/finance/goals/{goal_id}", json={"target_amount": 2000.0})

    assert resp.status_code == 200
    body = resp.json()
    assert (body["target_amount"], body["title"], body["due_date"]) == (2000.0, TITLE, "2027-06-30")
    with maker() as session:
        assert session.get(SavingsGoal, goal_id).updated_at > before

    # La scadenza si valida contro la data di inizio gia' salvata; `null` esplicito la toglie.
    refused = client.patch(f"/finance/goals/{goal_id}", json={"due_date": "2025-12-31"})
    assert refused.status_code == 422
    assert refused.json() == {"detail": finance_router.DUE_BEFORE_START_MESSAGE}
    cleared = client.patch(f"/finance/goals/{goal_id}", json={"due_date": None})
    assert cleared.status_code == 200
    assert cleared.json()["due_date"] is None


@pytest.mark.parametrize("target", [1e308, 10_000_000.0])
def test_goal_beyond_year_9999_is_unreachable(env, target):
    """`rate` 100: 1e7 da' un'ETA oltre il 9999; 1e308 con scadenza non deve dare 500 ne' `on_track`."""
    client, maker = env
    _seed(maker)
    goal = _create(client, target_amount=target, due_date="2027-06-30")
    assert (goal["status"], goal["eta_month"], goal["on_track"]) == ("unreachable", None, None)
    assert client.get("/finance/goals").status_code == 200


@pytest.mark.parametrize("raw", ["1e999", "Infinity", "NaN"])
def test_goal_non_finite_amount_is_422(env, raw):
    client, _maker = env
    goal = _create(client)
    headers = {"content-type": "application/json"}
    body = '{"title": "Obiettivo di prova", "target_amount": %s}' % raw
    assert client.post("/finance/goals", content=body, headers=headers).status_code == 422
    url = f"/finance/goals/{goal['id']}"
    assert client.patch(url, content='{"target_amount": %s}' % raw, headers=headers).status_code == 422


def test_patch_missing_404(env):
    client, _maker = env

    resp = client.patch("/finance/goals/999", json={"title": TITLE})

    assert resp.status_code == 404
    assert resp.json() == {"detail": "Obiettivo non trovato."}


def test_delete_goal_204(env):
    client, _maker = env
    goal_id = _create(client)["id"]

    resp = client.delete(f"/finance/goals/{goal_id}")

    assert resp.status_code == 204
    assert client.get("/finance/goals").json() == []
    assert client.delete(f"/finance/goals/{goal_id}").status_code == 404


def test_list_goals_order(env):
    client, maker = env
    _seed(maker)
    first = _create(client, target_amount=100.0, due_date="2027-06-30")
    second = _create(client, target_amount=1000.0)

    body = client.get("/finance/goals").json()

    assert [goal["id"] for goal in body] == [first["id"], second["id"]]
    # Progresso 300 su un traguardo di 100: `remaining` mai negativo in risposta, `on_track` null.
    for goal in (first, body[0]):
        assert (goal["status"], goal["progress"], goal["remaining"]) == ("reached", 300.0, 0.0)
        assert goal["on_track"] is None
    assert (body[1]["status"], body[1]["remaining"]) == ("projected", 700.0)


# --- scenario ---------------------------------------------------------------------


def test_scenario_unknown_404(env):
    client, maker = env
    _seed(maker)

    resp = client.get("/finance/scenario", params={"category": "CategoriaSpesaZ", "reduce_pct": 10})

    assert resp.status_code == 404
    assert resp.json() == {"detail": "Categoria non trovata."}


def test_scenario_in_perimeter_422(env):
    client, maker = env
    _seed(maker)

    resp = client.get("/finance/scenario", params={"category": "CategoriaFinA", "reduce_pct": 10})

    assert resp.status_code == 422
    assert resp.json() == {"detail": "La categoria fa parte del perimetro Finanza."}


def test_scenario_ok(env):
    client, maker = env
    _seed(maker)
    goal_id = _create(client, target_amount=1450.0)["id"]

    resp = client.get("/finance/scenario", params={"category": "CategoriaSpesaX", "reduce_pct": 50})

    assert resp.status_code == 200
    assert resp.json() == {
        "category": "CategoriaSpesaX",
        "monthly_expense_avg": 30.0,
        "monthly_delta": 15.0,
        "rate_before": 100.0,
        "rate_after": 115.0,
        "goals": [
            {
                "id": goal_id,
                "status_before": "projected",
                "eta_month_before": "2027-11",
                "status_after": "projected",
                "eta_month_after": "2027-09",
            }
        ],
    }


def _seed_income_only(maker):
    with maker() as session:
        category = Category(name="CategoriaEntrataY")
        session.add(category)
        session.flush()
        session.add(
            Transaction(
                date=datetime(2026, 10, 10, 12),
                amount=50.0,
                type="income",
                category_id=category.id,
                category_raw=category.name,
                account="ContoFinA",
                source="my_finance",
                hash_dedup=f"fin-router-{next(_counter)}",
            )
        )
        session.commit()


def test_scenario_income_only_422(env):
    client, maker = env
    _seed(maker)
    _seed_income_only(maker)

    resp = client.get("/finance/scenario", params={"category": "CategoriaEntrataY", "reduce_pct": 10})

    assert resp.status_code == 422
    assert resp.json() == {"detail": "La categoria non è una categoria di spesa."}


def test_categories_type_expense(env):
    client, maker = env
    _seed(maker)
    _seed_income_only(maker)

    expense = [c["name"] for c in client.get("/categories", params={"type": "expense"}).json()]
    everything = [c["name"] for c in client.get("/categories").json()]

    assert expense == ["CategoriaFinA", "CategoriaSpesaX"]
    assert everything == ["CategoriaFinA", "CategoriaSpesaX", "CategoriaFinB", "CategoriaEntrataY"]


# --- simulatore PAC ---------------------------------------------------------------


def test_pac_simulation_ok(env):
    client, _maker = env

    resp = client.get("/finance/pac-simulation", params={"monthly": "100", "years": "1"})

    assert resp.status_code == 200
    body = resp.json()
    assert body["projected_value"] == 1200.0
    assert body["total_contributed"] == 1200.0
    assert body["annual_return_pct"] == 0.0


def test_pac_simulation_non_numeric_422(env):
    client, _maker = env

    for params in ({"monthly": "abc", "years": "1"}, {"years": "1"}, {"monthly": "nan", "years": "1"}):
        resp = client.get("/finance/pac-simulation", params=params)
        assert resp.status_code == 422, params
        assert resp.json() == {"detail": finance.PAC_MONTHLY_MESSAGE}, params

    resp = client.get("/finance/pac-simulation", params={"monthly": "100", "years": "1", "annual_return_pct": "x"})
    assert resp.status_code == 422
    assert resp.json() == {"detail": finance.PAC_RETURN_MESSAGE}


def test_pac_simulation_years_422(env):
    client, _maker = env

    for years in ("0", "51", "10.5", "abc", None):
        params = {"monthly": "100"} if years is None else {"monthly": "100", "years": years}
        resp = client.get("/finance/pac-simulation", params=params)
        assert resp.status_code == 422, years
        assert resp.json() == {"detail": finance.PAC_YEARS_MESSAGE}, years


# --- regola 7 ---------------------------------------------------------------------


def test_rule7_finance_no_paths_or_secrets(env, monkeypatch):
    client, maker = env
    marker = "SEGRETO_R7_ZZZ"
    for name in ("db_path", "backup_dir", "replica_path", "google_oauth_token_path", "ai_api_key"):
        monkeypatch.setattr(settings, name, f"/{marker}/{name}")
    _seed(maker)
    goal_id = _create(client)["id"]

    responses = [
        client.get("/finance/summary"),
        client.get("/finance/goals"),
        client.patch(f"/finance/goals/{goal_id}", json={"title": TITLE}),
        client.patch("/finance/goals/999", json={}),
        client.post("/finance/goals", json={"title": "", "target_amount": -1}),
        client.get("/finance/scenario", params={"category": "CategoriaSpesaX", "reduce_pct": 10}),
        client.get("/finance/scenario", params={"category": "CategoriaSpesaZ", "reduce_pct": 10}),
        client.get("/finance/pac-simulation", params={"monthly": "abc"}),
        client.delete(f"/finance/goals/{goal_id}"),
    ]

    for resp in responses:
        assert marker not in resp.text, resp.request.url
        assert "Traceback" not in resp.text

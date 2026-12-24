"""Chiavi `finance_income_categories` / `finance_expense_categories` di `/settings` (14.7, T3).

Stesso pattern di `test_settings_router.py`: FastAPI minimale, DB SQLite in-memory reale.
Solo fixture inventate (regola 9).
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_session
from app.routers import settings as settings_router
from app.services.settings import FINANCE_OVERLAP_MESSAGE, WHITELIST

INCOME = "finance_income_categories"
EXPENSE = "finance_expense_categories"
INVALID_LIST = "Elenco categorie non valido."


def _client() -> TestClient:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, future=True)

    def override_get_session():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    app = FastAPI()
    app.include_router(settings_router.router)
    app.dependency_overrides[get_session] = override_get_session
    return TestClient(app)


def _values(client: TestClient) -> dict:
    return {item["key"]: item["value"] for item in client.get("/settings").json()["settings"]}


def test_defaults_empty():
    values = _values(_client())
    assert values[INCOME] == []
    assert values[EXPENSE] == []


def test_put_and_get_roundtrip():
    client = _client()
    resp = client.put("/settings", json={INCOME: ["CategoriaFinB"], EXPENSE: ["CategoriaFinA"]})
    assert resp.status_code == 200
    values = _values(client)
    assert values[INCOME] == ["CategoriaFinB"]
    assert values[EXPENSE] == ["CategoriaFinA"]


def test_strip_dedup():
    client = _client()
    resp = client.put("/settings", json={EXPENSE: [" CategoriaFinA ", "CategoriaFinA", ""]})
    assert resp.status_code == 200
    assert _values(client)[EXPENSE] == ["CategoriaFinA"]


def test_not_a_list_rejected():
    resp = _client().put("/settings", json={EXPENSE: "CategoriaFinA"})
    assert resp.status_code == 422
    assert resp.json()["detail"] == INVALID_LIST


def test_non_string_item_rejected():
    resp = _client().put("/settings", json={EXPENSE: [1]})
    assert resp.status_code == 422
    assert resp.json()["detail"] == INVALID_LIST


def test_too_many_rejected():
    resp = _client().put("/settings", json={EXPENSE: [f"CategoriaFin{i}" for i in range(51)]})
    assert resp.status_code == 422
    assert resp.json()["detail"] == INVALID_LIST


def test_overlap_rejected():
    client = _client()
    resp = client.put("/settings", json={INCOME: ["CategoriaFinA"], EXPENSE: ["CategoriaFinA"]})
    assert resp.status_code == 422
    assert resp.json()["detail"] == FINANCE_OVERLAP_MESSAGE
    assert _values(client)[INCOME] == []


def test_overlap_against_stored():
    client = _client()
    assert client.put("/settings", json={EXPENSE: ["CategoriaFinA"]}).status_code == 200
    resp = client.put("/settings", json={INCOME: ["CategoriaFinA"]})
    assert resp.status_code == 422
    assert resp.json()["detail"] == FINANCE_OVERLAP_MESSAGE


def test_unknown_category_accepted():
    resp = _client().put("/settings", json={EXPENSE: ["CategoriaInesistente"]})
    assert resp.status_code == 200


def test_whitelist_has_ten_keys():
    assert len(WHITELIST) == 10

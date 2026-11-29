"""Debito 7 (ADR-0038 p.10): la replica si rigenera dopo la cancellazione di chat.

Le due DELETE restano fuori da `maintenance.writer` (R-25): nessun lock, nessun backup."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import maintenance
from app.ai.provider import AIAnswer, AIProvider
from app.db import Base, get_session
from app.models import ChatSession
from app.routers import ai as ai_router


class _Fake(AIProvider):
    def answer(self, question, session, history=None):
        return AIAnswer(text=f"risposta a {question}", tool_calls=[], truncated=False)


@pytest.fixture
def env():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, future=True)

    def override_get_session():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    fake = _Fake()
    app = FastAPI()
    app.include_router(ai_router.router)
    app.dependency_overrides[get_session] = override_get_session
    app.dependency_overrides[ai_router.get_ai_provider] = lambda: fake
    return TestClient(app), Session


@pytest.fixture
def refresh_spy(monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(maintenance, "refresh_replica_best_effort", lambda: calls.append(1))
    return calls


def _new_session(client) -> int:
    resp = client.post("/ai/query", json={"question": "ciao"})
    assert resp.status_code == 200
    return resp.json()["session_id"]


def _count_sessions(Session) -> int:
    with Session() as s:
        return s.execute(select(func.count()).select_from(ChatSession)).scalar_one()


def test_delete_single_session_refreshes_replica_once(env, refresh_spy):
    client, Session = env
    sid = _new_session(client)
    assert refresh_spy == []  # POST /ai/query non rigenera la replica
    assert client.delete(f"/ai/sessions/{sid}").status_code == 204
    assert refresh_spy == [1]
    assert _count_sessions(Session) == 0


def test_delete_single_session_404_does_not_refresh(env, refresh_spy):
    client, _ = env
    assert client.delete("/ai/sessions/9999").status_code == 404
    assert refresh_spy == []


def test_delete_all_refreshes_replica_once(env, refresh_spy):
    client, Session = env
    _new_session(client)
    _new_session(client)
    resp = client.request("DELETE", "/ai/sessions", json={"confirm": True})
    assert resp.status_code == 200
    assert resp.json() == {"deleted_sessions": 2, "deleted_messages": 4}
    assert refresh_spy == [1]
    assert _count_sessions(Session) == 0


def test_delete_all_without_confirm_does_not_refresh(env, refresh_spy):
    client, Session = env
    _new_session(client)
    assert client.delete("/ai/sessions").status_code == 400
    assert client.request("DELETE", "/ai/sessions", json={"confirm": False}).status_code == 400
    assert refresh_spy == []
    assert _count_sessions(Session) == 1


@pytest.mark.parametrize(
    "error",
    [OSError("disco pieno"), OperationalError("PRAGMA wal_checkpoint", {}, Exception("locked"))],
    ids=["oserror", "operationalerror"],
)
def test_refresh_failure_does_not_change_outcome(env, monkeypatch, error):
    """Il refresh vero (best-effort) cattura l'errore di I/O: l'esito resta 204 / 200."""
    client, Session = env
    attempts: list[int] = []

    def boom():
        attempts.append(1)
        raise error

    monkeypatch.setattr("app.db.refresh_read_only_replica", boom)

    sid = _new_session(client)
    assert client.delete(f"/ai/sessions/{sid}").status_code == 204
    assert attempts == [1]

    _new_session(client)
    resp = client.request("DELETE", "/ai/sessions", json={"confirm": True})
    assert resp.status_code == 200
    assert resp.json() == {"deleted_sessions": 1, "deleted_messages": 2}
    assert attempts == [1, 1]
    assert _count_sessions(Session) == 0

"""T4c (ADR-0032, nota del 2026-11-26): l'istante dei turni di chat non dipende
dalla risoluzione dell'orologio.

Con un orologio a risoluzione grossa (il caso di Windows) due turni che cadono
nello stesso tick avevano lo stesso `created_at`: l'ordine dei messaggi di una
sessione e quello delle sessioni (`updated_at`) diventava casuale. Qui l'orologio
del router si sostituisce con uno controllabile, quindi i test sono
deterministici: nessuna `sleep`, nessun confronto con l'orologio reale.
"""
from __future__ import annotations

import datetime as _dt

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.ai.provider import AIAnswer, AIProvider
from app.db import Base, get_session
from app.routers import ai as ai_router

T0 = _dt.datetime(2026, 1, 1, 12, 0, 0)


class _Clock:
    """Orologio controllabile: `value` e' l'istante che `utcnow()` ritorna."""

    def __init__(self) -> None:
        self.value = T0


class _FakeProvider(AIProvider):
    def __init__(self) -> None:
        self.history_roles: list[str] | None = None

    def answer(self, question, session, history=None):
        self.history_roles = [t.role for t in history] if history is not None else None
        return AIAnswer(text=f"risposta a {question}", tool_calls=[], truncated=False)


@pytest.fixture
def clock(monkeypatch):
    c = _Clock()

    class _ControlledDatetime(_dt.datetime):
        @classmethod
        def utcnow(cls):
            return c.value

    monkeypatch.setattr(ai_router, "datetime", _ControlledDatetime)
    return c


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

    fake = _FakeProvider()
    app = FastAPI()
    app.include_router(ai_router.router)
    app.dependency_overrides[get_session] = override_get_session
    app.dependency_overrides[ai_router.get_ai_provider] = lambda: fake
    return TestClient(app), fake


def _ask(client, question, session_id=None):
    body = {"question": question}
    if session_id is not None:
        body["session_id"] = session_id
    resp = client.post("/ai/query", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()["session_id"]


def _messages(client, sid):
    return client.get(f"/ai/sessions/{sid}").json()["messages"]


def test_frozen_clock_keeps_conversation_order(clock, env):
    """Due turni nello stesso tick: l'ordine e' quello della conversazione."""
    client, fake = env
    sid = _ask(client, "uno")
    _ask(client, "due", sid)
    _ask(client, "tre", sid)

    msgs = _messages(client, sid)
    assert [m["role"] for m in msgs] == ["user", "assistant"] * 3
    assert [m["content"] for m in msgs if m["role"] == "user"] == ["uno", "due", "tre"]
    # La storia passata al provider al terzo turno e' la stessa, nello stesso ordine.
    assert fake.history_roles == ["user", "assistant", "user", "assistant"]


def test_frozen_clock_orders_sessions_by_last_write(clock, env):
    """A, B create nello stesso tick, poi un nuovo turno su A: A e' la piu' recente."""
    client, _ = env
    a = _ask(client, "sessione A")
    b = _ask(client, "sessione B")
    assert a != b
    _ask(client, "ancora A", a)

    ids = [s["id"] for s in client.get("/ai/sessions").json()["sessions"]]
    assert ids == [a, b]


def test_clock_going_backwards_keeps_conversation_order(clock, env):
    """Il secondo turno vede un orologio indietro di un giorno: l'ordine non cambia."""
    client, fake = env
    sid = _ask(client, "primo")
    clock.value = T0 - _dt.timedelta(days=1)
    _ask(client, "secondo", sid)
    _ask(client, "terzo", sid)

    msgs = _messages(client, sid)
    assert [m["role"] for m in msgs] == ["user", "assistant"] * 3
    assert [m["content"] for m in msgs if m["role"] == "user"] == ["primo", "secondo", "terzo"]
    created = [m["created_at"] for m in msgs]
    assert created == sorted(created)
    assert len(set(created)) == len(created)  # tutti distinti: nessun pareggio da risolvere
    assert fake.history_roles == ["user", "assistant", "user", "assistant"]

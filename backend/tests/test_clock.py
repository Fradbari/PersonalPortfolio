"""T1 (ADR-0040 p.9): fuso dell'utente e orologio locale (`app/services/clock.py`).

Tre blocchi: (1) `local_now` a orologio fermo (`clock._utcnow` e' l'unico punto sostituito),
con i casi di confine che contano per le date naive del DB (mezzanotte, cambio di mese,
cambio d'anno, cambio d'ora); (2) `validate_timezone` e `user_tz`; (3) la chiave `timezone`
in `/settings` (service e router). DB SQLite in-memory reale (`StaticPool`), nessun mock di
DB o business logic (ADR-0018 p.7): l'unica sostituzione e' quella dell'orologio.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_session
from app.models import Settings
from app.routers import settings as settings_router
from app.services import clock
from app.services import settings as settings_service
from app.services.clock import DEFAULT_TZ, default_tz, local_now, user_tz, validate_timezone
from app.services.settings import WHITELIST, get_effective, set_values

ROME = ZoneInfo("Europe/Rome")
INVALID_TZ_MESSAGE = "Fuso orario non valido: usa un nome IANA, per esempio Europe/Rome."


def _utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=timezone.utc)


def _build_session_maker():
    # StaticPool: connessione unica in-memory condivisa (stesso pattern di test_settings_service.py).
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, future=True)


def _build_test_app():
    # Stesso pattern di test_settings_router.py: FastAPI minimale col solo router sotto test.
    Session = _build_session_maker()

    def override_get_session():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    app = FastAPI()
    app.include_router(settings_router.router)
    app.dependency_overrides[get_session] = override_get_session
    return TestClient(app), Session


# --- local_now: orologio fermo -------------------------------------------------


@pytest.mark.parametrize(
    "instant, expected",
    [
        # CET (UTC+1): mezzanotte italiana e cambio di mese
        (_utc(2026, 11, 30, 23, 30), datetime(2026, 12, 1, 0, 30)),
        # CEST (UTC+2)
        (_utc(2026, 6, 30, 22, 30), datetime(2026, 7, 1, 0, 30)),
        # cambio d'anno
        (_utc(2026, 12, 31, 23, 30), datetime(2027, 1, 1, 0, 30)),
        # un secondo prima della mezzanotte italiana: ancora il 30
        (_utc(2026, 11, 30, 22, 59, 59), datetime(2026, 11, 30, 23, 59, 59)),
        # notte del cambio d'ora (CEST -> CET il 2026-10-25, 01:00 UTC): 22:30Z del 24 e' ancora CEST
        (_utc(2026, 10, 24, 22, 30), datetime(2026, 10, 25, 0, 30)),
    ],
    ids=["mezzanotte-e-mese", "cest", "cambio-anno", "un-secondo-prima", "notte-cambio-ora"],
)
def test_local_now_europe_rome_at_frozen_clock(monkeypatch, instant, expected):
    monkeypatch.setattr(clock, "_utcnow", lambda: instant)

    result = local_now(ROME)

    assert result == expected
    assert result.date() == expected.date()


def test_local_now_is_naive_like_db_dates(monkeypatch):
    monkeypatch.setattr(clock, "_utcnow", lambda: _utc(2026, 11, 30, 23, 30))

    assert local_now(ROME).tzinfo is None


def test_local_now_uses_the_timezone_it_is_given(monkeypatch):
    monkeypatch.setattr(clock, "_utcnow", lambda: _utc(2026, 11, 30, 23, 30))

    # New York in novembre e' EST (UTC-5): lo stesso istante e' ancora il 30, alle 18:30.
    assert local_now(ZoneInfo("America/New_York")) == datetime(2026, 11, 30, 18, 30)


def test_utcnow_is_aware_utc():
    now = clock._utcnow()

    assert now.tzinfo is not None
    assert now.utcoffset() == timedelta(0)


# --- validate_timezone ----------------------------------------------------------


@pytest.mark.parametrize("name", ["Europe/Rome", "America/New_York"])
def test_validate_timezone_accepts_known_iana_names(name):
    assert validate_timezone(name) == name


@pytest.mark.parametrize(
    "value",
    ["Mars/Olympus", "", "../etc/passwd", "Europe", "europe/rome", None, 42, ["Europe/Rome"]],
    ids=["sconosciuto", "vuoto", "path-traversal", "solo-regione", "minuscolo", "none", "intero", "lista"],
)
def test_validate_timezone_rejects_anything_else_with_a_fixed_message(value):
    # `pytest.raises(ValueError)` non accetta un `KeyError`: ZoneInfoNotFoundError non deve uscire.
    with pytest.raises(ValueError) as exc_info:
        validate_timezone(value)

    # Messaggio identico per ogni input: non ripete mai il valore ricevuto.
    assert str(exc_info.value) == INVALID_TZ_MESSAGE


def test_known_timezones_set_is_computed_once():
    assert clock._known_timezones() is clock._known_timezones()


def test_default_tz_is_europe_rome():
    assert DEFAULT_TZ == "Europe/Rome"
    assert default_tz().key == "Europe/Rome"


# --- user_tz --------------------------------------------------------------------


def test_user_tz_without_session_does_not_open_one(monkeypatch):
    def _no_session():
        raise AssertionError("user_tz(None) non deve aprire una SessionLocal")

    monkeypatch.setattr(settings_service, "SessionLocal", _no_session)

    assert user_tz(None).key == "Europe/Rome"


def test_user_tz_defaults_to_europe_rome_when_nothing_is_set():
    Session = _build_session_maker()
    with Session() as session:
        assert user_tz(session).key == "Europe/Rome"


def test_user_tz_reads_the_value_stored_in_settings():
    Session = _build_session_maker()
    with Session() as session:
        session.add(Settings(key="timezone", value="America/New_York"))
        session.commit()
        assert user_tz(session).key == "America/New_York"


@pytest.mark.parametrize(
    "stored, forbidden",
    [("Mars/Olympus", "Olympus"), ("", None), ("europe/rome", "europe/rome")],
    ids=["sconosciuto", "vuoto", "minuscolo"],
)
def test_user_tz_falls_back_to_default_and_warns_without_the_invalid_value(caplog, stored, forbidden):
    # Valore scritto direttamente nella tabella, fuori da `PUT /settings` (che lo rifiuterebbe).
    # `forbidden`: frammento del valore che non deve comparire nel log (None per il vuoto,
    # che e' sottostringa di qualunque testo e non prova nulla).
    Session = _build_session_maker()
    with Session() as session:
        session.add(Settings(key="timezone", value=stored))
        session.commit()

        with caplog.at_level(logging.WARNING, logger="app.services.clock"):
            tz = user_tz(session)

    assert tz.key == "Europe/Rome"
    warnings = [
        r for r in caplog.records if r.name == "app.services.clock" and r.levelno == logging.WARNING
    ]
    assert len(warnings) == 1
    if forbidden is not None:
        assert forbidden not in warnings[0].getMessage()
        assert forbidden not in caplog.text


# --- chiave `timezone` in whitelist (service) -------------------------------------


def test_timezone_whitelist_entry_shape():
    spec = WHITELIST["timezone"]

    assert spec["type"] is str
    assert spec["default"] == "Europe/Rome"
    assert spec["env_attr"] is None
    assert spec["applies_when"] == "immediato, dalla domanda successiva"
    assert spec["validate"] is validate_timezone


def test_only_timezone_and_ai_model_declare_a_validate_entry():
    # Le altre sei chiavi non hanno `validate` e non cambiano comportamento. `ai_model`
    # (T8d, ADR-0040 p.11) valida il formato del nome: seconda eccezione dichiarata.
    assert [key for key, spec in WHITELIST.items() if "validate" in spec] == [
        "timezone",
        "ai_model",
        "finance_income_categories",
        "finance_expense_categories",
    ]


def test_timezone_default_when_nothing_set():
    Session = _build_session_maker()
    with Session() as session:
        assert get_effective("timezone", session=session) == ("Europe/Rome", "default")


def test_set_values_stores_a_valid_timezone():
    Session = _build_session_maker()
    with Session() as session:
        set_values(session, {"timezone": "America/New_York"})

    with Session() as session:
        assert session.get(Settings, "timezone").value == "America/New_York"
        assert get_effective("timezone", session=session) == ("America/New_York", "db")


@pytest.mark.parametrize(
    "mapping",
    [
        {"theme": "dark", "timezone": "Mars/Olympus"},
        {"timezone": "Mars/Olympus", "theme": "dark"},
    ],
    ids=["timezone-ultima", "timezone-prima"],
)
def test_set_values_invalid_timezone_raises_and_writes_nothing(mapping):
    Session = _build_session_maker()
    with Session() as session:
        with pytest.raises(ValueError) as exc_info:
            set_values(session, mapping)
        assert str(exc_info.value) == INVALID_TZ_MESSAGE

    with Session() as session:
        assert session.get(Settings, "theme") is None
        assert session.get(Settings, "timezone") is None


@pytest.mark.parametrize("value", [None, 5, ""], ids=["none", "intero", "vuoto"])
def test_set_values_rejects_non_string_or_empty_timezone(value):
    Session = _build_session_maker()
    with Session() as session:
        with pytest.raises(ValueError):
            set_values(session, {"timezone": value})

    with Session() as session:
        assert session.get(Settings, "timezone") is None


# --- PUT /settings con `timezone` (router) ---------------------------------------


def test_get_settings_lists_timezone_with_default():
    client, _ = _build_test_app()

    items = {item["key"]: item for item in client.get("/settings").json()["settings"]}

    assert items["timezone"] == {
        "key": "timezone",
        "value": "Europe/Rome",
        "source": "default",
        "applies_when": "immediato, dalla domanda successiva",
    }


def test_put_invalid_timezone_returns_422_without_echoing_the_value():
    client, Session = _build_test_app()
    before = client.get("/settings").json()

    resp = client.put("/settings", json={"timezone": "Mars/Olympus"})

    assert resp.status_code == 422
    assert resp.json()["detail"] == INVALID_TZ_MESSAGE
    assert "Mars" not in resp.text and "Olympus" not in resp.text
    with Session() as session:
        assert session.get(Settings, "timezone") is None
    assert client.get("/settings").json() == before


@pytest.mark.parametrize("value", [None, 5, ""], ids=["null", "intero", "vuoto"])
def test_put_non_string_or_empty_timezone_returns_422(value):
    client, Session = _build_test_app()

    resp = client.put("/settings", json={"timezone": value})

    assert resp.status_code == 422
    with Session() as session:
        assert session.get(Settings, "timezone") is None


@pytest.mark.parametrize(
    "payload",
    [
        {"timezone": "Mars/Olympus", "ai_history_max_turns": 3},
        {"ai_history_max_turns": 3, "timezone": "Mars/Olympus"},
    ],
    ids=["timezone-prima", "timezone-ultima"],
)
def test_put_invalid_timezone_mixed_with_valid_key_writes_neither(payload):
    client, Session = _build_test_app()
    before = client.get("/settings").json()

    resp = client.put("/settings", json=payload)

    assert resp.status_code == 422
    with Session() as session:
        assert session.get(Settings, "timezone") is None
        assert session.get(Settings, "ai_history_max_turns") is None
    assert client.get("/settings").json() == before


def test_put_valid_timezone_returns_200_and_get_shows_source_db():
    client, _ = _build_test_app()

    put_resp = client.put("/settings", json={"timezone": "America/New_York"})

    assert put_resp.status_code == 200
    for body in (put_resp.json(), client.get("/settings").json()):
        values = {item["key"]: (item["value"], item["source"]) for item in body["settings"]}
        assert values["timezone"] == ("America/New_York", "db")

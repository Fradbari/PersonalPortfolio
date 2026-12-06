"""T5 (ADR-0040 p.9), giro fix: la finestra di `GET /insights/panels` segue il fuso dell'utente,
letto **dalla sessione** (`clock.user_tz(session)`), non un fuso fisso.

Il test di non regressione (`test_insights_tz_regression.py`) ferma l'orologio alle 12:00Z, dove
UTC e Roma coincidono per giorno e mese: non vede da dove arrivi il fuso. Qui l'orologio e' fermo
alle 2026-11-30T23:30:00Z, un istante in cui i due fusi stanno in **mesi diversi**:
- UTC: 30 novembre 2026, 23:30;
- Roma (default, CET = UTC+1, l'ora legale e' finita il 25 ottobre): 1 dicembre 2026, 00:30.

Con `months=2` la finestra e' "il mese di oggi e quello prima":
- "oggi" = dicembre -> parte il 2026-11-01 (novembre e dicembre);
- "oggi" = novembre -> parte il 2026-10-01 (ottobre e novembre).
Una transazione di ottobre entra solo nel secondo caso: i due esiti sono diversi, quindi
sostituire `user_tz(session)` con `default_tz()` rende rosso il caso UTC, e sostituirlo con UTC
fisso rende rosso il caso senza impostazione (default Roma).

Gli attesi sono letterali scritti a mano. Si ferma SOLO `clock._utcnow`: il servizio non deve
leggere altri orologi (se tornasse a `datetime.utcnow()`, vedrebbe l'orologio vero e i due casi
non darebbero piu' i letterali).

La probe Drive non e' coperta qui: resta sul fuso di default per scelta (Registro R-07).
"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_session
from app.models import Transaction
from app.routers import insights as insights_router
from app.services import clock
from app.services.settings import set_values

# 23:30 UTC del 30 novembre = 00:30 dell'1 dicembre a Roma.
ISTANTE_UTC = datetime(2026, 11, 30, 23, 30, 0, tzinfo=timezone.utc)


@pytest.fixture
def orologio_fermo(monkeypatch):
    """Ferma `clock._utcnow` (l'unico orologio che `clock.local_now` legge)."""
    monkeypatch.setattr(clock, "_utcnow", lambda: ISTANTE_UTC)


# (data, tipo, categoria, importo, hash). Giorni 10-15 alle 12:00: lontani dai bordi di mese
# e dalla mezzanotte. Importi distinti, cosi' ogni somma identifica le righe che l'hanno prodotta.
_TRANSAZIONI = [
    # Settembre: fuori dalla finestra in entrambi i fusi.
    (datetime(2026, 9, 15, 12, 0), "expense", "Alimentari", 11.0, "tz-behaviour-1"),
    # Ottobre: dentro solo se "oggi" e' novembre (fuso UTC).
    (datetime(2026, 10, 15, 12, 0), "expense", "Alimentari", 100.0, "tz-behaviour-2"),
    # Novembre: dentro in entrambi i fusi.
    (datetime(2026, 11, 10, 12, 0), "income", "Stipendio", 1000.0, "tz-behaviour-3"),
    (datetime(2026, 11, 15, 12, 0), "expense", "Trasporti", 40.0, "tz-behaviour-4"),
]


def _build_client(fuso: str | None) -> TestClient:
    """App col solo router `insights`, DB in memoria con le transazioni fisse.

    `fuso=None`: nessuna riga `timezone` in `settings` (vale il default `Europe/Rome`).
    Altrimenti il fuso e' salvato con `set_values`, lo stesso service di `PUT /settings`.
    """
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, future=True)

    with Session() as session:
        session.add_all(
            [
                Transaction(
                    date=data, amount=importo, type=tipo, category_raw=categoria,
                    account="principale", source="my_finance", hash_dedup=hash_dedup,
                )
                for data, tipo, categoria, importo, hash_dedup in _TRANSAZIONI
            ]
        )
        session.commit()
        if fuso is not None:
            set_values(session, {"timezone": fuso})

    def override_get_session():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    app = FastAPI()
    app.include_router(insights_router.router)
    app.dependency_overrides[get_session] = override_get_session
    return TestClient(app)


def test_frozen_instant_is_in_different_months_in_utc_and_rome(orologio_fermo):
    """Controllo della fixture a se': i due fusi vedono due mesi diversi."""
    assert clock.local_now(ZoneInfo("UTC")) == datetime(2026, 11, 30, 23, 30, 0)
    assert clock.local_now(clock.default_tz()) == datetime(2026, 12, 1, 0, 30, 0)


def test_panels_window_uses_default_rome_timezone_when_no_setting_is_stored(orologio_fermo):
    client = _build_client(None)

    resp = client.get("/insights/panels", params={"months": 2})

    assert resp.status_code == 200
    body = resp.json()
    # A, "oggi" = 2026-12-01 (Roma): finestra dal 2026-11-01, la riga di ottobre (100.0) e' fuori.
    assert [row["year_month"] for row in body["cash_flow"]] == ["2026-11"]
    assert body["kpi"] == {"income": 1000.0, "expense": 40.0, "net": 960.0, "savings_rate": 0.96}


def test_panels_window_uses_the_timezone_stored_in_settings(orologio_fermo):
    client = _build_client("UTC")

    resp = client.get("/insights/panels", params={"months": 2})

    assert resp.status_code == 200
    body = resp.json()
    # B, "oggi" = 2026-11-30 (UTC): finestra dal 2026-10-01, la riga di ottobre (100.0) e' dentro.
    assert [row["year_month"] for row in body["cash_flow"]] == ["2026-10", "2026-11"]
    assert body["kpi"] == {"income": 1000.0, "expense": 140.0, "net": 860.0, "savings_rate": 0.86}

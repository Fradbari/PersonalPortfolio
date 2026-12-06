"""T5 (ADR-0040 p.9): non regressione di `GET /insights` e `GET /insights/panels` a orologio
fermo, scritto PRIMA di spostare "adesso" del servizio dal `datetime.utcnow()` all'orologio
nel fuso dell'utente (`clock.local_now(clock.user_tz(session))`).

L'orologio e' fermo alle 2026-11-15T12:00:00Z, cioe' le 13:00 a Roma: lontano dalla
mezzanotte, stesso giorno e stesso mese in UTC e nel fuso. Prima e dopo la modifica il
servizio deve quindi vedere lo stesso "adesso" (novembre 2026) e dare **la stessa risposta**:
questo file non deve cambiare con la modifica.

Gli attesi sono **letterali** scritti a mano (somme, arrotondamenti, ordinamenti, finestre
calcolati sulle transazioni qui sotto): nessun valore e' ricavato a runtime con le funzioni
del servizio, altrimenti il test confronterebbe il codice con se stesso.

Il DB di test non ha la chiave `timezone` in `settings`: il servizio usa il fuso di default
(`Europe/Rome`). La chiave non va inserita.

Finestre risolte da `resolve_window_start` con "adesso" = novembre 2026:
- default `months=12`: dal 2025-12-01 (dicembre 2025 .. novembre 2026);
- `months=6`: dal 2026-06-01 (giugno .. novembre 2026).
"""
from datetime import datetime, timezone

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
from app.services import insights as insights_service

# Istante fermo: 12:00 UTC (13:00 a Roma, il 15 novembre l'ora legale e' finita).
ISTANTE_UTC = datetime(2026, 11, 15, 12, 0, 0, tzinfo=timezone.utc)
ISTANTE_NAIVE = datetime(2026, 11, 15, 12, 0, 0)


class _DatetimeFermo(datetime):
    """Sottoclasse di `datetime` con `utcnow()` fisso: modello di `test_ai_turn_clock.py`."""

    @classmethod
    def utcnow(cls):
        return ISTANTE_NAIVE


@pytest.fixture
def orologio_fermo(monkeypatch):
    """Ferma ENTRAMBI gli orologi che il servizio puo' leggere allo stesso istante.

    - `app.services.insights.datetime`: l'orologio di oggi (`datetime.utcnow()`).
    - `app.services.clock._utcnow`: l'orologio dopo la modifica (`clock.local_now`).

    `raising=False` sul primo: se dopo la modifica il modulo non importasse piu' `datetime`,
    la fixture resterebbe valida senza ritocchi. Il router `insights` importa `datetime` solo
    per i tipi dei query param, non ha un proprio orologio: niente da fermare li'.
    """
    monkeypatch.setattr(insights_service, "datetime", _DatetimeFermo, raising=False)
    monkeypatch.setattr(clock, "_utcnow", lambda: ISTANTE_UTC)


# (data, tipo, categoria, importo, conto): ogni riga ha un hash univoco generato in `_seed`.
# Importi multipli di 0.5, esatti in binario: nessun rumore di virgola mobile nelle somme.
# Date lontane dalla mezzanotte e dai bordi di mese e di finestra.
_TRANSAZIONI = [
    # Mese corrente (novembre 2026), dentro entrambe le finestre.
    (datetime(2026, 11, 5, 10, 30), "income", "Stipendio", 2500.0, "principale"),
    (datetime(2026, 11, 8, 12, 0), "expense", "Alimentari", 180.5, "principale"),
    (datetime(2026, 11, 12, 18, 45), "expense", "Casa", 700.0, "principale"),
    (datetime(2026, 11, 14, 9, 15), "expense", "Trasporti", 60.0, "secondario"),
    # Mesi precedenti dentro la finestra di 6 mesi (giugno e agosto 2026 senza movimenti).
    (datetime(2026, 10, 6, 11, 0), "income", "Stipendio", 2500.0, "principale"),
    (datetime(2026, 10, 9, 13, 20), "expense", "Alimentari", 150.0, "principale"),
    (datetime(2026, 10, 18, 16, 0), "expense", "Casa", 700.0, "principale"),
    (datetime(2026, 10, 21, 19, 30), "expense", "Svago", 90.0, "secondario"),
    (datetime(2026, 9, 12, 12, 0), "expense", "Alimentari", 200.0, "principale"),
    (datetime(2026, 9, 25, 10, 0), "income", "Rimborso", 300.0, "secondario"),
    (datetime(2026, 7, 10, 14, 0), "expense", "Salute", 45.5, "principale"),
    # Dentro la finestra di 12 mesi ma fuori da quella di 6 (dicembre 2025 .. maggio 2026).
    (datetime(2026, 5, 20, 12, 0), "expense", "Viaggi", 400.0, "principale"),
    (datetime(2026, 3, 12, 12, 0), "income", "Stipendio", 2500.0, "principale"),
    (datetime(2026, 3, 18, 15, 0), "expense", "Alimentari", 220.0, "principale"),
    (datetime(2026, 2, 10, 12, 0), "expense", "Abbonamenti", 30.0, "principale"),
    (datetime(2025, 12, 15, 12, 0), "expense", "Regali", 75.0, "secondario"),
    # Fuori da entrambe le finestre (prima del 2025-12-01): li vede solo `GET /insights`.
    (datetime(2025, 11, 10, 12, 0), "expense", "Alimentari", 130.0, "principale"),
    (datetime(2025, 8, 20, 12, 0), "income", "Stipendio", 2400.0, "principale"),
    (datetime(2025, 8, 22, 12, 0), "expense", "Abbonamenti", 25.0, "secondario"),
]


@pytest.fixture
def client(orologio_fermo):
    """App con il solo router `insights`, DB in memoria e transazioni fisse."""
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
                    account=conto, source="my_finance", hash_dedup=f"tz-regression-{n:02d}",
                )
                for n, (data, tipo, categoria, importo, conto) in enumerate(_TRANSAZIONI, start=1)
            ]
        )
        session.commit()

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


# Il confronto mese su mese non dipende dalla finestra (`panels_summary` non gli passa il
# default da `months`): e' lo stesso letterale per le due chiamate dei pannelli.
# Ultimo mese con spese = novembre 2026, precedente = ottobre 2026.
_MESE_SU_MESE = {
    "current_month": "2026-11",
    "previous_month": "2026-10",
    "current": {"Alimentari": 180.5, "Casa": 700.0, "Svago": 0.0, "Trasporti": 60.0},
    "previous": {"Alimentari": 150.0, "Casa": 700.0, "Svago": 90.0, "Trasporti": 0.0},
    "delta_pct": {"Alimentari": 20.3, "Casa": 0.0, "Svago": -100.0, "Trasporti": None},
}


def test_frozen_clocks_agree_on_the_rome_wall_time(orologio_fermo):
    """Controllo della fixture a se': i due orologi fermi danno lo stesso giorno e lo stesso mese
    (15 novembre 2026), in UTC e a Roma (13:00)."""
    adesso_utc = insights_service.datetime.utcnow()
    adesso_roma = clock.local_now(clock.default_tz())

    assert adesso_utc == datetime(2026, 11, 15, 12, 0, 0)
    assert adesso_roma == datetime(2026, 11, 15, 13, 0, 0)


def test_get_insights_without_params_response_is_the_known_literal(client):
    resp = client.get("/insights")

    assert resp.status_code == 200
    assert resp.json() == {
        # Nessuna finestra: tutte le 19 transazioni, anche quelle del 2025.
        "monthly_trend": [
            {"year_month": "2025-08", "income": 2400.0, "expense": 25.0},
            {"year_month": "2025-11", "income": 0.0, "expense": 130.0},
            {"year_month": "2025-12", "income": 0.0, "expense": 75.0},
            {"year_month": "2026-02", "income": 0.0, "expense": 30.0},
            {"year_month": "2026-03", "income": 2500.0, "expense": 220.0},
            {"year_month": "2026-05", "income": 0.0, "expense": 400.0},
            {"year_month": "2026-07", "income": 0.0, "expense": 45.5},
            {"year_month": "2026-09", "income": 300.0, "expense": 200.0},
            {"year_month": "2026-10", "income": 2500.0, "expense": 940.0},
            {"year_month": "2026-11", "income": 2500.0, "expense": 940.5},
        ],
        # Solo uscite (default del router), per totale discendente, senza raggruppare la coda.
        "category_breakdown": [
            {"category_raw": "Casa", "total": 1400.0},
            {"category_raw": "Alimentari", "total": 880.5},
            {"category_raw": "Viaggi", "total": 400.0},
            {"category_raw": "Svago", "total": 90.0},
            {"category_raw": "Regali", "total": 75.0},
            {"category_raw": "Trasporti", "total": 60.0},
            {"category_raw": "Abbonamenti", "total": 55.0},
            {"category_raw": "Salute", "total": 45.5},
        ],
        "cumulative_balance": [
            {"year_month": "2025-08", "balance": 2375.0, "cumulative_balance": 2375.0},
            {"year_month": "2025-11", "balance": -130.0, "cumulative_balance": 2245.0},
            {"year_month": "2025-12", "balance": -75.0, "cumulative_balance": 2170.0},
            {"year_month": "2026-02", "balance": -30.0, "cumulative_balance": 2140.0},
            {"year_month": "2026-03", "balance": 2280.0, "cumulative_balance": 4420.0},
            {"year_month": "2026-05", "balance": -400.0, "cumulative_balance": 4020.0},
            {"year_month": "2026-07", "balance": -45.5, "cumulative_balance": 3974.5},
            {"year_month": "2026-09", "balance": 100.0, "cumulative_balance": 4074.5},
            {"year_month": "2026-10", "balance": 1560.0, "cumulative_balance": 5634.5},
            {"year_month": "2026-11", "balance": 1559.5, "cumulative_balance": 7194.0},
        ],
        # principale: entrate 9900.0 - uscite 2756.0; secondario: 300.0 - 250.0.
        "balance_by_account": [
            {"account": "principale", "balance": 7144.0},
            {"account": "secondario", "balance": 50.0},
        ],
    }


def test_get_insights_panels_default_window_is_twelve_calendar_months_response_is_the_known_literal(client):
    resp = client.get("/insights/panels")

    assert resp.status_code == 200
    # Finestra dal 2025-12-01: restano 8 mesi con movimenti (nessun mese di riempimento),
    # fuori il 2025-08 e il 2025-11.
    assert resp.json() == {
        "kpi": {"income": 7800.0, "expense": 2851.0, "net": 4949.0, "savings_rate": 0.6345},
        "cumulative_balance": [
            {"year_month": "2025-12", "balance": -75.0, "cumulative_balance": -75.0},
            {"year_month": "2026-02", "balance": -30.0, "cumulative_balance": -105.0},
            {"year_month": "2026-03", "balance": 2280.0, "cumulative_balance": 2175.0},
            {"year_month": "2026-05", "balance": -400.0, "cumulative_balance": 1775.0},
            {"year_month": "2026-07", "balance": -45.5, "cumulative_balance": 1729.5},
            {"year_month": "2026-09", "balance": 100.0, "cumulative_balance": 1829.5},
            {"year_month": "2026-10", "balance": 1560.0, "cumulative_balance": 3389.5},
            {"year_month": "2026-11", "balance": 1559.5, "cumulative_balance": 4949.0},
        ],
        "cash_flow": [
            {"year_month": "2025-12", "income": 0.0, "expense": 75.0, "net": -75.0},
            {"year_month": "2026-02", "income": 0.0, "expense": 30.0, "net": -30.0},
            {"year_month": "2026-03", "income": 2500.0, "expense": 220.0, "net": 2280.0},
            {"year_month": "2026-05", "income": 0.0, "expense": 400.0, "net": -400.0},
            {"year_month": "2026-07", "income": 0.0, "expense": 45.5, "net": -45.5},
            {"year_month": "2026-09", "income": 300.0, "expense": 200.0, "net": 100.0},
            {"year_month": "2026-10", "income": 2500.0, "expense": 940.0, "net": 1560.0},
            {"year_month": "2026-11", "income": 2500.0, "expense": 940.5, "net": 1559.5},
        ],
        # 8 categorie di spesa nella finestra: le prime 6 piu' "Altro" = Salute 45.5 + Abbonamenti 30.0.
        "category_donut": [
            {"category_raw": "Casa", "total": 1400.0},
            {"category_raw": "Alimentari", "total": 750.5},
            {"category_raw": "Viaggi", "total": 400.0},
            {"category_raw": "Svago", "total": 90.0},
            {"category_raw": "Regali", "total": 75.0},
            {"category_raw": "Trasporti", "total": 60.0},
            {"category_raw": "Altro", "total": 75.5},
        ],
        # Mesi senza entrate: 0.0 (mai null). 1/3 arrotondato a 4 decimali: 0.3333.
        "savings_trend": [
            {"year_month": "2025-12", "savings_rate": 0.0},
            {"year_month": "2026-02", "savings_rate": 0.0},
            {"year_month": "2026-03", "savings_rate": 0.912},
            {"year_month": "2026-05", "savings_rate": 0.0},
            {"year_month": "2026-07", "savings_rate": 0.0},
            {"year_month": "2026-09", "savings_rate": 0.3333},
            {"year_month": "2026-10", "savings_rate": 0.624},
            {"year_month": "2026-11", "savings_rate": 0.6238},
        ],
        "month_over_month": _MESE_SU_MESE,
    }


def test_get_insights_panels_months_6_window_response_is_the_known_literal(client):
    resp = client.get("/insights/panels", params={"months": 6})

    assert resp.status_code == 200
    # Finestra dal 2026-06-01: restano 4 mesi (luglio, settembre, ottobre, novembre 2026),
    # fuori marzo e maggio 2026 e tutto quello prima. Il confronto mese su mese non cambia.
    assert resp.json() == {
        "kpi": {"income": 5300.0, "expense": 2126.0, "net": 3174.0, "savings_rate": 0.5989},
        "cumulative_balance": [
            {"year_month": "2026-07", "balance": -45.5, "cumulative_balance": -45.5},
            {"year_month": "2026-09", "balance": 100.0, "cumulative_balance": 54.5},
            {"year_month": "2026-10", "balance": 1560.0, "cumulative_balance": 1614.5},
            {"year_month": "2026-11", "balance": 1559.5, "cumulative_balance": 3174.0},
        ],
        "cash_flow": [
            {"year_month": "2026-07", "income": 0.0, "expense": 45.5, "net": -45.5},
            {"year_month": "2026-09", "income": 300.0, "expense": 200.0, "net": 100.0},
            {"year_month": "2026-10", "income": 2500.0, "expense": 940.0, "net": 1560.0},
            {"year_month": "2026-11", "income": 2500.0, "expense": 940.5, "net": 1559.5},
        ],
        # 5 categorie nella finestra: sotto le 7, nessun "Altro".
        "category_donut": [
            {"category_raw": "Casa", "total": 1400.0},
            {"category_raw": "Alimentari", "total": 530.5},
            {"category_raw": "Svago", "total": 90.0},
            {"category_raw": "Trasporti", "total": 60.0},
            {"category_raw": "Salute", "total": 45.5},
        ],
        "savings_trend": [
            {"year_month": "2026-07", "savings_rate": 0.0},
            {"year_month": "2026-09", "savings_rate": 0.3333},
            {"year_month": "2026-10", "savings_rate": 0.624},
            {"year_month": "2026-11", "savings_rate": 0.6238},
        ],
        "month_over_month": _MESE_SU_MESE,
    }

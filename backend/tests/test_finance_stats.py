"""Service `finance` (14.7, T6): statistiche finanziarie R8 e simulatore PAC R9.

Orologio congelato alle 2026-11-15 10:00 Europe/Rome (09:00 UTC, ora solare). Mesi chiusi = fino a
2026-10; i 12 mesi chiusi vanno da 2025-11 a 2026-10. Gli attesi sono calcolati a mano.
Solo fixture inventate (regola 9): `CategoriaFinA` (Finance -), `CategoriaFinB` (Finance +),
`CategoriaSpesaX`, `CategoriaEntrataY`, conto `ContoFinA`.
"""
from __future__ import annotations

import itertools
import math
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import Category, Transaction
from app.services import clock, finance
from app.services.settings import FINANCE_EXPENSE_KEY, FINANCE_INCOME_KEY, set_values

NOW = datetime(2026, 11, 15, 10, 0, 0)
_NOW_UTC = datetime(2026, 11, 15, 9, 0, 0, tzinfo=timezone.utc)

_counter = itertools.count(1)


@pytest.fixture
def session(monkeypatch):
    monkeypatch.setattr(clock, "_utcnow", lambda: _NOW_UTC)
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
    )
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, future=True)
    with maker() as s:
        yield s


def _cfg(session, income=("CategoriaFinB",), expense=("CategoriaFinA",)):
    set_values(session, {FINANCE_INCOME_KEY: list(income), FINANCE_EXPENSE_KEY: list(expense)})


def _category(session, name: str) -> int:
    row = session.execute(select(Category).where(Category.name == name)).scalar_one_or_none()
    if row is None:
        row = Category(name=name)
        session.add(row)
        session.flush()
    return row.id


def _tx(session, when, amount, type_, category, *, account="principale", pending=False):
    session.add(
        Transaction(
            date=when,
            amount=amount,
            type=type_,
            category_id=None if pending else _category(session, category),
            category_raw=category,
            account=account,
            source="my_finance",
            hash_dedup=f"fin-stats-{next(_counter)}",
        )
    )
    session.commit()


def _months(year: int, month: int, n: int) -> list[tuple[int, int]]:
    result = []
    for _ in range(n):
        result.append((year, month))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return result


def _series(session, start, n, amount, type_, category, **kwargs):
    for year, month in _months(start[0], start[1], n):
        _tx(session, datetime(year, month, 10, 12, 0), amount, type_, category, **kwargs)


FIRST = (2025, 11)  # primo dei 12 mesi chiusi


def _closed_form(monthly: float, pct: float, months: int) -> float:
    """Valore a fine mese `months` con versamento a inizio mese: m*(1+r)*((1+r)^n - 1)/r."""
    r = (1 + pct / 100) ** (1 / 12) - 1
    return monthly * (1 + r) * ((1 + r) ** months - 1) / r


# --- R8: quota investita ----------------------------------------------------------------


def test_quota_investita(session):
    _cfg(session)
    _series(session, FIRST, 12, 2000.0, "income", "CategoriaEntrataY")
    _series(session, FIRST, 12, 200.0, "expense", "CategoriaFinA")

    stats = finance.financial_stats(session, now=NOW)

    # 12 * 200 / (12 * 2000) = 2400 / 24000 = 0.1
    assert stats["quota_investita"] == 0.1


def test_quota_null_without_income(session):
    _cfg(session)
    _series(session, FIRST, 12, 200.0, "expense", "CategoriaFinA")

    stats = finance.financial_stats(session, now=NOW)

    assert stats["quota_investita"] is None
    assert stats["costanza_pac"] == 1.0


def test_quota_counts_all_income_including_finance_plus_and_pending(session):
    _cfg(session)
    _series(session, FIRST, 12, 1000.0, "income", "CategoriaEntrataY")
    _series(session, FIRST, 12, 500.0, "income", "CategoriaFinB")
    _series(session, FIRST, 12, 500.0, "income", "CategoriaEntrataY", pending=True)
    _series(session, FIRST, 12, 300.0, "expense", "CategoriaFinA")

    stats = finance.financial_stats(session, now=NOW)

    # Entrate totali per mese: 1000 + 500 + 500 = 2000; versamenti 300 -> 3600 / 24000 = 0.15
    assert stats["quota_investita"] == 0.15
    # Capacita': 2000 - 0 spese non Finance (FinA esclusa) = 2000
    assert stats["capacita_di_risparmio"] == 2000.0


def test_stats_ignore_account(session):
    _cfg(session)
    _series(session, FIRST, 12, 2000.0, "income", "CategoriaEntrataY", account="ContoFinA")
    _series(session, FIRST, 12, 200.0, "expense", "CategoriaFinA", account="ContoFinA")

    stats = finance.financial_stats(session, now=NOW)

    assert stats["quota_investita"] == 0.1
    assert stats["capacita_di_risparmio"] == 2000.0


def test_stats_exclude_current_month_and_future(session):
    _cfg(session)
    _series(session, FIRST, 12, 2000.0, "income", "CategoriaEntrataY")
    _series(session, FIRST, 12, 200.0, "expense", "CategoriaFinA")
    # Mese corrente (fino a now) e futuro (dopo now): fuori da W e da W12.
    _tx(session, datetime(2026, 11, 10, 12), 5000.0, "income", "CategoriaEntrataY")
    _tx(session, datetime(2026, 11, 20, 12), 7000.0, "income", "CategoriaEntrataY")
    _tx(session, datetime(2026, 11, 20, 12), 999.0, "expense", "CategoriaFinA")

    stats = finance.financial_stats(session, now=NOW)

    assert stats["quota_investita"] == 0.1
    assert stats["capacita_di_risparmio"] == 2000.0


def test_stats_window_shorter_than_twelve(session):
    _cfg(session)
    # 5 mesi chiusi: 2026-06 .. 2026-10. W = 5 mesi (span 5), W12 = 5 mesi.
    _series(session, (2026, 6), 5, 1000.0, "income", "CategoriaEntrataY")
    _series(session, (2026, 6), 5, 100.0, "expense", "CategoriaFinA")

    stats = finance.financial_stats(session, now=NOW)

    assert stats["quota_investita"] == 0.1  # 500 / 5000
    assert stats["costanza_pac"] == 1.0
    assert stats["capacita_di_risparmio"] == 1000.0


# --- R8: costanza, medio, mediano -----------------------------------------------------------


def test_costanza_pac(session):
    _cfg(session)
    # Finestra W di 12 mesi (primo mese con dati = 2025-11); versamenti in 9 mesi su 12.
    _series(session, FIRST, 9, 100.0, "expense", "CategoriaFinA")

    stats = finance.financial_stats(session, now=NOW)

    # 9 / 12 = 0.75
    assert stats["costanza_pac"] == 0.75


def test_versamento_medio_mediano(session):
    _cfg(session)
    for month, amount in ((8, 100.0), (9, 100.0), (10, 400.0)):
        _tx(session, datetime(2026, month, 10, 12), amount, "expense", "CategoriaFinA")

    stats = finance.financial_stats(session, now=NOW)

    # W = 3 mesi; medio (100 + 100 + 400) / 3 = 200; mediano di [100, 100, 400] = 100
    assert stats["versamento_medio"] == 200.0
    assert stats["versamento_mediano"] == 100.0
    assert stats["costanza_pac"] == 1.0


def test_medio_mediano_only_on_months_with_deposits(session):
    _cfg(session)
    # Finestra di 4 mesi (2026-07..2026-10): versamenti 100, 0, 300, 0 -> solo 2 mesi con versamenti.
    # Il mese vuoto ha comunque una entrata Finance + (e' "mese con dati": n = 3 con 07, 08, 09).
    _tx(session, datetime(2026, 7, 10, 12), 100.0, "expense", "CategoriaFinA")
    _tx(session, datetime(2026, 8, 10, 12), 50.0, "income", "CategoriaFinB")
    _tx(session, datetime(2026, 9, 10, 12), 300.0, "expense", "CategoriaFinA")

    stats = finance.financial_stats(session, now=NOW)

    # W = 4 mesi (span da 2026-07 a 2026-10); mesi con versamenti: 07 e 09
    assert stats["costanza_pac"] == 0.5
    assert stats["versamento_medio"] == 200.0
    assert stats["versamento_mediano"] == 200.0


# --- R8: capacita' di risparmio e PAC sostenibile ----------------------------------------------


def test_capacita_e_pac_sostenibile(session):
    _cfg(session)
    _series(session, FIRST, 12, 2000.0, "income", "CategoriaEntrataY")
    _series(session, FIRST, 12, 1500.0, "expense", "CategoriaSpesaX")
    _series(session, FIRST, 12, 300.0, "expense", "CategoriaFinA")

    stats = finance.financial_stats(session, now=NOW)

    # 2000 - 1500 = 500 al mese; i versamenti Finance - non sono spese non Finance
    assert stats["capacita_di_risparmio"] == 500.0
    assert stats["pac_sostenibile"] == 500.0


def test_pac_sostenibile_floor_zero(session):
    _cfg(session)
    _series(session, FIRST, 12, 1000.0, "income", "CategoriaEntrataY")
    _series(session, FIRST, 12, 1200.0, "expense", "CategoriaSpesaX")

    stats = finance.financial_stats(session, now=NOW)

    assert stats["capacita_di_risparmio"] == -200.0
    assert stats["pac_sostenibile"] == 0.0
    # Nessuna transazione Finance: W vuota, le statistiche di W sono null.
    assert stats["quota_investita"] is None and stats["costanza_pac"] is None


def test_capacita_includes_pending_expenses(session):
    _cfg(session)
    _series(session, FIRST, 12, 2000.0, "income", "CategoriaEntrataY")
    _series(session, FIRST, 12, 1400.0, "expense", "CategoriaSpesaX")
    _series(session, FIRST, 12, 100.0, "expense", "CategoriaSpesaX", pending=True)

    stats = finance.financial_stats(session, now=NOW)

    # 2000 - (1400 + 100 in sospeso) = 500
    assert stats["capacita_di_risparmio"] == 500.0


def test_capacita_inconsistent_finance_plus_expense_counts_as_non_finance_spend(session):
    _cfg(session)
    _series(session, FIRST, 12, 2000.0, "income", "CategoriaEntrataY")
    # Categoria Finance + con tipo expense: incoerente (R2, fuori da W) ma per R8 e' una spesa non
    # presente in finance_expense_categories, quindi entra nella capacita' (applicazione letterale).
    _series(session, FIRST, 12, 50.0, "expense", "CategoriaFinB")

    stats = finance.financial_stats(session, now=NOW)

    assert stats["capacita_di_risparmio"] == 1950.0
    assert stats["quota_investita"] is None


def test_capacita_uses_only_months_since_first_transaction(session):
    _cfg(session)
    # Prima transazione dell'app in 2026-08: W12 = 3 mesi chiusi (08, 09, 10).
    _series(session, (2026, 8), 3, 1000.0, "income", "CategoriaEntrataY")
    _series(session, (2026, 8), 3, 700.0, "expense", "CategoriaSpesaX")

    stats = finance.financial_stats(session, now=NOW)

    assert stats["capacita_di_risparmio"] == 300.0
    assert stats["pac_sostenibile"] == 300.0


def test_stats_null_when_insufficient(session):
    _cfg(session)
    # Solo 2 mesi chiusi con dati Finance: R4 non da' un rate, W e' vuota.
    _series(session, (2026, 9), 2, 100.0, "expense", "CategoriaFinA")
    _series(session, (2026, 9), 2, 1000.0, "income", "CategoriaEntrataY")

    stats = finance.financial_stats(session, now=NOW)

    assert stats["quota_investita"] is None
    assert stats["costanza_pac"] is None
    assert stats["versamento_medio"] is None
    assert stats["versamento_mediano"] is None
    # W12 esiste (2 mesi chiusi dalla prima transazione): capacita' = 1000, nessuna spesa non Finance.
    assert stats["capacita_di_risparmio"] == 1000.0
    assert stats["pac_sostenibile"] == 1000.0


def test_stats_all_null_without_data(session):
    _cfg(session)

    assert finance.financial_stats(session, now=NOW) == {
        "quota_investita": None, "costanza_pac": None, "versamento_medio": None,
        "versamento_mediano": None, "capacita_di_risparmio": None, "pac_sostenibile": None,
    }


def test_summary_stats_filled(session):
    _cfg(session)
    _series(session, FIRST, 12, 2000.0, "income", "CategoriaEntrataY")
    _series(session, FIRST, 12, 1500.0, "expense", "CategoriaSpesaX")
    _series(session, FIRST, 12, 300.0, "expense", "CategoriaFinA")

    result = finance.summary(session)

    # quota 3600 / 24000 = 0.15; costanza 12/12; versamenti 300 ogni mese; capacita' 2000 - 1500
    assert result["stats"] == {
        "quota_investita": 0.15,
        "costanza_pac": 1.0,
        "versamento_medio": 300.0,
        "versamento_mediano": 300.0,
        "capacita_di_risparmio": 500.0,
        "pac_sostenibile": 500.0,
    }
    assert result["stats"] == finance.financial_stats(session, now=finance.now_local(session))


def test_stats_read_only(session):
    _cfg(session)
    _series(session, FIRST, 12, 200.0, "expense", "CategoriaFinA")
    session.commit()

    finance.financial_stats(session, now=NOW)

    assert not session.new and not session.dirty and not session.deleted


# --- R9: simulatore PAC ---------------------------------------------------------------------


def test_simulate_zero_return():
    result = finance.simulate_pac(100, 1, 0)

    assert result["total_contributed"] == 1200.0
    assert result["projected_value"] == 1200.0
    assert result["yearly"] == [{"year": 1, "contributed": 1200.0, "value": 1200.0}]
    assert (result["monthly"], result["years"], result["annual_return_pct"]) == (100.0, 1, 0.0)


def test_simulate_zero_return_default_and_two_years():
    result = finance.simulate_pac(100, 2)

    # r = 0: nessun interesse, value = contributed (iterazione, nessuna divisione per zero).
    assert result["yearly"] == [
        {"year": 1, "contributed": 1200.0, "value": 1200.0},
        {"year": 2, "contributed": 2400.0, "value": 2400.0},
    ]
    assert result["total_contributed"] == 2400.0
    assert result["projected_value"] == 2400.0


def test_simulate_positive_return():
    result = finance.simulate_pac(100, 1, 12)

    r = 1.12 ** (1 / 12) - 1
    expected = round(100 * (1 + r) * ((1 + r) ** 12 - 1) / r, 2)
    # (1+r)^12 = 1.12 -> 100 * (1+r) * 0.12 / r, circa 1276.7
    assert result["projected_value"] == pytest.approx(expected, abs=0.011)
    assert result["projected_value"] == pytest.approx(1276.7, abs=0.1)
    assert result["total_contributed"] == 1200.0
    assert result["yearly"][0]["contributed"] == 1200.0


def test_simulate_positive_return_two_years():
    result = finance.simulate_pac(100, 2, 12)

    # (1+r)^24 = 1.2544 -> 100 * (1+r) * 0.2544 / r, circa 2706.5
    assert len(result["yearly"]) == 2
    assert result["yearly"][1]["year"] == 2
    assert result["yearly"][1]["contributed"] == 2400.0
    assert result["yearly"][1]["value"] == pytest.approx(_closed_form(100, 12, 24), abs=0.011)
    assert result["yearly"][1]["value"] == pytest.approx(2706.5, abs=0.1)
    assert result["yearly"][0]["value"] == pytest.approx(_closed_form(100, 12, 12), abs=0.011)
    assert result["projected_value"] == result["yearly"][1]["value"]
    assert result["total_contributed"] == 2400.0


def test_simulate_negative_return():
    result = finance.simulate_pac(100, 2, -10)

    # (1+r)^12 = 0.9, (1+r)^24 = 0.81: circa 1133.96 dopo 1 anno e 2154.50 dopo 2.
    assert len(result["yearly"]) == 2
    assert result["projected_value"] < 2400.0
    assert result["yearly"][0]["value"] == pytest.approx(_closed_form(100, -10, 12), abs=0.011)
    assert result["yearly"][1]["value"] == pytest.approx(_closed_form(100, -10, 24), abs=0.011)
    assert result["yearly"][0]["value"] == pytest.approx(1134.0, abs=0.1)
    assert result["yearly"][1]["value"] == pytest.approx(2154.5, abs=0.1)
    assert result["total_contributed"] == 2400.0


def test_simulate_rounding_is_two_decimals():
    result = finance.simulate_pac(33.333, 1, 7.5)

    assert result["monthly"] == 33.33
    assert result["total_contributed"] == 399.96
    assert result["projected_value"] == round(result["projected_value"], 2)


def test_simulate_monthly_rounded_before_any_calculation():
    result = finance.simulate_pac(33.333, 1, 0)

    assert result["monthly"] == 33.33
    assert result["total_contributed"] == 399.96
    assert result["projected_value"] == 399.96
    assert result["yearly"] == [{"year": 1, "contributed": 399.96, "value": 399.96}]


def test_simulate_boundaries_accepted():
    top = finance.simulate_pac(1_000_000, 50, 50)
    bottom = finance.simulate_pac(0.01, 1, -50)

    assert len(top["yearly"]) == 50 and math.isfinite(top["projected_value"])
    assert bottom["total_contributed"] == 0.12
    assert bottom["projected_value"] < bottom["total_contributed"]


@pytest.mark.parametrize("monthly", [0, -5, 1_000_001, float("nan"), float("inf"), True, "100", None])
def test_simulate_invalid_monthly(monthly):
    with pytest.raises(finance.InvalidSimulation) as excinfo:
        finance.simulate_pac(monthly, 10, 0)

    assert excinfo.value.message == finance.PAC_MONTHLY_MESSAGE == "Importo mensile non valido."
    assert isinstance(excinfo.value, ValueError)


@pytest.mark.parametrize("years", [0, 51, -1, 1.5, float("nan"), float("inf"), True, "10", None])
def test_simulate_invalid_years(years):
    with pytest.raises(finance.InvalidSimulation) as excinfo:
        finance.simulate_pac(100, years, 0)

    assert excinfo.value.message == finance.PAC_YEARS_MESSAGE == "Durata non valida: da 1 a 50 anni."


@pytest.mark.parametrize("pct", [50.5, -50.5, 1000, float("nan"), float("inf"), float("-inf"), True, "5"])
def test_simulate_invalid_return(pct):
    with pytest.raises(finance.InvalidSimulation) as excinfo:
        finance.simulate_pac(100, 10, pct)

    assert excinfo.value.message == finance.PAC_RETURN_MESSAGE == "Rendimento non valido: da -50 a 50%."

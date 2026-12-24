"""Service `finance` (14.7, T5): perimetro, contributo, rate, obiettivi, top spese, scenario.

Orologio congelato alle 2026-11-15 10:00 Europe/Rome (09:00 UTC, ora solare). Mesi chiusi = fino a
2026-10; i 12 mesi chiusi vanno da 2025-11 a 2026-10. Gli attesi sono letterali calcolati a mano.
Solo fixture inventate (regola 9): `CategoriaFinA` (Finance -), `CategoriaFinB` (Finance +),
`CategoriaSpesaX`, `CategoriaSpesaZ`, `CategoriaEntrataY`, conto `ContoFinA`, `Obiettivo di prova`.
"""
from __future__ import annotations

import itertools
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import Category, SavingsGoal, Transaction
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
            hash_dedup=f"fin-svc-{next(_counter)}",
        )
    )
    session.commit()


def _months(year: int, month: int, n: int) -> list[tuple[int, int]]:
    result = []
    for _ in range(n):
        result.append((year, month))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return result


def _series(session, start: tuple[int, int], n: int, amount, type_, category):
    for year, month in _months(start[0], start[1], n):
        _tx(session, datetime(year, month, 10, 12, 0), amount, type_, category)


def _total(session) -> float:
    return round(sum(m["contributo"] for m in finance.monthly_contributions(session, now=NOW)), 2)


def _goal(session, *, target=1000.0, start=date(2026, 1, 1), due=None) -> SavingsGoal:
    goal = SavingsGoal(title="Obiettivo di prova", target_amount=target, start_date=start, due_date=due)
    session.add(goal)
    session.commit()
    return goal


# --- contributo (R2, R3) ------------------------------------------------------------


def test_contribution_formula(session):
    _cfg(session)
    _tx(session, datetime(2026, 10, 10, 12), 200.0, "expense", "CategoriaFinA")
    _tx(session, datetime(2026, 10, 12, 12), 50.0, "income", "CategoriaFinB")

    last = finance.monthly_contributions(session, now=NOW)[-1]

    assert last == {"month": "2026-10", "versamenti": 200.0, "entrate_finance": 50.0, "contributo": 250.0}


def test_expense_amount_counts_as_absolute_value(session):
    _cfg(session)
    _tx(session, datetime(2026, 10, 10, 12), -75.5, "expense", "CategoriaFinA")

    last = finance.monthly_contributions(session, now=NOW)[-1]

    assert (last["versamenti"], last["contributo"]) == (75.5, 75.5)


def test_account_name_ignored(session):
    _cfg(session)
    _tx(session, datetime(2026, 10, 10, 12), 300.0, "expense", "CategoriaSpesaX", account="ContoFinA")

    assert _total(session) == 0.0


def test_finance_category_counts_on_any_account(session):
    _cfg(session)
    _tx(session, datetime(2026, 10, 10, 12), 100.0, "expense", "CategoriaFinA", account="ContoFinA")
    _tx(session, datetime(2026, 10, 11, 12), 20.0, "expense", "CategoriaFinA", account="principale")

    assert _total(session) == 120.0


def test_pending_excluded_and_counted(session):
    _cfg(session)
    _tx(session, datetime(2026, 10, 10, 12), 100.0, "expense", "CategoriaFinA", pending=True)
    # In sospeso ma con un nome fuori dal perimetro: non e' contata.
    _tx(session, datetime(2026, 10, 11, 12), 100.0, "expense", "CategoriaSpesaX", pending=True)

    result = finance.summary(session)

    assert _total(session) == 0.0
    assert result["pending_count"] == 1


def test_inconsistent_type_excluded(session):
    _cfg(session)
    _tx(session, datetime(2026, 10, 10, 12), 80.0, "income", "CategoriaFinA")

    assert _total(session) == 0.0
    assert finance.inconsistent(session, now=NOW) == [
        {"category": "CategoriaFinA", "type": "income", "count": 1}
    ]
    assert finance.summary(session)["inconsistent_count"] == 1
    # Una riga incoerente non e' un "mese con dati".
    assert finance.rate(session, now=NOW) == (None, None, 0)


def test_inconsistent_both_directions(session):
    _cfg(session)
    _tx(session, datetime(2026, 10, 10, 12), 80.0, "income", "CategoriaFinA")
    _tx(session, datetime(2026, 9, 10, 12), 10.0, "expense", "CategoriaFinB")
    _tx(session, datetime(2026, 9, 11, 12), 10.0, "expense", "CategoriaFinB")

    assert finance.inconsistent(session, now=NOW) == [
        {"category": "CategoriaFinA", "type": "income", "count": 1},
        {"category": "CategoriaFinB", "type": "expense", "count": 2},
    ]


def test_future_excluded(session):
    _cfg(session)
    _tx(session, datetime(2026, 12, 1, 12), 100.0, "expense", "CategoriaFinA")
    # Stesso mese di `now` ma dopo le 10:00: nessun futuro (R1).
    _tx(session, datetime(2026, 11, 15, 11, 0), 100.0, "expense", "CategoriaFinA")

    assert _total(session) == 0.0
    assert finance.current_month_contribution(session, now=NOW)["contributo"] == 0.0
    goal = _goal(session)
    assert finance.goal_view(session, goal, now=NOW, rate=None)["progress"] == 0.0


def test_current_month_counts_up_to_now(session):
    _cfg(session)
    _tx(session, datetime(2026, 11, 2, 12), 30.0, "expense", "CategoriaFinA")

    assert finance.current_month_contribution(session, now=NOW) == {
        "month": "2026-11", "versamenti": 30.0, "entrate_finance": 0.0, "contributo": 30.0,
    }
    # Il mese corrente non e' tra i mesi chiusi.
    assert _total(session) == 0.0


def test_padding_twelve_months(session):
    _cfg(session)
    _tx(session, datetime(2026, 10, 10, 12), 10.0, "expense", "CategoriaFinA")

    monthly = finance.monthly_contributions(session, now=NOW)

    assert len(monthly) == 12
    assert monthly[0]["month"] == "2025-11"
    assert monthly[-1]["month"] == "2026-10"
    assert monthly[0] == {"month": "2025-11", "versamenti": 0.0, "entrate_finance": 0.0, "contributo": 0.0}


def test_no_config_means_no_contribution(session):
    _tx(session, datetime(2026, 10, 10, 12), 10.0, "expense", "CategoriaFinA")

    result = finance.summary(session)

    assert result["configured"] is False
    assert result["monthly"][-1]["contributo"] == 0.0
    assert result["rate"] is None


# --- rate (R4) ----------------------------------------------------------------------


def test_rate_basis_12(session):
    _cfg(session)
    _series(session, (2025, 11), 12, 100.0, "expense", "CategoriaFinA")

    assert finance.rate(session, now=NOW) == (100.0, 12, 12)


def test_rate_short_history(session):
    _cfg(session)
    _series(session, (2026, 7), 4, 100.0, "expense", "CategoriaFinA")

    assert finance.rate(session, now=NOW) == (100.0, 4, 4)


def test_rate_sparse_months(session):
    _cfg(session)
    for month in (1, 5, 10):
        _tx(session, datetime(2026, month, 10, 12), 120.0, "expense", "CategoriaFinA")

    # n = 3 mesi con dati; span gen..ott = 10; finestra = 10 mesi; 360 / 10 = 36.0.
    assert finance.rate(session, now=NOW) == (36.0, 10, 3)


def test_rate_insufficient(session):
    _cfg(session)
    _tx(session, datetime(2026, 9, 10, 12), 100.0, "expense", "CategoriaFinA")
    _tx(session, datetime(2026, 10, 10, 12), 100.0, "expense", "CategoriaFinA")
    # Il mese corrente non e' chiuso: non conta come mese con dati.
    _tx(session, datetime(2026, 11, 10, 12), 100.0, "expense", "CategoriaFinA")

    assert finance.rate(session, now=NOW) == (None, None, 2)
    goal = _goal(session)
    view = finance.goal_view(session, goal, now=NOW, rate=None)
    assert view["status"] == "insufficient_data"
    assert view["eta_month"] is None
    assert view["on_track"] is None


# --- obiettivi (R5) -----------------------------------------------------------------


def _seed_progress_600(session):
    _cfg(session)
    _tx(session, datetime(2026, 3, 10, 12), 400.0, "expense", "CategoriaFinA")
    _tx(session, datetime(2026, 10, 10, 12), 200.0, "income", "CategoriaFinB")
    # Prima dello start_date: non entra nel progresso.
    _tx(session, datetime(2025, 12, 31, 12), 50.0, "expense", "CategoriaFinA")


def test_goal_projected(session):
    _seed_progress_600(session)
    goal = _goal(session, target=1000.0, start=date(2026, 1, 1))

    view = finance.goal_view(session, goal, now=NOW, rate=100.0)

    assert view == {
        "id": goal.id,
        "title": "Obiettivo di prova",
        "target_amount": 1000.0,
        "start_date": "2026-01-01",
        "due_date": None,
        "progress": 600.0,
        "remaining": 400.0,
        "pct": 60.0,
        "eta_month": "2027-03",
        "status": "projected",
        "on_track": None,
    }


def test_goal_eta_year_carry(session):
    _seed_progress_600(session)
    goal = _goal(session)

    # 400 / 50 = 8 mesi da 2026-11 -> 2027-07.
    assert finance.goal_view(session, goal, now=NOW, rate=50.0)["eta_month"] == "2027-07"
    # 400 / 30 = 13.33 -> 14 mesi da 2026-11 -> 2028-01.
    assert finance.goal_view(session, goal, now=NOW, rate=30.0)["eta_month"] == "2028-01"


def test_goal_reached(session):
    _cfg(session)
    _tx(session, datetime(2026, 3, 10, 12), 600.0, "expense", "CategoriaFinA")
    _tx(session, datetime(2026, 10, 10, 12), 400.0, "income", "CategoriaFinB")
    exact = _goal(session, target=1000.0)
    over = _goal(session, target=800.0)

    view = finance.goal_view(session, exact, now=NOW, rate=None)
    assert (view["status"], view["eta_month"], view["remaining"], view["pct"]) == ("reached", None, 0.0, 100.0)
    assert view["on_track"] is None

    view_over = finance.goal_view(session, over, now=NOW, rate=100.0)
    assert (view_over["status"], view_over["eta_month"]) == ("reached", None)
    assert view_over["pct"] == 100.0  # 125% limitato a 100


def test_goal_unreachable(session):
    _cfg(session)
    for month in (1, 2, 3):
        _tx(session, datetime(2025, month, 10, 12), 100.0, "expense", "CategoriaFinA")
    goal = _goal(session, target=1000.0, start=date(2025, 1, 1))

    # n = 3; span 2025-01..2026-10 = 22; finestra = 12 mesi (2025-11..2026-10) tutti a 0.
    computed = finance.rate(session, now=NOW)
    assert computed == (0.0, 12, 3)

    view = finance.goal_view(session, goal, now=NOW, rate=computed[0])
    assert (view["status"], view["eta_month"], view["progress"]) == ("unreachable", None, 300.0)


def test_on_track_false(session):
    _seed_progress_600(session)
    late = _goal(session, due=date(2027, 1, 31))
    same_month = _goal(session, due=date(2027, 3, 1))
    no_due = _goal(session)

    assert finance.goal_view(session, late, now=NOW, rate=100.0)["on_track"] is False
    assert finance.goal_view(session, same_month, now=NOW, rate=100.0)["on_track"] is True
    assert finance.goal_view(session, no_due, now=NOW, rate=100.0)["on_track"] is None
    # Senza ETA (dati insufficienti) niente verdetto, anche con scadenza.
    assert finance.goal_view(session, late, now=NOW, rate=None)["on_track"] is None


# --- top spese (R7) -----------------------------------------------------------------


def test_top_expenses_excludes_finance(session):
    _cfg(session)
    _series(session, (2025, 11), 12, 500.0, "expense", "CategoriaFinA")
    _series(session, (2025, 11), 12, 120.0, "expense", "CategoriaSpesaX")
    _tx(session, datetime(2026, 3, 20, 12), 720.0, "expense", "CategoriaSpesaZ")
    _tx(session, datetime(2026, 5, 5, 12), 999.0, "expense", "CategoriaSpesaX", pending=True)
    _tx(session, datetime(2026, 11, 5, 12), 5000.0, "expense", "CategoriaSpesaX")
    _tx(session, datetime(2026, 10, 5, 12), 2000.0, "income", "CategoriaEntrataY")

    result = finance.top_expenses(session, now=NOW)

    # X: 12 * 120 = 1440 / 12 = 120.0 (in sospeso e mese corrente esclusi); Z: 720 / 12 = 60.0.
    assert result == [
        {"categoria": "CategoriaSpesaX", "media_mensile": 120.0},
        {"categoria": "CategoriaSpesaZ", "media_mensile": 60.0},
    ]
    assert all(item["categoria"] != "CategoriaFinA" for item in result)


def test_top_expenses_empty_without_closed_history(session):
    _cfg(session)
    assert finance.top_expenses(session, now=NOW) == []
    _tx(session, datetime(2026, 11, 3, 12), 10.0, "expense", "CategoriaSpesaX")
    assert finance.top_expenses(session, now=NOW) == []


# --- scenario ------------------------------------------------------------------------


def test_scenario_delta(session):
    _cfg(session)
    _series(session, (2025, 11), 12, 300.0, "expense", "CategoriaSpesaX")
    goal = _goal(session)

    result = finance.scenario(session, category="CategoriaSpesaX", reduce_pct=10)

    assert result["category"] == "CategoriaSpesaX"
    assert result["monthly_expense_avg"] == 300.0
    assert result["monthly_delta"] == 30.0
    # Nessun movimento Finance: rate non calcolabile, stati invariati.
    assert result["rate_before"] is None and result["rate_after"] is None
    assert result["goals"] == [
        {
            "id": goal.id,
            "status_before": "insufficient_data",
            "eta_month_before": None,
            "status_after": "insufficient_data",
            "eta_month_after": None,
        }
    ]


def test_scenario_rate_and_eta_improve(session):
    _cfg(session)
    _series(session, (2025, 11), 12, 100.0, "expense", "CategoriaFinA")
    _series(session, (2025, 11), 12, 300.0, "expense", "CategoriaSpesaX")
    goal = _goal(session, target=2000.0, start=date(2026, 1, 1))

    result = finance.scenario(session, category="CategoriaSpesaX", reduce_pct=10)

    # Progresso gen-ott 2026 = 1000, restano 1000: 1000/100 = 10 mesi, 1000/130 = 7.69 -> 8 mesi.
    assert (result["rate_before"], result["rate_after"]) == (100.0, 130.0)
    assert result["goals"] == [
        {
            "id": goal.id,
            "status_before": "projected",
            "eta_month_before": "2027-09",
            "status_after": "projected",
            "eta_month_after": "2027-07",
        }
    ]


def test_scenario_in_perimeter(session):
    _cfg(session)
    _category(session, "CategoriaFinA")
    _category(session, "CategoriaFinB")
    session.commit()

    with pytest.raises(finance.CategoryInPerimeter):
        finance.scenario(session, category="CategoriaFinA", reduce_pct=10)
    with pytest.raises(finance.CategoryInPerimeter):
        finance.scenario(session, category="CategoriaFinB", reduce_pct=10)


def test_scenario_unknown(session):
    _cfg(session)

    with pytest.raises(finance.CategoryNotFound):
        finance.scenario(session, category="CategoriaFantasma", reduce_pct=10)


# --- summary --------------------------------------------------------------------------


def test_missing_categories(session):
    _cfg(session, income=("CategoriaFantasma",), expense=("CategoriaFinA",))
    _category(session, "CategoriaFinA")
    session.commit()

    result = finance.summary(session)

    assert result["configured"] is True
    assert result["missing_categories"] == ["CategoriaFantasma"]
    assert result["income_categories"] == ["CategoriaFantasma"]
    assert result["expense_categories"] == ["CategoriaFinA"]


def test_summary_unconfigured_shape(session):
    result = finance.summary(session)

    assert result["configured"] is False
    assert len(result["monthly"]) == 12
    assert result["current_month"] == {
        "month": "2026-11", "versamenti": 0.0, "entrate_finance": 0.0, "contributo": 0.0,
    }
    assert (result["n_mesi_con_dati"], result["rate"], result["rate_basis"]) == (0, None, None)
    assert (result["avg_contributo_3"], result["avg_contributo_12"], result["savings_rate"]) == (0.0, 0.0, 0.0)
    assert result["stats"] == {
        "quota_investita": None, "costanza_pac": None, "versamento_medio": None,
        "versamento_mediano": None, "capacita_di_risparmio": None, "pac_sostenibile": None,
    }


def test_summary_averages_and_savings_rate_and_read_only(session):
    _cfg(session)
    _tx(session, datetime(2026, 10, 10, 12), 120.0, "expense", "CategoriaFinA")
    _tx(session, datetime(2026, 10, 11, 12), 400.0, "expense", "CategoriaSpesaX")
    _tx(session, datetime(2026, 10, 12, 12), 1000.0, "income", "CategoriaEntrataY")
    _tx(session, datetime(2026, 11, 2, 12), 30.0, "expense", "CategoriaFinA")

    result = finance.summary(session)

    # Ultimi 3 mesi chiusi: 0, 0, 120 -> 40.0; 12 mesi: 120 / 12 = 10.0.
    assert (result["avg_contributo_3"], result["avg_contributo_12"]) == (40.0, 10.0)
    # Sui 12 mesi chiusi: entrate 1000, uscite 120 + 400 = 520 -> (1000 - 520) / 1000 = 0.48.
    assert result["savings_rate"] == 0.48
    assert result["current_month"]["contributo"] == 30.0
    assert not session.new and not session.dirty and not session.deleted


def test_advice_disclaimer_constant():
    assert finance.ADVICE_DISCLAIMER == "Indicazioni generali basate sui tuoi dati, non è consulenza finanziaria."

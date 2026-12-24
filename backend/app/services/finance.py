"""Service `finance` (14.7, T5): perimetro Finanza, contributo al risparmio, rate, obiettivi,
scenario di riduzione di una spesa. Calcoli deterministici R1-R7 del piano `finanza-obiettivi`.

SOLA LETTURA: nessuna scrittura, nessun commit, nessun flush. L'AI commenta soltanto i numeri
calcolati qui (ADR-0023, ADR-0032).

Formula unica (D2): `contributo_mese = somma |importo Finance -| + somma importo Finance +`.
Il filtro e' solo sulla CATEGORIA (D1.1), mai sul conto.

Convenzioni di calendario: i mesi sono interi progressivi `anno * 12 + (mese - 1)`; "adesso" e'
sempre passato dal chiamante (`now_local`), mai letto qui dentro (R1). Nessuna transazione con
`date > now` entra in nessun calcolo (ADR-0043). Importi in risposta `round(x, 2)`, frazioni
`round(x, 4)` (R6). Il `rate` restituito e' gia' arrotondato a 2 decimali e con quel valore si
calcolano ETA e scenario, cosi' i numeri mostrati sono coerenti fra loro.
"""
from __future__ import annotations

import math
import statistics
from datetime import date, datetime, time

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.models import Category, SavingsGoal, Transaction
from app.services import clock
from app.services import settings as settings_service
from app.services.insights import savings_rate_fraction

ADVICE_DISCLAIMER: str = "Indicazioni generali basate sui tuoi dati, non è consulenza finanziaria."

_MIN_MONTHS_FOR_RATE = 3
_MAX_WINDOW = 12

PAC_MONTHLY_MESSAGE: str = "Importo mensile non valido."
PAC_YEARS_MESSAGE: str = "Durata non valida: da 1 a 50 anni."
PAC_RETURN_MESSAGE: str = "Rendimento non valido: da -50 a 50%."

_PAC_MAX_MONTHLY = 1_000_000
_PAC_MAX_YEARS = 50
_PAC_MAX_RETURN_PCT = 50


class CategoryNotFound(Exception):
    """La categoria richiesta non esiste in `categories`."""


class CategoryInPerimeter(Exception):
    """La categoria fa parte di una delle due liste Finanza."""


class CategoryNotExpense(Exception):
    """La categoria ha transazioni di entrata e nessuna di spesa."""


class InvalidSimulation(ValueError):
    """Parametri del simulatore PAC non validi; `message` e' una delle costanti `PAC_*_MESSAGE`."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


# --- Calendario -----------------------------------------------------------------


def _idx(moment: datetime | date) -> int:
    return moment.year * 12 + moment.month - 1


def _ym(idx: int) -> str:
    year, zero_based = divmod(idx, 12)
    return f"{year:04d}-{zero_based + 1:02d}"


def _idx_of_ym(year_month: str) -> int:
    year, month = year_month.split("-")
    return int(year) * 12 + int(month) - 1


def _first_of(idx: int) -> datetime:
    year, zero_based = divmod(idx, 12)
    return datetime(year, zero_based + 1, 1)


# --- Perimetro e orologio ---------------------------------------------------------


def perimeter(session: Session) -> tuple[list[str], list[str]]:
    """(categorie Finance +, categorie Finance -) dalle impostazioni. `_coerce` garantisce liste
    di sole stringhe anche con un valore alterato a mano."""
    income, _ = settings_service.get_effective(settings_service.FINANCE_INCOME_KEY, session)
    expense, _ = settings_service.get_effective(settings_service.FINANCE_EXPENSE_KEY, session)
    return list(income or []), list(expense or [])


def now_local(session: Session) -> datetime:
    """R1: adesso nel fuso dell'utente, naive come le date del DB."""
    return clock.local_now(clock.user_tz(session))


def _classify(name: str, type_: str, income: set[str], expense: set[str]) -> str | None:
    """R2. `"exp"` = Finance -, `"inc"` = Finance +, `"bad"` = categoria Finance con tipo
    incoerente (fuori dai calcoli), `None` = categoria non Finance."""
    if name in expense and type_ == "expense":
        return "exp"
    if name in income and type_ == "income":
        return "inc"
    if name in income or name in expense:
        return "bad"
    return None


# --- Query di base ----------------------------------------------------------------


def _grouped_rows(session: Session, *, start: datetime | None, now: datetime) -> list[tuple]:
    """(mese, tipo, nome categoria, somma importi, somma |importo|, righe) per le sole righe con
    categoria canonica (join interno: le `category_id` NULL restano fuori) e `date <= now`."""
    stmt = (
        select(
            func.strftime("%Y-%m", Transaction.date).label("ym"),
            Transaction.type,
            Category.name,
            func.sum(Transaction.amount),
            func.sum(func.abs(Transaction.amount)),
            func.count(),
        )
        .select_from(Transaction)
        .join(Category, Category.id == Transaction.category_id)
        .where(Transaction.date <= now)
    )
    if start is not None:
        stmt = stmt.where(Transaction.date >= start)
    stmt = stmt.group_by("ym", Transaction.type, Category.name)
    return [tuple(row) for row in session.execute(stmt).all()]


def _finance_by_month(
    session: Session, *, now: datetime, income: list[str], expense: list[str]
) -> dict[str, dict]:
    """Mese -> {"versamenti", "entrate_finance", "n"} sulle sole righe Finance coerenti (R2/R3),
    su tutto lo storico fino a `now`. `n` conta le righe: serve a R4 ("mese con dati")."""
    result: dict[str, dict] = {}
    if not income and not expense:
        return result
    income_set, expense_set = set(income), set(expense)
    for ym, type_, name, total, abs_total, count in _grouped_rows(session, start=None, now=now):
        kind = _classify(name, type_, income_set, expense_set)
        if kind not in ("exp", "inc"):
            continue
        entry = result.setdefault(ym, {"versamenti": 0.0, "entrate_finance": 0.0, "n": 0})
        if kind == "exp":
            entry["versamenti"] += abs_total or 0.0
        else:
            entry["entrate_finance"] += total or 0.0
        entry["n"] += count
    return result


def _month_entry(by_month: dict[str, dict], year_month: str) -> dict:
    raw = by_month.get(year_month)
    versamenti = raw["versamenti"] if raw else 0.0
    entrate = raw["entrate_finance"] if raw else 0.0
    return {
        "month": year_month,
        "versamenti": round(versamenti, 2),
        "entrate_finance": round(entrate, 2),
        "contributo": round(versamenti + entrate, 2),
    }


def _contributo(raw: dict | None) -> float:
    return (raw["versamenti"] + raw["entrate_finance"]) if raw else 0.0


def _monthly_from_map(by_month: dict[str, dict], *, cur: int, months: int) -> list[dict]:
    return [_month_entry(by_month, _ym(i)) for i in range(cur - months, cur)]


def _rate_window(by_month: dict[str, dict], *, cur: int) -> tuple[list[str], int]:
    """R4: (mesi chiusi della finestra del rate, n_mesi_con_dati). Finestra vuota se i mesi
    chiusi con dati sono meno di 3."""
    closed = sorted(ym for ym, raw in by_month.items() if raw["n"] > 0 and _idx_of_ym(ym) < cur)
    if len(closed) < _MIN_MONTHS_FOR_RATE:
        return [], len(closed)
    span = cur - _idx_of_ym(closed[0])
    basis = min(_MAX_WINDOW, span)
    return [_ym(i) for i in range(cur - basis, cur)], len(closed)


def _rate_from_map(by_month: dict[str, dict], *, cur: int) -> tuple[float | None, int | None, int]:
    window, n_months = _rate_window(by_month, cur=cur)
    if not window:
        return None, None, n_months
    total = sum(_contributo(by_month.get(ym)) for ym in window)
    return round(total / len(window), 2), len(window), n_months


def _w12_months(session: Session, *, now: datetime) -> list[str]:
    """R8 `W12`: ultimi `min(12, m)` mesi chiusi, con `m` = mesi chiusi dal primo mese con una
    qualsiasi transazione dell'app (vuota se nessuna o se la prima e' nel mese corrente)."""
    first = session.execute(select(func.min(Transaction.date)).where(Transaction.date <= now)).scalar()
    if first is None:
        return []
    cur = _idx(now)
    closed_since_first = cur - _idx(first)
    if closed_since_first <= 0:
        return []
    window = min(_MAX_WINDOW, closed_since_first)
    return [_ym(i) for i in range(cur - window, cur)]


def _expense_sum_by_category(
    session: Session,
    *,
    months: list[str],
    exclude: list[str] | None = None,
    only: str | None = None,
) -> dict[str, float]:
    """Somma delle `type == "expense"` per nome categoria sui `months` (chiusi, consecutivi).
    Esclude le `category_id` NULL (join interno) e le categorie in `exclude`."""
    if not months:
        return {}
    start = _first_of(_idx_of_ym(months[0]))
    end = _first_of(_idx_of_ym(months[-1]) + 1)
    stmt = (
        select(Category.name, func.sum(Transaction.amount))
        .select_from(Transaction)
        .join(Category, Category.id == Transaction.category_id)
        .where(Transaction.type == "expense", Transaction.date >= start, Transaction.date < end)
        .group_by(Category.name)
    )
    if exclude:
        stmt = stmt.where(Category.name.not_in(exclude))
    if only is not None:
        stmt = stmt.where(Category.name == only)
    return {name: float(total or 0.0) for name, total in session.execute(stmt).all()}


# --- API pubblica: contributo -----------------------------------------------------


def monthly_contributions(session: Session, *, now: datetime, months: int = 12) -> list[dict]:
    """Ultimi `months` mesi CHIUSI in ordine crescente, con padding a 0 per i mesi senza movimenti."""
    income, expense = perimeter(session)
    by_month = _finance_by_month(session, now=now, income=income, expense=expense)
    return _monthly_from_map(by_month, cur=_idx(now), months=months)


def current_month_contribution(session: Session, *, now: datetime) -> dict:
    """Contributo del mese corrente (fino a `now`)."""
    income, expense = perimeter(session)
    by_month = _finance_by_month(session, now=now, income=income, expense=expense)
    return _month_entry(by_month, _ym(_idx(now)))


def rate(session: Session, *, now: datetime) -> tuple[float | None, int | None, int]:
    """R4: (rate, rate_basis, n_mesi_con_dati)."""
    income, expense = perimeter(session)
    by_month = _finance_by_month(session, now=now, income=income, expense=expense)
    return _rate_from_map(by_month, cur=_idx(now))


def _inconsistent_rows(
    session: Session, *, now: datetime, income: list[str], expense: list[str]
) -> list[dict]:
    """R2 sui 12 mesi chiusi + mese corrente."""
    if not income and not expense:
        return []
    income_set, expense_set = set(income), set(expense)
    start = _first_of(_idx(now) - _MAX_WINDOW)
    counts: dict[tuple[str, str], int] = {}
    for _ym_, type_, name, _total, _abs_total, count in _grouped_rows(session, start=start, now=now):
        if _classify(name, type_, income_set, expense_set) == "bad":
            counts[(name, type_)] = counts.get((name, type_), 0) + count
    return [
        {"category": name, "type": type_, "count": count}
        for (name, type_), count in sorted(counts.items())
    ]


def inconsistent(session: Session, *, now: datetime) -> list[dict]:
    """Righe con categoria Finance e tipo incoerente (R2): fuori dai calcoli, qui solo contate."""
    income, expense = perimeter(session)
    return _inconsistent_rows(session, now=now, income=income, expense=expense)


# --- API pubblica: obiettivi ------------------------------------------------------


def _goal_progress(
    session: Session, goal: SavingsGoal, *, now: datetime, income: list[str], expense: list[str]
) -> float:
    """R5: somma del contributo Finance con `start_date <= date <= now`."""
    if not income and not expense:
        return 0.0
    income_set, expense_set = set(income), set(expense)
    start = datetime.combine(goal.start_date, time.min)
    total = 0.0
    for _ym_, type_, name, amount, abs_amount, _count in _grouped_rows(session, start=start, now=now):
        kind = _classify(name, type_, income_set, expense_set)
        if kind == "exp":
            total += abs_amount or 0.0
        elif kind == "inc":
            total += amount or 0.0
    return total


def _goal_dict(goal: SavingsGoal, *, progress: float, now: datetime, rate: float | None) -> dict:
    target = float(goal.target_amount)
    progress_r = round(progress, 2)
    remaining = round(target - progress_r, 2)
    eta_month: str | None = None
    if remaining <= 0:
        status = "reached"
    elif rate is None:
        status = "insufficient_data"
    elif rate <= 0:
        status = "unreachable"
    else:
        months = round(remaining / rate, 6)  # puo' essere `inf` con target enormi
        # Oltre l'anno 9999 non esiste un mese rappresentabile (il confronto `on_track` e' tra stringhe).
        if months >= 10000 * 12 - _idx(now) - 1:
            status = "unreachable"
        else:
            status = "projected"
            eta_month = _ym(_idx(now) + math.ceil(months))

    on_track: bool | None = None
    if eta_month is not None and goal.due_date is not None:
        on_track = eta_month <= goal.due_date.strftime("%Y-%m")

    pct = 0.0 if target <= 0 else max(0.0, min(100.0, round(progress_r / target * 100, 1)))
    return {
        "id": goal.id,
        "title": goal.title,
        "target_amount": round(target, 2),
        "start_date": goal.start_date.isoformat(),
        "due_date": goal.due_date.isoformat() if goal.due_date is not None else None,
        "progress": progress_r,
        "remaining": remaining,
        "pct": pct,
        "eta_month": eta_month,
        "status": status,
        "on_track": on_track,
    }


def goal_view(session: Session, goal: SavingsGoal, *, now: datetime, rate: float | None) -> dict:
    """Forma `Goal` del contratto API (R5). `rate` e' quello di `rate()` (o ipotetico, per lo scenario)."""
    income, expense = perimeter(session)
    progress = _goal_progress(session, goal, now=now, income=income, expense=expense)
    return _goal_dict(goal, progress=progress, now=now, rate=rate)


# --- API pubblica: top spese e scenario -------------------------------------------


def top_expenses(session: Session, *, now: datetime, limit: int = 5) -> list[dict]:
    """R7: spese non Finance per media mensile su `W12`, decrescente (a parita', per nome)."""
    _income, expense = perimeter(session)
    months = _w12_months(session, now=now)
    sums = _expense_sum_by_category(session, months=months, exclude=expense)
    if not months:
        return []
    rows = [(name, total / len(months)) for name, total in sums.items()]
    rows.sort(key=lambda item: (-item[1], item[0]))
    return [{"categoria": name, "media_mensile": round(avg, 2)} for name, avg in rows[:limit]]


def scenario(session: Session, *, category: str, reduce_pct: int) -> dict:
    """Effetto sul `rate` e sulle ETA degli obiettivi se la spesa di `category` scendesse di
    `reduce_pct` per cento (forma API di `GET /finance/scenario`). Solleva `CategoryNotFound` se la
    categoria non esiste, `CategoryInPerimeter` se e' in una delle due liste Finanza,
    `CategoryNotExpense` se ha solo entrate."""
    exists = session.execute(select(Category.id).where(Category.name == category)).first()
    if exists is None:
        raise CategoryNotFound(category)
    income, expense = perimeter(session)
    if category in income or category in expense:
        raise CategoryInPerimeter(category)
    types = set(
        session.execute(select(Transaction.type).where(Transaction.category_id == exists[0]).distinct()).scalars()
    )
    if "income" in types and "expense" not in types:
        raise CategoryNotExpense(category)

    now = now_local(session)
    months = _w12_months(session, now=now)
    sums = _expense_sum_by_category(session, months=months, only=category)
    monthly_avg = (sums.get(category, 0.0) / len(months)) if months else 0.0
    monthly_delta = monthly_avg * reduce_pct / 100

    rate_before, _basis, _n = rate(session, now=now)
    rate_after = None if rate_before is None else round(rate_before + monthly_delta, 2)

    goals = []
    for goal in session.execute(select(SavingsGoal).order_by(SavingsGoal.id)).scalars().all():
        progress = _goal_progress(session, goal, now=now, income=income, expense=expense)
        before = _goal_dict(goal, progress=progress, now=now, rate=rate_before)
        after = _goal_dict(goal, progress=progress, now=now, rate=rate_after)
        goals.append(
            {
                "id": goal.id,
                "status_before": before["status"],
                "eta_month_before": before["eta_month"],
                "status_after": after["status"],
                "eta_month_after": after["eta_month"],
            }
        )
    return {
        "category": category,
        "monthly_expense_avg": round(monthly_avg, 2),
        "monthly_delta": round(monthly_delta, 2),
        "rate_before": rate_before,
        "rate_after": rate_after,
        "goals": goals,
    }


# --- API pubblica: riepilogo ------------------------------------------------------


def _pending_count(session: Session, *, now: datetime, names: list[str]) -> int:
    """Righe in sospeso (`category_id` NULL) con `category_raw` nel perimetro, sui 12 mesi chiusi
    + mese corrente."""
    if not names:
        return 0
    start = _first_of(_idx(now) - _MAX_WINDOW)
    stmt = select(func.count()).select_from(Transaction).where(
        Transaction.category_id.is_(None),
        Transaction.category_raw.in_(names),
        Transaction.date >= start,
        Transaction.date <= now,
    )
    return int(session.execute(stmt).scalar() or 0)


def _closed_window_totals(session: Session, *, now: datetime) -> tuple[float, float]:
    """(entrate, uscite) di TUTTE le transazioni (qualsiasi categoria, in sospeso comprese) sui
    12 mesi chiusi: base di `savings_rate`."""
    cur = _idx(now)
    stmt = (
        select(Transaction.type, func.sum(Transaction.amount))
        .where(Transaction.date >= _first_of(cur - _MAX_WINDOW), Transaction.date < _first_of(cur))
        .group_by(Transaction.type)
    )
    totals = {type_: float(total or 0.0) for type_, total in session.execute(stmt).all()}
    return round(totals.get("income", 0.0), 2), round(totals.get("expense", 0.0), 2)


def _average(entries: list[dict], last: int) -> float:
    tail = entries[-last:]
    if not tail:
        return 0.0
    return round(sum(item["contributo"] for item in tail) / len(tail), 2)


# --- API pubblica: statistiche finanziarie (R8) -----------------------------------


def _income_and_spend_by_month(
    session: Session, *, months: list[str], exclude: list[str]
) -> dict[str, dict]:
    """Mese -> {"income", "spend"} sui `months` (chiusi, consecutivi). `income` = tutte le
    `type == "income"` dell'app (qualsiasi categoria, Finance + e in sospeso comprese); `spend` =
    tutte le `type == "expense"` con categoria non in `exclude`, comprese quelle in sospeso
    (`category_id` NULL, join esterno). Mai un filtro sul conto."""
    if not months:
        return {}
    start = _first_of(_idx_of_ym(months[0]))
    end = _first_of(_idx_of_ym(months[-1]) + 1)
    if exclude:
        expense_cond = and_(
            Transaction.type == "expense",
            or_(Category.name.is_(None), Category.name.not_in(exclude)),
        )
    else:
        expense_cond = Transaction.type == "expense"
    ym_col = func.strftime("%Y-%m", Transaction.date)
    stmt = (
        select(ym_col, Transaction.type, func.sum(Transaction.amount))
        .select_from(Transaction)
        .outerjoin(Category, Category.id == Transaction.category_id)
        .where(
            Transaction.date >= start,
            Transaction.date < end,
            or_(Transaction.type == "income", expense_cond),
        )
        .group_by(ym_col, Transaction.type)
    )
    result: dict[str, dict] = {}
    for ym, type_, total in session.execute(stmt).all():
        entry = result.setdefault(ym, {"income": 0.0, "spend": 0.0})
        entry["income" if type_ == "income" else "spend"] += float(total or 0.0)
    return result


def _stats_from_map(session: Session, *, now: datetime, by_month: dict[str, dict], expense: list[str]) -> dict:
    stats: dict = {
        "quota_investita": None,
        "costanza_pac": None,
        "versamento_medio": None,
        "versamento_mediano": None,
        "capacita_di_risparmio": None,
        "pac_sostenibile": None,
    }

    window, _n = _rate_window(by_month, cur=_idx(now))
    if window:
        deposits = [by_month[ym]["versamenti"] if ym in by_month else 0.0 for ym in window]
        flows = _income_and_spend_by_month(session, months=window, exclude=expense)
        income_total = sum(flows.get(ym, {}).get("income", 0.0) for ym in window)
        if income_total > 0:
            stats["quota_investita"] = round(sum(deposits) / income_total, 4)
        paid = [value for value in deposits if value > 0]
        stats["costanza_pac"] = round(len(paid) / len(window), 4)
        if paid:
            stats["versamento_medio"] = round(sum(paid) / len(paid), 2)
            stats["versamento_mediano"] = round(statistics.median(paid), 2)

    w12 = _w12_months(session, now=now)
    if w12:
        flows12 = _income_and_spend_by_month(session, months=w12, exclude=expense)
        margins = [
            flows12.get(ym, {}).get("income", 0.0) - flows12.get(ym, {}).get("spend", 0.0) for ym in w12
        ]
        capacity = round(sum(margins) / len(w12), 2)
        stats["capacita_di_risparmio"] = capacity
        stats["pac_sostenibile"] = round(max(0.0, capacity), 2)
    return stats


def financial_stats(session: Session, *, now: datetime) -> dict:
    """R8: `quota_investita`, `costanza_pac`, `versamento_medio`, `versamento_mediano`,
    `capacita_di_risparmio`, `pac_sostenibile`. Finestre `W` (R4) e `W12`; `None` dove R8 lo prevede."""
    income, expense = perimeter(session)
    by_month = _finance_by_month(session, now=now, income=income, expense=expense)
    return _stats_from_map(session, now=now, by_month=by_month, expense=expense)


# --- API pubblica: simulatore PAC (R9) --------------------------------------------


def _is_number(value: object) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:  # intero JSON fuori dalla portata di un float
        return False


def simulate_pac(monthly: float, years: int, annual_return_pct: float = 0.0) -> dict:
    """R9: valore di un PAC con versamento a inizio mese. Il rendimento e' sempre un'ipotesi
    inserita dall'utente (D8), mai stimata qui. Solleva `InvalidSimulation` sui parametri non validi."""
    # Arrotondato prima di controlli e calcoli: `contributed` e `value` coerenti col `monthly` restituito.
    if _is_number(monthly):
        monthly = round(float(monthly), 2)
    if not _is_number(monthly) or not 0 < monthly <= _PAC_MAX_MONTHLY:
        raise InvalidSimulation(PAC_MONTHLY_MESSAGE)
    if isinstance(years, bool) or not isinstance(years, int) or not 1 <= years <= _PAC_MAX_YEARS:
        raise InvalidSimulation(PAC_YEARS_MESSAGE)
    if not _is_number(annual_return_pct) or not -_PAC_MAX_RETURN_PCT <= annual_return_pct <= _PAC_MAX_RETURN_PCT:
        raise InvalidSimulation(PAC_RETURN_MESSAGE)

    monthly_rate = (1 + annual_return_pct / 100) ** (1 / 12) - 1
    value = 0.0
    yearly: list[dict] = []
    for year in range(1, years + 1):
        for _month in range(12):
            value = (value + monthly) * (1 + monthly_rate)
        yearly.append(
            {"year": year, "contributed": round(monthly * 12 * year, 2), "value": round(value, 2)}
        )
    return {
        "monthly": monthly,
        "years": years,
        "annual_return_pct": float(annual_return_pct),
        "total_contributed": yearly[-1]["contributed"],
        "projected_value": yearly[-1]["value"],
        "yearly": yearly,
    }


def build_advice_payload(session: Session, simulation: dict | None) -> dict:
    """Payload del commento AI (piano "Payload AI", D1.3): ogni campo e' elencato a mano, cosi' un
    campo nuovo di `summary` o di un obiettivo non parte da solo. Niente id, righe di transazione,
    conti, sospesi, incoerenze o dettaglio annuale. `simulation` porta solo i tre input: i risultati
    si ricalcolano qui con R9. Solleva `InvalidSimulation`."""
    sim = None
    if simulation is not None:
        sim = simulate_pac(
            simulation.get("monthly"), simulation.get("years"), simulation.get("annual_return_pct", 0.0)
        )

    data = summary(session)
    now = now_local(session)
    goals = session.execute(select(SavingsGoal).order_by(SavingsGoal.id)).scalars().all()
    views = [goal_view(session, goal, now=now, rate=data["rate"]) for goal in goals]
    stats = data["stats"]

    payload = {
        "periodo": {"da": data["monthly"][0]["month"], "a": data["monthly"][-1]["month"]},
        "categorie_finance_versamenti": data["expense_categories"],
        "categorie_finance_entrate": data["income_categories"],
        "contributo_mensile": [
            {
                "mese": item["month"],
                "versamenti": item["versamenti"],
                "entrate_finance": item["entrate_finance"],
                "contributo": item["contributo"],
            }
            for item in data["monthly"]
        ],
        "media_contributo_3": data["avg_contributo_3"],
        "media_contributo_12": data["avg_contributo_12"],
        "tasso_risparmio": data["savings_rate"],
        "statistiche": {
            "quota_investita": stats["quota_investita"],
            "costanza_pac": stats["costanza_pac"],
            "versamento_medio": stats["versamento_medio"],
            "versamento_mediano": stats["versamento_mediano"],
            "capacita_di_risparmio": stats["capacita_di_risparmio"],
            "pac_sostenibile": stats["pac_sostenibile"],
        },
        "top_spese": top_expenses(session, now=now),
        "obiettivi": [
            {
                "titolo": view["title"],
                "importo": view["target_amount"],
                "scadenza": view["due_date"],
                "avanzamento": view["progress"],
                "percentuale": view["pct"],
                "mese_stimato": view["eta_month"],
                "stato": view["status"],
            }
            for view in views
        ],
    }
    if sim is not None:
        payload["simulazione_pac"] = {
            "mensile": sim["monthly"],
            "anni": sim["years"],
            "rendimento_annuo_ipotesi_utente_pct": sim["annual_return_pct"],
            "totale_versato": sim["total_contributed"],
            "valore_proiettato": sim["projected_value"],
        }
    return payload


def summary(session: Session) -> dict:
    """Forma API di `GET /finance/summary`, `stats` (R8) compreso."""
    income, expense = perimeter(session)
    now = now_local(session)
    cur = _idx(now)

    by_month = _finance_by_month(session, now=now, income=income, expense=expense)
    monthly = _monthly_from_map(by_month, cur=cur, months=_MAX_WINDOW)
    rate_value, rate_basis, n_months = _rate_from_map(by_month, cur=cur)

    known = {name for (name,) in session.execute(select(Category.name)).all()}
    missing = [name for name in [*income, *expense] if name not in known]

    bad = _inconsistent_rows(session, now=now, income=income, expense=expense)
    income_tot, expense_tot = _closed_window_totals(session, now=now)

    return {
        "configured": bool(income or expense),
        "income_categories": income,
        "expense_categories": expense,
        "missing_categories": missing,
        "pending_count": _pending_count(session, now=now, names=[*income, *expense]),
        "inconsistent_count": sum(item["count"] for item in bad),
        "inconsistent": bad,
        "current_month": _month_entry(by_month, _ym(cur)),
        "monthly": monthly,
        "n_mesi_con_dati": n_months,
        "rate": rate_value,
        "rate_basis": rate_basis,
        "avg_contributo_3": _average(monthly, 3),
        "avg_contributo_12": _average(monthly, _MAX_WINDOW),
        "savings_rate": savings_rate_fraction(income_tot, expense_tot),
        "stats": _stats_from_map(session, now=now, by_month=by_month, expense=expense),
    }

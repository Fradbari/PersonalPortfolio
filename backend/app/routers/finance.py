"""`/finance` — riepilogo, obiettivi di risparmio, scenario e simulatore PAC (finanza-obiettivi, T7).

I calcoli (R1-R9) stanno in `app.services.finance`: qui solo contratto HTTP e validazione. Sola
lettura salvo `goals` (POST/PATCH/DELETE sotto `maintenance.writer`). Le risposte contengono solo
numeri, nomi di categoria, titoli degli obiettivi e messaggi fissi: mai path, secret o testo di
eccezione (regola 7)."""
from __future__ import annotations

from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import maintenance
from app.db import get_session
from app.models import SavingsGoal
from app.services import finance

router = APIRouter(prefix="/finance", tags=["finance"])

GOAL_NOT_FOUND_MESSAGE = "Obiettivo non trovato."
DUE_BEFORE_START_MESSAGE = "La scadenza non può precedere la data di inizio."
CATEGORY_NOT_FOUND_MESSAGE = "Categoria non trovata."
CATEGORY_IN_PERIMETER_MESSAGE = "La categoria fa parte del perimetro Finanza."

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Amount = Annotated[float, Field(gt=0, allow_inf_nan=False)]


class GoalCreate(BaseModel):
    title: Title
    target_amount: Amount
    start_date: date | None = None
    due_date: date | None = None


class GoalUpdate(BaseModel):
    """Campi assenti (o `null`) restano invariati; solo `due_date: null` esplicito toglie la scadenza."""

    title: Title | None = None
    target_amount: Amount | None = None
    start_date: date | None = None
    due_date: date | None = None


class GoalOut(BaseModel):
    id: int
    title: str
    target_amount: float
    start_date: str
    due_date: str | None
    progress: float
    remaining: float
    pct: float
    eta_month: str | None
    status: str
    on_track: bool | None


def _goal_out(session: Session, goal: SavingsGoal, *, now: datetime, rate: float | None) -> dict:
    view = finance.goal_view(session, goal, now=now, rate=rate)
    # R5 nel service resta letterale: oltre il traguardo l'API mostra 0, non un residuo negativo.
    view["remaining"] = max(0.0, view["remaining"])
    return view


def _current_goal_out(session: Session, goal: SavingsGoal) -> dict:
    now = finance.now_local(session)
    rate_value, _basis, _months = finance.rate(session, now=now)
    return _goal_out(session, goal, now=now, rate=rate_value)


def _get_goal(session: Session, goal_id: int) -> SavingsGoal:
    goal = session.get(SavingsGoal, goal_id)
    if goal is None:
        raise HTTPException(status_code=404, detail=GOAL_NOT_FOUND_MESSAGE)
    return goal


def _check_dates(start_date: date, due_date: date | None) -> None:
    if due_date is not None and due_date < start_date:
        raise HTTPException(status_code=422, detail=DUE_BEFORE_START_MESSAGE)


@router.get("/summary")
def get_summary(session: Session = Depends(get_session)):
    return finance.summary(session)


@router.get("/goals", response_model=list[GoalOut])
def list_goals(session: Session = Depends(get_session)):
    now = finance.now_local(session)
    rate_value, _basis, _months = finance.rate(session, now=now)
    goals = session.execute(select(SavingsGoal).order_by(SavingsGoal.id)).scalars().all()
    return [_goal_out(session, goal, now=now, rate=rate_value) for goal in goals]


@router.post("/goals", response_model=GoalOut, status_code=201)
def create_goal(body: GoalCreate, session: Session = Depends(get_session)):
    with maintenance.writer(session):
        start_date = body.start_date or finance.now_local(session).date()
        _check_dates(start_date, body.due_date)
        goal = SavingsGoal(
            title=body.title,
            target_amount=body.target_amount,
            start_date=start_date,
            due_date=body.due_date,
        )
        session.add(goal)
        session.commit()
        maintenance.refresh_replica_best_effort()
    return _current_goal_out(session, goal)


@router.patch("/goals/{goal_id}", response_model=GoalOut)
def update_goal(goal_id: int, body: GoalUpdate, session: Session = Depends(get_session)):
    with maintenance.writer(session):
        goal = _get_goal(session, goal_id)
        start_date = body.start_date or goal.start_date
        due_date = body.due_date if "due_date" in body.model_fields_set else goal.due_date
        _check_dates(start_date, due_date)
        if body.title is not None:
            goal.title = body.title
        if body.target_amount is not None:
            goal.target_amount = body.target_amount
        goal.start_date = start_date
        goal.due_date = due_date
        goal.updated_at = datetime.utcnow()
        session.commit()
        maintenance.refresh_replica_best_effort()
    return _current_goal_out(session, goal)


@router.delete("/goals/{goal_id}", status_code=204)
def delete_goal(goal_id: int, session: Session = Depends(get_session)):
    with maintenance.writer(session):
        session.delete(_get_goal(session, goal_id))
        session.commit()
        maintenance.refresh_replica_best_effort()


@router.get("/scenario")
def get_scenario(
    category: str,
    reduce_pct: int = Query(ge=1, le=100),
    session: Session = Depends(get_session),
):
    try:
        return finance.scenario(session, category=category, reduce_pct=reduce_pct)
    except finance.CategoryNotFound as exc:
        raise HTTPException(status_code=404, detail=CATEGORY_NOT_FOUND_MESSAGE) from exc
    except finance.CategoryInPerimeter as exc:
        raise HTTPException(status_code=422, detail=CATEGORY_IN_PERIMETER_MESSAGE) from exc


def _parse(value: str | None, cast: type[int] | type[float]) -> int | float | None:
    """`None` se assente o non convertibile: `simulate_pac` risponde col messaggio del campo."""
    if value is None:
        return None
    try:
        return cast(value)
    except ValueError:
        return None


@router.get("/pac-simulation")
def pac_simulation(
    monthly: str | None = None,
    years: str | None = None,
    annual_return_pct: str | None = None,
):
    # Parametri `str`: la validazione e' manuale, con i messaggi fissi del contratto (non quelli di FastAPI).
    try:
        return finance.simulate_pac(
            _parse(monthly, float),
            _parse(years, int),
            0.0 if annual_return_pct is None else _parse(annual_return_pct, float),
        )
    except finance.InvalidSimulation as exc:
        raise HTTPException(status_code=422, detail=exc.message) from exc

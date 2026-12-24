"""`/data` — operazioni distruttive sui dati: cancellazione di un mese (R2) e azzeramento (R1), ADR-0038.

Prefisso inglese, nessuna route SPA lo condivide (ADR-0033). `POST /data/reset` (R1) vive in questo
stesso file e riusa gli helper comuni qui sotto (conferma, messaggi fissi).

Ogni operazione e' distruttiva (ADR-0038 p.4-8): conferma esplicita nel body (400 senza), sezione di
scrittura (`maintenance.writer`: le letture che decidono e la scrittura stanno sotto lo stesso lock),
backup locale preventivo PRIMA di ogni scrittura, **una** transazione, replica rigenerata dopo il
commit. Le risposte contengono solo conteggi e `backup_timestamp`: mai path ne' testo di eccezione
(regola 7 estesa, ADR-0038 p.9).
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Body, Depends, HTTPException, Path
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app import maintenance
from app.db import get_session
from app.models import Category, CategoryMap, CategoryPending, ImportBatch, Transaction

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/data", tags=["data"])

# Formato `YYYY-MM` con mese 01-12. Un mese fuori range o scritto male e' un 422 gia' alla
# validazione del path, prima di ogni lock o lettura.
YEAR_MONTH_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"

# Messaggi fissi (ADR-0038 p.8): niente testo di eccezione ne' path nella risposta.
_MONTH_DELETE_FAILURE_DETAIL = "Cancellazione del mese non riuscita: nessuna modifica applicata."
_RESET_FAILURE_DETAIL = "Azzeramento non riuscito: nessuna modifica applicata."

# Testo da digitare per confermare l'azzeramento (ADR-0038 p.4). Confronto esatto: ne' maiuscole
# diverse ne' spazi attorno.
RESET_CONFIRM_TEXT = "AZZERA"

# Tabelle dell'azzeramento, FIGLI PRIMA DEI PADRI (ADR-0038 p.2): `transactions` punta a
# `import_batches` e a `categories`, `category_map` punta a `categories`. `accounts`,
# `account_aliases`, `settings`, `chat_sessions`, `chat_messages` e `savings_goals` NON ci sono: restano. Nessun DDL,
# nessuna scrittura su `sqlite_sequence` ne' su `alembic_version`: solo `DELETE` sulle righe.
RESET_TABLES = (
    ("transactions", Transaction),
    ("import_batches", ImportBatch),
    ("category_map", CategoryMap),
    ("category_pending", CategoryPending),
    ("categories", Category),
)


def _require_confirmation(confirmed: bool | None, what: str) -> None:
    """400 senza `confirm: true` (ADR-0038 p.4). Stesso criterio di `DELETE /accounts/{id}`.
    Il campo e' un `bool` pydantic in modalita' lax: `1` o `"true"` arrivano qui come `True`. Per
    l'azzeramento la protezione forte e' `confirm_text == "AZZERA"`, che e' un confronto esatto."""
    if confirmed is not True:
        raise HTTPException(
            status_code=400,
            detail=f"{what} richiede 'confirm: true' (operazione distruttiva, ADR-0038).",
        )


def _month_filter(year_month: str):
    """Lo stesso filtro di `GET /transactions?year_month=` (ADR-0038 p.3): cio' che l'utente vede
    filtrando e' cio' che si cancella."""
    return func.strftime("%Y-%m", Transaction.date) == year_month


def _month_preview(session: Session, year_month: str) -> dict:
    """Anteprima di un mese: totale e conteggi per tipo e per origine. Sola lettura.

    Una sola query raggruppata per (tipo, origine): totale, `by_type` e `by_source` derivano dalla
    stessa fotografia e non possono discordare. I gruppi vuoti non compaiono."""
    rows = session.execute(
        select(Transaction.type, Transaction.source, func.count())
        .where(_month_filter(year_month))
        .group_by(Transaction.type, Transaction.source)
    ).all()
    by_type: dict[str, int] = {}
    by_source: dict[str, int] = {}
    for type_, source, count in rows:
        by_type[type_] = by_type.get(type_, 0) + count
        by_source[source] = by_source.get(source, 0) + count
    return {
        "year_month": year_month,
        "total": sum(by_type.values()),
        "by_type": dict(sorted(by_type.items())),
        "by_source": dict(sorted(by_source.items())),
    }


@router.get("/months/{ym}")
def preview_month(
    ym: str = Path(pattern=YEAR_MONTH_PATTERN),
    session: Session = Depends(get_session),
):
    """Anteprima della cancellazione di un mese (ADR-0038 p.3): quante transazioni, di che tipo e di
    quale origine. Sola lettura, senza lock: non decide nulla, la decisione e' del DELETE."""
    return _month_preview(session, ym)


class DeleteMonthRequest(BaseModel):
    confirm: bool = False
    expected_count: int | None = None


@router.delete("/months/{ym}")
def delete_month(
    ym: str = Path(pattern=YEAR_MONTH_PATTERN),
    body: DeleteMonthRequest | None = Body(default=None),
    session: Session = Depends(get_session),
):
    """Cancella tutte le transazioni del mese `ym`, di ogni origine (ADR-0038 p.3).

    `expected_count` e' il totale che l'utente ha visto nell'anteprima: se nel frattempo e'
    cambiato (un import, un inserimento) si risponde 409 con l'anteprima aggiornata e nessuna riga
    si cancella. `import_batches`, categorie e conti non si toccano; `hash_dedup` nemmeno, quindi
    un re-import delle stesse righe le reinserisce."""
    # Controlli sulla richiesta PRIMA del lock: non toccano il DB. Senza body valgono i default del
    # modello (`confirm=False`, nessun `expected_count`): stessi 400 di un body incompleto.
    if body is None:
        body = DeleteMonthRequest()
    _require_confirmation(body.confirm, "Cancellazione del mese")
    if body.expected_count is None:
        raise HTTPException(
            status_code=400,
            detail="Cancellazione del mese richiede 'expected_count' (il totale visto nell'anteprima).",
        )

    # Il conteggio e la cancellazione stanno nella stessa sezione: nessun import puo' infilarsi tra
    # il confronto con `expected_count` e il DELETE (ADR-0038 p.6).
    with maintenance.writer(session):
        preview = _month_preview(session, ym)
        if preview["total"] == 0:
            # Nessun backup inutile per un mese vuoto.
            raise HTTPException(status_code=404, detail="Nessuna transazione nel mese indicato.")
        if body.expected_count != preview["total"]:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Il numero di transazioni del mese è cambiato: controlla l'anteprima "
                    "e conferma di nuovo.",
                    **preview,
                },
            )

        backup_timestamp = maintenance.pre_operation_backup(session)

        try:
            deleted = session.execute(
                delete(Transaction)
                .where(_month_filter(ym))
                .execution_options(synchronize_session=False)
            ).rowcount
            session.commit()
        except SQLAlchemyError as exc:
            session.rollback()
            logger.exception("Cancellazione del mese %s fallita: nessuna modifica applicata", ym)
            raise HTTPException(status_code=500, detail=_MONTH_DELETE_FAILURE_DETAIL) from exc

        maintenance.refresh_replica_best_effort()

    return {"deleted": deleted, "backup_timestamp": backup_timestamp}


class ResetRequest(BaseModel):
    confirm: bool = False
    confirm_text: str | None = None


@router.post("/reset")
def reset_data(
    body: ResetRequest | None = Body(default=None),
    session: Session = Depends(get_session),
):
    """Azzera i dati di movimento (ADR-0038 p.2): transazioni, batch di import, mappa categorie,
    categorie pending e categorie. Si conservano conti, alias, impostazioni e chat.

    Doppia conferma: `confirm: true` e `confirm_text` esattamente `AZZERA` (400 altrimenti, prima di
    ogni lock). Backup preventivo PRIMA di ogni scrittura (fallito -> 500, nulla cancellato), poi
    cinque `DELETE` in una sola transazione. Le sequenze di `sqlite_sequence` non si toccano: gli id
    non si riassegnano (ADR-0037)."""
    if body is None:
        body = ResetRequest()
    _require_confirmation(body.confirm, "Azzeramento dei dati")
    if body.confirm_text != RESET_CONFIRM_TEXT:
        raise HTTPException(
            status_code=400,
            detail=f"Azzeramento dei dati richiede 'confirm_text' uguale a '{RESET_CONFIRM_TEXT}'.",
        )

    with maintenance.writer(session):
        backup_timestamp = maintenance.pre_operation_backup(session)

        try:
            deleted: dict[str, int] = {}
            for table_name, model in RESET_TABLES:
                deleted[table_name] = session.execute(
                    delete(model).execution_options(synchronize_session=False)
                ).rowcount
            session.commit()
        except SQLAlchemyError as exc:
            session.rollback()
            logger.exception("Azzeramento dei dati fallito: nessuna modifica applicata")
            raise HTTPException(status_code=500, detail=_RESET_FAILURE_DETAIL) from exc

        maintenance.refresh_replica_best_effort()

    return {"deleted": deleted, "backup_timestamp": backup_timestamp}

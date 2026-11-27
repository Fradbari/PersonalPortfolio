"""`/accounts` — lista conti, overview, rename `display_name`, merge ed eliminazione (N-F6, F5,
ADR-0019, ADR-0039).

`Account.name` = valore raw as-is dalla fonte (ADR-0006), mai editabile qui: il nome canonico
cambia solo unendo il conto in un altro che ha gia' il nome voluto (ADR-0039 p.9).

Merge ed eliminazione sono operazioni distruttive (ADR-0038 p.4-8, ADR-0039 p.6-8): conferma
esplicita nel body (400 senza), lock di manutenzione, backup locale preventivo, **una** transazione
DB, replica rigenerata dopo il commit. Le risposte contengono solo conteggi, nomi di conto e
`backup_timestamp`: mai path ne' testo di eccezione (regola 7 estesa, ADR-0038 p.9)."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app import maintenance
from app.db import get_session
from app.ingestion.reconciliation import ACCOUNT_ALIAS_CONFLICT_DETAIL, is_account_alias_conflict
from app.models import Account, AccountAlias, Transaction

logger = logging.getLogger(__name__)

router = APIRouter(tags=["accounts"])

# Messaggi fissi (ADR-0038 p.8): niente testo di eccezione ne' path nella risposta.
_MERGE_FAILURE_DETAIL = "Unione dei conti non riuscita: nessuna modifica applicata."
_DELETE_FAILURE_DETAIL = "Eliminazione del conto non riuscita: nessuna modifica applicata."


@router.get("/accounts")
def list_accounts(session: Session = Depends(get_session)):
    accounts = session.execute(select(Account).order_by(Account.id)).scalars().all()
    return [{"id": a.id, "name": a.name, "display_name": a.display_name} for a in accounts]


@router.get("/accounts/overview")
def accounts_overview(session: Session = Depends(get_session)):
    """Per la UI dei conti: numero di transazioni e alias di ogni conto (ADR-0039 p.10).

    `GET /accounts` resta com'e' (byte-identico): questo e' un endpoint a parte. Due query in
    tutto, indipendenti dal numero di conti: conti con conteggio (join sul nome, che e' una
    stringa senza FK: `Transaction.account == Account.name`) e alias."""
    rows = session.execute(
        select(Account.id, Account.name, Account.display_name, func.count(Transaction.id))
        .outerjoin(Transaction, Transaction.account == Account.name)
        .group_by(Account.id)
        .order_by(Account.id)
    ).all()
    aliases: dict[int, list[str]] = {}
    for account_id, alias in session.execute(
        select(AccountAlias.account_id, AccountAlias.alias).order_by(AccountAlias.id)
    ).all():
        aliases.setdefault(account_id, []).append(alias)
    return [
        {
            "id": account_id,
            "name": name,
            "display_name": display_name,
            "transaction_count": transaction_count,
            "aliases": aliases.get(account_id, []),
        }
        for account_id, name, display_name, transaction_count in rows
    ]


class UpdateAccountRequest(BaseModel):
    display_name: str


@router.patch("/accounts/{account_id}")
def update_account(account_id: int, body: UpdateAccountRequest, session: Session = Depends(get_session)):
    account = session.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Conto non trovato.")

    display_name = body.display_name.strip()
    if not display_name:
        raise HTTPException(status_code=422, detail="display_name non può essere vuoto.")

    account.display_name = display_name
    session.commit()
    session.refresh(account)
    return {"id": account.id, "name": account.name, "display_name": account.display_name}


class MergeAccountRequest(BaseModel):
    target_id: int
    confirm: bool = False


@router.post("/accounts/{account_id}/merge")
def merge_account(account_id: int, body: MergeAccountRequest, session: Session = Depends(get_session)):
    """Unisce il conto `account_id` (sorgente) in `body.target_id` (ADR-0039 p.6-7).

    Il target sopravvive con il suo `display_name`; il nome della sorgente diventa un suo alias.
    `hash_dedup` non si tocca mai: l'unica scrittura su `transactions.account` dopo l'import e'
    l'UPDATE del passo (a). L'ordine dei passi conta: con le FK accese (produzione) gli alias
    della sorgente devono passare al target PRIMA che la sorgente si cancelli, altrimenti
    `ON DELETE CASCADE` li cancellerebbe con lei."""
    # Controlli sulla richiesta PRIMA del lock: non toccano il DB.
    if body.confirm is not True:
        raise HTTPException(
            status_code=400,
            detail="Unione conti richiede 'confirm: true' (operazione distruttiva, ADR-0039).",
        )
    if body.target_id == account_id:
        raise HTTPException(status_code=400, detail="Un conto non può essere unito a se stesso.")

    # Sezione di scrittura per tutta l'operazione: letture decisionali, backup preventivo, scrittura
    # e refresh della replica sotto lo stesso lock (ADR-0038 p.6).
    with maintenance.writer(session):
        source = session.get(Account, account_id)
        if source is None:
            raise HTTPException(status_code=404, detail="Conto sorgente non trovato.")
        target = session.get(Account, body.target_id)
        if target is None:
            raise HTTPException(status_code=404, detail="Conto di destinazione non trovato.")
        source_id, source_name = source.id, source.name
        target_id, target_name = target.id, target.name

        # Guardie difensive (ADR-0039 p.2, p.6): un alias non coincide mai con un nome di conto.
        # Possono scattare solo su alias inseriti fuori dal service layer; si rifiuta prima del
        # backup, cosi' un rifiuto non lascia nemmeno una coppia di backup in piu'.
        if session.execute(select(AccountAlias.id).where(AccountAlias.alias == source_name)).first() is not None:
            raise HTTPException(
                status_code=409,
                detail={"message": "Il nome del conto sorgente è già registrato come alias: unione rifiutata."},
            )
        if (
            session.execute(
                select(AccountAlias.id).where(
                    AccountAlias.account_id == source_id, AccountAlias.alias == target_name
                )
            ).first()
            is not None
        ):
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Un alias del conto sorgente coincide con il nome del conto di destinazione: "
                    "unione rifiutata."
                },
            )
        # Terza guardia (R-19): un alias della sorgente uguale al nome di un conto QUALUNQUE (un terzo
        # conto) violerebbe ADR-0039 p.2, e il merge lo trasporterebbe sul target.
        if (
            session.execute(
                select(AccountAlias.id)
                .join(Account, Account.name == AccountAlias.alias)
                .where(AccountAlias.account_id == source_id)
            ).first()
            is not None
        ):
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Un alias del conto sorgente coincide con il nome di un altro conto: "
                    "unione rifiutata."
                },
            )

        backup_timestamp = maintenance.pre_operation_backup(session)

        # Una sola transazione, tutto o niente (ADR-0038 p.7). Statement di Core, non ORM:
        # l'ordine di esecuzione e' quello scritto (la sessione di produzione ha autoflush spento)
        # e i trigger FTS di `0005` allineano l'indice riga per riga.
        try:
            # (a) le transazioni della sorgente passano al nome del target
            transactions_moved = session.execute(
                update(Transaction)
                .where(Transaction.account == source_name)
                .values(account=target_name)
                .execution_options(synchronize_session=False)
            ).rowcount
            # (b) gli alias della sorgente passano al target (catena A->B->C senza alias orfani)
            aliases_moved = session.execute(
                update(AccountAlias)
                .where(AccountAlias.account_id == source_id)
                .values(account_id=target_id)
                .execution_options(synchronize_session=False)
            ).rowcount
            # (d) la sorgente si cancella: ormai non ha piu' alias a cui il CASCADE possa arrivare.
            # Prima di (c): il trigger di ADR-0039 p.2 rifiuta un alias uguale al nome di un conto,
            # e fino a questo passo il nome della sorgente e' ancora il nome di un conto.
            session.execute(
                delete(Account).where(Account.id == source_id).execution_options(synchronize_session=False)
            )
            # (c) il nome della sorgente diventa alias del target
            session.execute(insert(AccountAlias).values(alias=source_name, account_id=target_id))
            session.commit()
        except SQLAlchemyError as exc:
            session.rollback()
            if is_account_alias_conflict(exc):
                # Cintura: le guardie qui sopra hanno gia' escluso i casi noti (ADR-0039 p.2).
                logger.warning("Merge conti %s -> %s: conflitto nome/alias, nessuna modifica", source_id, target_id)
                raise HTTPException(
                    status_code=409,
                    detail={"message": ACCOUNT_ALIAS_CONFLICT_DETAIL, "reason": "account_alias_conflict"},
                ) from exc
            logger.exception("Merge conti %s -> %s fallito: nessuna modifica applicata", source_id, target_id)
            raise HTTPException(status_code=500, detail=_MERGE_FAILURE_DETAIL) from exc

        maintenance.refresh_replica_best_effort()

    # `alias_added` è il nome della sorgente diventato alias (stringa, ADR-0039 p.6): a merge
    # riuscito l'alias si aggiunge sempre, quindi un bool o un conteggio sarebbero costanti. È un
    # nome di conto, mai un path (ADR-0038 p.8-9). Il tipo lo fissa il test sul body intero.
    return {
        "target_id": target_id,
        "transactions_moved": transactions_moved,
        "aliases_moved": aliases_moved,
        "alias_added": source_name,
        "backup_timestamp": backup_timestamp,
    }


class DeleteAccountRequest(BaseModel):
    confirm: bool = False


@router.delete("/accounts/{account_id}")
def delete_account(
    account_id: int,
    body: DeleteAccountRequest | None = Body(default=None),
    session: Session = Depends(get_session),
):
    """Elimina un conto senza transazioni (ADR-0039 p.8). Con transazioni: 409 col conteggio, e
    la UI propone il merge. Gli alias si cancellano esplicitamente, nella stessa transazione:
    `ON DELETE CASCADE` e' solo una cintura (gli engine in-memory dei test non hanno le FK)."""
    if body is None or body.confirm is not True:
        raise HTTPException(
            status_code=400,
            detail="Eliminazione conto richiede 'confirm: true' (operazione distruttiva, ADR-0039).",
        )

    with maintenance.writer(session):
        account = session.get(Account, account_id)
        if account is None:
            raise HTTPException(status_code=404, detail="Conto non trovato.")

        transaction_count = session.scalar(
            select(func.count()).select_from(Transaction).where(Transaction.account == account.name)
        )
        if transaction_count > 0:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Il conto ha ancora delle transazioni: eliminazione rifiutata. "
                    "Unisci il conto a un altro.",
                    "transaction_count": transaction_count,
                },
            )

        backup_timestamp = maintenance.pre_operation_backup(session)

        try:
            deleted_aliases = session.execute(
                delete(AccountAlias)
                .where(AccountAlias.account_id == account_id)
                .execution_options(synchronize_session=False)
            ).rowcount
            session.execute(
                delete(Account).where(Account.id == account_id).execution_options(synchronize_session=False)
            )
            session.commit()
        except SQLAlchemyError as exc:
            session.rollback()
            logger.exception("Eliminazione conto %s fallita: nessuna modifica applicata", account_id)
            raise HTTPException(status_code=500, detail=_DELETE_FAILURE_DETAIL) from exc

        maintenance.refresh_replica_best_effort()

    return {"deleted_aliases": deleted_aliases, "backup_timestamp": backup_timestamp}

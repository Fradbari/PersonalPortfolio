"""Dedup hash + category/account resolution — condiviso tra My Finance (F1) e
l'adapter master sheet (F2, un-pivot wide->long), ADR-0005/ADR-0006/ADR-0013.
"""
from __future__ import annotations

import hashlib
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Account, AccountAlias, CategoryMap, CategoryPending


def compute_hash_dedup(date: datetime, amount: float, category_raw: str, account_raw: str, type_: str) -> str:
    """sha256 su campi stabili (ADR-0005/ADR-0013). Contratto immutabile:
    NON includere mai campi editabili post-import (`comment`, `tag`)."""
    payload = f"{date:%Y-%m-%d}|{amount:.2f}|{category_raw}|{account_raw}|{type_}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def resolve_category(session: Session, source: str, source_name: str) -> int | None:
    """Risolve `source_name` -> `category_id` canonico via `category_map`.

    Se ignota: get-or-create di una riga in `category_pending` (ignorata se già presente,
    grazie alla unique constraint su (source, source_name)) e ritorna `None` — la
    transazione viene comunque importata (ADR-0006), risolta poi via `/categories/pending`.

    Nota concorrenza: FastAPI è l'unico writer sul DB (ADR-0001) e questo endpoint processa
    le righe sequenzialmente in un'unica request/transazione, quindi non serve gestione di
    race condition tra processi paralleli sulla unique constraint.
    """
    mapping = session.execute(
        select(CategoryMap).where(CategoryMap.source == source, CategoryMap.source_name == source_name)
    ).scalar_one_or_none()
    if mapping is not None:
        return mapping.category_id

    existing_pending = session.execute(
        select(CategoryPending).where(CategoryPending.source == source, CategoryPending.source_name == source_name)
    ).scalar_one_or_none()
    if existing_pending is None:
        session.add(CategoryPending(source=source, source_name=source_name))
        session.flush()

    return None


#: Testo contenuto nel messaggio dei 4 trigger di `0008` (ADR-0039 p.2): e' l'unico segno con cui
#: si distingue un loro `IntegrityError` da quello della UNIQUE di `hash_dedup`.
ACCOUNT_ALIAS_CONFLICT_MARKER = "ADR-0039 p.2"

#: Messaggio fisso della risposta 409 quando un trigger scatta (nessun testo di eccezione).
ACCOUNT_ALIAS_CONFLICT_DETAIL = (
    "Un nome di conto coincide con un alias di un conto unito: operazione annullata, riprova."
)


def is_account_alias_conflict(exc: BaseException) -> bool:
    """True se `exc` e' un `IntegrityError` di uno dei 4 trigger di esclusione reciproca
    nome-conto / alias (ADR-0039 p.2); False per ogni altro vincolo (UNIQUE, FK, NOT NULL)."""
    return isinstance(exc, IntegrityError) and ACCOUNT_ALIAS_CONFLICT_MARKER in str(exc.orig)


def resolve_account_name(session: Session, raw: str) -> str:
    """Nome canonico del conto per il nome raw `raw` (ADR-0039 p.3).

    Se `raw` e' un alias in `account_aliases`, ritorna il `name` del conto a cui punta;
    altrimenti ritorna `raw` invariato (conto non unito, o nome mai visto: lo creera'
    `get_or_create_account`). Confronto esatto e sensibile alle maiuscole, come
    l'unicita' di `accounts.name`. Va chiamata PRIMA di `get_or_create_account`, cosi' un
    import col nome vecchio non ricrea il conto unito.
    """
    canonical = session.execute(
        select(Account.name)
        .join(AccountAlias, AccountAlias.account_id == Account.id)
        .where(AccountAlias.alias == raw)
    ).scalar_one_or_none()
    return canonical if canonical is not None else raw


def account_name_family(session: Session, raw: str, canonical: str | None = None) -> list[str]:
    """Nomi con cui lo stesso conto puo' comparire nell'hash di dedup (ADR-0039 p.5).

    `[raw, canonico, *alias del canonico]`, senza doppioni (vale la prima occorrenza) e
    con gli alias in ordine di `AccountAlias.id`: l'ordine e' stabile, e `raw` resta in
    testa anche quando e' lui stesso un alias. Senza alias la famiglia e' `[raw]`.

    `canonical` e' il risultato gia' noto di `resolve_account_name(session, raw)`: chi l'ha
    appena risolto lo passa, cosi' la risoluzione gira una volta sola per nome (R-15).
    Omesso, si risolve qui.
    """
    if canonical is None:
        canonical = resolve_account_name(session, raw)
    aliases = session.execute(
        select(AccountAlias.alias)
        .join(Account, Account.id == AccountAlias.account_id)
        .where(Account.name == canonical)
        .order_by(AccountAlias.id)
    ).scalars().all()
    family: list[str] = []
    for name in (raw, canonical, *aliases):
        if name not in family:
            family.append(name)
    return family


def get_or_create_account(session: Session, name: str) -> None:
    """Assicura che esista `Account(name=name)` (ADR-0006: conti importati as-is).

    `transactions.account` resta una stringa (non è FK verso `accounts`); questa
    tabella serve solo a tracciare i conti visti per rinomina/accorpamento in dashboard.
    Da ADR-0039 il chiamante passa il nome CANONICO (`resolve_account_name`), non il raw.
    """
    existing = session.execute(select(Account).where(Account.name == name)).scalar_one_or_none()
    if existing is None:
        session.add(Account(name=name))
        session.flush()

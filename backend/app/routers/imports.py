"""`POST /import/my-finance` — upload export My Finance `.xlsx` (Fase 1).
`POST /import/historical/dry-run` + `POST /import/historical/commit` — upload master
sheet storico `.xlsx` (Fase 2, ADR-0015).

Flusso comune: parse -> dedup hash batch per famiglia di nomi del conto (ADR-0005,
ADR-0039 p.3-5) -> category mapper + reconciliation queue (ADR-0006/ADR-0013) -> conti
as-is, risolti al nome canonico se sono alias di un conto unito (ADR-0039) -> ImportBatch
audit -> commit -> replica read-only atomica per Metabase (ADR-0004, best-effort).

Storico: il dry-run legge il DB VIVO in sola lettura (come il dry-run My Finance, ADR-0042; ADR-0043
chiude la D2) e classifica le righe con la STESSA funzione del commit (`_classify_historical_rows`):
nuove / gia' presenti per hash (ADR-0005) / possibili doppioni da My Finance (ADR-0043 p.14: spesa =
stessa data, tipo e importo; entrata = stesso anno-mese, tipo e importo, perche' il master sheet le data
a fine mese; solo lettura, fuori dall'hash). Il controllo e' simmetrico (p.15): anche il dry-run e l'import
My Finance segnalano come possibili doppioni le righe gia' presenti dal master sheet, con la stessa chiave.
Il commit esclude di default i possibili doppioni.
"""
from __future__ import annotations

import io
import logging
import re
import json
from collections import Counter
from contextlib import closing
from datetime import datetime

import pandas as pd
from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import maintenance
from app.db import get_session
from app.ingestion.master_sheet_parser import parse_master_sheet_xlsx
from app.ingestion.my_finance_parser import parse_my_finance_xlsx, validate_my_finance_xlsx
from app.ingestion.reconciliation import (
    ACCOUNT_ALIAS_CONFLICT_DETAIL,
    account_name_family,
    compute_hash_dedup,
    get_or_create_account,
    is_account_alias_conflict,
    resolve_account_name,
    resolve_category,
)
from app.models import CategoryMap, CategoryPending, ImportBatch, Transaction
from app.services.settings import get_effective

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/import", tags=["import"])

SOURCE = "my_finance"
HISTORICAL_SOURCE = "master_sheet"

# Variabili massime per ogni `.in_()` del dedup. Le build vecchie di SQLite limitano a 999
# (SQLITE_MAX_VARIABLE_NUMBER) e la famiglia di hash (ADR-0039 p.5) moltiplica gli hash per
# riga: 400 righe con 3 nomi sono gia' 1200 valori.
IN_CHUNK_SIZE = 900


def _find_existing_hashes(session: Session, hashes) -> set[str]:
    """Quali di `hashes` sono gia' in `transactions.hash_dedup`. Match esatto, quindi un hash
    con suffisso `#n` (ripetizione manuale voluta, ADR-0028) non corrisponde mai a un hash base.
    Query a blocchi da `IN_CHUNK_SIZE` (ADR-0005: batch, non per-riga)."""
    unique = list(dict.fromkeys(hashes))
    found: set[str] = set()
    for start in range(0, len(unique), IN_CHUNK_SIZE):
        chunk = unique[start : start + IN_CHUNK_SIZE]
        found.update(
            session.execute(select(Transaction.hash_dedup).where(Transaction.hash_dedup.in_(chunk))).scalars()
        )
    return found


def _raw_row_hash(row: dict) -> str:
    """Hash che si salva per la riga: calcolato sul nome RAW del file, mai sul canonico
    (ADR-0039 p.3-4). Esplicito, non `family_hashes[0]` (R-16): non dipende dall'ordine della famiglia."""
    return compute_hash_dedup(row["date"], row["amount"], row["category_raw"], row["account_raw"], row["type"])


def _split_new_duplicates(
    rows: list[dict], family_hashes: list[list[str]], existing_hashes: set[str]
) -> tuple[list[dict], int]:
    """Separa le righe da importare dai duplicati: `(righe_nuove, n_duplicati)`. Condiviso da import
    reale e dry-run My Finance, che quindi non possono divergere.

    Duplicata = un hash della famiglia e' in `existing_hashes`. Evita anche che due righe con la
    stessa famiglia nello stesso file (stessi campi stabili, trade-off di ADR-0005; con alias anche due
    nomi dello stesso conto unito, ADR-0039 p.5) tentino un doppio insert: la seconda e' un duplicato.
    Muta `existing_hashes`, aggiungendo l'hash del nome raw (quello che si salva)."""
    new_rows: list[dict] = []
    for row, row_family_hashes in zip(rows, family_hashes):
        if any(h in existing_hashes for h in row_family_hashes):
            continue
        existing_hashes.add(_raw_row_hash(row))
        new_rows.append(row)
    return new_rows, len(rows) - len(new_rows)


def _account_conflict_409(exc: IntegrityError) -> HTTPException | None:
    """409 a messaggio fisso se `exc` e' un trigger di esclusione nome-conto / alias (ADR-0039 p.2),
    `None` per ogni altro `IntegrityError`. Il detail e' una stringa semplice (l'UI la mostra)."""
    if is_account_alias_conflict(exc):
        return HTTPException(status_code=409, detail=ACCOUNT_ALIAS_CONFLICT_DETAIL)
    return None


def _prepare_dedup(
    session: Session, rows: list[dict]
) -> tuple[dict[str, str], list[list[str]], set[str]]:
    """Risoluzione dei nomi e dedup per famiglia di hash, comune ai due importer (ADR-0039 p.3-5).

    Ritorna `(canonical_by_raw, family_hashes, existing_hashes)`:
    - `canonical_by_raw`: nome raw -> nome canonico del conto, risolto una sola volta per
      nome raw distinto del batch (famiglia e canonico stanno in una cache locale al batch);
    - `family_hashes`: per ogni riga, gli hash di tutta la famiglia del suo conto. `compute_hash_dedup`
      e' invariata: cambia solo il nome passato. Il primo e' sempre quello del nome RAW del file,
      che e' anche l'hash che si salva se la riga viene importata;
    - `existing_hashes`: quelli, tra tutti gli hash delle famiglie, gia' presenti nel DB (una sola
      query a blocchi).
    Una riga e' duplicata se UN hash della sua famiglia e' in `existing_hashes`.
    """
    canonical_by_raw: dict[str, str] = {}
    family_by_raw: dict[str, list[str]] = {}
    for row in rows:
        raw = row["account_raw"]
        if raw not in family_by_raw:
            canonical = resolve_account_name(session, raw)  # una sola risoluzione per nome raw (R-15)
            canonical_by_raw[raw] = canonical
            family_by_raw[raw] = account_name_family(session, raw, canonical)  # [raw, canonico, *alias]

    family_hashes = [
        [
            compute_hash_dedup(row["date"], row["amount"], row["category_raw"], name, row["type"])
            for name in family_by_raw[row["account_raw"]]
        ]
        for row in rows
    ]
    existing_hashes = _find_existing_hashes(session, (h for hashes in family_hashes for h in hashes))
    return canonical_by_raw, family_hashes, existing_hashes


def _parse_selected_ids(raw: str | None) -> set[str] | None:
    """Campo multipart `selected_ids` (ADR-0043 p.16): `None` se assente, altrimenti l'insieme degli id.
    Stringa JSON che non e' un array di stringhe -> 400 "Selezione non valida."; array vuoto -> 400
    "Nessuna transazione selezionata." Frasi fisse, mai testo d'eccezione."""
    if raw is None:
        return None
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        raise HTTPException(status_code=400, detail="Selezione non valida.") from None
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise HTTPException(status_code=400, detail="Selezione non valida.")
    if not value:
        raise HTTPException(status_code=400, detail="Nessuna transazione selezionata.")
    return set(value)


def _apply_selection(classified: dict, selected_ids: set[str]) -> dict:
    """Restringe una classificazione alla selezione: si scrivono le righe NUOVE (doppioni compresi) con
    `id in selected_ids`. `ignored_ids` = id che non sono righe nuove valide (sconosciuti, gia' presenti,
    con suffisso `#n`). `excluded_overlaps` = doppioni che restano non scritti. `not_selected` = righe nuove
    per hash non scritte per scelta (`len(new_rows) - len(to_import)`, doppioni inclusi; 0 senza selezione)."""
    new_ids = {_raw_row_hash(row) for row in classified["new_rows"]}
    return {
        **classified,
        "to_import": [row for row in classified["new_rows"] if _raw_row_hash(row) in selected_ids],
        "excluded_overlaps": [row for row in classified["overlaps"] if _raw_row_hash(row) not in selected_ids],
        "ignored_ids": len(selected_ids - new_ids),
        "not_selected": sum(1 for row in classified["new_rows"] if _raw_row_hash(row) not in selected_ids),
        # Doppioni (classificazione rifatta ORA dal server) che la selezione scrive: scelta dell'utente, ma da segnalare.
        "selected_overlaps_written": sum(1 for row in classified["overlaps"] if _raw_row_hash(row) in selected_ids),
    }


def _selectable_rows(classified: dict) -> list[dict]:
    """Una voce per ogni riga nuova per hash (doppioni inclusi), per data e poi ordine del file.
    `id` = hash del nome raw (ids unici: i duplicati interni al file non sono righe nuove)."""
    overlap_ids = {_raw_row_hash(row) for row in classified["overlaps"]}
    ordered = sorted(classified["new_rows"], key=lambda row: row["date"])  # sort stabile
    return [
        {
            "id": _raw_row_hash(row),
            "date": f"{row['date']:%Y-%m-%d}",
            "type": row["type"],
            "amount": round(row["amount"], 2),
            "category": row["category_raw"],
            "overlap": _raw_row_hash(row) in overlap_ids,
        }
        for row in ordered
    ]


@router.post("/my-finance")
def import_my_finance(
    file: UploadFile, selected_ids: str | None = Form(None), session: Session = Depends(get_session)
):
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="Atteso un file .xlsx (export My Finance).")
    ids = _parse_selected_ids(selected_ids)  # prima del writer e di ogni ImportBatch

    buffer = io.BytesIO(file.file.read())
    reasons = validate_my_finance_xlsx(buffer)
    if reasons:
        raise HTTPException(status_code=400, detail=" ".join(reasons))
    try:
        rows, skipped_invalid_rows = parse_my_finance_xlsx(buffer)
    except Exception as exc:  # il formato ha superato la validazione ma il parse fallisce comunque
        logger.warning("Import My Finance: parse fallito dopo la validazione", exc_info=True)
        raise HTTPException(status_code=400, detail="Impossibile leggere il file: formato non riconosciuto.") from exc

    # Il parsing e' fuori dalla sezione. Da qui in poi letture decisionali (nomi, hash, categorie) e
    # scritture stanno sotto lo stesso lock (ADR-0038 p.6): un merge non puo' infilarsi in mezzo.
    with maintenance.writer(session):
        try:
            result = _import_my_finance_rows(session, rows, file.filename, ids)
            session.commit()
        except IntegrityError as exc:
            session.rollback()
            conflict = _account_conflict_409(exc)
            if conflict is not None:
                raise conflict from exc
            raise
        maintenance.refresh_replica_best_effort()

    return {**result, "skipped_invalid_rows": skipped_invalid_rows}


def _sum_by_type(rows: list[dict]) -> dict[str, float]:
    totals = {"expense": 0.0, "income": 0.0}
    for row in rows:
        totals[row["type"]] += row["amount"]
    return {kind: round(total, 2) for kind, total in totals.items()}


@router.post("/my-finance/dry-run")
def import_my_finance_dry_run(file: UploadFile, session: Session = Depends(get_session)):
    """Test dell'import My Finance (ADR-0042): cosa farebbe `POST /import/my-finance`, senza scrivere.

    Legge il DB VIVO in sola lettura, perche' "nuove / gia' presenti" dipende dalle righe esistenti e
    da `account_aliases` (famiglia di hash, ADR-0039): solo `_prepare_dedup` e SELECT. Mai
    `resolve_category` (creerebbe `CategoryPending`), `get_or_create_account`, `session.add`,
    `maintenance.writer` ne' refresh della replica; `rollback()` in `finally`. E' una fotografia: l'import
    reale resta l'autorita'. Gli esiti del file non sono errori HTTP: 200 con `ok: false` e i `reasons`
    (frasi fisse, mai testo d'eccezione ne' path)."""
    report: dict = {
        "ok": False,
        "reasons": [],
        "warnings": [],
        "months": [],
        "month": None,
        "totals": _sum_by_type([]),
        "new_totals": _sum_by_type([]),
        "rows": {"valid": 0, "new": 0, "duplicates": 0, "invalid": 0, "overlaps": 0, "would_import": 0},
        "unmapped_categories_count": 0,
        "overlap_totals": _sum_by_type([]),
        "selectable_rows": [],
    }
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        report["reasons"] = ["Atteso un file .xlsx (export My Finance)."]
        return report

    # shortcut: nessun limite alla dimensione dell'upload (come l'import reale), da limitare se l'app esce dalla rete locale
    buffer = io.BytesIO(file.file.read())
    reasons = validate_my_finance_xlsx(buffer)
    if reasons:
        report["reasons"] = reasons
        return report
    try:
        rows, invalid = parse_my_finance_xlsx(buffer)
    except Exception:  # dettaglio solo nel log: la risposta ha una frase fissa
        logger.warning("Dry-run My Finance: parse fallito dopo la validazione", exc_info=True)
        report["reasons"] = ["Impossibile leggere il file: formato non riconosciuto."]
        return report
    report["rows"]["invalid"] = invalid
    if not rows:
        report["reasons"] = ["Nessuna riga valida nel file."]
        return report

    try:
        classified = _classify_my_finance_rows(session, rows)
        new_rows = classified["new_rows"]
        would_import = classified["to_import"]
        mapped = set(
            session.execute(select(CategoryMap.source_name).where(CategoryMap.source == SOURCE)).scalars()
        )
    finally:
        session.rollback()  # sola lettura: nessuna transazione resta aperta

    months = sorted({f"{row['date']:%Y-%m}" for row in rows})
    if len(months) > 1:
        report["warnings"].append(f"Il file contiene più mesi ({', '.join(months)}): controlla che sia l'export giusto.")
    report.update(
        ok=True,
        months=months,
        month=months[0] if len(months) == 1 else None,
        totals=_sum_by_type(rows),
        # ADR-0043 p.15: `new_totals` e categorie non mappate sulle righe che l'import scrive (nuove meno doppioni).
        new_totals=_sum_by_type(would_import),
        unmapped_categories_count=len({row["category_raw"] for row in would_import} - mapped),
        overlap_totals=_sum_by_type(classified["overlaps"]),
        selectable_rows=_selectable_rows(classified),
    )
    report["rows"].update(
        valid=len(rows),
        new=len(new_rows),
        duplicates=classified["skipped_duplicates"],
        overlaps=len(classified["overlaps"]),
        would_import=len(would_import),
    )
    return report


def _import_my_finance_rows(
    session: Session, rows: list[dict], filename: str, selected_ids: set[str] | None = None
) -> dict:
    """Corpo dell'import My Finance, da eseguire DENTRO `maintenance.writer`. Non committa.
    Stessa `_classify_my_finance_rows` del dry-run (non possono divergere); con `selected_ids` si scrivono
    solo le righe nuove selezionate (ADR-0043 p.16)."""
    # Dedup per famiglia di hash (ADR-0005, ADR-0039 p.3-5) e possibili doppioni dal master sheet: solo SELECT,
    # prima di ogni oggetto in sessione.
    classified = _classify_my_finance_rows(session, rows)
    if selected_ids is not None:
        classified = _apply_selection(classified, selected_ids)
    canonical_by_raw = classified["canonical_by_raw"]

    # Categorie già in coda pending PRIMA di questo batch: usate per distinguere le
    # pending "nuove" (create in questo batch) da quelle già note da import precedenti.
    pending_before: set[str] = set(
        session.execute(select(CategoryPending.source_name).where(CategoryPending.source == SOURCE)).scalars()
    )

    batch = ImportBatch(source=SOURCE, filename=filename, row_count=0)
    session.add(batch)
    session.flush()  # assegna batch.id

    imported = 0
    pending_categories: list[str] = []
    category_cache: dict[str, int | None] = {}
    known_accounts: set[str] = set()

    for row in classified["to_import"]:
        category_raw = row["category_raw"]
        if category_raw in category_cache:
            category_id = category_cache[category_raw]
        else:
            category_id = resolve_category(session, SOURCE, category_raw)
            category_cache[category_raw] = category_id
            if category_id is None and category_raw not in pending_before:
                pending_categories.append(category_raw)
                pending_before.add(category_raw)  # non ricontare nello stesso batch

        # Il conto si risolve al canonico PRIMA di get_or_create_account: un nome vecchio
        # (alias di un conto unito) non ricrea il conto. `transactions.account` riceve il
        # canonico, `hash_dedup` resta quello del nome RAW del file (ADR-0039 p.3-4).
        account = canonical_by_raw[row["account_raw"]]
        if account not in known_accounts:
            get_or_create_account(session, account)
            known_accounts.add(account)

        session.add(
            Transaction(
                date=row["date"],
                amount=row["amount"],
                currency=row["currency"],
                type=row["type"],
                category_id=category_id,
                category_raw=category_raw,
                account=account,
                comment=row["comment"],
                tag=row["tag"],
                source=SOURCE,
                import_batch_id=batch.id,
                hash_dedup=_raw_row_hash(row),
            )
        )
        imported += 1

    batch.row_count = imported
    return {
        "import_batch_id": batch.id,
        "imported": imported,
        "skipped_duplicates": classified["skipped_duplicates"],
        "master_sheet_overlaps_excluded": len(classified["excluded_overlaps"]),
        "ignored_ids": classified.get("ignored_ids", 0),
        "not_selected": classified.get("not_selected", 0),
        "selected_overlaps_written": classified.get("selected_overlaps_written", 0),
        "pending_categories": pending_categories,
    }


def _overlap_key(date: datetime, type_: str, amount: float) -> tuple:
    """Chiave del possibile doppione tra fonti (ADR-0043 p.14), SOLO per l'avviso (fuori dall'hash, regola 4).
    Entrate: `(anno, mese, "income", importo)` (il master sheet le data a fine mese, My Finance alla data
    reale); spese: `(giorno, "expense", importo)`. Importo a 2 decimali."""
    amount = round(amount, 2)
    if type_ == "income":
        return (date.year, date.month, "income", amount)
    return (date.date(), "expense", amount)


def _split_cross_source_overlaps(
    session: Session, rows: list[dict], other_source: str
) -> tuple[list[dict], list[dict]]:
    """Separa `rows` (gia' "nuove" per hash) in `(possibili_doppioni, importabili)`, SOLO LETTURA.

    Possibile doppione = la riga ha nel DB una transazione `source = other_source` con la stessa
    `_overlap_key`, anche se conto o categoria differiscono. Una sola SELECT dal primo giorno del mese della
    data minima al primo del mese successivo alla massima, poi un `Counter` (molteplicita': una transazione
    dell'altra fonte copre UNA sola riga)."""
    if not rows:
        return [], []
    first = min(row["date"] for row in rows)
    last = max(row["date"] for row in rows)
    start = datetime(first.year, first.month, 1)
    end = datetime(last.year + (last.month == 12), last.month % 12 + 1, 1)
    available: Counter = Counter()
    for date, type_, amount in session.execute(
        select(Transaction.date, Transaction.type, Transaction.amount).where(
            Transaction.source == other_source, Transaction.date >= start, Transaction.date < end
        )
    ):
        available[_overlap_key(date, type_, amount)] += 1

    overlaps: list[dict] = []
    importable: list[dict] = []
    for row in rows:
        key = _overlap_key(row["date"], row["type"], row["amount"])
        if available[key] > 0:
            available[key] -= 1  # molteplicita': una transazione My Finance copre UNA sola riga del file
            overlaps.append(row)
        else:
            importable.append(row)
    return overlaps, importable


def _classify_historical_rows(session: Session, rows: list[dict], include_overlaps: bool) -> dict:
    """Classificazione dello storico, SOLO LETTURA, condivisa da dry-run e commit (non possono divergere).

    - `new_rows`: nuove per hash (famiglia, ADR-0005/ADR-0039 p.3-5; duplicati interni al file inclusi);
    - `skipped_duplicates`: le altre (gia' presenti, o doppioni dentro il file);
    - `overlaps`: sottoinsieme di `new_rows` con un possibile doppione My Finance (disgiunto dai duplicati);
    - `to_import`: cio' che il commit scrive: `new_rows` meno `overlaps`, a meno di `include_overlaps`;
    - `excluded_overlaps`: i `overlaps` che il commit NON scrive (vuoto con `include_overlaps`)."""
    return _classify_rows(session, rows, SOURCE, include_overlaps)


def _classify_my_finance_rows(session: Session, rows: list[dict]) -> dict:
    """Classificazione di My Finance, SOLO LETTURA (solo SELECT, mai add/writer/replica), condivisa da
    dry-run e import reale (ADR-0043 p.15). Stesse chiavi di `_classify_historical_rows`; i possibili doppioni
    sono quelli col master sheet (`other_source = "master_sheet"`) e sono esclusi di default."""
    return _classify_rows(session, rows, HISTORICAL_SOURCE, include_overlaps=False)


def _classify_rows(session: Session, rows: list[dict], other_source: str, include_overlaps: bool) -> dict:
    with session.no_autoflush:  # la sola lettura non deve mai scrivere, nemmeno per autoflush
        canonical_by_raw, family_hashes, existing_hashes = _prepare_dedup(session, rows)
        new_rows, skipped_duplicates = _split_new_duplicates(rows, family_hashes, existing_hashes)
        overlaps, importable = _split_cross_source_overlaps(session, new_rows, other_source)
    return {
        "canonical_by_raw": canonical_by_raw,
        "new_rows": new_rows,
        "skipped_duplicates": skipped_duplicates,
        "overlaps": overlaps,
        "to_import": new_rows if include_overlaps else importable,
        "excluded_overlaps": [] if include_overlaps else overlaps,
    }


def _ingest_master_sheet_rows(session: Session, classified: dict, batch: ImportBatch) -> dict:
    """Scrive su `session` le righe `classified["to_import"]` (esito di `_classify_historical_rows`) con
    category/account reconciliation (ADR-0006/ADR-0013); solo commit, mai dry-run. Non committa.
    Ritorna statistiche + le righe (dict originali, non gli oggetti ORM) effettivamente importate, usate
    per l'aggregazione mensile della quadratura.
    """
    canonical_by_raw = classified["canonical_by_raw"]
    pending_before: set[str] = set(
        session.execute(
            select(CategoryPending.source_name).where(CategoryPending.source == HISTORICAL_SOURCE)
        ).scalars()
    )

    imported = 0
    pending_categories: list[str] = []
    category_cache: dict[str, int | None] = {}
    known_accounts: set[str] = set()
    imported_rows: list[dict] = []  # per la quadratura mensile (solo righe REALMENTE importate)

    for row in classified["to_import"]:
        category_raw = row["category_raw"]
        if category_raw in category_cache:
            category_id = category_cache[category_raw]
        else:
            category_id = resolve_category(session, HISTORICAL_SOURCE, category_raw)
            category_cache[category_raw] = category_id
            if category_id is None and category_raw not in pending_before:
                pending_categories.append(category_raw)
                pending_before.add(category_raw)  # non ricontare nello stesso batch

        # Canonico prima di get_or_create_account; `hash_dedup` resta quello del nome raw.
        account = canonical_by_raw[row["account_raw"]]
        if account not in known_accounts:
            get_or_create_account(session, account)
            known_accounts.add(account)

        # Niente doppio insert nello stesso file: gia' escluso da `_split_new_duplicates` (ADR-0005, ADR-0039 p.5).
        session.add(
            Transaction(
                date=row["date"],
                amount=row["amount"],
                currency=row["currency"],
                type=row["type"],
                category_id=category_id,
                category_raw=category_raw,
                account=account,
                comment=row["comment"],
                source=HISTORICAL_SOURCE,
                import_batch_id=batch.id,
                hash_dedup=_raw_row_hash(row),
            )
        )
        imported += 1
        imported_rows.append(row)

    batch.row_count = imported  # coerente con le righe realmente scritte (le escluse non contano)
    return {"imported": imported, "pending_categories": pending_categories, "imported_rows": imported_rows}


def _monthly_quadrature(imported_rows: list[dict], monthly_reference: list[dict]) -> list[dict]:
    """Confronta la somma delle spese REALMENTE importate (post-dedup) per mese con la
    colonna `Spese` catturata da ogni riga `Totale %` del foglio (ADR-0015 punto 6)."""
    sums: dict[tuple[int | None, int | None], float] = {}
    for row in imported_rows:
        if row["type"] != "expense":
            continue
        key = (row["date"].year, row["date"].month)
        sums[key] = sums.get(key, 0.0) + row["amount"]

    quadrature: list[dict] = []
    for ref in monthly_reference:
        year, month = ref["year"], ref["month"]
        imported_sum = sums.get((year, month), 0.0)
        sheet_spese = ref["spese_sheet"]
        diff = round(imported_sum - sheet_spese, 2) if sheet_spese is not None else None
        quadrature.append(
            {
                "year": year,
                "month": month,
                "imported_expense_sum": round(imported_sum, 2),
                "sheet_spese": sheet_spese,
                "diff": diff,
            }
        )
    return quadrature


UNREADABLE_FILE = "Impossibile leggere il file: formato non riconosciuto."
_YEAR_SHEET = re.compile(r"[0-9]{4}")


def _open_workbook(content: bytes) -> pd.ExcelFile:
    return pd.ExcelFile(io.BytesIO(content), engine="openpyxl")


def _parse_master_sheets(content: bytes, min_year: int) -> dict:
    """Legge ogni foglio il cui nome e' un anno (4 cifre) `>= min_year`, ognuno col proprio `sheet_year`
    (ADR-0043). Righe, righe saltate e riferimenti mensili di tutti i fogli sono concatenati (e marcati con
    `sheet`) cosi' dedup e quadratura lavorano sull'insieme. Fogli non-anno: ignorati in silenzio (strumenti di
    compilazione, ADR-0015). Un foglio-anno che non si legge va in `ignored_sheets` con frase fissa (l'eccezione
    solo nel log) e gli altri proseguono. Solleva se il file non e' un `.xlsx` apribile.
    Ritorna `rows`, `skipped`, `monthly_reference`, `sheets` (nomi letti), `ignored_sheets`, `found` (tutti i nomi)."""
    parsed: dict = {"rows": [], "skipped": [], "monthly_reference": [], "sheets": [], "ignored_sheets": []}
    with closing(_open_workbook(content)) as xls:
        parsed["found"] = [str(name) for name in xls.sheet_names]
        for name in parsed["found"]:
            label = name.strip()
            if not _YEAR_SHEET.fullmatch(label):
                continue
            if int(label) < min_year:
                parsed["ignored_sheets"].append({"name": label, "reason": "anno precedente al minimo"})
                continue
            if label in parsed["sheets"]:  # "2092" e "2092 ": stessa etichetta, il riepilogo per foglio si raddoppierebbe
                parsed["ignored_sheets"].append({"name": label, "reason": "anno duplicato"})
                continue
            try:
                part = parse_master_sheet_xlsx(xls, sheet_name=name, sheet_year=int(label))
            except Exception:  # dettaglio solo nel log: la risposta ha una frase fissa (regola 7)
                logger.warning("Storico: foglio %s non leggibile", label, exc_info=True)
                parsed["ignored_sheets"].append({"name": label, "reason": "formato non riconosciuto"})
                continue
            parsed["sheets"].append(label)
            for key in ("rows", "skipped", "monthly_reference"):
                parsed[key] += [{**item, "sheet": label} for item in part[key]]
    return parsed


def _no_year_sheet_reason(min_year: int, found: list[str]) -> str:
    return f"Nessun foglio con nome anno uguale o successivo a «{min_year}». Fogli trovati: {', '.join(found)}."


def _per_sheet(parsed: dict, classified: dict) -> list[tuple[str, dict[str, list[dict]]]]:
    """`(foglio, {rows, new, overlaps, to_import})` per ogni foglio letto: le righe del file e la loro
    classificazione (`_classify_historical_rows`); le somme per foglio fanno il totale del file."""
    sources = {
        "rows": parsed["rows"],
        "new": classified["new_rows"],
        "overlaps": classified["overlaps"],
        "to_import": classified["to_import"],
        "excluded": classified["excluded_overlaps"],
    }
    return [(name, {key: [r for r in rows if r["sheet"] == name] for key, rows in sources.items()}) for name in parsed["sheets"]]


def _historical_dry_run_ko(reason: str, ignored_sheets: list[dict] | None = None) -> dict:
    return {
        "ok": False,
        "reasons": [reason],
        "period": None,
        "totals": _sum_by_type([]),
        "new_totals": _sum_by_type([]),
        "would_import": 0,
        "skipped_duplicates": 0,
        "new_rows": 0,
        "my_finance_overlaps": 0,
        "overlap_totals": _sum_by_type([]),
        "skipped_rows": [],
        "pending_categories": [],
        "monthly_quadrature": [],
        "selectable_rows": [],
        "sheets": [],
        "ignored_sheets": ignored_sheets or [],
    }


@router.post("/historical/dry-run")
def import_historical_dry_run(file: UploadFile, session: Session = Depends(get_session)):
    """Dry-run import storico master sheet (R1, ADR-0015 punto 6; D2 chiusa da ADR-0043): cosa farebbe
    `POST /import/historical/commit` con le opzioni di default, senza scrivere.

    Legge il DB VIVO in sola lettura, come il dry-run My Finance (ADR-0042): solo `_classify_historical_rows`
    (`_prepare_dedup`, SELECT). Mai `resolve_category`, `get_or_create_account`, `session.add`, sezione
    scrittore ne' refresh della replica; `rollback()` in `finally`. Legge tutti i fogli-anno
    `>= import_min_year` (ADR-0043); gli esiti del file non sono errori HTTP (`ok: false`)."""
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="Atteso un file .xlsx (master sheet storico).")

    content = file.file.read()
    min_year, _ = get_effective("import_min_year", session=session)
    try:
        parsed = _parse_master_sheets(content, min_year)
    except Exception:  # file non apribile come .xlsx: esito del file, non errore HTTP
        logger.warning("Dry-run storico: parse fallito", exc_info=True)
        return _historical_dry_run_ko(UNREADABLE_FILE)
    if not parsed["sheets"]:
        return _historical_dry_run_ko(_no_year_sheet_reason(min_year, parsed["found"]), parsed["ignored_sheets"])

    try:
        classified = _classify_historical_rows(session, parsed["rows"], include_overlaps=False)
    finally:
        session.rollback()  # sola lettura: nessuna transazione resta aperta

    to_import = classified["to_import"]
    dates = [row["date"] for row in parsed["rows"]]
    return {
        # Campi additivi (ux-import-dashboard, ADR-0042): `period` = intervallo di date del file; `totals` = tutte
        # le righe valide del file. Da ADR-0043 `would_import`/`new_totals` = cio' che il commit scrive di DEFAULT
        # (nuove per hash, senza i possibili doppioni da My Finance) e `skipped_duplicates` = gia' presenti nel DB
        # o doppie nel file. Gli altri campi sono invariati.
        "ok": bool(dates),
        "reasons": [] if dates else ["Nessuna riga valida nel file."],
        "period": {"from": f"{min(dates):%Y-%m-%d}", "to": f"{max(dates):%Y-%m-%d}"} if dates else None,
        "totals": _sum_by_type(parsed["rows"]),
        "new_totals": _sum_by_type(to_import),
        "would_import": len(to_import),
        "skipped_duplicates": classified["skipped_duplicates"],
        # Additivi (ADR-0043, D2): `new_rows` = nuove per hash (= `would_import` + `my_finance_overlaps`);
        # `my_finance_overlaps` = possibili doppioni da My Finance, sottoinsieme delle nuove (il commit li
        # esclude di default), `overlap_totals` = loro somme per tipo.
        "new_rows": len(classified["new_rows"]),
        "my_finance_overlaps": len(classified["overlaps"]),
        "overlap_totals": _sum_by_type(classified["overlaps"]),
        "skipped_rows": parsed["skipped"],
        # "Categorie presenti nel file" tra le righe da importare: nessuna `resolve_category`, quindi nessuna coda.
        "pending_categories": list(dict.fromkeys(row["category_raw"] for row in to_import)),
        "monthly_quadrature": _monthly_quadrature(to_import, parsed["monthly_reference"]),
        "selectable_rows": _selectable_rows(classified) if dates else [],  # ADR-0043 p.16
        # Additivi (ADR-0043): riepilogo per foglio letto (le somme fanno `totals`/`new_totals`, al centesimo) e fogli-anno non letti.
        "sheets": [
            {
                "name": name,
                "rows": len(part["rows"]),
                "would_import": len(part["to_import"]),
                "totals": _sum_by_type(part["rows"]),
                "new_totals": _sum_by_type(part["to_import"]),
                "skipped_duplicates": len(part["rows"]) - len(part["new"]),
                "new_rows": len(part["new"]),
                "my_finance_overlaps": len(part["overlaps"]),
                "overlap_totals": _sum_by_type(part["overlaps"]),
            }
            for name, part in _per_sheet(parsed, classified)
        ],
        "ignored_sheets": parsed["ignored_sheets"],
    }


@router.post("/historical/commit")
def import_historical_commit(
    file: UploadFile,
    include_my_finance_overlaps: bool = False,
    selected_ids: str | None = Form(None),
    session: Session = Depends(get_session),
):
    """Import definitivo storico master sheet su DB live — da eseguire solo dopo
    validazione manuale del report di `/import/historical/dry-run` (processo umano,
    nessun flag di conferma nel codice: il dedup hash protegge da doppio import, ADR-0015
    punto 6). Ricalcola tutto lato server con la stessa `_classify_historical_rows` del dry-run: di default
    ESCLUDE i possibili doppioni da My Finance (ADR-0043); `include_my_finance_overlaps=true` li importa."""
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="Atteso un file .xlsx (master sheet storico).")
    ids = _parse_selected_ids(selected_ids)  # prima del writer e di ogni ImportBatch

    content = file.file.read()
    min_year, _ = get_effective("import_min_year", session=session)
    try:
        parsed = _parse_master_sheets(content, min_year)
    except Exception as exc:
        logger.warning("Commit storico: parse fallito", exc_info=True)
        raise HTTPException(status_code=400, detail=UNREADABLE_FILE) from exc
    if not parsed["sheets"]:
        raise HTTPException(status_code=400, detail=_no_year_sheet_reason(min_year, parsed["found"]))

    # Parsing fuori dalla sezione; letture decisionali e scritture sotto lo stesso lock (ADR-0038 p.6).
    with maintenance.writer(session):
        try:
            batch = ImportBatch(source=HISTORICAL_SOURCE, filename=file.filename, row_count=0)
            session.add(batch)
            session.flush()  # assegna batch.id

            # Il client non e' di fiducia: la classificazione si ricalcola qui, con la funzione del dry-run.
            # Con selezione `include_my_finance_overlaps` e' ignorato (ADR-0043 p.16).
            classified = _classify_historical_rows(
                session, parsed["rows"], include_my_finance_overlaps and ids is None
            )
            if ids is not None:
                classified = _apply_selection(classified, ids)
            stats = _ingest_master_sheet_rows(session, classified, batch)
            session.commit()
        except IntegrityError as exc:
            session.rollback()
            conflict = _account_conflict_409(exc)
            if conflict is not None:
                raise conflict from exc
            raise
        maintenance.refresh_replica_best_effort()

    return {
        "import_batch_id": batch.id,
        "imported": stats["imported"],
        "skipped_duplicates": classified["skipped_duplicates"],
        # Additivo (ADR-0043): possibili doppioni da My Finance NON scritti (0 con `include_my_finance_overlaps`).
        "my_finance_overlaps_excluded": len(classified["excluded_overlaps"]),
        "ignored_ids": classified.get("ignored_ids", 0),
        "not_selected": classified.get("not_selected", 0),
        "selected_overlaps_written": classified.get("selected_overlaps_written", 0),
        "skipped_rows": parsed["skipped"],
        "pending_categories": stats["pending_categories"],
        "monthly_quadrature": _monthly_quadrature(stats["imported_rows"], parsed["monthly_reference"]),
        # Additivi (ADR-0043): un solo `ImportBatch` per file, riepilogo per foglio letto.
        "sheets": [
            {
                "name": name,
                "imported": len(part["to_import"]),
                "skipped_duplicates": len(part["rows"]) - len(part["new"]),
                "my_finance_overlaps_excluded": len(part["excluded"]),
            }
            for name, part in _per_sheet(parsed, classified)
        ],
        "ignored_sheets": parsed["ignored_sheets"],
    }

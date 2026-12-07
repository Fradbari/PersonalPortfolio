"""`POST /import/my-finance` — upload export My Finance `.xlsx` (Fase 1).
`POST /import/historical/dry-run` + `POST /import/historical/commit` — upload master
sheet storico `.xlsx` (Fase 2, ADR-0015).

Flusso comune: parse -> dedup hash batch per famiglia di nomi del conto (ADR-0005,
ADR-0039 p.3-5) -> category mapper + reconciliation queue (ADR-0006/ADR-0013) -> conti
as-is, risolti al nome canonico se sono alias di un conto unito (ADR-0039) -> ImportBatch
audit -> commit -> replica read-only atomica per Metabase (ADR-0004, best-effort).

Storico: il dry-run gira su un **DB temporaneo effimero** (SQLite in-memory, schema creato
via `Base.metadata.create_all`, nessuna revision Alembic) — mai tocca `data/portfolio.db`
reale; scartato a fine richiesta. Il commit usa lo stesso DB live di F1 (ADR-0015 punto 6).
"""
from __future__ import annotations

import io
import logging

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app import maintenance
from app.db import Base, get_session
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


@router.post("/my-finance")
def import_my_finance(file: UploadFile, session: Session = Depends(get_session)):
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="Atteso un file .xlsx (export My Finance).")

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
            result = _import_my_finance_rows(session, rows, file.filename)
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
        "rows": {"valid": 0, "new": 0, "duplicates": 0, "invalid": 0},
        "unmapped_categories_count": 0,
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
        _, family_hashes, existing_hashes = _prepare_dedup(session, rows)
        new_rows, duplicates = _split_new_duplicates(rows, family_hashes, existing_hashes)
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
        new_totals=_sum_by_type(new_rows),
        unmapped_categories_count=len({row["category_raw"] for row in new_rows} - mapped),
    )
    report["rows"].update(valid=len(rows), new=len(new_rows), duplicates=duplicates)
    return report


def _import_my_finance_rows(session: Session, rows: list[dict], filename: str) -> dict:
    """Corpo dell'import My Finance, da eseguire DENTRO `maintenance.writer`. Non committa."""
    # Dedup per famiglia di hash (ADR-0005, ADR-0039 p.3-5): una sola query batch, a blocchi.
    canonical_by_raw, family_hashes, existing_hashes = _prepare_dedup(session, rows)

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

    new_rows, skipped_duplicates = _split_new_duplicates(rows, family_hashes, existing_hashes)
    for row in new_rows:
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
        "skipped_duplicates": skipped_duplicates,
        "pending_categories": pending_categories,
    }


def _ingest_master_sheet_rows(session: Session, rows: list[dict], batch: ImportBatch | None) -> dict:
    """Pipeline dedup hash (ADR-0005) + category/account reconciliation (ADR-0006/ADR-0013)
    condivisa da dry-run (DB effimero) e commit (DB live) dello storico master sheet.

    Aggiunge le `Transaction` a `session` (per il dry-run `session` è comunque un DB
    temporaneo scartato a fine richiesta, ADR-0015 punto 6). Ritorna statistiche +
    le righe (dict originali, non gli oggetti ORM) effettivamente importate, usate per
    l'aggregazione mensile della quadratura.
    """
    # Dedup per famiglia di hash (ADR-0005, ADR-0039 p.3-5): una sola query batch, a blocchi.
    # Sul DB effimero del dry-run `account_aliases` e' vuota: la famiglia e' il solo nome raw.
    canonical_by_raw, family_hashes, existing_hashes = _prepare_dedup(session, rows)

    pending_before: set[str] = set(
        session.execute(
            select(CategoryPending.source_name).where(CategoryPending.source == HISTORICAL_SOURCE)
        ).scalars()
    )

    imported = 0
    skipped_duplicates = 0
    pending_categories: list[str] = []
    category_cache: dict[str, int | None] = {}
    known_accounts: set[str] = set()
    imported_rows: list[dict] = []  # per la quadratura mensile (solo righe REALMENTE importate)

    for row, row_family_hashes in zip(rows, family_hashes):
        if any(h in existing_hashes for h in row_family_hashes):
            skipped_duplicates += 1
            continue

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

        row_hash = _raw_row_hash(row)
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
                import_batch_id=batch.id if batch is not None else None,
                hash_dedup=row_hash,
            )
        )
        # Evita doppio insert nello stesso file per righe con la stessa famiglia (ADR-0005,
        # ADR-0039 p.5): entra l'hash del nome raw, quello che si salva.
        existing_hashes.add(row_hash)
        imported += 1
        imported_rows.append(row)

    if batch is not None:
        batch.row_count = imported

    return {
        "imported": imported,
        "skipped_duplicates": skipped_duplicates,
        "pending_categories": pending_categories,
        "imported_rows": imported_rows,
    }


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


@router.post("/historical/dry-run")
def import_historical_dry_run(file: UploadFile):
    """Dry-run import storico master sheet (R1, ADR-0015 punto 6): parse + pipeline
    dedup/reconciliation contro un **DB temporaneo effimero** (mai `data/portfolio.db`
    reale). Report di validazione manuale prima del commit su DB live."""
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="Atteso un file .xlsx (master sheet storico).")

    content = file.file.read()
    min_year, _ = get_effective("import_min_year")
    try:
        parsed = parse_master_sheet_xlsx(io.BytesIO(content), sheet_name=str(min_year), sheet_year=min_year)
    except Exception:  # file/tab non nel formato master sheet atteso: esito del file, non errore HTTP
        logger.warning("Dry-run storico: parse fallito", exc_info=True)
        return {
            "ok": False,
            "reasons": [f"Impossibile leggere il file: atteso il master sheet con il foglio «{min_year}»."],
            "period": None,
            "totals": _sum_by_type([]),
            "new_totals": _sum_by_type([]),
            "would_import": 0,
            "skipped_duplicates": 0,
            "skipped_rows": [],
            "pending_categories": [],
            "monthly_quadrature": [],
        }

    temp_engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, future=True)
    Base.metadata.create_all(temp_engine)
    TempSession = sessionmaker(bind=temp_engine, autoflush=False, expire_on_commit=False, future=True)

    try:
        with TempSession() as temp_session:
            stats = _ingest_master_sheet_rows(temp_session, parsed["rows"], batch=None)
            temp_session.commit()
    finally:
        temp_engine.dispose()  # scarta la connessione/engine effimero a fine richiesta

    dates = [row["date"] for row in parsed["rows"]]
    return {
        # Campi additivi (ux-import-dashboard, ADR-0042): `period` = intervallo di date del file; `totals` = tutte
        # le righe valide del file, `new_totals` = le righe valide senza i duplicati INTERNI al file (DB effimero:
        # il dry-run non vede le righe gia' presenti nel DB vivo, D2 aperta in ADR-0042 p.11). Quelli sotto sono invariati.
        "ok": bool(dates),
        "reasons": [] if dates else ["Nessuna riga valida nel file."],
        "period": {"from": f"{min(dates):%Y-%m-%d}", "to": f"{max(dates):%Y-%m-%d}"} if dates else None,
        "totals": _sum_by_type(parsed["rows"]),
        "new_totals": _sum_by_type(stats["imported_rows"]),
        "would_import": stats["imported"],
        "skipped_duplicates": stats["skipped_duplicates"],
        "skipped_rows": parsed["skipped"],
        "pending_categories": stats["pending_categories"],
        "monthly_quadrature": _monthly_quadrature(stats["imported_rows"], parsed["monthly_reference"]),
    }


@router.post("/historical/commit")
def import_historical_commit(file: UploadFile, session: Session = Depends(get_session)):
    """Import definitivo storico master sheet su DB live — da eseguire solo dopo
    validazione manuale del report di `/import/historical/dry-run` (processo umano,
    nessun flag di conferma nel codice: il dedup hash protegge da doppio import, ADR-0015
    punto 6)."""
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="Atteso un file .xlsx (master sheet storico).")

    content = file.file.read()
    min_year, _ = get_effective("import_min_year", session=session)
    try:
        parsed = parse_master_sheet_xlsx(io.BytesIO(content), sheet_name=str(min_year), sheet_year=min_year)
    except Exception as exc:
        logger.warning("Commit storico: parse fallito", exc_info=True)
        raise HTTPException(
            status_code=400,
            detail=f"Impossibile leggere il file: atteso il master sheet con il foglio «{min_year}».",
        ) from exc

    # Parsing fuori dalla sezione; letture decisionali e scritture sotto lo stesso lock (ADR-0038 p.6).
    with maintenance.writer(session):
        try:
            batch = ImportBatch(source=HISTORICAL_SOURCE, filename=file.filename, row_count=0)
            session.add(batch)
            session.flush()  # assegna batch.id

            stats = _ingest_master_sheet_rows(session, parsed["rows"], batch=batch)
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
        "skipped_duplicates": stats["skipped_duplicates"],
        "skipped_rows": parsed["skipped"],
        "pending_categories": stats["pending_categories"],
        "monthly_quadrature": _monthly_quadrature(stats["imported_rows"], parsed["monthly_reference"]),
    }

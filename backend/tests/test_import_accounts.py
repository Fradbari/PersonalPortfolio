"""Test T3 (data-ops, ADR-0039 p.3-5): risoluzione raw -> canonico e dedup per famiglia di hash.

Copre `resolve_account_name`/`account_name_family` (unit), i due importer (My Finance e commit
dello storico master sheet) e il twin check di `POST /transactions`.

Infrastruttura (nessun test di router import esisteva prima): i parser sono sostituiti con
`monkeypatch` (restituiscono le righe che il test imposta in `env.state.rows`), e
la replica non si tocca: `imports.py` passa da `maintenance.refresh_replica_best_effort` (R-23, T4b)
e la fixture autouse di conftest neutralizza `app.db.refresh_read_only_replica`.

Il merge dei conti e' quello vero (T4): l'helper `merge` chiama `POST /accounts/{id}/merge` sul
router `accounts`, con backup preventivo finto (`fake_backup`, conftest) e replica neutralizzata
(fixture autouse di conftest, via `maintenance.refresh_replica_best_effort`).
"""
from __future__ import annotations

import importlib.util
import sqlite3
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import db as app_db
from app.db import Base, get_session
from app.ingestion.reconciliation import (
    ACCOUNT_ALIAS_CONFLICT_DETAIL,
    account_name_family,
    compute_hash_dedup,
    resolve_account_name,
)
from app.models import Account, AccountAlias, Category, ImportBatch, Transaction
from app.routers import accounts as accounts_router
from app.routers import imports as imports_router
from app.routers import transactions as transactions_router

XLSX_UPLOAD = (
    "export.xlsx",
    b"contenuto-irrilevante-i-parser-sono-sostituiti",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
)

IMPORTERS = ["my_finance", "master_sheet"]

# (conto sorgente, conto di destinazione) dei due versi possibili del merge: il conto che
# sopravvive e' il target, il nome della sorgente diventa alias.
MERGE_DIRECTIONS = [
    pytest.param("Principale", "principale", id="Principale-nel-principale"),
    pytest.param("principale", "Principale", id="principale-nel-Principale"),
]


# --------------------------------------------------------------------------------------
# Infrastruttura
# --------------------------------------------------------------------------------------


@pytest.fixture
def env(monkeypatch, fake_backup, fake_master_workbook):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, future=True)

    with Session() as session:
        category = Category(name="Alimentari")
        session.add(category)
        session.commit()
        category_id = category.id

    def override_get_session():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    app = FastAPI()
    app.include_router(imports_router.router)
    app.include_router(transactions_router.router)
    app.include_router(accounts_router.router)
    app.dependency_overrides[get_session] = override_get_session

    state = SimpleNamespace(rows=[])

    def _fake_my_finance(_file):
        return list(state.rows), 0

    def _fake_master_sheet(_file, **_kwargs):
        # Il parser master sheet non produce la chiave `tag`.
        rows = [{k: v for k, v in row.items() if k != "tag"} for row in state.rows]
        return {"rows": rows, "skipped": [], "monthly_reference": []}

    monkeypatch.setattr(imports_router, "parse_my_finance_xlsx", _fake_my_finance)
    monkeypatch.setattr(imports_router, "validate_my_finance_xlsx", lambda _f: [])  # parser finto: i byte non sono un xlsx
    monkeypatch.setattr(imports_router, "parse_master_sheet_xlsx", _fake_master_sheet)
    # Nessun patch per nome: dopo R-23 (T4b) `imports.py` rigenera la replica via
    # `maintenance.refresh_replica_best_effort`, che chiama `app.db.refresh_read_only_replica` come
    # attributo del modulo: lo copre la fixture autouse di conftest.
    # Il dry-run chiama `get_effective("import_min_year")` senza sessione: aprirebbe il DB reale.
    monkeypatch.setattr(imports_router, "get_effective", lambda key, session=None: (2026, "env"))

    try:
        yield SimpleNamespace(
            client=TestClient(app), Session=Session, engine=engine, state=state, category_id=category_id
        )
    finally:
        engine.dispose()


def make_rows(
    account: str,
    count: int = 5,
    *,
    first_amount: float = 10.0,
    month: int = 1,
    category: str = "Alimentari",
    type_: str = "expense",
) -> list[dict]:
    """Righe nel contratto dei parser (`date`, `amount`, `currency`, `type`, `category_raw`,
    `account_raw`, `comment`, `tag`): date e importi distinti, quindi hash distinti."""
    return [
        {
            "date": datetime(2026, month, 1 + i),
            "amount": first_amount + i,
            "currency": "EUR",
            "type": type_,
            "category_raw": category,
            "account_raw": account,
            "comment": None,
            "tag": None,
        }
        for i in range(count)
    ]


def run_import(env, importer: str, rows: list[dict]) -> dict:
    env.state.rows = rows
    if importer == "my_finance":
        resp = env.client.post("/import/my-finance", files={"file": XLSX_UPLOAD})
    else:
        resp = env.client.post("/import/historical/commit", files={"file": XLSX_UPLOAD})
    assert resp.status_code == 200, resp.text
    return resp.json()


def row_hash(row: dict, account_name: str) -> str:
    return compute_hash_dedup(row["date"], row["amount"], row["category_raw"], account_name, row["type"])


def count(env, model) -> int:
    with env.Session() as session:
        return session.scalar(select(func.count()).select_from(model))


def account_names(env) -> set[str]:
    with env.Session() as session:
        return set(session.execute(select(Account.name)).scalars())


def all_hashes(env) -> set[str]:
    with env.Session() as session:
        return set(session.execute(select(Transaction.hash_dedup)).scalars())


def seed_accounts(env, *names: str) -> None:
    with env.Session() as session:
        for name in names:
            session.add(Account(name=name))
        session.commit()


def seed_alias(env, alias: str, account_name: str) -> None:
    with env.Session() as session:
        account = session.execute(select(Account).where(Account.name == account_name)).scalar_one()
        session.add(AccountAlias(alias=alias, account_id=account.id))
        session.commit()


def merge(env, source_name: str, target_name: str) -> dict:
    """Unisce `source_name` in `target_name` con il merge vero: `POST /accounts/{id}/merge`
    (ADR-0039 p.6). Il conto che sopravvive e' il target, il nome della sorgente diventa alias."""
    with env.Session() as session:
        source_id = session.execute(select(Account.id).where(Account.name == source_name)).scalar_one()
        target_id = session.execute(select(Account.id).where(Account.name == target_name)).scalar_one()
    resp = env.client.post(f"/accounts/{source_id}/merge", json={"target_id": target_id, "confirm": True})
    assert resp.status_code == 200, resp.text
    return resp.json()


def post_manual(env, account: str, *, amount: float = 12.5, **extra):
    body = {
        "date": "2026-01-05T00:00:00",
        "amount": amount,
        "currency": "EUR",
        "type": "expense",
        "category_id": env.category_id,
        "account": account,
        "comment": None,
        "tag": None,
        # R-17: la data e' fissa (gennaio 2026); `confirm_future_date` fa si' che nessun test dipenda
        # dall'orologio (senza, con un orologio indietro nel tempo scatterebbe il 409 `future_date`).
        "confirm_future_date": True,
        **extra,
    }
    return env.client.post("/transactions", json=body)


MANUAL_ROW = {
    "date": datetime(2026, 1, 5),
    "amount": 12.5,
    "currency": "EUR",
    "type": "expense",
    "category_raw": "Alimentari",
    "comment": None,
    "tag": None,
}


def manual_equivalent_row(account: str) -> dict:
    """Riga di import con gli stessi campi stabili di `post_manual` a parita' di default."""
    return {**MANUAL_ROW, "account_raw": account}


# --------------------------------------------------------------------------------------
# Unit: resolve_account_name / account_name_family
# --------------------------------------------------------------------------------------


def test_resolve_account_name_without_alias_returns_raw(env):
    seed_accounts(env, "principale")
    with env.Session() as session:
        assert resolve_account_name(session, "principale") == "principale"
        assert resolve_account_name(session, "mai-visto") == "mai-visto"


def test_resolve_account_name_alias_returns_target_name_case_sensitive(env):
    seed_accounts(env, "principale")
    seed_alias(env, "Principale", "principale")
    with env.Session() as session:
        assert resolve_account_name(session, "Principale") == "principale"
        assert resolve_account_name(session, "principale") == "principale"
        # Confronto esatto: un terzo nome che differisce solo per le maiuscole non e' un alias.
        assert resolve_account_name(session, "PRINCIPALE") == "PRINCIPALE"


def test_account_name_family_without_alias_is_only_raw(env):
    seed_accounts(env, "principale", "Finance")
    seed_alias(env, "Fin", "Finance")
    with env.Session() as session:
        assert account_name_family(session, "principale") == ["principale"]
        assert account_name_family(session, "mai-visto") == ["mai-visto"]


def test_account_name_family_from_alias_is_raw_canonical_then_aliases_without_duplicates(env):
    seed_accounts(env, "principale")
    seed_alias(env, "PRINCIPALE", "principale")  # id 1
    seed_alias(env, "Principale", "principale")  # id 2
    with env.Session() as session:
        # `Principale` compare una sola volta (in testa, come raw), non anche tra gli alias.
        assert account_name_family(session, "Principale") == ["Principale", "principale", "PRINCIPALE"]


def test_account_name_family_from_canonical_is_raw_then_its_aliases(env):
    seed_accounts(env, "principale")
    seed_alias(env, "PRINCIPALE", "principale")
    seed_alias(env, "Principale", "principale")
    with env.Session() as session:
        assert account_name_family(session, "principale") == ["principale", "PRINCIPALE", "Principale"]


def test_account_name_family_orders_aliases_by_id_not_alphabetically(env):
    seed_accounts(env, "principale")
    seed_alias(env, "zeta", "principale")
    seed_alias(env, "alfa", "principale")
    with env.Session() as session:
        assert account_name_family(session, "principale") == ["principale", "zeta", "alfa"]


def test_account_name_family_does_not_leak_aliases_of_other_accounts(env):
    seed_accounts(env, "principale", "Finance")
    seed_alias(env, "Principale", "principale")
    seed_alias(env, "Fin", "Finance")
    with env.Session() as session:
        assert account_name_family(session, "Fin") == ["Fin", "Finance"]
        assert account_name_family(session, "Finance") == ["Finance", "Fin"]
        assert account_name_family(session, "Principale") == ["Principale", "principale"]


# --------------------------------------------------------------------------------------
# Obbligatorio 1: idempotenza del re-import dopo un merge
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("importer", IMPORTERS)
@pytest.mark.parametrize("source,target", MERGE_DIRECTIONS)
def test_reimport_after_merge_imports_nothing(env, importer, source, target):
    n = 5
    # Due file con righe DIVERSE (mese 1 e mese 2, importi diversi): ciascuno si ritrova solo
    # attraverso l'hash del proprio nome o, dopo il merge, attraverso la famiglia di nomi.
    file_lower = make_rows("principale", n)
    file_upper = make_rows("Principale", n, first_amount=100.0, month=2)

    assert run_import(env, importer, file_lower)["imported"] == n
    assert run_import(env, importer, file_upper)["imported"] == n
    assert account_names(env) == {"principale", "Principale"}
    assert count(env, Transaction) == 2 * n
    hashes_before = all_hashes(env)
    assert len(hashes_before) == 2 * n

    merge(env, source, target)

    # Il merge non tocca l'hash di nessuna riga: insieme identico, letto dal DB.
    assert all_hashes(env) == hashes_before
    assert account_names(env) == {target}

    # Re-import con gli stessi nomi del primo giro (ritrovabili anche dall'hash raw da solo).
    for rows in (file_lower, file_upper):
        result = run_import(env, importer, rows)
        assert result["imported"] == 0
        assert result["skipped_duplicates"] == n

    # Re-import "incrociato": le righe del file A arrivano col nome dell'altro conto e viceversa.
    # Dopo il merge uno dei due nomi e' il canonico e l'altro l'alias che punta al sopravvissuto,
    # quindi nessuno dei due hash coincide con quello registrato: si ritrovano solo attraverso la
    # famiglia (ADR-0039 p.5). Senza famiglia questo giro importerebbe 2n righe duplicate.
    swap = {"principale": "Principale", "Principale": "principale"}
    for rows in (file_lower, file_upper):
        crossed = [{**row, "account_raw": swap[row["account_raw"]]} for row in rows]
        assert {row_hash(r, r["account_raw"]) for r in crossed}.isdisjoint(hashes_before)
        result = run_import(env, importer, crossed)
        assert result["imported"] == 0
        assert result["skipped_duplicates"] == n

    assert count(env, Transaction) == 2 * n
    assert all_hashes(env) == hashes_before
    assert account_names(env) == {target}


# --------------------------------------------------------------------------------------
# Obbligatorio 2: un import col nome vecchio non ricrea il conto
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("importer", IMPORTERS)
@pytest.mark.parametrize("source,target", MERGE_DIRECTIONS)
def test_import_with_old_name_after_merge_does_not_recreate_account(env, importer, source, target):
    run_import(env, importer, make_rows("principale", 3))
    run_import(env, importer, make_rows("Principale", 3))
    merge(env, source, target)
    assert account_names(env) == {target}
    accounts_before = count(env, Account)

    new_rows = make_rows(source, 4, first_amount=100.0, month=2)
    result = run_import(env, importer, new_rows)

    assert result["imported"] == 4
    assert count(env, Account) == accounts_before
    assert source not in account_names(env)
    assert account_names(env) == {target}
    with env.Session() as session:
        new = session.execute(
            select(Transaction).where(Transaction.import_batch_id == result["import_batch_id"])
        ).scalars().all()
        assert len(new) == 4
        # `transactions.account` e' il canonico; l'hash resta quello del nome raw del file
        # (ADR-0039 p.4): non cambia formula ne' valore.
        assert {t.account for t in new} == {target}
        assert {t.hash_dedup for t in new} == {row_hash(r, source) for r in new_rows}


# --------------------------------------------------------------------------------------
# Famiglia di hash: import e inserimento manuale si riconoscono tra loro
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("importer", IMPORTERS)
@pytest.mark.parametrize("source,target", MERGE_DIRECTIONS)
def test_import_with_alias_name_dedups_against_rows_of_canonical(env, importer, source, target):
    """Il caso che senza la famiglia fallirebbe: le righe stanno sul conto che sopravvive
    (hash del suo nome), l'import porta il nome alias: hash diverso, stesso conto."""
    seed_accounts(env, source)
    run_import(env, importer, make_rows(target, 4))
    merge(env, source, target)
    assert count(env, Transaction) == 4

    result = run_import(env, importer, make_rows(source, 4))

    assert result["imported"] == 0
    assert result["skipped_duplicates"] == 4
    assert count(env, Transaction) == 4


@pytest.mark.parametrize("importer", IMPORTERS)
@pytest.mark.parametrize("source,target", MERGE_DIRECTIONS)
def test_manual_on_canonical_then_import_with_alias_is_duplicate(env, importer, source, target):
    seed_accounts(env, source, target)
    merge(env, source, target)

    assert post_manual(env, target).status_code == 200

    result = run_import(env, importer, [manual_equivalent_row(source)])

    assert result["imported"] == 0
    assert result["skipped_duplicates"] == 1
    assert count(env, Transaction) == 1


@pytest.mark.parametrize("importer", IMPORTERS)
@pytest.mark.parametrize("source,target", MERGE_DIRECTIONS)
def test_import_with_alias_then_manual_on_canonical_returns_409_with_twin(env, importer, source, target):
    seed_accounts(env, source, target)
    merge(env, source, target)

    assert run_import(env, importer, [manual_equivalent_row(source)])["imported"] == 1
    with env.Session() as session:
        twin_id = session.execute(select(Transaction.id)).scalar_one()

    for account in (target, source):  # col nome canonico e con lo stesso nome alias
        resp = post_manual(env, account)

        assert resp.status_code == 409
        detail = resp.json()["detail"]
        assert detail["reason"] == "duplicate"
        assert detail["transaction"]["id"] == twin_id
        assert detail["transaction"]["account"] == target
    assert count(env, Transaction) == 1


def test_manual_with_alias_name_saves_on_canonical_with_canonical_hash(env):
    seed_accounts(env, "principale", "Principale")
    merge(env, "Principale", "principale")

    with patch.object(
        transactions_router, "get_or_create_account", wraps=transactions_router.get_or_create_account
    ) as spy:
        resp = post_manual(env, "Principale")

    assert resp.status_code == 200
    assert resp.json()["account"] == "principale"
    assert spy.call_args.args[1] == "principale"
    assert account_names(env) == {"principale"}
    expected = compute_hash_dedup(datetime(2026, 1, 5), 12.5, "Alimentari", "principale", "expense")
    assert all_hashes(env) == {expected}


# --------------------------------------------------------------------------------------
# allow_duplicate: #n sull'hash della gemella trovata
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("importer", IMPORTERS)
def test_allow_duplicate_with_twin_found_through_alias_suffixes_twin_hash(env, importer):
    seed_accounts(env, "principale", "Principale")
    merge(env, "Principale", "principale")
    # Riga importata col nome alias: hash del nome `Principale`, account = canonico.
    assert run_import(env, importer, [manual_equivalent_row("Principale")])["imported"] == 1
    twin_hash = compute_hash_dedup(datetime(2026, 1, 5), 12.5, "Alimentari", "Principale", "expense")
    assert all_hashes(env) == {twin_hash}

    first = post_manual(env, "principale", allow_duplicate=True)
    second = post_manual(env, "principale", allow_duplicate=True)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["account"] == "principale"
    assert all_hashes(env) == {twin_hash, f"{twin_hash}#1", f"{twin_hash}#2"}
    # Il suffisso non e' mai visto dall'importer: il re-import trova solo l'hash base.
    again = run_import(env, importer, [manual_equivalent_row("Principale")])
    assert again["imported"] == 0
    assert again["skipped_duplicates"] == 1


@pytest.mark.parametrize("importer", IMPORTERS)
@pytest.mark.parametrize("source,target", MERGE_DIRECTIONS)
def test_allow_duplicate_with_alias_name_and_twin_on_canonical_suffixes_canonical_hash(
    env, importer, source, target
):
    """R-17: `POST` col nome ALIAS e gemella sul conto canonico (hash del nome canonico). Senza
    `allow_duplicate` e' 409 sulla gemella; con `allow_duplicate` la riga va sul canonico e il
    suffisso `#n` si appoggia all'hash della gemella trovata (quello del canonico), non a quello
    del nome alias con cui arriva la richiesta."""
    seed_accounts(env, source, target)
    merge(env, source, target)
    assert run_import(env, importer, [manual_equivalent_row(target)])["imported"] == 1
    twin_hash = row_hash(manual_equivalent_row(target), target)
    alias_hash = row_hash(manual_equivalent_row(source), source)
    assert all_hashes(env) == {twin_hash}

    refused = post_manual(env, source)
    assert refused.status_code == 409
    assert refused.json()["detail"]["reason"] == "duplicate"

    resp = post_manual(env, source, allow_duplicate=True)

    assert resp.status_code == 200
    assert resp.json()["account"] == target
    assert all_hashes(env) == {twin_hash, f"{twin_hash}#1"}
    assert f"{alias_hash}#1" not in all_hashes(env)
    assert account_names(env) == {target}
    # L'importer vede solo l'hash base: il re-import col nome alias resta un duplicato.
    again = run_import(env, importer, [manual_equivalent_row(source)])
    assert again["imported"] == 0
    assert again["skipped_duplicates"] == 1


@pytest.mark.parametrize("importer", IMPORTERS)
def test_reimport_under_alias_moved_by_a_chain_of_merges_is_a_duplicate(env, importer):
    """R-17, catena A->B->C: l'alias `A` nasce sul conto B e il secondo merge lo sposta su C.
    Un re-import col nome `A` (e uno col nome `B`, anch'esso alias di C) non importa nulla, non
    ricrea nessun conto e le righe nuove vanno sul canonico finale `C`."""
    n = 3
    seed_accounts(env, "B", "C")
    rows_a = make_rows("A", n)
    assert run_import(env, importer, rows_a)["imported"] == n
    merge(env, "A", "B")
    merge(env, "B", "C")
    with env.Session() as session:
        aliases = dict(session.execute(select(AccountAlias.alias, Account.name).join(Account)).all())
    assert aliases == {"A": "C", "B": "C"}  # `A` e' passato da B a C
    assert account_names(env) == {"C"}
    hashes_before = all_hashes(env)
    assert hashes_before == {row_hash(r, "A") for r in rows_a}

    for raw in ("A", "B", "C"):  # i tre nomi della famiglia di C
        reimport = run_import(env, importer, [{**r, "account_raw": raw} for r in rows_a])
        assert reimport["imported"] == 0
        assert reimport["skipped_duplicates"] == n

    # Righe davvero nuove, col nome vecchio `A`: si importano sul canonico, hash del nome raw.
    new_rows = make_rows("A", 2, first_amount=100.0, month=2)
    result = run_import(env, importer, new_rows)
    assert result["imported"] == 2
    assert account_names(env) == {"C"}
    assert all_hashes(env) == hashes_before | {row_hash(r, "A") for r in new_rows}
    with env.Session() as session:
        assert set(session.execute(select(Transaction.account)).scalars()) == {"C"}


@pytest.mark.parametrize("first_name,second_name", [("Principale", "principale"), ("principale", "Principale")])
def test_post_with_several_twins_in_family_uses_the_oldest(env, first_name, second_name):
    """Con piu' gemelle nella famiglia vince la piu' vecchia (ORDER BY id), qualunque sia il
    suo nome: se vincesse l'hash base o l'ordine dell'indice, una delle due parametrizzazioni
    sceglierebbe la gemella sbagliata."""
    run_import(env, "my_finance", [manual_equivalent_row(first_name)])
    run_import(env, "my_finance", [manual_equivalent_row(second_name)])
    with env.Session() as session:
        first_id, _second_id = session.execute(select(Transaction.id).order_by(Transaction.id)).scalars().all()
    merge(env, "Principale", "principale")

    resp = post_manual(env, "principale")
    assert resp.status_code == 409
    assert resp.json()["detail"]["transaction"]["id"] == first_id

    resp = post_manual(env, "principale", allow_duplicate=True)
    assert resp.status_code == 200
    oldest_hash = compute_hash_dedup(datetime(2026, 1, 5), 12.5, "Alimentari", first_name, "expense")
    newest_hash = compute_hash_dedup(datetime(2026, 1, 5), 12.5, "Alimentari", second_name, "expense")
    assert oldest_hash != newest_hash
    assert f"{oldest_hash}#1" in all_hashes(env)
    # R-14: l'ordinale non si appoggia mai all'hash della gemella piu' NUOVA.
    assert f"{newest_hash}#1" not in all_hashes(env)


@pytest.mark.parametrize("first", ["riga-alias", "riga-base"])
def test_post_race_path_resolves_twin_with_family_query_oldest_first(env, first):
    """Percorso di corsa: dopo l'IntegrityError sull'hash base la gemella si rilegge con la
    stessa query della famiglia (la piu' vecchia). Qui la richiesta concorrente "vincente" e'
    simulata (stesso schema di test_transactions_manual) inserendo due righe, una con l'hash
    del canonico e una con quello di un alias, nei due ordini possibili: deve tornare la prima."""
    seed_accounts(env, "principale", "Principale")
    merge(env, "Principale", "principale")
    base_hash = compute_hash_dedup(datetime(2026, 1, 5), 12.5, "Alimentari", "principale", "expense")
    alias_hash = compute_hash_dedup(datetime(2026, 1, 5), 12.5, "Alimentari", "Principale", "expense")
    inserted = [("riga-alias", alias_hash), ("riga-base", base_hash)]
    if first == "riga-base":
        inserted.reverse()
    seen_accounts: list[str] = []

    def _concurrent_winner(session, account):
        seen_accounts.append(account)
        for comment, hash_dedup in inserted:
            session.add(
                Transaction(
                    date=datetime(2026, 1, 5), amount=12.5, currency="EUR", type="expense",
                    category_id=env.category_id, category_raw="Alimentari", account="principale",
                    comment=comment, tag=None, source="manual", import_batch_id=None, hash_dedup=hash_dedup,
                )
            )
        session.commit()

    with patch.object(transactions_router, "get_or_create_account", side_effect=_concurrent_winner):
        resp = post_manual(env, "Principale")

    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["reason"] == "duplicate"
    assert detail["transaction"]["comment"] == first
    assert seen_accounts == ["principale"]  # get_or_create_account riceve il canonico
    assert count(env, Transaction) == 2  # nessuna riga del tentativo perdente


# --------------------------------------------------------------------------------------
# Dedup dentro lo stesso file e senza alias
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("importer", IMPORTERS)
@pytest.mark.parametrize(
    "first_name,second_name",
    [
        pytest.param("principale", "Principale", id="canonico-poi-alias"),
        pytest.param("Principale", "principale", id="alias-poi-canonico"),
    ],
)
def test_within_file_rows_differing_only_by_names_of_merged_account_count_as_one(
    env, importer, first_name, second_name
):
    """Trade-off dichiarato (ADR-0039 p.5 + piano): dentro un file il confronto usa la
    famiglia e in `existing_hashes` entra l'hash del nome raw, quindi due righe che
    differiscono solo per due nomi dello stesso conto unito contano come una, in qualunque
    ordine compaiano (R-17): vince la prima, la seconda e' il duplicato."""
    seed_accounts(env, "principale", "Principale")
    merge(env, "Principale", "principale")
    rows = [manual_equivalent_row(first_name), manual_equivalent_row(second_name)]

    result = run_import(env, importer, rows)

    assert result["imported"] == 1
    assert result["skipped_duplicates"] == 1
    assert count(env, Transaction) == 1
    # Si salva l'hash del nome RAW della riga importata (la prima), mai quello della seconda.
    assert all_hashes(env) == {row_hash(rows[0], first_name)}
    with env.Session() as session:
        assert session.execute(select(Transaction.account)).scalar_one() == "principale"


@pytest.mark.parametrize("importer", IMPORTERS)
def test_without_aliases_rows_differing_by_account_name_stay_distinct(env, importer):
    rows = [manual_equivalent_row("principale"), manual_equivalent_row("Principale")]

    result = run_import(env, importer, rows)

    assert result["imported"] == 2
    assert result["skipped_duplicates"] == 0
    assert account_names(env) == {"principale", "Principale"}
    assert all_hashes(env) == {row_hash(r, r["account_raw"]) for r in rows}


@pytest.mark.parametrize("importer", IMPORTERS)
def test_without_aliases_identical_rows_in_same_file_count_once(env, importer):
    """Comportamento di oggi (ADR-0005), invariato senza alias."""
    rows = [manual_equivalent_row("principale"), manual_equivalent_row("principale")]

    result = run_import(env, importer, rows)

    assert result["imported"] == 1
    assert result["skipped_duplicates"] == 1


# --------------------------------------------------------------------------------------
# Piu' di 900 hash nella query
# --------------------------------------------------------------------------------------


def _lower_sqlite_variable_limit(engine, limit: int = 999) -> bool:
    """Riporta il limite di variabili della connessione al default storico di SQLite (999):
    un `.in_()` non spezzato fallirebbe con "too many SQL variables" invece di passare
    inosservato sul limite largo delle build recenti. `Connection.setlimit` e' di Python 3.11+."""
    raw = engine.raw_connection()
    try:
        dbapi = raw.dbapi_connection
        if not hasattr(dbapi, "setlimit"):
            return False
        dbapi.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, limit)
        return True
    finally:
        raw.close()


@pytest.mark.parametrize("importer", IMPORTERS)
def test_family_hash_lookup_is_chunked_over_900_hashes(env, importer):
    seed_accounts(env, "principale", "Principale", "PRINCIPALE")
    merge(env, "Principale", "principale")
    merge(env, "PRINCIPALE", "principale")
    with env.Session() as session:
        assert account_name_family(session, "Principale") == ["Principale", "principale", "PRINCIPALE"]

    n = 400  # 400 righe x famiglia di 3 nomi = 1200 hash nella ricerca
    rows = [
        {**make_rows("Principale", 1)[0], "date": datetime(2026, 1, 1 + i % 28), "amount": 1.0 + i}
        for i in range(n)
    ]
    assert len({row_hash(r, "Principale") for r in rows}) == n

    _lower_sqlite_variable_limit(env.engine)

    in_param_counts: list[int] = []

    @event.listens_for(env.engine, "before_cursor_execute")
    def _record(conn, cursor, statement, parameters, context, executemany):
        if "hash_dedup IN" in statement:
            in_param_counts.append(len(parameters))

    # Prima passata: le righe entrano col nome del TERZO conto della famiglia, cosi' la
    # seconda passata le trova solo attraverso l'hash di quel nome (sparso su piu' blocchi).
    first_pass = [{**r, "account_raw": "PRINCIPALE"} for r in rows]
    assert run_import(env, importer, first_pass)["imported"] == n
    in_param_counts.clear()

    result = run_import(env, importer, rows)

    assert result["imported"] == 0
    assert result["skipped_duplicates"] == n
    assert count(env, Transaction) == n
    assert sum(in_param_counts) == 3 * n
    assert len(in_param_counts) >= 2
    assert max(in_param_counts) <= 900


# --------------------------------------------------------------------------------------
# Dry-run storico: legge il DB vivo in sola lettura (ADR-0043)
# --------------------------------------------------------------------------------------


def test_historical_dry_run_reads_live_db_and_sees_the_alias_family(env):
    seed_accounts(env, "principale", "Principale")
    merge(env, "Principale", "principale")
    rows = make_rows("principale", 4)
    assert run_import(env, "master_sheet", rows)["imported"] == 4
    live_hashes = all_hashes(env)
    live_aliases = count(env, AccountAlias)

    # Stesse righe, col nome che sul DB vivo e' un alias: da ADR-0043 (D2 chiusa) il dry-run legge il DB vivo
    # e la famiglia di hash (ADR-0039 p.5) le riconosce tutte come gia' presenti. Sola lettura.
    env.state.rows = make_rows("Principale", 4)
    resp = env.client.post("/import/historical/dry-run", files={"file": XLSX_UPLOAD})

    assert resp.status_code == 200
    body = resp.json()
    assert body["would_import"] == 0
    assert body["skipped_duplicates"] == 4
    assert all_hashes(env) == live_hashes
    assert count(env, AccountAlias) == live_aliases
    assert count(env, Transaction) == 4
    assert account_names(env) == {"principale"}


# --------------------------------------------------------------------------------------
# T4b: trigger di esclusione nome/alias -> 409 fisso, mai il ramo "duplicato" (ADR-0039 p.2)
# --------------------------------------------------------------------------------------


def install_alias_triggers(env) -> None:
    """Installa sull'engine in-memory (`create_all`, senza revision) i 4 trigger di `0008`, presi
    dalla revision stessa: una sola fonte, nessuna copia del DDL nei test."""
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0008_account_aliases.py"
    spec = importlib.util.spec_from_file_location("revision_0008_for_tests", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with env.engine.begin() as conn:
        for statement in module._CREATE_TRIGGERS:
            conn.exec_driver_sql(statement)


def stale_alias_setup(env, monkeypatch, *resolvers) -> None:
    """Conto "principale" con alias "Vecchio" e trigger installati; i `resolvers` (funzioni di
    risoluzione dei router) sono forzati all'identita': simulano la lettura che non ha visto
    l'alias (merge concorrente fra lettura e scrittura), cioe' il caso che i trigger coprono."""
    seed_accounts(env, "principale")
    seed_alias(env, "Vecchio", "principale")
    install_alias_triggers(env)
    for router in resolvers:
        monkeypatch.setattr(router, "resolve_account_name", lambda session, raw: raw)


@pytest.mark.parametrize("importer", IMPORTERS)
def test_importer_returns_fixed_409_when_the_alias_trigger_fires(env, monkeypatch, importer):
    stale_alias_setup(env, monkeypatch, imports_router)
    batches_before = count(env, ImportBatch)
    env.state.rows = make_rows("Vecchio", 3)
    url = "/import/my-finance" if importer == "my_finance" else "/import/historical/commit"

    resp = env.client.post(url, files={"file": XLSX_UPLOAD})

    assert resp.status_code == 409
    assert resp.json()["detail"] == ACCOUNT_ALIAS_CONFLICT_DETAIL
    assert count(env, Transaction) == 0
    assert count(env, ImportBatch) == batches_before
    assert account_names(env) == {"principale"}


def test_post_manual_returns_alias_conflict_409_not_duplicate_on_the_base_branch(env, monkeypatch):
    stale_alias_setup(env, monkeypatch, transactions_router)

    resp = post_manual(env, "Vecchio")

    assert resp.status_code == 409
    assert resp.json()["detail"] == {
        "message": ACCOUNT_ALIAS_CONFLICT_DETAIL,
        "reason": "account_alias_conflict",
        "transaction": None,
    }
    assert count(env, Transaction) == 0
    assert account_names(env) == {"principale"}


def test_post_manual_returns_alias_conflict_409_on_the_allow_duplicate_branch(env, monkeypatch):
    stale_alias_setup(env, monkeypatch, transactions_router)
    # Gemella gia' presente (hash base del nome "Vecchio"): con allow_duplicate si entra nel loop
    # degli ordinali, e il trigger deve fermarlo al primo tentativo, senza `continue`.
    twin = manual_equivalent_row("Vecchio")
    with env.Session() as session:
        session.add(
            Transaction(
                date=twin["date"], amount=twin["amount"], currency="EUR", type="expense",
                category_id=env.category_id, category_raw="Alimentari", account="principale",
                comment=None, tag=None, source="manual", import_batch_id=None,
                hash_dedup=row_hash(twin, "Vecchio"),
            )
        )
        session.commit()
    inserts: list[str] = []

    @event.listens_for(env.engine, "before_cursor_execute")
    def _record(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("INSERT INTO TRANSACTIONS"):
            inserts.append(statement)

    resp = post_manual(env, "Vecchio", allow_duplicate=True)

    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["reason"] == "account_alias_conflict"
    assert detail["message"] == ACCOUNT_ALIAS_CONFLICT_DETAIL
    assert inserts == []  # il conto si crea (e il trigger scatta) prima dell'INSERT della riga
    assert count(env, Transaction) == 1


# --------------------------------------------------------------------------------------
# T4b: R-15 (una risoluzione per nome raw), R-23 (replica best-effort anche su OperationalError)
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("importer", IMPORTERS)
def test_prepare_dedup_runs_two_alias_queries_per_distinct_raw_name(env, importer):
    seed_accounts(env, "principale", "secondario")
    rows = make_rows("principale", 5) + make_rows("secondario", 5, first_amount=100.0)  # 10 righe, 2 nomi
    alias_statements: list[str] = []

    @event.listens_for(env.engine, "before_cursor_execute")
    def _record(conn, cursor, statement, parameters, context, executemany):
        if "account_aliases" in statement:
            alias_statements.append(statement)

    assert run_import(env, importer, rows)["imported"] == 10

    # Per nome raw: 1 risoluzione al canonico + 1 lettura degli alias della famiglia (R-15).
    assert len(alias_statements) == 2 * 2


def test_account_name_family_with_known_canonical_does_not_resolve_again(env):
    seed_accounts(env, "principale", "Principale")
    merge(env, "Principale", "principale")
    alias_statements: list[str] = []

    @event.listens_for(env.engine, "before_cursor_execute")
    def _record(conn, cursor, statement, parameters, context, executemany):
        if "account_aliases" in statement:
            alias_statements.append(statement)

    with env.Session() as session:
        assert account_name_family(session, "Principale", "principale") == ["Principale", "principale"]
        assert len(alias_statements) == 1  # solo gli alias, niente risoluzione
        alias_statements.clear()
        assert account_name_family(session, "Principale") == ["Principale", "principale"]
        assert len(alias_statements) == 2  # senza canonico: risoluzione + alias


@pytest.mark.parametrize("importer", IMPORTERS)
def test_replica_failure_with_operational_error_does_not_fail_the_import(env, monkeypatch, importer, caplog):
    """R-23: la replica e' best-effort anche quando SQLAlchemy solleva `OperationalError`
    (che non e' un `sqlite3.Error`): l'import e' gia' committato, la risposta e' 200."""

    def _boom():
        raise OperationalError("PRAGMA wal_checkpoint", {}, Exception("database is locked"))

    monkeypatch.setattr(app_db, "refresh_read_only_replica", _boom)

    result = run_import(env, importer, make_rows("principale", 3))

    assert result["imported"] == 3
    assert count(env, Transaction) == 3
    assert "Replica read-only non aggiornata" in caplog.text

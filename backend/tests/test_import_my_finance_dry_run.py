"""Test T2 (ux-import-dashboard, ADR-0042): `POST /import/my-finance/dry-run`.

Il dry-run legge il DB vivo in sola lettura: qui si prova che NON scrive (conteggi invariati, nessuna
`CategoryPending`, replica e sezione scrittore intoccate) e che non puo' divergere dall'import reale.
File sintetici (`make_my_finance_xlsx`, conftest), dati inventati.
"""
from __future__ import annotations

import json
from datetime import datetime

import pytest
from sqlalchemy import event, func, select

from app import maintenance
from app import db as app_db
from app.ingestion.reconciliation import compute_hash_dedup
from app.main import SPA_ROUTES
from app.models import Account, AccountAlias, Category, CategoryMap, CategoryPending, ImportBatch, Transaction
from app.routers import imports as imports_router

DRY = "/import/my-finance/dry-run"
REAL = "/import/my-finance"


def spesa(day: int, amount: float, category="CategoriaA", account="ContoTest", month=3):
    return (datetime(2026, month, day), category, account, amount)


def counts(env) -> dict[str, int]:
    with env.Session() as session:
        return {
            model.__tablename__: session.scalar(select(func.count()).select_from(model))
            for model in (Transaction, CategoryPending, Account, ImportBatch, CategoryMap)
        }


def test_nessuna_scrittura_ne_categoria_pending_ne_conto(import_env, make_my_finance_xlsx):
    data = make_my_finance_xlsx(spese=[spesa(1, 10.0, "CategoriaNonMappata", "ContoNuovo")])
    before = counts(import_env)
    body = import_env.post(DRY, data).json()
    assert body["ok"] and body["rows"]["new"] == 1 and body["unmapped_categories_count"] == 1
    assert counts(import_env) == before
    assert before["category_pending"] == 0


def test_nessuno_statement_di_scrittura_nemmeno_annullato_dal_rollback(import_env, make_my_finance_xlsx):
    """Il rollback nasconderebbe un `add`+`flush` nei conteggi, ma in produzione prenderebbe il lock di
    scrittura SQLite fuori dalla sezione scrittore (review M1): si controllano gli statement emessi."""
    statements: list[str] = []
    event.listen(import_env.engine, "before_cursor_execute", lambda *a: statements.append(a[2]))
    data = make_my_finance_xlsx(spese=[spesa(1, 10.0, "CategoriaNonMappata", "ContoNuovo")])
    assert import_env.post(DRY, data).json()["ok"]
    assert statements and all(s.lstrip().upper().startswith(("SELECT", "PRAGMA")) for s in statements), statements


def test_replica_e_sezione_scrittore_non_toccate(import_env, make_my_finance_xlsx, monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("il dry-run non deve scrivere")

    monkeypatch.setattr(maintenance, "refresh_replica_best_effort", boom)
    monkeypatch.setattr(app_db, "refresh_read_only_replica", boom)
    monkeypatch.setattr(maintenance, "writer", boom)
    for name in ("resolve_category", "get_or_create_account"):
        monkeypatch.setattr(imports_router, name, boom)
    resp = import_env.post(DRY, make_my_finance_xlsx(spese=[spesa(1, 10.0)]))
    assert resp.status_code == 200 and resp.json()["ok"]


def test_nuove_e_gia_presenti_su_db_seminato(import_env, make_my_finance_xlsx):
    assert import_env.post(REAL, make_my_finance_xlsx(spese=[spesa(1, 10.0), spesa(2, 20.0)])).status_code == 200
    data = make_my_finance_xlsx(spese=[spesa(1, 10.0), spesa(2, 20.0), spesa(3, 30.0)])
    body = import_env.post(DRY, data).json()
    assert body["rows"] == {"valid": 3, "new": 1, "duplicates": 2, "invalid": 0, "overlaps": 0, "would_import": 1}
    assert [r["amount"] for r in body["selectable_rows"]] == [30.0]
    assert body["totals"] == {"expense": 60.0, "income": 0.0}
    assert body["new_totals"] == {"expense": 30.0, "income": 0.0}


def test_famiglia_alias_conto_unito_e_duplicato(import_env, make_my_finance_xlsx):
    """Riga gia' importata col nome vecchio `ContoVecchio`, ora alias di `ContoUnico` (ADR-0039 p.5)."""
    day = datetime(2026, 3, 1)
    with import_env.Session() as session:
        account = Account(name="ContoUnico")
        session.add(account)
        session.flush()
        session.add(AccountAlias(alias="ContoVecchio", account_id=account.id))
        session.add(
            Transaction(
                date=day, amount=10.0, type="expense", category_raw="CategoriaA", account="ContoUnico",
                source="my_finance",
                hash_dedup=compute_hash_dedup(day, 10.0, "CategoriaA", "ContoVecchio", "expense"),
            )
        )
        session.commit()
    body = import_env.post(DRY, make_my_finance_xlsx(spese=[spesa(1, 10.0, account="ContoUnico")])).json()
    assert body["rows"]["duplicates"] == 1 and body["rows"]["new"] == 0


def test_duplicato_interno_al_file_e_dry_run_uguale_a_import(import_env, make_my_finance_xlsx):
    data = make_my_finance_xlsx(
        spese=[spesa(1, 10.0), spesa(1, 10.0), spesa(2, 20.0)],
        entrate=[(datetime(2026, 3, 5), "CategoriaB", "ContoTest", 100.0)],
    )
    dry = import_env.post(DRY, data).json()
    assert dry["rows"]["new"] == 3 and dry["rows"]["duplicates"] == 1
    real = import_env.post(REAL, data).json()  # subito dopo, stesso file
    assert real["imported"] == dry["rows"]["new"]
    assert real["skipped_duplicates"] == dry["rows"]["duplicates"]
    assert import_env.post(DRY, data).json()["rows"]["new"] == 0  # ora e' tutto gia' presente


def test_categorie_non_mappate_contano_solo_le_nuove(import_env, make_my_finance_xlsx):
    with import_env.Session() as session:
        category = Category(name="CategoriaCanonica")
        session.add(category)
        session.flush()
        session.add(CategoryMap(source="my_finance", source_name="CategoriaA", category_id=category.id))
        session.commit()
    data = make_my_finance_xlsx(spese=[spesa(1, 10.0, "CategoriaA"), spesa(2, 20.0, "CategoriaB")])
    assert import_env.post(DRY, data).json()["unmapped_categories_count"] == 1


@pytest.mark.parametrize(
    "kwargs, reason",
    [
        ({"spese": [spesa(1, 10.0)], "sheets": ("Spese",)}, "Foglio «Entrate» mancante."),
        ({"header": ["Data e ora", "Categoria", "Conto"]}, "colonne mancanti"),
        ({}, "Nessuna riga valida nel file."),
    ],
    ids=["foglio-mancante", "colonna-mancante", "zero-righe"],
)
def test_ko_e_200_con_motivi(import_env, make_my_finance_xlsx, kwargs, reason):
    resp = import_env.post(DRY, make_my_finance_xlsx(**kwargs))
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False and any(reason in r for r in body["reasons"])
    assert body["rows"]["valid"] == 0 and body["month"] is None


def test_ko_file_non_xlsx_ed_estensione_sbagliata(import_env, make_my_finance_xlsx):
    assert import_env.post(DRY, b"non-e-uno-zip").json()["reasons"] == ["Il file non è un .xlsx leggibile."]
    resp = import_env.post(DRY, make_my_finance_xlsx(spese=[spesa(1, 10.0)]), name="export.csv")
    assert resp.status_code == 200 and resp.json()["ok"] is False


def test_un_mese_e_piu_mesi(import_env, make_my_finance_xlsx):
    one = import_env.post(DRY, make_my_finance_xlsx(spese=[spesa(1, 10.0)])).json()
    assert one["month"] == "2026-03" and one["months"] == ["2026-03"] and one["warnings"] == []
    two = import_env.post(DRY, make_my_finance_xlsx(spese=[spesa(1, 10.0), spesa(1, 10.0, month=4)])).json()
    assert two["ok"] and two["month"] is None and two["months"] == ["2026-03", "2026-04"]
    assert len(two["warnings"]) == 1 and "2026-04" in two["warnings"][0]


def test_nessun_path_ne_testo_d_eccezione_nella_risposta(import_env, make_my_finance_xlsx, monkeypatch):
    def parse_ko(_file):
        raise RuntimeError(r"C:\segreto\percorso\interno.xlsx")

    monkeypatch.setattr(imports_router, "parse_my_finance_xlsx", parse_ko)
    resp = import_env.post(DRY, make_my_finance_xlsx(spese=[spesa(1, 10.0)]), name="nome-file-prova.xlsx")
    text = json.dumps(resp.json())
    assert resp.status_code == 200 and resp.json()["ok"] is False
    assert "segreto" not in text and "nome-file-prova" not in text and "\\" not in text


def test_rotta_non_collide_con_le_pagine_spa():
    assert DRY not in SPA_ROUTES

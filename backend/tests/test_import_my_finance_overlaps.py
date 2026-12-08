"""Test (storico-anni-dashboard, ADR-0043 p.14-15): controllo SIMMETRICO dei possibili doppioni. Il dry-run
My Finance segnala, in sola lettura, le righe nuove con una transazione `master_sheet` della stessa chiave
(spese: giorno+importo, entrate: mese+importo); `POST /import/my-finance` le esclude di default.

File sintetici, dati e anni inventati.
"""
from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import event, func, select

from app import db as app_db
from app import maintenance
from app.ingestion.reconciliation import compute_hash_dedup
from app.models import Account, CategoryPending, ImportBatch, Transaction
from app.routers import imports as imports_router

DRY = "/import/my-finance/dry-run"
REAL = "/import/my-finance"
HIST_COMMIT = "/import/historical/commit"


def spesa(day, amount, category="CategoriaA", account="ContoTest", month=3):
    return (datetime(2091, month, day), category, account, amount)


def seed_master(env, date, type_, amount):
    with env.Session() as session:
        session.add(
            Transaction(
                date=date, amount=amount, currency="EUR", type=type_, category_raw="CategoriaStorico",
                account="ContoStorico", source="master_sheet",
                hash_dedup=compute_hash_dedup(date, amount, "CategoriaStorico", "ContoStorico", type_),
            )
        )
        session.commit()


def counts(env):
    with env.Session() as session:
        return {
            model.__tablename__: session.scalar(select(func.count()).select_from(model))
            for model in (Transaction, ImportBatch, CategoryPending, Account)
        }


def test_dry_run_segnala_spesa_stesso_giorno_e_entrata_stesso_mese(import_env, make_my_finance_xlsx):
    seed_master(import_env, datetime(2091, 3, 15), "expense", 10.0)
    seed_master(import_env, datetime(2091, 3, 31), "income", 1000.0)  # fine mese nel master sheet
    data = make_my_finance_xlsx(
        spese=[spesa(15, 10.0), spesa(16, 10.0)],  # il secondo: giorno diverso, non e' un doppione
        entrate=[(datetime(2091, 3, 27), "CategoriaStip", "ContoTest", 1000.0)],
    )
    body = import_env.post(DRY, data).json()
    assert body["ok"]
    assert body["rows"]["new"] == 3 and body["rows"]["overlaps"] == 2 and body["rows"]["would_import"] == 1
    assert body["overlap_totals"] == {"expense": 10.0, "income": 1000.0}
    assert body["new_totals"] == {"expense": 10.0, "income": 0.0}  # solo la riga che l'import scrive
    flags = {(r["date"], r["type"]): r["overlap"] for r in body["selectable_rows"]}
    assert flags == {("2091-03-15", "expense"): True, ("2091-03-16", "expense"): False, ("2091-03-27", "income"): True}


def test_unmapped_categories_contano_solo_le_righe_che_si_importano(import_env, make_my_finance_xlsx):
    seed_master(import_env, datetime(2091, 3, 15), "expense", 10.0)
    data = make_my_finance_xlsx(spese=[spesa(15, 10.0, "SoloDoppione"), spesa(16, 20.0, "SoloNuova")])
    assert import_env.post(DRY, data).json()["unmapped_categories_count"] == 1


def test_dry_run_in_sola_lettura_dagli_statement(import_env, make_my_finance_xlsx, monkeypatch):
    seed_master(import_env, datetime(2091, 3, 15), "expense", 10.0)

    def boom(*_a, **_k):
        raise AssertionError("il dry-run non deve scrivere")

    monkeypatch.setattr(maintenance, "writer", boom)
    monkeypatch.setattr(maintenance, "refresh_replica_best_effort", boom)
    monkeypatch.setattr(app_db, "refresh_read_only_replica", boom)
    for name in ("resolve_category", "get_or_create_account"):
        monkeypatch.setattr(imports_router, name, boom)
    before = counts(import_env)
    statements: list[str] = []
    event.listen(import_env.engine, "before_cursor_execute", lambda *a: statements.append(a[2]))

    body = import_env.post(DRY, make_my_finance_xlsx(spese=[spesa(15, 10.0, "CategoriaNuova", "ContoNuovo")])).json()

    assert body["ok"] and body["rows"]["overlaps"] == 1
    assert counts(import_env) == before and before["category_pending"] == 0
    assert statements and all(s.lstrip().upper().startswith(("SELECT", "PRAGMA")) for s in statements), statements


def test_import_esclude_i_doppioni_di_default(import_env, make_my_finance_xlsx):
    seed_master(import_env, datetime(2091, 3, 15), "expense", 10.0)
    data = make_my_finance_xlsx(spese=[spesa(15, 10.0), spesa(16, 20.0)])
    dry = import_env.post(DRY, data).json()
    body = import_env.post(REAL, data).json()
    assert body["imported"] == 1 and body["master_sheet_overlaps_excluded"] == 1 and body["ignored_ids"] == 0
    assert body["imported"] == dry["rows"]["would_import"] == dry["rows"]["new"] - dry["rows"]["overlaps"]
    with import_env.Session() as session:
        assert session.get(ImportBatch, body["import_batch_id"]).row_count == 1
        mine = session.scalars(select(Transaction).where(Transaction.source == "my_finance")).all()
        assert [t.amount for t in mine] == [20.0]


def test_riga_gia_presente_per_hash_non_e_anche_un_doppione(import_env, make_my_finance_xlsx):
    data = make_my_finance_xlsx(spese=[spesa(15, 10.0)])
    assert import_env.post(REAL, data).json()["imported"] == 1
    seed_master(import_env, datetime(2091, 3, 15), "expense", 10.0)
    rows = import_env.post(DRY, data).json()["rows"]
    assert (rows["duplicates"], rows["new"], rows["overlaps"]) == (1, 0, 0)


def test_molteplicita_una_transazione_copre_una_riga(import_env, make_my_finance_xlsx):
    seed_master(import_env, datetime(2091, 3, 15), "expense", 10.0)
    data = make_my_finance_xlsx(spese=[spesa(15, 10.0, "CategoriaA"), spesa(15, 10.0, "CategoriaB")])
    rows = import_env.post(DRY, data).json()["rows"]
    assert (rows["new"], rows["overlaps"], rows["would_import"]) == (2, 1, 1)


@pytest.mark.parametrize("first", ["my_finance", "storico"])
def test_doppioni_trovati_in_entrambi_gli_ordini(import_env, make_my_finance_xlsx, fake_master_workbook, monkeypatch, first):
    """Stesse transazioni, stesso mese, i due ordini di import: la seconda fonte segnala i doppioni."""
    mf_data = make_my_finance_xlsx(
        spese=[spesa(15, 10.0, "CategoriaMF", "ContoMF")],
        entrate=[(datetime(2091, 3, 27), "CategoriaStipMF", "ContoMF", 1000.0)],
    )

    def hrow(date, amount, type_):
        return {
            "date": date, "amount": amount, "currency": "EUR", "type": type_,
            "category_raw": "CategoriaStorico", "account_raw": "ContoStorico", "comment": None,
        }

    master_rows = [hrow(datetime(2091, 3, 15), 10.0, "expense"), hrow(datetime(2091, 3, 31), 1000.0, "income")]
    monkeypatch.setattr(
        imports_router, "parse_master_sheet_xlsx",
        lambda _f, **_k: {"rows": list(master_rows), "skipped": [], "monthly_reference": []},
    )
    # Il file finto viene letto con lo `sheet_year` 2026, ma le date sono quelle delle righe (2091): irrilevante.
    if first == "my_finance":
        assert import_env.post(REAL, mf_data).json()["imported"] == 2
        dry = import_env.post("/import/historical/dry-run", b"x").json()
        assert dry["my_finance_overlaps"] == 2 and dry["would_import"] == 0
    else:
        assert import_env.post(HIST_COMMIT, b"x").json()["imported"] == 2
        dry = import_env.post(DRY, mf_data).json()
        assert dry["rows"]["overlaps"] == 2 and dry["rows"]["would_import"] == 0
        assert import_env.post(REAL, mf_data).json()["imported"] == 0

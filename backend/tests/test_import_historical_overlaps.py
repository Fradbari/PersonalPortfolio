"""Test (storico-anni-dashboard, ADR-0043, D2 chiusa): il dry-run storico legge il DB vivo in sola lettura
(nuove / gia' presenti per hash), segnala i possibili doppioni da My Finance (stessa data, tipo e importo, fuori
dall'hash) e il commit li esclude di default, con la stessa classificazione del dry-run.

Il parser master sheet e' sostituito (formato coperto da `test_master_sheet_parser.py`): qui conta la
classificazione. Dati inventati.
"""
from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import event, func, select

from app import db as app_db
from app import maintenance
from app.ingestion.reconciliation import compute_hash_dedup
from app.models import Account, Category, CategoryMap, CategoryPending, ImportBatch, Transaction
from app.routers import imports as imports_router

DRY = "/import/historical/dry-run"
COMMIT = "/import/historical/commit"
COMMIT_ALL = COMMIT + "?include_my_finance_overlaps=true"
OLD_DRY_KEYS = {
    "ok", "reasons", "period", "totals", "new_totals", "would_import", "skipped_duplicates",
    "skipped_rows", "pending_categories", "monthly_quadrature", "sheets", "ignored_sheets",
}
OLD_COMMIT_KEYS = {
    "import_batch_id", "imported", "skipped_duplicates", "skipped_rows", "pending_categories",
    "monthly_quadrature", "sheets", "ignored_sheets",
}
NEW_DRY_KEYS = {"new_rows", "my_finance_overlaps", "overlap_totals"}


def row(day, amount, type_="expense", month=1, category="CategoriaA", account="ContoTest"):
    return {
        "date": datetime(2026, month, day), "amount": amount, "currency": "EUR", "type": type_,
        "category_raw": category, "account_raw": account, "comment": None,
    }


def fake_parser(monkeypatch, rows):
    monkeypatch.setattr(
        imports_router,
        "parse_master_sheet_xlsx",
        lambda _f, **_k: {"rows": list(rows), "skipped": [], "monthly_reference": []},
    )


def seed(env, *items, source="my_finance"):
    """Transazioni gia' nel DB: `(giorno, tipo, importo, conto, categoria)`, gennaio 2026, hash coerente."""
    with env.Session() as session:
        for day, type_, amount, account, category in items:
            date = datetime(2026, 1, day)
            session.add(
                Transaction(
                    date=date, amount=amount, currency="EUR", type=type_, category_raw=category, account=account,
                    source=source, hash_dedup=compute_hash_dedup(date, amount, category, account, type_),
                )
            )
        session.commit()


def counts(env) -> dict[str, int]:
    with env.Session() as session:
        return {
            model.__tablename__: session.scalar(select(func.count()).select_from(model))
            for model in (Transaction, ImportBatch, Category, CategoryMap, CategoryPending, Account)
        }


# Un doppione: stesso giorno 2, stesso tipo e importo di `row(2, 10.0)`, ma conto e categoria diversi.
OVERLAP_SEED = (2, "expense", 10.0, "ContoAltro", "CategoriaAltra")


def test_dry_run_non_scrive_nemmeno_un_statement(import_env, fake_master_workbook, monkeypatch):
    seed(import_env, OVERLAP_SEED)
    fake_parser(monkeypatch, [row(2, 10.0), row(5, 20.0, "income", category="CategoriaNonMappata")])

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

    body = import_env.post(DRY, b"x").json()

    assert body["ok"] and body["new_rows"] == 2 and body["my_finance_overlaps"] == 1
    assert counts(import_env) == before and before["category_pending"] == 0
    assert statements and all(s.lstrip().upper().startswith(("SELECT", "PRAGMA")) for s in statements), statements


def test_nuove_e_gia_presenti_su_db_seminato(import_env, fake_master_workbook, monkeypatch):
    first = [row(2, 10.0), row(3, 20.0), row(4, 30.0, "income")]
    fake_parser(monkeypatch, first)
    assert import_env.post(COMMIT, b"x").json()["imported"] == 3  # il seme: un primo commit storico

    again = import_env.post(DRY, b"x").json()  # stesso file: tutto gia' presente
    assert (again["new_rows"], again["would_import"], again["skipped_duplicates"]) == (0, 0, 3)
    assert again["my_finance_overlaps"] == 0 and again["pending_categories"] == []

    fake_parser(monkeypatch, [*first, row(9, 99.0), row(9, 99.0)])  # una riga nuova + una sua doppia nel file
    body = import_env.post(DRY, b"x").json()
    assert (body["new_rows"], body["would_import"], body["skipped_duplicates"]) == (1, 1, 4)
    assert body["new_totals"] == {"expense": 99.0, "income": 0.0}
    assert body["totals"] == {"expense": 228.0, "income": 30.0}  # tutte le righe valide del file
    assert body["pending_categories"] == ["CategoriaA"]
    assert [(s["rows"], s["new_rows"], s["skipped_duplicates"], s["would_import"]) for s in body["sheets"]] == [(5, 1, 4, 1)]


def test_possibili_doppioni_da_my_finance(import_env, fake_master_workbook, monkeypatch):
    seed(
        import_env,
        OVERLAP_SEED,
        (3, "expense", 20.0, "ContoAltro", "CategoriaAltra"),  # il file ha 20.0 ma "income": tipo diverso
        (4, "expense", 30.01, "ContoAltro", "CategoriaAltra"),  # importo diverso
        (7, "expense", 40.0, "ContoAltro", "CategoriaAltra"),  # data diversa
    )
    seed(import_env, (8, "expense", 50.0, "ContoAltro", "CategoriaAltra"), source="manual")  # fonte diversa
    fake_parser(
        monkeypatch,
        [row(2, 10.0), row(3, 20.0, "income"), row(4, 30.0), row(6, 40.0), row(8, 50.0)],
    )
    body = import_env.post(DRY, b"x").json()
    assert body["new_rows"] == 5 and body["my_finance_overlaps"] == 1 and body["would_import"] == 4
    assert body["overlap_totals"] == {"expense": 10.0, "income": 0.0}
    assert body["new_totals"] == {"expense": 120.0, "income": 20.0}  # nuove meno il doppione
    assert [(s["my_finance_overlaps"], s["would_import"]) for s in body["sheets"]] == [(1, 4)]


def test_riga_gia_presente_per_hash_non_e_anche_un_doppione(import_env, fake_master_workbook, monkeypatch):
    seed(import_env, (2, "expense", 10.0, "ContoTest", "CategoriaA"))  # stesso hash della riga del file
    fake_parser(monkeypatch, [row(2, 10.0)])
    body = import_env.post(DRY, b"x").json()
    assert (body["skipped_duplicates"], body["new_rows"], body["my_finance_overlaps"]) == (1, 0, 0)


def test_molteplicita_una_transazione_my_finance_copre_una_riga(import_env, fake_master_workbook, monkeypatch):
    seed(import_env, OVERLAP_SEED)
    fake_parser(monkeypatch, [row(2, 10.0), row(2, 10.0, category="CategoriaB")])  # stessa chiave, hash diversi
    body = import_env.post(DRY, b"x").json()
    assert body["new_rows"] == 2 and body["my_finance_overlaps"] == 1 and body["would_import"] == 1


def test_commit_esclude_i_doppioni_di_default_e_li_include_con_l_opzione(import_env, fake_master_workbook, monkeypatch):
    seed(import_env, OVERLAP_SEED)
    fake_parser(monkeypatch, [row(2, 10.0), row(5, 20.0)])

    body = import_env.post(COMMIT, b"x").json()
    assert (body["imported"], body["skipped_duplicates"], body["my_finance_overlaps_excluded"]) == (1, 0, 1)
    assert body["sheets"] == [
        {"name": "2026", "imported": 1, "skipped_duplicates": 0, "my_finance_overlaps_excluded": 1}
    ]
    with import_env.Session() as session:
        batch = session.get(ImportBatch, body["import_batch_id"])
        assert batch.row_count == 1  # righe realmente scritte, senza l'esclusa
        mine = session.scalars(select(Transaction).where(Transaction.source == "master_sheet")).all()
        assert [t.amount for t in mine] == [20.0]

    body = import_env.post(COMMIT_ALL, b"x").json()  # "Importa comunque anche questi": entra solo il doppione
    assert (body["imported"], body["skipped_duplicates"], body["my_finance_overlaps_excluded"]) == (1, 1, 0)
    assert body["sheets"][0]["my_finance_overlaps_excluded"] == 0
    with import_env.Session() as session:
        assert session.get(ImportBatch, body["import_batch_id"]).row_count == 1
        assert session.scalar(select(func.count()).select_from(Transaction).where(Transaction.source == "master_sheet")) == 2


@pytest.mark.parametrize("include", [False, True], ids=["default", "importa-comunque"])
def test_dry_run_e_commit_non_divergono(import_env, fake_master_workbook, monkeypatch, include):
    seed(import_env, OVERLAP_SEED, (3, "income", 5.0, "ContoAltro", "CategoriaAltra"))
    fake_parser(monkeypatch, [row(2, 10.0), row(3, 5.0, "income"), row(4, 7.0), row(4, 7.0), row(6, 8.0)])
    dry = import_env.post(DRY, b"x").json()
    assert dry["new_rows"] == 4 and dry["my_finance_overlaps"] == 2 and dry["would_import"] == 2  # default
    assert dry["skipped_duplicates"] == 1 and dry["new_rows"] == dry["would_import"] + dry["my_finance_overlaps"]

    commit = import_env.post(COMMIT_ALL if include else COMMIT, b"x").json()
    assert commit["imported"] == (dry["new_rows"] if include else dry["would_import"])
    assert commit["skipped_duplicates"] == dry["skipped_duplicates"]
    assert commit["my_finance_overlaps_excluded"] == (0 if include else dry["my_finance_overlaps"])
    assert counts(import_env)["transactions"] == 2 + commit["imported"]


def test_contratto_additivo_campi_esistenti_invariati(import_env, fake_master_workbook, monkeypatch):
    fake_parser(monkeypatch, [row(2, 10.0), row(2, 10.0), row(5, 20.0)])
    dry = import_env.post(DRY, b"x").json()
    assert OLD_DRY_KEYS <= dry.keys() and NEW_DRY_KEYS <= dry.keys()
    assert dry["would_import"] == 2 and dry["skipped_duplicates"] == 1 and dry["new_totals"] == {"expense": 30.0, "income": 0.0}
    commit = import_env.post(COMMIT, b"x").json()
    assert OLD_COMMIT_KEYS <= commit.keys() and "my_finance_overlaps_excluded" in commit
    assert commit["imported"] == 2 and commit["skipped_duplicates"] == 1


def seed_at(env, date, type_, amount, source="my_finance", account="ContoAltro", category="CategoriaAltra"):
    with env.Session() as session:
        session.add(
            Transaction(
                date=date, amount=amount, currency="EUR", type=type_, category_raw=category, account=account,
                source=source, hash_dedup=compute_hash_dedup(date, amount, category, account, type_),
            )
        )
        session.commit()


def test_entrata_a_fine_mese_vs_giorno_10_my_finance_e_un_doppione(import_env, fake_master_workbook, monkeypatch):
    """ADR-0043 p.14: per le entrate conta (anno, mese, importo), non il giorno."""
    seed_at(import_env, datetime(2026, 1, 10), "income", 100.0)
    fake_parser(monkeypatch, [row(31, 100.0, "income")])
    body = import_env.post(DRY, b"x").json()
    assert (body["new_rows"], body["my_finance_overlaps"], body["would_import"]) == (1, 1, 0)
    assert body["overlap_totals"] == {"expense": 0.0, "income": 100.0}


def test_entrata_di_un_altro_mese_non_e_un_doppione(import_env, fake_master_workbook, monkeypatch):
    seed_at(import_env, datetime(2026, 2, 10), "income", 100.0)
    fake_parser(monkeypatch, [row(31, 100.0, "income")])  # gennaio
    body = import_env.post(DRY, b"x").json()
    assert (body["my_finance_overlaps"], body["would_import"]) == (0, 1)


def test_spesa_di_un_altro_giorno_dello_stesso_mese_non_e_un_doppione(import_env, fake_master_workbook, monkeypatch):
    seed_at(import_env, datetime(2026, 1, 10), "expense", 100.0)
    fake_parser(monkeypatch, [row(31, 100.0)])
    assert import_env.post(DRY, b"x").json()["my_finance_overlaps"] == 0


def test_molteplicita_sulle_entrate(import_env, fake_master_workbook, monkeypatch):
    seed_at(import_env, datetime(2026, 1, 10), "income", 100.0)
    fake_parser(monkeypatch, [row(31, 100.0, "income"), row(31, 100.0, "income", category="CategoriaB")])
    body = import_env.post(DRY, b"x").json()
    assert (body["new_rows"], body["my_finance_overlaps"], body["would_import"]) == (2, 1, 1)


def test_finestra_estesa_al_primo_del_mese(import_env, fake_master_workbook, monkeypatch):
    """My Finance al giorno 1, file con sole righe di fine mese: la SELECT parte dal 1 del mese."""
    seed_at(import_env, datetime(2026, 1, 1), "income", 100.0)
    seed_at(import_env, datetime(2026, 12, 31), "income", 7.0)  # dicembre: finestra fino al 1 gennaio dopo
    fake_parser(monkeypatch, [row(31, 100.0, "income"), row(31, 7.0, "income", month=12)])
    assert import_env.post(DRY, b"x").json()["my_finance_overlaps"] == 2


def test_hash_scritto_invariato_con_la_nuova_chiave(import_env, fake_master_workbook, monkeypatch):
    seed_at(import_env, datetime(2026, 1, 10), "income", 100.0)
    fake_parser(monkeypatch, [row(31, 100.0, "income"), row(5, 20.0)])
    assert import_env.post(COMMIT_ALL, b"x").json()["imported"] == 2
    with import_env.Session() as session:
        hashes = set(session.scalars(select(Transaction.hash_dedup).where(Transaction.source == "master_sheet")))
    assert hashes == {
        compute_hash_dedup(datetime(2026, 1, 31), 100.0, "CategoriaA", "ContoTest", "income"),
        compute_hash_dedup(datetime(2026, 1, 5), 20.0, "CategoriaA", "ContoTest", "expense"),
    }


def test_dry_run_ko_ha_anche_i_campi_nuovi(import_env, fake_master_workbook, monkeypatch):
    fake_parser(monkeypatch, [])
    body = import_env.post(DRY, b"x").json()
    assert body["ok"] is False and OLD_DRY_KEYS <= body.keys() and NEW_DRY_KEYS <= body.keys()
    assert (body["new_rows"], body["my_finance_overlaps"]) == (0, 0)

    def parse_ko(_f, **_k):
        raise RuntimeError("illeggibile")

    monkeypatch.setattr(imports_router, "parse_master_sheet_xlsx", parse_ko)  # file illeggibile: `ok: false` fisso
    ko = import_env.post(DRY, b"x").json()
    assert ko["ok"] is False and OLD_DRY_KEYS <= ko.keys() and NEW_DRY_KEYS <= ko.keys()
    assert ko["overlap_totals"] == {"expense": 0.0, "income": 0.0}

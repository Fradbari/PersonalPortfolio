"""Test T1 (storico-anni-dashboard, ADR-0043): l'import storico legge tutti i fogli-anno `>= import_min_year`.

Parser VERI su master sheet multi-foglio costruiti da codice (openpyxl in memoria). Anni (2090-2093), importi e
categorie inventati. Il minimo si fissa per test con `get_effective`.
"""
from __future__ import annotations

import io
import json
from datetime import datetime

import pytest
from openpyxl import Workbook

from app.ingestion.master_sheet_parser import COL_COMMENT, COL_DATE, COL_SPESE
from app.models import ImportBatch, Transaction
from app.routers import imports as imports_router

DRY = "/import/historical/dry-run"
COMMIT = "/import/historical/commit"
CATEGORY = "CategoriaFittizia"


def spesa(year: int, month: int, day: int, amount: float):
    return [datetime(year, month, day), amount, None, None]


def build(sheets: dict[str, list[list] | None]) -> bytes:
    """Un foglio per voce: lista di righe (header master sheet aggiunto qui), `None` = foglio dal formato rotto."""
    workbook = Workbook()
    workbook.remove(workbook.active)
    for name, rows in sheets.items():
        sheet = workbook.create_sheet(name)
        if rows is None:
            sheet.append(["colonna", "qualsiasi"])  # niente `Data:`: il parser solleva
            continue
        sheet.append([COL_DATE, CATEGORY, COL_COMMENT, COL_SPESE])
        for row in rows:
            sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


@pytest.fixture
def storico(import_env, monkeypatch):
    def set_min(year: int):
        monkeypatch.setattr(imports_router, "get_effective", lambda key, session=None: (year, "env"))

    set_min(2091)
    return import_env


def test_solo_foglio_sopra_il_minimo_e_ok(storico):
    """Riproduzione del bug: con il minimo 2091 un file col solo foglio 2092 era rifiutato."""
    body = storico.post(DRY, build({"2092": [spesa(2092, 1, 5, 10.0)]})).json()
    assert body["ok"] is True and body["would_import"] == 1
    assert [s["name"] for s in body["sheets"]] == ["2092"] and body["ignored_sheets"] == []


def test_fogli_sotto_il_minimo_elencati_e_non_anno_ignorati(storico):
    data = build(
        {
            "2090": [spesa(2090, 1, 5, 1.0)],
            "2091": [spesa(2091, 1, 5, 2.0), ["Totale %", None, None, 2.0]],
            "2092": [spesa(2092, 1, 5, 3.0), ["Entrate", 5.0, None, None]],  # Entrate senza categoria: riga saltata
            "Note": [spesa(2091, 1, 6, 9.0)],
        }
    )
    body = storico.post(DRY, data).json()
    assert [s["name"] for s in body["sheets"]] == ["2091", "2092"]
    assert body["ignored_sheets"] == [{"name": "2090", "reason": "anno precedente al minimo"}]
    assert "Note" not in json.dumps(body["sheets"] + body["ignored_sheets"])  # strumenti di compilazione: silenzio
    assert body["totals"]["expense"] == 5.0  # il foglio sotto il minimo e `Note` non entrano
    assert {r["sheet"] for r in body["skipped_rows"]} == {"2091", "2092"}


def test_nessun_foglio_valido_dry_run_ko_e_commit_400(storico):
    data = build({"2090": [spesa(2090, 1, 5, 1.0)], "Note": []})
    body = storico.post(DRY, data).json()
    assert body["ok"] is False and body["sheets"] == [] and body["would_import"] == 0
    assert body["reasons"] == ["Nessun foglio con nome anno uguale o successivo a «2091». Fogli trovati: 2090, Note."]
    assert body["ignored_sheets"] == [{"name": "2090", "reason": "anno precedente al minimo"}]

    resp = storico.post(COMMIT, data)
    assert resp.status_code == 400 and resp.json()["detail"] == body["reasons"][0]
    with storico.Session() as session:
        assert session.query(ImportBatch).count() == 0


def test_file_non_xlsx_frase_fissa(storico):
    body = storico.post(DRY, b"non-un-xlsx").json()
    assert body["ok"] is False and body["reasons"] == [imports_router.UNREADABLE_FILE] and body["sheets"] == []
    assert storico.post(COMMIT, b"non-un-xlsx").status_code == 400


def test_foglio_rotto_fra_due_validi_non_blocca_gli_altri(storico):
    data = build({"2091": [spesa(2091, 1, 5, 1.0)], "2092": None, "2093": [spesa(2093, 1, 5, 2.0)]})
    for path in (DRY, COMMIT):
        body = storico.post(path, data).json()
        assert [s["name"] for s in body["sheets"]] == ["2091", "2093"]
        assert body["ignored_sheets"] == [{"name": "2092", "reason": "formato non riconosciuto"}]
        assert "is not in list" not in json.dumps(body)  # nessun testo d'eccezione nella risposta


def test_due_fogli_con_lo_stesso_anno_dopo_strip_il_secondo_e_ignorato(storico):
    """Review T1 (I1): "2092" e "2092 " darebbero due voci identiche in `sheets` e somme per foglio doppie."""
    data = build({"2092": [spesa(2092, 1, 5, 10.0)], "2092 ": [spesa(2092, 1, 6, 20.0)]})
    body = storico.post(DRY, data).json()
    assert [s["name"] for s in body["sheets"]] == ["2092"] and body["totals"]["expense"] == 10.0
    assert body["ignored_sheets"] == [{"name": "2092", "reason": "anno duplicato"}]


def test_marcatore_di_mese_usa_l_anno_del_proprio_foglio(storico):
    data = build(
        {"2091": [["Luglio", None, None, None], ["Entrate", 100.0, "Stipendio", None]],
         "2093": [["Luglio", None, None, None], ["Entrate", 200.0, "Stipendio", None]]}
    )
    body = storico.post(DRY, data).json()
    assert body["period"] == {"from": "2091-07-31", "to": "2093-07-31"}
    assert [s["totals"]["income"] for s in body["sheets"]] == [100.0, 200.0]


def test_dedup_tra_fogli_e_somme_per_foglio_uguali_al_totale(storico):
    data = build(
        {
            "2091": [spesa(2091, 12, 31, 10.0), spesa(2091, 12, 30, 4.5), ["Entrate", 50.0, "Stipendio", None]],
            "2092": [spesa(2091, 12, 31, 10.0), spesa(2092, 1, 2, 7.5)],  # la prima e' un doppione del foglio 2091
        }
    )
    body = storico.post(DRY, data).json()
    assert body["skipped_duplicates"] == 1 and body["would_import"] == 4
    first, second = body["sheets"]
    assert (first["rows"], first["would_import"]) == (3, 3) and (second["rows"], second["would_import"]) == (2, 1)
    for key in ("totals", "new_totals"):
        for kind in ("expense", "income"):
            assert round(sum(s[key][kind] for s in body["sheets"]), 2) == body[key][kind]
    assert sum(s["rows"] for s in body["sheets"]) == body["would_import"] + body["skipped_duplicates"]


def test_quadratura_con_mesi_di_due_anni(storico):
    data = build(
        {
            "2091": [spesa(2091, 3, 10, 50.0), ["Totale %", None, None, 50.0]],
            "2092": [spesa(2092, 3, 10, 70.0), ["Totale %", None, None, 60.0]],
        }
    )
    quadrature = storico.post(DRY, data).json()["monthly_quadrature"]
    assert [(q["year"], q["month"], q["imported_expense_sum"], q["diff"]) for q in quadrature] == [
        (2091, 3, 50.0, 0.0),
        (2092, 3, 70.0, 10.0),
    ]


def test_commit_un_solo_batch_e_secondo_commit_tutti_duplicati(storico):
    data = build({"2091": [spesa(2091, 1, 5, 1.0), spesa(2091, 1, 6, 2.0)], "2092": [spesa(2092, 1, 5, 3.0)]})
    body = storico.post(COMMIT, data).json()
    assert body["imported"] == 3 and body["skipped_duplicates"] == 0
    assert [{k: s[k] for k in ("name", "imported", "skipped_duplicates")} for s in body["sheets"]] == [
        {"name": "2091", "imported": 2, "skipped_duplicates": 0},
        {"name": "2092", "imported": 1, "skipped_duplicates": 0},
    ]  # `my_finance_overlaps_excluded` e' additivo (ADR-0043): coperto in test_import_historical_overlaps.py
    with storico.Session() as session:
        assert session.query(ImportBatch).count() == 1  # un solo batch per file
        assert {t.date.year for t in session.query(Transaction)} == {2091, 2092}
        assert {t.import_batch_id for t in session.query(Transaction)} == {body["import_batch_id"]}

    again = storico.post(COMMIT, data).json()
    assert again["imported"] == 0 and again["skipped_duplicates"] == 3
    assert [s["skipped_duplicates"] for s in again["sheets"]] == [2, 1]

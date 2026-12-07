"""Test T3 (ux-import-dashboard): campi additivi del dry-run storico e parse KO = 200 `ok: false`.

Il parser master sheet e' sostituito (il suo formato e' coperto da `test_master_sheet_parser.py`): qui conta
la forma della risposta. Dati inventati.
"""
from __future__ import annotations

import json
from datetime import datetime

from app.routers import imports as imports_router

DRY = "/import/historical/dry-run"
EXISTING_KEYS = {"would_import", "skipped_duplicates", "skipped_rows", "pending_categories", "monthly_quadrature"}


def row(day: int, amount: float, type_="expense", month=1):
    return {
        "date": datetime(2026, month, day), "amount": amount, "currency": "EUR", "type": type_,
        "category_raw": "CategoriaA", "account_raw": "ContoTest", "comment": None,
    }


def fake_parser(monkeypatch, rows):
    monkeypatch.setattr(
        imports_router,
        "parse_master_sheet_xlsx",
        lambda _f, **_k: {"rows": list(rows), "skipped": [], "monthly_reference": []},
    )


def test_campi_additivi_e_campi_esistenti_invariati(import_env, fake_master_workbook, monkeypatch):
    rows = [row(2, 10.0), row(2, 10.0), row(5, 20.0, month=3), row(9, 100.0, "income", month=2)]
    fake_parser(monkeypatch, rows)
    resp = import_env.post(DRY, b"x")
    assert resp.status_code == 200
    body = resp.json()
    assert EXISTING_KEYS <= body.keys()
    assert body["would_import"] == 3 and body["skipped_duplicates"] == 1  # duplicato interno al file
    assert body["ok"] is True and body["reasons"] == []
    assert body["period"] == {"from": "2026-01-02", "to": "2026-03-05"}
    assert body["totals"] == {"expense": 40.0, "income": 100.0}  # tutte le righe valide, duplicato interno incluso
    assert body["new_totals"] == {"expense": 30.0, "income": 100.0}  # solo quelle che il commit aggiungerebbe


def test_parse_ko_e_200_con_motivo_senza_testo_d_eccezione(import_env, fake_master_workbook, monkeypatch):
    def parse_ko(_f, **_k):
        raise RuntimeError(r"C:\segreto\percorso.xlsx")

    monkeypatch.setattr(imports_router, "parse_master_sheet_xlsx", parse_ko)
    resp = import_env.post(DRY, b"x")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False and body["period"] is None and "2026" in body["reasons"][0]
    assert EXISTING_KEYS <= body.keys() and body["would_import"] == 0
    assert body["new_totals"] == {"expense": 0.0, "income": 0.0}
    assert "segreto" not in json.dumps(body)


def test_zero_righe_e_ko(import_env, fake_master_workbook, monkeypatch):
    fake_parser(monkeypatch, [])
    body = import_env.post(DRY, b"x").json()
    assert body["ok"] is False and body["reasons"] == ["Nessuna riga valida nel file."] and body["period"] is None


def test_estensione_sbagliata_resta_400(import_env):
    assert import_env.post(DRY, b"x", name="export.csv").status_code == 400

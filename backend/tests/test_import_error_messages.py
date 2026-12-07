"""Test T8 (ux-import-dashboard, M6): parse fallito dopo la validazione = frase fissa, mai testo d'eccezione o path.

La UI mostra `detail` in chiaro: con `{exc}` un path o un frammento interno arriverebbe a video. Dati inventati.
"""
from __future__ import annotations

import json
from datetime import datetime

from app.models import ImportBatch
from app.routers import imports as imports_router

SECRET = r"C:\segreto\percorso.xlsx"


def _boom(*_a, **_k):
    raise RuntimeError(SECRET)


def test_import_my_finance_parse_ko_frase_fissa(import_env, make_my_finance_xlsx, monkeypatch):
    monkeypatch.setattr(imports_router, "parse_my_finance_xlsx", _boom)
    data = make_my_finance_xlsx(spese=[(datetime(2026, 1, 10, 12), "CategoriaA", "ContoTest", 10.0)])
    resp = import_env.post("/import/my-finance", data)
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Impossibile leggere il file: formato non riconosciuto."
    assert "segreto" not in json.dumps(resp.json())


def test_dry_run_my_finance_parse_ko_frase_fissa(import_env, make_my_finance_xlsx, monkeypatch):
    monkeypatch.setattr(imports_router, "parse_my_finance_xlsx", _boom)
    data = make_my_finance_xlsx(spese=[(datetime(2026, 1, 10, 12), "CategoriaA", "ContoTest", 10.0)])
    resp = import_env.post("/import/my-finance/dry-run", data)
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert body["reasons"] == ["Impossibile leggere il file: formato non riconosciuto."]
    assert "segreto" not in json.dumps(body)


def test_dry_run_storico_parse_ko_frase_fissa(import_env, monkeypatch):
    monkeypatch.setattr(imports_router, "parse_master_sheet_xlsx", _boom)
    resp = import_env.post("/import/historical/dry-run", b"x")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert body["reasons"][0].startswith("Impossibile leggere il file: atteso il master sheet")
    assert "segreto" not in json.dumps(body)


def test_commit_storico_parse_ko_frase_fissa_e_nessuna_scrittura(import_env, monkeypatch):
    monkeypatch.setattr(imports_router, "parse_master_sheet_xlsx", _boom)
    resp = import_env.post("/import/historical/commit", b"x")
    assert resp.status_code == 400
    assert resp.json()["detail"].startswith("Impossibile leggere il file: atteso il master sheet")
    assert "segreto" not in json.dumps(resp.json())
    with import_env.Session() as session:
        assert session.query(ImportBatch).count() == 0

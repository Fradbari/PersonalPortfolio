"""Bug CP2: gli export reali di My Finance dichiarano `<dimension ref="A1"/>` nei fogli.

In `read_only=True` openpyxl si fida di quel tag e `iter_rows` restituisce solo la colonna A: la validazione
dava «colonne mancanti» su un file corretto. Fixture sintetica (dati inventati) riscritta con zipfile.
"""
from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime

from app.ingestion.my_finance_parser import parse_my_finance_xlsx, validate_my_finance_xlsx

SPESE = [(datetime(2026, 9, 10, 12), "CategoriaA", "ContoTest", 40.0), (datetime(2026, 9, 11, 12), "CategoriaB", "ContoTest", 5.5)]
ENTRATE = [(datetime(2026, 9, 15, 12), "CategoriaC", "ContoTest", 1000.0)]


def _dimension_a1(data: bytes, extra_sheet: bool = False) -> bytes:
    """Stessi byte, ma ogni foglio dichiara `<dimension ref="A1"/>`; con `extra_sheet` aggiunge un foglio «Bonifici»."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            body = src.read(item.filename)
            if item.filename.startswith("xl/worksheets/sheet"):
                body = re.sub(rb'<dimension ref="[^"]*"\s*/>', b'<dimension ref="A1"/>', body)
                assert b'<dimension ref="A1"/>' in body
            dst.writestr(item, body)
    return out.getvalue()


def _with_bonifici(make) -> bytes:
    """Export con un terzo foglio «Bonifici», come quelli reali (ignorato dal parser, ADR-0007)."""
    from openpyxl import Workbook, load_workbook

    wb = load_workbook(io.BytesIO(make(spese=SPESE, entrate=ENTRATE)))
    sheet: Workbook = wb.create_sheet("Bonifici")
    sheet.append(["Periodo di prova"])
    sheet.append(["Data e ora", "Da", "A", "Importo"])
    sheet.append([datetime(2026, 9, 12, 12), "ContoTest", "ContoAltro", 10.0])
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def test_validate_dimension_a1_nessun_motivo(make_my_finance_xlsx):
    data = _dimension_a1(make_my_finance_xlsx(spese=SPESE, entrate=ENTRATE))
    assert validate_my_finance_xlsx(io.BytesIO(data)) == []


def test_validate_dimension_a1_con_foglio_bonifici(make_my_finance_xlsx):
    data = _dimension_a1(_with_bonifici(make_my_finance_xlsx))
    assert validate_my_finance_xlsx(io.BytesIO(data)) == []


def test_colonne_davvero_mancanti_restano_ko_con_dimension_a1(make_my_finance_xlsx):
    header = ("Data e ora", "Conto", "Importo in valuta predefinita", "Valuta predefinita")  # manca «Categoria»
    data = _dimension_a1(make_my_finance_xlsx(spese=SPESE, entrate=ENTRATE, header=header))
    assert any("Categoria" in r for r in validate_my_finance_xlsx(io.BytesIO(data)))


def test_dry_run_dimension_a1_ok_con_righe_attese(import_env, make_my_finance_xlsx):
    data = _dimension_a1(_with_bonifici(make_my_finance_xlsx))
    body = import_env.post("/import/my-finance/dry-run", data).json()
    assert body["ok"] is True, body
    assert body["rows"]["valid"] == 3 and body["rows"]["new"] == 3
    assert body["new_totals"] == {"expense": 45.5, "income": 1000.0}


def test_parser_e_import_reale_dimension_a1(import_env, make_my_finance_xlsx):
    data = _dimension_a1(_with_bonifici(make_my_finance_xlsx))
    rows, invalid = parse_my_finance_xlsx(io.BytesIO(data))
    assert len(rows) == 3 and invalid == 0
    resp = import_env.post("/import/my-finance", data)
    assert resp.status_code == 200, resp.text
    from app.models import Transaction

    with import_env.Session() as session:
        assert session.query(Transaction).count() == 3

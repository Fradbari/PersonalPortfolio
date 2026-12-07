"""Test T1 (ux-import-dashboard): `validate_my_finance_xlsx` e il suo uso in `POST /import/my-finance`.

File sintetici generati da codice (fixture `make_my_finance_xlsx`, conftest): dati inventati, nessun .xlsx nel repo.
"""
from __future__ import annotations

import io
import zipfile
from datetime import datetime

from openpyxl import Workbook
from sqlalchemy import func, select

from app.ingestion.my_finance_parser import validate_my_finance_xlsx
from app.models import Transaction

SPESA = (datetime(2026, 3, 5), "CategoriaA", "ContoTest", 12.5)
ENTRATA = (datetime(2026, 3, 6), "CategoriaB", "ContoTest", 100.0)
HEADER_SENZA_CONTO = ["Data e ora", "Categoria", "Importo in valuta predefinita"]


def test_file_valido_nessun_motivo_e_file_riavvolto(make_my_finance_xlsx):
    buffer = io.BytesIO(make_my_finance_xlsx(spese=[SPESA], entrate=[ENTRATA]))
    assert validate_my_finance_xlsx(buffer) == []
    assert buffer.tell() == 0  # pronto per il parser


def test_foglio_mancante(make_my_finance_xlsx):
    buffer = io.BytesIO(make_my_finance_xlsx(spese=[SPESA], sheets=("Spese",)))
    assert validate_my_finance_xlsx(buffer) == ["Foglio «Entrate» mancante."]


def test_colonna_mancante_in_ogni_foglio(make_my_finance_xlsx):
    buffer = io.BytesIO(make_my_finance_xlsx(spese=[SPESA], header=HEADER_SENZA_CONTO))
    reasons = validate_my_finance_xlsx(buffer)
    assert len(reasons) == 2
    assert all("Conto" in r and "riga 2" in r for r in reasons)


def test_file_non_xlsx_e_file_vuoto():
    assert validate_my_finance_xlsx(io.BytesIO(b"non-e-uno-zip")) == ["Il file non è un .xlsx leggibile."]
    assert validate_my_finance_xlsx(io.BytesIO(b"")) == ["Il file non è un .xlsx leggibile."]


def test_foglio_corrotto_e_chartsheet_sono_motivi_non_eccezioni(make_my_finance_xlsx):
    """In read-only i fogli si leggono solo alla riga 2: un errore li' deve diventare un motivo (review I1)."""
    data = make_my_finance_xlsx(spese=[SPESA], entrate=[ENTRATA])
    broken = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(broken, "w") as dst:
        for item in src.infolist():
            body = src.read(item.filename)
            if item.filename.startswith("xl/worksheets/sheet"):
                body = body[: len(body) // 2]  # XML troncato: l'errore esce solo scorrendo le righe
            dst.writestr(item, body)
    assert validate_my_finance_xlsx(io.BytesIO(broken.getvalue())) == ["Il file non è un .xlsx leggibile."]

    workbook = Workbook()
    workbook.remove(workbook.active)
    workbook.create_chartsheet("Spese")
    workbook.create_sheet("Entrate")
    chart = io.BytesIO()
    workbook.save(chart)
    assert validate_my_finance_xlsx(io.BytesIO(chart.getvalue())) == ["Il file non è un .xlsx leggibile."]


def test_import_reale_400_con_motivo_chiaro_e_nessuna_scrittura(import_env, make_my_finance_xlsx):
    data = make_my_finance_xlsx(spese=[SPESA], sheets=("Spese",))
    resp = import_env.post("/import/my-finance", data)
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Foglio «Entrate» mancante."
    with import_env.Session() as session:
        assert session.scalar(select(func.count()).select_from(Transaction)) == 0


def test_import_reale_400_su_file_non_xlsx_senza_path(import_env):
    resp = import_env.post("/import/my-finance", b"non-e-uno-zip")
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Il file non è un .xlsx leggibile."


def test_import_reale_file_valido_con_parser_vero(import_env, make_my_finance_xlsx):
    data = make_my_finance_xlsx(spese=[SPESA], entrate=[ENTRATA])
    resp = import_env.post("/import/my-finance", data)
    assert resp.status_code == 200
    assert resp.json()["imported"] == 2

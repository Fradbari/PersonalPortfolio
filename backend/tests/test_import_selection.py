"""Test (storico-anni-dashboard, ADR-0043 p.16): selezione granulare nei DUE import (My Finance e storico).

Dry-run: `selectable_rows` (una voce per riga nuova, id = hash base). Commit: campo multipart facoltativo
`selected_ids` (stringa JSON, array di stringhe); il server riclassifica e scrive solo selezione ∩ righe nuove.
Parametrizzato sui due import con un adattatore minimo. Dati, conti e anni inventati.
"""
from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import event, func, select

from app.ingestion.reconciliation import compute_hash_dedup
from app.models import ImportBatch, Transaction
from app.routers import imports as imports_router

ACCOUNT = "ContoTest"
# (data, tipo, importo, categoria): marzo 2091 (3 righe, una entrata) e aprile 2091.
SPEC = [
    (datetime(2091, 3, 10), "expense", 10.0, "CategoriaA"),
    (datetime(2091, 3, 11), "expense", 20.0, "CategoriaB"),
    (datetime(2091, 3, 27), "income", 1000.0, "CategoriaS"),
    (datetime(2091, 4, 5), "expense", 30.0, "CategoriaA"),
]
INVALID = {"detail": "Selezione non valida."}
EMPTY = {"detail": "Nessuna transazione selezionata."}


def rid(item) -> str:
    date, type_, amount, category = item
    return compute_hash_dedup(date, amount, category, ACCOUNT, type_)


def ids_of(items) -> list[str]:
    return [rid(item) for item in items]


@pytest.fixture(params=["my_finance", "storico"])
def flavor(request, import_env, make_my_finance_xlsx, fake_master_workbook, monkeypatch):
    """Adattatore: `payload(spec)` -> byte da caricare, `dry`, `commit(form)`, `new(body)`, `ko()`."""
    env = import_env
    holder: list[dict] = []

    if request.param == "my_finance":

        def payload(spec):
            return make_my_finance_xlsx(
                spese=[(d, c, ACCOUNT, a) for d, t, a, c in spec if t == "expense"],
                entrate=[(d, c, ACCOUNT, a) for d, t, a, c in spec if t == "income"],
            )

        dry_path, commit_path, source, other = "/import/my-finance/dry-run", "/import/my-finance", "my_finance", "master_sheet"
        excluded_key = "master_sheet_overlaps_excluded"
        new = lambda body: body["rows"]["new"]  # noqa: E731
        ko = lambda: env.post(dry_path, b"non-e-uno-zip").json()  # noqa: E731
    else:
        monkeypatch.setattr(
            imports_router, "parse_master_sheet_xlsx",
            lambda _f, **_k: {"rows": list(holder), "skipped": [], "monthly_reference": []},
        )

        def payload(spec):
            holder[:] = [
                {
                    "date": d, "amount": a, "currency": "EUR", "type": t, "category_raw": c,
                    "account_raw": ACCOUNT, "comment": None,
                }
                for d, t, a, c in spec
            ]
            return b"x"

        dry_path, commit_path, source, other = "/import/historical/dry-run", "/import/historical/commit", "master_sheet", "my_finance"
        excluded_key = "my_finance_overlaps_excluded"
        new = lambda body: body["new_rows"]  # noqa: E731

        def ko():
            holder[:] = []
            return env.post(dry_path, b"x").json()

    def seed_other(date, type_, amount):
        with env.Session() as session:
            session.add(
                Transaction(
                    date=date, amount=amount, currency="EUR", type=type_, category_raw="CategoriaAltra",
                    account="ContoAltro", source=other,
                    hash_dedup=compute_hash_dedup(date, amount, "CategoriaAltra", "ContoAltro", type_),
                )
            )
            session.commit()

    def rows_in_db():
        with env.Session() as session:
            return list(session.scalars(select(Transaction).where(Transaction.source == source).order_by(Transaction.date)))

    def batches():
        with env.Session() as session:
            return session.scalar(select(func.count()).select_from(ImportBatch))

    return SimpleNamespace(
        env=env, payload=payload, new=new, ko=ko, excluded_key=excluded_key, seed_other=seed_other,
        rows_in_db=rows_in_db, batches=batches,
        dry=lambda data: env.post(dry_path, data).json(),
        commit=lambda data, selected=None: env.post(
            commit_path, data, form=None if selected is None else {"selected_ids": selected}
        ),
    )


def select_json(*ids) -> str:
    return json.dumps(list(ids))


def test_selectable_rows_una_per_riga_nuova_con_id_unici_e_stabili(flavor):
    data = flavor.payload(SPEC)
    first, second = flavor.dry(data), flavor.dry(data)
    rows = first["selectable_rows"]
    assert [r["id"] for r in rows] == ids_of(SPEC)  # ordinate per data, id == hash base
    assert len({r["id"] for r in rows}) == len(rows) == flavor.new(first) == 4
    assert rows == second["selectable_rows"]  # stabili fra due dry-run
    assert rows[0] == {"id": rid(SPEC[0]), "date": "2091-03-10", "type": "expense", "amount": 10.0,
                       "category": "CategoriaA", "overlap": False}
    assert not any(r["overlap"] for r in rows)


def test_selectable_rows_ordinate_per_data_poi_ordine_del_file(flavor):
    spec = [SPEC[3], SPEC[0], (datetime(2091, 3, 10), "expense", 11.0, "CategoriaZ")]
    rows = flavor.dry(flavor.payload(spec))["selectable_rows"]
    assert [r["amount"] for r in rows] == [10.0, 11.0, 30.0]  # stesso giorno: ordine del file (10.0 prima di 11.0)


def test_selectable_rows_vuoto_su_dry_run_ko(flavor):
    body = flavor.ko()
    assert body["ok"] is False and body["selectable_rows"] == []


def test_due_righe_identiche_un_solo_id(flavor):
    body = flavor.dry(flavor.payload([*SPEC, SPEC[0]]))
    assert len(body["selectable_rows"]) == 4
    assert len({r["id"] for r in body["selectable_rows"]}) == 4


def test_overlap_coerente_coi_conteggi(flavor):
    flavor.seed_other(datetime(2091, 3, 10), "expense", 10.0)
    flavor.seed_other(datetime(2091, 3, 2), "income", 1000.0)  # entrata: stesso mese, giorno diverso
    body = flavor.dry(flavor.payload(SPEC))
    flagged = [r["id"] for r in body["selectable_rows"] if r["overlap"]]
    assert sorted(flagged) == sorted(ids_of([SPEC[0], SPEC[2]]))
    overlaps = body["rows"]["overlaps"] if "rows" in body else body["my_finance_overlaps"]
    assert overlaps == len(flagged) == 2


@pytest.mark.parametrize(
    "picked",
    [[0, 1, 2], [2], [0, 3], [1]],
    ids=["un-mese", "solo-entrate", "singole-righe", "una-riga"],
)
def test_sottoinsieme_scrive_solo_quello(flavor, picked):
    data = flavor.payload(SPEC)
    chosen = [SPEC[i] for i in picked]
    body = flavor.commit(data, select_json(*ids_of(chosen))).json()
    assert body["imported"] == len(chosen) and body["ignored_ids"] == 0
    assert sorted(t.hash_dedup for t in flavor.rows_in_db()) == sorted(ids_of(chosen))
    with flavor.env.Session() as session:
        assert session.get(ImportBatch, body["import_batch_id"]).row_count == len(chosen)


def test_doppione_selezionato_viene_scritto_senza_opt_in(flavor):
    flavor.seed_other(datetime(2091, 3, 10), "expense", 10.0)
    data = flavor.payload(SPEC)
    overlap_id = rid(SPEC[0])
    dry = flavor.dry(data)
    assert [r["id"] for r in dry["selectable_rows"] if r["overlap"]] == [overlap_id]
    body = flavor.commit(data, select_json(overlap_id)).json()
    assert body["imported"] == 1 and body["ignored_ids"] == 0
    assert [t.hash_dedup for t in flavor.rows_in_db()] == [overlap_id]
    assert body[flavor.excluded_key] == 0  # l'unico doppione e' stato scritto


def test_doppione_non_selezionato_resta_escluso_anche_con_selezione(flavor):
    flavor.seed_other(datetime(2091, 3, 10), "expense", 10.0)
    body = flavor.commit(flavor.payload(SPEC), select_json(rid(SPEC[1]))).json()
    assert body["imported"] == 1 and body[flavor.excluded_key] == 1


def test_id_sconosciuti_con_suffisso_e_ripetuti_vanno_in_ignored_ids(flavor):
    data = flavor.payload(SPEC)
    valid = rid(SPEC[0])
    selected = [valid, valid, "id-inventato-sconosciuto", valid + "#2"]
    body = flavor.commit(data, json.dumps(selected)).json()
    assert body["imported"] == 1 and body["ignored_ids"] == 2
    assert [t.hash_dedup for t in flavor.rows_in_db()] == [valid]  # scritta una sola volta, nessun id estraneo


def test_selected_overlaps_written_conta_i_doppioni_scritti(flavor):
    flavor.seed_other(datetime(2091, 3, 10), "expense", 10.0)
    data = flavor.payload(SPEC)
    con = flavor.commit(data, select_json(rid(SPEC[0]), rid(SPEC[1]))).json()  # SPEC[0] e' un doppione
    assert con["imported"] == 2 and con["selected_overlaps_written"] == 1


def test_selected_overlaps_written_zero_senza_doppioni_o_senza_selezione(flavor):
    flavor.seed_other(datetime(2091, 3, 10), "expense", 10.0)
    data = flavor.payload(SPEC)
    senza_doppioni = flavor.commit(data, select_json(rid(SPEC[1]))).json()
    assert senza_doppioni["selected_overlaps_written"] == 0
    senza_selezione = flavor.commit(data).json()  # default: doppione escluso, nessuna selezione
    assert senza_selezione["selected_overlaps_written"] == 0


def test_selezione_non_valida_non_invoca_il_writer(flavor, monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("maintenance.writer invocato con selezione non valida")

    monkeypatch.setattr(imports_router.maintenance, "writer", boom)
    data = flavor.payload(SPEC)
    for raw in ("[]", "non e' json"):
        assert flavor.commit(data, raw).status_code == 400


def test_intersezione_vuota_e_200_con_zero_importate(flavor):
    body_resp = flavor.commit(flavor.payload(SPEC), select_json("id-inventato-sconosciuto"))
    body = body_resp.json()
    assert body_resp.status_code == 200 and body["imported"] == 0 and body["ignored_ids"] == 1
    assert flavor.rows_in_db() == []
    with flavor.env.Session() as session:
        assert session.get(ImportBatch, body["import_batch_id"]).row_count == 0


def test_secondo_commit_con_la_stessa_selezione_ignora_tutto(flavor):
    data = flavor.payload(SPEC)
    selected = select_json(*ids_of(SPEC[:2]))
    assert flavor.commit(data, selected).json()["imported"] == 2
    again = flavor.commit(data, selected).json()
    assert again["imported"] == 0 and again["ignored_ids"] == 2
    assert len(flavor.rows_in_db()) == 2


def test_selezione_assente_e_il_comportamento_di_default(flavor):
    flavor.seed_other(datetime(2091, 3, 10), "expense", 10.0)
    data = flavor.payload(SPEC)
    dry = flavor.dry(data)
    body = flavor.commit(data).json()
    assert body["ignored_ids"] == 0
    assert body["imported"] == (dry["rows"]["would_import"] if "rows" in dry else dry["would_import"]) == 3
    assert body[flavor.excluded_key] == 1


def test_con_selezione_include_my_finance_overlaps_e_ignorato(import_env, fake_master_workbook, monkeypatch):
    rows = [
        {"date": d, "amount": a, "currency": "EUR", "type": t, "category_raw": c, "account_raw": ACCOUNT, "comment": None}
        for d, t, a, c in SPEC
    ]
    monkeypatch.setattr(
        imports_router, "parse_master_sheet_xlsx", lambda _f, **_k: {"rows": list(rows), "skipped": [], "monthly_reference": []}
    )
    with import_env.Session() as session:
        session.add(
            Transaction(
                date=SPEC[0][0], amount=10.0, currency="EUR", type="expense", category_raw="CategoriaAltra",
                account="ContoAltro", source="my_finance",
                hash_dedup=compute_hash_dedup(SPEC[0][0], 10.0, "CategoriaAltra", "ContoAltro", "expense"),
            )
        )
        session.commit()
    path = "/import/historical/commit?include_my_finance_overlaps=true"
    body = import_env.post(path, b"x", form={"selected_ids": select_json(rid(SPEC[1]))}).json()
    assert body["imported"] == 1 and body["my_finance_overlaps_excluded"] == 1  # il flag non si applica


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("[]", EMPTY),
        ("non e' json", INVALID),
        ('{"a": 1}', INVALID),
        ('"abc"', INVALID),
        ("[1, 2]", INVALID),
        ('["ok", null]', INVALID),
    ],
    ids=["array-vuoto", "json-malformato", "oggetto", "stringa", "numeri", "null-nell-array"],
)
def test_selezione_non_valida_400_senza_scritture_ne_batch(flavor, raw, expected):
    data = flavor.payload(SPEC)
    statements: list[str] = []
    event.listen(flavor.env.engine, "before_cursor_execute", lambda *a: statements.append(a[2]))
    resp = flavor.commit(data, raw)
    assert resp.status_code == 400
    assert resp.json() == expected  # frase fissa: nessun testo d'eccezione
    assert flavor.batches() == 0 and flavor.rows_in_db() == []
    assert not [s for s in statements if s.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))], statements


TOO_LARGE = {"detail": "Selezione troppo grande: importa un mese alla volta."}


def test_selezione_oltre_1mb_400_con_frase_fissa_senza_batch(flavor):
    """Starlette limita ogni campo multipart a 1 MB: la risposta e' una frase fissa italiana, mai il suo testo."""
    data = flavor.payload(SPEC)
    resp = flavor.commit(data, json.dumps(["a" * (1024 * 1024 + 10)]))
    assert resp.status_code == 400
    assert resp.json() == TOO_LARGE
    assert "Part exceeded" not in resp.text and "KB" not in resp.text
    assert flavor.batches() == 0 and flavor.rows_in_db() == []


def test_selezione_sotto_1mb_non_scatta_il_limite(flavor):
    """Controllo anti falso verde: il 400 fisso e' solo del campo oltre soglia, non di ogni selezione grande."""
    resp = flavor.commit(flavor.payload(SPEC), json.dumps(["a" * (900 * 1024)]))
    assert resp.status_code == 200
    assert resp.json()["imported"] == 0 and resp.json()["ignored_ids"] == 1


def test_not_selected_conta_le_righe_nuove_non_scritte(flavor):
    flavor.seed_other(datetime(2091, 3, 10), "expense", 10.0)  # SPEC[0] e' un doppione non selezionato
    data = flavor.payload(SPEC)
    body = flavor.commit(data, select_json(*ids_of(SPEC[1:3]))).json()
    assert body["imported"] == 2 and body["not_selected"] == 2  # SPEC[0] (doppione) e SPEC[3]
    tutte = flavor.commit(flavor.payload(SPEC), select_json(*ids_of(SPEC))).json()
    assert tutte["not_selected"] == 0  # SPEC[1:3] ora gia' presenti: non sono piu' righe nuove
    assert tutte["imported"] == 2


def test_not_selected_zero_senza_selezione(flavor):
    flavor.seed_other(datetime(2091, 3, 10), "expense", 10.0)
    assert flavor.commit(flavor.payload(SPEC)).json()["not_selected"] == 0  # doppione escluso, ma non "per scelta"

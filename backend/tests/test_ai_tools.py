"""Test per `app/ai/tools.py` — registry read-only del layer AI (F6, ADR-0023).

Nessun mock: il tool registry e' wrapper su query/service esistenti, testato su DB
di test reale (stesso pattern di test_insights_service.py). Il guardrail centrale
di questa fase e' "nessun tool puo' scrivere" — verificato sia in modo statico
(nessun token di scrittura nel sorgente del modulo) sia comportamentale (i conteggi
delle tabelle non cambiano dopo aver chiamato ogni tool)."""
from __future__ import annotations

import inspect
from datetime import datetime

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.ai.tools as tools_module
from app.ai.tools import (
    MAX_TOOL_ROWS,
    TOOLS,
    get_accounts,
    get_categories,
    get_insights,
    list_transactions,
    tool_declarations,
)
from app.db import Base
from app.models import Account, Category, ChatMessage, ChatSession, Transaction


def _build_test_session():
    # StaticPool: connessione unica in-memory condivisa (stesso pattern di
    # test_insights_service.py — i tool sono chiamati direttamente, nessun TestClient).
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, future=True)
    return Session


def _seed(Session):
    with Session() as session:
        session.add_all([Category(name="Alimentari"), Category(name="Trasporti")])
        session.add_all(
            [
                Account(name="principale", display_name=None),
                Account(name="secondario", display_name="Conto Secondario"),
            ]
        )
        session.add_all(
            [
                Transaction(
                    date=datetime(2026, 1, 10), amount=100.0, type="expense", category_raw="Alimentari",
                    account="principale", source="my_finance", hash_dedup="h1",
                    comment="spesa mensile", tag="casa",
                ),
                Transaction(
                    date=datetime(2026, 1, 15), amount=50.0, type="expense", category_raw="Trasporti",
                    account="secondario", source="my_finance", hash_dedup="h2",
                ),
                Transaction(
                    date=datetime(2026, 1, 20), amount=1000.0, type="income", category_raw="Stipendio",
                    account="principale", source="my_finance", hash_dedup="h3",
                ),
                Transaction(
                    date=datetime(2026, 2, 5), amount=200.0, type="expense", category_raw="Alimentari",
                    account="principale", source="my_finance", hash_dedup="h4",
                ),
            ]
        )
        session.commit()


# --- list_transactions: filtri singoli ----------------------------------------


def test_list_transactions_no_filters_returns_all():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        result = list_transactions(session)

    assert result["total_matching"] == 4
    assert result["returned"] == 4
    assert len(result["rows"]) == 4
    assert result["truncated"] is False
    assert result.get("note") is None


def test_list_transactions_date_from_excludes_earlier_rows():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        result = list_transactions(session, date_from=datetime(2026, 2, 1))

    assert result["total_matching"] == 1
    assert result["rows"][0]["category_raw"] == "Alimentari"
    assert result["rows"][0]["date"].startswith("2026-02")


def test_list_transactions_date_to_excludes_later_rows():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        result = list_transactions(session, date_to=datetime(2026, 1, 31))

    assert result["total_matching"] == 3


def test_list_transactions_date_from_and_date_to_are_inclusive_at_boundaries():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        result = list_transactions(
            session, date_from=datetime(2026, 1, 10), date_to=datetime(2026, 1, 10)
        )

    assert result["total_matching"] == 1
    assert result["rows"][0]["amount"] == 100.0


def test_list_transactions_category_filter():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        result = list_transactions(session, category="Trasporti")

    assert result["total_matching"] == 1
    assert result["rows"][0]["account"] == "secondario"


def test_list_transactions_category_filter_matches_canonical_and_raw_domains():
    # Regression: `category_raw` (dominio fonte) e `Category.name` (dominio canonico,
    # quello restituito da get_categories) divergono non appena una categoria pending
    # viene riconciliata (vedi CategoryPending/CategoryMap in models.py) — category_raw
    # resta per sempre il testo originale, mentre category_id punta al canonico. Il
    # filtro deve accettare entrambi, altrimenti le transazioni gia' riconciliate
    # spariscono silenziosamente dal risultato.
    Session = _build_test_session()
    with Session() as session:
        category = Category(name="Alimentari")
        session.add(category)
        session.flush()
        session.add_all(
            [
                Transaction(
                    date=datetime(2026, 3, 1), amount=42.0, type="expense",
                    category_raw="spesa alimentare", category_id=category.id,
                    account="principale", source="my_finance", hash_dedup="rec-1",
                ),
                Transaction(
                    date=datetime(2026, 3, 2), amount=15.0, type="expense",
                    category_raw="Trasporti", account="principale", source="my_finance",
                    hash_dedup="rec-2",
                ),
            ]
        )
        session.commit()

    with Session() as session:
        by_canonical_name = list_transactions(session, category="Alimentari")
        by_raw_label = list_transactions(session, category="spesa alimentare")

    for result in (by_canonical_name, by_raw_label):
        assert result["total_matching"] == 1
        assert result["rows"][0]["category_raw"] == "spesa alimentare"
        assert result["rows"][0]["amount"] == 42.0


def test_list_transactions_account_filter():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        result = list_transactions(session, account="principale")

    assert result["total_matching"] == 3


def test_list_transactions_amount_min_filter():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        result = list_transactions(session, amount_min=200.0)

    amounts = sorted(r["amount"] for r in result["rows"])
    assert amounts == [200.0, 1000.0]


def test_list_transactions_amount_max_filter():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        result = list_transactions(session, amount_max=100.0)

    amounts = sorted(r["amount"] for r in result["rows"])
    assert amounts == [50.0, 100.0]


def test_list_transactions_type_filter():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        result = list_transactions(session, type="income")

    assert result["total_matching"] == 1
    assert result["rows"][0]["category_raw"] == "Stipendio"


def test_list_transactions_combines_category_and_account_filters():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        result = list_transactions(session, category="Alimentari", account="principale")

    assert result["total_matching"] == 2


def test_list_transactions_rows_include_comment_and_tag():
    # ADR-0023 p.9: comment/tag NON vanno esclusi "per prudenza".
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        result = list_transactions(session, account="principale", date_to=datetime(2026, 1, 10))

    assert result["rows"][0]["comment"] == "spesa mensile"
    assert result["rows"][0]["tag"] == "casa"


# --- list_transactions: cap righe / troncamento dichiarato ---------------------


def test_max_tool_rows_is_200():
    assert MAX_TOOL_ROWS == 200


def test_list_transactions_truncates_over_cap_and_declares_it():
    Session = _build_test_session()
    with Session() as session:
        session.add_all(
            [
                Transaction(
                    date=datetime(2026, 3, 1), amount=1.0, type="expense", category_raw="Varie",
                    account="principale", source="my_finance", hash_dedup=f"cap-{i}",
                )
                for i in range(205)
            ]
        )
        session.commit()

    with Session() as session:
        result = list_transactions(session)

    assert result["total_matching"] == 205
    assert result["returned"] == MAX_TOOL_ROWS
    assert len(result["rows"]) == MAX_TOOL_ROWS
    assert result["truncated"] is True
    assert result["note"] is not None
    assert "200" in result["note"]
    assert "205" in result["note"]


# --- get_insights: propaga i filtri al service layer ----------------------------


def test_get_insights_propagates_account_filter():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        result = get_insights(session, account="secondario")

    assert result == {
        "monthly_trend": [{"year_month": "2026-01", "income": 0.0, "expense": 50.0}],
        "category_breakdown": [{"category_raw": "Trasporti", "total": 50.0}],
        "cumulative_balance": [
            {"year_month": "2026-01", "balance": -50.0, "cumulative_balance": -50.0}
        ],
        # balance_by_account non accetta filtro account (aggregazione gia' per conto,
        # stesso comportamento di GET /insights, routers/insights.py)
        "balance_by_account": [
            {"account": "principale", "balance": 700.0},
            {"account": "secondario", "balance": -50.0},
        ],
    }


def test_get_insights_propagates_date_from_filter():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        result = get_insights(session, date_from=datetime(2026, 2, 1))

    assert result == {
        "monthly_trend": [{"year_month": "2026-02", "income": 0.0, "expense": 200.0}],
        "category_breakdown": [{"category_raw": "Alimentari", "total": 200.0}],
        "cumulative_balance": [
            {"year_month": "2026-02", "balance": -200.0, "cumulative_balance": -200.0}
        ],
        "balance_by_account": [{"account": "principale", "balance": -200.0}],
    }


# --- get_accounts / get_categories: wrapper diretti -----------------------------


def test_get_accounts_returns_all_accounts():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        result = get_accounts(session)

    assert result == [
        {"id": 1, "name": "principale", "display_name": None},
        {"id": 2, "name": "secondario", "display_name": "Conto Secondario"},
    ]


def test_get_categories_returns_all_categories():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        result = get_categories(session)

    assert result == [
        {"id": 1, "name": "Alimentari"},
        {"id": 2, "name": "Trasporti"},
    ]


# --- guardrail centrale: nessun tool di scrittura -------------------------------

_WRITE_VERBS = (
    "create", "insert", "update", "delete", "put", "patch", "post",
    "remove", "resolve", "backfill", "write", "add", "restore",
)


def test_registry_tool_names_contain_no_write_verb():
    for name in TOOLS:
        lowered = name.lower()
        for verb in _WRITE_VERBS:
            assert verb not in lowered, f"il tool '{name}' contiene il verbo di scrittura '{verb}'"


def test_registry_module_source_contains_no_write_statements():
    source = inspect.getsource(tools_module)
    forbidden_tokens = (
        "session.add(", "session.delete(", "session.commit(", "session.flush(",
        "insert(", "update(", "delete(",
    )
    for token in forbidden_tokens:
        assert token not in source, f"trovato token di scrittura vietato nel registry: {token!r}"


def test_registry_is_exactly_the_four_read_only_tools():
    assert set(TOOLS) == {"list_transactions", "get_insights", "get_accounts", "get_categories"}


def test_registry_source_never_touches_chat_persistence():
    source = inspect.getsource(tools_module)
    for token in ("ChatSession", "ChatMessage", "chat_"):
        assert token not in source, f"il registry non deve conoscere la persistenza chat: {token!r}"


def test_tools_never_mutate_the_database():
    Session = _build_test_session()
    _seed(Session)
    with Session() as session:
        chat = ChatSession(title="t")
        session.add(chat)
        session.flush()
        session.add(ChatMessage(session_id=chat.id, role="user", content="q"))
        session.commit()

    def _counts(session):
        return (
            session.execute(select(func.count()).select_from(Transaction)).scalar_one(),
            session.execute(select(func.count()).select_from(Account)).scalar_one(),
            session.execute(select(func.count()).select_from(Category)).scalar_one(),
            session.execute(select(func.count()).select_from(ChatSession)).scalar_one(),
            session.execute(select(func.count()).select_from(ChatMessage)).scalar_one(),
        )

    with Session() as session:
        before = _counts(session)

    with Session() as session:
        for fn in TOOLS.values():
            fn(session)
        session.commit()  # se un tool avesse scritto senza commit esplicito, lo rende comunque visibile

    with Session() as session:
        after = _counts(session)

    assert before == after


# --- tool_declarations(): schema JSON neutro rispetto al provider ---------------


def test_tool_declarations_covers_exactly_the_registry_no_orphans():
    declarations = tool_declarations()
    declared_names = [d["name"] for d in declarations]

    assert set(declared_names) == set(TOOLS.keys())
    assert len(declared_names) == len(set(declared_names))  # niente doppioni
    assert len(declarations) == len(TOOLS)


def test_tool_declarations_are_provider_neutral_json_schema():
    for decl in tool_declarations():
        assert set(decl.keys()) >= {"name", "description", "parameters"}
        assert isinstance(decl["description"], str) and decl["description"]
        params = decl["parameters"]
        assert params["type"] == "object"
        assert "properties" in params
        # forma neutra: niente chiavi specifiche di un provider (es. Gemini/OpenAI)
        assert "functionDeclarations" not in decl
        assert "function" not in decl


# --- T4 (ADR-0040 p.3): filtro `category` su get_insights ----------------------
#
# Valori attesi calcolati a mano sulle righe di `_seed` (non confrontati con l'output della
# stessa funzione): Alimentari = 100 (2026-01-10) + 200 (2026-02-05), entrambe uscite del conto
# "principale"; Stipendio = 1000 di entrata (2026-01-20, "principale"); Trasporti = 50 di
# uscita (2026-01-15, "secondario"). Nessun mock: DB di test reale.

import ast  # noqa: E402 - blocco T4, import accanto ai test che li usano

import app.services.insights as insights_service_module  # noqa: E402
from app.services.insights import category_clause  # noqa: E402


def _seed_reconciled_alimentari(Session):
    # Categoria canonica "Alimentari" con due righe gia' riconciliate che condividono la stessa
    # etichetta raw "spesa alimentare" (category_raw resta il testo originale, category_id punta
    # al canonico), piu' una riga "Trasporti" non riconciliata.
    with Session() as session:
        category = Category(name="Alimentari")
        session.add(category)
        session.flush()
        session.add_all(
            [
                Transaction(
                    date=datetime(2026, 3, 1), amount=42.0, type="expense",
                    category_raw="spesa alimentare", category_id=category.id,
                    account="principale", source="my_finance", hash_dedup="t4-1",
                ),
                Transaction(
                    date=datetime(2026, 4, 2), amount=8.5, type="expense",
                    category_raw="spesa alimentare", category_id=category.id,
                    account="secondario", source="my_finance", hash_dedup="t4-2",
                ),
                Transaction(
                    date=datetime(2026, 3, 2), amount=15.0, type="expense",
                    category_raw="Trasporti", account="principale", source="my_finance",
                    hash_dedup="t4-3",
                ),
            ]
        )
        session.commit()


def test_get_insights_category_filters_trend_breakdown_and_balance_by_account():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        result = get_insights(session, category="Alimentari")

    assert result == {
        "monthly_trend": [
            {"year_month": "2026-01", "income": 0.0, "expense": 100.0},
            {"year_month": "2026-02", "income": 0.0, "expense": 200.0},
        ],
        "category_breakdown": [{"category_raw": "Alimentari", "total": 300.0}],
        "cumulative_balance": [
            {"year_month": "2026-01", "balance": -100.0, "cumulative_balance": -100.0},
            {"year_month": "2026-02", "balance": -200.0, "cumulative_balance": -300.0},
        ],
        # Saldo per conto sulle sole righe della categoria: "secondario" non ha righe
        # Alimentari, quindi non compare (il suo -50 e' di Trasporti).
        "balance_by_account": [{"account": "principale", "balance": -300.0}],
    }


def test_get_insights_category_filter_works_on_an_income_category():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        # Senza `type` il breakdown resta sulle sole uscite (default invariato): Stipendio e'
        # un'entrata, quindi il breakdown e' vuoto mentre trend e saldo la vedono.
        default_type = get_insights(session, category="Stipendio")
        income_only = get_insights(session, category="Stipendio", type="income")

    assert default_type == {
        "monthly_trend": [{"year_month": "2026-01", "income": 1000.0, "expense": 0.0}],
        "category_breakdown": [],
        "cumulative_balance": [
            {"year_month": "2026-01", "balance": 1000.0, "cumulative_balance": 1000.0}
        ],
        "balance_by_account": [{"account": "principale", "balance": 1000.0}],
    }
    assert income_only == {
        "monthly_trend": [{"year_month": "2026-01", "income": 1000.0, "expense": 0.0}],
        "category_breakdown": [{"category_raw": "Stipendio", "total": 1000.0}],
        "cumulative_balance": [
            {"year_month": "2026-01", "balance": 1000.0, "cumulative_balance": 1000.0}
        ],
        "balance_by_account": [{"account": "principale", "balance": 1000.0}],
    }


def test_get_insights_category_combines_with_date_filter():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        result = get_insights(session, category="Alimentari", date_from=datetime(2026, 2, 1))

    assert result == {
        "monthly_trend": [{"year_month": "2026-02", "income": 0.0, "expense": 200.0}],
        "category_breakdown": [{"category_raw": "Alimentari", "total": 200.0}],
        "cumulative_balance": [
            {"year_month": "2026-02", "balance": -200.0, "cumulative_balance": -200.0}
        ],
        "balance_by_account": [{"account": "principale", "balance": -200.0}],
    }


def test_get_insights_category_combines_with_account_filter():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        # Alimentari esiste solo sul conto "principale": filtrando per "secondario" trend e
        # breakdown restano vuoti. `balance_by_account` non accetta il filtro `account`
        # (aggregazione gia' per conto), quindi mostra comunque le righe Alimentari.
        result = get_insights(session, category="Alimentari", account="secondario")

    assert result == {
        "monthly_trend": [],
        "category_breakdown": [],
        "cumulative_balance": [],
        "balance_by_account": [{"account": "principale", "balance": -300.0}],
    }


def test_get_insights_category_none_is_identical_to_not_passing_it():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        without_param = get_insights(session)
        explicit_none = get_insights(session, category=None)

    # Valore atteso a mano su tutte e 4 le righe di `_seed`, senza alcun filtro.
    assert without_param == {
        "monthly_trend": [
            {"year_month": "2026-01", "income": 1000.0, "expense": 150.0},
            {"year_month": "2026-02", "income": 0.0, "expense": 200.0},
        ],
        "category_breakdown": [
            {"category_raw": "Alimentari", "total": 300.0},
            {"category_raw": "Trasporti", "total": 50.0},
        ],
        "cumulative_balance": [
            {"year_month": "2026-01", "balance": 850.0, "cumulative_balance": 850.0},
            {"year_month": "2026-02", "balance": -200.0, "cumulative_balance": 650.0},
        ],
        "balance_by_account": [
            {"account": "principale", "balance": 700.0},
            {"account": "secondario", "balance": -50.0},
        ],
    }
    assert explicit_none == without_param


def test_empty_string_category_is_a_value_and_filters_like_before():
    # `None` e' l'unico "nessun filtro": la stringa vuota filtra su `category_raw == ""` come
    # faceva `list_transactions` prima di T4 (comportamento invariato). In `_seed` nessuna riga
    # ha categoria vuota (ne' esiste una Category con nome vuoto): risultato vuoto, non l'intero set.
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        insights = get_insights(session, category="")
        listed = list_transactions(session, category="")

    assert insights == {
        "monthly_trend": [],
        "category_breakdown": [],
        "cumulative_balance": [],
        "balance_by_account": [],
    }
    assert listed["total_matching"] == 0
    assert listed["rows"] == []


def test_get_insights_unknown_category_returns_empty_aggregations_not_an_error():
    Session = _build_test_session()
    _seed(Session)

    with Session() as session:
        result = get_insights(session, category="Categoria inesistente")

    assert result == {
        "monthly_trend": [],
        "category_breakdown": [],
        "cumulative_balance": [],
        "balance_by_account": [],
    }


def test_get_insights_canonical_category_name_finds_the_same_rows_as_the_raw_label():
    Session = _build_test_session()
    _seed_reconciled_alimentari(Session)

    with Session() as session:
        by_canonical_name = get_insights(session, category="Alimentari")
        by_raw_label = get_insights(session, category="spesa alimentare")
        listed_by_canonical_name = list_transactions(session, category="Alimentari")

    # Valori attesi a mano: 42.0 (2026-03, principale) + 8.5 (2026-04, secondario) = 50.5;
    # la riga Trasporti da 15.0 resta fuori in entrambi i casi.
    expected = {
        "monthly_trend": [
            {"year_month": "2026-03", "income": 0.0, "expense": 42.0},
            {"year_month": "2026-04", "income": 0.0, "expense": 8.5},
        ],
        "category_breakdown": [{"category_raw": "spesa alimentare", "total": 50.5}],
        "cumulative_balance": [
            {"year_month": "2026-03", "balance": -42.0, "cumulative_balance": -42.0},
            {"year_month": "2026-04", "balance": -8.5, "cumulative_balance": -50.5},
        ],
        "balance_by_account": [
            {"account": "principale", "balance": -42.0},
            {"account": "secondario", "balance": -8.5},
        ],
    }
    assert by_canonical_name == expected
    assert by_raw_label == expected
    # Stesso filtro di `list_transactions` (helper condiviso): le stesse due righe.
    assert listed_by_canonical_name["total_matching"] == 2


def test_get_insights_canonical_category_name_covers_every_reconciled_raw_label():
    Session = _build_test_session()
    _seed_reconciled_alimentari(Session)
    with Session() as session:
        alimentari_id = session.execute(
            select(Category.id).where(Category.name == "Alimentari")
        ).scalar_one()
        # Seconda etichetta raw riconciliata sullo stesso canonico "Alimentari".
        session.add(
            Transaction(
                date=datetime(2026, 3, 20), amount=10.0, type="expense",
                category_raw="supermercato", category_id=alimentari_id,
                account="principale", source="my_finance", hash_dedup="t4-4",
            )
        )
        session.commit()

    with Session() as session:
        by_canonical_name = get_insights(session, category="Alimentari")
        by_second_raw_label = get_insights(session, category="supermercato")

    # Il nome canonico raccoglie entrambe le etichette raw (42.0 + 10.0 a marzo, 8.5 ad aprile)...
    assert by_canonical_name["monthly_trend"] == [
        {"year_month": "2026-03", "income": 0.0, "expense": 52.0},
        {"year_month": "2026-04", "income": 0.0, "expense": 8.5},
    ]
    assert by_canonical_name["category_breakdown"] == [
        {"category_raw": "spesa alimentare", "total": 50.5},
        {"category_raw": "supermercato", "total": 10.0},
    ]
    assert by_canonical_name["balance_by_account"] == [
        {"account": "principale", "balance": -52.0},
        {"account": "secondario", "balance": -8.5},
    ]
    # ...mentre l'etichetta raw da sola vede solo le proprie righe.
    assert by_second_raw_label["monthly_trend"] == [
        {"year_month": "2026-03", "income": 0.0, "expense": 10.0}
    ]
    assert by_second_raw_label["category_breakdown"] == [
        {"category_raw": "supermercato", "total": 10.0}
    ]
    assert by_second_raw_label["balance_by_account"] == [{"account": "principale", "balance": -10.0}]


def test_category_clause_is_none_only_for_none():
    assert category_clause(None) is None
    # La stringa vuota e' un valore: produce la condizione (filtra come prima di T4).
    assert category_clause("") is not None
    assert category_clause("Alimentari") is not None


def test_insights_service_does_not_import_the_ai_layer():
    # La dipendenza va da `app.ai.tools` a `app.services.insights`, mai al contrario.
    tree = ast.parse(inspect.getsource(insights_service_module))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
        elif isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
    assert not [name for name in imported if name == "app.ai" or name.startswith("app.ai.")]


def test_get_insights_declaration_exposes_an_optional_category_like_list_transactions():
    declarations = {d["name"]: d for d in tool_declarations()}
    insights_params = declarations["get_insights"]["parameters"]
    list_params = declarations["list_transactions"]["parameters"]

    assert "category" in insights_params["properties"]
    assert insights_params["properties"]["category"]["type"] == "string"
    # Opzionale: un filtro in piu', mai un argomento obbligatorio.
    assert "category" not in insights_params["required"]
    # Stessa descrizione di `list_transactions` (canonico o raw).
    assert (
        insights_params["properties"]["category"]["description"]
        == list_params["properties"]["category"]["description"]
    )


def test_get_insights_declared_parameters_match_the_function_keyword_arguments():
    # I nomi dichiarati al modello devono combaciare con i kwarg Python (vedi docstring modulo).
    declarations = {d["name"]: d for d in tool_declarations()}
    declared = declarations["get_insights"]["parameters"]["properties"]
    keyword_only = {
        name
        for name, param in inspect.signature(get_insights).parameters.items()
        if param.kind is inspect.Parameter.KEYWORD_ONLY
    }
    assert set(declared) == keyword_only


def test_registry_still_has_exactly_four_tools_after_the_category_filter():
    expected = {"list_transactions", "get_insights", "get_accounts", "get_categories"}
    assert len(TOOLS) == 4
    assert set(TOOLS) == expected
    assert {d["name"] for d in tool_declarations()} == expected


def test_get_insights_type_description_tells_to_pass_income_for_income_categories():
    # R-32: senza `type="income"` una categoria di entrata (cashback, rimborsi...) risulta vuota.
    declarations = {d["name"]: d for d in tool_declarations()}
    type_param = declarations["get_insights"]["parameters"]["properties"]["type"]

    assert 'type="income"' in type_param["description"]
    assert "categoria di entrata" in type_param["description"]
    assert type_param["enum"] == ["expense", "income"]

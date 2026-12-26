"""Consigli AI (14.7, T8): `build_advice_payload`, `POST /finance/advice` e `GeminiProvider.comment`.

Orologio congelato alle 2026-11-15 10:00 Europe/Rome, app vera (senza lifespan) su un DB in-memory.
L'unico mock e' il provider AI (o il client esterno sotto `GeminiProvider`). Solo fixture inventate
(regola 9).
"""
from __future__ import annotations

import itertools
import json
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.ai.provider as provider_module
import app.ai.providers.gemini as gemini_module
from app import main as main_module
from app.ai.models import AUTO_CHAIN, AUTO_MODEL
from app.ai.provider import AIAnswer, AIProvider, AIProviderDeadline, AIProviderError, AIProviderUnavailable
from app.ai.providers.gemini import ADVICE_SYSTEM_PROMPT, GeminiProvider
from app.db import Base, get_session
from app.models import Category, ChatMessage, ChatSession, SavingsGoal, Transaction
from app.routers import ai as ai_router
from app.routers import finance as finance_router
from app.services import clock, finance
from app.services.settings import FINANCE_EXPENSE_KEY, FINANCE_INCOME_KEY, set_values

_NOW_UTC = datetime(2026, 11, 15, 9, 0, 0, tzinfo=timezone.utc)
_TITLE = "Obiettivo di prova"
_SIMULATION = {"monthly": 100, "years": 1, "annual_return_pct": 0}

_counter = itertools.count(1)


class _FakeProvider(AIProvider):
    def __init__(self, exc: Exception | None = None):
        self.exc = exc
        self.payloads: list[dict] = []

    def answer(self, question, session, history=None):  # pragma: no cover - non usato
        raise AssertionError("advice non deve usare answer()")

    def comment(self, payload, session):
        self.payloads.append(payload)
        if self.exc is not None:
            raise self.exc
        return AIAnswer(text="commento finto", model="modello-finto")


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(clock, "_utcnow", lambda: _NOW_UTC)
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
    )
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)

    def override_get_session():
        session = maker()
        try:
            yield session
        finally:
            session.close()

    fake = _FakeProvider()
    overrides = main_module.app.dependency_overrides
    overrides[get_session] = override_get_session
    overrides[ai_router.get_ai_provider] = lambda: fake
    try:
        yield SimpleNamespace(client=TestClient(main_module.app), maker=maker, fake=fake)
    finally:
        overrides.pop(get_session, None)
        overrides.pop(ai_router.get_ai_provider, None)
        engine.dispose()


def _seed(maker):
    """Perimetro configurato, ago-ott 2026, un obiettivo; una riga incoerente e una in sospeso.
    Conto, commento e tag sono marcatori che non devono mai arrivare al provider."""
    with maker() as session:
        set_values(session, {FINANCE_INCOME_KEY: ["CategoriaFinB"], FINANCE_EXPENSE_KEY: ["CategoriaFinA"]})
        fin = Category(name="CategoriaFinA")
        fin_in = Category(name="CategoriaFinB")
        spesa = Category(name="CategoriaSpesaX")
        entrata = Category(name="CategoriaEntrataY")
        session.add_all([fin, fin_in, spesa, entrata])
        session.flush()

        def add(month, amount, type_, category, *, pending=False):
            session.add(
                Transaction(
                    date=datetime(2026, month, 10, 12),
                    amount=amount,
                    type=type_,
                    category_id=None if pending else category.id,
                    category_raw=category.name,
                    account="ContoFinA",
                    comment="commento-segreto",
                    tag="etichetta-segreta",
                    source="my_finance",
                    hash_dedup=f"fin-advice-{next(_counter)}",
                )
            )

        for month in (8, 9, 10):
            add(month, 100.0, "expense", fin)
            add(month, 20.0, "income", fin_in)
            add(month, 30.0, "expense", spesa)
            add(month, 500.0, "income", entrata)
        add(10, 7.0, "income", fin)
        add(10, 9.0, "expense", fin, pending=True)
        session.add(
            SavingsGoal(
                title=_TITLE, target_amount=1000.0, start_date=date(2026, 1, 1), due_date=date(2027, 12, 31)
            )
        )
        session.commit()


def _payload(maker, simulation: dict | None = None) -> dict:
    with maker() as session:
        return finance.build_advice_payload(session, simulation)


def _all_keys(value) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {key for item in value.values() for key in _all_keys(item)}
    if isinstance(value, list):
        return {key for item in value for key in _all_keys(item)}
    return set()


def _gemini(monkeypatch, respond, model: str = "modello-esplicito"):
    """`GeminiProvider` vero su un client finto; `respond(kwargs)` decide l'esito di ogni chiamata."""
    monkeypatch.setattr(gemini_module.settings, "ai_api_key", "test-key")
    monkeypatch.setattr(gemini_module.settings, "ai_model", model)
    calls: list[dict] = []

    def create(**kwargs):
        calls.append(kwargs)
        return respond(kwargs)

    client = SimpleNamespace(interactions=SimpleNamespace(create=create))
    return GeminiProvider(client_factory=lambda: client), calls


def _text_interaction(text: str = "ok"):
    return SimpleNamespace(id="i-1", output_text=text, steps=[])


# --- payload ------------------------------------------------------------------------


def test_payload_keys_exact(env):
    _seed(env.maker)

    payload = _payload(env.maker)

    assert set(payload) == {
        "periodo",
        "categorie_finance_versamenti",
        "categorie_finance_entrate",
        "contributo_mensile",
        "media_contributo_3",
        "media_contributo_12",
        "tasso_risparmio",
        "statistiche",
        "top_spese",
        "obiettivi",
    }
    assert payload["periodo"] == {"da": "2025-11", "a": "2026-10"}
    assert len(payload["contributo_mensile"]) == 12
    assert payload["contributo_mensile"][-1] == {
        "mese": "2026-10",
        "versamenti": 100.0,
        "entrate_finance": 20.0,
        "contributo": 120.0,
    }
    assert set(payload["statistiche"]) == {
        "quota_investita",
        "costanza_pac",
        "versamento_medio",
        "versamento_mediano",
        "capacita_di_risparmio",
        "pac_sostenibile",
    }
    assert payload["top_spese"] == [{"categoria": "CategoriaSpesaX", "media_mensile": 30.0}]
    assert set(payload["obiettivi"][0]) == {
        "titolo",
        "importo",
        "scadenza",
        "avanzamento",
        "percentuale",
        "mese_stimato",
        "stato",
    }


def test_payload_with_simulation(env):
    _seed(env.maker)

    # Numeri aggiunti dal client: ignorati, il server ricalcola.
    body = {"simulation": {**_SIMULATION, "projected_value": 999999, "total_contributed": 999999}}
    resp = env.client.post("/finance/advice", json=body)

    assert resp.status_code == 200
    assert env.fake.payloads[0]["simulazione_pac"] == {
        "mensile": 100.0,
        "anni": 1,
        "rendimento_annuo_ipotesi_utente_pct": 0.0,
        "totale_versato": 1200.0,
        "valore_proiettato": 1200.0,
    }
    assert "999999" not in json.dumps(env.fake.payloads[0])


def test_payload_has_no_forbidden_fields(env):
    _seed(env.maker)

    payload = _payload(env.maker, _SIMULATION)

    dumped = json.dumps(payload, ensure_ascii=False)
    for marker in (
        "commento-segreto",
        "etichetta-segreta",
        "ContoFinA",
        "account",
        "comment",
        "tag",
        "yearly",
        "pending",
        "inconsistent",
        "missing_categories",
        "created_at",
    ):
        assert marker not in dumped, marker
    assert "id" not in _all_keys(payload)


def test_payload_has_real_names(env):
    _seed(env.maker)

    dumped = json.dumps(_payload(env.maker), ensure_ascii=False)

    assert "CategoriaFinA" in dumped
    assert _TITLE in dumped


def test_prompt_has_disclaimer_and_ban():
    assert finance.ADVICE_DISCLAIMER in ADVICE_SYSTEM_PROMPT
    assert "ISIN" in ADVICE_SYSTEM_PROMPT
    assert "saldo cumulato" in ADVICE_SYSTEM_PROMPT
    assert "per l'avanzamento di un obiettivo usa 'accumulato'" in ADVICE_SYSTEM_PROMPT
    assert "'saldo cumulato' solo per il totale dei risparmi" in ADVICE_SYSTEM_PROMPT


# --- endpoint -----------------------------------------------------------------------


def test_advice_ok(env):
    _seed(env.maker)

    resp = env.client.post("/finance/advice")

    assert resp.status_code == 200
    assert resp.json() == {
        "text": "commento finto",
        "model": "modello-finto",
        "disclaimer": finance.ADVICE_DISCLAIMER,
    }
    assert "simulazione_pac" not in env.fake.payloads[0]


def test_advice_not_configured_400(env, monkeypatch):
    _seed(env.maker)
    main_module.app.dependency_overrides.pop(ai_router.get_ai_provider)
    monkeypatch.setattr(provider_module.settings, "ai_provider", "")

    resp = env.client.post("/finance/advice")

    assert resp.status_code == 400
    assert resp.json() == {"detail": ai_router._NOT_CONFIGURED_MESSAGE}


def test_advice_perimeter_empty_409(env):
    resp = env.client.post("/finance/advice", json={"simulation": _SIMULATION})

    assert resp.status_code == 409
    assert resp.json() == {"detail": finance_router.PERIMETER_NOT_CONFIGURED_MESSAGE}
    assert finance_router.PERIMETER_NOT_CONFIGURED_MESSAGE == "Configura le categorie Finanza in Impostazioni."
    assert env.fake.payloads == []


def test_advice_invalid_simulation_422(env):
    _seed(env.maker)

    cases = (
        ({**_SIMULATION, "monthly": 0}, finance.PAC_MONTHLY_MESSAGE),
        ({**_SIMULATION, "monthly": "abc"}, finance.PAC_MONTHLY_MESSAGE),
        ({**_SIMULATION, "monthly": 10**400}, finance.PAC_MONTHLY_MESSAGE),
        ({**_SIMULATION, "years": 10.5}, finance.PAC_YEARS_MESSAGE),
        ({"monthly": 100}, finance.PAC_YEARS_MESSAGE),
        ({**_SIMULATION, "annual_return_pct": 51}, finance.PAC_RETURN_MESSAGE),
    )
    for simulation, message in cases:
        resp = env.client.post("/finance/advice", json={"simulation": simulation})
        assert resp.status_code == 422, message
        assert resp.json() == {"detail": message}

    assert env.fake.payloads == []


def test_advice_unavailable_503(env, monkeypatch):
    _seed(env.maker)
    env.fake.exc = AIProviderUnavailable("testo-eccezione-distintivo")

    resp = env.client.post("/finance/advice")

    assert resp.status_code == 503
    assert resp.json() == {"detail": "Servizio AI momentaneamente non disponibile, riprova tra poco."}

    # 502: un errore non classificato dell'adapter vero esce col solo messaggio fisso.
    def broken(kwargs):
        raise RuntimeError("testo-eccezione-distintivo /percorso/segreto")

    provider, _calls = _gemini(monkeypatch, broken)
    main_module.app.dependency_overrides[ai_router.get_ai_provider] = lambda: provider

    resp = env.client.post("/finance/advice")

    assert resp.status_code == 502
    assert resp.json() == {"detail": gemini_module._GENERIC_ERROR_MESSAGE}

    # Come `/ai/query`: il testo dell'errore di dominio passa da `redact`.
    monkeypatch.setattr(gemini_module.settings, "ai_api_key", "CHIAVE-FINTA-ZZZ")
    env.fake.exc = AIProviderError("errore CHIAVE-FINTA-ZZZ")
    main_module.app.dependency_overrides[ai_router.get_ai_provider] = lambda: env.fake

    resp = env.client.post("/finance/advice")

    assert resp.status_code == 502
    assert resp.json() == {"detail": "errore <ai_api_key>"}


def test_advice_deadline_504(env):
    _seed(env.maker)
    env.fake.exc = AIProviderDeadline("testo-eccezione-distintivo")

    resp = env.client.post("/finance/advice")

    assert resp.status_code == 504
    assert resp.json() == {
        "detail": "La domanda ha superato il tempo massimo di attesa: riprova, anche con una richiesta più stretta."
    }


def _timeout_exc():
    return type("APITimeoutError", (Exception,), {})("testo-eccezione-distintivo")


def test_advice_auto_timeout_on_first_model_answers_with_the_second(env, monkeypatch):
    _seed(env.maker)

    def respond(kwargs):
        if kwargs["model"] == AUTO_CHAIN[0]:
            raise _timeout_exc()
        return _text_interaction("commento dal secondo")

    provider, calls = _gemini(monkeypatch, respond, model=AUTO_MODEL)
    main_module.app.dependency_overrides[ai_router.get_ai_provider] = lambda: provider

    resp = env.client.post("/finance/advice")

    assert resp.status_code == 200
    assert (resp.json()["text"], resp.json()["model"]) == ("commento dal secondo", AUTO_CHAIN[1])
    assert [call["model"] for call in calls] == list(AUTO_CHAIN[:2])


def test_advice_auto_all_timeouts_is_504_with_fixed_message(env, monkeypatch):
    _seed(env.maker)

    def respond(kwargs):
        raise _timeout_exc()

    provider, calls = _gemini(monkeypatch, respond, model=AUTO_MODEL)
    main_module.app.dependency_overrides[ai_router.get_ai_provider] = lambda: provider

    resp = env.client.post("/finance/advice")

    assert resp.status_code == 504
    assert resp.json() == {
        "detail": "La domanda ha superato il tempo massimo di attesa: riprova, anche con una richiesta più stretta."
    }
    assert [call["model"] for call in calls] == list(AUTO_CHAIN)


@pytest.mark.parametrize(
    "class_name,status", [("APITimeoutError", None), ("InternalServerError", 503)], ids=["timeout", "503"]
)
def test_advice_explicit_model_failure_is_one_call_and_503(env, monkeypatch, class_name, status):
    _seed(env.maker)

    def respond(kwargs):
        exc = type(class_name, (Exception,), {})("testo-eccezione-distintivo")
        if status is not None:
            exc.status_code = status
        raise exc

    provider, calls = _gemini(monkeypatch, respond)
    main_module.app.dependency_overrides[ai_router.get_ai_provider] = lambda: provider

    resp = env.client.post("/finance/advice")

    assert resp.status_code == 503
    assert resp.json() == {"detail": "Servizio AI momentaneamente non disponibile, riprova tra poco."}
    assert len(calls) == 1
    assert calls[0]["timeout"] == GeminiProvider.REQUEST_TIMEOUT_SECONDS


def test_advice_writes_nothing(env):
    _seed(env.maker)

    def counts():
        with env.maker() as session:
            return [
                session.scalar(select(func.count()).select_from(model))
                for model in (ChatSession, ChatMessage, SavingsGoal, Transaction, Category)
            ]

    before = counts()

    assert env.client.post("/finance/advice", json={"simulation": _SIMULATION}).status_code == 200

    assert counts() == before


# --- adapter ------------------------------------------------------------------------


def test_gemini_comment_sends_no_tools(env, monkeypatch):
    payload = {"obiettivi": [{"titolo": "Obiettivo di prova è"}]}
    provider, calls = _gemini(monkeypatch, lambda kwargs: _text_interaction("testo del commento"))

    answer = provider.comment(payload, session=None)

    assert (answer.text, answer.model, answer.tool_calls) == ("testo del commento", "modello-esplicito", [])
    assert len(calls) == 1
    assert set(calls[0]) == {"model", "input", "system_instruction", "timeout"}
    assert calls[0]["input"] == json.dumps(payload, ensure_ascii=False)
    assert calls[0]["system_instruction"].startswith(ADVICE_SYSTEM_PROMPT)
    assert "2026-11-15" in calls[0]["system_instruction"]
    assert calls[0]["timeout"] == GeminiProvider.REQUEST_TIMEOUT_SECONDS

    # Catena `auto` come in `answer()`: 503 sul primo modello -> secondo; tutti falliti -> Unavailable.
    def overloaded(kwargs, models=(AUTO_CHAIN[0],)):
        if kwargs["model"] in models:
            exc = type("InternalServerError", (Exception,), {})("x")
            exc.status_code = 503
            raise exc
        return _text_interaction()

    provider, calls = _gemini(monkeypatch, overloaded, model=AUTO_MODEL)
    assert provider.comment(payload, session=None).model == AUTO_CHAIN[1]
    assert [call["model"] for call in calls] == list(AUTO_CHAIN[:2])
    assert all("tools" not in call for call in calls)

    provider, _calls = _gemini(
        monkeypatch, lambda kwargs: overloaded(kwargs, models=AUTO_CHAIN), model=AUTO_MODEL
    )
    with pytest.raises(AIProviderUnavailable):
        provider.comment(payload, session=None)

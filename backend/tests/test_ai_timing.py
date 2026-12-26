"""Test di T8c (ADR-0040 p.10): tempi del server e messaggi fissi.

Nessuna rete, nessun `sleep`: il client Gemini e' un fake che registra i kwargs di ogni chiamata
e fa avanzare un ORLOGIO FINTO (iniettato nel costruttore di `GeminiProvider`). L'unico mock
ammesso e' il provider/client esterno (ADR-0018 p.7); il DB e il tool registry restano reali.

Le classi di eccezione dell'SDK (`google.genai._gaos.lib.compat_errors`, modulo privato) NON si
importano: si ricreano qui con lo stesso NOME di classe e lo stesso `status_code`, perche'
l'adapter classifica per nome e stato (vedi `_classify_provider_exception`)."""
from __future__ import annotations

import logging
import time
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.ai.providers.gemini as gemini_module
from app.ai.models import AUTO_CHAIN, AUTO_MODEL
from app.ai.provider import (
    AIAnswer,
    AIProvider,
    AIProviderDeadline,
    AIProviderError,
    AIProviderNotConfigured,
    AIProviderUnavailable,
)
from app.ai.providers.gemini import ASK_DEADLINE_SECONDS, MIN_CALL_SECONDS, GeminiProvider
from app.config import settings
from app.db import Base, get_session
from app.models import ChatMessage, ChatSession
from app.routers import ai as ai_router

_QUESTION = "domanda-distintiva-xyzzy-7731: quanto ho speso?"
_EXC_TEXT = "TESTO-ECCEZIONE-DISTINTIVO-qwerty-4242"
_CAP = GeminiProvider.MAX_ITERATIONS


# --- infrastruttura finta -------------------------------------------------------


def _build_test_session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, future=True)


class _FakeClock:
    """Orologio monotono finto: parte da un valore arbitrario e avanza solo a comando."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class _Interactions:
    """Fake di `client.interactions`: registra i kwargs e l'istante (finto) di ogni chiamata,
    poi fa avanzare l'orologio di `advance` secondi e risponde con `respond(n, kwargs)`
    (n = numero della chiamata, da 1). `respond` puo' sollevare."""

    def __init__(self, clock: _FakeClock, respond, advance: float):
        self._clock = clock
        self._respond = respond
        self._advance = advance
        self.calls: list[dict] = []
        self.started_at: list[float] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        self.started_at.append(self._clock.now)
        self._clock.now += self._advance
        return self._respond(len(self.calls), kwargs)


class _Client:
    def __init__(self, interactions: _Interactions):
        self.interactions = interactions


def _text_interaction(text: str):
    return SimpleNamespace(id="interaction-final", output_text=text, steps=[])


def _tool_interaction(n: int):
    step = SimpleNamespace(type="function_call", name="get_accounts", arguments={}, id=f"call-{n}")
    return SimpleNamespace(id=f"interaction-{n}", output_text="", steps=[step])


def _sdk_exc(class_name: str, status_code: int | None = None, message: str = _EXC_TEXT) -> Exception:
    """Eccezione con lo stesso NOME di classe dell'SDK e, se serve, il suo `status_code`."""
    exc = type(class_name, (Exception,), {})(message)
    if status_code is not None:
        exc.status_code = status_code
    return exc


def _provider(monkeypatch, respond, advance: float = 0.0):
    monkeypatch.setattr(gemini_module.settings, "ai_api_key", "test-key")
    monkeypatch.setattr(gemini_module.settings, "ai_model", "gemini-3.1-flash-lite")
    clock = _FakeClock()
    interactions = _Interactions(clock, respond, advance)
    provider = GeminiProvider(client_factory=lambda: _Client(interactions), clock=clock)
    return provider, interactions, clock


def _warnings(caplog) -> list[logging.LogRecord]:
    return [
        r for r in caplog.records
        if r.name == gemini_module.__name__ and r.levelno == logging.WARNING
    ]


# --- costanti e orologio iniettabile -------------------------------------------


def test_deadline_constants_are_the_declared_ones():
    assert ASK_DEADLINE_SECONDS == 150
    assert MIN_CALL_SECONDS == 1.0


def test_default_clock_is_time_monotonic_and_old_construction_still_works(monkeypatch):
    monkeypatch.setattr(gemini_module.settings, "ai_api_key", "test-key")
    monkeypatch.setattr(gemini_module.settings, "ai_model", "gemini-3.1-flash-lite")

    provider = GeminiProvider(client_factory=lambda: None)

    assert provider._clock is time.monotonic


# --- un errore del provider non viene ritentato e ha il tipo giusto -------------


@pytest.mark.parametrize(
    "class_name,status",
    [
        ("InternalServerError", 503),
        ("InternalServerError", 504),
        ("InternalServerError", 500),
        ("RateLimitError", 429),
        ("RequestTimeoutLikeError", 408),
        ("APITimeoutError", None),
        ("APIConnectionError", None),
    ],
    ids=["503", "504", "500", "429", "408", "timeout", "connessione"],
)
def test_unavailable_errors_make_one_call_and_raise_unavailable(monkeypatch, caplog, class_name, status):
    def _respond(_n, _kwargs):
        raise _sdk_exc(class_name, status)

    provider, interactions, clock = _provider(monkeypatch, _respond, advance=0.5)
    caplog.set_level(logging.DEBUG)
    start = clock.now

    with pytest.raises(AIProviderUnavailable) as excinfo:
        provider.answer(_QUESTION, session=None)

    assert type(excinfo.value) is AIProviderUnavailable
    assert len(interactions.calls) == 1  # nessun secondo tentativo
    assert clock.now - start < 5  # pochi secondi di tempo finto
    # Mai il testo dell'eccezione, ne' nel messaggio d'errore ne' nel log; mai la domanda.
    assert _EXC_TEXT not in str(excinfo.value)
    assert excinfo.value.__cause__ is None
    warnings = _warnings(caplog)
    assert len(warnings) == 1
    assert class_name in warnings[0].getMessage()
    assert (str(status) in warnings[0].getMessage()) if status is not None else True
    assert warnings[0].exc_info is None
    assert _EXC_TEXT not in caplog.text
    assert "xyzzy-7731" not in caplog.text


@pytest.mark.parametrize(
    "class_name,status",
    [("BadRequestError", 400), ("AuthenticationError", 401), ("ConnectionError", None), ("AttributeError", None)],
    ids=["400", "401", "classe-sconosciuta-senza-stato", "forma-inattesa"],
)
def test_other_errors_are_a_generic_provider_error_not_unavailable(monkeypatch, class_name, status):
    def _respond(_n, _kwargs):
        raise _sdk_exc(class_name, status)

    provider, interactions, _clock = _provider(monkeypatch, _respond)

    with pytest.raises(AIProviderError) as excinfo:
        provider.answer(_QUESTION, session=None)

    assert type(excinfo.value) is AIProviderError  # ne' Unavailable, ne' Deadline, ne' NotConfigured
    assert str(excinfo.value) == "chiamata al provider Gemini fallita o risposta in forma inattesa"
    assert _EXC_TEXT not in str(excinfo.value)
    assert len(interactions.calls) == 1


# --- scadenza globale ------------------------------------------------------------


def test_timeout_with_shortened_call_timeout_is_deadline_not_unavailable(monkeypatch):
    # La prima chiamata lascia 20 s di residuo: la seconda parte con timeout 20 (< 30) e va in
    # timeout -> la causa e' la scadenza globale (504), non il provider (503).
    def _respond(n, _kwargs):
        if n == 1:
            return _tool_interaction(n)
        raise _sdk_exc("APITimeoutError")

    provider, interactions, _clock = _provider(monkeypatch, _respond, advance=ASK_DEADLINE_SECONDS - 20.0)

    with _build_test_session()() as session:
        with pytest.raises(AIProviderDeadline) as excinfo:
            provider.answer(_QUESTION, session)

    assert type(excinfo.value) is AIProviderDeadline
    assert _EXC_TEXT not in str(excinfo.value)
    assert len(interactions.calls) == 2
    assert interactions.calls[1]["timeout"] == 20


def test_timeout_with_full_call_timeout_stays_unavailable(monkeypatch):
    # Timeout con `timeout == REQUEST_TIMEOUT_SECONDS`: e' il provider, resta Unavailable.
    def _respond(_n, _kwargs):
        raise _sdk_exc("APITimeoutError")

    provider, interactions, _clock = _provider(monkeypatch, _respond)

    with pytest.raises(AIProviderUnavailable) as excinfo:
        provider.answer(_QUESTION, session=None)

    assert type(excinfo.value) is AIProviderUnavailable
    assert interactions.calls[0]["timeout"] == GeminiProvider.REQUEST_TIMEOUT_SECONDS


def test_slow_calls_end_with_deadline_and_every_timeout_is_min_of_30_and_remaining(monkeypatch):
    # Ogni chiamata "dura" 45 s di tempo finto: la quinta non parte (residuo negativo).
    provider, interactions, clock = _provider(monkeypatch, lambda n, _k: _tool_interaction(n), advance=45.0)
    start = clock.now
    deadline = start + ASK_DEADLINE_SECONDS

    with _build_test_session()() as session:
        with pytest.raises(AIProviderDeadline) as excinfo:
            provider.answer(_QUESTION, session)

    assert type(excinfo.value) is AIProviderDeadline
    assert _QUESTION not in str(excinfo.value)
    timeouts = [call["timeout"] for call in interactions.calls]
    assert timeouts == [30, 30, 30, 15]
    for started, call in zip(interactions.started_at, interactions.calls):
        remaining = deadline - started
        assert remaining >= MIN_CALL_SECONDS  # nessuna chiamata parte con residuo sotto il minimo
        assert call["timeout"] == min(GeminiProvider.REQUEST_TIMEOUT_SECONDS, remaining)
    # L'ultima chiamata e' partita entro la scadenza globale.
    assert interactions.started_at[-1] < deadline


def test_no_call_starts_with_remaining_below_the_minimum(monkeypatch):
    # La prima chiamata lascia 0.5 s di residuo (< MIN_CALL_SECONDS): la seconda non parte.
    provider, interactions, _clock = _provider(
        monkeypatch, lambda n, _k: _tool_interaction(n), advance=ASK_DEADLINE_SECONDS - 0.5
    )

    with _build_test_session()() as session:
        with pytest.raises(AIProviderDeadline):
            provider.answer(_QUESTION, session)

    assert len(interactions.calls) == 1


def test_cap_with_exhausted_deadline_answers_with_fallback_and_makes_no_final_call(monkeypatch):
    # 30 s per chiamata: dopo le 5 chiamate del loop il residuo e' 0 -> niente chiamata finale.
    provider, interactions, _clock = _provider(monkeypatch, lambda n, _k: _tool_interaction(n), advance=30.0)

    with _build_test_session()() as session:
        result = provider.answer(_QUESTION, session)

    assert isinstance(result, AIAnswer)
    assert result.text == GeminiProvider.FALLBACK_TEXT
    assert result.text.strip()
    assert result.truncated is True
    assert len(result.tool_calls) == _CAP
    assert len(interactions.calls) == _CAP  # nessuna chiamata finale
    assert all("tools" in call for call in interactions.calls)
    assert [call["timeout"] for call in interactions.calls] == [30] * _CAP


def test_final_call_gets_the_remaining_time_as_timeout(monkeypatch):
    # 28 s per chiamata: dopo 5 chiamate restano 10 s -> la finale parte con timeout 10.
    def _respond(n, _kwargs):
        return _tool_interaction(n) if n <= _CAP else _text_interaction("riepilogo sui dati raccolti")

    provider, interactions, _clock = _provider(monkeypatch, _respond, advance=28.0)

    with _build_test_session()() as session:
        result = provider.answer(_QUESTION, session)

    assert result.text == "riepilogo sui dati raccolti"
    assert result.truncated is True
    assert len(interactions.calls) == _CAP + 1
    final = interactions.calls[-1]
    assert "tools" not in final
    assert final["timeout"] == 10
    assert [call["timeout"] for call in interactions.calls[:-1]] == [30] * _CAP


@pytest.mark.parametrize(
    "class_name,status",
    [("InternalServerError", 503), ("RateLimitError", 429), ("APITimeoutError", None), ("BadRequestError", 400)],
    ids=["503", "429", "timeout", "400"],
)
def test_cap_with_time_left_and_failing_final_call_falls_back(monkeypatch, caplog, class_name, status):
    # La chiamata finale resta un caso a parte: QUALSIASI suo errore degrada a FALLBACK_TEXT.
    def _respond(n, _kwargs):
        if n <= _CAP:
            return _tool_interaction(n)
        raise _sdk_exc(class_name, status)

    provider, interactions, _clock = _provider(monkeypatch, _respond)
    caplog.set_level(logging.DEBUG)

    with _build_test_session()() as session:
        result = provider.answer(_QUESTION, session)

    assert result.text == GeminiProvider.FALLBACK_TEXT
    assert result.truncated is True
    assert len(result.tool_calls) == _CAP
    assert len(interactions.calls) == _CAP + 1
    warnings = _warnings(caplog)
    assert len(warnings) == 1
    assert class_name in warnings[0].getMessage()
    assert _EXC_TEXT not in caplog.text
    assert "xyzzy-7731" not in caplog.text


def test_healthy_question_is_unaffected_by_the_deadline(monkeypatch):
    provider, interactions, _clock = _provider(
        monkeypatch,
        lambda n, _k: _tool_interaction(n) if n == 1 else _text_interaction("risposta"),
        advance=2.0,
    )

    with _build_test_session()() as session:
        result = provider.answer("quanti conti ho?", session)

    assert result.text == "risposta"
    assert result.truncated is False
    assert [call["timeout"] for call in interactions.calls] == [30, 30]


# --- client costruito dall'adapter: un solo tentativo ----------------------------


def test_default_client_is_built_with_a_single_attempt_options(monkeypatch):
    # Spia su `genai.Client`: nessuna rete e nessun attributo privato dell'SDK.
    from google import genai

    monkeypatch.setattr(gemini_module.settings, "ai_api_key", "chiave-finta-non-reale")
    captured: dict = {}

    class _SpyClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(genai, "Client", _SpyClient)

    GeminiProvider._build_default_client()

    assert captured["api_key"] == "chiave-finta-non-reale"
    retry = captured["http_options"].retry_options
    assert retry.attempts == 1
    assert retry.http_status_codes == [999]


def test_real_default_client_carries_the_retry_options(monkeypatch):
    # Client vero dell'SDK (nessuna chiamata di rete alla costruzione), chiave finta.
    monkeypatch.setattr(gemini_module.settings, "ai_api_key", "chiave-finta-non-reale")

    client = GeminiProvider._build_default_client()

    retry = client._api_client._http_options.retry_options
    assert retry.http_status_codes == [999]
    assert retry.attempts == 1


# --- router: messaggi fissi, nessuna persistenza dopo un errore -------------------


class _ErrorProvider(AIProvider):
    def __init__(self):
        self.error: Exception | None = None

    def answer(self, question, session, history=None):
        if self.error is not None:
            raise self.error
        return AIAnswer(text=f"risposta a {question}", tool_calls=[], truncated=False)


@pytest.fixture
def env():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, future=True)

    def override_get_session():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    fake = _ErrorProvider()
    app = FastAPI()
    app.include_router(ai_router.router)
    app.dependency_overrides[get_session] = override_get_session
    app.dependency_overrides[ai_router.get_ai_provider] = lambda: fake
    return TestClient(app), fake, Session


def _count(Session, model):
    with Session() as s:
        return s.execute(select(func.count()).select_from(model)).scalar_one()


_UNAVAILABLE_DETAIL = "Servizio AI momentaneamente non disponibile, riprova tra poco."
_DEADLINE_DETAIL = (
    "La domanda ha superato il tempo massimo di attesa: riprova, anche con una richiesta più stretta."
)
_NOT_CONFIGURED_DETAIL = "layer AI non configurato: imposta AI_PROVIDER, AI_API_KEY, AI_MODEL in .env"
_SENTINEL = "SENTINELLA-KEY-T8C-5d1e7b"


@pytest.mark.parametrize(
    "make_error,status,detail",
    [
        (lambda t: AIProviderUnavailable(t), 503, _UNAVAILABLE_DETAIL),
        (lambda t: AIProviderDeadline(t), 504, _DEADLINE_DETAIL),
        (lambda t: AIProviderNotConfigured(t), 400, _NOT_CONFIGURED_DETAIL),
    ],
    ids=["503", "504", "400"],
)
def test_router_maps_typed_errors_to_fixed_messages_and_persists_nothing(
    env, monkeypatch, make_error, status, detail
):
    monkeypatch.setattr(settings, "ai_api_key", _SENTINEL)
    client, fake, Session = env
    error_text = f"{_EXC_TEXT} key={_SENTINEL}"

    # Nuova sessione: niente viene salvato.
    fake.error = make_error(error_text)
    resp = client.post("/ai/query", json={"question": "q"})
    assert resp.status_code == status
    assert resp.json()["detail"] == detail
    assert _EXC_TEXT not in resp.text
    assert _SENTINEL not in resp.text
    assert _count(Session, ChatSession) == 0
    assert _count(Session, ChatMessage) == 0

    # Sessione esistente: restano esattamente i due messaggi del turno riuscito.
    fake.error = None
    sid = client.post("/ai/query", json={"question": "ok"}).json()["session_id"]
    fake.error = make_error(error_text)
    resp = client.post("/ai/query", json={"question": "q2", "session_id": sid})
    assert resp.status_code == status
    assert resp.json()["detail"] == detail
    assert _EXC_TEXT not in resp.text
    assert _SENTINEL not in resp.text
    assert _count(Session, ChatSession) == 1
    assert _count(Session, ChatMessage) == 2


@pytest.mark.parametrize("second_answers", [True, False], ids=["ripiego", "tutti-in-timeout"])
def test_query_in_auto_with_timeouts_over_http(env, monkeypatch, second_answers):
    # Adapter vero su client finto: il primo modello va in timeout.
    first, second = AUTO_CHAIN

    def _respond(_n, kwargs):
        if second_answers and kwargs["model"] == second:
            return _text_interaction("risposta dal secondo")
        raise _sdk_exc("APITimeoutError")

    provider, interactions, _clock = _provider(monkeypatch, _respond)
    monkeypatch.setattr(gemini_module.settings, "ai_model", AUTO_MODEL)
    client, _fake, Session = env
    client.app.dependency_overrides[ai_router.get_ai_provider] = lambda: provider

    resp = client.post("/ai/query", json={"question": "q"})

    assert [c["model"] for c in interactions.calls] == [first, second]
    assert _EXC_TEXT not in resp.text
    if second_answers:
        assert resp.status_code == 200
        assert resp.json()["model"] == second
    else:
        assert resp.status_code == 504
        assert resp.json()["detail"] == _DEADLINE_DETAIL
        assert _count(Session, ChatSession) == 0
        assert _count(Session, ChatMessage) == 0


def test_router_generic_provider_error_stays_502_with_redacted_text(env, monkeypatch):
    monkeypatch.setattr(settings, "ai_api_key", _SENTINEL)
    client, fake, Session = env
    fake.error = AIProviderError(f"{_EXC_TEXT} key={_SENTINEL}")

    resp = client.post("/ai/query", json={"question": "q"})

    assert resp.status_code == 502
    assert _EXC_TEXT in resp.json()["detail"]  # il ramo generico resta com'era (altri provider)
    assert _SENTINEL not in resp.text
    assert "<ai_api_key>" in resp.json()["detail"]
    assert _count(Session, ChatSession) == 0
    assert _count(Session, ChatMessage) == 0

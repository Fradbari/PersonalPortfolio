"""Test di T8e, parte catena `auto` (ADR-0040 p.12): passaggio al modello successivo solo sulla
prima chiamata e solo per 503/429/modello non trovato, un solo tentativo per modello, scadenza
globale unica, campo `model` della risposta.

Nessuna rete, nessun `sleep`: client Gemini finto con orologio finto (stesso schema di
`test_ai_timing.py`). Le classi d'eccezione dell'SDK si ricreano con lo stesso NOME e lo stesso
`status_code`, perche' l'adapter classifica per nome e stato. Unico mock ammesso: il client esterno."""
from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.ai.providers.gemini as gemini_module
from app.ai.models import AUTO_CHAIN, AUTO_MODEL, MODEL_ALLOWLIST
from app.ai.provider import AIAnswer, AIProvider, AIProviderDeadline, AIProviderError, AIProviderUnavailable
from app.ai.providers.gemini import ASK_DEADLINE_SECONDS, GeminiProvider
from app.db import Base, get_session
from app.routers import ai as ai_router

_QUESTION = "domanda-distintiva-xyzzy-7731: quanto ho speso?"
_EXC_TEXT = "TESTO-ECCEZIONE-DISTINTIVO-qwerty-4242"
_FIRST, _SECOND = AUTO_CHAIN


class _FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class _Interactions:
    def __init__(self, clock: _FakeClock, respond, advance: float = 0.0):
        self._clock = clock
        self._respond = respond
        self._advance = advance
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        self._clock.now += self._advance
        return self._respond(len(self.calls), kwargs)

    @property
    def models(self) -> list[str]:
        return [c["model"] for c in self.calls]


class _Client:
    def __init__(self, interactions: _Interactions):
        self.interactions = interactions


def _sdk_exc(class_name: str, status_code: int | None = None) -> Exception:
    exc = type(class_name, (Exception,), {})(_EXC_TEXT)
    if status_code is not None:
        exc.status_code = status_code
    return exc


def _text(text: str = "ok"):
    return SimpleNamespace(id="i-final", output_text=text, steps=[])


def _tool(n: int):
    step = SimpleNamespace(type="function_call", name="get_accounts", arguments={}, id=f"call-{n}")
    return SimpleNamespace(id=f"i-{n}", output_text="", steps=[step])


def _provider(monkeypatch, respond, advance: float = 0.0, model: str = AUTO_MODEL):
    monkeypatch.setattr(gemini_module.settings, "ai_api_key", "test-key")
    monkeypatch.setattr(gemini_module.settings, "ai_model", model)
    clock = _FakeClock()
    interactions = _Interactions(clock, respond, advance)
    provider = GeminiProvider(client_factory=lambda: _Client(interactions), clock=clock)
    return provider, interactions, clock


def _by_model(table: dict):
    """`respond` che decide in base al modello: valore = eccezione (sollevata) o interazione."""

    def respond(n, kwargs):
        outcome = table[kwargs["model"]]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return respond


# --- costanti -----------------------------------------------------------------


def test_auto_chain_is_an_ordered_subset_of_the_allowlist():
    assert len(AUTO_CHAIN) == len(set(AUTO_CHAIN)) >= 2
    assert set(AUTO_CHAIN) <= set(MODEL_ALLOWLIST)
    # Un Flash-Lite in fondo (quota giornaliera piu' alta), mai Pro/2.5/-latest.
    assert "flash-lite" in AUTO_CHAIN[-1]
    for name in MODEL_ALLOWLIST:
        assert not any(bad in name for bad in ("2.5", "-latest", "pro", "gemini-4", "customtools"))


# --- passaggio al modello successivo ------------------------------------------


@pytest.mark.parametrize(
    "class_name,status",
    [
        ("InternalServerError", 503),
        ("InternalServerError", 500),
        ("RateLimitError", 429),
        ("NotFoundError", 404),
    ],
)
def test_first_call_failure_moves_to_the_next_model(monkeypatch, class_name, status):
    provider, interactions, _ = _provider(
        monkeypatch, _by_model({_FIRST: _sdk_exc(class_name, status), _SECOND: _text("risposta")})
    )

    result = provider.answer(_QUESTION, None)

    assert result.text == "risposta"
    assert result.model == _SECOND
    assert interactions.models == [_FIRST, _SECOND]  # un tentativo per modello


@pytest.mark.parametrize(
    "class_name,status,expected",
    [
        ("InternalServerError", 504, AIProviderUnavailable),
        ("APIConnectionError", None, AIProviderUnavailable),
        ("BadRequestError", 400, AIProviderError),
        ("AuthenticationError", 401, AIProviderError),
        ("PermissionDeniedError", 403, AIProviderError),
    ],
)
def test_no_fallback_for_504_connection_or_client_errors(monkeypatch, class_name, status, expected):
    provider, interactions, _ = _provider(
        monkeypatch, _by_model({_FIRST: _sdk_exc(class_name, status), _SECOND: _text()})
    )

    with pytest.raises(AIProviderError) as excinfo:
        provider.answer(_QUESTION, None)

    assert type(excinfo.value) is expected  # classificazione invariata (review T8e M4)
    assert interactions.models == [_FIRST]  # nessun secondo modello, nessun secondo giro
    assert _EXC_TEXT not in str(excinfo.value)


def test_unexpected_response_shape_on_first_call_does_not_fall_back(monkeypatch):
    broken = SimpleNamespace(id="x", output_text="", steps=[SimpleNamespace(type="function_call")])
    provider, interactions, _ = _provider(monkeypatch, _by_model({_FIRST: broken, _SECOND: _text()}))

    with pytest.raises(AIProviderError) as excinfo:
        provider.answer(_QUESTION, None)

    assert type(excinfo.value) is AIProviderError
    assert interactions.models == [_FIRST]


def test_no_fallback_after_a_successful_first_step(monkeypatch):
    def respond(n, kwargs):
        if n == 1:
            return _tool(1)
        raise _sdk_exc("InternalServerError", 503)  # il secondo passo fallisce

    provider, interactions, _ = _provider(monkeypatch, respond)

    with pytest.raises(AIProviderUnavailable):
        provider.answer(_QUESTION, None)

    assert interactions.models == [_FIRST, _FIRST]  # resta sul modello del primo passo


def test_whole_loop_stays_on_the_model_that_answered_the_first_call(monkeypatch):
    def respond(n, kwargs):
        if kwargs["model"] == _FIRST:
            raise _sdk_exc("InternalServerError", 503)
        return _tool(n) if n < 4 else _text("fine")

    provider, interactions, _ = _provider(monkeypatch, respond)

    result = provider.answer(_QUESTION, None)

    assert result.model == _SECOND
    assert interactions.models == [_FIRST, _SECOND, _SECOND, _SECOND]
    # `previous_interaction_id` mai presente sulla prima chiamata ne' trasferito fra modelli.
    assert "previous_interaction_id" not in interactions.calls[1]
    assert interactions.calls[2]["previous_interaction_id"] == "i-2"


def test_final_forced_call_uses_the_model_that_answered(monkeypatch):
    cap = GeminiProvider.MAX_ITERATIONS

    def respond(n, kwargs):
        if n == 1:
            raise _sdk_exc("RateLimitError", 429)
        return _text("riepilogo") if n == cap + 2 else _tool(n)

    provider, interactions, _ = _provider(monkeypatch, respond)

    result = provider.answer(_QUESTION, None)

    assert result.truncated is True
    assert result.model == _SECOND
    assert set(interactions.models[1:]) == {_SECOND}


def test_all_models_failing_gives_the_fixed_unavailable_error_without_text(monkeypatch, caplog):
    provider, interactions, _ = _provider(
        monkeypatch,
        _by_model(
            {
                _FIRST: _sdk_exc("InternalServerError", 503),
                _SECOND: _sdk_exc("RateLimitError", 429),
            }
        ),
    )
    caplog.set_level(logging.DEBUG)

    with pytest.raises(AIProviderUnavailable) as excinfo:
        provider.answer(_QUESTION, None)

    assert interactions.models == [_FIRST, _SECOND]
    assert _EXC_TEXT not in str(excinfo.value)
    assert excinfo.value.__cause__ is None
    assert _EXC_TEXT not in caplog.text
    assert _QUESTION not in caplog.text


def test_chain_exhausted_with_a_404_last_gives_the_fixed_unavailable_error(monkeypatch):
    """Review T8e I1: un 404 in coda (modello ritirato) dopo un 503 e' "tutti falliti", non generico."""
    provider, interactions, _ = _provider(
        monkeypatch,
        _by_model({_FIRST: _sdk_exc("InternalServerError", 503), _SECOND: _sdk_exc("NotFoundError", 404)}),
    )

    with pytest.raises(AIProviderError) as excinfo:
        provider.answer(_QUESTION, None)

    assert type(excinfo.value) is AIProviderUnavailable
    assert interactions.models == [_FIRST, _SECOND]
    assert excinfo.value.__cause__ is None


def test_explicit_model_404_stays_generic(monkeypatch):
    """Senza catena il 404 non cambia: errore generico, nessun ripiego ne' riclassificazione."""
    provider, interactions, _ = _provider(
        monkeypatch, _by_model({"gemini-explicit": _sdk_exc("NotFoundError", 404)}), model="gemini-explicit"
    )

    with pytest.raises(AIProviderError) as excinfo:
        provider.answer(_QUESTION, None)

    assert type(excinfo.value) is AIProviderError
    assert interactions.models == ["gemini-explicit"]


def test_fallback_log_has_only_class_status_and_model(monkeypatch, caplog):
    provider, _, _ = _provider(
        monkeypatch, _by_model({_FIRST: _sdk_exc("InternalServerError", 503), _SECOND: _text()})
    )
    caplog.set_level(logging.DEBUG)

    provider.answer(_QUESTION, None)

    messages = [r.getMessage() for r in caplog.records if r.name == gemini_module.__name__]
    assert any(_FIRST in m and "InternalServerError" in m and "503" in m for m in messages)
    assert _EXC_TEXT not in caplog.text
    assert _QUESTION not in caplog.text


# --- scadenza globale unica lungo la catena -------------------------------------


def test_deadline_is_shared_by_the_whole_chain(monkeypatch):
    """Il primo modello consuma 149 s (503 lento): al secondo ne restano 1, `timeout` = residuo."""

    def respond(n, kwargs):
        if n == 1:
            raise _sdk_exc("InternalServerError", 503)
        return _text("ok")

    provider, interactions, clock = _provider(monkeypatch, respond, advance=149.0)

    provider.answer(_QUESTION, None)

    assert interactions.calls[0]["timeout"] == GeminiProvider.AUTO_CALL_TIMEOUT_SECONDS
    assert interactions.calls[1]["timeout"] == pytest.approx(ASK_DEADLINE_SECONDS - 149.0)


def test_deadline_exhausted_along_the_chain_raises_deadline_without_calling_next_model(monkeypatch):
    def respond(n, kwargs):
        raise _sdk_exc("InternalServerError", 503)

    provider, interactions, _ = _provider(monkeypatch, respond, advance=ASK_DEADLINE_SECONDS)

    with pytest.raises(AIProviderDeadline):
        provider.answer(_QUESTION, None)

    assert interactions.models == [_FIRST]  # il secondo non parte: residuo 0


def test_timeout_shortened_by_the_deadline_is_504_not_a_fallback(monkeypatch):
    def respond(n, kwargs):
        if n == 1:
            raise _sdk_exc("InternalServerError", 503)
        raise _sdk_exc("APITimeoutError")

    provider, interactions, _ = _provider(monkeypatch, respond, advance=140.0)

    with pytest.raises(AIProviderDeadline):
        provider.answer(_QUESTION, None)

    assert interactions.models == [_FIRST, _SECOND]


# --- timeout nella catena `auto` --------------------------------------------------


def test_auto_timeout_on_the_first_model_moves_to_the_second(monkeypatch):
    provider, interactions, _ = _provider(
        monkeypatch, _by_model({_FIRST: _sdk_exc("APITimeoutError"), _SECOND: _text("risposta")}), advance=20.0
    )

    result = provider.answer(_QUESTION, None)

    assert (result.text, result.model) == ("risposta", _SECOND)
    assert interactions.models == [_FIRST, _SECOND]
    assert [c["timeout"] for c in interactions.calls] == [20, 30]


def test_auto_all_models_timing_out_is_a_deadline_without_exception_text(monkeypatch, caplog):
    provider, interactions, clock = _provider(
        monkeypatch, _by_model({_FIRST: _sdk_exc("APITimeoutError"), _SECOND: _sdk_exc("APITimeoutError")})
    )
    # Ogni chiamata dura quanto il suo timeout.
    create = interactions.create

    def slow_create(**kwargs):
        clock.now += kwargs["timeout"]
        return create(**kwargs)

    interactions.create = slow_create
    start = clock.now
    caplog.set_level(logging.DEBUG)

    with pytest.raises(AIProviderDeadline) as excinfo:
        provider.answer(_QUESTION, None)

    assert interactions.models == [_FIRST, _SECOND]
    assert clock.now - start <= ASK_DEADLINE_SECONDS
    assert _EXC_TEXT not in str(excinfo.value)
    assert excinfo.value.__cause__ is None
    assert _EXC_TEXT not in caplog.text
    assert _QUESTION not in caplog.text


def test_auto_with_a_single_model_chain_timing_out_is_a_deadline(monkeypatch):
    provider, interactions, _ = _provider(monkeypatch, _by_model({_FIRST: _sdk_exc("APITimeoutError")}))
    monkeypatch.setattr(provider, "_auto_chain", lambda client: (_FIRST,))

    with pytest.raises(AIProviderDeadline):
        provider.answer(_QUESTION, None)

    assert interactions.models == [_FIRST]
    assert interactions.calls[0]["timeout"] == GeminiProvider.REQUEST_TIMEOUT_SECONDS


def test_auto_timeout_on_the_second_step_does_not_fall_back(monkeypatch):
    def respond(n, kwargs):
        if n == 1:
            return _tool(1)
        raise _sdk_exc("APITimeoutError")

    provider, interactions, _ = _provider(monkeypatch, respond)

    with pytest.raises(AIProviderUnavailable):
        provider.answer(_QUESTION, None)

    assert interactions.models == [_FIRST, _FIRST]
    assert [c["timeout"] for c in interactions.calls] == [20, 30]


# --- modello esplicito: nessuna catena --------------------------------------------


def test_explicit_model_has_no_chain_and_reports_itself(monkeypatch):
    provider, interactions, _ = _provider(
        monkeypatch, lambda n, kw: _text("ok"), model="gemini-explicit"
    )

    result = provider.answer(_QUESTION, None)

    assert interactions.models == ["gemini-explicit"]
    assert result.model == "gemini-explicit"


def test_explicit_model_failing_with_503_does_not_try_another(monkeypatch):
    def respond(n, kwargs):
        raise _sdk_exc("InternalServerError", 503)

    provider, interactions, _ = _provider(monkeypatch, respond, model="gemini-explicit")

    with pytest.raises(AIProviderUnavailable):
        provider.answer(_QUESTION, None)

    assert interactions.models == ["gemini-explicit"]


def test_auto_is_read_at_every_question(monkeypatch):
    provider, interactions, _ = _provider(monkeypatch, lambda n, kw: _text("ok"), model="gemini-explicit")
    provider.answer(_QUESTION, None)
    monkeypatch.setattr(gemini_module.settings, "ai_model", AUTO_MODEL)

    provider.answer(_QUESTION, None)

    assert interactions.models == ["gemini-explicit", _FIRST]


# --- campo `model` della risposta HTTP --------------------------------------------


class _AnsweringProvider(AIProvider):
    def __init__(self, model: str | None):
        self._model = model

    def answer(self, question, session, history=None):
        return AIAnswer(text="risposta", model=self._model)


def _client_with(provider: AIProvider):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, future=True)

    def get_test_session():
        with factory() as s:
            yield s

    app = FastAPI()
    app.include_router(ai_router.router)
    app.dependency_overrides[ai_router.get_ai_provider] = lambda: provider
    app.dependency_overrides[get_session] = get_test_session
    return TestClient(app), factory


def test_query_response_carries_the_model_that_answered_and_does_not_persist_it():
    client, factory = _client_with(_AnsweringProvider(_SECOND))

    resp = client.post("/ai/query", json={"question": "ciao"})

    assert resp.status_code == 200
    assert resp.json()["model"] == _SECOND
    sid = resp.json()["session_id"]
    detail = client.get(f"/ai/sessions/{sid}").json()
    assert all("model" not in m for m in detail["messages"])


def test_query_response_model_is_null_for_a_provider_that_does_not_say():
    client, _ = _client_with(_AnsweringProvider(None))

    resp = client.post("/ai/query", json={"question": "ciao"})

    assert resp.status_code == 200
    assert resp.json()["model"] is None

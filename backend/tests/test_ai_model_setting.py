"""Test di T8d, parte impostazione (ADR-0040 p.11, nota ADR-0027): la chiave `ai_model` in
whitelist e la sua lettura a ogni domanda nell'adapter Gemini.

Nessuna rete, nessun `sleep`: il client Gemini e' un fake che registra i kwargs di ogni chiamata
(l'unico mock ammesso e' il provider/client esterno, ADR-0018 p.7); DB e tool registry reali."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.ai.provider as provider_module
import app.ai.providers.gemini as gemini_module
from app.ai.models import MODEL_ALLOWLIST
from app.ai.providers.gemini import GeminiProvider
from app.db import Base, get_session
from app.models import Settings
from app.routers import ai as ai_router
from app.routers import settings as settings_router
from app.services.settings import WHITELIST, get_effective, validate_ai_model

_ENV_MODEL = "gemini-env-model"
_DB_MODEL = "gemini-db-model-2.5"
_FIXED_422 = (
    "Nome del modello non valido: usa lettere, cifre, punto e trattino "
    "(da 1 a 64 caratteri, il primo lettera o cifra)."
)


# --- infrastruttura finta -------------------------------------------------------


def _build_test_session_maker():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, future=True)


class _Interactions:
    def __init__(self, respond):
        self._respond = respond
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self._respond(len(self.calls))


class _Client:
    def __init__(self, interactions: _Interactions):
        self.interactions = interactions


def _text(n: int):
    return SimpleNamespace(id=f"interaction-{n}", output_text="risposta", steps=[])


def _tool(n: int):
    step = SimpleNamespace(type="function_call", name="get_accounts", arguments={}, id=f"call-{n}")
    return SimpleNamespace(id=f"interaction-{n}", output_text="", steps=[step])


def _provider(monkeypatch, respond=_text):
    monkeypatch.setattr(gemini_module.settings, "ai_api_key", "test-key")
    monkeypatch.setattr(gemini_module.settings, "ai_model", _ENV_MODEL)
    interactions = _Interactions(respond)
    provider = GeminiProvider(client_factory=lambda: _Client(interactions))
    return provider, interactions


# --- voce di whitelist ----------------------------------------------------------


def test_ai_model_whitelist_entry_shape():
    spec = WHITELIST["ai_model"]

    assert spec["type"] is str
    assert spec["default"] is None
    assert spec["env_attr"] == "ai_model"
    assert spec["applies_when"] == "immediato, dalla domanda successiva"
    assert spec["validate"] is validate_ai_model


# T8e (ADR-0040 p.12), eccezione dichiarata: la scrittura accetta solo `auto` e i nomi dell'allowlist
# (prima: qualunque nome ben formato; il rifiuto dei nomi fuori elenco e' in test_ai_model_allowlist.py).
@pytest.mark.parametrize("name", ["auto", *MODEL_ALLOWLIST])
def test_validate_ai_model_accepts_valid_names(name):
    assert validate_ai_model(name) == name


@pytest.mark.parametrize(
    "value",
    [
        "", " ", "a b", "a/b", "a;b", "models/gemini", "-gemini", ".gemini", "a" * 65,
        "abc\n", "gémini", "a_b", None, 123, ["gemini"],
    ],
)
def test_validate_ai_model_rejects_with_fixed_message(value):
    with pytest.raises(ValueError) as excinfo:
        validate_ai_model(value)

    assert str(excinfo.value) == _FIXED_422


# --- precedenza DB > AI_MODEL > default, e lettura a ogni domanda ---------------


def test_effective_model_is_env_when_db_has_no_row(monkeypatch):
    monkeypatch.setattr(gemini_module.settings, "ai_model", _ENV_MODEL)
    Session = _build_test_session_maker()

    with Session() as session:
        assert get_effective("ai_model", session) == (_ENV_MODEL, "env")


def test_db_row_overrides_env_model_from_the_next_question(monkeypatch):
    provider, interactions = _provider(monkeypatch)
    Session = _build_test_session_maker()

    with Session() as session:
        provider.answer("ciao", session)
        session.add(Settings(key="ai_model", value=_DB_MODEL))
        session.commit()
        provider.answer("ciao", session)

    assert [call["model"] for call in interactions.calls] == [_ENV_MODEL, _DB_MODEL]


def test_model_change_applies_to_next_question_without_recreating_provider(monkeypatch):
    provider, interactions = _provider(monkeypatch)
    Session = _build_test_session_maker()

    with Session() as session:
        provider.answer("uno", session)
        session.add(Settings(key="ai_model", value="gemini-first"))
        session.commit()
        provider.answer("due", session)
        session.get(Settings, "ai_model").value = "gemini-second"
        session.commit()
        provider.answer("tre", session)

    assert [call["model"] for call in interactions.calls] == [_ENV_MODEL, "gemini-first", "gemini-second"]


def test_removing_the_db_row_returns_to_env_model(monkeypatch):
    provider, interactions = _provider(monkeypatch)
    Session = _build_test_session_maker()

    with Session() as session:
        session.add(Settings(key="ai_model", value=_DB_MODEL))
        session.commit()
        provider.answer("uno", session)
        session.delete(session.get(Settings, "ai_model"))
        session.commit()
        provider.answer("due", session)

    assert [call["model"] for call in interactions.calls] == [_DB_MODEL, _ENV_MODEL]


def test_empty_db_value_falls_back_to_constructor_model(monkeypatch):
    provider, interactions = _provider(monkeypatch)
    Session = _build_test_session_maker()

    with Session() as session:
        session.add(Settings(key="ai_model", value=""))
        session.commit()
        provider.answer("ciao", session)

    assert interactions.calls[0]["model"] == _ENV_MODEL


def test_session_none_reads_settings_ai_model_at_each_question(monkeypatch):
    provider, interactions = _provider(monkeypatch)

    provider.answer("uno", session=None)
    monkeypatch.setattr(gemini_module.settings, "ai_model", "gemini-changed-env")
    provider.answer("due", session=None)

    assert [call["model"] for call in interactions.calls] == [_ENV_MODEL, "gemini-changed-env"]


def test_session_none_with_emptied_env_falls_back_to_constructor_model(monkeypatch):
    provider, interactions = _provider(monkeypatch)

    monkeypatch.setattr(gemini_module.settings, "ai_model", "")
    provider.answer("uno", session=None)

    assert interactions.calls[0]["model"] == _ENV_MODEL


def test_same_model_for_every_call_of_a_question_including_final_one(monkeypatch):
    cap = GeminiProvider.MAX_ITERATIONS
    provider, interactions = _provider(monkeypatch, respond=lambda n: _tool(n) if n <= cap else _text(n))
    Session = _build_test_session_maker()

    with Session() as session:
        session.add(Settings(key="ai_model", value=_DB_MODEL))
        session.commit()
        result = provider.answer("domanda lunga", session)

    assert result.truncated is True
    assert len(interactions.calls) == cap + 1  # 5 iterazioni + la chiamata finale forzata
    assert {call["model"] for call in interactions.calls} == {_DB_MODEL}


# --- PUT /settings con ai_model -------------------------------------------------


class _CountingProvider(provider_module.AIProvider):
    """Provider finto che registra ogni chiamata: in scrittura delle impostazioni non deve
    essere mai interpellato."""

    def __init__(self):
        self.calls: list[str] = []

    def answer(self, question, session, history=None):
        self.calls.append("answer")
        raise AssertionError("answer non deve essere chiamato")

    def list_models(self):
        self.calls.append("list_models")
        return ["gemini-x"]


def _build_settings_app(monkeypatch):
    Session = _build_test_session_maker()

    def override_get_session():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    provider_calls: list[str] = []
    counting = _CountingProvider()

    def forbidden(*args, **kwargs):
        provider_calls.append("build")
        raise AssertionError("nessun client/provider deve nascere in scrittura delle impostazioni")

    monkeypatch.setattr(GeminiProvider, "_build_default_client", staticmethod(forbidden))
    monkeypatch.setattr(provider_module, "get_provider", forbidden)
    monkeypatch.setattr(ai_router, "get_provider", forbidden)

    app = FastAPI()
    app.include_router(settings_router.router)
    app.include_router(ai_router.router)
    app.dependency_overrides[get_session] = override_get_session
    app.dependency_overrides[ai_router.get_ai_provider] = lambda: counting
    return TestClient(app), counting, provider_calls


def _ai_model_item(resp):
    return next(item for item in resp.json()["settings"] if item["key"] == "ai_model")


def test_get_settings_lists_ai_model_from_env_first(monkeypatch):
    monkeypatch.setattr(gemini_module.settings, "ai_model", _ENV_MODEL)
    client, _, _ = _build_settings_app(monkeypatch)

    item = _ai_model_item(client.get("/settings"))

    assert item["value"] == _ENV_MODEL
    assert item["source"] == "env"
    assert item["applies_when"] == "immediato, dalla domanda successiva"


@pytest.mark.parametrize("name", ["auto", *MODEL_ALLOWLIST])  # T8e: eccezione dichiarata (era: nomi arbitrari)
def test_put_valid_ai_model_returns_200_and_source_db(monkeypatch, name):
    client, counting, provider_calls = _build_settings_app(monkeypatch)

    resp = client.put("/settings", json={"ai_model": name})

    assert resp.status_code == 200
    item = _ai_model_item(resp)
    assert item["value"] == name
    assert item["source"] == "db"
    # Nessuna chiamata al provider in scrittura (ne' elenco ne' costruzione).
    assert counting.calls == []
    assert provider_calls == []


@pytest.mark.parametrize(
    "bad",
    ["evil value", "evil/value", "evil;value", "", "a" * 65, "-evil", "evil\n", 123, None],
)
def test_put_invalid_ai_model_returns_422_with_fixed_message_and_writes_nothing(monkeypatch, bad):
    monkeypatch.setattr(gemini_module.settings, "ai_model", _ENV_MODEL)
    client, counting, provider_calls = _build_settings_app(monkeypatch)

    resp = client.put("/settings", json={"ai_model": bad})

    assert resp.status_code == 422
    assert resp.json() == {"detail": _FIXED_422}
    # Il valore inviato non ricompare mai nella risposta.
    for fragment in ("evil", "a" * 65):
        assert fragment not in resp.text
    # Nulla scritto: il valore effettivo e' ancora quello d'ambiente.
    item = _ai_model_item(client.get("/settings"))
    assert (item["value"], item["source"]) == (_ENV_MODEL, "env")
    assert counting.calls == []
    assert provider_calls == []


def test_invalid_ai_model_in_a_multi_key_put_writes_no_key_at_all(monkeypatch):
    client, _, _ = _build_settings_app(monkeypatch)

    resp = client.put("/settings", json={"theme": "dark", "ai_model": "bad name"})

    assert resp.status_code == 422
    theme = next(i for i in client.get("/settings").json()["settings"] if i["key"] == "theme")
    assert (theme["value"], theme["source"]) == ("system", "default")

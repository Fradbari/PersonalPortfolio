"""Test di T8e, parte elenco e validazione (ADR-0040 p.12): `GET /ai/models` = allowlist ∩ elenco
del provider; `ai_model` accetta `auto` e i nomi dell'allowlist, rifiuta in scrittura gli altri, ma un
valore gia' salvato fuori elenco resta in uso.

Nessuna rete: client Gemini finto con `models.list()` (stessa forma di `google.genai.types.Model`)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.ai.providers.gemini as gemini_module
from app.ai.models import AUTO_MODEL, MODEL_ALLOWLIST
from app.ai.providers.gemini import GeminiProvider
from app.db import Base, get_session
from app.models import Settings
from app.routers import ai as ai_router
from app.routers import settings as settings_router
from app.services.settings import _UNLISTED_AI_MODEL_MESSAGE, get_effective, validate_ai_model

_KEY = "SENTINELLA-CHIAVE-AI-9f3a7c"
_UNLISTED = "gemini-3.1-flash-lite"  # ben formato, default di produzione, fuori dall'allowlist
_LISTED_MESSAGE_PREFIX = "Nome del modello"


def _model(name: str):
    return SimpleNamespace(name=name, supported_actions=["generateContent"])


class _Models:
    def __init__(self, names):
        self._names = names

    def list(self, **kwargs):
        return iter([_model(n) for n in self._names])


class _Client:
    def __init__(self, names):
        self.models = _Models(names)


def _provider(monkeypatch, names) -> GeminiProvider:
    monkeypatch.setattr(gemini_module.settings, "ai_api_key", _KEY)
    monkeypatch.setattr(gemini_module.settings, "ai_model", _UNLISTED)
    return GeminiProvider(client_factory=lambda: _Client(names))


def _app(provider=None):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, future=True)

    def get_test_session():
        with factory() as s:
            yield s

    app = FastAPI()
    app.include_router(settings_router.router)
    app.include_router(ai_router.router)
    app.dependency_overrides[get_session] = get_test_session
    if provider is not None:
        app.dependency_overrides[ai_router.get_ai_provider] = lambda: provider
    return TestClient(app), factory


# --- allowlist -------------------------------------------------------------------


def test_the_allowlist_holds_exactly_the_probed_models_and_excludes_the_rest():
    assert set(MODEL_ALLOWLIST) == {"gemini-3.5-flash-lite", "gemini-3-flash-preview"}
    for name in MODEL_ALLOWLIST:
        assert "2.5" not in name and "-latest" not in name and "pro" not in name
        assert not name.startswith("gemini-4") and "customtools" not in name


# --- GET /ai/models = intersezione --------------------------------------------------


def test_list_models_is_the_intersection_with_the_allowlist_sorted(monkeypatch):
    provider = _provider(
        monkeypatch,
        [
            "models/gemini-3-flash-preview",
            "models/gemini-2.5-flash",  # fuori elenco
            "models/gemini-3.1-flash-lite",  # fuori elenco (sovraccarico alla sonda)
            "models/gemini-3.5-flash-lite",
            "models/gemini-3.5-flash-lite",  # doppione
            "models/gemini-3.5-pro",  # Pro
            "models/gemini-3.5-flash-image",  # non di testo
        ],
    )

    assert provider.list_models() == sorted(MODEL_ALLOWLIST)


def test_list_models_omits_an_allowlisted_model_the_provider_does_not_list(monkeypatch):
    provider = _provider(monkeypatch, ["models/gemini-3.5-flash-lite", "models/gemini-3.1-flash-lite"])

    assert provider.list_models() == ["gemini-3.5-flash-lite"]


def test_list_models_never_returns_an_unlisted_name_even_if_the_provider_lists_it(monkeypatch):
    provider = _provider(monkeypatch, ["models/gemini-2.5-pro", "models/gemini-4-flash"])

    assert provider.list_models() == []


def test_endpoint_returns_the_intersection_and_a_null_message(monkeypatch):
    provider = _provider(monkeypatch, ["models/gemini-3.5-flash-lite", "models/gemini-2.5-pro"])
    client, _ = _app(provider)

    resp = client.get("/ai/models")

    assert resp.status_code == 200
    # T8f (ADR-0040 p.13), eccezione dichiarata: la risposta guadagna `new_candidates` (qui vuoto: gli
    # altri nomi elencati non sono candidati). Il resto dell'aspettativa e' invariato.
    assert resp.json() == {"models": ["gemini-3.5-flash-lite"], "new_candidates": [], "message": None}
    assert _KEY not in resp.text


def test_endpoint_with_failing_listing_keeps_the_fixed_message(monkeypatch):
    class _Boom:
        def list(self, **kwargs):
            raise RuntimeError("TESTO-ECCEZIONE")

    monkeypatch.setattr(gemini_module.settings, "ai_api_key", _KEY)
    monkeypatch.setattr(gemini_module.settings, "ai_model", _UNLISTED)
    provider = GeminiProvider(client_factory=lambda: SimpleNamespace(models=_Boom()))
    client, _ = _app(provider)

    resp = client.get("/ai/models")

    assert resp.status_code == 200
    assert resp.json() == {
        "models": [],
        "new_candidates": [],  # T8f (ADR-0040 p.13): eccezione dichiarata, la risposta guadagna la chiave
        "message": "Elenco dei modelli non disponibile in questo momento.",
    }
    assert "TESTO-ECCEZIONE" not in resp.text


# --- validazione di `ai_model` -----------------------------------------------------


def test_validate_accepts_auto_always():
    assert validate_ai_model(AUTO_MODEL) == "auto"


@pytest.mark.parametrize(
    "name", [_UNLISTED, "gemini-3.8-flash", "gemini-2.5-pro", "gemini-3.5-pro", "Auto", "AUTO", "a", "gemini-explicit"]
)
def test_validate_rejects_a_well_formed_name_outside_the_allowlist(name):
    with pytest.raises(ValueError) as excinfo:
        validate_ai_model(name)

    # Ramo "fuori elenco" (non quello di formato: il regex accetta maiuscole e una lettera sola).
    assert str(excinfo.value) == _UNLISTED_AI_MODEL_MESSAGE
    assert str(excinfo.value).startswith(_LISTED_MESSAGE_PREFIX)  # il frontend attribuisce il 422 al campo
    assert "gemini" not in str(excinfo.value)  # il valore ricevuto non ricompare


@pytest.mark.parametrize("name", [_UNLISTED, "gemini-3.8-flash", "gemini-2.5-pro"])
def test_put_unlisted_model_is_422_with_a_fixed_message_and_writes_nothing(name):
    client, factory = _app()

    resp = client.put("/settings", json={"ai_model": name})

    assert resp.status_code == 422
    assert resp.json()["detail"].startswith(_LISTED_MESSAGE_PREFIX)
    assert name not in resp.text
    with factory() as s:
        assert s.get(Settings, "ai_model") is None


@pytest.mark.parametrize("name", ["auto", *MODEL_ALLOWLIST])
def test_put_auto_and_listed_models_are_saved(name):
    client, factory = _app()

    resp = client.put("/settings", json={"ai_model": name})

    assert resp.status_code == 200
    with factory() as s:
        assert get_effective("ai_model", s) == (name, "db")


def test_a_value_already_saved_outside_the_list_stays_effective_and_in_use(monkeypatch):
    """Es.: `gemini-3.8-flash` scelto prima di T8e. La validazione e' solo in scrittura."""
    client, factory = _app()
    with factory() as s:
        s.add(Settings(key="ai_model", value="gemini-3.8-flash"))
        s.commit()

    resp = client.get("/settings")

    item = next(i for i in resp.json()["settings"] if i["key"] == "ai_model")
    assert (item["value"], item["source"]) == ("gemini-3.8-flash", "db")
    with factory() as s:
        assert get_effective("ai_model", s) == ("gemini-3.8-flash", "db")


def test_saved_outside_value_is_used_as_is_by_the_adapter_without_a_chain(monkeypatch):
    seen: list[str] = []

    class _Interactions:
        def create(self, **kwargs):
            seen.append(kwargs["model"])
            return SimpleNamespace(id="i", output_text="ok", steps=[])

    monkeypatch.setattr(gemini_module.settings, "ai_api_key", _KEY)
    monkeypatch.setattr(gemini_module.settings, "ai_model", _UNLISTED)
    provider = GeminiProvider(client_factory=lambda: SimpleNamespace(interactions=_Interactions()))
    _, factory = _app()
    with factory() as s:
        s.add(Settings(key="ai_model", value="gemini-3.8-flash"))
        s.commit()
        provider.answer("ciao", s)

    assert seen == ["gemini-3.8-flash"]


def test_production_default_is_unchanged():
    from app.config import Settings as AppSettings

    assert AppSettings.model_fields["ai_model"].default == "gemini-3.1-flash-lite"

"""Test di T8d, parte elenco modelli (ADR-0040 p.11): `AIProvider.list_models`,
`GeminiProvider.list_models` e `GET /ai/models`.

Nessuna rete, nessun `sleep`: il client Gemini e' un fake con `models.list()` che restituisce
oggetti della stessa forma di `google.genai.types.Model` (`.name` con prefisso `models/` e
`.supported_actions`). Le classi di eccezione dell'SDK (modulo privato) si ricreano con lo stesso
NOME, perche' l'adapter classifica per nome e stato. Unico mock ammesso: il provider/client
esterno (ADR-0018 p.7)."""
from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import app.ai.provider as provider_module
import app.ai.providers.gemini as gemini_module
from app.ai.provider import AIProvider, AIProviderNotConfigured, AIProviderUnavailable
from app.ai.providers.gemini import GeminiProvider
from app.ai.tools import TOOLS
from app.routers import ai as ai_router

_SENTINEL_KEY = "SENTINELLA-CHIAVE-AI-9f3a7c"
_EXC_TEXT = "TESTO-ECCEZIONE-DISTINTIVO-qwerty-4242"
_NOT_CONFIGURED = "Provider AI non configurato."
_UNAVAILABLE = "Elenco dei modelli non disponibile in questo momento."


# --- infrastruttura finta -------------------------------------------------------


def _model(name: str, actions: list[str] | None = ("generateContent",)):
    """Oggetto con la forma di `google.genai.types.Model` (solo gli attributi usati)."""
    return SimpleNamespace(name=name, supported_actions=None if actions is None else list(actions))


class _Models:
    def __init__(self, items=None, exc: Exception | None = None):
        self._items = items if items is not None else []
        self._exc = exc
        self.list_calls: list[dict] = []

    def list(self, **kwargs):
        self.list_calls.append(kwargs)
        if self._exc is not None:
            raise self._exc
        return iter(self._items)  # iterabile (il Pager reale lo e')


class _Client:
    def __init__(self, models: _Models):
        self.models = models


# T8e (ADR-0040 p.12), eccezione dichiarata: `list_models` interseca con `MODEL_ALLOWLIST`. Questi
# test verificano i filtri sui NOMI (prefisso, famiglie non testuali, doppioni, ordine) con nomi
# inventati, quindi l'allowlist e' sostituita da un elenco largo che include anche i nomi da
# scartare: provano che i filtri agiscono a prescindere dall'allowlist. L'intersezione con
# l'allowlist vera e' in `test_ai_model_allowlist.py`.
_BROAD_ALLOWLIST = (
    "gemini-3.5-flash", "gemini-2.5-pro", "gemini-3.1-flash-lite", "gemini-1.5-pro",
    "gemini-3.5-flash-image", "gemini-2.5-flash-preview-tts", "gemini-2.5-flash-native-audio-latest",
    "gemini-live-2.5-flash", "gemini-embedding-001", "gemini-omni-flash",
    "gemini-robotics-er-1.5-preview", "gemini-2.5-computer-use-preview", "gemini-tts-x",
    "gemini-a", "gemini-b", "gemini-c", "gemini-d", "gemini-x", "gemini-ok",
)


def _gemini(monkeypatch, models: _Models, allow: tuple[str, ...] | None = _BROAD_ALLOWLIST) -> GeminiProvider:
    monkeypatch.setattr(gemini_module.settings, "ai_api_key", _SENTINEL_KEY)
    monkeypatch.setattr(gemini_module.settings, "ai_model", "gemini-3.1-flash-lite")
    if allow is not None:
        monkeypatch.setattr(gemini_module, "MODEL_ALLOWLIST", allow)
    return GeminiProvider(client_factory=lambda: _Client(models))


def _sdk_exc(class_name: str, status_code: int | None = None) -> Exception:
    exc = type(class_name, (Exception,), {})(f"{_EXC_TEXT} {_SENTINEL_KEY}")
    if status_code is not None:
        exc.status_code = status_code
    return exc


def _client_with(provider_factory) -> TestClient:
    app = FastAPI()
    app.include_router(ai_router.router)
    app.dependency_overrides[ai_router.get_ai_provider] = provider_factory
    return TestClient(app)


class _FakeProvider(AIProvider):
    def __init__(self, models=None, exc: Exception | None = None):
        self._models = models or []
        self._exc = exc
        self.calls = 0

    def answer(self, question, session, history=None):
        raise AssertionError("answer non deve essere chiamato")

    def list_models(self):
        self.calls += 1
        if self._exc is not None:
            raise self._exc
        return list(self._models)


# --- AIProvider: default non astratto -------------------------------------------


def test_base_provider_list_models_defaults_to_empty_list_without_breaking_old_fakes():
    class OldStyleFake(AIProvider):  # nessun list_models: deve restare istanziabile
        def answer(self, question, session, history=None):
            raise NotImplementedError

    assert OldStyleFake().list_models() == []


def test_list_models_is_not_abstract():
    assert "list_models" not in AIProvider.__abstractmethods__


# --- GeminiProvider.list_models -------------------------------------------------


def test_gemini_list_models_strips_prefix_filters_sorts_and_dedups(monkeypatch):
    models = _Models(
        [
            _model("models/gemini-3.5-flash"),
            _model("models/gemini-2.5-pro"),
            _model("models/gemini-3.5-flash"),  # doppione
            _model("models/gemini-3.1-flash-lite"),
            _model("gemini-1.5-pro"),  # senza prefisso: tenuto
            _model("models/gemini-3.5-flash-image"),
            _model("models/gemini-2.5-flash-preview-tts"),
            _model("models/gemini-2.5-flash-native-audio-latest"),
            _model("models/gemini-live-2.5-flash"),
            _model("models/gemini-embedding-001"),
            _model("models/gemini-omni-flash"),
            _model("models/gemini-robotics-er-1.5-preview"),
            _model("models/gemini-2.5-computer-use-preview"),
            _model("models/imagen-4.0-generate-001"),
            _model("models/text-embedding-004"),
            _model("models/gemma-3-27b-it"),
            _model("models/aqa"),
        ]
    )
    provider = _gemini(monkeypatch, models)

    result = provider.list_models()

    assert result == [
        "gemini-1.5-pro",
        "gemini-2.5-pro",
        "gemini-3.1-flash-lite",
        "gemini-3.5-flash",
    ]
    assert len(models.list_calls) == 1  # una sola richiesta, nessun ritentativo applicativo


def test_gemini_list_models_keeps_only_generate_content_models_when_attribute_present(monkeypatch):
    models = _Models(
        [
            _model("models/gemini-a", actions=["generateContent", "countTokens"]),
            _model("models/gemini-b", actions=["embedContent"]),
            _model("models/gemini-c", actions=[]),
            _model("models/gemini-d", actions=None),  # attributo assente/None: tenuto
        ]
    )
    provider = _gemini(monkeypatch, models)

    assert provider.list_models() == ["gemini-a", "gemini-d"]


def test_gemini_list_models_keeps_objects_without_supported_actions_attribute(monkeypatch):
    models = _Models([SimpleNamespace(name="models/gemini-x")])
    provider = _gemini(monkeypatch, models)

    assert provider.list_models() == ["gemini-x"]


def test_gemini_list_models_ignores_items_without_a_text_name(monkeypatch):
    models = _Models([SimpleNamespace(name=None, supported_actions=None), _model("models/gemini-ok")])
    provider = _gemini(monkeypatch, models)

    assert provider.list_models() == ["gemini-ok"]


def test_gemini_list_models_empty_listing_is_an_empty_list(monkeypatch):
    provider = _gemini(monkeypatch, _Models([]))

    assert provider.list_models() == []


@pytest.mark.parametrize(
    "exc",
    [
        _sdk_exc("InternalServerError", 503),
        _sdk_exc("RateLimitError", 429),
        _sdk_exc("AuthenticationError", 401),
        _sdk_exc("APIConnectionError"),
        _sdk_exc("APITimeoutError"),
        RuntimeError(f"{_EXC_TEXT} {_SENTINEL_KEY}"),
    ],
)
def test_gemini_list_models_any_error_becomes_unavailable_without_text(monkeypatch, exc, caplog):
    provider = _gemini(monkeypatch, _Models(exc=exc))
    caplog.set_level(logging.DEBUG)

    with pytest.raises(AIProviderUnavailable) as excinfo:
        provider.list_models()

    assert _EXC_TEXT not in str(excinfo.value)
    assert _SENTINEL_KEY not in str(excinfo.value)
    assert excinfo.value.__cause__ is None
    # Nel log solo classe e stato: mai il testo dell'eccezione ne' la chiave.
    assert _EXC_TEXT not in caplog.text
    assert _SENTINEL_KEY not in caplog.text


def test_gemini_list_models_client_factory_failure_is_unavailable(monkeypatch):
    monkeypatch.setattr(gemini_module.settings, "ai_api_key", _SENTINEL_KEY)
    monkeypatch.setattr(gemini_module.settings, "ai_model", "gemini-3.1-flash-lite")

    def boom():
        raise RuntimeError(_EXC_TEXT)

    provider = GeminiProvider(client_factory=boom)

    with pytest.raises(AIProviderUnavailable) as excinfo:
        provider.list_models()

    assert _EXC_TEXT not in str(excinfo.value)


# --- GET /ai/models -------------------------------------------------------------


def test_endpoint_returns_models_and_null_message():
    fake = _FakeProvider(models=["gemini-a", "gemini-b"])
    client = _client_with(lambda: fake)

    resp = client.get("/ai/models")

    assert resp.status_code == 200
    assert resp.json() == {"models": ["gemini-a", "gemini-b"], "new_candidates": [], "message": None}
    assert fake.calls == 1


def test_endpoint_with_gemini_adapter_returns_filtered_sorted_list(monkeypatch):
    models = _Models(
        [
            _model("models/gemini-3.5-flash"),
            _model("models/gemini-3.5-flash-image"),
            _model("models/gemini-2.5-pro"),
            _model("models/gemini-3.5-flash"),
            _model("models/gemini-tts-x"),
            _model("models/gemma-3"),
        ]
    )
    provider = _gemini(monkeypatch, models)
    client = _client_with(lambda: provider)

    resp = client.get("/ai/models")

    assert resp.status_code == 200
    assert resp.json() == {"models": ["gemini-2.5-pro", "gemini-3.5-flash"], "new_candidates": [], "message": None}
    assert _SENTINEL_KEY not in resp.text


def test_endpoint_without_override_and_provider_not_set_is_200_empty_with_fixed_message(monkeypatch):
    monkeypatch.setattr(provider_module.settings, "ai_provider", "")
    app = FastAPI()
    app.include_router(ai_router.router)  # nessun override: dependency reale

    resp = TestClient(app).get("/ai/models")

    assert resp.status_code == 200
    assert resp.json() == {"models": [], "new_candidates": [], "message": _NOT_CONFIGURED}


def test_endpoint_without_override_and_missing_key_is_200_empty_with_fixed_message(monkeypatch):
    monkeypatch.setattr(provider_module.settings, "ai_provider", "gemini")
    monkeypatch.setattr(gemini_module.settings, "ai_api_key", "")
    app = FastAPI()
    app.include_router(ai_router.router)

    resp = TestClient(app).get("/ai/models")

    assert resp.status_code == 200
    assert resp.json() == {"models": [], "new_candidates": [], "message": _NOT_CONFIGURED}


def test_endpoint_without_override_and_unknown_provider_is_200_empty(monkeypatch):
    monkeypatch.setattr(provider_module.settings, "ai_provider", "inventato")
    app = FastAPI()
    app.include_router(ai_router.router)

    resp = TestClient(app).get("/ai/models")

    assert resp.status_code == 200
    assert resp.json() == {"models": [], "new_candidates": [], "message": _NOT_CONFIGURED}
    assert "inventato" not in resp.text


def test_endpoint_override_raising_http_400_like_the_real_dependency_is_not_configured():
    def not_configured():
        raise HTTPException(status_code=400, detail="layer AI non configurato: ...")

    resp = _client_with(not_configured).get("/ai/models")

    assert resp.status_code == 200
    assert resp.json() == {"models": [], "new_candidates": [], "message": _NOT_CONFIGURED}


def test_endpoint_override_raising_not_configured_error_is_not_configured():
    def not_configured():
        raise AIProviderNotConfigured(_EXC_TEXT)

    resp = _client_with(not_configured).get("/ai/models")

    assert resp.status_code == 200
    assert resp.json() == {"models": [], "new_candidates": [], "message": _NOT_CONFIGURED}
    assert _EXC_TEXT not in resp.text


def test_endpoint_provider_raising_not_configured_in_list_models_is_not_configured():
    fake = _FakeProvider(exc=AIProviderNotConfigured(_EXC_TEXT))

    resp = _client_with(lambda: fake).get("/ai/models")

    assert resp.status_code == 200
    assert resp.json() == {"models": [], "new_candidates": [], "message": _NOT_CONFIGURED}
    assert _EXC_TEXT not in resp.text


def test_endpoint_provider_unavailable_is_200_empty_with_the_other_fixed_message():
    fake = _FakeProvider(exc=AIProviderUnavailable(_EXC_TEXT))

    resp = _client_with(lambda: fake).get("/ai/models")

    assert resp.status_code == 200
    assert resp.json() == {"models": [], "new_candidates": [], "message": _UNAVAILABLE}
    assert _EXC_TEXT not in resp.text
    assert _NOT_CONFIGURED != _UNAVAILABLE


def test_endpoint_generic_exception_is_200_empty_never_500(caplog):
    fake = _FakeProvider(exc=Exception(f"{_EXC_TEXT} {_SENTINEL_KEY}"))
    caplog.set_level(logging.DEBUG)

    resp = _client_with(lambda: fake).get("/ai/models")

    assert resp.status_code == 200
    assert resp.json() == {"models": [], "new_candidates": [], "message": _UNAVAILABLE}
    assert _EXC_TEXT not in resp.text
    assert _SENTINEL_KEY not in resp.text
    assert _EXC_TEXT not in caplog.text
    assert _SENTINEL_KEY not in caplog.text


def test_endpoint_override_raising_generic_exception_is_200_empty_never_500():
    def broken():
        raise RuntimeError(_EXC_TEXT)

    resp = _client_with(broken).get("/ai/models")

    assert resp.status_code == 200
    assert resp.json() == {"models": [], "new_candidates": [], "message": _UNAVAILABLE}
    assert _EXC_TEXT not in resp.text


def test_endpoint_sdk_error_through_real_adapter_never_leaks_key_or_text(monkeypatch, caplog):
    provider = _gemini(monkeypatch, _Models(exc=_sdk_exc("InternalServerError", 503)))
    caplog.set_level(logging.DEBUG)

    resp = _client_with(lambda: provider).get("/ai/models")

    assert resp.status_code == 200
    assert resp.json() == {"models": [], "new_candidates": [], "message": _UNAVAILABLE}
    for secret in (_SENTINEL_KEY, _EXC_TEXT):
        assert secret not in resp.text
        assert secret not in caplog.text


# --- il registry resta read-only e invariato ------------------------------------


def test_tool_registry_is_unchanged_by_the_models_endpoint():
    assert set(TOOLS) == {"list_transactions", "get_insights", "get_accounts", "get_categories"}

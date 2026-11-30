"""Test di T8f (ADR-0040 p.13): elenco dei modelli che si aggiorna da Google, con verifica a un clic.

Nessuna rete, nessun `sleep`: client Gemini finto (`models.list` + `interactions.create`) con orologio
finto. Le classi d'eccezione dell'SDK si ricreano con lo stesso NOME e lo stesso `status_code`, perche'
l'adapter classifica per nome e stato. Il file di verifica vive sempre sotto `tmp_path` (fixture
`autouse` del `conftest.py`): nessun test tocca il disco dell'host."""
from __future__ import annotations

import json
import logging
import os
import random
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.ai.model_checks as model_checks
from app.ai.model_checks import checks_path as real_checks_path  # la vera, prima della fixture autouse
import app.ai.providers.gemini as gemini_module
from app.ai.models import (
    AUTO_CHAIN,
    AUTO_MODEL,
    MODEL_ALLOWLIST,
    OUTCOME_ADMITTED,
    OUTCOME_EXCLUDED,
    OUTCOME_CONFIRMED,
    OUTCOME_KEPT,
    OUTCOME_REMOVED,
    OUTCOME_RETRY,
    auto_chain,
    is_candidate,
    parse_candidate,
)
from app.ai.provider import AIProvider, AIProviderUnavailable
from app.ai.providers.gemini import GeminiProvider
from app.ai.tools import TOOLS
from app.db import Base, get_session
from app.models import Settings
from app.routers import ai as ai_router
from app.routers import settings as settings_router
from app.services.settings import _UNLISTED_AI_MODEL_MESSAGE, validate_ai_model

_KEY = "SENTINELLA-CHIAVE-AI-9f3a7c"
_EXC_TEXT = "TESTO-ECCEZIONE-DISTINTIVO-qwerty-4242"
_NOW = datetime(2026, 11, 30, 10, 0, 0, tzinfo=timezone.utc)

_NEW_STABLE = "gemini-3.6-flash"
_NEW_STABLE_2 = "gemini-3.8-flash"
_NEW_LITE = "gemini-3.1-flash-lite"
_SEED_LITE, _SEED_PREVIEW = "gemini-3.5-flash-lite", "gemini-3-flash-preview"


# --- regola dei candidati (A) -----------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "gemini-3-flash-preview",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-3.6-flash",
        "gemini-3.8-flash",
        "gemini-3.5-flash-lite-preview",
        "gemini-4-flash",
        "gemini-10-flash",
    ],
)
def test_candidate_rule_accepts_flash_and_flash_lite_from_version_3(name):
    assert is_candidate(name)


@pytest.mark.parametrize(
    "name",
    [
        "gemini-2.5-flash",  # famiglia 2.5
        "gemini-2.5-flash-lite",
        "gemini-2.9-flash",  # versione < 3
        "gemini-2-flash",
        "gemini-3-flash-latest",  # alias mobile
        "gemini-flash-latest",
        "gemini-flash-lite-latest",
        "gemini-3.5-pro",  # Pro
        "gemini-3-pro-preview",
        "gemini-4-orca",  # nome in codice
        "gemini-3-flash-preview-customtools",
        "gemini-3.5-flash-image",  # non di testo
        "gemini-3-flash-live",
        "gemini-3-flash-tts",
        "gemini-3-flash-transcribe",
        "gemini-3-flash-preview-09-2025",  # datato: non e' una delle forme ammesse
        "gemini-3-flash-preview-lite",  # ordine dei suffissi sbagliato
        "models/gemini-3-flash-preview",  # il prefisso si toglie prima, non qui
        "gemini-3-FLASH",
        "gemini-3-flash\n",  # fullmatch: nessuna tolleranza per l'a capo finale
        "gemma-3-flash",
        "embedding-001",
        "",
    ],
)
def test_candidate_rule_rejects_everything_else(name):
    assert not is_candidate(name)
    assert parse_candidate(name) is None


def test_parse_candidate_reads_version_family_and_stage():
    info = parse_candidate("gemini-3.5-flash-lite")
    assert (info.version, info.lite, info.preview) == ((3, 5), True, False)
    info = parse_candidate("gemini-3-flash-preview")
    assert (info.version, info.lite, info.preview) == ((3, 0), False, True)


def test_the_seed_is_made_of_candidates_only():
    assert all(is_candidate(name) for name in MODEL_ALLOWLIST)


# --- catena di `auto` (F) ---------------------------------------------------------


def test_chain_of_the_seed_alone_is_the_t8e_chain():
    assert auto_chain(MODEL_ALLOWLIST) == AUTO_CHAIN == (_SEED_PREVIEW, _SEED_LITE)


def test_chain_order_stable_then_preview_then_lite_each_by_descending_version():
    names = [
        "gemini-3.5-flash-lite",
        "gemini-3-flash-preview",
        "gemini-3.6-flash",
        "gemini-3.8-flash",
        "gemini-3.1-flash-lite",
        "gemini-4-flash-preview",
        "gemini-3.7-flash-lite-preview",
        "gemini-3.2-flash-lite",
    ]

    assert auto_chain(names) == (
        "gemini-3.8-flash",  # 1) stabili non lite, versione decrescente
        "gemini-3.6-flash",
        "gemini-4-flash-preview",  # 2) preview non lite, versione decrescente
        "gemini-3-flash-preview",
        "gemini-3.5-flash-lite",  # 3) lite: prima gli stabili, versione decrescente
        "gemini-3.2-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-3.7-flash-lite-preview",  # poi i lite preview
    )


def test_chain_ignores_input_order_duplicates_and_non_candidates():
    names = ["gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3-flash-preview", "gemini-2.5-flash", "gemini-3.5-pro"]
    expected = auto_chain(names)
    for _ in range(5):
        shuffled = names * 2
        random.shuffle(shuffled)
        assert auto_chain(shuffled) == expected
    assert expected == ("gemini-3.6-flash", "gemini-3-flash-preview", "gemini-3.5-flash-lite")


# --- file di verifica (D) ---------------------------------------------------------


def test_checks_path_is_next_to_the_db_and_comes_from_the_configuration(monkeypatch, tmp_path):
    monkeypatch.setattr(model_checks.settings, "db_path", str(tmp_path / "dati" / "portfolio.db"))

    assert real_checks_path() == tmp_path / "dati" / "ai_model_checks.json"


def test_missing_file_means_no_verification():
    assert not model_checks.checks_path().exists()
    assert model_checks.load_checks() == {}
    assert model_checks.admitted_models() == []


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"{non json",
        b"\xff\xfe\x00garbage",  # non e' nemmeno UTF-8
        b"[]",
        b'{"version": 1}',
        b'{"version": 1, "checks": []}',
        b'{"version": 1, "checks": "x"}',
        # Annidamento enorme (RecursionError nel parser). `id` esplicito: il contenuto come id del test
        # supererebbe il limite delle variabili d'ambiente di Windows (PYTEST_CURRENT_TEST).
        pytest.param(b"[" * 100000, id="nested-bomb"),
    ],
)
def test_corrupt_or_malformed_file_means_no_verification_never_an_error(content):
    model_checks.checks_path().write_bytes(content)

    assert model_checks.load_checks() == {}
    assert model_checks.admitted_models() == []
    assert model_checks.selectable_names([_NEW_STABLE, *MODEL_ALLOWLIST]) == sorted(MODEL_ALLOWLIST)


def test_entries_with_unknown_outcome_or_non_candidate_name_are_ignored():
    model_checks.checks_path().write_text(
        json.dumps(
            {
                "version": 1,
                "checks": {
                    _NEW_STABLE: {"outcome": "admitted", "at": "2026-11-30T10:00:00+00:00"},
                    "gemini-3.5-pro": {"outcome": "admitted", "at": "x"},  # non e' un candidato
                    _NEW_LITE: {"outcome": "boh", "at": "x"},  # esito sconosciuto
                    _NEW_STABLE_2: "admitted",  # forma errata
                },
            }
        ),
        encoding="utf-8",
    )

    assert model_checks.admitted_models() == [_NEW_STABLE]
    assert set(model_checks.load_checks()) == {_NEW_STABLE}


def test_record_writes_only_name_outcome_and_date_and_merges_with_earlier_entries():
    assert model_checks.record_outcomes({_NEW_STABLE: OUTCOME_ADMITTED}, now=_NOW) is True
    assert model_checks.record_outcomes({_NEW_LITE: OUTCOME_EXCLUDED}, now=_NOW) is True

    raw = json.loads(model_checks.checks_path().read_text(encoding="utf-8"))
    assert set(raw) == {"version", "checks"}
    assert raw["checks"] == {
        _NEW_STABLE: {"outcome": "admitted", "at": "2026-11-30T10:00:00+00:00"},
        _NEW_LITE: {"outcome": "excluded", "at": "2026-11-30T10:00:00+00:00"},
    }


def test_record_is_atomic_a_failed_replace_keeps_the_old_file_and_leaves_no_temp_file(monkeypatch):
    model_checks.record_outcomes({_NEW_STABLE: OUTCOME_ADMITTED}, now=_NOW)
    before = model_checks.checks_path().read_bytes()
    replaced: list[tuple[str, str]] = []

    def boom(src, dst):
        replaced.append((str(src), str(dst)))
        raise OSError("disco pieno")

    monkeypatch.setattr(model_checks.os, "replace", boom)

    assert model_checks.record_outcomes({_NEW_LITE: OUTCOME_ADMITTED}, now=_NOW) is False

    assert model_checks.checks_path().read_bytes() == before
    assert [p.name for p in model_checks.checks_path().parent.iterdir()] == [model_checks.checks_path().name]
    # Scrittura su file temporaneo nella STESSA cartella, poi `os.replace` sul file vero.
    (src, dst), = replaced
    assert os.path.dirname(src) == os.path.dirname(dst) and src != dst
    assert dst == str(model_checks.checks_path())


def test_record_into_a_missing_folder_fails_softly(monkeypatch, tmp_path):
    monkeypatch.setattr(model_checks, "checks_path", lambda: tmp_path / "non-esiste" / "ai_model_checks.json")

    assert model_checks.record_outcomes({_NEW_STABLE: OUTCOME_ADMITTED}, now=_NOW) is False


# --- viste (E) --------------------------------------------------------------------


def test_selectable_is_seed_union_admitted_intersected_with_the_listing_and_sorted():
    model_checks.record_outcomes(
        {_NEW_STABLE: OUTCOME_ADMITTED, _NEW_STABLE_2: OUTCOME_ADMITTED, _NEW_LITE: OUTCOME_EXCLUDED}, now=_NOW
    )
    listed = [_NEW_STABLE, _NEW_LITE, _SEED_LITE, "gemini-3.9-flash", "gemini-2.5-pro"]  # 3.8 e il preview non elencati

    assert model_checks.selectable_names(listed) == sorted([_NEW_STABLE, _SEED_LITE])


def test_selectable_drops_a_seed_model_when_the_file_says_excluded_t8f_ter():
    """T8f-ter (rettifica di T8f): un esito definitivo toglie anche un modello di base."""
    model_checks.record_outcomes({_SEED_LITE: OUTCOME_EXCLUDED}, now=_NOW)

    assert model_checks.selectable_names([_SEED_LITE, _SEED_PREVIEW]) == [_SEED_PREVIEW]
    assert _SEED_LITE not in model_checks.allowed_models()


def test_a_retry_never_downgrades_an_admitted_or_excluded_entry():
    model_checks.record_outcomes({_NEW_STABLE: OUTCOME_ADMITTED, _NEW_LITE: OUTCOME_EXCLUDED}, now=_NOW)

    assert model_checks.record_outcomes({_NEW_STABLE: OUTCOME_RETRY, _NEW_LITE: OUTCOME_RETRY}, now=_NOW) is True

    loaded = model_checks.load_checks()
    assert loaded[_NEW_STABLE]["outcome"] == OUTCOME_ADMITTED
    assert loaded[_NEW_LITE]["outcome"] == OUTCOME_EXCLUDED


def test_removed_is_stored_as_excluded_and_kept_is_never_stored():
    model_checks.record_outcomes({_SEED_LITE: OUTCOME_REMOVED, _NEW_STABLE: OUTCOME_KEPT}, now=_NOW)

    assert model_checks.load_checks() == {_SEED_LITE: {"outcome": OUTCOME_EXCLUDED, "at": _NOW.isoformat()}}


def test_verification_targets_are_all_listed_candidates_in_use_first_excluded_last():
    model_checks.record_outcomes(
        {_NEW_LITE: OUTCOME_EXCLUDED, "gemini-3.9-flash": OUTCOME_ADMITTED, _NEW_STABLE_2: OUTCOME_RETRY}, now=_NOW
    )
    listed = [_NEW_LITE, "gemini-3.9-flash", _NEW_STABLE_2, _NEW_STABLE, _SEED_LITE, _SEED_PREVIEW, "gemini-2.5-flash"]

    # In uso (seed + ammessi): catena di `auto`; poi nuovi/da riprovare; poi gli esclusi. Mai i non candidati.
    assert model_checks.verification_targets(listed) == [
        "gemini-3.9-flash", _SEED_PREVIEW, _SEED_LITE, _NEW_STABLE_2, _NEW_STABLE, _NEW_LITE,
    ]


def test_auto_models_intersects_the_listing_and_falls_back_to_the_base_models_present():
    model_checks.record_outcomes({_NEW_STABLE: OUTCOME_ADMITTED}, now=_NOW)

    # Ammesso ma non elencato: fuori dalla catena. Seed non elencato: fuori.
    assert model_checks.auto_models([_SEED_LITE, _NEW_STABLE_2]) == (_SEED_LITE,)
    # Catena vuota (tutto escluso): ripiego sui modelli di base elencati, anche se esclusi.
    model_checks.record_outcomes({_SEED_LITE: OUTCOME_EXCLUDED, _SEED_PREVIEW: OUTCOME_EXCLUDED}, now=_NOW)
    assert model_checks.auto_models([_SEED_LITE, _NEW_STABLE_2]) == (_SEED_LITE,)
    # Nemmeno quelli elencati: vuota.
    assert model_checks.auto_models([_NEW_STABLE_2]) == ()


def test_new_candidates_are_listed_candidates_not_in_seed_and_not_definitively_verified():
    model_checks.record_outcomes(
        {_NEW_STABLE: OUTCOME_ADMITTED, _NEW_LITE: OUTCOME_EXCLUDED, _NEW_STABLE_2: OUTCOME_RETRY}, now=_NOW
    )
    listed = [
        _NEW_STABLE,  # ammesso
        _NEW_LITE,  # escluso
        _NEW_STABLE_2,  # da riprovare: conta ancora come non verificato
        "gemini-3.9-flash",  # mai visto
        _SEED_LITE,  # seed
        "gemini-2.5-flash",  # non candidato
        "gemini-3.5-pro",  # non candidato
    ]

    assert model_checks.new_candidates(listed) == sorted([_NEW_STABLE_2, "gemini-3.9-flash"])


def test_allowed_models_is_the_seed_plus_the_admitted_without_any_listing():
    model_checks.record_outcomes({_NEW_STABLE: OUTCOME_ADMITTED, _NEW_LITE: OUTCOME_RETRY}, now=_NOW)

    assert model_checks.allowed_models() == set(MODEL_ALLOWLIST) | {_NEW_STABLE}


# --- helper dei client finti -----------------------------------------------------


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _sdk_exc(class_name: str, status_code: int | None = None, text: str = _EXC_TEXT) -> Exception:
    exc = type(class_name, (Exception,), {})(text)
    if status_code is not None:
        exc.status_code = status_code
    return exc


class _Models:
    def __init__(self, names, error: Exception | None = None):
        self._names = names
        self._error = error
        self.list_calls = 0

    def list(self, **kwargs):
        self.list_calls += 1
        if self._error is not None:
            raise self._error
        return iter(
            [SimpleNamespace(name=f"models/{n}", supported_actions=["generateContent"]) for n in self._names]
        )


class _Interactions:
    def __init__(self, clock: _Clock, respond, advance: float = 0.0):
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
    def __init__(self, models: _Models, interactions: _Interactions):
        self.models = models
        self.interactions = interactions


def _good(n, kwargs):
    """Modello sano: al passo 1 chiede il tool finto, al passo 2 risponde con del testo."""
    if isinstance(kwargs["input"], str):
        step = SimpleNamespace(
            type="function_call", name=kwargs["tools"][0]["name"], arguments={"value": "ok"}, id=f"call-{n}"
        )
        return SimpleNamespace(id=f"i-{n}", output_text="", steps=[step])
    return SimpleNamespace(id="i-final", output_text="fatto", steps=[])


def _by_model(table: dict, default=_good):
    """Valore: eccezione (sollevata a ogni chiamata del modello) o callable `(n, kwargs)`."""

    def respond(n, kwargs):
        outcome = table.get(kwargs["model"], default)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome(n, kwargs)

    return respond


def _fail_at_step(step: int, exc: Exception):
    def respond(n, kwargs):
        is_step1 = isinstance(kwargs["input"], str)
        if (step == 1) == is_step1:
            raise exc
        return _good(n, kwargs)

    return respond


def _client_and_provider(monkeypatch, listed, respond=_good, advance: float = 0.0, list_error=None):
    monkeypatch.setattr(gemini_module.settings, "ai_api_key", _KEY)
    monkeypatch.setattr(gemini_module.settings, "ai_model", AUTO_MODEL)
    clock = _Clock()
    models = _Models(listed, list_error)
    interactions = _Interactions(clock, respond, advance)
    client = _Client(models, interactions)
    provider = GeminiProvider(client_factory=lambda: client, clock=clock)
    return provider, client


# --- panoramica dell'elenco (E) -------------------------------------------------


def test_overview_reads_the_listing_once_and_returns_selectable_and_new_candidates(monkeypatch):
    model_checks.record_outcomes({_NEW_STABLE: OUTCOME_ADMITTED, _NEW_LITE: OUTCOME_EXCLUDED}, now=_NOW)
    provider, client = _client_and_provider(
        monkeypatch,
        [_SEED_LITE, _SEED_PREVIEW, _NEW_STABLE, _NEW_LITE, _NEW_STABLE_2, "gemini-2.5-pro", "gemini-3.5-flash-image"],
    )

    overview = provider.models_overview()

    assert overview.models == sorted([_SEED_LITE, _SEED_PREVIEW, _NEW_STABLE])
    assert overview.new_candidates == [_NEW_STABLE_2]
    assert client.models.list_calls == 1
    assert client.interactions.calls == []  # mai una sonda su una lettura


def test_list_models_is_the_selectable_part_of_the_overview(monkeypatch):
    model_checks.record_outcomes({_NEW_STABLE: OUTCOME_ADMITTED}, now=_NOW)
    provider, _ = _client_and_provider(monkeypatch, [_NEW_STABLE, _SEED_LITE, _NEW_STABLE_2])

    assert provider.list_models() == sorted([_NEW_STABLE, _SEED_LITE])


def test_overview_with_failing_listing_is_unavailable_without_the_exception_text(monkeypatch):
    provider, _ = _client_and_provider(monkeypatch, [], list_error=RuntimeError(_EXC_TEXT))

    with pytest.raises(AIProviderUnavailable) as excinfo:
        provider.models_overview()

    assert _EXC_TEXT not in str(excinfo.value)


def test_the_base_provider_default_overview_has_no_candidates():
    class _Plain(AIProvider):
        def answer(self, question, session, history=None):  # pragma: no cover - non usato
            raise NotImplementedError

        def list_models(self):
            return ["x"]

    overview = _Plain().models_overview()

    assert (overview.models, overview.new_candidates) == (["x"], [])
    assert _Plain().verify_models() == []


# --- sonda a due passaggi (C) ---------------------------------------------------


def _outcomes(provider) -> dict[str, str]:
    return {v.model: v.outcome for v in provider.verify_models()}


def test_a_healthy_new_model_is_admitted_with_the_two_step_probe_in_the_adapter_form(monkeypatch):
    provider, client = _client_and_provider(monkeypatch, [_NEW_STABLE])

    verdicts = provider.verify_models()

    assert [(v.model, v.outcome, v.probed) for v in verdicts] == [(_NEW_STABLE, OUTCOME_ADMITTED, True)]
    step1, step2 = client.interactions.calls
    assert step1["model"] == step2["model"] == _NEW_STABLE
    # Passo 1: prompt di testo, tool finto, prompt di sistema, scadenza per chiamata.
    assert isinstance(step1["input"], str)
    probe_tool = step1["tools"][0]
    assert probe_tool["type"] == "function" and probe_tool["name"] not in TOOLS  # mai un tool vero
    assert step1["system_instruction"] == gemini_module.SYSTEM_PROMPT
    assert step1["timeout"] == 30
    # Passo 2: il risultato nella forma ESATTA del loop dell'adapter (stesso helper).
    (item,) = step2["input"]
    assert set(item) == {"type", "name", "call_id", "result"}
    assert item["type"] == "function_result"
    assert item["name"] == probe_tool["name"] and item["call_id"] == "call-1"
    (block,) = item["result"]
    assert block["type"] == "text" and isinstance(block["text"], str) and json.loads(block["text"])
    assert step2["previous_interaction_id"] == "i-1"
    assert step2["tools"] == step1["tools"] and step2["system_instruction"] == step1["system_instruction"]


def test_every_listed_candidate_is_probed_in_use_first_new_next_excluded_last_never_a_non_candidate(monkeypatch):
    """T8f-ter: la verifica prova TUTTI i candidati elencati (seed, ammessi, esclusi, da riprovare, nuovi)."""
    model_checks.record_outcomes(
        {_NEW_LITE: OUTCOME_EXCLUDED, "gemini-3.9-flash": OUTCOME_ADMITTED, _NEW_STABLE_2: OUTCOME_RETRY}, now=_NOW
    )
    provider, client = _client_and_provider(
        monkeypatch,
        [_SEED_LITE, _SEED_PREVIEW, _NEW_LITE, "gemini-3.9-flash", _NEW_STABLE_2, _NEW_STABLE, "gemini-2.5-flash"],
    )

    verdicts = provider.verify_models()

    # Ordine: in uso (catena di `auto`), poi nuovi o da riprovare, poi gli esclusi; strettamente in
    # sequenza (i due passaggi di un modello, poi il successivo). Il non candidato non si prova.
    order = ["gemini-3.9-flash", _SEED_PREVIEW, _SEED_LITE, _NEW_STABLE_2, _NEW_STABLE, _NEW_LITE]
    assert [v.model for v in verdicts] == order
    assert client.interactions.models == [name for name in order for _ in (1, 2)]
    # In uso e sano = "confirmed"; nuovo o escluso e sano = "admitted" (un escluso che risponde rientra).
    assert {v.model: v.outcome for v in verdicts} == {
        "gemini-3.9-flash": OUTCOME_CONFIRMED,
        _SEED_PREVIEW: OUTCOME_CONFIRMED,
        _SEED_LITE: OUTCOME_CONFIRMED,
        _NEW_STABLE_2: OUTCOME_ADMITTED,
        _NEW_STABLE: OUTCOME_ADMITTED,
        _NEW_LITE: OUTCOME_ADMITTED,
    }


def test_no_listed_candidate_means_no_probe_and_no_call(monkeypatch):
    provider, client = _client_and_provider(monkeypatch, ["gemini-2.5-pro", "gemini-3.5-flash-image"])

    assert provider.verify_models() == []
    assert client.interactions.calls == []


def test_an_admitted_model_with_a_definitive_error_is_removed_and_stored_as_excluded(monkeypatch):
    model_checks.record_outcomes({_NEW_STABLE: OUTCOME_ADMITTED}, now=_NOW)
    provider, _ = _client_and_provider(
        monkeypatch, [_NEW_STABLE], respond=_by_model({_NEW_STABLE: _sdk_exc("NotFoundError", 404)})
    )

    assert _outcomes(provider) == {_NEW_STABLE: OUTCOME_REMOVED}


@pytest.mark.parametrize(
    "exc",
    [_sdk_exc("InternalServerError", 503), _sdk_exc("APITimeoutError"), _sdk_exc("RateLimitError", 429, "retry later")],
)
def test_an_admitted_model_with_a_temporary_error_is_kept(monkeypatch, exc):
    model_checks.record_outcomes({_NEW_STABLE: OUTCOME_ADMITTED}, now=_NOW)
    provider, _ = _client_and_provider(monkeypatch, [_NEW_STABLE], respond=_by_model({_NEW_STABLE: exc}))

    verdicts = provider.verify_models()

    assert [(v.model, v.outcome, v.probed) for v in verdicts] == [(_NEW_STABLE, OUTCOME_KEPT, True)]


def test_a_base_model_with_a_definitive_error_is_removed_and_with_a_temporary_one_kept(monkeypatch):
    provider, _ = _client_and_provider(
        monkeypatch,
        [_SEED_LITE, _SEED_PREVIEW],
        respond=_by_model(
            {_SEED_LITE: _sdk_exc("PermissionDeniedError", 403), _SEED_PREVIEW: _sdk_exc("InternalServerError", 503)}
        ),
    )

    assert _outcomes(provider) == {_SEED_LITE: OUTCOME_REMOVED, _SEED_PREVIEW: OUTCOME_KEPT}


def test_an_excluded_model_with_a_temporary_error_stays_excluded_in_the_report_as_retry(monkeypatch):
    model_checks.record_outcomes({_NEW_LITE: OUTCOME_EXCLUDED}, now=_NOW)
    provider, _ = _client_and_provider(
        monkeypatch, [_NEW_LITE], respond=_by_model({_NEW_LITE: _sdk_exc("InternalServerError", 503)})
    )

    assert _outcomes(provider) == {_NEW_LITE: OUTCOME_RETRY}


def test_a_model_in_use_cut_by_the_deadline_is_kept_unprobed_and_a_new_one_stays_retry(monkeypatch):
    model_checks.record_outcomes({_NEW_STABLE: OUTCOME_ADMITTED}, now=_NOW)
    provider, _ = _client_and_provider(
        monkeypatch, [_NEW_STABLE, _NEW_STABLE_2], advance=gemini_module.VERIFY_DEADLINE_SECONDS
    )

    verdicts = provider.verify_models()

    # Il primo modello conclude il passo 1 ma il tempo finisce prima del passo 2: non provato (non si scrive).
    # Un modello in elenco non e' mai "da riprovare": resta ("kept"); uno nuovo si riprova.
    assert [(v.model, v.outcome, v.probed) for v in verdicts] == [
        (_NEW_STABLE, OUTCOME_KEPT, False),
        (_NEW_STABLE_2, OUTCOME_RETRY, False),
    ]


def test_confirmed_is_stored_as_admitted():
    model_checks.record_outcomes({_NEW_STABLE: OUTCOME_CONFIRMED}, now=_NOW)

    assert model_checks.load_checks()[_NEW_STABLE]["outcome"] == OUTCOME_ADMITTED


@pytest.mark.parametrize(
    "class_name,status,expected",
    [
        ("BadRequestError", 400, OUTCOME_EXCLUDED),
        ("PermissionDeniedError", 403, OUTCOME_EXCLUDED),
        ("NotFoundError", 404, OUTCOME_EXCLUDED),
        ("RateLimitError", 429, OUTCOME_RETRY),  # 429 senza "quota zero"
        ("InternalServerError", 503, OUTCOME_RETRY),
        ("InternalServerError", 500, OUTCOME_RETRY),
        ("InternalServerError", 504, OUTCOME_RETRY),
        ("APIStatusError", 408, OUTCOME_RETRY),
        ("AuthenticationError", 401, OUTCOME_RETRY),  # chiave sbagliata: non dice nulla sul modello
        ("APITimeoutError", None, OUTCOME_RETRY),
        ("APIConnectionError", None, OUTCOME_RETRY),
        ("ValueError", None, OUTCOME_RETRY),  # eccezione sconosciuta: mai un'esclusione per errore
    ],
)
@pytest.mark.parametrize("step", [1, 2])
def test_probe_outcome_by_error_at_either_step(monkeypatch, class_name, status, expected, step):
    exc = _sdk_exc(class_name, status)
    provider, client = _client_and_provider(monkeypatch, [_NEW_STABLE], respond=_fail_at_step(step, exc))

    assert _outcomes(provider) == {_NEW_STABLE: expected}
    assert len(client.interactions.calls) == step  # un solo tentativo per chiamata


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Quota exceeded for metric: generate_content_free_tier_requests, limit: 0, model: x", OUTCOME_EXCLUDED),
        ('{"quota": {"limit": 0}}', OUTCOME_EXCLUDED),
        ("Quota exceeded, limit: 10, retry in 30s", OUTCOME_RETRY),
        ("Quota exceeded, limit: 100", OUTCOME_RETRY),
        ("Resource exhausted, retry later", OUTCOME_RETRY),
    ],
)
def test_a_429_is_excluded_only_when_the_quota_is_zero(monkeypatch, text, expected):
    provider, _ = _client_and_provider(
        monkeypatch, [_NEW_STABLE], respond=_fail_at_step(1, _sdk_exc("RateLimitError", 429, text))
    )

    assert _outcomes(provider) == {_NEW_STABLE: expected}


def test_a_model_that_never_calls_the_tool_is_inconclusive_not_admitted(monkeypatch):
    provider, client = _client_and_provider(
        monkeypatch, [_NEW_STABLE], respond=lambda n, kw: SimpleNamespace(id="i", output_text="ciao", steps=[])
    )

    assert _outcomes(provider) == {_NEW_STABLE: OUTCOME_RETRY}
    assert len(client.interactions.calls) == 1


@pytest.mark.parametrize("text", ["", "   ", None])
def test_an_empty_final_text_is_inconclusive(monkeypatch, text):
    def respond(n, kwargs):
        if isinstance(kwargs["input"], str):
            return _good(n, kwargs)
        return SimpleNamespace(id="i-final", output_text=text, steps=[])

    provider, _ = _client_and_provider(monkeypatch, [_NEW_STABLE], respond=respond)

    assert _outcomes(provider) == {_NEW_STABLE: OUTCOME_RETRY}


def test_a_diverging_response_shape_is_inconclusive_never_an_exception(monkeypatch):
    provider, _ = _client_and_provider(monkeypatch, [_NEW_STABLE], respond=lambda n, kw: None)

    assert _outcomes(provider) == {_NEW_STABLE: OUTCOME_RETRY}


def test_one_failing_model_does_not_stop_the_others(monkeypatch):
    table = {_NEW_STABLE: _sdk_exc("NotFoundError", 404), _NEW_STABLE_2: _sdk_exc("InternalServerError", 503)}
    provider, _ = _client_and_provider(monkeypatch, [_NEW_STABLE, _NEW_STABLE_2, _NEW_LITE], respond=_by_model(table))

    assert _outcomes(provider) == {
        _NEW_STABLE: OUTCOME_EXCLUDED,
        _NEW_STABLE_2: OUTCOME_RETRY,
        _NEW_LITE: OUTCOME_ADMITTED,
    }


def test_global_deadline_stops_the_sequence_and_reports_the_rest_as_retry_not_probed(monkeypatch):
    # 31 s per chiamata: la scadenza globale (120 s) lascia partire 4 chiamate (2 modelli), non la 5a.
    # Ordine di sonda = catena: 3.9-flash, 3.8-flash, 3.6-flash, 3.1-flash-lite.
    provider, client = _client_and_provider(
        monkeypatch, [_NEW_STABLE, _NEW_STABLE_2, _NEW_LITE, "gemini-3.9-flash"], advance=31.0
    )

    verdicts = provider.verify_models()

    assert [(v.model, v.outcome, v.probed) for v in verdicts] == [
        ("gemini-3.9-flash", OUTCOME_ADMITTED, True),
        (_NEW_STABLE_2, OUTCOME_ADMITTED, True),
        (_NEW_STABLE, OUTCOME_RETRY, False),  # non raggiunti dalla scadenza: ancora "da riprovare"
        (_NEW_LITE, OUTCOME_RETRY, False),
    ]
    assert [c["timeout"] for c in client.interactions.calls] == [30, 30, 30, 27]  # min(30, residuo)


def test_deadline_in_the_middle_of_a_probe_is_inconclusive_and_not_probed(monkeypatch):
    # 121 s per chiamata: il passo 1 parte (residuo 120 s), il passo 2 non ha piu' residuo.
    provider, client = _client_and_provider(monkeypatch, [_NEW_STABLE], advance=121.0)

    verdicts = provider.verify_models()

    assert [(v.model, v.outcome, v.probed) for v in verdicts] == [(_NEW_STABLE, OUTCOME_RETRY, False)]
    assert len(client.interactions.calls) == 1


def test_probe_never_leaks_the_exception_text_or_the_key_into_the_log_or_the_verdicts(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    exc = _sdk_exc("InternalServerError", 503, f"{_EXC_TEXT} {_KEY}")
    provider, _ = _client_and_provider(monkeypatch, [_NEW_STABLE], respond=_fail_at_step(1, exc))

    verdicts = provider.verify_models()

    assert repr(verdicts).count(_EXC_TEXT) == 0
    assert _EXC_TEXT not in caplog.text and _KEY not in caplog.text
    assert any(_NEW_STABLE in record.getMessage() for record in caplog.records)  # nome del modello, stato, classe


def test_the_probe_does_not_run_any_real_tool(monkeypatch):
    called: list[str] = []
    for name in list(TOOLS):
        monkeypatch.setitem(TOOLS, name, lambda *a, _n=name, **k: called.append(_n))
    provider, _ = _client_and_provider(monkeypatch, [_NEW_STABLE])

    assert _outcomes(provider) == {_NEW_STABLE: OUTCOME_ADMITTED}
    assert called == []


def test_verify_with_failing_listing_is_unavailable(monkeypatch):
    provider, client = _client_and_provider(monkeypatch, [], list_error=RuntimeError(_EXC_TEXT))

    with pytest.raises(AIProviderUnavailable):
        provider.verify_models()
    assert client.interactions.calls == []


# --- endpoint (E, C, H lato server) ----------------------------------------------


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


def test_get_models_adds_new_candidates_and_never_probes(monkeypatch):
    provider, client = _client_and_provider(monkeypatch, [_SEED_LITE, _SEED_PREVIEW, _NEW_STABLE, _NEW_LITE])
    http, _ = _app(provider)

    resp = http.get("/ai/models")

    assert resp.status_code == 200
    assert resp.json() == {
        "models": sorted([_SEED_LITE, _SEED_PREVIEW]),
        "new_candidates": sorted([_NEW_STABLE, _NEW_LITE]),
        "message": None,
    }
    assert client.interactions.calls == []  # nessuna sonda su un GET
    assert _KEY not in resp.text


def test_get_models_with_a_provider_that_only_knows_list_models_has_no_candidates():
    class _Plain(AIProvider):
        def answer(self, question, session, history=None):  # pragma: no cover - non usato
            raise NotImplementedError

        def list_models(self):
            return ["gemini-3.5-flash-lite"]

    http, _ = _app(_Plain())

    assert http.get("/ai/models").json() == {
        "models": ["gemini-3.5-flash-lite"],
        "new_candidates": [],
        "message": None,
    }


def test_get_models_when_not_available_keeps_the_fixed_message_and_an_empty_candidate_list(monkeypatch):
    provider, _ = _client_and_provider(monkeypatch, [], list_error=RuntimeError(_EXC_TEXT))
    http, _ = _app(provider)

    body = http.get("/ai/models").json()

    assert body == {
        "models": [],
        "new_candidates": [],
        "message": "Elenco dei modelli non disponibile in questo momento.",
    }


def test_post_verify_probes_persists_and_returns_only_name_and_outcome(monkeypatch):
    table = {_NEW_LITE: _sdk_exc("NotFoundError", 404), _NEW_STABLE_2: _sdk_exc("InternalServerError", 503)}
    provider, client = _client_and_provider(
        monkeypatch, [_SEED_LITE, _NEW_STABLE, _NEW_LITE, _NEW_STABLE_2], respond=_by_model(table)
    )
    http, _ = _app(provider)

    resp = http.post("/ai/models/verify")

    assert resp.status_code == 200
    body = resp.json()
    assert body["message"] is None
    assert body["results"] == [  # in uso (anche il modello di base), poi nuovi in ordine di catena
        {"model": _SEED_LITE, "outcome": "confirmed"},
        {"model": _NEW_STABLE_2, "outcome": "retry"},
        {"model": _NEW_STABLE, "outcome": "admitted"},
        {"model": _NEW_LITE, "outcome": "excluded"},
    ]
    assert _EXC_TEXT not in resp.text and _KEY not in resp.text
    persisted = json.loads(model_checks.checks_path().read_text(encoding="utf-8"))
    assert {n: e["outcome"] for n, e in persisted["checks"].items()} == {
        _SEED_LITE: "admitted",
        _NEW_LITE: "excluded",
        _NEW_STABLE_2: "retry",
        _NEW_STABLE: "admitted",
    }
    assert _EXC_TEXT not in model_checks.checks_path().read_text(encoding="utf-8")

    # Dopo la verifica: l'ammesso e' selezionabile, l'escluso no; ne' l'uno ne' l'altro e' piu' "nuovo";
    # il "da riprovare" resta fra i nuovi. Nessuna sonda in piu' per questi GET.
    calls_after_verify = len(client.interactions.calls)
    after = http.get("/ai/models").json()
    assert after["models"] == sorted([_SEED_LITE, _NEW_STABLE])
    assert after["new_candidates"] == [_NEW_STABLE_2]
    assert len(client.interactions.calls) == calls_after_verify


def test_post_verify_probes_everything_again_each_time_t8f_ter(monkeypatch):
    provider, client = _client_and_provider(monkeypatch, [_SEED_LITE, _NEW_STABLE])
    http, _ = _app(provider)
    http.post("/ai/models/verify")
    first_round = len(client.interactions.calls)

    second = http.post("/ai/models/verify")

    assert second.json() == {
        "results": [{"model": _NEW_STABLE, "outcome": "confirmed"}, {"model": _SEED_LITE, "outcome": "confirmed"}],
        "message": None,
    }
    assert len(client.interactions.calls) == 2 * first_round  # ammessi e di base si riprovano


def test_post_verify_removes_an_admitted_model_that_now_fails_definitively_from_menu_and_chain(monkeypatch):
    model_checks.record_outcomes({_NEW_STABLE: OUTCOME_ADMITTED}, now=_NOW)
    provider, _ = _client_and_provider(
        monkeypatch,
        [_SEED_LITE, _NEW_STABLE],
        respond=_by_model({_NEW_STABLE: _sdk_exc("NotFoundError", 404)}),
    )
    http, _ = _app(provider)

    body = http.post("/ai/models/verify").json()

    assert {"model": _NEW_STABLE, "outcome": "removed"} in body["results"]
    assert model_checks.load_checks()[_NEW_STABLE]["outcome"] == OUTCOME_EXCLUDED
    assert http.get("/ai/models").json()["models"] == [_SEED_LITE]
    assert model_checks.auto_models([_SEED_LITE, _NEW_STABLE]) == (_SEED_LITE,)


def test_post_verify_keeps_an_admitted_model_on_a_503_and_leaves_the_file_untouched(monkeypatch):
    model_checks.record_outcomes({_NEW_STABLE: OUTCOME_ADMITTED}, now=_NOW)
    before = model_checks.checks_path().read_text(encoding="utf-8")
    provider, _ = _client_and_provider(
        monkeypatch,
        [_NEW_STABLE],
        respond=_by_model({_NEW_STABLE: _sdk_exc("InternalServerError", 503)}),
    )
    http, _ = _app(provider)

    body = http.post("/ai/models/verify").json()

    assert body == {"results": [{"model": _NEW_STABLE, "outcome": "kept"}], "message": None}
    assert model_checks.checks_path().read_text(encoding="utf-8") == before
    assert http.get("/ai/models").json()["models"] == [_NEW_STABLE]


def test_post_verify_readmits_an_excluded_model_that_now_answers(monkeypatch):
    model_checks.record_outcomes({_NEW_LITE: OUTCOME_EXCLUDED}, now=_NOW)
    provider, _ = _client_and_provider(monkeypatch, [_NEW_LITE])
    http, _ = _app(provider)

    body = http.post("/ai/models/verify").json()

    assert body["results"] == [{"model": _NEW_LITE, "outcome": "admitted"}]
    assert http.get("/ai/models").json()["models"] == [_NEW_LITE]


def test_post_verify_removes_a_base_model_that_fails_definitively(monkeypatch):
    provider, _ = _client_and_provider(
        monkeypatch,
        [_SEED_LITE, _SEED_PREVIEW],
        respond=_by_model({_SEED_LITE: _sdk_exc("BadRequestError", 400)}),
    )
    http, _ = _app(provider)

    body = http.post("/ai/models/verify").json()

    assert {"model": _SEED_LITE, "outcome": "removed"} in body["results"]
    assert http.get("/ai/models").json()["models"] == [_SEED_PREVIEW]


def test_post_verify_without_a_configured_provider_is_a_200_with_the_fixed_message():
    def not_configured():
        from app.ai.provider import AIProviderNotConfigured

        raise AIProviderNotConfigured("AI_PROVIDER non configurato")

    http, _ = _app()
    http.app.dependency_overrides[ai_router.get_ai_provider] = not_configured

    resp = http.post("/ai/models/verify")

    assert resp.status_code == 200
    assert resp.json() == {"results": [], "message": "Provider AI non configurato."}


def test_post_verify_with_failing_listing_is_a_200_with_the_fixed_message(monkeypatch):
    provider, _ = _client_and_provider(monkeypatch, [], list_error=RuntimeError(_EXC_TEXT))
    http, _ = _app(provider)

    resp = http.post("/ai/models/verify")

    assert resp.status_code == 200
    assert resp.json() == {"results": [], "message": "Elenco dei modelli non disponibile in questo momento."}
    assert _EXC_TEXT not in resp.text


def test_post_verify_reports_when_the_outcomes_could_not_be_saved(monkeypatch):
    provider, _ = _client_and_provider(monkeypatch, [_NEW_STABLE])
    http, _ = _app(provider)
    monkeypatch.setattr(model_checks.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("sola lettura")))

    resp = http.post("/ai/models/verify")

    assert resp.status_code == 200
    body = resp.json()
    assert body["results"] == [{"model": _NEW_STABLE, "outcome": "admitted"}]
    assert body["message"] == "Esiti ottenuti ma non salvati: alla prossima apertura andranno rifatti."
    assert "sola lettura" not in resp.text


def test_post_verify_does_not_persist_the_candidates_the_deadline_skipped(monkeypatch):
    provider, _ = _client_and_provider(
        monkeypatch, [_NEW_STABLE, _NEW_STABLE_2, _NEW_LITE, "gemini-3.9-flash"], advance=31.0
    )
    http, _ = _app(provider)

    results = http.post("/ai/models/verify").json()["results"]

    assert len(results) == 4
    persisted = json.loads(model_checks.checks_path().read_text(encoding="utf-8"))["checks"]
    assert set(persisted) == {"gemini-3.9-flash", _NEW_STABLE_2}  # solo i sondati davvero


def test_post_verify_says_so_when_the_deadline_cut_some_candidates(monkeypatch):
    # Review T8f, M3: la scadenza ha tagliato due candidati su quattro: gli esiti ci sono, con un messaggio fisso.
    provider, _ = _client_and_provider(
        monkeypatch, [_NEW_STABLE, _NEW_STABLE_2, _NEW_LITE, "gemini-3.9-flash"], advance=31.0
    )
    http, _ = _app(provider)

    body = http.post("/ai/models/verify").json()

    assert len(body["results"]) == 4
    assert body["message"] == "Tempo scaduto: alcuni modelli non sono stati provati, riprova la verifica."


def test_a_second_verify_while_one_is_running_answers_at_once_without_probing_or_writing(monkeypatch):
    # Review T8f, I1: una verifica alla volta, altrimenti due sondano gli stessi candidati e l'ultima
    # scrittura vince.
    provider, client = _client_and_provider(monkeypatch, [_NEW_STABLE])
    http, _ = _app(provider)
    assert ai_router._VERIFY_LOCK.acquire(blocking=False)  # simula la prima verifica ancora in corso
    try:
        resp = http.post("/ai/models/verify")
    finally:
        ai_router._VERIFY_LOCK.release()

    assert resp.status_code == 200
    assert resp.json() == {"results": [], "message": "Verifica già in corso: attendi che termini."}
    assert client.interactions.calls == []  # nessuna sonda
    assert not model_checks.checks_path().exists()  # nessuna scrittura

    # Rilasciato il lock, la verifica successiva parte.
    assert http.post("/ai/models/verify").json()["results"] == [{"model": _NEW_STABLE, "outcome": "admitted"}]


def test_the_verify_lock_is_released_after_a_provider_failure(monkeypatch):
    provider, _ = _client_and_provider(monkeypatch, [], list_error=RuntimeError(_EXC_TEXT))
    http, _ = _app(provider)

    assert http.post("/ai/models/verify").json()["message"] == (
        "Elenco dei modelli non disponibile in questo momento."
    )

    assert ai_router._VERIFY_LOCK.acquire(blocking=False)  # libero: l'errore non l'ha lasciato preso
    ai_router._VERIFY_LOCK.release()


# --- validazione di `ai_model` (G) -----------------------------------------------


def test_validate_accepts_auto_the_seed_and_the_admitted_and_rejects_the_rest():
    model_checks.record_outcomes(
        {_NEW_STABLE: OUTCOME_ADMITTED, _NEW_LITE: OUTCOME_EXCLUDED, _NEW_STABLE_2: OUTCOME_RETRY}, now=_NOW
    )

    assert validate_ai_model("auto") == "auto"
    assert validate_ai_model(_SEED_LITE) == _SEED_LITE
    assert validate_ai_model(_NEW_STABLE) == _NEW_STABLE
    for name in (_NEW_LITE, _NEW_STABLE_2, "gemini-3.9-flash", "gemini-2.5-pro"):
        with pytest.raises(ValueError) as excinfo:
            validate_ai_model(name)
        assert str(excinfo.value) == _UNLISTED_AI_MODEL_MESSAGE


def test_validate_rejects_a_base_model_the_verification_excluded():
    model_checks.record_outcomes({_SEED_LITE: OUTCOME_EXCLUDED}, now=_NOW)

    with pytest.raises(ValueError):
        validate_ai_model(_SEED_LITE)
    assert validate_ai_model(_SEED_PREVIEW) == _SEED_PREVIEW


def test_validate_with_a_corrupt_file_falls_back_to_the_seed():
    model_checks.checks_path().write_text("{rotto", encoding="utf-8")

    assert validate_ai_model(_SEED_PREVIEW) == _SEED_PREVIEW
    with pytest.raises(ValueError):
        validate_ai_model(_NEW_STABLE)


def test_validation_makes_no_provider_call(monkeypatch):
    provider, client = _client_and_provider(monkeypatch, [_NEW_STABLE])
    model_checks.record_outcomes({_NEW_STABLE: OUTCOME_ADMITTED}, now=_NOW)
    http, factory = _app(provider)

    assert http.put("/settings", json={"ai_model": _NEW_STABLE}).status_code == 200
    assert http.put("/settings", json={"ai_model": _NEW_STABLE_2}).status_code == 422

    assert client.models.list_calls == 0 and client.interactions.calls == []
    with factory() as s:
        assert s.get(Settings, "ai_model").value == _NEW_STABLE


# --- catena di `auto` calcolata (F) ------------------------------------------------


def test_auto_follows_a_chain_that_includes_the_admitted_models_and_reads_the_file_per_question(monkeypatch):
    seen: list[list[str]] = []

    def respond(n, kwargs):
        seen.append(kwargs["model"])
        raise _sdk_exc("InternalServerError", 503)

    provider, client = _client_and_provider(monkeypatch, [], respond=respond)

    with pytest.raises(AIProviderUnavailable):
        provider.answer("domanda", None)
    assert client.interactions.models == list(AUTO_CHAIN)  # senza verifiche: la catena del seed

    model_checks.record_outcomes({_NEW_STABLE: OUTCOME_ADMITTED, _NEW_STABLE_2: OUTCOME_ADMITTED}, now=_NOW)
    client.interactions.calls.clear()

    with pytest.raises(AIProviderUnavailable):
        provider.answer("domanda", None)
    assert client.interactions.models == [_NEW_STABLE_2, _NEW_STABLE, _SEED_PREVIEW, _SEED_LITE]


def test_auto_with_a_corrupt_file_uses_the_seed_chain(monkeypatch):
    model_checks.checks_path().write_text("{rotto", encoding="utf-8")
    provider, client = _client_and_provider(monkeypatch, [], respond=lambda n, kw: (_ for _ in ()).throw(_sdk_exc("InternalServerError", 503)))

    with pytest.raises(AIProviderUnavailable):
        provider.answer("domanda", None)

    assert client.interactions.models == list(AUTO_CHAIN)


def test_an_excluded_or_retry_model_never_enters_the_chain(monkeypatch):
    model_checks.record_outcomes({_NEW_STABLE: OUTCOME_EXCLUDED, _NEW_STABLE_2: OUTCOME_RETRY}, now=_NOW)
    provider, client = _client_and_provider(monkeypatch, [], respond=lambda n, kw: (_ for _ in ()).throw(_sdk_exc("InternalServerError", 503)))

    with pytest.raises(AIProviderUnavailable):
        provider.answer("domanda", None)

    assert client.interactions.models == list(AUTO_CHAIN)


# --- catena di `auto` e elenco di Google (T8f-ter) ---------------------------------


def _always_503(n, kwargs):
    raise _sdk_exc("InternalServerError", 503)


def test_auto_skips_a_model_absent_from_the_google_listing(monkeypatch):
    model_checks.record_outcomes({_NEW_STABLE: OUTCOME_ADMITTED, _NEW_STABLE_2: OUTCOME_ADMITTED}, now=_NOW)
    # 3.8 ritirato da Google e il preview di base non elencato: restano 3.6 e il lite di base.
    provider, client = _client_and_provider(monkeypatch, [_NEW_STABLE, _SEED_LITE], respond=_always_503)

    with pytest.raises(AIProviderUnavailable):
        provider.answer("domanda", None)

    assert client.interactions.models == [_NEW_STABLE, _SEED_LITE]
    assert client.models.list_calls == 1  # una sola `models.list` per domanda


def _plain_answer(n, kwargs):
    return SimpleNamespace(id="i", output_text="ok", steps=[])


def test_auto_never_lists_the_models_for_an_explicit_model(monkeypatch):
    provider, client = _client_and_provider(monkeypatch, [_SEED_LITE], respond=_plain_answer)
    monkeypatch.setattr(gemini_module.settings, "ai_model", _SEED_PREVIEW)

    provider.answer("domanda", None)

    assert client.models.list_calls == 0
    assert client.interactions.models == [_SEED_PREVIEW]


def test_auto_drops_an_excluded_base_model_from_the_chain(monkeypatch):
    model_checks.record_outcomes({_SEED_PREVIEW: OUTCOME_EXCLUDED}, now=_NOW)
    provider, client = _client_and_provider(monkeypatch, [_SEED_LITE, _SEED_PREVIEW], respond=_always_503)

    with pytest.raises(AIProviderUnavailable):
        provider.answer("domanda", None)

    assert client.interactions.models == [_SEED_LITE]


def test_auto_with_an_empty_chain_falls_back_to_the_base_models_present_in_the_listing(monkeypatch):
    model_checks.record_outcomes({_SEED_LITE: OUTCOME_EXCLUDED, _SEED_PREVIEW: OUTCOME_EXCLUDED}, now=_NOW)
    provider, client = _client_and_provider(monkeypatch, [_SEED_LITE, _NEW_STABLE_2], respond=_always_503)

    with pytest.raises(AIProviderUnavailable):
        provider.answer("domanda", None)

    assert client.interactions.models == [_SEED_LITE]


def test_auto_with_no_usable_model_in_the_listing_gives_the_fixed_message_and_no_call(monkeypatch):
    provider, client = _client_and_provider(monkeypatch, [_NEW_STABLE_2, "gemini-2.5-pro"])

    with pytest.raises(AIProviderUnavailable) as excinfo:
        provider.answer("domanda", None)

    assert str(excinfo.value) == "provider Gemini non disponibile o sovraccarico"
    assert client.interactions.calls == []


def test_auto_with_a_failing_listing_uses_the_file_chain_without_intersection(monkeypatch):
    model_checks.record_outcomes({_NEW_STABLE: OUTCOME_ADMITTED}, now=_NOW)
    provider, client = _client_and_provider(
        monkeypatch, [], respond=_always_503, list_error=_sdk_exc("APITimeoutError")
    )

    with pytest.raises(AIProviderUnavailable) as excinfo:
        provider.answer("domanda", None)

    assert client.interactions.models == [_NEW_STABLE, _SEED_PREVIEW, _SEED_LITE]
    assert _EXC_TEXT not in str(excinfo.value)


def test_a_saved_model_that_left_the_listing_stays_in_use(monkeypatch):
    provider, client = _client_and_provider(monkeypatch, [_SEED_LITE], respond=_plain_answer)
    monkeypatch.setattr(gemini_module.settings, "ai_model", _NEW_STABLE)  # non piu' elencato

    answer = provider.answer("domanda", None)

    assert client.interactions.models == [_NEW_STABLE] and answer.model == _NEW_STABLE

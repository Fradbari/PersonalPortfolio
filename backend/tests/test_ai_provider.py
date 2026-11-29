"""Test per `app/ai/provider.py` + `app/ai/providers/gemini.py` (F6, ADR-0023).

Nessuna rete, nessun client Gemini reale. L'unico mock ammesso in questa fase e'
l'adapter/il client esterno del provider (ADR-0018 p.7, richiamato da ADR-0023
p.12): qui si fake-a il client `google-genai` sottostante (un `types.SimpleNamespace`
che imita la forma di `client.interactions.create()`) per esercitare il loop
manuale del vero `GeminiProvider.answer()` senza rete — mai il DB, mai il tool
registry (quelli restano testati su DB reale, vedi test_ai_tools.py)."""
from __future__ import annotations

import inspect
import json
from datetime import datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.ai.provider as provider_module
import app.ai.providers.gemini as gemini_module
from app.ai.provider import AIAnswer, AIProvider, AIProviderError, AIProviderNotConfigured, ToolCall, get_provider
from app.ai.providers.gemini import GeminiProvider
from app.db import Base
from app.models import Account


def _build_test_session():
    # Stesso pattern di test_ai_tools.py: SQLite in-memory, connessione unica condivisa.
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, future=True)
    return Session


# --- get_provider(): config assente/ignota -> errore esplicito, mai un crash ----


def test_get_provider_raises_when_ai_provider_empty(monkeypatch):
    monkeypatch.setattr(provider_module.settings, "ai_provider", "")
    monkeypatch.setattr(provider_module.settings, "ai_api_key", "key")
    monkeypatch.setattr(provider_module.settings, "ai_model", "gemini-3.1-flash-lite")

    with pytest.raises(AIProviderNotConfigured):
        get_provider()


def test_get_provider_raises_when_ai_api_key_empty(monkeypatch):
    monkeypatch.setattr(provider_module.settings, "ai_provider", "gemini")
    monkeypatch.setattr(provider_module.settings, "ai_api_key", "")
    monkeypatch.setattr(provider_module.settings, "ai_model", "gemini-3.1-flash-lite")

    with pytest.raises(AIProviderNotConfigured):
        get_provider()


def test_get_provider_raises_when_ai_model_empty(monkeypatch):
    monkeypatch.setattr(provider_module.settings, "ai_provider", "gemini")
    monkeypatch.setattr(provider_module.settings, "ai_api_key", "key")
    monkeypatch.setattr(provider_module.settings, "ai_model", "")

    with pytest.raises(AIProviderNotConfigured):
        get_provider()


def test_get_provider_raises_explicit_error_for_unknown_provider(monkeypatch):
    monkeypatch.setattr(provider_module.settings, "ai_provider", "not-a-real-provider")
    monkeypatch.setattr(provider_module.settings, "ai_api_key", "key")
    monkeypatch.setattr(provider_module.settings, "ai_model", "gemini-3.1-flash-lite")

    with pytest.raises(AIProviderError) as excinfo:
        get_provider()
    assert "not-a-real-provider" in str(excinfo.value)


def test_get_provider_returns_gemini_provider_when_configured(monkeypatch):
    monkeypatch.setattr(provider_module.settings, "ai_provider", "gemini")
    monkeypatch.setattr(provider_module.settings, "ai_api_key", "key")
    monkeypatch.setattr(provider_module.settings, "ai_model", "gemini-3.1-flash-lite")

    result = get_provider()

    assert isinstance(result, GeminiProvider)
    assert isinstance(result, AIProvider)


def test_gemini_provider_direct_construction_also_validates_config(monkeypatch):
    # Il contratto vale anche istanziando l'adapter direttamente, non solo via
    # get_provider() (nessuna via per bypassare il guardrail di configurazione).
    monkeypatch.setattr(gemini_module.settings, "ai_api_key", "")
    monkeypatch.setattr(gemini_module.settings, "ai_model", "gemini-3.1-flash-lite")

    with pytest.raises(AIProviderNotConfigured):
        GeminiProvider()


# --- contratto AIAnswer/ToolCall, rispettato da un fake AIProvider --------------


class _FakeProvider(AIProvider):
    def answer(self, question, session, history=None) -> AIAnswer:
        return AIAnswer(
            text="risposta finta",
            tool_calls=[ToolCall(name="get_accounts", args={}, result_summary="2 conti")],
            truncated=False,
        )


def test_fake_ai_provider_respects_the_answer_contract():
    fake = _FakeProvider()

    result = fake.answer("quanti conti ho?", session=None)

    assert isinstance(result, AIAnswer)
    assert result.text == "risposta finta"
    assert result.tool_calls == [ToolCall(name="get_accounts", args={}, result_summary="2 conti")]
    assert result.truncated is False


# --- GeminiProvider.answer(): loop manuale su un client Gemini fake -------------


def _configure_valid_settings(monkeypatch):
    monkeypatch.setattr(gemini_module.settings, "ai_api_key", "test-key")
    monkeypatch.setattr(gemini_module.settings, "ai_model", "gemini-3.1-flash-lite")


class _FakeInteractions:
    """Fake di `client.interactions` — imita solo la forma usata dal loop
    (`.create(**kwargs) -> oggetto con .id/.output_text/.steps`)."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        current = self._responses[0]
        if callable(current):
            # factory riusabile all'infinito (usata per il test del cap iterazioni):
            # mai "consumata" dalla lista, cosi' puo' rispondere per sempre.
            return current(kwargs)
        if len(self._responses) > 1:
            return self._responses.pop(0)
        return self._responses[0]


class _FakeClient:
    def __init__(self, responses):
        self.interactions = _FakeInteractions(responses)


def _text_interaction(text: str, interaction_id: str = "interaction-1"):
    return SimpleNamespace(id=interaction_id, output_text=text, steps=[])


def _function_call_interaction(name: str, arguments: dict, call_id: str = "call-1", interaction_id: str = "interaction-1"):
    step = SimpleNamespace(type="function_call", name=name, arguments=arguments, id=call_id)
    return SimpleNamespace(id=interaction_id, output_text="", steps=[step])


def test_gemini_provider_answer_returns_text_when_model_needs_no_tool(monkeypatch):
    _configure_valid_settings(monkeypatch)
    fake_client = _FakeClient([_text_interaction("non hai bisogno di alcun tool per questo")])
    fake_provider = GeminiProvider(client_factory=lambda: fake_client)

    result = fake_provider.answer("ciao", session=None)

    assert result.text == "non hai bisogno di alcun tool per questo"
    assert result.tool_calls == []
    assert result.truncated is False
    assert len(fake_client.interactions.calls) == 1
    first_call = fake_client.interactions.calls[0]
    assert first_call["model"] == "gemini-3.1-flash-lite"
    assert first_call["input"] == "ciao"
    assert "previous_interaction_id" not in first_call
    assert first_call["tools"]  # dichiarazioni tool passate al provider
    assert first_call["system_instruction"]  # system prompt presente


def test_gemini_provider_answer_executes_tool_and_returns_final_text(monkeypatch):
    _configure_valid_settings(monkeypatch)
    Session = _build_test_session()
    with Session() as session:
        session.add(Account(name="principale", display_name=None))
        session.commit()

    responses = [
        _function_call_interaction("get_accounts", {}, call_id="call-1", interaction_id="interaction-1"),
        _text_interaction("hai un conto: principale", interaction_id="interaction-2"),
    ]
    fake_client = _FakeClient(responses)
    fake_provider = GeminiProvider(client_factory=lambda: fake_client)

    with Session() as session:
        result = fake_provider.answer("quanti conti ho?", session)

    assert result.text == "hai un conto: principale"
    assert result.truncated is False
    assert len(result.tool_calls) == 1
    assert result.tool_calls[0].name == "get_accounts"
    assert "principale" in result.tool_calls[0].result_summary or "1" in result.tool_calls[0].result_summary

    calls = fake_client.interactions.calls
    assert len(calls) == 2
    # la seconda chiamata rimanda il risultato del tool con previous_interaction_id propagato
    assert calls[1]["previous_interaction_id"] == "interaction-1"
    second_input = calls[1]["input"]
    assert isinstance(second_input, list)
    assert second_input[0]["type"] == "function_result"
    assert second_input[0]["call_id"] == "call-1"
    assert second_input[0]["name"] == "get_accounts"


def test_gemini_provider_answer_coerces_date_string_args_to_datetime(monkeypatch):
    # I parametri con formato JSON-schema "date" arrivano dal modello come stringa
    # ISO; i tool si aspettano `datetime` (vedi app/ai/tools.py). Verifica che
    # l'adapter faccia la conversione prima di invocare il tool.
    _configure_valid_settings(monkeypatch)
    Session = _build_test_session()

    captured_args: dict = {}

    import app.ai.providers.gemini as gm

    original_tools = gm.TOOLS

    def _spy_list_transactions(session, **kwargs):
        captured_args.update(kwargs)
        return original_tools["list_transactions"](session, **kwargs)

    monkeypatch.setitem(gm.TOOLS, "list_transactions", _spy_list_transactions)

    responses = [
        _function_call_interaction(
            "list_transactions", {"date_from": "2026-01-01", "date_to": "2026-01-31"}, call_id="call-1"
        ),
        _text_interaction("nessuna transazione trovata"),
    ]
    fake_client = _FakeClient(responses)
    fake_provider = GeminiProvider(client_factory=lambda: fake_client)

    with Session() as session:
        fake_provider.answer("quanto ho speso a gennaio?", session)

    assert isinstance(captured_args["date_from"], datetime)
    assert captured_args["date_from"] == datetime(2026, 1, 1)
    assert isinstance(captured_args["date_to"], datetime)
    assert captured_args["date_to"] == datetime(2026, 1, 31)


def test_gemini_provider_malformed_date_arg_is_in_band_error_not_a_crash(monkeypatch):
    # Regressione (review finale, "mai un 500 non gestito", ADR-0023 p.8): un
    # flash-lite puo' emettere date non valide ("2026-13-01", "not-a-date", ecc.).
    # `datetime.fromisoformat` solleva ValueError: deve diventare lo stesso
    # risultato in-band di un tool che fallisce, non un'eccezione che sfugge da
    # answer() (il router mappa solo AIProviderError, tutto il resto e' un 500
    # generico non gestito).
    _configure_valid_settings(monkeypatch)

    responses = [
        _function_call_interaction("list_transactions", {"date_from": "not-a-date"}, call_id="call-1"),
        _text_interaction("nessuna transazione trovata, data non valida segnalata"),
    ]
    fake_client = _FakeClient(responses)
    fake_provider = GeminiProvider(client_factory=lambda: fake_client)

    result = fake_provider.answer("quanto ho speso il not-a-date?", session=None)

    assert result.text == "nessuna transazione trovata, data non valida segnalata"
    assert result.tool_calls[0].name == "list_transactions"
    assert "errore" in result.tool_calls[0].result_summary.lower()

    # Il modello deve vedere l'errore in-band nel function_result, non un crash.
    second_call_input = fake_client.interactions.calls[1]["input"]
    function_result = second_call_input[0]
    assert function_result["type"] == "function_result"
    result_payload = json.loads(function_result["result"][0]["text"])
    assert "error" in result_payload


def test_gemini_provider_answer_hits_iteration_cap_and_marks_truncated(monkeypatch):
    # Fake che chiede un tool all'infinito: mai testato sul client Gemini reale
    # (nessuna rete), verifica solo che il loop del vero GeminiProvider si fermi.
    _configure_valid_settings(monkeypatch)
    Session = _build_test_session()

    def _always_function_call(_kwargs):
        return _function_call_interaction("get_accounts", {})

    fake_client = _FakeClient([_always_function_call])
    fake_provider = GeminiProvider(client_factory=lambda: fake_client)

    with Session() as session:
        result = fake_provider.answer("domanda senza fine", session)

    assert result.truncated is True
    assert len(fake_client.interactions.calls) == GeminiProvider.MAX_ITERATIONS
    assert len(result.tool_calls) == GeminiProvider.MAX_ITERATIONS


def test_gemini_provider_wraps_transport_errors_as_provider_error(monkeypatch):
    _configure_valid_settings(monkeypatch)

    class _BrokenInteractions:
        def create(self, **kwargs):
            raise ConnectionError("timeout simulato")

    class _BrokenClient:
        def __init__(self):
            self.interactions = _BrokenInteractions()

    fake_provider = GeminiProvider(client_factory=lambda: _BrokenClient())

    with pytest.raises(AIProviderError):
        fake_provider.answer("ciao", session=None)


def test_gemini_provider_malformed_step_becomes_provider_error_not_raw_attribute_error(monkeypatch):
    # Regressione (review Task 3): uno step di forma inattesa (es. un futuro
    # drift dell'SDK che rimuove/rinomina un campo) deve diventare
    # AIProviderError, mai un AttributeError/TypeError grezzo propagato fuori
    # da answer() — la docstring del modulo promette esplicitamente questo.
    _configure_valid_settings(monkeypatch)

    malformed_step = SimpleNamespace(type="function_call", name="get_accounts")  # niente .id / .arguments
    malformed_interaction = SimpleNamespace(id="interaction-1", output_text="", steps=[malformed_step])
    fake_client = _FakeClient([malformed_interaction])
    fake_provider = GeminiProvider(client_factory=lambda: fake_client)

    with pytest.raises(AIProviderError):
        fake_provider.answer("ciao", session=None)


def test_gemini_provider_unknown_tool_name_reported_as_error_not_a_crash(monkeypatch):
    _configure_valid_settings(monkeypatch)

    responses = [
        _function_call_interaction("tool_che_non_esiste", {}, call_id="call-1"),
        _text_interaction("gestito senza crash"),
    ]
    fake_client = _FakeClient(responses)
    fake_provider = GeminiProvider(client_factory=lambda: fake_client)

    result = fake_provider.answer("ciao", session=None)

    assert result.text == "gestito senza crash"
    assert result.tool_calls[0].name == "tool_che_non_esiste"
    assert "errore" in result.tool_calls[0].result_summary.lower()


# --- niente import del SDK a livello di modulo (import lazy) --------------------


def test_gemini_module_does_not_import_sdk_at_module_level():
    # Solo statement `import`/`from` veri e propri a colonna zero, non
    # occorrenze del testo dentro docstring/commenti (che lo citano di proposito
    # per documentare la forma dell'SDK verificata).
    source = inspect.getsource(gemini_module)
    top_level_import_lines = [
        line for line in source.splitlines() if line.startswith(("import ", "from "))
    ]
    for line in top_level_import_lines:
        assert "google" not in line, f"import del SDK trovato a livello di modulo: {line!r}"


def test_max_iterations_is_five():
    assert GeminiProvider.MAX_ITERATIONS == 5


# --- T2 (ADR-0040 p.8): data corrente nel prompt di sistema ----------------------
#
# Orologio fermo sostituendo `clock._utcnow` (l'unico punto sostituibile, vedi
# test_clock.py); il fuso viene dalla chiave `timezone` di `/settings`. Il client Gemini
# resta il solito fake: l'unica cosa osservata e' la `system_instruction` di ogni chiamata.

from datetime import date, timezone  # noqa: E402 - blocco T2, import accanto ai test che li usano

from app.ai.providers.gemini import SYSTEM_PROMPT, current_date_line  # noqa: E402
from app.services import clock  # noqa: E402
from app.services import settings as settings_service  # noqa: E402
from app.services.settings import set_values  # noqa: E402


def _utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=timezone.utc)


def _freeze_clock(monkeypatch, instant: datetime) -> None:
    monkeypatch.setattr(clock, "_utcnow", lambda: instant)


def _system_instructions(fake_client) -> list[str]:
    return [call["system_instruction"] for call in fake_client.interactions.calls]


def test_system_instruction_is_the_constant_prompt_followed_by_the_date_line(monkeypatch):
    _configure_valid_settings(monkeypatch)
    _freeze_clock(monkeypatch, _utc(2026, 11, 30, 12, 0))
    fake_client = _FakeClient([_text_interaction("ok")])
    provider = GeminiProvider(client_factory=lambda: fake_client)

    provider.answer("che giorno e' oggi?", session=None)

    system = fake_client.interactions.calls[0]["system_instruction"]
    assert system.startswith(SYSTEM_PROMPT)
    assert current_date_line(date(2026, 11, 30)) in system
    # Solo prompt, riga vuota, riga della data: nessun'altra riga aggiunta.
    assert system == SYSTEM_PROMPT + "\n\n" + "Oggi è lunedì 2026-11-30."
    # `SYSTEM_PROMPT` resta una costante: la data non e' mai scritta dentro.
    assert "Oggi è" not in SYSTEM_PROMPT


def test_date_line_uses_the_default_timezone_across_the_italian_midnight(monkeypatch):
    # 23:30 UTC del 30 novembre = 00:30 del 1 dicembre a Roma (CET, UTC+1).
    _configure_valid_settings(monkeypatch)
    _freeze_clock(monkeypatch, _utc(2026, 11, 30, 23, 30))
    fake_client = _FakeClient([_text_interaction("ok")])
    provider = GeminiProvider(client_factory=lambda: fake_client)

    provider.answer("ciao", session=None)

    assert _system_instructions(fake_client)[0].endswith("Oggi è martedì 2026-12-01.")


def test_date_line_takes_the_timezone_from_the_session_settings(monkeypatch):
    # 03:30 UTC del 1 dicembre: a Roma e' gia' il 1 dicembre (martedi'), a New York
    # (EST, UTC-5) e' ancora il 30 novembre alle 22:30 (lunedi').
    _configure_valid_settings(monkeypatch)
    _freeze_clock(monkeypatch, _utc(2026, 12, 1, 3, 30))
    Session = _build_test_session()
    fake_client = _FakeClient([_text_interaction("ok")])
    provider = GeminiProvider(client_factory=lambda: fake_client)

    with Session() as session:
        set_values(session, {"timezone": "America/New_York"})
        provider.answer("ciao", session)
    provider.answer("ciao", session=None)  # controllo: con il fuso di default il giorno e' un altro

    from_session, from_default = _system_instructions(fake_client)
    assert from_session.endswith("Oggi è lunedì 2026-11-30.")
    assert from_default.endswith("Oggi è martedì 2026-12-01.")


@pytest.mark.parametrize(
    "day, expected",
    [
        (date(2026, 11, 30), "Oggi è lunedì 2026-11-30."),
        (date(2026, 12, 1), "Oggi è martedì 2026-12-01."),
        (date(2026, 12, 2), "Oggi è mercoledì 2026-12-02."),
        (date(2026, 12, 3), "Oggi è giovedì 2026-12-03."),
        (date(2026, 12, 4), "Oggi è venerdì 2026-12-04."),
        (date(2026, 12, 5), "Oggi è sabato 2026-12-05."),
        (date(2026, 12, 6), "Oggi è domenica 2026-12-06."),
    ],
    ids=["lunedi", "martedi", "mercoledi", "giovedi", "venerdi", "sabato", "domenica"],
)
def test_current_date_line_names_each_weekday_in_italian(day, expected):
    assert current_date_line(day) == expected


def test_date_is_computed_once_per_question_even_if_the_clock_crosses_midnight(monkeypatch):
    # La prima lettura e' un secondo prima della mezzanotte italiana (22:59:59 UTC = 23:59:59
    # del 30 a Roma), le successive un secondo dopo. Il loop fa 4 chiamate al provider:
    # se la data fosse ricalcolata a ogni giro, la quarta vedrebbe il 1 dicembre.
    _configure_valid_settings(monkeypatch)
    readings: list[int] = []

    def _clock_crossing_midnight() -> datetime:
        readings.append(1)
        if len(readings) == 1:
            return _utc(2026, 11, 30, 22, 59, 59)
        return _utc(2026, 11, 30, 23, 0, 1)

    monkeypatch.setattr(clock, "_utcnow", _clock_crossing_midnight)
    Session = _build_test_session()
    responses = [
        _function_call_interaction("get_accounts", {}, call_id="call-1", interaction_id="interaction-1"),
        _function_call_interaction("get_accounts", {}, call_id="call-2", interaction_id="interaction-2"),
        _function_call_interaction("get_accounts", {}, call_id="call-3", interaction_id="interaction-3"),
        _text_interaction("fatto", interaction_id="interaction-4"),
    ]
    fake_client = _FakeClient(responses)
    provider = GeminiProvider(client_factory=lambda: fake_client)

    with Session() as session:
        result = provider.answer("quanti conti ho?", session)

    assert result.text == "fatto"
    instructions = _system_instructions(fake_client)
    assert len(instructions) == 4
    assert len(set(instructions)) == 1
    assert all("2026-11-30" in system for system in instructions)
    assert instructions[0].endswith("Oggi è lunedì 2026-11-30.")
    # Controllo del setup: da qui in poi l'orologio di prova segna davvero il 1 dicembre.
    assert clock.local_now(clock.default_tz()).date() == date(2026, 12, 1)


def test_answer_without_session_never_opens_a_session_local(monkeypatch):
    _configure_valid_settings(monkeypatch)

    def _no_session_local():
        raise AssertionError("answer(session=None) non deve aprire una SessionLocal")

    monkeypatch.setattr(settings_service, "SessionLocal", _no_session_local)
    fake_client = _FakeClient([_text_interaction("risposta senza db")])
    provider = GeminiProvider(client_factory=lambda: fake_client)

    result = provider.answer("ciao", session=None)

    assert result.text == "risposta senza db"
    assert len(fake_client.interactions.calls) == 1


def test_only_date_and_weekday_reach_the_provider_not_the_timezone_name(monkeypatch):
    # Dopo `SYSTEM_PROMPT` non deve comparire il nome del fuso (ne' "Europe", ne' "America",
    # ne' un "/" di un nome IANA): verso il provider escono solo giorno e data. Verificato su
    # ogni chiamata del loop, con un fuso impostato nella sessione e senza sessione.
    _configure_valid_settings(monkeypatch)
    _freeze_clock(monkeypatch, _utc(2026, 12, 1, 3, 30))
    Session = _build_test_session()
    responses = [
        _function_call_interaction("get_accounts", {}, call_id="call-1", interaction_id="interaction-1"),
        _text_interaction("ok", interaction_id="interaction-2"),
    ]
    fake_client = _FakeClient(responses)
    provider = GeminiProvider(client_factory=lambda: fake_client)

    with Session() as session:
        set_values(session, {"timezone": "America/New_York"})
        provider.answer("quanti conti ho?", session)
    provider.answer("ciao", session=None)

    instructions = _system_instructions(fake_client)
    assert len(instructions) == 3
    for system in instructions:
        assert system.startswith(SYSTEM_PROMPT)
        tail = system[len(SYSTEM_PROMPT):]
        assert "Europe" not in tail
        assert "America" not in tail
        assert "/" not in tail

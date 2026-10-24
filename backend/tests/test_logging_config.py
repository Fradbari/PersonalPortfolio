"""Logging applicativo: LOG_LEVEL e pavimento WARNING sui logger di terze parti (ADR-0036).

Regola di scrittura di questo file: `configure_logging()` usa `basicConfig(force=True)`, che
RIMUOVE E CHIUDE gli handler del root, compreso quello che `caplog` ha installato prima del
test. Quindi qui NON si usa `caplog`: dove serve osservare un'emissione, l'handler di cattura
si installa sul root DOPO `configure_logging()` (o sul logger `app.logging_config`, che `force`
non tocca) e viene rimosso a fine test; un'asserzione "nessun record" senza handler
funzionante sarebbe verde per il motivo sbagliato. Livelli e handler del root si ripristinano
con la fixture autouse `_isolate_logging` (conftest.py).
"""
import ast
import json
import logging
import subprocess
import sys
from pathlib import Path

import pytest

from app.config import Settings, settings
from app.logging_config import THIRD_PARTY_FLOOR, configure_logging
from app.services.settings import WHITELIST

# Valori finti e innocui: stesse due voci di blacklist che transitano davvero nelle catene
# (folder id nella `q` di Drive, AI_API_KEY nelle richieste Gemini).
FOLDER_SENTINEL = "FOLDER-SENTINEL-123"
AI_KEY_SENTINEL = "AIKEY-SENTINEL-456"


class _Capture(logging.Handler):
    """Handler di cattura a livello DEBUG: raccoglie i record effettivamente emessi."""

    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record):
        self.records.append(record)

    def messages(self) -> list[str]:
        return [r.getMessage() for r in self.records]

    def attach(self) -> None:
        """Installa l'handler sul root. Va chiamato DOPO `configure_logging()`: `force=True`
        rimuoverebbe un handler installato prima."""
        logging.getLogger().addHandler(self)


@pytest.fixture
def capture():
    """Handler di cattura (non ancora installato: il test chiama `.attach()` dopo la
    configurazione). Lo rimuove dal root a fine test."""
    handler = _Capture()
    try:
        yield handler
    finally:
        logging.getLogger().removeHandler(handler)


def _from_floor(record: logging.LogRecord) -> bool:
    return any(record.name == f or record.name.startswith(f + ".") for f in THIRD_PARTY_FLOOR)


# ---- lista del pavimento ---------------------------------------------------------


def test_floor_is_closed_list_of_eight_names():
    assert len(THIRD_PARTY_FLOOR) == 8
    assert set(THIRD_PARTY_FLOOR) == {
        "google", "googleapiclient", "google_auth_httplib2", "urllib3",
        "google_genai", "httpx", "httpcore", "httplib2",
    }


# Script eseguito in un interprete NUOVO: `configure_logging()` chiama `getLogger(nome)` sugli
# otto nomi e li crea nel dict, quindi un controllo di esistenza fatto in-process dopo (o anche
# prima, con app.main gia' importato dalla raccolta) sarebbe verde anche se una libreria
# rinominasse il proprio logger. Qui il dict e' popolato solo dalle librerie.
_LIBS_PROBE = """
import json, logging
import google.auth
import google.oauth2._client
import google.api_core.exceptions
import googleapiclient.discovery
import googleapiclient.http
import google_auth_httplib2
import urllib3
import httpx
import httpcore
import httplib2
from google import genai
print(json.dumps(sorted(logging.root.manager.loggerDict)))
"""


def test_floor_names_exist_in_logger_dict_after_importing_libraries():
    done = subprocess.run(
        [sys.executable, "-I", "-c", _LIBS_PROBE],
        capture_output=True, text=True, timeout=120, check=False,
    )
    assert done.returncode == 0, done.stderr
    present = set(json.loads(done.stdout.strip().splitlines()[-1]))
    # httplib2 non usa `logging` affatto: atteso assente, non si asserisce la presenza.
    for name in THIRD_PARTY_FLOOR:
        if name == "httplib2":
            continue
        assert name in present, f"il logger '{name}' non compare piu' nel dict: libreria rinominata?"
    # google.genai NON esiste: la libreria si registra come google_genai (underscore).
    assert "google.genai" not in present


def _import_floor_libraries():
    import google.api_core.exceptions  # noqa: F401
    import google.auth  # noqa: F401
    import google.oauth2._client  # noqa: F401
    import google_auth_httplib2  # noqa: F401
    import googleapiclient.discovery  # noqa: F401
    import googleapiclient.http  # noqa: F401
    import httpcore  # noqa: F401
    import httpx  # noqa: F401
    import urllib3  # noqa: F401
    from google import genai  # noqa: F401


def test_every_real_child_of_a_floor_name_is_at_or_above_warning():
    _import_floor_libraries()
    configure_logging("DEBUG")
    seen = []
    for name, entry in list(logging.root.manager.loggerDict.items()):
        if not isinstance(entry, logging.Logger):
            continue  # PlaceHolder: non e' un logger vero
        if any(name == floor or name.startswith(floor + ".") for floor in THIRD_PARTY_FLOOR):
            seen.append(name)
            assert entry.getEffectiveLevel() >= logging.WARNING, (
                f"{name}: livello efficace {entry.getEffectiveLevel()} sotto il pavimento"
            )
    # Non vacuo: i figli reali di googleapiclient e google ci sono davvero (gli altri nomi del
    # pavimento sono coperti dal ciclo sopra, ma senza garanzia di avere figli).
    assert any(n.startswith("googleapiclient.") for n in seen)
    assert any(n.startswith("google.") for n in seen)


# ---- il pavimento sui livelli (non sui record) ------------------------------------


@pytest.mark.parametrize("name", THIRD_PARTY_FLOOR)
def test_floor_holds_even_with_log_level_debug(name):
    configure_logging("DEBUG")
    lg = logging.getLogger(name)
    assert lg.getEffectiveLevel() >= logging.WARNING
    assert lg.isEnabledFor(logging.DEBUG) is False


def test_floor_does_not_lower_a_higher_level():
    configure_logging("ERROR")
    assert logging.getLogger("httpx").getEffectiveLevel() == logging.ERROR
    assert logging.getLogger("app.test_canary").getEffectiveLevel() == logging.ERROR


# ---- controllo negativo: la batteria sa fallire -----------------------------------


def test_negative_control_logger_outside_floor_emits_at_debug(capture):
    configure_logging("DEBUG")
    capture.attach()
    canary = logging.getLogger("app.test_canary")
    assert canary.isEnabledFor(logging.DEBUG) is True
    canary.debug("canary-record")
    assert "canary-record" in capture.messages()


# ---- test con sentinella, uno per famiglia ----------------------------------------


def test_drive_chain_sentinel_folder_id_is_not_emitted_at_debug(capture):
    import googleapiclient.discovery  # noqa: F401 -- registra i logger reali

    configure_logging("DEBUG")
    capture.attach()
    q = f"name contains 'portfolio_backup_' and '{FOLDER_SENTINEL}' in parents"
    logging.getLogger("googleapiclient.discovery").debug("URL being requested: GET ...?q=%s", q)
    logging.getLogger("urllib3.connectionpool").debug("GET /drive/v3/files?q=%s", q)
    logging.getLogger("google.oauth2._client").debug("Token exchange for %s", FOLDER_SENTINEL)
    # l'handler funziona (altrimenti l'assenza qui sotto non proverebbe niente)
    logging.getLogger("app.test_canary").debug("canary-record")
    assert "canary-record" in capture.messages()
    assert not any(_from_floor(r) for r in capture.records)
    assert not any(FOLDER_SENTINEL in m for m in capture.messages())


def test_ai_chain_sentinel_api_key_is_not_emitted_at_debug(capture):
    import httpx  # noqa: F401 -- registra il logger reale

    configure_logging("DEBUG")
    capture.attach()
    httpx_logger = logging.getLogger("httpx")
    httpx_logger.info("HTTP Request: POST https://example.invalid/?key=%s", AI_KEY_SENTINEL)
    httpx_logger.debug("request headers key=%s", AI_KEY_SENTINEL)
    logging.getLogger("httpcore.http11").debug("send_request_headers key=%s", AI_KEY_SENTINEL)
    logging.getLogger("google_genai._api_client").debug("key=%s", AI_KEY_SENTINEL)
    logging.getLogger("app.test_canary").debug("canary-record")
    assert "canary-record" in capture.messages()
    assert not any(_from_floor(r) for r in capture.records)
    assert not any(AI_KEY_SENTINEL in m for m in capture.messages())


# ---- validazione di LOG_LEVEL -----------------------------------------------------


@pytest.mark.parametrize("bad", ["verbose", "", "12"])
def test_invalid_level_falls_back_to_info_and_warns_naming_the_value(bad):
    # Handler sul logger `app.logging_config` (force lavora solo sul root): il warning esce
    # durante la chiamata, prima che un handler sul root possa essere installato.
    handler = _Capture()
    lg = logging.getLogger("app.logging_config")
    lg.addHandler(handler)
    try:
        applied = configure_logging(bad)
    finally:
        lg.removeHandler(handler)
    assert applied == logging.INFO
    assert logging.getLogger().level == logging.INFO
    warnings = [r for r in handler.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert repr(bad) in warnings[0].getMessage()


def test_invalid_level_does_not_raise_and_keeps_floor():
    configure_logging("verbose")
    assert logging.getLogger("httpx").isEnabledFor(logging.INFO) is False


@pytest.mark.parametrize("raw,expected", [("debug", logging.DEBUG), (" Warning ", logging.WARNING), ("ERROR", logging.ERROR)])
def test_valid_level_is_case_insensitive_and_does_not_warn(raw, expected):
    handler = _Capture()
    lg = logging.getLogger("app.logging_config")
    lg.addHandler(handler)
    try:
        applied = configure_logging(raw)
    finally:
        lg.removeHandler(handler)
    assert applied == expected and logging.getLogger().level == expected
    assert handler.records == []


def test_level_none_reads_settings(monkeypatch):
    monkeypatch.setattr(settings, "log_level", "ERROR")
    assert configure_logging() == logging.ERROR
    assert logging.getLogger().level == logging.ERROR


# ---- force=True ------------------------------------------------------------------


def test_force_replaces_handlers_already_on_root():
    class _Marker(logging.Handler):
        closed = False

        def emit(self, record):
            pass

        def close(self):
            self.closed = True
            super().close()

    marker = _Marker()
    root = logging.getLogger()
    root.addHandler(marker)  # senza force=True, basicConfig sarebbe un no-op silenzioso
    configure_logging("INFO")
    assert marker not in root.handlers and marker.closed is True
    assert len(root.handlers) == 1
    assert isinstance(root.handlers[0], logging.StreamHandler)
    assert root.handlers[0].stream is sys.stdout


# ---- cablaggio e configurazione ----------------------------------------------------


def test_main_calls_configure_logging_at_module_level_before_any_definition():
    main_src = Path(__file__).resolve().parent.parent / "app" / "main.py"
    body = ast.parse(main_src.read_text(encoding="utf-8")).body
    call_idx = next(
        (
            i for i, node in enumerate(body)
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
            and getattr(node.value.func, "id", None) == "configure_logging"
        ),
        None,
    )
    assert call_idx is not None, "configure_logging() non e' chiamata a livello di modulo in main.py"
    last_import = max(i for i, n in enumerate(body) if isinstance(n, (ast.Import, ast.ImportFrom)))
    first_def = min(i for i, n in enumerate(body) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
    assert last_import < call_idx < first_def


def test_log_level_is_infrastructure_env_not_a_settings_whitelist_key():
    assert Settings.model_fields["log_level"].default == "INFO"
    assert "log_level" not in WHITELIST

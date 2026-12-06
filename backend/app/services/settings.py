"""Registro whitelist/blacklist e accessor per le impostazioni utente (F9, ADR-0027).

`settings` (la tabella, `app.models.Settings`) e' key/value: il tipo si applica qui,
in lettura, non nello schema. Questo modulo non conosce l'HTTP: router e UI
(`GET`/`PUT /settings`, T3) e riaggancio dei consumer esistenti (`import_min_year`,
`backup_retention`, `backup_on_startup`, T4/T5) sono fuori scope.

Precedenza di lettura (`get_effective`): DB > env > default (ADR-0027 p.3). Le quattro
chiavi senza equivalente in `app.config` (`theme`, `metabase_url`,
`ai_history_max_turns`, `timezone`) usano un default letterale; le altre tre usano il
valore gia' esistente su `app.config.settings` come bootstrap env.

Voce `validate` (opzionale): callable che `set_values` applica al valore grezzo di una
chiave prima di scrivere; solleva `ValueError` se non e' accettabile (oggi solo `timezone`,
ADR-0040 p.9, e `ai_model`, ADR-0040 p.11). Le altre chiavi non la dichiarano e non cambiano comportamento.

Nota: `ai_history_max_turns` entra in whitelist ora ma non ha ancora nessun
consumatore — verra' letto dall'adapter AI solo con la persistenza chat di F14.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.ai import model_checks
from app.ai.models import AUTO_MODEL, MODEL_ALLOWLIST
from app.config import settings as app_settings
from app.db import SessionLocal
from app.models import Settings
from app.services.clock import DEFAULT_TZ, validate_timezone

# Nome del modello AI (ADR-0040 p.11): lettere, cifre, punto e trattino, 1-64 caratteri, primo
# carattere alfanumerico. Solo la forma: nessuna chiamata di rete in scrittura, il valore non
# viene mai confrontato con l'elenco del provider. `fullmatch`: nessuna tolleranza per un
# "a capo" finale (il `$` da solo lo accetterebbe).
_AI_MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.\-]{0,63}")
_INVALID_AI_MODEL_MESSAGE = (
    "Nome del modello non valido: usa lettere, cifre, punto e trattino "
    "(da 1 a 64 caratteri, il primo lettera o cifra)."
)


_UNLISTED_AI_MODEL_MESSAGE = (
    "Nome del modello non tra quelli selezionabili: scegli «Automatico» o un modello dell'elenco."
)


def validate_ai_model(name: object) -> str:
    """Ritorna `name` se ammesso, altrimenti `ValueError` con messaggio fisso (mai il valore
    ricevuto). Il router `/settings` lo mappa a 422. Ammessi (ADR-0040 p.12 e p.13): `auto`, i nomi
    del seed (`MODEL_ALLOWLIST`) e quelli ammessi dalla verifica (`model_checks`, file accanto al DB);
    un nome ben formato ma fuori elenco e' rifiutato in scrittura. Letto SENZA rete: l'elenco vivo di
    Google non si interroga in scrittura (ADR-0040 p.11), quindi un modello ammesso e poi sparito da
    Google si puo' ancora salvare; la prima domanda lo scopre. Un valore gia' salvato fuori elenco non
    passa da qui e resta in uso (la lettura non valida)."""
    if not isinstance(name, str) or _AI_MODEL_RE.fullmatch(name) is None:
        raise ValueError(_INVALID_AI_MODEL_MESSAGE)
    if name != AUTO_MODEL and name not in model_checks.allowed_models(MODEL_ALLOWLIST):
        raise ValueError(_UNLISTED_AI_MODEL_MESSAGE)
    return name


WHITELIST: dict[str, dict[str, Any]] = {
    "theme": {
        "type": str,
        "default": "system",
        "env_attr": None,
        "applies_when": "immediato",
    },
    "metabase_url": {
        "type": str,
        "default": "http://localhost:3000",
        "env_attr": None,
        "applies_when": "immediato (solo destinazione link)",
    },
    "ai_history_max_turns": {
        "type": int,
        "default": 6,
        "env_attr": None,
        "applies_when": "immediato, dalla domanda successiva",
    },
    "import_min_year": {
        "type": int,
        "default": None,  # inutilizzato: env_attr e' sempre valorizzato da app.config
        "env_attr": "import_min_year",
        "applies_when": "immediato, dal prossimo import",
    },
    "backup_retention": {
        "type": int,
        "default": None,
        "env_attr": "backup_retention",
        "applies_when": "immediato, dal prossimo backup",
    },
    "backup_on_startup": {
        "type": bool,
        "default": None,
        "env_attr": "backup_on_startup",
        "applies_when": "solo al boot successivo",
    },
    "timezone": {
        "type": str,
        "default": DEFAULT_TZ,  # "Europe/Rome"
        "env_attr": None,
        "applies_when": "immediato, dalla domanda successiva",
        "validate": validate_timezone,
    },
    "ai_model": {
        "type": str,
        "default": None,  # inutilizzato: env_attr e' sempre valorizzato da app.config
        "env_attr": "ai_model",
        "applies_when": "immediato, dalla domanda successiva",
        "validate": validate_ai_model,
    },
}

BLACKLIST: frozenset[str] = frozenset(
    {"ai_api_key", "google_oauth_token_path", "gdrive_backup_folder_id"}
)


def _coerce(value: Any, type_: type) -> Any:
    """Applica il tipo dichiarato in whitelist a un valore letto da stringa (DB/env)
    o gia' tipizzato (env pydantic). `bool("false")` in Python vale `True`: per questo
    il caso bool va gestito esplicitamente invece di chiamare `type_(value)`."""
    if value is None:
        return None
    if type_ is bool:
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("1", "true", "yes", "on")
    return type_(value)


def _to_storage_string(value: Any) -> str | None:
    """Inverso di `_coerce` per bool: rappresentazione canonica "true"/"false",
    non lo str() di Python ("True"/"False"), per restare coerente con quanto
    `_coerce` sa poi rileggere da DB."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def get_effective(key: str, session: Session | None = None) -> tuple[Any, str]:
    """Valore effettivo di `key` e sua provenienza (`"db"` | `"env"` | `"default"`).

    Con `session=None` apre una `SessionLocal()` propria e la chiude in `finally`:
    serve al thread di avvio e a un futuro dry-run, che non hanno una sessione da
    passare (T4/T5).
    """
    if key not in WHITELIST:
        raise ValueError(f"chiave non in whitelist: {key}")

    spec = WHITELIST[key]
    type_ = spec["type"]

    owns_session = session is None
    if owns_session:
        session = SessionLocal()
    try:
        row = session.get(Settings, key)
        if row is not None and row.value is not None:
            return _coerce(row.value, type_), "db"

        env_attr = spec["env_attr"]
        if env_attr is not None:
            return _coerce(getattr(app_settings, env_attr), type_), "env"

        return _coerce(spec["default"], type_), "default"
    finally:
        if owns_session:
            session.close()


def set_values(session: Session, mapping: dict[str, Any]) -> None:
    """Scrive `mapping` (solo chiavi whitelist) in una singola transazione: se una
    sola chiave non e' whitelist, o un suo valore non supera la `validate` della chiave,
    non scrive nulla."""
    for key in mapping:
        if key not in WHITELIST:
            raise ValueError(f"chiave non in whitelist: {key}")

    # Validazione di TUTTE le chiavi prima di toccare la sessione: un valore non valido
    # (ValueError, messaggio fisso senza il valore) non lascia nulla di scritto, qualunque
    # sia la posizione della chiave nel mapping.
    for key, value in mapping.items():
        validate = WHITELIST[key].get("validate")
        if validate is not None:
            validate(value)

    try:
        now = datetime.utcnow()
        for key, value in mapping.items():
            type_ = WHITELIST[key]["type"]
            str_value = _to_storage_string(_coerce(value, type_))
            row = session.get(Settings, key)
            if row is None:
                session.add(Settings(key=key, value=str_value, updated_at=now))
            else:
                row.value = str_value
                row.updated_at = now
        session.commit()
    except Exception:
        session.rollback()
        raise

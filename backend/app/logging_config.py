"""Logging applicativo (debito 4, ADR-0036).

`configure_logging()` e' chiamata a livello di modulo da `app/main.py`, subito dopo gli
import (non nel `lifespan`: i log emessi durante l'import dei router andrebbero persi).

Due scelte non ovvie, entrambe motivate nell'ADR:

- `basicConfig(force=True)`: senza, la chiamata e' un no-op SILENZIOSO se il root ha gia'
  almeno un handler. `force` rimuove e chiude gli handler del root e ne installa uno, cosi'
  il risultato non dipende da chi e' arrivato prima. Non tocca i logger `uvicorn.*`
  (handler propri, `propagate: False`): nessun doppio log. Conseguenza per i test: l'handler
  di `caplog` installato PRIMA della chiamata sparisce (vedi tests/conftest.py).
- Pavimento WARNING sui logger di terze parti: `LOG_LEVEL=DEBUG` non puo' abbassarlo.
  `googleapiclient.discovery` a DEBUG logga `URL being requested` con il folder id, e
  `httpx` logga a INFO ogni richiesta verso Gemini (regola 7 / ADR-0027 p.6).
"""
import logging
import sys

from app.config import settings

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
DEFAULT_LEVEL = "INFO"
_LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}

# Lista chiusa, otto nomi, verificati dentro l'immagine leggendo
# `logging.root.manager.loggerDict` dopo l'import delle librerie (ADR-0036 p.4).
# Nomi PADRE: i figli ereditano per gerarchia solo se non hanno un livello proprio
# (il test di esistenza controlla i figli reali). Una libreria nuova che logghi segreti
# va aggiunta qui, con il suo test.
THIRD_PARTY_FLOOR = (
    # catena Drive
    "google",  # padre di google.auth*, google.oauth2* (scambio token), google.api_core*
    "googleapiclient",  # .discovery logga a DEBUG la riga con il folder id
    "google_auth_httplib2",
    "urllib3",
    # catena AI
    "google_genai",  # con l'underscore: e' cosi' che si registra (`google.genai` non esiste)
    "httpx",  # INFO: una riga per ogni richiesta HTTP, quindi per ogni chiamata a Gemini
    "httpcore",
    # httplib2 NON usa `logging` affatto (verificato): pavimento difensivo, non attivo.
    # E' l'unico nome atteso ASSENTE da loggerDict.
    "httplib2",
)

logger = logging.getLogger(__name__)


def configure_logging(level: str | None = None) -> int:
    """Configura il root logger e alza a WARNING i logger di terze parti.

    `level=None` -> `settings.log_level`. Un valore non riconosciuto ("verbose", "", "12")
    non solleva e non spegne il logging: ricade su INFO ed emette un warning che nomina il
    valore rifiutato. Ritorna il livello numerico applicato al root.
    """
    requested = settings.log_level if level is None else level
    normalized = requested.strip().upper() if isinstance(requested, str) else None
    rejected = normalized not in _LEVELS
    numeric = _LEVELS[DEFAULT_LEVEL] if rejected else _LEVELS[normalized]

    logging.basicConfig(level=numeric, stream=sys.stdout, format=LOG_FORMAT, force=True)

    floor = max(numeric, logging.WARNING)
    for name in THIRD_PARTY_FLOOR:
        logging.getLogger(name).setLevel(floor)

    if rejected:
        logger.warning("LOG_LEVEL non riconosciuto (%r): uso %s.", requested, DEFAULT_LEVEL)
    return numeric

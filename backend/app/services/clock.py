"""Orologio dell'utente: fuso orario IANA e "adesso" locale (ADR-0040 p.9).

Il fuso e' l'impostazione `timezone` di `/settings` (nota del 2026-11-29 su ADR-0027).
Le date del DB sono naive e locali: `local_now` produce un istante dello stesso tipo, cosi'
data nel prompt AI, finestra dei pannelli e probe Drive confrontano valori omogenei.

A livello di modulo solo libreria standard: `app.services.settings` importa
`validate_timezone` da qui, quindi `get_effective` si importa dentro `user_tz` (nessun ciclo).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from functools import lru_cache
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo, available_timezones

if TYPE_CHECKING:  # solo per i tipi: nessun import a runtime
    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

DEFAULT_TZ = "Europe/Rome"

# Messaggio fisso: non ripete mai il valore ricevuto (finisce nel `detail` del 422 di
# `PUT /settings` e nei log).
_INVALID_TZ_MESSAGE = "Fuso orario non valido: usa un nome IANA, per esempio Europe/Rome."


def _utcnow() -> datetime:
    """Istante corrente in UTC, aware. E' l'unico punto che i test sostituiscono."""
    return datetime.now(timezone.utc)


@lru_cache(maxsize=1)
def _known_timezones() -> frozenset[str]:
    """Nomi IANA disponibili su questa macchina, calcolati una volta sola (la scansione
    dei file di zona costa). Confronto esatto: stesso esito su Windows (con `tzdata`) e su Linux."""
    return frozenset(available_timezones())


def validate_timezone(name: object) -> str:
    """Ritorna `name` se e' un nome IANA noto, altrimenti `ValueError` con messaggio fisso.

    Niente `ZoneInfo(name)` per validare: con input arbitrari solleva `ZoneInfoNotFoundError`
    (un `KeyError`) o `ValueError` a seconda della forma (path assoluti, `..`), e su Windows
    e Linux il confronto per maiuscole/minuscole puo' differire. Il test di appartenenza
    all'insieme e' deterministico e non tocca mai il filesystem con il valore ricevuto.
    """
    if not isinstance(name, str) or name not in _known_timezones():
        raise ValueError(_INVALID_TZ_MESSAGE)
    return name


def default_tz() -> ZoneInfo:
    return ZoneInfo(DEFAULT_TZ)


def user_tz(session: Session | None) -> ZoneInfo:
    """Fuso dell'utente (impostazione `timezone`), con ripiego sul fuso di default.

    Con `session is None` ritorna il default **senza** leggere le impostazioni:
    `get_effective(..., session=None)` aprirebbe una `SessionLocal` propria, che per i
    chiamanti senza sessione (test, script) non e' voluta. Un valore non valido nel DB
    (scritto fuori da `PUT /settings`) non rompe la domanda: warning senza il valore, poi default.
    """
    if session is None:
        return default_tz()

    from app.services.settings import get_effective  # locale: evita il ciclo con settings.py

    value, _source = get_effective("timezone", session)
    try:
        return ZoneInfo(validate_timezone(value))
    except (ValueError, KeyError):
        # KeyError = ZoneInfoNotFoundError: nome noto ma dati di zona illeggibili. Non esce da qui.
        logger.warning("Fuso orario nelle impostazioni non utilizzabile: uso %s.", DEFAULT_TZ)
        return default_tz()


def local_now(tz: ZoneInfo) -> datetime:
    """Adesso nel fuso `tz`, naive (senza `tzinfo`) come le date del DB."""
    return _utcnow().astimezone(tz).replace(tzinfo=None)

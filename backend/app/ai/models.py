"""Modelli AI selezionabili, regola dei candidati e catena dell'opzione `auto` (ADR-0040 p.12 e p.13).

Modulo senza import dall'app: lo importano sia l'adapter Gemini sia `app.services.settings`
(validazione di `ai_model`) sia `app.ai.model_checks`, e `gemini.py` importa gia' `settings`, quindi un
import nel verso opposto sarebbe circolare.

`MODEL_ALLOWLIST` e' il SEED (ADR-0040 p.13): i modelli con cui l'app funziona anche senza alcuna
verifica. Un modello entra nel seed solo se (1) ha la riga "Free of charge" sulla pagina prezzi
ufficiale (`aistudio.google.com/docs/pricing`) e (2) supera una sonda dal vivo a due passaggi (chiamata
con un tool finto, poi il risultato rimandato nella forma esatta dell'adapter). Sonda del 2026-11-29:
ammessi `gemini-3.5-flash-lite` e `gemini-3-flash-preview`. Gli altri modelli che Google elenca e che la
regola dei candidati (`is_candidate`) riconosce non si aggiungono piu' a mano: li ammette la verifica a
un clic di `/impostazioni` (`POST /ai/models/verify`), e l'esito vive in un file accanto al DB
(`app.ai.model_checks`). Sempre esclusi dalla regola: famiglia 2.5, alias `-latest`, Pro, `gemini-4-*`
con nome in codice, `customtools`, modelli non di testo."""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import NamedTuple

# Valore di `ai_model` che attiva la catena di ripiego.
AUTO_MODEL = "auto"

# Esiti di una verifica (persistiti in `ai_model_checks.json`, restituiti da `POST /ai/models/verify`).
OUTCOME_ADMITTED = "admitted"  # la sonda a due passaggi e' riuscita: il modello entra nell'elenco
OUTCOME_EXCLUDED = "excluded"  # 400/403/404, o 429 con quota zero: non utilizzabile sul piano gratuito
OUTCOME_RETRY = "retry"  # 503, timeout, altri 429, caso non classificato: da riprovare
OUTCOMES = (OUTCOME_ADMITTED, OUTCOME_EXCLUDED, OUTCOME_RETRY)
# Esiti SOLO riportati da `POST /ai/models/verify`, mai scritti nel file (T8f-ter, ADR-0040 p.13):
# "removed" = esito definitivo su un modello che era nell'elenco (si scrive come "excluded");
# "kept" = nessuna risposta (503, timeout, altro 429) su un modello che era nell'elenco: resta com'e'.
# "confirmed" = la sonda riesce su un modello che era gia' nell'elenco (si scrive come "admitted").
OUTCOME_REMOVED = "removed"
OUTCOME_KEPT = "kept"
OUTCOME_CONFIRMED = "confirmed"

# Seed: modelli proponibili all'utente anche senza verifiche (intersecati con `client.models.list()`
# da `GET /ai/models`).
MODEL_ALLOWLIST: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-3-flash-preview",
)

# Regola dei candidati (ADR-0040 p.13, A): UNA sola espressione chiusa. Ogni altro suffisso o prefisso
# (`-latest`, `-pro`, `-image`, `-live`, `-tts`, `-customtools`, nomi in codice come `gemini-4-orca`,
# date `-09-2025`, ...) la rende falsa, quindi non serve un elenco di parole vietate da tenere
# aggiornato. `[0-9]` e non `\d` (cifre Unicode); `fullmatch` e non `$` (un a capo finale passerebbe).
_CANDIDATE_RE = re.compile(r"gemini-([0-9]+)(?:\.([0-9]+))?-flash(-lite)?(-preview)?")
_MIN_MAJOR_VERSION = 3


class CandidateInfo(NamedTuple):
    version: tuple[int, int]  # (maggiore, minore): `gemini-3-flash-preview` -> (3, 0)
    lite: bool
    preview: bool


def parse_candidate(name: str) -> CandidateInfo | None:
    """Versione, famiglia e stadio di un nome candidato, oppure None se il nome non e' un candidato:
    famiglie `flash` e `flash-lite`, anche `-preview`, versione maggiore >= 3, nessun altro suffisso.
    Il prefisso `models/` si toglie prima di chiamarla."""
    if not isinstance(name, str):
        return None
    match = _CANDIDATE_RE.fullmatch(name)
    if match is None:
        return None
    major, minor = int(match.group(1)), int(match.group(2) or 0)
    if major < _MIN_MAJOR_VERSION:
        return None
    return CandidateInfo(version=(major, minor), lite=match.group(3) is not None, preview=match.group(4) is not None)


def is_candidate(name: str) -> bool:
    return parse_candidate(name) is not None


def auto_chain(names: Iterable[str]) -> tuple[str, ...]:
    """Ordine di `auto` (ADR-0040 p.13, F) per i nomi dati (seed + ammessi), senza doppioni e ignorando
    cio' che non e' un candidato: 1) stabili non-lite, versione decrescente; 2) preview non-lite;
    3) lite, prima gli stabili poi i preview. A parita' di gruppo e versione, ordine alfabetico del nome
    (risultato deterministico, indipendente dall'ordine dei dati). Con il solo seed da' la catena di T8e:
    il preview per primo, un Flash-Lite in fondo (quota giornaliera piu' alta, ultima rete di sicurezza)."""
    entries: list[tuple[int, int, int, str]] = []
    for name in set(names):
        info = parse_candidate(name)
        if info is None:
            continue
        # Gruppi: 0 stabile non-lite, 1 preview non-lite, 2 lite stabile, 3 lite preview.
        group = (2 if info.lite else 0) + (1 if info.preview else 0)
        entries.append((group, -info.version[0], -info.version[1], name))
    entries.sort()
    return tuple(entry[3] for entry in entries)


# Catena del solo seed (costante derivata, ADR-0040 p.13): e' la catena di T8e finche' non ci sono
# modelli ammessi dalla verifica; la catena viva (seed + ammessi) la calcola `GeminiProvider.answer()`.
AUTO_CHAIN: tuple[str, ...] = auto_chain(MODEL_ALLOWLIST)

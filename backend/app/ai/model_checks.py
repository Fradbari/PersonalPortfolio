"""Esiti della verifica dei modelli AI, persistiti senza schema (ADR-0040 p.13, D).

L'elenco dei modelli Gemini si aggiorna da Google senza toccare il codice: `GET /ai/models` mostra
(seed + ammessi) intersecato con `client.models.list()`, e `POST /ai/models/verify` (un clic in
`/impostazioni`) prova con la sonda a due passaggi i candidati nuovi, scrivendone l'esito qui.

Persistenza: un piccolo JSON, `ai_model_checks.json`, **accanto al DB** (cartella ricavata da
`settings.db_path`, mai un percorso scritto a mano), nello stesso volume dei dati e quindi nello stesso
posto del DB. Nessuna tabella, nessuna revision Alembic. Contenuto: solo nome del modello, esito e data;
mai testo d'eccezione, mai la chiave, mai un identificatore privato. Scrittura atomica: file temporaneo
nella STESSA cartella (stesso filesystem) e `os.replace`, cosi' un crash a meta' scrittura lascia il file
vecchio intatto. Lettura tollerante: file assente, illeggibile, non UTF-8, JSON non valido o di forma
errata significano "nessuna verifica" (mai un errore: l'app funziona con il solo seed); le singole voci
con nome che non passa la regola dei candidati o con esito sconosciuto si ignorano.

Importa solo `config` e `models` (nessun import dall'app oltre a questi): lo usano l'adapter Gemini, il
router e `app.services.settings`. Il seed e' un parametro (default `MODEL_ALLOWLIST`) cosi' l'adapter
puo' passare il valore che vede il proprio modulo."""
from __future__ import annotations

import json
import logging
import os
import tempfile
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path

from app.ai.models import (
    MODEL_ALLOWLIST,
    OUTCOME_ADMITTED,
    OUTCOME_CONFIRMED,
    OUTCOME_EXCLUDED,
    OUTCOME_REMOVED,
    OUTCOME_RETRY,
    OUTCOMES,
    auto_chain,
    is_candidate,
)
from app.config import settings

logger = logging.getLogger(__name__)

CHECKS_FILENAME = "ai_model_checks.json"
_FILE_VERSION = 1


def checks_path() -> Path:
    """Percorso del file delle verifiche: nella cartella del DB (da `settings.db_path`)."""
    return Path(settings.db_path).parent / CHECKS_FILENAME


def load_checks() -> dict[str, dict]:
    """Voci valide del file: `{nome: {"outcome": ..., "at": ...}}`. Mai un'eccezione: qualunque
    problema (file assente, illeggibile, corrotto, di forma errata) e' un dizionario vuoto, cioe'
    "nessuna verifica". Una voce vale solo se il nome e' un candidato, l'esito e' uno dei tre noti e
    il valore e' un oggetto."""
    try:
        raw = json.loads(checks_path().read_bytes())
    except Exception:  # noqa: BLE001 - assente, illeggibile, non UTF-8, JSON non valido, troppo annidato
        return {}
    checks = raw.get("checks") if isinstance(raw, dict) else None
    if not isinstance(checks, dict):
        return {}
    valid: dict[str, dict] = {}
    for name, entry in checks.items():
        if not (isinstance(name, str) and is_candidate(name) and isinstance(entry, dict)):
            continue
        outcome = entry.get("outcome")
        if outcome not in OUTCOMES:
            continue
        at = entry.get("at")
        valid[name] = {"outcome": outcome, "at": at if isinstance(at, str) else ""}
    return valid


def record_outcomes(outcomes: dict[str, str], now: datetime | None = None) -> bool:
    """Aggiunge/aggiorna le voci `{nome: esito}` (con la data) e riscrive il file in modo atomico,
    unendole a quelle gia' valide. Ritorna True se il file e' stato scritto, False se la scrittura e'
    fallita (cartella assente, sola lettura, disco pieno, ...): mai un'eccezione, il chiamante lo dice
    all'utente. Il file vecchio resta intatto e nessun file temporaneo resta in giro. Si scartano le voci
    il cui nome non e' un candidato o il cui esito e' sconosciuto (T8f-ter: "kept" non si scrive;
    "removed" si scrive come "excluded"). Un "da riprovare" non declassa mai un esito definitivo gia'
    scritto (ammesso o escluso): un'assenza di risposta non dice nulla sul modello."""
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    checks = load_checks()
    for name, outcome in outcomes.items():
        if outcome == OUTCOME_REMOVED:
            outcome = OUTCOME_EXCLUDED
        elif outcome == OUTCOME_CONFIRMED:
            outcome = OUTCOME_ADMITTED
        if not (is_candidate(name) and outcome in OUTCOMES):
            continue
        if outcome == OUTCOME_RETRY and checks.get(name, {}).get("outcome") in (OUTCOME_ADMITTED, OUTCOME_EXCLUDED):
            continue
        checks[name] = {"outcome": outcome, "at": stamp}
    payload = json.dumps({"version": _FILE_VERSION, "checks": checks}, ensure_ascii=False, indent=2, sort_keys=True)

    path = checks_path()
    tmp_name: str | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".ai_model_checks.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, str(path))
        return True
    except Exception as exc:  # noqa: BLE001 - la scrittura e' best-effort: solo la classe nel log
        logger.warning("Salvataggio delle verifiche dei modelli AI fallito (%s)", type(exc).__name__)
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        return False


def admitted_models() -> list[str]:
    """Nomi con esito "ammesso", ordinati."""
    return sorted(name for name, entry in load_checks().items() if entry["outcome"] == OUTCOME_ADMITTED)


def excluded_models() -> list[str]:
    """Nomi con esito "escluso", ordinati."""
    return sorted(name for name, entry in load_checks().items() if entry["outcome"] == OUTCOME_EXCLUDED)


def allowed_models(seed: Iterable[str] = MODEL_ALLOWLIST) -> set[str]:
    """(Seed + ammessi) meno gli esclusi: i modelli che l'app puo' usare e salvare in `ai_model`, senza
    chiamare Google (la validazione in scrittura non fa rete, ADR-0040 p.11). T8f-ter: un esito
    definitivo toglie anche un modello del seed (finche' una nuova verifica non lo riammette)."""
    return (set(seed) | set(admitted_models())) - set(excluded_models())


def selectable_names(listed: Iterable[str], seed: Iterable[str] = MODEL_ALLOWLIST) -> list[str]:
    """Elenco selezionabile (ADR-0040 p.13, E): (seed + ammessi) ∩ nomi elencati da Google, ordinato."""
    return sorted(allowed_models(seed) & set(listed))


def new_candidates(listed: Iterable[str], seed: Iterable[str] = MODEL_ALLOWLIST) -> list[str]:
    """Candidati "da verificare" mostrati nella pagina: nomi elencati da Google che la regola riconosce,
    non nel seed e senza esito definitivo (assenti dal file o "da riprovare"), ordinati. Un "ammesso" o un
    "escluso" non compaiono (il primo e' gia' selezionabile). NB: non e' l'elenco delle sonde: la verifica
    prova TUTTI i candidati elencati, vedi `verification_targets`."""
    seed_names = set(seed)
    checks = load_checks()
    definitive = (OUTCOME_ADMITTED, OUTCOME_EXCLUDED)
    return sorted(
        name
        for name in set(listed)
        if is_candidate(name)
        and name not in seed_names
        and checks.get(name, {}).get("outcome") not in definitive
    )


def verification_targets(listed: Iterable[str], seed: Iterable[str] = MODEL_ALLOWLIST) -> list[str]:
    """Modelli che `POST /ai/models/verify` prova (T8f-ter): TUTTI i candidati elencati da Google, anche
    quelli del seed, gli ammessi e gli esclusi (e' l'unico modo di riprovare un escluso). Ordine, perche'
    la scadenza globale taglia la coda: prima i modelli in uso (seed/ammessi, di solito rapidi e li' un
    esito definitivo conta di piu'), poi i nuovi o "da riprovare", per ultimi gli esclusi; dentro ogni
    gruppo l'ordine della catena di `auto`."""
    allowed = allowed_models(seed)
    excluded = set(excluded_models())
    candidates = {name for name in set(listed) if is_candidate(name)}
    in_use = candidates & allowed
    stale = candidates & excluded
    pending = candidates - in_use - stale
    return [*auto_chain(in_use), *auto_chain(pending), *auto_chain(stale)]


def auto_models(listed: Iterable[str], seed: Iterable[str] = MODEL_ALLOWLIST) -> tuple[str, ...]:
    """Catena di `auto` per un elenco di Google dato (T8f-ter): (seed + ammessi - esclusi) ∩ elencati,
    nell'ordine di `auto_chain`. Un modello assente dall'elenco non entra nella catena. Se resta vuota
    ripiega sui modelli di base presenti nell'elenco, anche se esclusi (ultima risorsa); se mancano
    anche quelli la catena e' vuota e il chiamante risponde con il messaggio fisso."""
    listed_set = set(listed)
    chain = auto_chain(allowed_models(seed) & listed_set)
    if chain:
        return chain
    fallback = auto_chain(set(seed) & listed_set)
    if fallback:
        # Solo nomi di modelli nel log: `auto` usa modelli che il menu non mostra piu'.
        logger.warning("Catena di `auto` vuota: ripiego sui modelli di base elencati (%s)", ", ".join(fallback))
    return fallback

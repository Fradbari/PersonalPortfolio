"""Interfaccia astratta `AIProvider` + dispatch `get_provider()` (F6, ADR-0023 p.2).

Un solo adapter concreto oggi (`app.ai.providers.gemini.GeminiProvider`).
Anthropic/OpenAI: interfaccia pronta, non implementati (ADR-0023 p.2) — nessun
`elif` per loro qui finche' non esistono davvero (YAGNI).

Nessun import del SDK di alcun provider a livello di modulo: questo file resta
importabile (e l'app non crasha, ADR-0018 p.3) anche se `google-genai` non e'
installato — l'import vero e proprio e' lazy, dentro l'adapter concreto."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from app.config import settings


@dataclass
class ToolCall:
    """Una chiamata tool eseguita durante il loop — mostrata sempre in UI accanto
    alla risposta (ADR-0023 p.11): i numeri restano ricontrollabili."""

    name: str
    args: dict
    result_summary: str


@dataclass
class AIAnswer:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    truncated: bool = False
    # Modello che ha risposto (ADR-0040 p.12): non persistito. Default None: i fake dei test e gli
    # adapter che non lo sanno dire restano validi.
    model: str | None = None


@dataclass
class ModelOverview:
    """Elenco dei modelli per `GET /ai/models` (ADR-0040 p.13): i selezionabili e i soli NOMI dei
    candidati nuovi non ancora verificati. Nessun testo d'eccezione, nessun dettaglio del provider."""

    models: list[str] = field(default_factory=list)
    new_candidates: list[str] = field(default_factory=list)


@dataclass
class ModelVerdict:
    """Esito della sonda di un candidato (ADR-0040 p.13, C). `outcome` e' uno degli `OUTCOME_*` di
    `app.ai.models`. `probed` e' False quando la scadenza globale ha impedito di concludere la sonda:
    l'esito (sempre "da riprovare") e' riportato all'utente ma NON va persistito."""

    model: str
    outcome: str
    probed: bool = True


class AIProviderError(Exception):
    """Errore runtime del provider (chiamata HTTP fallita, risposta inattesa,
    timeout, ...). Il router (Task 4) lo mappa a 502."""


class AIProviderNotConfigured(AIProviderError):
    """Config assente o incompleta: `AI_PROVIDER`/`AI_API_KEY`/`AI_MODEL` vuoti, o
    `AI_PROVIDER` non riconosciuto. Il router (Task 4) lo mappa a 400 — mai un
    crash dell'app (ADR-0018 p.3, ADR-0023 p.8)."""


class AIProviderUnavailable(AIProviderError):
    """Provider non disponibile o sovraccarico (stato 408/429/5xx, timeout, connessione).
    Il router lo mappa a 503 con un messaggio fisso (ADR-0040 p.10). Nessun testo
    d'eccezione dentro: il dettaglio tecnico resta solo nel log del server."""


class AIProviderDeadline(AIProviderError):
    """Scadenza globale per domanda esaurita (ADR-0040 p.10). Il router lo mappa a 504
    con un messaggio fisso, distinto da quello del provider non disponibile."""


@dataclass
class ChatTurn:
    role: str  # "user" | "assistant"
    content: str


class AIProvider(ABC):
    @abstractmethod
    def answer(self, question: str, session, history: list[ChatTurn] | None = None) -> AIAnswer:
        """Risponde alla domanda in linguaggio naturale usando solo i tool
        read-only del registry (`app.ai.tools`). `history` e' la conversazione
        precedente (ADR-0032); None/vuota = domanda senza memoria."""
        ...

    def comment(self, payload: dict, session) -> AIAnswer:
        """Commenta i numeri di `payload`, gia' calcolati dal backend (finanza-obiettivi T8): SENZA
        tool e senza memoria, nessuna scrittura. Stesse eccezioni di `answer`. NON astratto, per la
        stessa ragione di `list_models`: un adapter o un fake che non lo implementa resta valido."""
        raise NotImplementedError

    def list_models(self) -> list[str]:
        """Nomi dei modelli selezionabili dall'utente (ADR-0040 p.11). NON astratto: un
        metodo astratto in piu' romperebbe ogni adapter e fake esistente. Il default e' la
        lista vuota ("questo provider non sa elencarli"); un adapter che lo sa fare lo
        ridefinisce e, in caso di errore, solleva `AIProviderUnavailable` senza testo."""
        return []

    def models_overview(self) -> ModelOverview:
        """Selezionabili + candidati nuovi (ADR-0040 p.13). NON astratto, per la stessa ragione di
        `list_models`: il default e' `list_models()` e nessun candidato, cosi' i fake dei test e gli
        adapter senza verifica restano validi. Sola lettura: mai una sonda (una chiamata al modello)."""
        return ModelOverview(models=list(self.list_models()), new_candidates=[])

    def verify_models(self) -> list[ModelVerdict]:
        """Sonda in sequenza i candidati nuovi o "da riprovare" e ne riporta l'esito (ADR-0040 p.13).
        NON astratto: il default non sonda nulla. Un adapter che lo sa fare lo ridefinisce; in caso di
        errore dell'elenco solleva `AIProviderUnavailable` senza testo. Non scrive: la persistenza la
        fa il router (`app.ai.model_checks`), mai l'adapter e mai un tool."""
        return []


def get_provider() -> AIProvider:
    """Dispatch su `settings.ai_provider`. Oggi supporta solo `"gemini"`.

    Vuoto -> `AIProviderNotConfigured`. Valore non riconosciuto -> anch'esso
    `AIProviderNotConfigured` (e' comunque un problema di configurazione, non un
    fallimento a runtime di un provider che si e' correttamente avviato — quindi
    4xx, non 502, coerente con ADR-0023 p.8). La validazione di `AI_API_KEY`/
    `AI_MODEL` vive nel costruttore dell'adapter concreto (Task 3, ognuno ha i
    propri requisiti di config)."""
    provider_name = settings.ai_provider
    if not provider_name:
        raise AIProviderNotConfigured("AI_PROVIDER non configurato")
    if provider_name == "gemini":
        from app.ai.providers.gemini import GeminiProvider

        return GeminiProvider()
    raise AIProviderNotConfigured(f"AI_PROVIDER sconosciuto: {provider_name!r}")

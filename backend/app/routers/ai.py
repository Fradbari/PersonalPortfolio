"""`/ai` — `POST /ai/query`, domanda in linguaggio naturale sola lettura sui
propri dati finanziari (F6, ADR-0023). Non piu' stateless (F14, ADR-0032): le
conversazioni sono persistite in `chat_sessions`/`chat_messages` e la
persistenza e' scritta SOLO da questo router, mai da un tool del registry.

Il router non parla mai direttamente con `google-genai`: delega tutto a un
`AIProvider` (contratto in `app.ai.provider`), iniettato via `Depends(get_ai_provider)`
cosi' i test possono sostituirlo con un fake deterministico via
`dependency_overrides` — l'unico mock ammesso in questa fase (ADR-0018 p.7). Il
DB resta reale in ogni test.

Mappatura errori (ADR-0023 p.8, mai un 500 non gestito, mai un crash dell'app):
- `AIProviderNotConfigured` (config assente/incompleta) -> 400, messaggio esplicito.
- `AIProviderUnavailable` (provider sovraccarico/non raggiungibile) -> 503, messaggio fisso;
  `AIProviderDeadline` (scadenza globale per domanda) -> 504, messaggio fisso (ADR-0040 p.10).
- `AIProviderError` (tutto il resto: errore di trasporto, risposta inattesa) -> 502.
`AIProviderNotConfigured` puo' emergere in due punti distinti: alla risoluzione
della dependency (`get_ai_provider()`, che chiama `get_provider()` — succede
PRIMA che il corpo dell'endpoint venga eseguito) oppure durante `.answer()` (nel
caso reale odierno non succede mai li', ma il guardrail resta difensivo: nessuna
via di fuga verso un 500 grezzo indipendentemente da dove l'eccezione origina)."""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta
from typing import NoReturn

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from pydantic import BaseModel, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.ai import model_checks
from app.ai.models import OUTCOME_KEPT
from app.ai.provider import (
    AIProvider,
    AIProviderDeadline,
    AIProviderError,
    AIProviderNotConfigured,
    AIProviderUnavailable,
    ChatTurn,
    get_provider,
)
from app import maintenance
from app.db import get_session
from app.drive import redact
from app.models import ChatMessage, ChatSession

router = APIRouter(tags=["ai"])
logger = logging.getLogger(__name__)

_TITLE_MAX = 80
_NOT_CONFIGURED_MESSAGE = "layer AI non configurato: imposta AI_PROVIDER, AI_API_KEY, AI_MODEL in .env"
# Messaggi fissi (ADR-0040 p.10): niente testo d'eccezione verso l'utente.
_UNAVAILABLE_MESSAGE = "Servizio AI momentaneamente non disponibile, riprova tra poco."
_DEADLINE_MESSAGE = (
    "La domanda ha superato il tempo massimo di attesa: riprova, anche con una richiesta più stretta."
)


def _raise_http_for(exc: AIProviderError) -> NoReturn:
    # L'ordine rispetta la gerarchia: le sottoclassi specifiche prima del ramo generico.
    if isinstance(exc, AIProviderNotConfigured):
        raise HTTPException(status_code=400, detail=_NOT_CONFIGURED_MESSAGE) from exc
    if isinstance(exc, AIProviderUnavailable):
        raise HTTPException(status_code=503, detail=_UNAVAILABLE_MESSAGE) from exc
    if isinstance(exc, AIProviderDeadline):
        raise HTTPException(status_code=504, detail=_DEADLINE_MESSAGE) from exc
    raise HTTPException(status_code=502, detail=redact(str(exc))) from exc


def get_ai_provider() -> AIProvider:
    """Dependency di default: dispatch reale su `app.ai.provider.get_provider()`.

    Punto di iniezione separato dall'endpoint (non chiamato inline nel body)
    cosi' i test possono sovrascriverlo con un `AIProvider` fake via
    `app.dependency_overrides[get_ai_provider]`, senza toccare configurazione o
    rete reali. Avvolto in try/except perche' `get_provider()` puo' sollevare
    `AIProviderNotConfigured` gia' in fase di risoluzione della dependency, cioe'
    prima che il corpo dell'endpoint (e il suo try/except su `.answer()`) venga
    mai eseguito — senza questo guardrail qui, un `AI_PROVIDER` non configurato
    (lo stato di default) farebbe crashare ogni richiesta con un 500 grezzo."""
    try:
        return get_provider()
    except AIProviderError as exc:
        _raise_http_for(exc)


# Messaggi fissi di `GET /ai/models` (ADR-0040 p.11): mai testo d'eccezione, mai la chiave.
_MODELS_NOT_CONFIGURED_MESSAGE = "Provider AI non configurato."
_MODELS_UNAVAILABLE_MESSAGE = "Elenco dei modelli non disponibile in questo momento."


def _resolve_provider_for_models(request: Request) -> tuple[AIProvider | None, str | None]:
    """Dependency di `GET /ai/models`: come `get_ai_provider`, ma uno stato "non configurato" non
    e' un errore HTTP (la pagina impostazioni deve poter mostrare il campo di testo libero) e
    diventa un messaggio fisso con 200. Restituisce `(provider, None)` oppure `(None, messaggio)`.

    Rispetta `app.dependency_overrides[get_ai_provider]` (i test iniettano un fake cosi'): senza
    override chiama `get_provider()` direttamente, senza il wrapper che traduce in 400/503. Un
    override che solleva `HTTPException` 400 (il caso "non configurato" del wrapper) vale come
    non configurato; ogni altro errore del provider vale come elenco non disponibile."""
    override = request.app.dependency_overrides.get(get_ai_provider)
    try:
        return (override() if override is not None else get_provider()), None
    except AIProviderNotConfigured:
        return None, _MODELS_NOT_CONFIGURED_MESSAGE
    except HTTPException as exc:
        if exc.status_code == 400:
            return None, _MODELS_NOT_CONFIGURED_MESSAGE
        return None, _MODELS_UNAVAILABLE_MESSAGE
    except Exception as exc:  # noqa: BLE001 - mai un 500 da questo endpoint
        logger.warning("Risoluzione del provider AI fallita per l'elenco modelli (%s)", type(exc).__name__)
        return None, _MODELS_UNAVAILABLE_MESSAGE


@router.get("/ai/models")
def list_ai_models(resolved: tuple[AIProvider | None, str | None] = Depends(_resolve_provider_for_models)):
    """Modelli selezionabili per la chat (ADR-0040 p.11). Sempre 200: lista vuota + messaggio
    fisso se il provider non e' configurato o non risponde. Sola lettura: nessuna scrittura sul
    DB, nessun tool. Nel log solo il nome della classe dell'eccezione, mai il suo testo."""
    provider, message = resolved
    if provider is None:
        return {"models": [], "new_candidates": [], "message": message}
    try:
        overview = provider.models_overview()
    except AIProviderNotConfigured:
        return {"models": [], "new_candidates": [], "message": _MODELS_NOT_CONFIGURED_MESSAGE}
    except Exception as exc:  # noqa: BLE001 - AIProviderUnavailable o qualunque altro errore: stesso messaggio fisso
        logger.warning("Elenco dei modelli AI fallito (%s)", type(exc).__name__)
        return {"models": [], "new_candidates": [], "message": _MODELS_UNAVAILABLE_MESSAGE}
    # `new_candidates` (ADR-0040 p.13): solo i NOMI dei candidati non ancora verificati. Mai una sonda
    # su un GET: la verifica e' `POST /ai/models/verify`, un clic esplicito.
    return {"models": list(overview.models), "new_candidates": list(overview.new_candidates), "message": None}


_VERIFY_NOT_SAVED_MESSAGE = "Esiti ottenuti ma non salvati: alla prossima apertura andranno rifatti."
_VERIFY_BUSY_MESSAGE = "Verifica già in corso: attendi che termini."
_VERIFY_PARTIAL_MESSAGE = "Tempo scaduto: alcuni modelli non sono stati provati, riprova la verifica."
# Lock di processo: l'app gira con un solo worker e un solo processo scrive il file delle verifiche.
_VERIFY_LOCK = threading.Lock()


@router.post("/ai/models/verify")
def verify_ai_models(resolved: tuple[AIProvider | None, str | None] = Depends(_resolve_provider_for_models)):
    """Verifica a un clic (ADR-0040 p.13, C; T8f-ter): sonda in sequenza, con la sonda a due passaggi di
    T8e, TUTTI i modelli elencati da Google che la regola riconosce (nuovi, da riprovare, ammessi, esclusi,
    di base) e ne persiste l'esito accanto al DB (`model_checks`, scrittura atomica). Esiti: `admitted`,
    `excluded`, `retry`, e per un modello gia' in elenco `removed` (esito definitivo: esce) o `kept`
    (nessuna risposta: resta). Sempre 200:
    `{"results": [{"model", "outcome"}], "message": ...}`, con messaggio fisso se il provider non e'
    configurato o non risponde. Risposta e file: solo nome ed esito (mai testo d'eccezione, mai la
    chiave). Le sole scritture sono nel file delle verifiche: nessuna sul DB, nessun tool del modello.
    I candidati che la scadenza globale non ha raggiunto compaiono come "da riprovare" ma non si
    persistono. Se il file non si riesce a scrivere gli esiti ci sono comunque, con un messaggio fisso."""
    provider, message = resolved
    if provider is None:
        return {"results": [], "message": message}
    # Una verifica alla volta (review T8f, I1): leggere il file, sondare e riscrivere non e' atomico,
    # quindi due verifiche contemporanee (doppio clic da due schede, nuovo tentativo del browser)
    # sonderebbero gli stessi candidati due volte e l'ultima scrittura vincerebbe. La seconda
    # risponde subito, senza sondare: la prima persiste e la pagina rilegge l'elenco.
    if not _VERIFY_LOCK.acquire(blocking=False):
        return {"results": [], "message": _VERIFY_BUSY_MESSAGE}
    try:
        try:
            verdicts = provider.verify_models()
        except AIProviderNotConfigured:
            return {"results": [], "message": _MODELS_NOT_CONFIGURED_MESSAGE}
        except Exception as exc:  # noqa: BLE001 - AIProviderUnavailable o qualunque altro errore: messaggio fisso
            logger.warning("Verifica dei modelli AI fallita (%s)", type(exc).__name__)
            return {"results": [], "message": _MODELS_UNAVAILABLE_MESSAGE}
        results = [{"model": v.model, "outcome": v.outcome} for v in verdicts]
        # "kept" (nessuna risposta su un modello gia' in elenco) non cambia nulla: non si scrive.
        probed = {v.model: v.outcome for v in verdicts if v.probed and v.outcome != OUTCOME_KEPT}
        saved = True if not probed else model_checks.record_outcomes(probed)
    finally:
        _VERIFY_LOCK.release()
    if not saved:
        return {"results": results, "message": _VERIFY_NOT_SAVED_MESSAGE}
    # Review T8f, M3: la scadenza globale ha tagliato almeno un candidato (non provato, non salvato).
    if any(not v.probed for v in verdicts):
        return {"results": results, "message": _VERIFY_PARTIAL_MESSAGE}
    return {"results": results, "message": None}


class QueryRequest(BaseModel):
    question: str
    session_id: int | None = None

    @field_validator("question")
    @classmethod
    def _question_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("question non puo' essere vuota")
        return value


def _next_turn_instant(session: Session) -> datetime:
    """Istante del prossimo turno: `max(utcnow(), ultimo created_at + 1 µs)`.

    L'ordine di messaggi e sessioni si legge da `created_at`/`updated_at`: con un
    orologio a risoluzione grossa (Windows), o che torna indietro, due turni
    avrebbero lo stesso istante o uno precedente. Il massimo e' sui messaggi di
    TUTTE le sessioni, perche' l'elenco ordina per `updated_at` fra sessioni
    diverse. Nessuna sleep, nessun `>=` sui test (ADR-0032, nota 2026-11-26)."""
    now = datetime.utcnow()
    last = session.scalar(select(func.max(ChatMessage.created_at)))
    if last is not None and now <= last:
        now = last + timedelta(microseconds=1)
    return now


@router.post("/ai/query")
def query(
    body: QueryRequest,
    provider: AIProvider = Depends(get_ai_provider),
    session: Session = Depends(get_session),
):
    history: list[ChatTurn] = []
    if body.session_id is not None:
        if session.get(ChatSession, body.session_id) is None:
            raise HTTPException(status_code=404, detail="Conversazione non trovata.")
        rows = session.scalars(
            select(ChatMessage)
            .where(ChatMessage.session_id == body.session_id)
            .order_by(ChatMessage.created_at, ChatMessage.id)
        ).all()
        history = [ChatTurn(role=m.role, content=m.content) for m in rows]

    try:
        answer = provider.answer(body.question, session, history=history)
    except AIProviderError as exc:
        _raise_http_for(exc)

    tools_used = [
        {"name": tc.name, "args": tc.args, "result_summary": tc.result_summary}
        for tc in answer.tool_calls
    ]

    # La chiamata al provider e' finita ed e' FUORI dalla sezione (puo' durare decine di secondi e
    # non deve tenere il lock). Qui sotto, sotto lo stesso lock: istante del turno (letto dal
    # massimo dei `created_at`), rilettura della sessione e scrittura dei due messaggi (ADR-0038 p.6).
    with maintenance.writer(session):
        now = _next_turn_instant(session)
        # Rilettura che bypassa davvero l'identity map (`populate_existing` + SELECT,
        # non `session.get`): se la sessione e' stata cancellata da un'altra richiesta
        # mentre il provider rispondeva, un oggetto ORM ancora vivo nella identity map
        # farebbe credere che esista (poi 500 al flush). Comportamento approvato al CP1:
        # nessun errore, la risposta finisce in una NUOVA sessione.
        chat = None
        if body.session_id is not None:
            chat = session.scalars(
                select(ChatSession)
                .where(ChatSession.id == body.session_id)
                .execution_options(populate_existing=True)
            ).one_or_none()
        if chat is None:
            title = body.question.strip()
            if len(title) > _TITLE_MAX:
                title = title[:_TITLE_MAX] + "…"
            chat = ChatSession(title=title, created_at=now, updated_at=now)
            session.add(chat)
            session.flush()
        chat_id = chat.id
        session.add(
            ChatMessage(
                session_id=chat_id, role="user", content=body.question,
                tools_json=None, truncated=False, created_at=now,
            )
        )
        session.add(
            ChatMessage(
                session_id=chat_id, role="assistant", content=answer.text,
                tools_json=json.dumps(tools_used), truncated=answer.truncated,
                created_at=now + timedelta(microseconds=1),
            )
        )
        chat.updated_at = now + timedelta(microseconds=1)
        session.commit()

    return {
        "answer": answer.text,
        "tools_used": tools_used,
        "truncated": answer.truncated,
        "session_id": chat_id,
        # Modello che ha risposto (ADR-0040 p.12): non persistito, assente per i provider che non
        # lo sanno dire.
        "model": answer.model,
    }


@router.get("/ai/sessions")
def list_sessions(session: Session = Depends(get_session)):
    counts = (
        select(ChatMessage.session_id, func.count().label("n"))
        .group_by(ChatMessage.session_id)
        .subquery()
    )
    rows = session.execute(
        select(ChatSession, func.coalesce(counts.c.n, 0))
        .outerjoin(counts, counts.c.session_id == ChatSession.id)
        .order_by(ChatSession.updated_at.desc(), ChatSession.id.desc())
    ).all()
    return {
        "sessions": [
            {
                "id": c.id,
                "title": c.title,
                "created_at": c.created_at.isoformat(),
                "updated_at": c.updated_at.isoformat(),
                "message_count": n,
            }
            for c, n in rows
        ]
    }


@router.get("/ai/sessions/{session_id}")
def get_chat_session(session_id: int, session: Session = Depends(get_session)):
    chat = session.get(ChatSession, session_id)
    if chat is None:
        raise HTTPException(status_code=404, detail="Conversazione non trovata.")
    rows = session.scalars(
        select(ChatMessage)
        .where(ChatMessage.session_id == session_id)
        .order_by(ChatMessage.created_at, ChatMessage.id)
    ).all()
    return {
        "id": chat.id,
        "title": chat.title,
        "created_at": chat.created_at.isoformat(),
        "updated_at": chat.updated_at.isoformat(),
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "tools_used": json.loads(m.tools_json) if m.tools_json is not None else None,
                "truncated": m.truncated,
                "created_at": m.created_at.isoformat(),
            }
            for m in rows
        ],
    }


@router.delete("/ai/sessions/{session_id}", status_code=204)
def delete_chat_session(session_id: int, session: Session = Depends(get_session)):
    if session.get(ChatSession, session_id) is None:
        raise HTTPException(status_code=404, detail="Conversazione non trovata.")
    session.execute(delete(ChatMessage).where(ChatMessage.session_id == session_id))
    session.execute(delete(ChatSession).where(ChatSession.id == session_id))
    session.commit()
    # Debito 7 (ADR-0038 p.10): la replica Metabase non deve conservare chat cancellate.
    maintenance.refresh_replica_best_effort()
    return Response(status_code=204)


class DeleteAllRequest(BaseModel):
    confirm: bool = False


@router.delete("/ai/sessions")
def delete_all_sessions(
    body: DeleteAllRequest | None = Body(default=None),
    session: Session = Depends(get_session),
):
    if body is None or body.confirm is not True:
        raise HTTPException(
            status_code=400,
            detail="Azzera storico richiede 'confirm: true' (operazione distruttiva, ADR-0032).",
        )
    deleted_messages = session.execute(delete(ChatMessage)).rowcount
    deleted_sessions = session.execute(delete(ChatSession)).rowcount
    session.commit()
    # Debito 7 (ADR-0038 p.10): vedi `delete_chat_session`.
    maintenance.refresh_replica_best_effort()
    return {"deleted_sessions": deleted_sessions, "deleted_messages": deleted_messages}

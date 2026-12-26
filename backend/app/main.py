"""FastAPI app — scheletro Fase 0 + ingestion (Fase 1/2) + backup (Fase 4)."""
import logging
import os
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler as fastapi_http_exception_handler
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import settings
from app.db import engine
from app.drive import redact
from app.logging_config import configure_logging
from app.routers import accounts, ai, backup, categories, data, finance, imports, insights, settings as settings_router, transactions
from app.services.search import fts_available, rebuild_fts_index, sqlite_has_fts5
from app.services.settings import get_effective

# Subito dopo gli import, a livello di modulo (non nel lifespan): ADR-0036 p.1.
configure_logging()

logger = logging.getLogger(__name__)


def _run_startup_backup() -> None:
    try:
        backup.run_backup(trigger="startup")
    except Exception as exc:  # best-effort: non deve bloccare l'avvio (ADR-0018 punto 6)
        logger.warning(redact(f"Backup all'avvio fallito (non bloccante): {type(exc).__name__}: {exc}"))


def _rebuild_fts_on_startup() -> None:
    # Un restore o un'interruzione possono lasciare l'indice desincronizzato
    # (ADR-0034 p.5: il messaggio di restore rimanda al riavvio per il rebuild).
    try:
        with Session(engine) as session:
            available = fts_available(session)
    except Exception as exc:  # l'indice non deve bloccare l'avvio
        logger.error("Verifica di transactions_fts fallita all'avvio (non bloccante): %s", exc)
        return
    if not available:
        logger.warning(
            "Tabella transactions_fts assente all'avvio: la ricerca testuale risponde 503 "
            "finche' il DB non e' migrato a head."
        )
        return
    try:
        rebuild_fts_index(engine)
        with Session(engine) as session:
            indexed = session.execute(text("SELECT COUNT(*) FROM transactions_fts")).scalar_one()
        # Solo il conteggio: nessun path, id o valore di configurazione (regola 7).
        logger.info("Indice transactions_fts ricostruito all'avvio: %d righe.", indexed)
    except Exception as exc:  # l'indice non deve bloccare l'avvio
        logger.error("Rebuild di transactions_fts all'avvio fallito (non bloccante): %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not sqlite_has_fts5():
        raise RuntimeError(
            "La libreria SQLite in esecuzione non e' compilata con FTS5, richiesto dalla "
            "ricerca testuale (ADR-0029): avvio rifiutato."
        )
    _rebuild_fts_on_startup()

    # backup_on_startup letto via get_effective (F9, ADR-0027 p.3: DB > env > default)
    # invece che da config.settings direttamente -- letto al boot, coerente con
    # "solo al boot successivo" della whitelist. Nessuna sessione disponibile qui
    # (fuori da una richiesta HTTP): session=None (default di get_effective).
    # get_effective ora e' una query SQL obbligatoria (prima era una lettura in memoria
    # mai fallibile): se il DB non e' ancora migrato o irraggiungibile, l'eccezione va
    # catturata qui, prima dello yield -- altrimenti bloccherebbe l'avvio dell'intera
    # app (incluso /health), non solo il backup di avvio. Stesso spirito best-effort di
    # _run_startup_backup (ADR-0018 punto 6): fallback sicuro = niente backup di avvio.
    try:
        backup_on_startup = get_effective("backup_on_startup")[0]
    except Exception as exc:  # best-effort: non deve bloccare l'avvio (ADR-0018 punto 6)
        logger.warning(
            "Lettura di backup_on_startup fallita all'avvio, backup di avvio saltato "
            "(non bloccante): %s",
            exc,
        )
        backup_on_startup = False

    if backup_on_startup:
        threading.Thread(target=_run_startup_backup, daemon=True).start()
    yield


app = FastAPI(title="Personal Portfolio", version="0.1.0-phase14.7.1", lifespan=lifespan)

FORM_PART_TOO_LARGE_DETAIL = "Selezione troppo grande: importa un mese alla volta."


@app.exception_handler(StarletteHTTPException)
async def _http_exception_handler(request: Request, exc: StarletteHTTPException):
    """Comportamento standard di FastAPI, tranne il limite di 1 MB per campo multipart di Starlette
    (`selected_ids` enorme): il suo testo inglese diventa una frase fissa italiana (ADR-0043 p.16)."""
    if exc.status_code == 400 and str(exc.detail).startswith("Part exceeded maximum size"):
        return JSONResponse({"detail": FORM_PART_TOO_LARGE_DETAIL}, status_code=400)
    return await fastapi_http_exception_handler(request, exc)


app.include_router(imports.router)
app.include_router(categories.router)
app.include_router(backup.router)
app.include_router(transactions.router)
app.include_router(accounts.router)
app.include_router(data.router)
app.include_router(insights.router)
app.include_router(ai.router)
app.include_router(settings_router.router)
app.include_router(finance.router)


@app.get("/health")
def health():
    """Healthcheck usato da Docker (ADR: one-click)."""
    return {"status": "ok", "phase": "14"}


FRONTEND_DIST = os.path.join(os.path.dirname(__file__), "..", "frontend_dist")

# Route SPA registrate in frontend/src/App.tsx (ADR-0033: nessuna condivide il
# path esatto con un endpoint API). Tenere allineata a quel file -- un test di
# regressione (T7) verifica questo insieme, non la disciplina. frozenset a
# livello di modulo cosi' esiste anche quando FRONTEND_DIST non e' presente
# (dev locale senza build), per essere importabile dai test in entrambi i casi.
SPA_ROUTES = frozenset(
    {
        "/",
        "/transazioni",
        "/import",
        "/categorie-pending",
        "/conti",
        "/finanza",
        "/backup-restore",
        "/assistente-ai",
        "/impostazioni",
    }
)


def mount_spa(app: FastAPI, dist_dir: str) -> None:
    """Monta la SPA React compilata: assets statici + favicon + catch-all.

    Estratta dal blocco un tempo inline sotto `if os.path.isdir(FRONTEND_DIST):`
    per essere invocabile anche su un'app di prova nei test (T6b), a comportamento
    di produzione identico.
    """
    # Build Docker con frontend compilato: serve la SPA React su "/" e fallback
    # client-side routing per ogni path non gia' gestito da un router API sopra.
    app.mount("/assets", StaticFiles(directory=os.path.join(dist_dir, "assets")), name="frontend-assets")

    # File statici copiati da frontend/public/ alla root del build Vite (non sotto
    # /assets, che contiene solo il bundle JS/CSS con hash). Registrati PRIMA del
    # catch-all sotto: Starlette fa match per ordine di registrazione, non per
    # specificita' di path, quindi devono precedere "/{full_path:path}" (DEBT-02).
    @app.get("/favicon.svg")
    def favicon():
        return FileResponse(os.path.join(dist_dir, "favicon.svg"))

    @app.get("/{full_path:path}")
    def serve_frontend(full_path: str):
        return FileResponse(os.path.join(dist_dir, "index.html"))


if os.path.isdir(FRONTEND_DIST):
    mount_spa(app, FRONTEND_DIST)
else:
    # Dev locale senza build frontend (es. backend lanciato da solo): fallback JSON.
    @app.get("/")
    def root():
        return {"app": "Personal Portfolio", "docs": "/docs"}

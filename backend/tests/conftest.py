"""Fixture condivise per la suite pytest.

Primo `conftest.py` del progetto (nasce in T3, F12/ADR-0029). Il resto della suite
costruisce lo schema con `Base.metadata.create_all()` su `sqlite://` in-memory — va
benissimo per i test dei router, ma `create_all()` non conosce le virtual table SQLite:
`transactions_fts` e i suoi 3 trigger (migration 0005) non esisterebbero mai in un DB
cosi' creato, e un test che li cercasse otterrebbe un falso positivo (o un falso
negativo) senza che Alembic sia mai girato per davvero. Serve quindi un secondo modo di
costruire un DB di test: applicare le migration reali su un file in `tmp_path`.

Strategia A (spec Blocco B, `docs/superpowers/specs/2026-07-25-f11-f12-f13-detail-spec.md`
§6): un `EnvironmentContext` esplicito che riceve la connessione gia' aperta via
`.configure(connection=..., target_metadata=..., render_as_batch=True)`, bypassando la
lettura di `sqlalchemy.url` da `config.main_option`.

Deliberatamente NON usata: eseguire `backend/alembic/env.py` (via
`ScriptDirectory.run_env()`, o via `alembic.command.upgrade/downgrade`, che internamente
chiama `run_env()`). Il file `env.py` importa `app.db`/`app.config` e, al fondo, esegue
sempre `run_migrations_online()`, che costruisce il **proprio** engine con
`engine_from_config(config.get_section(...))` leggendo `sqlalchemy.url` — cioe' l'URL di
produzione (`settings.db_url`), impostato da `env.py` stesso (`config.set_main_option`).
Senza una connessione esterna la migration girerebbe sul DB di produzione invece che su
`tmp_path`, **senza alcun errore visibile** (il file esiste, la migration ci scrive sopra
"con successo"). Da T5 `env.py` legge anche `config.attributes.get("connection")` (ricetta
standard Alembic, usata da `test_chat_session_ids.py`): con una connessione passata li'
l'engine proprio non viene creato. Questa fixture sceglie comunque di non eseguire
`env.py` e di replicare solo le due chiamate che servono (`configure` +
`run_migrations`): nessun PRAGMA FK di `env.py` e nessun rischio di ricadere nel ramo con
l'URL di produzione se la connessione non viene passata.

LIMITE NOTO, dichiarato invece che solo saputo: `alembic/env.py:8` importa `app.db`
PRIMA ancora di `app.models` (riga 9), e `app.db` costruisce l'engine di produzione **al
momento dell'import** (livello di modulo, `db.py:12`). L'import di `app.models` qui
sotto ha lo stesso identico effetto per transitivita' (`app/models.py` fa
`from app.db import Base`). Questa fixture impedisce ad Alembic di *usare* quell'URL di
produzione (la connessione passata a `configure()` e' sempre e solo quella su
`tmp_path`), ma NON impedisce all'engine di produzione di *nascere* come effetto
collaterale dell'import. Oggi e' innocuo perche' `app.db` non esegue alcun DDL
all'import (solo `create_engine(...)`, lazy per costruzione — nessuna connessione reale
finche' qualcuno non la usa): se un giorno `app.db` eseguisse un PRAGMA o un
`create_all()` a livello di modulo, questa fixture andrebbe rivista. E' anche il motivo
per cui il criterio di accettazione include esplicitamente "`data/portfolio.db` intatto
dopo il run" — e' la rete di sicurezza che renderebbe rumoroso un eventuale regressione.
"""
import logging
import sys
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine
from sqlalchemy.engine import Connection

BACKEND_DIR = Path(__file__).resolve().parent.parent

# Fix post-review (Finding 5 MINOR): non esiste alcun `pytest.ini`/`pyproject.toml`/
# `setup.cfg`/`tox.ini` in `backend/`, e `tests/` non ha `__init__.py` — pytest
# aggiunge a `sys.path` la directory di `tests/`, non `backend/`. Senza questo
# insert, `import app.db` qui sotto fallisce con `ModuleNotFoundError: No module
# named 'app'` quando pytest e' invocato come comando bare (`pytest ...`).
# Funzionava solo con `python -m pytest` dalla cwd `backend/` (che antepone la cwd
# a `sys.path` per conto proprio) — merito dell'invocazione, non della
# configurazione del progetto.
sys.path.insert(0, str(BACKEND_DIR))

from app.db import Base
import app.models  # noqa: F401 — registra i modelli in Base.metadata (stesso import di alembic/env.py:9)


def _alembic_config() -> Config:
    """Config Alembic con `script_location` assoluto: indipendente dalla cwd da cui
    gira pytest (a differenza di quanto scritto in `alembic.ini`, che usa un path
    relativo pensato per l'invocazione da riga di comando dentro `backend/`)."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return cfg


def _migrate(connection: Connection, *, revision: str, downgrade: bool) -> None:
    """Nucleo comune di `run_alembic_upgrade`/`run_alembic_downgrade`: costruisce un
    `EnvironmentContext` esplicito e gli fa eseguire le migration fino a `revision`,
    sulla connessione data."""
    cfg = _alembic_config()
    script = ScriptDirectory.from_config(cfg)

    def _fn(rev: Any, _context: Any) -> Any:
        if downgrade:
            return script._downgrade_revs(revision, rev)
        return script._upgrade_revs(revision, rev)

    with EnvironmentContext(cfg, script, fn=_fn) as env_context:
        env_context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            render_as_batch=True,  # coerente con env.py: SQLite ALTER via batch
        )
        with env_context.begin_transaction():
            env_context.run_migrations()


def run_alembic_upgrade(connection: Connection, revision: str = "head") -> None:
    """Equivalente di `alembic upgrade <revision>` sulla connessione data."""
    _migrate(connection, revision=revision, downgrade=False)


def run_alembic_downgrade(connection: Connection, revision: str = "-1") -> None:
    """Equivalente di `alembic downgrade <revision>` sulla connessione data."""
    _migrate(connection, revision=revision, downgrade=True)


def _is_pytest_handler(handler: logging.Handler) -> bool:
    """Handler installati da pytest stesso (caplog, report, live log): vivono per fase
    (setup/call/teardown) e li installa/rimuove il plugin, non vanno ne' toccati ne' ripristinati."""
    return type(handler).__module__ == "_pytest.logging"


@pytest.fixture(autouse=True)
def _isolate_logging():
    """Salva e ripristina livelli dei logger e handler del root attorno a OGNI test (ADR-0036 p.5).

    `configure_logging()` ha effetto globale sul processo e gira all'import di `app.main`
    (alla raccolta dei test): senza isolamento, un test che la richiama (con `force=True` rimuove
    e chiude gli handler del root) o che tocca il livello di un logger altera lo stato dei test
    successivi e l'ordine diventa significativo. `autouse`, non opt-in: i test che ne risentono
    sono gia' scritti e non sanno di doverla chiedere.

    Gli handler di pytest (`caplog`) sono esclusi dal ripristino: il plugin li installa e li
    rimuove da solo a ogni fase, e rimettere sul root quelli della fase di setup li farebbe
    sopravvivere (e accumulare) oltre il test.
    """
    root = logging.getLogger()
    saved_root_level = root.level
    saved_handlers = [h for h in root.handlers if not _is_pytest_handler(h)]
    saved_levels = {
        name: lg.level
        for name, lg in logging.root.manager.loggerDict.items()
        if isinstance(lg, logging.Logger)
    }
    yield
    # handler non-pytest comparsi durante il test: via. Quelli salvati e rimossi (force=True): di nuovo su.
    for handler in list(root.handlers):
        if not _is_pytest_handler(handler) and handler not in saved_handlers:
            root.removeHandler(handler)
    for handler in saved_handlers:
        if handler not in root.handlers:
            root.addHandler(handler)
    root.setLevel(saved_root_level)
    # Tutti i logger oggi noti: quelli creati durante il test tornano a NOTSET (ereditano).
    for name, lg in list(logging.root.manager.loggerDict.items()):
        if isinstance(lg, logging.Logger):
            lg.setLevel(saved_levels.get(name, logging.NOTSET))


@pytest.fixture
def fts_engine(tmp_path: Path):
    """Engine SQLite su `tmp_path` con `alembic upgrade head` gia' applicato.

    A differenza del resto della suite (`Base.metadata.create_all()` su `sqlite://`
    in-memory), qui gira la migration reale: `transactions_fts` e i suoi 3 trigger
    (revision 0005) esistono davvero nel DB restituito. Mai `data/portfolio.db`: il file
    vive in `tmp_path`, cancellato da pytest a fine sessione.

    Fixture volutamente minima (nome chiaro apposta): T4 la estende per i test dei
    filtri avanzati che hanno bisogno dello stesso DB migrato a head.
    """
    db_path = tmp_path / "fts_test.db"
    engine = create_engine(f"sqlite:///{db_path}", future=True)
    with engine.connect() as connection:
        run_alembic_upgrade(connection)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(autouse=True)
def _no_replica_refresh(monkeypatch):
    """Sostituisce `app.db.refresh_read_only_replica` con un no-op attorno a OGNI test (data-ops T1).

    La funzione vera copia `settings.db_path` su `settings.replica_path`: un test che la facesse
    girare per errore scriverebbe sulla replica reale. `autouse` perche' i test di
    manutenzione (azzeramento, mese, merge) passano da `maintenance.refresh_replica_best_effort()`,
    che la chiama come attributo di `app.db`, e nessuno di quei test deve ricordarsi di
    neutralizzarla.

    LIMITE NOTO: copre solo chi la risolve come attributo di `app.db`. `app/routers/imports.py` e
    `app/routers/backup.py` la importano PER NOME (`from app.db import ..., refresh_read_only_replica`):
    il loro riferimento non cambia con questo patch, e i test di quei router la neutralizzano da soli
    (`app.routers.imports.refresh_read_only_replica`, `backup_router.refresh_read_only_replica`).
    Un test che ripatcha lo stesso simbolo da se' resta valido: `monkeypatch` annulla in ordine inverso."""
    import app.db as app_db

    monkeypatch.setattr(app_db, "refresh_read_only_replica", lambda: None)


@pytest.fixture(autouse=True)
def _isolate_model_checks_file(monkeypatch, tmp_path):
    """Sposta il file delle verifiche dei modelli AI sotto `tmp_path` attorno a OGNI test (T8f, ADR-0040 p.13).

    `app.ai.model_checks.checks_path()` ricava il file dalla cartella del DB di produzione
    (`settings.db_path`): senza questa fixture un test che chiama `POST /ai/models/verify`, o che
    legge l'elenco dei modelli, scriverebbe/leggerebbe `data/ai_model_checks.json` dell'host, e il
    suo esito dipenderebbe dallo stato del disco. `autouse` perche' ogni test che costruisce un
    `GeminiProvider` o valida `ai_model` passa da qui. Sottocartella dedicata (non `tmp_path` nudo):
    i test del file temporaneo contano i file della cartella. Il test che verifica la derivazione del
    percorso importa la funzione vera PRIMA del patch (`from ... import checks_path as real_...`)."""
    import app.ai.model_checks as model_checks

    folder = tmp_path / "model-checks"
    folder.mkdir()
    monkeypatch.setattr(model_checks, "checks_path", lambda: folder / "ai_model_checks.json")


FAKE_BACKUP_TIMESTAMP = "20261125_120000"


@pytest.fixture
def fake_backup(monkeypatch):
    """Sostituisce `app.maintenance.create_backup` con un finto, NON autouse (data-ops T1).

    Il finto non scrive nulla su disco e ritorna un `BackupResult` con `timestamp` fisso
    (`FAKE_BACKUP_TIMESTAMP`) e `row_count=0`. Restituisce un oggetto con `timestamp` e `calls`
    (lista degli argomenti `(engine, source_db_path, dest_dir)` di ogni chiamata), cosi' i test
    delle operazioni distruttive verificano che il backup preventivo sia partito, e con quale
    timestamp compare nella risposta, senza produrre `.db`/`.xlsx` veri.

    Per far fallire il backup preventivo un test sostituisce `app.maintenance.create_backup`
    a sua volta (dopo questa fixture, o senza di essa)."""
    from types import SimpleNamespace

    from app import maintenance
    from app.backup import BackupResult

    state = SimpleNamespace(timestamp=FAKE_BACKUP_TIMESTAMP, calls=[])

    def _fake_create_backup(engine, source_db_path, dest_dir):
        state.calls.append((engine, source_db_path, dest_dir))
        stem = f"portfolio_backup_{state.timestamp}"
        return BackupResult(
            db_path=f"{dest_dir}/{stem}.db",
            xlsx_path=f"{dest_dir}/{stem}.xlsx",
            row_count=0,
            timestamp=state.timestamp,
        )

    monkeypatch.setattr(maintenance, "create_backup", _fake_create_backup)
    return state


MY_FINANCE_HEADER = ["Data e ora", "Categoria", "Conto", "Importo in valuta predefinita", "Valuta predefinita"]


@pytest.fixture
def make_my_finance_xlsx():
    """Costruisce i byte di un export My Finance SINTETICO (openpyxl, dati inventati, mai su disco).

    `make(spese=[...], entrate=[...], header=MY_FINANCE_HEADER, sheets=("Spese", "Entrate"))`: ogni riga e'
    `(datetime, categoria, conto, importo)`; riga 1 = titolo, riga 2 = header, poi i dati (ADR-0013).
    `sheets` permette di omettere un foglio, `header` di togliere una colonna."""
    import io

    from openpyxl import Workbook

    def make(spese=(), entrate=(), *, header=MY_FINANCE_HEADER, sheets=("Spese", "Entrate")) -> bytes:
        workbook = Workbook()
        workbook.remove(workbook.active)
        for name, rows in (("Spese", spese), ("Entrate", entrate)):
            if name not in sheets:
                continue
            sheet = workbook.create_sheet(name)
            sheet.append(["Periodo di prova"])
            sheet.append(list(header))
            for date, category, account, amount in rows:
                sheet.append([date, category, account, amount, "EUR"])
        buffer = io.BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()

    return make


@pytest.fixture
def fake_master_workbook(monkeypatch):
    """Per i test che sostituiscono `parse_master_sheet_xlsx`: i byte caricati non sono un `.xlsx`, quindi
    il workbook finto ha il solo foglio `2026` (ADR-0043: l'import legge i fogli-anno `>=` minimo)."""
    from types import SimpleNamespace

    from app.routers import imports as imports_router

    monkeypatch.setattr(
        imports_router, "_open_workbook", lambda _content: SimpleNamespace(sheet_names=["2026"], close=lambda: None)
    )


@pytest.fixture
def import_env(monkeypatch):
    """App con solo il router `imports` su un DB in-memory (`create_all`), parser VERI (nessun finto).

    Espone `client`, `Session` (per seminare/contare) e `post(path, data)` che carica `data` come
    `export.xlsx`. Il dry-run storico leggerebbe `get_effective` dal DB reale: lo si fissa a 2026."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from types import SimpleNamespace

    from app.db import get_session
    from app.routers import imports as imports_router

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)

    def override_get_session():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    app = FastAPI()
    from starlette.exceptions import HTTPException as StarletteHTTPException

    from app.main import _http_exception_handler

    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)  # frase fissa sul limite multipart
    app.include_router(imports_router.router)
    app.dependency_overrides[get_session] = override_get_session
    monkeypatch.setattr(imports_router, "get_effective", lambda key, session=None: (2026, "env"))
    client = TestClient(app)

    def post(path: str, data: bytes, name: str = "export.xlsx", form: dict | None = None):
        """`form`: campi multipart aggiuntivi (es. `{"selected_ids": json.dumps([...])}`)."""
        return client.post(path, files={"file": (name, data, "application/octet-stream")}, data=form or {})

    try:
        yield SimpleNamespace(client=client, Session=Session, engine=engine, post=post)
    finally:
        engine.dispose()

# Istruzioni per GitHub Copilot — Personal Portfolio

Fonte di verità del progetto: `CLAUDE.md` (regole, stato, fasi), `docs/ARCHITECTURE.md` (stato
avanzamento, debito aperto, "Prompt di ripresa"), `docs/DECISIONS.md` (ADR), `docs/SECURITY.md`.
Se questo file e `CLAUDE.md` divergono, vale `CLAUDE.md`. Rispondi e scrivi commenti in **italiano**.

## Stack
Backend Python 3.12 + FastAPI + SQLAlchemy + Alembic, SQLite in WAL (unico writer = FastAPI).
Frontend React + Vite + TypeScript + TanStack Query + Tailwind v3 + Recharts (servito da FastAPI in
produzione). Docker Compose (`pp-backend`; `pp-metabase` opzionale, spenta di default, si accende con `docker compose --profile metabase up -d`).

## Regole non negoziabili (sintesi, stessa numerazione di CLAUDE.md)
1. Nessun secret nei commit (hook pre-commit content-based). Mai leggere, scrivere o citare
   `.env`, `.env.example`, `secrets/`.
2. Schema DB solo con `alembic revision`; `alembic heads` deve dare **una** riga.
3. FastAPI è l'unico writer; Metabase legge solo la replica.
4. Hash di dedup solo su campi stabili, mai editabili (ADR-0005).
5. Dubbi o incoerenze: fermarsi e chiedere, non indovinare.
6. `/settings` è l'unico punto di configurazione esposto all'utente.
7. Nessun valore di secret o id di risorsa privata in una risposta HTTP o in UI
   (`AI_API_KEY`, `GOOGLE_OAUTH_TOKEN_PATH`, `GDRIVE_BACKUP_FOLDER_ID`). `GOOGLE_API_KEY` e
   `GEMINI_API_KEY` non esistono e non vanno introdotte.
8. Nessuna route SPA con lo stesso path esatto di un endpoint API (pagine in italiano, endpoint in
   inglese).
9. Nessun dato personale reale (importi, conti, categorie, conteggi, nomi di file di backup) in file
   tracciati: repository pubblico. Solo segnaposto o esempi inventati. Controllo: hook più
   `.git/info/personal-denylist`, da tenere aggiornato a mano.

Head Alembic, conteggio dei test e versione cambiano a ogni fase: lo stato corrente è in `CLAUDE.md`
e in `docs/ARCHITECTURE.md`, non qui.

## Cose che rompono facilmente
- `alembic/env.py` governa le FK per tutte le migration; un `batch_alter_table` su altre tabelle
  richiede una deroga motivata (ADR-0037) e la guardia sulla tabella temporanea.
- `_alembic_config()` in `backend/app/backup.py` non passa `alembic.ini` (altrimenti `fileConfig`
  silenzia i logger dell'app).
- `LOG_LEVEL` non abbassa mai sotto WARNING i logger di terze parti (ADR-0036).
- `backend/tests/test_fts_triggers.py` è un canary: non invertirlo.
- Parola vietata nel codice: "patrimonio" (si dice "saldo cumulato"): `git grep -i patrimon -- backend frontend/src` = 0 (il controllo vale per il codice; questa riga e i documenti possono citare il divieto).
- Mai `SELECT fts5_version()` (non esiste): `PRAGMA compile_options` + virtual table di prova.

## Comandi
```bash
cd backend && python -m pytest -q          # tutti verdi (Python 3.12); il numero atteso è in CLAUDE.md
cd backend && alembic heads                # una sola riga; la revision attuale è in CLAUDE.md
cd frontend && npm run build               # tsc -b + vite build
cd frontend && npx oxlint                  # un warning preesistente in theme-provider.tsx
```
Test e migration solo su DB scratch (`DB_PATH=<file temporaneo>`), mai su `data/portfolio.db`.
Il DB vivo e lo stack di produzione non si toccano senza richiesta esplicita.

## Convenzioni
- Stile e densità dei commenti come nel codice circostante; italiano per commenti e messaggi UI.
- Nessun colore hardcoded nel frontend: solo token semantici del tema (light e dark).
- Commit piccoli, messaggi in stile `fix(area): ...`; push solo su richiesta.

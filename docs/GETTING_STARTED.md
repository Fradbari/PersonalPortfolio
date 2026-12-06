# Getting Started — Personal Portfolio

Guida avvio da zero. Per la guida funzionale (cosa fare una volta avviato) vedi
[USER_GUIDE.md](USER_GUIDE.md). Per la panoramica del progetto vedi il [README](../README.md); per
l'indice di tutti i documenti [docs/README.md](README.md).

## Prerequisiti

- **Docker** + **Docker Compose** (v2, comando `docker compose`, non `docker-compose`). Su
  Windows: Docker Desktop, avviato prima di iniziare.
- **Git**.
- **Credenziali Google Drive (opzionali)** — solo se vuoi il backup automatico su Drive
  (Fase 4). Senza, il backup locale funziona comunque (degradazione graceful, ADR-0018 p.3).
  Serve un client OAuth Google (tipo Desktop app) e un token generato una tantum con
  `scripts/gdrive_oauth_setup.py` (ADR-0035) —
  procedura completa in [SECURITY.md § Backup su Google Drive](SECURITY.md#backup-su-google-drive-oauth-utente-fase-4-adr-0018-rimedio-adr-0035).
- **Chiave AI (opzionale)** — solo per la query in linguaggio naturale (Fase 6). Senza,
  l'endpoint `/ai/query` risponde 400 con un messaggio esplicito, il resto dell'app resta invariato.

## 1. Clone e configurazione

```bash
git clone <url-repo>
cd PersonalPortfolio

# attiva il pre-commit hook (ADR-0011) — fallo subito, prima del primo commit.
# Serve solo se contribuisci al codice; cosa controlla e come completarlo: SECURITY.md
git config core.hooksPath .githooks

# copia il template env (opzionale: l'app parte anche senza .env, usa i default)
cp .env.example .env
```

Variabili rilevanti in `.env` (vedi `.env.example` per l'elenco completo commentato):
- `BACKEND_PORT` (default 8000), `METABASE_PORT` (default 3000)
- `GOOGLE_OAUTH_TOKEN_PATH` + `GDRIVE_BACKUP_FOLDER_ID` — solo se vuoi backup su Drive
- `BACKUP_ON_STARTUP`, `BACKUP_RETENTION` — valori iniziali del backup; una volta avviata l'app si
  cambiano da **Impostazioni** (la scelta salvata lì ha la precedenza)
- `AI_PROVIDER` + `AI_API_KEY` + `AI_MODEL` — solo se vuoi la query AI (**mai** `GEMINI_API_KEY`,
  la config è provider-agnostica, ADR-0023)

Il file di token OAuth generato dallo script va nella cartella `./secrets/` dell'host (montata
read-only su `/secrets` nel container, mai committata — è gitignored); `GOOGLE_OAUTH_TOKEN_PATH`
punta al suo percorso nel container (per esempio `/secrets/<file-token>.json`).

## 2. Avvio

```bash
docker compose up -d --build
```

`--build` serve al primo avvio e dopo ogni `git pull` che tocca codice; se non è cambiato nulla
il rebuild è no-op. Per riavvii successivi senza modifiche basta `docker compose up -d`.

Verifica health:
```bash
curl http://localhost:8000/health
```
(In PowerShell `curl` è un alias di un altro comando: usa `curl.exe`, oppure apri l'indirizzo nel
browser.) Risposta attesa: `200` con `{"status":"ok","phase":"..."}`. Entrambi i container devono risultare
`healthy` (`docker compose ps`) — il backend tipicamente entro ~90s (`start_period`), Metabase
può impiegare diversi minuti al primo avvio (JVM, `start_period: 900s`, più lento su Raspberry
Pi che su desktop, ADR-0024).

## 3. Primo accesso

| Servizio | URL | Note |
|---|---|---|
| **Backend API** | `http://localhost:8000` | Anche Swagger UI su `/docs` |
| **UI React** | `http://localhost:8000` | **Stessa porta del backend** — build statico servito dal container FastAPI (ADR-0019), nessun servizio separato in produzione |
| **Metabase** | `http://localhost:3000` | Parte vuota: il primo accesso richiede di creare l'account Metabase e di collegare la replica come database SQLite (procedura in [USER_GUIDE.md](USER_GUIDE.md), sezione «Dashboard Metabase»; non è gestito da questo repo) |

**Nota sulla porta 5173**: esiste solo in modalità sviluppo (`npm run dev` dentro `frontend/`,
Vite dev server con hot-reload). In produzione (il `docker compose up` sopra) non è esposta:
la UI React è servita insieme al backend sulla 8000. Vedi [frontend/README.md](../frontend/README.md)
per lo sviluppo locale del frontend fuori Docker.

## 4. Hook pre-commit (solo per chi contribuisce)

Se vuoi solo usare l'app, salta questo passo. Chi modifica il codice lo ha già attivato al passo 1
(`git config core.hooksPath .githooks`): l'hook blocca i commit che contengono secret o dati
personali reali. Il repository è pubblico, quindi l'hook va attivato **in ogni clone**; oltre alle
regole versionate usa anche un elenco di termini vietati che vive solo in locale e che ogni
sviluppatore tiene aggiornato. Cosa controlla, come completare l'elenco e come provarlo con un file
finto: [SECURITY.md § Test del hook](SECURITY.md#test-del-hook) e la sezione «Dati personali nel
repository pubblico».

## 5. Risoluzione problemi comuni

**Porta occupata** (`8000` o `3000` già in uso): cambia `BACKEND_PORT`/`METABASE_PORT` in `.env`,
poi `docker compose up -d --build`.

**Secrets mancanti**: l'app parte comunque. Drive e AI restano disattivi con errore esplicito
sulle rispettive funzionalità (degradazione graceful) — nessun crash, nessun impatto sul resto.

**Migrazione DB non applicata / schema disallineato**: le migrazioni Alembic girano dentro il
container backend, non servono comandi manuali per il normale avvio. Se serve intervenire a mano:
```bash
docker compose exec backend alembic upgrade head
```
Non modificare mai lo schema a mano (`ALTER TABLE` diretto) — ogni cambio richiede una
`alembic revision -m "descrizione"` (ADR-0003, regola non negoziabile in CLAUDE.md).

**Metabase resta `unhealthy` a lungo**: normale nei primi minuti (JVM lenta ad avviarsi,
specie su Raspberry Pi). Il `start_period: 900s` in `docker-compose.yml` è intenzionalmente
alto per non uccidere un avvio lento — se supera i 10 minuti vedi il protocollo di misura in
[RASPBERRY-PI.md](RASPBERRY-PI.md) (ADR-0025).

**Replica Metabase vuota/non aggiornata**: la replica si rigenera a fine import, dopo un restore,
dopo le operazioni sui dati (cancellazione di un mese, azzeramento, unione o eliminazione conti) e
dopo la cancellazione di una chat, non in continuo: modifiche e inserimenti di singole transazioni
non la aggiornano. È un meccanismo a snapshot, non realtime (ADR-0004).

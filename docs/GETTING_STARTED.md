# Getting Started — Personal Portfolio

Guida avvio da zero. Per la guida funzionale (cosa fare una volta avviato) vedi
[USER_GUIDE.md](USER_GUIDE.md). Per la panoramica del progetto vedi il [README](../README.md); per
l'indice di tutti i documenti [docs/README.md](README.md).

**Indice**: [Prerequisiti](#prerequisiti) · [1. Clone e configurazione](#1-clone-e-configurazione) ·
[2. Avvio](#2-avvio) · [3. Primo accesso](#3-primo-accesso) ·
[4. Hook pre-commit](#4-hook-pre-commit-solo-per-chi-contribuisce) · [5. Problemi comuni](#5-problemi-comuni)

## Prerequisiti

- **Docker** + **Docker Compose** (v2, comando `docker compose`, non `docker-compose`). Su
  Windows: Docker Desktop, avviato prima di iniziare.
- **Git**.
- **Credenziali Google Drive (opzionali)** — solo se vuoi il backup automatico su Drive.
  Senza, il backup locale funziona comunque (degradazione graceful, ADR-0018 p.3).
  Serve un client OAuth Google (tipo Desktop app) e un token generato una tantum con
  `scripts/gdrive_oauth_setup.py` (ADR-0035) —
  procedura completa in [SECURITY.md § Backup su Google Drive](SECURITY.md#backup-su-google-drive-oauth-utente-fase-4-adr-0018-rimedio-adr-0035).
- **Chiave AI (opzionale)** — solo per la query in linguaggio naturale. Senza,
  l'endpoint `/ai/query` risponde 400 con un messaggio esplicito, il resto dell'app resta invariato.

## 1. Clone e configurazione

```bash
git clone <url-repo>
cd <cartella-del-clone>

# attiva il pre-commit hook (ADR-0011) — fallo subito, prima del primo commit.
# Serve solo se contribuisci al codice; cosa controlla e come completarlo: SECURITY.md
git config core.hooksPath .githooks

# copia il template env (opzionale: l'app parte anche senza .env, usa i default)
cp .env.example .env
```

Variabili rilevanti in `.env` (vedi `.env.example` per l'elenco completo commentato):
- `BACKEND_PORT` (default 8000), `METABASE_PORT` (default 3000, usata solo con il profilo `metabase`)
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

Cosa succede, in sintesi:

```mermaid
flowchart TD
    A["git clone e cd nella cartella"] --> B["docker compose up -d --build"]
    B --> C["Build dell'immagine backend: frontend compilato e dipendenze Python"]
    C --> D["pp-backend parte: alembic upgrade head, poi uvicorn"]
    D --> E{"/health risponde 200?"}
    E -->|"sì, di norma entro circa 90 secondi"| F["Apri http://localhost:8000"]
    E -->|"no"| G["docker compose logs backend, vedi Problemi comuni"]
    D -.->|"opzionale: solo con --profile metabase"| H["pp-metabase parte: healthy dopo qualche minuto"]
    H -.-> I["Apri http://localhost:3000 e crea l'account Metabase"]
```

Metabase è opzionale, spenta di default; si accende con `docker compose --profile metabase up -d`.
Senza il profilo `docker compose up -d` avvia solo il backend, e basta: UI React e replica funzionano
lo stesso.

Verifica health:
```bash
curl http://localhost:8000/health
```
(In PowerShell `curl` è un alias di un altro comando: usa `curl.exe`, oppure apri l'indirizzo nel
browser.) Risposta attesa: `200` con `{"status":"ok","phase":"..."}`. Il container backend deve
risultare `healthy` (`docker compose ps`) — il backend tipicamente entro ~90s (`start_period`).
Metabase, se acceso con il profilo (opzionale, spenta di default), può impiegare diversi minuti al
primo avvio (JVM, `start_period: 900s`, più lento su Raspberry Pi che su desktop, ADR-0024): con il
solo `docker compose up -d` non c'è nessun `pp-metabase` da attendere.

## 3. Primo accesso

| Servizio | URL | Note |
|---|---|---|
| **Backend API** | `http://localhost:8000` | Anche Swagger UI su `/docs` |
| **UI React** | `http://localhost:8000` | **Stessa porta del backend** — build statico servito dal container FastAPI (ADR-0019), nessun servizio separato in produzione |
| **Metabase** | `http://localhost:3000` | Opzionale, spenta di default; si accende con `docker compose --profile metabase up -d`. Parte vuota: il primo accesso richiede di creare l'account Metabase e di collegare la replica come database SQLite (procedura in [USER_GUIDE.md](USER_GUIDE.md), sezione «Dashboard Metabase»; non è gestito da questo repo) |

> [!NOTE]
> La porta 5173 esiste solo in modalità sviluppo (`npm run dev` dentro `frontend/`, Vite dev server
> con hot-reload). In produzione (il `docker compose up` sopra) non è esposta: la UI React è servita
> insieme al backend sulla 8000. Vedi [frontend/README.md](../frontend/README.md) per lo sviluppo
> locale del frontend fuori Docker.

Al primo avvio il database è vuoto: da qui in poi segui la [guida utente](USER_GUIDE.md), a partire
dall'import del file mensile.

## 4. Hook pre-commit (solo per chi contribuisce)

Se vuoi solo usare l'app, salta questo passo. Chi modifica il codice lo ha già attivato al passo 1
(`git config core.hooksPath .githooks`): l'hook blocca i commit che contengono secret o dati
personali reali. Il repository è pubblico, quindi l'hook va attivato **in ogni clone**; oltre alle
regole versionate usa anche un elenco di termini vietati che vive solo in locale e che ogni
sviluppatore tiene aggiornato. Cosa controlla, come completare l'elenco e come provarlo con un file
finto: [SECURITY.md § Test del hook](SECURITY.md#test-del-hook) e la sezione «Dati personali nel
repository pubblico».

## 5. Problemi comuni

<details>
<summary><strong>Porta occupata</strong> (8000 o 3000 già in uso)</summary>

Cambia `BACKEND_PORT` (o `METABASE_PORT`, se usi il profilo `metabase`) in `.env`, poi `docker compose up -d --build`.

</details>

<details>
<summary><strong>Secret mancanti</strong></summary>

L'app parte comunque. Drive e AI restano disattivi con errore esplicito sulle rispettive
funzionalità (degradazione graceful) — nessun crash, nessun impatto sul resto.

</details>

<details>
<summary><strong>Migrazione DB non applicata o schema disallineato</strong></summary>

Le migrazioni Alembic girano dentro il container backend, non servono comandi manuali per il
normale avvio. Se serve intervenire a mano:

```bash
docker compose exec backend alembic upgrade head
```

Non modificare mai lo schema a mano (`ALTER TABLE` diretto): ogni cambio richiede una
`alembic revision -m "descrizione"` (ADR-0003, regola non negoziabile in CLAUDE.md).

</details>

<details>
<summary><strong>Metabase resta <code>unhealthy</code> a lungo</strong></summary>

Riguarda solo il caso in cui hai acceso Metabase con `docker compose --profile metabase up -d`
(opzionale, spenta di default). Normale nei primi minuti (JVM lenta ad avviarsi, specie su Raspberry Pi). Il `start_period: 900s`
in `docker-compose.yml` è intenzionalmente alto per non uccidere un avvio lento — se supera i 10
minuti vedi il protocollo di misura in [RASPBERRY-PI.md](RASPBERRY-PI.md) (ADR-0025).

</details>

<details>
<summary><strong>Replica Metabase vuota o non aggiornata</strong></summary>

La replica si rigenera a fine import, dopo un restore, dopo le operazioni sui dati (cancellazione
di un mese, azzeramento, unione o eliminazione conti) e dopo la cancellazione di una chat, non in
continuo: modifiche e inserimenti di singole transazioni non la aggiornano. È un meccanismo a
snapshot, non realtime (ADR-0004).

</details>

<details>
<summary><strong>Il backend non risponde su <code>/health</code></strong></summary>

Guarda i log: `docker compose logs backend`. Durante i primi ~90 secondi il container risulta
`starting`: è normale. Se si riavvia in continuazione, il messaggio d'errore nei log indica di
solito la causa.

</details>

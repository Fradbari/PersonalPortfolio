# Personal Portfolio

App per la finanza personale, **dockerizzata** e pensata per un solo utente. Unisce in un'unica
sorgente, normalizzata a livello di singola transazione, lo storico di un foglio Google (esportato
in `.xlsx`) e l'export mensile dell'app **My Finance** (`.xlsx`). Sopra i dati offre una dashboard,
backup automatici e un assistente AI che risponde a domande in italiano sui tuoi numeri.

Si avvia con un solo comando Docker e non dipende da servizi a pagamento: i dati restano in un
file SQLite sul tuo disco.

## Cosa fa

- **Import** dell'export mensile My Finance e migrazione una tantum dello storico (con anteprima
  *dry-run* obbligatoria prima di scrivere); i duplicati vengono riconosciuti e saltati.
- **Transazioni**: elenco con filtri avanzati e ricerca testuale, inserimento manuale, modifica di
  commento, tag e categoria, eliminazione.
- **Dashboard** nell'interfaccia React (dati live) e in **Metabase** (su una replica in sola lettura).
- **Backup** del database e export `.xlsx` in chiaro, in locale e (opzionale) su Google Drive,
  con rotazione e ripristino.
- **Assistente AI** (opzionale, disattivo di default): domande in linguaggio naturale; il modello
  può solo *leggere* i dati, mai scriverli.

```
 export My Finance (.xlsx) ──┐
                             ├──►  FastAPI (ETL + dedup)  ──►  SQLite (WAL)
 foglio storico (.xlsx)    ──┘      unico writer sul DB          │
                                                                 ├──►  UI React (letture live)
                                                                 ├──►  replica read-only ──► Metabase
                                                                 ├──►  backup .db + .xlsx ──► disco / Google Drive
                                                                 └──►  assistente AI (solo lettura) ◄──► Gemini
```

**Termini usati nei documenti.** *Replica*: copia in sola lettura del database, rigenerata a
operazione conclusa, che legge Metabase. *Dry-run*: anteprima di un import che non scrive nulla.
*ADR*: Architecture Decision Record, una decisione tecnica motivata, raccolta in
[docs/DECISIONS.md](docs/DECISIONS.md). *Fase / Blocco*: tappe della roadmap, descritte in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Stack

| Livello | Tecnologia |
|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy, pandas/openpyxl per l'ETL |
| Storage | SQLite in WAL mode, migrazioni con Alembic |
| Interfaccia | React + TypeScript + Vite, TanStack Query, Tailwind v3, Recharts (servita da FastAPI) |
| Dashboard BI | Metabase (versione pinnata nel `docker-compose.yml`) |
| AI | Google Gemini tramite un adapter provider-agnostico |
| Infra | Docker Compose, volumi persistenti, immagine multi-arch (amd64 ora, arm64 predisposta) |

## Avvio rapido (Windows)

Servono **Docker Desktop** (con Compose v2) e **Git**.

```bash
git clone <url-repo>
cd <cartella-del-clone>
git config core.hooksPath .githooks     # solo se vuoi contribuire: attiva il controllo pre-commit
docker compose up -d --build
```

Poi apri **http://localhost:8000** (interfaccia, API e Swagger su `/docs`); `/health` risponde
`200` quando il backend è pronto. Metabase è su **http://localhost:3000** e al primo avvio può
impiegare qualche minuto. Prerequisiti completi, primo accesso e risoluzione dei problemi:
[docs/GETTING_STARTED.md](docs/GETTING_STARTED.md).

## Configurazione

L'app parte con i default, senza alcuna configurazione. Le impostazioni di uso quotidiano si
cambiano dalla pagina **Impostazioni** dell'interfaccia. Le variabili d'ambiente lette da
`docker-compose.yml` e dal backend sono:

- porte sull'host (mappature di Docker, nel container il backend ascolta sempre su 8000):
  `BACKEND_PORT`, `METABASE_PORT`
- backup: `BACKUP_ON_STARTUP`, `BACKUP_RETENTION`, `GOOGLE_OAUTH_TOKEN_PATH`, `GDRIVE_BACKUP_FOLDER_ID`
- assistente AI: `AI_PROVIDER`, `AI_API_KEY`, `AI_MODEL`
- import e log: `IMPORT_MIN_YEAR`, `LOG_LEVEL`

Chiavi e token non si scrivono mai nel repository né compaiono in una risposta HTTP o nell'interfaccia.
Come fornirli a runtime: [docs/SECURITY.md](docs/SECURITY.md).

## Struttura del repository

```
backend/       FastAPI, modelli, migrazioni Alembic, ETL, layer AI, test (pytest)
frontend/      interfaccia React + Vite (buildata nell'immagine Docker del backend)
docs/          documentazione (indice in docs/README.md); docs/superpowers = spec e piani storici
scripts/       script di supporto (setup OAuth per Google Drive)
.githooks/     hook pre-commit contro secret e dati personali
.claude/       sottoagenti usati per sviluppare il progetto
docker-compose.yml   backend + Metabase
data/ replica/ backups/ secrets/ metabase-data/   volumi runtime, non versionati
```

## Dove leggere cosa

| Se vuoi... | leggi... |
|---|---|
| installare e fare il primo avvio | [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md) |
| usare l'app, pagina per pagina | [docs/USER_GUIDE.md](docs/USER_GUIDE.md) |
| capire come è fatta e a che punto è | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| sapere perché è stata presa una scelta | [docs/DECISIONS.md](docs/DECISIONS.md) (ADR) |
| gestire secret, privacy, flusso verso il provider AI | [docs/SECURITY.md](docs/SECURITY.md) |
| sviluppare il frontend | [frontend/README.md](frontend/README.md) |
| sviluppare il backend | [backend/README.md](backend/README.md) |
| le regole non negoziabili del progetto | [CLAUDE.md](CLAUDE.md) |
| installarla su Raspberry Pi | [docs/RASPBERRY-PI.md](docs/RASPBERRY-PI.md) (non ancora validata su hardware) |
| tutto l'indice dei documenti | [docs/README.md](docs/README.md) |

## Stato e versione

Versione **0.1.0-phase14.3**. Il backend, l'interfaccia (8 pagine), il backup, la
chat AI con storico e le operazioni sui dati (unione e eliminazione conti, cancellazione di un
mese, azzeramento) sono completi e funzionanti. Il dettaglio fase per fase e i prossimi passi
(tra cui rendere Metabase opzionale) sono in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Limiti noti

- **Assistente AI e piano gratuito di Gemini**: le quote sono basse e il servizio può essere
  sovraccarico nelle ore di punta (errori 503); la modalità "Automatico" prova più modelli in
  ordine. Con i servizi gratuiti di Google i dati inviati possono essere usati per migliorare i
  loro prodotti.
- **Dati inviati a Google**: quando fai una domanda all'assistente, la domanda e i risultati letti
  dal database (inclusi commenti e tag che hai scritto) escono dalla tua rete verso il provider.
  L'invio parte solo quando premi "Chiedi". Dettagli in [docs/SECURITY.md](docs/SECURITY.md).
- **Nessuna autenticazione**: l'app è pensata per la rete locale e non va esposta a Internet
  (ADR-0009).
- **Metabase** parte vuota: la connessione alla replica e le dashboard non sono versionate nel
  repository e vanno create al primo accesso (procedura in [docs/USER_GUIDE.md](docs/USER_GUIDE.md)).
  Legge una replica che si rigenera solo a operazione conclusa (import, restore, operazioni sui
  dati), quindi non è in tempo reale: dettagli in [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md).
- **Raspberry Pi (arm64)**: build e runbook pronti, ma non provati su hardware reale.

## Privacy

Il repository è **pubblico**: non contiene dati personali reali (importi, conti, categorie,
conteggi, nomi dei file di backup), solo segnaposto o esempi inventati. Lo garantisce l'hook
pre-commit, che blocca anche i secret, insieme a un elenco di termini vietati tenuto in locale
da ogni sviluppatore. Come funzionano e come si aggiornano:
[docs/SECURITY.md](docs/SECURITY.md).

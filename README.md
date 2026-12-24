# Personal Portfolio

App per la finanza personale, **dockerizzata** e pensata per un solo utente. Unisce in un'unica
sorgente, normalizzata a livello di singola transazione, lo storico di un foglio Google (esportato
in `.xlsx`) e l'export mensile dell'app **My Finance** (`.xlsx`). Sopra i dati offre una dashboard,
backup automatici e un assistente AI che risponde a domande in italiano sui tuoi numeri.

Si avvia con un solo comando Docker e non dipende da servizi a pagamento: i dati restano in un
file SQLite sul tuo disco.

## Indice

- [Cosa fa](#cosa-fa)
- [Architettura](#architettura)
- [Le pagine dell'interfaccia](#le-pagine-dellinterfaccia)
- [Stack](#stack)
- [Avvio rapido (Windows)](#avvio-rapido-windows)
- [Configurazione](#configurazione)
- [Struttura del repository](#struttura-del-repository)
- [Dove leggere cosa](#dove-leggere-cosa)
- [Come è stato costruito](#come-è-stato-costruito)
- [Stato e versione](#stato-e-versione)
- [Limiti noti](#limiti-noti)
- [Privacy](#privacy)

## Cosa fa

- **Import** dell'export mensile My Finance e migrazione una tantum dello storico (con anteprima
  *dry-run* obbligatoria prima di scrivere). Lo storico legge tutti i fogli-anno a partire dall'anno
  minimo impostato, ed elenca quelli non letti con il motivo.
- **Selezione nell'import**: prima di scrivere si scelgono le transazioni da importare con un albero
  Anno > Mese > Giorno, navigabile da tastiera; le righe non selezionate non vengono scritte.
- **Doppioni tra le due fonti**: le transazioni che coincidono tra My Finance e storico (stessa data,
  tipo e importo; per le entrate stesso anno, mese e importo) sono segnalate in entrambi gli ordini di
  import ed escluse di default; si possono includere selezionandole nell'albero. I duplicati della
  stessa fonte vengono sempre riconosciuti e saltati.
- **Transazioni**: elenco con filtri avanzati e ricerca testuale, inserimento manuale, modifica di
  commento, tag e categoria, eliminazione.
- **Dashboard** nell'interfaccia React (dati live), con selettore «Ultimi 12 mesi» / «Tutto» e cash
  flow annuale con «Tutto»; e in **Metabase** (su una replica in sola lettura; opzionale, spenta di default; si accende con `docker compose --profile metabase up -d`).
- **Backup** del database e export `.xlsx` in chiaro, in locale e (opzionale) su Google Drive,
  con rotazione e ripristino.
- **Assistente AI** (opzionale, disattivo di default): domande in linguaggio naturale; il modello
  può solo *leggere* i dati, mai scriverli.

**Termini usati nei documenti.** *Replica*: copia in sola lettura del database, rigenerata a
operazione conclusa, che Metabase legge quando è accesa. *Dry-run*: anteprima di un import che non scrive nulla.
*ADR*: Architecture Decision Record, una decisione tecnica motivata, raccolta in
[docs/DECISIONS.md](docs/DECISIONS.md). *Fase / Blocco*: tappe della roadmap, descritte in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Architettura

Un container sempre attivo (`pp-backend`), un secondo container opzionale (`pp-metabase`, opzionale,
spenta di default; si accende con `docker compose --profile metabase up -d`) e cinque cartelle montate
dall'host. Il backend è l'**unico writer** sul database; tutto il resto legge.

```mermaid
flowchart LR
    MF["Export My Finance (.xlsx)"]
    HS["Foglio storico (.xlsx)"]

    subgraph Docker["docker compose"]
        direction LR
        subgraph BE["pp-backend: FastAPI, porta 8000"]
            ETL["Import: ETL e dedup"]
            API["API e interfaccia React"]
            AI["Assistente AI, solo lettura"]
        end
        MB["pp-metabase, porta 3000, opzionale (profilo metabase)"]
    end

    subgraph Host["Cartelle dell'host"]
        DB[("data/: SQLite in WAL")]
        REP[("replica/: copia in sola lettura")]
        BK[("backups/: .db e .xlsx")]
        SEC[("secrets/: token Drive, sola lettura")]
        MBD[("metabase-data/: metadati Metabase")]
    end

    GD["Google Drive, opzionale"]
    GEM["Gemini, opzionale"]
    USER(("Browser"))

    MF --> ETL
    HS --> ETL
    ETL -->|"scrive"| DB
    API -->|"legge e scrive"| DB
    AI -->|"legge"| DB
    DB -->|"rigenerata a operazione conclusa"| REP
    REP -.->|"legge (solo se Metabase è accesa)"| MB
    MB -.->|"legge e scrive"| MBD
    API -->|"backup"| BK
    BK -.->|"upload"| GD
    SEC -.-> API
    AI -.->|"domanda e risultati letti"| GEM
    USER --> API
    USER -.-> MB

    style MB stroke-dasharray: 5 5
    style MBD stroke-dasharray: 5 5
```

Le linee tratteggiate sono le uscite o gli ingressi opzionali. Metabase (e la sua cartella
`metabase-data/`) è opzionale e spenta di default: senza il profilo `metabase` il backend funziona da
solo, con la UI React e la replica che restano disponibili. La replica non è in tempo reale: si
rigenera a operazione conclusa, non a ogni modifica di una singola transazione (quali operazioni la
rigenerano: [docs/USER_GUIDE.md](docs/USER_GUIDE.md#importante-i-dati-sono-su-una-replica-non-in-tempo-reale)).

## Le pagine dell'interfaccia

L'interfaccia (React, servita dal backend su **http://localhost:8000**) ha nove pagine. Il
dettaglio di ciascuna è nella [guida utente](docs/USER_GUIDE.md).

| Pagina | Percorso | Cosa ci fai |
|---|---|---|
| Dashboard | `/` | KPI e grafici riepilogativi sui dati live (saldo cumulato, cash flow, spesa per categoria, trend del risparmio, confronto mese su mese), con selettore «Ultimi 12 mesi» / «Tutto» (il cash flow passa a vista annuale con «Tutto») |
| Transazioni | `/transazioni` | Elenco paginato con filtri nell'indirizzo, ricerca testuale, inserimento manuale, modifica ed eliminazione |
| Import | `/import` | Caricamento del file mensile My Finance (con «Test import» e conferma); import storico su tutti gli anni dal minimo impostato, con dry-run e commit con conferma; per entrambi, scelta delle transazioni da importare con un albero Anno > Mese > Giorno |
| Categorie pending | `/categorie-pending` | Assegni una categoria canonica alle voci non riconosciute durante l'import |
| Conti | `/conti` | Rinomini un conto, ne unisci due, elimini un conto senza transazioni |
| Backup | `/backup-restore` | Backup manuale, test di Google Drive, elenco e restore, «Zona pericolosa» (elimina un mese, azzera i dati) |
| Assistente AI | `/assistente-ai` | Domande in linguaggio naturale, conversazioni salvate in locale e riprendibili |
| Finanza | `/finanza` | PAC, contributo al risparmio, obiettivi di risparmio, simulatore PAC, scenario e consigli AI con avviso |
| Impostazioni | `/impostazioni` | L'unico punto di configurazione: tema, URL Metabase, anno minimo dell'import, backup, assistente AI, fuso orario |

## Stack

| Livello | Tecnologia |
|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy, pandas/openpyxl per l'ETL |
| Storage | SQLite in WAL mode, migrazioni con Alembic |
| Interfaccia | React + TypeScript + Vite, TanStack Query, Tailwind v3, Recharts (servita da FastAPI) |
| Dashboard BI | Metabase (versione pinnata nel `docker-compose.yml`), opzionale, spenta di default; si accende con `docker compose --profile metabase up -d` |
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
`200` quando il backend è pronto. Metabase è opzionale, spenta di default; si accende con
`docker compose --profile metabase up -d`, e a quel punto è su **http://localhost:3000**: al primo
avvio può impiegare qualche minuto. Prerequisiti completi, primo accesso e risoluzione dei problemi:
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
docker-compose.yml   backend; Metabase opzionale (profilo `metabase`)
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

## Come è stato costruito

Il progetto è cresciuto per fasi, ognuna con un piano e un registro di decisioni (ADR) che spiega le
scelte. Qui solo il quadro; lo stato vivo e i dettagli sono in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md),
i piani storici in `docs/superpowers/`.

| Fase | Contenuto | ADR principali |
|---|---|---|
| F0 | Fondazione, sicurezza, hook pre-commit | 0003 (migrazioni), 0004 (unico writer, replica), 0011 (secret) |
| F1-F2 | Import My Finance e migrazione dello storico, dedup per hash | 0005 (hash stabili), 0013, 0015 |
| F3 | Dashboard Metabase su replica read-only | 0004, 0017 |
| F4 | Backup locale e su Google Drive, restore | 0018, poi 0035 (OAuth utente) |
| F5 | Interfaccia React servita da FastAPI | 0019 |
| F6 | Assistente AI in sola lettura | 0023 |
| F7 | Raspberry Pi arm64: predisposto, parcheggiato in attesa dell'hardware | 0024, 0025 |
| F8-F14 | Tema scuro, impostazioni, inserimento manuale, filtri e ricerca, nuove dashboard, test di Drive, storico delle chat | 0026-0034 |
| Debito tecnico | Rientro del debito, logging | 0036, 0037 |
| Blocco 1 `data-ops` | Azzeramento dati, cancellazione di un mese, unione ed eliminazione conti | 0038, 0039 |
| Blocco 2 `ai-chat-ux` | Chat AI: data e fuso, attesa visibile, modello selezionabile | 0040 |
| Blocco `storico-anni-dashboard` (14.5, mergiato) | Import storico su tutti gli anni, selezione delle transazioni da importare, doppioni tra le due fonti, dashboard su 12 mesi o tutto lo storico | 0043 (proposto) |
| Blocco 3 `metabase-optional` (14.6, mergiato) | Metabase spenta di default, profilo `metabase` | 0041 |

Il registro completo degli ADR, con motivazioni e alternative scartate, è in
[docs/DECISIONS.md](docs/DECISIONS.md).

## Stato e versione

Versione **0.1.0-phase14.7** (branch `finanza-obiettivi`, in attesa di merge; la produzione è ancora alla versione precedente): aggiunge la pagina Finanza (PAC, obiettivi di risparmio, simulatore, scenario e consigli AI). Il backend, l'interfaccia (9 pagine), il backup, la
chat AI con storico e le operazioni sui dati (unione e eliminazione conti, cancellazione di un
mese, azzeramento) sono completi e funzionanti. Il dettaglio fase per fase e i prossimi passi
(Metabase opzionale, blocco 14.6 già in `master`) sono in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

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
  Legge una replica che si rigenera solo a operazione conclusa, quindi non è in tempo reale:
  dettagli in [docs/USER_GUIDE.md](docs/USER_GUIDE.md).
- **Raspberry Pi (arm64)**: build e runbook pronti, ma non provati su hardware reale.

## Privacy

Il repository è **pubblico**: non contiene dati personali reali (importi, conti, categorie,
conteggi, nomi dei file di backup), solo segnaposto o esempi inventati. Lo garantisce l'hook
pre-commit, che blocca anche i secret, insieme a un elenco di termini vietati tenuto in locale
da ogni sviluppatore. Come funzionano e come si aggiornano:
[docs/SECURITY.md](docs/SECURITY.md).

# Personal Portfolio — Piano Architetturale (rev. 2)

## Context

Serve un'app **dockerizzata** per finanza personale che unifichi due fonti dati oggi separate:

1. **Master budget** su Google Sheets — formato *wide/pivot*: categorie come colonne (Alimentari, Caffè, <categoria>, <categoria>, <categoria>…), un tab per mese/anno, date `DD mese YYYY`, valuta EUR, righe con `Stipendio` per entrate e `Totale`/`Differenza` come sommari.
2. **Export mensile "My Finance"** (`ru.innim.my_finance`) → `.xlsx` — formato *long/tidy*: una riga per transazione, sheet `Spese`/`Entrate`/`Bonifici`, colonne ricche (`Data e ora`, `Categoria`, `Conto`, importi multi-valuta, `Tag`, `Commento`), date `DD/M/YYYY`, EUR.

Il problema: dati frammentati, nessuna dashboard, nessun backup strutturato, storico bloccato in un foglio pivot difficile da interrogare. Obiettivo: unica **sorgente di verità normalizzata a livello transazione**, con dashboard/insight, backup automatico e predisposizione AI — gestibile da **solo sviluppatore**, **one-click su Docker** (Windows ora, Raspberry Pi dopo), **senza vendor lock-in**.

**Nota fase**: pianificazione architetturale. *Nessun codice in questa sessione* — implementazione fase per fase nelle prossime.

## Decisioni confermate dall'utente

| Tema | Scelta |
|------|--------|
| Frontend/dashboard | **Ibrido** — Metabase subito (disaccoppiato, vedi C1), UI React custom in fase successiva |
| Storage canonico | **SQLite** (file singolo, WAL mode) |
| Vecchio Google Sheet master | **Migrazione una tantum**, con **dry-run** obbligatorio |
| Backup Google Drive | **OAuth utente** (refresh token, scope `drive.file`, ADR-0035; la Service Account iniziale è dismessa) |
| Backup trigger | **Manuale (pulsante)** sempre; **automatico solo all'avvio** se l'utente lo attiva in settings |
| Esposizione | **Solo rete locale** per ora — no auth/reverse proxy in questa fase (rivedere se esposto fuori) |
| Cadenza ingestion | **Upload manuale** per ora — automazione da Drive rimandata |
| Bonifici/Transfer | **Esclusi** dal calcolo (non considerati) |
| Import storico | **Solo dal 2026** — tab precedenti non importati |
| Conti (Account) | Divisione per `Conto` mantenuta; conti ignoti **importati as-is** (no pending), rinominabili in post; **storico xls → tutto "principale"** |
| Migration tool | **Alembic** — ogni fase che tocca lo schema produce una revision |
| Governance | **CLAUDE.md** unica fonte di verità; stato avanzamento + prompt ripresa nel piano; sottoagenti di progetto |

---

## 1. Mappa dei needs utente

### Funzionali
- **N-F1** Import export mensile `.xlsx`/`.csv` My Finance (upload locale via web o pickup da Drive).
- **N-F2** Import una tantum storico master Google Sheet (adapter *un-pivot* wide→long) — **solo dal 2026**, con dry-run.
- **N-F3** Normalizzazione: schema transazione canonico + tabella mapping categorie tra le due fonti.
- **N-F4** Deduplica idempotente su hash a campi stabili (vedi C2).
- **N-F5** **Category reconciliation queue**: categorie non mappate rilevate all'import → stato `pending`, transazione importata comunque ma flaggata, UI per assegnare il mapping (vedi Q2).
- **N-F6** Divisione per conto: transazioni portano `account`; conti ignoti importati **as-is** (nessuna coda pending — il nome sorgente diventa il valore `account`, rinominabile in dashboard); storico → `principale`.
- **N-F7** Dashboard: trend mensili, spesa per categoria, entrate vs uscite, saldo/differenza, breakdown %.
- **N-F8** Insight finanziari personalizzati (top categorie, scostamenti vs media, alert budget).
- **N-F9** Backup: pulsante manuale sempre; auto all'avvio opzionale. DB + export "in chiaro" `.xlsx` → Drive **e** locale.
- **N-F10** Restore da backup.
- **N-F11** (Futuro) plugin AI con API key utente per insight NL.

### Non funzionali
- **N-NF1** One-click: `docker compose up` → app pronta, zero setup manuale.
- **N-NF2** Portabilità multi-arch: `linux/amd64` (Windows) + `linux/arm64` (Raspberry).
- **N-NF3** No vendor lock-in: dati sempre esportabili in formato aperto (`.xlsx`/`.csv`/SQLite).
- **N-NF4** Manutenibilità solo-dev: stack minimale, pochi servizi, config centralizzata.
- **N-NF5** Interfaccia moderna, esposta su webpage.
- **N-NF6** Sicurezza: key AI e credenziali Google (oggi token OAuth, ADR-0035) fuori dal repo, **con enforcement** (vedi C3).
- **N-NF7** Idempotenza e integrità dati. **Vincolo hash**: `hash_dedup` calcolato SOLO su campi stabili `(date_troncata_al_giorno, amount, category, account, type)` — **mai** su campi editabili post-import (`comment`, `tag`, timestamp con secondi).

---

## 2. Architettura proposta

Layered, container-per-responsabilità, unico `docker-compose.yml`.

```
┌─────────────────────────────────────────────────────────┐
│                     INGESTION LAYER                      │
│  Upload web (.xlsx/.csv)  ·  Drive pickup (SA)           │
│  Parser My Finance (long)  ·  Adapter master (un-pivot)  │
│  Category mapper + reconciliation queue  ·  Dedup (hash) │
└───────────────────────────┬─────────────────────────────┘
                            │  transazioni normalizzate
┌───────────────────────────▼─────────────────────────────┐
│              STORAGE LAYER — SQLite (WAL)                │
│  FastAPI = UNICO writer                                  │
│  Tabelle: transactions · categories · category_map ·     │
│  category_pending · accounts · import_batches · settings │
│  Volume Docker persistente                               │
└──────────┬───────────────────────────────┬──────────────┘
           │ write (live DB)               │ read-only replica snapshot
┌──────────▼───────────┐        ┌───────────▼──────────────┐
│   BACKEND (FastAPI)   │        │   FRONTEND LAYER          │
│  pandas/openpyxl ETL  │        │  FASE ora: Metabase       │
│  /import /transactions│        │   (legge replica R/O,     │
│  /insights /backup    │        │    versione pinnata)      │
│  /export /categories  │        │  FASE dopo: React+Vite    │
│  scheduler backup opt │◄───────┤   (consuma FastAPI)       │
└──────────┬────────────┘        └───────────────────────────┘
           │
┌──────────▼───────────┐        ┌──────────────────────────┐
│   AI LAYER (futuro)   │        │      INFRA LAYER         │
│  Adapter provider-agn │        │  compose · volumi · .env │
│  API key utente env   │        │  secrets enforcement     │
│  Insight NL aggregati │        │  backup SA Drive+locale  │
└───────────────────────┘        │  multi-arch · healthcheck│
                                 └──────────────────────────┘
```

**Backend**: **Python + FastAPI**. ETL finanziario = pandas/openpyxl (parsing `.xlsx`, un-pivot, dedup) via diretta; ecosistema AI maturo; un solo linguaggio → meno carico cognitivo solo-dev. Unico processo con accesso in scrittura al DB.

**C1 — Disaccoppiamento Metabase/SQLite** (antipattern risolto):
- SQLite in **WAL mode**: single writer (FastAPI) + reader concorrenti sicuri.
- Metabase **non** tocca il file live. Legge una **replica read-only** su volume `replica/`.
- **Meccanismo replica** (esplicito, no ambiguità): FastAPI esegue `shutil.copy2(db_live, db_replica)` **al completamento di ogni `import_batch`** — **mai** mid-write. WAL mode garantisce consistenza point-in-time durante la copia file. Nessuna finestra di inconsistenza.
- Metabase usa il suo H2 interno solo per metadati dashboard (non per i dati finanziari).
- **Alternativa** (se Metabase pesa troppo su Raspberry): saltare Metabase e anticipare la UI React alla Fase 3, puntando agli endpoint FastAPI. Decisione registrata come ADR.

**Schema canonico `transactions`**:
`id · date · amount · currency · type(expense|income) · category_id · account · comment · tag · source(master_sheet|my_finance) · import_batch_id · hash_dedup`
- `type` a 2 valori (transfer escluso per scelta utente).
- `hash_dedup` = hash di `(date@giorno, amount, category, account, type)` — contratto immutabile in DECISIONS.md.

**C2 — Dedup robusto**: hash su campi stabili sopra. Re-import stesso mese → stesso hash → skip. Modifica di `comment`/`tag` non genera duplicato.

**Category reconciliation (risposta Q2 + Q3)** — problema del *category drift* tra ciò che si scrive e ciò già scritto, sia nell'import one-time sia negli upload futuri:
- Ogni categoria sorgente risolta via `category_map` (nome sorgente → `category_id` canonico).
- Categoria **non trovata** in mappa → transazione importata comunque + record in `category_pending` (stato `unmapped`).
- UI `/categories`: lista pending, l'utente assegna → crea mapping → ri-risolve le transazioni flaggate (backfill del `category_id`).
- **Conti** (scelta diversa dalle categorie, ADR): conti ignoti importati **as-is** — il nome sorgente diventa il valore `account`, nessuna coda pending, nessun secondo flusso di riconciliazione. L'utente li vede in dashboard e li rinomina/accorpa in post. Semplifica lo stack.
- Storico xls: conto forzato a `principale`; categorie storiche mappate 1:1 dove combaciano, in coda pending dove no.

---

## 3. Piano a fasi con milestone

### Fase 0 — Fondazione, scaffolding, sicurezza, ADR
- Repo locale, struttura cartelle, `docker-compose.yml` scheletro, `.env.example`.
- **O1 — `docs/DECISIONS.md`** come deliverable di prima classe: template ADR + ADR iniziali già decisi (SQLite, FastAPI, Metabase disaccoppiato, Service Account, esposizione locale, backup manuale/startup, transfer esclusi). Ogni fase aggiunge i propri ADR **prima** di scrivere codice.
- **C3 — Enforcement sicurezza secrets** (step obbligatorio):
  - `.gitignore` con pattern: `*service_account*.json`, `credentials/`, `secrets/`, `*.key`, `*.db`, `backups/`.
  - **pre-commit hook content-based** (non su dimensione — un threshold byte bloccherebbe `package.json`/`tsconfig.json` legittimi in Fase 5). Il hook fa **grep del contenuto** dei file staged cercando pattern di secret: `private_key`, `client_email`, `auth_uri`, `-----BEGIN PRIVATE KEY-----` → blocca il commit se trovati. Più preciso di una soglia byte.
  - `docs/SECURITY.md`: come fornire le credenziali all'avvio (mount volume / env), cosa non committare mai, criterio del hook.
- Definizione schema SQLite (WAL) + **Alembic** come migration tool (già nello stack Python, zero dipendenze extra). Ogni fase successiva che modifica lo schema (Fase 1 `category_pending`, Fase 4 `settings`…) produce una `alembic revision` documentata. ADR in DECISIONS.md.
- **CLAUDE.md** come **unica fonte di verità** del progetto: link a DECISIONS.md/SECURITY.md, mappa fasi, comandi one-click, richiamo ai sottoagenti di progetto (sotto).
- **Sottoagenti di progetto** (definiti e mappati in CLAUDE.md, collegati a skill superpower generale): es. `ingestion-agent` (parser/adapter/dedup), `schema-agent` (Alembic/migrazioni), `dashboard-agent` (Metabase/replica), `backup-agent` (Drive SA/restore). Creati incrementalmente quando la fase relativa parte.
- **Milestone**: `docker compose up` avvia backend vuoto + SQLite persistente; CLAUDE.md/DECISIONS.md/SECURITY.md presenti; Alembic inizializzato; pre-commit hook attivo.

### Fase 1 — Ingestion My Finance + storage
- Parser export `.xlsx` My Finance (Spese/Entrate; **Bonifici ignorati**) → schema canonico, con colonna `Conto`.
- Upload web locale + dedup idempotente (hash C2) + `import_batches` audit.
- Category reconciliation queue attiva (N-F5).
- **Milestone**: upload `.xlsx` mensile → transazioni normalizzate con conto; re-upload = zero doppioni; categorie ignote finiscono in pending.

### Fase 2 — Migrazione storico master (una tantum, **solo dal 2026**, con dry-run)
- **R1 — Dry-run obbligatorio** (operazione più critica, storico finanziario):
  1. Import in **DB temporaneo** (non live).
  2. **Report**: N transazioni importate, somma per mese/categoria, righe scartate con motivazione (es. `Totale`/`Differenza`/`Stipendio`-sommari esclusi dalle transazioni).
  3. Confronto manuale col foglio originale.
  4. **Solo dopo validazione** → import definitivo su DB live + archiviazione foglio vecchio.
- Adapter un-pivot wide→long; conto = `principale` per tutto lo storico; categorie non combacianti → pending.
- **Milestone**: report dry-run validato manualmente → storico 2026 importato, quadratura totali confermata, foglio archiviato.

### Fase 3 — Dashboard (Metabase disaccoppiato)
- Container Metabase → **replica read-only** SQLite (mai file live). **R3 — versione pinnata** (`metabase/metabase:vX.YY.Z`, mai `latest`); policy aggiornamento in DECISIONS.md ("aggiorna solo con backup preventivo + lettura changelog").
- Dashboard: trend, per-categoria, entrate/uscite, breakdown %, saldo per conto.
- **Stato attuale (ADR-0041)**: Metabase è opzionale, spenta di default; si accende con `docker compose --profile metabase up -d`. Il comando standard avvia solo il backend. Questa nota non riscrive la storia della fase.
- **Milestone**: dashboard navigabile su webpage con dati reali unificati, zero contesa file col backend.

### Fase 4 — Backup automatico
- **N-F9**: pulsante manuale sempre disponibile; job all'avvio **opzionale** (attivato in settings dall'utente).
- Dump SQLite + export "in chiaro" `.xlsx` → locale + Drive (OAuth utente dal rimedio ADR-0035; in origine Service Account).
- Retention/rotazione + procedura restore documentata e testata.
- **Milestone**: backup manuale e (se attivo) all'avvio producono file su Drive e locale; restore ripristina lo stato.

### Fase 5 — UI custom React (parte ibrida)
- React+Vite su FastAPI: pagine import, dashboard, insight, **gestione category pending**; look moderno.
- **Trigger di avvio** (parte quando almeno una è vera): (a) si vuole integrare il layer AI (Fase 6); (b) serve un'azione **write** nell'UI (import, gestione pending) non supportata da Metabase read-only; (c) si vuole esporre fuori rete locale.
- **Milestone**: UI custom affianca/sostituisce Metabase per il flusso quotidiano.

### Fase F-DEBT — Risoluzione debito tecnico F5

Fase di manutenzione, posizionata dopo F5 e prima di F6. Ha chiuso i 5 debiti tecnici emersi dalla
review finale di F5 (nessuno bloccante per l'uso corrente). Registro storico consolidato in
ADR-0020/0021/0022 (il precedente `docs/TECH-DEBT.md` è stato dismesso dopo la chiusura di tutti
e 5 i debiti). Nessuna milestone di prodotto — solo hardening/pulizia.

- **Task DEBT-01 — Tiebreaker deterministico su `GET /transactions`**
  - Descrizione: `list_transactions` (`backend/app/routers/transactions.py`) ordina solo per
    `Transaction.date.desc()`; aggiungere una chiave secondaria stabile (`Transaction.id.desc()`)
    per garantire paginazione deterministica quando più righe condividono la stessa data.
  - Acceptance criteria: query ordina per `(date desc, id desc)`; test di regressione che inserisce
    ≥3 transazioni con data identica e verifica che l'ordine sia stabile su chiamate ripetute e che
    nessuna riga sia duplicata/saltata attraversando `page`/`page_size`.
  - Effort: **S**.

- **Task DEBT-02 — Favicon servita correttamente in produzione**
  - Descrizione: `frontend/index.html` referenzia `/favicon.svg`, non raggiungibile in produzione
    perché fuori dal mount `/assets` (il catch-all SPA lo intercetta e ritorna `index.html`).
    Estendere il mount statico in `backend/app/main.py` per servire anche gli asset di root
    (`favicon.svg`, eventuali altre icone) prima del catch-all, oppure spostare l'icona dentro
    `frontend/public` con path coerente col build Vite. Rimuovere `frontend/public/icons.svg` se
    resta non referenziato (asset morto) o wireggiarlo se serviva a uno scopo dimenticato.
  - Acceptance criteria: `curl -I http://localhost:8000/favicon.svg` (container di produzione)
    ritorna `200` con `Content-Type: image/svg+xml`, non `text/html`; nessun asset dichiarato in
    `index.html` rimane 404/servito come SPA fallback.
  - Effort: **S**.

- **Task DEBT-03 — Riconciliazione versione React nel piano**
  - Descrizione: solo documentale. Il piano F5 e la narrativa di design citano "React 18", ma lo
    scaffold Vite (Task 5) ha generato `react@^19.2.7` (default npm al momento dell'esecuzione).
    Aggiornare `docs/superpowers/plans/2026-07-15-f5-react-ui.md` (o l'ADR-0019 in
    `docs/DECISIONS.md`, a seconda di dove vive la dicitura) per riflettere la versione reale
    shippata, con nota sul perché (default scaffold, non una scelta esplicita).
  - Acceptance criteria: nessuna menzione residua di "React 18" in riferimento al codice F5
    effettivamente committato; DEBT-03 chiuso dopo l'aggiornamento del piano citato.
  - Effort: **S**.

- **Task DEBT-04 — Fix proxy Vite dev su `/import`**
  - Descrizione: `frontend/vite.config.ts`'s `server.proxy` fa match per prefisso su `/import`,
    intercettando anche la navigazione diretta/reload della SPA su quella route (non solo le
    chiamate API `POST /import/*`). Restringere il pattern di proxy a path più specifici (es. solo
    `^/import/(my-finance|historical/.*)$` invece del prefisso nudo `/import`) così che un reload
    su `/import` (la pagina) non collida col backend. Verificare che tutti gli altri path proxati
    (`/transactions`, `/accounts`, `/insights`, `/categories`, `/backup`, `/health`) non abbiano lo
    stesso problema di collisione con route SPA — al momento nessuno di questi ha un nome di pagina
    identico (`/conti`, `/backup` sì potenzialmente collide con `/backup` — verificare esplicitamente
    anche questo durante il task).
  - Acceptance criteria: `npm run dev` + reload diretto del browser su `http://localhost:5173/import`
    e su `http://localhost:5173/backup` servono la SPA (non un JSON di errore dal backend); tutte le
    chiamate API esistenti verso quei prefissi continuano a funzionare (regressione manuale sulle
    pagine Import/Backup).
  - Effort: **M** (richiede verificare ogni path proxato per lo stesso pattern di collisione, non
    solo `/import`).

- **Task DEBT-05 — Pulizia worktree stale `f4-backup`**
  - Descrizione: `.git/worktrees/f4-backup` genera un warning innocuo `Permission denied` ad ogni
    commit (probabile lock OneDrive). Investigare la causa (processo/handle che tiene il lock),
    tentare `git worktree prune`; se il prune fallisce per lo stesso lock, documentare il workaround
    (es. chiudere OneDrive temporaneamente, o `rm -rf` manuale della directory se `prune` non basta).
  - Acceptance criteria: `git commit` non produce più il warning `failed to delete
    '.git/worktrees/f4-backup'`; `git worktree list` non mostra riferimenti residui.
  - Effort: **S**.

**Milestone F-DEBT**: tutti e 5 i task chiusi (evidenze nella sezione "Stato avanzamento" sotto e in
ADR-0020/0021/0022), nessuna regressione sulle funzionalità F1-F5 esistenti.

### Fase 6 — Plugin AI: query NL sui propri dati (N-F11)

Spec: `docs/superpowers/specs/2026-07-18-f6-ai-nl-query-design.md` (rev. 2, allineata al codice).
Piano: `docs/superpowers/plans/2026-07-18-f6-ai-nl-query.md`. Decisioni: **ADR-0023**.
Sottoagente: `ai-agent`. Esecuzione in Subagent-Driven Development, come F5.

Scope: query in linguaggio naturale in **sola lettura** su aggregati e transazioni grezze filtrabili.
Adapter provider-agnostico con unico adapter concreto Gemini (SDK `google-genai`, Interactions API,
function calling a loop manuale). Stateless: nessuna memoria conversazione, **nessuna Alembic
revision**. La categorizzazione AI delle pending resta fuori scope (sottosistema write, spec propria).

- **M6.1 — Service layer insights con filtri**: le 4 funzioni di aggregazione escono da
  `routers/insights.py` verso `services/insights.py` con filtri opzionali (`date_from`, `date_to`,
  `account`, `type`); `GET /insights` diventa wrapper e senza parametri resta identico a oggi (i 5
  test esistenti passano invariati). Prerequisito del layer AI, ma utile di per sé.
- **M6.2 — Tool registry read-only**: `list_transactions`, `get_insights`, `get_accounts`,
  `get_categories`, wrapper sulle query esistenti, zero SQL duplicato. Nessun tool di scrittura
  raggiungibile dal modello (ADR-0023 p.4). Guardrail: cap righe con troncamento dichiarato, cap
  iterazioni loop, timeout HTTP.
- **M6.3 — Adapter Gemini + endpoint**: `AIProvider` astratto, adapter concreto, `POST /ai/query`
  montato **prima** del catch-all SPA. Provider non configurato → 4xx esplicito, app invariata.
- **M6.4 — Settima pagina React "Assistente AI"** su `/assistente-ai`, con la **traccia dei tool
  chiamati** sempre visibile accanto alla risposta (i numeri restano ricontrollabili).
- **Milestone F6**: domanda in linguaggio naturale sui propri dati con la propria chiave, risposta
  **verificata numericamente** contro i totali noti del dataset (F2: <conteggio> transazioni, uscite
  <importo>, entrate <importo>), tool di scrittura irraggiungibili dal modello, suite pytest verde.

### Fase 7 — Portabilità Raspberry Pi
- Build multi-arch (`arm64`), test risorse (valutare peso Metabase → eventuale switch a sola UI React). (Tuning scheduler: descoped in fase di design F7 — YAGNI, spec 2026-07-20; `BACKUP_ON_STARTUP` opzionale già esistente basta.)
- **Milestone**: stesso `docker compose up` gira su Raspberry.

> **Nota (2026-07-21)**: F7 è **parcheggiata in attesa dell'hardware**, non abbandonata. Resta ◐ e
> **non è bloccante per F8+**: le fasi successive procedono su desktop. Quando il Pi 4 4GB sarà
> disponibile, la fase riprende dal runbook `docs/RASPBERRY-PI.md`, che è già pronto. Vedi anche
> "Punti aperti dipendenti dall'hardware Pi" più sotto (P1-P4) e il gate M12.0 di F12, che esiste
> proprio per non far arrivare sul Pi una migrazione che lì fallirebbe.

### Fasi F8-F14 — Roadmap in 3 blocchi (pianificate 2026-07-21)

Spec: `docs/superpowers/specs/2026-07-21-f8-f14-roadmap-design.md`.
Decisioni: **ADR-0026 → ADR-0032**. Ogni blocco produrrà la propria spec di dettaglio e il proprio
piano implementativo quando parte, come F5/F6/F7.

| Blocco | Branch | Fasi | Alembic | Agenti |
|---|---|---|---|---|
| **A — Fondamenta UI** | `f8-f9-theme-settings` | F8 dark mode, F9 settings | tabella `settings` | react-ui-agent, schema-agent |
| **B — Superficie transazioni** | `f11-f12-f13-transactions` | F11 inserimento, F12 filtri, F13 dashboard | FTS5 | react-ui-agent, schema-agent, dashboard-agent |
| **C — Integrazioni** | `f10-f14-drive-chat` | F10 GDrive test, F14 chat AI | tabelle chat | backup-agent, ai-agent, schema-agent, react-ui-agent |

Ordine vincolante: **A prima di B** (F12/F13 consumano i token colore di F8 e la pagina di F9). C è
indipendente **funzionalmente**, ma **non** nella catena Alembic: numero e `down_revision` si
fissano **al merge**, non alla scrittura — chi mergia per secondo rebasa sulla head reale.
`alembic heads` deve sempre restituire **una sola** riga (ADR-0029, sezione 8 della spec).

#### Blocco A

**F8 — Dark mode globale** (ADR-0026)
- **M8.1** Token semantici in `frontend/src/index.css` (`:root` + `.dark`, HSL triplo) e
  `darkMode: 'class'` in `tailwind.config.js`, con `theme.extend.colors` che li mappa a utility.
- **M8.2** ThemeProvider (`light|dark|system`) + **script inline anti-FOUC** in `index.html`, che
  applica la classe prima del bundle.
- **M8.3** Conversione delle 31 classi colore hardcoded su 11 file; `button.tsx` e `alert-dialog.tsx`
  per primi.
- **M8.4** `frontend/src/lib/chart-config.ts` condiviso; spariscono i **6** esadecimali di
  `Dashboard.tsx` (rettifica ADR-0026: due sulla stessa riga). *Rettifiche spec di dettaglio*:
  colori chart come **stringhe** `hsl(var(--chart-N))` (non `getComputedStyle`);
  `ChartContainer`/`ChartTooltip` **non** si portano — basta `contentStyle` nel config.
- **Milestone F8**: 7 pagine navigate in dark e light senza un elemento illeggibile, grafici
  leggibili su nero, nessun flash bianco al reload, toggle persistente.

**F9 — Pagina Settings centralizzata** (ADR-0027)
- **M9.1** Tabella `settings` key/value (`key` PK, `value`, `updated_at`).
- **M9.2** `GET /settings` (whitelist + `secrets_status` con solo `{configured: bool}`),
  `PUT /settings` (solo whitelist). Precedenza **DB > env > default**.
- **M9.3** Whitelist iniziale con il momento di applicazione dichiarato per chiave.
- **M9.4** Blacklist permanente: chiavi AI/Drive mai leggibili né scrivibili, con test automatico.
- **M9.5** Ottava route: pagina **`/impostazioni`**, endpoint `/settings` (rettifica ADR-0027 via
  ADR-0033 — path esatto condiviso = bug hard-refresh, già colpito `/backup` in produzione); ogni
  secret come badge "configurato / non configurato". Nel Blocco A rientra anche la rinomina della
  pagina Backup a `/backup-restore` (ADR-0033, nessun redirect).
- **Milestone F9**: il tema salvato sul DB sopravvive al cambio di browser; nessun valore di secret
  è ottenibile da alcun endpoint; test di blacklist verde.

#### Blocco B

**F11 — Inserimento manuale transazione** (ADR-0028)
- **M11.1** `POST /transactions` (introdotto da F11): `source='manual'`, `import_batch_id=NULL`,
  `category_raw` derivato. Nessuna revision.
- **M11.2** Dedup: 409 con la transazione gemella; forzatura con `allow_duplicate: true` →
  `hash_dedup = <hash>#<n>`. L'importer confronta **sempre** l'hash base. Calcolo di `n` e insert
  nella **stessa transazione serializzata** (`BEGIN IMMEDIATE`) + retry singolo su `IntegrityError`.
- **M11.3** Validazione doppia; **lookup esplicita del `category_id` → 404 prima** di derivare
  `category_raw` (altrimenti NOT NULL violato → 500 opaco).
- **M11.4** Form React in `/transazioni` con invalidazione delle query.
- **Milestone F11**: la transazione manuale compare in lista/dashboard/Metabase; doppio invio → 409;
  forzatura → due righe; re-import della stessa riga → nessun duplicato aggiuntivo.

**F12 — Filtri avanzati e ricerca full-text** (ADR-0029)
- **M12.0** **Gate arm64 bloccante**: `docker buildx --platform linux/arm64` + nel container
  emulato `PRAGMA compile_options` (`ENABLE_FTS5`) e una `CREATE VIRTUAL TABLE ... USING fts5` di
  prova (mai `SELECT fts5_version()`: non esiste). Se fallisce, il blocco non si mergia.
- **M12.1** Tabella virtuale `transactions_fts` + 3 trigger + popolamento; check FTS5 fail-fast
  all'avvio + rebuild dell'indice a ogni avvio (`lifespan`); **rebuild dopo `POST /backup/restore`**.
- **M12.2** Filtri `date_from/date_to/category_id/account/amount_min/amount_max/type/q`;
  `year_month` mantenuto per compatibilità.
- **M12.3** `group_by=category|month|account` con subtotali, paginazione invariata (ADR-0020).
- **M12.4** Filtri in `useSearchParams` → permalink; alimentano la `queryKey` di TanStack Query.
- **Milestone F12**: ricerca per parola nel commento; filtri riflessi nell'URL e ripristinati al
  reload; il restore di un backup non rompe la ricerca.

**F13 — Dashboard avanzate** (ADR-0030)
- **M13.1** Estensione di `services/insights.py` (**lo stesso modulo di F6**, mai un secondo):
  firme backward-compatible, i 5 test F5 passano **invariati**, e il tool AI `get_insights` rientra
  nel criterio di merge.
- **M13.2** Sei pannelli su `chartConfig` condiviso: saldo cumulato · cash flow mensile · spese per
  categoria (donut) · trend risparmio · confronto mese su mese · 4 KPI card. Metabase **invariata**.
- Vincolo di nomenclatura: la parola "patrimonio" è vietata in UI, tooltip, titoli e campi API — il
  dato è un **saldo cumulato**.
- **Milestone F13**: ogni numero quadra con i totali noti del dataset F2; tutti i pannelli leggibili
  in dark.

#### Blocco C

**F10 — Backup GDrive e test di connettività** (ADR-0031)
- **M10.1** `POST /backup/gdrive-test`: probe reale write → read → delete (con scope `drive.file`
  una `list` non prova la scrittura). Credenziali lette solo da `config.py`.
- **M10.2** Esiti diagnostici distinti; messaggio Google **sanitizzato** (campi strutturati di
  `HttpError` + redazione letterale dei valori noti).
- **M10.3** Pulsante "Test connessione GDrive" nella pagina Backup; il folder id non è mai mostrato.
- **M10.4** Cleanup **best-effort**: nome `portfolio_gdrive_probe_<timestamp>.probe`, prefisso
  distinto da quello dei backup, rimozione orfani a inizio di ogni esecuzione.
- **Milestone F10**: SA valida → verde e nessun residuo; cartella non condivisa → messaggio che
  nomina la causa.

**F14 — Storicità chat AI e memoria** (ADR-0032)
- **M14.1** `chat_sessions` + `chat_messages`; `tools_json` = TEXT con **lo stesso shape** già
  restituito da `POST /ai/query`.
- **M14.2** `AIProvider.answer(question, session, history=None)` — breaking change: **prima** si
  aggiorna il fake provider e si scrive il test (che deve fallire), **poi** si cambia la firma. Il
  troncamento vive **nell'adapter**, non nel router.
- **M14.3** `session_id` opzionale su `POST /ai/query`; `GET /ai/sessions`, `GET /ai/sessions/{id}`;
  `DELETE /ai/sessions/{id}` senza conferma, `DELETE /ai/sessions` con `confirm: true`.
- **M14.4** UI: elenco sessioni, ripresa conversazione, "Azzera storico" a 2 step; traccia tool
  sempre visibile.
- **M14.5** Modello **sempre read-only**: la persistenza è scritta dal router, mai da un tool.
- **Milestone F14**: follow-up ("e il mese prima?") risposto correttamente; conversazione ripresa
  dopo riavvio container; azzeramento completo; conteggio transazioni invariato.

**Metodo per fase**: ricerca best practice → carica skill/agenti adatti → scrivi ADR → implementa → traccia evidenze/scelte in `docs/DECISIONS.md`.

---

## 4. Evoluzione futura

Voci **non** coperte da F8-F14 (per quelle vedi la roadmap sopra). Ognuna richiede spec e ADR propri
quando partirà.

- **Patrimonio netto reale**: modello asset/passività con snapshot periodici (immobili,
  investimenti, mutui). Oggi il DB ha solo transazioni, quindi F13 mostra un **saldo cumulato** e la
  parola "patrimonio" è vietata in UI (ADR-0030). Questo è il sottosistema che la sbloccherebbe.
- **Tool AI `search_transactions`**: con l'indice FTS5 introdotto da F12 (ADR-0029) un quinto tool
  read-only di ricerca testuale diventa banale da aggiungere. Fuori scope in F14 per contenere
  l'egress verso il provider (ADR-0032 p.7).
- **Categorizzazione assistita AI delle transazioni pending**: è un sottosistema **write**, quindi
  fuori dal perimetro read-only di ADR-0023/0032. Spec e ADR propri, con un meccanismo di conferma
  umana prima di qualunque scrittura.
- Esposizione fuori rete locale → reverse proxy + auth (oggi rimandato, ADR-0009 invariato).
- Automazione ingestion (watcher cartella Drive → import senza upload manuale).
- Multi-valuta piena (colonne My Finance già la supportano).
- Budget/forecast: soglie per categoria + alert scostamento.
- Export aggiuntivi (Parquet) per analisi avanzate.
- Migrazione a Tailwind v4 (`@theme inline`, OKLCH) e inizializzazione della CLI shadcn: scartata in
  F8 come cambio di build system nel mezzo di 7 feature (ADR-0026 p.3), rivedibile con ADR proprio.

---

## 5. Domande — RISOLTE

1. **Storico da che anno** → solo **2026** (dry-run e import).
2. **Categorie non combacianti** → sempre mappate via `category_map`; drift gestito con **reconciliation queue** (`category_pending` + UI assegnazione + backfill). Vale per import one-time e upload futuri.
3. **Conto** → colonna `Conto` mantenuta dall'app; storico xls → tutto a `principale`; nuovi conti ignoti importati **as-is** (no pending, rinomina in dashboard) — scelta più semplice delle categorie, registrata come ADR.
4. **Bonifici/Transfer** → **esclusi**. `type` a 2 valori.
5. **Backup trigger** → manuale (pulsante) sempre; automatico solo all'avvio se attivato dall'utente. Piano corretto (Fase 4).
6. **Esposizione** → locale per ora; auth/reverse proxy rimandati. ADR aperto.
7. **Cadenza** → manuale per ora; automazione da Drive rimandata. ADR aperto.

---

## Governance & continuità (deliverable trasversali)

Artefatti da creare e **mantenere sempre allineati** (regola: chiudere ogni sessione aggiornandoli):

- **`CLAUDE.md`** — **unica fonte di verità**. Contiene: descrizione progetto, stack, comandi one-click, mappa fasi con stato, link a DECISIONS.md/SECURITY.md, elenco sottoagenti di progetto e quando usarli, puntatore a questo piano.
- **`docs/DECISIONS.md`** — ADR di ogni scelta (SQLite, WAL, FastAPI, Alembic, Metabase pinnato/disaccoppiato, replica atomica, conti as-is, transfer esclusi, esposizione locale, backup manuale/startup).
- **`docs/SECURITY.md`** — gestione secrets e credenziali.
- **Sottoagenti di progetto** — richiamati in CLAUDE.md, collegati a skill superpower generale; uno per dominio (ingestion, schema/migrazioni, dashboard, backup, frontend React).

### Stato avanzamento (sezione viva — aggiornare a ogni fine sessione)

| Fase | Stato | Note / evidenze |
|------|-------|-----------------|
| F0 Fondazione/sicurezza/ADR | ☑ fatto (2026-07-12) | Scaffolding completo; compose valido; pre-commit hook blocca secret e lascia passare file legittimi; Alembic rev 0001 applicata (5 tabelle base); sintassi backend OK. 12 ADR scritti. 4 sottoagenti creati. |
| F1 Ingestion My Finance | ☑ fatto (2026-07-13) | Migrazione 0002 (`category_raw` + `category_pending`, schema-agent). Parser Spese/Entrate per nome colonna (Bonifici ignorato), dedup hash batch, category/account reconciliation, `POST /import/my-finance`, `GET/POST /categories(/pending)`, replica atomica best-effort (ADR-0004). ADR-0013 scritto. Verificato E2E con export reale (`ru.innim.my_finance`): 1° upload <conteggio> importate (<conteggio> spese + <conteggio> entrate) / 0 duplicati / <conteggio> categorie pending; 2° upload stesso file → 0 importate / <conteggio> duplicati (idempotenza); resolve di una categoria pending → backfill di <conteggio> transazioni. Verifica indipendente (fuori dal sottoagente) con TestClient: numeri combacianti. |
| F2 Migrazione storico (dry-run) | ☑ fatto (2026-07-14) | Adapter un-pivot (`master_sheet_parser.py`, ADR-0015) + `POST /import/historical/dry-run` (DB effimero) + `POST /import/historical/commit` (DB live). Dry-run verificato su file reale: would_import=<conteggio> (<conteggio> spese + <conteggio> entrate), <conteggio> scartate (<conteggio> vuote, <conteggio> Totale%, <conteggio> marcatori mese), <conteggio> categorie pending, quadratura mensile diff=0.0 su tutti i 12 mesi. **Validato manualmente dall'utente contro il foglio originale (R1) → commit reale eseguito**: `import_batch_id=1`, <conteggio> transazioni su `data/portfolio.db`. Verifica indipendente via SQL diretto: `PRAGMA integrity_check`=ok, <conteggio> transazioni (<conteggio> expense/<importo> + <conteggio> income/<importo>), somme mensili identiche al dry-run, <conteggio> hash_dedup distinti (0 collisioni), conto unico `<conto>`, replica atomica creata (`replica/portfolio_replica.db`, ADR-0004). Archiviazione del foglio Google originale: passo manuale dell'utente (in corso, fuori dallo scope del codice). |
| F3 Dashboard Metabase | ☑ fatto (2026-07-14) | Docker Desktop verificato attivo; immagine `metabase/metabase:v0.62.4` verificata con `curl` incluso (nessun fix healthcheck necessario). Stack avviato (`docker compose up -d`), entrambi i servizi `healthy`. Bug scoperto e risolto durante il setup: connessione SQLite alla replica falliva (`SQLITE_CANTOPEN`) perché il DB live è in WAL e apre file ausiliari `-wal`/`-shm` anche in lettura, impossibile su mount realmente read-only — fix in `app/db.py` (`refresh_read_only_replica()`: checkpoint + copia + `PRAGMA journal_mode=DELETE` sulla copia), **ADR-0017**. Datasource SQLite configurata in Metabase via API (API key gruppo Administrators, non committata, in `.env` gitignored) puntata a `/replica/portfolio_replica.db` (mount `:ro`); sync completo, tutte le tabelle rilevate. Dashboard "Personal Portfolio - Overview" con 4 card native SQL: entrate/uscite per mese, spesa per categoria (`category_raw`), trend saldo cumulato mensile, saldo per conto. Verifica dati: uscite totali card = <importo>, entrate totali = <importo>, saldo cumulato finale = <importo> — combaciano esattamente coi totali del commit F2. Verificato "import in corso non blocca query": write-lock `BEGIN IMMEDIATE` tenuto sul DB live per 8s, query Metabase sulla replica risposta in 0.2s con dati corretti; integrità DB live confermata post-test (<conteggio> transazioni invariate). |
| F4 Backup automatico | ☑ fatto (2026-07-14) | Sviluppato con subagent-driven-development (4 task TDD, backup-agent): `backend/app/backup.py` (dump SQLite via `sqlite3.Connection.backup()` online API — non `shutil.copy2`, evita il workaround di ADR-0017; export `.xlsx` flat leggibile; retention locale; restore), `backend/app/drive.py` (upload/retention Google Drive, Service Account **opzionale** — degradazione graceful se `/secrets/service_account.json` assente, timeout 30s sul client), `backend/app/routers/backup.py` (`POST /backup`, `GET /backup`, `POST /backup/restore` con `confirm: true` obbligatorio), job `BACKUP_ON_STARTUP` su thread non-bloccante in `main.py`. ADR-0018. Prima suite pytest committata nel repo (17 test, tutti su comportamento reale — nessun mock salvo il fake Drive service per `apply_drive_retention`). 3 review-loop durante l'implementazione: (1) Task 3 review → fix `get_drive_service()` dentro il blocco `try` di `run_backup()` (SA malformata non doveva sfuggire al best-effort); (2) Task 4 review → **path traversal** in `POST /backup/restore` (filename tipo `portfolio_backup_../../../etc/x.db` aggirava il check `startswith`/`endswith`) risolto con `os.path.basename()` + containment check, test di regressione aggiunto; (3) review finale whole-branch (opus) → timeout Drive client (`AuthorizedHttp`, 30s) e job d'avvio spostato su `threading.Thread` daemon (non bloccava più il boot come richiesto da ADR-0018 punto 6). Verifica E2E reale (container Docker isolato `f4-verify`, non il `pp-backend` di produzione già attivo): transazione sintetica → `POST /backup` → `row_count=1`, `drive_uploaded=false` con `drive_error` esplicativo (nessuna SA montata, degradazione graceful confermata) → file `.db`+`.xlsx` reali su `/backups` → DB live svuotato → restore senza `confirm` → 400 → restore con filename path-traversal → 400 → restore reale con `confirm:true` → 200, dati ripristinati esatti (`12.34 EUR`, `TestVerificaF4`), replica Metabase rigenerata, `/health` ok post-restore. Debito noto non bloccante (single-dev locale, documentato non implementato): nessun pre-restore snapshot di sicurezza, nessun `PRAGMA integrity_check` sul backup prima di restore, collisione timestamp se due backup nello stesso secondo, `.xlsx` orfano (senza `.db` associato) non ripulito dalla retention. |
| F5 UI React | ☑ fatto (2026-07-16) | Sviluppato con subagent-driven-development (10 task, react-ui-agent), branch `f5-ui-react`, **mergiato su master 2026-07-16 (PR#1, merge commit 7fdeb00)**. Backend (Task 1-4): router `GET/PUT/DELETE /transactions` (PATCH limitato a comment/tag/category_id, mai hash_dedup), `GET/PATCH /accounts`, `GET /insights` (trend mensile, breakdown categoria, saldo cumulato, saldo per conto), montati in main.py. Frontend (Task 5-9): scaffold Vite+React+TS+TanStack Query+React Router+Tailwind v3+Recharts (Tailwind pinnato a v3.4.19, baseUrl omesso da tsconfig.app.json per incompatibilità TS 6/TS5101 — deviazioni verificate e confermate corrette in review), 6 pagine (Dashboard, Transazioni, Import, Categorie pending, Conti, Backup) con read+write reale su FastAPI, conferma esplicita a 2 step per le operazioni distruttive (delete transazione, restore backup — verificato che nessun code path bypassa il click di conferma). Ogni task review-clean (0 Critical, Important residui solo su hardening non bloccante, es. tipizzazione PUT body). Integrazione Docker (Task 10): `backend/Dockerfile` riscritto multi-stage (stage `frontend-build` con `npm ci && npm run build`, stage runtime Python copia `frontend_dist`), `docker-compose.yml` build context esteso a root, `backend/app/main.py` serve la SPA su `/` con fallback client-side routing per path non-API, `.dockerignore` aggiunto. Verifica E2E reale eseguita in questa sessione (non solo build): `docker compose build backend && docker compose up -d` → `pp-backend`+`pp-metabase` healthy; suite pytest completa 35/35 passing; verifica browser live su `http://localhost:8000` (container di produzione, non dev server): tutte le 6 pagine navigate via sidebar con dati reali (<conteggio> transazioni da F2), **hard refresh diretto su `/transazioni` conferma il fallback SPA (nessun 404)**, `/docs` Swagger UI raggiungibile, Metabase su `:3000` raggiungibile e invariata (pagina di login normale, ADR-0004/ADR-0019 rispettati), zero errori console in tutti i test. Review finale whole-branch (opus) ha trovato 2 Important (gate dry-run storico bypassabile cambiando file; mutation silenziose senza feedback errore) — entrambi fixati (commit 7e9cd67) e ri-verificati (re-review + test live) prima del merge. Bug dev-only scoperto (non blocca produzione, tracciato come DEBT-04): il proxy Vite dev fa match per prefisso su `/import`, quindi una navigazione diretta/reload su `http://localhost:5173/import` (non un click sidebar) ritorna 404 dal backend invece della SPA — non riproducibile in produzione perché FastAPI fa match per path esatto. Stato dettagliato, ledger task-per-task ed evidenze complete: `.superpowers/sdd/progress.md`. |
| F-DEBT Risoluzione debito tecnico F5 | ☑ fatto (2026-07-16) | Tutti e 5 i task chiusi, registro storico consolidato in ADR-0020/0021/0022 (`docs/TECH-DEBT.md` dismesso dopo chiusura). DEBT-05 (worktree stale): `rm -rf .git/worktrees/f4-backup` + prune, nessun warning residuo. DEBT-03 (versione React): piano riconciliato (react@^19.2.7 vs "React 18" citato). DEBT-01 (tiebreaker pagination): `Transaction.id.desc()` aggiunto dopo `date.desc()` in `list_transactions`, test di regressione (5 righe stessa data, 3 pagine, zero duplicati/omissioni), suite 36/36. DEBT-02 (favicon prod): route esplicita `/favicon.svg` in `main.py` prima del catch-all SPA, `icons.svg` morto rimosso; verificato live post-rebuild (`/favicon.svg` → 200 image/svg+xml, `/transazioni` fallback invariato). DEBT-04 (proxy Vite dev): verificati tutti i path proxati per collisione bare-path vs pagina SPA (solo `/import`/`/backup` colpiti) — `/import` ristretto a sotto-path reali, `/backup` risolto con `bypass` su `Accept` header (text/html→SPA, application/json→proxy); verificato live reload diretto su entrambi + chiamata reale "Backup ora" attraverso il bypass. ADR-0020/0021/0022. Nessuna modifica di schema in tutta la fase. |
| F6 Plugin AI | ☑ fatto (2026-07-20) | Implementata in Subagent-Driven Development (ai-agent + react-ui-agent), branch `f6-ai-nl-query`, 9 commit (base 361d9fc). Backend: `services/insights.py` (4 aggregazioni con filtri opzionali, `GET /insights` senza param identico a prima — i 5 test F5 intatti); `app/ai/tools.py` (registry read-only: `list_transactions`/`get_insights`/`get_accounts`/`get_categories`, MAX_TOOL_ROWS=200 con troncamento dichiarato, guardrail write triple-tested: nomi, scan sorgente, before/after row-count); `app/ai/provider.py` + `providers/gemini.py` (Interactions API `google-genai==2.12.1`, loop manuale MAX_ITERATIONS=5, timeout 30s per-call, system prompt: solo tool, get_insights preferito, lingua della domanda, comment/tag = dati non istruzioni); `POST /ai/query` montato prima del catch-all SPA (400 esplicito se non configurato / 502 su errore provider, mai 500), version/phase → 6. Frontend: 7ª pagina `/assistente-ai` con traccia tool sempre visibile e banner truncated; proxy `/ai` senza collisioni. Config: `AI_PROVIDER`/`AI_API_KEY` + nuova `AI_MODEL` (default `gemini-3.1-flash-lite` GA). Nessuna Alembic revision. Suite: **100 test verdi** (36→100), verificati anche dentro il container di produzione. 4 fix da review (tutti chiusi e ri-verificati): filtro category dual-domain canonico+raw (f81a3a2), guard AIProviderError su shape drift SDK (d6ae6dc), test route-order indipendente da frontend_dist (ef617b4), coercizione argomenti malformati in-band + hardening prompt (bcb08d5, unico Important della review finale whole-branch opus — verdetto "Ready to merge"). **E2E reale verificato** (container produzione, chiave utente): "quante transazioni?"→<conteggio> esatto (troncamento 200/<conteggio> dichiarato e segnalato dal modello), "quanto speso?"→<importo> esatto via get_insights, "entrate totali?"→<importo> esatto con breakdown che quadra; conteggio transazioni invariato post-sessione (guardrail read-only), Metabase invariata, zero errori console. Incidente sicurezza gestito: prima chiave utente rifiutata da Google come "leaked" — verificato che il repo è pulito (.env mai committato, nessuna stringa AIza nella storia git), chiave revocata e sostituita dall'utente. Debito accettato dalla review finale (non bloccante): no response_model Pydantic su /ai/query, polish frontend minori, copertura filtri asimmetrica — dettagli nel ledger `.superpowers/sdd/progress.md`. |
| F7 Raspberry arm64 | ◐ in corso (preparazione completata 2026-07-20, attesa hardware) | Target confermato dall'utente: **Pi 4 4GB**, hardware non ancora disponibile → verifica su hardware reale rimandata (la fase si chiude ☑ solo con la checklist runbook eseguita sul Pi). Preparazione fatta e verificata da desktop (branch `f7-raspberry-arm64`, SDD): **Gate portabilità arm64 PASS** — wheel check fail-fast `pip download --only-binary=:all: --platform manylinux2014_aarch64` su requirements: 58/58 wheel aarch64 (pandas/numpy/cryptography/pydantic-core/greenlet incluse), zero sdist; `docker buildx --platform linux/arm64 --load` → immagine Architecture=arm64; smoke QEMU: alembic+uvicorn partono, `/health` 200 (incidente non-bug: MSYS path mangling di Git Bash su `-e DB_PATH`, risolto con `MSYS_NO_PATHCONV=1`); manifest `metabase/metabase:v0.62.4` include linux/arm64 (ri-conferma ADR-0016). **Compose tuning universale** (9767b75): healthcheck backend 30s/10s/5/90s, metabase 30s/15s/10/900s, `JAVA_OPTS=-Xmx1g`, `mem_limit: 2g`, log rotation json-file 10m/3 su entrambi i servizi, version/phase → 7; verificato live su desktop (compose config valido, suite 100/100, `docker compose up -d --build` → entrambi healthy, `/health` phase "7", Metabase :3000 ok). **Runbook `docs/RASPBERRY-PI.md`** (c7fccee): setup Pi da zero, comando standard unico `docker compose up -d --build`, checklist in 2 parti (validazione full-stack = milestone; misura Metabase ADR-0025 con soglie ≤10min avvio / ≤1.5GB RAM steady / warm <10s / no OOM 24h), Modello A (skip = raccomandazione `stop metabase`, mai topologia alternativa), troubleshooting, nota egress. ADR-0024/0025. Nessuna Alembic revision, nessuna logica di business toccata (solo metadata version/phase). |

| F8 Dark mode globale — **Blocco A** | ☑ fatto (2026-07-23) | ADR-0026 + rettifiche. Eseguito in subagent-driven-development (react-ui-agent), review dopo ogni task, 0 Critical/Important residui. **T8**: 22 token semantici (non 21 — correzione di conteggio, la lista concreta della spec ne ha sempre avute 22) in `:root`/`.dark` (`frontend/src/index.css`), HSL triplo, `darkMode:'class'` + `theme.extend.colors` con `<alpha-value>` (`tailwind.config.js`); baseline palette shadcn "slate" + chart palette standard shadcn + `success`/`warning` custom coerenti con gli usi ambra/verde preesistenti — valori concreti in ADR-0026 addendum. **T9**: `theme-provider.tsx` (`light\|dark\|system`, chiave localStorage `personal-portfolio:theme`), persistenza doppia DB (`GET/PUT /settings`, chiave `theme`) fonte di verità + localStorage cache anti-FOUC; degradazione verificata (backend irraggiungibile non blocca mai il render, solo `console.warn`) sia empiricamente sia leggendo `api.ts` in review. Script anti-FOUC in `index.html`, `<title>Personal Portfolio</title>`. **T10**: `chart-config.ts` (`chartColors`/`chartGrid`/`chartAxis`/`chartTooltip`, stringhe `hsl(var(--chart-N))`, mai `getComputedStyle`); 6 esadecimali di `Dashboard.tsx` mappati; verificato **a schermo dal controller** che i colori cambiano davvero al toggle tema (non solo al mount). **T11**: `button.tsx`/`alert-dialog.tsx`/`App.tsx`/`Sidebar.tsx` convertiti; `bg-black/50` dell'overlay preservato come unica eccezione dichiarata. **T12**: 7 pagine convertite per esaurimento — grep finale su tutto `frontend/src` dà **una sola riga residua** (l'eccezione dell'overlay), verificato indipendentemente da reviewer e controller. **CHECKPOINT UMANO 3**: automatico (console pulita, inversione colori corretta) + giudizio utente 2026-07-22 — *"la palette va bene, ma dovrà essere ritestata quando sarà davvero implementato l'intero stile nero (compreso lo sfondo)"*: approvazione provvisoria, la ri-validazione finale rientra nei criteri di accettazione manuali di fine piano (8 pagine × 2 temi, incluso `/impostazioni` reale post-T13). **Difetto scoperto fuori piano e chiuso** (commit `0f965b9`): il proxy Vite dev (`vite.config.ts`) fa match per prefisso — la chiave `/backup` intercettava anche `/backup-restore` (route SPA rinominata in T6a), stessa classe di difetto ADR-0033 riemersa nel solo proxy di sviluppo; fix con `bypass` scoperto sulla sola route SPA, verificato via curl diretto (non riproducibile in produzione). **T13** (pagina `/impostazioni` reale, commit `b1f9487`, react-ui-agent): sostituito il placeholder di T6a con le 6 sezioni whitelist (Aspetto/Dashboard esterne/Parametri ETL/Backup/AI) + Secret; `theme` scritto solo via `useTheme()` (nessuna PUT /settings duplicata per quella chiave), ogni campo mostra `applies_when`+`source` da `GET /settings`, i 3 secret sono solo badge configurato/non-configurato + nome variabile `.env`, mai un valore o un input — verificato dal reviewer riga per riga sul diff, 0 Critical/Important. **T14** (chiusura): `version="0.1.0-phase9"` + `/health` `phase: "9"` in `backend/app/main.py`, `alembic heads` = 1 riga (`0003`), suite 144 test verdi confermata post-bump. **Mergiato su `master`** (merge commit `bcbdb18`, 2026-07-23). **Audit visivo post-merge** (branch `f8-f9-post-merge-audit`, commit `2b290ef`): grep colori hardcoded ripetuto su tutto `frontend/src` — pulito (stesso unico residuo noto, l'overlay); 8 pagine (le 7 esistenti + `/impostazioni`) navigate in light e dark via browser reale, zero errori console; contrasto WCAG dei token calcolato analiticamente su ogni coppia foreground/background — **1 difetto reale trovato**: `--warning-foreground` non aveva mai avuto una variante `.dark` (era rimasto il valore scuro di `:root`), contrasto 1.22:1 nell'unico punto d'uso (`AiAssistant.tsx:61`, banner di troncamento cronologia AI) — praticamente invisibile. Fix: `38 92% 85%` in `.dark`, verificato via calcolo WCAG (14.14:1) e via browser reale sul container rigenerato (`getComputedStyle` sull'elemento con le classi esatte). Suite **148 test verdi** post-fix, `alembic heads` invariato. **Fix successivo** (branch
`fix-input-dark-contrast`, commit `37f93ac`): utente segnala con screenshot reale su
`/impostazioni` input illeggibili in dark (sfondo bianco fisso, mai legato al tema, su 7 siti
`<input>` del frontend — `Settings.tsx`, `Accounts.tsx`, `Transactions.tsx` x2,
`CategoriesPending.tsx`). Root cause: nessun input dichiarava `bg-*`/`text-*`, ereditavano lo
sfondo default del browser per i controlli form. Fix architetturale in un solo punto
(`index.css @layer base`, dopo `body{}`): `input:not([type='checkbox']):not([type='radio']):not([type='file']),
textarea, select { @apply bg-background text-foreground; }` — invece di patchare i 7 siti uno
per uno (pattern già sfuggito due volte separate). Verificato via browser reale sul container
rigenerato: dark `bg=rgb(2,8,23)` `color=rgb(248,250,252)` (leggibile); light invariato
(`bg=white` `color=quasi-nero`). 148 test verdi, alembic heads invariato. Blocco A **chiuso,
mergiato e pushato su `origin/master`** (`37f93ac`). |
| F9 Settings centralizzata — **Blocco A** | ☑ fatto (2026-07-23) | ADR-0027 + rettifiche. Eseguito in subagent-driven-development (schema-agent), review dopo ogni task. **T1**: modello `Settings` (`key` PK, `value`, `updated_at`) + revision `0003_settings.py` (`down_revision="0002"`, da riconfermare al merge). **T2**: `services/settings.py` — `WHITELIST` a 6 chiavi (`theme`, `metabase_url`, `ai_history_max_turns`, `import_min_year`, `backup_retention`, `backup_on_startup`) con type/default/env_attr/applies_when; `BLACKLIST` a 3 chiavi; `get_effective(key, session=None)` precedenza DB>env>default con sessione autonoma se `None`; `set_values` transazione singola. **T3**: router `GET/PUT /settings`, import con alias `settings_router` (evita shadowing di `app.config.settings`), blacklist a 3 asserzioni, PUT su chiave illegale → 400 messaggio identico (anti-enumerazione). **T4**: bug latente chiuso — `parse_master_sheet_xlsx(file, sheet_name, sheet_year)` entrambi obbligatori, `grep "settings"` sul parser → 0 match. **T5**: `backup_retention`/`backup_on_startup` riagganciati via `get_effective`; fix di review: lettura `backup_on_startup` nel lifespan avvolta in try/except best-effort (stesso stile di `_run_startup_backup`), altrimenti un DB non migrato avrebbe bloccato il boot. **T6b**: `mount_spa()` estratto, `SPA_ROUTES` a livello di modulo (8 voci, verificate contro `App.tsx` reale). **T7**: test routing ADR-0033 (invariante + comportamento HTTP); fix di review: Test 1 usa `app.main.app.routes` reale invece di una lista router mantenuta a mano (evita drift silenzioso su router futuri). Alembic: `0003 (head)`, una sola riga. Suite: **144 test verdi** (100 pre-esistenti invariati + 44 nuovi). **CHECKPOINT UMANO 1**: superato, `GET/PUT /settings` ispezionato a mano. **CHECKPOINT UMANO 2**: superato sul **container di produzione reale** (rebuild), le 4 URL della tabella routing verificate via browser (`/settings`→JSON, `/impostazioni`→HTML, `/backup`→JSON, `/backup-restore`→HTML). **T13**: pagina `/impostazioni` reale costruita sul contratto `GET/PUT /settings` esistente, nessuna modifica al router/service richiesta — verificato che il payload (6 chiavi whitelist + `secrets_status` a 3 chiavi) copriva già tutti i campi richiesti dalla UI. **T14**: `phase`/`version` → 9, `alembic heads` = 1 riga, suite 144 verdi. **Mergiato su `master`** (merge commit `bcbdb18`, 2026-07-23); audit visivo post-merge non ha toccato F9 (nessun residuo di colore nelle pagine settings, vedi riga F8 per il dettaglio del fix trovato altrove). Suite **148 test verdi** (144 + 4 aggiunti nella review finale whole-branch per un badge secret sempre "configurato"). Blocco A **chiuso, mergiato e pushato su `origin/master`** (`37f93ac`). |
| F11 Inserimento manuale — **Blocco B** | ☑ fatto (2026-07-27) | Backend: `POST /transactions` (T7, commit `123fb08`+fix `c85cac7`+emendamento CP1 `6b29898`). Ordine ADR-0028: lookup `category_id`→404, poi `category_raw`/hash/insert. Ordinale `#n` con retry su `IntegrityError` (mai `BEGIN IMMEDIATE`, rettifica p.5). **CP1 (checkpoint umano) superato con un emendamento dell'utente**: una data oltre `MAX_FUTURE_DAYS` (1 giorno) non è più un rifiuto 422 ma un avviso 409 `reason:"future_date"` con via d'uscita `confirm_future_date:true` — stessa meccanica del duplicato (`reason:"duplicate"`); terzo `reason:"ordinal_exhausted"` senza via d'uscita. Frontend: `ApiError` (T8), primitive UI (T9), form manuale + dialog sui 3 `reason` (T10, commit `91971b6`+fix `edf6b30` dopo 2 Important di review — un retry post-409 poteva scrivere un payload diverso da quello mostrato a schermo; il backdrop del dialog azzerava l'intero form su un trascinamento di selezione testo). Dettaglio review task-per-task in `.superpowers/sdd/progress.md`. |
| F12 Filtri avanzati + FTS5 — **Blocco B** | ☑ fatto e mergiato (2026-10-14, `ab9c360`) | **Gate arm64 sull'immagine finale: GO** (2026-10-14, `pp-backend:arm64-verify`, HEAD `19ad2f7`, DB vuoto scratch): alembic 0001→0005, `/health` 200 `phase:"13"`, `0.1.0-phase13` in OpenAPI, `ENABLE_FTS5` presente, con `transactions_fts` assente warning all'avvio e nessun crash. Post-merge su master: 252 test verdi, `alembic heads` = `0005`. Review finale whole-branch: 0 Critical, fix committati (rebuild FTS + check `ENABLE_FTS5` all'avvio, invalidazione `['insights']`). **Gate M12.0 arm64+FTS5: GO** (T0) — dettaglio storico: bug trovato nello script di verifica del piano (`SELECT fts5_version()` non è una funzione SQL reale), riverificato con `PRAGMA compile_options`+virtual table reale. Migration `0004` indici (T2) + `0005` FTS5/trigger (T3, `content='transactions'` su `comment,tag,category_raw,account`) fatte, review-approvate dopo un fix Critical (il test permanente dei trigger non rilevava un UPDATE trigger insert-only — corretto con `integrity-check` a due argomenti). `services/search.py` (T5), filtri/`group_by`/`q` su `GET /transactions` (T6) e filtri avanzati in `useSearchParams` (T11, commit `228d760`+fix `9f839b7` — il 503 deliberato di FTS5 mancante spariva dietro una tabella vuota silenziosa, ora un errore visibile) fatti. Nato il primo `conftest.py` del progetto (fixture `fts_engine`, Strategia A con `EnvironmentContext` esplicito) — **T4 è stato assorbito da T3**, non serve più come task separato. **T15 fatto (2026-09-05, ADR-0034)**: `POST /backup/restore` ora fa copia → `alembic upgrade head` (`upgrade_schema_to_head()` in `backup.py`, `command.upgrade` con `NullPool`) → `rebuild_fts_index` → refresh replica, quattro try/except distinti dentro un `threading.Lock` di modulo; body con `migrations_applied:N` e `schema_note` se N>0. Chiude D5 (restore non faceva girare Alembic) e retroattivamente i backup pre-F9. **Footgun evitato**: `_alembic_config()` NON passa `alembic.ini` a `Config` — altrimenti `env.py` chiamerebbe `fileConfig(..., disable_existing_loggers=True)` a ogni restore, silenziando i logger dell'app (rilevato dal test del lifespan). 4 nuovi test (D5 con backup 0002→settings creata + `version_num`=head sul file, no-op da head, failure path migration=caso 1 e rebuild=caso 2 distinti). Suite 245 verdi. |
| F13 Dashboard avanzate — **Blocco B** | ☑ fatto e mergiato (2026-10-14, `ab9c360`) | Pianificata 2026-07-21 (ADR-0030), spec/piano 2026-07-25 (task T12-T14). Nessuna revision. **Rettifica ADR-0030 p.3 applicata**: `GET /insights/panels` (T13, commit `0a4fb75`) è endpoint **nuovo**, `GET /insights` resta byte-identico (i suoi 5 test invariati) e `ai/tools.py` non toccato — verificato dal reviewer sul diff, non sul solo report. **Rettifica additiva ADR-0026 applicata**: `--chart-6`/`--chart-7` (T12, commit `13d616f`), indici 0-4 di `chartColors` invariati byte per byte. **CP1b (checkpoint umano) superato**: verifica dal vivo del controller su copia scratch del DB reale (mai `data/portfolio.db`) — `kpi` incrocia esattamente i totali noti F2 (income <importo>, expense <importo>), `months` tronca senza riempire, donut ≤7 con "Altro" reale, `month_over_month` si ancora davvero all'ultimo mese con dati (giugno) e non al mese corrente wall-clock. **Due punti che il contratto congelato non decideva alla lettera, confermati esplicitamente dall'utente**: `month_over_month` ignora la finestra `months`/`date_from` di default (resta ancorato ai dati reali più recenti); `month_over_month` è solo-uscite come `category_donut`. Sei pannelli React (T14, commit `0e1760f`+fix `0092227`) fatti: **replace** dei 3 pannelli sovrapposti di `Dashboard.tsx` con le versioni nuove da `/insights/panels` (saldo cumulato ora windowed, non più all-time), **keep** "Saldo per conto" (nessun equivalente nel nuovo contratto), **add** trend risparmio/confronto mese su mese/KPI. Un giro di review ha trovato "patrimonio" **dentro il commento che lo vietava** (non tracciato da git al momento del check dell'implementer — bug del metodo, non solo del codice), corretto e riverificato via confronto hash dei blob. "Saldo cumulato", mai "patrimonio" (verificato da grep a radice di parola, non dalla disciplina — ADR-0030). Metabase invariata. **CP2 superato (2026-09-04)**: giudizio visivo da browser reale confermato dall'utente — 7 pannelli leggibili in dark, wording corretto, `--chart-6/7` non collidono, il dialog del 409 mostra la gemella. Era l'ultimo checkpoint umano del blocco. |
| F10 Backup GDrive + test — **Blocco C** | ☑ fatto e mergiato (`55e2b79`, 2026-10-21); T10 + fix review finale mergiati (`c18a86c`, 2026-10-23) | Branch `f10-f14-drive-chat` (pushato), mergiato su `master` prima di T10 (`55e2b79`). `POST /backup/gdrive-test` probe write→read→delete con 12 esiti tipizzati (ADR-0031 + rettifiche 2026-10-14/19/20), errori sanitizzati con `redact()` anche in `POST /backup` (D7). **T7b** (`9d276a1`, aggiunto a CP2): `GET /backup/last` (ultimo esito in memoria, anche del backup all'avvio) e folder id vuoto → nessun upload (G2). **T8** (`07c2df3`): UI su `/backup-restore` (test solo al click + banner "Ultimo backup"). **`ece6dfe`**: esito `api_disabled` (403 `accessNotConfigured`, emerso al probe reale). **CP2 chiuso (2026-10-20)**: probe reale dal container → `quota_exceeded`/`storageQuotaExceeded` (SA senza quota su Drive personale): F10 funziona e il messaggio indica il rimedio; **rimedio (Shared Drive o OAuth utente) = ADR separato dopo C**. Fughe in risposta/log: 0. **Chiusura (T10, 2026-10-23)**: review finale whole-branch (Opus 5.5, `git diff 749d86c...HEAD`): 0 Critical; fix I1 (`TransportError`→`network_error`), M1 (stage reale in `POST /backup`, `sa_invalid` per chiave malformata), M2 (`RefreshError` retryable→`network_error`), M3 (`at` in UTC con offset), M4 (contrasto `--success`, 5.18:1 light / 8.61:1 dark, `0d77393`), M8b. Debiti: D4 con vincolo logger `googleapiclient`, rimedio Drive (ADR separato), TODO vite, replica Metabase. |
| F14 Storicità chat AI — **Blocco C** | ☑ fatto e mergiato (`55e2b79`, 2026-10-21); T10 + fix review finale mergiati (`c18a86c`, 2026-10-23) | Revision `0006` `chat_sessions`/`chat_messages` (+ `truncated`, D8). Ordine ADR-0032 p.3 rispettato con evidenza rosso→verde in 4 tempi (ledger). Troncamento nell'adapter, persistenza solo dal router, registry read-only. **CP1 approvato (2026-10-14)**; **CP2**: Gemini reale, follow-up col contesto, ripresa dopo riavvio, restore da `0005` → chat vuote + 404. **T9** (`4994192`): UI `/assistente-ai` (sessione in URL, traccia tool per messaggio, "Azzera storico" a 2 step, 404 da `ApiError.status`), `ai_history_max_turns ≥ 0`. **CP3 chiuso (2026-10-21)**: light+dark approvati; fix `--destructive` dark (`d8a7de7`, contrasto 2.0→6.6:1, rettifica ADR-0026). Suite **331 verdi**, `alembic heads` = `0006`, `phase` `"14"` / `0.1.0-phase14`. **Chiusura (T10, 2026-10-23)**: review finale Opus 5.5 (0 Critical, 2 Important + 8 Minor): fix I2 (rilettura sessione con `populate_existing`, evita 500 se la sessione sparisce durante la risposta; test rosso→verde), M6 (adapter scarta turni assistant vuoti col loro user), M7 (`redact()` sul 502), M8a (test history + tool-call). **M5 parcheggiato** (id sessione riusato, debito 8). **Suite 347 verdi**, `alembic heads` = `0006`; upgrade head + downgrade fino a `0002` su DB scratch, 3 trigger FTS ricreati. **Gate arm64 sull'immagine finale: GO** (`pp-backend:arm64-t10`, DB vuoto scratch, `aarch64`): alembic 0001→0006, `/health` `phase:"14"`, `0.1.0-phase14` in `/openapi.json`, `ENABLE_FTS5` + virtual table fts5 di prova. |
| Rimedio Drive — OAuth utente (post Blocco C) | ☑ fatto e mergiato in `master` (`e40d381`) e pushato, CP2 superato | ADR-0035, piano `docs/superpowers/plans/drive-oauth-plan.md`. Causa: una Service Account non ha quota e non scrive in un My Drive personale (probe → `quota_exceeded`). Soluzione: OAuth utente (refresh token, scope `drive.file`), cartella creata dall'app, Service Account dismessa. Eseguito in subagent-driven-development, review dopo ogni task: **T1** `drive.py` credenziali `from_authorized_user_file` + esiti `sa_*`→`auth_*` (781996b); **T2** config/router (`GOOGLE_OAUTH_TOKEN_PATH`, default vuoto; 8cf70d4); **T3** blacklist `google_oauth_token_path` (262f14e); **T4** `scripts/gdrive_oauth_setup.py` sul host (7298c81 + fix scrittura atomica/mode 0600 `63f4202` dopo 1 Important di review); **T5** hook pre-commit con marcatori quotati (3b21201); **T6** UI Settings/Backup (f404932); **T7** documenti. Suite 382 verdi + 2 skip (POSIX-only), `alembic heads` = `0006` (nessuna revision), nessuna nuova dipendenza nell'immagine. **CP1 superato** (contratto 12 esiti, script riletto). **CP2 dal vivo superato (2026-10-23)**: probe `ok`, `drive_uploaded: true`, rotazione retention su Drive, probe `ok` dopo lo spostamento della cartella. **T8** review finale whole-branch (Opus 5.5): 0 Critical, 2 Important documentali corretti + minor. Avviso "app non verificata": non comparso (domanda chiusa). Mergiato in `master` (`e40d381`) e pushato. Resta: revoca della vecchia chiave SA (utente). |
| `debt-sweep` — rientro del debito tecnico (nessuna fase di roadmap) | ☑ fatto, mergiato (`c3e9283`), pushato e in produzione a `0007` (2026-10-24; §9 eseguita, verifica visiva ok) | Piano `docs/superpowers/plans/debt-sweep-plan.md`, ADR-0036 (logging) e ADR-0037 (`chat_sessions` AUTOINCREMENT). Subagent-driven-development, review dopo ogni task, review finale whole-branch con Opus 5.5. **T1** retention Drive: `trashed = false` + `_quote` condiviso (debito 9). **T2** logging: `LOG_LEVEL` (default INFO, fuori da `/settings`), pavimento WARNING su 8 nomi di terze parti verificati nell'immagine, fallback con warning, `logger.info` col conteggio del rebuild FTS (prima nell'app non esisteva alcun `logger.info`) (debito 4). **T3** hook pre-commit: process substitution al posto della pipe, SIGPIPE riprodotto su Git Bash (debito 10). **T4** script OAuth: pre-check directory, guardia `--out`=`--client-secrets`, timeout 300 s misurato con `time.monotonic()`, `google-auth-httplib2==0.2.0` verificata in venv di scratch (debito 11). **T5** revision `0007` (`chat_sessions` con `sqlite_autoincrement`, id mai riusati; deroga a `batch_alter_table` solo su quella tabella) + FK governate in `alembic/env.py` (OFF fuori transazione con rilettura ed errore esplicito, `foreign_key_check`, stato del chiamante ripristinato) + guardia sulla tabella temporanea residua (debito 8). **T6-T9** frontend: dialog accessibile (focus iniziale, Escape, trap con sentinelle, focus restore), errore di rete in italiano, `/insights` che degrada solo "Saldo per conto", proxy Vite sul pathname + `PP_PROXY_TARGET` (debiti 1, 2, 3, 6). **Fix da CP2** (verifica visiva dell'utente): dialog entro la viewport, riepilogo leggibile in Backup al posto del JSON con `main` a `min-w-0`, scrollbar a tema + `color-scheme`. Suite **447 verdi + 2 skip**, `alembic heads` = `0007`, `app.version` `0.1.0-phase14.1` (`phase` `"14"`). Prova generale di `0007` su copia del DB vivo nello stack `pp-debt`: integrity ok, `foreign_key_check` vuoto, conteggi invariati. Terza eccezione al gate "test preesistenti invariati" con ok dell'utente: `migrations_applied` 4→5 in `test_backup_router.py`. |
| `data-ops` — Blocco 1 della roadmap F8-F14 bis (nessuna fase di roadmap) | ☑ fatto, mergiato in `master` (`fb913e5`, 2026-11-29, pushato) e in produzione a `0008` / `0.1.0-phase14.2` (§9 eseguita senza KO) | Piano `docs/superpowers/plans/data-ops-plan.md` (§12 "Esito"), ADR-0038 e ADR-0039 `Accepted`. Subagent-driven-development, review dopo ogni task, review finale whole-branch con Opus (`Agent`, `model: "opus"`). **T1** `app/maintenance.py` (backup preventivo locale senza Drive né retention, refresh replica best-effort). **T2/T4b** revision `0008` (`account_aliases` + 4 trigger di esclusione nome-alias su `accounts`/`account_aliases`, ADR-0039 p.2; numero da fissare al merge, R-11/R-12). **T3** dedup per famiglia di hash (l'importer e `POST /transactions` confrontano l'hash base; `hash_dedup` mai riscritto, ADR-0005/0028). **T4** `GET /accounts/overview`, `POST /accounts/{id}/merge`, `DELETE /accounts/{id}`. **T4b** sezione di scrittura serializzata `maintenance.writer`/`exclusive` (un solo `threading.Lock` di processo, ADR-0038 p.6; guardia sul `Dockerfile` contro `--workers`). **T4c** istante dei turni di chat indipendente dalla risoluzione dell'orologio. **T5** `GET/DELETE /data/months/{ym}` (anteprima + `expected_count`, 409 con conteggi aggiornati). **T6** `POST /data/reset` con `confirm_text == "AZZERA"` (conserva conti, `display_name`, alias, settings e chat; mai `alembic_version` né `sqlite_sequence`). **T7** refresh della replica dopo la cancellazione di chat (**debito 7 chiuso**). **T8** regola 7 estesa ai path interni in `/backup` e `/health` (**debito 15 chiuso**, ADR-0038 p.9). **T9** restore di un backup a `0007` (applica la `0008`). **T10** proxy Vite `/data` + test contro le collisioni con `SPA_ROUTES`. **T10b** nove minor dei rinvii delle review. **T11-T13** frontend: `/conti` con unisci/elimina, "Zona pericolosa" in `/backup-restore` (mese con anteprima, azzeramento con `AZZERA`), riquadro 409 ed errore in vista nel form "Nuova transazione" a 375 px (**debito 12 chiuso**). **CP1 e CP2** superati sullo stack separato `pp-dataops` (8001, copia scratch del DB vivo). Ritocchi di CP2 (D1-D3, R-56..R-58): riepilogo del restore leggibile, pulsanti dei dialog con `Button`, etichette dell'anteprima in italiano. Suite **692 verdi + 2 skip**, `alembic heads` = `0008`, `phase` `"14"` / `app.version` `0.1.0-phase14.2`. Nessun tool AI nuovo. Guida utente: `docs/USER_GUIDE.md` ("Operazioni sui dati", R-30). |
| `ai-chat-ux` — Blocco 2 della roadmap F8-F14 bis (nessuna fase di roadmap) | ☑ chiuso, mergiato in `master` (`f5bacfb`), pushato | Piano `docs/superpowers/plans/ai-chat-ux-plan.md` (Registro R-01..R-62 senza voci aperte), ADR-0040 `Accepted` (rettifiche p.8-13). Nessuna revision, nessun tool AI nuovo. **T1-T5** backend: fuso `timezone` in `/settings` (`services/clock.py`), data e giorno nel prompt, cap delle chiamate con risposta finale mai vuota, filtro `category` condiviso in `services/insights.py`, "oggi" dei pannelli nel fuso dell'utente. **T6-T8b** pagina `/assistente-ai`: attesa visibile con frasi per soglia, indicatore in sidebar, ogni domanda finisce con un esito visibile, traccia dei tool in `<details>`. **T8c** un solo tentativo per chiamata, scadenza globale 150 s, messaggi 503/504 fissi. **T8d-T8f-ter** modello selezionabile (`ai_model`, ottava chiave di `/settings`), "Automatico" con catena di ripiego, elenco da `models.list` e "Verifica modelli" (esiti in un file, scrittura atomica, una verifica alla volta). Suite **1080 verdi + 2 skip**, `alembic heads` = `0008`, `phase` `"14"` / `app.version` `0.1.0-phase14.3`. Guida utente: `docs/USER_GUIDE.md` (sezione assistente AI). |
| `storico-anni-dashboard` — Blocco 14.5 (nessuna fase di roadmap) | ☑ fatto, mergiato in `master` (`dc3c838`, `--no-ff`, 2026-12-08), pushato su `origin/master`; il branch `storico-anni-dashboard` resta solo locale | Piano `docs/superpowers/plans/storico-anni-dashboard-plan.md` (registro dei rinvii con esiti EXEC 5), ADR-0043 `Accepted` (2026-12-08). Import storico su tutti i fogli-anno `>= import_min_year` (campi additivi `sheets`/`ignored_sheets`, un `ImportBatch` per file); selezione delle transazioni da importare (albero Anno > Mese > Giorno, `selected_ids`) nei due import; doppioni tra le due fonti rilevati in entrambi gli ordini (solo avviso, esclusi di default); dashboard con selettore «12 mesi» / «Tutto» nell'URL e cash flow annuale con «Tutto». **D2 chiusa**, **debito 19 chiuso** (T5). Nessuna revision: `alembic heads` = `0008`. `app.version` `0.1.0-phase14.5`, `phase` `"14"`; **1217 test + 2 skip**. Produzione ricostruita a `0008` / `0.1.0-phase14.5` (2026-12-08; conteggi invariati <conteggio>, integrity_check ok, FK check vuoto; backup in `data/archive/<file-backup>`; immagine `personalportfolio-backend:pre-phase14.5` conservata, si rimuove solo dopo un periodo di stabilità deciso dall'utente). |
| `auto-timeout` — Blocco 14.7.1 (nessuna fase di roadmap) | ✅ MERGIATO su `master` (`8c18561`, `--no-ff`, 2026-12-26), pushato con la chiusura documentale; produzione `0.1.0-phase14.7.1` | ADR-0040 p.14. Timeout per chiamata in `auto` con passaggio al successivo, scadenza globale 150 s invariata, ripiego unico in `_create` (`/ai/query` e `/finance/advice`). `app.version` `0.1.0-phase14.7.1`, nessuna revision. Gate: 1365 test + 2 skip, `alembic heads` = `0009`. Produzione ricostruita a `0009`, conteggi invariati, integrity_check ok, FK check vuoto; immagine `:pre-phase14.7.1` conservata. |

Legenda: ☐ da fare · ◐ in corso · ☑ fatto/verificato.

**Nota su F7 (2026-07-21)**: resta ◐ **parcheggiata in attesa dell'hardware**, non abbandonata e
**non bloccante per F8+**. Riprende dal runbook `docs/RASPBERRY-PI.md`, già pronto. La sua riga
sopra è invariata: nessuna evidenza è stata riscritta.

### Punti aperti dipendenti dall'hardware Pi (P1-P4)

Decisioni **sospese per scelta**, non dimenticanze: dipendono da misure che solo il Raspberry reale
può produrre. Vanno riportate all'utente quando l'hardware arriva.

| # | Punto aperto | Perché non si decide ora | Cosa lo sblocca |
|---|---|---|---|
| **P1** | **Chiuso PER SCELTA, non per misura** (ADR-0041 p.4): Metabase è opzionale e spenta di default, quindi le dashboard React di F13 sono la superficie analitica del modo operativo di default. Le soglie di ADR-0025 restano informative se si accende il profilo `metabase` | Non sbloccato da misure: decisione di prodotto, non esito di ADR-0025 (avvio ≤ 10 min, RAM steady ≤ 1.5GB, warm < 10s) | Chiuso (ADR-0041 p.4); misura facoltativa in `docs/RASPBERRY-PI.md` §5 |
| **P2** | **Chiuso PER SCELTA insieme a P1** (ADR-0041 p.4): la copertura delle card di F3 resta in Metabase, accesa con `docker compose --profile metabase up -d` | Non dipende da una misura | Chiuso (ADR-0041 p.4) |
| **P3** | Costo dei nuovi pannelli e del bundle su Pi 4 4GB: nessuna soglia di performance frontend è mai stata definita in questo progetto | Non misurabile da desktop | Sessione-Pi |
| **P4** | Punto di rientro di F7 rispetto a F8-F14: se l'hardware arriva a Blocco C in corso, F7 si inserisce subito o attende il merge del blocco | Priorità dell'utente, non scelta tecnica | Arrivo dell'hardware |

**Non è pending** il rischio FTS5 su arm64: lo chiude in anticipo il gate M12.0, bloccante per il
merge del Blocco B proprio perché non può aspettare il Pi.

### Debito tecnico aperto (post Blocco B, 2026-10-14)

Tre Minor rinviati dalla review finale del Blocco B, **non** parte del Blocco C salvo che il lavoro
di C li tocchi. Ognuno richiede un task proprio, fuori da C:

1. ☑ **CHIUSO in debt-sweep (T6, `3d297ec`)** — **Accessibilità del dialog** del form manuale (`TransactionForm.tsx`): nessun focus iniziale,
   nessun Escape, nessun focus restore, `aria-modal="true"` non davvero applicato.
2. ☑ **CHIUSO in debt-sweep (T7, `2279d75`)** — **Errore di rete in inglese**: un backend irraggiungibile produce un `TypeError` nativo ("Failed
   to fetch") invece di un `ApiError` — livello `api.ts`, comune a tutti i consumer.
3. ☑ **CHIUSO in debt-sweep (T8, `3f7c9bd`)** — **Dashboard che si svuota tutta se `GET /insights` fallisce**: il fallimento della chiamata
   legacy oscura anche i sei pannelli di `/insights/panels`, che ne dipendono solo per "Saldo per
   conto".

Altri Minor accettati (20, con motivazione) e il dettaglio task-per-task sono nel ledger archiviato
in `.superpowers/sdd-archive-blocco-b/progress.md`.

### Debito tecnico aperto (post Blocco C, 2026-10-23)

Emersi durante il Blocco C e **non** risolti da esso. Ognuno richiede un task proprio.

4. ☑ **CHIUSO in debt-sweep (T2, ADR-0036)** — **D4 — logging applicativo non configurato, INFO invisibile.** Nessun `logging.basicConfig`/
   dictConfig: i logger `app.*` ereditano il root a livello WARNING, quindi un log INFO (per esempio l'esito
   del rebuild FTS5 all'avvio, che oggi non viene emesso proprio per questo) non comparirebbe in
   `docker logs`. Compaiono solo i WARNING (es. `Probe Drive fallito in <stage>`). Non è un bug di C
   ma limita la diagnosi in produzione. Decisione D4 (2026-10-14): fuori da C.
   **Vincolo per chi lo risolverà** (review finale C): `googleapiclient.discovery` logga a DEBUG
   `URL being requested` con la query `'<folder_id>' in parents`; un livello DEBUG globale violerebbe
   la regola 7. Fissare i logger `googleapiclient` e `httplib2` ad almeno WARNING.
5. ☑ **CHIUSO (ADR-0035, mergiato in `e40d381`)** — **Rimedio Drive per Service Account senza quota.** CP2 del
   Blocco C aveva provato dal vivo che `POST /backup/gdrive-test` risponde `quota_exceeded` (403
   `storageQuotaExceeded`): una SA non può creare file in un Drive personale. Risolto sul branch con
   OAuth utente; CP2 dal vivo superato il 2026-10-23, il debito si chiude con il merge.
6. ☑ **CHIUSO in debt-sweep (T9, `610be0f`)** — **TODO `vite.config.ts`**: il bypass del proxy per `/backup-restore` non gestisce la query
   string (`TODO(Blocco-C)`). Oggi la pagina Backup non acquisisce query string, quindi è latente.
7. ☑ **CHIUSO in data-ops (T7, `f81b8ac`, ADR-0038)** — **Replica Metabase non rigenerata dopo la cancellazione di chat** (`DELETE /ai/sessions` con
   `confirm: true` e `DELETE /ai/sessions/{id}`): la replica è una copia intera del DB e include `chat_sessions`/`chat_messages`;
   si rigenera solo dopo import e restore. Documentato in SECURITY.md; correggerlo è una scelta di
   prodotto (refresh costoso vs privacy), non un task meccanico.
8. ☑ **CHIUSO in debt-sweep (T5, revision `0007`, ADR-0037)** — **Id di sessione riusato** (review finale C, M5, parcheggiato): `chat_sessions.id` senza
   `AUTOINCREMENT`, SQLite riusa l'id appena cancellato. (La frase finale "non copre il restore"
   è superata da ADR-0037 p.4: il restore riceve `0007` da ADR-0034.) Scenario: tab A con `?sessione=7`, tab B
   cancella la 7 e ne apre una nuova che riprende l'id 7; un follow-up dal tab A si accoda alla
   chat di B. Rischio basso (single-user). Il rimedio è una revision `0007` con
   `sqlite_autoincrement=True`, che però non copre il restore: decisione di prodotto, non meccanica.

9. ☑ **CHIUSO in debt-sweep (T1, `51e5b84`)** — **Retention Drive: file cestinati e escape del folder id** (review finale ADR-0035, preesistente):
   `list_backup_files` in `drive.py` non filtra `trashed = false`, quindi un backup cestinato a mano
   conta ancora nella retention (restano N-1 coppie vive), e la query non fa l'escape del folder id
   come invece il probe. Task proprio, fuori dal rimedio.
10. ☑ **CHIUSO in debt-sweep (T3, `36e53a7`)** — **Hook pre-commit e SIGPIPE** (preesistente): con `set -o pipefail`, `git show | grep -Eq` può dare
    141 su file oltre ~64 KB con il marcatore all'inizio, e il file non viene bloccato. I file di
    token (< 1 KB) non sono toccati. Rimedio: `grep -Eq "$patterns" <(git show ":$file")`.
11. ☑ **CHIUSO in debt-sweep (T4, `f7a2b72`)** — **Script di setup OAuth, minor rimandati**: nessun pre-check che la directory padre di `--out`
    esista (il consenso andrebbe ripetuto), nessuna guardia `--out` = `--client-secrets` con `--force`,
    nessun timeout di `run_local_server`, `google-auth-httplib2` non pinnata nello script.

### Debito tecnico aperto (post debt-sweep, 2026-10-24)

Emersi dalle review e dal CP2 di `debt-sweep`, accettati dall'utente come debito documentato
(la riga 7 sopra resta aperta, per scelta di prodotto):

12. ☑ **CHIUSO in data-ops (T13, `cb77243`)** — **Dialog "Nuova transazione" a 375 px**: il riquadro del conflitto 409 ("Inserisci comunque") e
    l'errore di mutazione non scrollano in vista, né hanno `role="alert"`; con il corpo scrollato in
    fondo compaiono fuori schermo mentre Annulla/Salva restano fissi. Rimedio minimo: `ref` +
    `scrollIntoView({ block: 'nearest' })` + `role="alert"`.
13. ☑ **CHIUSO in finanza-obiettivi (D5, sidebar a scomparsa sotto `md`)** — **Sidebar a larghezza fissa (224 px)**: sotto ~768 px `main` ha overflow orizzontale interno su
    tutte le pagine (nessun layout mobile); la lista backup con "Restore" sfora per lo stesso motivo.
14. ☑ **CHIUSO in ux-import-dashboard (T6-T8)** — **`Import.tsx`**: tre `<pre>` con `JSON.stringify` grezzo
    senza `whitespace-pre-wrap break-words`. Ora riepiloghi in card, righe saltate e quadratura in `<details>`
    (`whitespace-pre-wrap break-words`), errori di ogni mutation in chiaro con `role="alert"`; il `detail` di
    import reale e commit storico non porta più il testo d'eccezione (frasi fisse, il dettaglio va nel log).
15. ☑ **CHIUSO in data-ops (T8, `38b37db`, ADR-0038 p.9)** — **`POST /backup` espone `db_path` e `xlsx_path`** (path interni al container) nella risposta
    HTTP. La UI ora non li mostra; resta da decidere se la regola 7 va estesa ai path.
    Deciso: la regola 7 è estesa ai path interni (`/backup` e `/health`), con test `test_rule7_paths.py`.
16. ☑ **CHIUSO (post review finale, ADR-0037 rettifica al p.3)** — `foreign_key_check` in `env.py`
    guardava tutto il DB a ogni esecuzione, anche senza migration da applicare: un riferimento
    pendente preesistente avrebbe mandato in loop il container all'avvio. Ora gira **solo se nel
    run sono state applicate migration** (revision prima ≠ dopo) e il messaggio d'errore indica
    tabella, tabella padre e numero di righe, mai valori. Resta vero che, quando gira, il check è
    globale: un orfano preesistente fa fallire il run che applica migration (restore di un backup
    a `0006`, passaggio del DB vivo a `0007`), per questo il piano §9 mantiene il controllo
    preventivo sul DB vivo; il fallimento non annulla le migration (già committate) e il riavvio del
    container riparte (un nuovo restore dello stesso backup fallisce invece ogni volta). Il restore
    mostra "migration fallita" anche quando la causa è il check FK (lo schema è a head, ma rebuild
    FTS e replica vengono saltati): classe d'eccezione dedicata e messaggio specifico nel router
    sono il rimedio futuro.
17. Minor residui: thumb delle scrollbar in light ~3.25:1 (sotto 3:1 su `bg-muted`) e blocco Firefox
    non verificato dal vivo · `PP_PROXY_TARGET=""` non coperto da `??` · `/backup-restore/` con slash
    finale in dev va al backend · la guardia della tabella temporanea di `0007` copre solo
    `chat_sessions` (ogni futura `batch_alter_table` ha lo stesso rischio: aggiungere la stessa
    guardia, la deroga di ADR-0037 p.2 non si estende) · `aria-hidden` su sentinelle focusabili
    del dialog (axe `aria-hidden-focus`).
18. **Repository dentro una cartella OneDrive aziendale sincronizzata** (osservazione della sessione
    di piano del 2026-11-25): `data/` (DB vivo in WAL), `replica/`, `backups/` e `data/archive/`
    vengono sincronizzati sul cloud del tenant aziendale. Due problemi: dati finanziari personali e
    copie dei backup fuori dal perimetro previsto da SECURITY.md, e un client di sincronizzazione che
    legge file SQLite scritti di continuo (`-wal`, `-shm`) con rischio di lock, conflitti e copie
    incoerenti. **Rischio accettato dall'utente il 2026-12-06: il repository resta in OneDrive.**
    Perimetro reale sincronizzato: l'intero repository, quindi i volumi (`data/`, `replica/`,
    `backups/`, `data/archive/`), `metabase-data/`, la cartella `.git` (storia, reflog, rami locali
    `backup/*` con dati non filtrati, `.git/info/personal-denylist` con i termini reali) e il file di
    ambiente locale (non nominato per policy). Mitigazione: `docker compose down` prima di ogni
    operazione sul DB (restore, ricostruzione, copia, archiviazione) per fermare le scritture sui
    file `-wal`/`-shm` mentre il client di sincronizzazione li legge. Nessun'altra azione prevista.
19. **ADR-0015 conteneva dati reali (regola 9) — CHIUSO nel blocco `storico-anni-dashboard` (T5)**,
    segnalato dalla review finale di `ux-import-dashboard`: nome di file, nomi di fogli, anni, conteggi e
    categorie reali nel testo dell'ADR. Sostituiti con segnaposto (`<file-backup>`, `<anno>`, `<min>`,
    `<conteggio>`, `<categoria>`, `<foglio>`, `<file-export>`) nella **versione corrente** di ADR-0015, nel
    contesto di ADR-0012 e ADR-0013 e nella docstring di `master_sheet_parser.py`; scansione con la denylist
    locale (solo file e numeri di riga) senza corrispondenze. **La storia già pubblicata non è stata
    riscritta** (decisione dell'utente): i valori restano nei commit precedenti. Di proposito qui non si
    citano i valori.

Non è debito: `/impostazioni` con `-1` su `ai_history_max_turns` è bloccato dal fumetto di validazione
nativa del browser (`min=0`); il backend rifiuta comunque il valore. Accettato dall'utente.

### Prompt di ripresa sviluppo — SEZIONE VIVA (minimalista, aggiornare a ogni fase)

Da incollare a start di una nuova sessione Claude. Tenuto corto di proposito (risparmio token). **Aggiornare la riga "Fase corrente" a ogni avanzamento.**

```
Personal Portfolio (finanza personale, Docker). Fonte di verità: CLAUDE.md. Leggi anche
"Debito tecnico aperto" in docs/ARCHITECTURE.md. Se lo stato reale non corrisponde a quello
sotto → STOP e chiedi.

STATO
- STATO ATTUALE (2026-12-26): master = origin/master (push della chiusura documentale 14.7 / 14.7.1);
  produzione a 0009 / 0.1.0-phase14.7.1 (14.6, 14.7 e 14.7.1 in produzione, pushati). Nessun blocco in corso;
  prossimo da decidere. Le voci sotto sono storia. Verifiche dell'utente chiuse (ai_model "Automatico", tempi dei
  modelli nei log). Voci aperte, per blocchi futuri: (1) 504 di Google senza ripiego in auto; (2) "domanda" in
  /finanza invece di "richiesta di consigli"; (3) sweep di UI e accessibilità; (4) regole R7/R8; (5) pulizia dei branch.
- Documentazione per il repository pubblico (README, guide, diagrammi Mermaid) rivista, mergiata e
  pushata su master il 2026-12-06 (branch `docs-readme`, chiuso). Nessuna modifica di codice.
- Blocco 1 `data-ops` CHIUSO e MERGIATO su master (merge --no-ff `fb913e5`, 2026-11-29, pushato;
  il branch `data-ops` resta). T1-T14, CP1 e CP2 superati, review finale Opus, ADR-0038 e ADR-0039
  Accepted: 692 test + 2 skip, alembic heads = 0008, phase "14" / 0.1.0-phase14.2. Poi Blocco 2
  `ai-chat-ux` (chiuso sul branch, vedi sotto) e Blocco 3 `metabase-optional` (14.6, ADR-0041 Accepted,
  piano nella stessa cartella).
  Nuovo con 0008: tabella `account_aliases` + 4 trigger; endpoint `/accounts/overview`,
  `/accounts/{id}/merge`, `DELETE /accounts/{id}`, `/data/months/{ym}`, `/data/reset`.
- Produzione (pp-backend + pp-metabase, compose da master) a 0008 / 0.1.0-phase14.2 dal 2026-11-29:
  sequenza §9 del piano data-ops eseguita senza KO (foreign_key_check vuoto e integrity_check ok prima
  e dopo; conteggi invariati: <conteggio> per transazioni, conti, categorie, chat_session e chat_messages;
  `account_aliases` vuota con i 4 trigger; RestartCount 0). Backup preventivo (via POST /backup,
  `drive_uploaded` true) in data/archive/<file-backup> (+ .xlsx, a 0007): non ruota
  con la retention, non cancellarlo.
- IMMAGINI DI SICUREZZA: `personalportfolio-backend:pre-0008` (a 0007) RESTA; si
  rimuove solo dopo un periodo di stabilità sul DB vivo, la cui durata decide l'utente: nessuno la
  cancella d'iniziativa. `:pre-0007` RIMOSSA il 2026-11-29 su decisione dell'utente. Non sono residui
  da pulire con i tag `:dataops*` (già rimossi, insieme allo stack `pp-dataops` e alle scratch).
  Rollback da 0008 (solo se serve): NON via POST /backup/restore (ri-applicherebbe la revision);
  container fermo, il DB a 0008 e i suoi -wal/-shm si SPOSTANO in
  data/archive/portfolio-0008-failed-<ts>.db (non si cancellano), sqlite backup API su file nuovo dal
  backup in data/archive/<file-backup>, ritag `:pre-0008` → `:latest`, `up -d` senza
  --build, alembic current = 0007, version 0.1.0-phase14.1.
- CONTI UNITI dall'utente da /conti il 2026-11-29 (`<conto>` → `<conto>`), verificato in sola
  lettura: <conteggio> conti (<conto> <conteggio> con alias "<conto>", <conto> <conteggio>), totale <conteggio>, <conteggio> riga in
  `account_aliases`, hash_dedup distinti <conteggio>, integrity_check ok, FK check vuoto. Backup preventivo
  dell'unione: <file-backup>.
- Blocco 2 `ai-chat-ux`: **MERGIATO su master (`f5bacfb`, `--no-ff`, 2026-12-06, pushato dopo la riscrittura); produzione
  a 0008 / 0.1.0-phase14.3** (ricostruita il 2026-12-06 a stack fermo: <conteggio> transazioni, conti,
  categorie, alias, impostazioni, chat_session e chat_messages, invariati prima/dopo;
  integrity_check ok, FK check vuoto; backup in data/archive/<file-backup>,
  da non cancellare; immagine `personalportfolio-backend:pre-phase14.3` conservata).
  Da fare dall'utente in /impostazioni: "Automatico" + una "Verifica modelli". Seguito da 14.6 e 14.7 (sotto).
  Il branch `ai-chat-ux` resta. Dettaglio (T1-T10; ADR-0040
  `Accepted` con le rettifiche p.8-13; `app.version` `0.1.0-phase14.3`, `phase` `"14"`, nessuna
  revision: `alembic heads` = `0008`). Nuovo: data e fuso dell'utente verso il provider (`/impostazioni`
  → "Fuso orario"), attesa visibile e messaggi 503/504, scelta del modello (`ai_model`, ottava chiave di
  `/settings`; "Automatico" con catena di ripiego) con elenco da Google e "Verifica modelli" a un clic,
  traccia dei tool chiusa, risposta mai vuota al cap. Piano
  `docs/superpowers/plans/ai-chat-ux-plan.md`.
- Blocco `storico-anni-dashboard` (14.5): **MERGIATO su master (`dc3c838`, `--no-ff`, 2026-12-08), pushato su
  `origin/master`**; il branch `storico-anni-dashboard` resta solo locale. Produzione ricostruita a 0008 /
  0.1.0-phase14.5 (conteggi invariati <conteggio>, integrity_check ok, FK check vuoto; backup in
  data/archive/<file-backup>; immagine `:pre-phase14.5` conservata, si rimuove solo dopo un periodo di stabilità
  deciso dall'utente). `app.version` `0.1.0-phase14.5`, `phase` `"14"`, nessuna revision,
  `alembic heads` = `0008`; **1217 test + 2 skip**. Contenuto: import storico su tutti i fogli-anno
  `>= import_min_year` (campi additivi `sheets`, `ignored_sheets`, `skipped_rows[].sheet`); selezione per
  transazione nei due import (`selected_ids`, `ignored_ids`, `not_selected`, albero con tastiera ARIA); doppioni
  tra fonti in entrambi gli ordini (solo avviso, esclusi di default); dashboard con selettore «12 mesi» / «Tutto»
  nell'URL e cash flow annuale con «Tutto». **D2 chiusa** (dry-run storico in sola lettura sul DB vivo);
  **debito 19 chiuso** (T5). ADR-0043 `Accepted` (2026-12-08). Piano `docs/superpowers/plans/storico-anni-dashboard-plan.md`.
  Blocco 3 `metabase-optional` (14.6): vedi sotto (mergiato, produzione in 14.6+14.7).
- Blocco `auto-timeout` (14.7.1): **MERGIATO su `master` (`8c18561`, `--no-ff`, 2026-12-26), pushato**; `app.version`
  `0.1.0-phase14.7.1`; 1365 test + 2 skip; nessuna revision, `alembic heads` = `0009`. Timeout per
  chiamata in `auto` (20 s sui modelli non ultimi, residuo sull'ultimo), passaggio al successivo su timeout, scadenza
  globale 150 s invariata, ripiego unico in `_create` (chiude M1 e n2 di `finanza-obiettivi`). ADR-0040 p.14.
  **Produzione ricostruita a 0009 / `0.1.0-phase14.7.1` il 2026-12-26**: conteggi invariati, integrity_check ok, FK check
  vuoto; backup in `data/archive/<file-backup>`; immagine `personalportfolio-backend:pre-phase14.7.1` conservata, si
  rimuove solo su decisione dell'utente.
  Voci aperte al 2026-12-26 (registro in `finanza-obiettivi-plan.md`, "Registro rinvii"): 504 di Google senza
  ripiego in `auto`; «domanda» in `/finanza`; sweep UI e accessibilità; regole R7/R8; pulizia dei branch.
- Blocco `finanza-obiettivi` (14.7): **MERGIATO su `master` (`6f5ea3b`, `--no-ff`, 2026-12-24), pushato (`origin/master` = `85b3d19`)**;
  **produzione ricostruita a 0009 / `0.1.0-phase14.7` il 2026-12-24** (contiene 14.6 e 14.7; conteggi invariati,
  integrity_check ok, FK check vuoto, `savings_goals` vuota; backup in data/archive/<file-backup>; immagine
  `personalportfolio-backend:pre-phase14.7` conservata, si rimuove solo dopo un periodo di stabilità deciso
  dall'utente). Gate su master: 1356 test + 2 skip, `alembic heads` = 0009, tsc e vite build ok, oxlint solo warning
  noto. Verifiche dell'utente chiuse (2026-12-26): categorie Finance configurate, focus sul testo dei consigli,
  termine "accumulato". Pagina `/finanza` (perimetro Finance da `/settings`, contributo D2,
  obiettivi, PAC e simulatore come ipotesi dell'utente, scenario, consigli AI con avviso); migrazione `0009`
  (`savings_goals`); ADR-0044 `Accepted` (2026-12-26) con rettifiche ADR-0023, 0027, 0033, 0034, 0038. `app.version`
  `0.1.0-phase14.7`, `phase` `"14"`. Debito 13 chiuso. Minor e rinvii aperti: piano
  `docs/superpowers/plans/finanza-obiettivi-plan.md`, sezione "Registro rinvii" (da aggiornare con la review finale).
- Blocco `metabase-optional` (14.6): **MERGIATO su `master` (`b7d932e`), pushato**; in produzione dal
  2026-12-24 con Metabase spenta (container rimosso, `./metabase-data` intatta; si riaccende con
  `docker compose --profile metabase up -d`). `profiles: ["metabase"]` sul servizio, documentazione
  attiva allineata, nessuna modifica a backend/schema/version; **1217 test + 2 skip**, `alembic heads` = `0008`;
  ADR-0041 `Accepted`. Transizione eseguita il 2026-12-24 (`stop` + `rm -f` di pp-metabase con `--profile metabase`
  prima del rebuild; senza profilo `stop`/`down` non la ferma).
- Blocco `ux-import-dashboard` (14.4): **MERGIATO su master (`c5be4be`, `--no-ff`, 2026-12-07), pushato con `master`**; il
  branch resta. Produzione ricostruita a 0008 / 0.1.0-phase14.4 (storica, superata dalla 14.5; conteggi invariati, backup in
  data/archive/<file-backup>, immagine `:pre-phase14.4` conservata). 1115 test + 2 skip; debito 14 chiuso;
  ADR-0042 `Proposed`. Piano `docs/superpowers/plans/ux-import-dashboard-plan.md`.
- `backup_retention` in produzione = 3: i backup preventivi delle operazioni distruttive (unione,
  eliminazione, cancellazione mese, azzeramento) contano in quel numero e ruotano. Per tenere un
  backup oltre la retention va copiato in data/archive/.
- master c3e9283 = Blocco C + rimedio Drive ADR-0035 + `debt-sweep` (ADR-0036/0037), pushato su
  origin/master (2026-10-24); anche il branch data-ops mergiato (`fb913e5`) è pushato:
  `origin/master` era `b498d58`. Il 2026-12-06 (repo PUBLIC, opzione (c) scelta dall'utente) i 48
  commit non pubblicati (merge del Blocco 2 `f5bacfb` incluso) sono stati RISCRITTI con
  `git filter-repo --refs origin/master..master` (segnaposto al posto dei dati personali; storia già
  pubblicata intatta, push normale senza `--force`) e poi pushati. Gli hash citati nei documenti sono
  quelli nuovi. ATTENZIONE: i rami locali `ai-chat-ux` e `backup/pre-rewrite-20261206` contengono
  ancora i dati vecchi e NON si pushano mai (né si mergiano su master); `backup/*` si cancella
  quando l'utente lo decide. Push di altri rami o tag solo su richiesta esplicita.
- Drive: OAuth (scope drive.file, cartella creata dall'app), SA rimossa dal codice, probe ok dal vivo.
  Non provati dal vivo: cartella creata a mano → 404, rotazione del token. Resta la revoca della
  vecchia chiave SA (utente).
- DB vivo data/portfolio.db a 0009 (produzione dal 2026-12-24), con i dati caricati dall'utente (<conteggio>
  transazioni al 2026-12-06; conti uniti il 2026-11-29: <conto> <conteggio>, <conto> <conteggio>). Archivio data/archive/<file-backup>: non cancellarlo, non migrarlo. I backup
  in backups/ e data/archive/ sono di schema vecchio (0006 o prima): un restore li riporta a head via
  ADR-0034 e sovrascrive il DB vivo, mai senza ok.
- Debito ("Debito tecnico aperto"): 7, 12 e 15 chiusi da data-ops (mergiato);
  13 chiuso da finanza-obiettivi (14.7, D5); 17 resta; il 14 è chiuso da ux-import-dashboard (mergiato); 19 (ADR-0015 con dati reali, regola 9) chiuso dal blocco storico-anni-dashboard (T5); 18 (cartella OneDrive aziendale) rischio accettato dall'utente il 2026-12-06; il 16 è chiuso.
- F7 Raspberry: parcheggiata (docs/RASPBERRY-PI.md, P1-P4).

RUOLO DI CLAUDE (solo su richiesta)
A) Verifica post-import di un mese (l'utente indica mese ed esito dell'import), in sola lettura:
   1. imported = righe attese (Spese + Entrate, senza Bonifici)
   2. skipped_duplicates = 0 su mese nuovo
   3. skipped_invalid_rows spiegato
   4. GET /categories/pending vuoto
   5. totali entrate/uscite del mese da API = totali dell'export
   6. nessun conto inatteso
   7. COUNT(transactions) cresciuto esattamente di imported (connessione RO, mai scrivere)
   Esito: tabella OK/KO + causa probabile dei KO. Mai reimportare né modificare dati.
B) Debiti tecnici: uno per volta, con un piano e STOP prima del codice.
C) Push / rebuild solo su richiesta esplicita.

VINCOLI
- .env, .env.example e secrets/: mai leggerli, scriverli o nominarli nei comandi (content policy)
- CLI docker (niente MCP); i subagent di .claude/agents non hanno shell: test, build e gate li esegue il main
- metodo superpowers:subagent-driven-development per le modifiche al codice

TRAPPOLE
- FTS5: PRAGMA compile_options + virtual table di prova, mai `SELECT fts5_version()`
- test_fts_triggers.py è un canary: non invertirlo; una migration che ricrea transactions ricrea i 3 trigger
- _alembic_config() in backup.py non passa alembic.ini
- i 4 trigger di `account_aliases` (0008, ADR-0039 p.2: esclusione nome-alias su `accounts` e
  `account_aliases`): un futuro `batch_alter_table` su `accounts` o `account_aliases` li CANCELLA
  (`render_as_batch=True`). Chi tocca quelle tabelle ricrea i 4 trigger nella stessa revision e
  aggiorna il test canarino (R-26)
- sezione di scrittura serializzata (`maintenance.writer`, un `threading.Lock` di processo, ADR-0038
  p.6): mai `--workers` > 1 nel Dockerfile (guardia in test); le operazioni di manutenzione
  (merge, cancella mese, azzera, elimina conto) passano da lì e fanno prima il backup preventivo
- alembic/env.py governa le FK per TUTTE le migration (OFF fuori transazione, rilettura, foreign_key_check,
  stato del chiamante ripristinato); un batch_alter_table su altre tabelle richiede una nuova deroga
  motivata (ADR-0037 p.2) e la stessa guardia sulla tabella temporanea residua di 0007
- LOG_LEVEL non abbassa mai sotto WARNING gli 8 logger di terze parti (ADR-0036): non aggiungere
  codice che li riporti a DEBUG
- dopo `git add -A` rifai `git grep -i patrimon` (parola vietata: "saldo cumulato")
- Git Bash: MSYS_NO_PATHCONV=1 con docker run -e; Python nativo: prefisso inline DB_PATH="$DB"
- test e migration solo su DB scratch; sul DB vivo solo letture RO; polling su /health; la version si legge da /openapi.json
- niente heredoc per scrivere file: usa Write/Edit
Dubbi → STOP e chiedi.
```

## Verifica (a fine implementazione, per fase)
- **F0**: `git add .` di prova con una fake key JSON → pre-commit hook blocca; DECISIONS.md/SECURITY.md presenti.
- **F1**: upload `.xlsx` reale → conteggio righe SQLite = righe Spese/Entrate (Bonifici esclusi); re-upload → conteggio invariato; categoria ignota → riga in `category_pending`.
- **F2**: report dry-run mostra somme per mese/categoria e righe scartate coerenti; somma importata == `Totale` foglio (quadratura); nessuna riga sommario importata come transazione.
- **F3**: Metabase legge replica R/O; import in corso non blocca le query; dashboard coerente su mese campione.
- **F4**: backup manuale + all'avvio → file su Drive + locale; restore su DB pulito ripristina i conteggi attesi.
- **F5/F6/F7**: smoke test UI + gestione pending, query AI su dataset noto, `docker compose up` su target arm64.

### Verifica F8-F14 (per blocco, prima del merge)

Comuni a ogni blocco:
- `alembic heads` → **una sola** head; `alembic upgrade head` e `downgrade` fino a `0002` su DB di
  prova.
- Suite pytest completa (**148 test** dopo il Blocco A) verde e **invariata**, più i nuovi: dedup
  manuale 409/forzatura, filtri e full-text, sopravvivenza dei trigger FTS a un
  `batch_alter_table`, failure path del restore, guardrail read-only AI dopo la persistenza.
- Build del **container di produzione** e navigazione reale delle pagine (non solo dev server), in
  **dark e light**, con console pulita.
- Numeri incrociati contro i totali noti del dataset F2 (<conteggio> transazioni, uscite <importo>, entrate
  <importo>) su ogni pannello nuovo.
- `docker compose config` valido, `/health` con `phase` aggiornata.

Per fase:
- **F8**: le 7 pagine esistenti in entrambi i temi senza elementi illeggibili; reload senza flash
  bianco; zero esadecimali residui nei componenti grafici.
- **F9**: il tema salvato sopravvive al cambio di browser; `GET /settings` non restituisce alcun
  valore blacklistato (test automatico); precedenza DB > env verificata.
- **F11**: doppio invio identico → 409 con la gemella nel corpo; forzatura → due righe distinte;
  `category_id` inesistente → **404 con `COUNT(*)` invariato**, non 500 e non 409; dopo un POST
  valido, `source='manual'` e `import_batch_id IS NULL` letti **dal DB**, non dal JSON di risposta.
  La copertura di concorrenza è **dichiarata best-effort**, non simulata: il retry è corretto per
  costruzione ma la suite copre solo il path sequenziale (rettifica del criterio originale "due
  richieste concorrenti → `#1` e `#2`, mai un 500", non verificabile con `TestClient` sincrono né
  con la fixture `StaticPool` a connessione unica).
- **F12**: **gate M12.0 bloccante** (build `linux/arm64` + `PRAGMA compile_options`/`ENABLE_FTS5` +
  virtual table fts5 di prova), eseguito come
  primo task e ripetuto sull'immagine finale; ricerca per parola nel commento; `group_by` che
  restituisce subtotali coerenti ignorando la paginazione; filtri riflessi nell'URL e ripristinati
  al reload; restore di un backup → la ricerca continua a rispondere sui dati ripristinati;
  `fts_available()` falso → **503**, mai 500.
- **F13**: i 5 test F5 su `GET /insights` passano **invariati** — in particolare
  `test_insights_empty_db_returns_empty_lists`, il più fragile perché asserisce sul body intero, il
  cui output va copiato nel ledger come evidenza; il tool AI `get_insights` restituisce gli stessi
  numeri di prima (`ai/tools.py` non si tocca); nessuna occorrenza di `patrimon` in `*.ts`/`*.tsx`.
- **F10**: manuale, una volta — Service Account reale con cartella condivisa (verde, nessun
  residuo) e con cartella non condivisa (messaggio che nomina la causa e **privo del folder id**).
- **F14**: evidenza documentata del passaggio rosso→verde sul fake provider **prima** del cambio di
  firma; follow-up conversazionale corretto; conversazione ripresa dopo riavvio container;
  azzeramento completo; conteggio transazioni invariato a fine sessione.

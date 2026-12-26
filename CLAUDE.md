# Personal Portfolio — Fonte di Verità (CLAUDE.md)

App **dockerizzata** per finanza personale: unifica master Google Sheet (storico) + export mensile
"My Finance" (.xlsx) in un'unica sorgente normalizzata a livello transazione, con dashboard, backup
automatico e predisposizione AI. **One-click** Docker (Windows ora, Raspberry arm64 futura). No vendor lock-in.

## Documenti canonici (leggere sempre questi)
- **Piano architetturale + Stato avanzamento + Prompt ripresa**: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- **Decisioni (ADR)**: [docs/DECISIONS.md](docs/DECISIONS.md)
- **Sicurezza secret**: [docs/SECURITY.md](docs/SECURITY.md)

## Stack
- Backend: Python 3.12 + FastAPI (ETL: pandas/openpyxl). Unico writer sul DB.
- Storage: SQLite in **WAL mode** (`data/portfolio.db`). Migrazioni: **Alembic**.
- Dashboard: Metabase (Fase 3, **opzionale, spenta di default**; si accende con `docker compose --profile metabase up -d`) su **replica read-only** atomica; affiancata da UI React (Fase 5, container singolo servito da FastAPI).
- Backup: OAuth utente Google Drive (scope `drive.file`, ADR-0035) + locale (Fase 4).
- Infra: `docker-compose.yml`, volumi persistenti, secrets a runtime.

## Regole non negoziabili
1. **Nessun secret committato** — hook `pre-commit` content-based attivo (ADR-0011, SECURITY.md).
   Protegge **il repository**.
2. **Nessuna modifica di schema senza `alembic revision`** (ADR-0003). Numero e `down_revision` si
   fissano **al merge**, non alla scrittura: `alembic heads` deve dare **una sola** riga.
3. **FastAPI unico writer** su SQLite; Metabase legge solo la replica (ADR-0004).
4. **Hash dedup** solo su campi stabili, mai editabili (ADR-0005). Unica eccezione tracciata: il
   suffisso `#n` delle ripetizioni manuali volute (ADR-0028) — l'importer confronta sempre l'hash
   base.
5. In caso di dubbi/incoerenze → **fermarsi e chiedere all'utente**.
6. **`/settings` è l'unico punto di configurazione esposto all'utente** (ADR-0027): nessuna pagina
   si costruisce un proprio pannello di impostazioni. Vincolo di prodotto permanente.
7. **Nessun valore di secret o di identificatore di risorsa privata attraversa un endpoint o l'UI**
   (ADR-0027, blacklist `AI_API_KEY` · `GOOGLE_OAUTH_TOKEN_PATH` · `GDRIVE_BACKUP_FOLDER_ID`, ADR-0035). Perimetro
   diverso dalla regola 1: quella difende il repository, questa la **superficie HTTP** — un secret
   può essere fuori dai commit e uscire lo stesso da una risposta JSON. `GOOGLE_API_KEY` **non
   esiste** in questo progetto e non va introdotta.
8. **Nessuna route SPA condivide un path esatto con un endpoint API** (ADR-0033): pagine in
   italiano (`/transazioni`, `/impostazioni`, `/backup-restore`…), endpoint in inglese. Verificato
   da test di regressione su `SPA_ROUTES` in `main.py`, non dalla disciplina.
9. **Nessun dato personale reale** (importi, conti, categorie, conteggi, nomi di file di backup) **in
   file tracciati: il repository è pubblico.** Solo segnaposto (`<importo>`, `<conto>`,
   `<conteggio>`, `<file-backup>`, `<categoria>`) o esempi inventati. Controllo: hook `pre-commit`
   più `.git/info/personal-denylist` (solo locale, da tenere aggiornato a mano; vedi SECURITY.md).

## Mappa fasi (dettaglio + stato vivo in docs/ARCHITECTURE.md)
F0 fondazione/sicurezza/ADR · F1 ingestion My Finance · F2 migrazione storico (dry-run, dal 2026) ·
F3 dashboard Metabase · F4 backup · F5 UI React · F-DEBT debito tecnico · F6 AI · F7 Raspberry arm64 ·
**F8-F14 roadmap in 3 blocchi**.

**Stato attuale (2026-12-26)**: `master` = `8c18561` (locale, avanti di `origin/master` = `85b3d19`, non pushato);
produzione a `0009` / `0.1.0-phase14.7.1` con 14.6, 14.7 e 14.7.1; ADR-0041 `Accepted`. Le voci sotto sono storia.

**Blocco 14.7.1 `auto-timeout` MERGIATO su `master` (`8c18561`, `--no-ff`, 2026-12-26), NON pushato; produzione ricostruita
a `0.1.0-phase14.7.1`**: timeout per chiamata in `auto` (passaggio al successivo su timeout, scadenza globale 150 s
invariata), ripiego unico in `_create` (chiude M1 e n2 di `finanza-obiettivi`, ADR-0040 p.14); `app.version`
`0.1.0-phase14.7.1`; 1365 test + 2 skip; nessuna revision, `alembic heads` = `0009`. Immagine
`personalportfolio-backend:pre-phase14.7.1` conservata; backup in `data/archive/<file-backup>`.

**Blocco `finanza-obiettivi` (14.7) MERGIATO su `master` (`6f5ea3b`), pushato; produzione a `0009` / `0.1.0-phase14.7`
dal 2026-12-24** (con 14.6; 1356 test + 2 skip): pagina `/finanza`, perimetro Finance in `/settings`, obiettivi e PAC con
migrazione `0009`, consigli AI di sola lettura; ADR-0044 `Proposed`; `app.version` `0.1.0-phase14.7`. Debito 13 chiuso.
Minor e rinvii: piano `docs/superpowers/plans/finanza-obiettivi-plan.md`, "Registro rinvii".

**Blocco `metabase-optional` (14.6) MERGIATO su `master` (`b7d932e`), pushato**; in produzione dal 2026-12-24,
Metabase spenta (si riaccende con `--profile metabase`): Metabase opzionale con `profiles: ["metabase"]`, nessuna modifica a backend,
schema, `app.version`; ADR-0041 `Accepted`; 1217 test + 2 skip, `alembic heads` = `0008`. Poi: 14.7 (sopra).

**Blocco `storico-anni-dashboard` (14.5) MERGIATO su `master` (`dc3c838`, merge `--no-ff`, 2026-12-08) e pushato su
`origin/master`** (il branch `storico-anni-dashboard` resta solo locale); **produzione ricostruita a `0008` / `0.1.0-phase14.5`**
(`phase` `"14"`, conteggi invariati <conteggio>, integrity_check ok, FK check vuoto; backup in `data/archive/<file-backup>`;
immagine `personalportfolio-backend:pre-phase14.5` conservata, si rimuove solo dopo un periodo di stabilità deciso
dall'utente). `app.version` `0.1.0-phase14.5`; **1217 test + 2 skip**, `alembic heads` = `0008`, nessuna revision.
Contenuto: import storico su tutti i fogli-anno `>= import_min_year` (campi additivi `sheets`, `ignored_sheets`,
`skipped_rows[].sheet`); selezione delle transazioni con albero Anno > Mese > Giorno e `selected_ids` nel commit di entrambi
gli import (tastiera ARIA, «Nessuna», `not_selected`); doppioni tra le due fonti rilevati in entrambi gli ordini (solo
avviso, esclusi di default); dashboard con selettore «12 mesi» / «Tutto» nell'URL e cash flow annuale con «Tutto». **D2
chiusa**; **debito 19 chiuso**; ADR-0043 `Accepted` (2026-12-08). Piano:
[docs/superpowers/plans/storico-anni-dashboard-plan.md](docs/superpowers/plans/storico-anni-dashboard-plan.md).
Seguito da 14.6 e 14.7 (sopra). F7 parcheggiata.

**Fase precedente: Blocco `ux-import-dashboard` (14.4) MERGIATO su `master` (`c5be4be`, `--no-ff`, 2026-12-07), pushato con `master`; produzione ricostruita a `0008` / `0.1.0-phase14.4`, storica: superata dalla 14.5 sopra** (backup in `data/archive/<file-backup>`, immagine
`:pre-phase14.4` conservata, conteggi invariati <conteggio>): 1115 test + 2 skip, `alembic heads` = `0008`, nessuna
revision. Debito 14 chiuso; ADR-0042 `Proposed`. Piano:
[docs/superpowers/plans/ux-import-dashboard-plan.md](docs/superpowers/plans/ux-import-dashboard-plan.md).

**Fase precedente: Blocco 2 `ai-chat-ux` MERGIATO su `master` (`f5bacfb`, `--no-ff`, 2026-12-06, pushato
dopo la riscrittura dei commit non pubblicati, vedi "Prompt di ripresa"); produzione ricostruita a `0008` / `0.1.0-phase14.3`** (backup in
`data/archive/<file-backup>`, immagine `:pre-phase14.3` conservata, conteggi
invariati <conteggio> per ogni tabella). Da fare dall'utente in `/impostazioni`: "Automatico" + una "Verifica
modelli". Seguito da 14.6 e 14.7 (sopra). **Blocco 1 `data-ops` CHIUSO e MERGIATO su `master` (`fb913e5`, `--no-ff`, 2026-11-29;
pushato: `origin/master` = `b498d58`); produzione era a `0008` / `0.1.0-phase14.2`.** Il branch `data-ops` resta. T1-T14, CP1 e CP2
superati, review finale Opus fatta; **692 test + 2 skip**, `alembic heads` = `0008`, `phase` `"14"`;
ADR-0038 e ADR-0039 `Accepted`; debiti 7, 12, 15 chiusi. Il DB vivo è passato a `0008` (§9 eseguita:
backup in `data/archive/<file-backup>`, conteggi invariati <conteggio>, FK check
vuoto, `account_aliases` vuota). L'immagine `personalportfolio-backend:pre-0008` (a `0007`) **resta**
(si rimuove solo dopo un periodo di stabilità deciso dall'utente, mai d'iniziativa); `:pre-0007`
**rimossa il 2026-11-29 su decisione dell'utente**. **Conti uniti dall'utente da `/conti` il
2026-11-29** (verificato in sola lettura: <conteggio> conti, <conto> <conteggio> + <conto> <conteggio> = <conteggio> transazioni,
<conteggio> alias `<conto>`, integrity_check ok, FK check vuoto). **Blocco 2 `ai-chat-ux` chiuso, mergiato
(`f5bacfb`), il branch `ai-chat-ux` resta** (T1-T10, review finale Opus fatta; ADR-0040 `Accepted` con le
rettifiche p.8-13; `app.version` `0.1.0-phase14.3`, `phase` `"14"`, nessuna revision, `alembic heads` =
`0008`; **1080 test + 2 skip**). Il Blocco 3 è poi chiuso come 14.6 (ADR-0041 `Accepted`).
Blocchi in ordine:
1. **`data-ops`** (chiuso) — azzeramento dati (conserva conti, alias, impostazioni e chat), cancellazione di un
   mese, merge ed eliminazione conti con `account_aliases` (revision `0008`), debiti 7, 12,
   15 (ADR-0038, ADR-0039): [docs/superpowers/plans/data-ops-plan.md](docs/superpowers/plans/data-ops-plan.md);
2. **`ai-chat-ux`** (chiuso, mergiato e pushato) — chat AI a livello minimo, nessuno
   schema: data e fuso, attesa visibile, modello selezionabile (ADR-0040):
   [docs/superpowers/plans/ai-chat-ux-plan.md](docs/superpowers/plans/ai-chat-ux-plan.md);
3. **`metabase-optional`** (14.6) — Metabase spenta di default con `profiles` (ADR-0041):
   [docs/superpowers/plans/metabase-optional-plan.md](docs/superpowers/plans/metabase-optional-plan.md).

Prossimo: push di `master` solo su istruzione dell'utente; 14.7.1 in produzione. F7 resta parcheggiata. Documentazione per il
repository pubblico (README, guide, diagrammi) mergiata e pushata su master il 2026-12-06.

**Fase precedente: `debt-sweep` (rientro del debito tecnico) CHIUSA, MERGIATA E PUSHATA; produzione a `0007`**
(2026-10-24; ADR-0036 logging · ADR-0037 `chat_sessions` AUTOINCREMENT; piano
[docs/superpowers/plans/debt-sweep-plan.md](docs/superpowers/plans/debt-sweep-plan.md), §11 "Esito").
Merge `--no-ff` `c3e9283` su `master`; **447 test + 2 skip**, `alembic heads` = `0007`, `phase`
`"14"` / `app.version` `0.1.0-phase14.1`. Il DB vivo è passato a `0007` (§9 eseguita: backup in
`data/archive/<file-backup>`, conteggi invariati, FK check vuoto). L'immagine
`personalportfolio-backend:pre-0007` (a `0006`) **resta** come rete di sicurezza: si rimuove solo dopo
un periodo di stabilità deciso dall'utente, mai d'iniziativa. Chiusi i debiti 1-6, 8-11, 16; aperti il 7
(replica Metabase) e 12-15, 17 (elenco in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) §"Debito tecnico
aperto"). Novità: `LOG_LEVEL` (env, fuori da `/settings`) con pavimento WARNING su 8 logger di terze
parti; `alembic/env.py` governa le FK per tutte le migration (`foreign_key_check` solo se nel run sono
state applicate migration). Prossimi passi dal "Prompt di ripresa" in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (caricamento dati mese per mese, F7 parcheggiata).

**Fase precedente: rimedio Drive (ADR-0035) MERGIATO in `master`** (`e40d381` + `f0e3f43`, `--no-ff`, non
pushato; **385 test + 2 skip**, `alembic heads` = `0006`, `phase` `"14"`). Il DB vivo è in caricamento mese
per mese da parte dell'utente; prossimi passi dal "Prompt di ripresa" in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Dettaglio del rimedio (ADR-0035, piano
[docs/superpowers/plans/drive-oauth-plan.md](docs/superpowers/plans/drive-oauth-plan.md)): la Service
Account è dismessa e sostituita da **OAuth utente** (refresh token, scope `drive.file`, cartella creata
dall'app, script `scripts/gdrive_oauth_setup.py` eseguito dall'utente sul proprio host). Esiti del probe
`sa_*` → `auth_*`; blacklist `GOOGLE_SA_KEY_PATH` → `GOOGLE_OAUTH_TOKEN_PATH`; hook pre-commit esteso
ai marcatori quotati dei token. T1-T8 su branch, **CP2 dal vivo superato il 2026-10-23** (probe `ok`,
upload su Drive, rotazione retention, probe `ok` dopo lo spostamento della cartella), review finale
Opus 5.5 fatta; **mergiato in `master` (`e40d381`), pushato; resta la revoca della vecchia chiave SA
(utente); l'avviso "app non verificata" non è comparso**; nessuna revision Alembic (`alembic heads` = `0006`). Stato del Blocco C sotto.

**Fase precedente: BLOCCO C CHIUSO, MERGIATO E PUSHATO; AMBIENTE RESETTATO A `0006` VUOTO** (F10 test
Drive · F14 storicità chat AI). Codice di C su `master` da `55e2b79`; T10 + fix della review finale con
`c18a86c` (2026-10-23, `--no-ff`); `origin/master` allineato (2026-10-23). Review finale whole-branch
(claude-opus-5-5): 0 Critical, 2 Important + 8 Minor, tutti corretti salvo M5 (debito 8). **347 test
verdi**, `alembic heads` = `0006`, gate arm64 GO. **Reset del 2026-10-23, su ok dell'utente**: DB
applicativo e replica rimossi, container ricostruiti (`build --no-cache`), `phase` `"14"`,
DB **vuoto a `0006`** (nessuna transazione, categoria, mappa categorie, impostazione). Il DB `0003`
precedente è archiviato in `data/archive/<file-backup>` (<conteggio> transazioni, conti e
categorie; gitignored; **non cancellare**). Prossimi passi, in ordine: (a) l'utente ricarica i dati mese
per mese; (b) rimedio Drive con ADR-0035 (OAuth utente, vedi sopra), senza toccare F4; (c) F7
Raspberry ancora parcheggiata. Ripartire dal "Prompt di ripresa" in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

**Blocco B chiuso e mergiato su `master`** (F11 manuale + F12 filtri/FTS5 + F13 dashboard).
Branch `f11-f12-f13-transactions` (T0-T16, CP1/CP1b/CP2 superati, review finale whole-branch con
0 Critical) mergiato con `ab9c360` il 2026-10-14, `--no-ff`, storia invariata. Post-merge su
`master`: **252 test backend verdi**, `alembic heads` = 1 riga (`0005`). **Gate arm64 GO
sull'immagine finale** (`pp-backend:arm64-verify`, HEAD `19ad2f7`): container di produzione su DB
vuoto scratch → alembic 0001→0005, `/health` 200 `phase:"13"`, `0.1.0-phase13` in OpenAPI,
`ENABLE_FTS5` presente; con `transactions_fts` assente l'avvio logga il warning e non crasha.
Ledger archiviato in `.superpowers/sdd-archive-blocco-b/`; dettaglio nel piano e nello spec del
blocco:
- spec: [docs/superpowers/specs/2026-07-25-f11-f12-f13-detail-spec.md](docs/superpowers/specs/2026-07-25-f11-f12-f13-detail-spec.md)
- piano: [docs/superpowers/plans/f11-f12-f13-implementation-plan.md](docs/superpowers/plans/f11-f12-f13-implementation-plan.md)
- ADR del blocco: ADR-0034 (restore porta il DB a head) + rettifiche ad ADR-0026/0028/0029/0030.
- Footgun da non reintrodurre: `_alembic_config()` in `backup.py` NON passa `alembic.ini` a
  `Config` (altrimenti `fileConfig(disable_existing_loggers=True)` silenzia i logger dell'app a
  ogni restore).

**Blocco A chiuso, mergiato e pushato su `origin/master`.** Branch `f8-f9-theme-settings` (T0-T14,
3/3 checkpoint, review finale whole-branch con 2 Important corretti) mergiato con `bcbdb18` il
2026-07-23. Audit visivo post-merge (`2b290ef`): grep colori hardcoded pulito, 8 pagine in
light+dark via browser reale, **1 difetto trovato e corretto** — `--warning-foreground` senza
variante `.dark` (contrasto 1.22:1 in `AiAssistant.tsx:61`), fissato a `38 92% 85%`. Fix successivo
(`37f93ac`): input illeggibili in dark segnalati dall'utente con screenshot, risolti con una regola
unica in `index.css @layer base` (`input:not(checkbox/radio/file), textarea, select ->
bg-background text-foreground`) invece di patchare i 7 siti uno per uno. `version`/`phase` → 9.

F0-F6 + F-DEBT completate (F6: query NL read-only `POST /ai/query` + pagina `/assistente-ai`,
ADR-0023, config `AI_PROVIDER`/`AI_API_KEY`/`AI_MODEL` — **mai** `GEMINI_API_KEY`, **mai**
`GOOGLE_API_KEY`).

**F7 ◐ parcheggiata in attesa hardware, non bloccante per F8+.** Preparazione completa e verificata
da desktop (branch `f7-raspberry-arm64`: gate arm64 PASS, compose unico con tuning universale per
Pi 4 4GB, runbook [docs/RASPBERRY-PI.md](docs/RASPBERRY-PI.md) pronto, ADR-0024/0025). Riprende solo
all'arrivo del Pi, con i punti aperti P1-P4 registrati in ARCHITECTURE.md.

**Roadmap F8-F14** (pianificata 2026-07-21, spec
[docs/superpowers/specs/2026-07-21-f8-f14-roadmap-design.md](docs/superpowers/specs/2026-07-21-f8-f14-roadmap-design.md),
ADR-0026 → ADR-0033):
- **Blocco A** (chiuso) `f8-f9-theme-settings` — F8 dark mode (token semantici CSS, Tailwind v3 `class`,
  chartConfig condiviso) · F9 endpoint `/settings` + pagina `/impostazioni` (tabella key/value,
  whitelist/blacklist) · ADR-0033 routing (pagina Backup → `/backup-restore`). Spec e piano di
  dettaglio approvati 2026-07-21.
- **Blocco B** (chiuso, `ab9c360`) `f11-f12-f13-transactions` — F11 `POST /transactions` manuale · F12 filtri avanzati e
  FTS5 · F13 dashboard aggiuntive. **Gate bloccante M12.0**: build arm64 + `PRAGMA compile_options`
  (`ENABLE_FTS5`) + virtual table fts5 di prova (mai `SELECT fts5_version()`: non esiste),
  eseguito **come primo task** (go/no-go) e ripetuto prima del merge (GO). Spec e piano di dettaglio
  approvati 2026-07-25; produce **ADR-0034** + rettifiche a 0026/0028/0029/0030.
- **Blocco C** (chiuso e mergiato: `55e2b79` + T10/fix `c18a86c`) `f10-f14-drive-chat` — F10 `POST /backup/gdrive-test` (probe write→read→delete) ·
  F14 storicità chat AI (`chat_sessions`/`chat_messages`, modello sempre read-only).

Ordine vincolante: **A prima di B**. C è indipendente funzionalmente, **non** nella catena Alembic.

## Sottoagenti di progetto (`.claude/agents/`)
Attivarli quando parte la fase relativa. Collegati alla skill superpower generale.
- **ingestion-agent** — parser My Finance, adapter un-pivot master, category mapper, dedup (F1/F2).
- **schema-agent** — modelli SQLAlchemy, Alembic revision, integrità schema (ogni fase che tocca il DB).
  Fatte: `settings` (F9, 0003), FTS5 `transactions_fts` + trigger (F12, 0005),
  `chat_sessions`/`chat_messages` (F14, 0006), `chat_sessions` AUTOINCREMENT (debt-sweep, 0007 =
  head sul branch). Numero e `down_revision` si fissano **al merge** — `alembic heads` deve dare una sola riga.
- **dashboard-agent** — Metabase, replica read-only atomica, dashboard/insight (F3). Esteso a F13:
  pannelli React complementari (saldo cumulato, cash flow, donut categorie, trend risparmio,
  confronto mese su mese, KPI), tutti su `chartConfig` condiviso. Metabase resta invariata.
- **backup-agent** — dump SQLite + export .xlsx, Google Drive OAuth utente, restore (F4). Esteso a
  F10: `POST /backup/gdrive-test` con probe write→read→delete, errori sanitizzati, cleanup
  best-effort (ADR-0031).
- **react-ui-agent** — frontend React+Vite+TS (TanStack Query, Tailwind/shadcn, Recharts), endpoint
  FastAPI read+write (`/transactions`, `/accounts`, `/insights`), affianca Metabase (F5). Esteso a
  F8-F13: sistema temi (token semantici, ThemeProvider, script anti-FOUC), pagina `/settings`, form
  di inserimento manuale, filtri avanzati con stato nell'URL, pannelli dashboard.
- **ai-agent** — layer AI: adapter provider-agnostico (unico adapter Gemini), tool registry
  **read-only**, loop tool-use manuale, `POST /ai/query`, service layer insights con filtri (F6,
  ADR-0023). Esteso a F14: persistenza conversazioni, finestra di contesto troncata **nell'adapter**,
  endpoint sessioni. **Il modello non deve mai poter scrivere sul DB**: la persistenza è scritta dal
  router, mai da un tool.
- **finance-agent** — pagina `/finanza`, perimetro Finance, contributo al risparmio, PAC, proiezioni
  deterministiche, payload AI (regole R1-R9 e formula D2 nel piano `finanza-obiettivi`).
- **docs-agent** — documenti, ADR, registro, fixture e testi meccanici (modello Haiku).
- **review-agent** — review in sola lettura di un diff salvato in scratch, Critical/Important/Minor con file:riga.
- Nota: nessun agente ha Bash: i comandi li esegue il thread principale.

## Comandi
```bash
# Avvio one-click (solo backend)
docker compose up -d
# Metabase: opzionale, spenta di default; si accende con il profilo
docker compose --profile metabase up -d
# Health backend
curl http://localhost:8000/health
# Migrazioni (dentro backend/)
alembic upgrade head
alembic revision -m "descrizione"   # ogni schema change
# Attivare il pre-commit hook (dopo clone)
git config core.hooksPath .githooks
```

## Struttura repo
```
backend/         FastAPI + Alembic + modelli
docs/            ARCHITECTURE.md · DECISIONS.md · SECURITY.md
.githooks/       pre-commit (secret scanner)
.claude/agents/  sottoagenti di progetto
data/ replica/ backups/ secrets/   volumi runtime (gitignored)
```

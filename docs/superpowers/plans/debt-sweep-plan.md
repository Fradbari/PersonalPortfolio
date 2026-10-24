# Piano `debt-sweep` — rientro del debito tecnico aperto (post Blocco B + post Blocco C)

- Branch: `debt-sweep` (da `master` = `7913512`)
- Data: 2026-10-24
- ADR prodotti: **ADR-0036** (logging), **ADR-0037** (`chat_sessions.id` AUTOINCREMENT)
- Metodo: `superpowers:subagent-driven-development`, review dopo ogni task
- Revision Alembic: **una**, `0007` (numero e `down_revision` si fissano **al merge**)

## 1. Contesto

Nessuna fase della roadmap è aperta. Restano i Minor rinviati dalle review finali del Blocco B e
del Blocco C, elencati in `docs/ARCHITECTURE.md` §"Debito tecnico aperto": punti **1-3** (Blocco B)
e **4, 6, 8, 9, 10, 11** (Blocco C). Ognuno ha già il rimedio scritto nella propria riga; nessuno è
stato chiuso perché ognuno richiede un task proprio.

Esiti attesi: un backup cestinato a mano non falsa più la retention Drive; i log INFO dell'app
diventano visibili in `docker logs` **senza** che il folder id finisca nei log di
`googleapiclient`; l'hook pre-commit non lascia più passare un file grande per SIGPIPE; lo script
OAuth non fa ripetere il consenso per un errore di path; gli id di sessione chat non si riusano;
tre difetti frontend (dialog non accessibile, errore di rete in inglese, dashboard che si svuota
tutta) spariscono.

**Esclusi per decisione**: replica Metabase dopo la cancellazione di chat (debito 7, scelta di
prodotto) · F7 Raspberry (attesa hardware).

## 2. Stato verificato (2026-10-23)

| Cosa | Valore letto |
|---|---|
| `master` | `7913512`, working tree pulito, nessun push pendente |
| `alembic heads` | `0006` (`backend/alembic/versions/0006_chat_sessions_messages.py`) |
| Suite | 385 test + 2 skip (POSIX-only) |
| `/health` | `phase: "14"`, `app.version = "0.1.0-phase14"` |

Corrisponde al prompt di ripresa: si procede.

Fatti accertati leggendo il codice, non dedotti:

- `backend/app/drive.py:259-265` — `list_backup_files` non filtra `trashed`; il folder id entra
  nella query senza l'escape che invece il probe fa (`drive.py:193`).
- `backend/app/main.py` — nessun `basicConfig`/`dictConfig` in tutto il backend: i logger `app.*`
  ereditano il root a WARNING.
- `backend/alembic/env.py:32-45` — Alembic costruisce il **proprio** engine con
  `engine_from_config(...)`: il listener `PRAGMA foreign_keys=ON` di `app/db.py:19` è legato
  all'engine dell'app e **non** si applica alle migration. Idem in `backend/tests/conftest.py`
  (`create_engine` nudo). Ricreare `chat_sessions` non cancella quindi a cascata `chat_messages`
  — da blindare comunque con un test, non da dare per scontato.
- `backend/tests/conftest.py` espone già `run_alembic_upgrade` / `run_alembic_downgrade` e la
  fixture `fts_engine` (DB su `tmp_path` migrato a head): è l'infrastruttura dei test di 0007.
- `frontend/package.json` ha già `@radix-ui/react-alert-dialog`, ma
  `frontend/src/components/TransactionForm.tsx:202-221` è un dialog scritto a mano con semantiche
  del backdrop deliberate (commento T10, review Important #2) → si tengono.
- `backend/requirements.txt:11` — `google-auth-httplib2==0.2.0`: è il pin da replicare, non da
  scegliere.
- `docker-compose.yml` usa `container_name: pp-backend` / `pp-metabase` fissi: uno stack parallelo
  richiede un override che li rinomini, altrimenti collide con quello di produzione.

## 3. Decisioni prese con l'utente

1. **Id sessione (debito 8)**: `0007` ricrea `chat_sessions` con `sqlite_autoincrement`;
   `sqlite_sequence` si semina da sola a `MAX(id)` copiando le righe. Il restore è coperto da
   ADR-0034 (`upgrade_schema_to_head()` fa girare 0007 sul file restaurato). **Limite dichiarato**:
   un id cancellato *prima* di un backup a 0006 resta riusabile dopo il restore di quel backup — un
   file 0006 non registra da nessuna parte il massimo storico. Accettato: il restore è già un
   rollback della cronologia chat. Un backup a 0007 porta invece `sqlite_sequence` dentro il file.
2. **Logging (debito 4)**: nuova `LOG_LEVEL` in `config.py` (default `INFO`), **fuori** dalla
   whitelist `/settings` (come `db_path`/`backup_dir`); pavimento WARNING non superabile sui logger
   di terze parti. Policy nuova → ADR-0036.
3. **Dialog (debito 1)**: hardening manuale, niente migrazione a Radix.
4. **phase/version**: `phase` resta `"14"`, `app.version` → `"0.1.0-phase14.1"`.

## 4. Regola di sicurezza operativa (vale per tutto il branch)

> **Lo stack di produzione non si ricostruisce mai da questo branch.** `data/portfolio.db` è il DB
> vivo, in caricamento mese per mese: un `docker compose up -d --build` dal branch applicherebbe
> `0007` al DB vivo all'avvio del container (`Dockerfile:27`), senza che nessuno l'abbia chiesto.

Ogni verifica che richiede un container gira su uno **stack separato**:

```bash
# 1. copia del DB vivo in scratch, connessione read-only (mai una copia di file: WAL)
#    scripts di appoggio in scratch, eseguiti con: python -I <script>
#    sqlite3.connect(f"file:{src}?mode=ro", uri=True).backup(sqlite3.connect(dst))
# 2. override in scratch: container_name pp-debt-*, porte 8001/3001, volumi sulla dir scratch
docker compose -p pp-debt -f docker-compose.yml -f <scratch>/docker-compose.debt.yml up -d --build backend
# 3. a fine verifica
docker compose -p pp-debt -f docker-compose.yml -f <scratch>/docker-compose.debt.yml down
```

Metabase non si avvia (`up -d backend` da solo: `depends_on` punta da metabase a backend, non il
contrario). I path dei volumi nell'override sono **assoluti**: compose risolve i path relativi
rispetto alla directory del primo `-f`.

Il DB vivo passa a `0007` **solo dopo il merge**, nel passo post-merge del §9.

## 5. Task — backend

### T0 — Branch e documenti [main] ✔ fatto

Branch `debt-sweep` da `master`; ADR-0036 e ADR-0037 in `docs/DECISIONS.md`; questo piano. Commit
**solo docs**, nessun push.

### T1 — Retention Drive: `trashed = false` + escape del folder id [backup-agent]

Debito 9. File: `backend/app/drive.py` (`list_backup_files`), test in `backend/tests/test_drive.py`.

- Query: `name contains '<BACKUP_PREFIX>' and trashed = false`; il ramo cartella usa lo stesso
  escape del probe (`folder_id.replace("'", "\\'")`, `drive.py:193`) — estrarre un helper privato
  `_quote(value)` usato da **entrambi** i punti, invece di duplicare la stringa.
- Rosso→verde 1: fake service che restituisce un file cestinato → oggi conta nella retention; dopo
  il fix `apply_drive_retention` non lo vede e non cancella una coppia viva di troppo.
- Rosso→verde 2: folder id contenente un apice → la `q` prodotta è quella attesa (asserire sulla
  stringa passata al fake, non sul risultato).

### T2 — Logging applicativo [main + backup-agent]

Debito 4. File nuovo `backend/app/logging_config.py` con `configure_logging(level: str | None =
None)`, chiamato a livello di modulo in `backend/app/main.py` subito dopo gli import;
`log_level: str = "INFO"` in `backend/app/config.py`.

- `logging.basicConfig(level=..., stream=sys.stdout, format=...)` — uvicorn configura i **suoi**
  logger con `disable_existing_loggers: False` e non tocca il root: la chiamata all'import dell'app
  resta effettiva.
- **Validazione**: un `LOG_LEVEL` non riconosciuto (`"verbose"`, `""`, `"12"`) non solleva: si
  ricade su `INFO` e si emette un `warning` che nomina il valore rifiutato.
- **Pavimento duro a WARNING**, non superabile da `LOG_LEVEL`:
  `googleapiclient`, `googleapiclient.discovery`, `httplib2`, `google_auth_httplib2`,
  `google.auth`, `urllib3`. Implementato come
  `logging.getLogger(name).setLevel(max(level, logging.WARNING))`.
- Rosso→verde: con `LOG_LEVEL=DEBUG`, un `logging.getLogger("googleapiclient.discovery").debug()`
  contenente un folder id sentinella **non** produce record (`caplog` vuoto, **senza**
  `caplog.set_level` su quel logger), mentre un `logger.info()` di `app.*` sì. Un test per ogni
  logger del pavimento, parametrizzato.
- **Fixture di isolamento** (in `backend/tests/conftest.py`): salva e ripristina i livelli dei
  logger toccati e gli handler del root tra un test e l'altro — `configure_logging` è globale e
  senza ripristino inquinerebbe l'ordine dei test.
- Non toccare `_alembic_config()` in `backend/app/backup.py`: continua a **non** passare
  `alembic.ini`, altrimenti `fileConfig(disable_existing_loggers=True)` spegnerebbe proprio questa
  configurazione a ogni restore (footgun già documentato).
- Verifica e2e: **sullo stack separato** del §4 — `docker logs pp-debt-backend` mostra l'INFO del
  rebuild FTS all'avvio (oggi invisibile) e **non** contiene il folder id.

### T3 — Hook pre-commit e SIGPIPE [main]

Debito 10. File: `.githooks/pre-commit`; test nuovo `backend/tests/test_precommit_hook.py`.

- `grep -Eq "$patterns" <(git show ":$file")` al posto della pipe (shebang già `bash`): con
  `set -o pipefail` un `git show` ucciso da SIGPIPE restituisce 141 e il file **non** viene
  bloccato.
- Rosso→verde: test pytest che crea un repo git in `tmp_path`, ci copia l'hook, mette in stage un
  file > 64 KB con `"refresh_token"` nelle prime righe e lancia `bash .githooks/pre-commit`
  → exit code 1 e il nome del file nell'output. Un secondo caso: file legittimo → exit 0.
  `pytest.mark.skipif` se `shutil.which("bash")` o `shutil.which("git")` è `None` (stessa classe
  dei 2 skip POSIX-only già presenti).

### T4 — Script OAuth, minor rimandati [backup-agent]

Debito 11. File: `scripts/gdrive_oauth_setup.py`, `scripts/requirements-oauth.txt`, test in
`backend/tests/test_oauth_setup_script.py`.

- Pre-check **prima** del consenso: `os.path.isdir(os.path.dirname(os.path.abspath(args.out)))`,
  altrimenti errore e uscita (oggi il consenso andrebbe ripetuto).
- Guardia `os.path.abspath(args.out) == os.path.abspath(args.client_secrets)` → errore **anche**
  con `--force` (oggi `--force` sovrascriverebbe il JSON del client).
- `run_local_server(..., timeout_seconds=300)` **con ramo di errore dedicato**: `TimeoutError` /
  `socket.timeout` → rc 1 e messaggio che nomina la scadenza ("nessuna risposta entro N secondi:
  riprova"), nessun token né path completo in output. Resta il `except Exception` generico per il
  resto.
- `google-auth-httplib2==0.2.0` in `requirements-oauth.txt` — valore **letto da**
  `backend/requirements.txt:11`, non scelto.
- Rosso→verde: quattro test su `main([...])` con un `build_flow` fake — directory inesistente e
  `--out == --client-secrets` ritornano 1 **senza** che il flow venga mai costruito; il caso
  timeout ritorna 1 con il messaggio giusto e stdout privo di token; un test asserisce che
  `timeout_seconds` sia davvero passato a `run_local_server`.

### T5 — Revision 0007: `chat_sessions` con AUTOINCREMENT [schema-agent + ai-agent]

Debito 8. File: `backend/alembic/versions/0007_chat_sessions_autoincrement.py` (numero e
`down_revision` **al merge**), `backend/app/models.py` (`__table_args__ = {"sqlite_autoincrement":
True}` su `ChatSession`), test nuovo `backend/tests/test_chat_session_ids.py`.

- `op.batch_alter_table("chat_sessions", recreate="always", table_kwargs={"sqlite_autoincrement":
  True})`: ricrea **solo** `chat_sessions`. **Deroga esplicita** alla regola "nessun
  `batch_alter_table`" nata con 0005/0006 (motivata e circoscritta in ADR-0037): `transactions` e i
  3 trigger FTS non vengono sfiorati.
- `downgrade()`: stessa batch senza il kwarg.
- Rosso→verde 1: su `fts_engine`, 3 sessioni, cancellare la terza, crearne una nuova → id `4`, non
  `3`.
- Rosso→verde 2 (restore): DB scratch migrato a `0006` con sessioni **e** messaggi, poi
  `upgrade head` → tutte le righe di `chat_messages` ancora presenti; `PRAGMA
  foreign_key_list(chat_messages)` punta ancora a `chat_sessions`; `PRAGMA foreign_key_check`
  **vuoto**; `PRAGMA integrity_check` = `ok`; `sqlite_sequence` = `MAX(id)`; una sessione cancellata
  **dopo** l'upgrade non viene riusata.
- Rosso→verde 3 (non-regressione di schema): l'insieme di trigger e indici di `chat_sessions` letto
  da `sqlite_master` è **identico** prima e dopo l'upgrade.
- Rosso→verde 4 (canary FTS): dopo `upgrade head` i 3 trigger esistono ancora e un
  INSERT/UPDATE/DELETE su `transactions` si riflette in `transactions_fts` — stesso criterio di
  `test_fts_triggers.py`, che resta **intatto** (è un canary, non si inverte).

## 6. CP1 — checkpoint umano dopo il backend

Il main presenta, con output reale: suite completa verde; `alembic heads` = una sola riga;
`upgrade head` + `downgrade` fino a `0002` su DB scratch con i 3 trigger FTS ricreati; output del
test dell'hook. Si prosegue solo con l'ok dell'utente.

## 7. Task — frontend

### T6 — Dialog accessibile [react-ui-agent]

Debito 1. File: `frontend/src/components/TransactionForm.tsx`.

- `useRef` sul pannello + `useEffect` all'apertura: focus su `#txn-date`.
- `onKeyDown` `Escape` sul contenitore → `setOpen(false)` (stessa semantica del backdrop: **non**
  `closeAndReset`; il commento alle righe 204-213 resta valido e va esteso a Escape).
- Focus restore: salvare `document.activeElement` all'apertura e rimetterci il focus alla chiusura,
  così `aria-modal="true"` smette di mentire.
- Focus trap su `Tab`/`Shift+Tab` dentro il pannello.
- Nessun `history.pushState`/`location.hash` (criterio T10 invariato).

### T7 — Errore di rete in italiano [react-ui-agent]

Debito 2. File: `frontend/src/lib/api.ts`.

- `fetch` dentro `try/catch` in `request()` **e** in `uploadFile()`. Si converte **solo**
  `TypeError` (il "Failed to fetch" nativo) in `new ApiError(0, "Impossibile contattare il
  server…")`. Qualunque altro errore — in particolare `AbortError` (`DOMException`) da un
  `AbortSignal` — viene **rilanciato invariato**: trasformarlo in un errore di rete mostrerebbe un
  messaggio falso su un annullamento voluto.
- Verificare i consumer che leggono `.status`: `AiAssistant.tsx` (404), `TransactionForm.tsx` (409,
  via `instanceof ApiError`). `status = 0` è **falsy**: controllare che nessun consumer usi
  `if (err.status)` come test di "è un ApiError" — in tal caso passare a `instanceof`.

### T8 — Dashboard che non si svuota [react-ui-agent]

Debito 3. File: `frontend/src/pages/Dashboard.tsx`.

- Togliere `insightsLoading` dal gate di caricamento globale e `insightsError` da quello di errore
  (righe 73-76): i sei pannelli di `/insights/panels` si disaccoppiano.
- `BalanceByAccountPanel` prende il proprio stato: caricamento / messaggio di errore **dentro** il
  pannello. Un `GET /insights` fallito degrada solo quella card.

### T9 — TODO `vite.config.ts` [react-ui-agent]

Debito 6. File: `frontend/vite.config.ts` — il `bypass` del proxy `/backup` confronta il
**pathname** (`(req.url ?? '').split('?')[0] === '/backup-restore'`), non l'URL intero; rimuovere il
`TODO(Blocco-C)`.

## 8. CP2 — checkpoint umano dopo il frontend

**Sullo stack separato del §4** (`pp-debt`, porta 8001, DB = copia scratch del vivo), mai sullo
stack di produzione. Verifica visiva in **light e dark**:

1. dialog con la sola tastiera: focus iniziale, `Tab` che non esce, `Escape` che chiude senza
   azzerare, focus che torna sul pulsante "Nuova transazione";
2. backend fermo → messaggio di rete **in italiano**;
3. `/insights` in errore → degrada solo "Saldo per conto", i sei pannelli restano;
4. reload diretto su `/backup-restore?x=1` dal dev server Vite;
5. console pulita.

## 9. T10 — Chiusura, review finale, gate

### T10 — Chiusura [main]

`app.version` → `"0.1.0-phase14.1"` (`phase` invariata a `"14"`);
`backend/tests/test_health_version.py` aggiornato **sulla sola `version`**; `docs/ARCHITECTURE.md`
(righe di debito 1-3, 4, 6, 8, 9, 10, 11 chiuse, tabella fasi, prompt di ripresa) e `CLAUDE.md`
(fase corrente) allineati.

### Review finale

Whole-branch su `git diff master...HEAD`, con il tool `Agent` e **`model: "opus"`**
(claude-opus-5-5) dichiarato nel report. Prescrizioni esplicite al reviewer, oltre al giro
normale:

- **regola 7 sui log**: nessun percorso di codice può far scendere sotto WARNING i logger del
  pavimento, nemmeno con `LOG_LEVEL=DEBUG`;
- **deroga `batch_alter_table`**: ammessa solo in `0007` e solo su `chat_sessions`;
- **integrità delle FK** dopo la ricreazione della tabella;
- **`AbortError`** non deve essere convertito in `ApiError` da `api.ts`.

### Gate finali

1. Suite pytest completa verde (385 + nuovi). I test preesistenti **invariati**, con **una sola
   eccezione ammessa**: `backend/tests/test_health_version.py`, limitatamente all'asserzione su
   `version` (`phase` resta `"14"` e la sua asserzione non si tocca).
2. `alembic heads` = **una sola** riga (`0007`); `upgrade head` + `downgrade` fino a `0002` su DB
   scratch; 3 trigger FTS presenti dopo l'upgrade.
3. `npm run build` (include `tsc -b`) pulito.
4. `git add -A`, poi `git grep -i patrimon -- '*.py' '*.ts' '*.tsx'` → nessun match (codice **e**
   test; `git add -A` prima, altrimenti i file non tracciati sfuggono — difetto già visto in F13).
5. `git grep -E "GOOGLE_API_KEY|GEMINI_API_KEY"` → ogni occorrenza deve stare in un **divieto**
   (CLAUDE.md, ADR); nessuna in codice, test o configurazione.
6. Hook pre-commit: il test di T3 verde.
7. **Gate arm64 sull'immagine finale** (lo schema cambia): build `linux/arm64`, **DB vuoto
   scratch**, `alembic 0001→0007`, `/health` `phase:"14"`, `0.1.0-phase14.1` in `/openapi.json`,
   `PRAGMA compile_options` con `ENABLE_FTS5` + virtual table fts5 di prova (**mai**
   `SELECT fts5_version()`: non esiste).
8. `docker compose config` valido.

### Merge e passo post-merge sul DB vivo

Merge `--no-ff` su `master` solo con l'ok dell'utente; nessun push salvo richiesta esplicita.

**Il DB vivo passa a `0007` solo dopo il merge**, in questa sequenza e **solo su ok dell'utente**:

1. backup preventivo dallo stack di produzione ancora a `0006` (`POST /backup`, verificare
   `drive_uploaded` e la coppia `.db`/`.xlsx` in `backups/`);
2. `docker compose down`;
3. `docker compose up -d --build` → il `CMD` applica `alembic upgrade head` = `0007`;
4. verifica in sola lettura: `/health` `phase:"14"`, `version` `0.1.0-phase14.1`, `alembic current`
   = `0007`, `PRAGMA integrity_check` = `ok`, conteggio transazioni invariato, cronologia chat
   invariata.

Se qualcosa non torna: restore dal backup del passo 1 (che riporta il file a `0006`, poi
`upgrade_schema_to_head()` lo riallinea, ADR-0034).

## 10. Vincoli

`.env`, `.env.example` e `secrets/`: mai letti, scritti o nominati dagli agenti. CLI docker
(niente MCP). I subagent non hanno shell: test, build e gate li esegue il main. Test e migration
**solo** su DB scratch; sul DB vivo solo letture read-only. Niente heredoc: `Write`/`Edit`.
Dubbi → STOP e chiedi.

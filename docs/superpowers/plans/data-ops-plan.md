# Piano `data-ops` — Blocco 1: azzeramento, cancellazione di un mese, merge ed eliminazione conti

- Branch: `data-ops`, da `master` (`103d239` + il commit docs della sessione di piano del 2026-11-25)
- Data: 2026-11-25
- ADR: **ADR-0038** (operazioni distruttive, regola 7 estesa ai path interni) e **ADR-0039** (conti:
  alias, merge, eliminazione, dedup per famiglia di hash). Nascono `Proposed` nella sessione di piano
  e passano ad `Accepted` in T14, dopo la review finale
- Metodo: `superpowers:subagent-driven-development`, review dopo ogni task
- Revision Alembic: **una**, `account_aliases` (attesa `0008`; numero e `down_revision` si fissano
  **al merge**, `alembic heads` = una sola riga). Contiene la tabella **e 4 trigger** (ADR-0039 p.1-2,
  aggiunti da T4b alla revision di T2: nessun DB persistente è a `0008`, verificato prima di
  toccarla)
- `phase` resta `"14"`, `app.version` → `"0.1.0-phase14.2"`
- Debiti assorbiti: **7**, **12**, **15**. Esclusi: 13, 14 (UI non correlata), 17 (la revision nuova non
  usa `batch_alter_table`, quindi nessuna guardia nuova)
- **Revisione del 2026-11-26** (risposta al report EXEC 1, M1): due task nuovi dopo T4, **T4c**
  (istante dei turni di chat, ADR-0032) e **T4b** (sezione di scrittura serializzata e trigger,
  ADR-0038 p.6, ADR-0039 p.1-2). Si eseguono nell'ordine T4c → T4b → review opus → STOP prima di
  T5. T4c va per primo: toglie i test instabili e rende la suite un gate affidabile per T4b

## 1. Contesto

L'utente carica i dati mese per mese. Mancano tre strumenti, tutti dall'app:

- **R1 — azzeramento**: ripartire da zero senza ricostruire il container. Il reset del 2026-10-23 fatto
  a mano ha perso impostazioni e chat e ha azzerato `sqlite_sequence`, cioè il riuso di id che
  ADR-0037 vieta;
- **R2 — cancellazione di un mese**: togliere un mese caricato male e ricaricarlo;
- **R3 — conti**: unire due conti che sono lo stesso conto reale ed eliminare un conto vuoto. Caso
  reale sul DB vivo: `principale` (storico) e `Principale` (My Finance).

Tre debiti aperti toccano la stessa superficie e si chiudono qui: **7** (replica non rigenerata dopo
la cancellazione di chat), **15** (path interni nelle risposte HTTP), **12** (dialog a 375 px).

## 2. Stato verificato (letto il 2026-11-25)

| Cosa | Valore letto |
|---|---|
| `master` | `103d239` + commit docs del piano, 2 commit avanti a `origin/master`, non pushati |
| `alembic heads` | `0007` |
| Suite | 447 test + 2 skip |
| `/health` | `phase: "14"`, `app.version = "0.1.0-phase14.1"` |
| DB vivo (query di sola lettura autorizzata dall'utente) | 3 conti: `principale` 331 transazioni (master sheet, gen-giu 2026, `display_name` "Principale"), `Principale` 233 (My Finance, lug-ott 2026), `Finance` 11 (My Finance, lug-ott 2026); nessuna transazione orfana |

Il prompt di avvio EXEC (§11) chiede di riconfermare le prime quattro righe prima di T1. Se non
corrispondono: STOP.

Fatti accertati leggendo il codice, non dedotti:

- **Hash**: `compute_hash_dedup(date, amount, category_raw, account_raw, type_)` in
  `backend/app/ingestion/reconciliation.py:15`; `get_or_create_account` in `reconciliation.py:49`.
  `compute_hash_dedup` è chiamata solo in `imports.py:50`, `imports.py:146` e `transactions.py:143`:
  nessun codice ricalcola l'hash di una riga esistente.
- **Import My Finance** (`backend/app/routers/imports.py`): hash sul nome raw l.49-52; una sola query
  `.in_()` l.55-59; controllo duplicato l.78; `get_or_create_account(account_raw)` l.92-95;
  `account=account_raw` l.105; dedup interno al file con `existing_hashes.add(row_hash)` l.116;
  refresh replica l.122-125 con guardia `(OSError, sqlite3.Error)`.
- **Import storico**: `_ingest_master_sheet_rows` (l.136) ripete lo schema a l.146, 153, 171, 187,
  198, 206; refresh l.308. Il dry-run (l.249-281) gira su un DB effimero vuoto: non cambia.
- **Nessun test del router di import** esiste oggi. T3 crea l'infrastruttura: monkeypatch di
  `app.routers.imports.parse_my_finance_xlsx` (ritorna `(rows, skipped)`, chiavi di riga `date`,
  `amount`, `currency`, `type`, `category_raw`, `account_raw`, `comment`, `tag`),
  `app.routers.imports.parse_master_sheet_xlsx` (ritorna `{"rows", "skipped", "monthly_reference"}`)
  e `app.routers.imports.refresh_read_only_replica` (importata per nome, l.23).
- **`POST /transactions`** (`backend/app/routers/transactions.py`): hash base l.143 su
  `body.account`; gemella l.145-147 con `scalar_one_or_none()` su un hash solo; invariante l.176-177
  ("l'importer deve poter continuare a trovarla con `.in_()`"); `get_or_create_account(body.account)`
  l.182 e l.216; percorso di corsa l.194-196; `#n` l.210 via `_next_free_ordinal` (l.92). Filtro del
  mese di `GET /transactions` l.256-257: `func.strftime("%Y-%m", Transaction.date) == year_month`.
- **Conti** (`backend/app/routers/accounts.py`): `GET /accounts` l.17-20 (body asserito per intero da
  `test_accounts.py:53`), `PATCH /accounts/{id}` l.27-40. Nessun merge, nessuna eliminazione.
  `transactions.account` è una `String` senza FK (`models.py:105`).
- **Backup** (`backend/app/backup.py`): `TIMESTAMP_FMT` al secondo (l.25); `_timestamped_paths`
  (l.83-87) non controlla se la coppia esiste già, quindi due backup nello stesso secondo scrivono
  sugli stessi file e il secondo sovrascrive il primo. `create_backup(engine, source_db_path,
  dest_dir)` l.90-95 ritorna `BackupResult(db_path, xlsx_path, row_count, timestamp)`. Il restore
  solleva `FileNotFoundError(f"Backup non trovato: {backup_db_path}")` (l.130).
- **Router backup** (`backend/app/routers/backup.py`): `_restore_lock` l.45, usato a l.242;
  `run_backup` l.91; `_drive_and_retention` restituisce `db_path`/`xlsx_path` (l.177-185); 404 del
  restore con `detail=str(exc)` (l.246), cioè con il path completo; refresh l.273.
- **Replica**: `refresh_read_only_replica` in `backend/app/db.py:40`. Nessun test la chiama
  direttamente; `test_backup_router.py:46` la neutralizza solo nel router backup.
- **Chat** (`backend/app/routers/ai.py`): `DELETE /ai/sessions/{id}` l.209-216 e `DELETE /ai/sessions`
  l.223-236 committano senza refresh (debito 7). Il secondo usa `body: X | None = Body(default=None)`
  e `confirm is not True` → 400: è il pattern di conferma da riusare.
- **`/health`** (`backend/app/main.py:104-107`) restituisce `db_path`; `settings` (import a l.13) è
  usato solo lì. `version` a l.92; `SPA_ROUTES` l.117-128 (contiene `/conti` e `/backup-restore`,
  nessuna route inizia per `/data`).
- **Frontend**: `frontend/vite.config.ts` ha `PROXY_TARGET` (l.10) e le chiavi del proxy a l.19-50;
  `/data` manca. `frontend/src/components/ui/alert-dialog.tsx` (Radix condiviso): il Content non ha
  altezza massima né scroll, quindi a 375 px un dialog lungo esce dallo schermo.
- **Test che dipendono dalla head** (cambiano con la revision nuova, solo nel valore):
  `test_chat_session_ids.py:396` (`upgrade_schema_to_head() == 1`), l.401, 430, 456 (`== "0007"`);
  `test_backup_router.py:236` (`migrations_applied == 5`). `test_chat_schema.py` scende a `0005` e
  risale a head: passa senza modifiche.
- **FTS5**: il tokenizer non distingue le maiuscole, quindi `principale` e `Principale` sono lo
  stesso token. I test FTS del merge usano nomi che differiscono **oltre** le maiuscole.
- **Engine dei test**: gli engine in-memory con `create_all` non hanno i trigger FTS né
  `PRAGMA foreign_keys`. I test di FTS, `sqlite_sequence` e `alembic_version` usano `fts_engine`
  (`conftest.py:157`, file su `tmp_path` migrato a head); quelli sull'ordine delle FK usano un engine
  con `PRAGMA foreign_keys=ON` acceso da listener.

## 3. Decisioni finali (STOP 1 e Fase B, 2026-11-25)

1. **R1 — azzeramento**: cancella `transactions`, `import_batches`, `category_map`,
   `category_pending`, `categories`. **Conserva** `accounts` (nome e `display_name`),
   `account_aliases`, `settings`, `chat_sessions`/`chat_messages`. Conferma: dialog in cui si digita
   `AZZERA`. Mai toccati: DDL, `alembic_version`, `sqlite_sequence`.
2. **R2 — mese**: tutte le transazioni del mese di calendario (ogni tipo, ogni origine), stesso filtro
   `strftime('%Y-%m')` di `GET /transactions`. Anteprima con i conteggi per tipo e per origine, poi
   due click. `expected_count` diverso dal totale corrente → 409.
3. **R3 — conti**: tabella `account_aliases` (una revision, solo `create_table`). Merge =
   `UPDATE transactions.account` al nome del target + registrazione dell'alias; `hash_dedup` intatto.
   Nome raw → canonico prima di `get_or_create_account`. **Dedup per famiglia di hash** (scelta
   dell'utente). Si elimina solo un conto vuoto (409 altrimenti). Rinomina = `display_name`.
   Endpoint `POST /accounts/{id}/merge {target_id, confirm}`, `DELETE /accounts/{id} {confirm}`,
   `GET /accounts/overview`; UI in `/conti`.
4. **Comune** (ADR-0038): `confirm: true` obbligatorio; backup locale preventivo (fallito = 500 e
   nessuna modifica); lock di manutenzione condiviso con il restore; una transazione; replica
   rigenerata best-effort; risposte con soli conteggi e `backup_timestamp`.
5. **Debiti**: 7 (refresh replica dopo le due `DELETE` delle chat); 15 (regola 7 estesa ai path:
   `POST /backup` restituisce `timestamp` al posto dei path, `/health` solo `status` e `phase`, 404
   del restore con messaggio fisso); 12 (`TransactionForm` a 375 px, e i dialog distruttivi nuovi
   funzionano a 375 px).
6. **Proxy Vite**: chiave `/data` aggiunta, con un test di non-collisione rispetto a `SPA_ROUTES`
   (ADR-0033).

## 4. Regola di sicurezza operativa (vale per tutto il branch)

> **Lo stack di produzione non si ricostruisce mai da questo branch.** `data/portfolio.db` è il DB
> vivo, in caricamento mese per mese: un `docker compose up -d --build` dal branch applicherebbe la
> revision nuova al DB vivo all'avvio del container, senza che nessuno l'abbia chiesto.

Ogni verifica che richiede un container gira sullo **stack separato `pp-dataops`**: stesso modello
di `pp-debt` (piano `debt-sweep` §4), cambia solo il nome.

**Directory `<scratch>`**: temporanea, **fuori dal repo e fuori da qualunque cartella sincronizzata da
OneDrive** (debito 18: la copia del DB vivo non deve finire sul tenant aziendale), per esempio sotto
la directory temporanea dell'utente. Path assoluto annotato nel ledger; si cancella a fine blocco
(T14), insieme al `down -v` dello stack.

**DB vivo**: l'unico accesso prima del merge è la **copia in sola lettura del passo 2**, eseguita
**solo dopo l'ok esplicito dell'utente, chiesto prima del passo 2**. Senza ok: STOP.

**Contenuto obbligatorio dell'override** (`<scratch>/docker-compose.dataops.yml`, path dei volumi
**assoluti**):

- `image: personal-portfolio-backend:dataops`: tag distinto, mai `personalportfolio-backend:*`;
- `container_name: pp-dataops-backend`;
- `ports: !override ["8001:8000"]`, **con** `!override` (senza, le liste `ports` si sommano e lo stack
  di prova pubblicherebbe anche `8000`). Compose ≥ 2.24 richiesta: se è più vecchia, STOP;
- **controllo obbligatorio prima di `up`**: le porte del backend estratte da `config` devono essere
  **solo** `8001`; se compare `8000`, STOP. Si estraggono solo le porte (passo 3): il `config`
  completo stamperebbe anche le variabili d'ambiente risolte da `env_file`;
- volumi su directory di scratch: DB, replica e **backups** (mai `./backups` reale: i backup
  preventivi di R1/R2/R3 provati sullo stack finiscono nella scratch);
- **Drive disattivato**: la variabile d'ambiente del token OAuth a stringa vuota (il nome sta in
  `config.py`, nessun path nel file);
- **`AI_PROVIDER` vuoto**;
- **`backup_on_startup=false` scritto nella copia del DB** (ADR-0027 p.3: DB > env), prima di avviare.

```bash
# 1. id dell'immagine di produzione PRIMA di qualunque build (si riasserisce come ultimo gate)
docker image inspect personalportfolio-backend:latest --format '{{.Id}}'
# 2. SOLO DOPO L'OK ESPLICITO DELL'UTENTE (chiesto prima di questo passo):
#    copia in sola lettura del DB vivo, DENTRO il container di produzione, mai dall'host
docker exec pp-backend python -c "import sqlite3; s=sqlite3.connect('/data/portfolio.db'); d=sqlite3.connect('/tmp/pp-dataops-copy.db'); s.backup(d); d.close(); s.close()"
docker cp pp-backend:/tmp/pp-dataops-copy.db <scratch>/data/portfolio.db
docker exec pp-backend rm /tmp/pp-dataops-copy.db
# 3. controllo obbligatorio: solo 8001 pubblicata (solo il campo ports, mai il config completo)
docker compose -p pp-dataops -f docker-compose.yml -f <scratch>/docker-compose.dataops.yml config --format json | python -c "import json,sys; print(json.load(sys.stdin)['services']['backend']['ports'])"
# 4. stack separato, solo il backend
docker compose -p pp-dataops -f docker-compose.yml -f <scratch>/docker-compose.dataops.yml up -d --build backend
# 5. a fine verifica
docker compose -p pp-dataops -f docker-compose.yml -f <scratch>/docker-compose.dataops.yml down
```

La copia si fa dentro il container perché `data/` è un bind mount e il DB è in WAL: lock e `-shm` non
sono coerenti fra l'host Windows e la VM di Docker Desktop (motivazione completa nel piano
`debt-sweep` §4). Sulla copia, prima di usarla: `PRAGMA integrity_check` = `ok`. Metabase non si
avvia (`up -d backend` basta).

Il DB vivo passa alla revision nuova **solo dopo il merge**, nel passo post-merge del §9.

## 5. Task — backend

Per ogni task: il subagent scrive codice e test, il main esegue il comando di verifica e registra
l'output nel ledger. I test preesistenti non si toccano, salvo le eccezioni dichiarate qui sotto e
riepilogate nel gate 1 (§9).

### T0 — Branch e verifiche di partenza [main]

`git switch -c data-ops`. Registrare nel ledger l'id dell'immagine di produzione (§4, passo 1).

Verifica: `git status --short` vuoto; `cd backend && python -m pytest -q` → `447 passed, 2 skipped`;
`cd backend && alembic heads` → una riga, `0007 (head)`.

### T1 — Infrastruttura comune: `app/maintenance.py` [backup-agent]

ADR-0038 p.5-8. File: nuovo `backend/app/maintenance.py`; `backend/app/routers/backup.py`;
`backend/app/backup.py`; `backend/tests/conftest.py` (solo aggiunte); nuovo
`backend/tests/test_maintenance.py`.

- `lock = threading.Lock()`: unico lock di manutenzione. `routers/backup.py` elimina `_restore_lock`
  (l.45) e a l.242 usa `with maintenance.lock:`. Tutti i chiamanti accedono a `maintenance.lock` come
  attributo del modulo, così un test può sostituirlo con uno spy. **Dopo T4b** `lock` resta in
  `maintenance.py` ma **nessun router lo prende più**: si passa da `maintenance.writer(session)` e
  `maintenance.exclusive()` (ADR-0038 p.6); gli spy dei test nati nel branch diventano spy sul
  metodo `acquire(timeout=...)` del lock.
- `pre_operation_backup(session) -> str`: chiama
  `create_backup(session.get_bind(), settings.db_path, settings.backup_dir)` e ritorna il `timestamp`.
  **Niente** Drive, retention o `_record_last_backup`. Qualunque eccezione → log con
  `logger.exception` (il path resta nel log, perimetro ADR-0036) e
  `HTTPException(500, "Backup preventivo non riuscito: operazione annullata.")`.
- **Guardia sullo stesso secondo**, in `backup._timestamped_paths`: se **almeno uno** dei due file
  `.db`/`.xlsx` con il timestamp corrente esiste già (OR, non AND: un file orfano di un backup
  interrotto dopo il dump conta come occupato e non si sovrascrive; R-02), attende il secondo
  successivo (al più 3 tentativi, poi errore). Non va "corretto" in AND.
  Sta lì e non nell'helper perché è il solo punto in cui si sceglie il timestamp: protegge anche il
  backup preventivo di un'operazione dalla sovrascrittura da parte di quella successiva.
- `refresh_replica_best_effort()`: chiama `db.refresh_read_only_replica()` **come attributo del
  modulo** `app.db`; cattura `(OSError, sqlite3.Error, SQLAlchemyError)` e logga un warning, stesso
  testo di `imports.py:181`. `SQLAlchemyError` è il ruling di T1 (ADR-0038 p.7: il fallimento
  finisce solo nel log; `engine.connect()` solleva `sqlalchemy.exc.OperationalError`, non
  `sqlite3.Error`). Gli stessi due `except` stretti in `imports.py` sono R-23 (T10b).
- `conftest.py`: fixture **autouse** che sostituisce `app.db.refresh_read_only_replica` con un
  no-op, così nessun test copia il DB reale sulla replica reale (verificato: nessun test chiama oggi
  la funzione vera). Fixture **non** autouse `fake_backup`, che sostituisce
  `app.maintenance.create_backup` con un finto che ritorna un `BackupResult` con timestamp fisso.

Test (`test_maintenance.py`):

- backup reale su un DB file in `tmp_path` (`settings.db_path`/`backup_dir` via monkeypatch
  sull'istanza): ritorna il timestamp e la coppia esiste;
- `create_backup` che solleva → 500 con il messaggio fisso, nessun path nel `detail`;
- guardia sullo stesso secondo: `datetime` di `app.backup` sostituito da un finto che restituisce
  T, T, T+1 s; coppia T già presente; `sleep` a no-op → timestamp T+1 e coppia T intatta (stessa
  dimensione e `mtime`);
- refresh: un `OSError` dalla funzione di `app.db` produce un warning e nessuna eccezione;
- restore: `maintenance.lock` sostituito da uno spy → `POST /backup/restore` lo prende.

Verifica: `cd backend && python -m pytest tests/test_maintenance.py tests/test_backup_router.py tests/test_backup_core.py -q`.

### T2 — Revision `account_aliases` [schema-agent]

ADR-0039 p.1-2. File: nuova `backend/alembic/versions/0008_account_aliases.py` (numero e
`down_revision` **al merge**); `backend/app/models.py` (modello `AccountAlias`); nuovo
`backend/tests/test_account_aliases_schema.py`.

- `upgrade()`: `op.create_table("account_aliases", ...)`. Colonne: `id` PK; `alias`
  `String` `UNIQUE` `NOT NULL`; `account_id` FK `accounts.id` `ondelete="CASCADE"` `NOT NULL`;
  `created_at` `DateTime` `NOT NULL` con default come `chat_sessions` in `0006`. Nessun
  `batch_alter_table`. `downgrade()`: `op.drop_table`. **T2 consegna solo la tabella; i 4 trigger
  dell'invariante di ADR-0039 p.2 si aggiungono alla stessa revision in T4b** (upgrade: dopo la
  tabella; downgrade: prima `DROP TRIGGER`, poi la tabella). Il testo "solo `create_table`" non vale
  più: il gate di T14 e §11 sono allineati.

Test: round-trip `upgrade head` → `downgrade 0007` → `upgrade head` su `fts_engine` con i 3 trigger
FTS presenti in ogni stato; `alias` duplicato → `IntegrityError`; con FK accese, cancellare il conto
cancella i suoi alias (cintura `CASCADE`).

**Eccezioni dichiarate** (solo il valore atteso, nessuna asserzione indebolita):
`test_chat_session_ids.py:396` (`== 1` → `== 2`), l.401, 430, 456 (`"0007"` → `_head_revision()`,
già definita nel file a l.652); `test_backup_router.py:236` (`5` → `6`) e il commento relativo.

Verifica: `cd backend && alembic heads` (una riga) e
`cd backend && python -m pytest tests/test_account_aliases_schema.py tests/test_chat_session_ids.py tests/test_chat_schema.py tests/test_backup_router.py tests/test_fts_triggers.py -q`.

### T3 — Risoluzione dei nomi e dedup per famiglia [ingestion-agent]

ADR-0039 p.3-5. File: `backend/app/ingestion/reconciliation.py`; `backend/app/routers/imports.py`;
`backend/app/routers/transactions.py`; nuovo `backend/tests/test_import_accounts.py`.

- `resolve_account_name(session, raw) -> str`: il `name` del conto a cui l'alias `raw` punta, oppure
  `raw` se non è un alias.
- `account_name_family(session, raw) -> list[str]`: `[raw, canonico, *alias del canonico]`, senza
  doppioni e in ordine stabile. Senza alias: `[raw]`.
- **Importer** (entrambi): per ogni nome raw, famiglia e canonico in una cache locale al batch. Per
  ogni riga si calcolano gli hash di tutta la famiglia (`compute_hash_dedup` invariata: cambia solo
  il nome passato). Una sola query `.in_()` su tutti gli hash, a blocchi da 900 se sono di più. Una
  riga è duplicata se **un** hash della famiglia è già presente. Se si importa:
  `get_or_create_account(session, canonico)`, `account=canonico`, `hash_dedup` = hash del **nome
  raw**, e l'hash raw entra in `existing_hashes`. Conseguenza dichiarata: anche dentro lo stesso file
  due righe che differiscono solo per due nomi dello stesso conto unito contano come una (stesso
  trade-off di ADR-0005).
- **`POST /transactions`**: canonico = `resolve_account_name(body.account)`; hash base sul canonico;
  gemella = `select(Transaction).where(Transaction.hash_dedup.in_(<hash della famiglia>))
  .order_by(Transaction.id)`, poi `.scalars().first()` (con più gemelle vince la più vecchia,
  deterministico). Stessa query nel percorso di corsa (l.194-196). `#n` sull'hash della gemella
  trovata, salvato in una stringa **prima** del loop (dopo un rollback l'oggetto ORM è scaduto).
  `get_or_create_account` e `account` ricevono il canonico (l.182, l.216). Il commento di l.176-177
  cita la famiglia.

Test:

- **obbligatorio 1**: due import (stesse righe, una volta col nome `principale` e una col nome
  `Principale`), merge, re-import dello stesso file → `imported == 0`, `skipped_duplicates == N`.
  Parametrizzato nei due versi del merge e sui due importer;
- **obbligatorio 2**: dopo il merge, un import di righe nuove con il nome vecchio → nessun conto con
  il nome vecchio, `COUNT(accounts)` invariato, `transactions.account` = canonico;
- transazione manuale salvata sul canonico, poi import con il nome alias e stessi campi → duplicato;
  il verso opposto (riga importata col nome alias, poi `POST` sul canonico) → 409 `duplicate` con la
  gemella;
- `allow_duplicate` con gemella trovata tramite alias → hash `<hash della gemella>#1`;
- più di 900 hash nella query (es. 400 righe con famiglia di 3) → nessun errore, dedup corretto;
- senza alias il comportamento è identico a oggi: `test_transactions_manual.py` resta intatto e
  verde.

Il merge in questi test passa dall'endpoint di T4: T3 e T4 si consegnano insieme alla review, oppure
T3 inserisce l'alias con una fixture e il test obbligatorio 1 si completa in T4. Il ledger dichiara
quale via si è usata.

**Dopo T4b**: entrambi gli importer e `POST /transactions` girano **dentro**
`maintenance.writer(session)`, con il parsing prima; la famiglia e gli hash esistenti si leggono
dopo `BEGIN IMMEDIATE`. Un `IntegrityError` dei trigger (marcatore "ADR-0039 p.2") dà 409 a
messaggio fisso e, in `POST /transactions`, **non** entra nel ramo del duplicato `#n`.

Verifica: `cd backend && python -m pytest tests/test_import_accounts.py tests/test_transactions_manual.py -q`.

### T4 — Conti: overview, merge, eliminazione [react-ui-agent, lato backend]

ADR-0039 p.6-10, ADR-0038 p.5-8. File: `backend/app/routers/accounts.py`; nuovo
`backend/tests/test_account_merge.py`.

- `GET /accounts/overview`: `[{id, name, display_name, transaction_count, aliases}]` ordinato per
  `id`. `GET /accounts` **byte-identico** (`test_accounts.py` intatto).
- `POST /accounts/{id}/merge`, body `{target_id, confirm}` con il pattern di `ai.py:223-232`: 400
  senza `confirm` o con `target_id == id`. Sotto `maintenance.lock` (**dopo T4b: dentro
  `maintenance.writer(session)`**): 404 se un conto manca;
  guardia 409 se il nome della sorgente è già un alias o se un alias della sorgente coincide con il
  nome del target (**T4b**: o con il nome di un conto qualunque, R-19); poi `pre_operation_backup`;
  in **una** transazione (a) `UPDATE transactions SET
  account = <target.name> WHERE account = <source.name>`, (b) alias della sorgente → target,
  (d) `DELETE` della sorgente, (c) nuovo alias `<source.name>` → target; commit;
  `refresh_replica_best_effort()`. **L'ordine è a, b, d, c** (ADR-0039 p.6): il trigger di
  `account_aliases` vieta un alias uguale al nome di un conto esistente, quindi la sorgente va
  cancellata prima di registrarne il nome come alias. Risposta `{target_id, transactions_moved, aliases_moved,
  alias_added, backup_timestamp}`; `alias_added` è il nome della sorgente diventato alias
  (stringa, ADR-0039 p.6: un bool o un conteggio sarebbero costanti), fissato da un test sul body
  intero con `==`.
- `DELETE /accounts/{id}`, body `{confirm}`: 400 senza conferma; sotto lock: 404; 409
  `{message, transaction_count}` se una transazione porta quel nome (dopo T4b, dentro `writer`); poi backup, cancellazione
  **esplicita** degli alias e del conto in una transazione, refresh. Risposta `{deleted_aliases,
  backup_timestamp}`.

Test:

- insieme degli `hash_dedup` identico prima e dopo il merge;
- `display_name` del target conservato, sorgente sparita, alias registrato;
- FTS su `fts_engine`: conti `Conto Vecchio` → `Banca Nuova`; `MATCH 'Nuova'` trova le righe,
  `MATCH 'Vecchio'` no;
- catena A→B→C: alla fine C ha gli alias `A` e `B`, nessun alias orfano;
- guardia 409 (alias inserito a mano che viola l'invariante) → nulla cambia; self-merge → 400; conto
  inesistente → 404;
- eliminazione con transazioni → 409 con il conteggio; eliminazione del conto vuoto → alias
  cancellati;
- backup che fallisce → 500, nessuna riga cambiata; spy su `maintenance.lock` e su
  `refresh_replica_best_effort` (chiamato una volta dopo il successo, mai dopo un errore).

Verifica: `cd backend && python -m pytest tests/test_account_merge.py tests/test_accounts.py tests/test_import_accounts.py -q`.

### T4c — Istante dei turni di chat [ai-agent] (si esegue per primo, prima di T4b)

ADR-0032, nota del 2026-11-26. File: `backend/app/routers/ai.py` (`query`, l.83-151: l'istante
`now = datetime.utcnow()` a l.110 e i due messaggi a `now` e `now + 1 µs`); nuovo
`backend/tests/test_ai_turn_clock.py`. `test_ai_sessions.py` **non si tocca**.

Difetto: con un orologio a risoluzione grossa (il caso di Windows) due turni nello stesso tick
hanno lo stesso `created_at`; l'ordine dei messaggi di una sessione e quello delle sessioni
(`updated_at`) diventano casuali e `test_ai_sessions.py` fallisce a intermittenza. La correzione sta
nel router, non nei test: nessuna `sleep`, nessun `>=`.

- `_next_turn_instant(session) -> datetime`: `max(datetime.utcnow(), <massimo created_at di tutti i
  messaggi> + 1 µs)`, letto dal DB (di **tutte** le sessioni: l'elenco ordina per `updated_at` fra
  sessioni diverse). Il messaggio dell'utente prende l'istante, quello dell'assistente +1 µs.
  Il blocco di persistenza entra poi in `maintenance.writer` (T4b).

Test (si scrivono **prima** della correzione e si vedono fallire):

- orologio congelato (`app.routers.ai.datetime` sostituito da una sottoclasse con `utcnow()`
  costante): due turni nella stessa sessione → ordine `user, assistant, user, assistant`, e storia
  passata al provider al terzo turno nello stesso ordine; due sessioni nello stesso tick → l'elenco
  ha un ordine deterministico (la più recente per ultima scrittura);
- orologio che torna indietro (il secondo `utcnow()` precede il primo): l'ordine resta quello della
  conversazione.

Verifica: `cd backend && python -m pytest tests/test_ai_turn_clock.py -q` (rosso prima, verde dopo,
entrambi riportati); dall'orologio reale, `for i in $(seq 30); do python -m pytest
tests/test_ai_sessions.py -q || break; done` → 30 giri, 0 fallimenti; poi la suite completa una
volta; `git diff master -- backend/tests/test_ai_sessions.py` → vuoto.

### T4b — Sezione di scrittura serializzata e trigger [backup-agent, schema-agent, ingestion-agent, react-ui-agent]

ADR-0038 p.6 (con la nota di ADR-0028), ADR-0039 p.1, 2, 6. Chiude R-19 e assorbe R-15, R-16, R-23
(righe che T4b riscrive). Nasce dal minor M1 della review congiunta T3+T4, riclassificato
Important: il merge è sotto lock, l'import no; l'import legge nome e famiglia, il merge si
completa, l'import scrive uno stato che viola l'invariante di ADR-0039 p.2.

Ordine di esecuzione, ogni passo con i suoi test rossi scritti prima:

1. **Test rossi** — nuovo `backend/tests/test_writer_section.py` (output rosso prima, verde dopo,
   entrambi riportati).
2. **Trigger nella revision 0008** [schema-agent] — `alembic/versions/0008_account_aliases.py`,
   `tests/test_account_aliases_schema.py` (test nato nel branch). Prima di modificare la revision:
   conferma che **nessun DB persistente è a `0008`** (nessun container partito dal branch).
3. **Sezione di scrittura** [backup-agent] — `app/maintenance.py` (`writer`, `exclusive`,
   `begin_write`, `WRITER_LOCK_TIMEOUT_S = 30`, `WRITER_BUSY_TIMEOUT_MS = 5000`, ciascuna costante col
   motivo in un commento), `routers/backup.py` (restore su `exclusive()`), `tests/test_maintenance.py`
   (gli spy su `maintenance.lock` diventano spy su `acquire(timeout=...)`: test nato nel branch,
   adattamento dichiarato).
4. **Importer e `POST /transactions`** [ingestion-agent] — `routers/imports.py`,
   `routers/transactions.py` (anche il commento di `MAX_ORDINAL_ATTEMPTS`, che cita "mai BEGIN
   IMMEDIATE"), `routers/categories.py` (`resolve_pending`), `routers/ai.py` (solo il blocco di
   persistenza di `POST /ai/query`); chiude R-15, R-16, R-23.
5. **Merge ed eliminazione** [react-ui-agent, lato backend] — `routers/accounts.py`: dentro `writer`,
   ordine a, b, d, c; chiude R-19.
6. **Restore** [backup-agent] — `exclusive()` senza transazione sul DB da sostituire.

Vincoli tecnici, ciascuno coperto da un test:

- **a.** `BEGIN IMMEDIATE` solo dentro la sezione, via `session.connection().exec_driver_sql` quando la
  connessione sqlite3 grezza non è già in transazione. Le altre connessioni non cambiano:
  `alembic/env.py` dipende dal modo legacy di pysqlite (nessun `BEGIN` prima di `PRAGMA` e
  `SELECT`); `refresh_read_only_replica` fa `wal_checkpoint` fuori da una transazione; gli engine di
  Alembic e del restore non ricevono nessun evento.
- **b.** Lo stesso meccanismo sugli engine di test (in-memory, `StaticPool`) e su quello di produzione.
- **c.** Il restore prende il lock dallo stesso punto d'ingresso ma **senza** transazione aperta sul
  DB che sta per essere sostituito (`engine.dispose()` + copia del file).
- **d.** Backup preventivo dentro la sezione: su un DB file in WAL, con la transazione di scrittura
  aperta, il backup riesce e contiene lo stato precedente.
- **e.** Trigger: confronto esatto, con distinzione di maiuscole (`principale` e `Principale` restano
  due nomi); presenti dopo l'upgrade, assenti dopo il downgrade; test canarino come
  `test_fts_triggers.py`.
- **f.** L'`IntegrityError` dei trigger dà un 409 a messaggio fisso nei due importer e in
  `POST /transactions` (`reason: "account_alias_conflict"`), dove non entra nel ramo del duplicato.
- **g.** `git grep -n "maintenance\.lock" -- backend/app` → solo `maintenance.py` (anche come test che
  legge i sorgenti).
- **h.** Timeout del lock e `busy_timeout` in costanti, col motivo; il 503 si prova tenendo il lock dal
  test, senza `sleep`.
- **i.** Test di regressione sulle route non-GET: ognuna sta in uno dei due insiemi della tabella di
  ADR-0038 p.6; una route nuova non classificata fa fallire il test. Un secondo test legge
  `backend/Dockerfile`: nessun `--workers` (R-24).
- **j.** Interleaving deterministico: il test dell'import che legge, il merge che completa, l'import che
  scrive, senza `sleep`, rosso senza la sezione e verde con.

**Rinvii assorbiti** (righe che T4b riscrive; il commit cita l'`R-nn`):

- **R-23** `imports.py:180` e `:360`: il refresh della replica passa da
  `maintenance.refresh_replica_best_effort()`, che cattura già `(OSError, sqlite3.Error,
  SQLAlchemyError)`; l'import per nome di `refresh_read_only_replica` esce da `imports.py`. Test: un
  `OperationalError` di SQLAlchemy dal refresh, su entrambi gli importer, dà 200 e un warning, con le
  righe già committate (i test di import neutralizzano il refresh con lo spy su
  `maintenance.refresh_replica_best_effort`; R-05 si aggiorna di conseguenza).
- **R-16** `imports.py:151` e `:239`: l'hash raw si calcola esplicitamente sul nome raw, non come
  `row_family_hashes[0]`.
- **R-15** `account_name_family` non richiama `resolve_account_name` una seconda volta per lo stesso
  nome (importer e `POST`): 2 query per nome raw distinto invece di 3. Test che conta gli statement
  (`before_cursor_execute`) per un batch con 2 nomi raw distinti e 10 righe.
- **R-19** merge: terza guardia 409, se un alias della sorgente coincide con il `name` di un conto
  qualsiasi (non solo del target). Test sul caso del terzo conto: nulla cambia. Con i trigger la
  stessa violazione darebbe anche un `IntegrityError`; la guardia resta come primo livello, con
  messaggio chiaro, e il trigger come cintura.

**Eccezioni**: un test preesistente su `master` che si rompe a causa del meccanismo → STOP e chiedere,
non si modifica. I test nati nel branch si possono adattare, dichiarandolo nel commit.

Verifica: `cd backend && python -m pytest tests/test_writer_section.py tests/test_maintenance.py
tests/test_account_aliases_schema.py tests/test_import_accounts.py tests/test_account_merge.py
tests/test_transactions_manual.py tests/test_backup_router.py tests/test_fts_triggers.py -q`;
`cd backend && alembic heads` (una riga) e il giro `upgrade head` → `downgrade 0007` →
`upgrade head` su DB scratch; `git grep -n "maintenance\.lock" -- backend/app`; poi la suite completa
3 volte di fila.

### T5 — R2: cancellazione di un mese [backup-agent]

ADR-0038 p.1, 3-8. File: nuovo `backend/app/routers/data.py` (registrato in `main.py`); nuovo
`backend/tests/test_data_months.py`.

- `ym` con pattern `^\d{4}-(0[1-9]|1[0-2])$`, altrimenti 422. Filtro `func.strftime("%Y-%m",
  Transaction.date) == ym`, lo stesso di `transactions.py:256-257`.
- `GET /data/months/{ym}`: `{year_month, total, by_type, by_source}`, in sola lettura, senza lock.
- `DELETE /data/months/{ym}`, body `{confirm, expected_count}`: 400 senza conferma; dentro
  `maintenance.writer(session)` (ADR-0038 p.6; il conteggio e la cancellazione stanno nella stessa
  sezione): mese vuoto → 404 (nessun backup inutile); `expected_count` ≠ totale → 409 con l'anteprima
  aggiornata, **senza** backup; poi backup, `DELETE`, commit, refresh. Risposta `{deleted,
  backup_timestamp}`. `import_batches`, categorie e conti non si toccano.

Test: conteggi per tipo e per origine con righe `my_finance`, `master_sheet` e `manual`, comprese le
righe di confine (ultimo giorno del mese alle 23:59, primo giorno del mese dopo); 409 con conteggio
superato; 422 su `2026-13`, `2026-1`, `abcd-ef`; dopo la cancellazione il re-import delle stesse righe
→ `imported == N`; FTS su `fts_engine` (le righe del mese non si trovano più, quelle degli altri mesi
sì); backup fallito → nulla cancellato; spy su lock e refresh.

Verifica: `cd backend && python -m pytest tests/test_data_months.py -q`.

### T6 — R1: azzeramento [backup-agent]

ADR-0038 p.2, 4-8. File: `backend/app/routers/data.py`; nuovo `backend/tests/test_data_reset.py`.

- `POST /data/reset`, body `{confirm, confirm_text}`: 400 se `confirm` non è `true` o se
  `confirm_text` non è esattamente `AZZERA` (`azzera` e ` AZZERA` → 400). Dentro `maintenance.writer(session)`: backup, poi in
  **una** transazione, figli prima dei padri: `transactions` → `import_batches` → `category_map` →
  `category_pending` → `categories`; commit; refresh. Risposta `{deleted: {<tabella>: n},
  backup_timestamp}`.

Test:

- le cinque tabelle vuote;
- **conservati**: `accounts` (nomi e `display_name`), `account_aliases` (stesse righe prima e dopo),
  `settings`, `chat_sessions`, `chat_messages`;
- su `fts_engine`: `sqlite_sequence` e `alembic_version` identici prima e dopo; `MATCH` → 0 righe e
  `INSERT INTO transactions_fts(transactions_fts) VALUES ('integrity-check')` senza errori;
- engine con `PRAGMA foreign_keys=ON`: nessun errore di FK e `PRAGMA foreign_key_check` vuoto;
- dopo l'azzeramento, un import con il nome alias finisce sul canonico (gli alias servono ancora);
- 400 nei casi sopra; backup fallito → nulla cancellato; spy su lock e refresh.

Verifica: `cd backend && python -m pytest tests/test_data_reset.py tests/test_fts_triggers.py -q`.

### T7 — Debito 7: replica dopo la cancellazione di chat [ai-agent]

ADR-0038 p.10. File: `backend/app/routers/ai.py`; nuovo `backend/tests/test_ai_sessions_replica.py`.

Dopo il `commit` di `DELETE /ai/sessions/{id}` (l.215) e di `DELETE /ai/sessions` (l.235):
`maintenance.refresh_replica_best_effort()`. Nessun lock, nessun backup (non è nel perimetro di
ADR-0038).

Test: spy su `app.maintenance.refresh_replica_best_effort` → una chiamata dopo ciascuna delle due
cancellazioni riuscite, nessuna su 404 e su 400; un `OSError` dal refresh non cambia l'esito (204 e
200). `test_ai_sessions.py` resta intatto.

Verifica: `cd backend && python -m pytest tests/test_ai_sessions_replica.py tests/test_ai_sessions.py -q`.

### T8 — Debito 15: regola 7 sui path interni [backup-agent + main]

ADR-0038 p.9. File: `backend/app/routers/backup.py`; `backend/app/main.py`; nuovo
`backend/tests/test_rule7_paths.py`.

- `_drive_and_retention` (l.177-185): via `db_path` e `xlsx_path`, dentro `timestamp`.
- `/health` → `{"status": "ok", "phase": "14"}`; via l'import di `settings` (l.13), che resta
  inutilizzato.
- 404 del restore (l.246) → `detail="Backup non trovato."`; il log riporta il timestamp richiesto.

**Eccezioni dichiarate** (da `db_path` a `timestamp`, o da presenza ad assenza):
`test_backup_router.py` righe 70-71, 87, 97, 287, 303, 325; `test_backup_last.py:150`, e righe 190 e
218 (il finto `BackupResult` riceve anche `timestamp`); `test_settings_router.py:301`.

`test_rule7_paths.py`: `settings.db_path`, `backup_dir` e `replica_path` puntano a directory di
`tmp_path` che contengono un marcatore riconoscibile. Il marcatore non deve comparire nel JSON
serializzato di: `POST /backup`, `GET /health`, 404 del restore, `POST /data/reset`,
`GET`/`DELETE /data/months/{ym}`, merge ed eliminazione conto, 500 del backup preventivo; nessuna
chiave che finisce in `_path`. Il marcatore è più robusto di un controllo su `/` e `\`, che darebbe
falsi positivi sui nomi dei conti.

Verifica: `cd backend && python -m pytest tests/test_rule7_paths.py tests/test_backup_router.py tests/test_backup_last.py tests/test_settings_router.py tests/test_health_version.py -q`.

### T9 — Restore di un backup a `0007` [backup-agent]

ADR-0034 p.4, ADR-0039 conseguenze. File: `backend/tests/test_backup_router.py` (solo un test in
coda).

Test: `_make_backup_at_revision(backup_dir, "0007", ts)` (l.202) con transazioni e chat, poi restore
→ `migrations_applied == 1`, `alembic_version` = `_head_revision()`, `account_aliases` presente e
vuota, 3 trigger FTS **e i 4 trigger di `account_aliases`** presenti, conteggi delle transazioni
invariati. Il restore gira su `maintenance.exclusive()` (T4b).

Verifica: `cd backend && python -m pytest tests/test_backup_router.py -q`.

### T10 — Proxy Vite `/data` [react-ui-agent + main]

ADR-0033, ADR-0038 p.1. File: `frontend/vite.config.ts`; nuovo `backend/tests/test_vite_proxy_spa.py`.

- `'/data': PROXY_TARGET`, con un commento: nessuna route SPA inizia per `/data`.
- Test: legge `../frontend/vite.config.ts` rispetto a `backend/` (skip se il file manca, es. dentro
  l'immagine); estrae le chiavi del proxy; per ogni route di `SPA_ROUTES` nessuna chiave è uguale e
  nessuna è un prefisso, **tranne** `/backup` → `/backup-restore`, ammessa solo se il file contiene il
  `bypass` di quella chiave; `/data` presente fra le chiavi.

Verifica: `cd backend && python -m pytest tests/test_vite_proxy_spa.py tests/test_spa_routing.py -q`
(`test_spa_routing.py` è il test di ADR-0033, intatto: nessuna route SPA nuova) e
`cd frontend && npm run build`.

### T10b — Rinvii delle review di T1-T4 [ingestion-agent + main]

Registro dei rinvii (in coda al piano): **R-01, R-04, R-06, R-07, R-08, R-14, R-17, R-20**
(R-15, R-16, R-19 e R-23 sono passate a T4b, che riscrive le righe che toccano: il testo del lavoro
è nella sezione "Rinvii assorbiti" di T4b). File: `backend/app/routers/imports.py`; `backend/app/ingestion/reconciliation.py`;
`backend/app/routers/transactions.py`; `backend/app/routers/accounts.py`; i test nuovi del branch
`test_maintenance.py`, `test_account_aliases_schema.py`, `test_import_accounts.py`,
`test_account_merge.py`. Nessun test preesistente al branch cambia. Il commit di ogni voce la cita
(`R-nn`) e il registro passa la voce a `chiusa <hash>`.

- **R-01** il test sull'autouse discrimina: asserisce che `app.db.refresh_read_only_replica` non è la
  funzione originale. **R-04** test della guardia: `sleeps == [<durata>, ...]`, e sostituzione del
  solo `sleep` invece di tutto `backup.time`.
- **R-06** round-trip: il target del downgrade è `down_revision` della head, letto dallo script, mai
  `"0007"` scritto a mano. **R-07** `pytest.raises(IntegrityError, match=...)` col vincolo atteso
  (`UNIQUE`, `NOT NULL`, `FOREIGN KEY`). **R-08** `created_at` è un `datetime` compreso fra due
  istanti presi prima e dopo il commit.
- **R-14** `test_import_accounts.py:489`: al posto di `second_id > first_id` (vero per costruzione)
  l'hash `#1` costruito sul nome della gemella **più nuova** è assente.
- **R-17** copertura: dedup interno al file nei due ordini; `POST` col nome alias e gemella sul
  canonico con `allow_duplicate`; re-import col nome di un alias spostato da una catena A→B→C;
  `post_manual` con `confirm_future_date: true`, così nessun test dipende dall'orologio.
- **R-20** test FTS del merge: `transactions_moved == 3`.

Verifica: `cd backend && python -m pytest tests/test_maintenance.py tests/test_account_aliases_schema.py tests/test_import_accounts.py tests/test_account_merge.py tests/test_transactions_manual.py -q`
e i comandi della colonna "Verifica" del registro per ciascuna voce.

## 6. CP1 — checkpoint umano dopo il backend

Il main presenta, con output reale:

- suite completa verde; `alembic heads` = una riga; `upgrade head` → `downgrade 0002` → `upgrade head`
  su DB scratch con i 3 trigger FTS ricreati; `upgrade head` → `downgrade 0007` → `upgrade head`
  con i **4 trigger di `account_aliases`** assenti dopo il downgrade e ricreati dopo l'upgrade;
  `tests/test_writer_section.py` verde, con l'output rosso→verde della sezione di scrittura (T4b)
  e i 30 giri di `test_ai_sessions.py` (T4c);
- **prova generale della revision sullo stack `pp-dataops`** (§4: copia in sola lettura del DB vivo
  fatta dentro `pp-backend` solo dopo l'ok esplicito dell'utente chiesto prima del passo 2, migrata **all'avvio** del container di prova), con letture eseguite **dal container
  `pp-dataops-backend`**:
  - `alembic current` = revision nuova; `PRAGMA integrity_check` = `ok`; `PRAGMA foreign_key_check`
    vuoto;
  - `COUNT(*)` di `transactions`, `accounts`, `categories`, `chat_sessions`, `chat_messages` uguali a
    quelli letti sulla copia **prima** dell'avvio (registrati nel ledger, prima e dopo);
  - `account_aliases` presente e vuota, con i 4 trigger in `sqlite_master`;
- **prova delle operazioni sulla copia**, via API su 8001: merge `principale` → `Principale` (sulla
  copia il verso è indifferente; quello reale lo sceglie l'utente dopo il merge del branch) con
  `COUNT(accounts)` 3 → 2, una riga in `account_aliases`, transazioni invariate, hash invariati
  (confronto di un digest dell'insieme ordinato); anteprima e cancellazione di un mese con
  `expected_count`; azzeramento con conti e alias conservati. Ogni operazione lascia la sua coppia
  di backup nella directory **di scratch**. Se l'utente fornisce l'export di un mese già caricato:
  re-import dopo il merge → `imported == 0`;
- **annullamento** (la via d'uscita promessa da ADR-0038 p.5): restore del backup preventivo del
  merge → `COUNT(accounts)` di nuovo 3, conteggi delle transazioni uguali a quelli iniziali,
  `account_aliases` vuota, i 4 trigger di `account_aliases` presenti in `sqlite_master`. Si fa
  per ultimo, così lo stack resta sullo stato iniziale.

Si prosegue solo con l'ok dell'utente.

## 7. Task — frontend

### T11 — Pagina `/conti`: unisci ed elimina [react-ui-agent]

ADR-0039 p.6-10, ADR-0027 (nessun pannello di impostazioni), ADR-0026 (solo token del tema). File:
`frontend/src/pages/Accounts.tsx`, `frontend/src/lib/api.ts`.

- Tabella da `GET /accounts/overview`: nome, `display_name` (la rinomina esistente resta),
  numero di transazioni, alias.
- **Unisci in…**: scelta del target fra gli altri conti, poi dialog (`ui/alert-dialog.tsx`) che
  elenca le conseguenze **prima** della conferma: N transazioni passano al target; il nome della
  sorgente diventa alias; il `display_name` della sorgente si perde; gli alias della sorgente passano
  al target; viene fatto un backup locale e per annullare si usa il restore da `/backup-restore`.
- **Elimina**: abilitato solo con 0 transazioni; il dialog elenca gli alias che spariscono e dice che
  un import futuro con quei nomi creerà un conto nuovo. Il 409 propone il merge.
- Dopo il successo: messaggio con `backup_timestamp`; invalidazione delle query di conti,
  transazioni, insights e lista backup. Errori con `role="alert"`.

Verifica: `cd frontend && npm run build`; controllo visivo a CP2.

### T12 — "Zona pericolosa" in `/backup-restore` e dialog a 375 px [react-ui-agent]

ADR-0038 p.4, p.11. File: `frontend/src/pages/Backup.tsx`, `frontend/src/components/ui/alert-dialog.tsx`,
`frontend/src/lib/api.ts`.

- Sezione "Zona pericolosa", separata dal resto con i token `destructive`; nessuna route nuova.
- **R2**: selettore del mese → "Anteprima" (`GET /data/months/{ym}`: totale, per tipo, per origine) →
  "Elimina N transazioni di <mese>" → dialog di conferma (secondo click) → `DELETE` con
  `expected_count`. Il 409 mostra i conteggi aggiornati e richiede una nuova conferma. Mese vuoto:
  pulsante disabilitato.
- **R1**: "Azzera i dati…" → dialog con l'elenco di cosa si cancella e di cosa resta (conti, alias,
  impostazioni, chat); campo "digita AZZERA"; conferma abilitata solo sul testo esatto.
- Dopo il successo: `backup_timestamp` visibile ("backup preventivo disponibile nella lista
  restore"), invalidazione di tutte le query di dati e della lista backup.
- **Fix condiviso a 375 px** in `ui/alert-dialog.tsx`: altezza massima pari al viewport meno un
  margine, `overflow-y-auto`, larghezza con margine laterale. Errori nel dialog con `role="alert"` e
  `scrollIntoView({ block: 'nearest' })`.

Verifica: `cd frontend && npm run build`; controllo visivo a CP2.

### T13 — Debito 12: `TransactionForm` a 375 px [react-ui-agent]

File: `frontend/src/components/TransactionForm.tsx`. Il riquadro del conflitto 409 ("Inserisci
comunque") e l'errore di mutazione ricevono un `ref`, `scrollIntoView({ block: 'nearest' })` quando
compaiono e `role="alert"`. Le semantiche del dialog (backdrop, Escape, focus trap di debt-sweep T6)
non cambiano.

Verifica: `cd frontend && npm run build`; controllo visivo a CP2.

## 8. CP2 — checkpoint umano dopo il frontend

Sullo stack `pp-dataops` (8001, DB = copia scratch del vivo), mai sullo stack di produzione. Dev
server: `PP_PROXY_TARGET=http://localhost:8001 npm run dev` (meccanismo già committato in debt-sweep
T9).

Verifica visiva in **light e dark**, e a **375 px** (modalità dispositivo del browser):

1. `/conti`: unisci con il dialog delle conseguenze, elimina abilitato solo sul conto vuoto, 409
   leggibile;
2. `/backup-restore`: R2 con anteprima e due click, 409 su conteggio superato; R1 con `AZZERA` (il
   pulsante resta spento su `azzera`);
3. ogni dialog a 375 px: contenuto scrollabile, errore che entra nella vista;
4. "Nuova transazione" a 375 px: riquadro 409 ed errore in vista;
5. solo tastiera nei dialog nuovi: focus iniziale, `Tab` che resta dentro, `Escape`;
6. reload diretto di `/conti` e `/backup-restore` dal dev server → SPA, non il backend;
7. console pulita.

## 9. T14 — Chiusura, review finale, gate

### T14 — Chiusura [main]

`app.version` → `"0.1.0-phase14.2"` (`phase` invariata a `"14"`); `test_health_version.py` aggiornato
**sulla sola `version`**. `docs/ARCHITECTURE.md` (debiti 7, 12, 15 chiusi; tabella fasi; prompt di
ripresa) e `CLAUDE.md` (fase corrente) allineati. **Il "Prompt di ripresa" di
`docs/ARCHITECTURE.md` porta la trappola dei 4 trigger** (R-26): la revision `0008` crea 4 trigger
su `account_aliases` e `accounts`; un futuro `batch_alter_table` su una di queste due tabelle li
cancella senza ricrearli (`render_as_batch=True` ricrea la tabella), come per i trigger FTS di
`0005`; chi tocca quelle tabelle ricrea i trigger nella stessa revision e aggiorna il test
canarino. **`docs/USER_GUIDE.md` (R-30)**: una sezione con i passi d'uso di unione ed eliminazione
dei conti (`/conti`), cancellazione di un mese e azzeramento (`/backup-restore`, "Zona pericolosa"),
e **come si annulla** (restore del backup preventivo dalla lista di `/backup-restore`, con le
regole di ADR-0034: riporta indietro anche tutto ciò che è cambiato dopo). **ADR-0038 e ADR-0039 passano ad `Accepted`** dopo
la review finale, non prima. Sezione §12 "Esito" in questo piano.

Pulizia: immagini `personal-portfolio-backend:dataops` e `:dataops-arm64` rimosse, stack
`pp-dataops` giù con `down -v`, directory di scratch cancellate. `docker images` finale senza tag
`:dataops*`. `personalportfolio-backend:pre-0007` **non si tocca**.

### Review finale

Whole-branch su `git diff master...HEAD`, con il tool `Agent` e **`model: "opus"`**, dichiarato nel
report. Prescrizioni al reviewer, oltre al giro normale:

- **hash mai ricalcolati né modificati**: nessuna scrittura di `hash_dedup` fuori dall'insert;
  insieme degli hash invariato dopo il merge; l'importer confronta solo hash base;
- **perimetro di R1**: conti, `display_name`, alias, settings e chat conservati; `alembic_version` e
  `sqlite_sequence` mai toccati;
- **forma comune delle operazioni distruttive**: conferma, sezione di scrittura
  (`maintenance.writer`), backup preventivo **prima** di ogni scrittura, una transazione, refresh
  best-effort, nessuna modifica se il backup fallisce;
- **sezione di scrittura (T4b)**: finestre lettura→scrittura residue, deadlock (un solo lock Python,
  sempre per primo), lock rilasciato su ogni eccezione, transazione lasciata aperta, effetti su
  `alembic/env.py` e sul restore, trigger (confronto esatto, 409 a messaggio fisso); `git grep -n
  "maintenance\.lock" -- backend/app` → solo `maintenance.py`;
- **regola 7**: nessun path, nome di file con directory o testo di eccezione in una risposta;
  blacklist di ADR-0027/0035 invariata;
- **registry AI**: nessun tool nuovo, `get_accounts` invariato;
- **revision**: `create_table` più i 4 trigger di ADR-0039 p.2 (nessun altro DDL), nessun
  `batch_alter_table`; downgrade che li toglie prima della tabella; trigger FTS e
  `test_fts_triggers.py` intatti;
- **proxy e route**: `/data` non collide con `SPA_ROUTES`; endpoint in inglese, pagine in italiano;
- **immagine di produzione invariata** e override senza Drive, AI e backups reali.

### Gate finali

1. Suite pytest completa verde (447 + nuovi). Test preesistenti **invariati**, con queste sole
   eccezioni, limitate al valore atteso: `test_health_version.py` (solo `version`);
   `test_chat_session_ids.py:396, 401, 430, 456` e `test_backup_router.py:236` (T2);
   `test_backup_router.py` righe 70-71, 87, 97, 287, 303, 325, `test_backup_last.py:150, 190, 218`,
   `test_settings_router.py:301` (T8); `conftest.py` solo con aggiunte (T1). I test **nati in questo branch** (T1-T4c) si adattano alla
   sezione di scrittura dichiarandolo nel commit; uno preesistente su `master` che si rompe per il
   meccanismo (T4b) ferma il lavoro: non si modifica.
2. `alembic heads` = **una** riga; `upgrade head` + `downgrade` fino a `0002` + `upgrade head` su DB
   scratch; 3 trigger FTS presenti.
3. `cd frontend && npm run build` (include `tsc -b`) pulito.
4. `git add -A`, poi `git grep -i patrimon -- '*.py' '*.ts' '*.tsx'` → nessun match.
5. `git grep -E "GOOGLE_API_KEY|GEMINI_API_KEY"` → solo occorrenze dentro un divieto (CLAUDE.md, ADR).
6. `test_rule7_paths.py` e `test_vite_proxy_spa.py` verdi (già nella suite, citati perché sono i
   gate di ADR-0038 p.9 e ADR-0033).
7. **Gate arm64** (lo schema cambia): build `linux/arm64` sul tag `personal-portfolio-backend:dataops-arm64`,
   esecuzione fuori da compose su DB vuoto di scratch, porta 8002:

   ```bash
   MSYS_NO_PATHCONV=1 docker run --rm --platform linux/arm64 --name pp-dataops-arm64 -p 8002:8000 \
     -v <scratch-arm64>/data:/data personal-portfolio-backend:dataops-arm64
   ```

   Nessun `--env-file`, nessun mount di `secrets/`, nessun `data/` o `backups/` reale. Verifiche:
   alembic `0001→0008`, `/health` = `{"status":"ok","phase":"14"}`, `0.1.0-phase14.2` in
   `/openapi.json`, `PRAGMA compile_options` con `ENABLE_FTS5` + virtual table fts5 di prova (**mai**
   `SELECT fts5_version()`).
8. `docker compose config --quiet` senza errori (mai il `config` completo, vedi §4).
9. **Registro dei rinvii senza voci aperte**: `grep -E '^\| R-[0-9]+ .*\| aperta \|$'
   docs/superpowers/plans/data-ops-plan.md` → solo R-11 e R-12, assegnate al passo di merge e
   chiuse lì; ogni voce `chiusa` cita il commit e il suo comando di verifica è stato rieseguito.
   Voci nate dalla review finale: nel registro, con esito, prima di questo gate.
10. **Ultimo gate**: `docker image inspect personalportfolio-backend:latest --format '{{.Id}}'` uguale
   all'id registrato in T0. Va per ultimo perché la build arm64 è il candidato più probabile a
   sporcare l'immagine di produzione.

**STOP**: merge, push, rebuild e DB vivo solo con l'ok esplicito dell'utente.

### Merge e passo post-merge sul DB vivo

Merge `--no-ff` su `master` solo con l'ok dell'utente; nessun push salvo richiesta esplicita.

Prima del merge, sul branch, numero e `down_revision` della revision si fissano rispetto a
`master` (regola 2 di CLAUDE.md) e si chiudono le voci del registro assegnate a questo passo:

- **R-12** (RENUMBER): se la revision non è più la `0008`, riallineare nome del file, `revision`,
  `down_revision`, `test_backup_router.py:236` (`6`) e `test_chat_session_ids.py:396` (`2`) al
  numero di migration effettivamente applicate; poi `alembic heads` = una riga e suite verde.
- **R-11**: docstring di `test_chat_session_ids.py:653` (`"oggi 0007"`) col numero della head
  fissato qui. Eccezione dichiarata come quelle di T2: solo la docstring, nessuna asserzione.

Un commit `chore(data-ops): numero della revision al merge (R-11, R-12)`; il gate 1 si riesegue.

Il DB vivo passa alla revision nuova **solo dopo il merge**, in questa sequenza e **solo su ok
dell'utente** (stesso modello di `debt-sweep` §9):

0. **controllo preventivo, dentro il container** (`docker exec pp-backend python -c "..."`):
   `PRAGMA foreign_key_check` vuoto e `PRAGMA integrity_check` = `ok`. Esito non vuoto → STOP;
1. backup preventivo dallo stack di produzione ancora a `0007`, **via `POST /backup`**; verificare
   `drive_uploaded` e la coppia in `backups/`; copiarla in `data/archive/portfolio-pre-0008-<data>.db`
   (+ `.xlsx`);
2. `docker tag personalportfolio-backend:latest personalportfolio-backend:pre-0008`, annotando l'id.
   `:pre-0007` resta dov'è;
3. `docker compose down`;
4. `docker compose up -d --build` → il `CMD` applica la revision nuova;
5. verifica in sola lettura: `/health` = `{"status":"ok","phase":"14"}`, `0.1.0-phase14.2` in
   `/openapi.json`, `alembic current` = revision nuova, `PRAGMA integrity_check` = `ok`,
   `PRAGMA foreign_key_check` vuoto, `RestartCount` = `0`, nessuna riga `foreign_key_check non vuoto`
   in `docker compose logs backend`, conteggi di transazioni, conti, categorie e chat invariati,
   `account_aliases` vuota. Esito negativo → STOP e rollback.

**Rollback** (mai via `POST /backup/restore`, che riapplicherebbe la revision): container fermo; il
DB a `0008` e i suoi `-wal`/`-shm` si **spostano** in `data/archive/portfolio-0008-failed-<ts>.db`
(non si cancellano); ripristino **su un file nuovo** con la sqlite backup API dal backup del passo 1;
ritag `:pre-0008` → `:latest`; `docker compose up -d` **senza `--build`**; `docker compose images`
mostra l'id annotato; `alembic current` = `0007`, `version` `0.1.0-phase14.1`. Dopo un rollback non
si ricostruisce da `master`: la produzione resta su `:pre-0008` fino a un branch di fix.

**Dopo la verifica**: l'utente unisce i conti reali dalla pagina `/conti`, scegliendo il verso
(`principale` → `Principale` o il contrario). Claude non lo fa. Su richiesta, una verifica in sola
lettura: 2 conti, 1 alias, totale delle transazioni invariato.

`:pre-0008` resta come rete di sicurezza finché l'utente non decide altrimenti, come `:pre-0007`.

## 10. Vincoli

`.env`, `.env.example` e `secrets/`: mai letti, scritti o nominati dagli agenti. `docker compose
config` mai in forma completa (solo `--quiet`, `--services` o estrazione di campi). CLI docker
(niente MCP). I subagent non hanno shell: test, build e gate li esegue il main. Test e migration
**solo** su DB scratch; sul DB vivo nessun accesso fino al passo post-merge. Unica eccezione: la
copia in sola lettura del §4 passo 2 (usata da CP1 e CP2), solo dopo l'ok esplicito dell'utente,
chiesto prima del passo 2. `<scratch>` fuori dal repo e fuori da OneDrive (debito 18), cancellata a
fine blocco. Nessun tool AI nuovo (ADR-0023 p.4).
Nessun folder id, token o path dei secret in codice, test, log di verifica o documenti. Niente
heredoc: `Write`/`Edit`. Dubbi → STOP e chiedi.

## 11. Prompt di avvio EXEC

```
Personal Portfolio, Blocco 1 `data-ops`. Fonte di verità: CLAUDE.md. Piano:
docs/superpowers/plans/data-ops-plan.md; ADR-0038 e ADR-0039 in docs/DECISIONS.md (Proposed).

PRIMA DI TUTTO verifica lo stato (§2 del piano): master = 103d239 + commit docs del piano,
2 commit avanti a origin/master, non pushati; working tree pulito; `alembic heads` = 0007,
447 test + 2 skip, /health phase "14", version 0.1.0-phase14.1. Se non corrisponde → STOP.

ESEGUI con superpowers:subagent-driven-development, review dopo ogni task:
- T0 branch `data-ops`, id dell'immagine di produzione nel ledger
- T1-T10b backend + proxy, nell'ordine del piano (infra comune → revision account_aliases →
  dedup per famiglia → conti → istante dei turni (T4c) → sezione di scrittura e trigger (T4b) →
  R2 → R1 → debiti 7, 15 → restore 0007 → proxy /data → rinvii delle review di T1-T4)
- ogni rinvio di una review entra nel "Registro dei rinvii" in coda al piano (R-nn, task, comando
  di verifica, stato), mai solo nel ledger; il commit che lo chiude cita l'R-nn
- CP1: suite, alembic su scratch, prova generale sullo stack pp-dataops (8001) → STOP, aspetta ok
- T11-T13 frontend → CP2 su pp-dataops, light/dark e 375 px → STOP, aspetta ok
- T14 chiusura, review finale con Agent model "opus", gate 1-10 (il 9: registro senza voci
  aperte; l'ultimo: id immagine invariato)

REGOLE
- hash_dedup mai ricalcolato né modificato; R1 conserva conti, display_name, alias, settings, chat
- una sola revision (create_table + 4 trigger, ADR-0039 p.1-2), numero al merge, heads = 1;
  test_fts_triggers.py intatto
- ogni scrittura con una lettura che decide passa da maintenance.writer (ADR-0038 p.6); nessun
  router prende maintenance.lock
- test preesistenti invariati salvo le eccezioni elencate nel gate 1
- produzione mai ricostruita dal branch: ogni container di prova sullo stack pp-dataops (§4);
  docker compose config mai in forma completa (stampa le variabili risolte)
- I subagent non hanno shell: test, build e gate li esegui tu
- nessun tool AI nuovo; regola 7 anche sui path (ADR-0038 p.9)
- .env, .env.example, secrets/: mai letti né nominati; niente heredoc (Write/Edit)
- DB vivo: nessun accesso fino al passo post-merge del §9, e solo su ok. Unica eccezione: la
  copia in sola lettura del §4 passo 2, solo dopo ok esplicito chiesto prima del passo 2
- <scratch> fuori dal repo e fuori da OneDrive (debito 18), cancellata a fine blocco

STOP finale: niente merge, push, rebuild o DB vivo senza ok esplicito. Dubbi → STOP e chiedi.
```

## 12. Esito (2026-11-28, EXEC 4)

**Stato**: T1-T14 completati sul branch `data-ops` (base `master` `103d239`), CP1 e CP2 superati,
poi **mergiato il 2026-11-29 (`fb913e5`), non pushato**; produzione a `0008` / `0.1.0-phase14.2` (vedi in fondo). Lo stato qui sotto è quello di EXEC 4.

- **CP2** (prove dell'utente su `http://localhost:8001`, 2026-11-28): OK unione conti (564
  transazioni, alias `principale`), anteprima + eliminazione di aprile 2026 (47 → 0), azzeramento con
  `AZZERA`, annullamento via restore, tema chiaro/scuro, 375 px, tastiera, tre dialog preesistenti,
  "Nuova transazione" a 375 px, console pulita. **Non provato dall'utente: "Elimina conto"** (provato
  da Claude solo via API: conto con transazioni → 409 con conteggio, conto vuoto → 200). Difetti D1-D3
  (restore come JSON grezzo, pulsanti dei dialog dell'azzeramento come testo semplice, etichette
  dell'anteprima non tradotte) corretti in `1ef87db` (R-56..R-58).
- **Review finale whole-branch** (`Agent`, `model: "opus"`, `git diff master...HEAD`, 11 prescrizioni:
  le 9 di questo paragrafo più il fix di T11 sullo stato dei target stantio e i ritocchi di `1ef87db`):
  **0 Critical, 0 Important, 2 Minor** (R-59, R-60, scartati con motivo, entrambi in `Accounts.tsx`).
- **Gate**: 1 suite 692 passed + 2 skipped (nessuna eccezione nuova ai test preesistenti) · 2 una sola
  head `0008`, upgrade/downgrade a `0002`/upgrade su DB scratch, 3 trigger FTS + 4 trigger degli alias
  presenti, `integrity_check` ok, `foreign_key_check` vuoto · 3 `npm run build` pulito · 4
  `git grep -i patrimon` vuoto · 5 `GOOGLE_API_KEY`/`GEMINI_API_KEY` solo dentro divieti e descrizioni
  di gate · 6 `test_rule7_paths.py` + `test_vite_proxy_spa.py` verdi (13) · 7 arm64: alembic
  `0001 → 0008`, `/health` `{"status":"ok","phase":"14"}`, `0.1.0-phase14.2` in `/openapi.json`,
  `ENABLE_FTS5` presente e virtual table fts5 di prova interrogabile, sqlite 3.46.1 su `aarch64` · 8
  `docker compose config --quiet` senza errori · 9 registro: aperte solo R-11 e R-12, R-35 e R-40
  assegnate al passo di merge, verifiche di tutte le voci `chiusa` rieseguite · 10 id dell'immagine di
  produzione invariato (`sha256:b549d357…bb9f4`).
- **R-29**: letti in sola lettura 9 file (backup, archivi, replica), nessuno a `0008`.
- **Merge e post-merge (2026-11-29, EXEC 5, su ok dell'utente)**: revision resta `0008` (R-11, R-35
  docstring; R-12, R-40 senza modifiche; commit `8f58225`, registro senza voci aperte); merge `--no-ff`
  `fb913e5` su `master`, 692 + 2 skip, `alembic heads` = `0008`, `git grep -i patrimon` vuoto. DB vivo
  passato a `0008` con §9 passi 0-5: `foreign_key_check` vuoto e `integrity_check` ok prima e dopo,
  conteggi invariati (575 transazioni, 3 conti, 20 categorie, 1 chat_session, 6 chat_messages),
  `account_aliases` vuota con 4 trigger, `RestartCount` 0, `/health` ok, `0.1.0-phase14.2`. Backup
  preventivo `data/archive/portfolio-pre-0008-20261129.{db,xlsx}` (a `0007`, `drive_uploaded` true);
  `:pre-0008` = `b549d357…` (immagine di prima), `:pre-0007` intatto. Verifica visiva dell'utente su
  `/conti` e `/backup-restore` ok. Pulizia: stack `pp-dataops` (`down -v`), immagini
  `personal-portfolio-backend:dataops` e `:dataops-arm64`, le due directory di scratch (sotto la temp
  dell'utente, fuori da repo e OneDrive) rimossi.
- **Resta**: push (solo su richiesta); unione dei conti reali (l'utente, da `/conti`); rimozione di
  `:pre-0008`/`:pre-0007` (decide l'utente); Blocchi 2 e 3 (ADR-0040/0041 `Proposed`).

## Registro dei rinvii

Unica sede dei rinvii delle review (il ledger SDD è gitignored e non fa fede). Ogni voce ha un solo
esito: **chiusa** (con il commit), **aperta** assegnata a un task, o **scartata** con il motivo.
"Da valutare" non è un esito. Il commit che chiude una voce cita il suo `R-nn`; il gate 9 del §9
lo verifica. Comandi di verifica da `backend/` salvo dove indicato; righe al commit `0e52bc9`
(aggiornato il 2026-11-26: R-15, R-16, R-19 e R-23 passano a T4b; nuove R-24, R-25, R-26; da qui
in poi ogni esito si registra **nel commit che lo produce**).

Origini: 26 minor deferiti nel ledger (T1 5, T2 6, T3 6, T4 3, review congiunta T3+T4 6), più la
nota RENUMBER di T2 e una voce nuova (R-23). Cinque coppie dicono la stessa cosa e stanno in una
sola riga, con entrambe le origini: 23 righe. Il minor M1 della review congiunta (finestra
merge↔import) non è qui: è riclassificato Important e si chiude con T4b (R-24 e R-25 sono i suoi
residui dichiarati; R-26 è la trappola dei trigger da documentare in T14): 26 righe.

| Id | Origine | Cosa | File:riga | Task di chiusura | Verifica | Stato |
|---|---|---|---|---|---|---|
| R-01 | T1 review | `test_conftest_autouse_makes_replica_refresh_a_noop` non discrimina: senza l'autouse la funzione ritornerebbe comunque `None` | `tests/test_maintenance.py:280-283` | T10b: asserire che `app.db.refresh_read_only_replica` non è la funzione originale | `python -m pytest tests/test_maintenance.py -q -k autouse` | chiusa (`1109f49`) |
| R-02 | T1 review | Guardia sullo stesso secondo: basta un solo file `.db` o `.xlsx` a rendere occupato il timestamp (OR); il piano diceva "coppia" | `app/backup.py:90`; piano T1 | Chiusa ora: T1 riscritto in OR, con il divieto di "correggerlo" in AND | dalla radice: `grep -n "almeno uno" docs/superpowers/plans/data-ops-plan.md` | chiusa (`docs(data-ops): registro dei rinvii`) |
| R-03 | T1 review | Lo `sleep` della guardia (al più 2 s) avviene sotto `maintenance.lock`; `POST /backup` manuale non prende il lock: TOCTOU residuo sul nome del file | `app/backup.py:90`; `app/routers/backup.py` | Scartata: si chiude solo con `O_EXCL` sui file, ADR-0038 p.6 non lo chiede, utente singolo; 2 s sono sotto qualunque timeout HTTP | `python -m pytest tests/test_maintenance.py -q -k same_second` | scartata |
| R-04 | T1 review | I test della guardia contano gli `sleep` ma non ne asseriscono la durata; `backup.time` sostituito per intero con `SimpleNamespace` (fragile) | `tests/test_maintenance.py:174, 191, 206, 224` | T10b: `sleeps == [<durata>, ...]` e sostituzione del solo `sleep` | `python -m pytest tests/test_maintenance.py -q -k same_second` | chiusa (`1109f49`) |
| R-05 | T1 review | `imports.py` importa `refresh_read_only_replica` per nome: l'autouse di `conftest.py` non lo copre | `app/routers/imports.py:24, 179, 359` | Scartata: i test di import lo neutralizzano da soli (`conftest.py:192` lo documenta, `test_import_accounts.py:98`); R-23 lascia l'import per nome (2026-11-26: T4b lo toglie, il refresh passa da `maintenance.refresh_replica_best_effort`, coperto dall'autouse; l'esito "scartata" resta valido per T1-T4) | `grep -n "refresh_read_only_replica" tests/conftest.py tests/test_import_accounts.py` | scartata |
| R-06 | T2 review | Round-trip della revision con target del downgrade `"0007"` scritto a mano | `tests/test_account_aliases_schema.py:90, 93` | T10b: target = `down_revision` della head letto dallo script | `grep -c '"0007"' tests/test_account_aliases_schema.py` → `0`; `python -m pytest tests/test_account_aliases_schema.py -q -k round_trip` | chiusa (`1109f49`) |
| R-07 | T2 review | `pytest.raises(IntegrityError)` generico: passa anche se fallisce un vincolo diverso da quello del test | `tests/test_account_aliases_schema.py:121, 137, 143, 147, 194` | T10b: `match=` col vincolo atteso (`UNIQUE`, `NOT NULL`, `FOREIGN KEY`) | `python -m pytest tests/test_account_aliases_schema.py -q` | chiusa (`1109f49`) |
| R-08 | T2 review | `test_model_fills_created_at` asserisce solo `is not None` | `tests/test_account_aliases_schema.py:165` | T10b: `datetime` compreso fra due istanti presi prima e dopo il commit | `python -m pytest tests/test_account_aliases_schema.py -q -k created_at` | chiusa (`1109f49`) |
| R-09 | T2 review | 6 test su 9 oltre il brief | `tests/test_account_aliases_schema.py` | Scartata: copertura in più sui vincoli dello schema (case-sensitive, NOT NULL, FK) a costo nullo; toglierla non riduce alcun rischio | `python -m pytest tests/test_account_aliases_schema.py -q` | scartata |
| R-10 | T2 review | Nessun indice su `account_aliases.account_id` | `alembic/versions/0008_account_aliases.py` | Scartata: tabella di pochi alias (caso reale: 1); la ricerca per `alias` usa già l'indice di `UNIQUE`; un indice in più è schema da mantenere senza beneficio misurabile | `grep -c "create_index" alembic/versions/0008_account_aliases.py` → `0` | scartata |
| R-11 | T2 review | Docstring `"Head della catena (oggi 0007)"` stantia: la head è `0008` | `tests/test_chat_session_ids.py:653` | §9 "Merge", col numero fissato lì (eccezione dichiarata: solo docstring) | `grep -c "oggi 0007" tests/test_chat_session_ids.py` → `0` | chiusa (`chore(data-ops): numero della revision al merge`, 2026-11-29: docstring ora "oggi 0008"; grep → 0) |
| R-12 | T2 ledger (RENUMBER) | Se al merge la revision cambia numero: nome del file, `revision`, `down_revision`, `test_backup_router.py:236` (`6`), `test_chat_session_ids.py:396` (`2`) | `alembic/versions/0008_account_aliases.py`; `tests/test_backup_router.py:236`; `tests/test_chat_session_ids.py:396` | §9 "Merge" | `alembic heads` → una riga; `python -m pytest tests/test_backup_router.py tests/test_chat_session_ids.py tests/test_account_aliases_schema.py -q` | chiusa (2026-11-29, nessuna rinumerazione: `master` `d7b7f1d` non ha revision oltre `0007`, la `0008` resta tale; `alembic heads` → `0008`, i tre file di test verdi) |
| R-13 | T3 review M1 | Test "obbligatorio 1" degenere: i due file differivano solo per il nome e l'hash raw bastava | `tests/test_import_accounts.py:293` | Chiusa in T4: rifatto con righe diverse per file e merge via endpoint | `python -m pytest tests/test_import_accounts.py -q -k reimport_after_merge` | chiusa (`a148a93`) |
| R-14 | T3 review M2 + T4 review M5 | `assert second_id > first_id` è vero per costruzione (`ORDER BY id`) | `tests/test_import_accounts.py:489` | T10b: asserire l'assenza dell'hash `#1` costruito sul nome della gemella più nuova | `python -m pytest tests/test_import_accounts.py -q -k several_twins` | chiusa (`1109f49`) |
| R-15 | T3 review M3 + congiunta M4 | `resolve_account_name` gira due volte per nome raw (di nuovo dentro `account_name_family`): 3 query invece di 2; nessun test pinna la cache per batch | `app/routers/imports.py:84-85`; `app/ingestion/reconciliation.py:73`; `app/routers/transactions.py:152, 156` | T4b (righe riscritte dalla sezione di scrittura, già T10b): una sola risoluzione per nome; test che conta gli statement per batch | `python -m pytest tests/test_import_accounts.py -q -k "alias_queries or known_canonical"` | chiusa (`d30693e`) |
| R-16 | T3 review M4 | `row_hash = row_family_hashes[0]` dipende dal contratto "raw per primo" della famiglia | `app/routers/imports.py:151, 239` | T4b (righe riscritte, già T10b): hash raw calcolato esplicitamente | `grep -c "row_family_hashes\[0\]" app/routers/imports.py` → `0` | chiusa (`d30693e`) |
| R-17 | T3 review M5 + congiunta M3 | Copertura: dedup interno al file in un solo ordine; `POST` col nome alias e gemella sul canonico con `allow_duplicate`; re-import sotto un alias spostato da una catena A→B→C; `post_manual` con data fissa senza `confirm_future_date` (dipende dall'orologio) | `tests/test_import_accounts.py:190-198, 536` | T10b: i tre test mancanti e `confirm_future_date: true` in `post_manual` | `python -m pytest tests/test_import_accounts.py -q` | chiusa (`1109f49`) |
| R-18 | T3 review M6 + congiunta M2 + pre-flight 5 | ADR-0039 p.5 diceva "Il dedup interno al singolo file resta sull'hash raw", in contrasto con T3 (il confronto usa la famiglia; nell'insieme entra l'hash raw) | `docs/DECISIONS.md` (ADR-0039 p.5) | Chiusa ora: p.5 riformulato | dalla radice: `grep -c "resta sull'hash raw" docs/DECISIONS.md` → `0` | chiusa (`docs(data-ops): registro dei rinvii`) |
| R-19 | T4 review M3 + congiunta O3 | Il merge non rifiuta un alias della sorgente uguale al `name` di un terzo conto (stato che viola ADR-0039 p.2 e che il merge trasporta sul target) | `app/routers/accounts.py:128-147` | T4b (il merge si riscrive dentro `writer`, già T10b): terza guardia 409 sul nome di qualunque conto, con test; cintura: il trigger di ADR-0039 p.2 | `python -m pytest tests/test_account_merge.py -q -k guard` | chiusa (`d30693e`) |
| R-20 | T4 review M4 | Il test FTS del merge non asserisce `transactions_moved` | `tests/test_account_merge.py:463` | T10b: `transactions_moved == 3` | `python -m pytest tests/test_account_merge.py -q -k fts` | chiusa (`1109f49`) |
| R-21 | Congiunta O1 | `POST /transactions` non fa `strip` del nome del conto (preesistente) | `app/routers/transactions.py:152` | Scartata: preesistente su `master`, fuori dal perimetro del blocco; normalizzare l'input cambierebbe l'hash delle righe manuali future rispetto a quelle salvate (ADR-0005) e richiede un ADR suo | `python -m pytest tests/test_transactions_manual.py -q` | scartata |
| R-22 | Congiunta O2 | Il 400 dell'import ripete il testo dell'eccezione del parser | `app/routers/imports.py:107, 313, 349` | Scartata: è il messaggio di validazione del file, utile all'utente; il file arriva da `io.BytesIO`, nessun path possibile (regola 7 rispettata); preesistente | `grep -n "BytesIO" app/routers/imports.py` | scartata |
| R-23 | Main, dopo T1 | `imports.py` cattura solo `(OSError, sqlite3.Error)` dal refresh della replica: un `SQLAlchemyError` dà 500 **dopo** il commit dell'import (lo stesso difetto corretto in T1) | `app/routers/imports.py:180, 360` | T4b (il refresh passa da `maintenance.refresh_replica_best_effort`, già T10b): `SQLAlchemyError` coperto, test su entrambi gli importer | `grep -c "except (OSError, sqlite3.Error) as" app/routers/imports.py` → `0`; `python -m pytest tests/test_import_accounts.py -q -k replica` | chiusa (`d30693e`) |
| R-24 | Main, 2026-11-26 (ADR-0038 p.6) | Il lock di manutenzione è un `threading.Lock`: serializza solo dentro un processo. Il `Dockerfile` oggi non ha `--workers`; se comparisse, la sezione di scrittura non serializzerebbe più il restore | `backend/Dockerfile` (`CMD`) | T4b: test di regressione che legge il `Dockerfile` e fallisce se contiene `--workers` | `python -m pytest tests/test_writer_section.py -q -k dockerfile` | chiusa (`d30693e`) |
| R-25 | Main, 2026-11-26 (ADR-0038 p.6) | `PUT /transactions/{id}`, `PATCH /accounts/{id}`, `DELETE /ai/sessions*` stanno fuori dalla sezione di scrittura: nella finestra con un'operazione dentro dànno al peggio un errore (riga sparita, conto cancellato dal merge, `database is locked`), mai uno stato incoerente | `app/routers/transactions.py:361-391`; `app/routers/accounts.py` (PATCH); `app/routers/ai.py:209-236` | Scartata: nessun invariante in gioco, il caso d'uso è un utente singolo e l'errore è ritentabile; portarle dentro costerebbe attese e 503 su operazioni da un clic. Il test di classificazione delle route (T4b) tiene la scelta esplicita | `python -m pytest tests/test_writer_section.py -q -k classif` | scartata |
| R-26 | Main, 2026-11-26 (ADR-0039 p.1) | Trappola dei 4 trigger: un futuro `batch_alter_table` su `accounts` o `account_aliases` li cancella senza ricrearli (`render_as_batch=True`), come per i trigger FTS di `0005` | `docs/ARCHITECTURE.md` ("Prompt di ripresa") | T14: la trappola scritta nel "Prompt di ripresa" | dalla radice: `grep -c "account_aliases" docs/ARCHITECTURE.md` ≥ 1 nella sezione del prompt di ripresa; `python -m pytest tests/test_account_aliases_schema.py -q -k trigger` | chiusa `f4e92fa` (grep `account_aliases` = 4; 3 test trigger verdi) |
| R-27 | Review opus P3 su `9459f83..HEAD` (Important) | Una lettura della sessione prima di `writer()` tiene una connessione già estratta dal pool; un restore (`exclusive`) che sostituisce il file e fa `engine.dispose()` non la chiude, quindi la scrittura della sezione poteva finire sul file vecchio | `app/maintenance.py` (`writer`, `_release_read_connection`) | Chiusa ora: ottenuto il lock, rollback della transazione di sola lettura (non se ci sono modifiche pendenti o DML già fatto) e connessione nuova in `begin_write` | `python -m pytest tests/test_writer_section.py -q -k "read_before or already_flushed"` | chiusa (`feb4155`) |
| R-28 | Review opus P3 (Minor) | `pre_operation_backup` (dump `.db` + `.xlsx`) e il checkpoint WAL della replica girano **dentro** la sezione, col lock di processo preso: un'operazione lunga tiene fuori le altre scritture fino a `WRITER_LOCK_TIMEOUT_S` (30 s) e poi 503. Ragionevole per un utente singolo, da ricontrollare con DB grandi | `app/maintenance.py` (`pre_operation_backup`, `refresh_replica_best_effort`) | T5/T6 (prima operazione distruttiva reale): misurare la durata su un DB popolato; se vicina a 30 s alzare la costante o spostare l'export fuori dal lock senza rompere "il backup vede lo stato precedente" | `python -m pytest tests/test_writer_section.py -q -k pre_backup` | chiusa (misura 2026-11-27, commit T5 `f0d05b2`: su DB scratch con 6.000 transazioni, dieci volte il DB vivo, `pre_operation_backup` dentro la sezione dura 1,65-2,26 s in 3 corse (dump `.db` 3,4 MB + `.xlsx` 0,45 MB) e il refresh della replica dopo il commit 0,02 s, contro `WRITER_LOCK_TIMEOUT_S` = 30 s: nessuna modifica alla costante né alla sezione) |
| R-29 | Review opus P3 (Minor) | `0008` è stata modificata dopo la sua creazione (trigger aggiunti in T4b): un DB eventualmente già a `0008` col solo `account_aliases` non avrebbe i trigger. Nessun DB persistente è a `0008` (produzione a `0007`, nessun container avviato), ma non è stato letto il DB vivo per confermarlo | `alembic/versions/0008_account_aliases.py` | Prima del merge (T14): verificare che nessun DB (vivo, replica, archivi) sia a `0008`; la revision resta una sola | `alembic heads` → una riga; sul DB vivo `SELECT version_num FROM alembic_version` → `0007` | chiusa (verifica, nessun commit di codice; 2026-11-28, `mode=ro` da dentro pp-backend, solo `SELECT version_num FROM alembic_version`: `/backups` ×3 → 0006, 0006, 0007; `/data/archive` ×5 → 0003, 0006 ×4; replica → 0007; **9 file, nessuno a `0008`**; la copia del DB vivo del 2026-11-27 era a `0007`) |
| R-30 | Utente, 2026-11-27 (EXEC 2) | Nessun testo dice all'utente **come si usano e come si annullano** unione ed eliminazione dei conti, cancellazione di un mese e azzeramento: il backup preventivo è la via d'uscita (ADR-0038 p.5) ma è documentata solo nel codice | `docs/USER_GUIDE.md` | T14: sezione con i passi d'uso delle quattro operazioni e l'annullamento (restore del backup preventivo, con le regole di ADR-0034) | dalla radice: `grep -c "Zona pericolosa" docs/USER_GUIDE.md` ≥ 1 e `grep -c "backup preventivo" docs/USER_GUIDE.md` ≥ 1 | chiusa `f4e92fa` (grep: 3 e 3; la sezione spiega anche che i preventivi contano nella retention, valore 3 da `/settings`) |
| R-31 | T6 review m2 | `test_reset_response_never_carries_paths_or_exception_text` è quasi ridondante: `assert_no_internal_path` è già applicato a ogni risposta dall helper `reset()` e il body esatto è asserito nel percorso felice | `tests/test_data_reset.py:294` | Scartata: innocuo, resta come guardia esplicita sulle chiavi della risposta; rimuoverlo non aggiunge nulla | `python -m pytest tests/test_data_reset.py -q` | scartata |
| R-32 | T6 review (concern del report) | `confirm: bool` di pydantic è lax: `1` o `"true"` arrivano come `True` ai due body di `/data` (stesso comportamento di `DELETE /accounts/{id}`) | `app/routers/data.py` (`DeleteMonthRequest`, `ResetRequest`) | Scartata: la protezione forte dell azzeramento è `confirm_text == "AZZERA"` (confronto esatto) e quella del mese è `expected_count`; il docstring di `_require_confirmation` è già stato corretto in T6 | `python -m pytest tests/test_data_reset.py tests/test_data_months.py -q` | scartata |
| R-33 | T7 review m1 | I test della replica dopo la cancellazione di chat non provano l ordine "dopo il commit": lo spy conta le chiamate e StaticPool usa una sola connessione; l ordine è garantito dal codice (`ai.py:236/238` e `258/260`) | `tests/test_ai_sessions_replica.py:113-136` | Scartata: le due DELETE restano fuori dalla sezione di scrittura (R-25, ADR-0038 p.6); l ordine commit→refresh è lo stesso già provato con DB su file per T5/T6 (`test_reset_refreshes_replica_only_after_the_commit`) | `python -m pytest tests/test_ai_sessions_replica.py -q` | scartata |
| R-34 | T7 review m2 | `deleted_messages == 4` dipende dal fake provider (2 messaggi per sessione) | `tests/test_ai_sessions_replica.py:133-134` | Scartata: il valore deriva da un fixture dichiarato nello stesso test e non da un orologio o dall ordine | `python -m pytest tests/test_ai_sessions_replica.py -q` | scartata |
| R-35 | T8 review M1 | Il docstring di `test_main_app_boots_without_shadowing_app_config_settings` cita ancora `settings.db_path` in `/health`, che non lo legge più | `tests/test_settings_router.py:266-272` | §9 "Merge", insieme a R-11 (eccezione dichiarata: solo docstring di un test preesistente; nessuna modifica di test nel resto del blocco) | dalla radice: `grep -c "settings.db_path" backend/tests/test_settings_router.py` → 0 | chiusa (`chore(data-ops): numero della revision al merge`, 2026-11-29: docstring riscritto; grep → 0) |
| R-36 | T8 review M2 | Il debito 15 ("`POST /backup` espone `db_path` e `xlsx_path`") è ancora aperto in ARCHITECTURE | `docs/ARCHITECTURE.md:556-557` | T14: segnarlo chiuso (T8, `38b37db`, regola 7 estesa ai path, ADR-0038 p.9) | dalla radice: `grep -n "CHIUSO" docs/ARCHITECTURE.md` mostra la riga del debito 15 | chiusa `f4e92fa` (righe 7, 12, 15 con `☑ CHIUSO in data-ops`) |
| R-37 | T8 review M3 | `test_rule7_paths.py` non copre `/backup/last`, `/backup/gdrive-test`, il body di successo del restore e i 500 di migration/FTS (detail fissi, verificati a mano dal reviewer) | `tests/test_rule7_paths.py` | Scartata: `/backup/gdrive-test` ha già i test a sentinella (`test_backup_router.py:371-420`) e `/backup/last` i suoi (`test_backup_last.py`); i detail dei 500 sono costanti | `python -m pytest tests/test_backup_router.py tests/test_backup_last.py tests/test_rule7_paths.py -q` | scartata |
| R-38 | T8 review M4 | `test_rule7_paths.py` non controlla gli header delle risposte | `tests/test_rule7_paths.py` | Scartata: nessuna route in perimetro imposta header con path o secret | `python -m pytest tests/test_rule7_paths.py -q` | scartata |
| R-39 | T9 review m1 | I 3 trigger FTS esistono già a `0007`: la loro asserzione dopo il restore non verifica la `0008`, protegge solo da un restore che li perda | `tests/test_backup_router.py:572-579` | Scartata: è una guardia voluta (il restore non deve perdere i trigger); la `0008` è coperta dagli altri assert (`migrations_applied`, `account_aliases`, 4 trigger) | `python -m pytest tests/test_backup_router.py -q -k 0007` | scartata |
| R-40 | T9 review m2 | `migrations_applied == 1` lega il test a "0008 = head": con una `0009` fallisce, come il test preesistente a `test_backup_router.py:239` | `tests/test_backup_router.py:592` | §9 "Merge", insieme a R-12 (aggiornare il numero solo se la revision cambia al merge) | `python -m pytest tests/test_backup_router.py -q -k "0007 or 0002"` | chiusa (2026-11-29, nessun cambio: la revision resta `0008`, `migrations_applied == 1` è corretto; verifica rieseguita verde) |
| R-41 | T10 review M1 | `_strip_comments` toglie solo i commenti `//` a riga intera: un commento a fine riga con `{` o `/x` rompe l estrazione delle chiavi del proxy | `tests/test_vite_proxy_spa.py:34-38` | Scartata: nessun caso nel file; l errore è rumoroso (la guardia sulle chiavi note fallisce) | `python -m pytest tests/test_vite_proxy_spa.py -q` | scartata |
| R-42 | T10 review M2 | `key_re` ignora chiavi regex o senza apici del proxy | `tests/test_vite_proxy_spa.py:70` | Scartata: nessuna presente nel file | `python -m pytest tests/test_vite_proxy_spa.py -q` | scartata |
| R-43 | T10 review M3 | Il test dell eccezione `/backup` verifica la presenza di `bypass` e della stringa route, non l uguaglianza esatta | `tests/test_vite_proxy_spa.py:107` | Scartata: basta al brief ("contiene il bypass di quella chiave") | `python -m pytest tests/test_vite_proxy_spa.py -q` | scartata |
| R-44 | T10b review 1 | Nei test di R-04 la durata è il literal `1`, non `_TIMESTAMP_RETRY_SECONDS` | `tests/test_maintenance.py:179,197,212,230` | Scartata: voluto, un cambio della costante deve fare rosso | `python -m pytest tests/test_maintenance.py -q` | scartata |
| R-45 | T10b review 2 | In R-14 le asserzioni `oldest#1 in` e `newest#1 not in` si sovrappongono nella mutazione più comune | `tests/test_import_accounts.py:556-570` | Scartata: la seconda copre anche un hash `#1` doppio | `python -m pytest tests/test_import_accounts.py -q` | scartata |
| R-46 | T10b review 3 | `test_model_fills_created_at`: `utcnow()` naive, unico limite possibile un salto NTP | `tests/test_account_aliases_schema.py` | Scartata: nessun rischio reale di flakiness | `python -m pytest tests/test_account_aliases_schema.py -q` | scartata |
| R-47 | T11 review m1 | L'errore di `renameMutation` resta visibile dopo "Annulla" e non si resetta | `frontend/src/pages/Accounts.tsx` | Scartata: preesistente a T11 (la rinomina non è nel perimetro), l'errore sparisce al tentativo successivo | dalla radice: `grep -n "renameMutation" frontend/src/pages/Accounts.tsx` | scartata |
| R-48 | T11 review m2 | La query dell'overview non ha stato di errore: con fetch fallito la tabella resta vuota senza `role="alert"` | `frontend/src/pages/Accounts.tsx` | Scartata: stesso comportamento di tutte le altre pagine a lista e già così prima di T11; fuori perimetro | dalla radice: `grep -n "isError" frontend/src/pages/Accounts.tsx` | scartata |
| R-49 | T11 review m3 | Il `title` sul pulsante "Elimina" disabilitato non è raggiungibile da tastiera né da screen reader | `frontend/src/pages/Accounts.tsx` | Scartata: il motivo (conto con transazioni) è nel conteggio della riga e il 409 lo ripete con proposta di unione; si ricontrolla a CP2 con "solo tastiera" | dalla radice: `grep -n "title=" frontend/src/pages/Accounts.tsx` | scartata |
| R-50 | T11 review m4 | Il messaggio di successo non si chiude, resta dopo azioni successive e non riporta `transactions_moved` / `deleted_aliases` | `frontend/src/pages/Accounts.tsx` | Scartata: il dato che serve all'utente (il timestamp del backup) c'è; i conteggi sono già nel dialog di conferma | dalla radice: `grep -n "backup_timestamp" frontend/src/pages/Accounts.tsx` | scartata |
| R-51 | T11 review m5 | `['backup','last']` non è invalidata dopo merge/elimina | `frontend/src/pages/Accounts.tsx` | Scartata: il brief elenca solo la lista backup; `/backup/last` riguarda i backup manuali e di avvio, non quelli preventivi | dalla radice: `grep -n "invalidateQueries" frontend/src/pages/Accounts.tsx` | scartata |
| R-52 | T12 review m1 | `previewMutation.reset()` non annulla la richiesta in volo: dopo un cambio mese può comparire l'anteprima del mese vecchio | `frontend/src/pages/Backup.tsx` | Scartata: etichetta e DELETE usano `preview.year_month`, quindi non si cancella mai il mese sbagliato; l'utente vede il mese nell'etichetta | dalla radice: `grep -n "year_month" frontend/src/pages/Backup.tsx` | scartata |
| R-53 | T12 review m2 | Su 404 (mese svuotato nel frattempo) il dialog resta aperto con l'anteprima vecchia e la conferma abilitata | `frontend/src/pages/Backup.tsx` | Scartata: rifare la conferma dà di nuovo 404 senza scrivere né fare backup (backend `data.py`), con messaggio visibile | dalla radice: `grep -n "404" backend/app/routers/data.py` | scartata |
| R-54 | T12 review m3 | `overflow-y-auto` può ritagliare l'anello di focus ai bordi del dialog | `frontend/src/components/ui/alert-dialog.tsx` | Scartata: il `p-6` lo compensa; si ricontrolla a CP2 con "solo tastiera" | dalla radice: `grep -n "overflow-y-auto" frontend/src/components/ui/alert-dialog.tsx` | scartata |
| R-55 | T13 review m1 | `conflict` fra le dipendenze del secondo effetto serve solo al guard `!conflict` | `frontend/src/components/TransactionForm.tsx` | Scartata: innocuo, `conflict` è un riferimento stabile di react-query e l'effetto non rientra a ogni render | dalla radice: `grep -n "scrollIntoView" frontend/src/components/TransactionForm.tsx` | scartata |
| R-56 | CP2 utente, 2026-11-28 (D1) | L'esito del restore in `/backup-restore` era JSON grezzo (`Restore completato: {"restored_from": ...`) | `frontend/src/pages/Backup.tsx` | EXEC 4 P1: riepilogo in italiano (backup ripristinato come timestamp, migration applicate), nessun nome di file né path | dalla radice: `grep -c "JSON.stringify(restoreMutation" frontend/src/pages/Backup.tsx` → `0`; `grep -c "Migration applicate" frontend/src/pages/Backup.tsx` ≥ 1 | chiusa (`1ef87db`) |
| R-57 | CP2 utente, 2026-11-28 (D2) | Nei dialog nuovi (unione/eliminazione conto, mese, azzeramento) "Annulla" e la conferma erano `AlertDialogCancel`/`AlertDialogAction` nudi, senza stile di pulsante: l'azione distruttiva non si distingueva. I tre dialog preesistenti (restore in `Backup.tsx`, `AiAssistant.tsx`, `Transactions.tsx`) usavano già `Button` con `asChild`: nessun difetto lì | `frontend/src/pages/Backup.tsx`, `frontend/src/pages/Accounts.tsx` | EXEC 4 P1: `asChild` + `Button` (Annulla `outline`, conferma `destructive`), con `disabled`, `onClick` ed `e.preventDefault()` sul `Button` | dalla radice: `grep -rn "<AlertDialogCancel disabled" frontend/src` e `grep -rn "<AlertDialogAction$" frontend/src` → nessun match | chiusa (`1ef87db`) |
| R-58 | CP2 utente, 2026-11-28 (D3) | Anteprima del mese: etichette `expense`, `income`, `master_sheet` non tradotte | `frontend/src/pages/Backup.tsx` (`CountList`) | EXEC 4 P1: mappe `TYPE_LABELS` (Uscite, Entrate) e `SOURCE_LABELS` (My Finance, Storico, Manuale), chiave sconosciuta invariata | dalla radice: `grep -n "SOURCE_LABELS\|TYPE_LABELS" frontend/src/pages/Backup.tsx` | chiusa (`1ef87db`) |
| R-59 | Review finale opus, F1 (Minor) | `mergeMutation` e `deleteMutation` invalidano la cache solo in `onSuccess`: dopo un 409/404 (stato cambiato in un'altra scheda) la riga mostra ancora il conteggio vecchio e "Elimina" resta abilitato finché non si ricarica; `refetchOnWindowFocus: false` non aiuta | `frontend/src/pages/Accounts.tsx:69-86` | Scartata: app mono-utente, scenario che richiede due schede in scrittura concorrente; il messaggio del 409 resta corretto e il dialog non perde dati; nessuna perdita di dati (backup preventivo). Rimedio noto se servirà: `onError: () => queryClient.invalidateQueries({ queryKey: ['accounts'] })` | nessuna (scartata) | scartata |
| R-60 | Review finale opus, F2 (Minor, nota) | Il dialog di unione annuncia `pending.source.transaction_count` congelato all'apertura; il merge non ha `expected_count` (scelta di ADR-0039): con un import concorrente il backend sposta più transazioni di quelle annunciate | `frontend/src/pages/Accounts.tsx:35-37, 99, 231` | Scartata: stessa ragione di R-59 e scelta di ADR-0039 già motivata; il backup preventivo copre l'operazione | nessuna (scartata) | scartata |

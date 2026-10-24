# Piano `debt-sweep` — rientro del debito tecnico aperto (post Blocco B + post Blocco C)

- Branch: `debt-sweep` (da `master` = `7913512`)
- Data: 2026-10-24
- ADR prodotti: **ADR-0036** (logging), **ADR-0037** (`chat_sessions.id` AUTOINCREMENT) — nascono
  `Proposed` in T0 e passano ad `Accepted` in T10, dopo la review finale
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

**Debito 5 (rimedio Drive per Service Account senza quota)**: **già chiuso**, non è nel perimetro.
La sua riga in `ARCHITECTURE.md` dice "il debito si chiude con il merge" e il merge è avvenuto
(`e40d381` + `f0e3f43`, ADR-0035, CP2 dal vivo superato il 2026-10-23). In T10 la riga va marcata
come chiusa insieme alle altre, senza alcun lavoro di codice. Resta pendente **sull'utente**, non
su questo branch, la revoca della vecchia chiave della Service Account.

## 2. Stato verificato (letto il 2026-10-23, riconfermato il 2026-10-24)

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
  (`create_engine` nudo). Oggi quindi ricreare `chat_sessions` non cancella a cascata
  `chat_messages`, ma **per caso, non per decisione**: la garanzia si dà in `env.py` (FK portate a
  `OFF` fuori transazione, con rilettura e errore esplicito se il PRAGMA non ha effetto,
  `foreign_key_check` finale, stato del chiamante ripristinato — ADR-0037 p.3, T5) e si blinda con
  test, non si lascia dipendere dal chiamante.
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
   ADR-0034 (`upgrade_schema_to_head()` fa girare 0007 sul file restaurato). **Limite dichiarato,
   in due forme della stessa causa** (ADR-0037 p.5): `sqlite_sequence` può partire solo da
   `MAX(id)` **presente** nel file, e un id cancellato prima non lascia traccia. Quindi — **sul DB
   vivo, all'upgrade a `0007`**: se la sessione con l'id più alto era stata cancellata prima della
   migration, quell'id viene assegnato **una volta sola** alla prima sessione creata dopo; e **al
   restore di un backup a `0006`**: stessa finestra sul file restaurato. Accettato in entrambi i
   casi: una finestra di un id, su single-user, e il restore è già un rollback della cronologia
   chat. Un backup a `0007` porta invece `sqlite_sequence` dentro il file.
2. **Logging (debito 4)**: nuova `LOG_LEVEL` in `config.py` (default `INFO`), **fuori** dalla
   whitelist `/settings` (come `db_path`/`backup_dir`); pavimento WARNING non superabile sui logger
   di terze parti. Policy nuova → ADR-0036.
3. **Dialog (debito 1)**: hardening manuale, niente migrazione a Radix.
4. **phase/version**: `phase` resta `"14"`, `app.version` → `"0.1.0-phase14.1"`.

## 4. Regola di sicurezza operativa (vale per tutto il branch)

> **Lo stack di produzione non si ricostruisce mai da questo branch.** `data/portfolio.db` è il DB
> vivo, in caricamento mese per mese: un `docker compose up -d --build` dal branch applicherebbe
> `0007` al DB vivo all'avvio del container (`Dockerfile:27`), senza che nessuno l'abbia chiesto.

Ogni verifica che richiede un container gira su uno **stack separato**.

**Stato letto di `docker-compose.yml`** (2026-10-24): il servizio `backend` **non** ha una chiave
`image:`, solo `build:` — compose deriva quindi il nome dell'immagine dal nome del progetto, e
l'immagine di produzione sul host si chiama `personalportfolio-backend:latest`. Il servizio
`metabase` ha invece `image:` **fisso e pinnato** (`metabase/metabase:v0.62.4`, ADR-0016), ma non
viene mai avviato qui. `container_name` è fisso su entrambi (`pp-backend`, `pp-metabase`): va
sovrascritto, altrimenti collide.

**Contenuto obbligatorio dell'override** (`<scratch>/docker-compose.debt.yml`, path dei volumi
**assoluti**: compose risolve i relativi rispetto alla directory del primo `-f`):

- `image: personal-portfolio-backend:debt` — tag distinto e dichiarato, così la build del branch
  non può in nessun caso sovrascrivere `personalportfolio-backend:latest`;
- `container_name: pp-debt-backend`;
- `ports: !override ["8001:8000"]` — **con `!override`, non senza**: in compose le liste `ports`
  degli override si **sommano** a quelle del file base, quindi senza il tag lo stack di prova
  pubblicherebbe **anche** `8000`, rubando la porta alla produzione. Nessuna porta per Metabase:
  non si avvia e non le serve. `!override` richiede compose **≥ 2.24**; verificato sul host:
  **v5.6.1**. Su una macchina con compose più vecchia: **STOP e chiedere**, non aggirare;
- **Controllo obbligatorio prima di `up`**:
  `docker compose -p pp-debt -f docker-compose.yml -f <override> config` deve mostrare **solo**
  `8001` pubblicata per il backend. Se compare anche `8000`: **STOP**, l'override non ha avuto
  effetto;
- volumi su directory di scratch: DB, replica e **backups** (mai `./backups` reale: una verifica
  non deve aggiungere o ruotare file nella rotazione vera);
- **Drive disattivato**: nell'override la variabile d'ambiente del token OAuth è impostata a
  stringa **vuota** (il nome della variabile sta già in `config.py`; nessun path va scritto nel
  file) → `get_drive_service` ritorna `None` e il backup resta locale, per costruzione;
- **`AI_PROVIDER` vuoto**: nessun egress verso il provider AI da uno stack di prova (`POST
  /ai/query` risponde 400 "non configurato", che è l'esito voluto qui);
- **`backup_on_startup` si spegne nella COPIA del DB, non via variabile d'ambiente**: ADR-0027 p.3
  impone la precedenza **DB > env**, quindi se la tabella `settings` del DB vivo contiene
  `backup_on_startup=true` l'ambiente **non vince**. Subito dopo la copia e prima di avviare lo
  stack si scrive `false` in quella riga **sul file di scratch** (la variabile d'ambiente si può
  impostare lo stesso, come seconda rete, ma non basta da sola).

```bash
# 1. id dell'immagine di produzione PRIMA di qualunque build (si riasserisce a fine verifica)
docker image inspect personalportfolio-backend:latest --format '{{.Id}}'
# 2. copia del DB vivo: DENTRO il container di produzione, mai dall'host (vedi sotto)
docker exec pp-backend python -c "import sqlite3; s=sqlite3.connect('/data/portfolio.db'); d=sqlite3.connect('/tmp/pp-debt-copy.db'); s.backup(d); d.close(); s.close()"
docker cp pp-backend:/tmp/pp-debt-copy.db <scratch>/data/portfolio.db
docker exec pp-backend rm /tmp/pp-debt-copy.db
# 3. controllo obbligatorio: solo 8001 pubblicata
docker compose -p pp-debt -f docker-compose.yml -f <scratch>/docker-compose.debt.yml config
# 4. stack separato, solo il backend
docker compose -p pp-debt -f docker-compose.yml -f <scratch>/docker-compose.debt.yml up -d --build backend
# 5. a fine verifica
docker compose -p pp-debt -f docker-compose.yml -f <scratch>/docker-compose.debt.yml down
```

**Perché la copia si fa dentro il container e non dall'host.** `data/` è un bind mount e il DB è
in WAL: il locking e la memoria condivisa (`-shm`) di SQLite non sono coerenti fra l'host Windows
e la VM di Docker Desktop. Un processo sull'host che aprisse quel file — anche in sola lettura —
potrebbe leggere uno stato incoerente rispetto al writer che gira nel container, o corromperlo.
La copia la fa quindi **lo stesso kernel che tiene il DB**: `docker exec` sul container di
produzione, sqlite backup API verso `/tmp` **interno**, `docker cp` verso la scratch, `rm` del
temporaneo. Sulla copia, prima di usarla: `PRAGMA integrity_check` = `ok`. Se `pp-backend` non è
in esecuzione, lo si avvia con `docker compose up -d` **senza `--build`**: l'immagine esistente è
quella a `0006` e il suo `alembic upgrade head` è un no-op.

Metabase non si avvia: `up -d backend` da solo basta, perché `depends_on` punta da metabase a
backend e non il contrario.

Il DB vivo passa a `0007` **solo dopo il merge**, nel passo post-merge del §9.

## 5. Task — backend

### T0 — Branch e documenti [main] ✔ fatto

Branch `debt-sweep` da `master`; ADR-0036 e ADR-0037 in `docs/DECISIONS.md`; questo piano. Commit
**solo docs**, nessun push.

### T1 — Retention Drive: `trashed = false` + escape del folder id [backup-agent]

Debito 9. File: `backend/app/drive.py` (`list_backup_files`), test in `backend/tests/test_drive.py`.

- Query: `name contains '<BACKUP_PREFIX>' and trashed = false`; il ramo cartella usa lo stesso
  escape del probe (`drive.py:193`) — estrarre un helper privato `_quote(value)` usato da
  **entrambi** i punti, invece di duplicare la stringa. `_quote` fa l'escape della **barra
  rovescia prima dell'apice** (`value.replace("\\", "\\\\").replace("'", "\\'")`): invertire
  l'ordine raddoppierebbe le barre appena introdotte dal primo escape.
- Rosso→verde 1: fake service che restituisce un file cestinato → oggi conta nella retention; dopo
  il fix `apply_drive_retention` non lo vede e non cancella una coppia viva di troppo. **Il test
  deve poter fallire**: o asserisce sulla `q` passata al fake (deve contenere `trashed = false`),
  o il fake applica davvero il filtro ai propri file finti. Un fake che restituisce sempre la
  stessa lista non distingue il prima dal dopo ed è verde in entrambi i casi.
- Rosso→verde 2: folder id contenente un apice → la `q` prodotta è quella attesa (asserire sulla
  stringa passata al fake, non sul risultato). Un terzo caso con una barra rovescia nel valore
  copre l'ordine degli escape.

### T2 — Logging applicativo [main + backup-agent]

Debito 4. File nuovo `backend/app/logging_config.py` con `configure_logging(level: str | None =
None)`, chiamato a livello di modulo in `backend/app/main.py` subito dopo gli import;
`log_level: str = "INFO"` in `backend/app/config.py`.

- `logging.basicConfig(level=..., stream=sys.stdout, format=..., force=True)`. Due proprietà di
  `basicConfig` vanno trattate, non assunte: **(a)** senza `force=True` la chiamata è un **no-op
  silenzioso** se il root ha già almeno un handler, e **(b)** uvicorn configura i propri logger
  (`disable_existing_loggers: False`) prima di importare l'app. Oggi uvicorn non installa handler
  sul root, quindi la chiamata passerebbe anche senza `force`; ma basta un `--log-config`, una
  libreria importata prima o un runner di test che tocchi il root perché diventi muta senza alcun
  errore. `force=True` rende il risultato indipendente da chi è arrivato prima: rimuove e chiude
  gli handler del root e ne installa uno. Non tocca i logger `uvicorn.*`, che hanno
  `propagate: False` e handler propri — niente doppio log.
- **Validazione**: un `LOG_LEVEL` non riconosciuto (`"verbose"`, `""`, `"12"`) non solleva: si
  ricade su `INFO` e si emette un `warning` che nomina il valore rifiutato.
- **Pavimento duro a WARNING**, non superabile da `LOG_LEVEL`. Lista chiusa nel codice, **otto
  nomi**, tutti **verificati dentro l'immagine** importando le librerie e leggendo
  `logging.root.manager.loggerDict` (non dedotti dai nomi dei pacchetti):
  - **`google`** — nome **padre**, non `google.auth`: nel dict compaiono anche
    `google.oauth2._client` (scambio di token) e `google.api_core`, che un pavimento sul solo
    `google.auth` lascerebbe scoperti. Copre `google.auth*`, `google.oauth2*`, `google.api_core*`;
  - **`googleapiclient`** — copre `.discovery` (la riga `URL being requested` con il folder id),
    `.http`, `.model`, `._helpers`;
  - **`google_auth_httplib2`**, **`urllib3`** (+ `.connectionpool`, `.connection`, …);
  - **`google_genai`** — con l'underscore: è così che si registra (`google.genai` **non** esiste
    nel dict), insieme a una quindicina di figli (`._api_client`, `.models`, …);
  - **`httpx`**, **`httpcore`** (+ `.connection`, `.http11`, `.proxy`, `.socks`, `.http2`): con il
    default a `INFO`, `httpx` logga una riga per **ogni** richiesta HTTP, quindi ogni chiamata a
    Gemini;
  - **`httplib2`** resta in lista per completezza, ma con una nota: **non usa `logging` affatto**
    (verificato: nessun `getLogger`/`logging.` nei suoi sorgenti nell'immagine, e il nome non
    compare nel dict dopo l'import). Il pavimento su quel nome è innocuo e difensivo, non attivo.

  Implementato come `logging.getLogger(name).setLevel(max(level, logging.WARNING))`. I figli
  ereditano per gerarchia **solo se non hanno un livello proprio**: per questo il test sotto
  controlla i figli reali, non solo gli otto padri.
- **Test di esistenza dei nomi** (protegge dal rinominare silenzioso di una libreria): dopo aver
  importato le librerie, ogni nome del pavimento **deve** comparire in
  `logging.root.manager.loggerDict` — eccetto `httplib2`, esplicitamente atteso assente per la
  ragione sopra. Secondo controllo: **ogni** logger presente nel dict il cui nome è uguale a un
  nome del pavimento o ne è figlio (`<nome>.`) deve dare `getEffectiveLevel() >= WARNING`.
- **Come si asserisce il pavimento** (`force=True` **rimuove e chiude gli handler del root**,
  quindi l'handler installato da `caplog` prima del test sparisce e un'asserzione "nessun record"
  sarebbe verde per il motivo sbagliato):
  - test parametrizzato sugli otto nomi: dopo `configure_logging("DEBUG")`,
    `logging.getLogger(name).getEffectiveLevel() >= logging.WARNING` e
    `isEnabledFor(logging.DEBUG) is False`;
  - dove serve osservare davvero l'emissione, l'handler di cattura si installa sul root **dopo**
    `configure_logging()` e lo rimuove la fixture di isolamento;
  - **controllo negativo obbligatorio**: un logger **fuori** dal pavimento (es. `app.test_canary`)
    con `LOG_LEVEL=DEBUG` deve dare `isEnabledFor(DEBUG) is True` e produrre un record. Senza, il
    test non dimostra di saper fallire.
- **Test con sentinella**, uno per famiglia, sui due valori di blacklist che transitano davvero in
  quelle catene: un folder id finto in un `googleapiclient.discovery.debug(...)` e una
  `AI_API_KEY` finta in un `httpx.debug(...)` → con `LOG_LEVEL=DEBUG` nessuno dei due record viene
  emesso (handler di cattura installato dopo `configure_logging`).
- **Fixture di isolamento `autouse`** (in `backend/tests/conftest.py`): salva e ripristina i
  livelli dei logger toccati e gli handler del root attorno a **ogni** test —
  `configure_logging()` gira all'import di `app.main`, quindi il primo test che importa l'app
  cambia lo stato del logging per tutta la sessione. `autouse`, non opt-in: i test che ne
  risentono sono già scritti e non sanno di doverla chiedere.
- **I 15 test esistenti che usano `caplog` vanno riletti uno per uno** (elenco verificato con
  `grep -rn caplog backend/tests`, 4 file):
  `test_backup_last.py` (5: righe 67, 84, 163, 245, 284) · `test_backup_router.py` (3: righe 401,
  463, 473, le ultime due via l'helper `_backup_with_404`) · `test_gdrive_probe.py` (5: righe 147,
  215, 225, 399, 433) · `test_main_lifespan.py` (2: righe 210, 222).
  Tutti alzano il livello con `caplog.set_level(logging.DEBUG)` o `caplog.at_level("DEBUG")` e
  asseriscono che una sentinella **non** compaia; alcuni (es. `test_backup_last.py:96`,
  `test_main_lifespan.py`) asseriscono anche la presenza del messaggio atteso. Con il pavimento
  attivo un `set_level` su un logger del pavimento non ha più effetto, e un test che asserisse
  solo l'assenza diventerebbe verde a vuoto. **Regola**: ogni test di questo gruppo asserisce
  **prima che il record atteso esista**, poi che la sentinella sia assente. Dove oggi manca la
  prima asserzione, va aggiunta — è l'unica modifica ammessa su test preesistenti oltre a
  `test_health_version.py`, e va elencata nel ledger test per test.
- Non toccare `_alembic_config()` in `backend/app/backup.py`: continua a **non** passare
  `alembic.ini`, altrimenti `fileConfig(disable_existing_loggers=True)` spegnerebbe proprio questa
  configurazione a ogni restore (footgun già documentato).
- Verifica e2e: **sullo stack separato** del §4 — `docker logs pp-debt-backend` mostra l'INFO del
  rebuild FTS all'avvio, oggi invisibile. **Solo questo**: l'assenza del folder id dai log è
  garantita dai test con sentinella del punto precedente, non da un'ispezione a occhio dei log
  reali — l'agente non conosce il valore vero, e nell'override del §4 il token Drive è vuoto,
  quindi nessuna chiamata a Google parte nemmeno.

### T3 — Hook pre-commit e SIGPIPE [main]

Debito 10. File: `.githooks/pre-commit`; test nuovo `backend/tests/test_precommit_hook.py`.

- `grep -Eq "$patterns" <(git show ":$file")` al posto della pipe (shebang già `bash`): con
  `set -o pipefail` un `git show` ucciso da SIGPIPE restituisce 141 e il file **non** viene
  bloccato.
- Rosso→verde: test pytest che crea un repo git in `tmp_path`, ci copia l'hook, mette in stage un
  file > 64 KB con un marcatore nelle prime righe e lancia `bash .githooks/pre-commit` → exit code
  1 e il nome del file nell'output. **Questo è l'unico caso rosso→verde**: il marcatore in testa
  fa uscire `grep` subito e uccide `git show` con SIGPIPE (141), e con `pipefail` il file non
  viene bloccato.
- Altri due casi, entrambi **non-regressione, verdi anche con la pipe**: marcatore **in coda** a
  un file > 64 KB (lì `grep` legge tutto, nessun SIGPIPE, quindi oggi blocca già — serve a
  dimostrare che il fix non perde la copertura esistente), e file legittimo → exit 0.
- **Skip e onestà sul rosso.** `pytest.mark.skipif` se `shutil.which("git")` è `None`, se
  `shutil.which("bash")` è `None`, **o se `bash` risolve a `System32`** (è la shim WSL: un'altra
  macchina, altri path, risultati non confrontabili). Verificato sul host:
  `shutil.which("bash")` dà il **Git Bash** di `Programs\Git\usr\bin`, perché precede
  `C:\Windows\System32\bash.exe` nel PATH — ma la precedenza non è garantita altrove, quindi il
  controllo resta. **Se su Git Bash/MSYS il rosso non si riproduce** (il comportamento di SIGPIPE
  dipende dall'emulazione), lo si **documenta nel ledger** con l'output reale e si procede con il
  fix: non si trucca il test per farlo fallire.
- **Il marcatore si compone a runtime**, per esempio `'"refresh' + '_token"'`, e **mai** come
  letterale quotato nel sorgente del test: `backend/tests/` non è tra le eccezioni dell'hook
  (`docs/*.md`, `.githooks/pre-commit`), quindi un letterale renderebbe il file di test stesso
  incommittabile. Vale per ogni marcatore usato nel test.

### T4 — Script OAuth, minor rimandati [backup-agent]

Debito 11. File: `scripts/gdrive_oauth_setup.py`, `scripts/requirements-oauth.txt`, test in
`backend/tests/test_oauth_setup_script.py`.

- Pre-check **prima** del consenso: `os.path.isdir(os.path.dirname(os.path.abspath(args.out)))`,
  altrimenti errore e uscita (oggi il consenso andrebbe ripetuto).
- Guardia `os.path.abspath(args.out) == os.path.abspath(args.client_secrets)` → errore **anche**
  con `--force` (oggi `--force` sovrascriverebbe il JSON del client).
- **Timeout, allineato al comportamento letto nella versione pinnata.** Verificato in
  `google-auth-oauthlib 1.2.0` (`flow.py:449-457`): alla scadenza
  `local_server.handle_request()` chiama `handle_timeout()` di `socketserver.TCPServer`, che è un
  **no-op**, e ritorna; l'esecuzione prosegue con `wsgi_app.last_request_uri` ancora `None` e
  muore su `None.replace(...)` → **`AttributeError`**. Nessun `TimeoutError`: il docstring della
  libreria ("it will raise an error after the timeout timing") è vero solo per caso.
  Prescrizione:
  - costante di modulo `CONSENT_TIMEOUT_SECONDS = 300`, passata come `timeout_seconds`;
  - la scadenza **non si riconosce dal tipo di eccezione** ma dal tempo: si misura l'intervallo
    attorno alla chiamata con **`time.monotonic()`** (mai `time.time()`, che un cambio d'ora o un
    aggiustamento NTP durante i cinque minuti di attesa farebbe saltare) e, se la chiamata
    fallisce **e** l'intervallo ha raggiunto il timeout, il messaggio
    è quello di scadenza ("nessuna risposta entro N secondi: riprova"); altrimenti resta il
    messaggio generico già presente. Così il ramo sopravvive a una futura correzione della
    libreria invece di legarsi a un `AttributeError` che è un difetto di `1.2.0`;
  - commento nel codice che cita versione e righe lette, perché la scelta resti verificabile;
  - in nessun caso token o path completi finiscono in output.
- `google-auth-httplib2==0.2.0` in `requirements-oauth.txt` — valore **letto da**
  `backend/requirements.txt:11`, non scelto. Nota registrata: nel venv host dell'utente
  (`.venv-oauth`, quello del CP2) è installata la `0.4.4`; allineare il venv all'immagine è fuori
  dal perimetro di `debt-sweep`.
- **Verifica del pin, in un venv temporaneo di scratch** (non `.venv-oauth`, che non si tocca):
  `pip install -r scripts/requirements-oauth.txt`, poi `pip check`, poi
  `python scripts/gdrive_oauth_setup.py --help`. Se la risoluzione o `pip check` falliscono con
  `0.2.0`, si pinna la versione validata al CP2 (`0.4.4`) **con una nota** che spiega perché si
  discosta da `backend/requirements.txt`. Il venv di scratch viene rimosso a fine verifica.
- Rosso→verde: test su `main([...])` con un `build_flow` fake — directory inesistente e
  `--out == --client-secrets` ritornano 1 **senza** che il flow venga mai costruito; con la
  costante di modulo abbassata a `0` e un fake che solleva `AttributeError` si ottiene il
  messaggio di scadenza; un fake che solleva subito con il timeout a 300 dà quello generico; un
  test asserisce che `timeout_seconds` sia davvero passato a `run_local_server`. Nessun test
  attende 300 secondi.

### T5 — Revision 0007: `chat_sessions` con AUTOINCREMENT [schema-agent + ai-agent]

Debito 8. File: `backend/alembic/versions/0007_chat_sessions_autoincrement.py` (numero e
`down_revision` **al merge**), `backend/app/models.py` (`__table_args__ = {"sqlite_autoincrement":
True}` su `ChatSession`), test nuovo `backend/tests/test_chat_session_ids.py`.

- `op.batch_alter_table("chat_sessions", recreate="always", table_kwargs={"sqlite_autoincrement":
  True})`: ricrea **solo** `chat_sessions`. **Deroga esplicita** alla regola "nessun
  `batch_alter_table`" nata con 0005/0006 (motivata e circoscritta in ADR-0037): `transactions` e i
  3 trigger FTS non vengono sfiorati.
- `downgrade()`: stessa batch senza il kwarg.

**Tre test rosso→verde** (falliscono prima di `0007`, passano dopo):

- **R→V 1** — id non riusato: su `fts_engine`, 3 sessioni, cancellare la terza, crearne una nuova
  → id `4`, non `3`.
- **R→V 2** — restore: DB scratch migrato a `0006` con sessioni **e** messaggi, poi `upgrade head`
  → tutte le righe di `chat_messages` ancora presenti; `PRAGMA foreign_key_list(chat_messages)`
  punta ancora a `chat_sessions`; `PRAGMA foreign_key_check` **vuoto**; `PRAGMA integrity_check` =
  `ok`; `sqlite_sequence` = `MAX(id)`; una sessione cancellata **dopo** l'upgrade non viene
  riusata.
- **R→V 3** — downgrade: da `0007` a `0006` su DB scratch → `chat_sessions` **senza**
  `AUTOINCREMENT` (nessuna riga in `sqlite_sequence` per quella tabella, `sql` in `sqlite_master`
  privo della parola chiave), righe di `chat_sessions` e `chat_messages` tutte presenti, `PRAGMA
  foreign_key_check` vuoto. Prima di `0007` il downgrade non esiste proprio.

**Tre test di non-regressione / caratterizzazione** (verdi da subito: fissano un comportamento,
non dimostrano il fix):

- **NR 1** — schema invariato: l'insieme di trigger e indici di `chat_sessions` letto da
  `sqlite_master` è **identico** prima e dopo l'upgrade, e lo è anche
  **`PRAGMA table_xinfo(chat_sessions)`** (colonne, tipi, `notnull`, default, posizione nella PK,
  colonne nascoste). L'**unica** differenza ammessa in tutto il confronto è la parola chiave
  `AUTOINCREMENT` nel `sql` di `sqlite_master`: una batch che ricrea la tabella è esattamente il
  punto in cui un tipo o un default si perdono in silenzio.
- **NR 2** — canary FTS: dopo `upgrade head` i 3 trigger esistono ancora e un
  INSERT/UPDATE/DELETE su `transactions` si riflette in `transactions_fts` — stesso criterio di
  `test_fts_triggers.py`, che resta **intatto** (è un canary, non si inverte).
- **NR 3** — limite dichiarato (ADR-0037 p.5): DB scratch a `0006` con sessioni 1-3, cancellata la
  3 **prima** dell'upgrade, poi `upgrade head` → la prima sessione nuova riprende l'id `3`.
  Asserisce **solo la ripresa singola**, che è ciò che il limite descrive: la chiusura della
  finestra ("da lì in avanti nessun id si riusa più") è già dimostrata da R→V 1 e R→V 2 e qui
  sarebbe una ripetizione che confonde il ruolo del test. Verde anche a `0006`, dove il riuso è
  la norma: fissa la finestra, non ne prova la chiusura. Vale sia per il restore di un backup a
  `0006` sia per il passaggio del DB vivo a `0007` (§9).

**Quattro test sul percorso reale delle FK** — il listener `PRAGMA foreign_keys=ON` di `app/db.py:19`
è registrato **sull'istanza** `engine` (riga 12), non sulla classe `Engine`: verificato, nessun
`event.listens_for(Engine, ...)` esiste nel progetto. Gli engine di Alembic e dei test girano
quindi con le FK spente — ma per caso, non per decisione. Questi quattro test, insieme al rimedio in
`env.py` descritto in (b), rendono la cosa indipendente dal chiamante.

- **FK (a)** — percorso del restore, in-process: `upgrade_schema_to_head()` (`app/backup.py`,
  ADR-0034) su un DB scratch a `0006`, che è ciò che gira davvero dopo `POST /backup/restore` e
  passa per `alembic/env.py`, non per `run_alembic_upgrade` di `conftest.py`. `env.py:12` ricava
  l'URL da `settings.db_url`, cioè da `app.config.settings.db_path`, **letto a ogni esecuzione di
  `env.py`**: il test punta quel path al file di scratch (monkeypatch sull'istanza `settings`
  condivisa). Il test **gira sempre**, su DB di scratch, anche dove `data/portfolio.db` non
  esiste. Asserzioni: ritorna `1`; `chat_messages` integra; `sqlite_sequence` = `MAX(id)`;
  `alembic_version` = `0007` **sul file di scratch**; e, **se `data/portfolio.db` esiste**,
  `mtime` e `size` di quel file sono invariati prima e dopo — è la rete che impedisce a un
  monkeypatch sbagliato di migrare il DB vivo. Due dettagli obbligatori:
  - **solo l'asserzione `mtime`/`size` è condizionata alla presenza di `data/portfolio.db`** (CI,
    clone pulito, macchina di un altro: senza il file non ha oggetto); **non** si salta l'intero
    test con `skipif`, perché il resto non dipende dal file vivo e perderlo toglierebbe la
    copertura del percorso del restore proprio dove la CI lo gira;
  - **spy su `engine_from_config`** (`backend/alembic/env.py:33`) per asserire che l'URL
    effettivamente risolto punti al **file di scratch**. `mtime` e `size` dicono che il DB vivo
    non è cambiato, non che la migration sia finita dove doveva: senza lo spy, un `env.py` che
    leggesse l'URL da un'altra fonte passerebbe entrambe le asserzioni.
- **FK (b)** — con FK attive, **rosso→verde a pieno titolo**, non un controllo condizionale: con
  `PRAGMA foreign_keys=ON` il `DROP TABLE chat_sessions` interno alla batch esegue un DELETE
  implicito che **attiva `ON DELETE CASCADE`** e porta via tutte le righe di `chat_messages`.
  Oggi non succede solo perché nessun chiamante accende le FK — una fortuna, non una garanzia.
  Il test fa girare la migration su una connessione con `PRAGMA foreign_keys=ON` già attivo e
  pretende `chat_messages` **integra**.

  **Rimedio deciso, in `env.py` e non nella migration.** `backend/alembic/env.py:32-45` non
  supporta oggi una connessione esterna: T5 aggiunge la **modifica minima** standard
  (`connectable = config.attributes.get("connection", None)`, e se `None` il ramo attuale
  invariato) e, **solo per SQLite e prima di `context.begin_transaction()`**:
  1. legge lo stato corrente di `PRAGMA foreign_keys`;
  2. lo imposta a `OFF` — fuori transazione, dove il PRAGMA ha davvero effetto — e **rilegge il
     valore**: se non è `0` solleva un errore esplicito (dentro una transazione aperta il PRAGMA è
     un **no-op silenzioso**, e proseguire lascerebbe le FK accese con la cascata di `0007`
     pronta a partire);
  3. dopo `run_migrations()`, esegue `PRAGMA foreign_key_check` (**rettificato dopo la review
     finale, debito 16: solo se nel run sono state applicate migration**, vedi ADR-0037): se torna
     una riga, **errore**,
     perché una migration ha lasciato un riferimento pendente;
  4. **ripristina lo stato letto al punto 1** — non forza `ON`: se il chiamante le aveva spente,
     le ritrova spente.

  **Niente `autocommit_block()` dentro la migration**: spezzerebbe la transazione di `0007` a
  metà, e una ricreazione di tabella interrotta lascerebbe il DB con `_alembic_tmp_chat_sessions`
  e senza `chat_sessions`. L'atomicità della singola migration vale più della comodità.
  `ADR-0037 p.3` è riscritto di conseguenza.
- **FK (d)** — PRAGMA no-op: connessione esterna già **dentro una transazione aperta** con FK
  accese (il `PRAGMA foreign_keys=OFF` non ha effetto) → `env.py` solleva l'errore esplicito del
  punto 2 e `chat_messages` resta integra (nessuna migration è partita). Rosso→verde: senza la
  rilettura la migration procederebbe e la cascata cancellerebbe i messaggi.
- **FK (c)** — stato del chiamante invariato: dopo l'upgrade, `PRAGMA foreign_keys` sulla
  connessione passata vale **esattamente quello che valeva prima**, provato nei due versi (ON che
  resta ON, OFF che resta OFF).

## 6. CP1 — checkpoint umano dopo il backend

Il main presenta, con output reale: suite completa verde; `alembic heads` = una sola riga;
`upgrade head` + `downgrade` fino a `0002` su DB scratch con i 3 trigger FTS ricreati; output del
test dell'hook; e la **prova generale di `0007` sullo stack `pp-debt`** (§4: copia del DB vivo
fatta dentro `pp-backend`, migrata a `0007` **all'avvio** del container di prova), con letture
eseguite **dal container `pp-debt-backend`** (mai dall'host sul file, mai su `pp-backend`):

- `alembic current` = `0007`;
- `PRAGMA foreign_key_check` **vuoto**;
- `PRAGMA integrity_check` = `ok`;
- `COUNT(*)` di `transactions`, `chat_sessions` e `chat_messages` **uguali** a quelli letti sulla
  copia **prima** dell'avvio (i tre conteggi si registrano nel ledger, prima e dopo, con l'output
  reale);
- `sqlite_sequence` per `chat_sessions` = `MAX(id)` della copia (la finestra di ADR-0037 p.5 si
  registra, non si corregge).

Si prosegue solo con l'ok dell'utente.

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

**Sullo stack separato del §4** (`pp-debt`, porta **8001**, DB = copia scratch del vivo), mai sullo
stack di produzione.

**Il dev server Vite deve puntare a 8001.** Il `proxy` di `frontend/vite.config.ts` ha
`http://localhost:8000` scritto a mano in dieci punti (nove nella prima stesura del piano; contate 10 in T9): 8000 è la porta della produzione. Due vie
ammesse, da **dichiarare nel ledger** quale si è usata:

- preferita: leggere il target da una variabile d'ambiente con default 8000
  (`process.env.PP_PROXY_TARGET ?? 'http://localhost:8000'`), in un'unica costante usata dalle
  dieci chiavi — è una modifica committabile e riusabile. **Mai il prefisso `VITE_`**: quelle
  variabili vengono esposte al bundle servito al client, e l'indirizzo di un backend di prova non
  ha ragione di finirci. `vite.config.ts` gira in Node e legge `process.env` senza prefisso;
- altrimenti: modifica temporanea del file **non committata**, da ripristinare prima del commit e
  da verificare con `git status` pulito a fine CP2.

Verifica visiva in **light e dark**:

1. dialog con la sola tastiera: focus iniziale, `Tab` che non esce, `Escape` che chiude senza
   azzerare, focus che torna sul pulsante "Nuova transazione";
2. backend fermo = `docker stop pp-debt-backend` (**mai** il container di produzione) → messaggio
   di rete **in italiano**; poi `docker start pp-debt-backend`;
3. `/insights` in errore → degrada solo "Saldo per conto", i sei pannelli restano;
4. reload diretto su `/backup-restore?x=1` dal dev server Vite;
5. console pulita.

## 9. T10 — Chiusura, review finale, gate

### T10 — Chiusura [main]

`app.version` → `"0.1.0-phase14.1"` (`phase` invariata a `"14"`);
`backend/tests/test_health_version.py` aggiornato **sulla sola `version`**; `docs/ARCHITECTURE.md`
(righe di debito 1-3, 4, 6, 8, 9, 10, 11 chiuse — più la 5, già chiusa dal merge di ADR-0035 —
tabella fasi, prompt di ripresa) e `CLAUDE.md` (fase corrente) allineati. **ADR-0036 e ADR-0037
passano da `Proposed` ad `Accepted`**, dopo la review finale e non prima.

**Pulizia di fine branch**, elencata perché non resti in giro niente che possa essere scambiato
per produzione: immagini `personal-portfolio-backend:debt` e `personal-portfolio-backend:debt-arm64`
rimosse (`docker image rm`), stack `pp-debt` giù e volumi anonimi rimossi
(`docker compose -p pp-debt ... down -v`), directory di scratch (copia del DB, override, script di
appoggio) cancellate, venv temporaneo di T4 cancellato. `docker images` finale non deve contenere
nessun tag `:debt*`.

**Nel prompt di ripresa** (`docs/ARCHITECTURE.md`) va scritto che
`personalportfolio-backend:pre-0007` **resta** come rete di sicurezza del passo post-merge e va
rimossa solo dopo un periodo di stabilità sul DB vivo, **la cui durata la decide l'utente**: non
è un residuo da pulire insieme ai `:debt*`, e nessuno deve cancellarla d'iniziativa.

### Review finale

Whole-branch su `git diff master...HEAD`, con il tool `Agent` e **`model: "opus"`**
(claude-opus-5-5) dichiarato nel report. Prescrizioni esplicite al reviewer, oltre al giro
normale:

- **regola 7 sui log**: nessun percorso di codice può far scendere sotto WARNING i logger del
  pavimento, nemmeno con `LOG_LEVEL=DEBUG`;
- **deroga `batch_alter_table`**: ammessa solo in `0007` e solo su `chat_sessions`;
- **integrità delle FK** dopo la ricreazione della tabella;
- **`AbortError`** non deve essere convertito in `ApiError` da `api.ts`;
- **immagine di produzione invariata**: nessun comando del branch può ricostruire o ritaggare
  `personalportfolio-backend:latest`, e l'id registrato prima della prima build deve coincidere
  con quello di fine verifica;
- **override senza Drive né backups reali**: nell'override del §4 il token OAuth è vuoto,
  `backup_on_startup` è falso e la directory dei backup è di scratch — nessuna verifica scrive
  nella rotazione vera né chiama Google.

### Gate finali

1. Suite pytest completa verde (385 + nuovi). I test preesistenti **invariati**, con **tre sole
   eccezioni ammesse**: `backend/tests/test_health_version.py`, limitatamente all'asserzione su
   `version` (`phase` resta `"14"` e la sua asserzione non si tocca); i 15 (di fatto 16) test che
   usano `caplog` (T2), limitatamente all'**aggiunta** dell'asserzione sulla presenza del record
   atteso dove oggi manca — nessuna asserzione esistente rimossa o indebolita, elenco nel
   ledger; e `backend/tests/test_backup_router.py::test_restore_runs_migrations_and_reports_applied`,
   limitatamente al **valore atteso** di `migrations_applied` (4 → 5, `0007` si aggiunge alla
   catena da 0002) e al commento — nessuna asserzione indebolita (ok dell'utente a CP1).
2. `alembic heads` = **una sola** riga (`0007`); `upgrade head` + `downgrade` fino a `0002` su DB
   scratch; 3 trigger FTS presenti dopo l'upgrade.
3. `npm run build` (include `tsc -b`) pulito.
4. `git add -A`, poi `git grep -i patrimon -- '*.py' '*.ts' '*.tsx'` → nessun match (codice **e**
   test; `git add -A` prima, altrimenti i file non tracciati sfuggono — difetto già visto in F13).
5. `git grep -E "GOOGLE_API_KEY|GEMINI_API_KEY"` → ogni occorrenza deve stare in un **divieto**
   (CLAUDE.md, ADR); nessuna in codice, test o configurazione.
6. Hook pre-commit: il test di T3 verde.
7. **Gate arm64 sull'immagine finale** (lo schema cambia): build `linux/arm64` su un tag **tutto
   suo**, `personal-portfolio-backend:debt-arm64` — **mai** `personalportfolio-backend:*`, che è
   lo spazio dei nomi della produzione. Esecuzione **fuori da compose**, con il minimo
   indispensabile montato:

   ```bash
   docker run --rm --platform linux/arm64 --name pp-debt-arm64 -p 8002:8000 \
     -v <scratch-arm64>/data:/data personal-portfolio-backend:debt-arm64
   ```

   Nessun `--env-file`, nessun mount di `secrets/`, nessun `data/` o `backups/` reale: il solo
   volume è una directory di scratch con un **DB vuoto**, e la porta è `8002` (8000 è la
   produzione, 8001 è `pp-debt`). Verifiche: `alembic 0001→0007`, `/health` `phase:"14"`,
   `0.1.0-phase14.1` in `/openapi.json`, `PRAGMA compile_options` con `ENABLE_FTS5` + virtual
   table fts5 di prova (**mai** `SELECT fts5_version()`: non esiste). In Git Bash il `docker run`
   va prefissato con `MSYS_NO_PATHCONV=1` (path mangling, incidente già visto in F7).
8. `docker compose config` valido.
9. **Ultimo gate, dopo tutti gli altri — immagine di produzione invariata**:
   `docker image inspect personalportfolio-backend:latest --format '{{.Id}}'` deve dare l'id
   registrato prima della **prima** build del branch. Va per ultimo di proposito: è la build
   arm64 del gate 7 il candidato più probabile a sporcare l'immagine di produzione, quindi il
   controllo deve venire **dopo** di essa, non prima.

### Merge e passo post-merge sul DB vivo

Merge `--no-ff` su `master` solo con l'ok dell'utente; nessun push salvo richiesta esplicita.

**Il DB vivo passa a `0007` solo dopo il merge**, in questa sequenza e **solo su ok dell'utente**:

0. **controllo preventivo, dentro il container** (`docker exec pp-backend python -c "..."`, stessa
   ragione del §4: il DB è in WAL su bind mount): `PRAGMA foreign_key_check` **vuoto** e
   `PRAGMA integrity_check` = `ok` sul DB vivo. `env.py` esegue `foreign_key_check` su **tutto** il
   DB **dopo ogni run che applica migration** (rettifica ADR-0037 p.3, debito 16): un riferimento
   pendente preesistente farebbe fallire proprio il run 0006→0007 (la migration resta committata,
   il container esce una volta e al riavvio riparte). **Esito non vuoto → STOP**, niente rebuild;
1. backup preventivo dallo stack di produzione ancora a `0006` — **via `POST /backup`**, cioè
   fatto dal backend stesso dall'interno del container, non da un comando sull'host (stessa
   ragione del §4: un bind mount con WAL non si apre dall'host). Verificare `drive_uploaded` e la
   coppia `.db`/`.xlsx` in `backups/`. **Poi copiare quella coppia** in
   `data/archive/portfolio-pre-0007-<data>.db` (+ `.xlsx`): sono file di backup, non il DB vivo,
   non sono in WAL, la copia da host è sicura. La rotazione (`backup_retention`, configurabile da
   `/settings`) non deve poter far uscire dal perimetro l'unica copia pre-migration;
2. **ritaggare l'immagine di produzione pre-merge** come punto di ritorno:
   `docker tag personalportfolio-backend:latest personalportfolio-backend:pre-0007`, e annotare
   l'id (`docker image inspect ... --format '{{.Id}}'`). Senza questo tag il rebuild del passo 4
   rende irraggiungibile l'unica immagine che gira su `0006`;
3. `docker compose down`;
4. `docker compose up -d --build` → il `CMD` applica `alembic upgrade head` = `0007`;
5. verifica in sola lettura: `/health` `phase:"14"`, `version` `0.1.0-phase14.1`, `alembic current`
   = `0007`, `PRAGMA integrity_check` = `ok`, conteggio transazioni invariato, cronologia chat
   invariata, **più** (review mirata sul debito 16, I-1: il check FK ora produce un solo avvio
   fallito e poi un avvio regolare, quindi `/health` verde non basta a escluderlo):
   `PRAGMA foreign_key_check` **vuoto** (via `docker exec pp-backend python -c ...`),
   `docker inspect -f '{{.RestartCount}}' pp-backend` = `0`, e **nessuna** riga
   `foreign_key_check non vuoto` in `docker compose logs backend`. Esito negativo → STOP e
   rollback come sotto.

**Rollback se il passo 5 va male.** Non si usa `POST /backup/restore`: ADR-0034 impone
`alembic upgrade head` dopo la copia, quindi il restore **ri-applicherebbe `0007`** sul file appena
riportato a `0006` — esattamente ciò da cui si sta tornando indietro. Sequenza corretta, a
container **fermo**:

1. `docker compose down`;
2. **spostare** il DB a `0007` e i suoi side file `-wal`/`-shm` (container già fermo) in
   `data/archive/portfolio-0007-failed-<ts>.db` (+ `-wal`/`-shm`): è l'unica copia dello stato
   fallito, utile alla diagnosi, **non si cancella**; poi ripristinare
   **su un file nuovo** (il path originale, ora libero) con la **sqlite backup API** (`python -I` su uno script di scratch,
   `sqlite3.connect(backup).backup(sqlite3.connect(<file nuovo>))`). Mai un backup API sopra un
   file esistente che potrebbe portarsi dietro un WAL residuo, e mai una copia di file.
   Qui — a differenza del §4 — l'host va bene: il container è **fermo**, nessun altro processo
   tiene il DB, e i side file sono già stati spostati al punto precedente, quindi non c'è alcuno
   stato WAL condiviso fra host e VM da tenere coerente;
3. **ritag obbligatorio** `docker tag personalportfolio-backend:pre-0007
   personalportfolio-backend:latest`, poi `docker compose up -d` **senza `--build`**. Il ritag
   non è un'alternativa all'override: compose ricava il nome dell'immagine dal nome del progetto
   e non da una variabile, quindi senza ritag ripartirebbe l'immagine con `0007`. Subito dopo:
   `docker compose images` deve mostrare per `backend` **l'id annotato al passo 2**;
4. verifica: `alembic current` = `0006`, `/health` `phase:"14"` con `version` `0.1.0-phase14`,
   `PRAGMA integrity_check` = `ok`, conteggio transazioni pari a quello del backup.

**Dopo un rollback non si ricostruisce da `master`**, che a quel punto contiene `0007`. Deciso con
l'utente: la produzione **resta sull'immagine `:pre-0007`** finché il difetto non è corretto su un
branch di fix, che poi arriva con un merge normale. Niente revert del merge: `master` non si tocca
e la catena Alembic resta lineare.

## 10. Vincoli

`.env`, `.env.example` e `secrets/`: mai letti, scritti o nominati dagli agenti. CLI docker
(niente MCP). I subagent non hanno shell: test, build e gate li esegue il main. Test e migration
**solo** su DB scratch; sul DB vivo solo letture read-only. Niente heredoc: `Write`/`Edit`.
Dubbi → STOP e chiedi.

## 11. Esito (2026-10-24)

Branch `debt-sweep` completato; **non mergiato, non pushato** (merge e passo post-merge sul DB vivo
solo su ok esplicito dell'utente). Ledger completo, con ogni `Ruling:`, in
`.superpowers/sdd/debt-sweep-plan/progress.md` (git-ignored, **da non cancellare**). Review finale
whole-branch e review mirata sul debito 16: Agent tool con `model: "opus"` (claude-opus-5-5).

**Eccezioni e scostamenti dal piano** (tutti registrati nel ledger):

1. **Terza eccezione al gate 1** ("test preesistenti invariati"), approvata dall'utente a CP1:
   `backend/tests/test_backup_router.py::test_restore_runs_migrations_and_reports_applied`,
   limitatamente al **valore atteso** `migrations_applied` 4 → 5 (la `0007` si aggiunge alla catena
   da 0002) e al commento; nessuna asserzione indebolita. Il piano ne ammetteva due
   (`test_health_version` solo `version`; aggiunte di presenza nei test `caplog`, che sono 16 e
   non 15).
2. **Scostamento sul test NR1** (T5): il piano chiedeva l'identità del testo `sql` di
   `chat_sessions` a meno di `AUTOINCREMENT`; non è confrontabile (SQLAlchemy sposta la PK inline
   e il RENAME quota il nome). Si confrontano `PRAGMA table_xinfo`, trigger e indici e si verifica
   la sola presenza/assenza della parola chiave. Costo: i vincoli di tabella (CHECK/UNIQUE) non
   sono visti da `xinfo`; oggi `chat_sessions` non ne ha.
3. **Listener di Escape su `document`** (T6, fix round): il piano diceva "`onKeyDown` Escape sul
   contenitore"; si è aggiunto, **in aggiunta**, un listener `keydown` su `document` attivo solo
   mentre il dialog è aperto (cleanup simmetrico), perché il focus può finire su `<body>` (Salva
   disabilitato, dopo un 409) e `aria-modal` altrimenti mente. Stessa semantica: `setOpen(false)`,
   non `closeAndReset`.
4. **`PP_PROXY_TARGET` in T9** invece che a CP2: la costante unica (senza prefisso `VITE_`) per
   le chiavi del proxy Vite, via preferita del §8, è stata committata in T9 (le chiavi sono 10, non
   9 come scritto nella prima stesura).
5. **`::-webkit-scrollbar` come via primaria** (fix da CP2): l'utente ha chiesto pillola e hover
   e usa Chromium, che **ignora** i pseudo `::-webkit-scrollbar` se `scrollbar-color` o
   `scrollbar-width` sono impostati; le proprietà standard sono quindi confinate a Firefox con
   `@supports (-moz-appearance: none)`. Alpha del thumb 0.8 (contrasto light ≈ 3.25:1).
6. **Violazioni della regola "niente heredoc"**, dichiarate: una del main (scrittura sul ledger) e
   tre di subagent (messaggio di commit di T5, `cat >>` su `test_main_lifespan.py` nel fix T2,
   un `python -` innocuo nel fix CP2 del dialog). Nessun file di progetto è stato scritto così
   senza essere poi verificato.

**Altre decisioni approvate dall'utente nel corso del lavoro**: guardia sulla tabella temporanea
residua in `0007` (vuota → DROP, con righe → errore); `logger.info` col conteggio del rebuild FTS
(la premessa "esiste già un `logger.info`" era falsa, ADR-0036 corretto); CP2 step 2 (errore di
rete) verificato sulla SPA servita dal container su `:8001` perché con Vite il proxy risponde
5xx; debiti 12-15 lasciati come debito documentato; **debito 16 chiuso dopo la review finale**:
`foreign_key_check` in `env.py` solo se nel run sono state applicate migration (ADR-0037,
rettifica al p.3).

**Gate** (rieseguiti per intero sul HEAD che include il debito 16, perché `env.py` è nel percorso
di avvio): suite 447 test + 2 skip; `alembic heads` = `0007`, upgrade → downgrade fino a `0002` →
upgrade su DB scratch con i 3 trigger FTS presenti; `npm run build` pulito; `git add -A` poi
`git grep -i patrimon` senza match; `GOOGLE_API_KEY`/`GEMINI_API_KEY` solo come divieti nei docs;
arm64 su `personal-portfolio-backend:debt-arm64` fuori da compose (`:8002`, DB scratch vuoto):
`aarch64`, alembic 0001→0007, `/health` `phase:"14"`, `0.1.0-phase14.1` in `/openapi.json`,
`ENABLE_FTS5` + virtual table fts5, `foreign_key_check` vuoto; `docker compose config` valido;
per ultimo `personalportfolio-backend:latest` invariato (`sha256:bb8ccabe…bf31`). Tag `:debt*`
rimossi a fine giro.

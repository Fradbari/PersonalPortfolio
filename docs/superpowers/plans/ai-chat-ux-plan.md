# Piano `ai-chat-ux` — Blocco 2: chat AI, livello minimo

- Branch: `ai-chat-ux`, da `master` al commit di questo PLAN (figlio di `b498d58` = `origin/master` al
  2026-11-29; Blocco 1 `data-ops` mergiato con `fb913e5`)
- Data: 2026-11-25, riallineato il 2026-11-29 (sessione PLAN sul punto aperto: chiuso)
- ADR: **ADR-0040** (`Proposed`, rettificato il 2026-11-29 con i p.8-9; `Accepted` in T10 dopo la
  review finale); nota del 2026-11-29 su ADR-0027 (settima chiave in whitelist)
- Metodo: `superpowers:subagent-driven-development`, review dopo ogni task; **tre sessioni EXEC** con
  uno STOP fra l'una e l'altra (§9)
- Schema: **nessuna** revision; `alembic heads` resta `0008`
- `phase` resta `"14"`, `app.version` → `"0.1.0-phase14.3"`
- Dipendenze: **nessuna** dipendenza frontend nuova. Backend: `tzdata` reso esplicito in
  `backend/requirements.txt`, alla versione già presente nell'immagine di produzione (oggi arriva solo
  come dipendenza di pandas)

## 1. Contesto

L'utente segnala che la chat sembra bloccata mentre lavora e a volte risponde vuoto. ADR-0040 fissa
il livello minimo: risposta mai vuota, avviso parziale con la causa vera, attesa visibile anche fuori
dalla pagina, traccia dei tool chiusa sotto la risposta. Il 2026-11-27 è emerso un secondo difetto: il
modello non riceve la data corrente e alla domanda "questo mese" ha risposto con maggio 2025. La
rettifica del 2026-11-29 (ADR-0040 p.8-9) aggiunge la data nel prompt di sistema e il fuso dell'utente
come impostazione, usato anche per l'"oggi" della dashboard e del file di prova Drive. Il markdown
(ADR-0040 p.5) è rinviato; lo streaming SSE (p.7) resta un'evoluzione citata. Nessuno dei due fa parte
di questo piano.

## 2. Stato verificato (letto il 2026-11-29, da riconfermare in T0)

- **Base**: `master` = `origin/master` = `b498d58`; `alembic heads` = `0008`; 692 test + 2 skip. Il
  branch parte dal commit del PLAN, figlio di `b498d58` (solo documenti).
- **Adapter** `backend/app/ai/providers/gemini.py`: `SYSTEM_PROMPT` l.38-51, costante senza data;
  classe `GeminiProvider` l.83; `MAX_ITERATIONS = 5` l.84; `REQUEST_TIMEOUT_SECONDS = 30` l.85;
  `_drop_empty_assistant_turns` l.106-118; `answer` l.130; loop l.151; `system_instruction` =
  `SYSTEM_PROMPT` a l.156; tool eseguiti a l.187-198; ramo del cap a l.200-203, che ritorna
  `text=last_text` (vuoto se il modello ha chiesto solo tool) e `truncated=True` **senza** rimandare i
  risultati al modello; ritorno di difesa l.208-211; `fromisoformat` l.240.
- **Test dell'adapter** `backend/tests/test_ai_provider.py`: fake riusabili `_FakeClient`,
  `_text_interaction`, `_function_call_interaction` (l.131-162); l.181 asserisce solo che
  `system_instruction` c'è, non il suo testo; test del cap l.285-302 (l.301 `len(calls) ==
  GeminiProvider.MAX_ITERATIONS`, l.302 `len(tool_calls) == MAX_ITERATIONS`);
  `test_max_iterations_is_five` l.370-371. `answer(..., session=None)` a l.115, 170, 271, 319, 335,
  348: con `session=None` l'adapter non deve aprire una `SessionLocal`.
- **Orologio fermo, modello già in uso**: `backend/tests/test_ai_turn_clock.py:44-54` (sottoclasse di
  `datetime` con `utcnow` sostituito, applicata con `monkeypatch.setattr(modulo, "datetime", ...)`).
- **File di test che toccano il provider o `POST /ai/query`** (7): `test_ai_provider`,
  `test_ai_router`, `test_ai_sessions`, `test_ai_sessions_replica`, `test_ai_history`,
  `test_ai_turn_clock`, `test_writer_section`.
- **Tool** `backend/app/ai/tools.py`: filtro `category` a doppio dominio di `list_transactions`
  (`category_raw` oppure `Category.name`) l.73-85; `get_insights` l.116-145 (solo `date_from`,
  `date_to`, `account`, `type`); `TOOLS` l.162-167; dichiarazione di `get_insights` l.219-252.
  `test_ai_tools.py` l.353-415: nessun token di scrittura nel registry, 4 tool, nessuna persistenza
  chat.
- **Servizio insights** `backend/app/services/insights.py`: `monthly_trend` l.25,
  `category_breakdown` l.63, `balance_by_account` l.103; `resolve_window_start` l.141-149 (funzione di
  calendario, nessun orologio dentro); `panels_summary` l.317; l.350
  `else resolve_window_start(months=months, now=datetime.utcnow())`.
- **Router insights** `backend/app/routers/insights.py`: `GET /insights` l.24, `GET /insights/panels`
  l.51, chiamata a `panels_summary` l.66. `backend/tests/test_insights.py`: 5 test F5 (l.64, 78, 88,
  101, 111).
- **Router ai** `backend/app/routers/ai.py`: provider non configurato → 400 (l.51), errore del
  provider → 502 (l.52); `_next_turn_instant` l.84-96 (`utcnow` a l.92: istanti in UTC, invariati);
  `query` l.99-172; sezione del writer l.129-165; `content=answer.text`, `truncated=answer.truncated`
  l.159-160; risposta `answer`/`tools_used`/`truncated`/`session_id` l.167-172; refresh della replica
  l.238 e l.260.
- **Impostazioni** `backend/app/services/settings.py`: `WHITELIST` l.27-64 (6 chiavi, voci `type`,
  `default`, `env_attr`, `applies_when`); `_coerce` l.71-81; `get_effective` l.95-123, che con
  `session=None` apre una `SessionLocal` (l.108-110); `set_values` l.126-147, **nessuna** validazione
  per chiave. `backend/app/routers/settings.py`: chiave fuori whitelist → 400 (l.79); `ValueError` da
  `set_values` → 422 con `detail=str(exc)` (l.81-87). `test_settings_service.py:25-26` fissa le 6
  chiavi; `test_settings_router.py:62` confronta con `WHITELIST` stesso e resta intatto.
- **Altri "adesso"**: `backend/app/drive.py:207` `stamp = datetime.now().strftime("%Y%m%d_%H%M%S")`
  nel nome del file di prova; `run_gdrive_probe(token_path, folder_id)` l.163, chiamata da
  `routers/backup.py:202`; fake a 2 argomenti in `test_backup_router.py:426`. Restano in UTC per scelta
  (Registro, R-02 e R-03): `backup.py:96`, `transactions.py:142`, default di `models.py`,
  `routers/ai.py:92`, `services/settings.py:134`, `routers/backup.py:76`.
- **Test che calcolano "adesso" con `datetime.utcnow()`**: `test_insights_panels.py:160`,
  `test_insights_panels_service.py:464` e `:495`.
- **Pagina** `frontend/src/pages/AiAssistant.tsx`: `formatDate` l.61-66; `ToolTrace` l.68-88, sempre
  aperta sotto il titolo "Risposta"; `useMutation` l.161-186 senza `mutationKey`, variabili
  `{ q, from }`; `onSuccess` l.167-174 **nelle opzioni di `useMutation`** (gira anche a pagina
  smontata) con `setQuestion('')` l.170 e `setSession(data.session_id)` l.171 → `setSearchParams`:
  una risposta che arriva su un'altra pagina può riportare l'utente su `/assistente-ai`; `onError`
  l.175-184 (stesso rischio con `setSession(null, true)`); `onSettled` l.185;
  `setPendingQuestion(q)` l.213; testo dell'utente grezzo l.336; avviso di `truncated` "dati troncati"
  l.341-344; testo assistant grezzo `whitespace-pre-wrap` l.347; bolla della domanda in sospeso già
  presente l.353-358; pulsante "Sto pensando..." l.371.
- **Altre pagine**: `Settings.tsx`, chiave `ai_history_max_turns` a l.38, 98-99, 122, 135, 246-254
  (modello per il campo nuovo); `Sidebar.tsx:11` voce `/assistente-ai` (`NavLink`, l.22-32);
  `frontend/src/lib/queryClient.ts:4` `QueryClient` unico per l'app; `api.ts` senza `AbortSignal`.
  `@tanstack/react-query` ^5.101.2 (`useMutationState` disponibile), `react-router-dom` ^7.18.1.
- **Frontend**: nessun test runner (script `dev`, `build` = `tsc -b && vite build`, `lint` = `oxlint`).
  Le verifiche del frontend sono build, lint, grep e controllo visivo al CP. Il dev server legge
  `PP_PROXY_TARGET` (`frontend/vite.config.ts:10`).
- **Immagine**: `backend/Dockerfile` l.3 `node:20-slim`, l.11 `python:3.12-slim`, nessun `TZ`: il
  container gira in UTC. `backend/requirements.txt` l.5 `pandas==2.2.3`; `tzdata` non è esplicito.

## 3. Decisioni finali (ADR-0040, rettificato il 2026-11-29)

1. All'ultima iterazione con richieste di tool: esecuzione dei tool, poi **una** chiamata finale
   **senza tool** che rimanda i risultati e chiede di rispondere con i dati raccolti. Testo vuoto →
   testo fisso che suggerisce di restringere la domanda. `truncated` vero in entrambi i casi.
   `MAX_ITERATIONS` resta 5; le chiamate al provider per domanda diventano al più 6.
2. `truncated` invariato nel significato e nello schema; cambia solo il testo dell'avviso in UI.
3. `category` opzionale su `get_insights`, stesso filtro a doppio dominio di `list_transactions`;
   `GET /insights` byte-identico; registry invariato (4 tool, sola lettura).
4. Domanda subito visibile e textarea svuotata; tempo trascorso e frasi legate solo al tempo, con una
   frase oltre i 200 s; `prefers-reduced-motion`; **nessun** pulsante Annulla. L'attesa resta
   visibile fuori dalla conversazione di partenza e dopo un cambio pagina (stato dalla cache delle
   mutation, indicatore nella sidebar); una sola domanda in corso in tutta l'app; una risposta che
   arriva su un'altra pagina non porta via l'utente da quella pagina. **Rettifica D1 (2026-11-29,
   T8b)**: regola "ogni domanda finisce con un esito visibile" (risposta, errore o avviso di mancata
   risposta, mai in silenzio); limite di attesa lato pagina `ASK_WAIT_LIMIT_MS` = 240 s, cioè
   (5 + 1) × 30 s di `gemini.py:107-108` più 60 s di margine, taglio della pagina e non garanzia sul
   server (l'SDK ritenta da solo: il massimo teorico supera i 180 s); allo scadere avviso, testo nella
   textarea, "Chiedi" attivo, indicatore spento, **ancora nessun Annulla**; risposta tardiva che
   aggiorna la conversazione senza navigare; risposta 200 con turno assente mostrata dai dati
   ricevuti con una nota; esito visibile anche a pagina smontata; la frase dei 200 s non dice più
   "puoi riprovare".
5. Markdown: **rinviato**, evoluzione citata (Registro, R-01). Il testo assistant resta
   `whitespace-pre-wrap`.
6. Traccia dei tool sotto la risposta, in un `<details>` chiuso di default.
7. Streaming SSE: evoluzione citata, fuori dal piano.
8. **Data corrente nel prompt di sistema**: una riga con giorno della settimana in italiano e data ISO
   (per esempio "Oggi è martedì 2026-12-01."), calcolata **una volta per domanda** all'inizio di
   `answer()`, uguale in tutte le chiamate della domanda, finale compresa. Giorno da una tupla costante,
   mai `strftime("%A")`. Verso il provider escono solo data e giorno, mai il nome del fuso. Con
   `session=None` vale il fuso di default e non si apre alcuna sessione sul DB. `SYSTEM_PROMPT`,
   contratto `AIProvider`, registry e contenuto salvato restano invariati.
9. **Fuso dell'utente in `/impostazioni`**: chiave `timezone`, default `Europe/Rome`, nessuna
   variabile d'ambiente; validata in scrittura (422, niente scritto); un valore non valido trovato nel
   DB dà il default e un `warning`, mai un 500. Modulo unico `app/services/clock.py`. Lo usano la
   chat, la finestra di default dei pannelli (`insights.py:350`) e il nome del file di prova Drive
   (`drive.py:207`, sempre nel fuso di default: Registro, R-07). Gli istanti salvati restano in UTC.

## 4. Stack di prova `pp-aiux`

> **Lo stack di produzione non si ricostruisce mai dal branch.** Ogni verifica che richiede un
> container gira sullo stack separato `pp-aiux`, stesso modello di `data-ops` §4.

**Directory `<scratch>`**: temporanea, **fuori dal repo e fuori da qualunque cartella sincronizzata da
OneDrive** (debito 18), per esempio sotto la directory temporanea dell'utente. Path assoluto annotato
nel ledger; si cancella in T9 insieme al `down -v` dello stack. Ogni file nella scratch (override,
script) si scrive con `Write`, mai con heredoc.

**Due override** (path dei volumi **assoluti**), identici salvo una riga:

- `<scratch>/docker-compose.aiux.yml`: con `AI_PROVIDER` vuoto. È quello di tutto il CP;
- `<scratch>/docker-compose.aiux-gemini.yml`: identico ma **senza** la riga di `AI_PROVIDER`, quindi
  la configurazione del provider arriva dal compose come in produzione (gli agenti non la leggono). Si
  usa **solo** nel passo Gemini del CP, dopo l'ok dell'utente.

Contenuto comune:

- `image: personal-portfolio-backend:aiux`: tag distinto, mai `personalportfolio-backend:*`;
- `container_name: pp-aiux-backend`;
- `ports: !override ["8001:8000"]`, **con** `!override` (senza, le liste si sommano e lo stack di
  prova pubblicherebbe anche `8000`). Compose ≥ 2.24 richiesta: se è più vecchia, STOP;
- volumi su directory di scratch per i target `/data`, `/replica`, `/backups` (mai `./backups` reale);
- Drive disattivato: la variabile d'ambiente del token OAuth a stringa vuota (il nome sta in
  `config.py`, nessun path nel file).

**DB dello stack**: per T0-T8 e per il CP senza Gemini, file scratch **vuoto**, migrato a head
all'avvio del container. La copia del DB vivo serve **solo** al passo Gemini del CP.

```bash
# 1. id dell'immagine di produzione PRIMA di qualunque build (si riasserisce come ultimo gate)
docker image inspect personalportfolio-backend:latest --format '{{.Id}}'
# 2. controllo delle porte: deve stampare solo 8001 (solo il campo ports, mai il config completo)
docker compose -p pp-aiux -f docker-compose.yml -f <scratch>/docker-compose.aiux.yml config --format json | python -c "import json,sys; print(json.load(sys.stdin)['services']['backend']['ports'])"
# 3. controllo dei volumi: deve stampare True per i tre target, nient'altro
docker compose -p pp-aiux -f docker-compose.yml -f <scratch>/docker-compose.aiux.yml config --format json | python -c "import json,os,sys; n=lambda p: os.path.normcase(os.path.normpath(p)); s=n(sys.argv[1]); v=json.load(sys.stdin)['services']['backend']['volumes']; print({t: any(x.get('target')==t and n(x.get('source','')).startswith(s) for x in v) for t in ('/data','/replica','/backups')})" "<scratch>"
# 4. stack separato, solo il backend (Metabase mai avviata)
docker compose -p pp-aiux -f docker-compose.yml -f <scratch>/docker-compose.aiux.yml up -d --build backend
# 5. a fine verifica
docker compose -p pp-aiux -f docker-compose.yml -f <scratch>/docker-compose.aiux.yml down
```

Se il passo 2 mostra `8000` o il passo 3 un `False`: STOP, niente `up`. Lo stesso controllo si ripete
con l'override Gemini prima di usarlo.

**Copia del DB vivo** (solo passo Gemini del CP), **solo dopo l'ok esplicito dell'utente, chiesto prima
della copia**; senza ok: STOP. È l'unico accesso al DB vivo del blocco. Si fa dentro il container di
produzione, in sola lettura (motivazione in `debt-sweep` §4: bind mount e WAL):

```bash
docker exec pp-backend python -c "import sqlite3; s=sqlite3.connect('file:/data/portfolio.db?mode=ro', uri=True); d=sqlite3.connect('/tmp/pp-aiux-copy.db'); s.backup(d); d.close(); s.close()"
docker cp pp-backend:/tmp/pp-aiux-copy.db <scratch>/data-gemini/portfolio.db
docker exec pp-backend rm /tmp/pp-aiux-copy.db
```

Prima dell'`up`, sulla copia, uno script `<scratch>/prep_copy.py` scritto con `Write` ed eseguito dal
python dell'host (`python -I <scratch>/prep_copy.py <scratch>/data-gemini/portfolio.db`): stampa
`PRAGMA integrity_check` (deve essere `ok`, altrimenti STOP) e scrive nella tabella `settings` la riga
`backup_on_startup` = `false` (formato di `_to_storage_string`, `services/settings.py:84-92`; ADR-0027
p.3: DB > env). L'override Gemini monta `<scratch>/data-gemini` su `/data`.

## Punti aperti prima dell'EXEC

Nessuno. Il punto registrato il 2026-11-27 (il modello non riceve la data corrente) è chiuso dalla
sessione PLAN del 2026-11-29: ADR-0040 p.8 (data nel prompt di sistema) e p.9 (fuso in
`/impostazioni`), con le scelte dell'utente. I rinvii e le voci scartate sono nel Registro in coda.

## 5. Task — backend (EXEC 1)

### T0 — Branch e verifiche di partenza [main]

`git switch -c ai-chat-ux` da `master` pulito al commit del PLAN (`git rev-parse master~1` =
`b498d58`, `git diff --stat b498d58 master` solo sui 4 documenti del PLAN). Nel ledger: id dell'immagine di produzione
(§4 passo 1), numero di test della suite, versione di `tzdata` nell'immagine di produzione
(`docker exec pp-backend python -c "import importlib.metadata as m; print(m.version('tzdata'))"`, sola
lettura dei metadati, nessun accesso al DB) e nel venv del backend. Se le due versioni differiscono, il
venv si allinea a quella dell'immagine (`pip install tzdata==<versione>`), annotato nel ledger.

Verifica: `git status --short` vuoto; `cd backend && python -m pytest -q` verde (numero registrato);
`cd backend && alembic heads` → una riga, `0008`;
`cd backend && python -c "from zoneinfo import ZoneInfo, available_timezones; ZoneInfo('Europe/Rome'); assert 'Europe/Rome' in available_timezones()"`
senza errori; righe del §2 riconfermate (se non corrispondono: STOP).

### T1 — Fuso dell'utente [ai-agent]

ADR-0040 p.9, nota del 2026-11-29 su ADR-0027. File: nuovo `backend/app/services/clock.py`;
`backend/app/services/settings.py`; `backend/requirements.txt`; nuovo `backend/tests/test_clock.py`;
`backend/tests/test_settings_service.py` (solo l'eccezione dichiarata).

- `clock.py`, solo libreria standard al livello del modulo:
  - `DEFAULT_TZ = "Europe/Rome"`;
  - `_utcnow() -> datetime`: `datetime.now(timezone.utc)`, aware. È **l'unico** punto da sostituire
    nei test;
  - `validate_timezone(name) -> str`: accetta solo una stringa presente in
    `zoneinfo.available_timezones()` (insieme in cache con `functools.lru_cache`), quindi il confronto
    è esatto e uguale su Windows e su Linux; qualunque altra cosa → `ValueError` con un messaggio
    fisso ("Fuso orario non valido: usa un nome IANA, per esempio Europe/Rome."), che **non** ripete il
    valore ricevuto. `ZoneInfoNotFoundError` è un `KeyError`: non deve uscire dal modulo;
  - `default_tz() -> ZoneInfo`;
  - `user_tz(session) -> ZoneInfo`: con `session is None` ritorna `default_tz()` **senza** chiamare
    `get_effective` (che aprirebbe una `SessionLocal`, `settings.py:108-110`); altrimenti legge
    `get_effective("timezone", session)` con import locale (nessun import circolare: `settings.py`
    importa `validate_timezone` da `clock`). Un valore non valido nel DB → `logger.warning` senza il
    valore, poi `default_tz()`;
  - `local_now(tz) -> datetime`: `_utcnow().astimezone(tz).replace(tzinfo=None)`, naive come le date
    del DB.
- `services/settings.py`: settima chiave `"timezone"` (`type: str`, `default: "Europe/Rome"`,
  `env_attr: None`, `applies_when: "immediato, dalla domanda successiva"`, `validate:
  validate_timezone`). Voce `validate` **opzionale**: le altre sei chiavi non la hanno e non cambiano.
  `set_values` valida **tutte** le chiavi del mapping prima di scrivere qualunque riga; un
  `ValueError` → niente scritto (il router lo traduce già in 422, `routers/settings.py:83-87`).
- `requirements.txt`: `tzdata==<versione annotata in T0>`.

**Eccezione dichiarata**: `test_settings_service.py:25-26`, l'insieme atteso passa da 6 a 7 chiavi
(aggiunta di `"timezone"`) e il nome del test da `..._six_expected_keys` a `..._seven_expected_keys`.
Nient'altro nel file cambia.

Test nuovi in `tests/test_clock.py`, a orologio fermo (`monkeypatch.setattr(clock, "_utcnow", ...)`):

- 2026-11-30T23:30Z, `Europe/Rome` → `2026-12-01` (CET: mezzanotte e cambio di mese);
- 2026-06-30T22:30Z → `2026-07-01` (CEST);
- 2026-12-31T23:30Z → `2027-01-01` (cambio d'anno);
- 2026-11-30T22:59:59Z → `2026-11-30` (un secondo prima della mezzanotte italiana);
- 2026-10-24T22:30Z → `2026-10-25` (notte del cambio d'ora);
- `validate_timezone`: `"Europe/Rome"` accettato; `"Mars/Olympus"`, `""`, `"../etc/passwd"`,
  `"Europe"`, `"europe/rome"`, `None` → `ValueError`, mai `KeyError`;
- `user_tz(None)` → `Europe/Rome` con `services.settings.SessionLocal` sostituita da una factory che
  solleva;
- `PUT /settings` con `{"timezone": "Mars/Olympus"}` → 422, detail senza il valore inviato; `GET
  /settings` invariato; con `{"timezone": "Mars/Olympus", "ai_history_max_turns": 3}` → 422 e nessuna
  delle due chiavi scritta;
- `PUT /settings` con `{"timezone": "America/New_York"}` → 200, `GET` lo mostra con `source` `db`;
- valore non valido scritto direttamente nella tabella `settings` → `user_tz(session)` dà
  `Europe/Rome` e un record `WARNING` (`caplog`) che non contiene il valore.

Verifica: `cd backend && python -m pytest tests/test_clock.py tests/test_settings_service.py tests/test_settings_router.py -q`
verde; `git diff master -- backend/requirements.txt` = una sola riga aggiunta (`tzdata==`).

### T2 — Data corrente nel prompt di sistema [ai-agent]

ADR-0040 p.8. File: `backend/app/ai/providers/gemini.py`; `backend/tests/test_ai_provider.py` (solo
test nuovi in coda).

- Tupla costante `_WEEKDAYS_IT = ("lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato",
  "domenica")` e funzione `current_date_line(today: date) -> str` → `"Oggi è <giorno> <YYYY-MM-DD>."`.
- All'inizio di `answer()`, **prima** del loop e una sola volta:
  `today = clock.local_now(clock.user_tz(session)).date()` e
  `system = SYSTEM_PROMPT + "\n\n" + current_date_line(today)`. Ogni chiamata del loop usa `system`
  come `system_instruction` (l.156). `SYSTEM_PROMPT` resta costante.
- Nessun altro dato aggiunto al prompt: niente nome del fuso, niente orario, niente impostazioni.

Test nuovi:

- la `system_instruction` della prima chiamata `startswith(SYSTEM_PROMPT)` e contiene la riga della
  data;
- orologio fermo a 2026-11-30T23:30Z, `session=None` → `"Oggi è martedì 2026-12-01."`;
- sessione con `timezone` = `America/New_York` e orologio a 2026-12-01T03:30Z → `"Oggi è lunedì
  2026-11-30."` (con il default sarebbe il 1° dicembre: prova che il fuso viene dalla sessione);
- `current_date_line` sui 7 giorni di una settimana nota (2026-11-30 lunedì … 2026-12-06 domenica);
- orologio che scavalca la mezzanotte: `_utcnow` restituisce 2026-11-30T22:59:59Z alla prima lettura e
  2026-11-30T23:00:01Z alle successive, fake con tool per 3 iterazioni e poi testo → tutte le
  `system_instruction` identiche, tutte con `2026-11-30`;
- `session=None` con `services.settings.SessionLocal` sostituita da una factory che solleva →
  `answer()` completa senza errori;
- nessuna `system_instruction` contiene `"Europe"`, `"America"` o `"/"` dopo `SYSTEM_PROMPT`
  (verso il provider escono solo data e giorno).

Verifica: `cd backend && python -m pytest tests/test_ai_provider.py tests/test_clock.py -q` verde.

### T3 — Risposta finale forzata [ai-agent]

ADR-0040 p.1. File: `backend/app/ai/providers/gemini.py`; `backend/tests/test_ai_provider.py` (test
nuovi in coda + l'eccezione dichiarata).

- Costanti di classe nuove: `FINAL_ANSWER_INSTRUCTION` (rispondi ora con i dati già raccolti, di'
  cosa manca, non chiedere altri tool) e `FALLBACK_TEXT` ("Non sono riuscito a completare l'analisi
  entro il limite di passaggi. Prova a restringere la domanda: un mese, una categoria o un conto.").
  `MAX_ITERATIONS` resta 5 (`test_max_iterations_is_five` intatto).
- Ramo di l.200-203: invece di ritornare, chiamata finale con `input` = i `function_result` appena
  prodotti, `previous_interaction_id` = id dell'ultima interazione, **senza** la chiave `tools`, con
  `system_instruction` = `system` di T2 (stessa riga della data) + `"\n\n"` +
  `FINAL_ANSWER_INSTRUCTION`. Eventuali `function_call` in quella risposta **non** si eseguono. Testo
  vuoto o solo spazi → `FALLBACK_TEXT`.
- **Errore della sola chiamata finale** (eccezione del client o risposta di forma inattesa):
  `logger.warning` senza il testo della domanda, poi `FALLBACK_TEXT` con `truncated=True`, mai 502. Gli
  errori delle chiamate 1-5 restano `AIProviderError` → 502 come oggi.
- Il ritorno di difesa a l.208-211 resta.
- Conseguenza dichiarata: `FALLBACK_TEXT` viene persistito come messaggio assistant non vuoto, quindi
  `_drop_empty_assistant_turns` non lo scarta e torna nella cronologia inviata al provider. È un
  testo onesto, e al modello serve sapere che la domanda precedente non ha avuto risposta.

**Eccezione dichiarata**: `test_ai_provider.py:301`, da `== GeminiProvider.MAX_ITERATIONS` a
`== GeminiProvider.MAX_ITERATIONS + 1`. Il resto del test (l.300 e 302) non cambia.

Test nuovi:

- fake che chiede sempre un tool → `len(calls) == MAX_ITERATIONS + 1`; l'ultima chiamata non ha la
  chiave `tools`, ha `previous_interaction_id` e `input` fatto di `function_result`;
  `text == FALLBACK_TEXT`; `truncated is True`; `len(tool_calls) == MAX_ITERATIONS`;
- la `system_instruction` della chiamata 6 `startswith` quella della chiamata 1 (stessa data) e
  finisce con `FINAL_ANSWER_INSTRUCTION`; con l'orologio che scavalca la mezzanotte fra la chiamata 1 e
  la 6, la data è quella della chiamata 1;
- fake che chiede tool per 5 iterazioni e poi risponde con testo → quel testo, `truncated is True`;
- chiamata finale che solleva → `FALLBACK_TEXT`, `truncated is True`, nessuna eccezione, nessun
  record di log con il testo della domanda;
- chiamata finale con testo di soli spazi → `FALLBACK_TEXT`;
- domanda risolta prima del cap → nessuna chiamata finale (i test di l.165-283 restano intatti e
  verdi).

Verifica: `cd backend && python -m pytest tests/test_ai_provider.py tests/test_ai_router.py tests/test_ai_sessions.py tests/test_ai_sessions_replica.py tests/test_ai_history.py tests/test_ai_turn_clock.py tests/test_writer_section.py -q`
verde (i 7 file del §2).

**Review dopo T3** [main → `Agent`, `model: "opus"`]. Il main salva il diff con
`git diff master...HEAD -- backend > <scratch>/review-t3.diff` (redirezione, non heredoc) e lo passa
al revisore, che lo legge con `Read` insieme ai file citati, **senza** le conclusioni del main. Il
revisore non usa Bash e non modifica file. Prescrizioni, ciascuna con esito e `file:riga`:

1. **una sola data per domanda**: la data si calcola una volta, prima del loop, e la stessa riga va in
   tutte le chiamate, finale compresa;
2. **nessuna `SessionLocal` con `session=None`**: nessun percorso da `answer(..., session=None)` arriva
   a `get_effective` o a una `SessionLocal`;
3. **solo data e giorno verso il provider**: nessun nome di fuso, orario, impostazione o altro valore
   nuovo in `system_instruction`, `input` o negli altri campi della richiesta.

Ogni rilievo si chiude prima di T4 (correzione con test, oppure voce nel Registro con il motivo).

Verifica: rapporto della review nel ledger con le tre prescrizioni e il loro esito.

### T4 — `category` su `get_insights` [ai-agent]

ADR-0040 p.3. File: `backend/app/services/insights.py`; `backend/app/ai/tools.py`;
`backend/app/ai/providers/gemini.py` (solo `SYSTEM_PROMPT`); `backend/tests/test_ai_tools.py` (solo
test in coda).

- `services/insights.py`: helper `category_clause(category)` con il filtro di `tools.py:73-85`
  spostato qui; `list_transactions` lo riusa con comportamento identico. `monthly_trend`,
  `category_breakdown` e `balance_by_account` ricevono `category: str | None = None` come **ultimo**
  argomento keyword; il filtro si applica solo se non è `None`. Nessun'altra funzione del modulo
  cambia.
- `tools.get_insights`: parametro `category`, passato a tutte e tre le funzioni. Dichiarazione
  (l.219-252): la proprietà `category` con la stessa descrizione di `list_transactions`.
- `SYSTEM_PROMPT`: per una domanda su una categoria si usa `get_insights` con `category`;
  `list_transactions` serve per elencare righe, non per sommare.
- `backend/app/routers/insights.py` **non** si tocca.

Test: `get_insights(category=<raw>)` filtra trend, breakdown e saldo per conto; il nome canonico di
una categoria riconciliata trova le stesse righe del raw; `category=None` dà lo stesso risultato di
oggi; la dichiarazione contiene `category`; registry ancora a 4 tool; test di `test_ai_tools.py:353-415`
intatti.

Verifica: `cd backend && python -m pytest tests/test_ai_tools.py tests/test_ai_provider.py tests/test_insights.py tests/test_insights_service.py tests/test_insights_panels.py tests/test_insights_panels_service.py -q`
verde e `git diff --stat master -- backend/app/routers/insights.py` vuoto.

### T5 — "Oggi" nel fuso fuori dalla chat [ai-agent]

ADR-0040 p.9 (dashboard, ADR-0030; probe Drive, ADR-0031). File: nuovo
`backend/tests/test_insights_tz_regression.py`; `backend/app/services/insights.py` (solo l.350);
`backend/app/drive.py` (solo l.207); le tre righe dei test dichiarate sotto.

Ordine obbligatorio:

1. **Prima** della modifica, test di non regressione nuovo, a orologio fermo lontano dalla mezzanotte
   (2026-11-15T12:00:00Z, cioè le 13:00 a Roma, stesso giorno e stesso mese in UTC e nel fuso). Una
   fixture ferma **entrambi** gli orologi allo stesso istante: `app.services.insights.datetime` con la
   sottoclasse di `datetime` del modello di `test_ai_turn_clock.py:44-54` (`utcnow` →
   `datetime(2026, 11, 15, 12, 0, 0)`; `monkeypatch.setattr(..., raising=False)`, così la fixture non
   cambia se dopo la modifica il modulo non importa più `datetime`) e `app.services.clock._utcnow` →
   `datetime(2026, 11, 15, 12, 0, 0, tzinfo=timezone.utc)`. DB in memoria con transazioni fisse
   (dentro il mese corrente, nei mesi precedenti dentro la finestra, fuori dalla finestra di 12 mesi e
   di 6 mesi). Asserzioni: la risposta JSON di `GET /insights` e di `GET /insights/panels` (senza
   parametri e con `months=6`) è **uguale a un letterale** scritto nel test, nessun valore calcolato a
   runtime. Il test si esegue e si vede verde sul codice **prima** della modifica, poi si committa da
   solo.
2. `services/insights.py:350`: `now=clock.local_now(clock.user_tz(session))` al posto di
   `datetime.utcnow()`. `resolve_window_start` non cambia.
3. `drive.py:207`: `stamp = clock.local_now(clock.default_tz()).strftime("%Y%m%d_%H%M%S")`. Sempre il
   fuso di default (Registro, R-07): **firma di `run_gdrive_probe` invariata**, nessun accesso al DB,
   nessuna modifica a `test_backup_router.py`.
4. Il test del passo 1 resta verde **senza alcun ritocco**.

**Eccezioni dichiarate**, limitate al modo in cui il test calcola "adesso" (nessuna asserzione
toccata): `test_insights_panels.py:160`, `test_insights_panels_service.py:464` e `:495`, da
`now = datetime.utcnow()` a `now = clock.local_now(clock.default_tz())` (il DB dei test non ha la
chiave `timezone`, quindi il servizio usa il default), più la riga di import di `clock` in ciascuno
dei due file. Motivo: con il servizio nel fuso e il test in UTC, fra le 22 o le 23 UTC e la mezzanotte
dell'ultimo giorno del mese test e servizio vedrebbero due mesi diversi.

Verifica: `cd backend && python -m pytest tests/test_insights_tz_regression.py tests/test_insights.py tests/test_insights_service.py tests/test_insights_panels.py tests/test_insights_panels_service.py tests/test_gdrive_probe.py tests/test_backup_router.py -q`
verde; `git diff <commit del passo 1> HEAD -- backend/tests/test_insights_tz_regression.py` vuoto;
`git grep -n "datetime.now()" -- backend/app` vuoto; `git diff -U0 master -- backend/tests/test_insights_panels.py backend/tests/test_insights_panels_service.py`
mostra solo righe `now =` e l'import di `clock`.

**STOP di fine EXEC 1** (§9): suite completa verde, ledger aggiornato, nessun frontend toccato.

## 6. Task — frontend e CP (EXEC 2)

### T6 — Attesa visibile e avviso corretto [react-ui-agent]

ADR-0040 p.2 e p.4 (esteso). File: `frontend/src/pages/AiAssistant.tsx`;
`frontend/src/components/Sidebar.tsx`.

- `useMutation` con `mutationKey: ['ai', 'query']` e variabili `{ q, from, submittedAt }`
  (`submittedAt = Date.now()` all'invio). Nelle opzioni di `useMutation` restano **solo** le
  invalidazioni della cache (nessuna chiamata a `setSession`, `setSearchParams`, `setQuestion`,
  `setNotice`). Tutto ciò che tocca lo stato della pagina o l'URL passa ai callback di `mutate(vars,
  { onSuccess, onError })`, che TanStack Query v5 **non** esegue se il componente è smontato: una
  risposta che arriva su un'altra pagina non porta via l'utente. La condizione di l.168 e di l.178
  (`currentSession.current === vars.from`) resta dentro quei callback.
- Stato dell'attesa da `useMutationState({ filters: { mutationKey: ['ai', 'query'], status:
  'pending' }, select: (m) => m.state.variables })`, non più da `pendingQuestion` locale: bolla e
  contatore sopravvivono allo smontaggio e al ritorno sulla pagina. Il tempo trascorso si calcola da
  `submittedAt`, non da un contatore che riparte.
- Invio: textarea svuotata **subito**. Errore: il testo torna nella textarea solo se la pagina è
  montata e la textarea nel frattempo è rimasta vuota.
- Bolla di attesa nella conversazione di partenza (`from`, oppure la vista "nuova conversazione" se
  `from` è `null`): domanda, contatore dei secondi (aggiornato ogni secondo, `aria-hidden`, intervallo
  cancellato allo smontaggio e alla fine) e una regione `aria-live="polite"` con frasi che cambiano
  **solo** a soglie di tempo: 0 s "Analisi in corso…", 20 s "Sto ancora lavorando…", 60 s "Le domande
  ampie richiedono più passaggi…", 120 s "Può richiedere fino a circa 3 minuti.", **200 s** "Il limite
  del server è di circa 3 minuti: se la risposta non arriva, puoi riprovare.". Mai frasi su un passo
  specifico.
- In una conversazione diversa da quella di partenza: banner "Una domanda è in corso in un'altra
  conversazione." con il link a quella conversazione (se `from` non è `null`).
- Pulsante "Chiedi" disabilitato finché c'è una domanda in corso **in tutta l'app**; nessun pulsante
  Annulla.
- `Sidebar.tsx`: accanto alla voce "Assistente AI", con una domanda in corso, un indicatore (punto con
  `motion-safe:animate-pulse` e testo per i lettori di schermo "domanda in corso"), dallo stesso
  `useMutationState`.
- Animazioni solo con `motion-safe:`; con `prefers-reduced-motion` nessuna animazione.
- Avviso di `truncated`: "Risposta parziale: raggiunto il limite di passaggi di analisi. Prova a
  restringere la domanda." con `role="status"`.

Verifica: `cd frontend && npm run build && npm run lint` puliti; `git grep -n "dati troncati" -- frontend/src`
vuoto; `git grep -n "mutationKey: \['ai', 'query'\]" -- frontend/src` → **quattro** occorrenze (rettificato in EXEC 2: la prima
stesura diceva "una", ma il piano stesso prescrive il filtro anche in Sidebar): in `AiAssistant.tsx` la mutazione, il filtro
`status: 'pending'` e il filtro `status: 'error'` (giro di fix 1 di T6, errori dopo rimontaggio); in `Sidebar.tsx` il filtro `pending`;
`git grep -n "useMutationState" -- frontend/src` → occorrenze in `AiAssistant.tsx` e `Sidebar.tsx`.

### T7 — Campo "Fuso orario" in `/impostazioni` [react-ui-agent]

ADR-0040 p.9. File: `frontend/src/pages/Settings.tsx`.

- Campo testo "Fuso orario" sul modello di `ai_history_max_turns` (l.38, 98-99, 122, 135, 246-254):
  valore e `source` da `GET /settings`, salvataggio con `PUT /settings`, testo d'aiuto "Nome IANA, per
  esempio Europe/Rome. Vale dalla domanda successiva e per la finestra della dashboard."
- Risposta 422: il `detail` del server mostrato accanto al campo (`role="alert"`), il valore salvato
  resta quello di prima. Nessun'altra pagina ha un proprio pannello (regola 6, ADR-0027).

Verifica: `cd frontend && npm run build && npm run lint` puliti; `git grep -n "timezone" -- frontend/src`
solo in `Settings.tsx` (e nel tipo di `api.ts`, se serve).

### T8 — Traccia dei tool chiusa [react-ui-agent]

ADR-0040 p.6. File: `frontend/src/pages/AiAssistant.tsx`. `ToolTrace` sotto la risposta, dentro
`<details>` chiuso di default, con `<summary>` "Strumenti usati (N)"; "Nessun tool chiamato" resta.

Verifica: `cd frontend && npm run build && npm run lint` puliti;
`git diff --stat master -- frontend/package.json frontend/package-lock.json` vuoto.

### T8b — Limite di attesa ed esito sempre visibile [react-ui-agent]

ADR-0040 p.4 (rettifica del 2026-11-29), difetto D1 (R-46); riapre R-39 e R-37. Regola: **ogni
domanda finisce con un esito visibile**: una risposta, un errore oppure un avviso esplicito di mancata
risposta; la domanda non sparisce mai in silenzio. File: `frontend/src/lib/ask.ts` (nuovo) e
`frontend/src/pages/AiAssistant.tsx`. Nient'altro sotto `frontend/src` (`Sidebar.tsx` non cambia:
l'indicatore segue lo stato `pending`, che il limite chiude); nessuna dipendenza nuova; testi in
italiano; colori solo dai token del tema. Non si esporta nulla di non-componente da
`AiAssistant.tsx` (regola oxlint `only-export-components`).

**`frontend/src/lib/ask.ts`** (nessun import dall'app; solo sintassi cancellabile, cioè niente
`enum` né parameter property, così Node lo carica per il test di scratch):
- `export const ASK_WAIT_LIMIT_MS = 240_000`, con commento: derivato da
  `backend/app/ai/providers/gemini.py:107-108`, (`MAX_ITERATIONS` 5 + la chiamata finale forzata) ×
  `REQUEST_TIMEOUT_SECONDS` 30 s = 180 s, più 60 s di margine; taglio della pagina, non garanzia sul
  server (l'SDK ritenta da solo, il massimo teorico è più alto: ADR-0040, rettifica del p.4).
- `export class AskTimeoutError extends Error` (`name = 'AskTimeoutError'`).
- `export function postWithLimit<T>(request: Promise<T>, limitMs: number, onLate: (data: T) => void): Promise<T>`:
  se `request` si chiude entro `limitMs` la promessa restituita fa lo stesso (stesso valore o stesso
  errore); altrimenti rifiuta con `AskTimeoutError` e **non** annulla `request` (nessun abort: la
  risposta tardiva serve). Il timer è un `setTimeout` creato qui, fuori da React, quindi sopravvive
  allo smontaggio della pagina; si cancella appena `request` si chiude o scatta. Se `request` si
  chiude dopo il limite: esito positivo → `onLate(data)`, una volta sola; esito negativo → ignorato.
  Su `request` c'è sempre un gestore in ogni ramo: nessun rifiuto non gestito.

**`frontend/src/pages/AiAssistant.tsx`**:
1. `fetchDetail(id)` di modulo (``api.get<SessionDetail>(`/ai/sessions/${id}`)``), usata da `detailQuery`
   e dal prefetch del punto 3.
2. `mutationFn`: `postWithLimit(api.post<QueryResponse>('/ai/query', ...), ASK_WAIT_LIMIT_MS, (data) => { void settleAnswer(vars, data) })`.
   Opzioni della mutazione: `gcTime: Infinity` (la domanda finita resta in cache fino al
   ricaricamento della pagina: serve all'esito a pagina smontata).
3. `settleAnswer(vars, data)`: attende `Promise.all` di (a) invalidazione di `['ai','sessions']` con
   `exact: true` e (b) `queryClient.prefetchQuery({ queryKey: ['ai','sessions', data.session_id], queryFn: () => fetchDetail(data.session_id) })`;
   poi registra la risposta nello store del punto 4. `onSuccess` delle opzioni = `settleAnswer`.
   Per ogni domanda ne gira **una sola** fra `onSuccess` (risposta nel limite) e `onLate` (risposta
   dopo il limite). Il prefetch riempie la cache del dettaglio prima che l'URL passi a `session_id`:
   chiude R-37 (niente "Caricamento..." vuoto a fine attesa). Se il prefetch si rivela incompatibile
   con la regola "solo cache" delle opzioni, si lascia R-37 scartata e lo si dice nel report.
   Il callback di `mutate(...)` di `handleSubmit` (URL) resta com'è.
4. Store di modulo (non esportato) con l'ultima risposta ricevuta, `{ submittedAt, q, from, data }`,
   letto con `useSyncExternalStore`: `recordAnswer` ignora una risposta con `submittedAt` minore di
   quella già registrata; `clearAnswer()` si chiama in `handleSubmit`. Si scrive solo dopo il
   prefetch del punto 3, mai prima (altrimenti il blocco del punto 5 lampeggia a ogni risposta).
5. Blocco "risposta non nella conversazione" (req. d): se esiste una risposta registrata con
   `data.session_id === sessionId`, `detailQuery.isFetching` è falso e nei messaggi caricati non c'è
   una coppia adiacente `user` con `content === q` seguito da `assistant` con `content === data.answer`
   (il router salva la domanda verbatim, `routers/ai.py:153`), si mostra dopo i messaggi e prima della
   bolla di attesa: bolla della domanda, bolla della risposta (con avviso `truncated` e `ToolTrace`
   dai dati ricevuti) e una nota con `role="status"` e token `warning`: "Questa risposta è arrivata ma
   non risulta nella conversazione salvata: è mostrata dai dati ricevuti e potrebbe non ricomparire
   se ricarichi la pagina." Il markup della bolla risposta si estrae in un componente locale
   `AssistantBubble` usato anche da `messages.map`. Con una domanda salvata normalmente il blocco non
   compare mai (nessun doppione).
6. Effetto sugli errori: sparisce il seed di `seenFailures`. Un `Set<number>` **di modulo**,
   `shownFailures`, tiene i `submittedAt` degli errori già mostrati; l'effetto su `failedList`
   gestisce ogni errore non ancora nel set, anche al primo run (errore arrivato a pagina smontata:
   si vede al ritorno, una volta sola). Il ramo 404 resta com'è. `AskTimeoutError` →
   `setAskWarning(...)` (punto 7); ogni altro errore → `setAskError` come oggi. In entrambi i casi il
   testo torna nella textarea se è vuota.
7. Nuovo stato `askWarning`, reso sotto il form, accanto a `askError`, con `role="status"` e classi
   `border-warning bg-warning/10 text-warning-foreground`: "Nessuna risposta entro N minuti (N da
   `ASK_WAIT_LIMIT_MS`). La domanda potrebbe essere stata elaborata comunque: se è così, la trovi
   nella conversazione. Il testo è tornato nel campo e puoi rifarla." Si azzera in `handleSubmit` e in
   `newConversation`. Nessun pulsante Annulla, nessuna frase che dica che il server si è fermato.
8. `waitPhrase(seconds)`, soglia dei 200 s: "Attesa più lunga del previsto. Dopo N minuti la pagina
   smette di aspettare e potrai rifare la domanda." (N da `ASK_WAIT_LIMIT_MS`). Le altre soglie
   restano. Nessun "puoi riprovare".

Test: niente test runner (R-06). Test di scratch, **non** nel repo, lanciato dal controllore:
`<scratch>/ask-harness.mjs` importa `frontend/src/lib/ask.ts` con `node` e prova `postWithLimit` con
limite di 50 ms: chiusura positiva nel limite; chiusura negativa nel limite (stesso errore);
richiesta che non si chiude (`AskTimeoutError` a limite); chiusura positiva tardiva (`onLate` una
volta, valore giusto); chiusura negativa tardiva (ignorata, zero `unhandledRejection`, `onLate` mai
chiamata); nessun timer attivo dopo ogni caso.

Verifica: `cd frontend && npm run build && npm run lint` puliti (solo il warning noto);
`node <scratch>/ask-harness.mjs` verde; `git grep -n "ASK_WAIT_LIMIT_MS" -- frontend/src` → una
definizione in `lib/ask.ts` e gli usi in `AiAssistant.tsx`; `git grep -n -i "puoi riprovare" -- frontend/src`
vuoto; `git grep -n "Annulla" -- frontend/src/pages/AiAssistant.tsx` → solo il pulsante dell'AlertDialog
di "Azzera storico"; `git grep -n "mutationKey: \['ai', 'query'\]" -- frontend/src` → ancora quattro;
`git diff --stat <BASE> -- frontend/package.json frontend/package-lock.json` vuoto; grep dei colori
sulle righe aggiunte vuoto. Review del task con il tool `Agent`, `model: "opus"`, mirata ai requisiti
a-f dell'ordine dell'utente, ai timer ripuliti allo smontaggio e a nessun doppio esito per la stessa
domanda.

### T8c — Tempi e messaggi del server [ai-agent, con la parte frontend di react-ui-agent]

ADR-0040 p.10 (seconda rettifica del 2026-11-29); chiude R-58 e R-59. Fatto di partenza: prova
dell'utente dal browser, nessuna risposta, 22 richieste e ~10 errori 503/504 sulla dashboard Google.
File backend: `backend/app/ai/provider.py`, `backend/app/ai/providers/gemini.py`,
`backend/app/routers/ai.py`; test nuovi in `backend/tests/test_ai_timing.py` (file nuovo; i test
esistenti non si toccano). File frontend: `frontend/src/lib/ask.ts` e `frontend/src/pages/AiAssistant.tsx`
(solo costante e soglia della frase). Nessuna dipendenza, nessuno schema.

**Backend**
1. `provider.py`: due sottoclassi di `AIProviderError`, `AIProviderUnavailable` (provider non
   disponibile o sovraccarico) e `AIProviderDeadline` (scadenza globale). Nessun testo d'eccezione dentro.
2. `gemini.py`, `_build_default_client`: `genai.Client(api_key=..., http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1, http_status_codes=[999])))`,
   con commento che spiega l'artificio: senza `retry_options` l'SDK fa 4 tentativi su 408/409/429/5xx;
   `attempts` da solo non scende sotto 2 richieste; un codice che non arriva mai dà esattamente 1
   richiesta (verificato in container con server finto, `google-genai==2.12.1`; rivalutare a ogni
   aggiornamento dell'SDK). Il test unitario sul client costruito (`http_options.retry_options`) usa
   l'import lazy e una chiave finta; nessuna rete.
3. `gemini.py`, costanti con la ragione in commento: `ASK_DEADLINE_SECONDS = 150`,
   `MIN_CALL_SECONDS = 1.0`. Orologio iniettabile (`clock` come argomento del costruttore, default
   `time.monotonic`) così i test non dormono. All'ingresso di `answer()` si fissa la scadenza; a ogni
   chiamata (loop e finale) `residuo = scadenza - clock()`; `timeout = min(REQUEST_TIMEOUT_SECONDS, residuo)`.
   - Residuo `< MIN_CALL_SECONDS` prima di una chiamata del loop → `AIProviderDeadline` (nessun turno
     salvato: il router persiste solo dopo `answer()`).
   - Residuo `< MIN_CALL_SECONDS` prima della chiamata finale (`_force_final_answer`) → niente
     chiamata, `FALLBACK_TEXT`, `truncated=True`: la garanzia "mai vuota" resta.
   - Dopo una chiamata del loop andata male e con residuo esaurito vale lo stesso errore tipizzato di
     sotto, non un secondo giro.
4. Classificazione dell'eccezione (stessa funzione per loop e finale, senza importare i moduli privati
   `_gaos`): `AIProviderUnavailable` se l'eccezione ha `status_code` in `{408, 429}` o `>= 500`, oppure
   il nome della sua classe è `APITimeoutError` o `APIConnectionError`; altrimenti `AIProviderError`
   generico con messaggio fisso `"chiamata al provider Gemini fallita o risposta in forma inattesa"`
   **senza** il testo dell'eccezione. Classi viste in container: `InternalServerError` (500/503/504),
   `RateLimitError` (429), `BadRequestError` (400), `AuthenticationError` (401), `APITimeoutError`,
   `APIConnectionError`. Nel log: nome della classe e `status_code`, mai il messaggio, mai la domanda.
   La chiamata finale resta un caso a parte: un suo errore degrada sempre a `FALLBACK_TEXT`.
5. `routers/ai.py`, `_raise_http_for`: `AIProviderNotConfigured` → 400 come oggi;
   `AIProviderUnavailable` → 503 `"Servizio AI momentaneamente non disponibile, riprova tra poco."`;
   `AIProviderDeadline` → 504 `"La domanda ha superato il tempo massimo di attesa: riprova, anche con una richiesta più stretta."`;
   ogni altro `AIProviderError` → 502 con `redact(str(exc))` come oggi (resta per i fake dei test
   esistenti e per i provider futuri). L'ordine dei rami rispetta la gerarchia (`NotConfigured` per primo).

**Frontend** (stessa task, nessun file oltre i due indicati)
6. `ask.ts`: `ASK_WAIT_LIMIT_MS = 180_000`, commento col calcolo: scadenza globale del server 150 s
   (`ASK_DEADLINE_SECONDS`, `gemini.py`) + 30 s di margine per esecuzione tool, persistenza e rete;
   taglio della pagina, non garanzia sul server; sostituisce il calcolo dei 240 s.
7. `AiAssistant.tsx`, `waitPhrase`: la soglia della frase di attesa lunga passa da 200 s a
   `ASK_WAIT_LIMIT_MS/1000 - 30` (150 s) e il testo dice "Dopo N minuti" con N dalla costante (3);
   `ASK_TIMEOUT_WARNING` deriva già dalla costante ("Nessuna risposta entro 3 minuti…"). Un errore 503
   o 504 si mostra con il suo `detail` come ogni altro errore del server (nessun testo cablato in
   pagina). Le soglie 20/60/120 non cambiano.

**Test** (`test_ai_timing.py`, provider finto e orologio finto, zero `sleep`):
- 503 al primo tentativo → una sola chiamata al client finto, `AIProviderUnavailable` in pochi
  secondi di tempo finto; ripetuto con 429, con timeout (nome di classe `APITimeoutError`) e con
  connessione (`APIConnectionError`); un 400 e un 401 danno `AIProviderError` generico, non
  `Unavailable`;
- chiamate lente (l'orologio finto avanza di 30 s a ogni chiamata) → la domanda finisce entro la
  scadenza globale con `AIProviderDeadline`, e il `timeout` passato a ogni chiamata è
  `min(30, residuo)` (si legge dai kwargs del client finto); nessuna chiamata parte con residuo sotto
  `MIN_CALL_SECONDS`;
- al cap delle iterazioni con la scadenza esaurita → risposta non vuota (`FALLBACK_TEXT`), nessuna
  chiamata finale; al cap con tempo residuo e chiamata finale in errore → `FALLBACK_TEXT` come oggi;
- router: 503, 504, 502 generico e 400; nessun testo d'eccezione né sentinella della chiave in
  nessun `detail`; dopo ogni errore `chat_sessions` e `chat_messages` restano come prima;
- il client costruito da `_build_default_client` ha `retry_options` con `http_status_codes == [999]`.

Verifica: `<scratch>/cp-pytest.sh` → 0 failed, 2 skipped (conteggio base + i nuovi);
`alembic heads` una riga, `0008`; `cd frontend && npm run build && npm run lint` puliti (solo il
warning noto); `bash <scratch>/run-harness.sh` ancora verde; `git grep -n "ASK_WAIT_LIMIT_MS" -- frontend/src`
→ una definizione e gli usi; `git grep -n "240" -- frontend/src/lib/ask.ts frontend/src/pages/AiAssistant.tsx` senza
riferimenti al vecchio limite; `git diff --stat <BASE> -- frontend/package.json frontend/package-lock.json` vuoto.
Review di T8c e T8d insieme, a fine T8d (vedi sotto).

### T8d — Modello Gemini selezionabile [ai-agent + react-ui-agent]

ADR-0040 p.11 e ADR-0027 (nota del 2026-11-29); chiude R-60. Una sola task con due metà: backend
(ai-agent) poi frontend (react-ui-agent). File backend: `backend/app/services/settings.py`,
`backend/app/ai/provider.py`, `backend/app/ai/providers/gemini.py`, `backend/app/routers/ai.py`; test
nuovi in `backend/tests/test_ai_model_setting.py` e `backend/tests/test_ai_models_endpoint.py`; unica
modifica a un test esistente: l'elenco delle chiavi in `backend/tests/test_settings_service.py`
(sette → otto, eccezione dichiarata). File frontend: la pagina di `/impostazioni` (sezione AI) e,
solo se serve, `frontend/src/lib/` per il tipo della risposta. Nessuna dipendenza, nessuno schema.

**Backend**
1. `settings.py`: voce `ai_model` nella whitelist: `type: str`, `default: None` (inutilizzato come per
   `import_min_year`), `env_attr: "ai_model"`, `applies_when` "immediato, dalla domanda successiva",
   `validate` = funzione che accetta solo `^[A-Za-z0-9][A-Za-z0-9.\-]{0,63}$` (lettere, cifre, punto,
   trattino; 1-64 caratteri) e solleva `ValueError` con messaggio fisso (il router già lo mappa a 422
   come per `timezone`). Nessuna chiamata di rete in scrittura. Il default effettivo **non cambia**
   (`gemini-3.1-flash-lite` da `config.py`).
2. `gemini.py`: il modello si legge a **ogni domanda** (`get_effective("ai_model", session)`, con
   `session=None` il valore di `settings.ai_model`, come per `ai_history_max_turns`); `self._model`
   resta come ripiego. Il controllo del costruttore (chiave e modello obbligatori) non cambia.
3. `provider.py`: `AIProvider.list_models(self) -> list[str]` **non astratto**, default `[]` (aggiungere
   un metodo astratto romperebbe i fake dei test esistenti). `GeminiProvider.list_models` chiede
   `client.models.list()` (stesso client a tentativo singolo del T8c, nessun ritentativo), toglie il
   prefisso `models/`, tiene i nomi che iniziano per `gemini-` e che non contengono `image`, `tts`,
   `audio`, `live`, `embedding`, `omni`, `robotics`, `computer-use`, ordina e toglie i doppioni.
   Errore di qualunque tipo → `AIProviderUnavailable` (senza testo).
4. `routers/ai.py`: `GET /ai/models` → `{"models": [...], "message": null}`; provider non configurato
   (`AIProviderNotConfigured`) o irraggiungibile → `{"models": [], "message": "<testo fisso>"}` con
   200, mai 500, mai testo d'eccezione né chiave (due messaggi fissi distinti: "Provider AI non
   configurato." e "Elenco dei modelli non disponibile in questo momento."). Nessuna scrittura sul DB,
   nessun tool nuovo nel registry (`tools_used`, registry e `test_writer_section.py` invariati).

**Frontend**
5. Sezione AI di `/impostazioni`: campo "Modello" nello stesso pattern degli altri campi (stesso salvataggio
   `PUT /settings`, stesso errore 422 accanto al campo, token di tema): menu a tendina alimentato da
   `GET /ai/models` (query dedicata, nessun ritentativo automatico) con il valore effettivo
   preselezionato anche se non è in lista; con lista vuota o errore, campo di testo libero e il messaggio
   fisso del server sotto. Mostra "Modello in uso: <nome>" e la provenienza (`db`: "scelto qui";
   `env`: "da variabile d'ambiente o predefinito"). Nessuna pagina nuova, nessun pannello fuori da
   `/impostazioni` (regola 6).

**Test**
- precedenza DB > `AI_MODEL` > default; cambio del modello effettivo alla domanda successiva
  (il client finto vede il nuovo `model` nei kwargs senza ricreare il provider);
- `PUT /settings` con `ai_model`: nome valido → 200 e `source: db`; spazio, barra, punto e virgola,
  stringa vuota, 65 caratteri → 422; nessuna chiamata al provider in scrittura (il fake non registra
  chiamate);
- `GET /ai/models` con provider finto (elenco con prefisso `models/`, voci image/tts/non-`gemini-` da
  scartare, ordine e doppioni) e con provider assente (200, lista vuota, messaggio fisso); provider
  che solleva `AIProviderUnavailable` e uno che solleva `Exception` generica → 200 lista vuota; nessuna
  sentinella della chiave nella risposta;
- `test_settings_service.py`: l'insieme delle chiavi ha ora otto elementi (modifica a un test
  esistente); **seconda eccezione dichiarata, Ruling del controller (2026-11-29)**: `test_clock.py`
  asseriva che solo `timezone` avesse una voce `validate` nella whitelist, ora `ai_model` ne ha una
  (formato del nome): il test è rinominato `test_only_timezone_and_ai_model_declare_a_validate_entry`
  e attende `["timezone", "ai_model"]` (costo se sbagliata: nessuno, il test descriveva uno stato
  superato dalla decisione); `test_settings_router.py`, `test_spa_routing.py` e `test_writer_section.py` passano
  senza modifiche.

Verifica: `<scratch>/cp-pytest.sh` → 0 failed, 2 skipped; `alembic heads` `0008`; build e lint
frontend puliti; `git grep -n "ai_model" -- frontend/src` solo nella pagina delle impostazioni e nel
tipo; `git diff --stat <BASE> -- frontend/package.json frontend/package-lock.json` vuoto; grep dei
colori sulle righe aggiunte vuoto. Review di T8c+T8d con il tool `Agent`, `model: "opus"`, sul diff
dei due task, mirata a: nessun tentativo nascosto; scadenza rispettata in tutti i rami, chiamata
finale compresa; nessun turno salvato dopo un errore; nessun secret né testo d'eccezione nelle
risposte; coerenza fra limite del server e limite della pagina.

### T8e — Elenco modelli ristretto al piano gratuito + opzione "auto" [ai-agent + react-ui-agent]

ADR-0040 p.12; chiude R-61. Nasce dalla prova dal browser del 2026-11-29: l'elenco di `GET /ai/models`
mostra modelli non utilizzabili con la chiave gratuita o che il formato dell'adapter non regge, e con un
modello sovraccarico (503) l'utente deve cambiarlo a mano. Una sola task, due metà: backend (ai-agent)
poi frontend (react-ui-agent). **Nessuno schema, nessuna dipendenza, nessuna revision Alembic**;
chiavi di `/settings` ancora otto; il default di produzione (`gemini-3.1-flash-lite`) **non cambia**;
`test_clock.py` non si tocca (`["timezone", "ai_model"]` resta).

**Prove su cui poggia (2026-11-29, sullo stack di prova 8001, client dell'app a tentativo singolo)**

(1) Riga "Free of charge": letta oggi sulla pagina prezzi ufficiale (`aistudio.google.com/docs/pricing`;
la pagina non riporta una data di aggiornamento e il testo letto era troncato a 100000 di 118365
caratteri, quindi la verifica vale "alla lettura di oggi"). I cinque candidati hanno tutti la riga
gratuita. Nessuna sezione per `gemini-3.7-flash` né per un `gemini-3.5-flash` non lite: restano fuori.

(2) Sonda a due passaggi, una prova per modello più una seconda ai tre inconclusivi (decisione
dell'utente): chiamata 1 con un tool finto e il prompt di sistema; se c'è una `function_call`, chiamata 2
con un risultato finto nella forma esatta del loop (`function_result` con `result` = lista di blocchi
testo, `previous_interaction_id`, `tools`, `system_instruction`). Nessun dato vero.

| Modello | Riga gratuita | Sonda (passo 1 / passo 2) | Tempi | Esito |
|---|---|---|---|---|
| `gemini-3.5-flash-lite` | sì | ok / ok, testo non vuoto | 1,7 s + 1,9 s | **ammesso** |
| `gemini-3-flash-preview` | sì | ok / ok, testo non vuoto | 7,0 s + 2,1 s | **ammesso** |
| `gemini-3.1-flash-lite` | sì | 503 al giro 1 (33,0 s), 503 al giro 2 (2,0 s) | – | non provato (sovraccarico) |
| `gemini-3.6-flash` | sì | timeout 40,1 s, poi 503 (0,2 s) | – | non provato (sovraccarico) |
| `gemini-3.8-flash` | sì | timeout 40,1 s due volte | – | non provato (sovraccarico) |

Nessun errore di formato su nessun modello: i tre esclusi sono sovraccarichi, non rifiutano la forma
della richiesta (R-25 aveva già registrato che `gemini-3.1-flash-lite` accetta il formato attuale).
Regola dell'utente: un modello entra solo se ha la riga gratuita **e** passa la sonda; "non provato" =
fuori. Costo accettato e dichiarato: **il default di produzione `gemini-3.1-flash-lite` e il valore
oggi salvato su 8001 (`gemini-3.8-flash`) restano fuori dall'elenco**; per la regola C continuano a
funzionare e il menu li mostra come voce "in uso". Rientrano con una nuova sonda riuscita (modifica di
una costante, nessuno schema), decisione dell'utente.

**Backend**
1. Nuovo modulo `backend/app/ai/models.py`, senza import dall'app (lo importano sia `gemini.py` sia
   `services/settings.py`: nessun import circolare, `gemini.py` importa già `settings`): `AUTO_MODEL =
   "auto"`, `MODEL_ALLOWLIST = ("gemini-3.5-flash-lite", "gemini-3-flash-preview")` e `AUTO_CHAIN`
   (sottoinsieme ordinato dell'allowlist; un test lo verifica). Escluse sempre: famiglia 2.5, alias
   `-latest`, Pro, `gemini-4-*`, `customtools`, modelli non di testo.
2. Ordine di `AUTO_CHAIN`: `("gemini-3-flash-preview", "gemini-3.5-flash-lite")`. La regola "stabili
   prima, preview dopo, un Flash-Lite in fondo" ha qui due modelli provati e le due sue metà collidono:
   l'unico stabile provato è proprio un Flash-Lite. Prevale la clausola specifica "Flash-Lite in fondo"
   (quota giornaliera più alta, ultima rete di sicurezza: è anche il modello che nella sonda ha
   risposto in 1,7 s); il preview va per primo, dopo di lui la rete. Se la sonda futura ammette uno
   stabile non lite (`3.6`, `3.8`), va davanti al preview.
3. `GeminiProvider.list_models`: come oggi (stesso client a tentativo singolo, filtro testuale), poi
   **intersezione con `MODEL_ALLOWLIST`**, ordinata. `models.list` fallito → `AIProviderUnavailable` e il
   messaggio fisso di oggi.
4. `answer()` con `ai_model == "auto"` (letto a ogni domanda, come ora): catena `AUTO_CHAIN` fissa, **senza
   chiamare `models.list`** (nessuna richiesta in più per domanda: un modello sparito dal provider lo
   scopre il "modello non trovato" del primo giro). Regole del passaggio al modello successivo:
   - **solo sulla prima chiamata della domanda** e **solo per** 503 (qualunque 5xx tranne 504), 429 e
     "modello non trovato" (404). **Mai** per 504 né per timeout (consumano il budget: una domanda lenta
     non deve moltiplicare l'attesa) né per 400/401/403 o forma inattesa;
   - **dopo la prima risposta riuscita** tutto il loop resta su quel modello (`previous_interaction_id`
     non è trasferibile fra modelli), chiamata finale compresa;
   - **un solo tentativo per modello** (la regola di T8c vale per modello: nessun secondo giro sullo
     stesso modello) e **un'unica scadenza globale di 150 s** per l'intera catena, con
     `timeout=min(30, residuo)` per chiamata; scadenza esaurita → `AIProviderDeadline` come oggi;
   - catena esaurita → l'ultimo errore classificato (503 o 504 con i messaggi fissi di T8c), mai testo
     d'eccezione;
   - nel log del passaggio solo classe d'errore, stato e nome del modello (mai messaggio, domanda o
     chiave).
5. `AIAnswer.model: str | None = None` (default: i fake dei test restano validi). `POST /ai/query`
   aggiunge `"model"` alla risposta (modello che ha risposto); **non persistito**, nessuno schema, i
   messaggi salvati non cambiano.
6. `validate_ai_model`: `"auto"` sempre accettato; altrimenti la forma di oggi **e** appartenenza a
   `MODEL_ALLOWLIST`, con messaggio fisso (prefisso "Nome del modello" invariato, il frontend attribuisce
   il 422 al campo per prefisso). Un valore già salvato fuori elenco **non viene toccato** (la validazione
   è solo in scrittura): resta in uso com'è. `_effective_model` invariato.

**Frontend**
7. `/impostazioni`, campo "Modello": prima voce "Automatico" (valore `auto`), poi l'elenco filtrato; il
   valore effettivo fuori elenco compare come voce "in uso" (come oggi). Restano le regole di `d02c4d3`:
   `ai_model` nel PUT solo se non vuoto e diverso dal valore effettivo. Con `auto` il testo "Modello in
   uso" dice "Automatico". In `/assistente-ai` sotto la risposta una piccola etichetta "Modello: <nome>"
   quando `model` è presente (risposta appena ricevuta; i messaggi riletti dal DB non la hanno).

**Test (nuovi file, nessuna risposta reale di rete)**
- `backend/tests/test_ai_model_auto.py`: fallback su 503; su 429; su modello non trovato (404); **nessun**
  fallback su 504 né su timeout (una sola chiamata); nessun fallback dopo il primo passo riuscito (il
  secondo passo che fallisce non cambia modello e dà l'errore); catena esaurita → messaggi fissi 503/504;
  scadenza globale rispettata lungo la catena (orologio finto); log senza messaggio d'eccezione;
  `AIAnswer.model` e campo `"model"` della risposta HTTP; con un modello esplicito nessuna catena;
- `backend/tests/test_ai_model_allowlist.py`: `auto` accettato; nome ben formato ma fuori elenco → 422;
  valore già salvato fuori elenco ancora effettivo; `GET /ai/models` = intersezione con l'elenco del
  provider finto; `AUTO_CHAIN` ⊆ `MODEL_ALLOWLIST`;
- **eccezione dichiarata a test esistenti**: in `test_ai_model_setting.py` i due test parametrizzati che
  accettano nomi arbitrari (`test_validate_ai_model_accepts_valid_names`,
  `test_put_valid_ai_model_returns_200_and_source_db`) passano ai nomi dell'allowlist e ad `auto`
  (costo se sbagliata: nessuno, descrivevano uno stato superato da questa decisione); il test sul formato
  non valido resta; in `test_ai_models_endpoint.py` l'helper `_gemini` sostituisce l'allowlist con un
  elenco largo (che include anche i nomi da scartare: i filtri sui nomi restano provati); in
  `test_ai_sessions.py` l'insieme delle chiavi della risposta di `POST /ai/query` diventa cinque (si
  aggiunge `model`). Tre file di test esistenti toccati in tutto, ciascuno per una riga o un helper.

Verifica: suite backend con `<scratch>/cp-pytest.sh` → 0 failed, 2 skipped; `alembic heads` `0008`;
`npm run build`, `npx oxlint` (solo l'avviso noto); `git diff --stat <BASE> -- frontend/package.json
frontend/package-lock.json` vuoto; ricostruita **solo** l'immagine `:aiux`; domanda dal vivo su 8001 con
`ai_model=auto` ("quanto ho speso a settembre 2026?" → <importo>, tempo e campo `model` registrati);
`auto` lasciato su 8001. Review con il tool `Agent`, `model: "opus"`, sola lettura, sul diff di T8e:
Critical e Important corretti, Minor in R-61.

### T8f — Elenco modelli che si aggiorna da Google, con verifica a un clic [ai-agent + react-ui-agent]

ADR-0040 p.13; chiude R-62. Nasce dalla chiusura di T8e: l'elenco è una costante (`MODEL_ALLOWLIST`) e
un modello nuovo di Google (o uno oggi sovraccarico che torna sano) entra solo con una modifica del
codice. L'API non espone il piano gratuito: l'unica prova è chiamare il modello. Una sola task, due
metà: backend (ai-agent) poi frontend (react-ui-agent). **Nessuno schema, nessuna dipendenza, nessuna
revision Alembic** (`alembic heads` = `0008`); chiavi di `/settings` ancora otto; default di produzione
(`gemini-3.1-flash-lite`) **non cambia**; `test_clock.py` non si tocca.

**Design (ordine dell'utente, vincolante)**

- **A. Candidati**: i nomi di `client.models.list()` che la regola di `models.py` riconosce: famiglie
  `flash` e `flash-lite`, anche `-preview`, versione ≥ 3. Fuori: 2.5, `-latest`, Pro, `gemini-4-*` con
  nome in codice, `customtools`, `transcribe`, `live`, `tts`, `image`, non di testo. La regola è **una
  sola** (un'espressione regolare chiusa su `gemini-<versione>-flash[-lite][-preview]`: ogni altro
  suffisso la rende falsa, quindi non serve un elenco di parole vietate), in `models.py`, con test.
- **B. Seed**: `MODEL_ALLOWLIST` attuale (due modelli). L'app funziona anche senza verifiche.
- **C. Verifica a un clic, mai su un GET**: `POST /ai/models/verify` sonda in sequenza i soli candidati
  non in seed e senza esito definitivo (nuovi o "da riprovare"). Sonda = quella a due passaggi di T8e
  (tool finto; poi il risultato nella forma esatta dell'adapter, stesso codice del loop). Esiti:
  **ammesso**; **escluso** (400, 403, 404, 429 con quota zero); **da riprovare** (503, timeout, altri
  429, e ogni caso non classificato: nessuna chiamata di funzione al passo 1, testo vuoto al passo 2,
  eccezione sconosciuta). Scadenza globale della richiesta (120 s, `timeout=min(30, residuo)` per
  chiamata); i candidati non raggiunti dalla scadenza risultano "da riprovare" e **non** vengono
  persistiti. Risposta: solo nome ed esito, mai testo d'eccezione.
- **D. Persistenza senza schema**: `ai_model_checks.json` nella cartella del DB (`Path(settings.db_path).parent`,
  mai un percorso scritto a mano). Scrittura atomica (file temporaneo nella stessa cartella +
  `os.replace`). Contenuto: nome, esito, data. Assente, illeggibile, di forma errata → "nessuna
  verifica", mai un errore; voci con nome che non passa la regola A o esito sconosciuto → ignorate.
- **E. Elenco selezionabile** = (seed ∪ ammessi) ∩ `models.list`. `GET /ai/models` aggiunge
  `"new_candidates"`: i soli nomi dei candidati non in seed e senza esito definitivo (assenti dal file
  o "da riprovare"); ordinati. Nessuna sonda su un GET.
- **F. Catena di `auto`** calcolata da (seed ∪ ammessi): 1) stabili non-lite, versione decrescente;
  2) preview non-lite; 3) lite, prima gli stabili. Con il solo seed il risultato è identico alla catena
  di T8e (`gemini-3-flash-preview` → `gemini-3.5-flash-lite`). Regole di ripiego di T8c/T8e invariate.
- **G. Validazione di `ai_model`**: `auto` oppure un nome di (seed ∪ ammessi); il valore già salvato
  resta in uso.
- **H. `/impostazioni`**: sotto il campo Modello, se `new_candidates` non è vuoto, una riga "Nuovi modelli
  Google: …" con il pulsante "Verifica modelli"; attesa visibile; esito per modello al termine. Nessun
  nuovo pannello (regola 6).

**Interpretazioni dichiarate** (nessuna contrasta col codice; l'utente le conferma o le corregge)

1. **G senza rete**: l'enunciato "un modello dell'elenco selezionabile" si legge come (seed ∪ ammessi)
   **senza** l'intersezione con `models.list`, perché ADR-0040 p.11 vieta le chiamate al provider in
   scrittura e un PUT offline non deve fallire. Costo: un modello ammesso e poi sparito da Google si può
   salvare; la prima domanda lo scopre col 404 e, con `auto`, passa al successivo (T8e).
2. **Catena senza `models.list` per domanda**: come in T8e (nessuna richiesta in più); un modello
   sparito lo scopre il 404/ripiego. La catena legge il file a ogni domanda (poche righe).
3. **Esclusi persistenti**: un "escluso" non si riprova da solo (il costo di riprovarlo a ogni clic è
   una chiamata sprecata per modello); per riprovarlo si cancella il file.
4. **429 "quota zero"** = il testo dell'errore del provider contiene `limit: 0` (letto solo
   internamente, mai restituito); se non si riconosce, è "da riprovare" (escludere per errore è
   permanente, riprovare no).
5. **"Da riprovare" persistito** con la sua data, ma conta come "non verificato" in `new_candidates`.

**Backend**
1. `models.py`: `parse_candidate(name)`, `is_candidate(name)`, `auto_chain(names)`;
   `AUTO_CHAIN = auto_chain(MODEL_ALLOWLIST)` resta come costante derivata (catena del solo seed).
   Nessun import dall'app.
2. Nuovo `model_checks.py`: `checks_path()`, `load_checks()`, `record_outcomes()` (unisce agli esiti
   già nel file; scrittura atomica; `False` se non riesce), `admitted_models()`, `allowed_models(seed)`,
   `selectable_names(listed, seed)`, `new_candidates(listed, seed)`. Il seed è un parametro (così un
   monkeypatch di `MODEL_ALLOWLIST` nei test continua a valere). Importa solo `config` e `models`.
3. `provider.py`: `ModelOverview(models, new_candidates)`, `ModelVerdict(model, outcome, probed)`;
   `models_overview()` e `verify_models()` non astratti (default: `list_models()` senza candidati, e
   nessun esito: i fake dei test restano validi).
4. `gemini.py`: `list_models()` = `models_overview().models`, un solo `models.list`; `verify_models()`
   sonda in sequenza (ordine della catena) i candidati nuovi con `_probe_model()`, che usa l'helper
   `_function_result_item` condiviso col loop; `answer()` usa `auto_chain(seed ∪ ammessi)`.
5. `routers/ai.py`: `GET /ai/models` ritorna `{"models", "new_candidates", "message"}`;
   `POST /ai/models/verify` ritorna `{"results": [{"model", "outcome"}], "message": …}` (un lock di
   processo: una verifica alla volta, la seconda risponde subito con un messaggio fisso). Non configurato →
   stesso messaggio fisso del GET, 200.
6. `services/settings.py`: `validate_ai_model` accetta `auto` o un nome di (seed ∪ ammessi).

**Frontend**: `Settings.tsx` + tipo `AiModelsResponse` (campo `new_candidates`), riga e pulsante sotto il
campo Modello, `useMutation` su `POST /ai/models/verify`, invalidazione della query dei modelli a fine
verifica.

**Test (mockati, nessuna chiamata reale)**: nuovo `backend/tests/test_ai_model_discovery.py` (filtro dei
nomi; unione e intersezione; ordine della catena; esiti della sonda; file assente/corrotto/di forma
errata; scrittura atomica; validazione; nessuna sonda su un GET; nessun testo d'eccezione nelle
risposte). **Eccezioni dichiarate a test esistenti** (ciascuna per un'aspettativa o un helper): in
`test_ai_model_allowlist.py` e `test_ai_models_endpoint.py` il JSON esatto di `GET /ai/models` guadagna
`new_candidates`; una fixture `autouse` nel `conftest.py` esistente isola il file di verifica sotto una
cartella temporanea (altrimenti un test dipenderebbe dal disco dell'host).

Verifica: suite backend → 0 failed, 2 skipped; `alembic heads` `0008`; `npm run build`, `npx oxlint`
(solo l'avviso noto di `theme-provider.tsx:148`); `package.json` e lock invariati; `git grep -i patrimon` = 0.
Ricostruita **solo** l'immagine `:aiux`, con controllo di porta (solo 8001) e volumi (anche `/secrets`)
sotto la scratch. Dal vivo su 8001: `GET /ai/models`, **una sola** `POST /ai/models/verify`, di nuovo
`GET`, poi "quanto ho speso a settembre 2026?" con `ai_model=auto` (atteso <importo>). Review con il
tool `Agent`, `model: "opus"`, sola lettura, sul diff T8f: Critical e Important corretti, Minor in R-62.

### CP — checkpoint umano

Sullo stack `pp-aiux` (8001), mai sullo stack di produzione; override con `AI_PROVIDER` vuoto, DB
scratch vuoto. Nessun payload XSS: il markdown è rinviato e il testo resta grezzo.

1. **Dati di prova** nel DB **scratch**: script Python scritto con `Write` nella scratch, copiato con
   `docker cp` in `pp-aiux-backend` ed eseguito lì. Crea due sessioni: la sessione A con una domanda e
   una risposta normali e un messaggio con `truncated=1` e tool usati; la sessione B con un solo
   scambio breve. Gli id annotati nel ledger.
2. **Fuso orario** in `/impostazioni`: `Mars/Olympus` → errore 422 visibile accanto al campo, ricarica
   della pagina → valore invariato; `America/New_York` → salvato con `source` db; ritorno a
   `Europe/Rome`. Dentro il container: `docker exec pp-aiux-backend python -c "from zoneinfo import ZoneInfo; ZoneInfo('Europe/Rome')"`
   senza errori.
3. **Sessione A** in `/assistente-ai?sessione=<A>`: avviso parziale col testo nuovo; traccia chiusa,
   apribile da tastiera, con il conteggio dei tool.
4. **Attesa lunga senza Gemini**: proxy di ritardo. Script `<scratch>/delay_proxy.py`, scritto con
   `Write`, solo libreria standard (`http.server.ThreadingHTTPServer` + `urllib.request`), in ascolto
   **solo** su `127.0.0.1:8003`. Inoltra subito a `http://localhost:8001` ogni richiesta (metodo,
   path, corpo, `Content-Type`) tranne `POST /ai/query`, che trattiene per N secondi e poi:
   - modalità `forward`: la inoltra a 8001 e restituisce stato e corpo ricevuti (con `AI_PROVIDER`
     vuoto: 400 "non configurato");
   - modalità `canned`: non la inoltra e risponde 200 con
     `{"answer": "Risposta di prova del proxy.", "tools_used": [], "truncated": false, "session_id": <A>}`.
     Il turno non viene persistito: la modalità prova solo il comportamento della pagina; la
     persistenza resta coperta dai test del router e dal passo 6.

   Avvio dal python dell'host, in background:
   `python -I <scratch>/delay_proxy.py --mode forward --delay 25`, poi
   `python -I <scratch>/delay_proxy.py --mode canned --delay 210 --session-id <A>`; dev server con
   `PP_PROXY_TARGET=http://localhost:8003 npm run dev`. La limitazione di rete di DevTools è scartata:
   rallenta tutte le richieste, non solo la domanda. Controlli:
   - `forward`, 25 s: la domanda compare subito, textarea vuota, contatore che avanza, frase dei 20 s;
     all'errore il testo torna nella textarea;
   - `canned`, 210 s, domanda inviata dalla sessione A: frasi a 20, 60, 120 e **200 s**; durante
     l'attesa, apertura della sessione B → banner "domanda in corso in un'altra conversazione" e
     "Chiedi" disabilitato; passaggio a `/transazioni` → indicatore accanto ad "Assistente AI" nella
     sidebar; all'arrivo della risposta l'URL **resta** `/transazioni` (nessuna navigazione forzata) e
     l'indicatore sparisce; ritorno a `/assistente-ai?sessione=<A>` → nessuna bolla di attesa,
     "Chiedi" di nuovo attivo, conversazione A leggibile;
   - ritorno sulla pagina **durante** l'attesa: bolla e contatore ripresi dal tempo trascorso, non da
     zero.

   A fine passo: proxy fermato, dev server riportato su `PP_PROXY_TARGET=http://localhost:8001`.
4b. **Limite di attesa ed esito sempre visibile (T8b)**, sempre senza Gemini. Il proxy ha una terza
   modalità, `--mode hang`: trattiene `POST /ai/query` e non risponde mai. Con il limite a 180 s
   (T8c; in origine 240 s, quindi alla frase di attesa lunga scatta a 150 s e non più a 200 s):
   - `hang`, domanda dalla sessione A: a 180 s la bolla sparisce; sotto il form compare l'avviso
     "Nessuna risposta entro 3 minuti…"; il testo è tornato nella textarea; "Chiedi" è attivo;
     l'indicatore nella sidebar è spento; nessun pulsante Annulla; console senza errori. Alla frase
     dei 150 s: niente "puoi riprovare", c'è "Dopo 3 minuti la pagina smette di aspettare…";
   - `hang`, con passaggio a `/transazioni` **prima** dei 180 s: a 180 s l'indicatore si spegne;
     ritorno su `/assistente-ai`: l'avviso è visibile e il testo è nella textarea; lasciare e
     rientrare ancora: l'avviso non si ripresenta;
   - `canned --delay 190 --session-id <A>` (risposta dopo il limite): a 180 s l'avviso; a 190 s la
     risposta arriva: l'URL non cambia, nessun errore in console, la conversazione A si ricarica; il
     turno non è salvato (il proxy non persiste), quindi sotto i messaggi compare il blocco con la
     risposta e la nota "non risulta nella conversazione salvata"; nessun doppione;
   - `canned --delay 20 --session-id <A>` (D1 in piccolo): la risposta compare nel blocco con la
     nota, mai lo schermo vuoto; nuova domanda → il blocco precedente sparisce;
   - da "Nuova conversazione" con `canned --delay 20 --session-id <A>`: a fine attesa passaggio a
     `?sessione=<A>` senza "Caricamento..." vuoto (R-37).
5. Light e dark; 375 px; emulazione di `prefers-reduced-motion` → nessuna animazione (bolla e
   indicatore della sidebar compresi).
6. **Passo separato: Gemini reale, solo dopo l'ok esplicito dell'utente**, chiesto prima della copia
   in sola lettura del DB vivo (§4). Senza ok il CP si chiude ai passi 1-5. Con l'ok: copia (§4),
   `prep_copy.py`, controllo di porte e volumi con l'override Gemini, `up`. Domande: "quanto ho speso
   questo mese?" (attesa nella traccia una `date_from` uguale al primo giorno del mese corrente nel
   fuso, e il mese giusto nella risposta); una domanda per categoria e mese (atteso `get_insights` con
   `category`); una domanda volutamente ampia (attesa una risposta non vuota, eventualmente parziale con
   l'avviso nuovo). Poi `down` e ritorno all'override senza provider.
6b. **Scelta del modello e verifica dal vivo (T8c/T8d, ordine dell'utente del 2026-11-29)**, sullo stesso
   stack Gemini ricostruito con T8c e T8d (porta 8001, volumi scratch, copia in sola lettura del DB).
   Dalla lista di `GET /ai/models` si confrontano 3-4 modelli "flash", 3 prove ciascuno con una domanda
   che dichiara un tool finto (nessuna transazione vera inviata), massimo 12 chiamate in tutto: per
   modello successi su 3 e tempo mediano. Il migliore si imposta dal campo "Modello" di `/impostazioni`.
   Poi al massimo 5 domande vere: "quanto ho speso a settembre 2026?"; una per categoria e mese; una
   per una categoria di entrata (R-32); una volutamente ampia (R-25). Per ognuna: tempo, tool con
   argomenti, `truncated`, prime 2 righe della risposta; la prima si confronta col totale calcolato
   sulla copia del DB (devono coincidere). Se nessun modello risponde in modo affidabile: STOP, è il
   limite del piano gratuito e non dell'app. Esito di R-25 e R-32 nel registro con il modello usato.

Verifica: esito di ogni punto nel ledger (passo 6 marcato "non eseguito" senza ok); stack `pp-aiux`
giù con `down`, proxy fermato.

Si prosegue solo con l'ok dell'utente (**STOP di fine EXEC 2**).

## 7. T9-T10 — Chiusura, review finale, gate (EXEC 3)

### T9 — Chiusura [main]

`app.version` → `"0.1.0-phase14.3"`; `test_health_version.py` aggiornato sulla sola `version`.
`docs/ARCHITECTURE.md` (tabella fasi, prompt di ripresa) e `CLAUDE.md` (fase corrente) allineati; in
`ARCHITECTURE.md` si chiude anche R-08. `docs/USER_GUIDE.md`, sezione assistente AI: attesa e
indicatore, avviso parziale, traccia, data e fuso (`/impostazioni` → Fuso orario). Pulizia: stack
`pp-aiux` giù con `down -v`, scratch cancellate, immagini `:aiux` e `:aiux-arm64` rimosse.

Verifica: `cd backend && python -m pytest tests/test_health_version.py -q` verde;
`grep -n -i -E "non (sono )?pushat" docs/ARCHITECTURE.md` vuoto (R-08 chiusa nel commit);
`docker image ls personal-portfolio-backend` senza `aiux`; path della scratch annotato nel ledger
inesistente.

### T10 — Review finale e ADR [main → `Agent`, `model: "opus"`]

Whole-branch su `git diff master...HEAD`, salvato in `<scratch>` (prima della pulizia di T9, oppure in
una scratch nuova) e passato al revisore senza le conclusioni del main; il revisore non usa Bash.
Prescrizioni: nessun tool nuovo e nessuna scrittura nel registry; `GET /insights` byte-identico e
`GET /insights/panels` identico lontano dalla mezzanotte; cap e chiamata finale corretti (al più 6
chiamate, nessun `function_call` eseguito dopo il cap, mai testo vuoto); una sola data per domanda,
nessuna `SessionLocal` con `session=None`, solo data e giorno verso il provider; `timezone` validato
(422, niente scritto) e valore invalido nel DB → default; nessuna navigazione forzata da una mutation
a pagina smontata; nessun testo di domanda o risposta nei log; regola 7 invariata (nessun secret o
identificatore privato in endpoint o UI); immagine di produzione invariata. Dopo la review:
**ADR-0040 → `Accepted`**.

Verifica: rapporto nel ledger; `grep -n "Status: Accepted — Fase: .ai-chat-ux." docs/DECISIONS.md`
→ una riga.

### Gate finali

1. Suite pytest completa verde. Test preesistenti invariati salvo le eccezioni dichiarate, e solo
   queste: `test_settings_service.py:25-26` (T1 e T8d, otto chiavi: `test_whitelist_has_exactly_the_eight_expected_keys`);
   `test_ai_sessions.py` (T8d, chiave `model` nel JSON di `POST /ai/query`); `test_writer_section.py`
   (T8f, `POST /ai/models/verify` in `OUTSIDE`: scrive solo il file JSON, non il DB); `conftest.py`
   (T8f, fixture autouse `_isolate_model_checks_file`); `test_ai_provider.py:301`
   (T3, `MAX_ITERATIONS + 1`); `test_insights_panels.py:160`, `test_insights_panels_service.py:464` e
   `:495` (T5, **solo** il modo in cui il test calcola "adesso", più l'import di `clock`, nessuna
   asserzione toccata); `test_health_version.py` (T9, sola `version`). Verifica:
   `git diff --stat master -- backend/tests` elenca solo questi file, i file nuovi (`test_clock.py`,
   `test_insights_tz_regression.py`) e i file con soli test aggiunti in coda (`test_ai_provider.py`,
   oltre alla l.301, e `test_ai_tools.py`).
2. `git diff --stat master -- backend/alembic backend/app/models.py` vuoto; `alembic heads` = `0008`.
3. `cd frontend && npm run build && npm run lint` puliti.
4. `git add -A`, poi `git grep -i patrimon -- '*.py' '*.ts' '*.tsx'` → nessun match.
5. `git grep -E "GOOGLE_API_KEY|GEMINI_API_KEY"` → solo occorrenze dentro un divieto.
6. Nessuna dipendenza frontend nuova: `git diff --stat master -- frontend/package.json frontend/package-lock.json`
   vuoto; `git diff master -- backend/requirements.txt` = la sola riga `tzdata==`.
7. **Gate arm64** (`tzdata` esplicitato nell'immagine): build `linux/arm64` sul tag
   `personal-portfolio-backend:aiux-arm64`, container `pp-aiux-arm64` su `8002`, con
   `MSYS_NO_PATHCONV=1`, DB vuoto di scratch, nessun `--env-file`, nessun mount di `secrets/`;
   `/health` = `{"status":"ok","phase":"14"}`, `0.1.0-phase14.3` in `/openapi.json` e
   `docker exec pp-aiux-arm64 python -c "from zoneinfo import ZoneInfo, available_timezones; ZoneInfo('Europe/Rome'); assert 'Europe/Rome' in available_timezones()"`
   senza errori. Stesso controllo `zoneinfo` sul container amd64 `pp-aiux-backend`.
8. `docker compose config --quiet` senza errori.
9. Nessuna voce aperta nel Registro: `grep -E '^\| R-[0-9]+ .*\| aperta \|$' docs/superpowers/plans/ai-chat-ux-plan.md`
   vuoto.
10. **Ultimo gate**: id di `personalportfolio-backend:latest` uguale a quello registrato in T0.

**STOP di fine EXEC 3**: merge, push e rebuild solo con l'ok esplicito dell'utente.

### Merge e passo post-merge

Merge `--no-ff` su `master` solo con l'ok dell'utente; nessun push salvo richiesta. Nessuna
migration: il DB vivo non cambia; la chiave `timezone` non esiste nel DB e vale il default
`Europe/Rome`. Con l'ok dell'utente: `docker tag personalportfolio-backend:latest
personalportfolio-backend:pre-phase14.3` (id annotato), poi `docker compose up -d --build backend`.
Verifica: `/health` = `{"status":"ok","phase":"14"}`, `0.1.0-phase14.3` in `/openapi.json`,
`alembic current` invariato (`0008`), `RestartCount` = `0`,
`docker exec pp-backend python -c "from zoneinfo import ZoneInfo; ZoneInfo('Europe/Rome')"` senza
errori. Rollback: ritag `:pre-phase14.3` → `:latest` e `docker compose up -d backend` **senza**
`--build`. `:pre-0008` non si tocca (si rimuove solo su decisione dell'utente).

## 8. Vincoli

- `.env`, `.env.example` e `secrets/`: mai letti, scritti o nominati dagli agenti. `docker compose
  config` mai in forma completa (solo `--quiet`, `--services` o estrazione di campi). CLI docker
  (niente MCP).
- **Subagent**: le definizioni in `.claude/agents/` includono Bash, quindi il divieto va **scritto nel
  brief** di ogni subagent: niente Bash, file solo con `Write`/`Edit`, niente heredoc. Test, build,
  gate, git e docker li esegue il main.
- Nessun tool AI nuovo (ADR-0023 p.4); la persistenza la scrive solo il router (ADR-0032).
- Nessuna chiamata al provider reale senza l'ok dell'utente. DB vivo: nessun accesso; unica
  eccezione la copia in sola lettura del §4 per il passo Gemini, solo dopo l'ok esplicito dell'utente
  chiesto prima della copia.
- `<scratch>` fuori dal repo e fuori da OneDrive (debito 18), cancellata a fine blocco.
- Niente heredoc: `Write`/`Edit`. Dubbi → STOP e chiedi.

## 9. Prompt di avvio EXEC

Tre sessioni, una per prompt, con uno STOP fra l'una e l'altra. Ogni sessione parte solo su istruzione
dell'utente.

### EXEC 1 — backend (T0-T5)

```
Personal Portfolio, Blocco 2 `ai-chat-ux`, EXEC 1 di 3 (backend, T0-T5). Fonte di verità: CLAUDE.md.
Piano docs/superpowers/plans/ai-chat-ux-plan.md (§5 task, §8 vincoli); ADR-0040 Proposed, p.8-9.
PRIMA: master pulito al commit del PLAN (master~1 = b498d58), alembic heads = 0008, stato del §2.
  Se non corrisponde → STOP.
ESEGUI T0-T5 come scritti nel §5, con superpowers:subagent-driven-development e review dopo ogni task.
DOPO T3: review con il tool Agent, model "opus", sul diff in <scratch>: una sola data per domanda,
  nessuna SessionLocal con session=None, solo data e giorno verso il provider. Rilievi chiusi prima di T4.
T5: il test di non regressione è verde PRIMA della modifica ed è committato da solo.
Eccezioni ai test esistenti, solo queste: test_settings_service.py:25-26 (sette chiavi),
  test_ai_provider.py:301 (MAX_ITERATIONS + 1), test_insights_panels.py:160 e
  test_insights_panels_service.py:464, 495 (solo il calcolo di "adesso" e l'import di clock).
Vietati: schema, tool nuovi, scritture dal registry, Gemini reale, DB vivo, rebuild di produzione dal
  branch, docker compose config completo, .env/.env.example/secrets/, heredoc.
Subagent senza Bash (scritto nel brief), file solo con Write/Edit; test, build, git e docker al main.
STOP a fine T5: suite verde, ledger aggiornato, nessun frontend. Dubbi → STOP e chiedi.
```

### EXEC 2 — frontend e CP (T6-T8)

```
Personal Portfolio, Blocco 2 `ai-chat-ux`, EXEC 2 di 3 (frontend e CP). Fonte di verità:
CLAUDE.md. Piano: docs/superpowers/plans/ai-chat-ux-plan.md (§6 e §4); ADR-0040 (Proposed).

PRIMA DI TUTTO: branch `ai-chat-ux` con T0-T5 chiusi nel ledger e suite verde. Se no → STOP.

ESEGUI con superpowers:subagent-driven-development, review dopo ogni task:
- T6 attesa: mutationKey ['ai','query'], useMutationState + submittedAt, navigazione solo nei
  callback di mutate (mai a pagina smontata), frasi a 0/20/60/120/200 s, banner per un'altra
  conversazione, "Chiedi" disabilitato in tutta l'app, indicatore in Sidebar, motion-safe,
  avviso parziale col testo nuovo
- T7 campo "Fuso orario" in Settings.tsx, 422 mostrato accanto al campo
- T8 traccia dei tool in <details> chiuso
- CP sullo stack pp-aiux (8001, override con AI_PROVIDER vuoto, porte e volumi controllati
  prima di up): dati di prova nel DB scratch, fuso invalido rifiutato, attesa lunga con il proxy
  di ritardo 127.0.0.1:8003 (forward 25 s, canned 210 s), light/dark, 375 px, reduced motion
- Gemini reale: passo SEPARATO, solo dopo l'ok esplicito dell'utente, chiesto PRIMA della copia
  in sola lettura (mode=ro) del DB vivo

REGOLE
- nessuna dipendenza frontend nuova (package.json e package-lock.json invariati)
- produzione mai ricostruita dal branch; docker compose config mai in forma completa
- <scratch> fuori dal repo e da OneDrive; file nella scratch solo con Write
- subagent: niente Bash (scrivilo nel brief), file solo con Write/Edit
- .env, .env.example, secrets/: mai letti né nominati; niente heredoc (Write/Edit)

STOP a fine CP: esito per punto, aspetta l'ok per l'EXEC 3. Dubbi → STOP e chiedi.
```

### EXEC 3 — chiusura, review, gate (T9-T10)

```
Personal Portfolio, Blocco 2 `ai-chat-ux`, EXEC 3 di 3 (chiusura). Fonte di verità: CLAUDE.md.
Piano: docs/superpowers/plans/ai-chat-ux-plan.md (§7, Registro); ADR-0040 (Proposed).

PRIMA DI TUTTO: CP superato e ok dell'utente registrati nel ledger. Se no → STOP.

ESEGUI:
- T9 chiusura: version 0.1.0-phase14.3, docs allineati (R-08 compresa), USER_GUIDE (attesa,
  avviso, traccia, data e fuso), pulizia di stack pp-aiux, scratch e immagini :aiux*
- T10 review finale whole-branch con il tool Agent e model "opus", poi ADR-0040 → Accepted
- gate 1-10 del §7 (gate arm64 con zoneinfo, Registro senza voci aperte, id dell'immagine di
  produzione per ultimo)

REGOLE
- subagent: niente Bash (scrivilo nel brief), file solo con Write/Edit
- .env, .env.example, secrets/: mai letti né nominati; niente heredoc (Write/Edit)
- :pre-0008 non si tocca

STOP prima di merge, push e rebuild: niente di questi senza l'ok esplicito dell'utente.
Dubbi → STOP e chiedi.
```

## Registro dei rinvii

Ogni voce ha un solo esito: **chiusa** (con il commit), **aperta** assegnata a un task, o
**scartata** con il motivo. "Da valutare" non è un esito. Il commit che chiude una voce cita il suo
`R-nn`. Il gate 9 verifica che nessuna voce resti aperta.

| Id | Origine | Cosa | File:riga | Task di chiusura | Verifica | Stato |
|---|---|---|---|---|---|---|
| R-01 | ADR-0040 p.5 | Markdown nelle risposte (`react-markdown` + `remark-gfm`) | `frontend/src/pages/AiAssistant.tsx:347` | — | scartata dal blocco: evoluzione citata in ADR-0040 (rettifica del 2026-11-29); i vincoli del p.5 restano la base di un piano futuro | scartata |
| R-02 | PLAN 2026-11-29 | Istanti salvati e nomi dei backup locali in UTC | `backend/app/backup.py:96`, `models.py` (default), `routers/ai.py:92`, `services/settings.py:134`, `routers/backup.py:76` | — | scartata: sono istanti ordinabili, non date di calendario (ADR-0040 p.9) | scartata |
| R-03 | PLAN 2026-11-29 | Limite delle date future in UTC | `backend/app/routers/transactions.py:142` | — | scartata: tolleranza espressa in giorni, il fuso sposta solo ore | scartata |
| R-04 | ADR-0040 p.4 | Pulsante Annulla | `frontend/src/pages/AiAssistant.tsx` | — | scartata: il server non interrompe una chiamata già partita, un annulla finto mentirebbe su costo e persistenza | scartata |
| R-05 | PLAN 2026-11-29 | `CLAUDE.md` dice "NON pushato" per il Blocco 1, ma `origin/master` = `b498d58` | `CLAUDE.md:45-46` | commit della Fase B del PLAN | `grep -c "NON pushato" CLAUDE.md` = 0 | chiusa |
| R-06 | PLAN 2026-11-25 | Nessun test runner frontend | `frontend/package.json` | — | scartata: build, lint, grep e CP; un runner è una dipendenza nuova | scartata |
| R-07 | PLAN 2026-11-29 | Nome del file di prova Drive nel fuso dell'utente | `backend/app/drive.py:207`, `routers/backup.py:202`, `tests/test_backup_router.py:426` | — | scartata (scelta dell'utente): cambierebbe la firma di `run_gdrive_probe` e il fake del test, per un file che vive pochi secondi; si usa il fuso di default | scartata |
| R-08 | PLAN 2026-11-29 | `ARCHITECTURE.md` dice "non pushato" per il rimedio Drive e per il Blocco 1 e "NON sono pushati" per i commit successivi, ma `origin/master` = `b498d58` | `docs/ARCHITECTURE.md:463`, `:465`, `:600`, `:630-631` | T9 | `grep -n -i -E "non (sono )?pushat" docs/ARCHITECTURE.md` vuoto | chiusa (T9, 2026-11-30: diciture allineate allo stato reale, solo il PLAN `7a4bfc2` e il branch sono locali) |
| R-09 | PLAN 2026-11-29 | `CLAUDE.md` dice "non pushato" nel paragrafo del rimedio Drive | `CLAUDE.md` (paragrafo "Fase precedente: rimedio Drive") | — | scartata: testo storico di una fase chiusa, vero alla sua data; lo stato del push è nel paragrafo `debt-sweep` (`c3e9283` pushato) | scartata |
| R-10 | review T1, Minor | Commento del router sul `ValueError` dice "solo coercizione di tipo", falso da quando `timezone` ha una `validate` | `backend/app/routers/settings.py:84-88` | — | chiusa dal commit docs che segue T1 (solo commento riscritto) | chiusa |
| R-11 | review T1, Minor | Nome `test_get_settings_returns_all_six_whitelist_keys_with_shape` dice "six" | `backend/tests/test_settings_router.py:54` | — | scartata: l'asserzione confronta con `set(WHITELIST.keys())` e passa; il piano (§2) lascia il file intatto e l'EXEC 1 non dichiara un'eccezione per rinominarlo | scartata |
| R-12 | review T1, Minor | `from sqlalchemy.orm import Session` sotto `TYPE_CHECKING` in `clock.py` | `backend/app/services/clock.py:24-25` | — | scartata: a runtime il modulo importa solo la libreria standard (`from __future__ import annotations`); il vincolo del piano regge | scartata |
| R-13 | review T1, Minor | Nessun caso di test sull'ora ambigua del cambio d'ora (`replace(tzinfo=None)` perde `fold`) | `backend/tests/test_clock.py:304` | — | scartata: `local_now` serve solo per la data di calendario; la notte del cambio d'ora è già coperta dal caso 2026-10-24T22:30Z | scartata |
| R-14 | review T1, Minor | Ramo `except KeyError` di `user_tz` (nome noto, dati di zona illeggibili) non forzato da alcun test | `backend/app/services/clock.py:81-84` | — | scartata: ramo difensivo di una riga che porta al default con warning; il comportamento è lo stesso del ramo `ValueError`, già coperto | scartata |
| R-15 | review T2, Minor | Il test "nessun nome di fuso dopo `SYSTEM_PROMPT`" è solo negativo (`Europe`, `America`, `/`): non vede `CET`, `UTC`, un orario | `backend/tests/test_ai_provider.py` (test in coda, ~518-541) | — | scartata: il test 1 di T2 asserisce l'uguaglianza esatta `SYSTEM_PROMPT + "\n\n" + riga` e la review opus dopo T3 (prescrizione 3) controlla il perimetro dei dati verso il provider | scartata |
| R-16 | review T2, Minor | "Una sola lettura dell'orologio" provata solo indirettamente (uguaglianza delle `system_instruction`) | `backend/tests/test_ai_provider.py` (test dello scavalco, ~465-499) | — | scartata: un `assert len(readings) == 1` sarebbe fragile se un'altra funzione leggesse legittimamente l'orologio; la proprietà è già provata dall'esito | scartata |
| R-17 | review T2, Minor | Import dei test nuovi a metà file con `# noqa: E402` | `backend/tests/test_ai_provider.py` (~380-385) | — | scartata: stesso schema già presente in `test_backup_router.py:491`; rispetta "solo test nuovi in coda" | scartata |
| R-18 | review T2, ⚠️ | Con `session=None` e `history` non vuota, `get_effective("ai_history_max_turns", session)` apre una `SessionLocal` (codice preesistente) | `backend/app/ai/providers/gemini.py:160` | review opus dopo T3 (prescrizione 2) | chiusa dal commit `90fe750`: con `session=None` si usa il default letterale della chiave (come `clock.user_tz(None)`), nessuna `SessionLocal`; 2 test nuovi, verificati rossi senza la correzione | chiusa |
| R-19 | review T3, Minor | Docstring di `_drop_empty_assistant_turns` cita "cap iterazioni senza testo" come causa di turni vuoti, falso dopo T3 | `backend/app/ai/providers/gemini.py:139-146` | — | chiusa nel commit di T3 (giro di fix, solo commento): i turni vuoti restano per i blocchi safety e per le righe persistite prima di T3 | chiusa |
| R-20 | review T3, Minor | Docstring di modulo dice che una divergenza di forma dell'SDK fallisce come `AIProviderError`, non più vero per la sola chiamata finale | `backend/app/ai/providers/gemini.py:13-18` | — | chiusa nel commit di T3 (giro di fix, solo docstring): la regola vale per le chiamate 1-5, la finale degrada a `FALLBACK_TEXT` | chiusa |
| R-21 | review T3, Minor | Nessun test sul confine: errore alla chiamata 5 (ultima del loop) resta `AIProviderError` e non parte la chiamata finale | `backend/tests/test_ai_provider.py` (coda) | — | chiusa nel commit di T3: `test_error_on_the_last_loop_call_is_a_provider_error_and_makes_no_final_call` | chiusa |
| R-22 | review T3, Minor | Nessun test su risposta finale con testo e `function_call` insieme | `backend/tests/test_ai_provider.py` (coda) | — | chiusa nel commit di T3: `test_cap_final_response_with_text_and_function_call_keeps_the_text_and_runs_no_tool` | chiusa |
| R-23 | review T3, Minor | Il test dello scavalco di mezzanotte assume che la prima lettura di `clock._utcnow` sia quella di `answer()` | `backend/tests/test_ai_provider.py` (test dello scavalco, T3) | — | scartata: stesso limite del test analogo di T2 (R-16); l'asserzione di setup finale rende diagnosticabile un'eventuale lettura anticipata | scartata |
| R-24 | review T3, Minor | Il warning della chiamata finale logga solo il nome della classe dell'eccezione: un 400 e un timeout sono distinguibili solo dal tipo | `backend/app/ai/providers/gemini.py` (`_force_final_answer`) | — | scartata: il messaggio può citare la richiesta (domanda dell'utente); il vincolo "mai domanda né messaggio nel log" prevale sulla diagnosi | scartata |
| R-25 | review T3, ⚠️ | Non verificabile con il fake: la vera Interactions API potrebbe rifiutare un `input` di soli `function_result` con `previous_interaction_id` e senza `tools`; in quel caso ogni domanda al cap darebbe `FALLBACK_TEXT` più un warning generico | `backend/app/ai/providers/gemini.py` (`_force_final_answer`) | CP passo 6 (Gemini reale, solo dopo l'ok esplicito dell'utente) | il passo 6 prova una domanda che arriva al cap (o, se non forzabile, registra il limite) e annota l'esito qui. **Passo 6 del 2026-11-29, esito: NON verificata dal vivo.** Modello `gemini-3.1-flash-lite` sovraccarico lato Google (dashboard dell'utente: 12 richieste, 8 errori, 7 × 503 `ServiceUnavailable` e 1 × 504 `GatewayTimeout`). Nessuna domanda ha raggiunto il cap: la chiamata finale senza strumenti non è mai stata tentata. Il ping `gemini-3.8-flash` è scaduto a 60,1 s, quindi l'opzione "altro modello" è stata fermata (nessun override applicato). Resta da fare quando il provider risponde **Seconda prova, 2026-11-29 (modello `gemini-3-flash-preview`, scelto dopo il confronto del passo 4a): VERIFICATA IN PARTE.** Nessuna delle 5 domande vere ha raggiunto il cap di 5 iterazioni (11 chiamate di strumento arrivano in parallelo in una sola iterazione), quindi `_force_final_answer` non è passata dal percorso reale. La forma della richiesta della chiamata finale (solo `function_result` + `previous_interaction_id`, senza `tools`) è però accettata dalla vera API: sonda `gem_400b.py`, 1 chiamata, risposta con testo corretto ("A settembre 2026 hai speso in totale 123,45 €" su un risultato finto). Non provato: la stessa chiamata con `system_instruction` + `FINAL_ANSWER_INSTRUCTION`, e il percorso del cap nel suo insieme. Scoperta collaterale: `gemini-2.5-flash` risponde 400 "Multimodal function responses are not supported for this model" alla seconda chiamata, perché `function_result.result` è una lista di blocchi (`[{"type": "text", ...}]`); i modelli 2.5 vanno quindi evitati finché l'adapter non manda il risultato come stringa (non fatto: fuori dall'ordine). `gemini-3-flash-preview` e `gemini-3.1-flash-lite` accettano la forma attuale | chiusa, parziale accettata (T9, 2026-11-30): forma della chiamata finale verificata dal vivo; percorso del limite coperto dai test; cap non raggiunto dal vivo perché il modello parallelizza i tool |
| R-26 | review opus dopo T3, Minor | Fuori dal cap, se il modello risponde senza `function_call` e con testo vuoto o bloccato da safety, `AIAnswer.text` è `""` con `truncated=False` e il router lo salva come messaggio assistant vuoto (codice preesistente) | `backend/app/ai/providers/gemini.py` (ritorno senza `function_call`, ~l.227-228) | — | scartata: fuori dal perimetro di T3 e della prescrizione 4 (solo il cap); `_drop_empty_assistant_turns` assorbe il turno vuoto nella cronologia; il caso non è nel piano del Blocco 2 e viene segnalato all'utente fra le domande aperte | scartata |
| R-27 | review T4, Minor | Import dei test T4 a metà file con `# noqa: E402` | `backend/tests/test_ai_tools.py` (~444-447) | — | scartata: stesso schema di R-17; rispetta "solo test nuovi in coda" | scartata |
| R-28 | review T4, Minor | La guardia "`insights.py` non importa `app.ai`" non vede gli import relativi (`from ..ai.tools import x`) né `from app import ai` | `backend/tests/test_ai_tools.py` (~715-724) | — | scartata: il modulo usa import assoluti (convenzione del progetto) e il test passa; è una guardia, non un difetto del codice | scartata |
| R-29 | review T4, Minor | Commenti resi falsi da T4 ("byte per byte", "nessuna delle 4 funzioni sopra viene toccata", "zero SQL nuovo") | `backend/app/services/insights.py:13-16`, `:175-180`; `backend/app/ai/tools.py:3-7` | — | chiusa nel commit di T4 (giro di fix, solo commenti) | chiusa |
| R-30 | review T4, Minor | `explicit_none == without_param` è tautologico (stesso default); il test del registry a 4 tool duplica uno esistente | `backend/tests/test_ai_tools.py` (~593, ~755-759) | — | scartata: la baseline calcolata a mano nello stesso test regge la proprietà; il duplicato del registry è richiesto dal brief di T4 | scartata |
| R-31 | review T4, Minor | Un test fissa l'anomalia preesistente per cui `balance_by_account` ignora il filtro `account` | `backend/tests/test_ai_tools.py` (~553-563) | — | scartata: è un test di caratterizzazione commentato del comportamento attuale; chi aggiungerà quel filtro lo aggiornerà | scartata |
| R-32 | review T4, osservazione di design | `get_insights(category=<categoria di entrata>)` senza `type` dà `category_breakdown` vuoto (il default resta `expense`, ADR-0023) mentre trend e saldo mostrano i dati; né la dichiarazione né `SYSTEM_PROMPT` dicono di passare `type="income"` per le entrate: il modello potrebbe leggere il breakdown vuoto come "nessun dato" | `backend/app/ai/tools.py` (dichiarazione di `get_insights`), `backend/app/ai/providers/gemini.py` (`SYSTEM_PROMPT`) | decisione dell'utente a fine EXEC 1; verifica al CP passo 6 (Gemini reale) | chiusa dal commit del passo 0 di EXEC 2 (decisione dell'utente): una frase nella descrizione del parametro `type` di `get_insights` ("per una categoria di entrata va passato `type="income"`"), solo testo, `SYSTEM_PROMPT` invariato; fissata da `test_get_insights_type_description_tells_to_pass_income_for_income_categories` (rosso senza la frase, verde con). La verifica dal vivo (il modello passa davvero `type="income"`) resta al CP passo 6. **Passo 6 del 2026-11-29, esito: verifica dal vivo NON ottenuta.** La domanda sulla categoria di entrata (Stipendio, ottobre 2026) ha dato 502 dopo 32,4 s per il sovraccarico del provider (vedi R-25), prima di qualunque chiamata a strumento. Resta da fare quando il provider risponde. Dato collaterale: "quanto ho speso questo mese?" ha chiamato `get_insights` con `date_from` = `2026-11-01`, `date_to` = `2026-11-29`, `type="expense"` (mese corretto nel fuso configurato) **Passo 4 del 2026-11-29 (`gemini-3-flash-preview`), verifica dal vivo OTTENUTA:** "Quanto ho registrato nella categoria Stipendio a ottobre 2026?" → 1 chiamata `get_insights` con `category="Stipendio"`, `type="income"`, `date_from=2026-10-01`, `date_to=2026-10-31`; risposta <importo> in 4,6 s, uguale al totale della copia del DB (1 transazione `income`, <importo>). Il modello passa `type="income"` da solo | chiusa, verificata dal vivo |
| R-33 | review T5, Minor | Il docstring di `panels_summary` dice "mese corrente" senza dire che ora è nel fuso dell'utente | `backend/app/services/insights.py:380-382` | — | chiusa nel commit di T5 (giro di fix, solo docstring) | chiusa |
| R-34 | review T5, Minor (copertura) | Nessun test vede da dove `panels_summary` prende il fuso: sostituire `user_tz(session)` con `default_tz()` o con UTC fisso lasciava tutto verde (il test di non regressione sta alle 12:00Z, dove UTC e Roma coincidono) | `backend/tests/test_insights_tz_regression.py` | — | chiusa nel commit di T5: nuovo `backend/tests/test_insights_tz_behaviour.py` (3 test, orologio a 2026-11-30T23:30Z, letterali a mano); mutazioni `default_tz()` e UTC fisso verificate rosse, ripristinate | chiusa |
| R-35 | review T5, Minor (copertura) | Nessun test fissa lo `stamp` della probe Drive nel fuso di default | `backend/app/drive.py:207` | — | scartata: il fuso di default per la probe è scelta dell'utente (R-07) e il nome file vive pochi secondi; `git grep "datetime.now()" -- backend/app` vuoto basta come guardia | scartata |
| R-36 | review T5, Minor | Il docstring di `resolve_window_start` contiene ancora la stringa `datetime.utcnow()` | `backend/app/services/insights.py:192` | — | scartata: è un divieto ("nessuna `datetime.utcnow()` qui dentro"), non un uso; il piano limita T5 a una riga di `insights.py` e il criterio di completamento cerca `datetime.now()` | scartata |
| R-37 | review T6 (opus), Important I2 | Prima domanda di una conversazione nuova (`from === null`): fra la fine dell'attesa e la GET del dettaglio la vista mostra "Caricamento..." vuota (l'URL passa a `session_id` solo nel callback di `mutate`, dopo l'`await invalidate`; la query `['ai','sessions',id]` non è in cache) | `frontend/src/pages/AiAssistant.tsx` (`onSuccess` delle opzioni di `useMutation`) | T8b | riaperta il 2026-11-29 (ordine dell'utente, req. g: si chiude se T8b tocca le stesse righe, e le tocca: `settleAnswer` con il prefetch del dettaglio; verifica: `git grep -n "prefetchQuery" -- frontend/src` e CP passo 4b ultimo punto). Scartata in T6: comportamento preesistente (il codice di prima mostrava la stessa vista per la durata della GET), non una regressione; il rimedio (`queryClient.prefetchQuery` del dettaglio nelle opzioni) è una scrittura di cache oltre la lettera di "solo le invalidazioni" (T6) e il prompt di EXEC 2 impone STOP sugli scostamenti. Da riaprire come task piccolo se l'utente lo vuole. **Chiusa dal commit `57385e1` (T8b)**: `settleAnswer` prefetcha il dettaglio (`['ai','sessions',session_id]`) prima che l'URL passi a `session_id` (`git grep -n "prefetchQuery" -- frontend/src`: 1 occorrenza, in `settleAnswer`); approvata dalla review opus. L'assenza del flash "Caricamento..." è dedotta dal codice e dalla review, non ancora vista nel browser: resta all'ultimo punto del CP passo 4b (utente) | chiusa |
| R-38 | re-review fix T6, Minor | `askError` non è legato alla conversazione: dopo un errore, il click su un'altra conversazione dalla lista (o sul `Link` del banner) non lo azzera | `frontend/src/pages/AiAssistant.tsx` (click sulla lista sessioni, `Link` del banner) | — | scartata: preesistente (`queryMutation.error` non si azzerava al cambio conversazione); `newConversation` ora lo azzera. Rimedio, se voluto: `setAskError(null)` accanto ai `setNotice(null)` dei click | scartata |
| R-39 | re-review fix T6, Minor | Un errore che arriva a pagina smontata non lascia traccia al rimontaggio (è nel seed di `seenFailures`, quindi "vecchio"): testo perso, nessun messaggio | `frontend/src/pages/AiAssistant.tsx` (effetto su `failedList`) | T8b | riaperta il 2026-11-29: la regola "ogni domanda finisce con un esito visibile" (D1, req. f) la rovescia; il marcatore è un `Set` di modulo (`shownFailures`) e `gcTime: Infinity` sulla mutazione. Prima: scartata, scelta del piano ("il testo torna solo se la pagina è montata"). **Chiusa dal commit `57385e1` (T8b)**: `shownFailures` è un `Set` di modulo (senza seed) e la mutazione `['ai','query']` ha `gcTime: Infinity`, quindi errore o avviso arrivati a pagina smontata si mostrano al ritorno su `/assistente-ai` e il testo torna nella textarea; la review opus ha verificato che il doppio run di StrictMode e il rimontaggio non mostrano due volte lo stesso esito. Verifica dal vivo di pagina smontata al CP passo 4b (utente) | chiusa |
| R-40 | re-review fix T6, Minor | Finestra di ~un frame fra il primo render e la sottoscrizione di `useMutationState` (un errore o un cambio di stato in quel frame non viene visto) e un render intermedio con bolla sparita e textarea vuota prima del ripristino del testo | `frontend/src/pages/AiAssistant.tsx` | — | scartata: nessun `lazy`/`Suspense` in `frontend/src`, finestra irrilevante; il difetto della bolla ferma c'era già prima | scartata |
| R-41 | review T6 (opus), Minor M2 e M3 | Il banner "in un'altra conversazione" non ha link con `pending.from === null`; `role="status"` su ogni avviso di troncamento storico crea più live region | `frontend/src/pages/AiAssistant.tsx` | — | scartata: entrambi prescritti dal piano (T6: link "se `from` non è `null`"; avviso con `role="status"`) | scartata |
| R-42 | review T7, Minor 1 | Dopo un 422 il messaggio e `aria-invalid` restano finché l'utente non preme Salva di nuovo, anche se ha già corretto il testo | `frontend/src/pages/Settings.tsx` (campo `timezone`) | — | scartata: il brief non chiede il reset; il messaggio sparisce al salvataggio successivo. Rimedio, se voluto: `if (timezoneError) saveMutation.reset()` nell'`onChange` | scartata |
| R-43 | review T7, Minor 2 | Qualsiasi 422 da `PUT /settings` è attribuito al fuso; un 422 di validazione FastAPI (`detail` lista) comparirebbe come "Errore HTTP 422" sotto il campo | `frontend/src/pages/Settings.tsx` (`timezoneError`) | — | scartata: non raggiungibile dalla UI (i numeri sono validati prima dell'invio e `set_values` solleva `ValueError` solo da `validate_timezone`); nessun rimedio ora | scartata |
| R-44 | review T7, Minor 3 | Salvando `" Europe/Rome "` il server riceve il valore tagliato ma il campo mostra ancora gli spazi accanto a "Impostazioni salvate." | `frontend/src/pages/Settings.tsx` | — | scartata: solo estetico; il refetch non reidrata il form per scelta (modifiche non salvate). Rimedio, se voluto: `setValues` con trim in `onSuccess` | scartata |
| R-45 | review T7, Minor 4 | Con l'errore visibile, il `<p>` dell'errore sta tra il testo d'aiuto e `SettingMeta`, mentre il brief dice "subito sotto" il campo per l'errore e "subito dopo" l'aiuto per `SettingMeta` | `frontend/src/pages/Settings.tsx` | — | scartata: le due indicazioni del brief coincidono tranne in questo stato; nessun impatto funzionale | scartata |
| R-46 | CP EXEC 2 (utente), difetto D1, 2026-11-29 | A fine attesa (proxy `canned`, 210 s, 200 con turno non persistito) la domanda è sparita: nessuna risposta, nessun avviso. Regola dell'utente: ogni domanda finisce con un esito visibile (risposta, errore o avviso di mancata risposta). In più la pagina non ha un limite di attesa proprio | `frontend/src/pages/AiAssistant.tsx` (`handleSubmit`, `waitPhrase`, effetto su `failedList`) | T8b | requisiti a-g dell'ordine dell'utente; `git grep -n "ASK_WAIT_LIMIT_MS" -- frontend/src`; `git grep -n -i "puoi riprovare" -- frontend/src` vuoto; CP passo 4b; review `opus` del diff di T8b | **chiusa dal commit `57385e1` (T8b)**: limite `ASK_WAIT_LIMIT_MS` = 240 s in `frontend/src/lib/ask.ts` ((5+1) × 30 s di `gemini.py:107-108` + 60 s di margine); a fine attesa avviso (non errore), testo nella textarea, "Chiedi" attivo, indicatore della sidebar spento; risposta tardiva → nota "risposta arrivata" senza doppioni; 200 con turno assente → blocco "non nella conversazione" dai dati ricevuti. Verificata: build pulita, oxlint solo il warning noto, harness di scratch su `postWithLimit` 22/22 (zero rifiuti non gestiti, timer sempre ripuliti), `git grep -n -i "puoi riprovare"` vuoto, review opus (a-f soddisfatti, 1 Important e 5 Minor, giro di fix 1 e re-review sonnet puliti), proxy `--mode hang` provato. Prova nel browser al CP passo 4b (utente) | chiusa |
| R-47 | review T8b (opus), Important I1 | Un 200 con `session_id` seguito da un 404 del GET dettaglio puliva l'URL e lasciava lo schermo vuoto (il blocco "risposta non nella conversazione" cadeva con `sessionId` nullo): contraddiceva il req. d | `frontend/src/pages/AiAssistant.tsx` (effetto `detailGone`, `showOrphanAnswer`) | T8b, giro di fix 1 | chiusa dal commit `57385e1`: stato `goneSession` impostato dall'effetto `detailGone` prima di togliere `sessione`, `answerSessionId = sessionId ?? goneSession`; la risposta si mostra con la nota anche insieme a `GONE_NOTICE`; verificata dalla re-review sonnet (traccia del caso e dei loop dell'effetto) | chiusa |
| R-48 | review T8b (opus), Minor M1 | L'avviso di mancata risposta restava dopo l'arrivo della risposta tardiva e invitava a rifare la domanda (turno doppio) | `frontend/src/pages/AiAssistant.tsx` (avviso sotto il form) | T8b, giro di fix 1 | chiusa dal commit `57385e1`: `askWarning` tiene il `submittedAt`, `lateAnswer` è derivato in render dallo store; con la risposta tardiva il testo diventa "La risposta è arrivata dopo il limite di attesa… Non serve rifare la domanda." | chiusa |
| R-49 | review T8b (opus), Minor M2 | Risposta tardiva di una domanda nata da una conversazione nuova (`from === null`): visibile solo nella sidebar, l'URL non si sposta (e non deve) | `frontend/src/pages/AiAssistant.tsx` | T8b, giro di fix 1 | chiusa dal commit `57385e1`: la nota porta un `Link` "Apri la conversazione" (solo se `session_id !== sessionId`); nessuna navigazione forzata; il dettaglio è già in cache dal prefetch | chiusa |
| R-50 | review T8b (opus), Minor M3 | `clearAnswer` in `handleSubmit` azzera la guardia `submittedAt` dello store: una risposta tardiva di una domanda precedente potrebbe sovrascrivere quella nuova | `frontend/src/pages/AiAssistant.tsx`, store di modulo | — | scartata (Ruling 17): `recordAnswer` ignora i `submittedAt` più vecchi di quello registrato; il turno tardivo è comunque salvato dal server e il blocco compare solo se manca nella conversazione di quella sessione | scartata |
| R-51 | review T8b (opus), Minor M4 | Un `onLate` che lancia in modo sincrono produceva un rifiuto non gestito dentro `postWithLimit` (caso rosso 6 dell'harness di scratch) | `frontend/src/lib/ask.ts` | T8b, giro di fix 1 | chiusa dal commit `57385e1`: `onLate(data)` in `try/catch`; harness 22/22, zero `unhandledRejection`. L'eccezione è silenziosa per scelta (`settleAnswer` non lancia in modo sincrono) | chiusa |
| R-52 | review T8b (opus), Minor M5 | `invalidate(id)` aveva un ramo `id !== null` morto | `frontend/src/pages/AiAssistant.tsx` | T8b, giro di fix 1 | chiusa dal commit `57385e1`: `invalidate()` senza argomento, 3 punti d'uso | chiusa |
| R-53 | review T8b (opus), Minor M6 | La frase dei 120 s dice "fino a circa 3 minuti", il limite è 4 minuti | `frontend/src/pages/AiAssistant.tsx` (`waitPhrase`) | — | scartata (Ruling 17): "circa 3 minuti" è la durata attesa di una domanda lenta, il limite di 4 minuti è dichiarato solo dalla frase dei 200 s, che lo deriva dalla costante | scartata |
| R-54 | re-review fix T8b (sonnet), Minor | `deleteOne` e `deleteAll` non azzerano `goneSession`: dopo il flusso di R-47 con `sessionId` nullo, "Azzera storico" lascia il blocco "risposta non nella conversazione" fino alla prossima azione | `frontend/src/pages/AiAssistant.tsx` (`deleteOne`, `deleteAll`) | — | scartata: caso raro; il blocco mostra la risposta ricevuta, non dati vecchi, e sparisce alla prossima domanda o a "Nuova conversazione". Rimedio, se voluto: `setGoneSession(null)` nei due `onSuccess` | scartata |
| R-55 | re-review fix T8b (sonnet) e dubbio 2 dell'implementer, Minor | Il `Link` "Apri la conversazione" verso una sessione sparita porta a un'altra 404 con `GONE_NOTICE`; `goneSession` non si azzera col tasto indietro né col `Link` "Vai alla conversazione" | `frontend/src/pages/AiAssistant.tsx` | — | scartata: `goneSession` conta solo con `sessionId` nullo e una risposta ricevuta per quella sessione; la 404 è gestita con avviso | scartata |
| R-56 | re-review fix T8b (sonnet), osservazione fuori scope | Dopo una risposta tardiva il testo resta nella textarea (req. b: torna al timeout) e "Chiedi" resta attivo mentre la nota dice "Non serve rifare la domanda": un doppione resta possibile per scelta dell'utente | `frontend/src/pages/AiAssistant.tsx` | — | scartata: il testo torna al timeout per ordine dell'utente (b) e svuotarlo al tardivo sarebbe una scrittura non richiesta; la nota dichiara che non serve | scartata |
| R-57 | Ruling 13, rilievo dell'SDK | Il limite di 240 s è un taglio della pagina, non una garanzia sul server: l'SDK `google-genai` 2.12.1 ritenta da solo (3 retry, backoff 0,5-8 s, su timeout/rete/408/409/429/5XX; nessun `retry_options` in `backend/app/`), quindi il massimo teorico del server è ~741 s (~12 min) contro i 180 s di `gemini.py:107-108` | `backend/app/ai/providers/gemini.py`, `frontend/src/lib/ask.ts` | decisione dell'utente | scartata: nessuna modifica applicata (alzare la costante o ridurre i retry è una decisione dell'utente); la pagina non afferma mai che il server si è fermato e l'avviso dice che la domanda potrebbe essere stata elaborata comunque. Segnalata nel rapporto di fine EXEC 2. **Riaperta come R-58 il 2026-11-29** dopo il sovraccarico di Gemini visto dal vivo; la lettura del codice dell'SDK in R-58 corregge l'enunciato sui timeout | scartata |
| R-58 | passo 6 del CP, 2026-11-29 (utente: dashboard Google; lettura del codice SDK) | **Tentativi automatici dell'SDK e tempo massimo reale di una domanda.** `google-genai` 2.12.1, percorso `client.interactions` (`_gaos`): `_translate_retry_config` senza `retry_options` dà `max_retries = 2 + 1 = 3` (quindi 4 tentativi in tutto, `google_genai.py:122,142`); strategia `attempt-count-backoff`, attese `0,5 s · 2^n` con tetto di 8 s e riduzione casuale fino al 25 %, cioè circa 0,5 + 1 + 2 = 3,5 s al massimo, oppure il valore di `Retry-After`/`retry-after-ms` se presente (`retries.py`); codici ritentati `408, 409, 429, 5XX` (`interactions.py`). Il `timeout` per chiamata (30 s, `gemini.py:108`) vale **per tentativo** (`basesdk.py:215`). Dal vivo i timeout NON risultano ritentati: il ping a 60 s è fallito a 60,1 s e la domanda 2 a 30,2 s (la conversione dell'eccezione passa dagli hook, quindi è un dato empirico, non letto in modo completo nel codice). Le 4 domande dei primi tentativi hanno generato 12 richieste lato Google. **Tempo massimo:** con soli timeout 6 chiamate × 30 s = 180 s più al più 6 × 3,5 s di attese = circa 201 s (sotto i 240 s di `ASK_WAIT_LIMIT_MS`); con risposte di stato lente e ritentate (un 504 che arriva dopo circa 30 s, visto dal vivo) 6 × (4 × 30 + 3,5) = 741 s, circa 12 min. Confronto: ADR-0040 p.4 dice "circa 3 minuti" (= 6 × 30 s, vero solo senza retry di stato lenti) e il taglio di pagina è 240 s: sono coerenti tra loro, ma il server può lavorare ben oltre. **Rimedio proposto, NON applicato:** nel client creato da `_build_default_client` passare `http_options` con `retry_options` a 1 solo tentativo di ripetizione (`attempts=1`, attesa ≤ 0,5 s: assorbe un 503 passeggero, non li moltiplica) e una scadenza globale monotona nel loop di `answer()` (circa 170 s) con `timeout=min(30, residuo)` per chiamata; la chiamata finale degrada comunque a `FALLBACK_TEXT`. Limite risultante: 170 + 30 + 0,5 = circa 200 s, sotto i 240 s e vicino ai "circa 3 minuti". In alternativa lasciare i retry e alzare `ASK_WAIT_LIMIT_MS` (decisione sul prodotto, peggiora l'attesa) | `backend/app/ai/providers/gemini.py` (`_build_default_client`, `answer`), `frontend/src/lib/ask.ts` (solo se si rivedono i limiti), ADR-0040 p.4 | **T8c [ai-agent]** (definita nel piano il 2026-11-29 su ordine dell'utente; il rimedio effettivo è un solo tentativo per chiamata con `http_status_codes=[999]`, scadenza globale 150 s, limite di pagina 180 s: ADR-0040 p.10) | test di `test_ai_timing.py` con client e orologio finti: una sola chiamata su 503, scadenza globale rispettata, ultima chiamata che degrada a `FALLBACK_TEXT`; la suite backend resta verde **Chiusa dai commit `53e740d` (server) e `2323a28` (pagina)**: un solo tentativo per chiamata (`HttpRetryOptions(attempts=1, http_status_codes=[999])`, verificato con una sonda: 1 richiesta su 503 sia per `interactions.create` sia per `models.list`), scadenza globale 150 s con `timeout=min(30, residuo)`, ultima chiamata che degrada a `FALLBACK_TEXT`, limite di pagina 180 s e frase d'attesa a 150 s. Tempo massimo del server ≈ 150 s più l'esecuzione dei tool (la review opus nota che `timeout` è per fase httpx, non un totale: margine di 30 s) | chiusa |
| R-59 | passo 6 del CP, 2026-11-29 | **Il 502 mostrato all'utente dice "timeout" anche quando la causa è un 503 di Google.** `gemini.py:232` incapsula l'eccezione nel testo (`chiamata al provider Gemini fallita o risposta in forma inattesa: {exc}`) e `routers/ai.py:52` lo passa a `detail` dopo `redact`: l'utente legge "Request timed out. This is a client-side timeout. You can increase the timeout by setting the `timeout` argument…", un suggerimento tecnico inutile e fuorviante (il sovraccarico era del provider, 503/504) | `backend/app/ai/providers/gemini.py:232`, `backend/app/routers/ai.py:52` | **T8c [ai-agent], insieme a R-58** | Decisione dell'utente del 2026-11-29 (ADR-0040 p.10): 503 con messaggio fisso "Servizio AI momentaneamente non disponibile, riprova tra poco." per 408/429/5xx/timeout/connessione; 504 con testo distinto per la scadenza globale; ogni altro errore dell'adapter con messaggio fisso senza testo d'eccezione; dettaglio tecnico solo nel log. Il ramo `AIProviderError` generico del router non cambia, quindi i test esistenti (`timeout simulato`, sentinella redatta) restano intatti **Chiusa dal commit `53e740d`**: 503/504 con messaggi fissi, nessun testo d'eccezione nelle risposte (la review opus ha confermato che nessun nuovo codice alimenta `redact(str(exc))`) | chiusa |
| R-60 | ordine dell'utente del 2026-11-29 (prova dal browser) | **Modello Gemini non selezionabile dall'utente**: con il provider sovraccarico non c'è modo di provare un altro modello senza modificare `.env` e ricostruire. Serve la chiave `ai_model` in `/settings` (ottava), `GET /ai/models` di sola consultazione e il campo "Modello" in `/impostazioni`; default invariato | `backend/app/services/settings.py`, `backend/app/ai/providers/gemini.py`, `backend/app/routers/ai.py`, pagina `/impostazioni` | **T8d [ai-agent + react-ui-agent]** | test di precedenza DB > env > default, cambio effettivo alla domanda successiva, 422 su nome non valido, `GET /ai/models` con provider finto e assente; elenco chiavi 7 → 8 (unica modifica a un test esistente) **Chiusa dai commit `fef9d63` (backend), `79164f0` e `d02c4d3` (pagina)**; il fix `d02c4d3` risponde alla review opus (I1 il form mandava sempre `ai_model` e con AI non configurata il 422 bloccava ogni salvataggio, I2 ogni salvataggio fissava il modello nel DB): ora `ai_model` parte nel PUT solo se non vuoto e diverso dal valore effettivo. Minori della review lasciati aperti: M3 un nome di modello inesistente (404) dà il 502 generico invece di un messaggio dedicato; M4 `_resolve_provider_for_models` legge `dependency_overrides`; M5 il 422 è attribuito al campo per prefisso del messaggio; l'elenco di `GET /ai/models` include anche modelli non di chat (`transcribe`, `nano-banana`) e modelli 2.5 che il formato attuale non supporta (R-25) | chiusa |
| R-61 | ordine dell'utente del 2026-11-29 (prova dal browser dopo T8d) | **Elenco dei modelli troppo largo e nessuna alternativa automatica al sovraccarico**: `GET /ai/models` propone modelli non gratuiti, non provati o non adatti al formato, e con un 503 l'utente deve scegliere a mano un altro modello. Serve un elenco ristretto a modelli con riga gratuita e sonda a due passaggi riuscita, e il valore `auto` (catena con passaggio al successivo solo sulla prima chiamata e solo per 503/429/modello non trovato) | `backend/app/ai/models.py` (nuovo), `backend/app/ai/providers/gemini.py`, `backend/app/ai/provider.py`, `backend/app/routers/ai.py`, `backend/app/services/settings.py`, pagine `/impostazioni` e `/assistente-ai` | **T8e [ai-agent + react-ui-agent]** (ADR-0040 p.12) | test mocked di `test_ai_model_auto.py` e `test_ai_model_allowlist.py`; prova dal vivo su 8001 con `ai_model=auto` | **chiuso** (7c5dea8 backend, ee70106 frontend, f8fcf89 fix review). Dal vivo su 8001 con `auto`: "quanto ho speso a settembre 2026?" → <importo> in 4,0-4,8 s, `model` = `gemini-3.5-flash-lite` (il log mostra il passaggio da `gemini-3-flash-preview`, sovraccarico); una prova isolata con entrambi sovraccarichi → 503 fisso in 2,5 s. Review opus: 0 Critical, 2 Important, 6 Minor. **I1 corretto**: un 404 in coda a una catena già percorsa per errori di ripiego dava l'errore generico (502) invece del 503 fisso; ora `AIProviderUnavailable`, con test (e un test che il 404 con modello esplicito resta generico). **I2 non corretto, dichiarato**: con `GET /ai/models` non disponibile il menu offre solo "Automatico" e il valore in uso (il campo di testo libero è tolto: con l'allowlist in scrittura un nome digitato a mano sarebbe quasi sempre rifiutato); "Automatico" resta la scelta consigliata. Minor corretti: M2 (il log di scadenza riporta il modello), M3 (etichetta "Modello:" solo sull'ultimo messaggio dell'assistente), M4 (i test su 504/timeout/400/401/403/forma inattesa verificano la classe d'errore esatta), M5 (test sul messaggio esatto del ramo "fuori elenco"; nota: il regex di formato accetta maiuscole e una lettera, quindi quei casi arrivavano già al controllo dell'allowlist), M6 (`model=model` nel return coerente). **M1 lasciato**: il ripiego scatta per ogni 5xx tranne 504, come nel testo di ADR-0040 p.12 (la formulazione "solo 503" del prompt è la forma ristretta dello stesso criterio). Suite: 937 passed, 2 skipped |
| R-62 | ordine dell'utente del 2026-11-30 (dopo T8e) | **L'elenco dei modelli è una costante di codice**: un modello nuovo di Google, o uno oggi sovraccarico che torna sano, entra solo con una modifica del codice e una nuova sonda a mano. L'API non espone il piano gratuito; l'unica prova è chiamare il modello. Serve rilevamento automatico dei candidati da `models.list`, verifica a un clic (mai su un GET), persistenza senza schema, catena di `auto` calcolata | `backend/app/ai/models.py`, `backend/app/ai/model_checks.py` (nuovo), `backend/app/ai/providers/gemini.py`, `backend/app/ai/provider.py`, `backend/app/routers/ai.py`, `backend/app/services/settings.py`, pagina `/impostazioni` | **T8f [ai-agent + react-ui-agent]** (ADR-0040 p.13) | test mockati di `test_ai_model_discovery.py`; prova dal vivo su 8001 (`GET`, una `POST /ai/models/verify`, `GET`, domanda con `auto`) | **chiuso** (`e218b9d` docs, `66005e3` backend, `473cb70` pagina, `7441e38` fix review). Dal vivo su 8001: 6 candidati nuovi; una sola `POST /ai/models/verify` in 47,2 s: `gemini-3.1-flash-lite` e `gemini-3.1-flash-lite-preview` ammessi, `gemini-3.5-flash`, `3.6-flash`, `3.7-flash`, `3.8-flash` da riprovare (503/timeout); `GET` successivo: 4 selezionabili e 4 ancora nuovi; "quanto ho speso a settembre 2026?" con `auto` → <importo> in 5,8 s, `model` = `gemini-3-flash-preview`. Review opus (effort ridotto, senza Bash): 0 Critical, 1 Important, 4 Minor. **I1 corretto** (`7441e38`): due verifiche contemporanee sondavano gli stessi candidati e l'ultima scrittura vinceva; ora un lock di processo non bloccante (l'app ha un solo worker uvicorn), la seconda risponde subito con un messaggio fisso senza sondare né scrivere. **M3 corretto** (`7441e38`): se la scadenza globale taglia almeno un candidato la risposta lo dice con un messaggio fisso. **M1 lasciato, limite noto (SUPERATO da T8f-ter: la catena ora si incrocia con `models.list`)**: la catena viva non si incrocia con `models.list`, quindi un modello ammesso e poi ritirato da Google resta in testa alla catena e costa una chiamata (404) a domanda finché non si cancella il file delle verifiche; il fallback regge. **M2 lasciato**: la regola accetta zeri iniziali (`gemini-03-flash`), rischio nullo con i nomi reali. **M4 lasciato**: il client non ha timeout proprio, l'attesa di circa 120 s dipende dal browser; a errore la pagina rilegge comunque l'elenco. Altri limiti noti: un "escluso" è definitivo (per riprovarlo si cancella il file; SUPERATO da T8f-ter: la verifica sonda anche gli esclusi); un salvataggio fallito dà un messaggio fisso e gli esiti si rifanno. Suite: 1056 passed, 2 skipped; `alembic heads` `0008`. **T8f-bis (solo pagina, ordine dell'utente del 2026-11-30 dopo la prova dal browser)**: la regola di ammissione non cambia; la pagina non spiegava perché i modelli scoperti non fossero selezionabili. Ora i candidati non ancora ammessi sono opzioni **disabilitate** in fondo alla tendina con "(da verificare)" (non selezionabili né inviabili) e, dopo la verifica, una riga "N aggiunti, M da riprovare" (più "K esclusi" se ce ne sono) e un testo fisso per esito: ammesso "aggiunto all'elenco", da riprovare "Google non ha risposto (servizio sovraccarico): riprova più tardi", escluso "non utilizzabile con questo piano o con l'app". Nessun dato nuovo dal backend. Nel repo non esistono test di pagina (nessun runner nel frontend): verifica con build e oxlint; nessuna nuova `POST /ai/models/verify` lanciata **T8f-ter (rettifica di p.13, ordine dell'utente del 2026-11-30 dopo la prova di T8f-bis)**: "Verifica modelli" sonda TUTTI i candidati di `models.list` (nuovi, da riprovare, ammessi, esclusi, di base), in ordine in-uso → nuovi → esclusi; un esito definitivo (400/403/404/429 a quota zero) toglie il modello da menu e catena anche se ammesso o di base (`removed`, scritto come escluso); un esito temporaneo su un modello in elenco lo lascia (`kept`, mai scritto); la sonda riuscita su un modello già in elenco è `confirmed` (scritto come ammesso); un escluso che risponde torna ammesso. Un modello assente da `models.list` non è né nel menu né nella catena di `auto` (una `models.list` per domanda, solo con `auto`); catena vuota → modelli di base elencati, poi messaggio fisso. Il valore salvato che esce dall'elenco resta in uso. Scadenza globale (120 s, comprende l'elenco) e una verifica alla volta invariate: tempo massimo ≈120 s, nessun timeout lato pagina da alzare. Pagina: pulsante sempre disponibile con l'elenco, testi fissi "non più utilizzabile, tolto dall'elenco", "nessuna risposta, mantenuto", "confermato, resta nell'elenco". Commit `99b70fe` (backend), `5ac98f7` (pagina) e la correzione della review. Review Opus sul solo diff: 0 Critical, 2 Important corretti (I1 un modello in uso con 503 non va riportato come ripescato; I2 un confermato non va contato come aggiunto: nuovo esito `confirmed`), 3 Minor lasciati come limiti noti in ADR-0040 (M3 testo per escluso con 503, M4 elenco in `auto` fino a 10 s e ramo di errore, M5 ripiego su base escluso solo nel log). Suite: 1080 passed, 2 skipped; `alembic heads` `0008`; nessuna `POST /ai/models/verify` lanciata |
| R-63 | review finale Opus T10 (2026-11-30), Minor M-A/M-B/M-E | **Commenti e docstring non allineati dopo T8e/T8f-ter**: `gemini.py:96` dice che il frontend aspetta la scadenza della verifica più un margine, ma `Settings.tsx` non ha timeout lato client; `routers/ai.py:97-98` e `Settings.tsx:190-191` parlano ancora di un "campo di testo libero" di ripiego (tolto in T8e); `services/settings.py:8-11` dice "le quattro chiavi… le altre tre", ma le chiavi sono otto | `backend/app/ai/providers/gemini.py`, `backend/app/routers/ai.py`, `backend/app/services/settings.py`, `frontend/src/pages/Settings.tsx` | dopo il merge, insieme a una prossima modifica di quei file | solo commenti, nessun effetto a runtime: non corretti in T10 per non forzare un rebuild dello stack di prova a fine blocco | registrata, Minor accettato |
| R-64 | review finale Opus T10, Minor M-C/M-D | **Pagina Settings, due difetti minori**: il testo dell'esito `retry` ("Google non ha risposto (servizio sovraccarico)…") afferma una causa che `_probe_outcome` non garantisce (vale anche per 401, nessuna chiamata di funzione, testo vuoto, errori di forma); se l'utente sceglie un modello nel menu senza salvare e la verifica lo toglie, `values.ai_model` resta su un valore non più tra le opzioni e il salvataggio dà 422 (messaggio fisso); con zero modelli del seed elencati da Google e nessun messaggio la pagina non spiega nulla | `frontend/src/pages/Settings.tsx:69`, `:399`, `:411-416` | dopo il merge | correzioni proposte: testo neutro "esito non definitivo: riprova più tardi"; in `onSuccess` della verifica riportare `values.ai_model` a `currentModel` se non è più in `modelOptions`; si somma al limite noto M3 | registrata, Minor accettato |
| R-65 | review finale Opus T10, Minor M-F | **`model_checks.py:102-103`**: se `os.fdopen` fallisce dopo `mkstemp`, il descrittore non viene chiuso (il tmp viene cancellato); manca l'fsync della cartella dopo `os.replace` | `backend/app/ai/model_checks.py` | dopo il merge | caso rarissimo, file rigenerabile con una nuova verifica | registrata, Minor accettato |
| R-66 | review finale Opus T10, Minor N-1..N-5 | **Pagina e test**: N-1 `AiAssistant.tsx:442` mostra `error.message` per errori non `ApiError` (rete caduta: "Failed to fetch"; nessun secret, schema già presente prima del branch a `:583`, `:586`, `:616`, `:645`), meglio un testo fisso; N-2 l'avviso di timeout è stato del componente e non ricompare dopo un cambio pagina (la risposta si ritrova nella conversazione); N-3 il `_Client` di `test_ai_model_auto.py:57-60` non ha `models`, quindi i test della catena passano dal ramo "elenco fallito" (corretto ma implicito); N-4 nessun test fissa `VERIFY_DEADLINE_SECONDS == 120`; N-5 `test_ai_timing.py:174` ha un'asserzione vuota se `status` è `None`. Nota: nessun test automatico del frontend su D1, arrivo tardivo e limite di attesa (verificati per lettura e dal vivo) | `frontend/src/pages/AiAssistant.tsx`, `backend/tests/test_ai_model_auto.py`, `test_ai_model_discovery.py`, `test_ai_timing.py` | dopo il merge (vitest per il frontend, se si decide di introdurlo) | nessuno rischio di sicurezza o dati | registrata, Minor accettato |
| R-67 | review finale Opus T10, fuori perimetro (preesistente) | **`answer()` crea il client fuori dal try** (`gemini.py:510`): un errore nella costruzione del client darebbe un 500 invece di un errore di dominio | `backend/app/ai/providers/gemini.py` | non di questo blocco | preesistente, non introdotto dal branch | registrata, Minor accettato |

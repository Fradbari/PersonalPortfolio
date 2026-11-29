# Piano `ai-chat-ux` — Blocco 2: chat AI, livello minimo

- Branch: `ai-chat-ux`, da `master` **dopo il merge del Blocco 1** (`data-ops`)
- Data: 2026-11-25
- ADR: **ADR-0040** (`Proposed` nella sessione di piano, `Accepted` in T7 dopo la review finale)
- Metodo: `superpowers:subagent-driven-development`, review dopo ogni task
- Schema: **nessuna** revision; `alembic heads` resta quello lasciato dal Blocco 1
- `phase` resta `"14"`, `app.version` → `"0.1.0-phase14.3"`
- Dipendenze frontend nuove: `react-markdown`, `remark-gfm` (motivate in ADR-0040 p.5). Nessuna
  dipendenza backend nuova

## 1. Contesto

L'utente segnala che la chat sembra bloccata mentre lavora e a volte risponde vuoto. ADR-0040 fissa
il livello minimo: risposta mai vuota, avviso parziale con la causa vera, attesa visibile, markdown
reso come dato non fidato, traccia dei tool chiusa sotto la risposta. Lo streaming SSE è citato in
ADR-0040 p.7 come evoluzione e **non** fa parte di questo piano.

## 2. Stato verificato (letto il 2026-11-25, da riconfermare in T0)

- **Adapter** `backend/app/ai/providers/gemini.py`: `MAX_ITERATIONS = 5` (l.84),
  `REQUEST_TIMEOUT_SECONDS = 30` (l.85); loop a l.151; con chiamate a tool all'ultima iterazione i
  tool vengono eseguiti (l.188-198) e poi il ramo di l.200-203 ritorna `text=last_text` (vuoto se il
  modello ha chiesto solo tool) e `truncated=True`, **senza** rimandare i risultati al modello.
  `SYSTEM_PROMPT` l.38-51. `_drop_empty_assistant_turns` (l.106-118) scarta dalla cronologia i turni
  assistant vuoti.
- **Test dell'adapter** `backend/tests/test_ai_provider.py`: il test del cap (l.285-302) asserisce
  `len(calls) == GeminiProvider.MAX_ITERATIONS` (l.301) e `len(tool_calls) == MAX_ITERATIONS`
  (l.302); `test_max_iterations_is_five` (l.370-371). Fake riusabili: `_FakeClient`,
  `_text_interaction`, `_function_call_interaction` (l.131-162).
- **Tool** `backend/app/ai/tools.py`: `list_transactions` filtra `category` a doppio dominio
  (`category_raw` oppure `Category.name`, l.73-85); `get_insights` (l.116-145) accetta solo
  `date_from`, `date_to`, `account`, `type` e chiama `monthly_trend`, `category_breakdown`,
  `balance_by_account` di `app/services/insights.py` (l.25, 63, 103). Dichiarazione di `get_insights`
  a l.219-252. `test_ai_tools.py` vieta token di scrittura nel sorgente del registry (l.360-367) e
  fissa i 4 tool (l.370-371).
- **`GET /insights`**: 5 test F5 in `backend/tests/test_insights.py` (l.64, 78, 88, 101, 111).
- **Router** `backend/app/routers/ai.py`: la risposta del provider è persistita così com'è
  (`content=answer.text`, `truncated=answer.truncated`, l.137-139) e restituita (l.147-149).
- **Pagina** `frontend/src/pages/AiAssistant.tsx`: la textarea si svuota solo in `onSuccess` (l.170);
  il pulsante mostra "Sto pensando..." (l.371); l'avviso di `truncated` dice "dati troncati durante
  l'elaborazione" (l.341-344); il contenuto assistant è testo grezzo `whitespace-pre-wrap` (l.347);
  `ToolTrace` (l.68-88) è sempre aperta sotto il titolo "Risposta".
- **Frontend**: nessun test runner (script `dev`, `build` = `tsc -b && vite build`, `lint` = `oxlint`).
  Le verifiche del frontend sono build, lint, grep e controllo visivo al CP.
- **Immagine**: `backend/Dockerfile` costruisce il frontend nello stage `node:20-slim` con `npm ci`
  (l.3-8): le dipendenze nuove entrano nell'immagine, quindi serve il gate arm64.

## 3. Decisioni finali (ADR-0040)

1. All'ultima iterazione con richieste di tool: esecuzione dei tool, poi **una** chiamata finale
   **senza tool** che rimanda i risultati e chiede di rispondere con i dati raccolti. Testo vuoto →
   testo fisso che suggerisce di restringere la domanda. `truncated` vero in entrambi i casi.
   `MAX_ITERATIONS` resta 5; le chiamate al provider per domanda diventano al più 6.
2. `truncated` invariato nel significato e nello schema; cambia solo il testo dell'avviso in UI.
3. `category` opzionale su `get_insights`, stesso filtro a doppio dominio di `list_transactions`;
   `GET /insights` byte-identico; registry invariato (4 tool, sola lettura).
4. Domanda subito visibile e textarea svuotata; tempo trascorso e frasi legate solo al tempo;
   `prefers-reduced-motion`; **nessun** pulsante Annulla.
5. Markdown con `react-markdown` + `remark-gfm`: niente `rehype-raw` né HTML grezzo, niente immagini
   remote (solo il testo alternativo), link solo su click con `rel="noopener noreferrer"` e
   `target="_blank"`, `urlTransform` di default, stili dai token del tema.
6. Traccia dei tool sotto la risposta, in un `<details>` chiuso di default.

## 4. Stack di prova `pp-aiux`

Stessa regola del piano `data-ops` §4: **lo stack di produzione non si ricostruisce mai dal
branch**. Stack separato con questi valori:

- progetto `pp-aiux`; immagine `personal-portfolio-backend:aiux`; `container_name: pp-aiux-backend`;
- `ports: !override ["8001:8000"]`, con il controllo che venga pubblicata **solo** `8001`:

  ```bash
  docker compose -p pp-aiux -f docker-compose.yml -f <scratch>/docker-compose.aiux.yml config --format json | python -c "import json,sys; print(json.load(sys.stdin)['services']['backend']['ports'])"
  ```

  Si estraggono solo le porte: il `config` completo stamperebbe anche le variabili d'ambiente
  risolte;
- volumi su directory di scratch (DB, replica, backups); `<scratch>` temporanea, **fuori dal repo e
  fuori da qualunque cartella sincronizzata da OneDrive** (debito 18), cancellata a fine blocco (T6);
- variabile del token OAuth a stringa vuota (Drive spento); `AI_PROVIDER` vuoto, **salvo** la prova
  con Gemini reale del CP, che si fa solo con l'ok dell'utente;
- DB: file scratch **vuoto**, migrato a head all'avvio del container. Non serve una copia del DB vivo,
  salvo per la prova con Gemini reale: copia in sola lettura con la stessa procedura del piano
  `data-ops` §4 passo 2, eseguita dentro `pp-backend`, **solo dopo l'ok esplicito dell'utente,
  chiesto prima della copia**. È l'unico accesso al DB vivo del blocco.

Avvio con `up -d --build backend` (Metabase mai avviata), chiusura con `down`.

## Punti aperti prima dell'EXEC

Registrati il 2026-11-27, durante l'EXEC 2 di `data-ops` (solo la nota: nessuna soluzione, nessun
codice).

- **Il modello non riceve la data corrente.** `SYSTEM_PROMPT` è una costante fissa in
  `backend/app/ai/providers/gemini.py` (l.38, passata come `system_instruction` a l.156) e non
  contiene alcuna data. Effetto osservato il 2026-11-27: alla domanda "questo mese" il modello ha
  risposto con **maggio 2025**, cioè ha risolto il riferimento relativo con la data del proprio
  addestramento.
- **Da decidere in PLAN**, con **rettifica di ADR-0040** (il perimetro attuale di ADR-0040 non
  copre il contesto temporale della conversazione). Finché la decisione non è presa, **il T0 di
  questo piano si ferma**: non si apre il branch `ai-chat-ux`.

## 5. Task

### T0 — Branch e verifiche di partenza [main]

`git switch -c ai-chat-ux` da `master` aggiornato al merge del Blocco 1. Registrare nel ledger l'id
dell'immagine di produzione (`docker image inspect personalportfolio-backend:latest --format
'{{.Id}}'`) e il numero di test della suite.

Verifica: `git status --short` vuoto; `cd backend && python -m pytest -q` verde (numero registrato);
`cd backend && alembic heads` → una riga; righe del §2 riconfermate (se non corrispondono: STOP).

### T1 — Risposta finale forzata [ai-agent]

ADR-0040 p.1. File: `backend/app/ai/providers/gemini.py`; `backend/tests/test_ai_provider.py` (test
nuovi in coda + l'eccezione dichiarata).

- Costanti di classe nuove: `FINAL_ANSWER_INSTRUCTION` (rispondi ora con i dati già raccolti, di'
  cosa manca, non chiedere altri tool) e `FALLBACK_TEXT` ("Non sono riuscito a completare l'analisi
  entro il limite di passaggi. Prova a restringere la domanda: un mese, una categoria o un conto.").
  `MAX_ITERATIONS` resta 5 (`test_max_iterations_is_five` intatto).
- Ramo di l.200-203: invece di ritornare, chiamata finale con `input` = i `function_result` appena
  prodotti, `previous_interaction_id` = id dell'ultima interazione, **senza** la chiave `tools`, con
  `system_instruction` = `SYSTEM_PROMPT` + `FINAL_ANSWER_INSTRUCTION`. Eventuali `function_call` in
  quella risposta **non** si eseguono. Testo vuoto o solo spazi → `FALLBACK_TEXT`.
- **Errore della sola chiamata finale** (eccezione del client o risposta di forma inattesa):
  `logger.warning` senza il testo della domanda, poi `FALLBACK_TEXT` con `truncated=True`, mai 502. È
  un'aggiunta di robustezza dentro ADR-0040 p.1 ("risposta mai vuota"): i tool sono già stati
  eseguiti, e un errore sull'ultima chiamata non deve buttare via la domanda. Gli errori delle
  chiamate 1-5 restano `AIProviderError` → 502 come oggi.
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
- fake che chiede tool per 5 iterazioni e poi risponde con testo → quel testo, `truncated is True`;
- chiamata finale che solleva → `FALLBACK_TEXT`, `truncated is True`, nessuna eccezione;
- chiamata finale con testo di soli spazi → `FALLBACK_TEXT`;
- domanda risolta prima del cap → nessuna chiamata finale (i test di l.165-283 restano intatti e
  verdi).

Verifica: `cd backend && python -m pytest tests/test_ai_provider.py tests/test_ai_router.py tests/test_ai_sessions.py tests/test_ai_history.py -q`
(i tre file che chiamano `POST /ai/query`).

### T2 — `category` su `get_insights` [ai-agent]

ADR-0040 p.3. File: `backend/app/services/insights.py`; `backend/app/ai/tools.py`;
`backend/app/ai/providers/gemini.py` (solo `SYSTEM_PROMPT`); `backend/tests/test_ai_tools.py` (solo
test in coda).

- `services/insights.py`: helper `category_clause(category)` con il filtro di `tools.py:80-85`
  spostato qui; `list_transactions` lo riusa con comportamento identico. `monthly_trend`,
  `category_breakdown` e `balance_by_account` ricevono `category: str | None = None` come **ultimo**
  argomento keyword; il filtro si applica solo se non è `None`. Nessun'altra funzione del modulo
  cambia.
- `tools.get_insights`: parametro `category`, passato a tutte e tre le funzioni. Dichiarazione: la
  proprietà `category` con la stessa descrizione di `list_transactions`.
- `SYSTEM_PROMPT`: per una domanda su una categoria si usa `get_insights` con `category`;
  `list_transactions` serve per elencare righe, non per sommare.
- `backend/app/routers/insights.py` **non** si tocca.

Test: `get_insights(category=<raw>)` filtra trend, breakdown e saldo per conto; il nome canonico di
una categoria riconciliata trova le stesse righe del raw; `category=None` dà lo stesso risultato di
oggi; la dichiarazione contiene `category`; registry ancora a 4 tool; test di
`test_ai_tools.py:360-410` (nessuna scrittura, nessuna persistenza chat) intatti.

Verifica: `cd backend && python -m pytest tests/test_ai_tools.py tests/test_insights.py tests/test_insights_service.py tests/test_insights_panels.py tests/test_insights_panels_service.py -q`
e `git diff --stat master -- backend/app/routers/insights.py` vuoto.

### T3 — Attesa visibile e avviso corretto [react-ui-agent]

ADR-0040 p.2, p.4. File: `frontend/src/pages/AiAssistant.tsx`.

- Invio: `setPendingQuestion(q)` e textarea svuotata **subito**. Errore: il testo torna nella
  textarea solo se nel frattempo è rimasta vuota (non si sovrascrive una domanda nuova).
- Bolla di attesa sotto la domanda in sospeso: contatore dei secondi trascorsi (aggiornato ogni
  secondo, `aria-hidden`, intervallo cancellato in `onSettled` e allo smontaggio) e una regione
  `aria-live="polite"` con frasi che cambiano **solo** a soglie di tempo (per esempio 0, 20, 60 e
  120 s: "Analisi in corso…", "Sto ancora lavorando…", "Le domande ampie richiedono più passaggi…",
  "Può richiedere fino a circa 3 minuti."). Il contatore resta fuori dalla regione live, così il
  lettore di schermo non annuncia ogni secondo. Mai frasi su un passo specifico.
- Animazione solo con `motion-safe:`; con `prefers-reduced-motion` nessuna animazione.
- Pulsante "Chiedi" disabilitato durante l'attesa; nessun pulsante Annulla.
- Avviso di `truncated`: "Risposta parziale: raggiunto il limite di passaggi di analisi. Prova a
  restringere la domanda." con `role="status"`.

Verifica: `cd frontend && npm run build && npm run lint`; `git grep -n "dati troncati" -- frontend/src`
vuoto.

### T4 — Markdown come dato non fidato [react-ui-agent]

ADR-0040 p.5. File: `frontend/package.json`, `frontend/package-lock.json`; nuovo
`frontend/src/components/AiMarkdown.tsx`; `frontend/src/pages/AiAssistant.tsx`.

- `npm install react-markdown remark-gfm` (versioni annotate nel ledger).
- `AiMarkdown`: `remarkPlugins={[remarkGfm]}`, **nessun** `rehypePlugins`, nessun `urlTransform`
  personalizzato. Componenti: `a` con `target="_blank"` e `rel="noopener noreferrer"`; `img` che
  **non** rende mai `<img>` ma uno `<span>` con `[immagine: <alt>]` (o `[immagine]`); tabelle dentro un
  contenitore `overflow-x-auto`; `th`/`td`/`code`/`pre`/liste con soli token del tema.
- Solo i messaggi assistant passano da `AiMarkdown`; quelli dell'utente restano testo semplice.

Verifica: `cd frontend && npm run build && npm run lint`; `npm ls react-markdown remark-gfm`;
`git grep -n -E "rehype-raw|dangerouslySetInnerHTML|<img" -- frontend/src` → nessuna occorrenza
nuova (confronto con `master`).

### T5 — Traccia dei tool chiusa [react-ui-agent]

ADR-0040 p.6. File: `frontend/src/pages/AiAssistant.tsx`. `ToolTrace` sotto la risposta, dentro
`<details>` chiuso di default, con `<summary>` "Strumenti usati (N)"; "Nessun tool chiamato" resta.

Verifica: `cd frontend && npm run build && npm run lint`.

## 6. CP — checkpoint umano

Sullo stack `pp-aiux` (8001), mai sullo stack di produzione. Dev server:
`PP_PROXY_TARGET=http://localhost:8001 npm run dev`.

1. **Messaggi di prova** nel DB **scratch**: script Python scritto con `Write` nella scratch,
   copiato con `docker cp` in `pp-aiux-backend` ed eseguito lì. Crea una sessione con messaggi
   assistant che contengono: una tabella GFM, una lista, `<img src=x onerror=alert(1)>`, un blocco
   `<script>`, `![grafico](https://example.invalid/x.png?d=1)`, `[link](javascript:alert(1))`, un
   link `https` normale, e un messaggio con `truncated=1`.
2. In `/assistente-ai?sessione=<id>`, con DevTools aperti: nessuna richiesta a `example.invalid` nella
   scheda Network; nessun elemento `<img>` e nessuno `<script>` dentro le risposte; il link
   `javascript:` non è cliccabile come tale; il link `https` si apre solo al click, in una scheda
   nuova; tabella e lista leggibili; avviso parziale col testo nuovo; traccia chiusa e apribile da
   tastiera.
3. Invio di una domanda con `AI_PROVIDER` vuoto: la domanda compare subito, l'errore arriva e il
   testo torna nella textarea. Bolla di attesa osservata con il throttling di rete di DevTools.
4. Light e dark; 375 px; emulazione di `prefers-reduced-motion` → nessuna animazione.
5. **Solo con l'ok dell'utente**, chiesto prima della copia in sola lettura del DB vivo (§4), prova
   con Gemini reale su quella copia: una domanda per
   categoria e mese (atteso `get_insights` con `category` nella traccia) e una domanda volutamente
   ampia (attesa una risposta non vuota, eventualmente parziale con l'avviso nuovo). La
   configurazione del provider arriva dal compose come in produzione; gli agenti non la leggono.

Si prosegue solo con l'ok dell'utente.

## 7. T6-T7 — Chiusura, review finale, gate

### T6 — Chiusura [main]

`app.version` → `"0.1.0-phase14.3"`; `test_health_version.py` aggiornato sulla sola `version`.
`docs/ARCHITECTURE.md` (tabella fasi, prompt di ripresa) e `CLAUDE.md` (fase corrente) allineati;
`docs/USER_GUIDE.md`, sezione assistente AI: attesa, avviso parziale, traccia. Pulizia: stack
`pp-aiux` giù con `down -v`, scratch cancellate, immagini `:aiux` e `:aiux-arm64` rimosse.

### T7 — Review finale e ADR

Whole-branch su `git diff master...HEAD`, con il tool `Agent` e **`model: "opus"`**. Prescrizioni:
nessun tool nuovo e nessuna scrittura nel registry; `GET /insights` byte-identico; cap e chiamata
finale corretti (al più 6 chiamate, nessun `function_call` eseguito dopo il cap, mai testo vuoto);
markdown senza HTML grezzo, senza immagini remote, link solo su click; nessun testo di domanda o
risposta nei log; regola 7 invariata; immagine di produzione invariata. Dopo la review:
**ADR-0040 → `Accepted`**.

### Gate finali

1. Suite pytest completa verde; test preesistenti invariati salvo `test_ai_provider.py:301` (T1) e
   `test_health_version.py` (sola `version`).
2. `git diff --stat master -- backend/alembic backend/app/models.py` vuoto; `alembic heads` = una riga.
3. `cd frontend && npm run build && npm run lint` puliti.
4. `git add -A`, poi `git grep -i patrimon -- '*.py' '*.ts' '*.tsx'` → nessun match.
5. `git grep -E "GOOGLE_API_KEY|GEMINI_API_KEY"` → solo occorrenze dentro un divieto.
6. `git grep -n -E "rehype-raw|dangerouslySetInnerHTML" -- frontend/src` → nessun match.
7. **Gate arm64** (dipendenze nuove nello stage frontend dell'immagine): build `linux/arm64` sul tag
   `personal-portfolio-backend:aiux-arm64`, container `pp-aiux-arm64` su `8002`, con
   `MSYS_NO_PATHCONV=1`, DB vuoto di scratch, nessun `--env-file`, nessun mount di `secrets/`;
   `/health` = `{"status":"ok","phase":"14"}` e `0.1.0-phase14.3` in `/openapi.json`.
8. `docker compose config --quiet` senza errori.
9. **Ultimo gate**: id di `personalportfolio-backend:latest` uguale a quello registrato in T0.

**STOP**: merge, push e rebuild solo con l'ok esplicito dell'utente.

### Merge e passo post-merge

Merge `--no-ff` su `master` solo con l'ok dell'utente; nessun push salvo richiesta. Nessuna
migration: il DB vivo non cambia. Con l'ok dell'utente: `docker tag personalportfolio-backend:latest
personalportfolio-backend:pre-phase14.3` (id annotato), poi `docker compose up -d --build backend`.
Verifica: `/health` = `{"status":"ok","phase":"14"}`, `0.1.0-phase14.3` in `/openapi.json`,
`alembic current` invariato, `RestartCount` = `0`. Rollback: ritag `:pre-phase14.3` → `:latest` e
`docker compose up -d backend` **senza** `--build`. `:pre-0007` e `:pre-0008` non si toccano.

## 8. Vincoli

`.env`, `.env.example` e `secrets/`: mai letti, scritti o nominati dagli agenti. `docker compose
config` mai in forma completa (solo `--quiet`, `--services` o estrazione di campi). CLI docker
(niente MCP). I subagent non hanno shell: test, build e gate li esegue il main. Nessun tool AI nuovo
(ADR-0023 p.4); la persistenza la scrive solo il router (ADR-0032). Nessuna chiamata al provider
reale senza l'ok dell'utente. DB vivo: nessun accesso; unica eccezione la copia in sola lettura del
§4 per la prova con Gemini reale, solo dopo l'ok esplicito dell'utente chiesto prima della copia.
`<scratch>` fuori dal repo e fuori da OneDrive (debito 18), cancellata a fine blocco. Niente
heredoc: `Write`/`Edit`. Dubbi → STOP e chiedi.

## 9. Prompt di avvio EXEC

```
Personal Portfolio, Blocco 2 `ai-chat-ux`. Fonte di verità: CLAUDE.md. Piano:
docs/superpowers/plans/ai-chat-ux-plan.md; ADR-0040 in docs/DECISIONS.md (Proposed).

PREREQUISITO: Blocco 1 `data-ops` mergiato su master. Se non lo è → STOP.
PRIMA DI TUTTO riconferma lo stato (§2 del piano). Se non corrisponde → STOP.

ESEGUI con superpowers:subagent-driven-development, review dopo ogni task:
- T0 branch `ai-chat-ux`, id dell'immagine di produzione e numero di test nel ledger
- T1 risposta finale forzata nell'adapter (MAX_ITERATIONS resta 5, al più 6 chiamate)
- T2 `category` su get_insights (GET /insights byte-identico, registry a 4 tool)
- T3 attesa visibile + avviso parziale corretto, T4 markdown sicuro, T5 traccia in <details>
- CP sullo stack pp-aiux (8001), messaggi di prova nel DB scratch → STOP, aspetta ok
- T6 chiusura (version 0.1.0-phase14.3), T7 review finale con Agent model "opus", gate 1-9

REGOLE
- nessuno schema, nessun tool nuovo, nessuna scrittura dal registry
- test preesistenti invariati salvo test_ai_provider.py:301 e la version in test_health_version.py
- markdown: niente rehype-raw né HTML grezzo, niente <img>, link solo su click
- nessuna chiamata a Gemini reale senza ok esplicito dell'utente
- DB vivo: nessun accesso; unica eccezione la copia in sola lettura del §4 (prova Gemini), solo
  dopo ok esplicito chiesto prima della copia; <scratch> fuori dal repo e da OneDrive, cancellata
- produzione mai ricostruita dal branch; docker compose config mai in forma completa
- I subagent non hanno shell: test, build e gate li esegui tu
- .env, .env.example, secrets/: mai letti né nominati; niente heredoc (Write/Edit)

STOP finale: niente merge, push o rebuild senza ok esplicito. Dubbi → STOP e chiedi.
```
